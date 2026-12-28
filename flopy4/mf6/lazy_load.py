"""Arrays and lists read from their OPEN/CLOSE files on request: what
`load` gives a field instead of its values, with `LoadContext.chunks`."""

import hashlib
import os
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import attrs
import numpy as np
import numpy.typing as npt

from flopy4.mf6.codec.reader.transformer.rows import NumberRows
from flopy4.mf6.constants import ROW_BATCH
from flopy4.mf6.external import (
    _BINARY_HEADER,
    ExternalFileError,
    _binary_dtype,
    _binary_list_dtype,
    _binary_rows,
    read_array_file,
)
from flopy4.mf6.item import Item, RowContext, _plannable
from flopy4.mf6.item_table import ItemTable, columns_of, line_widths, read_rows
from flopy4.mf6.lazy import LOADED, Slabs
from flopy4.mf6.lazy_list import LazyTable
from flopy4.mf6.load_context import Chunks


def _check_file(path: Path, size: int, mtime: int) -> None:
    """Raise if a file isn't as it was when loaded."""
    try:
        stat = path.stat()
    except FileNotFoundError:
        raise ExternalFileError(
            f"{path}: deleted since an array or list was loaded from it, so its values are lost"
        ) from None
    if (stat.st_size, stat.st_mtime_ns) != (size, mtime):
        raise ExternalFileError(
            f"{path}: changed since an array or list was loaded from it; load it again"
        )


@attrs.frozen
class ArrayFile:
    """An OPEN/CLOSE array file to read later, as it was when loaded.
    Reading it, or writing it elsewhere, raises if it has changed."""

    path: Path  # absolute, normalized
    dtype: np.dtype
    count: int  # how many values the array takes from it
    binary: bool
    size: int
    mtime: int
    factor: "int | float | None" = None
    index: bool = False  # whether its values are 1-based, the array's 0-based

    @classmethod
    def of(cls, path: Path, dtype: npt.DTypeLike, count: int, binary: bool) -> "ArrayFile":
        """The file at `path`, which must exist, and if binary be long enough."""
        stat = path.stat()
        file = cls(
            Path(os.path.abspath(path)),
            np.dtype(dtype),
            count,
            binary,
            stat.st_size,
            stat.st_mtime_ns,
        )
        if binary:
            if stat.st_size < _BINARY_HEADER.size:
                raise ValueError(f"{path}: too short for an MF6 binary-array header")
            held = (stat.st_size - _BINARY_HEADER.size) // _binary_dtype(dtype).itemsize
            if held < count:
                raise ValueError(f"{path}: expected {count} values, got {held}")
        return file

    @property
    def hash(self) -> str:
        """Identifies the values read from the file, as `ArrayIO.hash`
        does, without reading them."""
        key = (str(self.path), str(self.dtype), self.count, self.binary)
        text = repr((*key, self.size, self.mtime, self.factor))
        return "file:" + hashlib.blake2b(text.encode(), digest_size=16).hexdigest()

    def check(self) -> None:
        """Raise if the file isn't as it was when loaded."""
        _check_file(self.path, self.size, self.mtime)

    def read(self, start: int, stop: int) -> np.ndarray:
        """The array's values from `start` to `stop`. A binary file's
        others aren't read; a text file is read whole."""
        self.check()
        if self.binary:
            dtype = _binary_dtype(self.dtype)
            with self.path.open("rb") as f:
                f.seek(_BINARY_HEADER.size + start * dtype.itemsize)
                values = np.fromfile(f, dtype=dtype, count=stop - start).astype(self.dtype)
        else:
            values = read_array_file(self.path, self.dtype, self.count)[start:stop]
        if self.factor is not None:
            values = values * self.factor
        return from_file_index(values) if self.index else values

    def holds(self, values: Any) -> bool:
        """Whether `values`, as written (1-based if an index), are the
        file's. Compares a few chunks at a time, up to the first that
        differs."""
        if np.prod(values.shape) != self.count:
            return False
        start = 0
        for slab in Slabs(values):
            stop = start + slab.size
            if not np.array_equal(self.read(start, stop) + int(self.index), slab.ravel()):
                return False
            start = stop
        return True


# what a text file of only numbers holds (a comma is a space, a D an E: see
# `rows.NumberRows`)
_NUMBERS = np.zeros(256, bool)
_NUMBERS[list(b"0123456789+-.eEdD, \t\r\n")] = True
_SCAN = 1 << 20  # bytes of a text file scanned at a time


def _blank_comments(data: bytes) -> bytes:
    """Lines of text with comment-only lines as spaces, so they're blank
    and every other line keeps its place."""
    if b"#" not in data and b"!" not in data:
        return data
    return b"\n".join(
        b" " * len(line) if line.lstrip()[:1] in (b"#", b"!") else line
        for line in data.split(b"\n")
    )


