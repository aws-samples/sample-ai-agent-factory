# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0
"""Live checks of billed cost in the Agent Factory Portal: the fleet's cost overview and the cost of one agent.

The portal shows what AWS bills for an agent, by the cost allocation tags
the blueprint puts on its resources. It never asks AWS Cost Explorer while
a person waits: every request to that service is billed, so a scheduled
collector asks, through a cost reader role in each account that deployed
one, and stores a snapshot. The portal's reads serve that snapshot and
nothing else. This module proves on a deployed portal that each figure says
what it rests on, that a figure that is not known is said to be not known
and is never shown as zero, that the fleet's overview is for the roles it is
for, and that an agent's cost is read by those who read the agent.

Every refusal has its positive twin in the same run:

  no token                              -> 401               a signed-in persona -> 200
  a user in no persona group            -> refused           (403 by the API, or 401 by the gateway
                                                              behind the distribution)
  the fleet's overview for security,
    sre, approver, developer, read-only -> 403               for finops and platform -> 200
  an agent's cost for a person who does
    not read the agent                  -> 404, as for an    for a person who reads it -> 200
                                           agent that does
                                           not exist
  a tag that is not an active cost
    allocation tag, or whose status is
    not known                           -> no figure (null,  an active tag -> what carries a value of
                                           never 0)             it and what carries none add up to
                                                                the total
  an account that deployed no cost
    reader                              -> named as such,    an account with one -> its state, and
                                           and its agents       its totals when it was read
                                           say so
  an account that could not be read     -> its state and     an account that was read -> `ok` and
                                           the reason, no       two totals
                                           figure
  a budget that does not exist          -> `not_found`, no   a budget that was read -> its limit and
                                           figure               what was spent against it
  any number of reads of the portal     -> the snapshot is   one run of the collector (opt-in) -> a
                                           the same one         snapshot newer than the run's start

WHAT IT CHANGES. Nothing but its own users, unless it is asked to: eight
users whose names carry a per-run marker are created and exactly those are
deleted. They are on record in a state file before they are created
(portal-live-recover-cost-<run>.json in the report directory); after
`kill -9`: python3 tests/integration/portal_live_recover.py <state file> --execute

TWO STEPS ARE BILLED BY AWS COST EXPLORER, and each is opt-in by a variable
of its own. Every request to its API is billed, and so is each page of an
answer.

  PORTAL_COST_COLLECT=1   invokes the cost collector once, with the Platform
                          credentials, as its schedule does: three requests
                          for each account with a cost reader (more for an
                          account with more tag values than a page holds),
                          and one for the tag status where the payer account
                          is read. The snapshot is replaced by the run's, as
                          by any scheduled run: there is nothing to put back.
  PORTAL_COST_COMPARE=1   asks AWS Cost Explorer for the totals of the
                          Platform account and of the cell account directly,
                          with the collector's own filter, and compares them
                          with what the portal shows for those accounts: one
                          request with the Platform credentials and two with
                          the cell's. The second asks the cell account the
                          same without the linked-account part of the
                          filter: in a member account it must change nothing.

What the deployment is expected to show is named with the variables below.
Without them the module checks the rules on whatever the snapshot holds:
tags that were activated days ago and carry little or no cost yet, no
budget, an account without the role and a snapshot that was never collected
are all states the portal must say, and the module passes on each of them.

Configuration: the variables of test_agent_factory_portal.py, plus

  PORTAL_COST=1                       opt in to this module
  PORTAL_COST_EXPECT_STATE            optional: the state of the overview (ok, stale,
                                      never_collected, disabled or snapshot_unreadable)
  PORTAL_COST_EXPECT_TAGS             optional: the status each tag must have, as JSON, for
                                      example {"agent-id": "active", "tenant-id": "active"}
  PORTAL_COST_EXPECT_TAG_SOURCE       optional: where every tag status must be from (payer,
                                      inferred or none)
  PORTAL_COST_EXPECT_ACTIVE_SINCE     optional: the day the payer account activated the tags,
                                      as YYYY-MM-DD
  PORTAL_COST_EXPECT_ACCOUNTS         optional: the state each account with a cost reader must
                                      have, as JSON keyed by its alias, for example
                                      {"workstream-ws2": "ok"}
  PORTAL_COST_EXPECT_WITHOUT_READER   optional: the aliases of the accounts that must be named
                                      as having no cost reader, comma separated
  PORTAL_COST_EXPECT_BUDGETS          optional: the state every budget must have (ok, not_found,
                                      not_permitted or error)
  PORTAL_COST_AGENT_ID                optional: an agent (its id in GET /agents) whose cost
                                      state is expected
  PORTAL_COST_EXPECT_AGENT_STATE      optional, with the one above: that state
  PORTAL_STACK_NAME                   optional (default AgenticAI-AgentFactoryPortal-<environment>)
  PORTAL_LIVE_REPORT_DIR              optional: where the run's figures and its state file
                                      are written (default: the temporary directory)

The Platform credentials need, beyond those of the other modules, only for
the collection: cloudformation:DescribeStacks on the portal stack and
lambda:InvokeFunction on its cost collector; and only for the comparison:
ce:GetCostAndUsage, as do the cell credentials.
"""
from __future__ import annotations

import collections
import datetime as dt
import importlib.util
import json
import os
import re
import sys
import time
import uuid
from pathlib import Path

import pytest

pytestmark = pytest.mark.integration

