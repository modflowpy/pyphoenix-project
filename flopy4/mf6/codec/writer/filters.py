import re
from collections.abc import Iterable, Iterator, Sequence
from functools import partial
from io import StringIO
from itertools import islice
from pathlib import PurePath
from typing import Any, Literal

import numpy as np
import xarray as xr
from numpy.typing import NDArray

from flopy4.mf6._types import Scalar
from flopy4.mf6.constants import ROW_BATCH
from flopy4.mf6.lazy import Slabs, is_lazy
from flopy4.mf6.number_text import Columns, array_text, columns_text, map_in_order
from flopy4.mf6.write_context import ArrayFormat, FloatPrecision, WriteContext

_NUMBER_RE = re.compile(r"[+-]?(\d+(\.\d*)?|\.\d+)([eE][+-]?\d+)?")

ArrayHow = Literal[
    "constant",
    "internal",
    "external",
    "layered constant",
    "layered internal",
    "layered mixed",
    "netcdf",
]


def block_begin(block_name: str) -> str:
    """A block's BEGIN line after the keyword: its name, then its index
    (PERIOD 1) or header record (CONTINUOUS FILEOUT <file>), whose case is
    kept."""
    name, _, header = block_name.partition(" ")
    return f"{name.upper()} {header}".rstrip()


def block_end(block_name: str) -> str:
    """A block's END line after the keyword: its name, and its index if any,
    but not a header record."""
    name, _, header = block_name.partition(" ")
    if header and len(header.split()) == 1 and _NUMBER_RE.fullmatch(header):
        return f"{name.upper()} {header}"
    return name.upper()


def array_how(
    value: xr.DataArray, netcdf: bool = False, array_format: "ArrayFormat | None" = None
) -> ArrayHow:
    """
    Determine how an array should be represented in MF6 input: the
    record(s) to write it with, per the attrs `annotate_arrays` and
    `write_external_arrays` mark it with, and `array_format`, the
    context's.

    Unless its `ArrayIO.format` (or else `array_format`) is "internal",
    an array whose values are all equal is CONSTANT; unless it's marked
    `layered`, a layered array whose layers each are is LAYERED CONSTANT.
    A lazy array skips the constant checks (they'd compute it) and is
    INTERNAL, LAYERED for a layered one.
    """
    # arrays of fields MF6 reads from NetCDF are marked by egress
    if netcdf and value.attrs.get("netcdf", False):
        return "netcdf"
    # arrays written to files of their own are marked by
    # `write_external_arrays`
    if "open_close" in value.attrs:
        return "external"
    layered = "nlay" in value.dims
    if "layer_open_close" in value.attrs and layered:
        return "layered mixed"
    lazy = is_lazy(value.data)
    internal = (value.attrs.get("format") or array_format) == "internal"
    as_layers = value.attrs.get("layered") if layered else False
    if as_layers:
        return "layered internal" if lazy else "layered mixed"
    if lazy:
        return "layered internal" if as_layers is None else "internal"
    if not internal and value.max() == value.min():
        return "constant"
    if as_layers is False:
        if value.ndim > 3:
            raise ValueError(f"Arrays with ndim > 3 are not supported, got ndim={value.ndim}")
        return "internal"
    if not internal and all(
        value.isel(nlay=k).max() == value.isel(nlay=k).min() for k in range(value.shape[0])
    ):
        return "layered constant"
    return "layered internal"


def iprn_option(value: xr.DataArray, layer: int | None = None) -> str:
    """An INTERNAL control record's `` IPRN <n>`` option for `value`, or
    for one of its layers, from the `iprn`/`layer_iprn` attrs
    `annotate_arrays` sets; empty if none is set."""
    iprn = value.attrs.get("layer_iprn", {}).get(layer) if layer is not None else None
    if iprn is None:
        iprn = value.attrs.get("iprn")
    return "" if iprn is None else f" IPRN {iprn}"


def binary_option(value: xr.DataArray, layer: int | None = None) -> str:
    """An OPEN/CLOSE control record's `` (BINARY)`` option for `value`, or
    for one of its layers, if `write_external_arrays` wrote its file
    binary; else empty."""
    if layer is None:
        binary = value.attrs.get("open_close_binary", False)
    else:
        binary = value.attrs.get("layer_open_close_binary", {}).get(layer, False)
    return " (BINARY)" if binary else ""


