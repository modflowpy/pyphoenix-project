"""Which ways of giving a DataArray its coordinates share them."""
import numpy as np, xarray as xr
from xarray.indexes import PandasIndex
print("xarray", xr.__version__)
z = xr.DataArray(np.zeros((2, 3, 4)), dims=("layer", "row", "col"), attrs={"long_name": "z"}); x = xr.DataArray(np.arange(4.), dims=("col",)); v = np.ones((2, 3, 4))
D = ("layer", "row", "col")
s = lambda a: np.shares_memory(a.z.values, z.values)
print("DataArray:", s(xr.DataArray(v, coords={"x": x, "z": z}, dims=D)))
print("Variable:", s(xr.DataArray(v, coords={"x": x.variable, "z": z.variable}, dims=D)))
print("assign_coords:", s(xr.DataArray(v, dims=D).assign_coords({"x": x, "z": z})))
a = xr.DataArray(v, coords={"x": x.variable, "z": z.variable}, dims=D).set_xindex("x", PandasIndex)
b = xr.DataArray(v, coords={"x": x, "z": z}, dims=D).set_xindex("x", PandasIndex)
print("after set_xindex:", s(a), "identical:", a.identical(b), "isel copy:", np.shares_memory(a.isel(layer=0).z.values, z.values))
import inspect
from xarray.core import coordinates
src = inspect.getsource(coordinates.create_coords_with_default_indexes); i = src.find("copy"); print(src[max(0, i-500):i+400])
