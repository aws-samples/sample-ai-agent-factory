#!/usr/bin/env python3
"""A validation Runtime for the Agent Factory Portal, and a session load for it.

Containment blocks a Runtime and stops its sessions. Proving that on a real
agent would take the agent away from its users, so the live tests run against
a Runtime made for the purpose: a small HTTP agent from a code archive, with
its own execution role and bucket, tagged `portal-containment-test=allowed`.
The live modules refuse any Runtime without that tag, and so does every
command here that touches an existing Runtime.

Commands (each prints its plan and changes nothing unless --execute is given):

    up         create the bucket, the execution role and the Runtime, then
               start one session and check that it left a log stream
    lifecycle  set the Runtime's idle timeout and maximum session lifetime
    load       create N sessions at a paced rate and write a manifest
    probe      invoke a sample of a manifest's sessions again and report how
               many answer with the `boot` id they answered with when they
               were made, and whether that id tells this load's sessions apart
    release    stop the sessions of a manifest, so that they no longer count
               against the account's active sessions
    down       delete the Runtime, the role, the bucket and the log groups

The agent answers every invocation with `boot` (an id made when its process
started) and `uptime_s`. A session that is alive answers with the `boot` it
answered with before. Whether a session that was stopped answers with
another one when its id is invoked again depends on the service: only where
every session answers with an id of its own does it. On Amazon Bedrock
AgentCore it does not: measured on 2026-11-30, the 2,200 sessions of one
load answered with two ids between them, and 61 of 100 sessions that had
been stopped answered with the id they had before. So `load` records how
many ids its sessions answered with (`distinct_boots`), and `probe` says
whether the id tells the sessions of a manifest apart. Where it does not,
`same_boot` cannot tell a session that was kept from one that was stopped
and started anew, and the memory the Runtime's sessions use, which the
service publishes as a metric, is what shows that sessions were stopped
(tests/integration/test_agent_factory_portal_scale.py judges by it). The
agent keeps no count of the invocations of a session id: where sessions
share what holds the `boot` id, they would share what holds such a count,
and it would outlive a stopped session as the id does.

The portal finds a Runtime's sessions by the log stream each one writes. So
`up` and `load` check that a session of this Runtime has one, before
anything is measured on sessions the portal could not find.

`load` protects the account it runs in. It reads the service quotas of the
account and refuses a rate above 60 percent of the session creation rate and
a plan above 90 percent of the active session quota. It runs a pilot of 50
sessions first. The rate is the rate of every call it makes, a call that is
tried again included: a call that is throttled or did not get through waits
for a growing pause and then takes its turn like any other, and the SDK
retries nothing behind the script's back. A session that is still throttled,
or still cannot be reached, after six more tries ends the load, and so does
the first ServiceQuotaExceededException. In that last case the account is at
its limit, so the load then stops the sessions it made, which would
otherwise hold the account there until their idle timeout. The sessions of
other Runtimes of the account count against the same quota and are not known
to it: name them with --already-live.

WHAT PUTS IT BACK. `up` writes its state file before it creates anything,
and `down` deletes what that file names, at any later time and as often as
needed. `up` refuses, before it writes the file, a bucket or a role that
exists already: they are another Runtime's, and a later `down` would delete
them. The service names a Runtime, so `up` can only note that it asked for
one: should it be ended before it has the answer on record, `down` finds the
Runtime by its name and the role this `up` made. `down` and `lifecycle`
refuse a state file whose Runtime id is not the Runtime of its ARN, whose tag
they have read.

`load` writes its manifest before the first session: the run id and how many
sessions it plans, from which the session ids follow. `release` stops the
sessions a manifest lists, or, for a load that was killed before it could
list them, every session id that load could have made. Ctrl-C, `kill` and a
closed terminal end a load after the calls in flight, with its manifest
written. `kill -9` leaves the manifest as it was written before the first
session, which is enough for `release`. Nothing that is printed holds an
account id.

    python3 scripts/agent_factory_portal_validation_runtime.py up --suffix scale \\
        --expected-account <12-digit id> --region eu-west-1 --state scale-runtime.json
    python3 scripts/agent_factory_portal_validation_runtime.py load --sessions 2200 --rate 15 \\
        --manifest scale-live.json --expected-account <12-digit id> --region eu-west-1 \\
        --state scale-runtime.json --execute

Sessions are billed for the compute and memory they use while they live.
Run `release` and then `down` when the measurement is done.

Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
SPDX-License-Identifier: MIT-0
"""
from __future__ import annotations

import argparse
import contextlib
import io
import json
import os
import random
import re
import signal
import sys
import threading
import time
import uuid
import zipfile
from collections.abc import Callable, Iterable, Iterator
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

ACCOUNT = re.compile(r"^\d{12}$")
SUFFIX = re.compile(r"^[a-z0-9]{1,16}$")
RUN = re.compile(r"^[a-z0-9]{8}$")
RUNTIME_NAME_PREFIX = "agenticai_portal_validation_"
SAFETY_TAG = ("portal-containment-test", "allowed")
SERVICE_CODE = "bedrock-agentcore"
# Service quota codes of Amazon Bedrock AgentCore (read from Service Quotas; the names are the service's).
QUOTA_ACTIVE_SESSIONS = "L-3E5722B2"  # Active Session Workloads per Account
QUOTA_SESSION_CREATION_RATE = "L-8EE2AEA2"  # Rate of new Runtime session creation
QUOTA_DATA_PLANE_RATE = "L-46ED137C"  # Rate of Runtime data plane APIs
# The share of each quota a load may plan to use. The rest is left to the account's real agents.
MAX_SHARE_OF_CREATION_RATE = 0.6
MAX_SHARE_OF_ACTIVE_SESSIONS = 0.9
PILOT_SESSIONS = 50
PILOT_RATE = 5.0
WORKERS = 96
PROBE_WORKERS = 8
SESSION_ID_LENGTH = 40
MAX_THROTTLE_RETRIES = 6
# A call that did not get through: the SDK's names for a connection that was refused, closed or
# timed out. Trying it again with the same session id reaches the same session, never a second one.
UNREACHABLE = ("EndpointConnectionError", "ConnectionClosedError", "ConnectTimeoutError", "ReadTimeoutError", "ProxyConnectionError")
# What is tried again: the service says that calls come too fast, or that the session is still
# being set up or taken down, or the call did not get through. The SDK's own retries are off
# during a load and a release, so that no call is made that the pacer did not let through;
# these are tried again here, each attempt in its turn.
RETRIED = ("ThrottlingException", "RetryableConflictException", *UNREACHABLE)
# The pause before a call is tried again: this long the first time, doubled each time, never longer than the second figure.
FIRST_RETRY_PAUSE = 0.5
LONGEST_RETRY_PAUSE = 8.0
# Stops per second in a release: the rate of the portal's own sweeps, a fiftieth of the account's
# data plane rate.
RELEASE_RATE = 20.0
RELEASE_WORKERS = 8
# How long `down` tries again when a call fails for a reason that can pass, and which reasons those are.
PERSIST_SECONDS = 300
PASSING = frozenset(
    {
        "ConnectionClosedError",
        "ConnectionError",
        "ConnectTimeoutError",
        "EndpointConnectionError",
        "InternalFailure",
        "InternalServerException",
        "ReadTimeoutError",
        "RequestLimitExceeded",
        "RequestTimeout",
        "ServiceUnavailable",
        "ServiceUnavailableException",
        "SlowDown",
        "Throttling",
        "ThrottlingException",
        "TooManyRequestsException",
    }
)
# What a create answers when the thing is there already.
ALREADY_THERE = ("BucketAlreadyOwnedByYou", "BucketAlreadyExists", "EntityAlreadyExists")
# How long after its idle timeout a session is assumed to still count as active, when it was
# not measured. The service documents no figure; `load --measure-reap` measures one.
DEFAULT_REAP_SECONDS = 120
# The measurement waits for the idle timeout to pass, so it is for a Runtime with a short one.
MAX_IDLE_FOR_REAP_MEASUREMENT = 300
# Eight hours is the most a session of a Runtime lives, and as far back as the portal looks for sessions.
MAX_LIFECYCLE_SECONDS = 28800
MANIFEST_VERSION = 1
# Where the service writes a session's output, and what the portal lists to find sessions.
LOG_GROUP_PREFIX = "/aws/bedrock-agentcore/runtimes/"
STREAM_PREFIX = "runtime-logs-"
DEFAULT_ENDPOINT = "DEFAULT"
STREAM_WAIT_SECONDS = 120

