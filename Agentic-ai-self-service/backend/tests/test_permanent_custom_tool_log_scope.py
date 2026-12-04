"""Permanent custom tools cannot append outside their own CloudWatch group.

Only fakes are used. No live AWS behavior or deployment acceptance is asserted.
"""

from __future__ import annotations

import fnmatch
import json
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from app.services import gateway_deployer as gd
from app.services import resource_ownership as ro
from app.services.resource_ownership import ForeignResourceError
from botocore.exceptions import ClientError

from tests.test_gateway_empty_tool_plane_retry import GW_ID, _custom_tool, _FakeCtrl, _install

REGION = "us-east-1"
ROLE = "AgentCoreCustomToolRole-example"
FUNCTION = "AgentCore-CustomTool-example"
ACCOUNT = "222233334444"
SCOPE = {"ToolScope": "scope-a"}


class _Exists(Exception):
    pass


class _Iam:
    exceptions = SimpleNamespace(EntityAlreadyExistsException=_Exists)

    def __init__(
        self,
        *,
        existing=False,
        tags=None,
        partition="aws",
        deny_put=False,
        arn=None,
        deny_attach=False,
        deny_create=False,
    ):
        self.existing, self.tags = existing, list(tags or [])
        self.partition, self.deny_put, self.arn = partition, deny_put, arn
        self.deny_attach, self.deny_create = deny_attach, deny_create
        self.calls, self.policies, self.attachments = [], [], []

    def _role(self, name):
        return {"Arn": self.arn or f"arn:{self.partition}:iam::{ACCOUNT}:role/{name}", "Tags": self.tags}

    def create_role(self, **kw):
        self.calls.append("create_role")
        if self.deny_create:
            raise ClientError({"Error": {"Code": "AccessDenied", "Message": "denied"}}, "CreateRole")
        if self.existing:
            raise _Exists()
        return {"Role": self._role(kw["RoleName"])}

    def get_role(self, **kw):
        self.calls.append("get_role")
        return {"Role": self._role(kw["RoleName"])}

    def attach_role_policy(self, **kw):
        self.calls.append("attach_role_policy")
        if self.deny_attach:
            raise ClientError({"Error": {"Code": "AccessDenied", "Message": "denied"}}, "AttachRolePolicy")
        self.attachments.append(kw)

    def put_role_policy(self, **kw):
        self.calls.append("put_role_policy")
        if self.deny_put and kw["PolicyName"] == "AgentCoreCustomToolOwnLogGroup":
            raise ClientError({"Error": {"Code": "AccessDenied", "Message": "denied"}}, "PutRolePolicy")
        self.policies.append(kw)


@pytest.fixture(autouse=True)
def _stack(monkeypatch):
    monkeypatch.setenv("PROJECT_NAME", "custom-logging-tests")
    monkeypatch.setenv("ENVIRONMENT", "local")
    monkeypatch.setenv("AWS_REGION", REGION)
    monkeypatch.delenv("AGENTCORE_ROLE_PERMISSIONS_BOUNDARY_ARN", raising=False)
    monkeypatch.setattr(gd.time, "sleep", lambda *_args: None)


def _ensure(iam, **overrides):
    args = {"region": REGION, "extra_tags": SCOPE, "function_name": FUNCTION}
    args.update(overrides)
    return gd._ensure_lambda_role(iam, ROLE, "custom tool", **args)


def _deny(iam):
    rows = [p for p in iam.policies if p["PolicyName"] == "AgentCoreCustomToolOwnLogGroup"]
    assert len(rows) == 1
    return json.loads(rows[0]["PolicyDocument"])["Statement"][0]


@pytest.mark.parametrize(
    ("partition", "region"),
    [("aws", "eu-central-1"), ("aws-us-gov", "us-gov-west-1"), ("aws-cn", "cn-north-1")],
)
def test_new_role_deny_restricts_legacy_broad_grant(partition, region):
    iam = _Iam(partition=partition)
    _ensure(iam, region=region)
    statement = _deny(iam)
    assert statement["Effect"] == "Deny" and statement["Action"] == "logs:*"
    own = f"arn:{partition}:logs:{region}:{ACCOUNT}:log-group:/aws/lambda/{FUNCTION}"
    assert statement["NotResource"] == [own, own + ":*"]
    # An explicit deny defeats the unchanged broad BasicExecution allow. Check
    # its exact exception boundary, including a deceptive same-name prefix.
    for allowed in [own, own + ":log-stream:2026/11/28/test"]:
        assert any(fnmatch.fnmatchcase(allowed, p) for p in statement["NotResource"])
    for forbidden in [
        own + "-another:log-stream:x",
        own.replace(ACCOUNT, "999900001111") + ":log-stream:x",
        own.replace(region, "other-region-1") + ":log-stream:x",
        own.replace(FUNCTION, "platform-api") + ":log-stream:x",
        "*",
    ]:
        assert not any(fnmatch.fnmatchcase(forbidden, p) for p in statement["NotResource"])
    assert len(iam.attachments) == 1
    assert iam.attachments[0]["PolicyArn"].endswith("AWSLambdaBasicExecutionRole")


