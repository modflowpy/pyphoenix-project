"""Test the MF6 input file reading/writing capability."""

import re
from pathlib import Path
from pprint import pprint
from typing import Any, Literal, Optional, Union

import dask.array as da
import numpy as np
import pandas as pd
import pytest
import xarray as xr

from flopy4.mf6 import TimeSeriesRef
from flopy4.mf6.codec import dumps, loads, writer
from flopy4.mf6.codec.filters import field_type
from flopy4.mf6.codec.reader.transformer.rows import NumberRows, array_values
from flopy4.mf6.constants import FILL_DNODATA
from flopy4.mf6.converter import COMPONENT_CONVERTER
from flopy4.mf6.gwf import Chd, Dis, Ghb, Npf, Oc
from flopy4.mf6.ims import Ims
from flopy4.mf6.load_context import LoadContext
from flopy4.mf6.utl.obs import Obs
from flopy4.utils import fortran_float, number_or_text

from .conftest import print_format_word_optional

# DFNs before MF6 #3129 require a print format's format word and leave
# COLUMNS, WIDTH and DIGITS optional, so classes synced from them can't
# take these cases.
new_print_format = pytest.mark.skipif(
    not print_format_word_optional(),
    reason="the synced classes require the print format word (DFNs before MF6 #3129)",
)


def _numbers(rows):
    """Rows (or one row) with number-like text as numbers, to compare
    written values regardless of format."""
    if isinstance(rows, str):
        return number_or_text(rows)
    return [_numbers(r) for r in rows]


@pytest.mark.parametrize(
    "token, t, expected",
    [
        ("1.50", str, "1.50"),
        ("1.50", float, 1.5),
        ("1D-5", float, 1e-5),
        ("1.0+1", float, 10.0),
        ("3", int, 3),
        ("3.0", int, 3),
        ("x.dat", Path, Path("x.dat")),
        ("1.50", Optional[str], "1.50"),
        ("none", Union[Literal["NONE"], float], "NONE"),
        ("2.5", Union[Literal["NONE"], float], 2.5),
        ("1d0", Union[float, str], 1.0),
        ("rate", Union[float, str], "rate"),
        ("7", Union[int, str], 7),
        ("1.50", Union[int, str], "1.50"),
        ("1.50", Any, 1.5),
        (1.5, str, 1.5),  # not text: as is
    ],
)
def test_from_text(token, t, expected):
    """A file's token converts by the type the schema gives it."""
    from flopy4.utils import from_text

    value = from_text(token, t)
    assert value == expected and type(value) is type(expected)


def test_loads_dis_generic_simple():
    mf6_input = """
BEGIN options
  print_input
END options
BEGIN dimensions
  ncol 10
  nrow 10
  nlay 1
END dimensions
BEGIN griddata
  delr
    constant 100.0
  delc
    constant 100.0
END griddata
"""

    result = loads(mf6_input)
    pprint(result)
    assert "options" in result
    assert "dimensions" in result
    assert "griddata" in result
    assert result["options"] == [["print_input"]]
    # tokens stay text until structured
    assert result["dimensions"] == [["ncol", "10"], ["nrow", "10"], ["nlay", "1"]]
    assert result["griddata"] == [
        ["delr"],
        ["constant", "100.0"],
        ["delc"],
        ["constant", "100.0"],
    ]


def test_loads_number_only_as_whole_token():
    mf6_input = """
BEGIN options
  start_date_time 1997-07-16T19:20:30.45+01:00
  ts6 filein 1model.ts
  x 1,2.5 .5 7. 1e5 3 # comment
  y -5 +2 -1.5e3 1D-5 8.2d-4
END options
"""

    result = loads(mf6_input)
    assert result["options"] == [
        ["start_date_time", "1997-07-16T19:20:30.45+01:00"],
        ["ts6", "filein", "1model.ts"],
        ["x", "1", "2.5", ".5", "7.", "1e5", "3"],
        ["y", "-5", "+2", "-1.5e3", "1D-5", "8.2d-4"],
    ]


def test_loads_number_only_lines():
    # Lines of only numbers are read in bulk (NUMBERS), and must read
    # as any other line would: values as text, blank and comment-only
    # lines dropped.
    mf6_input = """
BEGIN griddata
  botm
  INTERNAL FACTOR 1.0
    1 2 3

   4.5 .5 1. -2
  # a comment
  1D-5,2d3, +3e2
  1 2 3 bname
  1 2 # comment
  1-2 3
  1 2
END griddata
"""

    result = loads(mf6_input)
    assert result["griddata"] == [
        ["botm"],
        ["INTERNAL", "FACTOR", "1.0"],
        ["1", "2", "3"],
        ["4.5", ".5", "1.", "-2"],
        ["1D-5", "2d3", "+3e2"],
        ["1", "2", "3", "bname"],
        ["1", "2"],
        ["1-2", "3"],
        ["1", "2"],
    ]


# What MF6 reads from an array's text, inline or in a file, checked with
# gfortran against the list-directed `read(unit, *)` MF6 reads them with.
@pytest.mark.parametrize(
    "text, expected",
    [
        ("1 2 3 4 5 6", [1, 2, 3, 4, 5, 6]),
        ("1,2,3,4,5,6", [1, 2, 3, 4, 5, 6]),
        ("1 , 2 , 3 ,\n4 , 5 , 6", [1, 2, 3, 4, 5, 6]),
        ("1\t2\t3\n\n4 5 6\n", [1, 2, 3, 4, 5, 6]),
        ("1d0 2D0 3e0 4E0 5 6", [1, 2, 3, 4, 5, 6]),
        ("1.0+1 2 3 4 5 2.5-1", [10, 2, 3, 4, 5, 0.25]),
        ("3*7 3*8", [7, 7, 7, 8, 8, 8]),
        ("2*1d0 4*2", [1, 1, 2, 2, 2, 2]),
        ("1 2 3 4 5 6 7 8", [1, 2, 3, 4, 5, 6]),
        ("1 2 3 4 5 6 row 1", [1, 2, 3, 4, 5, 6]),
        ("1 2 3 4 5 6 / anything", [1, 2, 3, 4, 5, 6]),
        (".5 1. -1 +2 nan inf", [0.5, 1, -1, 2, np.nan, np.inf]),
    ],
)
def test_read_text_array(text, expected):
    values = array_values(text, np.float64, 6)
    assert values.dtype == np.float64
    np.testing.assert_array_equal(values, expected)


@pytest.mark.parametrize(
    "text, expected",
    [
        ("1 2 3 4 5 6", [1, 2, 3, 4, 5, 6]),
        ("1,2,3 , 4,5,6", [1, 2, 3, 4, 5, 6]),
        ("3*7 3*-8", [7, 7, 7, -8, -8, -8]),
        ("1 2 3 4 5 6 abc", [1, 2, 3, 4, 5, 6]),
    ],
)
def test_read_text_array_int(text, expected):
    values = array_values(text, np.int64, 6)
    assert values.dtype == np.int64
    assert values.tolist() == expected


@pytest.mark.parametrize(
    "text, dtype, match",
    [
        ("1 2 3", np.float64, "a.txt: expected 6 values, got 3"),
        ("", np.float64, "expected 6 values, got 0"),
        ("1 2 3 / 4 5 6", np.float64, "expected 6 values, got 3"),
        ("1,,3 4 5 6 7", np.float64, "null value .* at value 2"),
        (",1 2 3 4 5 6", np.float64, "null value .* at value 1"),
        ("2*7 4*", np.float64, "null values"),
        ("0*7 6*1", np.float64, "bad repeat count"),
        ("1 2 3 # c\n4 5 6", np.float64, "not a valid number: '#'"),
        ("1 2 3 ! c\n4 5 6", np.float64, "not a valid number: '!'"),
        ("1;2;3;4;5;6", np.float64, "not a valid number"),
        ("'1' 2 3 4 5 6", np.float64, "not a valid number"),
        ("1.0 2 3 4 5 6", np.int64, "not a valid integer: '1.0'"),
        ("1d0 2 3 4 5 6", np.int64, "not a valid integer: '1d0'"),
    ],
)
def test_read_text_array_errors(text, dtype, match):
    with pytest.raises(ValueError, match=match):
        array_values(text, dtype, 6, source="a.txt")


def test_array_values_without_count():
    np.testing.assert_array_equal(array_values("1, 2*3d0\n4"), [1, 3, 3, 4])


def test_loads_repeat_counts_as_number_lines():
    # MF6 reads `r*c` in an array's values, so NUMBERS takes it.
    result = loads("BEGIN griddata\n  botm\n  INTERNAL\n    3*7 2*-1.5 1\nEND griddata\n")
    (part,) = [p for p in result["griddata"].parts if isinstance(p, NumberRows)]
    assert array_values(part.raw_text).tolist() == [7, 7, 7, -1.5, -1.5, 1]


def test_repeat_count_in_list_row_says_so():
    # NUMBERS takes it, but MF6 reads repeat counts only in arrays
    with pytest.raises(ValueError, match=r"repeat count '3\*2.0' in a list row"):
        NumberRows("1 1 1 3*2.0\n").rows


_INTERNAL_DIS = """\
BEGIN DIMENSIONS
  NLAY 2
  NROW 1
  NCOL 3
END DIMENSIONS
BEGIN GRIDDATA
  DELR
    CONSTANT 1.0
  DELC
    CONSTANT 1.0
  TOP
    CONSTANT 0.0
  BOTM
    INTERNAL FACTOR 2
      {botm}
  IDOMAIN
    INTERNAL
      {idomain}
END GRIDDATA
"""


def test_load_internal_as_mf6_reads_it(tmp_path):
    """Inline arrays read as MF6 reads them, as files do."""
    path = tmp_path / "m.dis"
    path.write_text(_INTERNAL_DIS.format(botm="-1d0, 2*-2.5D0\n      3*-3 -4", idomain="6*1"))
    dis = Dis.load(path, context=LoadContext(workspace=tmp_path))
    assert np.ravel(dis.botm).tolist() == [-2.0, -5.0, -5.0, -6.0, -6.0, -6.0]
    assert np.ravel(dis.idomain).tolist() == [1] * 6


@pytest.mark.parametrize(
    "botm, idomain, match",
    [
        ("-1 -2 -3", "6*1", "botm: expected 6 values, got 3"),
        ("6*-1", "1 1 1", "idomain: expected 6 values, got 3"),
        ("6*-1", "1 1 1 1 1 1.5", "idomain: not a valid integer: '1.5'"),
        ("-1,,-2 -3 -4 -5 -6", "6*1", "botm: null value"),
    ],
)
def test_load_internal_errors(tmp_path, botm, idomain, match):
    path = tmp_path / "m.dis"
    path.write_text(_INTERNAL_DIS.format(botm=botm, idomain=idomain))
    with pytest.raises(ValueError, match=match):
        Dis.load(path, context=LoadContext(workspace=tmp_path))


@pytest.mark.parametrize(
    "text, expected",
    [
        ("1.5", 1.5),
        ("1d0", 1.0),
        ("2.5D-1", 0.25),
        ("1.0+1", 10.0),
        ("-.5-2", -0.005),
        ("1-2", 0.01),
        ("0.1234+100", 0.1234e100),
    ],
)
def test_fortran_float(text, expected):
    assert fortran_float(text) == expected


@pytest.mark.parametrize("text", ["abc", "1.0+", "1-2-3", "1e", "row"])
def test_fortran_float_invalid(text):
    with pytest.raises(ValueError, match=re.escape(repr(text))):
        fortran_float(text)


_BARE_DIMS = {"nlay": 1, "nrow": 1, "ncol": 3, "nodes": 3, "ncpl": 3}


def test_load_bare_exponents(tmp_path):
    """A real with a signed exponent and no letter reads as MF6 reads it,
    wherever a real goes: a scalar, an array, a list's column."""
    context = LoadContext(workspace=tmp_path, dims=_BARE_DIMS)
    path = tmp_path / "f"
    path.write_text("BEGIN NONLINEAR\n  OUTER_DVCLOSE 1.0-6\nEND NONLINEAR\n")
    assert Ims.load(path, context=context).outer_dvclose == 1e-6
    path.write_text(
        "BEGIN GRIDDATA\n  K\n  INTERNAL\n    1.0+1 2 3\n  ICELLTYPE\n    CONSTANT 0\n"
        "END GRIDDATA\n"
    )
    assert np.ravel(Npf.load(path, context=context).k).tolist() == [10.0, 2.0, 3.0]
    path.write_text(
        "BEGIN DIMENSIONS\n  MAXBOUND 1\nEND DIMENSIONS\n"
        "BEGIN PERIOD 1\n  1 1 1 1.0+1\nEND PERIOD\n"
    )
    (row,) = Chd.load(path, context=context).stress_period_data[0]
    assert row.head == 10.0


def test_loads_records():
    # Lines with a word on them are read in bulk too (RECORDS), and must
    # read as any other line would; a line that can't be (BEGIN/END first,
    # a quote, a trailing comment) is read on its own.
    from lark import Token

    from flopy4.mf6.codec.reader.parser import get_basic_parser

    mf6_input = """
BEGIN period 1
  1 inflow 0.0
  2 status ACTIVE, 1D-5

  # a comment
  3 1.0 end
  4 5 6
  7 'quoted word' 1
  8 x 2 # trailing
  endpoint 1 2
  2 begin sp 1
  1997-07-16T19:20:30 7
  1e5 e 2
END period
"""

    result = loads(mf6_input)
    assert result["period 1"] == [
        ["1", "inflow", "0.0"],
        ["2", "status", "ACTIVE", "1D-5"],
        ["3", "1.0", "end"],
        ["4", "5", "6"],
        ["7", "quoted word", "1"],
        ["8", "x", "2"],
        ["endpoint", "1", "2"],
        ["2", "begin", "sp", "1"],
        ["1997-07-16T19:20:30", "7"],
        ["1e5", "e", "2"],
    ]
    tree = get_basic_parser().parse(mf6_input)
    tokens = [t for t in tree.scan_values(lambda v: isinstance(v, Token)) if t.type == "RECORDS"]
    assert [str(t).split("\n")[0].strip() for t in tokens] == ["1 inflow 0.0", "2 begin sp 1"]


def test_dumps_ic():
    from flopy4.mf6.gwf import Dis, Gwf, Ic

    dis = Dis()
    gwf = Gwf(dis=dis)
    ic = Ic(
        parent=gwf,
        export_array_ascii=True,
        export_array_netcdf=True,
    )

    dumped = dumps(COMPONENT_CONVERTER.unstructure(ic))
    print("IC dump:")
    print(dumped)
    assert dumped

    loaded = loads(dumped)
    print("IC load:")
    pprint(loaded)


def test_dumps_sto():
    from flopy4.mf6.gwf import Sto

    sto = Sto(
        stress_period_data={
            0: "transient",
            1: "steady-state",
            2: "transient",
        }
    )

    dumped = dumps(COMPONENT_CONVERTER.unstructure(sto))
    print("STO dump:")
    print(dumped)
    assert "BEGIN PERIOD 1\n  TRANSIENT" in dumped
    assert "BEGIN PERIOD 2\n  STEADY-STATE" in dumped
    assert "BEGIN PERIOD 3\n  TRANSIENT" in dumped
    assert dumped

    loaded = loads(dumped)
    print("STO load:")
    pprint(loaded)


def test_field_type_rejects_dataset():
    # egress hands the writer list data as rows, never as a Dataset
    with pytest.raises(ValueError, match="Unsupported field type"):
        field_type(xr.Dataset({"q": ("nodes", np.zeros(3))}))


def test_dumps_numpy_scalars():
    """Numpy integers and booleans write as Python's do."""
    dims = dict(nlay=2, nrow=3, ncol=4)
    expected = dumps(COMPONENT_CONVERTER.unstructure(Dis(**dims, nogrb=True)))
    dis = Dis(**{k: np.int64(v) for k, v in dims.items()}, nogrb=np.bool_(True))
    assert dumps(COMPONENT_CONVERTER.unstructure(dis)) == expected


def test_dumps_oc():
    from flopy4.mf6.gwf import Oc

    oc = Oc(
        dims={"nper": 1},
        budget_file="test.bud",
        head_file="test.hds",
        stress_period_data={
            0: [
                ("SAVE", "HEAD", "ALL"),
                ("SAVE", "BUDGET", "ALL"),
                ("PRINT", "HEAD", "ALL"),
                ("PRINT", "BUDGET", "ALL"),
            ]
        },
    )

    dumped = dumps(COMPONENT_CONVERTER.unstructure(oc))
    print("OC dump:")
    print(dumped)
    assert "SAVE HEAD ALL" in dumped
    assert "SAVE BUDGET ALL" in dumped
    assert "PRINT HEAD ALL" in dumped
    assert "PRINT BUDGET ALL" in dumped
    assert dumped

    loaded = loads(dumped)
    print("OC load:")
    pprint(loaded)


def test_dumps_oc2():
    from flopy4.mf6.gwf import Oc

    oc = Oc(
        dims={"nper": 1},
        budget_file="test.bud",
        head_file="test.hds",
        stress_period_data={
            0: [
                ("SAVE", "HEAD", "LAST"),
                ("SAVE", "BUDGET", "FIRST"),
                ("PRINT", "HEAD", "FIRST"),
            ]
        },
    )

    dumped = dumps(COMPONENT_CONVERTER.unstructure(oc))
    print("OC dump:")
    print(dumped)
    assert "SAVE HEAD LAST" in dumped
    assert "SAVE BUDGET FIRST" in dumped
    assert "PRINT HEAD FIRST" in dumped
    assert dumped

    loaded = loads(dumped)
    print("OC load:")
    pprint(loaded)


@pytest.fixture
def dis_with_constant_arrays():
    from flopy4.mf6.gwf import Dis

    return Dis(
        nlay=2,
        nrow=10,
        ncol=10,
        delr=100.0,
        delc=100.0,
        idomain=1,
        length_units="feet",
    )


def test_dumps_dis_with_constant_arrays(dis_with_constant_arrays):
    dis = dis_with_constant_arrays
    dumped = dumps(COMPONENT_CONVERTER.unstructure(dis))
    print("DIS dump:")
    print(dumped)
    assert dumped

    loaded = loads(dumped)
    print("DIS load:")
    pprint(loaded)

    assert ["LENGTH_UNITS", "feet"] in loaded["OPTIONS"]
    assert _numbers(loaded["DIMENSIONS"]) == [["NLAY", 2], ["NROW", 10], ["NCOL", 10]]
    assert ["DELR"] in loaded["GRIDDATA"]
    assert ["DELC"] in loaded["GRIDDATA"]


def test_dumps_dis_with_layered_arrays(dis_with_constant_arrays):
    dis = dis_with_constant_arrays
    dis.delr[0] = 101.0
    dis.botm[0] = -1.0  # modify first cell of layer 0 to force layered output
    dumped = dumps(COMPONENT_CONVERTER.unstructure(dis))
    print("DIS dump:")
    print(dumped)
    assert dumped
    assert "BOTM LAYERED" in dumped

    loaded = loads(dumped)
    print("DIS load:")
    pprint(loaded)


def test_array2chunks_rechunks_a_dask_array_not_pre_chunked_per_layer():
    """`array2chunks` promises a chunk per layer for a 3D array, but a
    dask array's own `.chunks` is never None, so the function's old
    "if value.chunks is None" guard for applying its own per-layer
    rechunking never fired for a genuinely dask-backed array -- any 3D
    dask array not already pre-chunked exactly that way (here: a single
    whole-array block) was iterated as one block, not one per layer.
    Calling the function directly (not through a component's griddata,
    which happens to always arrive already correctly chunked) is the
    only way to exercise this, since that's precisely the case it's
    meant to guard against."""
    import xarray as xr

    from flopy4.mf6.codec.writer.filters import array2chunks

    arr = np.repeat([5.0, 0.0], 12).reshape(2, 3, 4)
    value = xr.DataArray(da.from_array(arr, chunks=arr.shape), dims=["lay", "row", "col"])
    chunks = list(array2chunks(value))
    assert [c.shape for c in chunks] == [(3, 4), (3, 4)]
    assert np.array_equal(chunks[0], arr[0])
    assert np.array_equal(chunks[1], arr[1])


def test_dumps_dis_with_dask_backed_unit_dim_not_squeezed():
    """A dask-backed griddata array with a genuine size-1 column axis must
    still be written one value per row, not collapsed onto one line --
    array2chunks used to squeeze that axis away along with the chunking
    axis it was meant to remove."""
    from flopy4.mf6.gwf import Dis

    botm = da.from_array(np.array([[[0.0], [0.5]]]), chunks=(1, 2, 1))
    dis = Dis(nlay=1, nrow=2, ncol=1, delr=1.0, delc=1.0, top=1.0, botm=botm, idomain=1)
    dumped = dumps(COMPONENT_CONVERTER.unstructure(dis))
    print("DIS dump:")
    print(dumped)
    botm_internal = dumped.index(" BOTM\n INTERNAL\n") + len(" BOTM\n INTERNAL\n")
    rows = dumped[botm_internal:].split("\n", 2)[:2]
    assert rows == ["  0.0", "  0.5"]


@pytest.fixture
def disv_with_constant_arrays():
    from flopy4.mf6.gwf import Disv

    return Disv(
        nlay=3,
        ncpl=1,
        nvert=4,
        top=30.0,
        botm=np.stack([np.full((1), val) for val in [20.0, 10.0, 0.0]]),
        # TODO support vertex_array (_detect_grid_reshape support) in ingress structure
        vertices=dict(iv=[0, 1, 2, 3], xv=[0.0, 0.0, 1.0, 1.0], yv=[0.0, 1.0, 1.0, 0.0]),
        cell2d=[Disv.Cell2d(0, 0.50000000, 0.50000000, 5, (0, 1, 2, 3, 0))],
        length_units="feet",
    )


def test_dumps_disv_with_constant_arrays(disv_with_constant_arrays):
    disv = disv_with_constant_arrays
    dumped = dumps(COMPONENT_CONVERTER.unstructure(disv))
    print("DISV dump:")
    print(dumped)
    assert dumped

    loaded = loads(dumped)
    print("DISV load:")
    pprint(loaded)

    assert ["LENGTH_UNITS", "feet"] in loaded["OPTIONS"]
    assert _numbers(loaded["DIMENSIONS"]) == [["NLAY", 3], ["NCPL", 1], ["NVERT", 4]]
    assert ["TOP"] in loaded["GRIDDATA"]
    assert ["BOTM", "LAYERED"] in loaded["GRIDDATA"]
    assert ["CONSTANT", 30.0] in _numbers(loaded["GRIDDATA"])
    assert ["CONSTANT", 20.0] in _numbers(loaded["GRIDDATA"])
    assert ["CONSTANT", 10.0] in _numbers(loaded["GRIDDATA"])
    assert ["CONSTANT", 0.0] in _numbers(loaded["GRIDDATA"])


def test_dumps_disv_with_layered_arrays(disv_with_constant_arrays):
    disv = disv_with_constant_arrays
    disv.top[0] = 30.0
    disv.botm[0] = 20.0  # modify first cell to force layered output
    dumped = dumps(COMPONENT_CONVERTER.unstructure(disv))
    print("DISV dump:")
    print(dumped)
    assert dumped
    assert "BOTM LAYERED" in dumped

    loaded = loads(dumped)
    print("DIS load:")
    pprint(loaded)


def test_dumps_tdis():
    from flopy4.mf6.tdis import Tdis
    from flopy4.mf6.utils.time import Time

    tdis = Tdis.from_time(Time(perlen=[1.0, 2.0], nstp=[1, 2]))
    tdis.time_units = "days"

    dumped = dumps(COMPONENT_CONVERTER.unstructure(tdis))
    print("TDIS dump:")
    print(dumped)
    assert dumped
    assert "BEGIN PERIODDATA" in dumped
    assert " 1.0 1 1.0" in dumped
    assert " 2.0 2 1.0" in dumped
    assert "END PERIODDATA" in dumped

    loaded = loads(dumped)
    print("TDIS load:")
    pprint(loaded)


def test_tdis_nper_from_perioddata():
    from flopy4.mf6.tdis import Tdis

    assert Tdis(perioddata=[(1.0, 1, 1.0), (2.0, 2, 1.5)]).nper == 2
    tdis = Tdis(nper=3)
    assert [r.nstp for r in tdis.perioddata] == [1, 1, 1]
    with pytest.raises(ValueError, match="nper"):
        Tdis(nper=2, perioddata=[(1.0, 1, 1.0)] * 3)
    # perioddata's shape is exact (nper): too few rows is an error too
    with pytest.raises(ValueError, match="nper"):
        Tdis(nper=3, perioddata=[(1.0, 1, 1.0)] * 2)


def test_tdis_nper_default_is_still_explicit():
    """An explicit nper equal to the DFN default (1) is checked like any other."""
    from flopy4.mf6.tdis import Tdis

    tdis = Tdis()
    assert tdis.nper == 1
    assert [r.nstp for r in tdis.perioddata] == [1]
    assert Tdis(perioddata=[(1.0, 1, 1.0)] * 3).nper == 3
    with pytest.raises(ValueError, match="nper"):
        Tdis(nper=1, perioddata=[(1.0, 1, 1.0)] * 3)
    # only the default row is repeated to fill nper, not an equal explicit one
    assert len(Tdis(nper=3).perioddata) == 3
    with pytest.raises(ValueError, match="nper"):
        Tdis(nper=3, perioddata=((1.0, 1, 1.0),))


def test_ats_maxats_bounds_perioddata():
    """ATS perioddata's shape is a bound ("<=maxats"): fewer rows than an
    explicit maxats is fine, more is an error."""
    from flopy4.mf6.utl import Ats

    row = (1, 1.0, 0.1, 10.0, 2.0, 5.0)
    assert Ats(perioddata=[row, row]).maxats == 2
    assert Ats(maxats=5, perioddata=[row, row]).maxats == 5
    with pytest.raises(ValueError, match="maxats"):
        Ats(maxats=2, perioddata=[row] * 3)
    # an explicit maxats equal to the DFN default (1) still bounds the rows
    with pytest.raises(ValueError, match="maxats"):
        Ats(maxats=1, perioddata=[row, row])
    assert Ats().maxats is None


def test_tdis_round_trip():
    from flopy4.mf6.converter.egress.unstructure import unstructure_component
    from flopy4.mf6.converter.ingress.structure import structure_component
    from flopy4.mf6.tdis import Tdis

    tdis = Tdis(perioddata=[(1.0, 1, 1.0), (2.0, 2, 1.5)])
    text = dumps(unstructure_component(tdis))
    raw = loads(text)
    tdis2 = structure_component(raw, Tdis)
    assert tdis2.nper == 2
    assert tdis2.perioddata == tdis.perioddata


def test_disv_vertices_roundtrip(disv_with_constant_arrays):
    dumped = dumps(COMPONENT_CONVERTER.unstructure(disv_with_constant_arrays))
    assert "BEGIN VERTICES" in dumped
    assert "END VERTICES" in dumped

    loaded = loads(dumped)
    vertices = _numbers(loaded["VERTICES"])
    assert len(vertices) == 4
    # iv values are 1-based in the MF6 file
    assert vertices[0][0] == 1
    assert vertices[1][0] == 2
    assert vertices[2][0] == 3
    assert vertices[3][0] == 4
    # xv, yv values match the fixture: xv=[0,0,1,1], yv=[0,1,1,0]
    assert vertices[0][1] == pytest.approx(0.0)
    assert vertices[0][2] == pytest.approx(0.0)
    assert vertices[2][1] == pytest.approx(1.0)
    assert vertices[2][2] == pytest.approx(1.0)


def test_disu_round_trip():
    from flopy4.mf6.converter.egress.unstructure import unstructure_component
    from flopy4.mf6.converter.ingress.structure import structure_component
    from flopy4.mf6.gwf import Disu

    # two unit cells side by side
    disu = Disu(
        nodes=2,
        nja=4,
        nvert=6,
        top=1.0,
        bot=0.0,
        area=1.0,
        iac=[2, 2],
        ja=[0, 1, 1, 0],
        ihc=[0, 1, 0, 1],
        cl12=[0.0, 0.5, 0.0, 0.5],
        hwva=[0.0, 1.0, 0.0, 1.0],
        vertices=[
            (0, 0.0, 0.0),
            (1, 0.0, 1.0),
            (2, 1.0, 1.0),
            (3, 1.0, 0.0),
            (4, 2.0, 1.0),
            (5, 2.0, 0.0),
        ],
        cell2d=[
            Disu.Cell2d(0, 0.5, 0.5, 5, (0, 1, 2, 3, 0)),
            Disu.Cell2d(1, 1.5, 0.5, 5, (3, 2, 4, 5, 3)),
        ],
    )
    assert disu.get_dims() == {"nodes": 2, "nja": 4, "nvert": 6, "ncelldim": 1}

    text = dumps(unstructure_component(disu))
    raw = loads(text)
    # MF6 reads CONNECTIONDATA before VERTICES and CELL2D
    assert list(raw)[-4:] == ["GRIDDATA", "CONNECTIONDATA", "VERTICES", "CELL2D"]
    # ja is 0-based, 1-based in the file
    conn = raw["CONNECTIONDATA"]
    assert _numbers(conn[conn.index(["JA"]) + 2]) == [1, 2, 2, 1]

    disu2 = structure_component(raw, Disu)
    for name in ("top", "bot", "area", "iac", "ja", "ihc", "cl12", "hwva"):
        np.testing.assert_array_equal(getattr(disu2, name), getattr(disu, name))
    assert disu2.vertices == disu.vertices
    assert disu2.cell2d == disu.cell2d

    grid = disu2.to_grid()
    assert grid.nnodes == 2
    np.testing.assert_array_equal(grid.ja, [0, 1, 1, 0])


