# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0
"""What the security services of an agent's account hold about the agent. Pure rules: no AWS call, no clock.

Five sources are read in a cell account that granted the posture reads
(``portal_api/aws/posture.py``): Amazon GuardDuty, AWS Security Hub CSPM,
Amazon Inspector, IAM Access Analyzer and AWS Config. The portal only
reads them. It enables no service, archives or suppresses no finding, and
every finding is cleared in the service that raised it.

A source is in one of five states, for an account and for an agent:

- ``enabled``: the service is on and was read.
- ``not_enabled``: the service is off, or does not cover what the agent runs.
- ``not_granted``: the agent's cell did not grant the portal the posture reads.
- ``not_readable``: the read failed, or nothing can be tied to this agent.
- ``not_applicable``: the source does not apply to this agent.

The state of a source is kept apart from what it found. Only an ``enabled``
source says anything about an agent: a count, and a fact for the risk rules
(``portal_api/risk.py``). In every other state the fact is ``None``, which
triggers no rule. A source that says nothing about an agent is never shown
as clear.

How a finding is tied to an agent:

- GuardDuty names the IAM identity that acted. A finding is the agent's when
  its user type is ``AssumedRole`` and its user name is the name of the role
  the agent's Runtime runs as. An attack sequence names its identities in
  the sequence, and is the agent's when one of them is that role. A role
  that several Runtimes share ties one finding to each of them: the finding
  says that the role's credentials were used, not which Runtime used them.
  One Region's detector is read, the Runtime's own.
- Security Hub names the Runtime by its ARN among the finding's resources.
- Inspector names the container image the Runtime is deployed from.
- IAM Access Analyzer names the role by its ARN.
- AWS Config names the Runtime by its id. Its results are shown and raise no
  risk reason: its managed rules for a Runtime arrive as Security Hub controls.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any

from portal_api.mappers.agents import Runtime
from portal_api.mappers.common import arn_parts

ENABLED = "enabled"
NOT_ENABLED = "not_enabled"
NOT_GRANTED = "not_granted"
NOT_READABLE = "not_readable"
NOT_APPLICABLE = "not_applicable"
STATES = (ENABLED, NOT_ENABLED, NOT_GRANTED, NOT_READABLE, NOT_APPLICABLE)

GUARDDUTY = "guardduty"
SECURITY_HUB = "security_hub"
INSPECTOR = "inspector"
ACCESS_ANALYZER = "access_analyzer"
CONFIG = "config"
# The order the sources are listed in, everywhere.
SOURCES = (GUARDDUTY, SECURITY_HUB, INSPECTOR, ACCESS_ANALYZER, CONFIG)

# What ties a finding to an agent.
MATCH_ROLE = "execution_role"
MATCH_RUNTIME = "runtime"
MATCH_IMAGE = "container_image"

# The feature of GuardDuty that raises its AI Protection findings.
AI_PROTECTION = "ai_protection"
# How far back the GuardDuty read looks, by the time a finding was last updated.
GUARDDUTY_WINDOW_DAYS = 30

# Severity words, least severe first. A word that is none of them ranks below all of them.
SEVERITY_ORDER = ("informational", "low", "medium", "high", "critical")
NONE = "none"  # the source is on, was read, and holds nothing about the agent
COUNTED = ("critical", "high", "medium", "low")

# The services by name, for a sentence.
SOURCE_NAMES = {
    GUARDDUTY: "Amazon GuardDuty",
    SECURITY_HUB: "AWS Security Hub CSPM",
    INSPECTOR: "Amazon Inspector",
    ACCESS_ANALYZER: "IAM Access Analyzer",
    CONFIG: "AWS Config",
}

# Sentences that are said in more than one place. None of them names an account.
NOT_GRANTED_DETAIL = "The agent's cell has not granted the posture reads."
ROLE_NOT_KNOWN = "The role this agent's Runtime runs as is not known, so no finding can be matched to it."
ROLE_ELSEWHERE = "The role this agent's Runtime runs as is in another account, where this source was not read."
CODE_ARTIFACT = "The Runtime is deployed from code, not from a container image."
ARTIFACT_NOT_KNOWN = "What the Runtime is deployed from is not known."
IMAGE_ELSEWHERE = "The image is in a registry the portal has no reader in."
IMAGE_NOT_COVERED = "This image is not covered by Amazon Inspector."
# The bound is of one tenant's Runtimes (``portal_api/aws/posture.py``), so the sentence says nothing
# about what else runs in the account.
IMAGE_NOT_READ = (
    "This image is beyond the container images that are read in one pass for one tenant, so it was not read."
)
NO_CONTROL_EVALUATED = "No control has evaluated this Runtime."
NO_RULE_EVALUATED = "No AWS Config rule has evaluated this Runtime."
# Said of GuardDuty whenever it was read: it is a Regional service, and one Region was read.
ONE_REGION = (
    "The detector of the Runtime's Region was read. A finding that Amazon GuardDuty raised in another Region "
    "is not listed here."
)
TRUST_ACCOUNT = "The analyzer that was read trusts this account alone."
TRUST_ORGANIZATION = "The analyzer that was read trusts the whole organization."


def severity_word(score: Any) -> str | None:
    """A GuardDuty severity (1.0 to 10.0) as a word, by the ranges the service documents."""
    try:
        value = float(score)
    except (TypeError, ValueError):
        return None
    if value >= 9.0:
        return "critical"
    if value >= 7.0:
        return "high"
    if value >= 4.0:
        return "medium"
    return "low"


def highest(severities: Iterable[str | None]) -> str | None:
    """The most severe of some severity words, or ``None`` when there is none."""
    rank = {word: index for index, word in enumerate(SEVERITY_ORDER)}
    words = [word for word in severities if word]
    return max(words, key=lambda word: rank.get(word, -1)) if words else None


def role_name(role_arn: str | None, account_id: str | None = None) -> str | None:
    """The name of an IAM role from its ARN, without its path. ``None`` for anything that is not a role's ARN.

    GuardDuty names a role session by the role's name alone. With
    ``account_id``, a role of another account gives ``None``: a role name is
    unique in one account only.
    """
    parts = arn_parts(role_arn)
    if not parts or parts["service"] != "iam" or not parts["resource"].startswith("role/"):
        return None
    if account_id is not None and parts["account"] != account_id:
        return None
    return parts["resource"].rsplit("/", 1)[-1] or None


# The address of an image in a private Amazon ECR registry, as a Runtime's configuration names it:
# <account>.dkr.ecr.<region>.amazonaws.com/<repository>[:<tag>][@<digest>].
_IMAGE = re.compile(
    r"(?P<account>[0-9]{12})\.dkr\.ecr\.(?P<region>[a-z0-9-]+)\.amazonaws\.com(?:\.cn)?/"
    r"(?P<repository>(?:[a-z0-9]+(?:[._-][a-z0-9]+)*/)*[a-z0-9]+(?:[._-][a-z0-9]+)*)"
    r"(?::(?P<tag>[A-Za-z0-9_][A-Za-z0-9_.-]{0,127}))?"
    r"(?:@(?P<digest>sha256:[0-9a-f]{64}))?",
    re.ASCII,
)


@dataclass(frozen=True)
class Image:
    """A container image in a private Amazon ECR registry."""

    account_id: str
    region: str
    repository: str
    tag: str | None  # None when the address names a digest alone
    digest: str | None  # "sha256:<64 hex digits>", or None

    @property
    def key(self) -> str:
        """What the image is read and looked up by: its repository with its digest, else with its tag."""
        return f"{self.repository}@{self.digest}" if self.digest else f"{self.repository}:{self.tag}"


def image_of(container_uri: str | None) -> Image | None:
    """The image a container address names, or ``None`` when it is not in a private Amazon ECR registry.

    An address with neither a tag nor a digest names the tag ``latest``.
    An address with both names the digest, which is the exact image.
    """
    match = _IMAGE.fullmatch(container_uri or "")
    if not match:
        return None
    digest, tag = match.group("digest"), match.group("tag")
    return Image(
        account_id=match.group("account"),
        region=match.group("region"),
        repository=match.group("repository"),
        tag=None if digest else tag or "latest",
        digest=digest,
    )


@dataclass(frozen=True)
class Finding:
    """One finding, cut to what the portal shows of it. Never the finding's body."""

    id: str | None = None
    type: str | None = None  # the source's own type: a GuardDuty finding type, a control id
    title: str | None = None
    severity: str | None = None  # a severity word in lower case; None when the source rates nothing
    status: str | None = None  # the source's own status word, as recorded
    updated_at: str | None = None


