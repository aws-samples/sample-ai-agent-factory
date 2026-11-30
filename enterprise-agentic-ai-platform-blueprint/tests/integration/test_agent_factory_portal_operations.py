# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0
"""Live checks of what an operator is told when background containment sweeps go wrong.

A contain leaves sweeps on a queue. Two things can go wrong with them, and
each has an Amazon CloudWatch alarm on the portal stack:

  a sweep fails twice             -> it is set aside in the dead-letter queue -> SweepDeadLettersAlarm
  sweeps wait for an hour or more -> nobody is taking them                    -> SweepBacklogAlarm

This module proves on a deployed portal that each alarm reaches the alarm
topic the operator provided, with the real cause and not a rehearsal of it.

Every refusal or failure has its positive twin in the same run:

  an alarm set to ALARM by hand notifies       the return to OK notifies nobody
  a claimed, unfinished sweep 2 is delivered   sweep 3 of the same contain runs, leaves
    twice, set aside, and the alarm notifies     its event and says the agent is quiet;
                                                 the backlog alarm stays OK; with the
                                                 message removed the dead-letter alarm
                                                 returns to OK
  with nobody taking messages the sweeps       the dead-letter queue stays empty; once the
    wait until the backlog alarm notifies        mapping is on again the late sweeps run,
                                                 the agent is quiet and the alarm returns to OK

WHAT THE THREE STEPS CHANGE, AND WHAT PUTS IT BACK. Each step is opt-in by a
variable of its own, and restores what it changed in a `finally` block.

  PORTAL_OPERATIONS_SET_ALARM_STATE=1  sets each alarm to ALARM once (about 10 minutes).
                                       The alarm returns to OK by itself at its next
                                       evaluation; if it has not, the step sets it back.
  PORTAL_OPERATIONS_DEAD_LETTER=1      contains the validation Runtime and writes ONE item
                                       into the audit table with the caller's credentials:
                                       the claim of that contain's second sweep, as a
                                       sweeper that died after claiming would leave it.
                                       About 45 minutes. Afterwards it deletes exactly its
                                       own message from the dead-letter queue (never a
                                       purge) and a second person releases the Runtime.
                                       The claim item stays: the audit trail is never
                                       shortened. Its `validation_note` says what it is.
                                       A step that fails or is interrupted after the claim
                                       was written releases the Runtime, then still waits
                                       for its message to be set aside (up to 45 minutes
                                       after the contain) and removes it: do not interrupt
                                       that wait.
  PORTAL_OPERATIONS_BACKLOG=1          switches the sweeper's event source mapping OFF for
                                       about 70 minutes, so NO background sweep runs for
                                       any contain of this environment meanwhile. The
                                       command that switches it on again is shown before
                                       it is switched off, and the step switches it on
                                       again when it ends. About 100 minutes, and up
                                       to 45 more for the alarm to return to OK.

HOW IT IS PUT BACK, WHATEVER ENDS THE RUN. Before a step changes anything it
writes the change to a state file (portal-live-recover-operations-<run>.json
in the report directory) and says where that file is. Every restoring action
is repeated with growing pauses for up to 30 minutes, and says how to do the
same by hand when it first fails and when it is given up. Ctrl-C, `kill` and
a closed terminal end the run with its cleanup. `kill -9`, a machine that
goes to sleep and AWS credentials that end do not, and then nothing is put
back until someone runs

    python3 tests/integration/portal_live_recover.py <state file> --execute

It switches the mapping on, takes this run's message out of the dead-letter
queue (waiting for it if it has not been set aside yet), lifts the block and
deletes the run's two users, and it can be run as often as needed. Without
--execute it lists what is pending and how to do each by hand. The next run
of this module refuses to start while such a file is left.

The dead-letter and backlog steps refuse AWS credentials that are temporary
keys the SDK cannot renew (keys with a session token pasted into the
environment or a profile). Such keys end during the step, and with them
every way to put it back. Run those steps with a profile whose credentials
are renewed, or with long-term keys.

The alarms notify the real topic. Whoever is subscribed to it receives one
notification for each alarm from the first step and one from each of the
other two; tell them before the run.

The queue's policy, the alarms' thresholds and the sweeper are never changed.
The module refuses to start unless the Runtime carries the tag
`portal-containment-test` = `allowed`, both alarms are OK and name one topic,
both queues are empty and the mapping is enabled. A mapping left disabled by
an interrupted run therefore fails the next run loudly. Nobody else may
contain an agent of this environment while the second or third step runs.
The module lifts a block only when a step of this run placed it: a Runtime
that somebody else contains meanwhile stays contained.

Configuration: the variables of test_agent_factory_portal.py, plus

  PORTAL_OPERATIONS=1                  opt in to this module (alone, it only checks
                                       the preconditions and changes nothing)
  PORTAL_CONTAINMENT_RUNTIME_ARN       the tagged validation Runtime, in a cell that
                                       deployed the containment stage
  PORTAL_CONTAINMENT_AGENT_ID          optional: the agent's id in GET /agents
  PORTAL_ALARM_INBOX_QUEUE_URL         the inbox queue of the alarm topic example
                                       (examples/agent-factory-portal-alarm-topic,
                                       ValidationInbox=true); the portal stage must be
                                       deployed with agenticai/portalAlarmTopicArn
  PORTAL_STACK_NAME                    optional (default AgenticAI-AgentFactoryPortal-<environment>)
  PORTAL_LIVE_REPORT_DIR               optional: where the run's figures and its state
                                       file are written (default: the temporary directory)

The Platform credentials need, beyond those of the containment module:
cloudwatch:DescribeAlarms, DescribeAlarmHistory, GetMetricStatistics and
SetAlarmState; sqs:GetQueueAttributes on both queues, and ReceiveMessage,
DeleteMessage and ChangeMessageVisibility on the dead-letter queue and the
inbox; sns:ListSubscriptionsByTopic; logs:FilterLogEvents on the sweeper's log
group; dynamodb:PutItem on the audit table; lambda:GetFunctionConfiguration,
GetEventSourceMapping, ListEventSourceMappings and UpdateEventSourceMapping.
The dead-letter step builds its item with the product's own key helpers, so
the Python that runs it needs the portal API's dependencies (pydantic).
"""
from __future__ import annotations

import datetime as dt
import importlib.util
import json
import os
import sys
import time
import uuid
from pathlib import Path

import pytest

