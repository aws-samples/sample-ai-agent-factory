# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0
"""The security posture of an agent: what each source holds about it, and what each source is silent about.

The reads run against ``tests.fakes.FakeCellServices``, which filters, sorts
and pages as each service does. Every request the reads make is then checked
against the pinned SDK's own model of that operation. Nothing touches the
network.
"""

from __future__ import annotations

import dataclasses
import datetime as dt
from typing import Any

import boto3
import pytest
from botocore.validate import validate_parameters

from portal_api import posture, risk
from portal_api.aws import posture as reader
from portal_api.config import load_settings
from portal_api.mappers.agents import Runtime
from portal_api.posture import ENABLED, NOT_APPLICABLE, NOT_ENABLED, NOT_GRANTED, NOT_READABLE
from tests.conftest import BASE_ENV, CELL_ACCOUNT, OTHER_ACCOUNT, REGION, RUNTIME_ARN
from tests.fakes import FakeCellServices, attack_sequence, client_error, control_finding, threat

NOW = dt.datetime.now(dt.UTC)
CELL = load_settings(BASE_ENV).cells[0]
ROLE = f"arn:aws:iam::{CELL_ACCOUNT}:role/service-role/travel-runtime-role"
OTHER_ROLE = f"arn:aws:iam::{CELL_ACCOUNT}:role/claims-runtime-role"
OTHER_ARN = RUNTIME_ARN.replace("travel_agent-AbCdEf1234", "claims_agent-ZyXwVu9876")
REGISTRY = f"{CELL_ACCOUNT}.dkr.ecr.{REGION}.amazonaws.com"
DIGEST = "sha256:" + "ab" * 32

# The SDK operation behind each request the fake records.
OPERATIONS = {
    "list_detectors": ("guardduty", "ListDetectors"),
    "get_detector": ("guardduty", "GetDetector"),
    "guardduty.list_findings": ("guardduty", "ListFindings"),
    "guardduty.get_findings": ("guardduty", "GetFindings"),
    "get_findings_statistics": ("guardduty", "GetFindingsStatistics"),
    "securityhub.get_findings": ("securityhub", "GetFindings"),
    "list_coverage": ("inspector2", "ListCoverage"),
    "inspector2.list_findings": ("inspector2", "ListFindings"),
    "list_analyzers": ("accessanalyzer", "ListAnalyzers"),
    "list_findings_v2": ("accessanalyzer", "ListFindingsV2"),
    "describe_configuration_recorder_status": ("config", "DescribeConfigurationRecorderStatus"),
    "get_compliance_details_by_resource": ("config", "GetComplianceDetailsByResource"),
}
_MODELS: dict[str, Any] = {}


def model_of(service: str) -> Any:
    """The pinned SDK's model of one service. Made without a request: no credentials, no network."""
    if service not in _MODELS:
        client = boto3.client(service, region_name=REGION, aws_access_key_id="x", aws_secret_access_key="x")
        _MODELS[service] = client.meta.service_model
    return _MODELS[service]


def accepted_by_the_sdk(calls: list[tuple[str, dict[str, Any]]], operations: dict[str, tuple[str, str]]) -> int:
    """Check every recorded request against the pinned SDK's model of its operation. Returns how many were checked."""
    for label, arguments in calls:
        service, operation = operations[label]
        validate_parameters(arguments, model_of(service).operation_model(operation).input_shape)
    return len(calls)


def not_in_the_sdk(value: Any, shape: Any, path: str = "") -> list[str]:
    """The fields of a response-shaped value that the pinned SDK's model of that response does not have."""
    if shape.type_name == "structure" and isinstance(value, dict):
        unknown = [f"{path}.{key}" for key in value if key not in shape.members]
        for key, inner in value.items():
            if key in shape.members:
                unknown += not_in_the_sdk(inner, shape.members[key], f"{path}.{key}")
        return unknown
    if shape.type_name == "list" and isinstance(value, list):
        return [field for item in value for field in not_in_the_sdk(item, shape.member, f"{path}[]")]
    return []


def runtime(arn: str = RUNTIME_ARN, role: str | None = ROLE, **fields: Any) -> Runtime:
    values: dict[str, Any] = {
        "arn": arn,
        "runtime_id": arn.rsplit("/", 1)[-1],
        "name": "r",
        "status": "READY",
        "version": "1",
        "description": None,
        "created_at": None,
        "updated_at": None,
        "tags": {},
        "gateway_url": None,
        "cell": CELL,
        "account_id": CELL_ACCOUNT,
        "region": REGION,
        "role_arn": role,
        "artifact_kind": "code",
        **fields,
    }
    return Runtime(**values)


def container(uri: str, **fields: Any) -> Runtime:
    return runtime(artifact_kind="container", container_uri=uri, **fields)


def services() -> FakeCellServices:
    return FakeCellServices(CELL_ACCOUNT)


def snapshot_of(fake: FakeCellServices, *runtimes: Runtime) -> posture.Snapshot:
    return reader.read(lambda service: fake, CELL_ACCOUNT, list(runtimes), NOW)


def facts_of(fake: FakeCellServices, subject: Runtime, *others: Runtime) -> posture.PostureFacts:
    return posture.facts(posture.views(snapshot_of(fake, subject, *others), subject))


ROLE_NAME = "resource.accessKeyDetails.userName"


def listed_by(fake: FakeCellServices, attribute: str) -> list[dict[str, Any]]:
    """The lists of GuardDuty findings that were asked for by one attribute: a role's name, or the finding's type."""
    return [
        arguments
        for label, arguments in fake.calls
        if label == "guardduty.list_findings" and attribute in arguments["FindingCriteria"]["Criterion"]
    ]


# --- the pure helpers ---------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("score", "word"),
    [(10, "critical"), (9.0, "critical"), (8.9, "high"), (7.0, "high"), (6.9, "medium"), (4.0, "medium")]
    + [(3.9, "low"), (1.0, "low"), ("8", "high"), (None, None), ("high", None)],
)
def test_a_guardduty_severity_is_the_word_of_its_documented_range(score, word):
    assert posture.severity_word(score) == word


def test_the_highest_severity_and_the_order_of_the_words():
    assert posture.highest(["low", "critical", "high"]) == "critical"
    assert posture.highest(["informational", "low"]) == "low"
    assert posture.highest(["untriaged", "medium"]) == "medium"  # a word no order names ranks below all
    assert posture.highest([None, None]) is None and posture.highest([]) is None


def test_a_role_is_named_without_its_path_and_only_in_its_own_account():
    assert posture.role_name(ROLE) == "travel-runtime-role"
    assert posture.role_name(ROLE, CELL_ACCOUNT) == "travel-runtime-role"
    # Twins: a role of another account, and what is not a role's ARN.
    assert posture.role_name(ROLE, OTHER_ACCOUNT) is None
    for other in (None, "", "travel-runtime-role", f"arn:aws:iam::{CELL_ACCOUNT}:user/someone", RUNTIME_ARN):
        assert posture.role_name(other) is None


@pytest.mark.parametrize(
    ("uri", "repository", "tag", "digest", "key"),
    [
        (f"{REGISTRY}/agents/travel:v7", "agents/travel", "v7", None, "agents/travel:v7"),
        (f"{REGISTRY}/travel@{DIGEST}", "travel", None, DIGEST, f"travel@{DIGEST}"),
        # Both: the digest is the exact image.
        (f"{REGISTRY}/travel:v7@{DIGEST}", "travel", None, DIGEST, f"travel@{DIGEST}"),
        # Neither: the tag an address names by default.
        (f"{REGISTRY}/travel", "travel", "latest", None, "travel:latest"),
    ],
)
def test_the_image_of_a_container_address(uri, repository, tag, digest, key):
    image = posture.image_of(uri)
    assert image is not None
    assert (image.account_id, image.region) == (CELL_ACCOUNT, REGION)
    assert (image.repository, image.tag, image.digest, image.key) == (repository, tag, digest, key)


@pytest.mark.parametrize(
    "uri",
    [None, "", "public.ecr.aws/vendor/agent:1", "docker.io/library/python:3.13", f"{REGISTRY}/", f"{REGISTRY}/a b:1"]
    + [f"{REGISTRY}/travel@sha256:short", f"https://{REGISTRY}/travel:v7"],
)
def test_an_address_outside_a_private_registry_is_no_image(uri):
    assert posture.image_of(uri) is None


def test_a_snapshot_that_was_not_granted_or_not_read_has_one_state_for_every_source():
    not_granted = posture.views(posture.NOT_GRANTED_SNAPSHOT, runtime())
    assert posture.states(not_granted) == dict.fromkeys(posture.SOURCES, NOT_GRANTED)
    assert {view.detail for view in not_granted.values()} == {posture.NOT_GRANTED_DETAIL}
    assert posture.facts(not_granted) == posture.PostureFacts()
    unread = posture.views(posture.unreadable("AccessDenied"), container(f"{REGISTRY}/travel:v7"))
    assert posture.states(unread) == dict.fromkeys(posture.SOURCES, NOT_READABLE)
    assert {view.detail for view in unread.values()} == {"AccessDenied"}
    assert posture.facts(unread) == posture.PostureFacts()
    assert not posture.NOT_GRANTED_SNAPSHOT.granted and posture.unreadable("x").granted
    assert posture.fully_read(posture.NOT_GRANTED_SNAPSHOT) and not posture.fully_read(posture.unreadable("x"))
    # No count and no finding is ever carried by a source that says nothing.
    for view in (*not_granted.values(), *unread.values()):
        assert view.counts is None and view.items == () and view.fact is None


# --- Amazon GuardDuty -----------------------------------------------------------------------------------


def test_a_finding_about_the_runtimes_role_is_the_agents():
    fake = services()
    fake.threats = [threat("f-high", "travel-runtime-role", 8.0, account=CELL_ACCOUNT, title="Anomalous invocations")]
    subject = runtime()
    view = posture.views(snapshot_of(fake, subject), subject)[posture.GUARDDUTY]
    assert (view.state, view.fact, view.matched_on) == (ENABLED, "high", posture.MATCH_ROLE)
    assert view.counts == {"critical": 0, "high": 1, "medium": 0, "low": 0} and not view.truncated
    (item,) = view.items
    assert (item.id, item.type, item.title, item.severity) == (
        "f-high",
        "Impact:IAMUser/AnomalousBehavior",
        "Anomalous invocations",
        "high",
    )
    assert view.features == {"ai_protection": NOT_ENABLED}
    assert [r.code for r in risk.assess(risk.RiskFacts(threat_finding_severity=view.fact)).reasons] == [
        "THREAT_FINDING_HIGH"
    ]


