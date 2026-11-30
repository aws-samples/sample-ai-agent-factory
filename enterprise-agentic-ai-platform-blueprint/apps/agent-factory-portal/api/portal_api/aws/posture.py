# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0
"""Reads of the security services of a cell account (reader role, only in a cell that granted them).

Five sources: Amazon GuardDuty, AWS Security Hub CSPM, Amazon Inspector, IAM
Access Analyzer and AWS Config. Every call here is a read. Nothing enables a
service, archives or suppresses a finding, or changes a setting.

Each source is read by a function of its own that never raises: a failure is
logged with its error code and becomes the state ``not_readable`` with that
code and nothing else. So one source that cannot be read never hides the
others, and never fails the inventory.

Every read is bounded, whatever the account holds:

- GuardDuty: one request for the detectors, one for the detector, one list
  of finding ids for the attack sequences and one for each 50 role names,
  each read to at most ``MAX_GUARDDUTY_FINDINGS`` ids and fetched in
  requests of 50, and one request for the account's count. The detector of
  the cell's Region is the one that is read: what GuardDuty holds in
  another Region is not.
- Security Hub: one request for each 20 Runtime ARNs, and at most
  ``MAX_SECURITY_HUB_PAGES`` pages of each.
- Inspector: at most ``MAX_IMAGES`` distinct images for the Runtimes of one
  tenant, each with at most ``MAX_COVERAGE_PAGES`` pages of coverage and two
  requests for findings.
- IAM Access Analyzer: the analyzers, and at most ``MAX_ANALYZER_PAGES``
  pages of findings.
- AWS Config: one request for the recorder's status. The results of its
  rules for one Runtime are read when that agent's tab is opened.

What was cut is said: ``SourceRead.incomplete`` names what more may exist for.

**What is read about one agent does not depend on what the account holds
about another.** An account can host several tenants, and a bound that all
of them share lets one tenant's findings push another's out of what is
read: its agent then loses a risk reason, or is told that more runs in the
account than it reads. So where a shared list is cut, each agent is asked
for on its own before anything is called unknown:

- GuardDuty: the roles of a list that was cut are listed one by one, each
  to ``GUARDDUTY_ROLE_SHARE`` ids. At most that many findings are kept for
  one role, its most severe, whether a list was cut or not, so what a role
  is shown is the same either way.
- Security Hub: the Runtimes of a request that was cut are asked for one by
  one, each with the pages a request has.
- IAM Access Analyzer: when the account's list is cut, the roles are asked
  for by their ARNs, 20 to a request, and one by one where that is cut.
- Inspector: the bound on images is kept for each tenant's Runtimes on
  their own (``group_of``).

One bound stays shared, because the service cannot be asked otherwise: the
list of attack sequences, which name their identities inside the finding.
"""

from __future__ import annotations

import datetime as dt
import logging
from collections.abc import Callable, Iterable, Sequence
from typing import Any

from botocore.exceptions import ClientError

from portal_api import posture
from portal_api.aws.parallel import pmap
from portal_api.aws.session import error_code, paginate
from portal_api.mappers.agents import Runtime
from portal_api.mappers.common import iso
from portal_api.posture import ENABLED, NOT_ENABLED, NOT_READABLE, Finding, Image, RuleResults, Snapshot, SourceRead

logger = logging.getLogger(__name__)

# A function that gives the client of one service in the cell account, through the cell's reader role.
ClientOf = Callable[[str], Any]

ROLE_NAMES_PER_REQUEST = 50  # the role names one list of GuardDuty finding ids asks for
GUARDDUTY_PAGE = 50  # the most finding ids GuardDuty lists, and the most findings it returns, at once
MAX_GUARDDUTY_FINDINGS = 200  # the most ids one list is read to: the attack sequences, and each 50 role names
GUARDDUTY_ROLE_SHARE = 20  # the most findings that are kept for one role: its most severe
ROLE_LISTS_AT_ONCE = 4  # how many roles of a list that was cut are listed side by side
ARNS_PER_REQUEST = 20  # the most values Security Hub takes for one filter attribute
SECURITY_HUB_PAGE = 100
MAX_SECURITY_HUB_PAGES = 5
MAX_IMAGES = 20
MAX_COVERAGE_PAGES = 5
INSPECTOR_PAGE = 100
MAX_ANALYZER_PAGES = 10
ANALYZER_PAGE = 100
ROLE_ARNS_PER_REQUEST = 20  # the most values one criterion of an IAM Access Analyzer filter takes
MAX_RULE_RESULTS = 50
# The type of an AgentCore Runtime as AWS Config and AWS CloudFormation name it.
RUNTIME_RESOURCE_TYPE = "AWS::BedrockAgentCore::Runtime"
# The product a Security Hub control finding carries, as the end of its product ARN.
SECURITY_HUB_PRODUCT = ":product/aws/securityhub"
EXTERNAL_ANALYZERS = ("ACCOUNT", "ORGANIZATION")  # the two types that analyse external access
# The finding types of GuardDuty's attack sequences (GuardDuty User Guide, "GuardDuty attack sequence
# finding types"). They are its only findings of critical severity. Such a finding has no access
# key of its own: the identities are in its sequence, so it is listed by its type.
ATTACK_SEQUENCE_TYPES = (
    "AttackSequence:IAM/CompromisedCredentials",
    "AttackSequence:S3/CompromisedData",
    "AttackSequence:EKS/CompromisedCluster",
    "AttackSequence:ECS/CompromisedCluster",
    "AttackSequence:EC2/CompromisedInstanceGroup",
)
ASSUMED_ROLE = "AssumedRole"

