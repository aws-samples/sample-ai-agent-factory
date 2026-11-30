# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0
"""Live measurement of containment on a Runtime with thousands of sessions.

A contain stops at most 1,000 sessions inside the request and leaves the rest
to background sweeps. This module measures that on a real Runtime: what the
request reports, how long the sweeps run, and how many sessions one sweep
reaches before its function's time is up. It checks what the contract
promises and writes every figure to a report file. Every figure is recorded
before any check fails the run: a measurement that took an hour to set up is
read in full.

The sessions are made beforehand with
`scripts/agent_factory_portal_validation_runtime.py`, on a Runtime of its own
(never the standing validation Runtime: thousands of log streams make every
later sweep of that Runtime slow for eight hours). The script's manifest tells
this module which sessions exist and which process each one reached.

Two scenarios (PORTAL_SCALE_SCENARIO):

  live    about 2,200 sessions, all alive. The request reports 1,000 found and
          says that the limit was reached; the first sweep stops the rest and
          reports no failure; the later sweeps find nothing left running.
  reach   about 18,000 sessions in the eight-hour window, 2,000 of them alive.
          The first sweep is expected to run out of time: its event says how
          many sessions it attempted, which is the measured reach of one
          sweep, and the live ones (the most recent) are stopped first.

Every claim has its twin in the same run:

  before the contain   a sample of sessions answers from the process it was made
                       on (they are alive)
  after the release    the same sample answers from new processes (the old ones
                       were stopped), and none from the old
  live                 the sweep completes and says that no session was left running
  reach                the sweep says how many it did not attempt

WHAT IT CHANGES. With PORTAL_SCALE=1 alone it reads the manifest, counts the
Runtime's session log streams and invokes a sample of 100 sessions, nothing
else. The contain is opt-in by its own variable, PORTAL_SCALE_CONTAIN=1: it
blocks the Runtime and stops its sessions. A second person releases in a
`finally` block, and if that fails the containment statement is removed with
the cell account's credentials. The module refuses a Runtime that does not
carry the tag `portal-containment-test` = `allowed`, and refuses the Runtime
named by PORTAL_CONTAINMENT_RUNTIME_ARN. It lifts a block only when its own
contain placed it: a Runtime that somebody else contains meanwhile stays
contained.

HOW IT IS PUT BACK, WHATEVER ENDS THE RUN. The contain and the run's two
users are written to a state file (portal-live-recover-scale-<scenario>-<run>.json
in the report directory) before they are made. The release is repeated with
growing pauses for up to 30 minutes and says how to do the same by hand.
Ctrl-C, `kill` and a closed terminal end the run with its cleanup. After
`kill -9`, or when the machine went to sleep, run

    python3 tests/integration/portal_live_recover.py <state file> --execute

which lifts the block with the cell account's credentials and deletes the
two users. The next run refuses to start while such a file is left. The
contain refuses AWS credentials that are temporary keys the SDK cannot renew
(keys with a session token pasted into the environment): they can end
during the 25 to 45 minutes, and with them every way to lift the block.

Configuration: the variables of test_agent_factory_portal.py, plus

  PORTAL_SCALE=1                 opt in to this module
  PORTAL_SCALE_CONTAIN=1         opt in to the contain (about 25 minutes for
                                 `live`, about 45 for `reach`)
  PORTAL_SCALE_SCENARIO          live (default) or reach
  PORTAL_SCALE_RUNTIME_ARN       the Runtime made with `up --suffix scale`, in a
                                 cell that deployed the containment stage; its
                                 `tenant-id` tag must be a tenant the
                                 `security-and-risk` group holds
  PORTAL_SCALE_MANIFEST          the manifest of the load whose sessions are alive
  PORTAL_SCALE_EARLIER_MANIFEST  reach only: the manifest of the earlier load of
                                 short-lived sessions
  PORTAL_SCALE_AGENT_ID          optional: the agent's id in GET /agents
                                 (default: the Runtime id)
  PORTAL_SCALE_ENDED_ALLOWANCE   optional: how many live sessions may have ended
                                 by themselves before the contain (default 1
                                 percent of the manifest)
  PORTAL_STACK_NAME              optional (default AgenticAI-AgentFactoryPortal-<environment>),
                                 to read the sweeper's log
  PORTAL_LIVE_REPORT_DIR         optional: where the run's figures and its state file
                                 are written (default: the temporary directory)

Prepare (cell account credentials; each command prints its plan without --execute):

  live    lifecycle --idle 3600 --max 28800; load --sessions 2200 --rate 15
  reach   lifecycle --idle 60; load --sessions 16000 --rate 15 --measure-reap;
          lifecycle --idle 3600; load --sessions 2000 --rate 15

Run this module well within the idle timeout of the live load, or its sessions
will have ended by themselves. The portal lists a Runtime that was just made
a few minutes after `up` (its list of agents is cached); until then the
agent is not found. Afterwards run `down`: the sessions the last probe
started are billed until they end. A load that did not finish says so and
names the command that stops its sessions (`release --manifest <file>`); a
manifest whose sessions were stopped that way is refused here.
"""
from __future__ import annotations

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
if not API or os.environ.get("PORTAL_SCALE") != "1":
    pytest.skip("PORTAL_API_BASE_URL and PORTAL_SCALE=1 are not set", allow_module_level=True)

