"""Profile the NetCDF export of a model from an iMOD Python dump, from dask
(the input file only, not the package files).

    pixi run -e dev python <this dir>/profile_netcdf.py DUMP SUBSET OUT

Run from the bench-check worktree. Prints seconds, peak RSS, zarr chunk reads,
the export's variables with their chunks, and the top functions by
cumulative time (unless NOPROF is set). SYNC=1 runs dask single-threaded.
"""

import cProfile
import os
import pstats
import resource
import sys
import time
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

import zarr.core.array as za  # noqa: E402

if os.environ.get("SYNC"):
    import dask

    dask.config.set(scheduler="synchronous")
READS: Counter = Counter()
_orig = za.Array.__getitem__


def _counting(self, sel):
    READS[self.path or self.name] += 1
    return _orig(self, sel)


za.Array.__getitem__ = _counting

from _dump import build  # noqa: E402

from flopy4.mf6.netcdf import NetCDFModel  # noqa: E402

dump, subset, out = sys.argv[1], sys.argv[2], Path(sys.argv[3])
out.mkdir(parents=True)
sim = build(dump, out / "ws", "grid", "dask", subset)
(gwf,) = sim.models
t0 = time.perf_counter()
ds = NetCDFModel.from_model(gwf, grid=gwf.dis.to_grid(), time=sim.time).to_xarray()
print(f"dataset: {time.perf_counter() - t0:.2f} s")
for name, v in ds.data_vars.items():
    if hasattr(v.data, "dask"):
        print(f"  {name} {v.shape} chunks {v.data.chunksize} {len(v.data.__dask_graph__())} tasks")
prof = cProfile.Profile()
READS.clear()
t0 = time.perf_counter()
if os.environ.get("NOPROF"):
    ds.to_netcdf(out / "model.input.nc")
else:
    prof.runcall(ds.to_netcdf, out / "model.input.nc")
dt = time.perf_counter() - t0
peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1e9  # bytes on macOS
size = (out / "model.input.nc").stat().st_size / 1e9
print(f"to_netcdf: {dt:.2f} s, peak RSS {peak:.2f} GB, {size:.2f} GB written, {sum(READS.values())} zarr reads")
if not os.environ.get("NOPROF"):
    prof.dump_stats(out / "netcdf.prof")
    pstats.Stats(prof).sort_stats("tottime").print_stats(20)
