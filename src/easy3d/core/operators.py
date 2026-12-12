"""Operator registry - every user action is an operator (like bpy.ops).

Menus, hotkeys, the F3 search and add-ons all call operators by id:

    from easy3d.core import operators
    operators.call("object.delete")

Stub operators are registered with ``stub_operator`` and only report
"<Label>: not implemented yet" until a real function replaces them.
"""

import inspect
from dataclasses import dataclass
from typing import Callable, Optional

from . import busy, log
from .stub import not_implemented


@dataclass
class Operator:
    idname: str
    label: str
    fn: Optional[Callable] = None
    description: str = ""
    shortcut: str = ""
    params: Optional[dict] = None   # JSON schema of keyword arguments (also the MCP tool schema)
    destructive: bool = False       # agents must get user approval first (decision #48)
    undo: bool = True               # record an undo step when the scene changed (core/undo.py)
    model: Optional[type] = None    # pydantic model, when the operator declared one (core/params.py)

    @property
    def is_stub(self):
        return self.fn is None


_registry: dict[str, Operator] = {}


def register(idname, label, fn=None, description="", shortcut="", params=None, destructive=False, undo=True):
    """``params`` is a JSON schema dict or a pydantic BaseModel subclass (see core/params.py)."""
    model = None
    if isinstance(params, type):
        from .params import schema_of
        model, params = params, schema_of(params)
    op = Operator(idname, label, fn, description, shortcut, params=params, destructive=destructive, undo=undo,
                  model=model)
    _registry[idname] = op
    return op


def operator(idname, label, description="", shortcut="", params=None, destructive=False, undo=True):
    """Decorator for implemented operators. ``fn(ctx, **kwargs)``.

    ``undo=False`` for operators that manage the undo history themselves (undo, redo, open, new).
    """

    def decorator(fn):
        register(idname, label, fn, description, shortcut, params, destructive, undo)
        return fn

    return decorator


def stub_operator(idname, label, description="", shortcut="", params=None, destructive=False):
    return register(idname, label, None, description, shortcut, params, destructive)


# -- JSON schema helpers for operator params ----------------------------------
def schema(required=(), **props):
    s = {"type": "object", "properties": props}
    if required:
        s["required"] = list(required)
    return s


STRING = {"type": "string"}
NUMBER = {"type": "number"}
INTEGER = {"type": "integer"}
BOOL = {"type": "boolean"}
VEC3 = {"type": "array", "items": {"type": "number"}, "minItems": 3, "maxItems": 3}


def enum(*values, description=""):
    s = {"type": "string", "enum": list(values)}
    if description:
        s["description"] = description
    return s


def described(base, description):
    return {**base, "description": description}


def check_args(op: Operator, args: dict) -> dict:
    """Validate agent-supplied arguments against the operator's parameters (raises
    params.ParamsError with a readable list of problems; returns the converted values).
    Operators whose function takes ``**kwargs`` also accept keys their schema does not list."""
    from .params import validate

    extra = False
    if op.fn is not None:
        try:
            extra = any(p.kind is p.VAR_KEYWORD for p in inspect.signature(op.fn).parameters.values())
        except (TypeError, ValueError):
            extra = True
    return validate(op.model or op.params, args or {}, op.idname.replace(".", "_"), allow_extra=extra)


def get(idname) -> Optional[Operator]:
    return _registry.get(idname)


def all_operators():
    return sorted(_registry.values(), key=lambda o: o.label)


def call(idname, raise_errors=False, **kwargs):
    """Run an operator. User-facing errors (ValueError) are logged, or re-raised
    when ``raise_errors`` is set (the agent API wants the message back)."""
    op = _registry.get(idname)
    if op is None:
        if raise_errors:
            raise ValueError(f"Unknown operator '{idname}'")
        log.error(f"Unknown operator '{idname}'")
        return None
    if op.is_stub:
        not_implemented(op.label)
        return None
    from .context import ctx
    from .undo import stack

    try:
        with busy.task(op.label):
            if not op.undo:
                return op.fn(ctx, **kwargs)
            with stack.group(op.label):   # one undo step; nested operator calls fold into it
                return op.fn(ctx, **kwargs)
    except ValueError as exc:
        if raise_errors:
            raise
        log.error(f"{op.label}: {exc}")
        return None
