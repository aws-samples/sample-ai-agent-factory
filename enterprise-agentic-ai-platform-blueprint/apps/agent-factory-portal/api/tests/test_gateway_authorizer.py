# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0
"""The gateway authorizer: the origin secret, the token, and the caller header.

Every refusal has a twin that is accepted. Secrets Manager is a hand-written
fake, tokens are signed in the test, and the clock is the test's. Nothing
touches the network.
"""

from __future__ import annotations

import json
import logging
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import pytest
from botocore.exceptions import ClientError, EndpointConnectionError

from portal_api import config
from portal_api.config import AuthorizerSettings, ConfigError, TokenSettings, load_authorizer_settings
from portal_api.identity import gateway_authorizer as gw
from portal_api.identity import verify
from portal_api.identity.gateway_authorizer import DENY, UNAUTHORIZED, DependencyUnavailable, GatewayAuthorizer
from portal_api.identity.verify import KeySet
from tests import tokens
from tests.conftest import BASE_ENV

ROOT = Path(__file__).resolve().parent.parent
REGION = "eu-west-1"
ARN = f"arn:aws:secretsmanager:{REGION}:111111111111:secret:agenticai-portal-nonprod/origin-verify/g%d"
PREVIOUS, CURRENT, NEXT = ARN % 1, ARN % 2, ARN % 3
ARNS = (PREVIOUS, CURRENT, NEXT)
# What the stack generates: 64 characters without punctuation.
VALUES = {PREVIOUS: "p" * 64, CURRENT: "c" * 64, NEXT: "n" * 64}
RETIRED = "r" * 64  # a generation no longer listed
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
DATA = "GET /api/v1/{proxy+}"
PERSON = {"sub": "user-1", "email": "ana@example.com", "cognito:groups": ["devs"]}
ALLOW_USER_1 = {"isAuthorized": True, "context": {"subject": "user-1"}}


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
        caller: str | None = "user-1",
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


def event(route: str, headers: dict[str, str]) -> dict[str, Any]:
    """What API Gateway sends an HTTP API Lambda authorizer (payload format 2.0)."""
    method, path = route.split(" ", 1)
    return {
        "version": "2.0",
        "type": "REQUEST",
        "routeArn": f"arn:aws:execute-api:{REGION}:111111111111:api/$default/{method}{path}",
        "identitySource": [headers.get(name, "") for name in ("x-origin-verify", "authorization", "x-portal-caller")],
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


# --- the three questions, each with its twin --------------------------------------------------------


def test_the_origin_secret_a_good_token_and_the_matching_caller_header_are_accepted(world):
    assert world.ask() == ALLOW_USER_1
    assert world.secrets.reads == list(ARNS)  # each generation read once, when the environment started
    assert world.ask() == ALLOW_USER_1 and world.secrets.reads == list(ARNS)  # and never again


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
        None,
    ],
)
def test_any_other_origin_header_is_refused_whatever_the_token(world, presented):
    assert world.ask(origin=presented) == DENY
    assert world.ask(origin=presented, route=HEALTH) == DENY
    assert world.ask() == ALLOW_USER_1  # the twin


def test_a_secret_that_holds_no_usable_value_never_makes_an_empty_header_match(caplog):
    """A generation whose secret is empty or short is treated as not there, and says so."""
    world = World(values={PREVIOUS: "", CURRENT: VALUES[CURRENT], NEXT: "short"})
    assert world.ask(origin="") == DENY and world.ask(origin="short") == DENY
    assert world.ask() == ALLOW_USER_1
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
    assert world.ask() == ALLOW_USER_1  # the twin


def test_a_data_route_needs_a_token_even_with_the_origin_secret(world):
    assert world.ask(token=None) == UNAUTHORIZED
    assert world.ask(token=None, authorization="Basic dXNlcjpwYXNz") == UNAUTHORIZED
    assert world.ask(token=None, authorization=tokens.for_claims(PERSON)) == UNAUTHORIZED  # no scheme
    assert world.ask(token=None, authorization=f"bearer {tokens.for_claims(PERSON)}") == ALLOW_USER_1


def test_a_subject_that_is_not_a_string_is_not_a_caller(world):
    assert world.ask(token=tokens.sign({**PERSON, "sub": 7}), caller="7") == UNAUTHORIZED
    assert world.ask(token=tokens.sign({**PERSON, "sub": ""}), caller="") == UNAUTHORIZED
    assert world.ask(token=tokens.sign({**PERSON, "sub": "7"}), caller="7")["isAuthorized"] is True


