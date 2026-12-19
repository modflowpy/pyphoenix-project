"""Period array fields (WELG's q, RCHA's recharge/irch/aux), stored per period.

Each field holds only the periods it's given, keyed by 0-based stress period:
``{0: arr, 3: arr}``. Periods fill forward: a period with no key repeats the
previous one, as a period block missing from the file does in MF6. Aux nests
the same way, ``aux[kper][name]``.

How a period fills forward depends on the package:

- Layer-array packages (RCHA, EVTA, SPCA) fill each array forward on its
  own until it's given again.
- Grid packages (CHDG, WELG, ...; those with a ``readarraygrid`` option)
  do too, as MF6's loader does, but MF6 keeps a period's values only at its
  active cells, so a filled-forward array must match them (``check_grid_periods``).
  A ``None`` period, ``q={3: None}``, clears every boundary, as an empty
  period block does, so each stress field given in that period must be
  ``None``, and given again before any later period with active cells. An
  array that's entirely ``FILL_DNODATA`` means the same, and is stored as
  ``None``, unless it's a dask array, which isn't computed to check. (The
  DFNs say stress arrays are required in each period block and only aux
  fills forward; flopy4 follows the loader for now.)

In layer-array packages a period's value can instead be a time-array
series, by name (`TimeArraySeriesRef`), whose arrays MF6 interpolates in
time: ``recharge={0: TimeArraySeriesRef("rchseries")}``, written
``RECHARGE TIMEARRAYSERIES rchseries``. A plain name, ``{0: "rchseries"}``,
works at runtime too, but isn't the typed form: mypy rejects it, since the
conversion happens in ``Package._init_period_arrays``, after init.

A series link holds only until the next period block: MF6 ends it there if
the block doesn't give the array, and sets the array to zero. A ``None``
period ends a link, ``recharge={0: TimeArraySeriesRef("rchseries"), 2:
None}``, and is written as that block without the array (an empty block, if
it gives nothing else). A link not ended carries forward, as no block does,
and is written again in any block written for another array.
A ``None`` anywhere else in a layer-array package is an error
(``check_series_link_ends``).

A grid package's arrays are checked when it's written, not when it's made,
since only values in the model's active cells matter and the grid may not be
known until then. Numpy arrays are checked before any files are written. Dask
arrays are checked after, from what the write computed (see
``flopy4.mf6.lazy.Recorder``), so each is only computed once. This means a
package that fails the check may leave some files written. An array the write
didn't compute, e.g. one loaded lazily from a file and written back unchanged,
is computed for the check. A package with one stress array and no aux has
nothing to check.
"""

import warnings
from collections.abc import Mapping
from itertools import accumulate, pairwise, product
from typing import Any, Optional

import attrs
import numpy as np

from flopy4.mf6._types import TimeArraySeriesRef, _is_dask
from flopy4.mf6.constants import FILL_DNODATA, FILL_INT64


def is_grid_package(cls: type) -> bool:
    """Whether a package reads its period blocks as grid packages do (CHDG,
    WELG, ...): those have a ``readarraygrid`` option."""
    return "readarraygrid" in attrs.fields_dict(cls)


def _is_int(arr: Any) -> bool:
    return np.dtype(arr.dtype).kind in "iu"


def has_value(arr: Any) -> Any:
    """Whether each value of an array is a stress, i.e. not ``FILL_DNODATA``."""
    return arr != FILL_DNODATA


def all_nodata(arr: Any) -> bool:
    """Whether an array is entirely ``FILL_DNODATA``: no stress in any cell."""
    return bool((arr == FILL_DNODATA).all())


def is_cleared(value: Any) -> bool:
    """Whether a grid package's period array means no stress in any cell:
    ``None``, or a float array entirely ``FILL_DNODATA``. A dask array isn't
    computed to check; MF6 reads one with no values as no stress too."""
    return value is None or (
        hasattr(value, "shape") and not _is_dask(value) and not _is_int(value) and all_nodata(value)
    )


def _as_array(value: Any) -> Any:
    # Keep anything array-like (dask included) as it is, a time-array series
    # reference, given by name or not, and None (a cleared grid period).
    if value is None:
        return None
    if isinstance(value, str):
        return TimeArraySeriesRef(value)
    if hasattr(value, "shape") or isinstance(value, TimeArraySeriesRef):
        return value
    return np.asarray(value)


def split_tas(periods: Mapping[int, Any]) -> tuple[dict[int, Any], dict[int, Any]]:
    """Split ``{kper: value}`` into its arrays and its time-array series
    references, for either form (aux's ``{kper: {name: value}}`` too).
    """
    arrays: dict[int, Any] = {}
    refs: dict[int, Any] = {}
    for kper, value in periods.items():
        if isinstance(value, Mapping):
            a = {n: v for n, v in value.items() if not isinstance(v, TimeArraySeriesRef)}
            r = {n: v for n, v in value.items() if isinstance(v, TimeArraySeriesRef)}
            if a or not r:
                arrays[kper] = a
            if r:
                refs[kper] = r
        elif isinstance(value, TimeArraySeriesRef):
            refs[kper] = value
        else:
            arrays[kper] = value
    return arrays, refs


