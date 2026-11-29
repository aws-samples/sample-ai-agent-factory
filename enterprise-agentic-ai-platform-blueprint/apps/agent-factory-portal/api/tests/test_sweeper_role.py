# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0
"""The sweeper has a role of its own: in the cell, on the queue and in the audit table.

What IAM enforces is deployed by the infrastructure and proven live. These
tests cover the Python side of it:

- the sweeper assumes the cell's sweep role and never its containment role,
  and a cell that has not deployed that role yet gets a recorded, failed
  sweep while contain and release go on working;
- the sweeper writes into a partition of its own, and the functions keep to
  the leading keys their roles are given;
- the readers of a Runtime's history merge that partition in, also over a
  history that holds sweeps from before the change;
- nothing written into the sweeper's partition is read as a contain or a
  release: not by the release rule, not by the check before a contain, not
  by the view, and not by the sweeper itself.

Every refusal here has its positive twin beside it.
"""

from __future__ import annotations

import json
from typing import Any

import pytest

from portal_api import containment_timing, sweeps
from portal_api.actions import sweeper
from portal_api.aws import audit as audit_reader
from portal_api.config import ConfigError, load_action_settings, load_settings, load_sweeper_settings
from portal_api.models.portal import AuditEvent
from tests import test_containment, test_sweeps
from tests.conftest import BASE_ENV, CELL_ACCOUNT, CELLS, OTHER_ACCOUNT, RUNTIME_ARN
from tests.fakes import FakeDynamo, client_error
from tests.test_containment import CONTAINMENT_ROLE, PAT, SEC, SRE, FakeAssumed, log_group, session_stream, sid
from tests.test_review_followup import FORGED, body_of, minutes_ago, put, sweep_event
from tests.test_review_wave2 import forget
from tests.test_sweeps import KEY, REQUEST_ID, SWEEP_KEY, SWEEP_ROLE, SWEEPER_ENV, Run, SweepWorld, again, contained

read = test_containment.read  # the read API over the same cell, record and audit table

TABLE = BASE_ENV["PORTAL_AUDIT_TABLE"]
NOT_DEPLOYED = "the cell has not deployed the sweep role; redeploy the agent-factory-portal-containment stage"


@pytest.fixture
def world(monkeypatch: pytest.MonkeyPatch) -> SweepWorld:
    return SweepWorld(monkeypatch)


def env_with(cell: dict[str, Any], base: dict[str, str] = BASE_ENV) -> dict[str, str]:
    return {**base, "PORTAL_CELLS": json.dumps([cell, CELLS[1]])}


# === configuration ===============================================================================


def test_the_sweep_role_of_a_cell_is_read_by_every_function_that_reads_the_cells():
    for settings in (
        load_settings(BASE_ENV),
        load_action_settings({**BASE_ENV, "PORTAL_ACTION_ROLE": "containment"}),
        load_sweeper_settings(SWEEPER_ENV),
    ):
        first, second = settings.cells
        assert first.sweep_role_arn == SWEEP_ROLE == CELLS[0]["sweepRoleArn"]
        assert first.containment_role_arn == CONTAINMENT_ROLE != first.sweep_role_arn
        # A cell that did not opt in to containment has neither role.
        assert (second.containment_role_arn, second.sweep_role_arn) == (None, None)


@pytest.mark.parametrize(
    ("change", "said"),
    [
        ({"sweepRoleArn": SWEEP_ROLE.replace(CELL_ACCOUNT, OTHER_ACCOUNT)}, "sweepRoleArn is not in the cell account"),
        (
            {"sweepRoleArn": SWEEP_ROLE.replace("arn:aws:", "arn:aws-cn:")},
            "sweepRoleArn is not in the partition of readerRoleArn",
        ),
        ({"containmentRoleArn": None, "containmentSpans": None}, "sweepRoleArn needs containmentRoleArn"),
        ({"sweepRoleArn": CONTAINMENT_ROLE}, "sweepRoleArn must not be the role named by containmentRoleArn"),
        ({"sweepRoleArn": "not-an-arn"}, "sweepRoleArn"),
        ({"sweepRoleArn": 7}, "sweepRoleArn"),
    ],
)
def test_a_sweep_role_that_cannot_be_the_cells_own_is_a_configuration_error(change, said):
    cell = {k: v for k, v in {**CELLS[0], **change}.items() if v is not None}
    for load, env in (
        (load_settings, BASE_ENV),
        (load_action_settings, {**BASE_ENV, "PORTAL_ACTION_ROLE": "containment"}),
        (load_sweeper_settings, SWEEPER_ENV),
    ):
        with pytest.raises(ConfigError, match=said):
            load(env_with(cell, env))
        # The twin: the cell as the blueprint writes it is accepted by the same loader.
        assert load(env_with(CELLS[0], env)).cells[0].sweep_role_arn == SWEEP_ROLE


