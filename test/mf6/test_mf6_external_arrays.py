"""Tests for writing arrays to files of their own, as OPEN/CLOSE, text or
binary."""

import struct
import textwrap
import warnings
from pathlib import Path

import numpy as np
import pytest

from flopy4.mf6.external import ExternalFileError
from flopy4.mf6.gwf import Chd, Dis, Gwf, Ic, Npf, Oc
from flopy4.mf6.gwf.rcha import Rcha
from flopy4.mf6.ims import Ims
from flopy4.mf6.load_context import LoadContext
from flopy4.mf6.simulation import Simulation
from flopy4.mf6.utils.time import Time
from flopy4.mf6.write_context import ArrayIO, WriteContext, array_hash


def _lines(path: Path, *words: str) -> list[str]:
    return [ln.strip() for ln in path.read_text().splitlines() if any(w in ln for w in words)]


@pytest.fixture
def loaded_dis(tmp_path):
    """A DIS whose arrays are in files: one beside it, one outside its
    workspace, one per layer of a LAYERED array."""
    ws, data = tmp_path / "ws", tmp_path / "data"
    ws.mkdir()
    data.mkdir()
    (ws / "delr.txt").write_text("1 2 3\n")
    (data / "top.txt").write_text("5 6 7\n")
    (ws / "botm2.txt").write_text("-2 -3 -4\n")
    (ws / "m.dis").write_text(
        textwrap.dedent("""\
            BEGIN DIMENSIONS
              NLAY 2
              NROW 1
              NCOL 3
            END DIMENSIONS
            BEGIN GRIDDATA
              DELR
                OPEN/CLOSE delr.txt IPRN 2
              DELC
                CONSTANT 1.0
              TOP
                OPEN/CLOSE ../data/top.txt
              BOTM LAYERED
                INTERNAL
                  0.0 -1.0 0.5
                OPEN/CLOSE botm2.txt
            END GRIDDATA
        """)
    )
    dis = Dis.load(ws / "m.dis", context=LoadContext(workspace=ws))
    out = tmp_path / "out"
    out.mkdir()
    dis.filename = str(out / "out.dis")
    return dis, out


def test_load_records_files(loaded_dis):
    dis, _ = loaded_dis
    assert dis.write_context.arrays == {
        "delr": ArrayIO(iprn=2, path=Path("delr.txt"), format="open/close", layered=False),
        "delc": ArrayIO(format="constant", layered=False),
        "top": ArrayIO(path=Path("../data/top.txt"), format="open/close", layered=False),
        "botm": ArrayIO(layered=True),
        ("botm", 0): ArrayIO(format="internal"),
        ("botm", 1): ArrayIO(path=Path("botm2.txt"), format="open/close"),
    }


def test_write_keeps_files(loaded_dis):
    """Loaded files are written back as files, a LAYERED array's per
    layer; one outside the workspace is copied in, with a warning."""
    dis, out = loaded_dis
    with pytest.warns(UserWarning, match="top.txt is outside"):
        dis.write()
    assert _lines(dis.path, "OPEN/CLOSE", "INTERNAL") == [
        "OPEN/CLOSE delr.txt IPRN 2",
        "OPEN/CLOSE top.txt",
        "INTERNAL",
        "OPEN/CLOSE botm2.txt",
    ]
    assert (out / "delr.txt").read_text().split() == ["1.0", "2.0", "3.0"]
    assert (out / "top.txt").read_text().split() == ["5.0", "6.0", "7.0"]
    assert (out / "botm2.txt").read_text().split() == ["-2.0", "-3.0", "-4.0"]


def test_write_file_with_edited_values(loaded_dis):
    """A file holds the array's values when written, not when loaded."""
    dis, out = loaded_dis
    dis.delr[:] = 9.0
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        dis.write()
    assert (out / "delr.txt").read_text().split() == ["9.0"] * 3


def test_internal_overrides_loaded_files(loaded_dis):
    """A higher context's array_format="internal" beats loaded paths."""
    dis, out = loaded_dis
    dis.write(context=WriteContext(array_format="internal"))
    assert _lines(dis.path, "OPEN/CLOSE") == []
    assert not (out / "delr.txt").exists()


