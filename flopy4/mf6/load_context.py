"""Load context passed down the component tree when reading MF6 input files."""

from collections.abc import Mapping
from importlib.util import find_spec
from os import PathLike
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal

import attrs

from flopy4.mf6.item import Item, is_cellid, ncelldim_from_dims

if TYPE_CHECKING:
    from flopy4.mf6.model import Model


Chunks = Literal["auto"] | Mapping[str, int]
"""Chunking specification for lazily loaded arrays (see ``LoadContext.chunks``)."""


def _check_chunks(instance: Any, attribute: attrs.Attribute, value: Any) -> None:
    if value is None:
        return
    if value != "auto" and not (isinstance(value, Mapping) and set(value) == {"layer"}):
        raise ValueError(f'chunks must be "auto" or {{"layer": <layers per chunk>}}, not {value!r}')
    if find_spec("dask") is None:
        raise ImportError("loading with chunks needs dask: install flopy4[optional]")


@attrs.frozen
class LoadContext:
    """Simulation context passed down the component tree during loading.

    Each level derives the context for its child components via
    ``attrs.evolve``.
    """

    workspace: Path | None = attrs.field(default=None, converter=attrs.converters.optional(Path))
    """Simulation directory used to resolve relative paths in input files.

    Matches MF6 path resolution: relative paths resolve against the simulation
    directory rather than the directory containing the referencing input file.
    """

    dims: Mapping[str, int] = attrs.field(factory=dict, converter=lambda d: dict(d or {}))
    """Grid dimensions in scope (from the model's discretization or caller)."""

    parent: type | None = None
    """Class of the parent component referencing this file (used, e.g., for OBS IDs)."""

    models: "tuple[Model, ...] | None" = None
    """Models referenced by an exchange in name-file order.

    Provides ``cellid`` widths for the exchange and its child packages (GNC,
    MVR, OBS).
    """

    chunks: Chunks | None = attrs.field(default=None, validator=_check_chunks)
    """Chunking strategy for lazy loading of external arrays and lists.

    When ``None`` (the default), all arrays and lists are read eagerly during
    load. Set to ``"auto"`` for one chunk per layer (subdivided if larger than
    Dask's ``array.chunk-size``), or ``{"layer": n}`` for ``n`` layers per
    chunk (``-1`` for all layers in one chunk).

    Griddata and period arrays with at least one layer of cells that use an
    ``OPEN/CLOSE`` external file are loaded as Dask arrays (all layers of the
    array are loaded lazily if any layer uses an external file). External files
    are read on demand and must remain unmodified after load; modifying or
    deleting a backing file raises ``ExternalFileError``. Binary external files
    are sliced on disk so only the requested chunk is read. ASCII external
    files are parsed in full, so an ASCII file containing all layers forms a
    single chunk.

    Tabular lists (such as WEL period data or DISV vertices) stored in binary
    or numeric-only ASCII external files (comment-only lines are allowed) are
    loaded as ``lazy_list.LazyTable`` instances. Lists containing boundnames,
    time-series names, or trailing inline comments are loaded eagerly. Lazy
    lists read up to 10,000 rows at a time regardless of ``chunks``, and
    materialize in memory if edited.
    """

    def resolve(self, path: str | PathLike) -> Path:
        """Resolve an input-file path against ``workspace``.

        Absolute paths are returned unchanged.
        """
        path = Path(path)
        if path.is_absolute():
            return path
        if self.workspace is None:
            raise ValueError(f"{path}: no workspace to resolve against")
        return self.workspace / path

    def ncelldim(self, item_cls: type[Item]) -> int | Mapping[str, int] | None:
        """Return the cell-ID width (or per-column widths for exchanges) for ``item_cls``."""
        cellids = {f.name: f.metadata.get("model") for f in item_cls.fields() if is_cellid(f)}
        widths = self._exchange_widths()
        if cellids and widths and all(model in widths for model in cellids.values()):
            return {name: widths[str(model)] for name, model in cellids.items()}
        return ncelldim_from_dims(dict(self.dims))

    def _exchange_widths(self) -> dict[str, int] | None:
        """Return the ``ncelldim`` of each exchange model, keyed by ``"1"`` and ``"2"``.

        Returns ``None`` if no models are attached or if either model has no
        discretization package. Uses ``resolve_dims()`` rather than a hardcoded
        ``.dis`` attribute so it supports any discretization field name
        (``dis``, ``disv``, ``disv1d``, ``dis2d``, etc.).
        """
        if self.models is None:
            return None
        widths = {}
        for key, model in zip(("1", "2"), self.models):
            width = model.resolve_dims("ncelldim").get("ncelldim")
            if width is None:
                return None
            widths[key] = width
        return widths