def test_a_cell_with_a_containment_role_and_no_sweep_role_is_still_a_valid_configuration():
    """Contain and release must not stop working for a configuration written before there was a sweep role."""
    cell = {k: v for k, v in CELLS[0].items() if k != "sweepRoleArn"}
    for load, env in (
        (load_action_settings, {**BASE_ENV, "PORTAL_ACTION_ROLE": "containment"}),
        (load_sweeper_settings, SWEEPER_ENV),
    ):
        loaded = load(env_with(cell, env)).cells[0]
        assert (loaded.containment_role_arn, loaded.sweep_role_arn) == (CONTAINMENT_ROLE, None)


# === the role the sweeper assumes in a cell ============================================================


class CellBeforeTheSweepRole(FakeAssumed):
    """A cell that deployed containment before the sweeper had a role of its own.

    Its containment role is there and trusts the containment function. Its
    sweep role is not: the security token service answers AccessDenied for a
    role that does not exist, as it does for one that does not trust the caller.
    """

    def __init__(self, cell: Any, code: str = "AccessDenied") -> None:
        super().__init__(cell)
        self.code = code
        self.refused: list[str] = []

    def assumed(self, role_arn: str, *args: Any, **kwargs: Any) -> Any:
        if role_arn != CONTAINMENT_ROLE:
            self.refused.append(role_arn)
            raise client_error(self.code, "AssumeRole")
        return super().assumed(role_arn, *args, **kwargs)


def test_in_a_cell_without_the_sweep_role_a_sweep_fails_on_record_and_contain_and_release_still_work(world, read):
    world.assumed = CellBeforeTheSweepRole(world.cell)
    world.cell.streams[log_group()] = [session_stream("a")]
    # Contain works as before: the containment function uses the containment role.
    code, body = world.post("contain", claims=SEC)
    assert (code, body["state"], body["sessions"]["stopped"]) == (200, "contained", 1)
    assert [json.loads(sent["MessageBody"])["sweep"] for sent in world.queue.messages] == [2, 3]
    stopped_by_the_contain = list(world.cell.stopped)
    calls_before = list(world.cell.calls)

    run = Run(world)
    first, second = (sent["MessageBody"] for sent in world.queue.messages)
    # The sweep does not raise, so its message is not delivered again. It leaves its one event.
    assert run.handle(first) == "failed"
    assert world.assumed.refused == [SWEEP_ROLE]  # it asked for its own role, once, and for no other
    assert world.cell.calls == calls_before and world.cell.stopped == stopped_by_the_contain  # nothing done in the cell
    (event,) = run.sweep_events()
    assert (event["pk"], event["outcome"], event["sweep"]) == (SWEEP_KEY, "failed", "2")
    assert event["reason"] == (
        "Background sweep 2 stopped nothing: the cell has not deployed the sweep role; redeploy the "
        "agent-factory-portal-containment stage in the cell account (AssumeRole answered AccessDenied)."
    )
    assert sweeper.SWEEP_ROLE_NOT_DEPLOYED in event["reason"] and NOT_DEPLOYED in sweeper.SWEEP_ROLE_NOT_DEPLOYED
    assert (event["status_before"], event["status_after"]) == ("unknown", "unknown")
    assert "sessions_found" not in event and "sessions_stopped" not in event  # it claims to have found nothing
    # A second delivery of the same message adds nothing.
    assert run.handle(first) == "repeated" and len(run.sweep_events()) == 1
    # The view says so: both sweeps are counted when they have reported, neither proves quiet,
    # and the reason to contain again is that a sweep failed.
    assert run.handle(second) == "failed"
    view = read(world.record_id, SRE)[1]
    assert view["sweeps"] == {"scheduled": 2, "done": 2} and view["quiet_at"] is None
    assert view["repeat_reason"] == "sweep_failed" and view["repeat_detail"] == sweeps.REPEAT_REASONS["sweep_failed"]
    assert [e["outcome"] for e in view["events"] if e["action"] == "sweep"] == ["failed", "failed"]
    assert NOT_DEPLOYED in view["events"][0]["reason"]
    # Release works as before, by a second person.
    assert world.post("release", claims=SEC)[0] == 403
    code, body = world.post("release", claims=PAT)
    assert (code, body["state"]) == (200, "not_contained")