def test_array_path_beats_whole_write_format_of_same_context(loaded_dis):
    dis, out = loaded_dis
    dis.write_context = None
    dis.write(context=WriteContext(array_format="internal", arrays={"delr": ArrayIO(path="d.txt")}))
    assert _lines(dis.path, "OPEN/CLOSE") == ["OPEN/CLOSE d.txt"]


def test_open_close_writes_every_array(loaded_dis):
    """array_format="open/close" writes each array to a file named for its
    component and field, and each layer of a layered one to its own."""
    dis, out = loaded_dis
    dis.write_context = None
    dis.write(context=WriteContext(array_format="open/close"))
    assert _lines(dis.path, "OPEN/CLOSE") == [
        "OPEN/CLOSE out_dis_delr.txt",
        "OPEN/CLOSE out_dis_delc.txt",
        "OPEN/CLOSE out_dis_top.txt",
        "OPEN/CLOSE out_dis_botm_l1.txt",
        "OPEN/CLOSE out_dis_botm_l2.txt",
    ]
    assert (out / "out_dis_botm_l1.txt").read_text().split() == ["0.0", "-1.0", "0.5"]


def test_whole_array_path_for_layered_array(tmp_path):
    """A layered array's whole-array path holds every layer, not LAYERED."""
    dis = Dis(nlay=2, nrow=1, ncol=2, delr=1.0, delc=1.0, top=1.0, botm=[0.0, 0.5, -1.0, -2.0])
    dis.filename = str(tmp_path / "m.dis")
    dis.write_context = WriteContext(arrays={"botm": ArrayIO(path="botm.txt")})
    dis.write()
    assert _lines(dis.path, "BOTM", "OPEN/CLOSE") == ["BOTM", "OPEN/CLOSE botm.txt"]
    assert np.loadtxt(tmp_path / "botm.txt").tolist() == [[0.0, 0.5], [-1.0, -2.0]]


@pytest.fixture
def shared_rcha(tmp_path):
    """RCHA periods 1 and 3 from one file."""
    ws = tmp_path / "ws"
    ws.mkdir()
    (ws / "rch.txt").write_text("0.1 0.1 0.1 0.1\n")
    (ws / "m.rcha").write_text(
        textwrap.dedent("""\
            BEGIN OPTIONS
              READASARRAYS
            END OPTIONS
            BEGIN PERIOD 1
             RECHARGE
              OPEN/CLOSE rch.txt
            END PERIOD 1
            BEGIN PERIOD 3
             RECHARGE
              OPEN/CLOSE rch.txt
            END PERIOD 3
        """)
    )
    rcha = Rcha.load(ws / "m.rcha", dims={"nlay": 1, "nodes": 4}, context=LoadContext(workspace=ws))
    out = tmp_path / "out"
    out.mkdir()
    rcha.filename = str(out / "out.rcha")
    return rcha


def test_shared_file_kept_while_arrays_agree(shared_rcha):
    shared_rcha.write()
    assert _lines(shared_rcha.path, "OPEN/CLOSE") == ["OPEN/CLOSE rch.txt"] * 2


def test_load_records_hashes(shared_rcha):
    io = shared_rcha.write_context.arrays[("recharge", 0)]
    assert io.hash == array_hash([0.1] * 4)
    assert io == ArrayIO(path=Path("rch.txt"), format="open/close", layered=False)


def test_shared_file_kept_by_unchanged_arrays(shared_rcha):
    """Edit one period of a shared file and it's written inline, with a
    warning naming it; the unchanged period keeps the file."""
    shared_rcha.recharge[0][:] = 0.5
    with pytest.warns(UserWarning, match="period 1 changed since loaded"):
        shared_rcha.write()
    assert _lines(shared_rcha.path, "OPEN/CLOSE", "CONSTANT") == [
        "CONSTANT 0.5",
        "OPEN/CLOSE rch.txt",
    ]
    assert (shared_rcha.path.parent / "rch.txt").read_text().split() == ["0.1"] * 4