AGENT_SOURCE = '''import json
import time
import uuid
from http.server import BaseHTTPRequestHandler, HTTPServer

BOOT = uuid.uuid4().hex
STARTED = time.monotonic()


class Handler(BaseHTTPRequestHandler):
    def _send(self, code, body):
        raw = json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self):
        if self.path.startswith("/ping"):
            self._send(200, {"status": "healthy"})
        else:
            self._send(404, {})

    def do_POST(self):
        length = int(self.headers.get("Content-Length", "0") or 0)
        body = self.rfile.read(length) if length else b""
        # One line of output for each invocation: a session is found by its log stream.
        print(json.dumps({"event": "invocation", "bytes": len(body), "boot": BOOT}), flush=True)
        self._send(
            200,
            {
                "agent": "portal-validation",
                "echo": body.decode("utf-8", "replace")[:200],
                "boot": BOOT,
                "uptime_s": round(time.monotonic() - STARTED, 1),
            },
        )

    def log_message(self, *args):
        pass


HTTPServer(("0.0.0.0", 8080), Handler).serve_forever()
'''


_TWELVE_DIGITS = re.compile(r"(?<![0-9A-Za-z])\d{12}(?![0-9A-Za-z])")


class Refusal(RuntimeError):
    """The command would touch something it must not, or use more of a quota than it may."""


def scrub(text: str, *accounts: str) -> str:
    """The same line without an account id: the ones given, wherever they stand, and any other run of twelve digits."""
    for account in accounts:
        if account:
            text = text.replace(account, "<account>")
    return _TWELVE_DIGITS.sub("<account>", text)


def write_json(path: Path, document: dict[str, Any], indent: int | None = None) -> None:
    """Whole or not at all: a state file or manifest that was cut off half-way would be worth nothing."""
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(json.dumps(document, indent=indent))
    os.replace(temporary, path)


@contextlib.contextmanager
def interruptible() -> Iterator[None]:
    """SIGTERM and SIGHUP end a command as Ctrl-C does.

    Python ends at once on either signal. A load would then leave sessions
    behind that no manifest lists. Inside this block the first signal raises
    KeyboardInterrupt, so the load stops handing out sessions, lets the calls
    in flight finish and writes its manifest. From then on both are ignored:
    a second `kill` must not cut that short. A signal that was inherited as
    ignored (SIGHUP under `nohup`) is left alone. `kill -9` cannot be caught.
    """
    installed: dict[int, Any] = {}

    def interrupt(number: int, _frame: Any) -> None:
        for other in installed:
            signal.signal(other, signal.SIG_IGN)
        raise KeyboardInterrupt(f"ended by {signal.Signals(number).name}")

    if threading.current_thread() is threading.main_thread():
        for name in ("SIGTERM", "SIGHUP"):
            number = getattr(signal, name, None)  # no SIGHUP on Windows
            if number is not None and signal.getsignal(number) == signal.SIG_DFL:
                installed[number] = signal.signal(number, interrupt)
    try:
        yield
    finally:
        for number, previous in installed.items():
            signal.signal(number, previous)


# --- names, tags, plans (no AWS call) ---------------------------------------------------


@dataclass(frozen=True)
class Names:
    runtime: str
    bucket: str
    role: str


def names(suffix: str, account: str, region: str) -> Names:
    """What `up` creates for one suffix. The bucket name carries the account and Region: bucket names are global."""
    if not SUFFIX.fullmatch(suffix):
        raise Refusal("--suffix must be 1 to 16 lowercase letters or digits")
    if not ACCOUNT.fullmatch(account):
        raise Refusal("the account id must be 12 digits")
    made = Names(
        runtime=f"{RUNTIME_NAME_PREFIX}{suffix}",
        bucket=f"agenticai-portal-validation-{suffix}-{account}-{region}",
        role=f"agenticai-portal-validation-{suffix}-{region}",
    )
    if len(made.bucket) > 63 or len(made.role) > 64:
        raise Refusal("--suffix is too long for a bucket or role name in this Region; use a shorter one")
    return made


def owned(state: dict[str, Any], account: str, region: str) -> Names:
    """The names a state file may hold: exactly those `up` makes for its Runtime's name, in this account and Region.

    `down` deletes a bucket and a role by name, and a Runtime by its id. A
    state file that names any other bucket or role, or an id that is not the
    Runtime of its ARN, by mistake or by hand, is refused.
    """
    name = str(state.get("name", ""))
    if not name.startswith(RUNTIME_NAME_PREFIX):
        raise Refusal("the state file does not describe a validation Runtime of this script")
    if state.get("region") != region:
        raise Refusal(f"the state file is of the Region {state.get('region')}, not {region}")
    made = names(name[len(RUNTIME_NAME_PREFIX) :], account, region)
    if state.get("bucket") != made.bucket or state.get("role") != made.role:
        raise Refusal("the state file names a bucket or a role that this script did not make for that Runtime")
    runtime_id, arn = state.get("id"), state.get("arn")
    if runtime_id or arn:
        # The tag is read of the ARN; the Runtime is changed and deleted by its id. Both must be
        # one Runtime, of this name. A Runtime's id is its name, a hyphen and what the service adds.
        parts = arn.split(":") if isinstance(arn, str) else []
        if not (
            isinstance(runtime_id, str)
            and runtime_id.startswith(f"{name}-")
            and len(parts) == 6
            and parts[2:5] == [SERVICE_CODE, region, account]
            and parts[5] == f"runtime/{runtime_id}"
        ):
            raise Refusal("the state file's Runtime id and ARN do not name one Runtime of that name in this account and Region")
    kept = state.get("kept", [])
    if not isinstance(kept, list) or not set(kept) <= {"bucket", "role"}:
        raise Refusal("the state file's list of what `down` leaves in place is not one this script wrote")
    return made


def runtime_tags(tenant_id: str, environment: str) -> dict[str, str]:
    return {
        SAFETY_TAG[0]: SAFETY_TAG[1],
        "tenant-id": tenant_id,
        "agent-id": "portal-validation",
        "environment": environment,
        "application-id": "agent-factory-portal",
    }


def require_tag(tags: dict[str, str] | None, runtime_arn: str) -> None:
    """Refuse a Runtime that was not made for validation. Every command that touches a Runtime asks first."""
    if (tags or {}).get(SAFETY_TAG[0]) != SAFETY_TAG[1]:
        raise Refusal(
            f"{runtime_arn.rsplit('/', 1)[-1]} is not tagged {SAFETY_TAG[0]}={SAFETY_TAG[1]}. "
            "This script only loads, changes or deletes a validation Runtime."
        )


def code_archive() -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("main.py", AGENT_SOURCE)
    return buffer.getvalue()


def trust_policy(partition: str, account: str, region: str) -> dict[str, Any]:
    """Only the service, and only on behalf of this account's own AgentCore resources in this Region."""
    return {
        "Version": "2012-10-17",
        "Statement": [
            {
                "Effect": "Allow",
                "Principal": {"Service": "bedrock-agentcore.amazonaws.com"},
                "Action": "sts:AssumeRole",
                "Condition": {
                    "StringEquals": {"aws:SourceAccount": account},
                    "ArnLike": {"aws:SourceArn": f"arn:{partition}:bedrock-agentcore:{region}:{account}:*"},
                },
            }
        ],
    }


def execution_policy(partition: str, account: str, region: str, bucket: str, runtime_name: str) -> dict[str, Any]:
    """What the validation agent's process may do: read its code, write its own logs and telemetry.

    A Runtime's id is its name and a suffix the service adds, and its log
    groups are named after its id and an endpoint. So the log statements name
    this Runtime's log groups by that prefix, and no other Runtime's.
    """
    log_groups = f"arn:{partition}:logs:{region}:{account}:log-group:{LOG_GROUP_PREFIX}{runtime_name}-*"
    return {
        "Version": "2012-10-17",
        "Statement": [
            {"Sid": "ReadCode", "Effect": "Allow", "Action": ["s3:GetObject"], "Resource": f"arn:{partition}:s3:::{bucket}/*"},
            {
                "Sid": "WriteOwnLogs",
                "Effect": "Allow",
                "Action": [
                    "logs:CreateLogGroup",
                    "logs:CreateLogStream",
                    "logs:PutLogEvents",
                    "logs:DescribeLogStreams",
                    "logs:DescribeLogGroups",
                ],
                "Resource": [log_groups, f"{log_groups}:*"],
            },
            # Neither action supports a resource; the metric namespace is the limit that exists.
            {"Sid": "Traces", "Effect": "Allow", "Action": ["xray:PutTraceSegments", "xray:PutTelemetryRecords"], "Resource": "*"},
            {
                "Sid": "Metrics",
                "Effect": "Allow",
                "Action": ["cloudwatch:PutMetricData"],
                "Resource": "*",
                "Condition": {"StringEquals": {"cloudwatch:namespace": "bedrock-agentcore"}},
            },
        ],
    }


