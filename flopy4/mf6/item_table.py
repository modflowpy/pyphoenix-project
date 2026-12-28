"""Columnar storage for tabular MF6 list records.

Stores each field as a NumPy array (similar to FloPy 3 recarrays) while
implementing ``MutableSequence`` of ``Item`` views that read and write through
to the underlying columns.

List blocks load via the fastest compatible reader, falling back in order (see
``converter.ingress.structure._parse_rows``):

1. ``read_rows``: bulk columnar NumPy parsing for numeric-only blocks.
2. ``Item.from_rows``: planned row parsing for uniform row layouts.
3. ``Item.from_tokens``: row-by-row parsing for general records.
"""

import copy
import hashlib
import io
import operator
from collections.abc import Callable, Iterable, Iterator, Mapping, MutableSequence, Sequence
from functools import lru_cache
from itertools import islice
from pathlib import PurePosixPath
from typing import Any

import attrs
import numpy as np

from flopy4.mf6._types import to_ts_value, to_ts_values
from flopy4.mf6.codec.reader.transformer.rows import without_comments
from flopy4.mf6.constants import FILL_INT64, ROW_BATCH
from flopy4.mf6.item import (
    Item,
    RowContext,
    _is_one_cellid,
    _plannable,
    _row_plannable,
    _sized_by_field,
    _spans,
    _union_field_arms,
    binary_row_spec,
    cellid_widths,
    inline_dim,
    is_cellid,
    number_kind,
)
from flopy4.mf6.number_text import Columns
from flopy4.mf6.write_context import hash_numbers, hash_rows
from flopy4.spec import is_array
from flopy4.utils import parse_number


def _default(f: attrs.Attribute) -> Any:
    """Return the default value for ``f``, or ``None`` if unset."""
    d: Any = f.default
    if isinstance(d, attrs.Factory):  # type: ignore[arg-type]
        return d.factory(None) if d.takes_self else d.factory()
    return None if d is attrs.NOTHING else d


def _is_default(value: Any, default: Any) -> bool:
    return value is default or (type(value) is type(default) and value == default)


_DTYPES = {"index": np.int64, "int": np.int64, "float": np.float64, "series": np.float64}


@lru_cache(maxsize=None)
def _dtype(f: attrs.Attribute) -> type | None:
    """Return the numeric column dtype for ``f``, or ``None`` for object columns."""
    if is_cellid(f) and not _is_one_cellid(f):
        return None
    return _DTYPES.get(number_kind(f))  # type: ignore[arg-type]


def _no_row(f: attrs.Attribute) -> bool:
    """Return whether ``f`` is an integer index allowing 0/``None`` (stored as ``FILL_INT64``)."""
    return bool(f.metadata.get("allow_zero")) and f.metadata.get("type") == "integer"


def _typed(f: attrs.Attribute, values: list, width: int | None) -> np.ndarray | None:
    """Convert ``values`` to a typed numeric column for ``f``, or return ``None``."""
    if (dtype := _dtype(f)) is None:
        return None
    kinds = "iu" if dtype is np.int64 else "iuf"
    n = len(values)
    if is_cellid(f):
        cells = [v for v in values if v is not None]
        if len(cells) < n and not f.metadata.get("allow_zero"):
            return None
        if not cells:
            return None if width is None else np.full((n, width), FILL_INT64)
        arr = np.array(cells)
        if arr.ndim != 2 or arr.dtype.kind not in kinds or width not in (None, arr.shape[1]):
            return None
        if len(cells) == n:
            return arr.astype(np.int64)
        out = np.full((n, arr.shape[1]), FILL_INT64)
        out[[v is not None for v in values]] = arr
        return out
    if is_array(f):
        if not all(type(v) is tuple for v in values):
            return None
        if n == 0:
            return np.empty((0, width or 0), dtype)
        arr = np.array(values)
        if arr.ndim != 2 or width not in (None, arr.shape[1]):
            return None
    else:
        if n == 0:
            return np.empty(0, dtype)
        if _no_row(f):
            values = [FILL_INT64 if v is None else v for v in values]
        arr = np.array(values)
        if arr.ndim != 1:
            return None
    if arr.dtype.kind not in kinds:
        return None
    return arr.astype(dtype)