def test_once_the_cell_has_deployed_the_sweep_role_the_next_sweeps_run(world):
    """The twin of the test above, and the upgrade order: the same sweeper, the cell redeployed."""
    world.assumed = CellBeforeTheSweepRole(world.cell)
    world.cell.streams[log_group()] = [session_stream("a")]
    request_id = contained(world)
    run = Run(world)
    assert run.handle(body_of(2, request_id)) == "failed" and world.cell.stopped == []
    # The cell's containment stage is deployed again: the sweep role exists and trusts the sweeper.
    world.assumed = FakeAssumed(world.cell)
    run = Run(world)
    assert run.handle(body_of(3, request_id)) == "allowed"
    assert world.cell.stopped == [(sid("a"), "DEFAULT")]
    assert {role for role, _, _, _ in world.cell.assumed} == {SWEEP_ROLE}
    assert [(e["sweep"], e["outcome"]) for e in run.sweep_events()] == [("2", "failed"), ("3", "allowed")]
    # The sweep that failed is not run again: it left its event.
    assert run.handle(body_of(2, request_id)) == "repeated"


@pytest.mark.parametrize("code", ["ThrottlingException", "RegionDisabledException", "EndpointConnectionError"])
def test_a_sweep_role_that_cannot_be_assumed_for_another_cause_is_not_called_undeployed(world, code):
    world.assumed = CellBeforeTheSweepRole(world.cell, code)
    world.cell.streams[log_group()] = [session_stream("a")]
    contained(world)
    run = Run(world)
    assert run.handle(body_of()) == "failed"
    (event,) = run.sweep_events()
    assert event["reason"] == (
        f"Background sweep 2 stopped nothing: the cell's sweep role could not be assumed ({code}), "
        "so it is not known whether the Runtime is still contained."
    )
    assert "redeploy" not in event["reason"] and world.cell.stopped == [] and world.cell.calls == []


def test_the_sweeper_never_falls_back_to_the_containment_role(world):
    """A configuration that names no sweep role for a cell that can be contained."""
    cell = {k: v for k, v in CELLS[0].items() if k != "sweepRoleArn"}
    world.cell.streams[log_group()] = [session_stream("a")]
    contained(world)
    run = Run(world, env_with(cell, SWEEPER_ENV))
    assert run.handle(body_of()) == "failed"
    # No role was assumed at all: not the containment role, and not an empty one.
    assert world.cell.assumed == [] and world.assumed.session_policies == []
    assert world.cell.calls == [] and world.cell.stopped == []
    (event,) = run.sweep_events()
    assert event["reason"] == (
        "Background sweep 2 stopped nothing: the portal's configuration names no sweep role for the cell "
        "(sweepRoleArn); deploy the portal stage again."
    )
    assert event["pk"] == SWEEP_KEY and run.handle(body_of()) == "repeated"
    # The twin: with the sweep role named, the same message of the next sweep is run with that role.
    assert Run(world).handle(body_of(3)) == "allowed"
    assert {role for role, _, _, _ in world.cell.assumed} == {SWEEP_ROLE}
    assert world.cell.stopped == [(sid("a"), "DEFAULT")]


def test_a_message_for_a_cell_that_did_not_opt_in_is_still_refused_and_writes_nothing(world):
    """Having a sweep role decides nothing about which Runtimes are swept: the containment opt-in does."""
    cell = {k: v for k, v in CELLS[0].items() if k not in ("containmentRoleArn", "sweepRoleArn", "containmentSpans")}
    contained(world)
    before = dict(world.dynamo.items)
    run = Run(world, env_with(cell, SWEEPER_ENV))
    assert run.handle(body_of()) == "invalid"
    assert world.dynamo.items == before and world.dynamo.calls == [] and world.cell.assumed == []


# === the leading keys each role is given ===============================================================


