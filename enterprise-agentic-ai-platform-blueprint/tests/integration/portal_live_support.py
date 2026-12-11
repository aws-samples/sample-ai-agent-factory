# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0
"""Shared pieces of the opt-in live modules for the Agent Factory Portal.

Not a test module: pytest does not collect it. The live modules load it by
path (the suite runs with `--import-mode=importlib`, which puts no test
directory on `sys.path`). Nothing here imports an AWS SDK at import time, so
the modules still collect on a machine without one.

What is here is what the live modules all need: calling the portal's API,
local personas of the portal's own user pool whose tokens are renewed during
a long run, the guard on the validation Runtime's tag, finding the portal
stack's resources by logical id, telling the person at the terminal what a
long step is doing, and writing a run's figures to a report file.

CALLING THE API. Every request of every live module is sent by `api_request`
(`api_call` is the same with the body read as JSON). It sends what the
portal's own web application sends, and nothing a person's browser could not:

  the caller key   Where the API is served through the portal's distribution,
                   every route but the profile read asks for the header
                   `X-Portal-Caller`. Its value is the caller key: 43
                   characters the API hands to the signed-in person in the
                   answer of `GET /users/me` (`caller_key`), and to nobody
                   else. The helper reads the profile once for each person,
                   keeps the key in memory and sends it. It never works a key
                   out and never sends the token's subject. An API that hands
                   out no key (one reached directly, or an older one) is sent
                   no such header, so the modules run against either.
  no key           A person the profile read refuses (no persona role) is
                   never handed a key. Behind the distribution such a person
                   is refused by the gateway (401) on every other route,
                   before a function is asked: `refusal_without_a_role`.
  a retired key    A 403 whose body is the gateway's own `{"message":
                   "Forbidden"}` means that the key was refused before any
                   function ran. The profile is read again, once, and the
                   request repeated once when the key has changed (a rotation
                   of the origin secret retires a key).
  the pace         The firewall in front of the API limits a person and a
                   source address (300 and 900 requests a minute by default).
                   A live module is not a flood, so the helper paces itself
                   below both (PORTAL_LIVE_PERSON_REQUESTS_PER_MINUTE, default
                   180, and PORTAL_LIVE_ADDRESS_REQUESTS_PER_MINUTE, default
                   540; 0 switches a pace off). A flood is measured with
                   `raw_request`, which is neither paced nor given a key.

A caller key lets whoever holds it use up its owner's request allowance, so it
is treated as a credential: a module is handed the profile with the key
replaced by a placeholder, `caller_key_of` is the one way to get the value,
and `redact` replaces every key that was handed out in this process.

PUTTING BACK WHAT A STEP CHANGED. A step of these modules can switch the
sweeper's event source mapping off, contain a Runtime or leave a message on
its way to a dead-letter queue, and run for more than an hour. What it
changed must be put back whatever ends the step. Four things here see to it:

  Journal                  every change is written to a state file BEFORE it
                           is made, and taken out when it was put back. A run
                           that was killed outright leaves that file, and
                           `portal_live_recover.py <file> --execute` puts back
                           what it lists, at any later time.
  insist                   a restoring action is repeated with growing pauses
                           (5 s to 60 s, for 30 minutes) until it succeeds,
                           and says how to do it by hand when it first fails
                           and when it is given up.
  cleanup_on_termination   `kill` (SIGTERM) and a closed terminal (SIGHUP) end
                           a run as Ctrl-C does, so that `finally` blocks and
                           fixture teardown run. `kill -9` cannot be caught:
                           that is what the state file is for.
  require_lasting_credentials
                           a step that outlasts temporary AWS keys is refused
                           before it changes anything.

A FIXTURE PIPELINE. The release approval module has approvals of a pipeline
decided through the portal. It is pointed at a pipeline that releases
nothing, and the helpers here hold it to that:

  require_fixture_pipeline  refuses a pipeline that does not carry the tag
                            `purpose=portal-release-validation`, that holds
                            an action which is neither a source nor a manual
                            approval, or that runs its executions in
                            parallel. `start_execution` and `stop_executions`
                            ask it first, so nothing here starts or stops an
                            execution of a pipeline that releases an agent.
  RELEASE_APPROVAL_STAGE, RELEASE_APPROVAL_ACTIONS
                            the names of the production approval of a
                            Workload pipeline (stage `Prod`, action
                            `ProdApproval` or `ProdGatewayApproval`). The
                            portal answers an approval of these names and no
                            other, so a fixture is made with them.
  approval_of               what the pipeline service says of one approval
                            action. The approval token it hands on is
                            withheld from everything that is printed
                            (`withhold`): whoever holds it and may call the
                            pipeline service can decide the approval.
  newest_start, running_executions, stop_executions
                            tell the executions a run started from those
                            that were there before, and stop the run's own
                            that still wait. A start is on record in the
                            state file before it is made (kind
                            `pipeline_execution`), and the recovery stops
                            what a killed run left waiting. An execution is
                            the run's when the pipeline service answered the
                            run's start with its id. Only for a start whose
                            answer never came is an execution taken by when
                            it started, and then only within five minutes of
                            that start (`UNANSWERED_START_SECONDS`): one that
                            a person starts by hand during a run is left on
                            its way.
  source_of                 what the pipeline service says of a pipeline's
                            source action: an execution that ended there
                            reached no approval, and the action says why.
  approval_began            when an approval began to wait, as the pipeline
                            service lists it: the start of its own action
                            execution. The state of a pipeline holds no time
                            for an approval that still waits, so the portal
                            reads it there too, and the release module holds
                            what the portal shows against it.

CHANGE PROPOSALS. The proposals module, and the release approval module
where it shows the two-person rule, record proposals in a Workstream's
history through the portal. A history is never shortened, so what a run
leaves is settled, not removed:

  waiting_proposals        the proposals of a Workstream that wait for a
                           decision and whose reason names the run's marker.
                           No other proposal is ever looked at or touched.
  settle_proposals         withdraws them as their proposer, or rejects them
                           as a second person, and raises while one is left.
                           That a run proposes is on record in the state file
                           before its first proposal (kind `proposals`), and
                           the recovery rejects what a killed run left
                           waiting, as a user it makes for that and deletes.

WHAT A ROLE MAY DO, ASKED OF IAM. `simulated` asks IAM's policy simulator
what a role's policies decide for one action on one resource. Nothing is
called with the role. For a write to a table of Amazon DynamoDB it is handed
the partition key of the request (`dynamodb:LeadingKeys`): the portal's
functions are held to their partitions by a condition on that key, and a
condition of that kind holds for a request that carries no key at all, so a
decision that was made without the key would say nothing.

A RUNTIME'S USAGE. `runtime_usage` reads the memory a Runtime's sessions
used, as the one-minute sums Amazon Bedrock AgentCore publishes in the
Runtime's own account, and `usage_verdict` says whether it went back to
about its level before a load. The scale module judges a contain by it: the
id the validation agent makes when its process starts is not one for each
session on that service, so it cannot tell a session that was stopped from
one that was kept.

A SIGN-IN THAT IS REFUSED. `sign_in_refusal` knows the page AWS IAM Identity
Center shows a person it does not let into an application. The federated
module ends such a sign-in at once with what the page says: no callback
comes for it, and it would otherwise be waited for to the end of its time.

THE WEB APPLICATION'S ADDRESSES. The application is one document, and the
portal's distribution serves it for every address that is not a file of
its bundle. `web_addresses` names addresses that are pages although their
last segment holds dots (a proposal's address ends in
`<tenant>.<agent id>.<serial>`), and addresses of files that are not there;
`web_answers` asks the distribution for each, with the path as it is
written and without a token. A page must be answered with the application
and a file that is not there with 403 or 404, never with a page.
`published_configuration` reads the `config.json` the application starts
from.

Nothing these modules print holds an account id, a token, a password, a
caller key or a value a module asked to be withheld: `tell`, `announce` and
`write_report` pass what they are given through `redact`, and `conftest.py`
does the same with what pytest shows of them.
"""
from __future__ import annotations

import base64
import contextlib
import hashlib
import json
import os
import re
import secrets
import shlex
import signal
import socket
import string
import sys
import tempfile
import threading
import time
import types
import urllib.error
import urllib.request
from collections.abc import Callable, Iterable, Iterator
from pathlib import Path
from typing import Any

SAFETY_TAG = ("portal-containment-test", "allowed")
CONTAINMENT_SID = "AgenticAIPortalContainment"
BLUEPRINT = Path(__file__).resolve().parents[2]
API_SOURCE = BLUEPRINT / "apps" / "agent-factory-portal" / "api"
# The header every route but the profile read asks for where the API is served through the
# portal's distribution. Its value is the caller key the API handed to the signed-in person. It
# is not the token's subject, and nothing here works it out: only the API's gateway can.
CALLER_HEADER = "X-Portal-Caller"
# The read that hands a person the caller key. It is sent no caller header.
PROFILE_PATH = "/users/me"
# The form of a caller key: the 32 bytes of a keyed hash as base64url without padding
# (apps/agent-factory-portal/api/portal_api/identity/caller_key.py).
_CALLER_KEY = re.compile(r"[A-Za-z0-9_-]{43}", re.ASCII)
# What a module is handed in a profile's `caller_key` in place of the key itself.
CALLER_KEY_PLACEHOLDER = "<caller key>"
USER_AGENT = "agent-factory-portal-live-tests"
# The header the distribution adds to a request it sends on to the API, with the origin secret.
# The API's own endpoint refuses a request without it (packages/agent-factory-portal: PORTAL_ORIGIN_VERIFY_HEADER).
ORIGIN_HEADER = "x-origin-verify"
# What the firewall answers a person or an address over its limit, with status 429
# (packages/agent-factory-portal: PORTAL_RATE_LIMITED_BODY).
FIREWALL_LIMITED_DETAIL = "Too many requests. Wait a minute and try again."
# The firewall in front of the API allows a signed-in person 300 requests a minute and a source
# address 900 (packages/agent-factory-portal: PORTAL_API_CALLER_RATE_LIMIT and
# PORTAL_API_SOURCE_RATE_LIMIT). It estimates a rate and gives recent requests more weight, so a
# client that wants never to be limited stays well below both and sends no burst.
PERSON_REQUESTS_PER_MINUTE = 180
ADDRESS_REQUESTS_PER_MINUTE = 540
PERSON_BURST = 10
ADDRESS_BURST = 30
# A 12-digit account id, as it stands in an ARN, a queue address or a generated name. Twelve
# digits that end an identifier of the form 8-4-4-4-12 are part of that identifier and are kept:
# a report must hold a group id exactly as the token carried it. Only that whole form is kept: a
# name such as `portal-cafe-<account id>` ends in four hexadecimal characters and a hyphen too.
_ACCOUNT_ID = re.compile(
    r"(?<![0-9A-Za-z])(?<![0-9A-Fa-f]{8}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-)\d{12}(?![0-9A-Za-z])"
)
# A token as a user pool issues one: base64url parts joined by dots, the first of them a JSON
# object. A password as `password()` makes one.
_TOKEN = re.compile(r"eyJ[A-Za-z0-9_-]{8,}(?:\.[A-Za-z0-9_-]*)*")
_PASSWORD = re.compile(r"Aa1![A-Za-z0-9]{28}")
# A token is renewed when it has less than this left. An ID token of the portal lasts an hour and
# a step of these modules can run for longer.
RENEW_WITHIN_SECONDS = 300
Token = str | Callable[[], str] | None
# How long a restoring action is repeated before it is given up, and the pauses between two tries.
RESTORE_FOR_SECONDS = 1800
RESTORE_FIRST_PAUSE_SECONDS = 5
RESTORE_LONGEST_PAUSE_SECONDS = 60
# Refusals that waiting does not change: the caller may not do it, its credentials have ended, or
# its configuration names a profile or a Region that is not there. Repeating such a call for half
# an hour would only keep the next restoring action waiting.
NO_USE_WAITING = frozenset(
    {
        "AccessDenied",
        "AccessDeniedException",
        "AuthFailure",
        "ConfigNotFound",
        "CredentialRetrievalError",
        "ExpiredToken",
        "ExpiredTokenException",
        "InvalidClientTokenId",
        "InvalidConfigError",
        "InvalidSignatureException",
        "NoCredentialsError",
        "NoRegionError",
        "ParamValidationError",
        "PartialCredentialsError",
        "ProfileNotFound",
        "RequestExpired",
        "SSOTokenLoadError",
        "SignatureDoesNotMatch",
        "TokenRetrievalError",
        "UnauthorizedOperation",
        "UnauthorizedSSOTokenError",
        "UnrecognizedClientException",
    }
)
JOURNAL_VERSION = 1
JOURNAL_PREFIX = "portal-live-recover-"
RECOVER_SCRIPT = Path(__file__).with_name("portal_live_recover.py")
# The marker every run puts into the names of what it creates, and the provider name the portal
# gives its SAML identity provider: a federated user's profile is named `<provider>_<subject>`.
RUN_MARKER = re.compile(r"portal-live-[0-9a-f]{10}")
FEDERATED_PROVIDER = "workforce"
# The page AWS IAM Identity Center shows a person it does not let into an application: this
# heading, a sentence that is the same for every refusal, and then why. Measured on 2026-11-30:
# "No access" for a person who is not assigned to the application, "Bad input" for a person who
# is in no group while the application maps groups.
IDENTITY_CENTER_REFUSAL = "Application sign in error"
IDENTITY_CENTER_REFUSAL_INTRODUCTION = "An error occurred while signing in to the application"
# What IAM, and Amazon CloudWatch, answer a caller who may not ask.
NOT_ALLOWED_TO_ASK = ("AccessDenied", "AccessDeniedException", "UnauthorizedOperation")
# The condition key by which a role is held to partitions of an Amazon DynamoDB table.
LEADING_KEYS = "dynamodb:LeadingKeys"