@pytest.mark.parametrize(
    "other",
    [
        # Each differs from the finding above in one respect, and is not the agent's.
        {"user_type": "IAMUser"},  # a user that carries the role's name
        {"archived": True},
        {"updated": NOW - dt.timedelta(days=31)},
        {"account": OTHER_ACCOUNT},  # a member account's finding in an administrator's detector
        {"role": "another-role"},
        {"role": "service-role/travel-runtime-role"},  # the name alone names a role session, never its path
    ],
    ids=["a user of that name", "archived", "older than the window", "another account", "another role", "with a path"],
)
def test_a_finding_that_is_not_about_the_runtimes_role_is_not_the_agents(other):
    fake = services()
    values = {"role": "travel-runtime-role", "account": CELL_ACCOUNT, **other}
    fake.threats = [threat("f-other", values.pop("role"), 9.5, **values)]
    subject = runtime()
    view = posture.views(snapshot_of(fake, subject), subject)[posture.GUARDDUTY]
    # The source is on and holds nothing about this agent: that is "none", which raises nothing.
    assert (view.state, view.fact, view.items) == (ENABLED, posture.NONE, ())
    assert view.counts == {"critical": 0, "high": 0, "medium": 0, "low": 0}
    assert risk.assess(risk.RiskFacts(threat_finding_severity=view.fact)).reasons == ()


def test_the_fact_is_the_highest_severity_and_a_low_finding_raises_nothing():
    fake = services()
    fake.threats = [
        threat("f-low", "travel-runtime-role", 2.0, account=CELL_ACCOUNT),
        threat("f-medium", "travel-runtime-role", 5.0, account=CELL_ACCOUNT),
        threat("f-critical", "travel-runtime-role", 9.0, account=CELL_ACCOUNT),
    ]
    subject = runtime()
    view = posture.views(snapshot_of(fake, subject), subject)[posture.GUARDDUTY]
    assert view.fact == "critical" and [item.id for item in view.items] == ["f-critical", "f-medium", "f-low"]
    assert view.counts == {"critical": 1, "high": 0, "medium": 1, "low": 1}
    fake.threats = fake.threats[:1]
    low = posture.views(snapshot_of(fake, subject), subject)[posture.GUARDDUTY]
    assert low.fact == "low" and risk.assess(risk.RiskFacts(threat_finding_severity="low")).reasons == ()


def test_a_role_that_two_runtimes_share_ties_one_finding_to_both():
    fake = services()
    fake.threats = [threat("f-shared", "travel-runtime-role", 7.5, account=CELL_ACCOUNT)]
    first, second, third = runtime(), runtime(OTHER_ARN, ROLE), runtime(OTHER_ARN + "x", OTHER_ROLE)
    snapshot = snapshot_of(fake, first, second, third)
    for subject in (first, second):
        assert posture.views(snapshot, subject)[posture.GUARDDUTY].fact == "high"
    # Twin: a Runtime on another role is not touched by it.
    assert posture.views(snapshot, third)[posture.GUARDDUTY].fact == posture.NONE
    # One request names both roles once: a role is asked about once however many Runtimes run as it.
    (listed,) = listed_by(fake, ROLE_NAME)
    names = listed["FindingCriteria"]["Criterion"][ROLE_NAME]["Equals"]
    assert names == ["claims-runtime-role", "travel-runtime-role"]


def test_what_is_asked_of_guardduty():
    fake = services()
    fake.threats = [threat("f-1", "travel-runtime-role", 8.0, account=CELL_ACCOUNT)]
    snapshot_of(fake, runtime())
    assert [label for label in fake.operations() if "guardduty" in label or label.startswith(("list_d", "get_"))] == [
        "list_detectors",
        "get_detector",
        "guardduty.list_findings",  # the attack sequences, by their type
        "guardduty.list_findings",  # the findings about one identity, by the roles' names
        "guardduty.get_findings",
        "get_findings_statistics",
    ]
    (listed,) = listed_by(fake, ROLE_NAME)
    criterion = listed["FindingCriteria"]["Criterion"]
    assert criterion["service.archived"] == {"Equals": ["false"]}
    assert criterion["accountId"] == {"Equals": [CELL_ACCOUNT]}
    assert criterion["resource.accessKeyDetails.userType"] == {"Equals": ["AssumedRole"]}
    since = criterion["updatedAt"]["GreaterThanOrEqual"]
    assert since == int((NOW - dt.timedelta(days=30)).timestamp() * 1000) and posture.GUARDDUTY_WINDOW_DAYS == 30
    assert listed["SortCriteria"] == {"AttributeName": "severity", "OrderBy": "DESC"} and listed["MaxResults"] == 50
    # The attack sequences are asked for in the same window and account, by the five types the service documents.
    (sequences,) = listed_by(fake, "type")
    assert sequences["FindingCriteria"]["Criterion"] == {
        "accountId": {"Equals": [CELL_ACCOUNT]},
        "service.archived": {"Equals": ["false"]},
        "updatedAt": {"GreaterThanOrEqual": since},
        "type": {"Equals": list(reader.ATTACK_SEQUENCE_TYPES)},
    }
    assert sequences["SortCriteria"] == listed["SortCriteria"] and sequences["MaxResults"] == 50
    assert len(reader.ATTACK_SEQUENCE_TYPES) == 5 and all(
        t.startswith("AttackSequence:") for t in reader.ATTACK_SEQUENCE_TYPES
    )
    # The account's count is asked for the same window and account, with no role named.
    (counted,) = [arguments for label, arguments in fake.calls if label == "get_findings_statistics"]
    assert set(counted["FindingCriteria"]["Criterion"]) == {"accountId", "service.archived", "updatedAt"}
    assert counted["FindingCriteria"]["Criterion"]["updatedAt"] == {"GreaterThanOrEqual": since}


def test_the_accounts_count_holds_every_unarchived_finding_of_the_window():
    fake = services()
    fake.threats = [
        threat("f-agent", "travel-runtime-role", 8.0, account=CELL_ACCOUNT),
        threat("f-operator-1", "an-operator", 5.0, account=CELL_ACCOUNT, user_type="IAMUser"),
        threat("f-operator-2", "an-operator", 5.0, account=CELL_ACCOUNT, user_type="IAMUser"),
        threat("f-archived", "an-operator", 5.0, account=CELL_ACCOUNT, user_type="IAMUser", archived=True),
        threat("f-old", "an-operator", 5.0, account=CELL_ACCOUNT, updated=NOW - dt.timedelta(days=40)),
    ]
    assert snapshot_of(fake, runtime()).guardduty.account_findings == 3
    # Twin: when that one count cannot be read the source is still read, and the count is not known.
    fake.fail["get_findings_statistics"] = client_error("AccessDeniedException")
    read = snapshot_of(fake, runtime()).guardduty
    assert (read.state, read.account_findings, len(read.of("travel-runtime-role"))) == (ENABLED, None, 1)


@pytest.mark.parametrize(
    ("change", "state", "detail"),
    [
        ({"detector": None}, NOT_ENABLED, reader.GUARDDUTY_OFF),
        ({"detector_status": "DISABLED"}, NOT_ENABLED, reader.GUARDDUTY_SUSPENDED),
    ],
)
def test_guardduty_that_is_off_says_so_and_nothing_about_the_agent(change, state, detail):
    fake = services()
    fake.threats = [threat("f-1", "travel-runtime-role", 9.5, account=CELL_ACCOUNT)]
    for name, value in change.items():
        setattr(fake, name, value)
    subject = runtime()
    view = posture.views(snapshot_of(fake, subject), subject)[posture.GUARDDUTY]
    assert (view.state, view.detail, view.fact, view.counts, view.items) == (state, detail, None, None, ())
    assert "guardduty.list_findings" not in fake.operations()  # nothing more is asked of a service that is off
    # Twin: the same account with the detector on raises the finding.
    assert facts_of(services_with(fake.threats), subject).threat_finding_severity == "critical"


def services_with(threats: list[dict[str, Any]]) -> FakeCellServices:
    fake = services()
    fake.threats = list(threats)
    return fake


def test_ai_protection_is_a_feature_of_the_account_and_never_a_finding():
    fake = services()
    off = snapshot_of(fake, runtime()).guardduty
    fake.ai_protection = True
    on = snapshot_of(fake, runtime()).guardduty
    assert (off.features, on.features) == ({"ai_protection": NOT_ENABLED}, {"ai_protection": ENABLED})
    # Off or on, it raises no reason: a service that is off is true of the account, not of the agent.
    for snapshot_features in (off, on):
        assert snapshot_features.state == ENABLED
    assert facts_of(services(), runtime()).threat_finding_severity == posture.NONE


def test_a_guardduty_read_that_fails_is_not_readable_with_the_error_code_alone():
    fake = services()
    fake.fail["list_detectors"] = client_error("AccessDeniedException")
    subject = runtime()
    view = posture.views(snapshot_of(fake, subject), subject)[posture.GUARDDUTY]
    assert (view.state, view.detail, view.fact) == (NOT_READABLE, "AccessDeniedException", None)
    # A failure in the middle is the same: nothing half-read is reported.
    fake = services_with([threat("f-1", "travel-runtime-role", 9.5, account=CELL_ACCOUNT)])
    fake.fail["guardduty.get_findings"] = client_error("InternalServerErrorException")
    view = posture.views(snapshot_of(fake, subject), subject)[posture.GUARDDUTY]
    assert (view.state, view.detail, view.items) == (NOT_READABLE, "InternalServerErrorException", ())


def test_a_runtime_whose_role_is_not_known_gets_no_fact_from_a_source_that_names_roles():
    fake = services_with([threat("f-1", "travel-runtime-role", 9.5, account=CELL_ACCOUNT)])
    fake.analyzers = [analyzer("ACCOUNT")]
    unknown, elsewhere = runtime(role=None), runtime(role=f"arn:aws:iam::{OTHER_ACCOUNT}:role/travel-runtime-role")
    for subject, detail in ((unknown, posture.ROLE_NOT_KNOWN), (elsewhere, posture.ROLE_ELSEWHERE)):
        views = posture.views(snapshot_of(fake, subject), subject)
        for source in (posture.GUARDDUTY, posture.ACCESS_ANALYZER):
            assert (views[source].state, views[source].detail) == (NOT_READABLE, detail)
            assert views[source].fact is None and views[source].counts is None
        # The feature of the account is still said.
        assert views[posture.GUARDDUTY].features == {"ai_protection": NOT_ENABLED}
        assert posture.facts(views).threat_finding_severity is None
    # A role of another account is never asked about by name here: a name is unique in one account only.
    assert "guardduty.list_findings" not in fake.operations()


BUSY_ROLE = f"arn:aws:iam::{CELL_ACCOUNT}:role/busy-role"


def names_asked(fake: FakeCellServices) -> list[list[str]]:
    """The role names of every list of findings that was asked for by name, in the order they were asked."""
    return [arguments["FindingCriteria"]["Criterion"][ROLE_NAME]["Equals"] for arguments in listed_by(fake, ROLE_NAME)]


