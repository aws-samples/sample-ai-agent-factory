# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0
"""The pre-promotion check (``GET /mcp-servers/{id}/promotion-check``): counts, and no more than they say.

1. The read: which series of the decision metrics are counted for a gateway, and which are not.
2. The verdict: each rule beside its twin, and a count that was not read is never taken for zero.
3. Through the application: the answer, when nothing is read, and what a failed read gives.
"""

from __future__ import annotations

import datetime as dt
import re
from typing import Any

import boto3
import pytest
from botocore.stub import Stubber

from portal_api import service as service_module
from portal_api.aws import cloudwatch
from portal_api.aws.cloudwatch import (
    ALLOW_DECISIONS,
    DENY_DECISIONS,
    MISMATCH_ERRORS,
    NO_DETERMINING_POLICIES,
    DecisionCount,
    PolicyDecisions,
)
from portal_api.mappers import mcp as mcp_mapper
from portal_api.mappers import promotion
from portal_api.read_scope import FLEET, ReadScope, as_reference
from portal_api.service import BadRequest
from tests import read_scope_world as w
from tests.conftest import GATEWAY_ARN, REGION, T0
from tests.fakes import FakeDecisionMetrics, client_error
from tests.read_scope_world import World
from tests.test_tool_access import gateway as gateway_entry

ENGINE_ID, GATEWAY_ID = "ws1_engine-klmnopqrst", "ws1-tools-abcdefghij"
ECHO, PING = "target-tool-echo___tool-echo", "target-tool-ping___tool-ping"
CALL, FILTER = "AuthorizeAction", "PartiallyAuthorizeActions"
NOW = dt.datetime(2026, 3, 10, 9, 30, 15, tzinfo=dt.UTC)
START, END = dt.datetime(2026, 3, 3, 10, tzinfo=dt.UTC), dt.datetime(2026, 3, 10, 10, tzinfo=dt.UTC)
HOUR = dt.timedelta(hours=1)
FIVE = "Mode, OperationName, PolicyEngine, TargetResource, ToolName"


def series(
    metric: str,
    tool: str = ECHO,
    value: float | dict[dt.datetime, float] = 1.0,
    *,
    operation: str = CALL,
    mode: str = "LOG_ONLY",
    gateway: str = GATEWAY_ID,
    engine: str = ENGINE_ID,
    without: tuple[str, ...] = (),
    extra: dict[str, str] | None = None,
) -> tuple[str, dict[str, str], dict[dt.datetime, float]]:
    """One metric as the account publishes it: its name, its dimensions, and its data points by the hour."""
    dimensions = {
        "PolicyEngine": engine,
        "TargetResource": gateway,
        "ToolName": tool,
        "OperationName": operation,
        "Mode": mode,
        **(extra or {}),
    }
    for name in without:
        del dimensions[name]
    return metric, dimensions, value if isinstance(value, dict) else {END - HOUR: value}


def decisions(fake: FakeDecisionMetrics, gateway_names: tuple[str, ...] = (GATEWAY_ID, GATEWAY_ARN)) -> PolicyDecisions:
    return cloudwatch.policy_decision_metrics(fake, ENGINE_ID, gateway_names, START, END)


def counts(found: PolicyDecisions) -> dict[tuple[str, str, str], int]:
    return {(c.metric, c.tool_name, c.operation): c.count for c in found.counts}


# --- 1. the read ---------------------------------------------------------------------------------------


def test_the_window_is_whole_hours_and_holds_the_running_hour():
    assert promotion.window(NOW, 7) == (START, END)
    assert promotion.window(NOW, 1) == (END - dt.timedelta(days=1), END)
    assert promotion.window(NOW, 14)[0] == END - dt.timedelta(days=14)
    # On the hour, the window ends there: nothing of the next hour exists yet.
    assert promotion.window(END, 7) == (START, END)
    # Whatever zone the moment is given in, the window is in UTC.
    paris = dt.timezone(dt.timedelta(hours=1))
    assert promotion.window(NOW.astimezone(paris), 7) == (START, END)
    assert (promotion.MIN_DAYS, promotion.MAX_DAYS, promotion.DEFAULT_DAYS) == (1, 14, 7)


