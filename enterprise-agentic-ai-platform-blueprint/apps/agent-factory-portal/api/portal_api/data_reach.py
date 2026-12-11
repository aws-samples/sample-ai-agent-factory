# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0
"""What the role an agent's Runtime runs as can reach, beside what the registration declares. Pure rules.

"Observed" has one basis: the identity policies of the role (inline and
attached). They are the only place where a Runtime is tied to a bucket, a
knowledge base or a Memory. It is an upper bound read from ``Allow``
statements. Not evaluated: ``Deny`` statements, conditions, permissions
boundaries, organization policies, the resource policies of the stores, and
session policies. No policy simulator is called, and nothing inside a store
is ever read.

``reach`` reads the policy documents. For each ``Allow`` statement it looks
at what the actions can do to each kind of store, and at what the resources
name:

- one store by its ARN: the store is listed, with ``read``, ``write`` or
  ``read_write``;
- every store of a kind (``*``, ``arn:aws:s3:::*``, ``.../knowledge-base/*``):
  the kind is unbounded. For a kind whose classification is compared that
  is a finding. "Every" is decided from the part of the resource that names
  the store, which must be a wildcard and nothing else: a name family such
  as ``arn:aws:s3:::team-*`` is a pattern, whatever names it happens to
  cover;
- some stores by a pattern (``arn:aws:s3:::team-*``): counted, and neither
  listed nor compared. One exception: a pattern that covers the Memory the
  registration names. The id of a Memory ends in characters the service
  adds, so a role that is made before its Memory can only name the family
  (``.../memory/<name>-*``). That Memory is then listed and compared like
  one named by its ARN.

Which actions reach the data of a kind is a fixed list (``_DATA_ACTIONS``).
Only an action that IAM authorizes against the store itself is on it. An
action that takes no resource, and so can only be allowed on ``*``, says
nothing about which stores are reached: ``bedrock:RetrieveAndGenerate`` is
such an action, and what it retrieves from is decided by ``bedrock:Retrieve``.

``NotAction`` is read as every action, and ``NotResource`` as every
resource: both are upper bounds, as everything here is. A statement with a
``Condition`` is read like any other and its stores are marked conditional.

``assess`` compares. Two principles, the same as for the risk rules: each
finding names its cause, and what is not known (a tag that could not be
read, a guardrail that cannot be attributed, an agent with no registration,
a policy of the role that was not read) raises no finding and is said under
``limits``. ``comparison`` says which of the two an empty list of findings
is: nothing found, or not everything compared. No sentence names a store,
a role or an account.
"""

from __future__ import annotations

import functools
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any

S3_BUCKET = "s3_bucket"
KNOWLEDGE_BASE = "knowledge_base"
MEMORY = "memory"
DYNAMODB_TABLE = "dynamodb_table"
SECRET = "secret"  # noqa: S105 - the name of a kind of store, not a secret
KINDS = (S3_BUCKET, KNOWLEDGE_BASE, MEMORY, DYNAMODB_TABLE, SECRET)
# The kinds whose classification tag is read and compared. A table and a secret are listed, and
# said to be unbounded when every one of them is allowed, and are part of no finding.
CLASSIFIED_KINDS = (S3_BUCKET, KNOWLEDGE_BASE, MEMORY)

READ, WRITE, READ_WRITE = "read", "write", "read_write"
# Least to most sensitive: the four values of the registration schema.
CLASSIFICATIONS = ("public", "internal", "confidential", "restricted")
SENSITIVE = ("confidential", "restricted")
CODE_ARTIFACT = "code_artifact"
BASIS = "the identity policies of the role the Runtime runs as"

# For each kind: the IAM service prefix, the actions that read its data and the actions that write it.
_DATA_ACTIONS: dict[str, tuple[str, tuple[str, ...], tuple[str, ...]]] = {
    S3_BUCKET: (
        "s3",
        (
            "GetObject",
            "GetObjectVersion",
            "GetObjectAttributes",
            "GetObjectTagging",
            "GetObjectAcl",
            "ListBucket",
            "ListBucketVersions",
        ),
        (
            "PutObject",
            "DeleteObject",
            "DeleteObjectVersion",
            "PutObjectTagging",
            "PutObjectAcl",
            "RestoreObject",
            "AbortMultipartUpload",
        ),
    ),
    # Not RetrieveAndGenerate, and not GetDocumentContent: IAM gives neither a resource, so each can
    # only be allowed on "*", and each also needs bedrock:Retrieve on the knowledge base it reads.
    KNOWLEDGE_BASE: (
        "bedrock",
        ("Retrieve",),
        ("IngestKnowledgeBaseDocuments", "DeleteKnowledgeBaseDocuments", "StartIngestionJob"),
    ),
    MEMORY: (
        "bedrock-agentcore",
        (
            "GetEvent",
            "ListEvents",
            "ListActors",
            "ListSessions",
            "GetMemoryRecord",
            "ListMemoryRecords",
            "RetrieveMemoryRecords",
        ),
        (
            "CreateEvent",
            "DeleteEvent",
            "DeleteMemoryRecord",
            "BatchCreateMemoryRecords",
            "BatchUpdateMemoryRecords",
            "BatchDeleteMemoryRecords",
            "StartMemoryExtractionJob",
        ),
    ),
    DYNAMODB_TABLE: (
        "dynamodb",
        ("GetItem", "BatchGetItem", "Query", "Scan"),
        ("PutItem", "UpdateItem", "DeleteItem", "BatchWriteItem"),
    ),
    SECRET: ("secretsmanager", ("GetSecretValue",), ("PutSecretValue", "UpdateSecret", "DeleteSecret")),
}
APPLY_GUARDRAIL = "bedrock:applyguardrail"
# Said in place of an error code when what a registration names as its Memory is not a Memory id.
NOT_A_MEMORY_ID = "NotAMemoryId"

