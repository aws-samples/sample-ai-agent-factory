# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0
"""Tests for how the live modules call the portal's API. No AWS call, no credentials, no deployed portal.

Not a live module: it needs no opt-in and runs anywhere. The portal is a
stand-in written in this file, served on the loopback address: it answers as
the API's gateway and functions answer a client, in two forms.

  behind the distribution   the profile read (`GET /users/me`) asks for a token
                            and hands the person a caller key; every other route
                            asks for the token and that key in `X-Portal-Caller`.
                            No key: 401 from the gateway. Another key: 403 from
                            the gateway. Both before any function is asked.
  reached directly          a token is all a route asks for, and the profile
                            holds no key (an API from before the edge path).

What is proven: every request of every live module goes through one helper
(`portal_live_support.api_request`); the helper reads the profile once for a
person, sends the key it was handed and never the token's subject; it sends
no such header where no key is handed out, so the modules run against either
form; a key the gateway refuses is read again once; the helper stays below
the firewall's limits; and no key is ever handed to a module or printed.

Every refusal has its positive twin: a deployment that hands out keys and one
that does not, a person with a role and one without, a refusal of the gateway
and a refusal of the API, a read that is tried again and a write that is not.
"""
from __future__ import annotations

import ast
import base64
import contextlib
import hashlib
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import time
import types
import uuid
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
CELL = "222222222222"
RUNTIME_ARN = f"arn:aws:bedrock-agentcore:eu-west-1:{CELL}:runtime/agenticai_portal_validation_x-AbCdEf1234"