def test_owned_legacy_reuse_gets_deny_without_changing_attachments():
    iam = _Iam(existing=True, tags=ro.owner_tag_list(REGION, extra=SCOPE))
    _ensure(iam)
    _deny(iam)
    assert iam.attachments == []
    assert iam.calls == ["create_role", "get_role", "put_role_policy"]


@pytest.mark.parametrize("extra", [None, {"ToolScope": "other-scope"}])
def test_foreign_or_wrong_scope_role_is_not_mutated(extra):
    tags = [] if extra is None else ro.owner_tag_list(REGION, extra=extra)
    iam = _Iam(existing=True, tags=tags)
    with pytest.raises(ForeignResourceError):
        _ensure(iam)
    assert iam.calls == ["create_role", "get_role"]
    assert iam.policies == [] and iam.attachments == []


@pytest.mark.parametrize(
    "overrides",
    [{"function_name": "bad*name"}, {"function_name": ""}, {"region": None}, {"region": "us-east-1:*"}],
)
def test_invalid_destination_rejects_before_iam_creation(overrides):
    iam = _Iam()
    with pytest.raises(ValueError):
        _ensure(iam, **overrides)
    assert iam.calls == []


@pytest.mark.parametrize(
    "arn",
    ["arn:aws:iam::1:role/" + ROLE, "arn:aws:iam::222233334444:role/another-role"],
)
def test_invalid_or_mismatched_service_role_arn_refuses_execution_identity(arn):
    iam = _Iam(arn=arn)
    with pytest.raises(ValueError):
        _ensure(iam)
    assert iam.policies == []


def test_trusted_builtin_helper_is_outside_custom_scope():
    iam = _Iam()
    gd._ensure_lambda_role(iam, ROLE, "trusted builtin", region=REGION)
    assert iam.policies == []


@pytest.mark.parametrize("deny_put", [False, True])
def test_real_custom_deploy_scopes_role_before_executable_creation(monkeypatch, deny_put):
    _install(monkeypatch, ctrl=_FakeCtrl(), served=1, expected=1)
    iam = _Iam(deny_put=deny_put)
    monkeypatch.setattr(gd, "_create_iam_client", lambda: iam)
    deployed = []

    def create_function(_client, name, *_args, **_kwargs):
        policy = _deny(iam)
        assert policy["NotResource"][0].endswith("/aws/lambda/" + name)
        deployed.append(name)
        return f"arn:aws:lambda:{REGION}:{ACCOUNT}:function:{name}"

    monkeypatch.setattr(gd, "_create_lambda_client", lambda _region: object())
    monkeypatch.setattr(gd, "_create_or_update_lambda", create_function)
    monkeypatch.setattr(gd, "govern_tool_function_log_group", lambda name, _region: "/aws/lambda/" + name)
    monkeypatch.setattr(gd, "_create_gateway_target_with_retry", MagicMock(return_value={"targetId": "t"}))
    result = gd.deploy_gateway(
        {"name": "custom-log-scope"},
        REGION,
        custom_tools=[_custom_tool()],
        owner_sub="owner-a",
        deployment_id="d-logging",
    )
    assert result["success"] is not deny_put
    assert bool(deployed) is not deny_put


def _custom_deploy_failure(monkeypatch, iam, *, replace_ensure=None):
    """Run the original abort path with every service edge replaced by a fake."""
    cleanup_calls = _install(monkeypatch, ctrl=_FakeCtrl(), served=1, expected=1)
    # The gateway's own IAM role remains the existing fixture. Only the second,
    # custom-tool IAM client receives the failure or adopted-role scenario.
    clients = iter([gd._create_iam_client(), iam])
    monkeypatch.setattr(gd, "_create_iam_client", lambda: next(clients))
    if replace_ensure is not None:
        monkeypatch.setattr(gd, "_ensure_lambda_role", replace_ensure)
    create_function = MagicMock(side_effect=AssertionError("Lambda creation must not be reached"))
    monkeypatch.setattr(gd, "_create_lambda_client", lambda _region: object())
    monkeypatch.setattr(gd, "_create_or_update_lambda", create_function)
    out = gd.deploy_gateway(
        {"name": "custom-log-failure"},
        REGION,
        custom_tools=[_custom_tool()],
        owner_sub="owner-a",
        deployment_id="d-custom-log-failure",
    )
    fn, role, _safe, binding = gd._custom_tool_resource_names("lookup", "owner-a", GW_ID, REGION)
    assert out["success"] is False
    create_function.assert_not_called()
    assert len(cleanup_calls) == 1
    assert out["custom_tool_lambdas"] == []
    assert cleanup_calls[0]["custom_tool_lambdas"] == []
    assert out["custom_tool_bindings"] == {fn: binding, role: binding}
    assert out["custom_tool_pairs"] == {role: fn}
    return out, cleanup_calls[0], fn, role, binding


