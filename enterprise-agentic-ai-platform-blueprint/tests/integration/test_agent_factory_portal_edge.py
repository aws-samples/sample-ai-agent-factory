# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0
"""Live checks of the edge in front of the Agent Factory Portal's API.

The API is served through the portal's distribution, behind the
distribution's firewall. The API's gateway asks an authorizer before any
route, and the authorizer accepts a request only when it came through the
distribution, carries a good token and, on every route but the profile
read, carries the caller key the profile read handed to that person. The
firewall counts a person's requests on that key. This module proves on a
deployed portal that each of those holds, as a client meets it.

Every refusal has its positive twin in the same run:

  through the distribution
    a route other than the profile read
      with no caller key                   -> 401, the gateway   with the person's own key -> 200
      with a key nobody was handed         -> 403, the gateway
      with another person's key            -> 403, the gateway
      with the token's subject as the key  -> 403, the gateway
      with the own key in another case,
        cut short or one character longer  -> 403, the gateway
    the profile read with no token         -> 401                with a token and no key -> 200, and a
                                                                 key of 43 characters
    a person in no persona group           -> profile read 403 by the API, every other route 401 by
                                              the gateway: such a person is handed no key
  at the API's own endpoint
    with no origin header                  -> 401                the same request through the
    with an origin header that is not                            distribution -> 200
      the origin secret                    -> 403
  the same path asked by two people in turn: each gets their own answer (403 and 200), ten times
  a body over 8 KB
    on an API path                         -> reaches the API
    on the same path written /./api/...    -> does not reach it

and, opt-in (PORTAL_EDGE_FLOOD=1), because each makes the firewall act:

    one person sends 1,200 reads in two
      minutes                                  -> limited by the firewall   a second person who reads
                                                                            once a second -> 200 every time
    400 requests in a minute that carry a key
      nobody was handed                        -> none is served            the person who reads beside
                                                                            them -> 200 every time
    600 requests at the API's own endpoint,
      at 100 a second, each with another
      origin header                            -> 403 every time, never     the same route through the
                                                  429                       distribution -> 200 every time

WHAT IT CHANGES. The run creates four users whose names carry a per-run
marker and deletes exactly those. With PORTAL_ACTIONS_TENANT it creates one
draft registration whose body is over 8 KB and deletes it. The opt-in checks
make the firewall limit one of the run's own users for about two minutes,
and send up to 660 requests a minute from this machine's address: below the
firewall's default limit for one address (900), so that nobody else at this
address is limited. Lower PORTAL_EDGE_FLOOD_RATE where the limits are lower.
They also send 600 requests in six seconds to the API's own endpoint, which
refuses each of them and which the firewall does not stand in front of.
Nothing is contained and nothing else is written.

The users are on record in a state file before they are created
(portal-live-recover-edge-<run>.json in the report directory). Ctrl-C, `kill`
and a closed terminal end the run with its cleanup. After `kill -9`:

    python3 tests/integration/portal_live_recover.py <state file> --execute

A registration that a killed run left is a draft whose business purpose
carries the marker `portal-live-`; delete it in the portal.

No caller key and no token is printed, asserted on in a message or written
to the report: the report holds statuses, counts and seconds.

Configuration: the variables of test_agent_factory_portal.py, plus

  PORTAL_EDGE=1                 opt in to this module
  PORTAL_API_BASE_URL           the stack's PortalApiBaseUrl output: the portal's own
                                address followed by /api/v1 (the distribution)
  PORTAL_API_ORIGIN_URL         the stack's PortalApiOriginUrl output: the API's own
                                endpoint, which must answer nobody
  PORTAL_ACTIONS_TENANT         optional: a tenant with a cell, for the registration
                                whose body is over 8 KB (the portal must be deployed
                                with governed actions)
  PORTAL_EDGE_FLOOD=1           optional: the three checks that make the firewall act
                                (about 9 minutes)
  PORTAL_EDGE_FLOOD_RATE        optional: requests a second of the person who floods
                                (default 10, for 120 seconds). It must be above the
                                firewall's limit for one person (default 300 a minute)
                                and, with one request a second beside it, below its
                                limit for one address (default 900 a minute)
  PORTAL_LIVE_REPORT_DIR        optional: where the run's figures and its state file are
                                written (default: the temporary directory)

The Platform credentials are used for the user pool only.
"""
from __future__ import annotations

