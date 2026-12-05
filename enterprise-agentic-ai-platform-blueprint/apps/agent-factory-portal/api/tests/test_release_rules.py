# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0
"""Release approval, the pure part: the rules REL-01 to REL-05, what a pipeline's state says, and what a release reads.

Every refusal has its positive twin beside it.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import inspect
import json
import re
import uuid
from pathlib import Path
from typing import Any

import boto3
import pytest
from botocore.exceptions import ClientError, ParamValidationError
from botocore.stub import Stubber

from portal_api import authorities, release
from portal_api.actions import audit_writer
from portal_api.actions import release as release_calls
from portal_api.actions.engine import rule_of
from portal_api.aws import audit as audit_reader
from portal_api.aws import pipeline_state, pipelines
from portal_api.config import RELEASE_APPROVER_ROLE, ConfigError, load_settings
from portal_api.models.portal import AuditEvent
from portal_api.models.release import ReleaseDecisionInput
from tests.conftest import BASE_ENV, CELL_ACCOUNT, OTHER_ACCOUNT, REGION
from tests.fakes import FakeDynamo
from tests.release_fakes import (
    ASSETS_HOLD,
    HAND_OFF,
    FakeCodePipeline,
    blueprint_stages,
    other_approvals,
    workload_stages,
)

TABLE = BASE_ENV["PORTAL_AUDIT_TABLE"]
API = Path(__file__).resolve().parents[1]
EXECUTION = "0a1b2c3d-0000-4000-8000-00000000000a"
OTHER_EXECUTION = "0a1b2c3d-0000-4000-8000-00000000000b"
APPROVAL_RUN = "0a1b2c3d-0000-4000-8000-0000000000aa"  # the action execution of an approval that waits
GATE_OK = release.GateRun(found=True, status="Succeeded")


def decide(**overrides: Any) -> release.ReleaseDecision:
    """One approval that every rule lets through, with whatever a test changes."""
    values: dict[str, Any] = {
        "action": "approve",
        "role": "approver",
        "principal_id": "ann-1",
        "pipeline_tenants": {"ws1"},
        "held_tenants": ("ws1",),
        "holds_all_tenants": False,
        "waiting_execution_id": EXECUTION,
        "reviewed_execution_id": EXECUTION,
        "approved_proposers": frozenset(),
        "has_gate": True,
        "gate": GATE_OK,
        "evidence_attested": False,
        # The pipeline's declaration was read, and it asks for no release receipt with the approval.
        "needs_receipt": False,
    }
    values.update(overrides)
    return release.evaluate(**values)


# --- REL-01: the role, and the tenants of the pipeline ---------------------------------------------------


@pytest.mark.parametrize(
    ("role", "may"),
    [
        ("approver", True),
        ("security", True),
        ("platform", True),
        ("sre", False),
        ("finops", False),
        ("developer", False),
        ("readonly", False),
    ],
)
def test_which_role_may_decide_a_release(role, may):
    for action in release.ACTIONS:
        decision = decide(role=role, action=action)
        assert decision.allowed is may
        if not may:
            assert decision.status == 403 and "REL-01-N" in decision.reason and f"'{role}'" in decision.reason
    assert (role in authorities.RELEASE_APPROVER_ROLES) is may
    # The roles are those that decide a registration, not those that release a contained Runtime.
    assert authorities.RELEASE_APPROVER_ROLES == authorities.APPROVER_ROLES != authorities.RELEASE_ROLES


def test_the_caller_holds_every_tenant_of_the_pipeline():
    refused = decide(held_tenants=("ws2",))
    assert (refused.allowed, refused.status) == (False, 403) and "REL-01-N" in refused.reason
    assert decide(held_tenants=("ws1", "ws2")).allowed  # twin: the tenant is among those held
    # A pipeline that cells of two tenants name: one of the two is not enough, both are.
    shared = {"ws1", "ws2"}
    assert "REL-01-N" in decide(pipeline_tenants=shared, held_tenants=("ws1",)).reason
    assert "REL-01-N" in decide(pipeline_tenants=shared, held_tenants=("ws2",)).reason
    assert decide(pipeline_tenants=shared, held_tenants=("ws2", "ws1")).allowed
    # platform holds every tenant, and no other role does by its role alone.
    assert decide(role="platform", pipeline_tenants=shared, held_tenants=(), holds_all_tenants=True).allowed
    assert not decide(role="security", pipeline_tenants=shared, held_tenants=()).allowed
    # A pipeline no cell names has no tenant: that is a mistake, and it is refused for everybody.
    nobody = decide(role="platform", pipeline_tenants=frozenset(), holds_all_tenants=True)
    assert not nobody.allowed and "fail closed" in nobody.reason
    # The refusal names no tenant and no pipeline.
    assert "ws1" not in refused.reason and "ws2" not in refused.reason


def test_the_rules_fail_closed_on_what_they_do_not_know():
    assert not decide(action="override").allowed and "unknown action" in decide(action="override").reason
    assert not decide(principal_id="").allowed and not decide(role="").allowed
    assert decide().allowed  # twin


# --- REL-02: an approval waits, and it is the one that was reviewed --------------------------------------


def test_a_decision_is_about_the_execution_that_was_reviewed():
    for action in release.ACTIONS:
        nothing = decide(action=action, waiting_execution_id=None)
        assert (nothing.allowed, nothing.status, nothing.reason) == (False, 409, release.NOTHING_WAITS)
        another = decide(action=action, reviewed_execution_id=OTHER_EXECUTION)
        assert (another.allowed, another.status, another.reason) == (False, 409, release.ANOTHER_EXECUTION)
        cannot = decide(action=action, waiting_execution_id=None, undecidable=True)
        assert (cannot.allowed, cannot.status, cannot.reason) == (False, 409, release.NOT_DECIDABLE)
        assert not decide(action=action, reviewed_execution_id="").allowed
        assert decide(action=action).allowed  # twin: the execution that waits is the one that was reviewed
    for reason in (release.NOTHING_WAITS, release.ANOTHER_EXECUTION, release.NOT_DECIDABLE, release.ANSWERED_MEANWHILE):
        assert "REL-02-N" in reason
    # Neither execution id is in a refusal: one of them is the caller's own words.
    assert EXECUTION not in decide(reviewed_execution_id=OTHER_EXECUTION).reason
    assert OTHER_EXECUTION not in decide(reviewed_execution_id=OTHER_EXECUTION).reason


# --- REL-03: the proposer of an approved change does not approve its release ------------------------------


def test_the_proposer_of_an_approved_change_cannot_approve_and_may_reject():
    refused = decide(approved_proposers=frozenset({"ann-1", "someone-else"}))
    assert (refused.allowed, refused.status, refused.reason) == (False, 403, release.PROPOSER_REFUSED)
    assert "REL-03-N" in refused.reason and "30 days" in refused.reason
    # Twins: the same person rejects, and another person approves.
    assert decide(action="reject", approved_proposers=frozenset({"ann-1"})).allowed
    assert decide(principal_id="ann-3", approved_proposers=frozenset({"ann-1"})).allowed
    # The platform role does not bypass it.
    platform = {"role": "platform", "holds_all_tenants": True, "held_tenants": ()}
    assert not decide(principal_id="pat-1", approved_proposers=frozenset({"pat-1"}), **platform).allowed
    assert decide(principal_id="pat-1", approved_proposers=frozenset({"ann-1"}), **platform).allowed


def test_who_proposed_must_be_known_before_an_approval_is_taken():
    unknown = decide(approved_proposers=None)
    assert (unknown.allowed, unknown.status, unknown.reason) == (False, 409, release.PROPOSERS_NOT_KNOWN)
    assert "REL-03-N" in unknown.reason
    # Twins: nobody proposed anything, and a rejection needs none of it.
    assert decide(approved_proposers=frozenset()).allowed
    assert decide(action="reject", approved_proposers=None).allowed


# --- REL-04: the evaluation gate of the execution, or the attestation ------------------------------------


@pytest.mark.parametrize("status", ["Failed", "InProgress", "Abandoned", None])
def test_an_approval_needs_the_evaluation_gate_of_the_execution_to_have_succeeded(status):
    refused = decide(gate=release.GateRun(found=True, status=status))
    assert (refused.allowed, refused.status) == (False, 403) and "REL-04-N" in refused.reason
    assert (status or "not known") in refused.reason
    # An attestation never stands in for a gate that did not succeed.
    assert not decide(gate=release.GateRun(found=True, status=status), evidence_attested=True).allowed
    # Twins: the same execution can be rejected, and with the gate succeeded it can be approved.
    assert decide(action="reject", gate=release.GateRun(found=True, status=status)).allowed
    assert decide(gate=GATE_OK).allowed


def test_a_gate_that_did_not_run_or_was_not_read_stops_an_approval():
    absent = decide(gate=release.GateRun(found=False))
    assert (absent.allowed, absent.status, absent.reason) == (False, 403, release.GATE_DID_NOT_RUN)
    for not_read in (None, release.GateRun(found=True, status="Succeeded", complete=False)):
        refused = decide(gate=not_read)
        assert (refused.allowed, refused.status, refused.reason) == (False, 409, release.GATE_NOT_READ)
        assert decide(action="reject", gate=not_read).allowed  # twin
    assert not release.GateRun(found=True, status="Succeeded", complete=False).succeeded
    assert GATE_OK.succeeded and not release.GateRun(found=False).succeeded


def test_a_pipeline_without_a_gate_is_approved_only_with_the_attestation():
    refused = decide(has_gate=False, gate=None)
    assert (refused.allowed, refused.status, refused.reason) == (False, 403, release.NOT_ATTESTED)
    assert "REL-04-N" in refused.reason and "evidence_attested" in refused.reason
    attested = decide(has_gate=False, gate=None, evidence_attested=True)  # twin
    assert attested.allowed and "evidence attested" in attested.reason and "REL-04-P" in attested.reason
    # A rejection needs no attestation.
    assert decide(action="reject", has_gate=False, gate=None).allowed


# --- REL-05: a pipeline that takes its production approval only with a release receipt -------------------


def test_a_pipeline_that_takes_its_approval_only_with_a_receipt_is_not_approved_and_can_be_rejected():
    refused = decide(needs_receipt=True)
    assert (refused.allowed, refused.status, refused.reason) == (False, 403, release.RECEIPT_REQUIRED)
    assert decide(needs_receipt=False).allowed  # twin: a pipeline that asks for no receipt
    # It is the pipeline that refuses, so it refuses everybody who may decide: every role, and the
    # platform role with every tenant.
    for role in sorted(authorities.RELEASE_APPROVER_ROLES):
        assert decide(role=role, needs_receipt=True).reason == release.RECEIPT_REQUIRED
        assert decide(role=role, needs_receipt=False).allowed  # twin
    assert decide(role="platform", held_tenants=(), holds_all_tenants=True, needs_receipt=True).status == 403
    # A rejection is what it is in every pipeline: the rule is not asked of it.
    assert decide(action="reject", needs_receipt=True).allowed
    # The refusal sends nobody to the pipeline's console to approve there, and names no person.
    assert "console" not in release.RECEIPT_REQUIRED.lower() and "ann-1" not in refused.reason
    assert release.RECEIPT_REQUIRED.endswith("a rejection can (REL-05-N)")
    # Neither the evidence that was attested nor a gate that succeeded stands in for the receipt.
    assert decide(needs_receipt=True, evidence_attested=True, has_gate=False).reason == release.RECEIPT_REQUIRED


def test_a_pipeline_of_which_that_is_not_known_is_not_approved_either():
    not_known = decide(needs_receipt=None)
    assert (not_known.allowed, not_known.status, not_known.reason) == (False, 409, release.RECEIPT_NOT_KNOWN)
    assert decide(action="reject", needs_receipt=None).allowed  # a rejection stays open
    # Left out, it is not known: a caller that forgets to say it gets no approval.
    facts = {
        "action": "approve",
        "role": "approver",
        "principal_id": "ann-1",
        "pipeline_tenants": {"ws1"},
        "held_tenants": ("ws1",),
        "holds_all_tenants": False,
        "waiting_execution_id": EXECUTION,
        "reviewed_execution_id": EXECUTION,
        "approved_proposers": frozenset(),
        "has_gate": True,
        "gate": GATE_OK,
    }
    assert release.evaluate(**facts).reason == release.RECEIPT_NOT_KNOWN
    assert release.evaluate(**facts, needs_receipt=False).allowed  # twin: said, and no receipt is asked for
    assert release.evaluate(**{**facts, "action": "reject"}).allowed
    # The rule on its own.
    assert release.receipt_refusal(needs_receipt=False) is None
    assert release.receipt_refusal(needs_receipt=True).reason == release.RECEIPT_REQUIRED
    assert release.receipt_refusal(needs_receipt=None).reason == release.RECEIPT_NOT_KNOWN


def test_the_receipt_rule_is_about_the_pipeline_and_not_about_who_asks():
    """A front end heads a refusal by its rule: this one is about the release, like the gate."""
    assert release.AUTHORITY_RULES == frozenset({"REL-01", "REL-03"})
    for said in (release.RECEIPT_REQUIRED, release.RECEIPT_NOT_KNOWN):
        assert release.refusal_rule(said) == "REL-05-N" == rule_of(said)
        assert release.refusal_rule(said)[:6] not in release.AUTHORITY_RULES
    # It comes before the two rules about the person, so the proposer of an approved change is
    # told what holds for everybody, and after the two that say who has a part in the release.
    proposer = {"approved_proposers": frozenset({"ann-1"}), "needs_receipt": True}
    assert decide(**proposer).reason == release.RECEIPT_REQUIRED
    assert "REL-03-N" in decide(**{**proposer, "needs_receipt": False}).reason  # twin
    failed = {"gate": release.GateRun(found=True, status="Failed"), "needs_receipt": True}
    assert decide(**failed).reason == release.RECEIPT_REQUIRED
    assert "REL-04-N" in decide(**{**failed, "needs_receipt": False}).reason  # twin
    assert "REL-01-N" in decide(role="developer", needs_receipt=True).reason
    assert "REL-02-N" in decide(waiting_execution_id=None, needs_receipt=True).reason
    assert "REL-02-N" in decide(reviewed_execution_id=OTHER_EXECUTION, needs_receipt=True).reason


def _declaration(*stages: tuple[str, list[dict[str, Any]]]) -> dict[str, Any]:
    """An answer of ``GetPipeline`` with these stages, each a name and its actions."""
    declared = [{"name": name, "actions": actions} for name, actions in stages]
    return {"pipeline": {"name": "p", "stages": declared, "version": 3, "pipelineType": "V2"}, "metadata": {}}


def _build(name: str, variables: Any = None, **settings: Any) -> dict[str, Any]:
    """An AWS CodeBuild action as the service declares one, with these environment variables when any are given."""
    configuration: dict[str, Any] = {"ProjectName": f"{name}Project", **settings}
    if variables is not None:
        configuration["EnvironmentVariables"] = variables if isinstance(variables, str) else json.dumps(variables)
    return {
        "name": name,
        "actionTypeId": {"category": "Build", "owner": "AWS", "provider": "CodeBuild", "version": "1"},
        "runOrder": 3,
        "configuration": configuration,
    }


def _variable(name: str) -> dict[str, str]:
    return {"name": name, "type": "PLAINTEXT", "value": "#{codepipeline.PipelineExecutionId}"}


APPROVAL = {
    "name": "ProdGatewayApproval",
    "actionTypeId": {"category": "Approval", "provider": "Manual"},
    "runOrder": 2,
}
MARKER = [_variable("CANARY_PIPELINE_EXECUTION_ID")]


def test_a_pipeline_with_the_managed_canary_is_told_by_its_declaration():
    """True: the stage Prod has an action CanaryDeploy whose environment variables name the execution id."""
    canary = _declaration(
        ("Source", []), ("Prod", [APPROVAL, _build("CanaryDeploy", MARKER), _build("CanarySoak", MARKER)])
    )
    assert release.declares_receipt(canary) is True
    # Beside other variables, in any place of the list.
    among = [_variable("CANARY_PERCENT"), *MARKER, _variable("OTHER")]
    assert release.declares_receipt(_declaration(("Prod", [_build("CanaryDeploy", among)]))) is True
    # The names are the ones the pipeline's source and the stack use, and this module holds them once.
    assert (release.RECEIPT_ACTION, release.RECEIPT_VARIABLE) == ("CanaryDeploy", "CANARY_PIPELINE_EXECUTION_ID")
    assert release.ENVIRONMENT_SETTING == "EnvironmentVariables" and release.APPROVAL_STAGE == "Prod"


@pytest.mark.parametrize(
    ("case", "stages"),
    [
        ("the canary step with no environment variables", (("Prod", [APPROVAL, _build("CanaryDeploy")]),)),
        ("the canary step with other variables", (("Prod", [_build("CanaryDeploy", [_variable("CANARY_PERCENT")])]),)),
        ("the canary step with an empty list", (("Prod", [_build("CanaryDeploy", [])]),)),
        ("no canary step", (("Prod", [APPROVAL, _build("Deploy")]),)),
        (
            "an action of that name in another stage",
            (("Canary", [_build("CanaryDeploy", MARKER)]), ("Prod", [APPROVAL])),
        ),
        (
            "the variable on another action",
            (("Prod", [APPROVAL, _build("CanarySoak", MARKER), _build("CanaryDeploy")]),),
        ),
        ("a name that differs in case", (("Prod", [_build("canarydeploy", MARKER)]),)),
        (
            "a variable that differs in case",
            (("Prod", [_build("CanaryDeploy", [_variable("canary_pipeline_execution_id")])]),),
        ),
        ("a stage that differs in case", (("prod", [_build("CanaryDeploy", MARKER)]),)),
        ("no production stage", (("Source", []), ("Build", [_build("Synth")]))),
        ("no stage at all", ()),
        ("an action with no settings", (("Prod", [{"name": "CanaryDeploy", "runOrder": 3}]),)),
    ],
)
def test_a_declaration_that_was_read_and_has_no_such_step_says_so(case, stages):
    assert release.declares_receipt(_declaration(*stages)) is False, case


@pytest.mark.parametrize(
    ("case", "declaration"),
    [
        ("no answer", None),
        ("an answer that is no object", "pipeline"),
        ("an answer with no pipeline", {"metadata": {}}),
        ("a pipeline that is no object", {"pipeline": "p"}),
        ("a pipeline with no stages", {"pipeline": {"name": "p"}}),
        ("stages that are no list", {"pipeline": {"stages": {"Prod": []}}}),
        ("a stage that is no object", {"pipeline": {"stages": ["Prod"]}}),
        ("a stage with no name", {"pipeline": {"stages": [{"actions": []}]}}),
        ("a production stage with no actions", {"pipeline": {"stages": [{"name": "Prod"}]}}),
        ("actions that are no list", {"pipeline": {"stages": [{"name": "Prod", "actions": {}}]}}),
        ("an action that is no object", _declaration(("Prod", ["CanaryDeploy"]))),  # type: ignore[list-item]
        ("an action with no name", _declaration(("Prod", [{"configuration": {}}]))),
        ("settings that are no object", _declaration(("Prod", [{"name": "CanaryDeploy", "configuration": "x"}]))),
        ("variables that are no text", _declaration(("Prod", [_build("CanaryDeploy", EnvironmentVariables=MARKER)]))),
        (
            "variables that are no JSON",
            _declaration(("Prod", [_build("CanaryDeploy", "CANARY_PIPELINE_EXECUTION_ID")])),
        ),
        ("variables that are cut short", _declaration(("Prod", [_build("CanaryDeploy", json.dumps(MARKER)[:-2])]))),
        (
            "variables that are an object",
            _declaration(("Prod", [_build("CanaryDeploy", {"CANARY_PIPELINE_EXECUTION_ID": "x"})])),
        ),
        (
            "a variable that is no object",
            _declaration(("Prod", [_build("CanaryDeploy", ["CANARY_PIPELINE_EXECUTION_ID"])])),
        ),
        ("a variable with no name", _declaration(("Prod", [_build("CanaryDeploy", [{"value": "x"}])]))),
        ("a variable whose name is no text", _declaration(("Prod", [_build("CanaryDeploy", [{"name": 7}])]))),
        ("variables nested too deep to read", _declaration(("Prod", [_build("CanaryDeploy", "[" * 100_000)]))),
    ],
)
def test_a_declaration_that_cannot_be_read_is_not_known_and_never_taken_for_no_canary(case, declaration):
    assert release.declares_receipt(declaration) is None, case
    # Not known refuses an approval exactly as a pipeline that is known to need a receipt, and no rejection.
    assert not decide(needs_receipt=release.declares_receipt(declaration)).allowed
    assert decide(action="reject", needs_receipt=release.declares_receipt(declaration)).allowed


def test_a_variable_list_that_cannot_be_read_is_not_outweighed_by_one_that_can():
    """One part of the declaration that cannot be read leaves the whole not known, whatever the rest says."""
    broken = {"name": "CanaryDeploy", "configuration": "x"}
    assert release.declares_receipt(_declaration(("Prod", [APPROVAL, broken]))) is None
    # A stage that is not the production stage is not looked into: what it holds decides nothing.
    assert (
        release.declares_receipt(_declaration(("Canary", [broken]), ("Prod", [_build("CanaryDeploy", MARKER)]))) is True
    )
    assert release.declares_receipt(_declaration(("Canary", [broken]), ("Prod", [APPROVAL]))) is False


def test_the_declaration_is_read_with_one_request_and_only_the_answer_leaves():
    fake = FakeCodePipeline()
    fake.add("plain")
    fake.add("canary")
    fake.with_managed_canary("canary")
    assert pipeline_state.needs_receipt(fake, "plain") is False
    assert pipeline_state.needs_receipt(fake, "canary") is True
    assert fake.calls == [("get_pipeline", {"name": "plain"}), ("get_pipeline", {"name": "canary"})]
    # What the stand-in declares is what the function is given: stages, actions, and the variables as one text.
    prod = fake.get_pipeline(name="canary")["pipeline"]["stages"][-1]
    step = next(action for action in prod["actions"] if action["name"] == "CanaryDeploy")
    assert prod["name"] == "Prod" and isinstance(step["configuration"]["EnvironmentVariables"], str)
    # A declaration that is there and cannot be read is not known. One that was not returned raises.
    fake.pipelines["canary"].declared = {"pipeline": {"name": "canary"}}
    assert pipeline_state.needs_receipt(fake, "canary") is None
    with pytest.raises(ClientError):
        pipeline_state.needs_receipt(fake, "absent")


class _Asked:
    """A client that takes whatever it is asked with, and keeps it: what a request named is looked at, not assumed."""

    def __init__(self, answer: dict[str, Any]) -> None:
        self.answer, self.calls = answer, []

    def get_pipeline(self, **arguments: Any) -> dict[str, Any]:
        self.calls.append(("get_pipeline", arguments))
        return self.answer

    def get_pipeline_state(self, **arguments: Any) -> dict[str, Any]:
        self.calls.append(("get_pipeline_state", arguments))
        return self.answer


def test_the_declaration_is_asked_for_by_the_name_of_the_pipeline_and_for_no_version():
    """``GetPipeline`` takes a version. Asked for none, it answers with the declaration as it is now.

    A request for a version would answer with a declaration the pipeline no
    longer runs by, and the approval that waits would be judged by it.
    """
    declaration = _declaration(("Prod", [APPROVAL, _build("CanaryDeploy", MARKER)]))
    declaration["pipeline"]["version"] = 9
    for read, answer in (
        (pipeline_state.needs_receipt, True),
        (pipeline_state.declared_receipt, (True, 9)),
    ):
        client = _Asked(declaration)
        assert read(client, "p") == answer
        assert client.calls == [("get_pipeline", {"name": "p"})]
    # Twin: the service model does take a version there, so a request for one would have been served.
    assert set(_sdk_client().meta.service_model.shape_for("GetPipelineInput").members) == {"name", "version"}
    # The state is asked for by the name alone as well, and both readers ask once.
    for read in (pipeline_state.read, pipeline_state.read_for_decision):
        client = _Asked({"pipelineName": "p", "pipelineVersion": 9, "stageStates": []})
        read(client, "p")
        assert client.calls == [("get_pipeline_state", {"name": "p"})]


# --- the version of the pipeline that each answer is of ---------------------------------------------------


@pytest.mark.parametrize(
    ("value", "version"),
    [(1, 1), (4, 4), (10**6, 10**6), (None, None), ("4", None), (4.0, None), (True, None), (False, None), ([4], None)],
)
def test_a_version_is_a_whole_number_and_anything_else_is_none(value, version):
    assert release.structure_version(value) == version
    assert release.version_of_state({"pipelineVersion": value}) == version
    assert release.version_declared({"pipeline": {"version": value}}) == version


def test_an_answer_that_names_no_version_or_is_no_answer_has_none():
    for state in ({}, {"stageStates": []}, None, "p", [1]):
        assert release.version_of_state(state) is None
    for declaration in ({}, {"pipeline": {}}, {"pipeline": "p"}, {"pipeline": None}, None, "p", {"version": 4}):
        assert release.version_declared(declaration) is None
    # As the stand-in gives the two answers, and as the function reads them.
    fake = FakeCodePipeline()
    fake.add("p")
    fake.pipelines["p"].state_version, fake.pipelines["p"].declared_version = 7, 8
    assert pipeline_state.read_for_decision(fake, "p")[2] == 7
    assert pipeline_state.declared_receipt(fake, "p") == (False, 8)
    fake.pipelines["p"].state_version = fake.pipelines["p"].declared_version = None
    assert pipeline_state.read_for_decision(fake, "p")[2] is None
    assert pipeline_state.declared_receipt(fake, "p") == (False, None)


@pytest.mark.parametrize("says", [True, False, None])
def test_what_the_declaration_says_counts_only_for_the_version_whose_state_was_read(says):
    # The same version in both answers: what the declaration says is what counts.
    assert release.receipt_as_declared(says, 4, 4) is says
    assert release.receipt_as_declared(says, 1, 1) is says
    # Another version, or none on either side: not known, whatever the declaration says.
    for of_the_state, declared in ((4, 5), (5, 4), (None, 4), (4, None), (None, None)):
        assert release.receipt_as_declared(says, of_the_state, declared) is None, (of_the_state, declared)
    # Not known refuses an approval by the rule, with the 409 of a declaration that does not tell, and no rejection.
    refused = release.receipt_refusal(needs_receipt=release.receipt_as_declared(says, 4, 5))
    assert (refused.status, refused.reason) == (409, release.RECEIPT_NOT_KNOWN)
    assert not decide(needs_receipt=release.receipt_as_declared(says, 4, 5)).allowed
    assert decide(action="reject", needs_receipt=release.receipt_as_declared(says, 4, 5)).allowed


# --- the order of the rules, and what an allowed decision records ----------------------------------------


def test_the_rules_are_applied_in_their_order_and_the_first_that_fails_decides():
    everything_wrong = {
        "role": "developer",
        "held_tenants": ("ws2",),
        "waiting_execution_id": None,
        "needs_receipt": True,
        "approved_proposers": frozenset({"ann-1"}),
        "gate": release.GateRun(found=True, status="Failed"),
    }
    assert "REL-01-N" in decide(**everything_wrong).reason and "role" in decide(**everything_wrong).reason
    everything_wrong["role"] = "approver"
    assert decide(**everything_wrong).reason == release.TENANT_REFUSED
    everything_wrong["held_tenants"] = ("ws1",)
    assert "REL-02-N" in decide(**everything_wrong).reason
    everything_wrong["waiting_execution_id"] = EXECUTION
    # The third: the pipeline takes no approval from the portal. The proposer is told that, and
    # not that the proposer may not approve.
    assert decide(**everything_wrong).reason == release.RECEIPT_REQUIRED
    everything_wrong["needs_receipt"] = None
    assert decide(**everything_wrong).reason == release.RECEIPT_NOT_KNOWN
    everything_wrong["needs_receipt"] = False
    assert "REL-03-N" in decide(**everything_wrong).reason
    everything_wrong["approved_proposers"] = frozenset()
    assert "REL-04-N" in decide(**everything_wrong).reason
    everything_wrong["gate"] = GATE_OK
    assert decide(**everything_wrong).allowed


def test_an_allowed_decision_names_each_rule_that_held():
    approved = decide().reason
    for rule in ("REL-01-P", "REL-02-P", "REL-03-P", "REL-04-P", "REL-05-P"):
        assert rule in approved
    assert approved.startswith("approval of the production release") and "evaluation gate" in approved
    rejected = decide(action="reject").reason
    assert rejected.startswith("rejection of the production release")
    assert "REL-01-P" in rejected and "REL-02-P" in rejected and "REL-03" not in rejected and "REL-04" not in rejected
    assert "REL-05" not in rejected and "receipt" not in rejected  # the rule is not asked of a rejection
    # No refusal and no allowed reason carries a dash that is not a hyphen.
    texts = [value for name, value in vars(release).items() if name.isupper() and isinstance(value, str)]
    assert len(texts) > 12 and all(
        "\u2014" not in said and "\u2013" not in said for said in (*texts, approved, rejected)
    )


# --- what a pipeline's state says ------------------------------------------------------------------------


def state_of(pipeline: FakeCodePipeline, name: str = "p") -> dict[str, Any]:
    return pipeline.get_pipeline_state(name=name)


def test_an_approval_that_waits_is_read_from_the_state_without_its_token():
    service = FakeCodePipeline()
    service.add("p")
    assert release.approval_state(state_of(service)) == release.ApprovalState(None, False, True)  # nothing ran yet
    execution = service.start("p")
    state = state_of(service)
    found = release.approval_state(state)
    # The state holds no time for an approval that still waits (measured on a deployed pipeline):
    # what it names is the approval's own action execution, by which its start is found.
    assert found.waiting == release.Waiting("Prod", "ProdApproval", execution, None, service.approval("p").run_id)
    assert (found.undecidable, found.has_gate) == (False, True)
    token = service.approval("p").token
    assert token and release.approval_token(state, found.waiting) == token
    # Nothing that is kept or shown of the state holds the token.
    assert token not in repr(found) and token not in json.dumps(found.waiting.__dict__)
    # The other production approval name is read the same way.
    service.add("g", workload_stages("ProdGatewayApproval", gate=False))
    service.start("g")
    gateway = release.approval_state(state_of(service, "g"))
    assert (gateway.waiting.action, gateway.has_gate) == ("ProdGatewayApproval", False)


def test_an_approval_that_is_answered_no_longer_waits():
    service = FakeCodePipeline()
    service.add("p")
    service.start("p")
    token = service.approval("p").token
    service.put_approval_result(
        pipelineName="p",
        stageName="Prod",
        actionName="ProdApproval",
        result={"status": "Approved", "summary": "ok"},
        token=token,
    )
    assert release.approval_state(state_of(service)).waiting is None


def test_only_the_production_approval_counts():
    """An approval that waits in another stage, or under another name, is not the one the portal decides.

    It is not taken for the production approval and not for one that cannot
    be decided. It is read as a pause, which says where the pipeline waits.
    """
    stages = (("RegistryRoles", ("GatewayPermissionReady",)), ("Prod", ("EvaluationGate", "ProdApproval")))
    service = FakeCodePipeline()
    service.add("p", stages)
    service.pipelines["p"].executions.append(_execution("e-1", "RegistryRoles"))
    service.run("p", "e-1", "RegistryRoles", "GatewayPermissionReady", "InProgress")
    assert service.pipelines["p"].runs[-1].token  # it does wait, with a token
    # The stage names an execution that is no execution id: the pause is read, and names none.
    hand_off = release.Pause("RegistryRoles", "GatewayPermissionReady", None, None)
    assert release.approval_state(state_of(service)) == release.ApprovalState(None, False, True, (hand_off,))
    # A manual approval of another name in the production stage.
    service.add("q", (("Prod", ("SecurityReviewApproval",)),))
    service.pipelines["q"].executions.append(_execution(EXECUTION, "Prod"))
    service.run("q", EXECUTION, "Prod", "SecurityReviewApproval", "InProgress")
    review = release.Pause("Prod", "SecurityReviewApproval", EXECUTION, None)
    assert release.approval_state(state_of(service, "q")) == release.ApprovalState(None, False, False, (review,))
    # And a stage of another name that holds an action of the right one.
    service.add("r", (("Staging", ("ProdApproval",)),))
    service.pipelines["r"].executions.append(_execution(EXECUTION, "Staging"))
    service.run("r", EXECUTION, "Staging", "ProdApproval", "InProgress")
    staged = release.Pause("Staging", "ProdApproval", EXECUTION, None)
    assert release.approval_state(state_of(service, "r")) == release.ApprovalState(None, False, False, (staged,))
    # No token is handed out for any of the three.
    for name in ("p", "q", "r"):
        assert pipeline_state.read_for_decision(service, name)[1] is None


def _execution(execution_id: str, stage: str) -> Any:
    from tests.release_fakes import T0, Execution

    return Execution(execution_id, "InProgress", T0, "rev", "summary", stage)


def test_an_approval_that_cannot_be_decided_here_is_said_and_not_taken_for_none():
    # A pipeline that runs its executions in parallel: an approval is in progress, and no token is given.
    service = FakeCodePipeline()
    service.add("p", parallel=True)
    service.start("p")
    assert release.approval_state(state_of(service)) == release.ApprovalState(None, True, True)
    # Two production approvals in progress at once.
    service.add("two", (("Prod", ("ProdGatewayApproval", "ProdApproval")),))
    service.start("two")
    assert release.approval_state(state_of(service, "two")) == release.ApprovalState(None, True, False)
    # A token that is not one, and a stage that names no execution.
    service.add("odd")
    service.start("odd")
    state = state_of(service, "odd")
    prod = next(stage for stage in state["stageStates"] if stage["stageName"] == "Prod")
    approval = next(action for action in prod["actionStates"] if action["actionName"] == "ProdApproval")
    for broken in ("not-a-token", "", None, 7):
        approval["latestExecution"]["token"] = broken
        assert release.approval_state(state) == release.ApprovalState(None, True, True), broken
    approval["latestExecution"]["token"] = str(uuid.uuid4())
    assert release.approval_state(state).waiting is not None  # twin
    del prod["latestExecution"]
    assert release.approval_state(state) == release.ApprovalState(None, True, True)


def test_a_state_of_any_shape_is_read_without_an_error():
    for state in (
        {},
        None,
        [],
        {"stageStates": None},
        {"stageStates": "Prod"},
        {"stageStates": ["x", {"stageName": "Prod", "actionStates": [None, 3]}]},
        {"stageStates": [{"stageName": "Prod", "latestExecution": "e", "actionStates": "ProdApproval"}]},
        {
            "stageStates": [
                {"stageName": "Prod", "actionStates": [{"actionName": "ProdApproval", "latestExecution": 1}]}
            ]
        },
    ):
        assert release.approval_state(state) == release.ApprovalState(None, False, False), state
    # An approval that is in progress in a stage whose own execution is not said: it cannot be decided here.
    odd = {"stageStates": [{"stageName": "Prod", "latestExecution": "e", "actionStates": [_waiting_action()]}]}
    assert release.approval_state(odd) == release.ApprovalState(None, True, False)
    gate_elsewhere = {"stageStates": [{"stageName": "Nonprod", "actionStates": [{"actionName": "EvaluationGate"}]}]}
    assert release.approval_state(gate_elsewhere).has_gate is True
    assert release.GATE_ACTION == pipelines.EVALUATION_GATE_ACTION


def _waiting_action() -> dict[str, Any]:
    return {"actionName": "ProdApproval", "latestExecution": {"status": "InProgress", "token": str(uuid.uuid4())}}


# --- a pipeline that is paused at a manual approval the portal does not decide ---------------------------

# The blueprint's Workload pipeline of a generated agent with a Tool Gateway, a Runtime and Memory,
# and its manual approvals that are not the production approval, as (stage, action), in its order.
GENERATED = blueprint_stages("ws1", "orders", gateway=True, evaluation=True)
OTHER_APPROVALS = other_approvals(GENERATED)
BY_STEP = [action.rsplit(".", 1)[-1] for _stage, action in OTHER_APPROVALS]


def test_the_pipeline_of_a_generated_agent_stops_at_five_manual_approvals_beside_its_production_approval():
    assert OTHER_APPROVALS == (
        ("Assets", "AssetsQualifiedBeforeRegistryRoles"),
        ("RegistryRoles", "AgenticAI-ws1-orders-prod-RegistryRoles.ProdRegistryRolesPlanReview"),
        ("RegistryRoles", "GatewayPermissionReady"),
        ("Prod", "AgenticAI-ws1-orders-prod-ToolGateway.ProdToolGatewayPlanReview"),
        ("Prod", "AgenticAI-ws1-orders-prod-RuntimeMemory.ProdRuntimeMemoryPlanReview"),
    )
    assert (ASSETS_HOLD, HAND_OFF) == (OTHER_APPROVALS[0][1], OTHER_APPROVALS[2][1])
    # The two in the stage Prod follow the production approval: an execution reaches them once it was approved.
    prod = dict(GENERATED)["Prod"]
    assert prod.index("ProdGatewayApproval") < min(prod.index(action) for stage, action in OTHER_APPROVALS[3:])
    # The pipelines without a generated agent have the hand-off alone, or none.
    assert other_approvals(blueprint_stages("ws1", "orders", gateway=True)) == (("RegistryRoles", HAND_OFF),)
    assert other_approvals(blueprint_stages("ws1", "orders", gateway=False)) == ()
    # None of these names is written in the portal's code: they are read from the pipeline's state.
    code = "".join(path.read_text(encoding="utf-8") for path in sorted((API / "portal_api").rglob("*.py")))
    assert len(code) > 1_000_000
    for name in ("AssetsQualified", "GatewayPermissionReady", "PlanReview"):
        assert name not in code, name
    assert 'APPROVAL_ACTIONS = ("ProdGatewayApproval", "ProdApproval")' in code  # twin: the two it does decide


@pytest.mark.parametrize(("stage", "action"), OTHER_APPROVALS, ids=BY_STEP)
def test_a_pause_at_each_of_them_is_read_from_the_state_with_its_stage_and_its_action(stage, action):
    service = FakeCodePipeline()
    service.add("p", GENERATED)
    assert release.approval_state(state_of(service)) == release.ApprovalState(None, False, True)  # nothing ran yet
    service.pause_at("p", stage, action, EXECUTION)
    state = state_of(service)
    found = release.approval_state(state)
    assert found == release.ApprovalState(None, False, True, (release.Pause(stage, action, EXECUTION, None),), 0)
    # The pipeline does hold a token for it. It is in nothing that was read, and none is handed out.
    token = service.waiting_at("p", stage, action).token
    assert token and token in json.dumps(state, default=str)
    assert token not in repr(found) and token not in repr(pipeline_state.read(service, "p"))
    assert pipeline_state.read_for_decision(service, "p") == (found, None, 1)
    assert release.approval_token(state, release.Waiting(stage, action, EXECUTION, None)) is None
    # Once it was answered in the pipeline, nothing is paused there.
    answered = service.waiting_at("p", stage, action)
    answered.status, answered.token = "Succeeded", None
    assert release.approval_state(state_of(service)) == release.ApprovalState(None, False, True)


@pytest.mark.parametrize(("stage", "action"), OTHER_APPROVALS, ids=BY_STEP)
def test_a_production_approval_that_waits_is_read_as_before_beside_a_pause(stage, action):
    """With a production approval waiting at the same time: that one waits, and its token is the one handed out."""
    service = FakeCodePipeline()
    service.add("p", GENERATED)
    ahead = service.start("p", OTHER_EXECUTION)
    alone = release.approval_state(state_of(service))
    assert alone.waiting == release.Waiting("Prod", "ProdGatewayApproval", ahead, None, service.approval("p").run_id)
    assert alone.pauses == ()
    if stage != "Prod":
        # A later execution is paused in a stage before the one that holds the production approval.
        service.pause_at("p", stage, action, EXECUTION)
        state, paused = state_of(service), EXECUTION
    else:
        # A stage holds one execution, and these two reviews follow the production approval in it:
        # the pipeline service does not show both at once. A state that did is read the same way.
        state, paused = state_of(service), ahead
        prod = next(part for part in state["stageStates"] if part["stageName"] == "Prod")
        review = next(part for part in prod["actionStates"] if part["actionName"] == action)
        review["latestExecution"] = {"status": "InProgress", "token": str(uuid.uuid4())}
    found = release.approval_state(state)
    assert (found.waiting, found.undecidable, found.has_gate) == (alone.waiting, False, True)
    assert found.pauses == (release.Pause(stage, action, paused, None),)
    assert release.approval_token(state, found.waiting) == service.approval("p").token
    # What may be decided is what it is without the pause: the production approval, for its own execution.
    facts = {"pauses": found.pauses, "pauses_more": found.pauses_more}
    assert decide(waiting_execution_id=ahead, reviewed_execution_id=ahead, **facts).allowed
    assert decide(waiting_execution_id=ahead, reviewed_execution_id=ahead, **facts).reason == decide().reason
    assert decide(waiting_execution_id=ahead, **facts).reason == release.ANOTHER_EXECUTION


def test_two_pauses_at_once_are_both_read_in_the_order_of_the_pipelines_stages():
    service = FakeCodePipeline()
    service.add("p", GENERATED)
    service.pause_at("p", "RegistryRoles", HAND_OFF, OTHER_EXECUTION)  # the execution that is further along
    service.pause_at("p", "Assets", ASSETS_HOLD, EXECUTION)
    found = release.approval_state(state_of(service))
    assert (found.waiting, found.undecidable, found.pauses_more) == (None, False, 0)
    assert found.pauses == (
        release.Pause("Assets", ASSETS_HOLD, EXECUTION, None),
        release.Pause("RegistryRoles", HAND_OFF, OTHER_EXECUTION, None),
    )
    assert release.nothing_waits(found.pauses) == (
        "no production approval of this agent's pipeline waits for a decision; the pipeline is paused at the manual "
        "approval AssetsQualifiedBeforeRegistryRoles in stage Assets and the manual approval GatewayPermissionReady "
        "in stage RegistryRoles, which are answered in the pipeline and not in the portal (REL-02-N)"
    )
    # Two in one stage, which a pipeline can run side by side, are two pauses as well.
    side_by_side = {
        "stageStates": [
            {
                "stageName": "Checks",
                "latestExecution": {"pipelineExecutionId": EXECUTION, "status": "InProgress"},
                "actionStates": [_paused("Legal"), {"actionName": "Scan"}, _paused("Finance")],
            }
        ]
    }
    assert release.approval_state(side_by_side).pauses == (
        release.Pause("Checks", "Legal", EXECUTION, None),
        release.Pause("Checks", "Finance", EXECUTION, None),
    )


def _paused(action: Any, **more: Any) -> dict[str, Any]:
    """A manual approval that waits, as the state shows one: in progress, with a token."""
    return {"actionName": action, "latestExecution": {"status": "InProgress", "token": str(uuid.uuid4()), **more}}


def _stage(name: Any, *actions: dict[str, Any], execution: Any = EXECUTION) -> dict[str, Any]:
    return {"stageName": name, "latestExecution": {"pipelineExecutionId": execution}, "actionStates": list(actions)}


def test_what_marks_a_pause_is_a_run_in_progress_that_holds_a_token_and_the_token_is_not_looked_at():
    def pauses(*actions: dict[str, Any]) -> tuple[release.Pause, ...]:
        return release.approval_state({"stageStates": [_stage("Hold", *actions)]}).pauses

    assert pauses(_paused("Review")) == (release.Pause("Hold", "Review", EXECUTION, None),)
    # In progress without a token is any action that runs: a build, a deployment. It is no pause.
    assert pauses({"actionName": "Build", "latestExecution": {"status": "InProgress"}}) == ()
    # A token on a run that ended is no pause either: the approval was answered.
    for status in ("Succeeded", "Failed", "Abandoned", None):
        assert pauses({"actionName": "Review", "latestExecution": {"status": status, "token": "t"}}) == ()
    # Whatever the token holds, the pause is read the same, and nothing of the token is in what was read.
    for value in ("not-a-token", "", 7777777, str(uuid.uuid4())):
        found = release.approval_state({"stageStates": [_stage("Hold", _paused("Review", token=value))]})
        assert found.pauses == (release.Pause("Hold", "Review", EXECUTION, None),), value
        assert str(value) == "" or str(value) not in repr(found)
    # A pipeline that runs its executions in parallel gives no token in its state: its pause is not seen.
    service = FakeCodePipeline()
    service.add("p", GENERATED, parallel=True)
    service.pause_at("p", "Assets", ASSETS_HOLD)
    assert release.approval_state(state_of(service)) == release.ApprovalState(None, False, True)
    # Twin: the same pipeline with its executions one after the other.
    service.add("q", GENERATED)
    service.pause_at("q", "Assets", ASSETS_HOLD)
    assert [pause.action for pause in release.approval_state(state_of(service, "q")).pauses] == [ASSETS_HOLD]


def test_since_when_a_pause_waits_is_said_only_when_the_state_says_it():
    def since(**more: Any) -> str | None:
        (pause,) = release.approval_state({"stageStates": [_stage("Hold", _paused("Review", **more))]}).pauses
        return pause.since

    # As measured for the production approval: an approval that still waits holds no time. Not known.
    assert since() is None
    # A state that holds one is believed, to the second and in UTC.
    assert since(lastStatusChange=NOW) == "2026-11-30T12:00:00Z"
    plus_two = dt.timezone(dt.timedelta(hours=2))
    assert since(lastStatusChange=dt.datetime(2026, 11, 30, 14, 0, tzinfo=plus_two)) == "2026-11-30T12:00:00Z"
    # Anything that is not a time says nothing.
    for odd in ("2026-11-30T12:00:00Z", "yesterday", 1764504000, None):
        assert since(lastStatusChange=odd) is None, odd
    # No other request is made for it: the read is the one request it was.
    service = FakeCodePipeline()
    service.add("p", GENERATED)
    service.pause_at("p", "Assets", ASSETS_HOLD)
    assert pipeline_state.read(service, "p").pauses[0].since is None
    assert service.operations() == ["get_pipeline_state"]


def test_the_names_and_the_execution_of_a_pause_are_shown_as_names_and_as_an_id_or_not_at_all():
    def read(stage: Any, action: Any, execution: Any = EXECUTION) -> release.Pause:
        (pause,) = release.approval_state({"stageStates": [_stage(stage, _paused(action), execution=execution)]}).pauses
        return pause

    # The characters the pipeline service allows in a name are kept, every one.
    allowed = "AgenticAI-ws1-orders-prod-ToolGateway.Prod_Plan@Review"
    assert read(allowed, allowed) == release.Pause(allowed, allowed, EXECUTION, None)
    # Anything else is dropped, so a name cannot bring a sentence, a line or markup of its own.
    assert read("Hold", "Review (REL-01-N)\n<b>now</b>").action == "ReviewREL-01-Nbnowb"
    assert read("Pro d", "x").stage == "Prod"
    assert len(read("Hold", "a" * 300).action) == release.MAX_NAME == 100
    # A name that is none is said to be none, and the pause is still read.
    for odd in (None, 7, "", "()", ["Review"]):
        assert read("Hold", odd).action == release.NOT_NAMED == "not named"
        assert read(odd, "Review").stage == release.NOT_NAMED
    # An execution is shown when it is an execution id, and never as whatever else the state holds.
    for odd in ("e-1", "", None, 7, EXECUTION.upper(), f"{EXECUTION} and more"):
        assert read("Hold", "Review", odd).execution_id is None, odd
    assert release.approval_state(
        {"stageStates": [{"stageName": "Hold", "actionStates": [_paused("Review")]}]}
    ).pauses == (release.Pause("Hold", "Review", None, None),)


def test_no_more_than_twenty_pauses_are_listed_and_the_rest_are_counted():
    many = {"stageStates": [_stage(f"Stage{at:02d}", _paused(f"Review{at:02d}")) for at in range(25)]}
    found = release.approval_state(many)
    assert (len(found.pauses), found.pauses_more, release.MAX_PAUSES) == (20, 5, 20)
    assert [pause.stage for pause in found.pauses] == [f"Stage{at:02d}" for at in range(20)]
    said = release.nothing_waits(found.pauses, found.pauses_more)
    assert said == (
        "no production approval of this agent's pipeline waits for a decision; the pipeline is paused at the manual "
        "approval Review00 in stage Stage00, the manual approval Review01 in stage Stage01, the manual approval "
        "Review02 in stage Stage02 and 22 more, which are answered in the pipeline and not in the portal (REL-02-N)"
    )
    # Twenty exactly: none is counted beyond the list.
    exact = release.approval_state({"stageStates": many["stageStates"][:20]})
    assert (len(exact.pauses), exact.pauses_more) == (20, 0)


def test_the_refusal_names_where_the_pipeline_is_paused_and_is_the_same_rule_with_the_same_status():
    hold = release.Pause("Assets", ASSETS_HOLD, EXECUTION)
    for action in release.ACTIONS:
        refused = decide(action=action, waiting_execution_id=None, pauses=(hold,))
        assert (refused.allowed, refused.status) == (False, 409)
        assert refused.reason == (
            "no production approval of this agent's pipeline waits for a decision; the pipeline is paused at the "
            "manual approval AssetsQualifiedBeforeRegistryRoles in stage Assets, which is answered in the pipeline "
            "and not in the portal (REL-02-N)"
        )
        # Twin: with nothing paused the sentence is the one it was.
        assert decide(action=action, waiting_execution_id=None).reason == release.NOTHING_WAITS
    assert release.nothing_waits() == release.nothing_waits(()) == release.NOTHING_WAITS
    assert release.nothing_waits((hold,)).startswith(release.NOTHING_WAITS.removesuffix(" (REL-02-N)") + "; ")
    # A production approval that cannot be decided here is still said as that: it is the one in progress.
    assert decide(waiting_execution_id=None, undecidable=True, pauses=(hold,)).reason == release.NOT_DECIDABLE
    # REL-01 is asked first, so a caller it refuses is told nothing of the pause.
    for stranger in ({"role": "developer"}, {"held_tenants": ("ws2",)}, {"role": "", "principal_id": ""}):
        refused = decide(waiting_execution_id=None, pauses=(hold,), **stranger)
        assert refused.status == 403 and "Assets" not in refused.reason and "paused" not in refused.reason
    # The execution of the pause is in no refusal, and the caller's own is not either.
    assert EXECUTION not in release.nothing_waits((hold,))
    # The longest refusal there can be is within what the audit trail keeps of a reason, with the rule at its end.
    long = release.Pause("s" * 100, "a" * 100)
    longest = release.nothing_waits((long,) * 20, 999)
    assert len(longest) < 1000 and longest.endswith(
        "and 1016 more, which are answered in the pipeline and not in the portal (REL-02-N)"
    )


def test_a_refusal_is_on_record_under_the_execution_that_waits_or_the_one_the_first_pause_holds():
    """What makes a refusal be written once is filed under the pipeline's own word for what waits."""
    waits, held, later = (str(uuid.uuid4()) for _ in range(3))
    pauses = (release.Pause("Assets", ASSETS_HOLD, held), release.Pause("Prod", "PlanReview", later))
    record = release.recorded_for
    # A production approval waits: its execution, whatever else is paused.
    assert record(waiting_execution_id=waits, undecidable=False) == waits
    assert record(waiting_execution_id=waits, undecidable=False, pauses=pauses) == waits
    # None waits and the pipeline is paused: the execution of the first step listed, marked as a pause.
    assert record(waiting_execution_id=None, undecidable=False, pauses=pauses) == f"paused:{held}"
    assert record(waiting_execution_id=None, undecidable=False, pauses=pauses[1:]) == f"paused:{later}"
    assert record(waiting_execution_id=None, undecidable=False, pauses=iter(pauses)) == f"paused:{held}"
    # One execution, first at a step before Prod and then at its production approval: two things on record.
    before = record(waiting_execution_id=None, undecidable=False, pauses=(release.Pause("Assets", ASSETS_HOLD, waits),))
    assert before == f"paused:{waits}" != record(waiting_execution_id=waits, undecidable=False)
    # The empty text: nothing waits at all; a production approval that cannot be decided, which comes
    # first as in the refusal; a first step whose stage names no execution.
    assert record(waiting_execution_id=None, undecidable=False) == ""
    assert record(waiting_execution_id=None, undecidable=False, pauses=()) == ""
    assert record(waiting_execution_id=None, undecidable=True) == ""
    assert record(waiting_execution_id=None, undecidable=True, pauses=pauses) == ""
    for unnamed in (None, ""):
        first = release.Pause("Assets", ASSETS_HOLD, unnamed)
        assert record(waiting_execution_id=None, undecidable=False, pauses=(first, pauses[1])) == ""
    # The mark of a pause is no execution id, so it is never what a wait is filed under.
    assert release.PAUSED_RECORD == "paused:"
    assert re.fullmatch(release.EXECUTION_ID_PATTERN, held)
    assert not re.fullmatch(release.EXECUTION_ID_PATTERN, f"{release.PAUSED_RECORD}{held}")
    # It reads what the rule beside it reads, and nothing a request says.
    parameters = set(inspect.signature(record).parameters)
    assert parameters == {"waiting_execution_id", "undecidable", "pauses"}
    assert parameters < set(inspect.signature(release.pending_refusal).parameters)


