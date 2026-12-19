import numpy as np
import pandas as pd
import pytest

from flopy4.mf6 import LoadContext, TimeArraySeriesRef
from flopy4.mf6.constants import FILL_DNODATA, FILL_INT64
from flopy4.mf6.gwf import Rcha, Welg
from flopy4.mf6.period_arrays import (
    dense,
    split_periods,
    to_named_period_dict,
    to_period_dict,
)

NODATA = FILL_DNODATA


def test_split_periods_drops_all_nodata_float_periods():
    arr = np.full((4, 3), NODATA)
    arr[0] = [1.0, NODATA, 2.0]
    arr[2] = [NODATA, 5.0, NODATA]
    periods = split_periods(arr)
    assert list(periods) == [0, 2]
    np.testing.assert_array_equal(periods[2], [NODATA, 5.0, NODATA])


def test_split_periods_keeps_every_int_period():
    arr = np.zeros((3, 2), dtype=np.int64)
    assert list(split_periods(arr)) == [0, 1, 2]


def test_split_periods_needs_period_axis():
    with pytest.raises(ValueError, match="nper"):
        split_periods(np.ones(5))


def test_to_period_dict_keeps_dict_form():
    periods = to_period_dict({3: [1.0, 2.0], 0: np.full(2, NODATA)})
    # sorted, kept as given: an all-DNODATA period is a clear, not dropped
    assert list(periods) == [0, 3]
    assert isinstance(periods[3], np.ndarray)
    assert to_period_dict(None) is None


def test_to_named_period_dict_by_name_form():
    conc = np.full((3, 2), NODATA)
    conc[1] = [1.0, 2.0]
    temp = np.full((3, 2), NODATA)
    temp[1] = [3.0, 4.0]
    temp[2] = [5.0, 6.0]
    periods = to_named_period_dict({"conc": conc, "temp": temp})
    assert list(periods) == [1, 2]
    assert sorted(periods[1]) == ["conc", "temp"]
    assert list(periods[2]) == ["temp"]


def test_to_named_period_dict_by_period_form():
    periods = to_named_period_dict({2: {"conc": [1.0]}, 0: {"conc": [2.0]}})
    assert list(periods) == [0, 2]
    np.testing.assert_array_equal(periods[2]["conc"], [1.0])


def test_dense_fills_forward():
    out = dense({1: np.array([1.0, 2.0]), 3: np.array([3.0, 4.0])}, nper=5)
    np.testing.assert_array_equal(out[0], [NODATA, NODATA])
    np.testing.assert_array_equal(out[1:3], [[1.0, 2.0]] * 2)
    np.testing.assert_array_equal(out[3:], [[3.0, 4.0]] * 2)


def test_dense_without_fill_forward():
    out = dense({1: np.array([1, 2])}, nper=3, fill_forward=False)
    assert out.dtype == np.int64
    np.testing.assert_array_equal(out, [[FILL_INT64] * 2, [1, 2], [FILL_INT64] * 2])


def test_welg_period_array_dense_input():
    q = np.full((3, 4), NODATA)
    q[0] = [NODATA, -1.0, NODATA, NODATA]
    welg = Welg(q=q)
    np.testing.assert_array_equal(welg.period_array("q", nper=3)[2], [NODATA, -1.0, NODATA, NODATA])
    out = welg.period_array("q", fill_forward=False)
    assert out.shape == (1, 4)  # nper defaults to one past the last given period
    np.testing.assert_array_equal(
        welg.period_array("q", nper=3, fill_forward=False)[1], [NODATA] * 4
    )


def test_welg_period_array_cleared_period():
    welg = Welg(q={0: np.array([-1.0, NODATA]), 2: None})
    out = welg.period_array("q", nper=4)
    np.testing.assert_array_equal(out[:, 0], [-1.0, -1.0, NODATA, NODATA])