def _objects(values: list) -> np.ndarray:
    return np.fromiter(values, dtype=object, count=len(values))


def _fit(f: attrs.Attribute, values: list, width: int | None = None) -> np.ndarray:
    """Return ``values`` as a typed numeric column when possible, else an object array."""
    arr = _typed(f, values, width)
    return _objects(values) if arr is None else arr


def _column_of(f: attrs.Attribute, values: list) -> np.ndarray | None:
    """Convert ``values`` into a column array, or ``None`` if every row equals the default."""
    default = _default(f)
    if _no_row(f) and f.default is attrs.NOTHING:
        return _fit(f, values)  # None represents no row, not a default
    if all(_is_default(v, default) for v in values):
        return None
    return _fit(f, values)


def _get(f: attrs.Attribute, col: np.ndarray, i: int) -> Any:
    """Return row ``i``'s Python value from column ``col``."""
    if col.dtype == object:
        return col[i]
    if col.ndim == 1:
        v = col[i].item()
        return None if v == FILL_INT64 and _no_row(f) else v
    row = col[i]
    if row.size and row[0] == FILL_INT64 and is_cellid(f):
        return None
    return tuple(row.tolist())


def _values(f: attrs.Attribute, col: np.ndarray) -> list:
    """Return all Python values in column ``col`` in row order."""
    if col.ndim == 1:
        values = col.tolist()
        if _no_row(f):
            values = [None if v == FILL_INT64 else v for v in values]
        return values
    if not col.shape[1]:
        return [()] * len(col)
    rows: list = list(zip(*col.T.tolist()))  # faster than per-row conversion
    if is_cellid(f) and (none := col[:, 0] == FILL_INT64).any():
        for i in np.flatnonzero(none).tolist():
            rows[i] = None
    return rows


def _eq_key(row: Item) -> tuple:
    """Return the equality-comparison tuple for ``row`` matching its ``attrs`` class."""
    return tuple(
        f.eq_key(v) if f.eq_key else v
        for f in attrs.fields(type(row))  # type: ignore[arg-type]
        if f.eq
        for v in [getattr(row, f.name)]
    )


@lru_cache(maxsize=None)
def _view_class(item_cls: type[Item], lazy: bool = False) -> type:
    """Create a dynamic ``item_cls`` subclass whose attributes read and write table columns.

    Instances compare, copy, and pickle identically to ``item_cls``. When
    ``lazy=True``, reads delegate to a cached batch table until the owning
    ``LazyTable`` is edited.
    """
    ns: dict[str, Any] = {
        "__slots__": ("_table", "_i", "_read") if lazy else ("_table", "_i"),
        "__module__": item_cls.__module__,
        "__qualname__": item_cls.__qualname__,
    }

    def column(f: attrs.Attribute) -> property:
        def get(self):
            table, i = self._table, self._i
            if lazy and table.lazy:
                table, i = self._read
            if (col := table.columns.get(f.name)) is None:
                return _default(f)
            return _get(f, col, i)

        def set_(self, value):
            self._table._set(f, self._i, value)

        return property(get, set_)

    for f in attrs.fields(item_cls):  # type: ignore[arg-type]
        ns[f.name] = column(f)

    def __new__(cls, *args, **kwargs):
        return item_cls(*args, **kwargs)

    def __eq__(self, other):
        if not isinstance(other, item_cls):
            return NotImplemented
        return _eq_key(self) == _eq_key(other)

    def __ne__(self, other):
        eq = __eq__(self, other)
        return eq if eq is NotImplemented else not eq

    def __reduce_ex__(self, protocol):
        return _plain, (item_cls, {f.name: getattr(self, f.name) for f in attrs.fields(item_cls)})

    ns |= {"__new__": __new__, "__eq__": __eq__, "__ne__": __ne__, "__reduce_ex__": __reduce_ex__}
    ns["__hash__"] = None
    return type(item_cls.__name__, (item_cls,), ns)


