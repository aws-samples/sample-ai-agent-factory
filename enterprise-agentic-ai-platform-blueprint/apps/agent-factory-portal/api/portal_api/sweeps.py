# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0
"""Background sweeps of a contained Runtime: the queue message, and how sweeps read back. Pure.

A contain denies new invocations and stops the sessions it finds inside the
request. It then leaves messages on a queue, and a sweeper function reads each
one later and stops whatever sessions the Runtime still has. This module holds
what the containment function, the sweeper and the read API share. It makes no
AWS call.

- The message, and its validation. The sweeper treats every message as
  untrusted input: anyone who can write to the queue, or invoke the sweeper,
  chooses its content.
- Which contain a message belongs to, as the Runtime's history holds it:
  whether that contain can have scheduled a sweep, whether this sweep has
  already left its event, and when it is due. A message proves none of that.
- What the sweeps of a containment add up to when read back from the audit
  trail: how many were scheduled, how many have run, and since when the agent
  is known to be quiet.
"""

from __future__ import annotations

import datetime as dt
import json
import math
import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from typing import Any

from portal_api import arns
from portal_api.mappers.common import parse_instant

KIND = "containment_sweep"
VERSION = 1
SWEEP_NUMBERS = (1, 2, 3)
MAX_BODY_CHARACTERS = 2048

# Who a sweep is recorded as. A sweep is the portal's own act, not a person's.
ACTOR_SUBJECT = "agent-factory-portal"
ACTOR_LABEL = "Agent Factory Portal (background sweep)"
ACTOR_ROLE = "system"

ALLOWED, FAILED, SKIPPED = "allowed", "failed", "skipped"

# The same shape the containment function accepts for a Runtime. Whether it is the spelling the
# portal uses for that Runtime is the sweeper's to check, against its own configuration.
RUNTIME_ARN = arns.RUNTIME_ARN
# ASCII only, and applied with ``fullmatch``.
_RECORD_ID = re.compile(r"[A-Za-z0-9]{12}", re.ASCII)
_REQUEST_ID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", re.ASCII)
_KEYS = frozenset({"version", "kind", "sweep", "runtime_arn", "agent_id", "request_id"})


