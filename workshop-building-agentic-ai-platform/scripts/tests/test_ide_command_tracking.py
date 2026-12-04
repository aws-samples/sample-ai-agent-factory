"""Verify IDE bootstrap checks use one exact command and one terminal response."""
import sys
import types
import logging
from unittest.mock import Mock

import pytest
import yaml

from test_public_origin_bpa import CfnLoader, ROOT

COMMAND = "12345678-1234-1234-1234-123456789abc"
INSTANCE = "i-0123456789abcdef0"


def document():
    return yaml.load((ROOT / "static/cfn/code-editor.yaml").read_text(), Loader=CfnLoader)


def load(monkeypatch, invocations):
    api = Mock()
    api.list_command_invocations.side_effect = [
        {"CommandInvocations": entries} for entries in invocations
    ]
    response = types.SimpleNamespace(SUCCESS="SUCCESS", FAILED="FAILED", send=Mock())
    monkeypatch.setitem(sys.modules, "boto3", types.SimpleNamespace(client=lambda _: api))
    monkeypatch.setitem(sys.modules, "cfnresponse", response)
    monkeypatch.setenv("RetrySleep", "0")
    monkeypatch.setenv("TimeoutThreshold", "5000")
    scope = {}
    source = document()["Resources"]["CheckSSMDocLambda"]["Properties"]["Code"]["ZipFile"]
    exec(compile(source, "ide-checker", "exec"), scope)
    context = types.SimpleNamespace(get_remaining_time_in_millis=lambda: 600000)
    return scope["lambda_handler"], api, response, context


def invocation(status="Success", command=COMMAND, instance=INSTANCE, name="Bootstrap"):
    return {
        "CommandId": command, "InstanceId": instance, "DocumentName": name,
        "Status": status, "CommandPlugins": [{
            "Name": "ConfigureCloudWatchAgent", "Status": status,
            "Output": "sensitive-output-must-not-appear",
        }],
    }


def event(kind="Create"):
    return {
        "RequestType": kind, "PhysicalResourceId": "existing-checker",
        "ResourceProperties": {
            "CommandId": COMMAND, "InstanceId": INSTANCE,
            "DocumentName": "Bootstrap", "ExistingBootstrapCommand": "false",
        },
    }


@pytest.mark.parametrize("kind", ["Create", "Update"])
def test_exact_command_filter_and_one_success(monkeypatch, kind):
    handler, api, response, context = load(monkeypatch, [[invocation()]])
    handler(event(kind), context)
    api.list_command_invocations.assert_called_once_with(
        CommandId=COMMAND, InstanceId=INSTANCE, Details=True,
    )
    response.send.assert_called_once()
    assert response.send.call_args.args[2] == "SUCCESS"
    assert response.send.call_args.kwargs["physicalResourceId"] == "existing-checker"


def test_pending_command_is_polled_then_returns_once(monkeypatch):
    handler, api, response, context = load(
        monkeypatch, [[], [invocation("InProgress")], [invocation()]],
    )
    handler(event(), context)
    assert api.list_command_invocations.call_count == 3
    response.send.assert_called_once()
    assert response.send.call_args.args[2] == "SUCCESS"


def test_update_timeout_preserves_physical_id(monkeypatch):
    handler, _, response, _ = load(
        monkeypatch, [[invocation("InProgress")], [invocation("InProgress")]],
    )
    remaining = iter([6000, 0])
    context = types.SimpleNamespace(get_remaining_time_in_millis=lambda: next(remaining))
    handler(event("Update"), context)
    response.send.assert_called_once()
    assert response.send.call_args.args[2] == "FAILED"
    assert response.send.call_args.kwargs["physicalResourceId"] == "existing-checker"


def test_update_api_error_preserves_physical_id(monkeypatch):
    handler, api, response, context = load(monkeypatch, [])
    api.list_command_invocations.side_effect = RuntimeError("API unavailable")
    handler(event("Update"), context)
    response.send.assert_called_once()
    assert response.send.call_args.args[2] == "FAILED"
    assert response.send.call_args.kwargs["physicalResourceId"] == "existing-checker"


def test_debug_logs_do_not_include_command_output(monkeypatch, caplog):
    handler, _, response, context = load(monkeypatch, [[invocation("Failed")]])
    logging.getLogger().setLevel(logging.DEBUG)
    with caplog.at_level(logging.DEBUG):
        handler(event(), context)
    assert "sensitive-output-must-not-appear" not in caplog.text
    assert "sensitive-output-must-not-appear" not in repr(response.send.call_args)


@pytest.mark.parametrize("status", ["Failed", "Cancelled", "TimedOut"])
def test_one_sanitized_terminal_failure(monkeypatch, status):
    handler, _, response, context = load(monkeypatch, [[invocation(status)]])
    handler(event(), context)
    response.send.assert_called_once()
    assert response.send.call_args.args[2] == "FAILED"
    assert "sensitive-output" not in response.send.call_args.kwargs["reason"]


@pytest.mark.parametrize("entries", [
    [invocation(command="87654321-1234-1234-1234-123456789abc")],
    [invocation(instance="i-fffffffffffffffff")],
    [invocation(), invocation("Failed")],
])
def test_foreign_or_multiple_invocations_fail_closed(monkeypatch, entries):
    handler, _, response, context = load(monkeypatch, [entries])
    handler(event(), context)
    response.send.assert_called_once()
    assert response.send.call_args.args[2] == "FAILED"


def test_explicit_repair_requires_its_exact_document(monkeypatch):
    handler, _, response, context = load(monkeypatch, [[invocation(name="Other")]])
    request = event()
    request["ResourceProperties"]["ExistingBootstrapCommand"] = "true"
    handler(request, context)
    assert response.send.call_args.args[2] == "FAILED"


@pytest.mark.parametrize("command", ["", "not-a-command", None])
def test_missing_or_invalid_command_cannot_use_history(monkeypatch, command):
    handler, api, response, context = load(monkeypatch, [])
    request = event()
    request["ResourceProperties"]["CommandId"] = command
    handler(request, context)
    api.list_command_invocations.assert_not_called()
    assert response.send.call_args.args[2] == "FAILED"


def test_delete_does_not_poll_remote_commands(monkeypatch):
    handler, api, response, context = load(monkeypatch, [])
    handler(event("Delete"), context)
    api.list_command_invocations.assert_not_called()
    response.send.assert_called_once()
    assert response.send.call_args.args[2] == "SUCCESS"


def test_template_binds_checker_to_dispatched_command_and_waits_for_packages():
    resources = document()["Resources"]
    check = resources["CheckCodeEditorSSMDoc"]["Properties"]
    assert check["CommandId"]["If"][2] == {"GetAtt": "RunCodeEditorSSMDoc.CommandId"}
    steps = resources["CodeEditorSSMDoc"]["Properties"]["Content"]["mainSteps"]
    assert resources["CodeEditorSSMDoc"]["Properties"]["UpdateMethod"] == "NewVersion"
    assert steps[0]["name"] == "WaitForPackageManagers"
    assert steps[1]["name"] == "InstallCloudWatchAgent"
    assert "pgrep -x" in steps[0]["inputs"]["runCommand"][0]