def test_the_rule_of_a_refusal_is_the_one_its_sentence_ends_with():
    """What a refusal is recorded once under: its rule, whatever names of the pipeline its sentence holds."""
    refusals = (
        release.ROLE_REFUSED,
        release.TENANT_REFUSED,
        release.NOTHING_WAITS,
        release.ANOTHER_EXECUTION,
        release.NOT_DECIDABLE,
        release.ANSWERED_MEANWHILE,
        release.PROPOSER_REFUSED,
        release.PROPOSERS_NOT_KNOWN,
        release.GATE_NOT_READ,
        release.GATE_DID_NOT_RUN,
        release.GATE_NOT_SUCCEEDED,
        release.NOT_ATTESTED,
        release.RECEIPT_REQUIRED,
        release.RECEIPT_NOT_KNOWN,
    )
    # Every refusal of the rules ends with its rule, and is filed under what it was filed under before.
    for said in refusals:
        assert release.refusal_rule(said) == rule_of(said) and re.fullmatch(r"REL-0[1-5]-N", rule_of(said)), said
    assert {name for name, value in vars(release).items() if name.isupper() and "-N)" in str(value)} == {
        "ROLE_REFUSED",
        "TENANT_REFUSED",
        "NOTHING_WAITS",
        "NOTHING_WAITS_PAUSED",
        "ANOTHER_EXECUTION",
        "NOT_DECIDABLE",
        "ANSWERED_MEANWHILE",
        "PROPOSER_REFUSED",
        "PROPOSERS_NOT_KNOWN",
        "GATE_NOT_READ",
        "GATE_DID_NOT_RUN",
        "GATE_NOT_SUCCEEDED",
        "NOT_ATTESTED",
        "RECEIPT_REQUIRED",
        "RECEIPT_NOT_KNOWN",
    }
    # A stage or an action can be named like a rule. Read from the start that name would be the rule.
    named_like_a_rule = release.nothing_waits((release.Pause("QA-01-X", "REL-01-N"),))
    assert rule_of(named_like_a_rule) == "REL-01-N"
    assert release.refusal_rule(named_like_a_rule) == "REL-02-N"
    # A sentence that ends with no rule has none here, and is filed by its own text as before.
    for said in ("unknown action 'x' - fail closed", "", "REL-02-N", "(REL-02-N) and more", "(REL-02-N)\n"):
        assert release.refusal_rule(said) is None, said