API = os.environ.get("PORTAL_API_BASE_URL", "").rstrip("/")
if not API or os.environ.get("PORTAL_COST") != "1":
    pytest.skip("PORTAL_API_BASE_URL and PORTAL_COST=1 are not set", allow_module_level=True)

_SPEC = importlib.util.spec_from_file_location("portal_live_support", Path(__file__).with_name("portal_live_support.py"))
support = importlib.util.module_from_spec(_SPEC)
sys.modules["portal_live_support"] = support
_SPEC.loader.exec_module(support)

REGION = support.required("PORTAL_REGION")
POOL = support.required("PORTAL_USER_POOL_ID")
CLIENT = support.required("PORTAL_CLIENT_ID")
ENVIRONMENT = os.environ.get("PORTAL_ENVIRONMENT", "nonprod")
STACK = os.environ.get("PORTAL_STACK_NAME") or f"AgenticAI-AgentFactoryPortal-{ENVIRONMENT}"
COLLECT = support.opted_in("PORTAL_COST_COLLECT")
COMPARE = support.opted_in("PORTAL_COST_COMPARE")

SUMMARY_STATES = ("ok", "stale", "never_collected", "disabled", "snapshot_unreadable")
# The states in which the snapshot of a finished run is shown.
COLLECTED = ("ok", "stale")
ACCOUNT_STATES = ("ok", "role_missing", "cost_explorer_denied", "data_unavailable", "error", "not_reached", "not_collected")
TAG_KEYS = ("agent-id", "tenant-id", "application-id", "cost-centre", "environment")
# The tags cost is grouped by, with the name each has in `allocation`. The fifth is reported with its status only.
ALLOCATION = {"agent": "agent-id", "tenant": "tenant-id", "application": "application-id", "cost_centre": "cost-centre"}
TAG_STATUSES = ("active", "inactive", "not_seen", "unknown")
# Where a status can be from, and which statuses it can then be.
TAG_SOURCES = {"payer": ("active", "inactive", "not_seen"), "inferred": ("active",), "none": ("unknown",)}
BUDGET_STATES = ("ok", "not_found", "not_permitted", "error")
AGENT_STATES = (
    "ok", "no_spend", "disabled", "never_collected", "snapshot_unreadable", "no_runtime", "runtime_not_read",
    "no_cost_reader", "account_unreadable", "untagged", "tag_not_active", "tag_status_unknown",
)  # fmt: skip
EXCLUDED = ["Credit", "Refund", "Tax"]


def _expected(name: str, allowed: tuple[str, ...]) -> str:
    value = os.environ.get(name, "")
    if value and value not in allowed:
        raise RuntimeError(f"live mode: {name} must be one of {', '.join(allowed)}")
    return value


def _expected_map(name: str, keys: tuple[str, ...] | None, values: tuple[str, ...]) -> dict:
    found = json.loads(os.environ.get(name) or "{}")
    if not isinstance(found, dict) or (keys is not None and set(found) - set(keys)) or set(found.values()) - set(values):
        raise RuntimeError(f"live mode: {name} must map {', '.join(keys) if keys else 'names'} to one of {', '.join(values)}")
    return found


EXPECT_STATE = _expected("PORTAL_COST_EXPECT_STATE", SUMMARY_STATES)
EXPECT_TAGS = _expected_map("PORTAL_COST_EXPECT_TAGS", TAG_KEYS, TAG_STATUSES)
EXPECT_TAG_SOURCE = _expected("PORTAL_COST_EXPECT_TAG_SOURCE", tuple(TAG_SOURCES))
EXPECT_ACTIVE_SINCE = os.environ.get("PORTAL_COST_EXPECT_ACTIVE_SINCE", "")
if EXPECT_ACTIVE_SINCE:
    dt.date.fromisoformat(EXPECT_ACTIVE_SINCE)
EXPECT_ACCOUNTS = _expected_map("PORTAL_COST_EXPECT_ACCOUNTS", None, ACCOUNT_STATES)
EXPECT_WITHOUT_READER = [alias.strip() for alias in os.environ.get("PORTAL_COST_EXPECT_WITHOUT_READER", "").split(",") if alias.strip()]
EXPECT_BUDGETS = _expected("PORTAL_COST_EXPECT_BUDGETS", BUDGET_STATES)
AGENT_ID = os.environ.get("PORTAL_COST_AGENT_ID", "")
EXPECT_AGENT_STATE = _expected("PORTAL_COST_EXPECT_AGENT_STATE", AGENT_STATES)
if EXPECT_AGENT_STATE and not AGENT_ID:
    raise RuntimeError("live mode: PORTAL_COST_EXPECT_AGENT_STATE needs PORTAL_COST_AGENT_ID")

