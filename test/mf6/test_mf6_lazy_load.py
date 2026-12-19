"""Loading arrays in files of their own lazily, and writing them back."""

import copy
import pickle
import tracemalloc
import warnings
from pathlib import Path

import numpy as np
import pytest

from flopy4.mf6.external import ExternalFileError
from flopy4.mf6.gwf import Dis, Gwf, Ic, Npf
from flopy4.mf6.gwf.disu import Disu
from flopy4.mf6.gwf.disv import Disv
from flopy4.mf6.gwf.rcha import Rcha
from flopy4.mf6.gwf.welg import Welg
from flopy4.mf6.lazy import is_lazy
from flopy4.mf6.lazy_load import ArrayFile
from flopy4.mf6.load_context import LoadContext
from flopy4.mf6.write_context import ArrayIO, WriteContext

dask = pytest.importorskip("dask")
da = pytest.importorskip("dask.array")

NLAY, NROW, NCOL = 3, 4, 5
NCPL = NROW * NCOL
NODES = NLAY * NCPL
DIMS = {"nlay": NLAY, "nrow": NROW, "ncol": NCOL, "ncpl": NCPL, "nodes": NODES}
FILES = ["open/close", "binary"]


@pytest.fixture(autouse=True)
def synchronous():
    with dask.config.set(scheduler="synchronous"):
        yield


@pytest.fixture
def reads(monkeypatch):
    """The reads of array files: each one's name, start and stop."""
    found = []
    read = ArrayFile.read

    def counted(self, start, stop):
        found.append((self.path.name, start, stop))
        return read(self, start, stop)

    monkeypatch.setattr(ArrayFile, "read", counted)
    return found


def _binary(path, values):
    """An MF6 binary array file: a 52-byte header, then the values."""
    values = np.asarray(values)
    dtype = "<i4" if values.dtype.kind == "i" else "<f8"
    path.write_bytes(bytes(52) + values.astype(dtype).tobytes())


def _text(path, values):
    path.write_text(" ".join(map(str, np.ravel(values).tolist())) + "\n")


def _save(path, values, binary):
    (_binary if binary else _text)(path, values)
    return f"OPEN/CLOSE {path.name}" + (" (BINARY)" if binary else "")


@pytest.fixture(params=[False, True], ids=["text", "binary"])
def dis(request, tmp_path):
    """A DIS file with TOP and IDOMAIN in a file each, and BOTM LAYERED: a
    file, a CONSTANT, and a file."""
    ws = tmp_path / "ws"
    ws.mkdir()
    botm = -1.0 - np.arange(NODES) / 7
    idomain = np.ones(NODES, dtype=np.int64)
    idomain[3] = 0

    def save(name, values):
        return _save(ws / f"{name}.dat", values, request.param)

    (ws / "m.dis").write_text(
        f"BEGIN DIMENSIONS\n NLAY {NLAY}\n NROW {NROW}\n NCOL {NCOL}\nEND DIMENSIONS\n"
        "BEGIN GRIDDATA\n DELR\n  CONSTANT 1.0\n DELC\n  CONSTANT 1.0\n"
        f" TOP\n  {save('top', np.arange(NCPL) / 3)}\n"
        " BOTM LAYERED\n"
        f"  {save('botm1', botm[:NCPL])}\n"
        "  CONSTANT -5.0\n"
        f"  {save('botm3', botm[-NCPL:] - 10)}\n"
        f" IDOMAIN\n  {save('idomain', idomain)}\n"
        "END GRIDDATA\n"
    )
    return ws / "m.dis"


def _npf(ws, record, icelltype="CONSTANT 0"):
    (ws / "m.npf").write_text(
        f"BEGIN GRIDDATA\n ICELLTYPE\n  {icelltype}\n K\n  {record}\nEND GRIDDATA\n"
    )
    return ws / "m.npf"


def _load(cls, path, **kwargs):
    """The package in the file, to be written back to it."""
    package = cls.load(path, **kwargs)
    package.filename = path
    return package


def _at(component, directory):
    """The component, to be written in another directory."""
    directory.mkdir(exist_ok=True)
    component.filename = directory / Path(component.filename).name
    return component


def _contents(directory):
    return {p.name: p.read_bytes() for p in directory.iterdir()}