def session_id(run: str, number: int) -> str:
    """`portal-scale-<run>-<number>`, the number padded so that the id is 40 characters (the service wants at least 33)."""
    if not RUN.fullmatch(run):
        raise Refusal("the run id must be 8 lowercase letters or digits")
    head = f"portal-scale-{run}-"
    width = SESSION_ID_LENGTH - len(head)
    if number < 0 or len(str(number)) > width:
        raise Refusal(f"session number {number} does not fit")
    return f"{head}{number:0{width}d}"


def log_group(runtime_id: str, endpoint: str = DEFAULT_ENDPOINT) -> str:
    return f"{LOG_GROUP_PREFIX}{runtime_id}-{endpoint}"


@dataclass(frozen=True)
class Quotas:
    active_sessions: float
    creation_rate: float
    data_plane_rate: float


def planned_live(sessions: int, rate: float, idle_seconds: int, reap_seconds: int, already_live: int = 0) -> int:
    """The most sessions that count as active at one moment during a load.

    A session made at rate R stays active for its idle timeout and until the
    service has reclaimed it, so at most R x (idle + reap) of this load are
    active together, and never more than the load holds.
    """
    return already_live + min(sessions, int(rate * (idle_seconds + reap_seconds) + 0.999999))


def check_rate(rate: float, quotas: Quotas) -> None:
    """Refuse a rate that would take too much of the account's session creation rate."""
    if rate <= 0:
        raise Refusal("--rate must be positive")
    most = quotas.creation_rate * MAX_SHARE_OF_CREATION_RATE
    if rate > most:
        raise Refusal(
            f"a rate of {rate:g} sessions per second is above {MAX_SHARE_OF_CREATION_RATE:.0%} of the account's "
            f"session creation rate ({quotas.creation_rate:g} per second): at most {most:g}"
        )


def check_plan(
    sessions: int, rate: float, idle_seconds: int, quotas: Quotas, reap_seconds: int = DEFAULT_REAP_SECONDS, already_live: int = 0
) -> int:
    """Refuse a load that would take too much of the account's quotas. Returns the planned active sessions."""
    if sessions < 1 or rate <= 0:
        raise Refusal("--sessions and --rate must be positive")
    check_rate(rate, quotas)
    planned = planned_live(sessions, rate, idle_seconds, reap_seconds, already_live)
    most_live = quotas.active_sessions * MAX_SHARE_OF_ACTIVE_SESSIONS
    if planned > most_live:
        raise Refusal(
            f"the plan holds about {planned} sessions active at once, above {MAX_SHARE_OF_ACTIVE_SESSIONS:.0%} of the "
            f"account's active session quota ({quotas.active_sessions:g}): at most {int(most_live)}. "
            "Lower --sessions, --rate or the Runtime's idle timeout."
        )
    return planned


def fit_rate(
    sessions: int, rate: float, idle_seconds: int, quotas: Quotas, reap_seconds: int, already_live: int = 0
) -> float:
    """The highest whole rate, not above the one asked for, whose plan stays inside the quotas."""
    candidate = float(rate)
    while candidate >= 1:
        try:
            check_plan(sessions, candidate, idle_seconds, quotas, reap_seconds, already_live)
            return candidate
        except Refusal:
            candidate = float(int(candidate) - 1 if candidate == int(candidate) else int(candidate))
    raise Refusal(
        f"no rate of at least 1 session per second keeps {sessions} sessions with an idle timeout of {idle_seconds} s "
        f"and {reap_seconds} s to reclaim inside the account's quotas"
    )


class Pacer:
    """Lets one call through every 1/rate seconds, counted from the first. No burst, no catching up in a rush."""

    def __init__(self, rate: float, clock: Callable[[], float] = time.monotonic, sleep: Callable[[float], None] = time.sleep):
        if rate <= 0:
            raise Refusal("the rate must be positive")
        self.interval = 1.0 / rate
        self.clock, self.sleep = clock, sleep
        self._next: float | None = None
        self._lock = threading.Lock()

    def wait(self) -> None:
        with self._lock:
            now = self.clock()
            if self._next is None or self._next < now - self.interval:
                # The first call, or the caller fell behind: start again from now.
                self._next = now
            due = self._next
            self._next = due + self.interval
        if due > now:
            self.sleep(due - now)


def percentile(values: list[float], share: float) -> float | None:
    """The value below which `share` of the values lie (nearest rank). None for no values."""
    if not values:
        return None
    ordered = sorted(values)
    rank = max(1, int(share * len(ordered) + 0.999999))
    return ordered[min(rank, len(ordered)) - 1]


@dataclass
class Created:
    id: str
    at: float
    boot: str
    latency_ms: int


@dataclass
class LoadResult:
    requested: int
    sessions: list[Created] = field(default_factory=list)
    failures: dict[str, int] = field(default_factory=dict)
    throttled_retries: int = 0
    conflict_retries: int = 0
    connection_retries: int = 0
    stopped_by_quota: bool = False
    stopped_by_throttling: bool = False
    stopped_by_connection: bool = False
    interrupted: bool = False
    seconds: float = 0.0

    def summary(self) -> dict[str, Any]:
        latencies = [float(s.latency_ms) for s in self.sessions]
        return {
            "requested": self.requested,
            "created": len(self.sessions),
            "failed": dict(sorted(self.failures.items())),
            "throttled_retries": self.throttled_retries,
            "conflict_retries": self.conflict_retries,
            "connection_retries": self.connection_retries,
            "stopped_by_quota": self.stopped_by_quota,
            "stopped_by_throttling": self.stopped_by_throttling,
            "stopped_by_connection": self.stopped_by_connection,
            "interrupted": self.interrupted,
            "seconds": round(self.seconds, 1),
            "achieved_rate": round(len(self.sessions) / self.seconds, 2) if self.seconds else None,
            "latency_ms_p50": percentile(latencies, 0.5),
            "latency_ms_p95": percentile(latencies, 0.95),
            "distinct_boots": len({s.boot for s in self.sessions}),
        }


def manifest(
    runtime_arn: str,
    run: str,
    rate: float,
    idle_seconds: int | None,
    result: LoadResult,
    pilot: dict[str, Any] | None,
    planned: int | None = None,
    state: str = "ended",
) -> dict[str, Any]:
    """What a load leaves on disk: every session it made, when, and the process that answered.

    `state` is `started` in the manifest a load writes before its first
    session, and `ended` in the one it writes when it is over, whatever ended
    it. `planned` is how many session numbers the load set out to use, from 0.
    A release goes by them when the load was killed before it could list its
    sessions.
    """
    return {
        "version": MANIFEST_VERSION,
        "runtime_arn": runtime_arn,
        "run": run,
        "rate": rate,
        "idle_seconds": idle_seconds,
        "pilot": pilot,
        "summary": result.summary(),
        "sessions": [{"id": s.id, "at": round(s.at, 3), "boot": s.boot, "latency_ms": s.latency_ms} for s in result.sessions],
        "planned": result.requested if planned is None else planned,
        "state": state,
    }


def sessions_to_release(document: dict[str, Any]) -> list[str]:
    """The session ids a release stops: the ones a manifest lists, or every id its load could have made.

    A load that was killed outright listed nothing. Its session ids follow
    from its run id and their numbers, so every number it planned is stopped.
    One that was never made answers that there is no such session.
    """
    if document.get("state") == "started":
        planned = document.get("planned")
        if not isinstance(planned, int) or planned < 0:
            raise Refusal("the manifest is of a load that did not finish and does not say how many sessions it planned")
        return [session_id(str(document.get("run")), number) for number in range(planned)]
    return [entry["id"] for entry in document["sessions"]]


def boot_ids(document: dict[str, Any]) -> dict[str, Any]:
    """How many `boot` ids the sessions of a manifest answered with, and whether that is one for each session.

    Only when it is does the id tell sessions apart: a session that was
    stopped and is started anew under its id then answers with a new one.
    Where sessions share ids it can answer with the id it had, and a probe's
    `same_boot` says nothing about whether it was stopped.
    """
    sessions = document["sessions"]
    distinct = len({entry["boot"] for entry in sessions})
    return {"sessions": len(sessions), "distinct_boots": distinct, "one_for_each_session": bool(sessions) and distinct == len(sessions)}


