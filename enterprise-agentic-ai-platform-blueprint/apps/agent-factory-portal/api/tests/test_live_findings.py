# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0
"""Regression tests for what the live runs of 2026-11-30 found in the API. Nothing touches the network.

Three things, each with the shapes that were measured on the deployed
services and not the shapes a stand-in had assumed:

- The user pool's own group. A sign-in through a SAML identity provider put
  every federated person into a group Amazon Cognito makes by itself,
  ``<user pool id>_<provider name>``, and the token carried it in
  ``cognito:groups`` beside the person's own groups in ``custom:groups``. It
  is not a group of the person.
- Since when a production approval waits. The state of a pipeline holds no
  time for an approval that still waits, so the answer said ``null``. The
  time is the start of the approval's own action execution.
- What an execution deployed before its production approval. A rejection
  takes none of it back, and the Workload pipeline of a Workstream with a
  Tool Gateway deploys the Workstream's roles to the production account in
  a stage before the approval. The answer says what the pipeline service
  recorded, and says nothing where it cannot tell.

Each test fails on the code as it was before, and keeps a twin that shows
what is still taken.
"""

from __future__ import annotations

import dataclasses
import datetime as dt
import json
import re
import uuid
from pathlib import Path
from typing import Any

import boto3
import pytest
from botocore.stub import Stubber

from portal_api import authorities, config, release
from portal_api.aws import pipeline_state
from portal_api.identity.provider import (
    CognitoProvider,
    NotAuthorized,
    provider_group_prefix,
    user_pool_groups,
)
from portal_api.mappers import release as release_mapper
from portal_api.models.release import PendingApproval
from tests import read_scope_world as w
from tests import tokens
from tests.conftest import BASE_ENV, REGION
from tests.fakes import client_error
from tests.read_scope_world import World
from tests.release_fakes import (
    FakeCodePipeline,
    blueprint_stages,
    other_approvals,
    reviewed_stack_actions,
    stack_actions,
    workload_stages,
)
from tests.test_release_read import BETA, PIPELINE_WS1, PIPELINE_WS2, Decider, reconfigure, runs

# --- the user pool's own group for an identity provider ------------------------------------------------------

POOL = tokens.ISSUER.rsplit("/", 1)[-1]
PROVIDER = "workforce"
# The group Amazon Cognito makes for the identity provider, and puts every federated person into.
AUTOMATIC = f"{POOL}_{PROVIDER}"
# Group ids as AWS IAM Identity Center sends them: the ids of the directory's groups, not their names.
SECURITY_GROUP = "1a2b3c4d-0000-4000-8000-0000000000a1"
DEVELOPER_GROUP = "1a2b3c4d-0000-4000-8000-0000000000b2"
UNMAPPED_GROUP = "1a2b3c4d-0000-4000-8000-0000000000c3"
ROLE_MAP = {SECURITY_GROUP: "security", DEVELOPER_GROUP: "developer", "devs": "developer", "approvers": "approver"}
TENANT_MAP = {SECURITY_GROUP: ("ws1",), DEVELOPER_GROUP: ("ws1",), "devs": ("ws2",)}
IDENTITIES = [
    {
        "userId": "ann",
        "providerName": PROVIDER,
        "providerType": "SAML",
        "issuer": "https://idp.example.com/saml/metadata",
        "primary": "true",
    }
]


def federated(custom: Any, **more: Any) -> dict[str, Any]:
    """The claims of a person who signed in through the identity provider, as the ID token held them.

    ``cognito:groups`` holds exactly the user pool's own group for the
    provider, and ``custom:groups`` what the provider sent.
    """
    return {
        "iss": tokens.ISSUER,
        "sub": "sub-federated",
        "email": "ann@example.com",
        "identities": IDENTITIES,
        "cognito:groups": [AUTOMATIC],
        "custom:groups": custom,
        **more,
    }


@pytest.mark.parametrize(
    ("custom", "groups", "role"),
    [
        # One group: Amazon Cognito stores the bare id, with no brackets.
        (SECURITY_GROUP, (SECURITY_GROUP,), "security"),
        (DEVELOPER_GROUP, (DEVELOPER_GROUP,), "developer"),
        # Two groups: in square brackets, with a comma and one space between them. The higher role wins.
        (f"[{DEVELOPER_GROUP}, {SECURITY_GROUP}]", (DEVELOPER_GROUP, SECURITY_GROUP), "security"),
    ],
    ids=["one-group", "another-group", "two-groups"],
)
def test_the_user_pools_own_group_is_not_one_of_a_federated_persons_groups(custom, groups, role):
    principal = CognitoProvider().principal(federated(custom), ROLE_MAP)
    assert principal.groups == groups and AUTOMATIC not in principal.groups
    assert principal.role == role
    assert authorities.tenants_of(principal.groups, TENANT_MAP) == ("ws1",)


def test_a_role_or_a_tenant_given_to_that_group_reaches_nobody():
    """The hazard: with that name as a key of a map, every federated person held what it gives."""
    role_map = {**ROLE_MAP, AUTOMATIC: "platform"}
    tenant_map = {**TENANT_MAP, AUTOMATIC: ("ws2",)}
    # A person whose directory groups map to nothing has no role, as before the name was mapped.
    with pytest.raises(NotAuthorized):
        CognitoProvider().principal(federated(UNMAPPED_GROUP), role_map)
    # A person of the developer group is a developer, and holds the developer group's tenant alone.
    developer = CognitoProvider().principal(federated(DEVELOPER_GROUP), role_map)
    assert (developer.role, developer.groups) == ("developer", (DEVELOPER_GROUP,))
    assert authorities.tenants_of(developer.groups, tenant_map) == ("ws1",)
    assert not authorities.holds_all_tenants(developer.role)
    # Whoever carries it, and however: a local profile an administrator put into that group gains nothing either.
    local = {"iss": tokens.ISSUER, "sub": "sub-local", "cognito:groups": [AUTOMATIC]}
    with pytest.raises(NotAuthorized):
        CognitoProvider().principal(local, role_map)
    assert CognitoProvider().principal({**local, "cognito:groups": [AUTOMATIC, "devs"]}, role_map).groups == ("devs",)
    # Twin: a group of the directory that maps to a role gives it, and a mapped user pool group still does.
    assert CognitoProvider().principal(federated(SECURITY_GROUP), role_map).role == "security"
    approver = CognitoProvider().principal(federated(UNMAPPED_GROUP, **{"cognito:groups": ["approvers"]}), role_map)
    assert (approver.role, approver.groups) == ("approver", ("approvers", UNMAPPED_GROUP))


@pytest.mark.parametrize(
    "listed",
    [[AUTOMATIC, "approvers"], f'["{AUTOMATIC}","approvers"]', f"[{AUTOMATIC} approvers]", f"[approvers, {AUTOMATIC}]"],
    ids=["list", "json-array", "bracketed", "bracketed-commas"],
)
def test_it_is_left_out_in_every_form_the_claim_takes_and_the_persons_own_groups_stay(listed):
    """A federated person an administrator also put into a user pool group keeps that group."""
    principal = CognitoProvider().principal(federated(SECURITY_GROUP, **{"cognito:groups": listed}), ROLE_MAP)
    assert principal.groups == ("approvers", SECURITY_GROUP)
    assert user_pool_groups({"iss": tokens.ISSUER, "cognito:groups": listed}) == ("approvers",)