GUARDDUTY_OFF = "Amazon GuardDuty is not enabled in this account and Region."
GUARDDUTY_SUSPENDED = "Amazon GuardDuty is suspended in this account and Region."
SECURITY_HUB_OFF = "AWS Security Hub CSPM is not enabled in this account and Region."
NO_ANALYZER = (
    "No external access analyzer is active in this account and Region. An analyzer in another account is not read."
)
CONFIG_OFF = "AWS Config is not recording in this account and Region."
IMAGE_NOT_SCANNED = "Amazon Inspector lists this image and is not scanning it ({reason})."
# The group of a Runtime whose tenant nothing says: one group for all of them.
NO_GROUP = None
COVERAGE_CUT = (
    "The image's repository holds more images than were listed, so whether Amazon Inspector covers this "
    "image is not known."
)


class _CoverageCut(Exception):
    """The list of what Amazon Inspector covers in a repository was cut before the image was found."""


def _chunks(values: Sequence[Any], size: int) -> list[list[Any]]:
    return [list(values[index : index + size]) for index in range(0, len(values), size)]


def _failed(source: str, exc: BaseException) -> SourceRead:
    """A source that could not be read: its state, and the error code alone."""
    code = error_code(exc)
    logger.warning("Posture source %s could not be read: %s", source, code)
    return posture.unread(NOT_READABLE, code)


# --- Amazon GuardDuty ----------------------------------------------------------------------------


