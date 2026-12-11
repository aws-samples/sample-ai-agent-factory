# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0
"""The portal's gateway authorizer: what Amazon API Gateway asks before it counts a request or invokes a function.

An HTTP API has no firewall and no resource policy of its own. The one hook
that runs before a route is a Lambda authorizer, so this function is where
the API is tied to the distribution in front of it. For each request it
answers up to three questions, in this order:

1. **Did the request come through the distribution?** The distribution adds
   the origin secret in the ``x-origin-verify`` header. The value must equal
   one of the accepted generations of that secret (the one the distribution
   sends, the one before it and the two after it, so a rotation needs no
   ordering). If not: ``{"isAuthorized": false}``, which the gateway answers
   with 403.
2. **Is the token good?** Verified with ``portal_api/identity/verify.py``,
   the same code every function behind it runs again. If not:
   ``{"errorMessage": "Unauthorized"}``, which the gateway answers with 401.
3. **Is ``x-portal-caller`` the caller key of the token's subject?** The
   firewall counts requests per person on that header, and it runs before
   any code of the portal, so it cannot check the header. This function
   does. The header must be, byte for byte as it was received, the caller
   key of the token's subject under one of the generations this function
   holds (``portal_api/identity/caller_key.py``). Anything else is refused
   (403) before a route budget is used. Nothing is trimmed and no case is
   folded: one person is one value for each generation, and no other.

Which of them a request is asked follows from its route key, which Amazon
API Gateway states, and from nothing a client sends. API Gateway has an
authorizer for each of the three, all of them this function:

- ``PortalOrigin``, the health route (``PORTAL_HEALTH_ROUTE_KEY``):
  question 1 alone;
- ``PortalSession``, the session route (``PORTAL_SESSION_ROUTE_KEY``, by
  default ``GET /api/v1/users/me``): questions 1 and 2. No caller header is
  asked for or looked at, because this is the route that hands a person the
  key: the answer's context holds ``callerKey``, made with the first
  generation of ``PORTAL_ORIGIN_SECRET_ARNS`` this function has read. The
  stack orders the list: the generation after the one the distribution
  sends, the one after that, the one the distribution sends, the one
  before;
- ``PortalCaller``, every other route, and a request whose route key is
  not known: all three.

It decides nothing about roles and nothing about what a caller may see. The
functions behind it build the caller from the token themselves and ignore
the ``subject`` it puts into the event. The read function hands ``callerKey``
back to the person it was made for, and decides nothing on it.

**One person, and how many keys.** A key is the keyed hash of a subject
under one generation, so a person has one key for each generation that is
held, and is handed a new one after a rotation, which makes another
generation the first of the list. A key is accepted for as long as its
generation is listed. Whoever reads a generation can work out the key of
any subject they know under it; nobody else can, and the subject alone is
not enough.

**Which generation a key is made with.** The first of the list, where the
stack puts the generation after the one the distribution sends. That
generation is not in the distribution's configuration. The execution
environments of the configuration before a rotation hold it already (it
was the second of their list), so a key handed out while a rotation is
being deployed is accepted by old and new environments alike. When the
first of the list is not read, one more attempt is made to read it before
a key is made with the next listed one that is read: during a rotation an
environment of the old configuration does not hold that one.

**The gateway caches every answer**, a failure included, under the values of
the authorizer's identity sources, for the authorizer's result TTL (measured:
a 500 from an authorizer that raised was served for the whole TTL). So an
answer given because Secrets Manager or the issuer's key set could not be
reached would stay on that caller after the dependency is back. This
function therefore never refuses, and never fails, a request it can still
decide:

- The secret values and the issuer's keys are read when the execution
  environment starts (``warm``), before the first caller.
- What was read is kept for the life of the execution environment. A
  generation of the secret never changes its value (a rotation is a new
  generation, and a new execution environment), so a value is read once.
  The keys are kept as ``verify.KeySet`` keeps them: a refresh that fails
  keeps the keys already there.
- A request is refused for its origin header only when that is certain:
  every generation is read, or known not to exist, and none equals the
  header. While a generation is still unread, a header that matches a read
  one is accepted, and one that matches none makes one more read attempt.
- A caller key is refused by the same rule: when it is not 43 characters of
  the base64url alphabet (certain without a read), or when every generation
  is read or known not to exist and it is the subject's key under none of
  them. While a generation is still unread, a key made with it by another
  execution environment cannot be told from a wrong one.
- Only when the function holds nothing to decide with (a generation that
  might be the one presented, or the one a caller key was made with, could
  not be read; no key of the issuer at all) does it raise
  ``DependencyUnavailable``. The gateway answers 500. That is the one case
  left, and the reason to keep the result TTL short.

Nothing here logs the origin header, a secret value, a token or a caller
key: neither the one a client sent nor the one made for a person. A line
about a generation that could not be used names it by its place in
``PORTAL_ORIGIN_SECRET_ARNS`` and by what the stack puts in that place
(``PLACES``), and holds neither its ARN nor the secret's name: nothing that
is read from that list reaches a log record.
"""

