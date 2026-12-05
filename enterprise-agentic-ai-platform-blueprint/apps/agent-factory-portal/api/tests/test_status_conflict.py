# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0
"""A status change that the registry answers with a conflict: sent again within bounds, or the answer as before.

Approve, reject and retire through the approver function's handler, and
``approver.set_status`` on its own. The registry stand-in answers each call
from a script. What another person does to the record meanwhile happens at
one of two moments: by the time the conflict is raised, or during a pause.
"""

from __future__ import annotations

import json
import pathlib
from collections.abc import Callable
from typing import Any

import pytest
from botocore.exceptions import ClientError, EndpointConnectionError

from portal_api import registrations
from portal_api.actions import approver
from portal_api.actions.engine import Target, as_decided, record_state
from tests.conftest import agent_document, agent_record, tool_record
from tests.fakes import client_error
from tests.test_actions import ANN, World

API = pathlib.Path(__file__).resolve().parents[1]
CONFLICT = "ConflictException"
CHANGE, READ = "update_registry_record_status", "get_registry_record"
REASON = "Looked at the owner and the tools."
# The whole answer to a status change the registry refused, as it was before any change was sent again.
REFUSED = {"detail": "The registry refused the action for the record's current state"}
# What the registry said in the one conflict that was measured. The rule does not read it.
MEASURED_MESSAGE = "Concurrent update detected. Please retry."

# The action, the status its record is decided in, and the status the action sets.
DECISIONS = [
    ("approve", "PENDING_APPROVAL", "APPROVED"),
    ("reject", "PENDING_APPROVAL", "REJECTED"),
    ("retire", "APPROVED", "DEPRECATED"),
]
# The action, the status its record is decided in, and the status another person gives the record
# meanwhile. The registry would take the action in that status too: APPROVED on a rejected record,
# REJECTED on an approved one, DEPRECATED on any.
OVERTAKEN = [
    ("approve", "PENDING_APPROVAL", "REJECTED"),
    ("reject", "PENDING_APPROVAL", "APPROVED"),
    ("retire", "APPROVED", "DRAFT"),
]
# The action and a status in which an update, or an update and a submit, leave its record.
SAME_STATUS = [("approve", "PENDING_APPROVAL"), ("reject", "PENDING_APPROVAL"), ("retire", "DRAFT")]


@pytest.fixture
def world(monkeypatch: pytest.MonkeyPatch) -> World:
    return World(monkeypatch)


class Scene:
    """One record that waits for a decision, and everything the registry sees from the moment it is asked for."""

    def __init__(self, world: World, monkeypatch: pytest.MonkeyPatch, status: str) -> None:
        self.world = world
        self.registry = world.registry
        self.record_id = world.new_record(status)
        self.pauses: list[float] = []
        self.meanwhile: list[Callable[[], None]] = []  # what happens to the record during each pause, in order
        monkeypatch.setattr(approver.time, "sleep", self._pause)
        self.registry.calls.clear()

    def _pause(self, seconds: float) -> None:
        self.pauses.append(seconds)
        self.registry.calls.append(f"pause {seconds}")
        if self.meanwhile:
            self.meanwhile.pop(0)()

    @property
    def record(self) -> dict[str, Any]:
        return self.registry.records[self.record_id]

    def answers(self, *outcomes: Any) -> None:
        """What the next status changes meet, one entry a call (``FakeRegistry.script``)."""
        self.registry.script[CHANGE] = list(outcomes)

    def ask(self, action: str) -> tuple[int, Any]:
        if action == "retire":
            path = f"/registrations/{self.record_id}/retire"
            return self.world.call("approver", "POST", path, ANN, {"reason": REASON})
        return self.world.decide(action, self.record_id, ANN, REASON)

    def events(self, action: str) -> list[dict[str, str]]:
        key = f"RECORD#{self.record_id}"
        return [e for e in self.world.dynamo.events() if e["pk"] == key and e["action"] == action]

    def trail(self, action: str) -> list[tuple[str, str]]:
        return [(e["phase"], e["outcome"]) for e in self.events(action)]

    # --- what another person does to the record meanwhile -------------------------------------

    def now(self, status: str) -> Callable[[], None]:
        """Another person's decision, or an update, that leaves the record in ``status``."""

        def change() -> None:
            self.record["status"] = status
            self.record["statusReason"] = "Someone else was first."

        return change

    def another_document(self) -> None:
        """An update, and for a pending record a submit after it: the same status, another document."""
        document = json.loads(self.record["descriptors"]["custom"]["data"])
        document["businessPurpose"] = "Something nobody reviewed."
        self.record["descriptors"] = {"custom": {"data": registrations.canonical(document)}}