import base64
import importlib.util
import json
import os
import secrets
import string
import sys
import threading
import time
import urllib.parse
import uuid
from pathlib import Path

import pytest

pytestmark = pytest.mark.integration

API = os.environ.get("PORTAL_API_BASE_URL", "").rstrip("/")
if not API or os.environ.get("PORTAL_EDGE") != "1":
    pytest.skip("PORTAL_API_BASE_URL and PORTAL_EDGE=1 are not set", allow_module_level=True)

_SPEC = importlib.util.spec_from_file_location("portal_live_support", Path(__file__).with_name("portal_live_support.py"))
support = importlib.util.module_from_spec(_SPEC)
sys.modules["portal_live_support"] = support
_SPEC.loader.exec_module(support)

REGION = support.required("PORTAL_REGION")
POOL = support.required("PORTAL_USER_POOL_ID")
CLIENT = support.required("PORTAL_CLIENT_ID")
PORTAL_URL = support.required("PORTAL_URL").rstrip("/")
ORIGIN = support.required("PORTAL_API_ORIGIN_URL").rstrip("/")
ENVIRONMENT = os.environ.get("PORTAL_ENVIRONMENT", "nonprod")
TENANT = os.environ.get("PORTAL_ACTIONS_TENANT", "")
FLOOD = support.opted_in("PORTAL_EDGE_FLOOD")
FLOOD_RATE = float(os.environ.get("PORTAL_EDGE_FLOOD_RATE", "10"))
if urllib.parse.urlsplit(API).netloc == urllib.parse.urlsplit(ORIGIN).netloc:
    raise RuntimeError(
        "live mode: PORTAL_API_BASE_URL and PORTAL_API_ORIGIN_URL name the same host. The first is the stack's "
        "PortalApiBaseUrl output (the distribution), the second its PortalApiOriginUrl output (the API's own endpoint)."
    )
if urllib.parse.urlsplit(API).netloc != urllib.parse.urlsplit(PORTAL_URL).netloc:
    raise RuntimeError("live mode: PORTAL_API_BASE_URL is not on the portal's own address (PORTAL_URL): the API is not served through the distribution")

RUN = uuid.uuid4().hex[:10]
MARKER = f"portal-live-{RUN}"
GROUPS = {"platform": "platform-engineering", "readonly": "portal-readonly", "security": "security-and-risk", "nogroup": None}
# A read every role is served, which reads nothing in any account: the cheapest request that
# goes through the gateway's authorizer and the read function.
READ = "/observability/settings"
# A read that the platform role is served and every other role is refused, by the API itself.
PLATFORM_ONLY = "/observability/metrics?scope=platform"
# The firewall's managed rules count a body over 8 KB (8,192 bytes) on every path and block it outside the API's.
OVER_8_KB = 9000
# The flood of one person: how long it lasts, and how long the second person reads before and after it.
FLOOD_SECONDS = 120
FLOOD_BEFORE_SECONDS, FLOOD_AFTER_SECONDS = 10, 20
# The firewall looks at a rate about every ten seconds and usually acts within thirty.
SETTLE_SECONDS = 30
SERVED_AGAIN_WITHIN_SECONDS = 180
# Requests with a key nobody was handed: more in a minute than the firewall allows one person.
GUESSED_REQUESTS, GUESSED_SECONDS = 400, 60
# How long a person reads once a second before and after what is sent beside them.
BESIDE_BEFORE_SECONDS, BESIDE_AFTER_SECONDS = 5, 10
# Refused requests at the API's own endpoint: 600 at 100 a second, twenty times what the liveness
# route's budget allows in a second.
REFUSED_A_SECOND, REFUSED_SECONDS = 100, 6

flood = pytest.mark.skipif(not FLOOD, reason="PORTAL_EDGE_FLOOD=1 is not set")


def _sent(token: str | None, key: str | None, origin: str | None, body) -> tuple[dict[str, str], bytes | None]:
    """The headers and the body of a request that carries exactly what is given: a value that is None is not sent."""
    headers = {}
    if token is not None:
        headers["Authorization"] = f"Bearer {token}"
    if key is not None:
        headers[support.CALLER_HEADER] = key
    if origin is not None:
        headers[support.ORIGIN_HEADER] = origin
    if body is None:
        return headers, None
    headers["Content-Type"] = "application/json"
    return headers, json.dumps(body).encode()


