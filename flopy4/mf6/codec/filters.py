"""Filters shared by both reader and writer."""

from collections.abc import Sequence
from typing import Any, Literal

import numpy as np
import xarray as xr

FieldType = Literal["keyword", "integer", "double", "string", "record", "array", "list"]


def field_type(value: Any) -> FieldType:
    """Get a value's type according to the MF6 specification."""

    if isinstance(value, (bool, np.bool_)):
        return "keyword"
    if isinstance(value, (int, np.integer)):
        return "integer"
    if isinstance(value, float):
        return "double"
    if isinstance(value, str):
        return "string"
    if isinstance(value, tuple):
        return "record"
    if isinstance(value, dict):
        if type_ := value.get("type", None):
            return type_
        return "record"
    if isinstance(value, xr.DataArray):
        return "array"
    if isinstance(value, Sequence):  # a list, or Rows
        return "list"
    raise ValueError(f"Unsupported field type: {type(value)}")