def conflict_once(change: Callable[[], None]) -> Callable[[], str]:
    """A conflict, and ``change`` has happened to the record by the time it is raised."""

    def outcome() -> str:
        change()
        return CONFLICT

    return outcome


def logged(caplog: pytest.LogCaptureFixture) -> list[str]:
    """What the module that makes the status change wrote to the log."""
    return [r.getMessage() for r in caplog.records if r.name == approver.__name__]


def again(record_id: str, attempt: int) -> str:
    return (
        f"The registry answered the status change of record {record_id} with a conflict: attempt {attempt} of 3 follows"
    )


def changed(record_id: str) -> str:
    return f"Record {record_id} is no longer what the decision was taken on: its status change is not sent again"


def not_read(record_id: str, code: str) -> str:
    return f"Record {record_id} could not be read again after a conflict ({code}): its status change is not sent again"


# --- a conflict is not yet the answer ----------------------------------------------------------------


@pytest.mark.parametrize(("action", "before", "after"), DECISIONS)
def test_a_change_that_meets_a_conflict_is_sent_again_and_taken(world, monkeypatch, caplog, action, before, after):
    scene = Scene(world, monkeypatch, before)
    scene.answers(CONFLICT)
    with caplog.at_level("WARNING", logger=approver.__name__):
        code, body = scene.ask(action)
    assert code == 200, body
    assert (body["action"], body["outcome"], body["audit_complete"]) == (action, "allowed", True)
    assert body["registration"]["status"] == scene.record["status"] == after
    # One decision in the record's history, as for a change that was taken at once.
    assert scene.trail(action) == [("intent", "allowed"), ("result", "allowed")]
    intent, result = scene.events(action)
    assert intent["request_id"] == result["request_id"] == body["request_id"]
    assert (result["status_before"], result["status_after"], result["reason"]) == (before, after, REASON)
    # The decision's read; the change; the record read at once; the pause; the record read once more;
    # the change again; the read that gives the answer its registration.
    assert scene.registry.calls == [READ, CHANGE, READ, "pause 0.4", READ, CHANGE, READ]
    assert scene.pauses == [0.4]
    # One line for the attempt that follows. It names the record by its id and holds nothing of it.
    assert logged(caplog) == [again(scene.record_id, 2)]


@pytest.mark.parametrize(("action", "before", "after"), DECISIONS)
def test_a_change_that_meets_two_conflicts_is_taken_at_the_third_attempt(
    world, monkeypatch, caplog, action, before, after
):
    scene = Scene(world, monkeypatch, before)
    scene.answers(CONFLICT, CONFLICT)
    with caplog.at_level("WARNING", logger=approver.__name__):
        code, body = scene.ask(action)
    assert code == 200, body
    assert body["registration"]["status"] == scene.record["status"] == after
    assert scene.trail(action) == [("intent", "allowed"), ("result", "allowed")]
    assert scene.registry.calls == [
        *[READ, CHANGE, READ, "pause 0.4"],
        *[READ, CHANGE, READ, "pause 1.0"],
        *[READ, CHANGE, READ],
    ]
    assert scene.pauses == [0.4, 1.0]
    assert logged(caplog) == [again(scene.record_id, 2), again(scene.record_id, 3)]


def test_the_sequence_the_live_run_met_ends_in_an_approved_record_with_its_review_date(world, monkeypatch):
    """Registered, submitted, read by the approver and approved at once, as the live lifecycle check does it.

    On 2026-12-05 the registry answered that approval with a conflict, the portal answered 409,
    and the two checks that go on with the approved record had no record to go on with.
    """
    scene = Scene(world, monkeypatch, "PENDING_APPROVAL")
    shown = world.call("read", "GET", f"/registrations/{scene.record_id}", ANN)[1]
    scene.registry.calls.clear()
    scene.answers(CONFLICT)
    reviewed = {"reason": "Approved for the live lifecycle run.", "document_sha256": shown["document_sha256"]}
    code, body = world.call("approver", "POST", f"/registrations/{scene.record_id}/approve", ANN, reviewed)
    assert code == 200 and body["registration"]["status"] == "APPROVED", body
    assert scene.registry.calls.count(CHANGE) == 2 and scene.pauses == [0.4]
    # What that check reads next of the approved record: its status and the review date the approval set.
    after = world.call("read", "GET", f"/registrations/{scene.record_id}", ANN)[1]
    assert after["status"] == "APPROVED" and after["last_reviewed_at"] and after["effective_review_by"]
    assert after["document_sha256"] == shown["document_sha256"]