def most_severe_first(findings: Iterable[Finding]) -> tuple[Finding, ...]:
    """Findings as they are listed: the most severe first, and the one updated last first within a severity."""
    rank = {word: index for index, word in enumerate(SEVERITY_ORDER)}
    newest_first = sorted(findings, key=lambda finding: finding.updated_at or "", reverse=True)
    return tuple(sorted(newest_first, key=lambda finding: -rank.get(finding.severity or "", -1)))


@dataclass(frozen=True)
class SourceRead:
    """How reading one source went in one account and Region, and what it holds about the Runtimes there.

    ``findings`` are kept by what ties them to an agent: the name of a role
    (GuardDuty), a Runtime's ARN (Security Hub), the ARN of a role (IAM
    Access Analyzer). The read of one image (Inspector) keeps them under the
    image's key.
    """

    state: str
    detail: str | None = None
    findings: Mapping[str, tuple[Finding, ...]] = field(default_factory=dict)
    # The keys for which more may exist than was read. A key with nothing read is then not known
    # to be clear. ``None`` in place of the set: every key.
    incomplete: frozenset[str] | None = frozenset()
    features: Mapping[str, str] = field(default_factory=dict)
    # GuardDuty: every unarchived finding of the account in the window, whoever it names.
    account_findings: int | None = None
    # Security Hub: for each Runtime ARN, how many controls hold a finding about it.
    evaluated: Mapping[str, int] = field(default_factory=dict)

    def of(self, key: str | None) -> tuple[Finding, ...]:
        return self.findings.get(key, ()) if key else ()

    def cut_for(self, key: str | None) -> bool:
        """Whether more may exist for this key than was read."""
        return self.incomplete is None or (key is not None and key in self.incomplete)


