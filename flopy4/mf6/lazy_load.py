"""Lazy readers for external MF6 array and list files loaded with ``LoadContext.chunks``."""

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
    """Raise ``ExternalFileError`` if the file has been deleted or modified since load."""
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
    """Reference to an external array file to be read on demand.

    Tracks the file size and modification time observed at load time; reading
    the file or copying it to another location raises ``ExternalFileError`` if
    the file has changed.
    """

    path: Path  # absolute, normalized
    dtype: np.dtype
    count: int  # number of values read from this file
    binary: bool
    size: int
    mtime: int
    factor: "int | float | None" = None
    index: bool = False  # True when file values are 1-based indices converted to 0-based

    @classmethod
    def from_path(cls, path: Path, dtype: npt.DTypeLike, count: int, binary: bool) -> "ArrayFile":
        """Create an ``ArrayFile`` for ``path``, validating header and size if binary."""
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
        """Return a metadata digest identifying the file contents without reading them."""
        key = (str(self.path), str(self.dtype), self.count, self.binary)
        text = repr((*key, self.size, self.mtime, self.factor))
        return "file:" + hashlib.blake2b(text.encode(), digest_size=16).hexdigest()

    def check(self) -> None:
        """Raise ``ExternalFileError`` if the file has been deleted or modified."""
        _check_file(self.path, self.size, self.mtime)

    def read(self, start: int, stop: int) -> np.ndarray:
        """Read array values from ``start`` to ``stop``.

        For binary files, only the requested slice is read from disk. For ASCII
        files, the entire file is parsed and then sliced.
        """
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
        """Return whether ``values`` (in file representation) match this file.

        Compares one slab at a time and stops at the first mismatch.
        """
        if np.prod(values.shape) != self.count:
            return False
        start = 0
        for slab in Slabs(values):
            stop = start + slab.size
            if not np.array_equal(self.read(start, stop) + int(self.index), slab.ravel()):
                return False
            start = stop
        return True


# Allowed bytes in a numeric-only ASCII list file (commas act as whitespace and
# ``D``/``d`` as Fortran exponents; see ``rows.NumberRows``).
_NUMBERS = np.zeros(256, bool)
_NUMBERS[list(b"0123456789+-.eEdD, \t\r\n")] = True
_SCAN = 1 << 20  # bytes scanned per read pass


def _blank_comments(data: bytes) -> bytes:
    """Replace comment-only lines with spaces while preserving byte offsets."""
    if b"#" not in data and b"!" not in data:
        return data
    return b"\n".join(
        b" " * len(line) if line.lstrip()[:1] in (b"#", b"!") else line
        for line in data.split(b"\n")
    )


def _scan_rows(path: Path) -> tuple[int, tuple[int, ...]] | None:
    """Count rows and record byte offsets at every ``ROW_BATCH`` boundary.

    Returns ``(row_count, offsets)`` including the final file offset, or
    ``None`` if the file is empty, contains non-numeric tokens outside
    comment-only lines (such as boundnames, time-series names, or inline
    trailing comments), or has varying row widths.
    """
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
    """Reference to an external list file to be read on demand.

    Tracks the file size and modification time observed at load time; reading
    the file or copying it to another location raises ``ExternalFileError`` if
    the file has changed.
    """

    path: Path  # absolute, normalized
    item_cls: type[Item]
    context: RowContext  # row parsing context
    n: int  # number of rows
    size: int
    mtime: int
    spec: "list[tuple[str, int]] | None" = None  # binary layout (see ``binary_row_spec``)
    offsets: tuple[int, ...] = attrs.field(default=(), repr=False)  # see ``_scan_rows``

    @classmethod
    def from_path(
        cls,
        path: Path,
        item_cls: type[Item],
        context: RowContext,
        spec: "list[tuple[str, int]] | None",
    ) -> "ListFile | None":
        """Create a ``ListFile`` for ``path``, or return ``None`` if not sliceable.

        Returns ``None`` if the item type is not tabular, if the file is empty,
        or if an ASCII file contains non-numeric tokens (other than
        comment-only lines) or varying row widths.
        """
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
        """Return whether the external list file is binary."""
        return self.spec is not None

    @property
    def hash(self) -> str:
        """Return a metadata digest identifying the file contents without reading them."""
        text = repr((str(self.path), self.item_cls, self.spec, self.n, self.size, self.mtime))
        return "file:" + hashlib.blake2b(text.encode(), digest_size=16).hexdigest()

    def check(self) -> None:
        """Raise ``ExternalFileError`` if the file has been deleted or modified."""
        _check_file(self.path, self.size, self.mtime)

    def read(self, start: int, stop: int) -> ItemTable:
        """Read rows ``start`` through ``stop`` into an ``ItemTable``.

        Binary files seek directly to ``start``. ASCII files seek to the
        nearest preceding ``ROW_BATCH`` offset and parse only the requested
        lines.
        """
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
            # Slice to the requested lines before parsing, since parsing is the main cost.
            _, lines = line_widths(text)
            text = text[lines[start - before] : [*lines[stop - before :][:1], None][0]]
        rows = NumberRows(text.decode("ascii"))
        table = read_rows(self.item_cls, rows.text, self.context)
        if not isinstance(table, ItemTable):
            table = self._table(rows.rows)
        return table

    def _table(self, rows: list) -> ItemTable:
        """Build an ``ItemTable`` row by row when columnar parsing is not applicable."""
        return ItemTable.from_items(self.item_cls, self.item_cls.from_rows(rows, self.context))

    def holds(self, values: Any) -> bool:
        """Return ``False`` because a list file never backs an array."""
        return False


def lazy_list(
    path: Path, item_cls: type[Item], context: RowContext, spec: "list[tuple[str, int]] | None"
) -> LazyTable | None:
    """Return a ``LazyTable`` for the external list file at ``path``, or ``None``.

    Returns ``None`` when the file cannot be read lazily and should be loaded
    eagerly instead (see ``ListFile.from_path``).
    """
    if (file := ListFile.from_path(path, item_cls, context, spec)) is None:
        return None
    return LazyTable(item_cls, file.n, file.read, _file=file)


def from_file_index(value: np.ndarray) -> np.ndarray:
    """Convert 1-based MF6 file indices to 0-based Python indices.

    Negative indices (such as diagonal entries in DISU ``ja``) are converted
    using their absolute value.
    """
    return np.abs(value) - 1


@attrs.frozen(eq=False)
class LoadedArray:
    """Flat 1D array backed by control-record parts read on demand.

    Each part corresponds to one control record of ``length`` values: an
    ``ArrayFile`` for ``OPEN/CLOSE``, a 1D NumPy array for ``INTERNAL``, or a
    0D NumPy array for ``CONSTANT``.
    """

    parts: tuple["ArrayFile | np.ndarray", ...]
    length: int
    dtype: np.dtype

    ndim = 1

    @property
    def shape(self) -> tuple[int]:
        """Return the flat 1D shape of the array."""
        return (len(self.parts) * self.length,)

    def __getitem__(self, key: Any) -> Any:
        """Read and return the element or slice requested by Dask."""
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
        """Wrap this array as a Dask array chunked by layer according to ``chunks``."""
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
        """Compute Dask chunk sizes without splitting ASCII external files."""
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
    """Build a ``LoadedArray`` of ``size`` values from control-record ``parts``.

    If ``parts`` has fewer records than layers, the sequence is tiled to fill
    ``size``.
    """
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