def test_the_state_as_the_pinned_sdk_models_it_names_no_category_and_holds_a_token_for_an_approval_alone():
    """Why a pause is known by its token: the state says of no action what it is. Read from the service model."""
    client = _sdk_client()
    model = client.meta.service_model
    members = set(model.shape_for("ActionState").members) | set(model.shape_for("ActionExecution").members)
    assert not {name for name in members if "category" in name.lower() or "type" in name.lower()}
    said = model.shape_for("ActionExecution").members["token"].documentation
    assert "identify a unique approval request" in said and "open approval request" in said
    # The names of a stage and of an action, as the model bounds them, are what a pause is held to.
    for shape in ("StageName", "ActionName"):
        bounds = model.shape_for(shape).metadata
        assert (bounds["pattern"], bounds["max"]) == (r"[A-Za-z0-9.@\-_]+", release.MAX_NAME)
    assert release._NOT_IN_A_NAME.pattern == "[^A-Za-z0-9.@_-]"
    # A state with a pause, as the model takes it, is read through the client the portal uses.
    token, review = str(uuid.uuid4()), "AgenticAI-ws1-orders-prod-ToolGateway.ProdToolGatewayPlanReview"
    state = _state_as_the_sdk_returns_it(token)
    prod = state["stageStates"][1]
    prod["actionStates"][1]["latestExecution"] = {"status": "Succeeded", "lastStatusChange": NOW, "summary": "ok"}
    prod["actionStates"].append({"actionName": review, "latestExecution": {"status": "InProgress", "token": token}})
    with Stubber(client) as stubber:
        stubber.add_response("get_pipeline_state", state, {"name": "p"})
        found = pipeline_state.read(client, "p")
        stubber.add_response("get_pipeline_state", state, {"name": "p"})
        again, handed, version = pipeline_state.read_for_decision(client, "p")
        stubber.assert_no_pending_responses()
    assert found == again == release.ApprovalState(None, False, True, (release.Pause("Prod", review, EXECUTION, None),))
    assert handed is None and token not in repr(found) and version == 3


