"""Which flopy4 lines compute lazy chunks while building a grid, a model and NPF."""
import collections, traceback, warnings
import dask, dask.array as da, numpy as np
from flopy4.mf6.gwf import Gwf, Npf
from flopy4.mf6.utils.grid import StructuredGrid
warnings.simplefilter("ignore"); dask.config.set(scheduler="synchronous")
NL, NR, NC = 8, 30, 40
sites = collections.Counter()
def count(b):
    fr = [f for f in traceback.extract_stack() if "/flopy4/" in f.filename and "site-packages" not in f.filename]
    sites[" < ".join(f"{f.filename.split('flopy4/')[-1]}:{f.lineno}" for f in fr[::-1][:3])] += 1
    return b
def lazy(): return da.ones((NL, NR, NC), chunks=(1, NR, NC)).map_blocks(count)
grid = StructuredGrid(nlay=NL, nrow=NR, ncol=NC, delr=np.ones(NC), delc=np.ones(NR), top=np.ones((NR, NC)), botm=-lazy())
dims = {"nper": 1, **grid.dims}
gwf = Gwf(name="m", dis=grid, dims=dims)
Npf(parent=gwf, dims=dims, icelltype=0, k=lazy())
for k, v in sites.most_common(): print(v, k)