def test_only_the_names_that_are_the_user_pools_own_are_left_out():
    prefix = provider_group_prefix({"iss": tokens.ISSUER})
    assert prefix == f"{POOL}_" and AUTOMATIC.startswith(prefix)
    kept = (
        "devs",
        "eu-west-1_OTHERPOOL9_workforce",  # the group of another user pool's provider: an ordinary name here
        f"team-{AUTOMATIC}",  # the user pool's id is not where the name begins
        POOL,  # the id alone, with nothing after it
        f"{POOL}-workforce",
        PROVIDER,
    )
    claims = {"iss": tokens.ISSUER, "sub": "s", "cognito:groups": [*kept, AUTOMATIC, f"{POOL}_Google", f"{POOL}_x"]}
    assert user_pool_groups(claims) == kept
    # Whatever the directory sends is the directory's: a group of that very name there is a group of the person.
    sent = CognitoProvider().principal(federated(f"[{AUTOMATIC}, {SECURITY_GROUP}]"), ROLE_MAP)
    assert sent.groups == (AUTOMATIC, SECURITY_GROUP)
    # Twin: a local user's groups are what they were, and so is a token that names no user pool
    # (the header-based identity of local development), where nothing can be told apart.
    local = {"iss": tokens.ISSUER, "sub": "s", "cognito:groups": "[devs approvers]"}
    assert CognitoProvider().principal(local, ROLE_MAP).groups == ("devs", "approvers")
    assert user_pool_groups({"sub": "s", "cognito:groups": [AUTOMATIC, "devs"]}) == (AUTOMATIC, "devs")


@pytest.mark.parametrize(
    ("issuer", "pool"),
    [
        (tokens.ISSUER, POOL),
        ("https://cognito-idp.us-gov-west-1.amazonaws.com/us-gov-west-1_AbCdEf123", "us-gov-west-1_AbCdEf123"),
        ("https://cognito-idp.cn-north-1.amazonaws.com.cn/cn-north-1_AbCdEf123", "cn-north-1_AbCdEf123"),
    ],
)
def test_the_user_pool_is_read_from_every_issuer_the_configuration_takes(issuer, pool):
    assert config._COGNITO_ISSUER.fullmatch(issuer)
    assert provider_group_prefix({"iss": issuer}) == f"{pool}_"


@pytest.mark.parametrize(
    "issuer",
    [
        None,
        "",
        ["https://cognito-idp.eu-west-1.amazonaws.com/eu-west-1_TESTPOOL1"],
        "https://login.microsoftonline.com/11111111-2222-4333-8444-555555555555/v2.0",
        "https://cognito-idp.eu-west-1.amazonaws.com/eu-west-1_TESTPOOL1/",
        "https://cognito-idp.eu-west-1.amazonaws.com.example.com/eu-west-1_TESTPOOL1",
        "http://cognito-idp.eu-west-1.amazonaws.com/eu-west-1_TESTPOOL1",
    ],
)
def test_an_issuer_that_is_no_user_pool_names_no_such_group(issuer):
    assert not (isinstance(issuer, str) and config._COGNITO_ISSUER.fullmatch(issuer))
    assert provider_group_prefix({"iss": issuer}) is None


def test_the_profile_of_a_federated_person_lists_the_persons_groups_and_no_other(monkeypatch):
    """Through the application: the token is verified, and the profile is made of what it holds."""
    world = World(monkeypatch)
    role_map = {**world.settings.group_role_map, **ROLE_MAP, AUTOMATIC: "platform"}
    tenant_map = {**(world.settings.group_tenant_map or {}), **TENANT_MAP, AUTOMATIC: ("*",)}
    reconfigure(world, group_role_map=role_map, group_tenant_map=tenant_map)
    both = federated(f"[{DEVELOPER_GROUP}, {SECURITY_GROUP}]")
    status, me = world.get("/users/me", both)
    assert status == 200, me
    assert me["groups"] == [DEVELOPER_GROUP, SECURITY_GROUP]
    assert (me["portal_role"], me["registration_tenants"]) == ("security", ["ws1"])
    developer = world.get("/users/me", federated(DEVELOPER_GROUP, sub="sub-federated-developer"))[1]
    assert (developer["portal_role"], developer["groups"]) == ("developer", [DEVELOPER_GROUP])
    # Mapped to a role that reads the fleet, that group had made every federated person a fleet reader.
    assert developer["registration_tenants"] == ["ws1"]
    assert developer["read_scope"] == {"mode": "tenants", "tenants": ["ws1"]}
    # A person in a group that maps to no role signs in and is refused by the profile read.
    status, refused = world.get("/users/me", federated(UNMAPPED_GROUP, sub="sub-federated-unmapped"))
    assert status == 403, refused
    assert AUTOMATIC not in json.dumps([me, developer, refused])
    # Twin: a local user of a mapped user pool group is answered as ever.
    assert world.get("/users/me", w.DEV1)[1]["groups"] == ["devs1"]


def test_the_user_pools_own_group_decides_nothing_in_an_action_function(monkeypatch):
    """The functions that change something read the caller the same way: here, the one that answers a release."""
    world = World(monkeypatch, release=True)
    roles = {**json.loads(world.env["PORTAL_GROUP_ROLE_MAP"]), SECURITY_GROUP: "approver", AUTOMATIC: "approver"}
    tenants = {**json.loads(world.env["PORTAL_GROUP_TENANT_MAP"]), SECURITY_GROUP: ["ws1"], AUTOMATIC: ["ws1"]}
    world.env.update(PORTAL_GROUP_ROLE_MAP=json.dumps(roles), PORTAL_GROUP_TENANT_MAP=json.dumps(tenants))
    decider = Decider(world, monkeypatch)
    shown = runs(world)
    # A federated person whose directory groups map to nothing: that group, mapped, had let them reject a release.
    status, answer = decider.decide("reject", federated(UNMAPPED_GROUP, sub="sub-federated-unmapped"), shown)
    assert (status, answer) == (403, {"detail": "No portal role is assigned to this identity"})
    assert world.pipelines.approval(PIPELINE_WS1).status == "InProgress"
    # Twin: a person of a directory group that is mapped decides.
    status, answer = decider.decide("reject", federated(SECURITY_GROUP, sub="sub-federated-approver"), shown)
    assert status == 200, answer
    assert world.pipelines.approval(PIPELINE_WS1).status == "Failed"


# --- since when a production approval waits ----------------------------------------------------------------

EXECUTION = "0a1b2c3d-0000-4000-8000-00000000000a"
NOW = dt.datetime(2026, 11, 30, 12, 0, tzinfo=dt.UTC)


def stamp(moment: dt.datetime) -> str:
    return moment.strftime("%Y-%m-%dT%H:%M:%SZ")


