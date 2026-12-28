"""Write context for configuring MF6 input file writing."""

import hashlib
import struct
import threading
from pathlib import Path
from typing import TYPE_CHECKING, Any, ClassVar, Literal, Optional, Union

import attrs
import numpy as np
from attrs import define, field, frozen

if TYPE_CHECKING:
    from threading import local

ArrayFormat = Literal["constant", "internal", "open/close", "binary"]
"""Control-record format for writing an array.

Supports ``CONSTANT`` (``"constant"``), ``INTERNAL`` (``"internal"``),
ASCII external ``OPEN/CLOSE`` (``"open/close"``), and binary external
``OPEN/CLOSE (BINARY)`` (``"binary"``). ``"constant"`` falls back to
``INTERNAL`` when values are not uniform. When unset, the writer uses an
external file if ``ArrayIO.path`` is set, otherwise ``CONSTANT`` or
``INTERNAL``.
"""

INLINE_FORMATS = ("constant", "internal")

ListFormat = Literal["internal", "open/close", "binary"]
"""Format for writing list rows.

Supports inline block rows (``"internal"``), ASCII external ``OPEN/CLOSE``
(``"open/close"``), and binary external ``OPEN/CLOSE (BINARY)`` (``"binary"``).
When unset, the writer uses an external file if ``ListIO.path`` is set,
otherwise inline rows.
"""
FloatPrecision = Union[int, Literal["lossless"]]

ArrayKey = Union[str, tuple[str, int], tuple[str, int, int]]
"""Key identifying an array in ``WriteContext.arrays`` relative to its component.

Accepted forms are a field name, ``(field, kper)`` for a 0-based stress period
of a period field, ``(field, layer)`` for a 0-based layer of a griddata field,
or ``(field, kper, layer)``.
"""

ListKey = Union[str, tuple[str, int]]
"""Key identifying a list in ``WriteContext.lists`` relative to its component.

Accepted forms are a field name (such as ``"stress_period_data"``) or
``(field, kper)`` for a 0-based stress period of a period list field.
"""


@frozen
class ArrayIO:
    """Per-array write settings.

    Every attribute is optional; ``None`` means unset so lower-precedence
    contexts or defaults apply (see ``WriteContext.resolve``).

    Parameters
    ----------
    iprn : int, optional
        MF6 ``IPRN`` print format code for the listing file. Written after
        ``INTERNAL`` or ``OPEN/CLOSE``; ignored for ``CONSTANT`` records.
    path : Path, optional
        External file path relative to the simulation directory, used when
        ``format`` is ``"open/close"`` (implied when ``path`` is given without
        a format) or ``"binary"``. When omitted, a default filename is derived
        from the component and field next to the component's input file. Paths
        outside the simulation directory are redirected next to the component
        file. Arrays sharing a path must have identical values; otherwise they
        are written inline (or to separate external files when ``array_format``
        requests external output).
    format : ArrayFormat, optional
        Control-record format for this array, overriding
        ``WriteContext.array_format``. For a ``(field, layer)`` entry, applies
        to that layer's control record when written ``LAYERED``.
    layered : bool, optional
        Whether to write a 3D array with the ``LAYERED`` keyword (one control
        record per layer) or as a single control record. When unset, the writer
        uses a single ``CONSTANT`` record if all values are uniform, and
        ``LAYERED`` otherwise.
    hash : str, optional
        Content digest (``array_hash``) recorded when the array was loaded from
        an external file. Used to detect unchanged arrays when multiple arrays
        reference the same path. Ignored in equality comparisons.

    Notes
    -----
    Loading records each array's ``format`` and ``layered`` settings from the
    input control records so round-trip writing preserves them. ``FACTOR``
    values are applied during load and are not preserved on write; arrays
    loaded from one file with different factors therefore hold different values
    and cannot share that external file when written back.
    """

    iprn: Optional[int] = None
    path: Optional[Path] = attrs.field(default=None, converter=attrs.converters.optional(Path))
    format: Optional[ArrayFormat] = None
    layered: Optional[bool] = None
    hash: Optional[str] = attrs.field(default=None, eq=False, repr=False)

    def over(self, lower: "ArrayIO") -> "ArrayIO":
        """Return a new ``ArrayIO`` filling unset fields from ``lower``."""
        return ArrayIO(
            **{
                a.name: _first(getattr(self, a.name), getattr(lower, a.name))
                for a in attrs.fields(ArrayIO)
            }
        )