def _plain(item_cls: type[Item], values: dict[str, Any]) -> Item:
    item = object.__new__(item_cls)
    for name, value in values.items():
        object.__setattr__(item, name, value)
    return item


class ItemTable(MutableSequence):
    """Columnar container for tabular MF6 list records (see ``item._plannable``).

    Stores one NumPy array per non-default field:

    - ``cellid`` fields: ``(n, ncelldim)`` 0-based integers (``FILL_INT64`` for ``NONE``)
    - Array fields (e.g., ``aux``): ``(n, size)``
    - Scalar numeric fields: ``(n,)`` integers or floats
    - Mixed or string fields (boundnames, time-series names): ``(n,)`` object arrays

    Any field absent from ``columns`` takes its default value in every row.
    Indexing ``table[i]`` returns a write-through ``Item`` view of row ``i``.
    """

    __slots__ = ("item_cls", "columns", "_n")

    def __init__(
        self, item_cls: type[Item], columns: dict[str, np.ndarray], n: int | None = None
    ) -> None:
        self.item_cls = item_cls
        self.columns = columns
        if n is None:
            n = len(next(iter(columns.values()))) if columns else 0
        self._n = n

    @classmethod
    def from_items(cls, item_cls: type[Item], items: Iterable[Item]) -> "ItemTable":
        """Build an ``ItemTable`` from an iterable of ``item_cls`` instances."""
        items = list(items)
        columns: dict[str, np.ndarray] = {}
        for f in attrs.fields(item_cls):  # type: ignore[arg-type]
            col = _column_of(f, [getattr(item, f.name) for item in items])
            if col is not None:
                columns[f.name] = col
        return cls(item_cls, columns, len(items))

    @classmethod
    def from_columns(
        cls, item_cls: type[Item], n: int, given: dict[str, Any]
    ) -> "ItemTable | None":
        """Build an ``ItemTable`` of ``n`` rows from per-field column arrays or sequences.

        Applies each field's converters and validators. Returns ``None`` if
        ``item_cls`` is not tabular or if any field fails conversion or
        validation so callers can fall back to row-by-row construction.
        """
        if not _plannable(item_cls):  # type: ignore[arg-type]  # lru_cache wants Hashable
            return None
        if not n:
            return cls(item_cls, {}, 0)
        columns: dict[str, np.ndarray] = {}
        for f in item_cls.fields():
            vals = given.get(f.name)
            if vals is None:
                if f.default is attrs.NOTHING:
                    return None
                continue
            if isinstance(vals, np.ndarray):
                dtype = _dtype(f)
                if (
                    dtype is not None
                    and vals.dtype.kind in ("iu" if dtype is np.int64 else "iuf")
                    and f.converter in (None, to_ts_value, to_ts_values)  # numbers as they are
                    and f.validator is None
                    and _default(f) in (None, ())
                ):
                    columns[f.name] = vals.astype(dtype)
                    continue
                vals = vals.tolist() if vals.ndim == 1 else [tuple(r) for r in vals.tolist()]
            if any(v is None for v in vals):
                if f.default is attrs.NOTHING:
                    return None
                default = _default(f)
                vals = [default if v is None else v for v in vals]
            convert: Any = f.converter  # attrs types it as a plain callable
            try:
                if convert is not None:
                    if isinstance(convert, attrs.Converter):
                        return None
                    vals = [convert(v) for v in vals]
                if (validate := f.validator) is not None:
                    for v in vals:
                        validate(None, f, v)
            except (TypeError, ValueError):
                return None
            if (col := _column_of(f, vals)) is not None:
                columns[f.name] = col
        return cls(item_cls, columns, n)

    def __len__(self) -> int:
        return self._n

    def _index(self, i: Any) -> int:
        i = operator.index(i)
        if i < 0:
            i += self._n
        if not 0 <= i < self._n:
            raise IndexError(f"row {i} of {self._n}")
        return i

    def _view(self, i: int) -> Item:
        view: Item = object.__new__(_view_class(self.item_cls))  # type: ignore[arg-type]  # lru_cache wants Hashable
        object.__setattr__(view, "_table", self)
        object.__setattr__(view, "_i", i)
        return view

    def __getitem__(self, i):  # type: ignore[override]
        if isinstance(i, slice):
            n = len(range(*i.indices(self._n)))
            return ItemTable(self.item_cls, {k: c[i] for k, c in self.columns.items()}, n)
        return self._view(self._index(i))

    def __iter__(self) -> Iterator[Item]:
        for i in range(self._n):
            yield self._view(i)

    def values(self, name: str) -> list:
        """Return a list of Python values for field ``name`` across all rows."""
        f = attrs.fields_dict(self.item_cls)[name]  # type: ignore[arg-type]
        if (col := self.columns.get(name)) is None:
            if isinstance(f.default, attrs.Factory):  # type: ignore[arg-type]
                return [_default(f) for _ in range(self._n)]  # distinct instance per row
            return [_default(f)] * self._n
        return _values(f, col)

    def any_set(self, name: str) -> bool:
        """Return whether any row has a non-``None`` value for field ``name``."""
        if (col := self.columns.get(name)) is None:
            f = attrs.fields_dict(self.item_cls).get(name)  # type: ignore[arg-type]
            return self._n > 0 and f is not None and _default(f) is not None
        if col.dtype != object:
            return self._n > 0
        return any(v is not None for v in col.tolist())

    def _non_numeric_batches(self) -> Iterator["ItemTable"]:
        """Yield table batches that may contain non-numeric tokens (e.g., time-series names)."""
        yield self

    def to_items(self) -> list[Item]:
        """Materialize all rows as standalone ``Item`` instances."""
        names = list(self.columns)  # omitted fields use their defaults
        if not names:
            return [self.item_cls() for _ in range(self._n)]
        values = [self.values(name) for name in names]
        return [self.item_cls(**dict(zip(names, row))) for row in zip(*values)]

    def token_columns(self) -> list[np.ndarray] | None:
        """Return 1-based MF6 numeric token columns (excluding boundnames), or ``None``.

        Returns ``None`` if any non-boundname column contains non-numeric
        objects or requires per-row formatting.
        """
        cls = self.item_cls
        if cls.keyword() or cls._columns:
            return None
        cols: list[np.ndarray] = []
        for f in cls.fields():
            col = self.columns.get(f.name)
            if f.name == "boundname":
                continue
            meta = f.metadata
            if meta.get("_keyword") or meta.get("direction") or meta.get("child"):
                return None
            if col is None:
                if is_cellid(f) and f.metadata.get("allow_zero"):
                    # All cellids are None, which still requires MF6 "NONE" / zero
                    # tokens with grid-dependent width; fall back to row formatting.
                    return None
                if (default := _default(f)) is None or default == ():
                    continue
                return None
            if col.dtype == object:
                return None
            if is_cellid(f):
                col = np.where(col == FILL_INT64, 0, col + 1)
            elif _no_row(f):
                col = np.where(col == FILL_INT64, 0, col + 1)
            elif number_kind(f) == "index":
                col = col + 1
            cols.extend([col] if col.ndim == 1 else col.T)
        return cols

    def tokens(self) -> list[tuple] | None:
        """Return MF6 token tuples for every row via columnar formatting, or ``None``."""
        if (cols := self.token_columns()) is None:
            return None
        rows = list(zip(*(col.tolist() for col in cols))) if cols else [()] * self._n
        if (boundnames := self.columns.get("boundname")) is not None:
            rows = [(*r, b) if b else r for r, b in zip(rows, boundnames.tolist())]
        return rows

    def _width(self, name: str) -> int | None:
        col = self.columns.get(name)
        return col.shape[1] if col is not None and col.ndim == 2 else None

    def _set(self, f: attrs.Attribute, i: int, value: Any) -> None:
        """Set row ``i`` of field ``f`` to ``value``, widening to an object column if needed."""
        col = self.columns.get(f.name)
        if col is None:
            if _is_default(value, _default(f)):
                return
            col = self.columns[f.name] = _objects(self.values(f.name))
        if col.dtype != object:
            if (new := _typed(f, [value], self._width(f.name))) is not None:
                col[i] = new[0]
                return
            col = self.columns[f.name] = _objects(_values(f, col))
        col[i] = value

    def _check(self, item: Any) -> None:
        if not isinstance(item, self.item_cls):
            raise TypeError(f"a table of {self.item_cls.__qualname__} can't hold {item!r}")

    def _splice(self, a: int, b: int, other: "ItemTable") -> None:
        """Replace rows ``a`` through ``b`` with the rows of ``other``."""
        fields = attrs.fields_dict(self.item_cls)  # type: ignore[arg-type]
        columns: dict[str, np.ndarray] = {}
        for name in {**self.columns, **other.columns}:
            f = fields[name]
            mine = self.columns.get(name)
            theirs = other.columns.get(name)
            if mine is None:
                mine = _fit(f, self.values(name), other._width(name))
            if theirs is None:
                theirs = _fit(f, other.values(name), self._width(name))
            if mine.dtype != theirs.dtype or mine.shape[1:] != theirs.shape[1:]:
                mine, theirs = _objects(_values(f, mine)), _objects(_values(f, theirs))
            columns[name] = np.concatenate([mine[:a], theirs, mine[b:]])
        self.columns = columns
        self._n += len(other) - (b - a)

    def __setitem__(self, i, value) -> None:  # type: ignore[override]
        if isinstance(i, slice):
            start, stop, step = i.indices(self._n)
            if step != 1:
                items = self.to_items()
                items[i] = value
                self._replace(items)
                return
            value = list(value)
            for item in value:
                self._check(item)
            self._splice(start, max(start, stop), ItemTable.from_items(self.item_cls, value))
            return
        i = self._index(i)
        self._check(value)
        values = {f: getattr(value, f.name) for f in attrs.fields(self.item_cls)}  # type: ignore[arg-type]
        for f, v in values.items():
            self._set(f, i, v)

    def __delitem__(self, i) -> None:  # type: ignore[override]
        keep = np.ones(self._n, bool)
        keep[i if isinstance(i, slice) else self._index(i)] = False
        self.columns = {k: c[keep] for k, c in self.columns.items()}
        self._n = int(keep.sum())

    def insert(self, i: int, value: Item) -> None:
        self._check(value)
        i = min(max(i + self._n if i < 0 else i, 0), self._n)
        self._splice(i, i, ItemTable.from_items(self.item_cls, [value]))

    def extend(self, values: Iterable[Item]) -> None:
        values = list(values)
        for item in values:
            self._check(item)
        self._splice(self._n, self._n, ItemTable.from_items(self.item_cls, values))

    def _replace(self, items: list) -> None:
        for item in items:
            self._check(item)
        table = ItemTable.from_items(self.item_cls, items)
        self.columns, self._n = table.columns, table._n

    def copy(self) -> "ItemTable":
        return ItemTable(self.item_cls, {k: c.copy() for k, c in self.columns.items()}, self._n)

    def __eq__(self, other: object) -> bool:
        if isinstance(other, ItemTable):
            if other.item_cls is not self.item_cls or len(other) != len(self):
                return False
            mine, theirs = self.columns, other.columns
            if mine.keys() == theirs.keys() and all(
                a.dtype == b.dtype != object and a.shape == b.shape
                for a, b in zip(mine.values(), (theirs[k] for k in mine))
            ):
                return all(np.array_equal(a, theirs[k]) for k, a in mine.items())
        elif not isinstance(other, (list, tuple)):
            return NotImplemented
        return len(self) == len(other) and all(a == b for a, b in zip(self, other))

    __hash__ = None  # type: ignore[assignment]

    def __repr__(self) -> str:
        return repr(list(self))

    def __getstate__(self):
        return self.item_cls, self.columns, self._n

    def __setstate__(self, state) -> None:
        self.item_cls, self.columns, self._n = state