def unread(state: str, detail: str | None = None) -> SourceRead:
    return SourceRead(state=state, detail=detail)


@dataclass(frozen=True)
class Snapshot:
    """The posture sources of one account and Region, as they were read for the Runtimes there."""

    granted: bool
    guardduty: SourceRead
    security_hub: SourceRead
    access_analyzer: SourceRead
    config: SourceRead
    # Amazon Inspector is read image by image: the read of each image, by ``Image.key``. With
    # ``inspector_state`` set, no image was read and every image has that state.
    inspector: Mapping[str, SourceRead] = field(default_factory=dict)
    inspector_state: SourceRead | None = None
    read_at: str | None = None  # when the sources were read; None when nothing was read
    # Set when nothing was asked of the account, or nothing could be: the one state every source
    # then has (``not_granted`` or ``not_readable``).
    uniform: str | None = None

    def account_level(self, source: str) -> SourceRead:
        return {
            GUARDDUTY: self.guardduty,
            SECURITY_HUB: self.security_hub,
            ACCESS_ANALYZER: self.access_analyzer,
            CONFIG: self.config,
        }[source]


def _uniform(granted: bool, state: str, detail: str | None) -> Snapshot:
    same = unread(state, detail)
    return Snapshot(
        granted=granted,
        guardduty=same,
        security_hub=same,
        access_analyzer=same,
        config=same,
        inspector_state=same,
        uniform=state,
    )


