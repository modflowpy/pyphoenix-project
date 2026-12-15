"""Period arrays given as dask arrays stay lazy, and hold the values numpy
ones do."""

from pathlib import Path

import numpy as np
import pytest

from flopy4.mf6.constants import FILL_DNODATA as NO
from flopy4.mf6.gwf import Dis, Gwf, Rcha, Rivg, Welg
from flopy4.mf6.netcdf import NetCDFModel
from flopy4.mf6.period_arrays import split_periods
from flopy4.mf6.period_state import period_states
from flopy4.mf6.utils.time import Time
from flopy4.mf6.write_context import WriteContext

da = pytest.importorskip("dask.array")

NLAY, NROW, NCOL = SHAPE = (2, 3, 4)
LAYER = (1, NROW, NCOL)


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


def _gwf(nper=3):
    dis = Dis(nlay=NLAY, nrow=NROW, ncol=NCOL, botm=np.array([-1.0, -2.0]))
    return Gwf(name="m", dis=dis, dims={"nper": nper})


def _stress(nper=3):
    """Values in the lower layer's first row only."""
    q = np.full((nper, *SHAPE), NO)
    q[:, 1, 0] = np.arange(1.0, nper * NCOL + 1).reshape(nper, NCOL)
    return q


def test_dense_input_reads_until_each_period_has_a_value(source):
    """Finding the periods given in a dense array reads a chunk along the
    cells at a time, for the periods with no value yet."""
    q = np.ones((3, *SHAPE))
    assert list(split_periods(source.lazy(q, (1, *LAYER)))) == [0, 1, 2]
    assert source.computed == 3

    source.computed = 0
    q[1, 0] = NO
    assert list(split_periods(source.lazy(q, (1, *LAYER)))) == [0, 1, 2]
    assert source.computed == 4


def test_dense_input_chunk_over_periods_read_once(source):
    q = np.ones((3, *SHAPE))
    q[1] = NO
    periods = split_periods(source.lazy(q, q.shape))
    assert list(periods) == [0, 2]
    assert source.computed == 1


def test_dense_input_matches_numpy(source):
    q = _stress()
    q[1] = NO
    lazy = split_periods(source.lazy(q, (2, 1, 2, 3)))
    for kper, values in split_periods(q).items():
        np.testing.assert_array_equal(lazy.pop(kper), values)
    assert not lazy


@pytest.mark.parametrize("fill_forward", [True, False])
def test_layer_arrays_stay_lazy(source, fill_forward):
    r = np.arange(24.0).reshape(2, *LAYER)
    expected, lazy = (
        Rcha(recharge={0: a, 2: b}).period_array("recharge", nper=4, fill_forward=fill_forward)
        for a, b in (r, [source.lazy(a, (1, 2, NCOL)) for a in r])
    )
    assert isinstance(lazy, da.Array)
    assert source.computed == 0
    np.testing.assert_array_equal(lazy, expected)
    assert lazy.dtype == expected.dtype


def test_one_lazy_period_among_numpy_and_constants(source):
    rcha = Rcha(
        parent=_gwf(4),
        recharge={0: 0.1, 1: source.lazy(np.full(LAYER, 0.2), LAYER), 3: np.full(LAYER, 0.3)},
    )
    out = rcha.to_dataarray("recharge")
    assert source.computed == 0
    assert out.values[:, 0, 0, 0].tolist() == [0.1, 0.2, 0.2, 0.3]


def test_to_xarray_stays_lazy(source):
    stage = source.lazy(_stress(), (1, 1, NROW, NCOL))
    riv = Rivg(
        parent=_gwf(),
        stage={k: stage[k] for k in range(3)},
        cond={0: stage[0] * 2},
        rbot={0: stage[0] / 2},
    )
    ds = riv.to_xarray()
    assert source.computed == 0
    np.testing.assert_array_equal(ds.stage.values, _stress())