def test_the_decisions_of_one_gateway_are_found_by_its_engine_and_summed_by_tool_and_operation():
    fake = FakeDecisionMetrics(
        [
            # Two tools, both operations, over several hours and days of the window.
            series(ALLOW_DECISIONS, ECHO, {START: 2.0, START + 30 * HOUR: 3.0, END - HOUR: 5.0}),
            series(ALLOW_DECISIONS, ECHO, 7.0, operation=FILTER),
            series(DENY_DECISIONS, PING, {START + HOUR: 1.0, END - HOUR: 1.0}),
            series(NO_DETERMINING_POLICIES, PING, 2.0),
            series(MISMATCH_ERRORS, ECHO, 4.0),
            # Outside the window on both sides: not counted.
            series(ALLOW_DECISIONS, PING, {START - HOUR: 100.0, END: 100.0, END - HOUR: 1.0}),
            # The same engine on another gateway, and the same gateway while its engine enforced.
            series(DENY_DECISIONS, ECHO, 50.0, gateway="other-tools-zzzzzzzzzz"),
            series(DENY_DECISIONS, ECHO, 60.0, mode="ENFORCE"),
            # Another engine: never listed.
            series(DENY_DECISIONS, ECHO, 70.0, engine="other_engine-zzzzzzzzzz"),
            # Totals of the same requests under fewer dimensions: not added to the others.
            series(ALLOW_DECISIONS, ECHO, 17.0, without=("ToolName",)),
            series(ALLOW_DECISIONS, ECHO, 17.0, without=("ToolName", "TargetResource", "Mode")),
            series(DENY_DECISIONS, PING, 2.0, without=("ToolName", "OperationName")),
        ]
    )
    found = decisions(fake)
    assert counts(found) == {
        (ALLOW_DECISIONS, ECHO, CALL): 10,
        (ALLOW_DECISIONS, ECHO, FILTER): 7,
        (ALLOW_DECISIONS, PING, CALL): 1,
        (DENY_DECISIONS, PING, CALL): 2,
        (NO_DETERMINING_POLICIES, PING, CALL): 2,
        (MISMATCH_ERRORS, ECHO, CALL): 4,
    }
    assert (found.unread, found.truncated) == ({}, ())
    # One list for each metric, asked of the engine alone, and bounded.
    assert [(asked["Namespace"], asked["MetricName"]) for asked in fake.listed] == [
        ("AWS/Bedrock-AgentCore", name)
        for name in ("AllowDecisions", "DenyDecisions", "NoDeterminingPolicies", "MismatchErrors")
    ]
    for asked in fake.listed:
        assert asked["Dimensions"] == [{"Name": "PolicyEngine", "Value": ENGINE_ID}]
        assert asked["PaginationConfig"] == {"MaxItems": cloudwatch.MAX_DECISION_SERIES}
    # One request for the data of every series that is counted: its sum by the hour, in the window.
    ((queries, start, end),) = fake.read
    assert (start, end, len(queries)) == (START, END, 6)
    assert [query["Id"] for query in queries] == [f"d{i}" for i in range(6)]
    for query in queries:
        stat = query["MetricStat"]
        assert (stat["Period"], stat["Stat"], query["ReturnData"]) == (3600, "Sum", True)
        assert stat["Metric"]["Namespace"] == "AWS/Bedrock-AgentCore"
        names = [dimension["Name"] for dimension in stat["Metric"]["Dimensions"]]
        assert names == sorted(cloudwatch.DECISION_DIMENSIONS)
        values = {dimension["Name"]: dimension["Value"] for dimension in stat["Metric"]["Dimensions"]}
        assert (values["PolicyEngine"], values["TargetResource"], values["Mode"]) == (ENGINE_ID, GATEWAY_ID, "LOG_ONLY")


def test_an_engine_that_published_nothing_for_the_gateway_is_asked_for_no_data():
    nothing = FakeDecisionMetrics([])
    assert decisions(nothing) == PolicyDecisions() and nothing.read == [] and len(nothing.listed) == 4
    elsewhere = FakeDecisionMetrics([series(ALLOW_DECISIONS, gateway="other-tools-zzzzzzzzzz")])
    assert decisions(elsewhere) == PolicyDecisions() and elsewhere.read == []
    # Twin: one series of this gateway is asked for.
    here = FakeDecisionMetrics([series(ALLOW_DECISIONS)])
    assert counts(decisions(here)) == {(ALLOW_DECISIONS, ECHO, CALL): 1} and len(here.read) == 1


def test_a_gateway_is_counted_once_whether_the_metrics_name_it_by_its_id_or_by_its_arn():
    by_arn = FakeDecisionMetrics([series(DENY_DECISIONS, gateway=GATEWAY_ARN, value=3.0)])
    assert counts(decisions(by_arn)) == {(DENY_DECISIONS, ECHO, CALL): 3}
    both = FakeDecisionMetrics(
        [series(DENY_DECISIONS, value=3.0), series(DENY_DECISIONS, gateway=GATEWAY_ARN, value=3.0)]
    )
    assert counts(decisions(both)) == {(DENY_DECISIONS, ECHO, CALL): 3}
    # A name that is neither is another gateway.
    assert decisions(by_arn, gateway_names=(GATEWAY_ID,)).counts == ()


def test_a_metric_that_is_published_only_under_other_dimensions_is_named_and_not_taken_for_zero():
    per_policy = {"Policy": "p1-abcdefghij"}
    fake = FakeDecisionMetrics(
        [
            series(ALLOW_DECISIONS, value=9.0),
            # Never under the five dimensions alone: a total with no tool, and a finer split.
            series(DENY_DECISIONS, value=4.0, without=("ToolName",)),
            series(DENY_DECISIONS, value=4.0, extra=per_policy),
            series(MISMATCH_ERRORS, value=2.0, extra={"PolicyEnforcementMode": "ACTIVE"}),
        ]
    )
    found = decisions(fake)
    assert counts(found) == {(ALLOW_DECISIONS, ECHO, CALL): 9}
    # Named with every dimension it was found under, in alphabetical order.
    assert found.unread == {
        DENY_DECISIONS: ("Mode", "OperationName", "Policy", "PolicyEngine", "TargetResource", "ToolName"),
        MISMATCH_ERRORS: (
            "Mode",
            "OperationName",
            "PolicyEnforcementMode",
            "PolicyEngine",
            "TargetResource",
            "ToolName",
        ),
    }
    # Twin: beside a series with exactly the five dimensions, the others are totals and splits of it.
    fake.series.append(series(DENY_DECISIONS, value=4.0))
    again = decisions(fake)
    assert counts(again)[(DENY_DECISIONS, ECHO, CALL)] == 4 and set(again.unread) == {MISMATCH_ERRORS}
    # A metric the engine never published is not unread: it counted nothing.
    assert NO_DETERMINING_POLICIES not in again.unread


def test_a_list_that_was_cut_short_is_said(monkeypatch):
    monkeypatch.setattr(cloudwatch, "MAX_DECISION_SERIES", 3)
    fake = FakeDecisionMetrics(
        [series(ALLOW_DECISIONS, f"target-t{i}___t{i}") for i in range(4)] + [series(DENY_DECISIONS)], page_size=2
    )
    found = decisions(fake)
    assert found.truncated == (ALLOW_DECISIONS,) and len(found.counts) == 4
    # Twin: one series fewer, and the list is whole.
    fake.series.pop(0)
    assert decisions(fake).truncated == ()