@pytest.mark.parametrize("caller", ["user-2", "", None, "USER-1", "user-1,user-1", "user-1x", "user-"])
def test_a_caller_header_that_is_not_the_tokens_subject_is_refused(world, caller):
    assert world.ask(caller=caller) == DENY
    assert world.ask(caller="user-1") == ALLOW_USER_1  # the twin
    assert world.ask(caller=" user-1 ") == ALLOW_USER_1  # white space around a header value means nothing


def test_the_subject_is_sub_for_cognito_and_oid_for_entra():
    both = {"sub": "pairwise-sub", "oid": "oid-1", "preferred_username": "ana@example.com"}
    entra = World(token=ENTRA)
    token = tokens.sign(both, iss=ENTRA_ISSUER, aud="api://portal", token_use=...)
    assert entra.ask(token=token, caller="oid-1") == {"isAuthorized": True, "context": {"subject": "oid-1"}}
    assert entra.ask(token=token, caller="pairwise-sub") == DENY
    cognito = World()
    token = tokens.sign({**PERSON, **both})
    assert cognito.ask(token=token, caller="pairwise-sub")["context"] == {"subject": "pairwise-sub"}
    assert cognito.ask(token=token, caller="oid-1") == DENY
    # A token of the other issuer is nobody's.
    assert entra.ask(token=tokens.sign(PERSON), caller="user-1") == UNAUTHORIZED


def test_the_health_route_needs_the_origin_secret_and_nothing_else(world):
    allowed = {"isAuthorized": True, "context": {"subject": "-"}}
    assert world.ask(token=None, caller=None, route=HEALTH) == allowed
    assert world.ask(token="garbage", caller="anyone", route=HEALTH) == allowed  # neither is looked at
    assert world.ask(origin="x" * 64, token=None, caller=None, route=HEALTH) == DENY
    # Only that exact route key: the same request on a data route is refused.
    assert world.ask(token=None, caller=None, route=DATA) == UNAUTHORIZED
    assert world.ask(token=None, caller=None, route="GET /api/v1/health/") == UNAUTHORIZED
    assert world.ask(token=None, caller=None, route="POST /api/v1/health") == UNAUTHORIZED
    assert world.fetches == 1  # the key set, once, at the start


def test_header_names_are_matched_whatever_their_case_and_an_odd_event_is_refused(world):
    headers = {
        "X-Origin-Verify": VALUES[CURRENT],
        "Authorization": f"Bearer {tokens.for_claims(PERSON)}",
        "X-Portal-Caller": "user-1",
    }
    assert world.authorizer.authorize(event(DATA, headers)) == ALLOW_USER_1
    for odd in (None, {}, {"headers": None}, {"headers": []}, {"headers": {"x-origin-verify": 7}}, "text"):
        assert world.authorizer.authorize(odd) == DENY


# --- a dependency that fails must not become a caller's answer ------------------------------------


def test_a_start_that_cannot_read_the_secrets_does_not_fail_and_the_first_request_reads_them():
    world = World(values={arn: unreachable() for arn in ARNS}, warm=False)
    world.authorizer.warm()  # does not raise
    assert not world.origin.settled() and world.secrets.reads == list(ARNS)
    world.secrets.answers = dict(VALUES)  # Secrets Manager is back before the first caller
    assert world.ask() == ALLOW_USER_1  # no wait: the attempt at the start does not count
    assert world.secrets.reads == [*ARNS, *ARNS]


def test_with_no_secret_read_at_all_a_request_is_not_refused_but_fails_and_recovers():
    world = World(values={arn: unreachable() for arn in ARNS})
    with pytest.raises(DependencyUnavailable):
        world.ask()
    reads = len(world.secrets.reads)
    with pytest.raises(DependencyUnavailable):
        world.ask()  # at once again: no second read within the interval
    assert len(world.secrets.reads) == reads
    # What can be decided without a secret still is: an empty header is never one.
    assert world.ask(origin="") == DENY and len(world.secrets.reads) == reads
    world.secrets.answers = dict(VALUES)
    world.now += gw.RELOAD_EVERY_SECONDS
    assert world.ask() == ALLOW_USER_1
    assert world.ask(origin="x" * 64) == DENY  # and now a wrong one is certain


