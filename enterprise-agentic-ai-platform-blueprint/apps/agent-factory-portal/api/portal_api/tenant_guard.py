# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0
"""Whether the tenant-tag guard is attached to an account that several tenants share.

Pure rules and one file read. No AWS call, no environment variable, and the
standard library only: ``build.sh`` and the blueprint's conformance suite
run this module on its own, with whatever interpreter they have, to check
the file of the guard's statements before it is shipped.

In an account and Region for which the cells name more than one tenant, the
account does not say whose a Runtime is: the portal takes the tenant from
the Runtime's own ``tenant-id`` tag (``authorities.tenant_for``). The tag is
then an authority, and the blueprint guards it with a service control
policy, SCP-14 of the management stage, attached to the accounts the
operator names.

The portal reports whether that guard is there. It reports, and nothing
else: who may contain an agent, and who reads it, do not depend on the
answer.

- ``verified``: every statement of the guard was found in a service control
  policy attached to the account or to one of its parents, in a form that
  matches resources of the account's partition, and the account is one a
  service control policy binds. A ``Deny`` in a policy on any of them
  applies to the account, so the statements may be spread over several
  policies. It says that the statements are attached, and no more: what
  the guard itself leaves open is said where the guard is defined
  (``packages/organizations``, ``scp-14-tenant-tag-guard.ts``).
- ``not_found``: the policies were read and one statement or more is not
  among them, or the guard cannot have an effect on this account. A
  statement counts only when it is equal to the guard's: the same effect,
  actions, resources and conditions. One that carries the guard's name and
  differs (an exemption that was added, another tag key) is not the
  guard's, and the detail says so.
- ``unknown``: the policies could not be read
  (``portal_api/aws/organizations.py``), or this package holds no usable
  copy of the guard's statements.

**What equal means.** The content is compared, not the text: the order of
the elements, of the operators and keys of a condition and of the values of
a list says nothing, and neither does white space. Everything that says
something is compared as it is written, character for character: a
resource, a condition operator, a condition key, and every value. So a
policy variable in a value (a text of the form ``${...}``) is the guard's
only as that text, under the key and the operator the guard has it under,
and a list of patterns (texts with ``?`` or ``*`` in them) only when it
holds exactly the guard's patterns, each in its own case. Nothing is read
into a value: this module does not know what a variable or a pattern stands
for. Action names are the one thing compared in any case, as AWS IAM
compares them, and only in the letters A to Z. A value written as a JSON
boolean or number stands for its text. A text that holds a name twice in
one object has no one reading, and is never read as the guard's: neither
the file of the statements nor an attached policy.

**Where the statements come from.** Not from this module: it holds no copy
of them. They are one file, written from the TypeScript that renders the
policy (``tenantTagGuardStatements()`` in ``packages/organizations``) by the
blueprint's conformance suite, which also holds the file equal to that
TypeScript. ``build.sh`` puts the file in the package as
``guard/tenant-tag-guard.json``. In a source checkout the blueprint's own
file is read. So a change of the policy reaches the portal with the next
build, and the two cannot drift apart. The file is either the vector the
conformance suite writes::

    {"schema": "agenticai.tenant-tag-guard/1.0", "statements": [ ... ], ...}

or the statements alone, as a JSON array. Besides ``statements`` the object
form may hold scalars and lists of scalars (a description, the policy's
name, the tag key, the names of the statements). A file that holds any
other object, a statement that is not a ``Deny``, or two statements that
are equal is refused, and the state is then ``unknown``: this module never
reports ``verified`` from a file it does not wholly understand.
"""

from __future__ import annotations

import functools
import json
import logging
import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

VERIFIED = "verified"
NOT_FOUND = "not_found"
UNKNOWN = "unknown"

# Where a policy is attached, as seen from the account.
ON_ACCOUNT = "account"
ON_UNIT = "ou"
ON_ROOT = "root"

# The tag the portal reads the tenant of a Runtime from. The guard's file is written for this key.
TAG_KEY = "tenant-id"

# The file of the guard's statements: its name in the package, and what it may be.
PACKAGED_FILE = ("guard", "tenant-tag-guard.json")
# In a source checkout: what the infrastructure package exports, or else the conformance suite's vector.
SOURCE_FILES = (
    ("packages", "organizations", "src", "scps", "scp-14-tenant-tag-guard.statements.json"),
    ("tests", "conformance", "fixtures", "tenant-tag-guard.json"),
)
SCHEMA = "agenticai.tenant-tag-guard/1."  # any 1.x: a later minor version adds scalars only
MAX_FILE_BYTES = 64 * 1024
MAX_STATEMENTS = 50

