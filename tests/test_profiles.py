"""Profile parsing and validation: profiles come from YAML, so typos must fail loudly."""

from __future__ import annotations

from typing import Any

import pytest

from toolchaos import FaultProfile, FaultSpec, FaultType, ProfileError


def test_from_dict_parses_every_option() -> None:
    profile = FaultProfile.from_dict(
        {
            "name": "flaky-orders",
            "description": "500s and slow responses on the order API",
            "faults": [
                {"type": "error", "rate": 0.2, "mode": "http_500", "tools": ["lookup_order"]},
                {"type": "latency", "rate": 0.5, "delay_s": 2},
                {"type": "wrong_data", "rate": 0.1, "fields": ["total"], "max_injections": 1},
            ],
        }
    )
    err, lat, wrong = profile.faults
    assert err.type is FaultType.ERROR and err.tools == frozenset({"lookup_order"})
    assert lat.delay_s == (2.0, 2.0)
    assert wrong.fields == frozenset({"total"}) and wrong.max_injections == 1
    assert profile.fault_types == {FaultType.ERROR, FaultType.LATENCY, FaultType.WRONG_DATA}


def test_round_trip() -> None:
    data = {
        "name": "p",
        "faults": [
            {"type": "latency", "rate": 0.5, "delay_s": [1.0, 4.0]},
            {"type": "malformed", "rate": 1.0, "mode": "truncate"},
        ],
    }
    assert FaultProfile.from_dict(data).to_dict() == data


def test_single_and_none_helpers() -> None:
    assert FaultProfile.none().faults == ()
    assert FaultProfile.single(FaultType.ERROR, mode="http_429").name == "error:http_429"
    assert FaultProfile.single(FaultType.TIMEOUT, rate=0.5).name == "timeout"


@pytest.mark.parametrize(
    ("fault", "message"),
    [
        ({"type": "explode", "rate": 1}, "unknown fault type 'explode'"),
        ({"type": "error", "rate": 1.5}, "between 0 and 1"),
        ({"type": "error", "rate": "high"}, "rate must be a number"),
        ({"type": "error", "rate": True}, "rate must be a number"),
        ({"type": "error"}, "missing required key 'rate'"),
        ({"type": "error", "rat": 0.5, "rate": 1}, "unknown fault key"),
        ({"type": "error", "rate": 1, "mode": "truncate"}, "error fault takes one of"),
        ({"type": "timeout", "rate": 1, "mode": "x"}, "timeout fault takes no mode"),
        ({"type": "latency", "rate": 1, "delay_s": [3, 1]}, "0 <= min <= max"),
        ({"type": "latency", "rate": 1, "delay_s": "slow"}, "delay_s must be"),
        ({"type": "error", "rate": 1, "fields": ["x"]}, "only applies to wrong_data"),
        ({"type": "error", "rate": 1, "tools": "lookup_order"}, "list of strings"),
        ({"type": "error", "rate": 1, "max_injections": -1}, "max_injections"),
    ],
)
def test_invalid_specs_are_rejected(fault: dict[str, Any], message: str) -> None:
    with pytest.raises(ProfileError, match=message):
        FaultProfile.from_dict({"name": "bad", "faults": [fault]})


def test_profile_errors_name_the_profile() -> None:
    with pytest.raises(ProfileError, match="profile 'bad'"):
        FaultProfile.from_dict({"name": "bad", "faults": [{"type": "nope", "rate": 1}]})


@pytest.mark.parametrize(
    "data",
    [{"faults": []}, {"name": ""}, {"name": "x", "faults": "error"}, {"name": "x", "extra": 1}],
)
def test_invalid_profiles_are_rejected(data: dict[str, Any]) -> None:
    with pytest.raises(ProfileError):
        FaultProfile.from_dict(data)


def test_programmatic_spec_is_validated_too() -> None:
    with pytest.raises(ProfileError):
        FaultSpec(FaultType.ERROR, rate=2.0)
    with pytest.raises(ProfileError):
        FaultSpec("error", rate=1.0)  # type: ignore[arg-type]