@pytest.mark.parametrize("dims", [None, {"nlay": 1, "nrow": 2, "ncol": 3}])
def test_gnc_round_trip(dims):
    from flopy4.mf6.converter.egress.unstructure import unstructure_component
    from flopy4.mf6.converter.ingress.structure import structure_component
    from flopy4.mf6.gwf import Gnc

    gnc = Gnc(
        gncdata=[
            Gnc.Gncdata((0, 0, 1), (0, 0, 2), ((0, 1, 1), (0, 1, 2)), (0.25, 0.25)),
            # a dummy contributing cell, zeros in the file, is None
            Gnc.Gncdata((0, 1, 1), (0, 1, 2), ((0, 0, 1), None), (0.5, 0.0)),
        ],
    )
    assert (gnc.numgnc, gnc.numalphaj) == (2, 2)
    raw = loads(dumps(unstructure_component(gnc)))
    assert _numbers(raw["GNCDATA"]) == [
        [1, 1, 2, 1, 1, 3, 1, 2, 2, 1, 2, 3, 0.25, 0.25],
        [1, 2, 2, 1, 2, 3, 1, 1, 2, 0, 0, 0, 0.5, 0.0],
    ]
    assert structure_component(raw, Gnc, context=LoadContext(dims=dims)).gncdata == gnc.gncdata


def test_gnc_numalphaj_mismatch():
    from flopy4.mf6.gwf import Gnc

    row = Gnc.Gncdata((0,), (1,), ((2,), (3,)), (0.25, 0.25))
    with pytest.raises(ValueError, match="numalphaj=1 but cellidsj has 2 values"):
        Gnc(numalphaj=1, gncdata=[row])


def test_evt_segments_round_trip():
    from flopy4.mf6.converter.egress.unstructure import unstructure_component
    from flopy4.mf6.converter.ingress.structure import structure_component
    from flopy4.mf6.gwf import Evt

    evt = Evt(
        stress_period_data={
            0: [
                ((0, 0, 0), 59.0, 0.01, 6.0, (0.5, 0.9), (1.0, 0.7)),
                ((0, 0, 1), 59.0, "etrate", 6.0, (0.4, "pxdp2"), (0.9, 0.6)),
            ]
        },
    )
    assert evt.nseg == 3
    raw = loads(dumps(unstructure_component(evt)))
    assert _numbers(raw["PERIOD 1"][0]) == [1, 1, 1, 59.0, 0.01, 6.0, 0.5, 0.9, 1.0, 0.7]
    evt2 = structure_component(
        raw, Evt, context=LoadContext(dims={"nlay": 1, "nrow": 1, "ncol": 2})
    )
    assert evt2.stress_period_data == evt.stress_period_data


def test_ts_round_trip():
    from flopy4.mf6.converter.egress.unstructure import unstructure_component
    from flopy4.mf6.converter.ingress.structure import structure_component
    from flopy4.mf6.utl import Ts

    ts = Ts(
        time_series_name=Ts.TimeSeriesName(time_series_names=("a", "b")),
        interpolation_method=Ts.InterpolationMethod(interpolation_method=("linear", "stepwise")),
        timeseries=[(0.0, (1.0, 2.0)), (10.0, (3.0, 4.0))],
    )
    raw = loads(dumps(unstructure_component(ts)))
    assert _numbers(raw["TIMESERIES"]) == [[0.0, 1.0, 2.0], [10.0, 3.0, 4.0]]
    ts2 = structure_component(raw, Ts)
    assert ts2.time_series_name == ts.time_series_name
    assert ts2.timeseries == ts.timeseries


def test_ts_names_mismatch():
    from flopy4.mf6.utl import Ts

    with pytest.raises(ValueError, match="time_series_names=1 but ts_array has 2 values"):
        Ts(
            time_series_name=Ts.TimeSeriesName(time_series_names=("a",)),
            timeseries=[(0.0, (1.0, 2.0))],
        )


def test_ts_reference_must_name_a_series(function_tmpdir, monkeypatch):
    """Writing checks that each name in a time-series column, aux and
    union arms included, is a series the package's TS6 files define, in
    any case, as MF6 needs."""
    from flopy4.mf6.gwf import Chd, Maw
    from flopy4.mf6.utl import Ts

    monkeypatch.chdir(function_tmpdir)

    def ts(name):
        return Ts(
            time_series_name=Ts.TimeSeriesName(time_series_names=(name,)),
            interpolation_method=Ts.InterpolationMethod(interpolation_method=("linear",)),
            timeseries=[(0.0, (1.0,)), (10.0, (2.0,))],
        )

    chd = Chd(
        auxiliary=["conc"],
        stress_period_data={0: [Chd.StressPeriodData(cellid=(0, 0, 0), head="HeadSeries")]},
        ts=[ts("headseries")],
        filename=function_tmpdir / "gwf.chd",
    )
    chd.write()

    chd.stress_period_data = {
        0: [Chd.StressPeriodData(cellid=(0, 0, 0), head=1.0, aux=("concseries",))]
    }
    with pytest.raises(
        ValueError, match=r"stress_period_data: period 0 names .*'concseries'.*\['headseries'\]"
    ):
        chd.write()

    maw = Maw(
        packagedata=[(0, 0.1, -10.0, 5.0, "THIEM", 1)],
        connectiondata=[(0, 0, (0, 0, 0), 0.0, -10.0, 1.0, 0.2)],
        stress_period_data={0: [Maw.StressPeriodData(ifno=0, mawsetting=Maw.Rate(rate="pumping"))]},
        filename=function_tmpdir / "gwf.maw",
    )
    with pytest.raises(ValueError, match=r"'pumping'.*none"):
        maw.write()
    maw.ts.append(ts("pumping"))
    maw.write()
    assert "pumping" in (function_tmpdir / "gwf.maw").read_text()


def test_ts_reference_typed(function_tmpdir, monkeypatch):
    """A time-series column holds a name as a `TimeSeriesRef`: a plain
    name converts to one (a numeric string to a float), on init and on
    assignment, aux values included. It's written as the name, loads back
    as a reference, and stays one through a DataFrame."""
    from flopy4.mf6.gwf import Chd
    from flopy4.mf6.utl import Ts

    monkeypatch.chdir(function_tmpdir)
    row = Chd.StressPeriodData(cellid=(0, 0, 0), head="HeadSeries", aux=["conc", "1.5", 2.0])
    assert row.head == TimeSeriesRef("HeadSeries")
    assert row.aux == (TimeSeriesRef("conc"), 1.5, 2.0)
    row.aux = (2.0,)
    assert row.aux == (2.0,)
    row.head = "2.5"
    assert row.head == 2.5
    row.head = TimeSeriesRef("headseries")
    assert row.head == TimeSeriesRef("headseries")

    ts = Ts(
        time_series_name=["headseries", "conc"],
        interpolation_method=["linear", "linear"],
        timeseries=[(0.0, (1.0, 2.0)), (10.0, (3.0, 4.0))],
    )
    chd = Chd(
        auxiliary=["conc"],
        boundnames=True,
        stress_period_data={0: [row, ((0, 0, 1), 1.0, "conc", "edge")]},
        ts=[ts],
        filename=function_tmpdir / "gwf.chd",
    )
    rows = chd.stress_period_data[0]
    assert rows[1].aux == (TimeSeriesRef("conc"),)
    assert rows[1].boundname == "edge"
    chd.write()
    lines = [line.split() for line in (function_tmpdir / "gwf.chd").read_text().splitlines()]
    assert ["1", "1", "1", "headseries", "2.0"] in lines
    assert ["1", "1", "2", "1.0", "conc", "edge"] in lines
    loaded = Chd.load(function_tmpdir / "gwf.chd")
    assert loaded.stress_period_data[0] == rows

    df = chd.to_dataframe()
    assert df["head"].tolist() == [TimeSeriesRef("headseries"), 1.0]
    chd.from_dataframe(df)
    assert chd.stress_period_data[0] == rows


def test_series_attributes_from_values():
    """A TS6 or TAS6 file's attributes can be given as their values, and
    are written and checked as the records would be."""
    from flopy4.mf6.converter.egress.unstructure import unstructure_component
    from flopy4.mf6.gwf import Chd, Rcha
    from flopy4.mf6.utl import Tas, Ts

    ts = Ts(
        time_series_name=["a", "b"],
        interpolation_method=["linear", "stepwise"],
        sfacrecord_single=2.0,
        timeseries=[(0.0, (1.0, 2.0))],
    )
    assert ts.time_series_name == Ts.TimeSeriesName(time_series_names=("a", "b"))
    assert ts.sfacrecord_single == Ts.SfacrecordSingle(sfacval=2.0)
    assert Ts(sfac=(1.0, 2.0)).sfac == Ts.Sfac(sfacval=(1.0, 2.0))
    raw = loads(dumps(unstructure_component(ts)))
    assert _numbers(raw["ATTRIBUTES"]) == [
        ["NAMES", "a", "b"],
        ["METHODS", "linear", "stepwise"],
        ["SFAC", 2.0],
    ]
    Chd(stress_period_data={0: [((0, 0, 0), "a")]}, ts=[ts])._check_ts_refs()

    tas = Tas(time_series_name="rch", interpolation_method="linear", tas_array={0.0: [1.0]})
    assert tas.time_series_name == Tas.TimeSeriesName(time_series_name=("rch",))
    assert tas.interpolation_method == Tas.InterpolationMethod(interpolation_method="linear")
    Rcha(recharge={0: "rch"}, tas=[tas])._check_tas_refs()


@pytest.mark.parametrize(
    "cls_path, name, value, record",
    [
        ("gwf.Npf", "rewet", (1.0, 1, 0), ("Rewet", (1.0, 1, 0))),
        ("gwf.Npf", "rewet", {"wetfct": 1.0, "iwetit": 1, "ihdwet": 0}, ("Rewet", (1.0, 1, 0))),
        ("gwf.Npf", "rewet", "WETFCT 1.0 IWETIT 1 IHDWET 0", ("Rewet", (1.0, 1, 0))),
        ("gwf.Npf", "xt3doptions", True, ("Xt3doptions", ())),
        ("gwf.Npf", "xt3doptions", {"rhs": True}, ("Xt3doptions", (True,))),
        ("gwf.Oc", "headprint", "COLUMNS 10 WIDTH 12 DIGITS 6 GENERAL", ("Headprint", None)),
        pytest.param(
            "gwt.Oc",
            "concentrationprint",
            (10, 12, 6, "GENERAL"),
            ("Concentrationprint", None),
            marks=new_print_format,
        ),
        (
            "gwe.Oc",
            "temperatureprint",
            {"format_": "GENERAL", "columns": 10, "width": 12, "digits": 6},
            ("Temperatureprint", None),
        ),
        ("gwt.Ist", "cimprint", "COLUMNS 10 WIDTH 12 DIGITS 6 GENERAL", ("Cimprint", None)),
        ("ims.Ims", "rclose", 1e-4, ("Rclose", (1e-4,))),
        ("ims.Ims", "rclose", (1e-4, "strict"), ("Rclose", (1e-4, "strict"))),
        ("ims.Ims", "no_ptc", True, ("NoPtc", ())),
    ],
)
def test_record_fields_from_values(cls_path, name, value, record):
    """A record field takes its plain values, and writes and loads back as
    the record would."""
    import importlib

    from flopy4.mf6.converter.egress.unstructure import unstructure_component
    from flopy4.mf6.converter.ingress.structure import structure_component

    module, cls_name = cls_path.rsplit(".", 1)
    cls = getattr(importlib.import_module(f"flopy4.mf6.{module}"), cls_name)
    rec_name, args = record
    if args is None:  # a print format, one nested Format
        args = (cls.Format(columns=10, width=12, digits=6, format_="GENERAL"),)
    expected = getattr(cls, rec_name)(*args)
    component = cls(**{name: value})
    assert getattr(component, name) == expected
    raw = loads(dumps(unstructure_component(component)))
    assert raw == loads(dumps(unstructure_component(cls(**{name: expected}))))
    assert getattr(structure_component(raw, cls), name) == expected


@pytest.mark.parametrize(
    "cls_path, name, value, match",
    [
        ("gwf.Npf", "rewet", [1.0, 1, 0], "tuple of its values, not a list"),
        ("gwf.Npf", "rewet", 1.0, "missing 2 required"),
        ("gwf.Npf", "rewet", ("a", 1, 0), "Rewet.wetfct can't be str"),
        ("gwf.Npf", "xt3doptions", 1.0, "Xt3doptions.rhs can't be float"),
        ("ims.Ims", "rclose", True, r"needs values \(inner_rclose\), not a bool"),
        ("gwf.Oc", "headprint", True, r"needs values \(formatrecord\), not a bool"),
    ],
)
def test_record_fields_invalid(cls_path, name, value, match):
    import importlib

    module, cls_name = cls_path.rsplit(".", 1)
    cls = getattr(importlib.import_module(f"flopy4.mf6.{module}"), cls_name)
    with pytest.raises(TypeError, match=match):
        cls(**{name: value})
    component = cls()
    with pytest.raises(TypeError, match=match):
        setattr(component, name, value)


@pytest.mark.parametrize(
    "cls_path, name, value",
    [
        ("gwf.Gwf", "newtonoptions", "garbage"),
        ("gwf.Npf", "xt3doptions", "garbage"),
        ("gwf.Npf", "xt3doptions", "XT3D RHS garbage"),
        ("gwf.Npf", "rewet", "garbage"),
        ("gwf.Oc", "headprint", "COLUMNS 10 WIDTH 12 DIGITS 6 GENERAL garbage"),
    ],
)
def test_record_string_unknown_token_raises(cls_path, name, value):
    import importlib

    module, cls_name = cls_path.rsplit(".", 1)
    cls = getattr(importlib.import_module(f"flopy4.mf6.{module}"), cls_name)
    with pytest.raises(ValueError, match="garbage"):
        cls(**{name: value})


def test_record_tuple_checks_array_elements():
    from flopy4.mf6.utl.ts import Ts

    assert Ts.Sfac.convert((1.0, 2)).sfacval == (1.0, 2)
    with pytest.raises(TypeError, match="Sfac.sfacval can't be"):
        Ts.Sfac.convert(("a", "b"))


def test_record_field_set_after_construction():
    """Setting a record field converts as construction does, and the writer
    refuses a record field holding something else."""
    from flopy4.mf6.converter.egress.unstructure import unstructure_component
    from flopy4.mf6.gwf import Npf

    npf = Npf()
    npf.rewet = (1.0, 1, 0)
    assert npf.rewet == Npf.Rewet(1.0, 1, 0)
    object.__setattr__(npf, "rewet", [1.0, 1, 0])  # bypasses the converter
    with pytest.raises(TypeError, match="Npf.rewet must be a Npf.Rewet, not list"):
        unstructure_component(npf)


def test_union_field_takes_arm_values():
    """A row's union field builds its arm from the arm's values, by keyword,
    or takes one of its words; anything else raises."""
    from flopy4.mf6.gwf import Maw, Oc

    row = Maw.StressPeriodData(ifno=0, mawsetting=("status", "active"))
    assert row.mawsetting == Maw.Status(status="active")
    assert row.to_tokens() == (1, "STATUS", "active")
    row.mawsetting = ("RATE", -1.0)
    assert row.mawsetting == Maw.Rate(rate=-1.0)
    assert Oc.Save(rtype="HEAD", ocsetting="all").ocsetting == "ALL"
    assert Oc.Save(rtype="HEAD", ocsetting=("frequency", 2)).ocsetting == Oc.Frequency(2)
    with pytest.raises(ValueError, match="no arm"):
        Maw.StressPeriodData(ifno=0, mawsetting=("bogus", 1))


def test_union_field_rows_from_dicts():
    """A row with a union field (MAW's, LKT's) builds from a dict of its
    columns, the union field given as its arm's values."""
    from flopy4.mf6.gwf import Maw
    from flopy4.mf6.gwt import Lkt

    maw = Maw(
        stress_period_data={
            0: [
                {"ifno": 0, "mawsetting": ("rate", -1.0)},
                {"ifno": 1, "mawsetting": Maw.Status(status="INACTIVE")},
            ]
        }
    )
    assert maw.stress_period_data[0] == [
        Maw.StressPeriodData(ifno=0, mawsetting=Maw.Rate(rate=-1.0)),
        Maw.StressPeriodData(ifno=1, mawsetting=Maw.Status(status="INACTIVE")),
    ]
    lkt = Lkt(stress_period_data={0: [{"ifno": 0, "laksetting": ("concentration", 1.5)}]})
    assert lkt.stress_period_data[0][0].laksetting == Lkt.Concentration(concentration=1.5)
    with pytest.raises(ValueError, match="no arm"):
        Maw(stress_period_data={0: [{"ifno": 0, "mawsetting": ("bogus", 1)}]})


def test_maw_round_trip():
    from flopy4.mf6.converter.egress.unstructure import unstructure_component
    from flopy4.mf6.converter.ingress.structure import structure_component
    from flopy4.mf6.gwf import Maw

    maw = Maw(
        packagedata=[(0, 0.1, -10.0, 5.0, "THIEM", 2), (1, 0.1, -10.0, 5.0, "SKIN", 1)],
        connectiondata=[
            (0, 0, (0, 0, 0), 0.0, -10.0, 1.0, 0.2),
            (0, 1, (1, 0, 0), 0.0, -10.0, 1.0, 0.2),
            (1, 0, (0, 0, 1), 0.0, -10.0, 1.0, 0.2),
        ],
        stress_period_data={
            0: [
                Maw.StressPeriodData(ifno=0, mawsetting=Maw.Rate(rate=-100.0)),
                Maw.StressPeriodData(ifno=1, mawsetting=Maw.Status(status="INACTIVE")),
            ]
        },
    )
    raw = loads(dumps(unstructure_component(maw)))
    assert _numbers(raw["CONNECTIONDATA"][1]) == [1, 2, 2, 1, 1, 0.0, -10.0, 1.0, 0.2]
    maw2 = structure_component(
        raw, Maw, context=LoadContext(dims={"nlay": 2, "nrow": 1, "ncol": 2})
    )
    assert maw2.packagedata == maw.packagedata
    assert maw2.connectiondata == maw.connectiondata
    assert maw2.stress_period_data == maw.stress_period_data


def test_hfb_round_trip():
    from flopy4.mf6.converter.egress.unstructure import unstructure_component
    from flopy4.mf6.converter.ingress.structure import structure_component
    from flopy4.mf6.gwf import Hfb

    hfb = Hfb(
        stress_period_data={0: [((0, 0, 0), (0, 0, 1), 0.001), ((0, 1, 0), (0, 1, 1), 0.002)]}
    )
    assert hfb.maxhfb == 2
    raw = loads(dumps(unstructure_component(hfb)))
    assert _numbers(raw["PERIOD 1"][0]) == [1, 1, 1, 1, 1, 2, 0.001]
    hfb2 = structure_component(
        raw, Hfb, context=LoadContext(dims={"nlay": 1, "nrow": 2, "ncol": 2})
    )
    assert hfb2.stress_period_data == hfb.stress_period_data


def test_uzf_round_trip():
    from flopy4.mf6.converter.egress.unstructure import unstructure_component
    from flopy4.mf6.converter.ingress.structure import structure_component
    from flopy4.mf6.gwf import Uzf

    uzf = Uzf(
        packagedata=[
            (0, (0,), 1, 1, 0.001, 1.0, 0.05, 0.25, 0.05, 4.0),
            (1, (1,), 0, None, 0.001, 1.0, 0.05, 0.25, 0.05, 4.0),
        ],
        stress_period_data={0: [(0, 0.01, 0.001, 2.25, 0.05, 0.0, 0.0, 0.0)]},
    )
    raw = loads(dumps(unstructure_component(uzf)))
    # ivertcon 1 -> 2; None (no underlying cell) -> 0
    assert [r[3] for r in _numbers(raw["PACKAGEDATA"])] == [2, 0]
    uzf2 = structure_component(raw, Uzf, context=LoadContext(dims={"nodes": 2}))
    assert uzf2.packagedata == uzf.packagedata
    assert uzf2.stress_period_data == uzf.stress_period_data


def test_sfr_connections_round_trip():
    from flopy4.mf6.converter.egress.unstructure import unstructure_component
    from flopy4.mf6.converter.ingress.structure import structure_component
    from flopy4.mf6.gwf import Sfr

    reach = (1.0, 1.0, 1e-3, 0.0, 0.1, 0.0, 0.03)
    sfr = Sfr(
        packagedata=[
            (0, (0, 0, 0), *reach, 1, 1.0, 0),
            (1, (0, 0, 1), *reach, 2, 1.0, 0),
            (2, (0, 0, 2), *reach, 1, 1.0, 0),
        ],
        connectiondata=[(0, ((1, -1),)), (1, ((0, 1), (2, -1))), (2, ((1, 1),))],
    )
    # ints as in the file: 1-based, signed
    assert Sfr(packagedata=sfr.packagedata, connectiondata=[(0, -2), (1, 1, -3), (2, 2)]) == sfr
    raw = loads(dumps(unstructure_component(sfr)))
    assert _numbers(raw["CONNECTIONDATA"]) == [[1, -2], [2, 1, -3], [3, 2]]
    sfr2 = structure_component(
        raw, Sfr, context=LoadContext(dims={"nlay": 1, "nrow": 1, "ncol": 3})
    )
    assert sfr2.connectiondata == sfr.connectiondata


def test_sfr_ncon_mismatch():
    from flopy4.mf6.gwf import Sfr

    reach = (1.0, 1.0, 1e-3, 0.0, 0.1, 0.0, 0.03)
    with pytest.raises(ValueError, match="ic has 2 values but packagedata.ncon is 1"):
        Sfr(
            packagedata=[(0, (0, 0, 0), *reach, 1, 1.0, 0), (1, (0, 0, 1), *reach, 1, 1.0, 0)],
            connectiondata=[(0, ((1, -1), (1, 1))), (1, ((0, 1),))],
        )


def test_sfr_signed_index_zero():
    from flopy4.mf6.gwf import Sfr

    with pytest.raises(ValueError, match="1-based, got 0"):
        Sfr.Connectiondata(ifno=0, ic=(0,))


def test_sfr_diversion_row():
    from flopy4.mf6.gwf import Sfr

    # the row's ifno, then the setting: its keyword, then its own index
    row = Sfr.StressPeriodData(ifno=0, sfrsetting=Sfr.Diversion(idv=1, divflow=0.5))
    assert row.to_tokens() == (1, "DIVERSION", 2, 0.5)
    assert Sfr.StressPeriodData.from_tokens([1, "diversion", 2, 0.5]) == row


def test_sfr_unconnected_reach_round_trip():
    from flopy4.mf6.converter.egress.unstructure import unstructure_component
    from flopy4.mf6.converter.ingress.structure import structure_component
    from flopy4.mf6.gwf import Sfr

    reach = (1.0, 1.0, 1e-3, 0.0, 0.1, 0.0, 0.03)
    sfr = Sfr(
        packagedata=[(0, (0, 0, 0), *reach, 1, 1.0, 0), (1, None, *reach, 1, 1.0, 0)],
        connectiondata=[(0, ((1, -1),)), (1, ((0, 1),))],
    )
    raw = loads(dumps(unstructure_component(sfr)))
    # no cell is zeros, of the grid's width (here from the other row's)
    assert _numbers(raw["PACKAGEDATA"][1][1:4]) == [0, 0, 0]
    context = LoadContext(dims={"nlay": 1, "nrow": 1, "ncol": 1})
    sfr2 = structure_component(raw, Sfr, context=context)
    assert sfr2.packagedata == sfr.packagedata
    # MF6's deprecated NONE reads the same
    raw["PACKAGEDATA"][1][1:4] = ["NONE"]
    assert structure_component(raw, Sfr, context=context).packagedata == sfr.packagedata


def test_sfr_all_unconnected_reaches_round_trip():
    """Every reach unconnected (no row has a real cellid, unlike
    `test_sfr_unconnected_reach_round_trip`) is the case ItemTable's
    columnar fast path used to drop the cellid column entirely, shifting
    every later token left by one. A parent grid (not just another row's
    cellid) is needed to know the width to write zeros with here."""
    from flopy4.mf6.converter.egress.unstructure import unstructure_component
    from flopy4.mf6.converter.ingress.structure import structure_component
    from flopy4.mf6.gwf import Dis, Gwf, Sfr

    reach = (1.0, 1.0, 1e-3, 0.0, 0.1, 0.0, 0.03)
    gwf = Gwf(dis=Dis(nlay=1, nrow=1, ncol=1, top=1.0, botm=0.0))
    sfr = Sfr(
        parent=gwf,
        packagedata=[(0, None, *reach, 0, 1.0, 0), (1, None, *reach, 0, 1.0, 0)],
        connectiondata=[(0, ()), (1, ())],
    )
    raw = loads(dumps(unstructure_component(sfr)))
    assert _numbers(raw["PACKAGEDATA"][0][1:4]) == [0, 0, 0]
    assert _numbers(raw["PACKAGEDATA"][1][1:4]) == [0, 0, 0]
    context = LoadContext(dims={"nlay": 1, "nrow": 1, "ncol": 1})
    sfr2 = structure_component(raw, Sfr, context=context)
    assert sfr2.packagedata == sfr.packagedata


@pytest.mark.parametrize("lakeout", [[1, None], [None, None]])
def test_lak_outlet_no_lake_round_trip(tmp_path, lakeout):
    """An outlet to no lake is None, 0 in the file, as a cellid's no cell,
    and FILL_INT64 in its table's column, including when no outlet has a
    lake (still a column: None is no row, not a default)."""
    from flopy4.mf6.constants import FILL_INT64
    from flopy4.mf6.converter.egress.unstructure import unstructure_component
    from flopy4.mf6.gwf import Lak

    def lak_(lakeout):
        return Lak(
            nlakes=2,
            noutlets=2,
            packagedata=[(0, 1.0, 1), (1, 1.0, 1)],
            outlets=[(i, 0, o, "SPECIFIED", 0.0, 0.0, 0.0, 0.0) for i, o in enumerate(lakeout)],
        )

    lak = lak_(lakeout)
    assert [o.lakeout for o in lak.outlets] == lakeout
    col = lak.outlets.columns["lakeout"]
    assert col.tolist() == [FILL_INT64 if o is None else o for o in lakeout]
    file = [0 if o is None else o + 1 for o in lakeout]
    raw = loads(dumps(unstructure_component(lak)))
    assert [r[2] for r in raw["OUTLETS"]] == [str(o) for o in file]

    path = tmp_path / "m.lak"
    path.write_text(dumps(unstructure_component(lak)))
    lak2 = Lak.load(path, context=LoadContext(workspace=tmp_path))
    assert [o.lakeout for o in lak2.outlets] == lakeout
    assert lak2.outlets == lak.outlets


@pytest.mark.parametrize("ivertcon", [[1, None], [None, None]])
def test_uzf_no_ivertcon_tokens(tmp_path, ivertcon):
    """An all-numbers table's tokens (`ItemTable.tokens`) write no row as
    0, including when no row has one (still a column), and reads 0 as None."""
    from flopy4.mf6.converter.egress.unstructure import unstructure_component
    from flopy4.mf6.gwf import Uzf

    uzf = Uzf(
        packagedata=[
            (i, (i,), 1, v, 0.001, 1.0, 0.05, 0.25, 0.05, 4.0) for i, v in enumerate(ivertcon)
        ],
    )
    assert uzf.packagedata.columns["ivertcon"].dtype == np.int64
    tokens = uzf.packagedata.tokens()
    assert tokens is not None
    assert [r[3] for r in tokens] == [0 if v is None else v + 1 for v in ivertcon]
    assert [r.to_tokens(ncelldim=1)[3] for r in uzf.packagedata] == [r[3] for r in tokens]
    path = tmp_path / "m.uzf"
    path.write_text(dumps(unstructure_component(uzf)))
    context = LoadContext(workspace=tmp_path, dims={"nodes": 2})
    assert [r.ivertcon for r in Uzf.load(path, context=context).packagedata] == ivertcon