def read_manifest(path: Path) -> dict[str, Any]:
    document = json.loads(path.read_text())
    if not isinstance(document, dict) or document.get("version") != MANIFEST_VERSION or not isinstance(document.get("sessions"), list):
        raise Refusal(f"{path} is not a session manifest of this script")
    for entry in document["sessions"]:
        if not isinstance(entry, dict) or not {"id", "at", "boot"} <= set(entry):
            raise Refusal(f"{path} holds a session without id, at or boot")
    return document


def error_code(error: BaseException) -> str:
    return str((getattr(error, "response", None) or {}).get("Error", {}).get("Code") or type(error).__name__)


# --- the calls ---------------------------------------------------------------------------


def invoke(data: Any, runtime_arn: str, session: str) -> dict[str, Any]:
    """One invocation. The agent's answer as a dictionary; raises what the service raised."""
    response = data.invoke_agent_runtime(
        agentRuntimeArn=runtime_arn,
        runtimeSessionId=session,
        payload=json.dumps({"prompt": "portal validation"}).encode(),
        contentType="application/json",
    )
    raw = response["response"].read()
    try:
        answer = json.loads(raw)
    except ValueError:
        answer = {}
    return answer if isinstance(answer, dict) else {}


def _attempts(
    call: Callable[[], Any],
    pacer: Pacer,
    stop: threading.Event,
    sleep: Callable[[float], None],
    retried: Callable[[str], None] = lambda _code: None,
) -> tuple[str, Any]:
    """One call, tried again while the service asks for that: (`ok`, its answer), (`failed`, the code) or (`halted`, None).

    `halted`: the run was ended meanwhile (a limit was reached, or it was
    interrupted), and this call was not made, or not made again.

    Every attempt after the first waits for a growing pause and then takes a
    turn of the pacer, as the first attempt did before it was handed to a
    worker. So the pacer's rate is the rate of all calls, and not of first
    attempts only.
    """
    pause = FIRST_RETRY_PAUSE
    for attempt in range(MAX_THROTTLE_RETRIES + 1):
        if attempt:
            if stop.is_set():
                return "halted", None
            sleep(pause)
            pause = min(pause * 2, LONGEST_RETRY_PAUSE)
            pacer.wait()
        if stop.is_set():
            return "halted", None
        try:
            return "ok", call()
        except Exception as error:  # noqa: BLE001 - told apart by code
            code = error_code(error)
            if code not in RETRIED or attempt == MAX_THROTTLE_RETRIES:
                return "failed", code
            retried(code)
    raise AssertionError("unreachable")


def _each_paced(items: Iterable[Any], one: Callable[[Any], None], pacer: Pacer, workers: int, stop: threading.Event) -> None:
    """Hand each item to a worker at the pacer's rate, and never more of them than the workers can start at once.

    A turn of the pacer is taken only when a worker is free. Nothing waits in
    a queue, so nothing starts in a rush when the service answers again after
    a stall.
    """
    idle = threading.Semaphore(workers)
    broken: list[BaseException] = []

    def run(item: Any) -> None:
        try:
            one(item)
        except BaseException as error:  # noqa: BLE001 - raised below, where it is seen
            broken.append(error)
            stop.set()
        finally:
            idle.release()

    with ThreadPoolExecutor(max_workers=workers) as pool:
        try:
            for item in items:
                idle.acquire()
                if stop.is_set():
                    break
                pacer.wait()
                pool.submit(run, item)
        except BaseException:
            # Interrupted: nothing more is handed out, and what is in flight makes no further attempt.
            stop.set()
            raise
    if broken:
        raise broken[0]


def create_sessions(
    data: Any,
    runtime_arn: str,
    run: str,
    first: int,
    count: int,
    rate: float,
    *,
    workers: int = WORKERS,
    clock: Callable[[], float] = time.monotonic,
    sleep: Callable[[float], None] = time.sleep,
    wall: Callable[[], float] = time.time,
    result: LoadResult | None = None,
) -> LoadResult:
    """Create `count` sessions, one invocation each. No call is made faster than `rate` per second.

    That holds for every call: a call that is throttled, or that did not get
    through, is tried again after a growing pause and then takes its turn
    like a first attempt. Three things end the load. The first
    ServiceQuotaExceededException: the account is at a limit. A session that
    is still throttled when its tries are used up: the service keeps saying
    that calls come too fast. Pressing on would in both cases take from the
    account's real agents. And a session that still cannot be reached when
    its tries are used up: the rest of the load would fail the same way.

    `result` is filled as the sessions are made, so that a caller who passes
    one still holds every session that exists when the load is interrupted.
    """
    result = result if result is not None else LoadResult(requested=count)
    lock = threading.Lock()
    stop = threading.Event()
    pacer = Pacer(rate, clock, sleep)

    def retried(code: str) -> None:
        with lock:
            if code == "ThrottlingException":
                result.throttled_retries += 1
            elif code in UNREACHABLE:
                result.connection_retries += 1
            else:
                result.conflict_retries += 1

    def one(number: int) -> None:
        session = session_id(run, number)
        timing: dict[str, float] = {}

        def call() -> dict[str, Any]:
            started, timing["at"] = clock(), wall()
            answer = invoke(data, runtime_arn, session)
            timing["seconds"] = clock() - started
            return answer

        outcome, value = _attempts(call, pacer, stop, sleep, retried)
        with lock:
            if outcome == "ok":
                result.sessions.append(
                    Created(id=session, at=timing["at"], boot=str(value.get("boot") or ""), latency_ms=int(timing["seconds"] * 1000))
                )
            elif outcome == "failed":
                if value == "ServiceQuotaExceededException":
                    stop.set()
                    result.stopped_by_quota = True
                elif value == "ThrottlingException":
                    stop.set()
                    result.stopped_by_throttling = True
                elif value in UNREACHABLE:
                    stop.set()
                    result.stopped_by_connection = True
                result.failures[value] = result.failures.get(value, 0) + 1

    began = clock()
    try:
        try:
            _each_paced(range(first, first + count), one, pacer, workers, stop)
        except BaseException:
            # Interrupted: what was not handed out is dropped, what is in flight finishes.
            result.interrupted = True
            raise
    finally:
        result.seconds += clock() - began
        result.sessions.sort(key=lambda s: s.id)
    return result


def release(
    data: Any,
    runtime_arn: str,
    sessions: list[str],
    *,
    rate: float | None = None,
    workers: int | None = None,
    clock: Callable[[], float] = time.monotonic,
    sleep: Callable[[float], None] = time.sleep,
) -> dict[str, int]:
    """Stop sessions, so that they no longer count against the account's active sessions. What became of them.

    Counted by outcome: `stopped`; `already_ended` (the service knows no such
    session: it ended by itself, or was never made); `not_attempted` (the
    release ended first); or the error's code. Paced as a load is: every
    attempt takes a turn, a call the service asks to repeat is repeated, and
    a stop that stays throttled or cannot be reached ends the release.
    """
    outcome: dict[str, int] = {}
    lock = threading.Lock()
    stop = threading.Event()
    pacer = Pacer(RELEASE_RATE if rate is None else rate, clock, sleep)

    def one(session: str) -> None:
        ended, value = _attempts(
            lambda: data.stop_runtime_session(runtimeSessionId=session, agentRuntimeArn=runtime_arn), pacer, stop, sleep
        )
        if ended == "halted":
            return
        code = "stopped" if ended == "ok" else "already_ended" if value == "ResourceNotFoundException" else value
        if code == "ThrottlingException" or code in UNREACHABLE:
            stop.set()
        with lock:
            outcome[code] = outcome.get(code, 0) + 1

    _each_paced(sessions, one, pacer, RELEASE_WORKERS if workers is None else workers, stop)
    left = len(sessions) - sum(outcome.values())
    if left:
        outcome["not_attempted"] = left
    return dict(sorted(outcome.items()))


