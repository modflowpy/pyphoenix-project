"""Utilities for chunked lazy arrays (such as Dask arrays) computed on demand."""

from collections.abc import Callable, Collection, Iterable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from math import prod
from typing import Any

import numpy as np


def is_lazy(data: Any) -> bool:
    """Return whether ``data`` is a chunked lazy array computed on demand.

    Pass the underlying array itself rather than an ``xarray.DataArray``
    wrapping it.
    """
    return hasattr(data, "compute") and getattr(data, "chunks", None) is not None


def _slab_bytes() -> int:
    """Return the maximum byte budget for a slab (Dask's ``array.chunk-size``)."""
    try:
        import dask
        from dask.utils import parse_bytes
    except ImportError:
        return 128 * 2**20
    return parse_bytes(dask.config.get("array.chunk-size"))


LOADED = "mf6-file-"
"""Prefix for Dask array names backed by external files (see ``lazy_load.LoadedArray``)."""


def _readers(data: Any) -> dict[str, Any]:
    """Return ``LoadedArray`` readers in a lazy array's Dask graph, keyed by Dask name."""
    graph = data.__dask_graph__() if hasattr(data, "__dask_graph__") else None
    found = {}
    for layer in getattr(graph, "layers", {}).values():
        # Dask stores the backing array object under the ``original-<name>`` key
        for key in layer if len(layer) == 1 else ():
            if isinstance(key, str) and key.startswith("original-" + LOADED):
                found[key.removeprefix("original-")] = layer[key]
    return found


def source_files(data: Any) -> list[Any]:
    """Return all external ``ArrayFile`` sources read when ``data`` is computed."""
    readers = _readers(data).values() if is_lazy(data) else ()
    return [p for r in readers for p in r.parts if not isinstance(p, np.ndarray)]


def loaded_files(data: Any) -> tuple[Any, ...]:
    """Return the external ``ArrayFile`` for each control record of a lazily loaded array.

    Entries for ``INTERNAL`` or ``CONSTANT`` records are ``None``. Returns an
    empty tuple if ``data`` is not a lazily loaded array.
    """
    reader = _readers(data).get(getattr(data, "name", "")) if is_lazy(data) else None
    if reader is None:
        return ()
    return tuple(None if isinstance(p, np.ndarray) else p for p in reader.parts)


def same_values(a: Any, b: Any) -> bool:
    """Return whether two arrays have identical shapes and values.

    Lazy arrays are compared one slab at a time unless they share the same Dask
    array name.
    """
    if a.shape != b.shape:
        return False
    if not is_lazy(a):
        a, b = b, a
    if not is_lazy(a):
        return bool(np.array_equal(a, b))
    if is_lazy(b) and getattr(a, "name", a) == getattr(b, "name", b):
        return True
    start = 0
    for slab in Slabs(a):
        if not a.ndim:
            return bool(np.array_equal(slab, np.asarray(b)))
        stop = start + len(slab)
        if not np.array_equal(slab, np.asarray(b[start:stop])):
            return False
        start = stop
    return True


class Slabs:
    """Read an array along its first axis one slab at a time.

    A slab is a contiguous run of whole chunks along the first axis together
    with all chunks across the remaining axes, so each slab holds complete
    slices (such as whole model layers). MF6 reads arrays in C order one layer
    and one row at a time, so partial row or column chunks cannot be written
    independently.

    Each slab groups as many first-axis chunks as fit within Dask's
    ``array.chunk-size`` (at least one). Grouping chunks avoids recomputing
    upstream chunks repeatedly when the source array bundles multiple layers
    per chunk.

    Iterate over a ``Slabs`` instance to yield each computed slab, or index it
    by first-axis position. Indexing caches the active slab until its final
    index is read, so sequential indexing computes each chunk once.

    Arrays chunked only along trailing axes, as well as in-memory NumPy arrays,
    are treated as a single slab.

    Parameters
    ----------
    data : array-like
        NumPy array or chunked lazy array to read.
    skip : collection of int, optional
        First-axis indices that will not be read (for example, layers backed by
        external files that can be copied unchanged). Chunks consisting solely
        of skipped indices are omitted during iteration, while indexing one
        explicitly computes only that slice.
    """

    def __init__(self, data: Any, skip: Collection[int] = ()) -> None:
        self._data = data
        self._lazy = is_lazy(data)
        self._skip = frozenset(skip)
        self._start = self._stop = 0
        self._slab: np.ndarray | None = None

    def _spans(self) -> Iterator[tuple[int, int]]:
        """Yield ``(start, stop)`` index spans for each slab along the first axis."""
        if not self._lazy or self._data.ndim == 0:
            yield 0, len(self._data) if self._data.ndim else 1
            return
        size = np.dtype(self._data.dtype).itemsize * prod(self._data.shape[1:])
        limit = _slab_bytes()
        start = stop = 0
        for n in self._data.chunks[0]:
            if self._skip.issuperset(range(stop, stop + n)):
                if stop > start:
                    yield start, stop
                start = stop = stop + n
                continue
            if stop > start and (stop + n - start) * size > limit:
                yield start, stop
                start = stop
            stop += n
        if stop > start:
            yield start, stop

    def __iter__(self) -> Iterator[np.ndarray]:
        """Yield each computed slab along the first axis."""
        for start, stop in self._spans():
            yield self._read(start, stop)

    def __getitem__(self, index: int) -> np.ndarray:
        """Return the slice at ``index`` along the first axis.

        Computes and caches the containing slab if it is not already held,
        releasing the cache once the final index in the slab is read.
        """
        if not self._lazy:
            return np.asarray(self._data[index])
        if self._slab is None or not self._start <= index < self._stop:
            self._slab = None
            span = next((s for s in self._spans() if s[0] <= index < s[1]), None)
            if span is None:  # skipped, but requested explicitly
                return self._read(index, index + 1)[0]
            self._start, self._stop = span
            self._slab = self._read(self._start, self._stop)
        values = self._slab[index - self._start]
        if index == self._stop - 1:
            self._slab = None
        return values

    def _read(self, start: int, stop: int) -> np.ndarray:
        """Compute and return the slice ``start:stop`` along the first axis."""
        if not self._lazy:
            return np.asarray(self._data)
        part = self._data[start:stop] if self._data.ndim else self._data
        values = np.asarray(part.compute())
        if (recorder := _RECORDER.get()) is not None:
            recorder.record(self._data, start, stop, values)
        return values