def test_an_approval_that_was_sent_twice_records_one_review_date(world, monkeypatch):
    scene = Scene(world, monkeypatch, "PENDING_APPROVAL")
    scene.answers(CONFLICT)
    code, body = scene.ask("approve")
    assert code == 200, body
    (attestation,) = world.dynamo.attestations()
    assert (attestation["kind"], attestation["request_id"]) == ("approval", body["request_id"])
    assert [e["attested_at"] for e in scene.events("approve") if e.get("attested_at")] == [attestation["at"]]


@pytest.mark.parametrize(("action", "before", "after"), DECISIONS)
def test_three_conflicts_are_the_answer_as_before_and_there_is_no_fourth_attempt(
    world, monkeypatch, caplog, action, before, after
):
    scene = Scene(world, monkeypatch, before)
    scene.answers(CONFLICT, CONFLICT, CONFLICT)  # a fourth attempt would be served
    attested = len(world.dynamo.attestations())
    with caplog.at_level("WARNING", logger=approver.__name__):
        code, body = scene.ask(action)
    assert (code, body) == (409, REFUSED)
    assert scene.record["status"] == before
    assert scene.trail(action) == [("intent", "allowed"), ("result", "failed")]
    assert scene.events(action)[-1]["reason"] == "The registry refused (ConflictException)"
    # Three changes and nothing after the third: the record is not read for an answer that has none.
    assert scene.registry.calls == [
        *[READ, CHANGE, READ, "pause 0.4"],
        *[READ, CHANGE, READ, "pause 1.0"],
        *[READ, CHANGE],
    ]
    assert scene.pauses == [0.4, 1.0] and sum(scene.pauses) == pytest.approx(1.4)
    assert scene.registry.script[CHANGE] == []
    assert logged(caplog) == [again(scene.record_id, 2), again(scene.record_id, 3)]
    # An approval that was not taken records no review date.
    assert len(world.dynamo.attestations()) == attested


# --- only while the record is what the decision was taken on ------------------------------------------


@pytest.mark.parametrize(("action", "before", "meanwhile"), OVERTAKEN)
def test_a_conflict_on_a_record_that_has_changed_is_the_answer_at_once(
    world, monkeypatch, caplog, action, before, meanwhile
):
    scene = Scene(world, monkeypatch, before)
    scene.answers(conflict_once(scene.now(meanwhile)))
    with caplog.at_level("WARNING", logger=approver.__name__):
        code, body = scene.ask(action)
    assert (code, body) == (409, REFUSED)
    # One change, one read, no pause. What the other person did stands, with its reason.
    assert scene.registry.calls == [READ, CHANGE, READ] and scene.pauses == []
    assert (scene.record["status"], scene.record["statusReason"]) == (meanwhile, "Someone else was first.")
    assert scene.trail(action) == [("intent", "allowed"), ("result", "failed")]
    assert scene.events(action)[-1]["reason"] == "The registry refused (ConflictException)"
    assert logged(caplog) == [changed(scene.record_id)]


@pytest.mark.parametrize(("action", "before", "meanwhile"), OVERTAKEN)
def test_a_record_that_changes_during_the_pause_is_not_sent_the_change_again(
    world, monkeypatch, caplog, action, before, meanwhile
):
    """The read right after the conflict found the record as it was. The one after the pause does not.

    The stand-in takes the change in the status the record then has, as the registry does: sent
    again without that second read, an approval would undo a rejection and a rejection an approval.
    """
    scene = Scene(world, monkeypatch, before)
    scene.answers(CONFLICT)
    scene.meanwhile = [scene.now(meanwhile)]
    with caplog.at_level("WARNING", logger=approver.__name__):
        code, body = scene.ask(action)
    assert (code, body) == (409, REFUSED)
    assert scene.registry.calls == [READ, CHANGE, READ, "pause 0.4", READ] and scene.pauses == [0.4]
    assert (scene.record["status"], scene.record["statusReason"]) == (meanwhile, "Someone else was first.")
    assert scene.trail(action) == [("intent", "allowed"), ("result", "failed")]
    assert logged(caplog) == [changed(scene.record_id)]