class Refused(RuntimeError):
    """What was asked for will not be done, now or later: not a failure that another try could mend."""


def required(name: str) -> str:
    value = os.environ.get(name, "")
    if not value:
        raise RuntimeError(f"live mode: {name} is required")
    return value


def opted_in(name: str) -> bool:
    """A disruptive step runs only when its own variable is set to 1."""
    return os.environ.get(name) == "1"


def _process_wide(name: str, make: Callable[[], Any]) -> Any:
    """One object for the whole process, however often this file is loaded.

    Every live module loads this file by path, so each has a copy of it.
    What the copies must agree on is kept here: the caller keys that were
    handed out (none is printed, whichever copy prints) and how fast this
    machine sends (the firewall counts an address, not a module). Only plain
    values are kept, so that no copy depends on a class of another.
    """
    holder = sys.modules.setdefault("portal_live_process", types.ModuleType("portal_live_process"))
    if not hasattr(holder, name):
        setattr(holder, name, make())
    return getattr(holder, name)


# What is known of the people this process has called the API as. `keys`: (API, subject) -> the
# caller key, or None where the API hands out none. `refused`: (API, digest of a token) -> the
# status the profile read answered that token. `seen`: every key that was handed out. `paces`:
# what each pace has left. `limited`: how many answers were a 429.
_CALLERS: dict[str, Any] = _process_wide(
    "callers",
    lambda: {
        "lock": threading.RLock(),
        "seen_lock": threading.Lock(),
        "pace_lock": threading.Lock(),
        "keys": {},
        "refused": {},
        "seen": set(),
        "paces": {},
        "limited": 0,
    },
)


# Other values that are never printed, each with what stands in its place: value -> placeholder
# (`withhold`). Kept for the whole process like the caller keys, and under the same lock.
_WITHHELD: dict[str, str] = _process_wide("withheld", dict)


def redact(text: str) -> str:
    """The same text with every token, generated password, 12-digit account id, caller key and withheld value replaced: what may be printed.

    A caller key has no form that tells it from other text, so the ones that
    are replaced are the ones this process was handed. The same goes for a
    value a module asked to be withheld (`withhold`).
    """
    text = _ACCOUNT_ID.sub("<account>", _PASSWORD.sub("<password>", _TOKEN.sub("<token>", text)))
    with _CALLERS["seen_lock"]:
        handed_out = tuple(_CALLERS["seen"])
        withheld = tuple(_WITHHELD.items())
    for key in handed_out:
        if key in text:
            text = text.replace(key, CALLER_KEY_PLACEHOLDER)
    for value, placeholder in withheld:
        if value in text:
            text = text.replace(value, placeholder)
    return text


def withhold(value: Any, placeholder: str = "<withheld>") -> None:
    """From now on `redact` replaces this value with `placeholder`, in every copy of this file in the process.

    For a value that lets its holder do something and has no form that tells
    it from other text: the approval token of a pipeline, which is an
    identifier like any other to look at. A value of fewer than 16
    characters is not taken: replacing a short word would garble what is
    printed and hide nothing worth hiding.
    """
    if isinstance(value, str) and len(value) >= 16:
        with _CALLERS["seen_lock"]:
            _WITHHELD[value] = placeholder


def scrub(value: Any) -> Any:
    """The same value with every account id, token and generated password replaced, so that a report can be quoted."""
    if isinstance(value, str):
        return redact(value)
    if isinstance(value, dict):
        return {scrub(key): scrub(item) for key, item in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [scrub(item) for item in value]
    return value


def report_directory() -> Path:
    """Where a run's figures, screenshots and state file go: PORTAL_LIVE_REPORT_DIR, or the temporary directory.

    Never the current directory: a run started from the repository would
    leave its files one `git add` away from a commit.
    """
    directory = Path(os.environ.get("PORTAL_LIVE_REPORT_DIR") or tempfile.gettempdir())
    directory.mkdir(parents=True, exist_ok=True)
    return directory


def tell(text: str) -> None:
    """Print a line without account id, token or password. A terminal or pipe that is gone does not stop a cleanup."""
    try:
        print(redact(text), flush=True)
    except (OSError, ValueError):
        pass


def write_report(name: str, document: dict[str, Any]) -> Path:
    """Write a run's figures as JSON under PORTAL_LIVE_REPORT_DIR (default: the temporary directory)."""
    path = report_directory() / f"portal-live-{name}-{time.strftime('%Y%m%dT%H%M%SZ', time.gmtime())}.json"
    path.write_text(json.dumps(scrub(document), indent=2, sort_keys=True, default=str))
    tell(f"report written: {path}")
    return path


def announce(config: Any, text: str) -> None:
    """Say something to the person at the terminal now, although pytest is capturing output.

    A step of these modules can wait for more than an hour. What it is about
    to change, how to undo it by hand and how far it has come must be read
    while it runs, not when it ends. The line is redacted like every other
    one. After a hangup the terminal is gone, and a pipe to `tee` ends with
    the same Ctrl-C as the run: a cleanup that says what it is doing must
    still do it, so a line that cannot be written is dropped.
    """
    capture = config.pluginmanager.getplugin("capturemanager") if config is not None else None
    line = redact(f"[portal live {time.strftime('%H:%M:%S')}] {text}")
    try:
        if capture is None:
            print(line, flush=True)
        else:
            with capture.global_and_fixture_disabled():
                print(line, flush=True)
    except (OSError, ValueError):
        pass


class Expectations:
    """Checks that are all made before any of them fails the test.

    A measurement that took an hour to set up is recorded in full first. One
    figure that is off must not keep the rest from being read.
    """

    def __init__(self) -> None:
        self.failures: list[str] = []

    def check(self, passed: Any, message: str) -> bool:
        if not passed:
            self.failures.append(message)
        return bool(passed)

    def assert_all(self) -> None:
        assert not self.failures, "; ".join(self.failures)


# --- putting back what a step changed ------------------------------------------------------


def insist(
    action: Callable[[], Any],
    what: str,
    say: Callable[[str], None] = tell,
    by_hand: str = "",
    limit: float | None = None,
) -> Any:
    """Repeat a restoring action until it succeeds, and return what it returned.

    Whatever failed a step usually fails its cleanup too: a connection that
    is away for a minute refuses the call that switches a mapping on again
    just as it refused the poll before it. So a restoring action is not
    tried once. It is repeated with pauses that grow from 5 to 60 seconds,
    for 30 minutes (`limit` seconds).

    `by_hand` is how a person does the same. It is said at the first failure
    and again when the action is given up, and then the error is raised. A
    refusal that waiting does not change (no permission, credentials that
    have ended, `Refused`) is given up at once. Ctrl-C ends the wait: only
    `Exception` is caught.
    """
    limit = RESTORE_FOR_SECONDS if limit is None else limit
    deadline = time.monotonic() + limit
    pause, tries = RESTORE_FIRST_PAUSE_SECONDS, 0
    while True:
        tries += 1
        try:
            value = action()
        except Exception as error:  # noqa: BLE001 - whatever it is, the action is tried again
            hopeless = isinstance(error, Refused) or error_code(error) in NO_USE_WAITING
            if hopeless or time.monotonic() >= deadline:
                why = "waiting does not change that" if hopeless else f"{tries} tries in {limit / 60:.0f} minutes"
                say(f"GIVEN UP: {what} ({error_words(error)}; {why}). {by_hand}".strip())
                raise
            if tries == 1:
                say(f"{what} failed ({error_words(error)}); trying again for up to {limit / 60:.0f} minutes. {by_hand}".strip())
            time.sleep(pause)
            pause = min(pause * 2, RESTORE_LONGEST_PAUSE_SECONDS)
            continue
        if tries > 1:
            say(f"{what}: done at try {tries}")
        return value


def in_turn(*actions: Callable[[], Any]) -> None:
    """Run every action, also after one of them failed or was interrupted; then raise the first failure.

    For cleanup: what one action could not put back must not keep the next
    from being put back.
    """
    first: BaseException | None = None
    for action in actions:
        try:
            action()
        except BaseException as error:  # noqa: BLE001 - the next action still runs
            first = first or error
    if first is not None:
        raise first


@contextlib.contextmanager
def cleanup_on_termination() -> Iterator[None]:
    """SIGTERM and SIGHUP end the run as Ctrl-C does, so that `finally` blocks and fixture teardown run.

    Python ends at once on either signal and runs no cleanup. Inside this
    block the first of them raises KeyboardInterrupt, and from then on both
    are ignored: a second `kill` must not cut the cleanup short. A signal
    that was inherited as ignored is left alone (SIGHUP under `nohup`), and
    so is SIGINT. `kill -9` cannot be caught: a run that is killed that way
    is put back from its state file (`Journal`).
    """
    installed: dict[int, Any] = {}

    def interrupt(number: int, _frame: Any) -> None:
        for other in installed:
            signal.signal(other, signal.SIG_IGN)
        raise KeyboardInterrupt(f"ended by {signal.Signals(number).name}")

    if threading.current_thread() is threading.main_thread():  # a handler can only be set there
        for name in ("SIGTERM", "SIGHUP"):
            number = getattr(signal, name, None)  # no SIGHUP on Windows
            if number is not None and signal.getsignal(number) == signal.SIG_DFL:
                installed[number] = signal.signal(number, interrupt)
    try:
        yield
    finally:
        for number, previous in installed.items():
            signal.signal(number, previous)


def require_lasting_credentials(session: Any, account: str) -> None:
    """Refuse temporary keys that the SDK cannot renew, before a step that outlasts them.

    Keys with a session token that were pasted into the environment or into
    a profile end after their hour, and the SDK has no way to get new ones.
    Every call after that is refused, the ones that put a change back
    included. A profile whose credentials the SDK renews by itself (a role,
    IAM Identity Center, a credential process) and long-term keys pass.
    The SDK does not know when pasted keys end, so keys that would have
    lasted are refused as well.
    """
    from botocore.credentials import RefreshableCredentials

    credentials = session.get_credentials()
    if credentials is None:
        raise RuntimeError(f"live mode: no {account} credentials were found")
    # The type is asked first: reading the token of renewable credentials would renew them.
    if not isinstance(credentials, RefreshableCredentials) and credentials.token:
        raise RuntimeError(
            f"live mode: the {account} credentials are temporary keys that the SDK cannot renew, and this step runs "
            "for longer than such keys usually last. When they end, nothing the step changed can be put back. Run it "
            "with a profile whose credentials are renewed, or with long-term keys."
        )


# The profiles `conftest.py` falls back to when the environment names none.
DEFAULT_PROFILES = {"PLATFORM": "agenticai-platform", "WORKLOAD": "agenticai-workload"}


def credential_source(prefix: str) -> dict[str, str]:
    """Where `conftest.py` takes a session's credentials from, without any of their values."""
    if os.environ.get(f"AWS_ACCESS_KEY_ID_{prefix}") and os.environ.get(f"AWS_SECRET_ACCESS_KEY_{prefix}"):
        return {"keys": "environment"}
    return {"profile": os.environ.get(f"AWS_PROFILE_{prefix}", DEFAULT_PROFILES[prefix])}


def session_for(prefix: str, region: str, recorded: dict[str, str] | None = None) -> Any:
    """A session as `conftest.py` builds one, for a recovery: the environment's keys, or the profile named there or on record."""
    import boto3

    key, secret = os.environ.get(f"AWS_ACCESS_KEY_ID_{prefix}"), os.environ.get(f"AWS_SECRET_ACCESS_KEY_{prefix}")
    if key and secret:
        return boto3.session.Session(
            aws_access_key_id=key,
            aws_secret_access_key=secret,
            aws_session_token=os.environ.get(f"AWS_SESSION_TOKEN_{prefix}"),
            region_name=region,
        )
    profile = os.environ.get(f"AWS_PROFILE_{prefix}") or (recorded or {}).get("profile") or DEFAULT_PROFILES[prefix]
    return boto3.session.Session(profile_name=profile, region_name=region)


class Journal:
    """What a run has changed and not yet put back, on disk BEFORE each change is made.

    One file for each run: `portal-live-recover-<module>-<run>.json` in the
    report directory, readable by its owner only. A step calls `intend`
    before it changes something, `note` when it has learned more about the
    change (the id of a contain), and `done` when the change was put back.
    `close` removes the file when nothing is pending. A run that was killed
    leaves the file as it was at that moment, and `portal_live_recover.py`
    puts back what it lists.

    `intend` raises when the file cannot be written: a change that could not
    be put on record is not made. `note` and `done` do not raise. The record
    then names a little too much, and putting back what was already put back
    does nothing.
    """

    def __init__(self, module: str, run: str, base: dict[str, Any] | None = None, directory: Path | None = None) -> None:
        self.path = (directory or report_directory()) / f"{JOURNAL_PREFIX}{module}-{run}.json"
        self.document: dict[str, Any] = {
            **(base or {}),
            "version": JOURNAL_VERSION,
            "module": module,
            "run": run,
            "pid": os.getpid(),
            "host": socket.gethostname(),
            "started_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "pending": {},
        }
        self._write()

    @classmethod
    def read(cls, path: Path | str) -> Journal:
        """The state file of an earlier run. Refuses a file that is not one."""
        try:
            document = json.loads(Path(path).read_text())
        except (OSError, ValueError) as error:
            raise Refused(f"{path} cannot be read as the state file of a live run ({type(error).__name__})") from error
        if (
            not isinstance(document, dict)
            or document.get("version") != JOURNAL_VERSION
            or not isinstance(document.get("pending"), dict)
            or not RUN_MARKER.fullmatch(str(document.get("run", "")))
        ):
            raise Refused(f"{path} is not the state file of a live run of these modules")
        journal = cls.__new__(cls)
        journal.path, journal.document = Path(path), document
        return journal

    def _write(self) -> None:
        # Whole or not at all: a state file that was cut off half-way would be worth nothing.
        temporary = self.path.with_name(self.path.name + ".tmp")
        descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(descriptor, "w") as handle:
            json.dump(self.document, handle, indent=2, sort_keys=True)
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(temporary, 0o600)
        os.replace(temporary, self.path)

    def _save(self) -> None:
        with contextlib.suppress(OSError):
            self._write()

    def intend(self, key: str, kind: str, **details: Any) -> None:
        """Put a change on record. Call it BEFORE the change is made; when it raises, do not make the change."""
        before = self.document["pending"].get(key)
        self.document["pending"][key] = {"kind": kind, "since": round(time.time(), 3), **details}
        try:
            self._write()
        except BaseException:
            if before is None:
                del self.document["pending"][key]
            else:
                self.document["pending"][key] = before
            raise

    def note(self, key: str, **details: Any) -> None:
        """Add what was learned about a change that is on record."""
        if key in self.document["pending"]:
            self.document["pending"][key].update(details)
            self._save()

    def done(self, key: str) -> None:
        """The change was put back, or was never made."""
        if self.document["pending"].pop(key, None) is not None:
            self._save()

    def entry(self, key: str) -> dict[str, Any] | None:
        return self.document["pending"].get(key)

    def is_pending(self, key: str) -> bool:
        return key in self.document["pending"]

    def pending(self) -> dict[str, dict[str, Any]]:
        return dict(self.document["pending"])

    def command(self) -> str:
        """The command that puts back what this file lists."""
        return " ".join(shlex.quote(str(part)) for part in (sys.executable, RECOVER_SCRIPT, self.path)) + " --execute"

    def notice(self) -> str:
        return (
            f"what this run changes is written to {self.path} before each change. Ctrl-C or `kill {os.getpid()}` end the "
            f"run with its cleanup. `kill -9` does not: put back what the file lists with  {self.command()}"
        )

    def close(self, say: Callable[[str], None] = tell) -> list[str]:
        """Remove the file when nothing is pending. Otherwise keep it, say what is left and how to put it back."""
        left = sorted(self.document["pending"])
        if left:
            self._save()
            say(f"NOT PUT BACK by this run: {', '.join(left)}. Put it back with  {self.command()}")
            return left
        with contextlib.suppress(OSError):
            self.path.unlink(missing_ok=True)
        return []


def still_running(document: dict[str, Any]) -> bool:
    """Whether the run that wrote a state file is still going on this machine."""
    pid = document.get("pid")
    if document.get("host") != socket.gethostname() or not isinstance(pid, int) or pid == os.getpid():
        return False
    if os.name != "posix":
        return False  # elsewhere `os.kill` with signal 0 is not a question: it ends the process
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except OSError:
        return True  # it exists and belongs to somebody else
    return True


def leftovers(api: str, directory: Path | None = None) -> list[Path]:
    """State files of ended runs against this portal that list something not put back.

    A file of an ended run that lists nothing is removed on the way: that
    run was killed between two changes and left nothing but the file.
    """
    found = []
    for path in sorted((directory or report_directory()).glob(f"{JOURNAL_PREFIX}*.json")):
        try:
            document = Journal.read(path).document
        except Refused:
            continue
        if document.get("api") != api or still_running(document):
            continue
        if document["pending"]:
            found.append(path)
        else:
            with contextlib.suppress(OSError):
                path.unlink()
    return found


def refuse_leftovers(api: str) -> None:
    """Refuse to start while an earlier run against this portal has not put back what it changed."""
    left = leftovers(api)
    if left:
        raise RuntimeError(
            f"an earlier run against this portal ended without putting back what it changed ({left[0]}). "
            f"Put it back first:  {Journal.read(left[0]).command()}"
        )


def product(module: str) -> Any:
    """One of the portal API's own modules, so that a test builds keys and reads values as the product does."""
    if str(API_SOURCE) not in sys.path:
        sys.path.insert(0, str(API_SOURCE))
    try:
        return __import__(module, fromlist=["_"])
    except ImportError as error:
        raise RuntimeError(
            f"{module} could not be imported ({error}). Run the live tests with a Python that has the portal "
            "API's dependencies (pip install pydantic), so that keys are built by the product's own helpers."
        ) from error


def script(name: str) -> Any:
    """A script of the blueprint's `scripts` directory, loaded by path."""
    import importlib.util

    spec = importlib.util.spec_from_file_location(name, BLUEPRINT / "scripts" / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


# --- tokens ------------------------------------------------------------------------------


def claims_of(token: str) -> dict[str, Any]:
    """What a token says, read without checking its signature. The API checks it; a test only reads it."""
    payload = token.split(".")[1]
    return json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))