def approval_in_state(world: World, pipeline: str, action: str = "ProdApproval") -> dict[str, Any]:
    """The latest run of the production approval, as the state of the pipeline holds it."""
    state = world.pipelines.get_pipeline_state(name=pipeline)
    prod = next(stage for stage in state["stageStates"] if stage["stageName"] == "Prod")
    return next(found for found in prod["actionStates"] if found["actionName"] == action)["latestExecution"]


def listings(world: World) -> list[dict[str, Any]]:
    """Every list of the action executions of one execution that the release read asked for."""
    return [a for o, a in world.pipelines.calls if o == "list_action_executions" and "PaginationConfig" in a]


def test_since_when_an_approval_waits_is_the_start_of_its_action_execution(monkeypatch):
    world = World(monkeypatch, release=True)
    approval = world.pipelines.approval(PIPELINE_WS1)
    # As measured: while the approval waits its state says InProgress and holds no time.
    in_state = approval_in_state(world, PIPELINE_WS1)
    assert in_state["status"] == "InProgress" and "lastStatusChange" not in in_state
    world.pipelines.calls.clear()
    body = runs(world)
    assert body["pending_approval"]["waiting_since"] == stamp(approval.started)
    assert body["release_evidence"]["waiting_since"] == body["pending_approval"]["waiting_since"]
    assert body["warnings"] == []
    # One list of the execution that waits, for the gate and the time together, and kept for every caller.
    for claims in (w.DEV1, w.PLATFORM, w.APPROVER1):
        assert runs(world, claims)["pending_approval"]["waiting_since"] == stamp(approval.started)
    assert [call["filter"] for call in listings(world)] == [{"pipelineExecutionId": w.RELEASE_WAITING["ws1"]}]
    assert world.pipelines.operations().count("get_pipeline_state") == 1
    # The hash of the evidence is of the document with the time in it.
    assert body["release_evidence"]["evidence_sha256"] == release.evidence_sha256(body["release_evidence"])


def test_a_stage_that_was_retried_waits_since_the_new_approval_began(monkeypatch):
    """The same execution asks again: the time is of the approval that waits now, and later than the answer."""
    world = World(monkeypatch, release=True)
    decider = Decider(world, monkeypatch)
    shown = runs(world)
    first = shown["pending_approval"]["waiting_since"]
    status, answer = decider.decide("reject", w.APPROVER1, shown)
    assert status == 200, answer
    assert runs(world)["release_approval"]["state"] == "none"
    # An operator retries the stage: the execution goes on and its approval waits again, with a new token.
    execution_id = shown["pending_approval"]["execution_id"]
    pipeline = world.pipelines.pipelines[PIPELINE_WS1]
    next(e for e in pipeline.executions if e.execution_id == execution_id).status = "InProgress"
    again = world.pipelines.run(PIPELINE_WS1, execution_id, "Prod", "ProdApproval", "InProgress")
    world.service.cache.clear()
    pending = runs(world)["pending_approval"]
    assert pending["execution_id"] == execution_id
    assert pending["waiting_since"] == stamp(again.started)
    # What a page holds against the answer it sent: a later time is another approval of the same execution.
    assert first < answer["decided_at"] < pending["waiting_since"]


def test_a_time_that_cannot_be_read_is_null_with_a_sentence_and_is_asked_for_again(monkeypatch):
    world = World(monkeypatch, release=True)
    world.pipelines.add(PIPELINE_WS1, workload_stages("ProdGatewayApproval", gate=False))
    world.pipelines.start(PIPELINE_WS1)
    world.pipelines.fail["list_action_executions"] = client_error("AccessDeniedException")
    world.service.cache.clear()
    body = runs(world)
    pending, view = body["pending_approval"], body["release_approval"]
    # The approval is shown all the same, and what is not known is said as not known.
    assert view["state"] == "waiting" and (view["can_approve"], view["can_reject"]) == (True, True)
    assert (pending["waiting_since"], pending["deployed_before"]) == (None, None)
    assert body["release_evidence"]["waiting_since"] is None
    assert body["warnings"] == [release_mapper.WAITING_NOT_READ.format(code="AccessDeniedException")]
    assert "simulated" not in json.dumps(body)  # the error code, and nothing else of the error
    # In a pipeline that has a gate the same failure is said twice: for the gate, and for the time.
    gated = runs(world, w.PLATFORM, BETA)
    assert gated["warnings"] == [
        release_mapper.GATE_NOT_READ.format(code="AccessDeniedException"),
        release_mapper.WAITING_NOT_READ.format(code="AccessDeniedException"),
    ]
    assert gated["pending_approval"]["waiting_since"] is None
    # What was read with a gap is not kept: the next request asks again, and is answered.
    del world.pipelines.fail["list_action_executions"]
    again = runs(world)
    assert again["pending_approval"]["waiting_since"] == stamp(world.pipelines.approval(PIPELINE_WS1).started)
    assert again["pending_approval"]["deployed_before"] == [] and again["warnings"] == []


def test_an_approval_the_list_does_not_hold_has_no_time_and_never_another_runs_time(monkeypatch):
    world = World(monkeypatch, release=True)
    approval = world.pipelines.approval(PIPELINE_WS1)
    world.pipelines.unlisted.add(approval.run_id)  # the state names it, and the list does not hold it yet
    body = runs(world)
    pending, view = body["pending_approval"], body["release_approval"]
    assert (pending["waiting_since"], pending["deployed_before"]) == (None, None)
    assert body["warnings"] == [release_mapper.WAITING_NOT_LISTED]
    # The rest of the list was read: the gate succeeded, and the approval is open.
    assert body["release_evidence"]["evaluation_gate"]["status"] == "Succeeded"
    assert (view["state"], view["can_approve"], view["can_reject"]) == ("waiting", True, True)
    # Not kept: once the list holds it, the next request says the time.
    world.pipelines.unlisted.clear()
    again = runs(world)
    assert again["pending_approval"]["waiting_since"] == stamp(approval.started) and again["warnings"] == []


def run_of(action: str, status: str, minute: int, run_id: str | None = None, **more: Any) -> release.ActionRun:
    """One action execution of the stage ``Prod`` that started so many minutes after noon, with whatever a test says."""
    values: dict[str, Any] = {
        "stage": "Prod",
        "action": action,
        "status": status,
        "run_id": run_id,
        "started": NOW + dt.timedelta(minutes=minute),
        "updated": NOW + dt.timedelta(minutes=minute + 1),
    }
    return release.ActionRun(**{**values, **more})