class LeadingKeys(FakeDynamo):
    """The audit table as a role with leading-key conditions sees it.

    A write or a read under a partition key that matches none of the role's
    patterns is refused, as IAM refuses it: AccessDeniedException.
    """

    def __init__(self, items: dict, *, write: tuple[str, ...], read: tuple[str, ...]) -> None:
        super().__init__()
        self.items = items  # the one table, shared by the functions
        self.write, self.read = write, read
        self.denied: list[tuple[str, str]] = []

    def put_item(self, TableName: str, Item: dict, ConditionExpression: str, **expression: Any) -> dict[str, Any]:  # noqa: N803
        if not Item["pk"]["S"].startswith(self.write):
            self.denied.append(("PutItem", Item["pk"]["S"]))
            raise client_error("AccessDeniedException", "PutItem")
        return super().put_item(TableName, Item, ConditionExpression, **expression)

    def get_paginator(self, operation: str) -> Any:
        pages = super().get_paginator(operation)
        table = self

        class Guarded:
            def paginate(self, **kwargs: Any) -> Any:
                pk = kwargs["ExpressionAttributeValues"][":pk"]["S"]
                if not pk.startswith(table.read):
                    table.denied.append(("Query", pk))
                    raise client_error("AccessDeniedException", "Query")
                return pages.paginate(**kwargs)

        return Guarded()


# As the construct grants them (IAM_ACTIONS.md, "The audit table, by partition key").
BOTH = ("CONTAINMENT#", "SWEEP#")


def as_containment(world: SweepWorld) -> LeadingKeys:
    return LeadingKeys(world.dynamo.items, write=("CONTAINMENT#",), read=BOTH)


def as_sweeper(world: SweepWorld) -> LeadingKeys:
    return LeadingKeys(world.dynamo.items, write=("SWEEP#",), read=BOTH)


def test_each_function_keeps_to_the_leading_keys_of_its_role(world):
    """A whole containment (contain, its sweeps, a refused and an allowed release) under the two roles' keys."""
    world.cell.streams[log_group()] = [session_stream("a")]
    world.dynamo = containment_table = as_containment(world)
    assert world.post("contain", claims=SEC)[0] == 200
    assert world.post("contain", claims=PAT)[1]["retry_after_seconds"] is not None  # read the sweeps so far
    sweeper_table = as_sweeper(world)
    world.dynamo = sweeper_table
    run = Run(world)
    for sent in world.queue.messages:
        assert run.handle(sent["MessageBody"]) == "allowed"
    world.dynamo = containment_table
    assert world.post("release", claims=SEC)[0] == 403
    assert world.post("release", claims=PAT)[0] == 200
    assert containment_table.denied == [] and sweeper_table.denied == []
    # What each wrote: the sweeper only under SWEEP#, the containment function only under CONTAINMENT#.
    by_partition: dict[str, set[str]] = {}
    for (pk, sk), item in world.dynamo.items.items():
        kind = item.get("action", item.get("kind", {})).get("S", "?")
        by_partition.setdefault(pk, set()).add(f"{sk.split('#', 1)[0]}:{kind}")
    assert by_partition == {
        KEY: {"EVENT:contain", "EVENT:release", "OTHER:contain", "OTHER:release", "ONCE:release"},
        SWEEP_KEY: {"OTHER:sweep", "SWEEP:sweep_claim"},
    }


def test_under_the_sweepers_keys_a_write_into_the_runtimes_partition_is_refused(world):
    """The twin: the table fake does refuse, so the test above would notice a sweeper that wrote there."""
    from portal_api.actions import audit_writer

    table = as_sweeper(world)
    event = sweep_event(REQUEST_ID, 2)
    with pytest.raises(Exception, match="AccessDeniedException"):
        audit_writer.put_event(table, TABLE, KEY, event, prefix=audit_reader.OTHER_PREFIX)
    with pytest.raises(Exception, match="AccessDeniedException"):
        audit_writer.put_event(table, TABLE, KEY, event)
    assert table.denied == [("PutItem", KEY), ("PutItem", KEY)] and world.dynamo.items == {}
    audit_writer.put_event(table, TABLE, SWEEP_KEY, event, prefix=audit_reader.OTHER_PREFIX)
    assert list(world.dynamo.items) == [(SWEEP_KEY, f"OTHER#{event.at}#{event.event_id}")]
    # And the containment function's keys refuse the sweeper's partition.
    with pytest.raises(Exception, match="AccessDeniedException"):
        audit_writer.claim_sweep(as_containment(world), TABLE, RUNTIME_ARN, REQUEST_ID, 2)
    assert audit_writer.claim_sweep(table, TABLE, RUNTIME_ARN, REQUEST_ID, 2) is True