from __future__ import annotations

import hmac
import logging
import time
from collections.abc import Callable, Mapping
from typing import Any

from portal_api.config import AuthorizerSettings, ConfigError, load_authorizer_settings
from portal_api.identity import caller_key as caller_keys
from portal_api.identity import verify as tokens

logger = logging.getLogger(__name__)

ORIGIN_HEADER = "x-origin-verify"
CALLER_HEADER = tokens.CALLER_HEADER

# The three answers. ``{"errorMessage": "Unauthorized"}`` is the only form the gateway turns into 401;
# returned (not raised), it is not counted as an error of the function.
DENY: dict[str, Any] = {"isAuthorized": False}
UNAUTHORIZED: dict[str, Any] = {"errorMessage": "Unauthorized"}
# The subject in the context of a request that needs no token (the health route).
NO_SUBJECT = "-"
# The names of what an accepted request's context holds. API Gateway hands the context on to the
# function behind the route, in its event, and offers it to the access log. The access log takes
# the subject. The read function takes the caller key on the session route, to hand it to the
# person (``portal_api/routes/users.py``), and no function takes anything else.
SUBJECT_FIELD = "subject"
CALLER_KEY_FIELD = "callerKey"  # only in the answer for the session route

# A value shorter than this is never accepted as the origin secret, whatever a secret holds: an empty
# header counts as present for the gateway, and must never equal anything. The two are lengths and
# are logged as such, so their names do not say "secret": a name that does would make an analysis of
# this file, and a reader, take a logged length for a logged secret.
MIN_VALUE_CHARACTERS = 32
MAX_VALUE_CHARACTERS = 512
# How long the start of an execution environment may spend reading the secrets (the Init phase has 10 s).
WARM_SECONDS = 3.0
# How long one request may spend on another attempt to read the generations still unread.
RELOAD_SECONDS = 1.5
# At most one such attempt this often, so a flood of wrong headers cannot become a flood of reads.
RELOAD_EVERY_SECONDS = 2.0
# A generation that does not exist is asked for again this often, in case it was only not there yet.
RECHECK_MISSING_SECONDS = 60.0
# Timeouts of one read. No SDK retry: the attempts are made here, within the budgets above.
CONNECT_TIMEOUT_SECONDS = 1
READ_TIMEOUT_SECONDS = 1
# Secrets Manager's answers for a secret that is not there, is being deleted, or cannot be read as asked.
_NOT_THERE = ("ResourceNotFoundException", "InvalidRequestException", "InvalidParameterException")
# What each place of ``PORTAL_ORIGIN_SECRET_ARNS`` holds, in the order the stack writes the list
# (``PortalOriginSecrets.accepted``): the generation after the one the distribution sends, the one
# after that, the one the distribution sends, the one before. A log line names a generation by its
# place and by these words. The ARN is the entry at that place of the function's configuration.
PLACES = (
    "the generation after the one the distribution sends",
    "the second generation after the one the distribution sends",
    "the generation the distribution sends",
    "the generation before the one the distribution sends",
)


class DependencyUnavailable(Exception):
    """The request cannot be decided: a secret or the issuer's keys could not be read, and none is held (HTTP 500)."""


def secrets_client(region: str) -> Any:
    """The AWS Secrets Manager client of the authorizer. Imported here so that the rules load without the SDK."""
    import boto3
    from botocore.config import Config

    return boto3.client(
        "secretsmanager",
        region_name=region,
        config=Config(
            connect_timeout=CONNECT_TIMEOUT_SECONDS,
            read_timeout=READ_TIMEOUT_SECONDS,
            retries={"total_max_attempts": 1, "mode": "standard"},
            user_agent_extra="agent-factory-portal",
        ),
    )


def place_words(place: int, listed: int) -> str:
    """Which listed generation a log line is about: its place in the list (from 0), and what the stack puts there.

    Made from the place and the length of the list alone, never from an
    entry of the list.
    """
    held = PLACES[place] if 0 <= place < len(PLACES) else "a generation the stack does not list"
    return f"in place {place + 1} of {listed} of PORTAL_ORIGIN_SECRET_ARNS (in the stack's order: {held})"