def test_the_token_is_handed_out_only_for_the_approval_that_was_read():
    service = FakeCodePipeline()
    service.add("p")
    execution = service.start("p")
    state = state_of(service)
    waiting = release.approval_state(state).waiting
    for other in (
        release.Waiting("Prod", "ProdGatewayApproval", execution, None),
        release.Waiting("Prod", "ProdApproval", OTHER_EXECUTION, None),
        release.Waiting("Build", "ProdApproval", execution, None),
    ):
        assert release.approval_token(state, other) is None
    assert release.approval_token(state, waiting) == service.approval("p").token


# --- the two reads of a pipeline -------------------------------------------------------------------------


def test_the_reader_drops_the_token_and_the_decider_keeps_it():
    service = FakeCodePipeline()
    service.add("p")
    service.start("p")
    token = service.approval("p").token
    assert token not in repr(pipeline_state.read(service, "p"))
    found, handed, version = pipeline_state.read_for_decision(service, "p")
    assert found == pipeline_state.read(service, "p") and handed == token and version == 1
    service.add("idle")
    assert pipeline_state.read_for_decision(service, "idle") == (release.ApprovalState(None, False, True), None, 1)


@pytest.mark.parametrize("newest_first", [False, True])
def test_the_newest_run_of_the_gate_in_the_execution_counts(newest_first):
    service = FakeCodePipeline()
    service.newest_actions_first = newest_first
    service.page_size = 2  # the runs come in several pages
    service.add("p")
    execution = service.start("p", gate="Failed", gate_summary="regression pass rate 40 %")
    failed = pipeline_state.gate_run(service, "p", execution)
    assert (failed.found, failed.status, failed.summary, failed.succeeded) == (
        True,
        "Failed",
        "regression pass rate 40 %",
        False,
    )
    # The stage is retried: the gate runs again in the same execution, and that run counts.
    service.run("p", execution, "Prod", "EvaluationGate", "Succeeded", summary="regression pass rate 99 %")
    again = pipeline_state.gate_run(service, "p", execution)
    assert (again.status, again.summary, again.succeeded) == ("Succeeded", "regression pass rate 99 %", True)
    assert again.started_at > failed.started_at
    # Another execution's gate is not this one's.
    other = service.start("p", gate=None)
    assert pipeline_state.gate_run(service, "p", other) == release.GateRun(found=False)
    asked = [arguments for operation, arguments in service.calls if operation == "list_action_executions"]
    assert {call["filter"]["pipelineExecutionId"] for call in asked} == {execution, other}
    assert all(call["PaginationConfig"] == {"MaxItems": pipeline_state.MAX_ACTION_EXECUTIONS} for call in asked)