def test_welg_all_nodata_period_stored_as_none():
    """A grid period with no stress in any cell is stored as None, not as a
    full array of DNODATA."""
    welg = Welg(q={0: np.array([-1.0, NODATA]), 2: np.full(2, NODATA)})
    assert welg.q[2] is None
    assert np.array_equal(welg.q[0], [-1.0, NODATA])


def test_dense_input_cleared_period_is_none():
    """In the dense form, an all-DNODATA period isn't given (it fills
    forward); a grid package stores only the periods it's given."""
    welg = Welg(q=np.array([[-1.0, NODATA], [NODATA, NODATA], [NODATA, -2.0]]))
    assert list(welg.q) == [0, 2]


def test_cleared_period_only_in_grid_packages():
    # in a layer package, None only ends a series link
    with pytest.raises(ValueError, match="only ends a time-array series link"):
        Rcha(recharge={0: np.array([0.1, 0.2]), 1: None})
    with pytest.raises(ValueError, match="only a grid package's stress arrays can be cleared"):
        Welg(auxiliary=["conc"], q={0: np.ones(2)}, aux={0: {"conc": None}})


def test_none_ends_series_link_only():
    """A layer package's None ends a series link: the array's last period
    given before it must be a series, each aux name on its own."""
    tas = TimeArraySeriesRef("rch")
    Rcha(recharge={0: tas, 3: None, 5: np.array([0.1, 0.2])})
    with pytest.raises(ValueError, match="recharge: period 2 is None"):
        Rcha(recharge={0: tas, 1: None, 2: None})
    Rcha(auxiliary=["conc"], aux={0: {"conc": tas}, 1: {"conc": None}})
    with pytest.raises(ValueError, match="aux 'conc': period 1 is None"):
        Rcha(auxiliary=["conc"], aux={0: {"conc": np.ones(2)}, 1: {"conc": None}})


_DIMS = {"nlay": 1, "ncpl": 2, "nodes": 2}


def test_series_link_end_round_trip():
    """A link ended by None is written as its period block without the array,
    an empty block if it gives nothing else, and loads back as None. A link
    not ended writes no block, and carries forward."""
    from flopy4.mf6.codec import dumps, loads
    from flopy4.mf6.converter.egress.unstructure import unstructure_component
    from flopy4.mf6.converter.ingress.structure import structure_component

    tas = TimeArraySeriesRef("rch")
    rcha = Rcha(
        auxiliary=["conc"],
        recharge={0: tas, 1: None, 2: tas, 3: None, 4: np.array([0.3, 0.4])},
        aux={2: {"conc": TimeArraySeriesRef("cs")}, 3: {"conc": None}},
    )
    text = dumps(unstructure_component(rcha))

    def block(n):
        return text.upper().split(f"BEGIN PERIOD {n}\n")[1].split(f"END PERIOD {n}")[0]

    assert not block(2).strip() and not block(4).strip()
    assert "RECHARGE TIMEARRAYSERIES" in block(3) and "CONC TIMEARRAYSERIES" in block(3)

    loaded = structure_component(loads(text), Rcha, context=LoadContext(dims=_DIMS))
    assert loaded.recharge == rcha.recharge | {4: loaded.recharge[4]}
    assert loaded.aux == rcha.aux
    np.testing.assert_array_equal(loaded.recharge[4], [0.3, 0.4])

    # a link not ended carries forward: no block
    text = dumps(unstructure_component(Rcha(recharge={0: tas, 3: np.array([0.1, 0.2])})))
    assert "BEGIN PERIOD 2" not in text.upper()


