"""Every scalar (0-d variable) in each store of an iMOD Python dump.

    pixi run -e dev python <this dir>/scalars.py DUMP
"""

import sys
from pathlib import Path

import xarray as xr

for store in sorted(Path(sys.argv[1]).rglob("*.zarr")):
    ds = xr.open_zarr(store, consolidated=False)
    print(store.name, {k: v.values.item() for k, v in ds.variables.items() if v.ndim == 0})