def test_shared_file_inlined_when_every_array_changed(shared_rcha):
    """With no array as loaded, the writer can't tell which holds the
    file's values: every array using it is written inline."""
    shared_rcha.recharge[0][:] = 0.5
    shared_rcha.recharge[2][:] = 0.7
    with pytest.warns(UserWarning, match="period 1, rcha.recharge period 3 use this file"):
        shared_rcha.write()
    assert _lines(shared_rcha.path, "OPEN/CLOSE") == []
    assert _lines(shared_rcha.path, "CONSTANT") == ["CONSTANT 0.5", "CONSTANT 0.7"]


def test_strict_raises_on_disagreeing_shared_file(shared_rcha):
    shared_rcha.recharge[0][:] = 0.5
    with pytest.raises(ExternalFileError, match="changed since loaded"):
        shared_rcha.write(context=WriteContext(strict=True))
    assert not (shared_rcha.path.parent / "rch.txt").exists()


def test_strict_raises_on_outside_file(loaded_dis):
    dis, out = loaded_dis
    with pytest.raises(ExternalFileError, match="top.txt is outside"):
        dis.write(context=WriteContext(strict=True))
    assert not (out / "delr.txt").exists()
    assert not dis.path.exists()


def test_shared_outside_file_copied_once(tmp_path):
    """Arrays sharing a file outside the workspace share one copy in it;
    another outside file with the same name gets a suffix."""
    ws = tmp_path / "ws"
    for d in ("ws", "a", "b"):
        (tmp_path / d).mkdir()
    (tmp_path / "a" / "rch.txt").write_text("0.1 0.1 0.1 0.1\n")
    (tmp_path / "b" / "rch.txt").write_text("0.2 0.2 0.2 0.2\n")
    (ws / "m.rcha").write_text(
        textwrap.dedent("""\
            BEGIN OPTIONS
              READASARRAYS
            END OPTIONS
            BEGIN PERIOD 1
             RECHARGE
              OPEN/CLOSE ../a/rch.txt
            END PERIOD 1
            BEGIN PERIOD 2
             RECHARGE
              OPEN/CLOSE ../a/rch.txt
            END PERIOD 2
            BEGIN PERIOD 3
             RECHARGE
              OPEN/CLOSE ../b/rch.txt
            END PERIOD 3
        """)
    )
    rcha = Rcha.load(ws / "m.rcha", dims={"nlay": 1, "nodes": 4}, context=LoadContext(workspace=ws))
    out = tmp_path / "out"
    out.mkdir()
    rcha.filename = str(out / "out.rcha")
    with pytest.warns(UserWarning, match="outside"):
        rcha.write()
    assert _lines(rcha.path, "OPEN/CLOSE") == [
        "OPEN/CLOSE rch.txt",
        "OPEN/CLOSE rch.txt",
        "OPEN/CLOSE rch_1.txt",
    ]
    assert (out / "rch_1.txt").read_text().split() == ["0.2"] * 4


@pytest.fixture
def scaled_rcha(tmp_path):
    """RCHA periods 1 and 2 from one file, scaled by different FACTORs."""
    ws = tmp_path / "ws"
    ws.mkdir()
    (ws / "rch.txt").write_text("1.0 2.0 3.0 4.0\n")
    (ws / "m.rcha").write_text(
        textwrap.dedent("""\
            BEGIN OPTIONS
              READASARRAYS
            END OPTIONS
            BEGIN PERIOD 1
             RECHARGE
              OPEN/CLOSE rch.txt FACTOR 0.5
            END PERIOD 1
            BEGIN PERIOD 2
             RECHARGE
              OPEN/CLOSE rch.txt FACTOR 2.0 IPRN 1
            END PERIOD 2
        """)
    )
    rcha = Rcha.load(ws / "m.rcha", dims={"nlay": 1, "nodes": 4}, context=LoadContext(workspace=ws))
    out = tmp_path / "out"
    out.mkdir()
    rcha.filename = str(out / "out.rcha")
    return rcha


