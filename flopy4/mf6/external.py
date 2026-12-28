"""Read and write external ASCII and binary files for MF6 ``OPEN/CLOSE`` records."""

import os
import shutil
import struct
import threading
import warnings
from collections.abc import Collection, Iterable, Iterator
from contextlib import contextmanager
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING, Any, cast

import attrs
import numpy as np
import numpy.typing as npt
import xarray as xr

from flopy4.mf6.codec.reader.transformer.rows import array_values
from flopy4.mf6.codec.writer.filters import array2text, data2lines
from flopy4.mf6.item_table import Rows
from flopy4.mf6.lazy import Slabs, same_values, source_files
from flopy4.mf6.lazy_list import LazyTable
from flopy4.mf6.write_context import ArrayFormat, WriteContext, array_hash

if TYPE_CHECKING:
    from flopy4.mf6.lazy_load import ArrayFile, ListFile

_session = threading.local()


class ExternalFileError(ValueError):
    """Raised when an external array or list file cannot be written or read safely.

    Raised when ``WriteContext.strict`` is enabled and an external file rule is
    violated (see ``write_external_arrays`` and ``write_external_lists``), or
    when a backing file has been modified or deleted since a lazy load (see
    ``LoadContext.chunks``).
    """


def in_write_session() -> bool:
    """Return whether a ``write_session`` is currently active (nested write)."""
    return getattr(_session, "files", None) is not None


@contextmanager
def write_session(arrays: Iterable[Any] = ()) -> Iterator[None]:
    """Track external files written across a ``write()`` call tree.

    Coordinates external-file checks across sibling and child components so
    that conflicting paths are detected and files still backing lazily loaded
    arrays or lists in ``arrays`` are never overwritten. Nested sessions join
    the outermost session.
    """
    if getattr(_session, "files", None) is not None:
        yield
        return
    _session.files = {}
    _session.moved = {}
    _session.sources = _sources(arrays)
    try:
        yield
    finally:
        _session.files = None
        _session.moved = None
        _session.sources = None


def _sources(values: Iterable[Any]) -> "dict[Path, list[ArrayFile | ListFile]]":
    """Return backing external files for lazy arrays and lists, keyed by real path."""
    sources: dict[Path, list[ArrayFile | ListFile]] = {}
    for value in values:
        listed = isinstance(value, (LazyTable, Rows))
        for file in value.files if listed else source_files(value):
            files = sources.setdefault(_real(file.path), [])
            if file not in files:
                files.append(file)
    return sources


@attrs.define(eq=False)
class _Target:
    """Pending external file write for an array, a single layer, or a list."""

    block: str
    key: str
    layer: int | None
    label: str
    path: Path  # absolute, normalized
    values: "xr.DataArray | Rows"
    binary: bool
    hash: str | None = None  # content digest recorded on load
    spec: list[tuple[str, int]] | None = None  # binary row layout for lists
    # True when written externally due to ``WriteContext.array_format`` rather
    # than an explicit ``ArrayIO`` entry; ``own`` is the generated fallback path.
    forced: bool = False
    own: Path | None = None
    # Shared ``Slabs`` reader across layers of a layered array.
    layers: Slabs | None = None
    # Backing external file when loaded lazily and unmodified.
    file: "ArrayFile | ListFile | None" = None

    def data(self) -> Any:
        """Return array values to write, reading layered arrays through shared ``Slabs``."""
        if self.layers is not None and self.layer is not None:
            return self.layers[self.layer]
        return cast(xr.DataArray, self.values).data

    def unchanged(self, sources: "dict[Path, list[ArrayFile | ListFile]]") -> bool:
        """Return whether the target values still match the digest recorded on load."""
        if self.hash is None:
            return False
        for file in (f for files in sources.values() for f in files):
            if file.hash == self.hash:  # loaded lazily
                return file == self.file or self.held_by(file)
        return self.hash == _hash(self.values)

    def held_by(self, file: "ArrayFile | ListFile") -> bool:
        """Return whether ``file`` already holds this target's array values."""
        return not isinstance(self.values, Rows) and file.holds(self.values.data)

    def written_like(self, file: "ArrayFile | ListFile", context: WriteContext) -> bool:
        """Return whether writing this target would produce the same format as ``file``."""
        lossless = context.float_precision in (None, "lossless")
        if file.binary != self.binary or not (self.binary or lossless):
            return False
        if isinstance(self.values, Rows):
            return getattr(file, "spec", None) == self.spec
        return getattr(file, "factor", None) is None