def test_the_approval_that_waits_is_found_by_the_id_the_state_names():
    earlier = run_of("ProdApproval", "Failed", 0, "run-earlier")
    gate = run_of("EvaluationGate", "Succeeded", 5, "run-gate")
    waiting = run_of("ProdApproval", "InProgress", 9, "run-waiting")
    elsewhere = run_of("ProdApproval", "InProgress", 3, "run-elsewhere", stage="Staging")
    listing = release.ActionRuns((waiting, gate, earlier, elsewhere))

    def named(run_id: str | None) -> release.Waiting:
        return release.Waiting("Prod", "ProdApproval", EXECUTION, None, run_id)

    assert release.waiting_run(listing, named("run-waiting")) is waiting
    assert release.began_to_wait(waiting) == "2026-11-30T12:09:00Z"
    # A state that names no id, or an id the list writes otherwise: the one run of the approval
    # that is in progress, never the earlier one.
    assert release.waiting_run(listing, named(None)) is waiting
    assert release.waiting_run(listing, named("run-unknown")) is waiting
    # Two runs in progress: the id tells them apart, and without it neither is taken.
    other = run_of("ProdApproval", "InProgress", 10, "run-other")
    twice = release.ActionRuns((waiting, other))
    assert release.waiting_run(twice, named("run-other")) is other
    assert release.waiting_run(twice, named(None)) is None and release.waiting_run(twice, named("run-unknown")) is None
    # A list that holds only the run that ended (the new one is not in it yet): no run, and so no
    # time. The earlier run's start is never given for the approval that waits now.
    for run_id in (None, "run-waiting", "run-unknown"):
        assert release.waiting_run(release.ActionRuns((earlier, gate)), named(run_id)) is None
    # The run the state names is taken as the list has it, also when the list says that it has ended since.
    answered = dataclasses.replace(waiting, status="Succeeded")
    assert release.waiting_run(release.ActionRuns((earlier, answered)), named("run-waiting")) is answered
    assert release.began_to_wait(None) is None
    assert release.began_to_wait(dataclasses.replace(waiting, started=None)) is None
    # The approval of another stage, or another action of this one, is never taken for it.
    assert (
        release.waiting_run(listing, release.Waiting("Prod", "EvaluationGate", EXECUTION, None, "run-waiting")) is None
    )


def test_the_state_is_never_read_for_the_time_whatever_it_holds():
    """A state that did hold a time for the approval is not believed: the time is the action execution's."""
    fake = FakeCodePipeline()
    fake.add("p")
    fake.start("p")
    state = fake.get_pipeline_state(name="p")
    prod = next(stage for stage in state["stageStates"] if stage["stageName"] == "Prod")
    latest = next(found for found in prod["actionStates"] if found["actionName"] == "ProdApproval")["latestExecution"]
    latest["lastStatusChange"] = NOW
    found = release.approval_state(state).waiting
    assert found is not None and found.waiting_since is None
    assert found.action_execution_id == fake.approval("p").run_id
    # The id is no token: the token of the approval is still in nothing that is kept.
    assert fake.approval("p").token not in repr(found) and found.action_execution_id != fake.approval("p").token


def _sdk_client() -> Any:
    return boto3.client("codepipeline", region_name=REGION, aws_access_key_id="test", aws_secret_access_key="test")


def test_the_action_executions_are_read_as_the_pinned_sdk_models_them(monkeypatch):
    """The stubber refuses a request or an answer that is not of the service model."""
    client, waiting_id = _sdk_client(), str(uuid.uuid4())
    stack = "AgenticAI-ws1-orders-prod-RegistryRoles"

    def detail(stage: str, action: str, status: str, minute: int, given: dict[str, Any], **more: Any) -> dict[str, Any]:
        return {
            "pipelineExecutionId": EXECUTION,
            "actionExecutionId": str(uuid.uuid4()),
            "pipelineVersion": 3,
            "stageName": stage,
            "actionName": action,
            "startTime": NOW + dt.timedelta(minutes=minute),
            "lastUpdateTime": NOW + dt.timedelta(minutes=minute + 1),
            "updatedBy": "arn:aws:sts::111111111111:assumed-role/pipeline-role/session",
            "status": status,
            "input": given,
            "output": {"executionResult": {"externalExecutionId": "x", "externalExecutionSummary": "said"}},
            **more,
        }

    def kind(category: str, provider: str) -> dict[str, str]:
        return {"category": category, "owner": "AWS", "provider": provider, "version": "1"}

    deploy = {
        "actionTypeId": kind("Deploy", "CloudFormation"),
        "configuration": {"ActionMode": "CHANGE_SET_EXECUTE", "ChangeSetName": "PipelineChange", "StackName": "#{v}"},
        "resolvedConfiguration": {"StackName": stack},
        "roleArn": "arn:aws:iam::555555555555:role/cdk-hnb659fds-deploy-role-555555555555-eu-west-1",
        "region": REGION,
        "inputArtifacts": [{"name": "Synth_Output", "s3location": {"bucket": "artifacts", "key": "k"}}],
        "namespace": "Deploy",
    }
    approval = {"actionTypeId": kind("Approval", "Manual"), "configuration": {"CustomData": "Approve only after ..."}}
    asked = {"pipelineName": "p", "filter": {"pipelineExecutionId": EXECUTION}}
    first = {
        "actionExecutionDetails": [
            detail("Prod", "ProdGatewayApproval", "InProgress", 9, approval, actionExecutionId=waiting_id),
            detail("RegistryRoles", f"{stack}.Deploy", "Succeeded", 3, deploy),
        ],
        "nextToken": "more",
    }
    second = {
        "actionExecutionDetails": [
            detail("Build", "Synth", "Succeeded", 1, {"actionTypeId": kind("Build", "CodeBuild")}),
            detail("Prod", "EvaluationGate", "Succeeded", 7, {"actionTypeId": kind("Build", "CodeBuild")}),
        ]
    }
    with Stubber(client) as stubber:
        stubber.add_response("list_action_executions", first, asked)
        stubber.add_response("list_action_executions", second, {**asked, "nextToken": "more"})
        listing = pipeline_state.action_runs(client, "p", EXECUTION)
        stubber.assert_no_pending_responses()
    assert listing.complete and [run.action for run in listing.runs] == [
        "ProdGatewayApproval",
        f"{stack}.Deploy",
        "Synth",
        "EvaluationGate",
    ]
    waiting, deployed, synth, gate = listing.runs
    assert (waiting.run_id, waiting.category, waiting.provider, waiting.own_role) == (
        waiting_id,
        "Approval",
        "Manual",
        True,
    )
    assert release.began_to_wait(waiting) == "2026-11-30T12:09:00Z"
    # The settings are read with the execution's variables put in, and the account is the role's.
    assert (deployed.category, deployed.provider, deployed.mode, deployed.stack) == (
        "Deploy",
        "CloudFormation",
        "CHANGE_SET_EXECUTE",
        stack,
    )
    assert (deployed.account, deployed.own_role) == ("555555555555", False)
    assert (synth.category, synth.account, synth.own_role, synth.summary) == ("Build", None, True, None)
    # Only the gate's own report of its run is kept.
    assert (gate.summary, deployed.summary, waiting.summary) == ("said", None, None)
    found = release.waiting_run(listing, release.Waiting("Prod", "ProdGatewayApproval", EXECUTION, None, waiting_id))
    assert found is waiting and release.deployments_before(listing, found) == (deployed,)
    # A list that the limit cut short says so, and then nothing is said of what preceded the approval.
    monkeypatch.setattr(pipeline_state, "MAX_ACTION_EXECUTIONS", 2)
    with Stubber(client) as stubber:
        stubber.add_response("list_action_executions", first, asked)
        cut = pipeline_state.action_runs(client, "p", EXECUTION)
    assert not cut.complete and len(cut.runs) == 2
    assert release.began_to_wait(
        release.waiting_run(cut, release.Waiting("Prod", "ProdGatewayApproval", EXECUTION, None, waiting_id))
    )
    assert release.deployments_before(cut, cut.runs[0]) is None