def probe(data: Any, document: dict[str, Any], sample: int, seed: int = 0, workers: int = PROBE_WORKERS) -> dict[str, Any]:
    """Invoke a sample of a manifest's sessions again, and count how many answer with the `boot` id they had.

    A session that is alive answers with it. What a session that was
    stopped answers with depends on whether the id is one for each session
    (`boot_ids`).
    """
    entries = document["sessions"]
    chosen = random.Random(seed).sample(entries, min(sample, len(entries)))

    def one(entry: dict[str, Any]) -> str:
        try:
            answer = invoke(data, document["runtime_arn"], entry["id"])
        except Exception as error:  # noqa: BLE001
            return f"refused:{error_code(error)}"
        return "same" if answer.get("boot") and answer.get("boot") == entry["boot"] else "different"

    with ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
        answers = list(pool.map(one, chosen))
    refused: dict[str, int] = {}
    for answer in answers:
        if answer.startswith("refused:"):
            code = answer.split(":", 1)[1]
            refused[code] = refused.get(code, 0) + 1
    return {
        "sampled": len(chosen),
        "same_boot": answers.count("same"),
        "different_boot": answers.count("different"),
        "refused": dict(sorted(refused.items())),
    }


def measure_reap(
    data: Any,
    runtime_arn: str,
    sessions: list[Created],
    idle_seconds: int,
    *,
    offsets: tuple[int, ...] = (0, 15, 30, 60, 120),
    clock: Callable[[], float] = time.monotonic,
    sleep: Callable[[float], None] = time.sleep,
    wall: Callable[[], float] = time.time,
) -> dict[str, Any]:
    """How long after its idle timeout a session stops counting as running.

    Stopping a session that has already ended answers ResourceNotFoundException.
    So groups of pilot sessions are stopped at growing delays after the idle
    timeout, and the first delay at which every session of a group had
    already ended is the reclaim time. The pilot sessions are used up by it.
    """
    groups = [sessions[index :: len(offsets)] for index in range(len(offsets))]
    newest = max(s.at for s in sessions)
    began_wall, began = wall(), clock()
    ended_by_offset: dict[int, str] = {}
    reclaimed: int | None = None
    for offset, group in zip(offsets, groups, strict=True):
        due = (newest + idle_seconds + offset) - began_wall
        remaining = due - (clock() - began)
        if remaining > 0:
            sleep(remaining)
        ended = 0
        for created in group:
            try:
                data.stop_runtime_session(runtimeSessionId=created.id, agentRuntimeArn=runtime_arn)
            except Exception as error:  # noqa: BLE001
                if error_code(error) == "ResourceNotFoundException":
                    ended += 1
        ended_by_offset[offset] = f"{ended}/{len(group)}"
        if reclaimed is None and group and ended == len(group):
            reclaimed = offset
    return {"idle_seconds": idle_seconds, "ended_after_idle_plus_seconds": ended_by_offset, "reclaimed_within_seconds": reclaimed}


def stream_seconds(
    logs: Any,
    runtime_id: str,
    session: str,
    *,
    timeout: float = STREAM_WAIT_SECONDS,
    clock: Callable[[], float] = time.monotonic,
    sleep: Callable[[float], None] = time.sleep,
) -> float | None:
    """Seconds until the session's log stream is listed, or None when it is not within `timeout`.

    The portal finds a Runtime's sessions by these streams and by nothing else
    that needs no instrumentation. A Runtime whose sessions leave none cannot
    be measured.
    """
    began = clock()
    while True:
        try:
            listed = logs.describe_log_streams(
                logGroupName=log_group(runtime_id), logStreamNamePrefix=f"{STREAM_PREFIX}{session}", limit=1
            ).get("logStreams", [])
        except Exception as error:  # noqa: BLE001
            if error_code(error) != "ResourceNotFoundException":
                raise
            listed = []  # the log group is made with the first session's output
        if any(stream.get("logStreamName") == f"{STREAM_PREFIX}{session}" for stream in listed):
            return clock() - began
        if clock() - began >= timeout:
            return None
        sleep(5)


def first_session(
    data: Any, logs: Any, state: dict[str, Any], *, tries: int = 4, sleep: Callable[[float], None] = time.sleep, **waiting: Any
) -> float:
    """Start one session of a new Runtime and wait for its log stream. Seconds until the stream was listed.

    Refuses a Runtime whose session does not answer as the validation agent
    does, or leaves no log stream: the portal would find none of its sessions.
    """
    first = session_id(uuid.uuid4().hex[:8], 0)
    answer: dict[str, Any] = {}
    failure = ""
    for attempt in range(tries):  # a Runtime that has just become READY can refuse its first calls
        try:
            answer = invoke(data, state["arn"], first)
            break
        except Exception as error:  # noqa: BLE001
            failure = error_code(error)
            if attempt + 1 < tries:
                sleep(10)
    if not answer.get("boot"):
        raise Refusal(
            f"the first session did not answer as the validation agent does ({failure or answer or 'no answer'}); "
            "look at the Runtime, then run `down` to remove what was created"
        )
    seconds = stream_seconds(logs, state["id"], first, sleep=sleep, **waiting)
    if seconds is None:
        raise Refusal(
            f"the first session answered, and its log stream was not listed within {STREAM_WAIT_SECONDS} s. The portal "
            "finds sessions by that stream; look at the execution role, then run `down` to remove what was created"
        )
    return seconds


def read_quotas(service_quotas: Any) -> Quotas:
    """The account's applied values, or the service's defaults where the account has none of its own."""

    def value(code: str) -> float:
        try:
            return float(service_quotas.get_service_quota(ServiceCode=SERVICE_CODE, QuotaCode=code)["Quota"]["Value"])
        except Exception as error:  # noqa: BLE001
            if error_code(error) != "NoSuchResourceException":
                raise
            return float(
                service_quotas.get_aws_default_service_quota(ServiceCode=SERVICE_CODE, QuotaCode=code)["Quota"]["Value"]
            )

    return Quotas(
        active_sessions=value(QUOTA_ACTIVE_SESSIONS),
        creation_rate=value(QUOTA_SESSION_CREATION_RATE),
        data_plane_rate=value(QUOTA_DATA_PLANE_RATE),
    )


def wait_for_status(control: Any, runtime_id: str, done: tuple[str, ...], timeout: int = 600, sleep: Callable[[float], None] = time.sleep) -> dict[str, Any]:
    deadline = time.monotonic() + timeout
    while True:
        runtime = control.get_agent_runtime(agentRuntimeId=runtime_id)
        if runtime["status"] in done or time.monotonic() > deadline:
            return runtime
        sleep(5)


def _exists(what: str, look: Callable[[], Any], absent: tuple[str, ...]) -> bool:
    """Whether something of that name is there. Refuses when that cannot be told."""
    try:
        look()
    except Exception as error:  # noqa: BLE001
        code = error_code(error)
        if code in absent:
            return False
        if code in ("403", "AccessDenied", "Forbidden"):
            raise Refusal(
                f"whether the {what} of that name exists could not be looked up ({code}): it belongs to another account, "
                "or these credentials may not look. Nothing was created"
            ) from error
        raise
    return True


