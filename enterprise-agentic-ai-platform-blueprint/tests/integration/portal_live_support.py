# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0
"""Shared pieces of the opt-in live modules for the Agent Factory Portal.

Not a test module: pytest does not collect it. The live modules load it by
path (the suite runs with `--import-mode=importlib`, which puts no test
directory on `sys.path`). Nothing here imports an AWS SDK at import time, so
the modules still collect on a machine without one.

What is here is what the operations, scale and federated modules all need:
calling the portal's API, local personas of the portal's own user pool whose
tokens are renewed during a long run, the guard on the validation Runtime's
tag, finding the portal stack's resources by logical id, telling the person
at the terminal what a long step is doing, and writing a run's figures to a
report file.
"""
from __future__ import annotations

import base64
import json
import os
import re
import secrets
import string
import sys
import tempfile
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from pathlib import Path
from typing import Any

SAFETY_TAG = ("portal-containment-test", "allowed")
CONTAINMENT_SID = "AgenticAIPortalContainment"
BLUEPRINT = Path(__file__).resolve().parents[2]
API_SOURCE = BLUEPRINT / "apps" / "agent-factory-portal" / "api"
# The portal's gateway refuses a request whose caller header is not the subject of its token.
CALLER_HEADER = "X-Portal-Caller"
USER_AGENT = "agent-factory-portal-live-tests"
# A 12-digit account id, as it stands in an ARN, a queue address or a generated name. Twelve
# digits that end an identifier of the form 8-4-4-4-12 are part of that identifier and are kept:
# a report must hold a group id exactly as the token carried it.
_ACCOUNT_ID = re.compile(r"(?<![0-9A-Za-z])(?<![0-9A-Fa-f]{4}-)\d{12}(?![0-9A-Za-z])")
# A token is renewed when it has less than this left. An ID token of the portal lasts an hour and
# a step of these modules can run for longer.
RENEW_WITHIN_SECONDS = 300
Token = str | Callable[[], str] | None


def required(name: str) -> str:
    value = os.environ.get(name, "")
    if not value:
        raise RuntimeError(f"live mode: {name} is required")
    return value


def opted_in(name: str) -> bool:
    """A disruptive step runs only when its own variable is set to 1."""
    return os.environ.get(name) == "1"


