# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0
"""Exercise credential delivery without AWS calls or container startup."""
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
import types

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]


class CfnLoader(yaml.SafeLoader):
    pass


def _intrinsic(loader, tag, node):
    if isinstance(node, yaml.MappingNode):
        return loader.construct_mapping(node)
    if isinstance(node, yaml.SequenceNode):
        return loader.construct_sequence(node)
    return loader.construct_scalar(node)


CfnLoader.add_multi_constructor("!", _intrinsic)


def template(path):
    loader = CfnLoader((ROOT / "static/cfn" / path).read_text())
    try:
        return loader.get_single_data()
    finally:
        loader.dispose()


def containers(document):
    return [
        container
        for resource in document["Resources"].values()
        if resource["Type"] == "AWS::ECS::TaskDefinition"
        for container in resource["Properties"]["ContainerDefinitions"]
    ]


def test_credentials_are_secret_references_in_all_task_metadata():
    expected = {
        "litellm": {"DATABASE_PASSWORD", "LITELLM_MASTER_KEY", "LITELLM_SALT_KEY"},
        "postgres": {"POSTGRES_PASSWORD"},
        "auth-server": {"METRICS_API_KEY"},
        "registry": {"METRICS_API_KEY", "DOCUMENTDB_USERNAME", "DOCUMENTDB_PASSWORD"},
        "metrics-service": {"METRICS_API_KEY_REGISTRY"},
    }
    for path in [
        "llm-gateway/workshop-llm-gateway-stack.yaml",
        "registry/services-stack.yaml",
        "registry/observability-stack.yaml",
    ]:
        for container in containers(template(path)):
            names = {item["Name"] for item in container.get("Environment", [])}
            assert not names & {
                "DATABASE_URL", "DATABASE_PASSWORD", "LITELLM_MASTER_KEY",
                "LITELLM_SALT_KEY", "METRICS_API_KEY", "METRICS_API_KEY_REGISTRY",
                "METRICS_API_KEY_AUTH", "DOCUMENTDB_USERNAME", "DOCUMENTDB_PASSWORD",
            }
            assert "{{resolve:secretsmanager:" not in json.dumps(container)
            if container["Name"] in expected:
                injected = {item["Name"] for item in container.get("Secrets", [])}
                assert expected[container["Name"]] <= injected
                assert all("ValueFrom" in item for item in container["Secrets"])


@pytest.mark.parametrize("key,expected", [("generated-key", "sk-generated-key"), ("sk-custom", "sk-custom")])
def test_litellm_startup_preserves_key_and_encodes_password(monkeypatch, key, expected):
    litellm = next(c for c in containers(template("llm-gateway/workshop-llm-gateway-stack.yaml"))
                   if c["Name"] == "litellm")
    environment = {"DATABASE_PASSWORD": "synthetic@:/password", "LITELLM_MASTER_KEY": key}
    monkeypatch.setattr(os, "environ", environment)
    invocation = []
    monkeypatch.setattr(os, "execv", lambda *args: invocation.append(args))
    exec(compile(litellm["Command"][0], "<litellm-startup>", "exec"), {})
    assert environment["DATABASE_URL"] == "postgresql://litellm:synthetic%40%3A%2Fpassword@localhost:5432/litellm"
    assert environment["LITELLM_MASTER_KEY"] == expected
    assert "DATABASE_PASSWORD" not in environment
    assert invocation == [("/app/docker/prod_entrypoint.sh", ["docker/prod_entrypoint.sh", "--port", "4000"])]


def test_documentdb_init_never_resolves_or_overrides_password(monkeypatch):
    code = template("registry/data-stack.yaml")["Resources"]["DocumentDBInitLambda"]["Properties"]["Code"]["ZipFile"]
    calls = []
    class Ecs:
        def run_task(self, **kwargs):
            calls.append(kwargs)
            raise RuntimeError("Stop after inspecting the synthetic task request")
    def client(name):
        assert name == "ecs", "Init must rely on task-definition secret injection"
        return Ecs()
    monkeypatch.setitem(sys.modules, "boto3", types.SimpleNamespace(client=client))
    monkeypatch.setitem(sys.modules, "cfnresponse",
                        types.SimpleNamespace(send=lambda *a, **k: None, SUCCESS="SUCCESS", FAILED="FAILED"))
    monkeypatch.setenv("DOCUMENTDB_HOST", "database.example")
    namespace = {}
    exec(compile(code, "<documentdb-init>", "exec"), namespace)
    namespace["handler"]({"RequestType": "Create", "ResourceProperties": {
        "EcsClusterName": "cluster", "TaskFamily": "registry",
        "Subnets": "subnet", "SecurityGroups": "sg",
    }}, types.SimpleNamespace())
    assert len(calls) == 1
    overrides = calls[0]["overrides"]["containerOverrides"][0]["environment"]
    assert not {"DOCUMENTDB_USERNAME", "DOCUMENTDB_PASSWORD"} & {e["name"] for e in overrides}
    assert next(e["value"] for e in overrides if e["name"] == "RUN_INIT_SCRIPTS") == "true"


