# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0
"""The gateway authorizer: the origin secret, the token, and the caller key.

Every refusal has a twin that is accepted. Secrets Manager is a hand-written
fake, tokens are signed in the test, and the clock is the test's. Nothing
touches the network.

A caller key is worked out here by ``key_of``, from the standard library
alone and as the design states it, and some are written out as another
program computed them (OpenSSL, ``KNOWN``). So the code under test is held
to the derivation, and not to itself.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
import subprocess
import sys
import time
import unicodedata
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from botocore.exceptions import ClientError, EndpointConnectionError

from portal_api import config
from portal_api.config import AuthorizerSettings, ConfigError, TokenSettings, load_authorizer_settings
from portal_api.identity import caller_key as caller_keys
from portal_api.identity import gateway_authorizer as gw
from portal_api.identity import verify
from portal_api.identity.gateway_authorizer import DENY, UNAUTHORIZED, DependencyUnavailable, GatewayAuthorizer
from portal_api.identity.verify import KeySet
from tests import tokens
from tests.conftest import BASE_ENV

ROOT = Path(__file__).resolve().parent.parent
REGION = "eu-west-1"
ARN = f"arn:aws:secretsmanager:{REGION}:111111111111:secret:agenticai-portal-nonprod/origin-verify/g%d"
PREVIOUS, CURRENT, NEXT, AFTER = ARN % 1, ARN % 2, ARN % 3, ARN % 4
# As the stack hands them to the function while the distribution sends CURRENT (generation N): the
# generation after it, the one after that, the one it sends, the one before (N+1, N+2, N, N-1).
# Not by age. A caller key is made with the first of them that is read.
ARNS = (NEXT, AFTER, CURRENT, PREVIOUS)
# What the stack generates: 64 characters without punctuation.
VALUES = {PREVIOUS: "p" * 64, CURRENT: "c" * 64, NEXT: "n" * 64, AFTER: "f" * 64}
RETIRED = "r" * 64  # a generation no longer listed
# The generations of later rotations, for the tests that rotate.
LATER = {ARN % 5: "g" * 64, ARN % 6: "h" * 64, ARN % 7: "i" * 64}
JWKS_URL = f"{tokens.ISSUER}/.well-known/jwks.json"
COGNITO = TokenSettings(
    provider="cognito", issuer=tokens.ISSUER, audiences=(tokens.AUDIENCE,), token_use="id", jwks_url=JWKS_URL
)
TENANT = "00000000-0000-0000-0000-000000000000"
ENTRA_ISSUER = f"https://login.microsoftonline.com/{TENANT}/v2.0"
ENTRA = TokenSettings(
    provider="entra",
    issuer=ENTRA_ISSUER,
    audiences=("api://portal",),
    token_use="id",
    jwks_url=f"https://login.microsoftonline.com/{TENANT}/discovery/v2.0/keys",
)
HEALTH = "GET /api/v1/health"
SESSION = "GET /api/v1/users/me"
DATA = "GET /api/v1/{proxy+}"
WRITE = "POST /api/v1/agents/{agent_id}/containment/contain"
PERSON = {"sub": "user-1", "email": "ana@example.com", "cognito:groups": ["devs"]}
OTHER = {"sub": "user-2", "email": "ben@example.com", "cognito:groups": ["devs"]}
# A subject as no identity provider of the portal writes one, and as a token may still carry it.
WORDS = "žluťoučký-кот-用户-🙂"
LABEL = b"agent-factory-portal/caller-key/v1"


def key_of(subject: str, secret: str = VALUES[NEXT]) -> str:
    """The caller key of a subject under one generation of the origin secret, as the design states it.

    derive(secret)       = HMAC-SHA256(key = the secret's bytes, msg = the label)
    caller_key(g, sub)   = base64url without padding of HMAC-SHA256(key = derive(secret), msg = sub as UTF-8)
    """
    derived = hmac.new(secret.encode("utf-8"), LABEL, hashlib.sha256).digest()
    digest = hmac.new(derived, subject.encode("utf-8"), hashlib.sha256).digest()
    return base64.urlsafe_b64encode(digest).decode("ascii").rstrip("=")


# Computed with OpenSSL 3 and not with this package:
#   printf '%s' "$LABEL" | openssl dgst -sha256 -hmac "$SECRET" -binary | xxd -p -c 256        (the derived key)
#   printf '%s' "$SUBJECT" | openssl dgst -sha256 -mac HMAC -macopt hexkey:$DERIVED -binary | base64
# with + and / written as - and _, and the padding left off.
KNOWN = {
    (VALUES[NEXT], "user-1"): "OaCYy_RvZb0vjPR2K0h5Xp99xQyRQ6WgIoQmzhGPbTk",
    (VALUES[NEXT], "user-2"): "R2eKIzp_GQT_PVjMkXQcmAt-hTJ76bIPl6W5wUZWU9s",
    (VALUES[NEXT], "oid-1"): "3C2TYzbl3VCKOwjAr0iv8smv1lH9T-U1ypCRchbk1wg",
    (VALUES[NEXT], WORDS): "-tdGVj_02DWfx-999GRnzTpjVsKjYeJ20U7j8kmdyzY",
    (VALUES[CURRENT], "user-1"): "LBh-OYQrqB7SSt-yXI_QEocSfKebdGJ4n3p90zZTvFI",
    (VALUES[PREVIOUS], "user-1"): "Ao9VmYYZf0t72G0HVJ8pwOu4kM21erFMJO0ZiZLHPPM",
    (RETIRED, "user-1"): "8dWOIm1ZtJzjZBhrUGHa3TBRL6MJe9CngsbzE3BCS6k",
}
DERIVED_CURRENT = "0635811819ece24a6f726bac20a1f7716d3d1306b25adcbd3abac2fe185a4ba5"
KEY_1 = KNOWN[(VALUES[NEXT], "user-1")]  # the key user-1 is handed: made with the first listed generation
KEY_2 = KNOWN[(VALUES[NEXT], "user-2")]
ALLOW_USER_1 = {"isAuthorized": True, "context": {"subject": "user-1"}}
ISSUED_USER_1 = {"isAuthorized": True, "context": {"subject": "user-1", "callerKey": KEY_1}}


def not_found() -> ClientError:
    return ClientError({"Error": {"Code": "ResourceNotFoundException", "Message": "no such secret"}}, "GetSecretValue")


def denied() -> ClientError:
    return ClientError({"Error": {"Code": "AccessDeniedException", "Message": "not yet"}}, "GetSecretValue")


def unreachable() -> EndpointConnectionError:
    return EndpointConnectionError(endpoint_url="https://secretsmanager.example")


class FakeSecrets:
    """Secrets Manager: a value, or an error, per ARN. Every read is recorded."""

    def __init__(self, values: dict[str, Any] | None = None) -> None:
        self.answers: dict[str, Any] = dict(VALUES if values is None else values)
        self.reads: list[str] = []

    def get_secret_value(self, SecretId: str) -> dict[str, Any]:  # noqa: N803 - the SDK's parameter name
        self.reads.append(SecretId)
        answer = self.answers.get(SecretId, not_found())
        if isinstance(answer, Exception):
            raise answer
        return {"ARN": SecretId, "SecretString": answer}


class World:
    """An authorizer with its fakes: Secrets Manager, the issuer's key set and a clock."""

    def __init__(
        self,
        token: TokenSettings = COGNITO,
        values: dict[str, Any] | None = None,
        arns: tuple[str, ...] = ARNS,
        warm: bool = True,
        session: str = SESSION,
    ) -> None:
        self.now = 1_000.0
        self.secrets = FakeSecrets(values)
        self.keys: Any = tokens.key_set()
        self.fetches = 0
        self.settings = AuthorizerSettings(
            identity_provider=token.provider,
            token=token,
            origin_secret_arns=arns,
            origin_secret_region=REGION,
            health_route_key=HEALTH,
            session_route_key=session,
        )
        self.origin = gw.OriginSecrets(arns, lambda: self.secrets, clock=lambda: self.now)
        self.authorizer = GatewayAuthorizer(
            self.settings, self.origin, KeySet(token.jwks_url, fetch=self.fetch, clock=lambda: self.now)
        )
        if warm:
            self.authorizer.warm()

    def fetch(self, url: str) -> dict[str, Any]:
        self.fetches += 1
        if isinstance(self.keys, Exception):
            raise self.keys
        return self.keys

    def ask(
        self,
        origin: str | None = VALUES[CURRENT],
        token: str | None = "",
        caller: str | None = KEY_1,
        route: str = DATA,
        **headers: str,
    ) -> dict[str, Any]:
        """The answer for a request. ``token`` empty means a valid token of ``PERSON``; ``None`` leaves a header out."""
        sent: dict[str, str] = dict(headers)
        if origin is not None:
            sent["x-origin-verify"] = origin
        if token is not None:
            sent["authorization"] = f"Bearer {token or tokens.for_claims(PERSON)}"
        if caller is not None:
            sent["x-portal-caller"] = caller
        return self.authorizer.authorize(event(route, sent))

    def issued(self, claims: dict[str, Any] | None = None, **more: Any) -> str:
        """The caller key the session route hands the person of a token. No caller header is sent."""
        answer = self.ask(route=SESSION, caller=None, token=tokens.for_claims(claims) if claims else "", **more)
        assert answer["isAuthorized"] is True, answer
        return answer["context"]["callerKey"]


def event(route: str, headers: dict[str, str]) -> dict[str, Any]:
    """What API Gateway sends an HTTP API Lambda authorizer (payload format 2.0)."""
    method, _, path = route.partition(" ")
    sources = {HEALTH: ("x-origin-verify",), SESSION: ("x-origin-verify", "authorization")}.get(
        route, ("x-origin-verify", "authorization", "x-portal-caller")
    )
    return {
        "version": "2.0",
        "type": "REQUEST",
        "routeArn": f"arn:aws:execute-api:{REGION}:111111111111:api/$default/{method}{path}",
        "identitySource": [headers.get(name, "") for name in sources],
        "routeKey": route,
        "rawPath": "/api/v1/users/me",
        "rawQueryString": "",
        "headers": headers,
        "requestContext": {
            "accountId": "111111111111",
            "apiId": "api",
            "http": {"method": method, "path": "/api/v1/users/me", "sourceIp": "192.0.2.1"},
            "requestId": "request-1",
            "routeKey": route,
            "stage": "$default",
        },
    }


@pytest.fixture
def world() -> World:
    return World()


# --- the caller key itself ----------------------------------------------------------------------------


def test_the_caller_key_is_derived_exactly_as_the_design_states():
    assert caller_keys.CONTEXT == LABEL == b"agent-factory-portal/caller-key/v1" and caller_keys.LENGTH == 43
    # The key of one generation, and the keys made with it: as another program computed them.
    assert caller_keys.derive(VALUES[CURRENT].encode("utf-8")).hex() == DERIVED_CURRENT
    for (secret, subject), expected in KNOWN.items():
        derived = caller_keys.derive(secret.encode("utf-8"))
        assert caller_keys.caller_key(derived, subject) == expected == key_of(subject, secret), (secret[0], subject)
        assert len(expected) == 43 and caller_keys.well_formed(expected)
    # 43 characters of the base64url alphabet for the 32 bytes of the digest: no padding, no "+" and no "/".
    digest = base64.urlsafe_b64decode(KEY_1 + "=")
    assert len(digest) == 32 and base64.urlsafe_b64encode(digest).decode() == KEY_1 + "="
    # One value for a person and a generation, another for any other person and any other generation.
    assert len(set(KNOWN.values())) == len(KNOWN)
    # It is the subject under a key, and holds nothing of the subject itself.
    for (_, subject), key in KNOWN.items():
        assert subject not in key and subject.encode("utf-8") not in base64.urlsafe_b64decode(key + "=")
    # The subject is hashed as it is written: no case is folded and no form is normalised.
    assert key_of("USER-1") != KEY_1 and key_of("user-1 ") != KEY_1
    assert caller_keys.caller_key(caller_keys.derive(VALUES[NEXT].encode()), "USER-1") == key_of("USER-1")


@pytest.mark.parametrize(
    "value",
    [
        KEY_1[:-1],
        KEY_1 + "A",
        KEY_1 + "=",
        KEY_1 + "\n",
        KEY_1 + " ",
        KEY_1.replace("_", "/"),
        KEY_1.replace("y", "\u00fd", 1),
        "\u0663" * 43,  # ARABIC-INDIC DIGIT THREE: a digit of another script
        "",
        None,
        7,
        KEY_1.encode(),
        [KEY_1],
    ],
)
def test_only_43_characters_of_the_keys_alphabet_have_the_form_of_a_key(value):
    assert caller_keys.well_formed(value) is False
    assert caller_keys.well_formed(KEY_1) is True and caller_keys.well_formed("-" * 43) is True  # the twin


# --- the three modes: which questions a route is asked ------------------------------------------------


def test_the_origin_secret_a_good_token_and_the_persons_own_caller_key_are_accepted(world):
    assert world.ask() == ALLOW_USER_1
    # Each generation read once, when the environment started, in list order: the one keys are made with first.
    assert world.secrets.reads == list(ARNS)
    assert world.ask() == ALLOW_USER_1 and world.secrets.reads == list(ARNS)  # and never again
    # A write route is asked the same, and no answer for a data route hands out a key.
    assert world.ask(route=WRITE) == ALLOW_USER_1


def test_the_session_route_asks_for_no_caller_key_and_hands_the_person_theirs(world):
    assert world.ask(route=SESSION, caller=None) == ISSUED_USER_1
    assert world.issued() == KEY_1 == key_of("user-1", VALUES[NEXT])  # made with the first listed generation
    # The key is the person's, whatever token of theirs asks: a renewed token is handed the same.
    renewed = tokens.sign(PERSON, iat=int(time.time()) - 5)
    assert renewed != tokens.for_claims(PERSON)
    assert world.ask(route=SESSION, caller=None, token=renewed) == ISSUED_USER_1
    # Another person is handed another key, and it is neither person's subject.
    assert world.issued(OTHER) == KEY_2 != KEY_1
    assert "user-1" not in KEY_1 and "user-2" not in KEY_2
    # What it hands out is what every other route then asks for.
    assert world.ask(caller=world.issued()) == ALLOW_USER_1
    assert world.ask(caller=world.issued(OTHER), token=tokens.for_claims(OTHER))["context"] == {"subject": "user-2"}
    # Nothing was read for any of it: a key is made from what the environment holds.
    assert world.secrets.reads == list(ARNS) and world.fetches == 1


@pytest.mark.parametrize(
    "sent",
    [KEY_1, KEY_2, "user-1", "", " ", "x" * 43, KEY_1 + ",", "é" * 43, key_of("user-1", RETIRED)],
    ids=["own", "another person's", "the subject", "empty", "blank", "of no person", "joined", "not text", "retired"],
)
def test_a_caller_header_on_the_session_route_is_not_looked_at(world, sent):
    assert world.ask(route=SESSION, caller=sent) == ISSUED_USER_1
    # Twin: the same value on any other route decides the answer.
    assert world.ask(caller=sent) == (ALLOW_USER_1 if sent == KEY_1 else DENY)


def test_the_session_route_still_needs_the_origin_secret_and_a_good_token(world):
    assert world.ask(route=SESSION, caller=None, origin=None) == DENY
    assert world.ask(route=SESSION, caller=None, origin="x" * 64) == DENY
    assert world.ask(route=SESSION, caller=None, origin=RETIRED) == DENY
    assert world.ask(route=SESSION, caller=None, token=None) == UNAUTHORIZED
    assert world.ask(route=SESSION, caller=None, token="garbage") == UNAUTHORIZED
    assert world.ask(route=SESSION, caller=None, token=tokens.sign(PERSON, aud="another-client")) == UNAUTHORIZED
    # Somebody's valid caller key is no way in: without a token nobody is handed anything.
    assert world.ask(route=SESSION, caller=KEY_1, token=None) == UNAUTHORIZED
    for refused in (DENY, UNAUTHORIZED):
        assert "context" not in refused
    assert world.ask(route=SESSION, caller=None) == ISSUED_USER_1  # the twin


@pytest.mark.parametrize(
    "route",
    [
        DATA,
        WRITE,
        "GET /api/v1/users/me/",
        "GET /api/v1/users/{proxy+}",
        "HEAD /api/v1/users/me",
        "POST /api/v1/users/me",
        "get /api/v1/users/me",
        "GET /api/v1/users/me ",
        "GET /api/v1/me/agents",
        "$default",
        "",
    ],
)
def test_only_the_exact_session_route_key_is_handed_a_key_and_every_other_route_asks_for_one(world, route):
    event_ = event(route, {"x-origin-verify": VALUES[CURRENT], "authorization": bearer(PERSON)})
    assert event_["routeKey"] == route
    assert world.authorizer.authorize(event_) == DENY  # no caller key was sent, and none is handed out
    event_["headers"]["x-portal-caller"] = KEY_1
    assert world.authorizer.authorize(event_) == ALLOW_USER_1  # with it: served, and the context is the subject alone
    event_["routeKey"] = SESSION
    assert world.authorizer.authorize(event_) == ISSUED_USER_1  # the twin


@pytest.mark.parametrize("route_key", [None, 7, ["GET /api/v1/users/me"], {"routeKey": SESSION}])
def test_a_request_whose_route_key_is_not_known_is_asked_everything(world, route_key):
    event_ = event(SESSION, {"x-origin-verify": VALUES[CURRENT], "authorization": bearer(PERSON)})
    event_["routeKey"] = route_key
    assert world.authorizer.authorize(event_) == DENY
    del event_["routeKey"]
    assert world.authorizer.authorize(event_) == DENY
    event_["headers"]["x-portal-caller"] = KEY_1
    assert world.authorizer.authorize(event_) == ALLOW_USER_1


def test_the_mode_follows_from_the_route_key_and_from_nothing_a_client_sends(world):
    """The path, the query string and the headers are the client's. The route key is the gateway's."""
    claimed = {
        "x-origin-verify": VALUES[CURRENT],
        "authorization": bearer(PERSON),
        "x-route-key": SESSION,
        "x-forwarded-path": "/api/v1/users/me",
        "x-amzn-route-key": SESSION,
    }
    as_data = event(DATA, claimed)
    as_data["rawPath"] = as_data["requestContext"]["http"]["path"] = "/api/v1/users/me"
    as_data["rawQueryString"] = "routeKey=GET%20/api/v1/users/me"
    as_data["requestContext"]["routeKey"] = SESSION  # only the event's own route key is read
    assert world.authorizer.authorize(as_data) == DENY
    # Twin, the other way round: the session route under a path that looks like another.
    as_session = event(SESSION, claimed)
    as_session["rawPath"] = as_session["requestContext"]["http"]["path"] = "/api/v1/agents"
    assert world.authorizer.authorize(as_session) == ISSUED_USER_1


def test_the_session_route_is_the_one_the_settings_name():
    world = World(session="GET /api/v1/profile")
    assert world.ask(route="GET /api/v1/profile", caller=None) == ISSUED_USER_1
    assert world.ask(route=SESSION, caller=None) == DENY  # the default route is then a route like any other
    assert world.ask(route=SESSION) == ALLOW_USER_1


def test_the_health_route_needs_the_origin_secret_and_nothing_else(world):
    allowed = {"isAuthorized": True, "context": {"subject": "-"}}  # no person, and so no key
    assert world.ask(token=None, caller=None, route=HEALTH) == allowed
    assert world.ask(token="garbage", caller="anyone", route=HEALTH) == allowed  # neither is looked at
    assert world.ask(origin="x" * 64, token=None, caller=None, route=HEALTH) == DENY
    # Only that exact route key: the same request on a data route is refused.
    assert world.ask(token=None, caller=None, route=DATA) == UNAUTHORIZED
    assert world.ask(token=None, caller=None, route="GET /api/v1/health/") == UNAUTHORIZED
    assert world.ask(token=None, caller=None, route="POST /api/v1/health") == UNAUTHORIZED
    assert world.ask(token=None, caller=None, route=SESSION) == UNAUTHORIZED
    assert world.fetches == 1  # the key set, once, at the start


# --- the origin secret and the token, each with its twin ----------------------------------------------


@pytest.mark.parametrize("generation", ARNS)
def test_every_listed_generation_of_the_secret_is_accepted(world, generation):
    assert world.ask(origin=VALUES[generation]) == ALLOW_USER_1


@pytest.mark.parametrize(
    "presented",
    [
        RETIRED,  # a generation that is no longer listed
        "x" * 64,
        VALUES[CURRENT] + "c",
        VALUES[CURRENT][:-1],
        VALUES[CURRENT].upper(),
        f"{VALUES[CURRENT]},{VALUES[CURRENT]}",  # the header sent twice
        "",  # for the gateway an empty header is a present one
        " ",
        "c" * 31,
        "é" * 64,
        KEY_1,  # a caller key is not the origin secret, whatever it was made from
        None,
    ],
)
def test_any_other_origin_header_is_refused_whatever_the_token(world, presented):
    assert world.ask(origin=presented) == DENY
    assert world.ask(origin=presented, route=HEALTH) == DENY
    assert world.ask(origin=presented, route=SESSION, caller=None) == DENY
    assert world.ask() == ALLOW_USER_1  # the twin


def test_a_secret_that_holds_no_usable_value_never_makes_an_empty_header_match(caplog):
    """A generation whose secret is empty or short is treated as not there, and says so."""
    world = World(values={PREVIOUS: "", CURRENT: VALUES[CURRENT], NEXT: "short"})
    assert world.ask(origin="") == DENY and world.ask(origin="short") == DENY
    # No key is made with such a value either, nor with a generation that does not exist (the
    # second of the list here): the first listed generation that holds a secret makes it.
    by_current = key_of("user-1", VALUES[CURRENT])
    assert world.issued() == by_current and world.ask(caller=by_current) == ALLOW_USER_1
    assert world.ask(caller=key_of("user-1", "short")) == DENY and world.ask(caller=key_of("user-1", "")) == DENY
    assert sum("does not hold a usable value" in r.getMessage() for r in caplog.records) == 2


@pytest.mark.parametrize(
    "token",
    [
        tokens.sign(PERSON, exp=int(time.time()) - 3600),
        tokens.sign(PERSON, iss="https://cognito-idp.eu-west-1.amazonaws.com/eu-west-1_OTHERPOOL"),
        tokens.sign(PERSON, aud="another-client"),
        tokens.sign(PERSON, token_use="access"),
        tokens.sign(PERSON, key=tokens.private_key("someone-else")),
        tokens.sign({"email": "ana@example.com"}),  # no subject
        "garbage",
        "a.b.c",
    ],
)
def test_a_token_that_does_not_verify_is_answered_unauthorized(world, token):
    assert world.ask(token=token) == UNAUTHORIZED
    assert world.ask(token=token, route=SESSION, caller=None) == UNAUTHORIZED  # and is handed no key
    assert world.ask() == ALLOW_USER_1  # the twin


def test_a_data_route_needs_a_token_even_with_the_origin_secret(world):
    assert world.ask(token=None) == UNAUTHORIZED
    assert world.ask(token=None, authorization="Basic dXNlcjpwYXNz") == UNAUTHORIZED
    assert world.ask(token=None, authorization=tokens.for_claims(PERSON)) == UNAUTHORIZED  # no scheme
    assert world.ask(token=None, authorization=f"bearer {tokens.for_claims(PERSON)}") == ALLOW_USER_1


def test_a_subject_that_names_nobody_is_not_a_caller_and_is_handed_no_key(world):
    for subject in (7, "", ["user-1"], None, {"id": "user-1"}):
        token = tokens.sign({**PERSON, "sub": subject})
        assert world.ask(token=token, caller=key_of(str(subject))) == UNAUTHORIZED
        assert world.ask(token=token, caller=None, route=SESSION) == UNAUTHORIZED
    # Twin: the same subject as text is a person, with a key.
    token = tokens.sign({**PERSON, "sub": "7"})
    assert world.ask(token=token, caller=None, route=SESSION)["context"] == {"subject": "7", "callerKey": key_of("7")}
    assert world.ask(token=token, caller=key_of("7")) == {"isAuthorized": True, "context": {"subject": "7"}}


def test_the_subject_is_sub_for_cognito_and_oid_for_entra():
    both = {"sub": "pairwise-sub", "oid": "oid-1", "preferred_username": "ana@example.com"}
    entra = World(token=ENTRA)
    token = tokens.sign(both, iss=ENTRA_ISSUER, aud="api://portal", token_use=...)
    by_oid, by_sub = KNOWN[(VALUES[NEXT], "oid-1")], key_of("pairwise-sub")
    assert entra.ask(token=token, caller=None, route=SESSION)["context"] == {"subject": "oid-1", "callerKey": by_oid}
    assert entra.ask(token=token, caller=by_oid) == {"isAuthorized": True, "context": {"subject": "oid-1"}}
    assert entra.ask(token=token, caller=by_sub) == DENY
    cognito = World()
    token = tokens.sign({**PERSON, **both})
    assert cognito.ask(token=token, caller=None, route=SESSION)["context"]["callerKey"] == by_sub
    assert cognito.ask(token=token, caller=by_sub)["context"] == {"subject": "pairwise-sub"}
    assert cognito.ask(token=token, caller=by_oid) == DENY
    # A token of the other issuer is nobody's.
    assert entra.ask(token=tokens.sign(PERSON), caller=KEY_1) == UNAUTHORIZED


def test_header_names_are_matched_whatever_their_case_and_an_odd_event_is_refused(world):
    headers = {
        "X-Origin-Verify": VALUES[CURRENT],
        "Authorization": f"Bearer {tokens.for_claims(PERSON)}",
        "X-Portal-Caller": KEY_1,
    }
    assert world.authorizer.authorize(event(DATA, headers)) == ALLOW_USER_1
    for odd in (None, {}, {"headers": None}, {"headers": []}, {"headers": {"x-origin-verify": 7}}, "text"):
        assert world.authorizer.authorize(odd) == DENY
    # A caller header that is not text is not a key: the event is the gateway's, and still not trusted.
    for odd in (7, None, [KEY_1], {"value": KEY_1}, KEY_1.encode()):
        assert world.authorizer.authorize(event(DATA, {**headers, "X-Portal-Caller": odd})) == DENY


# --- the caller key is compared as it was received (finding authorizer-caller-header-strip) -----------

NOT_THE_KEY: list[tuple[str, Callable[[str], Any]]] = [
    # White space of every kind, on either side. The ten the review found accepted are among them.
    ("a space behind", lambda key: key + " "),
    ("a space in front", lambda key: " " + key),
    ("spaces around", lambda key: f" {key} "),
    ("a tab in front", lambda key: "\t" + key),
    ("a tab behind", lambda key: key + "\t"),
    ("a no-break space behind", lambda key: key + "\u00a0"),
    ("two no-break spaces behind", lambda key: key + "\u00a0\u00a0"),
    ("a no-break space in front", lambda key: "\u00a0" + key),
    ("a next-line character behind", lambda key: key + "\u0085"),
    ("an em space in front", lambda key: "\u2003" + key),
    ("an ideographic space behind", lambda key: key + "\u3000"),
    ("a line separator behind", lambda key: key + "\u2028"),
    ("a file separator behind", lambda key: key + "\x1c"),
    ("a vertical tab and a form feed behind", lambda key: key + "\x0b\x0c"),
    ("a line feed behind", lambda key: key + "\n"),
    ("a carriage return and a line feed behind", lambda key: key + "\r\n"),
    ("a zero-width space behind", lambda key: key + "\u200b"),
    ("a byte order mark in front", lambda key: "\ufeff" + key),
    ("a no-break space as its two UTF-8 octets read one by one", lambda key: key + "\u00c2\u00a0"),
    # Another case, another alphabet, another length.
    ("upper case", str.upper),
    ("lower case", str.lower),
    ("the other case", str.swapcase),
    ("the standard base64 alphabet", lambda key: key.replace("_", "/").replace("-", "+")),
    ("with its padding", lambda key: key + "="),
    ("percent-encoded", lambda key: key.replace("_", "%5F")),
    ("one character short", lambda key: key[:-1]),
    ("one character more", lambda key: key + "A"),
    ("its first character changed", lambda key: ("B" if key[0] != "B" else "C") + key[1:]),
    # The last character holds four bits of the digest and two that mean nothing: this is another
    # spelling of the same 32 bytes, and it is not the key.
    ("the same digest spelled with another last character", lambda key: key[:-1] + "l"),
    ("a full-width letter for its first", lambda key: chr(ord(key[0]) + 0xFEE0) + key[1:]),
    ("in quotes", lambda key: f'"{key}"'),
    ("behind a scheme", lambda key: f"Bearer {key}"),
    # The header sent twice reaches the function as one value.
    ("twice, joined by a comma", lambda key: f"{key},{key}"),
    ("twice, joined by a comma and a space", lambda key: f"{key}, {key}"),
    # What the header was before there was a key, and nothing at all.
    ("the subject", lambda key: "user-1"),
    ("the digest in hexadecimal", lambda key: base64.urlsafe_b64decode(key + "=").hex()),
    ("empty", lambda key: ""),
    ("left out", lambda key: None),
]


@pytest.mark.parametrize("change", [change for _, change in NOT_THE_KEY], ids=[name for name, _ in NOT_THE_KEY])
def test_a_caller_header_that_is_not_the_key_byte_for_byte_is_refused(world, change):
    presented = change(KEY_1)
    assert presented != KEY_1
    assert world.ask(caller=presented) == DENY
    assert world.ask(caller=KEY_1) == ALLOW_USER_1  # the twin: the key as it was handed out, and nothing else
    assert world.secrets.reads == list(ARNS)  # refused from what is held: no value a client sends costs a read


def test_another_spelling_of_the_same_digest_is_not_the_key():
    """The comparison is of the header's characters, not of what they decode to."""
    assert KEY_1.endswith("k") and base64.urlsafe_b64decode(KEY_1[:-1] + "l=") == base64.urlsafe_b64decode(KEY_1 + "=")


def test_the_comparison_is_made_in_constant_time_for_every_generation_held(world, monkeypatch):
    compared: list[tuple[bytes, bytes]] = []
    real = hmac.compare_digest

    def recording(one: bytes, other: bytes) -> bool:
        compared.append((one, other))
        return real(one, other)

    monkeypatch.setattr(gw.hmac, "compare_digest", recording)
    assert world.origin.names(KEY_1, "user-1") is True
    # The key of the subject under each generation held was made and compared, also after one matched.
    assert compared == [(KEY_1.encode(), key_of("user-1", VALUES[arn]).encode()) for arn in ARNS]
    compared.clear()
    assert world.origin.names(key_of("user-1", VALUES[PREVIOUS]), "user-1") is True and len(compared) == len(ARNS)
    compared.clear()
    assert world.origin.names("x" * 43, "user-1") is False and len(compared) == len(ARNS) == 4
    compared.clear()
    assert world.origin.names(KEY_1 + " ", "user-1") is False and compared == []  # its form alone refuses it


# --- one person, one key for each generation held -----------------------------------------------------


@pytest.mark.parametrize("generation", ARNS)
def test_a_key_made_with_any_generation_that_is_held_is_accepted(world, generation):
    """A key handed out before a rotation, with a generation that is older now and still listed, stays the person's."""
    assert world.ask(caller=key_of("user-1", VALUES[generation])) == ALLOW_USER_1
    assert world.ask(caller=key_of("user-1", RETIRED)) == DENY  # the twin: a generation that is not held


def test_a_key_is_made_with_the_first_listed_generation_that_is_read():
    # The order of the list says which generation makes the keys, and nothing else does: not a
    # name, not a number, not an age. The stack's list is not sorted.
    assert World().issued() == key_of("user-1", VALUES[NEXT])
    assert World(arns=(PREVIOUS, CURRENT, NEXT)).issued() == key_of("user-1", VALUES[PREVIOUS])
    assert World(arns=(CURRENT, NEXT, PREVIOUS)).issued() == key_of("user-1", VALUES[CURRENT])
    assert World(arns=(AFTER, NEXT, CURRENT, PREVIOUS)).issued() == key_of("user-1", VALUES[AFTER])
    assert World(arns=(CURRENT,)).issued() == key_of("user-1", VALUES[CURRENT])
    # A generation that does not exist, or holds nothing usable, makes no key: the next listed one does.
    assert World(values={name: VALUES[name] for name in (AFTER, CURRENT, PREVIOUS)}).issued() == key_of(
        "user-1", VALUES[AFTER]
    )
    assert (
        World(values={CURRENT: VALUES[CURRENT], PREVIOUS: VALUES[PREVIOUS]}).issued()
        == KNOWN[(VALUES[CURRENT], "user-1")]
    )
    assert (
        World(values={PREVIOUS: VALUES[PREVIOUS]}).issued(origin=VALUES[PREVIOUS])
        == KNOWN[(VALUES[PREVIOUS], "user-1")]
    )
    # Whichever generation the origin header matched plays no part in it.
    world = World()
    assert {world.issued(origin=VALUES[arn]) for arn in ARNS} == {KEY_1}


ROTATING = {**VALUES, **LATER}
GENERATION = {number: ARN % number for number in range(1, 8)}


def listed(*numbers: int, **unread: Any) -> World:
    """An execution environment that is handed these generations, in this order."""
    values = {**ROTATING, **{GENERATION[int(name[1:])]: failure for name, failure in unread.items()}}
    return World(values=values, arns=tuple(GENERATION[number] for number in numbers))


def sends(number: int) -> str:
    """What the distribution sends at that generation."""
    return ROTATING[GENERATION[number]]


def made_with(number: int, subject: str = "user-1") -> str:
    return key_of(subject, ROTATING[GENERATION[number]])


def accepts(world: World, key: str, sent: int) -> bool:
    return world.ask(caller=key, origin=sends(sent)) == ALLOW_USER_1


def stack_order(generation: int) -> tuple[int, ...]:
    """The order the stack hands the generations over in, while the distribution sends ``generation``."""
    return tuple(g for g in (generation + 1, generation + 2, generation, generation - 1) if g > 0)


def test_a_key_lives_through_two_rotations_after_it_was_handed_out_and_a_rotation_hands_out_a_new_one():
    assert [stack_order(n) for n in (1, 2, 3)] == [(2, 3, 1), (3, 4, 2, 1), (4, 5, 3, 2)]
    assert tuple(GENERATION[number] for number in stack_order(2)) == ARNS  # the list every other test here uses
    # The distribution sends generation 2. A key is made with generation 3, which it does not send.
    now = listed(*stack_order(2))
    first = now.issued(origin=sends(2))
    assert first == made_with(3) and accepts(now, first, 2)
    # One rotation later a person is handed a new key, and the one from before is still theirs.
    rotated = listed(*stack_order(3))
    second = rotated.issued(origin=sends(3))
    assert second == made_with(4) != first
    assert accepts(rotated, first, 3) and accepts(rotated, second, 3)
    # Two rotations after it was handed out: still listed, still accepted.
    assert accepts(listed(*stack_order(4)), first, 4)
    # After the third rotation its generation is no longer held: refused. The newer key is not.
    retired = listed(*stack_order(5))
    assert retired.origin.settled() and retired.ask(caller=first, origin=sends(5)) == DENY
    assert accepts(retired, second, 5)
    # A key made with a generation that never was listed is refused at every point of the story.
    for world, sent in ((now, 2), (rotated, 3), (retired, 5)):
        assert world.ask(caller=key_of("user-1", RETIRED), origin=sends(sent)) == DENY


def test_a_key_handed_out_while_a_rotation_is_deployed_is_accepted_by_the_old_and_the_new_environments():
    """While a rotation is deployed, execution environments of both configurations answer.

    The generation a new environment makes keys with was the second of the
    old list, so an old environment holds it. And the distribution can send
    the old or the new header to either of them.
    """
    old, new = listed(*stack_order(2)), listed(*stack_order(3))
    before = old.issued(origin=sends(2))  # handed out before the rotation
    during = new.issued(origin=sends(2))  # by a new environment, while the distribution still sends the old header
    assert (before, during) == (made_with(3), made_with(4)) and during == new.issued(origin=sends(3))
    for sent in (2, 3):  # whichever header the distribution sends by then
        for world in (old, new):
            assert accepts(world, before, sent) and accepts(world, during, sent)
    # Refused by both, all the while: another person's key, and one of a generation neither holds.
    for world in (old, new):
        assert world.ask(caller=made_with(4, "user-2"), origin=sends(3)) == DENY
        assert world.ask(caller=key_of("user-1", RETIRED), origin=sends(3)) == DENY


def test_a_list_of_three_generations_leaves_the_window_of_a_rotation_open():
    """What the fourth generation is for, and what an older stack does until it has taken it.

    A stack that keeps three generations hands over (N+1, N, N-1). The
    generation a new environment makes keys with is then one the old
    environments never held, and they have read everything they hold: they
    refuse such a key, and that is certain, not a failure.
    """
    old, new = listed(3, 2, 1), listed(4, 3, 2)
    during = new.issued(origin=sends(2))
    assert during == made_with(4) and accepts(new, during, 2)
    assert old.origin.settled() and old.ask(caller=during, origin=sends(2)) == DENY
    # The same when a stack takes the fourth generation and rotates in one deployment.
    assert accepts(listed(*stack_order(3)), during, 3) and old.ask(caller=during, origin=sends(3)) == DENY
    # Twins. The key from before the rotation is good in both.
    before = old.issued(origin=sends(2))
    assert accepts(old, before, 2) and accepts(new, before, 3)
    # And an older stack that takes the fourth generation with the generation unchanged makes its
    # keys with the generation it made them with before: nothing is refused.
    same = listed(*stack_order(2))
    assert same.issued(origin=sends(2)) == before and accepts(old, same.issued(origin=sends(2)), 2)


@pytest.mark.parametrize("failure", [unreachable, denied, lambda: TimeoutError("read timed out")])
def test_one_more_attempt_is_made_to_read_the_first_listed_generation_before_a_key_is_made_with_another(failure):
    """During a rotation an old environment does not hold the second of a new list."""
    world = listed(*stack_order(3), g4=failure())  # the first of the list could not be read at the start
    assert world.secrets.reads == [GENERATION[number] for number in stack_order(3)]
    world.secrets.answers[GENERATION[4]] = ROTATING[GENERATION[4]]  # it can be read by the time a person asks
    assert world.issued(origin=sends(3)) == made_with(4)
    assert world.secrets.reads[4:] == [GENERATION[4]]  # one read, of what was unread, and nothing else
    assert world.issued(origin=sends(3)) == made_with(4) and len(world.secrets.reads) == 5  # read once, kept
    # An environment of the configuration before the rotation accepts it, as it accepts every key made with 4.
    assert accepts(listed(*stack_order(2)), made_with(4), 2)


@pytest.mark.parametrize("failure", [unreachable, denied, lambda: TimeoutError("read timed out")])
def test_when_the_first_listed_generation_stays_unread_a_key_is_made_with_the_next_one_that_is_read(failure):
    world = listed(*stack_order(3), g4=failure())
    reads = len(world.secrets.reads)
    key = world.issued(origin=sends(3))
    assert key == made_with(5) and world.secrets.reads[reads:] == [GENERATION[4]]  # tried once more, in vain
    # At most one attempt every RELOAD_EVERY_SECONDS: a flood of profile reads is not a flood of reads.
    for _ in range(5):
        assert world.issued(origin=sends(3)) == made_with(5)
    assert len(world.secrets.reads) == reads + 1
    world.now += gw.RELOAD_EVERY_SECONDS - 0.1
    assert world.issued(origin=sends(3)) == made_with(5) and len(world.secrets.reads) == reads + 1
    world.now += 0.1
    assert world.issued(origin=sends(3)) == made_with(5) and len(world.secrets.reads) == reads + 2
    # The key is the person's here, and in every environment of this configuration.
    assert accepts(world, key, 3) and accepts(listed(*stack_order(3)), key, 3)
    # What is left of the window: an environment of the configuration before the rotation does not
    # hold that generation, and refuses the key until the old environments are gone.
    assert listed(*stack_order(2)).ask(caller=key, origin=sends(2)) == DENY
    # Never with the generation the distribution sends while one of the two before it in the list is read.
    assert key != made_with(3)
    # Once the first is read, keys are made with it, and the one handed out meanwhile stays the person's.
    world.secrets.answers[GENERATION[4]] = ROTATING[GENERATION[4]]
    world.now += gw.RELOAD_EVERY_SECONDS
    assert world.issued(origin=sends(3)) == made_with(4) and accepts(world, key, 3)
    assert len(world.secrets.reads) == reads + 3


def test_no_read_is_made_for_a_key_when_the_first_listed_generation_is_read_or_is_known_not_to_exist():
    # Read: a key is made from what the environment holds.
    world = listed(*stack_order(3), g5=unreachable(), g2=unreachable())
    reads = len(world.secrets.reads)
    assert world.issued(origin=sends(3)) == made_with(4) and len(world.secrets.reads) == reads
    # Known not to exist: asked for again when its minute is over, and not before.
    values = {arn: value for arn, value in ROTATING.items() if arn != GENERATION[4]}
    world = World(values=values, arns=tuple(GENERATION[number] for number in stack_order(3)))
    reads = len(world.secrets.reads)
    assert world.issued(origin=sends(3)) == made_with(5) and len(world.secrets.reads) == reads
    world.now += gw.RECHECK_MISSING_SECONDS - 1
    assert world.issued(origin=sends(3)) == made_with(5) and len(world.secrets.reads) == reads
    world.secrets.answers[GENERATION[4]] = ROTATING[GENERATION[4]]  # it was only not there yet
    world.now += 1
    assert world.issued(origin=sends(3)) == made_with(4) and world.secrets.reads[reads:] == [GENERATION[4]]


def test_with_neither_of_the_first_two_read_a_key_is_made_with_the_generation_the_distribution_sends():
    """What stays open: a person is served, with a key of a generation that is in the distribution's configuration."""
    world = listed(*stack_order(3), g4=unreachable(), g5=unreachable())
    assert world.issued(origin=sends(3)) == made_with(3)
    assert accepts(world, made_with(3), 3) and accepts(listed(*stack_order(2)), made_with(3), 2)


def test_a_key_made_for_another_person_is_refused(world):
    mine, theirs = tokens.for_claims(PERSON), tokens.for_claims(OTHER)
    assert world.ask(token=mine, caller=KEY_2) == DENY
    assert world.ask(token=theirs, caller=KEY_1) == DENY
    # Under any generation held, and whoever it was handed to.
    for arn in ARNS:
        assert world.ask(token=mine, caller=key_of("user-2", VALUES[arn])) == DENY
    # Twins: each person with their own key.
    assert world.ask(token=mine, caller=KEY_1) == ALLOW_USER_1
    assert world.ask(token=theirs, caller=KEY_2) == {"isAuthorized": True, "context": {"subject": "user-2"}}
    # A subject that only looks like another is another person.
    for near in ("User-1", "user-1 ", "user-01", "user-1\u200b"):
        assert world.ask(token=tokens.sign({**PERSON, "sub": near}), caller=KEY_1) == DENY
        assert world.ask(token=tokens.sign({**PERSON, "sub": near}), caller=key_of(near))["isAuthorized"] is True


def test_a_subject_with_characters_outside_ascii_has_a_key_of_its_own(world):
    person = {**PERSON, "sub": WORDS}
    key = KNOWN[(VALUES[NEXT], WORDS)]
    assert world.issued(person) == key == key_of(WORDS)  # the subject as UTF-8, as the design states
    allowed = {"isAuthorized": True, "context": {"subject": WORDS}}
    assert world.ask(token=tokens.for_claims(person), caller=key) == allowed
    # A key made with another generation that is held is theirs as well.
    assert world.ask(token=tokens.for_claims(person), caller=key_of(WORDS, VALUES[PREVIOUS])) == allowed
    # The subject is not normalised: the same letters written with combining marks are another subject.
    apart = unicodedata.normalize("NFD", WORDS)
    assert apart != WORDS and unicodedata.normalize("NFC", apart) == WORDS
    assert key_of(apart) != key
    assert world.ask(token=tokens.for_claims(person), caller=key_of(apart)) == DENY
    assert world.issued({**PERSON, "sub": apart}) == key_of(apart)
    # Refused: the key of the subject cut to its ASCII letters, and of the subject in another encoding.
    assert world.ask(token=tokens.for_claims(person), caller=key_of("zlutoucky")) == DENY
    latin = hmac.new(caller_keys.derive(VALUES[NEXT].encode()), "é".encode("latin-1"), hashlib.sha256).digest()
    wrong = base64.urlsafe_b64encode(latin).decode().rstrip("=")
    assert world.issued({**PERSON, "sub": "é"}) == key_of("é") != wrong
    assert world.ask(token=tokens.sign({**PERSON, "sub": "é"}), caller=wrong) == DENY


def test_a_subject_that_is_not_valid_text_is_nobody_and_is_handed_no_key(world, caplog):
    """JSON can carry half of a surrogate pair. Nothing can be keyed on it, so it names no person."""
    half = "user-\ud83d"
    with pytest.raises(UnicodeEncodeError):
        half.encode("utf-8")
    token = tokens.sign({**PERSON, "sub": half})
    assert world.ask(token=token, caller=None, route=SESSION) == UNAUTHORIZED
    assert world.ask(token=token, caller=KEY_1) == UNAUTHORIZED
    assert "the token's subject is not text that names a person" in caplog.text
    # Twin: the whole pair is a character, and a subject like any other.
    whole = "user-\U0001f642"
    token = tokens.sign({**PERSON, "sub": whole})
    assert world.ask(token=token, caller=None, route=SESSION)["context"] == {
        "subject": whole,
        "callerKey": key_of(whole),
    }
    assert world.ask(token=token, caller=key_of(whole))["isAuthorized"] is True


# --- a dependency that fails must not become a caller's answer ------------------------------------


def test_a_start_that_cannot_read_the_secrets_does_not_fail_and_the_first_request_reads_them():
    world = World(values={arn: unreachable() for arn in ARNS}, warm=False)
    world.authorizer.warm()  # does not raise
    assert not world.origin.settled() and world.secrets.reads == list(ARNS)
    world.secrets.answers = dict(VALUES)  # Secrets Manager is back before the first caller
    assert world.ask() == ALLOW_USER_1  # no wait: the attempt at the start does not count
    assert world.secrets.reads == [*ARNS, *ARNS]
    assert world.issued() == KEY_1


def test_a_start_that_cannot_fetch_the_keys_does_not_fail_and_the_first_request_fetches_them():
    """Finding authorizer-keys-not-retried-after-failed-start: the keys' twin of the test above."""
    world = World(warm=False)
    world.keys = OSError("the issuer is unreachable")
    world.authorizer.warm()  # does not raise
    assert world.fetches == 1
    world.keys = tokens.key_set()  # the issuer is back before the first caller
    # No wait: the attempt at the start was made for nobody, and does not count against this caller.
    assert world.ask() == ALLOW_USER_1 and world.fetches == 2
    assert world.ask(route=SESSION, caller=None) == ISSUED_USER_1 and world.fetches == 2


@pytest.mark.parametrize("later", [0.0, 1.0, 3.0, 4.9])
def test_the_first_request_after_a_failed_start_fetches_whenever_it_comes_and_the_limit_holds_from_then_on(later):
    world = World(warm=False)
    world.keys = OSError("the issuer is unreachable")
    world.authorizer.warm()
    world.now += later
    # The issuer is still away: the first request fetches at once, and fails for what it found itself.
    with pytest.raises(DependencyUnavailable):
        world.ask()
    assert world.fetches == 2
    # From that request on, at most one fetch every RETRY_EMPTY_SECONDS: a flood of requests is not a flood of fetches.
    world.keys = tokens.key_set()
    world.now += verify.RETRY_EMPTY_SECONDS - 0.1
    with pytest.raises(DependencyUnavailable):
        world.ask()
    assert world.fetches == 2
    world.now += 0.1
    assert world.ask() == ALLOW_USER_1 and world.fetches == 3


def test_warming_again_does_not_fetch_again_before_its_time_and_never_delays_a_request():
    world = World(warm=False)
    keys = world.authorizer.keys
    world.keys = OSError("the issuer is unreachable")
    assert keys.warm() is False and keys.warm() is False and world.fetches == 1  # one fetch, however often it is asked
    world.now += verify.RETRY_EMPTY_SECONDS
    assert keys.warm() is False and world.fetches == 2
    # A fetch a request made counts for warming as well: no second one right behind it.
    world.now += 1
    with pytest.raises(verify.KeysUnavailable):
        keys.key(tokens.KID)
    assert world.fetches == 3
    world.now += verify.RETRY_EMPTY_SECONDS
    assert keys.warm() is False and world.fetches == 4
    world.keys = tokens.key_set()
    assert keys.key(tokens.KID) is not None and world.fetches == 5  # at once: warming never stands in a request's way


def test_with_no_secret_read_at_all_a_request_is_not_refused_but_fails_and_recovers():
    world = World(values={arn: unreachable() for arn in ARNS})
    with pytest.raises(DependencyUnavailable):
        world.ask()
    reads = len(world.secrets.reads)
    with pytest.raises(DependencyUnavailable):
        world.ask()  # at once again: no second read within the interval
    with pytest.raises(DependencyUnavailable):
        world.ask(route=SESSION, caller=None)  # and nobody is handed a key made with nothing
    assert len(world.secrets.reads) == reads
    # What can be decided without a secret still is: an empty header is never one.
    assert world.ask(origin="") == DENY and len(world.secrets.reads) == reads
    world.secrets.answers = dict(VALUES)
    world.now += gw.RELOAD_EVERY_SECONDS
    assert world.ask() == ALLOW_USER_1
    assert world.ask(origin="x" * 64) == DENY  # and now a wrong one is certain
    assert world.ask(route=SESSION, caller=None) == ISSUED_USER_1


def test_with_nothing_read_there_is_nothing_to_make_a_key_with_or_to_check_one_against():
    origin = gw.OriginSecrets(ARNS, lambda: FakeSecrets({arn: unreachable() for arn in ARNS}), clock=lambda: 0.0)
    assert origin.load(3.0) is False
    with pytest.raises(DependencyUnavailable, match="no generation of the origin secret is read"):
        origin.caller_key("user-1")
    with pytest.raises(DependencyUnavailable):
        origin.names(KEY_1, "user-1")
    assert origin.names("user-1", "user-1") is False  # not the form of a key: certain without a secret
    assert origin.names("", "user-1") is False and origin.names(None, "user-1") is False


@pytest.mark.parametrize("failure", [unreachable, denied, lambda: TimeoutError("read timed out")])
def test_with_one_generation_unread_the_others_are_served_and_no_header_is_refused_by_guess(failure):
    world = World(values={**VALUES, PREVIOUS: failure()})
    reads = len(world.secrets.reads)
    assert world.ask() == ALLOW_USER_1 and world.ask(origin=VALUES[NEXT]) == ALLOW_USER_1
    assert len(world.secrets.reads) == reads  # a header that matches costs no read
    # A header that matches none of the read ones may be the unread generation: not refused.
    with pytest.raises(DependencyUnavailable):
        world.ask(origin=VALUES[PREVIOUS])
    assert world.secrets.reads[reads:] == [PREVIOUS]  # one more attempt, of the unread one only
    with pytest.raises(DependencyUnavailable):
        world.ask(origin="x" * 64)
    assert len(world.secrets.reads) == reads + 1  # a flood of wrong headers is not a flood of reads
    world.secrets.answers[PREVIOUS] = VALUES[PREVIOUS]
    world.now += gw.RELOAD_EVERY_SECONDS
    assert world.ask(origin=VALUES[PREVIOUS]) == ALLOW_USER_1
    assert world.ask(origin="x" * 64) == DENY  # certain now, and no further read
    assert len(world.secrets.reads) == reads + 2


@pytest.mark.parametrize("failure", [unreachable, denied, lambda: TimeoutError("read timed out")])
def test_while_the_first_listed_generation_is_unread_no_key_is_refused_by_guess(failure):
    world = World(values={**VALUES, NEXT: failure()})
    reads = len(world.secrets.reads)
    by_after, by_current = key_of("user-1", VALUES[AFTER]), key_of("user-1", VALUES[CURRENT])
    # A key made with a generation that is read is the person's, and costs no read.
    assert world.ask(caller=by_after) == ALLOW_USER_1 and world.ask(caller=by_current) == ALLOW_USER_1
    assert world.ask(caller=key_of("user-1", VALUES[PREVIOUS])) == ALLOW_USER_1
    # What has not the form of a key is refused without a read: that much is certain.
    assert world.ask(caller="user-1") == DENY and world.ask(caller=by_current + " ") == DENY
    assert len(world.secrets.reads) == reads
    # A key that another execution environment made with the unread generation cannot be told from a
    # wrong one. It is not refused: one more attempt is made to read that generation, and only it.
    with pytest.raises(DependencyUnavailable):
        world.ask(caller=KEY_1)
    assert world.secrets.reads[reads:] == [NEXT]
    for wrong in (KEY_2, "A" * 43, key_of("user-1", RETIRED)):
        with pytest.raises(DependencyUnavailable):
            world.ask(caller=wrong)
    assert len(world.secrets.reads) == reads + 1  # a flood of wrong keys is not a flood of reads
    # A person is handed a key all the same, made with the next listed generation, and the attempt
    # the wrong keys caused counts for the profile read as well: no second one within the interval.
    assert world.ask(route=SESSION, caller=None)["context"] == {"subject": "user-1", "callerKey": by_after}
    assert len(world.secrets.reads) == reads + 1
    world.secrets.answers[NEXT] = VALUES[NEXT]
    world.now += gw.RELOAD_EVERY_SECONDS
    assert world.ask(caller=KEY_1) == ALLOW_USER_1  # read now: the key is the person's
    for wrong in (KEY_2, "A" * 43, key_of("user-1", RETIRED)):
        assert world.ask(caller=wrong) == DENY  # certain now, and no further read
    assert len(world.secrets.reads) == reads + 2
    # From here on a key is made with it, and the one handed out meanwhile is still the person's.
    assert world.ask(route=SESSION, caller=None) == ISSUED_USER_1 and world.ask(caller=by_after) == ALLOW_USER_1


def test_while_an_older_generation_is_unread_a_key_made_with_it_is_not_refused_by_guess():
    world = World(values={**VALUES, PREVIOUS: unreachable()})
    reads = len(world.secrets.reads)
    assert world.issued() == KEY_1 and world.ask() == ALLOW_USER_1  # the first of the list is read: no doubt
    assert len(world.secrets.reads) == reads
    older = key_of("user-1", VALUES[PREVIOUS])  # handed out before the last rotation
    with pytest.raises(DependencyUnavailable):
        world.ask(caller=older)
    assert world.secrets.reads[reads:] == [PREVIOUS]
    world.secrets.answers[PREVIOUS] = VALUES[PREVIOUS]
    world.now += gw.RELOAD_EVERY_SECONDS
    assert world.ask(caller=older) == ALLOW_USER_1


def test_a_generation_that_does_not_exist_settles_the_answer_and_is_asked_for_again_later():
    world = World(values={name: VALUES[name] for name in (AFTER, CURRENT, PREVIOUS)})  # NEXT: no such secret
    assert world.origin.settled()
    by_after = key_of("user-1", VALUES[AFTER])
    assert world.ask(origin=VALUES[NEXT]) == DENY and world.ask(caller=by_after) == ALLOW_USER_1
    # No key was ever made with a generation that does not exist: one that claims to be is refused, not failed.
    assert world.ask(caller=KEY_1) == DENY and world.issued() == by_after
    assert world.secrets.reads == list(ARNS)
    world.now += gw.RECHECK_MISSING_SECONDS - 1
    assert world.ask(origin=VALUES[NEXT]) == DENY and world.ask(caller=KEY_1) == DENY
    assert world.issued() == by_after and world.secrets.reads == list(ARNS)
    world.secrets.answers[NEXT] = VALUES[NEXT]  # it was only not there yet
    world.now += 1
    assert world.ask(caller=KEY_1) == ALLOW_USER_1  # asked for again when due, by a key as by an origin header
    assert world.secrets.reads == [*ARNS, NEXT]
    assert world.ask(origin=VALUES[NEXT]) == ALLOW_USER_1 and world.issued() == KEY_1
    assert world.ask(caller=by_after) == ALLOW_USER_1  # the key handed out before stays good


def test_reading_the_secrets_stops_at_its_time_budget():
    world = World(warm=False)

    def slow(SecretId: str) -> dict[str, Any]:  # noqa: N803
        world.secrets.reads.append(SecretId)
        world.now += 2.0  # a read that takes its two timeouts
        return {"SecretString": VALUES[SecretId]}

    world.secrets.get_secret_value = slow  # type: ignore[method-assign]
    # In list order: the generation keys are made with is the first that is read.
    assert world.origin.load(3.0) is False and world.secrets.reads == [NEXT, AFTER]
    assert world.origin.caller_key("user-1") == KEY_1 and world.secrets.reads == [NEXT, AFTER]
    assert world.origin.load(3.0) is True and world.secrets.reads == [NEXT, AFTER, CURRENT, PREVIOUS]


def test_a_client_that_cannot_be_made_is_a_failed_read_and_not_an_error():
    def no_client() -> Any:
        raise RuntimeError("no credentials")

    origin = gw.OriginSecrets(ARNS, no_client, clock=lambda: 0.0)
    assert origin.load(3.0) is False
    with pytest.raises(DependencyUnavailable):
        origin.accepts(VALUES[CURRENT])
    assert origin.accepts("") is False


def test_keys_already_held_are_used_while_the_issuer_cannot_be_reached(world):
    assert world.ask() == ALLOW_USER_1
    world.keys = OSError("the issuer is unreachable")
    world.now += verify.CACHE_SECONDS + 1  # due for a refresh, which fails
    assert world.ask() == ALLOW_USER_1 and world.fetches == 2
    assert world.ask(token="garbage") == UNAUTHORIZED  # and a bad token is still a bad token


def test_with_no_key_at_all_a_request_is_not_refused_but_fails_and_recovers():
    world = World(warm=False)
    world.keys = OSError("the issuer is unreachable")
    world.authorizer.warm()  # does not raise
    with pytest.raises(DependencyUnavailable):
        world.ask()
    with pytest.raises(DependencyUnavailable):
        world.ask(route=SESSION, caller=None)
    # Nothing that needs no key is affected.
    assert world.ask(origin="x" * 64) == DENY
    assert world.ask(token=None) == UNAUTHORIZED
    assert world.ask(token=None, caller=None, route=HEALTH)["isAuthorized"] is True
    world.keys = tokens.key_set()
    world.now += verify.RETRY_EMPTY_SECONDS
    assert world.ask() == ALLOW_USER_1


def test_keys_older_than_their_limit_are_not_last_known_good(world):
    world.keys = OSError("the issuer is unreachable")
    world.now += verify.MAX_KEY_AGE_SECONDS
    with pytest.raises(DependencyUnavailable):
        world.ask()


def test_warming_the_keys_fetches_once_and_says_whether_there_are_any():
    world = World(warm=False)
    keys = world.authorizer.keys
    assert keys.warm() is True and keys.warm() is True and world.fetches == 1
    failing = KeySet(JWKS_URL, fetch=lambda url: (_ for _ in ()).throw(OSError("down")), clock=lambda: 0.0)
    assert failing.warm() is False


# --- what is logged -------------------------------------------------------------------------------


def test_no_secret_no_origin_header_no_token_and_no_caller_key_reaches_a_log_record(caplog):
    caplog.set_level(logging.DEBUG)
    world = World(values={**VALUES, PREVIOUS: denied()})
    token = tokens.for_claims(PERSON)
    bad = tokens.sign(PERSON, aud="another-client")
    forged = "forged-caller-value"
    guessed = "g" * 43
    world.ask()
    assert world.issued() == KEY_1
    assert world.issued(OTHER) == KEY_2
    world.ask(token=bad)
    world.ask(caller=forged)
    for unknown in (KEY_2, guessed):  # somebody else's key, and a value of that form: a generation is unread
        with pytest.raises(DependencyUnavailable):
            world.ask(caller=unknown)
    world.ask(token=None)
    world.ask(token=None, caller=None, route=HEALTH)
    with pytest.raises(DependencyUnavailable):
        world.ask(origin=RETIRED)
    world.secrets.answers[PREVIOUS] = VALUES[PREVIOUS]
    world.now += gw.RELOAD_EVERY_SECONDS
    world.ask(origin=RETIRED)
    assert world.ask(caller=guessed) == DENY and world.ask(caller=KEY_2) == DENY
    text = "\n".join(record.getMessage() for record in caplog.records)
    held = [key_of(subject, VALUES[arn]) for subject in ("user-1", "user-2") for arn in ARNS]
    for kept_out in (*VALUES.values(), RETIRED, token, bad, forged, guessed, *held):
        assert kept_out not in text
    for record in caplog.records:  # nor as an argument that a handler could format later
        assert not any(kept_out in repr(record.args) for kept_out in (*VALUES.values(), token, guessed, *held))
    for arn in ARNS:  # nor the key that caller keys are made with
        derived = caller_keys.derive(VALUES[arn].encode())
        assert derived.hex() not in text and base64.b64encode(derived).decode() not in text
    # What is there: the decision, the route, the request id, and the subject of a verified token.
    assert "Accepted. subject=user-1" in text and "request=request-1" in text and f"route={DATA}" in text
    assert f"Accepted, and a caller key made. subject=user-1 route={SESSION} request=request-1" in text
    assert "Accepted, and a caller key made. subject=user-2" in text
    assert "the origin header is not accepted" in text
    assert "x-portal-caller is not the caller key of the token's subject. subject=user-1" in text
    # The generation that could not be read is named by its place in the list (the fourth: the one
    # before the one the distribution sends), and by nothing that is read from the list.
    assert (
        "Origin secret in place 4 of 4 of PORTAL_ORIGIN_SECRET_ARNS (in the stack's order: the generation before "
        "the one the distribution sends) could not be read (AccessDeniedException)"
    ) in text
    for record in caplog.records:
        for arn in ARNS:
            for kept_out in (arn, arn.rsplit(":", 1)[-1], "origin-verify", "agenticai-portal-nonprod"):
                assert kept_out not in record.getMessage() and kept_out not in repr(record.args)


# What the stack puts in each place of the list, in the words a log line uses. Written out here, and
# not read from the module, so that the module is held to them.
PLACE_WORDS = (
    "the generation after the one the distribution sends",
    "the second generation after the one the distribution sends",
    "the generation the distribution sends",
    "the generation before the one the distribution sends",
)


@pytest.mark.parametrize(
    ("place", "answer", "level", "said"),
    [
        (0, not_found(), logging.ERROR, "is not there (ResourceNotFoundException). It is asked for again in a minute"),
        (1, denied(), logging.WARNING, "could not be read (AccessDeniedException)"),
        (2, unreachable(), logging.WARNING, "could not be read (EndpointConnectionError)"),
        (3, "short", logging.ERROR, "does not hold a usable value: it must be 32 to 512 printable characters"),
        (3, None, logging.ERROR, "does not hold a usable value: it must be 32 to 512 printable characters"),
    ],
)
def test_a_generation_that_cannot_be_used_is_named_by_its_place_and_never_by_its_arn_or_its_name(
    place, answer, level, said, caplog
):
    """What an operator needs is which of the listed generations it is. The secret's name is not logged."""
    caplog.set_level(logging.DEBUG)
    arn = ARNS[place]
    World(values={**VALUES, arn: answer})
    about = [record for record in caplog.records if record.getMessage().startswith("Origin secret ")]
    assert [record.levelno for record in about] == [level]
    assert about[0].getMessage() == (
        f"Origin secret in place {place + 1} of 4 of PORTAL_ORIGIN_SECRET_ARNS "
        f"(in the stack's order: {PLACE_WORDS[place]}) {said}"
    )
    # Neither the ARN, nor its last part (the secret's name), nor a piece of either: in no record, and in
    # no argument that a handler could format later.
    name = arn.rsplit(":", 1)[-1]
    account, generation = arn.split(":")[4], name.rsplit("/", 1)[-1]
    for record in caplog.records:
        for kept_out in (arn, name, "origin-verify", "agenticai-portal-nonprod", account, generation):
            assert kept_out not in record.getMessage() and kept_out not in repr(record.args)
    # The twin: with every generation there and usable, no such line is written.
    caplog.clear()
    World()
    assert not [record for record in caplog.records if record.getMessage().startswith("Origin secret ")]


def test_the_words_for_a_place_are_the_order_the_stack_writes_the_list_in():
    """The first place is the generation after the one the distribution sends, and so on: as the stack lists them."""
    assert gw.PLACES == PLACE_WORDS
    assert [gw.place_words(place, 4) for place in range(4)] == [
        f"in place {place + 1} of 4 of PORTAL_ORIGIN_SECRET_ARNS (in the stack's order: {words})"
        for place, words in enumerate(PLACE_WORDS)
    ]
    # While the distribution sends its first generation there is none before it, and the list has three.
    assert gw.place_words(2, 3) == (
        "in place 3 of 3 of PORTAL_ORIGIN_SECRET_ARNS (in the stack's order: the generation the distribution sends)"
    )
    # A place the stack does not write says so, and nothing fails.
    assert gw.place_words(4, 5).endswith("(in the stack's order: a generation the stack does not list)")
    # The order is the stack's (N+1, N+2, N, N-1), where the infrastructure package is beside this copy.
    construct = ROOT.parents[2] / "packages" / "agent-factory-portal" / "src" / "portal-origin-secret-construct.ts"
    if construct.is_file():
        assert (
            "return [generation + 1, generation + 2, generation, generation - 1].filter((g) => g > 0);"
            in construct.read_text(encoding="utf-8")
        )


# --- the entry point ------------------------------------------------------------------------------

ENV = {**BASE_ENV, "PORTAL_ORIGIN_SECRET_ARNS": json.dumps(list(ARNS))}


@pytest.fixture
def entry(monkeypatch):
    """The module's own instance, with Secrets Manager replaced. The key set is the test issuer's (conftest)."""
    secrets = FakeSecrets()
    monkeypatch.setattr(gw, "secrets_client", lambda region: secrets)
    monkeypatch.setattr(gw, "_authorizer", None)
    monkeypatch.setenv("PORTAL_ORIGIN_SECRET_ARNS", ENV["PORTAL_ORIGIN_SECRET_ARNS"])
    monkeypatch.delenv("PORTAL_SESSION_ROUTE_KEY", raising=False)
    monkeypatch.delenv("PORTAL_HEALTH_ROUTE_KEY", raising=False)
    return secrets


def bearer(claims: dict[str, Any]) -> str:
    return f"Bearer {tokens.for_claims(claims)}"


def request(route: str = DATA, **changes: Any) -> dict[str, Any]:
    """A request as the gateway hands it over. A header set to ``None`` is left out."""
    headers = {
        "x-origin-verify": VALUES[CURRENT],
        "authorization": bearer(PERSON),
        "x-portal-caller": KEY_1,
        **changes,
    }
    return event(route, {name: value for name, value in headers.items() if value is not None})


def test_the_entry_point_reads_everything_at_the_start_and_answers(entry, issuer_keys):
    gw.warm()
    assert entry.reads == list(ARNS) and issuer_keys.fetched == [JWKS_URL]
    assert gw.lambda_handler(request(), None) == ALLOW_USER_1
    assert gw.lambda_handler(request(**{"x-portal-caller": KEY_2}), None) == DENY
    assert gw.lambda_handler(request(**{"x-portal-caller": "user-1"}), None) == DENY  # the subject is not the key
    assert gw.lambda_handler(request(authorization="Bearer garbage"), None) == UNAUTHORIZED
    # The three modes, by the route key: the session route hands out the key, the health route asks for neither.
    assert gw.lambda_handler(request(SESSION, **{"x-portal-caller": None}), None) == ISSUED_USER_1
    assert gw.lambda_handler(request(HEALTH, authorization=None, **{"x-portal-caller": None}), None) == {
        "isAuthorized": True,
        "context": {"subject": "-"},
    }
    assert entry.reads == list(ARNS) and issuer_keys.fetched == [JWKS_URL]  # nothing is read per request


def test_the_entry_point_takes_the_session_route_and_the_order_of_the_generations_from_its_environment(
    entry, monkeypatch
):
    monkeypatch.setenv("PORTAL_SESSION_ROUTE_KEY", "GET /api/v1/profile")
    monkeypatch.setenv("PORTAL_ORIGIN_SECRET_ARNS", json.dumps([CURRENT, NEXT, PREVIOUS]))
    gw.warm()
    assert entry.reads == [CURRENT, NEXT, PREVIOUS]
    made = gw.lambda_handler(request("GET /api/v1/profile", **{"x-portal-caller": None}), None)
    assert made == {"isAuthorized": True, "context": {"subject": "user-1", "callerKey": key_of("user-1", "c" * 64)}}
    # The default session route is then a route like any other.
    assert gw.lambda_handler(request(SESSION, **{"x-portal-caller": None}), None) == DENY
    assert gw.lambda_handler(request(SESSION), None) == ALLOW_USER_1


def test_the_entry_point_fails_only_when_it_holds_nothing_to_decide_with(entry, issuer_keys):
    entry.answers = {arn: unreachable() for arn in ARNS}
    gw.warm()
    with pytest.raises(DependencyUnavailable):
        gw.lambda_handler(request(), None)
    with pytest.raises(DependencyUnavailable):
        gw.lambda_handler(request(SESSION, **{"x-portal-caller": None}), None)
    entry.answers = dict(VALUES)
    gw.get_authorizer().secrets._attempted_at = None  # as after the interval
    assert gw.lambda_handler(request(), None) == ALLOW_USER_1


def test_the_entry_point_fetches_the_keys_for_its_first_request_after_a_start_that_could_not(entry, issuer_keys):
    def down(url: str) -> dict[str, Any]:
        raise OSError("the issuer is unreachable")

    issuer_keys.answer[0] = down
    gw.warm()  # logged, not raised
    assert issuer_keys.fetched == [JWKS_URL]
    issuer_keys.answer[0] = lambda url: tokens.key_set()
    # Milliseconds later, on the real clock: the request that caused the start is served.
    assert gw.lambda_handler(request(), None) == ALLOW_USER_1
    assert issuer_keys.fetched == [JWKS_URL, JWKS_URL]


def test_a_start_with_a_rejected_configuration_does_not_raise_and_each_request_names_the_variable(
    entry, monkeypatch, caplog
):
    monkeypatch.delenv("PORTAL_ORIGIN_SECRET_ARNS")
    gw.warm()  # logged, not raised
    assert "PORTAL_ORIGIN_SECRET_ARNS is not set" in caplog.text
    with pytest.raises(ConfigError, match="PORTAL_ORIGIN_SECRET_ARNS is not set"):
        gw.lambda_handler(request(), None)
    with pytest.raises(ConfigError, match="PORTAL_ORIGIN_SECRET_ARNS is not set"):
        gw.lambda_handler(request(SESSION, **{"x-portal-caller": None}), None)
    monkeypatch.setenv("PORTAL_ORIGIN_SECRET_ARNS", ENV["PORTAL_ORIGIN_SECRET_ARNS"])
    assert gw.lambda_handler(request(), None) == ALLOW_USER_1  # the twin


def test_the_secrets_client_makes_one_attempt_with_short_timeouts():
    client = gw.secrets_client(REGION)
    assert client.meta.region_name == REGION and client.meta.service_model.service_name == "secretsmanager"
    settings = client.meta.config
    assert (settings.connect_timeout, settings.read_timeout) == (1, 1)
    assert settings.retries["total_max_attempts"] == 1
    # The worst request: one more pass over the secrets and one fetch of the keys, inside the
    # function timeout the infrastructure sets (8 s) and the gateway's own limit (10 s). A request
    # makes one pass at most, also when it asks about the origin header and then about the caller key.
    one_read = gw.CONNECT_TIMEOUT_SECONDS + gw.READ_TIMEOUT_SECONDS
    assert gw.RELOAD_SECONDS + one_read + verify.FETCH_TIMEOUT_SECONDS < 8
    assert gw.WARM_SECONDS + one_read + verify.FETCH_TIMEOUT_SECONDS < 10  # the Init phase


def test_one_request_makes_one_more_pass_over_the_secrets_at_most():
    """The origin header and the caller key are both asked of the secrets: the second question reads nothing again."""
    world = World(values={**VALUES, NEXT: unreachable(), PREVIOUS: unreachable()})
    reads = len(world.secrets.reads)
    with pytest.raises(DependencyUnavailable):
        world.ask(caller=KEY_1)  # the origin header matches a read generation, the key none
    assert world.secrets.reads[reads:] == [NEXT, PREVIOUS]
    with pytest.raises(DependencyUnavailable):
        world.ask(origin=VALUES[NEXT], caller=KEY_1)  # neither matches: still no second pass in the interval
    assert len(world.secrets.reads) == reads + 2
    world.now += gw.RELOAD_EVERY_SECONDS
    with pytest.raises(DependencyUnavailable):
        world.ask(origin=VALUES[NEXT], caller=KEY_1)
    assert len(world.secrets.reads) == reads + 4  # one pass for the request, not one for each question


def test_the_handler_loads_no_web_framework_and_is_in_the_bundle():
    script = (
        "import sys, authorizer_handler\n"
        "assert callable(authorizer_handler.handler)\n"
        "loaded = sorted(m for m in sys.modules if m.split('.')[0] in ('fastapi', 'starlette', 'mangum', 'pydantic')"
        " or m.startswith(('portal_api.actions', 'portal_api.app', 'portal_api.service', 'portal_api.aws',"
        " 'portal_api.routes')))\n"
        "assert not loaded, loaded\n"
        "assert 'portal_api.identity.caller_key' in sys.modules\n"
        "print('ok')\n"
    )
    result = subprocess.run([sys.executable, "-c", script], cwd=ROOT, capture_output=True, text=True, check=False)  # noqa: S603
    assert result.returncode == 0 and result.stdout.strip() == "ok", result.stderr
    copied = next(line for line in (ROOT / "build.sh").read_text().splitlines() if line.startswith("cp handler.py"))
    assert "authorizer_handler.py" in copied.split()
    # The functions behind it do not load the authorizer.
    script = "import sys, handler\nassert 'portal_api.identity.gateway_authorizer' not in sys.modules\nprint('ok')\n"
    result = subprocess.run([sys.executable, "-c", script], cwd=ROOT, capture_output=True, text=True, check=False)  # noqa: S603
    assert result.returncode == 0 and result.stdout.strip() == "ok", result.stderr
    # The rules of the key need nothing but the standard library: no SDK, no token library.
    script = (
        "import sys\nfrom portal_api.identity import caller_key\n"
        "outside = sorted(m for m in sys.modules if m.split('.')[0] in ('jwt', 'boto3', 'botocore', 'cryptography'))\n"
        "assert not outside, outside\nprint('ok')\n"
    )
    result = subprocess.run([sys.executable, "-c", script], cwd=ROOT, capture_output=True, text=True, check=False)  # noqa: S603
    assert result.returncode == 0 and result.stdout.strip() == "ok", result.stderr


# --- settings -------------------------------------------------------------------------------------


def test_the_authorizers_settings():
    settings = load_authorizer_settings(ENV)
    assert settings.origin_secret_arns == ARNS and settings.origin_secret_region == REGION
    assert settings.identity_provider == "cognito" and settings.token == COGNITO
    assert settings.health_route_key == config.DEFAULT_HEALTH_ROUTE_KEY == HEALTH
    assert settings.session_route_key == config.DEFAULT_SESSION_ROUTE_KEY == SESSION
    assert load_authorizer_settings({**ENV, "PORTAL_HEALTH_ROUTE_KEY": "GET /health"}).health_route_key == "GET /health"
    moved = load_authorizer_settings({**ENV, "PORTAL_SESSION_ROUTE_KEY": " GET /api/v1/profile "})
    assert (moved.session_route_key, moved.health_route_key) == ("GET /api/v1/profile", HEALTH)
    assert load_authorizer_settings({**ENV, "PORTAL_SESSION_ROUTE_KEY": ""}).session_route_key == SESSION
    one = load_authorizer_settings({**ENV, "PORTAL_ORIGIN_SECRET_ARNS": json.dumps([CURRENT])})
    assert one.origin_secret_arns == (CURRENT,)
    # The generations are kept in the order they are given, which is the stack's and not by age:
    # nothing sorts them. Four from the second generation on, three at the first.
    assert len(ARNS) == config.MAX_ORIGIN_SECRETS == 4
    for numbers in ((3, 4, 2, 1), (2, 3, 1), (4, 3, 2, 1), (1, 2, 3), (2, 1, 3)):
        order = [ARN % number for number in numbers]
        given = load_authorizer_settings({**ENV, "PORTAL_ORIGIN_SECRET_ARNS": json.dumps(order)})
        assert given.origin_secret_arns == tuple(order)
    # It needs no more than this: no registry, no cells, no group map.
    needed = (
        "PORTAL_IDENTITY_PROVIDER",
        "PORTAL_JWT_ISSUER",
        "PORTAL_JWT_AUDIENCE",
        "PORTAL_ORIGIN_SECRET_ARNS",
    )
    assert load_authorizer_settings({name: ENV[name] for name in needed}) == settings
    entra = {
        "PORTAL_IDENTITY_PROVIDER": "entra",
        "PORTAL_JWT_ISSUER": ENTRA_ISSUER,
        "PORTAL_JWT_AUDIENCE": '["api://portal"]',
        "PORTAL_JWKS_URL": ENTRA.jwks_url,
        "PORTAL_ORIGIN_SECRET_ARNS": ENV["PORTAL_ORIGIN_SECRET_ARNS"],
    }
    assert load_authorizer_settings(entra).token == ENTRA


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        ({"PORTAL_ORIGIN_SECRET_ARNS": ""}, "PORTAL_ORIGIN_SECRET_ARNS is not set"),
        ({"PORTAL_ORIGIN_SECRET_ARNS": "[]"}, "PORTAL_ORIGIN_SECRET_ARNS must be a JSON list"),
        ({"PORTAL_ORIGIN_SECRET_ARNS": json.dumps(CURRENT)}, "PORTAL_ORIGIN_SECRET_ARNS must be a JSON list"),
        ({"PORTAL_ORIGIN_SECRET_ARNS": json.dumps([CURRENT, CURRENT])}, "different"),
        ({"PORTAL_ORIGIN_SECRET_ARNS": json.dumps([ARN % g for g in range(1, 6)])}, "one to 4"),
        ({"PORTAL_ORIGIN_SECRET_ARNS": json.dumps(["agenticai-portal-nonprod/origin-verify/g1"])}, "secret ARNs"),
        ({"PORTAL_ORIGIN_SECRET_ARNS": json.dumps([CURRENT.replace("secretsmanager", "ssm")])}, "secret ARNs"),
        ({"PORTAL_ORIGIN_SECRET_ARNS": json.dumps([CURRENT, NEXT.replace(REGION, "us-east-1")])}, "one Region"),
        ({"PORTAL_ORIGIN_SECRET_ARNS": "not json"}, "not valid JSON"),
        ({"PORTAL_HEALTH_ROUTE_KEY": "/api/v1/health"}, "PORTAL_HEALTH_ROUTE_KEY"),
        ({"PORTAL_HEALTH_ROUTE_KEY": "POST /api/v1/health"}, "PORTAL_HEALTH_ROUTE_KEY"),
        ({"PORTAL_HEALTH_ROUTE_KEY": "$default"}, "PORTAL_HEALTH_ROUTE_KEY"),
        ({"PORTAL_SESSION_ROUTE_KEY": "/api/v1/users/me"}, "PORTAL_SESSION_ROUTE_KEY must be a route key"),
        ({"PORTAL_SESSION_ROUTE_KEY": "POST /api/v1/users/me"}, "PORTAL_SESSION_ROUTE_KEY must be a route key"),
        ({"PORTAL_SESSION_ROUTE_KEY": "GET /api/v1/{proxy+}"}, "PORTAL_SESSION_ROUTE_KEY must be a route key"),
        ({"PORTAL_SESSION_ROUTE_KEY": "$default"}, "PORTAL_SESSION_ROUTE_KEY must be a route key"),
        ({"PORTAL_SESSION_ROUTE_KEY": "GET /api/v1/users/me GET /api/v1/x"}, "PORTAL_SESSION_ROUTE_KEY must be a"),
        # One route key cannot be asked two things: the health route is asked for no token.
        ({"PORTAL_SESSION_ROUTE_KEY": HEALTH}, "must name different routes"),
        (
            {"PORTAL_SESSION_ROUTE_KEY": "GET /api/v1/x", "PORTAL_HEALTH_ROUTE_KEY": "GET /api/v1/x"},
            "must name different routes",
        ),
        ({"PORTAL_HEALTH_ROUTE_KEY": SESSION}, "must name different routes"),
        ({"PORTAL_IDENTITY_PROVIDER": "other"}, "PORTAL_IDENTITY_PROVIDER"),
        ({"PORTAL_JWT_ISSUER": ""}, "PORTAL_JWT_ISSUER is not set"),
        ({"PORTAL_JWT_AUDIENCE": ""}, "PORTAL_JWT_AUDIENCE is not set"),
        ({"PORTAL_JWKS_URL": "https://keys.example.com/jwks.json"}, "PORTAL_JWKS_URL"),
    ],
)
def test_a_malformed_setting_is_a_configuration_error_that_names_the_variable(changes, message):
    with pytest.raises(ConfigError, match=message):
        load_authorizer_settings({**ENV, **changes})
    assert load_authorizer_settings(ENV)  # the twin