class InvalidMessage(ValueError):
    """The message is not a sweep request. Nothing in it is used: only ``reason`` goes to the log."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


@dataclass(frozen=True)
class SweepMessage:
    """One sweep to run. The Runtime ARN is the identity of what is swept; the agent id is informational."""

    sweep: int  # 1, 2 or 3
    runtime_arn: str
    agent_id: str  # the id the contain was addressed with: a registry record id or the Runtime id
    request_id: str  # the contain's request id, which the sweep's audit event carries

    @property
    def runtime_id(self) -> str:
        return self.runtime_arn.rsplit("/", 1)[-1]


def encode(message: SweepMessage) -> str:
    """The message body. Small, and it holds no secret and no role."""
    return json.dumps(
        {
            "version": VERSION,
            "kind": KIND,
            "sweep": message.sweep,
            "runtime_arn": message.runtime_arn,
            "agent_id": message.agent_id,
            "request_id": message.request_id,
        },
        sort_keys=True,
        separators=(",", ":"),
    )


def decode(body: Any) -> SweepMessage:
    """The sweep a message body asks for, or ``InvalidMessage``. Nothing in the body is trusted.

    Whether the Runtime's account and Region are a configured cell is not known
    here; the sweeper checks that against its own configuration.
    """
    if not isinstance(body, str) or len(body) > MAX_BODY_CHARACTERS:
        raise InvalidMessage("the body is not a short text")
    try:
        data = json.loads(body)
    except ValueError as exc:
        raise InvalidMessage("the body is not JSON") from exc
    if not isinstance(data, dict):
        raise InvalidMessage("the body is not a JSON object")

    runtime_arn = data.get("runtime_arn")
    if not isinstance(runtime_arn, str) or not RUNTIME_ARN.fullmatch(runtime_arn):
        raise InvalidMessage("runtime_arn is not a Runtime ARN")
    if set(data) != _KEYS:
        raise InvalidMessage("the body does not hold exactly the expected fields")
    if data["version"] != VERSION or isinstance(data["version"], bool) or data["kind"] != KIND:
        raise InvalidMessage("the version or kind is not one this sweeper knows")
    sweep = data["sweep"]
    if isinstance(sweep, bool) or not isinstance(sweep, int) or sweep not in SWEEP_NUMBERS:
        raise InvalidMessage("sweep is not 1, 2 or 3")
    agent_id = data["agent_id"]
    runtime_id = runtime_arn.rsplit("/", 1)[-1]
    # An agent with no registration is addressed by its Runtime id, which must be this Runtime's.
    if not isinstance(agent_id, str) or not (_RECORD_ID.fullmatch(agent_id) or agent_id == runtime_id):
        raise InvalidMessage("agent_id is neither a registration id nor this Runtime's id")
    request_id = data["request_id"]
    if not isinstance(request_id, str) or not _REQUEST_ID.fullmatch(request_id):
        raise InvalidMessage("request_id is not a request id")
    return SweepMessage(sweep=sweep, runtime_arn=runtime_arn, agent_id=agent_id, request_id=request_id)


def sweeps_to_schedule(first_needed: bool) -> tuple[int, ...]:
    """The sweep numbers a contain schedules: the first only when the request left something undone."""
    return SWEEP_NUMBERS if first_needed else SWEEP_NUMBERS[1:]


# --- the contain a sweep belongs to, as the history holds it -----------------------------------


_NUMBERS = re.compile(r"[1-3](,[1-3]){0,2}", re.ASCII)


def encode_numbers(numbers: Iterable[int]) -> str | None:
    """The sweep numbers a contain scheduled, as its result event holds them: "2,3". ``None`` for none."""
    return ",".join(str(number) for number in sorted(set(numbers))) or None


def decode_numbers(value: Any) -> frozenset[int]:
    """The sweep numbers a result event lists. Anything that is not such a list lists none."""
    if not isinstance(value, str) or not _NUMBERS.fullmatch(value):
        return frozenset()
    return frozenset(int(number) for number in value.split(","))


@dataclass(frozen=True)
class Scheduler:
    """The contain a sweep message names, found in the Runtime's containment history."""

    position: int  # where its newest event is among the events that were given (newest first)
    began: dt.datetime  # the time of its oldest event among them: its intent, when that was read
    # The sweep numbers its result says it scheduled. ``None`` when the history holds no such
    # list: the contain has left no result (yet), or its result was written before results held one.
    numbers: frozenset[int] | None = None
    has_result: bool = False
    # The id the contain was addressed with, as its own events carry it: a registry record id or
    # the Runtime id. The sweep's event carries the same, whatever a message says.
    agent_id: str | None = None


def scheduler(events: Sequence[Any], request_id: str) -> Scheduler | None:
    """The contain with this request id, when the history says that it can have scheduled a sweep.

    ``events`` are the Runtime's containment events, newest first. A message
    names the contain that scheduled it by that contain's request id, and
    anyone who can invoke the sweeper can write any id there. So the id
    counts only when the history holds a contain under it that got as far as
    scheduling:

    - its result says ``allowed`` or ``unchanged`` and counts the sweeps it
      scheduled. A contain that failed, one that scheduled nothing (no
      queue), and one that was answered at once because it came too soon
      scheduled none; or
    - it has no result yet and its intent was allowed. The first sweep can
      arrive before the contain has written its result, and a result can be
      lost; the intent is written before anything is done.

    ``None`` means that no sweep belongs to that id: nothing is run and
    nothing is written for it.
    """
    own = [(index, event) for index, event in enumerate(events) if _is_contain(event, request_id)]
    result = next((event for _, event in own if event.phase == "result"), None)
    if result is not None:
        if result.outcome not in (ALLOWED, "unchanged") or not result.sweeps_scheduled:
            return None
    elif not any(event.phase == "intent" and event.outcome == ALLOWED for _, event in own):
        return None
    times = [at for _, event in own if (at := parse_instant(event.at)) is not None]
    if not times:
        return None
    numbers = None
    if result is not None and result.sweeps_scheduled_numbers is not None:
        numbers = decode_numbers(result.sweeps_scheduled_numbers)
    return Scheduler(
        position=own[0][0],
        began=min(times),
        numbers=numbers,
        has_result=result is not None,
        agent_id=next((event.agent_id for _, event in own if event.agent_id), None),
    )


