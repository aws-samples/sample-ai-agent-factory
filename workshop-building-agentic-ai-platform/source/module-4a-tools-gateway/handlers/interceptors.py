# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0
"""AgentCore Gateway interceptor Lambda handlers.

Request interceptor: audit logging + group-based access control for tool invocations.
Response interceptor: group-based tool filtering + field sanitization + Bedrock Guardrails.

Access control uses TOOL_ACCESS_POLICY env var — a JSON map of Cognito group names
to lists of allowed tool name patterns. Example:
    {"gateway-admins": ["*"], "gateway-developers": ["product-*", "order-*"]}
Patterns support trailing wildcard (*) and exact match. When a policy IS
configured, a tools/call is allowed only if one of the caller's groups matches a
pattern; unmatched tools are denied. When NO policy is configured the request
interceptor does not enforce access control and requests pass through unchanged
(fail-open) — see request_interceptor_handler, which gates enforcement on a
non-empty policy. (To make absence-of-policy deny-all, drop the `and policy`
guard there so `_is_tool_allowed` runs and returns False on an empty policy.)
"""

import base64
from copy import deepcopy
import fnmatch
import json
import logging
import math
import re
import time
import os
import uuid
from datetime import datetime, timezone

import boto3
from botocore.config import Config

logger = logging.getLogger(__name__)

AUDIT_TABLE_NAME = os.environ.get("AUDIT_TABLE_NAME", "")
AWS_REGION = os.environ.get("AWS_REGION", os.environ.get("AWS_DEFAULT_REGION", "us-west-2"))
BEDROCK_GUARDRAIL_ID = os.environ.get("BEDROCK_GUARDRAIL_ID", "")
BEDROCK_GUARDRAIL_VERSION = os.environ.get("BEDROCK_GUARDRAIL_VERSION", "DRAFT")
TOOL_ACCESS_POLICY = os.environ.get("TOOL_ACCESS_POLICY", "")

# Fields to strip from tools/list responses (internal metadata)
_INTERNAL_FIELDS = {
    "gatewayTargetId", "embedding", "securityScanResult",
    "healthCheckMessage", "lastHealthCheck", "createdBy",
}

MAX_SCAN_BYTES = 10_000
MAX_CONTENT_ITEMS = 8
MIN_REMAINING_MS = 4_000


class GuardrailPolicyDenied(ValueError):
    """A proven policy block, distinct from screening unavailability."""


def safe_id(value):
    if isinstance(value, str) and len(value) <= 128:
        return value
    if isinstance(value, int) and not isinstance(value, bool) and abs(value) < 2 ** 53:
        return value
    if isinstance(value, float) and math.isfinite(value):
        return value
    return None


def validate_response(body, method):
    """Validate the protocol envelope before trusting any output representation."""
    if not isinstance(body, dict) or set(body) - {"jsonrpc", "id", "result", "error"}:
        raise ValueError("Invalid envelope")
    if "jsonrpc" in body and body["jsonrpc"] != "2.0":
        raise ValueError("Invalid protocol version")
    if body.get("id") is not None and safe_id(body["id"]) is None:
        raise ValueError("Invalid protocol ID")
    result = body.get("result")
    if "error" in body or not isinstance(result, dict):
        raise ValueError("Unscreened result")
    if "isError" in result and not isinstance(result["isError"], bool):
        raise ValueError("Invalid isError")
    if "content" in result:
        if set(result) - {"content", "isError"}:
            raise ValueError("Unsupported result fields")
        return "content"
    if method == "tools/call":
        raise ValueError("Contentless tool result")
    if "tools" in result and set(result) <= {"tools", "nextCursor"}:
        # Catalogue/schema metadata comes from the registered Gateway targets,
        # not the invocation result. Bound it and keep this trust boundary explicit.
        tools = result["tools"]
        if not isinstance(tools, list) or len(tools) > 128 or any(
            not isinstance(tool, dict) or not isinstance(tool.get("name"), str)
            or len(tool["name"]) > 256 for tool in tools
        ):
            raise ValueError("Invalid catalogue")
        if "nextCursor" in result and not isinstance(result["nextCursor"], str):
            raise ValueError("Invalid cursor")
        if len(json.dumps(result, allow_nan=False).encode("utf-8")) > 100_000:
            raise ValueError("Catalogue limit")
        return "catalogue"
    if method == "ping" and not result:
        return "protocol"
    if method == "initialize" and set(result) <= {"protocolVersion", "capabilities", "serverInfo", "instructions"}:
        if (not isinstance(result.get("protocolVersion"), str)
                or not isinstance(result.get("capabilities"), dict)
                or not isinstance(result.get("serverInfo"), dict)
                or len(json.dumps(result, allow_nan=False).encode("utf-8")) > 10_000):
            raise ValueError("Invalid initialization")
        return "protocol"
    raise ValueError("Unsupported result")


