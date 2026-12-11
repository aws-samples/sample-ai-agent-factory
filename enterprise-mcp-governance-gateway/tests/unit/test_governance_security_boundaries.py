# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0
"""Regression tests for real caller, credential, file, and error boundaries."""
import importlib.util
import io
import json
import os
import shutil
import subprocess
import sys
import traceback
import urllib.error
from pathlib import Path
from unittest.mock import Mock

import pytest
from botocore.exceptions import ClientError

ROOT = Path(__file__).resolve().parents[2]


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, ROOT / path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


completion = load("complete_consent", "cdk/connectors/complete_consent/index.py")
migration = load("reset_legacy", "cdk/connectors/reset_legacy_credentials/index.py")
credentials = load("individual_credentials", "scripts/user_credentials.py")
configs = load("private_mcp_config", "scripts/private_mcp_config.py")


def event(sub="alice", token="alice-token", session="alice-session"):
    return {"requestContext": {"authorizer": {"jwt": {"claims": {"sub": sub, "token_use": "access"}}}},
            "headers": {"Authorization": f"Bearer {token}"},
            "body": json.dumps({"sessionUri": session})}


def consent_clients(monkeypatch, verified="alice"):
    cognito, agentcore = Mock(), Mock()
    cognito.get_user.return_value = {"UserAttributes": [{"Name": "sub", "Value": verified}]}
    monkeypatch.setattr(completion.boto3, "client", lambda service: cognito if service == "cognito-idp" else agentcore)
    return cognito, agentcore


def test_completion_uses_only_service_validated_authenticated_token(monkeypatch):
    cognito, agentcore = consent_clients(monkeypatch)
    assert completion.handler(event(), None)["statusCode"] == 200
    cognito.get_user.assert_called_once_with(AccessToken="alice-token")
    agentcore.complete_resource_token_auth.assert_called_once_with(
        sessionUri="alice-session", userIdentifier={"userToken": "alice-token"})


@pytest.mark.parametrize("payload", [
    {"headers": {"Authorization": "Bearer alice-token"}, "body": "{}"},
    event(sub="victim"),
    {**event(), "body": json.dumps({"sessionUri": "alice-session", "userToken": "victim-token"})},
    {**event(), "body": json.dumps({"sessionUri": "bad session"})},
])
def test_completion_refuses_unproven_identity_or_body_token(monkeypatch, payload):
    _, agentcore = consent_clients(monkeypatch)
    assert completion.handler(payload, None)["statusCode"] in (400, 401, 403)
    agentcore.complete_resource_token_auth.assert_not_called()


def test_revoked_access_token_never_completes(monkeypatch):
    cognito, agentcore = consent_clients(monkeypatch)
    cognito.get_user.side_effect = RuntimeError("private-token-provider-error")
    response = completion.handler(event(), None)
    assert response["statusCode"] == 401
    assert "private-token" not in response["body"]
    agentcore.complete_resource_token_auth.assert_not_called()


def test_wrong_session_denial_is_preserved_without_provider_material(monkeypatch):
    _, agentcore = consent_clients(monkeypatch)
    agentcore.complete_resource_token_auth.side_effect = RuntimeError("victim-token-sensitive-session")
    response = completion.handler(event(session="victim-session"), None)
    assert response["statusCode"] == 403
    assert "victim-token" not in response["body"]
    assert agentcore.complete_resource_token_auth.call_args.kwargs["userIdentifier"] == {"userToken": "alice-token"}