# The snapshot of an account whose cells did not grant the posture reads. Nothing was asked of it.
NOT_GRANTED_SNAPSHOT = _uniform(False, NOT_GRANTED, NOT_GRANTED_DETAIL)


def unreadable(code: str) -> Snapshot:
    """The snapshot of an account that granted the reads and could not be read at all: the error code alone."""
    return _uniform(True, NOT_READABLE, code)


def fully_read(snapshot: Snapshot) -> bool:
    """Whether no source of the snapshot is ``not_readable``: such a snapshot can be kept for its whole lifetime."""
    reads = [snapshot.guardduty, snapshot.security_hub, snapshot.access_analyzer, snapshot.config]
    reads.extend(snapshot.inspector.values())
    if snapshot.inspector_state is not None:
        reads.append(snapshot.inspector_state)
    return all(read.state != NOT_READABLE for read in reads)


@dataclass(frozen=True)
class SourceView:
    """One source as it stands for one agent."""

    source: str
    state: str
    detail: str | None = None
    # Findings about this agent per severity, zeros included. None when nothing was counted.
    counts: dict[str, int] | None = None
    truncated: bool = False
    evaluated: int | None = None
    features: dict[str, str] | None = None
    items: tuple[Finding, ...] = ()
    matched_on: str | None = None
    # What the risk rules are given: a severity word, ``NONE``, a boolean, or None for not known.
    fact: str | bool | None = None


def _counts(findings: Iterable[Finding], keys: tuple[str, ...] = COUNTED) -> dict[str, int]:
    counts = dict.fromkeys(keys, 0)
    for finding in findings:
        if finding.severity in counts:
            counts[finding.severity] += 1
    return counts


def _severity_fact(read: SourceRead, key: str, findings: tuple[Finding, ...]) -> str | None:
    """The highest severity among an agent's findings, ``NONE`` when it has none, None when that is not known."""
    top = highest(finding.severity for finding in findings)
    if top is not None:
        return top
    # More may exist for this key than was read: nothing read is then not the same as nothing there.
    return None if read.cut_for(key) else NONE


def _passed_on(source: str, read: SourceRead) -> SourceView:
    """A source that is not on for the whole account: its state and sentence, and nothing about the agent."""
    return SourceView(source=source, state=read.state, detail=read.detail, features=dict(read.features) or None)


def guardduty_view(snapshot: Snapshot, runtime: Runtime) -> SourceView:
    read = snapshot.guardduty
    if read.state != ENABLED:
        return _passed_on(GUARDDUTY, read)
    features = dict(read.features) or None
    if not runtime.role_arn:
        return SourceView(GUARDDUTY, NOT_READABLE, ROLE_NOT_KNOWN, features=features)
    name = role_name(runtime.role_arn, runtime.account_id)
    if name is None:
        return SourceView(GUARDDUTY, NOT_READABLE, ROLE_ELSEWHERE, features=features)
    findings = read.of(name)
    return SourceView(
        source=GUARDDUTY,
        state=ENABLED,
        detail=read.detail or ONE_REGION,
        counts=_counts(findings),
        truncated=read.cut_for(name),
        features=features,
        items=most_severe_first(findings),
        matched_on=MATCH_ROLE,
        fact=_severity_fact(read, name, findings),
    )