NO_STATEMENTS = (
    "The portal's package holds no usable copy of the guard's statements, so whether the guard is attached "
    "could not be checked."
)
MANAGEMENT_ACCOUNT = (
    "This account is the management account of its organization. A service control policy does not bind "
    "the management account, so the guard has no effect here, whatever is attached."
)

# The elements a policy statement can have. One with any other element cannot be compared.
_ELEMENTS = frozenset(
    {"Sid", "Effect", "Action", "NotAction", "Resource", "NotResource", "Condition", "Principal", "NotPrincipal"}
)

# A statement without its name and in one spelling: the effect, which of Action and NotAction it has
# and the actions, which of Resource and NotResource and the resources, the condition, the principal.
Normalised = tuple[str, str, tuple[str, ...], str, tuple[str, ...], str, str]


def _in_one_case(name: str) -> str:
    """An action name in lower case, when it is written in ASCII. Any other name is left as it is written.

    AWS IAM compares action names without regard to case, and they are
    ASCII. ``str.lower`` also folds letters outside ASCII onto ASCII ones
    (the Kelvin sign onto ``k``), which would make a name that IAM does not
    take for the action equal to the action.
    """
    return name.lower() if name.isascii() else name


def _values(value: Any, lower: bool = False) -> tuple[str, ...] | None:
    """A string or a list of strings as a sorted tuple, each once. ``None`` for anything else, and for nothing."""
    items = [value] if isinstance(value, str) else value
    if not isinstance(items, list) or not items or not all(isinstance(item, str) for item in items):
        return None
    return tuple(sorted({_in_one_case(item) if lower else item for item in items}))


