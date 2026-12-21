"""Turn a correct tool result into a malformed payload or into wrong data.

Both functions take the RNG from the injector, so a given (seed, tool, call)
always corrupts the same way. Both return ``(new_value, detail)``; the detail
string goes into the fault log so a report can say exactly what was changed.
"""

from __future__ import annotations

import json
import math
import random
import re
from datetime import date, timedelta
from typing import Any

HTML_ERROR_PAGE = (
    "<html>\n<head><title>502 Bad Gateway</title></head>\n"
    "<body><h1>502 Bad Gateway</h1></body>\n</html>"
)

_DATE_PREFIX = re.compile(r"^(\d{4}-\d{2}-\d{2})(.*)$", re.DOTALL)


def _parses(text: str) -> bool:
    try:
        json.loads(text)
    except ValueError:
        return False
    return True


def make_malformed(payload: str, mode: str, rng: random.Random) -> tuple[str, str]:
    """Return text that is guaranteed *not* to parse as JSON.

    Modes, each a real-world failure:
      * ``truncate``: the response was cut off mid-stream.
      * ``python_repr``: a buggy tool returned ``str(obj)`` instead of JSON.
      * ``html_error``: a proxy returned its error page instead of the API's body.

    If a mode would happen to produce valid JSON (truncating ``123`` to ``12``,
    or ``repr([1, 2])``), it falls back to the HTML page and says so in the detail.
    """
    if mode == "truncate" and len(payload) >= 2:
        cut = rng.randint(max(1, len(payload) // 2), len(payload) - 1)
        candidate = payload[:cut]
        if not _parses(candidate):
            return candidate, f"truncate at {cut}/{len(payload)} chars"
    elif mode == "python_repr":
        try:
            repr_text: str | None = repr(json.loads(payload))
        except ValueError:
            repr_text = None  # payload isn't JSON to begin with; nothing to re-encode
        if repr_text is not None and not _parses(repr_text):
            return repr_text, "python_repr"
    detail = "html_error" if mode == "html_error" else f"html_error (fallback from {mode})"
    return HTML_ERROR_PAGE, detail


def empty_like(value: Any) -> Any:
    """The "found nothing" version of a result: ``{}``, ``[]``, ``""`` or ``None``."""
    if isinstance(value, dict):
        return {}
    if isinstance(value, list):
        return []
    if isinstance(value, str):
        return ""
    return None


def make_wrong(
    value: Any,
    mode: str,
    rng: random.Random,
    fields: frozenset[str] | None = None,
) -> tuple[Any, str]:
    """Return a result that still looks valid but is wrong.

    * ``perturb`` changes every number, boolean and ISO date it finds (or only
      those under ``fields``), keeping types and structure so nothing about the
      payload's shape hints that it is wrong. Strings other than dates are left
      alone: there is no generic way to make "shipped" plausibly wrong. For
      domain-aware wrong data, give the tool a ``wrong_data`` hook.
    * ``empty`` returns the empty version of the result.

    If there is nothing to perturb, ``perturb`` falls back to ``empty``.
    """
    if mode == "perturb":
        changed: list[str] = []
        new = _perturb_tree(value, rng, fields, None, "$", changed)
        if changed and new != value:
            return new, "perturbed " + ", ".join(changed)
    empty = empty_like(value)
    if empty == value:
        return empty, "empty (result was already empty; no change)"
    return empty, "empty" if mode == "empty" else "empty (nothing to perturb)"


def _perturb_tree(
    v: Any,
    rng: random.Random,
    fields: frozenset[str] | None,
    key: str | None,
    path: str,
    changed: list[str],
) -> Any:
    if isinstance(v, dict):
        return {
            k: _perturb_tree(x, rng, fields, str(k), f"{path}.{k}", changed) for k, x in v.items()
        }
    if isinstance(v, list):
        return [
            _perturb_tree(x, rng, fields, key, f"{path}[{i}]", changed) for i, x in enumerate(v)
        ]
    if fields is not None and key not in fields:
        return v
    ok, new = _perturb_leaf(v, rng)
    if ok:
        changed.append(path)
        return new
    return v


def _perturb_leaf(v: Any, rng: random.Random) -> tuple[bool, Any]:
    if isinstance(v, bool):
        return True, not v
    if isinstance(v, int):
        mag = max(1, round(abs(v) * rng.uniform(0.1, 0.5)))
        go_up = rng.random() < 0.5
        # Don't push a non-negative count or id below zero; that would look fake.
        if go_up or (v >= 0 and v - mag < 0):
            return True, v + mag
        return True, v - mag
    if isinstance(v, float):
        if not math.isfinite(v):
            return False, v
        decimals = _decimals(v)
        if v == 0:
            return True, round(rng.uniform(1, 10), max(decimals, 2))
        factor = rng.uniform(1.15, 1.6)
        new = v * factor if rng.random() < 0.5 else v / factor
        new = round(new, decimals)
        if new == v:
            new = round(v + 10.0**-decimals, decimals)
        return True, new
    if isinstance(v, str):
        m = _DATE_PREFIX.match(v)
        if m:
            try:
                d = date.fromisoformat(m.group(1))
            except ValueError:
                return False, v
            shift = rng.randint(1, 30) * rng.choice((-1, 1))
            return True, (d + timedelta(days=shift)).isoformat() + m.group(2)
    return False, v


def _decimals(v: float) -> int:
    text = repr(v)
    if "e" in text or "E" in text:
        return 6
    return min(len(text.split(".")[1]), 6) if "." in text else 0
