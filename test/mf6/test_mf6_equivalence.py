"""FloPy 3 vs. FloPy 4 equivalence tests over registry models.

`test_input_equivalence` loads and writes each model with FloPy 3 and FloPy 4,
reloads both workspaces, and diffs normalized fields.

`test_equivalence` (`--run-equivalence`, requires `mf6`) runs MODFLOW 6 on both
written workspaces and compares outputs and listing budgets.

Models with `DEV_` options skip unless classes are synced with `--developmode`.
Models with known FloPy 3 gaps compare FloPy 4 against the original input/run.
"""

from __future__ import annotations

import math
import shutil
import subprocess
import warnings
from collections.abc import Mapping, Sequence
from pathlib import Path

import attrs
import flopy
import numpy as np
import pytest
import xarray as xr
from mf6_roundtrip import roundtrip as rt
from modflow_devtools.models import copy_to

from flopy4.mf6.component import Component
from flopy4.mf6.gwe.oc import Oc as GweOc
from flopy4.mf6.gwf.lak import Lak
from flopy4.mf6.gwf.oc import Oc as GwfOc
from flopy4.mf6.gwt.oc import Oc as GwtOc
from flopy4.mf6.simulation import Simulation
from flopy4.mf6.utl.obs import Obs

from .test_mf6_load_all_models import KNOWN_PASSING

MODELS = sorted(m for m in KNOWN_PASSING if not m.startswith("mf6/large/"))

# Models FloPy 3 cannot reproduce on MF6; compare FloPy 4 against original run.
FLOPY3_RUN_GAPS: dict[str, str] = {
    "mf6/test/test001h_evt_array4": "flopy3 drops evt-1.aux for periods 0..2",
    "mf6/test/test001h_rch_array4": "flopy3 drops rch-1.aux for periods 0..2",
    "mf6/test/test006_2models": "flopy3 drops gwfgwf-1 options/aux and omits simulation.obs.csv",
    "mf6/test/test006_gwf3_disv_ext": "flopy3 drops NLAY and top when writing flow.disv",
    "mf6/test/test016_Keating_disu_mfusg": "flopy3 drops NO_PTC in ims-1 and run fails to converge",
    "mf6/test/test024_Reilly": "flopy3 misnames chd-1 as character",
    "mf6/test/test024_Reilly_ext": "flopy3 drops maw-nt_well options and omits Reilly_MAW.csv",
    "mf6/test/test034_nwtp2": "flopy3 drops NO_PTC in ims-1 and listing budget differs",
    "mf6/test/test048_lgr3d_unconfB": "flopy3 truncates GNC weights and listing budget differs",
    "mf6/test/test051_uzfp2_openclose": "flopy3 drops oc.stress_period_data",
}

# Models where FloPy 3 drops input data; compare FloPy 4 against original input.
FLOPY3_INPUT_GAPS: dict[str, str] = {
    **{k: v for k, v in FLOPY3_RUN_GAPS.items() if k != "mf6/test/test048_lgr3d_unconfB"},
    "mf6/test/test016_Keating_disu_250": "flopy3 drops bare NO_PTC in ims-1",
    "mf6/test/test016_Keating_disu_250_xt3d": "flopy3 drops bare NO_PTC in ims-1",
    "mf6/test/test053_npf-a_mfusg": "flopy3 drops bare NO_PTC in ims-1",
}

# cause -> models expected to fail FloPy 4 equivalence
XFAIL_RUN: dict[str, set[str]] = {}
XFAIL_INPUT: dict[str, set[str]] = {}

RUN_TIMEOUT = 240.0

# FloPy 3 writes floats at 8-digit precision.
FLOPY3_FLOAT_RTOL = 1e-5
FLOPY3_FLOAT_ATOL = 1e-8

HAS_DEVELOPMODE = any(f.name.startswith("dev_") for f in attrs.fields(Lak))

_OC_TYPES = (GwfOc, GwtOc, GweOc)

# Exchange/Solution binding fields without block metadata.
_BINDING_FIELDS = ("exgmnamea", "exgmnameb", "exgtype", "group", "slnmnames")


def _param(model_name: str, xfail: dict[str, set[str]], *, slow: bool = False):
    causes = [cause for cause, models in xfail.items() if model_name in models]
    marks = [pytest.mark.slow] if slow else []
    if causes:
        marks.append(pytest.mark.xfail(reason="; ".join(causes), strict=True))
    return pytest.param(model_name, marks=marks)