pytestmark = pytest.mark.integration

API = os.environ.get("PORTAL_API_BASE_URL", "").rstrip("/")
if not API or os.environ.get("PORTAL_OPERATIONS") != "1":
    pytest.skip("PORTAL_API_BASE_URL and PORTAL_OPERATIONS=1 are not set", allow_module_level=True)

_SPEC = importlib.util.spec_from_file_location("portal_live_support", Path(__file__).with_name("portal_live_support.py"))
support = importlib.util.module_from_spec(_SPEC)
sys.modules["portal_live_support"] = support
_SPEC.loader.exec_module(support)

REGION = support.required("PORTAL_REGION")
POOL = support.required("PORTAL_USER_POOL_ID")
CLIENT = support.required("PORTAL_CLIENT_ID")
RUNTIME_ARN = support.required("PORTAL_CONTAINMENT_RUNTIME_ARN")
INBOX = support.required("PORTAL_ALARM_INBOX_QUEUE_URL")
ENVIRONMENT = os.environ.get("PORTAL_ENVIRONMENT", "nonprod")
STACK = os.environ.get("PORTAL_STACK_NAME") or f"AgenticAI-AgentFactoryPortal-{ENVIRONMENT}"
RUNTIME_REGION, CELL_ACCOUNT, RUNTIME_ID = support.runtime_parts(RUNTIME_ARN)
AGENT_ID = os.environ.get("PORTAL_CONTAINMENT_AGENT_ID") or RUNTIME_ID
SET_ALARM_STATE = support.opted_in("PORTAL_OPERATIONS_SET_ALARM_STATE")
DEAD_LETTER = support.opted_in("PORTAL_OPERATIONS_DEAD_LETTER")
BACKLOG = support.opted_in("PORTAL_OPERATIONS_BACKLOG")

RUN = uuid.uuid4().hex[:10]
MARKER = f"portal-live-{RUN}"
GROUPS = {"security": "security-and-risk", "security_b": "security-and-risk"}
# The sweeps of a contain, as the product times them. Read from the product, not repeated here.
_FIRST, SECOND_SWEEP_SECONDS, THIRD_SWEEP_SECONDS = support.product("portal_api.containment_timing").SWEEP_DELAYS_SECONDS
# The sweep queue hides a message for this long after a delivery, and sets it aside on the
# delivery after the second (packages/agent-factory-portal: PORTAL_SWEEPER_TIMEOUT, maxReceiveCount 2).
# The first step reads both from the deployed queue and fails when they differ.
VISIBILITY_SECONDS = 900
MAX_RECEIVES = 2
BACKLOG_THRESHOLD_SECONDS = 3600
# Where a message that failed twice is expected in the dead-letter queue, counted from the contain,
# and how much later the step gives up.
SET_ASIDE_EXPECTED_SECONDS = SECOND_SWEEP_SECONDS + MAX_RECEIVES * VISIBILITY_SECONDS
SET_ASIDE_DEADLINE_SECONDS = 2700
ALARM_DEADLINE_SECONDS = 900
BACKLOG_DEADLINE_SECONDS = 80 * 60
# How long an alarm may take to return to OK once its cause is gone. The dead-letter queue goes
# on reporting its depth (zero), so its alarm follows within minutes. Amazon SQS reports the age
# of the oldest message only while the queue holds one, so after the backlog is taken the metric
# stops, and the alarm keeps its state until the last breaching value is out of the range it
# looks back over. That range is not documented as a figure; this step measures it.
BACK_TO_OK_SECONDS = {"dead": 900, "backlog": 2700}
CLAIM_NOTE = "live validation: claim placed to exercise the dead-letter path"
CLAIM_PHRASE = "another delivery claimed it and has left no event"
PROGRESS_EVERY_SECONDS = 300


class Inbox:
    """The validation inbox of the alarm topic: every notification the topic delivered, as it arrives."""

    def __init__(self, sqs, url: str) -> None:
        self.sqs, self.url = sqs, url
        self.seen: list[dict] = []

    def _receive(self, wait: int) -> list[dict]:
        messages = self.sqs.receive_message(QueueUrl=self.url, MaxNumberOfMessages=10, WaitTimeSeconds=wait).get(
            "Messages", []
        )
        notifications = []
        for message in messages:
            # Raw delivery is off: the body is the topic's envelope, and its Message is the alarm's own JSON.
            try:
                envelope = json.loads(message["Body"])
                alarm = json.loads(envelope.get("Message", "{}"))
            except ValueError:
                envelope, alarm = {}, {}
            if not isinstance(envelope, dict) or not isinstance(alarm, dict):
                envelope, alarm = {}, {}
            notification = {
                "received_at": time.time(),
                "topic": envelope.get("TopicArn"),
                "alarm": alarm.get("AlarmName"),
                "state": alarm.get("NewStateValue"),
                "reason": alarm.get("NewStateReason"),
                "changed_at": alarm.get("StateChangeTime"),
            }
            notifications.append(notification)
            self.seen.append(notification)
            self.sqs.delete_message(QueueUrl=self.url, ReceiptHandle=message["ReceiptHandle"])
        return notifications

    def _look(self, wait: int) -> None:
        """Receive once. A receive that fails is nothing received: the wait it is part of goes on."""
        try:
            self._receive(wait)
        except Exception:  # noqa: BLE001 - looked at again in a moment
            time.sleep(min(wait, 5))

    def drain(self) -> int:
        """Empty the inbox before a step, so that what arrives afterwards is the step's."""
        count = 0
        while True:
            got = self._receive(1)
            if not got:
                return count
            count += len(got)

    def wait_for(self, alarm: str, timeout: int, since: float, state: str = "ALARM", holds: str = "") -> dict | None:
        """The first notification of `alarm` that arrived after `since` (time.time), within `timeout` seconds."""

        def matching() -> list[dict]:
            return [
                n
                for n in self.seen
                if n["alarm"] == alarm and n["state"] == state and holds in (n["reason"] or "") and n["received_at"] >= since
            ]

        deadline = time.monotonic() + timeout
        while not matching() and time.monotonic() < deadline:
            self._look(10)
        found = matching()
        return found[0] if found else None

    def anything_for(self, seconds: int) -> list[dict]:
        """Everything that arrives in the next `seconds`."""
        deadline, before = time.monotonic() + seconds, len(self.seen)
        while time.monotonic() < deadline:
            self._look(10)
        return self.seen[before:]