RUN = uuid.uuid4().hex[:10]
MARKER = f"portal-live-{RUN}"
GROUPS = {
    "finops": "finops",
    "platform": "platform-engineering",
    "security": "security-and-risk",
    "sre": "platform-sre",
    "approver": "human-approvers",
    "developer": "product-teams",
    "readonly": "portal-readonly",
    "nogroup": None,
}
# Who is shown the fleet's cost, and who is not. Everybody who reads an agent is shown that agent's cost.
OVERVIEW_ROLES = ("finops", "platform")
NOT_OVERVIEW_ROLES = ("security", "sre", "approver", "developer", "readonly")
# A figure of the portal is in US dollars with six decimal places. Sums of such figures agree to this.
CLOSE = 0.00001
# What "to the cent" means when the portal's figure is compared with the service's own.
CENT = 0.005
# No answer names an account: an account id is masked to its last four digits.
_ACCOUNT = re.compile(r"(?<![0-9A-Za-z])\d{12}(?![0-9A-Za-z])")
_MONTH = re.compile(r"\d{4}-\d{2}")
# How many agents are looked at.
LOOKED_AT = 40
# The collector's own limit is two minutes. Its answer is waited for a little longer, and it is never asked twice.
COLLECTOR_ANSWERS_WITHIN_SECONDS = 150
# Each instance of the portal's function keeps what it read of the snapshot for this long (PORTAL_CACHE_TTL_SECONDS
# of the portal stack), so for that long after a collection two reads can still show two snapshots.
KEPT_FOR_SECONDS = 30
# How much longer than that a new snapshot may take to be shown.
SHOWN_WITHIN_SECONDS = 30


def _get(path: str, token=None):
    """One read through the helper every live module uses: (status, body)."""
    return support.api_call(API, "GET", path, token, tries=3)


@pytest.fixture(scope="module")
def live(request, platform_session):
    """Eight signed-in people, the Platform session an opt-in step uses, and the run's figures."""

    def say(text: str) -> None:
        support.announce(request.config, text)

    report: dict = {"run": MARKER, "checks": {}}
    with support.signed_in("cost", MARKER, API, REGION, POOL, CLIENT, platform_session, GROUPS, say) as personas:
        tokens = {persona: personas.token(persona) for persona in GROUPS}
        try:
            yield {"tokens": tokens, "session": platform_session, "say": say, "report": report["checks"]}
        finally:
            support.write_report("cost", report)


def _summary(live, persona: str = "finops") -> dict:
    status, body = _get("/cost/summary", live["tokens"][persona])
    assert status == 200, (persona, status, body)
    assert body["state"] in SUMMARY_STATES, body["state"]
    return body


def _instant(text: str) -> dt.datetime:
    return dt.datetime.fromisoformat(text.replace("Z", "+00:00"))


def _close(left: float | None, right: float | None, by: float = CLOSE) -> bool:
    return left is not None and right is not None and abs(left - right) <= by


def test_the_fleets_cost_is_shown_to_the_finops_and_platform_roles_and_to_no_other(live):
    tokens = live["tokens"]
    path = "/cost/summary"
    assert _get(path)[0] == 401
    assert _get(path, "a.b.c")[0] == 401
    # Refused by the API (403) where it is reached directly, and by the gateway (401) behind the
    # distribution: a person the profile read refuses is never handed a caller key.
    assert _get(path, tokens["nogroup"])[0] == support.refusal_without_a_role(API, tokens["finops"])
    refused = {}
    for persona in NOT_OVERVIEW_ROLES:
        status, body = _get(path, tokens[persona])
        assert status == 403 and isinstance(body, dict), (persona, status, body)
        # The refusal names the two roles the overview is for.
        assert "finops" in str(body.get("detail")) and "platform" in str(body.get("detail")), (persona, body)
        refused[persona] = body["detail"]
    assert len(set(refused.values())) == 1, f"the refusal is worded differently for different roles: {refused}"
    shown = {persona: _summary(live, persona) for persona in OVERVIEW_ROLES}
    # Both read the fleet, and both are shown the same snapshot.
    for persona in OVERVIEW_ROLES:
        assert shown[persona]["read_scope"]["mode"] == "fleet", (persona, shown[persona]["read_scope"])
    assert shown["finops"]["collected_at"] == shown["platform"]["collected_at"], "two roles were shown two snapshots"
    # What a person is told of themselves is what the route then does: the web application offers the page by it.
    for persona in (*OVERVIEW_ROLES, *NOT_OVERVIEW_ROLES):
        status, me = _get("/users/me", tokens[persona])
        assert status == 200 and me["can_read_fleet_cost"] is (persona in OVERVIEW_ROLES), (persona, status, me.get("can_read_fleet_cost"))
    live["report"]["roles"] = {"refused": sorted(refused), "refusal": next(iter(refused.values())), "shown": list(OVERVIEW_ROLES)}


def _collector(live) -> str:
    """The name of the cost collector function, from the portal stack."""
    cloudformation = live["session"].client("cloudformation", region_name=REGION)
    name = support.stack_outputs(cloudformation, STACK).get("PortalCostCollectorFunctionName")
    if not name:
        raise RuntimeError(
            f"the stack {STACK} has no output PortalCostCollectorFunctionName: the portal stage is deployed without billed cost (agenticai/portalCost)"
        )
    return name


