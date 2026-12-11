"""Typed operator parameters (pydantic).

Every operator's keyword arguments are described by a JSON schema (``Operator.params``),
which is also its MCP tool schema. This module turns that schema into a pydantic model so
agent calls are checked before the operator runs, and a bad call comes back as a short,
fixable message ("height: must be >= 0.5") instead of a Python traceback.

An operator may also declare its parameters as a pydantic model directly:

    class Params(BaseModel):
        height: float = Field(1.75, ge=0.5, le=2.5, description="Height in metres")

    @operator("human.make", "Make Human", params=Params)
    def make(ctx, height=1.75): ...

``operators.register`` stores the JSON schema from ``Params.model_json_schema()`` and keeps
the model for validation.
"""

from typing import Any, Literal, Optional, Union

from pydantic import ConfigDict, Field, ValidationError, create_model

_BASIC = {"string": str, "number": float, "integer": int, "boolean": bool, "null": type(None)}
_cache: dict[tuple, tuple[dict, type]] = {}


class ParamsError(ValueError):
    """Arguments that do not match an operator's schema; the message lists every problem."""


def _type(s, name):
    """The Python type for one JSON-schema property."""
    if not isinstance(s, dict) or not s:
        return Any
    if "enum" in s:
        return Literal[tuple(s["enum"])]
    for key in ("anyOf", "oneOf"):
        if isinstance(s.get(key), list):
            return Union[tuple(_type(x, name) for x in s[key])]
    t = s.get("type")
    if isinstance(t, list):
        return Union[tuple(_type({**s, "type": x}, name) for x in t)]
    if t == "array":
        item = _type(s.get("items"), name + "_item")
        return list[item]
    if t == "object":
        if s.get("properties"):
            return model_from_schema(s, name.title().replace("_", ""))
        extra = s.get("additionalProperties")
        return dict[str, _type(extra, name + "_value") if isinstance(extra, dict) else Any]
    return _BASIC.get(t, Any)


def _field(s, required):
    kw = {}
    if isinstance(s, dict):
        if s.get("description"):
            kw["description"] = s["description"]
        if "minimum" in s:
            kw["ge"] = s["minimum"]
        if "maximum" in s:
            kw["le"] = s["maximum"]
        if "exclusiveMinimum" in s:
            kw["gt"] = s["exclusiveMinimum"]
        if "exclusiveMaximum" in s:
            kw["lt"] = s["exclusiveMaximum"]
        if s.get("type") == "array":
            if "minItems" in s:
                kw["min_length"] = s["minItems"]
            if "maxItems" in s:
                kw["max_length"] = s["maxItems"]
    if required:
        return Field(..., **kw)
    return Field(None, **kw)


def model_from_schema(schema: dict, name: str = "Params", allow_extra: bool = False) -> type:
    """A pydantic model for an object schema. Unknown keys are rejected; ints are accepted
    for numbers, but strings are not silently turned into numbers or booleans."""
    hit = _cache.get((id(schema), allow_extra))
    if hit and hit[0] is schema:
        return hit[1]
    required = set(schema.get("required") or ())
    fields = {}
    for key, prop in (schema.get("properties") or {}).items():
        t = _type(prop, key)
        if key not in required:
            t = Optional[t]
        fields[key] = (t, _field(prop, key in required))
    extra = "allow" if allow_extra or schema.get("additionalProperties") not in (None, False) else "forbid"
    model = create_model(name, __config__=ConfigDict(extra=extra, strict=False, coerce_numbers_to_str=False),
                         **fields)
    _cache[(id(schema), allow_extra)] = (schema, model)
    return model


def _where(loc):
    return ".".join(str(p) for p in loc if not isinstance(p, str) or not p.startswith(("function-", "literal")))


def _describe(err):
    loc, kind, msg = _where(err["loc"]), err["type"], err["msg"]
    if kind == "extra_forbidden":
        return f"{loc}: unknown parameter"
    if kind == "missing":
        return f"{loc}: required"
    return f"{loc}: {msg[0].lower() + msg[1:]}" if loc else msg


def validate(schema_or_model, args: dict, tool: str = "", allow_extra: bool = False) -> dict:
    """Check ``args`` against an operator's parameters and return them with JSON values
    converted to the declared types ("2" -> 2.0 for a number). Only the keys the caller gave
    are returned, so the operator still applies its own defaults. Raises ParamsError
    listing every problem."""
    if not schema_or_model:
        if args and not allow_extra:
            raise ParamsError(f"{tool or 'This tool'} takes no parameters (got {', '.join(sorted(args))}).")
        return args
    model = (schema_or_model if isinstance(schema_or_model, type)
             else model_from_schema(schema_or_model, allow_extra=allow_extra))
    try:
        checked = model.model_validate(args)
    except ValidationError as exc:
        # several union branches report the same field; keep the first message per field
        seen, lines = set(), []
        for err in exc.errors():
            key = (_where(err["loc"][:1]), err["type"] == "extra_forbidden")
            if key in seen:
                continue
            seen.add(key)
            lines.append(_describe(err))
        known = ", ".join((model.model_fields or {}).keys()) or "none"
        raise ParamsError(f"Invalid arguments for {tool or 'this tool'}: " + "; ".join(lines)
                          + f". Parameters: {known}.") from None
    return checked.model_dump(exclude_unset=True)


def schema_of(model) -> dict:
    """JSON schema (MCP tool inputSchema) for a pydantic params model, without $defs indirection."""
    s = model.model_json_schema()
    defs = s.pop("$defs", {})

    def inline(node):
        if isinstance(node, dict):
            ref = node.get("$ref")
            if ref and ref.startswith("#/$defs/"):
                return inline(defs[ref.split("/")[-1]])
            return {k: inline(v) for k, v in node.items() if k != "title"}
        if isinstance(node, list):
            return [inline(v) for v in node]
        return node

    return inline(s)