def test_more_series_than_one_request_takes_are_read_in_several():
    fake = FakeDecisionMetrics([series(ALLOW_DECISIONS, f"target-t{i:03d}___t{i:03d}", 2.0) for i in range(620)])
    found = decisions(fake)
    assert len(found.counts) == 620 and {c.count for c in found.counts} == {2}
    assert [len(queries) for queries, _, _ in fake.read] == [500, 120]


def test_the_requests_are_ones_the_sdk_accepts_and_every_page_of_a_list_is_read():
    client = boto3.client("cloudwatch", region_name=REGION, aws_access_key_id="test", aws_secret_access_key="test")
    dimensions = [{"Name": name, "Value": value} for name, value in sorted(series(ALLOW_DECISIONS)[1].items())]
    listed = {"Namespace": "AWS/Bedrock-AgentCore", "MetricName": ALLOW_DECISIONS, "Dimensions": dimensions}
    total = {**listed, "Dimensions": [d for d in dimensions if d["Name"] != "ToolName"]}

    def asked(metric: str, token: str | None = None) -> dict[str, Any]:
        request = {
            "Namespace": "AWS/Bedrock-AgentCore",
            "MetricName": metric,
            "Dimensions": [{"Name": "PolicyEngine", "Value": ENGINE_ID}],
        }
        return {**request, "NextToken": token} if token else request

    with Stubber(client) as stub:
        stub.add_response("list_metrics", {"Metrics": [total], "NextToken": "page-2"}, asked(ALLOW_DECISIONS))
        stub.add_response("list_metrics", {"Metrics": [listed]}, asked(ALLOW_DECISIONS, "page-2"))
        for metric in (DENY_DECISIONS, NO_DETERMINING_POLICIES, MISMATCH_ERRORS):
            stub.add_response("list_metrics", {"Metrics": []}, asked(metric))
        stub.add_response(
            "get_metric_data",
            {"MetricDataResults": [{"Id": "d0", "Timestamps": [START, START + HOUR], "Values": [2.0, 3.0]}]},
            {
                "MetricDataQueries": [
                    {
                        "Id": "d0",
                        "MetricStat": {
                            "Metric": listed,
                            "Period": 3600,
                            "Stat": "Sum",
                        },
                        "ReturnData": True,
                    }
                ],
                "StartTime": START,
                "EndTime": END,
                "ScanBy": "TimestampAscending",
            },
        )
        found = cloudwatch.policy_decision_metrics(client, ENGINE_ID, (GATEWAY_ID,), START, END)
        stub.assert_no_pending_responses()
    assert found == PolicyDecisions(counts=(DecisionCount(ALLOW_DECISIONS, ECHO, CALL, 5),))


def test_a_read_that_is_refused_raises():
    for operation in ("list_metrics", "get_metric_data"):
        fake = FakeDecisionMetrics([series(ALLOW_DECISIONS)])
        fake.fail[operation] = client_error("AccessDenied", operation)
        with pytest.raises(Exception, match="AccessDenied"):
            decisions(fake)


# --- 2. the verdict ------------------------------------------------------------------------------------

LOGGING = gateway_entry("LOG_ONLY")  # lists tool-echo and tool-ping


def count(metric: str, tool: str = ECHO, number: int = 1, operation: str = CALL) -> DecisionCount:
    return DecisionCount(metric, tool, operation, number)


def check(*found: DecisionCount, entry: Any = LOGGING, **more: Any) -> dict[str, Any]:
    return promotion.check(entry, START, END, 7, PolicyDecisions(counts=tuple(found), **more)).model_dump()


def test_a_window_in_which_every_decision_was_an_allow_is_clean():
    body = check(
        count(ALLOW_DECISIONS, ECHO, 12), count(ALLOW_DECISIONS, PING, 3), count(ALLOW_DECISIONS, ECHO, 4, FILTER)
    )
    assert body == {
        "gateway_id": GATEWAY_ID,
        "engine_id": ENGINE_ID,
        "mode": "log_only",
        "window": {"from": "2026-03-03T10:00:00Z", "to": "2026-03-10T10:00:00Z", "days": 7},
        "verdict": "clean",
        "totals": {"allow": 19, "deny": 0, "no_determining_policy": 0, "mismatch_errors": 0},
        "tools": [
            {"tool_name": ECHO, "operation": CALL, "allow": 12, "deny": 0, "no_determining_policy": 0, "listed": True},
            {"tool_name": ECHO, "operation": FILTER, "allow": 4, "deny": 0, "no_determining_policy": 0, "listed": True},
            {"tool_name": PING, "operation": CALL, "allow": 3, "deny": 0, "no_determining_policy": 0, "listed": True},
        ],
        "tools_not_exercised": [],
        "sources": {"metrics": "ok", "spans": "none"},
        "check_sha256": body["check_sha256"],
        "warnings": [],
    }
    assert re.fullmatch(r"[0-9a-f]{64}", body["check_sha256"])


@pytest.mark.parametrize(
    ("denial", "totals"),
    [
        (count(DENY_DECISIONS, PING, 2), {"deny": 2, "no_determining_policy": 0}),
        (count(NO_DETERMINING_POLICIES, PING, 2), {"deny": 0, "no_determining_policy": 2}),
        # A denial while a list of tools was filtered counts too, beside calls that were decided.
        (count(DENY_DECISIONS, PING, 1, FILTER), {"deny": 1, "no_determining_policy": 0}),
    ],
    ids=["a deny decision", "no policy applied", "a tool left out of a list"],
)
def test_one_denial_in_the_window_is_enough_to_say_that_enforcing_would_deny(denial, totals):
    body = check(count(ALLOW_DECISIONS, ECHO, 40), denial)
    assert body["verdict"] == "would_deny"
    assert {key: body["totals"][key] for key in totals} == totals and body["totals"]["allow"] == 40
    row = next(tool for tool in body["tools"] if tool["tool_name"] == PING)
    assert row["deny"] + row["no_determining_policy"] == denial.count and row["allow"] == 0
    # Twin: the same window without the denial.
    assert check(count(ALLOW_DECISIONS, ECHO, 40))["verdict"] == "clean"