_SPEC = importlib.util.spec_from_file_location("portal_live_support", Path(__file__).with_name("portal_live_support.py"))
support = importlib.util.module_from_spec(_SPEC)
sys.modules["portal_live_support"] = support
_SPEC.loader.exec_module(support)

REGION = support.required("PORTAL_REGION")
POOL = support.required("PORTAL_USER_POOL_ID")
CLIENT = support.required("PORTAL_CLIENT_ID")
RUNTIME_ARN = support.required("PORTAL_SCALE_RUNTIME_ARN")
MANIFEST = Path(support.required("PORTAL_SCALE_MANIFEST"))
SCENARIO = os.environ.get("PORTAL_SCALE_SCENARIO", "live")
if SCENARIO not in ("live", "reach"):
    raise RuntimeError("live mode: PORTAL_SCALE_SCENARIO must be live or reach")
if RUNTIME_ARN == os.environ.get("PORTAL_CONTAINMENT_RUNTIME_ARN"):
    raise RuntimeError(
        "live mode: PORTAL_SCALE_RUNTIME_ARN is the standing validation Runtime. Make a Runtime of its own for the "
        "scale run (agent_factory_portal_validation_runtime.py up --suffix scale)."
    )
RUNTIME_REGION, CELL_ACCOUNT, RUNTIME_ID = support.runtime_parts(RUNTIME_ARN)
AGENT_ID = os.environ.get("PORTAL_SCALE_AGENT_ID") or RUNTIME_ID
ENVIRONMENT = os.environ.get("PORTAL_ENVIRONMENT", "nonprod")
STACK = os.environ.get("PORTAL_STACK_NAME") or f"AgenticAI-AgentFactoryPortal-{ENVIRONMENT}"
CONTAIN = support.opted_in("PORTAL_SCALE_CONTAIN")

RUN = uuid.uuid4().hex[:10]
MARKER = f"portal-live-{RUN}"
GROUPS = {"security": "security-and-risk", "security_b": "security-and-risk"}
SAMPLE = 100
# The product's own figures (apps/agent-factory-portal/api): a request stops at most this many
# sessions; a sweep runs for at most one invocation of its function and stops at most this many
# sessions a second; the sweeps of a contain come after these delays; a release can take this
# long to apply everywhere.
_TIMING = support.product("portal_api.containment_timing")
SWEEP_DELAYS = list(_TIMING.SWEEP_DELAYS_SECONDS)
SWEEP_SECONDS = _TIMING.LONGEST_SWEEP_SECONDS
STOPS_PER_SECOND = _TIMING.SWEEP_STOPS_PER_SECOND
RELEASE_SETTLE_SECONDS = _TIMING.RELEASE_DELAY_SECONDS + 30
# The API answers within 29 seconds or not at all.
REQUEST_SECONDS = 29
LOOKBACK_HOURS = 8
# How close to its idle timeout the oldest session of the manifest may be when the run starts.
IDLE_MARGIN_SECONDS = 600
NOT_ATTEMPTED_PHRASE = "were not attempted before the function's time ran out"
DISCOVERY_PHRASE = "Session discovery was incomplete"
QUIET_PHRASE = "No session was left running."
_REPORT_LINE = re.compile(r"Duration: ([0-9.]+) ms.*?Max Memory Used: (\d+) MB")


