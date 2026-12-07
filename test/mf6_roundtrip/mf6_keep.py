"""
A pytest plugin for MODFLOW 6's autotest, loaded with `-p`, that keeps its
test workspaces for the round trip:

    PYTHONPATH=<flopy4>/test pytest -p mf6_roundtrip.mf6_keep --mf6-keep <dir> ...

Each test's workspace is copied to `<dir>`, named from its node ID (file,
function and parameters), so names are unique across xdist workers.
modflow-devtools' `--keep` names a copy without the file, and workers
number names separately, so two files' same-named tests can overwrite
each other's copies.

Each copy holds the test's node ID (`ID_FILE`), so the round trip names its
cases and matches its exclusions by the test, and the original
workspace's path (`WORKSPACE_FILE`), so absolute paths into it can be
pointed into a copy. With `--mf6-roundtrip-exclude`, tests excluded from
the round trip for every variant (exclusions.toml) are deselected, so they
aren't run at all; with `--mf6-check-exclusions` too, a pattern matching no
collected test (a renamed or removed test) is warned of.
"""

import fnmatch
import hashlib
import re
import shutil
import sys
import tomllib
import warnings
from pathlib import Path

import pytest

ID_FILE = ".mf6_test_id"
WORKSPACE_FILE = ".mf6_test_workspace"
EXCLUSIONS = Path(__file__).parent / "exclusions.toml"
VARIANTS = ("ascii", "structured", "layered")
# sys.platform values an exclusion can be limited to
PLATFORMS = ("win32", "linux", "darwin")
# kept names are shortened past this (Windows path length)
MAX_NAME = 100


def load_exclusions(path: Path = EXCLUSIONS) -> list[dict]:
    if not path.is_file():
        return []
    with path.open("rb") as f:
        entries = tomllib.load(f).get("exclude", [])
    for i, entry in enumerate(entries, 1):
        missing = {"pattern", "reason"} - set(entry)
        if missing:
            raise ValueError(f"{path.name}: exclusion {i} has no {', '.join(sorted(missing))}")
        variants = entry.get("variants", list(VARIANTS))
        if not isinstance(variants, list) or not set(variants) <= set(VARIANTS):
            raise ValueError(
                f"{path.name}: exclusion {i} variants must be a list of {', '.join(VARIANTS)}"
            )
        platforms = entry.get("platforms", list(PLATFORMS))
        if not isinstance(platforms, list) or not set(platforms) <= set(PLATFORMS):
            raise ValueError(
                f"{path.name}: exclusion {i} platforms must be a list of {', '.join(PLATFORMS)}"
            )
    return entries


def excluded(
    test_id: str, variant: str | None, exclusions: list[dict], platform: str = sys.platform
) -> str | None:
    """The reason a MODFLOW 6 test is excluded from the round trip on this
    platform, for a variant, or (`variant` None) for every variant."""
    for entry in exclusions:
        if platform not in entry.get("platforms", PLATFORMS):
            continue
        variants = entry.get("variants", VARIANTS)
        applies = set(VARIANTS) <= set(variants) if variant is None else variant in variants
        if applies and fnmatch.fnmatchcase(test_id, entry["pattern"]):
            return entry["reason"]
    return None


def kept_name(test_id: str) -> str:
    """A kept workspace's folder name, from its test's node ID: readable,
    with a hash of the ID, so IDs that differ only in characters a folder
    name can't hold (made _) still get different names."""
    name = re.sub(r"[^A-Za-z0-9._-]+", "_", test_id.replace(".py::", "__")).strip("_")
    digest = hashlib.sha1(test_id.encode()).hexdigest()[:6]
    return f"{name[: MAX_NAME - 7]}_{digest}"


def original_name(kept: Path) -> str:
    """The name of the workspace a kept one was copied from."""
    path = kept / WORKSPACE_FILE
    return Path(path.read_text().strip()).name if path.is_file() else kept.name


def pytest_addoption(parser):
    parser.addoption(
        "--mf6-keep",
        default=None,
        help="copy each test's workspace here, named from its node ID",
    )
    parser.addoption(
        "--mf6-roundtrip-exclude",
        action="store_true",
        help="deselect tests the flopy4 round trip excludes for every variant",
    )
    parser.addoption(
        "--mf6-check-exclusions",
        action="store_true",
        help="with --mf6-roundtrip-exclude, warn of exclusion patterns that match no "
        "collected test (for a run of the whole autotest)",
    )


class StaleExclusion(UserWarning):
    """An exclusion that matches no MODFLOW 6 test."""


def stale_exclusions(node_ids: list[str], exclusions: list[dict]) -> list[str]:
    """Exclusion patterns that match none of the given test node IDs (e.g.
    the MODFLOW 6 test was renamed or removed)."""
    return [
        e["pattern"]
        for e in exclusions
        if not any(fnmatch.fnmatchcase(n, e["pattern"]) for n in node_ids)
    ]


# before -m/-k deselection, so every collected test is seen
@pytest.hookimpl(tryfirst=True)
def pytest_collection_modifyitems(config, items):
    if not config.getoption("--mf6-roundtrip-exclude"):
        return
    exclusions = load_exclusions()
    if config.getoption("--mf6-check-exclusions"):
        for pattern in stale_exclusions([i.nodeid for i in items], exclusions):
            warnings.warn(
                StaleExclusion(
                    f"exclusion pattern matches no MODFLOW 6 test (renamed or removed?): {pattern}"
                )
            )
    dropped = [i for i in items if excluded(i.nodeid, None, exclusions)]
    if dropped:
        config.hook.pytest_deselected(items=dropped)
        items[:] = [i for i in items if i not in dropped]


@pytest.hookimpl(wrapper=True)
def pytest_runtest_call(item):
    try:
        return (yield)
    finally:
        ws = item.funcargs.get("function_tmpdir")
        if ws is not None and Path(ws).is_dir():
            ws = Path(ws)
            (ws / ID_FILE).write_text(item.nodeid + "\n")
            (ws / WORKSPACE_FILE).write_text(str(ws.resolve()) + "\n")
            keep = item.config.getoption("--mf6-keep")
            if keep:
                dest = Path(keep) / kept_name(item.nodeid)
                if dest.is_dir():
                    shutil.rmtree(dest)
                shutil.copytree(ws, dest)
