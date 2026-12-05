"""
Generic conversion between `attrs`-decorated classes and `xarray`
`Dataset`/`DataTree` objects.

Reads only two things per field: its own instance value (via `getattr`)
and, for array values, the field's own `shape` metadata (a tuple of
dimension-name strings -- the same convention `flopy4.mf6.spec.array()`
already tags leaf DFN packages with).

Child detection (which fields hold nested attrs instances, as opposed to
plain scalar/array leaf values) is done by inspecting instance *values*
with `attrs.has()` when building a tree (mirrors the `attrs.fields()` +
`isinstance` pattern `flopy4.dimensions` already established), and by
inspecting field *type annotations* when reconstructing one from a tree
(a bare `DataTree` node carries no back-pointer to the field it came
from, so reconstruction has no values to inspect yet).

Known limitation: a field literally named `dims`, `parent`, or `_parent`
is always excluded (see `_RESERVED_FIELD_NAMES` for why each one is
there). No real DFN field uses any of these names today; if one ever
did, it would need a different name or a second, explicit exclusion
mechanism here.

Known limitation: a "dict"-kind child field can't be reconstructed
from a plain `DataTree` alone -- the dict's real keys are caller-given
names with no recoverable relationship to the field name, unlike
"list"-kind's positional `f"{field_name}{index}"` convention. Likewise, a
"list"-kind field whose element type is itself a `Union` of attrs
classes (e.g. `list[Union[Chd, Chdg]]`) isn't resolved to a concrete
arm.
"""

import types
from typing import Any, Union, get_args, get_origin

import attrs
import numpy as np
import xarray as xr

from flopy4.spec import is_array, is_reference, reference_names
from flopy4.utils import unwrap_optional


def _is_attrs_instance(value: Any) -> bool:
    return attrs.has(type(value))


# Field names to always skip, regardless of what they hold. `dims`
# (Component.dims) is a plain dict of already-resolved dimension sizes,
# not xarray-representable leaf/child data. `parent` and `_parent`
# (Output.parent, Component._parent -- see their own docstrings) are
# back-reference fields whose runtime values would otherwise look
# structurally like real leaf/child data and cause infinite recursion
# (parent -> child -> same parent) if walked, so they're excluded by
# name rather than by (unreliable) type-checking.
_RESERVED_FIELD_NAMES = frozenset({"dims", "parent", "_parent"})


def _leaf_fields_and_children(
    obj,
) -> "tuple[dict[str, tuple], dict[str, Any], dict[str, dict | list]]":
    """Split `obj`'s attrs fields by instance value into:
    - leaf fields: ``{name: (attrs.Attribute, value)}``
    - single-child fields: ``{name: child_obj}``
    - collection-child fields: ``{name: {key: child_obj}}`` or ``{name: [child_obj, ...]}``
    """
    leaves: "dict[str, tuple]" = {}
    single_children: "dict[str, Any]" = {}
    collection_children: "dict[str, dict | list]" = {}
    for field in attrs.fields(type(obj)):
        if field.name in _RESERVED_FIELD_NAMES:
            continue
        value = getattr(obj, field.name, None)
        if value is None:
            continue
        if is_reference(field):
            # components referred to, not owned: stored by name
            leaves[field.name] = (field, reference_names(value))
        elif _period_dim(field):
            # period arrays, even all from time-array series (attrs instances)
            leaves[field.name] = (field, value)
        elif field.name == "_filename":
            leaves["filename"] = (field, value)
        elif _is_attrs_instance(value):
            single_children[field.name] = value
        elif (
            isinstance(value, dict) and value and all(_is_attrs_instance(v) for v in value.values())
        ):
            collection_children[field.name] = value
        elif (
            isinstance(value, (list, tuple)) and value and all(_is_attrs_instance(v) for v in value)
        ):
            collection_children[field.name] = list(value)
        else:
            leaves[field.name] = (field, value)
    return leaves, single_children, collection_children


def _array_dims(field: attrs.Attribute, name: str, ndim: int) -> tuple:
    shape_meta = field.metadata.get("shape")
    if shape_meta and len(shape_meta) == ndim:
        return tuple(shape_meta)
    return tuple(f"{name}_dim{i}" for i in range(ndim))


def _named_dim(field: attrs.Attribute) -> str | None:
    """For dynamically named arrays (RCHA's aux), the dim to stack them along, labeled
    by name ("aux_name")."""
    named = field.metadata.get("fk") and field.metadata.get("fill_forward")
    return f"{field.name}_name" if named else None