@attrs.frozen
class _Written:
    label: str
    values: "xr.DataArray | Rows"
    binary: bool
    file: "ArrayFile | ListFile | None" = None


def _warner(context: WriteContext):
    def warn(message: str) -> None:
        if context.strict:
            raise ExternalFileError(message)
        warnings.warn(message, stacklevel=4)

    return warn


def write_external_arrays(
    data: dict[str, Any], root: Path, filename: Path, label: str, context: WriteContext
) -> dict[str, Any]:
    """Write external array files for ``data`` and mark them for ``OPEN/CLOSE`` output.

    Writes any annotated array whose resolved format (see ``_file_format``) is
    ``"open/close"`` or ``"binary"`` to its configured ``ArrayIO.path`` (or a
    generated path beside ``filename``). Layered arrays not marked
    ``layered=False`` are written one file per layer. Arrays designated for
    NetCDF export are left untouched.

    Parameters
    ----------
    data : dict
        Unstructured component block dictionary (after ``annotate_arrays``).
    root : Path
        Simulation directory that external paths are resolved relative to.
    filename : Path
        Component input file path relative to ``root``.
    label : str
        Component label used in warnings and error messages.
    context : WriteContext
        Resolved write context for the component.

    Returns
    -------
    dict
        Shallow copy of ``data`` with written external arrays annotated with
        ``open_close`` metadata.

    Notes
    -----
    Three safety rules prevent accidental data loss:

    - Paths outside ``root`` (and outside the component file's directory) are
      never written to; the array is redirected beside the component file with
      a warning.
    - Multiple arrays referencing the same external file must have identical
      values and binary/ASCII mode. When arrays within a component disagree,
      those still matching their load-time ``ArrayIO.hash`` keep the file and
      the modified arrays fall back to inline output (or to generated external
      files when ``context.array_format`` requests external output). If the
      unchanged subset cannot be distinguished, all conflicting arrays fall
      back. Arrays conflicting with a file already written by another component
      also fall back with a warning.
    - Files still referenced by lazily loaded arrays are never overwritten;
      conflicting writes go to a unique sibling path with a warning. Unchanged
      lazily loaded arrays are left in place or copied when written to a
      different workspace in a compatible format.

    When ``context.strict`` is ``True``, any rule violation raises
    ``ExternalFileError`` before any file for the component is written.
    """
    targets: list[_Target] = []
    for block_name, block in data.items():
        if not isinstance(block, dict):
            continue
        for key, value in block.items():
            if isinstance(value, xr.DataArray):
                targets.extend(_targets(block_name, key, value, root, filename, label, context))
    return _write_targets(data, targets, root, filename, context)


def write_external_lists(
    data: dict[str, Any], root: Path, filename: Path, label: str, context: WriteContext
) -> dict[str, Any]:
    """Write external list files for ``data`` and mark them for ``OPEN/CLOSE`` output.

    Follows the same safety rules and session file registry as
    ``write_external_arrays``. A non-empty list that occupies its block alone
    is written to an external file when its ``ListIO.format``,
    ``context.list_format`` (subject to ``binary_threshold`` for binary
    output), or ``ListIO.path`` requests one. Lists sharing a block with other
    fields fall back to inline output (warning if explicitly configured in
    ``ListIO``).

    Lists that MF6 cannot read in binary form (see ``binary_row_spec``), lists
    containing time-series names or other non-numeric tokens, and non-period
    lists without an explicit ``ListIO(format="binary")`` are written as ASCII
    external files instead.
    """
    warn = _warner(context)
    targets: list[_Target] = []
    for block_name, block in data.items():
        if not isinstance(block, dict):
            continue
        for key, value in block.items():
            if not isinstance(value, Rows) or value.field is None:
                continue
            alone = len(block) == 1
            t = _list_target(block_name, key, value, alone, root, filename, label, context, warn)
            if t is not None:
                targets.append(t)
    return _write_targets(data, targets, root, filename, context)


