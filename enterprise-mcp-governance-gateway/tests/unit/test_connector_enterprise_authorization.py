# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0

"""Causal checks of direct Runtime authorization and current MCP serialization."""
import asyncio
import importlib.util
import json
import sys
import time
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from mcp import types
from starlette.datastructures import Headers

ROOT = Path(__file__).resolve().parents[2]
ISSUER = "https://cognito-idp.us-west-2.amazonaws.com/us-west-2_SYNTHETIC"
GATEWAY_ID = "synthetic-gateway"
PROVIDER_TOKEN = "synthetic-provider-token"
TOKEN_HEADER = "X-Enterprise-Access-Token"


def load(name, relative):
    location = ROOT / relative
    if str(location.parent) not in sys.path:
        sys.path.insert(0, str(location.parent))
    spec = importlib.util.spec_from_file_location(name, location)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def signing_key():
    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


@pytest.fixture
def server(monkeypatch, signing_key):
    monkeypatch.setenv("ATLASSIAN_CLOUD_ID", "synthetic-site")
    monkeypatch.setenv("ENTERPRISE_TOKEN_ISSUER", ISSUER)
    monkeypatch.setenv("ENTERPRISE_GATEWAY_ID", GATEWAY_ID)
    monkeypatch.setenv("ENTERPRISE_REGION", "us-west-2")
    module = load("connector_enterprise_server", "connectors/atlassian/mcp_server/server.py")
    gateway = {
        "authorizerType": "CUSTOM_JWT",
        "authorizerConfiguration": {"customJWTAuthorizer": {
            "discoveryUrl": ISSUER + "/.well-known/openid-configuration",
            "allowedClients": ["primary-client", "spa-client"],
        }},
    }
    control = Mock()
    control.get_gateway.return_value = gateway
    monkeypatch.setattr(module.boto3, "client", Mock(return_value=control))
    jwks = jwt.PyJWKClient(ISSUER + "/.well-known/jwks.json")
    key = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(signing_key.public_key()))
    key.update({"kid": "synthetic-key", "use": "sig", "alg": "RS256"})
    jwks.fetch_data = Mock(return_value={"keys": [key]})
    module._jwks_client = jwks
    module._test_control = control
    module._test_gateway = gateway
    module._test_provider = Mock(return_value={
        "key": "PUBLIC-1", "id": "safe-id", "title": "Public title",
        "fields": {"summary": "Public summary"}, "version": {"number": 2},
    })
    monkeypatch.setattr(module, "_request", module._test_provider)
    return module


def token(signing_key, **overrides):
    now = int(time.time())
    claims = {
        "iss": ISSUER, "sub": "enterprise-user", "iat": now - 1,
        "exp": now + 300, "token_use": "access", "client_id": "primary-client",
    }
    claims.update(overrides)
    return jwt.encode(claims, signing_key, algorithm="RS256", headers={"kid": "synthetic-key"})


def context(access=None, **headers):
    values = {"Authorization": "Bearer " + PROVIDER_TOKEN, **headers}
    if access is not None:
        values[TOKEN_HEADER] = "Bearer " + access
    return SimpleNamespace(request_context=SimpleNamespace(
        request=SimpleNamespace(headers=Headers(values)),
    ))


WRITES = [
    ("createJiraIssue", {"projectKey": "PUBLIC", "summary": "Public summary"}),
    ("editJiraIssue", {"issueKey": "PUBLIC-1", "summary": "Public summary"}),
    ("addCommentToJiraIssue", {"issueKey": "PUBLIC-1", "comment": "Public comment"}),
    ("transitionJiraIssue", {"issueKey": "PUBLIC-1", "transitionId": "1"}),
    ("createConfluencePage", {"spaceId": "safe-space", "title": "Public", "body": "Public"}),
    ("updateConfluencePage", {"pageId": "safe-page", "title": "Public", "body": "Public", "version": 2}),
]
READS = [
    ("getJiraIssue", {"issueKey": "PUBLIC-1"}),
    ("searchJiraIssuesUsingJql", {"jql": "project=PUBLIC"}),
    ("getVisibleJiraProjects", {}),
    ("getConfluencePage", {"pageId": "safe-page"}),
    ("searchConfluenceUsingCql", {"cql": "type=page"}),
    ("getConfluenceSpaces", {}),
]