def test_series_link_repeated_in_written_blocks():
    """A link carried into a period whose block is written (for another
    array) is written there again, since MF6 would end it there."""
    from flopy4.mf6.codec import dumps, loads
    from flopy4.mf6.converter.egress.unstructure import unstructure_component
    from flopy4.mf6.converter.ingress.structure import structure_component

    rcha = Rcha(
        auxiliary=["conc"],
        recharge={0: TimeArraySeriesRef("rch")},
        irch={1: np.array([1, 1])},
        aux={0: {"conc": TimeArraySeriesRef("cs")}, 2: {"conc": np.array([1.0, 2.0])}},
    )
    text = dumps(unstructure_component(rcha))
    period2 = text.upper().split("BEGIN PERIOD 2\n")[1].split("END PERIOD 2")[0]
    assert "RECHARGE TIMEARRAYSERIES RCH" in period2 and "CONC TIMEARRAYSERIES CS" in period2
    period3 = text.upper().split("BEGIN PERIOD 3\n")[1].split("END PERIOD 3")[0]
    assert "RECHARGE TIMEARRAYSERIES RCH" in period3 and "CONC TIMEARRAYSERIES" not in period3

    loaded = structure_component(loads(text), Rcha, context=LoadContext(dims=_DIMS))
    assert set(loaded.recharge.values()) == {TimeArraySeriesRef("rch")}
    assert None not in loaded.recharge.values()


def test_series_link_aux_names_any_case():
    """Aux names match in any case, as MF6 reads them: values for "conc"
    replace a link on "Conc", and None for "conc" ends it."""
    from flopy4.mf6.codec import dumps
    from flopy4.mf6.converter.egress.unstructure import unstructure_component

    tas = TimeArraySeriesRef("c")
    rcha = Rcha(
        auxiliary=["Conc"],
        recharge={0: TimeArraySeriesRef("r")},
        aux={0: {"Conc": tas}, 1: {"conc": np.ones(2)}},
    )
    text = dumps(unstructure_component(rcha)).upper()
    period2 = text.split("BEGIN PERIOD 2\n")[1].split("END PERIOD 2")[0]
    assert "CONC TIMEARRAYSERIES" not in period2 and "CONSTANT 1.0" in period2
    Rcha(auxiliary=["Conc"], aux={0: {"Conc": tas}, 1: {"conc": None}})


def test_series_link_end_evta():
    """EVTA's RATE ends its link as RCHA's RECHARGE does, and is repeated in
    blocks written for its other arrays."""
    from flopy4.mf6.codec import dumps, loads
    from flopy4.mf6.converter.egress.unstructure import unstructure_component
    from flopy4.mf6.converter.ingress.structure import structure_component
    from flopy4.mf6.gwf import Evta

    tas = TimeArraySeriesRef("ets")
    evta = Evta(
        rate={0: tas, 2: None},
        surface={0: np.array([1.0, 1.0])},
        depth={0: np.array([2.0, 2.0]), 1: np.array([3.0, 3.0])},
    )
    text = dumps(unstructure_component(evta))

    def block(n):
        return text.upper().split(f"BEGIN PERIOD {n}\n")[1].split(f"END PERIOD {n}")[0]

    assert "RATE TIMEARRAYSERIES ETS" in block(2) and "DEPTH" in block(2)
    assert not block(3).strip()
    loaded = structure_component(loads(text), Evta, context=LoadContext(dims=_DIMS))
    assert loaded.rate == {0: tas, 1: tas, 2: None}


def test_series_link_end_xarray(tmp_path):
    """An ended link is True in the "<name>_ended" coordinate, and comes back
    as None, also through NetCDF."""
    import xarray as xr

    from flopy4.attrs_xarray import attrs_to_dataset, dataset_to_attrs

    rcha = Rcha(
        auxiliary=["conc"],
        recharge={0: TimeArraySeriesRef("rch"), 1: None, 2: np.array([0.3, 0.4])},
        aux={0: {"conc": TimeArraySeriesRef("cs")}, 1: {"conc": None}},
    )
    ds = attrs_to_dataset(rcha)
    assert list(ds["recharge"]["recharge_ended"].values) == [False, True, False]
    assert ds["aux"]["aux_ended"].sel(aux_kper=1, aux_name="conc").item()
    assert dataset_to_attrs(Rcha, ds) == rcha

    path = tmp_path / "rcha.nc"
    ds.drop_attrs().to_netcdf(path)
    loaded = xr.load_dataset(path).assign_attrs(ds.attrs)
    assert dataset_to_attrs(Rcha, loaded) == rcha

    # no ended link, no coordinate
    assert "recharge_ended" not in attrs_to_dataset(Rcha(recharge={0: "rch"})).coords


