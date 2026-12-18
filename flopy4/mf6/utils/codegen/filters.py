"""
Python-side filters for MF6 code generation.

Converts modflow_devtools.dfns (pydantic, schema 2.0.0.dev3) Component/Block/
Field objects to the context dicts consumed by Jinja templates. Keeping
computation here (rather than in Jinja macros) makes edge-case handling
easier to test and debug.

Sources from the pydantic-native dev3 schema (Scalar | Array | Record | Union
| List, discriminated by `.type`) rather than the legacy flat TypedDict schema
(modflow_devtools.dfn). See namefile-load-plan.md, Phase 0.6a+0.6b, for the
migration history and the reasoning behind specific choices below.
"""

import ast
import builtins
import keyword
import re
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import TypeAlias

from modflow_devtools.dfns.schema import (
    Array,
    CellID,
    CellModel,
    Component,
    Double,
    File,
    ForeignKey,
    Integer,
    Record,
    String,
    split_bound,
)
from modflow_devtools.dfns.schema import (
    Keyword as KeywordField,
)
from modflow_devtools.dfns.schema import (
    List as ListField,
)
from modflow_devtools.dfns.schema import (
    Union as UnionField,
)

FieldV3: TypeAlias = (
    KeywordField | Integer | Double | String | Array | Record | UnionField | ListField | File
)

# DFN-level routing helpers

# Components whose model prefix maps to the flopy4/mf6/ root (no subdir).
_ROOT_PREFIXES = {"sim", "sln"}


def model_abbr(dfn_name: str) -> str | None:
    """Return the model prefix of a DFN name, or None for top-level components.

    Examples
    --------
    "gwf-ic"  -> "gwf"
    "sln-ims" -> None
    "sim-nam" -> None
    """
    prefix = dfn_name.split("-")[0]
    return None if prefix in _ROOT_PREFIXES else prefix


# Components not named by their suffix.
_NAMES = {"sim-nam": "simulation"}


def is_model_nam(dfn_name: str) -> bool:
    """Whether a DFN is a model's name file, which becomes the model class
    in its subpackage's ``__init__.py`` (gwf-nam -> flopy4.mf6.gwf.Gwf)."""
    prefix, _, suffix = dfn_name.partition("-")
    return suffix == "nam" and prefix not in _ROOT_PREFIXES


def pkg_abbr(dfn_name: str) -> str:
    """Return the package suffix of a DFN name.

    Examples
    --------
    "gwf-ic"  -> "ic"
    "sln-ims" -> "ims"
    "sim-nam" -> "simulation"
    "gwf-nam" -> "gwf"
    """
    if is_model_nam(dfn_name):
        return dfn_name.split("-")[0]
    return _NAMES.get(dfn_name, dfn_name.split("-")[-1])


def class_name(dfn_name: str) -> str:
    """Return the Python class name for a DFN.

    Examples
    --------
    "gwf-ic"  -> "Ic"
    "sln-ims" -> "Ims"
    "gwf-nam" -> "Gwf"
    """
    return pkg_abbr(dfn_name).capitalize()


def module_name(dfn_name: str) -> str:
    """Return the Python module (file) name for a DFN.

    Examples
    --------
    "gwf-ic"  -> "ic"
    """
    return pkg_abbr(dfn_name)


def output_path(dfn_name: str, root: Path) -> Path:
    """Compute the output file path for a DFN's generated module."""
    abbr = model_abbr(dfn_name)
    mod = module_name(dfn_name)
    if is_model_nam(dfn_name):
        return root / mod / "__init__.py"
    if abbr is None:
        return root / f"{mod}.py"
    return root / abbr / f"{mod}.py"


# Component/Block-level helpers


def headers(component: Component) -> dict[str, str]:
    """The component's repeating blocks' headers, by block name, each as
    the ``Header`` codegen writes for it: its field's type, and for an
    integer whether the DFN marks it an index (a period's IPER)."""
    out = {}
    for name, block in (component.blocks or {}).items():
        if block.header is None:
            continue
        field = block.header.field
        index = field.type == "integer" and bool(getattr(field, "index", False))
        out[name] = f'Header("{field.type}"{", index=True" if index else ""})'
    return out


def fill_forward_blocks(component: Component) -> frozenset[str]:
    """Names of the component's repeating blocks whose header fills forward
    (a missing occurrence reuses the prior one's values) -- ``period``, per
    the DFN's own ``BlockHeader.fill_forward``, not assumed by name.
    """
    return frozenset(
        name
        for name, block in (component.blocks or {}).items()
        if block.header is not None and block.header.fill_forward
    )


def has_dimensions_block(component: Component) -> bool:
    """True if the component has a dimensions block with a 'maxbound' field.

    Combined with a real Item-list period field (see
    `build_component_spec`'s `_maxbound_is_computed`), drives emitting
    `maxbound` as a computed read-only property instead of a stored field.
    A G-variant package (CHDG, DRNG, …) also has 'maxbound', but its period
    data is a READARRAY grid, not a row list to count -- stays a plain field.
    """
    block = (component.blocks or {}).get("dimensions")
    return block is not None and "maxbound" in block.fields


def is_feature_index_keyed(f: FieldV3) -> bool:
    """True if a list field's rows are keyed by a feature-number index
    (e.g. SPC's ``bndno``) into a *different* package's own numbering,
    rather than a self-contained ``cellid``. Such a field's row count
    can never derive a correct ``maxbound`` -- see
    docs/dev/spc_maxbound_gap.md on the modflow6 side.
    """
    if not isinstance(f, ListField):
        return False
    columns = list_columns(f)
    return bool(columns) and columns[0].is_index


# Field classification
#
# dev3's Field union is a real discriminated union -- isinstance dispatch
# replaces the legacy schema's string-set membership checks directly. No
# equivalent of the legacy _has_complex_shape/_ALT_DIM_TOKENS/_DIM_ALIASES is
# needed: dev3 shapes are lists of dimension names, never 'ncol*nrow' or a
# ';'-joined alternative-grid expression. The grid packages' structured
# griddata shapes (e.g. dis botm's ['ncol', 'nrow', 'nlay']) are flattened
# by canonical_shape.