@pytest.fixture(scope="module")
def scale(request, platform_session, workload_session):
    """The manifest, the cell's view of the Runtime, two responders and the load script's own probe."""
    from botocore.config import Config

    if CONTAIN:
        # The contain outlasts temporary keys. Refused before anything is created or changed.
        support.require_lasting_credentials(platform_session, "Platform")
        support.require_lasting_credentials(workload_session, "cell")
    support.refuse_leftovers(API)
    control = workload_session.client("bedrock-agentcore-control", region_name=RUNTIME_REGION)
    assert workload_session.client("sts").get_caller_identity()["Account"] == CELL_ACCOUNT, (
        "the workload credentials are not for the Runtime's account"
    )
    support.require_validation_runtime(control, RUNTIME_ARN)
    if support.is_contained(control, RUNTIME_ARN):
        raise RuntimeError("the scale Runtime is already contained; release it first")
    helper = support.script("agent_factory_portal_validation_runtime")
    manifest = helper.read_manifest(MANIFEST)
    if manifest["runtime_arn"] != RUNTIME_ARN:
        raise RuntimeError("PORTAL_SCALE_MANIFEST is the manifest of another Runtime")
    if not manifest["sessions"]:
        raise RuntimeError("PORTAL_SCALE_MANIFEST holds no session: its load did not finish. Load again.")
    if manifest.get("released"):
        raise RuntimeError("the sessions of PORTAL_SCALE_MANIFEST were stopped by a release; load again")
    earlier = None
    if SCENARIO == "reach":
        earlier = helper.read_manifest(Path(support.required("PORTAL_SCALE_EARLIER_MANIFEST")))
        if earlier["runtime_arn"] != RUNTIME_ARN:
            raise RuntimeError("PORTAL_SCALE_EARLIER_MANIFEST is the manifest of another Runtime")
    # The sessions must still be alive when the contain comes: each one ends by itself when it has
    # been idle for the Runtime's idle timeout, counted from the moment it was made.
    oldest = min(entry["at"] for entry in manifest["sessions"])
    idle = manifest.get("idle_seconds") or 900
    age = time.time() - oldest
    if age > idle - IDLE_MARGIN_SECONDS:
        raise RuntimeError(
            f"the oldest session of the manifest was made {age:.0f} s ago and the idle timeout is {idle} s: "
            "the sessions have ended by themselves, or will before they are contained. Load again."
        )
    state = {
        "say": lambda text: support.announce(request.config, text),
        "control": control,
        "data": workload_session.client(
            "bedrock-agentcore", region_name=RUNTIME_REGION, config=Config(retries={"max_attempts": 2, "mode": "standard"}, read_timeout=120)
        ),
        "cell_logs": workload_session.client("logs", region_name=RUNTIME_REGION),
        "logs": platform_session.client("logs", region_name=REGION),
        "cloudformation": platform_session.client("cloudformation", region_name=REGION),
        "helper": helper,
        "manifest": manifest,
        "earlier": earlier,
        "portal": support.Portal(API, AGENT_ID, RUNTIME_ARN),
        # The sentence the product uses when a limit cut the list, from the product itself.
        "limit_note": support.product("portal_api.actions.containment").limit_note(),
        "request_limit": support.product("portal_api.aws.logs").MAX_SESSIONS,
        "report": {
            "run": MARKER,
            "scenario": SCENARIO,
            "live_sessions_in_manifest": len(manifest["sessions"]),
            "earlier_sessions_in_manifest": len(earlier["sessions"]) if earlier else 0,
            "load_summary": manifest.get("summary"),
            "pilot": manifest.get("pilot"),
            "earlier_load_summary": earlier.get("summary") if earlier else None,
            "earlier_pilot": earlier.get("pilot") if earlier else None,
        },
    }
    # From here on the run changes things. Each change is on record in the state file before it
    # is made, so that a run that is killed can still be put back (portal_live_recover.py).
    journal = support.Journal(
        f"scale-{SCENARIO}",
        MARKER,
        {
            "api": API,
            "region": REGION,
            "stack": STACK,
            "pool": POOL,
            "runtime_arn": RUNTIME_ARN,
            "agent_id": AGENT_ID,
            "platform_account": platform_session.client("sts").get_caller_identity()["Account"],
            "credentials": {"platform": support.credential_source("PLATFORM"), "cell": support.credential_source("WORKLOAD")},
        },
    )
    state["journal"] = journal
    state["say"](journal.notice())
    personas = support.LocalPersonas(platform_session.client("cognito-idp", region_name=REGION), POOL, CLIENT, MARKER, journal)
    state["personas"] = personas

    def remove_statement() -> None:
        # Only a block this run placed and did not lift. Nobody else's.
        if not journal.is_pending("containment"):
            return
        removed = support.insist(
            lambda: support.remove_containment_statement(control, RUNTIME_ARN),
            "removing the containment statement this run placed",
            state["say"],
            _release_by_hand(),
        )
        if removed:
            support.tell("cleanup: the containment statement was still on the Runtime and was removed")
        journal.done("containment")

    with support.cleanup_on_termination():
        try:
            for persona, group in GROUPS.items():
                personas.add(persona, group)
            yield state
        finally:
            support.in_turn(
                remove_statement,
                lambda: support.insist(
                    personas.remove,
                    "deleting this run's users",
                    state["say"],
                    f"Delete them by hand: the users of the pool {POOL} whose names begin with {MARKER}-.",
                ),
                lambda: support.write_report(f"scale-{SCENARIO}", state["report"]),
                lambda: journal.close(state["say"]),
            )