def _assessment_actions(value, depth=0):
    """Validate nested assessment structures without logging their values."""
    if depth > 16:
        raise ValueError("Assessment nesting")
    actions = []
    if isinstance(value, dict):
        for key, child in value.items():
            if key == "guardrailOrigin":
                if not isinstance(child, list) or any(not isinstance(origin, str) for origin in child):
                    raise ValueError("Malformed guardrail metadata")
                continue
            if isinstance(key, str) and key.endswith("Policy") and not isinstance(child, dict):
                raise ValueError("Malformed policy")
            if key in ("filters", "topics", "customWords", "managedWordLists",
                       "piiEntities", "regexes", "assessments") and not isinstance(child, list):
                raise ValueError("Malformed policy collection")
            if key == "action":
                if child not in ("NONE", "BLOCKED", "ANONYMIZED"):
                    raise ValueError("Unknown assessment action")
                actions.append(child)
            elif isinstance(child, (dict, list)):
                actions.extend(_assessment_actions(child, depth + 1))
    elif isinstance(value, list):
        if any(not isinstance(child, dict) for child in value):
            raise ValueError("Malformed assessment list")
        for child in value:
            actions.extend(_assessment_actions(child, depth + 1))
    else:
        raise ValueError("Malformed assessments")
    return actions


def _screen_output(body, context, method=""):
    """Collect mapped replacements and commit only after complete screening."""
    kind = validate_response(body, method)
    if kind != "content":
        return
    result = body.get("result")
    if not isinstance(result, dict):
        if "error" in body:
            raise ValueError("Unscreened upstream error")
        return
    if "structuredContent" in result:
        raise ValueError("Unsupported structured output")
    if "content" not in result:
        return
    content = result["content"]
    if not isinstance(content, list) or len(content) > MAX_CONTENT_ITEMS:
        raise ValueError("Content limit")
    if set(result) - {"content", "isError"}:
        raise ValueError("Unsupported result fields")
    total = 0
    for item in content:
        if (not isinstance(item, dict) or item.get("type") != "text"
                or not isinstance(item.get("text"), str)
                or set(item) - {"type", "text"}):
            raise ValueError("Unsupported content")
        total += len(item["text"].encode("utf-8"))
    if total > MAX_SCAN_BYTES:
        raise ValueError("Content limit")
    if boto3 is None:
        raise RuntimeError("Guardrail SDK unavailable")
    bedrock = boto3.client(
        "bedrock-runtime", region_name=AWS_REGION,
        config=Config(connect_timeout=1, read_timeout=2,
                      retries={"total_max_attempts": 1}),
    )
    def screen(text):
        if context is not None and context.get_remaining_time_in_millis() < MIN_REMAINING_MS:
            raise ValueError("Time budget")
        if not text:
            return text
        resp = bedrock.apply_guardrail(
            guardrailIdentifier=BEDROCK_GUARDRAIL_ID,
            guardrailVersion=BEDROCK_GUARDRAIL_VERSION, source="OUTPUT",
            content=[{"text": {"text": text}}],
        )
        if not isinstance(resp, dict) or resp.get("action") not in ("NONE", "GUARDRAIL_INTERVENED"):
            raise ValueError("Invalid decision")
        assessments = resp.get("assessments", [])
        if not isinstance(assessments, list):
            raise ValueError("Malformed assessments")
        actions = _assessment_actions(assessments)
        outputs = resp.get("outputs", [])
        if not isinstance(outputs, list) or any(
            not isinstance(output, dict) or not isinstance(output.get("text"), str)
            for output in outputs
        ):
            raise ValueError("Malformed outputs")
        if resp["action"] == "NONE":
            if any(action != "NONE" for action in actions):
                raise ValueError("Contradictory decision")
            return text
        else:
            if "BLOCKED" in actions or "ANONYMIZED" not in actions:
                raise GuardrailPolicyDenied("Policy intervention")
            if len(outputs) != 1 or not outputs[0]["text"].strip():
                raise ValueError("Missing mapped anonymization")
            masked = outputs[0]["text"]
            if masked == text or len(masked.encode("utf-8")) > MAX_SCAN_BYTES:
                raise ValueError("Invalid anonymization")
            return masked
    if len(content) > 1:
        # Refuse an intervention across item boundaries: its rewritten combined
        # output cannot be mapped safely back to individual content items.
        combined = "".join(item["text"] for item in content)
        if screen(combined) != combined:
            raise GuardrailPolicyDenied("Multipart intervention")
    replacements = [screen(item["text"]) for item in content]
    for item, replacement in zip(content, replacements):
        item["text"] = replacement