def test_each_role_has_a_share_of_its_own_whatever_another_role_holds():
    """TS-4. One list asks for both roles, and 230 findings about one of them fill it. The other is still read.

    In an account two tenants share, the busy role is another tenant's. Once its findings left this
    role with nothing read, no fact and "more exists": the agent lost its risk reason.
    """
    fake = services()
    mine = threat("f-mine", "travel-runtime-role", 9.0, account=CELL_ACCOUNT)
    fake.threats = [threat(f"f-{n:03}", "busy-role", 9.5, account=CELL_ACCOUNT) for n in range(230)]
    fake.threats.append(mine)
    busy, quiet = runtime(OTHER_ARN, BUSY_ROLE), runtime()
    snapshot = snapshot_of(fake, busy, quiet)
    # The list of both was read to its bound, four pages, and cut. Then the role that did not hold
    # its share among what was listed was listed on its own.
    both = ["busy-role", "travel-runtime-role"]
    assert names_asked(fake) == [both] * 4 + [["travel-runtime-role"]]
    assert listed_by(fake, ROLE_NAME)[-1]["MaxResults"] == reader.GUARDDUTY_ROLE_SHARE == 20
    quiet_view = posture.views(snapshot, quiet)[posture.GUARDDUTY]
    assert (quiet_view.fact, quiet_view.truncated, [item.id for item in quiet_view.items]) == (
        "critical",
        False,
        ["f-mine"],
    )
    assert quiet_view.counts == {"critical": 1, "high": 0, "medium": 0, "low": 0}
    assert "THREAT_FINDING_CRITICAL" in [
        reason.code for reason in risk.assess(risk.RiskFacts(threat_finding_severity=quiet_view.fact)).reasons
    ]
    # The busy role keeps its share, its most severe, and says that more exists.
    busy_view = posture.views(snapshot, busy)[posture.GUARDDUTY]
    assert (busy_view.fact, busy_view.truncated, len(busy_view.items)) == ("critical", True, 20)
    assert snapshot.guardduty.incomplete == frozenset({"busy-role"})
    # What this role is shown is what it is shown when the other role holds nothing at all.
    for others in (0, 150, 199, 200, 5000):
        fake.threats = [threat(f"f-{n:04}", "busy-role", 9.5, account=CELL_ACCOUNT) for n in range(others)]
        fake.threats.append(mine)
        assert posture.views(snapshot_of(fake, busy, quiet), quiet)[posture.GUARDDUTY] == quiet_view, others
    # A role with no finding is known to be clear, however full the list it was asked for in.
    fake.threats = [threat(f"f-{n:03}", "busy-role", 9.5, account=CELL_ACCOUNT) for n in range(230)]
    clear = posture.views(snapshot_of(fake, busy, quiet), quiet)[posture.GUARDDUTY]
    assert (clear.fact, clear.truncated, clear.items) == (posture.NONE, False, ())


@pytest.mark.parametrize(("own", "truncated"), [(19, False), (20, False), (21, True), (30, True)])
def test_what_a_role_is_shown_is_the_same_whether_the_list_it_was_asked_for_in_was_cut_or_not(own, truncated):
    """At most its share is kept for a role, its most severe, by that rule alone: so no other role decides it."""
    mine = [
        threat(f"m-{n:02}", "travel-runtime-role", 8.0 if n < 12 else 5.0, account=CELL_ACCOUNT) for n in range(own)
    ]
    busy, subject = runtime(OTHER_ARN, BUSY_ROLE), runtime()
    seen = []
    # The other role holds nothing; enough to cut the list while this role's findings are the most
    # severe of it; and enough to cut it while this role's findings are the least severe.
    for others, severity in ((0, 9.5), (230, 2.0), (230, 9.5)):
        fake = services()
        fake.threats = [
            *mine,
            *(threat(f"b-{n:03}", "busy-role", severity, account=CELL_ACCOUNT) for n in range(others)),
        ]
        view = posture.views(snapshot_of(fake, busy, subject), subject)[posture.GUARDDUTY]
        seen.append((view.fact, view.truncated, view.counts, len(view.items)))
    assert seen[0] == seen[1] == seen[2]
    kept = min(own, reader.GUARDDUTY_ROLE_SHARE)
    assert seen[0] == ("high", truncated, {"critical": 0, "high": 12, "medium": kept - 12, "low": 0}, kept)


def test_a_role_whose_own_list_fails_keeps_what_was_read_of_it_and_is_not_called_clear():
    fake = services()
    fake.threats = [threat(f"f-{n:03}", "busy-role", 9.5, account=CELL_ACCOUNT) for n in range(230)]
    fake.threats.append(threat("f-other", "claims-runtime-role", 8.0, account=CELL_ACCOUNT))
    real = fake.list_findings

    def failing_for_one(**kwargs: Any) -> dict[str, Any]:
        named = kwargs.get("FindingCriteria", {}).get("Criterion", {}).get(ROLE_NAME, {}).get("Equals")
        if named == ["travel-runtime-role"]:
            raise client_error("ThrottlingException", "ListFindings")
        return real(**kwargs)

    fake.list_findings = failing_for_one  # type: ignore[method-assign]
    busy, unlucky, other = runtime(OTHER_ARN, BUSY_ROLE), runtime(), runtime(f"{OTHER_ARN}2", OTHER_ROLE)
    snapshot = snapshot_of(fake, busy, unlucky, other)
    assert snapshot.guardduty.state == ENABLED  # one role that could not be listed does not fail the source
    view = posture.views(snapshot, unlucky)[posture.GUARDDUTY]
    assert (view.fact, view.truncated, view.items) == (None, True, ())  # not known, never "none"
    # Twin: the role beside it, whose own list worked.
    fine = posture.views(snapshot, other)[posture.GUARDDUTY]
    assert (fine.fact, fine.truncated, [item.id for item in fine.items]) == ("high", False, ["f-other"])


def test_every_list_of_role_names_has_a_bound_of_its_own():
    """Sixty roles are two lists. Once the first list's findings left nothing for the second to be asked."""
    fake = services()
    many = [runtime(f"{OTHER_ARN}{n:02}", f"arn:aws:iam::{CELL_ACCOUNT}:role/role-{n:02}") for n in range(60)]
    fake.threats = [threat(f"f-{n:03}", "role-00", 9.5, account=CELL_ACCOUNT) for n in range(230)]
    fake.threats.append(threat("f-last", "role-59", 8.0, account=CELL_ACCOUNT))
    snapshot = snapshot_of(fake, *many)
    last = posture.views(snapshot, many[59])[posture.GUARDDUTY]
    assert (last.fact, last.truncated) == ("high", False)
    assert snapshot.guardduty.incomplete == frozenset({"role-00"})
    # The first list was cut: its 49 other roles were each listed alone. The second was read whole.
    sizes = [len(names) for names in names_asked(fake)]
    assert sizes == [50] * 4 + [1] * 49 + [10]
    assert posture.views(snapshot, many[1])[posture.GUARDDUTY].fact == posture.NONE


def test_role_names_are_asked_for_fifty_at_a_time():
    fake = services()
    many = [runtime(f"{OTHER_ARN}{n}", f"arn:aws:iam::{CELL_ACCOUNT}:role/role-{n:03}") for n in range(120)]
    fake.threats = [threat("f-last", "role-119", 8.0, account=CELL_ACCOUNT)]
    snapshot = snapshot_of(fake, *many)
    sizes = [len(a["FindingCriteria"]["Criterion"][ROLE_NAME]["Equals"]) for a in listed_by(fake, ROLE_NAME)]
    assert sizes == [50, 50, 20] and len(listed_by(fake, "type")) == 1
    assert posture.views(snapshot, many[119])[posture.GUARDDUTY].fact == "high"
    assert posture.views(snapshot, many[0])[posture.GUARDDUTY].fact == posture.NONE


def test_guardduty_says_that_one_region_was_read():
    """GuardDuty is a Regional service: a finding raised where credentials were used is in that Region's detector."""
    subject = runtime()
    view = posture.views(snapshot_of(services(), subject), subject)[posture.GUARDDUTY]
    assert (view.state, view.detail) == (ENABLED, posture.ONE_REGION)
    assert "Region" in posture.ONE_REGION and "account" not in posture.ONE_REGION
    # Twin: a source that is off says why it is off, and nothing of a Region that was read.
    fake = services()
    fake.detector = None
    off = posture.views(snapshot_of(fake, subject), subject)[posture.GUARDDUTY]
    assert (off.state, off.detail) == (NOT_ENABLED, reader.GUARDDUTY_OFF)


# --- Amazon GuardDuty: attack sequences ---------------------------------------------------------------------


def guardduty_view(fake: FakeCellServices, subject: Runtime, *others: Runtime) -> posture.SourceView:
    return posture.views(snapshot_of(fake, subject, *others), subject)[posture.GUARDDUTY]


def test_an_attack_sequence_fixture_has_the_shape_the_sdk_gives_a_finding():
    """The identities of a sequence are inside it, and it has no access key of its own."""
    finding_shape = model_of("guardduty").operation_model("GetFindings").output_shape.members["Findings"].member
    for fixture in (
        attack_sequence("seq-1", "travel-runtime-role", "claims-runtime-role", account=CELL_ACCOUNT),
        attack_sequence("seq-2", "travel-runtime-role", account=CELL_ACCOUNT, actors=False),
        threat("f-1", "travel-runtime-role", 8.0, account=CELL_ACCOUNT),
    ):
        assert not_in_the_sdk(fixture, finding_shape) == []
    sequence = attack_sequence("seq-1", "travel-runtime-role", account=CELL_ACCOUNT)
    assert sequence["Resource"] == {"ResourceType": "AttackSequence"}
    assert "AccessKeyDetails" in finding_shape.members["Resource"].members  # which a sequence does not carry
    # Twin: a field the SDK does not know is found by the same check.
    assert not_in_the_sdk({"Resource": {"NoSuchField": 1}}, finding_shape) == [".Resource.NoSuchField"]


def test_an_attack_sequence_about_the_runtimes_role_is_the_agents_and_is_critical():
    """The most severe findings GuardDuty has. Once they were listed by nothing and matched by nothing."""
    fake = services()
    fake.threats = [attack_sequence("seq-1", "travel-runtime-role", account=CELL_ACCOUNT)]
    subject = runtime()
    snapshot = snapshot_of(fake, subject)
    view = posture.views(snapshot, subject)[posture.GUARDDUTY]
    assert (view.state, view.fact, view.matched_on, view.truncated) == (ENABLED, "critical", posture.MATCH_ROLE, False)
    assert view.counts == {"critical": 1, "high": 0, "medium": 0, "low": 0}
    (item,) = view.items
    assert (item.id, item.type, item.severity) == ("seq-1", "AttackSequence:IAM/CompromisedCredentials", "critical")
    assert [r.code for r in risk.assess(risk.RiskFacts(threat_finding_severity=view.fact)).reasons] == [
        "THREAT_FINDING_CRITICAL"
    ]
    # It is the account's one finding, and it is this agent's: none is left that names no agent.
    assert (snapshot.guardduty.account_findings, len(snapshot.guardduty.of("travel-runtime-role"))) == (1, 1)
    # It was found by its type: the list by the role's name was asked too, and holds no such finding.
    assert len(listed_by(fake, "type")) == len(listed_by(fake, ROLE_NAME)) == 1