@pytest.mark.parametrize(("action", "before", "meanwhile"), OVERTAKEN)
def test_a_record_that_changes_during_the_second_pause_is_not_sent_the_change_a_third_time(
    world, monkeypatch, caplog, action, before, meanwhile
):
    scene = Scene(world, monkeypatch, before)
    scene.answers(CONFLICT, CONFLICT)
    scene.meanwhile = [lambda: None, scene.now(meanwhile)]
    with caplog.at_level("WARNING", logger=approver.__name__):
        code, body = scene.ask(action)
    assert (code, body) == (409, REFUSED)
    assert scene.registry.calls == [
        *[READ, CHANGE, READ, "pause 0.4"],
        *[READ, CHANGE, READ, "pause 1.0"],
        *[READ],
    ]
    assert scene.record["status"] == meanwhile
    assert logged(caplog) == [again(scene.record_id, 2), changed(scene.record_id)]


@pytest.mark.parametrize("when", ["by the time of the conflict", "during the pause"])
@pytest.mark.parametrize(("action", "status"), SAME_STATUS)
def test_a_record_that_holds_another_document_in_the_same_status_is_not_what_was_decided_on(
    world, monkeypatch, caplog, action, status, when
):
    """An update and a submit bring a pending record back to pending, with a document nobody reviewed.

    By its status alone it would pass for the record the decision was taken on, and the approval's
    event would hold a document that is not the one approved.
    """
    scene = Scene(world, monkeypatch, status)
    held = scene.record["descriptors"]["custom"]["data"]
    if when == "during the pause":
        scene.answers(CONFLICT)
        scene.meanwhile = [scene.another_document]
    else:
        scene.answers(conflict_once(scene.another_document))
    with caplog.at_level("WARNING", logger=approver.__name__):
        code, body = scene.ask(action)
    assert (code, body) == (409, REFUSED)
    assert scene.registry.calls.count(CHANGE) == 1
    # Neither approved, rejected nor retired, and it holds what the other person wrote.
    assert scene.record["status"] == status and "statusReason" not in scene.record
    assert scene.record["descriptors"]["custom"]["data"] != held
    assert scene.trail(action) == [("intent", "allowed"), ("result", "failed")]
    assert logged(caplog) == [changed(scene.record_id)]


@pytest.mark.parametrize(
    ("reads", "calls", "pauses"),
    [
        ([None, "ThrottlingException"], [READ, CHANGE, READ], []),  # the read at once
        ([None, None, "AccessDeniedException"], [READ, CHANGE, READ, "pause 0.4", READ], [0.4]),  # after the pause
    ],
)
@pytest.mark.parametrize(("action", "before", "after"), DECISIONS)
def test_a_record_that_cannot_be_read_again_leaves_the_conflict_as_the_answer(
    world, monkeypatch, caplog, action, before, after, reads, calls, pauses
):
    scene = Scene(world, monkeypatch, before)
    scene.answers(CONFLICT)
    scene.registry.script[READ] = list(reads)  # the first is the decision's own read, which is served
    with caplog.at_level("WARNING", logger=approver.__name__):
        code, body = scene.ask(action)
    # The conflict's answer, not the 502 of a read that failed: the read was the portal's own doing.
    assert (code, body) == (409, REFUSED)
    assert scene.events(action)[-1]["reason"] == "The registry refused (ConflictException)"
    assert scene.registry.calls == calls and scene.pauses == pauses
    assert scene.record["status"] == before
    assert logged(caplog) == [not_read(scene.record_id, reads[-1])]


# --- no other error is sent again -----------------------------------------------------------------------


@pytest.mark.parametrize(
    ("error", "answer"),
    [
        ("ValidationException", 409),
        ("ThrottlingException", 502),
        ("InternalServerException", 502),
        ("AccessDeniedException", 502),
        ("ResourceNotFoundException", 404),
    ],
)
@pytest.mark.parametrize(("action", "before", "after"), DECISIONS)
def test_no_other_error_is_sent_again(world, monkeypatch, caplog, action, before, after, error, answer):
    scene = Scene(world, monkeypatch, before)
    scene.answers(error)  # a second attempt would be served
    with caplog.at_level("WARNING", logger=approver.__name__):
        code, body = scene.ask(action)
    assert code == answer, body
    # One change, and the record is not even read again.
    assert scene.registry.calls == [READ, CHANGE] and scene.pauses == []
    assert scene.record["status"] == before
    assert scene.trail(action) == [("intent", "allowed"), ("result", "failed")]
    assert error in scene.events(action)[-1]["reason"]
    assert logged(caplog) == []


