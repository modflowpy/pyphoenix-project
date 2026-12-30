"""What checking lazy periods adds to a write: chunks read, time and peak.
RIVG from a Zarr-like store on disk (npy memmaps), 3 fields, 4 periods.

Run from a worktree: python period_check_cost.py <scratch dir>
"""

import sys, tempfile, time, tracemalloc, warnings
from pathlib import Path

import dask.array as da
import numpy as np

from flopy4.mf6.gwf import Dis, Gwf, Rivg
from flopy4.mf6.write_context import WriteContext

warnings.simplefilter("ignore")
root = Path(tempfile.mkdtemp(dir=sys.argv[1]))
NLAY, NROW, NCOL = SHAPE = (10, 500, 500)
NPER = 4
reads = 0
rng = np.random.default_rng(0)
fields = {}
for n in ("stage", "cond", "rbot"):
    np.save(root / f"{n}.npy", rng.random((NPER, *SHAPE)))
    src = np.load(root / f"{n}.npy", mmap_mode="r")

    def read(b):
        global reads
        reads += 1
        return b

    fields[n] = {k: da.from_array(src[k], chunks=(1, NROW, NCOL)).map_blocks(
        read, dtype=float, meta=np.empty((0, 0, 0))) for k in range(NPER)}
gwf = Gwf(name="m", dis=Dis(nlay=NLAY, nrow=NROW, ncol=NCOL, botm=-np.arange(1.0, NLAY + 1)), dims={"nper": NPER})
riv = Rivg(parent=gwf, **fields)
riv.filename = root / "m.rivg"


def measure(label, fn):
    global reads
    reads = 0
    t = time.perf_counter(); fn(); t = time.perf_counter() - t
    n = reads
    tracemalloc.start(); fn(); peak = tracemalloc.get_traced_memory()[1]; tracemalloc.stop()
    print(f"{label:<14} {n:>4} chunks read  {t:6.2f} s  peak {peak / 1e6:6.1f} MB", flush=True)


print(f"{np.prod(SHAPE) * 8 / 1e6:.0f} MB per array and period, {3 * NPER * NLAY} chunks")
measure("check alone", riv._check_lazy_periods)
for f in ("binary", "internal"):
    measure(f"write {f}", lambda: riv.write(context=WriteContext(array_format=f)))