def test_legacy_migration_requires_owned_record_and_restores_individual_password(monkeypatch):
    client = Mock()
    client.get_paginator.return_value.paginate.return_value = [{"Users": [
        {"Username": "legacy-a", "UserStatus": "CONFIRMED"},
        {"Username": "legacy-b", "UserStatus": "CONFIRMED"},
        {"Username": "individual", "UserStatus": "CONFIRMED",
         "Attributes": [{"Name": "custom:credential_version", "Value": "individual-v1"}]},
        {"Username": "federated", "UserStatus": "EXTERNAL_PROVIDER"},
        {"Username": "already-reset", "UserStatus": "FORCE_CHANGE_PASSWORD"},
        {"Username": "forged-marker", "UserStatus": "CONFIRMED",
         "Attributes": [{"Name": "custom:credential_version", "Value": "individual-v1"}]},
        {"Username": "foreign-record", "UserStatus": "CONFIRMED",
         "Attributes": [{"Name": "custom:credential_version", "Value": "individual-v1"}]},
    ]}]
    sm = SecretStore()
    sm.values[credentials.credential_name("pool", "individual")] = json.dumps({
        "pool": "pool", "username": "individual", "version": "individual-v1", "password": "IndividualPassword123!"
    })
    sm.values[credentials.credential_name("pool", "foreign-record")] = json.dumps({
        "pool": "foreign", "username": "victim", "version": "individual-v1", "password": "ForeignPassword123!"
    })
    monkeypatch.setattr(migration.boto3, "client", lambda service: client if service == "cognito-idp" else sm)
    migration.on_event({"RequestType": "Create", "ResourceProperties": {"UserPoolId": "pool"}}, None)
    calls = client.admin_set_user_password.call_args_list
    assert [call.kwargs["Username"] for call in calls] == [
        "legacy-a", "legacy-b", "individual", "already-reset", "forged-marker", "foreign-record"
    ]
    assert calls[2].kwargs["Password"] == "IndividualPassword123!"
    assert calls[2].kwargs["Permanent"] is True
    temporary = [call.kwargs for call in calls if call.kwargs["Username"] != "individual"]
    assert all(call["Permanent"] is False for call in temporary)
    assert len({call["Password"] for call in temporary}) == 5
    assert all(call["Password"] != "ForeignPassword123!" for call in temporary)
    assert client.admin_user_global_sign_out.call_count == 6


def test_legacy_migration_does_not_accept_marker_when_credential_authority_is_unreadable(monkeypatch):
    client, sm = Mock(), Mock()
    client.get_paginator.return_value.paginate.return_value = [{"Users": [
        {"Username": "forged", "UserStatus": "CONFIRMED",
         "Attributes": [{"Name": "custom:credential_version", "Value": "individual-v1"}]}
    ]}]
    sm.get_secret_value.side_effect = ClientError({"Error": {"Code": "AccessDeniedException"}}, "GetSecretValue")
    monkeypatch.setattr(migration.boto3, "client", lambda service: client if service == "cognito-idp" else sm)
    with pytest.raises(ClientError):
        migration.on_event({"RequestType": "Update", "ResourceProperties": {"UserPoolId": "pool"}}, None)
    client.admin_set_user_password.assert_not_called()


class SecretStore:
    def __init__(self):
        self.values = {}
    def get_secret_value(self, SecretId):
        if SecretId not in self.values:
            raise ClientError({"Error": {"Code": "ResourceNotFoundException"}}, "GetSecretValue")
        return {"SecretString": self.values[SecretId]}
    def create_secret(self, Name, SecretString, Tags):
        self.values[Name] = SecretString


def test_per_user_credentials_distinct_bound_and_stable():
    store = SecretStore()
    alice = credentials.credential(store, "pool", "alice")
    bob = credentials.credential(store, "pool", "bob")
    assert alice != bob
    assert credentials.credential(store, "pool", "alice") == alice
    assert len(store.values) == 2
    store.values[credentials.credential_name("pool", "alice")] = json.dumps(
        {"pool": "pool", "username": "bob", "version": "individual-v1", "password": bob})
    with pytest.raises(ValueError):
        credentials.credential(store, "pool", "alice")


def test_repeat_registration_never_resets_individual_password():
    cognito, store = Mock(), SecretStore()
    cognito.admin_get_user.return_value = {
        "Username": "alice", "UserStatus": "CONFIRMED",
        "UserAttributes": [{"Name": "custom:credential_version", "Value": "individual-v1"}]}
    credentials.credential(store, "pool", "alice")
    credentials.register(cognito, store, "pool", "alice", "analyst")
    cognito.admin_set_user_password.assert_not_called()


def test_missing_individual_record_resets_only_its_owner():
    cognito, store = Mock(), SecretStore()
    cognito.admin_get_user.return_value = {
        "Username": "alice", "UserStatus": "CONFIRMED",
        "UserAttributes": [{"Name": "custom:credential_version", "Value": "individual-v1"}]}
    credentials.register(cognito, store, "pool", "alice", "analyst")
    assert cognito.admin_set_user_password.call_args.kwargs["Username"] == "alice"
    cognito.admin_user_global_sign_out.assert_called_once_with(UserPoolId="pool", Username="alice")
    assert len(store.values) == 1


def test_registration_does_not_convert_federated_user_to_password_auth():
    cognito, store = Mock(), Mock()
    cognito.admin_get_user.return_value = {"Username": "idp_alice", "UserStatus": "EXTERNAL_PROVIDER"}
    with pytest.raises(ValueError):
        credentials.register(cognito, store, "pool", "alice@example.com", "analyst")
    store.get_secret_value.assert_not_called()
    cognito.admin_set_user_password.assert_not_called()