def test_local_development_identity_is_no_way_around_the_token_settings():
    """The header identity of local development does not exist for the authorizer: it always needs the issuer."""
    bare = {"PORTAL_IDENTITY_PROVIDER": "cognito", "PORTAL_ORIGIN_SECRET_ARNS": ENV["PORTAL_ORIGIN_SECRET_ARNS"]}
    with pytest.raises(ConfigError, match="PORTAL_JWT_ISSUER is not set"):
        load_authorizer_settings({**bare, "PORTAL_DEV_AUTH": "1"})


# --- what the other areas read of this package, and what the documents say ---------------------------


def test_the_names_the_stack_the_web_and_the_live_tests_read_are_where_they_read_them():
    """The infrastructure's conformance suite and the live tests read these lines from the sources.

    A change here is a change of the contract between the areas
    (``deploy/designs/caller-key.md``): it fails here first.
    """
    package = ROOT / "portal_api"
    verify_source = (package / "identity" / "verify.py").read_text()
    authorizer = (package / "identity" / "gateway_authorizer.py").read_text()
    settings = (package / "config.py").read_text()
    assert 'CALLER_HEADER = "x-portal-caller"' in verify_source.splitlines()
    assert 'ORIGIN_HEADER = "x-origin-verify"' in authorizer.splitlines()
    assert "CALLER_HEADER = tokens.CALLER_HEADER" in authorizer.splitlines()
    assert '_SHAPE = re.compile(r"[A-Za-z0-9_-]{43}", re.ASCII)' in (package / "identity" / "caller_key.py").read_text()
    assert "caller_key=issued_caller_key(request)" in (package / "routes" / "users.py").read_text()
    assert 'DEFAULT_HEALTH_ROUTE_KEY = "GET /api/v1/health"' in settings.splitlines()
    assert 'DEFAULT_SESSION_ROUTE_KEY = "GET /api/v1/users/me"' in settings.splitlines()
    assert "MAX_ORIGIN_SECRETS = 4" in settings.splitlines()
    # The names of the authorizer's context: the access log reads the first, the read function the second.
    assert (gw.SUBJECT_FIELD, gw.CALLER_KEY_FIELD) == ("subject", "callerKey")
    assert (gw.ORIGIN_HEADER, gw.CALLER_HEADER, verify.CALLER_HEADER) == (
        "x-origin-verify",
        "x-portal-caller",
        "x-portal-caller",
    )
    # Every variable the stack hands the function is one its loader reads.
    loader = settings[settings.index("def load_authorizer_settings(") : settings.index("def dev_auth_enabled(")]
    for name in ("PORTAL_HEALTH_ROUTE_KEY", "PORTAL_SESSION_ROUTE_KEY", "PORTAL_ORIGIN_SECRET_ARNS"):
        assert f'"{name}"' in loader, name