def _list_ids(client: Any, detector_id: str, criteria: dict[str, Any], limit: int) -> tuple[list[str], bool]:
    """The ids of the findings that match, most severe first, up to ``limit`` of them. And whether it was cut.

    Cut means that more findings match the criteria than were listed.
    """
    ids: list[str] = []
    token: str | None = None
    # As many pages as the limit holds, and one more in case a page comes back short.
    for _ in range(-(-limit // GUARDDUTY_PAGE) + 1):
        request: dict[str, Any] = {
            "DetectorId": detector_id,
            "FindingCriteria": {"Criterion": criteria},
            "SortCriteria": {"AttributeName": "severity", "OrderBy": "DESC"},
            "MaxResults": max(1, min(GUARDDUTY_PAGE, limit - len(ids))),
        }
        if token:
            request["NextToken"] = token
        page = client.list_findings(**request)
        ids.extend(finding_id for finding_id in page.get("FindingIds") or [] if finding_id not in ids)
        token = page.get("NextToken") or None
        if not token:
            return ids[:limit], len(ids) > limit
        if len(ids) >= limit:
            break
    return ids[:limit], True


def _score(severity: Any) -> float:
    """A GuardDuty severity as a number to order by. What is not a number orders last."""
    try:
        return float(severity)
    except (TypeError, ValueError):
        return -1.0


def _assumed_roles(item: dict[str, Any], account_id: str) -> set[str]:
    """The names of the roles of this account whose sessions a finding names.

    A finding about one identity names it as an access key
    (``Resource.AccessKeyDetails``). An attack sequence names its
    identities in the sequence: the actors (``Actors[].User``), each with
    the account it belongs to, so that a role of the same name in another
    account is not taken for this one. A sequence whose actors name no
    identity (it lists none, or only processes) is read from the access
    keys among its resources. Where an identity is named as an actor, an
    access key among the resources is something the sequence touched, and
    not who acted.
    """
    names: set[str] = set()

    def session_of(identity: Any, kind: str, name: str) -> str | None:
        """The role a session is of, when what names the identity says that it is an assumed role."""
        held = identity if isinstance(identity, dict) else {}
        role = held.get(name)
        return role if held.get(kind) == ASSUMED_ROLE and isinstance(role, str) and role else None

    if role := session_of((item.get("Resource") or {}).get("AccessKeyDetails"), "UserType", "UserName"):
        names.add(role)
    sequence = ((item.get("Service") or {}).get("Detection") or {}).get("Sequence") or {}
    users = [actor["User"] for actor in sequence.get("Actors") or [] if isinstance(actor, dict) and actor.get("User")]
    for user in users:
        owner = (user.get("Account") or {}).get("Uid") if isinstance(user, dict) else None
        if owner in (None, account_id) and (role := session_of(user, "Type", "Name")):
            names.add(role)
    if not users:
        for resource in sequence.get("Resources") or []:
            if not isinstance(resource, dict) or resource.get("AccountId") not in (None, account_id):
                continue
            if role := session_of((resource.get("Data") or {}).get("AccessKey"), "UserType", "UserName"):
                names.add(role)
    return names


def guardduty(client_of: ClientOf, account_id: str, role_names: Sequence[str], now: dt.datetime) -> SourceRead:
    """The unarchived findings of the last 30 days that name one of these roles, most severe first.

    A finding is kept when it names a session of one of ``role_names`` (the
    user type is ``AssumedRole``) and belongs to this account: a GuardDuty
    administrator account also lists the findings of its member accounts,
    where another role can carry the same name. Two kinds of finding name
    a role, and each is listed in the way GuardDuty can be asked for it:

    - a finding about one identity, by the user name of its access key;
    - an attack sequence, by its finding type, because no filter of
      ``ListFindings`` reads the identities inside a sequence. They have a
      list of their own, so that no other finding ever leaves the most
      severe ones out. One sequence can name several roles, and is then a
      finding of each.

    **Each role has a share of its own.** The roles are asked for 50 names
    to a list, and a list is read to ``MAX_GUARDDUTY_FINDINGS`` ids. When
    more findings match than that, what was listed is the most severe of
    those 50 roles together, and a role with few findings can be missing
    from it altogether. So every role of such a list that does not hold its
    share among what was listed is listed again on its own. At most
    ``GUARDDUTY_ROLE_SHARE`` findings are kept for a role, its most severe,
    and a role with more is ``incomplete``: by that rule alone, whether a
    list was cut or not. What is read about one role therefore never
    depends on how many findings another role has.

    The detector that is read is the one of the cell's Region. A finding
    that GuardDuty raised in another Region, where the role's credentials
    were used, is in that Region's detector and is not read.
    """
    try:
        client = client_of("guardduty")
        detectors = client.list_detectors().get("DetectorIds") or []
        if not detectors:
            return posture.unread(NOT_ENABLED, GUARDDUTY_OFF)
        detector_id = detectors[0]
        detector = client.get_detector(DetectorId=detector_id)
        if detector.get("Status") != "ENABLED":
            return posture.unread(NOT_ENABLED, GUARDDUTY_SUSPENDED)
        ai_protection = any(
            feature.get("Name") == "AI_PROTECTION" and feature.get("Status") == "ENABLED"
            for feature in detector.get("Features") or []
        )
        features = {posture.AI_PROTECTION: ENABLED if ai_protection else NOT_ENABLED}
        since = now - dt.timedelta(days=posture.GUARDDUTY_WINDOW_DAYS)
        window = {
            "accountId": {"Equals": [account_id]},
            "service.archived": {"Equals": ["false"]},
            "updatedAt": {"GreaterThanOrEqual": int(since.timestamp() * 1000)},
        }
        names = sorted(set(role_names))
        wanted = set(names)
        incomplete: set[str] = set()
        # For each role: the findings that name it, by finding id, each with the number it is ordered by.
        found: dict[str, dict[str, tuple[float, Finding]]] = {}

        def about(roles: Sequence[str]) -> dict[str, Any]:
            """The criteria of the findings about one identity that is a session of one of these roles."""
            return {
                **window,
                "resource.accessKeyDetails.userName": {"Equals": list(roles)},
                "resource.accessKeyDetails.userType": {"Equals": [ASSUMED_ROLE]},
            }

        # Every finding that was fetched, by its id: one that two lists name is fetched once.
        bodies: dict[str, dict[str, Any]] = {}

        def fetched(ids: Sequence[str]) -> dict[str, dict[str, tuple[float, Finding]]]:
            """The findings of these ids, under each role of this account that they name."""
            for chunk in _chunks([finding_id for finding_id in ids if finding_id not in bodies], GUARDDUTY_PAGE):
                for item in client.get_findings(DetectorId=detector_id, FindingIds=chunk).get("Findings") or []:
                    if isinstance(item.get("Id"), str):
                        bodies[item["Id"]] = item
            held: dict[str, dict[str, tuple[float, Finding]]] = {}
            for finding_id in ids:
                item = bodies.get(finding_id)
                if item is None:
                    continue  # listed, and gone before it was fetched
                if item.get("AccountId") != account_id or (item.get("Service") or {}).get("Archived") is True:
                    continue
                finding = Finding(
                    id=finding_id,
                    type=item.get("Type"),
                    title=item.get("Title"),
                    severity=posture.severity_word(item.get("Severity")),
                    updated_at=iso(item.get("UpdatedAt")),
                )
                for name in sorted(_assumed_roles(item, account_id) & wanted):
                    held.setdefault(name, {})[finding_id] = (_score(item.get("Severity")), finding)
            return held

        def keep(held: dict[str, dict[str, tuple[float, Finding]]]) -> None:
            for name, items in held.items():
                found.setdefault(name, {}).update(items)

        if names:
            sequences = {**window, "type": {"Equals": list(ATTACK_SEQUENCE_TYPES)}}
            ids, cut = _list_ids(client, detector_id, sequences, MAX_GUARDDUTY_FINDINGS)
            if cut:
                incomplete.update(names)  # a sequence that was not read can name any of the roles
            keep(fetched(ids))
        for chunk in _chunks(names, ROLE_NAMES_PER_REQUEST):
            ids, cut = _list_ids(client, detector_id, about(chunk), MAX_GUARDDUTY_FINDINGS)
            listed = fetched(ids)
            if cut:
                # More findings name these roles than one list is read to. What it holds are the most
                # severe of them all, so a role with more than its share among them has its most
                # severe ones there. Every other role is listed on its own.
                short = [name for name in chunk if len(listed.get(name, ())) <= GUARDDUTY_ROLE_SHARE]
                again = pmap(
                    lambda name: _list_ids(client, detector_id, about([name]), GUARDDUTY_ROLE_SHARE),
                    short,
                    max_workers=ROLE_LISTS_AT_ONCE,
                )
                own: list[str] = []
                for name, result in zip(short, again, strict=True):
                    if isinstance(result, BaseException):
                        # What the cut list held of this role stays. That it is all there is, is not known.
                        logger.warning("The GuardDuty findings of one role could not be listed: %s", error_code(result))
                        incomplete.add(name)
                        continue
                    listed.pop(name, None)
                    own.extend(finding_id for finding_id in result[0] if finding_id not in own)
                    if result[1]:
                        incomplete.add(name)  # more exist for this role than its share
                keep({name: items for name, items in fetched(own).items() if name in short})
            keep(listed)
        kept: dict[str, tuple[Finding, ...]] = {}
        for name, items in found.items():
            # Most severe first. ``sorted`` keeps the order of equals, which is the order they were read in.
            ordered = sorted(items.values(), key=lambda pair: -pair[0])
            if len(ordered) > GUARDDUTY_ROLE_SHARE:
                incomplete.add(name)  # more name this role than are kept for one role
            kept[name] = tuple(finding for _, finding in ordered[:GUARDDUTY_ROLE_SHARE])
        return SourceRead(
            state=ENABLED,
            findings=kept,
            incomplete=frozenset(incomplete),
            features=features,
            account_findings=_account_findings(client, detector_id, window),
        )
    except Exception as exc:  # noqa: BLE001 - said as the source's state, never raised
        return _failed(posture.GUARDDUTY, exc)


def _account_findings(client: Any, detector_id: str, window: dict[str, Any]) -> int | None:
    """How many unarchived findings the account holds in the window, whoever they name. ``None``: not known.

    A count beside the findings, so a failure here leaves the source readable.
    """
    try:
        response = client.get_findings_statistics(
            DetectorId=detector_id, FindingCriteria={"Criterion": window}, GroupBy="SEVERITY", MaxResults=100
        )
        groups = (response.get("FindingStatistics") or {}).get("GroupedBySeverity")
        if not isinstance(groups, list):
            return None
        return sum(int(group.get("TotalFindings") or 0) for group in groups)
    except Exception as exc:  # noqa: BLE001 - the count is then not known
        logger.warning("The count of GuardDuty findings could not be read: %s", error_code(exc))
        return None


# --- AWS Security Hub CSPM -----------------------------------------------------------------------


def security_hub(client_of: ClientOf, runtime_arns: Sequence[str]) -> SourceRead:
    """The control findings Security Hub holds on these Runtimes: which controls looked, and which fail.

    Only the findings of Security Hub's own controls are counted (their
    product ARN ends with ``product/aws/securityhub``). A control fails for a
    Runtime when its finding's compliance status is ``FAILED`` and its
    workflow status is ``NEW`` or ``NOTIFIED``: a finding that was suppressed
    or resolved there is not a failure here. With no Runtime to ask about,
    one request that returns one finding still says whether the service is on.

    The Runtimes are asked for 20 to a request, read to
    ``MAX_SECURITY_HUB_PAGES`` pages. When a request is cut there, each of
    its Runtimes is asked for on its own, with the same number of pages, so
    that the findings of one Runtime never leave another's unread. A Runtime
    is ``incomplete`` only when its own findings are more than those pages.
    """
    try:
        client = client_of("securityhub")
        arns = sorted(set(runtime_arns))
        controls: dict[str, set[str]] = {}
        failed: dict[str, list[Finding]] = {}
        incomplete: set[str] = set()

        def asked(chunk: Sequence[str]) -> bool:
            """Read the findings on these Runtimes. Whether more exist than the pages that are read."""
            filters: dict[str, Any] = {"RecordState": [{"Value": "ACTIVE", "Comparison": "EQUALS"}]}
            if chunk:
                filters["ResourceId"] = [{"Value": arn, "Comparison": "EQUALS"} for arn in chunk]
            token: str | None = None
            for _ in range(MAX_SECURITY_HUB_PAGES):
                request: dict[str, Any] = {"Filters": filters, "MaxResults": SECURITY_HUB_PAGE if chunk else 1}
                if token:
                    request["NextToken"] = token
                page = client.get_findings(**request)
                for item in page.get("Findings") or []:
                    _control_finding(item, set(chunk), controls, failed)
                token = page.get("NextToken") or None
                if not token or not chunk:
                    return False
            return True

        for chunk in _chunks(arns, ARNS_PER_REQUEST) or [[]]:
            if not asked(chunk):
                continue
            if len(chunk) == 1:
                incomplete.update(chunk)  # this Runtime alone holds more than is read
            else:
                # More findings are on these Runtimes together than one request is read to. Each is
                # asked for on its own. What was counted already is not counted again: a control
                # counts once for a Runtime.
                incomplete.update(arn for arn in chunk if asked([arn]))
        return SourceRead(
            state=ENABLED,
            findings={arn: tuple(items) for arn, items in failed.items()},
            incomplete=frozenset(incomplete),
            evaluated={arn: len(ids) for arn, ids in controls.items()},
        )
    except ClientError as exc:
        if error_code(exc) == "InvalidAccessException":
            # What the service answers to an account that is not subscribed to it.
            return posture.unread(NOT_ENABLED, SECURITY_HUB_OFF)
        return _failed(posture.SECURITY_HUB, exc)
    except Exception as exc:  # noqa: BLE001 - said as the source's state, never raised
        return _failed(posture.SECURITY_HUB, exc)


def _control_finding(
    item: dict[str, Any], wanted: set[str], controls: dict[str, set[str]], failed: dict[str, list[Finding]]
) -> None:
    """Count one finding for the Runtimes it names, when it is the finding of a Security Hub control."""
    compliance = item.get("Compliance") or {}
    status = compliance.get("Status")
    if not str(item.get("ProductArn") or "").endswith(SECURITY_HUB_PRODUCT) or not status:
        return
    control = compliance.get("SecurityControlId") or str(item.get("GeneratorId") or "").rsplit("/", 1)[-1]
    if not control:
        return
    workflow = (item.get("Workflow") or {}).get("Status")
    for resource in item.get("Resources") or []:
        arn = resource.get("Id")
        if arn not in wanted:
            continue
        seen = controls.setdefault(arn, set())
        if control in seen:
            continue  # one finding for each standard when findings are not consolidated: one control
        seen.add(control)
        if status == "FAILED" and workflow in ("NEW", "NOTIFIED"):
            failed.setdefault(arn, []).append(
                Finding(
                    id=item.get("Id"),
                    type=control,
                    title=item.get("Title"),
                    severity=str((item.get("Severity") or {}).get("Label") or "").lower() or None,
                    status=status,
                    updated_at=iso(item.get("UpdatedAt")),
                )
            )


# --- Amazon Inspector ----------------------------------------------------------------------------


def _equals(value: str) -> dict[str, str]:
    return {"comparison": "EQUALS", "value": value}


def inspector_image(client: Any, image: Image) -> SourceRead:
    """Whether Amazon Inspector scans one image, and its active critical and high findings for it.

    Both requests name the account of the image's registry. An account
    that is the Amazon Inspector delegated administrator of an organization
    also lists what its member accounts hold, where a repository can carry
    the same name and tag.
    """
    try:
        covered = _coverage(client, image)
        if covered is None:
            return posture.unread(NOT_ENABLED, posture.IMAGE_NOT_COVERED)
        scan = covered.get("scanStatus") or {}
        if scan.get("statusCode") != "ACTIVE":
            reason = str(scan.get("reason") or "no reason given")
            return posture.unread(NOT_ENABLED, IMAGE_NOT_SCANNED.format(reason=reason))
        criteria: dict[str, Any] = {
            "awsAccountId": [_equals(image.account_id)],
            "findingStatus": [_equals("ACTIVE")],
            "resourceType": [_equals("AWS_ECR_CONTAINER_IMAGE")],
            "ecrImageRepositoryName": [_equals(image.repository)],
        }
        if image.digest:
            criteria["ecrImageHash"] = [_equals(image.digest)]
        else:
            criteria["ecrImageTags"] = [_equals(image.tag or "latest")]
        page = client.list_findings(
            filterCriteria={**criteria, "severity": [_equals("CRITICAL"), _equals("HIGH")]},
            sortCriteria={"field": "SEVERITY", "sortOrder": "DESC"},
            maxResults=INSPECTOR_PAGE,
        )
        items = list(page.get("findings") or [])
        cut = bool(page.get("nextToken"))
        if cut and not any(item.get("severity") == "CRITICAL" for item in items):
            # More exist than were read. Whatever order they came in, a critical one is not missed.
            critical = client.list_findings(
                filterCriteria={**criteria, "severity": [_equals("CRITICAL")]}, maxResults=1
            )
            items = [*(critical.get("findings") or []), *items]
        findings = tuple(
            Finding(
                id=(item.get("packageVulnerabilityDetails") or {}).get("vulnerabilityId") or item.get("findingArn"),
                type=item.get("type"),
                title=item.get("title"),
                severity=str(item.get("severity") or "").lower() or None,
                status=item.get("status"),
                updated_at=iso(item.get("updatedAt")),
            )
            for item in items
        )
        return SourceRead(
            state=ENABLED,
            findings={image.key: findings},
            incomplete=frozenset({image.key}) if cut else frozenset(),
        )
    except _CoverageCut:
        return posture.unread(NOT_READABLE, COVERAGE_CUT)
    except Exception as exc:  # noqa: BLE001 - said as the image's state, never raised
        return _failed(posture.INSPECTOR, exc)


def _coverage(client: Any, image: Image) -> dict[str, Any] | None:
    """What Amazon Inspector lists as covered for this image, or ``None`` when it lists nothing.

    An image named by a tag is asked for by repository and tag. An image
    named by a digest is asked for by repository, and found by the digest
    in the id of what is covered. Always in the account of the image's
    registry: see ``inspector_image``.
    """
    filters: dict[str, Any] = {
        "accountId": [_equals(image.account_id)],
        "resourceType": [_equals("AWS_ECR_CONTAINER_IMAGE")],
        "ecrRepositoryName": [_equals(image.repository)],
    }
    if not image.digest:
        filters["ecrImageTags"] = [_equals(image.tag or "latest")]
    token: str | None = None
    for _ in range(MAX_COVERAGE_PAGES):
        request: dict[str, Any] = {"filterCriteria": filters, "maxResults": 200}
        if token:
            request["nextToken"] = token
        page = client.list_coverage(**request)
        for covered in page.get("coveredResources") or []:
            if not image.digest or image.digest in str(covered.get("resourceId") or ""):
                return covered
        token = page.get("nextToken") or None
        if not token:
            return None
    # The repository holds more images than were listed: whether this one is covered is not known.
    raise _CoverageCut


def images_to_read(groups: Iterable[Sequence[Image]]) -> list[Image]:
    """The images that are read: of each group its first ``MAX_IMAGES`` distinct ones, by their keys.

    A group is the images of the Runtimes of one tenant. The bound is kept
    for each group on its own, so the images of one tenant never decide
    whether another tenant's image is read. An image that two groups run is
    read once.
    """
    chosen: dict[str, Image] = {}
    for images in groups:
        distinct = sorted({image.key: image for image in images}.values(), key=lambda image: image.key)
        for image in distinct[:MAX_IMAGES]:
            chosen.setdefault(image.key, image)
    return sorted(chosen.values(), key=lambda image: image.key)


def inspector(
    client_of: ClientOf, images: Sequence[Image], groups: Iterable[Sequence[Image]] | None = None
) -> tuple[dict[str, SourceRead], SourceRead | None]:
    """Each image's read, by its key, and the state of them all when Amazon Inspector could not be asked.

    At most ``MAX_IMAGES`` images are read for one group, in the order of
    their keys (``images_to_read``). Without ``groups`` the images are one
    group. An image beyond that has no read, which its agent's view says.
    """
    distinct = images_to_read([images] if groups is None else groups)
    if not distinct:
        return {}, None
    try:
        client = client_of("inspector2")
    except Exception as exc:  # noqa: BLE001 - every image then has this state
        return {}, _failed(posture.INSPECTOR, exc)
    reads = pmap(lambda image: inspector_image(client, image), distinct, max_workers=4)
    return {
        image.key: read if isinstance(read, SourceRead) else _failed(posture.INSPECTOR, read)
        for image, read in zip(distinct, reads, strict=True)
    }, None


# --- IAM Access Analyzer -------------------------------------------------------------------------


def access_analyzer(client_of: ClientOf, role_arns: Sequence[str]) -> SourceRead:
    """The active external-access findings of this account's analyzer that name one of these roles.

    An analyzer of the account is preferred to one of the organization when
    both are active here. An analyzer of the organization that lives in
    another account is not read.

    The analyzer's active findings about roles are listed, to
    ``MAX_ANALYZER_PAGES`` pages. That list is of every role of the account,
    so in an account with more such findings than those pages a role of
    these can be missing from it for the findings of roles nobody asked
    about. The roles are then asked for by their ARNs, 20 to a request, and
    one by one where such a request is cut in turn: a role is ``incomplete``
    only when its own findings are more than is read. If the analyzer
    refuses to be asked by resource, nothing is known beyond the first list,
    which is said for every role.
    """
    try:
        client = client_of("accessanalyzer")
        analyzers = [
            analyzer
            for analyzer in paginate(client, "list_analyzers", "analyzers")
            if analyzer.get("status") == "ACTIVE" and analyzer.get("type") in EXTERNAL_ANALYZERS
        ]
        if not analyzers:
            return posture.unread(NOT_ENABLED, NO_ANALYZER)
        analyzer = min(analyzers, key=lambda a: (a.get("type") != "ACCOUNT", str(a.get("name") or "")))
        wanted = set(role_arns)
        # For each role: its findings by finding id, so that one that is listed twice is one finding.
        found: dict[str, dict[str, Finding]] = {}

        def listed(resources: Sequence[str] | None) -> bool:
            """Read the active findings about these roles, or about every role. Whether the list was cut."""
            criteria: dict[str, Any] = {"resourceType": {"eq": ["AWS::IAM::Role"]}, "status": {"eq": ["ACTIVE"]}}
            if resources is not None:
                criteria = {"resource": {"eq": list(resources)}, **criteria}
            token: str | None = None
            for _ in range(MAX_ANALYZER_PAGES):
                request: dict[str, Any] = {"analyzerArn": analyzer["arn"], "filter": criteria}
                request["maxResults"] = ANALYZER_PAGE
                if token:
                    request["nextToken"] = token
                page = client.list_findings_v2(**request)
                for item in page.get("findings") or []:
                    arn = item.get("resource")
                    if arn in wanted and item.get("findingType") in (None, "ExternalAccess"):
                        held = found.setdefault(arn, {})
                        held[str(item.get("id") or len(held))] = Finding(
                            id=item.get("id"),
                            type=item.get("findingType") or "ExternalAccess",
                            status=item.get("status"),
                            updated_at=iso(item.get("updatedAt")),
                        )
                token = page.get("nextToken") or None
                if not token:
                    return False
            return True

        incomplete: frozenset[str] | None = frozenset()
        if listed(None):
            # More active findings about roles than were listed, most of them about roles that
            # nobody asked for. Each of these roles is asked for by its ARN before it is called unknown.
            try:
                cut: set[str] = set()
                for chunk in _chunks(sorted(wanted), ROLE_ARNS_PER_REQUEST):
                    if listed(chunk):
                        cut.update(chunk if len(chunk) == 1 else [arn for arn in chunk if listed([arn])])
                incomplete = frozenset(cut)
            except Exception as exc:  # noqa: BLE001 - then what the first list held is all that is known
                logger.warning("IAM Access Analyzer could not be asked by resource: %s", error_code(exc))
                incomplete = None
        return SourceRead(
            state=ENABLED,
            detail=posture.TRUST_ACCOUNT if analyzer.get("type") == "ACCOUNT" else posture.TRUST_ORGANIZATION,
            findings={arn: tuple(items.values()) for arn, items in found.items()},
            incomplete=incomplete,
        )
    except Exception as exc:  # noqa: BLE001 - said as the source's state, never raised
        return _failed(posture.ACCESS_ANALYZER, exc)


# --- AWS Config ----------------------------------------------------------------------------------


def config(client_of: ClientOf) -> SourceRead:
    """Whether AWS Config is recording in this account and Region."""
    try:
        client = client_of("config")
        recorders = client.describe_configuration_recorder_status().get("ConfigurationRecordersStatus") or []
        if any(recorder.get("recording") is True for recorder in recorders):
            return posture.unread(ENABLED)
        return posture.unread(NOT_ENABLED, CONFIG_OFF)
    except Exception as exc:  # noqa: BLE001 - said as the source's state, never raised
        return _failed(posture.CONFIG, exc)


def rule_results(client: Any, runtime_id: str) -> RuleResults:
    """The results of the AWS Config rules that evaluated one Runtime, at most ``MAX_RULE_RESULTS``. Never raises."""
    try:
        response = client.get_compliance_details_by_resource(ResourceType=RUNTIME_RESOURCE_TYPE, ResourceId=runtime_id)
        results = []
        for item in (response.get("EvaluationResults") or [])[:MAX_RULE_RESULTS]:
            qualifier = (item.get("EvaluationResultIdentifier") or {}).get("EvaluationResultQualifier") or {}
            name = qualifier.get("ConfigRuleName")
            results.append(
                Finding(
                    id=name,
                    type="AWS Config rule",
                    title=name,
                    status=item.get("ComplianceType"),
                    updated_at=iso(item.get("ResultRecordedTime")),
                )
            )
        cut = bool(response.get("NextToken")) or len(response.get("EvaluationResults") or []) > MAX_RULE_RESULTS
        return RuleResults(results=tuple(results), truncated=cut)
    except Exception as exc:  # noqa: BLE001 - said on the tab, never raised
        logger.warning("AWS Config rule results could not be read: %s", error_code(exc))
        return RuleResults(error=error_code(exc))


# --- the snapshot of one account and Region --------------------------------------------------------


def read(
    client_of: ClientOf,
    account_id: str,
    runtimes: Sequence[Runtime],
    now: dt.datetime,
    group_of: Callable[[Runtime], str | None] | None = None,
) -> Snapshot:
    """The five sources of one account and Region, read side by side for the Runtimes there. Never raises.

    ``runtimes`` are the Runtimes the cell reader read in that account and
    Region. They say what to ask for: the names of their roles, their ARNs
    and their images. Nothing is asked about any other resource.

    ``group_of`` says whose a Runtime is: its tenant, or ``NO_GROUP`` where
    nothing says. The bound on container images is kept for each group on
    its own. Without it every Runtime is in one group, which is right for an
    account of one tenant.
    """
    names = [name for runtime in runtimes if (name := posture.role_name(runtime.role_arn, account_id))]
    role_arns = [runtime.role_arn for runtime in runtimes if posture.role_name(runtime.role_arn, account_id)]
    arns = [runtime.arn for runtime in runtimes]
    by_group: dict[str | None, list[Image]] = {}
    for runtime in runtimes:
        image = posture.runtime_image(runtime)
        if image is not None:
            by_group.setdefault(group_of(runtime) if group_of is not None else NO_GROUP, []).append(image)
    images = [image for group in by_group.values() for image in group]
    tasks: list[tuple[str, Callable[[], Any]]] = [
        (posture.GUARDDUTY, lambda: guardduty(client_of, account_id, names, now)),
        (posture.SECURITY_HUB, lambda: security_hub(client_of, arns)),
        (posture.INSPECTOR, lambda: inspector(client_of, images, list(by_group.values()))),
        (posture.ACCESS_ANALYZER, lambda: access_analyzer(client_of, role_arns)),
        (posture.CONFIG, lambda: config(client_of)),
    ]
    done = dict(
        zip([name for name, _ in tasks], pmap(lambda task: task[1](), tasks, max_workers=len(tasks)), strict=True)
    )

    def source(name: str) -> SourceRead:
        result = done[name]
        return result if isinstance(result, SourceRead) else _failed(name, result)

    by_image, all_images = (
        done[posture.INSPECTOR]
        if isinstance(done[posture.INSPECTOR], tuple)
        else ({}, _failed(posture.INSPECTOR, done[posture.INSPECTOR]))
    )
    return Snapshot(
        granted=True,
        guardduty=source(posture.GUARDDUTY),
        security_hub=source(posture.SECURITY_HUB),
        access_analyzer=source(posture.ACCESS_ANALYZER),
        config=source(posture.CONFIG),
        inspector=by_image,
        inspector_state=all_images,
        read_at=iso(now),
    )
