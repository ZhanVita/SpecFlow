"""One portable JSON schema per output model.

Providers accept different subsets of JSON Schema. The model-facing schema is
cut down to the part they all accept: objects with every property required and
no extra properties, arrays, strings, numbers, integers, booleans, enums,
nullable unions via anyOf, and descriptions. References are inlined.
Constraints that are dropped here (lengths, ranges, patterns) are still
enforced: every response is validated against the full Pydantic model.
"""

from __future__ import annotations

import hashlib
import json
from typing import Any

from pydantic import BaseModel

KEEP = {"type", "properties", "required", "additionalProperties", "items", "anyOf", "enum", "description"}
UNPORTABLE = {"oneOf", "prefixItems", "patternProperties", "not", "if", "then", "else", "dependentSchemas"}


class SchemaError(ValueError):
    pass


def model_schema(model: type[BaseModel]) -> dict[str, Any]:
    raw = model.model_json_schema(mode="validation")
    defs = raw.get("$defs", {})
    return _clean(raw, defs, stack=())


def _clean(node: Any, defs: dict[str, Any], stack: tuple[str, ...]) -> Any:
    if not isinstance(node, dict):
        return node
    if "$ref" in node:
        name = node["$ref"].rsplit("/", 1)[-1]
        if name in stack:
            raise SchemaError(f"recursive schema through {name} is not portable")
        merged = {**defs[name], **{k: v for k, v in node.items() if k != "$ref"}}
        return _clean(merged, defs, stack + (name,))
    if "allOf" in node and len(node["allOf"]) == 1:
        merged = {**node["allOf"][0], **{k: v for k, v in node.items() if k != "allOf"}}
        return _clean(merged, defs, stack)
    if "const" in node:
        node = {**node, "enum": [node["const"]]}
    bad = UNPORTABLE & node.keys()
    if bad:
        raise SchemaError(f"schema uses {sorted(bad)}, which not every provider accepts")
    extra = node.get("additionalProperties")
    if extra not in (None, False):
        raise SchemaError("open objects (dict fields) are not portable; give the object named fields")
    if "allOf" in node:
        raise SchemaError("allOf with several parts is not portable")

    out: dict[str, Any] = {}
    for key, value in node.items():
        if key not in KEEP:
            continue
        if key == "properties":
            out[key] = {name: _clean(sub, defs, stack) for name, sub in value.items()}
        elif key in ("items",):
            out[key] = _clean(value, defs, stack)
        elif key == "anyOf":
            out[key] = [_clean(sub, defs, stack) for sub in value]
        else:
            out[key] = value
    if "enum" in out and "type" not in out:
        types = {type(v) for v in out["enum"]}
        if types == {str}:
            out["type"] = "string"
    if out.get("type") == "object" or "properties" in out:
        out["type"] = "object"
        out.setdefault("properties", {})
        out["required"] = list(out["properties"])
        out["additionalProperties"] = False
    return out


def schema_fingerprint(schema: dict[str, Any]) -> str:
    return hashlib.sha256(json.dumps(schema, sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:16]