def _skip_if_needs_developmode(model_name: str, orig_ws: Path) -> None:
    if not HAS_DEVELOPMODE:
        devs = sorted(rt.dev_options(orig_ws))
        if devs:
            pytest.skip(
                f"{model_name}: uses DEV_ options ({', '.join(devs)}); "
                "sync with --developmode to run"
            )


def _is_children(value) -> bool:
    if isinstance(value, Component):
        return True
    if isinstance(value, Mapping):
        return bool(value) and all(isinstance(v, Component) for v in value.values())
    if isinstance(value, (list, tuple)):
        return bool(value) and all(isinstance(v, Component) for v in value)
    return False


def _path_str(val) -> str:
    return val.as_posix() if isinstance(val, Path) else str(val).replace("\\", "/")


def _canon_key(obj):
    """Case-insensitive sort key for unordered record sequences."""
    if attrs.has(type(obj)):
        return (
            type(obj).__name__.lower(),
            tuple(
                (f.name, _canon_key(getattr(obj, f.name)))
                for f in attrs.fields(type(obj))
                if f.name not in ("parent", "_parent")
            ),
        )
    if isinstance(obj, Path):
        return obj.as_posix().lower()
    if isinstance(obj, str):
        return obj.lower()
    if isinstance(obj, (list, tuple)):
        return tuple(_canon_key(x) for x in obj)
    return obj


def _normalize_binding(name: str, value):
    """Normalize binding field model references to lowercase names."""
    if name == "slnmnames" and isinstance(value, Sequence) and not isinstance(value, (str, bytes)):
        return [(x.name if isinstance(x, Component) else str(x)).lower() for x in value]
    return value


def _diff_values(a, b, path: str, out: list[str], *, rtol: float, atol: float) -> None:
    """Append mismatches between normalized field values to `out`."""
    if isinstance(a, xr.DataArray):
        a = a.values
    if isinstance(b, xr.DataArray):
        b = b.values

    if isinstance(a, np.ndarray) or isinstance(b, np.ndarray):
        a, b = np.asarray(a), np.asarray(b)
        if a.shape != b.shape and (a.ndim == 0 or b.ndim == 0):
            a, b = np.broadcast_arrays(a, b)
        if a.shape != b.shape:
            out.append(f"{path}: shape {a.shape} != {b.shape}")
            return
        if a.dtype.kind == "O" or b.dtype.kind == "O":
            for idx in np.ndindex(a.shape):
                _diff_values(a[idx], b[idx], f"{path}[{idx}]", out, rtol=rtol, atol=atol)
            return
        if a.dtype.kind in ("U", "S") and b.dtype.kind in ("U", "S"):
            al = np.char.lower(a.astype(str))
            bl = np.char.lower(b.astype(str))
            if not np.array_equal(al, bl):
                out.append(f"{path}: string array differs")
            return
        if a.dtype.kind == "f" or b.dtype.kind == "f":
            try:
                af, bf = a.astype(float), b.astype(float)
                if np.allclose(af, bf, rtol=rtol, atol=atol, equal_nan=True):
                    return
                max_abs = float(np.nanmax(np.abs(af - bf))) if af.size else 0.0
                out.append(f"{path}: float array differs (max_abs={max_abs:.3e})")
                return
            except (TypeError, ValueError):
                pass
        try:
            equal = np.array_equal(a, b, equal_nan=a.dtype.kind == "f")
        except TypeError:
            equal = np.array_equal(a, b)
        if not equal:
            out.append(f"{path}: array values differ")
        return

    if attrs.has(type(a)) and not isinstance(a, Component):
        if type(a) is not type(b):
            out.append(f"{path}: type {type(a).__name__} != {type(b).__name__}")
            return
        for f in attrs.fields(type(a)):
            if f.name not in ("parent", "_parent"):
                _diff_values(
                    getattr(a, f.name),
                    getattr(b, f.name),
                    f"{path}.{f.name}",
                    out,
                    rtol=rtol,
                    atol=atol,
                )
        return

    if isinstance(a, Mapping) and isinstance(b, Mapping):
        amap = {(k.lower() if isinstance(k, str) else k): v for k, v in a.items()}
        bmap = {(k.lower() if isinstance(k, str) else k): v for k, v in b.items()}
        for k in sorted(set(amap) | set(bmap), key=str):
            if k not in amap or k not in bmap:
                out.append(f"{path}[{k!r}]: only in {'lhs' if k in amap else 'rhs'}")
            else:
                _diff_values(amap[k], bmap[k], f"{path}[{k!r}]", out, rtol=rtol, atol=atol)
        return

    if (
        isinstance(a, Sequence)
        and isinstance(b, Sequence)
        and not isinstance(a, (str, bytes))
        and not isinstance(b, (str, bytes))
    ):
        if len(a) != len(b):
            out.append(f"{path}: len {len(a)} != {len(b)}")
            return
        for i, (x, y) in enumerate(zip(a, b)):
            _diff_values(x, y, f"{path}[{i}]", out, rtol=rtol, atol=atol)
        return

    if (
        isinstance(a, (int, float))
        and isinstance(b, (int, float))
        and not isinstance(a, bool)
        and not isinstance(b, bool)
    ):
        if math.isnan(a) and math.isnan(b):
            return
        if math.isclose(a, b, rel_tol=rtol, abs_tol=atol):
            return
        out.append(f"{path}: {a!r} != {b!r}")
        return

    if isinstance(a, Path) or isinstance(b, Path):
        a, b = _path_str(a), _path_str(b)
    if isinstance(a, str) and isinstance(b, str):
        a, b = a.lower(), b.lower()
    if a != b:
        out.append(f"{path}: {a!r:.60} != {b!r:.60}")