_PARTITION = r"aws[a-z-]{0,10}"
_REGION = r"[a-z0-9-]{1,30}"
_ACCOUNT = r"[0-9]{12}"
# One store named by its ARN, with nothing left to a wildcard in the part that names it.
_NAMED: dict[str, re.Pattern[str]] = {
    S3_BUCKET: re.compile(
        rf"arn:(?P<partition>{_PARTITION}):s3:::(?P<name>[A-Za-z0-9][A-Za-z0-9._-]{{1,62}})(?:/.*)?", re.ASCII
    ),
    KNOWLEDGE_BASE: re.compile(
        rf"arn:(?P<partition>{_PARTITION}):bedrock:(?P<region>{_REGION}):(?P<account>{_ACCOUNT}):"
        r"knowledge-base/(?P<name>[0-9A-Za-z]{1,64})",
        re.ASCII,
    ),
    MEMORY: re.compile(
        rf"arn:(?P<partition>{_PARTITION}):bedrock-agentcore:(?P<region>{_REGION}):(?P<account>{_ACCOUNT}):"
        r"memory/(?P<name>[A-Za-z][A-Za-z0-9_-]{0,110})",
        re.ASCII,
    ),
    DYNAMODB_TABLE: re.compile(
        rf"arn:(?P<partition>{_PARTITION}):dynamodb:(?P<region>{_REGION}):(?P<account>{_ACCOUNT}):"
        r"table/(?P<name>[A-Za-z0-9_.-]{1,255})(?:/.*)?",
        re.ASCII,
    ),
    # A secret's ARN ends with six characters the service adds, which a policy usually leaves to a wildcard.
    SECRET: re.compile(
        rf"arn:(?P<partition>{_PARTITION}):secretsmanager:(?P<region>{_REGION}):(?P<account>{_ACCOUNT}):"
        r"secret:(?P<name>[A-Za-z0-9/_+=.@-]{1,512}?)(?:-\?{6}|-\*|\*)?",
        re.ASCII,
    ),
}
# The id of an AgentCore Memory, as the service forms one: a name, a hyphen and ten characters.
MEMORY_ID = re.compile(r"[A-Za-z][A-Za-z0-9_-]{0,99}-[A-Za-z0-9]{10}", re.ASCII)
_GUARDRAIL = re.compile(
    rf"arn:(?P<partition>{_PARTITION}):bedrock:(?P<region>{_REGION}):(?P<account>{_ACCOUNT}):guardrail/(?P<name>[a-z0-9]{{1,64}})",
    re.ASCII,
)
# What marks a resource as naming stores of a kind at all, when it names neither one nor all of them.
_SHAPE: dict[str, str] = {
    S3_BUCKET: ":s3:::",
    KNOWLEDGE_BASE: ":knowledge-base/",
    MEMORY: ":memory/",
    DYNAMODB_TABLE: ":table/",
    SECRET: ":secret:",
}
GUARDRAIL_SHAPE = ":guardrail/"
# An Amazon S3 access point, with or without the object it leads to. A policy can name one in place
# of a bucket, and which bucket is behind it is not in the policy.
_ACCESS_POINT = re.compile(rf"arn:{_PARTITION}:s3:[a-z0-9*?-]{{0,30}}:[0-9*?]{{0,12}}:accesspoint/.+", re.ASCII)


@functools.lru_cache(maxsize=2048)
def _pattern(pattern: str) -> re.Pattern[str]:
    """An IAM pattern as a regular expression: ``*`` is any run of characters, ``?`` any one, nothing else special."""
    parts = (".*" if char == "*" else "." if char == "?" else re.escape(char) for char in pattern.lower())
    return re.compile("".join(parts), re.DOTALL)


def matches(pattern: str, value: str) -> bool:
    """Whether an IAM pattern covers a value. Case is not looked at: an action name has none in IAM."""
    return _pattern(pattern).fullmatch(value.lower()) is not None


def _as_list(value: Any) -> list[str]:
    if isinstance(value, str):
        return [value]
    return [item for item in value if isinstance(item, str)] if isinstance(value, list) else []