def test_load_applies_factor(scaled_rcha):
    """The values are scaled by the FACTOR, which isn't kept."""
    assert np.ravel(scaled_rcha.recharge[0]).tolist() == [0.5, 1.0, 1.5, 2.0]
    assert np.ravel(scaled_rcha.recharge[1]).tolist() == [2.0, 4.0, 6.0, 8.0]
    io = scaled_rcha.write_context.arrays[("recharge", 1)]
    assert io == ArrayIO(iprn=1, path=Path("rch.txt"), format="open/close", layered=False)
    assert io.hash == array_hash([2.0, 4.0, 6.0, 8.0])


def test_load_factor_as_mf6(tmp_path):
    """As MF6 reads them: no-data values aren't scaled, and a zero FACTOR
    doesn't scale."""
    (tmp_path / "m.rcha").write_text(
        textwrap.dedent("""\
            BEGIN OPTIONS
              READASARRAYS
            END OPTIONS
            BEGIN PERIOD 1
             RECHARGE
              INTERNAL FACTOR 2.0
                1.0 3.0e30 3.0 4.0
            END PERIOD 1
            BEGIN PERIOD 2
             RECHARGE
              INTERNAL FACTOR 0.0
                1.0 2.0 3.0 4.0
            END PERIOD 2
        """)
    )
    rcha = Rcha.load(
        tmp_path / "m.rcha", dims={"nlay": 1, "nodes": 4}, context=LoadContext(workspace=tmp_path)
    )
    assert np.ravel(rcha.recharge[0]).tolist() == [2.0, 3e30, 6.0, 8.0]
    assert np.ravel(rcha.recharge[1]).tolist() == [1.0, 2.0, 3.0, 4.0]


def test_load_factor_as_mf6_integer_and_external(tmp_path):
    """An integer array scales by an integer FACTOR, unless it's zero, and
    any other FACTOR is an error, as in MF6. An OPEN/CLOSE file's no-data
    values aren't scaled either."""

    def load(irch, recharge="INTERNAL FACTOR 2.0\n    1.0 2.0 3.0e30 4.0"):
        (tmp_path / "m.rcha").write_text(
            "BEGIN OPTIONS\n  READASARRAYS\nEND OPTIONS\n"
            f"BEGIN PERIOD 1\n IRCH\n  {irch}\n RECHARGE\n  {recharge}\nEND PERIOD 1\n"
        )
        return Rcha.load(
            tmp_path / "m.rcha",
            dims={"nlay": 2, "nodes": 8},
            context=LoadContext(workspace=tmp_path),
        )

    # IRCH holds 0-based layers
    assert np.ravel(load("INTERNAL FACTOR 0\n    1 2 2 1").irch[0]).tolist() == [0, 1, 1, 0]
    assert np.ravel(load("INTERNAL FACTOR 2\n    1 1 1 1").irch[0]).tolist() == [1, 1, 1, 1]
    for factor in ("2.0", "0.5"):
        with pytest.raises(ValueError, match="integer array FACTOR must be an integer"):
            load(f"INTERNAL FACTOR {factor}\n    1 1 1 1")

    (tmp_path / "rch.txt").write_text("1.0 2.0 3.0e30 4.0\n")
    rcha = load("CONSTANT 1", "OPEN/CLOSE rch.txt FACTOR 2.0")
    assert np.ravel(rcha.recharge[0]).tolist() == [2.0, 4.0, 3e30, 8.0]


def test_factored_shared_file_inlined(scaled_rcha):
    """Periods scaling one file by different factors hold different
    values, so can't share it: they're written inline."""
    with pytest.warns(UserWarning, match="hold different values; writing them inline"):
        scaled_rcha.write()
    assert _lines(scaled_rcha.path, "OPEN/CLOSE") == []
    assert not (scaled_rcha.path.parent / "rch.txt").exists()


def test_factored_shared_file_apart(scaled_rcha):
    """With an "open/close" `array_format`, they're each written to a file
    of their own instead, and load back the same."""
    with pytest.warns(UserWarning, match="writing .*period 1 to out_rcha_recharge_p1.txt"):
        scaled_rcha.write(context=WriteContext(array_format="open/close"))
    assert _lines(scaled_rcha.path, "OPEN/CLOSE") == [
        "OPEN/CLOSE out_rcha_recharge_p1.txt",
        "OPEN/CLOSE out_rcha_recharge_p2.txt IPRN 1",
    ]
    out = scaled_rcha.path.parent
    assert not (out / "rch.txt").exists()
    dims = {"nlay": 1, "nodes": 4}
    again = Rcha.load(scaled_rcha.path, dims=dims, context=LoadContext(workspace=out))
    for kper in (0, 1):
        assert np.array_equal(again.recharge[kper], scaled_rcha.recharge[kper])


