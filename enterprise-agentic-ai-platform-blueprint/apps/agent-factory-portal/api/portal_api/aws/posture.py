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
  of finding ids for each 50 role names, at most ``MAX_GUARDDUTY_FINDINGS``
  findings fetched in requests of 50, and one request for the account's count.
- Security Hub: one request for each 20 Runtime ARNs, and at most
  ``MAX_SECURITY_HUB_PAGES`` pages of each.
- Inspector: at most ``MAX_IMAGES`` distinct images, each with at most
  ``MAX_COVERAGE_PAGES`` pages of coverage and two requests for findings.
- IAM Access Analyzer: the analyzers, and at most ``MAX_ANALYZER_PAGES``
  pages of findings.
- AWS Config: one request for the recorder's status. The results of its
  rules for one Runtime are read when that agent's tab is opened.

What was cut is said: ``SourceRead.incomplete`` names what more may exist for.
"""

from __future__ import annotations

import datetime as dt
import logging
from collections.abc import Callable, Sequence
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
MAX_GUARDDUTY_FINDINGS = 200
ARNS_PER_REQUEST = 20  # the most values Security Hub takes for one filter attribute
SECURITY_HUB_PAGE = 100
MAX_SECURITY_HUB_PAGES = 5
MAX_IMAGES = 20
MAX_COVERAGE_PAGES = 5
INSPECTOR_PAGE = 100
MAX_ANALYZER_PAGES = 10
ANALYZER_PAGE = 100
MAX_RULE_RESULTS = 50
# The type of an AgentCore Runtime as AWS Config and AWS CloudFormation name it.
RUNTIME_RESOURCE_TYPE = "AWS::BedrockAgentCore::Runtime"
# The product a Security Hub control finding carries, as the end of its product ARN.
SECURITY_HUB_PRODUCT = ":product/aws/securityhub"
EXTERNAL_ANALYZERS = ("ACCOUNT", "ORGANIZATION")  # the two types that analyse external access

GUARDDUTY_OFF = "Amazon GuardDuty is not enabled in this account and Region."
GUARDDUTY_SUSPENDED = "Amazon GuardDuty is suspended in this account and Region."
SECURITY_HUB_OFF = "AWS Security Hub CSPM is not enabled in this account and Region."
NO_ANALYZER = (
    "No external access analyzer is active in this account and Region. An analyzer in another account is not read."
)
CONFIG_OFF = "AWS Config is not recording in this account and Region."
IMAGE_NOT_SCANNED = "Amazon Inspector lists this image and is not scanning it ({reason})."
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


def guardduty(client_of: ClientOf, account_id: str, role_names: Sequence[str], now: dt.datetime) -> SourceRead:
    """The unarchived findings of the last 30 days that name one of these roles, most severe first.

    A finding is kept when its user type is ``AssumedRole``, its user name
    is one of ``role_names`` and it belongs to this account: a GuardDuty
    administrator account also lists the findings of its member accounts,
    where another role can carry the same name.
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
        ids: list[str] = []
        incomplete: set[str] = set()
        for chunk in _chunks(names, ROLE_NAMES_PER_REQUEST):
            if len(ids) >= MAX_GUARDDUTY_FINDINGS:
                incomplete.update(chunk)  # never asked for: nothing is known of these roles
                continue
            criteria = {
                **window,
                "resource.accessKeyDetails.userName": {"Equals": chunk},
                "resource.accessKeyDetails.userType": {"Equals": ["AssumedRole"]},
            }
            token: str | None = None
            while True:
                request: dict[str, Any] = {
                    "DetectorId": detector_id,
                    "FindingCriteria": {"Criterion": criteria},
                    "SortCriteria": {"AttributeName": "severity", "OrderBy": "DESC"},
                    "MaxResults": GUARDDUTY_PAGE,
                }
                if token:
                    request["NextToken"] = token
                page = client.list_findings(**request)
                listed = page.get("FindingIds") or []
                room = MAX_GUARDDUTY_FINDINGS - len(ids)
                ids.extend(listed[:room])
                token = page.get("NextToken") or None
                if len(listed) > room or (token and len(ids) >= MAX_GUARDDUTY_FINDINGS):
                    incomplete.update(chunk)  # more exist for these roles than are read
                    break
                if not token:
                    break
        wanted = set(names)
        found: dict[str, list[Finding]] = {}
        for chunk in _chunks(ids, GUARDDUTY_PAGE):
            for item in client.get_findings(DetectorId=detector_id, FindingIds=chunk).get("Findings") or []:
                key = (item.get("Resource") or {}).get("AccessKeyDetails") or {}
                name = key.get("UserName")
                if key.get("UserType") != "AssumedRole" or name not in wanted:
                    continue
                if item.get("AccountId") != account_id or (item.get("Service") or {}).get("Archived") is True:
                    continue
                found.setdefault(name, []).append(
                    Finding(
                        id=item.get("Id"),
                        type=item.get("Type"),
                        title=item.get("Title"),
                        severity=posture.severity_word(item.get("Severity")),
                        updated_at=iso(item.get("UpdatedAt")),
                    )
                )
        return SourceRead(
            state=ENABLED,
            findings={name: tuple(items) for name, items in found.items()},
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
    """
    try:
        client = client_of("securityhub")
        arns = sorted(set(runtime_arns))
        controls: dict[str, set[str]] = {}
        failed: dict[str, list[Finding]] = {}
        incomplete: set[str] = set()
        for chunk in _chunks(arns, ARNS_PER_REQUEST) or [[]]:
            filters: dict[str, Any] = {"RecordState": [{"Value": "ACTIVE", "Comparison": "EQUALS"}]}
            if chunk:
                filters["ResourceId"] = [{"Value": arn, "Comparison": "EQUALS"} for arn in chunk]
            token: str | None = None
            for page_number in range(1, MAX_SECURITY_HUB_PAGES + 1):
                request: dict[str, Any] = {"Filters": filters, "MaxResults": SECURITY_HUB_PAGE if chunk else 1}
                if token:
                    request["NextToken"] = token
                page = client.get_findings(**request)
                for item in page.get("Findings") or []:
                    _control_finding(item, set(chunk), controls, failed)
                token = page.get("NextToken") or None
                if not token or not chunk:
                    break
                if page_number == MAX_SECURITY_HUB_PAGES:
                    incomplete.update(chunk)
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
    """Whether Amazon Inspector scans one image, and its active critical and high findings for it."""
    try:
        covered = _coverage(client, image)
        if covered is None:
            return posture.unread(NOT_ENABLED, posture.IMAGE_NOT_COVERED)
        scan = covered.get("scanStatus") or {}
        if scan.get("statusCode") != "ACTIVE":
            reason = str(scan.get("reason") or "no reason given")
            return posture.unread(NOT_ENABLED, IMAGE_NOT_SCANNED.format(reason=reason))
        criteria: dict[str, Any] = {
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
    in the id of what is covered.
    """
    filters: dict[str, Any] = {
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


def inspector(client_of: ClientOf, images: Sequence[Image]) -> tuple[dict[str, SourceRead], SourceRead | None]:
    """Each image's read, by its key, and the state of them all when Amazon Inspector could not be asked.

    At most ``MAX_IMAGES`` images are read, in the order of their keys. An
    image beyond that has no read, which its agent's view says.
    """
    distinct = sorted({image.key: image for image in images}.values(), key=lambda image: image.key)[:MAX_IMAGES]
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
        found: dict[str, list[Finding]] = {}
        token: str | None = None
        cut = False
        for page_number in range(1, MAX_ANALYZER_PAGES + 1):
            request: dict[str, Any] = {
                "analyzerArn": analyzer["arn"],
                "filter": {"resourceType": {"eq": ["AWS::IAM::Role"]}, "status": {"eq": ["ACTIVE"]}},
                "maxResults": ANALYZER_PAGE,
            }
            if token:
                request["nextToken"] = token
            page = client.list_findings_v2(**request)
            for item in page.get("findings") or []:
                arn = item.get("resource")
                if arn in wanted and item.get("findingType") in (None, "ExternalAccess"):
                    found.setdefault(arn, []).append(
                        Finding(
                            id=item.get("id"),
                            type=item.get("findingType") or "ExternalAccess",
                            status=item.get("status"),
                            updated_at=iso(item.get("updatedAt")),
                        )
                    )
            token = page.get("nextToken") or None
            if not token:
                break
            cut = page_number == MAX_ANALYZER_PAGES
        return SourceRead(
            state=ENABLED,
            detail=posture.TRUST_ACCOUNT if analyzer.get("type") == "ACCOUNT" else posture.TRUST_ORGANIZATION,
            findings={arn: tuple(items) for arn, items in found.items()},
            incomplete=None if cut else frozenset(),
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


def read(client_of: ClientOf, account_id: str, runtimes: Sequence[Runtime], now: dt.datetime) -> Snapshot:
    """The five sources of one account and Region, read side by side for the Runtimes there. Never raises.

    ``runtimes`` are the Runtimes the cell reader read in that account and
    Region. They say what to ask for: the names of their roles, their ARNs
    and their images. Nothing is asked about any other resource.
    """
    names = [name for runtime in runtimes if (name := posture.role_name(runtime.role_arn, account_id))]
    role_arns = [runtime.role_arn for runtime in runtimes if posture.role_name(runtime.role_arn, account_id)]
    arns = [runtime.arn for runtime in runtimes]
    images = [image for runtime in runtimes if (image := posture.runtime_image(runtime)) is not None]
    tasks: list[tuple[str, Callable[[], Any]]] = [
        (posture.GUARDDUTY, lambda: guardduty(client_of, account_id, names, now)),
        (posture.SECURITY_HUB, lambda: security_hub(client_of, arns)),
        (posture.INSPECTOR, lambda: inspector(client_of, images)),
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
