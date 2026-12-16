"""Writing lists some rows at a time."""

import tracemalloc
from pathlib import Path

import numpy as np
import pytest

from flopy4.mf6.converter.egress.unstructure import unstructure_component as unstructure
from flopy4.mf6.external import write_external_lists
from flopy4.mf6.gwf import Sfr, Wel
from flopy4.mf6.item_table import ItemTable
from flopy4.mf6.write_context import WriteContext

FORMATS = [None, "open/close", "binary"]


def _wel(workspace, nper, nrows, names=False):
    """A WEL with `nrows` rows in each of `nper` periods."""
    rng = np.random.default_rng(0)

    def table():
        columns = {"cellid": rng.integers(0, 100, (nrows, 3)), "q": rng.random(nrows)}
        if names:
            columns["boundname"] = np.array([f"w {i % 7}" for i in range(nrows)], dtype=object)
        return ItemTable(Wel.StressPeriodData, columns, nrows)

    wel = Wel(boundnames=names or None, stress_period_data={k: table() for k in range(nper)})
    wel.filename = workspace / "m.wel"
    return wel


def _peak(write):
    write()  # imports and caches
    tracemalloc.start()
    try:
        write()
        return tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()


@pytest.mark.parametrize("names", [False, True])
@pytest.mark.parametrize("fmt", FORMATS)
def test_peak_does_not_grow_with_rows(fmt, names, tmp_path):
    """Writing a longer list takes no more memory."""
    context = WriteContext(list_format=fmt)
    peaks = []
    for nrows in (100_000, 400_000):
        wel = _wel(tmp_path, 1, nrows, names)
        peaks.append(_peak(lambda: wel.write(context=context)))
    # 300,000 more rows' text is over 10 MB; threads make the peak vary
    assert peaks[1] - peaks[0] < 4e6


def test_binary_peak_does_not_grow_with_periods(tmp_path):
    """Writing more periods' binary files takes no more memory."""
    context = WriteContext(list_format="binary")
    peaks = []
    for nper in (2, 10):
        wel = _wel(tmp_path, nper, 10_000)
        peaks.append(_peak(lambda: wel.write(context=context)))
    assert peaks[1] - peaks[0] < 5e5


@pytest.mark.parametrize("names", [False, True])
@pytest.mark.parametrize("fmt", FORMATS)
def test_batches_write_the_same_files(fmt, names, tmp_path, monkeypatch):
    """A list's files don't depend on how many rows are written at a time."""
    files = []
    for name, size in (("whole", 10_000), ("batches", 3)):
        for module in ("item_table", "codec.writer.filters"):
            monkeypatch.setattr(f"flopy4.mf6.{module}.ROW_BATCH", size)
        (tmp_path / name).mkdir()
        _wel(tmp_path / name, 2, 10, names).write(context=WriteContext(list_format=fmt))
        files.append({p.name: p.read_bytes() for p in (tmp_path / name).iterdir()})
    assert files[0] == files[1]


def test_name_in_a_later_batch_is_written_as_text(tmp_path, monkeypatch):
    """A list with a series' name in any row can't be binary."""
    monkeypatch.setattr("flopy4.mf6.item_table.ROW_BATCH", 2)
    rows = [[(0, 0, i), 1.0] for i in range(5)] + [[(0, 0, 5), "rate"]]
    data = unstructure(Wel(stress_period_data={0: rows}))
    write_external_lists(data, tmp_path, Path("m.wel"), "wel", WriteContext(list_format="binary"))
    assert [p.name for p in tmp_path.iterdir()] == ["m_wel_stress_period_data_p1.txt"]


def test_no_cell_in_a_batch_is_as_wide_as_the_others(monkeypatch):
    """A row with no cell has zeros as wide as any row's cell."""
    monkeypatch.setattr("flopy4.mf6.item_table.ROW_BATCH", 1)
    reach = (1.0, 1.0, 1e-3, 0.0, 0.1, 0.0, 0.03, 1, 1.0, 0)
    sfr = Sfr(
        packagedata=[(0, None, *reach), (1, (0, 0, 0), *reach)],
        connectiondata=[(0, ((1, -1),)), (1, ((0, 1),))],
    )
    rows = list(unstructure(sfr)["packagedata"]["packagedata"])
    assert [row[1:4] for row in rows] == [(0, 0, 0), (1, 1, 1)]