def test_edited_array_apart(shared_rcha):
    """Of arrays sharing a file, one edited since loaded goes to a file of
    its own with an "open/close" `array_format`; the others keep it."""
    shared_rcha.recharge[0][:] = 0.5
    with pytest.warns(UserWarning, match="period 1 changed since loaded"):
        shared_rcha.write(context=WriteContext(array_format="open/close"))
    assert _lines(shared_rcha.path, "OPEN/CLOSE") == [
        "OPEN/CLOSE out_rcha_recharge_p1.txt",
        "OPEN/CLOSE rch.txt",
    ]
    out = shared_rcha.path.parent
    assert (out / "out_rcha_recharge_p1.txt").read_text().split() == ["0.5"] * 4
    assert (out / "rch.txt").read_text().split() == ["0.1"] * 4


_HEADER = struct.Struct("<iidd16siii")


def _write_bin(path: Path, values, dtype="<f8", shape=(1, 1, 1)) -> None:
    ncol, nrow, ilay = shape
    header = _HEADER.pack(1, 1, 1.0, 1.0, b"ARRAY".rjust(16), ncol, nrow, ilay)
    path.write_bytes(header + np.asarray(values, dtype=dtype).tobytes())


def _read_bin(path: Path, dtype="<f8") -> tuple[tuple, np.ndarray]:
    data = path.read_bytes()
    return _HEADER.unpack(data[: _HEADER.size]), np.frombuffer(data[_HEADER.size :], dtype=dtype)


@pytest.fixture
def binary_dis(tmp_path):
    """A DIS with binary files: a whole 3-D array after one header (whose
    sizes are a layer's, as MF6 only logs them), and an integer array."""
    ws = tmp_path / "ws"
    ws.mkdir()
    _write_bin(ws / "botm.bin", [0.0, -1.0, 0.5, -2.0, -3.0, -4.0], shape=(3, 1, 1))
    _write_bin(ws / "idomain.bin", [1, 1, 0, 1, 1, 1], dtype="<i4", shape=(3, 1, 1))
    (ws / "m.dis").write_text(
        textwrap.dedent("""            BEGIN DIMENSIONS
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
                CONSTANT 1.0
              BOTM
                OPEN/CLOSE botm.bin (BINARY) IPRN 3
              IDOMAIN
                OPEN/CLOSE idomain.bin (BINARY)
            END GRIDDATA
        """)
    )
    dis = Dis.load(ws / "m.dis", context=LoadContext(workspace=ws))
    out = tmp_path / "out"
    out.mkdir()
    dis.filename = str(out / "out.dis")
    return dis, out


def test_load_binary_files(binary_dis):
    """A binary file's every value is read, not the header's sizes' worth."""
    dis, _ = binary_dis
    assert np.ravel(dis.botm).tolist() == [0.0, -1.0, 0.5, -2.0, -3.0, -4.0]
    assert np.ravel(dis.idomain).tolist() == [1, 1, 0, 1, 1, 1]
    assert dis.write_context.arrays == {
        "delr": ArrayIO(format="constant", layered=False),
        "delc": ArrayIO(format="constant", layered=False),
        "top": ArrayIO(format="constant", layered=False),
        "botm": ArrayIO(iprn=3, path=Path("botm.bin"), format="binary", layered=False),
        "idomain": ArrayIO(path=Path("idomain.bin"), format="binary", layered=False),
    }


