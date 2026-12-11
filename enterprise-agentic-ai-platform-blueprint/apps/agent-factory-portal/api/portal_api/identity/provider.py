# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0
"""Identity provider seam.

This module turns claims into a ``Principal``. The claims it is given are
those of the caller's bearer token, after the function verified the token
itself (``portal_api/identity/verify.py``, ``portal_api/identity/deps.py``):
it never sees claims taken from the invocation event. Role comes from
``PORTAL_GROUP_ROLE_MAP``; the highest-privilege mapped role wins and a caller
with no mapped group has no access.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any, Protocol
from urllib.parse import unquote_plus

from portal_api.config import PORTAL_ROLES


class NotAuthenticated(Exception):
    """No usable validated identity on the request (HTTP 401)."""


class NotAuthorized(Exception):
    """Authenticated, but no group or app role maps to a portal role (HTTP 403)."""


@dataclass(frozen=True)
class Principal:
    subject: str
    email: str | None
    display_name: str | None
    groups: tuple[str, ...]
    role: str
    # A readable name for the record, when the token holds one that is not simply what the person
    # typed (see ``label``). ``None`` means the record shows the subject.
    recorded_as: str | None = None

    @property
    def label(self) -> str:
        """What is written beside the subject in a record, for a person to read.

        The subject is the identity. Every rule that compares people (the
        two-person rule, separation of duties) compares subjects, and every
        record stores the subject. The label is a reading aid next to it: an
        email or a user name where the token has one that the directory set
        or verified, else the subject again.

        It is not an identity and nothing is decided on it. An email can
        change: a local Cognito user can change theirs and verify the new
        one, and a directory can rename a user. A display name changes more
        freely still and is never used here; ``name`` is for showing callers
        their own name.
        """
        return self.recorded_as or self.subject

    @property
    def name(self) -> str:
        """The caller's own name, for display to the caller (``/users/me``). Never written to a record."""
        return self.display_name or self.email or self.subject


def parse_multi_value(value: Any) -> tuple[str, ...]:
    """Normalise a multi-valued claim.

    API Gateway HTTP APIs flatten array claims. A group claim can arrive as a
    real list, a JSON array string (``["a","b"]``), or a bracketed,
    space-separated string (``[a b]``). A bare string is a single value.
    """
    if value is None:
        return ()
    if isinstance(value, (list, tuple, set)):
        items: Iterable[Any] = value
    elif isinstance(value, str):
        text = value.strip()
        if not text:
            return ()
        if text.startswith("[") and text.endswith("]"):
            try:
                parsed = json.loads(text)
            except ValueError:
                parsed = None
            if isinstance(parsed, list):
                items = parsed
            else:
                items = re.split(r"[\s,]+", text[1:-1].strip())
        else:
            items = [text]
    else:
        return ()
    seen: list[str] = []
    for item in items:
        if isinstance(item, str):
            cleaned = item.strip().strip('"')
            if cleaned and cleaned not in seen:
                seen.append(cleaned)
    return tuple(seen)


def parse_saml_groups(value: Any) -> tuple[str, ...]:
    """The groups in ``custom:groups``, as Amazon Cognito writes a mapped SAML attribute. Nothing else is read.

    Amazon Cognito documents the form (Developer Guide, "Mapping IdP
    attributes to profiles and tokens", "Things to know about mappings"):
    when the identity provider's attribute holds several values, Cognito
    "flattens all values into a single comma-delimited string enclosed in the
    square-bracket characters" and "URL form-encodes the values containing
    non-alphanumeric characters except for ``.``, ``-``, ``*``, and ``_``".
    So two groups named ``Platform Admins`` and ``Dev Team`` arrive as
    ``[Platform+Admins, Dev+Team]``.

    - A bracketed value is split on commas and on nothing else, and each part
      is form-decoded (``+`` is a space, ``%2C`` a comma). A comma inside a
      name was encoded, so a comma in the string always separates two names.
      A space never separates: ``[Dev Admins]`` is the one group
      ``Dev Admins``, never ``Dev`` and ``Admins``.
    - Any other string is one group, taken as it is: a single value is not
      flattened, so it is neither split nor decoded. An identity provider
      that sends several groups must send them as several values of the
      attribute, not as one comma-separated value.
    - A real list (a token that carries one) is taken value by value.

    Unlike ``parse_multi_value`` this never reads a JSON array and never
    splits on spaces: those are the forms of ``cognito:groups``, and applied
    here they would let a word of one group's name stand for another group.
    """
    if isinstance(value, (list, tuple, set)):
        parts = [item.strip() for item in value if isinstance(item, str)]
    elif isinstance(value, str):
        text = value.strip()
        if text.startswith("[") and text.endswith("]"):
            parts = [unquote_plus(part.strip()).strip() for part in text[1:-1].split(",")]
        else:
            parts = [text]
    else:
        return ()
    return tuple(dict.fromkeys(part for part in parts if part))