def is_scalar(f: FieldV3) -> bool:
    return isinstance(f, (KeywordField, Integer, Double, String))


def is_readarray(f: FieldV3) -> bool:
    return isinstance(f, Array) and f.dtype not in ("keyword", "string")


def is_fixed_length_array(f: FieldV3) -> bool:
    return isinstance(f, Array) and bool(f.shape) and not any(split_bound(s)[0] for s in f.shape)


def is_keyword_array(f: FieldV3) -> bool:
    return isinstance(f, Array) and f.dtype == "keyword" and bool(f.shape)


def is_file_record(f: FieldV3) -> bool:
    """True for record fields whose children include a File field."""
    return isinstance(f, Record) and any(isinstance(c, File) for c in f.fields.values())


def file_child(f: Record) -> File | None:
    """Return the File child of a file record, or None."""
    return next((c for c in f.fields.values() if isinstance(c, File)), None)


def is_aux_list_field(f: FieldV3) -> bool:
    """True for auxiliary variable name arrays (options block).

    A standalone string array -- inline per the DFN spec, never the
    multi-line readarray form (see is_readarray). (Legacy encoded this as a
    shaped field with a self-referential dim "naux"; dev3 drops the fake
    dimension entirely since the count *is* len() of the list itself,
    nothing to declare.)
    """
    return isinstance(f, Array) and f.dtype == "string"


def is_any_array(f: FieldV3) -> bool:
    """True for numeric or keyword array fields."""
    return is_readarray(f) or is_keyword_array(f)


def is_dimensions_scalar(f: FieldV3, block_name: str) -> bool:
    return block_name == "dimensions" and is_scalar(f)


def is_list_field(f: FieldV3) -> bool:
    return isinstance(f, ListField)


def is_tagged_list(f: FieldV3) -> bool:
    return isinstance(f, ListField) and f.tagged


def is_file_list(f: FieldV3) -> bool:
    return is_tagged_list(f) and is_file_record(f.item)


def is_generatable(f: FieldV3) -> bool:
    """True if this field can be handled in the current generation pass."""
    return (
        is_scalar(f)
        or is_readarray(f)
        or is_keyword_array(f)
        or is_file_record(f)
        or is_aux_list_field(f)
        or is_file_list(f)
    )


_RECORD_CLASS_SCALAR_TYPES = (Integer, Double, String)


def _is_expandable_child(child: FieldV3) -> bool:
    """True if a record child can be generated as a standalone field.

    Only keyword-type children are expandable: they're self-naming tokens that
    map cleanly to individual bool fields. Scalar data fields (even tagged ones)
    are positional components of a compound construct and must stay grouped.
    """
    return isinstance(child, KeywordField)


def is_record_list_field(c: FieldV3) -> bool:
    """True for a non-keyword array nested in a record.

    Per the DFN spec, an array nested in a record is always inline: it
    consumes whatever tokens remain on the line, regardless of any declared
    shape (e.g. sfacval's shape == ["time_series_name"], a sibling-field
    reference rather than a resolvable extent). See record.py's
    from_tokens/to_tokens.
    """
    return isinstance(c, Array) and c.dtype != "keyword"


def _record_child_supported(c: FieldV3) -> bool:
    """True if a record child is a scalar/keyword, a nested inline array
    (is_record_list_field), or a Record of supported children (recursive).
    Recarray-typed Lists and unions still fall back to TODO."""
    if isinstance(c, _RECORD_CLASS_SCALAR_TYPES + (KeywordField,)):
        return True
    if is_record_list_field(c):
        return True
    if isinstance(c, Record) and c.fields:
        return all(_record_child_supported(gc) for gc in c.fields.values())
    return False


def can_generate_record_class(f: FieldV3) -> bool:
    """True when a compound record should be rendered as an inner attrs class.

    All non-file records whose children are entirely scalars, keywords,
    nested inline arrays, and/or nested records (see
    _record_child_supported) become inner attrs classes. The first keyword
    child (if any) is the trigger token (``_keyword``); remaining keyword
    children become ``Optional[bool]`` fields. A child that is itself a
    Record becomes its own composed class rather than being flattened in.

    All-keyword records with only one child are left to
    :func:`can_expand_record` instead. Records with unsupported child types
    (recarray list, union) fall back to TODO comments.
    """
    if not isinstance(f, Record) or is_file_record(f) or not f.fields:
        return False
    children = list(f.fields.values())
    if not all(_record_child_supported(c) for c in children):
        return False
    has_data = any(
        isinstance(c, _RECORD_CLASS_SCALAR_TYPES) or is_record_list_field(c) for c in children
    )
    # All-keyword records need at least 2 children (trigger + modifier) to
    # justify a class; a single lone keyword expands more cleanly to a bool.
    if not has_data:
        return len(children) >= 2
    return True


def can_expand_record(f: FieldV3) -> bool:
    """True if a non-file compound record can be at least partially expanded.

    A record can be expanded when all its required (non-optional) children are
    individually generatable as standalone fields. Optional children that
    can't be generated standalone are noted in a TODO comment but don't
    block expansion.
    """
    if not isinstance(f, Record) or is_file_record(f) or not f.fields:
        return False
    for child in f.fields.values():
        if not child.optional and not _is_expandable_child(child):
            return False
    return True


def skip_reason(f: FieldV3) -> str | None:
    """Return a human-readable reason why a field is skipped, or None."""
    if is_generatable(f):
        return None
    if is_list_field(f):
        return None  # handled as recarray block in build_component_spec
    if can_expand_record(f):
        return None  # handled by _expand_record_field in make.py
    if isinstance(f, Array) and not f.shape:
        return "unshaped (variadic-count) array not yet supported"
    return f"type '{f.type}' not yet supported"


# Field iteration