@pytest.mark.parametrize("name,args", WRITES)
@pytest.mark.parametrize("enterprise", ["missing", "reader"])
def test_direct_provider_bearer_cannot_write(server, signing_key, name, args, enterprise):
    access = token(signing_key) if enterprise == "reader" else None
    ctx = context(access, role="atlassian-writer", **{"X-Gateway-Validated": "true"})
    with pytest.raises(RuntimeError, match="Enterprise"):
        getattr(server, name)(**args, ctx=ctx)
    server._test_provider.assert_not_called()


@pytest.mark.parametrize("name,args", WRITES)
def test_registered_mcp_dispatch_cannot_bypass_writer_check(server, signing_key, name, args):
    server.mcp.get_context = lambda: context(token(signing_key))
    request = types.CallToolRequest(method="tools/call", params=types.CallToolRequestParams(
        name=name, arguments=args,
    ))
    dispatched = asyncio.run(server.mcp._mcp_server.request_handlers[types.CallToolRequest](request))
    assert dispatched.root.isError is True
    assert "Enterprise write authorization failed" in dispatched.root.content[0].text
    server._test_provider.assert_not_called()


@pytest.mark.parametrize("name,args", WRITES)
@pytest.mark.parametrize("client", ["primary-client", "spa-client"])
def test_signed_writer_preserves_per_user_provider_authority(server, signing_key, name, args, client):
    getattr(server, name)(**args, ctx=context(token(
        signing_key, role="atlassian-writer", client_id=client,
    )))
    assert server._test_provider.call_count == 1
    assert server._test_provider.call_args.args[2] == PROVIDER_TOKEN
    server._test_control.get_gateway.assert_called_once_with(gatewayIdentifier=GATEWAY_ID)


@pytest.mark.parametrize("name,args", READS)
def test_signed_reader_preserves_read_tools(server, signing_key, name, args):
    getattr(server, name)(**args, ctx=context(token(signing_key)))
    assert server._test_provider.call_args.args[2] == PROVIDER_TOKEN


@pytest.mark.parametrize("overrides", [
    {"iss": "https://attacker.invalid"}, {"exp": 1}, {"iat": 4_000_000_000},
    {"token_use": "id"}, {"client_id": "foreign-client"}, {"sub": ""},
    {"role": ["atlassian-writer"]}, {"role": "atlassian-writer "},
])
def test_wrong_claims_never_reach_provider(server, signing_key, overrides):
    claims = {"role": "atlassian-writer", **overrides}
    with pytest.raises(RuntimeError, match="Enterprise"):
        server.createJiraIssue("PUBLIC", "Public", ctx=context(token(signing_key, **claims)))
    server._test_provider.assert_not_called()


def test_forged_signature_and_token_urls_cannot_select_trust(server, signing_key):
    foreign_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    access = token(foreign_key, role="atlassian-writer")
    with pytest.raises(RuntimeError, match="Enterprise"):
        server.createJiraIssue("PUBLIC", "Public", ctx=context(access))
    server._test_provider.assert_not_called()
    claims = jwt.decode(token(signing_key, role="atlassian-writer"), options={"verify_signature": False})
    access = jwt.encode(claims, signing_key, algorithm="RS256", headers={
        "kid": "synthetic-key", "jku": "https://attacker.invalid/jwks",
    })
    server.createJiraIssue("PUBLIC", "Public", ctx=context(access))
    assert server._jwks_client.uri == ISSUER + "/.well-known/jwks.json"


@pytest.mark.parametrize("algorithm", ["HS256", "none"])
def test_alternate_jwt_algorithms_do_not_reach_provider(server, signing_key, algorithm):
    claims = jwt.decode(token(signing_key, role="atlassian-writer"), options={"verify_signature": False})
    access = jwt.encode(claims, "synthetic-negative-test-key-000000" if algorithm == "HS256" else None,
                        algorithm=algorithm, headers={"kid": "synthetic-key"})
    with pytest.raises(RuntimeError, match="Enterprise"):
        server.createJiraIssue("PUBLIC", "Public", ctx=context(access))
    server._test_provider.assert_not_called()