def _write_targets(
    data: dict[str, Any], targets: list[_Target], root: Path, filename: Path, context: WriteContext
) -> dict[str, Any]:
    """Validate and write external ``targets`` and annotate a copy of ``data``."""
    files: dict[Path, _Written] | None = getattr(_session, "files", None)
    moved: dict[Path, Path] | None = getattr(_session, "moved", None)
    if files is None or moved is None:
        files, moved = {}, {}
    if not targets:
        return data
    sources = getattr(_session, "sources", None)
    if sources is None:
        sources = _sources(
            t.values if isinstance(t.values, Rows) else t.values.data for t in targets
        )
    warn = _warner(context)
    # Allow writes into the component's own directory even when standalone
    # components live outside the simulation workspace.
    home = _absolute(filename.parent, root)
    allowed = (root, home)
    claimed = set(files) | {t.path for t in targets if _inside(t.path, allowed)}
    for t in targets:
        if _inside(t.path, allowed):
            continue
        # Targets sharing an out-of-workspace path share the redirected copy.
        if (new := moved.get(t.path)) is None:
            new = _unique(home / t.path.name, claimed, sources)
            warn(
                f"{t.label}: {t.path} is outside the simulation directory {root}; "
                f"writing it to {new} instead"
            )
            moved[t.path] = new
            claimed.add(new)
        t.path = new

    groups: dict[Path, list[_Target]] = {}
    for t in targets:
        groups.setdefault(t.path, []).append(t)

    inline: list[_Target] = []
    writes: list[_Target] = []
    queue = list(groups.items())

    def apart(group: list[_Target]) -> str:
        """Redirect conflicting targets inline or to separate generated files."""
        alone = [t for t in group if t.forced and t.own is not None]
        kept = [t for t in group if not any(t is a for a in alone)]
        inline.extend(kept)
        for t in alone:
            assert t.own is not None
            t.path = _unique(t.own, claimed, sources)
            claimed.add(t.path)
            queue.append((t.path, [t]))
        if not alone:
            return "writing them inline"
        where = ", ".join(f"{t.label} to {t.path.name}" for t in alone)
        if not kept:
            return f"writing {where}"
        return f"writing {where}, and {', '.join(t.label for t in kept)} inline"

    while queue:
        path, group = queue.pop(0)
        if (differ := _disagree(group)) is not None:
            unchanged = [t for t in group if t.unchanged(sources)]
            changed = [t for t in group if not any(t is u for u in unchanged)]
            if unchanged and changed and _disagree(unchanged) is None:
                warn(
                    f"{path}: {', '.join(t.label for t in changed)} changed since "
                    f"loaded from this file; {apart(changed)}. "
                    f"{', '.join(t.label for t in unchanged)} still use it."
                )
                group = unchanged
            else:
                labels = ", ".join(t.label for t in group)
                warn(
                    f"{path}: {labels} use this file but {differ}; {apart(group)}. "
                    "To write one of them to the file, give the others another "
                    "ArrayIO path."
                )
                continue
        first = group[0]
        if (written := files.get(path)) is not None:
            differ = None
            if not _equal(written, first):
                differ = "with different values"
            elif written.binary != first.binary:
                differ = "binary" if written.binary else "as text"
            if differ:
                warn(
                    f"{path}: {', '.join(t.label for t in group)} use this file, "
                    f"which {written.label} wrote {differ}; {apart(group)}."
                )
            continue
        if (read := sources.get(_real(path))) is not None:
            same = (f for f in read if first.written_like(f, context))
            kept = next((f for f in same if f == first.file or first.held_by(f)), None)
            if kept is not None:
                first.file = kept
            else:
                new = _unique(path, claimed, sources)
                what = "lists" if isinstance(first.values, Rows) else "arrays"
                warn(
                    f"{path}: {', '.join(t.label for t in group)} would be written over "
                    f"this file, which lazily loaded {what} still read; writing to {new} "
                    "instead"
                )
                claimed.add(new)
                for t in group:
                    t.path = new
        if first.file is not None:
            if first.written_like(first.file, context):
                first.file.check()
            else:
                first.file = None
        writes.append(first)

    text: set[Path] = set()  # binary lists' files written as text
    for t in writes:
        if t.file is not None:
            if _real(t.path) != _real(t.file.path):
                t.path.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(t.file.path, t.path)
        elif isinstance(t.values, Rows):
            try:
                if t.spec is None:
                    raise _Unfit
                _write_binary_list_file(t.path, t.values, t.spec)
            except _Unfit:
                if t.spec is not None:  # lazy rows, so not checked before
                    warn(
                        f"{t.label}: MF6 can't read these rows from a binary file; "
                        "writing them as text"
                    )
                    text.add(t.path)
                    t.binary, t.spec = False, None
                _write_list_file(t.path, t.values)
        elif t.binary:
            _write_binary_file(t.path, t.data(), t.key, t.layer)
        else:
            _write_file(t.path, t.data(), context)
        files[t.path] = _Written(t.label, t.values, t.binary, t.file)

    skip = {id(t) for t in inline}
    out = {name: dict(block) if isinstance(block, dict) else block for name, block in data.items()}
    for t in targets:
        if id(t) in skip:
            continue
        rel = _relative(t.path, root)
        if isinstance(t.values, Rows):
            out[t.block][t.key] = t.values.marked(rel, t.binary and t.path not in text)
            continue
        da = out[t.block][t.key]
        da = da.copy(deep=False)
        if t.layer is None:
            da.attrs = {**da.attrs, "open_close": rel, "open_close_binary": t.binary}
        else:
            layers = {**da.attrs.get("layer_open_close", {}), t.layer: rel}
            binaries = {**da.attrs.get("layer_open_close_binary", {}), t.layer: t.binary}
            da.attrs = {
                **da.attrs,
                "layer_open_close": layers,
                "layer_open_close_binary": binaries,
            }
        out[t.block][t.key] = da
    return out