def flat_fields(component: Component, *, developmode: bool = False) -> list[tuple[str, FieldV3]]:
    """Return an ordered flat list of (block_name, field) for all blocks.

    Unlike the legacy schema, dev3 fields don't carry their own block name --
    block membership is structural (Block.fields), so callers need the block
    name alongside the field. Subfields of file records and record children
    are NOT included (records are walked separately where needed); this
    mirrors the legacy flat_fields, which also excluded file-record subfields.

    Parameters
    ----------
    component :
        The component definition.
    developmode :
        If False (default), fields marked developmode are excluded.

    Fields marked `removed` are always excluded -- MF6 no longer parses
    that syntax at all (unlike `deprecated`, which still parses and stays
    generated). See InputFieldBase.removed's docstring.
    """
    result: list[tuple[str, FieldV3]] = []
    for block_name, block in (component.blocks or {}).items():
        for f in block.fields.values():
            if f.developmode and not developmode:
                continue
            if getattr(f, "removed", None):
                continue
            result.append((block_name, f))
    return result


def dynamically_named_array(f) -> tuple[Array, str] | None:
    """For a list of dynamically named arrays (RCHA's period aux: an auxiliary name, then
    its array), the array and the name's fk ("options.auxiliary"); None for
    any other field."""
    if not isinstance(f, ListField) or not isinstance(f.item, Record):
        return None
    match list(f.item.fields.values()):
        case [String(fk=ForeignKey(path=fk)), Array(shape=[_, *_]) as arr]:
            return arr, fk
    return None


# A function call in a dimension expression, as in LAK's sum(...)
_DIM_CALL = re.compile(r"\w\s*\(")
# A sum over a list's column, as LAK's ``sum(packagedata.nlakeconn)``
_DIM_SUM = re.compile(r"sum\(\w+\.\w+\)")


def derived_dims(component: Component) -> dict[str, str]:
    """A component's derived dimensions, name -> expression: arithmetic, e.g.
    gwf-dis's ``{"ncpl": "nrow * ncol", "nodes": "nlay * nrow * ncol",
    "ncelldim": "3"}``, or a list column's sum, LAK's ``{"nlakeconn":
    "sum(packagedata.nlakeconn)"}``. Other expressions (``len(...)``) are
    left out."""
    dims = {}
    for name, dim in (component.dims or {}).items():
        if dim.value == name:
            continue
        if _DIM_CALL.search(dim.value) and not _DIM_SUM.fullmatch(dim.value):
            continue
        dims[name] = dim.value
    return dims


def shared_dims(component: Component) -> tuple[str, ...]:
    """The dimensions a component shares beyond itself, by the DFN's dim
    scopes: gwf-dis's model dimensions, sim-tdis's ``nper``. A component
    with any is a dimension provider."""
    return tuple(name for name, dim in (component.dims or {}).items() if dim.scope != "component")


def _product_names(expr: str) -> list[str] | None:
    """The names multiplied in a pure product expression ("nlay * ncpl"),
    else None."""

    def _names(node: ast.expr) -> list[str] | None:
        if isinstance(node, ast.Name):
            return [node.id]
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Mult):
            left, right = _names(node.left), _names(node.right)
            return None if left is None or right is None else left + right
        return None

    return _names(ast.parse(expr, mode="eval").body)


def canonical_shape(f: FieldV3, derived: dict[str, str]) -> FieldV3:
    """Replace an array's structured shape with the derived dimension it
    spans: ``(ncol, nrow)`` -> ``(ncpl,)``, ``(ncol, nrow, nlay)`` or
    ``(ncpl, nlay)`` -> ``(nodes,)``.

    flopy4 stores griddata flat, as MF6 does and as every other package's
    DFN shapes it (NPF ``k`` is ``(nodes,)``); only the grid packages' DFNs
    give the structured shape (in Fortran order). The match is on the
    multiset of names, so order doesn't matter. Where several dimensions
    match (olf-dis2d's ``ncpl`` and ``nodes`` are both ``nrow * ncol``),
    the first declared wins.
    """
    shape = getattr(f, "shape", None)
    if not isinstance(f, Array) or not shape or len(shape) < 2:
        return f
    names = Counter(shape)
    for name, expr in derived.items():
        if (factors := _product_names(expr)) and Counter(factors) == names:
            return f.model_copy(update={"shape": [name]})
    raise ValueError(f"{f.name}: shape {shape} matches no derived dimension in {derived}")


# Python type annotations

_SCALAR_PY_TYPES: dict[type, str] = {
    KeywordField: "bool",
    Integer: "int",
    Double: "float",
    String: "str",
}


def py_type(f: FieldV3, block_name: str) -> str:
    """Return the Python type annotation string for a field."""
    if is_aux_list_field(f):
        return "Optional[NDArray[np.str_]]"
    if is_file_list(f):
        return "Optional[list[Path]]"
    if is_file_record(f):
        base = "Path"
    elif is_keyword_array(f):
        base = "NDArray[np.bool_]"
    elif is_readarray(f):
        assert isinstance(f, Array)
        base = "IntArrayLike" if f.dtype == "integer" else "FloatArrayLike"
    elif is_dimensions_scalar(f, block_name):
        # dimensions fields are computed (init=False) and always nullable
        base = _SCALAR_PY_TYPES.get(type(f), "Any")
        return f"Optional[{base}]"
    elif is_scalar(f):
        # Keywords are always bool (not Optional[bool]) regardless of optional flag.
        if isinstance(f, KeywordField):
            return "bool"
        base = _SCALAR_PY_TYPES.get(type(f), "Any")
    else:
        base = "Any"

    return f"Optional[{base}]" if f.optional else base


def converter(type_str: str) -> str | None:
    """The attrs converter for a generated type annotation, built from the
    type: ``Optional[X]`` -> ``attrs.converters.optional(<X>)``, ``list[X]``
    -> ``to_list(<X>)``, ``Path`` -> ``Path``, and an inline (string) array
    ``NDArray[np.str_]`` -> ``to_array(np.str_)``. Other types need none
    (numeric arrays take constants, layers or xarray; see is_readarray).
    """
    if m := re.fullmatch(r"Optional\[(.+)\]", type_str):
        inner = converter(m[1])
        return f"attrs.converters.optional({inner})" if inner else None
    if m := re.fullmatch(r"list\[(.+)\]", type_str):
        inner = converter(m[1])
        return f"to_list({inner})" if inner else None
    if type_str == "NDArray[np.str_]":
        return "to_array(np.str_)"
    if type_str == "Path":
        return "Path"
    return None


