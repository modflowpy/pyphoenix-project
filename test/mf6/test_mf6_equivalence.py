"""Tier E equivalence harness: compare FloPy 3 and FloPy 4 runs over the registry corpus.

For each model in ``KNOWN_PASSING`` (excluding ``mf6/large/``), load and write
the model with both FloPy 3 and FloPy 4, run MODFLOW 6 on each written copy,
and compare all outputs (binary dependent variables, cell budgets, CSVs,
NetCDF outputs, and model listing budgets) using the comparison helpers from
``test/mf6_roundtrip/roundtrip.py``.

Models with ``DEV_`` options are skipped unless the generated classes include
``developmode`` fields (``flopy4 mf6 sync --developmode``). Models in
``FLOPY3_GAPS`` where FloPy 3 fails to reproduce the unmodified input are
compared directly between FloPy 4 and the unmodified registry run so FloPy 4
coverage is preserved.
"""

from __future__ import annotations

import shutil
import subprocess
import warnings
from pathlib import Path

import attrs
import flopy
import pytest
from mf6_roundtrip import roundtrip as rt
from modflow_devtools.models import copy_to

from flopy4.mf6.gwf.lak import Lak
from flopy4.mf6.simulation import Simulation

from .test_mf6_load_all_models import KNOWN_PASSING

MODELS = sorted(m for m in KNOWN_PASSING if not m.startswith("mf6/large/"))

# Models where FloPy 3 fails to load, write, run, or match the unmodified
# registry run on MF6; FloPy 4 is still compared against the original input.
FLOPY3_GAPS: dict[str, str] = {
    "mf6/test/test001h_evt_array4": "flopy3 output differs from unmodified input",
    "mf6/test/test001h_rch_array4": "flopy3 output differs from unmodified input",
    "mf6/test/test006_2models": "flopy3 omits simulation.obs.csv and budget differs from orig",
    "mf6/test/test006_gwf3_disv_ext": "flopy3 drops NLAY when writing flow.disv",
    "mf6/test/test016_Keating_disu_mfusg": "flopy3 run fails to converge",
    "mf6/test/test024_Reilly": "flopy3 output differs from unmodified input",
    "mf6/test/test034_nwtp2": "flopy3 listing budget differs from unmodified input",
    "mf6/test/test048_lgr3d_unconfB": "flopy3 listing budget differs from unmodified input",
    "mf6/test/test051_uzfp2_openclose": "flopy3 output differs from unmodified input",
    "mf6/test/test059_mvlake_lak_ss": "flopy3 run times out",
}

# cause -> models expected to fail FloPy 4 equivalence
XFAIL: dict[str, set[str]] = {}

RUN_TIMEOUT = 120.0

HAS_DEVELOPMODE = any(f.name.startswith("dev_") for f in attrs.fields(Lak))


def _param(model_name: str):
    causes = [cause for cause, models in XFAIL.items() if model_name in models]
    marks = [pytest.mark.slow]
    if causes:
        marks.append(pytest.mark.xfail(reason="; ".join(causes), strict=True))
    return pytest.param(model_name, marks=marks)


def _run_control(orig_ws: Path, mf6: str) -> tuple[bool, str]:
    """Run the unmodified registry workspace as a control."""
    try:
        proc = rt.run(orig_ws, mf6, timeout=RUN_TIMEOUT)
    except subprocess.TimeoutExpired:
        return False, "control (original input) timed out"
    if not rt.terminated_normally(orig_ws):
        tail = "\n".join(proc.stdout.splitlines()[-10:])
        return False, f"control (original input) failed\n{tail}"
    return True, "control (original input) terminated normally"


def _err(exc: Exception) -> str:
    msg = str(exc).splitlines()[0] if str(exc) else ""
    return f"{type(exc).__name__}: {msg}"


def _compare_pair(
    ref_ws: Path,
    new_ws: Path,
    mf6: str,
    label: str,
) -> list[str]:
    outputs, _ = rt.file_records(ref_ws)
    return rt.run_and_compare(
        ref_ws,
        new_ws,
        Path("."),
        outputs,
        mf6,
        timeout=RUN_TIMEOUT,
        label=label,
    )


def _compare_already_run(
    ref_ws: Path,
    new_ws: Path,
    label: str,
) -> list[str]:
    """Compare outputs of two workspaces that have already been run."""
    outputs, _ = rt.file_records(ref_ws)
    problems = []
    for keyword, orig in outputs:
        if not orig.is_file() or not orig.is_relative_to(ref_ws):
            continue
        new = new_ws / orig.relative_to(ref_ws)
        if not new.is_file():
            problems.append(f"{label}: {keyword} output {new.name} not written")
            continue
        try:
            same = rt.compare_output(keyword, orig, new, ref_ws)
        except Exception as exc:
            problems.append(f"{label}: {keyword} output {new.name} not compared: {_err(exc)}")
            continue
        if not same:
            problems.append(f"{label}: {keyword} output {new.name} differs")
    new_lists = rt.model_listings(new_ws)
    for mname, orig in rt.model_listings(ref_ws).items():
        if not orig.is_file():
            continue
        new = new_lists.get(mname)
        if new is None or not new.is_file():
            problems.append(f"{label}: listing file of model {mname} not written")
            continue
        try:
            diffs = rt.list_budget_diffs(orig, new, rt.rclose(ref_ws))
        except Exception as exc:
            problems.append(f"{label}: listing budget of model {mname} not compared: {_err(exc)}")
            continue
        if diffs:
            problems.append(f"{label}: listing budget of model {mname} differs: {diffs[0]}")
    return problems