@pytest.mark.parametrize(
    "other",
    [
        {"roles": ("another-role",)},
        {"user_type": "IAMUser"},  # a user that carries the role's name
        {"archived": True},
        {"updated": NOW - dt.timedelta(days=31)},
        {"account": OTHER_ACCOUNT},  # a member account's finding in an administrator's detector
        {"actor_account": OTHER_ACCOUNT},  # a role of that name in another account acted in this one
        {"finding_type": "Backdoor:EC2/C&CActivity.B"},  # not a type that is listed, whatever it holds
    ],
    ids=["another role", "a user", "archived", "old", "a member account", "another account's role", "another type"],
)
def test_an_attack_sequence_that_does_not_name_the_runtimes_role_is_not_the_agents(other):
    values = {"roles": ("travel-runtime-role",), "account": CELL_ACCOUNT, **other}
    fake = services()
    fake.threats = [attack_sequence("seq-other", *values.pop("roles"), **values)]
    subject = runtime()
    view = guardduty_view(fake, subject)
    assert (view.state, view.fact, view.items) == (ENABLED, posture.NONE, ())
    assert risk.assess(risk.RiskFacts(threat_finding_severity=view.fact)).reasons == ()
    # Twin: the same account with the sequence about the Runtime's role.
    fake.threats = [attack_sequence("seq-mine", "travel-runtime-role", account=CELL_ACCOUNT)]
    assert guardduty_view(fake, subject).fact == "critical"


def test_a_sequence_names_its_actors_and_its_access_keys_only_when_it_lists_no_actor():
    subject = runtime()
    fake = services()
    # No actor is listed: the role is read from the access keys among the sequence's resources.
    fake.threats = [attack_sequence("seq-keys", "travel-runtime-role", account=CELL_ACCOUNT, actors=False)]
    assert guardduty_view(fake, subject).fact == "critical"
    # The same when the actors are processes, as in a sequence about a cluster: none of them is an identity.
    processes = attack_sequence("seq-processes", "travel-runtime-role", account=CELL_ACCOUNT, actors=False)
    processes["Service"]["Detection"]["Sequence"]["Actors"] = [{"Id": "actor-1", "Process": {"Name": "xmrig"}}]
    fake.threats = [processes]
    assert guardduty_view(fake, subject).fact == "critical"
    # An actor is listed, and it is another role: an access key of this role among the resources is
    # something the sequence touched, not the identity that acted.
    touched = attack_sequence("seq-touched", "another-role", account=CELL_ACCOUNT)
    touched["Service"]["Detection"]["Sequence"]["Resources"][0]["Data"]["AccessKey"]["UserName"] = "travel-runtime-role"
    fake.threats = [touched]
    assert guardduty_view(fake, subject).fact == posture.NONE
    # A resource of another account is not this account's role, also with no actor listed.
    foreign = attack_sequence("seq-foreign", "travel-runtime-role", account=CELL_ACCOUNT, actors=False)
    foreign["Service"]["Detection"]["Sequence"]["Resources"][0]["AccountId"] = OTHER_ACCOUNT
    fake.threats = [foreign]
    assert guardduty_view(fake, subject).fact == posture.NONE
    # A finding that names the role both ways is one finding of the role.
    both = attack_sequence("seq-both", "travel-runtime-role", account=CELL_ACCOUNT)
    both["Resource"]["AccessKeyDetails"] = {"UserName": "travel-runtime-role", "UserType": "AssumedRole"}
    fake.threats = [both]
    fake.calls.clear()
    view = guardduty_view(fake, subject)
    assert [item.id for item in view.items] == ["seq-both"] and view.counts["critical"] == 1
    assert fake.operations().count("guardduty.get_findings") == 1  # listed twice, fetched once


def test_one_sequence_that_names_two_roles_is_a_finding_of_each():
    fake = services()
    fake.threats = [attack_sequence("seq-two", "travel-runtime-role", "claims-runtime-role", account=CELL_ACCOUNT)]
    first, second, third = (
        runtime(),
        runtime(OTHER_ARN, OTHER_ROLE),
        runtime(OTHER_ARN + "x", ROLE.replace("travel", "quiet")),
    )
    snapshot = snapshot_of(fake, first, second, third)
    for subject in (first, second):
        assert [item.id for item in posture.views(snapshot, subject)[posture.GUARDDUTY].items] == ["seq-two"]
    assert posture.views(snapshot, third)[posture.GUARDDUTY].fact == posture.NONE
    # One finding in the account, listed under two roles.
    assert snapshot.guardduty.account_findings == 1
    assert sorted(snapshot.guardduty.findings) == ["claims-runtime-role", "travel-runtime-role"]


def test_the_attack_sequences_are_read_first_so_the_bound_never_leaves_them_out():
    fake = services()
    # 230 findings about one role fill the bound. The sequence is about another role.
    fake.threats = [threat(f"f-{n:03}", "busy-role", 8.5, account=CELL_ACCOUNT) for n in range(230)]
    fake.threats.append(attack_sequence("seq-quiet", "travel-runtime-role", account=CELL_ACCOUNT))
    busy, quiet = runtime(OTHER_ARN, f"arn:aws:iam::{CELL_ACCOUNT}:role/busy-role"), runtime()
    snapshot = snapshot_of(fake, busy, quiet)
    read = snapshot.guardduty
    assert len(read.of("busy-role")) == reader.GUARDDUTY_ROLE_SHARE and len(read.of("travel-runtime-role")) == 1
    quiet_view = posture.views(snapshot, quiet)[posture.GUARDDUTY]
    # Read, although the list by name was cut. And complete: this role was then listed on its own.
    assert (quiet_view.fact, quiet_view.truncated) == ("critical", False)
    # The sequences have a list of their own: the findings about one identity take no room from them.
    assert len(listed_by(fake, "type")) == 1 and listed_by(fake, "type")[0]["MaxResults"] == 50
    # Twin: more sequences than the bound. A sequence names its identities inside the finding, so
    # one that was not read can name any role: that much stays shared, and is said for each role.
    fake.threats = [attack_sequence(f"seq-{n:03}", "busy-role", account=CELL_ACCOUNT) for n in range(201)]
    fake.calls.clear()
    snapshot = snapshot_of(fake, busy, quiet)
    assert snapshot.guardduty.incomplete == frozenset({"busy-role", "travel-runtime-role"})
    assert len(listed_by(fake, "type")) == 4 and len(listed_by(fake, ROLE_NAME)) == 1  # the roles are still asked for
    quiet_view = posture.views(snapshot, quiet)[posture.GUARDDUTY]
    assert (quiet_view.fact, quiet_view.truncated, quiet_view.items) == (None, True, ())
    assert posture.views(snapshot, busy)[posture.GUARDDUTY].fact == "critical"


def test_guardduty_cannot_be_asked_by_what_is_inside_a_sequence():
    """Why the sequences are listed by type: no documented attribute of ``ListFindings`` reads an actor."""
    fake = services()
    fake.threats = [attack_sequence("seq-1", "travel-runtime-role", account=CELL_ACCOUNT)]
    request = {"DetectorId": fake.detector, "MaxResults": 50}
    by_actor = {"service.detection.sequence.actors.user.name": {"Equals": ["travel-runtime-role"]}}
    with pytest.raises(Exception, match="BadRequestException"):
        fake.list_findings(**request, FindingCriteria={"Criterion": by_actor})
    # Twins: by the role's name it is not found, by its type it is.
    by_name = {ROLE_NAME: {"Equals": ["travel-runtime-role"]}}
    assert fake.list_findings(**request, FindingCriteria={"Criterion": by_name})["FindingIds"] == []
    by_type = {"type": {"Equals": list(reader.ATTACK_SEQUENCE_TYPES)}}
    assert fake.list_findings(**request, FindingCriteria={"Criterion": by_type})["FindingIds"] == ["seq-1"]


# --- AWS Security Hub -------------------------------------------------------------------------------------


def hub_view(fake: FakeCellServices, subject: Runtime | None = None) -> posture.SourceView:
    subject = subject or runtime()
    return posture.views(snapshot_of(fake, subject), subject)[posture.SECURITY_HUB]


def test_a_failed_control_on_the_runtime_is_the_agents():
    fake = services()
    fake.controls = [control_finding("BedrockAgentCore.1", RUNTIME_ARN, "FAILED", severity="HIGH")]
    view = hub_view(fake)
    assert (view.state, view.fact, view.evaluated, view.matched_on) == (ENABLED, "high", 1, posture.MATCH_RUNTIME)
    assert view.counts == {"critical": 0, "high": 1, "medium": 0, "low": 0}
    (item,) = view.items
    assert (item.type, item.title, item.severity, item.status) == (
        "BedrockAgentCore.1",
        "BedrockAgentCore.1 should hold",
        "high",
        "FAILED",
    )
    assert [r.code for r in risk.assess(risk.RiskFacts(control_failure_severity="high")).reasons] == [
        "CONTROL_FAILED_HIGH"
    ]
    # A request names the Runtime by its ARN and asks for active findings only.
    (asked,) = [arguments for label, arguments in fake.calls if label == "securityhub.get_findings"]
    assert asked["Filters"] == {
        "RecordState": [{"Value": "ACTIVE", "Comparison": "EQUALS"}],
        "ResourceId": [{"Value": RUNTIME_ARN, "Comparison": "EQUALS"}],
    }


@pytest.mark.parametrize(
    ("finding", "evaluated"),
    [
        ({"status": "PASSED"}, 1),
        ({"workflow": "SUPPRESSED"}, 1),  # failed, and a person set it aside in the service
        ({"workflow": "RESOLVED"}, 1),
        ({"status": "WARNING"}, 1),
        ({"status": "NOT_AVAILABLE"}, 1),
    ],
    ids=["passed", "suppressed", "resolved", "warning", "not available"],
)
def test_a_control_that_does_not_fail_now_is_evaluated_and_raises_nothing(finding, evaluated):
    fake = services()
    fake.controls = [control_finding("BedrockAgentCore.1", RUNTIME_ARN, **{"status": "FAILED", **finding})]
    view = hub_view(fake)
    assert (view.state, view.fact, view.evaluated, view.items) == (ENABLED, posture.NONE, evaluated, ())
    assert view.counts == {"critical": 0, "high": 0, "medium": 0, "low": 0}


