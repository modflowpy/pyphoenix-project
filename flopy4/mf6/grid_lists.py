"""Convert grid-array stress packages (CHDG, WELG, DRNG, GHBG, RIVG) to list-based packages."""

import importlib
from collections.abc import Callable
from functools import lru_cache
from typing import Any

import attrs
import numpy as np

from flopy4.mf6._types import _is_dask
from flopy4.mf6.component import Component
from flopy4.mf6.constants import FILL_DNODATA
from flopy4.mf6.lazy_list import LazyTable
from flopy4.mf6.package import Package
from flopy4.mf6.period_arrays import is_grid_package
from flopy4.mf6.period_state import period_states


def list_class(cls: type[Package]) -> type[Package]:
    """Return the list-based package class corresponding to a grid-array package class.

    For example, ``Rivg`` maps to ``Riv``.

    Parameters
    ----------
    cls : type[Package]
        A grid-array stress package class (``READARRAYGRID``).

    Returns
    -------
    type[Package]
        The matching list-based stress package class.

    Raises
    ------
    TypeError
        If ``cls`` is not a grid-array stress package or has no matching list-based class.
    """
    if not is_grid_package(cls) or not cls.__name__.endswith("g"):
        raise TypeError(f"{cls.__name__} is not a grid-array stress package")
    module = importlib.import_module(cls.__module__.rsplit(".", 1)[0])
    out = getattr(module, cls.__name__[:-1], None)
    if out is None:
        raise TypeError(f"No list-based package class found for {cls.__name__}")
    return out


def grid_to_list(pkg: Package, **kwargs: Any) -> Package:
    """Convert a grid-array stress package to its list-based equivalent.

    For each stress period that has a period block in ``pkg``, build a
    `LazyTable` containing one row per active boundary cell with the effective
    MODFLOW 6 values for that period (see `flopy4.mf6.period_state`).

    Shared package options are copied over, excluding subpackage options (such
    as observations) and grid-array-only options (``readarraygrid``,
    ``export_array_netcdf``).

    For Dask-backed arrays, conversion evaluates only the array that defines
    each period's boundary cells (the first array given in that period's block)
    to count rows and cache those cell indices and values; remaining arrays are
    computed chunk by chunk when rows are read. For NumPy arrays, each period's
    rows are extracted immediately and only the boundary entries are retained.

    Parameters
    ----------
    pkg : Package
        Grid-array stress package instance (for example, `Chdg`, `Welg`, or `Rivg`).
    **kwargs : Any
        Additional keyword arguments forwarded to the list-based package
        constructor (for example, ``parent`` or ``filename``).

    Returns
    -------
    Package
        The converted list-based stress package instance.
    """
    cls = list_class(type(pkg))
    shape = _cell_shape(pkg)

    # Effective values only change at stress periods that define a block, so
    # renumber the defined blocks consecutively from 0 when computing states.
    blocks, shapes, _ = pkg.period_blocks()
    kpers = sorted(blocks)
    states = period_states(
        {i: blocks[k] for i, k in enumerate(kpers)}, "grid", len(kpers), shapes,
        pkg._active_cells(),
    )  # fmt: skip
    names = getattr(pkg, "auxiliary", None)
    aux = [] if names is None else [str(n).lower() for n in np.atleast_1d(names)]
    item_cls = cls.StressPeriodData  # type: ignore[attr-defined]
    item_fields = attrs.fields_dict(item_cls)
    stress = [t for t in states if t in item_fields]
    tags = stress + [f"aux:{n}" for n in aux]

    def table(i: int) -> LazyTable:
        block = blocks[kpers[i]]
        # In MODFLOW 6, the first array given in a grid-array period block
        # determines which cells have boundary entries.
        given = [t for t, v in block.items() if v is not None and t in tags]
        key_index = tags.index(given[0]) if given else 0
        # For any other Dask array explicitly provided in this block, read the
        # raw block array directly rather than the masked state array so the
        # key array is not evaluated a second time.
        arrays = [
            block[t] if j != key_index and _is_dask(block.get(t)) else states[t][i]
            for j, t in enumerate(tags)
        ]
        return _Rows(item_cls, arrays, stress, len(aux), shape, key_index).table()

    options = {
        f.name: getattr(pkg, f.name)
        for f in attrs.fields(cls)  # type: ignore[arg-type]
        if f.metadata.get("block") == "options"
        and f.name in attrs.fields_dict(type(pkg))  # type: ignore[arg-type]
        and not isinstance(getattr(pkg, f.name), Component)
    }
    spd = {k: table(i) for i, k in enumerate(kpers)}
    return cls(**options, stress_period_data=spd, **kwargs)  # type: ignore[call-arg]