def _ask(base: str, path: str, token: str | None = None, key: str | None = None, origin: str | None = None, method: str = "GET", body=None):
    """One request with exactly these headers: (status, who answered, body, headers).

    Not through the helper that every other module calls the API with: this
    module sends what a well-behaved client does not. It takes its turn like
    every other request of the live modules, so that a check is never what
    the firewall limits. A key in an answer is kept out of everything that
    is printed from here on.
    """
    headers, data = _sent(token, key, origin, body)
    support.take_turn(base, key)
    status, answered, raw = support.raw_request(f"{base}{path}", method, headers, data)
    document = support.decoded(raw)
    if isinstance(document, dict):
        support.never_print(document.get("caller_key"))
    return status, support.who_answered(status, raw), document, answered


def _outcome(base: str, path: str, token: str | None = None, key: str | None = None, origin: str | None = None, method: str = "GET", body=None):
    """The same, as a figure of a flood: (status, who answered). Sent at once: a flood takes no turn."""
    headers, data = _sent(token, key, origin, body)
    status, _, raw = support.raw_request(f"{base}{path}", method, headers, data, timeout=20)
    return status, support.who_answered(status, raw)


def _a_key_nobody_was_handed() -> str:
    """43 characters of the form of a caller key, made here: a guess."""
    return base64.urlsafe_b64encode(secrets.token_bytes(32)).rstrip(b"=").decode()


def _not_the_origin_secret() -> str:
    return "".join(secrets.choice(string.ascii_letters + string.digits) for _ in range(64))


def _counted(outcomes: list[tuple[float, object]]) -> dict[str, int]:
    """How often each answer was given, as `status who`."""
    counts: dict[str, int] = {}
    for _, outcome in outcomes:
        label = " ".join(str(part) for part in outcome) if isinstance(outcome, tuple) else str(outcome)
        counts[label] = counts.get(label, 0) + 1
    return counts


@pytest.fixture(scope="module")
def edge(request, platform_session):
    """Four signed-in people, their caller keys, and the run's figures."""

    def say(text: str) -> None:
        support.announce(request.config, text)

    report: dict = {"run": MARKER, "flood": FLOOD, "checks": {}}
    with support.signed_in("edge", MARKER, API, REGION, POOL, CLIENT, platform_session, GROUPS, say) as personas:
        if support.caller_key_of(API, personas.id_token("platform")) is None:
            raise RuntimeError(
                "live mode: this API hands out no caller key. PORTAL_API_BASE_URL must be the PortalApiBaseUrl output "
                "of a portal whose API is served through its distribution."
            )
        try:
            yield {"say": say, "personas": personas, "report": report["checks"]}
        finally:
            support.write_report("edge", report)


def _person(edge, persona: str) -> tuple[str, str | None]:
    """A person's token and caller key. The key is None for a person who was handed none."""
    token = edge["personas"].id_token(persona)
    return token, support.caller_key_of(API, token)