# --- the status call on its own ---------------------------------------------------------------------------


class Registry:
    """A client that answers the status change and the read from two lists, in order."""

    def __init__(self, changes: list[Any], reads: list[Any] | None = None) -> None:
        self.changes = list(changes)
        self.reads = list(reads or [])
        self.steps: list[str] = []
        self.sent: list[dict[str, Any]] = []

    def update_registry_record_status(self, **sent: Any) -> dict[str, Any]:
        self.steps.append("change")
        self.sent.append(sent)
        outcome = self.changes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return {"status": sent["status"]}

    def get_registry_record(self, registryId: str, recordId: str) -> dict[str, Any]:  # noqa: N803
        self.steps.append("read")
        outcome = self.reads.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return {**outcome, "ResponseMetadata": {}}


def conflict(message: str = MEASURED_MESSAGE) -> ClientError:
    response = {"Error": {"Code": CONFLICT, "Message": message}, "ResponseMetadata": {"HTTPStatusCode": 409}}
    return ClientError(response, "UpdateRegistryRecordStatus")


def set_status(client: Registry, pauses: list[float], **changes: Any) -> None:
    arguments: dict[str, Any] = {"as_decided": lambda record: record["status"] == "PENDING_APPROVAL", **changes}
    approver.set_status(
        client, "REGISTRYID000001", "recAAAAAAAAA1", "APPROVED", REASON, sleep=pauses.append, **arguments
    )


PENDING = {"recordId": "recAAAAAAAAA1", "status": "PENDING_APPROVAL"}


@pytest.mark.parametrize(
    "message", [MEASURED_MESSAGE, "", "Registry record cannot be modified while in UPDATING state."]
)
def test_the_rule_goes_by_the_error_code_and_not_by_the_message(message):
    client, pauses = Registry([conflict(message), None], [PENDING, PENDING]), []
    set_status(client, pauses)
    assert client.steps == ["change", "read", "read", "change"] and pauses == [0.4]
    # The same words under another code are another error.
    other = ClientError({"Error": {"Code": "ValidationException", "Message": MEASURED_MESSAGE}}, "Operation")
    client, pauses = Registry([other, None]), []
    with pytest.raises(ClientError) as raised:
        set_status(client, pauses)
    assert raised.value is other and client.steps == ["change"] and pauses == []


def test_what_is_raised_is_the_last_conflict_as_it_came():
    first, second, third = conflict(), conflict("second"), conflict("third")
    client, pauses = Registry([first, second, third, None], [PENDING] * 4), []
    with pytest.raises(ClientError) as raised:
        set_status(client, pauses)
    assert raised.value is third
    assert client.steps == ["change", "read", "read", "change", "read", "read", "change"] and pauses == [0.4, 1.0]
    # And the conflict itself when the record has changed, at either read.
    for reads, steps in (
        ([{**PENDING, "status": "REJECTED"}], ["change", "read"]),
        ([PENDING, {**PENDING, "status": "REJECTED"}], ["change", "read", "read"]),
    ):
        first = conflict()
        client = Registry([first, None], reads)
        with pytest.raises(ClientError) as raised:
            set_status(client, [])
        assert raised.value is first and client.steps == steps


@pytest.mark.parametrize(
    "failure",
    [
        client_error("ThrottlingException", "GetRegistryRecord"),
        client_error("ResourceNotFoundException", "GetRegistryRecord"),
        EndpointConnectionError(endpoint_url="https://registry.invalid"),
        RuntimeError("anything at all"),
    ],
)
@pytest.mark.parametrize("at", [0, 1])
def test_a_read_that_fails_in_any_way_leaves_the_conflict_to_be_raised(failure, at, caplog):
    first = conflict()
    reads = [PENDING, PENDING]
    reads[at] = failure
    client, pauses = Registry([first, None], reads), []
    with caplog.at_level("WARNING", logger=approver.__name__), pytest.raises(ClientError) as raised:
        set_status(client, pauses)
    assert raised.value is first
    assert client.steps == ["change", *["read"] * (at + 1)] and pauses == [0.4][:at]
    (line,) = logged(caplog)
    assert line.startswith("Record recAAAAAAAAA1 could not be read again after a conflict (")
    # The error's code or its kind, never its words.
    assert "registry.invalid" not in line and "anything at all" not in line