def _screening_error(body, context=None, error_class="InvalidEnvelope",
                     elapsed_ms=0, service_code="", is_failure=True):
    # Metadata-only EMF avoids a second synchronous SDK call on the error path.
    request_id = getattr(context, "aws_request_id", "") if context is not None else ""
    request_id = request_id if isinstance(request_id, str) and re.fullmatch(r"[a-zA-Z0-9-]{1,64}", request_id) else ""
    service_code = service_code if isinstance(service_code, str) and re.fullmatch(r"[a-zA-Z0-9_.-]{1,64}", service_code) else ""
    record = {"event": "guardrail_response_withheld", "correlationId": request_id,
              "errorClass": error_class, "serviceErrorCode": service_code,
              "durationMs": elapsed_ms, "policyDenied": not is_failure}
    if is_failure:
        record.update({
            "_aws": {"Timestamp": int(time.time() * 1000),
                     "CloudWatchMetrics": [{"Namespace": "AgentCoreGateway",
                                            "Dimensions": [["FunctionName"]],
                                            "Metrics": [{"Name": "GuardrailFailure", "Unit": "Count"}]}]},
            "FunctionName": os.environ.get("AWS_LAMBDA_FUNCTION_NAME", "local"),
            "GuardrailFailure": 1,
        })
    logger.error(json.dumps(record))
    return {"jsonrpc": "2.0", "id": safe_id(body.get("id")) if isinstance(body, dict) else None,
            "error": {"code": -32603, "message": "Response withheld by guardrail screening."}}


def _decode_jwt_payload(token: str) -> dict:
    """Decode JWT payload without signature verification (for audit logging only).

    WARNING: This MUST NOT be used for authorization decisions. The JWT signature
    is not verified, so claims could be forged. The AgentCore Gateway's CUSTOM_JWT
    authorizer handles actual token validation. This function only extracts claims
    for audit log enrichment.
    """
    try:
        parts = token.split(".")
        if len(parts) < 2:
            return {}
        payload = parts[1]
        # Add padding
        payload += "=" * (4 - len(payload) % 4)
        decoded = base64.urlsafe_b64decode(payload)
        return json.loads(decoded)
    except Exception:
        return {}


def _extract_actor(headers: dict) -> str:
    """Extract actor identity from Authorization header."""
    auth = headers.get("Authorization", headers.get("authorization", ""))
    if not auth.startswith("Bearer "):
        return "unknown"
    token = auth[7:]
    claims = _decode_jwt_payload(token)
    return claims.get("sub", claims.get("client_id", "unknown"))


def _extract_caller_groups(headers: dict) -> list[str]:
    """Extract Cognito groups from JWT Authorization header."""
    auth = headers.get("Authorization", headers.get("authorization", ""))
    if not auth.startswith("Bearer "):
        return []
    claims = _decode_jwt_payload(auth[7:])
    groups = claims.get("cognito:groups", [])
    return groups if isinstance(groups, list) else []


def _load_access_policy() -> dict:
    """Load tool access policy from TOOL_ACCESS_POLICY env var.

    Returns dict mapping group names to lists of tool name patterns.
    Empty dict means no policy (allow all).
    """
    if not TOOL_ACCESS_POLICY:
        return {}
    try:
        policy = json.loads(TOOL_ACCESS_POLICY)
        return policy if isinstance(policy, dict) else {}
    except (json.JSONDecodeError, TypeError):
        logger.warning("Invalid TOOL_ACCESS_POLICY, allowing all access")
        return {}