def _write_flopy4(ws: Path) -> None:
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        sim = Simulation.load(ws / "mfsim.nam")
        sim.write()


@pytest.mark.skipif(not shutil.which("mf6"), reason="mf6 executable not found on PATH")
@pytest.mark.parametrize("model_name", [_param(m) for m in MODELS])
def test_equivalence(model_name: str, tmp_path: Path):
    mf6 = shutil.which("mf6")
    assert mf6 is not None

    orig_ws = tmp_path / "orig"
    copy_to(orig_ws, model_name, verbose=False)

    if not HAS_DEVELOPMODE:
        devs = sorted(rt.dev_options(orig_ws))
        if devs:
            pytest.skip(
                f"{model_name}: uses DEV_ options ({', '.join(devs)}); "
                "sync with --developmode to run"
            )

    f4_ws = tmp_path / "flopy4"
    shutil.copytree(orig_ws, f4_ws)

    # Known FloPy 3 gaps: compare FloPy 4 directly against the unmodified run
    if model_name in FLOPY3_GAPS:
        orig_ok, orig_note = _run_control(orig_ws, mf6)
        if not orig_ok:
            pytest.skip(f"{model_name}: {orig_note}")
        try:
            _write_flopy4(f4_ws)
        except Exception as exc:
            pytest.fail(f"flopy4 load/write failed: {_err(exc)}")
        problems = _compare_pair(orig_ws, f4_ws, mf6, label="flopy4 vs orig")
        assert not problems, "\n".join(problems)
        return

    f3_ws = tmp_path / "flopy3"
    shutil.copytree(orig_ws, f3_ws)

    # 1. FloPy 3 load, write, and run
    f3_error: str | None = None
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            sim3 = flopy.mf6.MFSimulation.load(sim_ws=str(f3_ws), verbosity_level=0)
            sim3.write_simulation()
        proc3 = rt.run(f3_ws, mf6, timeout=RUN_TIMEOUT)
        if not rt.terminated_normally(f3_ws):
            tail = "\n".join(proc3.stdout.splitlines()[-10:])
            f3_error = f"flopy3 mf6 run failed\n{tail}"
    except subprocess.TimeoutExpired:
        f3_error = "flopy3 mf6 run timed out"
    except Exception as exc:
        f3_error = f"flopy3 load/write failed: {_err(exc)}"

    # 2. FloPy 4 load and write
    try:
        _write_flopy4(f4_ws)
    except Exception as exc:
        if f3_error:
            _, orig_note = _run_control(orig_ws, mf6)
            pytest.fail(
                f"flopy4 load/write failed: {_err(exc)}\n"
                f"flopy3 also failed: {f3_error}\n"
                f"{orig_note}"
            )
        pytest.fail(f"flopy4 load/write failed: {_err(exc)}")

    # 3. If FloPy 3 failed, run control (orig) and compare FloPy 4 against orig
    if f3_error is not None:
        orig_ok, orig_note = _run_control(orig_ws, mf6)
        if not orig_ok:
            pytest.skip(f"{model_name}: original model does not run on this mf6 ({orig_note})")
        f4_vs_orig = _compare_pair(orig_ws, f4_ws, mf6, label="flopy4 vs orig")
        if f4_vs_orig:
            pytest.fail(
                f"{f3_error}\n"
                f"control ran cleanly, but flopy4 differs from orig:\n" + "\n".join(f4_vs_orig)
            )
        pytest.skip(f"{model_name}: flopy3 failed ({f3_error}); flopy4 matches original run")

    # 4. Run FloPy 4 and compare against FloPy 3
    problems = _compare_pair(f3_ws, f4_ws, mf6, label="flopy4 vs flopy3")
    if not problems:
        return

    # 5. Diagnose mismatch with control (original unmodified run)
    orig_ok, orig_note = _run_control(orig_ws, mf6)
    diag = [orig_note]
    if orig_ok:
        f3_vs_orig = _compare_already_run(orig_ws, f3_ws, label="flopy3 vs orig")
        f4_vs_orig = _compare_already_run(orig_ws, f4_ws, label="flopy4 vs orig")
        diag.append(
            "flopy3 vs orig: MATCH"
            if not f3_vs_orig
            else "flopy3 vs orig:\n  " + "\n  ".join(f3_vs_orig)
        )
        diag.append(
            "flopy4 vs orig: MATCH"
            if not f4_vs_orig
            else "flopy4 vs orig:\n  " + "\n  ".join(f4_vs_orig)
        )
    pytest.fail("\n".join(problems) + "\n--- control ---\n" + "\n".join(diag))
