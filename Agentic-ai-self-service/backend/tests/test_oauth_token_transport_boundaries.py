"""Exercise token POSTs through the real pinned transport with synthetic peers."""

import ast
import json
import socket
import urllib.error

import pytest
from app.models.components import ModelConfiguration, RuntimeConfiguration
from app.services import code_generator, codegen_templates, deployment, outbound_http
from app.services import gateway_deployer as gateway

from tests.test_control_plane_fetch_boundaries import install_peer, record

ENDPOINT = "https://token.public.example/oauth2/token"
SECRET = "synthetic-oauth-secret-for-offline-test"  # pragma: allowlist secret
CLIENT = {"client_id": "synthetic-client", "token_endpoint": ENDPOINT, "scope": "gateway/invoke"}


def token_peer(monkeypatch, wire, *, public_lookups=2):
    sock, names, lookups = install_peer(monkeypatch, wire)

    def dns(*args):
        lookups.append(args)
        return [record()] if len(lookups) <= public_lookups else [record("169.254.169.254")]

    monkeypatch.setattr(socket, "getaddrinfo", dns)
    monkeypatch.setattr(gateway, "resolve_client_secret", lambda _client: SECRET)
    monkeypatch.delenv("OAUTH_TOKEN_ENDPOINT_HOST_ALLOWLIST", raising=False)
    return sock, names, lookups


def success_wire(body):
    return b"HTTP/1.1 200 OK\r\nContent-Length: " + str(len(body)).encode() + b"\r\n\r\n" + body


@pytest.mark.parametrize("status", [301, 302, 303, 307, 308])
@pytest.mark.parametrize(
    "destination",
    [
        "http://169.254.169.254/latest/meta-data/",
        "https://127.0.0.1/private",
        "https://other-public.example/collect",
    ],
)
def test_token_redirect_cannot_send_a_second_request(monkeypatch, status, destination):
    wire = f"HTTP/1.1 {status} Redirect\r\nLocation: {destination}\r\nContent-Length: 0\r\n\r\n".encode()
    sock, names, lookups = token_peer(monkeypatch, wire)
    with pytest.raises(gateway.TokenRequestError) as error:
        gateway.get_cognito_token(CLIENT)
    assert error.value.status == status
    assert str(error.value) == f"Token request failed: HTTP {status}"
    assert sock.connected == ("93.184.216.34", 443)
    assert names == ["token.public.example"]
    assert len(lookups) == 2
    assert sock.sent.count(b"POST ") == 1
    assert b"GET " not in sock.sent
    assert sock.closed


def test_token_dns_change_between_validation_and_connection_is_refused(monkeypatch):
    sock, _, lookups = token_peer(monkeypatch, success_wire(b"{}"), public_lookups=1)
    with pytest.raises(urllib.error.URLError, match="non-public"):
        gateway.get_cognito_token(CLIENT)
    assert len(lookups) == 2
    assert sock.connected is None
    assert sock.sent == b""


def test_token_post_pins_the_second_public_answer_and_preserves_tls_and_form(monkeypatch):
    body = json.dumps({"access_token": "synthetic-success-token"}).encode()
    sock, names, lookups = token_peer(monkeypatch, success_wire(body))
    monkeypatch.setenv("https_proxy", "http://169.254.169.254:80")
    assert gateway.get_cognito_token(CLIENT) == "synthetic-success-token"
    assert sock.connected == ("93.184.216.34", 443)
    assert names == ["token.public.example"]
    assert len(lookups) == 2
    assert b"Host: token.public.example\r\n" in sock.sent
    assert b"POST /oauth2/token HTTP/1.1\r\n" in sock.sent
    assert b"grant_type=client_credentials" in sock.sent
    assert SECRET.encode() in sock.sent
    assert b"scope=gateway%2Finvoke" in sock.sent
    assert sock.closed


def test_http_error_has_status_only_and_closes_without_reading_remote_body(monkeypatch):
    wire = b"HTTP/1.1 401 Unauthorized\r\nContent-Length: " + str(len(SECRET)).encode() + b"\r\n\r\n" + SECRET.encode()
    sock, _, lookups = token_peer(monkeypatch, wire)
    with pytest.raises(gateway.TokenRequestError) as error:
        gateway.get_cognito_token(CLIENT)
    assert str(error.value) == "Token request failed: HTTP 401"
    assert error.value.__suppress_context__
    assert SECRET not in str(error.value)
    assert len(lookups) == 2
    assert sock.closed


@pytest.mark.parametrize(
    "body", [b"[]", b'{"access_token": 123}', b'{"access_token": ""}', b'{"access_token": " "}', b"{", b"\xff"]
)
def test_invalid_success_payload_does_not_become_an_access_token(monkeypatch, body):
    token_peer(monkeypatch, success_wire(body))
    with pytest.raises(RuntimeError, match="Token response"):
        gateway.get_cognito_token(CLIENT)