def test_a_list_of_actions_that_was_cut_is_not_taken_for_the_whole(monkeypatch):
    service = FakeCodePipeline()
    service.add("p")
    execution = service.start("p")
    monkeypatch.setattr(pipeline_state, "MAX_ACTION_EXECUTIONS", 3)  # the gate is the fifth run of the execution
    cut = pipeline_state.gate_run(service, "p", execution)
    assert (cut.found, cut.complete, cut.succeeded) == (False, False, False)
    assert release.gate_refusal(has_gate=True, gate=cut, evidence_attested=True).reason == release.GATE_NOT_READ
    monkeypatch.setattr(pipeline_state, "MAX_ACTION_EXECUTIONS", 1000)
    assert pipeline_state.gate_run(service, "p", execution).succeeded  # twin


# --- the three requests, against the model of the pinned SDK ---------------------------------------------


def _sdk_client() -> Any:
    return boto3.client("codepipeline", region_name=REGION, aws_access_key_id="test", aws_secret_access_key="test")


def _state_as_the_sdk_returns_it(token: str) -> dict[str, Any]:
    return {
        "pipelineName": "p",
        "pipelineVersion": 3,
        "created": NOW,
        "updated": NOW,
        "stageStates": [
            {
                "stageName": "Source",
                "latestExecution": {"pipelineExecutionId": EXECUTION, "status": "Succeeded"},
                "actionStates": [{"actionName": "Source", "latestExecution": {"status": "Succeeded"}}],
            },
            {
                "stageName": "Prod",
                "inboundTransitionState": {"enabled": True},
                "latestExecution": {"pipelineExecutionId": EXECUTION, "status": "InProgress"},
                "actionStates": [
                    {
                        "actionName": "EvaluationGate",
                        "latestExecution": {
                            "actionExecutionId": str(uuid.uuid4()),
                            "status": "Succeeded",
                            "lastStatusChange": NOW,
                            "externalExecutionId": "build:1",
                        },
                    },
                    {
                        # As measured on a deployed pipeline: an approval that waits holds no lastStatusChange.
                        "actionName": "ProdApproval",
                        "latestExecution": {"actionExecutionId": APPROVAL_RUN, "status": "InProgress", "token": token},
                    },
                    {"actionName": "CanaryDeploy"},
                ],
            },
        ],
    }