def test_cellid_no_cell_needs_allow_zero():
    from flopy4.mf6.gwf import Chd

    with pytest.raises(ValueError, match="no cellid given"):
        Chd.StressPeriodData(None, 1.0).to_tokens()


def test_loads_block_header_remark():
    # MF6 ignores anything after the block index (MAW's legacy STEADY-STATE)
    raw = loads("BEGIN PERIOD 1 STEADY-STATE\n  1 RATE -1.0\nEND PERIOD\n")
    assert raw == {"PERIOD 1": [["1", "RATE", "-1.0"]]}


def test_record_flag_options():
    """A record that's a keyword and its options, all optional, can be
    given as a bool: True is the bare record, False leaves it out."""
    from flopy4.mf6.converter.egress.unstructure import unstructure_component
    from flopy4.mf6.gwf import Gwf, Npf

    gwf = Gwf(name="m", newtonoptions=True)
    assert gwf.newtonoptions == Gwf.Newtonoptions()
    assert "\n NEWTON\n" in dumps(unstructure_component(gwf))
    gwf.newtonoptions = False
    assert gwf.newtonoptions is None
    assert "NEWTON" not in dumps(unstructure_component(gwf))
    gwf.newtonoptions = Gwf.Newtonoptions(under_relaxation=True)
    assert "NEWTON UNDER_RELAXATION" in dumps(unstructure_component(gwf))

    npf = Npf(xt3doptions=True, cvoptions=np.True_, k=1.0)
    text = dumps(unstructure_component(npf))
    assert "\n XT3D\n" in text
    assert "\n VARIABLECV\n" in text


@pytest.mark.parametrize("model", ["gwf", "gwt", "gwe", "prt"])
def test_model_list_option_name(model):
    import importlib

    from flopy4.mf6.converter.egress.unstructure import unstructure_component

    cls = getattr(importlib.import_module(f"flopy4.mf6.{model}"), model.capitalize())
    text = dumps(unstructure_component(cls(name="m", list_="m.lst")))
    assert " LIST m.lst" in text
    assert "LIST_" not in text


def test_simulation_options_roundtrip():
    from flopy4.mf6.converter.egress.unstructure import unstructure_component
    from flopy4.mf6.converter.ingress.structure import structure_component
    from flopy4.mf6.simulation import Simulation

    text = """BEGIN OPTIONS
  CONTINUE
  NOCHECK
  MEMORY_PRINT_OPTION summary
  MAXERRORS 5
  PRINT_INPUT
END OPTIONS
BEGIN SOLUTIONGROUP 1
  MXITER 3
END SOLUTIONGROUP
"""
    sim = structure_component(loads(text), Simulation)
    assert sim.continue_ and sim.nocheck and sim.print_input
    assert sim.memory_print_option == "summary"
    assert sim.maxerrors == 5
    # a value per solution group; the file's is the first group's
    assert sim.mxiter == {1: 3}

    out = dumps(unstructure_component(sim))
    for line in ("CONTINUE", "NOCHECK", "MEMORY_PRINT_OPTION summary", "MAXERRORS 5", "MXITER 3"):
        assert f" {line}\n" in out
    assert "CONTINUE_" not in out


def test_oc_head_file_and_print_format():
    from flopy4.mf6.converter.egress.unstructure import unstructure_component
    from flopy4.mf6.converter.ingress.structure import structure_component
    from flopy4.mf6.gwf import Oc

    text = """BEGIN OPTIONS
  HEAD FILEOUT m.hds
  HEAD PRINT_FORMAT COLUMNS 10 WIDTH 11 DIGITS 4 GENERAL
END OPTIONS
BEGIN PERIOD 1
  SAVE HEAD STEPS 1 5 10
END PERIOD
"""
    oc = structure_component(loads(text), Oc)
    assert str(oc.head_file) == "m.hds"
    assert oc.headprint.formatrecord.columns == 10
    out = dumps(unstructure_component(oc))
    assert "HEAD FILEOUT m.hds" in out
    assert "HEAD PRINT_FORMAT COLUMNS 10 WIDTH 11 DIGITS 4 GENERAL" in out
    assert "STEPS 1 5 10\n" in out


@new_print_format
def test_oc_print_format_without_format_word():
    """The format word is optional. Left out, it stays out when written,
    rather than being written as None."""
    from flopy4.mf6.converter.egress.unstructure import unstructure_component
    from flopy4.mf6.converter.ingress.structure import structure_component
    from flopy4.mf6.gwf import Oc

    text = """BEGIN OPTIONS
  HEAD PRINT_FORMAT COLUMNS 10 WIDTH 11 DIGITS 4
END OPTIONS
"""
    oc = structure_component(loads(text), Oc)
    assert oc.headprint.formatrecord == Oc.Format(columns=10, width=11, digits=4)
    assert oc.headprint.formatrecord.format_ is None
    assert " HEAD PRINT_FORMAT COLUMNS 10 WIDTH 11 DIGITS 4\n" in dumps(unstructure_component(oc))


_PRINT_FORMATS = [
    ("gwf-oc", "HEAD"),
    ("gwt-oc", "CONCENTRATION"),
    ("gwe-oc", "TEMPERATURE"),
    ("chf-oc", "QOUTFLOW"),
    ("olf-oc", "QOUTFLOW"),
    ("gwt-ist", "CIM"),
]


@pytest.mark.parametrize("dfn_name, word", _PRINT_FORMATS)
@pytest.mark.parametrize("format_", [pytest.param("", marks=new_print_format), " GENERAL"])
def test_typed_print_format_word_optional(dfn_name, word, format_):
    """Every component with a print format parses it with or without the
    format word, and a word that's there is still the format."""
    from flopy4.mf6.codec.reader import loads_typed

    text = (
        f"BEGIN OPTIONS\n  {word} PRINT_FORMAT COLUMNS 10 WIDTH 11 DIGITS 4{format_}\nEND OPTIONS\n"
    )
    records = loads_typed(text, dfn_name)["options"]
    assert len(records) == 1
    expected = {"columns": 10, "width": 11, "digits": 4}
    if format_:
        expected["format"] = format_.strip()
    assert next(iter(records.values())) == {"formatrecord": expected}


@pytest.mark.parametrize("dfn_name, word", _PRINT_FORMATS)
@pytest.mark.parametrize(
    "record",
    [
        "COLUMNS 10",
        "COLUMNS 10 WIDTH 11",
        pytest.param("COLUMNS 10 WIDTH 11 FIXED", marks=new_print_format),
        "COLUMNS 10 DIGITS 4",
        pytest.param("GENERAL", marks=new_print_format),
    ],
)
def test_typed_print_format_partial_rejected(dfn_name, word, record):
    """COLUMNS, WIDTH and DIGITS are all required, in that order. MF6 used
    to ignore a format that stopped early, and rejects it since
    MODFLOW-ORG/modflow6#3129."""
    from lark.exceptions import UnexpectedInput

    from flopy4.mf6.codec.reader import loads_typed

    text = f"BEGIN OPTIONS\n  {word} PRINT_FORMAT {record}\nEND OPTIONS\n"
    with pytest.raises(UnexpectedInput):
        loads_typed(text, dfn_name)


def test_ims_rclose_and_unknown_block():
    from flopy4.mf6.converter.egress.unstructure import unstructure_component
    from flopy4.mf6.converter.ingress.structure import structure_component
    from flopy4.mf6.ims import Ims

    text = """BEGIN LINEAR
  INNER_MAXIMUM 50
  INNER_RCLOSE 1.0e-5 STRICT
  LINEAR_ACCELERATION bicgstab
END LINEAR
BEGIN XMD
  INNER_MAXIMUM 30
  LINEAR_ACCELERATION cg
END XMD
"""
    with pytest.warns(UserWarning, match="unknown block XMD"):
        ims = structure_component(loads(text), Ims)
    assert ims.inner_maximum == 50
    assert ims.linear_acceleration == "bicgstab"
    assert (ims.rclose.inner_rclose, ims.rclose.rclose_option) == (1e-5, "STRICT")
    assert "INNER_RCLOSE 1e-05 STRICT" in dumps(unstructure_component(ims))


def test_dumps_chd():
    from flopy4.mf6.gwf import Chd

    chd = Chd(
        save_flows=True,
        print_input=True,
        stress_period_data={0: [((0, 0, 0), 10.0), ((0, 9, 9), 20.0)]},
    )

    dumped = dumps(COMPONENT_CONVERTER.unstructure(chd))
    print("CHD dump:")
    print(dumped)

    assert "BEGIN PERIOD 1" in dumped
    assert "END PERIOD 1" in dumped

    period_section = dumped.split("BEGIN PERIOD 1")[1].split("END PERIOD 1")[0].strip()
    lines = [line.strip() for line in period_section.split("\n") if line.strip()]

    assert len(lines) == 2
    assert "1 1 1 10.0" in dumped
    assert "1 10 10 20.0" in dumped
    assert "3e+30" not in dumped
    assert "3.0e+30" not in dumped

    loaded = loads(dumped)
    print("CHD load:")
    pprint(loaded)


@pytest.mark.parametrize(
    "style",
    ["list_of_tuples", "recarray", "dict_of_columns", "list_of_dicts"],
)
def test_chd_spd_input_styles(style):
    """All SPD input styles produce identical MF6 output."""
    from flopy4.mf6.converter.ingress.structure import structure_component
    from flopy4.mf6.gwf.chd import Chd

    # Build SPD in each style for the same 2-cell boundary
    if style == "list_of_tuples":
        spd = {0: [((0, 0, 0), 1.0), ((0, 9, 9), 0.0)]}
    elif style == "recarray":
        dtype = np.dtype([("cellid", np.int64, (3,)), ("head", "O")])
        arr = np.zeros(2, dtype=dtype)
        arr["cellid"][0] = (0, 0, 0)
        arr["cellid"][1] = (0, 9, 9)
        arr["head"][0] = 1.0
        arr["head"][1] = 0.0
        spd = {0: arr.view(np.recarray)}
    elif style == "dict_of_columns":
        spd = {0: {"cellid": [(0, 0, 0), (0, 9, 9)], "head": [1.0, 0.0]}}
    elif style == "list_of_dicts":
        spd = {0: [{"cellid": (0, 0, 0), "head": 1.0}, {"cellid": (0, 9, 9), "head": 0.0}]}

    chd = Chd(stress_period_data=spd)
    dumped = dumps(COMPONENT_CONVERTER.unstructure(chd))

    # All styles must produce the same period block
    assert "BEGIN PERIOD 1" in dumped
    assert "1 1 1 1.0" in dumped
    assert "1 10 10 0.0" in dumped

    # Round-trip: reload and verify recarray contents
    loaded = loads(dumped)
    chd2 = structure_component(loaded, Chd)
    rec = chd2.stress_period_data[0]
    assert len(rec) == 2
    assert tuple(rec[0].cellid) == (0, 0, 0)
    assert float(rec[0].head) == 1.0
    assert tuple(rec[1].cellid) == (0, 9, 9)
    assert float(rec[1].head) == 0.0


def test_dumps_chdg():
    """Chdg (G-variant CHD) uses READARRAY period arrays (head per stress period)."""
    from flopy4.mf6.gwf import Chdg

    nper, nlay, ncpl = 1, 2, 9
    FILL = 3.0e30
    head = np.full((nper, nlay, ncpl), FILL, dtype=float)
    head[0, 0, 0] = 1.0
    head[0, 0, 8] = 0.0

    chd = Chdg(
        save_flows=True,
        print_input=True,
        head=head,
        dims={"nper": nper, "ncpl": ncpl, "nlay": nlay},
    )

    dumped = dumps(COMPONENT_CONVERTER.unstructure(chd))
    print("CHDG dump:")
    print(dumped)

    assert "READARRAYGRID" in dumped
    assert "BEGIN PERIOD 1" in dumped
    assert "END PERIOD 1" in dumped
    assert "HEAD LAYERED" in dumped
    assert "INTERNAL" in dumped
    assert "1.0" in dumped
    assert "0.0" in dumped

    loaded = loads(dumped)
    print("CHDG load:")
    pprint(loaded)


def test_dumps_rcha():
    """Rcha (A-variant RCH) uses READARRAY period arrays (recharge per stress period)."""
    from flopy4.mf6.gwf import Rcha

    nper, ncpl = 1, 9
    FILL = 3.0e30
    recharge = np.full((nper, ncpl), FILL, dtype=float)
    recharge[0, 4] = 1.0e-3

    rch = Rcha(
        save_flows=True,
        print_input=True,
        recharge=recharge,
        dims={"nper": nper, "ncpl": ncpl},
    )

    dumped = dumps(COMPONENT_CONVERTER.unstructure(rch))
    print("RCHA dump:")
    print(dumped)

    assert "READASARRAYS" in dumped
    assert "BEGIN PERIOD 1" in dumped
    assert "END PERIOD 1" in dumped
    assert "RECHARGE" in dumped
    assert "INTERNAL" in dumped
    assert "0.001" in dumped

    loaded = loads(dumped)
    print("RCHA load:")
    pprint(loaded)


def test_rcha_irch_round_trip():
    from flopy4.mf6.converter.egress.unstructure import unstructure_component
    from flopy4.mf6.converter.ingress.structure import structure_component
    from flopy4.mf6.gwf import Rcha

    nper, ncpl = 2, 3
    dims = {"nper": nper, "nlay": 2, "ncpl": ncpl, "nodes": 2 * ncpl}
    # irch given only in period 0: an int array, no fill value
    rch = Rcha(irch={0: np.array([0, 1, 0])}, recharge=np.full((nper, ncpl), 1e-3), dims=dims)

    raw = loads(dumps(unstructure_component(rch)))
    # irch is 0-based, 1-based in the file
    period = raw["PERIOD 1"]
    assert _numbers(period[period.index(["IRCH"]) + 2]) == [1, 2, 1]
    assert ["IRCH"] not in raw["PERIOD 2"]

    rch2 = structure_component(raw, Rcha, context=LoadContext(dims=dims))
    assert list(rch2.irch) == [0]
    assert rch2.irch[0].dtype == np.int64
    np.testing.assert_array_equal(rch2.irch[0], [0, 1, 0])
    np.testing.assert_array_equal(rch2.period_array("irch", nper=nper)[1], [0, 1, 0])


def test_welg_cleared_period_round_trip():
    """A grid period whose stress arrays are all DNODATA clears every boundary:
    an empty period block, which loads back as a clear. A period not given
    fills forward."""
    from flopy4.mf6._types import array_eq
    from flopy4.mf6.converter.egress.unstructure import unstructure_component
    from flopy4.mf6.converter.ingress.structure import structure_component
    from flopy4.mf6.gwf import Welg

    dims = {"nper": 4, "nlay": 1, "ncpl": 3, "nodes": 3}
    welg = Welg(
        auxiliary=["conc"],
        q={0: np.array([-1.0, FILL_DNODATA, -2.0]), 2: np.full(3, FILL_DNODATA)},
        aux={0: {"conc": np.array([5.0, FILL_DNODATA, 6.0])}},
    )

    text = dumps(unstructure_component(welg))
    assert "BEGIN PERIOD 2" not in text.upper()
    cleared = text.upper().split("BEGIN PERIOD 3")[1].split("END PERIOD")[0]
    assert cleared.strip() == ""

    welg2 = structure_component(loads(text), Welg, context=LoadContext(dims=dims))
    assert welg2.q[2] is None
    assert array_eq(welg2.q, welg.q)
    assert array_eq(welg2.aux, welg.aux)
    np.testing.assert_array_equal(
        welg2.period_array("q", nper=4)[:, 0], [-1, -1, FILL_DNODATA, FILL_DNODATA]
    )


def test_drng_partly_cleared_period():
    """Clearing one stress field (None) in a period another is given in is
    rejected, as is giving a later period active cells without the cleared
    field: MF6 can't clear one field, and would use its old values."""
    from flopy4.mf6.gwf import Drng

    with pytest.raises(ValueError, match=r"period 1: elev cleared \(None\) but cond given"):
        Drng(
            elev={0: np.array([1.0, 2.0, 3.0]), 1: None},
            cond={0: np.array([10.0, 10.0, 10.0]), 1: np.array([5.0, FILL_DNODATA, 5.0])},
        )
    with pytest.raises(ValueError, match=r"period 2: cond cleared earlier"):
        Drng(
            elev={0: np.ones(3), 1: None, 2: np.ones(3)},
            cond={0: np.ones(3), 1: None},
        )
    # cleared together, then both given again, it's fine
    Drng(
        elev={0: np.ones(3), 1: None, 2: np.ones(3)},
        cond={0: np.ones(3), 1: None, 2: np.ones(3)},
    )


def test_welg_aux_period_without_stress():
    """AUX before the stress array is ever given is invalid -- fill-forward
    only fills a value into later periods, not earlier ones."""
    from flopy4.mf6.gwf import Welg

    with pytest.raises(ValueError, match=r"periods \[0\] with no stress arrays"):
        Welg(auxiliary=["conc"], q={1: np.ones(2)}, aux={0: {"conc": np.ones(2)}})


def test_welg_aux_period_with_fill_forward_stress():
    """AUX in a later period that doesn't repeat the stress array is valid
    -- it stays active via fill-forward until cleared or replaced. AUX ends
    up the only field in that period's block, making it the one that
    (re-)establishes NBOUND there; its pattern here matches `q`'s own
    active cell, which keeps that re-derivation correct. A mismatched AUX
    pattern there is rejected (`test_welg_aux_only_period_other_cells`)."""
    from flopy4.mf6.gwf import Welg

    welg = Welg(
        auxiliary=["conc"],
        q={0: np.array([-1.0, FILL_DNODATA])},
        aux={1: {"conc": np.array([2.0, FILL_DNODATA])}},
    )
    assert 1 in welg.aux
    q = welg.period_array("q", nper=2)
    np.testing.assert_array_equal(q[1], [-1.0, FILL_DNODATA])


def test_welg_aux_only_period_other_cells():
    """An AUX-only period whose cells differ from q's is rejected: AUX sets
    the block's cells, and MF6 would fill q forward to the wrong ones."""
    from flopy4.mf6.gwf import Welg

    with pytest.raises(ValueError, match=r"period 1: aux 'conc' sets other cells than q"):
        Welg(
            auxiliary=["conc"],
            q={0: np.array([-1.0, FILL_DNODATA])},
            aux={1: {"conc": np.ones(2)}},
        )


def test_welg_filled_forward_aux_other_cells():
    """q given again in other cells, with AUX filled forward from before,
    is rejected: MF6 would fill AUX forward to the wrong cells."""
    from flopy4.mf6.gwf import Welg

    with pytest.raises(ValueError, match=r"period 1: q sets other cells than aux 'conc'"):
        Welg(
            auxiliary=["conc"],
            q={0: np.array([-1.0, FILL_DNODATA]), 1: np.array([FILL_DNODATA, -2.0])},
            aux={0: {"conc": np.array([5.0, FILL_DNODATA])}},
        )
    # given again with q, it's fine
    Welg(
        auxiliary=["conc"],
        q={0: np.array([-1.0, FILL_DNODATA]), 1: np.array([FILL_DNODATA, -2.0])},
        aux={0: {"conc": np.array([5.0, FILL_DNODATA])}, 1: {"conc": np.ones(2)}},
    )


def test_rivg_sibling_other_cells():
    """A stress field given in other cells than a sibling filled forward
    from before is rejected, as is one missing a value in the block's cells."""
    from flopy4.mf6.gwf import Rivg

    one = np.array([1.0, FILL_DNODATA])
    with pytest.raises(ValueError, match=r"period 1: stage sets other cells than cond"):
        Rivg(stage={0: one, 1: np.ones(2)}, cond={0: one}, rbot={0: one, 1: np.ones(2)})
    with pytest.raises(ValueError, match=r"period 0: cond has no value in some of the cells"):
        Rivg(stage={0: np.ones(2)}, cond={0: one}, rbot={0: np.ones(2)})


def test_rivg_aux_period_multi_field_order_independent():
    """A grid package with several stress fields (RIVG's stage/cond/rbot)
    must give the same answer regardless of which field is given a fresh
    value at a restated period and which stays silent (not cleared) --
    not depend on field declaration order. No field is ever explicitly
    cleared here (see `test_rivg_aux_period_sibling_explicit_clear` for
    that, different, case)."""
    from flopy4.mf6.gwf import Rivg

    # cond fills forward from period 0 in both cases; only which of
    # stage/rbot is given fresh vs. left silent at period 1 is swapped
    stage_restates = Rivg(
        auxiliary=["conc"],
        stage={0: np.ones(2), 1: np.full(2, 2.0)},
        cond={0: np.ones(2)},
        rbot={0: np.ones(2)},
        aux={1: {"conc": np.ones(2)}},
    )
    rbot_restates = Rivg(
        auxiliary=["conc"],
        stage={0: np.ones(2)},
        cond={0: np.ones(2)},
        rbot={0: np.ones(2), 1: np.full(2, 2.0)},
        aux={1: {"conc": np.ones(2)}},
    )
    assert 1 in stage_restates.aux
    assert 1 in rbot_restates.aux


def test_rivg_aux_period_without_any_active_stress():
    """AUX is still rejected when every stress field is inactive at that
    period -- the multi-field union doesn't become unconditionally
    permissive."""
    from flopy4.mf6.gwf import Rivg

    with pytest.raises(ValueError, match=r"periods \[1\] with no stress arrays"):
        Rivg(
            auxiliary=["conc"],
            stage={0: np.ones(2), 1: None},
            cond={0: np.ones(2), 1: None},
            rbot={0: np.ones(2), 1: None},
            aux={1: {"conc": np.ones(2)}},
        )


def test_rivg_aux_period_sibling_explicit_clear():
    """AUX is rejected at a period where a sibling field (stage/rbot) is
    explicitly cleared, even though another field (cond) has a real,
    persisting value: an explicit clear of whichever field is read first
    zeroes NBOUND for the whole package, not just that field, and which
    field is read first isn't tracked here, so any explicit clear in the
    block is conservatively disqualifying (see
    `_grid_period_has_explicit_clear`). Not the same as
    `test_rivg_aux_period_multi_field_order_independent`, where nothing
    is ever explicitly cleared."""
    from flopy4.mf6.gwf import Rivg

    with pytest.raises(ValueError, match=r"periods \[1\] with no stress arrays"):
        Rivg(
            auxiliary=["conc"],
            stage={0: np.ones(2), 1: None, 2: np.ones(2)},
            cond={0: np.ones(2)},
            rbot={0: np.ones(2), 1: None, 2: np.ones(2)},
            aux={1: {"conc": np.ones(2)}},
        )


def test_rcha_aux_name_collision():
    """An AUXILIARY name matching a field's (RECHARGE) loads into aux, as in MF6."""
    from flopy4.mf6.converter.ingress.structure import structure_component
    from flopy4.mf6.gwf import Rcha

    text = """BEGIN OPTIONS
  AUXILIARY recharge
  READASARRAYS
END OPTIONS
BEGIN PERIOD 1
  RECHARGE
    CONSTANT 5.0
END PERIOD
"""
    rcha = structure_component(
        loads(text), Rcha, context=LoadContext(dims={"nlay": 1, "ncpl": 2, "nodes": 2})
    )
    assert rcha.recharge is None
    np.testing.assert_array_equal(rcha.aux[0]["recharge"], [5.0, 5.0])


def test_wel_empty_period_round_trip():
    """An empty list period block turns off every boundary: it loads as an
    empty period and is written back."""
    from flopy4.mf6.converter.egress.unstructure import unstructure_component
    from flopy4.mf6.converter.ingress.structure import structure_component
    from flopy4.mf6.gwf import Wel

    text = """BEGIN DIMENSIONS
  MAXBOUND 1
END DIMENSIONS
BEGIN PERIOD 1
  1 1 1 -1.0
END PERIOD
BEGIN PERIOD 3
END PERIOD
"""
    dims = {"nlay": 1, "nrow": 1, "ncol": 2, "ncpl": 2, "nodes": 2}
    wel = structure_component(loads(text), Wel, context=LoadContext(dims=dims))
    assert list(wel.stress_period_data) == [0, 2]
    assert wel.stress_period_data[2] == []

    out = dumps(unstructure_component(wel))
    cleared = out.upper().split("BEGIN PERIOD 3")[1].split("END PERIOD")[0]
    assert cleared.strip() == ""
    assert structure_component(
        loads(out), Wel, context=LoadContext(dims=dims)
    ).stress_period_data == (wel.stress_period_data)


def test_dumps_wel():
    from flopy4.mf6.gwf import Wel

    wel = Wel(
        print_input=True,
        save_flows=True,
        stress_period_data={
            0: [
                ((0, 2, 3), -100.0),
                ((1, 5, 7), -50.0),
                ((2, 8, 1), 25.0),
            ]
        },
    )

    dumped = dumps(COMPONENT_CONVERTER.unstructure(wel))
    print("WEL dump:")
    print(dumped)

    assert "BEGIN PERIOD 1" in dumped
    assert "END PERIOD 1" in dumped

    period_section = dumped.split("BEGIN PERIOD 1")[1].split("END PERIOD 1")[0].strip()
    lines = [line.strip() for line in period_section.split("\n") if line.strip()]

    assert len(lines) == 3
    assert "1 3 4 -100.0" in dumped
    assert "2 6 8 -50.0" in dumped
    assert "3 9 2 25.0" in dumped
    assert "3e+30" not in dumped
    assert "3.0e+30" not in dumped

    loaded = loads(dumped)
    print("WEL load:")
    pprint(loaded)


def test_dumps_drn():
    from flopy4.mf6.gwf import Drn

    drn = Drn(
        print_flows=True,
        stress_period_data={
            0: [((0, 0, 4), 10.0, 1.0), ((1, 4, 0), 8.0, 2.0)],
            1: [((0, 1, 1), 12.0, 1.5), ((0, 2, 3), 9.0, 0.8), ((1, 3, 2), 7.0, 2.2)],
        },
    )

    dumped = dumps(COMPONENT_CONVERTER.unstructure(drn))
    print("DRN dump:")
    print(dumped)

    assert "BEGIN PERIOD 1" in dumped
    assert "END PERIOD 1" in dumped
    assert "BEGIN PERIOD 2" in dumped
    assert "END PERIOD 2" in dumped

    period1_section = dumped.split("BEGIN PERIOD 1")[1].split("END PERIOD 1")[0].strip()
    period2_section = dumped.split("BEGIN PERIOD 2")[1].split("END PERIOD 2")[0].strip()

    period1_lines = [line.strip() for line in period1_section.split("\n") if line.strip()]
    period2_lines = [line.strip() for line in period2_section.split("\n") if line.strip()]

    assert len(period1_lines) == 2
    assert len(period2_lines) == 3

    assert "1 1 5 10.0 1.0" in dumped
    assert "2 5 1 8.0 2.0" in dumped
    assert "1 2 2 12.0 1.5" in dumped
    assert "1 3 4 9.0 0.8" in dumped
    assert "2 4 3 7.0 2.2" in dumped
    assert "3e+30" not in dumped
    assert "3.0e+30" not in dumped

    loaded = loads(dumped)
    print("DRN load:")
    pprint(loaded)


def test_dumps_npf():
    from flopy4.mf6.gwf import Dis, Gwf, Npf

    dis = Dis(nlay=2, nrow=5, ncol=5)
    gwf = Gwf(dis=dis)
    npf = Npf(parent=gwf, cvoptions=Npf.Cvoptions(dewatered=True), k=1.0)

    dumped = dumps(COMPONENT_CONVERTER.unstructure(npf))
    print("NPF dump:")
    print(dumped)

    assert "VARIABLECV" in dumped
    assert "DEWATERED" in dumped
    assert "ICELLTYPE\n CONSTANT 0" in dumped
    assert "K\n CONSTANT 1.0" in dumped


def test_dumps_chd_2():
    from flopy4.mf6.gwf import Chd

    rows_left = [((0, row, 0), 100.0) for row in range(5, 15)]
    rows_right = [((0, row, 29), 95.0) for row in range(8, 12)]
    rows_bottom = [((0, 19, col), 98.0) for col in range(10, 20)]
    all_rows = rows_left + rows_right + rows_bottom

    chd = Chd(print_input=True, save_flows=True, stress_period_data={0: all_rows})

    dumped = dumps(COMPONENT_CONVERTER.unstructure(chd))
    print("CHD dump:")
    print(dumped)

    period_section = dumped.split("BEGIN PERIOD 1")[1].split("END PERIOD 1")[0].strip()
    lines = [line.strip() for line in period_section.split("\n") if line.strip()]

    assert len(lines) == 24
    assert "100.0" in dumped
    assert "95.0" in dumped
    assert "98.0" in dumped
    assert "3e+30" not in dumped
    assert "3.0e+30" not in dumped

    loaded = loads(dumped)
    print("CHD load:")
    pprint(loaded)