def _scan_rows(path: Path) -> tuple[int, tuple[int, ...]] | None:
    """How many rows a text list file has, and where every `ROW_BATCH`th
    starts, and the last ends, in bytes. None if it has anything but
    numbers and comment-only lines, or rows of different lengths."""
    n, at, width = 0, 0, None
    offsets: list[int] = []
    with path.open("rb") as f:
        while data := _blank_comments(f.read(_SCAN) + f.readline()):
            if not _NUMBERS[np.frombuffer(data, np.uint8)].all():
                return None
            counts, starts = line_widths(data.replace(b",", b" "))
            if len(counts):
                width = counts[0] if width is None else width
                if (counts != width).any():
                    return None
                offsets += (at + starts[-n % ROW_BATCH :: ROW_BATCH]).tolist()
                n += len(counts)
            at += len(data)
    return (n, (*offsets, at)) if n else None


@attrs.frozen
class ListFile:
    """An OPEN/CLOSE list file to read later, as it was when loaded.
    Reading it, or writing it elsewhere, raises if it has changed."""

    path: Path  # absolute, normalized
    item_cls: type[Item]
    context: RowContext  # how its rows are laid out
    n: int  # its rows
    size: int
    mtime: int
    spec: "list[tuple[str, int]] | None" = None  # a binary one's (see `binary_row_spec`)
    offsets: tuple[int, ...] = attrs.field(default=(), repr=False)  # see `_scan_rows`

    @classmethod
    def of(
        cls,
        path: Path,
        item_cls: type[Item],
        context: RowContext,
        spec: "list[tuple[str, int]] | None",
    ) -> "ListFile | None":
        """The file at `path`, which must exist, binary if it has a `spec`,
        or None if its rows can't be read in parts: one with anything but
        numbers and comment-only lines, or none at all."""
        if not _plannable(item_cls):  # type: ignore[arg-type]  # lru_cache wants Hashable
            return None
        stat = path.stat()
        offsets: tuple[int, ...] = ()
        if spec is not None:
            n = stat.st_size // _binary_list_dtype(spec).itemsize
        elif (rows := _scan_rows(path)) is None:
            return None
        else:
            n, offsets = rows
        path = Path(os.path.abspath(path))
        file = cls(path, item_cls, context, n, stat.st_size, stat.st_mtime_ns, spec, offsets)
        return file if n else None

    @property
    def binary(self) -> bool:
        return self.spec is not None

    @property
    def hash(self) -> str:
        """Identifies the rows read from the file, as `ListIO.hash` does,
        without reading them."""
        text = repr((str(self.path), self.item_cls, self.spec, self.n, self.size, self.mtime))
        return "file:" + hashlib.blake2b(text.encode(), digest_size=16).hexdigest()

    def check(self) -> None:
        """Raise if the file isn't as it was when loaded."""
        _check_file(self.path, self.size, self.mtime)

    def read(self, start: int, stop: int) -> ItemTable:
        """The rows from `start` to `stop`. A text file is read from the
        `ROW_BATCH`th row before."""
        self.check()
        if self.spec is not None:
            dtype = _binary_list_dtype(self.spec)
            at = start * dtype.itemsize
            records = np.fromfile(self.path, dtype=dtype, count=stop - start, offset=at)
            pieces = [records[name] for name in dtype.names or ()]
            first = [str(v) for piece in pieces for v in piece[0].tolist()]
            columns = columns_of(self.item_cls, first, np.column_stack(pieces), self.context)
            if columns is not None:
                return ItemTable(self.item_cls, columns, len(records))
            return self._table(_binary_rows(records))
        batch, end = start // ROW_BATCH, -(-stop // ROW_BATCH)
        with self.path.open("rb") as f:
            f.seek(self.offsets[batch])
            text = _blank_comments(f.read(self.offsets[end] - self.offsets[batch]))
        before = batch * ROW_BATCH
        if stop - start < min(end * ROW_BATCH, self.n) - before:
            # only the lines asked for: parsing costs far more than finding them
            _, lines = line_widths(text)
            text = text[lines[start - before] : [*lines[stop - before :][:1], None][0]]
        rows = NumberRows(text.decode("ascii"))
        table = read_rows(self.item_cls, rows.text, self.context)
        if not isinstance(table, ItemTable):
            table = self._table(rows.rows)
        return table

    def _table(self, rows: list) -> ItemTable:
        """Rows of tokens a column can't be read from at once."""
        return ItemTable.from_items(self.item_cls, self.item_cls.from_rows(rows, self.context))

    def holds(self, values: Any) -> bool:
        """Whether the file has an array's `values` (see `ArrayFile.holds`)."""
        return False


