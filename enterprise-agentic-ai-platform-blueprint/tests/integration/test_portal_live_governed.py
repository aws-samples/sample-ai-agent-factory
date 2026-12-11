# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0
"""Tests for what the live modules of the governed decisions add to portal_live_support.py and portal_live_recover.py.

No network, no AWS call, no credentials: the pipeline service here is the
stand-in of portal_live_stand_in.py. Not a live module: it needs no opt-in
and runs anywhere.

What is proven is the part of the release approval module that must hold
whatever the portal does: it starts, decides and stops executions of a
fixture pipeline only, the approval token is never printed, a start can be
repeated without starting twice, a run stops what it started and nothing
else, and what a killed run left waiting is stopped from its state file.
And the same of change proposals: only a proposal that waits and names the
run is settled, withdrawn by the person who made it or rejected by another,
and what a killed run left waiting is rejected from its state file by a
user that is made for it and deleted.

Every refusal has its positive twin: a pipeline without the tag and one
with it, a tagged pipeline that would release something and one that only
waits, an execution of this run and one of somebody else, an execution a
person started by hand during the run and one whose start the run was never
answered, a proposal of this run and one of somebody else, a state file
that names what a run does not make and one a run wrote, a role asked about
its own partition of the audit table and about another's.
"""
from __future__ import annotations

import functools
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import time
import types
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent


