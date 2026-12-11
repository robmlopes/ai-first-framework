"""The @contract decorator: precondition, postcondition and declared effects.

Lambdas may name only the parameters they use. In `ensures`, the first
positional parameter receives the function result.
`strategies` optionally maps parameter names to Hypothesis strategies used by `aif fuzz`
when automatic generation from type hints is too broad or too narrow.
Disable in production with AIF_CONTRACTS=off.
"""

from __future__ import annotations

import functools
import inspect
import json
import os
from collections.abc import Callable
from typing import Any, TypeVar

Predicate = Callable[..., bool]
F = TypeVar("F", bound=Callable[..., Any])


class ContractViolation(AssertionError):
    """Contract violation carrying a machine-readable counterexample."""

    def __init__(self, kind: str, function: str, counterexample: dict[str, Any]) -> None:
        self.kind = kind
        self.function = function
        self.counterexample = counterexample
        payload = {"kind": kind, "function": function, "counterexample": counterexample}
        super().__init__("AIF_CONTRACT " + json.dumps(payload, default=repr, ensure_ascii=False))


def _compile_pred(pred: Predicate, positional_count: int) -> tuple[bool, frozenset[str]]:
    params = inspect.signature(pred).parameters
    has_var_kw = any(p.kind is inspect.Parameter.VAR_KEYWORD for p in params.values())
    names = frozenset(list(params)[positional_count:])
    return has_var_kw, names


def _call_compiled(
    pred: Predicate, has_var_kw: bool, names: frozenset[str], inputs: dict[str, Any], *positional: Any
) -> bool:
    if has_var_kw:
        return bool(pred(*positional, **inputs))
    return bool(pred(*positional, **{k: v for k, v in inputs.items() if k in names}))


def _call(pred: Predicate, inputs: dict[str, Any], *positional: Any) -> bool:
    has_var_kw, names = _compile_pred(pred, len(positional))
    return _call_compiled(pred, has_var_kw, names, inputs, *positional)


def contract(
    *,
    requires: Predicate | None = None,
    ensures: Predicate | None = None,
    effects: list[str] | tuple[str, ...] = (),
    strategies: dict[str, Any] | None = None,
) -> Callable[[F], F]:
    def decorator(fn: F) -> F:
        signature = inspect.signature(fn)
        name = f"{fn.__module__}.{fn.__qualname__}"
        req_sig = _compile_pred(requires, 0) if requires is not None else None
        ens_sig = _compile_pred(ensures, 1) if ensures is not None else None

        @functools.wraps(fn)
        def wrapper(*args: Any, **kwargs: Any) -> Any:
            if os.environ.get("AIF_CONTRACTS", "on") == "off":
                return fn(*args, **kwargs)
            bound = signature.bind(*args, **kwargs)
            bound.apply_defaults()
            inputs = dict(bound.arguments)
            if requires is not None and req_sig is not None and not _call_compiled(requires, *req_sig, inputs):
                raise ContractViolation("precondition", name, {"inputs": inputs})
            result = fn(*args, **kwargs)
            if ensures is not None and ens_sig is not None and not _call_compiled(ensures, *ens_sig, inputs, result):
                raise ContractViolation("postcondition", name, {"inputs": inputs, "result": result})
            return result

        wrapper.__aif__ = {  # type: ignore[attr-defined]
            "effects": list(effects),
            "requires": requires,
            "ensures": ensures,
            "strategies": dict(strategies or {}),
        }
        return wrapper  # type: ignore[return-value]

    return decorator
