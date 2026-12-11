# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0
"""Exercise the deployed inline tools through their supported invocation formats."""
import base64
from copy import deepcopy
import json
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml

from test_registry_bpa_exclusions import CfnLoader

ROOT = Path(__file__).resolve().parents[2]
TOOLS = {
    "FlightsMcpLambda": (
        "search_flights",
        {"origin": "SFO", "destination": "TYO", "date": "2026-09-15",
         "max_results": 1},
    ),
    "HotelsMcpLambda": (
        "search_hotels",
        {"city": "Tokyo", "checkin_date": "2026-09-15",
         "checkout_date": "2026-09-18", "guests": 1, "max_results": 1},
    ),
    "ProductInfoToolLambda": (
        "get_product_info", {"product_id": "PROD-001"},
    ),
}


@pytest.fixture(params=TOOLS)
def tool(request):
    template = yaml.load(
        (ROOT / "static/cfn/tools-gateway/workshop-tools-gateway-stack.yaml")
        .read_text(), Loader=CfnLoader,
    )
    code = template["Resources"][request.param]["Properties"]["Code"]["ZipFile"]
    namespace = {}
    exec(compile(code, "<deployed-inline-tool>", "exec"), namespace)
    name, arguments = TOOLS[request.param]
    return namespace["handler"], name, deepcopy(arguments)


def rpc(tool, method):
    _, name, arguments = tool
    request = {"jsonrpc": "2.0", "id": 21, "method": method}
    if method == "tools/call":
        request["params"] = {"name": name, "arguments": arguments}
    return request


def http(body, encoded=False):
    text = body if isinstance(body, str) else json.dumps(body)
    return {
        "version": "2.0",
        "requestContext": {"http": {"method": "POST"}},
        "body": base64.b64encode(text.encode()).decode() if encoded else text,
        "isBase64Encoded": encoded,
    }


@pytest.mark.parametrize("method", ["tools/list", "tools/call"])
@pytest.mark.parametrize("format", ["direct", "string", "gateway", "http", "base64"])
def test_rpc_results_match_for_supported_invocation_formats(tool, method, format):
    handler, name, _ = tool
    context = SimpleNamespace(client_context=None)
    request = rpc(tool, method)
    expected = handler(deepcopy(request), context)
    assert "result" in expected and "error" not in expected
    if method == "tools/list":
        assert name in {item["name"] for item in expected["result"]["tools"]}
    else:
        assert expected["result"]["content"]
    event = {
        "direct": request,
        "string": json.dumps(request),
        "gateway": {"mcp": {"gatewayRequest": {"body": json.dumps(request)}}},
        "http": http(request),
        "base64": http(request, True),
    }[format]
    assert handler(deepcopy(event), context) == expected


def test_agentcore_bare_arguments_remain_supported(tool):
    handler, name, arguments = tool
    context = SimpleNamespace(client_context=SimpleNamespace(
        custom={"bedrockAgentCoreToolName": "workshop___" + name},
    ))
    result = handler(arguments, context)
    direct = handler(rpc(tool, "tools/call"), SimpleNamespace(client_context=None))
    text = next(
        item["text"] for item in direct["result"]["content"]
        if item["type"] == "text"
    )
    assert result == json.loads(text)


@pytest.mark.parametrize("invalid", ["json", "base64", "utf8"])
def test_invalid_http_body_returns_sanitized_parse_error(tool, invalid):
    handler, _, _ = tool
    event = http("{")
    if invalid == "base64":
        event.update(isBase64Encoded=True, body="%%%")
    elif invalid == "utf8":
        event.update(
            isBase64Encoded=True, body=base64.b64encode(b"\xff").decode(),
        )
    assert handler(event, SimpleNamespace(client_context=None)) == {
        "jsonrpc": "2.0", "id": None,
        "error": {"code": -32700, "message": "Parse error"},
    }