# === both partitions read as one history ===============================================================


def mixed(world: SweepWorld) -> tuple[str, str]:
    """A containment whose first sweeps were written before the sweeper had a partition of its own.

    A contain 60 minutes ago with its sweeps 2 and 3 in the Runtime's own
    partition (the old place), and a repeated contain 30 minutes ago with
    its sweeps 2 and 3 in the sweeper's partition (the new place).
    """
    first = contained(world, minutes_ago=60, scheduled=2)
    put(world, sweep_event(first, 2, 58))
    put(world, sweep_event(first, 3, 45))
    second = again(world, minutes_ago=30, scheduled=2)
    put(world, sweep_event(second, 2, 28), key=SWEEP_KEY)
    put(world, sweep_event(second, 3, 15), key=SWEEP_KEY)
    return first, second


def in_the_old_place(world: SweepWorld) -> None:
    """Move every sweep of the sweeper's partition into the Runtime's own: the same history, written the old way."""
    for (pk, sk), item in list(world.dynamo.items.items()):
        if pk == SWEEP_KEY and sk.startswith("OTHER#"):
            del world.dynamo.items[(pk, sk)]
            world.dynamo.items[(KEY, sk)] = {**item, "pk": {"S": KEY}}


def test_old_and_new_sweeps_are_read_as_one_history_in_order(world, read):
    first, second = mixed(world)
    expected = [
        ("sweep", second, 3),
        ("sweep", second, 2),
        ("contain", second, None),
        ("contain", second, None),
        ("sweep", first, 3),
        ("sweep", first, 2),
        ("contain", first, None),
        ("contain", first, None),
    ]
    histories = {
        "view": audit_reader.read_history(world.dynamo, TABLE, RUNTIME_ARN),
        "before a contain": audit_reader.read_newest(world.dynamo, TABLE, RUNTIME_ARN),
        "sweeper": audit_reader.read_for_sweep(world.dynamo, TABLE, RUNTIME_ARN, first),
    }
    # The sweeper takes sweeps from its own partition alone (SWP-4): the two in the old place are not there.
    for_the_sweeper = [row for row in expected if row[0] != "sweep" or row[1] == second]
    for name, history in histories.items():
        wanted = for_the_sweeper if name == "sweeper" else expected
        assert [(e.action, e.request_id, e.sweep) for e in history.events] == wanted, name
        assert (history.cut, history.settled, history.holder.event.actor_subject) == (False, True, "sec-1"), name
        # The containment that holds began with the first contain: everything but its intent is "since".
        assert history.holder.current == len(wanted) - 1, name
    # A sweep message for the repeated contain reads back to its intent: its own sweeps, not the older ones.
    recent = audit_reader.read_for_sweep(world.dynamo, TABLE, RUNTIME_ARN, second)
    assert [(e.action, e.request_id, e.sweep) for e in recent.events[:4]] == expected[:4]
    # The rules give the same answers as over the same history written the old way.
    now = test_sweeps.time_of_day()

    def answers() -> tuple[Any, ...]:
        events = audit_reader.read_history(world.dynamo, TABLE, RUNTIME_ARN).events
        timing = {
            "repeat_after_seconds": containment_timing.REPEAT_AFTER_SECONDS,
            "sweeps_over_after_seconds": containment_timing.SWEEPS_OVER_AFTER_SECONDS,
            "recheck_seconds": containment_timing.REPEAT_RECHECK_SECONDS,
        }
        return (
            sweeps.summary(events, events[-1].at, containment_timing.CONTAIN_DELAY_SECONDS),
            [sweeps.recorded(events, request_id, number) for request_id in (first, second) for number in (1, 2, 3)],
            sweeps.repeat_too_soon(events, now, **timing),
            sweeps.repeat_signal(
                events,
                events[-1].at,
                now,
                contain_delay_seconds=containment_timing.CONTAIN_DELAY_SECONDS,
                sweep_delays_seconds=containment_timing.SWEEP_DELAYS_SECONDS,
                **timing,
            ),
            [(e.event_id, e.at) for e in events],
        )

    new_way = answers()
    view_new = read(world.record_id, SRE)[1]
    in_the_old_place(world)
    assert not [key for key in world.dynamo.items if key[0] == SWEEP_KEY]
    assert answers() == new_way
    assert new_way[0].scheduled == 4 and new_way[0].done == 4 and new_way[0].quiet_at is not None
    assert new_way[1] == [False, True, True, False, True, True]
    view_old = read(world.record_id, SRE)[1]
    for name in ("events", "sweeps", "quiet_at", "contained_at", "repeat_after_seconds", "repeat_reason", "partial"):
        assert view_new[name] == view_old[name], name
    assert view_new["sweeps"] == {"scheduled": 4, "done": 4}


