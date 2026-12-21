"""Infer a tool's JSON input schema from its Python signature.

    def check_stock(sku: str, warehouse: str = "any") -> dict: ...
    ->  {"type": "object",
         "properties": {"sku": {"type": "string"}, "warehouse": {"type": "string"}},
         "required": ["sku"], "additionalProperties": False}

Only simple annotations are mapped. If any parameter's type can't be mapped,
the schema leaves ``additionalProperties`` open, so the tool is sent without
``strict`` rather than with a schema that lies.
"""

from __future__ import annotations

import inspect
import typing
from collections.abc import Callable
from typing import Any

_JSON_TYPES: dict[Any, str] = {
    str: "string",
    int: "integer",
    float: "number",
    bool: "boolean",
    list: "array",
    dict: "object",
}


def schema_from_signature(fn: Callable[..., Any]) -> dict[str, Any]:
    try:
        hints = typing.get_type_hints(fn)
    except Exception:  # unresolvable forward references: fall back to no hints
        hints = {}
    properties: dict[str, Any] = {}
    required: list[str] = []
    all_typed = True
    for name, param in inspect.signature(fn).parameters.items():
        if param.kind in (param.VAR_POSITIONAL, param.VAR_KEYWORD):
            continue
        json_type = _JSON_TYPES.get(typing.get_origin(hints.get(name)) or hints.get(name))
        if json_type is None:
            all_typed = False
            properties[name] = {}
        else:
            properties[name] = {"type": json_type}
        if param.default is param.empty:
            required.append(name)
    schema: dict[str, Any] = {"type": "object", "properties": properties, "required": required}
    if all_typed:
        schema["additionalProperties"] = False
    return schema