def test_dumps_wel_with_aux():
    from flopy4.mf6.gwf import Wel

    wel = Wel(
        auxiliary=["well_id"],
        print_input=True,
        stress_period_data={
            0: [
                ((0, 1, 2), -75.0, 1.0),
                ((1, 3, 4), -25.0, 2.0),
            ]
        },
    )

    dumped = dumps(COMPONENT_CONVERTER.unstructure(wel))
    print("WEL+aux dump:")
    print(dumped)

    period_section = dumped.split("BEGIN PERIOD 1")[1].split("END PERIOD 1")[0].strip()
    lines = [line.strip() for line in period_section.split("\n") if line.strip()]

    assert len(lines) == 2
    assert "1 2 3 -75.0 1.0" in dumped
    assert "2 4 5 -25.0 2.0" in dumped
    assert "3e+30" not in dumped
    assert "3.0e+30" not in dumped

    loaded = loads(dumped)
    print("WEL+aux load:")
    pprint(loaded)


def test_dumps_wel_double_aux():
    """Two auxiliary variables in WEL period block round-trip correctly."""
    from flopy4.mf6.gwf import Wel

    wel = Wel(
        auxiliary=["well_id", "temp"],
        stress_period_data={
            0: [
                ((0, 1, 2), -75.0, 1.0, 25.0),
            ]
        },
    )

    dumped = dumps(COMPONENT_CONVERTER.unstructure(wel))
    period_section = dumped.split("BEGIN PERIOD 1")[1].split("END PERIOD 1")[0].strip()
    lines = [line.strip() for line in period_section.split("\n") if line.strip()]
    assert len(lines) == 1
    # cellid q aux1 aux2
    assert "1 2 3 -75.0 1.0 25.0" in dumped


def test_dumps_gwf():
    from flopy4.mf6.gwf import Dis, Gwf, Ic, Npf, Oc

    dis = Dis(nlay=1, nrow=10, ncol=10, delr=100.0, delc=100.0)
    gwf = Gwf(name="test_model", dis=dis)
    ic = Ic(parent=gwf, strt=1.0)
    npf = Npf(parent=gwf, k=1.0)
    oc = Oc(parent=gwf, head_file="test.hds", budget_file="test.bud", dims={"nper": 1})
    gwf = Gwf(
        name="test_model",
        dis=dis,
        ic=ic,
        npf=npf,
        oc=oc,
    )

    dumped = dumps(COMPONENT_CONVERTER.unstructure(gwf))
    print("GWF dump:")
    print(dumped)

    # Check that child component bindings are included
    assert "DIS6" in dumped
    assert "IC6" in dumped
    assert "NPF6" in dumped
    assert "OC6" in dumped
    assert "test_model.dis" in dumped
    assert "test_model.ic" in dumped
    assert "test_model.npf" in dumped
    assert "test_model.oc" in dumped

    loaded = loads(dumped)
    print("GWF load:")
    pprint(loaded)


def test_dumps_simulation():
    from flopy4.mf6.gwf import Dis, Gwf, Ic, Npf, Oc
    from flopy4.mf6.simulation import Simulation
    from flopy4.mf6.tdis import Tdis
    from flopy4.mf6.utils.time import Time

    # Create model components
    dis = Dis(nlay=1, nrow=5, ncol=5, delr=100.0, delc=100.0)
    gwf = Gwf(name="model1", dis=dis)
    ic = Ic(parent=gwf, strt=1.0)
    npf = Npf(parent=gwf, k=1.0)
    oc = Oc(parent=gwf, head_file="model1.hds", budget_file="model1.bud", dims={"nper": 1})

    # Create model
    gwf = Gwf(
        name="model1",
        dis=dis,
        ic=ic,
        npf=npf,
        oc=oc,
    )

    # Create time discretization
    time = Time(perlen=[1.0], nstp=[1])
    tdis = Tdis.from_time(time)

    # Create simulation
    sim = Simulation(
        name="test_sim",
        models=[gwf],
        exchanges=[],
        solutiongroup=[],
        tdis=tdis,
    )

    dumped = dumps(COMPONENT_CONVERTER.unstructure(sim))
    print("Simulation dump:")
    print(dumped)

    # Check that model bindings are included
    assert "GWF6" in dumped
    assert "model1" in dumped
    assert "TDIS6" in dumped

    loaded = loads(dumped)
    print("Simulation load:")
    pprint(loaded)


def test_clean_last_chunk():
    cleaned = writer._clean_last_chunk(iter(["chunk1", "chunk2", "\n\n"]))
    assert list(cleaned) == ["chunk1", "chunk2", "\n"]


def test_dumps_tas_inner_classes():
    """utl-tas: multi=True package with 3 inner record classes unstructures correctly.

    Each has a _keyword token before its value(s) in the ATTRIBUTES block.
    TimeSeriesName/Sfac's data children are inline arrays nested in a
    record, not scalars -- MF6 allows multiple names/scale factors on one
    line.
    """
    from flopy4.mf6.utl.tas import Tas

    tas = Tas(
        time_series_name=Tas.TimeSeriesName(time_series_name=("my_ts",)),
        interpolation_method=Tas.InterpolationMethod(interpolation_method="linear"),
        sfac=Tas.Sfac(sfacval=(1.5,)),
    )

    unstructured = COMPONENT_CONVERTER.unstructure(tas)
    assert "attributes" in unstructured
    assert unstructured["attributes"]["time_series_name"] == ("NAME", "my_ts")
    assert unstructured["attributes"]["interpolation_method"] == ("METHOD", "linear")
    assert unstructured["attributes"]["sfac"] == ("SFAC", 1.5)

    dumped = dumps(unstructured)
    assert "BEGIN ATTRIBUTES" in dumped
    assert "NAME my_ts" in dumped
    assert "METHOD linear" in dumped
    assert "SFAC 1.5" in dumped


def test_dumps_tas_inner_classes_multi_value():
    """TimeSeriesName/Sfac accept more than one value on the line, per MF6 syntax."""
    from flopy4.mf6.utl.tas import Tas

    tas = Tas(
        time_series_name=Tas.TimeSeriesName(time_series_name=("ts-2", "ts-3")),
        sfac=Tas.Sfac(sfacval=(1.5, 2.0)),
    )

    unstructured = COMPONENT_CONVERTER.unstructure(tas)
    assert unstructured["attributes"]["time_series_name"] == ("NAME", "ts-2", "ts-3")
    assert unstructured["attributes"]["sfac"] == ("SFAC", 1.5, 2.0)

    dumped = dumps(unstructured)
    assert "NAME ts-2 ts-3" in dumped
    assert "SFAC 1.5 2.0" in dumped


def test_load_tas_inner_classes_name_collision():
    """A record keyword ("NAME"/"SFAC") must never be shadowed by an
    unrelated field (Package.name) or the record's own outer field name."""
    from flopy4.mf6.converter.ingress.structure import structure_component
    from flopy4.mf6.utl.tas import Tas

    tas = Tas(
        time_series_name=Tas.TimeSeriesName(time_series_name=("ts-2", "ts-3")),
        sfac=Tas.Sfac(sfacval=(1.5, 2.0)),
    )
    dumped = dumps(COMPONENT_CONVERTER.unstructure(tas))
    structured = structure_component(loads(dumped), Tas)
    assert structured.name is None  # not clobbered by the "NAME ts1 ts2" row
    assert structured.time_series_name.time_series_name == ("ts-2", "ts-3")
    assert structured.sfac.sfacval == (1.5, 2.0)


def test_tas_array_roundtrip():
    """tas_array: a griddata-style array whose own block ("time") repeats
    per header value (BEGIN TIME <t> ... END TIME), dict[float, ndarray]."""
    import numpy as np

    from flopy4.mf6.converter.ingress.structure import structure_component
    from flopy4.mf6.utl.tas import Tas

    tas = Tas(tas_array={0.0: np.array([0.02, 0.03, 0.04]), 4.0: np.array([0.05, 0.06, 0.07])})

    unstructured = COMPONENT_CONVERTER.unstructure(tas)
    dumped = dumps(unstructured)
    assert "BEGIN TIME 0.0" in dumped
    assert "END TIME 0.0" in dumped
    assert "BEGIN TIME 4.0" in dumped

    structured = structure_component(
        loads(dumped), Tas, context=LoadContext(dims={"nodes": 3, "nlay": 1})
    )
    assert structured.tas_array[0.0].tolist() == [0.02, 0.03, 0.04]
    assert structured.tas_array[4.0].tolist() == [0.05, 0.06, 0.07]


def test_tas_array_constant_roundtrip():
    """tas_array's U2DREL control record also accepts CONSTANT (broadcast)."""
    import numpy as np

    from flopy4.mf6.converter.ingress.structure import structure_component
    from flopy4.mf6.utl.tas import Tas

    tas = Tas(tas_array={0.0: np.array([0.02, 0.02, 0.02])})
    dumped = dumps(COMPONENT_CONVERTER.unstructure(tas))
    assert "CONSTANT" in dumped

    structured = structure_component(
        loads(dumped), Tas, context=LoadContext(dims={"nodes": 3, "nlay": 1})
    )
    assert structured.tas_array[0.0].tolist() == [0.02, 0.02, 0.02]


def test_tas_array_ncpl_not_nodes():
    """tas_array is only ever consumed by single-layer array packages
    (gwf-rcha, gwf-evta, utl-spca) with no `layered` form of their own --
    its flat length is ncpl (one layer), not the full-grid nodes count.
    Regression test: with nlay=2 (nodes=6, ncpl=3) and 6 values physically
    present in the TIME block (e.g. a neighboring, unrelated INTERNAL array's
    numbers), a nodes-sized read would wrongly consume all 6."""
    from flopy4.mf6.converter.ingress.structure import structure_component
    from flopy4.mf6.utl.tas import Tas

    loaded = {"TIME 0.0": [["INTERNAL"], [0.1, 0.2, 0.3, 0.4, 0.5, 0.6]]}
    structured = structure_component(loaded, Tas, context=LoadContext(dims={"nodes": 6, "nlay": 2}))
    assert structured.tas_array[0.0].tolist() == [0.1, 0.2, 0.3]


def test_dumps_zero_field_exg():
    """Zero-field exchange classes (gwfprt, gwfgwe, gwfgwt) instantiate and unstructure
    to empty dicts, producing no output — the pass-only class body must not interfere
    with the converter.
    """
    from flopy4.mf6.exg.gwfgwe import Gwfgwe
    from flopy4.mf6.exg.gwfgwt import Gwfgwt
    from flopy4.mf6.exg.gwfprt import Gwfprt

    for cls in (Gwfprt, Gwfgwe, Gwfgwt):
        obj = cls()
        unstructured = COMPONENT_CONVERTER.unstructure(obj)
        assert unstructured == {}, f"{cls.__name__} should unstructure to empty dict"
        dumped = dumps(unstructured)
        assert dumped == "", f"{cls.__name__} should produce no output"


def test_dumps_gwt_oc_per_period():
    """gwt-oc stress_period_data writes SAVE CONCENTRATION and SAVE BUDGET per period."""
    from flopy4.mf6.gwt.oc import Oc

    oc = Oc(
        dims={"nper": 2},
        budget_file="gwt.bud",
        concentration_file="gwt.conc",
        stress_period_data={
            0: [("SAVE", "CONCENTRATION", "LAST"), ("SAVE", "BUDGET", "LAST")],
            1: [("SAVE", "CONCENTRATION", "ALL")],
        },
    )

    dumped = dumps(COMPONENT_CONVERTER.unstructure(oc))
    assert "SAVE CONCENTRATION LAST" in dumped
    assert "SAVE CONCENTRATION ALL" in dumped
    assert "SAVE BUDGET LAST" in dumped


def test_dumps_gwt_oc_wildcard():
    """gwt-oc wildcard '*' maps to period 0, producing one period block (MF6 fill-forward)."""
    from flopy4.mf6.gwt.oc import Oc

    oc = Oc(
        budget_file="gwt.bud",
        concentration_file="gwt.conc",
        stress_period_data={"*": [("SAVE", "CONCENTRATION", "LAST"), ("SAVE", "BUDGET", "ALL")]},
    )

    dumped = dumps(COMPONENT_CONVERTER.unstructure(oc))
    assert "SAVE CONCENTRATION LAST" in dumped
    assert "SAVE BUDGET ALL" in dumped


def test_dumps_prt_prp_release_setting():
    """prt-prp period release settings write correct MF6 keywords via stress_period_data.

    PRP's `releasesetting` union has no per-row index (unlike LAK/
    LKE/SFR) -- the v1 DFN declares it a bare `recarray releasesetting` with
    no feature-id column, and dev3 confirms no arm carries a pk/fk field, so
    rows are typed per-arm classes: `Frequency` carries an Integer payload;
    `First` is a bare keyword with no payload at all.
    """
    from flopy4.mf6.prt.prp import Prp

    prp = Prp(
        dims={"nper": 2},
        stress_period_data={
            0: [("FREQUENCY", 2)],
            1: [("FIRST",)],
        },
    )

    dumped = dumps(COMPONENT_CONVERTER.unstructure(prp))
    assert "FREQUENCY" in dumped
    assert "FIRST" in dumped


def test_prt_prp_period_roundtrip():
    """PRT-PRP release settings, words (ALL, FIRST, LAST) and arms alike,
    survive a dump→load→structure_component cycle."""
    from flopy4.mf6.converter.egress.unstructure import unstructure_component
    from flopy4.mf6.converter.ingress.structure import structure_component
    from flopy4.mf6.prt.prp import Prp

    prp = Prp(
        dims={"nper": 3},
        stress_period_data={
            0: [("FREQUENCY", 2), "all"],
            1: [("FIRST",)],
            2: [{"keyword": "last"}, Prp.Steps(steps=(1, 3))],
        },
    )
    assert prp.stress_period_data == {
        0: [Prp.Frequency(frequency=2), "ALL"],
        1: ["FIRST"],
        2: ["LAST", Prp.Steps(steps=(1, 3))],
    }
    text = dumps(unstructure_component(prp))
    assert "BEGIN PERIOD 2\n FIRST\nEND PERIOD 2" in text
    prp2 = structure_component(loads(text), Prp)
    assert prp2.stress_period_data == prp.stress_period_data


def test_union_list_rejects_rows_no_arm_takes():
    """A list of unions' row that's none of its words or arms raises,
    rather than being dropped."""
    from flopy4.mf6.prt.prp import Prp

    with pytest.raises(ValueError, match="no arm"):
        Prp(dims={"nper": 1}, stress_period_data={0: ["bogus"]})
    with pytest.raises(ValueError, match="no arm"):
        Prp(dims={"nper": 1}, stress_period_data={0: [("BOGUS", 1)]})


def test_oc_ocsetting_typed_dispatch():
    """OC's ocsetting union (Save/Print's ALL/FIRST/LAST words and
    Frequency/Steps arms) reads as a word or a typed instance, not a raw
    tuple, and survives a dump->load->structure_component cycle -- same
    coverage as test_prt_prp_period_roundtrip for the top-level case."""
    from flopy4.mf6.converter.egress.unstructure import unstructure_component
    from flopy4.mf6.converter.ingress.structure import structure_component
    from flopy4.mf6.gwf import Oc

    oc = Oc(
        dims={"nper": 1},
        stress_period_data={
            0: [
                ("SAVE", "BUDGET", "STEPS", 1, 3, 5),
                ("PRINT", "HEAD", "ALL"),
            ]
        },
    )
    text = dumps(unstructure_component(oc))
    raw = loads(text)
    oc2 = structure_component(raw, Oc)

    spd = oc2.stress_period_data
    assert spd is not None and 0 in spd
    rows = spd[0]
    assert len(rows) == 2

    save_row = next(r for r in rows if isinstance(r, Oc.Save))
    assert isinstance(save_row.ocsetting, Oc.Steps)
    assert save_row.ocsetting.steps == (1.0, 3.0, 5.0)

    print_row = next(r for r in rows if isinstance(r, Oc.Print))
    assert print_row.ocsetting == "ALL"


def test_oc_ocsetting_from_values_positional():
    """A user-supplied positional tuple (Item.from_values) dispatches
    ocsetting the same way from_tokens does."""
    from flopy4.mf6.gwf import Oc

    oc = Oc(stress_period_data={0: [("SAVE", "HEAD", "all"), ("PRINT", "BUDGET", "FREQUENCY", 2)]})
    save, print_ = oc.stress_period_data[0]
    assert isinstance(save, Oc.Save)
    assert save.ocsetting == "ALL"
    assert isinstance(print_.ocsetting, Oc.Frequency)
    assert print_.ocsetting.frequency == 2


def test_row_flat_or_tupled():
    """A cellid or inline array may be given as a tuple, or flat, its
    values in place; without a grid, a flat cellid is as wide as the row
    makes room for."""
    from flopy4.mf6.gwf import Chd, Wel

    chd = Chd(stress_period_data={0: [(0, 0, 0, 1.0), ((0, 0, 1), 2.0)]})
    assert [r.cellid for r in chd.stress_period_data[0]] == [(0, 0, 0), (0, 0, 1)]
    wel = Wel(auxiliary=["a", "b"], stress_period_data={0: [(0, 0, 0, -5.0, 0.1, 0.2)]})
    assert wel.stress_period_data[0][0].aux == (0.1, 0.2)


def test_row_ambiguous_widths_raise():
    """Without the grid or package, a flat row whose widths more than one
    way fits raises, asking for tuples."""
    from flopy4.mf6.gwf import Gnc

    with pytest.raises(ValueError, match="give each cellid and inline array as a tuple"):
        Gnc.Gncdata.from_values([0, 0, 1, 0, 0, 2, 0, 1, 1, 0.25])
    row = Gnc.Gncdata.from_values([(0, 0, 1), (0, 0, 2), ((0, 1, 1),), (0.25,)])
    assert row.cellidsj == ((0, 1, 1),)


def test_row_boundname_sets_option():
    """A Python row with one value more than its fields take has a
    boundname, whatever its type, and the package then sets BOUNDNAMES."""
    from flopy4.mf6.gwf import Wel

    wel = Wel(stress_period_data={0: [((0, 0, 0), -5.0, 5)]})
    assert wel.stress_period_data[0][0].boundname == "5"
    assert wel.boundnames
    assert not Wel(stress_period_data={0: [((0, 0, 0), -5.0)]}).boundnames


@pytest.mark.parametrize("boundnames", [True, False])
def test_row_boundname_by_option(boundnames):
    """A file row's last token is its boundname if, and only if, the
    BOUNDNAMES option is set, whatever it looks like (a number); as in
    MF6, an extra token is otherwise ignored."""
    from flopy4.mf6.gwf import Wel
    from flopy4.mf6.item import RowContext

    context = RowContext(ncelldim=3, enabled=frozenset({"boundnames"} if boundnames else ()))
    row = Wel.StressPeriodData.from_tokens([1, 1, 1, -5.0, 5], context)
    assert row.boundname == ("5" if boundnames else None)


@pytest.mark.parametrize(
    "boundnames, surf_rate, tokens, petm0, boundname",
    [
        # a row may leave out its boundname, but not petm0
        (True, True, [0.5], 0.5, None),
        (True, True, [0.5, "w"], 0.5, "w"),
        (True, False, [0.5], None, "0.5"),
        (False, True, [0.5, "w"], 0.5, None),  # MF6 ignores the extra token
        (False, False, ["w"], None, None),
    ],
)
def test_row_conditional_field_or_boundname(boundnames, surf_rate, tokens, petm0, boundname):
    """EVT's petm0 is there iff SURF_RATE_SPECIFIED is set, and the
    boundname if BOUNDNAMES is."""
    from flopy4.mf6.gwf import Evt
    from flopy4.mf6.item import RowContext

    context = RowContext(
        ncelldim=3,
        sizes={"nseg-1": 0, "auxiliary": 0},
        enabled=frozenset(
            {
                *(("boundnames",) if boundnames else ()),
                *(("surf_rate_specified",) if surf_rate else ()),
            }
        ),
    )
    row = Evt.StressPeriodData.from_tokens([1, 1, 1, 10.0, 0.001, 2.0, *tokens], context)
    assert (row.petm0, row.boundname) == (petm0, boundname)


def test_row_conditional_field_sets_option():
    """A Python row with EVT's petm0 sets SURF_RATE_SPECIFIED, which MF6
    needs to read it; then a row's last value is its boundname."""
    from flopy4.mf6.gwf import Evt

    evt = Evt(stress_period_data={0: [((0, 0, 0), 10.0, 0.001, 2.0, 0.5)]})
    assert evt.stress_period_data[0][0].petm0 == 0.5
    assert evt.surf_rate_specified
    assert not Evt(stress_period_data={0: [((0, 0, 0), 10.0, 0.001, 2.0)]}).surf_rate_specified

    evt = Evt(
        boundnames=True,
        surf_rate_specified=True,
        stress_period_data={0: [((0, 0, 0), 10.0, 0.001, 2.0, 0.5, 7)]},
    )
    row = evt.stress_period_data[0][0]
    assert (row.petm0, row.boundname) == (0.5, "7")


def test_evt_load_petm0_without_boundname():
    """With both options set, a file row leaving out its boundname keeps
    its petm0."""
    from flopy4.mf6.converter.ingress.structure import structure_component
    from flopy4.mf6.gwf import Evt

    text = """BEGIN OPTIONS
  BOUNDNAMES
  SURF_RATE_SPECIFIED
END OPTIONS

BEGIN DIMENSIONS
  MAXBOUND 2
  NSEG 1
END DIMENSIONS

BEGIN PERIOD 1
  1 1 1 10.0 0.001 2.0 0.5
  1 1 2 10.0 0.001 2.0 0.25 well
END PERIOD 1
"""
    evt = structure_component(loads(text), Evt)
    rows = evt.stress_period_data[0]
    assert [(r.petm0, r.boundname) for r in rows] == [(0.5, None), (0.25, "well")]


def test_rows_as_each_row_reads():
    """A block's rows read together as each reads alone: those of a length
    by the first's layout, and any that layout can't take (a cellid of
    NONE, here as wide as a DISU node) by its own."""
    from flopy4.mf6.gwf import Sfr
    from flopy4.mf6.item import RowContext

    context = RowContext(ncelldim=1, sizes={"auxiliary": 0}, enabled=frozenset({"boundnames"}))
    values = [10.0, 1.0, 0.001, 100.0, 1.0, "rhk", 0.03, 1, 1.0, 0]
    rows = [
        [1, 5, *values],
        [2, "NONE", *values],
        [3, 0, *values],
        [4, 6, *values, "reach4"],
        [5, "none", *values, "reach5"],
    ]
    items = Sfr.Packagedata.from_rows(rows, context)
    assert items == [Sfr.Packagedata.from_tokens(row, context) for row in rows]
    assert [item.cellid for item in items] == [(4,), None, None, (5,), None]
    assert [item.boundname for item in items] == [None, None, None, "reach4", "reach5"]


def test_union_rows_as_each_row_reads():
    """Rows ending in a union of arms read together as each reads alone,
    rows of a length by one layout, each by the arm its keyword names."""
    from flopy4.mf6.gwf import Sfr
    from flopy4.mf6.item import RowContext

    context = RowContext(ncelldim=1)
    rows = [
        [1, "inflow", 0.5],
        [1, "rainfall", 0.25],
        [2, "status", "active"],
        [2, "INFLOW", "flow_ts"],
        [3, "diversion", 1, 2.0],
        [3, "auxiliary", "conc", 1.5],
        [4, "upstream_fraction", 0.5],
    ]
    items = Sfr.StressPeriodData.from_rows(rows, context)
    assert items == [Sfr.StressPeriodData.from_tokens(row, context) for row in rows]
    assert [type(item.sfrsetting).__name__ for item in items] == [
        "Inflow",
        "Rainfall",
        "Status",
        "Inflow",
        "Diversion",
        "Auxiliary",
        "UpstreamFraction",
    ]


def test_counted_rows_as_each_row_reads():
    """Rows with an array another column counts (DISV's icvert, by ncvert)
    read together as each reads alone."""
    from flopy4.mf6.gwf import Disv
    from flopy4.mf6.item import RowContext

    rows = [
        [1, 0.5, 0.5, 4, 1, 2, 3, 1],
        [2, 1.5, 0.5, 4, 2, 4, 5, 2],
        [3, 0.5, 1.5, 3, 3, 5, 6],
        [4, 1.5, 1.5],
    ]
    items = Disv.Cell2d.from_rows(rows, RowContext())
    assert items == [Disv.Cell2d.from_tokens(row) for row in rows]
    assert [item.icvert for item in items] == [(0, 1, 2, 0), (1, 3, 4, 1), (2, 4, 5), ()]


@pytest.mark.parametrize(
    "text",
    [
        "1 5 10.0 1.0 0.001 100.0 1.0 2 0.03 1 1.0 0 7.5\n"
        "2 6 10.0 1.0 0.001 100.0 1.0 2 0.03 1 1.0 0 -1\n",
        # comment-only and blank lines, commas, `D` exponents
        "# reaches\n1,5,1D1 1.0 0.001 100.0 1.0 2 0.03 1 1.0 0 7.5\n\n"
        "  ! more\n2 6 10.0 1.0 1d-3 100.0 1.0 2 0.03 1 1.0 0 -1\n",
        # a cellid of NONE, as zero
        "1 0 10.0 1.0 0.001 100.0 1.0 2 0.03 1 1.0 0 7.5\n"
        "2 6 10.0 1.0 0.001 100.0 1.0 2 0.03 1 1.0 0 -1\n",
    ],
)
def test_table_as_rows_read(text):
    """A block of only numbers reads by column as `from_rows` reads it."""
    from flopy4.mf6.codec.reader.transformer.rows import NumberRows
    from flopy4.mf6.gwf import Sfr
    from flopy4.mf6.item import RowContext
    from flopy4.mf6.item_table import read_rows

    context = RowContext(ncelldim=1, sizes={"auxiliary": 1})
    rows = NumberRows(text)
    table = read_rows(Sfr.Packagedata, rows.text, context)
    assert table is not None and len(table) == 2
    items = table.to_items()
    assert items == Sfr.Packagedata.from_rows(list(rows), context)
    assert [repr(item) for item in items] == [
        repr(item) for item in Sfr.Packagedata.from_rows(list(rows), context)
    ]


@pytest.mark.parametrize(
    "item_cls, text",
    [
        # rows of more than one length
        ("Riv", "1 5 1.0 2.0 0.5\n1 6 1.0 2.0 0.5 3.0\n2 7 1.0 2.0 0.5 3.0 4.0\n"),
        # a column of cellids (a row each)
        ("Gnc", "1 2 3 0.5\n"),
    ],
)
def test_table_declines(item_cls, text):
    """Rows the columns can't hold are left to `from_rows`."""
    from flopy4.mf6.gwf import Gnc, Riv
    from flopy4.mf6.item import RowContext
    from flopy4.mf6.item_table import read_rows

    cls = {"Riv": Riv.StressPeriodData, "Gnc": Gnc.Gncdata}[item_cls]
    context = RowContext(ncelldim=1, sizes={"auxiliary": 0, "numalphaj": 1})
    assert read_rows(cls, text, context) is None


def test_ragged_as_rows_read():
    """A block of only numbers whose rows have different widths reads by
    column, a width at a time, as `from_rows` reads it, in row order."""
    from flopy4.mf6.codec.reader.transformer.rows import NumberRows
    from flopy4.mf6.gwf import Disv
    from flopy4.mf6.item import RowContext
    from flopy4.mf6.item_table import read_rows

    text = "1 0.5 0.5 5 1 2 3 4 1\n# a comment\n2 1.5 0.5 4 2 5 6 3\n\n3 2.5 0.5 5 5 7 8 6 5\n"
    context = RowContext(ncelldim=1)
    rows = NumberRows(text)
    items = read_rows(Disv.Cell2d, rows.text, context)
    expected = Disv.Cell2d.from_rows(list(rows), context)
    assert items == expected
    assert [repr(item) for item in items] == [repr(item) for item in expected]
    assert [item.icell2d for item in items] == [0, 1, 2]