def check_grid_periods(
    stress: Mapping[str, Mapping[int, Any]],
    aux: Optional[Mapping[int, Mapping[str, Any]]],
    domain: Optional[np.ndarray] = None,
    computed: Mapping[str, np.ndarray] = {},
) -> None:
    """Check a grid package's periods read as MF6's grid-array loader reads them.

    In each period block, the first array written (stress fields as declared,
    then aux) with a value in any cell sets the active cells, and MF6 keeps
    values only there. An aux array sets them only if the block gives no stress
    field, so a block whose stress fields have no value in an active cell has
    no boundaries. Each other array in the block then needs a value in every
    active cell, and an array filled forward from an earlier block needs the
    same active cells it was last given with. A clear (None) must clear every
    stress field given in its block, and a cleared field must be given again
    before a later block with active cells.

    Each dask array is read once, a few chunks at a time, and a block's active
    cells are held in memory. An array given as one value has it in every cell.

    ``domain`` (flat, by user node) marks the model's active cells: values
    elsewhere don't matter, as MF6 ignores them. ``computed`` has `has_value`
    of any dask arrays already computed, flattened, by dask name, so they
    needn't be computed again (see ``flopy4.mf6.lazy.Recorder``).
    """
    last: dict[str, np.ndarray] = {}  # active cells each array was last given with
    cleared: set[str] = set()  # stress fields cleared and not given since
    for kper in sorted({k for p in stress.values() for k in p} | set(aux or {})):
        block = {n: p[kper] for n, p in stress.items() if kper in p}
        block |= {f"aux {n!r}": a for n, a in (aux or {}).get(kper, {}).items()}
        removed = {n: last.pop(n) for n in block if n in last}
        stress_given = {n for n in stress if kper in stress[n]}
        nones = {n for n in stress_given if block[n] is None}
        if nones and nones != stress_given:
            raise ValueError(
                f"period {kper}: {', '.join(sorted(nones))} cleared (None) but "
                f"{', '.join(sorted(stress_given - nones))} given; MF6 can't clear "
                "one field, so clear all of them or give each an array"
            )
        cleared = (cleared - stress_given) | nones
        given = {
            n: computed[a.name] if _is_dask(a) and a.name in computed else has_value(a)
            for n, a in block.items()
            if a is not None
        }
        first = active = None
        for name, has in given.items():
            has = np.asarray(has)
            if domain is not None:
                has = has & domain
            given[name] = has
            if (name in stress_given or not stress_given) and has.any():
                first, active = name, has
                break
        if active is None:
            # MF6 stores nothing for a block with no boundaries
            last |= removed
            cleared |= stress_given
            continue
        if cleared:
            raise ValueError(
                f"period {kper}: {', '.join(sorted(cleared))} cleared earlier and "
                "not given again; MF6 would fill its old values forward"
            )
        for name, has in given.items():
            if (~has & active).any():
                raise ValueError(
                    f"period {kper}: {name} has no value in some of the cells "
                    f"{first} sets; MF6 would read FILL_DNODATA there"
                )
        for name, cells in last.items():
            cells, act = np.broadcast_arrays(cells, active)
            if not np.array_equal(cells, act):
                raise ValueError(
                    f"period {kper}: {first} sets other cells than {name} was "
                    f"last given with, so MF6 would fill {name} forward to the "
                    f"wrong cells; give {name} again in period {kper}"
                )
        # the same cells for every array, so hold them once
        last = dict.fromkeys([*last, *given], active)


def check_series_link_ends(name: str, periods: Mapping[int, Any]) -> None:
    """Raise if a layer-array package's period is ``None`` other than
    where it ends a time-array series link: the array's last period given
    before it is a series (each aux name on its own, in any case, for
    ``{kper: {name: value}}``)."""
    by_name: dict[str, dict[int, Any]] = {}
    for kper, value in periods.items():
        if isinstance(value, Mapping):
            for n, v in value.items():
                by_name.setdefault(f"{name} {n.lower()!r}", {})[kper] = v
        else:
            by_name.setdefault(name, {})[kper] = value
    for label, values in by_name.items():
        linked = False
        for kper in sorted(values):
            if values[kper] is None and not linked:
                raise ValueError(
                    f"{label}: period {kper} is None, which in a layer-array package "
                    "only ends a time-array series link (the array's last period given "
                    "before it must be a series)"
                )
            linked = isinstance(values[kper], TimeArraySeriesRef)


def _given_periods(value: Any) -> np.ndarray:
    """Which periods of a dense ``(nper, ...)`` dask array have a value. Reads
    a chunk of cells at a time, for the periods with no value found yet."""
    given = np.zeros(value.shape[0], dtype=bool)
    bounds = [[slice(*b) for b in pairwise(accumulate(c, initial=0))] for c in value.chunks[1:]]
    for cells in product(*bounds):
        left = np.flatnonzero(~given)
        if not left.size:
            break
        has = value[(left, *cells)] != FILL_DNODATA
        given[left] = np.asarray(has.any(axis=tuple(range(1, has.ndim))))
    return given