def _targets(
    block_name: str,
    key: str,
    value: xr.DataArray,
    root: Path,
    filename: Path,
    label: str,
    context: WriteContext,
) -> list[_Target]:
    if value.ndim == 0 or not np.issubdtype(value.dtype, np.number):
        return []
    if context.use_netcdf and value.attrs.get("netcdf", False):
        return []
    name, _, header = block_name.partition(" ")
    kper = int(header) - 1 if name == "period" and header.isdigit() else None
    where = f"{label}.{key}" + (f" period {kper + 1}" if kper is not None else "")
    layer_format = value.attrs.get("layer_format", {})
    layer_path = value.attrs.get("layer_path", {})
    layer_hash = value.attrs.get("layer_hash", {})
    stem = filename.name.replace(".", "_") + f"_{key}"
    if kper is not None:
        stem += f"_p{kper + 1}"

    # the files of an array as loaded from them lazily: one, or a layer's each
    files = value.attrs.get("files", ())
    nlay = value.sizes.get("nlay", 1)
    # a layer still as loaded from its file is kept or copied, not computed
    kept = [k for k, f in enumerate(files) if f is not None] if len(files) == nlay else []
    slabs = Slabs(value.data, skip=kept)

    def target(layer: int | None) -> _Target | None:
        values = value if layer is None else value.isel(nlay=layer)
        if layer is None:
            own_format, path, loaded = (value.attrs.get(a) for a in ("format", "path", "hash"))
        else:
            own_format = layer_format.get(layer, value.attrs.get("format"))
            path, loaded = layer_path.get(layer), layer_hash.get(layer)
        fmt = _file_format(values, own_format, path is not None, context)
        if fmt is None:
            return None
        binary = fmt == "binary"
        name = stem + ("" if layer is None else f"_l{layer + 1}")
        own = _absolute(filename.parent / f"{name}.{'bin' if binary else 'txt'}", root)
        what = where if layer is None else f"{where} layer {layer + 1}"
        return _Target(
            block_name,
            key,
            layer,
            what,
            own if path is None else _absolute(path, root),
            values,
            binary,
            loaded,
            forced=own_format is None and fmt == context.array_format,
            own=own,
            layers=None if layer is None else slabs,
            file=files[layer or 0] if len(files) == (1 if layer is None else nlay) else None,
        )

    by_layer = "nlay" in value.dims and (
        bool(layer_path)
        or (value.attrs.get("path") is None and value.attrs.get("layered") is not False)
    )
    if by_layer:
        targets = [target(layer) for layer in range(nlay)]
    else:
        targets = [target(None)]
    return [t for t in targets if t is not None]