def admits(contain: Scheduler, number: int) -> bool | None:
    """Whether the contain scheduled sweep ``number``. ``None`` when its history does not say yet.

    A contain's result lists the sweeps it scheduled, and only those are
    admitted: a first sweep for a contain that needed none would run at
    once and count as one of its sweeps, so that the view would show a
    sweep as done that has not run.

    Without a result the list is not known. The second and third sweep are
    scheduled by every contain, so they are admitted. The first is not
    (``None``): its contain may still be writing its result, and the
    sweeper waits for it. A result that never comes was lost, and a first
    sweep is then not admitted.

    A result written before results held the list admits every number, as
    the sweeper did when that contain was made.
    """
    if contain.numbers is not None:
        return number in contain.numbers
    if contain.has_result:
        return True
    return None if number == SWEEP_NUMBERS[0] else True


def _is_contain(event: Any, request_id: str) -> bool:
    return event.action == "contain" and event.request_id == request_id


def intent_read(events: Iterable[Any], request_id: str) -> bool:
    """Whether the intent of the contain with this request id is among these events.

    Everything else that carries that id (the contain's result, its sweeps)
    is newer than the intent, so a history read back as far as the intent
    holds all of it.
    """
    return any(_is_contain(event, request_id) and event.phase == "intent" for event in events)


def recorded(events: Iterable[Any], request_id: str, number: int) -> bool:
    """Whether sweep ``number`` of the contain with this request id has left its event, whatever its outcome."""
    return any(event.action == "sweep" and event.request_id == request_id and event.sweep == number for event in events)


def seconds_until_due(began: dt.datetime, number: int, now: dt.datetime, delays: Sequence[int]) -> float:
    """How long from ``now`` until sweep ``number`` of a contain that began at ``began`` is due.

    Zero or less means that it is due. A contain sends its messages last,
    after the events that ``began`` is taken from, and the queue holds each
    one back for its delay: so a message from the queue never arrives before
    this moment. One that does was not sent by the contain.
    """
    return (began + dt.timedelta(seconds=delays[number - 1]) - now).total_seconds()


# --- a contain repeated while the last one is still at work ---------------------------------


@dataclass(frozen=True)
class Repeat:
    """Why a contain of an already contained agent would add nothing now."""

    # When to ask again. Without a pending sweep that is when a contain does its work again. With
    # one it is the earliest that can be: the contain also waits for that sweep to report.
    wait_seconds: int
    sweeps_pending: bool  # background sweeps of this containment have not all reported yet
    since: str = ""  # the time of the last contain that did its work, as its event carries it
    # A sweep failed since the last contain that did its work: the wait is the short one.
    sweep_failed: bool = False


def newest_sweep(events: Iterable[Any]) -> tuple[dt.datetime, Any] | None:
    """The newest background sweep among these events, with its time. A sweep whose time cannot be read is not one."""
    swept = [(at, event) for event in events if event.action == "sweep" and (at := parse_instant(event.at)) is not None]
    return max(swept, key=lambda pair: pair[0]) if swept else None


def newest_sweep_failed(events: Iterable[Any], since: tuple[dt.datetime, Any] | None = None) -> bool:
    """Whether the newest background sweep among these events did not complete (outcome ``failed``).

    One test for the reason the view gives (``repeat_signal``) and for the
    wait (``repeat_too_soon``), so that the two go by the same sweep.

    ``since`` is a contain that did its work, with the time of its result.
    With it the answer is narrower: the failed sweep must also be one of
    that contain's own, or newer than its result. A sweep that failed
    before a contain did its work again says nothing about the sweeps of
    that contain.
    """
    newest = newest_sweep(events)
    if newest is None or newest[1].outcome != FAILED:
        return False
    if since is None:
        return True
    return newest[1].request_id == since[1].request_id or newest[0] > since[0]