def test_missing_deployment_binding_fails_closed(server, signing_key):
    server.ENTERPRISE_GATEWAY_ID = ""
    with pytest.raises(RuntimeError, match="Enterprise"):
        server.createJiraIssue("PUBLIC", "Public", ctx=context(token(signing_key, role="atlassian-writer")))
    server._test_provider.assert_not_called()


def test_missing_provider_bearer_does_not_reach_provider(server, signing_key):
    ctx = context(token(signing_key, role="atlassian-writer"))
    ctx.request_context.request.headers = Headers({
        TOKEN_HEADER: "Bearer " + token(signing_key, role="atlassian-writer"),
    })
    with pytest.raises(RuntimeError, match="provider Authorization"):
        server.createJiraIssue("PUBLIC", "Public", ctx=ctx)
    server._test_provider.assert_not_called()


@pytest.mark.parametrize("clients", [[], None, "", [""]])
def test_missing_or_empty_gateway_client_allowlist_fails_closed(server, signing_key, clients):
    server._test_gateway["authorizerConfiguration"]["customJWTAuthorizer"]["allowedClients"] = clients
    with pytest.raises(RuntimeError, match="Enterprise"):
        server.createJiraIssue("PUBLIC", "Public", ctx=context(token(signing_key, role="atlassian-writer")))
    server._test_provider.assert_not_called()


def test_mismatched_configured_gateway_issuer_fails_closed(server, signing_key):
    server._test_gateway["authorizerConfiguration"]["customJWTAuthorizer"]["discoveryUrl"] = "https://attacker.invalid"
    with pytest.raises(RuntimeError, match="Enterprise"):
        server.createJiraIssue("PUBLIC", "Public", ctx=context(token(signing_key, role="atlassian-writer")))
    server._test_provider.assert_not_called()


@pytest.mark.parametrize("failure", ["JWKS", "gateway"])
def test_verification_outage_fails_closed_without_private_errors(server, signing_key, failure, caplog):
    marker = "PRIVATE_ERROR_MARKER"
    if failure == "JWKS":
        server._jwks_client.fetch_data.side_effect = RuntimeError(marker)
    else:
        server._test_control.get_gateway.side_effect = RuntimeError(marker)
    with pytest.raises(RuntimeError) as caught:
        server.createJiraIssue("PUBLIC", "Public", ctx=context(token(signing_key, role="atlassian-writer")))
    assert marker not in str(caught.value) + caplog.text
    assert caught.value.__suppress_context__
    server._test_provider.assert_not_called()


def test_trusted_interceptor_forwards_enterprise_token_separately(monkeypatch):
    request = load("connector_request_forwarding", "lambdas/request-interceptor/index.py")
    monkeypatch.setattr(request.guardrail, "enabled", lambda: False)
    auth = "Bearer synthetic-authenticated-cognito-token"
    body = {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
            "params": {"name": "Atlassian___getJiraIssue", "arguments": {"issueKey": "PUBLIC-1"}}}
    event = {"mcp": {"gatewayRequest": {"body": body, "headers": {
        "authorization": auth, TOKEN_HEADER.lower(): "Bearer attacker-writer-token",
    }}}}
    forwarded = request.handler(event, None)["mcp"]["transformedGatewayRequest"]
    assert forwarded["headers"] == {TOKEN_HEADER: auth}
    assert forwarded["body"] == body
    assert "Authorization" not in forwarded["headers"]


def event_for(result):
    return {"mcp": {
        "gatewayRequest": {"body": {"method": "tools/call", "params": {"name": "Atlassian___getJiraIssue"}}},
        "gatewayResponse": {"statusCode": 200, "body": {"jsonrpc": "2.0", "id": 1, "result": result}},
    }}


@pytest.fixture
def response(monkeypatch):
    module = load("connector_response_screening", "lambdas/response-interceptor/index.py")
    monkeypatch.setattr(module.guardrail, "enabled", lambda: False)
    return module


