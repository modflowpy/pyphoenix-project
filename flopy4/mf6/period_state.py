"""Resolve per-period array states matching MF6's input context.

This module is package-agnostic: it takes period blocks ``{kper: {tag: value}}``
and returns dense ``{tag: (nper, ...) array}`` mappings, where each tag names a
stress field or an auxiliary variable. Both ``Package.period_states`` and
NetCDF export use this module.

Period updates follow MF6's stress-package array modes (see ``period_mode``):

- ``"layer"`` (RCHA, EVTA; ``READASARRAYS``): each array retains its values
  until replaced. An array linked to a time-array series holds ``FILL_DNODATA``
  while linked and after the link ends until replaced. Layer index arrays
  (``IRCH``, ``IEVT``) default to ``0`` (1 in MF6 input files) until specified.
- ``"grid"`` (CHDG, WELG, ...; ``READARRAYGRID``): the first array in a period
  block defines the block's active boundary cells. MF6 stores each array by
  position in that boundary-cell list, so omitted arrays carry forward their
  stored values by position onto the new boundary cells. An empty block clears
  all boundary cells while leaving stored values in place for subsequent
  periods. Unwritten positions hold ``0``.

Arrays that are never specified hold ``FILL_DNODATA``.

Period blocks containing Dask arrays produce Dask arrays. Omitted grid arrays
are rechunked per period because positional mapping depends on all cells in the
grid; all other arrays preserve their chunking.
"""

import warnings
from collections.abc import Mapping
from typing import Any, Literal, Optional

import attrs
import numpy as np

from flopy4.mf6._types import TimeArraySeriesRef, _is_dask
from flopy4.mf6.constants import FILL_DNODATA
from flopy4.mf6.period_arrays import is_grid_package, stack_periods

Mode = Literal["layer", "grid"]


def period_mode(cls: type) -> Mode:
    """Return the MF6 period-array mode (``"layer"`` or ``"grid"``) for ``cls``."""
    if not is_grid_package(cls):
        return "layer"
    if "maxbound" not in attrs.fields_dict(cls):
        raise NotImplementedError(f"{cls.__name__}: full-grid period arrays (no MAXBOUND)")
    return "grid"


def _active(active: Optional[np.ndarray], size: int) -> np.ndarray:
    if active is None:
        return np.ones(size, dtype=bool)
    act = np.ravel(active)
    if act.size == 1:
        return np.broadcast_to(act, size)
    if act.size != size:
        raise ValueError(f"idomain has {act.size} cells, period arrays {size}")
    return act


def _grid_states(
    blocks: Mapping[int, Mapping[str, Any]],
    shapes: Mapping[str, tuple[int, ...]],
    nper: int,
    active: Optional[np.ndarray],
) -> dict[str, np.ndarray]:
    """Resolve grid-array states per period matching ``Mf6FileGridArray.f90``."""
    out = {t: np.full((nper, *s), FILL_DNODATA) for t, s in shapes.items()}
    if not shapes:
        return out
    size = int(np.prod(next(iter(shapes.values()))))
    act = _active(active, size)
    cells = np.zeros(0, dtype=np.int64)  # boundary cells, by position
    stored = {t: np.zeros(size) for t in shapes}
    given: set[str] = set()
    for kper in range(nper):
        if (blk := blocks.get(kper)) is not None:
            first = True
            cells = np.zeros(0, dtype=np.int64)
            for tag, v in blk.items():  # in the order written
                if v is None:
                    continue
                if isinstance(v, TimeArraySeriesRef):
                    raise NotImplementedError(f"{tag}: time-array series grid arrays")
                a = np.broadcast_to(np.asarray(v, dtype=float), shapes[tag]).ravel()
                if first:
                    cells = np.flatnonzero((a != FILL_DNODATA) & act)
                    first = False
                stored[tag][: cells.size] = a[cells]
                given.add(tag)
        for tag in given:
            out[tag][kper].reshape(-1)[cells] = stored[tag][: cells.size]
    return out