def _access(kind: str, actions: Iterable[str]) -> str | None:
    """What some action patterns can do to the data of a kind of store, or ``None`` when they do nothing to it."""
    service, reads, writes = _DATA_ACTIONS[kind]
    patterns = list(actions)

    def any_of(names: tuple[str, ...]) -> bool:
        return any(matches(pattern, f"{service}:{name}") for pattern in patterns for name in names)

    can_read, can_write = any_of(reads), any_of(writes)
    return READ_WRITE if can_read and can_write else READ if can_read else WRITE if can_write else None


# For each kind, the names of two stores that do not exist. The two share no character but the ones
# every name of the kind has, and are the shortest and the longest a name can be (or, where every
# name has one length, of that length). A pattern that covers both therefore holds nothing but
# wildcards where the name goes, and covers a name of every length: it names every store, and no
# name family does. Compared without case, as everything here is.
_PROBE_NAMES: dict[str, tuple[str, str]] = {
    S3_BUCKET: ("aaa", "9" * 63),
    KNOWLEDGE_BASE: ("a" * 10, "9" * 10),
    MEMORY: ("a-" + "a" * 10, "z" + "9" * 47 + "-" + "9" * 10),
    DYNAMODB_TABLE: ("aaa", "9" * 255),
    SECRET: ("a-" + "a" * 6, "9" * 64 + "-" + "9" * 6),
}
_GUARDRAIL_PROBE_NAMES = ("a" * 12, "9" * 12)


def _probes(kind: str, partition: str, region: str, account_id: str) -> tuple[str, str]:
    """Two stores of a kind that do not exist, in the Runtime's account and Region, each by its ARN.

    A resource that covers both covers every store of that kind there; one
    that covers neither names none this way.
    """
    head = {
        S3_BUCKET: f"arn:{partition}:s3:::",
        KNOWLEDGE_BASE: f"arn:{partition}:bedrock:{region}:{account_id}:knowledge-base/",
        MEMORY: f"arn:{partition}:bedrock-agentcore:{region}:{account_id}:memory/",
        DYNAMODB_TABLE: f"arn:{partition}:dynamodb:{region}:{account_id}:table/",
        SECRET: f"arn:{partition}:secretsmanager:{region}:{account_id}:secret:",
    }[kind]
    one, two = _PROBE_NAMES[kind]
    return f"{head}{one}", f"{head}{two}"


def _store_part(kind: str, resource: str) -> str:
    """A resource without what a policy may add behind the name of the store: an object key, an index of a table.

    Whether every store is named is a matter of the store's name alone:
    ``arn:aws:s3:::*/reports/*`` names every bucket, whatever keys it names.
    """
    if kind == S3_BUCKET:
        return resource.split("/", 1)[0]
    if kind == DYNAMODB_TABLE:
        head, marker, tail = resource.partition(":table/")
        return f"{head}{marker}{tail.split('/', 1)[0]}" if marker else resource
    return resource


def _covers_all(resource: str, probes: tuple[str, str]) -> bool:
    return all(matches(resource, arn) for arn in probes)


@dataclass(frozen=True)
class Store:
    """One data store the policies name by its ARN."""

    kind: str
    resource: str  # the store's ARN; for a bucket, the bucket's own ARN whatever keys the policy names
    name: str  # the bucket's name, the knowledge base's id, the Memory's id, the table's or the secret's name
    access: str  # read | write | read_write
    conditional: bool = False  # every statement that grants it carries a condition, which is not evaluated
    account_id: str | None = None  # None for a bucket: its ARN names no account
    region: str | None = None


@dataclass(frozen=True)
class Reach:
    """What a role's identity policies allow it to reach: an upper bound."""

    stores: tuple[Store, ...] = ()
    # The kinds of which every store is allowed, in the order of ``KINDS``.
    unbounded: tuple[str, ...] = ()
    # Of those, the kinds that are unbounded only by statements that carry a condition.
    unbounded_conditional: frozenset[str] = frozenset()
    # How many resources name stores by a pattern that is neither one store nor every store.
    patterns: int = 0
    # Of those, how many name Memory resources and do not cover the Memory the registration names.
    memory_patterns: int = 0
    # A pattern covers the Memory the registration names, which is therefore among ``stores``.
    declared_memory_by_pattern: bool = False
    # How many resources name an Amazon S3 access point. The bucket behind one is not known.
    access_points: int = 0
    guardrails: tuple[str, ...] = ()  # the guardrails an ApplyGuardrail statement names, by ARN
    guardrails_unbounded: bool = False  # ApplyGuardrail on every guardrail, or on a pattern of them