def _period_dim(field: attrs.Attribute) -> str | None:
    """For period arrays (WELG's q, RCHA's aux), ``{kper: array}``, the dim to
    stack the given periods along, labeled by kper ("q_kper")."""
    periods = field.metadata.get("fill_forward") and is_array(field)
    return f"{field.name}_kper" if periods else None


def _period_shape(arrays: list) -> tuple[int, ...]:
    """The shape of a period array field's periods: a period given in full's,
    else a period given as one value's (0-d), else none, ()."""
    from flopy4.mf6._types import TimeArraySeriesRef

    shapes = [
        np.shape(a) for a in arrays if a is not None and not isinstance(a, TimeArraySeriesRef)
    ]
    return next((s for s in shapes if s), ())


def _period_dataarray(field: attrs.Attribute, name: str, value: dict) -> xr.DataArray:
    """Stack a period array field's given periods. A period from a time-array
    series is NaN, naming the series in the "<name>_tas" coordinate along the
    period dim (None for arrays), so the stack has every period the field
    gives. Aux names missing from a period are FILL_DNODATA there, as is a
    cleared grid period (None), which loads back as cleared. A layer
    package's period ending a series link (None) is FILL_DNODATA too, and
    True in the "<name>_ended" coordinate. A period given as one value (a
    0-d array, a CONSTANT) fills its period, shaped like the periods given
    in full."""
    from flopy4.mf6._types import TimeArraySeriesRef
    from flopy4.mf6.constants import FILL_DNODATA

    period, tas, end = f"{name}_kper", f"{name}_tas", f"{name}_ended"
    if key := _named_dim(field):
        names = list(dict.fromkeys(n for arrays in value.values() for n in arrays))
        cells = [a for arrays in value.values() for a in arrays.values()]
        shape = _period_shape(cells)
        stacked = np.full((len(value), len(names), *shape), FILL_DNODATA)
        refs = np.full((len(value), len(names)), None, dtype=object)
        ended = np.array(
            [[n in arrays and arrays[n] is None for n in names] for arrays in value.values()]
        )
        for i, arrays in enumerate(value.values()):
            for j, n in enumerate(names):
                if isinstance(a := arrays.get(n), TimeArraySeriesRef):
                    stacked[i, j], refs[i, j] = np.nan, a.name
                elif a is not None:
                    stacked[i, j] = np.asarray(a)
        coords: dict = {period: list(value), key: names}
        if (refs != None).any():  # noqa: E711
            coords[tas] = ((period, key), refs)
            if ended.any():
                coords[end] = ((period, key), ended)
        dims = (period, key, *_array_dims(field, name, len(shape)))
        return xr.DataArray(stacked, dims=dims, coords=coords)
    shape = _period_shape(list(value.values()))
    stacked = np.stack(
        [
            np.full(shape, np.nan)
            if isinstance(a, TimeArraySeriesRef)
            else np.full(shape, FILL_DNODATA)
            if a is None
            else np.broadcast_to(np.asarray(a), shape)
            for a in value.values()
        ]
    )
    refs = np.array(
        [a.name if isinstance(a, TimeArraySeriesRef) else None for a in value.values()], object
    )
    coords = {period: list(value)}
    if (refs != None).any():  # noqa: E711
        coords[tas] = (period, refs)
        # a layer package's ended link (a grid package's None, with no
        # series, loads back from FILL_DNODATA)
        if any(a is None for a in value.values()):
            coords[end] = (period, np.array([a is None for a in value.values()]))
    dims = (period, *_array_dims(field, name, len(shape)))
    return xr.DataArray(stacked, dims=dims, coords=coords)


def _period_value(field: attrs.Attribute, da: xr.DataArray) -> dict:
    """Inverse of `_period_dataarray`."""
    from flopy4.mf6._types import TimeArraySeriesRef
    from flopy4.mf6.constants import FILL_DNODATA

    period = f"{field.name}_kper"
    tas = da.coords.get(f"{field.name}_tas")
    end = da.coords.get(f"{field.name}_ended")
    periods = [int(k) for k in da[period].values]

    def ended(**at) -> bool:
        return end is not None and bool(end.sel(at).item())

    def ref(**at) -> TimeArraySeriesRef | None:
        # None (NaN in xarray), or '' from NetCDF, for an array
        name = tas.sel(at).item() if tas is not None else None
        return TimeArraySeriesRef(name) if isinstance(name, str) and name else None

    if key := _named_dim(field):
        value: dict = {}
        for k in periods:
            arrays: dict = {}
            for n in da[key].values:
                if ended(**{period: k, key: n}):
                    arrays[str(n)] = None
                elif r := ref(**{period: k, key: n}):
                    arrays[str(n)] = r
                elif not ((a := da.sel({period: k, key: n}).values) == FILL_DNODATA).all():
                    arrays[str(n)] = a
            value[k] = arrays
        return value
    return {
        k: None if ended(**{period: k}) else ref(**{period: k}) or da.sel({period: k}).values
        for k in periods
    }