def test_counted_rows_of_one_width_read():
    """Rows that aren't tabular (an array counted by another column), all
    of one width, read by column as `from_rows` reads them, as Items."""
    from flopy4.mf6.codec.reader.transformer.rows import NumberRows
    from flopy4.mf6.gwf import Disv
    from flopy4.mf6.item import RowContext
    from flopy4.mf6.item_table import read_rows

    text = "1 0.5 0.5 4 1 2 3 4\n2 1.5 0.5 4 2 5 6 3\n"
    context = RowContext(ncelldim=1)
    rows = NumberRows(text)
    items = read_rows(Disv.Cell2d, rows.text, context)
    assert isinstance(items, list)
    assert items == Disv.Cell2d.from_rows(list(rows), context)


@pytest.mark.parametrize(
    "text",
    [
        # a row whose count isn't its width's first row's (`_plan` reads
        # it by `from_tokens`)
        "1 0.5 0.5 5 1 2 3 4 1\n2 1.5 0.5 6 2 5 6 3 2\n",
        "1 0.5 0.5 5 1 2 3 4 1\n2 1.5 x 4 2 5 6 3\n",  # not all numbers
    ],
)
def test_ragged_declines(text):
    """Rows a width's columns can't hold are left to `from_rows`."""
    from flopy4.mf6.gwf import Disv
    from flopy4.mf6.item import RowContext
    from flopy4.mf6.item_table import read_rows

    assert read_rows(Disv.Cell2d, text, RowContext(ncelldim=1)) is None


def test_table_rows():
    """A table's rows are its Items: equal to them, written back to when
    set, and edited as a list's."""
    import copy

    from flopy4.mf6._types import TimeSeriesRef
    from flopy4.mf6.gwf import Riv
    from flopy4.mf6.item import RowContext
    from flopy4.mf6.item_table import read_rows

    cls = Riv.StressPeriodData
    text = "1 5 1.0 2.0 0.5\n2 7 3.0 4.0 0.25\n"
    context = RowContext(ncelldim=2, sizes={"auxiliary": 0})
    table = read_rows(cls, text, context)
    items = cls.from_rows([line.split() for line in text.splitlines()], context)
    assert table == items and items == table
    assert isinstance(table[0], cls) and table[0] == items[0] and items[0] == table[0]
    assert repr(table) == repr(items)
    assert table.tokens() == [item.to_tokens() for item in items]

    table[0].stage = 9.0
    assert table.columns["stage"].tolist() == [9.0, 3.0]
    table[1].cond = TimeSeriesRef("s")  # not a number: a column of objects
    table[0].boundname = "b"
    assert table[1].cond == TimeSeriesRef("s") and table[0].boundname == "b"
    assert table[1].boundname is None
    assert table.tokens() is None  # left to each row's to_tokens

    table.append(cls(cellid=(2, 2), stage=1.0, cond=1.0, rbot=1.0))
    del table[0]
    assert [row.cellid for row in table] == [(1, 6), (2, 2)]
    assert type(copy.deepcopy(table[0])) is cls
    with pytest.raises(TypeError):
        table.append(((0, 0), 1.0, 1.0, 1.0))


def test_package_rows_as_table():
    """A package keeps a tabular list's rows as a table, given as Items or
    otherwise, and sets the options its rows use."""
    from flopy4.mf6.gwf import Riv
    from flopy4.mf6.item_table import ItemTable

    riv = Riv(stress_period_data={0: [((0, 0, 0), 1.0, 2.0, 0.5, "b")]})
    rows = riv.stress_period_data[0]
    assert isinstance(rows, ItemTable)
    assert riv.boundnames
    assert rows[0] == Riv.StressPeriodData(
        cellid=(0, 0, 0), stage=1.0, cond=2.0, rbot=0.5, boundname="b"
    )


@pytest.mark.parametrize("boundname", [None, "b"])
def test_row_positional_trailing_boundname(boundname):
    """A positional row's last value is its boundname, absent (None) or
    not, rather than another value of the aux array before it."""
    from flopy4.mf6.gwf import Evt, Wel

    wel = Wel(stress_period_data={0: [((0, 0, 0), 1.0, (), boundname)]})
    assert wel.stress_period_data[0][0] == Wel.StressPeriodData(
        cellid=(0, 0, 0), q=1.0, boundname=boundname
    )
    row = ((0, 0, 0), 10.0, 0.001, 2.0, (0.3, 0.6), (0.7, 0.4), None, (), boundname)
    evt = Evt(stress_period_data={0: [row]})
    assert evt.stress_period_data[0][0].aux == ()
    assert evt.stress_period_data[0][0].boundname == boundname


def test_empty_boundname_is_none():
    """An empty boundname is none, set directly or by a positional row with
    or without its aux, so None is the only "no boundname"."""
    from flopy4.mf6.gwf import Wel

    assert Wel.StressPeriodData(cellid=(0, 0, 0), q=1.0, boundname="").boundname is None
    wel = Wel(stress_period_data={0: [((0, 0, 0), 1.0, ""), ((0, 0, 1), 1.0, (), "")]})
    assert [r.boundname for r in wel.stress_period_data[0]] == [None, None]


@pytest.mark.parametrize(
    "build",
    [
        lambda: Obs.Continuous(obsname="", obstype="GHB", id_="b"),
        lambda: Obs.Continuous(obsname="o", obstype="GHB", id_=""),
        lambda: Ghb(auxmultname=""),
        lambda: Oc(head_file=""),
    ],
    ids=["obsname", "obs-id", "auxmultname", "file"],
)
def test_empty_string_value_rejected(build):
    """Other strings and files can't be empty: MF6 fails on one, or gives it
    no meaning."""
    with pytest.raises(ValueError, match="can't be an empty string"):
        build()


def test_quote_if_needed_rejects_empty_string():
    from flopy4.mf6.codec.writer.filters import quote_if_needed

    with pytest.raises(ValueError, match="empty string"):
        quote_if_needed("")


# ---------------------------------------------------------------------------
# OC period dict API coverage
# ---------------------------------------------------------------------------


def _oc_blocks(oc):
    """Return the unstructured block dict for an Oc instance."""
    from flopy4.mf6.converter.egress.unstructure import unstructure_component

    return unstructure_component(oc)


def _period_blocks(oc):
    blocks = _oc_blocks(oc)
    return {k: v for k, v in blocks.items() if k.startswith("period")}


def test_oc_period_string_int_keys():
    """String integer keys ('0', '1') are treated identically to integer keys."""
    from flopy4.mf6.gwf import Oc

    dims = {"nper": 3}
    oc_int = Oc(
        dims=dims,
        stress_period_data={0: [("SAVE", "BUDGET", "ALL")], 1: [("SAVE", "BUDGET", "LAST")]},
    )
    oc_str = Oc(
        dims=dims,
        stress_period_data={"0": [("SAVE", "BUDGET", "ALL")], "1": [("SAVE", "BUDGET", "LAST")]},
    )

    pb_int = _period_blocks(oc_int)
    pb_str = _period_blocks(oc_str)

    assert pb_int == pb_str
    assert pb_int["period 1"]["stress_period_data"] == [("SAVE", "BUDGET", "ALL")]
    assert pb_int["period 2"]["stress_period_data"] == [("SAVE", "BUDGET", "LAST")]
    # No fill-forward: period 3 was not specified so it produces no block.
    assert "period 3" not in pb_int


def test_oc_period_wildcard_fillforward():
    """Explicit per-period keys each produce an independent period block."""
    from flopy4.mf6.gwf import Oc

    oc = Oc(
        stress_period_data={
            i: [("SAVE", "HEAD", "ALL"), ("SAVE", "BUDGET", "LAST")] for i in range(4)
        },
    )
    pb = _period_blocks(oc)

    assert len(pb) == 4
    for i in range(1, 5):
        assert pb[f"period {i}"]["stress_period_data"] == [
            ("SAVE", "HEAD", "ALL"),
            ("SAVE", "BUDGET", "LAST"),
        ]


def test_oc_period_steps_syntax():
    """STEPS values with step numbers pass through verbatim to the period block."""
    from flopy4.mf6.gwf import Oc

    oc = Oc(
        dims={"nper": 2},
        stress_period_data={
            0: [("SAVE", "BUDGET", "STEPS", 1, 3, 5), ("PRINT", "BUDGET", "STEPS", 1)],
            1: [("PRINT", "BUDGET", "LAST")],
        },
    )
    pb = _period_blocks(oc)

    assert ("SAVE", "BUDGET", "STEPS", 1, 3, 5) in pb["period 1"]["stress_period_data"]
    assert ("PRINT", "BUDGET", "STEPS", 1) in pb["period 1"]["stress_period_data"]
    # no fill-forward: period 2 doesn't re-emit SAVE BUDGET
    assert not any(t[:2] == ("SAVE", "BUDGET") for t in pb["period 2"]["stress_period_data"])
    assert ("PRINT", "BUDGET", "LAST") in pb["period 2"]["stress_period_data"]


def test_oc_period_stop_sentinel():
    """Omitting a setting from a later period's list is how it "stops" --
    no special empty-string sentinel needed under stress_period_data, unlike
    the old per-rtype dict API. Matches every other stress-period-data
    package's semantics: each kper's list is exactly what gets written."""
    from flopy4.mf6.gwf import Oc

    oc = Oc(
        stress_period_data={
            0: [("SAVE", "HEAD", "ALL"), ("SAVE", "BUDGET", "STEPS", 1)],
            1: [("SAVE", "HEAD", "ALL")],
            2: [("SAVE", "HEAD", "ALL")],
        },
    )
    pb = _period_blocks(oc)

    assert len(pb) == 3
    for i in range(1, 4):
        assert ("SAVE", "HEAD", "ALL") in pb[f"period {i}"]["stress_period_data"]

    assert ("SAVE", "BUDGET", "STEPS", 1) in pb["period 1"]["stress_period_data"]
    assert not any(t[:2] == ("SAVE", "BUDGET") for t in pb["period 2"]["stress_period_data"])
    assert not any(t[:2] == ("SAVE", "BUDGET") for t in pb["period 3"]["stress_period_data"])


def test_oc_period_mixed_keys_no_silent_drop():
    """Mixed string-int and int keys all take effect — none are silently dropped."""
    from flopy4.mf6.gwf import Oc

    oc = Oc(
        dims={"nper": 3},
        stress_period_data={
            "0": [("SAVE", "HEAD", "FIRST")],
            1: [("SAVE", "HEAD", "LAST")],
            2: [("SAVE", "HEAD", "ALL")],
        },
    )
    pb = _period_blocks(oc)

    assert ("SAVE", "HEAD", "FIRST") in pb["period 1"]["stress_period_data"]
    assert ("SAVE", "HEAD", "LAST") in pb["period 2"]["stress_period_data"]
    assert ("SAVE", "HEAD", "ALL") in pb["period 3"]["stress_period_data"]


def test_oc_dumps_steps_in_output():
    """Round-trip: STEPS syntax appears correctly in the serialised OC text."""
    from flopy4.mf6.gwf import Oc

    oc = Oc(
        budget_file="t.bud",
        head_file="t.hds",
        stress_period_data={
            0: [
                ("SAVE", "HEAD", "ALL"),
                ("SAVE", "BUDGET", "STEPS", 1, 5),
                ("PRINT", "BUDGET", "LAST"),
            ],
            1: [("SAVE", "HEAD", "ALL"), ("PRINT", "BUDGET", "LAST")],
        },
    )
    dumped = dumps(COMPONENT_CONVERTER.unstructure(oc))

    assert "SAVE HEAD ALL" in dumped
    assert "SAVE BUDGET STEPS 1 5" in dumped
    assert "PRINT BUDGET LAST" in dumped
    # Period 2 must not re-emit SAVE BUDGET
    lines = dumped.splitlines()
    period2_start = next(i for i, l in enumerate(lines) if "BEGIN PERIOD 2" in l)
    period2_block = "\n".join(lines[period2_start:])
    assert "SAVE BUDGET" not in period2_block


def test_oc_period_frequency():
    """FREQUENCY n ocsetting is emitted and preserved in the period block."""
    from flopy4.mf6.gwf import Oc

    oc = Oc(
        stress_period_data={
            0: [("SAVE", "HEAD", "FREQUENCY", 2), ("SAVE", "BUDGET", "ALL")],
            1: [("SAVE", "HEAD", "FREQUENCY", 2)],
            2: [("SAVE", "HEAD", "FREQUENCY", 2)],
        },
    )
    pb = _period_blocks(oc)

    assert ("SAVE", "HEAD", "FREQUENCY", 2) in pb["period 1"]["stress_period_data"]
    assert ("SAVE", "HEAD", "FREQUENCY", 2) in pb["period 2"]["stress_period_data"]
    assert ("SAVE", "HEAD", "FREQUENCY", 2) in pb["period 3"]["stress_period_data"]
    assert ("SAVE", "BUDGET", "ALL") in pb["period 1"]["stress_period_data"]


# ---------------------------------------------------------------------------
# LAK period tests
# ---------------------------------------------------------------------------


def _lak_period_blocks(lak):
    from flopy4.mf6.converter.egress.unstructure import unstructure_component

    blocks = unstructure_component(lak)
    return {k: v for k, v in blocks.items() if k.startswith("period")}


def test_lak_period_lake_keywords():
    """LAK lake-keyword period rows: number KEYWORD value."""
    from flopy4.mf6.gwf.lak import Lak

    lak = Lak(
        stress_period_data={
            0: [
                (0, "STATUS", "ACTIVE"),
                (1, "STATUS", "CONSTANT"),
                (1, "STAGE", 5.0),
                # lake 0 STAGE intentionally omitted
            ]
        }
    )
    pb = _lak_period_blocks(lak)

    rows_p1 = pb["period 1"]["stress_period_data"]
    assert (1, "STATUS", "ACTIVE") in rows_p1  # emitted 1-based
    assert (2, "STATUS", "CONSTANT") in rows_p1
    assert (2, "STAGE", 5.0) in rows_p1
    # lake 0 (→1 in file) STAGE was not provided → no row
    assert not any(r[0] == 1 and r[1] == "STAGE" for r in rows_p1)


def test_lak_period_outlet_keywords():
    """LAK outlet-keyword period rows: number KEYWORD value."""
    from flopy4.mf6.gwf.lak import Lak

    lak = Lak(
        stress_period_data={
            0: [
                (0, "RATE", 100.0),
                (1, "RATE", 200.0),
                (0, "INVERT", 4.5),
                (1, "INVERT", 3.5),
            ]
        }
    )
    pb = _lak_period_blocks(lak)

    rows = pb["period 1"]["stress_period_data"]
    assert (1, "RATE", 100.0) in rows  # emitted 1-based
    assert (2, "RATE", 200.0) in rows
    assert (1, "INVERT", 4.5) in rows
    assert (2, "INVERT", 3.5) in rows


def test_lak_period_dumps():
    """LAK period rows are written in the expected MF6 format."""
    from flopy4.mf6.converter.egress.unstructure import unstructure_component
    from flopy4.mf6.gwf.lak import Lak

    lak = Lak(
        stress_period_data={
            0: [
                (0, "STATUS", "ACTIVE"),
                (1, "STATUS", "CONSTANT"),
                (1, "STAGE", 5.0),
            ]
        }
    )
    dumped = dumps(unstructure_component(lak))
    print("LAK dump:")
    print(dumped)
    assert "BEGIN PERIOD 1" in dumped
    assert "1 STATUS ACTIVE" in dumped
    assert "2 STATUS CONSTANT" in dumped
    assert "2 STAGE 5.0" in dumped


# ---------------------------------------------------------------------------
# SSM tests
# ---------------------------------------------------------------------------


def _ssm_blocks(ssm):
    from flopy4.mf6.converter.egress.unstructure import unstructure_component

    return unstructure_component(ssm)


def test_ssm_empty_sources_block_present():
    """Empty SSM (no sources) must still write a SOURCES block for MF6."""
    from flopy4.mf6.gwt.ssm import Ssm

    ssm = Ssm()
    blocks = _ssm_blocks(ssm)
    assert "sources" in blocks, "SOURCES block must appear even when no sources are configured"
    assert "__dim__" not in blocks, "__dim__ sentinel block must never appear in output"
    assert blocks["sources"] == {}, "sources block should be empty when no sources set"


def test_ssm_sources_tabular_output():
    """SSM with sources writes rows in MF6 tabular format."""
    from flopy4.mf6.codec.writer import dumps
    from flopy4.mf6.gwt.ssm import Ssm

    ssm = Ssm(
        sources={
            "pname": np.array(["chd-1", "rch-1"]),
            "srctype": np.array(["AUX", "AUXMIXED"]),
            "auxname": np.array(["conc", "conc"]),
        },
    )
    blocks = _ssm_blocks(ssm)
    assert "sources" in blocks
    assert "__dim__" not in blocks

    text = dumps(blocks)
    assert "BEGIN SOURCES" in text
    assert "END SOURCES" in text
    assert "chd-1" in text
    assert "rch-1" in text
    assert "AUX" in text
    assert "AUXMIXED" in text


def test_ssm_options_passthrough():
    """SSM options (print_flows, save_flows) serialise correctly."""
    from flopy4.mf6.codec.writer import dumps
    from flopy4.mf6.gwt.ssm import Ssm

    ssm = Ssm(print_flows=True, save_flows=True)
    blocks = _ssm_blocks(ssm)
    text = dumps(blocks)
    assert "PRINT_FLOWS" in text.upper()
    assert "SAVE_FLOWS" in text.upper()


def test_ssm_sources_row_order():
    """Sources rows appear in the order they were supplied."""
    from flopy4.mf6.codec.writer import dumps
    from flopy4.mf6.gwt.ssm import Ssm

    ssm = Ssm(
        sources={
            "pname": np.array(["pkg-a", "pkg-b", "pkg-c"]),
            "srctype": np.array(["AUX", "AUX", "AUXMIXED"]),
            "auxname": np.array(["c1", "c2", "c3"]),
        },
    )
    text = dumps(_ssm_blocks(ssm))
    sources_block = text[text.index("BEGIN SOURCES") : text.index("END SOURCES")]
    positions = [sources_block.index(p) for p in ["pkg-a", "pkg-b", "pkg-c"]]
    assert positions == sorted(positions), "sources must appear in supplied order"


def test_gwe_ssm_empty_sources_block_present():
    """GWE SSM (heat transport) also writes an empty SOURCES block."""
    from flopy4.mf6.gwe.ssm import Ssm as GweSsm

    ssm = GweSsm()
    blocks = _ssm_blocks(ssm)
    assert "sources" in blocks
    assert "__dim__" not in blocks


def test_ims_required_fields_enforced():
    """IMS construction with required fields works; fields default=None, not TypeError."""
    from flopy4.mf6.ims import Ims

    # Every field defaults to None, so Ims() doesn't raise TypeError
    ims_empty = Ims()
    assert ims_empty.outer_dvclose is None

    ims = Ims(
        outer_dvclose=1e-6,
        outer_maximum=100,
        inner_maximum=300,
        inner_dvclose=1e-6,
        linear_acceleration="cg",
    )
    assert ims.outer_dvclose == pytest.approx(1e-6)
    assert ims.linear_acceleration == "cg"


def test_ims_inner_rclose_tagged_output():
    """inner_rclose must serialise as 'INNER_RCLOSE <value>', not a bare float."""
    from flopy4.mf6.codec.writer import dumps
    from flopy4.mf6.converter.egress.unstructure import unstructure_component
    from flopy4.mf6.ims import Ims

    ims = Ims(
        outer_dvclose=1e-6,
        outer_maximum=100,
        inner_maximum=300,
        inner_dvclose=1e-6,
        rclose=Ims.Rclose(inner_rclose=0.1),
        linear_acceleration="cg",
    )
    text = dumps(unstructure_component(ims))
    assert "INNER_RCLOSE" in text.upper(), "inner_rclose must be keyword-tagged in LINEAR block"
    assert "0.1" in text


def test_prt_fmi_packagedata_dump():
    """prt.Fmi packagedata writes flowtype and FILEIN fname tokens, like gwt.Fmi."""
    from flopy4.mf6.codec.writer import dumps
    from flopy4.mf6.converter.egress.unstructure import unstructure_component
    from flopy4.mf6.prt.fmi import Fmi

    fmi = Fmi(
        packagedata={
            "flowtype": np.array(["GWFHEAD", "GWFBUDGET"]),
            "fname": np.array(["gwf.hds", "gwf.cbc"]),
        }
    )
    text = dumps(unstructure_component(fmi))
    assert "BEGIN PACKAGEDATA" in text
    assert "GWFHEAD FILEIN gwf.hds" in text
    assert "GWFBUDGET FILEIN gwf.cbc" in text
    assert "GWFGRID" not in text


def test_prt_fmi_packagedata_roundtrip():
    """prt.Fmi packagedata survives a dump→load→structure_component cycle."""
    from flopy4.mf6.codec.writer import dumps
    from flopy4.mf6.converter.egress.unstructure import unstructure_component
    from flopy4.mf6.converter.ingress.structure import structure_component
    from flopy4.mf6.prt.fmi import Fmi

    fmi = Fmi(
        packagedata={
            "flowtype": np.array(["GWFHEAD", "GWFBUDGET"]),
            "fname": np.array(["gwf.hds", "gwf.cbc"]),
        }
    )
    raw = loads(dumps(unstructure_component(fmi)))
    pd = structure_component(raw, Fmi).packagedata
    assert [r.flowtype for r in pd] == ["GWFHEAD", "GWFBUDGET"]
    assert [str(r.fname) for r in pd] == ["gwf.hds", "gwf.cbc"]


def test_gwf_netcdf_input_file_serializes():
    """netcdf_input_file must write 'NETCDF FILEIN <path>' in the NAM OPTIONS block."""
    from pathlib import Path

    from flopy4.mf6.codec.writer import dumps
    from flopy4.mf6.converter.egress.unstructure import unstructure_component
    from flopy4.mf6.gwf import Dis, Gwf

    gwf = Gwf(dis=Dis())
    gwf.netcdf_input_file = Path("model.input.nc")
    text = dumps(unstructure_component(gwf))
    assert "NETCDF FILEIN model.input.nc" in text


def test_file_records_roundtrip(tmp_path):
    """Options-block file records are keyed by their trigger keyword (TS6,
    OBS6, HEAD), not the py field name (ts, obs, head_file) -- both on
    load and on write. A record naming a child (TS6, OBS6) loads the child."""
    from pathlib import Path

    from flopy4.mf6.codec.reader import loads
    from flopy4.mf6.codec.writer import dumps
    from flopy4.mf6.converter.egress.unstructure import unstructure_component
    from flopy4.mf6.converter.ingress.structure import structure_component
    from flopy4.mf6.gwf import Oc, Wel
    from flopy4.mf6.utl.obs import Obs
    from flopy4.mf6.utl.ts import Ts

    (tmp_path / "w.obs").write_text(
        "BEGIN CONTINUOUS FILEOUT w.obs.csv\n  q1 wel 1\nEND CONTINUOUS\n"
    )
    raw = loads("BEGIN OPTIONS\n  OBS6 FILEIN 'w.obs'\nEND OPTIONS\n")
    wel = structure_component(
        raw, Wel, context=LoadContext(workspace=tmp_path, dims={"nlay": 1, "nodes": 10, "ncpl": 10})
    )
    assert isinstance(wel.obs, Obs)
    assert wel.obs.filename == Path("w.obs")
    assert wel.obs.name == "obs"  # not its block's name
    assert "OBS6 FILEIN w.obs" in dumps(unstructure_component(wel))

    for name in ("a", "b"):
        (tmp_path / f"{name}.ts").write_text(
            f"BEGIN ATTRIBUTES\n  NAMES {name}\n  METHODS linear\nEND ATTRIBUTES\n"
            "BEGIN TIMESERIES\n  0.0 1.0\n  1.0 2.0\nEND TIMESERIES\n"
        )
    raw = loads(
        "BEGIN OPTIONS\n  TS6 FILEIN a.ts\n  OBS6 FILEIN w.obs\n  TS6 FILEIN b.ts\nEND OPTIONS\n"
    )
    wel = structure_component(
        raw, Wel, context=LoadContext(workspace=tmp_path, dims={"nlay": 1, "nodes": 10, "ncpl": 10})
    )
    assert all(isinstance(ts, Ts) for ts in wel.ts)
    assert [ts.filename for ts in wel.ts] == [Path("a.ts"), Path("b.ts")]
    assert [ts.time_series_name.time_series_names for ts in wel.ts] == [("a",), ("b",)]
    lines = [line.strip() for line in dumps(unstructure_component(wel)).splitlines()]
    ts_lines = [line for line in lines if line.startswith("TS6")]
    assert ts_lines == ["TS6 FILEIN a.ts", "TS6 FILEIN b.ts"]

    raw = loads("BEGIN OPTIONS\n  HEAD FILEOUT m.hds\n  BUDGET FILEOUT m.cbc\nEND OPTIONS\n")
    oc = structure_component(raw, Oc)
    assert oc.head_file == Path("m.hds")
    assert oc.budget_file == Path("m.cbc")


def test_gwt_netcdf_fields_serialize():
    """All three NetCDF path fields on Gwt must produce the correct NAM OPTIONS tokens."""
    from pathlib import Path

    from flopy4.mf6.codec.writer import dumps
    from flopy4.mf6.converter.egress.unstructure import unstructure_component
    from flopy4.mf6.gwt import Dis, Gwt

    gwt = Gwt(dis=Dis())
    gwt.netcdf_mesh2d_file = Path("model.mesh2d.nc")
    gwt.netcdf_structured_file = Path("model.structured.nc")
    gwt.netcdf_input_file = Path("model.input.nc")
    text = dumps(unstructure_component(gwt))
    assert "NETCDF_MESH2D FILEOUT model.mesh2d.nc" in text
    assert "NETCDF_STRUCTURED FILEOUT model.structured.nc" in text
    assert "NETCDF FILEIN model.input.nc" in text


def test_gwe_netcdf_fields_serialize():
    """All three NetCDF path fields on Gwe must produce the correct NAM OPTIONS tokens."""
    from pathlib import Path

    from flopy4.mf6.codec.writer import dumps
    from flopy4.mf6.converter.egress.unstructure import unstructure_component
    from flopy4.mf6.gwe import Dis, Gwe

    gwe = Gwe(dis=Dis())
    gwe.netcdf_mesh2d_file = Path("model.mesh2d.nc")
    gwe.netcdf_structured_file = Path("model.structured.nc")
    gwe.netcdf_input_file = Path("model.input.nc")
    text = dumps(unstructure_component(gwe))
    assert "NETCDF_MESH2D FILEOUT model.mesh2d.nc" in text
    assert "NETCDF_STRUCTURED FILEOUT model.structured.nc" in text
    assert "NETCDF FILEIN model.input.nc" in text


def test_ssm_fileinput_row_format():
    """fileinput rows must serialise as 'pname SPC6 FILEIN <spc file> [MIXED]'."""
    from flopy4.mf6.codec.writer import dumps
    from flopy4.mf6.converter.egress.unstructure import unstructure_component
    from flopy4.mf6.gwt.ssm import Ssm
    from flopy4.mf6.utl.spc import Spc

    ssm = Ssm(
        fileinput={
            "pname": np.array(["rch-1", "wel-1"]),
            "spc": [Spc(filename=Path("rch.spc6")), Spc(filename=Path("wel.spc6"))],
            "mixed": np.array([True, False]),
        },
    )
    text = dumps(unstructure_component(ssm))

    assert "BEGIN FILEINPUT" in text
    assert "END FILEINPUT" in text
    # each row contains the fixed tokens immediately before the filename
    assert "rch-1 SPC6 FILEIN rch.spc6" in text
    assert "wel-1 SPC6 FILEIN wel.spc6" in text
    # MIXED only appended to the row where fi_mixed=True
    assert "rch.spc6 MIXED" in text
    assert "wel.spc6 MIXED" not in text
    # row order preserved
    assert text.index("rch-1") < text.index("wel-1")


def test_ssm_fileinput_no_mixed():
    """fileinput rows without fi_mixed omit the MIXED keyword entirely."""
    from flopy4.mf6.codec.writer import dumps
    from flopy4.mf6.converter.egress.unstructure import unstructure_component
    from flopy4.mf6.gwt.ssm import Ssm
    from flopy4.mf6.utl.spc import Spc

    ssm = Ssm(
        fileinput={
            "pname": np.array(["rch-1"]),
            "spc": [Spc(filename=Path("rch.spc6"))],
        },
    )
    text = dumps(unstructure_component(ssm))
    assert "SPC6" in text
    assert "FILEIN" in text
    assert "MIXED" not in text


def test_ssm_fileinput_absent_when_empty():
    """FILEINPUT block must not be written when no fileinput data is configured."""
    from flopy4.mf6.converter.egress.unstructure import unstructure_component
    from flopy4.mf6.gwt.ssm import Ssm

    blocks = unstructure_component(Ssm())
    assert "fileinput" not in blocks, "empty FILEINPUT block must be suppressed"
    assert "__dim__" not in blocks