def reach(
    documents: Iterable[Any],
    account_id: str,
    region: str,
    partition: str = "aws",
    *,
    declared_memory_id: str | None = None,
) -> Reach:
    """What these policy documents allow the role to reach, in the Runtime's account and Region.

    ``declared_memory_id`` is what the registration names as its Memory.
    It is free text, and counts only when it has the form of a Memory id
    (``MEMORY_ID``). A pattern of Memory resources that covers that Memory,
    in the Runtime's account and Region, lists it as a store: the pattern
    is how a role names a Memory whose id the service completes.
    """
    probes = {kind: _probes(kind, partition, region, account_id) for kind in KINDS}
    guardrail_head = f"arn:{partition}:bedrock:{region}:{account_id}:guardrail/"
    guardrail_probes = (f"{guardrail_head}{_GUARDRAIL_PROBE_NAMES[0]}", f"{guardrail_head}{_GUARDRAIL_PROBE_NAMES[1]}")
    declared_memory = None
    if declared_memory_id and MEMORY_ID.fullmatch(declared_memory_id):
        declared_memory = f"arn:{partition}:bedrock-agentcore:{region}:{account_id}:memory/{declared_memory_id}"
    found: dict[tuple[str, str], Store] = {}
    unbounded: dict[str, bool] = {}  # kind -> whether every statement that makes it so carries a condition
    patterns: set[str] = set()
    memory_patterns: set[str] = set()
    access_points: set[str] = set()
    declared_by_pattern = False
    guardrails: set[str] = set()
    guardrails_unbounded = False

    def all_of(kind: str, conditional: bool) -> None:
        unbounded[kind] = unbounded.get(kind, True) and conditional

    for document in documents:
        statements = document.get("Statement") if isinstance(document, dict) else None
        for statement in statements if isinstance(statements, list) else [statements]:
            if not isinstance(statement, dict) or statement.get("Effect") != "Allow":
                continue
            conditional = bool(statement.get("Condition"))
            # NotAction: every action but those named. Read as every action, which is the upper bound.
            actions = ["*"] if "NotAction" in statement else _as_list(statement.get("Action"))
            # NotResource: every resource but those named. Read as every resource.
            resources = ["*"] if "NotResource" in statement else _as_list(statement.get("Resource"))
            for kind in KINDS:
                access = _access(kind, actions)
                if access is None:
                    continue
                for resource in resources:
                    if _covers_all(_store_part(kind, resource), probes[kind]):
                        all_of(kind, conditional)
                        continue
                    named = _NAMED[kind].fullmatch(resource)
                    if named is None or named.group("name").endswith("/"):
                        # Neither one store nor all of them: stores named by a pattern, or nothing of this kind.
                        named = None
                        if _SHAPE[kind] in resource and ("*" in resource or "?" in resource):
                            patterns.add(resource)
                            if kind == MEMORY:
                                # A pattern that covers the Memory the registration names lists that one.
                                covers = declared_memory is not None and matches(resource, declared_memory)
                                named = _NAMED[MEMORY].fullmatch(declared_memory or "") if covers else None
                                if named is None:
                                    memory_patterns.add(resource)
                                else:
                                    declared_by_pattern = True
                        elif kind == S3_BUCKET and _ACCESS_POINT.fullmatch(resource):
                            access_points.add(resource)
                        if named is None:
                            continue
                    parts = named.groupdict()
                    arn = f"arn:{parts['partition']}:s3:::{parts['name']}" if kind == S3_BUCKET else _whole(kind, parts)
                    key = (kind, arn)
                    before = found.get(key)
                    found[key] = Store(
                        kind=kind,
                        resource=arn,
                        name=parts["name"],
                        access=_both(before.access, access) if before else access,
                        conditional=(before.conditional if before else True) and conditional,
                        account_id=parts.get("account"),
                        region=parts.get("region"),
                    )
            if any(matches(action, APPLY_GUARDRAIL) for action in actions):
                for resource in resources:
                    if _covers_all(resource, guardrail_probes):
                        guardrails_unbounded = True
                    elif _GUARDRAIL.fullmatch(resource):
                        guardrails.add(resource)
                    elif GUARDRAIL_SHAPE in resource:
                        guardrails_unbounded = True  # a pattern of guardrails: which one applies is not known
    order = {kind: index for index, kind in enumerate(KINDS)}
    return Reach(
        stores=tuple(sorted(found.values(), key=lambda store: (order[store.kind], store.resource))),
        unbounded=tuple(kind for kind in KINDS if kind in unbounded),
        unbounded_conditional=frozenset(kind for kind, conditional in unbounded.items() if conditional),
        patterns=len(patterns),
        memory_patterns=len(memory_patterns),
        declared_memory_by_pattern=declared_by_pattern,
        access_points=len(access_points),
        guardrails=tuple(sorted(guardrails)),
        guardrails_unbounded=guardrails_unbounded,
    )


def _whole(kind: str, parts: dict[str, str]) -> str:
    """The ARN of a store that is not a bucket, without what a policy may add behind its name."""
    service, resource = {
        KNOWLEDGE_BASE: ("bedrock", "knowledge-base/"),
        MEMORY: ("bedrock-agentcore", "memory/"),
        DYNAMODB_TABLE: ("dynamodb", "table/"),
        SECRET: ("secretsmanager", "secret:"),
    }[kind]
    return f"arn:{parts['partition']}:{service}:{parts['region']}:{parts['account']}:{resource}{parts['name']}"


def _both(one: str, other: str) -> str:
    return one if one == other else READ_WRITE