# The issuer of a user pool's tokens: its last segment is the user pool's id.
_USER_POOL_ISSUER = re.compile(
    r"https://cognito-idp\.[a-z0-9-]{1,30}\.amazonaws\.com(?:\.cn)?/(?P<pool>[A-Za-z0-9-]{1,30}_[A-Za-z0-9]{1,60})",
    re.ASCII,
)


def provider_group_prefix(claims: Mapping[str, Any]) -> str | None:
    """How the name of a user pool's own group for an identity provider begins: ``<user pool id>_``.

    Amazon Cognito makes a group for each identity provider of a user pool,
    names it ``<user pool id>_<provider name>`` and puts every profile it
    creates for a person of that provider into it (Developer Guide, "Adding
    groups to a user pool"). Measured on a sign-in through AWS IAM Identity
    Center on 2026-11-30: ``cognito:groups`` of every federated person held
    exactly that one name.

    The user pool's id is the last segment of the token's issuer, which the
    function has verified against its own configuration before it reads any
    claim. ``None`` when the claims name no user pool as their issuer (the
    header-based identity of local development): nothing is then taken for
    such a group.
    """
    issuer = claims.get("iss")
    match = _USER_POOL_ISSUER.fullmatch(issuer) if isinstance(issuer, str) else None
    return f"{match['pool']}_" if match else None


def user_pool_groups(claims: Mapping[str, Any]) -> tuple[str, ...]:
    """The user pool groups of ``cognito:groups`` that are groups of the person.

    Not among them: the group the user pool itself keeps for an identity
    provider (``provider_group_prefix``). Membership of it says how a person
    signed in, not what the person is: every federated person is in it, and
    nobody chose that. Were it one of the person's groups, a deployment that
    made its name a key of the role map or of the tenant map would hand that
    role, or that tenant, to every federated person at once, also to one
    whose directory groups map to nothing. So a name that begins with the
    token's own user pool id and an underscore is in no profile and is
    matched against no map, whoever carries it and however they came by it
    (an administrator can add any profile to that group).

    A group an administrator named that way by hand is left out with it:
    the names that begin so are the user pool's, one for each identity
    provider it has or will have. A group named after another user pool is
    an ordinary group of this one, and stays.
    """
    listed = parse_multi_value(claims.get("cognito:groups"))
    prefix = provider_group_prefix(claims)
    return tuple(group for group in listed if not group.startswith(prefix)) if prefix else listed


def resolve_role(groups: Iterable[str], role_map: Mapping[str, str]) -> str | None:
    """Highest-privilege portal role among the caller's mapped groups, or ``None``."""
    best = -1
    for group in groups:
        role = role_map.get(group)
        if role in PORTAL_ROLES:
            best = max(best, PORTAL_ROLES.index(role))
    return PORTAL_ROLES[best] if best >= 0 else None


def _text(claims: Mapping[str, Any], *names: str) -> str | None:
    for name in names:
        value = claims.get(name)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return None


def _display_name(claims: Mapping[str, Any]) -> str | None:
    """A human name for the caller, for display. The subject is the last resort (see ``Principal.name``)."""
    return _text(claims, "name", "email", "cognito:username", "preferred_username")


def _is_true(value: Any) -> bool:
    """A boolean claim. API Gateway passes it as the string ``true``; a verified token holds a boolean."""
    return value is True or (isinstance(value, str) and value.strip().lower() == "true")