def scrub(value: Any) -> Any:
    """The same value with every 12-digit account id replaced, so that a report can be quoted."""
    if isinstance(value, str):
        return _ACCOUNT_ID.sub("<account>", value)
    if isinstance(value, dict):
        return {scrub(key): scrub(item) for key, item in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [scrub(item) for item in value]
    return value


def write_report(name: str, document: dict[str, Any]) -> Path:
    """Write a run's figures as JSON under PORTAL_LIVE_REPORT_DIR (default: the temporary directory)."""
    directory = Path(os.environ.get("PORTAL_LIVE_REPORT_DIR") or tempfile.gettempdir())
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"portal-live-{name}-{time.strftime('%Y%m%dT%H%M%SZ', time.gmtime())}.json"
    path.write_text(json.dumps(scrub(document), indent=2, sort_keys=True, default=str))
    print(f"report written: {path}")
    return path


def announce(config: Any, text: str) -> None:
    """Say something to the person at the terminal now, although pytest is capturing output.

    A step of these modules can wait for more than an hour. What it is about
    to change, how to undo it by hand and how far it has come must be read
    while it runs, not when it ends.
    """
    capture = config.pluginmanager.getplugin("capturemanager") if config is not None else None
    line = f"[portal live {time.strftime('%H:%M:%S')}] {text}"
    if capture is None:
        print(line, flush=True)
        return
    with capture.global_and_fixture_disabled():
        print(line, flush=True)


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
    """The subject the portal knows a caller by: `sub` of an Amazon Cognito token, `oid` of a Microsoft Entra ID one."""
    try:
        claims = claims_of(token)
    except (ValueError, IndexError):
        return None
    subject = claims.get("sub") or claims.get("oid")
    return subject if isinstance(subject, str) and subject else None


def seconds_left(token: str) -> float:
    return float(claims_of(token).get("exp", 0)) - time.time()


def resolve(token: Token) -> str | None:
    """A token that is handed over as a function is asked for at each call, so that it is never a stale one."""
    return token() if callable(token) else token


# --- the portal's API --------------------------------------------------------------------

_TRY_AGAIN = (500, 502, 503, 504)


def api_call(api: str, method: str, path: str, token: Token = None, body: dict | None = None, timeout: int = 40, tries: int = 1):
    """One request to the portal's API: (status, body). `tries` above 1 is for reads only.

    A read that could not be sent, or that the gateway answered with a
    server error, is tried again after a pause. A write is sent once: whether
    it was applied is then for the caller to find out.
    """
    bearer = resolve(token)
    data = json.dumps(body).encode() if body is not None else None
    for attempt in range(1, max(1, tries) + 1):
        request = urllib.request.Request(f"{api}{path}", method=method, data=data)
        request.add_header("User-Agent", USER_AGENT)
        if bearer:
            request.add_header("Authorization", f"Bearer {bearer}")
            subject = subject_of(bearer)
            if subject:
                request.add_header(CALLER_HEADER, subject)
        if data is not None:
            request.add_header("Content-Type", "application/json")
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                raw = response.read()
                return response.status, json.loads(raw) if raw else None
        except urllib.error.HTTPError as error:
            raw = error.read()
            if error.code in _TRY_AGAIN and attempt < tries:
                time.sleep(5 * attempt)
                continue
            try:
                return error.code, json.loads(raw)
            except ValueError:
                return error.code, raw.decode("utf-8", "replace")
        except (urllib.error.URLError, TimeoutError, ConnectionError):
            if attempt >= tries:
                raise
            time.sleep(5 * attempt)
    raise AssertionError("unreachable")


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
        """Poll the view until the sweep has left its event or `deadline` (time.monotonic) has passed."""
        while True:
            event = self.sweep_event(token, request_id, number)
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


class LocalPersonas:
    """Users of the portal's user pool whose names carry the run's marker. Removes exactly those."""

    def __init__(self, idp: Any, pool: str, client: str, marker: str) -> None:
        self.idp, self.pool, self.client, self.marker = idp, pool, client, marker
        self.created: list[str] = []
        self.results: dict[str, dict[str, str]] = {}

    def add(self, persona: str, group: str | None) -> dict[str, str]:
        email = f"{self.marker}-{persona}@example.com"
        secret = password()
        self.idp.admin_create_user(
            UserPoolId=self.pool,
            Username=email,
            MessageAction="SUPPRESS",
            UserAttributes=[{"Name": "email", "Value": email}, {"Name": "email_verified", "Value": "true"}],
        )
        self.created.append(email)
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

    def remove(self, keep: tuple[str, ...] = ()) -> None:
        for email in self.created:
            if email not in keep:
                self.idp.admin_delete_user(UserPoolId=self.pool, Username=email)


# --- the validation Runtime, seen from its own account -----------------------------------


def runtime_parts(arn: str) -> tuple[str, str, str]:
    """(Region, account, Runtime id) of a Runtime ARN."""
    parts = arn.split(":")
    if len(parts) != 6 or parts[2] != "bedrock-agentcore" or not parts[5].startswith("runtime/"):
        raise RuntimeError(f"live mode: {arn!r} is not an AgentCore Runtime ARN")
    return parts[3], parts[4], parts[5].split("/", 1)[1]


def require_validation_runtime(control: Any, arn: str) -> None:
    """Refuse a Runtime that does not carry the tag. Every step that blocks or loads a Runtime asks first."""
    tags = control.list_tags_for_resource(resourceArn=arn).get("tags", {})
    if tags.get(SAFETY_TAG[0]) != SAFETY_TAG[1]:
        raise RuntimeError(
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
    print(f"cleanup: the release through the portal did not lift the block ({status} {body}); removing the statement")
    remove_containment_statement(control, arn)
    return "statement removed"


def error_code(error: BaseException) -> str:
    return str((getattr(error, "response", None) or {}).get("Error", {}).get("Code") or type(error).__name__)


def error_text(error: BaseException) -> str:
    """The error's code and what the service said, for a report."""
    said = (getattr(error, "response", None) or {}).get("Error", {}).get("Message")
    return f"{error_code(error)}: {said}" if said else error_code(error)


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


def stack_outputs(cloudformation: Any, stack: str) -> dict[str, str]:
    described = cloudformation.describe_stacks(StackName=stack)["Stacks"][0]
    return {o["OutputKey"]: o["OutputValue"] for o in described.get("Outputs", [])}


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