def _diff_components(
    a: Component,
    b: Component,
    path: str,
    out: list[str],
    *,
    rtol: float = FLOPY3_FLOAT_RTOL,
    atol: float = FLOPY3_FLOAT_ATOL,
) -> None:
    """Diff normalized block and binding fields of two component trees."""
    if type(a) is not type(b):
        out.append(f"{path}: {type(a).__name__} != {type(b).__name__}")
        return
    for f in attrs.fields(type(a)):
        if f.name in ("filename", "workspace", "name") or f.name.startswith("_"):
            continue
        is_binding = f.name in _BINDING_FIELDS
        if not f.metadata.get("block") and not is_binding:
            continue
        va, vb = getattr(a, f.name, None), getattr(b, f.name, None)
        if is_binding:
            va = _normalize_binding(f.name, va)
            vb = _normalize_binding(f.name, vb)
        elif _is_children(va) or _is_children(vb):
            continue
        if (
            isinstance(a, _OC_TYPES)
            and f.name == "stress_period_data"
            and isinstance(va, Mapping)
            and isinstance(vb, Mapping)
        ):
            va = {k: sorted(v, key=_canon_key) for k, v in va.items()}
            vb = {k: sorted(v, key=_canon_key) for k, v in vb.items()}
        if (
            isinstance(a, Obs)
            and f.name == "continuous"
            and isinstance(va, Sequence)
            and isinstance(vb, Sequence)
        ):
            va = sorted(va, key=lambda blk: _path_str(blk.output.obs_output_file_name).lower())
            vb = sorted(vb, key=lambda blk: _path_str(blk.output.obs_output_file_name).lower())
        _diff_values(va, vb, f"{path}.{f.name}", out, rtol=rtol, atol=atol)

    ca = {k.lower(): v for k, v in a._children.items()}
    cb = {k.lower(): v for k, v in b._children.items()}
    for k in sorted(set(ca) | set(cb)):
        if k not in ca or k not in cb:
            out.append(f"{path}/{k}: child only in {'lhs' if k in ca else 'rhs'}")
        else:
            _diff_components(ca[k], cb[k], f"{path}/{k}", out, rtol=rtol, atol=atol)


def _run_control(orig_ws: Path, mf6: str) -> tuple[bool, str]:
    """Run the original workspace as a control."""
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
    *,
    expected_ws: Path | None = None,
) -> list[str]:
    outputs, _ = rt.file_records(ref_ws)
    problems = rt.run_and_compare(
        ref_ws,
        new_ws,
        Path("."),
        outputs,
        mf6,
        timeout=RUN_TIMEOUT,
        label=label,
    )
    if expected_ws is not None:
        expected_outputs, _ = rt.file_records(expected_ws)
        for keyword, orig in expected_outputs:
            if not orig.is_relative_to(expected_ws):
                continue
            rel = orig.relative_to(expected_ws)
            ref_file = ref_ws / rel
            new_file = new_ws / rel
            if new_file.is_file() and not ref_file.is_file():
                problems.append(
                    f"{label}: {keyword} output {rel.as_posix()} written by flopy4 only"
                )
    return problems