@pytest.mark.parametrize("existing_config", [False, True])
def test_ide_bootstrap_writes_private_config_without_password_stdout(tmp_path, existing_config):
    document = template("code-editor.yaml")
    assert "IdePassword" not in document["Outputs"]
    assert document["Outputs"]["IdePasswordSecretArn"]["Value"] == "CodeEditorSecret"
    assert all(not name.startswith("SecretPlaintext") for name in document["Resources"])
    content = document["Resources"]["CodeEditorSSMDoc"]["Properties"]["Content"]
    assert set(content["parameters"]) == {"LinuxFlavor", "CodeEditorPasswordSecretArn"}
    step = next(step for step in content["mainSteps"] if step["name"] == "ConfigureAuthToken")
    script = "\n".join(step["inputs"]["runCommand"])
    script = script.replace("/home/${CodeEditorUser}", str(tmp_path / "participant"))
    script = script.replace("${CodeEditorUser}", "participant").replace("${AWS::Region}", "us-east-1")
    script = script.replace("{{ LinuxFlavor }}", "al2023")
    script = script.replace("{{ CodeEditorPasswordSecretArn }}", "arn:aws:secretsmanager:us-east-1:123456789012:secret:workshop-ide-test")
    config = tmp_path / "participant/.config/code-server/config.yaml"
    old_inode = None
    if existing_config:
        config.parent.mkdir(parents=True)
        config.write_text('password: "OldExposedPassword"\n')
        config.chmod(0o644)
        old_inode = config.stat().st_ino
    binaries = tmp_path / "bin"
    binaries.mkdir()
    helpers = {
        "aws": "#!/bin/sh\nprintf '%s\\n' '{\"password\":\"SyntheticPassword123\"}'\n",
        "sudo": "#!/bin/sh\nshift 2\nexec \"$@\"\n",
        "chown": "#!/bin/sh\nexit 0\n",
        "chpasswd": "#!/bin/sh\ncat >/dev/null\n",
    }
    for name, code in helpers.items():
        executable = binaries / name
        executable.write_text(code)
        executable.chmod(0o700)
    result = subprocess.run(["bash", "-c", script], capture_output=True, text=True,
                            env={**os.environ, "PATH": str(binaries) + os.pathsep + os.environ["PATH"]})
    assert result.returncode == 0, result.stderr
    assert "SyntheticPassword123" not in result.stdout + result.stderr
    assert yaml.safe_load(config.read_text())["password"] == "SyntheticPassword123"
    if existing_config:
        assert config.stat().st_ino != old_inode, "Replace a private inode; do not rewrite a readable old one"
        assert "OldExposedPassword" not in config.read_text()
    assert stat.S_IMODE(config.stat().st_mode) == 0o600
    assert stat.S_IMODE(config.parent.stat().st_mode) == 0o700


@pytest.mark.parametrize("request_type,document_name", [
    ("Create", "bootstrap-document"),
    ("Update", "auth-document"),
])
def test_existing_instance_rotation_runs_only_auth_document_and_waits(monkeypatch, request_type, document_name):
    document = template("code-editor.yaml")
    resource = document["Resources"]["RunCodeEditorSSMDoc"]["Properties"]
    assert resource["UpdateDocumentName"] == "CodeEditorAuthSSMDoc"
    auth = document["Resources"]["CodeEditorAuthSSMDoc"]["Properties"]["Content"]
    bootstrap = document["Resources"]["CodeEditorSSMDoc"]["Properties"]["Content"]
    original = next(s for s in bootstrap["mainSteps"] if s["name"] == "ConfigureAuthToken")
    assert len(auth["mainSteps"]) == 1
    assert auth["mainSteps"][0]["inputs"]["runCommand"][:-1] == original["inputs"]["runCommand"]
    assert "restart code-server" in auth["mainSteps"][0]["inputs"]["runCommand"][-1]
    code = document["Resources"]["RunSSMDocLambda"]["Properties"]["Code"]["ZipFile"]
    calls, responses, polls = [], [], []

    class Ssm:
        exceptions = types.SimpleNamespace(InvalidInstanceId=type("InvalidInstanceId", (Exception,), {}),
                                           InvocationDoesNotExist=type("InvocationDoesNotExist", (Exception,), {}))
        def send_command(self, **kwargs):
            calls.append(kwargs)
            return {"Command": {"CommandId": "command-1"}}
        def get_command_invocation(self, **kwargs):
            polls.append(kwargs)
            return {"Status": "Success"}

    monkeypatch.setitem(sys.modules, "boto3", types.SimpleNamespace(client=lambda name: Ssm()))
    monkeypatch.setitem(sys.modules, "cfnresponse", types.SimpleNamespace(
        send=lambda *args, **kwargs: responses.append((args, kwargs)), SUCCESS="SUCCESS", FAILED="FAILED"))
    monkeypatch.setenv("RetrySleep", "1")
    monkeypatch.setenv("TimeoutThreshold", "5000")
    namespace = {}
    exec(compile(code, "<run-ssm-document>", "exec"), namespace)
    event = {"RequestType": request_type, "PhysicalResourceId": "stable-id", "ResourceProperties": {
        "ServiceToken": "lambda-arn", "ServiceTimeout": 600, "InstanceId": "i-existing",
        "DocumentName": "bootstrap-document", "UpdateDocumentName": "auth-document",
        "CloudWatchLogGroupName": "logs", "LinuxFlavor": "al2023",
        "CodeEditorPasswordSecretArn": "secret-arn",
    }}
    namespace["lambda_handler"](event, types.SimpleNamespace(get_remaining_time_in_millis=lambda: 500000))
    assert calls[0]["DocumentName"] == document_name
    assert calls[0]["Parameters"] == {"LinuxFlavor": ["al2023"], "CodeEditorPasswordSecretArn": ["secret-arn"]}
    assert bool(polls) == (request_type == "Update")
    assert responses[-1][0][2] == "SUCCESS"
    assert responses[-1][1]["physicalResourceId"] == "stable-id"