def layer_is_constant(
    value: xr.DataArray, layer: int, array_format: "ArrayFormat | None" = None
) -> bool:
    """Whether to write a layer of layered `value` CONSTANT: if all its
    values are equal, unless its `ArrayIO.format` (else the whole
    array's, else `array_format`, the context's) is "internal"."""
    fmt = value.attrs.get("layer_format", {}).get(layer) or value.attrs.get("format")
    if (fmt or array_format) == "internal":
        return False
    return is_constant(value.isel(nlay=layer))


def is_constant(value: xr.DataArray) -> bool:
    """Whether every value of `value` is the same. False for a lazy array,
    which would have to be computed to tell."""
    if is_lazy(value.data):
        return False
    return bool(value.max() == value.min())


def format_float(value: float, precision: "FloatPrecision | None" = None) -> str:
    """
    Format a float for MF6 input.

    Parameters
    ----------
    value : float
        Value to format
    precision : int or "lossless", optional
        Number of decimal places, in scientific notation. If "lossless" or
        None (the default), use the shortest string that reads back as the
        same value.
    """
    if precision is None or precision == "lossless":
        return repr(float(value))
    return f"{value:.{precision}e}"


def array2const(value: xr.DataArray, precision: "FloatPrecision | None" = None) -> Scalar:
    """
    Convert array to constant scalar value.

    Parameters
    ----------
    value : xr.DataArray
        Array to convert
    precision : int or "lossless", optional
        Number of decimal places for float output. If "lossless" or None
        (the default), floats are written losslessly.
    """
    if np.issubdtype(value.dtype, np.integer):
        return value.max().item()
    if np.issubdtype(value.dtype, np.floating):
        return format_float(value.max().item(), precision)
    return value.ravel()[0]


def array2string(value: NDArray, precision: "FloatPrecision | None" = None) -> str:
    """
    Convert an array to a string. The array can be 1D or 2D.
    If the array is 1D, it is converted to a 1-line string,
    with elements separated by whitespace. If the array is
    2D, each row becomes a line in the string.

    Used for writing array-based input to MF6 input files.

    Parameters
    ----------
    value : NDArray
        Array to convert
    precision : int or "lossless", optional
        Number of decimal places for float output. If "lossless" or None
        (the default), floats are written losslessly.
    """
    buffer = StringIO()
    value = np.asarray(value)
    if value.ndim > 2:
        raise ValueError(f"Only 1D and 2D arrays are supported, got ndim={value.ndim}")
    # a scalar value arrives as a 0d array; promote to 1d of one
    value = np.atleast_1d(value)
    if value.ndim == 1:
        # add an axis to 1d arrays so np.savetxt writes elements on 1 line
        value = value[None]

    if np.issubdtype(value.dtype, np.floating):
        if precision is None or precision == "lossless":
            return array_text(value)
        format = f"%.{precision}e"
    elif np.issubdtype(value.dtype, np.integer):
        return array_text(value)
    else:
        format = "%s"

    np.savetxt(buffer, value, fmt=format, delimiter=" ")
    return buffer.getvalue().strip()


_BARE_WORD = re.compile(r"[a-zA-Z0-9().\/:;<=>?@_~+\[\\-][a-zA-Z0-9'().\/:;<=>?@_~+\[\\-]*")


def quote_if_needed(value: Scalar) -> str:
    """Format a scalar as one MF6 token: paths as POSIX, strings quoted
    if they wouldn't read back as a single word. Prefers single quotes,
    falls back to double if the value has a single quote."""
    if isinstance(value, PurePath):
        value = value.as_posix()
    if isinstance(value, str) and value == "":
        # `''` reads back as nothing, or an error, in most places
        raise ValueError("MF6 can't use an empty string as a value")
    if not isinstance(value, str) or _BARE_WORD.fullmatch(value):
        return str(value)
    if "'" not in value:
        return f"'{value}'"
    if '"' not in value:
        return f'"{value}"'
    raise ValueError(f"MF6 can't represent a value with both quote types: {value!r}")


# the most values to format at once
_BATCH = 2**16


def array2text(
    data: Any, precision: "FloatPrecision | None" = None, indent: str = ""
) -> Iterator[str]:
    """
    Yield an array's text in pieces, ending with a newline: a line per row
    of a 2D or 3D array, a layer after the other, or one line for a 1D or
    0D array. Only a slab of a lazy array is computed at a time (see
    `Slabs`), and at most ``_BATCH`` values are formatted at once, so the
    text of an array bigger than memory can be written as it's made.

    Parameters
    ----------
    data : array
        Array to convert, numpy or lazy
    precision : int or "lossless", optional
        Number of decimal places for float output, as for `array2string`
    indent : str, optional
        What to start each line with
    """
    if data.ndim > 3:
        raise ValueError(f"Arrays with ndim > 3 are not supported, got ndim={data.ndim}")

    def text(piece: tuple[str, NDArray]) -> str:
        before, values = piece
        return before + array2string(values, precision).replace("\n", "\n" + indent)

    yield from map_in_order(text, _array_pieces(data, indent))
    if data.ndim < 2 or 0 not in data.shape:
        yield "\n"


