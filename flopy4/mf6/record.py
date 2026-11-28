"""Base class for generated MF6 inner-class record types.

Item (item.py) subclasses Record and adds what a table row needs beyond
this: index/pk/fk renumbering, cellid packing, aux/boundname, and external
parse context. Record itself has none of that -- just a keyword-tagged or
positional compound value.

A Record can also compose another Record (a DFN record nested inside
another) rather than flattening the nested one's fields into itself --
see _nested_class, inferred from the field's own type annotation rather
than a declared flag, and make.py's _build_record_class_specs.
"""

import sys
import types
from collections.abc import Iterable, Mapping
from functools import lru_cache
from pathlib import Path, PurePath
from typing import Any, Literal, Union, cast, get_args, get_origin

import attrs
import numpy as np

from flopy4.spec import is_array
from flopy4.utils import fortran_float, from_text


def _resolve_sibling_class(cls: type, name: str) -> Any | None:
    """Resolve a bare sibling class name one level up from `cls` in
    `__qualname__`, where every generated flat-sibling class (composed
    Records, union arms) lives regardless of DFN nesting depth. No type
    check here -- callers (`_nested_class`, item.py's `_union_arms`) apply
    their own, against different base classes.

    Must resolve at runtime: a class body can't see sibling names from an
    enclosing scope, which is why the qualified string form
    (``"Oc.Format"``) exists at all -- purely for mypy.
    """
    obj = sys.modules[cls.__module__]
    for part in cls.__qualname__.split(".")[:-1]:
        obj = getattr(obj, part)
    return getattr(obj, name, None)


@lru_cache(maxsize=None)
def _nested_class(cls: type, type_str: str) -> "type[Record] | None":
    """If a field's raw type annotation (e.g. ``"Format"`` or
    ``"Optional[Oc.Format]"``) names a Record subclass, return it; else
    None. Resolvability against a real Record subclass is itself the
    signal -- no declared "is this nested" flag needed.

    Cached since to_tokens/from_tokens call this per field, often
    repeatedly while parsing many rows.
    """
    name = type_str
    if name.startswith("Optional[") and name.endswith("]"):
        name = name[len("Optional[") : -1]
    name = name.rsplit(".", 1)[-1]
    resolved = _resolve_sibling_class(cls, name)
    return resolved if isinstance(resolved, type) and issubclass(resolved, Record) else None


def _is_bool_field(f: attrs.Attribute) -> bool:
    t = f.type
    origin = get_origin(t)
    if origin is types.UnionType or origin is Union:
        t = next((a for a in get_args(t) if a is not type(None)), t)
    return t in (bool, "bool")


def _words(t: Any) -> tuple[str, ...]:
    """The words a union type's ``Literal`` arms allow (LAK's bedleak: NONE)."""
    return tuple(w for a in get_args(t) if get_origin(a) is Literal for w in get_args(a))


def _coerce(token: Any, f: attrs.Attribute) -> Any:
    """Cast a raw token to a field's declared type (time_series falls back
    to the raw string if it isn't a float). Only Optional[X] (a single
    non-None union arm) is unwrapped; a multi-type union goes to
    `from_text`. A word a ``Literal`` arm allows is tried first, in any
    case (``Union[Literal["NONE"], float]``: NONE, or else a number)."""
    if f.metadata.get("time_series"):
        try:
            return fortran_float(token) if isinstance(token, str) else float(token)
        except (ValueError, TypeError):
            return str(token)
    t = f.type
    origin = get_origin(t)
    if origin is types.UnionType or origin is Union:
        args = [a for a in get_args(t) if a is not type(None)]
        if words := _words(t):
            if (word := str(token).upper()) in words:
                return word
            args = [a for a in args if get_origin(a) is not Literal]
        if len(args) != 1:
            return from_text(token, t)
        t = args[0]
    if t in (int, "int"):
        return int(fortran_float(str(token)))
    if t in (float, "float"):
        return fortran_float(token) if isinstance(token, str) else float(token)
    if t in (str, "str"):
        return str(token)
    if t in (Path, "Path"):
        return Path(token)
    return token


def _elem_coerce(token: Any, f: attrs.Attribute) -> Any:
    """Coerce one token to an inline array's element type: ``X`` of
    ``tuple[X, ...]`` or ``Optional[tuple[X, ...]]``."""
    t = f.type
    origin = get_origin(t)
    if origin is types.UnionType or origin is Union:
        t = next((a for a in get_args(t) if a is not type(None)), t)
    args = get_args(t)
    elem_t = args[0] if args else str
    if elem_t is int:
        return int(fortran_float(str(token)))
    if elem_t is float:
        return fortran_float(token) if isinstance(token, str) else float(token)
    return token


def _is_instance(value: Any, f: attrs.Attribute) -> bool:
    """Whether a value fits a field's declared type (bool, int, float,
    str or Path, a ``Literal`` word, a tuple of one of them, or a union of
    them); any other field takes anything."""
    return _fits(value, f.type)