@pytest.mark.parametrize(
    "finding",
    [
        {"record_state": "ARCHIVED"},
        {"product": "config"},  # the result of an AWS Config rule, passed on as a finding
        {"product": "inspector"},
    ],
    ids=["archived", "of AWS Config", "of Amazon Inspector"],
)
def test_a_finding_that_is_not_an_active_control_finding_is_not_counted_at_all(finding):
    fake = services()
    fake.controls = [control_finding("BedrockAgentCore.1", RUNTIME_ARN, "FAILED", **finding)]
    view = hub_view(fake)
    # Nothing evaluated the Runtime: that is not the same as no failed control. No fact, no count.
    assert (view.state, view.detail, view.evaluated) == (ENABLED, posture.NO_CONTROL_EVALUATED, 0)
    assert view.fact is None and view.counts is None and view.items == ()


def test_a_runtime_that_no_control_has_evaluated_is_not_known_to_be_clear():
    view = hub_view(services())
    assert (view.state, view.detail, view.evaluated, view.fact, view.counts) == (
        ENABLED,
        posture.NO_CONTROL_EVALUATED,
        0,
        None,
        None,
    )
    # Twin: a finding on another Runtime changes nothing for this one.
    fake = services()
    fake.controls = [control_finding("BedrockAgentCore.1", OTHER_ARN, "FAILED")]
    assert hub_view(fake).fact is None
    assert hub_view(fake, runtime(OTHER_ARN, OTHER_ROLE)).fact == "high"


def test_security_hub_that_is_not_enabled_says_so():
    fake = services()
    fake.security_hub = False
    fake.controls = [control_finding("BedrockAgentCore.1", RUNTIME_ARN, "FAILED")]
    view = hub_view(fake)
    assert (view.state, view.detail, view.fact, view.counts) == (NOT_ENABLED, reader.SECURITY_HUB_OFF, None, None)
    # Twin: any other refusal is "not readable" with its code, never "not enabled".
    fake.security_hub = True
    fake.fail["securityhub.get_findings"] = client_error("AccessDeniedException")
    view = hub_view(fake)
    assert (view.state, view.detail) == (NOT_READABLE, "AccessDeniedException")


def test_the_most_severe_failed_control_decides_and_the_severities_map_to_two_rules():
    fake = services()
    fake.controls = [
        control_finding("BedrockAgentCore.1", RUNTIME_ARN, "FAILED", severity="MEDIUM"),
        control_finding("BedrockAgentCore.2", RUNTIME_ARN, "FAILED", severity="CRITICAL"),
        control_finding("BedrockAgentCore.3", RUNTIME_ARN, "FAILED", severity="LOW"),
        control_finding("BedrockAgentCore.4", RUNTIME_ARN, "PASSED"),
    ]
    view = hub_view(fake)
    assert (view.fact, view.evaluated) == ("critical", 4)
    assert view.counts == {"critical": 1, "high": 0, "medium": 1, "low": 1}
    for severity, code in (("critical", "CONTROL_FAILED_HIGH"), ("medium", "CONTROL_FAILED_MEDIUM")):
        assert [r.code for r in risk.assess(risk.RiskFacts(control_failure_severity=severity)).reasons] == [code]
    assert risk.assess(risk.RiskFacts(control_failure_severity="low")).reasons == ()


def test_one_control_counts_once_when_each_standard_has_a_finding_of_its_own():
    """Without consolidated control findings a control has one finding for each standard."""
    fake = services()
    fake.controls = [
        control_finding("BedrockAgentCore.1", RUNTIME_ARN, "FAILED"),
        control_finding("BedrockAgentCore.1", RUNTIME_ARN, "FAILED", standard="aws-foundational/v/1.0.0"),
        control_finding("BedrockAgentCore.1", RUNTIME_ARN, "FAILED", standard="aws-foundational/v/1.0.0"),
    ]
    view = hub_view(fake)
    assert (view.evaluated, len(view.items)) == (1, 1) and view.counts["high"] == 1


def test_runtime_arns_are_asked_for_twenty_at_a_time_and_a_cut_list_says_so():
    fake = services()
    many = [runtime(f"{OTHER_ARN}{n:02}", None) for n in range(45)]
    fake.controls = [control_finding("BedrockAgentCore.1", many[44].arn, "FAILED")]
    snapshot = snapshot_of(fake, *many)
    asked = [arguments for label, arguments in fake.calls if label == "securityhub.get_findings"]
    assert [len(a["Filters"]["ResourceId"]) for a in asked] == [20, 20, 5]
    assert posture.views(snapshot, many[44])[posture.SECURITY_HUB].fact == "high"
    # More findings than five pages of one request: the Runtimes of that request are marked.
    busy = runtime()
    fake.controls = [
        control_finding(f"Control.{n}", RUNTIME_ARN, "PASSED") for n in range(reader.SECURITY_HUB_PAGE * 5 + 1)
    ]
    snapshot = snapshot_of(fake, busy)
    view = posture.views(snapshot, busy)[posture.SECURITY_HUB]
    assert view.truncated and view.evaluated == 500
    assert view.fact is None  # more exist than were read: nothing read is not "nothing fails"
    # Twin: one finding fewer and the same Runtime is known to be clear.
    fake.controls = fake.controls[:-1]
    view = posture.views(snapshot_of(fake, busy), busy)[posture.SECURITY_HUB]
    assert (view.truncated, view.fact) == (False, posture.NONE)


def test_the_findings_on_one_runtime_never_leave_another_runtimes_unread():
    """TS-4. Twenty Runtimes are one request, read to five pages. One of them holds more than that alone."""
    fake = services()
    busy, mine = runtime(OTHER_ARN, None), runtime()
    pages = reader.SECURITY_HUB_PAGE * reader.MAX_SECURITY_HUB_PAGES
    fake.controls = [control_finding(f"Control.{n}", OTHER_ARN, "PASSED") for n in range(pages + 1)]
    fake.controls.append(control_finding("BedrockAgentCore.1", RUNTIME_ARN, "FAILED"))  # the last that is listed
    snapshot = snapshot_of(fake, busy, mine)
    view = posture.views(snapshot, mine)[posture.SECURITY_HUB]
    assert (view.fact, view.truncated, view.evaluated, [item.type for item in view.items]) == (
        "high",
        False,
        1,
        ["BedrockAgentCore.1"],
    )
    assert snapshot.security_hub.incomplete == frozenset({OTHER_ARN})  # the one that holds more than is read
    assert posture.views(snapshot, busy)[posture.SECURITY_HUB].evaluated == pages  # counted once, not twice
    # How it was asked: both together, five pages; then each on its own.
    asked = [
        [f["Value"] for f in arguments["Filters"]["ResourceId"]]
        for label, arguments in fake.calls
        if label == "securityhub.get_findings"
    ]
    together = sorted([OTHER_ARN, RUNTIME_ARN])
    assert asked[:5] == [together] * 5 and sorted(map(tuple, asked[5:])) == sorted(
        [(OTHER_ARN,)] * 5 + [(RUNTIME_ARN,)]
    )
    # What this Runtime is shown is what it is shown when the other holds nothing.
    alone = services()
    alone.controls = [control_finding("BedrockAgentCore.1", RUNTIME_ARN, "FAILED")]
    assert posture.views(snapshot_of(alone, busy, mine), mine)[posture.SECURITY_HUB] == view
    # A Runtime no control looked at is still said so, and not as one whose findings were cut.
    fake.controls.pop()
    unseen = posture.views(snapshot_of(fake, busy, mine), mine)[posture.SECURITY_HUB]
    assert (unseen.evaluated, unseen.truncated, unseen.detail) == (0, False, posture.NO_CONTROL_EVALUATED)


def test_with_no_runtime_one_request_still_says_whether_security_hub_is_on():
    fake = services()
    assert snapshot_of(fake).security_hub.state == ENABLED
    (asked,) = [arguments for label, arguments in fake.calls if label == "securityhub.get_findings"]
    assert asked == {"Filters": {"RecordState": [{"Value": "ACTIVE", "Comparison": "EQUALS"}]}, "MaxResults": 1}
    fake.security_hub = False
    assert snapshot_of(fake).security_hub.state == NOT_ENABLED


# --- Amazon Inspector -------------------------------------------------------------------------------------


def covered(repository: str = "travel", tags: tuple[str, ...] = ("v7",), digest: str = DIGEST, **more: Any) -> dict:
    return {"repository": repository, "tags": list(tags), "digest": digest, **more}


def vulnerability(finding_id: str, severity: str, repository: str = "travel", **where: Any) -> dict[str, Any]:
    return {"id": finding_id, "severity": severity, "repository": repository, **where}


def image_view(fake: FakeCellServices, subject: Runtime) -> posture.SourceView:
    return posture.views(snapshot_of(fake, subject), subject)[posture.INSPECTOR]


@pytest.mark.parametrize(
    ("uri", "where"),
    [(f"{REGISTRY}/travel:v7", {"tag": "v7"}), (f"{REGISTRY}/travel@{DIGEST}", {"digest": DIGEST})],
    ids=["by tag", "by digest"],
)
def test_an_active_critical_vulnerability_of_the_runtimes_image_is_the_agents(uri, where):
    fake = services()
    fake.coverage = [covered()]
    fake.vulnerabilities = [
        vulnerability("CVE-2026-0001", "CRITICAL", **where),
        vulnerability("CVE-2026-0002", "HIGH", **where),
        vulnerability("CVE-2026-0003", "MEDIUM", **where),  # below what is asked for
        vulnerability("CVE-2026-0004", "CRITICAL", status="SUPPRESSED", **where),
        vulnerability("CVE-2026-0005", "CRITICAL", repository="another", **where),
    ]
    view = image_view(fake, container(uri))
    assert (view.state, view.fact, view.matched_on) == (ENABLED, "critical", posture.MATCH_IMAGE)
    assert view.counts == {"critical": 1, "high": 1}
    assert [(item.id, item.severity, item.status) for item in view.items] == [
        ("CVE-2026-0001", "critical", "ACTIVE"),
        ("CVE-2026-0002", "high", "ACTIVE"),
    ]
    # A vulnerability is rated one level below its own severity.
    assert [r.severity for r in risk.assess(risk.RiskFacts(image_vulnerability_severity="critical")).reasons] == [
        "high"
    ]
    (asked,) = [arguments for label, arguments in fake.calls if label == "inspector2.list_findings"]
    criteria = asked["filterCriteria"]
    assert criteria["findingStatus"] == [{"comparison": "EQUALS", "value": "ACTIVE"}]
    assert [f["value"] for f in criteria["severity"]] == ["CRITICAL", "HIGH"]
    assert ("ecrImageHash" in criteria, "ecrImageTags" in criteria) == ("digest" in where, "tag" in where)


def test_an_image_with_no_vulnerability_of_those_severities_is_clear():
    fake = services()
    fake.coverage = [covered()]
    fake.vulnerabilities = [vulnerability("CVE-2026-0003", "MEDIUM", tag="v7")]
    view = image_view(fake, container(f"{REGISTRY}/travel:v7"))
    assert (view.state, view.fact, view.counts, view.items) == (ENABLED, posture.NONE, {"critical": 0, "high": 0}, ())