_SPACE = np.zeros(256, bool)
_SPACE[[9, 10, 13, 32]] = True


def line_widths(data: bytes) -> tuple[np.ndarray, np.ndarray]:
    """Return token counts and byte start offsets for each non-blank line in ``data``."""
    b = np.frombuffer(data, np.uint8)
    space = _SPACE[b]
    start = np.empty_like(space)  # first byte of each whitespace-delimited token
    start[0] = not space[0]
    np.greater(space[:-1], space[1:], out=start[1:])
    lines = np.flatnonzero(b == 10) + 1
    lines = np.concatenate(([0], lines[lines < b.size]))
    counts = np.add.reduceat(start, lines, dtype=np.int32)
    return counts[counts > 0], lines[counts > 0]


def _column(f: attrs.Attribute, took: tuple, values: np.ndarray) -> np.ndarray | None:
    """Convert raw float ``values`` to a typed column for ``f``, or return ``None``."""
    if is_cellid(f):
        if took[0] != "cellid":
            return None  # variable-length list of cellids
        cell = values.astype(np.int64) - 1
        if f.metadata.get("allow_zero"):
            cell[(cell == -1).all(axis=1)] = FILL_INT64
        return cell
    kind = number_kind(f)
    if kind == "index":
        index = values.astype(np.int64) - 1
        if _no_row(f):
            index[index == -1] = FILL_INT64
        return index
    if kind == "int":
        return values.astype(np.int64)
    if kind in ("float", "series"):
        return values  # numeric-only rows have no time-series names
    return None


