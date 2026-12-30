"""Profile (unless NOPROF is set) building and writing (binary) a model from
an iMOD Python dump from dask, and count Zarr chunk reads.

    pixi run -e dev python <this dir>/profile_dask.py DUMP FORM SUBSET OUT

Run from the bench-check worktree. FORM is grid or list. Prints, for the build
and the write: seconds, Zarr chunk reads (and their total bytes, decoded),
and the top functions by cumulative time. Writes the profiles to OUT. PKG
names stores whose selections to list (substrings, comma-separated). SYNC=1
runs dask single-threaded; NOCHECK=1 skips the grid period check.
"""

import cProfile
import os
import pstats
import sys
import time
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

import zarr.core.array as za  # noqa: E402

NOPROF = bool(os.environ.get("NOPROF"))
NOCHECK = bool(os.environ.get("NOCHECK"))  # skip the grid period check
PKG = [p for p in os.environ.get("PKG", "").split(",") if p]
if os.environ.get("SYNC"):  # one thread, so the profile sees the tasks
    import dask

    dask.config.set(scheduler="synchronous")
READS: Counter = Counter()
CHUNKS: Counter = Counter()  # reads of each (array, selection)
NBYTES: Counter = Counter()
_orig = za.Array.__getitem__


def _counting(self, sel):
    out = _orig(self, sel)
    READS[self.path or self.name] += 1
    CHUNKS[(str(self.store_path), repr(sel))] += 1
    NBYTES[self.path or self.name] += getattr(out, "nbytes", 0)
    return out


za.Array.__getitem__ = _counting


def run(label, fn, out: Path):
    READS.clear()
    NBYTES.clear()
    CHUNKS.clear()
    prof = cProfile.Profile()
    t0 = time.perf_counter()
    result = fn() if NOPROF else prof.runcall(fn)
    dt = time.perf_counter() - t0
    if NOPROF:
        print(f"== {label}: {dt:.2f} s, {sum(READS.values())} zarr reads, "
              f"{sum(NBYTES.values()) / 1e9:.2f} GB decoded (no profile)")
        print("   times a selection is read: count of selections",
              sorted(Counter(CHUNKS.values()).items()))
        by: dict = {}
        for (name, _), n in CHUNKS.items():
            by.setdefault(name, []).append(n)
        for name, ns in sorted(by.items(), key=lambda x: -max(x[1]))[:15]:
            print(f"   {name}: {len(ns)} selections, read {min(ns)} to {max(ns)} times")
        sel: dict = {}
        for (name, r), n in CHUNKS.items():
            sel.setdefault(name.rsplit("/", 2)[-2] + "/" + name.rsplit("/", 1)[-1], []).append(r)
        for k in sorted(sel):
            if any(p in k for p in PKG):
                print("  ", k, len(sel[k]), sel[k][:3])
        for k, v in NBYTES.most_common(12):
            print(f"   {v / 1e6:9.1f} MB  {k}")
        return result
    prof.dump_stats(out / f"{label}.prof")
    print(f"== {label}: {dt:.2f} s, {sum(READS.values())} zarr reads, "
          f"{sum(NBYTES.values()) / 1e9:.2f} GB decoded")
    for k, v in READS.most_common(8):
        print(f"   {v:6d} reads {NBYTES[k] / 1e6:9.1f} MB  {k}")
    pstats.Stats(prof).sort_stats("cumulative").print_stats(30)
    return result


def main(dump: str, form: str, subset: str, out: str) -> None:
    from _dump import build

    if NOCHECK:
        from flopy4.mf6.package import Package

        Package._check_grid_periods = lambda self, *a, **k: None
    out_ = Path(out)
    out_.mkdir(parents=True)
    sim = run("build", lambda: build(dump, out_ / "ws", form, "dask", subset), out_)
    from flopy4.mf6.write_context import WriteContext

    context = WriteContext(array_format="binary", list_format="binary")
    run("write", lambda: sim.write(context=context), out_)


if __name__ == "__main__":
    main(*sys.argv[1:])