def _worked(events: Iterable[Any]) -> list[tuple[dt.datetime, Any]]:
    """The contains that did their work, each with the time of its result. See ``repeat_too_soon``."""
    return [
        (at, event)
        for event in events
        if event.action == "contain" and event.phase == "result" and event.outcome in (ALLOWED, "unchanged")
        if event.sessions_found is not None and (at := parse_instant(event.at)) is not None
    ]


def repeat_too_soon(
    events: Iterable[Any],
    now: dt.datetime,
    *,
    repeat_after_seconds: int,
    sweeps_over_after_seconds: int,
    recheck_seconds: int,
) -> Repeat | None:
    """Whether a contain repeated now comes too soon after the last one, whose sweeps are still at work.

    ``events`` are the Runtime's events of the containment that holds (the
    one that began it and everything since), in any order. A contain did its
    work when its result is ``allowed`` or ``unchanged`` and carries session
    counts: it stopped the sessions it found and scheduled its sweeps. A
    contain that was answered at once because it came too soon leaves a
    result too, with no session counts; it is not one that did its work, or
    every repeat would start the pause anew.

    The repeat is too soon when the last such contain scheduled sweeps and
    is less than ``repeat_after_seconds`` old, or when a sweep of this
    containment has not left its event yet and can still be running (less
    than ``sweeps_over_after_seconds`` since the contain that scheduled it,
    not since the last one: a sweep that was lost long ago holds nothing
    back). Whatever the request left undone, those sweeps do.

    That holds only while the sweeps work. When the newest sweep of this
    containment did not complete, and it is a sweep of the last contain
    that did its work or newer than that contain (``newest_sweep_failed``),
    the pause is ``recheck_seconds`` from that contain and no longer, and a
    sweep that has not reported holds nothing back: nothing says that the
    sweeps still to come will do what that one did not. In a cell that has
    no sweep role yet every sweep fails, and containing again is then the
    only way to stop the sessions a contain left running, or one that
    started late. The short pause stays, so that a contain repeated without
    a break still does its work at most once in that time. A sweep that
    failed before the last contain did its work shortens nothing: that
    contain has done since what the sweep did not.

    ``None`` means: do the work. That is always the answer when the last
    contain scheduled no sweep (no queue is configured, or the sweeps could
    not be scheduled): containing again is then the only way to go on.
    """
    events = list(events)
    worked = _worked(events)
    if not worked:
        return None
    last_at, last = max(worked, key=lambda pair: pair[0])
    if not last.sweeps_scheduled:
        return None
    age = (now - last_at).total_seconds()
    if newest_sweep_failed(events, (last_at, last)):
        if age < recheck_seconds:
            return Repeat(math.ceil(recheck_seconds - age), False, last.at, sweep_failed=True)
        return None
    done = {(e.request_id, e.sweep) for e in events if e.action == "sweep" and e.sweep}
    # For each contain with a sweep that has not reported: how much longer that sweep can be running.
    unreported = [
        sweeps_over_after_seconds - (now - at).total_seconds()
        for at, event in worked
        if event.sweeps_scheduled
        and len({sweep for request_id, sweep in done if request_id == event.request_id}) < int(event.sweeps_scheduled)
    ]
    given_up_in = max((left for left in unreported if left > 0), default=0.0)
    pending = given_up_in > 0
    if age < repeat_after_seconds:
        return Repeat(math.ceil(repeat_after_seconds - age), pending, last.at)
    if pending:
        # The pause is over and a sweep is due or running. It usually reports within seconds, so
        # the answer is to ask again soon, and never later than the moment that sweep is given up.
        return Repeat(math.ceil(min(recheck_seconds, given_up_in)), True, last.at)
    return None


# --- reading the sweeps of a containment back from its events -----------------------------


@dataclass(frozen=True)
class SweepSummary:
    scheduled: int = 0  # sweeps the containment that holds has scheduled
    done: int = 0  # of those, how many have left their event (whatever its outcome)
    # When the agent was first known to be quiet: the end of the first sweep that started after
    # every host applies the deny, read every session source completely, and left nothing running.
    quiet_at: str | None = None