def test_token_refuses_legacy_shared_credential_before_secret_or_auth(monkeypatch):
    cognito, store = Mock(), Mock()
    cognito.admin_get_user.return_value = {"UserStatus": "CONFIRMED", "UserAttributes": []}
    monkeypatch.setenv("COGNITO_PASSWORD", "legacy-shared")
    with pytest.raises(ValueError):
        credentials.token(cognito, store, "pool", "client", "victim")
    store.get_secret_value.assert_not_called()
    cognito.admin_initiate_auth.assert_not_called()


def test_individual_token_authenticates_using_only_selected_credential(monkeypatch):
    monkeypatch.delenv("COGNITO_PASSWORD", raising=False)
    store, cognito = SecretStore(), Mock()
    password = credentials.credential(store, "pool", "alice")
    credentials.credential(store, "pool", "bob")
    cognito.admin_get_user.return_value = {
        "Username": "alice", "UserStatus": "CONFIRMED",
        "UserAttributes": [{"Name": "custom:credential_version", "Value": "individual-v1"}]}
    cognito.admin_initiate_auth.return_value = {"AuthenticationResult": {"AccessToken": "alice-token"}}
    assert credentials.token(cognito, store, "pool", "client", "alice") == "alice-token"
    assert cognito.admin_initiate_auth.call_args.kwargs["AuthParameters"] == {
        "USERNAME": "alice", "PASSWORD": password}


@pytest.mark.parametrize("kind", ["claude", "kiro", "agent"])
def test_configs_and_backups_private_even_with_permissive_umask(tmp_path, kind):
    path = tmp_path / "config.json"
    path.write_text('{"mcpServers":{"other":{"url":"preserved"}}}')
    path.chmod(0o644)
    old = os.umask(0o022)
    try:
        backup = configs.write_config(path, "https://gateway.example/mcp", "private-token", kind, backup=True)
    finally:
        os.umask(old)
    assert path.stat().st_mode & 0o777 == 0o600
    assert backup.stat().st_mode & 0o777 == 0o600
    assert path.read_text().find("private-token") >= 0
    if kind != "agent":
        assert json.loads(path.read_text())["mcpServers"]["other"]["url"] == "preserved"


def test_config_symlink_refused(tmp_path):
    victim, link = tmp_path / "victim", tmp_path / "config"
    victim.write_text("unchanged")
    link.symlink_to(victim)
    with pytest.raises(ValueError):
        configs.write_config(link, "https://gateway.example/mcp", "secret")
    assert victim.read_text() == "unchanged"


@pytest.fixture
def atlassian(monkeypatch):
    monkeypatch.setenv("ATLASSIAN_CLOUD_ID", "synthetic-site")
    return load("atlassian_server_security", "connectors/atlassian/mcp_server/server.py")


@pytest.mark.parametrize("failure", ["http", "network", "invalid", "decode"])
def test_atlassian_errors_scrub_all_query_and_exception_paths(atlassian, monkeypatch, caplog, failure):
    marker = "PRIVATE_JQL_CQL_MARKER"
    private_bearer = "PRIVATE_BEARER_MARKER"
    url = "https://api.atlassian.com/query?jql=" + marker
    if failure == "http":
        error = urllib.error.HTTPError(url, 403, marker, {}, io.BytesIO(marker.encode()))
    elif failure == "network":
        error = urllib.error.URLError(url)
    elif failure == "invalid":
        url = "file://" + marker
        error = None
    else:
        error = UnicodeError(marker)
    if error:
        monkeypatch.setattr(atlassian.urllib.request, "urlopen", Mock(side_effect=error))
    with pytest.raises(RuntimeError) as caught:
        atlassian._request("GET", url, private_bearer)
    rendered = "".join(traceback.format_exception(caught.value))
    assert marker not in rendered
    assert marker not in caplog.text
    assert private_bearer not in rendered + caplog.text
    assert caught.value.__suppress_context__


def test_atlassian_legitimate_response_preserved(atlassian, monkeypatch):
    response = Mock()
    response.__enter__ = Mock(return_value=response)
    response.__exit__ = Mock(return_value=False)
    response.read.return_value = b'{"values":[{"key":"PUBLIC"}]}'
    monkeypatch.setattr(atlassian.urllib.request, "urlopen", Mock(return_value=response))
    assert atlassian._request("GET", "https://api.atlassian.com/search", "token") == {"values": [{"key": "PUBLIC"}]}