def _scalar(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    return value if isinstance(value, str) else json.dumps(value)


class _NameTwice(ValueError):
    """A JSON object holds a name twice. Such a text has no one reading, so it is not read at all."""


def _each_name_once(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    """A JSON object as it was written, for ``json.loads``. Raises for one that holds a name twice.

    ``json.loads`` keeps the last of two members with one name, and says
    nothing. What the service that evaluates a policy keeps is not
    documented, so a statement that holds ``Condition`` twice could be read
    here as the guard's and be evaluated as something else.
    """
    found: dict[str, Any] = {}
    for name, value in pairs:
        if name in found:
            raise _NameTwice(name)
        found[name] = value
    return found


def _condition(condition: Any) -> str | None:
    """A condition block in one spelling: each value a sorted list of strings, the keys in order.

    Operators, keys and values are kept as they are written. A value that
    holds a policy variable or a pattern is a text like any other.
    """
    if not isinstance(condition, dict):
        return None
    canonical: dict[str, dict[str, list[str]]] = {}
    for operator, keys in condition.items():
        if not isinstance(keys, dict):
            return None
        canonical[operator] = {
            key: sorted({_scalar(item) for item in (value if isinstance(value, list) else [value])})
            for key, value in keys.items()
        }
    return json.dumps(canonical, sort_keys=True, separators=(",", ":"))


def _one_of(statement: dict[str, Any], plain: str, negated: str, lower: bool = False) -> tuple[str, tuple[str, ...]]:
    """Which of an element and its negation a statement has, and its values. Raises unless it has exactly one."""
    if (plain in statement) == (negated in statement):
        raise ValueError(f"a statement has exactly one of {plain} and {negated}")
    name = plain if plain in statement else negated
    values = _values(statement[name], lower=lower)
    if values is None:
        raise ValueError(f"{name} is neither a string nor a list of strings")
    return name, values


def normalise(statement: Any) -> Normalised | None:
    """A statement without its name and in one spelling, or ``None`` when it is not a statement that can be compared.

    The name (``Sid``) is not part of it. Action names are compared in any
    case, as IAM compares them. An action or a resource given once or as a
    list of one is the same, and so is the order of a list. A condition
    that is absent and one that is empty are the same. Everything else is
    compared as it is written: a resource, a condition operator, a
    condition key and a value in another spelling make another statement.
    That holds for a value that is a policy variable and for each pattern
    of a list of patterns as for any other value.
    """
    if not isinstance(statement, dict) or not set(statement) <= _ELEMENTS:
        return None
    effect = statement.get("Effect")
    if not isinstance(effect, str):
        return None
    try:
        action_element, actions = _one_of(statement, "Action", "NotAction", lower=True)
        resource_element, resources = _one_of(statement, "Resource", "NotResource")
    except ValueError:
        return None
    condition = _condition(statement.get("Condition", {}))
    if condition is None:
        return None
    if "Principal" in statement and "NotPrincipal" in statement:
        return None
    principal = ""
    for element in ("Principal", "NotPrincipal"):
        if element in statement:
            principal = f"{element}={json.dumps(statement[element], sort_keys=True, separators=(',', ':'))}"
    return effect, action_element, actions, resource_element, resources, condition, principal


# --- the guard's statements, from the file the infrastructure package writes ---------------------------


class GuardFileError(ValueError):
    """The file of the guard's statements cannot be used. The message says why, and names no statement's content."""


@dataclass(frozen=True)
class Guard:
    """The statements of the tenant-tag guard, in the order the policy carries them."""

    statements: tuple[dict[str, Any], ...]
    sids: tuple[str, ...]  # the name of each statement, or "statement <n>" for one that has none
    tag_key: str | None = None  # the tag key the file says it was written for; None when it does not say
    policy_name: str | None = None  # the name the management stage gives the policy; None when the file does not say


def _could_hold(value: Any) -> bool:
    """Whether a value of the file could hold statements: an object, or a list with an object or a list in it."""
    if isinstance(value, dict):
        return True
    return isinstance(value, list) and any(isinstance(item, (dict, list)) for item in value)


def parse_guard(document: Any) -> Guard:
    """The guard a document states. Raises ``GuardFileError`` for one this module does not wholly understand."""
    tag_key = policy_name = None
    if isinstance(document, dict):
        schema = document.get("schema")
        if not isinstance(schema, str) or not schema.startswith(SCHEMA):
            raise GuardFileError(f"its schema is not {SCHEMA}x")
        structured = sorted(key for key, value in document.items() if key != "statements" and _could_hold(value))
        if structured:
            # A part that could hold more of the guard (statements of another policy type, say)
            # is not skipped: reporting on the rest would report on half a guard.
            raise GuardFileError(f"it holds a part this build does not know ({', '.join(structured)})")
        statements = document.get("statements")
        tag_key = document.get("tagKey") if isinstance(document.get("tagKey"), str) else None
        policy_name = document.get("policyName") if isinstance(document.get("policyName"), str) else None
    else:
        statements = document
    if not isinstance(statements, list) or not statements:
        raise GuardFileError("it holds no list of statements")
    if len(statements) > MAX_STATEMENTS:
        raise GuardFileError(f"it holds more than {MAX_STATEMENTS} statements")
    sids: list[str] = []
    seen: set[Normalised] = set()
    for index, statement in enumerate(statements, start=1):
        normalised = normalise(statement)
        if normalised is None:
            raise GuardFileError(f"statement {index} is not a policy statement that can be compared")
        if normalised[0] != "Deny":
            # Only a Deny on a parent applies to the account whatever else is attached.
            raise GuardFileError(f"statement {index} is not a Deny")
        if normalised in seen:
            raise GuardFileError(f"statement {index} is equal to an earlier one")
        seen.add(normalised)
        sid = statement.get("Sid")
        sids.append(sid if isinstance(sid, str) and sid else f"statement {index}")
    if len(set(sids)) != len(sids):
        raise GuardFileError("two statements carry the same name")
    if tag_key is not None and tag_key != TAG_KEY:
        raise GuardFileError(f"it was written for another tag key than {TAG_KEY}")
    return Guard(statements=tuple(statements), sids=tuple(sids), tag_key=tag_key, policy_name=policy_name)


def guard_file() -> Path | None:
    """Where the guard's statements are: in the package, or, in a source checkout, the blueprint's own file."""
    here = Path(__file__).resolve()
    candidates = [here.parent.parent.joinpath(*PACKAGED_FILE)]
    if len(here.parents) > 4:  # api/portal_api/tenant_guard.py inside <blueprint>/apps/agent-factory-portal
        candidates.extend(here.parents[4].joinpath(*parts) for parts in SOURCE_FILES)
    return next((path for path in candidates if path.is_file()), None)


def load_file(path: str | Path) -> Guard:
    """The guard a file states. Raises ``GuardFileError`` when it cannot be read, or is not one this module understands.

    ``build.sh`` checks the file it puts in the package with this.
    """
    try:
        raw = Path(path).read_bytes()
    except OSError as exc:
        raise GuardFileError(f"it could not be read ({type(exc).__name__})") from exc
    if len(raw) > MAX_FILE_BYTES:
        raise GuardFileError(f"it is larger than {MAX_FILE_BYTES} bytes")
    try:
        document = json.loads(raw.decode("utf-8"), object_pairs_hook=_each_name_once)
    except _NameTwice as exc:
        raise GuardFileError("it holds a name twice in one object") from exc
    except (ValueError, RecursionError) as exc:
        raise GuardFileError("it is not valid JSON") from exc
    return parse_guard(document)


@functools.lru_cache(maxsize=1)
def load_guard() -> Guard | None:
    """The guard of this package, read once. ``None`` when the package holds no file, or one that cannot be used.

    Never raises: without the statements the state of every shared account
    is ``unknown``, and everything else the portal does is unaffected.
    """
    path = guard_file()
    if path is None:
        logger.error("The statements of the tenant-tag guard are not in the package. Build the API with build.sh")
        return None
    try:
        return load_file(path)
    except GuardFileError as exc:
        logger.error("The file of the tenant-tag guard's statements cannot be used: %s", exc)
        return None


# --- the form a statement must have to match anything in a partition -----------------------------------

_SEGMENT = re.compile(r"[A-Za-z0-9*?-]*", re.ASCII)


def _covers(pattern: str, value: str) -> bool:
    """Whether one segment of an ARN pattern (``*`` and ``?`` are wildcards) covers a value."""
    expression = "".join(".*" if char == "*" else "." if char == "?" else re.escape(char) for char in pattern)
    return re.fullmatch(expression, value) is not None


def _in_partition(resource: str, partition: str) -> str:
    """A resource as it must read to name resources of ``partition``.

    An ARN whose partition segment does not cover the partition names
    nothing there. It is given the partition, and every other value is
    returned as it is.
    """
    parts = resource.split(":", 2)
    if len(parts) != 3 or parts[0] != "arn" or not _SEGMENT.fullmatch(parts[1]) or _covers(parts[1], partition):
        return resource
    return f"arn:{partition}:{parts[2]}"


def in_partition(statement: dict[str, Any], partition: str) -> dict[str, Any]:
    """A statement of the guard as it must be attached in ``partition`` for its resources to match anything there.

    The statements are rendered for the ``aws`` partition: a resource such
    as ``arn:aws:bedrock-agentcore:*:*:runtime/*`` names no Runtime of
    another partition, so the same statement attached there refuses
    nothing. In the partition the statements were rendered for, and for a
    statement on ``*``, this is the statement itself.
    """
    local = dict(statement)
    for element in ("Resource", "NotResource"):
        value = statement.get(element)
        if isinstance(value, str):
            local[element] = _in_partition(value, partition)
        elif isinstance(value, list):
            local[element] = [_in_partition(item, partition) if isinstance(item, str) else item for item in value]
    return local


# --- which accounts are shared ------------------------------------------------------------------------


@dataclass(frozen=True)
class SharedPlace:
    """An account and Region for which the cells name more than one tenant."""

    account_id: str
    region: str
    tenants: tuple[str, ...]  # in order, always more than one
    account_alias: str | None = None
    partition: str = "aws"


def shared_accounts(cells: Iterable[Any]) -> list[SharedPlace]:
    """Every account and Region that several tenants share, by account and then Region.

    The same rule as ``authorities.tenant_for``: one tenant among the cells
    of a place names the tenant, several need the Runtime's own tag.
    """
    places: dict[tuple[str, str], dict[str, Any]] = {}
    for cell in cells:
        place = places.setdefault((cell.account_id, cell.region), {"tenants": set(), "alias": None, "partition": None})
        place["tenants"].add(cell.tenant_id)
        place["alias"] = place["alias"] or cell.account_alias
        place["partition"] = place["partition"] or cell.partition
    return [
        SharedPlace(
            account_id=account_id,
            region=region,
            tenants=tuple(sorted(place["tenants"])),
            account_alias=place["alias"],
            partition=place["partition"] or "aws",
        )
        for (account_id, region), place in sorted(places.items())
        if len(place["tenants"]) > 1
    ]


# --- whether the guard is there -----------------------------------------------------------------------


@dataclass(frozen=True)
class AttachedPolicy:
    """A service control policy on an account or on one of its parents."""

    name: str
    attached_to: str  # ON_ACCOUNT | ON_UNIT | ON_ROOT
    content: str  # the policy's JSON text


@dataclass(frozen=True)
class Status:
    """What is known of the guard on one account."""

    state: str  # VERIFIED | NOT_FOUND | UNKNOWN
    checked_at: str
    policy_name: str | None = None  # with VERIFIED: the policy that holds the statements, or most of them
    attached_to: str | None = None  # with VERIFIED: where that policy is attached
    detail: str | None = None  # why it was not found or could not be checked


def unknown(checked_at: str, detail: str) -> Status:
    return Status(state=UNKNOWN, checked_at=checked_at, detail=detail)


def not_bound(checked_at: str) -> Status:
    """The state of the guard on the management account of an organization, which no service control policy binds."""
    return Status(state=NOT_FOUND, checked_at=checked_at, detail=MANAGEMENT_ACCOUNT)


def _statements(content: str) -> list[Any] | None:
    """The statements of a policy's text. ``None`` for a text that cannot be read as one policy.

    That is a text that is not JSON, and one that holds a name twice in one
    object: it is counted among the policies that could not be parsed, and
    nothing of it is the guard's.
    """
    try:
        document = json.loads(content, object_pairs_hook=_each_name_once)
    except ValueError:
        return None
    found = document.get("Statement") if isinstance(document, dict) else None
    return found if isinstance(found, list) else [found] if isinstance(found, dict) else []


def _listed(names: Sequence[str]) -> str:
    return ", ".join(names)


def evaluate(
    policies: Sequence[AttachedPolicy], checked_at: str, *, guard: Guard | None = None, partition: str = "aws"
) -> Status:
    """``verified`` or ``not_found`` for the policies on an account and on its parents, nearest first.

    ``guard`` is the guard to look for, by default the one of this package.
    Without one the state is ``unknown``. ``partition`` is the partition of
    the account: a statement counts when it is attached in the form that
    matches resources there (``in_partition``).
    """
    guard = guard if guard is not None else load_guard()
    if guard is None:
        return unknown(checked_at, NO_STATEMENTS)
    held: list[set[Normalised]] = []
    named: set[str] = set()
    unparsed = 0
    for policy in policies:
        statements = _statements(policy.content)
        if statements is None:
            unparsed += 1
            held.append(set())
            continue
        held.append({normalised for statement in statements if (normalised := normalise(statement)) is not None})
        named.update(s.get("Sid") for s in statements if isinstance(s, dict) and isinstance(s.get("Sid"), str))
    found_in: dict[str, int] = {}
    elsewhere: list[str] = []  # attached as rendered, in a form that matches nothing in this partition
    for position, sid in enumerate(guard.sids):
        statement = guard.statements[position]
        as_rendered = normalise(statement)
        required = normalise(in_partition(statement, partition))
        index = next((i for i, statements in enumerate(held) if required in statements), None)
        if index is not None:
            found_in[sid] = index
        elif as_rendered != required and any(as_rendered in statements for statements in held):
            elsewhere.append(sid)
    missing = [sid for sid in guard.sids if sid not in found_in]
    if not missing:
        indexes = list(found_in.values())
        most = max(sorted(set(indexes)), key=indexes.count)  # the policy with most statements; the nearest on a tie
        spread = len(set(indexes))
        return Status(
            state=VERIFIED,
            checked_at=checked_at,
            policy_name=policies[most].name,
            attached_to=policies[most].attached_to,
            detail=None if spread == 1 else f"The guard's statements are spread over {spread} policies.",
        )
    differing = [sid for sid in missing if sid in named and sid not in elsewhere]
    absent = [sid for sid in missing if sid not in named and sid not in elsewhere]
    total = len(guard.sids)
    read = "policy that was read" if len(policies) == 1 else "policies that were read"
    parts = [
        f"{len(found_in)} of the guard's {total} statements were found in the {len(policies)} service control {read}."
    ]
    if absent:
        parts.append(f"Not found: {_listed(absent)}.")
    if differing:
        parts.append(
            f"Found under the guard's name but not equal to the guard's statement: {_listed(differing)}. "
            "A statement that was changed is not counted."
        )
    if elsewhere:
        parts.append(
            f"Attached, and naming resources of another partition than this account's ({partition}), where they "
            f"match nothing: {_listed(elsewhere)}."
        )
    if unparsed:
        parts.append(f"{unparsed} of the policies could not be parsed.")
    return Status(state=NOT_FOUND, checked_at=checked_at, detail=" ".join(parts))