def summary(events: Iterable[Any], contained_at: str | None, contain_delay_seconds: int) -> SweepSummary:
    """What the audit events say about the sweeps of the containment that began at ``contained_at``.

    ``events`` are the Runtime's containment events, in any order.

    ``scheduled`` and ``done`` count the sweeps of the contains of this
    containment (the one that holds it, and any repeated since). A sweep is
    matched to its contain by request id, so one that an earlier containment
    scheduled is not counted, and it counts once. The sweeper leaves one
    event for a sweep and runs none of an earlier containment; a history
    written before it did can hold both, and is read the same way.

    ``quiet_at`` takes every sweep that ran since the containment began,
    whoever scheduled it: what a sweep found is true whichever contain asked
    for it. A sweep is proof of quiet only when its outcome is ``allowed`` (it
    listed every session and nothing was left unstopped) and it started at
    least ``contain_delay_seconds`` after the containment began: before that,
    a host that has not applied the deny yet can still start a session.
    """
    began = parse_instant(contained_at)
    if began is None:
        return SweepSummary()
    events = list(events)
    scheduled = 0
    contains: set[str] = set()  # request ids of the contains that scheduled sweeps
    for event in events:
        if event.action != "contain" or event.phase != "result" or not event.sweeps_scheduled:
            continue
        at = parse_instant(event.at)
        if at is not None and at >= began:
            scheduled += int(event.sweeps_scheduled)
            contains.add(event.request_id)
    swept = [event for event in events if event.action == "sweep"]
    done = len({(event.request_id, event.sweep) for event in swept if event.sweep and event.request_id in contains})
    earliest = began + dt.timedelta(seconds=contain_delay_seconds)
    proofs = [
        (at, event.at)
        for event in swept
        if (at := parse_instant(event.at)) is not None and _is_proof(event, at, earliest)
    ]
    return SweepSummary(
        scheduled=scheduled,
        done=min(done, scheduled),
        quiet_at=min(proofs)[1] if proofs else None,
    )


def _is_proof(event: Any, at: dt.datetime, earliest: dt.datetime) -> bool:
    """Whether a sweep that ended at ``at`` is proof of quiet: it completed and started at ``earliest`` or later."""
    return event.outcome == ALLOWED and at - dt.timedelta(milliseconds=int(event.duration_ms or 0)) >= earliest


# --- whether containing again is worth it, as the view says it ------------------------------

# Why containing again is worth it: the word the view carries, and the sentence for it. A sentence
# names no person, no cause and no duration, so every role may read it.
REPEAT_REASONS: dict[str, str] = {
    "result_missing": (
        "The result of the contain is not on record, so it is not known whether the sessions that were "
        "running were stopped."
    ),
    "no_background_sweeps": (
        "No background sweep was scheduled for this containment, so a session that started after the "
        "contain has not been looked for."
    ),
    "sweeps_missing": "Not every background sweep of this containment could be scheduled.",
    "sweep_failed": "The latest background sweep did not complete.",
    "sweep_not_reported": "A background sweep of this containment never reported.",
    "sessions_left": ("The contain left sessions running, and no background sweep has confirmed since that none is."),
    "not_confirmed_quiet": ("Every background sweep has run, and none confirmed that no session is still running."),
}


@dataclass(frozen=True)
class RepeatSignal:
    """What the view says about containing again: when it does its work, and why it is worth it."""

    # In how many seconds a contain does its work again. ``None`` means now.
    after_seconds: int | None = None
    reason: str | None = None  # one word of ``REPEAT_REASONS``, or ``None``: nothing calls for it

    @property
    def detail(self) -> str | None:
        """The reason as a sentence."""
        return REPEAT_REASONS.get(self.reason or "")