def _present(value: Any) -> bool:
    """A claim that holds something: a non-empty list, or a string that is not an empty list."""
    if isinstance(value, str):
        return value.strip() not in ("", "[]", "null")
    return bool(value)


def _cognito_recorded_as(claims: Mapping[str, Any]) -> str | None:
    """The email, when it is more than what the person typed. A label to read, not an identity.

    - A federated user (the token has an ``identities`` claim): the email is
      the one the identity provider set.
    - A local user: only an email that Cognito has verified. An unverified
      one is whatever its owner typed. A verified one can still be replaced
      by its owner with another address they verify.
    """
    email = _text(claims, "email")
    if email and (_present(claims.get("identities")) or _is_true(claims.get("email_verified"))):
        return email
    return None


class IdentityProvider(Protocol):
    name: str

    def principal(self, claims: Mapping[str, Any] | None, role_map: Mapping[str, str]) -> Principal: ...


def _build(
    subject: str | None,
    email: str | None,
    display_name: str | None,
    groups: tuple[str, ...],
    role_map: Mapping[str, str],
    recorded_as: str | None = None,
) -> Principal:
    if not subject:
        raise NotAuthenticated("token has no subject")
    role = resolve_role(groups, role_map)
    if role is None:
        raise NotAuthorized("no group or app role maps to a portal role")
    return Principal(
        subject=subject, email=email, display_name=display_name, groups=groups, role=role, recorded_as=recorded_as
    )


class CognitoProvider:
    """Amazon Cognito ID tokens: groups in ``cognito:groups`` and ``custom:groups``, subject ``sub``.

    The groups of a person are the user pool groups an administrator put
    the person into and, for a federated person, the groups the identity
    provider sent. The user pool's own group for an identity provider is
    neither (``user_pool_groups``).
    """

    name = "cognito"

    def principal(self, claims: Mapping[str, Any] | None, role_map: Mapping[str, str]) -> Principal:
        if not claims:
            raise NotAuthenticated("no validated claims on the request")
        # Users federated through a SAML identity provider carry their groups in custom:groups.
        # The attribute is honoured only on a federated user's token (it has an ``identities``
        # claim, which the user pool writes and no user can): a local user who managed to set
        # the attribute on themselves gains nothing by it.
        federated = _present(claims.get("identities"))
        saml = parse_saml_groups(claims.get("custom:groups")) if federated else ()
        groups = tuple(dict.fromkeys((*user_pool_groups(claims), *saml)))
        return _build(
            _text(claims, "sub"),
            _text(claims, "email"),
            _display_name(claims),
            groups,
            role_map,
            _cognito_recorded_as(claims),
        )


class EntraProvider:
    """Entra ID tokens: app roles in ``roles``, groups in ``groups``, subject ``oid``."""

    name = "entra"

    def principal(self, claims: Mapping[str, Any] | None, role_map: Mapping[str, str]) -> Principal:
        if not claims:
            raise NotAuthenticated("no validated claims on the request")
        roles = parse_multi_value(claims.get("roles"))
        groups = parse_multi_value(claims.get("groups"))
        merged = tuple(dict.fromkeys((*roles, *groups)))
        return _build(
            _text(claims, "oid"),
            _text(claims, "preferred_username", "email", "upn"),
            _display_name(claims),
            merged,
            role_map,
            # The user name as the directory holds it. A directory can change it, and for a guest
            # it is the guest's own address: a label to read, like the Cognito one.
            _text(claims, "preferred_username", "upn"),
        )


_PROVIDERS: dict[str, IdentityProvider] = {"cognito": CognitoProvider(), "entra": EntraProvider()}


def get_provider(name: str) -> IdentityProvider:
    return _PROVIDERS[name]


# Role levels follow the console's existing three-level model (viewer 0, operator 1, admin 2).
_CONSOLE_ROLE = {
    "platform": ("admin", 2),
    "security": ("operator", 1),
    "sre": ("operator", 1),
    "approver": ("operator", 1),
    "finops": ("viewer", 0),
    "developer": ("viewer", 0),
    "readonly": ("viewer", 0),
}


def console_role(portal_role: str) -> tuple[str, int]:
    """Map a portal role onto the console's ``role`` and ``role_level`` pair."""
    return _CONSOLE_ROLE[portal_role]