def test_the_profile_read_asks_for_a_token_alone_and_hands_the_person_a_key(edge):
    token, held = _person(edge, "platform")
    status, who, me, headers = _ask(API, "/users/me", token)
    assert (status, who) == (200, "api"), (status, who)
    key = me.get("caller_key")
    assert support.is_caller_key(key), "the profile holds no caller key of 43 characters of the base64url alphabet"
    assert key == held, "the profile read handed out another key than the one the shared helper was handed a moment ago"
    # The answer holds a credential of the person: no cache between the function and the person may keep it.
    assert headers.get("cache-control") == "no-store", headers.get("cache-control")
    assert "hit" not in headers.get("x-cache", "").lower(), headers.get("x-cache")
    # A keyed hash of the subject: it is not the subject, and holds nothing of it.
    subject = support.subject_of(token)
    assert subject and key != subject and subject.replace("-", "")[:12] not in key
    # A caller header on this route is neither asked for nor looked at.
    for sent in (_a_key_nobody_was_handed(), "not-a-key", key):
        status, who, again, _ = _ask(API, "/users/me", token, key=sent)
        assert (status, who) == (200, "api") and again.get("caller_key") == key, (status, who)
    # Another person is handed another key.
    other_token, other_key = _person(edge, "readonly")
    assert support.is_caller_key(other_key) and other_key != key
    assert _ask(API, "/users/me", other_token)[2].get("caller_key") == other_key
    # Twins: without a token, and with something that is not one, the profile is not read.
    assert _ask(API, "/users/me")[:2] == (401, "gateway")
    assert _ask(API, "/users/me", "a.b.c")[:2] == (401, "gateway")
    # The liveness route asks for nothing.
    status, who, body, _ = _ask(API, "/health")
    assert (status, body) == (200, {"status": "ok"}), (status, who)
    edge["report"]["profile"] = {"key_characters": len(key), "cache_control": headers.get("cache-control")}
    # The key is the person's and not the token's: a renewed token is handed the same one, so
    # that a person who keeps renewing tokens is counted by the firewall as one person. Last in
    # this check, so that a renewal that fails hides nothing of what is above.
    renewed = edge["personas"].renew("platform")["IdToken"]
    assert renewed != token, "the renewal handed back the token it was asked to replace"
    status, who, again, _ = _ask(API, "/users/me", renewed)
    assert (status, who) == (200, "api") and again.get("caller_key") == key, (
        f"a renewed token of the same person was answered {status} by the {who}, or was handed another key"
    )
    assert _ask(API, READ, renewed, key)[:2] == (200, "api")
    edge["report"]["profile"]["renewed_token_is_handed_the_same_key"] = True


# What a route other than the profile read answers a request whose caller header is not the person's own key.
NOT_THE_OWN_KEY = {
    "no key": {(401, "gateway")},
    # An empty header counts as present for the gateway of an HTTP API (measured), and as missing in its documentation.
    "an empty key": {(401, "gateway"), (403, "gateway")},
    "a key nobody was handed": {(403, "gateway")},
    "another person's key": {(403, "gateway")},
    "the token's subject": {(403, "gateway")},
    "the own key in another case": {(403, "gateway")},
    "the own key and one character more": {(403, "gateway")},
    "the own key cut short": {(403, "gateway")},
}


def _with(label: str, token: str, key: str, other_key: str) -> tuple[int, str]:
    """Ask the read with the caller header one of the labels names: (status, who answered).

    The header is made here and not where the outcome is judged, so that a
    failure shows the label and never a value that is all but a key.
    """
    sent = {
        "no key": None,
        "an empty key": "",
        "a key nobody was handed": _a_key_nobody_was_handed(),
        "another person's key": other_key,
        "the token's subject": support.subject_of(token),
        "the own key in another case": key.swapcase(),
        "the own key and one character more": key + "A",
        "the own key cut short": key[:-1],
    }[label]
    return _ask(API, READ, token, key=sent)[:2]


def test_every_other_route_asks_for_the_persons_own_key(edge):
    token, key = _person(edge, "platform")
    other_token, other_key = _person(edge, "readonly")
    measured = {label: _with(label, token, key, other_key) for label in NOT_THE_OWN_KEY}
    edge["report"]["caller_key"] = {label: list(outcome) for label, outcome in measured.items()}
    for label, expected in NOT_THE_OWN_KEY.items():
        assert measured[label] in expected, (label, measured[label])
    # Twins: each person's own key, on a read and through the helper every module uses.
    assert _ask(API, READ, token, key)[:2] == (200, "api")
    assert _ask(API, READ, other_token, other_key)[:2] == (200, "api")
    assert support.api_call(API, "GET", READ, token)[0] == 200
    # One's own token with one's own key, and nothing else: the other person's token with this key is refused too.
    assert _ask(API, READ, other_token, key)[:2] == (403, "gateway")

    # The profile read is the one route that hands something out without a key. Another spelling
    # of its path is that route, or is refused: it is never another read.
    spellings = {}
    for spelling in ("/users/me?x=1", "/users/me/", "/users/m%65", "/users/me;x", "/USERS/ME", "//users/me", "/users/me/../../agents"):
        status, who, body, _ = _ask(API, spelling, token)
        profile = status == 200 and isinstance(body, dict) and "portal_role" in body and body.get("caller_key") == key
        spellings[spelling] = [status, who, "the profile" if profile else "refused" if status in (400, 401, 403, 404) else "something else"]
    edge["report"]["profile_path_spellings"] = spellings
    assert not [s for s, outcome in spellings.items() if outcome[2] == "something else"], spellings
    assert spellings["/users/me?x=1"][2] == "the profile", spellings["/users/me?x=1"]