@pytest.mark.parametrize("failure", [unreachable, denied, lambda: TimeoutError("read timed out")])
def test_with_one_generation_unread_the_others_are_served_and_no_header_is_refused_by_guess(failure):
    world = World(values={**VALUES, NEXT: failure()})
    reads = len(world.secrets.reads)
    assert world.ask() == ALLOW_USER_1 and world.ask(origin=VALUES[PREVIOUS]) == ALLOW_USER_1
    assert len(world.secrets.reads) == reads  # a header that matches costs no read
    # A header that matches none of the read ones may be the unread generation: not refused.
    with pytest.raises(DependencyUnavailable):
        world.ask(origin=VALUES[NEXT])
    assert world.secrets.reads[reads:] == [NEXT]  # one more attempt, of the unread one only
    with pytest.raises(DependencyUnavailable):
        world.ask(origin="x" * 64)
    assert len(world.secrets.reads) == reads + 1  # a flood of wrong headers is not a flood of reads
    world.secrets.answers[NEXT] = VALUES[NEXT]
    world.now += gw.RELOAD_EVERY_SECONDS
    assert world.ask(origin=VALUES[NEXT]) == ALLOW_USER_1
    assert world.ask(origin="x" * 64) == DENY  # certain now, and no further read
    assert len(world.secrets.reads) == reads + 2


def test_a_generation_that_does_not_exist_settles_the_answer_and_is_asked_for_again_later():
    world = World(values={PREVIOUS: VALUES[PREVIOUS], CURRENT: VALUES[CURRENT]})  # NEXT: no such secret
    assert world.origin.settled()
    assert world.ask(origin=VALUES[NEXT]) == DENY and world.ask() == ALLOW_USER_1
    assert world.secrets.reads == list(ARNS)
    world.now += gw.RECHECK_MISSING_SECONDS - 1
    assert world.ask(origin=VALUES[NEXT]) == DENY and world.secrets.reads == list(ARNS)
    world.secrets.answers[NEXT] = VALUES[NEXT]  # it was only not there yet
    world.now += 1
    assert world.ask(origin=VALUES[NEXT]) == ALLOW_USER_1
    assert world.secrets.reads == [*ARNS, NEXT]


def test_reading_the_secrets_stops_at_its_time_budget():
    world = World(warm=False)

    def slow(SecretId: str) -> dict[str, Any]:  # noqa: N803
        world.secrets.reads.append(SecretId)
        world.now += 2.0  # a read that takes its two timeouts
        return {"SecretString": VALUES[SecretId]}

    world.secrets.get_secret_value = slow  # type: ignore[method-assign]
    assert world.origin.load(3.0) is False and world.secrets.reads == [PREVIOUS, CURRENT]
    assert world.origin.load(3.0) is True and world.secrets.reads == [PREVIOUS, CURRENT, NEXT]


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


def test_no_secret_no_origin_header_and_no_token_reaches_a_log_record(caplog):
    caplog.set_level(logging.DEBUG)
    world = World(values={**VALUES, NEXT: denied()})
    token = tokens.for_claims(PERSON)
    bad = tokens.sign(PERSON, aud="another-client")
    forged = "forged-caller-value"
    world.ask()
    world.ask(token=bad)
    world.ask(caller=forged)
    world.ask(token=None)
    world.ask(token=None, caller=None, route=HEALTH)
    with pytest.raises(DependencyUnavailable):
        world.ask(origin=RETIRED)
    world.secrets.answers[NEXT] = VALUES[NEXT]
    world.now += gw.RELOAD_EVERY_SECONDS
    world.ask(origin=RETIRED)
    text = "\n".join(record.getMessage() for record in caplog.records)
    for kept_out in (*VALUES.values(), RETIRED, token, bad, forged):
        assert kept_out not in text
    # What is there: the decision, the route, the request id, and the subject of a verified token.
    assert "Accepted. subject=user-1" in text and "request=request-1" in text and f"route={DATA}" in text
    assert "the origin header is not accepted" in text and "does not name the token's subject" in text
    assert "origin-verify/g3 could not be read (AccessDeniedException)" in text


# --- the entry point ------------------------------------------------------------------------------

ENV = {**BASE_ENV, "PORTAL_ORIGIN_SECRET_ARNS": json.dumps(list(ARNS))}


@pytest.fixture
def entry(monkeypatch):
    """The module's own instance, with Secrets Manager replaced. The key set is the test issuer's (conftest)."""
    secrets = FakeSecrets()
    monkeypatch.setattr(gw, "secrets_client", lambda region: secrets)
    monkeypatch.setattr(gw, "_authorizer", None)
    monkeypatch.setenv("PORTAL_ORIGIN_SECRET_ARNS", ENV["PORTAL_ORIGIN_SECRET_ARNS"])
    return secrets