@frozen
class ListIO:
    """Per-list write settings.

    Every attribute is optional; ``None`` means unset so lower-precedence
    contexts or defaults apply (see ``WriteContext.resolve``).

    Parameters
    ----------
    path : Path, optional
        External file path relative to the simulation directory, used when
        ``format`` is ``"open/close"`` (implied when ``path`` is given without
        a format) or ``"binary"``. When omitted, a default filename is derived
        from the component, field, and period next to the component's input
        file. Paths outside the simulation directory are redirected next to the
        component file, and lists sharing a path must have identical rows.
    format : ListFormat, optional
        Output format for this list, overriding ``WriteContext.list_format``.
        Only lists that occupy a block by themselves (such as period blocks)
        can be written to an external file; others fall back to inline output
        with a warning. Lists that MF6 cannot read in binary form (such as
        those with boundnames, time-series names, or keyword-led records) fall
        back to ASCII external files with a warning.
    hash : str, optional
        Content digest (``list_hash``) recorded when the list was loaded from
        an external file. Ignored in equality comparisons.

    Notes
    -----
    Loading records each list's ``format`` and ``path`` from its ``OPEN/CLOSE``
    record so round-trip writing preserves them.
    """

    path: Optional[Path] = attrs.field(default=None, converter=attrs.converters.optional(Path))
    format: Optional[ListFormat] = None
    hash: Optional[str] = attrs.field(default=None, eq=False, repr=False)

    def over(self, lower: "ListIO") -> "ListIO":
        """Return a new ``ListIO`` filling unset fields from ``lower``."""
        return ListIO(
            **{
                a.name: _first(getattr(self, a.name), getattr(lower, a.name))
                for a in attrs.fields(ListIO)
            }
        )