def test_the_sweeper_goes_by_its_own_partition_and_runs_no_sweep_twice(world):
    first, second = mixed(world)
    run = Run(world)
    before = dict(world.dynamo.items)
    # A sweep that left its event in the sweeper's partition is not run again.
    for number in (2, 3):
        assert run.handle(body_of(number, second)) == "repeated"
    assert world.dynamo.items == before and world.cell.calls == []
    # One whose event lies in the old place is not known to this sweeper (SWP-4): its message, if it
    # comes again, runs it once more, into the sweeper's partition, and then never again.
    assert run.handle(body_of(2, first)) == "allowed"
    added = set(world.dynamo.items) - set(before)
    assert {key[0] for key in added} == {SWEEP_KEY}
    assert sorted(key[1].split("#")[0] for key in added) == ["OTHER", "SWEEP"]
    settled = dict(world.dynamo.items)
    assert run.handle(body_of(2, first)) == "repeated"
    assert world.dynamo.items == settled
    before = settled
    # The twin: a sweep that is in neither place is run, and goes into the sweeper's partition.
    third = again(world, minutes_ago=20)
    assert run.handle(body_of(2, third)) == "allowed"
    (new,) = (
        set(world.dynamo.items)
        - set(before)
        - {(SWEEP_KEY, f"SWEEP#{third}#2")}
        - {key for key in world.dynamo.items if key[0] == KEY}
    )
    assert new[0] == SWEEP_KEY and new[1].startswith("OTHER#")


def flood(world: SweepWorld, count: int, key: str, *, since_minutes: float = 50.0) -> None:
    """``count`` sweep events of other requests, each a millisecond after the last, newer than the contain."""
    for n in range(count):
        event = sweep_event(f"{n:08x}-aaaa-4a6b-8c7d-9e0f1a2b3c4d", 2, since_minutes - n / 60_000)
        put(world, event, key=key)


@pytest.mark.parametrize("key", [KEY, SWEEP_KEY], ids=["the old place", "the sweeper's partition"])
def test_a_read_that_was_cut_in_either_place_says_so(world, key):
    """More sweeps since the contain than a read takes in: what was read does not hold them all."""
    request_id = contained(world, minutes_ago=60)
    flood(world, audit_reader.MAX_DECISION_EVENTS + 50, key)
    forget(world.dynamo)
    view = audit_reader.read_history(world.dynamo, TABLE, RUNTIME_ARN)
    assert view.cut is True and view.holder.event.actor_subject == "sec-1"
    for_sweep = audit_reader.read_for_sweep(world.dynamo, TABLE, RUNTIME_ARN, request_id)
    assert for_sweep.cut is True
    # Every read is bounded, in that partition too.
    assert world.dynamo.items_read <= 2 * (2 + audit_reader.MAX_DECISION_EVENTS + audit_reader.PAGE_SIZE)
    # So the sweeper does not run a sweep it cannot tell from one that has run.
    run = Run(world)
    assert run.handle(body_of(2, request_id)) == "no_contain"
    assert world.cell.calls == [] and world.dynamo.claims() == []


@pytest.mark.parametrize("key", [KEY, SWEEP_KEY], ids=["the old place", "the sweeper's partition"])
def test_a_read_that_reached_the_contain_in_both_places_is_not_cut(world, key):
    """The twin: many sweeps, all older than the contain. Both reads stop at the contain's time and are whole."""
    flood(world, audit_reader.MAX_DECISION_EVENTS + 50, key, since_minutes=600.0)
    request_id = contained(world, minutes_ago=60)
    world.cell.streams[log_group()] = [session_stream("a")]
    forget(world.dynamo)
    assert audit_reader.read_history(world.dynamo, TABLE, RUNTIME_ARN).cut is False
    assert audit_reader.read_for_sweep(world.dynamo, TABLE, RUNTIME_ARN, request_id).cut is False
    # One page of that partition was enough for each read: the 2,000 older sweeps were not asked for.
    assert world.dynamo.items_read == 2 * (2 + audit_reader.PAGE_SIZE)
    assert Run(world).handle(body_of(2, request_id)) == "allowed"
    assert world.cell.stopped == [(sid("a"), "DEFAULT")]