def test_write_keeps_binary_files(binary_dis):
    dis, out = binary_dis
    dis.write()
    assert _lines(dis.path, "OPEN/CLOSE") == [
        "OPEN/CLOSE botm.bin (BINARY) IPRN 3",
        "OPEN/CLOSE idomain.bin (BINARY)",
    ]
    header, values = _read_bin(out / "botm.bin")
    assert header == (1, 1, 1.0, 1.0, b"BOTM".rjust(16), 3, 1, 2)
    assert values.tolist() == [0.0, -1.0, 0.5, -2.0, -3.0, -4.0]
    _, values = _read_bin(out / "idomain.bin", dtype="<i4")
    assert values.tolist() == [1, 1, 0, 1, 1, 1]
    again = Dis.load(dis.path, context=LoadContext(workspace=out))
    assert np.array_equal(again.botm, dis.botm)
    assert np.array_equal(again.idomain, dis.idomain)


def test_open_close_writes_loaded_binary_files_as_text(binary_dis):
    dis, out = binary_dis
    dis.write(context=WriteContext(array_format="open/close"))
    assert _lines(dis.path, "OPEN/CLOSE")[-2:] == [
        "OPEN/CLOSE botm.bin IPRN 3",
        "OPEN/CLOSE idomain.bin",
    ]
    assert (out / "idomain.bin").read_text().split() == ["1", "1", "0", "1", "1", "1"]


def test_inline_format_beats_loaded_files(binary_dis):
    """A higher context's inline format drops loaded paths and formats:
    "constant" lets the writer choose CONSTANT, "internal" doesn't."""
    dis, _ = binary_dis
    dis.write(context=WriteContext(array_format="constant"))
    assert _lines(dis.path, "OPEN/CLOSE", "CONSTANT", "INTERNAL") == [
        "CONSTANT 1.0",
        "CONSTANT 1.0",
        "CONSTANT 1.0",
        "INTERNAL IPRN 3",
        "INTERNAL",
    ]
    dis.write(context=WriteContext(array_format="internal"))
    assert _lines(dis.path, "OPEN/CLOSE", "CONSTANT", "INTERNAL") == ["INTERNAL"] * 3 + [
        "INTERNAL IPRN 3",
        "INTERNAL",
    ]


def test_binary_writes_every_array_to_a_binary_file(tmp_path):
    """array_format="binary" writes each array to a binary file named for
    its component and field, a layered array's a file per layer."""
    dis = Dis(nlay=2, nrow=1, ncol=2, delr=1.0, delc=1.0, top=1.0, botm=[0.0, 0.5, -1.0, -2.0])
    dis.filename = str(tmp_path / "m.dis")
    dis.write(context=WriteContext(array_format="binary"))
    assert _lines(dis.path, "OPEN/CLOSE") == [
        "OPEN/CLOSE m_dis_delr.bin (BINARY)",
        "OPEN/CLOSE m_dis_delc.bin (BINARY)",
        "OPEN/CLOSE m_dis_top.bin (BINARY)",
        "OPEN/CLOSE m_dis_botm_l1.bin (BINARY)",
        "OPEN/CLOSE m_dis_botm_l2.bin (BINARY)",
    ]
    header, values = _read_bin(tmp_path / "m_dis_botm_l2.bin")
    assert header == (1, 1, 1.0, 1.0, b"BOTM".rjust(16), 2, 1, 2)
    assert values.tolist() == [-1.0, -2.0]
    again = Dis.load(dis.path, context=LoadContext(workspace=tmp_path))
    assert np.array_equal(again.botm, dis.botm)


def test_binary_threshold(tmp_path):
    """With a threshold, only arrays bigger than it are written binary."""
    dis = Dis(
        nlay=2, nrow=1, ncol=2, delr=[1.0, 2.0], delc=1.0, top=1.0, botm=[0.0, 0.5, -1.0, -2.0]
    )
    dis.filename = str(tmp_path / "m.dis")
    # delr, top and a layer of botm are 16 bytes each, delc 8
    dis.write(context=WriteContext(array_format="binary", binary_threshold=15))
    assert _lines(dis.path, "OPEN/CLOSE") == [
        "OPEN/CLOSE m_dis_delr.bin (BINARY)",
        "OPEN/CLOSE m_dis_top.bin (BINARY)",
        "OPEN/CLOSE m_dis_botm_l1.bin (BINARY)",
        "OPEN/CLOSE m_dis_botm_l2.bin (BINARY)",
    ]
    dis.write(context=WriteContext(array_format="binary", binary_threshold=16))
    assert _lines(dis.path, "OPEN/CLOSE") == []