def field_converter(f: FieldV3, block_name: str) -> str | None:
    """A generated field's converter (see converter). A field defaulting to
    None accepts None whatever its annotation says."""
    type_str = py_type(f, block_name)
    if _default_repr(f) == "None" and not type_str.startswith("Optional["):
        type_str = f"Optional[{type_str}]"
    return converter(type_str)


# Python name sanitisation


def safe_name(name: str) -> str:
    """Return a safe Python identifier for a DFN field name."""
    name = name.replace("-", "_")
    if keyword.iskeyword(name) or name in dir(builtins):
        return f"{name}_"
    return name


# spec() call strings


def _default_repr(f: FieldV3) -> str:
    """Return the Python repr of a field's default value."""
    default = f.default
    if default is None:
        # Scalar keywords default to False (absent == not set).
        # Arrays (including keyword arrays) default to None.
        if isinstance(f, KeywordField) and not getattr(f, "shape", None):
            return "False"
        return "None"
    if isinstance(default, str):
        if isinstance(f, Integer):
            try:
                return repr(int(default))
            except (ValueError, TypeError):
                pass
        elif isinstance(f, Double):
            try:
                return repr(float(default))
            except (ValueError, TypeError):
                pass
        return _dq(default)
    return repr(default)


# Field call strings


def field_function(f: FieldV3) -> str:
    """The field function (flopy4.mf6.spec) for a component's field: the
    one for its DFN type. A file record is its file."""
    if is_file_record(f) or is_file_list(f):
        return "file"
    for cls, fn in (
        (KeywordField, "keyword"),
        (String, "string"),
        (Integer, "integer"),
        (Double, "double"),
        (Array, "array"),
        (ListField, "list_"),
        (Record, "record"),
        (UnionField, "union"),
    ):
        if isinstance(f, cls):
            return fn
    raise TypeError(f"{f.name!r}: no field function for {type(f).__name__}")


def field_metadata(f: FieldV3, block_name: str) -> dict:
    """Build the field function's kwargs for a field (see field_function).

    These calls carry passive metadata (shape, block, etc.) read by the
    codec and conversion methods at call time, rather than any structure
    resolved up front at class-definition time.
    """
    kw: dict = {"block": block_name}
    if shape := getattr(f, "shape", None):
        kw["shape"] = tuple(shape)
    if getattr(f, "layered", False):
        kw["layered"] = True
    if getattr(f, "netcdf", False):
        kw["netcdf"] = True
    if getattr(f, "time_series", False):
        kw["time_series"] = True
    if isinstance(f, Array) and f.index:
        # 0-based, written as 1-based, as for item columns
        kw["index"] = True
    if f.optional:
        kw["optional"] = True
    if is_file_record(f):
        child = file_child(f)
        assert child is not None  # is_file_record() already confirmed a File child exists
        kw["direction"] = child.direction
        # The record's trigger keyword (e.g. "ts6" in "TS6 FILEIN <file>")
        # isn't recoverable from the py name (ts_filerecord → ts_file), so
        # carry it explicitly -- stored as _keyword metadata, the same
        # convention as a Record class's own _keyword (see spec.file).
        keywords = [c.name for c in f.fields.values() if isinstance(c, KeywordField)]
        if len(keywords) != 1:
            raise ValueError(f"file record {f.name!r}: expected one keyword, got {keywords}")
        kw["keyword"] = keywords[0].lower()
    if longname := getattr(f, "longname", None):
        # DFN longname text escapes underscores for LaTeX rendering (e.g.
        # AUTO\_FLOW\_REDUCE); harmless in the .dfn but `\_` isn't a valid
        # Python string escape, so strip it before embedding as a literal.
        kw["longname"] = longname.replace("\\_", "_")
    return kw


def _dq(v) -> str:
    """Format a scalar value as a Python literal using double-quoted strings.

    Used when emitting metadata dicts and schema ClassVars into generated source
    so all string literals use double quotes for consistency with ruff output.
    """
    if isinstance(v, str):
        return f'"{v}"'
    if isinstance(v, tuple):
        inner = ", ".join(f'"{s}"' if isinstance(s, str) else repr(s) for s in v)
        trailing = "," if len(v) == 1 else ""
        return f"({inner}{trailing})"
    return repr(v)


def _wrap_kwarg_line(k: str, v, indent: int = 8) -> str:
    """Render one field function kwarg line, wrapping long string values across
    adjacent literals (standard Python string concatenation) so the line
    respects the 100-char limit -- ruff/black can't split a string literal
    on their own, so long DFN longname text needs this done explicitly.
    """
    pad = " " * indent
    line = f"{pad}{k}={_dq(v)},"
    if len(line) <= 100 or not isinstance(v, str):
        return line
    inner_pad = " " * (indent + 4)
    max_width = 96 - len(inner_pad)
    words = v.split(" ")
    chunks: list[str] = []
    current = ""
    for word in words:
        candidate = f"{current} {word}".strip()
        if current and len(candidate) > max_width:
            chunks.append(current)
            current = word
        else:
            current = candidate
    if current:
        chunks.append(current)
    body = "\n".join(
        f'{inner_pad}"{c} "' if i < len(chunks) - 1 else f'{inner_pad}"{c}"'
        for i, c in enumerate(chunks)
    )
    return f"{pad}{k}=(\n{body}\n{pad}),"