def test_a_runtime_that_is_deployed_from_code_has_no_image_to_scan():
    fake = services()
    view = image_view(fake, runtime())
    assert (view.state, view.detail, view.fact) == (NOT_APPLICABLE, posture.CODE_ARTIFACT, None)
    assert not [label for label in fake.operations() if label in ("list_coverage", "inspector2.list_findings")]
    # A Runtime whose configuration was not read: not known, which is not "does not apply".
    unknown = image_view(fake, runtime(artifact_kind=None))
    assert (unknown.state, unknown.detail) == (NOT_READABLE, posture.ARTIFACT_NOT_KNOWN)


@pytest.mark.parametrize(
    "uri",
    [
        f"{OTHER_ACCOUNT}.dkr.ecr.{REGION}.amazonaws.com/travel:v7",
        f"{CELL_ACCOUNT}.dkr.ecr.us-east-1.amazonaws.com/travel:v7",
        "public.ecr.aws/vendor/agent:1",
    ],
    ids=["another account", "another Region", "a public registry"],
)
def test_an_image_in_a_registry_the_portal_has_no_reader_in_is_not_read(uri):
    fake = services()
    fake.coverage = [covered()]
    fake.vulnerabilities = [vulnerability("CVE-2026-0001", "CRITICAL", tag="v7")]
    view = image_view(fake, container(uri))
    assert (view.state, view.detail, view.fact) == (NOT_READABLE, posture.IMAGE_ELSEWHERE, None)
    assert "list_coverage" not in fake.operations()
    # Twin: the same image in the cell's own registry is read.
    assert image_view(fake, container(f"{REGISTRY}/travel:v7")).fact == "critical"


def test_an_image_that_inspector_does_not_cover_is_not_enabled_and_not_clear():
    fake = services()
    fake.vulnerabilities = [vulnerability("CVE-2026-0001", "CRITICAL", tag="v7")]  # stale: nothing covers the image
    view = image_view(fake, container(f"{REGISTRY}/travel:v7"))
    assert (view.state, view.detail, view.fact, view.counts) == (NOT_ENABLED, posture.IMAGE_NOT_COVERED, None, None)
    assert "inspector2.list_findings" not in fake.operations()
    # Another tag of the same repository is covered: that is not this image.
    fake.coverage = [covered(tags=("v6",), digest="sha256:" + "cd" * 32)]
    assert image_view(fake, container(f"{REGISTRY}/travel:v7")).state == NOT_ENABLED
    assert image_view(fake, container(f"{REGISTRY}/travel@{DIGEST}")).state == NOT_ENABLED
    # An image that is listed and not scanned any more says why.
    fake.coverage = [covered(status="INACTIVE", reason="SCAN_ELIGIBILITY_EXPIRED")]
    stale = image_view(fake, container(f"{REGISTRY}/travel:v7"))
    assert (stale.state, stale.fact) == (NOT_ENABLED, None) and "SCAN_ELIGIBILITY_EXPIRED" in (stale.detail or "")


def test_an_image_of_another_account_with_the_same_name_is_not_this_runtimes_image():
    """The delegated administrator of an organization also lists what its member accounts hold."""
    fake = services()
    member = {"account": OTHER_ACCOUNT}
    fake.coverage = [covered(**member)]
    fake.vulnerabilities = [vulnerability("CVE-2026-0001", "CRITICAL", tag="v7", **member)]
    subject = container(f"{REGISTRY}/travel:v7")
    view = image_view(fake, subject)
    # The cell's own image is not covered, and the member's critical finding is not this agent's.
    assert (view.state, view.detail, view.fact, view.counts) == (NOT_ENABLED, posture.IMAGE_NOT_COVERED, None, None)
    assert "inspector2.list_findings" not in fake.operations()
    (asked,) = [arguments for label, arguments in fake.calls if label == "list_coverage"]
    assert asked["filterCriteria"]["accountId"] == [{"comparison": "EQUALS", "value": CELL_ACCOUNT}]
    # Twin: the cell's own image is covered and has a high finding. The member's critical one stays out.
    fake.coverage.append(covered())
    fake.vulnerabilities.append(vulnerability("CVE-2026-0002", "HIGH", tag="v7"))
    view = image_view(fake, subject)
    assert (view.state, view.fact, view.counts) == (ENABLED, "high", {"critical": 0, "high": 1})
    assert [item.id for item in view.items] == ["CVE-2026-0002"]
    (found,) = [arguments for label, arguments in fake.calls if label == "inspector2.list_findings"]
    assert found["filterCriteria"]["awsAccountId"] == [{"comparison": "EQUALS", "value": CELL_ACCOUNT}]
    # The same by digest: what the member account covers under that digest is not the cell's.
    fake.coverage = [covered(**member)]
    assert image_view(fake, container(f"{REGISTRY}/travel@{DIGEST}")).state == NOT_ENABLED


def test_more_findings_than_one_page_are_said_and_a_critical_one_is_never_missed():
    fake = services()
    fake.coverage = [covered()]
    # 100 high findings come first, whatever order was asked for; a critical one is behind them.
    fake.vulnerabilities = [vulnerability(f"CVE-2026-{n:04}", "HIGH", tag="v7") for n in range(100)]
    fake.vulnerabilities.append(vulnerability("CVE-2026-9999", "CRITICAL", tag="v7"))
    view = image_view(fake, container(f"{REGISTRY}/travel:v7"))
    assert (view.fact, view.truncated) == ("critical", True)
    assert [label for label in fake.operations() if label == "inspector2.list_findings"] == [
        "inspector2.list_findings"
    ] * 2
    # Twin: no critical one behind them, and the image is rated by what is there.
    fake.vulnerabilities.pop()
    fake.vulnerabilities.append(vulnerability("CVE-2026-9998", "HIGH", tag="v7"))
    view = image_view(fake, container(f"{REGISTRY}/travel:v7"))
    assert (view.fact, view.truncated) == ("high", True)


def test_a_repository_with_more_images_than_are_listed_leaves_a_digest_unknown():
    fake = services()
    fake.coverage = [covered(digest=f"sha256:{n:064x}") for n in range(reader.MAX_COVERAGE_PAGES * 200 + 5)]
    view = image_view(fake, container(f"{REGISTRY}/travel@{DIGEST}"))
    assert (view.state, view.detail, view.fact) == (NOT_READABLE, reader.COVERAGE_CUT, None)
    # Twin: the image is among what was listed.
    fake.coverage[3] = covered()
    assert image_view(fake, container(f"{REGISTRY}/travel@{DIGEST}")).state == ENABLED


def test_at_most_twenty_images_are_read_in_one_pass_and_one_image_is_read_once():
    fake = services()
    runtimes = [container(f"{REGISTRY}/agent-{n:02}:v1", arn=f"{OTHER_ARN}{n:02}") for n in range(25)]
    runtimes.append(container(f"{REGISTRY}/agent-00:v1", arn=f"{OTHER_ARN}twin"))  # the same image again
    fake.coverage = [covered(repository=f"agent-{n:02}", tags=("v1",)) for n in range(25)]
    snapshot = snapshot_of(fake, *runtimes)
    assert len(snapshot.inspector) == reader.MAX_IMAGES == 20
    assert fake.operations().count("list_coverage") == 20
    assert posture.views(snapshot, runtimes[0])[posture.INSPECTOR].state == ENABLED
    assert posture.views(snapshot, runtimes[25])[posture.INSPECTOR].state == ENABLED
    beyond = posture.views(snapshot, runtimes[24])[posture.INSPECTOR]
    assert (beyond.state, beyond.detail, beyond.fact) == (NOT_READABLE, posture.IMAGE_NOT_READ, None)


def test_the_images_of_one_tenant_never_decide_whether_another_tenants_image_is_read():
    """TS-4. The bound on images is of one tenant's Runtimes. Once it was of the account."""
    fake = services()
    # Twenty-five images of one tenant, whose keys all sort before the image of the other tenant.
    theirs = [
        container(f"{REGISTRY}/agent-{n:02}:v1", arn=f"{OTHER_ARN}{n:02}", tags={"tenant-id": "hub9"})
        for n in range(25)
    ]
    mine = container(f"{REGISTRY}/ws1/alpha:1.0", tags={"tenant-id": "ws1"})
    fake.coverage = [covered(repository=f"agent-{n:02}", tags=("v1",)) for n in range(25)]
    fake.coverage.append(covered(repository="ws1/alpha", tags=("1.0",)))
    fake.vulnerabilities = [vulnerability("CVE-2026-0001", "CRITICAL", repository="ws1/alpha", tag="1.0")]

    def tenant(subject: Runtime) -> str | None:
        return subject.tags.get("tenant-id")

    shared = reader.read(lambda service: fake, CELL_ACCOUNT, [*theirs, mine], NOW, tenant)
    view = posture.views(shared, mine)[posture.INSPECTOR]
    assert (view.state, view.fact, view.counts) == (ENABLED, "critical", {"critical": 1, "high": 0})
    # Their bound is their own: twenty of their images are read, and the others say so.
    assert len(shared.inspector) == reader.MAX_IMAGES + 1
    beyond = posture.views(shared, theirs[24])[posture.INSPECTOR]
    assert (beyond.state, beyond.detail) == (NOT_READABLE, posture.IMAGE_NOT_READ)
    assert "account" not in posture.IMAGE_NOT_READ  # the sentence says nothing about what else runs there
    # What this tenant's agent is shown is what it is shown when the other tenant runs no image at all.
    alone = reader.read(lambda service: fake, CELL_ACCOUNT, [mine], NOW, tenant)
    assert posture.views(alone, mine)[posture.INSPECTOR] == view
    # Twin: without a tenant to tell them apart they are one group, and this image is the 26th.
    together = reader.read(lambda service: fake, CELL_ACCOUNT, [*theirs, mine], NOW)
    assert posture.views(together, mine)[posture.INSPECTOR].state == NOT_READABLE
    # Runtimes whose tenant nothing says are a group of their own, and an image two groups run is read once.
    untagged = container(f"{REGISTRY}/ws1/alpha:1.0", arn=f"{OTHER_ARN}untagged")
    fake.calls.clear()
    mixed = reader.read(lambda service: fake, CELL_ACCOUNT, [mine, untagged], NOW, tenant)
    assert list(mixed.inspector) == ["ws1/alpha:1.0"] and fake.operations().count("list_coverage") == 1
    assert reader.images_to_read([]) == [] and reader.NO_GROUP is None


def test_an_inspector_read_that_fails_is_not_readable_for_that_image():
    fake = services()
    fake.fail["list_coverage"] = client_error("ThrottlingException")
    view = image_view(fake, container(f"{REGISTRY}/travel:v7"))
    assert (view.state, view.detail, view.fact) == (NOT_READABLE, "ThrottlingException", None)


