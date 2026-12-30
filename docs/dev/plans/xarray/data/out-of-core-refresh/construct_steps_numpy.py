"""Peak and retained memory for each step of building a model, with lazy botm and k."""
import gc, tracemalloc, warnings, sys
import dask, dask.array as da, numpy as np
from flopy4.mf6.gwf import Gwf, Npf
from flopy4.mf6.utils.grid import StructuredGrid
warnings.simplefilter("ignore"); dask.config.set(scheduler="synchronous")
NL, NR, NC = 8, 300, 400
A = NL * NR * NC * 8 / 1e6
computes = 0
def count(b):
    global computes; computes += 1; return b
def lazy(): return da.ones((NL, NR, NC), chunks=(1, NR, NC)).map_blocks(count)
def step(name, f):
    global computes
    computes = 0; gc.collect(); tracemalloc.start(); r = f(); c, p = tracemalloc.get_traced_memory(); tracemalloc.stop()
    print(f"{name:28} peak {p/1e6:6.1f} MB ({p/1e6/A:4.1f}x)  retained {c/1e6:6.1f} MB ({c/1e6/A:4.1f}x)  chunks computed {computes}")
    return r
print(f"grid {NL}x{NR}x{NC}; one float64 array {A:.1f} MB")
for _ in range(2):  # second pass excludes first-use costs
    grid = step("StructuredGrid, numpy botm", lambda: StructuredGrid(nlay=NL, nrow=NR, ncol=NC, delr=np.ones(NC), delc=np.ones(NR), top=np.ones((NR, NC)), botm=-np.ones((NL, NR, NC))))
    dims = {"nper": 1, **grid.dims}
    gwf = step("Gwf(dis=grid)", lambda: Gwf(name="m", dis=grid, dims=dims))
    step("Npf, lazy k, icelltype=0", lambda: Npf(parent=gwf, dims=dims, icelltype=0, k=lazy()))
    step("Npf, lazy k and icelltype", lambda: Npf(parent=gwf, dims=dims, icelltype=lazy().astype(int), k=lazy()))
    print()
