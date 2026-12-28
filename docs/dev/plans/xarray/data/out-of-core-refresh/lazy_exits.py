"""Do to_grid() and to_xarray() compute a lazy botm?"""
import warnings, numpy as np, dask.array as da
from flopy4.mf6.gwf import Gwf, Npf
from flopy4.mf6.utils.grid import StructuredGrid
warnings.simplefilter("ignore"); n = [0]
def c(b): n[0] += 1; return b
g = StructuredGrid(nlay=3, nrow=4, ncol=5, delr=np.ones(5), delc=np.ones(4), top=np.ones((4, 5)), botm=da.zeros((3, 4, 5), chunks=(1, 4, 5)).map_blocks(c, meta=np.empty((0, 0, 0))))
d = {"nper": 1, **g.dims}; m = Gwf(name="m", dis=g, dims=d); p = Npf(parent=m, dims=d, k=1.0)
print("built", n[0]); m.dis.to_grid(); print("to_grid", n[0]); n[0] = 0; p.to_xarray(); print("to_xarray", n[0])
