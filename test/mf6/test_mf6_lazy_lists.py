"""Loading lists in files of their own lazily, building lazy ones, and
writing them."""

import copy
import functools
import pickle
import tracemalloc
import warnings

import numpy as np
import pytest

from flopy4.mf6.constants import ROW_BATCH
from flopy4.mf6.external import ExternalFileError
from flopy4.mf6.gwf import Chd, Dis, Disv, Gwf, Ic, Npf, Oc, Wel
from flopy4.mf6.item_table import ItemTable
from flopy4.mf6.lazy_list import LazyTable
from flopy4.mf6.lazy_load import ListFile
from flopy4.mf6.write_context import ListIO, WriteContext

pytest.importorskip("dask")

N = 12
DIMS = {"nlay": 3, "nrow": 4, "ncol": 5, "ncpl": 20, "nodes": 60}
Row = Wel.StressPeriodData


@pytest.fixture
def reads(monkeypatch):
    """The reads of list files, but for the first row's at load: each
    one's name, first and last row."""
    found = []
    read = ListFile.read

    @functools.wraps(read)
    def counted(self, start, stop):
        if (start, stop) != (0, 1):
            found.append((self.path.name, start, stop))
        return read(self, start, stop)

    monkeypatch.setattr(ListFile, "read", counted)
    return found


def _rows(n, seed=0, naux=0):
    """Rows as a file has them: 1-based cells, and floats."""
    rng = np.random.default_rng(seed)
    cells = np.column_stack([rng.integers(1, s + 1, n) for s in (3, 4, 5)])
    return cells, rng.random((n, 1 + naux))


def _save(path, n, binary, seed=0, naux=0):
    """Save a list file, and return the OPEN/CLOSE record for it."""
    cells, values = _rows(n, seed, naux)
    if binary:
        records = np.empty(n, dtype=[("cell", "<i4", 3), ("values", "<f8", 1 + naux)])
        records["cell"], records["values"] = cells, values
        path.write_bytes(records.tobytes())
        return f"OPEN/CLOSE {path.name} (BINARY)"
    lines = [
        " ".join(map(str, c)) + "  " + " ".join(map(repr, v))
        for c, v in zip(cells.tolist(), values.tolist())
    ]
    path.write_text("\n".join(lines) + "\n")
    return f"OPEN/CLOSE {path.name}"


def _package(ws, periods, options="", maxbound=N):
    """A WEL file whose periods each have the given text."""
    ws.mkdir(exist_ok=True)
    blocks = "".join(f"BEGIN PERIOD {k}\n  {v}\nEND PERIOD {k}\n" for k, v in periods.items())
    (ws / "m.wel").write_text(
        f"BEGIN OPTIONS\n{options}END OPTIONS\n"
        f"BEGIN DIMENSIONS\n MAXBOUND {maxbound}\nEND DIMENSIONS\n{blocks}"
    )
    return ws / "m.wel"


def _load(path, **kwargs):
    wel = Wel.load(path, dims=DIMS, **kwargs)
    wel.filename = str(path)
    return wel


def _lazy(path):
    return _load(path, chunks="auto")


def _at(wel, directory):
    directory.mkdir(exist_ok=True)
    wel.filename = str(directory / "m.wel")
    return wel


def _contents(directory):
    return {p.name: p.read_bytes() for p in directory.iterdir()}


def _is_lazy(rows):
    return isinstance(rows, LazyTable) and rows.lazy


@pytest.fixture(params=[False, True], ids=["text", "binary"])
def binary(request):
    return request.param


