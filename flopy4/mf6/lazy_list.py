"""Lazy tabular lists read on demand from external files or row-reader callbacks."""

import copy
import copyreg
import threading
from collections.abc import Callable, Iterator, Mapping
from functools import lru_cache
from typing import Any

import attrs
import numpy as np

from flopy4.mf6.constants import ROW_BATCH
from flopy4.mf6.item import Item
from flopy4.mf6.item_table import ItemTable, _dtype, _fit, _view_class

_reading = threading.local()


@attrs.frozen(eq=False)
class _Source:
    """Backing row source for a ``LazyTable``."""

    item_cls: type[Item]
    n: int
    read: "Callable[[int, int], ItemTable | Mapping[str, Any]]"
    file: Any  # backing ``lazy_load.ListFile``, if loaded from an external file
    names: tuple[str, ...]  # field names that have columns
    widths: dict[str, int | None]  # numeric columns and their per-row width (None for scalar)
    files: list[Any]  # external list files read so far by this table or upstream lazy tables

    @classmethod
    def of(
        cls,
        item_cls: type[Item],
        n: int,
        read: Any,
        file: Any,
        widths: Mapping[str, int | None] | None = None,
    ) -> "_Source":
        """Build a row source from ``read``, inferring column widths from row 0 or ``widths``."""
        files = [] if file is None else [file]
        fields = attrs.fields_dict(item_cls)  # type: ignore[arg-type]
        if widths is not None:
            if unknown := set(widths) - set(fields):
                raise ValueError(f"Unknown field(s) {sorted(unknown)} for {item_cls.__qualname__}")
            names = tuple(name for name in fields if name in widths)
            return cls(item_cls, n, read, file, names, dict(widths), files)
        given = _read(read, 0, 1, files) if n else {}
        columns = given.columns if isinstance(given, ItemTable) else given
        if unknown := set(columns) - set(fields):
            raise ValueError(f"Unknown field(s) {sorted(unknown)} for {item_cls.__qualname__}")
        columns = {name: columns[name] for name in fields if columns.get(name) is not None}
        widths = {}
        for name, col in columns.items():
            numbers = isinstance(col, np.ndarray) and col.dtype.kind in "iuf"
            if numbers and _dtype(fields[name]) is not None:
                widths[name] = col.shape[1] if col.ndim == 2 else None
        source = cls(item_cls, n, read, file, tuple(columns), widths, files)
        if n:
            source.rows(0, 1, given)
        return source

    def rows(self, start: int, stop: int, given: Any = None) -> ItemTable:
        """Read rows ``start`` through ``stop`` as a read-only ``ItemTable``."""
        if not (n := stop - start):
            return ItemTable(self.item_cls, {}, 0)
        if given is None:
            given = _read(self.read, start, stop, self.files)
        if not isinstance(given, ItemTable):
            if short := [k for k, v in given.items() if v is not None and len(v) != n]:
                raise ValueError(
                    f"Expected {n} rows starting at {start}, got mismatched lengths for {short}"
                )
            columns = dict(given)
            given = ItemTable.from_columns(self.item_cls, n, columns)
            if given is None:
                raise ValueError(
                    f"Rows {start}:{stop} are not valid columns for "
                    f"{self.item_cls.__qualname__}: {', '.join(columns)}"
                )
        for name, width in self.widths.items():
            col = given.columns.get(name)
            if col is None or col.dtype == object or given._width(name) != width:
                raise ValueError(
                    f"Rows {start}:{stop}: column {name!r} does not match the numeric type "
                    "or width inferred from row 0"
                )
        columns = {name: col.view() for name, col in given.columns.items()}
        for col in columns.values():
            col.flags.writeable = False
        return ItemTable(self.item_cls, columns, n)


def _read(read: Any, start: int, stop: int, files: list[Any]) -> Any:
    """Invoke ``read(start, stop)`` while tracking nested external list file dependencies."""
    outer = getattr(_reading, "files", None)
    _reading.files = files
    try:
        return read(start, stop)
    finally:
        _reading.files = outer
        if outer is not None:
            outer += [f for f in files if f not in outer]


@lru_cache(maxsize=8)
def _batch(source: _Source, i: int) -> ItemTable:
    """Return batch ``i`` (up to ``ROW_BATCH`` rows) for single-row indexing."""
    return source.rows(i * ROW_BATCH, min((i + 1) * ROW_BATCH, source.n))


class _LazyColumns(Mapping):
    """Mapping view of a ``LazyTable``'s columns, materializing each column on access."""

    def __init__(self, source: _Source) -> None:
        self._source = source

    def __getitem__(self, name: str) -> np.ndarray:
        if name not in self._source.names:
            raise KeyError(name)
        rows = self._source.rows(0, self._source.n)
        if (col := rows.columns.get(name)) is None:  # every row's the default
            f = attrs.fields_dict(self._source.item_cls)[name]  # type: ignore[arg-type]
            col = _fit(f, rows.values(name))
            col.flags.writeable = False
        return col

    def __contains__(self, name: object) -> bool:
        return name in self._source.names

    def __iter__(self) -> Iterator[str]:
        return iter(self._source.names)

    def __len__(self) -> int:
        return len(self._source.names)