class Recorder:
    """Record a summary of lazy arrays as they are computed during writing.

    Grid-array stress packages validate period arrays against each other at
    write time by checking which cells contain active values. Computing a Dask
    array solely for validation would duplicate the work already performed
    during writing. Instead, the package installs a ``Recorder`` before
    writing: whenever ``Slabs`` computes a slab of a tracked array, the
    recorder applies ``func`` to that slab. Once all slabs of an array have
    been seen, the flattened boolean result is stored in ``results`` under the
    array's Dask name so validation can reuse it without recomputing.

    When the writer creates a reshaped or otherwise value-preserving view of a
    tracked array, call ``derived`` so slabs computed from the new Dask array
    are recorded under the original array's name.

    Identical results (such as repeated boundary cell masks across stress
    periods) are deduplicated in memory.

    Parameters
    ----------
    names : iterable of str
        Dask names of the arrays to record.
    func : callable
        Elementwise predicate applied to each computed slab (for example,
        ``flopy4.mf6.period_arrays.has_value``).
    """

    def __init__(self, names: Iterable[str], func: Callable[[np.ndarray], np.ndarray]) -> None:
        self.results: dict[str, np.ndarray] = {}
        self._func = func
        self._names = {n: n for n in names}  # dask name -> original tracked name
        self._partial: dict[str, tuple[np.ndarray, set[tuple[int, int]]]] = {}
        self._distinct: dict[tuple[int, bytes], np.ndarray] = {}

    def derived(self, data: Any, source: Any) -> None:
        """Register ``data`` as a value-preserving view of ``source``."""
        if is_lazy(data) and is_lazy(source) and source.name in self._names:
            self._names[data.name] = self._names[source.name]

    def record(self, data: Any, start: int, stop: int, values: np.ndarray) -> None:
        """Record ``func(values)`` for slice ``start:stop`` if ``data`` is tracked."""
        name = self._names.get(data.name)
        if name is None or name in self.results:
            return
        result, seen = self._partial.setdefault(name, (np.empty(data.size, bool), set()))
        row = prod(data.shape[1:])
        result[start * row : stop * row] = self._func(values).reshape(-1)
        seen.add((start, stop))
        if sum(b - a for a, b in seen) == (len(data) if data.ndim else 1):
            del self._partial[name]
            key = (result.size, np.packbits(result).tobytes())
            self.results[name] = self._distinct.setdefault(key, result)


_RECORDER: ContextVar[Recorder | None] = ContextVar("recorder", default=None)


@contextmanager
def recording(recorder: Recorder | None) -> Iterator[None]:
    """Activate ``recorder`` so ``Slabs`` reports computed slabs within this block.

    Stored in a ``ContextVar`` rather than threaded through writer signatures.
    """
    token = _RECORDER.set(recorder)
    try:
        yield
    finally:
        _RECORDER.reset(token)


def derived(data: Any, source: Any) -> None:
    """Register ``data`` with the active recorder as derived from ``source``."""
    if (recorder := _RECORDER.get()) is not None:
        recorder.derived(data, source)