def _compare_already_run(
    ref_ws: Path,
    new_ws: Path,
    label: str,
) -> list[str]:
    """Compare outputs of two already-run workspaces."""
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


def _write_flopy4(ws: Path, dest: Path | None = None) -> Simulation:
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        sim = Simulation.load(ws / "mfsim.nam")
        if dest is not None:
            dest.mkdir(parents=True, exist_ok=True)
            sim.workspace = dest
        sim.write()
    return sim


@pytest.mark.parametrize("model_name", [_param(m, XFAIL_INPUT) for m in MODELS])
def test_input_equivalence(model_name: str, tmp_path: Path):
    """Written inputs from FloPy 3 and FloPy 4 match on reload."""
    orig_ws = tmp_path / "orig"
    copy_to(orig_ws, model_name, verbose=False)
    _skip_if_needs_developmode(model_name, orig_ws)

    f4_out = tmp_path / "flopy4"
    _write_flopy4(orig_ws, dest=f4_out)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        f4_reloaded = Simulation.load(f4_out / "mfsim.nam")

    if model_name in FLOPY3_INPUT_GAPS:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            orig_loaded = Simulation.load(orig_ws / "mfsim.nam")
        diffs: list[str] = []
        _diff_components(orig_loaded, f4_reloaded, "sim", diffs, rtol=0.0, atol=0.0)
        assert not diffs, "\n".join(diffs[:30])
        return

    f3_ws = tmp_path / "flopy3"
    shutil.copytree(orig_ws, f3_ws)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        sim3 = flopy.mf6.MFSimulation.load(sim_ws=str(f3_ws), verbosity_level=0)
        sim3.write_simulation()
        f3_reloaded = Simulation.load(f3_ws / "mfsim.nam")

    diffs = []
    _diff_components(f3_reloaded, f4_reloaded, "sim", diffs)
    if not diffs:
        return

    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        orig_loaded = Simulation.load(orig_ws / "mfsim.nam")
    d_orig_f3: list[str] = []
    d_orig_f4: list[str] = []
    _diff_components(orig_loaded, f3_reloaded, "sim", d_orig_f3)
    _diff_components(orig_loaded, f4_reloaded, "sim", d_orig_f4, rtol=0.0, atol=0.0)
    diag = [
        "orig vs flopy3: MATCH"
        if not d_orig_f3
        else f"orig vs flopy3 ({len(d_orig_f3)} diffs):\n  " + "\n  ".join(d_orig_f3[:10]),
        "orig vs flopy4: MATCH"
        if not d_orig_f4
        else f"orig vs flopy4 ({len(d_orig_f4)} diffs):\n  " + "\n  ".join(d_orig_f4[:10]),
    ]
    pytest.fail(
        f"flopy3 vs flopy4 ({len(diffs)} diffs):\n"
        + "\n".join(diffs[:20])
        + "\n--- control ---\n"
        + "\n".join(diag)
    )


@pytest.mark.equivalence
@pytest.mark.skipif(not shutil.which("mf6"), reason="mf6 executable not found on PATH")
@pytest.mark.parametrize("model_name", [_param(m, XFAIL_RUN, slow=True) for m in MODELS])
def test_equivalence(model_name: str, tmp_path: Path):
    """MODFLOW 6 outputs from FloPy 3 and FloPy 4 match."""
    mf6 = shutil.which("mf6")
    assert mf6 is not None

    orig_ws = tmp_path / "orig"
    copy_to(orig_ws, model_name, verbose=False)
    _skip_if_needs_developmode(model_name, orig_ws)

    f4_ws = tmp_path / "flopy4"
    shutil.copytree(orig_ws, f4_ws)

    # Known FloPy 3 gaps: compare FloPy 4 against original run.
    if model_name in FLOPY3_RUN_GAPS:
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

    # FloPy 3 load, write, run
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

    # FloPy 4 load, write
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

    # FloPy 3 failed: compare FloPy 4 against original run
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

    # Run FloPy 4 and compare against FloPy 3
    problems = _compare_pair(f3_ws, f4_ws, mf6, label="flopy4 vs flopy3", expected_ws=orig_ws)
    if not problems:
        return

    # Diagnose mismatch against original run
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