def subject_of(token: str) -> str | None:
    """Whose token this is: `sub` of an Amazon Cognito token, `oid` of a Microsoft Entra ID one.

    Used only to tell one person's tokens from another's, so that the profile
    is read once for a person and not once for each renewed token. It is
    never sent: the caller header carries the key the API hands out.
    """
    try:
        claims = claims_of(token)
    except (ValueError, IndexError, AttributeError):
        return None
    subject = claims.get("sub") or claims.get("oid") if isinstance(claims, dict) else None
    return subject if isinstance(subject, str) and subject else None


def seconds_left(token: str) -> float:
    return float(claims_of(token).get("exp", 0)) - time.time()


def resolve(token: Token) -> str | None:
    """A token that is handed over as a function is asked for at each call, so that it is never a stale one."""
    return token() if callable(token) else token


# --- the portal's API --------------------------------------------------------------------

# Answers that say the request was not served and can be asked again: the gateway's or the
# firewall's "too many requests" (no function ran), and a server error.
_TRY_AGAIN = (429, 500, 502, 503, 504)
_NOT_SENT = (urllib.error.URLError, TimeoutError, ConnectionError)
# How long an answer's Retry-After is honoured for, at most.
RETRY_AFTER_LIMIT_SECONDS = 90
Answer = tuple[int, dict[str, str], bytes]


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """An answer that points elsewhere is returned as it is: a token and a caller key are never sent on to another address."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: D102 - the handler's own interface
        return None


_OPENER = urllib.request.build_opener(_NoRedirect)


def raw_request(
    url: str, method: str = "GET", headers: dict[str, str] | None = None, data: bytes | None = None, timeout: float = 40
) -> Answer:
    """One request, with exactly the headers given: (status, headers by lower-case name, body).

    Nothing is added but a User-Agent, nothing is paced and nothing is tried
    again. For a check that sends what a well-behaved client would not: a
    request with no caller key, with somebody else's, to the API's own
    endpoint, or a flood. Everything else goes through `api_request`.
    """
    request = urllib.request.Request(url, method=method, data=data)
    request.add_header("User-Agent", USER_AGENT)
    for name, value in (headers or {}).items():
        request.add_header(name, value)
    try:
        with _OPENER.open(request, timeout=timeout) as response:
            return response.status, {name.lower(): value for name, value in response.headers.items()}, response.read()
    except urllib.error.HTTPError as error:
        return error.code, {name.lower(): value for name, value in error.headers.items()}, error.read()


def decoded(raw: bytes) -> Any:
    """A body as the modules read it: JSON when it is JSON, None when it is empty, its text otherwise."""
    if not raw:
        return None
    try:
        return json.loads(raw)
    except ValueError:
        return raw.decode("utf-8", "replace")


def is_caller_key(value: Any) -> bool:
    """Whether a value has the form of a caller key. Says nothing about whose it is, or whether it is one."""
    return isinstance(value, str) and _CALLER_KEY.fullmatch(value) is not None


def is_gateway_forbidden(status: int, raw: bytes) -> bool:
    """The refusal of the API's gateway itself: 403 `{"message":"Forbidden"}`, with no `detail`.

    The gateway answers so when its authorizer refuses a request, which is
    before any function of the API runs: nothing was read and nothing was
    done. A refusal by the API carries a `detail`.
    """
    if status != 403:
        return False
    body = decoded(raw)
    return isinstance(body, dict) and body.get("message") == "Forbidden" and not body.get("detail")


def who_answered(status: int, raw: bytes) -> str:
    """Which layer an answer comes from, as far as its body tells: `firewall`, `gateway`, `api` or `edge`.

      firewall   its rate limit: 429 with the firewall's own sentence as `detail`
      api        a function of the API: JSON, and for a refusal an object with a `detail`
      gateway    the API's gateway: an object with a `message` and no `detail`
                 (Unauthorized, Forbidden, Not Found, Too Many Requests)
      edge       not JSON: a page of the distribution or of the firewall (a block)
    """
    if not raw:
        return "api" if status < 400 else "edge"
    try:
        body = json.loads(raw)
    except ValueError:
        return "edge"
    if isinstance(body, dict) and "detail" in body:
        return "firewall" if status == 429 and body["detail"] == FIREWALL_LIMITED_DETAIL else "api"
    if isinstance(body, dict) and set(body) == {"message"} and status >= 400:
        return "gateway"
    return "api"


def at_a_rate(send: Callable[[int], Any], rate: float, seconds: float, workers: int = 64) -> list[tuple[float, Any]]:
    """Call `send(n)` `rate` times a second for `seconds`, each at its own moment whether or not earlier ones have returned.

    For a flood and for the steady reads beside it. Returns, in the order
    they were due, (the second after the start at which a call was due, what
    it returned). A call that raised is recorded by the name of what it
    raised: a request that could not be sent is a figure too.
    """
    from concurrent.futures import ThreadPoolExecutor

    outcomes: list[tuple[float, Any]] = []
    lock = threading.Lock()

    def one(number: int, due: float) -> None:
        try:
            outcome = send(number)
        except Exception as error:  # noqa: BLE001 - recorded, not raised
            outcome = type(error).__name__
        with lock:
            outcomes.append((due, outcome))

    started = time.monotonic()
    with ThreadPoolExecutor(max_workers=workers) as pool:
        for number in range(int(rate * seconds)):
            due = number / rate
            pause = started + due - time.monotonic()
            if pause > 0:
                time.sleep(pause)
            pool.submit(one, number, due)
    return sorted(outcomes, key=lambda outcome: outcome[0])


def _is_profile(method: str, path: str) -> bool:
    return method.upper() == "GET" and path.split("?", 1)[0] == PROFILE_PATH


def _per_minute(name: str, default: int) -> float:
    try:
        return max(0.0, float(os.environ.get(name, default)))
    except ValueError:
        raise RuntimeError(f"live mode: {name} must be a number of requests a minute") from None


def _turn(pace: tuple, per_minute: float, burst: int) -> float:
    """Take a turn of one pace, waiting for it when none is free. The seconds waited.

    A pace gives `per_minute` turns a minute and at most `burst` at once, so
    that no minute holds more than their sum.
    """
    if per_minute <= 0:
        return 0.0
    rate = per_minute / 60.0
    with _CALLERS["pace_lock"]:
        now = time.monotonic()
        left = _CALLERS["paces"].setdefault(pace, {"turns": float(burst), "at": now})
        if now < left["at"]:  # the clock is not the one this pace was started with
            left.update(turns=float(burst), at=now)
        left["turns"] = min(float(burst), left["turns"] + (now - left["at"]) * rate)
        left["at"] = now
        waited = 0.0
        if left["turns"] < 1.0:
            waited = (1.0 - left["turns"]) / rate
            time.sleep(waited)
            left["turns"], left["at"] = 1.0, time.monotonic()
        left["turns"] -= 1.0
        return waited


def take_turn(api: str, key: str | None = None) -> None:
    """Wait for this machine's turn to send to an API, and for the person's when the request carries a caller key.

    `api_request` does so itself. This is for a check that sends with
    `raw_request` and is not a flood: it must not be what the firewall limits.
    The firewall counts a person on the caller header, whatever its value,
    so the person's pace is kept for each value that is sent.
    """
    host = api.split("://", 1)[-1].split("/", 1)[0]
    _turn(("address", host), _per_minute("PORTAL_LIVE_ADDRESS_REQUESTS_PER_MINUTE", ADDRESS_REQUESTS_PER_MINUTE), ADDRESS_BURST)
    if key:
        _turn(("person", host, key), _per_minute("PORTAL_LIVE_PERSON_REQUESTS_PER_MINUTE", PERSON_REQUESTS_PER_MINUTE), PERSON_BURST)


def _send(api: str, method: str, path: str, bearer: str | None, data: bytes | None, timeout: float, extra: dict | None, key: str | None) -> Answer:
    """One request on the wire, in its turn: paced for this address, and for the person when it carries a key."""
    take_turn(api, key if bearer else None)
    headers = dict(extra or {})
    if bearer:
        headers["Authorization"] = f"Bearer {bearer}"
        if key:
            headers[CALLER_HEADER] = key
    if data is not None:
        headers["Content-Type"] = "application/json"
    answer = raw_request(f"{api}{path}", method, headers, data, timeout)
    if answer[0] == 429:
        _CALLERS["limited"] += 1
        if _CALLERS["limited"] == 1:
            tell(
                "the portal answered 429 (too many requests): the firewall or a route budget limited this run. Nothing was "
                "done for that request. If the firewall's limits are below their defaults, lower "
                "PORTAL_LIVE_PERSON_REQUESTS_PER_MINUTE and PORTAL_LIVE_ADDRESS_REQUESTS_PER_MINUTE."
            )
    return answer


def _key_in(status: int, raw: bytes) -> str | None:
    """The caller key a profile answer holds, or None when it holds none."""
    if status != 200:
        return None
    body = decoded(raw)
    key = body.get("caller_key") if isinstance(body, dict) else None
    return key if is_caller_key(key) else None


def _keep(api: str, subject: str, key: str | None) -> None:
    with _CALLERS["lock"]:
        _CALLERS["keys"][(api, subject)] = key
    if key:
        with _CALLERS["seen_lock"]:
            _CALLERS["seen"].add(key)


def _caller_key(api: str, bearer: str, timeout: float, again: bool = False) -> tuple[str | None, Answer | None]:
    """The caller key to send with a person's token, read from the profile once for each person.

    Returns (key, None), with the key None where there is none to send: the
    API hands out none, the profile read refused this token, or the token
    names nobody. Returns (None, answer) when the profile read was not
    served (a server error or a 429, after three tries): whether a key is
    needed is then not known, and `answer` is what the read answered. That
    is not kept: the next request reads the profile again.

    `again` drops the key that is held and reads the profile once more.
    """
    subject = subject_of(bearer)
    if subject is None:
        return None, None
    person, this_token = (api, subject), (api, hashlib.sha256(bearer.encode()).hexdigest())
    with _CALLERS["lock"]:  # held over the read, so that two threads do not both read one person's profile
        if again:
            _CALLERS["keys"].pop(person, None)
            _CALLERS["refused"].pop(this_token, None)
        elif person in _CALLERS["keys"]:
            return _CALLERS["keys"][person], None
        elif this_token in _CALLERS["refused"]:
            return None, None
        for attempt in (1, 2, 3):
            try:
                answer = _send(api, "GET", PROFILE_PATH, bearer, None, timeout, None, None)
            except _NOT_SENT:
                if attempt == 3:
                    raise
                time.sleep(2 * attempt)
                continue
            if answer[0] not in _TRY_AGAIN or attempt == 3:
                break
            time.sleep(2 * attempt)
        status, _, raw = answer
        if status == 200:
            key = _key_in(status, raw)
            _keep(api, subject, key)
            return key, None
        if status in _TRY_AGAIN:
            return None, answer
        # Refused: this token gets no profile, and so no key. Kept for the token, not for the person,
        # whose next token may say something else.
        _CALLERS["refused"][this_token] = status
        return None, None


def _exchange(api: str, method: str, path: str, bearer: str | None, data: bytes | None, timeout: float, extra: dict | None) -> Answer:
    """One request as a person's client sends it: with the person's caller key, read first when it is not held yet."""
    profile = _is_profile(method, path)
    key = None
    if bearer and not profile:
        key, not_served = _caller_key(api, bearer, timeout)
        if not_served is not None:
            return not_served  # the request itself was not sent
    answer = _send(api, method, path, bearer, data, timeout, extra, key)
    if key and is_gateway_forbidden(answer[0], answer[2]):
        # The gateway refused the key before any function ran. A rotation of the origin secret
        # retires a key, so the profile is read again, once, and the request repeated once when
        # the key has changed. As the web application does.
        fresh, not_served = _caller_key(api, bearer, timeout, again=True)
        if not_served is None and fresh and fresh != key:
            answer = _send(api, method, path, bearer, data, timeout, extra, fresh)
    if profile and bearer:
        # A module's own profile read. The key it holds is kept, and the module is handed the
        # answer with the key replaced: a failure message or a report then cannot hold it.
        subject, key = subject_of(bearer), _key_in(answer[0], answer[2])
        if subject is not None and answer[0] == 200:
            _keep(api, subject, key)
        if key:
            answer = (answer[0], answer[1], answer[2].replace(key.encode("ascii"), CALLER_KEY_PLACEHOLDER.encode("ascii")))
    return answer


def _pause_before(attempt: int, answer: Answer | None) -> float:
    """How long to wait before a request is tried again: what the answer asks for, within a limit, or a growing pause."""
    if answer is not None and answer[0] == 429:
        try:
            return float(min(max(int(answer[1].get("retry-after", "")), 1), RETRY_AFTER_LIMIT_SECONDS))
        except ValueError:
            pass
    return 5.0 * attempt


def api_request(
    api: str,
    method: str,
    path: str,
    token: Token = None,
    body: dict | None = None,
    timeout: float = 40,
    tries: int = 1,
    headers: dict[str, str] | None = None,
) -> Answer:
    """One request to the portal's API, as a signed-in person's client sends it: (status, headers by lower-case name, body).

    With a token the request carries the person's caller key wherever the
    API hands one out (see the top of this file), and it takes its turn in
    this machine's pace. `headers` are sent besides (an `Origin`, say).

    `tries` above 1 is for reads only. A read that could not be sent, or
    that was answered with a server error or "too many requests", is tried
    again after a pause. A write is sent once: whether it was applied is
    then for the caller to find out. A 429 always means that it was not.
    """
    data = json.dumps(body).encode() if body is not None else None
    tries = max(1, tries)
    for attempt in range(1, tries + 1):
        try:
            answer = _exchange(api, method, path, resolve(token), data, timeout, headers)
        except _NOT_SENT:
            if attempt >= tries:
                raise
            time.sleep(_pause_before(attempt, None))
            continue
        if answer[0] not in _TRY_AGAIN or attempt >= tries:
            return answer
        time.sleep(_pause_before(attempt, answer))
    raise AssertionError("unreachable")


def api_call(api: str, method: str, path: str, token: Token = None, body: dict | None = None, timeout: float = 40, tries: int = 1):
    """The same request with its body read: (status, body). The body is JSON, None when empty, or text."""
    status, _, raw = api_request(api, method, path, token, body, timeout, tries)
    return status, decoded(raw)


def caller_key_of(api: str, token: Token, timeout: float = 40) -> str | None:
    """The caller key the API handed the token's person, or None when it handed out none.

    None means one of two things: this API hands out no key (it is reached
    directly, or is an older one), or the profile read refused the person
    (no persona role), who then has no key and can have none.

    The value is a credential of that person: whoever sends it uses up the
    person's request allowance. Send it, compare it, count its length. Never
    print it, and never put it into an assertion message or a report.
    """
    bearer = resolve(token)
    if not bearer:
        return None
    key, not_served = _caller_key(api, bearer, timeout)
    if not_served is not None:
        raise RuntimeError(f"live mode: the profile read answered {not_served[0]}, so it is not known whether this API hands out a caller key")
    return key


def refusal_without_a_role(api: str, token: Token) -> int:
    """The status a route other than the profile read answers a signed-in person who holds no portal role.

    403 from the API's function where the API hands out no caller key. 401
    from the gateway where it does: such a person is refused the profile
    read, so is never handed a key, and a request without the caller header
    is refused before a function is asked. Which of the two this deployment
    is, is read from the profile of `token`, a person who does hold a role.
    """
    return 401 if caller_key_of(api, token) else 403


def never_print(key: Any) -> None:
    """Treat a value as a caller key that was handed out: `redact` replaces it from now on.

    For a key that came by another way than the helper: a check that reads
    the profile with `raw_request`, to see the answer as it is.
    """
    if is_caller_key(key):
        with _CALLERS["seen_lock"]:
            _CALLERS["seen"].add(key)


def forget_callers() -> None:
    """Forget every key, refusal and pace. For a test of this file: a run has no use for it."""
    with _CALLERS["lock"]:
        _CALLERS["keys"].clear()
        _CALLERS["refused"].clear()
    with _CALLERS["pace_lock"]:
        _CALLERS["paces"].clear()
    _CALLERS["limited"] = 0


class Portal:
    """Containment of one Runtime through the portal's API. A token can be a string or a function that returns one."""

    def __init__(self, api: str, agent_id: str, runtime_arn: str) -> None:
        self.api, self.agent_id, self.runtime_arn = api, agent_id, runtime_arn

    def contain(self, token: Token, reason: str):
        return api_call(
            self.api,
            "POST",
            f"/agents/{self.agent_id}/containment/contain",
            token,
            {"reason": reason, "runtime_arn": self.runtime_arn},
        )

    def release(self, token: Token, reason: str = "Live validation: release the validation Runtime."):
        return api_call(
            self.api,
            "POST",
            f"/agents/{self.agent_id}/containment/release",
            token,
            {"reason": reason, "runtime_arn": self.runtime_arn},
        )

    def view(self, token: Token, patience: float = 60) -> dict:
        """The containment view. An agent the portal has not listed yet is asked for again for up to `patience` seconds.

        The portal lists agents from a short-lived cache, so a Runtime that
        was just made, or whose registration was just removed, can answer 404
        for a moment.
        """
        deadline = time.monotonic() + patience
        while True:
            status, body = api_call(self.api, "GET", f"/agents/{self.agent_id}/containment", token, tries=4)
            if status != 404 or time.monotonic() > deadline:
                break
            time.sleep(5)
        assert status == 200, (status, body)
        return body

    def sweep_event(self, token: Token, request_id: str, number: int) -> dict | None:
        """The event the given sweep of the given contain left, as the view shows it."""
        for event in self.view(token)["events"]:
            if event["action"] == "sweep" and event.get("sweep") == number and event["request_id"] == request_id:
                return event
        return None

    def wait_for_sweep(self, token: Token, request_id: str, number: int, deadline: float, every: int = 15) -> dict | None:
        """Poll the view until the sweep has left its event or `deadline` (time.monotonic) has passed.

        A poll that could not be sent is no reading, and the wait goes on: a
        step that took an hour to set up must not fail because the connection
        was away for a moment.
        """
        while True:
            try:
                event = self.sweep_event(token, request_id, number)
            except OSError:  # the request did not get through (urllib's errors are of this kind)
                event = None
            if event is not None or time.monotonic() > deadline:
                return event
            time.sleep(every)