class LazyTable(ItemTable):
    """Tabular list whose rows are read on demand in batches.

    Designed for list-based stress packages whose row counts exceed available
    memory. Iteration and file writing read up to ``ROW_BATCH`` rows at a time;
    slicing reads only the requested range; accessing a column reads all rows.

    Parameters
    ----------
    item_cls : type of Item
        Record item class for the list rows.
    n : int
        Total number of rows.
    read : callable
        Callback ``read(start, stop)`` returning rows ``start`` through
        ``stop`` as an ``ItemTable`` or a mapping of column names to arrays or
        sequences::

            def read(start, stop):
                return {"cellid": cells[start:stop], "q": rates[start:stop]}

            Wel(stress_period_data={0: LazyTable(Wel.StressPeriodData, n, read)})

        Numeric columns must contain numeric values in every row. The callback
        may be called more than once for the same slice.
    file : Any, optional
        Backing ``lazy_load.ListFile`` when loaded from an external list file.
    widths : mapping of str to int or None, optional
        Numeric column widths declared upfront to avoid reading row 0 during
        initialization. Maps each column name to its per-row element count (or
        ``None`` for scalar columns).

    Notes
    -----
    Modifying any row materializes the full table into memory. Returned columns
    and slices are read-only copies.
    """

    __slots__ = ("_source", "_columns")

    def __init__(
        self,
        item_cls: type[Item],
        n: int,
        read: "Callable[[int, int], ItemTable | Mapping[str, Any]]",
        file: Any = None,
        widths: Mapping[str, int | None] | None = None,
    ) -> None:
        self.item_cls = item_cls
        self._n = n
        self._source: _Source | None = _Source.of(item_cls, n, read, file, widths)
        self._columns: dict[str, np.ndarray] = {}

    @property
    def lazy(self) -> bool:
        """Return whether the table is still lazy (not materialized in memory)."""
        return self._source is not None

    @property
    def file(self) -> Any:
        """Return the backing ``lazy_load.ListFile``, or ``None`` if not file-backed."""
        return None if self._source is None else self._source.file

    @property
    def files(self) -> list[Any]:
        """Return all external ``ListFile`` sources known to back this table."""
        return [] if self._source is None else self._source.files

    @property
    def columns(self) -> Any:  # type: ignore[override]
        return self._columns if self._source is None else _LazyColumns(self._source)

    @columns.setter
    def columns(self, columns: dict[str, np.ndarray]) -> None:
        self._columns, self._source = columns, None

    def _set(self, f: attrs.Attribute, i: int, value: Any) -> None:
        if self._source is not None:
            rows = self._source.rows(0, self._n)
            self.columns = {k: c.copy() for k, c in rows.columns.items()}
        super()._set(f, i, value)

    def _width(self, name: str) -> int | None:
        if self._source is not None and name in self._source.widths:
            return self._source.widths[name]
        return super()._width(name)

    def _batches(self) -> Iterator[ItemTable]:
        for start in range(0, self._n, ROW_BATCH):
            yield self[start : start + ROW_BATCH]

    def with_words(self) -> Iterator[ItemTable]:
        if self._source is None:
            yield self
        elif len(self._source.widths) < len(self._source.names):
            yield from self._batches()

    def any_set(self, name: str) -> bool:
        source = self._source
        if source is None or name not in source.names:
            return super().any_set(name)
        return name in source.widths or any(rows.any_set(name) for rows in self._batches())

    def _lazy_view(self, i: int, rows: ItemTable, at: int) -> Item:
        """Return a lazy row view for index ``i`` backed by row ``at`` of ``rows``."""
        view: Item = object.__new__(_view_class(self.item_cls, lazy=True))  # type: ignore[arg-type]
        object.__setattr__(view, "_table", self)
        object.__setattr__(view, "_i", i)
        object.__setattr__(view, "_read", (rows, at))
        return view

    def __getitem__(self, i):  # type: ignore[override]
        if self._source is None:
            return super().__getitem__(i)
        if isinstance(i, slice):
            start, stop, step = i.indices(self._n)
            if step != 1:
                return self._source.rows(0, self._n)[i]
            return self._source.rows(start, max(start, stop))
        i = self._index(i)
        return self._lazy_view(i, _batch(self._source, i // ROW_BATCH), i % ROW_BATCH)

    def __iter__(self) -> Iterator[Item]:
        for start in range(0, self._n, ROW_BATCH):
            stop = min(start + ROW_BATCH, self._n)
            if self._source is None:  # edited since
                yield from map(self._view, range(start, stop))
                continue
            rows = self._source.rows(start, stop)
            for i in range(start, stop):
                yield self._lazy_view(i, rows, i - start)

    def copy(self) -> ItemTable:
        return super().copy() if self._source is None else copy.copy(self)

    def __eq__(self, other: object) -> bool:
        if self._source is None or not isinstance(other, (ItemTable, list, tuple)):
            return super().__eq__(other)
        if isinstance(other, LazyTable) and other.item_cls is self.item_cls:
            if self.file is not None and self.file == other.file:
                return True
        return len(self) == len(other) and all(
            rows == other[i * ROW_BATCH : (i + 1) * ROW_BATCH]
            for i, rows in enumerate(self._batches())
        )

    __hash__ = None  # type: ignore[assignment]

    def __reduce_ex__(self, protocol: Any) -> Any:
        return copyreg.__newobj__, (LazyTable,), self.__getstate__()  # type: ignore[attr-defined]

    def __getstate__(self):
        return self.item_cls, self._n, self._source, self._columns

    def __setstate__(self, state) -> None:
        self.item_cls, self._n, self._source, self._columns = state