@pytest.mark.parametrize("failure", ["logging-denied", "attachment-denied", "invalid-arn", "mismatched-arn"])
def test_confirmed_new_role_is_in_abort_and_durable_inventory_on_helper_failure(monkeypatch, failure):
    kwargs = {
        "logging-denied": {"deny_put": True},
        "attachment-denied": {"deny_attach": True},
        "invalid-arn": {"arn": "arn:aws:iam::1:role/invalid"},
        "mismatched-arn": {"arn": f"arn:aws:iam::{ACCOUNT}:role/another-role"},
    }[failure]
    iam = _Iam(**kwargs)
    out, abort, fn, role, binding = _custom_deploy_failure(monkeypatch, iam)
    assert out["custom_tool_roles"] == [role]
    assert abort["custom_tool_roles"] == [role]
    assert out["custom_tool_roles_adopted"] == []
    # This is the actual row constructor used by both durable manifest writers.
    row = gd.custom_tool_manifest_row("iam_role", role, out["custom_tool_bindings"], out["custom_tool_pairs"])
    assert row == {"type": "iam_role", "name": role, "tool_scope": binding, "paired_function": fn}
    assert iam.calls[0] == "create_role"
    if failure == "logging-denied":
        assert iam.calls == ["create_role", "attach_role_policy", "put_role_policy"]
    elif failure == "attachment-denied":
        assert iam.calls == ["create_role", "attach_role_policy"]
    else:
        assert iam.calls == ["create_role", "attach_role_policy"]
        assert iam.policies == []


@pytest.mark.parametrize("failure", ["logging-denied", "invalid-arn", "mismatched-arn"])
def test_adopted_role_is_never_offered_to_abort_cleanup_when_helper_fails(monkeypatch, failure):
    _fn, _role, _safe, binding = gd._custom_tool_resource_names("lookup", "owner-a", GW_ID, REGION)
    kwargs = {
        "logging-denied": {"deny_put": True},
        "invalid-arn": {"arn": "arn:aws:iam::1:role/invalid"},
        "mismatched-arn": {"arn": f"arn:aws:iam::{ACCOUNT}:role/another-role"},
    }[failure]
    iam = _Iam(existing=True, tags=ro.owner_tag_list(REGION, extra={"ToolScope": binding}), **kwargs)
    out, abort, _fn, _role, _binding = _custom_deploy_failure(monkeypatch, iam)
    assert out["custom_tool_roles"] == [] and abort["custom_tool_roles"] == []
    assert out["custom_tool_roles_adopted"] == []
    assert iam.attachments == []
    assert iam.calls[:2] == ["create_role", "get_role"]
    if failure == "logging-denied":
        assert iam.calls == ["create_role", "get_role", "put_role_policy"]
    else:
        assert iam.calls == ["create_role", "get_role"]


@pytest.mark.parametrize("extra", [None, {"ToolScope": "other-scope"}])
def test_foreign_role_failure_has_no_abort_role_inventory(monkeypatch, extra):
    tags = [] if extra is None else ro.owner_tag_list(REGION, extra=extra)
    iam = _Iam(existing=True, tags=tags)
    out, abort, _fn, _role, _binding = _custom_deploy_failure(monkeypatch, iam)
    assert out["custom_tool_roles"] == [] and abort["custom_tool_roles"] == []
    assert iam.calls == ["create_role", "get_role"]
    assert iam.policies == [] and iam.attachments == []


def test_failed_create_has_no_confirmed_role_to_abort_delete(monkeypatch):
    iam = _Iam(deny_create=True)
    out, abort, _fn, _role, _binding = _custom_deploy_failure(monkeypatch, iam)
    assert out["custom_tool_roles"] == [] and abort["custom_tool_roles"] == []
    assert iam.calls == ["create_role"]


@pytest.mark.parametrize("created", [None, False, "true", 1])
def test_failure_without_exact_creation_confirmation_never_uses_success_default(monkeypatch, created):
    def failing_ensure(*args, **kwargs):
        outcome = args[3]
        outcome.clear()
        if created is not None:
            outcome["created"] = created
        raise RuntimeError("role helper failed without confirmed creation")

    iam = _Iam()
    out, abort, _fn, _role, _binding = _custom_deploy_failure(monkeypatch, iam, replace_ensure=failing_ensure)
    assert out["custom_tool_roles"] == [] and abort["custom_tool_roles"] == []
    assert iam.calls == []