# --- local personas of the portal's own user pool ----------------------------------------


def password() -> str:
    alphabet = string.ascii_letters + string.digits
    return "Aa1!" + "".join(secrets.choice(alphabet) for _ in range(28))


def sign_in_local(idp: Any, pool: str, client: str, username: str, secret: str) -> dict[str, str]:
    """Sign a new local user in with SRP and enrol the authenticator the pool requires. The tokens."""
    import pyotp
    from pycognito.aws_srp import AWSSRP

    srp = AWSSRP(username=username, password=secret, pool_id=pool, client_id=client, client=idp)
    start = idp.initiate_auth(AuthFlow="USER_SRP_AUTH", AuthParameters=srp.get_auth_params(), ClientId=client)
    step = idp.respond_to_auth_challenge(
        ClientId=client,
        ChallengeName="PASSWORD_VERIFIER",
        ChallengeResponses=srp.process_challenge(start["ChallengeParameters"], srp.get_auth_params()),
    )
    association = idp.associate_software_token(Session=step["Session"])
    verified = idp.verify_software_token(
        Session=association["Session"], UserCode=pyotp.TOTP(association["SecretCode"]).now()
    )
    done = idp.respond_to_auth_challenge(
        ClientId=client,
        ChallengeName="MFA_SETUP",
        Session=verified["Session"],
        ChallengeResponses={"USERNAME": username},
    )
    return done["AuthenticationResult"]


def refresh(idp: Any, client: str, refresh_token: str) -> dict[str, str]:
    """New ID and access tokens for a refresh token, through the one flow every app client of the portal allows."""
    return idp.initiate_auth(
        AuthFlow="REFRESH_TOKEN_AUTH", AuthParameters={"REFRESH_TOKEN": refresh_token}, ClientId=client
    )["AuthenticationResult"]


def delete_users(idp: Any, pool: str, usernames: Iterable[str], gone: Callable[[str], None] | None = None) -> None:
    """Delete users of a user pool. `gone` is called with each name that no longer exists.

    A user that is not there counts as deleted, so that a second try does not
    fail on the ones the first try removed. A user that cannot be deleted
    does not keep the others: all are tried, then the first failure is raised.
    """
    failure: Exception | None = None
    for name in list(usernames):
        try:
            idp.admin_delete_user(UserPoolId=pool, Username=name)
        except Exception as error:  # noqa: BLE001 - the others are still tried
            if error_code(error) != "UserNotFoundException":
                failure = failure or error
                continue
        if gone is not None:
            gone(name)
    if failure is not None:
        raise failure


def federated_profiles(idp: Any, pool: str, provider: str, addresses: Iterable[str]) -> list[str]:
    """The user pool profiles of a SAML provider's people, found by their addresses.

    A person's first sign-in creates a profile named `<provider>_<subject>`.
    When the sign-in ends before its tokens, that name is never learned. The
    address is: the identity provider sends it, and the user pool can be
    searched by it. Only profiles of the provider are returned, never a
    local user who happens to have the same address.
    """
    found: list[str] = []
    for address in addresses:
        quoted = address.replace("\\", "\\\\").replace('"', '\\"')
        users = idp.list_users(UserPoolId=pool, Filter=f'email = "{quoted}"', Limit=60).get("Users", [])
        found += [user["Username"] for user in users if user["Username"].lower().startswith(f"{provider.lower()}_")]
    return sorted(set(found))


def sign_in_refusal(page_text: Any) -> str | None:
    """Why AWS IAM Identity Center refuses a sign-in, as its page says it, or None for a page that is no refusal.

    A person the identity provider does not let into the application is
    shown a page, and nothing is sent on to the user pool: no callback ever
    comes. A sign-in that waits for the callback would wait out its whole
    time. The page is known by its heading, which must stand on a line of
    its own; what is returned is the line that says why ("No access", "Bad
    input"), or the heading where the page says no more.
    """
    lines = [line.strip() for line in str(page_text or "").splitlines() if line.strip()]
    for index, line in enumerate(lines):
        if line.rstrip(".:").casefold() == IDENTITY_CENTER_REFUSAL.casefold():
            said = [after for after in lines[index + 1 : index + 3] if after.rstrip(".").casefold() != IDENTITY_CENTER_REFUSAL_INTRODUCTION.casefold()]
            return said[0][:120] if said else IDENTITY_CENTER_REFUSAL
    return None


