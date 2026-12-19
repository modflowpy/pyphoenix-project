"""The NetCDF export of dask arrays computes nothing until the file is
written, and writes the file numpy arrays do."""

import numpy as np
import pytest
import xarray as xr

from flopy4.mf6.constants import FILL_DNODATA as NO
from flopy4.mf6.enums import NetCDFFormat
from flopy4.mf6.gwf import Dis, Disv, Gwf, Ic, Npf, Rcha, Rivg
from flopy4.mf6.netcdf import NetCDFModel, NetCDFParam
from flopy4.mf6.utils.time import Time

da = pytest.importorskip("dask.array")

NLAY, NROW, NCOL = SHAPE = (2, 3, 4)
LAYER = (1, NROW, NCOL)
NPER = 3
FORMATS = [NetCDFFormat.STRUCTURED, NetCDFFormat.LAYERED_MESH]


class Source:
    """Makes lazy arrays from numpy ones, counting the chunks computed."""

    def __init__(self):
        self.computed = 0

    def lazy(self, values, chunks):
        def read(block):
            self.computed += 1
            return block

        return da.from_array(values, chunks=chunks).map_blocks(
            read, dtype=values.dtype, meta=np.empty((0,) * values.ndim, values.dtype)
        )


@pytest.fixture
def source():
    return Source()


def _values(start):
    return np.arange(start, start + np.prod(SHAPE), dtype=float).reshape(SHAPE)


def _gwf(wrap, chunks=LAYER):
    """A model whose arrays `wrap` makes."""
    dis = Dis(nlay=NLAY, nrow=NROW, ncol=NCOL, botm=np.array([-1.0, -2.0]))
    gwf = Gwf(name="m", dis=dis, dims={"nper": NPER})
    Npf(parent=gwf, k=wrap(_values(1.0), chunks), icelltype=wrap(_values(0).astype(int), chunks))
    Ic(parent=gwf, strt=wrap(_values(100.0), chunks))
    Rcha(
        parent=gwf,
        auxiliary=["conc"],
        recharge={0: wrap(_values(1)[:1], chunks), 2: wrap(_values(2)[:1], chunks)},
        aux={0: {"conc": wrap(_values(3)[:1], chunks)}},
    )
    stage = np.where(_values(0) % 3 == 0, _values(200.0), NO)
    Rivg(
        parent=gwf,
        stage={0: wrap(stage, chunks), 1: wrap(stage[::-1], chunks)},
        cond={0: wrap(stage + 1, chunks)},
        rbot={0: wrap(stage - 1, chunks)},
    )
    return gwf


def _export(gwf, netcdf_format):
    time = Time(perlen=[1.0] * NPER, nstp=[1] * NPER, tsmult=[1.0] * NPER)
    return NetCDFModel.from_model(gwf, netcdf_format, grid=gwf.dis.to_grid(), time=time)


def _read(path):
    with xr.open_dataset(path, decode_cf=False) as ds:
        ds.load()
    ds.attrs.pop("history")
    return ds


@pytest.mark.parametrize("netcdf_format", FORMATS)
def test_export_computes_nothing(source, netcdf_format):
    ds = _export(_gwf(source.lazy), netcdf_format).to_xarray()
    assert source.computed == 0
    assert any(v.chunks for v in ds.variables.values())


@pytest.mark.parametrize("netcdf_format", FORMATS)
def test_write_reads_each_chunk_once(source, tmp_path, netcdf_format):
    _export(_gwf(source.lazy), netcdf_format).to_netcdf(tmp_path / "m.nc")
    assert source.computed == 3 * NLAY + 3 + 4 * NLAY


@pytest.mark.parametrize("chunks", [LAYER, (2, 2, 3)])
@pytest.mark.parametrize("netcdf_format", FORMATS)
def test_file_matches_numpy(source, tmp_path, netcdf_format, chunks):
    files = []
    for wrap in (lambda v, _: v, source.lazy):
        gwf = _gwf(wrap, chunks)
        _export(gwf, netcdf_format).to_netcdf(path := tmp_path / f"{len(files)}.nc")
        files.append(_read(path))
    xr.testing.assert_identical(*files)
    for name, var in files[0].variables.items():
        assert files[1][name].dtype == var.dtype


def test_mesh_layer_reads_its_own_chunk(source):
    ds = _export(_gwf(source.lazy), NetCDFFormat.LAYERED_MESH).to_xarray()
    np.testing.assert_array_equal(ds["npf_k_l2"], _values(1.0)[1].ravel())
    assert source.computed == 1


def test_vertex_grid(source):
    ncpl = 5
    k = np.arange(1.0, NLAY * ncpl + 1)
    verts = [(i, float(i), float(i % 2)) for i in range(ncpl + 2)]
    cells = [(i, i + 0.5, 0.5, 3, i, i + 1, i + 2) for i in range(ncpl)]
    dis = Disv(
        nlay=NLAY,
        ncpl=ncpl,
        nvert=len(verts),
        top=np.zeros(ncpl),
        botm=-np.ones((NLAY, ncpl)) * [[1], [2]],
        vertices=verts,
        cell2d=cells,
    )
    gwf = Gwf(name="m", dis=dis)
    Npf(parent=gwf, k=source.lazy(k, 5))
    ds = NetCDFModel.from_model(gwf, NetCDFFormat.LAYERED_MESH).to_xarray()
    assert source.computed == 0
    np.testing.assert_array_equal(ds["npf_k_l2"], k[ncpl:])


def test_data_must_be_an_array():
    context = {
        "modelname": "m",
        "package_name": "npf",
        "package_type": "gwf-npf",
        "gridtype": "structured",
        "dims": [1, *SHAPE],
    }
    param = NetCDFParam.from_dict({"name": "k"}, context=context)
    with pytest.raises(ValueError, match="data"):
        NetCDFParam.model_validate(param.model_dump() | {"data": "abc"}, context=context)