def _usable(value: Any) -> bool:
    """Whether a value can be an origin secret at all: printable ASCII without spaces, of a sensible length."""
    return (
        isinstance(value, str)
        and MIN_VALUE_CHARACTERS <= len(value) <= MAX_VALUE_CHARACTERS
        and value.isascii()
        and all(0x21 <= ord(character) <= 0x7E for character in value)
    )


class OriginSecrets:
    """The accepted generations of the origin secret, read once each and kept in the execution environment.

    A generation is in one of three states: **read** (its value is held),
    **missing** (Secrets Manager says it does not exist, or what it holds
    cannot be a secret; asked for again once a minute) or **unread** (the
    read failed for a reason that can pass: no connection, a throttle, a
    permission that has not spread yet).

    ``arns`` is in the order the stack hands over: the generation after the
    one the distribution sends, the one after that, the one the distribution
    sends, the one before. The order plays no part in what is accepted. It
    says which generation a caller key is made with: the first listed one
    that is read (``caller_key``). A key made with any generation that is
    read is accepted (``names``).
    """

    def __init__(
        self,
        arns: tuple[str, ...],
        client: Callable[[], Any],
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._arns = arns
        self._make_client = client
        self._client: Any = None
        self._clock = clock
        self._values: dict[str, bytes] = {}
        # For each generation that is read: the key its caller keys are made with, derived once.
        self._derived: dict[str, bytes] = {}
        self._missing: dict[str, float] = {}  # ARN -> when it is asked for again
        self._attempted_at: float | None = None

    def load(self, budget_seconds: float, *, at_start: bool = False) -> bool:
        """Read every generation not read yet, for at most about ``budget_seconds``. Never raises.

        Returns whether every generation is now read or missing. The attempt
        made at the start of the execution environment (``at_start``) does
        not count towards ``RELOAD_EVERY_SECONDS``: the first request that
        needs another attempt gets one at once.
        """
        started = self._clock()
        self._attempted_at = None if at_start else started
        for place, arn in enumerate(self._arns):
            if arn in self._values or self._missing.get(arn, 0.0) > started:
                continue
            if self._clock() - started >= budget_seconds:
                break
            self._read(place, arn)
        return self.settled()

    def settled(self) -> bool:
        """Whether no generation is unread: each is read, or missing."""
        return all(arn in self._values or arn in self._missing for arn in self._arns)

    def _read(self, place: int, arn: str) -> None:
        # What a log line calls this generation: its place in the list, never its ARN or its name.
        which = place_words(place, len(self._arns))
        try:
            if self._client is None:
                self._client = self._make_client()
            client = self._client
            value = client.get_secret_value(SecretId=arn).get("SecretString")
        except Exception as exc:  # noqa: BLE001 - whatever went wrong, the function must go on with what it holds
            code = ""
            response = getattr(exc, "response", None)
            if isinstance(response, dict):
                code = str((response.get("Error") or {}).get("Code") or "")
            if code in _NOT_THERE:
                self._missing[arn] = self._clock() + RECHECK_MISSING_SECONDS
                logger.error("Origin secret %s is not there (%s). It is asked for again in a minute", which, code)
            else:
                self._missing.pop(arn, None)
                logger.warning("Origin secret %s could not be read (%s)", which, code or type(exc).__name__)
            return
        if not _usable(value):
            self._missing[arn] = self._clock() + RECHECK_MISSING_SECONDS
            logger.error(
                "Origin secret %s does not hold a usable value: it must be %d to %d printable characters",
                which,
                MIN_VALUE_CHARACTERS,
                MAX_VALUE_CHARACTERS,
            )
            return
        self._missing.pop(arn, None)
        secret = value.encode("ascii")
        self._values[arn] = secret
        self._derived[arn] = caller_keys.derive(secret)

    def _matches(self, presented: bytes) -> bool:
        # Every held value is compared, each in constant time: which generation matched is not timed.
        found = False
        for value in self._values.values():
            found = hmac.compare_digest(presented, value) or found
        return found

    def _is_key_of(self, presented: bytes, subject: str) -> bool:
        # The subject's key under every held generation is made and compared, each in constant time.
        found = False
        for derived in self._derived.values():
            expected = caller_keys.caller_key(derived, subject).encode("ascii")
            found = hmac.compare_digest(presented, expected) or found
        return found

    def _certain(self, matches: Callable[[], bool]) -> bool:
        """Whether ``matches`` holds for a generation that is held. ``False`` only when that is certain.

        Before a refusal, one more attempt is made to read what is unread, or
        due to be asked for again: at most one every ``RELOAD_EVERY_SECONDS``.
        ``DependencyUnavailable`` when a generation is then still unread: it
        could be the one that matches.
        """
        if matches():
            return True
        if self.settled() and not self._due():
            return False
        now = self._clock()
        if self._attempted_at is None or now - self._attempted_at >= RELOAD_EVERY_SECONDS:
            self.load(RELOAD_SECONDS)
            if matches():
                return True
        if self.settled():
            return False
        raise DependencyUnavailable("a generation of the origin secret could not be read")

    def accepts(self, presented: Any) -> bool:
        """Whether the header value is one of the accepted generations.

        ``False`` only when that is certain. ``DependencyUnavailable`` when a
        generation that could be the one presented is still unread after one
        more attempt.
        """
        if not _usable(presented):
            return False  # empty, too short, or not a value any secret can hold: certain without a read
        candidate = presented.encode("ascii")
        return self._certain(lambda: self._matches(candidate))

    def names(self, presented: Any, subject: str) -> bool:
        """Whether the header value is the caller key of ``subject`` under a generation that is held.

        Compared as it was received: nothing is trimmed and no case is
        folded, so one person has one value for each generation and no
        other. ``False`` only when that is certain, as for ``accepts``.
        ``DependencyUnavailable`` when a generation is still unread after one
        more attempt: another execution environment may have made the key
        with it.
        """
        if not caller_keys.well_formed(presented):
            return False  # not 43 characters of the key's alphabet: certain without a read
        candidate = presented.encode("ascii")
        return self._certain(lambda: self._is_key_of(candidate, subject))

    def caller_key(self, subject: str) -> str:
        """The caller key of ``subject`` under the first listed generation that is read.

        The first of the list is the generation keys are meant to be made
        with: the execution environments of the configuration before a
        rotation hold it too. When it is not read, one more attempt is made
        to read it before a key is made with the next listed one that is
        read. Such attempts are limited as they are before a refusal: at
        most one every ``RELOAD_EVERY_SECONDS``, and a generation that does
        not exist is asked for again once a minute. A key is accepted
        wherever its generation is held.

        A request gets here after its origin header matched a generation, so
        one is held. ``DependencyUnavailable`` otherwise: there is nothing to
        make a key with.
        """
        if self._arns and self._asked_for_now(self._arns[0]):
            now = self._clock()
            if self._attempted_at is None or now - self._attempted_at >= RELOAD_EVERY_SECONDS:
                self.load(RELOAD_SECONDS)
        for arn in self._arns:
            derived = self._derived.get(arn)
            if derived is not None:
                return caller_keys.caller_key(derived, subject)
        raise DependencyUnavailable("no generation of the origin secret is read")

    def _asked_for_now(self, arn: str) -> bool:
        """Whether an attempt made now would ask for this generation: it is unread, or missing and due again."""
        return arn not in self._values and self._missing.get(arn, 0.0) <= self._clock()

    def _due(self) -> bool:
        """Whether a missing generation is due to be asked for again."""
        now = self._clock()
        return any(arn not in self._values and at <= now for arn, at in self._missing.items())


class GatewayAuthorizer:
    """The decision for one request. One instance per execution environment."""

    def __init__(self, settings: AuthorizerSettings, secrets: OriginSecrets, keys: tokens.KeySet) -> None:
        self.settings = settings
        self.secrets = secrets
        self.keys = keys

    def warm(self) -> None:
        """Read the secrets and the issuer's keys before the first caller. Never raises."""
        if not self.secrets.load(WARM_SECONDS, at_start=True):
            logger.warning("Not every generation of the origin secret is read yet. The next requests try again")
        if not self.keys.warm():
            logger.warning("The issuer's signing keys are not read yet. The next requests try again")

    def authorize(self, event: Any) -> dict[str, Any]:
        """The answer for an HTTP API authorizer event (payload format 2.0, simple responses).

        What a request is asked follows from its route key alone: the health
        route the origin secret, the session route the origin secret and the
        token, and every other route (one with no route key included) those
        two and the caller key.
        """
        event = event if isinstance(event, Mapping) else {}
        headers = _headers(event)
        route = event.get("routeKey")
        request_id = _request_id(event)

        if not self.secrets.accepts(headers.get(ORIGIN_HEADER)):
            logger.warning("Refused (403): the origin header is not accepted. route=%s request=%s", route, request_id)
            return dict(DENY)

        if route == self.settings.health_route_key:
            return _allow(NO_SUBJECT)

        token = tokens.bearer_of(headers.get("authorization"))
        if token is None:
            logger.warning("Refused (401): no bearer token. route=%s request=%s", route, request_id)
            return dict(UNAUTHORIZED)
        try:
            claims = tokens.verify(token, self.settings.token, self.keys)
        except tokens.TokenRejected as exc:
            # The reason is the verifier's own wording. It never quotes the token.
            logger.warning("Refused (401): %s. route=%s request=%s", exc, route, request_id)
            return dict(UNAUTHORIZED)
        except tokens.KeysUnavailable as exc:
            raise DependencyUnavailable("the issuer's signing keys are not available") from exc

        subject = _subject(claims.get(tokens.SUBJECT_CLAIM[self.settings.identity_provider]))
        if subject is None:
            logger.warning(
                "Refused (401): the token's subject is not text that names a person. route=%s request=%s",
                route,
                request_id,
            )
            return dict(UNAUTHORIZED)

        if route == self.settings.session_route_key:
            # The route that hands a person the caller key cannot ask for it: no caller header is
            # looked at. The key is made with the first listed generation that is read (one more
            # attempt is made to read it when it is not), and is never logged.
            issued = self.secrets.caller_key(subject)
            logger.info("Accepted, and a caller key made. subject=%s route=%s request=%s", subject, route, request_id)
            return _allow(subject, issued)

        if not self.secrets.names(headers.get(CALLER_HEADER), subject):
            # Neither the value a client sent nor the key it should have been is logged. The subject is the token's.
            logger.warning(
                "Refused (403): %s is not the caller key of the token's subject. subject=%s route=%s request=%s",
                CALLER_HEADER,
                subject,
                route,
                request_id,
            )
            return dict(DENY)
        logger.info("Accepted. subject=%s route=%s request=%s", subject, route, request_id)
        return _allow(subject)


def _allow(subject: str, issued: str | None = None) -> dict[str, Any]:
    """The accepting answer. ``issued`` is the caller key made for the subject, on the session route only."""
    context = {SUBJECT_FIELD: subject}
    if issued is not None:
        context[CALLER_KEY_FIELD] = issued
    return {"isAuthorized": True, "context": context}


def _subject(value: Any) -> str | None:
    """A token's subject when it names a person a key can be made for: a string, not empty, that is valid text."""
    if not isinstance(value, str) or not value:
        return None
    try:
        value.encode("utf-8")
    except UnicodeEncodeError:  # a lone surrogate: JSON can carry one, and nothing can be keyed on it
        return None
    return value


def _headers(event: Mapping[str, Any]) -> dict[str, Any]:
    """The request headers by lower-case name. Payload format 2.0 already lower-cases them."""
    headers = event.get("headers")
    if not isinstance(headers, Mapping):
        return {}
    return {name.lower(): value for name, value in headers.items() if isinstance(name, str)}


def _request_id(event: Mapping[str, Any]) -> str:
    context = event.get("requestContext")
    value = context.get("requestId") if isinstance(context, Mapping) else None
    return value if isinstance(value, str) and len(value) <= 128 and value.isprintable() else "-"


# --- the Lambda entry point's one instance ------------------------------------------------------------

_authorizer: GatewayAuthorizer | None = None


def get_authorizer() -> GatewayAuthorizer:
    """The authorizer of this execution environment, built from the environment the first time."""
    global _authorizer
    if _authorizer is None:
        settings = load_authorizer_settings()
        _authorizer = GatewayAuthorizer(
            settings,
            OriginSecrets(settings.origin_secret_arns, lambda: secrets_client(settings.origin_secret_region)),
            tokens.keys_for(settings.token.jwks_url),
        )
    return _authorizer


def warm() -> None:
    """At the start of the execution environment: build the authorizer and read what it needs. Never raises.

    A start that raised would fail the first request, and the gateway would
    keep that failure for the caller. A configuration error is logged here
    and raised by each request instead, so that it is seen.
    """
    try:
        get_authorizer().warm()
    except ConfigError as exc:
        logger.error("The gateway authorizer's configuration is rejected: %s", exc)
    except Exception as exc:  # noqa: BLE001 - the start must not fail; the first request tries again
        logger.error("The gateway authorizer could not be prepared: %s", type(exc).__name__)


def lambda_handler(event: Any, context: Any = None) -> dict[str, Any]:
    """Entry point. Returns the answer, or raises when it has nothing to decide with (HTTP 500)."""
    try:
        return get_authorizer().authorize(event)
    except DependencyUnavailable as exc:
        logger.error("No answer (500): %s", exc)
        raise
    except ConfigError as exc:
        logger.error("No answer (500): the gateway authorizer's configuration is rejected: %s", exc)
        raise