def test_every_attempt_sends_the_same_change_and_the_reason_cut_to_what_the_registry_stores():
    client = Registry([conflict(), conflict(), None], [PENDING] * 4)
    approver.set_status(
        client,
        "REGISTRYID000001",
        "recAAAAAAAAA1",
        "REJECTED",
        "r" * 1000,
        as_decided=lambda record: True,
        sleep=lambda seconds: None,
    )
    assert (
        client.sent
        == [
            {
                "registryId": "REGISTRYID000001",
                "recordId": "recAAAAAAAAA1",
                "status": "REJECTED",
                "statusReason": "r" * 255,
            }
        ]
        * 3
    )


def test_the_record_is_judged_as_it_was_read_and_the_pauses_are_the_two_that_are_named(monkeypatch):
    assert (approver.CONFLICT, approver.CONFLICT_PAUSES) == ("ConflictException", (0.4, 1.0))
    monkeypatch.setattr(approver.time, "sleep", lambda seconds: pytest.fail("the pause that was handed in is the one"))
    seen: list[dict[str, Any]] = []
    client, pauses = Registry([conflict(), None], [{**PENDING, "name": "first"}, {**PENDING, "name": "second"}]), []
    set_status(client, pauses, as_decided=lambda record: seen.append(record) or True)
    # What the caller's rule is asked about is the record of each read, without the SDK's own part.
    assert seen == [{**PENDING, "name": "first"}, {**PENDING, "name": "second"}] and pauses == [0.4]


def test_a_change_that_is_taken_at_once_reads_nothing_and_waits_for_nothing():
    client, pauses = Registry([None]), []
    set_status(client, pauses, as_decided=lambda record: pytest.fail("nothing is read"))
    assert client.steps == ["change"] and pauses == []


# --- what "the record the decision was taken on" is ------------------------------------------------------


def decided_on(record: dict[str, Any]) -> Callable[[dict[str, Any]], bool]:
    document = registrations.agent_document(record)
    target = Target(
        action="approve",
        tenant_id="ws1",
        record_name=record["name"],
        record_id=record["recordId"],
        status_before=record["status"],
        document_sha256=registrations.sha256(registrations.canonical(document)),
    )
    target.state = record_state(target.status_before, target.document_sha256)
    return as_decided(target)


def test_a_record_is_what_was_decided_on_while_it_holds_that_status_and_that_document():
    record = agent_record("PENDING_APPROVAL")
    same = decided_on(record)
    assert same(record)
    # Nothing else of the record is compared: the registry's own work may move its time.
    assert same({**record, "updatedAt": record["updatedAt"].replace(year=2031), "description": "Other words"})
    # The document is compared by what it says, not by how it is written down.
    document = agent_document()
    respelled = {"custom": {"data": json.dumps(dict(reversed(document.items())), indent=4)}}
    assert same({**record, "descriptors": respelled})

    for status in ("DRAFT", "UPDATING", "REJECTED", "APPROVED", "DEPRECATED", None):
        assert not same({**record, "status": status}), status
    other = {"custom": {"data": json.dumps(agent_document(businessPurpose="Something nobody reviewed."))}}
    assert not same({**record, "descriptors": other})
    # A record that holds no governance document of an agent is not what any decision was taken on.
    assert not same({**record, "descriptors": {}})
    assert not same({**record, "descriptors": {"custom": {"data": "{not json"}}})
    assert not same({**tool_record(status="PENDING_APPROVAL"), "recordId": record["recordId"]})


# --- the documents say what the code does -----------------------------------------------------------------


def flat(path: pathlib.Path) -> str:
    return " ".join(path.read_text().split())


def test_the_contract_names_the_bounds_the_code_has():
    contract = flat(API / "ACTIONS_CONTRACT.md")
    first, second = approver.CONFLICT_PAUSES
    assert len(approver.CONFLICT_PAUSES) + 1 == 3
    assert "at most three times" in contract
    assert f"after {first} seconds and then after {second} second" in contract
    assert f"`{approver.CONFLICT}`" in contract
    # The sentence a person is shown stays the one the code answers with.
    assert REFUSED["detail"] in contract