def test_what_the_documents_say_about_the_caller_key():
    def document(name: str) -> str:
        return " ".join((ROOT / name).read_text(encoding="utf-8").split())

    readme = document("README.md")
    for said in (
        # The value, and that it is not the subject.
        'HMAC-SHA256(key = secret_g bytes (UTF-8), msg = "agent-factory-portal/caller-key/v1")',
        "base64url without padding",
        "43 characters",
        "It does not contain the subject",
        # Who is asked what.
        "| `PortalOrigin` | `GET /api/v1/health` |",
        "| `PortalSession` | `GET /api/v1/users/me` only |",
        "| `PortalCaller` | every other route |",
        "`PORTAL_SESSION_ROUTE_KEY`",
        "No caller header is required or read",
        # Byte for byte.
        "Nothing is trimmed and no case is folded",
        # Made with the first of the list, accepted for any that is held.
        "the generation after the one the distribution sends, the one after that, the one the distribution sends, "
        "the one before",
        "made with the first generation of that list that the function has read",
        "A key made with any generation the function holds is accepted",
        "one more attempt is made to read it before a key is made with the next listed one that is read",
        "is accepted by old and new environments alike",
        "until the third rotation after it was handed out",
        "up to four accepted keys",
        # The profile hands it out, and nothing is decided on it.
        "`caller_key: string | null`",
        "`requestContext.authorizer.lambda.callerKey`",
        "This is not an authorization decision",
        "`Cache-Control: no-store`",
        # What stays open.
        "A person who is signed in and in no persona group is handed no key",
        "It never logs the origin header, a secret value, a token, or a caller key",
        # A generation it could not use is named by its place in the list, as the function's log lines do.
        "names the generation by its place in `PORTAL_ORIGIN_SECRET_ARNS` and by what the stack puts in that place",
        f'"{gw.place_words(2, 4)}"',
        "It holds neither the secret's ARN nor its name",
    ):
        assert said in readme, said
    for gone in (
        "equal to the token's subject",
        "names the token's subject",
        "name the token's subject",
        "differs from the token's subject",
        "The order does not matter",
        "must equal `sub`",
        "newest first; `PORTAL_HEALTH_ROUTE_KEY`",
        "ordered newest first",
        "the one before and the one after",
        "three accepted keys",
    ):
        assert gone not in readme, gone
    # The sources say the same of the list as the documents do.
    for source in ("portal_api/config.py", "portal_api/identity/gateway_authorizer.py"):
        text = document(source)
        assert "newest first" not in text and "newest generation" not in text, source
        assert "the generation after the one the distribution sends" in text.replace("# ", ""), source
    for name in ("ACTIONS_CONTRACT.md", "CONTAINMENT_CONTRACT.md"):
        contract = document(name)
        assert "carries `X-Portal-Caller`, the caller key that `GET /users/me` handed to the person" in contract, name
        assert "equal to the subject of that token" not in contract, name
    iam = document("IAM_ACTIONS.md")
    assert "and makes the caller keys from them" in iam
    assert "No new secret and no new permission" in iam
