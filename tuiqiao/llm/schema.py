"""A small, dependency-free JSON-Schema validator.

Every structured value that crosses a trust boundary is checked with it:

* tool arguments, whichever front-end sent them (the agent loop, MCP, HTTP);
* structured outputs from a model, including the constraints that the API's
  structured-output grammar does not enforce (``minItems`` above 1,
  ``maxItems``, string lengths, numeric ranges);
* tool inputs streamed with ``eager_input_streaming``, which the API no longer
  validates and which the SDK's tolerant parser may have truncated silently.

The supported subset is the one Tuiqiao's own schemas use: ``type`` (a name or
a list of names), ``properties``, ``required``, ``additionalProperties``
(boolean or schema), ``enum``, ``const``, ``items``, ``minItems``,
``maxItems``, ``minLength``, ``maxLength``, ``minimum``, ``maximum``,
``anyOf``/``oneOf`` (both treated as "at least one"), ``allOf`` and local
``$ref`` pointers into ``$defs``.  Unknown keywords are ignored, as the
JSON-Schema specification prescribes.
"""
from __future__ import annotations

from typing import Any, Dict, List, Mapping, Optional

_TYPE_CHECKS = {
    "object": lambda v: isinstance(v, dict),
    "array": lambda v: isinstance(v, list),
    "string": lambda v: isinstance(v, str),
    "integer": lambda v: isinstance(v, int) and not isinstance(v, bool),
    "number": lambda v: isinstance(v, (int, float)) and not isinstance(v, bool),
    "boolean": lambda v: isinstance(v, bool),
    "null": lambda v: v is None,
}

MAX_ERRORS = 20


def _pointer(path: str, key: Any) -> str:
    token = str(key).replace("~", "~0").replace("/", "~1")
    return f"{path}/{token}"


def _resolve(ref: str, root: Mapping[str, Any]) -> Optional[Mapping[str, Any]]:
    if not ref.startswith("#/"):
        return None
    node: Any = root
    for part in ref[2:].split("/"):
        part = part.replace("~1", "/").replace("~0", "~")
        if not isinstance(node, Mapping) or part not in node:
            return None
        node = node[part]
    return node if isinstance(node, Mapping) else None


def _check(value: Any, schema: Mapping[str, Any], root: Mapping[str, Any], path: str,
           errors: List[str], depth: int) -> None:
    if len(errors) >= MAX_ERRORS:
        return
    if depth > 64:
        errors.append(f"{path or '/'}: schema nesting too deep")
        return
    where = path or "/"

    ref = schema.get("$ref")
    if isinstance(ref, str):
        target = _resolve(ref, root)
        if target is None:
            errors.append(f"{where}: unresolvable $ref {ref}")
            return
        _check(value, target, root, path, errors, depth + 1)

    for sub in schema.get("allOf") or ():
        _check(value, sub, root, path, errors, depth + 1)

    variants = schema.get("anyOf") or schema.get("oneOf")
    if variants and all(validate(value, v, root=root, _path=path, _depth=depth + 1)
                        for v in variants):
        errors.append(f"{where}: matches none of the allowed alternatives")
        return

    if "const" in schema and value != schema["const"]:
        errors.append(f"{where}: must equal {schema['const']!r}")
        return
    enum = schema.get("enum")
    if isinstance(enum, list) and value not in enum:
        shown = ", ".join(repr(e) for e in enum[:12])
        errors.append(f"{where}: {value!r} is not one of [{shown}{', …' if len(enum) > 12 else ''}]")
        return

    declared = schema.get("type")
    if declared is not None:
        names = declared if isinstance(declared, list) else [declared]
        if not any(_TYPE_CHECKS.get(n, lambda _v: True)(value) for n in names):
            errors.append(f"{where}: expected {' or '.join(map(str, names))}, got {type(value).__name__}")
            return

    if isinstance(value, dict):
        props = schema.get("properties") or {}
        for key in schema.get("required") or ():
            if key not in value:
                errors.append(f"{_pointer(path, key)}: required property missing")
        extra = schema.get("additionalProperties", True)
        for key, item in value.items():
            if key in props:
                _check(item, props[key], root, _pointer(path, key), errors, depth + 1)
            elif extra is False:
                errors.append(f"{_pointer(path, key)}: unexpected property")
            elif isinstance(extra, Mapping):
                _check(item, extra, root, _pointer(path, key), errors, depth + 1)
    elif isinstance(value, list):
        lo, hi = schema.get("minItems"), schema.get("maxItems")
        if isinstance(lo, int) and len(value) < lo:
            errors.append(f"{where}: needs at least {lo} item(s), got {len(value)}")
        if isinstance(hi, int) and len(value) > hi:
            errors.append(f"{where}: allows at most {hi} item(s), got {len(value)}")
        items = schema.get("items")
        if isinstance(items, Mapping):
            for i, item in enumerate(value):
                _check(item, items, root, _pointer(path, i), errors, depth + 1)
    elif isinstance(value, str):
        lo, hi = schema.get("minLength"), schema.get("maxLength")
        if isinstance(lo, int) and len(value) < lo:
            errors.append(f"{where}: needs at least {lo} character(s)")
        if isinstance(hi, int) and len(value) > hi:
            errors.append(f"{where}: allows at most {hi} character(s), got {len(value)}")
    elif isinstance(value, (int, float)) and not isinstance(value, bool):
        lo, hi = schema.get("minimum"), schema.get("maximum")
        if isinstance(lo, (int, float)) and value < lo:
            errors.append(f"{where}: must be ≥ {lo}")
        if isinstance(hi, (int, float)) and value > hi:
            errors.append(f"{where}: must be ≤ {hi}")