def _fits(value: Any, t: Any) -> bool:
    origin = get_origin(t)
    if origin is types.UnionType or origin is Union:
        return any(_fits(value, a) for a in get_args(t) if a is not type(None))
    if origin is Literal:
        return isinstance(value, str) and value.upper() in get_args(t)
    if origin is tuple and len(args := get_args(t)) == 2 and args[1] is Ellipsis:
        return isinstance(value, tuple) and all(_fits(v, args[0]) for v in value)
    if t in (bool, "bool"):
        return isinstance(value, (bool, np.bool_))
    if isinstance(value, (bool, np.bool_)):
        return False
    if t in (int, "int"):
        return isinstance(value, (int, np.integer))
    if t in (float, "float"):
        return isinstance(value, (int, float, np.integer, np.floating))
    if t in (str, "str"):
        return isinstance(value, str)
    if t in (Path, "Path"):
        return isinstance(value, (str, PurePath))
    return True


def _tokens(name: str, value: Any) -> list:
    """Bare ``NAME`` for a boolean, ``NAME value`` otherwise"""
    if isinstance(value, bool):
        return [name.upper()] if value else []
    return [name.upper(), value]


def _consume_tagged(tokens: list, i: int, f: attrs.Attribute) -> "tuple[Any, int] | None":
    """Match field f's tagged keyword at tokens[i]; a bool field needs no
    value token, anything else does. None if unmatched or value missing."""
    if str(tokens[i]).upper() != f.name.upper():
        return None
    if _is_bool_field(f):
        return True, 1
    if i + 1 >= len(tokens):
        return None
    return _coerce(tokens[i + 1], f), 2


def record_type(field_type: Any) -> "type[Record] | None":
    """For a record field's type, ``Optional[R]``, return R; else None."""
    args = get_args(field_type) if get_origin(field_type) in (Union, types.UnionType) else ()
    inner = next((a for a in args if a is not type(None)), field_type)
    return inner if isinstance(inner, type) and issubclass(inner, Record) else None