def split_periods(value: Any) -> dict[int, Any]:
    """Split a dense ``(nper, ...)`` array into ``{kper: array}``.

    A float period that's entirely ``FILL_DNODATA`` means the period isn't
    given, so it's dropped and the previous period fills forward. To clear
    a grid package's period, use the dict form. Integer arrays have no such
    value and keep every period.
    """
    value = value if hasattr(value, "shape") else np.asarray(value)
    if value.ndim < 2:
        raise ValueError(f"dense period array needs a leading nper axis, got shape {value.shape}")
    if _is_int(value):
        given = np.ones(value.shape[0], dtype=bool)
    elif _is_dask(value):
        given = _given_periods(value)
    else:
        given = np.array([not all_nodata(v) for v in value], dtype=bool)
    return {int(kper): value[kper] for kper in np.flatnonzero(given)}


def to_period_dict(value: Any) -> Optional[dict[int, Any]]:
    """Convert a period array field's value to ``{kper: array}``.

    Accepts the dict form (kept, with each value made an array) or a dense
    ``(nper, ...)`` array (see ``split_periods``).
    """
    if value is None:
        return None
    if isinstance(value, Mapping):
        return {int(kper): _as_array(arr) for kper, arr in sorted(value.items())}
    return split_periods(value)


def to_named_period_dict(value: Any) -> Optional[dict[int, dict[str, Any]]]:
    """Convert dynamically named period arrays (aux) to ``{kper: {name: array}}``.

    Accepts that form, or the by-name form ``{name: dense (nper, ...) array}``,
    whose periods are split as ``split_periods`` does.
    """
    if value is None:
        return None
    if not isinstance(value, Mapping):
        raise TypeError(f"expected a dict of named period arrays, got {type(value).__name__}")
    if all(isinstance(k, str) for k in value):
        periods: dict[int, dict[str, Any]] = {}
        for name, dense in value.items():
            for kper, arr in split_periods(dense).items():
                periods.setdefault(kper, {})[name] = arr
        return dict(sorted(periods.items()))
    return {
        int(kper): {str(name): _as_array(arr) for name, arr in arrays.items()}
        for kper, arrays in sorted(value.items())
    }


def _fill_value(arr: Any) -> Any:
    return FILL_INT64 if _is_int(arr) else FILL_DNODATA


def stack_periods(rows: list[Any], shape: tuple[int, ...], dtype: Any) -> Any:
    """Stack each period's values, an array or one value, into a
    ``(nper, *shape)`` array: a dask array if any of them is one."""
    if any(_is_dask(row) for row in rows):
        import dask.array as da

        return da.stack([da.broadcast_to(da.asarray(r), shape).astype(dtype) for r in rows])
    out = np.empty((len(rows), *shape), dtype=dtype)
    for kper, row in enumerate(rows):
        out[kper] = row
    return out


def dense(
    periods: Mapping[int, Any],
    nper: int,
    fill_forward: bool = True,
    shape: Optional[tuple[int, ...]] = None,
) -> Any:
    """Stack ``{kper: array}`` into a dense ``(nper, ...)`` array, a dask
    array if any period is one.

    A 0-d array (a period given as one value, a CONSTANT) fills its periods.
    Each period's shape is that of the periods given in full, else
    ``shape``, which must then be given.

    A period missing from ``periods`` holds the last value at or before it
    (``fill_forward``), or a fill value: ``FILL_DNODATA`` for floats and
    ``FILL_INT64`` for integers. A ``None`` (cleared) period is filled too.
    Periods past ``nper`` are dropped, with a warning.
    """
    if not periods:
        raise ValueError("no periods to stack")
    if refs := split_tas(periods)[1]:
        raise ValueError(
            f"periods {sorted(refs)} come from a time-array series, which can't be made dense yet"
        )
    if past := [kper for kper in periods if kper >= nper]:
        warnings.warn(f"periods {past} are past NPER ({nper}), dropped", stacklevel=2)
    arrays = [a for a in periods.values() if a is not None]
    if not arrays:
        raise ValueError("every period is cleared, so no array gives the shape")
    first = _as_array(arrays[0])
    full = next((a for a in arrays if np.ndim(a) > 0), None)
    if full is not None:
        shape = _as_array(full).shape
    elif shape is None:
        raise ValueError(
            "every period is one value, so no array gives the shape: give an array, "
            "attach the package to a model, or pass its dims"
        )
    fill = _fill_value(first)
    rows: list[Any] = [fill] * nper
    starts = sorted(periods)
    for i, kper in enumerate(starts):
        if kper >= nper:
            break
        stop = min([*starts[i + 1 : i + 2], nper]) if fill_forward else kper + 1
        if periods[kper] is not None:
            rows[kper:stop] = [periods[kper]] * (stop - kper)
    return stack_periods(rows, shape, first.dtype)