@define
class WriteContext:
    """Configuration context for writing MODFLOW 6 input files.

    Controls numeric precision, inline vs. external files, ASCII vs. binary
    output, and NetCDF export.

    A ``WriteContext`` can be supplied in three ways:

    1. Passed explicitly: ``component.write(context=ctx)``
    2. Used as a context manager for temporary overrides
    3. Attached to a component as ``component.write_context`` (populated
       automatically on load to preserve original control records)

    Every setting is optional (``None`` means unset). When writing a component,
    settings are resolved from highest to lowest precedence: explicit
    ``write()`` argument, active context manager, component ``write_context``,
    and ancestor ``write_context`` attributes. Any setting left unset falls
    back to its default (see ``resolve``).

    Parameters
    ----------
    use_netcdf : bool, optional
        Write eligible arrays to NetCDF instead of text or binary files.
        Default is ``False``.
    binary_threshold : int, optional
        Minimum byte size for writing arrays or lists in binary format when
        ``array_format="binary"`` or ``list_format="binary"`` (8 bytes per
        float, 4 bytes per integer). Smaller arrays or lists are written as if
        the format were unset. If ``None``, all eligible arrays or lists are
        written as binary.
    float_precision : int or "lossless", optional
        Decimal places for scientific-notation float output, or ``"lossless"``
        (default) to write the shortest decimal representation that round-trips
        exactly.
    array_format : ArrayFormat, optional
        Default control-record format for arrays unless overridden by an
        ``ArrayIO.format`` entry in this context. ``"open/close"`` and
        ``"binary"`` write arrays to external files (one file per layer for
        layered arrays). Overrides formats from lower-precedence contexts and
        clears their paths when set to an inline format. Conflicting arrays
        forced to external files by ``array_format`` receive generated paths
        instead of falling back to inline output. Overridden by ``use_netcdf``.
    list_format : ListFormat, optional
        Default output format for lists unless overridden by a ``ListIO.format``
        entry in this context. ``"open/close"`` and ``"binary"`` write
        standalone block lists (such as period data) to external files.
        ``"binary"`` applies only to period lists whose length MF6 knows
        beforehand; other lists and lists containing text columns are written
        to ASCII external files. Overrides formats from lower-precedence
        contexts and clears their paths when set to ``"internal"``.
    strict : bool, optional
        If ``True``, raise ``ExternalFileError`` instead of warning when an
        external array or list file cannot be written as configured (for
        example, a path outside the simulation directory, conflicting shared
        paths, or an unsupported binary list). Checks run before any file of
        the component is written. Default is ``False``.
    arrays : dict, optional
        Per-array ``ArrayIO`` overrides keyed by ``ArrayKey`` relative to the
        component.
    lists : dict, optional
        Per-list ``ListIO`` overrides keyed by ``ListKey`` relative to the
        component.

    Examples
    --------
    >>> # Pass to write method
    >>> sim.write(context=WriteContext(float_precision=4))

    >>> # Use as context manager
    >>> with WriteContext(array_format="binary", float_precision=8):
    ...     sim.write()

    >>> # Print one array to the listing file
    >>> npf.write_context = WriteContext(arrays={"k": ArrayIO(iprn=1)})
    """

    use_netcdf: Optional[bool] = field(default=None)
    binary_threshold: Optional[int] = field(default=None)
    float_precision: Optional[FloatPrecision] = field(default=None)
    array_format: Optional[ArrayFormat] = field(default=None)
    list_format: Optional[ListFormat] = field(default=None)
    strict: Optional[bool] = field(default=None)
    arrays: dict[ArrayKey, ArrayIO] = field(factory=dict)
    lists: dict[ListKey, ListIO] = field(factory=dict)

    # Class-level thread-local storage for context stack
    _global_context_stack: ClassVar["local"]

    _DEFAULTS: ClassVar[dict[str, Any]] = {
        "use_netcdf": False,
        "float_precision": "lossless",
        "strict": False,
    }

    def __enter__(self) -> "WriteContext":
        """Enter context manager, pushing this context onto the stack."""
        # Use class-level thread-local storage
        if not hasattr(WriteContext, "_global_context_stack"):
            WriteContext._global_context_stack = threading.local()
        if not hasattr(WriteContext._global_context_stack, "stack"):
            WriteContext._global_context_stack.stack = []
        WriteContext._global_context_stack.stack.append(self)
        return self

    def __exit__(self, exc_type, exc_val, exc_tb) -> None:
        """Exit context manager, popping this context from the stack."""
        if (
            hasattr(WriteContext, "_global_context_stack")
            and hasattr(WriteContext._global_context_stack, "stack")
            and WriteContext._global_context_stack.stack
        ):
            WriteContext._global_context_stack.stack.pop()

    @classmethod
    def current(cls) -> "WriteContext":
        """
        Get the currently active WriteContext from the context stack.

        Returns the most recently entered context manager, or an empty
        context (every setting unset) if no context manager is active.

        Returns
        -------
        WriteContext
            The active context, or an empty one.
        """
        # Create a class-level thread-local if it doesn't exist
        if not hasattr(cls, "_global_context_stack"):
            cls._global_context_stack = threading.local()

        if hasattr(cls._global_context_stack, "stack") and cls._global_context_stack.stack:
            return cls._global_context_stack.stack[-1]
        return cls()

    @classmethod
    def default(cls) -> "WriteContext":
        """
        Create a WriteContext with default settings.

        Returns
        -------
        WriteContext
            A context with every setting at its default value.
        """
        return cls.resolve()

    @classmethod
    def resolve(cls, *contexts: "WriteContext | None") -> "WriteContext":
        """Merge ``contexts`` from highest to lowest precedence and fill defaults.

        ``None`` entries are skipped. Each scalar setting is taken from the
        highest-precedence context that defines it; per-array and per-list
        entries merge field by field.
        """
        merged = cls()
        for ctx in contexts:
            if ctx is not None:
                merged = merged.over(ctx)
        return attrs.evolve(
            merged,
            **{k: v for k, v in cls._DEFAULTS.items() if getattr(merged, k) is None},
        )

    def over(self, lower: "WriteContext") -> "WriteContext":
        """Return a new ``WriteContext`` filling unset settings from ``lower``."""
        values = {
            a.name: _first(getattr(self, a.name), getattr(lower, a.name))
            for a in attrs.fields(WriteContext)
            if a.name not in ("arrays", "lists")
        }
        arrays = dict(lower.arrays)
        if self.array_format is not None:
            # Override lower-precedence formats and clear external paths when switching inline.
            cleared: dict[str, Any] = {"format": None}
            if self.array_format in INLINE_FORMATS:
                cleared["path"] = None
            arrays = {k: attrs.evolve(io, **cleared) for k, io in arrays.items()}
        for key, io in self.arrays.items():
            arrays[key] = io.over(arrays[key]) if key in arrays else io
        lists = dict(lower.lists)
        if self.list_format is not None:
            cleared = {"format": None}
            if self.list_format == "internal":
                cleared["path"] = None
            lists = {k: attrs.evolve(io, **cleared) for k, io in lists.items()}
        for key, list_io in self.lists.items():
            lists[key] = list_io.over(lists[key]) if key in lists else list_io
        return WriteContext(**values, arrays=arrays, lists=lists)

    def array_io(self, *key: Any) -> ArrayIO:
        """Return resolved ``ArrayIO`` settings for ``key``.

        Merges progressively broader keys so a layer of a period array falls
        back to the period entry and then to the field entry.
        """
        io = ArrayIO()
        for n in range(len(key), 0, -1):
            entry = self.arrays.get(key[0] if n == 1 else key[:n])
            if entry is not None:
                io = io.over(entry)
        return io

    def list_io(self, *key: Any) -> ListIO:
        """Return resolved ``ListIO`` settings for ``key``.

        Merges progressively broader keys so a period list falls back to the
        field entry.
        """
        io = ListIO()
        for n in range(len(key), 0, -1):
            entry = self.lists.get(key[0] if n == 1 else key[:n])
            if entry is not None:
                io = io.over(entry)
        return io

    def to_numpy_printoptions(self) -> dict:
        """Convert WriteContext settings to a ``numpy.printoptions`` dictionary.

        Returns
        -------
        dict
            Keyword arguments suitable for ``numpy.printoptions()``.
        """
        import sys

        options: dict[str, int | str] = {"linewidth": sys.maxsize, "threshold": sys.maxsize}
        if self.float_precision is None or self.float_precision == "lossless":
            options["floatmode"] = "unique"
        else:
            options["precision"] = self.float_precision
        return options


