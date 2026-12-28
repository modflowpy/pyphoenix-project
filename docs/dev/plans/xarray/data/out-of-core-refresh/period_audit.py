"""Chunks computed and peak memory for each operation on lazy period arrays.

Run from a worktree: python period_audit.py <scratch dir>
"""

import collections, gc, sys, tempfile, traceback, tracemalloc, warnings
from pathlib import Path

import dask
import dask.array as da
import numpy as np

from flopy4.mf6.gwf import Dis, Gwf, Rcha, Rivg, Welg
from flopy4.mf6.netcdf import NetCDFModel
from flopy4.mf6.utils.time import Time
from flopy4.mf6.write_context import WriteContext

dask.config.set(scheduler="synchronous")
warnings.simplefilter("ignore")
sites = collections.Counter()


def _gen(block, block_info=None):
    if block.size and block_info is not None:
        fr = [f for f in traceback.extract_stack() if "/flopy4/" in f.filename]
        sites[f"{Path(fr[-1].filename).name}:{fr[-1].name}" if fr else "?"] += 1
    return block + 1.5


def lazy(shape, chunks):
    return da.zeros(shape, chunks=chunks).map_blocks(_gen, dtype=float)


def measure(label, fn, total):
    sites.clear()
    gc.collect()
    tracemalloc.start()
    err, out = "", None
    try:
        out = fn()
    except Exception as e:
        err = f" !! {type(e).__name__}: {str(e)[:90]}"
    peak = tracemalloc.get_traced_memory()[1]
    tracemalloc.stop()
    print(f"  {label:<24} chunks {sum(sites.values()):>4}/{total:<4} peak {peak / 1e6:7.1f} MB{err}  "
          + ", ".join(f"{k} x{v}" for k, v in sites.most_common(3)), flush=True)
    return out


root = Path(tempfile.mkdtemp(dir=sys.argv[1]))


def run(name, cls, kw, shape, nper, total):
    nlay, nrow, ncol = shape
    print(name)
    gwf = Gwf(name="m", dis=Dis(nlay=nlay, nrow=nrow, ncol=ncol, delr=np.ones(ncol), delc=np.ones(nrow),
              top=np.ones((nrow, ncol)), botm=np.arange(nlay)[:, None, None] * -1.0 * np.ones(shape)),
              dims={"nper": nper})
    pkg = measure("construct", lambda: cls(parent=gwf, **kw()), total)
    if pkg is None:
        return
    pkg.filename = root / f"{name.split()[0]}.txt"
    measure("to_xarray", pkg.to_xarray, total)
    measure("no fill forward", lambda: pkg.period_array(next(iter(kw())), fill_forward=False), total)
    for f in ("internal", "open/close", "binary"):
        measure(f"write {f}", lambda: pkg.write(context=WriteContext(array_format=f)), total)
    measure("netcdf from_model", lambda: NetCDFModel.from_model(gwf, time=Time(perlen=[1.0] * nper, nstp=[1] * nper, tsmult=[1.0] * nper)), total)


if __name__ == "__main__":
    S, L = (8, 200, 250), (1, 200, 250)
    P = 6
    for label, shape in (("warmup", (2, 3, 4)), ("", S)):
        l = (1, *shape[1:])
        run(f"rcha{label} dict", Rcha, lambda: {"recharge": {p: lazy(l, l) for p in range(P)}}, shape, P, P)
        run(f"rchad{label} dense", Rcha, lambda: {"recharge": lazy((P, *l), (1, *l))}, shape, P, P)
        run(f"rchas{label} dense, chunk over periods", Rcha, lambda: {"recharge": lazy((P, *l), (P, *l))}, shape, P, 1)
        run(f"welg{label} dict", Welg, lambda: {"q": {p: lazy(shape, l) for p in range(P)}}, shape, P, P * shape[0])
        run(f"welgd{label} dense", Welg, lambda: {"q": lazy((P, *shape), (1, *l))}, shape, P, P * shape[0])
        run(f"rivg{label} cond, rbot once", Rivg, lambda: {"stage": {p: lazy(shape, l) for p in range(P)},
            "cond": {0: lazy(shape, l)}, "rbot": {0: lazy(shape, l)}}, shape, P, (P + 2) * shape[0])
