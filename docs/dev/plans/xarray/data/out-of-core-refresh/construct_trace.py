"""Where does constructing a model on a 960K-cell grid allocate, lazy k or not?"""
import gc, tracemalloc, warnings, sys
import dask, dask.array as da, numpy as np
from flopy4.mf6.gwf import Gwf, Npf
from flopy4.mf6.utils.grid import StructuredGrid
warnings.simplefilter("ignore"); dask.config.set(scheduler="synchronous")
NL, NR, NC = (int(x) for x in (sys.argv[1:4] if len(sys.argv) > 3 else (8, 300, 400)))
def build():
    grid = StructuredGrid(nlay=NL, nrow=NR, ncol=NC, delr=np.ones(NC), delc=np.ones(NR),
                          top=np.ones((NR, NC)), botm=np.stack([np.full((NR, NC), -float(i + 1)) for i in range(NL)]))
    dims = {"nper": 1, **grid.dims}
    gwf = Gwf(name="m", dis=grid, dims=dims)
    k = da.ones((NL, NR, NC), chunks=(1, NR, NC))
    Npf(parent=gwf, dims=dims, icelltype=0, k=k)
    return gwf
build(); gc.collect()
tracemalloc.start(25)
snap0 = tracemalloc.take_snapshot()
g = build()
cur, peak = tracemalloc.get_traced_memory()
snap1 = tracemalloc.take_snapshot()
print(f"cells {NL*NR*NC:,}; one float64 array {NL*NR*NC*8/1e6:.1f} MB; current {cur/1e6:.1f} MB, peak {peak/1e6:.1f} MB")
import collections
agg = collections.Counter()
for st in snap1.compare_to(snap0, "traceback"):
    if st.size_diff < 1e5: continue
    fr = [f for f in st.traceback if "flopy4" in f.filename and "site-packages" not in f.filename]
    key = " < ".join(f"{f.filename.split('flopy4/')[-1]}:{f.lineno}" for f in fr[-3:][::-1]) or str(st.traceback[0])
    agg[key] += st.size_diff
for k, v in agg.most_common(12):
    print(f"  {v/1e6:7.1f} MB  {k}")
