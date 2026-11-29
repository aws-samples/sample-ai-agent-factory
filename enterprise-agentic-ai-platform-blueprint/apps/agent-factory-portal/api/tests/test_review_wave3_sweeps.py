# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0
"""Regression tests for the third review of the sweeper (SWP-2, SWP-3, SWP-4). Each has its twin."""

from __future__ import annotations

import json
from typing import Any

import pytest

from portal_api import containment_timing, sweeps
from portal_api.actions import audit_writer
from portal_api.aws import audit as audit_reader
from tests import test_containment
from tests.conftest import BASE_ENV, RUNTIME_ARN
from tests.test_containment import PAT, SEC, SRE, VIEW, log_group, session_stream, sid
from tests.test_review_followup import body_of, put, sweep_event
from tests.test_sweeper_role import CellBeforeTheSweepRole
from tests.test_sweeps import (
    KEY,
    REQUEST_ID,
    SWEEP_KEY,
    TIMING,
    Run,
    Signal,
    SweepWorld,
    again,
    contained,
    did,
    event_at,
    repeat,
    set_clock,
    signal,
    stamp,
    sweep_body,
)
from tests.test_sweeps import T0 as START

read = test_containment.read  # the read API over the same cell, record and audit table

TABLE = BASE_ENV["PORTAL_AUDIT_TABLE"]
RECHECK = containment_timing.REPEAT_RECHECK_SECONDS
PAUSE = containment_timing.REPEAT_AFTER_SECONDS


@pytest.fixture
def world(monkeypatch: pytest.MonkeyPatch) -> SweepWorld:
    return SweepWorld(monkeypatch)


def too_soon(*events: Any, now: float) -> sweeps.Repeat | None:
    import datetime as dt

    return sweeps.repeat_too_soon(events, START + dt.timedelta(seconds=now), **TIMING)


# === SWP-2: a contain can be repeated soon when the sweeps of the last one fail =======================


def cut_short(seconds: float = 10, **extra: Any) -> Any:
    """The result of a contain that left sessions running and scheduled all three sweeps."""
    return did(seconds, scheduled=3, wanted=3, sessions_found=500, sessions_failed=300, detail="partial", **extra)


def test_a_failed_sweep_of_the_last_contain_shortens_the_pause_to_a_minute():
    """The defect: sweep 1 failed at once, and the contain could not be repeated for fifteen minutes."""
    assert (RECHECK, PAUSE) == (60, 900)
    events = (cut_short(), event_at(14, outcome="failed", sweep=1))
    # Inside the minute it is answered at once, and says why the wait is short.
    assert too_soon(*events, now=30) == sweeps.Repeat(40, False, stamp(10), sweep_failed=True)
    assert signal(*events, now=30) == Signal(40, "sweep_failed")
    # From then on a contain does its work, although sweeps 2 and 3 have not reported.
    for now in (70, 200, 880):
        assert too_soon(*events, now=now) is None
        assert signal(*events, now=now) == Signal(None, "sweep_failed")
    # The same when the contain itself was clean and its second sweep failed: a session that
    # started late has not been looked for, and nothing says that the third sweep will.
    clean = (did(), event_at(125, outcome="failed", sweep=2))
    assert too_soon(*clean, now=130) is None and signal(*clean, now=130) == Signal(None, "sweep_failed")


def test_the_pause_stays_while_the_sweeps_work_or_have_not_run():
    """The twins: every case in which nothing failed since the last contain that did its work."""
    # No sweep has reported yet.
    assert too_soon(cut_short(), now=70) == sweeps.Repeat(840, True, stamp(10))
    assert signal(cut_short(), now=70).after_seconds == 840
    # The first sweep completed.
    worked = (cut_short(), event_at(14, sweep=1))
    assert too_soon(*worked, now=70) == sweeps.Repeat(840, True, stamp(10))
    assert signal(*worked, now=70) == Signal(840, None)
    # A sweep that was skipped (the agent was released meanwhile) did not fail.
    skipped = (cut_short(), event_at(14, outcome="skipped", sweep=1))
    assert too_soon(*skipped, now=70) == sweeps.Repeat(840, True, stamp(10))
    # A failure that a complete sweep followed is over.
    recovered = (did(), event_at(125, outcome="failed", sweep=2), event_at(905, sweep=3))
    assert too_soon(*recovered, now=910) is None and signal(*recovered, now=910) == Signal(None, None)