def lazy_list(
    path: Path, item_cls: type[Item], context: RowContext, spec: "list[tuple[str, int]] | None"
) -> LazyTable | None:
    """The rows of the list file at `path`, read on request, or None to
    read them now (see `ListFile.of`)."""
    if (file := ListFile.of(path, item_cls, context, spec)) is None:
        return None
    return LazyTable(item_cls, file.n, file.read, file)


def from_file_index(value: np.ndarray) -> np.ndarray:
    """1-based file values to 0-based. A negative value is allowed (DISU's
    ja marks each cell's own entry that way) and means the same as positive."""
    return np.abs(value) - 1


@attrs.frozen(eq=False)
class LoadedArray:
    """A flat array read from files on request: a part per control record,
    each of `length` values. A part is a file, the values of an INTERNAL
    record, or the one value (0-d) of a CONSTANT one."""

    parts: tuple["ArrayFile | np.ndarray", ...]
    length: int
    dtype: np.dtype

    ndim = 1

    @property
    def shape(self) -> tuple[int]:
        return (len(self.parts) * self.length,)

    def __getitem__(self, key: Any) -> Any:
        """The values at `key`, an index or a slice, as dask asks."""
        (key,) = key if isinstance(key, tuple) else (key,)
        if not isinstance(key, slice):
            return self._read(int(key), int(key) + 1)[0]
        at = range(*key.indices(self.shape[0]))
        if not at:
            return np.empty(0, dtype=self.dtype)
        first = min(at[0], at[-1])
        return self._read(first, max(at[0], at[-1]) + 1)[at[0] - first :: at.step]

    def _read(self, start: int, stop: int) -> np.ndarray:
        out = np.empty(stop - start, dtype=self.dtype)
        for i in range(start // self.length, (stop - 1) // self.length + 1):
            offset = i * self.length
            a, b = max(start, offset), min(stop, offset + self.length)
            part = self.parts[i]
            if isinstance(part, ArrayFile):
                out[a - start : b - start] = part.read(a - offset, b - offset)
            else:
                out[a - start : b - start] = part[a - offset : b - offset] if part.ndim else part
        return out

    def to_dask(self, chunks: "Chunks", ncpl: int) -> Any:
        """The array as a dask array, chunked by layer (of `ncpl` cells) as
        `chunks` says (see `LoadContext.chunks`)."""
        import dask.array as da

        sizes = self._chunks(chunks, ncpl)
        h = hashlib.blake2b(repr((self.length, str(self.dtype), sizes)).encode(), digest_size=16)
        for part in self.parts:
            if isinstance(part, ArrayFile):
                h.update(f"{part.hash}{part.index}".encode())
            else:
                h.update(repr(part.shape).encode() + part.tobytes())
        meta = np.empty(0, dtype=self.dtype)
        return da.from_array(self, chunks=(sizes,), name=LOADED + h.hexdigest(), meta=meta)

    def _chunks(self, chunks: "Chunks", ncpl: int) -> tuple[int, ...]:
        """The chunks' sizes. A text file is never split between chunks,
        since reading any of it reads it all."""
        import dask.array as da

        (size,) = self.shape
        text = any(isinstance(p, ArrayFile) and not p.binary for p in self.parts)
        if size % ncpl or (text and self.length != ncpl):
            if text or chunks != "auto":
                return (size,)
            return da.core.normalize_chunks("auto", (size,), dtype=self.dtype)[0]
        nlay = size // ncpl
        if chunks == "auto":
            layer = (ncpl,)
            if not text:
                (layer,) = da.core.normalize_chunks("auto", (ncpl,), dtype=self.dtype)
            return layer * nlay
        (layers,) = da.core.normalize_chunks((dict(chunks)["layer"],), (nlay,))
        return tuple(n * ncpl for n in layers)


def loaded_array(
    parts: "Sequence[ArrayFile | np.ndarray]", size: int, dtype: npt.DTypeLike, index: bool
) -> LoadedArray:
    """The array of `size` values read from `parts`, a control record's
    each; fewer records than layers repeat, to fill it."""
    dtype = np.dtype(dtype)
    length = next(p.count for p in parts if isinstance(p, ArrayFile))
    if size % (len(parts) * length) == 0:
        parts = [*parts] * (size // (len(parts) * length))
    if index:
        parts = [
            attrs.evolve(p, index=True)
            if isinstance(p, ArrayFile)
            else np.asarray(from_file_index(p))
            for p in parts
        ]
    parts = [p if isinstance(p, ArrayFile) else p.astype(dtype) for p in parts]
    return LoadedArray(tuple(parts), length, dtype)