def memory_id_of(value: Any) -> str | None:
    """The id of the Memory a registration names: the value itself, or the id inside a Memory's ARN."""
    word = value.strip() if isinstance(value, str) else ""
    named = _NAMED[MEMORY].fullmatch(word)
    return named.group("name") if named else word or None


def classification(value: Any) -> str | None:
    """A classification tag's value as one of the four classifications, in any case. ``None`` for anything else."""
    word = value.strip().lower() if isinstance(value, str) else ""
    return word if word in CLASSIFICATIONS else None


# --- what was read about the stores (filled by portal_api/aws/datastores.py) -------------------------


@dataclass(frozen=True)
class TagRead:
    """The classification tag of one store. ``read`` is False when its tags could not be read."""

    read: bool = False
    value: str | None = None  # the tag's value as written; None when the store carries no such tag
    error: str | None = None  # the error code when the tags could not be read


@dataclass(frozen=True)
class MemoryRead:
    """The settings of one AgentCore Memory. Never an event or a record of it."""

    memory_id: str
    resource: str | None  # None when what the registration names is not a Memory id
    read: bool = False
    error: str | None = None
    customer_managed_key: bool | None = None
    event_expiry_days: int | None = None
    strategies: int | None = None
    tag: TagRead = TagRead()


@dataclass(frozen=True)
class GuardrailRead:
    """The sensitive-information policy of one guardrail: which types of personal data, and how many patterns."""

    arn: str
    read: bool = False
    error: str | None = None
    pii: Mapping[str, str] = field(default_factory=dict)  # entity type -> BLOCK | ANONYMIZE | NONE
    regexes: int = 0

    @property
    def has_policy(self) -> bool:
        return bool(self.pii) or self.regexes > 0


@dataclass(frozen=True)
class Observation:
    """Everything that was read for one role: its policies, and the settings and tags of what they name."""

    reach: Reach = Reach()
    policies_read: int = 0
    policies_truncated: bool = False  # the role carries more policies than were read
    policies_unread: tuple[str, ...] = ()  # the error codes of the policies that could not be read
    tags: Mapping[str, TagRead] = field(default_factory=dict)  # by the ARN of a bucket or a knowledge base
    memories: Mapping[str, MemoryRead] = field(default_factory=dict)  # by Memory id
    guardrails: Mapping[str, GuardrailRead] = field(default_factory=dict)  # by ARN
    # When it was read. An observation is kept and served again: what it says is as of this time.
    read_at: str | None = None

    @property
    def complete(self) -> bool:
        """Whether nothing that was asked for failed: such an observation can be kept for its whole lifetime."""
        return (
            not self.policies_unread
            and all(tag.read for tag in self.tags.values())
            and all(read.read or read.error == NOT_A_MEMORY_ID for read in self.memories.values())
            and all(read.read for read in self.guardrails.values())
        )


# --- the comparison ----------------------------------------------------------------------------------


@dataclass(frozen=True)
class Declared:
    """What the registration says about data. ``registered`` False: there is no registration to say anything."""

    registered: bool = False
    data_classification: str | None = None
    memory_id: str | None = None


@dataclass(frozen=True)
class StoreView:
    kind: str
    resource: str
    access: str
    conditional: bool = False
    label: str | None = None  # "code_artifact": the bucket of the Runtime's own code
    classification: str | None = None
    declared: bool | None = None  # the registration names it; None where a registration cannot name one


@dataclass(frozen=True)
class MemoryView:
    memory_id: str
    resource: str | None = None  # None for a declared Memory of which nothing was read
    declared: bool | None = None
    granted: bool | None = None
    customer_managed_key: bool | None = None
    event_expiry_days: int | None = None
    strategies: int | None = None
    classification: str | None = None


@dataclass(frozen=True)
class GuardrailView:
    """The guardrails the role names. ``state`` is ``named``, ``none``, or a word that ``detail`` explains.

    Those words are ``inference_gateway`` (applied at the platform inference
    gateway), ``not_attributable`` (the role may apply any guardrail) and
    ``not_readable`` (a named guardrail could not be read).
    ``sensitive_information`` is None for ``named`` when every named
    guardrail was read and none holds such a policy.
    """

    state: str
    count: int | None = None
    detail: str | None = None
    sensitive_information: dict[str, int] | None = None


@dataclass(frozen=True)
class DataFinding:
    code: str
    severity: str
    detail: str


# What an empty list of findings means.
COMPLETE = "complete"  # every comparison was made, and nothing but the standing limits applies
PARTIAL = "partial"  # something was not read or not compared, and ``limits`` says what
NOT_REGISTERED = "not_registered"  # no registration: nothing was compared with one


@dataclass(frozen=True)
class Assessment:
    stores: tuple[StoreView, ...] = ()
    counts: dict[str, int] = field(default_factory=dict)  # stores per kind
    unbounded: tuple[str, ...] = ()
    memory: tuple[MemoryView, ...] = ()
    guardrail: GuardrailView = GuardrailView(state="none")
    findings: tuple[DataFinding, ...] = ()
    limits: tuple[str, ...] = ()
    comparison: str = COMPLETE  # COMPLETE | PARTIAL | NOT_REGISTERED