def _array_pieces(data: Any, indent: str) -> Iterator[tuple[str, NDArray]]:
    """Yield up to `_BATCH` of an array's values at a time, with the text
    that goes before them."""
    before = indent
    for slab in Slabs(data):
        if data.ndim < 2:
            slab = np.atleast_1d(slab)
            for i in range(0, len(slab), _BATCH):
                yield before, slab[i : i + _BATCH]
                before = " "
            continue
        for layer in slab if slab.ndim == 3 else [slab]:
            ncol = layer.shape[1]
            if ncol > _BATCH:
                for row in layer:
                    for i in range(0, ncol, _BATCH):
                        yield before, row[i : i + _BATCH]
                        before = " "
                    before = "\n" + indent
                continue
            step = _BATCH // max(ncol, 1)
            for i in range(0, len(layer), step):
                yield before, layer[i : i + step]
                before = "\n" + indent


def array_lines(value: xr.DataArray, name: str, context: WriteContext) -> Iterator[str]:
    """Yield an array's text in pieces: its keyword, if it has a name, and
    its control record(s) (see `array_how`), with the values after an
    INTERNAL one."""
    how = array_how(value, bool(context.use_netcdf), context.array_format)
    if how == "netcdf":
        yield f" {name.upper()} NETCDF\n"
        return
    if name:
        yield f" {name.upper()}{' LAYERED' if 'layered' in how else ''}\n"
    precision = context.float_precision

    def open_close(path, layer: int | None = None) -> str:
        options = binary_option(value, layer) + iprn_option(value, layer)
        return f" OPEN/CLOSE {quote_if_needed(path)}{options}\n"

    def internal(data: Any, layer: int | None = None) -> Iterator[str]:
        yield f" INTERNAL{iprn_option(value, layer)}\n"
        yield from array2text(data, precision, indent="  ")

    if how == "constant":
        yield f" CONSTANT {array2const(value, precision)}\n\n"
    elif how == "external":
        yield open_close(value.attrs["open_close"]) + "\n"
    elif how == "internal":
        yield from internal(value.data)
    else:
        yield "\n"
        paths = value.attrs.get("layer_open_close", {}) if how == "layered mixed" else {}
        layers = Slabs(value.data)
        for k in range(len(value)):
            if k in paths:
                yield open_close(paths[k], k)
            elif how == "layered constant" or (
                how == "layered mixed" and layer_is_constant(value, k, context.array_format)
            ):
                yield f" CONSTANT {array2const(value[k], precision)}\n"
            else:
                yield from internal(layers[k], k)


def list_file_record(value: Sequence) -> str:
    """The OPEN/CLOSE record for a list `write_external_lists` wrote to a
    file, with `` (BINARY)`` if it wrote it binary; else empty."""
    path = getattr(value, "open_close", None)
    if path is None:
        return ""
    binary = " (BINARY)" if getattr(value, "open_close_binary", False) else ""
    return f"OPEN/CLOSE {quote_if_needed(path)}{binary}"


def data2lines(value: Iterable, inset: str = " ") -> Iterator[str]:
    """
    Yield list rows' text in pieces, a line per row, each ending with a
    newline. Rows are joined many at a time, as iterating over them in a
    Jinja template is much slower.
    """

    def text(batch: list | Columns) -> str:
        if isinstance(batch, Columns):
            names = batch.boundnames
            if names is not None:
                names = [quote_if_needed(name) if name else "" for name in names]
            return columns_text(Columns(batch.numbers, names), inset)
        return "".join([inset + " ".join(map(quote_if_needed, row)) + "\n" for row in batch])

    if (batches := getattr(value, "batches", None)) is None:
        rows = iter(value)
        batches = partial(iter, lambda: list(islice(rows, ROW_BATCH)), [])
    yield from map_in_order(text, batches())


def list_lines(value: Sequence) -> Iterator[str]:
    """Yield a list's text in pieces: its rows, or the OPEN/CLOSE record for
    one `write_external_lists` wrote to a file."""
    if record := list_file_record(value):
        yield f" {record}\n"
    else:
        yield from data2lines(value)