_RCHA_LINK = """BEGIN OPTIONS
  READASARRAYS
END OPTIONS
BEGIN PERIOD 1
  recharge TIMEARRAYSERIES rts
END PERIOD 1
{period2}BEGIN PERIOD 3
  irch
    CONSTANT 1
END PERIOD 3
BEGIN PERIOD 4
  recharge
    CONSTANT 0.002
END PERIOD 4
"""


@pytest.mark.parametrize(
    "period2, ended",
    [
        pytest.param("BEGIN PERIOD 2\nEND PERIOD 2\n", 1, id="empty block"),
        pytest.param("", 2, id="no block"),
    ],
)
def test_series_link_ends_at_next_block(period2, ended):
    """MF6 ends a layer array's series link at the next period block that
    doesn't give the array, empty or not, and a missing block doesn't."""
    from flopy4.mf6.codec import loads
    from flopy4.mf6.converter.ingress.structure import structure_component

    text = _RCHA_LINK.format(period2=period2)
    rcha = structure_component(loads(text), Rcha, context=LoadContext(dims=_DIMS))
    assert rcha.recharge[0] == TimeArraySeriesRef("rts")
    assert rcha.recharge[ended] is None
    assert [k for k, v in rcha.recharge.items() if v is None] == [ended]


def test_dense_every_period_cleared():
    with pytest.raises(ValueError, match="every period is cleared"):
        dense({0: None, 1: None}, nper=2)


def test_welg_aux_missing_from_given_period_fills_forward():
    # as MF6's loader fills forward an array a period block leaves out
    welg = Welg(
        auxiliary=["conc"],
        q={0: np.array([-1.0, NODATA]), 1: np.array([-2.0, NODATA])},
        aux={0: {"conc": np.array([5.0, NODATA])}},
    )
    conc = welg.period_array("aux", nper=3)["conc"]
    np.testing.assert_array_equal(conc[:, 0], [5.0, 5.0, 5.0])


def test_rcha_arrays_fill_forward_separately():
    rcha = Rcha(
        irch={0: np.array([0, 1])},
        recharge={0: np.array([0.1, 0.2]), 2: np.array([0.3, 0.4])},
    )
    irch = rcha.period_array("irch", nper=4)
    assert irch.dtype == np.int64
    np.testing.assert_array_equal(irch[3], [0, 1])
    np.testing.assert_array_equal(rcha.period_array("recharge", nper=4)[1], [0.1, 0.2])


def test_period_array_unknown_field():
    with pytest.raises(ValueError, match="no period array field"):
        Welg().period_array("auxiliary")


def test_welg_xarray_round_trip_keeps_periods():
    from flopy4.attrs_xarray import attrs_to_dataset, dataset_to_attrs

    welg = Welg(
        auxiliary=["conc"],
        q={0: np.array([-1.0, NODATA]), 2: np.full(2, NODATA)},
        aux={0: {"conc": np.array([5.0, NODATA])}},
    )
    assert welg.q[2] is None
    ds = attrs_to_dataset(welg)
    assert ds["q"].dims == ("q_kper", "nodes")
    assert list(ds["q_kper"].values) == [0, 2]
    np.testing.assert_array_equal(ds["q"].values[1], [NODATA, NODATA])
    loaded = dataset_to_attrs(Welg, ds)
    assert loaded == welg
    assert loaded.q[2] is None


def test_rcha_to_dataarray_fills_forward():
    rcha = Rcha(recharge={0: np.array([0.1, 0.2]), 2: np.array([0.3, 0.4])})
    da = rcha.to_dataarray("recharge")
    assert da.dims == ("kper", "node")
    np.testing.assert_array_equal(da.values[1], [0.1, 0.2])


def test_dense_drops_periods_past_nper():
    with pytest.warns(UserWarning, match="past NPER"):
        out = dense({0: np.array([1.0]), 2: np.array([2.0])}, nper=2)
    np.testing.assert_array_equal(out.ravel(), [1.0, 1.0])