def test_token_success_body_has_a_bound_before_json_decoding(monkeypatch):
    monkeypatch.setattr(outbound_http, "MAX_RESPONSE_BYTES", 64)
    sock, _, _ = token_peer(monkeypatch, success_wire(b"x" * 65))
    with pytest.raises(outbound_http.ResponseTooLarge):
        gateway.get_cognito_token(CLIENT)
    assert sock.closed


def emitted_token_helper(variant):
    if variant == "gateway":
        source = code_generator._generate_strands_gateway("Safe prompt.", "model", {}, region="us-east-1")
        name = "_get_gateway_token"
    elif variant == "memory":
        source = code_generator._generate_memory_agent(
            "Safe prompt.", "model", "us-east-1", has_gateway=True, creds={"client_id": "synthetic-client"}
        )
        name = "_get_gateway_token"
    else:
        config = RuntimeConfiguration(
            name="synthetic-agent",
            system_prompt="Safe prompt.",
            model=ModelConfiguration(model_id="model"),
        )
        source = deployment.generate_unified_agent_code(
            config, connected_tools=["gateway"], gateway_result={"gateway_url": "https://gateway.public.example/mcp"}
        )
        name = "_get_oauth_token"
    # Compile every generated artifact, then execute only the token helper and
    # canonical transport. Agent initialization, model calls and AWS SDK imports
    # are outside this causal test.
    compile(source, f"<{variant}-agent>", "exec")
    tree = ast.parse(source)
    function = next(node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == name)
    canonical = ast.parse(codegen_templates.pinned_https_transport_source())
    required = {node.name for node in canonical.body if isinstance(node, ast.FunctionDef | ast.ClassDef)}
    transport_nodes = []
    found = set()
    for node in tree.body:
        if isinstance(node, ast.Import) and all(
            alias.name
            in {
                "http.client",
                "io",
                "ipaddress",
                "math",
                "socket",
                "ssl",
                "time",
                "urllib.error",
                "urllib.parse",
                "urllib.request",
            }
            for alias in node.names
        ):
            transport_nodes.append(node)
        elif isinstance(node, ast.FunctionDef | ast.ClassDef) and node.name in required:
            transport_nodes.append(node)
            found.add(node.name)
        elif isinstance(node, ast.Assign) and any(
            isinstance(target, ast.Name) and target.id == "MAX_RESPONSE_BYTES" for target in node.targets
        ):
            transport_nodes.append(node)
    assert found == required, "The emitted artifact must include every pinned transport dependency"
    namespace = {"json": json}
    exec(
        compile(ast.Module(body=transport_nodes, type_ignores=[]), f"<{variant}-emitted-transport>", "exec"), namespace
    )
    exec(compile(ast.Module(body=[function], type_ignores=[]), f"<{variant}-token-helper>", "exec"), namespace)
    namespace.update(
        GATEWAY_AUTH_MODE="oauth2",
        COGNITO_CLIENT_ID="synthetic-client",
        COGNITO_TOKEN_ENDPOINT=ENDPOINT,
        COGNITO_SCOPE="gateway/invoke",
        _resolve_client_secret=lambda: SECRET,
    )
    return namespace, namespace[name]


@pytest.mark.parametrize("variant", ["gateway", "memory", "legacy"])
def test_each_generated_token_helper_rejects_private_redirects_without_logging_payload(monkeypatch, capsys, variant):
    wire = (
        b"HTTP/1.1 303 Redirect\r\nLocation: http://169.254.169.254/private?credential="
        + SECRET.encode()
        + b"\r\nContent-Length: 0\r\n\r\n"
    )
    sock, names, lookups = token_peer(monkeypatch, wire, public_lookups=1)
    _, helper = emitted_token_helper(variant)
    assert helper() == ""
    assert len(lookups) == 1
    assert names == ["token.public.example"]
    assert sock.sent.count(b"POST ") == 1
    assert b"GET " not in sock.sent
    assert sock.closed
    output = capsys.readouterr().out
    assert "HTTPError" in output
    assert SECRET not in output
    assert "169.254.169.254" not in output


@pytest.mark.parametrize("variant", ["gateway", "memory", "legacy"])
def test_each_generated_token_helper_pins_dns_and_mints_a_valid_token(monkeypatch, variant):
    sock, names, lookups = token_peer(
        monkeypatch, success_wire(b'{"access_token": "synthetic-success-token"}'), public_lookups=1
    )
    _, helper = emitted_token_helper(variant)
    assert helper() == "synthetic-success-token"
    assert sock.connected == ("93.184.216.34", 443)
    assert names == ["token.public.example"]
    assert len(lookups) == 1
    assert sock.sent.count(b"POST ") == 1
    assert sock.closed


@pytest.mark.parametrize("variant", ["gateway", "memory", "legacy"])
def test_generated_token_helpers_refuse_private_dns_before_connect(monkeypatch, variant):
    sock, _, lookups = token_peer(monkeypatch, success_wire(b"{}"), public_lookups=0)
    _, helper = emitted_token_helper(variant)
    assert helper() == ""
    assert len(lookups) == 1
    assert sock.connected is None
    assert sock.sent == b""