def field_call(f: FieldV3, block_name: str, linked_dim: bool = False) -> str:
    """Return the field function call string for a field (see field_function).

    Emits a multi-line call to comply with the 100-char line-length limit.
    Continuation lines are pre-indented for class body (8-space args,
    4-space closing paren).

    A `linked_dim` (a dimension counting a list's rows, e.g. TDIS's nper)
    defaults to None, so an explicit value equal to the DFN default still
    counts as given. With no explicit value it's set from the row count.
    """
    if is_file_list(f):
        # Same metadata as a single file record (keyword, direction).
        item_kw = field_metadata(f.item, block_name)
        kw = {"block": item_kw.pop("block")}
        if f.optional:
            kw["optional"] = True
        kw |= item_kw
        conv = field_converter(f, block_name)
        lines = ["file(", "        default=None,", f"        converter={conv},"]
        lines += [_wrap_kwarg_line(k, v) for k, v in kw.items()]
        lines.append("    )")
        return "\n".join(lines)
    kw = field_metadata(f, block_name)
    # A plain (non-computed) required maxbound defaults to 0, like the
    # computed one. An optional one (READARRAYGRID packages: CHDG, WELG, ...)
    # keeps the DFN default (None) so it's omitted unless set -- MF6 then
    # sizes it to the grid, and rejects an explicit MAXBOUND <= 0.
    if block_name == "dimensions" and f.name == "maxbound" and not f.optional:
        default = "0"
    else:
        default = _default_repr(f)
    if linked_dim:
        default = "None"
    # String-encoded numeric defaults (e.g. '1.e-5', '1000.') are valid at
    # runtime but mypy can't verify they satisfy Optional[float/int].
    # Scalar defaults (int, float, str) on Int/FloatArrayLike fields have the same issue.
    _str_default = default.startswith("'")
    _numeric_field = isinstance(f, (Double, Integer))
    type_ignore = ""
    if (is_readarray(f) and default != "None") or (_str_default and _numeric_field):
        type_ignore = "  # type: ignore[assignment]"
    lines = [f"{field_function(f)}(", f"        default={default},"]
    if conv := field_converter(f, block_name):
        lines.append(f"        converter={conv},")
    for k, v in kw.items():
        lines.append(_wrap_kwarg_line(k, v))
    lines.append(f"    ){type_ignore}")
    return "\n".join(lines)


def tuple_repr(v: tuple) -> str:
    """A tuple of strings (or of such tuples) as Python, double-quoted like
    ruff would, so the output doesn't depend on running it."""
    return repr(v).replace("'", '"')


def python_repr(v) -> str:
    """Format a list[dict] schema as multi-line Python for class-body assignment.

    Registered as the ``python_repr`` Jinja filter. Produces 8-space item
    indent, 12-space key indent, 4-space closing bracket so the result renders
    correctly after ``    __name__: ClassVar[...] = ``.
    """
    if not isinstance(v, list):
        return repr(v)
    lines = ["["]
    for item in v:
        if isinstance(item, dict):
            lines.append("        {")
            for k, val in item.items():
                lines.append(f'            "{k}": {_dq(val)},')
            lines.append("        },")
        else:
            lines.append(f"        {_dq(item)},")
    lines.append("    ]")
    return "\n".join(lines)


def pascal_name(name: str) -> str:
    """snake_case, hyphenated, or a plain lowercase word -> PascalCase, e.g.
    ``stress_period_data`` -> ``StressPeriodData``, ``packagedata`` ->
    ``Packagedata``, ``ext-inflow`` (a real MF6 keyword, LKT/LKE)
    -> ``ExtInflow``. Only "_"/"-" split words -- the wire keyword itself
    (unlike the class name) keeps its original separator, since a hyphen is
    fine inside a Python string but not an identifier."""
    return "".join(part.capitalize() for part in re.split(r"[_-]", name))


# An untagged union column's Python type, by arm kind (see make._arm_kind).
_UNION_ARM_PY = {
    "cellid": "tuple[int, ...]",
    "index": "int",
    "integer": "int",
    "double": "float",
    "string": "str",
}


# The field function (flopy4.mf6.spec) for a scalar of each DFN type.
_DFN_FN: dict[str, str] = {
    "double": "double",
    "double precision": "double",
    "integer": "integer",
    "string": "string",
    "keyword": "string",
}

# The field functions generated code calls (flopy4.mf6.spec).
SPEC_FUNCTIONS = (
    "keyword",
    "string",
    "integer",
    "double",
    "cellid_",
    "array",
    "list_",
    "union",
    "record",
    "file",
    "child",
    "per_header",
)


def spec_functions(code: str) -> set[str]:
    """The field functions a piece of generated code calls."""
    names = "|".join(SPEC_FUNCTIONS)
    return set(re.findall(rf"(?<![\w.])({names})\(", code))


_DFN_PY: dict[str, str] = {
    "double": "float",
    "double precision": "float",
    "integer": "int",
    "string": "str",
    "keyword": "str",
    "object": "object",
}


@dataclass
class ItemColumn:
    """One rendered column of a generated Item class.

    Built by the per-kind functions below (``value_column``, ``feature_id_column``,
    ...), each of which decides a column's whole rendering -- annotation,
    right-hand side, optionality -- in one place. ``item_class`` only orders
    and emits them.

    ``annotation`` and ``rhs`` render as ``name: annotation = rhs``. A
    union column with arm classes sets ``arm_classes`` (and any ``words``)
    instead of ``annotation``, as its forward-reference union needs the
    package class name.
    """

    name: str
    annotation: str
    rhs: str
    optional: bool = False  # declared after the required columns
    arm_classes: tuple[str, ...] = ()
    words: tuple[str, ...] = ()

    @property
    def uses_path(self) -> bool:
        """Whether the module needs ``Path`` imported."""
        return "Path" in self.annotation

    @property
    def uses_union(self) -> bool:
        """Whether the module needs ``Union`` imported."""
        return "Union[" in self.annotation

    @property
    def uses_literal(self) -> bool:
        """Whether the module needs ``Literal`` imported."""
        return "Literal[" in self.annotation or bool(self.words)

    @property
    def uses_ts_ref(self) -> bool:
        """Whether the module needs ``TimeSeriesRef`` imported."""
        return "TimeSeriesRef" in self.annotation

    @property
    def spec_functions(self) -> set[str]:
        """The field functions the module needs imported."""
        return spec_functions(self.rhs)

    def line(self, package_class_name: str = "") -> str:
        annotation = self.annotation
        if self.arm_classes:
            arms = [f"{package_class_name}.{c}" for c in self.arm_classes]
            if self.words:
                arms.insert(0, f"Literal[{', '.join(repr(w.upper()) for w in self.words)}]")
            annotation = f'"{" | ".join(arms)}"'
        line = f"        {self.name}: {annotation} = {self.rhs}"
        if self.arm_classes and len(line) > 100:
            # a string annotation can't wrap, so wrap the call as ruff would,
            # keeping the comment on the long line
            fn, _, args = self.rhs.removesuffix(")").partition("(")
            if not args:
                return f"{line}  # noqa: E501"
            first = f"        {self.name}: {annotation} = {fn}(  # noqa: E501"
            return f"{first}\n            {args}\n        )"
        return line