def test_ssm_sources_and_fileinput_together():
    """SSM correctly writes both SOURCES and FILEINPUT blocks when both are set."""
    from flopy4.mf6.codec.writer import dumps
    from flopy4.mf6.converter.egress.unstructure import unstructure_component
    from flopy4.mf6.gwt.ssm import Ssm
    from flopy4.mf6.utl.spc import Spc

    ssm = Ssm(
        sources={
            "pname": np.array(["chd-1"]),
            "srctype": np.array(["AUX"]),
            "auxname": np.array(["conc"]),
        },
        fileinput={
            "pname": np.array(["rch-1"]),
            "spc": [Spc(filename=Path("rch.spc6"))],
        },
    )
    text = dumps(unstructure_component(ssm))
    assert "BEGIN SOURCES" in text
    assert "chd-1 AUX conc" in text
    assert "BEGIN FILEINPUT" in text
    assert "rch-1 SPC6 FILEIN rch.spc6" in text
    # block order: SOURCES before FILEINPUT
    assert text.index("BEGIN SOURCES") < text.index("BEGIN FILEINPUT")


def test_ssm_fileinput_children(tmp_path):
    """Each FILEINPUT row's SPC6 file loads as an Spc, or an Spca if it reads
    arrays, and is written back with its parent."""
    from flopy4.mf6.gwt.ssm import Ssm
    from flopy4.mf6.utl.spc import Spc
    from flopy4.mf6.utl.spca import Spca

    (tmp_path / "gwt.ssm").write_text(
        "BEGIN FILEINPUT\n  wel-1 SPC6 FILEIN wel.spc MIXED\n  rch-1 SPC6 FILEIN rch.spc\n"
        "END FILEINPUT\n"
    )
    (tmp_path / "wel.spc").write_text(
        "BEGIN DIMENSIONS\n  MAXBOUND 1\nEND DIMENSIONS\n"
        "BEGIN PERIOD 1\n  1 CONCENTRATION 100.0\nEND PERIOD\n"
    )
    (tmp_path / "rch.spc").write_text(
        "BEGIN OPTIONS\n  READASARRAYS\nEND OPTIONS\n"
        "BEGIN PERIOD 1\n  CONCENTRATION\n    CONSTANT 2.0\nEND PERIOD\n"
    )
    ssm = Ssm.load(tmp_path / "gwt.ssm", dims={"nlay": 1, "nrow": 1, "ncol": 2, "ncpl": 2})
    wel, rch = ssm.fileinput
    assert isinstance(wel.spc, Spc) and wel.mixed
    assert isinstance(rch.spc, Spca)
    assert wel.spc.filename == Path("wel.spc")
    assert [r.spcsetting.concentration for r in wel.spc.stress_period_data[0]] == [100.0]
    assert sorted(ssm._children) == ["spc-1", "spc-2"]
    assert wel.spc.parent is ssm

    text = dumps(COMPONENT_CONVERTER.unstructure(ssm))
    assert "wel-1 SPC6 FILEIN wel.spc MIXED" in text
    assert "rch-1 SPC6 FILEIN rch.spc" in text


def test_sfr_period_cross_section_children(tmp_path, monkeypatch):
    """A period's CROSS_SECTION TAB6 file loads as an Sfrtab child, once per
    file even when named again, and is written back with its parent."""
    from flopy4.mf6.gwf import Sfr
    from flopy4.mf6.utl.sfrtab import Sfrtab

    reach = "1 1 1 1 1.0 1.0 1e-3 0.0 0.1 0.0 0.03 0 1.0 0"
    (tmp_path / "gwf.sfr").write_text(
        f"BEGIN DIMENSIONS\n  NREACHES 1\nEND DIMENSIONS\n"
        f"BEGIN PACKAGEDATA\n  {reach}\nEND PACKAGEDATA\n"
        "BEGIN CROSSSECTIONS\n  1 TAB6 FILEIN a.tab\nEND CROSSSECTIONS\n"
        "BEGIN CONNECTIONDATA\n  1\nEND CONNECTIONDATA\n"
        "BEGIN PERIOD 2\n  1 CROSS_SECTION TAB6 FILEIN b.tab\nEND PERIOD\n"
        "BEGIN PERIOD 3\n  1 CROSS_SECTION TAB6 FILEIN a.tab\nEND PERIOD\n"
    )
    for name, height in (("a.tab", 1.0), ("b.tab", 2.0)):
        (tmp_path / name).write_text(
            "BEGIN DIMENSIONS\n  NROW 2\n  NCOL 2\nEND DIMENSIONS\n"
            f"BEGIN TABLE\n  0.0 {height}\n  1.0 {height}\nEND TABLE\n"
        )
    sfr = Sfr.load(tmp_path / "gwf.sfr", dims={"nlay": 1, "nrow": 1, "ncol": 1})
    a = sfr.crosssections[0].sfrtab
    (b_row,) = (r.sfrsetting for r in sfr.stress_period_data[1])
    (a_row,) = (r.sfrsetting for r in sfr.stress_period_data[2])
    assert isinstance(b_row.sfrtab, Sfrtab)
    assert b_row.sfrtab.filename == Path("b.tab")
    assert b_row.sfrtab.table[0].height == 2.0
    assert a_row.sfrtab is a
    assert sorted(sfr._children) == ["sfrtab-1", "sfrtab-2"]
    assert b_row.sfrtab.parent is sfr

    text = dumps(COMPONENT_CONVERTER.unstructure(sfr))
    assert "1 CROSS_SECTION TAB6 FILEIN b.tab" in text
    assert "1 CROSS_SECTION TAB6 FILEIN a.tab" in text
    out = tmp_path / "out"
    out.mkdir()
    monkeypatch.chdir(out)
    sfr.write()
    assert Sfrtab.load(out / "b.tab").table == b_row.sfrtab.table


# ---------------------------------------------------------------------------
# Record.from_tokens tests
# ---------------------------------------------------------------------------


def test_headprint_from_tokens_full_string():
    """Full DFN string including keyword and extra tokens is parsed correctly."""
    from flopy4.mf6.gwf.oc import Oc

    hp = Oc.Headprint.from_tokens("HEAD PRINT_FORMAT COLUMNS 10 WIDTH 12 DIGITS 6 exponential")
    assert hp.formatrecord.format_ == "exponential"
    assert hp.formatrecord.columns == 10
    assert hp.formatrecord.width == 12
    assert hp.formatrecord.digits == 6


def test_headprint_from_tokens_no_prefix():
    """Tokens without the leading keyword/extra_tokens prefix are parsed correctly."""
    from flopy4.mf6.gwf.oc import Oc

    hp = Oc.Headprint.from_tokens("COLUMNS 10 WIDTH 12 DIGITS 6 exponential")
    assert hp.formatrecord.format_ == "exponential"
    assert hp.formatrecord.columns == 10
    assert hp.formatrecord.width == 12
    assert hp.formatrecord.digits == 6


@new_print_format
def test_headprint_from_tokens_no_format():
    """The format word is optional."""
    from flopy4.mf6.gwf.oc import Oc

    hp = Oc.Headprint.from_tokens("COLUMNS 10 WIDTH 12 DIGITS 6")
    assert hp.formatrecord == Oc.Format(columns=10, width=12, digits=6)
    assert hp.formatrecord.format_ is None


@pytest.mark.parametrize(
    "tokens",
    [
        pytest.param("exponential", marks=new_print_format),
        pytest.param("COLUMNS 10 exponential", marks=new_print_format),
        "COLUMNS 10 WIDTH 12",
        pytest.param("WIDTH 15 DIGITS 4 fixed", marks=new_print_format),
        "COLUMNS 10 DIGITS 6",
    ],
)
def test_headprint_from_tokens_partial_raises(tokens):
    """COLUMNS, WIDTH and DIGITS are all required."""
    from flopy4.mf6.gwf.oc import Oc

    with pytest.raises((TypeError, ValueError)):
        Oc.Headprint.from_tokens(tokens)


def test_headprint_from_tokens_list():
    """Token list form works the same as the string form."""
    from flopy4.mf6.gwf.oc import Oc

    hp = Oc.Headprint.from_tokens(["COLUMNS", "10", "WIDTH", "12", "DIGITS", "6", "exponential"])
    assert hp == Oc.Headprint.from_tokens("COLUMNS 10 WIDTH 12 DIGITS 6 exponential")


def test_headprint_from_tokens_tagged_types():
    """Tagged integer fields are coerced from string tokens to int."""
    from flopy4.mf6.gwf.oc import Oc

    hp = Oc.Headprint.from_tokens("COLUMNS 2 WIDTH 15 DIGITS 4 fixed")
    assert isinstance(hp.formatrecord.columns, int)
    assert hp.formatrecord.columns == 2
    assert isinstance(hp.formatrecord.width, int)
    assert hp.formatrecord.width == 15
    assert isinstance(hp.formatrecord.digits, int)
    assert hp.formatrecord.digits == 4


def test_rclose_from_tokens_with_keyword():
    """Rclose parses the INNER_RCLOSE keyword prefix and float value."""
    from flopy4.mf6.ims import Ims

    rc = Ims.Rclose.from_tokens("INNER_RCLOSE 0.1")
    assert rc.inner_rclose == pytest.approx(0.1)
    assert rc.rclose_option is None


def test_rclose_from_tokens_value_only():
    """Rclose parses a bare float without the keyword prefix."""
    from flopy4.mf6.ims import Ims

    rc = Ims.Rclose.from_tokens("0.001")
    assert rc.inner_rclose == pytest.approx(0.001)
    assert rc.rclose_option is None


def test_rclose_from_tokens_with_option():
    """Rclose parses both the float and the optional rclose_option string."""
    from flopy4.mf6.ims import Ims

    rc = Ims.Rclose.from_tokens("INNER_RCLOSE 1e-6 strict")
    assert rc.inner_rclose == pytest.approx(1e-6)
    assert rc.rclose_option == "strict"


def test_from_tokens_missing_required_raises():
    """attrs raises TypeError when a required field has no value."""
    from flopy4.mf6.gwf.oc import Oc

    with pytest.raises(TypeError):
        Oc.Headprint.from_tokens("")


# ---------------------------------------------------------------------------
# LAK integration-style test: gwf-lak-status
#
# Recreates the model structure from
# modflow6/autotest/test_gwf_lak_status.py for manual comparison.
#
# Grid layout (C=CHD, L=lake cell):
#   C . . . . . . . . .
#   . . . . . . . . . .
#   . . . . . . . . . .
#   . . . L L L . . . .
#   . . . L L L . . . .
#   . . . L L L . . . .
#   . . . . . . . . . .
#   . . . . . . . . . .
#   . . . . . . . . . .
#   . . . . . . . . . C
#
# 3 stress periods:
#   period 1  RAINFALL 0.1 (lake active, default)
#   period 2  STATUS inactive
#   period 3  STATUS active  (returns to active; rainfall fill-forwards)
# ---------------------------------------------------------------------------


def test_lak_status_input():
    """Recreate gwf-lak-status LAK input for manual comparison.

    The expected MF6 packagedata / connectiondata / period text is shown
    in the docstring so the output of dumps() can be compared visually.

    Expected period block output::

        BEGIN PERIOD 1
          1 RAINFALL 0.1
        END PERIOD 1

        BEGIN PERIOD 2
          1 STATUS inactive
        END PERIOD 2

        BEGIN PERIOD 3
          1 STATUS active
        END PERIOD 3
    """
    from flopy4.mf6.converter.egress.unstructure import unstructure_component
    from flopy4.mf6.gwf.lak import Lak

    nconn = 9
    lake_connections = [
        (3, 3),
        (3, 4),
        (3, 5),
        (4, 3),
        (4, 4),
        (4, 5),
        (5, 3),
        (5, 4),
        (5, 5),
    ]

    cellids = np.array([(0, r, c) for r, c in lake_connections])  # (9, 3) int array
    lak = Lak(
        surfdep=1.0,
        print_input=True,
        print_stage=True,
        print_flows=True,
        save_flows=True,
        boundnames=True,
        packagedata={
            "ifno": np.array([0]),
            "strt": np.array([100.0]),
            "nlakeconn": np.array([nconn]),
            "boundname": np.array(["lake1"], dtype=object),
        },
        connectiondata={
            "ifno": np.zeros(nconn, dtype=int),
            "iconn": np.arange(nconn, dtype=int),
            "cellid": cellids,
            "claktype": np.full(nconn, "vertical", dtype=object),
            "bedleak": np.full(nconn, 1.0, dtype=object),
            "belev": np.zeros(nconn),
            "telev": np.zeros(nconn),
            "connlen": np.zeros(nconn),
            "connwidth": np.zeros(nconn),
        },
        stress_period_data={
            0: [(0, "RAINFALL", 0.1)],
            1: [(0, "STATUS", "inactive")],
            2: [(0, "STATUS", "active")],
        },
    )

    dumped = dumps(unstructure_component(lak))
    print("LAK status input:")
    print(dumped)

    # --- period block checks ---
    assert "BEGIN PERIOD 1" in dumped
    assert "1 RAINFALL 0.1" in dumped
    assert "BEGIN PERIOD 2" in dumped
    assert "1 STATUS inactive" in dumped
    assert "BEGIN PERIOD 3" in dumped
    assert "1 STATUS active" in dumped

    # --- packagedata checks ---
    assert "BEGIN PACKAGEDATA" in dumped
    assert "lake1" in dumped
    assert "100.0" in dumped  # initial stage

    # --- connectiondata checks ---
    # All indices written 1-based: ifno, iconn, layer, row, col all get +1
    assert "BEGIN CONNECTIONDATA" in dumped
    # first row: ifno=0→1, iconn=0→1, layer=0→1, row=3→4, col=3→4
    assert " 1 1 1 4 4 vertical" in dumped
    # last row: ifno=0→1, iconn=8→9, layer=0→1, row=5→6, col=5→6
    assert " 1 9 1 6 6 vertical" in dumped


def test_lak_structure_component_roundtrip():
    """structure_component reconstructs a Lak from loads() output."""
    from flopy4.mf6.converter.egress.unstructure import unstructure_component
    from flopy4.mf6.converter.ingress.structure import structure_component
    from flopy4.mf6.gwf.lak import Lak

    nconn = 3
    cellids = np.array([(0, 0, 0), (0, 0, 1), (0, 1, 0)])
    lak = Lak(
        nlakes=1,
        boundnames=True,
        packagedata={
            "ifno": np.array([0]),
            "strt": np.array([5.0]),
            "nlakeconn": np.array([nconn]),
            "boundname": np.array(["lake1"], dtype=object),
        },
        connectiondata={
            "ifno": np.zeros(nconn, dtype=int),
            "iconn": np.arange(nconn, dtype=int),
            "cellid": cellids,
            "claktype": np.full(nconn, "vertical", dtype=object),
            "bedleak": np.ones(nconn),
            "belev": np.zeros(nconn),
            "telev": np.zeros(nconn),
            "connlen": np.zeros(nconn),
            "connwidth": np.zeros(nconn),
        },
    )

    text = dumps(unstructure_component(lak))
    raw = loads(text)
    lak2 = structure_component(raw, Lak)

    assert lak2.nlakes == 1
    pd = lak2.packagedata
    assert [r.strt for r in pd] == [5.0]
    assert [r.boundname for r in pd] == ["lake1"]
    cd = lak2.connectiondata
    assert [r.ifno for r in cd] == [0, 0, 0]
    assert [r.iconn for r in cd] == [0, 1, 2]
    assert tuple(cd[0].cellid) == (0, 0, 0)
    assert tuple(cd[1].cellid) == (0, 0, 1)
    assert tuple(cd[2].cellid) == (0, 1, 0)
    assert [r.claktype for r in cd] == ["vertical", "vertical", "vertical"]


def test_lak_packagedata_single_aux_roundtrip():
    """LAK packagedata with one aux variable round-trips through dump→load→structure."""
    from flopy4.mf6.codec.writer import dumps
    from flopy4.mf6.converter.egress.unstructure import unstructure_component
    from flopy4.mf6.converter.ingress.structure import structure_component
    from flopy4.mf6.gwf.lak import Lak

    lak = Lak(
        auxiliary=["CONCENTRATION"],
        nlakes=1,
        boundnames=True,
        packagedata={
            "ifno": np.array([0]),
            "strt": np.array([5.0]),
            "nlakeconn": np.array([2]),
            "aux": [(100.0,)],
            "boundname": np.array(["lake1"], dtype=object),
        },
    )

    text = dumps(unstructure_component(lak))
    print("LAK single-aux dump:")
    print(text)

    # Aux value must appear in the packagedata row between nlakeconn and boundname
    assert "100.0" in text or "100.00000000" in text or "1.00000000e+02" in text
    assert "lake1" in text

    raw = loads(text)
    lak2 = structure_component(raw, Lak)
    pd = lak2.packagedata
    assert [r.strt for r in pd] == [5.0]
    assert float(pd[0].aux[0]) == pytest.approx(100.0)
    assert [r.boundname for r in pd] == ["lake1"]


def test_lak_packagedata_double_aux_roundtrip():
    """LAK packagedata with two aux variables (e.g. CONCENTRATION DENSITY) round-trips."""
    from flopy4.mf6.codec.writer import dumps
    from flopy4.mf6.converter.egress.unstructure import unstructure_component
    from flopy4.mf6.converter.ingress.structure import structure_component
    from flopy4.mf6.gwf.lak import Lak

    # Two lakes, two aux variables each.
    lak = Lak(
        auxiliary=["CONCENTRATION", "DENSITY"],
        nlakes=2,
        boundnames=True,
        packagedata={
            "ifno": np.array([0, 1]),
            "strt": np.array([-0.4, -0.5]),
            "nlakeconn": np.array([3, 2]),
            "aux": [(0.0, 1025.0), (5.0, 1010.0)],
            "boundname": np.array(["lake1", "lake2"], dtype=object),
        },
    )

    text = dumps(unstructure_component(lak))
    print("LAK double-aux dump:")
    print(text)

    # Both rows must include both aux values
    assert "1025" in text
    assert "1010" in text
    assert "lake1" in text
    assert "lake2" in text

    raw = loads(text)
    lak2 = structure_component(raw, Lak)
    pd = lak2.packagedata
    assert lak2.nlakes == 2
    assert float(pd[0].aux[0]) == pytest.approx(0.0)
    assert float(pd[0].aux[1]) == pytest.approx(1025.0)
    assert float(pd[1].aux[0]) == pytest.approx(5.0)
    assert float(pd[1].aux[1]) == pytest.approx(1010.0)


def test_lkt_packagedata_double_aux_roundtrip():
    """LKT packagedata with two aux variables round-trips."""
    from flopy4.mf6.codec.writer import dumps
    from flopy4.mf6.converter.egress.unstructure import unstructure_component
    from flopy4.mf6.converter.ingress.structure import structure_component
    from flopy4.mf6.gwt.lkt import Lkt

    lkt = Lkt(
        auxiliary=["aux1", "aux2"],
        boundnames=True,
        packagedata={
            "ifno": np.array([0]),
            "strt": np.array([35.0]),
            "aux": [(99.0, 999.0)],
            "boundname": np.array(["mylake"], dtype=object),
        },
    )

    text = dumps(unstructure_component(lkt))
    print("LKT double-aux dump:")
    print(text)

    assert "99" in text
    assert "999" in text
    assert "mylake" in text
    # aux must precede boundname in the emitted row
    assert text.index("99") < text.index("mylake")

    raw = loads(text)
    lkt2 = structure_component(raw, Lkt)
    pd = lkt2.packagedata
    assert float(pd[0].aux[0]) == pytest.approx(99.0)
    assert float(pd[0].aux[1]) == pytest.approx(999.0)
    assert [r.boundname for r in pd] == ["mylake"]


def test_lak_period_roundtrip():
    """LAK period data round-trips through dump→load→structure."""
    from flopy4.mf6.codec.writer import dumps
    from flopy4.mf6.converter.egress.unstructure import unstructure_component
    from flopy4.mf6.converter.ingress.structure import structure_component
    from flopy4.mf6.gwf.lak import Lak

    lak = Lak(
        nlakes=2,
        stress_period_data={
            0: [
                (0, "STATUS", "ACTIVE"),
                (0, "RAINFALL", 0.1),
                (1, "STATUS", "CONSTANT"),
                (1, "STAGE", 5.0),
            ],
            1: [
                (0, "STATUS", "INACTIVE"),
            ],
            2: [
                (0, "STATUS", "ACTIVE"),
                (1, "WITHDRAWAL", 100.0),
            ],
        },
    )

    text = dumps(unstructure_component(lak))
    # Verify dump contains expected period content
    assert "BEGIN PERIOD 1" in text
    assert "BEGIN PERIOD 2" in text
    assert "BEGIN PERIOD 3" in text

    raw = loads(text)
    lak2 = structure_component(raw, Lak)

    spd = lak2.stress_period_data
    assert spd is not None
    assert set(spd.keys()) == {0, 1, 2}

    # Period 0: 4 rows
    p0 = spd[0]
    assert len(p0) == 4
    assert isinstance(p0[0], Lak.Status) and p0[0].lakeno == 0  # 0-based feature id
    assert p0[0].status == "ACTIVE"
    assert isinstance(p0[1], Lak.Rainfall) and p0[1].lakeno == 0
    assert float(p0[1].rainfall) == pytest.approx(0.1)
    assert isinstance(p0[2], Lak.Status) and p0[2].lakeno == 1
    assert p0[2].status == "CONSTANT"
    assert isinstance(p0[3], Lak.Stage) and p0[3].lakeno == 1
    assert float(p0[3].stage) == pytest.approx(5.0)

    # Period 1: 1 row
    p1 = spd[1]
    assert len(p1) == 1
    assert isinstance(p1[0], Lak.Status) and p1[0].lakeno == 0
    assert p1[0].status == "INACTIVE"

    # Period 2: 2 rows
    p2 = spd[2]
    assert len(p2) == 2
    assert isinstance(p2[0], Lak.Status) and p2[0].lakeno == 0
    assert p2[0].status == "ACTIVE"
    assert isinstance(p2[1], Lak.Withdrawal) and p2[1].lakeno == 1
    assert float(p2[1].withdrawal) == pytest.approx(100.0)


# ---------------------------------------------------------------------------
# GWT/GWE FMI — packagedata block with prefix=("FILEIN",) on fname column
# ---------------------------------------------------------------------------


def test_gwt_fmi_packagedata_dump():
    """gwt.Fmi packagedata writes flowtype and FILEIN fname tokens."""
    from flopy4.mf6.codec.writer import dumps
    from flopy4.mf6.converter.egress.unstructure import unstructure_component
    from flopy4.mf6.gwt.fmi import Fmi

    fmi = Fmi(
        packagedata={
            "flowtype": np.array(["HEAD", "BUDGET"]),
            "fname": np.array(["gwf.hds", "gwf.cbc"]),
        }
    )
    text = dumps(unstructure_component(fmi))
    assert "BEGIN PACKAGEDATA" in text
    assert "END PACKAGEDATA" in text
    assert "HEAD FILEIN gwf.hds" in text
    assert "BUDGET FILEIN gwf.cbc" in text


def test_gwt_fmi_packagedata_roundtrip():
    """gwt.Fmi packagedata survives a dump→load→structure_component cycle."""
    from flopy4.mf6.codec.writer import dumps
    from flopy4.mf6.converter.egress.unstructure import unstructure_component
    from flopy4.mf6.converter.ingress.structure import structure_component
    from flopy4.mf6.gwt.fmi import Fmi

    fmi = Fmi(
        packagedata={
            "flowtype": np.array(["HEAD"]),
            "fname": np.array(["gwf.hds"]),
        }
    )
    text = dumps(unstructure_component(fmi))
    raw = loads(text)
    fmi2 = structure_component(raw, Fmi)
    pd = fmi2.packagedata
    assert [r.flowtype for r in pd] == ["HEAD"]
    assert [str(r.fname) for r in pd] == ["gwf.hds"]


def test_gwe_fmi_packagedata_dump():
    """gwe.Fmi packagedata writes flowtype and FILEIN fname tokens."""
    from flopy4.mf6.codec.writer import dumps
    from flopy4.mf6.converter.egress.unstructure import unstructure_component
    from flopy4.mf6.gwe.fmi import Fmi

    fmi = Fmi(
        packagedata={
            "flowtype": np.array(["HEAD"]),
            "fname": np.array(["gwf.hds"]),
        }
    )
    text = dumps(unstructure_component(fmi))
    assert "BEGIN PACKAGEDATA" in text
    assert "HEAD FILEIN gwf.hds" in text


# ---------------------------------------------------------------------------
# HPC — partitions block (simple 2-column, no prefix)
# ---------------------------------------------------------------------------


def test_hpc_partitions_dump():
    """Hpc partitions block writes mname and mrank columns."""
    from flopy4.mf6.codec.writer import dumps
    from flopy4.mf6.converter.egress.unstructure import unstructure_component
    from flopy4.mf6.utl.hpc import Hpc

    hpc = Hpc(
        partitions={
            "mname": np.array(["model1", "model2"]),
            "mrank": np.array([0, 1], dtype=np.int64),
        }
    )
    text = dumps(unstructure_component(hpc))
    assert "BEGIN PARTITIONS" in text
    assert "END PARTITIONS" in text
    assert "model1" in text
    assert "model2" in text
    assert text.index("model1") < text.index("model2")


def test_hpc_partitions_roundtrip():
    """Hpc partitions survive a dump→load→structure_component cycle."""
    from flopy4.mf6.codec.writer import dumps
    from flopy4.mf6.converter.egress.unstructure import unstructure_component
    from flopy4.mf6.converter.ingress.structure import structure_component
    from flopy4.mf6.utl.hpc import Hpc

    hpc = Hpc(
        partitions={
            "mname": np.array(["model1", "model2"]),
            "mrank": np.array([0, 1], dtype=np.int64),
        }
    )
    text = dumps(unstructure_component(hpc))
    raw = loads(text)
    hpc2 = structure_component(raw, Hpc)
    parts = hpc2.partitions
    assert [r.mname for r in parts] == ["model1", "model2"]
    assert [r.mrank for r in parts] == [0, 1]


# ---------------------------------------------------------------------------
# GWT-LKT / GWE-LKE — lake transport/energy packages with coupled nlakes dim
# ---------------------------------------------------------------------------


def _lkt_period_blocks(lkt):
    from flopy4.mf6.converter.egress.unstructure import unstructure_component

    blocks = unstructure_component(lkt)
    return {k: v for k, v in blocks.items() if k.startswith("period")}


def test_lkt_period_keywords():
    """LKT period rows: ifno KEYWORD value (STATUS and CONCENTRATION)."""
    from flopy4.mf6.gwt.lkt import Lkt

    lkt = Lkt(
        stress_period_data={
            0: [
                (0, "STATUS", "ACTIVE"),
                (1, "STATUS", "CONSTANT"),
                (0, "CONCENTRATION", 10.0),
                (1, "CONCENTRATION", 20.0),
            ]
        }
    )
    pb = _lkt_period_blocks(lkt)
    rows = pb["period 1"]["stress_period_data"]
    assert (1, "STATUS", "ACTIVE") in rows  # emitted 1-based
    assert (2, "STATUS", "CONSTANT") in rows
    assert (1, "CONCENTRATION", 10.0) in rows
    assert (2, "CONCENTRATION", 20.0) in rows


def test_lkt_period_dumps():
    """LKT period block is written in the expected MF6 format."""
    from flopy4.mf6.converter.egress.unstructure import unstructure_component
    from flopy4.mf6.gwt.lkt import Lkt

    lkt = Lkt(
        stress_period_data={
            0: [
                (0, "STATUS", "ACTIVE"),
                (1, "STATUS", "CONSTANT"),
                (0, "CONCENTRATION", 10.0),
            ]
        }
    )
    text = dumps(unstructure_component(lkt))
    assert "BEGIN PERIOD 1" in text
    assert "1 STATUS ACTIVE" in text
    assert "2 STATUS CONSTANT" in text
    assert "1 CONCENTRATION 10.0" in text
    assert not any("CONCENTRATION" in line and "2 " in line for line in text.splitlines())