def test_array_format_beats_context_format(tmp_path):
    """An array's own format beats its context's array_format."""
    dis = Dis(nlay=1, nrow=1, ncol=2, delr=1.0, delc=1.0, top=1.0, botm=0.0)
    dis.filename = str(tmp_path / "m.dis")
    dis.write(
        context=WriteContext(
            array_format="binary",
            arrays={"top": ArrayIO(format="open/close"), "delr": ArrayIO(format="internal")},
        )
    )
    assert _lines(dis.path, "OPEN/CLOSE", "INTERNAL") == [
        "INTERNAL",
        "OPEN/CLOSE m_dis_delc.bin (BINARY)",
        "OPEN/CLOSE m_dis_top.txt",
        "OPEN/CLOSE m_dis_botm.bin (BINARY)",
    ]


def test_array_binary_without_path(tmp_path):
    """ArrayIO(format="binary") alone writes the array to a binary file."""
    dis = Dis(nlay=1, nrow=1, ncol=2, delr=1.0, delc=1.0, top=1.0, botm=0.0)
    dis.filename = str(tmp_path / "m.dis")
    dis.write_context = WriteContext(arrays={"top": ArrayIO(format="binary")})
    dis.write()
    assert _lines(dis.path, "OPEN/CLOSE") == ["OPEN/CLOSE m_dis_top.bin (BINARY)"]


def test_shared_file_binary_and_text_inlined(tmp_path):
    """Arrays sharing a file must agree on binary, or go inline."""
    dis = Dis(nlay=1, nrow=2, ncol=2, delr=1.0, delc=1.0, top=1.0, botm=0.0)
    dis.filename = str(tmp_path / "m.dis")
    dis.write_context = WriteContext(
        arrays={
            "delr": ArrayIO(path="a.dat", format="binary"),
            "delc": ArrayIO(path="a.dat"),
        }
    )
    with pytest.warns(UserWarning, match="aren.t all binary or all text"):
        dis.write()
    assert _lines(dis.path, "OPEN/CLOSE") == []


def _sim(workspace: Path) -> Simulation:
    sim = Simulation(
        name="sim",
        workspace=workspace,
        tdis=Time(perlen=[1.0], nstp=[1]),
        solutiongroup=[
            Ims(
                models=["gwf"],
                outer_dvclose=1e-9,
                outer_maximum=100,
                inner_maximum=300,
                inner_dvclose=1e-9,
                linear_acceleration="cg",
            )
        ],
    )
    dis = Dis(
        nlay=2,
        nrow=3,
        ncol=4,
        delr=[1.0, 2.0, 3.0, 4.0],
        delc=1.0,
        top=10.0,
        botm=np.repeat([5.0, 0.0], 12) + np.tile(np.linspace(0, 0.3, 12), 2),
    )
    gwf = Gwf(parent=sim, name="gwf", dis=dis)
    Ic(parent=gwf, strt=10.0)
    Npf(parent=gwf, k=np.linspace(1.0, 2.0, 24), icelltype=0)
    Chd(parent=gwf, stress_period_data={0: [[(0, 0, 0), 10.0], [(1, 2, 3), 2.0]]})
    Oc(parent=gwf, head_file="gwf.hds", stress_period_data={0: [("SAVE", "HEAD", "LAST")]})
    return sim