def _margs(meta: dict) -> str:
    return ", ".join(f"{k}={_dq(v)}" for k, v in meta.items())


def attr_column(
    name: str,
    py_type: str,
    fn: str,
    meta: dict,
    *,
    optional: bool,
    time_series: bool = False,
    when: str | None = None,
    default: str = "None",
    args: tuple[str, ...] = (),
    **kwargs,
) -> ItemColumn:
    """The generic rendering: ``name: T = fn(*args, meta)``, ``fn`` the field
    function for the DFN type (see `flopy4.mf6.spec`), or, when optional
    or ``when`` an option is set, ``Optional[T]`` with a ``None`` default
    (or ``T`` with ``default``)."""
    meta = dict(meta)
    if time_series:
        meta["time_series"] = True
    if optional:
        meta["optional"] = True
    if when:
        meta["when"] = when
    optional = optional or bool(when)
    positional = [_dq(a) for a in args]
    if optional:
        annotation = py_type if default != "None" else f"Optional[{py_type}]"
        rhs = f"{fn}({', '.join([*positional, f'default={default}', _margs(meta)])})"
    else:
        annotation = py_type
        # A bare annotation here is equivalent to fn() at runtime (both
        # mean "no default") -- but mypy's attrs plugin doesn't recognize
        # the field functions (flopy4.mf6.spec wrappers, not attrs.field
        # itself) as field specifiers, so it can't tell columns declared
        # with them above (e.g. pk=/cellid=) don't actually have a default
        # either. Left bare, that misreading makes mypy treat *this* column
        # as a "non-default attribute after a default attribute". Always
        # going through a function keeps every column's mypy-visible shape
        # consistent and side-steps the false positive.
        rhs = f"{fn}({', '.join([*positional, *([_margs(meta)] if meta else [])])})"
    return ItemColumn(
        name=name,
        annotation=annotation,
        rhs=rhs,
        optional=optional,
        **kwargs,
    )


def value_column(
    name: str,
    dfn_type: str = "double",
    *,
    optional: bool = False,
    time_series: bool = False,
    when: str | None = None,
    meta: dict | None = None,
) -> ItemColumn:
    """A plain scalar. A time series value may also be a series reference.
    ``meta`` is any more field metadata (a string key's, see `string_key`)."""
    py_type = "Union[float, TimeSeriesRef]" if time_series else _DFN_PY.get(dfn_type, "float")
    return attr_column(
        name,
        py_type,
        _DFN_FN.get(dfn_type, "double"),
        meta or {},
        optional=optional,
        time_series=time_series,
        when=when,
    )


def string_key(field: FieldV3) -> dict:
    """A string column's key metadata: ``pk``, ``fk`` (the target's path)
    and the ``scope`` column that qualifies either (MVR's ``pname``, by
    ``mname``), or the fk's ``rule``. A pk and fk on one column share a
    scope."""
    pk, fk = getattr(field, "pk", None), getattr(field, "fk", None)
    meta: dict = {}
    if pk is not None:
        meta["pk"] = True
    if fk is not None:
        meta["fk"] = fk.path
        if fk.rule:
            meta["rule"] = fk.rule
    if scope := (pk and pk.scope) or (fk and fk.scope):
        meta["scope"] = scope
    return meta


def feature_id_column(
    name: str,
    *,
    fk: str | None = None,
    pk: bool = False,
    allow_zero: bool = False,
    key: str | None = None,
    scope: str | None = None,
    rule: str | None = None,
    optional: bool = False,
    time_series: bool = False,
) -> ItemColumn:
    """A 1-based index column, maybe a key: a ``pk``, an ``fk``, which
    may ``allow_zero`` for no row (LAK's ``lakeout``), or both, either
    within a ``scope`` (MAW's angledata ``icon``, within ``ifno``); or a
    ``key`` role with a ``scope`` or ``rule``."""
    meta: dict = {"index": True}
    if pk:
        meta["pk"] = True
    if fk:
        meta["fk"] = fk
        if allow_zero:
            meta["allow_zero"] = True
    for name_, value in (("key", key), ("scope", scope), ("rule", rule)):
        if value:
            meta[name_] = value
    py_type = "int"
    if fk and allow_zero and not optional:
        py_type = "Optional[int]"  # None for no row, as cellid_column's
    return attr_column(
        name,
        py_type,
        "integer",
        meta,
        optional=optional,
        time_series=time_series,
    )


def union_column(
    name: str,
    arms: tuple[str, ...],
    *,
    words: tuple[str, ...] = (),
    optional: bool = False,
    time_series: bool = False,
) -> ItemColumn:
    """One column that is any of several arm kinds (OBS's id: a cellid, an
    index or a boundname), told apart when read. A keyword arm is one of
    ``words``, typed as a literal (LAK's bedleak: ``Literal["NONE"]``)."""
    quoted = ", ".join('"' + w.upper() + '"' for w in words)
    literal = f"Literal[{quoted}]"
    types = dict.fromkeys(literal if arm == "keyword" else _UNION_ARM_PY[arm] for arm in arms)
    return attr_column(
        name,
        f"Union[{', '.join(types)}]",
        "union",
        {},
        args=arms,
        optional=optional,
        time_series=time_series,
    )


