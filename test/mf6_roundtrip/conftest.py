"""
The MODFLOW 6 round trip runs only when given kept MODFLOW 6 test
workspaces (`--mf6-keep-dir`); otherwise its tests are deselected, so it
stays out of flopy4's own test runs. Its options are registered when this
directory is named on the command line, e.g. `pytest test/mf6_roundtrip`.
"""

import fnmatch
import hashlib
import shutil
from pathlib import Path

import pytest

from . import mf6_input
from .mf6_keep import ID_FILE, excluded, kept_name, load_exclusions
from .roundtrip import VARIANTS, find_simulations

HERE = Path(__file__).parent
# kept in full past --keep-failed-max-mb: a failed case's comparison details
# and listings
SMALL_FILES = ("*.cmp.out", "*.lst", ".mf6_test_id")


def pytest_addoption(parser):
    parser.addoption(
        "--mf6-keep-dir",
        help="directory of test workspaces kept by MODFLOW 6's autotest (--mf6-keep)",
    )
    parser.addoption(
        "--mf6",
        default="mf6",
        help="MODFLOW 6 executable to re-run each simulation with",
    )
    parser.addoption(
        "--variants",
        default="ascii",
        help=f"comma-separated re-write variants: {', '.join(VARIANTS)}",
    )
    parser.addoption(
        "--mpiexec",
        default=None,
        help="mpiexec executable for parallel simulations; skipped if not given",
    )
    parser.addoption(
        "--run-timeout",
        type=float,
        default=600.0,
        help="seconds before a re-run is stopped",
    )
    parser.addoption(
        "--mf6-dfn-dir",
        default=None,
        help="MODFLOW 6's DFN directory, for the NetCDF comparisons",
    )
    parser.addoption(
        "--keep-failed-max-mb",
        type=float,
        default=500.0,
        help="--keep-failed size past which failed cases keep only their "
        "comparison details and listings (0: no limit)",
    )
    parser.addoption(
        "--no-flopy3",
        action="store_true",
        help="skip comparing NetCDF input arrays with flopy3's",
    )


def pytest_configure(config):
    dfn = config.getoption("--mf6-dfn-dir", None)
    if dfn:
        mf6_input.DFN_PATH = Path(dfn)


@pytest.fixture
def work(request, tmp_path_factory):
    """A case's work folder, short-named so its simulations' paths stay
    within Windows' path length. Copied, under the case's name, to
    `--keep <dir>`, or to `--keep-failed <dir>` if the case failed, with
    the kept workspace it came from (`<dir>/originals/`, so both sides of
    each comparison are there); then deleted unless the case failed. Once
    `--keep-failed` holds `--keep-failed-max-mb`, further failed cases keep
    only their comparison details and listings."""
    digest = hashlib.sha1(request.node.nodeid.encode()).hexdigest()[:10]
    path = tmp_path_factory.mktemp(f"rt{digest}")
    yield path
    rep = getattr(request.node, "rep_call", None)
    failed = bool(rep and rep.failed)
    config = request.config
    keep = getattr(config.option, "KEEP", None)
    keep_failed = config.getoption("--keep-failed", None) if failed else None
    full = not keep_failed or under_limit(
        Path(keep_failed), config.getoption("--keep-failed-max-mb")
    )
    for dest in filter(None, (keep, keep_failed)):
        # by the node name: the test function keeps the two files' cases apart
        dst = Path(dest) / kept_name(request.node.name)
        if dst.is_dir():
            shutil.rmtree(dst)
        small = dest == keep_failed and not full
        shutil.copytree(path, dst, ignore=None if not small else only_small)
    kept = request.node.funcargs.get("kept")
    if keep_failed and kept is not None and full:
        # a workspace's variants can fail on different workers at once
        orig = Path(keep_failed) / "originals" / kept.name
        shutil.copytree(kept, orig, dirs_exist_ok=True)
    if not failed:
        shutil.rmtree(path, ignore_errors=True)


def under_limit(folder: Path, max_mb: float) -> bool:
    """Whether a folder is under `max_mb` (0: no limit)."""
    if not max_mb or not folder.is_dir():
        return True
    size = sum(f.stat().st_size for f in folder.rglob("*") if f.is_file())
    return size < max_mb * 1e6


def only_small(folder: str, names: list[str]) -> set[str]:
    """For shutil.copytree: ignore all but subfolders and SMALL_FILES."""
    return {
        n
        for n in names
        if not (Path(folder) / n).is_dir() and not any(fnmatch.fnmatch(n, p) for p in SMALL_FILES)
    }


def _keep_dir(config) -> str | None:
    return config.getoption("--mf6-keep-dir", None)


def pytest_collection_modifyitems(config, items):
    if _keep_dir(config):
        return
    here = [i for i in items if HERE in Path(i.path).parents]
    if here:
        config.hook.pytest_deselected(items=here)
        items[:] = [i for i in items if i not in here]


def test_id(kept: Path) -> str:
    """The MODFLOW 6 test a kept workspace came from (its node ID, as
    recorded by the `mf6_keep` plugin), or the workspace's name."""
    path = kept / ID_FILE
    return path.read_text().strip() if path.is_file() else kept.name


def pytest_generate_tests(metafunc):
    if "kept" not in metafunc.fixturenames:
        return
    keep = _keep_dir(metafunc.config)
    if not keep:
        # deselected in pytest_collection_modifyitems
        metafunc.parametrize(("kept", "variant"), [])
        return
    variants = [v.strip() for v in metafunc.config.getoption("--variants").split(",")]
    unknown = set(variants) - set(VARIANTS)
    if unknown:
        raise pytest.UsageError(f"unknown variants: {', '.join(sorted(unknown))}")
    no_dfn = None
    if metafunc.function.__name__ == "test_netcdf_roundtrip":
        # NetCDF formats only, which need MODFLOW 6's DFNs
        variants = [v for v in variants if v != "ascii"]
        if mf6_input.DFN_PATH is None or not mf6_input.DFN_PATH.is_dir():
            no_dfn = "NetCDF comparisons need --mf6-dfn-dir"
    if not shutil.which(metafunc.config.getoption("--mf6")):
        raise pytest.UsageError("--mf6 executable not found")

    if not Path(keep).is_dir() or not any(p.is_dir() for p in Path(keep).iterdir()):
        raise pytest.UsageError(f"no kept workspaces in {keep}")
    exclusions = load_exclusions()
    params = []
    for kept in sorted(p for p in Path(keep).iterdir() if p.is_dir()):
        if not find_simulations(kept):
            continue
        tid = test_id(kept)
        for variant in variants:
            reason = no_dfn or excluded(tid, variant, exclusions)
            marks = [pytest.mark.skip(reason=reason)] if reason else []
            params.append(pytest.param(kept, variant, marks=marks, id=f"{tid}-{variant}"))
    metafunc.parametrize(("kept", "variant"), params)
