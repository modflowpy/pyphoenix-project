"""Chunks of a lazy botm/idomain computed by each grid step, for DIS and DISV.
Two layers, one chunk each, so 2 means the whole array once."""
import warnings, collections
import numpy as np, dask, dask.array as da
from flopy4.mf6.gwf import Dis, Disv
from flopy4.mf6.utils.grid import StructuredGrid, VertexGrid
from flopy4.mf6.utils.time import Time
warnings.simplefilter("ignore"); dask.config.set(scheduler="synchronous")
n = collections.Counter()
def lazy(name, a):
    def f(b): n[name] += 1; return b
    return da.from_array(a, chunks=(1, *a.shape[1:])).map_blocks(f, dtype=a.dtype, meta=np.empty((0,) * a.ndim, a.dtype))
def step(label, fn):
    n.clear()
    try: r = fn()
    except Exception as e: print(f"  {label:28} {type(e).__name__}: {e}"); return
    print(f"  {label:28} botm {n['botm']} idomain {n['idomain']}"); return r
time = Time(perlen=[1.0], nstp=[1], tsmult=[1.0])
bot = -np.arange(1.0, 25).reshape(2, 3, 4)
def arrays(shape): return dict(botm=lazy("botm", bot.reshape(shape)), idomain=lazy("idomain", np.ones(shape, int)))
def dis(): return Dis(nlay=2, nrow=3, ncol=4, **arrays((2, 3, 4)))
def disv():
    v = [(j * 13 + i, float(i), float(j)) for j in range(2) for i in range(13)]
    c = [(i, i + .5, .5, 5, (i, i + 1, i + 14, i + 13, i)) for i in range(12)]
    return Disv(nlay=2, ncpl=12, nvert=26, top=0.0, vertices=v, cell2d=c, **arrays((2, 12)))
for make, cls, fmts in ((dis, StructuredGrid, ("structured", "layered")), (disv, VertexGrid, ("layered",))):
    print(make.__name__); d = step("construct", make)
    step("from_dis", lambda: cls.from_dis(d))
    g = step("to_grid", d.to_grid)
    for f in fmts: step(f"grid.to_xarray {f}", lambda: g.to_xarray(modeltime=time, netcdf_format=f))
    for p in ("top", "botm", "idomain", "delz"): step(p, lambda: getattr(g, p))
    step("from_grid", lambda: type(d).from_grid(g))
    step("top_botm", lambda: g.top_botm); step("zcellcenters", lambda: g.zcellcenters)
    step("cell_thickness", lambda: g.cell_thickness)
    step("intersect z", lambda: g.intersect(1.2, .5, z=-3.5))