def test_load_open_close_as_mf6_reads_it(tmp_path):
    """A file MF6 reads, with D exponents, repeat counts and trailing
    values, loads the same; one with too few values doesn't."""
    (tmp_path / "botm.txt").write_text("-1d0, 2*-2.5D0\n3*-3 -4 -5\n")
    (tmp_path / "idomain.txt").write_text("6*1 extra text\n")
    (tmp_path / "top.txt").write_text("1 2\n")
    dis_text = textwrap.dedent("""\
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
            {top}
          BOTM
            OPEN/CLOSE botm.txt FACTOR 2
          IDOMAIN
            OPEN/CLOSE idomain.txt
        END GRIDDATA
    """)
    (tmp_path / "m.dis").write_text(dis_text.format(top="CONSTANT 0.0"))
    dis = Dis.load(tmp_path / "m.dis", context=LoadContext(workspace=tmp_path))
    assert np.ravel(dis.botm).tolist() == [-2.0, -5.0, -5.0, -6.0, -6.0, -6.0]
    assert np.ravel(dis.idomain).tolist() == [1] * 6

    (tmp_path / "m.dis").write_text(dis_text.format(top="OPEN/CLOSE top.txt"))
    with pytest.raises(ValueError, match="top.txt: expected 3 values, got 2"):
        Dis.load(tmp_path / "m.dis", context=LoadContext(workspace=tmp_path))


def test_mf6_reads_open_close_arrays(function_tmpdir):
    """MF6 runs a simulation written with every array in a file of its own
    and gets the same heads as from the inline write."""
    inline, external = function_tmpdir / "inline", function_tmpdir / "external"
    sim = _sim(inline)
    sim.write()
    sim.run()
    sim = _sim(external)
    sim.write(context=WriteContext(array_format="open/close"))
    assert "OPEN/CLOSE gwf_npf_k_l2.txt" in (external / "gwf.npf").read_text()
    assert "OPEN/CLOSE gwf_dis_botm_l2.txt" in (external / "gwf.dis").read_text()
    sim.run()
    assert (inline / "gwf.hds").read_bytes() == (external / "gwf.hds").read_bytes()


def test_mf6_reads_binary_arrays(function_tmpdir):
    """MF6 runs a simulation written with every array in a binary file of
    its own and gets the same heads as from the inline write."""
    inline, binary = function_tmpdir / "inline", function_tmpdir / "binary"
    sim = _sim(inline)
    sim.write()
    sim.run()
    sim = _sim(binary)
    sim.write(context=WriteContext(array_format="binary"))
    assert "OPEN/CLOSE gwf_npf_k_l2.bin (BINARY)" in (binary / "gwf.npf").read_text()
    assert "OPEN/CLOSE gwf_dis_botm_l2.bin (BINARY)" in (binary / "gwf.dis").read_text()
    sim.run()
    assert (inline / "gwf.hds").read_bytes() == (binary / "gwf.hds").read_bytes()


def test_layered_array_of_a_non_grid_package(tmp_path):
    """A layered grid array of a package other than the grid's is written a
    record per layer, as the grid's are, and a layer's own settings apply."""
    sim = _sim(tmp_path)
    npf = sim["gwf"].npf
    npf.k = np.repeat([1.0, 2.0], 12)
    npf.write_context = WriteContext(arrays={("k", 1): ArrayIO(path="k2.txt")})
    sim.write()
    assert _lines(tmp_path / "gwf.npf", "K", "CONSTANT 1.0", "OPEN/CLOSE") == [
        "K LAYERED",
        "CONSTANT 1.0",
        "OPEN/CLOSE k2.txt",
    ]
    assert (tmp_path / "k2.txt").read_text().split() == ["2.0"] * 12


@pytest.mark.parametrize(
    "k",
    [
        ["K LAYERED", "CONSTANT 1.0", "CONSTANT 2.0"],
        ["K", "INTERNAL", " ".join(["1.0"] * 12 + ["2.0"] * 12)],
    ],
    ids=["layered", "whole"],
)
def test_loaded_grid_array_of_a_non_grid_package(tmp_path, k):
    """A grid array of a package other than the grid's is written as it was
    read, a record per layer or one for the whole array."""
    sim = _sim(tmp_path)
    sim.write()
    path = tmp_path / "gwf.npf"
    text = path.read_text()
    path.write_text(text[: text.index(" K")] + "\n".join(k) + "\nEND GRIDDATA\n")
    sim = Simulation.load(tmp_path / "mfsim.nam")
    sim.workspace = tmp_path / "out"
    sim.write()
    headers = [ln for ln in k if ln[0].isalpha()]
    assert _lines(tmp_path / "out" / "gwf.npf", "K", "CONSTANT", "INTERNAL")[1:] == headers