def service_principals(trust_policy):
    """Service principals a trust policy names; IAM allows one name or a list per statement."""
    names = []
    for statement in trust_policy["Statement"]:
        principal = statement.get("Principal")
        service = principal.get("Service", []) if isinstance(principal, dict) else []
        names.extend([service] if isinstance(service, str) else service)
    return names


def test_consent_template_authorizer_and_secret_role_boundary(monkeypatch, tmp_path):
    from aws_cdk import App, Environment, aws_lambda
    from aws_cdk.assertions import Template
    sys.path.insert(0, str(ROOT / "cdk"))
    from connectors import connector_auth_stack as stack_module
    monkeypatch.setattr(stack_module, "bundled_asset", lambda _: aws_lambda.Code.from_inline("def handler(event, context): pass"))
    stack = stack_module.ConnectorAuthStack(
        App(outdir=str(tmp_path / "cdk.out")), "ConsentSecurityTest",
        env=Environment(account="123456789012", region="us-west-2"))
    template = Template.from_stack(stack).to_json()
    resources = template["Resources"]
    assert not any(r["Type"] == "AWS::Cognito::IdentityPool" for r in resources.values())
    routes = [r["Properties"] for r in resources.values() if r["Type"] == "AWS::ApiGatewayV2::Route"]
    assert any(r["RouteKey"] == "POST /complete" and r["AuthorizationType"] == "JWT"
               and r["AuthorizationScopes"] == ["aws.cognito.signin.user.admin"] for r in routes)
    clients = [(key, r) for key, r in resources.items() if r["Type"] == "AWS::Cognito::UserPoolClient"]
    assert clients and clients[0][1]["DependsOn"]
    assert "custom:credential_version" not in clients[0][1]["Properties"]["WriteAttributes"]
    # Every secret-reading role has Lambda-only trust, never federated user trust.
    roles = {key: r["Properties"] for key, r in resources.items() if r["Type"] == "AWS::IAM::Role"}
    for resource in resources.values():
        if resource["Type"] != "AWS::IAM::Policy":
            continue
        statements = resource["Properties"]["PolicyDocument"]["Statement"]
        if any("secretsmanager:GetSecretValue" in s["Action"] for s in statements):
            for role in resource["Properties"]["Roles"]:
                trust = roles[role["Ref"]]["AssumeRolePolicyDocument"]
                # The parsed principal, compared exactly: a substring of the serialized
                # document would also match the name inside any other value.
                assert any(name == "lambda.amazonaws.com" for name in service_principals(trust))
                assert "Federated" not in json.dumps(trust)


def shell_fixture(tmp_path):
    project, tools = tmp_path / "project", tmp_path / "tools"
    scripts = project / "scripts"
    scripts.mkdir(parents=True)
    tools.mkdir()
    for name in ["connect-coding-agent.sh", "get-token.sh", "user_credentials.py", "private_mcp_config.py"]:
        shutil.copyfile(ROOT / "scripts" / name, scripts / name)
    (tools / "aws").write_text("#!/bin/sh\nprintf '%s\\n' 'https://gateway.example/mcp'\n")
    (tools / "python3").write_text(
        "#!/bin/sh\ncase \"$1\" in */user_credentials.py) printf '%s\\n' 'synthetic-token';; "
        f"*) exec '{sys.executable}' \"$@\";; esac\n")
    (tools / "claude").write_text(
        f"#!{sys.executable}\nimport json,os,sys\nfrom pathlib import Path\n"
        "args=sys.argv[1:]\n"
        "if '--mcp-config' in args:\n"
        " p=Path(args[args.index('--mcp-config')+1]); "
        "Path(os.environ['CONFIG_RECEIPT']).write_text(json.dumps({'path':str(p),'mode':p.stat().st_mode & 511}))\n"
        "sys.exit(3)\n")
    for tool in tools.iterdir():
        tool.chmod(0o755)
    environment = {**os.environ, "PATH": str(tools) + os.pathsep + os.environ["PATH"],
                   "TMPDIR": str(tmp_path), "CONFIG_RECEIPT": str(tmp_path / "receipt.json")}
    return scripts, environment


def test_temporary_claude_config_private_and_cleaned_on_client_failure(tmp_path):
    scripts, environment = shell_fixture(tmp_path)
    result = subprocess.run(["bash", str(scripts / "connect-coding-agent.sh"), "claude"],
                            env=environment, capture_output=True, text=True)
    assert result.returncode != 0
    receipt = json.loads(Path(environment["CONFIG_RECEIPT"]).read_text())
    assert receipt["mode"] == 0o600
    assert not Path(receipt["path"]).exists()
    assert not list(tmp_path.glob("agc-mcp.*"))