def test_a_sweep_that_failed_before_the_last_contain_did_its_work_shortens_nothing():
    """A contain that did its work after the failure has done what that sweep did not: its own pause holds."""
    other = "11111111-4e5f-4a6b-8c7d-9e0f1a2b3c4d"
    first = (did(), event_at(125, sweep=2), event_at(905, outcome="failed", sweep=3))
    second = did(1000, outcome="unchanged", request_id=other)
    assert too_soon(*first, second, now=1100) == sweeps.Repeat(800, True, stamp(1000))
    assert signal(*first, second, now=1100) == Signal(800, "sweep_failed")
    # Until a sweep of that contain fails too: then the minute, counted from that contain.
    failed = event_at(1125, outcome="failed", sweep=2, request_id=other)
    assert too_soon(*first, second, failed, now=1130) is None
    assert signal(*first, second, failed, now=1130) == Signal(None, "sweep_failed")


def test_the_view_the_rule_and_the_answer_at_once_say_the_same(world, read, monkeypatch):
    """A cell that has no sweep role yet: the contain is cut short, its first sweep fails, and it is repeated."""
    clock = set_clock(monkeypatch)
    world.assumed = CellBeforeTheSweepRole(world.cell)
    world.cell.streams[log_group()] = [session_stream("a"), session_stream("b")]
    world.cell.stop_errors[sid("b")] = "ThrottlingException"
    code, body = world.post("contain", claims=SEC)
    assert code == 200 and body["sessions"]["failed"] == 1 and body["sweeps_scheduled_in_seconds"] == [0, 120, 900]
    run = Run(world, minutes_later=0)
    clock["t"] = 14.0
    assert run.handle(sweep_body(world, 1)) == "failed"

    # Half a minute after the contain: answered at once, with the same figure the view gives.
    clock["t"] = 30.0
    stopped = list(world.cell.stopped)
    for claims in (SEC, VIEW):
        assert repeat(read(world.record_id, claims)[1])[:2] == (30, "sweep_failed")
    code, early = world.post("contain", claims=PAT)
    assert code == 200 and early["outcome"] == "unchanged" and early["retry_after_seconds"] == 30
    assert early["sweeps_wanted"] == 0 and world.cell.stopped == stopped
    sessions_step = next(step for step in early["steps"] if step["id"] == "sessions")
    assert sessions_step["detail"] == (
        "The latest background sweep of this containment did not complete, and a contain did its work "
        "less than about 60 seconds ago, so nothing more was done. A contain stops sessions again in "
        "about 30 seconds."
    )

    # A minute after the contain: the view says now, and the contain does its work.
    clock["t"] = 70.0
    world.cell.stop_errors.clear()
    assert repeat(read(world.record_id, SRE)[1])[:2] == (None, "sweep_failed")
    sent = len(world.queue.messages)
    code, repeated = world.post("contain", claims=PAT)
    assert code == 200 and repeated["retry_after_seconds"] is None
    assert repeated["sessions"]["stopped"] >= 1 and (sid("b"), "DEFAULT") in world.cell.stopped
    assert len(world.queue.messages) > sent  # it scheduled sweeps of its own
    # That contain was clean and none of its sweeps has failed: its own pause holds again.
    clock["t"] = 80.0
    assert repeat(read(world.record_id, VIEW)[1])[0] == PAUSE - 10
    code, third = world.post("contain", claims=SEC)
    assert third["outcome"] == "unchanged" and third["retry_after_seconds"] == PAUSE - 10