def _file_format(
    values: xr.DataArray, own: ArrayFormat | None, has_path: bool, context: WriteContext
) -> ArrayFormat | None:
    """Resolve the external file format for ``values``, or return ``None`` for inline.

    Returns ``"open/close"`` or ``"binary"`` from ``own`` (the array's
    ``ArrayIO.format``), falling back to ``context.array_format`` (subject to
    ``binary_threshold`` for binary output), or ``"open/close"`` when
    ``has_path`` is ``True``. An explicit ``ArrayIO.path`` takes precedence
    over an inline ``array_format`` because lower-precedence paths have already
    been cleared by ``WriteContext.over``.
    """
    fmt = own
    if fmt is None and context.array_format in _FILE_FORMATS:
        fmt = context.array_format
        threshold = context.binary_threshold
        if fmt == "binary" and threshold is not None:
            if values.size * _binary_dtype(values.dtype).itemsize <= threshold:
                fmt = None
    if fmt is None and has_path:
        fmt = "open/close"
    return fmt if fmt in _FILE_FORMATS else None


_FILE_FORMATS = ("open/close", "binary")


def _list_target(
    block_name: str,
    key: str,
    rows: Rows,
    alone: bool,
    root: Path,
    filename: Path,
    label: str,
    context: WriteContext,
    warn,
) -> _Target | None:
    name, _, header = block_name.partition(" ")
    kper = int(header) - 1 if name == "period" and header.isdigit() else None
    field = cast(str, rows.field)
    io = context.list_io(field) if kper is None else context.list_io(field, kper)
    where = f"{label}.{field}" + (f" period {kper + 1}" if kper is not None else "")
    fmt = io.format
    if fmt is None and context.list_format in _FILE_FORMATS:
        fmt = context.list_format
    if fmt is None and io.path is not None:
        fmt = "open/close"
    if fmt not in _FILE_FORMATS or not len(rows):
        return None
    if not alone:
        if io.format in _FILE_FORMATS or io.path is not None:
            warn(f"{where}: only a list alone in its block can go to a file; writing it inline")
        return None
    if fmt == "binary" and io.format is None and kper is None:
        # MF6 reads a binary list only into a block it knows the length
        # of beforehand: a period's (MAXBOUND), not every other's (TDIS's
        # PERIODDATA), so only its own ListIO makes another one binary
        fmt = "open/close"
    spec = None
    if fmt == "binary":
        spec = rows.binary_spec()
        # a file of the rows laid out so needs no check, and lazy rows
        # are checked as they're written, to read them once
        fits = spec is not None and (
            rows.lazy or (rows.file is not None and rows.file.spec == spec)
        )
        if spec is None or not (
            fits or all(_binary_records(table, spec) is not None for table in rows.arrays())
        ):
            spec = None
            if io.format == "binary":
                warn(f"{where}: MF6 can't read these rows from a binary file; writing them as text")
            fmt = "open/close"
        elif io.format is None and (threshold := context.binary_threshold) is not None:
            if len(rows) * _binary_list_dtype(spec).itemsize <= threshold:
                if io.path is None:
                    return None
                fmt, spec = "open/close", None
    binary = fmt == "binary"
    path = io.path
    if path is None:
        stem = filename.name.replace(".", "_") + f"_{field}"
        if kper is not None:
            stem += f"_p{kper + 1}"
        path = filename.parent / f"{stem}.{'bin' if binary else 'txt'}"
    path = _absolute(path, root)
    return _Target(block_name, key, None, where, path, rows, binary, io.hash, spec, file=rows.file)