def test_lazy_equals_eager(dis, reads):
    lazy, eager = _load(Dis, dis, chunks="auto"), _load(Dis, dis)
    assert not reads
    for name in ("top", "botm", "idomain"):
        a, b = getattr(lazy, name), getattr(eager, name)
        assert is_lazy(a) and not is_lazy(b)
        assert (a.shape, a.dtype) == (b.shape, b.dtype)
        np.testing.assert_array_equal(a.compute(), b)
    assert lazy.botm.chunks == ((NCPL,) * NLAY,)
    assert not is_lazy(lazy.delr) and not is_lazy(lazy.delc)


@pytest.mark.parametrize("key", [0, -1, 25, slice(18, 43), slice(50, 15, -7), slice(4, 4)])
def test_index(dis, key):
    np.testing.assert_array_equal(
        _load(Dis, dis, chunks="auto").botm[key], _load(Dis, dis).botm[key]
    )


def test_binary_reads_only_the_chunk(tmp_path, reads):
    """A layer's read of a binary file of every layer is only the layer."""
    k = np.arange(NODES) + 0.5
    path = _npf(tmp_path, _save(tmp_path / "k.dat", k, True))
    npf = _load(Npf, path, dims=DIMS, chunks="auto")
    np.testing.assert_array_equal(npf.k[NCPL : 2 * NCPL].compute(), k[NCPL : 2 * NCPL])
    assert reads == [("k.dat", NCPL, 2 * NCPL)]


