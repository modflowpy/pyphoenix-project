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
"""How to chunk arrays read on request (see `LoadContext.chunks`)."""


def _check_chunks(instance: Any, attribute: attrs.Attribute, value: Any) -> None:
    if value is None:
        return
    if value != "auto" and not (isinstance(value, Mapping) and set(value) == {"layer"}):
        raise ValueError(f'chunks must be "auto" or {{"layer": <layers per chunk>}}, not {value!r}')
    if find_spec("dask") is None:
        raise ImportError("loading with chunks needs dask: install flopy4[optional]")


@attrs.frozen
class LoadContext:
    """What a file's reader needs to know about where the file sits in
    the simulation. Passed down the tree as it loads, each level deriving
    its children's context from its own with `attrs.evolve`."""

    workspace: Path | None = attrs.field(default=None, converter=attrs.converters.optional(Path))
    """The simulation directory. Like MF6, every relative path in every
    input file resolves here, not against the file that names it."""

    dims: Mapping[str, int] = attrs.field(factory=dict, converter=lambda d: dict(d or {}))
    """Grid dims in scope: the model's discretization, or given."""

    parent: type | None = None
    """The class of the component whose file named this one, which tells
    how to read some of its values (see OBS's ids)."""

    models: "tuple[Model, ...] | None" = None
    """The models the component's row in its parent's name file refers
    to, in order (an exchange's two), whose grids give its cellids'
    widths. Inherited by its children (an exchange's GNC, MVR, OBS)."""

    chunks: Chunks | None = attrs.field(default=None, validator=_check_chunks)
    """Whether to load arrays lazily, as dask arrays, and how to chunk
    them, and lists. Unset, all are read as they're loaded. "auto" gives a chunk
    per layer, split if bigger than dask's ``array.chunk-size``;
    ``{"layer": n}`` gives n layers per chunk (-1, all of them).

    Lazy are griddata and period arrays, of a layer's cells or more, with
    an OPEN/CLOSE record, all their layers if any layer has one. Their
    files are read when their values are first used, each time they are,
    so must stay as they were: one changed since raises. Of a binary file
    only the chunk is read. A text file is read whole, so one holding
    every layer is a single chunk.

    Lazy too are lists of plain columns (WEL's periods, DISV's vertices)
    in a file of their own, binary or of only numbers, each a
    `lazy_list.LazyTable`.
    One with words (boundnames, time series' names) or a comment after a
    row's values is read as it's loaded. A list's rows are read up to
    10,000 at a time, whatever the chunks. Editing one reads all of it
    into memory."""

    def resolve(self, path: str | PathLike) -> Path:
        """A path as written in an input file, resolved against the
        workspace. Absolute paths are returned as is."""
        path = Path(path)
        if path.is_absolute():
            return path
        if self.workspace is None:
            raise ValueError(f"{path}: no workspace to resolve against")
        return self.workspace / path

    def ncelldim(self, item_cls: type[Item]) -> int | Mapping[str, int] | None:
        """The width of `item_cls`'s cellids."""
        cellids = {f.name: f.metadata.get("model") for f in item_cls.fields() if is_cellid(f)}
        widths = self._exchange_widths()
        if cellids and widths and all(model in widths for model in cellids.values()):
            return {name: widths[str(model)] for name, model in cellids.items()}
        return ncelldim_from_dims(dict(self.dims))

    def _exchange_widths(self) -> dict[str, int] | None:
        """The cellid width of each of the `models` (an exchange's),
        keyed as a cellid column names it (``"1"``, ``"2"``), or None if
        there are none or one has no discretization package.

        Resolved via `resolve_dims()` (walks the model's children for a
        dimension provider), not a hardcoded `.dis` attribute, so it
        works for any grid field name (`disv1d`, `dis2d`, ...), not just
        `Gwf`-style models."""
        if self.models is None:
            return None
        widths = {}
        for key, model in zip(("1", "2"), self.models):
            width = model.resolve_dims("ncelldim").get("ncelldim")
            if width is None:
                return None
            widths[key] = width
        return widths