def array_column(
    name: str,
    shape: str | None,
    dfn_type: str = "double",
    *,
    cellid: bool = False,
    model: CellModel = None,
    allow_zero: bool = False,
    index: bool = False,
    signed: bool = False,
    fk: str | None = None,
    optional: bool = False,
    time_series: bool = False,
) -> ItemColumn:
    """An inline array with as many values as the shape expression ``shape``
    gives (``nseg-1``, ``auxiliary``, ``packagedata.ncon(ifno)``), emitted
    as-is for the runtime to evaluate. Empty when omitted.

    Without a ``shape`` it consumes all remaining tokens -- a keyword-plus-
    trailing-values setting whose arity isn't fixed (PRP's Steps.steps/
    Fraction's leaf field), typed when the DFN says (STEPS are integers).
    """
    if shape is None:
        elem = _DFN_PY[dfn_type] if dfn_type in ("integer", "double") else None
        return ItemColumn(
            name=name,
            annotation=f"tuple[{elem}, ...]" if elem else "tuple",
            rhs="array(default=())",
            optional=True,
        )
    if cellid:
        elem = "Optional[tuple[int, ...]]" if allow_zero else "tuple[int, ...]"
        py_type = f"tuple[{elem}, ...]"
    elif signed:
        py_type = "tuple[tuple[int, int], ...]"
    elif time_series:
        py_type = "tuple[Union[float, TimeSeriesRef], ...]"
    else:
        py_type = f"tuple[{_DFN_PY.get(dfn_type, 'float')}, ...]"
    meta: dict = {}
    if cellid:
        meta["dtype"] = "cellid"
        meta.update(_cellid_meta(model, allow_zero))
    elif index or signed:
        meta["index"] = "signed" if signed else True
    if fk:
        meta["fk"] = fk
    meta["shape"] = (shape,)
    return attr_column(
        name, py_type, "array", meta, optional=optional, time_series=time_series, default="()"
    )


def _cellid_meta(model: CellModel, allow_zero: bool) -> dict:
    return {**({"model": model} if model else {}), **({"allow_zero": True} if allow_zero else {})}


def cellid_column(
    name: str, model: CellModel = None, *, allow_zero: bool = False, optional: bool = False
) -> ItemColumn:
    """One cellid: a tuple of its components, or None for no cell if it may
    ``allow_zero``."""
    py_type = "tuple[int, ...]"
    if allow_zero and not optional:
        py_type = f"Optional[{py_type}]"
    meta = _cellid_meta(model, allow_zero)
    return attr_column(name, py_type, "cellid_", meta, optional=optional)


def file_column(
    name: str, direction: str, keyword: str | None = None, *, optional: bool = False
) -> ItemColumn:
    """A file field (e.g. LAK tables' "TAB6 FILEIN <file>")."""
    keyword_kw = f", keyword={_dq(keyword)}" if keyword else ""
    if optional:
        return ItemColumn(
            name=name,
            annotation="Optional[Path]",
            rhs=(
                "file(\n"
                f"            default=None, converter={converter('Optional[Path]')}, "
                f'direction="{direction}"{keyword_kw}\n'
                "        )"
            ),
            optional=True,
        )
    return ItemColumn(
        name=name,
        annotation="Path",
        rhs=f'file(converter=Path, direction="{direction}"{keyword_kw})',
    )


def child_column(
    name: str,
    classes: list[str],
    direction: str,
    keyword: str | None = None,
    *,
    optional: bool = False,
) -> ItemColumn:
    """A file column naming components holds the component itself (LAK's
    "TAB6 FILEIN <file>" holds a utl-laktab)."""
    cls = classes[0] if len(classes) == 1 else f"Union[{', '.join(classes)}]"
    args = f'direction="{direction}"'
    if keyword:
        args = f"keyword={_dq(keyword)}, {args}"
    if optional:
        return ItemColumn(
            name=name,
            annotation=f"Optional[{cls}]",
            rhs=f"child({args})",
            optional=True,
        )
    return ItemColumn(
        name=name,
        annotation=cls,
        rhs=f"child({args}, default=attrs.NOTHING)",
    )


def class_union_column(
    name: str, arm_classes: list[str], words: list[str], *, optional: bool = False
) -> ItemColumn:
    """A union column some of whose arms are classes, already built as
    siblings (see make.py's _union_arm_specs), and the rest words: OC's
    ocsetting, ``"Literal['ALL', 'FIRST', 'LAST'] | Oc.Frequency | Oc.Steps"``.
    It takes the rest of the row."""
    return ItemColumn(
        name=name,
        annotation="",
        rhs="union()",
        optional=optional,
        arm_classes=tuple(arm_classes),
        words=tuple(words),
    )