def test_chunks(tmp_path):
    """A text file of every layer is one chunk; a binary one is chunked
    by layer, as many as asked."""

    def sizes(binary, chunks):
        path = _npf(tmp_path, _save(tmp_path / "k.dat", np.arange(NODES) + 0.5, binary))
        return _load(Npf, path, dims=DIMS, chunks=chunks).k.chunks[0]

    assert sizes(False, "auto") == sizes(False, {"layer": 1}) == (NODES,)
    assert sizes(True, "auto") == sizes(True, {"layer": 1}) == (NCPL,) * NLAY
    assert sizes(True, {"layer": 2}) == (2 * NCPL, NCPL)
    assert sizes(True, {"layer": -1}) == (NODES,)
    with dask.config.set({"array.chunk-size": f"{NCPL * 4}B"}):
        assert sizes(True, "auto") == (NCPL // 2,) * NLAY * 2


@pytest.mark.parametrize("chunks", ["layers", {"row": 1}, {}, 3])
def test_bad_chunks(chunks):
    with pytest.raises(ValueError, match="chunks must be"):
        LoadContext(chunks=chunks)


def test_needs_dask(monkeypatch):
    monkeypatch.setattr("flopy4.mf6.load_context.find_spec", lambda name: None)
    with pytest.raises(ImportError, match="needs dask"):
        LoadContext(chunks="auto")


@pytest.mark.parametrize("binary", [False, True])
def test_factor(tmp_path, binary):
    path = _npf(tmp_path, _save(tmp_path / "k.dat", np.arange(NODES) + 0.5, binary) + " FACTOR 2.5")
    lazy, eager = (_load(Npf, path, dims=DIMS, chunks=c) for c in ("auto", None))
    assert is_lazy(lazy.k)
    np.testing.assert_array_equal(lazy.k.compute(), eager.k)


def test_factor_of_one_is_no_factor(tmp_path, reads):
    path = _npf(tmp_path, _save(tmp_path / "k.dat", np.arange(NODES) + 0.5, True) + " FACTOR 1.0")
    npf = _load(Npf, path, dims=DIMS, chunks="auto")
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        npf.write()
    assert not reads


def test_small_inline_and_constant_arrays_are_read(tmp_path):
    values = " ".join(map(str, range(1, NODES + 1)))
    k = _load(Npf, _npf(tmp_path, f"INTERNAL\n {values}"), dims=DIMS, chunks="auto").k
    assert not is_lazy(k)
    npf = _load(Npf, _npf(tmp_path, "CONSTANT 2.0"), dims=DIMS, chunks="auto")
    assert not is_lazy(npf.k) and not is_lazy(npf.icelltype)


def test_missing_and_short_files_raise_on_load(tmp_path):
    with pytest.raises(FileNotFoundError):
        _load(Npf, _npf(tmp_path, "OPEN/CLOSE k.dat"), dims=DIMS, chunks="auto")
    path = _npf(tmp_path, _save(tmp_path / "k.dat", np.ones(NODES - 1), True))
    with pytest.raises(ValueError, match=f"expected {NODES} values, got {NODES - 1}"):
        _load(Npf, path, dims=DIMS, chunks="auto")


def test_disv_and_disu_index_arrays(tmp_path, reads):
    """Index arrays are 0-based, however read; DISU's JA has a negative
    diagonal. An unchanged one's file is written back as it was."""
    ja = np.array([-1, 2, -2, 1, 3, -3, 2])
    f = {n: _save(tmp_path / f"{n}.dat", v, True) for n, v in {"ja": ja, "bot": -ja / 2.0}.items()}
    (tmp_path / "m.disu").write_text(
        "BEGIN DIMENSIONS\n NODES 3\n NJA 7\nEND DIMENSIONS\nBEGIN GRIDDATA\n"
        f" TOP\n  CONSTANT 9.0\n BOT\n  {f['bot']}\n AREA\n  CONSTANT 1.0\nEND GRIDDATA\n"
        "BEGIN CONNECTIONDATA\n IAC\n  INTERNAL\n   2 3 2\n"
        f" JA\n  {f['ja']}\n IHC\n  CONSTANT 1\n CL12\n  CONSTANT 1.0\n HWVA\n  CONSTANT 1.0\n"
        "END CONNECTIONDATA\n"
    )
    lazy, eager = (_load(Disu, tmp_path / "m.disu", chunks=c) for c in ("auto", None))
    assert is_lazy(lazy.ja) and is_lazy(lazy.bot) and not reads
    np.testing.assert_array_equal(lazy.ja.compute(), eager.ja)
    reads.clear()
    _at(lazy, tmp_path / "out").write()
    assert not reads
    assert (tmp_path / "out" / "ja.dat").read_bytes() == (tmp_path / "ja.dat").read_bytes()


def test_disv(tmp_path, reads):
    records = "".join(
        f"  {_save(tmp_path / f'botm{k}.dat', np.arange(6) - 10.0 * k, k % 2)}\n" for k in (1, 2)
    )
    (tmp_path / "m.disv").write_text(
        "BEGIN DIMENSIONS\n NLAY 2\n NCPL 6\n NVERT 0\nEND DIMENSIONS\n"
        f"BEGIN GRIDDATA\n TOP\n  CONSTANT 9.0\n BOTM LAYERED\n{records}END GRIDDATA\n"
    )
    lazy, eager = (_load(Disv, tmp_path / "m.disv", chunks=c) for c in ("auto", None))
    assert is_lazy(lazy.botm) and not reads
    np.testing.assert_array_equal(lazy.botm.compute(), eager.botm)


def test_write_unchanged_reads_nothing(dis, reads, tmp_path):
    """Writing a loaded component leaves its array files alone in the
    same directory, and copies them to another."""
    d = _load(Dis, dis, chunks="auto")
    files = {p.name: p.read_bytes() for p in dis.parent.glob("*.dat")}
    mtimes = {p: p.stat().st_mtime_ns for p in dis.parent.glob("*.dat")}
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        d.write()
        _at(d, tmp_path / "out").write()
    assert not reads
    assert {p: p.stat().st_mtime_ns for p in mtimes} == mtimes
    assert files.items() <= _contents(tmp_path / "out").items()
    for path in (dis, tmp_path / "out" / "m.dis"):
        again = _load(Dis, path)
        np.testing.assert_array_equal(again.botm, d.botm.compute())
        np.testing.assert_array_equal(again.idomain, d.idomain.compute())
        assert "CONSTANT -5.0" in path.read_text()


@pytest.mark.parametrize("fmt", ["internal", *FILES])
def test_write_in_another_format(dis, fmt, tmp_path):
    """Any format gives the values an eager load's write does."""
    want = _load(Dis, dis)
    d = _at(_load(Dis, dis, chunks="auto"), tmp_path / "out")
    d.write(context=WriteContext(array_format=fmt))
    got = _load(Dis, tmp_path / "out" / "m.dis")
    for name in ("top", "botm", "idomain"):
        np.testing.assert_array_equal(getattr(got, name), getattr(want, name))


def test_float_precision_formats_again(tmp_path):
    path = _npf(tmp_path, _save(tmp_path / "k.dat", np.arange(NODES) + 1 / 3, False))
    npf = _at(_load(Npf, path, dims=DIMS, chunks="auto"), tmp_path / "out")
    npf.write(context=WriteContext(float_precision=2))
    assert (tmp_path / "out" / "k.dat").read_text().split()[:2] == ["3.33e-01", "1.33e+00"]


@pytest.mark.parametrize("binary", [False, True])
def test_derived_array_does_not_overwrite_its_source(tmp_path, binary):
    """An array computed from its own file goes to a new one, and keeps
    its values, however often it's written."""
    k = np.arange(NODES) + 0.5
    path = _npf(tmp_path, _save(tmp_path / "k.dat", k, binary))
    npf = _load(Npf, path, dims=DIMS, chunks="auto")
    npf.k = npf.k * 2
    for _ in range(2):
        with pytest.warns(UserWarning, match="lazily loaded arrays still read"):
            npf.write()
        np.testing.assert_array_equal(npf.k.compute(), k * 2)
        np.testing.assert_array_equal(_load(Npf, path, dims=DIMS).k, k * 2)
    assert sorted(p.name for p in tmp_path.iterdir()) == ["k.dat", "k_1.dat", "m.npf"]


def test_strict_raises_before_overwriting_a_source(tmp_path):
    path = _npf(tmp_path, _save(tmp_path / "k.dat", np.ones(NODES), True))
    npf = _load(Npf, path, dims=DIMS, chunks="auto")
    npf.k = npf.k * 2
    before = _contents(tmp_path)
    with pytest.raises(ExternalFileError, match="still read"):
        npf.write(context=WriteContext(strict=True))
    assert _contents(tmp_path) == before


def test_replaced_array_overwrites_its_file(tmp_path):
    """Once nothing reads the file, it's written to."""
    path = _npf(tmp_path, _save(tmp_path / "k.dat", np.ones(NODES), True))
    npf = _load(Npf, path, dims=DIMS, chunks="auto")
    npf.k = np.full(NODES, 3.0) + np.arange(NODES)
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        npf.write()
    np.testing.assert_array_equal(_load(Npf, path, dims=DIMS).k, npf.k)
    assert sorted(p.name for p in tmp_path.iterdir()) == ["k.dat", "m.npf"]


def test_edit_one_layer(dis):
    """Only an edited layer gets a new file."""
    d = _load(Dis, dis, chunks="auto")
    before = _contents(dis.parent)
    d.botm[2] = -0.5
    want = d.botm.compute()
    with pytest.warns(UserWarning, match="botm1.dat") as caught:
        d.write()
    assert len(caught) == 1
    after = _contents(dis.parent)
    assert set(after) - set(before) == {"botm1_1.dat"}
    assert all(after[n] == before[n] for n in before if n != "m.dis")
    assert "CONSTANT -5.0" in dis.read_text()
    np.testing.assert_array_equal(_load(Dis, dis).botm, want)


@pytest.mark.parametrize("binary", [False, True])
def test_changed_file_raises(tmp_path, binary):
    path = _npf(tmp_path, _save(tmp_path / "k.dat", np.ones(NODES), binary))
    npf = _load(Npf, path, dims=DIMS, chunks="auto")
    _save(tmp_path / "k.dat", np.ones(NODES + 1), binary)
    with pytest.raises(ExternalFileError, match="changed since"):
        npf.k.compute()
    with pytest.raises(ExternalFileError, match="changed since"):
        npf.write()
    with pytest.raises(ExternalFileError, match="changed since"):
        _at(npf, tmp_path / "out").write()
    (tmp_path / "k.dat").unlink()
    with pytest.raises(ExternalFileError, match="deleted since"):
        npf.k.compute()


def _model(ws, strt, k):
    """A model's file records for IC's STRT and NPF's K, loaded lazily."""
    grid = dict(nlay=NLAY, nrow=NROW, ncol=NCOL, delr=1.0, delc=1.0, top=0.0)
    gwf = Gwf(name="m", dis=Dis(**grid, botm=[-1.0, -2.0, -3.0]))
    gwf.ic, gwf.npf = Ic(strt=1.0), Npf(icelltype=0, k=1.0)
    gwf.workspace = ws
    gwf.write()
    (ws / "m.ic").write_text(f"BEGIN GRIDDATA\n STRT\n  {strt}\nEND GRIDDATA\n")
    _npf(ws, k)
    return Gwf.load(ws / gwf.filename, chunks="auto")


def test_packages_sharing_a_file(tmp_path, reads):
    """Two packages' arrays in one file stay so; if one's changed, the
    other keeps it."""
    record = _save(tmp_path / "x.dat", np.arange(NODES) + 0.5, True)
    gwf = _model(tmp_path, record, record)
    assert is_lazy(gwf.ic.strt) and is_lazy(gwf.npf.k) and not reads
    gwf.workspace = tmp_path / "out"
    gwf.write()
    assert not reads
    assert "x.dat" in (tmp_path / "out" / "m.ic").read_text()
    assert "x.dat" in (tmp_path / "out" / "m.npf").read_text()

    gwf.workspace = tmp_path
    gwf.ic.strt = np.arange(NODES) * 3.0  # numpy, but NPF still reads the file
    with pytest.warns(UserWarning):
        gwf.write()
    got = Gwf.load(tmp_path / gwf.filename)
    np.testing.assert_array_equal(got.ic.strt, np.arange(NODES) * 3.0)
    np.testing.assert_array_equal(got.npf.k, np.arange(NODES) + 0.5)


def test_package_derived_from_anothers_file(tmp_path):
    """Writing one package alone doesn't write over a file that another's
    array reads."""
    strt, k = np.arange(NODES) + 0.5, np.arange(NODES) + 9.5
    gwf = _model(
        tmp_path, _save(tmp_path / "s.dat", strt, True), _save(tmp_path / "k.dat", k, True)
    )
    gwf.ic.strt = gwf.npf.k + 1
    gwf.npf.k = np.ones(NODES) + np.arange(NODES)
    with pytest.warns(UserWarning, match="k.dat"):
        gwf.npf.write()
    np.testing.assert_array_equal(gwf.ic.strt.compute(), k + 1)


def test_array_given_to_another_field_is_copied(tmp_path, reads):
    path = _npf(tmp_path, _save(tmp_path / "k.dat", np.arange(NODES) + 0.5, True))
    npf = _load(Npf, path, dims=DIMS, chunks="auto")
    npf.k22 = npf.k
    # not LAYERED, else it's split into a file per layer, so must be read
    context = WriteContext(array_format="binary", arrays={"k22": ArrayIO(layered=False)})
    npf.write(context=context)
    assert not reads
    np.testing.assert_array_equal(_load(Npf, path, dims=DIMS).k22, np.arange(NODES) + 0.5)


@pytest.mark.parametrize("copied", [copy.deepcopy, lambda c: pickle.loads(pickle.dumps(c))])
def test_copies_stay_lazy(tmp_path, reads, copied):
    path = _npf(tmp_path, _save(tmp_path / "k.dat", np.arange(NODES) + 0.5, True))
    npf = _load(Npf, path, dims=DIMS, chunks="auto")
    again = copied(npf)
    assert again == npf == _load(Npf, path, dims=DIMS, chunks="auto")
    _at(again, tmp_path / "out").write()
    assert not reads


@pytest.mark.parametrize("binary", [False, True])
def test_layer_package_periods(tmp_path, reads, binary):
    """RCHA periods in files, two sharing one, and one a CONSTANT."""
    q = _save(tmp_path / "q.dat", np.arange(NCPL) / 1e3, binary)
    irch = _save(tmp_path / "i.dat", np.arange(NCPL) % NLAY + 1, binary)
    (tmp_path / "m.rcha").write_text(
        "BEGIN OPTIONS\n READASARRAYS\nEND OPTIONS\n"
        f"BEGIN PERIOD 1\n IRCH\n  {irch}\n RECHARGE\n  {q}\nEND PERIOD 1\n"
        "BEGIN PERIOD 2\n RECHARGE\n  CONSTANT 0.5\nEND PERIOD 2\n"
        f"BEGIN PERIOD 3\n RECHARGE\n  {q}\nEND PERIOD 3\n"
    )
    lazy, eager = (_load(Rcha, tmp_path / "m.rcha", dims=DIMS, chunks=c) for c in ("auto", None))
    assert not reads
    assert is_lazy(lazy.recharge[0]) and is_lazy(lazy.recharge[2]) and is_lazy(lazy.irch[0])
    assert not is_lazy(lazy.recharge[1])
    for name in ("irch", "recharge"):
        for kper, values in getattr(eager, name).items():
            np.testing.assert_array_equal(getattr(lazy, name)[kper], values)
    reads.clear()
    _at(lazy, tmp_path / "out").write()
    assert not reads
    out = _contents(tmp_path / "out")
    assert set(out) == {"m.rcha", "q.dat", "i.dat"}

    # one of the two sharing a file is changed
    lazy.recharge[2] = lazy.recharge[2] + 1
    with pytest.warns(UserWarning, match="changed since"):
        lazy.write()
    again = _load(Rcha, tmp_path / "out" / "m.rcha", dims=DIMS)
    np.testing.assert_array_equal(again.recharge[0], eager.recharge[0])
    np.testing.assert_array_equal(again.recharge[2], eager.recharge[2] + 1)


def test_grid_package_periods(tmp_path, reads):
    q = np.full(NODES, 3e30)
    q[[2, 27]] = -5.0
    layers = "".join(
        f"  {_save(tmp_path / f'q{k}.dat', q[k * NCPL : (k + 1) * NCPL], k != 1)}\n"
        for k in range(NLAY)
    )
    (tmp_path / "m.welg").write_text(
        "BEGIN OPTIONS\n READARRAYGRID\nEND OPTIONS\n"
        "BEGIN DIMENSIONS\n MAXBOUND 2\nEND DIMENSIONS\n"
        f"BEGIN PERIOD 1\n Q LAYERED\n{layers}END PERIOD 1\nBEGIN PERIOD 3\nEND PERIOD 3\n"
    )
    lazy, eager = (_load(Welg, tmp_path / "m.welg", dims=DIMS, chunks=c) for c in ("auto", None))
    assert is_lazy(lazy.q[0]) and lazy.q[2] is None and not reads
    np.testing.assert_array_equal(lazy.q[0].compute(), eager.q[0])
    _at(lazy, tmp_path / "out").write()
    again = _load(Welg, tmp_path / "out" / "m.welg", dims=DIMS)
    np.testing.assert_array_equal(again.q[0], eager.q[0])


@pytest.mark.parametrize("edited", [False, True])
def test_peak_does_not_grow_with_layers(tmp_path, edited):
    """Loading and rewriting more layers of one size takes no more memory."""
    nrow, ncol = 100, 200
    peaks = []
    for nlay in (8, 32):
        ws = tmp_path / str(nlay)
        ws.mkdir()
        record = _save(ws / "k.dat", np.arange(nlay * nrow * ncol) + 0.5, True)
        icelltype = _save(ws / "i.dat", np.zeros(nlay * nrow * ncol, dtype=int), True)
        dims = {"nlay": nlay, "nrow": nrow, "ncol": ncol, "nodes": nlay * nrow * ncol}

        def run():
            npf = _load(Npf, _npf(ws, record, icelltype), dims=dims, chunks="auto")
            if edited:
                npf.k = npf.k * 2
            _at(npf, ws / "out").write()

        layer = nrow * ncol * 8
        # a write holds up to dask's chunk size: make that one layer
        with dask.config.set({"array.chunk-size": layer}):
            run()
            tracemalloc.start()
            run()
            peaks.append(tracemalloc.get_traced_memory()[1])
            tracemalloc.stop()
    # well under the 24 layers that growing with layers would add, allowing
    # for per-chunk overhead, which varies by platform
    assert peaks[1] - peaks[0] < (32 - 8) * layer / 4


def test_mf6_runs_a_lazily_loaded_simulation(function_tmpdir):
    """MF6 gives the same heads from a simulation as written, and loaded
    lazily and written elsewhere."""
    from flopy4.mf6.gwf import Chd, Oc
    from flopy4.mf6.ims import Ims
    from flopy4.mf6.simulation import Simulation
    from flopy4.mf6.utils.time import Time

    ws, out = function_tmpdir / "ws", function_tmpdir / "out"
    botm = -np.repeat(np.arange(1.0, NLAY + 1), NCPL) - np.arange(NODES) / 1e3
    grid = dict(nlay=NLAY, nrow=NROW, ncol=NCOL, delr=1.0, delc=1.0, top=0.0)
    ims = Ims(models=["gwf"], linear_acceleration="cg")
    sim = Simulation(
        name="sim", workspace=ws, tdis=Time(perlen=[1.0], nstp=[1]), solutiongroup=[ims]
    )
    gwf = Gwf(parent=sim, name="gwf", dis=Dis(**grid, botm=botm))
    Ic(parent=gwf, strt=1.0 + np.arange(NODES) / 1e2)
    Npf(parent=gwf, icelltype=0, k=1.0 + np.arange(NODES) / 10)
    Chd(parent=gwf, stress_period_data={0: [[(0, 0, 0), 1.0], [(2, 3, 4), 0.0]]})
    Oc(parent=gwf, head_file="gwf.hds", stress_period_data={0: [("SAVE", "HEAD", "LAST")]})
    sim.write(context=WriteContext(array_format="binary"))
    sim.run()
    lazy = Simulation.load(ws / "mfsim.nam", chunks="auto")
    model = lazy.models[0]
    assert all(map(is_lazy, (model.dis.botm, model.ic.strt, model.npf.k)))
    lazy.workspace = out
    lazy.write()
    lazy.run()
    assert (ws / "gwf.hds").read_bytes() == (out / "gwf.hds").read_bytes()
