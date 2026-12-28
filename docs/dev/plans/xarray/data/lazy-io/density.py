"""Active cells, and boundary cells per period, in an iMOD Python dump.

    pixi run -e dev python <this dir>/density.py DUMP
"""

import sys
from pathlib import Path

import numpy as np
import xarray as xr

sys.path.insert(0, str(Path(__file__).parent))
from _dump import dump_dir  # noqa: E402

root = dump_dir(sys.argv[1])
dis = next(xr.open_zarr(s, consolidated=False) for s in sorted(root.glob("*.zarr")) if "idomain" in xr.open_zarr(s, consolidated=False))
idom = dis.idomain.values
print("idomain values", np.unique(idom, return_counts=True))
print("active per layer", (idom > 0).sum(axis=tuple(range(1, idom.ndim))).tolist())
tot_disk = tot_mem = tot_rows = 0
for store in sorted(root.glob("*.zarr")):
    ds = xr.open_zarr(store, consolidated=False)
    disk = sum(f.stat().st_size for f in store.rglob("*") if f.is_file())
    tot_disk += disk
    tot_mem += ds.nbytes
    msg = f"{store.name:24s} disk={disk / 1e6:7.1f}MB mem={ds.nbytes / 1e6:8.1f}MB"
    grids = [n for n in ds.data_vars if ds[n].ndim == 4 and "time" in ds[n].dims]
    if grids:
        rows = ds[grids[0]].notnull().sum(dim=[d for d in ds[grids[0]].dims if d != "time"]).values
        tot_rows += rows.sum()
        msg += f" rows/period={rows.tolist()}"
    print(msg)
print(f"total disk {tot_disk / 1e6:.0f}MB, in memory {tot_mem / 1e9:.1f}GB, list rows (all periods) {tot_rows}")