def test_an_action_execution_of_another_execution_is_never_taken():
    fake = FakeCodePipeline()
    fake.add("p")
    mine, other = fake.start("p"), fake.start("p")
    listing = pipeline_state.action_runs(fake, "p", mine)
    assert len(listing.runs) == 5 and listing.complete
    # A service that did not hold the list to the execution: what names another execution is left out.
    everything = [
        {"pipelineExecutionId": run.execution_id, "actionExecutionId": run.run_id, "stageName": run.stage}
        | {"actionName": run.action, "status": run.status, "startTime": run.started}
        for run in fake.pipelines["p"].runs
    ]

    class Unfiltered:
        def get_paginator(self, operation: str) -> Any:
            assert operation == "list_action_executions"
            return self

        def paginate(self, **_arguments: Any) -> list[dict[str, Any]]:
            return [{"actionExecutionDetails": everything}]

    assert len(everything) == 10
    held = pipeline_state.action_runs(Unfiltered(), "p", mine)
    assert [run.run_id for run in held.runs] == [run.run_id for run in listing.runs]
    assert other != mine


# --- what the execution deployed before its approval -------------------------------------------------------

PROD_ACCOUNT, NONPROD_ACCOUNT = w.PLACE_TWO, "555555555555"
GATEWAY_EXECUTION = "ffffffff-5555-4555-8555-fffffffffff5"
ROLES_PROD = "AgenticAI-ws2-beta-agent-prod-RegistryRoles"
ROLES_SENTENCE = release_mapper.DEPLOYED_STACK.format(
    stage="RegistryRoles", action=f"{ROLES_PROD}.Deploy", where=release_mapper.IN_PRODUCTION, stack=ROLES_PROD
)


def with_blueprint_pipeline(world: World, *, gateway: bool, evaluation: bool = False) -> str:
    """Give ws2, whose cell is its production cell, the blueprint's Workload pipeline, and take it to its approval."""
    world.pipelines.add_blueprint(
        PIPELINE_WS2,
        "ws2",
        "beta-agent",
        gateway=gateway,
        evaluation=evaluation,
        nonprod_account=NONPROD_ACCOUNT,
        prod_account=PROD_ACCOUNT,
    )
    world.pipelines.start(PIPELINE_WS2, GATEWAY_EXECUTION)
    world.service.cache.clear()
    return PIPELINE_WS2


def pending(world: World, claims: dict[str, str] = w.PLATFORM, path: str = BETA) -> dict[str, Any]:
    return runs(world, claims, path)["pending_approval"]


def test_the_pipeline_of_a_workstream_with_a_tool_gateway_has_deployed_its_production_roles_before_the_approval(
    monkeypatch,
):
    """REL-WEB-1: what a rejection of ``ProdGatewayApproval`` leaves in production."""
    world = World(monkeypatch, release=True)
    with_blueprint_pipeline(world, gateway=True)
    found = pending(world)
    assert found["action"] == "ProdGatewayApproval" and found["execution_id"] == GATEWAY_EXECUTION
    # One thing: the stage RegistryRoles ran the deployment of the Workstream's production roles.
    assert found["deployed_before"] == [ROLES_SENTENCE]
    assert ROLES_SENTENCE == (
        "In stage RegistryRoles, the deployment action AgenticAI-ws2-beta-agent-prod-RegistryRoles.Deploy succeeded "
        "in the account of the Workstream's production cell: AWS CloudFormation stack "
        "AgenticAI-ws2-beta-agent-prod-RegistryRoles."
    )
    # Not said: the change set that was only made, the deployments to the nonproduction account,
    # and what follows the approval and has not run.
    said = " ".join(found["deployed_before"])
    for name in (".Prepare", "nonprod", "ToolGateway", "GatewayPermissionReady", "Synth", "FileAssets"):
        assert name not in said, name
    ran = {(run.stage, run.action) for run in world.pipelines.pipelines[PIPELINE_WS2].runs}
    assert ("RegistryRoles", f"{ROLES_PROD}.Prepare") in ran and (
        "Nonprod",
        "AgenticAI-ws2-beta-agent-nonprod-ToolGateway.Deploy",
    ) in ran
    assert ("Prod", "AgenticAI-ws2-beta-agent-prod-ToolGateway.Deploy") not in ran
    # The same for every caller who reads the agent, with no account id in it, and within the bound of a sentence.
    for claims in (w.DEV2, w.SECURITY, w.AUDITOR):
        assert pending(world, claims)["deployed_before"] == found["deployed_before"]
    assert not re.search(r"[0-9]{12}", said) and all(len(sentence) <= 500 for sentence in found["deployed_before"])
    # It is no part of the evidence, whose document and hash are what they were.
    evidence = runs(world, w.PLATFORM, BETA)["release_evidence"]
    assert "deployed_before" not in evidence and set(PendingApproval.model_fields) >= {"deployed_before"}


def test_the_pipeline_of_a_workstream_without_a_tool_gateway_has_deployed_nothing_to_production_before_the_approval(
    monkeypatch,
):
    """The twin shape, ``ProdApproval``: it has no roles stage, and only the nonproduction stage deploys before it."""
    world = World(monkeypatch, release=True)
    with_blueprint_pipeline(world, gateway=False)
    found = pending(world)
    assert found["action"] == "ProdApproval" and found["deployed_before"] == []
    # It did deploy, to the nonproduction account: that is not production, and is not listed as such.
    succeeded = [run.action for run in world.pipelines.pipelines[PIPELINE_WS2].runs if run.status == "Succeeded"]
    assert "AgenticAI-ws2-beta-agent-nonprod-WorkloadApp.Deploy" in succeeded
    assert "RegistryRoles" not in dict(blueprint_stages("ws2", "beta-agent", gateway=False))
    assert "RegistryRoles" in dict(blueprint_stages("ws2", "beta-agent", gateway=True))


API = Path(__file__).resolve().parents[1]
PIPELINE_SOURCE = API.parents[2] / "pipelines" / "workload-pipeline-stack.ts"