def array_hash(values: Any) -> str:
    """Compute a content digest of ``values`` in C order for ``ArrayIO.hash``.

    Integers are hashed as 8-byte little-endian integers and all other numbers
    as 8-byte little-endian floats.
    """
    values = np.asarray(values)
    dtype = "<i8" if np.issubdtype(values.dtype, np.integer) else "<f8"
    data = np.ascontiguousarray(values, dtype=dtype).tobytes()
    return hashlib.blake2b(data, digest_size=16).hexdigest()


def list_hash(rows: Any) -> str:
    """Compute a content digest of list ``rows`` for ``ListIO.hash``.

    Numeric tokens are hashed as 8-byte floats and string tokens (boundnames,
    time-series names, keywords) as UTF-8 strings.
    """
    h = hashlib.blake2b(digest_size=16)
    hash_rows(h, rows)
    return h.hexdigest()


def hash_rows(h: Any, rows: Any) -> None:
    """Update a ``list_hash`` digest ``h`` with token ``rows``."""
    for row in rows:
        for token in row:
            if isinstance(token, (int, float, np.number)) and not isinstance(token, bool):
                h.update(b"n" + struct.pack("<d", float(token)))
            else:
                h.update(b"s" + str(token).encode() + b"\0")
        h.update(b"\n")


def hash_numbers(h: Any, columns: "list[np.ndarray]") -> None:
    """Update a ``list_hash`` digest ``h`` with numeric token ``columns``.

    Produces the same digest as ``hash_rows`` for rows containing only numbers.
    """
    n, k = len(columns[0]), len(columns)
    out = np.empty((n, 9 * k + 1), dtype=np.uint8)
    tokens = out[:, :-1].reshape(n, k, 9)
    tokens[:, :, 0] = ord("n")
    values = np.column_stack(columns).astype("<f8")
    tokens[:, :, 1:] = values.view(np.uint8).reshape(n, k, 8)
    out[:, -1] = ord("\n")
    h.update(out.tobytes())


def _first(*values: Any) -> Any:
    """Return the first non-``None`` item in ``values``, or ``None``."""
    return next((v for v in values if v is not None), None)