class Record:
    """Mixin for record types."""

    # no __dict__, so the generated (slotted) classes' instances have none
    __slots__ = ()

    @classmethod
    def fields(cls: type["Record"]) -> list[attrs.Attribute]:
        """Record (or Item) class' fields, in declaration order."""
        fields = attrs.fields(cast(type[attrs.AttrsInstance], cls))
        return [f for f in fields if not f.name.startswith("_")]

    @classmethod
    def keyword(cls: type["Record"]) -> str:
        return vars(cls).get("_keyword", "")

    @classmethod
    def convert(cls, value: Any) -> "Record | None":
        """Convert a record field's value. The record, or None, is kept;
        these plain forms make one:

        - a bool, for a keyword and its options, all optional (NPF's
          ``XT3D [RHS]``): True is the bare record, False leaves it out;
        - a str, the record as in the file (OC's ``"COLUMNS 10 WIDTH 12
          DIGITS 6 GENERAL"``), parsed by `from_tokens`, strictly;
        - a tuple, the record's values in order (NPF's ``REWET``:
          ``(1.0, 1, 0)``);
        - a mapping, the record's values by name;
        - any other value, the first value, the rest being optional (IMS's
          ``INNER_RCLOSE``: ``1e-4``; TS6's ``NAMES``: ``("a", "b")``). An
          array value can be given as one element, or as any iterable.

        A record made of one nested record (OC's ``HEAD PRINT_FORMAT``)
        also takes that record or its plain forms. Anything else raises
        TypeError.
        """
        if value is None or isinstance(value, cls):
            return value
        fields = cls.fields()
        name = cls.__qualname__
        if isinstance(value, (bool, np.bool_)):
            if required := [f.name for f in fields if f.default is attrs.NOTHING]:
                raise TypeError(f"{name} needs values ({', '.join(required)}), not a bool")
            if not cls.keyword():
                raise TypeError(f"{name} has no keyword to turn on or off with a bool")
            return cls() if value else None
        if isinstance(value, str):
            return cls.from_tokens(value, strict=True)
        only: Any = fields[0].type if len(fields) == 1 else None
        if isinstance(only, str) and (nested := _nested_class(cast(type, cls), only)):
            return cls(**{fields[0].name: nested.convert(value)})
        args: tuple = ()
        kwargs: dict = {}
        if isinstance(value, Mapping):
            kwargs = dict(value)
        elif len(fields) == 1 and is_array(fields[0]):
            args = (tuple(value) if isinstance(value, Iterable) else (value,),)
        elif isinstance(value, tuple):
            args = value
        elif isinstance(value, (list, np.ndarray)):
            raise TypeError(f"{name} takes a tuple of its values, not a list: {value!r}")
        else:
            args = (value,)
        try:
            record = cls(*args, **kwargs)
        except TypeError as e:
            names = ", ".join(f.name for f in fields)
            raise TypeError(f"{name} ({names}) can't be made from {value!r}: {e}") from e
        for f in fields:
            v = getattr(record, f.name)
            if v is not None and not _is_instance(v, f):
                raise TypeError(f"{name}.{f.name} can't be {type(v).__name__}: {v!r}")
        return record

    def to_tokens(self) -> tuple:
        cls = type(self)
        kw = cls.keyword()
        tokens: list = [kw.upper()] if kw else []
        for tok in vars(cls).get("_extra_tokens", ()):
            tokens.append(tok)
        fields = cls.fields()
        tagged = [a for a in fields if a.metadata.get("tagged")]
        untagged = [a for a in fields if not a.metadata.get("tagged")]
        for a in tagged + untagged:
            v = getattr(self, a.name)
            if v is None:
                continue
            if isinstance(v, Record):
                tokens.extend(v.to_tokens())
            elif a.metadata.get("tagged"):
                tokens.extend(_tokens(a.name, v))
            elif isinstance(v, bool):
                if v:
                    tokens.append(a.name.upper())
            elif isinstance(v, (list, tuple)):
                tokens.extend(v)
            elif isinstance(v, PurePath):
                tokens.append(v.as_posix())
            else:
                tokens.append(v)
        return tuple(tokens)

    @classmethod
    def from_tokens(cls, tokens: str | list[str], strict: bool = False) -> "Record":
        """Parse a token string/list back into an instance.

        Tagged fields are matched by keyword wherever it appears; whatever's
        left fills required tagged fields (not keyword-matched) then plain
        fields, in declaration order. Tokens left over are ignored, as files
        MF6 reads may have them, or with ``strict`` raise ValueError. E.g.
        for ``Oc.Headprint``, these are all equivalent: ``"HEAD PRINT_FORMAT
        COLUMNS 10 WIDTH 12 DIGITS 6 exponential"``, ``"COLUMNS 10 WIDTH 12 DIGITS 6 exponential"``,
        ``"10 12 6 exponential"``.
        """
        if isinstance(tokens, str):
            tokens = tokens.split()

        skip: list[str] = []
        if kw := cls.keyword():
            if tokens and str(tokens[0]).lower() in vars(cls).get("_aliases", ()):
                tokens = [kw, *tokens[1:]]
            skip.append(kw.upper())
        skip.extend(t.upper() for t in vars(cls).get("_extra_tokens", ()))
        if [str(t).upper() for t in tokens[: len(skip)]] == skip:
            tokens = tokens[len(skip) :]

        fields = cls.fields()

        def _nested(f: attrs.Attribute) -> "type[Record] | None":
            return _nested_class(cast(type, cls), f.type) if isinstance(f.type, str) else None

        nested_fields = [f for f in fields if _nested(f) is not None]
        if nested_fields:
            # A record composed of nested record(s) has, in the current
            # corpus, no other fields of its own once _keyword/_extra_tokens
            # are stripped -- delegate the rest of the tokens wholesale.
            assert len(nested_fields) == 1 and len(nested_fields) == len(fields), (
                f"{cls.__name__}: exactly one nested record field, with no plain "
                "fields of its own, is the only shape supported so far"
            )
            nf = nested_fields[0]
            nested_cls = _nested(nf)
            assert nested_cls is not None
            return cls(**{nf.name: nested_cls.from_tokens(tokens, strict)})

        tagged = {f.name.upper(): f for f in fields if f.metadata.get("tagged")}
        untagged = [f for f in fields if not f.metadata.get("tagged")]

        kwargs: dict = {}
        consumed: set[int] = set()

        i = 0
        while i < len(tokens):
            f = tagged.get(str(tokens[i]).upper())
            result = None if f is None else _consume_tagged(tokens, i, f)
            if f is None or result is None:
                i += 1
                continue
            val, width = result
            kwargs[f.name] = val
            for j in range(width):
                consumed.add(i + j)
            i += width

        required_tagged = [
            f
            for f in fields
            if f.metadata.get("tagged") and f.default is attrs.NOTHING and f.name not in kwargs
        ]
        positional_queue = required_tagged + untagged
        remaining = [t for j, t in enumerate(tokens) if j not in consumed]

        array_field = next((f for f in positional_queue if is_array(f)), None)
        if array_field is not None:
            idx = positional_queue.index(array_field)
            assert idx == len(positional_queue) - 1, (
                f"{cls.__name__}.{array_field.name}: an inline array must be the last "
                "positional field -- it consumes all remaining tokens"
            )
            scalar_fields = positional_queue[:idx]
            for f, tok in zip(scalar_fields, remaining):
                kwargs[f.name] = _coerce(tok, f)
            kwargs[array_field.name] = tuple(
                _elem_coerce(tok, array_field) for tok in remaining[len(scalar_fields) :]
            )
        else:
            if strict and (extra := remaining[len(positional_queue) :]):
                unknown = " ".join(map(str, extra))
                raise ValueError(f"{cls.__qualname__}: unknown token(s) {unknown}")
            for f, tok in zip(positional_queue, remaining):
                kwargs[f.name] = _coerce(tok, f)

        return cls(**kwargs)