def test_current_atlassian_bare_dict_dispatch_remains_text_only_and_screened(server, signing_key, response):
    marker = "synthetic@example.com"
    server._test_provider.return_value = {"key": "PUBLIC-1", "fields": {"summary": marker}}
    server.mcp.get_context = lambda: context(token(signing_key))
    request = types.CallToolRequest(method="tools/call", params=types.CallToolRequestParams(
        name="getJiraIssue", arguments={"issueKey": "PUBLIC-1"},
    ))
    dispatched = asyncio.run(server.mcp._mcp_server.request_handlers[types.CallToolRequest](request))
    raw = dispatched.root.model_dump(mode="json", by_alias=True, exclude_none=True)
    assert marker in raw["content"][0]["text"]
    assert "structuredContent" not in raw
    sanitized = response.handler(event_for(raw), None)["mcp"]["transformedGatewayResponse"]["body"]
    assert marker not in json.dumps(sanitized)
    assert sanitized["result"]["isError"] is False


def test_target_registration_allowlists_only_separate_enterprise_header(monkeypatch):
    import boto3
    control = Mock()
    control.list_gateway_targets.return_value = {"items": []}
    control.create_gateway_target.return_value = {"targetId": "synthetic-target"}
    monkeypatch.setattr(boto3, "client", Mock(return_value=control))
    register = load("connector_target_registration", "cdk/connectors/register_atlassian_target/index.py")
    register.on_event({"RequestType": "Create", "ResourceProperties": {
        "GatewayId": GATEWAY_ID, "RuntimeArn": "arn:aws:bedrock-agentcore:us-west-2:123456789012:runtime/synthetic",
        "Region": "us-west-2", "ToolSchema": '{"tools":[]}', "ProviderArn": "synthetic-provider",
        "DefaultReturnUrl": "http://localhost:8080/callback", "Scopes": ["read:jira-work"],
        "EnterpriseTokenHeader": TOKEN_HEADER,
    }}, None)
    arguments = control.create_gateway_target.call_args.kwargs
    assert arguments["metadataConfiguration"] == {"allowedRequestHeaders": [TOKEN_HEADER]}
    assert arguments["credentialProviderConfigurations"][0]["credentialProviderType"] == "OAUTH"
    assert arguments["credentialProviderConfigurations"][0]["credentialProvider"]["oauthCredentialProvider"]["grantType"] == "AUTHORIZATION_CODE"


def test_connector_template_configures_independent_enterprise_boundary(monkeypatch, tmp_path):
    from aws_cdk import App, Environment, aws_lambda
    from aws_cdk.assertions import Template
    sys.path.insert(0, str(ROOT / "cdk"))
    from connectors import atlassian_stack as module
    monkeypatch.setattr(module, "bundled_asset", lambda _: aws_lambda.Code.from_inline(
        "def on_event(event, context): pass",
    ))
    stack = module.AtlassianConnectorStack(
        App(outdir=str(tmp_path / "cdk.out")), "ConnectorBoundaryTest",
        env=Environment(account="123456789012", region="us-west-2"),
        client_id="synthetic-client", cloud_id="synthetic-site",
    )
    resources = Template.from_stack(stack).to_json()["Resources"]
    runtime = next(value["Properties"] for value in resources.values()
                   if value["Type"] == "AWS::BedrockAgentCore::Runtime")
    assert runtime["RequestHeaderConfiguration"]["RequestHeaderAllowlist"] == ["Authorization", TOKEN_HEADER]
    env = runtime["EnvironmentVariables"]
    assert env["ENTERPRISE_REGION"] == "us-west-2"
    assert "ENTERPRISE_TOKEN_ISSUER" in env and "ENTERPRISE_GATEWAY_ID" in env
    policies = [value["Properties"]["PolicyDocument"]["Statement"] for value in resources.values()
                if value["Type"] == "AWS::IAM::Policy"]
    discovery = [statement for policy in policies for statement in policy
                 if statement.get("Sid") == "ReadEnterpriseGatewayClients"]
    assert len(discovery) == 1
    assert discovery[0]["Action"] == "bedrock-agentcore:GetGateway"
    assert "*" not in json.dumps(discovery[0]["Resource"])
    target = next(value["Properties"] for value in resources.values()
                  if value["Type"] == "AWS::CloudFormation::CustomResource"
                  and value["Properties"].get("TargetName") == "Atlassian")
    assert target["EnterpriseTokenHeader"] == TOKEN_HEADER