def _absolute(path: Path, root: Path) -> Path:
    return Path(os.path.normpath(root / path))


def _inside(path: Path, dirs: tuple[Path, ...]) -> bool:
    return any(path.is_relative_to(d) for d in dirs)


def _relative(path: Path, root: Path) -> PurePosixPath:
    """Format ``path`` for an ``OPEN/CLOSE`` record, relative to ``root`` when possible."""
    if path.is_relative_to(root):
        return PurePosixPath(path.relative_to(root).as_posix())
    return PurePosixPath(path.as_posix())


def _real(path: Path) -> Path:
    """Return ``path`` with symlinks resolved for reliable path comparison."""
    return Path(os.path.realpath(path))


def _unique(path: Path, claimed: set[Path], read: Collection[Path] = ()) -> Path:
    """Return ``path`` or a suffixed variant not in ``claimed`` or ``read``."""
    candidate, n = path, 0
    while candidate in claimed or _real(candidate) in read:
        n += 1
        candidate = path.with_name(f"{path.stem}_{n}{path.suffix}")
    return candidate


def _disagree(group: list[_Target]) -> str | None:
    """Return a reason string if targets sharing a path conflict, else ``None``."""
    first = group[0]
    if not all(_equal(first, t) for t in group[1:]):
        return "hold different values"
    if not all(t.binary == first.binary for t in group[1:]):
        return "aren't all binary or all text"
    return None


def _equal(a: "_Target | _Written", b: "_Target | _Written") -> bool:
    """Return whether two array or list targets have identical values."""
    if isinstance(a.values, Rows) or isinstance(b.values, Rows):
        if a.file is not None and a.file == b.file:
            return True
        lists = isinstance(a.values, Rows) and isinstance(b.values, Rows)
        return lists and _hash(a.values) == _hash(b.values)
    if a.file is not None and a.file == b.file and a.values.shape == b.values.shape:
        return True
    return same_values(a.values.data, b.values.data)


def _hash(values: "xr.DataArray | Rows") -> str:
    return values.hash() if isinstance(values, Rows) else array_hash(values)


def _write_file(path: Path, data: Any, context: WriteContext) -> None:
    """Write ``data`` to an external ASCII array file (one row per line per layer)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w") as f:
        f.writelines(array2text(data, context.float_precision))


# MF6 binary array header: KSTP, KPER, PERTIM, TOTIM, TEXT, and three dimension
# fields logged by ``ArrayReaders.f90::read_binary_header``; MF6 reads the
# expected array count directly after the header.
_BINARY_HEADER = struct.Struct("<iidd16siii")


def _binary_dtype(dtype: npt.DTypeLike) -> np.dtype:
    """Return the MF6 binary array element dtype (4-byte int or 8-byte float)."""
    return np.dtype("<i4" if np.issubdtype(dtype, np.integer) else "<f8")


def _write_binary_file(path: Path, data: Any, key: str, layer: int | None) -> None:
    """Write ``data`` to an MF6 binary external array file in C order."""
    path.parent.mkdir(parents=True, exist_ok=True)
    shape = (1, 1, *data.shape)[-3:]
    ilay = shape[0] if layer is None else layer + 1
    text = key.upper().encode("ascii", "replace")[:16].rjust(16)
    header = _BINARY_HEADER.pack(1, 1, 1.0, 1.0, text, shape[2], shape[1], ilay)
    with path.open("wb") as f:
        f.write(header)
        for slab in Slabs(data):
            for layer_data in slab if slab.ndim == 3 else [slab]:
                f.write(np.ascontiguousarray(layer_data, dtype=_binary_dtype(data.dtype)).data)


@contextmanager
def _opened(path: Path, mode: str, rows: Rows) -> Iterator[Any]:
    """Open ``path`` for writing ``rows``, using a staging file when ``rows`` is lazy.

    Lazy rows may read from ``path`` during iteration, so writing to a sibling
    temporary file and atomically replacing ``path`` on completion avoids
    corrupting the source file mid-write.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    if not rows.lazy:
        with path.open(mode) as f:
            yield f
        return
    path = _real(path)
    new = path.with_name(f"{path.name}.new")
    while new.exists():
        new = new.with_name(f"{new.name}_")
    try:
        with new.open(mode) as f:
            yield f
        os.replace(new, path)
    finally:
        new.unlink(missing_ok=True)