def test_in_a_cell_whose_sweeps_work_the_pause_is_the_long_one(world, read, monkeypatch):
    """The twin of the test above: the same cut-short contain where the first sweep completes."""
    clock = set_clock(monkeypatch)
    world.cell.streams[log_group()] = [session_stream("a"), session_stream("b")]
    world.cell.stop_errors[sid("b")] = "ThrottlingException"
    assert world.post("contain", claims=SEC)[0] == 200
    world.cell.stop_errors.clear()
    run = Run(world, minutes_later=0)
    clock["t"] = 14.0
    assert run.handle(sweep_body(world, 1)) == "allowed"
    clock["t"] = 70.0
    assert repeat(read(world.record_id, VIEW)[1])[0] == PAUSE - 70
    code, early = world.post("contain", claims=PAT)
    assert early["outcome"] == "unchanged" and early["retry_after_seconds"] == PAUSE - 70
    assert "did not complete" not in json.dumps(early["steps"])


# === SWP-3: an item of the sweeper's partition that is no event is skipped and counted ================

MALFORMED: dict[str, dict[str, dict[str, str]]] = {
    "a sweep number that is no number": {"action": {"S": "sweep"}, "sweep": {"S": "x"}},
    "an event with no time, actor or reason": {"action": {"S": "sweep"}, "sweep": {"S": "2"}, "outcome": {"S": "ok"}},
    "no attribute at all": {},
    "attributes of the wrong type": {"action": {"N": "1"}, "at": {"BOOL": True}, "sweep": {"L": []}},
    "a duration that is no number": {
        **{
            name: {"S": str(value)}
            for name, value in sweep_event(REQUEST_ID, 2).model_dump().items()
            if value not in (None, "")
        },
        "duration_ms": {"S": "soon"},
    },
}


def poison(world: SweepWorld, attributes: dict[str, dict[str, str]], sort_key: str = "OTHER#9999#x") -> None:
    """What the sweeper's role may write: any item under ``SWEEP#<Runtime ARN>``."""
    world.dynamo.items[(SWEEP_KEY, sort_key)] = {"pk": {"S": SWEEP_KEY}, "sk": {"S": sort_key}, **attributes}


def readers(world: SweepWorld, request_id: str) -> dict[str, audit_reader.History]:
    return {
        "view": audit_reader.read_history(world.dynamo, TABLE, RUNTIME_ARN),
        "before a contain": audit_reader.read_newest(world.dynamo, TABLE, RUNTIME_ARN),
        "sweeper": audit_reader.read_for_sweep(world.dynamo, TABLE, RUNTIME_ARN, request_id),
    }


def facts(history: audit_reader.History) -> tuple[Any, ...]:
    holder = history.holder
    return ([e.event_id for e in history.events], holder.event.event_id, holder.current, history.settled, history.cut)


@pytest.mark.parametrize("name", sorted(MALFORMED))
def test_a_malformed_item_in_the_sweepers_partition_breaks_no_read(world, read, caplog, name):
    """The defect: one such item raised in every reader of the partition."""
    request_id = contained(world, minutes_ago=30, scheduled=2)
    put(world, sweep_event(request_id, 2, 28), key=SWEEP_KEY)
    before = {reader: facts(history) for reader, history in readers(world, request_id).items()}
    view_before = read(world.record_id, SEC)
    assert view_before[0] == 200

    poison(world, MALFORMED[name])
    poison(world, MALFORMED[name], sort_key="OTHER#0000#y")  # one that sorts oldest, too
    with caplog.at_level("WARNING", logger="portal_api.aws.audit"):
        after = readers(world, request_id)
    for reader, history in after.items():
        assert facts(history) == before[reader], reader
        assert history.malformed == 2, reader  # skipped, and counted
    assert caplog.messages.count("2 item(s) of a sweeper's partition are not events and were skipped") == 3
    # The view answers as it did, the check before a contain still holds a repeat back, and a
    # sweep is still decided on the history: one that has run is not run again, one that has not is.
    assert read(world.record_id, SEC) == view_before
    code, body = world.post("contain", claims=PAT)
    assert code == 200 and body["outcome"] == "unchanged" and body["retry_after_seconds"] is not None
    run = Run(world)
    assert run.handle(body_of(2, request_id)) == "repeated"
    assert run.handle(body_of(3, request_id)) == "allowed"
    # Release, which never reads that partition, works as before.
    assert world.post("release", claims=PAT)[0] == 200