def _release_by_hand() -> str:
    return (
        f"By hand: release the agent {AGENT_ID} in the portal as a second responder, or remove the statement "
        f"{support.CONTAINMENT_SID} from the resource policy of the Runtime {RUNTIME_ID} with the cell account's credentials."
    )


def _probe(scale) -> dict:
    return scale["helper"].probe(scale["data"], scale["manifest"], SAMPLE, seed=1)


def _session_streams(scale) -> dict:
    """The Runtime's session log streams of the lookback window, counted as a sweep lists them. Read-only.

    The same request a sweep makes (pages of 50, most recent first, until a
    page holds nothing of the window), with the cell account's own
    credentials. The count is what a sweep that lists to the end should find.
    """
    helper, logs = scale["helper"], scale["cell_logs"]
    since = int((time.time() - LOOKBACK_HOURS * 3600) * 1000)
    arguments = {"logGroupName": helper.log_group(RUNTIME_ID), "orderBy": "LastEventTime", "descending": True, "limit": 50}
    started, pages, sessions, others = time.monotonic(), 0, 0, 0
    while True:
        page = logs.describe_log_streams(**arguments)
        pages += 1
        recent = [
            stream
            for stream in page.get("logStreams", [])
            if max(stream.get("creationTime") or 0, stream.get("lastEventTimestamp") or 0, stream.get("lastIngestionTime") or 0) >= since
        ]
        named = [s for s in recent if str(s.get("logStreamName", "")).startswith(helper.STREAM_PREFIX)]
        sessions += len(named)
        others += len(recent) - len(named)
        if not recent or not page.get("nextToken"):
            break
        arguments["nextToken"] = page["nextToken"]
    return {"session_streams": sessions, "other_streams": others, "pages": pages, "seconds_to_list_from_here": round(time.monotonic() - started, 1)}