# === nothing in the sweeper's partition is a contain or a release ======================================


def forged(action: str, outcome: str, who: str, minutes: float, phase: str = "result", **extra: Any) -> AuditEvent:
    """An event as the sweeper's role could write one: any content, under its own partition."""
    return AuditEvent(
        event_id=f"forged-{action}-{phase}-{who}-{minutes}",
        request_id=extra.pop("request_id", FORGED),
        at=minutes_ago(minutes),
        phase=phase,
        action=action,
        outcome=outcome,
        reason="forged",
        actor_subject=who,
        actor_label=who,
        actor_role="security",
        tenant_id="ws1",
        runtime_arn=RUNTIME_ARN,
        **extra,
    )


def a_release_and_a_contain_by_someone_else(world: SweepWorld, key: str, prefix: str) -> None:
    """What would let the person who contained release alone, if a release read it.

    A release that was allowed, and after it a contain by another person:
    the holder would then be that person, and ``sec-1`` a second person.
    """
    put(world, forged("release", "allowed", "accomplice", 3, "intent"), key=key, prefix=prefix)
    put(world, forged("release", "allowed", "accomplice", 2.9), key=key, prefix=prefix)
    other = "0b0b0b0b-4e5f-4a6b-8c7d-9e0f1a2b3c4d"
    put(world, forged("contain", "allowed", "accomplice", 2, "intent", request_id=other), key=key, prefix=prefix)
    counts = {"sessions_found": 0, "sessions_stopped": 0, "sessions_failed": 0, "status_after": "contained"}
    put(world, forged("contain", "allowed", "accomplice", 1.9, request_id=other, **counts), key=key, prefix=prefix)


@pytest.mark.parametrize("prefix", [audit_reader.EVENT_PREFIX, audit_reader.OTHER_PREFIX])
def test_a_contain_or_release_written_into_the_sweepers_partition_does_not_change_who_holds_it(world, read, prefix):
    """The second half of finding M-4: the sweeper's role writes a release, so that the container can release alone."""
    contained(world, minutes_ago=60)  # by sec-1, an hour ago
    a_release_and_a_contain_by_someone_else(world, SWEEP_KEY, prefix)
    forget(world.dynamo)
    # The person who contained is still the holder, and still cannot release.
    code, body = world.post("release", claims=SEC)
    assert code == 403 and "CON-03-N" in body["detail"]
    # The release rule never looked at the sweeper's partition at all.
    assert SWEEP_KEY not in world.dynamo.queried and world.dynamo.prefixes[0] == (KEY, "EVENT#")
    trail, holder = audit_reader.read_holder(world.dynamo, TABLE, RUNTIME_ARN)
    assert holder.event.actor_subject == "sec-1" and holder.decided is True
    assert {e.actor_subject for e in trail.events} == {"sec-1"}
    # No reader of the history takes the forged events for events of the history.
    for history in (
        audit_reader.read_history(world.dynamo, TABLE, RUNTIME_ARN),
        audit_reader.read_newest(world.dynamo, TABLE, RUNTIME_ARN),
        audit_reader.read_for_sweep(world.dynamo, TABLE, RUNTIME_ARN, FORGED),
    ):
        assert history.holder.event.actor_subject == "sec-1"
        assert "accomplice" not in {e.actor_subject for e in history.events}
    view = read(world.record_id, PAT)[1]
    assert (view["state"], view["contained_by"]) == ("contained", "sec-1")
    assert "accomplice" not in json.dumps(view)
    assert read(world.record_id, SEC)[1]["contained_by_me"] is True
    # A second person still can release.
    assert world.post("release", claims=PAT)[0] == 200


def test_the_same_events_in_the_runtimes_own_partition_do_change_who_holds_it(world, read):
    """The twin: written where the containment function writes, they are the history. Only its role can."""
    contained(world, minutes_ago=60)  # by sec-1, an hour ago
    a_release_and_a_contain_by_someone_else(world, KEY, audit_reader.EVENT_PREFIX)
    _, holder = audit_reader.read_holder(world.dynamo, TABLE, RUNTIME_ARN)
    assert holder.event.actor_subject == "accomplice"
    assert read(world.record_id, PAT)[1]["contained_by"] == "accomplice"
    code, body = world.post("release", claims=SEC)
    assert (code, body["state"]) == (200, "not_contained")