def _write_list_file(path: Path, rows: Rows) -> None:
    """Write ``rows`` to an external ASCII list file, one record per line."""
    with _opened(path, "w", rows) as f:
        f.writelines(data2lines(rows, inset=""))


def _binary_list_dtype(spec: "list[tuple[str, int]]") -> np.dtype:
    """Build the structured NumPy dtype for a binary list row from ``spec``."""
    return np.dtype([(f"f{i}", piece, (n,)) for i, (piece, n) in enumerate(spec)])


def _binary_records(table: np.ndarray | None, spec: "list[tuple[str, int]]") -> np.ndarray | None:
    """Pack a numeric row batch into structured binary records matching ``spec``.

    Returns ``None`` if ``table`` is ``None``, has a different column width, or
    contains non-integral or out-of-range values in integer columns.
    """
    if table is None or table.ndim != 2 or table.shape[1] != sum(n for _, n in spec):
        return None
    records = np.empty(len(table), dtype=_binary_list_dtype(spec))
    start = 0
    for i, (piece, n) in enumerate(spec):
        values = table[:, start : start + n]
        start += n
        if np.dtype(piece).kind == "i":
            info = np.iinfo(piece)
            if not np.all(np.isfinite(values)) or not np.array_equal(values, np.trunc(values)):
                return None
            if values.size and (values.min() < info.min or values.max() > info.max):
                return None
        records[f"f{i}"] = values
    return records


def _write_binary_list_file(path: Path, rows: Rows, spec: "list[tuple[str, int]]") -> None:
    """Write ``rows`` to a headerless MF6 binary external list file matching ``spec``.

    Raises ``_Unfit`` if any batch contains rows incompatible with ``spec``.
    """
    with _opened(path, "wb", rows) as f:
        for table in rows.arrays():
            if (records := _binary_records(table, spec)) is None:
                raise _Unfit
            f.write(records.tobytes())


class _Unfit(Exception):
    """Internal signal that list rows do not match the target binary layout."""


# --- reading ---------------------------------------------------------------


def read_array_file(
    path: Path, dtype: npt.DTypeLike, count: int, binary: bool = False
) -> np.ndarray:
    """Read the first ``count`` values from an external ASCII or binary array file."""
    if not binary:
        return array_values(path.read_text(), dtype, count, source=path)
    with path.open("rb") as fh:
        header = fh.read(_BINARY_HEADER.size)
        if len(header) < _BINARY_HEADER.size:
            raise ValueError(f"{path}: too short for an MF6 binary-array header")
        values = np.fromfile(fh, dtype=_binary_dtype(dtype))
    if len(values) < count:
        raise ValueError(f"{path}: expected {count} values, got {len(values)}")
    return values[:count].astype(dtype)


def read_list_file(path: Path) -> list:
    """Read and parse token rows from an external ASCII list file."""
    from flopy4.mf6.codec.reader import loads

    return loads(f"BEGIN DATA\n{path.read_text()}\nEND DATA\n").get("DATA", [])


def read_binary_list_file(path: Path, spec: "list[tuple[str, int]]") -> list[list]:
    """Read rows from a headerless MF6 binary external list file matching ``spec``.

    Any trailing partial record is ignored, matching MF6's
    ``StructArray%read_from_binary``.
    """
    dtype = _binary_list_dtype(spec)
    data = path.read_bytes()
    records = np.frombuffer(data, dtype=dtype, count=len(data) // dtype.itemsize)
    return _binary_rows(records)


def _binary_rows(records: np.ndarray) -> list[list]:
    """Convert structured binary list records into plain Python token rows."""
    columns = [records[name].tolist() for name in records.dtype.names or ()]
    return [[v for piece in pieces for v in piece] for pieces in zip(*columns)]