def test_lkt_period_roundtrip():
    """LKT period data round-trips through dump→load→structure."""
    from flopy4.mf6.converter.egress.unstructure import unstructure_component
    from flopy4.mf6.converter.ingress.structure import structure_component
    from flopy4.mf6.gwt.lkt import Lkt

    lkt = Lkt(
        stress_period_data={
            0: [
                (0, "STATUS", "ACTIVE"),
                (1, "STATUS", "CONSTANT"),
                (0, "CONCENTRATION", 10.0),
            ],
            1: [
                (0, "STATUS", "INACTIVE"),
            ],
        }
    )
    text = dumps(unstructure_component(lkt))
    raw = loads(text)
    lkt2 = structure_component(raw, Lkt)

    spd = lkt2.stress_period_data
    assert spd is not None
    assert set(spd.keys()) == {0, 1}

    p0 = spd[0]
    assert len(p0) == 3
    assert p0[0].ifno == 0 and isinstance(p0[0].laksetting, Lkt.Status)
    assert p0[0].laksetting.status == "ACTIVE"
    assert p0[1].ifno == 1 and isinstance(p0[1].laksetting, Lkt.Status)
    assert p0[1].laksetting.status == "CONSTANT"
    assert p0[2].ifno == 0 and isinstance(p0[2].laksetting, Lkt.Concentration)
    assert float(p0[2].laksetting.concentration) == pytest.approx(10.0)

    p1 = spd[1]
    assert len(p1) == 1
    assert p1[0].ifno == 0 and isinstance(p1[0].laksetting, Lkt.Status)
    assert p1[0].laksetting.status == "INACTIVE"


def test_lkt_packagedata_roundtrip():
    """LKT packagedata survives a dump→load→structure_component cycle."""
    from flopy4.mf6.converter.egress.unstructure import unstructure_component
    from flopy4.mf6.converter.ingress.structure import structure_component
    from flopy4.mf6.gwt.lkt import Lkt

    lkt = Lkt(
        boundnames=True,
        packagedata={
            "ifno": np.array([0, 1]),
            "strt": np.array([1.0, 2.0]),
            "boundname": np.array(["lake_a", "lake_b"], dtype=object),
        },
    )
    text = dumps(unstructure_component(lkt))
    raw = loads(text)
    lkt2 = structure_component(raw, Lkt)

    pd = lkt2.packagedata
    assert len(pd) == 2
    assert [r.strt for r in pd] == [1.0, 2.0]
    assert [r.boundname for r in pd] == ["lake_a", "lake_b"]


def _lke_period_blocks(lke):
    from flopy4.mf6.converter.egress.unstructure import unstructure_component

    blocks = unstructure_component(lke)
    return {k: v for k, v in blocks.items() if k.startswith("period")}


def test_lke_period_keywords():
    """LKE period rows: lakeno KEYWORD value (STATUS and TEMPERATURE)."""
    from flopy4.mf6.gwe.lke import Lke

    lke = Lke(
        stress_period_data={
            0: [
                (0, "STATUS", "ACTIVE"),
                (1, "STATUS", "CONSTANT"),
                (0, "TEMPERATURE", 15.0),
                (1, "TEMPERATURE", 20.0),
            ]
        }
    )
    pb = _lke_period_blocks(lke)
    rows = pb["period 1"]["stress_period_data"]
    assert (1, "STATUS", "ACTIVE") in rows  # emitted 1-based
    assert (2, "STATUS", "CONSTANT") in rows
    assert (1, "TEMPERATURE", 15.0) in rows
    assert (2, "TEMPERATURE", 20.0) in rows


def test_lke_period_dumps():
    """LKE period block is written in the expected MF6 format."""
    from flopy4.mf6.converter.egress.unstructure import unstructure_component
    from flopy4.mf6.gwe.lke import Lke

    lke = Lke(
        stress_period_data={
            0: [
                (0, "TEMPERATURE", 18.5),
            ]
        }
    )
    text = dumps(unstructure_component(lke))
    assert "BEGIN PERIOD 1" in text
    assert "1 TEMPERATURE 18.5" in text


def test_lke_period_roundtrip():
    """LKE period data round-trips through dump→load→structure."""
    from flopy4.mf6.converter.egress.unstructure import unstructure_component
    from flopy4.mf6.converter.ingress.structure import structure_component
    from flopy4.mf6.gwe.lke import Lke

    lke = Lke(
        stress_period_data={
            0: [
                (0, "STATUS", "ACTIVE"),
                (1, "STATUS", "CONSTANT"),
                (0, "TEMPERATURE", 18.5),
            ],
            1: [
                (0, "STATUS", "INACTIVE"),
            ],
        }
    )
    text = dumps(unstructure_component(lke))
    raw = loads(text)
    lke2 = structure_component(raw, Lke)

    spd = lke2.stress_period_data
    assert spd is not None
    assert set(spd.keys()) == {0, 1}

    p0 = spd[0]
    assert len(p0) == 3
    assert p0[0].lakeno == 0 and isinstance(p0[0].laksetting, Lke.Status)
    assert p0[0].laksetting.status == "ACTIVE"
    assert p0[1].lakeno == 1 and isinstance(p0[1].laksetting, Lke.Status)
    assert p0[1].laksetting.status == "CONSTANT"
    assert p0[2].lakeno == 0 and isinstance(p0[2].laksetting, Lke.Temperature)
    assert float(p0[2].laksetting.temperature) == pytest.approx(18.5)

    p1 = spd[1]
    assert len(p1) == 1
    assert p1[0].lakeno == 0 and isinstance(p1[0].laksetting, Lke.Status)
    assert p1[0].laksetting.status == "INACTIVE"


def test_lke_packagedata_roundtrip():
    """LKE packagedata survives a dump→load→structure_component cycle."""
    from flopy4.mf6.converter.egress.unstructure import unstructure_component
    from flopy4.mf6.converter.ingress.structure import structure_component
    from flopy4.mf6.gwe.lke import Lke

    lke = Lke(
        boundnames=True,
        packagedata={
            "lakeno": np.array([0, 1]),
            "strt": np.array([12.0, 14.0]),
            "ktf": np.array([0.6, 0.6]),
            "rbthcnd": np.array([0.1, 0.1]),
            "boundname": np.array(["lakeA", "lakeB"], dtype=object),
        },
    )
    text = dumps(unstructure_component(lke))
    raw = loads(text)
    lke2 = structure_component(raw, Lke)

    pd = lke2.packagedata
    assert len(pd) == 2
    assert [r.strt for r in pd] == [12.0, 14.0]
    assert [r.ktf for r in pd] == [0.6, 0.6]
    assert [r.boundname for r in pd] == ["lakeA", "lakeB"]


def test_lke_packagedata_double_aux_roundtrip():
    """LKE packagedata with two aux variables round-trips through dump→load→structure."""
    from flopy4.mf6.codec.writer import dumps
    from flopy4.mf6.converter.egress.unstructure import unstructure_component
    from flopy4.mf6.converter.ingress.structure import structure_component
    from flopy4.mf6.gwe.lke import Lke

    lke = Lke(
        auxiliary=["aux1", "aux2"],
        boundnames=True,
        packagedata={
            "lakeno": np.array([0, 1]),
            "strt": np.array([12.0, 14.0]),
            "ktf": np.array([0.6, 0.7]),
            "rbthcnd": np.array([0.1, 0.2]),
            "aux": [(10.0, 20.0), (30.0, 40.0)],
            "boundname": np.array(["lakeA", "lakeB"], dtype=object),
        },
    )

    text = dumps(unstructure_component(lke))

    assert "10" in text
    assert "20" in text
    assert "lakeA" in text
    assert "lakeB" in text
    # aux values must precede boundnames in each emitted row
    assert text.index("lakeA") > text.index("10")

    raw = loads(text)
    lke2 = structure_component(raw, Lke)

    pd = lke2.packagedata
    assert len(pd) == 2
    assert float(pd[0].aux[0]) == pytest.approx(10.0)
    assert float(pd[0].aux[1]) == pytest.approx(20.0)
    assert float(pd[1].aux[0]) == pytest.approx(30.0)
    assert float(pd[1].aux[1]) == pytest.approx(40.0)
    assert [r.boundname for r in pd] == ["lakeA", "lakeB"]


# ---------------------------------------------------------------------------
# Period block roundtrip — CHD / WEL / DRN
# ---------------------------------------------------------------------------


def test_chd_period_roundtrip():
    """structure_component reconstructs CHD head values from loads(dumps(...))."""
    from flopy4.mf6.converter.egress.unstructure import unstructure_component
    from flopy4.mf6.converter.ingress.structure import structure_component
    from flopy4.mf6.gwf import Chd

    chd = Chd(
        stress_period_data={
            0: [((0, 0, 0), 10.0), ((0, 9, 9), 0.0)],
        }
    )

    text = dumps(unstructure_component(chd))
    raw = loads(text)
    chd2 = structure_component(raw, Chd)

    spd = chd2.stress_period_data
    assert spd is not None and 0 in spd
    rows = spd[0]
    head_by_cellid = {tuple(rows[i].cellid): float(rows[i].head) for i in range(len(rows))}
    assert head_by_cellid[(0, 0, 0)] == pytest.approx(10.0)
    assert head_by_cellid[(0, 9, 9)] == pytest.approx(0.0)


def test_chd_period_multi_stress_period_roundtrip():
    """CHD with two stress periods reconstructs correctly."""
    from flopy4.mf6.converter.egress.unstructure import unstructure_component
    from flopy4.mf6.converter.ingress.structure import structure_component
    from flopy4.mf6.gwf import Chd

    chd = Chd(
        stress_period_data={
            0: [((0, 0, 0), 10.0), ((0, 4, 4), 5.0)],
            1: [((0, 0, 0), 8.0), ((0, 4, 4), 3.0)],
        }
    )

    text = dumps(unstructure_component(chd))
    raw = loads(text)
    chd2 = structure_component(raw, Chd)

    spd = chd2.stress_period_data
    assert spd is not None
    for kper, expected in {
        0: {(0, 0, 0): 10.0, (0, 4, 4): 5.0},
        1: {(0, 0, 0): 8.0, (0, 4, 4): 3.0},
    }.items():
        rows = spd[kper]
        actual = {tuple(rows[i].cellid): float(rows[i].head) for i in range(len(rows))}
        for cellid, val in expected.items():
            assert actual[cellid] == pytest.approx(val)


def _write_flopy3_binary_chd(tmp_path, aux):
    """A real flopy3-generated OPEN/CLOSE (BINARY) period-block file, for
    an honest round-trip against independently-produced bytes (not a
    hand-crafted byte string)."""
    import flopy

    sim = flopy.mf6.MFSimulation(sim_name="m", sim_ws=str(tmp_path), exe_name="mf6")
    flopy.mf6.ModflowTdis(sim, nper=1, perioddata=[(1.0, 1, 1.0)])
    flopy.mf6.ModflowIms(sim)
    gwf = flopy.mf6.ModflowGwf(sim, modelname="m", save_flows=True)
    flopy.mf6.ModflowGwfdis(gwf, nlay=1, nrow=2, ncol=2, top=1.0, botm=0.0)
    flopy.mf6.ModflowGwfic(gwf, strt=0.0)
    flopy.mf6.ModflowGwfnpf(gwf, k=1.0)
    data = (
        [((0, 0, 0), 1.0, 5.0), ((0, 1, 1), 2.0, 6.0)]
        if aux
        else [((0, 0, 0), 1.0), ((0, 1, 1), 2.0)]
    )
    flopy.mf6.ModflowGwfchd(
        gwf,
        auxiliary=["conc"] if aux else None,
        stress_period_data={0: {"filename": "m.chd.bin", "binary": True, "data": data}},
        filename="m.chd",
    )
    sim.write_simulation()
    return tmp_path / "m.chd"


def test_structure_component_reads_binary_period_rows_without_aux(tmp_path):
    """The common case (no AUXILIARY option) -- the aux field's dimension
    never resolves, which must not reject the whole row layout."""
    from flopy4.mf6.converter.ingress.structure import structure_component
    from flopy4.mf6.gwf import Chd

    path = _write_flopy3_binary_chd(tmp_path, aux=False)
    raw = loads(path.read_text(errors="ignore"))
    context = LoadContext(workspace=tmp_path, dims={"nlay": 1, "nrow": 2, "ncol": 2})
    chd = structure_component(raw, Chd, context=context)

    rows = chd.stress_period_data[0]
    assert len(rows) == 2
    assert tuple(rows[0].cellid) == (0, 0, 0)
    assert rows[0].head == pytest.approx(1.0)
    assert tuple(rows[1].cellid) == (0, 1, 1)
    assert rows[1].head == pytest.approx(2.0)


def test_structure_component_reads_binary_period_rows_with_aux(tmp_path):
    from flopy4.mf6.converter.ingress.structure import structure_component
    from flopy4.mf6.gwf import Chd

    path = _write_flopy3_binary_chd(tmp_path, aux=True)
    text = path.read_text(errors="ignore")
    assert "BINARY" in text.upper(), "flopy3 didn't write OPEN/CLOSE (BINARY)"

    raw = loads(text)
    context = LoadContext(workspace=tmp_path, dims={"nlay": 1, "nrow": 2, "ncol": 2})
    chd = structure_component(raw, Chd, context=context)

    rows = chd.stress_period_data[0]
    assert len(rows) == 2
    assert tuple(rows[0].cellid) == (0, 0, 0)
    assert rows[0].head == pytest.approx(1.0)
    assert rows[0].aux == (pytest.approx(5.0),)
    assert tuple(rows[1].cellid) == (0, 1, 1)
    assert rows[1].head == pytest.approx(2.0)
    assert rows[1].aux == (pytest.approx(6.0),)


def test_binary_list_row_spec_rejects_complex_layout():
    from flopy4.mf6.converter.ingress.structure import _binary_list_row_spec
    from flopy4.mf6.gwf import Maw

    context = LoadContext(dims={"nlay": 1, "nrow": 1, "ncol": 1})
    # MAW's stress_period_data row has a union field (mawsetting) --
    # not representable in MF6's fixed-width binary list format
    assert _binary_list_row_spec(Maw.StressPeriodData, context, {}) is None


def test_binary_list_row_spec_simple_chd():
    from flopy4.mf6.converter.ingress.structure import _binary_list_row_spec
    from flopy4.mf6.gwf import Chd

    context = LoadContext(dims={"nlay": 1, "nrow": 1, "ncol": 1})
    # cellid (3 ints), head (1 double), aux (1 double, from sizes)
    assert _binary_list_row_spec(Chd.StressPeriodData, context, {"auxiliary": 1}) == [
        ("<i4", 3),
        ("<f8", 1),
        ("<f8", 1),
    ]
    # no AUXILIARY given at all -- aux contributes nothing, not an unsupported layout
    assert _binary_list_row_spec(Chd.StressPeriodData, context, {}) == [
        ("<i4", 3),
        ("<f8", 1),
    ]


def test_binary_list_row_spec_when_gated_field():
    from flopy4.mf6.converter.ingress.structure import _binary_list_row_spec
    from flopy4.mf6.gwf import Evt

    context = LoadContext(dims={"nlay": 1, "nrow": 1, "ncol": 1})
    # cellid (3) + surface, rate, depth (1 each); pxdp/petm (nseg-1=0) and
    # aux (no AUXILIARY) contribute nothing; petm0 only when its option is on
    assert _binary_list_row_spec(Evt.StressPeriodData, context, {"nseg-1": 0}) == [
        ("<i4", 3),
        ("<f8", 1),
        ("<f8", 1),
        ("<f8", 1),
    ]
    assert _binary_list_row_spec(
        Evt.StressPeriodData, context, {"nseg-1": 0}, frozenset({"surf_rate_specified"})
    ) == [
        ("<i4", 3),
        ("<f8", 1),
        ("<f8", 1),
        ("<f8", 1),
        ("<f8", 1),
    ]


def test_binary_list_row_spec_two_cellids_and_an_integer_field():
    """GWFGWF's Exchangedata: two cellid fields (one per connected model)
    and a plain integer field (ihc) ahead of the double fields -- not
    just "cellid ints then all doubles"."""
    from flopy4.mf6.converter.ingress.structure import _binary_list_row_spec
    from flopy4.mf6.exg.gwfgwf import Gwfgwf
    from flopy4.mf6.gwf import Dis, Gwf

    model1 = Gwf(name="m1", dis=Dis(nlay=1, nrow=1, ncol=1))
    model2 = Gwf(name="m2", dis=Dis(nlay=1, nrow=1, ncol=1))
    context = LoadContext(models=(model1, model2))
    assert _binary_list_row_spec(Gwfgwf.Exchangedata, context, {}) == [
        ("<i4", 3),  # cellidm1 (model 1's DIS)
        ("<i4", 3),  # cellidm2 (model 2's DIS)
        ("<i4", 1),  # ihc
        ("<f8", 1),  # cl1
        ("<f8", 1),  # cl2
        ("<f8", 1),  # hwva
    ]


def test_binary_list_row_spec_rejects_boundnames():
    """With BOUNDNAMES on, the row has a text column, which MF6's binary
    list reader stops on."""
    from flopy4.mf6.converter.ingress.structure import _binary_list_row_spec
    from flopy4.mf6.gwf import Chd

    context = LoadContext(dims={"nlay": 1, "nrow": 1, "ncol": 1})
    assert (
        _binary_list_row_spec(Chd.StressPeriodData, context, {}, frozenset({"boundnames"})) is None
    )


def test_read_binary_list_file_drops_partial_row(tmp_path):
    from flopy4.mf6.external import read_binary_list_file

    spec = [("<i4", 3), ("<f8", 1)]
    dtype = np.dtype([("cellid", "<i4", (3,)), ("head", "<f8")])
    records = np.array([((1, 1, 1), 1.0), ((1, 1, 2), 2.0)], dtype=dtype)
    path = tmp_path / "chd.bin"
    path.write_bytes(records.tobytes() + b"\x00" * 5)

    assert read_binary_list_file(path, spec) == [[1, 1, 1, 1.0], [1, 1, 2, 2.0]]


def test_wel_period_roundtrip():
    """structure_component reconstructs WEL q values from loads(dumps(...))."""
    from flopy4.mf6.converter.egress.unstructure import unstructure_component
    from flopy4.mf6.converter.ingress.structure import structure_component
    from flopy4.mf6.gwf import Wel

    wel = Wel(
        stress_period_data={
            0: [((0, 1, 2), -75.0), ((1, 3, 4), -25.0)],
        }
    )

    text = dumps(unstructure_component(wel))
    raw = loads(text)
    wel2 = structure_component(raw, Wel)

    spd = wel2.stress_period_data
    assert spd is not None and 0 in spd
    rows = spd[0]
    q_by_cellid = {tuple(rows[i].cellid): float(rows[i].q) for i in range(len(rows))}
    assert q_by_cellid[(0, 1, 2)] == pytest.approx(-75.0)
    assert q_by_cellid[(1, 3, 4)] == pytest.approx(-25.0)


def test_drn_period_roundtrip():
    """structure_component reconstructs DRN elev+cond values."""
    from flopy4.mf6.converter.egress.unstructure import unstructure_component
    from flopy4.mf6.converter.ingress.structure import structure_component
    from flopy4.mf6.gwf import Drn

    drn = Drn(
        stress_period_data={
            0: [((0, 2, 2), 5.0, 1.0)],
        }
    )

    text = dumps(unstructure_component(drn))
    raw = loads(text)
    drn2 = structure_component(raw, Drn)

    spd = drn2.stress_period_data
    assert spd is not None and 0 in spd
    rows = spd[0]
    assert tuple(rows[0].cellid) == (0, 2, 2)
    assert float(rows[0].elev) == pytest.approx(5.0)
    assert float(rows[0].cond) == pytest.approx(1.0)


def test_wel_period_aux_ingress_from_file():
    """structure_component reconstructs WEL aux from a raw MF6 input string."""
    from flopy4.mf6.converter.ingress.structure import structure_component
    from flopy4.mf6.gwf import Wel

    text = """
BEGIN options
  AUXILIARY well_id
  PRINT_INPUT
END options
BEGIN period 1
  1 2 3 -75.000000000e+00 1.000000000e+00
END period 1
"""
    raw = loads(text)
    wel = structure_component(raw, Wel)

    spd = wel.stress_period_data
    assert spd is not None and 0 in spd
    rows = spd[0]
    assert tuple(rows[0].cellid) == (0, 1, 2)
    assert float(rows[0].q) == pytest.approx(-75.0)
    assert float(rows[0].aux[0]) == pytest.approx(1.0)


def test_wel_period_double_aux_ingress_from_file():
    """structure_component reconstructs WEL with two aux variables from a raw MF6 input string."""
    from flopy4.mf6.converter.ingress.structure import structure_component
    from flopy4.mf6.gwf import Wel

    text = """
BEGIN options
  AUXILIARY well_id temp
  PRINT_INPUT
END options
BEGIN period 1
  1 2 3 -75.000000000e+00 1.000000000e+00 2.500000000e+01
END period 1
"""
    raw = loads(text)
    wel = structure_component(raw, Wel)

    spd = wel.stress_period_data
    assert spd is not None and 0 in spd
    rows = spd[0]
    assert tuple(rows[0].cellid) == (0, 1, 2)
    assert float(rows[0].q) == pytest.approx(-75.0)
    assert float(rows[0].aux[0]) == pytest.approx(1.0)
    assert float(rows[0].aux[1]) == pytest.approx(25.0)


# ---------------------------------------------------------------------------
# Period-block aux for GWT/GWE transport and GWF array-recharge packages
# ---------------------------------------------------------------------------


def test_cnc_period_aux_roundtrip():
    """GWT CNC: conc + aux round-trip through dumps/loads/structure_component."""
    from flopy4.mf6.converter.egress.unstructure import unstructure_component
    from flopy4.mf6.converter.ingress.structure import structure_component
    from flopy4.mf6.gwt.cnc import Cnc

    cnc = Cnc(
        auxiliary=["tracer_id"],
        stress_period_data={0: [((0, 0, 2), 35.0, 99.0)]},
    )

    text = dumps(unstructure_component(cnc))
    assert "35" in text
    assert "99" in text

    raw = loads(text)
    cnc2 = structure_component(raw, Cnc)

    spd = cnc2.stress_period_data
    assert spd is not None and 0 in spd
    rows = spd[0]
    assert tuple(rows[0].cellid) == (0, 0, 2)
    assert float(rows[0].conc) == pytest.approx(35.0)
    assert float(rows[0].aux[0]) == pytest.approx(99.0)


def test_src_period_aux_roundtrip():
    """GWT SRC: smassrate + aux round-trip through dumps/loads/structure_component."""
    from flopy4.mf6.converter.egress.unstructure import unstructure_component
    from flopy4.mf6.converter.ingress.structure import structure_component
    from flopy4.mf6.gwt.src import Src

    src = Src(
        auxiliary=["src_id"],
        stress_period_data={0: [((0, 0, 3), 0.5, 7.0)]},
    )

    text = dumps(unstructure_component(src))
    assert "0.5" in text
    assert "7" in text

    raw = loads(text)
    src2 = structure_component(raw, Src)

    spd = src2.stress_period_data
    assert spd is not None and 0 in spd
    rows = spd[0]
    assert tuple(rows[0].cellid) == (0, 0, 3)
    assert float(rows[0].smassrate) == pytest.approx(0.5)
    assert float(rows[0].aux[0]) == pytest.approx(7.0)


def test_ctp_period_aux_roundtrip():
    """GWE CTP: temp + aux round-trip through dumps/loads/structure_component."""
    from flopy4.mf6.converter.egress.unstructure import unstructure_component
    from flopy4.mf6.converter.ingress.structure import structure_component
    from flopy4.mf6.gwe.ctp import Ctp

    ctp = Ctp(
        auxiliary=["zone"],
        stress_period_data={0: [((0, 0, 1), 20.0, 3.0)]},
    )

    text = dumps(unstructure_component(ctp))
    assert "20" in text
    assert "3" in text

    raw = loads(text)
    ctp2 = structure_component(raw, Ctp)

    spd = ctp2.stress_period_data
    assert spd is not None and 0 in spd
    rows = spd[0]
    assert tuple(rows[0].cellid) == (0, 0, 1)
    assert float(rows[0].temp) == pytest.approx(20.0)
    assert float(rows[0].aux[0]) == pytest.approx(3.0)


def test_esl_period_aux_roundtrip():
    """GWE ESL: senerrate + aux round-trip through dumps/loads/structure_component."""
    from flopy4.mf6.converter.egress.unstructure import unstructure_component
    from flopy4.mf6.converter.ingress.structure import structure_component
    from flopy4.mf6.gwe.esl import Esl

    esl = Esl(
        auxiliary=["esl_id"],
        stress_period_data={0: [((0, 0, 4), 1.25, 55.0)]},
    )

    text = dumps(unstructure_component(esl))
    assert "1.25" in text
    assert "55" in text

    raw = loads(text)
    esl2 = structure_component(raw, Esl)

    spd = esl2.stress_period_data
    assert spd is not None and 0 in spd
    rows = spd[0]
    assert tuple(rows[0].cellid) == (0, 0, 4)
    assert float(rows[0].senerrate) == pytest.approx(1.25)
    assert float(rows[0].aux[0]) == pytest.approx(55.0)


def test_rch_period_aux_roundtrip():
    """GWF RCH: recharge + aux round-trip through dumps/loads/structure_component."""
    from flopy4.mf6.converter.egress.unstructure import unstructure_component
    from flopy4.mf6.converter.ingress.structure import structure_component
    from flopy4.mf6.gwf.rch import Rch

    rch = Rch(
        auxiliary=["rch_id"],
        stress_period_data={0: [((0, 0, 0), 0.001, 42.0)]},
    )

    text = dumps(unstructure_component(rch))
    assert "0.001" in text
    assert "42" in text

    raw = loads(text)
    rch2 = structure_component(raw, Rch)

    spd = rch2.stress_period_data
    assert spd is not None and 0 in spd
    rows = spd[0]
    assert tuple(rows[0].cellid) == (0, 0, 0)
    assert float(rows[0].recharge) == pytest.approx(0.001)
    assert float(rows[0].aux[0]) == pytest.approx(42.0)


# ---------------------------------------------------------------------------
# G/A variant aux — RCHA and CHDG with auxiliary period arrays
# ---------------------------------------------------------------------------


def test_rcha_period_aux_dump():
    """RCHA aux array is written as a named readarray block per variable."""
    from flopy4.mf6.gwf import Dis, Gwf, Rcha

    nlay = 1
    nrow = 3
    ncol = 3
    ncpl = nrow * ncol

    dis = Dis(nlay=nlay, nrow=nrow, ncol=ncol)
    gwf = Gwf(dis=dis)

    recharge = np.full(ncpl, FILL_DNODATA, dtype=float)
    recharge[4] = 1.0e-3
    aux = np.full(ncpl, FILL_DNODATA, dtype=float)
    aux[4] = 7.0

    rch = Rcha(
        parent=gwf,
        auxiliary=["tracer"],
        recharge=np.expand_dims(recharge, axis=0),
        aux={"tracer": np.expand_dims(aux, axis=0)},  # name -> (nper, ncpl)
        dims={"nper": 1, "naux": 1},
    )

    dumped = dumps(COMPONENT_CONVERTER.unstructure(rch))
    print("RCHA aux dump:")
    print(dumped)

    assert "READASARRAYS" in dumped.upper()
    assert "AUXILIARY TRACER" in dumped.upper()
    assert "BEGIN PERIOD 1" in dumped.upper()
    assert "RECHARGE" in dumped.upper()
    assert "TRACER" in dumped.upper()

    # aux variable block appears under its name, not as "aux"
    period_section = dumped.split("BEGIN PERIOD 1")[1].split("END PERIOD 1")[0]
    assert "tracer" in period_section.lower()
    assert " aux " not in period_section.lower()


def test_chdg_period_aux_dump():
    """CHDG aux array is written as a named readarray block per variable."""
    from flopy4.mf6.gwf import Chdg, Dis, Gwf

    nlay = 1
    nrow = 3
    ncol = 3
    ncpl = nrow * ncol

    dis = Dis(nlay=nlay, nrow=nrow, ncol=ncol)
    gwf = Gwf(dis=dis)

    head = np.full(ncpl, FILL_DNODATA, dtype=float)
    head[0] = 1.0
    aux = np.full(ncpl, FILL_DNODATA, dtype=float)
    aux[0] = 99.0

    chd = Chdg(
        parent=gwf,
        auxiliary=["well_id"],
        head=np.expand_dims(head, axis=0),
        aux={"well_id": np.expand_dims(aux, axis=0)},
        dims={"nper": 1, "naux": 1},
    )

    dumped = dumps(COMPONENT_CONVERTER.unstructure(chd))
    print("CHDG aux dump:")
    print(dumped)

    assert "READARRAYGRID" in dumped.upper()
    assert "AUXILIARY WELL_ID" in dumped.upper()
    assert "BEGIN PERIOD 1" in dumped.upper()
    assert "WELL_ID" in dumped.upper()

    period_section = dumped.split("BEGIN PERIOD 1")[1].split("END PERIOD 1")[0]
    assert "well_id" in period_section.lower()
    assert " aux " not in period_section.lower()


