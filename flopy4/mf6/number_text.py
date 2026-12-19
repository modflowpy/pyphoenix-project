"""Numbers as text, the same text with or without pyarrow: its C++ is faster
than Python's `repr`, and can run on several threads at once."""

from collections import deque
from collections.abc import Callable, Iterable, Iterator
from concurrent.futures import Future, ThreadPoolExecutor
from itertools import chain, islice
from typing import Any, NamedTuple, TypeVar

import numpy as np
from numpy.typing import NDArray

try:
    import pyarrow as pa
    import pyarrow.compute as pc
except ImportError:
    pa = pc = None

T = TypeVar("T")

_THREADS = 4
# with fewer values than this, pyarrow's fixed cost is more than it saves
_MIN_VALUES = 256


class Columns(NamedTuple):
    """List rows' numbers by column, and their boundnames, if any, empty
    for a row without one."""

    numbers: list[np.ndarray]
    boundnames: list[str] | None = None


def _use_arrow(size: int, *dtypes: np.dtype) -> bool:
    return (
        pa is not None
        and size >= _MIN_VALUES
        and all(t.kind in "iu" or (t.kind == "f" and t.itemsize <= 8) for t in dtypes)
    )


def _strings(values: NDArray) -> Any:
    """A 1D array's values as pyarrow strings, each as `repr` writes it."""
    if values.dtype.kind != "f":
        return pc.cast(pa.array(values.astype(values.dtype.newbyteorder("="))), pa.string())
    values = values.astype(np.float64, copy=False)
    size = np.abs(values)
    negative_zero = (values == 0) & np.signbit(values)
    whole = (values == np.floor(values)) & (size < 1e15) & ~negative_zero
    text = pc.cast(pa.array(values), pa.string())
    if whole.any():  # pyarrow leaves off the ".0"
        ints = pc.cast(pa.array(np.where(whole, values, 0).astype(np.int64)), pa.string())
        text = pc.if_else(pa.array(whole), pc.binary_join_element_wise(ints, ".0", ""), text)
    # outside this range the two may write exponents differently
    other = ~whole & ~((size >= 1e-3) & (size < 1e9))
    if other.any():
        reprs = pa.array(list(map(repr, values[other].tolist())), pa.string())
        text = pc.replace_with_mask(text, pa.array(other), reprs)
    return text


def _join(strings: Any, width: int, separator: str) -> Any:
    """Join each `width` pyarrow strings into one."""
    offsets = pa.array(np.arange(0, len(strings) + 1, width), pa.int32())
    return pc.binary_join(pa.ListArray.from_arrays(offsets, strings), separator)


def array_text(values: NDArray) -> str:
    """A 2D array of numbers as text, a line per row."""
    if _use_arrow(values.size, values.dtype):
        rows = _join(_strings(values.ravel()), values.shape[1], " ")
        return _join(rows, len(rows), "\n")[0].as_py()
    return "\n".join(" ".join(map(repr, row)) for row in values.tolist())


def columns_text(columns: Columns, inset: str = "") -> str:
    """List rows as text, a line per row, each starting with `inset` and
    ending with a newline. Boundnames are written as given."""
    numbers, names = columns
    if _use_arrow(sum(map(len, numbers)), *(c.dtype for c in numbers)):
        rows = pc.binary_join_element_wise(*map(_strings, numbers), " ")
        if names is not None:
            ends = pa.array([f" {name}" if name else "" for name in names], pa.string())
            rows = pc.binary_join_element_wise(rows, ends, "")
        return inset + _join(rows, len(rows), "\n" + inset)[0].as_py() + "\n"
    lines = [" ".join(map(str, row)) for row in zip(*(c.tolist() for c in numbers))]
    if names is not None:
        lines = [f"{line} {name}" if name else line for line, name in zip(lines, names)]
    return "".join([f"{inset}{line}\n" for line in lines])


def map_in_order(function: Callable[[T], str], items: Iterable[T]) -> Iterator[str]:
    """`map`, on a few threads if there's pyarrow to gain by it. Items are
    read in order, on the caller's thread, and only a few ahead."""
    items = iter(items)
    first = list(islice(items, 2))
    if pa is None or len(first) < 2:
        yield from map(function, chain(first, items))
        return
    with ThreadPoolExecutor(_THREADS) as pool:
        waiting: deque[Future[str]] = deque()
        for item in chain(first, items):
            waiting.append(pool.submit(function, item))
            if len(waiting) == 2 * _THREADS:
                yield waiting.popleft().result()
        while waiting:
            yield waiting.popleft().result()