def test_the_loaded_sessions_are_alive_before_the_contain(scale):
    """Twin of the probe after the release: every sampled session still reaches the process it was made on."""
    view = scale["portal"].view(scale["personas"].token("security"))
    assert view["state"] == "not_contained" and view["enabled"] is True, view
    scale["report"]["streams_before"] = _session_streams(scale)
    probed = _probe(scale)
    scale["report"]["probe_before"] = probed
    assert probed["sampled"] == min(SAMPLE, len(scale["manifest"]["sessions"]))
    assert probed["same_boot"] == probed["sampled"], f"some sessions had already ended before the contain: {probed}"
    # The portal can only stop what it can find: every loaded session has its log stream.
    loaded = len(scale["manifest"]["sessions"]) + (len(scale["earlier"]["sessions"]) if scale["earlier"] else 0)
    assert scale["report"]["streams_before"]["session_streams"] >= loaded, (scale["report"]["streams_before"], loaded)


def _sweeper_log(scale, request_id: str, since: float) -> dict:
    """What the sweeper's log holds since the contain. A retried stop is not logged, so none can be counted."""
    group = support.pick(support.stack_resources(scale["cloudformation"], STACK), "AWS::Logs::LogGroup", "SweeperLogs")
    start = int((since - 60) * 1000)

    def lines(pattern: str) -> list[str]:
        found = []
        for page in scale["logs"].get_paginator("filter_log_events").paginate(logGroupName=group, startTime=start, filterPattern=pattern):
            found += [event["message"].strip() for event in page["events"]]
        return found

    invocations = [
        {"duration_ms": round(float(match.group(1))), "max_memory_mb": int(match.group(2))}
        for line in lines('"REPORT RequestId"')
        if (match := _REPORT_LINE.search(line))
    ]
    return {
        "lines_for_this_contain": len(lines(f'"{request_id}"')),
        # Every invocation of the sweeper since the contain: this contain's sweeps, and any other's.
        "invocations": invocations,
        "timeouts_or_tracebacks": [line[:200] for line in lines('?"Task timed out" ?Traceback')][:5],
    }


def _counts(event: dict | None) -> dict | None:
    if event is None:
        return None
    keys = ("outcome", "at", "sessions_found", "sessions_stopped", "sessions_not_active", "sessions_failed", "duration_ms", "reason")
    return {key: event.get(key) for key in keys}