class LocalPersonas:
    """Users of the portal's user pool whose names carry the run's marker. Removes exactly those.

    With a `journal`, a user's name is on record before the user is created.
    """

    def __init__(self, idp: Any, pool: str, client: str, marker: str, journal: Journal | None = None) -> None:
        self.idp, self.pool, self.client, self.marker, self.journal = idp, pool, client, marker, journal
        self.created: list[str] = []
        self.results: dict[str, dict[str, str]] = {}

    def add(self, persona: str, group: str | None) -> dict[str, str]:
        email = f"{self.marker}-{persona}@example.com"
        secret = password()
        # On record before it exists: a user whose creation was cut off, or answered by nothing,
        # is removed all the same.
        self.created.append(email)
        if self.journal is not None:
            self.journal.intend("users", "users", pool=self.pool, usernames=list(self.created))
        self.idp.admin_create_user(
            UserPoolId=self.pool,
            Username=email,
            MessageAction="SUPPRESS",
            UserAttributes=[{"Name": "email", "Value": email}, {"Name": "email_verified", "Value": "true"}],
        )
        self.idp.admin_set_user_password(UserPoolId=self.pool, Username=email, Password=secret, Permanent=True)
        if group:
            self.idp.admin_add_user_to_group(UserPoolId=self.pool, Username=email, GroupName=group)
        self.results[persona] = {**sign_in_local(self.idp, self.pool, self.client, email, secret), "Username": email}
        return self.results[persona]

    def renew(self, persona: str) -> dict[str, str]:
        """Replace the persona's ID and access token with new ones. The refresh token stays."""
        self.results[persona].update(refresh(self.idp, self.client, self.results[persona]["RefreshToken"]))
        return self.results[persona]

    def id_token(self, persona: str) -> str:
        """The persona's ID token, renewed first when it is about to end."""
        if seconds_left(self.results[persona]["IdToken"]) < RENEW_WITHIN_SECONDS:
            self.renew(persona)
        return self.results[persona]["IdToken"]

    def token(self, persona: str) -> Callable[[], str]:
        """The same as a function, for a call that is repeated over a long wait."""
        return lambda: self.id_token(persona)

    def _on_record(self) -> None:
        if self.journal is None:
            return
        if self.created:
            self.journal.note("users", usernames=list(self.created))
        else:
            self.journal.done("users")

    def remove(self, keep: tuple[str, ...] = ()) -> None:
        """Delete this run's users, all but those in `keep`. Can be called again after it raised."""

        def gone(email: str) -> None:
            self.created.remove(email)
            self._on_record()

        delete_users(self.idp, self.pool, [email for email in self.created if email not in keep], gone)
        # A user that is kept on purpose is on record where its keeper wrote it down, not here.
        self.created = [email for email in self.created if email not in keep]
        self._on_record()


@contextlib.contextmanager
def signed_in(
    module: str,
    marker: str,
    api: str,
    region: str,
    pool: str,
    client: str,
    platform_session: Any,
    groups: dict[str, str | None],
    say: Callable[[str], None] = tell,
) -> Iterator[LocalPersonas]:
    """This run's people, signed in, for a module that changes nothing but its own users.

    `groups` names each persona's group of the user pool, or None for a
    person in no group. The users are on record in a state file before they
    are created and are deleted whatever ends the run: Ctrl-C, `kill` and a
    closed terminal run the cleanup, the deletion is repeated with growing
    pauses, and a run that was killed outright leaves the state file, from
    which `portal_live_recover.py` deletes them. A module refuses to start
    while such a file of an earlier run against the same portal is left.
    """
    refuse_leftovers(api)
    journal = Journal(
        module,
        marker,
        {
            "api": api,
            "region": region,
            "pool": pool,
            "platform_account": platform_session.client("sts").get_caller_identity()["Account"],
            "credentials": {"platform": credential_source("PLATFORM")},
        },
    )
    say(journal.notice())
    personas = LocalPersonas(platform_session.client("cognito-idp", region_name=region), pool, client, marker, journal)
    with cleanup_on_termination():
        try:
            for persona, group in groups.items():
                personas.add(persona, group)
            yield personas
        finally:
            in_turn(
                lambda: insist(
                    personas.remove,
                    "deleting this run's users",
                    say,
                    f"Delete them by hand: the users of the pool {pool} whose names begin with {marker}-.",
                ),
                lambda: journal.close(say),
            )


# --- the validation Runtime, seen from its own account -----------------------------------


def runtime_parts(arn: str) -> tuple[str, str, str]:
    """(Region, account, Runtime id) of a Runtime ARN."""
    parts = arn.split(":")
    if len(parts) != 6 or parts[2] != "bedrock-agentcore" or not parts[5].startswith("runtime/"):
        raise RuntimeError(f"live mode: {redact(repr(arn))} is not an AgentCore Runtime ARN")
    return parts[3], parts[4], parts[5].split("/", 1)[1]


def require_validation_runtime(control: Any, arn: str) -> None:
    """Refuse a Runtime that does not carry the tag. Every step that blocks or loads a Runtime asks first."""
    tags = control.list_tags_for_resource(resourceArn=arn).get("tags", {})
    if tags.get(SAFETY_TAG[0]) != SAFETY_TAG[1]:
        raise Refused(
            f"refusing to touch {arn.rsplit('/', 1)[-1]}: it is not tagged {SAFETY_TAG[0]}={SAFETY_TAG[1]}. "
            "Point this module at a validation Runtime, never at a production agent."
        )


def policy_document(control: Any, arn: str) -> dict | None:
    try:
        raw = control.get_resource_policy(resourceArn=arn).get("policy")
    except Exception as error:  # noqa: BLE001
        if error_code(error) == "ResourceNotFoundException":
            return None
        raise
    return json.loads(raw) if raw else None


def statements(control: Any, arn: str) -> list[dict]:
    value = (policy_document(control, arn) or {}).get("Statement", [])
    return value if isinstance(value, list) else [value]


def is_contained(control: Any, arn: str) -> bool:
    return any(s.get("Sid") == CONTAINMENT_SID for s in statements(control, arn))


def remove_containment_statement(control: Any, arn: str) -> bool:
    """Owned cleanup with the cell account's credentials: drop the portal's statement, keep every other one."""
    document = policy_document(control, arn)
    current = statements(control, arn)
    kept = [s for s in current if s.get("Sid") != CONTAINMENT_SID]
    if document is None or len(kept) == len(current):
        return False
    if kept:
        control.put_resource_policy(resourceArn=arn, policy=json.dumps({**document, "Statement": kept}))
    else:
        control.delete_resource_policy(resourceArn=arn)
    return True


def release_or_remove(portal: Portal, token: Token, control: Any, arn: str) -> str:
    """Lift a block this run placed. Through the portal by a second person first; with the cell's own credentials if that fails.

    Returns what was done: `not contained`, `released` or `statement removed`.
    The second way leaves the Runtime's history saying that it is contained,
    which the next contain puts right; it is there so that a run that failed
    never leaves a Runtime blocked.
    """
    if not is_contained(control, arn):
        return "not contained"
    try:
        status, body = portal.release(token)
    except Exception as error:  # noqa: BLE001 - the block must still be lifted
        status, body = None, repr(error)
    if status == 200 and not is_contained(control, arn):
        return "released"
    tell(f"cleanup: the release through the portal did not lift the block ({status} {body}); removing the statement")
    remove_containment_statement(control, arn)
    return "statement removed"


def remove_own_statement(control: Any, arn: str) -> str:
    """Lift a block with the cell account's credentials alone, for a cleanup that has no second person to ask.

    Only on a Runtime that carries the validation tag. Returns `statement
    removed` or `not contained`. The Runtime's history in the portal goes on
    saying that it is contained until the next contain puts that right.
    """
    require_validation_runtime(control, arn)
    return "statement removed" if remove_containment_statement(control, arn) else "not contained"


# --- a Runtime's usage, as the service's own metric shows it -----------------------------------

# The usage metric Amazon Bedrock AgentCore publishes for a Runtime, in the Runtime's own account:
# the memory its sessions used, in GB-hours, at one-minute resolution, under the dimensions
# `Resource` (the Runtime's ARN) and `Service` (Amazon Bedrock AgentCore developer guide, "Resource
# usage metrics and logs"). The guide says the data may be delayed by up to 60 minutes. Measured
# on 2026-11-30 the minutes of a contain could be read a few minutes later.
USAGE_NAMESPACE = "AWS/Bedrock-AgentCore"
USAGE_METRIC = "MemoryUsed-GBHours"
USAGE_SERVICE = "AgentCore.Runtime"
USAGE_MINUTE = 60
# The level before a load is that of this long before the load's first session.
USAGE_BEFORE_SECONDS = 900
# Usage is back at about its level before a load when a minute's sum is at most that level plus
# this share of what the load added. Measured with 2,200 sessions: 0.027 before the load, about
# 55 while they were live, 41 and 17 in the two minutes of the contain and 0.055 in the third,
# which is 0.05 percent of what the load added. One percent is what 22 such sessions still use.
USAGE_SETTLED_SHARE = 0.01
# How long after the end of the first sweep the usage may take to be back there.
USAGE_SETTLES_WITHIN_SECONDS = 300
# A request for one-minute sums is answered with at most this many of them.
USAGE_MINUTES_A_REQUEST = 1440