def _load(name: str):
    spec = importlib.util.spec_from_file_location(name, HERE / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


recover = _load("portal_live_recover")
support = recover.support
stand_ins = _load("portal_live_stand_in")

ACCOUNT = "111111111111"
REGION = "eu-west-1"
API = "https://portal.example/api/v1"
RUN = "portal-live-0123456789"
FIXTURE = "agenticai-portal-release-fixture-nonprod"
STAGE, ACTION = support.RELEASE_APPROVAL_STAGE, support.RELEASE_APPROVAL_ACTIONS[0]
TAGS = [{"key": support.RELEASE_FIXTURE_TAG[0], "value": support.RELEASE_FIXTURE_TAG[1]}]


@pytest.fixture(autouse=True, scope="session")
def _require_live_aws():
    """These tests make no AWS call: the session guard of the live tests in conftest.py does not apply to them."""


@pytest.fixture(autouse=True)
def no_session_of_the_sdk(monkeypatch):
    """Whatever a test does, no session is built from this machine's credentials."""

    def refuse(prefix, region, recorded=None):
        raise AssertionError(f"a test asked for a session with the {prefix} credentials of this machine")

    monkeypatch.setattr(support, "session_for", refuse)


class Clock:
    """Time as a counter: a wait of minutes passes at once."""

    def __init__(self) -> None:
        self.now = 1_800_000_000.0
        self.slept: list[float] = []

    def time(self) -> float:
        return self.now

    def monotonic(self) -> float:
        return self.now - 1_700_000_000.0

    def sleep(self, seconds: float) -> None:
        self.slept.append(seconds)
        self.now += seconds


@pytest.fixture
def clock(monkeypatch):
    fake = Clock()
    for name in ("time", "monotonic", "sleep"):
        monkeypatch.setattr(time, name, getattr(fake, name))
    return fake


def _stage(name: str, action: str, category: str, provider: str) -> dict:
    return {"name": name, "actions": [{"name": action, "actionTypeId": {"category": category, "owner": "AWS", "provider": provider, "version": "1"}}]}


def _declaration(name: str = FIXTURE, extra: list | None = None, mode: str = "SUPERSEDED") -> dict:
    """A fixture as the local helper makes one: a source, one manual approval in the stage named as production."""
    stages = [_stage("Source", "Source", "Source", "S3"), *(extra or []), _stage(STAGE, ACTION, "Approval", "Manual")]
    return {"name": name, "roleArn": f"arn:aws:iam::{ACCOUNT}:role/fixture", "pipelineType": "V2", "executionMode": mode, "stages": stages}


@pytest.fixture
def pipelines():
    service = stand_ins.PipelineService(ACCOUNT, REGION)
    service.create_pipeline(pipeline=_declaration(), tags=TAGS)
    return service


def _calls(service, operation: str) -> int:
    return len([1 for called, _caller in service.calls if called == operation])


# --- a value that is never printed ---------------------------------------------------------------


def test_a_withheld_value_is_replaced_in_everything_that_is_printed_and_a_short_one_is_not_taken(capsys):
    token = "0f1e2d3c-4b5a-4978-8695-a4b3c2d1e0f9"
    # Twin: before it is withheld it is an identifier like any other, and is printed.
    assert support.redact(f"token {token}") == f"token {token}"
    support.withhold(token, support.APPROVAL_TOKEN_PLACEHOLDER)
    assert support.redact(f"token {token} and again {token}") == "token <approval token> and again <approval token>"
    support.tell(f"decided with {token}")
    assert token not in capsys.readouterr().out
    assert support.scrub({"answer": [token], token: 1}) == {"answer": ["<approval token>"], "<approval token>": 1}
    # Another copy of the helper, as each live module has one, replaces it too.
    spec = importlib.util.spec_from_file_location("portal_live_support_second_copy", HERE / "portal_live_support.py")
    second = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(second)
    assert second.redact(token) == "<approval token>"
    # A short word is not taken, and neither is something that is not text: replacing `Prod` would garble every line.
    support.withhold("Prod")
    support.withhold(None)
    support.withhold(12345678901234567890)
    assert support.redact("stage Prod") == "stage Prod"


_PROBE = '''
import importlib.util
from pathlib import Path

import pytest

# Loaded as a live module loads it, and not registered: conftest.py then loads a copy of its own.
_SPEC = importlib.util.spec_from_file_location("probe_support", Path(__file__).with_name("portal_live_support.py"))
support = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(support)
TOKEN = "{token}"


@pytest.fixture(autouse=True, scope="session")
def _require_live_aws():
    """No AWS here."""


def test_that_fails_with_an_approval_token_in_its_locals_and_its_message():
    support.withhold(TOKEN, support.APPROVAL_TOKEN_PLACEHOLDER)
    waiting = {{"status": "InProgress", "token": TOKEN}}
    print("captured:", waiting)
    assert waiting == {{}}, (409, waiting)
'''


def test_what_pytest_shows_of_a_live_module_holds_no_approval_token(tmp_path):
    for name in ("conftest.py", "portal_live_support.py"):
        shutil.copy(HERE / name, tmp_path / name)
    token = "3c2d1e0f-5a4b-4c6d-9e8f-0a1b2c3d4e5f"
    (tmp_path / "test_agent_factory_portal_probe.py").write_text(_PROBE.format(token=token))
    # Twin: a module that is not one of the portal's live modules is shown as pytest shows it.
    (tmp_path / "test_other_probe.py").write_text(_PROBE.format(token=token))

    def run(module: str) -> str:
        environment = {k: v for k, v in os.environ.items() if not k.startswith("PORTAL_")}
        ended = subprocess.run(
            [sys.executable, "-m", "pytest", "-p", "no:cacheprovider", "-rA", "-vv", "--tb=long", "--showlocals", module],
            cwd=tmp_path, capture_output=True, text=True, env=environment, timeout=120,
        )  # fmt: skip
        assert "1 failed" in ended.stdout, ended.stdout + ended.stderr
        return ended.stdout + ended.stderr

    shown = run("test_agent_factory_portal_probe.py")
    assert token not in shown and shown.count(support.APPROVAL_TOKEN_PLACEHOLDER) >= 3, shown
    assert token in run("test_other_probe.py")


# --- only a fixture is touched -------------------------------------------------------------------


def test_a_pipeline_without_the_fixture_tag_is_refused_and_one_with_it_is_not(pipelines):
    declaration = support.require_fixture_pipeline(pipelines, FIXTURE)
    assert [stage["name"] for stage in declaration["stages"]] == ["Source", STAGE]
    pipelines.create_pipeline(pipeline=_declaration("agenticai-workload-ws1-agent"), tags=[{"key": "tenant-id", "value": "ws1"}])
    with pytest.raises(support.Refused, match="not tagged purpose=portal-release-validation"):
        support.require_fixture_pipeline(pipelines, "agenticai-workload-ws1-agent")
    # The value counts, not the key alone.
    pipelines.create_pipeline(pipeline=_declaration("other-purpose"), tags=[{"key": "purpose", "value": "release"}])
    with pytest.raises(support.Refused, match="not tagged"):
        support.require_fixture_pipeline(pipelines, "other-purpose")
    with pytest.raises(support.Refused, match="does not exist"):
        support.require_fixture_pipeline(pipelines, "no-such-pipeline")
    for name in ("", "a/b", "name with space", None, "x" * 101):
        with pytest.raises(support.Refused, match="not the name of a pipeline"):
            support.require_fixture_pipeline(pipelines, name)


def test_a_tagged_pipeline_that_would_release_something_is_refused(pipelines):
    """The tag alone is not enough: a pipeline with a build or a deployment after its approval releases it when approved."""
    build, deploy = _stage("Build", "EvaluationGate", "Build", "CodeBuild"), _stage("Deploy", "Deploy", "Deploy", "CloudFormation")
    pipelines.create_pipeline(pipeline=_declaration("tagged-and-deploys", [build, deploy]), tags=TAGS)
    with pytest.raises(support.Refused, match="holds actions of the categories Build, Deploy"):
        support.require_fixture_pipeline(pipelines, "tagged-and-deploys")
    with pytest.raises(support.Refused):
        support.start_execution(pipelines, "tagged-and-deploys", "request-1")
    with pytest.raises(support.Refused):
        support.stop_executions(pipelines, "tagged-and-deploys", since=0)
    assert _calls(pipelines, "StartPipelineExecution") == 0 and _calls(pipelines, "StopPipelineExecution") == 0
    # A pipeline that runs its executions in parallel hands out no approval token in its state.
    pipelines.create_pipeline(pipeline=_declaration("tagged-and-parallel", mode="PARALLEL"), tags=TAGS)
    with pytest.raises(support.Refused, match="in parallel"):
        support.require_fixture_pipeline(pipelines, "tagged-and-parallel")
    # Twin: a second approval is still a fixture.
    pipelines.create_pipeline(pipeline=_declaration("two-approvals", [_stage("Review", "Review", "Approval", "Manual")]), tags=TAGS)
    assert support.require_fixture_pipeline(pipelines, "two-approvals")["name"] == "two-approvals"


def _nothing_was_touched(pipelines, name: str = "p") -> None:
    """A start and a stop of a pipeline that is refused are refused too, and nothing reached the pipeline service."""
    with pytest.raises(support.Refused, match=f"refusing to touch the pipeline {name}"):
        support.start_execution(pipelines, name, "request-1")
    with pytest.raises(support.Refused, match=f"refusing to touch the pipeline {name}"):
        support.stop_executions(pipelines, name, since=0)
    assert [_calls(pipelines, operation) for operation in ("StartPipelineExecution", "StopPipelineExecution", "PutApprovalResult")] == [0, 0, 0]


# Every category of an action that is neither a source nor a manual approval, with a provider of that category. The
# last is the commands action of a pipeline of type V2.
OTHER_CATEGORIES = {"Build": "CodeBuild", "Deploy": "CloudFormation", "Test": "CodeBuild", "Invoke": "Lambda", "Compute": "Commands"}


@pytest.mark.parametrize("category", sorted(OTHER_CATEGORIES))
def test_a_tagged_pipeline_with_one_action_of_any_other_category_is_refused(pipelines, category):
    """What a fixture may hold is listed, and nothing else is taken: an action of a category the list does not have does something."""
    pipelines.create_pipeline(pipeline=_declaration("p", [_stage("Extra", "Step", category, OTHER_CATEGORIES[category])]), tags=TAGS)
    with pytest.raises(support.Refused, match=f"holds actions of the categories {category}\\. .*Extra/Step is not it: it is not named CanaryDeploy"):
        support.require_fixture_pipeline(pipelines, "p")
    _nothing_was_touched(pipelines)
    # The list is the two categories a fixture is made of, and the service knows these seven.
    assert support.FIXTURE_CATEGORIES == {"Source", "Approval"}
    assert set(OTHER_CATEGORIES) | support.FIXTURE_CATEGORIES == {"Source", "Build", "Deploy", "Test", "Invoke", "Approval", "Compute"}
    # Twin: the same step as a manual approval is a fixture.
    pipelines.create_pipeline(pipeline=_declaration("q", [_stage("Extra", "Step", "Approval", "Manual")]), tags=TAGS)
    assert support.require_fixture_pipeline(pipelines, "q")["name"] == "q"


# --- no action that the portal takes for an evaluation gate, and no stage that runs more than its actions ---

GATE = support.RELEASE_GATE_ACTION
MANUAL_APPROVAL = {"category": "Approval", "owner": "AWS", "provider": "Manual", "version": "1"}


def _second_source(name: str) -> dict:
    declaration = _declaration("p")
    declaration["stages"][0]["actions"].append({"name": name, "actionTypeId": {"category": "Source", "owner": "AWS", "provider": "S3", "version": "1"}})
    return declaration


# Where a fixture could hold an action of the gate's name: each is a pipeline of sources and manual approvals only, with or
# without the receipt marker, so nothing but the name speaks against it. `named` puts the name in.
NAMED_LIKE_THE_GATE = {
    "the hold before the production stage": lambda named: _declaration("p", [_stage("Hold", named, "Approval", "Manual")]),
    "a review beside the production approval": lambda named: _holding("p", {"name": named, "actionTypeId": dict(MANUAL_APPROVAL), "runOrder": 2}),
    "a second source": _second_source,
    "the hold of a fixture with the marker": lambda named: _holding("p", _marker(), extra=[_stage("Hold", named, "Approval", "Manual")]),
    "the hold of a fixture whose marker is handed another variable": lambda named: _holding(
        "p", _marker(configuration=_settings(EnvironmentVariables='[{"name":"OTHER","value":"x"}]')), extra=[_stage("Hold", named, "Approval", "Manual")]
    ),
    "a review behind the marker": lambda named: _holding("p", _marker(), {"name": named, "actionTypeId": dict(MANUAL_APPROVAL), "runOrder": 3}),
}


@pytest.mark.parametrize("case", sorted(NAMED_LIKE_THE_GATE))
def test_a_fixture_that_holds_an_action_named_like_the_evaluation_gate_is_refused(pipelines, case):
    """The portal finds a gate's run by the name alone. With such an action an approval that is sent to be refused could be taken."""
    assert GATE == "EvaluationGate"
    pipelines.create_pipeline(pipeline=NAMED_LIKE_THE_GATE[case](GATE), tags=TAGS)
    with pytest.raises(support.Refused) as refused:
        support.require_fixture_pipeline(pipelines, "p")
    said = str(refused.value)
    assert "refusing to touch the pipeline p: its stage " in said and "holds an action named EvaluationGate" in said
    # The refusal says why: how the portal finds a gate, and what an approval "to be refused" would then be.
    assert "by that name alone" in said and "would be a complete approval" in said and "Give the action another name" in said
    _nothing_was_touched(pipelines)
    # Twin: the same pipeline with any other name in that place is a fixture. A name that only begins or ends like it, too.
    for number, named in enumerate(("GatewayPermissionReady", "EvaluationGateReview", "PreEvaluationGate", "evaluationgate")):
        twin = NAMED_LIKE_THE_GATE[case](named)
        twin["name"] = f"twin-{number}"
        pipelines.create_pipeline(pipeline=twin, tags=TAGS)
        assert support.require_fixture_pipeline(pipelines, f"twin-{number}")["name"] == f"twin-{number}"


def test_the_name_a_fixture_may_not_hold_is_the_one_the_portal_finds_a_gate_by():
    """Read from the product's own source as text. The portal looks at the name of an action and at nothing else of it."""
    import ast

    source = (support.API_SOURCE / "portal_api" / "release.py").read_text()
    names = {
        node.targets[0].id: ast.literal_eval(node.value)
        for node in ast.parse(source).body
        if isinstance(node, ast.Assign) and isinstance(node.targets[0], ast.Name) and node.targets[0].id == "GATE_ACTION"
    }
    assert names == {"GATE_ACTION": support.RELEASE_GATE_ACTION}
    # Whether a pipeline has a gate, and which run is the gate's, are both asked of the action's name alone.
    assert 'action.get("actionName") == GATE_ACTION' in source and "if run.action == GATE_ACTION" in source


# A rule of a stage condition that invokes a function, and one that runs commands, as the pipeline service declares them.
INVOKES = {"name": "Notify", "ruleTypeId": {"category": "Rule", "owner": "AWS", "provider": "LambdaInvoke", "version": "1"}, "configuration": {"FunctionName": "notify"}}
COMMANDS = {"name": "Run", "ruleTypeId": {"category": "Rule", "owner": "AWS", "provider": "Commands", "version": "1"}, "commands": ["./release.sh"]}
# (the member of the stage, the stage by its place, what it declares)
STAGE_RUNS_MORE = {
    "a rule that invokes a function before the production stage is entered": ("beforeEntry", -1, {"conditions": [{"result": "FAIL", "rules": [INVOKES]}]}),
    "a rule that invokes a function when the hold succeeds": ("onSuccess", 1, {"conditions": [{"result": "FAIL", "rules": [INVOKES]}]}),
    "a rule that invokes a function when the production stage fails": ("onFailure", -1, {"conditions": [{"result": "FAIL", "rules": [INVOKES]}]}),
    "a rule that runs commands when the production stage succeeds": ("onSuccess", -1, {"conditions": [{"result": "FAIL", "rules": [COMMANDS]}]}),
    "a rule that invokes a function when the source stage succeeds": ("onSuccess", 0, {"conditions": [{"result": "ROLLBACK", "rules": [INVOKES]}]}),
    "a rollback when the production stage fails": ("onFailure", -1, {"result": "ROLLBACK"}),
    "another attempt when the production stage fails": ("onFailure", -1, {"result": "RETRY", "retryConfiguration": {"retryMode": "FAILED_ACTIONS"}}),
    "a blocker": ("blockers", -1, [{"name": "Freeze", "type": "Schedule"}]),
}


def _declaring(name: str, member: str, place: int, declared) -> dict:
    """A fixture with a hold before its production stage, one of whose stages declares more than its actions."""
    declaration = _declaration(name, [_stage("Hold", "GatewayPermissionReady", "Approval", "Manual")])
    declaration["stages"][place][member] = declared
    return declaration


@pytest.mark.parametrize("case", sorted(STAGE_RUNS_MORE))
def test_a_fixture_whose_stage_declares_more_than_its_actions_is_refused(pipelines, case):
    """Only actions were looked at. A stage of a pipeline of type V2 can run rules, roll back and try again by what it declares."""
    member, place, declared = STAGE_RUNS_MORE[case]
    assert member in support.STAGE_CONDITIONS == ("beforeEntry", "onSuccess", "onFailure", "blockers")
    pipelines.create_pipeline(pipeline=_declaring("p", member, place, declared), tags=TAGS)
    stage = ("Source", "Hold", STAGE)[place]
    with pytest.raises(support.Refused, match=f"refusing to touch the pipeline p: its stage {stage} declares {member}\\. .*A fixture runs nothing but its actions"):
        support.require_fixture_pipeline(pipelines, "p")
    _nothing_was_touched(pipelines)
    # With the receipt marker in place it is refused in the same way.
    marked = _holding("m", _marker(), extra=[_stage("Hold", "GatewayPermissionReady", "Approval", "Manual")])
    marked["stages"][place][member] = declared
    pipelines.create_pipeline(pipeline=marked, tags=TAGS)
    with pytest.raises(support.Refused, match=f"its stage {stage} declares {member}"):
        support.require_fixture_pipeline(pipelines, "m")
    # Twin: the same pipeline whose stage names the member and declares nothing there is a fixture, and so is one without it.
    for number, empty in enumerate(({}, [], None)):
        pipelines.create_pipeline(pipeline=_declaring(f"empty-{number}", member, place, empty), tags=TAGS)
        assert support.require_fixture_pipeline(pipelines, f"empty-{number}")["name"] == f"empty-{number}"
    pipelines.create_pipeline(pipeline=_declaration("without", [_stage("Hold", "GatewayPermissionReady", "Approval", "Manual")]), tags=TAGS)
    assert support.require_fixture_pipeline(pipelines, "without")["name"] == "without"


def test_a_stage_that_declares_several_things_is_refused_with_all_of_them_named(pipelines):
    declaration = _declaring("p", "onSuccess", -1, {"conditions": [{"result": "FAIL", "rules": [INVOKES]}]})
    declaration["stages"][-1].update(beforeEntry={"conditions": [{"result": "FAIL", "rules": [COMMANDS]}]}, onFailure={"result": "ROLLBACK"})
    pipelines.create_pipeline(pipeline=declaration, tags=TAGS)
    with pytest.raises(support.Refused, match=f"its stage {STAGE} declares beforeEntry, onSuccess, onFailure\\. "):
        support.require_fixture_pipeline(pipelines, "p")
    # The two documented fixtures declare none of it and hold no action of the gate's name: both are taken, as before.
    assert support.require_fixture_pipeline(pipelines, FIXTURE)["name"] == FIXTURE
    hold = _stage("RegistryRoles", "GatewayPermissionReady", "Approval", "Manual")
    pipelines.create_pipeline(pipeline=_holding("documented-with-marker", _marker(), extra=[hold]), tags=TAGS)
    assert support.receipt_marker(support.require_fixture_pipeline(pipelines, "documented-with-marker")) is not None


# --- the one action a fixture may hold besides: the receipt marker -------------------------------

VARIABLES = json.dumps(
    [{"name": support.RELEASE_RECEIPT_VARIABLE, "type": "PLAINTEXT", "value": "#{codepipeline.PipelineExecutionId}"}], separators=(",", ":")
)
CODEBUILD = {"category": "Build", "owner": "AWS", "provider": "CodeBuild", "version": "1"}


def _marker(order: int | None = 2, **changed) -> dict:
    """The receipt marker as a fixture carries it: after the approval, a build action of a project that nothing creates."""
    marker = {
        "name": support.RELEASE_CANARY_ACTION,
        "actionTypeId": dict(CODEBUILD),
        "runOrder": order,
        "configuration": {"ProjectName": support.RELEASE_FIXTURE_ABSENT_PROJECT, "EnvironmentVariables": VARIABLES},
        "inputArtifacts": [{"name": "SourceArtifact"}],
        "outputArtifacts": [],
    }
    marker.update(changed)
    if order is None:
        del marker["runOrder"]
    return marker


def _holding(name: str, *more: dict, extra: list | None = None, approval: str = ACTION, approval_order: int = 1) -> dict:
    """A fixture whose production stage holds more than its approval, and whose approval has a place in that stage."""
    declaration = _declaration(name, extra)
    production = declaration["stages"][-1]["actions"]
    production[0].update(name=approval, runOrder=approval_order)
    production.extend(more)
    return declaration


def test_a_fixture_may_hold_the_receipt_marker_after_its_production_approval(pipelines):
    """One action besides sources and approvals: the mark of a pipeline that takes its approval only with a release receipt."""
    pipelines.create_pipeline(pipeline=_holding("with-marker", _marker()), tags=TAGS)
    declaration = support.require_fixture_pipeline(pipelines, "with-marker")
    marker = support.receipt_marker(declaration)
    assert (marker["name"], marker["configuration"]["ProjectName"]) == ("CanaryDeploy", "agenticai-portal-release-fixture-absent")
    assert support.names_the_receipt_variable(marker)
    # Such a fixture is started like any other.
    assert support.start_execution(pipelines, "with-marker", "request-1") and _calls(pipelines, "StartPipelineExecution") == 1
    # With a hold before the stage, with the approval of a Workstream that has a Tool Gateway, and behind a second approval.
    hold = _stage("RegistryRoles", "GatewayPermissionReady", "Approval", "Manual")
    review = {"name": "PlanReview", "actionTypeId": {"category": "Approval", "owner": "AWS", "provider": "Manual", "version": "1"}, "runOrder": 3}
    pipelines.create_pipeline(pipeline=_holding("hold-and-marker", _marker(order=4), review, extra=[hold], approval=support.RELEASE_APPROVAL_ACTIONS[1], approval_order=2), tags=TAGS)
    assert support.receipt_marker(support.require_fixture_pipeline(pipelines, "hold-and-marker"))["runOrder"] == 4
    # Twin: a fixture without the action holds no marker, and is a fixture as before.
    assert support.receipt_marker(support.require_fixture_pipeline(pipelines, FIXTURE)) is None
    # The marker without the variable is still inert, so the guard takes it: what it is handed is asked separately.
    for setting in (None, "", "[]", "{}", '[{"name":"OTHER"}]', '[{"value":"x"}]', '["CANARY_PIPELINE_EXECUTION_ID"]', "not json"):
        settings = {"ProjectName": support.RELEASE_FIXTURE_ABSENT_PROJECT, **({} if setting is None else {"EnvironmentVariables": setting})}
        assert not support.names_the_receipt_variable(support.receipt_marker(_holding("unnamed", _marker(configuration=settings))))
    both = json.dumps([{"name": "OTHER", "value": "x"}, {"name": support.RELEASE_RECEIPT_VARIABLE, "value": "y"}])
    assert support.names_the_receipt_variable(_marker(configuration={"ProjectName": support.RELEASE_FIXTURE_ABSENT_PROJECT, "EnvironmentVariables": both}))


def _settings(**changed) -> dict:
    return {"ProjectName": support.RELEASE_FIXTURE_ABSENT_PROJECT, "EnvironmentVariables": VARIABLES, **changed}


def _elsewhere(behind: bool) -> dict:
    """A fixture with the marker in a stage of its own: behind the production stage, or before it."""
    declaration = _declaration("p")
    declaration["stages"].insert(len(declaration["stages"]) if behind else 1, {"name": "Canary", "actions": [_marker(order=1)]})
    return declaration


NOT_THE_MARKER = {
    "another name": (lambda: _holding("p", _marker(name="CanaryStart")), "Prod/CanaryStart is not it: it is not named CanaryDeploy"),
    "another project": (lambda: _holding("p", _marker(configuration=_settings(ProjectName="agenticai-workload-canary"))), "its build project is not"),
    "a project that only begins like it": (
        lambda: _holding("p", _marker(configuration=_settings(ProjectName=support.RELEASE_FIXTURE_ABSENT_PROJECT + "-2"))),
        "its build project is not",
    ),
    "no project": (lambda: _holding("p", _marker(configuration={"EnvironmentVariables": VARIABLES})), "its build project is not"),
    "no settings": (lambda: _holding("p", _marker(configuration=None)), "its build project is not"),
    "a test action": (lambda: _holding("p", _marker(actionTypeId={**CODEBUILD, "category": "Test"})), "holds actions of the categories Test.*not an AWS CodeBuild"),
    "another provider": (lambda: _holding("p", _marker(actionTypeId={**CODEBUILD, "provider": "Jenkins"})), "not an AWS CodeBuild action of the category Build"),
    "another owner": (lambda: _holding("p", _marker(actionTypeId={**CODEBUILD, "owner": "Custom"})), "not an AWS CodeBuild action of the category Build"),
    "a deployment of that name": (
        lambda: _holding("p", _marker(actionTypeId={"category": "Deploy", "owner": "AWS", "provider": "CloudFormation", "version": "1"})),
        "holds actions of the categories Deploy.*not an AWS CodeBuild",
    ),
    "a function of that name": (
        lambda: _holding("p", _marker(actionTypeId={"category": "Invoke", "owner": "AWS", "provider": "Lambda", "version": "1"})),
        "holds actions of the categories Invoke.*not an AWS CodeBuild",
    ),
    "a commands action of that name": (
        lambda: _holding("p", _marker(actionTypeId={"category": "Compute", "owner": "AWS", "provider": "Commands", "version": "1"})),
        "holds actions of the categories Compute.*not an AWS CodeBuild",
    ),
    "a role of its own": (lambda: _holding("p", _marker(roleArn=f"arn:aws:iam::{ACCOUNT}:role/builds")), "names a role of its own"),
    "a stage behind": (lambda: _elsewhere(behind=True), "Canary/CanaryDeploy is not it: it does not stand in the stage Prod"),
    "a stage before": (lambda: _elsewhere(behind=False), "Canary/CanaryDeploy is not it: it does not stand in the stage Prod"),
    "before the approval": (lambda: _holding("p", _marker(order=1), approval_order=2), "not placed after the production approval"),
    "beside the approval": (lambda: _holding("p", _marker(order=1)), "not placed after the production approval"),
    "no place of its own": (lambda: _holding("p", _marker(order=None)), "not placed after the production approval"),
    "after an approval that is not the production approval": (lambda: _holding("p", _marker(), approval="Review"), "not placed after the production approval"),
    "between the two production approvals": (
        lambda: _holding("p", _marker(order=2), {"name": support.RELEASE_APPROVAL_ACTIONS[1], "actionTypeId": dict(MANUAL_APPROVAL), "runOrder": 3}),
        "not placed after the production approval",
    ),
    "beside the second of the two production approvals": (
        lambda: _holding("p", _marker(order=2), {"name": support.RELEASE_APPROVAL_ACTIONS[1], "actionTypeId": dict(MANUAL_APPROVAL), "runOrder": 2}),
        "not placed after the production approval",
    ),
    "a second one": (lambda: _holding("p", _marker(), _marker(order=3)), "holds 2 actions that are neither a source nor a manual approval"),
    "a deployment behind it": (
        lambda: _holding("p", _marker(), {"name": "Deploy", "actionTypeId": {"category": "Deploy", "owner": "AWS", "provider": "CloudFormation", "version": "1"}, "runOrder": 3}),
        "holds actions of the categories Build, Deploy.*holds 2 actions",
    ),
    "a function before it": (
        lambda: _holding("p", _marker(), extra=[_stage("Hook", "Notify", "Invoke", "Lambda")]),
        "holds actions of the categories Build, Invoke.*holds 2 actions",
    ),
}


@pytest.mark.parametrize("case", sorted(NOT_THE_MARKER))
def test_anything_but_the_receipt_marker_in_its_place_is_refused_as_before(pipelines, case):
    """Each case differs in one thing from the marker that is taken: nothing of it is started, decided or stopped."""
    declared, said = NOT_THE_MARKER[case]
    pipelines.create_pipeline(pipeline=declared(), tags=TAGS)
    with pytest.raises(support.Refused, match=said):
        support.require_fixture_pipeline(pipelines, "p")
    with pytest.raises(support.Refused, match="refusing to touch the pipeline p: it carries the tag and holds actions of the categories"):
        support.start_execution(pipelines, "p", "request-1")
    with pytest.raises(support.Refused):
        support.stop_executions(pipelines, "p", since=0)
    assert _calls(pipelines, "StartPipelineExecution") == 0 and _calls(pipelines, "StopPipelineExecution") == 0
    # Twin: the same pipeline with the marker as it is described is taken.
    pipelines.create_pipeline(pipeline=_holding("q", _marker()), tags=TAGS)
    assert support.receipt_marker(support.require_fixture_pipeline(pipelines, "q")) is not None


# --- the approval, and its token -----------------------------------------------------------------


def test_the_names_of_the_approval_a_fixture_is_made_with_are_the_ones_the_portal_answers():
    """The release approval function answers the production approval of a Workload pipeline by name and nothing else.

    Read from the product's own source as text, so that this needs none of
    the API's dependencies: a fixture made with any other name would wait
    for a decision the portal can never take.
    """
    import ast

    names = {}
    for node in ast.parse((support.API_SOURCE / "portal_api" / "release.py").read_text()).body:
        if isinstance(node, ast.Assign) and isinstance(node.targets[0], ast.Name) and node.targets[0].id in ("APPROVAL_STAGE", "APPROVAL_ACTIONS"):
            names[node.targets[0].id] = ast.literal_eval(node.value)
    assert names["APPROVAL_STAGE"] == support.RELEASE_APPROVAL_STAGE
    assert set(names["APPROVAL_ACTIONS"]) == set(support.RELEASE_APPROVAL_ACTIONS) and len(support.RELEASE_APPROVAL_ACTIONS) == 2
    # The fixture's own default is the approval of a Workstream that has no Tool Gateway.
    assert support.RELEASE_APPROVAL_ACTIONS[0] == "ProdApproval"


def test_the_receipt_marker_of_a_fixture_is_the_mark_the_portal_reads():
    """The portal tells a pipeline that takes its approval only with a release receipt by an action and a variable of these names.

    Read from the product's own source as text, like the names of the
    approval: a fixture marked with any other name is, to the portal, a
    pipeline like any other, and its approval would be offered.
    """
    import ast

    wanted = ("APPROVAL_STAGE", "RECEIPT_ACTION", "RECEIPT_VARIABLE", "ENVIRONMENT_SETTING")
    names = {}
    for node in ast.parse((support.API_SOURCE / "portal_api" / "release.py").read_text()).body:
        if isinstance(node, ast.Assign) and isinstance(node.targets[0], ast.Name) and node.targets[0].id in wanted:
            names[node.targets[0].id] = ast.literal_eval(node.value)
    assert names == {
        "APPROVAL_STAGE": support.RELEASE_APPROVAL_STAGE,
        "RECEIPT_ACTION": support.RELEASE_CANARY_ACTION,
        "RECEIPT_VARIABLE": support.RELEASE_RECEIPT_VARIABLE,
        "ENVIRONMENT_SETTING": support.ENVIRONMENT_SETTING,
    }
    # What makes a fixture reads the three names from the support module: they are these, and the project is no Workload's.
    assert (support.RELEASE_CANARY_ACTION, support.RELEASE_RECEIPT_VARIABLE) == ("CanaryDeploy", "CANARY_PIPELINE_EXECUTION_ID")
    assert support.RELEASE_FIXTURE_ABSENT_PROJECT == "agenticai-portal-release-fixture-absent"


def test_the_approval_token_is_handed_on_for_a_check_and_never_printed(pipelines, capsys):
    waiting = support.waiting_approval(pipelines, FIXTURE, STAGE, ACTION)
    assert waiting is not None and waiting["status"] == "InProgress" and support.EXECUTION_ID.fullmatch(waiting["execution_id"])
    token = waiting["token"]
    assert support.EXECUTION_ID.fullmatch(token), "a token has the form of an identifier, which is why it is withheld by value"
    support.tell(f"the approval: {waiting}")
    assert token not in capsys.readouterr().out and support.redact(json.dumps(waiting, default=str)).count("<approval token>") == 1
    # An action the pipeline does not have, and one of another stage.
    assert support.approval_of(pipelines, FIXTURE, STAGE, "ProdGatewayApproval") is None
    assert support.approval_of(pipelines, FIXTURE, "Source", ACTION) is None
    # It waits for the execution that is named, and for no other.
    assert support.waiting_approval(pipelines, FIXTURE, STAGE, ACTION, waiting["execution_id"]) is not None
    assert support.waiting_approval(pipelines, FIXTURE, STAGE, ACTION, "9a7b6c5d-1234-4abc-8def-0123456789ab") is None
    # Once it is decided nothing waits, and what was decided is told with who decided it.
    portal = pipelines.client(f"arn:aws:sts::{ACCOUNT}:assumed-role/AgenticAI-PortalReleaseApprover-nonprod/function")
    portal.put_approval_result(pipelineName=FIXTURE, stageName=STAGE, actionName=ACTION, result={"status": "Approved", "summary": "request 1"}, token=token)
    assert support.waiting_approval(pipelines, FIXTURE, STAGE, ACTION) is None
    decided = support.approval_of(pipelines, FIXTURE, STAGE, ACTION)
    assert (decided["status"], decided["summary"], decided["token"]) == ("Succeeded", "request 1", None)
    assert decided["last_updated_by"].endswith("assumed-role/AgenticAI-PortalReleaseApprover-nonprod/function")
    assert support.execution_status(pipelines, FIXTURE, waiting["execution_id"]) == "Succeeded"
    # The token decides one approval once.
    with pytest.raises(stand_ins.ServiceFailure, match="InvalidApprovalTokenException"):
        portal.put_approval_result(pipelineName=FIXTURE, stageName=STAGE, actionName=ACTION, result={"status": "Rejected", "summary": "again"}, token=token)


def test_where_a_pipeline_waits_is_read_from_its_state_by_the_names_the_state_gives(pipelines, capsys):
    """Every approval that waits, whatever it is called, and nothing that does not wait. No token is printed."""
    hold = _stage("RegistryRoles", "GatewayPermissionReady", "Approval", "Manual")
    review = {"name": "Stack.PlanReview", "actionTypeId": {"category": "Approval", "owner": "AWS", "provider": "Manual", "version": "1"}, "runOrder": 2}
    pipelines.create_pipeline(pipeline=_holding("with-hold", review, extra=[hold]), tags=TAGS)
    first = pipelines.pipelines["with-hold"]["executions"][0]["id"]  # the one of the pipeline's creation
    waits = support.approvals_that_wait(pipelines, "with-hold")
    assert [(entry["stage"], entry["action"], entry["execution_id"]) for entry in waits] == [("RegistryRoles", "GatewayPermissionReady", first)]
    assert waits[0] == {"stage": "RegistryRoles", "action": "GatewayPermissionReady", **support.approval_of(pipelines, "with-hold", "RegistryRoles", "GatewayPermissionReady")}
    support.tell(f"where it waits: {waits}")
    assert waits[0]["token"] not in capsys.readouterr().out and support.redact(json.dumps(waits, default=str)).count("<approval token>") == 1
    # Answered in the pipeline: the same execution waits at its production approval, and a second one at the hold behind it.
    operator = pipelines.client(f"arn:aws:iam::{ACCOUNT}:user/operator")
    operator.put_approval_result(pipelineName="with-hold", stageName="RegistryRoles", actionName="GatewayPermissionReady", result={"status": "Approved", "summary": "let on"}, token=waits[0]["token"])
    second = support.start_execution(pipelines, "with-hold", "request-1")
    waits = support.approvals_that_wait(pipelines, "with-hold")
    assert [(entry["stage"], entry["action"], entry["execution_id"]) for entry in waits] == [("RegistryRoles", "GatewayPermissionReady", second), (STAGE, ACTION, first)]
    assert len({entry["token"] for entry in waits}) == 2
    # The production approval is approved: its execution waits at the review in the same stage, by that review's dotted name.
    operator.put_approval_result(pipelineName="with-hold", stageName=STAGE, actionName=ACTION, result={"status": "Approved", "summary": "approved"}, token=waits[1]["token"])
    assert [(entry["stage"], entry["action"], entry["execution_id"]) for entry in support.approvals_that_wait(pipelines, "with-hold")] == [
        ("RegistryRoles", "GatewayPermissionReady", second),
        (STAGE, "Stack.PlanReview", first),
    ]
    # Twin: a pipeline at whose approvals nothing waits names none.
    support.stop_executions(pipelines, "with-hold", since=0)
    assert support.approvals_that_wait(pipelines, "with-hold") == []


def test_the_read_that_lists_where_a_pipeline_waits_withholds_every_token_it_reads(pipelines, capsys):
    """In some checks it is the only read of the state: a token that no other helper has read is not printed either."""
    hold = _stage("RegistryRoles", "GatewayPermissionReady", "Approval", "Manual")
    pipelines.create_pipeline(pipeline=_declaration("listed-only", [hold]), tags=TAGS)
    state = pipelines.get_pipeline_state(name="listed-only")
    tokens = [action["latestExecution"]["token"] for stage in state["stageStates"] for action in stage["actionStates"] if (action.get("latestExecution") or {}).get("token")]
    assert len(tokens) == 1 and support.EXECUTION_ID.fullmatch(tokens[0])
    # Twin: until a helper of this file reads it, the token is an identifier like any other, and would be printed.
    assert support.redact(f"token {tokens[0]}") == f"token {tokens[0]}"
    waits = support.approvals_that_wait(pipelines, "listed-only")
    assert [(entry["stage"], entry["action"], entry["token"]) for entry in waits] == [("RegistryRoles", "GatewayPermissionReady", tokens[0])]
    # No other helper was asked about that approval: the read itself withheld the token.
    support.tell(f"where it waits: {waits}")
    assert tokens[0] not in capsys.readouterr().out
    assert support.redact(f"token {tokens[0]}") == "token <approval token>"
    assert support.scrub({"waits": waits})["waits"][0]["token"] == "<approval token>"
    # The same for two approvals that wait at once, each with a token of its own.
    operator = pipelines.client(f"arn:aws:iam::{ACCOUNT}:user/operator")
    operator.put_approval_result(pipelineName="listed-only", stageName="RegistryRoles", actionName="GatewayPermissionReady", result={"status": "Approved", "summary": "let on"}, token=tokens[0])
    support.start_execution(pipelines, "listed-only", "request-1")
    state = json.dumps(pipelines.get_pipeline_state(name="listed-only"), default=str)
    both = support.approvals_that_wait(pipelines, "listed-only")
    assert len(both) == 2 and all(entry["token"] in state for entry in both) and tokens[0] not in {entry["token"] for entry in both}
    support.tell(f"where it waits now: {both}")
    printed = capsys.readouterr().out
    assert not any(entry["token"] in printed for entry in both) and printed.count("<approval token>") == 2


def test_a_start_that_is_repeated_with_the_same_request_token_starts_one_execution(pipelines):
    first = support.start_execution(pipelines, FIXTURE, f"{RUN}-1")
    assert support.start_execution(pipelines, FIXTURE, f"{RUN}-1") == first
    second = support.start_execution(pipelines, FIXTURE, f"{RUN}-2")
    assert second != first and len(pipelines.pipelines[FIXTURE]["executions"]) == 3  # the one of the pipeline's creation, and two
    # A stage holds one execution: the approval waits for the oldest, and the others wait before the stage.
    waiting = support.waiting_approval(pipelines, FIXTURE, STAGE, ACTION)
    assert waiting["execution_id"] not in (first, second)
    assert support.waiting_approval(pipelines, FIXTURE, STAGE, ACTION, first) is None


# --- a run stops what it started, and nothing else -------------------------------------------------


def test_only_this_runs_executions_are_stopped_and_one_that_has_ended_is_left_as_it_ended(pipelines, clock):
    earlier = support.waiting_approval(pipelines, FIXTURE, STAGE, ACTION)["execution_id"]  # somebody else's, from before the run
    since = pipelines._now().timestamp() + 0.5
    mine = support.start_execution(pipelines, FIXTURE, f"{RUN}-1")
    never_answered = pipelines.start_pipeline_execution(name=FIXTURE)["pipelineExecutionId"]  # started by the run; its id was never learned
    assert sorted(support.running_executions(pipelines, FIXTURE, [mine])) == [mine]
    assert sorted(support.running_executions(pipelines, FIXTURE, [], since)) == sorted([mine, never_answered])
    stopped = support.stop_executions(pipelines, FIXTURE, [mine], since, "left by a run")
    assert sorted(stopped) == sorted([mine, never_answered])
    assert support.execution_status(pipelines, FIXTURE, mine) == "Stopped"
    # The one from before the run still waits at its approval: it is not this run's to stop.
    assert support.execution_status(pipelines, FIXTURE, earlier) == "InProgress"
    assert support.waiting_approval(pipelines, FIXTURE, STAGE, ACTION, earlier) is not None
    # Asked again there is nothing to stop, and nothing is asked of the service to stop.
    before = _calls(pipelines, "StopPipelineExecution")
    assert support.stop_executions(pipelines, FIXTURE, [mine], since) == [] and _calls(pipelines, "StopPipelineExecution") == before
    # An execution that ended by itself between the look and the stop is left as it ended.
    third = support.start_execution(pipelines, FIXTURE, f"{RUN}-3")
    real = pipelines.stop_pipeline_execution

    def ended_meanwhile(**arguments):
        real(**arguments)
        raise stand_ins.ServiceFailure("PipelineExecutionNotStoppableException", "already in a final state")

    pipelines.stop_pipeline_execution = ended_meanwhile
    assert support.stop_executions(pipelines, FIXTURE, [third]) == []
    del pipelines.stop_pipeline_execution


def test_what_started_before_a_runs_first_start_is_told_from_the_runs_own(pipelines, clock):
    """An approval that waited when the run began was not started by it, however little earlier: it is not stopped at the end."""
    earlier = support.waiting_approval(pipelines, FIXTURE, STAGE, ACTION)["execution_id"]
    before = support.newest_start(pipelines, FIXTURE)
    assert before == pipelines.pipelines[FIXTURE]["executions"][0]["started"].timestamp()
    since = before + 0.001  # as the release module sets it: after everything that had started
    mine = support.start_execution(pipelines, FIXTURE, f"{RUN}-1")
    assert support.running_executions(pipelines, FIXTURE, [], since) == [mine]
    assert support.stop_executions(pipelines, FIXTURE, [], since) == [mine]
    assert support.execution_status(pipelines, FIXTURE, earlier) == "InProgress"
    # Twin: a moment that reaches back before it takes the earlier one for the run's.
    assert earlier in support.running_executions(pipelines, FIXTURE, [], before - 1)
    # A pipeline that has had no execution has no such moment.
    pipelines.pipelines[FIXTURE]["executions"].clear()
    assert support.newest_start(pipelines, FIXTURE) is None


def test_an_execution_that_cannot_be_stopped_is_said_and_another_failure_is_raised(pipelines, clock):
    mine = support.start_execution(pipelines, FIXTURE, f"{RUN}-1")
    pipelines.stop_pipeline_execution = lambda **_arguments: {}  # the service takes the stop, and the execution goes on
    with pytest.raises(RuntimeError, match="still on their way"):
        support.stop_executions(pipelines, FIXTURE, [mine], timeout=60)
    assert sum(clock.slept) >= 60, "it was waited for"
    pipelines.stop_pipeline_execution = lambda **_arguments: (_ for _ in ()).throw(stand_ins.ServiceFailure("AccessDeniedException"))
    with pytest.raises(stand_ins.ServiceFailure, match="AccessDeniedException"):
        support.stop_executions(pipelines, FIXTURE, [mine])
    # A reason longer than the service takes is cut, not refused.
    del pipelines.stop_pipeline_execution
    assert support.stop_executions(pipelines, FIXTURE, [mine], reason="x" * 500) == [mine]


# --- an execution is a run's by its id, and by when it started only for a start that was never answered ---


def _later(pipelines, seconds: float) -> None:
    """Time passes in the pipeline service."""
    pipelines._shared["clock"][0] += seconds


def test_an_execution_somebody_starts_by_hand_during_a_run_is_not_stopped_with_the_runs_own(pipelines, clock):
    """Every start of the run was answered, so the run knows its executions by their ids and takes no other."""
    since = pipelines._now().timestamp() + 0.5
    mine = support.start_execution(pipelines, FIXTURE, f"{RUN}-1")
    by_hand = pipelines.start_pipeline_execution(name=FIXTURE)["pipelineExecutionId"]  # a person's, for a decision by hand
    # One start asked for and one answered: no execution is taken by when it started.
    assert support.unanswered_window(since, 1, 1, since + 1) == (None, None)
    assert support.stop_executions(pipelines, FIXTURE, [mine], None, "the run's own") == [mine]
    assert support.execution_status(pipelines, FIXTURE, by_hand) == "InProgress", "an execution the run did not start was stopped"
    # Twin: with the moment of the run's first start and no end to it, as the modules did before, it is taken for the run's.
    assert support.running_executions(pipelines, FIXTURE, [], since) == [by_hand]


def test_an_execution_whose_start_was_never_answered_is_taken_by_when_it_started_and_a_later_one_is_not(pipelines, clock):
    since = pipelines._now().timestamp() + 0.5
    mine = support.start_execution(pipelines, FIXTURE, f"{RUN}-1")
    asked_at = pipelines._now().timestamp()
    never_answered = pipelines.start_pipeline_execution(name=FIXTURE)["pipelineExecutionId"]  # the run's: its answer never came
    _later(pipelines, support.UNANSWERED_START_SECONDS + 100)
    by_hand = pipelines.start_pipeline_execution(name=FIXTURE)["pipelineExecutionId"]  # a person's, started much later
    # Two starts asked for and one answered: what began within five minutes of the second start is the run's.
    window = support.unanswered_window(since, 2, 1, asked_at)
    assert window == (since, asked_at + support.UNANSWERED_START_SECONDS)
    assert sorted(support.running_executions(pipelines, FIXTURE, [mine], *window)) == sorted([mine, never_answered])
    said = []
    real = pipelines.stop_pipeline_execution
    pipelines.stop_pipeline_execution = lambda **asked: (said.append((asked["pipelineExecutionId"], asked["reason"])), real(**asked))[1]
    stopped = support.stop_executions(pipelines, FIXTURE, [mine], window[0], "started by the run", until=window[1], reason_by_start="taken by when it started")
    assert sorted(stopped) == sorted([mine, never_answered]) and support.execution_status(pipelines, FIXTURE, by_hand) == "InProgress"
    # Each is told how it was taken for the run's.
    assert dict(said) == {mine: "started by the run", never_answered: "taken by when it started"}
    # A state file that does not say when the last start was asked for has no end to its window, as before.
    assert support.unanswered_window(since, 2, 1, None) == (since, None)


def test_what_the_pipeline_service_says_of_a_source_action_that_failed_is_handed_on(pipelines, clock):
    assert support.source_of(pipelines, FIXTURE) == {
        "status": "Succeeded",
        "execution_id": pipelines.pipelines[FIXTURE]["executions"][0]["id"],
        "message": None,
    }
    pipelines.fail_source("The provided role does not have permissions")
    failed = support.start_execution(pipelines, FIXTURE, f"{RUN}-1")
    assert support.source_of(pipelines, FIXTURE) == {"status": "Failed", "execution_id": failed, "message": "The provided role does not have permissions"}
    # It ended there: it is not on its way, and no approval is its own. The one before it still waits.
    assert support.execution_status(pipelines, FIXTURE, failed) == "Failed" and failed not in support.running_executions(pipelines, FIXTURE, since=0)
    assert support.waiting_approval(pipelines, FIXTURE, STAGE, ACTION, failed) is None
    assert support.waiting_approval(pipelines, FIXTURE, STAGE, ACTION) is not None
    # Twin: a source that is only slow. The execution is on its way, and goes on to the stage when the source hands over.
    pipelines.hold_source(FIXTURE)
    slow = support.start_execution(pipelines, FIXTURE, f"{RUN}-2")
    assert support.source_of(pipelines, FIXTURE)["status"] == "InProgress" and slow in support.running_executions(pipelines, FIXTURE, since=0)
    pipelines.release_source(FIXTURE)
    assert support.source_of(pipelines, FIXTURE)["status"] == "Succeeded" and support.execution_status(pipelines, FIXTURE, slow) == "InProgress"
    # A pipeline whose state holds no stage has no source to speak of.
    assert support.source_of(types.SimpleNamespace(get_pipeline_state=lambda name: {"stageStates": []}), FIXTURE) is None


def test_the_stand_in_answers_for_an_approval_that_waits_as_the_pipeline_service_was_measured_to(pipelines):
    """Measured on 2026-11-30: the state of an approval that waits holds no time. Its action execution's start does."""
    waiting = support.waiting_approval(pipelines, FIXTURE, STAGE, ACTION)
    latest = pipelines.get_pipeline_state(name=FIXTURE)["stageStates"][1]["actionStates"][0]["latestExecution"]
    assert latest["status"] == "InProgress" and latest["token"] == waiting["token"] and "lastStatusChange" not in latest, sorted(latest)
    assert waiting["changed_at"] is None
    runs = pipelines.list_action_executions(pipelineName=FIXTURE, filter={"pipelineExecutionId": waiting["execution_id"]})["actionExecutionDetails"]
    approval = next(run for run in runs if (run["stageName"], run["actionName"]) == (STAGE, ACTION))
    assert approval["status"] == "InProgress" and approval["startTime"] is not None and approval["pipelineExecutionId"] == waiting["execution_id"]
    # What each action was given says what kind of action it is, as the API reference lists it: nothing here deploys.
    kinds = {run["actionName"]: (run["input"]["actionTypeId"]["category"], run["input"]["actionTypeId"]["provider"]) for run in runs}
    assert kinds == {"Source": ("Source", "S3"), ACTION: ("Approval", "Manual")} and all("roleArn" not in run["input"] for run in runs), kinds
    # The state names the approval's run by its id, and `approval_began` reads when that run started.
    began = support.approval_began(pipelines, FIXTURE, STAGE, ACTION, waiting["execution_id"], waiting["action_execution_id"])
    assert began == {"started": approval["startTime"].timestamp(), "runs_in_progress": 1, "named_by_the_state": True}, began
    assert waiting["action_execution_id"] == approval["actionExecutionId"] != waiting["token"]
    # Twins: a state that names another run is told from one that names this run, and one that names none is not judged.
    assert support.approval_began(pipelines, FIXTURE, STAGE, ACTION, waiting["execution_id"], "another-run")["named_by_the_state"] is False
    assert support.approval_began(pipelines, FIXTURE, STAGE, ACTION, waiting["execution_id"])["named_by_the_state"] is None
    # Twin: once it is decided, the state says when, and no run of the approval is in progress any more.
    approved = {"status": "Approved", "summary": "x"}
    pipelines.put_approval_result(pipelineName=FIXTURE, stageName=STAGE, actionName=ACTION, result=approved, token=waiting["token"])
    decided = support.approval_of(pipelines, FIXTURE, STAGE, ACTION)
    assert decided["status"] == "Succeeded" and decided["changed_at"] is not None
    after = support.approval_began(pipelines, FIXTURE, STAGE, ACTION, waiting["execution_id"], waiting["action_execution_id"])
    assert after == {"started": None, "runs_in_progress": 0, "named_by_the_state": None}, after
    # The runs of another execution are not among those of this one.
    other = support.start_execution(pipelines, FIXTURE, f"{RUN}-1")
    listed = pipelines.list_action_executions(pipelineName=FIXTURE, filter={"pipelineExecutionId": other})["actionExecutionDetails"]
    assert {run["pipelineExecutionId"] for run in listed} == {other} and {run["stageName"] for run in listed} == {"Source", STAGE}


# --- what a killed run left waiting is stopped from its state file ---------------------------------


def _killed(tmp_path: Path, pipelines, ids: list[str], since: float, pipeline: str = FIXTURE, **more):
    journal = support.Journal("release", RUN, {"api": API, "region": REGION, "pool": "pool", "platform_account": ACCOUNT}, directory=tmp_path)
    journal.intend("executions", "pipeline_execution", pipeline=pipeline, execution_ids=ids, since=since, **more)
    asked: list[tuple[str, str, str]] = []

    def client(account: str, service: str, region: str):
        asked.append((account, service, region))
        assert service == "codepipeline", service
        return pipelines

    def run(execute: bool) -> tuple[int, list[str]]:
        said: list[str] = []
        return recover.recover(support.Journal.read(journal.path), client, execute, True, said.append, limit=60), said

    return journal, asked, run


def test_a_recovery_stops_the_executions_a_killed_run_left_waiting(pipelines, clock, tmp_path):
    earlier = support.waiting_approval(pipelines, FIXTURE, STAGE, ACTION)["execution_id"]
    since = pipelines._now().timestamp() + 0.5
    mine = support.start_execution(pipelines, FIXTURE, f"{RUN}-1")
    journal, asked, run = _killed(tmp_path, pipelines, [mine], since)
    # Without --execute: what is pending and how to do it by hand, and no call.
    code, said = run(False)
    text = "\n".join(said)
    assert code == 0 and asked == [] and "1 pending" in said[0] and "dry run: nothing was changed" in said[-1]
    assert f"aws codepipeline stop-pipeline-execution --pipeline-name {FIXTURE}" in text and "--abandon" in text and mine in text
    assert support.execution_status(pipelines, FIXTURE, mine) == "InProgress" and ACCOUNT not in text
    # With it: this run's execution is stopped, the earlier one is not, and the file is removed.
    code, said = run(True)
    assert code == 0 and not journal.path.exists(), said
    assert support.execution_status(pipelines, FIXTURE, mine) == "Stopped" and support.execution_status(pipelines, FIXTURE, earlier) == "InProgress"
    assert asked == [("platform", "codepipeline", REGION)] and "1 stopped" in "\n".join(said)
    assert recover.needed_accounts(journal) == ["platform"]


def test_a_recovery_finds_an_execution_whose_start_was_never_answered_by_when_it_started(pipelines, clock, tmp_path):
    since = pipelines._now().timestamp() + 0.5
    never_answered = pipelines.start_pipeline_execution(name=FIXTURE)["pipelineExecutionId"]
    journal, _asked, run = _killed(tmp_path, pipelines, [], since)
    code, said = run(False)
    assert "not known by id" in "\n".join(said)
    code, said = run(True)
    assert code == 0 and support.execution_status(pipelines, FIXTURE, never_answered) == "Stopped" and not journal.path.exists()
    # Run again on a file of a run whose execution had ended by itself: nothing is stopped, and the file is removed.
    again, _asked, run = _killed(tmp_path, pipelines, [never_answered], since)
    before = _calls(pipelines, "StopPipelineExecution")
    assert run(True)[0] == 0 and _calls(pipelines, "StopPipelineExecution") == before and not again.path.exists()


def test_a_recovery_leaves_an_execution_that_somebody_started_by_hand_after_the_runs_own(pipelines, clock, tmp_path):
    """The state file says that every start of the run was answered: the run's executions are known by their ids."""
    since = pipelines._now().timestamp() + 0.5
    asked_at = pipelines._now().timestamp()
    mine = support.start_execution(pipelines, FIXTURE, f"{RUN}-1")
    by_hand = pipelines.start_pipeline_execution(name=FIXTURE)["pipelineExecutionId"]  # a person's, started before the recovery
    journal, _asked, run = _killed(tmp_path, pipelines, [mine], since, asked=1, asked_at=asked_at)
    code, said = run(False)
    assert "not answered" not in "\n".join(said) and mine in "\n".join(said)
    code, said = run(True)
    assert code == 0 and not journal.path.exists() and "1 stopped" in "\n".join(said), said
    assert support.execution_status(pipelines, FIXTURE, mine) == "Stopped"
    assert support.execution_status(pipelines, FIXTURE, by_hand) == "InProgress", "the recovery stopped an execution the run did not start"


def test_a_recovery_takes_by_its_start_only_the_execution_of_a_start_that_was_never_answered(pipelines, clock, tmp_path):
    since = pipelines._now().timestamp() + 0.5
    mine = support.start_execution(pipelines, FIXTURE, f"{RUN}-1")
    asked_at = pipelines._now().timestamp()
    never_answered = pipelines.start_pipeline_execution(name=FIXTURE)["pipelineExecutionId"]
    _later(pipelines, support.UNANSWERED_START_SECONDS + 100)
    by_hand = pipelines.start_pipeline_execution(name=FIXTURE)["pipelineExecutionId"]
    journal, _asked, run = _killed(tmp_path, pipelines, [mine], since, asked=2, asked_at=asked_at)
    code, said = run(False)
    assert "and 1 whose start was not answered, looked for by when it started" in "\n".join(said), said
    code, said = run(True)
    assert code == 0 and not journal.path.exists() and "2 stopped" in "\n".join(said), said
    assert (support.execution_status(pipelines, FIXTURE, mine), support.execution_status(pipelines, FIXTURE, never_answered)) == ("Stopped", "Stopped")
    assert support.execution_status(pipelines, FIXTURE, by_hand) == "InProgress", "an execution that began long after the unanswered start was stopped"
    # Twin: a state file of an earlier version of the modules does not count its starts. Everything after the first start is taken, as then.
    again, _asked, run = _killed(tmp_path, pipelines, [mine], since)
    assert run(True)[0] == 0 and support.execution_status(pipelines, FIXTURE, by_hand) == "Stopped"


def test_a_recovery_does_not_stop_an_execution_of_a_pipeline_without_the_fixture_tag(pipelines, clock, tmp_path):
    pipelines.create_pipeline(pipeline=_declaration("agenticai-workload-ws1-agent"), tags=[{"key": "tenant-id", "value": "ws1"}])
    waiting = support.approval_of(pipelines, "agenticai-workload-ws1-agent", STAGE, ACTION)["execution_id"]
    journal, _asked, run = _killed(tmp_path, pipelines, [waiting], 0, pipeline="agenticai-workload-ws1-agent")
    code, said = run(True)
    assert code == 1 and journal.path.exists() and _calls(pipelines, "StopPipelineExecution") == 0
    assert any(line.startswith("GIVEN UP") and "not tagged purpose=portal-release-validation" in line for line in said)
    assert support.execution_status(pipelines, "agenticai-workload-ws1-agent", waiting) == "InProgress"
    assert clock.slept == [], "a refusal that waiting does not change is given up at once"


@pytest.mark.parametrize(
    "change",
    [
        {"pipeline": "a pipeline/Prod/ProdApproval"},
        {"pipeline": None},
        {"execution_ids": ["*"]},
        {"execution_ids": "all"},
        {"execution_ids": [None]},
        {"since": "yesterday"},
        {"since": None},
        {"asked": "all", "asked_at": 1_800_000_000},
        {"asked": 0, "asked_at": 1_800_000_000},
        {"asked": 2},
        {"asked": 2, "asked_at": "then"},
        {"asked": True, "asked_at": 1_800_000_000},
    ],
)
def test_a_state_file_that_names_what_a_run_does_not_start_is_refused_before_anything_is_stopped(pipelines, clock, tmp_path, change):
    mine = support.start_execution(pipelines, FIXTURE, f"{RUN}-1")
    journal, asked, run = _killed(tmp_path, pipelines, [mine], 0)
    document = json.loads(journal.path.read_text())
    document["pending"]["executions"].update(change)
    journal.path.write_text(json.dumps(document))
    with pytest.raises(support.Refused, match="Nothing was changed"):
        run(True)
    assert asked == [] and support.execution_status(pipelines, FIXTURE, mine) == "InProgress"



# --- change proposals: what a run left waiting is settled, and nothing else ---------------------------

TENANT, WORKSTREAM = "ws1", "alpha-agent"


class Proposals:
    """A portal's proposals as far as settling them goes: the list, a withdrawal and a rejection. A token is the person's name."""

    def __init__(self, taken: bool = True) -> None:
        self.items: dict[str, dict] = {}
        self.asked: list[tuple[str, str, str]] = []
        self.taken = taken  # False: the deployment does not take proposals
        self.refuses: int | None = None  # the status every decision is answered with, when the portal refuses them all

    def add(self, name: str, by: str, reason: str, status: str = "proposed", tenant: str = TENANT, agent: str = WORKSTREAM) -> str:
        proposal_id = f"{tenant}.{agent}.20261130T0600{len(self.items):02d}Z-{len(self.items):012x}"
        self.items[name] = {"proposal_id": proposal_id, "tenant_id": tenant, "agent_id": agent, "status": status, "reason": reason, "by": by}
        return proposal_id

    def status(self, name: str) -> str:
        return self.items[name]["status"]

    def call(self, api, method, path, token=None, body=None, timeout=40, tries=1):
        assert api == API, api
        self.asked.append((method, path.split("?")[0], token))
        if method == "GET":
            if not self.taken:
                return 404, {"detail": "Change proposals are not switched on in this deployment."}
            wanted = dict(part.split("=") for part in path.split("?")[1].split("&"))
            asked_for = (wanted["tenant_id"], wanted["agent_id"], wanted["status"])
            found = [item for item in self.items.values() if (item["tenant_id"], item["agent_id"], item["status"]) == asked_for]
            return 200, [{**{key: value for key, value in item.items() if key != "by"}, "proposed_by_me": item["by"] == token} for item in found]
        _, _, proposal_id, action = path.split("/")
        item = next(item for item in self.items.values() if item["proposal_id"] == proposal_id)
        assert body and len(body["reason"]) >= 10, body
        if self.refuses:
            return self.refuses, {"detail": "refused"}
        if item["status"] != "proposed":
            return 409, {"detail": "this proposal is settled"}
        if (item["by"] == token) is not (action == "withdraw"):
            return 403, {"detail": "not this person's to settle"}
        item["status"], item["settled_by"] = ("withdrawn" if action == "withdraw" else "rejected"), token
        return 200, {"status": item["status"]}


@pytest.fixture
def portal(monkeypatch):
    proposals = Proposals()
    monkeypatch.setattr(support, "api_call", proposals.call)
    proposals.add("mine", f"{RUN}-platform@example.com", f"Live validation {RUN}: proposed by platform.")
    proposals.add("settled", f"{RUN}-platform@example.com", f"Live validation {RUN}: an earlier one.", status="approved")
    proposals.add("somebody's", "ann@example.com", "The agents of the tenant need the second tool.")
    proposals.add("elsewhere", f"{RUN}-platform@example.com", f"Live validation {RUN}: of another Workstream.", agent="beta-agent")
    return proposals


def test_only_a_proposal_that_waits_and_names_the_run_is_found_and_it_is_settled_by_who_may(portal):
    maker, second, where = f"{RUN}-platform@example.com", f"{RUN}-platform_b@example.com", (TENANT, WORKSTREAM, RUN)
    found = support.waiting_proposals(API, second, *where)
    # Not the one that is settled, not the one of another Workstream, and never the one a person made.
    assert [item["proposal_id"] for item in found] == [portal.items["mine"]["proposal_id"]]
    for marker in ("portal-live-", "", "*", "The agents"):
        with pytest.raises(support.Refused, match="not the marker of a run"):
            support.waiting_proposals(API, second, TENANT, WORKSTREAM, marker)
    with pytest.raises(support.Refused, match="named by its tenant and its agent id"):
        support.waiting_proposals(API, second, "ws1&status=approved", WORKSTREAM, RUN)
    with pytest.raises(support.Refused, match="not by 'approve'"):
        support.settle_proposals(API, second, *where, "approve")
    # A withdrawal is its maker's, and a rejection another person's: neither is asked of the wrong one.
    before = len(portal.asked)
    assert support.settle_proposals(API, second, *where, "withdraw") == [] and support.settle_proposals(API, maker, *where, "reject") == []
    assert [method for method, _path, _who in portal.asked[before:]] == ["GET", "GET"] and portal.status("mine") == "proposed"
    assert support.settle_proposals(API, maker, *where, "withdraw") == [portal.items["mine"]["proposal_id"]]
    assert portal.status("mine") == "withdrawn" and portal.status("somebody's") == "proposed" and portal.status("elsewhere") == "proposed"
    # Twin: one of the run that another of its people rejects.
    portal.add("left", maker, f"Live validation {RUN}: left waiting.")
    assert support.settle_proposals(API, second, *where, "reject") == [portal.items["left"]["proposal_id"]]
    assert portal.items["left"]["settled_by"] == second and portal.status("somebody's") == "proposed"
    assert support.waiting_proposals(API, second, *where) == []


def test_a_proposal_that_was_settled_meanwhile_is_left_and_a_refusal_is_raised_to_be_tried_again(portal, monkeypatch):
    maker, where = f"{RUN}-platform@example.com", (TENANT, WORKSTREAM, RUN)
    portal.refuses = 409  # settled by somebody else between the list and the request
    assert support.settle_proposals(API, maker, *where, "withdraw") == []
    portal.refuses = 403
    with pytest.raises(RuntimeError, match="was answered 403"):
        support.settle_proposals(API, maker, *where, "withdraw")
    # A deployment that takes no proposals: none can wait there, and nothing is asked for.
    monkeypatch.setattr(support, "api_call", Proposals(taken=False).call)
    assert support.waiting_proposals(API, maker, *where) == [] and support.settle_proposals(API, maker, *where, "reject") == []


class Pool:
    """A user pool as far as the recovery uses one: users are made, put into a group and deleted."""

    def __init__(self, users: tuple[str, ...] = ()) -> None:
        self.users: dict[str, str | None] = dict.fromkeys(users)
        self.asked: list[tuple[str, str]] = []

    def admin_create_user(self, UserPoolId, Username, **_more):  # noqa: N803 - the SDK's own names
        self.asked.append(("create", Username))
        self.users[Username] = None

    def admin_set_user_password(self, **_asked):
        pass

    def admin_add_user_to_group(self, UserPoolId, Username, GroupName):  # noqa: N803
        self.users[Username] = GroupName

    def admin_delete_user(self, UserPoolId, Username):  # noqa: N803
        self.asked.append(("delete", Username))
        if Username not in self.users:
            raise stand_ins.ServiceFailure("UserNotFoundException")
        del self.users[Username]


def _killed_while_proposing(tmp_path: Path, users: Pool, api: str = API, **changed):
    people = [f"{RUN}-platform@example.com", f"{RUN}-platform_b@example.com"]
    users.users.update(dict.fromkeys(people, "platform-engineering"))
    journal = support.Journal("proposals", RUN, {"api": api, "region": REGION, "pool": "pool", "platform_account": ACCOUNT}, directory=tmp_path)
    journal.intend("users", "users", pool="pool", usernames=people)
    entry = {"tenant_id": TENANT, "agent_id": WORKSTREAM, "pool": "pool", "client": "client", "group": "platform-engineering", **changed}
    journal.intend("proposals", "proposals", **entry)
    asked: list[tuple[str, str, str]] = []

    def client(account: str, service: str, region: str):
        asked.append((account, service, region))
        assert service == "cognito-idp", service
        return users

    def run(execute: bool) -> tuple[int, list[str]]:
        said: list[str] = []
        return recover.recover(support.Journal.read(journal.path), client, execute, True, said.append, limit=60), said

    return journal, asked, run


def test_a_recovery_rejects_the_proposals_a_killed_run_left_waiting_as_a_user_it_makes_and_deletes(portal, clock, tmp_path, monkeypatch):
    pool = Pool()
    # The user the recovery makes is signed in as itself: its token is its name here.
    monkeypatch.setattr(support, "sign_in_local", lambda idp, pool_id, client, username, secret: {"IdToken": username})
    journal, asked, run = _killed_while_proposing(tmp_path, pool)
    # Without --execute: what is pending and how to do it by hand, and nothing is asked of the pool or of the portal.
    code, said = run(False)
    text = "\n".join(said)
    assert code == 0 and asked == [] and portal.asked == [] and "2 pending" in said[0], said
    assert f"reject every proposal that waits and whose reason names {RUN}" in text and API in text and ACCOUNT not in text
    # With it: the run's proposal is rejected by a second person, made in the group the run recorded and deleted again.
    code, said = run(True)
    made = f"{RUN}-recover@example.com"
    assert code == 0 and not journal.path.exists(), said
    assert portal.status("mine") == "rejected" and portal.items["mine"]["settled_by"] == made
    # Neither a proposal of a person nor one of another Workstream was touched, and none was withdrawn or approved.
    assert (portal.status("somebody's"), portal.status("elsewhere"), portal.status("settled")) == ("proposed", "proposed", "approved")
    assert {path.rsplit("/", 1)[-1] for method, path, _who in portal.asked if method == "POST"} == {"reject"}
    # The proposals first, while the people who may have made them exist, then the users: the pool is left without any of the run.
    assert ("create", made) in pool.asked and pool.asked.index(("create", made)) < pool.asked.index(("delete", f"{RUN}-platform@example.com"))
    assert pool.users == {} and "1 rejected" in "\n".join(said)


def test_a_recovery_that_cannot_settle_a_proposal_says_so_keeps_the_file_and_leaves_no_user_of_its_own(portal, clock, tmp_path, monkeypatch):
    pool = Pool()
    monkeypatch.setattr(support, "sign_in_local", lambda idp, pool_id, client, username, secret: {"IdToken": username})
    journal, _asked, run = _killed_while_proposing(tmp_path, pool)
    portal.refuses = 503
    code, said = run(True)
    left = json.loads(journal.path.read_text())["pending"]
    assert code == 1 and sorted(left) == ["proposals"], (said, left)
    assert any(line.startswith("GIVEN UP") and "reject every proposal that waits" in line for line in said), said
    # Tried again and again with a user made anew each time, and none of them is left: not in the pool, not in the file.
    assert portal.status("mine") == "proposed" and pool.users == {} and sum(clock.slept) >= 60
    # Twin: when the portal takes the decision again, the same command finishes.
    portal.refuses = None
    code, said = run(True)
    assert code == 0 and not journal.path.exists() and portal.status("mine") == "rejected"


@pytest.mark.parametrize(
    "api, change",
    [
        ("http://portal.example/api/v1", {}),
        ("https://portal.example/api/v1?next=https://elsewhere.example", {}),
        ("", {}),
        (API, {"tenant_id": "ws1/../ws2"}),
        (API, {"agent_id": None}),
        (API, {"group": ""}),
        (API, {"client": None}),
        (API, {"pool": 7}),
    ],
)
def test_a_state_file_that_names_no_portal_or_no_workstream_is_refused_before_a_user_is_made(portal, clock, tmp_path, api, change):
    pool = Pool()
    journal, asked, run = _killed_while_proposing(tmp_path, pool, api, **change)
    with pytest.raises(support.Refused, match="Nothing was changed"):
        run(True)
    assert asked == [] and portal.asked == [] and not [name for what, name in pool.asked if what == "create"] and journal.path.exists()


# --- what a role may do, asked of IAM ----------------------------------------------------------------

TABLE = f"arn:aws:dynamodb:{REGION}:{ACCOUNT}:table/portal-audit"
PROPOSER = f"arn:aws:iam::{ACCOUNT}:role/AgenticAI-PortalProposer-nonprod"
CHANGE_APPROVER = f"arn:aws:iam::{ACCOUNT}:role/AgenticAI-PortalChangeApprover-nonprod"


def _audit_keys() -> dict[str, list[str]]:
    """The partitions the stack lets each proposal function write, and both read, as its source declares them."""
    source = (support.BLUEPRINT / "packages" / "agent-factory-portal" / "src" / "portal-actions-construct.ts").read_text()
    found = {}
    for name in ("PORTAL_PROPOSER_AUDIT_KEYS", "PORTAL_CHANGE_APPROVER_AUDIT_KEYS", "PORTAL_PROPOSAL_AUDIT_READ_KEYS"):
        declared = re.search(rf"export const {name}: readonly string\[\] = \[([^\]]*)\];", source)
        assert declared, f"{name} is not declared as a list of leading keys any more"
        found[name] = re.findall(r'"([^"]+)"', declared.group(1))
    return found


class Simulator:
    """IAM's policy simulator for the two proposal roles, as the stack declares their audit statements.

    Each statement allows its actions on the table when every leading key
    of the request matches one of its patterns. A request that carries no
    key matches, as such a condition does in IAM, and the answer then says
    that the key was missing.
    """

    def __init__(self) -> None:
        keys = _audit_keys()
        read = ("dynamodb:Query", keys["PORTAL_PROPOSAL_AUDIT_READ_KEYS"])
        self.statements = {
            PROPOSER: [read, ("dynamodb:PutItem", keys["PORTAL_PROPOSER_AUDIT_KEYS"])],
            CHANGE_APPROVER: [read, ("dynamodb:PutItem", keys["PORTAL_CHANGE_APPROVER_AUDIT_KEYS"])],
        }
        self.asked: list[dict] = []
        self.drops_the_context = False  # a simulation that does not take the key it was handed

    def simulate_principal_policy(self, PolicySourceArn, ActionNames, ResourceArns, ContextEntries=None):  # noqa: N803 - the SDK's own names
        import fnmatch

        self.asked.append({"role": PolicySourceArn, "action": ActionNames, "resource": ResourceArns, "context": ContextEntries})
        (action,), (resource,) = ActionNames, ResourceArns
        entries = [] if self.drops_the_context else (ContextEntries or [])
        handed = [value for entry in entries if entry["ContextKeyName"] == "dynamodb:LeadingKeys" for value in entry["ContextKeyValues"]]
        allowed = resource == TABLE and any(
            action == allows and all(any(fnmatch.fnmatchcase(key, pattern) for pattern in patterns) for key in handed)
            for allows, patterns in self.statements[PolicySourceArn]
        )
        result = {"EvalActionName": action, "EvalDecision": "allowed" if allowed else "implicitDeny"}
        result["ResourceSpecificResults"] = [{"EvalResourceName": resource, "MissingContextValues": [] if handed else ["dynamodb:LeadingKeys"]}]
        return {"EvaluationResults": [result]}


def test_each_proposal_role_is_asked_about_a_partition_and_is_allowed_its_own_and_not_the_others():
    iam = Simulator()
    keys = {part: partition.format(tenant_id="ws1", agent_id="alpha-agent") for part, partition in support.PROPOSAL_PARTITIONS.items()}
    assert keys == {"proposer": "PROPOSAL-REQUESTS#ws1/alpha-agent", "change approver": "PROPOSALS#ws1/alpha-agent"}
    for role, own, other in ((PROPOSER, "proposer", "change approver"), (CHANGE_APPROVER, "change approver", "proposer")):
        assert support.simulated(iam, role, "dynamodb:PutItem", TABLE, keys[own]) == "allowed"
        assert support.simulated(iam, role, "dynamodb:PutItem", TABLE, keys[other]) == "implicitDeny", f"{role} may write the other's partition"
        # Both read both, and neither writes a release decision or changes what is written.
        assert support.simulated(iam, role, "dynamodb:Query", TABLE, keys[other]) == "allowed"
        release = support.RELEASE_PARTITION.format(tenant_id="ws1", agent_id="alpha-agent")
        assert release == "RELEASE#ws1/alpha-agent" and support.simulated(iam, role, "dynamodb:PutItem", TABLE, release) == "implicitDeny"
        assert support.simulated(iam, role, "dynamodb:DeleteItem", TABLE, keys[own]) == "implicitDeny"
    # The key was handed to IAM as the one value of a list, under the name of the condition key.
    context = iam.asked[0]["context"]
    assert context == [{"ContextKeyName": "dynamodb:LeadingKeys", "ContextKeyValues": [keys["proposer"]], "ContextKeyType": "stringList"}], context


def test_a_decision_that_was_made_without_the_partition_key_is_not_taken_for_an_answer():
    """A condition that must hold for every leading key holds for a request that carries none: IAM then says `allowed` for any partition."""
    iam = Simulator()
    other = support.PROPOSAL_PARTITIONS["change approver"].format(tenant_id="ws1", agent_id="alpha-agent")
    # What such a simulation answers: the proposer's role may write the change approver's partition.
    iam.drops_the_context = True
    assert iam.simulate_principal_policy(PROPOSER, ["dynamodb:PutItem"], [TABLE])["EvaluationResults"][0]["EvalDecision"] == "allowed"
    with pytest.raises(RuntimeError, match="without the partition key it was handed"):
        support.simulated(iam, PROPOSER, "dynamodb:PutItem", TABLE, other)
    # Twin: with the key taken into account the same question is answered, and with no.
    iam.drops_the_context = False
    assert support.simulated(iam, PROPOSER, "dynamodb:PutItem", TABLE, other) == "implicitDeny"
    # A question that names no partition is asked without one, and its answer is handed on (the release role and a pipeline).
    approval = f"arn:aws:codepipeline:{REGION}:{ACCOUNT}:{FIXTURE}/Prod/ProdApproval"
    assert support.simulated(iam, PROPOSER, "codepipeline:PutApprovalResult", approval) == "implicitDeny"
    assert iam.asked[-1]["context"] is None
    # More than one result for one action on one resource is not an answer either.
    iam.simulate_principal_policy = lambda **asked: {"EvaluationResults": [{"EvalDecision": "allowed"}, {"EvalDecision": "implicitDeny"}]}
    with pytest.raises(RuntimeError, match="2 results"):
        support.simulated(iam, PROPOSER, "dynamodb:PutItem", TABLE, other)


def test_the_partitions_the_roles_are_asked_about_are_the_ones_the_product_writes():
    """Read from the product's own source as text, so that this needs none of the API's dependencies."""
    import ast

    made = {}
    for node in ast.parse((support.API_SOURCE / "portal_api" / "aws" / "audit.py").read_text()).body:
        if isinstance(node, ast.FunctionDef) and node.name in ("proposal_requests_key", "proposals_key", "release_key"):
            returned = next(statement.value for statement in node.body if isinstance(statement, ast.Return))
            assert isinstance(returned, ast.JoinedStr), f"{node.name} no longer builds its key from a template"
            made[node.name] = "".join(part.value if isinstance(part, ast.Constant) else "{" + part.value.id + "}" for part in returned.values)
    assert made == {
        "proposal_requests_key": support.PROPOSAL_PARTITIONS["proposer"],
        "proposals_key": support.PROPOSAL_PARTITIONS["change approver"],
        "release_key": support.RELEASE_PARTITION,
    }, made
    # And each is a partition the stack lets that function write: the pattern of its role's condition matches it.
    import fnmatch

    keys = _audit_keys()
    for part, declared in (("proposer", "PORTAL_PROPOSER_AUDIT_KEYS"), ("change approver", "PORTAL_CHANGE_APPROVER_AUDIT_KEYS")):
        key = support.PROPOSAL_PARTITIONS[part].format(tenant_id="ws1", agent_id="alpha-agent")
        assert any(fnmatch.fnmatchcase(key, pattern) for pattern in keys[declared]), (key, keys[declared])
        the_other = {"proposer": "change approver", "change approver": "proposer"}[part]
        other = support.PROPOSAL_PARTITIONS[the_other].format(tenant_id="ws1", agent_id="alpha-agent")
        assert not any(fnmatch.fnmatchcase(other, pattern) for pattern in keys[declared]), (other, keys[declared])


# --- the release approval module's own promises, without a portal and without AWS ------------------
#
# The module runs against real accounts, so what it promises never to do must hold before it is run there.
# It is loaded here as pytest loads it, with the variables it asks for set for the import only, and its own
# functions are called against the stand-in pipeline service and against a portal that is a function of
# this file. While it is loaded no connection can be opened, and no session of the SDK can be built.

RELEASE_MODULE = "test_agent_factory_portal_release"
HOLD = ("RegistryRoles", "GatewayPermissionReady")
# What the module asks for in its environment before it loads. The address is one that nothing serves.
RELEASE_SETTINGS = {
    "PORTAL_API_BASE_URL": "https://portal.invalid/api/v1",
    "PORTAL_RELEASE": "1",
    "PORTAL_REGION": REGION,
    "PORTAL_USER_POOL_ID": "eu-west-1_Example01",
    "PORTAL_CLIENT_ID": "client",
    "PORTAL_RELEASE_AGENT_ID": "agent-of-the-fixture",
    "PORTAL_RELEASE_PIPELINE": FIXTURE,
}
NOTHING_OF_AWS = {"AWS_CONFIG_FILE": os.devnull, "AWS_SHARED_CREDENTIALS_FILE": os.devnull, "AWS_EC2_METADATA_DISABLED": "true"}
CELL = {"tenant_id": "ws1", "environment": "nonprod", "agent_id": "agent-of-the-cell"}
PEOPLE = {"security": "token-of-security", "approver": "token-of-the-approver"}
WAITS = "0a1b2c3d-1111-4222-8333-aaaabbbbcccc"


def _load_release_module(more: dict[str, str]):
    """The module as pytest loads it, with its settings in the environment for the import only.

    A module that skipped itself here would take every test below with it, and a skip says nothing:
    it is turned into a failure.
    """
    kept = sys.modules.get("portal_live_support")
    settings = {**RELEASE_SETTINGS, **more}
    before = {key: value for key, value in os.environ.items() if key.startswith("PORTAL_")}
    for key in before:
        del os.environ[key]
    os.environ.update(settings)
    spec = importlib.util.spec_from_file_location(f"offline_{RELEASE_MODULE}", HERE / f"{RELEASE_MODULE}.py")
    module = importlib.util.module_from_spec(spec)
    try:
        spec.loader.exec_module(module)
    except pytest.skip.Exception as skipped:
        pytest.fail(f"{RELEASE_MODULE}.py skipped itself although its settings were given ({skipped}): nothing of it was tested")
    finally:
        for key in settings:
            os.environ.pop(key, None)
        os.environ.update(before)
        # The module registers a copy of the helper of its own. What was registered before is put back.
        if kept is not None:
            sys.modules["portal_live_support"] = kept
        else:
            sys.modules.pop("portal_live_support", None)
    return module


def _no_portal(method, path, token=None, body=None):
    raise AssertionError(f"a test of the release approval module asked the portal: {method} {path}")


def never_skipped(test):
    """A test of this section that ends as skipped has shown nothing, and a run that skips is green: it fails instead."""

    @functools.wraps(test)
    def run(*arguments, **named):
        try:
            return test(*arguments, **named)
        except pytest.skip.Exception as skipped:
            pytest.fail(f"{test.__name__} ended in a skip that nothing in it expected: {skipped}")

    return run


@pytest.fixture
def release_module(monkeypatch):
    """`release_module(**more)`: the live release approval module, loaded offline with those variables beside its own."""
    import socket

    def no_connection(*_arguments, **_named):
        raise AssertionError("a test of the release approval module opened a connection")

    def no_request(_api, method, path, *_arguments, **_named):
        raise AssertionError(f"a test of the release approval module sent a request: {method} {path}")

    def no_session(*_arguments, **_named):
        raise AssertionError("a test of the release approval module asked for a session of the SDK")

    monkeypatch.setattr(socket.socket, "connect", no_connection)
    monkeypatch.setattr(socket, "create_connection", no_connection)
    for name, value in NOTHING_OF_AWS.items():
        monkeypatch.setenv(name, value)
    for name in ("AWS_PROFILE", "AWS_DEFAULT_PROFILE", "AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY", "AWS_SESSION_TOKEN"):
        monkeypatch.delenv(name, raising=False)
    # What the shell of a live run holds for the module is not there for these tests: each says what it loads with.
    for name in [name for name in os.environ if name.startswith("PORTAL_")]:
        monkeypatch.delenv(name)

    def load(**more: str):
        module = _load_release_module(more)
        # Whatever the module sends goes through these two functions. A test that wants a portal gives the first one.
        monkeypatch.setattr(module, "_send", _no_portal)
        monkeypatch.setattr(module.support, "api_request", no_request)
        monkeypatch.setattr(module.support, "session_for", no_session)
        return module

    return load


class Portal:
    """What the module is answered in place of the portal: the release evidence of one execution, and a refusal of whatever is sent."""

    def __init__(self, execution_id: str = WAITS, required: object = True) -> None:
        self.requests: list[tuple[str, str, object, object]] = []
        self.evidence = {
            "release_approval": {"state": "waiting", "detail": None, "attestation_required": required, "paused_at": [], "paused_more": 0},
            "pending_approval": {"execution_id": execution_id, "cell": dict(CELL)},
            "release_evidence": {"evidence_sha256": "ab" * 32},
        }

    def __call__(self, method, path, token=None, body=None):
        self.requests.append((method, path, token, body))
        if method == "GET":
            return 200, json.loads(json.dumps(self.evidence))
        return 403, {"detail": "refused by a rule"}

    def decisions(self) -> list[tuple[str, object, dict]]:
        """Every decision that was sent: (path, token, body)."""
        return [(path, token, body) for method, path, token, body in self.requests if method == "POST"]


def _live(marker: dict | None, **more) -> dict:
    """As much of the run's state as a decision needs: the marker the fixture declares, and the run's people."""
    return {"marker": marker, "people": dict(PEOPLE), "shown": set(), "cell": None, **more}


@never_skipped
def test_the_release_module_is_loaded_offline_and_one_that_skips_itself_is_a_failure(release_module):
    import socket

    registered = sys.modules.get("portal_live_support")
    module = release_module()
    for name in ("_never_attested", "_requires_the_statement", "_takes_no_approval", "_other_approval", "_let_on", "_fixture_pipeline", "_decide"):
        assert callable(getattr(module, name)), name
    assert (module.API, module.PIPELINE, module.OTHER, module.RECEIPT) == (RELEASE_SETTINGS["PORTAL_API_BASE_URL"], FIXTURE, None, False)
    assert (module.STAGE, module.ACTION) == (STAGE, ACTION)
    # The settings were there for the import only, and the helper that was registered before is registered again.
    assert not [name for name in RELEASE_SETTINGS if name in os.environ]
    assert sys.modules.get("portal_live_support") is registered and module.support is not support
    # Nothing of it reaches a network, AWS or a portal.
    with pytest.raises(AssertionError, match="opened a connection"):
        socket.create_connection(("127.0.0.1", 9), timeout=1)
    with pytest.raises(AssertionError, match="asked the portal: GET /agents"):
        module._get("/agents")
    with pytest.raises(AssertionError, match="sent a request: GET /agents"):
        module.support.api_request(module.API, "GET", "/agents", None)
    with pytest.raises(AssertionError, match="asked for a session"):
        module.support.session_for("PLATFORM", REGION)
    # Twin: without its two variables the module skips itself, which is what it does in every run of the
    # repository's tests. Loaded for these tests that is a failure, not a skip.
    for missing in ({"PORTAL_RELEASE": "0"}, {"PORTAL_API_BASE_URL": ""}):
        with pytest.raises(pytest.fail.Exception, match="skipped itself although its settings were given"):
            release_module(**missing)
    assert not [name for name in RELEASE_SETTINGS if name in os.environ]


@never_skipped
def test_an_approval_of_a_fixture_with_the_marker_goes_without_the_statement_and_only_when_the_portal_asks_for_it(release_module, monkeypatch):
    """What the run sends to be refused can never be a complete approval: not attested, and sent only to a portal that asks for the statement."""
    module = release_module()
    with_marker, without = _live(_marker()), _live(None)
    assert [module._never_attested(live, action) for live in (with_marker, without) for action in ("approve", "reject")] == [True, False, False, False]
    reason = "Live validation: an attempt that must be refused."
    path = f"/agents/{CELL['agent_id']}/release"
    # A fixture with the marker, and a portal that says the statement is required: sent, and never with the statement,
    # whatever the check asked for and whatever it changed in the body.
    portal = Portal()
    monkeypatch.setattr(module, "_send", portal)
    for attested, changes in ((True, None), (False, None), (None, None), (True, {"evidence_attested": True}), (None, {"evidence_attested": True, "note": "more"})):
        assert module._decide(with_marker, "approve", "approver", WAITS, reason, attested, changes=changes) == (403, {"detail": "refused by a rule"})
    sent = portal.decisions()
    assert len(sent) == 5 and all((where, token) == (f"{path}/approve", PEOPLE["approver"]) for where, token, _body in sent)
    assert not [body for _where, _token, body in sent if "evidence_attested" in body]
    assert sent[0][2] == {"tenant_id": "ws1", "environment": "nonprod", "execution_id": WAITS, "reason": reason, "evidence_sha256": "ab" * 32}
    assert sent[4][2]["note"] == "more"
    # The portal's own answer was read before each of them, as the person who reads for the run.
    assert [(method, token) for method, _path, token, _body in portal.requests].count(("GET", PEOPLE["security"])) == 5
    # A portal that does not say so is sent no approval: the check stops there.
    for said in (False, None, "true", 1):
        portal = Portal(required=said)
        monkeypatch.setattr(module, "_send", portal)
        with pytest.raises(pytest.fail.Exception, match="does not say that an approval of execution .* needs the statement.*No approval was sent"):
            module._decide(with_marker, "approve", "approver", WAITS, reason, True)
        assert portal.decisions() == [] and len(portal.requests) == 1, said
        # A rejection is what the portal takes of such a pipeline: it is sent as the check asked, in any case.
        assert module._decide(with_marker, "reject", "approver", WAITS, reason, True)[0] == 403
        assert portal.decisions() == [(f"{path}/reject", PEOPLE["approver"], {**sent[0][2], "evidence_attested": True})]
    # Twin: on a fixture without the marker an approval is sent as the check asked, attested or not, to any portal.
    for said in (True, False):
        portal = Portal(required=said)
        monkeypatch.setattr(module, "_send", portal)
        module._decide(without, "approve", "approver", WAITS, reason, True)
        module._decide(without, "approve", "approver", WAITS, reason)
        assert [body.get("evidence_attested") for _where, _token, body in portal.decisions()] == [True, None]


@never_skipped
def test_the_portals_answer_must_show_that_approval_as_waiting_and_say_that_the_statement_is_required(release_module):
    module = release_module()
    assert module._requires_the_statement(Portal().evidence, WAITS) is None
    other = "9f8e7d6c-1111-4222-8333-ddddeeeeffff"
    paused = {"release_approval": {"state": "paused_elsewhere", "detail": "paused", "attestation_required": False}, "pending_approval": None, "release_evidence": None}
    not_this = [
        Portal(required=False).evidence,  # a pipeline in which the portal finds a gate
        Portal(required=None).evidence,
        Portal(required="True").evidence,  # the word, and not the value
        Portal(execution_id=other).evidence,  # the approval of another execution
        paused,  # no production approval waits: the read says nothing of the statement
        {**Portal().evidence, "release_approval": {**Portal().evidence["release_approval"], "state": "not_decidable"}},
    ]
    for evidence in not_this:
        with pytest.raises(pytest.fail.Exception, match=f"holds the receipt marker {STAGE}/CanaryDeploy.*No approval was sent"):
            module._requires_the_statement(evidence, WAITS)


@never_skipped
def test_at_a_pause_a_fixture_with_the_marker_is_sent_the_rejection_alone(release_module):
    """While the pipeline is paused the portal says nothing of the statement, so an approval of such a fixture is not sent there."""
    module = release_module()
    assert module._decisions_at_a_pause(_live(_marker())) == (["reject"], ["approve"])
    assert module._decisions_at_a_pause(_live(_marker(configuration=_settings(EnvironmentVariables="[]")))) == (["reject"], ["approve"])
    # Twin: a fixture without the marker is sent both, and both are refused by the rule that nothing waits.
    assert module._decisions_at_a_pause(_live(None)) == (["approve", "reject"], [])
    # The check takes what it sends from there, and from nowhere else.
    text = (HERE / f"{RELEASE_MODULE}.py").read_text()
    assert text.count("decisions, not_sent = _decisions_at_a_pause(live) if cell else ([], [])\n") == 1 and text.count("    for decision in decisions:\n") == 1


@never_skipped
def test_the_checks_that_need_an_approval_to_be_taken_are_skipped_on_a_fixture_with_the_marker(release_module):
    """Skipped before they look at the pipeline or ask the portal: the state they are handed holds the marker and nothing else."""
    module = release_module()
    with pytest.raises(pytest.skip.Exception, match=f"holds the receipt marker {STAGE}/CanaryDeploy, so this run has no production approval taken.*: this was not shown"):
        module._takes_no_approval({"marker": _marker()}, "this")
    assert module._takes_no_approval({"marker": None}, "this") is None
    marked = {"marker": _marker()}
    for check in (module.test_the_proposer_of_an_approved_change_cannot_approve_its_release, module.test_an_approver_approves_and_the_pipelines_action_shows_the_portals_summary):
        with pytest.raises(pytest.skip.Exception, match="holds the receipt marker"):
            check(marked)
        # Twin: on a fixture without the marker the check goes on, and asks for the first thing it needs of the run.
        with pytest.raises(KeyError):
            check({"marker": None})
    # A decision taken twice is checked on an approval this run had taken. With the marker there is none.
    with pytest.raises(pytest.skip.Exception, match="no approval was decided in this run"):
        module.test_a_decision_that_was_taken_cannot_be_taken_again(marked)
    assert marked == {"marker": _marker()}


def _with_a_hold(name: str = FIXTURE, *more: dict, extra: list | None = None) -> dict:
    """A fixture with the hold before its production stage, and whatever its production stage holds besides the approval."""
    return _holding(name, *more, extra=[_stage(*HOLD, "Approval", "Manual"), *(extra or [])])


@never_skipped
def test_the_hold_is_answered_in_the_pipeline_only_after_the_guard_was_asked_again(release_module, clock):
    """The pipeline was a fixture when the run began. Before the run answers a step in it, it must still be one."""
    module = release_module(PORTAL_RELEASE_OTHER_APPROVAL="/".join(HOLD))
    assert module.OTHER == HOLD
    service = stand_ins.PipelineService(ACCOUNT, REGION)
    service.create_pipeline(pipeline=_with_a_hold(), tags=TAGS)
    said: list[str] = []
    live = {"pipelines": service, "tokens": set(), "say": said.append}
    # The setup of a run takes the pipeline for a fixture, and an execution waits at the hold.
    approvals, marker, receipt = module._fixture_pipeline(service, said.append)
    assert (approvals, marker, receipt) == ([HOLD, (STAGE, ACTION)], None, False)
    paused = module._at_the_step(live)
    assert paused["status"] == "InProgress" and paused["token"] in live["tokens"]

    def refused(match: str) -> None:
        with pytest.raises(module.support.Refused, match=match):
            module._let_on(live, paused)
        assert _calls(service, "PutApprovalResult") == 0
        still = module.support.waiting_approval(service, FIXTURE, *HOLD)
        assert still is not None and (still["token"], still["execution_id"]) == (paused["token"], paused["execution_id"])

    # The pipeline loses its tag between the setup and the answer: nothing is answered.
    service.pipelines[FIXTURE]["tags"] = []
    refused("not tagged purpose=portal-release-validation")
    # It has the tag again, and has gained something an approval would release: nothing is answered.
    service.pipelines[FIXTURE]["tags"] = list(TAGS)
    declared = service.pipelines[FIXTURE]["declaration"]
    declared["stages"].append(_stage("Deploy", "Deploy", "Deploy", "CloudFormation"))
    refused("holds actions of the categories Deploy")
    declared["stages"].pop()
    # Its hold was renamed to what the portal takes for an evaluation gate, in a second stage: nothing is answered.
    declared["stages"].insert(2, _stage("Gate", support.RELEASE_GATE_ACTION, "Approval", "Manual"))
    refused("holds an action named EvaluationGate")
    declared["stages"].pop(2)
    assert said == [] and not clock.slept
    # Twin: it is the fixture it was. The hold is answered once, as the operator and in its own stage, and the same
    # execution then waits at its production approval, which nothing answered.
    assert module._let_on(live, paused) == paused["execution_id"]
    assert _calls(service, "PutApprovalResult") == 1
    hold = module.support.approval_of(service, FIXTURE, *HOLD)
    assert (hold["status"], hold["last_updated_by"]) == ("Succeeded", f"arn:aws:iam::{ACCOUNT}:user/operator")
    assert module.RUN in hold["summary"] and "answered in the pipeline, not in the portal" in hold["summary"]
    production = module.support.waiting_approval(service, FIXTURE, STAGE, ACTION)
    assert production is not None and production["execution_id"] == paused["execution_id"] and production["token"] in live["tokens"]
    assert len(said) == 1 and "was answered in the pipeline" in said[0]
    # In the module's text: one answer to the pipeline service in all, in that function, behind the guard.
    import ast

    text = (HERE / f"{RELEASE_MODULE}.py").read_text()
    answers = {
        function.name: [ast.get_source_segment(text, node.func) for node in ast.walk(function) if isinstance(node, ast.Call)]
        for function in ast.parse(text).body
        if isinstance(function, ast.FunctionDef)
    }
    assert [name for name, calls in answers.items() if any(str(called).endswith("put_approval_result") for called in calls)] == ["_let_on"]
    in_order = [called for called in answers["_let_on"] if called in ("support.require_fixture_pipeline", 'live["pipelines"].put_approval_result')]
    assert in_order == ["support.require_fixture_pipeline", 'live["pipelines"].put_approval_result']


@never_skipped
def test_the_step_the_run_answers_itself_is_never_in_the_stage_of_the_production_approval(release_module, monkeypatch):
    """With the Platform credentials the run answers a hold before the stage Prod, and nothing in that stage, whatever it is told."""
    module = release_module()
    assert module._other_approval() is None
    in_production = (
        {"PORTAL_RELEASE_OTHER_APPROVAL": f"{STAGE}/ProdGatewayApproval"},
        {"PORTAL_RELEASE_OTHER_APPROVAL": f"{STAGE}/{ACTION}"},
        {"PORTAL_RELEASE_OTHER_APPROVAL": f"{STAGE}/PlanReview"},
        {"PORTAL_RELEASE_HOLD_STAGE": STAGE, "PORTAL_RELEASE_HOLD_ACTION": "PlanReview"},
        {"PORTAL_RELEASE_OTHER_APPROVAL": f"{STAGE}/PlanReview", "PORTAL_RELEASE_HOLD_STAGE": STAGE, "PORTAL_RELEASE_HOLD_ACTION": "PlanReview"},
    )
    for named in in_production:
        with monkeypatch.context() as environment:
            for name, value in named.items():
                environment.setenv(name, value)
            with pytest.raises(RuntimeError, match=f"is in the stage {STAGE}.*this run answers nothing there itself"):
                module._other_approval()
        # The module does not load with such a step: no check of it runs.
        with pytest.raises(RuntimeError, match=f"is in the stage {STAGE}"):
            release_module(**named)
    # Twin: a step of another stage is taken, in either form, and the two forms must name the same step.
    for named in ({"PORTAL_RELEASE_OTHER_APPROVAL": "/".join(HOLD)}, {"PORTAL_RELEASE_HOLD_STAGE": HOLD[0], "PORTAL_RELEASE_HOLD_ACTION": HOLD[1]}):
        assert release_module(**named).OTHER == HOLD
    with pytest.raises(RuntimeError, match="name different steps"):
        release_module(PORTAL_RELEASE_OTHER_APPROVAL="/".join(HOLD), PORTAL_RELEASE_HOLD_STAGE="Assets", PORTAL_RELEASE_HOLD_ACTION=HOLD[1])
    for malformed in ("RegistryRoles", "RegistryRoles/", "/GatewayPermissionReady", "Registry Roles/Gate way"):
        with pytest.raises(RuntimeError, match="is <stage>/<action>"):
            release_module(PORTAL_RELEASE_OTHER_APPROVAL=malformed)


@never_skipped
def test_the_step_the_run_answers_is_the_one_manual_approval_before_the_production_stage(release_module):
    """The run answers one step so that an execution reaches its production approval, and it answers no other."""
    module = release_module(PORTAL_RELEASE_OTHER_APPROVAL="/".join(HOLD))
    said: list[str] = []

    def checked(declaration: dict):
        service = stand_ins.PipelineService(ACCOUNT, REGION)
        service.create_pipeline(pipeline=declaration, tags=TAGS)
        try:
            return module._fixture_pipeline(service, said.append)
        finally:
            assert [_calls(service, operation) for operation in ("StartPipelineExecution", "StopPipelineExecution", "PutApprovalResult")] == [0, 0, 0]

    # A second manual approval before the stage Prod, before the step or behind it.
    assets = _stage("Assets", "AssetsQualifiedBeforeRegistryRoles", "Approval", "Manual")
    review = _stage("Review", "PlanReview", "Approval", "Manual")
    for declaration in (_declaration(FIXTURE, [assets, _stage(*HOLD, "Approval", "Manual")]), _declaration(FIXTURE, [_stage(*HOLD, "Approval", "Manual"), review])):
        with pytest.raises(RuntimeError, match=f"before the stage {STAGE} are \\[.*\\]\\. The step is the one manual approval before {STAGE}"):
            checked(declaration)
    # The step stands behind the stage Prod, so no manual approval stands before it.
    behind = _declaration(FIXTURE)
    behind["stages"].append(_stage(*HOLD, "Approval", "Manual"))
    with pytest.raises(RuntimeError, match=f"before the stage {STAGE} are \\[\\]"):
        checked(behind)
    # The fixture declares no such step, or declares it as something that is no manual approval.
    with pytest.raises(RuntimeError, match=f"has no manual approval {HOLD[0]}/{HOLD[1]}"):
        checked(_declaration(FIXTURE))
    with pytest.raises(RuntimeError, match=f"has no manual approval {HOLD[0]}/{HOLD[1]}"):
        checked(_declaration(FIXTURE, [_stage(HOLD[0], "GatewayPermissionReadyToo", "Approval", "Manual")]))
    # The fixture has no production approval of the name the run decides.
    with pytest.raises(RuntimeError, match=f"has no manual approval {STAGE}/{ACTION}"):
        checked(_holding(FIXTURE, approval="ProdGatewayApproval", extra=[_stage(*HOLD, "Approval", "Manual")]))
    assert said == []
    # Twin: the step is the one manual approval before the stage Prod. A review in the stage Prod does not count.
    in_production = {"name": "Stack.PlanReview", "actionTypeId": dict(MANUAL_APPROVAL), "runOrder": 2}
    assert checked(_with_a_hold(FIXTURE, in_production)) == ([HOLD, (STAGE, ACTION), (STAGE, "Stack.PlanReview")], None, False)
    # Without the variables a hold is said and nothing is refused: the run answers no step.
    plain = release_module()
    service = stand_ins.PipelineService(ACCOUNT, REGION)
    service.create_pipeline(pipeline=_with_a_hold(), tags=TAGS)
    assert plain._fixture_pipeline(service, said.append) == ([HOLD, (STAGE, ACTION)], None, False)
    assert len(said) == 1 and "PORTAL_RELEASE_OTHER_APPROVAL does not name: this run does not answer it" in said[0]


@never_skipped
def test_the_receipt_check_needs_the_marker_and_its_variable_in_the_fixture(release_module):
    """PORTAL_RELEASE_RECEIPT=1 says what the fixture is. The run reads the declaration and stops when it says otherwise."""
    module = release_module(PORTAL_RELEASE_RECEIPT="1", PORTAL_RELEASE_OTHER_APPROVAL="/".join(HOLD))
    assert module.RECEIPT is True
    said: list[str] = []

    def checked(loaded, declaration: dict):
        service = stand_ins.PipelineService(ACCOUNT, REGION)
        service.create_pipeline(pipeline=declaration, tags=TAGS)
        return loaded._fixture_pipeline(service, said.append)

    with pytest.raises(RuntimeError, match=f"PORTAL_RELEASE_RECEIPT=1, and the fixture pipeline {FIXTURE} holds no such action"):
        checked(module, _with_a_hold())
    other_variable = _marker(configuration=_settings(EnvironmentVariables='[{"name":"OTHER","value":"x"}]'))
    for unnamed in (other_variable, _marker(configuration={"ProjectName": support.RELEASE_FIXTURE_ABSENT_PROJECT})):
        with pytest.raises(RuntimeError, match=f"holds that action without the environment variable {support.RELEASE_RECEIPT_VARIABLE}"):
            checked(module, _with_a_hold(FIXTURE, unnamed))
    assert said == []
    # Twin: the marker with its variable. The run says what it then never has taken.
    approvals, marker, receipt = checked(module, _with_a_hold(FIXTURE, _marker()))
    assert (approvals, marker["name"], receipt) == ([HOLD, (STAGE, ACTION)], "CanaryDeploy", True)
    assert said == [f"the fixture pipeline {FIXTURE} holds the receipt marker {STAGE}/CanaryDeploy: this run has no production approval taken, by any path, and the checks that need one are skipped"]
    # Without the variable of the run nothing is assumed: the declaration says what the fixture holds, and the run says it.
    plain = release_module(PORTAL_RELEASE_OTHER_APPROVAL="/".join(HOLD))
    assert plain.RECEIPT is False
    assert checked(plain, _with_a_hold())[1:] == (None, False)
    assert checked(plain, _with_a_hold(FIXTURE, _marker()))[2] is True
    assert "PORTAL_RELEASE_RECEIPT is not set, so the check of the rule about a release receipt is skipped as well" in said[-1]
    assert checked(plain, _with_a_hold(FIXTURE, other_variable))[2] is False
    assert f", without the variable {support.RELEASE_RECEIPT_VARIABLE}: this run has no production approval taken, by any path" in said[-1]