# What the comparison never covers. Said on every answer, with or without findings.
ALWAYS_LIMITS = (
    "Deny statements, conditions, permissions boundaries and organization policies were not evaluated.",
    "The resource policies of the stores and session policies were not evaluated, so a store that grants "
    "the role through its own policy is not listed.",
    "Data reached by a tool behind the Tool Gateway is reached with the tool's identity and is not listed.",
    "Five kinds of store are recognised: S3 buckets, knowledge bases, AgentCore Memory resources, DynamoDB "
    "tables and Secrets Manager secrets. Data the role reaches in any other kind of store is not listed.",
)
_KIND_WORDS = {
    S3_BUCKET: "S3 bucket",
    KNOWLEDGE_BASE: "knowledge base",
    MEMORY: "AgentCore Memory resource",
}
NEVER_COMPARED = (
    "DynamoDB tables and Secrets Manager secrets are listed, and are not classified or compared with the registration."
)
GUARDRAIL_AT_GATEWAY = (
    "The Runtime uses the platform inference gateway. The guardrail is applied there and cannot be "
    "attributed from the cell."
)
GUARDRAIL_ANY = (
    "The role may apply any guardrail, or guardrails named by a pattern, so which guardrail applies to this "
    "agent cannot be told from its policies."
)
PATTERNS = "What a pattern covers was not listed or compared."
PATTERNS_BUT_THE_DECLARED_MEMORY = (
    "Of what a pattern covers, only the Memory the registration names was listed and compared."
)
MEMORY_BY_PATTERN = (
    "The role's policies name AgentCore Memory resources by a pattern that covers no Memory the registration "
    "names. Whether the role can use a Memory the registration does not name cannot be told from a pattern, "
    "so no finding was raised from it."
)
# Why the settings of the Memory a registration names are not there. Nothing of a Memory is read
# unless the role's policies grant it: what a registration names is not the reader's to look up.
DECLARED_MEMORY_NOT_GRANTED = (
    "The Memory the registration names is not granted by the role's policies, so nothing was read of it."
)
DECLARED_MEMORY_NOT_KNOWN_GRANTED = (
    "The Memory the registration names is not granted by the policies of the role that were read, so nothing "
    "was read of it."
)
ABSENCE_NOT_CONCLUDED = (
    "Not every policy of the role was read, so no finding was raised from what the policies do not name: a "
    "Memory that is not granted, or a guardrail without a sensitive-information policy."
)
_SEVERITY_ORDER = ("high", "medium", "low")


def _count(number: int, one: str, many: str | None = None) -> str:
    return f"{number} {one if number == 1 else many or f'{one}s'}"


def _rank(word: str | None) -> int:
    return CLASSIFICATIONS.index(word) if word in CLASSIFICATIONS else -1


def _guardrail(observation: Observation, inference_gateway: bool | None, limits: list[str]) -> GuardrailView:
    found = observation.reach
    if found.guardrails_unbounded:
        limits.append(GUARDRAIL_ANY)
        return GuardrailView(state="not_attributable", detail=GUARDRAIL_ANY)
    if not found.guardrails:
        if inference_gateway is True:
            limits.append(GUARDRAIL_AT_GATEWAY)
            return GuardrailView(state="inference_gateway", detail=GUARDRAIL_AT_GATEWAY)
        return GuardrailView(state="none", count=0)
    reads = [observation.guardrails.get(arn) for arn in found.guardrails]
    unread = [arn for arn, read in zip(found.guardrails, reads, strict=True) if read is None or not read.read]
    with_policy = [read for read in reads if read is not None and read.read and read.has_policy]
    count = len(found.guardrails)
    limits.append(
        "Of each guardrail the working draft was read, which can differ from the version the Runtime applies."
    )
    if unread and not with_policy:
        codes = sorted({read.error for read in reads if read is not None and read.error})
        why = f" ({', '.join(codes)})" if codes else ""
        detail = (
            f"{_count(len(unread), 'guardrail')} the role names could not be read{why}, so whether a "
            "sensitive-information policy applies is not known."
        )
        limits.append(detail)
        return GuardrailView(state="not_readable", count=count, detail=detail)
    if not with_policy:
        return GuardrailView(state="named", count=count)
    actions: dict[str, set[str]] = {}
    for read in with_policy:
        for entity, action in read.pii.items():
            actions.setdefault(entity, set()).add(str(action).upper())
    blocked = sum(1 for seen in actions.values() if "BLOCK" in seen)
    anonymized = sum(1 for seen in actions.values() if "BLOCK" not in seen and "ANONYMIZE" in seen)
    detail = None
    if unread:
        detail = f"{_count(len(unread), 'guardrail')} the role names could not be read."
        limits.append(detail)
    return GuardrailView(
        state="named",
        count=count,
        detail=detail,
        sensitive_information={
            "pii_entity_types": len(actions),
            "blocked": blocked,
            "anonymized": anonymized,
            "regexes": sum(read.regexes for read in with_policy),
        },
    )


