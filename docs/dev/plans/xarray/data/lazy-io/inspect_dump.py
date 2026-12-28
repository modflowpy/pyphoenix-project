"""Summarize every zarr store in an iMOD Python dump: dims, dtypes, chunks, sizes.

    pixi run -e dev python inspect_dump.py DUMP
"""
import sys
from pathlib import Path
import xarray as xr

root = Path(sys.argv[1])
for store in sorted(root.rglob("*.zarr")):
    ds = xr.open_zarr(store, consolidated=False)
    print(f"== {store.relative_to(root)}  dims={dict(ds.sizes)}  nbytes={ds.nbytes/1e6:.1f}MB")
    for name, v in ds.variables.items():
        enc = v.encoding
        chunks = enc.get("chunks") or enc.get("preferred_chunks")
        extra = ""
        if v.size and v.size < 10 and v.dtype.kind in "iufbUSO":
            extra = f" = {v.values.tolist()}"
        print(f"   {name:32s} {str(v.dims):40s} {str(v.dtype):10s} chunks={chunks}{extra}")
    if ds.attrs:
        print("   attrs:", ds.attrs)