def security_hub_view(snapshot: Snapshot, runtime: Runtime) -> SourceView:
    read = snapshot.security_hub
    if read.state != ENABLED:
        return _passed_on(SECURITY_HUB, read)
    evaluated = read.evaluated.get(runtime.arn, 0)
    if evaluated == 0:
        # Nothing was counted: a Runtime no control has looked at is not a Runtime with no failed control.
        return SourceView(SECURITY_HUB, ENABLED, NO_CONTROL_EVALUATED, evaluated=0, truncated=read.cut_for(runtime.arn))
    findings = read.of(runtime.arn)
    return SourceView(
        source=SECURITY_HUB,
        state=ENABLED,
        detail=read.detail,
        counts=_counts(findings),
        truncated=read.cut_for(runtime.arn),
        evaluated=evaluated,
        items=most_severe_first(findings),
        matched_on=MATCH_RUNTIME,
        fact=_severity_fact(read, runtime.arn, findings),
    )


def runtime_image(runtime: Runtime) -> Image | None:
    """The image of a container Runtime when it is in the registry of the Runtime's own account and Region."""
    image = image_of(runtime.container_uri) if runtime.artifact_kind == "container" else None
    if image is None or (image.account_id, image.region) != (runtime.account_id, runtime.region):
        return None
    return image


def inspector_view(snapshot: Snapshot, runtime: Runtime) -> SourceView:
    if snapshot.uniform is not None and snapshot.inspector_state is not None:
        # Nothing was asked of the account: every source says so, whatever the Runtime is deployed from.
        return _passed_on(INSPECTOR, snapshot.inspector_state)
    if runtime.artifact_kind == "code":
        return SourceView(INSPECTOR, NOT_APPLICABLE, CODE_ARTIFACT)
    if runtime.artifact_kind != "container":
        return SourceView(INSPECTOR, NOT_READABLE, ARTIFACT_NOT_KNOWN)
    image = runtime_image(runtime)
    if image is None:
        return SourceView(INSPECTOR, NOT_READABLE, IMAGE_ELSEWHERE)
    if snapshot.inspector_state is not None:
        return _passed_on(INSPECTOR, snapshot.inspector_state)
    read = snapshot.inspector.get(image.key)
    if read is None:
        return SourceView(INSPECTOR, NOT_READABLE, IMAGE_NOT_READ)
    if read.state != ENABLED:
        return _passed_on(INSPECTOR, read)
    findings = read.of(image.key)
    return SourceView(
        source=INSPECTOR,
        state=ENABLED,
        detail=read.detail,
        counts=_counts(findings, ("critical", "high")),
        truncated=read.cut_for(image.key),
        items=most_severe_first(findings),
        matched_on=MATCH_IMAGE,
        fact=_severity_fact(read, image.key, findings),
    )


def access_analyzer_view(snapshot: Snapshot, runtime: Runtime) -> SourceView:
    read = snapshot.access_analyzer
    if read.state != ENABLED:
        return _passed_on(ACCESS_ANALYZER, read)
    if not runtime.role_arn:
        return SourceView(ACCESS_ANALYZER, NOT_READABLE, ROLE_NOT_KNOWN)
    if role_name(runtime.role_arn, runtime.account_id) is None:
        return SourceView(ACCESS_ANALYZER, NOT_READABLE, ROLE_ELSEWHERE)
    findings = read.of(runtime.role_arn)
    cut = read.cut_for(runtime.role_arn)
    return SourceView(
        source=ACCESS_ANALYZER,
        state=ENABLED,
        detail=read.detail,
        counts={"external_access": len(findings)},
        truncated=cut,
        items=findings,
        matched_on=MATCH_ROLE,
        # A finding that was read is a finding. None read is clear only when everything was read.
        fact=True if findings else None if cut else False,
    )


@dataclass(frozen=True)
class RuleResults:
    """What AWS Config holds about one Runtime: the results of its rules, read when the tab is opened."""

    results: tuple[Finding, ...] = ()
    truncated: bool = False
    error: str | None = None  # the error code when the results could not be read