def up(session: Any, state_path: Path, made: Names, account: str, region: str, partition: str, args: Any, report: Callable[[str], None]) -> None:
    s3, iam, control = session.client("s3"), session.client("iam"), session.client("bedrock-agentcore-control")
    # A bucket or a role of these names is another Runtime's: the one that was made with this
    # suffix before. On record in a state file as this run's, a later `down` would delete them from
    # under that Runtime. So they are refused before the file is written.
    there = [
        what
        for what, look, absent in (
            ("bucket", lambda: s3.head_bucket(Bucket=made.bucket), ("404", "NoSuchBucket", "NotFound")),
            ("role", lambda: iam.get_role(RoleName=made.role), ("NoSuchEntity",)),
        )
        if _exists(what, look, absent)
    ]
    if there:
        raise Refusal(
            f"the {' and the '.join(there)} of that name exist already: they belong to the Runtime that was made with this "
            "suffix before. Nothing was created and no state file was written. Use another --suffix, or run `down` "
            "with that Runtime's state file first"
        )
    # On record before anything is created, so that `down` can remove a set that was left half made.
    state: dict[str, Any] = {"name": made.runtime, "bucket": made.bucket, "role": made.role, "region": region}
    write_json(state_path, state, indent=2)
    arguments: dict[str, Any] = {"Bucket": made.bucket}
    if region != "us-east-1":
        arguments["CreateBucketConfiguration"] = {"LocationConstraint": region}
    try:
        s3.create_bucket(**arguments)
    except Exception as error:
        if error_code(error) in ALREADY_THERE:
            # Made by somebody else since the look above. Nothing of this run exists yet, so there
            # is nothing for `down` to remove, and no state file to remove it by.
            state_path.unlink(missing_ok=True)
            raise Refusal(f"the bucket of that name was made by somebody else meanwhile ({error_code(error)}). Nothing was created") from error
        raise
    s3.put_public_access_block(
        Bucket=made.bucket,
        PublicAccessBlockConfiguration={
            "BlockPublicAcls": True,
            "IgnorePublicAcls": True,
            "BlockPublicPolicy": True,
            "RestrictPublicBuckets": True,
        },
    )
    s3.put_object(Bucket=made.bucket, Key="code.zip", Body=code_archive())
    report(f"bucket created: {made.bucket}")
    try:
        iam.create_role(
            RoleName=made.role,
            Description="Execution role of a validation Runtime for the Agent Factory Portal. Safe to delete.",
            AssumeRolePolicyDocument=json.dumps(trust_policy(partition, account, region)),
            Tags=[{"Key": "application-id", "Value": "agent-factory-portal"}],
        )
    except Exception as error:
        if error_code(error) in ALREADY_THERE:
            # Made by somebody else since the look above: not this run's, and `down` leaves it.
            state["kept"] = ["role"]
            write_json(state_path, state, indent=2)
            raise Refusal(
                "the role of that name was made by somebody else meanwhile. It is not this run's: `down` removes the bucket "
                "this run made and leaves that role in place"
            ) from error
        raise
    iam.put_role_policy(
        RoleName=made.role,
        PolicyName="runtime",
        PolicyDocument=json.dumps(execution_policy(partition, account, region, made.bucket, made.runtime)),
    )
    report(f"role created: {made.role}")
    creation: dict[str, Any] = {
        "agentRuntimeName": made.runtime,
        "description": "Validation Runtime for Agent Factory Portal containment. Safe to delete.",
        "roleArn": f"arn:{partition}:iam::{account}:role/{made.role}",
        "agentRuntimeArtifact": {
            "codeConfiguration": {
                "code": {"s3": {"bucket": made.bucket, "prefix": "code.zip"}},
                "runtime": "PYTHON_3_13",
                "entryPoint": ["main.py"],
            }
        },
        "networkConfiguration": {"networkMode": "PUBLIC"},
        "protocolConfiguration": {"serverProtocol": "HTTP"},
        "tags": runtime_tags(args.tenant_id, args.environment),
    }
    if args.idle or args.max:
        creation["lifecycleConfiguration"] = lifecycle_configuration(args.idle, args.max)
    # On record before the request. The service names the Runtime, so its id cannot be: should this
    # run be killed between the service's answer and the note of it, `down` looks for it by its name.
    state["runtime_requested"] = True
    write_json(state_path, state, indent=2)
    created = None
    for attempt in range(8):  # a new role takes a few seconds to be usable by the service
        try:
            created = control.create_agent_runtime(**creation)
            break
        except Exception as error:  # noqa: BLE001
            if error_code(error) not in ("ValidationException", "AccessDeniedException") or attempt == 7:
                raise
            report(f"the role is not usable yet ({error_code(error)}), trying again")
            time.sleep(8)
    state.update({"id": created["agentRuntimeId"], "arn": created["agentRuntimeArn"]})
    write_json(state_path, state, indent=2)
    runtime = wait_for_status(control, state["id"], ("READY", "CREATE_FAILED"))
    report(f"runtime {runtime['status']}: {state['arn']} {str(runtime.get('failureReason', ''))[:200]}")
    if runtime["status"] != "READY":
        raise Refusal("the Runtime did not become READY; run `down` to remove what was created")
    seconds = first_session(session.client("bedrock-agentcore"), session.client("logs"), state)
    report(f"first session answered and its log stream was listed after {seconds:.0f} s")


def unrecorded_runtime(control: Any, state: dict[str, Any]) -> dict[str, str] | None:
    """The Runtime that `up` asked for and could not put on record, or None.

    For a state file that says a Runtime was requested and names none: `up`
    was ended between the service's answer and its own note of it. The
    Runtime is the one of the state's name that runs on the state's role.
    That role was made by the same `up`, so a Runtime of the same name that
    somebody else made runs on another role and is not taken for this one.
    """
    for page in control.get_paginator("list_agent_runtimes").paginate():
        for summary in page.get("agentRuntimes", []):
            if summary.get("agentRuntimeName") != state["name"]:
                continue
            described = control.get_agent_runtime(agentRuntimeId=summary["agentRuntimeId"])
            if str(described.get("roleArn", "")).endswith(f":role/{state['role']}"):
                return {"id": summary["agentRuntimeId"], "arn": summary["agentRuntimeArn"]}
    return None


def lifecycle_configuration(idle: int | None, longest: int | None) -> dict[str, int]:
    configuration: dict[str, int] = {}
    for name, value in (("idleRuntimeSessionTimeout", idle), ("maxLifetime", longest)):
        if value is None:
            continue
        if not 60 <= value <= MAX_LIFECYCLE_SECONDS:
            raise Refusal(
                f"{name} must be between 60 and {MAX_LIFECYCLE_SECONDS} seconds "
                "(eight hours is the most a session lives, and as far back as the portal looks)"
            )
        configuration[name] = value
    if not configuration:
        raise Refusal("give --idle, --max or both")
    if idle and longest and idle > longest:
        raise Refusal("--idle cannot be longer than --max")
    return configuration


# What an update passes back as it found it. The service takes an update as the whole configuration.
_KEPT_ON_UPDATE = ("description", "protocolConfiguration", "environmentVariables", "authorizerConfiguration", "requestHeaderConfiguration")


def set_lifecycle(control: Any, state: dict[str, Any], configuration: dict[str, int], report: Callable[[str], None]) -> None:
    """Set the idle timeout and maximum lifetime; everything else of the Runtime is passed back as it is."""
    current = control.get_agent_runtime(agentRuntimeId=state["id"])
    update: dict[str, Any] = {
        "agentRuntimeId": state["id"],
        "agentRuntimeArtifact": current["agentRuntimeArtifact"],
        "roleArn": current["roleArn"],
        "networkConfiguration": current["networkConfiguration"],
        "lifecycleConfiguration": {**(current.get("lifecycleConfiguration") or {}), **configuration},
    }
    for optional in _KEPT_ON_UPDATE:
        if current.get(optional):
            update[optional] = current[optional]
    control.update_agent_runtime(**update)
    runtime = wait_for_status(control, state["id"], ("READY", "UPDATE_FAILED"))
    report(f"runtime {runtime['status']}, lifecycle {runtime.get('lifecycleConfiguration')}")
    if runtime["status"] != "READY":
        raise Refusal("the Runtime did not return to READY")


def down(
    session: Any, state: dict[str, Any], state_path: Path, report: Callable[[str], None], sleep: Callable[[float], None] = time.sleep
) -> None:
    """Delete exactly what the state file names: the Runtime, its role, its bucket, its log groups.

    Can be run again: what is gone already counts as deleted. A call that
    fails for a reason that can pass (the connection, a throttle) is tried
    again with growing pauses for five minutes. Any other failure is raised,
    and the state file stays for the next run of `down`.
    """
    control, iam, logs = session.client("bedrock-agentcore-control"), session.client("iam"), session.client("logs")
    kept = set(state.get("kept") or [])

    def attempt(what: str, action: Callable[[], Any], absent: tuple[str, ...], say: bool = True) -> bool:
        """True when the action was done, False when what it is about is absent already."""
        pause, deadline, told = 2.0, time.monotonic() + PERSIST_SECONDS, False
        while True:
            try:
                action()
            except Exception as error:  # noqa: BLE001
                code = error_code(error)
                if code in absent:
                    if say:
                        report(f"{what}: already absent")
                    return False
                if code not in PASSING or time.monotonic() >= deadline:
                    raise
                if not told:
                    told = True
                    report(f"{what}: {code}; trying again for up to {PERSIST_SECONDS // 60} minutes")
                sleep(pause)
                pause = min(pause * 2, 30.0)
                continue
            if say:
                report(f"{what}: deleted")
            return True

    if state.get("id"):
        attempt("runtime", lambda: control.delete_agent_runtime(agentRuntimeId=state["id"]), ("ResourceNotFoundException",))
        deadline = time.monotonic() + 600
        # Until the service no longer knows the Runtime: its role cannot be deleted before that.
        while time.monotonic() < deadline and attempt(
            "runtime", lambda: control.get_agent_runtime(agentRuntimeId=state["id"]), ("ResourceNotFoundException",), say=False
        ):
            sleep(5)
    if "role" in kept:
        report("role: left in place (it was not made by this state file's `up`)")
    else:
        attempt("role policy", lambda: iam.delete_role_policy(RoleName=state["role"], PolicyName="runtime"), ("NoSuchEntity",))
        attempt("role", lambda: iam.delete_role(RoleName=state["role"]), ("NoSuchEntity",))

    def empty_and_delete() -> None:
        bucket = session.resource("s3").Bucket(state["bucket"])
        bucket.object_versions.delete()
        bucket.delete()

    if "bucket" in kept:
        report("bucket: left in place (it was not made by this state file's `up`)")
    else:
        attempt("bucket", empty_and_delete, ("NoSuchBucket",))
    if state.get("id"):
        # The Runtime's own log groups: its id, a hyphen and an endpoint name. Not a Runtime whose id only begins the same.
        prefix = f"{LOG_GROUP_PREFIX}{state['id']}-"
        for page in logs.get_paginator("describe_log_groups").paginate(logGroupNamePrefix=prefix):
            for group in page.get("logGroups", []):
                if group["logGroupName"].startswith(prefix):
                    name = group["logGroupName"]
                    attempt(f"log group {name}", lambda name=name: logs.delete_log_group(logGroupName=name), ("ResourceNotFoundException",))
    state_path.unlink(missing_ok=True)
    report("state file removed")


