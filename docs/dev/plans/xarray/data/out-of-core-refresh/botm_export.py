"""Export a model with a lazy botm to netCDF: chunks read, peak memory per
step, and whether the file matches a numpy botm's. Arg: a scratch directory."""
import sys, tracemalloc, warnings, pathlib
import numpy as np, dask, dask.array as da, xarray as xr
from flopy4.mf6.gwf import Dis, Disv, Gwf
from flopy4.mf6.netcdf import NetCDFModel
from flopy4.mf6.utils.time import Time
warnings.simplefilter("ignore"); dask.config.set(scheduler="synchronous")
out = pathlib.Path(sys.argv[1]); n = [0]; nlay, nrow, ncol = 100, 100, 200; ncpl = nrow * ncol
def block(shape, k): return np.random.default_rng(k).random(shape) - k * 2.0 - 2
def lazy(shape):
    def f(block_info=None):
        n[0] += 1; return block((1, *shape), block_info[None]["chunk-location"][0])
    return da.map_blocks(f, chunks=((1,) * nlay, *((s,) for s in shape)), dtype=float, meta=np.empty((0,) * (1 + len(shape))))
def dis(b): return Dis(nlay=nlay, nrow=nrow, ncol=ncol, botm=b)
def disv(b):
    nx = ncol + 1
    v = [(j * nx + i, float(i), float(j)) for j in range(nrow + 1) for i in range(nx)]
    c = []
    for j in range(nrow):
        for i in range(ncol):
            a = j * nx + i; c.append((j * ncol + i, i + .5, j + .5, (a, a + 1, a + nx + 1, a + nx, a)))
    return Disv(nlay=nlay, ncpl=ncpl, nvert=len(v), top=0.0, vertices=v, cell2d=[Disv.Cell2d(icell2d=q, xc=x, yc=y, icvert=iv) for q, x, y, iv in c], botm=b)
def run(make, b, fmt, path):
    g = Gwf(name="m", dis=make(b)); peaks = []; n[0] = 0
    def step(fn):
        tracemalloc.start(); r = fn(); peaks.append(round(tracemalloc.get_traced_memory()[1] / 1e6)); tracemalloc.stop(); return r
    gr = step(g.dis.to_grid)
    m = step(lambda: NetCDFModel.from_model(g, netcdf_format=fmt, grid=gr, time=Time(perlen=[1.0], nstp=[1], tsmult=[1.0])))
    step(lambda: m.to_netcdf(path)); return n[0], peaks
print(f"botm is {nlay * ncpl * 8 / 1e6:.0f} MB in {nlay} chunks; peaks in MB: to_grid, from_model, to_netcdf")
for make, shape, fmts in ((dis, (nrow, ncol), ("structured", "layered")), (disv, (ncpl,), ("layered",))):
    for fmt in fmts:
        b = lazy(shape); a, c = out / "lazy.nc", out / "np.nc"
        for p in (a, c): p.unlink(missing_ok=True)
        r = run(make, b, fmt, a); q = run(make, b.compute(), fmt, c)
        with xr.open_dataset(a) as x, xr.open_dataset(c) as y:
            x.attrs.pop("history"); y.attrs.pop("history")  # creation time
            same = x.identical(y)
        print(f"{make.__name__:5}{fmt:11} lazy: {r[0]} chunks, peaks {r[1]}; numpy peaks {q[1]}; files identical: {same}")