def test_rcha_tas_reference_round_trip():
    """A period's array can be a time-array series, by name, written as a
    reference to it. A plain name is taken as a reference."""
    from flopy4.attrs_xarray import attrs_to_dataset, dataset_to_attrs
    from flopy4.mf6.codec import dumps, loads
    from flopy4.mf6.converter.egress.unstructure import unstructure_component
    from flopy4.mf6.converter.ingress.structure import structure_component

    rcha = Rcha(
        auxiliary=["conc"],
        recharge={0: TimeArraySeriesRef("rchseries"), 2: np.array([0.3, 0.4])},
        aux={0: {"conc": "concseries"}, 1: {"conc": np.array([1.0, 2.0])}},
    )
    assert rcha.aux[0] == {"conc": TimeArraySeriesRef("concseries")}
    text = dumps(unstructure_component(rcha))
    assert "RECHARGE TIMEARRAYSERIES rchseries" in text
    assert "CONC TIMEARRAYSERIES concseries" in text

    loaded = structure_component(
        loads(text), Rcha, context=LoadContext(dims={"nlay": 1, "ncpl": 2, "nodes": 2})
    )
    assert loaded.recharge[0] == TimeArraySeriesRef("rchseries")
    assert loaded.aux[0] == {"conc": TimeArraySeriesRef("concseries")}
    np.testing.assert_array_equal(loaded.recharge[2], [0.3, 0.4])

    assert dataset_to_attrs(Rcha, attrs_to_dataset(rcha)) == rcha
    with pytest.raises(ValueError, match="time-array series"):
        rcha.period_array("recharge", nper=3)


def test_tas_reference_xarray_coordinate(tmp_path):
    """In xarray a reference period stays in the stack, as NaN, naming its
    series in a coordinate along the period dim (None for arrays). The dataset
    saves to NetCDF and comes back the same."""
    import xarray as xr

    from flopy4.attrs_xarray import attrs_to_dataset, dataset_to_attrs

    rcha = Rcha(
        auxiliary=["conc"],
        recharge={0: TimeArraySeriesRef("rch"), 2: np.array([0.3, 0.4])},
        aux={0: {"conc": TimeArraySeriesRef("cs")}, 1: {"conc": np.array([1.0, 2.0])}},
    )
    ds = attrs_to_dataset(rcha)
    recharge = ds["recharge"]
    assert list(recharge["recharge_kper"].values) == [0, 2]
    assert recharge["recharge_tas"].values[0] == "rch"
    assert pd.isnull(recharge["recharge_tas"].values[1])
    assert np.isnan(recharge.sel(recharge_kper=0)).all()
    # the coordinate goes along with the data
    assert recharge.isel(recharge_kper=0)["recharge_tas"].item() == "rch"
    assert ds["aux"]["aux_tas"].sel(aux_kper=0, aux_name="conc").item() == "cs"
    assert np.isnan(ds["aux"].sel(aux_kper=0, aux_name="conc")).all()

    path = tmp_path / "rcha.nc"
    ds.drop_attrs().to_netcdf(path)
    loaded = xr.load_dataset(path).assign_attrs(ds.attrs)
    assert dataset_to_attrs(Rcha, loaded) == rcha

    # every period from a series
    only = Rcha(recharge={0: TimeArraySeriesRef("rch")})
    assert dataset_to_attrs(Rcha, attrs_to_dataset(only)) == only


def test_tas_reference_needs_time_series_field():
    with pytest.raises(ValueError, match="can't come from a time-array series"):
        Welg(q={0: "qseries"})


