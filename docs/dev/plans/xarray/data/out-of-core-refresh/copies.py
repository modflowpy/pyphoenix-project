"""Do the grid, its properties and DIS share one copy of the elevations; where does the peak come from?"""
import tracemalloc, threading, traceback, sys, warnings, inspect
import numpy as np, dask, dask.array as da, xarray as xr
from flopy4.mf6.gwf import Gwf
from flopy4.mf6.utils.grid import StructuredGrid, VertexGrid
from flopy.discretization import StructuredGrid as L
warnings.simplefilter("ignore"); dask.config.set(scheduler="synchronous")
NL, NR, NC = 8, 300, 400
def mk(botm): return StructuredGrid(nlay=NL, nrow=NR, ncol=NC, delr=np.ones(NC), delc=np.ones(NR), top=np.ones((NR, NC)), botm=botm)
np_botm = np.stack([np.full((NR, NC), -i - 1.0) for i in range(NL)])
g = mk(np_botm)
for c in ("z", "z_top", "z_bot"):
    print(c, "property shares with grid:", np.shares_memory(g.botm.coords[c].values, g._coords[c].values), "| dataset shares:", np.shares_memory(g.dataset[c].values, g._coords[c].values))
x = xr.DataArray(np_botm, coords={"z": g._coords["z"], "x": g._coords["x"], "y": g._coords["y"]}, dims=("layer", "row", "col"))
print("constructor shares:", np.shares_memory(x.z.values, g._coords["z"].values), "| after set_xindex:", np.shares_memory(x.set_xindex("x", __import__("xarray").indexes.PandasIndex).z.values, g._coords["z"].values))
gwf = Gwf(name="m", dis=g, dims={"nper": 1, **g.dims})
d = gwf.dis
print("dis.botm:", type(d.botm).__name__, "shares z with grid:", np.shares_memory(d.botm.coords["z"].values, g._coords["z"].values), "values:", np.shares_memory(d.botm.values, np_botm))
lz = da.from_array(np_botm, chunks=(1, NR, NC))
g = mk(lz)
for p in ("top", "botm", "delz", "idomain"):
    v = getattr(g, p); print("lazy grid", p, type(v).__name__, type(getattr(v, "data", None)).__name__)
print(inspect.getsource(L.delz.fget)); 
import flopy.discretization.grid as G
print(inspect.getsource(G.Grid.delz.fget)); print(inspect.getsource(G.Grid.cell_thickness.fget)); print(inspect.getsource(G.Grid.botm.fget))
print(inspect.getsource(xr.DataArray.set_xindex)[-300:]); print(inspect.getsource(xr.Dataset.set_xindex)[-1800:])