def test_registration_mode_does_not_create_unused_temporary_token_config(tmp_path):
    scripts, environment = shell_fixture(tmp_path)
    result = subprocess.run(["bash", str(scripts / "connect-coding-agent.sh"), "claude-register"],
                            env=environment, capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    config = scripts.parent / ".mcp.json"
    assert config.stat().st_mode & 0o777 == 0o600
    assert not list(tmp_path.glob("agc-mcp.*"))


@pytest.mark.parametrize("mode", ["kiro", "kiro-global"])
def test_kiro_persistent_modes_preserve_other_servers_and_private_backups(tmp_path, mode):
    scripts, environment = shell_fixture(tmp_path)
    home = tmp_path / "user-home"
    home.mkdir()
    environment = {**environment, "HOME": str(home)}
    config = (scripts.parent if mode == "kiro" else home) / ".kiro/settings/mcp.json"
    config.parent.mkdir(parents=True)
    config.write_text('{"mcpServers":{"existing":{"url":"preserved"}}}')
    config.chmod(0o644)
    result = subprocess.run(["bash", str(scripts / "connect-coding-agent.sh"), mode],
                            env=environment, capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    assert config.stat().st_mode & 0o777 == 0o600
    assert json.loads(config.read_text())["mcpServers"]["existing"]["url"] == "preserved"
    backups = list(config.parent.glob("mcp.json.backup-*"))
    assert len(backups) == 1
    assert backups[0].stat().st_mode & 0o777 == 0o600
    assert not list(tmp_path.glob("agc-mcp.*"))


@pytest.mark.parametrize("existing", [False, True])
def test_kiro_cli_failure_removes_or_privately_restores_original_config(tmp_path, existing):
    scripts, environment = shell_fixture(tmp_path)
    tools = Path(environment["PATH"].split(os.pathsep)[0])
    (tools / "kiro-cli").write_text(
        f"#!{sys.executable}\nimport json,os,sys\nfrom pathlib import Path\n"
        "p=Path.cwd()/'.kiro/agents/governance-test.json'\n"
        "Path(os.environ['CONFIG_RECEIPT']).write_text(json.dumps({'path':str(p),'mode':p.stat().st_mode & 511}))\n"
        "sys.exit(3)\n")
    (tools / "kiro-cli").chmod(0o755)
    config = scripts.parent / ".kiro/agents/governance-test.json"
    original = '{"mcpServers":{"other":{"url":"preserved"}}}'
    if existing:
        config.parent.mkdir(parents=True)
        config.write_text(original)
        config.chmod(0o644)
    result = subprocess.run(["bash", str(scripts / "connect-coding-agent.sh"), "kiro-cli"],
                            env=environment, capture_output=True, text=True)
    assert result.returncode != 0
    receipt = json.loads(Path(environment["CONFIG_RECEIPT"]).read_text())
    assert receipt["mode"] == 0o600
    if existing:
        assert config.read_text() == original
        assert config.stat().st_mode & 0o777 == 0o600
    else:
        assert not config.exists()
    assert not list(config.parent.glob("governance-test.json.backup-*"))
    assert not list(tmp_path.glob("agc-mcp.*"))


@pytest.mark.parametrize("shell", ["bash", "zsh"])
def test_token_script_sources_without_shared_fallback_or_option_changes(tmp_path, shell):
    executable = shutil.which(shell)
    if not executable:
        pytest.skip(f"{shell} unavailable")
    scripts, environment = shell_fixture(tmp_path)
    result = subprocess.run(
        [executable, "-c", 'source "$1"; test "$AGENTCORE_JWT" = synthetic-token', "--",
         str(scripts / "get-token.sh")],
        env=environment, capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    assert "synthetic-token" not in result.stdout


@pytest.mark.parametrize("shell", ["bash", "zsh"])
def test_token_script_auth_failure_returns_to_sourcing_shell(tmp_path, shell):
    executable = shutil.which(shell)
    if not executable:
        pytest.skip(f"{shell} unavailable")
    scripts, environment = shell_fixture(tmp_path)
    tools = Path(environment["PATH"].split(os.pathsep)[0])
    (tools / "python3").write_text("#!/bin/sh\nexit 1\n")
    result = subprocess.run(
        [executable, "-c", 'source "$1"; result=$?; test "$result" -eq 1 && printf shell-survived', "--",
         str(scripts / "get-token.sh")],
        env=environment, capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    assert result.stdout == "shell-survived"