def test_one_run_of_the_collector_stores_the_snapshot_the_overview_shows(live):
    if not COLLECT:
        pytest.skip("PORTAL_COST_COLLECT=1 is not set: the collector is not run (each run is billed by AWS Cost Explorer)")
    from botocore.config import Config

    before = _summary(live)
    assert before["state"] != "disabled", "billed cost is not switched on in this deployment: there is no collector to run"
    name = _collector(live)
    # One invocation and never a second: the SDK would otherwise send the request again when the
    # answer takes longer than its default wait, and each run is billed.
    patient = Config(read_timeout=COLLECTOR_ANSWERS_WITHIN_SECONDS, connect_timeout=10, retries={"total_max_attempts": 1})
    functions = live["session"].client("lambda", region_name=REGION, config=patient)
    live["say"](f"running the cost collector once ({name}); AWS Cost Explorer bills each of its requests")
    try:
        answered = functions.invoke(FunctionName=name, InvocationType="RequestResponse", Payload=b"{}")
    except Exception as error:  # noqa: BLE001
        if support.error_code(error) != "TooManyRequestsException":
            raise
        # It runs one at a time: a run is under way (its schedule, or somebody else). That run is the collection.
        live["say"]("the collector is running already: waiting for that run instead of starting another")
        answered = None
    if answered is not None:
        payload = json.loads(answered["Payload"].read() or b"null")
        assert not answered.get("FunctionError"), f"the collector failed: {support.redact(json.dumps(payload))[:600]}"
        # What a run says of itself: how many accounts it read and how, how the tag status was read, and what it asked.
        assert set(payload) >= {"accounts", "outcomes", "tag_status", "requests"}, payload
        assert sum(payload["outcomes"].values()) == payload["accounts"] and set(payload["outcomes"]) <= set(ACCOUNT_STATES), payload
        live["report"]["collector"] = payload
        live["collector"] = payload

    def newer() -> dict | None:
        # Newer than what was shown before the run, by the snapshot's own clock: this machine's clock plays no part.
        shown = _summary(live)
        new = shown["state"] in COLLECTED and shown["collected_at"] and (before["collected_at"] is None or shown["collected_at"] > before["collected_at"])
        return shown if new else None

    # A run that answered has stored its snapshot. One that was under way already is given the collector's own limit to end.
    patience = KEPT_FOR_SECONDS + SHOWN_WITHIN_SECONDS + (0 if answered is not None else COLLECTOR_ANSWERS_WITHIN_SECONDS)
    shown = support.wait_until(newer, timeout=patience, every=min(10, patience / 3))
    assert shown, f"the collector was run and the overview shows no snapshot newer than the one before: {_summary(live)['state']}"
    assert shown["state"] == "ok", "a snapshot that was just collected is said to be stale"
    if answered is not None:
        # The run and the overview speak of the same accounts, each in the same state.
        states = collections.Counter(account["state"] for account in shown["accounts"] if account["state"] != "not_collected")
        assert dict(states) == payload["outcomes"], (dict(states), payload["outcomes"])
        if payload["tag_status"] == "ok":
            assert {tag["source"] for tag in shown["tags"]} == {"payer"}, "the payer account was read and a tag status is not from it"
    live["collected_at"] = shown["collected_at"]
    # From here on every instance of the portal's function shows this snapshot: what one of them kept from before is let go.
    time.sleep(KEPT_FOR_SECONDS + 5)


def _check_accounts(summary: dict) -> list[dict]:
    """What the accounts of the overview must hold, whatever their state. The ones that were read."""
    read = []
    assert len({account["account_alias"] for account in summary["accounts"]}) == len(summary["accounts"]), "an account is listed twice"
    for account in summary["accounts"]:
        assert account["state"] in ACCOUNT_STATES, account
        # An account is named by its alias and by the last four digits of its id, never by the id.
        assert re.fullmatch(r"\*{8}\d{4}", account["account"]), account["account"]
        assert isinstance(account["cells"], list) and all(cell.count("/") == 2 for cell in account["cells"]), account["cells"]
        figures = (account["month_to_date_usd"], account["previous_month_usd"])
        if account["state"] == "ok":
            assert all(isinstance(figure, (int, float)) for figure in figures) and account["detail"] is None and account["collected_at"], account
            read.append(account)
        else:
            # An account that was not read says why, and has no figure: not even a zero.
            assert figures == (None, None) and isinstance(account["detail"], str) and account["detail"], account
    return read


def _check_tags(summary: dict) -> dict[str, dict]:
    """What the tag rows of a collected overview must hold. The rows by key."""
    assert [tag["key"] for tag in summary["tags"]] == list(TAG_KEYS), [tag["key"] for tag in summary["tags"]]
    tags = {tag["key"]: tag for tag in summary["tags"]}
    for key, tag in tags.items():
        assert tag["source"] in TAG_SOURCES and tag["status"] in TAG_SOURCES[tag["source"]], tag
        # Only the payer account can say that a tag is not active. Without it a tag is active or not known.
        assert (tag["what_to_do"] is None) == (tag["status"] == "active"), tag
        assert tag["grouped"] == (key in ALLOCATION.values()), tag
        if tag["active_since"] is not None:
            assert tag["status"] == "active" and tag["source"] == "payer", tag
            _instant(tag["active_since"])
    return tags