def _cell_shape(pkg: Package) -> tuple[int, ...]:
    """Return the grid shape indexed by a cellid.

    Returns ``(nlay, nrow, ncol)`` for DIS, ``(nlay, ncpl)`` for DISV, or
    ``(nodes,)`` for DISU.
    """
    dims = pkg.resolve_dims("nlay", "nrow", "ncol", "ncpl", "nodes")
    for names in (("nlay", "nrow", "ncol"), ("nlay", "ncpl"), ("nodes",)):
        if all(n in dims for n in names):
            return tuple(dims[n] for n in names)
    raise ValueError(f"{type(pkg).__name__} requires a parent model with a discretization package")


class _Rows:
    """Lazy row reader for one stress period of a converted grid-array package.

    Reads flat ``(nodes,)`` arrays (where ``FILL_DNODATA`` marks cells without
    a boundary) one chunk at a time. Boundary cells are identified from
    ``arrays[key_index]``. For Dask inputs, that key array is scanned at
    initialization to count rows per chunk and cache its boundary indices and
    values until each chunk is first read.
    """

    def __init__(
        self,
        item_cls: type,
        arrays: list[Any],
        stress: list[str],
        naux: int,
        shape: tuple[int, ...],
        key_index: int = 0,
    ) -> None:
        self.item_cls, self.arrays, self.stress, self.naux = item_cls, arrays, stress, naux
        self.shape, self.key_index = shape, key_index
        self.chunk: Callable[[int], tuple[np.ndarray, list[np.ndarray]]] = lru_cache(maxsize=2)(
            self._read_chunk
        )
        self.cached_key: list[tuple[np.ndarray, np.ndarray] | None] = []
        if any(_is_dask(a) for a in arrays):
            import dask
            import dask.array as da

            key_array = da.asarray(arrays[key_index])
            bounds = np.cumsum((0, *key_array.chunks[0]))
            self.chunk_bounds = list(zip(bounds[:-1], bounds[1:]))
            parts = key_array.to_delayed().ravel()
            cached = dask.compute(
                *(
                    dask.delayed(_extract_boundary_cells)(part, start)
                    for part, (start, _) in zip(parts, self.chunk_bounds)
                )
            )
            counts = [nodes.size for nodes, _ in cached]
            self.cached_key = list(cached)
        else:
            self.chunk_bounds = [(0, arrays[0].shape[0])]
            rows = self._read_chunk(0)
            self.chunk = lambda i: rows
            self.arrays = []
            counts = [rows[0].size]
        self.row_offsets = np.cumsum((0, *counts))

    def _read_chunk(self, i: int) -> tuple[np.ndarray, list[np.ndarray]]:
        """Read boundary node indices and column values for chunk ``i``."""
        start, stop = self.chunk_bounds[i]
        cached = self.cached_key[i] if self.cached_key else None
        if cached is not None:
            self.cached_key[i] = None
        arrays = [a for j, a in enumerate(self.arrays) if j != self.key_index or cached is None]
        parts = [a[start:stop] for a in arrays]
        if any(_is_dask(p) for p in parts):
            import dask

            parts = list(dask.compute(*parts))
        values = [np.asarray(p) for p in parts]
        if cached is not None:
            nodes, key_values = cached
            values = [v[nodes - start] for v in values]
            values.insert(self.key_index, key_values)
            return nodes, values
        nodes = np.flatnonzero(values[self.key_index] != FILL_DNODATA)
        return nodes + start, [v[nodes] for v in values]

    def read(self, start: int, stop: int) -> dict[str, np.ndarray]:
        """Return column arrays for boundary rows in ``[start, stop)``."""
        first = int(np.searchsorted(self.row_offsets, start, side="right")) - 1
        nodes, values = [], []
        i = first
        while i < len(self.chunk_bounds) and self.row_offsets[i] < stop:
            chunk_nodes, chunk_values = self.chunk(i)
            lo = max(start - self.row_offsets[i], 0)
            hi = min(stop - self.row_offsets[i], chunk_nodes.size)
            nodes.append(chunk_nodes[lo:hi])
            values.append([col[lo:hi] for col in chunk_values])
            i += 1
        node = np.concatenate(nodes) if nodes else np.empty(0, dtype=int)
        cols = [np.concatenate(c) for c in zip(*values)] if values else []
        if not cols:
            cols = [np.empty(0) for _ in range(len(self.stress) + self.naux)]
        out = {"cellid": np.stack(np.unravel_index(node, self.shape), axis=1)}
        out |= dict(zip(self.stress, cols))
        if self.naux:
            out["aux"] = np.stack(cols[len(self.stress) :], axis=1)
        return out

    def table(self) -> LazyTable:
        """Build a `LazyTable` backed by this reader."""
        widths: dict[str, int | None] = {"cellid": len(self.shape)}
        widths |= dict.fromkeys(self.stress, None)
        if self.naux:
            widths["aux"] = self.naux
        return LazyTable(self.item_cls, int(self.row_offsets[-1]), self.read, _column_widths=widths)


def _extract_boundary_cells(values: np.ndarray, start: int) -> tuple[np.ndarray, np.ndarray]:
    """Return boundary node indices and values for a chunk starting at ``start``."""
    nodes = np.flatnonzero(values != FILL_DNODATA)
    return nodes + start, values[nodes]