def test_the_state_of_a_pipeline_is_asked_for_and_read_as_the_pinned_sdk_models_it():
    """The stubber refuses a request or an answer that is not of the service model."""
    client, token = _sdk_client(), str(uuid.uuid4())
    with Stubber(client) as stubber:
        stubber.add_response("get_pipeline_state", _state_as_the_sdk_returns_it(token), {"name": "p"})
        found = pipeline_state.read(client, "p")
        stubber.add_response("get_pipeline_state", _state_as_the_sdk_returns_it(token), {"name": "p"})
        again, handed, version = pipeline_state.read_for_decision(client, "p")
        stubber.assert_no_pending_responses()
    assert (
        found
        == again
        == release.ApprovalState(release.Waiting("Prod", "ProdApproval", EXECUTION, None, APPROVAL_RUN), False, True)
    )
    assert handed == token and token not in repr(found)
    # The version of the pipeline is a whole number from 1 in the model, in the state and in the declaration.
    model = client.meta.service_model
    assert version == 3 and model.shape_for("PipelineVersion").metadata == {"min": 1}
    assert model.shape_for("PipelineVersion").type_name == "integer"
    assert model.shape_for("GetPipelineStateOutput").members["pipelineVersion"].name == "PipelineVersion"
    assert model.shape_for("PipelineDeclaration").members["version"].name == "PipelineVersion"
    # The token is of the form the model gives it, which is the one the rules take.
    pattern = client.meta.service_model.shape_for("ApprovalToken").metadata["pattern"]
    assert re.fullmatch(pattern, token) and release._TOKEN.pattern == pattern
    assert client.meta.service_model.shape_for("PipelineExecutionId").metadata["pattern"] == pattern
    assert release.EXECUTION_ID_PATTERN == f"^{pattern}$"