def test_a_wellformed_sweep_event_beside_the_malformed_ones_is_still_read(world):
    """The twin: skipping takes nothing that is an event."""
    request_id = contained(world, minutes_ago=30, scheduled=2)
    for index, attributes in enumerate(MALFORMED.values()):
        poison(world, attributes, sort_key=f"OTHER#{index}")
    put(world, sweep_event(request_id, 2, 28), key=SWEEP_KEY)
    put(world, sweep_event(request_id, 3, 14), key=SWEEP_KEY)
    for reader, history in readers(world, request_id).items():
        assert [e.sweep for e in history.events if e.action == "sweep"] == [3, 2], reader
        assert history.malformed == len(MALFORMED), reader
    # With nothing malformed the count is zero.
    for index in range(len(MALFORMED)):
        del world.dynamo.items[(SWEEP_KEY, f"OTHER#{index}")]
    assert {history.malformed for history in readers(world, request_id).values()} == {0}


def test_malformed_items_count_toward_the_bound_of_a_read(world):
    """A partition filled with them is read no further than one filled with events."""
    request_id = contained(world, minutes_ago=30, scheduled=2)
    for index in range(audit_reader.MAX_DECISION_EVENTS + 300):
        poison(world, MALFORMED["no attribute at all"], sort_key=f"OTHER#9999#{index:06d}")
    world.dynamo.calls.clear()
    history = audit_reader.read_history(world.dynamo, TABLE, RUNTIME_ARN)
    assert history.cut is True and audit_reader.MAX_DECISION_EVENTS <= history.malformed
    assert history.malformed < audit_reader.MAX_DECISION_EVENTS + audit_reader.PAGE_SIZE
    assert audit_reader.read_for_sweep(world.dynamo, TABLE, RUNTIME_ARN, request_id).cut is True


def test_a_malformed_item_in_a_partition_the_portal_writes_itself_still_stops_the_read(world):
    """Only the sweeper's partition is read tolerantly: elsewhere an item that is no event is a fault."""
    contained(world, minutes_ago=30, scheduled=2)
    world.dynamo.items[(KEY, "OTHER#9999#x")] = {"pk": {"S": KEY}, "sk": {"S": "OTHER#9999#x"}, "sweep": {"S": "x"}}
    with pytest.raises(ValueError):
        audit_reader.read_history(world.dynamo, TABLE, RUNTIME_ARN)


# === SWP-4: sweeps are read from where the sweeper writes, once it has written ========================


def forged(request_id: str, number: int, minutes: float) -> Any:
    """A sweep event as the containment role could write it: complete, 'allowed', under the contain's id."""
    event = sweep_event(request_id, number, minutes)
    return event.model_copy(update={"event_id": f"forged-{request_id}-{number}-{minutes}", "duration_ms": 1000})


def sweeps_read(history: audit_reader.History) -> list[tuple[str, int | None]]:
    return [(e.event_id.split("-")[0], e.sweep) for e in history.events if e.action == "sweep"]


