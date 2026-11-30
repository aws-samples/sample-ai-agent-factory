"""Tests for agent_factory_portal_validation_runtime.py (no network).

Every refusal has its positive twin: a Runtime without the tag and one with
it, a plan above each quota share and one inside both, a manifest of another
shape and one this script wrote, a state file that names something the script
did not make and one `up` wrote, a session that leaves no log stream and one
that does, a session that stays throttled and one that is throttled for a
moment, a load that stops at the quota and one that completes, a bucket that
exists already and one `up` makes.

Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
SPDX-License-Identifier: MIT-0
"""
from __future__ import annotations

import argparse
import collections
import importlib.util
import io
import json
import os
import signal
import sys
import threading
import time
import zipfile
from pathlib import Path

import pytest

SPEC = importlib.util.spec_from_file_location(
    "agent_factory_portal_validation_runtime",
    Path(__file__).resolve().parent / "agent_factory_portal_validation_runtime.py",
)
runtime = importlib.util.module_from_spec(SPEC)
sys.modules["agent_factory_portal_validation_runtime"] = runtime
SPEC.loader.exec_module(runtime)

ACCOUNT = "111111111111"
REGION = "eu-west-1"
RUNTIME_ID = "agenticai_portal_validation_scale-AbCdEf1234"
ARN = f"arn:aws:bedrock-agentcore:{REGION}:{ACCOUNT}:runtime/{RUNTIME_ID}"
QUOTAS = runtime.Quotas(active_sessions=2500, creation_rate=25, data_plane_rate=1000)
STATE = {
    "name": "agenticai_portal_validation_scale",
    "bucket": f"agenticai-portal-validation-scale-{ACCOUNT}-{REGION}",
    "role": f"agenticai-portal-validation-scale-{REGION}",
    "region": REGION,
    "id": RUNTIME_ID,
    "arn": ARN,
}


# The state file as `up` leaves it: with the note that it asked the service for the Runtime.
RECORDED = {**STATE, "runtime_requested": True}


class ServiceError(Exception):
    def __init__(self, code: str):
        super().__init__(code)
        self.response = {"Error": {"Code": code}}


class Body:
    def __init__(self, document: dict):
        self.raw = json.dumps(document).encode()

    def read(self) -> bytes:
        return self.raw


class FakeData:
    """The Runtime's data plane: one process for each session id, until the session is stopped."""

    def __init__(self, fail: dict[str, list[str]] | None = None, fail_all: str | None = None, quota: int | None = None):
        self.boots: dict[str, str] = {}
        self.calls: list[str] = []
        self.stops: list[str] = []
        self.fail = fail or {}
        self.fail_stop: dict[str, list[str]] = {}
        self.fail_all = fail_all
        # How many sessions the account can hold. One more is refused as the service refuses it.
        self.quota = quota
        self.ended: set[str] = set()
        self.lock = threading.Lock()
        self.count = 0

    def invoke_agent_runtime(self, agentRuntimeArn, runtimeSessionId, payload, contentType):  # noqa: N803
        with self.lock:
            self.calls.append(runtimeSessionId)
            queued = self.fail.get(runtimeSessionId)
            if queued:
                raise ServiceError(queued.pop(0))
            if self.fail_all:
                raise ServiceError(self.fail_all)
            if runtimeSessionId not in self.boots:
                if self.quota is not None and len(self.boots) >= self.quota:
                    raise ServiceError("ServiceQuotaExceededException")
                self.count += 1
                self.boots[runtimeSessionId] = f"boot-{self.count}"
            return {"statusCode": 200, "response": Body({"agent": "portal-validation", "boot": self.boots[runtimeSessionId]})}

    def stop_runtime_session(self, runtimeSessionId, agentRuntimeArn):  # noqa: N803
        with self.lock:
            self.stops.append(runtimeSessionId)
            queued = self.fail_stop.get(runtimeSessionId)
            if queued:
                raise ServiceError(queued.pop(0))
            if runtimeSessionId in self.ended or runtimeSessionId not in self.boots:
                raise ServiceError("ResourceNotFoundException")
            del self.boots[runtimeSessionId]


class FakeLogs:
    """Amazon CloudWatch Logs: a session's stream is listed from the given call on, or never."""

    def __init__(self, listed_from_call: int | None = 1, group_missing_for: int = 0, name: str | None = None):
        self.listed_from_call, self.group_missing_for, self.name = listed_from_call, group_missing_for, name
        self.asked: list[tuple[str, str]] = []

    def describe_log_streams(self, logGroupName, logStreamNamePrefix, limit):  # noqa: N803
        self.asked.append((logGroupName, logStreamNamePrefix))
        if len(self.asked) <= self.group_missing_for:
            raise ServiceError("ResourceNotFoundException")
        if self.listed_from_call is None or len(self.asked) < self.listed_from_call:
            return {"logStreams": []}
        return {"logStreams": [{"logStreamName": self.name or logStreamNamePrefix}]}