def test_a_person_in_no_persona_group_is_handed_no_key_and_reaches_no_function_but_the_profile_read(edge):
    token, key = _person(edge, "nogroup")
    _, platform_key = _person(edge, "platform")
    assert key is None
    status, who, body, _ = _ask(API, "/users/me", token)
    assert (status, who) == (403, "api") and "caller_key" not in body, (status, who)
    # Without a key the gateway refuses every other route, and a key that is not the person's does not help.
    assert _ask(API, READ, token)[:2] == (401, "gateway")
    assert _ask(API, READ, token, _a_key_nobody_was_handed())[:2] == (403, "gateway")
    assert _ask(API, READ, token, platform_key)[:2] == (403, "gateway")
    # What the other live modules expect of such a person, through the helper they use.
    assert support.api_call(API, "GET", READ, token)[0] == support.refusal_without_a_role(API, edge["personas"].token("platform")) == 401


def test_the_apis_own_endpoint_answers_nobody_who_does_not_come_through_the_distribution(edge):
    token, key = _person(edge, "platform")
    wrong = _not_the_origin_secret()
    cases = {
        "liveness, nothing": (("/health",), {}, {401}),
        "liveness, a wrong origin header": (("/health",), {"origin": wrong}, {403}),
        "profile, a token": (("/users/me", token), {}, {401}),
        "profile, a token and a wrong origin header": (("/users/me", token), {"origin": wrong}, {403}),
        "read, nothing": ((READ,), {}, {401}),
        "read, a token and the key": ((READ, token, key), {}, {401}),
        "read, a token, the key and a wrong origin header": ((READ, token, key), {"origin": wrong}, {403}),
        # An empty header counts as present for the gateway of an HTTP API (measured), and as missing in its documentation.
        "read, a token, the key and an empty origin header": ((READ, token, key), {"origin": ""}, {401, 403}),
        "read, a token, the key and the key as origin header": ((READ, token, key), {"origin": key}, {403}),
    }
    measured = {}
    for label, (asked, more, _) in cases.items():
        measured[label] = _ask(ORIGIN, *asked, **more)[:2]
    edge["report"]["own_endpoint"] = {label: list(outcome) for label, outcome in measured.items()}
    for label, (_, _, expected) in cases.items():
        status, who = measured[label]
        assert status in expected and who == "gateway", (label, status, who)
    # Twins: the same requests through the distribution are served.
    assert _ask(API, "/health")[0] == 200
    assert _ask(API, "/users/me", token)[:2] == (200, "api")
    assert _ask(API, READ, token, key)[:2] == (200, "api")
    # A client cannot bring an origin header of its own: the distribution puts its own in its place.
    assert _ask(API, READ, token, key, origin=wrong)[:2] == (200, "api")
    assert _ask(API, "/health", origin=wrong)[0] == 200


def test_an_answer_given_to_one_person_is_never_served_to_another(edge):
    token, key = _person(edge, "platform")
    other_token, other_key = _person(edge, "readonly")
    unknown = f"/agents/no-such-agent-{RUN}"
    kept = []
    for _ in range(10):
        # The same address asked by two people in turn: the API refuses one and serves the other.
        refused = _ask(API, PLATFORM_ONLY, other_token, other_key)
        served = _ask(API, PLATFORM_ONLY, token, key)
        assert refused[:2] == (403, "api") and "platform" in json.dumps(refused[2]), refused[:2]
        assert served[:2] == (200, "api") and isinstance(served[2], dict) and "detail" not in served[2], served[:2]
        kept += [answer[3].get("x-cache", "") for answer in (refused, served)]
    for _ in range(5):
        # The gateway's own refusal, then the same address with the key: the refusal is not kept for the address.
        assert _ask(API, READ, token)[:2] == (401, "gateway")
        assert _ask(API, READ, token, key)[:2] == (200, "api")
        # An address that answers 404 to one person answers the next person as that person.
        missing = _ask(API, unknown, other_token, other_key)
        assert missing[:2] == (404, "api"), missing[:2]
        assert _ask(API, unknown, token)[:2] == (401, "gateway")
        kept.append(missing[3].get("x-cache", ""))
    # No answer of the API came from the distribution's cache.
    assert not [value for value in kept if "hit" in value.lower()], sorted(set(kept))
    edge["report"]["isolation"] = {"rounds": 15, "x_cache": sorted(set(kept))}