def test_the_declaration_of_a_pipeline_is_asked_for_and_read_as_the_pinned_sdk_models_it():
    """The stubber refuses a request or an answer that is not of the service model."""
    client = _sdk_client()
    model = client.meta.service_model
    # The settings of an action are text by text in the model: its environment variables arrive as one text.
    settings = model.shape_for("ActionDeclaration").members["configuration"]
    assert (settings.type_name, settings.key.type_name, settings.value.type_name) == ("map", "string", "string")
    # What the reading asks of a declaration is what the model requires of one.
    assert {"name", "stages"} <= set(model.shape_for("PipelineDeclaration").required_members)
    assert set(model.shape_for("StageDeclaration").required_members) == {"name", "actions"}
    assert "name" in model.shape_for("ActionDeclaration").required_members
    # The declaration holds more than the reading keeps: the role of the pipeline and where its files lie.
    assert {"roleArn", "artifactStore"} <= set(model.shape_for("PipelineDeclaration").members)

    def declared(*production: dict[str, Any]) -> dict[str, Any]:
        manual = {"category": "Approval", "owner": "AWS", "provider": "Manual", "version": "1"}
        source = {"category": "Source", "owner": "AWS", "provider": "S3", "version": "1"}
        return {
            "pipeline": {
                "name": "p",
                "roleArn": f"arn:aws:iam::{CELL_ACCOUNT}:role/pipeline",
                "artifactStore": {"type": "S3", "location": "artifacts"},
                "stages": [
                    {"name": "Source", "actions": [{"name": "Source", "actionTypeId": source, "runOrder": 1}]},
                    {"name": "Prod", "actions": [{**APPROVAL, "actionTypeId": manual}, *production]},
                ],
                "version": 3,
                "executionMode": "SUPERSEDED",
                "pipelineType": "V2",
            },
            "metadata": {"pipelineArn": f"arn:aws:codepipeline:{REGION}:{CELL_ACCOUNT}:p", "created": NOW},
        }

    canary, plain = declared(_build("CanaryDeploy", MARKER)), declared(_build("CanaryDeploy"))
    with Stubber(client) as stubber:
        stubber.add_response("get_pipeline", canary, {"name": "p"})
        assert pipeline_state.needs_receipt(client, "p") is True
        stubber.add_response("get_pipeline", plain, {"name": "p"})
        assert pipeline_state.needs_receipt(client, "p") is False
        # The function is handed the version the declaration is of as well. The stubber takes the
        # request only as it is given here: the name of the pipeline, and no version.
        stubber.add_response("get_pipeline", canary, {"name": "p"})
        assert pipeline_state.declared_receipt(client, "p") == (True, 3)
        stubber.assert_no_pending_responses()
    # Twin: the model does not take the variables as a list, which is how the reading knows them unreadable.
    as_a_list = declared(_build("CanaryDeploy", EnvironmentVariables=MARKER))
    with Stubber(client) as stubber, pytest.raises(ParamValidationError):
        stubber.add_response("get_pipeline", as_a_list, {"name": "p"})
    assert release.declares_receipt(as_a_list) is None


def test_the_actions_of_an_execution_are_asked_for_and_paged_as_the_pinned_sdk_models_them(monkeypatch):
    client = _sdk_client()

    def action(name: str, status: str, minute: int, summary: str | None = None) -> dict[str, Any]:
        return {
            "pipelineExecutionId": EXECUTION,
            "actionExecutionId": str(uuid.uuid4()),
            "pipelineVersion": 3,
            "stageName": "Prod",
            "actionName": name,
            "startTime": NOW + dt.timedelta(minutes=minute),
            "lastUpdateTime": NOW + dt.timedelta(minutes=minute + 1),
            "status": status,
            "output": {"executionResult": {"externalExecutionSummary": summary} if summary else {}},
        }

    asked = {"pipelineName": "p", "filter": {"pipelineExecutionId": EXECUTION}}
    first = {"actionExecutionDetails": [action("EvaluationGate", "Failed", 0, "40 %")], "nextToken": "more"}
    second = {
        "actionExecutionDetails": [action("Synth", "Succeeded", 1), action("EvaluationGate", "Succeeded", 5, "99 %")]
    }
    with Stubber(client) as stubber:
        stubber.add_response("list_action_executions", first, asked)
        stubber.add_response("list_action_executions", second, {**asked, "nextToken": "more"})
        gate = pipeline_state.gate_run(client, "p", EXECUTION)
        stubber.assert_no_pending_responses()
    assert (gate.found, gate.status, gate.summary, gate.complete) == (True, "Succeeded", "99 %", True)
    assert (gate.started_at, gate.finished_at) == ("2026-11-30T12:05:00Z", "2026-11-30T12:06:00Z")
    # A list that the limit cut short says so: the SDK's page iterator holds a token to go on with.
    monkeypatch.setattr(pipeline_state, "MAX_ACTION_EXECUTIONS", 1)
    with Stubber(client) as stubber:
        stubber.add_response("list_action_executions", second, asked)
        cut = pipeline_state.gate_run(client, "p", EXECUTION)
    assert (cut.found, cut.complete) == (False, False)


def test_the_answer_to_an_approval_is_sent_as_the_pinned_sdk_models_it():
    client, token = _sdk_client(), str(uuid.uuid4())
    summary = release.approval_summary("req-1", "approver", "Reviewed the evidence.")
    sent = {
        "pipelineName": "p",
        "stageName": "Prod",
        "actionName": "ProdApproval",
        "result": {"status": "Approved", "summary": summary},
        "token": token,
    }
    with Stubber(client) as stubber:
        stubber.add_response("put_approval_result", {"approvedAt": NOW}, sent)
        assert release_calls.put_approval_result(client, "p", "Prod", "ProdApproval", token, "Approved", summary) == NOW
        stubber.add_client_error("put_approval_result", "InvalidApprovalTokenException", http_status_code=400)
        with pytest.raises(ClientError) as refused:
            release_calls.put_approval_result(client, "p", "Prod", "ProdApproval", token, "Rejected", summary)
        stubber.assert_no_pending_responses()
    assert not release_calls.may_have_been_applied(refused.value)
    model = client.meta.service_model
    # The two answers, the length of the summary, and the errors the function tells apart.
    assert set(model.shape_for("ApprovalStatus").enum) == set(release.PIPELINE_STATUS.values())
    assert model.shape_for("ApprovalSummary").metadata["max"] == release.SUMMARY_MAX
    errors = {shape.name for shape in model.operation_model("PutApprovalResult").error_shapes}
    assert release_calls.ANSWERED_CODES | release_calls.NOT_THERE_CODES <= errors
    assert release.IN_PROGRESS in model.shape_for("ActionExecutionStatus").enum
    assert release.GATE_SUCCEEDED in model.shape_for("ActionExecutionStatus").enum


# --- the cells a pipeline belongs to ---------------------------------------------------------------------


def cells(*entries: tuple[str, str, str, str | None]) -> Any:
    raw = [
        {
            "tenantId": tenant,
            "agentId": agent,
            "environment": environment,
            "accountId": CELL_ACCOUNT if tenant == "ws1" else OTHER_ACCOUNT,
            "region": REGION,
            "readerRoleArn": f"arn:aws:iam::{CELL_ACCOUNT if tenant == 'ws1' else OTHER_ACCOUNT}:role/reader",
            **({"pipelineName": pipeline} if pipeline else {}),
        }
        for tenant, agent, environment, pipeline in entries
    ]
    return load_settings({**BASE_ENV, "PORTAL_CELLS": json.dumps(raw)}).cells


def test_whose_a_pipeline_is_comes_from_the_cells_that_name_it():
    configured = cells(
        ("ws1", "travel-agent", "nonprod", "one"),
        ("ws1", "travel-agent", "prod", "one"),
        ("ws2", "claims-agent", "prod", "two"),
        ("ws2", "quiet-agent", "nonprod", None),
        ("ws1", "shared-a", "nonprod", "shared"),
        ("ws2", "shared-b", "nonprod", "shared"),
    )
    assert release.pipeline_tenants(configured, "one") == {"ws1"}
    assert release.pipeline_tenants(configured, "shared") == {"ws1", "ws2"}
    assert release.pipeline_tenants(configured, "nobody's") == frozenset() == release.pipeline_tenants(configured, None)
    # The two cells of one Workstream are one Workstream.
    assert release.pipeline_workstreams(configured, "one") == (("ws1", "travel-agent"),)
    assert release.pipeline_workstreams(configured, "shared") == (("ws1", "shared-a"), ("ws2", "shared-b"))
    assert release.pipeline_workstreams(configured, None) == ()
    assert release.cell_named(configured, "ws1", "travel-agent", "prod").environment == "prod"
    for missing in (
        ("ws2", "travel-agent", "prod"),
        ("ws1", "travel-agent", "staging"),
        ("ws1", "Travel-Agent", "prod"),
    ):
        assert release.cell_named(configured, *missing) is None


# --- what the pipeline is told, and the hash of what a person was shown -----------------------------------


def test_the_summary_names_the_request_and_the_role_and_never_a_person():
    summary = release.approval_summary("req-1", "approver", "Reviewed  the evidence.\nLooks\tfine.")
    assert summary == "Agent Factory Portal request req-1; role approver; Reviewed the evidence. Looks fine."
    long = release.approval_summary(str(uuid.uuid4()), "platform", "x" * 500)
    assert long.endswith("; " + "x" * release.SUMMARY_REASON_MAX) and len(long) <= release.SUMMARY_MAX == 512
    assert len(release.approval_summary("r" * 600, "platform", "y" * 500)) == 512  # never more than the service takes


def test_the_hash_of_the_evidence_is_of_its_facts_and_of_nothing_else():
    evidence = {"agent_id": "a", "risk_reasons": ["X", "Y"], "contained": None, "evidence_sha256": "ignored"}
    found = release.evidence_sha256(evidence)
    canonical = '{"agent_id":"a","contained":null,"risk_reasons":["X","Y"]}'
    assert found == hashlib.sha256(canonical.encode()).hexdigest() and re.fullmatch(r"[0-9a-f]{64}", found)
    assert release.evidence_sha256(dict(reversed(evidence.items()))) == found  # the order of the keys is not a fact
    assert release.evidence_sha256({**evidence, "evidence_sha256": ""}) == found
    assert release.evidence_sha256({**evidence, "contained": True}) != found
    assert release.evidence_sha256({**evidence, "risk_reasons": ["Y", "X"]}) != found


# --- the request body -------------------------------------------------------------------------------------

BODY = {
    "tenant_id": "ws1",
    "environment": "nonprod",
    "execution_id": EXECUTION,
    "reason": "Reviewed the evidence.",
    "evidence_sha256": "ab" * 32,
}


@pytest.mark.parametrize(
    "change",
    [
        {"reason": "too short"},
        {"reason": " " * 30},
        {"reason": "x" * 501},
        {"execution_id": "exec-1"},
        {"execution_id": EXECUTION.upper()},
        {"evidence_sha256": "ab" * 31},
        {"evidence_sha256": "AB" * 32},
        {"environment": "staging"},
        {"tenant_id": "ws1/other"},
        {"tenant_id": ""},
        {"evidence_attested": "perhaps"},
        {"pipeline_name": "another-pipeline"},
        {"action": "ProdApproval"},
        {"token": str(uuid.uuid4())},
    ],
)
def test_a_body_that_is_not_a_decision_is_refused(change):
    with pytest.raises(ValueError):
        ReleaseDecisionInput(**{**BODY, **change})
    assert ReleaseDecisionInput(**BODY).evidence_attested is False  # twin


def test_a_body_names_a_cell_and_never_a_pipeline_a_stage_or_an_action():
    assert set(ReleaseDecisionInput.model_fields) == {
        "tenant_id",
        "environment",
        "execution_id",
        "reason",
        "evidence_sha256",
        "evidence_attested",
    }
    assert ReleaseDecisionInput(**{**BODY, "reason": "  Reviewed the evidence.  "}).reason == "Reviewed the evidence."
    assert (release.REASON_MIN, release.REASON_MAX) == (10, 500)


# --- the proposals a release reads ------------------------------------------------------------------------

NOW = dt.datetime(2026, 11, 30, 12, 0, tzinfo=dt.UTC)


def stamp(days_ago: float, seconds: int = 0) -> str:
    at = NOW - dt.timedelta(days=days_ago) + dt.timedelta(seconds=seconds)
    return at.isoformat(timespec="microseconds").replace("+00:00", "Z")


