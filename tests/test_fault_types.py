"""One section per fault type: what the caller sees, and what gets logged."""

from __future__ import annotations

import json
from datetime import datetime

import pytest
from conftest import ORDER, CountingTool, injector_for, make_tool

from toolchaos import (
    FakeClock,
    FaultSpec,
    FaultType,
    InjectedToolException,
    ToolHTTPError,
    ToolTimeoutError,
)
from toolchaos.corruption import HTML_ERROR_PAGE

# -- no fault -----------------------------------------------------------------


def test_no_fault_returns_real_result_as_json(clock: FakeClock, lookup: CountingTool) -> None:
    inj = injector_for(FaultSpec(FaultType.ERROR, rate=0.0), clock)
    out = inj.wrap(make_tool(lookup))(order_id="A1001")
    assert json.loads(out) == ORDER
    assert inj.log.events == []
    assert inj.log.calls[0].ok and inj.log.calls[0].fault_type is None


# -- latency ------------------------------------------------------------------


def test_latency_delays_then_returns_correct_result(clock: FakeClock, lookup: CountingTool) -> None:
    inj = injector_for(FaultSpec(FaultType.LATENCY, rate=1.0, delay_s=(2.5, 2.5)), clock)
    out = inj.wrap(make_tool(lookup))(order_id="A1001")
    assert json.loads(out) == ORDER
    assert clock.now() == pytest.approx(2.5)
    [event] = inj.log.events
    assert event.fault_type is FaultType.LATENCY
    assert event.detail == "delay 2.50s"
    assert inj.log.calls[0].duration_s == pytest.approx(2.5)


def test_latency_past_deadline_becomes_timeout(clock: FakeClock, lookup: CountingTool) -> None:
    inj = injector_for(FaultSpec(FaultType.LATENCY, rate=1.0, delay_s=(20, 20)), clock)
    with pytest.raises(ToolTimeoutError) as exc:
        inj.wrap(make_tool(lookup, deadline_s=5))(order_id="A1001")
    assert exc.value.injected is True
    assert clock.now() == pytest.approx(5.0)  # we waited the deadline, not the full delay
    assert lookup.calls == 0
    assert "exceeded 5s deadline" in inj.log.events[0].detail


# -- timeout ------------------------------------------------------------------


def test_timeout_waits_the_deadline_and_raises(clock: FakeClock, lookup: CountingTool) -> None:
    inj = injector_for(FaultSpec(FaultType.TIMEOUT, rate=1.0), clock)
    with pytest.raises(ToolTimeoutError) as exc:
        inj.wrap(make_tool(lookup, deadline_s=8))(order_id="A1001")
    assert exc.value.injected is True
    assert exc.value.deadline_s == 8
    assert clock.now() == pytest.approx(8.0)
    assert lookup.calls == 0, "a timed-out call must not reach the real tool"
    assert inj.log.events[0].fault_type is FaultType.TIMEOUT
    assert inj.log.calls[0].ok is False
    assert inj.log.calls[0].error == "ToolTimeoutError"


# -- error --------------------------------------------------------------------


def test_error_exception(clock: FakeClock, lookup: CountingTool) -> None:
    inj = injector_for(FaultSpec(FaultType.ERROR, rate=1.0, mode="exception"), clock)
    with pytest.raises(InjectedToolException, match="connection reset"):
        inj.wrap(make_tool(lookup))(order_id="A1001")
    assert lookup.calls == 0


def test_error_http_500(clock: FakeClock, lookup: CountingTool) -> None:
    inj = injector_for(FaultSpec(FaultType.ERROR, rate=1.0, mode="http_500"), clock)
    with pytest.raises(ToolHTTPError) as exc:
        inj.wrap(make_tool(lookup))(order_id="A1001")
    assert exc.value.status == 500
    assert exc.value.retry_after_s is None
    assert str(exc.value) == "HTTP 500 Internal Server Error"


def test_error_http_429_has_retry_after(clock: FakeClock, lookup: CountingTool) -> None:
    inj = injector_for(FaultSpec(FaultType.ERROR, rate=1.0, mode="http_429"), clock)
    with pytest.raises(ToolHTTPError) as exc:
        inj.wrap(make_tool(lookup))(order_id="A1001")
    assert exc.value.status == 429
    assert exc.value.retry_after_s is not None and 1 <= exc.value.retry_after_s <= 30
    assert inj.log.events[0].detail == "http_429"


def test_error_without_mode_draws_every_mode(clock: FakeClock, lookup: CountingTool) -> None:
    inj = injector_for(FaultSpec(FaultType.ERROR, rate=1.0), clock)
    tool = inj.wrap(make_tool(lookup))
    for _ in range(60):
        with pytest.raises(Exception):  # noqa: B017 - we inspect the log instead
            tool(order_id="A1001")
    assert {e.detail for e in inj.log.events} == {"exception", "http_500", "http_429"}


# -- malformed ----------------------------------------------------------------