def test_the_two_pipelines_are_ordered_as_the_blueprints_source_orders_them():
    """What the contract and the stand-in say runs before each approval is what the pipeline's source builds."""
    if not PIPELINE_SOURCE.is_file():
        pytest.skip("the blueprint is not around this copy of the API")
    source = " ".join(PIPELINE_SOURCE.read_text(encoding="utf-8").split())

    def at(marker: str) -> int:
        assert source.count(marker) == 1, marker
        return source.index(marker)

    # The roles stage is added before the two deployment stages, and only for a Workstream with a Tool Gateway.
    roles = at("this.pipeline.addStage(rolesStage, { post: postSteps, stackSteps:")
    nonprod = at("this.pipeline.addStage(nonprodStage);")
    gateway_approval = at('new ManualApprovalStep("ProdGatewayApproval", {')
    plain_approval = at('new ManualApprovalStep("ProdApproval", {')
    assert at('new WorkstreamRegistryRolesStage( this, "RegistryRoles",') < roles < nonprod < gateway_approval
    assert source.rindex("if (props.gaRegistry) {", 0, roles) > source.rindex(
        "this.pipeline = new CodePipeline(", 0, roles
    )
    assert at('new WorkloadDeploymentStage(this, "Nonprod", {') < nonprod
    assert nonprod < at('new WorkloadDeploymentStage(this, "Prod", {') < gateway_approval < plain_approval
    # It deploys the roles of both environments, the production ones into the production account,
    # and then waits at an approval of its own.
    prefix = "stackName: `AgenticAI-${props.tenantId}-${props.agentId}"
    at(prefix + "-prod-RegistryRoles`, env: { account: props.workloadProdAccountId,")
    at(prefix + "-nonprod-RegistryRoles`, env: { account: props.workloadNonprodAccountId,")
    assert at('new ManualApprovalStep( "GatewayPermissionReady",') < roles
    # What stands before each approval in the stage Prod, and what follows it.
    at("pre: evaluationEnabled ? [...promotionGates, gaApproval, canaryDeployStep, canarySoakStep] : [gaApproval],")
    at("pre: [...promotionGates, approvalStep, canaryDeployStep, canarySoakStep],")
    # The pipeline of a generated agent with Runtime and Memory, which is the one with the evaluation gate,
    # stops at four more manual approvals: the change set of each production stack is reviewed before it is
    # executed, and the stage Assets ends with a hold. The portal decides none of them.
    generated = 'props.enablePipelineRuntimeMemory && props.agentImageVariant === "generated-agent"'
    at(f"const evaluationEnabled = {generated.replace(' &&', ' === true &&')};")
    reviewed = "changeSet: [new ManualApprovalStep("
    roles_review = at(
        f'stackSteps: {generated} ? [{{ stack: rolesStage.prod, {reviewed}"ProdRegistryRolesPlanReview", {{'
    )
    gateway_review = at(f'{{ stack: prodStage.gatewayStack!, {reviewed}"ProdToolGatewayPlanReview", {{')
    memory_review = at(f'{{ stack: prodStage.runtimeMemoryStack!, {reviewed}"ProdRuntimeMemoryPlanReview", {{')
    assert roles < roles_review < nonprod < gateway_approval < gateway_review < memory_review < plain_approval
    assert source.rindex(f"stackSteps: {generated} ? [", 0, gateway_review) > gateway_approval
    hold = at(
        'this.pipeline.pipeline.stage("Assets").addAction(new ManualApprovalAction({ '
        'actionName: "AssetsQualifiedBeforeRegistryRoles", runOrder: 2,'
    )
    assert at(f"if (props.gaRegistry && {generated}) {{ this.pipeline.buildPipeline();") < hold
    # Those are all: the two production approvals, the hand-off after the roles, and these four.
    assert (source.count("new ManualApprovalStep("), source.count("new ManualApprovalAction(")) == (6, 1)
    # The files of a release are published by one action, which the hold follows.
    at("publishAssetsInParallel: false,")
    # No stage is rolled back when it fails: a rejection takes nothing back.
    assert "onFailure" not in source
    # The stand-in's two pipelines are those.
    with_gateway = dict(blueprint_stages("ws1", "orders", gateway=True))
    without = dict(blueprint_stages("ws1", "orders", gateway=False))
    assert list(with_gateway) == ["Source", "Build", "UpdatePipeline", "Assets", "RegistryRoles", "Nonprod", "Prod"]
    assert list(without) == ["Source", "Build", "UpdatePipeline", "Assets", "Nonprod", "Prod"]
    assert with_gateway["RegistryRoles"] == (
        *stack_actions("AgenticAI-ws1-orders-nonprod-RegistryRoles"),
        *stack_actions("AgenticAI-ws1-orders-prod-RegistryRoles"),
        "GatewayPermissionReady",
    )
    assert with_gateway["Prod"] == ("ProdGatewayApproval", *stack_actions("AgenticAI-ws1-orders-prod-ToolGateway"))
    assert without["Prod"][:4] == ("EvaluationGate", "ProdApproval", "CanaryDeploy", "CanarySoak")
    # The stand-in's third pipeline is that of a generated agent, action for action and in the order they run.
    generated_agent = dict(blueprint_stages("ws1", "orders", gateway=True, evaluation=True))
    assert list(generated_agent) == list(with_gateway)
    assert generated_agent["Assets"] == ("DockerAssets", "FileAssets", "AssetsQualifiedBeforeRegistryRoles")
    assert generated_agent["RegistryRoles"] == (
        "AgenticAI-ws1-orders-nonprod-RegistryRoles.Prepare",
        "AgenticAI-ws1-orders-prod-RegistryRoles.Prepare",
        "AgenticAI-ws1-orders-nonprod-RegistryRoles.Deploy",
        "AgenticAI-ws1-orders-prod-RegistryRoles.ProdRegistryRolesPlanReview",
        "AgenticAI-ws1-orders-prod-RegistryRoles.Deploy",
        "GatewayPermissionReady",
        "RuntimeRolePropagation",
    )
    assert generated_agent["Prod"] == (
        "EvaluationGate",
        "ProdGatewayApproval",
        "CanaryDeploy",
        "CanarySoak",
        *reviewed_stack_actions("AgenticAI-ws1-orders-prod-ToolGateway", "ProdToolGatewayPlanReview"),
        *reviewed_stack_actions("AgenticAI-ws1-orders-prod-RuntimeMemory", "ProdRuntimeMemoryPlanReview"),
    )
    assert reviewed_stack_actions("s", "Review") == ("s.Prepare", "s.Review", "s.Deploy")
    paused_at = other_approvals(tuple(generated_agent.items()))
    assert [(stage, action.rsplit(".", 1)[-1]) for stage, action in paused_at] == [
        ("Assets", "AssetsQualifiedBeforeRegistryRoles"),
        ("RegistryRoles", "ProdRegistryRolesPlanReview"),
        ("RegistryRoles", "GatewayPermissionReady"),
        ("Prod", "ProdToolGatewayPlanReview"),
        ("Prod", "ProdRuntimeMemoryPlanReview"),
    ]
    assert other_approvals(tuple(with_gateway.items())) == (("RegistryRoles", "GatewayPermissionReady"),)
    assert other_approvals(tuple(without.items())) == ()
    # And the contract says the same of each.
    contract = " ".join((API / "RELEASE_CONTRACT.md").read_text(encoding="utf-8").split())
    assert "| `Source`, `Build`, `UpdatePipeline`, `Assets`, `RegistryRoles`, `Nonprod` |" in contract
    assert "| `Source`, `Build`, `UpdatePipeline`, `Assets`, `Nonprod` |" in contract
    assert "the stack `AgenticAI-<tenant>-<agent>-prod-RegistryRoles`" in contract
    assert "the blueprint's Workload pipeline configures no rollback of a stage" in contract
    # Its table of the steps the portal does not decide lists those five, each with its stage and as the
    # pipeline service names the action.
    listed = contract.split("## A pause at a step the portal does not decide", 1)[1].split(" ## ", 1)[0]
    rows = re.findall(r"\| `([A-Za-z]+)` \| `([A-Za-z<>.-]+)` \|", listed)
    assert rows == [(stage, action.replace("ws1-orders", "<tenant>-<agent>")) for stage, action in paused_at]