def test_a_window_with_no_decision_on_a_single_action_says_nothing():
    quiet = check()
    assert (quiet["verdict"], quiet["tools"], quiet["tools_not_exercised"]) == ("no_traffic", [], [ECHO, PING])
    assert quiet["totals"] == {"allow": 0, "deny": 0, "no_determining_policy": 0, "mismatch_errors": 0}
    assert quiet["warnings"] == [
        "A tool that was called for the first time in the last 15 minutes may not be in the metrics yet.",
        "2 tools that this gateway lists had no decision in the window. The check says nothing about them.",
    ]
    assert quiet["sources"] == {"metrics": "ok", "spans": "none"} and quiet["check_sha256"]
    # Only decisions on several tools in one request: they are counted, and no single action was decided.
    listed_only = check(count(ALLOW_DECISIONS, ECHO, 9, FILTER))
    assert (listed_only["verdict"], listed_only["totals"]["allow"]) == ("no_traffic", 9)
    assert listed_only["tools_not_exercised"] == [PING]  # a decision of either operation exercises a tool
    # A denial among them does not make the window say more about calls. It is said beside the verdict.
    filtered = check(count(ALLOW_DECISIONS, ECHO, 9, FILTER), count(DENY_DECISIONS, PING, 2, FILTER))
    assert (filtered["verdict"], filtered["totals"]["deny"]) == ("no_traffic", 2)
    assert filtered["warnings"] == [
        "Denials were counted only where several tools are decided in one request (PartiallyAuthorizeActions). "
        "No decision on a single action (AuthorizeAction) was counted.",
        "A tool that was called for the first time in the last 15 minutes may not be in the metrics yet.",
    ]
    # Twins: one decision on a single action, whichever way.
    assert check(count(ALLOW_DECISIONS))["verdict"] == "clean"
    assert check(count(NO_DETERMINING_POLICIES))["verdict"] == "would_deny"
    assert check(count(DENY_DECISIONS))["verdict"] == "would_deny"


def test_a_series_that_counted_nothing_in_the_window_makes_no_row():
    body = check(count(ALLOW_DECISIONS, ECHO, 5), count(DENY_DECISIONS, PING, 0), count(ALLOW_DECISIONS, PING, 0))
    assert [tool["tool_name"] for tool in body["tools"]] == [ECHO]
    assert (body["verdict"], body["tools_not_exercised"]) == ("clean", [PING])
    assert body["warnings"] == [
        "1 tool that this gateway lists had no decision in the window. The check says nothing about it."
    ]


def test_a_tool_the_gateway_does_not_list_is_counted_and_marked():
    stranger = "target-old___tool-old"
    body = check(count(ALLOW_DECISIONS, ECHO, 5), count(ALLOW_DECISIONS, PING, 1), count(DENY_DECISIONS, stranger, 3))
    assert body["verdict"] == "would_deny" and body["totals"]["deny"] == 3
    assert {tool["tool_name"]: tool["listed"] for tool in body["tools"]} == {ECHO: True, PING: True, stranger: False}
    assert body["tools_not_exercised"] == []
    assert body["warnings"] == ["1 tool name in the decisions is not listed by a target of this gateway."]
    two = check(count(ALLOW_DECISIONS, stranger), count(ALLOW_DECISIONS, "target-x___y"), count(ALLOW_DECISIONS))
    assert "2 tool names in the decisions are not listed by a target of this gateway." in two["warnings"]
    # A target that does not list its tools lists none: every tool name of its decisions is unlisted.
    connector = {"targetId": "TARGET0009", "name": "inference-connector", "status": "READY", "targetType": "CONNECTOR"}
    unlisting = gateway_entry("LOG_ONLY", tools=(), targets=(connector,))
    body = check(count(ALLOW_DECISIONS, "inference-connector___invoke"), entry=unlisting)
    assert (body["tools"][0]["listed"], body["tools_not_exercised"]) == (False, [])


def test_requests_that_a_policy_could_not_be_evaluated_for_are_a_warning_and_change_no_verdict():
    body = check(count(ALLOW_DECISIONS, ECHO, 5), count(ALLOW_DECISIONS, PING, 5), count(MISMATCH_ERRORS, ECHO, 3))
    assert (body["verdict"], body["totals"]["mismatch_errors"]) == ("clean", 3)
    assert body["warnings"] == ["3 requests could not be evaluated against at least one policy."]
    assert [tool["tool_name"] for tool in body["tools"]] == [ECHO, PING]  # the metric makes no row of its own
    one = check(count(ALLOW_DECISIONS, ECHO), count(ALLOW_DECISIONS, PING), count(MISMATCH_ERRORS))
    assert one["warnings"] == ["1 request could not be evaluated against at least one policy."]
    # Twin: none.
    assert check(count(ALLOW_DECISIONS, ECHO), count(ALLOW_DECISIONS, PING))["warnings"] == []