@pytest.fixture(scope="module")
def ops(request, platform_session, workload_session):
    """The deployed queues, alarms, mapping and table; two responders; and the preconditions."""
    if DEAD_LETTER or BACKLOG:
        # These steps outlast temporary keys. Refused before anything is created or changed.
        support.require_lasting_credentials(platform_session, "Platform")
        support.require_lasting_credentials(workload_session, "cell")
    support.refuse_leftovers(API)
    control = workload_session.client("bedrock-agentcore-control", region_name=RUNTIME_REGION)
    assert workload_session.client("sts").get_caller_identity()["Account"] == CELL_ACCOUNT, (
        "the workload credentials are not for the Runtime's account"
    )
    support.require_validation_runtime(control, RUNTIME_ARN)
    if support.is_contained(control, RUNTIME_ARN):
        raise RuntimeError("the validation Runtime is already contained; release it first")

    def client(name: str):
        return platform_session.client(name, region_name=REGION)

    cloudformation, sqs, cloudwatch, functions = client("cloudformation"), client("sqs"), client("cloudwatch"), client("lambda")
    resources = support.stack_resources(cloudformation, STACK)
    queue = support.pick(resources, "AWS::SQS::Queue", "SweepQueue")
    dead = support.pick(resources, "AWS::SQS::Queue", "SweepDeadLetters")
    sweeper = support.pick(resources, "AWS::Lambda::Function", "SweeperFunction")
    configuration = functions.get_function_configuration(FunctionName=sweeper)
    assert configuration["Handler"] == "sweep_handler.handler", configuration["Handler"]
    state = {
        "say": lambda text: support.announce(request.config, text),
        "control": control,
        "sqs": sqs,
        "cloudwatch": cloudwatch,
        "functions": functions,
        "logs": client("logs"),
        "dynamodb": client("dynamodb"),
        "queue": queue,
        "dead": dead,
        "queue_name": queue.rsplit("/", 1)[-1],
        "sweeper": sweeper,
        "log_group": support.pick(resources, "AWS::Logs::LogGroup", "SweeperLogs"),
        # The table the sweeper itself reads and writes, from its own configuration.
        "table": configuration["Environment"]["Variables"]["PORTAL_AUDIT_TABLE"],
        "alarms": {
            "dead": support.pick(resources, "AWS::CloudWatch::Alarm", "SweepDeadLettersAlarm"),
            "backlog": support.pick(resources, "AWS::CloudWatch::Alarm", "SweepBacklogAlarm"),
        },
        "inbox": Inbox(sqs, INBOX),
        "portal": support.Portal(API, AGENT_ID, RUNTIME_ARN),
        # The product's own modules. A message is decoded and a key is built as the product does.
        "sweeps": support.product("portal_api.sweeps"),
        "audit": support.product("portal_api.aws.audit") if DEAD_LETTER else None,
        "report": {"run": MARKER, "stack": STACK, "steps": {}},
    }

    # Preconditions. Each one is a state an interrupted run could have left behind.
    queue_arn = sqs.get_queue_attributes(QueueUrl=queue, AttributeNames=["QueueArn"])["Attributes"]["QueueArn"]
    mappings = [
        m for m in functions.list_event_source_mappings(FunctionName=sweeper)["EventSourceMappings"] if m["EventSourceArn"] == queue_arn
    ]
    if len(mappings) != 1:
        raise RuntimeError(f"the sweeper has {len(mappings)} event source mappings on the sweep queue, expected one")
    state["mapping"] = mappings[0]["UUID"]
    if mappings[0]["State"] != "Enabled":
        raise RuntimeError(
            f"the sweeper's event source mapping is {mappings[0]['State']} ({mappings[0].get('StateTransitionReason')}): "
            f"no background sweep runs. Switch it on: {_enable_command(state['mapping'])}"
        )
    topics = set()
    for name in state["alarms"].values():
        alarm = _alarm(state, name)
        if alarm["StateValue"] != "OK":
            raise RuntimeError(f"the alarm {name} is {alarm['StateValue']}, not OK; look at it before running this module")
        if len(alarm["AlarmActions"]) != 1 or ":sns:" not in alarm["AlarmActions"][0] or alarm["OKActions"]:
            raise RuntimeError(
                f"the alarm {name} must name exactly one topic as its alarm action and none for OK "
                f"(it has {len(alarm['AlarmActions'])} and {len(alarm['OKActions'])}); deploy the portal stage with "
                "agenticai/portalAlarmTopicArn"
            )
        topics.add(alarm["AlarmActions"][0])
    if len(topics) != 1:
        raise RuntimeError("the two alarms name different topics")
    state["topic"] = topics.pop()
    inbox_arn = sqs.get_queue_attributes(QueueUrl=INBOX, AttributeNames=["QueueArn"])["Attributes"]["QueueArn"]
    subscribers = [
        s["Endpoint"]
        for page in client("sns").get_paginator("list_subscriptions_by_topic").paginate(TopicArn=state["topic"])
        for s in page["Subscriptions"]
    ]
    if inbox_arn not in subscribers:
        raise RuntimeError("PORTAL_ALARM_INBOX_QUEUE_URL is not subscribed to the topic the alarms name")
    for label, url in (("sweep queue", queue), ("dead-letter queue", dead)):
        depth = support.queue_depth(sqs, url)
        if depth != (0, 0, 0):
            raise RuntimeError(
                f"the {label} is not empty (visible, in flight, delayed = {depth}); wait for the sweeps of earlier "
                "contains, or look at what an earlier run left"
            )
    state["report"]["inbox_drained_before"] = state["inbox"].drain()

    # From here on the run changes things. Each change is on record in the state file before it
    # is made, so that a run that is killed can still be put back (portal_live_recover.py).
    journal = support.Journal(
        "operations",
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
    with support.cleanup_on_termination():
        try:
            for persona, group in GROUPS.items():
                personas.add(persona, group)
            yield state
        finally:
            # Owned cleanup only, and only what is still on record as changed: each step has
            # already put back what it changed, unless it was cut short.
            support.in_turn(
                lambda: _enable_mapping(state),
                lambda: [_restore_alarm(state, key) for key in list(journal.pending()) if key.startswith("alarm_")],
                lambda: _remove_statement(state),
                lambda: _take_out_when_it_arrives(state),
                lambda: support.insist(
                    personas.remove,
                    "deleting this run's users",
                    state["say"],
                    f"Delete them by hand: the users of the pool {POOL} whose names begin with {MARKER}-.",
                ),
                lambda: support.write_report("operations", {**state["report"], "notifications": state["inbox"].seen}),
                lambda: journal.close(state["say"]),
            )


def _alarm(ops, name: str) -> dict:
    alarms = ops["cloudwatch"].describe_alarms(AlarmNames=[name])["MetricAlarms"]
    assert len(alarms) == 1, f"alarm {name} not found"
    return alarms[0]


def _alarm_state(ops, which: str) -> str:
    return _alarm(ops, ops["alarms"][which])["StateValue"]


def _enable_command(mapping: str) -> str:
    return f"aws lambda update-event-source-mapping --uuid {mapping} --enabled --region {REGION}"


def _mapping_state(ops) -> str:
    return ops["functions"].get_event_source_mapping(UUID=ops["mapping"])["State"]


def _enable_mapping(ops) -> str | None:
    """Switch the sweeper's mapping on again if this run switched it off. Its state, or None when there was nothing to do.

    Insists: the call is repeated until the service says Enabled, and says
    the command for doing it by hand when it fails.
    """
    if not ops["journal"].is_pending("mapping"):
        return None

    def enable() -> str:
        final = support.enable_mapping(ops["functions"], ops["mapping"])
        if final != "Enabled":
            raise RuntimeError(f"the sweeper's event source mapping is {final}")
        return final

    final = support.insist(
        enable,
        "switching the sweeper's event source mapping on",
        ops["say"],
        f"Switch it on by hand:  {_enable_command(ops['mapping'])}",
    )
    ops["journal"].done("mapping")
    return final


def _restore_alarm(ops, key: str) -> str | None:
    """Set an alarm this run set by hand back to OK, unless it has returned by itself."""
    entry = ops["journal"].entry(key)
    if entry is None:
        return None
    name = entry["name"]
    done = support.insist(
        lambda: support.restore_alarm(ops["cloudwatch"], name, MARKER),
        f"setting the alarm {name} back to OK",
        ops["say"],
        f'By hand:  aws cloudwatch set-alarm-state --alarm-name {name} --state-value OK --state-reason "restored by hand" --region {REGION}',
    )
    ops["journal"].done(key)
    return done


def _release_by_hand() -> str:
    return (
        f"By hand: release the agent {AGENT_ID} in the portal as a second responder, or remove the statement "
        f"{support.CONTAINMENT_SID} from the resource policy of the Runtime {RUNTIME_ID} with the cell account's credentials."
    )


def _remove_statement(ops) -> None:
    """Teardown: lift a block that a step of this run placed and did not lift. Nobody else's."""
    if not ops["journal"].is_pending("containment"):
        return
    removed = support.insist(
        lambda: support.remove_containment_statement(ops["control"], RUNTIME_ARN),
        "removing the containment statement this run placed",
        ops["say"],
        _release_by_hand(),
    )
    if removed:
        support.tell("cleanup: the containment statement was still on the Runtime and was removed")
    ops["journal"].done("containment")


def _actions(ops, which: str, since: float) -> list[str]:
    """What the alarm's own history says it did with its action since `since`, newest first."""
    history = ops["cloudwatch"].describe_alarm_history(
        AlarmName=ops["alarms"][which],
        HistoryItemType="Action",
        StartDate=dt.datetime.fromtimestamp(since - 60, dt.UTC),
        MaxRecords=50,
    )["AlarmHistoryItems"]
    return [item["HistorySummary"] for item in history]


def _published(ops, summaries: list[str]) -> bool:
    """The history names the topic, and no entry says that publishing to it failed."""
    about_topic = [s for s in summaries if ops["topic"] in s]
    return bool(about_topic) and not [s for s in about_topic if "fail" in s.lower()]


def _depths(ops) -> dict:
    return {"queue": support.queue_depth(ops["sqs"], ops["queue"]), "dead": support.queue_depth(ops["sqs"], ops["dead"])}


def _queues_empty(ops) -> bool:
    return all(depth == (0, 0, 0) for depth in _depths(ops).values())


def _token(ops, persona: str):
    """The persona's ID token as a function: a step outlasts a token, so each call asks for a current one."""
    return ops["personas"].token(persona)


def _contain(ops, reason: str):
    """Contain the validation Runtime as the first responder: (status, answer, the time of the answer).

    The intent is on record before the request is sent. An answer that says
    nothing was changed means that the block is somebody else's: it is taken
    off the record, and this run will not lift it.
    """
    ops["journal"].intend("containment", "containment", runtime_arn=RUNTIME_ARN, agent_id=AGENT_ID)
    status, result = ops["portal"].contain(_token(ops, "security"), reason)
    at = time.time()
    if status == 200 and isinstance(result, dict) and result.get("changed") is True:
        ops["journal"].note("containment", request_id=result.get("request_id"), contained_at=round(at, 3))
    elif status is not None and status < 500:
        ops["journal"].done("containment")
    return status, result, at


def _release(ops) -> str:
    """Lift the block a step of this run placed: the second person does, or the cell's own credentials do.

    A Runtime this run did not contain is left alone, also when somebody
    else has contained it meanwhile. Insists.
    """
    if not ops["journal"].is_pending("containment"):
        return "not contained by this run"
    done = support.insist(
        lambda: support.release_or_remove(ops["portal"], _token(ops, "security_b"), ops["control"], RUNTIME_ARN),
        "releasing the validation Runtime",
        ops["say"],
        _release_by_hand(),
    )
    ops["journal"].done("containment")
    return done


def _reading(ops, read):
    """What `read` returns, or None when it could not be read.

    A step polls for an hour or more. One poll that fails (a connection that
    is away for a moment) is no reading, and must not end the step and with
    it the measurement. The first failure of a row is said, with its cause.
    """
    try:
        value = read()
    except Exception as error:  # noqa: BLE001 - said, then read again at the next poll
        if not ops.get("unread"):
            ops["say"](f"a poll could not be read ({support.error_text(error)}); reading again at the next one")
        ops["unread"] = True
        return None
    ops["unread"] = False
    return value


def _ready(ops) -> None:
    """What every step needs before it changes anything, checked again: an earlier step of this run may have left something."""
    if support.is_contained(ops["control"], RUNTIME_ARN):
        raise RuntimeError("the validation Runtime is contained; an earlier step did not release it")
    if _mapping_state(ops) != "Enabled":
        raise RuntimeError(f"the sweeper's mapping is not enabled. Switch it on: {_enable_command(ops['mapping'])}")
    states = {which: _alarm_state(ops, which) for which in ops["alarms"]}
    if set(states.values()) != {"OK"}:
        raise RuntimeError(f"an alarm is not OK before the step: {states}")
    if not support.wait_until(lambda: _queues_empty(ops), timeout=180):
        raise RuntimeError(f"a queue is not empty before the step: {_depths(ops)}")


def test_the_preconditions_hold_and_nothing_was_changed(ops):
    """Alone, PORTAL_OPERATIONS=1 reads the deployment and changes nothing but its own two users."""
    assert _mapping_state(ops) == "Enabled"
    assert _alarm_state(ops, "dead") == "OK" and _alarm_state(ops, "backlog") == "OK"
    assert _queues_empty(ops)
    # What the timing of the dead-letter step rests on, read from the deployed queue.
    attributes = ops["sqs"].get_queue_attributes(QueueUrl=ops["queue"], AttributeNames=["RedrivePolicy", "VisibilityTimeout"])["Attributes"]
    redrive = json.loads(attributes["RedrivePolicy"])
    dead_arn = ops["sqs"].get_queue_attributes(QueueUrl=ops["dead"], AttributeNames=["QueueArn"])["Attributes"]["QueueArn"]
    assert int(redrive["maxReceiveCount"]) == MAX_RECEIVES and redrive["deadLetterTargetArn"] == dead_arn, redrive
    assert int(attributes["VisibilityTimeout"]) == VISIBILITY_SECONDS, attributes
    thresholds = {which: _alarm(ops, name)["Threshold"] for which, name in ops["alarms"].items()}
    assert thresholds == {"dead": 1, "backlog": BACKLOG_THRESHOLD_SECONDS}, thresholds
    ops["report"]["preconditions"] = {
        "alarms": sorted(ops["alarms"].values()),
        "topic": ops["topic"],
        "mapping_state": "Enabled",
        "redrive": redrive,
        "visibility_timeout": int(attributes["VisibilityTimeout"]),
        "thresholds": thresholds,
    }


def test_an_alarm_set_by_hand_reaches_the_topic_and_its_return_to_ok_does_not(ops):
    """The wiring only: the alarm's action, the topic's policy and the subscription.

    Setting an alarm's state by hand says nothing about its metric or threshold. The two tests
    below prove those with the real cause.
    """
    if not SET_ALARM_STATE:
        pytest.skip("PORTAL_OPERATIONS_SET_ALARM_STATE=1 is not set")
    _ready(ops)
    inbox, measured = ops["inbox"], {}
    ops["report"]["steps"]["set_alarm_state"] = measured
    for which, name in ops["alarms"].items():
        inbox.drain()
        reason = f"live validation {MARKER} {which}"
        started = time.time()
        ops["say"](f"setting the {which} alarm to ALARM by hand; it returns to OK by itself")
        ops["journal"].intend(f"alarm_{which}", "alarm", name=name, reason=reason)
        try:
            ops["cloudwatch"].set_alarm_state(AlarmName=name, StateValue="ALARM", StateReason=reason)
            notification = inbox.wait_for(name, timeout=120, since=started, holds=reason)
            assert notification is not None, f"no notification of {name} reached the inbox within 120 s"
            assert notification["topic"] == ops["topic"]
            seconds_to_inbox = notification["received_at"] - started
            # Twin: nothing is configured for the return to OK. The alarm goes back by itself at
            # its next evaluation (its metric is not breaching), and that tells nobody.
            back = support.wait_until(lambda which=which: _alarm_state(ops, which) == "OK", timeout=420)
            assert back, f"{name} did not return to OK within 7 minutes of being set by hand"
            seconds_to_ok = time.time() - started
            later = [n for n in inbox.anything_for(180) if n["alarm"] == name]
            assert later == [], f"the return to OK sent a notification: {later}"
            executed = _actions(ops, which, started)
            assert _published(ops, executed), executed
            measured[which] = {
                "seconds_to_inbox": round(seconds_to_inbox, 1),
                "seconds_back_to_ok": round(seconds_to_ok, 1),
                "action_history": executed[:3],
            }
        finally:
            # The alarm has returned to OK by itself, or is set back if it still holds this step's reason.
            _restore_alarm(ops, f"alarm_{which}")
    support.tell(f"alarm wiring: {measured}")


def _sweeper_lines(ops, request_id: str, since: float, phrase: str) -> list[str]:
    lines = []
    pages = ops["logs"].get_paginator("filter_log_events").paginate(
        logGroupName=ops["log_group"], startTime=int((since - 60) * 1000), filterPattern=f'"{request_id}" "{phrase}"'
    )
    for page in pages:
        lines += [event["message"].strip() for event in page["events"]]
    return lines


def _dead_letter_by_hand(ops, request_id: str) -> str:
    return (
        f"by hand, once the message is there: receive from the queue {ops['dead'].rsplit('/', 1)[-1]} and delete the message "
        f"that names contain {request_id} (never purge the queue). Or later:  {ops['journal'].command()}"
    )


def _take_out_when_it_arrives(ops) -> tuple[list[dict], int]:
    """Remove this run's message from the dead-letter queue, waiting for it if it has not been set aside yet.

    Nobody but the sweeper can take a message off the sweep queue, so a claimed
    sweep cannot be called back: about half an hour after its contain it is in
    the dead-letter queue, whatever became of the step that claimed it. A step
    that failed early therefore waits here, so that it does not leave an
    alarm ringing for a message nobody will remove. Reads the contain from
    the state file's record, so the fixture's teardown can call it as well.
    What was removed, and how many messages of other contains were left in place.
    """
    entry = ops["journal"].entry("dead_letter")
    if entry is None:
        return [], 0
    request_id = entry["request_id"]
    removed, others, ended = support.take_out_when_set_aside(
        ops["sqs"],
        ops["dead"],
        ops["queue"],
        request_id,
        entry["deadline"],
        ops["sweeps"].decode,
        ops["say"],
        _dead_letter_by_hand(ops, request_id),
    )
    if ended == "pending":
        ops["say"](
            f"sweep 2 of contain {request_id} was not in the dead-letter queue and may still be set aside. NOT REMOVED: "
            f"{_dead_letter_by_hand(ops, request_id)}"
        )
    else:
        ops["journal"].done("dead_letter")
    return removed, others


def test_a_sweep_that_fails_twice_is_set_aside_and_the_alarm_notifies(ops):
    """The dead-letter path with its real cause: a sweep that another delivery claimed and never finished.

    The claim is placed by this test; that a sweeper really died after claiming is not
    reproduced. Everything after it is real: the two deliveries that fail, the redrive by
    Amazon SQS, the metric, the alarm and the notification.
    """
    if not DEAD_LETTER:
        pytest.skip("PORTAL_OPERATIONS_DEAD_LETTER=1 is not set")
    _ready(ops)
    audit, portal, inbox = ops["audit"], ops["portal"], ops["inbox"]
    security = _token(ops, "security")
    inbox.drain()
    measured: dict = {"timeline": []}
    ops["report"]["steps"]["dead_letter"] = measured
    journal = ops["journal"]
    request_id, contained_at, claimed = None, 0.0, False
    try:
        status, result, contained_at = _contain(ops, "Live validation: contain, then let one sweep fail twice.")
        assert status == 200 and result["changed"] is True, result
        request_id = result["request_id"]
        scheduled = result["sweeps_scheduled_in_seconds"]
        assert SECOND_SWEEP_SECONDS in scheduled and THIRD_SWEEP_SECONDS in scheduled, (
            f"this contain scheduled {scheduled}: the portal must be deployed with background sweeps"
        )

        # The state a sweeper invocation leaves when it dies after its claim and before its event:
        # the claim of sweep 2, in the sweeper's own partition, with the condition every write has.
        claim = {
            "pk": {"S": audit.sweep_key(RUNTIME_ARN)},
            "sk": {"S": audit.sweep_claim_sort_key(request_id, 2)},
            "kind": {"S": "sweep_claim"},
            audit.CLAIM_ID_ATTRIBUTE: {"S": str(uuid.uuid4())},
            "at": {"S": dt.datetime.now(dt.UTC).isoformat(timespec="microseconds").replace("+00:00", "Z")},
            "request_id": {"S": request_id},
            "sweep": {"S": "2"},
            "runtime_arn": {"S": RUNTIME_ARN},
            "validation_note": {"S": CLAIM_NOTE},
        }
        # On record before the claim is written: from then on a message is on its way to the
        # dead-letter queue, whatever becomes of this run.
        deadline = contained_at + SET_ASIDE_DEADLINE_SECONDS
        journal.intend(
            "dead_letter",
            "dead_letter",
            dead_letter_queue=ops["dead"],
            sweep_queue=ops["queue"],
            request_id=request_id,
            contained_at=round(contained_at, 3),
            deadline=round(deadline, 3),
        )
        try:
            ops["dynamodb"].put_item(TableName=ops["table"], Item=claim, ConditionExpression="attribute_not_exists(pk)")
        except Exception as error:
            # An answer from the service says that nothing was written. Without an answer the
            # claim may be there, and the cleanup waits for its message.
            if getattr(error, "response", None):
                journal.done("dead_letter")
            else:
                claimed = True
            raise
        claimed = True
        claimed_after = time.time() - contained_at
        measured["claim"] = {"pk": claim["pk"]["S"], "sk": claim["sk"]["S"], "seconds_after_contain": round(claimed_after, 1)}
        assert claimed_after < SECOND_SWEEP_SECONDS - 30, (
            f"the claim was written {claimed_after:.0f} s after the contain, too close to the second sweep to be sure it came first"
        )
        ops["say"](
            f"contained and claimed sweep 2 of contain {request_id}. Expected: two failed deliveries, the message set aside "
            f"about {SET_ASIDE_EXPECTED_SECONDS // 60} minutes after the contain, then the alarm. That message reaches the "
            f"dead-letter queue by about {time.strftime('%H:%M:%S', time.localtime(contained_at + SET_ASIDE_EXPECTED_SECONDS))} "
            f"whatever becomes of this run. Ctrl-C or `kill {os.getpid()}` end the run with its cleanup, which releases the "
            f"Runtime, waits for the message and removes it. `kill -9` does not; then {_dead_letter_by_hand(ops, request_id)} "
            f"{_release_by_hand()}"
        )

        # Watch both queues and both alarms from the start. Reading a queue's attributes also keeps
        # its metrics flowing. Nothing is received from the dead-letter queue before the alarm has
        # notified: a received message is not visible, and the alarm counts visible messages.
        set_aside_at = alarm_at = None
        backlog_states = set()
        said = 0.0
        while True:
            # A poll that fails is no reading: the wait goes on, and its deadlines still end it.
            reading = _reading(ops, lambda: (_depths(ops), _alarm_state(ops, "dead"), _alarm_state(ops, "backlog")))
            elapsed = round(time.time() - contained_at)
            if reading is None:
                measured["timeline"].append({"t": elapsed, "unread": True})
            else:
                depths, dead_state, backlog_state = reading
                measured["timeline"].append({"t": elapsed, **depths, "dead_alarm": dead_state, "backlog_alarm": backlog_state})
                backlog_states.add(backlog_state)
                if set_aside_at is None and depths["dead"][0] >= 1:
                    set_aside_at = elapsed
                    ops["say"](f"T+{elapsed} s: the message is in the dead-letter queue; waiting for the alarm")
                if dead_state == "ALARM":
                    alarm_at = elapsed
                    break
                if elapsed - said >= PROGRESS_EVERY_SECONDS:
                    said = elapsed
                    ops["say"](f"T+{elapsed} s: sweep queue {depths['queue']}, dead-letter queue {depths['dead']}, alarm {dead_state}")
            if set_aside_at is None and elapsed > SET_ASIDE_DEADLINE_SECONDS:
                break
            if set_aside_at is not None and elapsed - set_aside_at > ALARM_DEADLINE_SECONDS:
                break
            time.sleep(30)
        measured["seconds_contain_to_set_aside"], measured["seconds_contain_to_alarm"] = set_aside_at, alarm_at
        assert set_aside_at is not None, (
            f"the message was not in the dead-letter queue {SET_ASIDE_DEADLINE_SECONDS} s after the contain "
            f"(expected after about {SET_ASIDE_EXPECTED_SECONDS} s)"
        )
        assert alarm_at is not None, f"the dead-letter alarm was not in ALARM {ALARM_DEADLINE_SECONDS} s after the message was set aside"
        notification = inbox.wait_for(ops["alarms"]["dead"], timeout=300, since=contained_at)
        assert notification is not None, "the dead-letter alarm went to ALARM and no notification reached the inbox"
        assert notification["topic"] == ops["topic"]
        measured.update(
            {
                "seconds_contain_to_notification": round(notification["received_at"] - contained_at),
                "notification_reason": notification["reason"],
            }
        )

        # Two deliveries, each refused for the same reason and nothing written.
        lines = support.wait_until(
            lambda: (found := _sweeper_lines(ops, request_id, contained_at, CLAIM_PHRASE)) and len(found) >= MAX_RECEIVES and found, timeout=90
        ) or _sweeper_lines(ops, request_id, contained_at, CLAIM_PHRASE)
        measured["sweeper_lines"] = len(lines)
        assert len(lines) == MAX_RECEIVES, f"the sweeper logged {len(lines)} deliveries of the claimed sweep, expected {MAX_RECEIVES}: {lines}"
        # The alarm's own history shows the action it took.
        executed = _actions(ops, "dead", contained_at)
        measured["action_history"] = executed[:3]
        assert _published(ops, executed), executed
        # The second sweep left no event. Twin: the third sweep of the same contain ran and left
        # its own, so one failing sweep does not hold the others back.
        view = portal.view(security)
        third = portal.sweep_event(security, request_id, 3)
        measured.update(
            {
                "third_sweep": {k: (third or {}).get(k) for k in ("outcome", "at", "sessions_found", "sessions_stopped", "duration_ms")},
                "view": {k: view.get(k) for k in ("sweeps", "quiet_at", "repeat_reason", "repeat_after_seconds")},
            }
        )
        assert portal.sweep_event(security, request_id, 2) is None, "the claimed sweep left an event after all"
        assert third is not None and third["outcome"] == "allowed", third
        # Every sweep this contain scheduled has left its event, except the claimed one.
        assert view["sweeps"]["scheduled"] == len(scheduled) and view["sweeps"]["done"] == len(scheduled) - 1, view["sweeps"]
        assert view["quiet_at"], "the third sweep ran clean and the view does not say that the agent is quiet"
        # Twin: a failing message is not a backlog. It left the sweep queue after about half an hour.
        assert backlog_states == {"OK"}, f"the backlog alarm changed state while a sweep was failing: {backlog_states}"
    finally:
        # Put back, in this order: the block lifted by the second person, this run's message out of
        # the dead-letter queue (never a purge), then the alarm back to OK by itself. The release
        # comes first: a step that failed early waits up to 45 minutes for its message, and a run
        # that is killed during that wait then leaves only the message behind.
        def release() -> None:
            measured["release"] = _release(ops)

        def take_out() -> None:
            if claimed:
                removed, others = _take_out_when_it_arrives(ops)
                measured["removed_from_dead_letter_queue"] = removed
                measured["messages_of_other_contains_left_in_place"] = others

        def back_to_ok() -> None:
            if claimed:
                cleared = time.monotonic()
                back = support.wait_until(
                    lambda: _reading(ops, lambda: _alarm_state(ops, "dead")) == "OK", timeout=BACK_TO_OK_SECONDS["dead"], every=30
                )
                measured["dead_alarm_back_to_ok"] = bool(back)
                measured["seconds_removed_to_ok"] = round(time.monotonic() - cleared)

        support.in_turn(release, take_out, back_to_ok)
    # The message that was set aside was this contain's second sweep, and nothing else of this run.
    assert measured["removed_from_dead_letter_queue"] == [{"sweep": 2, "runtime_arn": RUNTIME_ARN, "request_id": request_id}], measured
    assert measured["release"] == "released", f"the second person's release did not lift the block: {measured['release']}"
    assert measured["dead_alarm_back_to_ok"], "the dead-letter alarm did not return to OK after the message was removed"
    assert support.wait_until(lambda: _queues_empty(ops), timeout=180), f"a queue is not empty after the step: {_depths(ops)}"
    # The claim item stays where it was written: nothing is ever removed from the audit trail.
    support.tell(f"dead-letter path: {json.dumps({k: v for k, v in measured.items() if k != 'timeline'}, default=str)}")


def _oldest_message_age(ops) -> float | None:
    """The newest value of the metric the backlog alarm watches. None while the service reports none."""
    now = dt.datetime.now(dt.UTC)
    points = ops["cloudwatch"].get_metric_statistics(
        Namespace="AWS/SQS",
        MetricName="ApproximateAgeOfOldestMessage",
        Dimensions=[{"Name": "QueueName", "Value": ops["queue_name"]}],
        StartTime=now - dt.timedelta(minutes=15),
        EndTime=now,
        Period=60,
        Statistics=["Maximum"],
    )["Datapoints"]
    return max(points, key=lambda p: p["Timestamp"])["Maximum"] if points else None


def test_sweeps_that_wait_an_hour_raise_the_backlog_alarm(ops):
    """The backlog alarm with its real cause: sweeps on the queue and nobody taking them."""
    if not BACKLOG:
        pytest.skip("PORTAL_OPERATIONS_BACKLOG=1 is not set")
    _ready(ops)
    portal, inbox, functions = ops["portal"], ops["inbox"], ops["functions"]
    security = _token(ops, "security")
    inbox.drain()
    measured: dict = {"timeline": []}
    ops["report"]["steps"]["backlog"] = measured
    request_id, scheduled = None, []
    try:
        try:
            ops["say"](
                "the sweeper's event source mapping is about to be switched off for about 70 minutes: no background sweep "
                f"of this environment runs meanwhile. To switch it on by hand:  {_enable_command(ops['mapping'])}  "
                f"Ctrl-C or `kill {os.getpid()}` end the run with its cleanup, which switches it on again. `kill -9` does "
                f"not; then run  {ops['journal'].command()}"
            )
            # On record before it is switched off.
            ops["journal"].intend("mapping", "mapping", uuid=ops["mapping"], function=ops["sweeper"])
            functions.update_event_source_mapping(UUID=ops["mapping"], Enabled=False)
            assert support.wait_until(lambda: _mapping_state(ops) == "Disabled", timeout=300), (
                f"the mapping did not reach Disabled: {_mapping_state(ops)}"
            )
            status, result, contained_at = _contain(ops, "Live validation: contain while nobody takes the sweeps.")
            assert status == 200 and result["changed"] is True, result
            request_id = result["request_id"]
            scheduled = result["sweeps_scheduled_in_seconds"]
            assert SECOND_SWEEP_SECONDS in scheduled and THIRD_SWEEP_SECONDS in scheduled, scheduled
            measured["sweeps_scheduled_in_seconds"] = scheduled

            # Wait on the metric and the alarm, not on a clock: whether the age of a message counts
            # the time it was held back is what this records.
            breach_at = alarm_at = first_reported_at = None
            dead_states, dead_depths = set(), set()
            said = 0.0
            while time.time() - contained_at < BACKLOG_DEADLINE_SECONDS:
                # A poll that fails is no reading: the wait goes on, and its deadline still ends it.
                reading = _reading(
                    ops, lambda: (_oldest_message_age(ops), _alarm_state(ops, "backlog"), _alarm_state(ops, "dead"), _depths(ops))
                )
                elapsed = round(time.time() - contained_at)
                if reading is None:
                    measured["timeline"].append({"t": elapsed, "unread": True})
                    time.sleep(60)
                    continue
                age, backlog_state, dead_state, depths = reading
                measured["timeline"].append({"t": elapsed, "age": age, "backlog_alarm": backlog_state, "dead_alarm": dead_state, **depths})
                dead_states.add(dead_state)
                dead_depths.add(depths["dead"])
                if first_reported_at is None and age is not None:
                    first_reported_at = elapsed
                    measured["age_first_reported"] = {"t": elapsed, "age": age}
                if breach_at is None and age is not None and age >= BACKLOG_THRESHOLD_SECONDS:
                    breach_at = elapsed
                    measured["age_at_first_breach"] = age
                if backlog_state == "ALARM":
                    alarm_at = elapsed
                    break
                if elapsed - said >= PROGRESS_EVERY_SECONDS:
                    said = elapsed
                    ops["say"](f"T+{elapsed} s: sweep queue {depths['queue']}, oldest message {age} s, backlog alarm {backlog_state}")
                time.sleep(60)
            measured["seconds_contain_to_metric_breach"], measured["seconds_contain_to_alarm"] = breach_at, alarm_at
            assert alarm_at is not None, (
                f"the backlog alarm was not in ALARM {BACKLOG_DEADLINE_SECONDS} s after the contain "
                f"(the metric first reached {BACKLOG_THRESHOLD_SECONDS} after {breach_at} s)"
            )
            notification = inbox.wait_for(ops["alarms"]["backlog"], timeout=300, since=contained_at)
            assert notification is not None, "the backlog alarm went to ALARM and no notification reached the inbox"
            assert notification["topic"] == ops["topic"]
            executed = _actions(ops, "backlog", contained_at)
            measured.update(
                {
                    "seconds_contain_to_notification": round(notification["received_at"] - contained_at),
                    "notification_reason": notification["reason"],
                    # The second sweep was sent with a delay of 120 s. If the age counts from the
                    # send, the metric reaches 3600 about 3600 s after the contain; if it counts from
                    # the moment the message became visible, about 3720 s after.
                    "age_minus_elapsed_at_first_breach": (
                        round(measured["age_at_first_breach"] - breach_at) if breach_at is not None else None
                    ),
                    "action_history": executed[:3],
                }
            )
            assert _published(ops, executed), executed
            # A message nobody received is not set aside: the other alarm has nothing to say.
            assert dead_states == {"OK"} and dead_depths == {(0, 0, 0)}, (dead_states, dead_depths)
            assert _mapping_state(ops) == "Disabled", "something switched the mapping on during the wait"
        finally:
            # Whatever happened above, the sweeper takes messages again. The call is repeated until
            # the service says so; when it is given up, the command for doing it by hand is said.
            measured["mapping_state_after"] = _enable_mapping(ops)
            ops["say"](f"the sweeper's event source mapping is {measured['mapping_state_after']}")
        assert measured["mapping_state_after"] == "Enabled", (
            f"THE SWEEPER'S MAPPING IS {measured['mapping_state_after']}. Switch it on: {_enable_command(ops['mapping'])}"
        )

        # Twin: with the mapping on again the late sweeps run. Nothing refuses a sweep for being
        # late, so each leaves its event, the agent is quiet and the alarm returns to OK.
        enabled_at = time.monotonic()
        late = {}
        for number in (2, 3):
            event = portal.wait_for_sweep(security, request_id, number, deadline=enabled_at + 900)
            late[number] = {k: (event or {}).get(k) for k in ("outcome", "at", "sessions_found", "sessions_stopped", "duration_ms")}
            measured["late_sweeps"] = late
            assert event is not None, f"sweep {number} did not run within 15 minutes of the mapping being switched on"
            assert event["outcome"] == "allowed", event
        view = portal.view(security)
        measured["view"] = {k: view.get(k) for k in ("sweeps", "quiet_at", "repeat_reason", "repeat_after_seconds")}
        assert view["sweeps"]["done"] == view["sweeps"]["scheduled"] == len(scheduled), view["sweeps"]
        assert view["quiet_at"], "the late sweeps ran clean and the view does not say that the agent is quiet"
        assert support.wait_until(lambda: _queues_empty(ops), timeout=180), _depths(ops)
        emptied = time.monotonic()
        measured["release"] = _release(ops)
        assert measured["release"] == "released", f"the second person's release did not lift the block: {measured['release']}"
        ops["say"](f"the queue is empty; waiting up to {BACK_TO_OK_SECONDS['backlog'] // 60} minutes for the backlog alarm to return to OK")
        back = support.wait_until(
            lambda: _reading(ops, lambda: _alarm_state(ops, "backlog")) == "OK", timeout=BACK_TO_OK_SECONDS["backlog"], every=30
        )
        measured["seconds_empty_to_ok"] = round(time.monotonic() - emptied) if back else None
        assert back, f"the backlog alarm did not return to OK within {BACK_TO_OK_SECONDS['backlog']} s of the queue being empty"
    finally:
        # Again, for a step that was cut short above: the mapping if it is still on record as
        # switched off, then the block if this step placed it and has not lifted it.
        def mapping() -> None:
            again = _enable_mapping(ops)
            if again is not None:
                measured["mapping_state_after"] = again

        def release() -> None:
            measured.setdefault("release", _release(ops))

        support.in_turn(mapping, release)
    support.tell(f"backlog: {json.dumps({k: v for k, v in measured.items() if k != 'timeline'}, default=str)}")