def repeat_signal(
    events: Iterable[Any],
    contained_at: str | None,
    now: dt.datetime,
    *,
    contain_delay_seconds: int,
    sweep_delays_seconds: Sequence[int],
    repeat_after_seconds: int,
    sweeps_over_after_seconds: int,
    recheck_seconds: int,
) -> RepeatSignal:
    """Whether containing again is worth it, and when a contain does its work again.

    ``events`` are the Runtime's events of the containment that holds, which
    began at ``contained_at``, in any order. The wait is the one the
    containment function applies (``repeat_too_soon``, on the same events).
    The reason is the first of these that applies; ``None`` when none does:

    - ``result_missing``: no contain of this containment that did its work
      is on record, and no sweep has proved the agent quiet. A sweep that
      failed last gives ``sweep_failed`` there instead.
    - ``no_background_sweeps``: the last contain that did its work meant to
      schedule none (no queue is configured).
    - ``sweeps_missing``: it scheduled fewer than it meant to.
    - ``sweep_failed``: the newest sweep did not complete
      (``newest_sweep_failed``). When it failed since the last contain that
      did its work, the wait is the short one: a contain does its work
      again ``recheck_seconds`` after that contain, and not later.
    - ``sweep_not_reported``: a sweep was given up (it left no event within
      ``sweeps_over_after_seconds`` of its contain) and no sweep that is
      proof of quiet ended after it was due.
    - ``sessions_left``: the last contain left sessions running or did not
      list them cleanly, no proof of quiet is newer than it, and no sweep is
      still due.
    - ``not_confirmed_quiet``: there is no proof of quiet at all, and no
      sweep is still due.

    A sweep is proof of quiet as in ``summary``. A result written before
    results said how many sweeps were meant (``sweeps_wanted``) is read as
    meaning two when it scheduled one, and as many as it scheduled otherwise.
    """
    began = parse_instant(contained_at)
    if began is None:
        return RepeatSignal()
    kept = [event for event in events if (at := parse_instant(event.at)) is not None and at >= began]
    after = repeat_too_soon(
        kept,
        now,
        repeat_after_seconds=repeat_after_seconds,
        sweeps_over_after_seconds=sweeps_over_after_seconds,
        recheck_seconds=recheck_seconds,
    )
    after_seconds = after.wait_seconds if after is not None else None

    earliest = began + dt.timedelta(seconds=contain_delay_seconds)
    swept = [(at, event) for event in kept if event.action == "sweep" and (at := parse_instant(event.at)) is not None]
    proof = max((at for at, event in swept if _is_proof(event, at, earliest)), default=None)
    failed_last = newest_sweep_failed(kept)

    worked = _worked(kept)
    if not worked:
        if proof is None:
            return RepeatSignal(after_seconds, "result_missing")
        return RepeatSignal(after_seconds, "sweep_failed" if failed_last else None)
    last_at, last = max(worked, key=lambda pair: pair[0])
    scheduled = int(last.sweeps_scheduled or 0)
    if getattr(last, "sweeps_wanted", None) is not None:
        wanted = int(last.sweeps_wanted)
    else:
        wanted = 2 if scheduled == 1 else scheduled

    reported = {(event.request_id, event.sweep) for _, event in swept if event.sweep}
    due = given_up = False
    for contain_at, contain in worked:
        numbers = decode_numbers(contain.sweeps_scheduled_numbers)
        if not numbers and contain.sweeps_scheduled:
            numbers = frozenset(SWEEP_NUMBERS[-int(contain.sweeps_scheduled) :])
        for number in numbers:
            if (contain.request_id, number) in reported:
                continue
            if (now - contain_at).total_seconds() < sweeps_over_after_seconds:
                due = True
            elif proof is None or proof < contain_at + dt.timedelta(seconds=sweep_delays_seconds[number - 1]):
                given_up = True

    left = bool(last.sessions_failed) or last.detail not in (None, "ok")
    unproven = proof is None or proof < last_at
    if wanted == 0:
        reason = "no_background_sweeps"
    elif scheduled < wanted:
        reason = "sweeps_missing"
    elif failed_last:
        reason = "sweep_failed"
    elif given_up:
        reason = "sweep_not_reported"
    elif left and unproven and not due:
        reason = "sessions_left"
    elif proof is None and not due:
        reason = "not_confirmed_quiet"
    else:
        reason = None
    return RepeatSignal(after_seconds, reason)