@pytest.mark.parametrize("metric", [ALLOW_DECISIONS, DENY_DECISIONS, NO_DETERMINING_POLICIES])
def test_a_decision_metric_whose_counts_are_not_known_gives_no_result_and_never_a_clean_one(metric):
    seen = [count(ALLOW_DECISIONS, ECHO, 40), count(ALLOW_DECISIONS, PING, 2)]
    unread = check(*seen, unread={metric: ("Mode", "OperationName", "PolicyEngine")})
    assert unread["verdict"] == "not_readable"
    assert (unread["totals"], unread["tools"], unread["check_sha256"]) == (None, [], None)
    assert unread["sources"] == {"metrics": "not_readable", "spans": "none"}
    assert unread["window"] == {"from": "2026-03-03T10:00:00Z", "to": "2026-03-10T10:00:00Z", "days": 7}
    assert unread["warnings"] == [
        f"{metric} is published for this policy engine with the dimensions Mode, OperationName, PolicyEngine, "
        f"and by no series with exactly {FIVE}. Its counts cannot be told apart by gateway, mode and tool, "
        "so the check has no result."
    ]
    cut = check(*seen, truncated=(metric,))
    assert cut["verdict"] == "not_readable"
    assert cut["warnings"] == [
        f"More than 2000 series of {metric} are published for this policy engine and not all of them were read, "
        "so the check has no result."
    ]
    assert cloudwatch.MAX_DECISION_SERIES == 2000
    # Twin: the same counts, all of them read.
    assert check(*seen)["verdict"] == "clean"


def test_the_number_of_unevaluated_requests_can_be_unknown_without_costing_the_verdict():
    seen = [count(ALLOW_DECISIONS, ECHO, 40), count(ALLOW_DECISIONS, PING, 2), count(MISMATCH_ERRORS, ECHO, 9)]
    body = check(*seen, unread={MISMATCH_ERRORS: ("PolicyEngine", "PolicyEnforcementMode")})
    assert (body["verdict"], body["totals"]["mismatch_errors"], body["totals"]["allow"]) == ("clean", None, 42)
    assert body["warnings"] == [
        "MismatchErrors is published for this policy engine with the dimensions PolicyEngine, PolicyEnforcementMode, "
        f"and by no series with exactly {FIVE}. Its counts cannot be told apart by gateway, mode and tool, "
        "so the number of requests that a policy could not be evaluated for is not known."
    ]
    cut = check(*seen, truncated=(MISMATCH_ERRORS,))
    assert (cut["verdict"], cut["totals"]["mismatch_errors"]) == ("clean", None)
    assert "so the number of requests that a policy could not be evaluated for is not known." in cut["warnings"][0]
    # Twin: read, it is a number.
    assert check(*seen)["totals"]["mismatch_errors"] == 9


def test_the_hash_is_the_same_for_the_same_check_and_differs_with_any_count():
    seen = [count(ALLOW_DECISIONS, ECHO, 40), count(DENY_DECISIONS, PING, 2), count(MISMATCH_ERRORS, ECHO, 1)]
    first, second = check(*seen), check(*reversed(seen))
    assert first == second and re.fullmatch(r"[0-9a-f]{64}", first["check_sha256"])
    different = [
        check(count(ALLOW_DECISIONS, ECHO, 41), *seen[1:]),
        check(seen[0], count(DENY_DECISIONS, PING, 3), seen[2]),
        check(*seen[:2], count(MISMATCH_ERRORS, ECHO, 2)),
        check(*seen, count(NO_DETERMINING_POLICIES, PING, 1)),
        check(*seen, count(ALLOW_DECISIONS, ECHO, 1, FILTER)),
        promotion.check(LOGGING, START - HOUR, END - HOUR, 7, PolicyDecisions(counts=tuple(seen))).model_dump(),
        promotion.check(LOGGING, START + 6 * 24 * HOUR, END, 1, PolicyDecisions(counts=tuple(seen))).model_dump(),
    ]
    hashes = {first["check_sha256"], *(body["check_sha256"] for body in different)}
    assert len(hashes) == len(different) + 1
    # It is the hash of the document without the hash, and anyone can work it out again.
    document = promotion.check(LOGGING, START, END, 7, PolicyDecisions(counts=tuple(seen)))
    assert promotion.check_sha256(document) == document.check_sha256
    assert promotion.check_sha256(document.model_copy(update={"check_sha256": None})) == document.check_sha256


@pytest.mark.parametrize("mode", ["ENFORCE", None])
def test_the_check_does_not_apply_unless_the_engine_only_logs(mode):
    body = promotion.not_applicable(gateway_entry(mode)).model_dump()
    assert body == {
        "gateway_id": GATEWAY_ID,
        "engine_id": ENGINE_ID if mode else None,
        "mode": "enforce" if mode else "none",
        "window": None,
        "verdict": "not_applicable",
        "totals": None,
        "tools": [],
        "tools_not_exercised": [],
        "sources": None,
        "check_sha256": None,
        "warnings": [],
    }


def test_a_gateway_whose_mode_is_not_known_says_why():
    class Detected:
        arn, authorizer_type, protocol, detected_at = GATEWAY_ARN, "AWS_IAM", "MCP", T0

    unread = mcp_mapper.gateway_from_detection(Detected(), mcp_mapper.READER_NONE)
    body = promotion.not_applicable(unread).model_dump()
    assert (body["verdict"], body["mode"], body["engine_id"]) == ("not_applicable", "unknown", None)
    assert body["warnings"] == [mcp_mapper.NOT_READ[mcp_mapper.READER_NONE]]


def test_the_engine_of_a_gateway_the_caller_does_not_hold_is_never_named():
    reference = as_reference(LOGGING, ["tool-echo"])
    hidden = promotion.not_shown(reference).model_dump()
    assert (hidden["verdict"], hidden["engine_id"], hidden["mode"]) == ("not_readable", None, "log_only")
    assert (hidden["window"], hidden["totals"], hidden["sources"], hidden["check_sha256"]) == (None, None, None, None)
    assert hidden["warnings"] == [
        "This Tool Gateway is not in a tenant you hold. Its decision counts cover every caller of the gateway, "
        "so they are not shown to you."
    ]
    enforcing = promotion.not_applicable(as_reference(gateway_entry("ENFORCE"), ["tool-echo"])).model_dump()
    assert (enforcing["verdict"], enforcing["engine_id"], enforcing["warnings"]) == ("not_applicable", None, [])
    # Twin: the gateway held.
    assert promotion.not_applicable(gateway_entry("ENFORCE")).engine_id == ENGINE_ID


