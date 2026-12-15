"""Grid packages' period arrays given as dask arrays are checked when the
package is written, as numpy ones are when it's made."""

import numpy as np
import pytest

from flopy4.mf6.constants import FILL_DNODATA as NO
from flopy4.mf6.gwf import Dis, Gwf, Rivg, Welg
from flopy4.mf6.period_arrays import check_grid_periods

da = pytest.importorskip("dask.array")

ALL = np.ones(4)
TWO = np.array([1.0, 1.0, NO, NO])
NONE = np.full(4, NO)


class Source:
    """Makes lazy arrays from numpy ones, counting the chunks computed."""

    def __init__(self):
        self.computed = 0

    def lazy(self, values):
        def read(block):
            self.computed += 1
            return block

        return da.from_array(values, chunks=2).map_blocks(
            read, dtype=float, meta=np.empty(0, float)
        )


@pytest.fixture
def source():
    return Source()


def _rivg(tmp_path, **fields):
    dis = Dis(nlay=1, nrow=1, ncol=4, botm=np.array([-1.0]))
    gwf = Gwf(name="m", workspace=tmp_path, dis=dis, dims={"nper": 4})
    return Rivg(parent=gwf, filename="m.rivg", auxiliary=["c"], **fields)


CASES = {
    "no value": (
        dict(stage={0: ALL}, cond={0: TWO}, rbot={0: ALL}),
        "period 0: cond has no value in some of the cells stage sets",
    ),
    "aux has no value": (
        dict(stage={0: ALL}, cond={0: ALL}, rbot={0: ALL}, aux={0: {"c": TWO}}),
        "period 0: aux 'c' has no value",
    ),
    "filled forward": (
        dict(stage={0: TWO, 1: TWO, 2: ALL}, cond={0: TWO}, rbot={0: TWO, 2: ALL}),
        "period 2: stage sets other cells than cond was last given with",
    ),
    "cleared": (
        dict(
            stage={0: TWO, 1: None, 2: TWO}, cond={0: TWO, 1: None}, rbot={0: TWO, 1: None, 2: TWO}
        ),
        "period 2: cond cleared earlier",
    ),
}


def _convert(fields, make):
    def convert(v):
        if isinstance(v, dict):
            return {k: convert(a) for k, a in v.items()}
        return None if v is None else make(v)

    return {name: convert(v) for name, v in fields.items()}


@pytest.mark.parametrize("case", CASES)
@pytest.mark.parametrize("lazy_fields", [("stage",), ("cond",), ("stage", "cond", "rbot", "aux")])
def test_write_rejects_what_numpy_is_rejected_for(tmp_path, source, case, lazy_fields):
    """The error is the one numpy arrays give, before any file is written."""
    fields, match = CASES[case]
    with pytest.raises(ValueError, match=match):
        _rivg(tmp_path, **fields)
    mixed = {
        n: _convert({n: v}, source.lazy)[n] if n in lazy_fields else v for n, v in fields.items()
    }
    if not any(n in lazy_fields for n in fields):
        pytest.skip("no lazy field in this case")
    with pytest.raises(ValueError, match=match):
        _rivg(tmp_path, **mixed).write()
    assert not (tmp_path / "m.rivg").exists()


def test_write_reads_each_chunk_once_to_check(tmp_path, source):
    """The check reads each lazy array once, however many periods an array
    fills forward through."""
    fields = dict(stage=dict.fromkeys(range(4), TWO), cond={0: TWO}, rbot={0: TWO})
    riv = _rivg(tmp_path, **_convert(fields, source.lazy))
    source.computed = 0
    riv._check_lazy_periods()
    assert source.computed == 6 * 2


@pytest.mark.parametrize("idomain", [np.array([[[1, 1, 0, 0]]]), np.array([[[1, 1, 0, -1]]])])
def test_values_in_inactive_cells_do_not_matter(tmp_path, source, idomain):
    """MF6 keeps values at the model's active cells only, so an array needs
    none in the others."""
    fields = dict(stage={0: ALL, 1: TWO}, cond={0: TWO}, rbot={0: ALL})
    riv = _rivg(tmp_path, **_convert(fields, source.lazy))
    riv.parent.dis.idomain = idomain
    riv.write()
    assert (tmp_path / "m.rivg").exists()


def test_one_array_is_not_read_to_check(source):
    """A package's only array has none to be checked against."""
    wel = Welg(q={0: source.lazy(TWO), 1: source.lazy(ALL)})
    source.computed = 0
    wel._check_lazy_periods()
    assert source.computed == 0


def test_write_accepts_valid_periods(tmp_path, source):
    """Valid lazy periods are written as numpy ones are."""
    fields = dict(
        stage={0: TWO, 1: np.array([2.0, 3.0, NO, NO]), 2: ALL},
        cond={0: TWO, 2: ALL},
        rbot={0: TWO, 2: ALL},
    )
    _rivg(tmp_path, **_convert(fields, source.lazy)).write()
    text = (tmp_path / "m.rivg").read_text()
    assert "BEGIN PERIOD 3" in text


def test_lazy_array_with_no_values(source):
    """A lazy stress array with no values clears its period's boundaries if
    its siblings have none either, else it's missing values."""
    none, two = source.lazy(NONE), source.lazy(TWO)
    with pytest.raises(ValueError, match="period 0: stage has no value in some of the cells cond"):
        check_grid_periods({"stage": {0: none}, "cond": {0: two}}, None, lazy=True)
    stage = {0: two, 1: none, 2: two}
    with pytest.raises(ValueError, match="period 2: cond cleared earlier"):
        check_grid_periods({"stage": stage, "cond": {0: two, 1: none}}, None, lazy=True)
    check_grid_periods({"stage": stage, "cond": stage}, None, lazy=True)