def test_a_body_over_8_kb_reaches_the_api_on_an_api_path_and_on_no_other(edge):
    token, key = _person(edge, "platform")
    # Not a registration: where the route exists the API refuses it as invalid, so nothing is created.
    large, small = {"padding": "x" * OVER_8_KB}, {"padding": "x"}
    assert len(json.dumps(large).encode()) > 8192
    status, who, _, _ = _ask(API, "/registrations", token, key, method="POST", body=large)
    # 422 where governed actions are deployed (the API read the body and refused it), no route otherwise.
    assert who in ("api", "gateway") and status in (422, 404, 405), (
        f"a body over 8 KB on an API path was answered {status} by the {who}: the firewall must count it there, not block it"
    )
    measured = {"api_path": [status, who]}
    # The same path written in a roundabout way. The distribution takes the dot segment out before
    # it matches the path, so the request would be sent on to the API; for the firewall, which
    # reads the path as it was written, it is not an API path.
    roundabout = f"{PORTAL_URL}/./api/v1"
    measured["roundabout_path"] = list(_ask(roundabout, "/registrations", token, key, method="POST", body=large)[:2])
    measured["roundabout_path_small_body"] = list(_ask(roundabout, "/registrations", token, key, method="POST", body=small)[:2])
    # Recorded, not judged: the web application's own paths take no POST, whatever its size.
    measured["site_path"] = list(_ask(PORTAL_URL, "/", method="POST", body=large)[:2])
    measured["site_path_small_body"] = list(_ask(PORTAL_URL, "/", method="POST", body=small)[:2])
    edge["report"]["body_over_8_kb"] = measured
    # Recorded, not judged: where other spellings of an API path land. The liveness route asks
    # for nothing, so each of them shows who answers a path the firewall does not read as the API's.
    edge["report"]["api_path_spellings"] = {
        spelling: list(_ask(PORTAL_URL, spelling)[:2]) for spelling in ("/./api/v1/health", "/x/../api/v1/health", "/%61pi/v1/health")
    }
    assert measured["roundabout_path"] == [403, "edge"], (
        f"a body over 8 KB on /./api/... was answered {measured['roundabout_path']}: it must not reach the API "
        "(deploy the edge stage with the rule that blocks an oversize body outside the API's paths)"
    )


def _registrations_of_this_run(token) -> list[str]:
    status, listed = support.api_call(API, "GET", "/registrations", token, tries=3)
    if status != 200 or not isinstance(listed, list):
        raise RuntimeError(f"the registrations could not be listed ({status})")
    return [record["record_id"] for record in listed if record.get("agent_id") == f"live-{RUN}-edge"]


def _remove_registrations(token, created: list[str], answered: bool) -> int:
    """Owned cleanup: delete the draft this run created. How many were deleted.

    By the id its creation answered. When the creation was not answered, or
    was answered with a server error, whether it was applied is not known:
    the registrations are then looked through for this run's agent id, for
    as long as the portal may take to list a new one.
    """
    if not answered and not created:
        deadline = time.monotonic() + 90
        while not created and time.monotonic() < deadline:
            created += _registrations_of_this_run(token)
            if not created:
                time.sleep(10)
    removed = 0
    for record_id in list(created):
        status, body = support.api_call(API, "DELETE", f"/registrations/{record_id}", token)
        if status not in (200, 404):
            raise RuntimeError(f"the registration {record_id} was not deleted ({status} {body})")
        created.remove(record_id)
        removed += 1
    return removed