def item_class(
    schema_list: list[ItemColumn],
    class_name: str,
    keyword: str = "",
    package_class_name: str = "",
) -> str:
    """Render an Item subclass (flopy4.mf6.item.Item) for list block construction.

    Called as::

        {{ spec.period_schema | item_class("StressPeriodData", True) }}
        {{ block_schema | item_class("Packagedata") }}
        {{ arm_schema | item_class("Status", keyword="STATUS") }}

    ``package_class_name`` (e.g. ``"Oc"``) is only needed for a union column
    with arm classes -- it qualifies that field's forward-reference union
    annotation (``"Literal['ALL', 'FIRST', 'LAST'] | Oc.Frequency | ..."``).

    Produces a 4-space-indented ``@attrs.define`` class whose fields are
    declared with the field function for their DFN type (``integer(index=True,
    pk=True)``, ``array(shape=("auxiliary",))``, ``file(direction="in")``,
    ...; see flopy4.mf6.spec) -- the class itself is the schema.

    Required fields (no default) are declared before optional fields to
    satisfy attrs ordering constraints.

    ``keyword``, when given, is one arm of a union (e.g. LAK's STAGE/RATE/
    STATUS settings, OC's SAVE/PRINT records) -- emitted as ``_keyword`` so
    flopy4.mf6.item.dispatch_union_item can pick the right arm class for a
    raw row by its keyword token. An arm can be a
    bare keyword with no data of its own (e.g. PRP's releasesetting ALL/
    FIRST/LAST) -- schema_list is then empty, but the class itself (just
    _keyword) is still real and must still be emitted.
    """
    if not schema_list and not keyword:
        return ""

    required = [col for col in schema_list if not col.optional]
    optional = [col for col in schema_list if col.optional]
    # Optional columns keep DFN order (e.g. EVT: ..., pxdp, petm, petm0, aux,
    # boundname).

    lines = ["    @attrs.define"]
    lines.append(f"    class {class_name}(Item):")
    if keyword:
        lines.append(f'        _keyword: ClassVar[str] = "{keyword}"')
    # Declaring required columns first reorders a row whose optional
    # columns come before required ones (MVR's mname1 pname1 ...).
    columns = [col.name for col in schema_list]
    if columns != [col.name for col in required + optional]:
        names = ", ".join(f'"{c}"' for c in columns)
        lines.append(f"        _columns: ClassVar[tuple[str, ...]] = ({names},)")
    for col in required + optional:
        lines.append(col.line(package_class_name))
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# List-block column schema utilities
# ---------------------------------------------------------------------------
# These functions derive recarray block column schemas directly from dev3
# List/Record/Array fields. Used by make.py to auto-detect list blocks and
# build BlockPropertySpec. Replaces the legacy schema's v1-DFN-sourced
# ColumnSpec/block_schema (which needed v1 DFN data because dfn2toml dropped
# column-level detail, and used the bespoke `numeric_index` flag) -- dev3
# carries real pk/fk and real column structure natively, no v1 fallback needed.
# ---------------------------------------------------------------------------


@dataclass
class ColumnSpec:
    """Schema for one column in a dev3 List[Record] block."""

    name: str
    field: FieldV3  # the underlying dev3 field, for shape/dtype/time_series/fk access
    is_cellid: bool  # a CellID, or an array of them (dtype "cellid")
    is_prefix: bool  # tagged non-optional keyword -- write-side token only, no attr
    is_row_keyword: bool  # optional keyword -- stored as bool attr
    is_index: bool  # dev3 Integer.index -- 0-based, written as 1-based (+1 at write time)


def needs_class(arm: FieldV3) -> bool:
    """Whether a union arm types as a class of its own: a record, or a
    tagged value (OC's ``FREQUENCY <n>``), whose keyword picks the arm. A
    keyword arm is a literal word, and an untagged scalar or array its own
    type (LAK's bedleak: NONE or a number)."""
    return isinstance(arm, Record) or (not isinstance(arm, KeywordField) and arm.tagged)


def _fields_to_columns(fields: "list[tuple[str, FieldV3]]") -> list[ColumnSpec]:
    """Build ColumnSpecs from an ordered (name, field) sequence -- the shared
    core of list_columns (a List[Record]'s own item fields) and
    make.py's union arm processing (a Union arm's fields, once its own
    leading keyword, if any, is split off as the arm's _keyword).

    ``safe_name`` sanitizes the column name (e.g. LKT/LKE's hyphenated
    "ext-inflow" arm -> "ext_inflow") since it becomes a Python attribute
    name here -- unlike a class's own _keyword string, which keeps its
    original spelling (it's compared against a raw wire token, not used as
    an identifier).
    """
    result = []
    for col_name, col in fields:
        is_keyword = isinstance(col, KeywordField)
        is_optional = col.optional
        result.append(
            ColumnSpec(
                name=safe_name(col_name),
                field=col,
                is_cellid=isinstance(col, CellID)
                or (isinstance(col, Array) and col.dtype == "cellid"),
                is_prefix=is_keyword and not is_optional,
                is_row_keyword=is_keyword and is_optional,
                # a feature id implies MF6's numeric 0-based-Python/1-based-
                # file conversion (structure.py: int(...) - 1). dev3's `index`
                # attribute (split out of the old overloaded pk/fk semantics,
                # modflow-devtools 41dca93) is now the direct, authoritative
                # signal for this -- no longer inferred from pk/fk-ness (a
                # string pk/fk, e.g. MVR's `pname`, a package *name* reference
                # not a numeric one, is never `index`, so the old
                # isinstance(col, Integer)-guarded pk-or-fk heuristic this
                # replaced is no longer needed either).
                is_index=bool(getattr(col, "index", False)),
            )
        )
    return result


def list_columns(f: ListField) -> list[ColumnSpec]:
    """Return the column specs of a dev3 List[Record] field, in order; []
    for a list of unions (see make.py's _build_list_item_specs)."""
    item = f.item
    if not isinstance(item, Record):
        return []
    return _fields_to_columns(list(item.fields.items()))


def list_col_dim(f: ListField, component: Component) -> str | None:
    """Return the DIMENSIONS field that counts a list's rows, or None.

    Only an explicit shape links a list to a dimension: its single entry,
    minus any bound operator (``"<=maxbound"`` -> ``maxbound``), when that
    names a field in the component's dimensions block.
    """
    dim_block = (component.blocks or {}).get("dimensions")
    dim_names = list(dim_block.fields.keys()) if dim_block is not None else []
    shape = f.shape or []
    if len(shape) != 1:
        return None
    _, shape_dim = split_bound(shape[0])
    return shape_dim if shape_dim in dim_names else None


def list_dim_bound(f: ListField) -> str | None:
    """Return a list shape's bound operator (``"<="`` for ``"<=maxbound"``),
    or None when the shape is exact (or absent)."""
    shape = f.shape or []
    return split_bound(shape[0])[0] if len(shape) == 1 else None


def collision_names(block_schemas: dict[str, list[ColumnSpec]]) -> set[str]:
    """Column names that require block-prefixed Python attr names: those
    in more than one static list block. Prefix columns are excluded since
    they produce no attr.
    """
    names = [col.name for cols in block_schemas.values() for col in cols if not col.is_prefix]
    counts = Counter(names)
    return {name for name, count in counts.items() if count > 1}