class Clock:
    def __init__(self):
        self.now = 1000.0
        self.slept: list[float] = []

    def __call__(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.slept.append(seconds)
        self.now += seconds


# --- the tag guard -----------------------------------------------------------------------


@pytest.mark.parametrize("tags", [None, {}, {"portal-containment-test": "no"}, {"tenant-id": "ws1"}, {"Portal-Containment-Test": "allowed"}])
def test_a_runtime_without_the_tag_is_refused(tags):
    with pytest.raises(runtime.Refusal, match="portal-containment-test=allowed"):
        runtime.require_tag(tags, ARN)


def test_a_runtime_with_the_tag_is_accepted_and_up_sets_it():
    runtime.require_tag({"portal-containment-test": "allowed", "tenant-id": "ws2"}, ARN)
    tags = runtime.runtime_tags("ws2", "nonprod")
    runtime.require_tag(tags, ARN)
    assert tags["tenant-id"] == "ws2" and tags["environment"] == "nonprod" and tags["application-id"] == "agent-factory-portal"


# --- names -------------------------------------------------------------------------------


@pytest.mark.parametrize("suffix", ["", "Scale", "a-b", "a_b", "x" * 17, "../x"])
def test_a_suffix_that_is_not_plain_is_refused(suffix):
    with pytest.raises(runtime.Refusal):
        runtime.names(suffix, ACCOUNT, REGION)


def test_names_carry_the_suffix_and_stay_inside_the_services_limits():
    made = runtime.names("scale", ACCOUNT, REGION)
    assert made.runtime == "agenticai_portal_validation_scale"
    assert made.bucket == f"agenticai-portal-validation-scale-{ACCOUNT}-{REGION}"
    assert made.role == f"agenticai-portal-validation-scale-{REGION}"
    assert len(made.bucket) <= 63 and len(made.role) <= 64
    # A suffix that fits the pattern can still make a bucket name too long in a long Region.
    with pytest.raises(runtime.Refusal, match="too long"):
        runtime.names("x" * 16, ACCOUNT, "ap-southeast-4")
    with pytest.raises(runtime.Refusal):
        runtime.names("scale", "1234", REGION)


@pytest.mark.parametrize(
    "change",
    [
        {"bucket": "somebody-elses-bucket"},
        {"role": "Admin"},
        {"name": "travel_agent"},
        {"name": "agenticai_portal_validation_other"},
        {"region": "us-east-1"},
        {"bucket": None},
        # The tag is read of the ARN, the Runtime is updated and deleted by its id: both must be one Runtime.
        {"id": "customer_support_agent-ZyXwVu9876"},
        {"arn": f"arn:aws:bedrock-agentcore:{REGION}:{ACCOUNT}:runtime/customer_support_agent-ZyXwVu9876"},
        {"arn": None},
        {"id": None},
        # An id and an ARN that agree with each other and name another Runtime: not the one of this state file's name.
        {
            "id": "customer_support_agent-ZyXwVu9876",
            "arn": f"arn:aws:bedrock-agentcore:{REGION}:{ACCOUNT}:runtime/customer_support_agent-ZyXwVu9876",
        },
        {"arn": f"arn:aws:bedrock-agentcore:us-east-1:{ACCOUNT}:runtime/{RUNTIME_ID}"},
        {"arn": f"arn:aws:bedrock-agentcore:{REGION}:222222222222:runtime/{RUNTIME_ID}"},
        {"arn": f"arn:aws:lambda:{REGION}:{ACCOUNT}:runtime/{RUNTIME_ID}"},
        {"id": f"{RUNTIME_ID}", "arn": f"arn:aws:bedrock-agentcore:{REGION}:{ACCOUNT}:runtime/{RUNTIME_ID}/extra"},
        {"kept": ["runtime"]},
        {"kept": "bucket"},
    ],
)
def test_a_state_file_that_names_what_the_script_did_not_make_is_refused(change):
    # `down` deletes a bucket and a role by the names in the state file, and a Runtime by its id.
    with pytest.raises(runtime.Refusal):
        runtime.owned({**STATE, **change}, ACCOUNT, REGION)
    with pytest.raises(runtime.Refusal):
        runtime.owned(STATE, "222222222222", REGION)


def test_the_state_file_up_writes_is_accepted():
    made = runtime.owned(STATE, ACCOUNT, REGION)
    assert (made.runtime, made.bucket, made.role) == (STATE["name"], STATE["bucket"], STATE["role"])
    # Also before the Runtime exists: `up` writes the names first, so that `down` can remove a half-made set.
    assert runtime.owned({k: v for k, v in STATE.items() if k not in ("id", "arn")}, ACCOUNT, REGION) == made
    # And with what `up` notes when a role of that name was made by somebody else meanwhile.
    assert runtime.owned({**STATE, "kept": ["role"]}, ACCOUNT, REGION) == made


def test_the_execution_role_is_trusted_by_the_service_for_this_account_and_reaches_only_its_own_runtime():
    trust = runtime.trust_policy("aws", ACCOUNT, REGION)["Statement"][0]
    assert trust["Principal"] == {"Service": "bedrock-agentcore.amazonaws.com"}
    assert trust["Condition"] == {
        "StringEquals": {"aws:SourceAccount": ACCOUNT},
        "ArnLike": {"aws:SourceArn": f"arn:aws:bedrock-agentcore:{REGION}:{ACCOUNT}:*"},
    }
    policy = runtime.execution_policy("aws", ACCOUNT, REGION, "the-bucket", "agenticai_portal_validation_scale")
    by_sid = {s["Sid"]: s for s in policy["Statement"]}
    assert by_sid["ReadCode"]["Resource"] == "arn:aws:s3:::the-bucket/*" and by_sid["ReadCode"]["Action"] == ["s3:GetObject"]
    # The log groups of this Runtime (its id is its name, a hyphen and a suffix), and of no other.
    own = f"arn:aws:logs:{REGION}:{ACCOUNT}:log-group:/aws/bedrock-agentcore/runtimes/agenticai_portal_validation_scale-*"
    assert by_sid["WriteOwnLogs"]["Resource"] == [own, f"{own}:*"]
    assert runtime.log_group(RUNTIME_ID).startswith(own.split("log-group:")[1].rstrip("*"))
    assert by_sid["Metrics"]["Condition"] == {"StringEquals": {"cloudwatch:namespace": "bedrock-agentcore"}}
    # A wildcard resource only where the action supports none.
    wild = {s["Sid"] for s in policy["Statement"] if s["Resource"] == "*"}
    assert wild == {"Traces", "Metrics"}
    assert not [a for s in policy["Statement"] for a in s["Action"] if a.endswith("*")]


def test_the_agent_answers_with_its_boot_id_and_uptime():
    archive = zipfile.ZipFile(io.BytesIO(runtime.code_archive()))
    assert archive.namelist() == ["main.py"]
    source = archive.read("main.py").decode()
    compile(source, "main.py", "exec")
    assert '"boot": BOOT' in source and '"uptime_s"' in source and "/ping" in source
    # It writes a line for each invocation: without output a session has no log stream.
    assert "print(json.dumps(" in source and "flush=True" in source


# --- session ids -------------------------------------------------------------------------


def test_session_ids_are_forty_characters_distinct_and_carry_the_run():
    ids = [runtime.session_id("ab12cd34", number) for number in (0, 1, 2199, 17999)]
    assert len(set(ids)) == 4
    assert all(len(i) == 40 and i.startswith("portal-scale-ab12cd34-") for i in ids)
    assert ids[2].endswith("2199") and sorted(ids) == ids


@pytest.mark.parametrize("run,number", [("short", 1), ("AB12CD34", 1), ("ab12cd34", -1), ("ab12cd34", 10**18)])
def test_a_session_id_that_would_not_fit_is_refused(run, number):
    with pytest.raises(runtime.Refusal):
        runtime.session_id(run, number)


def test_the_script_looks_for_a_sessions_log_stream_where_the_portal_does():
    # The portal's own source: sessions are found by stream names in the endpoint's log group.
    portal = Path(__file__).resolve().parents[1] / "apps" / "agent-factory-portal" / "api" / "portal_api" / "actions" / "containment.py"
    source = portal.read_text()
    assert f'STREAM_PREFIX = "{runtime.STREAM_PREFIX}"' in source
    assert 'f"/aws/bedrock-agentcore/runtimes/{runtime_id}-{endpoint}"' in source
    assert runtime.log_group("the-id") == "/aws/bedrock-agentcore/runtimes/the-id-DEFAULT"
    assert runtime.log_group("the-id", "canary") == "/aws/bedrock-agentcore/runtimes/the-id-canary"


# --- the quota guard ---------------------------------------------------------------------


def test_a_rate_above_sixty_percent_of_the_creation_quota_is_refused():
    with pytest.raises(runtime.Refusal, match="session creation rate"):
        runtime.check_plan(100, 15.5, 60, QUOTAS)
    with pytest.raises(runtime.Refusal, match="session creation rate"):
        runtime.check_plan(100, 6.5, 60, runtime.Quotas(2500, 10, 1000))
    with pytest.raises(runtime.Refusal, match="session creation rate"):
        runtime.check_rate(15.5, QUOTAS)
    # Twin: exactly 60 percent is inside.
    assert runtime.check_plan(100, 15, 60, QUOTAS) == 100
    runtime.check_rate(15, QUOTAS)


def test_a_plan_above_ninety_percent_of_the_active_session_quota_is_refused():
    # 2,300 sessions that stay alive for an hour are all active together: above 2,250.
    with pytest.raises(runtime.Refusal, match="active session quota"):
        runtime.check_plan(2300, 15, 3600, QUOTAS)
    # A wave of short sessions on top of sessions that are already alive.
    with pytest.raises(runtime.Refusal, match="active session quota"):
        runtime.check_plan(16000, 15, 60, QUOTAS, reap_seconds=120, already_live=0)
    with pytest.raises(runtime.Refusal, match="active session quota"):
        runtime.check_plan(100, 15, 3600, QUOTAS, already_live=2200)
    with pytest.raises(runtime.Refusal):
        runtime.check_plan(0, 15, 60, QUOTAS)
    with pytest.raises(runtime.Refusal):
        runtime.check_plan(10, 0, 60, QUOTAS)


def test_a_plan_inside_both_limits_is_accepted_with_its_planned_concurrency():
    # The design's first scenario: 2,200 live sessions at 15 per second.
    assert runtime.check_plan(2200, 15, 3600, QUOTAS) == 2200
    # Short sessions: at most rate x (idle + reap) are active together.
    assert runtime.check_plan(16000, 10, 60, QUOTAS, reap_seconds=120) == 1800
    assert runtime.planned_live(16000, 15, 60, 30) == 1350
    assert runtime.planned_live(40, 15, 60, 30, already_live=7) == 47
    # Exactly 90 percent is inside.
    assert runtime.check_plan(2250, 15, 3600, QUOTAS) == 2250


def test_the_rate_is_lowered_to_the_highest_that_fits_and_refused_when_none_does():
    # 15 x (60 + 120) = 2,700 is too many; 12 x 180 = 2,160 fits.
    assert runtime.fit_rate(16000, 15, 60, QUOTAS, 120) == 12
    # Twin: a plan that already fits keeps its rate.
    assert runtime.fit_rate(16000, 15, 60, QUOTAS, 30) == 15
    assert runtime.fit_rate(16000, 13.5, 60, QUOTAS, 120) == 12
    with pytest.raises(runtime.Refusal, match="no rate"):
        runtime.fit_rate(16000, 15, 3600, QUOTAS, 120)


def test_quotas_are_read_from_the_account_and_from_the_defaults_when_it_has_none():
    class ServiceQuotas:
        def get_service_quota(self, ServiceCode, QuotaCode):  # noqa: N803
            assert ServiceCode == "bedrock-agentcore"
            if QuotaCode == runtime.QUOTA_SESSION_CREATION_RATE:
                raise ServiceError("NoSuchResourceException")
            return {"Quota": {"Value": {runtime.QUOTA_ACTIVE_SESSIONS: 2500.0, runtime.QUOTA_DATA_PLANE_RATE: 1000.0}[QuotaCode]}}

        def get_aws_default_service_quota(self, ServiceCode, QuotaCode):  # noqa: N803
            return {"Quota": {"Value": 25.0}}

    assert runtime.read_quotas(ServiceQuotas()) == QUOTAS

    class Denied(ServiceQuotas):
        def get_service_quota(self, ServiceCode, QuotaCode):  # noqa: N803
            raise ServiceError("AccessDeniedException")

    # A quota that cannot be read is not replaced by a guess.
    with pytest.raises(ServiceError):
        runtime.read_quotas(Denied())


# --- pacing ------------------------------------------------------------------------------


def test_the_pacer_lets_one_call_through_for_each_interval():
    clock = Clock()
    pacer = runtime.Pacer(10, clock, clock.sleep)
    for _ in range(31):
        pacer.wait()
    # 31 calls at 10 per second take 3 seconds: the first goes at once.
    assert clock.now - 1000.0 == pytest.approx(3.0)
    assert clock.slept and all(s == pytest.approx(0.1) for s in clock.slept)


def test_the_pacer_does_not_catch_up_in_a_rush_after_a_stall():
    clock = Clock()
    pacer = runtime.Pacer(10, clock, clock.sleep)
    pacer.wait()
    clock.now += 5.0  # the caller was busy for five seconds
    before = clock.now
    for _ in range(10):
        pacer.wait()
    # Ten calls still take nine intervals; the five seconds are not paid back as a burst.
    assert clock.now - before == pytest.approx(0.9)
    with pytest.raises(runtime.Refusal):
        runtime.Pacer(0)


def test_percentiles_by_nearest_rank():
    values = [float(v) for v in range(1, 101)]
    assert runtime.percentile(values, 0.5) == 50 and runtime.percentile(values, 0.95) == 95
    assert runtime.percentile([7.0], 0.95) == 7.0 and runtime.percentile([], 0.5) is None


# --- the load ----------------------------------------------------------------------------


def _load(data, count=20, rate=1000.0, first=0, workers=4):
    return runtime.create_sessions(data, ARN, "ab12cd34", first, count, rate, workers=workers, sleep=lambda _s: None)


def test_a_load_creates_one_session_for_each_number_and_the_manifest_lists_them(tmp_path):
    data = FakeData()
    result = _load(data, count=20)
    assert len(result.sessions) == 20 and not result.failures and not result.stopped_by_quota and not result.interrupted
    assert [s.id for s in result.sessions] == [runtime.session_id("ab12cd34", n) for n in range(20)]
    assert sorted(data.calls) == [s.id for s in result.sessions], "one invocation for each session"
    document = runtime.manifest(ARN, "ab12cd34", 15, 3600, result, {"created": 20})
    assert document["version"] == 1 and document["runtime_arn"] == ARN and document["idle_seconds"] == 3600
    assert set(document["sessions"][0]) == {"id", "at", "boot", "latency_ms"}
    assert document["summary"]["created"] == 20 and document["summary"]["requested"] == 20
    assert document["summary"]["distinct_boots"] == 20, "each session reached a process of its own"
    path = tmp_path / "manifest.json"
    path.write_text(json.dumps(document))
    assert runtime.read_manifest(path)["sessions"] == document["sessions"]


@pytest.mark.parametrize(
    "document", [{}, [], {"version": 2, "sessions": []}, {"version": 1, "sessions": [{"id": "x"}]}, {"version": 1, "sessions": ["x"]}, {"version": 1}]
)
def test_a_file_that_is_not_a_manifest_is_refused(tmp_path, document):
    path = tmp_path / "other.json"
    path.write_text(json.dumps(document))
    with pytest.raises(runtime.Refusal):
        runtime.read_manifest(path)


def test_a_throttled_call_is_retried_and_counted():
    third = runtime.session_id("ab12cd34", 3)
    data = FakeData(fail={third: ["ThrottlingException", "ThrottlingException"]})
    result = _load(data, count=6)
    assert len(result.sessions) == 6 and result.throttled_retries == 2 and not result.failures
    assert data.calls.count(third) == 3


def test_a_session_that_stays_throttled_ends_the_load():
    # Throttling that does not pass means that calls come too fast for the account. The load does
    # not go on to its last session at seven calls for each.
    stuck = runtime.session_id("ab12cd34", 1)
    data = FakeData(fail={stuck: ["ThrottlingException"] * 20})
    result = _load(data, count=500, workers=1)
    assert result.stopped_by_throttling is True and not result.stopped_by_quota
    assert result.failures == {"ThrottlingException": 1} and result.throttled_retries == runtime.MAX_THROTTLE_RETRIES
    assert data.calls.count(stuck) == runtime.MAX_THROTTLE_RETRIES + 1
    assert len(data.calls) == 1 + runtime.MAX_THROTTLE_RETRIES + 1, "the load went on after the service kept throttling"
    assert runtime.manifest(ARN, "ab12cd34", 15, 900, result, None)["summary"]["stopped_by_throttling"] is True


def test_a_failure_that_is_not_a_throttle_is_counted_once_and_the_load_goes_on():
    # Twin: one session that fails for another reason is not tried again and ends nothing.
    broken = runtime.session_id("ab12cd34", 2)
    data = FakeData(fail={broken: ["InternalServerException"]})
    result = _load(data, count=6)
    assert len(result.sessions) == 5 and result.failures == {"InternalServerException": 1}
    assert not result.stopped_by_throttling and not result.stopped_by_quota and data.calls.count(broken) == 1


def test_a_session_that_is_still_being_set_up_is_tried_again_as_the_service_asks():
    # With the SDK's own retries off, the conflict the service documents as transient is retried here.
    busy = runtime.session_id("ab12cd34", 4)
    data = FakeData(fail={busy: ["RetryableConflictException", "RetryableConflictException"]})
    result = _load(data, count=6)
    assert len(result.sessions) == 6 and result.conflict_retries == 2 and result.throttled_retries == 0 and not result.failures
    # One that never passes is counted as failed and, unlike throttling, ends nothing.
    data = FakeData(fail={busy: ["RetryableConflictException"] * 20})
    result = _load(data, count=6)
    assert len(result.sessions) == 5 and result.failures == {"RetryableConflictException": 1} and not result.stopped_by_throttling


def test_a_call_that_did_not_get_through_is_tried_again_and_a_service_that_stays_out_of_reach_ends_the_load():
    # With the SDK's own retries off, a connection that was refused is retried here, in its turn.
    blip = runtime.session_id("ab12cd34", 3)
    data = FakeData(fail={blip: ["EndpointConnectionError", "ReadTimeoutError"]})
    result = _load(data, count=6)
    assert len(result.sessions) == 6 and result.connection_retries == 2 and not result.failures and not result.stopped_by_connection
    # The same session id each time: a call that timed out after it was served does not make a second session.
    assert data.calls.count(blip) == 3 and len(set(data.calls)) == 6
    # Out of reach for good: the load ends at the first session whose tries are used up, not at its last.
    data = FakeData(fail_all="EndpointConnectionError")
    result = _load(data, count=500, workers=1)
    assert result.stopped_by_connection is True and result.failures == {"EndpointConnectionError": 1} and not result.sessions
    assert len(data.calls) == runtime.MAX_THROTTLE_RETRIES + 1


def test_a_worker_that_breaks_is_not_passed_over_in_silence(monkeypatch):
    def broken(*_arguments):
        raise ZeroDivisionError("a defect of the script")

    monkeypatch.setattr(runtime, "invoke", lambda *_arguments: broken())
    monkeypatch.setattr(runtime, "error_code", lambda error: (_ for _ in ()).throw(error))
    with pytest.raises(ZeroDivisionError):
        _load(FakeData(), count=5)


def _counting_pacer(monkeypatch) -> list[int]:
    """Count the turns the load takes of its pacer."""
    turns: list[int] = []

    class Counting(runtime.Pacer):
        def wait(self) -> None:
            turns.append(1)
            super().wait()

    monkeypatch.setattr(runtime, "Pacer", Counting)
    return turns


def test_every_call_takes_a_turn_of_the_pacer_also_one_that_is_tried_again(monkeypatch):
    turns = _counting_pacer(monkeypatch)
    throttled = {runtime.session_id("ab12cd34", n): ["ThrottlingException"] * 3 for n in (2, 5, 9)}
    data = FakeData(fail={**throttled, runtime.session_id("ab12cd34", 7): ["RetryableConflictException"]})
    result = _load(data, count=12)
    assert len(result.sessions) == 12 and result.throttled_retries == 9 and result.conflict_retries == 1
    # Twelve first attempts and ten more: no call was made without a turn.
    assert len(data.calls) == 22 and len(turns) == len(data.calls)


def test_nothing_waits_in_a_queue_while_the_service_does_not_answer(monkeypatch):
    # A service that answers nothing for a while must not be met by every queued call at once when it
    # answers again. So a turn is taken only for a session a worker can start at once.
    turns = _counting_pacer(monkeypatch)
    answering = threading.Event()

    class Stalled(FakeData):
        def invoke_agent_runtime(self, **arguments):
            answering.wait(20)
            return super().invoke_agent_runtime(**arguments)

    data, results = Stalled(), []
    load = threading.Thread(target=lambda: results.append(runtime.create_sessions(data, ARN, "ab12cd34", 0, 60, 1000, workers=4)))
    load.start()
    try:
        deadline = time.monotonic() + 10
        while len(turns) < 4 and time.monotonic() < deadline:
            time.sleep(0.01)
        time.sleep(0.3)  # at 1,000 a second the other 56 would long have been handed out
        assert len(turns) == 4, f"{len(turns)} sessions were handed out while 4 workers were waiting for an answer"
    finally:
        answering.set()
        load.join(30)
    assert len(results[0].sessions) == 60 and len(turns) == 60


def test_while_the_service_throttles_no_second_holds_more_calls_than_the_rate():
    rate, times = 50.0, []
    began = time.monotonic()

    class ThrottlingForASecond(FakeData):
        def invoke_agent_runtime(self, **arguments):
            now = time.monotonic()
            with self.lock:
                times.append(now)
            if now - began < 1.0:
                raise ServiceError("ThrottlingException")
            return super().invoke_agent_runtime(**arguments)

    result = runtime.create_sessions(ThrottlingForASecond(), ARN, "ab12cd34", 0, 110, rate, workers=64)
    assert len(result.sessions) == 110 and result.throttled_retries >= 50 and not result.stopped_by_throttling
    by_second = collections.Counter(int(at - times[0]) for at in times)
    # One call for each turn. The allowance is for threads that wake a little late, not for retries
    # made beside the pacer: those gave 75 calls and more in the first second.
    assert max(by_second.values()) <= rate * 1.2 + 2, dict(sorted(by_second.items()))


def test_the_first_quota_error_ends_the_load():
    data = FakeData(fail_all="ServiceQuotaExceededException")
    result = _load(data, count=500, workers=1)
    assert result.stopped_by_quota is True and not result.sessions
    assert result.failures.get("ServiceQuotaExceededException", 0) >= 1
    assert len(data.calls) < 500, "the load went on after the account's limit was reached"
    # Twin: without the error every session is created.
    assert len(_load(FakeData(), count=500, workers=1).sessions) == 500


def test_the_load_is_paced():
    clock = Clock()
    data = FakeData()
    result = runtime.create_sessions(data, ARN, "ab12cd34", 0, 31, 10, workers=2, clock=clock, sleep=clock.sleep)
    assert len(result.sessions) == 31
    assert result.seconds == pytest.approx(3.0)


def test_a_load_that_is_interrupted_keeps_the_sessions_it_made():
    clock = Clock()

    def sleep(seconds: float) -> None:
        clock.sleep(seconds)
        if len(clock.slept) == 12:
            raise KeyboardInterrupt

    data = FakeData()
    kept = runtime.LoadResult(requested=100)
    with pytest.raises(KeyboardInterrupt):
        runtime.create_sessions(data, ARN, "ab12cd34", 0, 100, 10, workers=2, clock=clock, sleep=sleep, result=kept)
    # What was started exists and is on record; what was not started was not created.
    assert kept.interrupted is True and 0 < len(kept.sessions) < 100
    assert sorted(s.id for s in kept.sessions) == sorted(data.boots)
    assert runtime.manifest(ARN, "ab12cd34", 10, 900, kept, None)["summary"]["interrupted"] is True


# --- whether the portal can find the sessions --------------------------------------------


def test_a_session_whose_log_stream_is_listed_is_found_and_one_without_is_not():
    clock = Clock()
    session = runtime.session_id("ab12cd34", 0)
    # The log group does not exist before the first output; then the stream appears.
    logs = FakeLogs(listed_from_call=4, group_missing_for=2)
    assert runtime.stream_seconds(logs, RUNTIME_ID, session, clock=clock, sleep=clock.sleep) == pytest.approx(15.0)
    assert logs.asked[0] == (f"/aws/bedrock-agentcore/runtimes/{RUNTIME_ID}-DEFAULT", f"runtime-logs-{session}")
    # Never listed: no figure, after the time allowed.
    never = FakeLogs(listed_from_call=None)
    assert runtime.stream_seconds(never, RUNTIME_ID, session, timeout=30, clock=clock, sleep=clock.sleep) is None
    assert len(never.asked) == 7
    # A stream of another session whose id only begins the same is not this session's.
    other = FakeLogs(name=f"runtime-logs-{session}9")
    assert runtime.stream_seconds(other, RUNTIME_ID, session, timeout=10, clock=clock, sleep=clock.sleep) is None
    # Any other failure is raised: not being allowed to look is not the same as nothing being there.
    with pytest.raises(ServiceError):

        class Denied:
            def describe_log_streams(self, **_arguments):
                raise ServiceError("AccessDeniedException")

        runtime.stream_seconds(Denied(), RUNTIME_ID, session, clock=clock, sleep=clock.sleep)


def test_up_refuses_a_runtime_whose_first_session_leaves_no_log_stream():
    clock = Clock()
    with pytest.raises(runtime.Refusal, match="log stream was not listed"):
        runtime.first_session(FakeData(), FakeLogs(listed_from_call=None), STATE, clock=clock, sleep=clock.sleep)
    with pytest.raises(runtime.Refusal, match="did not answer as the validation agent"):
        runtime.first_session(FakeData(fail_all="AccessDeniedException"), FakeLogs(), STATE, clock=clock, sleep=clock.sleep)
    # Twin: a session that answers and writes is accepted, also when its first call was refused.
    data = FakeData()
    assert runtime.first_session(data, FakeLogs(listed_from_call=2), STATE, clock=clock, sleep=clock.sleep) == pytest.approx(5.0)
    assert len(data.calls) == 1 and len(data.calls[0]) == 40

    class SlowStart(FakeData):
        def invoke_agent_runtime(self, **arguments):
            if not self.calls:
                self.calls.append(arguments["runtimeSessionId"])
                raise ServiceError("RuntimeClientError")
            return super().invoke_agent_runtime(**arguments)

    assert runtime.first_session(SlowStart(), FakeLogs(), STATE, clock=clock, sleep=clock.sleep) == 0


def _arguments(**changes) -> argparse.Namespace:
    return argparse.Namespace(**{"sessions": 120, "rate": 15.0, "measure_reap": False, "reap_seconds": 120, "already_live": 0, **changes})


def test_a_load_stops_after_its_pilot_when_the_portal_could_not_find_its_sessions():
    clock, data = Clock(), FakeData()
    result, pilot, lines = runtime.LoadResult(requested=120), {}, []
    with pytest.raises(runtime.Refusal, match="log stream was not listed"):
        runtime.load(
            data, FakeLogs(listed_from_call=None), STATE, _arguments(), QUOTAS, 3600, "ab12cd34", result, pilot, lines.append,
            clock=clock, sleep=clock.sleep, wall=clock,
        )
    # The pilot exists and is on record; nothing was created after it.
    assert len(data.calls) == runtime.PILOT_SESSIONS == len(result.sessions)
    assert pilot["created"] == runtime.PILOT_SESSIONS and pilot["log_stream_listed_after_seconds"] is None


def test_a_load_whose_sessions_the_portal_can_find_creates_them_all():
    clock, data = Clock(), FakeData()
    result, pilot, lines = runtime.LoadResult(requested=120), {}, []
    rate = runtime.load(
        data, FakeLogs(), STATE, _arguments(), QUOTAS, 3600, "ab12cd34", result, pilot, lines.append,
        clock=clock, sleep=clock.sleep, wall=clock,
    )
    assert rate == 15.0 and len(result.sessions) == 120 and not result.failures
    assert sorted(s.id for s in result.sessions) == [runtime.session_id("ab12cd34", n) for n in range(120)]
    # The pilot goes at 5 a second, the rest at the rate asked for; both are in the load's time.
    assert result.seconds == pytest.approx(49 / 5 + 69 / 15)
    assert pilot["log_stream_listed_after_seconds"] == 0 and any(line.startswith("pilot") for line in lines)


def test_with_a_measured_reclaim_time_the_rate_is_the_highest_that_fits():
    clock, result, pilot = Clock(), runtime.LoadResult(requested=3000), {}

    class NeverReclaimed(FakeData):
        """Sessions that are still there two minutes after their idle timeout."""

        def stop_runtime_session(self, runtimeSessionId, agentRuntimeArn):  # noqa: N803
            return {}

    data = NeverReclaimed()
    rate = runtime.load(
        data, FakeLogs(), STATE, _arguments(sessions=3000, measure_reap=True), QUOTAS, 60, "ab12cd34", result, pilot, lambda _line: None,
        clock=clock, sleep=clock.sleep, wall=clock,
    )
    # Not reclaimed within 120 s: planned with 180 s. 15 x 240 = 3,600 is too many; 9 x 240 = 2,160 fits.
    assert rate == 9 and pilot["reap"]["reclaimed_within_seconds"] is None
    # The pilot sessions were used up by the measurement: the load holds 3,000 others.
    assert len(result.sessions) == 3000 and result.sessions[0].id == runtime.session_id("ab12cd34", runtime.PILOT_SESSIONS)

    # Twin: sessions that are gone as soon as they are idle keep the rate that was asked for.
    clock, result, pilot = Clock(), runtime.LoadResult(requested=300), {}

    class GoneAtOnce(FakeData):
        def stop_runtime_session(self, runtimeSessionId, agentRuntimeArn):  # noqa: N803
            raise ServiceError("ResourceNotFoundException")

    rate = runtime.load(
        GoneAtOnce(), FakeLogs(), STATE, _arguments(sessions=300, measure_reap=True), QUOTAS, 60, "ab12cd34", result, pilot, lambda _line: None,
        clock=clock, sleep=clock.sleep, wall=clock,
    )
    assert rate == 15.0 and pilot["reap"]["reclaimed_within_seconds"] == 0 and len(result.sessions) == 300


# --- the probe ---------------------------------------------------------------------------


def test_a_probe_tells_live_sessions_from_stopped_ones():
    data = FakeData()
    document = runtime.manifest(ARN, "ab12cd34", 15, 3600, _load(data, count=30), None)
    alive = runtime.probe(data, document, 10)
    assert alive == {"sampled": 10, "same_boot": 10, "different_boot": 0, "refused": {}}
    # Stop every session: the same ids now reach new processes.
    for entry in document["sessions"]:
        data.stop_runtime_session(runtimeSessionId=entry["id"], agentRuntimeArn=ARN)
    stopped = runtime.probe(data, document, 10)
    assert stopped["same_boot"] == 0 and stopped["different_boot"] == 10
    # While the Runtime is contained an invocation is refused, and the probe says so by code.
    data.fail_all = "AccessDeniedException"
    assert runtime.probe(data, document, 5) == {"sampled": 5, "same_boot": 0, "different_boot": 0, "refused": {"AccessDeniedException": 5}}
    # The sample is never larger than the manifest, and the same seed gives the same sample.
    data.fail_all = None
    assert runtime.probe(data, document, 1000)["sampled"] == 30
    before = len(data.calls)
    runtime.probe(data, document, 7, seed=3)
    first = data.calls[before:]
    runtime.probe(data, document, 7, seed=3)
    assert sorted(first) == sorted(data.calls[before + 7 :]) and len(set(first)) == 7


class SharedBoots(FakeData):
    """A data plane whose sessions do not each answer with an id of their own: there are two ids for all of them.

    As measured on Amazon Bedrock AgentCore on 2026-11-30, where the 2,200
    sessions of one load answered with two `boot` ids between them. A
    session that is started here, the first time or anew after it was
    stopped, answers with one of the two.
    """

    def invoke_agent_runtime(self, agentRuntimeArn, runtimeSessionId, payload, contentType):  # noqa: N803
        with self.lock:
            self.calls.append(runtimeSessionId)
            if self.fail_all:
                raise ServiceError(self.fail_all)
            if runtimeSessionId not in self.boots:
                self.count += 1
                self.boots[runtimeSessionId] = f"boot-{self.count % 2}"
            return {"statusCode": 200, "response": Body({"agent": "portal-validation", "boot": self.boots[runtimeSessionId]})}


def test_a_boot_id_that_sessions_share_does_not_tell_a_stopped_session_from_one_that_was_kept():
    data = SharedBoots()
    document = runtime.manifest(ARN, "ab12cd34", 15, 3600, _load(data, count=30), None)
    assert document["summary"]["distinct_boots"] == 2
    assert runtime.boot_ids(document) == {"sessions": 30, "distinct_boots": 2, "one_for_each_session": False}
    # Every session is stopped, and yet sessions of the sample answer with the id they had before:
    # the id is the same for half of all sessions, so a session that is started anew can be given it again.
    for entry in document["sessions"]:
        data.stop_runtime_session(runtimeSessionId=entry["id"], agentRuntimeArn=ARN)
    stopped = runtime.probe(data, document, 30)
    assert stopped["same_boot"] > 0 and stopped["same_boot"] + stopped["different_boot"] == 30 and not stopped["refused"], stopped
    # Twin: where every session answers with an id of its own, none that was stopped answers with it again.
    data = FakeData()
    document = runtime.manifest(ARN, "ab12cd34", 15, 3600, _load(data, count=30), None)
    assert runtime.boot_ids(document) == {"sessions": 30, "distinct_boots": 30, "one_for_each_session": True}
    for entry in document["sessions"]:
        data.stop_runtime_session(runtimeSessionId=entry["id"], agentRuntimeArn=ARN)
    assert runtime.probe(data, document, 30)["same_boot"] == 0
    # A manifest that holds no session says nothing about its ids.
    assert runtime.boot_ids({**document, "sessions": []}) == {"sessions": 0, "distinct_boots": 0, "one_for_each_session": False}


def test_the_reclaim_time_is_the_first_delay_at_which_every_session_had_ended():
    clock = Clock()
    data = FakeData()
    pilot = runtime.create_sessions(data, ARN, "ab12cd34", 0, 10, 1000, workers=1, clock=clock, sleep=lambda _s: None, wall=clock)
    newest = max(s.at for s in pilot.sessions)

    class Reaping(FakeData):
        """Sessions end by themselves 20 seconds after the idle timeout."""

        def stop_runtime_session(self, runtimeSessionId, agentRuntimeArn):  # noqa: N803
            if clock.now >= newest + 60 + 20:
                raise ServiceError("ResourceNotFoundException")

    measured = runtime.measure_reap(Reaping(), ARN, pilot.sessions, 60, clock=clock, sleep=clock.sleep, wall=clock)
    assert measured["reclaimed_within_seconds"] == 30
    assert measured["ended_after_idle_plus_seconds"] == {0: "0/2", 15: "0/2", 30: "2/2", 60: "2/2", 120: "2/2"}

    class Never(FakeData):
        def stop_runtime_session(self, runtimeSessionId, agentRuntimeArn):  # noqa: N803
            return {}

    # Twin: sessions that never end by themselves give no figure, not a guessed one.
    assert runtime.measure_reap(Never(), ARN, pilot.sessions, 60, clock=clock, sleep=clock.sleep, wall=clock)["reclaimed_within_seconds"] is None


# --- lifecycle and the command line ------------------------------------------------------


@pytest.mark.parametrize("idle,longest", [(None, None), (30, None), (None, 30000), (3600, 600)])
def test_a_lifecycle_outside_the_services_range_is_refused(idle, longest):
    with pytest.raises(runtime.Refusal):
        runtime.lifecycle_configuration(idle, longest)


def test_a_lifecycle_inside_the_range_is_passed_as_the_service_names_it():
    assert runtime.lifecycle_configuration(60, None) == {"idleRuntimeSessionTimeout": 60}
    assert runtime.lifecycle_configuration(3600, 28800) == {"idleRuntimeSessionTimeout": 3600, "maxLifetime": 28800}


def test_setting_the_lifecycle_passes_everything_else_back_unchanged():
    current = {
        "status": "READY",
        "agentRuntimeArtifact": {"codeConfiguration": {"entryPoint": ["main.py"]}},
        "roleArn": "arn:aws:iam::111111111111:role/x",
        "networkConfiguration": {"networkMode": "PUBLIC"},
        "protocolConfiguration": {"serverProtocol": "HTTP"},
        "lifecycleConfiguration": {"idleRuntimeSessionTimeout": 900, "maxLifetime": 28800},
        "description": "Validation Runtime",
        "requestHeaderConfiguration": {"requestHeaderAllowlist": ["X-Example"]},
    }

    class Control:
        def __init__(self):
            self.updates: list[dict] = []

        def get_agent_runtime(self, agentRuntimeId):  # noqa: N803
            return current

        def update_agent_runtime(self, **arguments):
            self.updates.append(arguments)

    control = Control()
    runtime.set_lifecycle(control, {"id": "the-id"}, {"idleRuntimeSessionTimeout": 60}, lambda _line: None)
    (update,) = control.updates
    assert update["lifecycleConfiguration"] == {"idleRuntimeSessionTimeout": 60, "maxLifetime": 28800}
    for kept in ("agentRuntimeArtifact", "roleArn", "networkConfiguration", "protocolConfiguration", "description", "requestHeaderConfiguration"):
        assert update[kept] == current[kept]
    assert "status" not in update and "environmentVariables" not in update


def test_the_command_line_refuses_an_account_id_that_is_not_one(capsys):
    with pytest.raises(SystemExit):
        runtime.main(["up", "--expected-account", "nonprod", "--region", REGION, "--suffix", "scale"])
    assert "12-digit" in capsys.readouterr().err


def test_error_codes_are_read_from_the_service_answer_or_the_exception_type():
    assert runtime.error_code(ServiceError("ThrottlingException")) == "ThrottlingException"
    assert runtime.error_code(ValueError("x")) == "ValueError"


# --- the command line, against an account that is not there ------------------------------


class FakeControl:
    """The Runtime's control plane, as far as the commands use it. Records what would change something."""

    def __init__(self, tags: dict | None = None, idle: int = 3600):
        self.tags = {"portal-containment-test": "allowed"} if tags is None else tags
        self.idle = idle
        self.changes: list[str] = []

    def list_tags_for_resource(self, resourceArn):  # noqa: N803
        return {"tags": self.tags}

    def get_agent_runtime(self, agentRuntimeId):  # noqa: N803
        return {
            "status": "READY",
            "agentRuntimeArtifact": {"codeConfiguration": {"entryPoint": ["main.py"]}},
            "roleArn": f"arn:aws:iam::{ACCOUNT}:role/x",
            "networkConfiguration": {"networkMode": "PUBLIC"},
            "lifecycleConfiguration": {"idleRuntimeSessionTimeout": self.idle, "maxLifetime": 28800},
        }

    def update_agent_runtime(self, **arguments):
        self.changes.append("update_agent_runtime")
        self.idle = arguments["lifecycleConfiguration"]["idleRuntimeSessionTimeout"]

    def create_agent_runtime(self, **_arguments):
        self.changes.append("create_agent_runtime")
        raise AssertionError("not expected in these tests")

    def delete_agent_runtime(self, **_arguments):
        self.changes.append("delete_agent_runtime")
        raise AssertionError("not expected in these tests")


class Unused:
    """A client no command of these tests may call."""

    def __init__(self, name: str):
        self.name = name

    def __getattr__(self, operation):
        raise AssertionError(f"{self.name}.{operation} was called")


@pytest.fixture
def account(monkeypatch, tmp_path):
    """A stand-in for the SDK: one account with one validation Runtime, and a state file for it."""
    import types

    class ServiceQuotas:
        def get_service_quota(self, ServiceCode, QuotaCode):  # noqa: N803
            return {
                "Quota": {
                    "Value": {
                        runtime.QUOTA_ACTIVE_SESSIONS: 2500.0,
                        runtime.QUOTA_SESSION_CREATION_RATE: 25.0,
                        runtime.QUOTA_DATA_PLANE_RATE: 1000.0,
                    }[QuotaCode]
                }
            }

    class Sts:
        def __init__(self, held: str):
            self.held = held

        def get_caller_identity(self):
            return {"Account": self.held, "Arn": f"arn:aws:iam::{self.held}:user/validation"}

    world = types.SimpleNamespace(
        control=FakeControl(), data=FakeData(), logs=FakeLogs(), held=ACCOUNT, state=tmp_path / "state.json", configs={}
    )
    world.state.write_text(json.dumps(STATE))

    class Session:
        def __init__(self, region_name):
            assert region_name == REGION

        def client(self, name, **arguments):
            world.configs[name] = arguments.get("config")
            clients = {
                "sts": Sts(world.held),
                "bedrock-agentcore-control": world.control,
                "bedrock-agentcore": world.data,
                "logs": world.logs,
                "service-quotas": ServiceQuotas(),
            }
            return clients.get(name) or Unused(name)

        def resource(self, name):
            return Unused(name)

    monkeypatch.setitem(sys.modules, "boto3", types.SimpleNamespace(Session=Session))
    monkeypatch.setitem(sys.modules, "botocore", types.ModuleType("botocore"))
    monkeypatch.setitem(sys.modules, "botocore.config", types.SimpleNamespace(Config=lambda **arguments: arguments))
    world.common = ["--expected-account", ACCOUNT, "--region", REGION, "--state", str(world.state)]
    return world


def test_without_execute_every_command_prints_its_plan_and_changes_nothing(account, tmp_path, capsys):
    manifest = tmp_path / "live.json"
    assert runtime.main(["load", "--sessions", "2200", "--rate", "15", "--manifest", str(manifest), *account.common]) == 0
    plan = capsys.readouterr().out
    assert "2200 sessions at 15/s" in plan and "about 2200 active at once" in plan and "dry run: no session was created" in plan
    assert runtime.main(["lifecycle", "--idle", "60", *account.common]) == 0
    assert runtime.main(["down", *account.common]) == 0
    assert "dry run: nothing was changed" in capsys.readouterr().out
    fresh = tmp_path / "fresh.json"
    assert runtime.main(["up", "--suffix", "scale", "--expected-account", ACCOUNT, "--region", REGION, "--state", str(fresh)]) == 0
    assert "create Runtime  agenticai_portal_validation_scale" in capsys.readouterr().out
    # Nothing was invoked, updated, created or deleted, no manifest and no state file were written.
    assert account.data.calls == [] and account.control.changes == []
    assert not manifest.exists() and not fresh.exists() and account.state.exists()


def test_the_command_line_refuses_what_it_must_not_touch(account, tmp_path, capsys):
    load = ["load", "--sessions", "100", "--rate", "15", "--manifest", str(tmp_path / "m.json"), "--execute"]
    # A Runtime without the tag.
    account.control.tags = {"tenant-id": "ws1"}
    assert runtime.main([*load, *account.common]) == 2
    assert "is not tagged portal-containment-test=allowed" in capsys.readouterr().err
    account.control.tags = {"portal-containment-test": "allowed"}
    # Credentials of another account.
    account.held = "222222222222"
    assert runtime.main([*load, *account.common]) == 2
    assert "credentials belong to ...2222" in capsys.readouterr().err
    account.held = ACCOUNT
    # A plan above the quotas, and a manifest that exists.
    assert runtime.main(["load", "--sessions", "2400", "--rate", "15", "--manifest", str(tmp_path / "m.json"), "--execute", *account.common]) == 2
    assert "active session quota" in capsys.readouterr().err
    (tmp_path / "kept.json").write_text("{}")
    assert runtime.main(["load", "--sessions", "100", "--rate", "15", "--manifest", str(tmp_path / "kept.json"), "--execute", *account.common]) == 2
    assert "never overwritten" in capsys.readouterr().err and (tmp_path / "kept.json").read_text() == "{}"
    # A state file that names a bucket the script did not make: `down` deletes by name.
    account.state.write_text(json.dumps({**STATE, "bucket": "somebody-elses-bucket"}))
    assert runtime.main(["down", "--execute", *account.common]) == 2
    assert "did not make" in capsys.readouterr().err
    # The reclaim time is measured by waiting for the idle timeout: refused on a Runtime with a long one.
    account.state.write_text(json.dumps(STATE))
    assert runtime.main(["load", "--sessions", "100", "--rate", "15", "--manifest", str(tmp_path / "m.json"), "--measure-reap", *account.common]) == 2
    assert "--measure-reap waits for the idle timeout" in capsys.readouterr().err
    assert account.data.calls == [] and account.control.changes == [] and not (tmp_path / "m.json").exists()


def test_with_execute_a_load_creates_its_sessions_and_writes_the_manifest(account, tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(runtime, "PILOT_RATE", 1000.0)
    monkeypatch.setattr(runtime, "MAX_SHARE_OF_CREATION_RATE", 100.0)  # the pacing itself is tested above
    manifest = tmp_path / "live.json"
    assert runtime.main(["load", "--sessions", "80", "--rate", "1000", "--manifest", str(manifest), "--execute", *account.common]) == 0
    document = runtime.read_manifest(manifest)
    assert document["runtime_arn"] == ARN and document["idle_seconds"] == 3600 and len(document["sessions"]) == 80
    assert document["summary"]["created"] == 80 and document["pilot"]["created"] == runtime.PILOT_SESSIONS
    assert sorted(account.data.calls) == sorted(entry["id"] for entry in document["sessions"])
    # The probe reads the same manifest and finds every session where it was. It says whether the id tells them apart.
    assert runtime.main(["probe", "--manifest", str(manifest), "--sample", "20", "--execute", *account.common]) == 0
    said = capsys.readouterr().out
    assert '"same_boot": 20' in said and '"distinct_boots": 80' in said and '"one_for_each_session": true' in said
    assert "share boot ids" not in said
    # A load that could not create everything says so by its exit code, and still writes what exists.
    account.data.fail_all = "InternalServerException"
    partial = tmp_path / "partial.json"
    assert runtime.main(["load", "--sessions", "80", "--rate", "1000", "--manifest", str(partial), "--execute", *account.common]) == 2
    assert runtime.read_manifest(partial)["sessions"] == [] and "the pilot did not create all its sessions" in capsys.readouterr().err


def test_lifecycle_with_execute_updates_the_runtime(account, capsys):
    assert runtime.main(["lifecycle", "--idle", "60", "--execute", *account.common]) == 0
    assert account.control.changes == ["update_agent_runtime"] and account.control.idle == 60


# --- up and down, against an account that is not there -----------------------------------


class Recorder:
    """A client that records every call and answers with what the test gave it."""

    def __init__(self, calls: list, name: str, answers: dict | None = None):
        self._calls, self._name, self._answers = calls, name, answers or {}

    def __getattr__(self, operation):
        def call(**arguments):
            self._calls.append((f"{self._name}.{operation}", arguments))
            answer = self._answers.get(operation, {})
            if isinstance(answer, Exception):
                raise answer
            return answer(**arguments) if callable(answer) else answer

        return call


class Infrastructure:
    """One account as `up` and `down` see it."""

    def __init__(self, status: str = "READY"):
        self.calls: list = []
        self.deleted_log_groups: list[str] = []
        self.bucket_emptied = self.bucket_deleted = False
        self.runtime_exists = True
        world = self

        class Logs:
            def describe_log_streams(self, logGroupName, logStreamNamePrefix, limit):  # noqa: N803
                return {"logStreams": [{"logStreamName": logStreamNamePrefix}]}

            def get_paginator(self, name):
                assert name == "describe_log_groups"
                groups = [f"/aws/bedrock-agentcore/runtimes/{RUNTIME_ID}-DEFAULT", f"/aws/bedrock-agentcore/runtimes/{RUNTIME_ID}-canary"]
                # A Runtime whose id only begins the same as this one's. Its log group is not this Runtime's.
                groups.append(f"/aws/bedrock-agentcore/runtimes/{RUNTIME_ID}x-DEFAULT")

                class Pages:
                    def paginate(self, logGroupNamePrefix):  # noqa: N803
                        return [{"logGroups": [{"logGroupName": group} for group in groups if group.startswith(logGroupNamePrefix)]}]

                return Pages()

            def delete_log_group(self, logGroupName):  # noqa: N803
                world.deleted_log_groups.append(logGroupName)

        def gone_or_there(**_arguments):
            if not world.runtime_exists:
                raise ServiceError("ResourceNotFoundException")
            return {"status": status, "failureReason": "the code could not be started" if status != "READY" else ""}

        def delete_runtime(**_arguments):
            world.runtime_exists = False
            return {}

        self.clients = {
            # Nothing of these names exists yet: the look `up` takes first finds neither.
            "s3": Recorder(self.calls, "s3", {"head_bucket": ServiceError("404")}),
            "iam": Recorder(self.calls, "iam", {"get_role": ServiceError("NoSuchEntity")}),
            "bedrock-agentcore-control": Recorder(
                self.calls,
                "control",
                {
                    "create_agent_runtime": {"agentRuntimeId": RUNTIME_ID, "agentRuntimeArn": ARN},
                    "get_agent_runtime": gone_or_there,
                    "delete_agent_runtime": delete_runtime,
                },
            ),
            "bedrock-agentcore": FakeData(),
            "logs": Logs(),
        }

    def client(self, name):
        return self.clients[name]

    def resource(self, name):
        assert name == "s3"
        world = self

        class Versions:
            def delete(self):
                world.bucket_emptied = True

        class Bucket:
            object_versions = Versions()

            def __init__(self, bucket_name):
                world.calls.append(("s3.Bucket", {"name": bucket_name}))

            def delete(self):
                assert world.bucket_emptied, "a bucket is emptied before it is deleted"
                world.bucket_deleted = True

        return type("S3", (), {"Bucket": Bucket})()


def _up(infrastructure, tmp_path, **changes):
    made = runtime.names("scale", ACCOUNT, REGION)
    arguments = argparse.Namespace(**{"tenant_id": "ws2", "environment": "nonprod", "idle": None, "max": None, **changes})
    lines: list[str] = []
    state = tmp_path / "state.json"
    runtime.up(infrastructure, state, made, ACCOUNT, REGION, "aws", arguments, lines.append)
    return state, lines


def test_up_creates_a_tagged_runtime_with_a_role_and_a_bucket_of_its_own(tmp_path):
    infrastructure = Infrastructure()
    state, lines = _up(infrastructure, tmp_path, idle=3600)
    calls = dict(infrastructure.calls)
    # It looks first, and creates only what is not there.
    assert [name for name, _ in infrastructure.calls][:8] == [
        "s3.head_bucket", "iam.get_role",
        "s3.create_bucket", "s3.put_public_access_block", "s3.put_object", "iam.create_role", "iam.put_role_policy", "control.create_agent_runtime",
    ]
    assert calls["s3.head_bucket"] == {"Bucket": STATE["bucket"]} and calls["iam.get_role"] == {"RoleName": STATE["role"]}
    assert calls["s3.create_bucket"] == {"Bucket": STATE["bucket"], "CreateBucketConfiguration": {"LocationConstraint": REGION}}
    assert set(calls["s3.put_public_access_block"]["PublicAccessBlockConfiguration"].values()) == {True}
    assert json.loads(calls["iam.create_role"]["AssumeRolePolicyDocument"]) == runtime.trust_policy("aws", ACCOUNT, REGION)
    assert json.loads(calls["iam.put_role_policy"]["PolicyDocument"]) == runtime.execution_policy("aws", ACCOUNT, REGION, STATE["bucket"], STATE["name"])
    created = calls["control.create_agent_runtime"]
    assert created["agentRuntimeName"] == STATE["name"] and created["roleArn"] == f"arn:aws:iam::{ACCOUNT}:role/{STATE['role']}"
    # The tag every live module and every later command asks for, and the tenant the portal reads.
    assert created["tags"]["portal-containment-test"] == "allowed" and created["tags"]["tenant-id"] == "ws2"
    assert created["lifecycleConfiguration"] == {"idleRuntimeSessionTimeout": 3600}
    assert created["agentRuntimeArtifact"]["codeConfiguration"]["code"]["s3"] == {"bucket": STATE["bucket"], "prefix": "code.zip"}
    # The state file is what `down` goes by, and what `owned` accepts.
    assert json.loads(state.read_text()) == RECORDED and runtime.owned(json.loads(state.read_text()), ACCOUNT, REGION)
    # One session was started and its log stream was looked for.
    assert len(infrastructure.clients["bedrock-agentcore"].calls) == 1 and "log stream was listed" in lines[-1]


def test_up_that_does_not_reach_ready_is_refused_and_leaves_the_state_for_down(tmp_path):
    infrastructure = Infrastructure(status="CREATE_FAILED")
    with pytest.raises(runtime.Refusal, match="did not become READY"):
        _up(infrastructure, tmp_path)
    # What was made is on record, so that `down` can remove it. No session was started.
    assert json.loads((tmp_path / "state.json").read_text()) == RECORDED
    assert infrastructure.clients["bedrock-agentcore"].calls == []


def test_down_deletes_what_the_state_names_and_only_this_runtimes_log_groups(tmp_path):
    infrastructure = Infrastructure()
    state = tmp_path / "state.json"
    state.write_text(json.dumps(STATE))
    lines: list[str] = []
    runtime.down(infrastructure, dict(STATE), state, lines.append)
    calls = dict(infrastructure.calls)
    assert calls["control.delete_agent_runtime"] == {"agentRuntimeId": RUNTIME_ID}
    assert calls["iam.delete_role_policy"] == {"RoleName": STATE["role"], "PolicyName": "runtime"} and calls["iam.delete_role"] == {"RoleName": STATE["role"]}
    assert calls["s3.Bucket"] == {"name": STATE["bucket"]} and infrastructure.bucket_deleted
    # Both endpoints' log groups of this Runtime, and not the group of a Runtime whose id begins the same.
    assert infrastructure.deleted_log_groups == [
        f"/aws/bedrock-agentcore/runtimes/{RUNTIME_ID}-DEFAULT",
        f"/aws/bedrock-agentcore/runtimes/{RUNTIME_ID}-canary",
    ]
    assert not state.exists() and lines[-1] == "state file removed"


def test_down_goes_on_past_what_is_already_gone_and_stops_at_what_it_may_not_do(tmp_path):
    state = tmp_path / "state.json"
    state.write_text(json.dumps(STATE))
    infrastructure = Infrastructure()
    infrastructure.runtime_exists = False
    infrastructure.clients["bedrock-agentcore-control"]._answers["delete_agent_runtime"] = ServiceError("ResourceNotFoundException")
    infrastructure.clients["iam"]._answers.update({"delete_role_policy": ServiceError("NoSuchEntity"), "delete_role": ServiceError("NoSuchEntity")})
    lines: list[str] = []
    runtime.down(infrastructure, dict(STATE), state, lines.append)
    assert "runtime: already absent" in lines and "role: already absent" in lines and not state.exists()
    # Twin: a refusal that is not "already gone" stops the command and keeps the state file.
    state.write_text(json.dumps(STATE))
    denied = Infrastructure()
    denied.clients["iam"]._answers["delete_role"] = ServiceError("AccessDenied")
    with pytest.raises(ServiceError):
        runtime.down(denied, dict(STATE), state, lines.append)
    assert state.exists() and not denied.bucket_deleted


# --- what `up` finds in place, and what `down` leaves ----------------------------------------


@pytest.mark.parametrize("there", ["bucket", "role", "both"])
def test_up_refuses_a_bucket_or_a_role_that_exists_already_before_it_writes_its_state_file(tmp_path, there):
    # The first Runtime of this suffix runs on them. On record in a second state file, `down` would delete them.
    infrastructure = Infrastructure()
    if there in ("bucket", "both"):
        infrastructure.clients["s3"]._answers["head_bucket"] = {}
    if there in ("role", "both"):
        infrastructure.clients["iam"]._answers["get_role"] = {"Role": {"RoleName": STATE["role"]}}
    with pytest.raises(runtime.Refusal, match="exist already"):
        _up(infrastructure, tmp_path)
    assert not (tmp_path / "state.json").exists(), "a state file would make `down` delete what another Runtime runs on"
    assert {name for name, _ in infrastructure.calls} <= {"s3.head_bucket", "iam.get_role"}, "nothing was created"


def test_up_refuses_when_it_cannot_tell_whether_the_bucket_exists(tmp_path):
    infrastructure = Infrastructure()
    infrastructure.clients["s3"]._answers["head_bucket"] = ServiceError("403")
    with pytest.raises(runtime.Refusal, match="could not be looked up"):
        _up(infrastructure, tmp_path)
    assert not (tmp_path / "state.json").exists() and [name for name, _ in infrastructure.calls] == ["s3.head_bucket"]
    # Any other failure of the look is raised as it is.
    infrastructure.clients["s3"]._answers["head_bucket"] = ServiceError("InternalError")
    with pytest.raises(ServiceError):
        _up(infrastructure, tmp_path)


def test_a_role_that_somebody_made_meanwhile_is_not_this_runs_and_down_leaves_it(tmp_path):
    # The look found nothing, and the create says that the role is there: made in between, by somebody else.
    infrastructure = Infrastructure()
    infrastructure.clients["iam"]._answers["create_role"] = ServiceError("EntityAlreadyExists")
    with pytest.raises(runtime.Refusal, match="made by somebody else meanwhile"):
        _up(infrastructure, tmp_path)
    state = json.loads((tmp_path / "state.json").read_text())
    assert state["kept"] == ["role"] and "id" not in state and runtime.owned(state, ACCOUNT, REGION)
    lines: list[str] = []
    runtime.down(infrastructure, state, tmp_path / "state.json", lines.append)
    names = [name for name, _ in infrastructure.calls]
    assert "iam.delete_role" not in names and "iam.delete_role_policy" not in names
    assert infrastructure.bucket_deleted and "role: left in place (it was not made by this state file's `up`)" in lines
    assert not (tmp_path / "state.json").exists()
    # The same for the bucket: nothing of this run exists then, and no state file is left to delete by.
    other = Infrastructure()
    other.clients["s3"]._answers["create_bucket"] = ServiceError("BucketAlreadyOwnedByYou")
    with pytest.raises(runtime.Refusal, match="made by somebody else meanwhile"):
        _up(other, tmp_path)
    assert not (tmp_path / "state.json").exists() and [name for name, _ in other.calls][-1] == "s3.create_bucket"


class ListedRuntimes:
    """The control plane as `down` asks it for a Runtime that `up` could not put on record."""

    def __init__(self, runtimes: dict[str, tuple[str, str]], tags: dict | None = None):
        self.runtimes = runtimes  # id -> (name, role ARN)
        self.tags = {"portal-containment-test": "allowed"} if tags is None else tags
        self.deleted: list[str] = []

    def get_paginator(self, name):
        assert name == "list_agent_runtimes"
        summaries = [
            {"agentRuntimeId": runtime_id, "agentRuntimeName": named, "agentRuntimeArn": f"arn:aws:bedrock-agentcore:{REGION}:{ACCOUNT}:runtime/{runtime_id}"}
            for runtime_id, (named, _role) in self.runtimes.items()
        ]
        # In two pages: the one that is looked for is not on the first.
        return type("Pages", (), {"paginate": lambda _self: [{"agentRuntimes": summaries[:1]}, {"agentRuntimes": summaries[1:]}]})()

    def get_agent_runtime(self, agentRuntimeId):  # noqa: N803
        if agentRuntimeId not in self.runtimes:
            raise ServiceError("ResourceNotFoundException")
        return {"roleArn": self.runtimes[agentRuntimeId][1], "status": "READY"}

    def list_tags_for_resource(self, resourceArn):  # noqa: N803
        return {"tags": self.tags}

    def delete_agent_runtime(self, agentRuntimeId):  # noqa: N803
        self.deleted.append(agentRuntimeId)
        del self.runtimes[agentRuntimeId]


def test_a_runtime_that_up_asked_for_and_could_not_put_on_record_is_found_by_down(tmp_path):
    # `up` is ended between the service's answer and its own note of the Runtime's id.
    infrastructure = Infrastructure()

    def killed_after_the_answer(**_arguments):
        raise KeyboardInterrupt

    infrastructure.clients["bedrock-agentcore-control"]._answers["create_agent_runtime"] = killed_after_the_answer
    with pytest.raises(KeyboardInterrupt):
        _up(infrastructure, tmp_path)
    state = json.loads((tmp_path / "state.json").read_text())
    assert state["runtime_requested"] is True and "id" not in state and "arn" not in state
    # The account holds that Runtime, one of another name, and one of the same name that somebody else made on another role.
    ours = f"arn:aws:iam::{ACCOUNT}:role/{STATE['role']}"
    control = ListedRuntimes(
        {
            "customer_support_agent-ZyXwVu9876": ("customer_support_agent", f"arn:aws:iam::{ACCOUNT}:role/customer-support"),
            "agenticai_portal_validation_scale-Other00001": (STATE["name"], f"arn:aws:iam::{ACCOUNT}:role/somebody-elses"),
            RUNTIME_ID: (STATE["name"], ours),
        }
    )
    assert runtime.unrecorded_runtime(control, state) == {"id": RUNTIME_ID, "arn": ARN}
    # Twin: without it, none is taken for it. The Runtime of the same name on another role is somebody else's.
    del control.runtimes[RUNTIME_ID]
    assert runtime.unrecorded_runtime(control, state) is None


def test_down_puts_the_runtime_a_killed_up_left_on_record_and_asks_for_its_tag_like_any_other(account, capsys):
    control = ListedRuntimes(
        {
            "agenticai_portal_validation_scale-Other00001": (STATE["name"], f"arn:aws:iam::{ACCOUNT}:role/somebody-elses"),
            RUNTIME_ID: (STATE["name"], f"arn:aws:iam::{ACCOUNT}:role/{STATE['role']}"),
        }
    )
    account.control = control
    account.state.write_text(json.dumps({k: v for k, v in RECORDED.items() if k not in ("id", "arn")}))
    # Without --execute it is found and shown in the plan. Nothing is deleted, and the state file is as it was.
    before = account.state.read_text()
    assert runtime.main(["down", *account.common]) == 0
    out = capsys.readouterr().out
    assert "found           the Runtime `up` had asked for and not put on record" in out and f"runtime/{RUNTIME_ID}" in out
    assert f"delete Runtime  arn:aws:bedrock-agentcore:{REGION}:<account>:runtime/{RUNTIME_ID}" in out
    assert account.state.read_text() == before and control.deleted == []
    # Twin: a state file that never asked for a Runtime looks for none.
    account.state.write_text(json.dumps({k: v for k, v in STATE.items() if k not in ("id", "arn")}))
    assert runtime.main(["down", *account.common]) == 0
    assert "found   " not in capsys.readouterr().out and "id" not in json.loads(account.state.read_text())
    # And a Runtime of that name without the validation tag is refused, as any other.
    control.tags = {"tenant-id": "ws1"}
    account.state.write_text(json.dumps({k: v for k, v in RECORDED.items() if k not in ("id", "arn")}))
    assert runtime.main(["down", "--execute", *account.common]) == 2
    assert "is not tagged portal-containment-test=allowed" in capsys.readouterr().err and control.deleted == []


def test_down_tries_again_when_a_call_fails_for_a_reason_that_can_pass(tmp_path):
    state = tmp_path / "state.json"
    state.write_text(json.dumps(STATE))
    infrastructure = Infrastructure()
    answers = [ServiceError("EndpointConnectionError"), ServiceError("ThrottlingException"), {}]

    def delete_role(**_arguments):
        answer = answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer

    infrastructure.clients["iam"]._answers["delete_role"] = delete_role
    lines, pauses = [], []
    runtime.down(infrastructure, dict(STATE), state, lines.append, sleep=pauses.append)
    assert answers == [] and pauses == [2.0, 4.0] and "role: deleted" in lines and not state.exists()
    assert "role: EndpointConnectionError; trying again for up to 5 minutes" in lines
    # Twin: test_down_goes_on_past_what_is_already_gone_and_stops_at_what_it_may_not_do. A refusal is not tried again.


# --- a load that stops at the quota, and the release ------------------------------------------


def _fast(monkeypatch) -> None:
    monkeypatch.setattr(runtime, "PILOT_RATE", 1000.0)
    monkeypatch.setattr(runtime, "MAX_SHARE_OF_CREATION_RATE", 100.0)  # the pacing itself is tested above
    monkeypatch.setattr(runtime, "RELEASE_RATE", 2000.0)
    monkeypatch.setattr(runtime, "FIRST_RETRY_PAUSE", 0.001)
    monkeypatch.setattr(runtime, "LONGEST_RETRY_PAUSE", 0.001)


def test_a_probe_of_sessions_that_share_boot_ids_says_that_its_count_does_not_tell_them_apart(account, tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(runtime, "PILOT_RATE", 1000.0)
    monkeypatch.setattr(runtime, "MAX_SHARE_OF_CREATION_RATE", 100.0)
    account.data = SharedBoots()
    manifest = tmp_path / "live.json"
    assert runtime.main(["load", "--sessions", "80", "--rate", "1000", "--manifest", str(manifest), "--execute", *account.common]) == 0
    assert runtime.read_manifest(manifest)["summary"]["distinct_boots"] == 2
    capsys.readouterr()
    assert runtime.main(["probe", "--manifest", str(manifest), "--sample", "20", "--execute", *account.common]) == 0
    said = capsys.readouterr().out
    assert '"distinct_boots": 2' in said and '"one_for_each_session": false' in said
    assert "the sessions of this manifest share boot ids: `same_boot` does not tell a session that was kept from one that was stopped" in said
    assert ACCOUNT not in said


def _load_command(manifest: Path, sessions: int, *more: str) -> list[str]:
    return ["load", "--sessions", str(sessions), "--rate", "1000", "--manifest", str(manifest), "--execute", *more]


def test_a_load_that_stops_at_the_quota_stops_the_sessions_it_made(account, tmp_path, monkeypatch, capsys):
    _fast(monkeypatch)
    # The account's other Runtimes hold sessions the plan did not count: the quota is reached at session 70.
    account.data = FakeData(quota=70)
    manifest = tmp_path / "live.json"
    assert runtime.main([*_load_command(manifest, 120), *account.common]) == 1
    out = capsys.readouterr().out
    document = runtime.read_manifest(manifest)
    made = [entry["id"] for entry in document["sessions"]]
    assert len(made) == 70 and document["summary"]["stopped_by_quota"] is True
    # Each session the load made got one stop call, and the account holds none of them any more.
    assert sorted(account.data.stops) == made and account.data.boots == {}
    assert "quota           the account is at its active session quota. Stopping the 70 sessions this load made" in out
    assert 'released        {"stopped": 70}' in out
    assert {k: v for k, v in document["released"].items() if k != "at"} == {"stopped": 70}
    # The manifest was written before the release started: the ids were on record first.
    assert out.index("manifest        ") < out.index("quota           ")


def test_a_load_that_completes_stops_nothing(account, tmp_path, monkeypatch, capsys):
    # Twin: the sessions are what the measurement is for.
    _fast(monkeypatch)
    manifest = tmp_path / "live.json"
    assert runtime.main([*_load_command(manifest, 120), *account.common]) == 0
    out = capsys.readouterr().out
    assert account.data.stops == [] and len(account.data.boots) == 120
    assert "released" not in runtime.read_manifest(manifest) and "released" not in out and "quota   " not in out


def test_a_pilot_that_is_refused_at_the_quota_is_on_record_and_released_also_when_the_reclaim_time_was_to_be_measured(
    account, tmp_path, monkeypatch, capsys
):
    _fast(monkeypatch)
    account.control.idle = 60
    account.data = FakeData(quota=30)
    manifest = tmp_path / "earlier.json"
    assert runtime.main([*_load_command(manifest, 400, "--measure-reap"), *account.common]) == 2
    captured = capsys.readouterr()
    assert "the pilot did not create all its sessions" in captured.err
    document = runtime.read_manifest(manifest)
    assert len(document["sessions"]) == 30 and sorted(account.data.stops) == [entry["id"] for entry in document["sessions"]]
    assert account.data.boots == {} and 'released        {"stopped": 30}' in captured.out


def test_release_stops_the_sessions_a_manifest_lists_and_only_with_execute(account, tmp_path, monkeypatch, capsys):
    _fast(monkeypatch)
    manifest = tmp_path / "live.json"
    assert runtime.main([*_load_command(manifest, 80), *account.common]) == 0
    made = [entry["id"] for entry in runtime.read_manifest(manifest)["sessions"]]
    capsys.readouterr()
    release = ["release", "--manifest", str(manifest)]
    assert runtime.main([*release, *account.common]) == 0
    assert "stop sessions   80 of" in (out := capsys.readouterr().out) and "dry run: no session was stopped" in out
    assert account.data.stops == [] and len(account.data.boots) == 80
    # With --execute: every one of them, once. A stop the service asks to repeat is repeated.
    account.data.fail_stop = {made[3]: ["RetryableConflictException"], made[9]: ["ThrottlingException", "ThrottlingException"]}
    assert runtime.main([*release, "--execute", *account.common]) == 0
    assert 'released        {"stopped": 80}' in capsys.readouterr().out
    assert sorted(set(account.data.stops)) == made and len(account.data.stops) == 83 and account.data.boots == {}
    assert runtime.read_manifest(manifest)["released"]["stopped"] == 80
    # Run again, it finds them ended and fails on nothing.
    assert runtime.main([*release, "--execute", *account.common]) == 0
    assert 'released        {"already_ended": 80}' in capsys.readouterr().out
    # A manifest of another Runtime is refused.
    other = tmp_path / "other.json"
    other.write_text(json.dumps({**runtime.read_manifest(manifest), "runtime_arn": ARN + "x"}))
    assert runtime.main(["release", "--manifest", str(other), "--execute", *account.common]) == 2
    assert "another Runtime" in capsys.readouterr().err


def test_a_release_ends_when_a_stop_stays_throttled_and_says_what_is_left(account, tmp_path, monkeypatch, capsys):
    _fast(monkeypatch)
    monkeypatch.setattr(runtime, "RELEASE_WORKERS", 1)
    manifest = tmp_path / "live.json"
    assert runtime.main([*_load_command(manifest, 60), *account.common]) == 0
    made = [entry["id"] for entry in runtime.read_manifest(manifest)["sessions"]]
    account.data.fail_stop = {made[5]: ["ThrottlingException"] * 20}
    capsys.readouterr()
    assert runtime.main(["release", "--manifest", str(manifest), "--execute", *account.common]) == 1
    out = capsys.readouterr().out
    assert 'released        {"ThrottlingException": 1, "not_attempted": 54, "stopped": 5}' in out
    assert "not all of them were stopped. Run it again:" in out and "release --manifest" in out
    assert account.data.stops.count(made[5]) == runtime.MAX_THROTTLE_RETRIES + 1 and len(account.data.boots) == 55


def test_every_stop_of_a_release_takes_a_turn_of_the_pacer_and_a_failure_is_counted_by_its_code(monkeypatch):
    turns = _counting_pacer(monkeypatch)
    data = FakeData()
    made = [created.id for created in _load(data, count=20).sessions]
    turns.clear()
    data.fail_stop = {made[2]: ["ThrottlingException"] * 2, made[4]: ["RetryableConflictException"], made[6]: ["AccessDeniedException"]}
    del data.boots[made[8]]  # ended by itself
    outcome = runtime.release(data, ARN, made, rate=1000, sleep=lambda _seconds: None)
    assert outcome == {"AccessDeniedException": 1, "already_ended": 1, "stopped": 18}
    assert len(data.stops) == 23 and len(turns) == len(data.stops)


def test_the_manifest_is_written_before_the_first_session_and_a_killed_load_is_released_by_it(account, tmp_path, monkeypatch, capsys):
    _fast(monkeypatch)
    manifest, before = tmp_path / "live.json", {}
    load = runtime.load

    def remembering(data, *arguments, **timing):
        # What `kill -9` at this moment would leave on disk, with no session made yet.
        before["document"] = manifest.read_text()
        before["sessions"] = len(data.calls)
        return load(data, *arguments, **timing)

    monkeypatch.setattr(runtime, "load", remembering)
    assert runtime.main([*_load_command(manifest, 80), *account.common]) == 0
    started, ended = json.loads(before["document"]), runtime.read_manifest(manifest)
    assert before["sessions"] == 0 and started["state"] == "started" and started["sessions"] == []
    assert started["planned"] == 80 and started["run"] == ended["run"] and started["runtime_arn"] == ARN
    assert ended["state"] == "ended" and len(ended["sessions"]) == 80
    assert "(written before the first session). If this load is killed:" in capsys.readouterr().out

    # The load was killed outright: its manifest is still the one from before the first session,
    # and 60 of the 80 sessions it planned exist.
    killed = tmp_path / "killed.json"
    killed.write_text(before["document"])
    for entry in ended["sessions"][60:]:
        del account.data.boots[entry["id"]]
    assert runtime.read_manifest(killed)["sessions"] == [], "a manifest without sessions is one, so that a release can read it"
    assert runtime.main(["release", "--manifest", str(killed), *account.common]) == 0
    assert "by their numbers: the load did not finish and listed none" in capsys.readouterr().out
    assert runtime.main(["release", "--manifest", str(killed), "--execute", *account.common]) == 0
    assert 'released        {"already_ended": 20, "stopped": 60}' in capsys.readouterr().out
    assert sorted(account.data.stops) == [entry["id"] for entry in ended["sessions"]] and account.data.boots == {}
    # With the reclaim time measured the pilot's 50 sessions are numbers of their own.
    assert len(runtime.sessions_to_release({"state": "started", "run": "ab12cd34", "planned": 130, "sessions": []})) == 130
    with pytest.raises(runtime.Refusal):
        runtime.sessions_to_release({"state": "started", "run": "ab12cd34", "sessions": []})


def test_the_sdk_retries_nothing_behind_the_pacer_during_a_load_or_a_release(account, tmp_path):
    manifest = tmp_path / "live.json"
    assert runtime.main(["load", "--sessions", "100", "--rate", "15", "--manifest", str(manifest), *account.common]) == 0
    assert account.configs["bedrock-agentcore"]["retries"] == {"total_max_attempts": 1, "mode": "standard"}
    manifest.write_text(json.dumps(runtime.manifest(ARN, "ab12cd34", 15, 3600, runtime.LoadResult(requested=0), None)))
    assert runtime.main(["release", "--manifest", str(manifest), *account.common]) == 0
    assert account.configs["bedrock-agentcore"]["retries"] == {"total_max_attempts": 1, "mode": "standard"}
    # Twin: a probe is not paced and keeps one retry.
    assert runtime.main(["probe", "--manifest", str(manifest), *account.common]) == 0
    assert account.configs["bedrock-agentcore"]["retries"] == {"total_max_attempts": 2, "mode": "standard"}


# --- a state file whose id is not the Runtime of its ARN --------------------------------------


@pytest.mark.parametrize("command", [["down"], ["lifecycle", "--idle", "60"]])
def test_no_command_acts_on_an_id_that_is_not_the_runtime_whose_tag_was_read(account, command, capsys):
    # The ARN of the tagged validation Runtime, and the id of another Runtime of the account.
    account.state.write_text(json.dumps({**STATE, "id": "customer_support_agent-ZyXwVu9876"}))
    assert runtime.main([*command, "--execute", *account.common]) == 2
    assert "do not name one Runtime" in capsys.readouterr().err
    assert account.control.changes == [], "the other Runtime was updated or deleted"
    # And with no ARN at all the tag would not even have been read.
    account.state.write_text(json.dumps({k: v for k, v in {**STATE, "id": "customer_support_agent-ZyXwVu9876"}.items() if k != "arn"}))
    assert runtime.main([*command, "--execute", *account.common]) == 2
    assert account.control.changes == []


# --- ended by a signal ------------------------------------------------------------------------


@pytest.mark.skipif(os.name != "posix", reason="POSIX signals")
def test_a_load_that_is_ended_by_kill_writes_its_manifest_and_says_how_to_stop_its_sessions(account, tmp_path, monkeypatch, capsys):
    _fast(monkeypatch)
    inherited = signal.signal(signal.SIGTERM, signal.SIG_DFL)

    class Killed(FakeData):
        def invoke_agent_runtime(self, **arguments):
            answer = super().invoke_agent_runtime(**arguments)
            if self.count == 60:
                assert signal.getsignal(signal.SIGTERM) not in (signal.SIG_DFL, signal.SIG_IGN), "no handler: the signal would end this process"
                os.kill(os.getpid(), signal.SIGTERM)
            return answer

    account.data = Killed()
    manifest = tmp_path / "live.json"
    try:
        assert runtime.main([*_load_command(manifest, 2000), *account.common]) == 130
        assert signal.getsignal(signal.SIGTERM) == signal.SIG_DFL, "afterwards the signal means what it meant before"
    finally:
        signal.signal(signal.SIGTERM, inherited)
    captured = capsys.readouterr()
    document = runtime.read_manifest(manifest)
    # What was made is on record, all of it, and what was not handed out was not made.
    assert document["state"] == "ended" and document["summary"]["interrupted"] is True
    assert 60 <= len(document["sessions"]) < 2000 and [entry["id"] for entry in document["sessions"]] == sorted(account.data.boots)
    assert "The load did not finish".lower() in captured.out.lower() and "To stop them now:" in captured.out and "release --manifest" in captured.out
    assert "interrupted" in captured.err and "`release` stops the sessions of the manifest" in captured.err


@pytest.mark.skipif(os.name != "posix", reason="POSIX signals")
@pytest.mark.parametrize("name", ["SIGTERM", "SIGHUP"])
def test_a_second_signal_does_not_cut_short_what_a_command_does_when_it_is_ended(name):
    # The manifest is written after the first signal. Whoever sends a second one must not lose it.
    number = getattr(signal, name)
    inherited = signal.signal(number, signal.SIG_DFL)
    written = []
    try:
        with pytest.raises(KeyboardInterrupt, match=name):
            with runtime.interruptible():
                assert signal.getsignal(number) not in (signal.SIG_DFL, signal.SIG_IGN), "no handler: the next line would end this process"
                try:
                    os.kill(os.getpid(), number)
                    time.sleep(2)
                    pytest.fail("the signal did not interrupt the command")
                finally:
                    os.kill(os.getpid(), number)
                    time.sleep(0.05)
                    written.append("the manifest")
        assert written == ["the manifest"]
        assert signal.getsignal(number) == signal.SIG_DFL, "afterwards the signal means what it meant before"
    finally:
        signal.signal(number, inherited)


@pytest.mark.skipif(os.name != "posix", reason="POSIX signals")
def test_a_signal_that_was_inherited_as_ignored_is_left_alone_by_a_command():
    inherited = signal.signal(signal.SIGHUP, signal.SIG_IGN)
    try:
        with runtime.interruptible():
            assert signal.getsignal(signal.SIGHUP) == signal.SIG_IGN
            os.kill(os.getpid(), signal.SIGHUP)
            time.sleep(0.05)
        assert signal.getsignal(signal.SIGHUP) == signal.SIG_IGN
    finally:
        signal.signal(signal.SIGHUP, inherited)


# --- nothing that is printed holds an account id ----------------------------------------------


def test_nothing_that_is_printed_holds_the_account_id(account, tmp_path, monkeypatch, capsys):
    _fast(monkeypatch)
    manifest = tmp_path / "live.json"
    assert runtime.main(["load", "--sessions", "2200", "--rate", "15", "--manifest", str(manifest), *account.common]) == 0
    assert runtime.main([*_load_command(manifest, 80), *account.common]) == 0
    assert runtime.main(["probe", "--manifest", str(manifest), "--execute", *account.common]) == 0
    assert runtime.main(["release", "--manifest", str(manifest), "--execute", *account.common]) == 0
    assert runtime.main(["lifecycle", "--idle", "60", *account.common]) == 0
    assert runtime.main(["down", *account.common]) == 0
    assert runtime.main(["up", "--suffix", "scale", "--expected-account", ACCOUNT, "--region", REGION, "--state", str(tmp_path / "new.json")]) == 0
    account.control.tags = {"tenant-id": "ws1"}
    assert runtime.main(["down", "--execute", *account.common]) == 2
    captured = capsys.readouterr()
    shown = captured.out + captured.err
    assert ACCOUNT not in shown, [line for line in shown.splitlines() if ACCOUNT in line]
    # The Runtime and the bucket are still told apart: by id and by name, without the account.
    assert f"<account>:runtime/{RUNTIME_ID}" in shown and f"agenticai-portal-validation-scale-<account>-{REGION}" in shown
    # Twin: the files a later command goes by hold the ARN as it is.
    assert ACCOUNT in manifest.read_text() and ACCOUNT in account.state.read_text()


def test_an_account_id_is_replaced_wherever_it_stands_and_a_session_id_is_not():
    # A name such as `...-face-<account id>` ends in four hexadecimal characters and a hyphen: still replaced.
    assert runtime.scrub(f"agenticai-portal-validation-face-{ACCOUNT}-{REGION}", ACCOUNT) == f"agenticai-portal-validation-face-<account>-{REGION}"
    assert runtime.scrub("arn:aws:iam::222222222222:role/x") == "arn:aws:iam::<account>:role/x"
    session = runtime.session_id("ab12cd34", 2199)
    assert runtime.scrub(f"{session} at 3333333333333 ms", ACCOUNT) == f"{session} at 3333333333333 ms"