def test_what_is_said_when_the_read_failed():
    for code in ("AccessDenied", "AccessDeniedException"):
        assert promotion.refused(code) == [
            f"The decision metrics could not be read ({code}).",
            "The reader role of this gateway's cell needs cloudwatch:ListMetrics and cloudwatch:GetMetricData. "
            "A reader that was deployed before this check existed lacks the first: redeploy the fleet reader "
            "stage of the cell.",
        ]
    # Twin: a failure that a redeployment would not cure does not ask for one.
    assert promotion.refused("ThrottlingException") == ["The decision metrics could not be read (ThrottlingException)."]


# --- 3. through the application ------------------------------------------------------------------------

E1_ID, HUB_ENGINE_ID = (arn.rsplit("/", 1)[-1] for arn in (w.E1_ARN, w.HUB_ENGINE_ARN))
WORLD_ECHO = "tool-echo___tool-echo"  # the fleet of the read scope tests names a target after its tool


def own(metric: str, value: float = 1.0, **options: Any) -> Any:
    """A decision series of the gateway of ws1."""
    return series(metric, options.pop("tool", WORLD_ECHO), value, engine=E1_ID, gateway=w.G1_ID, **options)


def fleet(
    monkeypatch: pytest.MonkeyPatch, *published: Any, logging: tuple[str, ...] = (w.G1_ARN,), **options: Any
) -> World:
    """The three tenants, with these gateways' engines only logging and these decision series in the shared account."""
    world = World(monkeypatch, **options)
    for bundle in world.one.gateways:
        if bundle["gateway"]["gatewayArn"] in logging:
            bundle["gateway"]["policyEngineConfiguration"]["mode"] = "LOG_ONLY"
    world.metrics = FakeDecisionMetrics(published, other=world.clients.clients[(w.PLACE_ONE, "cloudwatch")])
    world.clients.clients[(w.PLACE_ONE, "cloudwatch")] = world.metrics
    monkeypatch.setattr(service_module, "_now", lambda: NOW)
    return world


def read(world: World, gateway_id: str, claims: dict[str, str], query: str = "") -> dict[str, Any]:
    status, body = world.get(f"/mcp-servers/{gateway_id}/promotion-check", claims, query)
    assert status == 200, body
    return body


def test_the_answer_for_a_gateway_whose_engine_only_logs(monkeypatch):
    world = fleet(
        monkeypatch,
        own(ALLOW_DECISIONS, 8.0),
        own(DENY_DECISIONS, 2.0, tool="tool-old___tool-old"),
        own(ALLOW_DECISIONS, 99.0, mode="ENFORCE"),
    )
    body = read(world, w.G1_ID, w.DEV1)
    assert body == {
        "gateway_id": w.G1_ID,
        "engine_id": E1_ID,
        "mode": "log_only",
        "window": {"from": "2026-03-03T10:00:00Z", "to": "2026-03-10T10:00:00Z", "days": 7},
        "verdict": "would_deny",
        "totals": {"allow": 8, "deny": 2, "no_determining_policy": 0, "mismatch_errors": 0},
        "tools": [
            {
                "tool_name": WORLD_ECHO,
                "operation": CALL,
                "allow": 8,
                "deny": 0,
                "no_determining_policy": 0,
                "listed": True,
            },
            {
                "tool_name": "tool-old___tool-old",
                "operation": CALL,
                "allow": 0,
                "deny": 2,
                "no_determining_policy": 0,
                "listed": False,
            },
        ],
        "tools_not_exercised": [],
        "sources": {"metrics": "ok", "spans": "none"},
        "check_sha256": body["check_sha256"],
        "warnings": ["1 tool name in the decisions is not listed by a target of this gateway."],
    }
    # A fleet reader reads the same check, with the same hash.
    assert read(world, w.G1_ID, w.SECURITY) == body
    # The metrics are asked of the gateway's own cell, for its engine.
    assert {asked["Dimensions"][0]["Value"] for asked in world.metrics.listed} == {E1_ID}


@pytest.mark.parametrize(
    ("published", "verdict"),
    [
        ((own(ALLOW_DECISIONS, 8.0),), "clean"),
        ((own(ALLOW_DECISIONS, 8.0), own(NO_DETERMINING_POLICIES, 1.0)), "would_deny"),
        ((), "no_traffic"),
        ((own(ALLOW_DECISIONS, 8.0, operation=FILTER),), "no_traffic"),
        ((own(ALLOW_DECISIONS, 8.0), own(DENY_DECISIONS, 1.0, without=("ToolName",))), "not_readable"),
    ],
    ids=["clean", "would deny", "nothing published", "lists only", "a metric it cannot attribute"],
)
def test_each_verdict_through_the_application(monkeypatch, published, verdict):
    assert read(fleet(monkeypatch, *published), w.G1_ID, w.DEV1)["verdict"] == verdict