# --- IAM Access Analyzer ----------------------------------------------------------------------------------


def analyzer(kind: str, status: str = "ACTIVE", name: str = "portal-analyzer") -> dict[str, Any]:
    return {
        "arn": f"arn:aws:access-analyzer:{REGION}:{CELL_ACCOUNT}:analyzer/{name}",
        "name": name,
        "type": kind,
        "status": status,
    }


def access_finding(resource: str, status: str = "ACTIVE", kind: str = "ExternalAccess") -> dict[str, Any]:
    return {"id": f"aa-{len(resource)}", "resource": resource, "resourceType": "AWS::IAM::Role", "status": status} | {
        "findingType": kind
    }


def analyzer_view(fake: FakeCellServices, subject: Runtime | None = None) -> posture.SourceView:
    subject = subject or runtime()
    return posture.views(snapshot_of(fake, subject), subject)[posture.ACCESS_ANALYZER]


def test_an_external_access_finding_on_the_runtimes_role_is_the_agents():
    fake = services()
    fake.analyzers = [analyzer("ACCOUNT")]
    fake.access_findings = [access_finding(ROLE)]
    view = analyzer_view(fake)
    assert (view.state, view.fact, view.matched_on) == (ENABLED, True, posture.MATCH_ROLE)
    assert view.counts == {"external_access": 1} and view.detail == posture.TRUST_ACCOUNT
    (item,) = view.items
    assert (item.type, item.status, item.severity) == ("ExternalAccess", "ACTIVE", None)
    assert [r.code for r in risk.assess(risk.RiskFacts(role_external_access=True)).reasons] == ["ROLE_EXTERNAL_ACCESS"]
    (asked,) = [arguments for label, arguments in fake.calls if label == "list_findings_v2"]
    assert asked["analyzerArn"] == fake.analyzers[0]["arn"]


@pytest.mark.parametrize(
    "findings",
    [
        [],
        [access_finding(OTHER_ROLE)],
        [access_finding(ROLE, status="ARCHIVED")],
        [access_finding(ROLE, status="RESOLVED")],
        [access_finding(ROLE, kind="UnusedIAMRole")],
    ],
    ids=["none", "on another role", "archived", "resolved", "of another kind"],
)
def test_a_role_with_no_active_external_access_finding_is_clear(findings):
    fake = services()
    fake.analyzers = [analyzer("ACCOUNT")]
    fake.access_findings = findings
    view = analyzer_view(fake)
    assert (view.state, view.fact, view.counts, view.items) == (ENABLED, False, {"external_access": 0}, ())
    assert risk.assess(risk.RiskFacts(role_external_access=False)).reasons == ()


@pytest.mark.parametrize(
    "analyzers",
    [
        [],
        [analyzer("ACCOUNT_UNUSED_ACCESS")],
        [analyzer("ORGANIZATION_INTERNAL_ACCESS")],
        [analyzer("ACCOUNT", status="DISABLED")],
        [analyzer("ACCOUNT", status="CREATING")],
    ],
    ids=["none", "unused access only", "internal access only", "disabled", "being created"],
)
def test_without_an_active_external_access_analyzer_the_source_is_not_enabled(analyzers):
    fake = services()
    fake.analyzers = analyzers
    fake.access_findings = [access_finding(ROLE)]
    view = analyzer_view(fake)
    assert (view.state, view.detail, view.fact, view.counts) == (NOT_ENABLED, reader.NO_ANALYZER, None, None)
    assert "list_findings_v2" not in fake.operations()


def test_the_analyzer_of_the_account_is_preferred_and_its_zone_of_trust_is_said():
    fake = services()
    fake.analyzers = [analyzer("ORGANIZATION", name="org"), analyzer("ACCOUNT", name="account")]
    assert analyzer_view(fake).detail == posture.TRUST_ACCOUNT
    assert [a["analyzerArn"] for label, a in fake.calls if label == "list_findings_v2"] == [fake.analyzers[1]["arn"]]
    fake.analyzers = fake.analyzers[:1]
    assert analyzer_view(fake).detail == posture.TRUST_ORGANIZATION


def test_more_findings_about_other_roles_than_are_listed_leave_no_role_unknown():
    """TS-4. The analyzer's list is of every role of the account. A role is then asked for by its ARN."""
    fake = services()
    fake.analyzers = [analyzer("ACCOUNT")]
    pages = reader.MAX_ANALYZER_PAGES * reader.ANALYZER_PAGE
    others = [access_finding(f"{OTHER_ROLE}-{n}") for n in range(pages + 1)]
    fake.access_findings = [*others, access_finding(ROLE)]  # the finding about this role is the last that is listed
    view = analyzer_view(fake)
    assert (view.state, view.fact, view.truncated, view.counts) == (ENABLED, True, False, {"external_access": 1})
    asked = [arguments["filter"].get("resource") for label, arguments in fake.calls if label == "list_findings_v2"]
    assert asked == [None] * reader.MAX_ANALYZER_PAGES + [{"eq": [ROLE]}]
    # What the role is shown is what it is shown in an account that holds no finding about another role.
    alone = services()
    alone.analyzers, alone.access_findings = [analyzer("ACCOUNT")], [access_finding(ROLE)]
    assert analyzer_view(alone) == view
    # A role with no finding is known to be clear, whatever the account holds about other roles.
    fake.access_findings = others
    clear = analyzer_view(fake)
    assert (clear.fact, clear.truncated, clear.items) == (False, False, ())
    # Twin: one finding fewer, everything was listed at once, and nothing is asked by resource.
    fake.access_findings = others[:-1]
    fake.calls.clear()
    view = analyzer_view(fake)
    assert (view.fact, view.truncated) == (False, False)
    assert fake.operations().count("list_findings_v2") == reader.MAX_ANALYZER_PAGES


def test_many_roles_are_asked_for_twenty_arns_to_a_request_and_one_by_one_where_that_is_cut():
    fake = services()
    fake.analyzers = [analyzer("ACCOUNT")]
    pages = reader.MAX_ANALYZER_PAGES * reader.ANALYZER_PAGE
    roles = [f"arn:aws:iam::{CELL_ACCOUNT}:role/role-{n:02}" for n in range(45)]
    many = [runtime(f"{OTHER_ARN}{n:02}", role) for n, role in enumerate(roles)]
    # Enough findings about roles nobody asked for to cut the first list, and one about the last role.
    fake.access_findings = [access_finding(f"{OTHER_ROLE}-{n}") for n in range(pages + 1)]
    fake.access_findings.append({**access_finding(roles[44]), "id": "aa-last"})
    snapshot = snapshot_of(fake, *many)
    assert snapshot.access_analyzer.incomplete == frozenset()
    assert posture.views(snapshot, many[44])[posture.ACCESS_ANALYZER].fact is True
    assert posture.views(snapshot, many[0])[posture.ACCESS_ANALYZER].fact is False
    by_resource = [
        arguments["filter"]["resource"]["eq"]
        for label, arguments in fake.calls
        if label == "list_findings_v2" and "resource" in arguments["filter"]
    ]
    assert [len(resources) for resources in by_resource] == [20, 20, 5] and reader.ROLE_ARNS_PER_REQUEST == 20
    # One role alone holds more than is read: that role says so, and the nineteen asked for with it do not.
    fake.access_findings += [{**access_finding(roles[3]), "id": f"aa-busy-{n}"} for n in range(pages + 1)]
    fake.calls.clear()
    snapshot = snapshot_of(fake, *many)
    assert snapshot.access_analyzer.incomplete == frozenset({roles[3]})
    busy = posture.views(snapshot, many[3])[posture.ACCESS_ANALYZER]
    assert (busy.fact, busy.truncated, busy.counts) == (True, True, {"external_access": pages})
    beside = posture.views(snapshot, many[4])[posture.ACCESS_ANALYZER]
    assert (beside.fact, beside.truncated) == (False, False)


def test_an_analyzer_that_cannot_be_asked_by_resource_leaves_what_the_first_list_held():
    """If the service refuses the filter, the answer is what it was before there was a second question."""
    fake = services()
    fake.analyzers = [analyzer("ACCOUNT")]
    fake.refuses_resource = True
    pages = reader.MAX_ANALYZER_PAGES * reader.ANALYZER_PAGE
    fake.access_findings = [access_finding(f"{OTHER_ROLE}-{n}") for n in range(pages + 1)]
    view = analyzer_view(fake)
    assert (view.state, view.fact, view.truncated) == (ENABLED, None, True)  # not known, and not a failed source
    # A role that is among what was listed is still a finding.
    fake.access_findings[0] = access_finding(ROLE)
    assert analyzer_view(fake).fact is True
    # Twin: the same account with an analyzer that answers.
    fake.refuses_resource = False
    assert (analyzer_view(fake).fact, analyzer_view(fake).truncated) == (True, False)


# --- AWS Config ---------------------------------------------------------------------------------------------


def test_aws_config_is_shown_and_raises_no_reason():
    fake = services()
    off = posture.views(snapshot_of(fake, runtime()), runtime())[posture.CONFIG]
    assert (off.state, off.detail, off.fact) == (NOT_ENABLED, reader.CONFIG_OFF, None)
    fake.recording = True
    subject = runtime()
    snapshot = snapshot_of(fake, subject)
    on = posture.views(snapshot, subject)[posture.CONFIG]
    assert (on.state, on.detail, on.counts, on.fact) == (ENABLED, None, None, None)
    # The results of its rules for one Runtime are read when its tab is opened.
    fake.rule_results[subject.runtime_id] = [
        rule_result("bedrockagentcore-runtime-private-network-required", "NON_COMPLIANT"),
        rule_result("a-custom-rule", "COMPLIANT"),
    ]
    results = reader.rule_results(fake, subject.runtime_id)
    view = posture.views(snapshot, subject, results)[posture.CONFIG]
    assert (view.state, view.counts, view.evaluated, view.fact) == (ENABLED, {"non_compliant": 1}, 2, None)
    assert [(item.id, item.type, item.status, item.severity) for item in view.items] == [
        ("bedrockagentcore-runtime-private-network-required", "AWS Config rule", "NON_COMPLIANT", None),
        ("a-custom-rule", "AWS Config rule", "COMPLIANT", None),
    ]
    # Whatever its rules say, AWS Config gives the risk rules nothing.
    assert posture.facts(posture.views(snapshot, subject, results)) == posture.facts(posture.views(snapshot, subject))
    (asked,) = [arguments for label, arguments in fake.calls if label == "get_compliance_details_by_resource"]
    assert asked == {"ResourceType": "AWS::BedrockAgentCore::Runtime", "ResourceId": subject.runtime_id}


def rule_result(name: str, compliance: str) -> dict[str, Any]:
    return {
        "EvaluationResultIdentifier": {"EvaluationResultQualifier": {"ConfigRuleName": name}},
        "ComplianceType": compliance,
        "ResultRecordedTime": dt.datetime(2026, 6, 1, 10, 0, tzinfo=dt.UTC),
    }