def load(
    data: Any,
    logs: Any,
    state: dict[str, Any],
    args: Any,
    quotas: Quotas,
    idle: int,
    run: str,
    result: LoadResult,
    pilot_summary: dict[str, Any],
    report: Callable[[str], None],
    *,
    clock: Callable[[], float] = time.monotonic,
    sleep: Callable[[float], None] = time.sleep,
    wall: Callable[[], float] = time.time,
) -> float:
    """The pilot, the check that the portal can find its sessions, and the load. Returns the rate that was used.

    `result` and `pilot_summary` are the caller's, filled as the load goes, so
    that the manifest can be written whatever ends the load.
    """
    timing: dict[str, Any] = {"clock": clock, "sleep": sleep, "wall": wall}
    pilot_count = min(PILOT_SESSIONS, args.sessions)
    pilot = create_sessions(data, state["arn"], run, 0, pilot_count, min(args.rate, PILOT_RATE), **timing)
    pilot_summary.update(pilot.summary())
    if not args.measure_reap:
        result.sessions.extend(pilot.sessions)
        result.seconds += pilot.seconds
    report(f"pilot           {json.dumps(pilot_summary, sort_keys=True)}")
    if pilot.stopped_by_quota or len(pilot.sessions) < pilot_count:
        if args.measure_reap:
            # No measurement will use them up. They exist, so they are on record like any other.
            result.sessions.extend(pilot.sessions)
            result.seconds += pilot.seconds
        result.stopped_by_quota = result.stopped_by_quota or pilot.stopped_by_quota
        result.stopped_by_throttling = result.stopped_by_throttling or pilot.stopped_by_throttling
        result.stopped_by_connection = result.stopped_by_connection or pilot.stopped_by_connection
        raise Refusal("the pilot did not create all its sessions; nothing more was created")
    seconds = stream_seconds(logs, state["id"], pilot.sessions[0].id, clock=clock, sleep=sleep)
    pilot_summary["log_stream_listed_after_seconds"] = None if seconds is None else round(seconds, 1)
    if seconds is None:
        raise Refusal(
            f"the first pilot session's log stream was not listed within {STREAM_WAIT_SECONDS} s. The portal finds "
            "sessions by that stream, so this load would measure nothing; nothing more was created"
        )
    rate = args.rate
    if args.measure_reap:
        reap = measure_reap(data, state["arn"], pilot.sessions, idle, **timing)
        pilot_summary["reap"] = reap
        report(f"reap            {json.dumps(reap, sort_keys=True)}")
        measured = reap["reclaimed_within_seconds"]
        # Not reclaimed within the longest delay that was tried: plan with more than that.
        allowance = measured if measured is not None else max(args.reap_seconds, 180)
        rate = fit_rate(args.sessions, args.rate, idle, quotas, allowance, args.already_live)
        report(f"rate            {rate:g}/s with {allowance} s to reclaim a session after its idle timeout")
    remaining = args.sessions - len(result.sessions)
    create_sessions(data, state["arn"], run, pilot_count, remaining, rate, result=result, **timing)
    return rate