def test_a_registration_whose_body_is_over_8_kb_is_accepted(edge):
    if not TENANT:
        pytest.skip("PORTAL_ACTIONS_TENANT is not set")
    status, _, raw = support.raw_request(f"{PORTAL_URL}/config.json")
    features = (support.decoded(raw) or {}).get("features", {}) if status == 200 else {}
    if not features.get("governedActions"):
        pytest.skip("the portal is deployed without governed actions: there is no route that takes a registration")
    token = edge["personas"].token("platform")
    document = {
        "tenant_id": TENANT,
        "agent_id": f"live-{RUN}-edge",
        "environment": ENVIRONMENT,
        "owner_group": "live-validation",
        "business_purpose": f"Live validation {MARKER}: a registration whose body is over 8 KB.",
        "risk_class": "limited",
        "data_classification": "internal",
        "cost_centre": "validation",
        # Tool ids are the one part of a registration that can make it this long.
        "subscribed_tool_ids": [f"live-{RUN}-{number:04d}-{'x' * 40}" for number in range(160)],
    }
    size = len(json.dumps(document).encode())
    assert size > 8192, size
    edge["say"](f"creating one draft registration of {size} bytes for the agent id live-{RUN}-edge; it is deleted again")
    created: list[str] = []
    answered = [False]
    try:
        status, body = support.api_call(API, "POST", "/registrations", token, document)
        answered[0] = status < 500
        edge["report"]["registration_over_8_kb"] = {"bytes": size, "status": status}
        if status == 201:
            created.append(body["registration"]["record_id"])
        assert status == 201, (status, body)
        assert body["registration"]["status"] == "DRAFT", body["registration"]["status"]
    finally:
        edge["report"].setdefault("registration_over_8_kb", {})["removed"] = support.insist(
            lambda: _remove_registrations(token, created, answered[0]),
            "deleting this run's registration",
            edge["say"],
            f"Delete it in the portal: the draft registration of the agent id live-{RUN}-edge.",
            limit=600,
        )


def _beside(send, seconds: float) -> tuple[threading.Thread, dict]:
    """Start one request a second for `seconds`, beside what the caller does next. Join the thread, then read `outcomes`."""
    held: dict = {}

    def run() -> None:
        held["outcomes"] = support.at_a_rate(send, 1, seconds, workers=8)

    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    return thread, held


@flood
def test_a_person_who_floods_is_limited_by_the_firewall_and_a_second_person_is_served_meanwhile(edge):
    flooder, flooder_key = _person(edge, "readonly")
    reader, reader_key = _person(edge, "security")
    before, after = FLOOD_BEFORE_SECONDS, FLOOD_AFTER_SECONDS
    edge["say"](
        f"one of this run's users sends {FLOOD_RATE:g} reads a second for {FLOOD_SECONDS} seconds, to be limited by the firewall; "
        "a second one reads once a second beside it"
    )
    thread, beside = _beside(lambda _: _outcome(API, READ, reader, reader_key), before + FLOOD_SECONDS + after)
    time.sleep(before)
    flooded = support.at_a_rate(lambda _: _outcome(API, READ, flooder, flooder_key), FLOOD_RATE, FLOOD_SECONDS)
    ended = time.monotonic()
    thread.join(timeout=after + 60)
    read = beside.get("outcomes", [])

    limited = [due for due, outcome in flooded if outcome == (429, "firewall")]
    first = min(limited) if limited else None
    settled = [outcome for due, outcome in flooded if first is not None and due >= first + SETTLE_SECONDS]
    # How long after the flood the person is served again.
    served_again = None
    while time.monotonic() - ended < SERVED_AGAIN_WITHIN_SECONDS:
        if _outcome(API, READ, flooder, flooder_key) == (200, "api"):
            served_again = round(time.monotonic() - ended, 1)
            break
        time.sleep(min(5, SERVED_AGAIN_WITHIN_SECONDS / 10))
    measured = {
        "rate": FLOOD_RATE,
        "seconds": FLOOD_SECONDS,
        "flooder": _counted(flooded),
        "first_limited_after_seconds": first,
        "flooder_after_it_settled": _counted([(0, outcome) for outcome in settled]),
        "reader_before": _counted([o for o in read if o[0] < before]),
        "reader_during": _counted([o for o in read if before <= o[0] < before + FLOOD_SECONDS]),
        "reader_after": _counted([o for o in read if o[0] >= before + FLOOD_SECONDS]),
        "flooder_served_again_after_seconds": served_again,
    }
    edge["report"]["flood"] = measured
    assert first is not None, (
        f"{len(flooded)} reads in {FLOOD_SECONDS} seconds were never limited by the firewall: {measured['flooder']}. "
        "Is the limit for one person above this rate? Raise PORTAL_EDGE_FLOOD_RATE."
    )
    # Once the firewall acts it goes on acting while the flood lasts.
    assert settled and len([o for o in settled if o == (429, "firewall")]) >= 0.9 * len(settled), measured["flooder_after_it_settled"]
    # The second person is served throughout: before the firewall acts, while it acts and afterwards.
    assert len(read) >= before + FLOOD_SECONDS and all(outcome == (200, "api") for _, outcome in read), {
        phase: measured[phase] for phase in ("reader_before", "reader_during", "reader_after")
    }
    # Twin: the limit is on the flood, not on the person for good.
    assert served_again is not None, f"the person who flooded was still not served {SERVED_AGAIN_WITHIN_SECONDS} seconds after the flood"