def _load(name: str, alias: str | None = None):
    spec = importlib.util.spec_from_file_location(alias or name, HERE / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[alias or name] = module
    spec.loader.exec_module(module)
    return module


support = _load("portal_live_support")


@pytest.fixture(autouse=True, scope="session")
def _require_live_aws():
    """These tests make no AWS call: the session guard of the live tests in conftest.py does not apply to them."""


@pytest.fixture(autouse=True)
def nobody_is_known(monkeypatch):
    """Each test starts with no key held and every pace full, and with the paces' settings as they are by default."""
    for name in ("PORTAL_LIVE_PERSON_REQUESTS_PER_MINUTE", "PORTAL_LIVE_ADDRESS_REQUESTS_PER_MINUTE"):
        monkeypatch.delenv(name, raising=False)
    support.forget_callers()
    yield
    support.forget_callers()


class Clock:
    """Time as a counter: a pause passes at once, and is on record."""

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


# --- the stand-in portal --------------------------------------------------------------------

stand_in_module = _load("portal_live_stand_in")
StandIn = stand_in_module.StandIn
_token = stand_in_module.token_for
UNAUTHORIZED, FORBIDDEN, NO_ROLE = stand_in_module.UNAUTHORIZED, stand_in_module.FORBIDDEN, stand_in_module.NO_ROLE
# A registration as the stand-in's API accepts one.
REGISTRATION = {
    "tenant_id": "ws1",
    "agent_id": "a",
    "environment": "nonprod",
    "owner_group": "live-validation",
    "business_purpose": "Live validation.",
    "risk_class": "limited",
    "data_classification": "internal",
    "cost_centre": "validation",
}


@pytest.fixture
def portal():
    """The portal behind its distribution, deployed with governed actions."""
    stand_in = StandIn(edge=True, governed=True)
    yield stand_in
    stand_in.close()


@pytest.fixture
def direct():
    """The API reached directly, as before the edge path: no key is handed out and none is asked for."""
    stand_in = StandIn(edge=False, governed=True)
    yield stand_in
    stand_in.close()


def _caller_headers(stand_in: StandIn, path: str | None = None) -> list[str | None]:
    return [r.headers.get("x-portal-caller") for r in stand_in.asked(path)]


# --- the caller key ---------------------------------------------------------------------------


def test_a_request_carries_the_key_the_profile_read_handed_out(portal):
    token = portal.person("person-1")
    status, body = support.api_call(portal.api, "GET", "/agents", token)
    assert status == 200 and body == [{"id": "agent-1", "tenant_id": "ws1"}], (status, body)
    profile, read = portal.asked()
    # The profile is read first, with the token alone: it is the read that hands out the key.
    assert (profile.method, profile.path) == ("GET", "/users/me") and "x-portal-caller" not in profile.headers
    assert profile.headers["authorization"] == f"Bearer {token}"
    assert (read.path, read.headers["x-portal-caller"]) == ("/agents", portal.key("person-1"))
    # A write carries it as a read does.
    status, body = support.api_call(portal.api, "POST", "/agents/agent-1/containment/contain", token, {"reason": "x"})
    assert status == 200 and body["changed"] is True, (status, body)
    assert _caller_headers(portal, "/agents/agent-1/containment/contain") == [portal.key("person-1")]


def test_the_token_subject_is_in_no_header_of_any_request(portal, direct):
    for stand_in in (portal, direct):
        token = stand_in.person("3f2a7c1e-subject-of-the-token")
        for method, path, body in (("GET", "/users/me", None), ("GET", "/agents", None), ("POST", "/registrations", REGISTRATION)):
            assert support.api_call(stand_in.api, method, path, token, body)[0] in (200, 201)
        for request in stand_in.asked():
            named = [name for name, value in request.headers.items() if name != "authorization" and "3f2a7c1e" in value]
            assert not named, (request.path, named)


def test_the_profile_is_read_once_for_a_person_and_not_for_each_request_or_each_renewed_token(portal):
    token = portal.person("person-1")
    for _ in range(6):
        assert support.api_call(portal.api, "GET", "/agents", token)[0] == 200
    # A token that was renewed is another token of the same person.
    renewed = _token("person-1", iat=1_800_000_000)
    assert renewed != token
    assert support.api_call(portal.api, "GET", "/agents", renewed)[0] == 200
    # A token handed over as a function is asked for at each call, and is the same person's.
    assert support.api_call(portal.api, "GET", "/agents", lambda: renewed)[0] == 200
    assert len(portal.asked("/users/me")) == 1
    assert set(_caller_headers(portal, "/agents")) == {portal.key("person-1")}
    # Twin: another person is another profile and another key.
    other = portal.person("person-2", "security")
    assert support.api_call(portal.api, "GET", "/agents", other)[0] == 200
    assert len(portal.asked("/users/me")) == 2
    assert _caller_headers(portal, "/agents")[-1] == portal.key("person-2") != portal.key("person-1")


def test_a_modules_own_profile_read_is_the_one_read_of_that_person(portal):
    token = portal.person("person-1")
    status, me = support.api_call(portal.api, "GET", "/users/me", token)
    assert status == 200 and me["portal_role"] == "platform"
    assert support.api_call(portal.api, "GET", "/agents", token)[0] == 200
    assert len(portal.asked("/users/me")) == 1
    assert _caller_headers(portal) == [None, portal.key("person-1")]


def test_an_api_that_hands_out_no_key_is_sent_no_caller_header(direct):
    """Twin of the first test: the same calls against an API reached directly, which asks for a token alone."""
    token = direct.person("person-1")
    assert support.api_call(direct.api, "GET", "/agents", token) == (200, [{"id": "agent-1", "tenant_id": "ws1"}])
    assert support.api_call(direct.api, "POST", "/agents/agent-1/containment/contain", token, {"reason": "x"})[0] == 200
    assert support.api_call(direct.api, "GET", "/agents", token)[0] == 200
    assert _caller_headers(direct) == [None, None, None, None]
    # That it hands out none is learned once, like a key.
    assert len(direct.asked("/users/me")) == 1
    assert support.caller_key_of(direct.api, token) is None


def test_a_request_with_no_token_or_one_that_names_nobody_is_sent_as_it_is_and_no_profile_is_read(portal, direct):
    for stand_in in (portal, direct):
        assert support.api_call(stand_in.api, "GET", "/agents")[0] == 401
        assert support.api_call(stand_in.api, "GET", "/agents", "a.b.c")[0] == 401
        assert support.api_call(stand_in.api, "GET", "/agents", "not a token")[0] == 401
        assert support.api_call(stand_in.api, "GET", "/health") == (200, {"status": "ok"})
        assert not stand_in.asked("/users/me")
        assert _caller_headers(stand_in) == [None, None, None, None]


def test_a_person_with_no_role_has_no_key_and_is_refused_by_the_gateway_where_keys_are_handed_out(portal, direct):
    for stand_in, refusal in ((portal, 401), (direct, 403)):
        with_role = stand_in.person("person-1", "platform")
        nobody = stand_in.person("person-0", None)
        # The profile read itself is refused by the API, in both forms.
        assert support.api_call(stand_in.api, "GET", "/users/me", nobody) == (403, NO_ROLE[1])
        status, body = support.api_call(stand_in.api, "GET", "/agents", nobody)
        assert status == refusal == support.refusal_without_a_role(stand_in.api, with_role), (status, body)
        # Behind the distribution the refusal is the gateway's: no key was sent, because none was handed out.
        assert _caller_headers(stand_in, "/agents") == [None]
        assert support.caller_key_of(stand_in.api, nobody) is None
        # Asked once for that token, however often it is used.
        before = len(stand_in.asked("/users/me"))
        assert support.api_call(stand_in.api, "GET", "/agents", nobody)[0] == refusal
        assert len(stand_in.asked("/users/me")) == before


def test_a_refusal_is_kept_for_the_token_and_not_for_the_person(portal):
    """A person who is given a role signs in again: the new token is asked for a profile, and gets a key."""
    nobody = portal.person("person-9", None)
    assert support.api_call(portal.api, "GET", "/agents", nobody)[0] == 401
    promoted = portal.person("person-9", "developer", iat=1_800_000_100)
    assert support.api_call(portal.api, "GET", "/agents", promoted)[0] == 200
    assert _caller_headers(portal, "/agents") == [None, portal.key("person-9")]


def test_a_key_the_gateway_refuses_is_read_again_once_and_the_request_repeated_once(portal):
    token = portal.person("person-1")
    assert support.api_call(portal.api, "GET", "/agents", token)[0] == 200
    held = portal.key("person-1")
    # The origin secret is rotated until the key that is held is no longer accepted.
    portal.generation = b"generation-4-of-the-origin-secret"
    status, body = support.api_call(portal.api, "POST", "/agents/agent-1/containment/contain", token, {"reason": "x"})
    assert status == 200 and body["changed"] is True, (status, body)
    assert [(r.method, r.path) for r in portal.asked()[2:]] == [
        ("POST", "/agents/agent-1/containment/contain"),
        ("GET", "/users/me"),
        ("POST", "/agents/agent-1/containment/contain"),
    ]
    assert _caller_headers(portal, "/agents/agent-1/containment/contain") == [held, portal.key("person-1")]
    # The new key is the one that is held from then on.
    assert support.api_call(portal.api, "GET", "/agents", token)[0] == 200
    assert len(portal.asked("/users/me")) == 2


def test_a_refusal_of_the_api_itself_is_not_repeated_and_the_profile_is_not_read_again(portal):
    """Twin: a 403 with the API's own sentence is an answer, not a retired key."""
    developer = portal.person("person-3", "developer")
    status, body = support.api_call(portal.api, "POST", "/agents/agent-1/containment/contain", developer, {"reason": "x"})
    assert status == 403 and "CON-01-N" in body["detail"]
    assert len(portal.asked("/agents/agent-1/containment/contain")) == 1 and len(portal.asked("/users/me")) == 1
    assert not support.is_gateway_forbidden(status, json.dumps(body).encode())
    assert support.is_gateway_forbidden(403, b'{"message":"Forbidden"}')
    assert not support.is_gateway_forbidden(401, b'{"message":"Forbidden"}')
    assert not support.is_gateway_forbidden(403, b"<html>blocked</html>")


def test_a_key_that_is_still_refused_after_it_was_read_again_is_answered_as_refused(portal):
    """Twin: the gateway refuses the person's own key (the stand-in is told to). One more profile read, no repeat."""
    token = portal.person("person-1")
    assert support.api_call(portal.api, "GET", "/agents", token)[0] == 200
    portal.script[("GET", "/agents")] = [FORBIDDEN]
    assert support.api_call(portal.api, "GET", "/agents", token) == FORBIDDEN
    assert len(portal.asked("/agents")) == 2 and len(portal.asked("/users/me")) == 2


def test_a_profile_read_that_is_not_served_is_the_answer_and_the_request_is_not_sent(portal, clock):
    token = portal.person("person-1")
    unavailable = (503, {"message": "Service Unavailable"})
    portal.script[("GET", "/users/me")] = [unavailable] * 3
    status, body = support.api_call(portal.api, "POST", "/agents/agent-1/containment/contain", token, {"reason": "x"})
    assert (status, body) == unavailable
    # Whether a key is needed was not learned, so the write was not sent without one.
    assert not portal.asked("/agents/agent-1/containment/contain") and len(portal.asked("/users/me")) == 3
    with pytest.raises(RuntimeError, match="the profile read answered 503"):
        portal.script[("GET", "/users/me")] = [unavailable] * 3
        support.caller_key_of(portal.api, token)
    # Nothing of it is kept: the next request reads the profile, and is sent.
    assert support.api_call(portal.api, "POST", "/agents/agent-1/containment/contain", token, {"reason": "x"})[0] == 200
    assert _caller_headers(portal, "/agents/agent-1/containment/contain") == [portal.key("person-1")]


def test_a_read_is_tried_again_after_a_server_error_and_a_write_is_sent_once(portal, clock):
    token = portal.person("person-1")
    assert support.api_call(portal.api, "GET", "/agents", token)[0] == 200
    portal.script[("GET", "/agents")] = [(503, {"message": "Service Unavailable"}), (502, "bad gateway")]
    assert support.api_call(portal.api, "GET", "/agents", token, tries=4)[0] == 200
    assert clock.slept == [5.0, 10.0]
    # Twin: a write is sent once, whatever it is answered.
    portal.script[("POST", "/registrations")] = [(503, {"message": "Service Unavailable"})]
    assert support.api_call(portal.api, "POST", "/registrations", token, REGISTRATION)[0] == 503
    assert len(portal.asked("/registrations")) == 1
    # And a read that is asked for once is asked for once.
    portal.script[("GET", "/agents")] = [(500, {"message": "Internal Server Error"})]
    assert support.api_call(portal.api, "GET", "/agents", token)[0] == 500


def test_too_many_requests_is_waited_out_as_the_answer_says_for_a_read_and_is_the_answer_of_a_write(portal, clock, capsys):
    token = portal.person("person-1")
    limited = (429, {"detail": "Too many requests. Wait a minute and try again."}, {"retry-after": "60"})
    assert support.api_call(portal.api, "GET", "/agents", token)[0] == 200
    portal.script[("GET", "/agents")] = [limited]
    assert support.api_call(portal.api, "GET", "/agents", token, tries=2)[0] == 200
    assert clock.slept == [60.0]
    portal.script[("POST", "/registrations")] = [limited]
    status, body = support.api_call(portal.api, "POST", "/registrations", token, REGISTRATION)
    assert status == 429 and body == limited[1]
    assert len(portal.asked("/registrations")) == 1
    # It is said once, with what to do about it.
    said = capsys.readouterr().out
    assert said.count("the portal answered 429") == 1 and "PORTAL_LIVE_PERSON_REQUESTS_PER_MINUTE" in said
    # What an answer asks for is honoured within a limit, and a pause without one grows.
    assert support._pause_before(1, (429, {"retry-after": "3600"}, b"")) == support.RETRY_AFTER_LIMIT_SECONDS
    assert support._pause_before(2, (429, {}, b"")) == 10.0 == support._pause_before(2, (503, {"retry-after": "60"}, b""))


def test_an_answer_that_points_elsewhere_is_returned_as_it_is_and_nothing_is_sent_on(portal):
    elsewhere = StandIn()
    try:
        token = portal.person("person-1")
        portal.script[("GET", "/agents")] = [(302, {"message": "moved"}, {"location": f"{elsewhere.api}/agents"})]
        status, headers, _ = support.api_request(portal.api, "GET", "/agents", token)
        assert status == 302 and headers["location"].startswith(elsewhere.url)
        assert not elsewhere.seen, "a token and a caller key were sent on to another address"
    finally:
        elsewhere.close()


def test_the_raw_answer_has_its_headers_by_lower_case_name_and_its_body_as_it_was_sent(portal):
    token = portal.person("person-1")
    status, headers, raw = support.api_request(portal.api, "GET", "/agents/export?format=csv", token)
    assert status == 200 and raw == b"agent_id,name\r\nagent-1,one\r\n"
    assert headers["content-type"] == "text/csv" and "attachment" in headers["content-disposition"]
    assert portal.asked("/agents/export")[0].query == "format=csv"
    # A header a module asks for is sent besides, and the refusal of a route keeps its headers.
    status, headers, _ = support.api_request(portal.api, "GET", "/fleet/summary", token, headers={"Origin": "https://portal.example"})
    assert status == 200 and headers["access-control-allow-origin"] == "https://portal.example"
    assert portal.asked("/fleet/summary")[0].headers["origin"] == "https://portal.example"
    readonly = portal.person("person-4", "readonly")
    status, headers, _ = support.api_request(portal.api, "GET", "/observability/metrics?scope=platform", readonly)
    assert status == 403 and headers["x-portal-read-scope"] == "fleet"
    assert support.decoded(b"") is None and support.decoded(b"not json") == "not json" and support.decoded(b'{"a": 1}') == {"a": 1}


# --- a key is a credential: no module is handed one, and none is printed ----------------------


def test_a_module_is_handed_the_profile_without_the_key_and_nothing_that_is_printed_holds_one(portal, capsys, tmp_path, monkeypatch):
    token = portal.person("person-1")
    key = portal.key("person-1")
    status, me = support.api_call(portal.api, "GET", "/users/me", token)
    assert status == 200 and me["caller_key"] == support.CALLER_KEY_PLACEHOLDER and me["oid"] == "person-1"
    status, _, raw = support.api_request(portal.api, "GET", "/users/me", token)
    assert key.encode() not in raw and json.loads(raw)["caller_key"] == support.CALLER_KEY_PLACEHOLDER
    # The one way to the value, for a check that must send or compare it.
    assert support.caller_key_of(portal.api, token) == key and support.is_caller_key(key) and len(key) == 43
    assert support.redact(f"X-Portal-Caller: {key}") == f"X-Portal-Caller: {support.CALLER_KEY_PLACEHOLDER}"
    assert support.scrub({"headers": {"x-portal-caller": key}, "tried": [key]}) == {
        "headers": {"x-portal-caller": support.CALLER_KEY_PLACEHOLDER},
        "tried": [support.CALLER_KEY_PLACEHOLDER],
    }
    support.tell(f"sent {key}")
    monkeypatch.setenv("PORTAL_LIVE_REPORT_DIR", str(tmp_path))
    written = support.write_report("probe", {"caller": key}).read_text()
    assert key not in capsys.readouterr().out and key not in written and support.CALLER_KEY_PLACEHOLDER in written
    # Twin: what is not a key that was handed out is left as it is, whatever its form.
    guess = "A" * 43
    assert support.is_caller_key(guess) and support.redact(f"guessed {guess}") == f"guessed {guess}"
    assert not support.is_caller_key(key + "x") and not support.is_caller_key(key[:-1] + "=") and not support.is_caller_key(None)
    # Twin: where no key is handed out the profile is handed over as it is.
    direct = StandIn(edge=False)
    try:
        assert support.api_call(direct.api, "GET", "/users/me", direct.person("person-1"))[1]["caller_key"] is None
    finally:
        direct.close()


def test_a_key_one_copy_of_the_helper_was_handed_is_replaced_by_every_other_copy(portal):
    """Each live module loads the helper by path and has a copy of its own; conftest.py redacts with whichever it finds."""
    token = portal.person("person-7")
    kept = sys.modules["portal_live_support"]
    try:
        other = _load("portal_live_support", f"portal_live_support_copy_{uuid.uuid4().hex[:6]}")
        assert other is not support
        assert other.api_call(portal.api, "GET", "/agents", token)[0] == 200
        assert support.redact(f"sent {portal.key('person-7')}") == f"sent {support.CALLER_KEY_PLACEHOLDER}"
        # The copies also share what they know of a person, and the pace of this machine.
        assert support.api_call(portal.api, "GET", "/agents", token)[0] == 200
        assert len(portal.asked("/users/me")) == 1
    finally:
        sys.modules["portal_live_support"] = kept


_PROBE = '''
import importlib.util
from pathlib import Path

import pytest

# Loaded as a live module loads it, and not registered: conftest.py then loads a copy of its own.
_SPEC = importlib.util.spec_from_file_location("probe_support", Path(__file__).with_name("portal_live_support.py"))
support = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(support)
KEY = "{key}"


@pytest.fixture(autouse=True, scope="session")
def _require_live_aws():
    """No AWS here."""


def test_that_fails_with_a_key_in_its_locals_and_its_message():
    support._keep("https://portal.example/api/v1", "person-1", KEY)
    sent = {{"X-Portal-Caller": KEY}}
    print("captured:", sent)
    assert sent == {{}}, (403, sent)
'''


def test_what_pytest_shows_of_a_live_module_holds_no_caller_key(tmp_path):
    for name in ("conftest.py", "portal_live_support.py"):
        shutil.copy(HERE / name, tmp_path / name)
    key = base64.urlsafe_b64encode(hashlib.sha256(b"a key of this test").digest()).rstrip(b"=").decode()
    (tmp_path / "test_agent_factory_portal_probe.py").write_text(_PROBE.format(key=key))
    # Twin: a module that is not one of the portal's live modules is shown as pytest shows it.
    (tmp_path / "test_other_probe.py").write_text(_PROBE.format(key=key))

    def run(module: str) -> str:
        environment = {k: v for k, v in os.environ.items() if not k.startswith("PORTAL_")}
        ended = subprocess.run(
            [sys.executable, "-m", "pytest", "-p", "no:cacheprovider", "-rA", "-vv", "--tb=long", "--showlocals", module],
            cwd=tmp_path, capture_output=True, text=True, env=environment, timeout=120,
        )
        assert "1 failed" in ended.stdout, ended.stdout + ended.stderr
        return ended.stdout + ended.stderr

    shown = run("test_agent_factory_portal_probe.py")
    assert key not in shown and shown.count(support.CALLER_KEY_PLACEHOLDER) >= 3, shown
    assert key in run("test_other_probe.py")


# --- the pace: a live module is never what the firewall limits ----------------------------------

FIREWALL_PERSON_LIMIT, FIREWALL_ADDRESS_LIMIT = 300, 900


def _most_in_a_minute(times: list[float]) -> int:
    """The largest number of the given moments that fall into any 60 seconds."""
    times = sorted(times)
    most, first = 0, 0
    for last, at in enumerate(times):
        while at - times[first] >= 60.0:
            first += 1
        most = max(most, last - first + 1)
    return most


@pytest.fixture
def wire(monkeypatch, clock):
    """Every request answered at once by a stand-in function, with the moment it was sent on record."""
    sent: list[types.SimpleNamespace] = []

    def answered(url, method="GET", headers=None, data=None, timeout=40):
        headers = {name.lower(): value for name, value in (headers or {}).items()}
        sent.append(types.SimpleNamespace(at=time.monotonic(), url=url, key=headers.get("x-portal-caller")))
        if url.endswith("/users/me"):
            subject = support.subject_of(headers["authorization"].removeprefix("Bearer "))
            key = base64.urlsafe_b64encode(hashlib.sha256(subject.encode()).digest()).rstrip(b"=").decode()
            return 200, {}, json.dumps({"caller_key": key}).encode()
        return 200, {}, b"[]"

    monkeypatch.setattr(support, "raw_request", answered)
    return sent


API = "https://portal.example/api/v1"


def test_no_minute_holds_more_requests_of_a_person_than_the_helper_paces_and_that_is_below_the_firewalls_limit(wire, clock):
    token = _token("person-1")
    for _ in range(900):
        assert support.api_call(API, "GET", "/agents", token)[0] == 200
    most = _most_in_a_minute([request.at for request in wire if request.key])
    assert most <= support.PERSON_REQUESTS_PER_MINUTE + support.PERSON_BURST < FIREWALL_PERSON_LIMIT, most
    # It is a pace, not a stop: the requests were all sent, in about the time the pace gives them.
    assert len([request for request in wire if request.key]) == 900
    assert 880 * 60 / support.PERSON_REQUESTS_PER_MINUTE <= sum(clock.slept) <= 900 * 60 / support.PERSON_REQUESTS_PER_MINUTE


def test_no_minute_holds_more_requests_from_this_machine_than_the_address_pace_whoever_they_are_from(wire, clock):
    tokens = [_token(f"person-{number}") for number in range(6)]
    for _ in range(300):
        for token in tokens:
            assert support.api_call(API, "GET", "/agents", token)[0] == 200
    assert len(wire) == 1806
    assert _most_in_a_minute([request.at for request in wire]) <= support.ADDRESS_REQUESTS_PER_MINUTE + support.ADDRESS_BURST < FIREWALL_ADDRESS_LIMIT
    for key in {request.key for request in wire if request.key}:
        assert _most_in_a_minute([request.at for request in wire if request.key == key]) <= support.PERSON_REQUESTS_PER_MINUTE + support.PERSON_BURST
    # Requests that carry no key (no token, the profile read) count for the address as well.
    before = len(clock.slept)
    for _ in range(200):
        support.api_call(API, "GET", "/health")
    assert len(clock.slept) > before


def test_a_handful_of_requests_waits_for_nothing_and_a_pace_can_be_set_or_switched_off(wire, clock, monkeypatch):
    token = _token("person-1")
    for _ in range(support.PERSON_BURST):
        support.api_call(API, "GET", "/agents", token)
    assert clock.slept == []
    # A deployment whose firewall allows a person less: the pace follows the setting.
    support.forget_callers()
    del wire[:]
    monkeypatch.setenv("PORTAL_LIVE_PERSON_REQUESTS_PER_MINUTE", "30")
    for _ in range(200):
        support.api_call(API, "GET", "/agents", token)
    assert _most_in_a_minute([request.at for request in wire if request.key]) <= 30 + support.PERSON_BURST
    # Switched off, nothing waits.
    support.forget_callers()
    del clock.slept[:]
    monkeypatch.setenv("PORTAL_LIVE_PERSON_REQUESTS_PER_MINUTE", "0")
    monkeypatch.setenv("PORTAL_LIVE_ADDRESS_REQUESTS_PER_MINUTE", "0")
    for _ in range(500):
        support.api_call(API, "GET", "/agents", token)
    assert clock.slept == []
    monkeypatch.setenv("PORTAL_LIVE_PERSON_REQUESTS_PER_MINUTE", "fast")
    with pytest.raises(RuntimeError, match="PORTAL_LIVE_PERSON_REQUESTS_PER_MINUTE must be a number"):
        support.api_call(API, "GET", "/agents", token)


def test_a_request_that_is_sent_as_given_is_neither_paced_nor_given_a_key(portal, clock):
    """`raw_request` is for what a well-behaved client would not send: it adds nothing and waits for nothing."""
    token = portal.person("person-1")
    for _ in range(60):
        status, _, raw = support.raw_request(f"{portal.api}/agents", headers={"Authorization": f"Bearer {token}"})
        assert status == 401 and json.loads(raw) == UNAUTHORIZED[1]
    assert clock.slept == [] and not portal.asked("/users/me")
    assert set(_caller_headers(portal, "/agents")) == {None}
    status, _, _ = support.raw_request(f"{portal.api}/agents", headers={"Authorization": f"Bearer {token}", "X-Portal-Caller": "A" * 43})
    assert status == 403
    status, _, raw = support.raw_request(
        f"{portal.api}/registrations",
        "POST",
        {"Authorization": f"Bearer {token}", "X-Portal-Caller": portal.key("person-1"), "Content-Type": "application/json"},
        json.dumps(REGISTRATION).encode(),
    )
    assert status == 201 and json.loads(portal.asked("/registrations")[0].body) == REGISTRATION


# --- every older live module goes through the one helper --------------------------------------

# What each module needs in its environment to be loaded, beside what all of them need.
OLDER_MODULES = {
    "test_agent_factory_portal": {},
    "test_agent_factory_portal_actions": {"PORTAL_ACTIONS": "1", "PORTAL_ACTIONS_TENANT": "ws1"},
    "test_agent_factory_portal_inventory": {},
    "test_agent_factory_portal_containment": {"PORTAL_CONTAINMENT": "1", "PORTAL_CONTAINMENT_RUNTIME_ARN": RUNTIME_ARN},
    "test_agent_factory_portal_lifecycle": {"PORTAL_LIFECYCLE": "1", "PORTAL_ACTIONS_TENANT": "ws1"},
    "test_agent_factory_portal_read_scope": {
        "PORTAL_READ_SCOPE_LIVE": "1",
        "PORTAL_READ_SCOPE_DEVELOPER_TENANTS": "ws1",
        "PORTAL_READ_SCOPE_READONLY_TENANTS": "ws2",
    },
}


def _stand_in_for_missing(name: str, made: list[str], **attributes) -> None:
    """A module of the sign-in that this Python may not have. The older modules import it; these tests sign nobody in."""
    try:
        importlib.import_module(name)
    except ImportError:
        parent, _, child = name.rpartition(".")
        module = types.ModuleType(name)
        module.__dict__.update(attributes)
        sys.modules[name] = module
        made.append(name)
        if parent:
            _stand_in_for_missing(parent, made)
            setattr(sys.modules[parent], child, module)


@contextlib.contextmanager
def _loaded(name: str, stand_in: StandIn, **more: str):
    """One of the live modules, loaded as pytest loads it, with its settings pointing at a stand-in portal."""
    pytest.importorskip("boto3")
    made: list[str] = []
    _stand_in_for_missing("pyotp", made)
    _stand_in_for_missing("pycognito.aws_srp", made, AWSSRP=object)
    settings = {
        "PORTAL_API_BASE_URL": stand_in.api,
        "PORTAL_URL": stand_in.url,
        "PORTAL_REGION": "eu-west-1",
        "PORTAL_USER_POOL_ID": "eu-west-1_Example01",
        "PORTAL_CLIENT_ID": "client",
        "PORTAL_EXPECTED_CELLS": "[]",
        "PORTAL_EXPECTED_TOOL_IDS": "tool-echo",
        "PORTAL_READER_EXTERNAL_ID": "external-id",
        **OLDER_MODULES.get(name, {}),
        **more,
    }
    before = {key: value for key, value in os.environ.items() if key.startswith("PORTAL_")}
    kept = sys.modules.get("portal_live_support")
    for key in before:
        del os.environ[key]
    os.environ.update(settings)
    alias = f"loaded_{name}_{uuid.uuid4().hex[:6]}"
    try:
        yield _load(name, alias)
    finally:
        sys.modules.pop(alias, None)
        for stand_in_module in made:  # no stand-in is left for a module that is loaded later
            sys.modules.pop(stand_in_module, None)
        if kept is not None:
            sys.modules["portal_live_support"] = kept
        for key in settings:
            os.environ.pop(key, None)
        os.environ.update(before)


def _ask(module, token: str) -> list[int]:
    """One read, and one request of every other kind the module's own helpers send. The statuses.

    What a helper hands back beside the status (headers by lower-case name,
    the body as bytes) is looked at only for a request that was served.
    """
    name = module.__name__.split("_", 1)[1].rsplit("_", 1)[0]
    if name == "test_agent_factory_portal":
        return [module._request("GET", "/agents", token=token)[0]]
    if name == "test_agent_factory_portal_inventory":
        status, headers, raw = module._raw("/agents/export", token)
        if status == 200:
            assert headers["content-type"] == "text/csv" and raw.startswith(b"agent_id")
        return [status, module._get("/agents", token)[0]]
    if name in ("test_agent_factory_portal_actions", "test_agent_factory_portal_containment"):
        return [module._call("GET", "/agents", token)[0], module._call("POST", "/registrations", token, REGISTRATION)[0]]
    if name == "test_agent_factory_portal_lifecycle":
        status, headers, raw = module._raw("GET", "/agents", token)
        if status == 200:
            assert headers["x-portal-read-scope"] == "fleet" and json.loads(raw)
        return [status, module._call("POST", "/registrations", token, REGISTRATION)[0]]
    assert name == "test_agent_factory_portal_read_scope", name
    status, headers, _ = module._raw("GET", "/fleet/summary", token, origin="https://portal.example")
    if status == 200:
        assert headers["access-control-allow-origin"] == "https://portal.example"
    return [status, module._get("/agents", token)[0], module._call("POST", "/registrations", token, REGISTRATION)[0]]


@pytest.mark.parametrize("name", sorted(OLDER_MODULES))
def test_an_older_live_module_sends_the_key_it_was_handed_on_every_request(name, portal):
    token = portal.person("person-1")
    with _loaded(name, portal) as module:
        statuses = _ask(module, token)
    assert set(statuses) <= {200, 201}, statuses
    requests = [request for request in portal.asked() if request.path != "/users/me"]
    assert len(requests) == len(statuses)
    assert {request.headers.get("x-portal-caller") for request in requests} == {portal.key("person-1")}
    assert len(portal.asked("/users/me")) == 1
    assert all(request.headers["user-agent"] == support.USER_AGENT for request in portal.asked())


@pytest.mark.parametrize("name", sorted(OLDER_MODULES))
def test_an_older_live_module_runs_as_before_against_an_api_that_hands_out_no_key(name, direct):
    """Twin: the same requests against an API reached directly carry a token and no caller header."""
    token = direct.person("person-1")
    with _loaded(name, direct) as module:
        statuses = _ask(module, token)
    assert set(statuses) <= {200, 201}, statuses
    assert set(_caller_headers(direct)) == {None}


def test_no_live_module_sends_a_request_to_the_api_by_itself():
    """A module that built its own request to the API would send no caller key. Every one of them sends through the helper."""
    modules = sorted(HERE.glob("test_agent_factory_portal*.py"))
    assert len(modules) >= 9
    for path in modules:
        text = path.read_text()
        assert "portal_live_support.py" in text, f"{path.name} does not load the shared helper"
        for node in ast.walk(ast.parse(text)):
            if not isinstance(node, ast.Call):
                continue
            called = ast.get_source_segment(text, node.func) or ""
            if called.endswith(("urllib.request.Request", "urllib.request.urlopen", "urlopen", "build_opener")):
                # What a module asks for by itself is the web application's own files and the hosted
                # sign-in: never the API, whose address every module holds as `API`.
                target = ast.get_source_segment(text, node.args[0]) if node.args else ""
                assert not re.search(r"\bAPI\b|\bbase\b|PORTAL_API", target), f"{path.name} line {node.lineno} calls the API by itself: {target}"
                assert re.search(r"PORTAL_URL|hosted|^request$", target), f"{path.name} line {node.lineno}: {target}"


# --- the assertions that follow the deployment --------------------------------------------------


def _people(stand_in: StandIn, module, roles: dict[str, str | None]) -> dict[str, str]:
    return {persona: stand_in.person(f"subject-of-{persona}", role, email=f"{module.MARKER}-{persona}@example.com") for persona, role in roles.items()}


def test_the_first_module_holds_behind_the_distribution_and_against_an_api_reached_directly(portal, direct):
    """A person in no persona group is refused in both forms, by the gateway (401) or by the API (403)."""
    for stand_in in (portal, direct):
        with _loaded("test_agent_factory_portal", stand_in) as module:
            tokens = _people(stand_in, module, {"platform": "platform", "nogroup": None})
            module.test_liveness_needs_no_sign_in_and_returns_no_data()
            module.test_data_routes_refuse_a_missing_or_forged_token_and_accept_a_real_one(tokens)
            module.test_a_signed_in_user_in_no_persona_group_is_refused(tokens)
            for method in ("POST", "PUT", "PATCH", "DELETE"):
                module.test_only_get_exists_even_for_a_signed_in_platform_user(tokens, method)
            # The API the web application is configured with is the API under test: an absolute
            # address when it is reached directly, a path on the portal's own origin behind the distribution.
            module.test_web_application_serves_its_shell_config_and_security_headers()
    assert [r.headers.get("x-portal-caller") for r in portal.asked("/agents", "GET")][-1] is None
    # The web check asked for a proposal's page in the three ways it can be written, each as it is written here.
    asked_for = [path for path in portal.site_asked if path.startswith("/proposals/")]
    assert len(asked_for) == 3 and asked_for[0].startswith("/proposals/ws1.some-agent.20200101T000000Z-"), asked_for
    assert asked_for[1] == asked_for[0] + "/" and asked_for[2] == asked_for[0].replace(".", "%2E") and "/agents/report%2Ejson" in portal.site_asked
    # Twin: a web application that is configured with another API is not passed.
    portal.configured_api = "https://another-api.example/api/v1"
    with _loaded("test_agent_factory_portal", portal) as module:
        with pytest.raises(AssertionError):
            module.test_web_application_serves_its_shell_config_and_security_headers()
    portal.configured_api = None
    # Twin: a distribution that takes any dot in an address for a file, as it did. The page of a proposal could
    # then not be loaded again, bookmarked or opened from a link (it was answered 403).
    portal.defects = {"any dot in an address makes a file"}
    with _loaded("test_agent_factory_portal", portal) as module:
        with pytest.raises(AssertionError, match="addresses of pages that were not answered with the application") as failure:
            module.test_web_application_serves_its_shell_config_and_security_headers()
    assert "/proposals/ws1.some-agent.20200101T000000Z-" in str(failure.value) and "(403, False)" in str(failure.value)
    # Twin: a distribution that answers a file that is not there with the application. A browser that asks
    # for a script is handed a page. The check of a missing script, which was there before, says so first.
    portal.defects = {"a file that is not there is answered with a page"}
    with _loaded("test_agent_factory_portal", portal) as module:
        with pytest.raises(pytest.fail.Exception, match="DID NOT RAISE"):
            module.test_web_application_serves_its_shell_config_and_security_headers()
    assert support.web_answers(portal.url, ["/agents/report.json"]) == {"/agents/report.json": (200, True)}


PROPOSAL = "ws1.some-agent.20200101T000000Z-0123456789ab"


def test_the_stand_in_tells_a_file_from_a_page_as_the_portal_stack_deploys_it():
    """The two lines of the distribution's viewer-request function that decide it, as the stack writes them."""
    construct = HERE.parents[1] / "packages" / "agent-factory-portal" / "src" / "portal-web-construct.ts"
    source = construct.read_text()
    assert "var dot = last.lastIndexOf('.');" in source
    assert "if (dot > 0 && FILES.indexOf(last.substring(dot + 1)) !== -1) { return request; }" in source
    # `is_bundle_file` does the same: a dot that is not the first character, and after the last dot a kind of file the bundle holds.
    is_file = stand_in_module.is_bundle_file
    assert all(is_file(path) for path in ("/config.json", "/assets/index-0a1b2c3d.js", "/agents/report.json", "/a.b/c.d.css", "/favicon.svg"))
    pages = ("/", "/agents/anything", f"/proposals/{PROPOSAL}", f"/proposals/{PROPOSAL}/", "/agents/report%2Ejson", "/agents/.json", "/agents/report.JS")
    assert not any(is_file(path) for path in (*pages, "/agents/report.json/", "/agents/report.txt", "/agents/report."))


def test_a_page_whose_address_holds_dots_is_told_from_a_file_that_is_not_there(portal):
    pages, files = support.web_addresses(PROPOSAL)
    assert pages[0] == f"/proposals/{PROPOSAL}" and pages[1] == pages[0] + "/" and "." not in pages[2] and pages[2].count("%2E") == 2
    answered = support.web_answers(portal.url + "/", (*pages, *files))
    assert {page: answered[page] for page in pages} == dict.fromkeys(pages, (200, True)), answered
    assert {file: answered[file] for file in files} == dict.fromkeys(files, (403, False)), answered
    # Each path arrived as it was written: a percent sign stayed one, and no slash was added or taken away.
    assert portal.site_asked == [*pages, *files]
    # Twin: a file that is there is the file, and not the application.
    assert support.web_answers(portal.url, ["/config.json"]) == {"/config.json": (200, False)}
    assert support.published_configuration(portal.url)["apiBaseUrl"] == "/api/v1"
    # The rule as it was: any dot in the last segment made a file, and a proposal's address was asked of the bucket.
    portal.defects = {"any dot in an address makes a file"}
    before = support.web_answers(portal.url, pages)
    assert before == {pages[0]: (403, False), pages[1]: (200, True), pages[2]: (200, True), pages[3]: (200, True)}, before


def test_the_federated_module_holds_the_published_configuration_to_the_sign_in_the_deployment_has(portal):
    """The web application words its sign-in by `federatedSignIn` of config.json: there, and true, exactly with workforce sign-in."""
    pytest.importorskip("botocore")
    with _loaded("test_agent_factory_portal_federated", portal, PORTAL_FEDERATED="saml") as module:
        workforce = {"ClientName": "workforce", "SupportedIdentityProviders": [module.PROVIDER], "ExplicitAuthFlows": ["ALLOW_REFRESH_TOKEN_AUTH"]}
        workforce |= {"AllowedOAuthScopes": ["email", "openid", "profile"], "WriteAttributes": ["custom:groups", "email"]}
        report: dict = {}
        portal.published = {"federatedSignIn": True}
        module.test_the_app_client_is_the_one_for_this_mode({"client": workforce, "report": report, "portal": portal.url})
        assert report["published_configuration"] == {"federatedSignIn": True}
        # People sign in through the identity source, and the page is not told: it would word its sign-in for the user pool.
        for published in ({}, {"federatedSignIn": False}, {"federatedSignIn": "true"}):
            portal.published = published
            with pytest.raises(AssertionError, match="config.json says federatedSignIn"):
                module.test_the_app_client_is_the_one_for_this_mode({"client": workforce, "report": {}, "portal": portal.url})
    # Twin: a deployment whose user pool signs people in itself. The key is absent, and a key that is there is a defect.
    with _loaded("test_agent_factory_portal_federated", portal, PORTAL_FEDERATED="local") as module:
        own = {"ClientName": "local", "ExplicitAuthFlows": ["ALLOW_USER_SRP_AUTH", "ALLOW_REFRESH_TOKEN_AUTH"]}
        own |= {"AllowedOAuthScopes": ["openid"], "WriteAttributes": ["email"]}
        report = {}
        portal.published = {}
        module.test_the_app_client_is_the_one_for_this_mode({"client": own, "report": report, "portal": portal.url})
        assert report["published_configuration"] == {"federatedSignIn": "absent"}
        portal.published = {"federatedSignIn": True}
        with pytest.raises(AssertionError, match="the user pool signs people in itself"):
            module.test_the_app_client_is_the_one_for_this_mode({"client": own, "report": {}, "portal": portal.url})


def test_the_inventory_module_refuses_a_person_with_no_role_in_both_forms(portal, direct):
    for stand_in in (portal, direct):
        with _loaded("test_agent_factory_portal_inventory", stand_in) as module:
            tokens = _people(stand_in, module, {"security": "security", "nogroup": None})
            for path in ("/fleet/summary", "/agents/export", "/omni/observed-services"):
                module.test_the_new_reads_need_a_signed_in_persona(tokens, path)


def test_a_refusal_that_is_not_the_one_the_deployment_gives_fails_the_module(portal):
    """Twin: the expectation is exact for the deployment. Behind the distribution a 403 for such a person is a failure."""
    with _loaded("test_agent_factory_portal_inventory", portal) as module:
        tokens = _people(portal, module, {"security": "security", "nogroup": None})
        # The stand-in is told to answer as the API's function would, although no key was sent.
        portal.script[("GET", "/fleet/summary")] = [UNAUTHORIZED, UNAUTHORIZED, NO_ROLE]
        with pytest.raises(AssertionError):
            module.test_the_new_reads_need_a_signed_in_persona(tokens, "/fleet/summary")


# --- the edge module, against a portal that does what it should and against one that does not ---


class People:
    """The signed-in people of a stand-in portal, as a live module holds them."""

    def __init__(self, stand_in: StandIn, marker: str, roles: dict[str, str | None]) -> None:
        self.stand_in, self.marker, self.roles, self.renewals = stand_in, marker, roles, 0
        self.tokens = {persona: stand_in.person(f"subject-of-{persona}", role, email=f"{marker}-{persona}@example.com") for persona, role in roles.items()}

    def id_token(self, persona: str) -> str:
        return self.tokens[persona]

    def token(self, persona: str):
        return lambda: self.tokens[persona]

    def renew(self, persona: str) -> dict[str, str]:
        """Another token of the same person, as a refresh hands one out."""
        self.renewals += 1
        self.tokens[persona] = self.stand_in.person(
            f"subject-of-{persona}", self.roles[persona], email=f"{self.marker}-{persona}@example.com", renewal=self.renewals
        )
        return {"IdToken": self.tokens[persona]}


EDGE_ROLES = {"platform": "platform", "readonly": "readonly", "security": "security", "nogroup": None}
EDGE_CHECKS = (
    "test_the_profile_read_asks_for_a_token_alone_and_hands_the_person_a_key",
    "test_every_other_route_asks_for_the_persons_own_key",
    "test_a_person_in_no_persona_group_is_handed_no_key_and_reaches_no_function_but_the_profile_read",
    "test_the_apis_own_endpoint_answers_nobody_who_does_not_come_through_the_distribution",
    "test_an_answer_given_to_one_person_is_never_served_to_another",
    "test_a_body_over_8_kb_reaches_the_api_on_an_api_path_and_on_no_other",
    "test_a_registration_whose_body_is_over_8_kb_is_accepted",
)


@contextlib.contextmanager
def _edge(stand_in: StandIn, **more: str):
    """The edge module with its settings pointing at a stand-in portal, and what its fixture hands a check."""
    settings = {
        "PORTAL_EDGE": "1",
        "PORTAL_API_ORIGIN_URL": stand_in.origin_api,
        "PORTAL_ACTIONS_TENANT": "ws1",
        # The module's checks take their turns in the helper's pace. These tests are about what the
        # checks conclude, and send far less than the stand-in's firewall allows: no turn is waited for.
        "PORTAL_LIVE_PERSON_REQUESTS_PER_MINUTE": "0",
        "PORTAL_LIVE_ADDRESS_REQUESTS_PER_MINUTE": "0",
        **more,
    }
    with _loaded("test_agent_factory_portal_edge", stand_in, **settings) as module:
        yield module, {"say": lambda text: None, "personas": People(stand_in, module.MARKER, EDGE_ROLES), "report": {}}


def test_the_edge_module_passes_against_a_portal_that_does_what_the_design_says(portal):
    with _edge(portal) as (module, edge):
        for check in EDGE_CHECKS:
            getattr(module, check)(edge)
        # The draft it created is deleted again, and what it recorded holds figures and no key.
        created = edge["report"]["registration_over_8_kb"]
        assert not portal.registrations and created["bytes"] > 8192 and (created["status"], created["removed"]) == (201, 1), created
        recorded = json.dumps(edge["report"])
        assert not [persona for persona in EDGE_ROLES if portal.key(f"subject-of-{persona}") in recorded]
        assert edge["report"]["caller_key"]["another person's key"] == [403, "gateway"]
        assert edge["report"]["body_over_8_kb"] == {
            "api_path": [422, "api"],
            "roundabout_path": [403, "edge"],
            "roundabout_path_small_body": [404, "gateway"],
            "site_path": [403, "edge"],
            "site_path_small_body": [403, "edge"],
        }
        assert set(edge["report"]["profile_path_spellings"]) >= {"/users/me/", "/users/m%65"}
        # Recorded, not judged: the two spellings the distribution reads as an API path reach the
        # gateway, which has no route for them, and the third is a path of the web application.
        assert edge["report"]["api_path_spellings"] == {
            "/./api/v1/health": [404, "gateway"],
            "/x/../api/v1/health": [404, "gateway"],
            "/%61pi/v1/health": [200, "edge"],
        }
        # The renewed token of the first check was sent with the key that was handed to the token before it, and was served.
        with_a_renewed_token = [
            r
            for r in portal.asked("/observability/settings")
            if "renewal" in (stand_in_module.claims_of(r.headers.get("authorization", "").removeprefix("Bearer ")) or {})
        ]
        assert edge["personas"].renewals == 1 and with_a_renewed_token
        assert with_a_renewed_token[0].headers.get("x-portal-caller") == portal.key("subject-of-platform")
        assert edge["report"]["profile"] == {"key_characters": 43, "cache_control": "no-store", "renewed_token_is_handed_the_same_key": True}


@pytest.mark.parametrize(
    "defect, check",
    [
        ("the subject is taken for a key", "test_every_other_route_asks_for_the_persons_own_key"),
        ("any key is taken", "test_every_other_route_asks_for_the_persons_own_key"),
        ("a key in another case is taken", "test_every_other_route_asks_for_the_persons_own_key"),
        ("any key is taken", "test_a_person_in_no_persona_group_is_handed_no_key_and_reaches_no_function_but_the_profile_read"),
        ("the profile may be kept", "test_the_profile_read_asks_for_a_token_alone_and_hands_the_person_a_key"),
        ("a renewed token is handed another key", "test_the_profile_read_asks_for_a_token_alone_and_hands_the_person_a_key"),
        ("the API's own endpoint is open", "test_the_apis_own_endpoint_answers_nobody_who_does_not_come_through_the_distribution"),
        ("a client's origin header is passed on", "test_the_apis_own_endpoint_answers_nobody_who_does_not_come_through_the_distribution"),
        ("an error is kept for the next person", "test_an_answer_given_to_one_person_is_never_served_to_another"),
        ("an error is kept and not said to be", "test_an_answer_given_to_one_person_is_never_served_to_another"),
        ("a large body is blocked on an API path", "test_a_body_over_8_kb_reaches_the_api_on_an_api_path_and_on_no_other"),
        ("a large body is let through everywhere", "test_a_body_over_8_kb_reaches_the_api_on_an_api_path_and_on_no_other"),
        ("a large body is blocked on an API path", "test_a_registration_whose_body_is_over_8_kb_is_accepted"),
    ],
)
def test_a_check_of_the_edge_module_fails_against_a_portal_that_does_not_do_what_it_should(defect, check, portal):
    """Twin of the test above: each rule of the edge switched off in turn, and the check that is there for it fails."""
    assert defect in stand_in_module.DEFECTS
    portal.defects.add(defect)
    with _edge(portal) as (module, edge):
        with pytest.raises(AssertionError):
            getattr(module, check)(edge)
    assert not portal.registrations, "a check that failed left its registration behind"


def test_an_answer_is_told_by_its_body_from_the_firewall_the_gateway_the_api_and_the_edge():
    """The floods are counted by who answered. The firewall's 429 and the gateway's are not the same answer."""
    limited = json.dumps(stand_in_module.LIMITED).encode()
    assert support.who_answered(429, limited) == "firewall"
    assert support.who_answered(429, b'{"message":"Too Many Requests"}') == "gateway"
    assert support.who_answered(401, b'{"message":"Unauthorized"}') == "gateway" == support.who_answered(403, b'{"message": "Forbidden"}')
    assert support.who_answered(404, b'{"message":"Not Found"}') == "gateway"
    # The API's own answers: a refusal with its sentence, and whatever it serves.
    assert support.who_answered(403, b'{"detail":"CON-01-N"}') == "api" == support.who_answered(422, b'{"detail":[{"msg":"Field required"}]}')
    assert support.who_answered(200, b'{"status":"ok"}') == "api" == support.who_answered(200, b"[]") == support.who_answered(200, b"")
    assert support.who_answered(200, b'{"message":"a field of an answer"}') == "api"
    # The same sentence with another status is not the firewall's limit, and a page is nobody's JSON.
    assert support.who_answered(403, limited) == "api"
    assert support.who_answered(403, stand_in_module.BLOCK_PAGE) == "edge" == support.who_answered(502, b"") == support.who_answered(403, b"Request blocked")


def test_requests_sent_at_a_rate_are_each_sent_at_their_moment_and_one_that_cannot_be_sent_is_a_figure():
    sent = []

    def send(number: int):
        sent.append(time.monotonic())
        if number == 3:
            raise ConnectionError("away")
        return 200

    started = time.monotonic()
    outcomes = support.at_a_rate(send, 40, 0.5)
    assert [outcome for _, outcome in outcomes] == [200, 200, 200, "ConnectionError"] + [200] * 16
    assert [round(due * 40) for due, _ in outcomes] == list(range(20))
    # At the rate, not as fast as possible: the last one is due after about half a second.
    assert 0.4 <= max(sent) - started <= 2.0, max(sent) - started


def test_the_edge_module_refuses_settings_that_do_not_name_a_portal_behind_its_distribution(portal, direct):
    # The API's own endpoint given as the API under test.
    with pytest.raises(RuntimeError, match="name the same host"):
        with _edge(portal, PORTAL_API_BASE_URL=portal.origin_api):
            pass
    # An API that is not on the portal's own address.
    with pytest.raises(RuntimeError, match="not served through the distribution"):
        with _edge(portal, PORTAL_URL="https://portal.example"):
            pass
    with pytest.raises(RuntimeError, match="PORTAL_API_ORIGIN_URL is required"):
        with _edge(portal, PORTAL_API_ORIGIN_URL=""):
            pass
    # Twin: without the opt-in the module is skipped, whatever else is set.
    with pytest.raises(pytest.skip.Exception):
        with _edge(portal, PORTAL_EDGE="0"):
            pass


def test_the_firewalls_sentence_and_the_header_names_are_the_ones_the_portal_stack_deploys():
    """The live modules tell the firewall's answer by its sentence. It is read here from the construct that deploys it."""
    package = HERE.parents[1] / "packages" / "agent-factory-portal" / "src"
    firewall = (package / "portal-edge-web-acl-construct.ts").read_text()
    assert f'PORTAL_RATE_LIMITED_BODY = \'{{"detail":"{support.FIREWALL_LIMITED_DETAIL}"}}\'' in firewall
    assert stand_in_module.LIMITED == {"detail": support.FIREWALL_LIMITED_DETAIL}
    assert f'PORTAL_ORIGIN_VERIFY_HEADER = "{support.ORIGIN_HEADER}"' in (package / "portal-origin-secret-construct.ts").read_text()
    api = (package / "portal-api-construct.ts").read_text()
    assert f'PORTAL_CALLER_HEADER = "{support.CALLER_HEADER.lower()}"' in api
    assert f'PORTAL_SESSION_ROUTE_KEY = "GET /api/v1{support.PROFILE_PATH}"' in api
    # The limits the helper paces itself below.
    assert "PORTAL_API_CALLER_RATE_LIMIT = 300" in firewall and "PORTAL_API_SOURCE_RATE_LIMIT = 900" in firewall
    assert support.PERSON_REQUESTS_PER_MINUTE + support.PERSON_BURST < FIREWALL_PERSON_LIMIT == 300
    assert support.ADDRESS_REQUESTS_PER_MINUTE + support.ADDRESS_BURST < FIREWALL_ADDRESS_LIMIT == 900
    # What the API itself calls the header, the profile's field and the form of a key.
    identity = HERE.parents[1] / "apps" / "agent-factory-portal" / "api" / "portal_api" / "identity"
    assert 'CALLER_HEADER = "x-portal-caller"' in (identity / "verify.py").read_text()
    assert '_SHAPE = re.compile(r"[A-Za-z0-9_-]{43}", re.ASCII)' in (identity / "caller_key.py").read_text()
    assert "caller_key=issued_caller_key(request)" in (identity.parent / "routes" / "users.py").read_text()



def test_the_federated_module_expects_the_profile_to_list_the_groups_that_were_sent_and_not_the_user_pools_own(portal, monkeypatch):
    """Amazon Cognito puts every federated user into a group of its own making. The profile listed it with the person's groups."""
    pytest.importorskip("botocore")
    pool = "eu-west-1_Example01"
    sent = ["9067e4f8-0001-4abc-8def-000000000001", "9067e4f8-0002-4abc-8def-000000000002"]
    with _loaded("test_agent_factory_portal_federated", portal, PORTAL_FEDERATED="saml") as module:
        automatic = f"{pool}_{module.PROVIDER}"
        claims = {"custom:groups": f"[{', '.join(sent)}]", "cognito:groups": [automatic]}
        tokens = {name: _token(f"subject-of-{name}", **claims) for name in module.EXPECTED_ROLE}
        people = {token: name for name, token in tokens.items()}
        listed: list[str] = []

        def me(token):
            if token is None:
                return 401, {"message": "Unauthorized"}
            role = module.EXPECTED_ROLE[people[token]]
            return 200, {"portal_role": role, "can_contain": role == "security", "identity_provider": "cognito", "groups": list(listed)}

        monkeypatch.setattr(module, "_me", me)
        monkeypatch.setattr(module, "_tokens", lambda federated, name: {"id_token": tokens[name]})
        parser = types.SimpleNamespace(parse_saml_groups=lambda text: tuple(part.strip() for part in text.strip("[]").split(",")))
        monkeypatch.setattr(module.support, "product", lambda name: parser)
        refused = {"tokens": None, "ended_at_host": "sign-in", "page_text": "Application sign in error", "refused_with": "Bad input", "seconds": 2.0}
        deployment, federated = {"pool": pool, "report": {}}, {"results": {"nogroup": refused}}
        # The profile as it was: the user pool's own group stands beside the two that were sent.
        listed[:] = [*sent, automatic]
        with pytest.raises(AssertionError, match="lists 3 groups, and the user pool's own group is among them"):
            module.test_roles_follow_the_groups_and_no_group_means_no_access(deployment, federated)
        # A profile that lists one of the two.
        listed[:] = sent[:1]
        with pytest.raises(AssertionError, match="lists 1 groups, and they are not the two that were sent"):
            module.test_roles_follow_the_groups_and_no_group_means_no_access(deployment, federated)
        # Twin: the two that were sent, in whatever order, and nothing else.
        listed[:] = sent[::-1]
        module.test_roles_follow_the_groups_and_no_group_means_no_access(deployment, federated)
        assert deployment["report"]["the_user_pools_own_group"] == {"in_the_token": True, "in_the_profile": False}
        assert deployment["report"]["roles"]["nogroup"] == {"signed_in": False, **{key: refused[key] for key in refused if key != "tokens"}}
