"""Shared type definitions for flopy4.mf6 packages."""

from collections.abc import Callable, Iterable
from datetime import datetime
from os import PathLike
from pathlib import PurePath
from typing import Any, Protocol, TypeAlias, TypeVar

import attrs
import numpy as np
import xarray as xr

from flopy4.utils import fortran_float

_DT = TypeVar("_DT", bound=np.generic, covariant=True)

Scalar: TypeAlias = bool | int | np.integer | float | np.floating | str | PurePath | datetime
"""A single, non-array value -- covers every leaf DFN scalar type
(including numpy scalar dtypes) plus PurePath/datetime for path- and
time-typed fields. Usable directly in `isinstance()` checks (PEP 604
unions support this natively)."""


class _ArrayLike(Protocol[_DT]):
    """Structural stand-in for "ndarray or duck array of this dtype".

    Matches anything exposing `.dtype`/`.shape` like `numpy.ndarray` does —
    `dask.array.Array`, and other duck arrays (sparse, cupy, xarray-backed,
    ...) — without enumerating specific libraries or importing them here.
    Used for griddata and READARRAY period fields, which may be lazy
    (see `lazy.py`; the writer streams them).
    """

    @property
    def dtype(self) -> np.dtype[_DT]: ...
    @property
    def shape(self) -> tuple[int, ...]: ...


IntArrayLike: TypeAlias = _ArrayLike[np.int64]
FloatArrayLike: TypeAlias = _ArrayLike[np.float64]


@attrs.frozen
class TimeArraySeriesRef:
    """A period's array given by a time-array series, by its name, which
    MF6 interpolates in time: ``RECHARGE TIMEARRAYSERIES <name>``.

    This is the typed form. A plain name, ``recharge={0: "rchseries"}``, is
    also accepted at init and converted to this, but mypy rejects it: the
    conversion happens after init, not in a field converter.
    """

    name: str

    def __str__(self) -> str:
        return self.name


@attrs.frozen
class TimeSeriesRef:
    """A table row's value given by a time series, by its name, which MF6
    interpolates in time: ``CHD`` row ``1 1 1 headseries``.

    This is the typed form. A plain name, ``(cellid, "headseries")``, is
    also accepted and converted to this by the column's converter, but
    mypy rejects it.
    """

    name: str

    def __str__(self) -> str:
        return self.name


def to_ts_value(v: Any) -> Any:
    """attrs converter for a time-series column: a name (a string that
    isn't a number) to a `TimeSeriesRef`, a numeric string to a float,
    anything else as is."""
    if not isinstance(v, str):
        return v
    try:
        return fortran_float(v)
    except ValueError:
        return TimeSeriesRef(v)


def to_double(v: Any) -> Any:
    """attrs converter for a double: a numeric string to a float,
    anything else as is."""
    if not isinstance(v, str):
        return v
    try:
        return fortran_float(v)
    except ValueError:
        return v


def to_ts_values(v: Any) -> Any:
    """attrs converter for a time-series array column (a row's aux values):
    each value as `to_ts_value` converts it, as a tuple."""
    if v is None:
        return None
    return tuple(to_ts_value(x) for x in v)


def _wrap(v) -> list:
    """A single value (a str or path is one value, not an iterable) as a
    one-element list, else the values as a list."""
    if isinstance(v, (str, bytes, PathLike)) or not isinstance(v, Iterable):
        return [v]
    return list(v)


def to_list(convert: Callable) -> Callable[[Any], list]:
    """attrs converter to a list, each element through `convert`."""
    return lambda v: [convert(x) for x in _wrap(v)]


def to_array(dtype) -> Callable[[Any], np.ndarray]:
    """attrs converter to a 1D array of `dtype`."""
    return lambda v: np.asarray(_wrap(v), dtype=dtype)


def _is_dask(x: Any) -> bool:
    return type(x).__module__.split(".")[0] == "dask"


def reshape(v: Any, shape: tuple) -> Any:
    """`v` as a numpy array of `shape`, or a dask array if it's one or a
    DataArray of one."""
    data = v.data if isinstance(v, xr.DataArray) else v
    return (data if _is_dask(data) else np.asarray(data)).reshape(shape)


def array_eq(a: Any, b: Any) -> bool:
    """Array-aware equality for component fields.

    - ``None`` equals only ``None``; dicts (e.g. time-array series) are
      compared key by key.
    - Shape and dtype must match, except that a 0-d array (a value given
      for a whole array, a CONSTANT) equals an array holding it
      everywhere. NaNs at the same position compare equal.
    - Tuples (inline arrays) compare like arrays, but integers and
      floats by value: a row's ``(1, 2)`` equals the ``(1.0, 2.0)`` read
      back.
    - Dask arrays are never computed: they are equal only if shape, dtype,
      chunks and graph name match. A dask array never equals a numpy array.
    """
    if a is b:
        return True
    if a is None or b is None:
        return False
    if isinstance(a, TimeArraySeriesRef) or isinstance(b, TimeArraySeriesRef):
        return a == b
    if isinstance(a, dict) or isinstance(b, dict):
        return (
            isinstance(a, dict)
            and isinstance(b, dict)
            and a.keys() == b.keys()
            and all(array_eq(a[k], b[k]) for k in a)
        )
    if _is_dask(a) or _is_dask(b):
        return (
            _is_dask(a)
            and _is_dask(b)
            and a.shape == b.shape
            and a.dtype == b.dtype
            and a.chunks == b.chunks
            and a.name == b.name
        )
    # an inline array is a tuple, of ints or floats as given or read
    numeric = not (isinstance(a, np.ndarray) and isinstance(b, np.ndarray))
    try:
        a, b = np.asarray(a), np.asarray(b)
    except ValueError:
        # ragged sequences, which aren't arrays
        return bool(a == b)
    if a.shape != b.shape:
        if a.ndim and b.ndim or not (a.size and b.size):
            return False
        a, b = np.broadcast_arrays(a, b)
    if a.dtype != b.dtype and not (numeric and {a.dtype.kind, b.dtype.kind} <= set("iuf")):
        return False
    return bool(np.array_equal(a, b, equal_nan=a.dtype.kind in "fc" or b.dtype.kind in "fc"))


ARRAY_EQ = attrs.cmp_using(eq=array_eq)
"""``eq=`` value for attrs fields holding arrays."""