def _check_allocation(summary: dict, tags: dict[str, dict], read: list[dict]) -> None:
    """A tag that is not active has no figure. For an active one, what carries a value and what carries none are the total."""
    assert set(summary["allocation"]) == set(ALLOCATION), sorted(summary["allocation"])
    total = summary["totals"]["month_to_date_usd"]
    for name, key in ALLOCATION.items():
        allocation = summary["allocation"][name]
        assert allocation["tag_key"] == key, allocation
        figures = [allocation[field] for field in ("allocated_usd", "unallocated_usd", "not_read_usd", "coverage_pct")]
        active = bool(tags) and tags[key]["status"] == "active" and bool(read)
        assert allocation["available"] is active, (name, allocation["available"], tags.get(key, {}).get("status"))
        rows = summary[f"by_{name}"]
        if not active:
            # Not active, or not known to be: no figure at all, and no row. A zero would say that nothing was spent.
            assert figures == [None, None, None, None] and rows == [], (name, allocation, rows)
            continue
        allocated, unallocated, not_read, coverage = figures
        assert _close(allocated + unallocated + not_read, total, 3 * CLOSE), (name, allocation, total)
        assert not_read >= 0 and (not_read == 0 or summary["truncated"]), (name, allocation)
        if total > 0:
            assert coverage is not None and abs(coverage - 100 * allocated / total) <= 0.11, (name, allocation, total)
        else:
            assert coverage is None, (name, allocation)
        # The rows of the tag are what carries a value of it: with the row "other", all of it.
        assert _close(sum(row["month_to_date_usd"] for row in rows), allocated, CLOSE * (len(rows) + 1)), (name, allocated, rows)
        folded = [row for row in rows if row["folded"]]
        assert len(folded) <= (len(read) if name == "agent" else 1), (name, folded)
        if folded:
            assert summary["truncated"] and all((row["agent_tag"] if name == "agent" else row["value"]) == "other" for row in folded), (name, folded)


def test_the_overview_says_what_each_figure_rests_on_and_a_figure_that_is_not_known_is_never_a_zero(live):
    summary = _summary(live)
    state = summary["state"]
    live["report"]["overview"] = {"state": state, "detail": summary["detail"], "collected_at": summary["collected_at"]}
    if EXPECT_STATE:
        assert state == EXPECT_STATE, (state, summary["detail"])
    # What every answer says, whatever its state: what is counted, in what, and that it lags.
    assert (summary["currency"], summary["metric"], summary["excludes"]) == ("USD", "UnblendedCost", EXCLUDED), summary
    assert summary["lag_note"] and (summary["detail"] is None) == (state == "ok"), summary["detail"]
    text = json.dumps(summary)
    assert not _ACCOUNT.search(text), "the overview names an account by its id"
    # How many Runtimes carry each tag is read from the Runtimes, and is there whatever the state of the snapshot.
    coverage = summary["resource_tag_coverage"]
    assert set(coverage["by_key"]) == set(TAG_KEYS), sorted(coverage["by_key"])
    for key, counted in coverage["by_key"].items():
        assert counted["tagged"] + counted["untagged"] == coverage["runtimes_readable"], (key, counted, coverage["runtimes_readable"])
    live["report"]["resource_tag_coverage"] = coverage
    if state not in COLLECTED:
        # Nothing was collected, or it cannot be read: no figure, no account and no tag status is made up.
        assert summary["collected_at"] is None and summary["interval_hours"] is None and summary["month"] is None, summary
        assert summary["accounts"] == [] and summary["tags"] == [] and summary["budgets"] == [] and summary["by_agent"] == [], summary
        assert summary["totals"] == {"month_to_date_usd": None, "previous_month_usd": None}, summary["totals"]
        _check_allocation(summary, {}, [])
        if state == "disabled":
            assert summary["accounts_without_cost_reader"] == [], summary["accounts_without_cost_reader"]
        return
    assert summary["collected_at"] and isinstance(summary["interval_hours"], int) and summary["interval_hours"] >= 1, summary
    assert _MONTH.fullmatch(summary["month"]) and _MONTH.fullmatch(summary["previous_month"]) and summary["previous_month"] < summary["month"], summary
    age = dt.datetime.now(dt.timezone.utc) - _instant(summary["collected_at"])  # noqa: UP017 - also on a Python older than 3.11
    # Stale is said from twice the collector's interval on, and not before.
    if abs(age.total_seconds() - 2 * 3600 * summary["interval_hours"]) > 300:
        assert (state == "stale") == (age.total_seconds() > 2 * 3600 * summary["interval_hours"]), (state, age, summary["interval_hours"])
    read = _check_accounts(summary)
    tags = _check_tags(summary)
    live["report"]["accounts"] = {account["account_alias"]: account["state"] for account in summary["accounts"]}
    live["report"]["tags"] = {key: {"status": tag["status"], "source": tag["source"], "active_since": tag["active_since"]} for key, tag in tags.items()}
    totals = summary["totals"]
    if read:
        # The totals are the accounts that were read, and no other.
        for field in ("month_to_date_usd", "previous_month_usd"):
            assert _close(totals[field], sum(account[field] for account in read), CLOSE * (len(read) + 1)), (field, totals, read)
    else:
        assert totals == {"month_to_date_usd": None, "previous_month_usd": None}, totals
    not_read = [account for account in summary["accounts"] if account["state"] != "ok"]
    assert bool(not_read) == any("gave no figures" in warning for warning in summary["warnings"]), (len(not_read), summary["warnings"])
    _check_allocation(summary, tags, read)
    live["report"]["allocation"] = summary["allocation"]
    live["report"]["totals"] = totals
    # A tag that became active within the months the snapshot covers: it is said from which day cost can carry it.
    first_day = f"{summary['previous_month']}-01"
    for key in ALLOCATION.values():
        since = tags[key]["active_since"]
        if since and since[:10] > first_day:
            assert any(key in warning and since[:10] in warning for warning in summary["warnings"]), (key, since, summary["warnings"])
    # A row of cost names an agent only when exactly one agent carries its two tags in its account.
    listed = {account["account_alias"] for account in read}
    for row in summary["by_agent"]:
        assert row["account_alias"] in listed and row["agent_tag"], row
        assert not (row["folded"] and (row["agent_ref"] or row["tenant_tag"])), row
    if EXPECT_TAGS:
        assert {key: tags[key]["status"] for key in EXPECT_TAGS} == EXPECT_TAGS, live["report"]["tags"]
    if EXPECT_TAG_SOURCE:
        assert {tag["source"] for tag in tags.values()} == {EXPECT_TAG_SOURCE}, live["report"]["tags"]
    if EXPECT_ACTIVE_SINCE:
        since = {key: (tag["active_since"] or "")[:10] for key, tag in tags.items() if tag["status"] == "active"}
        assert since and set(since.values()) == {EXPECT_ACTIVE_SINCE}, since
    if EXPECT_ACCOUNTS:
        assert {alias: live["report"]["accounts"].get(alias) for alias in EXPECT_ACCOUNTS} == EXPECT_ACCOUNTS, live["report"]["accounts"]