def test_a_runtime_that_no_rule_evaluated_and_results_that_cannot_be_read():
    fake = services()
    fake.recording = True
    subject = runtime()
    snapshot = snapshot_of(fake, subject)
    empty = posture.views(snapshot, subject, reader.rule_results(fake, subject.runtime_id))[posture.CONFIG]
    assert (empty.state, empty.detail, empty.counts) == (ENABLED, posture.NO_RULE_EVALUATED, None)
    fake.fail["get_compliance_details_by_resource"] = client_error("AccessDeniedException")
    unread = posture.views(snapshot, subject, reader.rule_results(fake, subject.runtime_id))[posture.CONFIG]
    assert (unread.state, unread.detail, unread.counts) == (NOT_READABLE, "AccessDeniedException", None)


# --- the snapshot of one account ----------------------------------------------------------------------------


def test_one_source_that_cannot_be_read_never_hides_the_others():
    fake = services()
    fake.threats = [threat("f-1", "travel-runtime-role", 8.0, account=CELL_ACCOUNT)]
    fake.controls = [control_finding("BedrockAgentCore.1", RUNTIME_ARN, "FAILED")]
    fake.analyzers = [analyzer("ACCOUNT")]
    fake.recording = True
    subject = runtime()
    whole = posture.states(posture.views(snapshot_of(fake, subject), subject))
    assert whole == {
        "guardduty": ENABLED,
        "security_hub": ENABLED,
        "inspector": NOT_APPLICABLE,
        "access_analyzer": ENABLED,
        "config": ENABLED,
    }
    failures = {
        "guardduty": "list_detectors",
        "security_hub": "securityhub.get_findings",
        "access_analyzer": "list_analyzers",
        "config": "describe_configuration_recorder_status",
    }
    for source, operation in failures.items():
        fake.fail = {operation: client_error("AccessDeniedException")}
        snapshot = snapshot_of(fake, subject)
        states = posture.states(posture.views(snapshot, subject))
        assert states == {**whole, source: NOT_READABLE}, source
        assert not posture.fully_read(snapshot)
    fake.fail = {}
    assert posture.fully_read(snapshot_of(fake, subject))


def test_a_service_whose_client_cannot_be_made_is_not_readable_and_the_read_never_raises():
    def client_of(service: str) -> Any:
        raise client_error("AccessDenied", "AssumeRole")

    snapshot = reader.read(client_of, CELL_ACCOUNT, [container(f"{REGISTRY}/travel:v7")], NOW)
    views = posture.views(snapshot, container(f"{REGISTRY}/travel:v7"))
    assert posture.states(views) == dict.fromkeys(posture.SOURCES, NOT_READABLE)
    assert {view.detail for view in views.values()} == {"AccessDenied"}
    assert snapshot.granted and snapshot.read_at is not None and posture.facts(views) == posture.PostureFacts()


def test_every_request_is_one_the_pinned_sdk_accepts():
    fake = services()
    fake.threats = [threat("f-1", "travel-runtime-role", 8.0, account=CELL_ACCOUNT)]
    fake.controls = [control_finding("BedrockAgentCore.1", RUNTIME_ARN, "FAILED")]
    fake.coverage = [covered()]
    fake.vulnerabilities = [vulnerability(f"CVE-2026-{n:04}", "HIGH", tag="v7") for n in range(101)]
    fake.analyzers = [analyzer("ACCOUNT")]
    fake.access_findings = [access_finding(ROLE)]
    fake.recording = True
    subjects = [container(f"{REGISTRY}/travel:v7"), container(f"{REGISTRY}/travel@{DIGEST}", arn=OTHER_ARN)]
    snapshot_of(fake, *subjects)
    reader.rule_results(fake, subjects[0].runtime_id)
    assert set(fake.operations()) == set(OPERATIONS)  # every operation the reads can make was made
    assert accepted_by_the_sdk(fake.calls, OPERATIONS) == len(fake.calls) >= 12
    # The requests that are made only where a shared list was cut: a role listed on its own, a
    # Runtime asked for on its own, and the roles asked for by their ARNs.
    fake.calls.clear()
    fake.threats += [threat(f"b-{n:03}", "busy-role", 9.5, account=CELL_ACCOUNT) for n in range(230)]
    fake.controls += [control_finding(f"Control.{n}", OTHER_ARN, "PASSED") for n in range(501)]
    fake.access_findings += [access_finding(f"{OTHER_ROLE}-{n}") for n in range(1001)]
    snapshot_of(fake, *subjects, runtime(f"{OTHER_ARN}3", BUSY_ROLE))
    assert ["travel-runtime-role"] in names_asked(fake)
    assert [RUNTIME_ARN] in [
        [f["Value"] for f in a["Filters"]["ResourceId"]]
        for label, a in fake.calls
        if label == "securityhub.get_findings"
    ]
    assert any("resource" in a["filter"] for label, a in fake.calls if label == "list_findings_v2")
    assert accepted_by_the_sdk(fake.calls, OPERATIONS) == len(fake.calls)


def test_the_requests_of_a_typical_account_are_few():
    """Runtimes deployed from code, every service on: the bound the inventory load pays for a cold snapshot."""
    fake = services()
    fake.analyzers = [analyzer("ACCOUNT")]
    fake.recording = True
    snapshot_of(fake, runtime(), runtime(OTHER_ARN, OTHER_ROLE))
    assert sorted(fake.operations()) == sorted(
        [
            "list_detectors",
            "get_detector",
            "guardduty.list_findings",
            "guardduty.list_findings",
            "get_findings_statistics",
            "securityhub.get_findings",
            "list_analyzers",
            "list_findings_v2",
            "describe_configuration_recorder_status",
        ]
    )


# --- the state of an account, for the fleet ---------------------------------------------------------------


def test_the_states_of_an_account_and_how_inspector_is_said_for_it():
    fake = services()
    fake.security_hub = False
    fake.coverage = [covered()]
    code, image, uncovered = runtime(), container(f"{REGISTRY}/travel:v7"), container(f"{REGISTRY}/other:v1")
    elsewhere = container("public.ecr.aws/vendor/agent:1")
    snapshot = snapshot_of(fake, code, image, uncovered, elsewhere)

    def inspector(*runtimes: Runtime) -> str:
        return posture.account_states(snapshot, runtimes)[posture.INSPECTOR]

    assert posture.account_states(snapshot, [code]) == {
        "guardduty": ENABLED,
        "security_hub": NOT_ENABLED,
        "inspector": NOT_APPLICABLE,
        "access_analyzer": NOT_ENABLED,
        "config": NOT_ENABLED,
    }
    assert inspector() == NOT_APPLICABLE  # no Runtime at all: nothing for it to scan
    assert inspector(code, image, uncovered, elsewhere) == ENABLED
    assert inspector(code, uncovered, elsewhere) == NOT_ENABLED
    assert inspector(code, elsewhere) == NOT_READABLE
    # An account that granted nothing, or could not be read, says so for every source.
    assert set(posture.account_states(posture.NOT_GRANTED_SNAPSHOT, [image]).values()) == {NOT_GRANTED}
    assert set(posture.account_states(posture.unreadable("AccessDenied"), [image]).values()) == {NOT_READABLE}


def test_why_a_source_of_an_account_is_off_or_could_not_be_read():
    """What a row of the fleet's posture sources says beside each state."""
    fake = services()
    fake.security_hub = False
    fake.fail["list_analyzers"] = client_error("AccessDeniedException")
    snapshot = snapshot_of(fake, runtime(), container(f"{REGISTRY}/other:v1"))
    assert posture.account_details(snapshot) == {
        "guardduty": None,  # on, and read
        "security_hub": reader.SECURITY_HUB_OFF,
        "inspector": None,  # what it says of one image is not said of the account
        "access_analyzer": "AccessDeniedException",
        "config": reader.CONFIG_OFF,
    }
    # A cell whose reader does not hold the reads: every read is refused, and each source says so.
    refused = services()
    for operation in ("list_detectors", "securityhub.get_findings", "list_analyzers", "list_coverage"):
        refused.fail[operation] = client_error("AccessDeniedException")
    refused.fail["describe_configuration_recorder_status"] = client_error("AccessDeniedException")
    details = posture.account_details(snapshot_of(refused, runtime()))
    assert details == {**dict.fromkeys(posture.SOURCES, "AccessDeniedException"), "inspector": None}
    # Nothing could be asked at all, and an account that granted nothing.
    assert posture.account_details(posture.unreadable("AccessDenied")) == dict.fromkeys(posture.SOURCES, "AccessDenied")
    assert posture.account_details(posture.NOT_GRANTED_SNAPSHOT) == dict.fromkeys(posture.SOURCES, None)

    # Amazon Inspector has an entry when none of its reads could be made.
    def client_of(service: str) -> Any:
        if service == "inspector2":
            raise client_error("AccessDenied", "AssumeRole")
        return services()

    unmade = reader.read(client_of, CELL_ACCOUNT, [container(f"{REGISTRY}/travel:v7")], NOW)
    assert posture.account_details(unmade)["inspector"] == "AccessDenied"


def test_the_views_and_the_risk_facts_cannot_disagree():
    fake = services()
    fake.threats = [threat("f-1", "travel-runtime-role", 9.5, account=CELL_ACCOUNT)]
    fake.controls = [control_finding("BedrockAgentCore.1", RUNTIME_ARN, "FAILED", severity="MEDIUM")]
    fake.coverage = [covered()]
    fake.vulnerabilities = [vulnerability("CVE-2026-0002", "HIGH", tag="v7")]
    fake.analyzers = [analyzer("ORGANIZATION")]
    fake.access_findings = [access_finding(ROLE)]
    subject = container(f"{REGISTRY}/travel:v7")
    views = posture.views(snapshot_of(fake, subject), subject)
    found = posture.facts(views)
    assert found == posture.PostureFacts("critical", "medium", "high", True)
    assert dataclasses.asdict(found) == {
        "threat_finding_severity": views[posture.GUARDDUTY].fact,
        "control_failure_severity": views[posture.SECURITY_HUB].fact,
        "image_vulnerability_severity": views[posture.INSPECTOR].fact,
        "role_external_access": views[posture.ACCESS_ANALYZER].fact,
    }
    reasons = [r.code for r in risk.assess(risk.RiskFacts(**dataclasses.asdict(found))).reasons]
    assert reasons == [
        "THREAT_FINDING_CRITICAL",
        "ROLE_EXTERNAL_ACCESS",
        "CONTROL_FAILED_MEDIUM",
        "IMAGE_VULNERABILITY_HIGH",
    ]
    assert set(reasons) <= risk.POSTURE_RULES
    assert set(posture.SOURCE_NAMES) == set(posture.SOURCES) == set(views)