def test_the_window_is_the_days_asked_for_and_only_one_to_fourteen_are_taken(monkeypatch):
    world = fleet(monkeypatch, own(ALLOW_DECISIONS, {END - HOUR: 1.0, END - 30 * HOUR: 2.0, END - 200 * HOUR: 4.0}))
    assert read(world, w.G1_ID, w.DEV1)["totals"]["allow"] == 3  # seven days by default
    day = read(world, w.G1_ID, w.DEV1, "days=1")
    assert (day["window"], day["totals"]["allow"]) == (
        {"from": "2026-03-09T10:00:00Z", "to": "2026-03-10T10:00:00Z", "days": 1},
        1,
    )
    fortnight = read(world, w.G1_ID, w.DEV1, "days=14")
    assert (fortnight["window"]["from"], fortnight["totals"]["allow"]) == ("2026-02-24T10:00:00Z", 7)
    for refused in ("days=0", "days=15", "days=-1", "days=seven", "days=1.5"):
        assert world.get(f"/mcp-servers/{w.G1_ID}/promotion-check", w.DEV1, refused)[0] == 422, refused
    # The service holds the same bounds for a caller that is not a route.
    scoped = world.service.for_scope(FLEET)
    for days in (0, 15):
        with pytest.raises(BadRequest, match="days must be 1 to 14"):
            scoped.promotion_check(w.G1_ID, days)
    assert scoped.promotion_check(w.G1_ID, 14).totals.allow == 7  # twin


def test_nothing_is_read_for_a_gateway_whose_engine_enforces_or_that_has_none(monkeypatch):
    world = fleet(monkeypatch, own(DENY_DECISIONS, 5.0), logging=())
    body = read(world, w.G1_ID, w.DEV1)
    assert (body["verdict"], body["mode"], body["engine_id"]) == ("not_applicable", "enforce", E1_ID)
    assert (body["window"], body["totals"], body["sources"], body["check_sha256"]) == (None, None, None, None)
    for bundle in world.one.gateways:
        del bundle["gateway"]["policyEngineConfiguration"]
    world.service.cache.clear()
    none = read(world, w.G1_ID, w.DEV1)
    assert (none["verdict"], none["mode"], none["engine_id"]) == ("not_applicable", "none", None)
    assert world.metrics.listed == [] and world.metrics.read == []
    # Twin: the same gateway while its engine only logs is read.
    assert read(fleet(monkeypatch, own(DENY_DECISIONS, 5.0)), w.G1_ID, w.DEV1)["verdict"] == "would_deny"


def test_a_check_is_kept_for_the_caches_lifetime_and_a_failed_read_is_not(monkeypatch):
    world = fleet(monkeypatch, own(ALLOW_DECISIONS, 8.0))
    first = read(world, w.G1_ID, w.DEV1)
    assert read(world, w.G1_ID, w.SECURITY) == first and len(world.metrics.listed) == 4
    read(world, w.G1_ID, w.DEV1, "days=1")  # another window is another read
    assert len(world.metrics.listed) == 8

    failing = fleet(monkeypatch, own(ALLOW_DECISIONS, 8.0))
    failing.metrics.fail["list_metrics"] = client_error("AccessDenied", "ListMetrics")
    refused = read(failing, w.G1_ID, w.DEV1)
    assert (refused["verdict"], refused["totals"], refused["check_sha256"]) == ("not_readable", None, None)
    assert refused["sources"] == {"metrics": "not_readable", "spans": "none"}
    assert refused["window"] == {"from": "2026-03-03T10:00:00Z", "to": "2026-03-10T10:00:00Z", "days": 7}
    assert refused["warnings"] == promotion.refused("AccessDenied") and len(refused["warnings"]) == 2
    # The cell redeploys its reader: the next request reads, and has a result.
    del failing.metrics.fail["list_metrics"]
    assert read(failing, w.G1_ID, w.DEV1)["verdict"] == "clean"
    # A failure of the data read is said the same way, with its own code and no advice that does not fit.
    failing.service.cache.clear()
    failing.metrics.fail["get_metric_data"] = client_error("ThrottlingException", "GetMetricData")
    throttled = read(failing, w.G1_ID, w.DEV1)
    assert (throttled["verdict"], throttled["warnings"]) == (
        "not_readable",
        ["The decision metrics could not be read (ThrottlingException)."],
    )


def test_two_gateways_that_share_an_engine_each_get_their_own_decisions(monkeypatch):
    """One policy engine can be attached to several gateways. Its metrics tell them apart, and so does what is kept."""
    world = fleet(
        monkeypatch,
        own(ALLOW_DECISIONS, 8.0),
        series(DENY_DECISIONS, WORLD_ECHO, 3.0, engine=E1_ID, gateway=w.HUB_ID),
        logging=(w.G1_ARN, w.HUB_ARN),
    )
    shared = next(b for b in world.one.gateways if b["gateway"]["gatewayArn"] == w.HUB_ARN)
    shared["gateway"]["policyEngineConfiguration"]["arn"] = w.E1_ARN
    first, second = read(world, w.G1_ID, w.SECURITY), read(world, w.HUB_ID, w.SECURITY)
    assert (first["verdict"], first["totals"]["allow"], first["totals"]["deny"]) == ("clean", 8, 0)
    assert (second["verdict"], second["totals"]["allow"], second["totals"]["deny"]) == ("would_deny", 0, 3)
    assert first["engine_id"] == second["engine_id"] == E1_ID and first["check_sha256"] != second["check_sha256"]
    # Asked again, in the other order, each still gets its own.
    assert read(world, w.HUB_ID, w.SECURITY) == second and read(world, w.G1_ID, w.SECURITY) == first


def test_a_cell_whose_reader_cannot_be_used_gives_no_result_and_no_error(monkeypatch):
    world = fleet(monkeypatch, own(ALLOW_DECISIONS, 8.0))
    world.get("/agents", w.DEV1)  # the inventory is loaded while the reader works
    world.clients.clients[(w.PLACE_ONE, "cloudwatch")] = client_error("AccessDenied", "AssumeRole")
    body = read(world, w.G1_ID, w.DEV1)
    assert (body["verdict"], body["warnings"][0]) == (
        "not_readable",
        "The decision metrics could not be read (AccessDenied).",
    )