def test_tas_reference_must_name_a_series(function_tmpdir, monkeypatch):
    """Writing checks that each reference names a series the package's
    TAS6 files define, in any case, as MF6 needs."""
    from flopy4.mf6.utl.tas import Tas

    # a package written on its own writes its children's files relative
    # to the working directory
    monkeypatch.chdir(function_tmpdir)

    def tas(name):
        return Tas(
            time_series_name=Tas.TimeSeriesName(time_series_name=(name,)),
            interpolation_method=Tas.InterpolationMethod(interpolation_method="linear"),
            tas_array={0.0: np.array([0.1, 0.2]), 1.0: np.array([0.3, 0.4])},
        )

    rcha = Rcha(
        auxiliary=["conc"],
        recharge={0: TimeArraySeriesRef("RchSeries")},
        aux={0: {"conc": TimeArraySeriesRef("concseries")}},
        tas=[tas("rchseries")],
        filename=function_tmpdir / "gwf.rcha",
    )
    with pytest.raises(ValueError, match=r"aux: period 0 names .*'concseries'.*\['rchseries'\]"):
        rcha.write()

    rcha.tas.append(tas("concseries"))
    rcha.write()
    assert "RECHARGE TIMEARRAYSERIES RchSeries" in (function_tmpdir / "gwf.rcha").read_text()


_RCHA_CONSTANT = """BEGIN OPTIONS
 READASARRAYS
END OPTIONS
BEGIN PERIOD 1
 RECHARGE
  CONSTANT 0.5
END PERIOD 1
BEGIN PERIOD 3
 RECHARGE
  INTERNAL
  0.3 0.4
END PERIOD 3
"""


def _load_rcha(text: str) -> Rcha:
    from flopy4.mf6.codec import loads
    from flopy4.mf6.converter.ingress.structure import structure_component

    context = LoadContext(dims={"nlay": 1, "ncpl": 2, "nodes": 2})
    return structure_component(loads(text), Rcha, context=context)


def test_constant_period_loads_as_one_value():
    """A period's CONSTANT array is kept as a 0-d array, as a scalar given
    at construction is, not expanded to the grid; it's written back as
    CONSTANT, and it fills its period in the dense and xarray forms."""
    from flopy4.attrs_xarray import attrs_to_dataset, dataset_to_attrs
    from flopy4.mf6.codec import dumps
    from flopy4.mf6.converter.egress.unstructure import unstructure_component

    rcha = _load_rcha(_RCHA_CONSTANT)
    assert rcha.recharge[0].shape == ()
    assert rcha.recharge[0] == 0.5
    assert "CONSTANT 0.5" in dumps(unstructure_component(rcha))
    np.testing.assert_array_equal(
        rcha.period_array("recharge", nper=4), [[0.5, 0.5], [0.5, 0.5], [0.3, 0.4], [0.3, 0.4]]
    )
    ds = attrs_to_dataset(rcha)
    np.testing.assert_array_equal(ds["recharge"].values, [[0.5, 0.5], [0.3, 0.4]])
    assert dataset_to_attrs(Rcha, ds) == rcha


def test_constant_period_equals_full_array():
    full = _RCHA_CONSTANT.replace("CONSTANT 0.5", "INTERNAL\n  0.5 0.5")
    assert _load_rcha(_RCHA_CONSTANT) == _load_rcha(full)
    assert _load_rcha(_RCHA_CONSTANT) != _load_rcha(full.replace("0.5 0.5", "0.5 0.6"))


def test_dense_constant_periods_need_shape():
    with pytest.raises(ValueError, match="one value"):
        dense({0: np.asarray(1.0)}, nper=2)
    np.testing.assert_array_equal(dense({0: np.asarray(1.0)}, nper=2, shape=(3,)), np.ones((2, 3)))


def test_lazy_grid_period_array_is_held_by_whole_layers():
    """A dask array given by grid cells is held flat, each chunk the layers
    of one of its own, so shaping it like the grid again needn't regroup
    its values, and a layer's are read alone."""
    da = pytest.importorskip("dask.array")
    values = np.arange(2 * 3 * 4, dtype=float).reshape(2, 3, 4)
    wel = Welg(q={0: da.from_array(values, chunks=(1, 2, 3))})
    q = wel.q[0]
    assert q.shape == (24,)
    assert q.chunks[0] == (12, 12)
    np.testing.assert_array_equal(q.compute(), values.ravel())