def assess(
    declared: Declared,
    observation: Observation,
    *,
    code_bucket: str | None = None,
    inference_gateway: bool | None = None,
    max_policies: int = 20,
) -> Assessment:
    """Declared beside observed: the stores, the Memory resources, the guardrail, the findings and the limits."""
    found = observation.reach
    limits = list(ALWAYS_LIMITS)
    findings: list[DataFinding] = []
    registered = declared.registered
    level = classification(declared.data_classification) if registered else None
    if not registered:
        limits.append("The agent has no registration, so nothing is declared to compare with.")
    elif level is None:
        limits.append("The registration declares no data classification that could be compared.")
    if observation.policies_truncated:
        limits.append(f"The role carries more policies than the {max_policies} that were read.")
    if observation.policies_unread:
        codes = ", ".join(sorted(set(observation.policies_unread)))
        limits.append(
            f"{_count(len(observation.policies_unread), 'policy', 'policies')} of the role could not be read "
            f"({codes}), so what is listed can be incomplete."
        )
    # Whether every policy of the role was read. What the policies do not name is known only then.
    whole = not observation.policies_truncated and not observation.policies_unread
    if not whole and registered:
        limits.append(ABSENCE_NOT_CONCLUDED)
    if found.patterns:
        covered = PATTERNS_BUT_THE_DECLARED_MEMORY if found.declared_memory_by_pattern else PATTERNS
        limits.append(f"{_count(found.patterns, 'resource is', 'resources are')} named by a pattern. {covered}")
    if found.memory_patterns and registered:
        limits.append(MEMORY_BY_PATTERN)
    if found.access_points:
        limits.append(
            f"{_count(found.access_points, 'resource names', 'resources name')} an S3 access point. The bucket "
            "behind an access point is not listed or compared."
        )
    if any(kind not in CLASSIFIED_KINDS for kind in (*found.unbounded, *(store.kind for store in found.stores))):
        limits.append(NEVER_COMPARED)

    # The stores, each with what was read of its classification tag.
    named_memory = {store.name: store for store in found.stores if store.kind == MEMORY}
    stores: list[StoreView] = []
    unread_tags: list[str] = []
    not_asked = odd_values = 0
    above: list[str] = []
    untagged = 0
    for store in found.stores:
        label = CODE_ARTIFACT if store.kind == S3_BUCKET and code_bucket and store.name == code_bucket else None
        if store.kind == MEMORY:
            memory_read = observation.memories.get(store.name)
            # A Memory whose settings could not be read has no tag read either, for the same reason.
            tag = (
                None
                if memory_read is None
                else memory_read.tag
                if memory_read.read
                else TagRead(error=memory_read.error)
            )
        else:
            tag = observation.tags.get(store.resource)
        word = classification(tag.value) if tag is not None and tag.read else None
        stores.append(
            StoreView(
                kind=store.kind,
                resource=store.resource,
                access=store.access,
                conditional=store.conditional,
                label=label,
                classification=word,
                declared=(store.name == declared.memory_id) if store.kind == MEMORY and registered else None,
            )
        )
        if store.kind not in CLASSIFIED_KINDS or label == CODE_ARTIFACT:
            continue  # never classified, or the Runtime's own code: part of no finding
        if tag is None:
            not_asked += 1
        elif not tag.read:
            unread_tags.append(tag.error or "not read")
        elif word is None:
            untagged += 1
            odd_values += 1 if tag.value else 0
        elif level is not None and _rank(word) > _rank(level):
            above.append(word)
    if unread_tags:
        codes = ", ".join(sorted(set(unread_tags)))
        limits.append(f"The classification tag of {_count(len(unread_tags), 'store')} could not be read ({codes}).")
    if not_asked:
        limits.append(
            f"{_count(not_asked, 'store was', 'stores were')} not read for a classification tag: in another "
            "account or Region than the Runtime, or beyond what is read in one pass."
        )
    if odd_values:
        limits.append(
            f"{_count(odd_values, 'store carries', 'stores carry')} a classification tag whose value is not "
            f"one of {', '.join(CLASSIFICATIONS)}. It counts as no classification."
        )

    # The Memory resources: those the policies name, and the one the registration names.
    every_memory = MEMORY in found.unbounded
    ids = list(named_memory)
    if registered and declared.memory_id and declared.memory_id not in named_memory:
        ids.append(declared.memory_id)
    memory: list[MemoryView] = []
    without_key = 0
    for memory_id in ids:
        read = observation.memories.get(memory_id)
        # Not granted is known only when every policy was read: one that was not can grant it.
        granted = True if memory_id in named_memory or every_memory else False if whole else None
        known = read is not None and read.read
        if read is None and not granted:
            # The Memory the registration names, which no policy that was read grants. Not read on
            # purpose, whether such a Memory exists or not.
            limits.append(DECLARED_MEMORY_NOT_GRANTED if granted is False else DECLARED_MEMORY_NOT_KNOWN_GRANTED)
        elif read is None:
            limits.append(
                "An AgentCore Memory resource was not read: it is in another account or Region than the "
                "Runtime, or beyond what is read in one pass."
            )
        elif not read.read and read.error == NOT_A_MEMORY_ID:
            limits.append("What the registration names as its Memory is not a Memory id, so nothing was read of it.")
        elif not read.read:
            limits.append(f"An AgentCore Memory resource could not be read ({read.error or 'not read'}).")
        memory.append(
            MemoryView(
                memory_id=memory_id,
                resource=(
                    read.resource
                    if read is not None
                    else named_memory[memory_id].resource
                    if memory_id in named_memory
                    else None
                ),
                declared=(memory_id == declared.memory_id) if registered else None,
                granted=granted,
                customer_managed_key=read.customer_managed_key if known else None,
                event_expiry_days=read.event_expiry_days if known else None,
                strategies=read.strategies if known else None,
                classification=classification(read.tag.value) if known and read.tag.read else None,
            )
        )
        if granted and known and read.customer_managed_key is False:
            without_key += 1

    guardrail = _guardrail(observation, inference_gateway, limits)

    # The findings. Each is true of this agent, and an unknown raises none.
    unbounded = [kind for kind in found.unbounded if kind in CLASSIFIED_KINDS]
    if unbounded:
        kinds = " and ".join(f"every {_KIND_WORDS[kind]}" for kind in unbounded)
        conditions = (
            " The statements that allow it carry conditions, which were not evaluated."
            if all(kind in found.unbounded_conditional for kind in unbounded)
            else ""
        )
        findings.append(
            DataFinding(
                "DATA_REACH_UNBOUNDED",
                "high",
                f"The role's policies allow access to {kinds}, so what the agent can reach is not bounded "
                f"by its registration.{conditions}",
            )
        )
    if registered:
        if above and level is not None:
            top = max(above, key=_rank)
            findings.append(
                DataFinding(
                    "DATA_CLASSIFICATION_EXCEEDED",
                    "high",
                    f"{_count(len(above), 'store')} the role can reach "
                    f"{'carries' if len(above) == 1 else 'carry'} a classification above the declared one "
                    f"({level}). The highest is {top}.",
                )
            )
        undeclared = [name for name in named_memory if name != declared.memory_id]
        if undeclared:
            findings.append(
                DataFinding(
                    "MEMORY_NOT_DECLARED",
                    "medium",
                    f"The role can use {_count(len(undeclared), 'AgentCore Memory resource')} that the "
                    "registration does not name.",
                )
            )
        # A policy that was not read can name another guardrail, which can hold such a policy.
        if whole and level in SENSITIVE and guardrail.state == "named" and guardrail.sensitive_information is None:
            count = guardrail.count or 0
            findings.append(
                DataFinding(
                    "SENSITIVE_DATA_WITHOUT_PII_POLICY",
                    "medium",
                    f"The registration declares {level} data, and "
                    f"{'the guardrail' if count == 1 else f'none of the {count} guardrails'} the role names "
                    f"{'holds no' if count == 1 else 'holds a'} sensitive-information policy.",
                )
            )
        if level in SENSITIVE and without_key:
            findings.append(
                DataFinding(
                    "MEMORY_WITHOUT_CUSTOMER_KEY",
                    "medium",
                    f"The registration declares {level} data, and "
                    f"{_count(without_key, 'AgentCore Memory resource')} the role can use "
                    f"{'is' if without_key == 1 else 'are'} not encrypted with a customer managed key.",
                )
            )
        if untagged and level is not None:
            findings.append(
                DataFinding(
                    "DATA_STORE_UNCLASSIFIED",
                    "low",
                    f"{_count(untagged, 'store')} the role can reach "
                    f"{'carries' if untagged == 1 else 'carry'} no classification tag, so "
                    f"{'it' if untagged == 1 else 'they'} could not be compared with the declared classification.",
                )
            )
        if whole and declared.memory_id and declared.memory_id not in named_memory and not every_memory:
            findings.append(
                DataFinding(
                    "MEMORY_DECLARED_NOT_GRANTED",
                    "low",
                    "The registration names a Memory that the role's policies do not grant.",
                )
            )
    findings.sort(key=lambda finding: _SEVERITY_ORDER.index(finding.severity))  # stable within a severity
    counts: dict[str, int] = {}
    for store in found.stores:
        counts[store.kind] = counts.get(store.kind, 0) + 1
    said = tuple(dict.fromkeys(limits))
    return Assessment(
        stores=tuple(stores),
        counts=counts,
        unbounded=found.unbounded,
        memory=tuple(memory),
        guardrail=guardrail,
        findings=tuple(findings),
        limits=said,
        # Complete only when nothing but the standing limits applies: every other entry names
        # something that was not read or not compared.
        comparison=NOT_REGISTERED if not registered else COMPLETE if said == ALWAYS_LIMITS else PARTIAL,
    )