def test_an_engine_outside_the_gateways_cell_is_not_read(monkeypatch):
    world = fleet(monkeypatch, own(ALLOW_DECISIONS, 8.0))
    elsewhere = w.E1_ARN.replace(w.PLACE_ONE, w.PLACE_TWO)
    next(b for b in world.one.gateways if b["gateway"]["gatewayArn"] == w.G1_ARN)["gateway"][
        "policyEngineConfiguration"
    ]["arn"] = elsewhere
    body = read(world, w.G1_ID, w.DEV1)
    assert (body["verdict"], body["sources"]) == ("not_readable", {"metrics": "not_readable", "spans": "none"})
    assert body["warnings"] == [
        "The policy engine is outside this gateway's cell, so its decision metrics are not read."
    ]
    assert world.metrics.listed == []


def test_the_decisions_of_a_gateway_the_caller_does_not_hold_are_not_read_for_it(monkeypatch):
    """ws1's agent links to the gateway of hub9. Its decision counts are those of every caller."""
    hub = (
        series(ALLOW_DECISIONS, WORLD_ECHO, 6.0, engine=HUB_ENGINE_ID, gateway=w.HUB_ID),
        series(DENY_DECISIONS, "tool-hidden___tool-hidden", 4.0, engine=HUB_ENGINE_ID, gateway=w.HUB_ID),
    )
    world = fleet(monkeypatch, *hub, logging=(w.HUB_ARN,))
    body = read(world, w.HUB_ID, w.DEV1)
    assert body == {
        "gateway_id": w.HUB_ID,
        "engine_id": None,
        "mode": "log_only",
        "window": None,
        "verdict": "not_readable",
        "totals": None,
        "tools": [],
        "tools_not_exercised": [],
        "sources": None,
        "check_sha256": None,
        "warnings": [promotion.REFERENCE],
    }
    assert world.metrics.listed == [] and world.metrics.read == []
    # Twins: a fleet reader, and someone who holds the gateway's tenant, read the check.
    whole = read(world, w.HUB_ID, w.SECURITY)
    assert (whole["verdict"], whole["engine_id"], whole["totals"]["deny"]) == ("would_deny", HUB_ENGINE_ID, 4)
    assert read(world, w.HUB_ID, w.DEV_ONE)["check_sha256"] == whole["check_sha256"]
    assert {asked["Dimensions"][0]["Value"] for asked in world.metrics.listed} == {HUB_ENGINE_ID}
    # A check a fleet reader caused to be kept is still not handed to the caller who does not hold it.
    assert read(world, w.HUB_ID, w.DEV1) == body
    # The same through the service bound to that caller's scope, with no route in between.
    scoped = world.service.for_scope(ReadScope(all_tenants=False, tenants=frozenset({"ws1"})))
    assert scoped.promotion_check(w.HUB_ID, 7).verdict == "not_readable"


def test_a_gateway_of_another_tenant_and_an_unknown_one_answer_alike(monkeypatch):
    world = fleet(monkeypatch, own(ALLOW_DECISIONS, 8.0))
    hidden = world.get(f"/mcp-servers/{w.G1_ID}/promotion-check", w.DEV2)
    unknown = world.get(f"/mcp-servers/{w.UNKNOWN_GATEWAY}/promotion-check", w.DEV2)
    assert hidden == unknown == (404, {"detail": "MCP server not found"})
    assert world.metrics.listed == []  # refused before any cell was asked
    assert world.get(f"/mcp-servers/{w.G1_ID}/promotion-check", w.DEV1)[0] == 200  # twin
    assert world.get(f"/mcp-servers/{w.G1_ID}/promotion-check", None)[0] == 401


# --- the documents ---------------------------------------------------------------------------------------


def test_the_documents_say_what_the_check_does():
    from pathlib import Path

    root = Path(__file__).resolve().parent.parent
    readme = " ".join((root / "README.md").read_text(encoding="utf-8").split())
    iam = " ".join((root / "IAM_ACTIONS.md").read_text(encoding="utf-8").split())
    section = readme.split("### The pre-promotion check", 1)[1].split("### What rests on documentation", 1)[0]
    # Every verdict has its row, in the order they are decided.
    verdicts = ("not_applicable", "not_readable", "no_traffic", "would_deny", "clean")
    assert re.findall(r"\| `([a-z_]+)` \|", section) == ["verdict", *verdicts]  # the heading, then the rows
    assert set(verdicts) == {
        promotion.NOT_APPLICABLE,
        promotion.NOT_READABLE,
        promotion.NO_TRAFFIC,
        promotion.WOULD_DENY,
        promotion.CLEAN,
    }
    # The metrics, the dimensions, the bounds and the sentence a reference gets are the code's own.
    for name in (*cloudwatch.POLICY_DECISION_METRICS, *cloudwatch.DECISION_DIMENSIONS):
        assert f"`{name}`" in section, name
    assert f"At most {cloudwatch.MAX_DECISION_SERIES:,} series of one metric are listed" in section
    assert f"last `days` days ({promotion.MIN_DAYS} to {promotion.MAX_DAYS})" in section
    assert f'"{promotion.REFERENCE}"' in section
    assert "`sources.spans` is always `none`" in section
    assert "| `/mcp-servers/{id}/promotion-check` |" in readme
    # The one action the check adds is in the cell reader's table, with what happens without it.
    row = next(
        line for line in (root / "IAM_ACTIONS.md").read_text().splitlines() if "`cloudwatch:ListMetrics` |" in line
    )
    assert "`/mcp-servers/{id}/promotion-check`" in row and "`not_readable`" in row
    assert "`ListMetrics` is the one action the promotion check adds" in iam
    assert "cloudwatch ListMetrics" not in iam  # no longer among the actions the code does not call