@pytest.fixture
def wel(tmp_path, binary):
    """A WEL file with a file for each of its two periods."""
    ws = tmp_path / "ws"
    ws.mkdir()
    ext = "bin" if binary else "txt"
    periods = {k: _save(ws / f"p{k}.{ext}", n, binary, seed=k) for k, n in ((1, N), (3, N // 2))}
    return _package(ws, periods)


# --- loading ---------------------------------------------------------------


def test_lazy_equals_eager(wel, reads):
    eager = _load(wel)
    reads.clear()
    lazy = _lazy(wel)
    assert reads == []
    assert lazy.maxbound == eager.maxbound == N
    assert [len(rows) for rows in lazy.stress_period_data.values()] == [N, N // 2]
    assert reads == []
    for kper, rows in eager.stress_period_data.items():
        table = lazy.stress_period_data[kper]
        assert _is_lazy(table) and not _is_lazy(rows)
        assert table == rows and rows == table
        assert list(table) == list(rows)
        assert table[3:5] == rows[3:5]
        assert table[-1] == rows[-1]
        assert table.values("cellid") == rows.values("cellid")
        assert table.tokens() == rows.tokens()
        assert list(table.columns) == list(rows.columns)
        for name, col in rows.columns.items():
            assert table.columns[name].dtype == col.dtype
            np.testing.assert_array_equal(table.columns[name], col)
        assert _is_lazy(table)
    assert lazy.to_dataframe().equals(eager.to_dataframe())
    assert lazy.to_xarray().equals(eager.to_xarray())


def test_aux(tmp_path, binary, reads):
    ws = tmp_path / "ws"
    ws.mkdir()
    path = _package(ws, {1: _save(ws / "p1", N, binary, naux=2)}, options=" AUXILIARY a b\n")
    eager = _load(path)
    reads.clear()
    lazy = _lazy(path)
    assert reads == []
    assert _is_lazy(lazy.stress_period_data[0])
    assert lazy.stress_period_data[0] == eager.stress_period_data[0]
    assert len(lazy.stress_period_data[0][0].aux) == 2


def test_long_list_reads_only_the_rows_used(tmp_path, binary, reads):
    n = 2 * ROW_BATCH + 7
    ws = tmp_path / "ws"
    ws.mkdir()
    path = _package(ws, {1: _save(ws / "p1", n, binary)}, maxbound=n)
    eager = _load(path).stress_period_data[0]
    reads.clear()
    rows = _lazy(path).stress_period_data[0]
    at = ROW_BATCH - 2
    assert rows[at : at + 5] == eager[at : at + 5]
    assert reads == [("p1", at, at + 5)]
    reads.clear()
    assert [r.q for r in rows] == eager.values("q")
    assert reads == [
        ("p1", 0, ROW_BATCH),
        ("p1", ROW_BATCH, 2 * ROW_BATCH),
        ("p1", 2 * ROW_BATCH, n),
    ]
    reads.clear()
    assert [rows[i].q for i in range(50)] == eager.values("q")[:50]
    assert len(reads) == 1


def test_long_list_with_comment_lines(tmp_path, reads):
    """Comment lines are skipped in reading rows, and kept in writing an
    unchanged list."""
    n = 2 * ROW_BATCH + 7
    ws = tmp_path / "ws"
    ws.mkdir()
    path = _package(ws, {1: _save(ws / "p1", n, False)}, maxbound=n)
    lines = (ws / "p1").read_text().splitlines()
    for i in range(n, -1, -1000):
        lines.insert(i, "# rows" if i % 2000 else " ! rows")
    (ws / "p1").write_text("\n".join(lines) + "\n")
    eager = _load(path).stress_period_data[0]
    reads.clear()
    lazy = _lazy(path)
    rows = lazy.stress_period_data[0]
    assert _is_lazy(rows) and len(rows) == n
    at = ROW_BATCH - 2
    assert rows[at : at + 5] == eager[at : at + 5]
    assert reads == [("p1", at, at + 5)]
    assert rows == eager
    _at(lazy, tmp_path / "out").write()
    assert (tmp_path / "out" / "p1").read_bytes() == (ws / "p1").read_bytes()


@pytest.mark.parametrize(
    "text",
    [
        "1,1,1, 2.5\n\n 1 2 3 1.5d0\n\n",
        "1 1 1 2.5\r\n1 2 3 1.5E+1\r\n",
        "1 1 1 2.5\n1 2 3 -1",
        "# cells\n1 1 1 2.5\n  ! next\n1 2 3 1.5\n#\n",
    ],
    ids=["commas", "crlf", "no-newline", "comment-lines"],
)
def test_text_forms(tmp_path, text):
    path = _package(tmp_path / "ws", {1: "OPEN/CLOSE p1"})
    (path.parent / "p1").write_bytes(text.encode())
    rows = _lazy(path).stress_period_data[0]
    assert _is_lazy(rows) and len(rows) == 2
    assert rows == _load(path).stress_period_data[0]


@pytest.mark.parametrize(
    "text, options",
    [
        ("1 1 1 2.5 a\n1 2 3 1.5 b\n", " BOUNDNAMES\n"),
        ("1 1 1 2.5 # one\n", ""),
        ("1 1 1 2.5\n1 2 3 1.5 7\n", ""),
    ],
    ids=["boundnames", "trailing-comment", "widths"],
)
def test_other_text_is_read_at_load(tmp_path, text, options):
    path = _package(tmp_path / "ws", {1: "OPEN/CLOSE p1"}, options=options)
    (path.parent / "p1").write_text(text)
    rows = _lazy(path).stress_period_data[0]
    assert not _is_lazy(rows)
    assert rows == _load(path).stress_period_data[0]


def test_list_outside_periods(tmp_path, binary, reads):
    """A list in a block other than a period's is lazy too."""
    n = 7
    xy = np.arange(2 * n, dtype=float).reshape(n, 2) / 4
    if binary:
        records = np.empty(n, dtype=[("iv", "<i4"), ("xy", "<f8", 2)])
        records["iv"], records["xy"] = np.arange(1, n + 1), xy
        (tmp_path / "v.dat").write_bytes(records.tobytes())
    else:
        lines = (f"{i + 1} {x!r} {y!r}\n" for i, (x, y) in enumerate(xy.tolist()))
        (tmp_path / "v.dat").write_text("".join(lines))
    (tmp_path / "m.disv").write_text(
        f"BEGIN DIMENSIONS\n NLAY 1\n NCPL 1\n NVERT {n}\nEND DIMENSIONS\n"
        "BEGIN GRIDDATA\n TOP\n  CONSTANT 1.0\n BOTM\n  CONSTANT 0.0\nEND GRIDDATA\n"
        f"BEGIN VERTICES\n OPEN/CLOSE v.dat{' (BINARY)' if binary else ''}\nEND VERTICES\n"
    )
    lazy = Disv.load(tmp_path / "m.disv", chunks="auto")
    assert _is_lazy(lazy.vertices) and not reads
    assert lazy.nvert == n
    assert lazy.vertices == Disv.load(tmp_path / "m.disv").vertices


def test_inline_and_empty_lists_are_read_at_load(tmp_path):
    path = _package(tmp_path / "ws", {1: "1 1 1 2.5", 2: "OPEN/CLOSE p2"})
    (path.parent / "p2").write_text("")
    lazy, eager = _lazy(path), _load(path)
    assert not any(map(_is_lazy, lazy.stress_period_data.values()))
    assert lazy.stress_period_data == eager.stress_period_data


def test_missing_file_and_bad_rows_raise_on_load(tmp_path):
    path = _package(tmp_path / "ws", {1: "OPEN/CLOSE p1"})
    with pytest.raises(FileNotFoundError):
        _lazy(path)
    (path.parent / "p1").write_text("1 1\n1 2\n")
    with pytest.raises(ValueError):
        _load(path)
    with pytest.raises(ValueError):
        _lazy(path)


def test_changed_file_raises(wel, tmp_path):
    lazy = _lazy(wel)
    file = next(p for p in wel.parent.iterdir() if p.stem == "p1")
    file.write_bytes(file.read_bytes() * 2)
    rows = lazy.stress_period_data[0]
    with pytest.raises(ExternalFileError, match="changed since"):
        rows.values("q")
    with pytest.raises(ExternalFileError, match="changed since"):
        _at(lazy, tmp_path / "out").write()
    file.unlink()
    with pytest.raises(ExternalFileError, match="deleted since"):
        list(rows)


# --- editing ---------------------------------------------------------------


@pytest.mark.parametrize(
    "edit",
    [
        lambda rows: setattr(rows[3], "q", -5.0),
        lambda rows: [setattr(row, "q", 2 * row.q) for row in rows],
        lambda rows: rows.append(Row(cellid=(0, 0, 0), q=1.0)),
        lambda rows: rows.insert(2, Row(cellid=(0, 0, 0), q=1.0)),
        lambda rows: rows.extend([Row(cellid=(0, 0, 0), q=1.0)]),
        lambda rows: rows.__delitem__(4),
        lambda rows: rows.__setitem__(4, Row(cellid=(0, 0, 0), q=1.0)),
        lambda rows: rows.__setitem__(slice(1, 4), []),
        lambda rows: rows.pop(),
        lambda rows: rows.reverse(),
    ],
    ids="field loop append insert extend delete set slice pop reverse".split(),
)
def test_edit(wel, edit):
    lazy, eager = _lazy(wel).stress_period_data[0], _load(wel).stress_period_data[0]
    row = lazy[0]
    copied = copy.copy(lazy)
    original = eager.copy()
    edit(lazy)
    edit(eager)
    assert not _is_lazy(lazy)
    assert lazy == eager
    assert list(lazy) == list(eager)
    assert row == lazy[0]  # a view taken before still sees the table
    assert _is_lazy(copied) and copied == original


def test_columns_and_slices_are_read_only(wel):
    rows = _lazy(wel).stress_period_data[0]
    with pytest.raises(ValueError, match="read-only"):
        rows.columns["q"][0] = 1.0
    with pytest.raises(TypeError):
        rows.columns["q"] = np.zeros(N)
    with pytest.raises(ValueError, match="read-only"):
        rows[:3][0].q = 1.0


@pytest.mark.parametrize(
    "copied",
    [copy.copy, copy.deepcopy, lambda t: t.copy(), lambda t: pickle.loads(pickle.dumps(t))],
    ids=["copy", "deepcopy", "method", "pickle"],
)
def test_copies_stay_lazy(wel, reads, copied):
    rows = _lazy(wel).stress_period_data[0]
    new = copied(rows)
    assert _is_lazy(new) and len(new) == N and reads == []
    assert new == rows and reads == []  # the same file
    new[0].q = 1.0
    again = copied(new)
    assert again == new and again != rows and _is_lazy(rows)


# --- writing ---------------------------------------------------------------


def test_write_unchanged_reads_nothing(wel, reads, tmp_path):
    before = _contents(wel.parent)
    lazy = _lazy(wel)
    lazy.write()
    after = _contents(wel.parent)
    assert {k: after[k] for k in before if k != "m.wel"} == {
        k: before[k] for k in before if k != "m.wel"
    }
    assert after.keys() == before.keys()
    _at(lazy, tmp_path / "out").write()
    assert reads == []
    assert _contents(tmp_path / "out") == after
    assert _load(tmp_path / "out" / "m.wel").stress_period_data == lazy.stress_period_data


@pytest.mark.parametrize("fmt", ["internal", "open/close", "binary"])
def test_write_in_another_format(wel, fmt, tmp_path):
    lazy, eager = _lazy(wel), _load(wel)
    lists = {("stress_period_data", k): ListIO(format=fmt) for k in (0, 2)}
    for pkg, name in ((lazy, "lazy"), (eager, "eager")):
        pkg.write_context = WriteContext()
        _at(pkg, tmp_path / name).write(context=WriteContext(lists=lists))
    again = _load(tmp_path / "lazy" / "m.wel")
    assert again.stress_period_data == eager.stress_period_data
    assert _contents(tmp_path / "lazy").keys() == _contents(tmp_path / "eager").keys()


def test_edited_list_replaces_its_file(wel):
    lazy = _lazy(wel)
    lazy.stress_period_data[0][3].q = -5.0
    expected = lazy.stress_period_data[0].copy()
    names = _contents(wel.parent).keys()
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        lazy.write()
    assert _contents(wel.parent).keys() == names
    assert _load(wel).stress_period_data[0] == expected


def test_list_does_not_overwrite_a_file_another_reads(wel):
    """Giving period 1's rows to period 3 and others to period 1 leaves
    period 1's file in use."""
    lazy, eager = _lazy(wel), _load(wel)
    spd = lazy.stress_period_data
    spd[2] = spd[0]
    spd[0] = [Row(cellid=(0, 0, 0), q=1.0)]
    with pytest.warns(UserWarning, match="lazily loaded"):
        lazy.write()
    again = _load(wel).stress_period_data
    assert list(again[0]) == [Row(cellid=(0, 0, 0), q=1.0)]
    assert again[2] == eager.stress_period_data[0]


def test_periods_sharing_a_file(tmp_path, binary, reads):
    ws = tmp_path / "ws"
    ws.mkdir()
    record = _save(ws / "p", N, binary)
    path = _package(ws, {1: record, 2: record})
    lazy = _lazy(path)
    lazy.write()
    assert reads == []
    before = (ws / "p").read_bytes()
    lazy.stress_period_data[1][0].q = 9.0
    expected = [rows.copy() for rows in lazy.stress_period_data.values()]
    with pytest.warns(UserWarning, match="period 2 changed since"):
        lazy.write()
    assert (ws / "p").read_bytes() == before
    again = _load(path).stress_period_data
    assert [again[0], again[1]] == expected


def test_list_given_to_another_package_is_copied(tmp_path, binary, reads):
    ws = tmp_path / "ws"
    ws.mkdir()
    path = _package(ws, {1: _save(ws / "p", N, binary)})
    rows = _lazy(path).stress_period_data[0]
    other = Wel(stress_period_data={0: rows})
    other.dims.update(DIMS)
    other.filename = str(ws / "other.wel")
    other.write(context=WriteContext(list_format="binary" if binary else "open/close"))
    assert reads == []
    assert Wel.load(ws / "other.wel", dims=DIMS).stress_period_data[0] == rows


# --- lists built lazily ----------------------------------------------------


def _reader(calls=None, n=N):
    cells, values = _rows(n)
    cells = cells - 1

    def read(start, stop):
        if calls is not None:
            calls.append((start, stop))
        return {"cellid": cells[start:stop], "q": values[start:stop, 0]}

    return read


@pytest.mark.parametrize("fmt", [None, "open/close", "binary"])
def test_build(tmp_path, fmt):
    n = ROW_BATCH + 5
    calls = []
    table = LazyTable(Row, n, _reader(calls, n))
    wel = Wel(stress_period_data={0: table})
    assert wel.maxbound == n
    assert calls == [(0, 1)]
    eager = Wel(stress_period_data={0: ItemTable.from_columns(Row, n, _reader(n=n)(0, n))})
    for pkg, name in ((wel, "lazy"), (eager, "eager")):
        pkg.dims.update(DIMS)
        _at(pkg, tmp_path / name).write(context=WriteContext(list_format=fmt))
    assert max(stop - start for start, stop in calls) == ROW_BATCH
    assert _contents(tmp_path / "lazy") == _contents(tmp_path / "eager")
    assert _is_lazy(wel.stress_period_data[0])


def test_binary_write_reads_rows_once(tmp_path):
    n = ROW_BATCH + 5
    calls = []
    wel = Wel(stress_period_data={0: LazyTable(Row, n, _reader(calls, n))})
    wel.dims.update(DIMS)
    _at(wel, tmp_path).write(context=WriteContext(list_format="binary"))
    assert (tmp_path / "m_wel_stress_period_data_p1.bin").exists()
    assert calls[1:] == [(0, ROW_BATCH), (ROW_BATCH, n)]


def test_binary_write_of_rows_that_do_not_fit(tmp_path):
    """Lazy rows MF6 can't read from a binary file are written as text."""
    n = ROW_BATCH + 5
    cells, values = _rows(n)
    cells[-1, 0] = 2**31

    def read(start, stop):
        return {"cellid": cells[start:stop], "q": values[start:stop, 0]}

    wel = Wel(stress_period_data={0: LazyTable(Row, n, read)})
    wel.dims.update(DIMS)
    with pytest.warns(UserWarning, match="can't read these rows from a binary file"):
        _at(wel, tmp_path).write(context=WriteContext(list_format="binary"))
    path = tmp_path / "m_wel_stress_period_data_p1.bin"
    assert len(path.read_text().splitlines()) == n
    assert "(BINARY)" not in (tmp_path / "m.wel").read_text()


def test_build_with_boundnames(tmp_path):
    """A name in any row turns BOUNDNAMES on."""
    n = ROW_BATCH + 5
    read = _reader(n=n)
    names = [None] * (n - 1) + ["last"]
    table = LazyTable(Row, n, lambda a, b: {**read(a, b), "boundname": names[a:b]})
    assert table.values("boundname") == names
    wel = Wel(stress_period_data={0: table})
    wel.dims.update(DIMS)
    assert wel.boundnames
    _at(wel, tmp_path / "out").write()
    assert Wel.load(tmp_path / "out" / "m.wel", dims=DIMS).stress_period_data[0] == table


def test_build_bad_columns():
    read = _reader()
    with pytest.raises(ValueError, match="StressPeriodData"):
        LazyTable(Row, N, lambda a, b: {"q": read(a, b)["q"]})
    with pytest.raises(ValueError, match="nope"):
        LazyTable(Row, N, lambda a, b: {**read(a, b), "nope": read(a, b)["q"]})
    short = LazyTable(Row, N, lambda a, b: read(a, min(b, 3)))
    with pytest.raises(ValueError, match="rows"):
        list(short)
    words = LazyTable(
        Row, N, lambda a, b: {**read(a, b), **({"q": ["x"] * (b - a)} if b > 1 else {})}
    )
    with pytest.raises(ValueError, match="q"):
        list(words)


def test_build_empty():
    table = LazyTable(Row, 0, _reader())
    assert len(table) == 0 and list(table) == [] and table == []


def _doubled(*tables):
    """The tables' rows, one's after another's, with twice the rate."""
    starts = np.cumsum([0, *map(len, tables)])

    def read(start, stop):
        parts = [
            t[max(start - at, 0) : max(stop - at, 0)].columns
            for t, at in zip(tables, starts)
            if start < at + len(t) and stop > at
        ]
        joined = {name: np.concatenate([p[name] for p in parts]) for name in parts[0]}
        return {**joined, "q": 2 * joined["q"]}

    return LazyTable(Row, int(starts[-1]), read)


def test_derived_list_does_not_overwrite_its_source(wel):
    lazy, eager = _lazy(wel), _load(wel)
    before = _contents(wel.parent)
    spd = lazy.stress_period_data
    spd[0] = _doubled(_doubled(spd[0]))
    with pytest.raises(ExternalFileError, match="lazily loaded"):
        lazy.write(context=WriteContext(strict=True))
    for _ in range(2):  # its source is unchanged, so it writes the same again
        with pytest.warns(UserWarning, match="lazily loaded"):
            lazy.write()
        after = _contents(wel.parent)
        assert {k: after[k] for k in before if k != "m.wel"} == {
            k: before[k] for k in before if k != "m.wel"
        }
        again = _load(wel).stress_period_data
        assert again[0].values("q") == [4 * q for q in eager.stress_period_data[0].values("q")]


def test_derived_list_is_written_whole_over_a_source(wel):
    """A list reading the file it's written to, which isn't known from its
    first row, is written whole, and can't be read again."""
    lazy, eager = _lazy(wel), _load(wel)
    spd = lazy.stress_period_data
    spd[2] = _doubled(spd[0], spd[2])
    lazy.write()
    again, old = _load(wel).stress_period_data, eager.stress_period_data
    assert again[2].values("q") == [2 * q for k in (0, 2) for q in old[k].values("q")]
    with pytest.raises(ExternalFileError, match="changed since"):
        list(spd[2])


# --- memory, MF6 -----------------------------------------------------------


@pytest.mark.parametrize("edited", [False, True])
def test_peak_does_not_grow_with_rows(tmp_path, binary, edited):
    def peak(n):
        ws = tmp_path / f"ws{n}"
        ws.mkdir()
        path = _package(ws, {1: _save(ws / "p1", n, binary)}, maxbound=n)

        def run():
            wel = _lazy(path)
            if edited:
                old = wel.stress_period_data[0]

                def doubled(a, b):
                    cols = old[a:b].columns
                    return {**cols, "q": 2 * cols["q"]}

                wel.stress_period_data[0] = LazyTable(Row, len(old), doubled)
            _at(wel, tmp_path / f"out{n}").write()

        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            run()  # fill caches
            tracemalloc.start()
            try:
                run()
                return tracemalloc.get_traced_memory()[1]
            finally:
                tracemalloc.stop()

    # Copying a file holds a buffer of up to 1 MiB on Windows, so both
    # sizes make binary files larger than that.
    big, small = peak(32 * ROW_BATCH), peak(8 * ROW_BATCH)
    assert big < 1.5 * small


@pytest.mark.parametrize("fmt", ["open/close", "binary"])
def test_mf6_runs_a_lazily_loaded_simulation(function_tmpdir, fmt):
    """MF6 gives the same heads from a simulation as written, and loaded
    lazily and written elsewhere, some of its lists edited or built."""
    from flopy4.mf6.ims import Ims
    from flopy4.mf6.simulation import Simulation
    from flopy4.mf6.utils.time import Time

    ws, out = function_tmpdir / "ws", function_tmpdir / "out"
    ims = Ims(models=["gwf"], linear_acceleration="cg")
    tdis = Time(perlen=[1.0, 1.0], nstp=[1, 1])
    sim = Simulation(name="sim", workspace=ws, tdis=tdis, solutiongroup=[ims])
    dis = Dis(nlay=3, nrow=4, ncol=5, delr=1.0, delc=1.0, top=0.0, botm=[-1.0, -2.0, -3.0])
    gwf = Gwf(parent=sim, name="gwf", dis=dis)
    Ic(parent=gwf, strt=1.0)
    Npf(parent=gwf, icelltype=0, k=1.0)
    heads = [[(0, i, 0), 1.0 + i / 7] for i in range(4)]
    Chd(parent=gwf, stress_period_data={0: heads, 1: heads[:2]})
    rates = {k: [[(2, i, 4), -(i + 1) / 10 - k] for i in range(4)] for k in (0, 1)}
    Wel(parent=gwf, stress_period_data=rates)
    Oc(parent=gwf, head_file="gwf.hds", stress_period_data={0: [("SAVE", "HEAD", "ALL")]})
    sim.write(context=WriteContext(list_format=fmt))
    sim.run()

    lazy = Simulation.load(ws / "mfsim.nam", chunks="auto")
    chd, wel = lazy.models[0].chd[0], lazy.models[0].wel[0]
    assert all(_is_lazy(rows) for p in (chd, wel) for rows in p.stress_period_data.values())
    chd.stress_period_data[0][1].head = 1.0 + 1 / 7
    first = wel.stress_period_data[0]

    def later(start, stop):
        columns = first[start:stop].columns
        return {**columns, "q": columns["q"] - 1.0}

    wel.stress_period_data[1] = LazyTable(Row, len(first), later)
    lazy.workspace = out
    lazy.write()
    lazy.run()
    assert (ws / "gwf.hds").read_bytes() == (out / "gwf.hds").read_bytes()