def test_rcha_period_double_aux_dump():
    """RCHA with two aux variables emits two named readarray blocks."""
    from flopy4.mf6.gwf import Dis, Gwf, Rcha

    nlay = 1
    nrow = 2
    ncol = 2
    ncpl = nrow * ncol

    dis = Dis(nlay=nlay, nrow=nrow, ncol=ncol)
    gwf = Gwf(dis=dis)

    recharge = np.zeros(ncpl, dtype=float)
    recharge[0] = 1.0e-4
    aux = np.zeros((ncpl, 2), dtype=float)
    aux[0, 0] = 5.0
    aux[0, 1] = 10.0

    rch = Rcha(
        parent=gwf,
        auxiliary=["tracer_a", "tracer_b"],
        recharge=np.expand_dims(recharge, axis=0),
        aux={"tracer_a": aux[None, :, 0], "tracer_b": aux[None, :, 1]},
        dims={"nper": 1, "naux": 2},
    )

    dumped = dumps(COMPONENT_CONVERTER.unstructure(rch))
    print("RCHA double aux dump:")
    print(dumped)

    assert "TRACER_A" in dumped.upper()
    assert "TRACER_B" in dumped.upper()

    period_section = dumped.split("BEGIN PERIOD 1")[1].split("END PERIOD 1")[0]
    assert "tracer_a" in period_section.lower()
    assert "tracer_b" in period_section.lower()


def test_rcha_period_aux_roundtrip():
    from flopy4.mf6.converter.egress.unstructure import unstructure_component
    from flopy4.mf6.converter.ingress.structure import structure_component
    from flopy4.mf6.gwf import Rcha

    rch = Rcha(
        auxiliary=["conc", "temp"],
        recharge=np.full((2, 4), 1e-3),
        aux={"conc": np.full((2, 4), 10.0), "temp": np.array([[15.0] * 4, [FILL_DNODATA] * 4])},
    )
    text = dumps(unstructure_component(rch))
    assert "TEMP" not in text.split("BEGIN PERIOD 2")[1]
    rch2 = structure_component(loads(text), Rcha, context=LoadContext(dims={"nlay": 1, "nodes": 4}))
    # temp's all-DNODATA period 2 isn't given: aux[kper][name]
    assert {k: sorted(v) for k, v in rch2.aux.items()} == {0: ["conc", "temp"], 1: ["conc"]}
    for kper, arrays in rch.aux.items():
        for name, arr in arrays.items():
            np.testing.assert_array_equal(rch2.aux[kper][name], arr)


def test_rcha_period_aux_unknown_name():
    from flopy4.mf6.gwf import Rcha

    with pytest.raises(ValueError, match=r"\['tmp'\] not in auxiliary"):
        Rcha(auxiliary=["conc"], aux={"tmp": np.zeros((1, 4))})


def test_evt_period_aux_roundtrip():
    """EVT aux column round-trips through dumps/loads/structure_component.

    EVT is list-based: aux is a trailing inline column in each period row.
    Construct using the dict-row API to avoid positional ambiguity with
    optional columns (pxdp/petm/petm0).
    """
    from flopy4.mf6.converter.egress.unstructure import unstructure_component
    from flopy4.mf6.converter.ingress.structure import structure_component
    from flopy4.mf6.gwf import Evt

    nlay = 1
    nrow = 3
    ncol = 3

    evt = Evt(
        auxiliary=["et_zone"],
        stress_period_data={
            0: [
                {
                    "cellid": (0, 1, 1),
                    "surface": 10.0,
                    "rate": 1.5e-3,
                    "depth": 2.0,
                    "aux": (3.14,),
                },
            ]
        },
    )

    text = dumps(unstructure_component(evt))
    assert "AUXILIARY ET_ZONE" in text.upper()
    assert "3.14" in text

    raw = loads(text)
    evt2 = structure_component(raw, Evt)

    spd = evt2.stress_period_data
    assert spd is not None
    assert 0 in spd
    arr = spd[0]
    assert hasattr(arr[0], "surface")
    assert float(arr[0].surface) == pytest.approx(10.0)
    assert float(arr[0].aux[0]) == pytest.approx(3.14)


# ---------------------------------------------------------------------------
# SPC / TVK / TVS — options-only packages with path(inout="filein")
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "text, expected",
    [
        ("1970-01-01T00:00:00", "1970-01-01T00:00:00"),
        ("1997-01-01", "1997-01-01"),
        ("1997", "1997"),
    ],
)
def test_tdis_start_date_time_is_str(text, expected):
    from flopy4.mf6.converter.ingress.structure import structure_component
    from flopy4.mf6.tdis import Tdis

    raw = loads(
        f"BEGIN OPTIONS\n  START_DATE_TIME {text}\nEND OPTIONS\n"
        "BEGIN DIMENSIONS\n  NPER 1\nEND DIMENSIONS\n"
        "BEGIN PERIODDATA\n  1.0 1 1.0\nEND PERIODDATA\n"
    )
    tdis = structure_component(raw, Tdis)
    assert isinstance(tdis.start_date_time, str)
    assert tdis.start_date_time == expected


def test_bang_comment_and_block_keyword_remarks():
    """`!` starts a comment, like `#`, and begin/end after a line's first
    token are data (a remark), not a block boundary."""
    from flopy4.mf6.codec.reader import loads

    raw = loads("BEGIN TIMESERIES\n! time rate\n0.0 1.0 begin SP 1\n1.0 2.0 end\nEND TIMESERIES\n")
    rows = [r for r in raw["TIMESERIES"] if r]
    assert rows == [["0.0", "1.0", "begin", "SP", "1"], ["1.0", "2.0", "end"]]


@pytest.mark.parametrize(
    "line,single,multi", [("SFAC 1.5", 1.5, None), ("SFACS 2.0 3.0", None, (2.0, 3.0))]
)
def test_ts_sfac_load(tmp_path, line, single, multi):
    """SFAC and SFACS load into their own records, and a loaded Ts has
    no name, not one from its NAMES row."""
    from flopy4.mf6.utl.ts import Ts

    path = tmp_path / "a.ts"
    path.write_text(
        f"BEGIN ATTRIBUTES\n  NAMES a b\n  METHODS linear linear\n  {line}\nEND ATTRIBUTES\n"
        "BEGIN TIMESERIES\n  0.0 1.0 2.0\nEND TIMESERIES\n"
    )
    ts = Ts.load(path)
    assert ts.name is None
    assert (ts.sfacrecord_single.sfacval if ts.sfacrecord_single else None) == single
    assert (ts.sfac.sfacval if ts.sfac else None) == multi


@pytest.mark.parametrize("keyword", ["NAMES", "NAME"])
def test_ts_names_alias_load(tmp_path, keyword):
    """MF6 takes NAME for NAMES."""
    from flopy4.mf6.utl.ts import Ts

    path = tmp_path / "a.ts"
    path.write_text(
        f"BEGIN ATTRIBUTES\n  {keyword} a b\n  METHODS linear linear\nEND ATTRIBUTES\n"
        "BEGIN TIMESERIES\n  0.0 1.0 2.0\nEND TIMESERIES\n"
    )
    assert Ts.load(path).time_series_name.time_series_names == ("a", "b")


def test_ats_hpc_children_load_and_write(tmp_path):
    """TDIS's ATS6 and the simulation's HPC6 and TDIS6 files load as children
    and are written back."""
    from flopy4.mf6.simulation import Simulation

    src, out = tmp_path / "src", tmp_path / "out"
    src.mkdir()
    (src / "mfsim.nam").write_text(
        "BEGIN OPTIONS\n  HPC6 FILEIN sim.hpc\nEND OPTIONS\n"
        "BEGIN TIMING\n  TDIS6 sim.tdis\nEND TIMING\n"
        "BEGIN MODELS\n  GWF6 gwf.nam gwf\nEND MODELS\n"
        "BEGIN SOLUTIONGROUP 1\n  IMS6 sim.ims gwf\nEND SOLUTIONGROUP\n"
    )
    (src / "gwf.nam").write_text("BEGIN PACKAGES\nEND PACKAGES\n")
    (src / "sim.ims").write_text("BEGIN OPTIONS\nEND OPTIONS\n")
    (src / "sim.tdis").write_text(
        "BEGIN OPTIONS\n  ATS6 FILEIN sim.ats\nEND OPTIONS\n"
        "BEGIN DIMENSIONS\n  NPER 1\nEND DIMENSIONS\n"
        "BEGIN PERIODDATA\n  1.0 1 1.0\nEND PERIODDATA\n"
    )
    (src / "sim.ats").write_text(
        "BEGIN DIMENSIONS\n  MAXATS 1\nEND DIMENSIONS\n"
        "BEGIN PERIODDATA\n  1 0.5 0.1 1.0 2.0 2.0\nEND PERIODDATA\n"
    )
    (src / "sim.hpc").write_text("BEGIN PARTITIONS\n  gwf 0\nEND PARTITIONS\n")

    sim = Simulation.load(src / "mfsim.nam")
    assert [r.dt0 for r in sim.tdis.ats.perioddata] == [0.5]
    assert [r.mname for r in sim.hpc.partitions] == ["gwf"]

    out.mkdir()
    sim.workspace = out
    sim.write()
    simnam = (out / "mfsim.nam").read_text()
    assert "HPC6 FILEIN sim.hpc" in simnam
    assert "TDIS6 sim.tdis\n" in simnam
    assert "ATS6 FILEIN sim.ats" in (out / "sim.tdis").read_text()
    reloaded = Simulation.load(out / "mfsim.nam")
    assert [r.dt0 for r in reloaded.tdis.ats.perioddata] == [0.5]
    assert [r.mname for r in reloaded.hpc.partitions] == ["gwf"]


def test_spc_round_trip(tmp_path):
    """SPC's `bndno CONCENTRATION value` rows load and dump."""
    from flopy4.mf6.utl.spc import Spc

    path = tmp_path / "gwt.spc"
    path.write_text(
        "BEGIN OPTIONS\n  PRINT_INPUT\nEND OPTIONS\n"
        "BEGIN DIMENSIONS\n  MAXBOUND 2\nEND DIMENSIONS\n"
        "BEGIN PERIOD 1\n  1 CONCENTRATION 100.0\n  2 CONCENTRATION myts\nEND PERIOD\n"
        "BEGIN PERIOD 3\n  1 CONCENTRATION 0.0\nEND PERIOD\n"
    )
    spc = Spc.load(path)
    rows = spc.stress_period_data
    values = [[(r.bndno, r.spcsetting.concentration) for r in rows[k]] for k in (0, 2)]
    assert values == [[(0, 100.0), (1, TimeSeriesRef("myts"))], [(0, 0.0)]]
    assert spc.maxbound == 2

    dumped = dumps(COMPONENT_CONVERTER.unstructure(spc))
    assert "MAXBOUND 2" in dumped
    assert "1 CONCENTRATION 100.0" in dumped
    assert "2 CONCENTRATION myts" in dumped
    path.write_text(dumped)
    assert Spc.load(path).stress_period_data == rows


OBS_TEXT = """BEGIN OPTIONS
  DIGITS 10
END OPTIONS

BEGIN CONTINUOUS FILEOUT Heads.csv
  h1 HEAD well-a
  h2 HEAD well-b
END CONTINUOUS

BEGIN CONTINUOUS FILEOUT flows.bsv BINARY
  w1 WEL well-a
END CONTINUOUS FILEOUT flows.bsv BINARY
"""


def test_obs_header_blocks_round_trip(tmp_path):
    """Each CONTINUOUS block keeps its own header (file name case, BINARY)
    and rows through load and write."""
    from flopy4.mf6.utl import Obs

    path = tmp_path / "a.obs"
    path.write_text(OBS_TEXT)
    obs = Obs.load(path)
    first, second = obs.continuous
    assert first.output == Obs.Output(obs_output_file_name=Path("Heads.csv"))
    assert second.output.binary
    assert [r.obsname for r in first.continuous] == ["h1", "h2"]
    assert [r.obsname for r in second.continuous] == ["w1"]

    dumped = dumps(COMPONENT_CONVERTER.unstructure(obs))
    assert "BEGIN CONTINUOUS FILEOUT Heads.csv\n" in dumped
    assert "BEGIN CONTINUOUS FILEOUT flows.bsv BINARY\n" in dumped
    assert "END CONTINUOUS FILEOUT" not in dumped
    path.write_text(dumped)
    assert Obs.load(path).continuous == obs.continuous


@pytest.mark.parametrize(
    "tokens, ncelldim, union_arm, id_, id2",
    [
        # a boundname, whatever the parent
        (["well-a"], 3, "cellid", "well-a", None),
        (["well-a"], 0, "index", "well-a", None),
        # a model's or stress package's cellids
        (["1", "2", "3"], 3, "cellid", (0, 1, 2), None),
        (["1", "2", "3", "1", "2", "4"], 3, "cellid", (0, 1, 2), (0, 1, 3)),
        (["1", "5", "1", "6"], 2, "cellid", (0, 4), (0, 5)),
        # an advanced package's or exchange's indexes
        (["1"], 3, "index", 0, None),
        (["2", "3"], 3, "index", 1, 2),
        (["lake-1", "3"], 3, "index", "lake-1", 2),
        # CSUB: indexes by default, but a row as wide as a cellid is one
        (["1", "2", "3"], 3, "index", (0, 1, 2), None),
        # UZF's water-content depth fits no arm: kept as written
        (["2", "0.5"], 3, "index", 1, "0.5"),
        # no grid: a cellid as wide as the row
        (["1", "2", "3"], 0, "cellid", (0, 1, 2), None),
    ],
)
def test_obs_ids(tokens, ncelldim, union_arm, id_, id2):
    """An OBS id is a cellid, an index or a boundname, by the parent's kind
    and the row's width."""
    from flopy4.mf6.item import RowContext
    from flopy4.mf6.utl import Obs

    row = Obs.Continuous.from_tokens(
        ["o1", "head", *tokens], RowContext(ncelldim=ncelldim), union_arm=union_arm
    )
    assert (row.id_, row.id2) == (id_, id2)
    assert [str(t) for t in row.to_tokens()[2:]] == tokens


def test_obs_ids_ignore_trailing_tokens():
    """Like MF6, tokens past the ids are ignored (test051's notes)."""
    from flopy4.mf6.item import RowContext
    from flopy4.mf6.utl import Obs

    tokens = ["o1", "water-content", "1", "1.0", "(UZF", "CELL", "1)"]
    row = Obs.Continuous.from_tokens(tokens, RowContext(ncelldim=3), union_arm="index")
    assert (row.id_, row.id2) == (0, 0)


def test_obs_ids_by_parent(tmp_path):
    """A package keyed by an index (LAK) reads its OBS ids as indexes; one
    keyed by cellids (WEL) as cellids."""
    from flopy4.mf6.codec.reader import loads
    from flopy4.mf6.converter.ingress.structure import structure_component
    from flopy4.mf6.gwf import Lak, Wel

    (tmp_path / "p.obs").write_text("BEGIN CONTINUOUS FILEOUT p.csv\n  o1 x 1 2\nEND CONTINUOUS\n")
    raw = loads("BEGIN OPTIONS\n  OBS6 FILEIN p.obs\nEND OPTIONS\n")
    dims = {"nlay": 1, "ncpl": 10, "nodes": 10}
    lak = structure_component(
        raw, Lak, context=LoadContext(workspace=tmp_path, dims={**dims, "nrow": 2, "ncol": 5})
    )
    wel = structure_component(raw, Wel, context=LoadContext(workspace=tmp_path, dims=dims))
    (lak_row,) = lak.obs.continuous[0].continuous
    (wel_row,) = wel.obs.continuous[0].continuous
    assert (lak_row.id_, lak_row.id2) == (0, 1)
    assert (wel_row.id_, wel_row.id2) == ((0, 1), None)


_DISV = {"nlay": 1, "ncpl": 10, "nodes": 10}
_DISU = {"nodes": 10}


@pytest.mark.parametrize(
    "parent,dims,row,ids",
    [
        ("Csub", _DISV, "csub-cell 1 5", ((0, 4), None)),
        ("Csub", _DISU, "csub-cell 7", ((6,), None)),
        ("Csub", _DISV, "csub 3", (2, None)),
        ("Csub", _DISV, "delay-head 1 2", (0, 1)),
        ("Uzf", _DISV, "water-content 2 3", (1, 3.0)),  # a whole-number depth
        ("Uzf", _DISV, "uzf-gwrch 4 (UZF CELLS 16-24)", (3, None)),  # a note
        ("Lak", _DISV, "stage lake-a", ("lake-a", None)),
    ],
)
def test_obs_ids_by_obstype(tmp_path, parent, dims, row, ids):
    """OBS ids read as the parent's observation type takes them."""
    from flopy4.mf6 import gwf
    from flopy4.mf6.codec.reader import loads
    from flopy4.mf6.converter.ingress.structure import structure_component

    (tmp_path / "p.obs").write_text(f"BEGIN CONTINUOUS FILEOUT p.csv\n  o1 {row}\nEND CONTINUOUS\n")
    raw = loads("BEGIN OPTIONS\n  OBS6 FILEIN p.obs\nEND OPTIONS\n")
    pkg = structure_component(
        raw, getattr(gwf, parent), context=LoadContext(workspace=tmp_path, dims=dims)
    )
    (obs_row,) = pkg.obs.continuous[0].continuous
    assert (obs_row.id_, obs_row.id2) == ids


@pytest.mark.parametrize("parent", ["Chdg", "Drng", "Evta", "Ghbg", "Rcha", "Rivg", "Welg"])
def test_obs_boundname_rejected_by_grid_package(tmp_path, parent):
    """A grid package has no boundnames, so its OBS ids are cellids only,
    as in MF6: a boundname is an error, not a guess."""
    from flopy4.mf6 import gwf
    from flopy4.mf6.codec.reader import loads
    from flopy4.mf6.converter.ingress.structure import structure_component

    cls = getattr(gwf, parent)
    obstype = next(iter(cls.observations))
    (tmp_path / "p.obs").write_text(
        f"BEGIN CONTINUOUS FILEOUT p.csv\n  o1 {obstype} well-a\nEND CONTINUOUS\n"
    )
    raw = loads("BEGIN OPTIONS\n  OBS6 FILEIN p.obs\nEND OPTIONS\n")
    context = LoadContext(workspace=tmp_path, dims=_DISV)
    with pytest.raises(ValueError, match="'well-a' is a boundname"):
        structure_component(raw, cls, context=context)


def test_block_end_keeps_only_an_index():
    assert writer.filters.block_begin("continuous FILEOUT Heads.csv") == (
        "CONTINUOUS FILEOUT Heads.csv"
    )
    assert writer.filters.block_end("continuous FILEOUT Heads.csv") == "CONTINUOUS"
    assert writer.filters.block_end("period 1") == "PERIOD 1"
    assert writer.filters.block_end("time 0.5") == "TIME 0.5"
    assert writer.filters.block_end("options") == "OPTIONS"


def test_unknown_option_warns():
    """A row no field takes, in a block with other fields, warns: MF6 would
    reject it, so it's likely one flopy4 doesn't support yet."""
    from flopy4.mf6.converter.ingress.structure import structure_component
    from flopy4.mf6.gwf import Npf

    raw = loads("BEGIN OPTIONS\n  SAVE_FLOWS\n  NOT_AN_OPTION 1\nEND OPTIONS\n")
    with pytest.warns(UserWarning, match="Npf: no field takes OPTIONS entry NOT_AN_OPTION"):
        npf = structure_component(raw, Npf)
    assert npf.save_flows


def test_computed_dimension_does_not_warn():
    """A list package's MAXBOUND is computed from its rows, not read."""
    import warnings

    from flopy4.mf6.converter.ingress.structure import structure_component
    from flopy4.mf6.gwf import Chd

    raw = loads("BEGIN DIMENSIONS\n  MAXBOUND 1\nEND DIMENSIONS\n")
    with warnings.catch_warnings():
        warnings.simplefilter("error", UserWarning)
        structure_component(raw, Chd)


@pytest.mark.parametrize("row", ["MAXBOUND two", "MAXBOUND"])
def test_computed_dimension_bad_value(row):
    """MF6 stops on a bad MAXBOUND, so a value that's never used still has
    to be one it would read."""
    from flopy4.mf6.converter.ingress.structure import structure_component

    raw = loads(f"BEGIN DIMENSIONS\n  {row}\nEND DIMENSIONS\n")
    with pytest.raises(ValueError, match=f"Chd: DIMENSIONS entry {row.upper()} needs an integer"):
        structure_component(raw, Chd)


@pytest.mark.parametrize(
    "text, match",
    [
        (
            "BEGIN OPTIONS\n  SAVE_FLOWS\nBEGIN DIMENSIONS\n  MAXBOUND 2\nEND DIMENSIONS\n",
            "OPTIONS block, opened on line 1, has no END: found BEGIN DIMENSIONS",
        ),
        (
            "\nBEGIN PERIOD 1\n  1 1 1 5.0\nBEGIN PERIOD 2\n  1 1 1 6.0\nEND PERIOD 2\n",
            "PERIOD 1 block, opened on line 2, has no END: found BEGIN PERIOD 2",
        ),
        (
            "BEGIN OPTIONS\n  SAVE_FLOWS\nEND DIMENSIONS\n",
            "OPTIONS block, opened on line 1, has no END: found END DIMENSIONS",
        ),
    ],
)
def test_block_without_end(text, match):
    """A block missing its END doesn't swallow the next one, as MF6 won't."""
    with pytest.raises(ValueError, match=match):
        loads(text)


def test_block_end_without_index():
    """END needn't repeat a block's index, or its case."""
    assert loads("BEGIN period 1\n  1 2\nEND PERIOD\n") == loads(
        "BEGIN period 1\n  1 2\nEND period 1\n"
    )


def test_options_open_close(tmp_path):
    """An options block can be OPEN/CLOSE-redirected to a file."""
    from flopy4.mf6.converter.ingress.structure import structure_component
    from flopy4.mf6.gwf import Npf

    (tmp_path / "npf_options.ref").write_text("SAVE_FLOWS\nPERCHED\n")
    raw = loads("BEGIN OPTIONS\n  OPEN/CLOSE npf_options.ref\nEND OPTIONS\n")
    npf = structure_component(raw, Npf, context=LoadContext(workspace=tmp_path))
    assert npf.save_flows and npf.perched


def test_netcdf_dump_only_netcdf_fields():
    """With use_netcdf, only arrays of netcdf-capable (dfn) fields are written
    `NETCDF`; others keep their data, as MF6 has no variable to read."""
    from flopy4.mf6.gwf import Npf
    from flopy4.mf6.prt.mip import Mip
    from flopy4.mf6.write_context import WriteContext

    ctx = WriteContext(use_netcdf=True)
    mip = dumps(COMPONENT_CONVERTER.unstructure(Mip(porosity=np.array([0.1, 0.2]))), context=ctx)
    npf = dumps(
        COMPONENT_CONVERTER.unstructure(Npf(k=np.array([1.0, 2.0]), icelltype=np.array([0, 0]))),
        context=ctx,
    )

    assert "NETCDF" not in mip.upper()
    assert "0.1 0.2" in mip
    assert "K NETCDF" in npf.upper()

    # opt-in: an array egress did not mark keeps its data
    from flopy4.mf6.codec.writer.filters import array_how

    assert array_how(xr.DataArray([1.0, 2.0]), netcdf=True) == "internal"


def test_ts_from_series():
    """A TS6 file from a DataFrame, a named Series or a mapping, with one
    method for all its series or one each, and back to a DataFrame."""
    from flopy4.mf6.converter.egress.unstructure import unstructure_component
    from flopy4.mf6.converter.ingress.structure import structure_component
    from flopy4.mf6.utl import Ts

    df = pd.DataFrame({"stage": [10.0, 12.5], "inflow": [1.0, 2.0]}, index=[10.0, 0.0])
    ts = Ts.from_series(df, method={"stage": "linear", "inflow": "stepwise"}, sfac=2.0)
    assert ts.time_series_name.time_series_names == ("stage", "inflow")
    assert [r.ts_time for r in ts.timeseries] == [0.0, 10.0]
    raw = loads(dumps(unstructure_component(ts)))
    assert _numbers(raw["ATTRIBUTES"]) == [
        ["NAMES", "stage", "inflow"],
        ["METHODS", "linear", "stepwise"],
        ["SFAC", 2.0],
    ]
    assert _numbers(raw["TIMESERIES"]) == [[0.0, 12.5, 2.0], [10.0, 10.0, 1.0]]
    pd.testing.assert_frame_equal(
        structure_component(raw, Ts).to_dataframe(), df.sort_index(), check_names=False
    )

    stage = pd.Series([10.0, 12.5], index=[0.0, 10.0], name="stage")
    assert Ts.from_series(stage) == Ts.from_series({"stage": stage})
    assert Ts.from_series(stage).interpolation_methodrecord_single.interpolation_method_single == (
        "linear"
    )


@pytest.mark.parametrize(
    "data, kwargs, match",
    [
        (pd.Series([1.0]), {}, "needs a name"),
        ({}, {}, "no time series"),
        ({"a": pd.Series([1.0], index=pd.to_datetime(["2020-01-01"]))}, {}, "must be numbers"),
        ({"a": pd.Series([1.0], [0.0]), "b": pd.Series([1.0], [1.0])}, {}, r"\['a', 'b'\]"),
        ({"a": pd.Series([1.0], [0.0])}, {"method": {"b": "linear"}}, "unknown series"),
        ({"a": pd.Series([1.0], [0.0])}, {"method": {}}, r"no interpolation_method .*\['a'\]"),
    ],
)
def test_ts_from_series_invalid(data, kwargs, match):
    from flopy4.mf6.utl import Ts

    with pytest.raises(ValueError, match=match):
        Ts.from_series(data, **kwargs)


def test_loads_basic_and_typed_agree_on_quoting():
    """loads() (basic) and loads(component=...) (typed) tokenize bare,
    single-quoted, and double-quoted multi-word values the same way."""
    mf6_input = """
BEGIN continuous FILEOUT x.csv
  wc02 water-content 2 0.5
  'wc 02' water-content 2 0.5
  "wc 03" water-content 3 0.5
  'wcbn 02' water-content 'uzf 002' 0.5
END continuous
"""
    basic = loads(mf6_input)["continuous FILEOUT x.csv"]
    typed = loads(mf6_input, component="utl-obs")["continuous FILEOUT x.csv"]
    assert basic == typed["stress_period_data"]


_MAPPED_INPUT = """BEGIN options
  boundnames
END options
BEGIN period 1
  1 1 1 -1.0D2 'well a'
  1 2 3 2.5e-1 b
# a comment
  2 1 1 3 , 4.0
END period
"""


@pytest.fixture
def map_any_file(monkeypatch):
    """Map files of any size (`load` maps only big ones)."""
    from flopy4.mf6.codec import reader

    monkeypatch.setattr(reader, "_MAP_SIZE", 1)


@pytest.mark.parametrize("newline", ["\n", "\r\n"])
def test_load_file_matches_loads(tmp_path, map_any_file, newline):
    """`load` reads a file as `loads` reads its text: mapped (no `\\r`),
    or read as text, as for CRLF, whose newlines text mode translates."""
    from mmap import mmap

    from flopy4.mf6.codec import load
    from flopy4.mf6.codec.reader.transformer.rows import NumberRows

    path = tmp_path / "x.wel"
    path.write_bytes(_MAPPED_INPUT.replace("\n", newline).encode())
    with open(path) as f:
        raw = load(f)
    # read after the file is closed: the parse keeps what it needs
    assert raw == loads(_MAPPED_INPUT)
    assert raw["period 1"][0] == ["1", "1", "1", "-1.0D2", "well a"]
    assert isinstance(raw["period 1"].parts[2], NumberRows)
    assert isinstance(raw["period 1"].parts[2]._text.buffer, mmap) == (newline == "\n")
    assert raw["period 1"].parts[2].text.split() == ["2", "1", "1", "3", "4.0"]


def test_load_file_trailing_garbage(tmp_path, map_any_file):
    """A mapped file with content after its last block parses up to it."""
    from flopy4.mf6.codec import load

    path = tmp_path / "x.wel"
    path.write_text(_MAPPED_INPUT + "  11  0  0\n   1   1   1  -1.0\n")
    with open(path) as f:
        assert load(f) == loads(_MAPPED_INPUT)


def test_load_empty_file(tmp_path, map_any_file):
    from flopy4.mf6.codec import load

    path = tmp_path / "x.wel"
    path.write_text("")
    with open(path) as f:
        assert load(f) == loads("")


def test_load_stream():
    """A stream without a file to map is read as text."""
    from io import StringIO

    from flopy4.mf6.codec import load

    assert load(StringIO(_MAPPED_INPUT)) == loads(_MAPPED_INPUT)