def a_contain_that_did_its_work_a_minute_ago(world: SweepWorld, key: str) -> None:
    counts = {"sessions_found": 0, "sessions_stopped": 0, "sessions_failed": 0, "sweeps_scheduled": 2}
    event = forged("contain", "unchanged", "accomplice", 1, sweeps_scheduled_numbers="2,3", **counts)
    put(world, event, key=key, prefix=audit_reader.OTHER_PREFIX)


def test_a_contain_written_into_the_sweepers_partition_does_not_hold_a_real_contain_back(world):
    """Otherwise the sweeper's role could make every repeated contain answer at once, and do nothing."""
    contained(world, minutes_ago=60)
    world.cell.streams[log_group()] = [session_stream("a")]
    a_contain_that_did_its_work_a_minute_ago(world, SWEEP_KEY)
    code, body = world.post("contain", claims=PAT)
    assert code == 200 and body["retry_after_seconds"] is None
    assert body["sessions"]["stopped"] == 1 and world.cell.stopped == [(sid("a"), "DEFAULT")]


def test_the_same_contain_in_the_runtimes_own_partition_does_hold_it_back(world):
    """The twin: a contain that did its work a minute ago, on record where the containment function writes."""
    contained(world, minutes_ago=60)
    world.cell.streams[log_group()] = [session_stream("a")]
    a_contain_that_did_its_work_a_minute_ago(world, KEY)
    code, body = world.post("contain", claims=PAT)
    assert code == 200 and body["retry_after_seconds"] is not None
    assert world.cell.stopped == []


def test_a_contain_written_into_the_sweepers_partition_schedules_no_sweep(world):
    """The sweeper cannot admit a sweep to itself: the contain it names must be in the Runtime's own partition."""
    contained(world)  # a real containment
    world.cell.streams[log_group()] = [session_stream("a")]
    for prefix in (audit_reader.EVENT_PREFIX, audit_reader.OTHER_PREFIX):
        put(world, forged("contain", "allowed", "accomplice", 30, "intent"), key=SWEEP_KEY, prefix=prefix)
        put(
            world,
            forged("contain", "allowed", "accomplice", 29.9, sweeps_scheduled=3, sweeps_scheduled_numbers="1,2,3"),
            key=SWEEP_KEY,
            prefix=prefix,
        )
    before = dict(world.dynamo.items)
    run = Run(world)
    for number in (1, 2, 3):
        assert run.handle(body_of(number, FORGED)) == "no_contain"
    assert world.dynamo.items == before and world.cell.calls == [] and world.cell.stopped == []
    # The twin: the real contain's sweep is run.
    assert run.handle(body_of(2)) == "allowed" and world.cell.stopped == [(sid("a"), "DEFAULT")]


def test_only_sweep_events_are_taken_from_the_sweepers_partition(world):
    contained(world, minutes_ago=60)
    put(world, sweep_event(REQUEST_ID, 2, 50), key=SWEEP_KEY)
    for action in ("contain", "release", "approve", "review", "submit"):
        put(world, forged(action, "allowed", "accomplice", 40), key=SWEEP_KEY, prefix=audit_reader.OTHER_PREFIX)
    trail, read_events = audit_reader._read_sweeps(world.dynamo, TABLE, RUNTIME_ARN)
    assert [e.action for e in trail.events] == ["sweep"] and len(trail.items) == 1 and trail.ended is True
    assert len(read_events) == 6  # all were read; five were dropped
    # A sweep written there is read whoever its actor says it is: it is still only a sweep.
    odd = sweep_event(REQUEST_ID, 3, 30).model_copy(update={"actor_subject": "sec-1", "actor_role": "security"})
    put(world, odd, key=SWEEP_KEY)
    history = audit_reader.read_history(world.dynamo, TABLE, RUNTIME_ARN)
    assert [(e.action, e.sweep) for e in history.events[:2]] == [("sweep", 3), ("sweep", 2)]
    assert audit_reader.holder(history.events).event.request_id == REQUEST_ID  # a sweep is nobody's contain
