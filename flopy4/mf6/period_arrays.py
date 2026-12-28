"""Helpers for period array fields (such as WELG ``q`` and RCHA ``recharge``).

Period array fields store only explicitly specified stress periods, keyed by
0-based stress period index (for example, ``{0: arr, 3: arr}``). Omitted
periods carry forward the preceding period, matching MF6 behavior when a
``PERIOD`` block is absent. Auxiliary arrays nest by stress period and name:
``aux[kper][name]``.

Carry-forward semantics depend on the package type:

- **Layer-array packages** (RCHA, EVTA, SPCA; ``READASARRAYS``): each array
  carries forward independently until replaced.
- **Grid-array packages** (CHDG, WELG, ...; ``READARRAYGRID``): arrays carry
  forward as in MF6's grid-array loader, where MF6 retains values only at
  active boundary cells, so carried-forward arrays must match the active
  boundary mask (see ``check_grid_periods``). Setting a stress field to
  ``None`` (for example, ``q={3: None}``) clears all boundaries in that period
  (written as an empty ``PERIOD`` block); every stress field specified in that
  period must be ``None`` and must be supplied again before any later period
  with active cells. A NumPy array filled entirely with ``FILL_DNODATA`` is
  normalized to ``None``; Dask arrays are not computed during initialization.

In layer-array packages, a period entry may instead be a
``TimeArraySeriesRef`` referencing a time-array series (written as
``RECHARGE TIMEARRAYSERIES <name>``). Plain string names are also accepted at
runtime and converted in ``Package._init_period_arrays``. A series link ends at
the next ``PERIOD`` block that omits the array; specify ``None`` to explicitly
end a link (for example, ``recharge={0: TimeArraySeriesRef("s"), 2: None}``).
Using ``None`` anywhere else in a layer-array package raises an error (see
``check_series_link_ends``).

Grid-array packages are validated at write time once the model grid and active
domain are known. NumPy arrays are checked before writing begins; Dask arrays
are checked after writing using masks captured by ``flopy4.mf6.lazy.Recorder``
so each array is computed once.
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
    """Return whether ``cls`` is a grid-array stress package (has ``readarraygrid``)."""
    return "readarraygrid" in attrs.fields_dict(cls)


def _is_int(arr: Any) -> bool:
    return np.dtype(arr.dtype).kind in "iu"


def has_value(arr: Any) -> Any:
    """Return a boolean mask of cells that contain a value (not ``FILL_DNODATA``)."""
    return arr != FILL_DNODATA


def all_nodata(arr: Any) -> bool:
    """Return whether every element of ``arr`` equals ``FILL_DNODATA``."""
    return bool((arr == FILL_DNODATA).all())


def is_cleared(value: Any) -> bool:
    """Return whether a grid-array period entry clears all boundary cells.

    Returns ``True`` for ``None`` or an in-memory float array filled entirely
    with ``FILL_DNODATA``. Dask arrays are not computed to check.
    """
    return value is None or (
        hasattr(value, "shape") and not _is_dask(value) and not _is_int(value) and all_nodata(value)
    )


def _as_array(value: Any) -> Any:
    # Preserve array-like values (including Dask arrays), time-array series
    # references, and None (cleared grid period).
    if value is None:
        return None
    if isinstance(value, str):
        return TimeArraySeriesRef(value)
    if hasattr(value, "shape") or isinstance(value, TimeArraySeriesRef):
        return value
    return np.asarray(value)


def split_tas(periods: Mapping[int, Any]) -> tuple[dict[int, Any], dict[int, Any]]:
    """Split ``periods`` into plain arrays and ``TimeArraySeriesRef`` entries.

    Supports both ``{kper: value}`` and nested auxiliary ``{kper: {name: value}}``
    mappings.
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
    """Validate grid-array period blocks against MF6's ``READARRAYGRID`` rules.

    In each period block, the first non-empty array written (stress fields in
    declaration order, then auxiliary arrays if no stress field is given) sets
    the active boundary cells. Every other array in the block must define a
    value at all active boundary cells, and any array carried forward from an
    earlier block must have the same active boundary mask. Clearing with
    ``None`` must apply to all stress fields in the block, and cleared fields
    must be supplied again before any later period with active cells.

    Parameters
    ----------
    stress : mapping
        Stress period arrays keyed as ``{field_name: {kper: array}}``.
    aux : mapping, optional
        Auxiliary period arrays keyed as ``{kper: {aux_name: array}}``.
    domain : ndarray, optional
        Flat boolean mask of active model cells (by user node); inactive cells
        are ignored as in MF6.
    computed : mapping, optional
        Precomputed flattened ``has_value`` masks for Dask arrays keyed by Dask
        name (see ``flopy4.mf6.lazy.Recorder``).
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
    """Raise ``ValueError`` if ``None`` appears in a layer-array field without ending a series.

    In layer-array packages, ``None`` is valid only when the immediately
    preceding specified stress period for that array (or auxiliary variable) is
    a ``TimeArraySeriesRef``.
    """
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
    """Return a boolean mask of periods in a dense ``(nper, ...)`` Dask array with any value."""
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

    Float periods filled entirely with ``FILL_DNODATA`` are omitted so the
    previous period carries forward. Use the dict form to explicitly clear a
    grid-array period. Integer arrays retain every period.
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
    """Stack per-period arrays or scalars into a ``(nper, *shape)`` array.

    Returns a Dask array if any element of ``rows`` is a Dask array, otherwise
    a NumPy array.
    """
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
    """Stack ``{kper: array}`` into a dense ``(nper, ...)`` NumPy or Dask array.

    Scalar (0D) period entries broadcast to ``shape`` (inferred from any
    non-scalar period entry, or required via ``shape`` when all entries are
    scalar). Missing periods either carry forward the preceding period
    (``fill_forward=True``) or use ``FILL_DNODATA`` / ``FILL_INT64``. Cleared
    (``None``) periods receive the fill value. Periods at or beyond ``nper``
    are dropped with a warning.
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