def test_what_was_deployed_is_read_from_the_execution_and_never_from_the_name_of_the_approval(monkeypatch):
    world = World(monkeypatch, release=True)
    # A pipeline whose approval has the Tool Gateway name and that deploys nothing before it.
    world.pipelines.add(PIPELINE_WS2, workload_stages("ProdGatewayApproval", gate=False))
    world.pipelines.start(PIPELINE_WS2, GATEWAY_EXECUTION)
    world.service.cache.clear()
    assert (pending(world)["action"], pending(world)["deployed_before"]) == ("ProdGatewayApproval", [])
    # A pipeline whose approval has the other name and that deploys to production before it.
    deploy = ("ReleaseNotes", "PublishToProduction")
    world.pipelines.add(PIPELINE_WS2, (("Source", ("Source",)), ("Notes", deploy), ("Prod", ("ProdApproval",))))
    role = f"arn:aws:iam::{PROD_ACCOUNT}:role/release-notes-publisher"
    world.pipelines.describe(
        PIPELINE_WS2, "Notes", "PublishToProduction", category="Deploy", provider="S3", role_arn=role
    )
    world.pipelines.describe(PIPELINE_WS2, "Notes", "ReleaseNotes", category="Deploy", provider="S3")
    world.pipelines.start(PIPELINE_WS2, GATEWAY_EXECUTION)
    world.service.cache.clear()
    found = pending(world)
    assert found["action"] == "ProdApproval"
    assert found["deployed_before"] == [
        # An action that names no role ran with the pipeline's own: where that is, the portal cannot place.
        "In stage Notes, the deployment action ReleaseNotes (S3) succeeded in the pipeline's own account, because "
        "the action names no role of another account.",
        "In stage Notes, the deployment action PublishToProduction (S3) succeeded in the account of the "
        "Workstream's production cell.",
    ]


def test_without_a_production_cell_the_portal_does_not_say_what_reached_production(monkeypatch):
    """ws1 has a nonproduction cell alone: which account is production is not in the portal's configuration."""
    world = World(monkeypatch, release=True)
    world.pipelines.add_blueprint(
        PIPELINE_WS1, "ws1", "alpha-agent", gateway=True, nonprod_account=w.PLACE_ONE, prod_account=NONPROD_ACCOUNT
    )
    world.pipelines.start(PIPELINE_WS1, GATEWAY_EXECUTION)
    world.service.cache.clear()
    body = runs(world)
    assert body["pending_approval"]["action"] == "ProdGatewayApproval"
    # Not known, which is never said as "nothing": deployments did precede the approval.
    assert body["pending_approval"]["deployed_before"] is None
    assert body["pending_approval"]["waiting_since"] is not None and body["warnings"] == []
    # Twin: the same pipeline once the Workstream's production cell is configured, in an account of its own.
    nonprod = next(cell for cell in world.settings.cells if cell.tenant_id == "ws1")
    reader = nonprod.reader_role_arn.replace(w.PLACE_ONE, NONPROD_ACCOUNT)
    prod = dataclasses.replace(nonprod, environment="prod", account_id=NONPROD_ACCOUNT, reader_role_arn=reader)
    reconfigure(world, cells=(*world.settings.cells, prod))
    stack = "AgenticAI-ws1-alpha-agent-prod-RegistryRoles"
    assert runs(world)["pending_approval"]["deployed_before"] == [
        release_mapper.DEPLOYED_STACK.format(
            stage="RegistryRoles", action=f"{stack}.Deploy", where=release_mapper.IN_PRODUCTION, stack=stack
        )
    ]


def test_a_cell_of_another_tenant_that_names_the_pipeline_says_nothing_about_this_workstream(monkeypatch):
    """Which account is production is taken from the cells of the agent's own Workstream, and from no other."""
    world = World(monkeypatch, release=True)
    world.pipelines.add_blueprint(
        PIPELINE_WS1, "ws1", "alpha-agent", gateway=True, nonprod_account=w.PLACE_ONE, prod_account=w.PLACE_TWO
    )
    world.pipelines.start(PIPELINE_WS1, GATEWAY_EXECUTION)
    world.service.cache.clear()
    before_sharing = runs(world, w.DEV1)["pending_approval"]
    assert before_sharing["deployed_before"] is None
    # The production cell of ws2, in the account the pipeline deploys its production stacks to, names the pipeline too.
    shared = tuple(
        dataclasses.replace(cell, pipeline_name=PIPELINE_WS1) if cell.tenant_id == "ws2" else cell
        for cell in world.settings.cells
    )
    reconfigure(world, cells=shared)
    # A caller of ws1 is told what it was told before: the other tenant's cell changes nothing for it.
    assert runs(world, w.DEV1)["pending_approval"] == before_sharing
    assert runs(world, w.PLATFORM)["pending_approval"] == before_sharing
    # Twin: read for the agent of ws2, whose own cell is the production cell there, the deployment is named.
    stack = "AgenticAI-ws1-alpha-agent-prod-RegistryRoles"
    assert pending(world, w.DEV2)["deployed_before"] == [
        release_mapper.DEPLOYED_STACK.format(
            stage="RegistryRoles", action=f"{stack}.Deploy", where=release_mapper.IN_PRODUCTION, stack=stack
        )
    ]


def test_a_workstream_whose_two_cells_share_an_account_is_told_so(monkeypatch):
    world = World(monkeypatch, release=True)
    nonprod = next(cell for cell in world.settings.cells if cell.tenant_id == "ws1")
    reconfigure(world, cells=(*world.settings.cells, dataclasses.replace(nonprod, environment="prod")))
    world.pipelines.add_blueprint(
        PIPELINE_WS1, "ws1", "alpha-agent", gateway=True, nonprod_account=w.PLACE_ONE, prod_account=w.PLACE_ONE
    )
    world.pipelines.start(PIPELINE_WS1, GATEWAY_EXECUTION)
    world.service.cache.clear()
    found = runs(world)["pending_approval"]["deployed_before"]
    name = "AgenticAI-ws1-alpha-agent"
    # Every deployment before the approval ran in the one account, the nonproduction ones too, and each says so.
    assert [sentence.rsplit(" ", 1)[-1].rstrip(".") for sentence in found] == [
        f"{name}-nonprod-RegistryRoles",
        f"{name}-prod-RegistryRoles",
        f"{name}-nonprod-ToolGateway",
    ]
    assert all(release_mapper.IN_SHARED in sentence for sentence in found)
    assert not re.search(r"[0-9]{12}", " ".join(found))