def validate(value: Any, schema: Mapping[str, Any], *, root: Optional[Mapping[str, Any]] = None,
             _path: str = "", _depth: int = 0) -> List[str]:
    """Return a list of human-readable problems; an empty list means valid."""
    errors: List[str] = []
    _check(value, schema, root if root is not None else schema, _path, errors, _depth)
    return errors


def object_schema(properties: Dict[str, Any], required: Optional[List[str]] = None,
                  description: str = "") -> Dict[str, Any]:
    """Build a closed object schema (``additionalProperties: false``).

    Structured outputs and strict tools require every object to be closed, so
    all of Tuiqiao's schemas are built with this helper.
    """
    out: Dict[str, Any] = {
        "type": "object",
        "properties": properties,
        "required": list(properties) if required is None else list(required),
        "additionalProperties": False,
    }
    if description:
        out["description"] = description
    return out


_API_STRING_FORMATS = frozenset({"date-time", "time", "date", "duration", "email", "hostname",
                                 "uri", "ipv4", "ipv6", "uuid"})


def api_schema(schema: Mapping[str, Any]) -> Dict[str, Any]:
    """Normalise a schema to the subset accepted by structured outputs and strict tools.

    Mirrors the Anthropic SDK's ``transform_schema`` (used instead whenever
    the SDK is installed): objects are closed, ``oneOf`` becomes ``anyOf``,
    and unsupported constraints (``minLength``, ``maximum``, ``maxItems``,
    ``minItems`` above 1, …) move into the description, where the model can
    still read them.  :func:`validate` re-checks them on the answer.
    """
    src = dict(schema)
    out: Dict[str, Any] = {}
    defs = src.pop("$defs", None)
    if isinstance(defs, Mapping):
        out["$defs"] = {k: api_schema(v) for k, v in defs.items()}
    ref = src.pop("$ref", None)
    if ref is not None:
        out["$ref"] = ref
        if "description" in src:
            out["description"] = src["description"]
        return out
    declared = src.pop("type", None)
    any_of, one_of, all_of = src.pop("anyOf", None), src.pop("oneOf", None), src.pop("allOf", None)
    literal = False
    enum = src.get("enum")
    if isinstance(enum, list) and enum and all(e is None or isinstance(e, (str, int, float, bool))
                                                for e in enum):
        out["enum"] = list(src.pop("enum"))
        literal = True
    if "const" in src and (src["const"] is None or isinstance(src["const"], (str, int, float, bool))):
        out["const"] = src.pop("const")
        literal = True
    if literal:
        declared = None
    if isinstance(any_of, list):
        out["anyOf"] = [api_schema(v) for v in any_of]
    elif isinstance(one_of, list):
        out["anyOf"] = [api_schema(v) for v in one_of]
    elif isinstance(all_of, list):
        out["allOf"] = [api_schema(v) for v in all_of]
    elif not literal:
        if declared is None:
            raise ValueError("schema needs a type, anyOf/oneOf/allOf, const or enum")
        out["type"] = declared
    for key in ("description", "title"):
        if key in src:
            out[key] = src.pop(key)
    if declared == "object":
        out["properties"] = {k: api_schema(v) for k, v in (src.pop("properties", None) or {}).items()}
        src.pop("additionalProperties", None)
        out["additionalProperties"] = False
        if "required" in src:
            out["required"] = list(src.pop("required"))
    elif declared == "string":
        fmt = src.pop("format", None)
        if fmt in _API_STRING_FORMATS:
            out["format"] = fmt
        elif fmt:
            src["format"] = fmt
    elif declared == "array":
        if "items" in src:
            out["items"] = api_schema(src.pop("items"))
        lo = src.pop("minItems", None)
        if lo in (0, 1):
            out["minItems"] = lo
        elif lo is not None:
            src["minItems"] = lo
    if src:
        note = "{" + ", ".join(f"{k}: {v}" for k, v in src.items()) + "}"
        out["description"] = (out["description"] + "\n\n" + note) if "description" in out else note
    return out
