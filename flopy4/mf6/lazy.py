"""Lazy arrays, like dask's: computed on request, so read a few chunks at a time."""

from collections.abc import Callable, Collection, Iterable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from math import prod
from typing import Any

import numpy as np


def is_lazy(data: Any) -> bool:
    """Whether `data` is a chunked array whose values are computed on
    request. Takes the array itself, not a DataArray holding it."""
    return hasattr(data, "compute") and getattr(data, "chunks", None) is not None


def _slab_bytes() -> int:
    """The most a slab may hold (see `Slabs`): dask's ``array.chunk-size``."""
    try:
        import dask
        from dask.utils import parse_bytes
    except ImportError:
        return 128 * 2**20
    return parse_bytes(dask.config.get("array.chunk-size"))


LOADED = "mf6-file-"
"""What the dask name of an array read from files on request (see
`lazy_load.LoadedArray`) starts with."""


def _readers(data: Any) -> dict[str, Any]:
    """The `LoadedArray`s in a lazy array's dask graph, by dask name:
    those it, or the arrays it's computed from, read their files with."""
    graph = data.__dask_graph__() if hasattr(data, "__dask_graph__") else None
    found = {}
    for layer in getattr(graph, "layers", {}).values():
        # dask keeps what an array reads from under this key
        for key in layer if len(layer) == 1 else ():
            if isinstance(key, str) and key.startswith("original-" + LOADED):
                found[key.removeprefix("original-")] = layer[key]
    return found


def source_files(data: Any) -> list[Any]:
    """The files (see `lazy_load.ArrayFile`) a lazy array reads when it's
    computed."""
    readers = _readers(data).values() if is_lazy(data) else ()
    return [p for r in readers for p in r.parts if not isinstance(p, np.ndarray)]


def loaded_files(data: Any) -> tuple[Any, ...]:
    """The file each control record of an array was in, None for one with
    none, if the array is as loaded from them on request; empty if it isn't."""
    reader = _readers(data).get(getattr(data, "name", "")) if is_lazy(data) else None
    if reader is None:
        return ()
    return tuple(None if isinstance(p, np.ndarray) else p for p in reader.parts)


def same_values(a: Any, b: Any) -> bool:
    """Whether two arrays have the same shape and values. Lazy ones are
    compared a few chunks at a time, unless they're the same by name."""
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
    """
    Read an array along its first axis (layers, say) a slab at a time.

    A slab is a run of whole chunks along the first axis, with every chunk
    across the other axes, so it holds whole layers. That's what a writer
    needs: MF6 reads an array in C order, a layer at a time and a row at a
    time, so a chunk covering only some of a layer's rows or columns can't
    be written on its own.

    A slab is as many first-axis chunks as fit in dask's ``array.chunk-size``,
    at least one. Taking more than one helps when the array is computed from
    another chunked differently, e.g. several layers to a chunk: computing a
    layer at a time would read each of those chunks once per layer, but a
    slab holding them reads it once.

    Iterate to get each slab, or index to get one layer (or whatever the first
    axis is). Indexing keeps the slab until its last index is read, so reading
    every index in order computes each chunk once.

    An array chunked only along its other axes (rows, say) is one slab, and
    is computed whole. So is a numpy array, which is already in memory.

    Pass `skip` with indices of the first axis that won't be read, e.g.
    layers kept in files of their own. A chunk holding only those isn't put
    in any slab, so it's not computed when the others are. Iterating leaves
    it out, and indexing one computes it on its own.
    """

    def __init__(self, data: Any, skip: Collection[int] = ()) -> None:
        self._data = data
        self._lazy = is_lazy(data)
        self._skip = frozenset(skip)
        self._start = self._stop = 0
        self._slab: np.ndarray | None = None

    def _spans(self) -> Iterator[tuple[int, int]]:
        """Each slab's start and stop along the first axis."""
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
        """Each slab, computed."""
        for start, stop in self._spans():
            yield self._read(start, stop)

    def __getitem__(self, index: int) -> np.ndarray:
        """The values at `index` of the first axis, computed with the rest of
        its slab, unless the slab is already held."""
        if not self._lazy:
            return np.asarray(self._data[index])
        if self._slab is None or not self._start <= index < self._stop:
            self._slab = None
            span = next((s for s in self._spans() if s[0] <= index < s[1]), None)
            if span is None:  # skipped, but read after all
                return self._read(index, index + 1)[0]
            self._start, self._stop = span
            self._slab = self._read(self._start, self._stop)
        values = self._slab[index - self._start]
        if index == self._stop - 1:
            self._slab = None
        return values

    def _read(self, start: int, stop: int) -> np.ndarray:
        """The values from `start` to `stop` along the first axis, computed;
        a numpy array's are all of them."""
        if not self._lazy:
            return np.asarray(self._data)
        part = self._data[start:stop] if self._data.ndim else self._data
        values = np.asarray(part.compute())
        if (recorder := _RECORDER.get()) is not None:
            recorder.record(self._data, start, stop, values)
        return values


class Recorder:
    """
    Record something about lazy arrays' values as they're computed, so it
    needn't be computed again.

    A grid package's period arrays are checked against each other when the
    package is written. The check only needs to know which cells have a
    value, but finding that out for a dask array means computing it, and the
    write computes it anyway. So the package sets up a recorder for its dask
    arrays, then writes. Whenever `Slabs` computes a slab of one of them, the
    recorder applies `func` to the slab's values and keeps the result. Once
    it's seen all of an array, the result goes in `results`, flattened, under
    the array's dask name. The check uses those instead of computing the
    arrays again.

    The writer sometimes makes a new array from one it's given before writing
    it, e.g. shaping it like the grid. The new array has its own dask name,
    so `derived` tells the recorder to record it as the original.

    Identical results, e.g. the same boundary cells in many periods, are only
    kept once.

    Parameters
    ----------
    names : iterable of str
        Dask names of the arrays to record.
    func : callable
        What to record, applied to each slab's values elementwise, e.g.
        `flopy4.mf6.period_arrays.has_value`.
    """

    def __init__(self, names: Iterable[str], func: Callable[[np.ndarray], np.ndarray]) -> None:
        self.results: dict[str, np.ndarray] = {}
        self._func = func
        self._names = {n: n for n in names}  # dask name -> name to record it as
        self._partial: dict[str, tuple[np.ndarray, set[tuple[int, int]]]] = {}
        self._distinct: dict[tuple[int, bytes], np.ndarray] = {}

    def derived(self, data: Any, source: Any) -> None:
        """Record `data` as `source`, which it was made from without changing
        the values or their order (a reshape, say)."""
        if is_lazy(data) and is_lazy(source) and source.name in self._names:
            self._names[data.name] = self._names[source.name]

    def record(self, data: Any, start: int, stop: int, values: np.ndarray) -> None:
        """Record `func` of `values`, those of `data` from `start` to `stop`
        along its first axis, if it's an array we're recording."""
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
    """
    Have `Slabs` report to `recorder` in this block, if one is given.

    This is a context variable instead of a parameter so the writer code in
    between needn't know about it.
    """
    token = _RECORDER.set(recorder)
    try:
        yield
    finally:
        _RECORDER.reset(token)


def derived(data: Any, source: Any) -> None:
    """Tell the current recorder, if any, to record `data` as `source`, which
    it was made from without changing the values or their order."""
    if (recorder := _RECORDER.get()) is not None:
        recorder.derived(data, source)