def attrs_to_dataset(obj) -> xr.Dataset:
    """Flatten `obj`'s own scalar/array fields into a flat `xr.Dataset`.

    Attrs-typed child fields are skipped here -- see `attrs_to_datatree()`
    for those. A `numpy.ndarray`-valued field becomes a data variable,
    with dims named from its `shape` metadata when present (falling back
    to generic per-axis names otherwise); everything else becomes a
    dataset-level attr.
    """
    leaves, _, _ = _leaf_fields_and_children(obj)
    data_vars = {}
    ds_attrs = {}
    for name, (field, value) in leaves.items():
        if isinstance(value, xr.DataArray):
            data_vars[name] = value
        elif _period_dim(field) and isinstance(value, dict):
            # period arrays, stacked along the periods given
            if value:
                data_vars[name] = _period_dataarray(field, name, value)
        elif isinstance(value, np.ndarray):
            data_vars[name] = xr.DataArray(value, dims=_array_dims(field, name, value.ndim))
        elif is_array(field) and field.metadata.get("shape") and isinstance(value, (list, tuple)):
            # A shape-tagged field whose value hasn't (yet) been coerced to
            # a real ndarray -- e.g. assigned directly post-construction,
            # bypassing whatever coercion __attrs_post_init__ normally does.
            # The field's own metadata says it's array-shaped regardless of
            # the value's current runtime type, so honor that rather than
            # silently dropping it to a dataset-level attr.
            arr = np.asarray(value)
            data_vars[name] = xr.DataArray(arr, dims=_array_dims(field, name, arr.ndim))
        else:
            ds_attrs[name] = value
    return xr.Dataset(data_vars, attrs=ds_attrs)


def _init_field_names(cls: type) -> set:
    # init=False fields (e.g. Dis's derived nodes/ncpl/nvert) have no
    # __init__ parameter -- they're recomputed by __attrs_post_init__, not
    # round-tripped through the constructor.
    return {f.name for f in attrs.fields(cls) if f.init is not False}


def _leaf_kwargs_from_dataset(cls: type, dataset: xr.Dataset) -> dict:
    field_names = _init_field_names(cls)
    periods = {f.name: (f, dim) for f in attrs.fields(cls) if (dim := _period_dim(f))}
    kwargs: dict = {}
    for name, da in dataset.data_vars.items():
        if name in periods and periods[name][1] in da.dims:
            kwargs[name] = _period_value(periods[name][0], da)
        elif name in field_names:
            kwargs[name] = da.values
    for name, value in dataset.attrs.items():
        if name in field_names:
            kwargs[name] = value
    return kwargs


def dataset_to_attrs(cls: type, dataset: xr.Dataset):
    """Construct a `cls` instance from an `xr.Dataset` shaped like
    `attrs_to_dataset()`'s output: data variables and dataset-level attrs
    are matched to `cls`'s fields by name and passed as constructor
    kwargs. Unmatched dataset keys are ignored; fields with no matching
    key fall back to `cls`'s own default.
    """
    return cls(**_leaf_kwargs_from_dataset(cls, dataset))


def attrs_to_datatree(obj, _ancestors: frozenset = frozenset()) -> xr.DataTree:
    """Recursively convert `obj` into an `xr.DataTree`.

    `obj`'s own leaf fields become the root dataset (`attrs_to_dataset()`).
    Each attrs-typed child field becomes a named child node (recursively
    converted the same way); a dict- or list-of-children field expands to
    one child node per entry, named by its dict key or
    ``f"{field_name}{index}"`` respectively.

    A back-reference field pointing back up the tree (e.g. `Component`'s
    own `_parent` attribute) is detected by object identity against
    the current recursion's ancestor chain and skipped rather than
    followed -- otherwise a parent/child pair recurses infinitely. A
    non-ancestor object appearing more than once in the graph is not
    affected; only actual cycles are.
    """
    _, single_children, collection_children = _leaf_fields_and_children(obj)
    ancestors = _ancestors | {id(obj)}
    children: "dict[str, xr.DataTree]" = {}
    for name, child in single_children.items():
        if id(child) in ancestors:
            continue
        children[name] = attrs_to_datatree(child, ancestors)
    for field_name, collection in collection_children.items():
        items = collection.items() if isinstance(collection, dict) else enumerate(collection)
        for key, child in items:
            if id(child) in ancestors:
                continue
            node_name = str(key) if isinstance(collection, dict) else f"{field_name}{key}"
            children[node_name] = attrs_to_datatree(child, ancestors)
    return xr.DataTree(dataset=attrs_to_dataset(obj), children=children)