@flood
def test_requests_with_a_key_nobody_was_handed_are_not_served_and_count_against_nobody(edge):
    sender, _ = _person(edge, "platform")
    reader, reader_key = _person(edge, "security")
    guess = _a_key_nobody_was_handed()
    before, seconds, after = BESIDE_BEFORE_SECONDS, GUESSED_SECONDS, BESIDE_AFTER_SECONDS
    thread, beside = _beside(lambda _: _outcome(API, READ, reader, reader_key), before + seconds + after)
    time.sleep(before)
    # More in a minute than the firewall allows one person, all under one guessed key.
    sent = support.at_a_rate(lambda _: _outcome(API, READ, sender, guess), GUESSED_REQUESTS / seconds, seconds)
    thread.join(timeout=after + 60)
    read = beside.get("outcomes", [])
    edge["report"]["guessed_key"] = {"sent": _counted(sent), "reader": _counted(read)}
    # None of them is served: the gateway refuses the key, and the firewall limits the guess itself.
    assert sent and all(outcome in ((403, "gateway"), (429, "firewall")) for _, outcome in sent), _counted(sent)
    # The person who reads beside them is not the one a guess counts against.
    assert len(read) >= before + seconds and all(outcome == (200, "api") for _, outcome in read), _counted(read)
    # Twin: the sender's own key is still served afterwards. The guess was counted, not the sender.
    assert _outcome(API, READ, sender, support.caller_key_of(API, sender)) == (200, "api")


@flood
def test_refusals_at_the_apis_own_endpoint_use_up_no_request_budget(edge):
    """The liveness route has the smallest budget of the API (5 requests a second). Refused requests must not use it."""
    before, seconds, after = BESIDE_BEFORE_SECONDS, REFUSED_SECONDS, BESIDE_AFTER_SECONDS
    thread, beside = _beside(lambda _: _outcome(API, "/health"), before + seconds + after)
    time.sleep(before)
    # Each with another origin header, so that the gateway asks its authorizer for each of them.
    refused = support.at_a_rate(lambda _: _outcome(ORIGIN, "/health", origin=_not_the_origin_secret()), REFUSED_A_SECOND, seconds)
    thread.join(timeout=after + 60)
    served = beside.get("outcomes", [])
    edge["report"]["own_endpoint_flood"] = {"refused": _counted(refused), "through_the_distribution": _counted(served)}
    # None of them is served. The gateway refuses each (403). In a burst that finds few environments of the
    # authorizer function warm, its reserved concurrency is reached for about a second and the gateway answers
    # the rest of that second 503 (measured on 2026-11-30: 141 of 600; in an earlier run none). Neither is served
    # and neither uses a budget; the counts are in the report.
    unserved = ((403, "gateway"), (503, "gateway"))
    assert len(refused) == REFUSED_A_SECOND * seconds and all(outcome in unserved for _, outcome in refused), _counted(refused)
    assert sum(1 for _, outcome in refused if outcome == (403, "gateway")) * 2 >= len(refused), _counted(refused)
    assert len(served) >= before + seconds and all(outcome == (200, "api") for _, outcome in served), _counted(served)
