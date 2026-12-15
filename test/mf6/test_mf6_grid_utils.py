import tracemalloc

import dask
import dask.array as dsa
import numpy as np
import pytest
import xarray as xr

from flopy4.mf6.enums import NetCDFFormat
from flopy4.mf6.gwf import Dis, Gwf, Npf
from flopy4.mf6.utils.grid import StructuredGrid, VertexGrid, get_nn
from flopy4.mf6.utils.time import Time


@pytest.mark.parametrize(
    "cellid, dims, expected",
    [
        ((7,), {"nodes": 10}, 7),
        ((1, 2), {"nlay": 2, "ncpl": 5}, 7),
        ((1, 2, 3), {"nlay": 2, "nrow": 3, "ncol": 4}, 23),
    ],
)
def test_get_nn(cellid, dims, expected):
    assert get_nn(cellid, **dims) == expected


def test_get_nn_many():
    cellids = np.array([[0, 0, 0], [0, 1, 0], [1, 2, 3]])
    nn = get_nn(cellids, nlay=2, nrow=3, ncol=4)
    np.testing.assert_array_equal(nn, [0, 4, 23])


def test_get_nn_ignores_other_dims():
    # e.g. a StructuredGrid's dims, which also has ncpl and nodes
    dims = {"nlay": 2, "nrow": 3, "ncol": 4, "ncpl": 12, "nodes": 24}
    assert get_nn((1, 2, 3), **dims) == 23
    assert get_nn((23,), **dims) == 23


def test_get_nn_out_of_range():
    with pytest.raises(ValueError):
        get_nn((0, 0, 4), nlay=2, nrow=3, ncol=4)


def test_get_nn_missing_dims():
    with pytest.raises(ValueError, match="ncpl"):
        get_nn((1, 2), nlay=2)


def test_get_nn_invalid_cellid():
    with pytest.raises(ValueError, match="Invalid cellid"):
        get_nn((1, 2, 3, 4), nlay=2, nrow=3, ncol=4)


def _botm(shape, *, lazy):
    """Layer bottoms -1, -2, ...; if lazy, a chunk per layer, which raise
    if computed."""

    def compute(block):
        raise AssertionError("computed a lazy botm")

    if lazy:
        zeros = dsa.zeros(shape, chunks=(1, *shape[1:]))
        return zeros.map_blocks(compute, dtype=float, meta=np.empty((0,) * len(shape)))
    return -np.arange(1.0, shape[0] + 1).reshape(-1, *(1 for _ in shape[1:])) * np.ones(shape)


def _structured(*, lazy, nlay=3, nrow=4, ncol=5):
    return StructuredGrid(
        nlay=nlay,
        nrow=nrow,
        ncol=ncol,
        delr=np.ones(ncol),
        delc=np.ones(nrow),
        top=np.zeros((nrow, ncol)),
        botm=_botm((nlay, nrow, ncol), lazy=lazy),
        idomain=None if lazy else np.ones((nlay, nrow, ncol), dtype=int),
    )


def _vertex(*, lazy):
    return VertexGrid(
        nlay=3,
        ncpl=2,
        vertices=[[0, 0, 0], [1, 0, 1], [2, 1, 1], [3, 1, 0], [4, 2, 1], [5, 2, 0]],
        cell2d=[[0, 0.5, 0.5, 4, 0, 1, 2, 3], [1, 1.5, 0.5, 4, 3, 2, 4, 5]],
        top=np.zeros(2),
        botm=_botm((3, 2), lazy=lazy),
        idomain=None if lazy else np.ones((3, 2), dtype=int),
    )


GRIDS = pytest.mark.parametrize("make", [_structured, _vertex])


@GRIDS
def test_lazy_botm_stays_lazy(make):
    """A grid with a lazy botm, and a model on it, are built without
    computing it, and the cells' elevations are lazy."""
    grid = make(lazy=True)
    for name in ("z", "z_top", "z_bot"):
        assert isinstance(grid.dataset[name].data, dsa.Array)
    gwf = Gwf(name="m", dis=grid, dims={"nper": 1, **grid.dims})
    assert isinstance(gwf.dis.botm.data, dsa.Array)


@GRIDS
def test_elevations_shared(make):
    """The grid's arrays, and a discretization made from it, share its
    cells' elevations."""
    grid = make(lazy=False)
    dis = Gwf(name="m", dis=grid, dims={"nper": 1, **grid.dims}).dis
    for name in ("z", "z_top", "z_bot"):
        z = grid.dataset[name].values
        for arr in (grid.botm, grid.idomain, dis.botm):
            assert np.shares_memory(arr[name].values, z)