def config_view(snapshot: Snapshot, results: RuleResults | None = None) -> SourceView:
    """AWS Config for one agent. Without ``results`` only the state of the recorder is said."""
    read = snapshot.config
    if read.state != ENABLED or results is None:
        return _passed_on(CONFIG, read)
    if results.error is not None:
        return SourceView(CONFIG, NOT_READABLE, results.error)
    if not results.results:
        return SourceView(CONFIG, ENABLED, NO_RULE_EVALUATED, truncated=results.truncated)
    failing = sum(1 for result in results.results if result.status == "NON_COMPLIANT")
    return SourceView(
        source=CONFIG,
        state=ENABLED,
        detail=read.detail,
        counts={"non_compliant": failing},
        truncated=results.truncated,
        evaluated=len(results.results),
        items=results.results,
        matched_on=MATCH_RUNTIME,
    )


def views(snapshot: Snapshot, runtime: Runtime, rule_results: RuleResults | None = None) -> dict[str, SourceView]:
    """Every source as it stands for the agent whose Runtime this is, in the order of ``SOURCES``."""
    return {
        GUARDDUTY: guardduty_view(snapshot, runtime),
        SECURITY_HUB: security_hub_view(snapshot, runtime),
        INSPECTOR: inspector_view(snapshot, runtime),
        ACCESS_ANALYZER: access_analyzer_view(snapshot, runtime),
        CONFIG: config_view(snapshot, rule_results),
    }


@dataclass(frozen=True)
class PostureFacts:
    """The facts the risk rules are given. Each is None when its source says nothing about the agent."""

    threat_finding_severity: str | None = None
    control_failure_severity: str | None = None
    image_vulnerability_severity: str | None = None
    role_external_access: bool | None = None


def _word(value: Any) -> str | None:
    return value if isinstance(value, str) else None


def facts(agent_views: Mapping[str, SourceView]) -> PostureFacts:
    """The risk facts of one agent, from the same views its tab shows: the two cannot disagree."""
    external = agent_views[ACCESS_ANALYZER].fact
    return PostureFacts(
        threat_finding_severity=_word(agent_views[GUARDDUTY].fact),
        control_failure_severity=_word(agent_views[SECURITY_HUB].fact),
        image_vulnerability_severity=_word(agent_views[INSPECTOR].fact),
        role_external_access=external if isinstance(external, bool) else None,
    )


def states(agent_views: Mapping[str, SourceView]) -> dict[str, str]:
    """The state of each source for one agent, in the order of ``SOURCES``."""
    return {source: agent_views[source].state for source in SOURCES}


def account_details(snapshot: Snapshot) -> dict[str, str | None]:
    """Why each source of an account is off or could not be read: a sentence, or the error code alone.

    Null for a source in any other state. Amazon Inspector is read image by
    image, and what it says of one image is not of the account: it has an
    entry only when none of its reads could be made.
    """
    details: dict[str, str | None] = {}
    for source in SOURCES:
        read = snapshot.inspector_state if source == INSPECTOR else snapshot.account_level(source)
        details[source] = read.detail if read is not None and read.state in (NOT_ENABLED, NOT_READABLE) else None
    return details


def account_states(snapshot: Snapshot, runtimes: Iterable[Runtime]) -> dict[str, str]:
    """The state of each source for an account and Region, as a row of the fleet's posture sources says it.

    Four sources are on or off for the account. Amazon Inspector is read
    image by image, so its state here is what it is for the Runtimes given:
    ``enabled`` when the image of one of them is covered, else ``not_enabled``
    when one of them runs an image that is not, else ``not_readable`` when
    the image of one of them could not be read, else ``not_applicable``
    (none of them is deployed from a container image).
    """
    if snapshot.uniform is not None:
        return dict.fromkeys(SOURCES, snapshot.uniform)
    seen = {inspector_view(snapshot, runtime).state for runtime in runtimes}
    inspector = next((state for state in (ENABLED, NOT_ENABLED, NOT_READABLE) if state in seen), NOT_APPLICABLE)
    return {source: inspector if source == INSPECTOR else snapshot.account_level(source).state for source in SOURCES}
