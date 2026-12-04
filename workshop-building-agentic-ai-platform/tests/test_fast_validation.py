import importlib.util
import json
from pathlib import Path

import pytest

PATH = Path(__file__).parents[1] / "scripts" / "fast_validation.py"
SPEC = importlib.util.spec_from_file_location("fast_validation", PATH)
validation = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(validation)

ROW = {"flight_id": "FL-001", "origin": "SFO", "destination": "TYO",
       "departure_time": "2026-09-15T10:30:00", "price": 850}


def stream(*, status="success", name="gateway_tg-flights___search_flights",
           tool_id="owned", result_id="owned", role="user", row=None):
    events = [
        {"current_tool_use": {"toolUseId": tool_id, "name": name}},
        {"message": {"role": role, "content": [{"toolResult": {
            "toolUseId": result_id, "status": status, "content": [
                {"text": json.dumps({"flights": [row or ROW]})}
            ],
        }}]}},
    ]
    return "\n\n".join("data: " + json.dumps(event) for event in events)


def test_actual_successful_data_is_required():
    assert validation.successful_gateway_flights(stream()) == [ROW]


@pytest.mark.parametrize("kwargs", [
    {"status": "error"}, {"result_id": "foreign"}, {"role": "assistant"},
    {"name": "execute_python_securely"}, {"row": {**ROW, "origin": "JFK"}},
    {"row": {**ROW, "departure_time": "2026-09-16T00:00:00"}},
    {"row": {**ROW, "price": 0}},
    {"row": {**ROW, "price": True}}, {"row": {**ROW, "price": float("inf")}},
    {"row": {**ROW, "price": float("nan")}}, {"row": {**ROW, "flight_id": []}},
])
def test_errors_forged_identity_and_unrelated_results_do_not_pass(kwargs):
    with pytest.raises(AssertionError, match="No successful"):
        validation.successful_gateway_flights(stream(**kwargs))


def test_tool_name_or_model_answer_alone_is_not_positive():
    with pytest.raises(AssertionError):
        validation.successful_gateway_flights(json.dumps({
            "current_tool_use": {"toolUseId": "owned", "name": "gateway_tg-flights___search_flights"},
            "data": json.dumps({"flights": [ROW]}),
        }))


@pytest.mark.parametrize("event", [
    {"current_tool_use": ["bad"]}, {"message": "bad"},
    {"message": {"role": "user", "content": {"toolResult": "bad"}}},
    {"message": {"role": "user", "content": [{"toolResult": ["bad"]}]}},
])
def test_malformed_event_shapes_fail_gracefully(event):
    with pytest.raises(AssertionError, match="No successful"):
        validation.successful_gateway_flights(json.dumps(event))