def test_a_contain_of_thousands_of_sessions_is_finished_by_the_sweeps(scale):
    if not CONTAIN:
        pytest.skip("PORTAL_SCALE_CONTAIN=1 is not set")
    portal, report, say, limit = scale["portal"], scale["report"], scale["say"], scale["request_limit"]
    journal = scale["journal"]
    security, second = scale["personas"].token("security"), scale["personas"].token("security_b")
    expect = support.Expectations()
    live = len(scale["manifest"]["sessions"])
    total = live + (len(scale["earlier"]["sessions"]) if scale["earlier"] else 0)
    allowance = int(os.environ.get("PORTAL_SCALE_ENDED_ALLOWANCE") or max(1, live // 100))
    assert live > limit, f"the manifest holds {live} live sessions: the scenario needs more than the request's limit of {limit}"
    try:
        # On record before the request is sent. An answer that says nothing was changed means
        # that the block is somebody else's: it is taken off the record and not lifted here.
        journal.intend("containment", "containment", runtime_arn=RUNTIME_ARN, agent_id=AGENT_ID)
        say(
            f"containing the scale Runtime. Ctrl-C or `kill {os.getpid()}` end the run with its cleanup, which releases it. "
            f"`kill -9` does not; then run  {journal.command()}"
        )
        started, started_at = time.monotonic(), time.time()
        status, result = portal.contain(security, f"Live validation: contain a Runtime with {total} sessions.")
        request_seconds = time.monotonic() - started
        if status == 200 and isinstance(result, dict) and result.get("changed") is True:
            journal.note("containment", request_id=result.get("request_id"), contained_at=round(started_at, 3))
        elif status is not None and status < 500:
            journal.done("containment")
        assert status == 200, result
        assert result["changed"] is True, f"the contain changed nothing ({result.get('outcome')}): the Runtime was contained by somebody else"
        request_id = result["request_id"]
        sessions = result["sessions"]
        scheduled = result["sweeps_scheduled_in_seconds"]
        report["request"] = {
            "at": dt.datetime.fromtimestamp(started_at, dt.UTC).isoformat(timespec="seconds"),
            "seconds": round(request_seconds, 1),
            "sessions": sessions,
            "partial": result.get("partial"),
            "sweeps_scheduled_in_seconds": scheduled,
            "steps": {step["id"]: {"status": step["status"], "detail": step.get("detail")} for step in result["steps"]},
        }
        say(f"contained in {request_seconds:.1f} s: {sessions['found']} found, {sessions['stopped']} stopped; sweeps in {scheduled} s")
        # The request: inside the API's time, cut at the limit, and saying so.
        expect.check(request_seconds < REQUEST_SECONDS, f"the contain took {request_seconds:.1f} s")
        expect.check(result["changed"] is True and result["state"] == "contained", f"the contain did not change the Runtime: {result['outcome']}")
        expect.check(0.98 * limit <= sessions["found"] <= limit, f"the request found {sessions['found']} sessions, not the {limit} of its limit")
        expect.check(scale["limit_note"] in sessions["discovery"], f"the answer does not say that the limit was reached: {sessions['discovery']}")
        expect.check(result["partial"] is True, "a contain that left sessions to the sweeps reads as complete")
        expect.check(scheduled == SWEEP_DELAYS, f"the contain scheduled sweeps in {scheduled} s, not {SWEEP_DELAYS}")
        expect.check(sessions["failed"] == 0, f"{sessions['failed']} stops failed in the request: {sessions['stop_errors']}")
        expect.check(
            sessions["stopped"] + sessions["not_active"] + sessions["not_attempted"] + sessions["failed"] == sessions["found"],
            f"the request's counts do not add up: {sessions}",
        )
        stopped_in_request = sessions["stopped"]

        # Sweep 1 starts at once and can run for the whole of its function's time.
        events: dict[int, dict | None] = {}
        for number in (1, 2, 3):
            if SWEEP_DELAYS[number - 1] not in scheduled:
                continue
            say(f"waiting for sweep {number} (due {SWEEP_DELAYS[number - 1]} s after the contain, runs for up to {SWEEP_SECONDS} s)")
            events[number] = portal.wait_for_sweep(security, request_id, number, deadline=started + SWEEP_DELAYS[number - 1] + SWEEP_SECONDS + 240)
            report[f"sweep_{number}"] = _counts(events[number])
            expect.check(events[number] is not None, f"sweep {number} left no event within its function's time")
        first = events.get(1)
        if first is not None:
            expect.check(first["duration_ms"] < SWEEP_SECONDS * 1000, f"the first sweep ran for {first['duration_ms']} ms")
            stopped = stopped_in_request + first["sessions_stopped"]
            report["stopped_by_request_and_first_sweep"] = stopped
            expect.check(
                stopped >= live - allowance,
                f"the request and the first sweep stopped {stopped} sessions of {live} that were alive "
                f"(allowance for sessions that ended by themselves: {allowance})",
            )
            attempted = first["sessions_stopped"] + first["sessions_not_active"]
            if SCENARIO == "live":
                # Twin of the reach scenario: here one sweep is enough, and it says so.
                expect.check(first["sessions_found"] >= live - allowance, f"the sweep found {first['sessions_found']} sessions of {live} loaded")
                expect.check(first["outcome"] == "allowed" and first["sessions_failed"] == 0, f"the first sweep did not complete: {first['reason']}")
                expect.check(QUIET_PHRASE in first["reason"], f"the first sweep does not say that nothing was left running: {first['reason']}")
            else:
                # More sessions in the window than one sweep reaches: the sweep says how many it left.
                # Either it ran out of time while stopping, or already while listing; both are said.
                expect.check(first["outcome"] == "failed", f"the first sweep reached every session after all: {first['reason']}")
                expect.check(
                    NOT_ATTEMPTED_PHRASE in first["reason"] or DISCOVERY_PHRASE in first["reason"],
                    f"the first sweep does not say what it left: {first['reason']}",
                )
                expect.check(attempted + first["sessions_failed"] == first["sessions_found"], f"the first sweep's counts do not add up: {first}")
                expect.check(attempted > limit, f"one sweep attempted {attempted} sessions, fewer than a request")
            report["first_sweep_reach"] = {
                "attempted_by_one_sweep": attempted,
                "not_attempted_or_failed": first["sessions_failed"],
                "found_of_loaded": [first["sessions_found"], total],
                # The event holds one duration. A sweep stops at most 20 sessions a second, so what is
                # left of its time after that many stops is the most that listing and the rest took.
                "seconds_not_spent_stopping_at_most": round(first["duration_ms"] / 1000 - attempted / STOPS_PER_SECOND, 1),
            }

        # Sweeps 2 and 3: nothing new can have started, so they find the same sessions ended.
        view = portal.view(security)
        report["view"] = {key: view.get(key) for key in ("sweeps", "quiet_at", "repeat_reason", "repeat_after_seconds", "partial")}
        expect.check(
            view["sweeps"]["scheduled"] == len(scheduled) and view["sweeps"]["done"] == len([e for e in events.values() if e]),
            f"the view counts {view['sweeps']} for {len(scheduled)} sweeps scheduled",
        )
        if SCENARIO == "live":
            for number in (2, 3):
                event = events.get(number)
                if event is None:
                    continue
                expect.check(event["outcome"] == "allowed" and event["sessions_failed"] == 0, f"sweep {number} did not complete: {event['reason']}")
                expect.check(event["sessions_stopped"] <= allowance, f"sweep {number} still found {event['sessions_stopped']} sessions running")
            expect.check(view["quiet_at"], "three clean sweeps and the view does not say that the agent is quiet")
        # In the reach scenario the outcomes of sweeps 2 and 3 and `quiet_at` are recorded, not
        # checked: what the view shows when a Runtime has more sessions than one sweep reaches is
        # the finding this scenario is run for.
        report["sweeper_log"] = _sweeper_log(scale, request_id, started_at)
        expect.check(not report["sweeper_log"]["timeouts_or_tracebacks"], f"the sweeper's log holds {report['sweeper_log']['timeouts_or_tracebacks']}")
    finally:
        if journal.is_pending("containment"):
            # Repeated until the block is lifted: by the second person, or with the cell's credentials.
            report["release"] = support.insist(
                lambda: support.release_or_remove(portal, second, scale["control"], RUNTIME_ARN),
                "releasing the scale Runtime",
                say,
                _release_by_hand(),
            )
            journal.done("containment")
            report["failed_checks"] = list(expect.failures)
    expect.check(report["release"] == "released", f"the second person's release did not lift the block: {report['release']}")

    # Twin of the probe before the contain: the same sessions now reach new processes. A release
    # spreads host by host, so a refusal in the first minutes is tried again.
    say(f"released; waiting {RELEASE_SETTLE_SECONDS} s for the release to apply everywhere, then probing the same sessions")
    time.sleep(RELEASE_SETTLE_SECONDS)
    probed = _probe(scale)
    for _ in range(3):
        if not probed["refused"]:
            break
        time.sleep(60)
        probed = _probe(scale)
    report["probe_after"] = probed
    expect.check(probed["same_boot"] == 0, f"{probed['same_boot']} sampled sessions still reach the process they were made on")
    expect.check(probed["refused"] == {} and probed["different_boot"] == probed["sampled"], f"after the release the sample answered {probed}")
    report["failed_checks"] = list(expect.failures)
    loads = ("load_summary", "earlier_load_summary", "pilot", "earlier_pilot")
    support.tell(f"scale ({SCENARIO}): {json.dumps({k: v for k, v in report.items() if k not in loads}, default=str)}")
    expect.assert_all()