def _is_tool_allowed(tool_name: str, caller_groups: list[str], policy: dict) -> bool:
    """Check if any of the caller's groups grants access to the named tool.

    Callers gate on a non-empty policy before invoking this (see the handlers),
    so the empty-policy branch below is defensive — in that case this returns
    False (deny). Returns True if any caller group has a matching pattern
    ("*" matches all, "prefix-*" matches prefix); otherwise False.
    """
    if not policy:
        logger.warning("No TOOL_ACCESS_POLICY configured — denying all tool access")
        return False
    for group in caller_groups:
        for pattern in policy.get(group, []):
            if fnmatch.fnmatch(tool_name, pattern):
                return True
    return False


def _extract_request(event: dict) -> tuple[dict, dict]:
    """Extract headers and body from gateway event (envelope or flat)."""
    if "mcp" in event and "gatewayRequest" in event.get("mcp", {}):
        req = event["mcp"]["gatewayRequest"]
        return req.get("headers", {}), req.get("body", {})
    return event.get("headers", {}), event.get("body", {})


def _extract_response(event: dict) -> tuple[dict, dict]:
    """Extract headers and body from gateway response event."""
    if "mcp" in event and "gatewayResponse" in event.get("mcp", {}):
        resp = event["mcp"]["gatewayResponse"]
        return resp.get("headers", {}), resp.get("body", {})
    return event.get("headers", {}), event.get("body", {})


def _parse_body(body) -> dict:
    """Parse body to dict, handling string or dict input."""
    if isinstance(body, str):
        try:
            return json.loads(body)
        except (json.JSONDecodeError, TypeError):
            return {}
    if isinstance(body, dict):
        return body
    return {}


def request_interceptor_handler(event: dict, context) -> dict:
    """Request interceptor: audit log + enforce group-based access control."""
    headers, raw_body = _extract_request(event)
    body = _parse_body(raw_body)

    method = body.get("method", "")
    policy = _load_access_policy()

    # Audit tools/call and tools/list requests.
    #
    # CloudWatch Logs is the primary audit sink and is written unconditionally —
    # DynamoDB is the optional second sink. This used to be gated on
    # AUDIT_TABLE_NAME, which the CDK stack sets to "", so no audit record was
    # produced at all on a default deployment; the observability notebook's
    # "inspect the gateway audit log" step always found zero events. The
    # CloudFormation copies of this handler already log unconditionally, so this
    # also brings the CDK source back into parity with what actually deploys.
    if method in ("tools/call", "tools/list"):
        actor = _extract_actor(headers)
        tool_name = ""
        if method == "tools/call":
            params = body.get("params", {})
            tool_name = params.get("name", "")

        audit_entry = {
            "audit": True,
            "request_id": getattr(context, "aws_request_id", str(uuid.uuid4())),
            "method": method,
            "tool_name": tool_name,
            "client_id": actor,
            "timestamp": datetime.now(timezone.utc).isoformat(),
        }
        # Metadata only: no tool arguments, which can carry caller-supplied data.
        logger.info(json.dumps(audit_entry))

        if AUDIT_TABLE_NAME:
            try:
                dynamo = boto3.resource("dynamodb", region_name=AWS_REGION)
                table = dynamo.Table(AUDIT_TABLE_NAME)
                table.put_item(Item={
                    "toolId": f"gateway:{tool_name}" if tool_name else "gateway:list",
                    "eventId": str(uuid.uuid4()),
                    "action": "GATEWAY_TOOLS_CALL" if method == "tools/call" else "GATEWAY_TOOLS_LIST",
                    "actor": actor,
                    "timestamp": audit_entry["timestamp"],
                    "method": method,
                    "toolName": tool_name,
                })
            except Exception as e:
                # Type only: the message can echo the item, which holds the actor.
                logger.warning("Audit log write failed (non-fatal): %s", type(e).__name__)

    # Enforce access control on tools/call
    if method == "tools/call" and policy:
        tool_name = body.get("params", {}).get("name", "")
        caller_groups = _extract_caller_groups(headers)

        if not _is_tool_allowed(tool_name, caller_groups, policy):
            logger.warning(
                "Access denied: groups=%s tool=%s", caller_groups, tool_name
            )
            # A request interceptor answers the caller directly only through
            # transformedGatewayResponse; a transformedGatewayRequest would be
            # forwarded to the target as the request body. The JSON-RPC error
            # rides in a 200 so MCP clients surface it as a tool error rather
            # than a transport failure.
            return {
                "interceptorOutputVersion": "1.0",
                "mcp": {
                    "transformedGatewayResponse": {
                        "statusCode": 200,
                        "headers": headers,
                        "body": {
                            "jsonrpc": "2.0",
                            "id": body.get("id", ""),
                            "error": {
                                "code": -32600,
                                "message": f"Access denied: your team does not have permission to call '{tool_name}'",
                            },
                        },
                    }
                },
            }

    return {
        "interceptorOutputVersion": "1.0",
        "mcp": {
            "transformedGatewayRequest": {
                "headers": headers,
                "body": body,
            }
        },
    }