def test_a_budget_says_whether_it_was_found_and_shows_figures_only_when_it_was_read(live):
    summary = _summary(live)
    if summary["state"] not in COLLECTED:
        pytest.skip(f"the overview's state is {summary['state']}: no budget was read")
    listed = {account["account_alias"] for account in summary["accounts"]}
    counted = collections.Counter()
    for budget in summary["budgets"]:
        assert budget["state"] in BUDGET_STATES and budget["account_alias"] in listed and budget["tenant_id"] and budget["environment"], budget
        # The budget of a tenant in an environment has the name the blueprint gives it. No other budget is asked for.
        assert budget["name"] == f"agenticai-{budget['environment']}-{budget['tenant_id']}", budget["name"]
        figures = [budget[field] for field in ("limit_usd", "actual_usd", "forecast_usd", "used_pct")]
        if budget["state"] != "ok":
            # Not found, not permitted or not readable: said, with the reason, and no figure.
            assert figures == [None, None, None, None] and budget["note"], budget
            assert (budget["error_code"] is None) == (budget["state"] == "not_found"), budget
        elif budget["limit_usd"] is not None:
            assert budget["actual_usd"] is not None and budget["limit_usd"] >= 0, budget
            if budget["filter_tag_status"] in ("inactive", "not_seen", "unknown"):
                # A budget that filters on a tag that is not active counts nothing, and the portal says so beside it.
                assert budget["note"] and budget["filter_tag_key"], budget
        counted[budget["state"]] += 1
    live["report"]["budgets"] = dict(counted)
    # One budget is asked for each tenant and environment of the cells of an account that was read.
    read = [account for account in summary["accounts"] if account["state"] == "ok"]
    for account in read:
        wanted = {(cell.split("/")[0], cell.split("/")[2]) for cell in account["cells"]}
        asked = {(budget["tenant_id"], budget["environment"]) for budget in summary["budgets"] if budget["account_alias"] == account["account_alias"]}
        assert asked == wanted, (account["account_alias"], sorted(asked), sorted(wanted))
    if EXPECT_BUDGETS:
        assert summary["budgets"] and set(counted) == {EXPECT_BUDGETS}, dict(counted)


def _agent_cost(agent_id: str, token) -> dict:
    status, body = _get(f"/cost/agents/{agent_id}", token)
    assert status == 200, (agent_id, status, body)
    assert body["agent_id"] == agent_id and body["state"] in AGENT_STATES, body
    return body


def _check_agent_cost(cost: dict, agent: dict, summary: dict) -> None:
    """What the cost of one agent must hold, beside the agent and the overview it is read from."""
    state = cost["state"]
    assert cost["detail"] and cost["basis"] and cost["lag_note"], cost
    assert not _ACCOUNT.search(json.dumps(cost)), f"the cost of {agent['id']} names an account by its id"
    assert (cost["tag"]["key"], cost["tenant_tag"]["key"]) == ("agent-id", "tenant-id"), cost
    figures = (cost["month_to_date_usd"], cost["previous_month_usd"])
    if state == "ok":
        # Figures, the tags they are attributed by, and the days of the last month, or none where they were not kept whole.
        assert all(isinstance(figure, (int, float)) for figure in figures) and cost["tag"]["value"] and cost["collected_at"], cost
        assert len(cost["daily"]) in (0, 30) and [day["date"] for day in cost["daily"]] == sorted(day["date"] for day in cost["daily"]), cost["daily"]
    else:
        # Every other state says why there is no figure, and none of them shows one: no zero, and no day.
        assert figures == (None, None) and cost["daily"] == [], (agent["id"], state, figures)
    assert (cost["tag_shared_with"] is None) == (cost["tag"]["value"] is None), cost
    if summary["state"] in ("disabled", "never_collected", "snapshot_unreadable"):
        assert state == summary["state"], (agent["id"], state, summary["state"])
        return
    if state in ("no_runtime", "runtime_not_read"):
        return
    without = set(summary["accounts_without_cost_reader"])
    states = {account["account"][-4:]: account["state"] for account in summary["accounts"]}
    last_four = (agent.get("account_id") or "")[-4:]
    if last_four and last_four not in states:
        # The account of the agent's Runtime has no cost reader: said, and nothing of a collection is claimed.
        assert state == "no_cost_reader" and cost["collected_at"] is None and cost["stale"] is False, (agent["id"], cost)
        assert not agent.get("account_alias") or agent["account_alias"] in without, (agent["account_alias"], sorted(without))
        return
    assert state != "no_cost_reader", (agent["id"], "its account has a cost reader")
    if last_four and states[last_four] != "ok":
        assert state in ("account_unreadable", "never_collected"), (agent["id"], state, states[last_four])
        return
    tags = {tag["key"]: tag["status"] for tag in summary["tags"]}
    if state == "tag_not_active":
        assert {"inactive", "not_seen"} & {tags["agent-id"], tags["tenant-id"]}, (agent["id"], tags)
    elif state == "tag_status_unknown":
        assert "unknown" in (tags["agent-id"], tags["tenant-id"]), (agent["id"], tags)
    elif state in ("ok", "no_spend"):
        assert tags["agent-id"] == "active" and cost["tag"]["value"], (agent["id"], tags, cost["tag"])
        rows = [row for row in summary["by_agent"] if row["agent_ref"] == agent["id"]]
        if state == "no_spend":
            # No cost carries the agent's two tags, which is an answer: the tags are active.
            assert rows == [], (agent["id"], rows)
        elif cost["tag_shared_with"] == 0 and cost["collected_at"] <= (summary["collected_at"] or ""):
            # The agent's figure is the row of the overview that names it.
            assert len(rows) == 1 and _close(rows[0]["month_to_date_usd"], cost["month_to_date_usd"]), (agent["id"], rows, figures)