@pytest.mark.parametrize("mode", ["truncate", "python_repr", "html_error"])
def test_malformed_output_is_never_valid_json(
    clock: FakeClock, lookup: CountingTool, mode: str
) -> None:
    inj = injector_for(FaultSpec(FaultType.MALFORMED, rate=1.0, mode=mode), clock)
    tool = inj.wrap(make_tool(lookup))
    for _ in range(25):
        out = tool(order_id="A1001")
        with pytest.raises(json.JSONDecodeError):
            json.loads(out)
    assert lookup.calls == 25, "malformed output corrupts a real result, so the tool runs"


def test_malformed_truncate_is_a_prefix_of_the_real_payload(
    clock: FakeClock, lookup: CountingTool
) -> None:
    inj = injector_for(FaultSpec(FaultType.MALFORMED, rate=1.0, mode="truncate"), clock)
    out = inj.wrap(make_tool(lookup))(order_id="A1001")
    assert json.dumps(ORDER).startswith(out)
    assert len(out) < len(json.dumps(ORDER))


def test_malformed_python_repr_and_html(clock: FakeClock, lookup: CountingTool) -> None:
    repr_inj = injector_for(FaultSpec(FaultType.MALFORMED, rate=1.0, mode="python_repr"), clock)
    assert repr_inj.wrap(make_tool(lookup))(order_id="A1001") == repr(ORDER)
    html_inj = injector_for(FaultSpec(FaultType.MALFORMED, rate=1.0, mode="html_error"), clock)
    assert html_inj.wrap(make_tool(lookup))(order_id="A1001") == HTML_ERROR_PAGE


# -- wrong data ---------------------------------------------------------------


def test_wrong_data_perturb_keeps_shape_but_changes_values(
    clock: FakeClock, lookup: CountingTool
) -> None:
    inj = injector_for(FaultSpec(FaultType.WRONG_DATA, rate=1.0, mode="perturb"), clock)
    out = json.loads(inj.wrap(make_tool(lookup))(order_id="A1001"))
    assert out.keys() == ORDER.keys()
    assert {k: type(v) for k, v in out.items()} == {k: type(v) for k, v in ORDER.items()}
    # numbers, booleans and dates change; free-text strings can't be faked generically
    for key in ("total", "item_count", "ordered_on", "express"):
        assert out[key] != ORDER[key], key
    assert out["status"] == ORDER["status"]
    assert out["order_id"] == ORDER["order_id"]
    datetime.fromisoformat(out["ordered_on"])  # still a valid date
    assert out["item_count"] >= 0


def test_wrong_data_fields_restricts_what_changes(clock: FakeClock, lookup: CountingTool) -> None:
    spec = FaultSpec(FaultType.WRONG_DATA, rate=1.0, mode="perturb", fields=frozenset({"total"}))
    inj = injector_for(spec, clock)
    out = json.loads(inj.wrap(make_tool(lookup))(order_id="A1001"))
    assert out["total"] != ORDER["total"]
    assert {k: v for k, v in out.items() if k != "total"} == {
        k: v for k, v in ORDER.items() if k != "total"
    }
    assert inj.log.events[0].detail == "perturbed $.total"


def test_wrong_data_empty(clock: FakeClock, lookup: CountingTool) -> None:
    inj = injector_for(FaultSpec(FaultType.WRONG_DATA, rate=1.0, mode="empty"), clock)
    assert inj.wrap(make_tool(lookup))(order_id="A1001") == "{}"


def test_wrong_data_custom_hook(clock: FakeClock, lookup: CountingTool) -> None:
    def deliver(result: dict[str, object], rng: object) -> dict[str, object]:
        return {**result, "status": "delivered"}

    inj = injector_for(FaultSpec(FaultType.WRONG_DATA, rate=1.0, mode="perturb"), clock)
    tool = inj.wrap(make_tool(lookup), wrong_data=deliver)
    assert json.loads(tool(order_id="A1001"))["status"] == "delivered"
    assert inj.log.events[0].detail == "custom wrong_data hook"


# -- logging ------------------------------------------------------------------


def test_every_fault_is_logged_with_tool_type_and_time(
    clock: FakeClock, lookup: CountingTool
) -> None:
    inj = injector_for(FaultSpec(FaultType.LATENCY, rate=1.0, delay_s=(1, 1)), clock)
    tool = inj.wrap(make_tool(lookup))
    tool(order_id="A1")
    tool(order_id="A2")
    first, second = inj.log.events
    assert (first.tool, first.fault_type, first.call_index, first.at_s) == (
        "lookup_order",
        FaultType.LATENCY,
        0,
        0.0,
    )
    assert second.call_index == 1
    assert second.at_s == pytest.approx(1.0)  # logged when injected, after the first delay
    assert datetime.fromisoformat(first.timestamp).tzinfo is not None
    as_dict = first.to_dict()
    assert as_dict["fault_type"] == "latency"
    json.dumps(inj.log.to_dict())  # the whole log is JSON-serialisable
    assert inj.log.counts() == {"latency": 2}
    assert [c.args for c in inj.log.calls] == [{"order_id": "A1"}, {"order_id": "A2"}]