def _notification_ack(event):
    """Preserve only a trusted native bodyless initialized-notification ACK."""
    if (not isinstance(event, dict)
            or event.get("interceptorInputVersion") != "1.0"
            or "interceptionPoint" in event and event["interceptionPoint"] != "RESPONSE"):
        return None
    mcp = event.get("mcp")
    if not isinstance(mcp, dict):
        return None
    request, response = mcp.get("gatewayRequest"), mcp.get("gatewayResponse")
    if not isinstance(request, dict) or not isinstance(response, dict):
        return None
    if request.get("httpMethod") != "POST" or request.get("path") != "/mcp":
        return None
    if type(response.get("statusCode")) is not int or response["statusCode"] != 202:
        return None
    if "body" in response:
        return None
    # Unknown native transport metadata is not forwarded. Known alternate output
    # representations must never be treated as a content-free acknowledgement.
    if any(key in response for key in (
            "result", "error", "content", "structuredContent", "chunks",
            "events", "rawBody", "payload")):
        return None
    if any(key in response and response[key] is not False
           for key in ("stream", "streaming", "isStreamingResponse")):
        return None
    headers = response.get("headers", {})
    if not isinstance(headers, dict):
        return None
    body = request.get("body")
    try:
        if isinstance(body, str):
            if len(body.encode("utf-8")) > 10_000:
                return None
            body = json.loads(body)
        if (not isinstance(body, dict)
                or set(body) - {"jsonrpc", "method", "params"}
                or body.get("jsonrpc") != "2.0"
                or body.get("method") != "notifications/initialized"
                or "params" in body and not isinstance(body["params"], dict)
                or len(json.dumps(body, allow_nan=False).encode("utf-8")) > 10_000):
            return None
    except (TypeError, ValueError, RecursionError, OverflowError, UnicodeError):
        return None
    return {"interceptorOutputVersion": "1.0", "mcp": {
        "transformedGatewayResponse": {"statusCode": 202, "headers": headers}}}


