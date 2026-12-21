"""Corruption helpers on shapes the order fixture doesn't cover."""

from __future__ import annotations

import json
import random

import pytest

from toolchaos.corruption import empty_like, make_malformed, make_wrong


@pytest.mark.parametrize(
    "value",
    [123, 0, True, None, "plain text", [1, 2, 3], [], {}, {"a": [1, {"b": 2.5}]}, 1e-9],
)
@pytest.mark.parametrize("mode", ["truncate", "python_repr", "html_error"])
def test_malformed_never_parses_for_any_shape(value: object, mode: str) -> None:
    payload = json.dumps(value)
    for seed in range(10):
        text, detail = make_malformed(payload, mode, random.Random(seed))
        with pytest.raises(json.JSONDecodeError):
            json.loads(text)
        assert detail


def test_malformed_falls_back_and_says_so() -> None:
    _text, detail = make_malformed("[1, 2]", "python_repr", random.Random(0))
    assert detail == "html_error (fallback from python_repr)"


def test_wrong_data_nested_paths_are_reported() -> None:
    value = {"orders": [{"id": 7, "total": 10.5, "note": "x"}], "count": 1}
    new, detail = make_wrong(value, "perturb", random.Random(3))
    assert new != value
    assert new["orders"][0]["note"] == "x"
    assert detail == "perturbed $.orders[0].id, $.orders[0].total, $.count"


@pytest.mark.parametrize("value", [0, 0.0, 1, 0.1, -5, 3.14159, 1e-9, 10**12])
def test_wrong_data_numbers_always_change(value: float) -> None:
    for seed in range(50):
        new, _ = make_wrong(value, "perturb", random.Random(seed))
        assert new != value
        assert type(new) is type(value)


def test_wrong_data_datetime_keeps_time_part() -> None:
    new, _ = make_wrong("2026-03-01T09:30:00Z", "perturb", random.Random(1))
    assert new != "2026-03-01T09:30:00Z"
    assert new.endswith("T09:30:00Z")


def test_wrong_data_falls_back_to_empty_when_nothing_to_perturb() -> None:
    assert make_wrong({"status": "shipped"}, "perturb", random.Random(0)) == (
        {},
        "empty (nothing to perturb)",
    )
    assert make_wrong([], "empty", random.Random(0))[1].startswith("empty (result was already")


@pytest.mark.parametrize(
    ("value", "empty"), [({"a": 1}, {}), ([1], []), ("text", ""), (5, None), (None, None)]
)
def test_empty_like(value: object, empty: object) -> None:
    assert empty_like(value) == empty