def test_a_stage_that_was_retried_after_production_was_deployed_says_what_is_there_already(monkeypatch):
    """The approval of an execution waits a second time: what its first pass deployed to production stays."""
    world = World(monkeypatch, release=True)
    with_blueprint_pipeline(world, gateway=True)
    fake, gateway_stack = world.pipelines, "AgenticAI-ws2-beta-agent-prod-ToolGateway"
    fake.put_approval_result(
        pipelineName=PIPELINE_WS2,
        stageName="Prod",
        actionName="ProdGatewayApproval",
        result={"status": "Approved", "summary": "Decided in the console."},
        token=fake.approval(PIPELINE_WS2).token,
    )
    prepare, deploy = stack_actions(gateway_stack)
    fake.run(PIPELINE_WS2, GATEWAY_EXECUTION, "Prod", prepare, "Succeeded")
    fake.run(PIPELINE_WS2, GATEWAY_EXECUTION, "Prod", deploy, "Succeeded")
    again = fake.run(PIPELINE_WS2, GATEWAY_EXECUTION, "Prod", "ProdGatewayApproval", "InProgress")
    world.service.cache.clear()
    found = pending(world)
    assert found["waiting_since"] == stamp(again.started)
    assert found["deployed_before"] == [
        ROLES_SENTENCE,
        release_mapper.DEPLOYED_STACK.format(
            stage="Prod", action=deploy, where=release_mapper.IN_PRODUCTION, stack=gateway_stack
        ),
    ]


def deployment(minute: int, account: str | None = PROD_ACCOUNT, **more: Any) -> release.ActionRun:
    """A deployment of a stack that succeeded so many minutes after noon, in an account, with whatever a test says."""
    values: dict[str, Any] = {
        "stage": "Roles",
        "category": "Deploy",
        "provider": "CloudFormation",
        "mode": "CHANGE_SET_EXECUTE",
        "stack": f"stack-{minute}",
        "account": account,
        "own_role": account is None,
        **more,
    }
    action, status = values.pop("action", f"stack-{minute}.Deploy"), values.pop("status", "Succeeded")
    return run_of(action, status, minute, **values)


APPROVAL_RUN = run_of("ProdApproval", "InProgress", 30, "run-waiting", category="Approval", provider="Manual")


def before(*runs_before: release.ActionRun, complete: bool = True) -> tuple[release.ActionRun, ...] | None:
    return release.deployments_before(release.ActionRuns((*runs_before, APPROVAL_RUN), complete), APPROVAL_RUN)


def test_which_action_executions_count_as_deployed_before_the_approval():
    first, second = deployment(2), deployment(1)
    # Oldest first, whatever the order of the list.
    assert before(first, second) == (second, first)
    left_out = (
        deployment(3, mode="CHANGE_SET_REPLACE", action="stack-3.Prepare"),  # a change set that was only made
        deployment(4, status="Failed"),
        deployment(5, status="InProgress"),
        deployment(6, status="Abandoned"),
        deployment(40),  # started after the approval began to wait
        run_of("Synth", "Succeeded", 7, category="Build", provider="CodeBuild"),
        run_of("Source", "Succeeded", 0, category="Source", provider="S3"),
        run_of("EvaluationGate", "Succeeded", 8, category="Test", provider="CodeBuild"),
        run_of("ProdApproval", "Failed", 9, "run-earlier", category="Approval", provider="Manual"),
    )
    assert before(*left_out) == () and before(*left_out, first) == (first,)
    # A deployment of another provider counts, and so does one whose start the list does not say.
    other = deployment(10, provider="ECS", mode=None, stack=None, action="DeployService")
    untimed = dataclasses.replace(deployment(11), started=None)
    assert before(other, untimed) == (untimed, other)
    # It cannot be told: the list was cut, the approval is not in it or has no start, or an action
    # that succeeded before the approval does not say what kind it is.
    assert before(first, complete=False) is None
    assert release.deployments_before(release.ActionRuns((first,)), None) is None
    unstarted = dataclasses.replace(APPROVAL_RUN, started=None)
    assert release.deployments_before(release.ActionRuns((first, unstarted)), unstarted) is None
    assert before(first, run_of("Mystery", "Succeeded", 12)) is None
    # Twin: an action of no stated kind that did not succeed, or that started later, hides nothing.
    assert before(first, run_of("Mystery", "Failed", 12), run_of("Mystery", "Succeeded", 50)) == (first,)


def test_how_the_deployments_are_said():
    production, nonproduction = frozenset({PROD_ACCOUNT}), frozenset({NONPROD_ACCOUNT})

    def said(*found: release.ActionRun, prod: frozenset[str] = production) -> list[str] | None:
        return release_mapper.deployed_before(tuple(found), prod, nonproduction)

    assert release_mapper.deployed_before(None, production, nonproduction) is None
    assert said() == [] and said(prod=frozenset()) == []
    # Deployments preceded the approval and the portal knows no production account: not known, never "none".
    assert said(deployment(1), prod=frozenset()) is None
    # A role whose account could not be read: the deployment cannot be placed, so nothing is said.
    assert said(deployment(1), deployment(2, account=None, own_role=False)) is None
    # A deployment in another account is not in production, and is not listed.
    assert said(deployment(1, account=NONPROD_ACCOUNT)) == []
    assert said(deployment(1, account=NONPROD_ACCOUNT), deployment(2)) == [
        "In stage Roles, the deployment action stack-2.Deploy succeeded in the account of the Workstream's "
        "production cell: AWS CloudFormation stack stack-2."
    ]
    # The same action that succeeded twice in one execution is said once.
    assert len(said(deployment(1), deployment(1))) == 1
    # More than the page is given at once: the first twenty, and how many more.
    many = said(*(deployment(minute) for minute in range(25)))
    assert len(many) == release_mapper.MAX_DEPLOYED_BEFORE + 1
    assert many[-1] == release_mapper.DEPLOYED_MORE.format(count=5) and many[0].endswith("stack stack-0.")
    # A name is shown as plain text of a bounded length, whatever the pipeline holds.
    odd = deployment(1, action="a<b>\n" + "x" * 300, stack=None, provider="S3")
    (sentence,) = said(odd)
    assert "<" not in sentence and "\n" not in sentence and len(sentence) <= 500
    for each in (*many, sentence):
        assert "\u2014" not in each and "\u2013" not in each and not re.search(r"[0-9]{12}", each)


def test_which_account_is_production_is_said_by_the_agents_own_workstream():
    cells = config.load_settings(BASE_ENV).cells
    travel = next(cell for cell in cells if cell.agent_id == "travel-agent")
    prod = dataclasses.replace(travel, environment="prod", account_id="666666666666")
    foreign = dataclasses.replace(prod, tenant_id="ws9", account_id="888888888888")
    everything = (*cells, prod, foreign)
    assert release.workstream_accounts(everything, "ws1", "travel-agent") == (
        frozenset({"666666666666"}),
        frozenset({travel.account_id}),
    )
    # A cell of another tenant that names the same agent id, or the same pipeline, says nothing about this one.
    assert foreign.pipeline_name == travel.pipeline_name
    assert release.workstream_accounts(everything, "ws9", "travel-agent") == (frozenset({"888888888888"}), frozenset())
    assert release.workstream_accounts(cells, "ws1", "travel-agent") == (frozenset(), frozenset({travel.account_id}))
    assert release.workstream_accounts(cells, "nobody", "nothing") == (frozenset(), frozenset())