def test_a_sweep_event_in_the_containment_partition_cannot_keep_a_sweep_from_running(world):
    """The defect: the sweeper took it for its own event and left the real sweep out as repeated."""
    request_id = contained(world, minutes_ago=30, scheduled=2)
    put(world, forged(request_id, 2, 27))  # into CONTAINMENT#<arn>, which the containment role may write
    put(world, forged(request_id, 3, 14))
    world.cell.streams[log_group()] = [session_stream("late")]
    run = Run(world)
    assert sweeps_read(audit_reader.read_for_sweep(world.dynamo, TABLE, RUNTIME_ARN, request_id)) == []
    assert run.handle(body_of(2, request_id)) == "allowed"
    assert world.cell.stopped == [(sid("late"), "DEFAULT")]
    # Its own event is what it goes by: the same message again is not run again.
    assert run.handle(body_of(2, request_id)) == "repeated"
    (own,) = [e for e in audit_reader.read_for_sweep(world.dynamo, TABLE, RUNTIME_ARN, request_id).events if e.sweep]
    assert (own.sweep, own.sessions_stopped) == (2, 1) and not own.event_id.startswith("forged")


def test_once_the_sweeper_has_written_no_later_sweep_is_read_from_the_containment_partition(world, read):
    """The defect: a sweep event written there after the change gave the view a false quiet time."""
    first = contained(world, minutes_ago=60, scheduled=2)
    own = sweep_event(first, 2, 58)
    put(world, own, key=SWEEP_KEY)  # the sweeper's first event for this Runtime
    second = again(world, minutes_ago=10, scheduled=2)
    put(world, forged(second, 2, 7))
    put(world, forged(second, 3, 6))
    for name in ("view", "before a contain"):
        assert sweeps_read(readers(world, second)[name]) == [("sweep", 2)], name
    view = read(world.record_id, SEC)[1]
    assert view["sweeps"] == {"scheduled": 4, "done": 1}
    assert view["quiet_at"] == own.at  # the sweeper's own, not the later forged ones
    assert [e["event_id"] for e in view["events"] if e["action"] == "sweep"] == [f"sweep-{first}-2"]
    # The check before a contain is not told that the sweeps of the last contain have reported.
    code, body = world.post("contain", claims=PAT)
    assert code == 200 and body["outcome"] == "unchanged"
    assert "still running" in next(step for step in body["steps"] if step["id"] == "sessions")["detail"]


def test_sweeps_from_before_the_sweeper_had_a_partition_stay_readable(world, read):
    """The twins: a history with no sweeper event yet, and one whose old sweeps predate the sweeper's first."""
    first = contained(world, minutes_ago=60, scheduled=2)
    old = sweep_event(first, 2, 58)
    put(world, old)  # the old place
    put(world, sweep_event(first, 3, 45))
    for name in ("view", "before a contain"):
        assert sweeps_read(readers(world, first)[name]) == [("sweep", 3), ("sweep", 2)], name
    view = read(world.record_id, SEC)[1]
    assert view["sweeps"] == {"scheduled": 2, "done": 2} and view["quiet_at"] == old.at
    # The sweeper starts writing: what was there before its first event is still read, with its own.
    second = again(world, minutes_ago=30, scheduled=2)
    put(world, sweep_event(second, 2, 28), key=SWEEP_KEY)
    for name in ("view", "before a contain"):
        assert sweeps_read(readers(world, first)[name]) == [("sweep", 2), ("sweep", 3), ("sweep", 2)], name
    view = read(world.record_id, SEC)[1]
    assert view["sweeps"] == {"scheduled": 4, "done": 3}


def test_a_sweep_recorded_only_in_the_old_place_runs_once_more_and_then_never_again(world):
    """What the rule costs: a sweep from before the change, if its message comes again, is run a second time."""
    request_id = contained(world, minutes_ago=30, scheduled=2)
    put(world, sweep_event(request_id, 2, 28))  # written by the sweeper of before, into the old place
    run = Run(world)
    assert run.handle(body_of(2, request_id)) == "allowed"
    assert [e["pk"] for e in run.sweep_events() if e["event_id"] != f"sweep-{request_id}-2"] == [SWEEP_KEY]
    assert run.handle(body_of(2, request_id)) == "repeated"
    assert audit_writer.claim_sweep(world.dynamo, TABLE, RUNTIME_ARN, request_id, 2) is False