def proposal_event(
    proposal: str,
    proposer: str | None,
    days_ago: float,
    *,
    phase: str = "result",
    outcome: str = "allowed",
    action: str = audit_reader.PROPOSAL_APPROVE,
    request: str | None = None,
    seconds: int = 0,
) -> AuditEvent:
    return AuditEvent(
        event_id=str(uuid.uuid4()),
        request_id=request or f"request-{proposal}",
        at=stamp(days_ago, seconds),
        phase=phase,
        action=action,
        outcome=outcome,
        reason="A second person approved the change.",
        actor_subject="decider-1",
        actor_label="decider-1",
        actor_role="approver",
        tenant_id="ws1",
        agent_id="travel-agent",
        proposal_id=proposal,
        proposed_by=proposer,
    )


def seed(dynamo: FakeDynamo, *events: AuditEvent, tenant: str = "ws1", agent: str = "travel-agent") -> None:
    for event in events:
        audit_writer.put_event(dynamo, TABLE, audit_reader.proposals_key(tenant, agent), event)


def test_the_keys_of_the_two_histories_are_of_the_workstream():
    assert audit_reader.release_key("ws1", "travel-agent") == "RELEASE#ws1/travel-agent"
    assert audit_reader.proposals_key("ws1", "travel-agent") == "PROPOSALS#ws1/travel-agent"
    assert audit_reader.PROPOSAL_APPROVE == "proposal_approve"
    # What an event of either history carries beyond the common fields is read back.
    for name in ("pipeline_name", "execution_id", "approval_action", "evidence_sha256", "evidence_attested"):
        assert name in audit_reader._FIELDS and name in AuditEvent.model_fields
    assert {"proposal_id", "proposed_by"} <= set(audit_reader._FIELDS)


def test_which_events_say_that_a_proposal_was_approved():
    events = [
        proposal_event("p-result", "dev-1", 1),
        proposal_event("p-intent-only", "dev-2", 2, phase="intent"),
        # The approval failed: its intent was allowed, and its result says that it was not taken.
        proposal_event("p-failed", "dev-3", 3, outcome="failed", request="r-failed", seconds=5),
        proposal_event("p-failed", "dev-3", 3, phase="intent", request="r-failed"),
        proposal_event("p-denied", "dev-4", 4, outcome="denied"),
        proposal_event("p-rejected", "dev-5", 5, action="proposal_reject"),
        proposal_event("p-made", "dev-6", 6, action="proposal_create"),
        # An approval that was taken: its intent does not count a second time.
        proposal_event("p-both", "dev-7", 7, request="r-both", seconds=5),
        proposal_event("p-both", "dev-7", 7, phase="intent", request="r-both"),
    ]
    found = audit_reader.approved_proposals(events)
    assert [(event.proposal_id, event.phase) for event in found] == [
        ("p-result", "result"),
        ("p-intent-only", "intent"),
        ("p-both", "result"),
    ]


def test_the_approvals_of_the_window_are_read_and_nothing_older():
    dynamo = FakeDynamo()
    seed(
        dynamo,
        proposal_event("p-new", "dev-1", 2),
        proposal_event("p-edge", "dev-2", 29.9),
        proposal_event("p-old", "dev-3", 31),
        proposal_event("p-older", "dev-4", 200),
    )
    seed(dynamo, proposal_event("p-other", "dev-9", 1), agent="other-agent")
    since = NOW - dt.timedelta(days=release.PROPOSER_WINDOW_DAYS)
    found = audit_reader.read_approved_proposals(dynamo, TABLE, "ws1", "travel-agent", since)
    assert [event.proposal_id for event in found.events] == ["p-new", "p-edge"]
    assert found.settled and found.proposers == {"dev-1", "dev-2"}
    assert dynamo.queried == ["PROPOSALS#ws1/travel-agent"]
    # A Workstream with no proposal at all: nobody, and that is known.
    nothing = audit_reader.read_approved_proposals(dynamo, TABLE, "ws2", "claims-agent", since)
    assert (nothing.events, nothing.settled, nothing.proposers) == ([], True, frozenset())


def test_the_read_stops_once_it_is_past_the_window():
    dynamo = FakeDynamo()
    seed(dynamo, *(proposal_event(f"p-{n}", f"dev-{n}", 40 + n) for n in range(450)))
    seed(dynamo, proposal_event("p-new", "dev-new", 1))
    since = NOW - dt.timedelta(days=release.PROPOSER_WINDOW_DAYS)
    found = audit_reader.read_approved_proposals(dynamo, TABLE, "ws1", "travel-agent", since)
    assert found.settled and found.proposers == {"dev-new"}
    # One page of the newest events was enough: the 450 older ones were not followed to their end.
    assert dynamo.pages_read == 1 and dynamo.items_read == audit_reader.PAGE_SIZE


def test_a_history_that_does_not_say_who_proposed_is_not_taken_for_nobody():
    since = NOW - dt.timedelta(days=release.PROPOSER_WINDOW_DAYS)
    # An approval that names no proposer.
    dynamo = FakeDynamo()
    seed(dynamo, proposal_event("p-anonymous", None, 1), proposal_event("p-named", "dev-1", 2))
    found = audit_reader.read_approved_proposals(dynamo, TABLE, "ws1", "travel-agent", since)
    assert not found.settled and found.proposers == {"dev-1"}
    # More events inside the window than a decision reads.
    crowded = FakeDynamo()
    more = audit_reader.MAX_DECISION_EVENTS + 50
    seed(crowded, *(proposal_event(f"p-{n}", f"dev-{n}", 1, seconds=n) for n in range(more)))
    found = audit_reader.read_approved_proposals(crowded, TABLE, "ws1", "travel-agent", since)
    assert not found.settled and crowded.items_read == audit_reader.MAX_DECISION_EVENTS
    # Twin: a history whose events of the window were all read, with an older one behind them.
    roomy = FakeDynamo()
    seed(roomy, *(proposal_event(f"p-{n}", f"dev-{n}", 1, seconds=n) for n in range(30)))
    seed(roomy, proposal_event("p-old", "dev-old", 45))
    found = audit_reader.read_approved_proposals(roomy, TABLE, "ws1", "travel-agent", since)
    assert found.settled and len(found.proposers) == 30


def test_an_approval_whose_time_cannot_be_read_counts_as_inside_the_window():
    dynamo = FakeDynamo()
    event = proposal_event("p-odd", "dev-odd", 1).model_copy(update={"at": "not-a-time"})
    seed(dynamo, event)
    since = NOW - dt.timedelta(days=release.PROPOSER_WINDOW_DAYS)
    found = audit_reader.read_approved_proposals(dynamo, TABLE, "ws1", "travel-agent", since)
    assert found.proposers == {"dev-odd"}


# --- the setting that switches the feature on ----------------------------------------------------------------


def test_the_feature_is_on_only_when_the_deployment_says_true():
    assert load_settings(BASE_ENV).release_approval is False
    for off in ("", "  ", "false"):
        assert load_settings({**BASE_ENV, "PORTAL_RELEASE_APPROVAL": off}).release_approval is False
    assert load_settings({**BASE_ENV, "PORTAL_RELEASE_APPROVAL": "true"}).release_approval is True
    for wrong in ("True", "1", "yes", "on", "TRUE", "enabled"):
        with pytest.raises(ConfigError, match="PORTAL_RELEASE_APPROVAL must be true or false, or not set"):
            load_settings({**BASE_ENV, "PORTAL_RELEASE_APPROVAL": wrong})


# --- what the other areas were told ----------------------------------------------------------------------

BLUEPRINT = Path(__file__).resolve().parents[4]
CONSTRUCTS = BLUEPRINT / "packages" / "agent-factory-portal" / "src"


def test_the_names_agree_with_the_stack_that_deploys_the_function():
    """The stage, the two actions, the function's part and the variable, as the infrastructure package writes them.

    Skipped in a copy of the API without the blueprint around it.
    """
    actions, api = CONSTRUCTS / "portal-actions-construct.ts", CONSTRUCTS / "portal-api-construct.ts"
    if not actions.is_file() or not api.is_file():
        pytest.skip("the infrastructure package is not beside this copy of the API")
    source = actions.read_text(encoding="utf-8")
    if "PORTAL_RELEASE_APPROVAL_STAGE" not in source:
        pytest.skip("the infrastructure package has no release approval yet")

    def constant(text: str, name: str) -> str:
        return re.search(rf"export const {name}(?:: [^=]+)? = (.+?);", text, re.S).group(1)

    assert json.loads(constant(source, "PORTAL_RELEASE_APPROVAL_STAGE")) == release.APPROVAL_STAGE
    assert tuple(json.loads(constant(source, "PORTAL_RELEASE_APPROVAL_ACTIONS"))) == release.APPROVAL_ACTIONS
    assert json.loads(constant(source, "PORTAL_RELEASE_APPROVER_ACTION_ROLE")) == RELEASE_APPROVER_ROLE
    assert json.loads(constant(source, "PORTAL_RELEASE_APPROVER_HANDLER")) == "release_approver_handler.handler"
    assert json.loads(constant(source, "PORTAL_RELEASE_APPROVER_FILE")) == "release_approver_handler.py"
    assert (Path(__file__).resolve().parents[1] / "release_approver_handler.py").is_file()
    # The partitions its role may write and read are the ones the code writes and reads.
    assert json.loads(constant(source, "PORTAL_RELEASE_APPROVER_AUDIT_KEYS")) == ["RELEASE#*"]
    assert audit_reader.release_key("t", "a").startswith("RELEASE#")
    assert audit_reader.proposals_key("t", "a").startswith("PROPOSALS#")
    assert json.loads(constant(source, "PORTAL_RELEASE_APPROVER_AUDIT_READ_KEYS")) == ["PROPOSALS#*"]
    # The two figures the contract documents state about how the function is deployed.
    settings = api.read_text(encoding="utf-8")
    budget = constant(source, "PORTAL_RELEASE_ROUTE_THROTTLE")
    if not budget.startswith("{"):
        budget = constant(settings, budget)  # it is another budget of the stack, by name
    rate, burst = (int(re.search(rf"{name}: ([0-9]+)", budget).group(1)) for name in ("rateLimit", "burstLimit"))
    concurrency = int(constant(source, "PORTAL_RELEASE_APPROVER_CONCURRENCY"))
    api_root = Path(__file__).resolve().parents[1]
    for document in ("RELEASE_CONTRACT.md", "README.md"):
        said = " ".join((api_root / document).read_text(encoding="utf-8").split())
        assert f"{rate} requests per second, burst {burst}" in said, (document, rate, burst)
    assert concurrency == 2 and "at most two requests side by side" in " ".join(
        (api_root / "RELEASE_CONTRACT.md").read_text(encoding="utf-8").split()
    )
    # What the read function is told while the feature is on.
    from portal_api import config

    assert json.loads(constant(settings, "PORTAL_RELEASE_APPROVAL_VARIABLE")) == "PORTAL_RELEASE_APPROVAL"
    assert json.loads(constant(settings, "PORTAL_FEATURE_ON")) == config.FEATURE_ON == "true"
    assert "PORTAL_RELEASE_APPROVAL" in config._CONFIG_KEYS