def request(**changes: Any) -> dict[str, Any]:
    headers = {
        "x-origin-verify": VALUES[CURRENT],
        "authorization": f"Bearer {tokens.for_claims(PERSON)}",
        "x-portal-caller": "user-1",
        **changes,
    }
    return event(DATA, headers)


def test_the_entry_point_reads_everything_at_the_start_and_answers(entry, issuer_keys):
    gw.warm()
    assert entry.reads == list(ARNS) and issuer_keys.fetched == [JWKS_URL]
    assert gw.lambda_handler(request(), None) == ALLOW_USER_1
    assert gw.lambda_handler(request(**{"x-portal-caller": "user-2"}), None) == DENY
    assert gw.lambda_handler(request(authorization="Bearer garbage"), None) == UNAUTHORIZED
    assert entry.reads == list(ARNS) and issuer_keys.fetched == [JWKS_URL]  # nothing is read per request


def test_the_entry_point_fails_only_when_it_holds_nothing_to_decide_with(entry, issuer_keys):
    entry.answers = {arn: unreachable() for arn in ARNS}
    gw.warm()
    with pytest.raises(DependencyUnavailable):
        gw.lambda_handler(request(), None)
    entry.answers = dict(VALUES)
    gw.get_authorizer().secrets._attempted_at = None  # as after the interval
    assert gw.lambda_handler(request(), None) == ALLOW_USER_1


def test_a_start_with_a_rejected_configuration_does_not_raise_and_each_request_names_the_variable(
    entry, monkeypatch, caplog
):
    monkeypatch.delenv("PORTAL_ORIGIN_SECRET_ARNS")
    gw.warm()  # logged, not raised
    assert "PORTAL_ORIGIN_SECRET_ARNS is not set" in caplog.text
    with pytest.raises(ConfigError, match="PORTAL_ORIGIN_SECRET_ARNS is not set"):
        gw.lambda_handler(request(), None)
    monkeypatch.setenv("PORTAL_ORIGIN_SECRET_ARNS", ENV["PORTAL_ORIGIN_SECRET_ARNS"])
    assert gw.lambda_handler(request(), None) == ALLOW_USER_1  # the twin


def test_the_secrets_client_makes_one_attempt_with_short_timeouts():
    client = gw.secrets_client(REGION)
    assert client.meta.region_name == REGION and client.meta.service_model.service_name == "secretsmanager"
    settings = client.meta.config
    assert (settings.connect_timeout, settings.read_timeout) == (1, 1)
    assert settings.retries["total_max_attempts"] == 1
    # The worst request: one more pass over the secrets and one fetch of the keys, inside the
    # function timeout the infrastructure sets (8 s) and the gateway's own limit (10 s).
    one_read = gw.CONNECT_TIMEOUT_SECONDS + gw.READ_TIMEOUT_SECONDS
    assert gw.RELOAD_SECONDS + one_read + verify.FETCH_TIMEOUT_SECONDS < 8
    assert gw.WARM_SECONDS + one_read + verify.FETCH_TIMEOUT_SECONDS < 10  # the Init phase


def test_the_handler_loads_no_web_framework_and_is_in_the_bundle():
    script = (
        "import sys, authorizer_handler\n"
        "assert callable(authorizer_handler.handler)\n"
        "loaded = sorted(m for m in sys.modules if m.split('.')[0] in ('fastapi', 'starlette', 'mangum', 'pydantic')"
        " or m.startswith(('portal_api.actions', 'portal_api.app', 'portal_api.service', 'portal_api.aws')))\n"
        "assert not loaded, loaded\n"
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


# --- settings -------------------------------------------------------------------------------------


def test_the_authorizers_settings():
    settings = load_authorizer_settings(ENV)
    assert settings.origin_secret_arns == ARNS and settings.origin_secret_region == REGION
    assert settings.identity_provider == "cognito" and settings.token == COGNITO
    assert settings.health_route_key == config.DEFAULT_HEALTH_ROUTE_KEY == HEALTH
    assert load_authorizer_settings({**ENV, "PORTAL_HEALTH_ROUTE_KEY": "GET /health"}).health_route_key == "GET /health"
    one = load_authorizer_settings({**ENV, "PORTAL_ORIGIN_SECRET_ARNS": json.dumps([CURRENT])})
    assert one.origin_secret_arns == (CURRENT,)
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