def _client_response_ack(event):
    """Preserve a trusted native bodyless 202 for a bounded client response only."""
    if (not isinstance(event, dict)
            or event.get("interceptorInputVersion") != "1.0"
            or "interceptionPoint" in event and event["interceptionPoint"] != "RESPONSE"):
        return None
    mcp = event.get("mcp")
    if not isinstance(mcp, dict):
        return None
    request, response = mcp.get("gatewayRequest"), mcp.get("gatewayResponse")
    if not isinstance(request, dict) or not isinstance(response, dict):
        return None
    if request.get("httpMethod") != "POST" or request.get("path") != "/mcp":
        return None
    if type(response.get("statusCode")) is not int or response["statusCode"] != 202:
        return None
    if "body" in response:
        return None
    if any(key in response for key in (
            "result", "error", "content", "structuredContent", "chunks", "events",
            "rawBody", "payload", "bodyBase64", "binaryBody")):
        return None
    if any(key in response and response[key] is not False
           for key in ("stream", "streaming", "isStreamingResponse", "isBase64Encoded")):
        return None
    headers = response.get("headers", {})
    if not isinstance(headers, dict):
        return None
    def unique_object(pairs):
        value = {}
        for key, item in pairs:
            if key in value:
                raise ValueError("Duplicate JSON key")
            value[key] = item
        return value
    def invalid_constant(value):
        raise ValueError("Nonfinite JSON number")
    nodes = [0]
    def json_shape(value, depth=0):
        nodes[0] += 1
        if nodes[0] > 512 or depth > 12:
            return False
        if value is None or type(value) in (str, bool, int, float):
            return True
        if type(value) is list:
            return all(json_shape(item, depth + 1) for item in value)
        if type(value) is dict:
            return all(type(key) is str and json_shape(item, depth + 1)
                       for key, item in value.items())
        return False
    body = request.get("body")
    try:
        if isinstance(body, str):
            if len(body.encode("utf-8")) > 10_000:
                return None
            body = json.loads(body, object_pairs_hook=unique_object, parse_constant=invalid_constant)
        if (type(body) is not dict or set(body) - {"jsonrpc", "id", "result", "error"}
                or body.get("jsonrpc") != "2.0" or "id" not in body
                or ("result" in body) == ("error" in body)):
            return None
        identifier = body["id"]
        if not ((type(identifier) is str and len(identifier) <= 128)
                or (type(identifier) is int and abs(identifier) < 2 ** 53)):
            return None
        if "result" in body:
            if type(body["result"]) is not dict:
                return None
        else:
            error = body["error"]
            if (type(error) is not dict or set(error) - {"code", "message", "data"}
                    or type(error.get("code")) is not int
                    or not -(2 ** 31) <= error["code"] < 2 ** 31
                    or type(error.get("message")) is not str):
                return None
        if not json_shape(body) or len(json.dumps(body, allow_nan=False).encode("utf-8")) > 10_000:
            return None
    except (TypeError, ValueError, RecursionError, OverflowError, UnicodeError):
        return None
    # Client data and unknown native metadata are neither returned nor logged.
    return {"interceptorOutputVersion": "1.0", "mcp": {
        "transformedGatewayResponse": {"statusCode": 202, "headers": headers}}}


def response_interceptor_handler(event: dict, context) -> dict:
    """Response interceptor: group-based filtering + sanitization + Guardrails."""
    notification_ack = _notification_ack(event)
    if notification_ack is not None:
        return notification_ack
    client_response_ack = _client_response_ack(event)
    if client_response_ack is not None:
        return client_response_ack
    headers, raw_body = _extract_response(event)
    body = deepcopy(_parse_body(raw_body))
    request_method = ""
    if "mcp" in event and "gatewayRequest" in event.get("mcp", {}):
        request_method = _parse_body(event["mcp"]["gatewayRequest"].get("body", {})).get("method", "")
    if BEDROCK_GUARDRAIL_ID:
        try:
            validate_response(body, request_method)
        except Exception:
            return {"interceptorOutputVersion": "1.0", "mcp": {
                "transformedGatewayResponse": {"statusCode": 200, "headers": headers,
                                                "body": _screening_error(body, context, is_failure=False)}}}

    # Extract caller groups from original request (if available in event)
    req_headers = {}
    if "mcp" in event and "gatewayRequest" in event.get("mcp", {}):
        req_headers = event["mcp"]["gatewayRequest"].get("headers", {})

    policy = _load_access_policy()
    caller_groups = _extract_caller_groups(req_headers)

    # Filter + sanitize tools/list responses
    result = body.get("result", {})
    if isinstance(result, dict) and "tools" in result:
        tools = result["tools"]

        # Group-based filtering: only show tools the caller's groups can access
        if policy and req_headers:
            tools = [
                t for t in tools
                if _is_tool_allowed(t.get("name", ""), caller_groups, policy)
            ]
            result["tools"] = tools

        # Strip internal fields
        for tool in tools:
            for field in _INTERNAL_FIELDS:
                tool.pop(field, None)

    # Empty ID is explicit workshop mode. Configured screening never fails open.
    if BEDROCK_GUARDRAIL_ID:
        started = time.perf_counter()
        try:
            _screen_output(body, context, request_method)
        except Exception as exc:
            logger.warning("Guardrail response withheld: %s", type(exc).__name__)
            details = getattr(exc, "response", {})
            service_code = details.get("Error", {}).get("Code", "") if isinstance(details, dict) else ""
            body = _screening_error(
                body, context, type(exc).__name__,
                round((time.perf_counter() - started) * 1000), service_code,
                is_failure=not isinstance(exc, GuardrailPolicyDenied),
            )

    return {
        "interceptorOutputVersion": "1.0",
        "mcp": {
            "transformedGatewayResponse": {
                "statusCode": 200,
                "headers": headers,
                "body": body,
            }
        },
    }