def columns_of(
    item_cls: type[Item], first: list[str], values: np.ndarray, context: RowContext
) -> dict[str, np.ndarray] | None:
    """Split a 2D float matrix into typed field columns using the layout of ``first``.

    Returns ``None`` if any field cannot be converted columnwise.
    """
    try:
        spans = _spans(item_cls, [parse_number(v) for v in first], context)
    except ValueError:  # no valid layout; let ``Item.from_rows`` raise
        return None
    if spans is None:
        return None
    at = {f.name: a for f, took, a, _ in spans if f is not None and took[0] == "value"}
    columns: dict[str, np.ndarray] = {}
    for f, took, a, b in spans:
        if f is None or (took[0] == "rest" and _union_field_arms(item_cls, f) is not None):
            return None  # keyword-led or union record
        if _sized_by_field(item_cls, f) and len(took) > 2:
            # Verify that each row's inline count column matches this fixed width.
            if (count_at := at.get(inline_dim(f) or "")) is None:
                return None
            if not (values[:, count_at] == (b - a) // took[2]).all():
                return None
        if (col := _column(f, took, values[:, a:b] if b else values[:, a])) is None:
            return None
        columns[f.name] = col
    return columns


def read_rows(item_cls: type[Item], text: str, context: RowContext) -> "ItemTable | list | None":
    """Parse numeric-only block ``text`` columnwise into an ``ItemTable`` or ``Item`` list.

    Returns an ``ItemTable`` for fixed-width tabular records, a list of
    ``Item`` instances grouped by width for ragged numeric records (such as
    DISV ``cell2d``), or ``None`` to fall back to ``Item.from_rows``.
    """
    if not _row_plannable(item_cls):  # type: ignore[arg-type]  # lru_cache wants Hashable
        return None
    text = without_comments(text)
    if not _plannable(item_cls):  # type: ignore[arg-type]  # lru_cache wants Hashable
        # Group by row width to avoid a padded dense table.
        return _read_ragged(item_cls, text, context)
    if (first := _first_row(text)) is None:
        return None
    try:  # raises when rows have varying widths
        values = np.loadtxt(io.StringIO(text), ndmin=2, comments=None)
    except ValueError:
        return _read_ragged(item_cls, text, context)
    if values.shape[1] != len(first):
        return None
    if (columns := columns_of(item_cls, first, values, context)) is None:
        return None
    for name, col in columns.items():
        # Copy column views so the full ``values`` buffer can be freed.
        if np.may_share_memory(col, values):
            columns[name] = col.copy()
    return ItemTable(item_cls, columns, len(values))


def _first_row(text: str) -> list[str] | None:
    """Return the tokens of the first non-blank line in ``text``."""
    start = 0
    while start < len(text):
        end = text.find("\n", start)
        end = len(text) if end == -1 else end
        if values := text[start:end].split():
            return values
        start = end + 1
    return None


def _read_ragged(item_cls: type[Item], text: str, context: RowContext) -> list | None:
    """Parse ragged numeric rows grouped by token width into ``Item`` instances."""
    try:
        flat = np.array(text.split(), dtype=float)
    except ValueError:
        return None
    widths, _ = line_widths(text.encode("ascii"))
    if flat.size != widths.sum():
        return None
    starts = np.concatenate(([0], np.cumsum(widths)[:-1]))
    lines = None  # non-blank lines, used to obtain the first row for each width
    items: list = [None] * len(widths)
    for w in np.unique(widths).tolist():
        rows = np.flatnonzero(widths == w)
        if lines is None:
            lines = [line for line in text.split("\n") if line.split()]
        values = flat[starts[rows][:, None] + np.arange(w)]
        if (columns := columns_of(item_cls, lines[rows[0]].split(), values, context)) is None:
            return None
        for i, item in zip(rows.tolist(), ItemTable(item_cls, columns, len(rows)).to_items()):
            items[i] = item
    return items


def list_tokens(
    row_list: "list | ItemTable", ncelldim: "int | Mapping[str, int] | None" = None
) -> list:
    """Convert ``Item`` rows or an ``ItemTable`` into MF6 token rows.

    String entries (such as keyword-only union records like PRP ``ALL``) become
    single-token rows. When ``ncelldim`` is not provided, cell-ID widths are
    inferred from rows that have a cell ID. Uses columnar formatting via
    ``ItemTable.tokens()`` when all columns are numeric.
    """
    if isinstance(row_list, ItemTable) and (tokens := row_list.tokens()) is not None:
        return tokens
    widths = ncelldim or cellid_widths([row for row in row_list if not isinstance(row, str)])
    return [[row] if isinstance(row, str) else row.to_tokens(ncelldim=widths) for row in row_list]


class Rows(Sequence):
    """Streamed sequence of MF6 list rows for a block, materialized in batches.

    Yields up to ``ROW_BATCH`` rows at a time during writing. Lists eligible
    for external files (see ``write_external_lists``) carry ``field`` (matching
    ``ListKey``), ``item_cls``, and ``layout`` (a callback returning package
    dimension sizes and enabled options for ``binary_row_spec``). Once written
    to an external file, ``open_close`` and ``open_close_binary`` record the
    external file reference.
    """

    def __init__(
        self,
        ncelldim: "int | Mapping[str, int] | None" = None,
        field: str | None = None,
        item_cls: "type[Item] | tuple[type[Item], ...] | None" = None,
        layout: "Callable[[], tuple[dict[str, int], frozenset[str]]] | None" = None,
    ) -> None:
        self._parts: list[list | ItemTable] = []
        self._ncelldim = ncelldim
        self.field = field
        self.item_cls = item_cls
        self.layout = layout
        self.open_close: PurePosixPath | None = None
        self.open_close_binary = False
        self._hash: str | None = None

    def append(self, row_list: "list | ItemTable") -> None:
        """Append a list or ``ItemTable`` of rows to this block."""
        self._parts.append(row_list)
        self._hash = None

    @property
    def file(self) -> Any:
        """Return the backing ``lazy_load.ListFile`` when backed by a single lazy table."""
        return getattr(self._parts[0], "file", None) if len(self._parts) == 1 else None

    @property
    def lazy(self) -> bool:
        """Return whether any part of this sequence is lazily loaded."""
        return any(getattr(part, "lazy", False) for part in self._parts)

    @property
    def files(self) -> list[Any]:
        """Return all external ``ListFile`` sources referenced by these rows."""
        return [file for part in self._parts for file in getattr(part, "files", ())]

    def hash(self) -> str:
        """Compute and cache the ``list_hash`` content digest for these rows."""
        if self._hash is None:
            h = hashlib.blake2b(digest_size=16)
            for batch, widths in self._batches():
                if isinstance(batch, ItemTable) and "boundname" not in batch.columns:
                    if columns := batch.token_columns():
                        hash_numbers(h, columns)
                        continue
                hash_rows(h, list_tokens(batch, widths))
            self._hash = h.hexdigest()
        return self._hash

    def binary_spec(self) -> "list[tuple[str, int]] | None":
        """Return the MF6 binary row layout (see ``binary_row_spec``), or ``None``."""
        if not isinstance(self.item_cls, type) or self.layout is None:
            return None
        ncelldim: "int | Mapping[str, int] | None" = self._ncelldim
        if ncelldim is None:
            ncelldim = {}
            cellids = [f.name for f in self.item_cls.fields() if is_cellid(f)]
            for part in self._parts:
                widths = {}
                if isinstance(part, ItemTable):  # avoid reading lazy tables
                    widths = {name: w for name in cellids if (w := part._width(name))}
                if len(widths) < len(cellids):
                    widths = cellid_widths(list(islice(part, 100)))
                ncelldim = {**widths, **ncelldim}
        sizes, enabled = self.layout()
        return binary_row_spec(self.item_cls, ncelldim, sizes, enabled)

    def marked(self, path: PurePosixPath, binary: bool) -> "Rows":
        """Return a shallow copy annotated with external ``OPEN/CLOSE`` file metadata."""
        rows = copy.copy(self)
        rows.open_close, rows.open_close_binary = path, binary
        return rows

    def _batches(self) -> Iterator[tuple["list | ItemTable", Any]]:
        """Yield slices of up to ``ROW_BATCH`` rows paired with cell-ID widths."""
        for part in self._parts:
            widths: "int | Mapping[str, int] | None" = self._ncelldim
            for i in range(0, len(part), ROW_BATCH):
                batch = part[i : i + ROW_BATCH]
                if widths is None and not (
                    isinstance(batch, ItemTable) and batch.token_columns() is not None
                ):  # scan all rows because an individual batch may have only None cellids
                    widths = cellid_widths(row for row in part if not isinstance(row, str))
                yield batch, widths

    def __iter__(self) -> Iterator:
        for batch, widths in self._batches():
            yield from list_tokens(batch, widths)

    def batches(self) -> Iterator[list | Columns]:
        """Yield up to ``ROW_BATCH`` rows as ``Columns`` (when numeric) or token lists."""
        for batch, widths in self._batches():
            if isinstance(batch, ItemTable) and (numbers := batch.token_columns()):
                names = batch.columns.get("boundname")
                yield Columns(numbers, None if names is None else names.tolist())
            else:
                yield list_tokens(batch, widths)

    def arrays(self) -> Iterator[np.ndarray | None]:
        """Yield up to ``ROW_BATCH`` rows as 2D float arrays, or ``None`` if non-numeric."""
        for batch, widths in self._batches():
            if isinstance(batch, ItemTable) and "boundname" not in batch.columns:
                if cols := batch.token_columns():
                    yield np.column_stack(cols).astype(np.float64, copy=False)
                    continue
            try:
                yield np.array(list_tokens(batch, widths), dtype=np.float64)
            except (TypeError, ValueError):
                yield None

    def __len__(self) -> int:
        return sum(len(part) for part in self._parts)

    def __getitem__(self, i):  # type: ignore[override]
        return list(self)[i]

    def __eq__(self, other: object) -> bool:
        if isinstance(other, Rows):
            other = list(other)
        return list(self) == other

    __hash__ = None  # type: ignore[assignment]

    def __repr__(self) -> str:
        return f"Rows({list(self)!r})"
