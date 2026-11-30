# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0
"""Tests for portal_live_support.py and portal_live_recover.py. No network, no AWS call, no credentials.

Not a live module: it needs no opt-in and runs anywhere. It is kept beside
what it tests because nothing outside this directory loads those two files.
Every AWS client here is a stand-in written in this file.

What is proven is the part of the live modules that must hold when a run goes
wrong: a restoring action is repeated with growing pauses, `kill` and a
closed terminal end a run with its cleanup, every change is in a state file
before it is made and can be put back from that file later, a step that
outlasts its credentials is refused, and nothing that is printed holds an
account id, a token or a password.

Every refusal has its positive twin: a state file that names what a run does
not make and one a run wrote, keys that end and keys that last, a block of
this run and a block of somebody else, a signal that was inherited as
ignored and one that was not, a page of the identity provider that refuses
a person and one that only asks for more, a Runtime whose usage went back
to its level and one whose sessions stayed.
"""
from __future__ import annotations

import base64
import contextlib
import importlib.util
import json
import os
import shutil
import signal
import stat
import subprocess
import sys
import time
import types
import urllib.error
import uuid
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent


def _load(name: str):
    spec = importlib.util.spec_from_file_location(name, HERE / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


recover = _load("portal_live_recover")
support = recover.support

ACCOUNT, CELL = "111111111111", "222222222222"
REGION = "eu-west-1"
API = "https://portal.example/api/v1"
POOL = "eu-west-1_Example01"
RUN = "portal-live-0123456789"
RUNTIME_ARN = f"arn:aws:bedrock-agentcore:{REGION}:{CELL}:runtime/agenticai_portal_validation_x-AbCdEf1234"
QUEUE = f"https://sqs.{REGION}.amazonaws.com/{ACCOUNT}/portal-SweepQueue"
DEAD = f"https://sqs.{REGION}.amazonaws.com/{ACCOUNT}/portal-SweepDeadLetters"
MAPPING = "0f1e2d3c-4b5a-6978-8695-a4b3c2d1e0f9"
CONTAIN = "9a7b6c5d-1234-4abc-8def-0123456789ab"
POSIX = os.name == "posix"


@pytest.fixture(autouse=True, scope="session")
def _require_live_aws():
    """These tests make no AWS call: the session guard of the live tests in conftest.py does not apply to them."""


SESSION_FOR = support.session_for


@pytest.fixture(autouse=True)
def no_session_of_the_sdk(monkeypatch):
    """Whatever a test does, and whatever a defect makes the code under test do: no session is built from this machine's credentials."""

    def refuse(prefix, region, recorded=None):
        raise AssertionError(f"a test asked for a session with the {prefix} credentials of this machine")

    monkeypatch.setattr(support, "session_for", refuse)


class ServiceError(Exception):
    def __init__(self, code: str, message: str = ""):
        super().__init__(code)
        self.response = {"Error": {"Code": code, "Message": message}}


class Clock:
    """Time as a counter: half an hour of pauses passes at once."""

    def __init__(self) -> None:
        self.now = 1_800_000_000.0
        self.slept: list[float] = []

    def time(self) -> float:
        return self.now

    def monotonic(self) -> float:
        return self.now - 1_700_000_000.0

    def sleep(self, seconds: float) -> None:
        self.slept.append(seconds)
        self.now += seconds


@pytest.fixture
def clock(monkeypatch):
    fake = Clock()
    for name in ("time", "monotonic", "sleep"):
        monkeypatch.setattr(time, name, getattr(fake, name))
    return fake


def _token(claims: dict | None = None) -> str:
    def part(document: dict) -> str:
        return base64.urlsafe_b64encode(json.dumps(document).encode()).rstrip(b"=").decode()

    return f"{part({'alg': 'RS256', 'kid': 'key-1'})}.{part(claims or {'sub': 'person-1', 'exp': 1})}.c2lnbmF0dXJl"


# --- nothing that is printed holds an account id, a token or a password --------------------


@pytest.mark.parametrize(
    "text",
    [
        f"Successfully executed action arn:aws:sns:{REGION}:{ACCOUNT}:agenticai-portal-alarms-nonprod",
        f"https://sqs.{REGION}.amazonaws.com/{ACCOUNT}/portal-SweepDeadLetters",
        f"SWEEP#arn:aws:bedrock-agentcore:{REGION}:{CELL}:runtime/agenticai_portal_validation_x-AbCdEf1234",
        f"agenticai-portal-nonprod-{ACCOUNT}.auth.{REGION}.amazoncognito.com",
        # Four hexadecimal characters and a hyphen before the id: this is not the end of an 8-4-4-4-12 identifier.
        f"agenticai-portal-cafe-{ACCOUNT}.auth.{REGION}.amazoncognito.com",
        f"agenticai-portal-validation-face-{ACCOUNT}-{REGION}",
        f"{{'account': '{ACCOUNT}'}}",
    ],
)
def test_an_account_id_is_replaced_wherever_it_stands(text):
    assert ACCOUNT not in support.redact(text) and CELL not in support.redact(text)
    assert "<account>" in support.redact(text)


@pytest.mark.parametrize(
    "text",
    [
        f"9067e4f8-1234-4abc-8def-{ACCOUNT}",  # a group id whose last part is twelve digits, these twelve even
        f"[9067e4f8-1234-4abc-8def-{ACCOUNT}, 9067e4f8-1234-4abc-8def-{CELL}]",
        "3333333333333 ms",  # thirteen digits
        "portal-scale-ab12cd34-000000000000002199",  # a session id
        "T+1920 s: sweep queue (0, 1, 0)",
    ],
)
def test_what_is_not_an_account_id_is_kept(text):
    assert support.redact(text) == text


def test_tokens_and_generated_passwords_are_replaced_and_ordinary_words_are_not():
    token, secret = _token(), support.password()
    encrypted = "eyJjdHkiOiJKV1QiLCJlbmMiOiJBMjU2R0NNIn0.a2V5.aXY.Y2lwaGVydGV4dA.dGFn"  # five parts, as a refresh token has
    said = support.redact(f"claims_of('{token}') and {encrypted}; password {secret}; subject person-1")
    assert token not in said and encrypted not in said and secret not in said
    assert said == "claims_of('<token>') and <token>; password <password>; subject person-1"
    # Twin: what only begins like one is left alone.
    assert support.redact("eyJ is how a token begins; Aa1! is how a password begins") == "eyJ is how a token begins; Aa1! is how a password begins"


def test_a_report_is_scrubbed_through_and_through():
    document = {"claim": {"pk": f"SWEEP#{RUNTIME_ARN}"}, "history": [f"arn:aws:sns:{REGION}:{ACCOUNT}:topic"], "token": _token(), "n": 3}
    scrubbed = json.dumps(support.scrub(document))
    assert ACCOUNT not in scrubbed and CELL not in scrubbed and "eyJ" not in scrubbed
    assert support.scrub(document)["n"] == 3


def test_what_the_modules_say_is_redacted_and_a_terminal_that_is_gone_does_not_stop_a_cleanup(capsys, monkeypatch):
    support.tell(f"dead-letter path: {{'pk': 'SWEEP#{RUNTIME_ARN}'}}")
    support.announce(None, f"released {RUNTIME_ARN} with {_token()}")
    out = capsys.readouterr().out
    assert CELL not in out and "eyJ" not in out and out.count("<account>") == 2 and "<token>" in out

    # After a hangup the terminal is gone, and a pipe to `tee` ends with the same Ctrl-C as the run.
    def gone(*_arguments, **_keywords):
        raise BrokenPipeError(32, "Broken pipe")

    monkeypatch.setattr("builtins.print", gone)
    support.tell("cleanup: switching the mapping on")
    support.announce(None, "cleanup: switching the mapping on")

    class Capture:
        @contextlib.contextmanager
        def global_and_fixture_disabled(self):
            yield

    config = types.SimpleNamespace(pluginmanager=types.SimpleNamespace(getplugin=lambda _name: Capture()))
    support.announce(config, "cleanup: switching the mapping on")


def test_the_report_directory_is_never_the_current_one(monkeypatch, tmp_path):
    monkeypatch.delenv("PORTAL_LIVE_REPORT_DIR", raising=False)
    monkeypatch.chdir(tmp_path)
    assert support.report_directory().resolve() != tmp_path.resolve()
    # Twin: the directory that was asked for is used, and made.
    monkeypatch.setenv("PORTAL_LIVE_REPORT_DIR", str(tmp_path / "evidence"))
    assert support.report_directory() == tmp_path / "evidence" and (tmp_path / "evidence").is_dir()


# --- a restoring action is repeated ---------------------------------------------------------


def test_a_restoring_action_is_repeated_with_growing_pauses_until_it_succeeds(clock):
    said, tries = [], []

    def enable():
        tries.append(clock.now)
        if len(tries) < 7:
            raise ConnectionError("Could not connect to the endpoint URL")
        return "Enabled"

    by_hand = "Switch it on by hand:  aws lambda update-event-source-mapping --uuid x --enabled"
    assert support.insist(enable, "switching the sweeper's mapping on", said.append, by_hand) == "Enabled"
    # 5 seconds first, doubled each time, never more than a minute.
    assert clock.slept == [5, 10, 20, 40, 60, 60]
    # The way to do it by hand is said at the first failure, not when half an hour has passed.
    assert len(said) == 2 and "failed (ConnectionError: Could not connect" in said[0] and by_hand in said[0] and "done at try 7" in said[1]


def test_a_restoring_action_that_succeeds_at_once_waits_for_nothing_and_says_nothing(clock):
    said = []
    assert support.insist(lambda: "released", "releasing the Runtime", said.append, "by hand") == "released"
    assert clock.slept == [] and said == []


def test_a_restoring_action_is_given_up_after_half_an_hour_and_says_how_to_do_it_by_hand(clock):
    said, tries = [], []

    def enable():
        tries.append(1)
        raise ConnectionError("Could not connect to the endpoint URL")

    with pytest.raises(ConnectionError):
        support.insist(enable, "switching the sweeper's mapping on", said.append, "Switch it on by hand: the command")
    assert 1800 <= sum(clock.slept) < 1800 + 2 * 60 and len(tries) == len(clock.slept) + 1 and len(tries) > 30
    assert said[-1].startswith("GIVEN UP: switching the sweeper's mapping on") and "Switch it on by hand: the command" in said[-1]
    assert len(said) == 2, "one line at the first failure, one when it is given up: not one for each try"


@pytest.mark.parametrize(
    "error",
    [ServiceError("AccessDeniedException"), ServiceError("ExpiredTokenException"), ServiceError("UnrecognizedClientException"), support.Refused("not tagged")],
)
def test_a_refusal_that_waiting_does_not_change_is_given_up_at_once(clock, error):
    said, tries = [], []

    def release():
        tries.append(1)
        raise error

    with pytest.raises(type(error)):
        support.insist(release, "releasing the Runtime", said.append, "By hand: release it in the portal")
    assert len(tries) == 1 and clock.slept == []
    assert said[0].startswith("GIVEN UP") and "waiting does not change that" in said[0] and "By hand: release it in the portal" in said[0]


def test_a_throttled_restoring_action_is_tried_again(clock):
    # Twin of the refusals above: this one passes by waiting.
    answers = [ServiceError("ThrottlingException"), ServiceError("ResourceInUseException"), "ok"]

    def action():
        answer = answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer

    assert support.insist(action, "x", lambda _line: None) == "ok" and clock.slept == [5, 10]


def test_ctrl_c_ends_a_restoring_action_that_is_being_repeated(clock):
    def action():
        raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        support.insist(action, "x", lambda _line: None)
    assert clock.slept == []


def test_every_cleanup_action_runs_also_after_one_failed_and_the_first_failure_is_raised():
    ran = []

    def mapping():
        ran.append("mapping")
        raise ConnectionError("away")

    def interrupted():
        ran.append("statement")
        raise KeyboardInterrupt

    with pytest.raises(ConnectionError):
        support.in_turn(mapping, interrupted, lambda: ran.append("users"), lambda: ran.append("report"))
    assert ran == ["mapping", "statement", "users", "report"]
    # Twin: with no failure it raises nothing.
    support.in_turn(lambda: ran.append("again"))
    assert ran[-1] == "again"


# --- kill and a closed terminal end a run with its cleanup ----------------------------------


@pytest.mark.skipif(not POSIX, reason="POSIX signals")
@pytest.mark.parametrize("name", ["SIGTERM", "SIGHUP"])
def test_a_termination_signal_ends_the_run_as_ctrl_c_does_and_a_second_one_does_not_cut_the_cleanup_short(name):
    number = getattr(signal, name)
    inherited = signal.signal(number, signal.SIG_DFL)
    cleaned = []
    try:
        with pytest.raises(KeyboardInterrupt, match=name):
            with support.cleanup_on_termination():
                assert signal.getsignal(number) not in (signal.SIG_DFL, signal.SIG_IGN), "no handler: the next line would end this process"
                try:
                    os.kill(os.getpid(), number)
                    time.sleep(2)
                    pytest.fail("the signal did not interrupt the step")
                finally:
                    # The cleanup. A second `kill`, sent by someone who lost patience, is ignored.
                    os.kill(os.getpid(), number)
                    time.sleep(0.05)
                    cleaned.append("put back")
        assert cleaned == ["put back"]
        # Afterwards the signal means what it meant before.
        assert signal.getsignal(number) == signal.SIG_DFL
    finally:
        signal.signal(number, inherited)


@pytest.mark.skipif(not POSIX, reason="POSIX signals")
def test_a_signal_that_was_inherited_as_ignored_is_left_alone():
    # Twin: under `nohup` a run survives the closed terminal and goes on to its end. It still must.
    inherited = signal.signal(signal.SIGHUP, signal.SIG_IGN)
    try:
        with support.cleanup_on_termination():
            assert signal.getsignal(signal.SIGHUP) == signal.SIG_IGN
            os.kill(os.getpid(), signal.SIGHUP)
            time.sleep(0.05)
            finished = True
        assert finished and signal.getsignal(signal.SIGHUP) == signal.SIG_IGN
    finally:
        signal.signal(signal.SIGHUP, inherited)


_KILLED_MODULE = '''
import importlib.util, pathlib, sys, time
import pytest

HERE = pathlib.Path(__file__).parent
spec = importlib.util.spec_from_file_location("portal_live_support", "{support}")
support = importlib.util.module_from_spec(spec)
spec.loader.exec_module(support)


@pytest.fixture(scope="module")
def step():
    with {guard}:
        try:
            yield
        finally:
            (HERE / "teardown-ran").write_text("the fixture put back what the module changed")


def test_a_step_that_waits(step):
    try:
        (HERE / "waiting").write_text("the mapping is off")
        time.sleep(60)
    finally:
        (HERE / "finally-ran").write_text("the step put back what it changed")
'''


def _run_and_signal(tmp_path: Path, guard: str, number: int) -> subprocess.CompletedProcess:
    """A pytest run of its own with a step that waits, ended by a signal as soon as the step waits."""
    (tmp_path / "test_killed.py").write_text(_KILLED_MODULE.format(support=HERE / "portal_live_support.py", guard=guard))
    process = subprocess.Popen(
        [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "test_killed.py"],
        cwd=tmp_path,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )
    try:
        deadline = time.monotonic() + 60
        while not (tmp_path / "waiting").exists():
            assert process.poll() is None and time.monotonic() < deadline, process.communicate()[0]
            time.sleep(0.05)
        process.send_signal(number)
        out, _ = process.communicate(timeout=60)
    finally:
        if process.poll() is None:
            process.kill()
    return subprocess.CompletedProcess(process.args, process.returncode, out)


@pytest.mark.skipif(not POSIX, reason="POSIX signals")
@pytest.mark.parametrize("name", ["SIGTERM", "SIGHUP"])
def test_under_pytest_a_killed_run_runs_its_finally_blocks_and_its_teardown(tmp_path, name):
    ended = _run_and_signal(tmp_path, "support.cleanup_on_termination()", getattr(signal, name))
    assert (tmp_path / "finally-ran").exists() and (tmp_path / "teardown-ran").exists(), ended.stdout
    assert ended.returncode == 2, ended.stdout  # pytest's code for an interrupted run


@pytest.mark.skipif(not POSIX, reason="POSIX signals")
def test_without_the_guard_a_killed_run_puts_nothing_back(tmp_path):
    # What the guard is for: the same run without it ends at once, and neither block runs.
    ended = _run_and_signal(tmp_path, "__import__('contextlib').nullcontext()", signal.SIGTERM)
    assert not (tmp_path / "finally-ran").exists() and not (tmp_path / "teardown-ran").exists(), ended.stdout
    assert ended.returncode == -signal.SIGTERM


# --- credentials that end during a step -----------------------------------------------------


class _Session:
    def __init__(self, credentials):
        self.credentials = credentials

    def get_credentials(self):
        return self.credentials


def test_temporary_keys_the_sdk_cannot_renew_are_refused_and_keys_that_last_are_not():
    credentials = pytest.importorskip("botocore.credentials")
    import datetime as dt

    pasted = credentials.Credentials("ASIAEXAMPLE", "secret", "a-session-token")
    with pytest.raises(RuntimeError, match="Platform credentials are temporary keys that the SDK cannot renew"):
        support.require_lasting_credentials(_Session(pasted), "Platform")
    with pytest.raises(RuntimeError, match="no cell credentials were found"):
        support.require_lasting_credentials(_Session(None), "cell")

    # Twins: long-term keys, and temporary ones the SDK renews by itself. Asking must not renew them.
    support.require_lasting_credentials(_Session(credentials.Credentials("AKIAEXAMPLE", "secret")), "Platform")

    def refresh():
        raise AssertionError("the check renewed the credentials")

    renewed = credentials.RefreshableCredentials(
        "ASIAEXAMPLE", "secret", "token", dt.datetime.now(dt.UTC) + dt.timedelta(minutes=1), refresh, "assume-role"
    )
    support.require_lasting_credentials(_Session(renewed), "Platform")


def test_the_keys_conftest_reads_from_the_environment_with_a_session_token_are_the_ones_refused(monkeypatch):
    pytest.importorskip("boto3")
    spec = importlib.util.spec_from_file_location("portal_conftest_under_test", HERE / "conftest.py")
    conftest = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(conftest)
    monkeypatch.setenv("AWS_REGION", REGION)
    monkeypatch.setenv("AWS_ACCESS_KEY_ID_PLATFORM", "ASIAEXAMPLE")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY_PLATFORM", "secret")
    monkeypatch.setenv("AWS_SESSION_TOKEN_PLATFORM", "a-session-token")
    with pytest.raises(RuntimeError, match="cannot renew"):
        support.require_lasting_credentials(conftest._session_from_env("PLATFORM", "agenticai-platform"), "Platform")
    assert support.credential_source("PLATFORM") == {"keys": "environment"}
    # Twin: the same keys without a session token are long-term keys.
    monkeypatch.delenv("AWS_SESSION_TOKEN_PLATFORM")
    support.require_lasting_credentials(conftest._session_from_env("PLATFORM", "agenticai-platform"), "Platform")
    # A recovery builds its session from the same variables, and from the profile on record when they name none.
    assert SESSION_FOR("PLATFORM", REGION).get_credentials().access_key == "ASIAEXAMPLE"
    monkeypatch.delenv("AWS_ACCESS_KEY_ID_PLATFORM")
    monkeypatch.setenv("AWS_PROFILE_WORKLOAD", "cell-profile")
    assert support.credential_source("WORKLOAD") == {"profile": "cell-profile"}
    assert support.credential_source("PLATFORM") == {"profile": "agenticai-platform"}


# --- the state file --------------------------------------------------------------------------


def _journal(tmp_path: Path, module: str = "operations", run: str = RUN, **base):
    document = {"api": API, "region": REGION, "pool": POOL, "runtime_arn": RUNTIME_ARN, "platform_account": ACCOUNT, **base}
    return support.Journal(module, run, document, tmp_path)


def test_a_change_is_in_the_state_file_before_it_is_made_and_out_of_it_when_it_was_put_back(tmp_path):
    journal = _journal(tmp_path)
    assert journal.path == tmp_path / f"portal-live-recover-operations-{RUN}.json" and journal.path.exists()
    if POSIX:
        assert stat.S_IMODE(journal.path.stat().st_mode) == 0o600
    seen_by_the_change = []

    def switch_off():
        # What a recovery would find if the run were killed right here.
        seen_by_the_change.append(json.loads(journal.path.read_text())["pending"])

    journal.intend("mapping", "mapping", uuid=MAPPING, function="sweeper")
    switch_off()
    assert seen_by_the_change == [{"mapping": {"kind": "mapping", "uuid": MAPPING, "function": "sweeper", "since": pytest.approx(time.time(), abs=5)}}]
    journal.intend("containment", "containment", runtime_arn=RUNTIME_ARN)
    journal.note("containment", request_id=CONTAIN)
    on_disk = support.Journal.read(journal.path)
    assert on_disk.entry("containment")["request_id"] == CONTAIN and on_disk.is_pending("mapping")
    assert on_disk.document["pid"] == os.getpid() and on_disk.document["api"] == API

    journal.done("mapping")
    assert not support.Journal.read(journal.path).is_pending("mapping")
    # Something is still pending: the file stays, and the person is told how to put it back.
    said = []
    assert journal.close(said.append) == ["containment"] and journal.path.exists()
    assert "NOT PUT BACK" in said[0] and "portal_live_recover.py" in said[0] and str(journal.path) in said[0] and "--execute" in said[0]
    # Twin: with nothing pending the file is removed and nothing is said.
    journal.done("containment")
    assert journal.close(said.append) == [] and not journal.path.exists() and len(said) == 1


def test_a_change_that_cannot_be_put_on_record_is_not_made(tmp_path, monkeypatch):
    journal = _journal(tmp_path)
    changed = []

    def full(*_arguments, **_keywords):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(os, "replace", full)
    with pytest.raises(OSError):
        journal.intend("mapping", "mapping", uuid=MAPPING, function="sweeper")
        changed.append("the mapping was switched off")
    assert changed == [] and not journal.is_pending("mapping")
    # Twin: taking a change off the record must never fail a cleanup.
    monkeypatch.undo()
    journal.intend("mapping", "mapping", uuid=MAPPING, function="sweeper")
    monkeypatch.setattr(os, "replace", full)
    journal.note("mapping", state="Disabled")
    journal.done("mapping")
    assert not journal.is_pending("mapping")


@pytest.mark.parametrize(
    "content",
    [
        "",
        "not json",
        "[]",
        json.dumps({"version": 2, "run": RUN, "pending": {}}),
        json.dumps({"version": 1, "run": "somebody", "pending": {}}),
        json.dumps({"version": 1, "run": RUN}),
    ],
)
def test_a_file_that_is_not_a_state_file_is_refused(tmp_path, content):
    path = tmp_path / "other.json"
    path.write_text(content)
    with pytest.raises(support.Refused):
        support.Journal.read(path)
    with pytest.raises(support.Refused):
        support.Journal.read(tmp_path / "absent.json")


def _ended_process() -> int:
    process = subprocess.Popen([sys.executable, "-c", "pass"])
    process.wait()
    return process.pid


def _rewrite(path: Path, **changes) -> None:
    path.write_text(json.dumps({**json.loads(path.read_text()), **changes}))


@pytest.mark.skipif(not POSIX, reason="process ids")
def test_a_run_refuses_to_start_while_an_earlier_one_has_not_been_put_back(tmp_path, monkeypatch):
    monkeypatch.setenv("PORTAL_LIVE_REPORT_DIR", str(tmp_path))
    left = _journal(tmp_path, run="portal-live-aaaaaaaaaa")
    left.intend("mapping", "mapping", uuid=MAPPING, function="sweeper")
    _rewrite(left.path, pid=_ended_process())  # that run was killed
    assert support.leftovers(API) == [left.path]
    with pytest.raises(RuntimeError, match="ended without putting back what it changed") as refused:
        support.refuse_leftovers(API)
    assert "portal_live_recover.py" in str(refused.value) and str(left.path) in str(refused.value)

    # Twins. A run that is still going is not a leftover; neither is a run against another portal.
    _rewrite(left.path, pid=os.getppid())
    assert support.leftovers(API) == []
    _rewrite(left.path, pid=_ended_process(), api="https://another.example/api/v1")
    assert support.leftovers(API) == []
    # A file of an ended run that lists nothing is removed on the way, and nothing is refused.
    _rewrite(left.path, api=API, pending={})
    support.refuse_leftovers(API)
    assert not left.path.exists()


# --- the run's users -------------------------------------------------------------------------


class UserPool:
    """The portal's user pool, as far as the personas use it."""

    def __init__(self) -> None:
        self.users: dict[str, dict] = {}
        self.refuse_delete: dict[str, list[Exception]] = {}
        self.refuse_create: Exception | None = None
        self.deletes: list[str] = []

    def admin_create_user(self, UserPoolId, Username, MessageAction, UserAttributes):  # noqa: N803
        if self.refuse_create is not None:
            raise self.refuse_create
        self.users[Username] = {a["Name"]: a["Value"] for a in UserAttributes}

    def admin_set_user_password(self, **_arguments):
        pass

    def admin_add_user_to_group(self, **_arguments):
        pass

    def admin_delete_user(self, UserPoolId, Username):  # noqa: N803
        self.deletes.append(Username)
        queued = self.refuse_delete.get(Username)
        if queued:
            raise queued.pop(0)
        if Username not in self.users:
            raise ServiceError("UserNotFoundException")
        del self.users[Username]

    def list_users(self, UserPoolId, Filter, Limit):  # noqa: N803
        wanted = Filter.split('"')[1]
        return {"Users": [{"Username": name} for name, attributes in self.users.items() if attributes.get("email") == wanted]}


@pytest.fixture
def personas(tmp_path, monkeypatch):
    monkeypatch.setattr(support, "sign_in_local", lambda *_arguments: {"IdToken": _token(), "RefreshToken": "refresh"})
    pool, journal = UserPool(), _journal(tmp_path)
    return support.LocalPersonas(pool, POOL, "client", RUN, journal), pool, journal


def test_a_user_is_on_record_before_it_is_created(personas):
    people, pool, journal = personas
    people.add("security", "security-and-risk")
    assert journal.entry("users")["usernames"] == [f"{RUN}-security@example.com"]
    # A creation that is cut off, or answered by nothing, may have made the user: it stays on record and is removed.
    pool.refuse_create = ConnectionError("no answer")
    with pytest.raises(ConnectionError):
        people.add("security_b", "security-and-risk")
    assert json.loads(journal.path.read_text())["pending"]["users"]["usernames"] == [f"{RUN}-security@example.com", f"{RUN}-security_b@example.com"]
    people.remove()
    assert pool.users == {} and not journal.is_pending("users")
    assert pool.deletes == [f"{RUN}-security@example.com", f"{RUN}-security_b@example.com"]


def test_a_user_that_cannot_be_deleted_does_not_keep_the_others_and_a_second_try_deletes_only_what_is_left(personas):
    people, pool, journal = personas
    for persona in ("security", "security_b", "developer"):
        people.add(persona, "security-and-risk")
    first = f"{RUN}-security@example.com"
    pool.refuse_delete[first] = [ConnectionError("away")]
    with pytest.raises(ConnectionError):
        people.remove()
    # The two after the one that failed are gone, and the record names only the one that is left.
    assert list(pool.users) == [first] and journal.entry("users")["usernames"] == [first]
    pool.deletes.clear()
    people.remove()
    assert pool.users == {} and pool.deletes == [first] and not journal.is_pending("users")
    # Twin: a third call finds nothing to do and fails on nothing.
    people.remove()


def test_a_user_that_is_kept_on_purpose_is_neither_deleted_nor_left_on_record(personas):
    people, pool, journal = personas
    people.add("developer", "product-teams")
    people.add("planted", "product-teams")
    kept = f"{RUN}-developer@example.com"
    people.remove(keep=(kept,))
    assert list(pool.users) == [kept] and not journal.is_pending("users")
    assert journal.close(lambda _line: None) == []


class _Platform:
    """A session of the Platform account whose user pool is a stand-in."""

    def __init__(self, pool: UserPool) -> None:
        self.pool = pool

    def client(self, name: str, **_arguments):
        if name == "sts":
            return types.SimpleNamespace(get_caller_identity=lambda: {"Account": ACCOUNT})
        assert name == "cognito-idp", name
        return self.pool


@pytest.fixture
def sign_in(tmp_path, monkeypatch, clock):
    """The sign-in of a module that changes nothing but its own users, over a stand-in user pool."""
    monkeypatch.setenv("PORTAL_LIVE_REPORT_DIR", str(tmp_path))
    lasting = _token({"sub": "person-1", "exp": 4_102_444_800})
    monkeypatch.setattr(support, "sign_in_local", lambda *_arguments: {"IdToken": lasting, "RefreshToken": "refresh"})
    pool, said = UserPool(), []

    def signed_in(groups=None):
        groups = groups or {"security": "security-and-risk", "nogroup": None}
        return support.signed_in("posture", RUN, API, REGION, POOL, "client", _Platform(pool), groups, said.append)

    return signed_in, pool, said, tmp_path


def test_a_module_that_only_signs_people_in_puts_them_on_record_first_and_deletes_them_whatever_ends_it(sign_in):
    signed_in, pool, said, directory = sign_in
    state_file = directory / f"portal-live-recover-posture-{RUN}.json"
    with signed_in() as people:
        # Both are there, signed in, and on record; the record says how to delete them after a kill.
        assert sorted(pool.users) == [f"{RUN}-nogroup@example.com", f"{RUN}-security@example.com"]
        assert people.id_token("security") and people.token("nogroup")()
        on_record = json.loads(state_file.read_text())
        assert on_record["pending"]["users"]["usernames"] == [f"{RUN}-security@example.com", f"{RUN}-nogroup@example.com"]
        assert on_record["platform_account"] == ACCOUNT and on_record["api"] == API and on_record["pool"] == POOL
        # What the recovery command needs of a run that was killed here is all in the file.
        assert [key for key, _ in recover.checked(support.Journal.read(state_file))] == ["users"]
        assert "portal_live_recover.py" in said[0] and ACCOUNT not in "".join(said)
    assert pool.users == {} and not state_file.exists()

    # A check that fails, and Ctrl-C, end the run with the same cleanup.
    for ending in (AssertionError("a check failed"), KeyboardInterrupt()):
        with pytest.raises(type(ending)):
            with signed_in():
                raise ending
        assert pool.users == {} and not state_file.exists(), type(ending).__name__

    # A sign-in that raises half-way leaves nobody behind either.
    pool.refuse_create = None
    calls = []

    def second_sign_in_fails(*_arguments):
        calls.append(1)
        if len(calls) == 2:
            raise TimeoutError("the user pool did not answer")
        return {"IdToken": _token({"sub": "person-1", "exp": 4_102_444_800}), "RefreshToken": "refresh"}

    support.sign_in_local = second_sign_in_fails
    with pytest.raises(TimeoutError):
        with signed_in():
            raise AssertionError("not reached")
    assert pool.users == {} and not state_file.exists()


def test_a_user_that_cannot_be_deleted_at_once_is_deleted_at_a_later_try_and_one_that_never_can_stays_on_record(sign_in):
    signed_in, pool, said, directory = sign_in
    state_file = directory / f"portal-live-recover-posture-{RUN}.json"
    pool.refuse_delete[f"{RUN}-security@example.com"] = [ConnectionError("away"), ConnectionError("away")]
    with signed_in():
        pass
    assert pool.users == {} and not state_file.exists()
    assert any("trying again" in line for line in said) and any("done at try 3" in line for line in said), said
    # Twin: a refusal that waiting does not change is given up, said with the way by hand, and left on record.
    del said[:]
    pool.refuse_delete[f"{RUN}-security@example.com"] = [ServiceError("AccessDeniedException")] * 3
    with pytest.raises(ServiceError):
        with signed_in():
            pass
    assert list(pool.users) == [f"{RUN}-security@example.com"]
    assert json.loads(state_file.read_text())["pending"]["users"]["usernames"] == [f"{RUN}-security@example.com"]
    assert any("GIVEN UP" in line and "Delete them by hand" in line for line in said) and any("NOT PUT BACK" in line for line in said), said


def test_a_module_refuses_to_sign_anybody_in_while_an_earlier_run_against_the_same_portal_has_not_been_put_back(sign_in):
    signed_in, pool, said, directory = sign_in
    earlier = support.Journal("posture", "portal-live-0000000001", {"api": API, "region": REGION, "pool": POOL}, directory)
    earlier.intend("users", "users", pool=POOL, usernames=["portal-live-0000000001-security@example.com"])
    _rewrite(earlier.path, pid=_ended_process())
    with pytest.raises(RuntimeError, match="ended without putting back what it changed"):
        with signed_in():
            raise AssertionError("not reached")
    assert pool.users == {}
    # Twin: with that file gone the same module starts.
    earlier.path.unlink()
    with signed_in() as people:
        assert people.id_token("security")


def test_a_profile_whose_name_was_never_learned_is_found_by_its_address_and_a_local_user_is_not():
    pool = UserPool()
    pool.users = {
        "workforce_9067e4f8": {"email": "portal-saml-ab12cd34-security_a@example.com"},
        "Workforce_AbCd": {"email": "portal-saml-ab12cd34-developer@example.com"},
        "portal-live-local@example.com": {"email": "portal-saml-ab12cd34-security_a@example.com"},  # a local user with the same address
        "workforce_somebody": {"email": "somebody.else@example.com"},
    }
    addresses = ["portal-saml-ab12cd34-security_a@example.com", "portal-saml-ab12cd34-developer@example.com", "nobody@example.com"]
    assert support.federated_profiles(pool, POOL, "workforce", addresses) == ["Workforce_AbCd", "workforce_9067e4f8"]


# --- the sweeper's mapping, the alarms, the dead-letter queue --------------------------------


class Functions:
    def __init__(self, state: str = "Disabled", refusals: int = 0, function: str = "sweeper") -> None:
        self.state, self.refusals, self.function = state, refusals, function
        self.updates = 0

    def get_event_source_mapping(self, UUID):  # noqa: N803
        if self.state == "Enabling":
            self.state = "Enabled"
        return {"State": self.state, "FunctionArn": f"arn:aws:lambda:{REGION}:{ACCOUNT}:function:{self.function}"}

    def update_event_source_mapping(self, UUID, Enabled):  # noqa: N803
        self.updates += 1
        if self.refusals:
            self.refusals -= 1
            raise ServiceError("ResourceInUseException")
        self.state = "Enabling" if Enabled else "Disabling"


def test_the_mapping_is_switched_on_also_while_it_is_still_on_its_way_to_disabled(clock):
    functions = Functions(refusals=3)
    assert support.enable_mapping(functions, MAPPING) == "Enabled" and functions.updates == 4
    # Twin: a mapping that is on is not touched.
    on = Functions(state="Enabled")
    assert support.enable_mapping(on, MAPPING) == "Enabled" and on.updates == 0
    # Any other refusal is raised, for `insist` to try again.
    denied = Functions()
    denied.update_event_source_mapping = lambda **_arguments: (_ for _ in ()).throw(ServiceError("ServiceException"))
    with pytest.raises(ServiceError):
        support.enable_mapping(denied, MAPPING)


class CloudWatch:
    def __init__(self, state: str, reason: str) -> None:
        self.state, self.reason, self.set = state, reason, []

    def describe_alarms(self, AlarmNames):  # noqa: N803
        return {"MetricAlarms": [{"AlarmName": AlarmNames[0], "StateValue": self.state, "StateReason": self.reason}]}

    def set_alarm_state(self, AlarmName, StateValue, StateReason):  # noqa: N803
        self.set.append((AlarmName, StateValue))
        self.state, self.reason = StateValue, StateReason


def test_an_alarm_is_set_back_only_while_it_holds_the_runs_own_reason():
    ours = CloudWatch("ALARM", f"live validation {RUN} dead")
    assert support.restore_alarm(ours, "DeadLetters", RUN) == "set back to OK" and ours.set == [("DeadLetters", "OK")]
    # Twins: an alarm that has returned by itself is left, and so is one that is in ALARM for a cause of its own.
    back = CloudWatch("OK", "Threshold Crossed: no datapoints were breaching")
    assert support.restore_alarm(back, "DeadLetters", RUN) == "OK" and back.set == []
    real = CloudWatch("ALARM", "Threshold Crossed: 1 datapoint [1.0] was greater than or equal to the threshold (1.0)")
    assert support.restore_alarm(real, "DeadLetters", RUN).startswith("left in ALARM") and real.set == []


class Queues:
    """The sweep queue and its dead-letter queue. A message is set aside at a given time."""

    def __init__(self, clock: Clock, arrives_at: float | None, others: int = 0, waiting: int = 1) -> None:
        self.clock, self.arrives_at, self.waiting = clock, arrives_at, waiting
        self.dead = [{"MessageId": f"other-{n}", "Body": _sweep(str(uuid.uuid4()))} for n in range(others)]
        self.hidden: dict[str, float] = {}
        self.deleted: list[str] = []
        self.failing_until = 0.0
        self.purged = False

    def _tick(self) -> None:
        if self.clock.now < self.failing_until:
            raise ConnectionError("Could not connect to the endpoint URL")
        if self.arrives_at is not None and self.clock.now >= self.arrives_at:
            self.dead.append({"MessageId": "mine", "Body": _sweep(CONTAIN)})
            self.arrives_at, self.waiting = None, 0

    def get_queue_attributes(self, QueueUrl, AttributeNames):  # noqa: N803
        self._tick()
        visible = len([m for m in self.dead if self.hidden.get(m["MessageId"], 0) <= self.clock.now]) if QueueUrl == DEAD else 0
        flight = self.waiting if QueueUrl == QUEUE else 0
        names = ("ApproximateNumberOfMessages", "ApproximateNumberOfMessagesNotVisible", "ApproximateNumberOfMessagesDelayed")
        return {"Attributes": dict(zip(names, (str(visible), str(flight), "0"), strict=True))}

    def receive_message(self, QueueUrl, MaxNumberOfMessages, WaitTimeSeconds, VisibilityTimeout):  # noqa: N803
        assert QueueUrl == DEAD, "nobody but the sweeper takes a message off the sweep queue"
        self._tick()
        got = [m for m in self.dead if self.hidden.get(m["MessageId"], 0) <= self.clock.now][:MaxNumberOfMessages]
        for message in got:
            self.hidden[message["MessageId"]] = self.clock.now + VisibilityTimeout
        return {"Messages": [{**m, "ReceiptHandle": m["MessageId"]} for m in got]} if got else {}

    def delete_message(self, QueueUrl, ReceiptHandle):  # noqa: N803
        self.deleted.append(ReceiptHandle)
        self.dead = [m for m in self.dead if m["MessageId"] != ReceiptHandle]

    def change_message_visibility(self, QueueUrl, ReceiptHandle, VisibilityTimeout):  # noqa: N803
        self.hidden[ReceiptHandle] = self.clock.now + VisibilityTimeout

    def purge_queue(self, **_arguments):
        self.purged = True


def _sweep(request_id: str, number: int = 2) -> str:
    return json.dumps({"version": 1, "kind": "containment_sweep", "sweep": number, "runtime_arn": RUNTIME_ARN, "agent_id": "x", "request_id": request_id})


def _await(queues: Queues, deadline: float, said: list, wait: bool = True):
    return support.take_out_when_set_aside(queues, DEAD, QUEUE, CONTAIN, deadline, support.sweep_of, said.append, "by hand: receive and delete", wait)


def test_only_this_contains_message_is_taken_out_of_the_dead_letter_queue_and_the_others_stay_visible(clock):
    queues, said = Queues(clock, arrives_at=clock.now, others=3), []
    removed, others, ended = _await(queues, clock.now + 2700, said)
    assert ended == "removed" and removed == [{"sweep": 2, "runtime_arn": RUNTIME_ARN, "request_id": CONTAIN}] and others == 3
    assert queues.deleted == ["mine"] and len(queues.dead) == 3 and not queues.purged
    # The others were made visible again at once: the alarm that watches them still sees them.
    assert all(queues.hidden[m["MessageId"]] <= clock.now for m in queues.dead)
    assert said == [], "nothing to wait for, nothing to say"


def test_a_message_that_has_not_been_set_aside_yet_is_waited_for_and_then_removed(clock):
    started = clock.now
    queues, said = Queues(clock, arrives_at=started + 1320), []
    removed, _others, ended = _await(queues, started + 2100, said)
    assert ended == "removed" and len(removed) == 1 and queues.dead == []
    assert 1320 <= clock.now - started < 1320 + 60
    # The person is told what the wait is for, how to do it by hand, and again every five minutes.
    assert "Do not interrupt" in said[0] and "by hand: receive and delete" in said[0] and 4 <= len(said) <= 6


def test_a_connection_that_is_away_during_the_wait_is_no_reading_and_the_message_is_still_removed(clock):
    started = clock.now
    queues, said = Queues(clock, arrives_at=started + 600), []
    queues.failing_until = started + 900  # away from the first look on, also when the message arrives
    removed, _others, ended = _await(queues, started + 2100, said)
    assert ended == "removed" and len(removed) == 1 and 900 <= clock.now - started < 960


def test_a_message_that_can_no_longer_come_ends_the_wait_and_one_that_still_can_does_not(clock):
    started = clock.now
    # The claimed sweep was finished after all: nothing is set aside, and the sweep queue is empty.
    never = Queues(clock, arrives_at=None, waiting=0)
    assert _await(never, started + 2700, [])[2] == "none" and clock.now - started >= 2700
    # Twin: at the deadline the sweep queue still holds a message. It may be this contain's.
    held = Queues(clock, arrives_at=None, waiting=1)
    assert _await(held, clock.now + 60, [])[2] == "pending"
    # And the queues cannot be read at the deadline: not known, so not said to be over.
    away = Queues(clock, arrives_at=None, waiting=0)
    away.failing_until = clock.now + 10_000
    assert _await(away, clock.now + 60, [])[2] == "pending"
    # Without waiting, one look and no pause.
    slept = len(clock.slept)
    assert _await(Queues(clock, arrives_at=clock.now + 600), clock.now + 2700, [], wait=False)[2] == "pending"
    assert len(clock.slept) == slept


def test_a_poll_that_could_not_be_sent_is_no_reading_for_a_sweep_that_is_waited_for(clock):
    portal = support.Portal(API, "agent", RUNTIME_ARN)
    answers = [urllib.error.URLError("refused"), TimeoutError("timed out"), {"request_id": CONTAIN, "sweep": 2, "action": "sweep"}]

    def sweep_event(_token, _request_id, _number):
        answer = answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer

    portal.sweep_event = sweep_event
    assert portal.wait_for_sweep("token", CONTAIN, 2, deadline=clock.monotonic() + 900)["sweep"] == 2
    assert clock.slept == [15, 15]
    # Twin: an answer that is wrong is not a connection that is away. It is raised.
    portal.sweep_event = lambda *_arguments: (_ for _ in ()).throw(AssertionError((403, {"detail": "Forbidden"})))
    with pytest.raises(AssertionError):
        portal.wait_for_sweep("token", CONTAIN, 2, deadline=clock.monotonic() + 900)


# --- the recovery ----------------------------------------------------------------------------


class Control:
    def __init__(self, tagged: bool = True, contained: bool = True) -> None:
        self.tagged, self.contained, self.calls = tagged, contained, []

    def list_tags_for_resource(self, resourceArn):  # noqa: N803
        return {"tags": {"portal-containment-test": "allowed"} if self.tagged else {"tenant-id": "ws1"}}

    def get_resource_policy(self, resourceArn):  # noqa: N803
        if not self.contained:
            raise ServiceError("ResourceNotFoundException")
        return {"policy": json.dumps({"Version": "2012-10-17", "Statement": [{"Sid": support.CONTAINMENT_SID, "Effect": "Deny"}]})}

    def delete_resource_policy(self, resourceArn):  # noqa: N803
        self.calls.append("delete_resource_policy")
        self.contained = False


class Account:
    """What a killed run of the operations module left, and the clients a recovery reaches it with."""

    def __init__(self, clock: Clock, tmp_path: Path) -> None:
        self.clock = clock
        self.functions, self.control, self.pool = Functions(), Control(), UserPool()
        self.cloudwatch = CloudWatch("ALARM", f"live validation {RUN} dead")
        self.queues = Queues(clock, arrives_at=clock.now + 900)
        users = [f"{RUN}-security@example.com", f"{RUN}-security_b@example.com"]
        self.pool.users = {name: {"email": name} for name in users} | {"somebody@example.com": {"email": "somebody@example.com"}}
        self.asked: list[tuple[str, str, str]] = []
        self.journal = _journal(tmp_path)
        self.journal.intend("users", "users", pool=POOL, usernames=users)
        self.journal.intend("alarm_dead", "alarm", name="DeadLetters", reason=f"live validation {RUN} dead")
        self.journal.intend(
            "dead_letter", "dead_letter", dead_letter_queue=DEAD, sweep_queue=QUEUE, request_id=CONTAIN, contained_at=clock.now, deadline=clock.now + 2700
        )
        self.journal.intend("containment", "containment", runtime_arn=RUNTIME_ARN, agent_id="x", request_id=CONTAIN)
        self.journal.intend("mapping", "mapping", uuid=MAPPING, function="sweeper")

    def client(self, account: str, service: str, region: str):
        self.asked.append((account, service, region))
        clients = {"lambda": self.functions, "bedrock-agentcore-control": self.control, "cognito-idp": self.pool}
        return {**clients, "cloudwatch": self.cloudwatch, "sqs": self.queues}[service]

    def recover(self, execute: bool, wait: bool = True) -> tuple[int, list[str]]:
        said: list[str] = []
        code = recover.recover(support.Journal.read(self.journal.path), self.client, execute, wait, said.append)
        return code, said


@pytest.fixture
def killed(clock, tmp_path, monkeypatch):
    # The product's own decoder is not needed for a recovery, and may not be importable where one is run.
    monkeypatch.setattr(support, "product", lambda _module: (_ for _ in ()).throw(RuntimeError("could not be imported")))
    return Account(clock, tmp_path)


def test_without_execute_a_recovery_lists_what_is_pending_and_how_to_do_it_by_hand_and_changes_nothing(killed):
    code, said = killed.recover(execute=False)
    text = "\n".join(said)
    assert code == 0 and killed.asked == [], "a dry run makes no AWS call at all"
    assert killed.functions.state == "Disabled" and killed.control.contained and killed.journal.path.exists()
    assert "5 pending" in said[0] and "dry run: nothing was changed (pass --execute)" in said[-1]
    # In the order they will be put back, each with the way to do it by hand.
    kinds = [line.split()[1:4] for line in said if line.startswith("pending")]
    assert [words[0] for words in kinds] == ["the", "the", "sweep", "the", "2"]
    assert f"aws lambda update-event-source-mapping --uuid {MAPPING} --enabled --region {REGION}" in text
    assert "never purge the queue" in text and "admin-delete-user" in text and "set-alarm-state" in text
    # No account id, although the file holds two ARNs and two queue addresses.
    assert ACCOUNT not in text and CELL not in text


def test_with_execute_a_recovery_puts_back_everything_a_killed_run_left_and_removes_the_file(killed):
    code, said = killed.recover(execute=True)
    assert code == 0, said
    assert killed.functions.state == "Enabled"
    assert not killed.control.contained and killed.control.calls == ["delete_resource_policy"]
    assert killed.queues.deleted == ["mine"] and not killed.queues.purged
    assert killed.cloudwatch.set == [("DeadLetters", "OK")]
    # Exactly the run's two users. The other user of the pool is still there.
    assert list(killed.pool.users) == ["somebody@example.com"]
    assert not killed.journal.path.exists() and "the state file was removed" in said[-1]
    # The mapping first: it keeps an environment's background sweeps off.
    services = [service for _account, service, _region in killed.asked]
    assert services[0] == "lambda" and services.index("lambda") < services.index("bedrock-agentcore-control") < services.index("sqs")
    assert ("cell", "bedrock-agentcore-control", REGION) in killed.asked and ("platform", "lambda", REGION) in killed.asked
    text = "\n".join(said)
    assert ACCOUNT not in text and CELL not in text


def test_a_recovery_can_be_run_again_and_puts_back_only_what_is_still_pending(killed):
    # The connection is away for the whole first run of half an hour for each action. Everything is left.
    killed.functions.get_event_source_mapping = lambda **_arguments: (_ for _ in ()).throw(ConnectionError("away"))
    original = killed.control.list_tags_for_resource
    killed.control.list_tags_for_resource = lambda **_arguments: (_ for _ in ()).throw(ConnectionError("away"))
    code, said = killed.recover(execute=True)
    assert code == 1 and killed.journal.path.exists()
    left = support.Journal.read(killed.journal.path).pending()
    assert sorted(left) == ["containment", "mapping"], "what could be put back was, and is off the record"
    assert any(line.startswith("GIVEN UP") and "update-event-source-mapping" in line for line in said)
    assert "NOT PUT BACK" in said[-1]
    # Later, with the connection back.
    del killed.functions.get_event_source_mapping
    killed.control.list_tags_for_resource = original
    killed.asked.clear()
    code, said = killed.recover(execute=True)
    assert code == 0 and killed.functions.state == "Enabled" and not killed.control.contained and not killed.journal.path.exists()
    assert {service for _account, service, _region in killed.asked} == {"lambda", "bedrock-agentcore-control"}


def test_a_recovery_that_is_asked_not_to_wait_leaves_a_message_that_has_not_arrived_on_record(killed):
    code, said = killed.recover(execute=True, wait=False)
    assert code == 1 and sorted(support.Journal.read(killed.journal.path).pending()) == ["dead_letter"]
    assert any("has not been set aside" in line for line in said) and killed.queues.deleted == []
    # Twin: run again once it is there.
    killed.clock.now += 1000
    code, _said = killed.recover(execute=True, wait=False)
    assert code == 0 and killed.queues.deleted == ["mine"] and not killed.journal.path.exists()


def test_a_recovery_does_not_lift_a_block_from_a_runtime_without_the_validation_tag(killed):
    killed.control.tagged = False
    code, said = killed.recover(execute=True)
    assert code == 1 and killed.control.contained and killed.control.calls == []
    assert any("GIVEN UP" in line and "not tagged portal-containment-test=allowed" in line for line in said)
    assert sorted(support.Journal.read(killed.journal.path).pending()) == ["containment"]


def test_a_recovery_does_not_switch_on_a_mapping_of_another_function(killed):
    killed.functions.function = "billing-export"
    code, said = killed.recover(execute=True)
    assert code == 1 and killed.functions.state == "Disabled" and killed.functions.updates == 0
    assert any("GIVEN UP" in line and "is not the one of the function sweeper" in line for line in said)
    # Also one whose name only ends the same.
    killed.functions.function = "another-sweeper"
    assert killed.recover(execute=True)[0] == 1 and killed.functions.updates == 0
    # Twin: the mapping of the function's alias or version is the function's.
    killed.functions.function = "sweeper:live"
    assert killed.recover(execute=True)[0] == 0 and killed.functions.state == "Enabled"


@pytest.mark.parametrize(
    "key,change",
    [
        ("users", {"usernames": ["somebody@example.com"]}),  # not this run's
        ("users", {"usernames": ["portal-live-ffffffffff-security@example.com"]}),  # another run's
        ("users", {"usernames": "all"}),
        ("mapping", {"uuid": "arn:aws:lambda:eu-west-1:111111111111:function:x"}),
        ("mapping", {"function": ""}),
        ("containment", {"runtime_arn": "arn:aws:s3:::bucket"}),
        ("dead_letter", {"request_id": "*"}),
        ("dead_letter", {"dead_letter_queue": "file:///tmp/queue"}),
        ("dead_letter", {"deadline": "soon"}),
        ("alarm_dead", {"name": ""}),
        ("alarm_dead", {"kind": "purge"}),
    ],
)
def test_a_state_file_that_names_what_a_run_does_not_make_is_refused_before_anything_is_changed(killed, key, change):
    document = json.loads(killed.journal.path.read_text())
    document["pending"][key].update(change)
    killed.journal.path.write_text(json.dumps(document))
    with pytest.raises(support.Refused, match="Nothing was changed"):
        killed.recover(execute=True)
    assert killed.asked == [] and killed.functions.state == "Disabled" and len(killed.pool.users) == 3


def test_the_profiles_of_federated_people_are_put_back_by_name_and_by_address(clock, tmp_path):
    pool = UserPool()
    pool.users = {
        "workforce_known": {"email": "portal-saml-ab12cd34-security_a@example.com"},
        "workforce_never_learned": {"email": "portal-saml-ab12cd34-developer@example.com"},
        "workforce_somebody": {"email": "somebody.else@example.com"},
    }
    journal = _journal(tmp_path, module="federated-saml")
    addresses = ["portal-saml-ab12cd34-security_a@example.com", "portal-saml-ab12cd34-developer@example.com"]
    journal.intend("federated_users", "federated_users", pool=POOL, provider="workforce", usernames=["workforce_known"], addresses=addresses)
    assert recover.recover(support.Journal.read(journal.path), lambda *_arguments: pool, True, True, lambda _line: None) == 0
    assert list(pool.users) == ["workforce_somebody"] and not journal.path.exists()
    # Twin of the refusals: a name that is not a profile of the provider is not deleted.
    other = _journal(tmp_path, module="federated-saml", run="portal-live-bbbbbbbbbb")
    other.intend("federated_users", "federated_users", pool=POOL, provider="workforce", usernames=["somebody@example.com"], addresses=[])
    with pytest.raises(support.Refused):
        recover.recover(support.Journal.read(other.path), lambda *_arguments: pool, True, True, lambda _line: None)


def test_the_command_refuses_credentials_that_cannot_be_used_before_it_puts_anything_back(tmp_path, capsys, monkeypatch, clock):
    journal = _journal(tmp_path)
    journal.intend("mapping", "mapping", uuid=MAPPING, function="sweeper")
    journal.intend("containment", "containment", runtime_arn=RUNTIME_ARN)
    _rewrite(journal.path, pid=_ended_process() if POSIX else -1)
    asked = []

    class NoSuchProfile(Exception):
        """What the SDK raises for a profile that is not configured."""

    NoSuchProfile.__name__ = "ProfileNotFound"

    def session_for(prefix, region, recorded=None):
        asked.append(prefix)
        raise NoSuchProfile("The config profile (agenticai-platform) could not be found")

    monkeypatch.setattr(support, "session_for", session_for)
    assert recover.main([str(journal.path), "--execute"]) == 2
    err = capsys.readouterr().err
    assert "REFUSING: the platform credentials cannot be used (ProfileNotFound" in err and "AWS_PROFILE_PLATFORM" in err
    # At once: not after half an hour of trying again, and with nothing taken off the record.
    assert asked == ["PLATFORM"] and clock.slept == [] and sorted(support.Journal.read(journal.path).pending()) == ["containment", "mapping"]

    # Credentials of another account are refused the same way.
    class Sts:
        def get_caller_identity(self):
            return {"Account": "333333333333"}

    monkeypatch.setattr(support, "session_for", lambda *_arguments: types.SimpleNamespace(client=lambda name, **_more: Sts()))
    assert recover.main([str(journal.path), "--execute"]) == 2
    err = capsys.readouterr().err
    assert "credentials belong to ...3333, and the run used ...1111" in err and "333333333333" not in err
    # Twin: without --execute no credentials are asked for at all.
    monkeypatch.setattr(support, "session_for", session_for)
    asked.clear()
    assert recover.main([str(journal.path)]) == 0 and asked == []
    assert recover.needed_accounts(support.Journal.read(journal.path)) == ["platform", "cell"]


def test_a_configuration_that_waiting_does_not_mend_is_not_tried_again(clock):
    class ProfileNotFound(Exception):
        pass

    tries = []

    def action():
        tries.append(1)
        raise ProfileNotFound("The config profile (x) could not be found")

    with pytest.raises(ProfileNotFound):
        support.insist(action, "switching the mapping on", lambda _line: None)
    assert len(tries) == 1 and clock.slept == []


def test_the_command_refuses_a_file_that_is_not_a_state_file_and_one_whose_run_is_still_going(tmp_path, capsys):
    (tmp_path / "other.json").write_text("{}")
    assert recover.main([str(tmp_path / "other.json"), "--execute"]) == 2
    assert "REFUSING" in capsys.readouterr().err
    if not POSIX:
        return
    journal = _journal(tmp_path)
    journal.intend("mapping", "mapping", uuid=MAPPING, function="sweeper")
    _rewrite(journal.path, pid=os.getppid())
    assert recover.main([str(journal.path), "--execute"]) == 2
    err = capsys.readouterr().err
    assert "is still going" in err and f"kill {os.getppid()}" in err
    # Twin: the file of a run that has ended is read, and without --execute nothing is called.
    _rewrite(journal.path, pid=_ended_process())
    assert recover.main([str(journal.path)]) == 0
    assert "dry run: nothing was changed" in capsys.readouterr().out and journal.path.exists()


# --- what pytest itself prints about a live module ------------------------------------------

_LEAKY_MODULE = '''
import pytest


@pytest.fixture(autouse=True, scope="session")
def _require_live_aws():
    """No AWS here."""


def test_that_fails_with_an_arn_and_a_token_in_its_message():
    print("captured: arn:aws:sns:eu-west-1:{account}:topic")
    body = {{"runtime_arn": "arn:aws:bedrock-agentcore:eu-west-1:{account}:runtime/x-AbCdEf1234"}}
    token = "{token}"
    assert token == "", (403, body)


def test_that_passes_and_prints():
    print("queue https://sqs.eu-west-1.amazonaws.com/{account}/portal-SweepQueue")


def test_that_is_skipped():
    pytest.skip("not on arn:aws:iam::{account}:role/x")
'''


def test_what_pytest_shows_of_a_live_module_holds_no_account_id_and_no_token(tmp_path):
    for name in ("conftest.py", "portal_live_support.py"):
        shutil.copy(HERE / name, tmp_path / name)
    token = _token()
    leaky = _LEAKY_MODULE.format(account=ACCOUNT, token=token)
    (tmp_path / "test_agent_factory_portal_probe.py").write_text(leaky)
    # Twin: a module that is not one of the portal's live modules is shown as pytest shows it.
    (tmp_path / "test_other_probe.py").write_text(leaky)

    def run(module: str) -> str:
        environment = {k: v for k, v in os.environ.items() if not k.startswith("PORTAL_")}
        ended = subprocess.run(
            [sys.executable, "-m", "pytest", "-p", "no:cacheprovider", "-rA", "-vv", "--tb=long", module],
            cwd=tmp_path, capture_output=True, text=True, env=environment, timeout=120,
        )
        assert "1 failed, 1 passed, 1 skipped" in ended.stdout, ended.stdout + ended.stderr
        return ended.stdout + ended.stderr

    shown = run("test_agent_factory_portal_probe.py")
    assert ACCOUNT not in shown and token not in shown and "eyJ" not in shown
    assert shown.count("<account>") >= 4 and "<token>" in shown
    assert ACCOUNT in run("test_other_probe.py")


# --- a sign-in the identity provider refuses is known by its page -------------------------------

# What AWS IAM Identity Center showed, word for word, on 2026-11-30: to a person who is not assigned to the
# application, and to a person who is in no group while the application maps groups.
NOT_ASSIGNED = (
    "Application sign in error\nAn error occurred while signing in to the application\nNo access\n"
    "Confirm with your administrator that you have access to the application and that your primary email address is assigned in IAM Identity Center.\nTry again"
)
IN_NO_GROUP = NOT_ASSIGNED.replace("No access", "Bad input")


def test_the_identity_providers_refusal_page_is_known_and_says_why():
    assert support.sign_in_refusal(NOT_ASSIGNED) == "No access"
    assert support.sign_in_refusal(IN_NO_GROUP) == "Bad input"
    # Whatever stands around it, and however the heading is written.
    assert support.sign_in_refusal(f"AWS access portal\n\n  {NOT_ASSIGNED.upper()}  ") == "NO ACCESS"
    assert support.sign_in_refusal("Application sign in error") == "Application sign in error"
    # Twin: the pages a sign-in passes on its way are not refusals, and neither is running text that holds the words.
    for page in (
        "",
        None,
        "Sign in\nUsername\nNext",
        "Additional verification required\nEnter the code from your authenticator app",
        "Incorrect username or password",
        "portal live validation: signed in",
        "If you see an application sign in error, ask your administrator.",
        "An error occurred while signing in to the application",
    ):
        assert support.sign_in_refusal(page) is None, page


def _live_module(monkeypatch, name: str, **environment: str):
    """A live module, loaded as it is when it is opted in. Loading it makes no call."""
    for key in [key for key in os.environ if key.startswith("PORTAL_")]:
        monkeypatch.delenv(key)
    for key, value in {"PORTAL_API_BASE_URL": API, "PORTAL_REGION": REGION, **environment}.items():
        monkeypatch.setenv(key, value)
    # The module registers a copy of the shared helper under its name: put back afterwards.
    monkeypatch.setitem(sys.modules, "portal_live_support", sys.modules.get("portal_live_support"))
    spec = importlib.util.spec_from_file_location(f"{name}_under_test", HERE / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class SignInPages:
    """An identity provider's sign-in pages as the federated module's loop meets them: fields by kind, and the page's text.

    `pages` are (the kinds of field the page holds, its text), in the order
    a person passes them. Sending a field with Enter leads to the next.
    """

    def __init__(self, module, clock, pages: list[tuple[set[str], str]], captured: dict | None = None) -> None:
        self.kinds = {module.USERNAME_FIELD: "username", module.PASSWORD_FIELD: "password", module.CODE_FIELD: "code"}
        self.clock, self.pages, self.at, self.typed, self.captured = clock, pages, 0, [], captured

    def locator(self, selector: str):
        page, kind = self, self.kinds[selector]

        def press(key: str) -> None:
            page.at = min(page.at + 1, len(page.pages) - 1)
            if page.captured is not None and page.at == len(page.pages) - 1:
                page.captured["url"] = "https://portal.example/auth/callback?code=c"  # the user pool answered with the callback

        field = types.SimpleNamespace(fill=lambda value: page.typed.append(kind), press=press)
        return types.SimpleNamespace(count=lambda: int(kind in page.pages[page.at][0]), first=field)

    def inner_text(self, selector: str) -> str:
        return self.pages[self.at][1]

    def wait_for_timeout(self, milliseconds: int) -> None:
        self.clock.sleep(milliseconds / 1000)


@pytest.fixture
def federated(monkeypatch):
    pytest.importorskip("botocore")
    # The loop takes the browser's own error type from the package: a stand-in where it is not installed.
    browser = types.ModuleType("playwright.sync_api")
    browser.Error = type("Error", (Exception,), {})
    monkeypatch.setitem(sys.modules, "playwright", types.ModuleType("playwright"))
    monkeypatch.setitem(sys.modules, "playwright.sync_api", browser)
    return _live_module(monkeypatch, "test_agent_factory_portal_federated", PORTAL_FEDERATED="saml")


PERSON = {"username": "portal-saml-ab12cd34-unassigned", "password": "x", "totp_secret": None}
SIGN_IN = [({"username"}, "Sign in\nUsername"), ({"password"}, "Sign in\nPassword")]


def test_a_sign_in_the_identity_provider_refuses_ends_at_once_and_says_why(federated, clock):
    """It waited out its 90 seconds before: no callback comes for a person the identity provider turns away."""
    for page_text, why in ((NOT_ASSIGNED, "No access"), (IN_NO_GROUP, "Bad input")):
        clock.slept.clear()
        captured: dict = {}
        page = SignInPages(federated, clock, [*SIGN_IN, (set(), page_text)])
        federated._identity_center_sign_in(page, PERSON, captured, federated.SIGN_IN_SECONDS)
        assert captured == {"refused": why} and page.typed == ["username", "password"]
        assert sum(clock.slept) <= 5, f"a refused sign-in was waited for {sum(clock.slept)} seconds"


def test_a_sign_in_that_only_takes_its_time_is_waited_for_and_one_that_arrives_ends_with_its_callback(federated, clock):
    # A page the module does not know (a prompt it has no secret for) is no refusal: the whole time is given to it.
    captured: dict = {}
    page = SignInPages(federated, clock, [*SIGN_IN, (set(), "Additional verification required\nEnter the code from your authenticator app")])
    federated._identity_center_sign_in(page, PERSON, captured, federated.SIGN_IN_SECONDS)
    assert captured == {} and federated.SIGN_IN_SECONDS <= sum(clock.slept) <= federated.SIGN_IN_SECONDS + 2
    # Twin: a person who is let in. The loop ends with the callback, and no page was taken for a refusal on the way.
    clock.slept.clear()
    captured = {}
    page = SignInPages(federated, clock, [*SIGN_IN, (set(), "portal live validation: signed in")], captured)
    federated._identity_center_sign_in(page, PERSON, captured, federated.SIGN_IN_SECONDS)
    assert set(captured) == {"url"} and sum(clock.slept) <= 5


# --- a Runtime's usage, as the service's own metric shows it --------------------------------------

MINUTE = 60
M0 = 1_800_000_040 - 1_800_000_040 % MINUTE  # the start of the minute in which the Runtime was contained
# The run as it was measured on 2026-11-30 with 2,200 sessions: the load began five minutes before the contain
# and took 156 seconds; the first sweep had ended 130 seconds after the contain; the Runtime was invoked again
# in the 24th minute.
RUN_TIMES = {"load_began": M0 - 5 * MINUTE, "load_ended": M0 - 5 * MINUTE + 156, "contained_at": M0 + 10, "swept_at": M0 + 140, "until": M0 + 23 * MINUTE + 30}


def _measured(after: dict[int, float] | None = None, probe: bool = True) -> dict[int, float]:
    """The one-minute sums as they were measured, by the minute after the contain: 0.027 before the load, about 55 live, 41, 17, 0.055."""
    series = {M0 + minute * MINUTE: 0.027 for minute in range(-21, -5)}
    series.update({M0 - 5 * MINUTE: 9.1, M0 - 4 * MINUTE: 31.0, M0 - 3 * MINUTE: 52.4, M0 - 2 * MINUTE: 55.2, M0 - MINUTE: 54.8})
    series.update({M0: 41.0, M0 + MINUTE: 17.0, M0 + 2 * MINUTE: 0.055})
    series.update({M0 + minute * MINUTE: value for minute, value in (after or {}).items()})
    if probe:
        # The hundred sessions the last probe starts, from the minute the Runtime is invoked again.
        series.update({M0 + 23 * MINUTE: 1.3, M0 + 24 * MINUTE: 2.5})
    return series


def test_usage_that_went_back_to_its_level_before_the_load_is_said_to_have_returned():
    found = support.usage_verdict(_measured(), **RUN_TIMES)
    assert found["verdict"] == "returned", found
    assert (found["before"], found["before_minutes"], found["live"], found["live_minutes"]) == (0.027, 15, 55.0, 2), found
    # At most the level before the load and one percent of what the load added.
    assert found["at_most"] == pytest.approx(0.027 + 0.01 * (55.0 - 0.027))
    # The minutes from five minutes after the first sweep's end to the one before the Runtime was invoked again.
    # None of them holds a datapoint, and a later minute does: the service had published past them, so nothing ran.
    assert (found["judged_minutes"], found["known_minutes"], found["highest_judged"]) == (15, 15, 0.0), found
    assert found["minutes_after_the_contain"] == {"+0": 41.0, "+1": 17.0, "+2": 0.055} and "15 of the 15 minutes" in found["detail"]
    # A little that is left, as it was measured in the third minute, is about the level before the load.
    assert support.usage_verdict(_measured({minute: 0.055 for minute in range(8, 23)}), **RUN_TIMES)["verdict"] == "returned"


def test_usage_of_sessions_that_were_left_running_is_said_not_to_have_returned():
    """Three hundred of the 2,200 sessions go on using what they used: 7.5 a minute."""
    found = support.usage_verdict(_measured({minute: 7.5 for minute in range(2, 23)}), **RUN_TIMES)
    assert found["verdict"] == "not_returned" and found["highest_judged"] == 7.5, found
    assert "15 of the 15 minutes that are known" in found["detail"] and "the highest was 7.5" in found["detail"], found["detail"]
    # One such minute among the judged ones is enough, and what is left of the contain's own minutes is not judged.
    assert support.usage_verdict(_measured({12: 0.7}), **RUN_TIMES)["verdict"] == "not_returned"
    assert support.usage_verdict(_measured({3: 9.0, 7: 0.9}), **RUN_TIMES)["verdict"] == "returned"


def test_a_minute_the_service_has_not_published_yet_is_not_taken_for_no_usage():
    # Nothing after the third minute, and the minutes of the last probe are not there yet: the service may be late.
    late = support.usage_verdict(_measured(probe=False), **RUN_TIMES)
    assert late["verdict"] == "not_shown" and late["known_minutes"] == 0 and "published nothing yet" in late["detail"], late
    assert "its newest datapoint is of the minute that began 110 s after the contain" in late["detail"], late["detail"]
    # Published up to the tenth minute: the minutes up to it are known, the ones after it are not.
    partly = support.usage_verdict(_measured({10: 0.03}, probe=False), **RUN_TIMES)
    assert (partly["verdict"], partly["known_minutes"], partly["judged_minutes"]) == ("returned", 3, 15), partly
    # Published up to the tenth minute, where sessions still ran: that is known already.
    assert support.usage_verdict(_measured({10: 7.5}, probe=False), **RUN_TIMES)["verdict"] == "not_returned"
    # Nothing at all for the time the sessions were live, or a load that does not show: nothing can be said.
    nothing = {minute: value for minute, value in _measured().items() if minute < RUN_TIMES["load_began"]}
    assert support.usage_verdict(nothing, **RUN_TIMES)["verdict"] == "not_shown"
    assert "no datapoint for the time the sessions were live" in support.usage_verdict({}, **RUN_TIMES)["detail"]
    flat = dict.fromkeys(_measured(), 0.027)
    assert "does not show this load" in support.usage_verdict(flat, **RUN_TIMES)["detail"]
    # The Runtime was invoked again before a whole minute could be judged.
    early = support.usage_verdict(_measured(), **{**RUN_TIMES, "until": M0 + 8 * MINUTE + 30})
    assert early["verdict"] == "not_shown" and early["judged_minutes"] == 0 and "no whole minute" in early["detail"], early


def test_the_levels_before_a_load_and_while_its_sessions_live_are_read_from_the_minutes_that_are_whole():
    levels = support.usage_levels(_measured(), RUN_TIMES["load_began"], RUN_TIMES["load_ended"], RUN_TIMES["contained_at"])
    # The middle value of the quarter of an hour before the load, and of the whole minutes between its end and the contain.
    assert levels == {"before": 0.027, "before_minutes": 15, "live": 55.0, "live_minutes": 2}, levels
    # A Runtime that ran nothing before the load: the service published nothing, and that is no usage.
    fresh = {minute: value for minute, value in _measured().items() if minute >= RUN_TIMES["load_began"]}
    assert support.usage_levels(fresh, RUN_TIMES["load_began"], RUN_TIMES["load_ended"], RUN_TIMES["contained_at"])["before"] == 0.0
    # Contained half a minute after the load: no whole minute lies between, so the highest minute since the load began stands for it.
    at_once = support.usage_levels(_measured(), RUN_TIMES["load_began"], RUN_TIMES["load_ended"], RUN_TIMES["load_ended"] + 30)
    assert (at_once["live"], at_once["live_minutes"]) == (55.2, 0), at_once
    assert support.usage_levels({}, RUN_TIMES["load_began"], RUN_TIMES["load_ended"], RUN_TIMES["contained_at"])["live"] is None


def test_the_usage_is_asked_for_as_the_service_publishes_it():
    import datetime as dt

    asked: list[dict] = []
    runtime = RUNTIME_ARN

    def get_metric_statistics(**arguments):
        asked.append(arguments)
        # As the service answers: in no order, each with the start of its minute.
        points = [(M0 + 2 * MINUTE, 0.055), (M0, 41.0), (M0 + MINUTE, 17.0)]
        stamped = [(dt.datetime.fromtimestamp(at, dt.timezone.utc), value) for at, value in points]  # noqa: UP017 - also on a Python older than 3.11
        return {"Label": "MemoryUsed-GBHours", "Datapoints": [{"Timestamp": at, "Sum": value, "Unit": "None"} for at, value in stamped]}

    series = support.runtime_usage(types.SimpleNamespace(get_metric_statistics=get_metric_statistics), runtime, M0 - 20 * MINUTE + 7, M0 + 3 * MINUTE + 20)
    assert series == {M0: 41.0, M0 + MINUTE: 17.0, M0 + 2 * MINUTE: 0.055}
    (request,) = asked
    asked_for = (request["Namespace"], request["MetricName"], request["Period"], request["Statistics"])
    assert asked_for == ("AWS/Bedrock-AgentCore", "MemoryUsed-GBHours", 60, ["Sum"])
    assert request["Dimensions"] == [{"Name": "Resource", "Value": runtime}, {"Name": "Service", "Value": "AgentCore.Runtime"}]
    # Whole minutes, from the one that holds the first moment to the end of the one that holds the last.
    assert (request["StartTime"].timestamp(), request["EndTime"].timestamp()) == (M0 - 20 * MINUTE, M0 + 4 * MINUTE)
    # More minutes than one answer holds are asked for in turn.
    asked.clear()
    support.runtime_usage(types.SimpleNamespace(get_metric_statistics=get_metric_statistics), runtime, M0 - 2000 * MINUTE, M0)
    assert len(asked) == 2 and asked[0]["EndTime"] == asked[1]["StartTime"]
    assert (asked[0]["EndTime"] - asked[0]["StartTime"]).total_seconds() == support.USAGE_MINUTES_A_REQUEST * MINUTE


# --- the portal stack's audit table ----------------------------------------------------------------


def test_the_audit_table_is_taken_by_its_name_and_not_by_its_place_in_the_stack():
    """Where billed cost is on, the portal stack holds two tables. Three checks took the first one that was listed."""

    def stack(*resources):
        listed = [{"ResourceType": kind, "LogicalResourceId": logical, "PhysicalResourceId": physical} for kind, logical, physical in resources]
        pages = [{"StackResourceSummaries": listed[:1]}, {"StackResourceSummaries": listed[1:]}]
        return types.SimpleNamespace(get_paginator=lambda operation: types.SimpleNamespace(paginate=lambda StackName: pages))  # noqa: N803

    table = "AWS::DynamoDB::Table"
    audit, cost = (table, "AuditTable1C2D3E4F", "portal-audit"), (table, "CostSnapshots2AA149D8", "portal-cost-snapshots")
    function = ("AWS::Lambda::Function", "ApiHandler5E7490E8", "portal-api")
    for listed in ((audit, cost, function), (cost, function, audit)):
        assert support.audit_table(stack(*listed), "portal") == "portal-audit"
    # A stack without governed actions has no audit table: said, and the other table is not taken for it.
    with pytest.raises(RuntimeError, match="holds 0 resources of type AWS::DynamoDB::Table"):
        support.audit_table(stack(cost, function), "portal")
    # No live module takes "the table of the stack" by itself any more.
    for module in sorted(HERE.glob("test_agent_factory_portal*.py")):
        assert '== "AWS::DynamoDB::Table"' not in module.read_text(), f"{module.name} takes a table of the stack by its type alone"

