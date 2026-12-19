"""Writing numbers as text, with and without pyarrow."""

import threading

import numpy as np
import pytest

from flopy4.mf6 import number_text
from flopy4.mf6.codec.writer.filters import array2text, data2lines
from flopy4.mf6.gwf import Wel
from flopy4.mf6.item_table import ItemTable, Rows
from flopy4.mf6.number_text import map_in_order

RNG = np.random.default_rng(0)
POWERS = 10.0 ** np.arange(-320, 309)


def _floats(kind):
    if kind == "bits":
        return RNG.integers(0, 2**64, 200_000, dtype=np.uint64).view(np.float64)
    if kind == "powers":
        return np.concatenate(
            [POWERS, -POWERS, np.nextafter(POWERS, 0), np.nextafter(POWERS, 1e999)]
        )
    if kind == "whole":
        return np.concatenate([np.arange(-500.0, 500), 2.0 ** np.arange(64), [1e15 - 1, 1e15 + 1]])
    if kind == "special":
        return np.tile([0.0, -0.0, np.nan, np.inf, -np.inf, 3e30, 1e-5], 50)
    return 10 ** RNG.uniform(-8, 18, 200_000)


@pytest.fixture(params=["pyarrow", "python"])
def engine(request, monkeypatch):
    if request.param == "pyarrow":
        pytest.importorskip("pyarrow")
    else:
        monkeypatch.setattr(number_text, "pa", None)


@pytest.mark.parametrize("kind", ["bits", "powers", "whole", "special", "wide"])
def test_floats_are_written_as_repr(engine, kind):
    values = _floats(kind)
    assert "".join(array2text(values)).split() == list(map(repr, values.tolist()))


@pytest.mark.parametrize("dtype", ["f4", ">f8", "i4", "i8", ">i4", "u8", "u1"])
def test_other_number_types(engine, dtype):
    values = (RNG.random(1000) * 200).astype(dtype)
    assert "".join(array2text(values)).split() == list(map(repr, values.tolist()))


@pytest.mark.parametrize("shape", [(0,), (1,), (70_000,), (3, 70_000), (40, 50), (2, 400, 500)])
def test_array_lines(engine, shape):
    """A line per row, or one line for a 1D array."""
    values = RNG.random(shape)
    rows = values.reshape(-1, shape[-1]) if values.ndim > 1 else [values]
    expected = "".join("  " + " ".join(map(repr, row.tolist())) + "\n" for row in rows)
    if not values.size:
        expected = "\n"
    assert "".join(array2text(values, indent="  ")) == expected


@pytest.mark.parametrize("names", [False, True])
@pytest.mark.parametrize("nrows", [3, 25_000])
def test_list_lines(engine, nrows, names):
    """Rows have their cell, values, and boundname, if they have one."""
    cells, q = RNG.integers(0, 100, (nrows, 3)), RNG.random(nrows)
    columns = {"cellid": cells, "q": q}
    ends = [""] * nrows
    if names:
        bound = [[None, "w1", "a well"][i % 3] for i in range(nrows)]
        columns["boundname"] = np.array(bound, dtype=object)
        ends = [["", " w1", " 'a well'"][i % 3] for i in range(nrows)]
    rows = Rows()
    rows.append(ItemTable(Wel.StressPeriodData, columns, nrows))
    expected = [
        f" {k} {i} {j} {v!r}{end}\n"
        for (k, i, j), v, end in zip((cells + 1).tolist(), q.tolist(), ends)
    ]
    assert "".join(data2lines(rows)) == "".join(expected)


def test_map_keeps_order_and_reads_a_few_items_ahead(engine):
    read = []
    caller = threading.get_ident()

    def items():
        for i in range(100):
            assert threading.get_ident() == caller
            read.append(i)
            yield i

    for i, text in enumerate(map_in_order(str, items())):
        assert text == str(i)
        assert len(read) <= i + 2 * number_text._THREADS + 1


def test_map_raises_the_function_s_error(engine):
    with pytest.raises(ZeroDivisionError):
        list(map_in_order(lambda i: str(1 / i), [2, 1, 0, 1]))