def runtime_usage(cloudwatch: Any, runtime_arn: str, since: float, until: float) -> dict[int, float]:
    """The memory a Runtime's sessions used between two moments (time.time), as one-minute sums: {start of the minute: GB-hours}.

    Read from Amazon CloudWatch in the Runtime's own account, where the
    service publishes it. A minute for which nothing was published is not in
    the answer: the service has not published it yet, or nothing ran.
    """
    import datetime as dt

    def moment(seconds: float) -> Any:
        return dt.datetime.fromtimestamp(seconds, dt.timezone.utc)  # noqa: UP017 - also on a Python older than 3.11

    series: dict[int, float] = {}
    start = int(since // USAGE_MINUTE) * USAGE_MINUTE
    last = (int(until // USAGE_MINUTE) + 1) * USAGE_MINUTE
    while start < last:
        end = min(last, start + USAGE_MINUTES_A_REQUEST * USAGE_MINUTE)
        answer = cloudwatch.get_metric_statistics(
            Namespace=USAGE_NAMESPACE,
            MetricName=USAGE_METRIC,
            Dimensions=[{"Name": "Resource", "Value": runtime_arn}, {"Name": "Service", "Value": USAGE_SERVICE}],
            StartTime=moment(start),
            EndTime=moment(end),
            Period=USAGE_MINUTE,
            Statistics=["Sum"],
        )
        for point in answer.get("Datapoints", []):
            series[int(point["Timestamp"].timestamp())] = float(point["Sum"])
        start = end
    return series


def _middle(values: list[float]) -> float:
    ordered = sorted(values)
    half = len(ordered) // 2
    return ordered[half] if len(ordered) % 2 else (ordered[half - 1] + ordered[half]) / 2


def usage_levels(series: dict[int, float], load_began: float, load_ended: float, until: float) -> dict[str, Any]:
    """A Runtime's usage before a load and while the load's sessions were live, from its one-minute sums.

    `before`: the middle value of the minutes that ended in the quarter of
    an hour before the load's first session, 0 when the service published
    none for them (nothing ran). `live`: the middle value of the whole
    minutes between the load's last session and `until`. When there is no
    such minute it is the highest minute since the load began, and None
    when the series holds none of those either: what the sessions used is
    then not known.
    """
    before = [value for minute, value in series.items() if load_began - USAGE_BEFORE_SECONDS <= minute and minute + USAGE_MINUTE <= load_began]
    whole = [value for minute, value in series.items() if load_ended <= minute and minute + USAGE_MINUTE <= until]
    partly = [value for minute, value in series.items() if load_began < minute + USAGE_MINUTE and minute < until]
    return {
        "before": _middle(before) if before else 0.0,
        "before_minutes": len(before),
        "live": _middle(whole) if whole else (max(partly) if partly else None),
        "live_minutes": len(whole),
    }


def usage_verdict(
    series: dict[int, float],
    *,
    load_began: float,
    load_ended: float,
    contained_at: float,
    swept_at: float,
    until: float,
    share: float = USAGE_SETTLED_SHARE,
    within: float = USAGE_SETTLES_WITHIN_SECONDS,
) -> dict[str, Any]:
    """Whether a Runtime's usage went back to about its level before a load once its sessions were stopped.

    Every moment is as time.time counts. `swept_at`: when the first sweep
    of the contain had ended. `until`: up to when nothing new can have
    started in the Runtime (the moment the run invokes it again, or the
    moment the series was read). The minutes that are judged are the whole
    minutes from `within` seconds after `swept_at` up to `until`. Each must
    be at most the level before the load plus `share` of what the load
    added.

    A minute without a datapoint is taken for no usage only when the series
    holds a datapoint of a later minute: the service had then published
    past it. A minute after the newest datapoint is not known, since the
    service may not have published it yet.

    `verdict` is one of

      returned       the first minute that is judged is known, and every
                     known one is at or below the level
      not_returned   a minute that is judged is above it
      not_shown      the series does not say: nothing was published for the
                     time the sessions were live, the load does not show in
                     it, or nothing is known yet of the minutes to judge

    and `detail` says it in a sentence. The figures beside them are for a
    report.
    """
    levels = usage_levels(series, load_began, load_ended, contained_at)
    before, live = levels["before"], levels["live"]
    first = (int((swept_at + within) // USAGE_MINUTE) + 1) * USAGE_MINUTE
    judged = [minute for minute in range(first, int(until), USAGE_MINUTE) if minute + USAGE_MINUTE <= until]
    newest = max(series) if series else None
    contained = int(contained_at // USAGE_MINUTE) * USAGE_MINUTE
    found: dict[str, Any] = {
        **levels,
        "at_most": None,
        "judged_minutes": len(judged),
        "known_minutes": 0,
        "highest_judged": None,
        # The whole minutes from the one of the contain on, by how many minutes after it they began.
        "minutes_after_the_contain": {
            f"+{(minute - contained) // USAGE_MINUTE}": series[minute] for minute in sorted(series) if contained <= minute and minute + USAGE_MINUTE <= until
        },
    }

    def said(verdict: str, detail: str) -> dict[str, Any]:
        return {**found, "verdict": verdict, "detail": detail}

    if live is None:
        return said("not_shown", "the metric holds no datapoint for the time the sessions were live: nothing was published for it, or not yet")
    if live <= before:
        return said(
            "not_shown",
            f"the usage while the sessions were live ({live:.3g}) was not above the usage before the load ({before:.3g}): the metric does not show this load",
        )
    found["at_most"] = at_most = before + share * (live - before)
    known = {minute: series.get(minute, 0.0) for minute in judged if newest is not None and minute <= newest}
    found["known_minutes"] = len(known)
    found["highest_judged"] = max(known.values()) if known else None
    levels_said = f"before the load {before:.3g}, while the sessions were live {live:.3g}"
    above = {minute: value for minute, value in known.items() if value > at_most}
    if above:
        worst = max(above, key=lambda minute: above[minute])
        return said(
            "not_returned",
            f"{len(above)} of the {len(known)} minutes that are known from {within:.0f} s after the first sweep's end were above {at_most:.3g}: "
            f"the highest was {above[worst]:.3g}, {worst - swept_at:.0f} s after that end ({levels_said})",
        )
    if not judged:
        return said("not_shown", f"no whole minute lies between {within:.0f} s after the first sweep's end and the moment the Runtime was invoked again")
    if not known:
        return said(
            "not_shown",
            f"the service had published nothing yet for the minutes from {within:.0f} s after the first sweep's end: its newest datapoint "
            f"is of the minute that began {newest - contained_at:.0f} s after the contain. It says the data can be an hour late",
        )
    return said(
        "returned",
        f"{len(known)} of the {len(judged)} minutes from {within:.0f} s after the first sweep's end were at most {at_most:.3g} "
        f"(the highest was {max(known.values()):.3g}; {levels_said})",
    )


def error_code(error: BaseException) -> str:
    return str((getattr(error, "response", None) or {}).get("Error", {}).get("Code") or type(error).__name__)


def error_text(error: BaseException) -> str:
    """The error's code and what the service said, for a report."""
    said = (getattr(error, "response", None) or {}).get("Error", {}).get("Message")
    return f"{error_code(error)}: {said}" if said else error_code(error)


def error_words(error: BaseException) -> str:
    """The same for a person at the terminal: an error that is not a service's answer says what it is in its own words."""
    if getattr(error, "response", None):
        return error_text(error)
    return f"{type(error).__name__}: {error}"[:300] if str(error) else type(error).__name__


# --- the portal stack's resources --------------------------------------------------------


def stack_resources(cloudformation: Any, stack: str) -> list[dict]:
    found: list[dict] = []
    for page in cloudformation.get_paginator("list_stack_resources").paginate(StackName=stack):
        found += page["StackResourceSummaries"]
    return found


def pick(resources: list[dict], kind: str, contains: str, excludes: tuple[str, ...] = ()) -> str:
    """The physical id of the one resource of a type whose logical id holds `contains`."""
    matches = [
        r["PhysicalResourceId"]
        for r in resources
        if r["ResourceType"] == kind
        and contains in r["LogicalResourceId"]
        and not any(word in r["LogicalResourceId"] for word in excludes)
    ]
    if len(matches) != 1:
        raise RuntimeError(f"the stack holds {len(matches)} resources of type {kind} named *{contains}*, expected one")
    return matches[0]


def audit_table(cloudformation: Any, stack: str) -> str:
    """The name of the portal's audit table: the one table of the portal stack whose logical id says so.

    Not "the table of the stack": where billed cost is on, the stack holds
    a second table (the cost snapshot), and the order in which a stack's
    resources are listed is not a thing to rest on.
    """
    pages = cloudformation.get_paginator("list_stack_resources").paginate(StackName=stack)
    return pick([resource for page in pages for resource in page["StackResourceSummaries"]], "AWS::DynamoDB::Table", "AuditTable")


def stack_outputs(cloudformation: Any, stack: str) -> dict[str, str]:
    described = cloudformation.describe_stacks(StackName=stack)["Stacks"][0]
    return {o["OutputKey"]: o["OutputValue"] for o in described.get("Outputs", [])}


# How the application shell begins: the one document every page of the web application is served as.
APPLICATION_SHELL = b"<!doctype html>"


def web_addresses(proposal_id: str) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """Addresses of the web application that are pages although they hold dots, and addresses of files that are not there.

    `proposal_id` has the form of a proposal's id, `<tenant>.<agent id>.<serial>`:
    its page is asked for as a link without the closing slash has it, as the
    application writes it (with the slash), and with each dot written `%2E`.
    The last page ends in an encoded dot and a kind of file the bundle
    holds: a path is compared as it was sent, so it is no file either.

    The files end in a dot and a kind of file every bundle holds (a script,
    and `json` for `config.json`). They are not there, and a browser that
    asks for a script must not be handed a page.
    """
    pages = (
        f"/proposals/{proposal_id}",
        f"/proposals/{proposal_id}/",
        f"/proposals/{proposal_id.replace('.', '%2E')}",
        "/agents/report%2Ejson",
    )
    return pages, ("/assets/does-not-exist.js", "/agents/report.json")


def web_answers(portal_url: str, paths: Iterable[str]) -> dict[str, tuple[int, bool]]:
    """What the portal's distribution answers for each address: (status, whether it is the application shell).

    A path is sent as it is written here (a percent sign stays one), and
    no token is sent: the files of the web application need none.
    """
    answered: dict[str, tuple[int, bool]] = {}
    for path in paths:
        try:
            with urllib.request.urlopen(f"{portal_url.rstrip('/')}{path}", timeout=30) as response:
                answered[path] = (response.status, APPLICATION_SHELL in response.read(400).lower())
        except urllib.error.HTTPError as error:
            answered[path] = (error.code, False)
    return answered


def published_configuration(portal_url: str) -> dict[str, Any]:
    """The `config.json` the web application starts from, as the portal's distribution serves it."""
    with urllib.request.urlopen(f"{portal_url.rstrip('/')}/config.json", timeout=30) as response:
        return json.loads(response.read())


def simulated(iam: Any, role_arn: str, action: str, resource: str, leading_key: str | None = None) -> str:
    """What a role's policies decide for one action on one resource: `allowed`, `implicitDeny` or `explicitDeny`.

    Asked of IAM's policy simulator (SimulatePrincipalPolicy), which
    evaluates the role's policies and calls nothing with the role.

    `leading_key` is the partition key of a request to a table of Amazon
    DynamoDB. The portal's functions are held to their partitions by a
    condition on `dynamodb:LeadingKeys` that must hold for every key of a
    request, and such a condition holds for a request that carries none. So
    the key is handed to the simulation, and a simulation that says it was
    not handed the key is refused here: its decision would say nothing.
    Raises what IAM raised when the caller may not ask (`NOT_ALLOWED_TO_ASK`).
    """
    arguments: dict[str, Any] = {"PolicySourceArn": role_arn, "ActionNames": [action], "ResourceArns": [resource]}
    if leading_key is not None:
        arguments["ContextEntries"] = [{"ContextKeyName": LEADING_KEYS, "ContextKeyValues": [leading_key], "ContextKeyType": "stringList"}]
    results = iam.simulate_principal_policy(**arguments)["EvaluationResults"]
    if len(results) != 1:
        raise RuntimeError(f"IAM gave {len(results)} results for one action on one resource")
    missing = set(results[0].get("MissingContextValues") or [])
    for specific in results[0].get("ResourceSpecificResults") or []:
        missing |= set(specific.get("MissingContextValues") or [])
    if leading_key is not None and LEADING_KEYS in missing:
        raise RuntimeError(f"IAM evaluated {action} without the partition key it was handed: its decision says nothing")
    return results[0]["EvalDecision"]


DEPTH_ATTRIBUTES = (
    "ApproximateNumberOfMessages",
    "ApproximateNumberOfMessagesNotVisible",
    "ApproximateNumberOfMessagesDelayed",
)


def queue_depth(sqs: Any, url: str) -> tuple[int, int, int]:
    """(visible, in flight, delayed). The figures are approximate and lag by some seconds."""
    attributes = sqs.get_queue_attributes(QueueUrl=url, AttributeNames=list(DEPTH_ATTRIBUTES))["Attributes"]
    return tuple(int(attributes[name]) for name in DEPTH_ATTRIBUTES)  # type: ignore[return-value]


def wait_until(check: Callable[[], Any], timeout: float, every: float = 10) -> Any:
    """The first truthy value of `check`, or its last value once `timeout` seconds have passed."""
    deadline = time.monotonic() + timeout
    while True:
        value = check()
        if value or time.monotonic() > deadline:
            return value
        time.sleep(every)


# --- restoring actions the modules and the recovery share ----------------------------------

SET_ASIDE_POLL_SECONDS = 30
SAY_EVERY_SECONDS = 300


def enable_mapping(functions: Any, uuid: str) -> str:
    """Switch an event source mapping on unless it is on, wait until the service says Enabled, and return its state."""

    def state() -> str:
        return functions.get_event_source_mapping(UUID=uuid)["State"]

    if state() not in ("Enabled", "Enabling"):
        # A mapping that is still on its way to Disabled refuses an update for a moment.
        for _ in range(18):
            try:
                functions.update_event_source_mapping(UUID=uuid, Enabled=True)
                break
            except Exception as error:  # noqa: BLE001
                if error_code(error) != "ResourceInUseException":
                    raise
                time.sleep(10)
    return wait_until(lambda: state() == "Enabled" and "Enabled", timeout=300) or state()


def restore_alarm(cloudwatch: Any, name: str, marker: str) -> str:
    """Set an alarm back to OK if it is still in the state this run put it in. Returns what was done.

    An alarm that is not OK for a reason of its own is left as it is: set to
    OK by hand, it would hide a real cause until its next evaluation.
    """
    alarms = cloudwatch.describe_alarms(AlarmNames=[name])["MetricAlarms"]
    if len(alarms) != 1:
        raise Refused(f"the alarm {name} was not found")
    state = alarms[0]["StateValue"]
    if state == "OK":
        return "OK"
    if marker not in (alarms[0].get("StateReason") or ""):
        return f"left in {state}: not this run's doing"
    cloudwatch.set_alarm_state(AlarmName=name, StateValue="OK", StateReason=f"live validation {marker}: restored after the wiring check")
    return "set back to OK"


def sweep_of(body: str) -> Any:
    """A sweep request read without the product's decoder, for a recovery on a Python that cannot import the product."""
    document = json.loads(body)
    if not isinstance(document, dict) or document.get("kind") != "containment_sweep":
        raise ValueError("not a sweep request")
    return types.SimpleNamespace(
        sweep=document.get("sweep"), runtime_arn=document.get("runtime_arn"), request_id=document.get("request_id")
    )


def take_out(sqs: Any, dead: str, request_id: str, decode: Callable[[str], Any]) -> tuple[list[dict], int]:
    """Remove one contain's messages from the dead-letter queue. What was removed, and how many others were left in place.

    Receives, reads each body with `decode` (the product's own decoder), and
    deletes only a message that names the contain. Every other message is
    made visible again at once. The queue is never purged.
    """
    mine: list[dict] = []
    others: set[str] = set()
    for _ in range(6):
        try:
            messages = sqs.receive_message(QueueUrl=dead, MaxNumberOfMessages=10, WaitTimeSeconds=2, VisibilityTimeout=30).get("Messages", [])
            for message in messages:
                try:
                    decoded = decode(message["Body"])
                except Exception:  # noqa: BLE001 - not a sweep request: not this contain's
                    decoded = None
                if decoded is not None and decoded.request_id == request_id:
                    sqs.delete_message(QueueUrl=dead, ReceiptHandle=message["ReceiptHandle"])
                    mine.append({"sweep": decoded.sweep, "runtime_arn": decoded.runtime_arn, "request_id": decoded.request_id})
                else:
                    others.add(message["MessageId"])
                    sqs.change_message_visibility(QueueUrl=dead, ReceiptHandle=message["ReceiptHandle"], VisibilityTimeout=0)
        except Exception:  # noqa: BLE001
            if mine:
                break  # what was removed before the failure is still reported as removed
            raise
        if not messages:
            break
    return mine, len(others)


def take_out_when_set_aside(
    sqs: Any,
    dead: str,
    queue: str,
    request_id: str,
    deadline: float,
    decode: Callable[[str], Any],
    say: Callable[[str], None] = tell,
    by_hand: str = "",
    wait: bool = True,
) -> tuple[list[dict], int, str]:
    """Remove a contain's message from the dead-letter queue, waiting for it until `deadline` (time.time).

    Nobody but the sweeper can take a message off the sweep queue, so a sweep
    that was claimed and never finished cannot be called back: about half an
    hour after its contain it is in the dead-letter queue, whatever became of
    the step that claimed it. Returns what was removed, how many messages of
    other contains were left in place, and how it ended:

      removed   this contain's message is out of the dead-letter queue
      none      the deadline has passed and the sweep queue is empty: nothing
                of this contain can be set aside any more
      pending   its message may still come: the wait was not asked for, the
                sweep queue still holds something, or the queues could not
                be read

    A read that fails is no reading, and the wait goes on to the deadline.
    """
    removed: list[dict] = []
    others, first, said = 0, True, 0.0
    until = time.strftime("%H:%M:%S", time.localtime(deadline))
    while True:
        # The first look does not go by the count, which lags; later ones do, so that messages of
        # other contains are not received over and over. A look that fails is no reading: the
        # queue is looked at again in a moment.
        with contextlib.suppress(Exception):
            if first or queue_depth(sqs, dead)[0]:
                removed, others = take_out(sqs, dead, request_id, decode)
        first = False
        if removed:
            return removed, others, "removed"
        now = time.time()
        if now >= deadline:
            break
        if not wait:
            return removed, others, "pending"
        if now - said >= SAY_EVERY_SECONDS:
            said = now
            say(
                f"waiting for sweep 2 of contain {request_id} to be set aside, so that it can be removed (until {until}). "
                f"Do not interrupt. If you must: {by_hand}"
            )
        time.sleep(SET_ASIDE_POLL_SECONDS)
    try:
        removed, others = take_out(sqs, dead, request_id, decode)
        if removed:
            return removed, others, "removed"
        nothing_to_come = queue_depth(sqs, queue) == (0, 0, 0)
    except Exception:  # noqa: BLE001 - not known, so not said
        return removed, others, "pending"
    return removed, others, "none" if nothing_to_come else "pending"


# --- the fixture pipeline of the release approval module -------------------------------------

# The tag a pipeline must carry before a live module starts an execution of it, has one of its
# approvals decided through the portal, or stops one of its executions.
RELEASE_FIXTURE_TAG = ("purpose", "portal-release-validation")
# What a fixture may hold: something to start from and something to wait at. A pipeline with an
# action of any other category builds, tests or deploys something, and approving it releases that.
FIXTURE_CATEGORIES = frozenset({"Source", "Approval"})
# The production approval of a Workload pipeline, by the names the blueprint's pipeline gives it:
# its stage, and its action without and with a Tool Gateway. The portal's release approval
# function answers an approval of these names and no other (apps/agent-factory-portal/api/
# portal_api/release.py), so a fixture is made with them.
RELEASE_APPROVAL_STAGE = "Prod"
RELEASE_APPROVAL_ACTIONS = ("ProdApproval", "ProdGatewayApproval")
# The receipt marker: the one action besides sources and manual approvals that a fixture may hold. A Workload
# pipeline with the managed runtime canary takes its production approval only from the approver it names, with
# a release receipt as the approval's summary, and the portal tells such a pipeline by its declaration: the
# stage of the production approval holds an action of this name that is handed the execution's id in this
# environment variable (apps/agent-factory-portal/api/portal_api/release.py, RECEIPT_ACTION and
# RECEIPT_VARIABLE). A fixture carries the same mark on an AWS CodeBuild action that names this build project,
# which nothing creates. Whatever makes a fixture takes the three names from here, so that it and the guard
# below use the same words.
RELEASE_CANARY_ACTION = "CanaryDeploy"
RELEASE_RECEIPT_VARIABLE = "CANARY_PIPELINE_EXECUTION_ID"
RELEASE_FIXTURE_ABSENT_PROJECT = "agenticai-portal-release-fixture-absent"
# The name by which the portal finds the evaluation gate of a pipeline and its run in an execution: by the name
# alone, in any stage and whatever the category of the action (apps/agent-factory-portal/api/portal_api/release.py,
# GATE_ACTION). In a pipeline without such an action the portal takes an approval only with the statement that the
# evidence was reviewed, and the release approval module sends the approvals that are to be refused without it. With
# an action of this name that succeeded, such an approval would be a complete one. So a fixture holds no action of
# this name, of any category and in any stage.
RELEASE_GATE_ACTION = "EvaluationGate"
# What a stage declares besides its actions: the conditions for entering it, for its success and for its failure,
# and `blockers`, which the pipeline service keeps for a later use. The rules of a condition can invoke a function
# or run commands, and what a stage declares for its failure can roll it back or try it again. A fixture holds none.
STAGE_CONDITIONS = ("beforeEntry", "onSuccess", "onFailure", "blockers")
# Of what type that action is, and the setting of it that holds its environment variables as a JSON text.
RECEIPT_MARKER_TYPE = {"category": "Build", "owner": "AWS", "provider": "CodeBuild"}
ENVIRONMENT_SETTING = "EnvironmentVariables"
APPROVAL_TOKEN_PLACEHOLDER = "<approval token>"
PIPELINE_NAME = re.compile(r"[A-Za-z0-9.@_-]{1,100}", re.ASCII)
EXECUTION_ID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", re.ASCII)
# An execution that is still on its way, and the answers that say an execution cannot be stopped
# because it has ended, is being stopped already, or is not there.
EXECUTION_RUNNING = ("InProgress", "Stopping")
NOT_TO_STOP = frozenset({"PipelineExecutionNotStoppableException", "DuplicatedStopRequestException", "PipelineExecutionNotFoundException"})
# The pipeline service takes a reason of at most 200 characters for a stop.
STOP_REASON_LIMIT = 200
# For how long after a start whose answer never came an execution is taken for that start's. The
# pipeline service's clock and this machine's need not agree to the second, and a start that was
# sent is carried out within moments.
UNANSWERED_START_SECONDS = 300


def _run_order(action: dict[str, Any]) -> int:
    """Where an action stands in its stage. One that names no place stands first, as the pipeline service has it."""
    order = action.get("runOrder")
    return order if isinstance(order, int) and not isinstance(order, bool) else 1


def _why_not_the_marker(stage: dict[str, Any], action: dict[str, Any]) -> str | None:
    """Why an action is not the receipt marker a fixture may hold. None when it is that action."""
    if action.get("name") != RELEASE_CANARY_ACTION:
        return f"it is not named {RELEASE_CANARY_ACTION}"
    kind = action.get("actionTypeId") or {}
    if {key: kind.get(key) for key in RECEIPT_MARKER_TYPE} != RECEIPT_MARKER_TYPE:
        return "it is not an AWS CodeBuild action of the category Build"
    settings = action.get("configuration")
    if not isinstance(settings, dict) or settings.get("ProjectName") != RELEASE_FIXTURE_ABSENT_PROJECT:
        return f"its build project is not {RELEASE_FIXTURE_ABSENT_PROJECT}, the one that nothing creates"
    if action.get("roleArn"):
        return "it names a role of its own, and a fixture's action runs as the pipeline's role"
    if stage.get("name") != RELEASE_APPROVAL_STAGE:
        return f"it does not stand in the stage {RELEASE_APPROVAL_STAGE}"
    approvals = [
        other
        for other in stage.get("actions", [])
        if (other.get("actionTypeId") or {}).get("category") == "Approval" and other.get("name") in RELEASE_APPROVAL_ACTIONS
    ]
    if not approvals or any(_run_order(other) >= _run_order(action) for other in approvals):
        return "it is not placed after the production approval of its stage, so an execution would reach it without an approval"
    return None


def receipt_marker(declaration: dict[str, Any], name: str | None = None) -> dict[str, Any] | None:
    """The receipt marker of a fixture pipeline, as it is declared. None when the fixture holds none.

    Refuses a declaration that holds anything else besides sources and
    manual approvals: an action of another category, of another name or
    of another build project, the marker in another stage or not after
    the production approval, one with a role of its own, and a second
    one. `name` is the pipeline's name for the refusal.
    """
    others = [
        (stage, action)
        for stage in declaration.get("stages", [])
        for action in stage.get("actions", [])
        if (action.get("actionTypeId") or {}).get("category") not in FIXTURE_CATEGORIES
    ]
    if not others:
        return None
    if len(others) == 1:
        stage, action = others[0]
        why = _why_not_the_marker(stage, action)
        if why is None:
            return action
        why = f"{stage.get('name')}/{action.get('name')} is not it: {why}"
    else:
        why = f"this pipeline holds {len(others)} actions that are neither a source nor a manual approval"
    categories = sorted({str((action.get("actionTypeId") or {}).get("category")) for _stage, action in others})
    raise Refused(
        f"refusing to touch the pipeline {name or declaration.get('name')}: it carries the tag and holds actions of the categories "
        f"{', '.join(categories)}. A fixture holds a source and manual approvals, and nothing an approval would release. Besides those it "
        f"may hold one action, the receipt marker {RELEASE_APPROVAL_STAGE}/{RELEASE_CANARY_ACTION}, and {why}"
    )


def names_the_receipt_variable(marker: dict[str, Any]) -> bool:
    """Whether a marker action is handed the execution's id in the variable the portal looks for.

    Read as the portal reads it: the setting is a JSON text of a list of
    objects that each have a name, and one of them has that name. A
    setting of any other shape names nothing here: the portal cannot
    tell from it what the pipeline is.
    """
    setting = (marker.get("configuration") or {}).get(ENVIRONMENT_SETTING)
    try:
        variables = json.loads(setting) if isinstance(setting, str) else None
    except (ValueError, RecursionError):
        return False
    if not isinstance(variables, list) or not all(isinstance(entry, dict) and isinstance(entry.get("name"), str) for entry in variables):
        return False
    return any(entry["name"] == RELEASE_RECEIPT_VARIABLE for entry in variables)


def require_fixture_pipeline(codepipeline: Any, name: str) -> dict[str, Any]:
    """Refuse a pipeline that is not a fixture for the release approval checks. Its declaration when it is one.

    Every step that starts or stops an execution, or answers a step in the
    pipeline, asks first. A decision that is sent through the portal does
    not ask: there the portal chooses the pipeline, by the agent's cell,
    and what ties the request to the fixture is the execution it names,
    one that the run saw waiting in the fixture. A fixture carries the
    tag, holds no action but sources and manual approvals (so that an
    approval releases nothing), and does not run its executions in
    parallel: for such a pipeline the pipeline service hands out no
    approval token where the portal reads it.

    Two more things are refused, because of what they would let an
    execution of the fixture do. An action named `EvaluationGate`, of
    any category and in any stage: the portal finds the run of a
    pipeline's evaluation gate by that name alone, so with such an
    action an approval that the live module sends to be refused could be
    taken. And a stage that declares `beforeEntry`, `onSuccess`,
    `onFailure` or `blockers`: the rules of a condition can invoke a
    function or run commands, so the stage would run more than its
    actions.

    One action more is taken, and only as it is described here: the
    receipt marker (`receipt_marker`). It stands in the stage of the
    production approval and after that approval, is named
    `CanaryDeploy`, is an AWS CodeBuild action of the category Build,
    runs as the pipeline's own role, and names the build project
    `agenticai-portal-release-fixture-absent`. Another name, another
    project, another stage, a place before the approval or beside it, a
    second such action, and an action of any other category are refused
    as before.

    Why that action is inert. It names a build project that nothing
    creates, so there is no build for it to start. A fixture is made
    with a role that holds Amazon S3 permissions on its own bucket and
    no AWS CodeBuild permission, so the action fails before a build
    starts even if it is reached. And an execution reaches it only
    after its production approval was approved: with the marker in
    place the live module has no production approval taken, by any
    path, and ends with a rejection. Of this, the declaration is what
    is checked here: the name of the project, the kind of the action,
    its role and its place. That no project of that name exists, and
    what the pipeline's role may do, is not asked of AWS here.
    """
    if not isinstance(name, str) or not PIPELINE_NAME.fullmatch(name):
        raise Refused(f"{name!r} is not the name of a pipeline")
    try:
        found = codepipeline.get_pipeline(name=name)
    except Exception as error:  # noqa: BLE001
        if error_code(error) == "PipelineNotFoundException":
            raise Refused(f"the pipeline {name} does not exist in this account and Region") from error
        raise
    tagged = codepipeline.list_tags_for_resource(resourceArn=found["metadata"]["pipelineArn"]).get("tags", [])
    if {tag.get("key"): tag.get("value") for tag in tagged}.get(RELEASE_FIXTURE_TAG[0]) != RELEASE_FIXTURE_TAG[1]:
        raise Refused(
            f"refusing to touch the pipeline {name}: it is not tagged {RELEASE_FIXTURE_TAG[0]}={RELEASE_FIXTURE_TAG[1]}. "
            "Point this module at a fixture pipeline, never at one that releases an agent."
        )
    declaration = found["pipeline"]
    # Refused unless every action is a source or a manual approval, or the one receipt marker.
    receipt_marker(declaration, name)
    for stage in declaration.get("stages", []):
        if any(action.get("name") == RELEASE_GATE_ACTION for action in stage.get("actions", [])):
            raise Refused(
                f"refusing to touch the pipeline {name}: its stage {stage.get('name')} holds an action named {RELEASE_GATE_ACTION}. The portal "
                "finds the run of an evaluation gate by that name alone, in any stage and whatever the action is. Once such an action has succeeded "
                "in an execution, the portal takes an approval without the statement that the evidence was reviewed, so an approval that is sent to "
                "be refused would be a complete approval. Give the action another name"
            )
        declared = [member for member in STAGE_CONDITIONS if stage.get(member)]
        if declared:
            raise Refused(
                f"refusing to touch the pipeline {name}: its stage {stage.get('name')} declares {', '.join(declared)}. What a stage declares there "
                "runs when the stage is entered, succeeds or fails: rules, which can invoke a function or run commands, and a rollback or another "
                "attempt of the stage. A fixture runs nothing but its actions"
            )
    if declaration.get("executionMode") == "PARALLEL":
        raise Refused(f"the pipeline {name} runs its executions in parallel: the pipeline service hands out no approval token for it in its state")
    return declaration


def approval_of(codepipeline: Any, name: str, stage: str, action: str) -> dict[str, Any] | None:
    """What the pipeline service says of one approval action now, or None when the pipeline's state holds no such action.

    `status` is None for an action that has run in no execution yet,
    `InProgress` while it waits for a decision, `Succeeded` when it was
    approved, `Failed` when it was rejected or its time ran out, and
    `Abandoned` when its execution was stopped. `execution_id` is the
    execution the action's stage holds, `summary` what was said with the
    decision, and `last_updated_by` the ARN of who decided. `changed_at`
    comes with the decision: the state holds no time for an approval that
    still waits (measured on 2026-11-30; `approval_began` reads it).
    `action_execution_id` names this run of the action, which is no token
    and answers nothing.

    `token` is the approval token of an action that waits. Whoever holds it
    and may call the pipeline service can decide the approval, so it is
    withheld from everything this file prints. It is handed on so that a
    check can show that no answer of the portal holds it.
    """
    state = codepipeline.get_pipeline_state(name=name)
    for stage_state in state.get("stageStates", []):
        if stage_state.get("stageName") != stage:
            continue
        for action_state in stage_state.get("actionStates", []):
            if action_state.get("actionName") != action:
                continue
            latest = action_state.get("latestExecution") or {}
            withhold(latest.get("token"), APPROVAL_TOKEN_PLACEHOLDER)
            return {
                "status": latest.get("status"),
                "execution_id": (stage_state.get("latestExecution") or {}).get("pipelineExecutionId"),
                "token": latest.get("token"),
                "summary": latest.get("summary"),
                "last_updated_by": latest.get("lastUpdatedBy"),
                "changed_at": latest.get("lastStatusChange"),
                "action_execution_id": latest.get("actionExecutionId"),
            }
    return None


def approval_began(codepipeline: Any, name: str, stage: str, action: str, execution_id: str, action_execution_id: str | None = None) -> dict[str, Any]:
    """When an approval began to wait, as the pipeline service itself lists it: the start of its action execution.

    The action executions of `execution_id` are listed (one request, read
    only) and those of the approval action are kept. The one that counts is
    the one that is in progress. Returned:

    - `started`: its `startTime` as time.time counts, or None when the list
      holds no run of the approval that is in progress, holds more than one,
      or the run names no time;
    - `runs_in_progress`: how many runs of the approval the list holds that
      are in progress (one, for an approval that waits);
    - `named_by_the_state`: whether `action_execution_id`, which is what the
      pipeline's state names for the approval (`approval_of`), is the id of
      that run. None when either of the two is not known.

    The portal takes `waiting_since` from the run the state names, so the
    last of these says whether the two answers of the service agree.
    """
    listed = codepipeline.list_action_executions(pipelineName=name, filter={"pipelineExecutionId": execution_id})
    runs = [
        run
        for run in listed.get("actionExecutionDetails") or []
        if (run.get("stageName"), run.get("actionName")) == (stage, action)
        and run.get("pipelineExecutionId") in (None, execution_id)
        and run.get("status") == "InProgress"
    ]
    run = runs[0] if len(runs) == 1 else {}
    started = run.get("startTime")
    listed_id = run.get("actionExecutionId")
    return {
        "started": started.timestamp() if hasattr(started, "timestamp") else None,
        "runs_in_progress": len(runs),
        "named_by_the_state": (listed_id == action_execution_id) if listed_id and action_execution_id else None,
    }


def source_of(codepipeline: Any, name: str) -> dict[str, Any] | None:
    """What the pipeline service says of a pipeline's source action now, or None when its state holds none.

    `status` is `InProgress`, `Succeeded` or `Failed`, `execution_id` the
    execution the source stage holds, and `message` what the action says
    when it failed: an execution that ended there never reaches an
    approval, and this is the one place that says why.
    """
    stages = codepipeline.get_pipeline_state(name=name).get("stageStates", [])
    if not stages or not stages[0].get("actionStates"):
        return None
    latest = stages[0]["actionStates"][0].get("latestExecution") or {}
    return {
        "status": latest.get("status"),
        "execution_id": (stages[0].get("latestExecution") or {}).get("pipelineExecutionId"),
        "message": (latest.get("errorDetails") or {}).get("message"),
    }


def waiting_approval(codepipeline: Any, name: str, stage: str, action: str, execution_id: str | None = None) -> dict[str, Any] | None:
    """The approval action when it waits for a decision (of `execution_id`, when one is named), else None."""
    found = approval_of(codepipeline, name, stage, action)
    if found is None or found["status"] != "InProgress" or not found["token"]:
        return None
    return found if execution_id in (None, found["execution_id"]) else None


def approvals_that_wait(codepipeline: Any, name: str) -> list[dict[str, Any]]:
    """Every approval of a pipeline that waits now, by the names its state gives and in the state's order.

    The state of a pipeline does not say of which category an action is.
    What marks an approval that waits is that its latest run is in
    progress and holds a token: the pipeline service issues one for an
    open approval request and for no other action. Nothing here is
    looked up by a name, so this says where a pipeline is paused
    whatever its stages and actions are called.

    Each entry holds `stage` and `action` and what `approval_of` gives
    for an approval that waits. The tokens are withheld from everything
    this file prints, as there.
    """
    found = []
    for stage_state in codepipeline.get_pipeline_state(name=name).get("stageStates", []):
        for action_state in stage_state.get("actionStates", []):
            latest = action_state.get("latestExecution") or {}
            if latest.get("status") != "InProgress" or not latest.get("token"):
                continue
            withhold(latest["token"], APPROVAL_TOKEN_PLACEHOLDER)
            found.append(
                {
                    "stage": stage_state.get("stageName"),
                    "action": action_state.get("actionName"),
                    "status": "InProgress",
                    "execution_id": (stage_state.get("latestExecution") or {}).get("pipelineExecutionId"),
                    "token": latest["token"],
                    "summary": latest.get("summary"),
                    "last_updated_by": latest.get("lastUpdatedBy"),
                    "changed_at": latest.get("lastStatusChange"),
                    "action_execution_id": latest.get("actionExecutionId"),
                }
            )
    return found


def start_execution(codepipeline: Any, name: str, request_token: str) -> str:
    """Start one execution of a fixture pipeline. Its id.

    `request_token` makes the start idempotent: asked again with the same
    one, the pipeline service starts nothing new, so a start whose answer
    was lost can be repeated.
    """
    require_fixture_pipeline(codepipeline, name)
    return codepipeline.start_pipeline_execution(name=name, clientRequestToken=request_token)["pipelineExecutionId"]


def execution_status(codepipeline: Any, name: str, execution_id: str) -> str:
    return codepipeline.get_pipeline_execution(pipelineName=name, pipelineExecutionId=execution_id)["pipelineExecution"]["status"]


def _started_at(summary: dict[str, Any]) -> float:
    started = summary.get("startTime")
    return started.timestamp() if hasattr(started, "timestamp") else float("-inf")


def newest_start(codepipeline: Any, name: str) -> float | None:
    """When the newest execution of a pipeline started (as time.time counts), or None when it has had none.

    A run that is about to start executions asks first: what started before
    is not the run's, and is told from the run's own by this moment.
    """
    listed = codepipeline.list_pipeline_executions(pipelineName=name, maxResults=100).get("pipelineExecutionSummaries", [])
    starts = [_started_at(summary) for summary in listed]
    return max(starts) if starts and max(starts) > float("-inf") else None


def running_executions(
    codepipeline: Any, name: str, execution_ids: Iterable[str] = (), since: float | None = None, until: float | None = None
) -> list[str]:
    """The executions of a pipeline that are still on their way and are named, or started between `since` and `until` (time.time).

    With `since` alone, everything that started at or after it. With
    `until` as well, nothing that started later: an execution somebody
    started afterwards is not among them. The pipeline's 100 most recent
    executions are looked at. A fixture has never more than a few that are
    not ended.
    """
    wanted = set(execution_ids)
    listed = codepipeline.list_pipeline_executions(pipelineName=name, maxResults=100).get("pipelineExecutionSummaries", [])

    def in_the_window(summary: dict[str, Any]) -> bool:
        return since is not None and since <= _started_at(summary) and (until is None or _started_at(summary) <= until)

    return [
        summary["pipelineExecutionId"]
        for summary in listed
        if summary.get("status") in EXECUTION_RUNNING and (summary["pipelineExecutionId"] in wanted or in_the_window(summary))
    ]


def unanswered_window(since: float | None, asked: int, answered: int, asked_at: float | None) -> tuple[float | None, float | None]:
    """From when to when an execution is taken for a run's by its start alone: (since, until), or (None, None).

    A run knows the id of every execution whose start was answered, and
    stops those by id. Only when it asked for more starts than were answered
    can an execution of its own be on its way under an id it never learned.
    That one began about when the last start was asked, so the window ends
    `UNANSWERED_START_SECONDS` after that moment: what a person starts by
    hand later is not the run's.
    """
    if since is None or asked <= answered:
        return None, None
    return since, (asked_at + UNANSWERED_START_SECONDS) if asked_at is not None else None


def stop_executions(
    codepipeline: Any,
    name: str,
    execution_ids: Iterable[str] = (),
    since: float | None = None,
    reason: str = "",
    timeout: float = 180,
    until: float | None = None,
    reason_by_start: str = "",
) -> list[str]:
    """Stop the executions of a fixture pipeline that a run started and that are still on their way. The ones that were stopped.

    The executions that are named, and those that started between `since`
    and `until` (see `running_executions`). One that is found by its start
    alone is stopped with `reason_by_start`, where one is given, so that
    the pipeline's history says how it was taken for the run's.
    An execution that waits at an approval is abandoned: nothing follows the
    approval in a fixture but, at most, the receipt marker, which an execution
    that is abandoned never reaches, so nothing is left half done. One that has ended
    by itself is left as it ended. Raises when one of them is still on its
    way after `timeout` seconds, so that the caller tries again.
    """
    require_fixture_pipeline(codepipeline, name)
    execution_ids = list(execution_ids)
    stopped = []
    for execution_id in running_executions(codepipeline, name, execution_ids, since, until):
        said = reason or "Stopped by the live validation run that started it."
        if execution_id not in execution_ids and reason_by_start:
            said = reason_by_start
        try:
            codepipeline.stop_pipeline_execution(pipelineName=name, pipelineExecutionId=execution_id, abandon=True, reason=said[:STOP_REASON_LIMIT])
        except Exception as error:  # noqa: BLE001
            if error_code(error) not in NOT_TO_STOP:
                raise
            continue
        stopped.append(execution_id)
    ended = wait_until(lambda: not running_executions(codepipeline, name, execution_ids, since, until), timeout=timeout, every=5)
    if not ended:
        left = running_executions(codepipeline, name, execution_ids, since, until)
        raise RuntimeError(f"executions of the pipeline {name} are still on their way: {left}")
    return stopped


# --- change proposals: what a run made and left waiting ---------------------------------------

# A proposal that waits for a decision, as the portal's read names its status.
PROPOSAL_WAITING = "proposed"
# The two partitions of the portal's audit table that hold a Workstream's proposals, by the
# function that writes each (apps/agent-factory-portal/api/portal_api/aws/audit.py:
# `proposal_requests_key` and `proposals_key`). The two-person rule rests on them: IAM holds the
# proposer function to the first and the change approver function to the second.
PROPOSAL_PARTITIONS = {"proposer": "PROPOSAL-REQUESTS#{tenant_id}/{agent_id}", "change approver": "PROPOSALS#{tenant_id}/{agent_id}"}
# A partition of the same table that neither of them may write: the release decisions of a Workstream.
RELEASE_PARTITION = "RELEASE#{tenant_id}/{agent_id}"
# A tenant or an agent id of a Workstream, as the portal's configuration holds them.
WORKSTREAM_PART = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,127}", re.ASCII)
PROPOSAL_ACTIONS = ("withdraw", "reject")


def waiting_proposals(api: str, token: Token, tenant_id: str, agent_id: str, marker: str) -> list[dict[str, Any]]:
    """The proposals of one Workstream that wait for a decision and whose reason names a run's marker.

    As the person of `token` is shown them: a person who does not read the
    Workstream's tenant is shown none, and nobody is shown any where the
    deployment does not take proposals. A proposal that names no marker of a
    run is somebody's own, and is never among them.
    """
    if not RUN_MARKER.fullmatch(marker):
        raise Refused(f"{marker!r} is not the marker of a run")
    if not all(isinstance(part, str) and WORKSTREAM_PART.fullmatch(part) for part in (tenant_id, agent_id)):
        raise Refused("a Workstream is named by its tenant and its agent id")
    status, listed = api_call(api, "GET", f"/proposals?tenant_id={tenant_id}&agent_id={agent_id}&status={PROPOSAL_WAITING}", token, tries=3)
    if status == 404:
        # The read's answer in a deployment that does not take proposals: none can wait there.
        return []
    if status != 200 or not isinstance(listed, list):
        raise RuntimeError(f"the list of proposals was answered {status}")
    return [
        item
        for item in listed
        if isinstance(item, dict)
        and item.get("status") == PROPOSAL_WAITING
        and (item.get("tenant_id"), item.get("agent_id")) == (tenant_id, agent_id)
        and marker in str(item.get("reason") or "")
    ]


def settle_proposals(api: str, token: Token, tenant_id: str, agent_id: str, marker: str, action: str) -> list[str]:
    """Settle the proposals of a run that still wait, as the person of `token`. The ids that were settled.

    `action` is `withdraw`, which takes back the ones that person made, or
    `reject`, which decides the ones somebody else made. Nothing is removed:
    a Workstream's history is never shortened. A proposal that was settled
    in the meantime is left as it is. Raises when the portal refuses, so
    that the caller tries again.
    """
    if action not in PROPOSAL_ACTIONS:
        raise Refused(f"a proposal is settled by one of {', '.join(PROPOSAL_ACTIONS)}, not by {action!r}")
    settled = []
    for item in waiting_proposals(api, token, tenant_id, agent_id, marker):
        if bool(item.get("proposed_by_me")) is not (action == "withdraw"):
            continue
        said = f"Left waiting by the live validation run {marker}, and settled when the run ended."
        status, answer = api_call(api, "POST", f"/proposals/{item['proposal_id']}/{action}", token, {"reason": said})
        if status == 200:
            settled.append(item["proposal_id"])
        elif status != 409:
            # 409: settled by somebody else since the list was read. Anything else is for the caller to try again.
            raise RuntimeError(f"the request to {action} a proposal of this run was answered {status}")
    return settled
