"""The worker's settings (#516; ADR-0010 as amended): timeouts, retries, concurrency, budgets and
the preflight limits. A family's module holds the defaults (`DEFAULTS`), and a deployment
overrides single values with KP_CANONICALIZATION_SETTINGS, a JSON object of the same shape holding
only the keys it changes. They are no part of a Processing Profile and enter no reuse key."""

import json
from typing import Any

from kp_canonicalization.profile import family_code

ENV = "KP_CANONICALIZATION_SETTINGS"


class SettingsError(ValueError):
    pass


def load_settings(family: str, raw: str | None = None) -> dict[str, Any]:
    """`family`'s DEFAULTS with the overrides of `raw` (the variable's value; None or "" for
    none), as a new dict. Raises SettingsError, naming the variable and the dotted key, when
    `raw` is not a JSON object, names a key DEFAULTS does not have, or gives a value that is not
    a number: a mistyped limit must stop the worker, not be ignored."""
    try:
        overrides = json.loads(raw) if raw else {}
    except ValueError as exc:
        raise SettingsError(f"{ENV}: the value is not JSON: {exc}") from exc
    return _merged(family_code(family).DEFAULTS, overrides, "")


def _merged(defaults: dict[str, Any], overrides: Any, at: str) -> dict[str, Any]:
    if not isinstance(overrides, dict):
        raise SettingsError(f"{ENV}: {at.rstrip('.') or 'the value'} is not an object")
    for key in overrides:
        if key not in defaults:
            raise SettingsError(f"{ENV}: unknown key {at}{key}")
    merged: dict[str, Any] = {}
    for key, default in defaults.items():
        if isinstance(default, dict):
            merged[key] = _merged(default, overrides.get(key, {}), f"{at}{key}.")
        elif key not in overrides:
            merged[key] = default
        elif type(overrides[key]) not in (int, float):
            raise SettingsError(f"{ENV}: {at}{key} is not a number")
        else:
            merged[key] = overrides[key]
    return merged
