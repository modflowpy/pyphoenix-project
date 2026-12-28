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
    """Format the header text following ``BEGIN`` for ``block_name``.

    Uppercases the block keyword while preserving the case of any trailing
    index (such as ``PERIOD 1``) or header record (such as
    ``CONTINUOUS FILEOUT <file>``).
    """
    name, _, header = block_name.partition(" ")
    return f"{name.upper()} {header}".rstrip()


def block_end(block_name: str) -> str:
    """Format the trailer text following ``END`` for ``block_name``.

    Includes a trailing numeric index (such as ``PERIOD 1``) when present, but
    omits non-numeric header records.
    """
    name, _, header = block_name.partition(" ")
    if header and len(header.split()) == 1 and _NUMBER_RE.fullmatch(header):
        return f"{name.upper()} {header}"
    return name.upper()


def array_how(
    value: xr.DataArray, netcdf: bool = False, array_format: "ArrayFormat | None" = None
) -> ArrayHow:
    """Determine how an array should be represented in MF6 input.

    Inspects attributes added by ``annotate_arrays`` and
    ``write_external_arrays`` together with ``array_format``. Unless forced to
    ``"internal"``, uniform arrays use ``CONSTANT`` and layer-uniform 3D arrays
    use ``LAYERED`` with per-layer ``CONSTANT`` records. Lazy arrays skip
    uniformity checks (which would trigger computation) and default to
    ``INTERNAL`` or ``LAYERED`` unless per-layer inspection is requested.
    """
    # Arrays configured for NetCDF output are marked during egress.
    if netcdf and value.attrs.get("netcdf", False):
        return "netcdf"
    # Arrays written to external files are marked by ``write_external_arrays``.
    if "open_close" in value.attrs:
        return "external"
    layered = "nlay" in value.dims
    if "layer_open_close" in value.attrs and layered:
        return "layered mixed"
    lazy = is_lazy(value.data)
    internal = (value.attrs.get("format") or array_format) == "internal"
    as_layers = value.attrs.get("layered") if layered else False
    if as_layers:
        return "layered mixed"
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
    """Return the `` IPRN <n>`` option suffix for ``value`` (or ``layer``), or ``""``."""
    iprn = value.attrs.get("layer_iprn", {}).get(layer) if layer is not None else None
    if iprn is None:
        iprn = value.attrs.get("iprn")
    return "" if iprn is None else f" IPRN {iprn}"


def binary_option(value: xr.DataArray, layer: int | None = None) -> str:
    """Return ``" (BINARY)"`` when ``value`` (or ``layer``) uses a binary external file."""
    if layer is None:
        binary = value.attrs.get("open_close_binary", False)
    else:
        binary = value.attrs.get("layer_open_close_binary", {}).get(layer, False)
    return " (BINARY)" if binary else ""


def layer_is_constant(
    value: xr.DataArray, layer: int, data: NDArray, array_format: "ArrayFormat | None" = None
) -> bool:
    """Return whether ``layer`` of ``value`` should be written as ``CONSTANT``."""
    fmt = value.attrs.get("layer_format", {}).get(layer) or value.attrs.get("format")
    if (fmt or array_format) == "internal":
        return False
    return bool(data.max() == data.min())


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
    """Convert a 1D or 2D array to whitespace-delimited ASCII text.

    A 1D array is formatted on a single line; a 2D array is formatted with one
    line per row. Used when writing array-based input to MF6 input files.

    Parameters
    ----------
    value : NDArray
        Array to convert.
    precision : int or "lossless", optional
        Number of decimal places for float output. If ``"lossless"`` or
        ``None`` (the default), floats are written losslessly.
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
    """Format a scalar as a single MF6 token, quoting strings when necessary.

    Paths are converted to POSIX format. Strings that would not parse as a
    single bare token are wrapped in single quotes, falling back to double
    quotes if the string contains a single quote.
    """
    if isinstance(value, PurePath):
        value = value.as_posix()
    if isinstance(value, str) and value == "":
        # Empty quotes read back as nothing or an error in most MF6 contexts.
        raise ValueError("MF6 can't use an empty string as a value")
    if not isinstance(value, str) or _BARE_WORD.fullmatch(value):
        return str(value)
    if "'" not in value:
        return f"'{value}'"
    if '"' not in value:
        return f'"{value}"'
    raise ValueError(f"MF6 can't represent a value with both quote types: {value!r}")


# Maximum number of array elements formatted per batch
_BATCH = 2**16


def array2text(
    data: Any, precision: "FloatPrecision | None" = None, indent: str = ""
) -> Iterator[str]:
    """Yield formatted ASCII text chunks for an array, ending with a newline.

    Formats one line per row for 2D/3D arrays (layers in sequence) and a single
    line for 0D/1D arrays. Lazy arrays are computed one slab at a time (see
    ``Slabs``), and at most ``_BATCH`` values are formatted at once so
    out-of-memory arrays can be streamed to disk.

    Parameters
    ----------
    data : array-like
        NumPy or chunked lazy array to format.
    precision : int or "lossless", optional
        Number of decimal places for float output, as in ``array2string``.
    indent : str, optional
        Prefix prepended to each line.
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
    """Yield ``(prefix, chunk)`` pairs of up to ``_BATCH`` array values."""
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
    """Yield MF6 input text chunks for an array, including its keyword and control record(s)."""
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
        layers = Slabs(value.data, skip=paths)
        for k in range(len(value)):
            if k in paths:
                yield open_close(paths[k], k)
                continue
            data = layers[k]  # computed for writing regardless of constant check
            if how == "layered constant" or (
                how == "layered mixed" and layer_is_constant(value, k, data, context.array_format)
            ):
                yield f" CONSTANT {array2const(xr.DataArray(data), precision)}\n"
            else:
                yield from internal(data, k)


def list_file_record(value: Sequence) -> str:
    """Return the ``OPEN/CLOSE`` record for an external list, or ``""`` if inline."""
    path = getattr(value, "open_close", None)
    if path is None:
        return ""
    binary = " (BINARY)" if getattr(value, "open_close_binary", False) else ""
    return f"OPEN/CLOSE {quote_if_needed(path)}{binary}"


def data2lines(value: Iterable, inset: str = " ") -> Iterator[str]:
    """Yield formatted ASCII text chunks for list rows, one line per row.

    Rows are batched before joining because per-row rendering inside Jinja
    templates is significantly slower.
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
    """Yield MF6 input text chunks for a list (inline rows or an ``OPEN/CLOSE`` record)."""
    if record := list_file_record(value):
        yield f" {record}\n"
    else:
        yield from data2lines(value)