def _lazy_dis(make, *, wrapped):
    """A model's discretization with a lazy botm and idomain, plain dask
    arrays or (as when it's made from a grid) DataArrays, and the same one
    in memory."""
    grid = make(lazy=False)
    dims = {"nper": 1, **grid.dims}
    dis, expected = (Gwf(name="m", dis=grid, dims=dims).dis for _ in range(2))
    for name in ("botm", "idomain"):
        value = getattr(grid, name)
        data = dsa.from_array(value.values, chunks=(1, *value.shape[1:]))
        setattr(dis, name, value.copy(data=data) if wrapped else data)
    return dis, expected


@GRIDS
def test_from_grid_to_dataarray(make):
    """A discretization made from a grid gives its arrays back."""
    grid = make(lazy=False)
    dis = Gwf(name="m", dis=grid, dims={"nper": 1, **grid.dims}).dis
    for name in ("top", "botm", "idomain"):
        expected = np.asarray(getattr(grid, name))
        np.testing.assert_array_equal(np.squeeze(dis.to_dataarray(name)), expected)


def test_from_grid_to_dataarray_axis_arrays():
    """delr and delc are the same from a discretization made from a grid as
    from one given plain arrays."""
    grid = _structured(lazy=False)
    dims = {"nper": 1, **grid.dims}
    dis = Gwf(name="m", dis=grid, dims=dims).dis
    plain = Dis(nlay=3, nrow=4, ncol=5, delr=np.ones(5), delc=np.ones(4))
    for name in ("delr", "delc"):
        xr.testing.assert_identical(dis.to_dataarray(name), plain.to_dataarray(name))


@pytest.fixture
def no_compute():
    """Computing a dask array is an error."""

    def get(*args, **kwargs):
        raise AssertionError("computed a lazy array")

    with dask.config.set(scheduler=get):
        yield


FORMATS = pytest.mark.parametrize(
    "make, netcdf_format",
    [
        (_structured, NetCDFFormat.STRUCTURED),
        (_structured, NetCDFFormat.LAYERED_MESH),
        (_vertex, NetCDFFormat.LAYERED_MESH),
    ],
)
WRAPPED = pytest.mark.parametrize("wrapped", [False, True], ids=["dask", "dataarray"])


@GRIDS
@WRAPPED
def test_lazy_to_grid(make, wrapped, no_compute):
    """A discretization's grid keeps its lazy arrays, and so does a
    discretization made from that grid."""
    dis, expected = _lazy_dis(make, wrapped=wrapped)
    grid = dis.to_grid()
    again = type(dis).from_grid(grid)
    for name in ("botm", "idomain"):
        data = xr.DataArray(getattr(grid, name)).data
        assert isinstance(data, dsa.Array)
        assert isinstance(xr.DataArray(getattr(again, name)).data, dsa.Array)
        with dask.config.set(scheduler="synchronous"):
            np.testing.assert_array_equal(data, getattr(expected.to_grid(), name))


@FORMATS
def test_lazy_grid_to_xarray(make, netcdf_format, no_compute):
    """A grid's dataset has lazy elevations if its botm is lazy, the same
    as in memory."""
    time = Time(perlen=[1.0], nstp=[1], tsmult=[1.0])
    dis, expected = _lazy_dis(make, wrapped=False)
    ds, expected = (d.to_grid().to_xarray(time, netcdf_format) for d in (dis, expected))
    names = [n for n in ds if n == "z" or n.startswith("z_l")]
    assert names
    for name in names:
        assert isinstance(ds[name].data, dsa.Array)
    with dask.config.set(scheduler="synchronous"):
        assert ds.identical(expected)


@GRIDS
@WRAPPED
def test_lazy_package_to_xarray(make, wrapped, no_compute):
    """Arrays on a discretization with a lazy botm get lazy elevations."""
    dis, expected = _lazy_dis(make, wrapped=wrapped)
    k = Npf(parent=dis._parent, dims={"nper": 1, **dis.to_grid().dims}, k=1.0).to_dataarray("k")
    for arr, name in (
        (k, None),
        (dis.to_dataarray("top"), "top"),
        (dis.to_dataarray("botm"), "botm"),
    ):
        for z in ("z", "z_top", "z_bot"):
            assert isinstance(arr[z].data, dsa.Array)
        if name:
            with dask.config.set(scheduler="synchronous"):
                assert arr.identical(expected.to_dataarray(name))


def test_lazy_grid_memory():
    """Memory to build a model on a grid with a lazy botm doesn't grow with
    the number of layers."""

    nrow = ncol = 100

    def peak(nlay):
        tracemalloc.start()
        try:
            grid = _structured(lazy=True, nlay=nlay, nrow=nrow, ncol=ncol)
            Gwf(name="m", dis=grid, dims={"nper": 1, **grid.dims})
            return tracemalloc.get_traced_memory()[1]
        finally:
            tracemalloc.stop()

    peak(4)  # first use
    added = (64 - 4) * nrow * ncol * np.dtype(float).itemsize
    assert peak(64) - peak(4) < added / 4