def test_an_agents_cost_says_what_its_figures_mean_and_is_read_by_those_who_read_the_agent(live):
    tokens = live["tokens"]
    summary = _summary(live)
    status, agents = _get("/agents", tokens["security"])
    assert status == 200 and agents, (status, agents)
    unknown = _get(f"/cost/agents/no-such-agent-{RUN}", tokens["security"])
    assert unknown[0] == 404, unknown
    first = agents[0]["id"]
    assert _get(f"/cost/agents/{first}")[0] == 401
    assert _get(f"/cost/agents/{first}", tokens["nogroup"])[0] == support.refusal_without_a_role(API, tokens["security"])
    counted = collections.Counter()
    named = [agent for agent in agents if agent["id"] == AGENT_ID]
    if AGENT_ID:
        assert named, f"PORTAL_COST_AGENT_ID names {AGENT_ID}, which is not an agent security reads"
    for agent in (named + [agent for agent in agents if agent["id"] != AGENT_ID])[:LOOKED_AT]:
        cost = _agent_cost(agent["id"], tokens["security"])
        _check_agent_cost(cost, agent, summary)
        counted[cost["state"]] += 1
        if agent["id"] == AGENT_ID:
            live["report"]["agent"] = {key: cost[key] for key in ("state", "detail", "collected_at", "stale", "tag_shared_with")}
            if EXPECT_AGENT_STATE:
                assert cost["state"] == EXPECT_AGENT_STATE, (cost["state"], cost["detail"])
    live["report"]["agents"] = dict(counted)
    # The same for everybody who reads the agent, whatever the role: the fleet's overview is not needed for it.
    seen = 0
    for persona in ("developer", "readonly", "approver"):
        status, mine = _get("/agents", tokens[persona])
        assert status == 200, (persona, status, mine)
        held = {agent["id"] for agent in mine}
        for agent in [agent for agent in agents if agent["id"] in held][:5]:
            cost = _agent_cost(agent["id"], tokens[persona])
            fleet = _agent_cost(agent["id"], tokens["security"])
            # How many other Runtimes share the tags is counted among the Runtimes each caller reads; the figures are the same.
            for key in ("state", "month_to_date_usd", "previous_month_usd", "collected_at", "tag"):
                assert cost[key] == fleet[key], (persona, agent["id"], key, cost[key], fleet[key])
        others = [agent for agent in agents if agent["id"] not in held]
        if others:
            seen += 1
            # An agent of a tenant the caller does not hold: answered exactly as an agent that does not exist.
            answer = _get(f"/cost/agents/{others[0]['id']}", tokens[persona])
            assert answer == _get(f"/cost/agents/no-such-agent-{RUN}", tokens[persona]) and answer[0] == 404, (persona, answer)
            # Twin: security reads the cost of the same agent.
            assert _get(f"/cost/agents/{others[0]['id']}", tokens["security"])[0] == 200
    live["report"]["scoped_personas"] = seen
    if not seen:
        pytest.skip("the product-teams, portal-readonly and human-approvers groups read every agent of this deployment")


def test_an_account_without_a_cost_reader_is_named_and_an_account_with_one_is_not(live):
    summary = _summary(live)
    if summary["state"] == "disabled":
        pytest.skip("billed cost is not switched on in this deployment")
    without, listed = summary["accounts_without_cost_reader"], [account["account_alias"] for account in summary["accounts"]]
    live["report"]["accounts_without_cost_reader"] = without
    assert without == sorted(set(without)) and not set(without) & set(listed), (without, listed)
    assert not [alias for alias in without if _ACCOUNT.search(alias)], without
    if EXPECT_WITHOUT_READER:
        assert sorted(without) == sorted(EXPECT_WITHOUT_READER), without
    status, agents = _get("/agents", live["tokens"]["security"])
    assert status == 200, (status, agents)
    said = collections.Counter()
    for agent in [agent for agent in agents if agent.get("account_alias") in without][:10]:
        state = _agent_cost(agent["id"], live["tokens"]["security"])["state"]
        if summary["state"] in COLLECTED:
            assert state in ("no_cost_reader", "no_runtime", "runtime_not_read"), (agent["id"], agent["account_alias"], state)
        else:
            # Before the first collection, and while the snapshot cannot be read, every agent says that and nothing else.
            assert state == summary["state"], (agent["id"], state, summary["state"])
        said[state] += 1
    # Twin: an agent of an account with a cost reader never says that there is none.
    for agent in [agent for agent in agents if agent.get("account_alias") in listed][:10]:
        assert _agent_cost(agent["id"], live["tokens"]["security"])["state"] != "no_cost_reader", agent["id"]
    live["report"]["agents_of_accounts_without_cost_reader"] = dict(said)
    if EXPECT_WITHOUT_READER and not said:
        pytest.skip("no agent that security reads runs in an account without a cost reader")