def _child_field_spec(field: attrs.Attribute) -> "tuple[str, type] | None":
    """If `field`'s declared type holds attrs-typed child/children, return
    ``(kind, element_type)`` where `kind` is ``"one"``, ``"list"``, or
    ``"dict"``. Returns `None` for plain scalar/array fields, a reference
    field (`flopy4.spec.is_reference`), an
    unresolvable (string/forward-ref) annotation, or a collection whose
    element type isn't a plain attrs class (e.g. a `Union` of arms --
    see module docstring).
    """
    tp = field.type
    if tp is None or isinstance(tp, str) or is_reference(field):
        return None
    tp = unwrap_optional(tp)
    origin = get_origin(tp)
    if origin is None:
        return ("one", tp) if attrs.has(tp) else None
    args = get_args(tp)
    if origin in (list, tuple) and len(args) >= 1 and attrs.has(args[0]):
        return ("list", args[0])
    if origin is dict and len(args) == 2 and attrs.has(args[1]):
        return ("dict", args[1])
    return None


def child_field_candidates(field: attrs.Attribute) -> "tuple[str, tuple[type, ...]] | None":
    """Like `_child_field_spec`, but resolves *every* concrete
    attrs-decorated candidate class for the field, including each arm of
    a `Union` of attrs classes in the collection-element (or bare "only")
    position -- e.g. `list[Union[Chd, Chdg]]`, needed to disambiguate an
    MF6 base/grid-array package pair sharing one namefile ftype (see
    `Component.ftype`). Returns `None` under the same conditions as
    `_child_field_spec`: a reference field, an
    unresolvable annotation, or a type/collection-element that resolves to no
    attrs-decorated candidate at all.

    Kind is `"only"` or `"list"`, matching the child-collection
    vocabulary used throughout `flopy4/mf6/converter/`. Components keep
    collections of children in lists, so a dict isn't a child field.
    """
    tp = field.type
    if tp is None or isinstance(tp, str) or is_reference(field):
        return None
    tp = unwrap_optional(tp)
    origin = get_origin(tp)
    if origin in (Union, types.UnionType):
        # Optional[Union[A, B]] -- unwrap_optional only collapses a
        # single non-None arm, so a genuine multi-arm Union survives here.
        candidates = tuple(a for a in get_args(tp) if a is not type(None) and attrs.has(a))
        return ("only", candidates) if candidates else None
    if origin is None:
        return ("only", (tp,)) if attrs.has(tp) else None
    args = get_args(tp)
    if origin in (list, tuple) and len(args) >= 1:
        elem = args[0]
        if get_origin(elem) in (Union, types.UnionType):
            candidates = tuple(a for a in get_args(elem) if attrs.has(a))
            return ("list", candidates) if candidates else None
        return ("list", (elem,)) if attrs.has(elem) else None
    return None


def datatree_to_attrs(cls: type, tree: xr.DataTree):
    """Construct a `cls` instance from an `xr.DataTree` produced by
    `attrs_to_datatree()`.

    The root dataset supplies `cls`'s own scalar/array field kwargs (see
    `dataset_to_attrs()`). Each attrs-typed child field is matched to
    child node(s) by name and recursively reconstructed against the
    field's own declared element type. See the module docstring for the
    "dict"-kind and `Union`-element limitations.
    """
    kwargs = _leaf_kwargs_from_dataset(cls, tree.dataset)
    for field in attrs.fields(cls):
        if field.init is False:
            continue
        spec = _child_field_spec(field)
        if spec is None:
            continue
        kind, elem_type = spec
        if kind == "one":
            if field.name in tree.children:
                kwargs[field.name] = datatree_to_attrs(elem_type, tree.children[field.name])
        elif kind == "list":
            items = []
            i = 0
            while f"{field.name}{i}" in tree.children:
                items.append(datatree_to_attrs(elem_type, tree.children[f"{field.name}{i}"]))
                i += 1
            if items:
                kwargs[field.name] = items
        # "dict"-kind: not reconstructable from node name alone -- see
        # module docstring. Left unset; a caller with namefile binding
        # rows can fill it in separately.
    return cls(**kwargs)