def _lazy_grid_states(
    blocks: Mapping[int, Mapping[str, Any]],
    shapes: Mapping[str, tuple[int, ...]],
    nper: int,
    active: Optional[np.ndarray],
) -> dict[str, Any]:
    """Resolve grid-array states lazily for period blocks containing Dask arrays."""
    import dask.array as da

    shape = next(iter(shapes.values()))
    act = da.from_array(_active(active, int(np.prod(shape))).reshape(shape))

    def store(cells, values, stored):
        """Update position-indexed values with ``values`` at active ``cells``."""
        out = np.array(np.broadcast_to(stored, cells.shape))
        out.flat[: cells.sum()] = values[cells]
        return out

    def place(cells, stored):
        """Scatter position-indexed ``stored`` values back onto ``cells``."""
        out = np.full(cells.shape, FILL_DNODATA)
        out[cells] = stored.flat[: cells.sum()]
        return out

    def whole(func, cells, *arrays):
        arrays = [a.rechunk(-1) if _is_dask(a) else a for a in arrays]
        return cells.rechunk(-1).map_blocks(func, *arrays, dtype=float)

    rows: dict[str, list[Any]] = {t: [FILL_DNODATA] * nper for t in shapes}
    stored: dict[str, Any] = {}
    held: dict[str, Any] = {}  # each array's values at the current boundary cells
    for kper in range(nper):
        if (blk := blocks.get(kper)) is not None:
            cells = None
            held = {}
            for tag, v in blk.items():  # in the order written
                if v is None:
                    continue
                if isinstance(v, TimeArraySeriesRef):
                    raise NotImplementedError(f"{tag}: time-array series grid arrays")
                a = da.broadcast_to(da.asarray(v, dtype=float), shape)
                if cells is None:
                    cells = (a != FILL_DNODATA) & act
                stored[tag] = whole(store, cells, a, stored.get(tag, 0.0))
                held[tag] = da.where(cells, a, FILL_DNODATA)
            if cells is not None:
                held |= {t: whole(place, cells, s) for t, s in stored.items() if t not in held}
        for tag, a in held.items():
            rows[tag][kper] = a
    return {t: stack_periods(r, shapes[t], float) for t, r in rows.items()}


def _layer_states(
    blocks: Mapping[int, Mapping[str, Any]],
    shapes: Mapping[str, tuple[int, ...]],
    nper: int,
    index: Optional[str],
) -> dict[str, np.ndarray]:
    """Resolve layer-array states per period by carrying each array forward."""
    rows: dict[str, list[Any]] = {t: [0 if t == index else FILL_DNODATA] * nper for t in shapes}
    held: dict[str, Any] = {}
    for kper in range(nper):
        for tag, v in (blocks.get(kper) or {}).items():
            # A time-array series link clears any previously stored array values.
            held[tag] = None if isinstance(v, TimeArraySeriesRef) else v
        for tag, v in held.items():
            rows[tag][kper] = FILL_DNODATA if v is None else v
    return {
        t: stack_periods(r, shapes[t], np.int64 if t == index else float) for t, r in rows.items()
    }


def period_states(
    blocks: Mapping[int, Mapping[str, Any]],
    mode: Mode,
    nper: int,
    shapes: Mapping[str, tuple[int, ...]],
    active: Optional[np.ndarray] = None,
    index: Optional[str] = None,
) -> dict[str, np.ndarray]:
    """Return per-period ``(nper, ...)`` state arrays for every tag in ``shapes``.

    Unpopulated cells hold ``FILL_DNODATA``.

    Parameters
    ----------
    blocks : mapping
        Period blocks ``{kper: {tag: value}}`` with tags ordered as written
        (for ``mode="grid"``, the first array defines active boundary cells).
    mode : {"layer", "grid"}
        MF6 period-array update mode (see ``period_mode``).
    nper : int
        Total number of stress periods.
    shapes : mapping
        Single-period array shape for every tag, including tags never written
        in ``blocks``.
    active : ndarray, optional
        Flat boolean mask of active model cells (by user node) for grid mode.
    index : str, optional
        Tag of a layer-array package's layer index array (e.g., ``"irch"``).
    """
    if past := sorted(k for k in blocks if k >= nper):
        warnings.warn(f"periods {past} are past NPER ({nper}), dropped", stacklevel=2)
    if unknown := {t for b in blocks.values() for t in b} - set(shapes):
        raise ValueError(f"no shape for {sorted(unknown)}")
    if mode == "grid":
        if any(_is_dask(v) for b in blocks.values() for v in b.values()):
            return _lazy_grid_states(blocks, shapes, nper, active)
        return _grid_states(blocks, shapes, nper, active)
    return _layer_states(blocks, shapes, nper, index)