def test_the_totals_of_an_account_are_what_aws_cost_explorer_says_of_it(live, workload_session):
    if not COMPARE:
        pytest.skip("PORTAL_COST_COMPARE=1 is not set: AWS Cost Explorer is not asked (each request is billed)")
    summary = _summary(live)
    assert summary["state"] in COLLECTED, f"there is no snapshot to compare: {summary['state']}"
    # What the collector asks, read from the product and not repeated here: the same filter, metric and days.
    costexplorer, collector = support.product("portal_api.aws.costexplorer"), support.product("portal_api.cost.collector")
    when = collector.periods(dt.datetime.now(dt.timezone.utc).date())  # noqa: UP017 - also on a Python older than 3.11
    if (when.previous_month, when.month) != (summary["previous_month"], summary["month"]):
        pytest.skip(f"the snapshot is of {summary['month']} and today is in {when.month}: collect again, then compare")
    fresh = COLLECT and live.get("collected_at") == summary["collected_at"]
    compared = {}
    for label, session in (("Platform", live["session"]), ("cell", workload_session)):
        identity = session.client("sts").get_caller_identity()
        account_id, partition = identity["Account"], identity["Arn"].split(":")[1]
        rows = [account for account in summary["accounts"] if account["account"][-4:] == account_id[-4:] and account["state"] == "ok"]
        if len(rows) != 1:
            compared[label] = "not compared: the overview holds no figures for the account of these credentials"
            continue
        client = session.client("ce", region_name=costexplorer.endpoint_region(partition, REGION))
        direct = costexplorer.totals(client, account_id=account_id, start=when.previous_start, end=when.end)
        previous = float(direct.amounts.get(when.previous_start.isoformat(), {}).get((), 0))
        current = float(direct.amounts.get(when.month_start.isoformat(), {}).get((), 0))
        compared[label] = {
            "previous_month": {"portal": rows[0]["previous_month_usd"], "cost_explorer": round(previous, 6)},
            "month_to_date": {"portal": rows[0]["month_to_date_usd"], "cost_explorer": round(current, 6)},
            "snapshot_of_this_run": fresh,
        }
        if label == "cell":
            # The collector asks every account for its own cost by naming it as the linked account. A member account
            # is given its own cost only, so the same request without that part must total the same. (In the management
            # account of an organization it would not: there the request without it is of every account.)
            record_types = costexplorer.cost_filter(account_id)["And"][1]
            assert "Not" in record_types, "the collector's filter is not the linked account and the record types any more"
            answer = client.get_cost_and_usage(
                TimePeriod={"Start": when.previous_start.isoformat(), "End": when.end.isoformat()},
                Granularity=costexplorer.MONTHLY,
                Metrics=[costexplorer.METRIC],
                Filter=record_types,
            )
            alone = {
                result["TimePeriod"]["Start"][:10]: float(((result.get("Total") or {}).get(costexplorer.METRIC) or {}).get("Amount") or 0)
                for result in answer.get("ResultsByTime") or []
            }
            without = (alone.get(when.previous_start.isoformat(), 0.0), alone.get(when.month_start.isoformat(), 0.0))
            compared[label]["without_the_linked_account_part"] = {"previous_month": round(without[0], 6), "month_to_date": round(without[1], 6)}
            assert _close(without[0], previous, CENT) and _close(without[1], current, CENT), (label, compared[label])
        # A month that has ended does not move: to the cent, whenever the snapshot was collected.
        assert _close(rows[0]["previous_month_usd"], previous, CENT), (label, compared[label])
        if fresh:
            # The current month moves as AWS Cost Explorer refreshes. It is compared when the snapshot is minutes old.
            assert _close(rows[0]["month_to_date_usd"], current, CENT), (label, compared[label])
    live["report"]["compared_with_cost_explorer"] = compared
    if not [value for value in compared.values() if isinstance(value, dict)]:
        pytest.skip("neither the Platform account nor the cell account has figures in the overview")


def test_reading_cost_collects_nothing(live):
    """Every read of this run was served from the snapshot: none of them made the collector run."""
    summary = _summary(live)
    if summary["state"] not in COLLECTED:
        pytest.skip(f"the overview's state is {summary['state']}: there is no snapshot whose age could have changed")
    before = summary["collected_at"]
    for _ in range(3):
        for persona in OVERVIEW_ROLES:
            assert _summary(live, persona)["collected_at"] == before, "the snapshot changed while it was only read"
    if COLLECT:
        # The one run this module asked for is the snapshot that is shown, at the end as right after it.
        assert before == live.get("collected_at"), (before, live.get("collected_at"))
    live["report"]["snapshot_unchanged_by_reads"] = before
