"""Chunks computed and peak memory for each step of the NetCDF input export,
and whether the file matches the one written from numpy arrays.

Run from a worktree: python netcdf_audit.py <scratch dir>
"""

import collections, gc, sys, tempfile, traceback, tracemalloc, warnings
from pathlib import Path

import dask
import dask.array as da
import numpy as np
import xarray as xr

from flopy4.mf6.enums import NetCDFFormat
from flopy4.mf6.gwf import Dis, Gwf, Ic, Npf, Rcha, Rivg, Welg
from flopy4.mf6.netcdf import NetCDFModel
from flopy4.mf6.utils.time import Time

dask.config.set(scheduler="synchronous")
warnings.simplefilter("ignore")
sites = collections.Counter()
P = 6


def values(shape, n, loc=None):
    """Distinct values by cell and by array, for the part of the array at `loc`."""
    loc = loc or [(0, d) for d in shape]
    idx = np.ogrid[tuple(slice(*r) for r in loc)]
    return sum((i * int(np.prod(shape[k + 1:])) for k, i in enumerate(idx)), 0.0) + n * 1e6 + 1.0


def _gen(block, shape=None, n=0, block_info=None):
    if not block.size or block_info is None:
        return block
    fr = [f for f in traceback.extract_stack() if "/flopy4/" in f.filename]
    sites[f"{Path(fr[-1].filename).name}:{fr[-1].name}" if fr else "?"] += 1
    return values(shape, n, block_info[0]["array-location"])


class Arrays:
    """Makes the arrays of one model, numbered in order, so that a lazy and a
    numpy model hold the same values."""

    def __init__(self, lazy):
        self.lazy, self.n = lazy, 0

    def __call__(self, shape, chunks):
        self.n += 1
        if not self.lazy:
            return values(shape, self.n)
        return da.zeros(shape, chunks=chunks).map_blocks(_gen, shape=shape, n=self.n, dtype=float)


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
    print(f"    {label:<12} chunks {sum(sites.values()):>4}/{total:<4} peak {peak / 1e6:7.1f} MB{err}  "
          + ", ".join(f"{k} x{v}" for k, v in sites.most_common(3)), flush=True)
    return out


def cases(shape, wrap):
    l = (1, *shape[1:])
    w = lambda s, c=l: wrap(s, c)
    return {
        "npf+ic": (3 * shape[0], lambda m: (
            Npf(parent=m, k=w(shape), k33=w(shape), icelltype=np.zeros(shape, int)),
            Ic(parent=m, strt=w(shape)))),
        "rcha": (P, lambda m: Rcha(parent=m, recharge={p: w(l) for p in range(P)})),
        "welg": (P * shape[0], lambda m: Welg(parent=m, q={p: w(shape) for p in range(P)})),
        "rivg carried": ((P + 2) * shape[0], lambda m: Rivg(parent=m,
            stage={p: w(shape) for p in range(P)}, cond={0: w(shape)}, rbot={0: w(shape)})),
    }


def run(shape, root, quiet=False):
    nlay, nrow, ncol = shape
    for name in cases(shape, Arrays(True)):
        for fmt in (NetCDFFormat.STRUCTURED, NetCDFFormat.LAYERED_MESH):
            files = []
            for kind, wrap in (("dask", Arrays(True)), ("numpy", Arrays(False))):
                total, build = cases(shape, wrap)[name]
                gwf = Gwf(name="m", dis=Dis(nlay=nlay, nrow=nrow, ncol=ncol, delr=np.ones(ncol),
                          delc=np.ones(nrow), top=np.ones((nrow, ncol)),
                          botm=np.arange(nlay)[:, None, None] * -1.0 * np.ones(shape)), dims={"nper": P})
                build(gwf)
                time = Time(perlen=[1.0] * P, nstp=[1] * P, tsmult=[1.0] * P)
                grid = gwf.dis.to_grid()
                print(f"  {name}, {fmt.name.lower()}, {kind}")
                m = measure("from_model", lambda: NetCDFModel.from_model(gwf, fmt, grid=grid, time=time), total)
                ds = measure("to_xarray", m.to_xarray, total)
                path = root / f"{len(files)}.nc"
                measure("to_netcdf", lambda: m.to_netcdf(path), total)
                with xr.open_dataset(path) as d:
                    d.load()
                d.attrs.pop("history")
                enc = {k: {e: v.encoding.get(e) for e in ("_FillValue", "dtype", "chunksizes")} for k, v in d.variables.items()}
                files.append((d, enc))
            same = files[0][0].identical(files[1][0]) and repr(files[0][1]) == repr(files[1][1])
            print(f"    file {'identical' if same else 'DIFFERS'}")


if __name__ == "__main__":
    root = Path(tempfile.mkdtemp(dir=sys.argv[1]))
    print("warmup"); run((2, 3, 4), root)
    print("full"); run((8, 200, 250), root)
