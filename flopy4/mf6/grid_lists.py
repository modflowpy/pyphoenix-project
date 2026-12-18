"""Grid packages (CHDG, WELG, DRNG, GHBG, RIVG) as their list packages
(CHD, WEL, DRN, GHB, RIV)."""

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
    """The list package class reading the same stresses as grid package
    class `cls`: ``Rivg`` gives ``Riv``."""
    if not is_grid_package(cls) or not cls.__name__.endswith("g"):
        raise TypeError(f"{cls.__name__} isn't a grid package")
    module = importlib.import_module(cls.__module__.rsplit(".", 1)[0])
    out = getattr(module, cls.__name__[:-1], None)
    if out is None:
        raise TypeError(f"{cls.__name__} has no list package")
    return out


def grid_to_list(pkg: Package, **kwargs: Any) -> Package:
    """The list package giving the stresses grid package `pkg` gives: in
    each period `pkg` has a block, a row for each boundary cell, with the
    values MF6 holds there (see `flopy4.mf6.period_state`).

    The package's options carry over, observations and the grid's own
    (``readarraygrid``, ``export_array_netcdf``) excepted. `kwargs` go to
    the list package, for its ``parent`` or ``filename``.

    Rows are `LazyTable` s. From dask arrays, they're read a chunk of cells
    at a time when used, and finding how many rows each period has reads
    the array that sets its boundary cells (the first its block gives)
    once, here. From numpy arrays, each period's rows are found
    here, and only they're held."""
    cls = list_class(type(pkg))
    shape = _cell_shape(pkg)

    # values change only at blocks, so the blocks alone, numbered from 0,
    # give the values in the periods that have one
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
        arrays = [states[t][i] for t in tags]
        # the first array the block gives sets its boundary cells
        given = [t for t, v in blocks[kpers[i]].items() if v is not None and t in tags]
        cells = tags.index(given[0]) if given else 0
        return _Rows(item_cls, arrays, stress, len(aux), shape, cells).table()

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
    """The shape a cellid indexes: ``(nlay, nrow, ncol)``, ``(nlay, ncpl)``
    or ``(nodes,)``."""
    dims = pkg.resolve_dims("nlay", "nrow", "ncol", "ncpl", "nodes")
    for names in (("nlay", "nrow", "ncol"), ("nlay", "ncpl"), ("nodes",)):
        if all(n in dims for n in names):
            return tuple(dims[n] for n in names)
    raise ValueError(f"{type(pkg).__name__} needs a model with a discretization")


class _Rows:
    """One period's boundary cells, from flat ``(nodes,)`` arrays holding
    `FILL_DNODATA` where there's none, read a chunk of cells at a time.
    The boundary cells are those array `cells` has values at; the others
    have none elsewhere."""

    def __init__(
        self,
        item_cls: type,
        arrays: list[Any],
        stress: list[str],
        naux: int,
        shape: tuple[int, ...],
        cells: int = 0,
    ) -> None:
        self.item_cls, self.arrays, self.stress, self.naux = item_cls, arrays, stress, naux
        self.shape, self.key = shape, cells
        self.chunk: Callable[[int], tuple[np.ndarray, list[np.ndarray]]] = lru_cache(maxsize=2)(
            self._chunk
        )
        if any(_is_dask(a) for a in arrays):
            import dask.array as da

            mask = da.asarray(arrays[cells]) != FILL_DNODATA
            bounds = np.cumsum((0, *mask.chunks[0]))
            self.cells = list(zip(bounds[:-1], bounds[1:]))
            counts = mask.map_blocks(
                lambda b: np.array([b.sum()]), chunks=((1,) * len(self.cells),), dtype=int
            ).compute()
        else:
            self.cells = [(0, arrays[0].shape[0])]
            rows = self._chunk(0)
            self.chunk = lambda i: rows
            self.arrays = []
            counts = [rows[0].size]
        self.starts = np.cumsum((0, *counts))

    def _chunk(self, i: int) -> tuple[np.ndarray, list[np.ndarray]]:
        """Chunk `i`'s boundary nodes, and each array's values there."""
        a, b = self.cells[i]
        parts = [x[a:b] for x in self.arrays]
        if any(_is_dask(x) for x in parts):
            import dask

            parts = list(dask.compute(*parts))
        values = [np.asarray(x) for x in parts]
        nodes = np.flatnonzero(values[self.key] != FILL_DNODATA)
        return nodes + a, [v[nodes] for v in values]

    def read(self, start: int, stop: int) -> dict[str, np.ndarray]:
        first = int(np.searchsorted(self.starts, start, side="right")) - 1
        nodes, values = [], []
        i = first
        while i < len(self.cells) and self.starts[i] < stop:
            n, v = self.chunk(i)
            lo, hi = max(start - self.starts[i], 0), min(stop - self.starts[i], n.size)
            nodes.append(n[lo:hi])
            values.append([x[lo:hi] for x in v])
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
        widths: dict[str, int | None] = {"cellid": len(self.shape)}
        widths |= dict.fromkeys(self.stress, None)
        if self.naux:
            widths["aux"] = self.naux
        return LazyTable(self.item_cls, int(self.starts[-1]), self.read, widths=widths)