# --- command line ------------------------------------------------------------------------


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("command", choices=("up", "lifecycle", "load", "probe", "release", "down"))
    parser.add_argument("--expected-account", required=True)
    parser.add_argument("--region", required=True)
    parser.add_argument("--state", default="portal-validation-runtime.json", help="where `up` records what it created")
    parser.add_argument("--execute", action="store_true", help="perform the command; default prints the plan")
    parser.add_argument("--suffix", help="up: names the Runtime, role and bucket")
    parser.add_argument("--tenant-id", default="portal-validation", help="up: the Runtime's tenant-id tag")
    parser.add_argument("--environment", default="nonprod", help="up: the Runtime's environment tag")
    parser.add_argument("--idle", type=int, help="up, lifecycle: idle session timeout in seconds")
    parser.add_argument("--max", type=int, help="up, lifecycle: maximum session lifetime in seconds")
    parser.add_argument("--sessions", type=int, help="load: how many sessions to create")
    parser.add_argument("--rate", type=float, help="load: sessions per second")
    parser.add_argument("--manifest", help="load: file to write; probe, release: file to read")
    parser.add_argument("--already-live", type=int, default=0, help="load: sessions of the account that are active already")
    parser.add_argument("--reap-seconds", type=int, default=DEFAULT_REAP_SECONDS, help="load: assumed time to reclaim an idle session")
    parser.add_argument("--measure-reap", action="store_true", help="load: measure that time on the pilot sessions (uses them up)")
    parser.add_argument("--sample", type=int, default=100, help="probe: how many sessions to invoke again")
    parser.add_argument("--seed", type=int, default=0, help="probe: which sample")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = _parser()
    args = parser.parse_args(argv)
    if not ACCOUNT.fullmatch(args.expected_account):
        parser.error("--expected-account must be a 12-digit AWS account id")
    try:
        with interruptible():
            return _run(args)
    except Refusal as refusal:
        print(scrub(f"REFUSING: {refusal}", args.expected_account), file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        print(
            "interrupted. What `up` or `load` had made by then exists and is on record: `down` removes what the state "
            "file names, `release` stops the sessions of the manifest",
            file=sys.stderr,
        )
        return 130


def _run(args: Any) -> int:
    import boto3
    from botocore.config import Config

    def report(line: str) -> None:
        # Nothing that is printed holds an account id: an ARN and a bucket name are shown without it.
        print(scrub(line, args.expected_account), flush=True)

    def command(name: str, more: str = "") -> str:
        """The command line of another command of this script on the same state file, for a person to run."""
        return (
            f"python3 {sys.argv[0]} {name} {more}--expected-account <12-digit id> --region {args.region} "
            f"--state {args.state} --execute"
        )

    session = boto3.Session(region_name=args.region)
    identity = session.client("sts").get_caller_identity()
    if identity["Account"] != args.expected_account:
        raise Refusal(f"credentials belong to ...{identity['Account'][-4:]}, expected ...{args.expected_account[-4:]}")
    partition = identity["Arn"].split(":")[1]
    state_path = Path(args.state)

    if args.command == "up":
        if not args.suffix:
            raise Refusal("up needs --suffix")
        made = names(args.suffix, args.expected_account, args.region)
        if state_path.exists():
            raise Refusal(f"{state_path} exists: a Runtime was already created with it; run `down` first or name another --state")
        if args.idle or args.max:
            lifecycle_configuration(args.idle, args.max)
        for line in (f"create bucket   {made.bucket}", f"create role     {made.role}", f"create Runtime  {made.runtime}"):
            report(line)
        report(f"tags            {runtime_tags(args.tenant_id, args.environment)}")
        report("then            start one session and check that it left a log stream")
        if not args.execute:
            report("dry run: nothing was changed (pass --execute)")
            return 0
        try:
            up(session, state_path, made, args.expected_account, args.region, partition, args, report)
        except BaseException:
            if state_path.exists():
                report(f"`up` did not finish. What it made is named in {state_path}. Remove it with:  {command('down')}")
            raise
        return 0

    if not state_path.exists():
        raise Refusal(f"{state_path} does not exist; run `up` first, or name the state file with --state")
    state = json.loads(state_path.read_text())
    owned(state, args.expected_account, args.region)
    control = session.client("bedrock-agentcore-control")
    if args.command == "down" and not state.get("id") and state.get("runtime_requested"):
        # `up` asked for the Runtime and did not get to note its id. If the service made it, it is found by name.
        found = unrecorded_runtime(control, state)
        if found:
            state.update(found)
            owned(state, args.expected_account, args.region)
            if args.execute:  # a dry run changes nothing, the state file included
                write_json(state_path, state, indent=2)
            report(f"found           the Runtime `up` had asked for and not put on record: {found['arn']}")
    if state.get("arn"):
        if state["arn"].split(":")[4] != args.expected_account:
            raise Refusal("the state file's Runtime is in another account")
        try:
            tags = control.list_tags_for_resource(resourceArn=state["arn"]).get("tags", {})
        except Exception as error:  # noqa: BLE001
            if args.command != "down" or error_code(error) != "ResourceNotFoundException":
                raise
            tags = dict([SAFETY_TAG])  # already deleted: `down` removes the rest of what the state names
        require_tag(tags, state["arn"])
    elif args.command != "down":
        raise Refusal(f"{state_path} names no Runtime: `up` did not get that far. Run `down` to remove what it made")

    if args.command == "down":
        for line in (f"delete Runtime  {state.get('arn')}", f"delete role     {state['role']}", f"delete bucket   {state['bucket']}"):
            report(line)
        report(f"delete log groups {LOG_GROUP_PREFIX}{state.get('id')}-*")
        if not args.execute:
            report("dry run: nothing was changed (pass --execute)")
            return 0
        down(session, state, state_path, report)
        return 0

    if args.command == "lifecycle":
        configuration = lifecycle_configuration(args.idle, args.max)
        report(f"update Runtime  {state['arn']}: {configuration}")
        if not args.execute:
            report("dry run: nothing was changed (pass --execute)")
            return 0
        set_lifecycle(control, state, configuration, report)
        return 0

    # A load and a release make no call that their pacer did not let through: the SDK makes one
    # attempt and retries nothing by itself. A probe keeps one retry.
    paced = args.command in ("load", "release")
    data = session.client(
        "bedrock-agentcore",
        config=Config(
            max_pool_connections=WORKERS + 16, retries={"total_max_attempts": 1 if paced else 2, "mode": "standard"}, read_timeout=120
        ),
    )
    if not args.manifest:
        raise Refusal(f"{args.command} needs --manifest")
    manifest_path = Path(args.manifest)

    def stop_sessions(document: dict[str, Any], sessions: list[str]) -> dict[str, int]:
        """Stop the sessions and put on record in the manifest that they were stopped. What became of them."""
        outcome = release(data, state["arn"], sessions)
        write_json(manifest_path, {**document, "released": {"at": round(time.time(), 3), **outcome}})
        report(f"released        {json.dumps(outcome, sort_keys=True)}")
        if set(outcome) - {"stopped", "already_ended"}:
            report(f"not all of them were stopped. Run it again:  {command('release', f'--manifest {manifest_path} ')}")
        return outcome

    if args.command == "release":
        document = read_manifest(manifest_path)
        if document["runtime_arn"] != state["arn"]:
            raise Refusal("the manifest is of another Runtime than the state file's")
        sessions = sessions_to_release(document)
        listed = "listed in the manifest" if document.get("state") != "started" else (
            "by their numbers: the load did not finish and listed none, so every session it planned is stopped"
        )
        report(
            f"stop sessions   {len(sessions)} of {state['arn']}, {listed}; at {RELEASE_RATE:g}/s, "
            f"about {len(sessions) / RELEASE_RATE / 60:.1f} minutes"
        )
        if not args.execute:
            report("dry run: no session was stopped (pass --execute)")
            return 0
        outcome = stop_sessions(document, sessions)
        return 0 if not set(outcome) - {"stopped", "already_ended"} else 1

    if args.command == "probe":
        document = read_manifest(manifest_path)
        if document["runtime_arn"] != state["arn"]:
            raise Refusal("the manifest is of another Runtime than the state file's")
        report(f"invoke again    {min(args.sample, len(document['sessions']))} of {len(document['sessions'])} sessions of {state['arn']}")
        if not args.execute:
            report("dry run: nothing was invoked (pass --execute)")
            return 0
        report(json.dumps(probe(data, document, args.sample, args.seed), sort_keys=True))
        ids = boot_ids(document)
        report(f"boot ids        {json.dumps(ids, sort_keys=True)}")
        if not ids["one_for_each_session"]:
            report(
                "the sessions of this manifest share boot ids: `same_boot` does not tell a session that was kept from one "
                "that was stopped and started anew"
            )
        return 0

    # load
    if not args.sessions or not args.rate:
        raise Refusal("load needs --sessions and --rate")
    if manifest_path.exists():
        raise Refusal(f"{manifest_path} exists; a manifest is never overwritten")
    quotas = read_quotas(session.client("service-quotas"))
    lifecycle = control.get_agent_runtime(agentRuntimeId=state["id"]).get("lifecycleConfiguration") or {}
    idle = int(lifecycle.get("idleRuntimeSessionTimeout") or 900)
    report(
        f"quotas          active sessions {quotas.active_sessions:g}, new sessions {quotas.creation_rate:g}/s, "
        f"data plane {quotas.data_plane_rate:g}/s"
    )
    if args.measure_reap:
        # How long a session counts as active after its idle timeout is measured on the pilot, and
        # the rate is then set to the highest that fits. Until then only the pilot is planned.
        if idle > MAX_IDLE_FOR_REAP_MEASUREMENT:
            raise Refusal(
                f"--measure-reap waits for the idle timeout to pass, and this Runtime's is {idle} s; "
                f"set it to {MAX_IDLE_FOR_REAP_MEASUREMENT} s or less first (lifecycle --idle 60)"
            )
        check_rate(args.rate, quotas)
        check_plan(min(PILOT_SESSIONS, args.sessions), min(args.rate, PILOT_RATE), idle, quotas, args.reap_seconds, args.already_live)
        report(
            f"plan            {args.sessions} sessions on {state['arn']} (idle timeout {idle} s), at {args.rate:g}/s or "
            "the highest rate below it that the measured reclaim time allows"
        )
    else:
        planned = check_plan(args.sessions, args.rate, idle, quotas, args.reap_seconds, args.already_live)
        report(
            f"plan            {args.sessions} sessions at {args.rate:g}/s on {state['arn']} (idle timeout {idle} s): "
            f"about {planned} active at once, {args.sessions / args.rate / 60:.1f} minutes"
        )
    if not args.execute:
        report("dry run: no session was created (pass --execute)")
        return 0
    run = uuid.uuid4().hex[:8]
    result = LoadResult(requested=args.sessions)
    pilot_summary: dict[str, Any] = {}
    rate = args.rate
    # With --measure-reap the pilot's sessions are used up by the measurement and the load makes its own.
    planned = args.sessions + (min(PILOT_SESSIONS, args.sessions) if args.measure_reap else 0)
    to_release = command("release", f"--manifest {manifest_path} ")
    # On record before the first session: the run id and how many sessions are planned, from which
    # their ids follow. A load that is killed outright leaves this file, and `release` goes by it.
    write_json(manifest_path, manifest(state["arn"], run, rate, idle, result, None, planned, "started"))
    report(f"manifest        {manifest_path} (written before the first session). If this load is killed:  {to_release}")
    try:
        rate = load(data, session.client("logs"), state, args, quotas, idle, run, result, pilot_summary, report)
    finally:
        # Whatever ended the load, the sessions that exist are on record.
        result.sessions.sort(key=lambda s: s.id)
        document = manifest(state["arn"], run, rate, idle, result, pilot_summary, planned)
        write_json(manifest_path, document)
        report(f"summary         {json.dumps(result.summary(), sort_keys=True)}")
        report(f"manifest        {manifest_path}")
        if result.stopped_by_quota:
            # The stop is there to protect the account's real agents, and the load's own sessions
            # are what holds the account at its limit: they count until their idle timeout.
            report(
                f"quota           the account is at its active session quota. Stopping the {len(result.sessions)} sessions "
                f"this load made, which would count against it for up to {idle} s more"
            )
            stop_sessions(document, [created.id for created in result.sessions])
        elif result.sessions and (result.interrupted or len(result.sessions) < args.sessions):
            report(
                f"the load did not finish. Its {len(result.sessions)} sessions live until their idle timeout ({idle} s). "
                f"To stop them now:  {to_release}"
            )
    return 1 if result.stopped_by_quota or len(result.sessions) < args.sessions else 0


if __name__ == "__main__":
    sys.exit(main())