def test_grid_array_given_reads_its_own_chunks(source):
    """One layer of an array given in a block reads that layer only."""
    welg = Welg(parent=_gwf(), q={k: source.lazy(v, LAYER) for k, v in enumerate(_stress())})
    q = welg.to_dataarray("q")
    q.isel(kper=1, layer=1).values
    assert source.computed == 1


def test_grid_states_match_numpy():
    """Blocks given at random, whether or not their boundary cells agree,
    hold the values numpy blocks do."""
    rng = np.random.default_rng(0)
    tags = ["stage", "cond", "aux:a"]
    shapes = dict.fromkeys([*tags, "aux:never"], (12,))
    for _ in range(60):
        active = rng.random(12) > 0.2 if rng.random() < 0.7 else None
        blocks: dict = {}
        for kper in range(5):
            if rng.random() < 0.3:
                continue
            block = blocks[kper] = {}
            for tag in rng.permutation(tags):
                if (pick := rng.random()) < 0.1:
                    block[tag] = None
                elif pick < 0.2:
                    block[tag] = np.asarray(rng.random())
                elif pick < 0.7:
                    block[tag] = np.where(rng.random(12) < 0.4, NO, rng.random(12))
        lazy = {
            k: {
                t: v if v is None or v.ndim == 0 or rng.random() < 0.3 else da.from_array(v, 5)
                for t, v in block.items()
            }
            for k, block in blocks.items()
        }
        expected = period_states(blocks, "grid", 5, shapes, active)
        out = period_states(lazy, "grid", 5, shapes, active)
        assert list(out) == list(expected)
        for tag in expected:
            np.testing.assert_array_equal(out[tag], expected[tag])


@pytest.mark.parametrize("array_format", ["internal", "open/close", "binary"])
def test_write_reads_each_chunk_once(source, tmp_path, array_format):
    q = {k: source.lazy(v, LAYER) for k, v in enumerate(_stress())}
    welg = Welg(parent=_gwf(), q=q, filename=tmp_path / "m.welg")
    welg.write(context=WriteContext(array_format=array_format))
    assert source.computed == 3 * NLAY


def test_write_matches_numpy(tmp_path, source):
    text = []
    for wrap in (np.asarray, lambda v: source.lazy(v, LAYER)):
        welg = Welg(parent=_gwf(), q={k: wrap(v) for k, v in enumerate(_stress())})
        welg.filename = tmp_path / "m.welg"
        welg.write()
        text.append(Path(welg.filename).read_text().split())
    assert text[0] == text[1]


def test_write_period_with_no_values(source, tmp_path):
    """A lazy period with no stress in any cell is written as given, where a
    numpy one is an empty block. MF6 reads both as no stress."""
    q = {0: source.lazy(_stress()[0], LAYER), 1: source.lazy(np.full(SHAPE, NO), LAYER)}
    welg = Welg(parent=_gwf(), q=q, filename=tmp_path / "m.welg")
    welg.write()
    period = (tmp_path / "m.welg").read_text().lower().split("begin period 2")[1]
    values = [float(v) for v in period.split("end period")[0].split() if v[0].isdigit()]
    assert values.count(NO) == np.prod(SHAPE)
    assert source.computed == 2 * NLAY


def test_netcdf_reads_each_chunk_once(source):
    """Arrays in a block share its boundary cells, read once for all."""
    stage = source.lazy(_stress(), (1, 1, NROW, NCOL))
    gwf = _gwf()
    Rivg(
        parent=gwf,
        stage={k: stage[k] for k in range(3)},
        cond={0: source.lazy(_stress()[0] + 1, LAYER)},
        rbot={0: source.lazy(_stress()[0] - 1, LAYER)},
    )
    NetCDFModel.from_model(gwf, time=Time(perlen=[1.0] * 3, nstp=[1] * 3, tsmult=[1.0] * 3))
    assert source.computed == 5 * NLAY
