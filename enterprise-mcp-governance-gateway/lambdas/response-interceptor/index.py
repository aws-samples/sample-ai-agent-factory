# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0

"""AgentCore Gateway RESPONSE Interceptor.

Runs AFTER the target tool executes, BEFORE the response reaches the caller.
Responsibilities:
  1. Redact PII (email, US phone, SSN, credit card) from text content.
  2. Truncate oversized text payloads to a 50KB limit.
  3. Emit a structured JSON audit record to stdout (CloudWatch Logs).

Compliance note: This interceptor provides data minimization but does not
constitute full regulatory compliance. If handling PHI, additional HIPAA controls
are required. If processing payment data, PCI-DSS requirements apply. If handling
EU user data, GDPR considerations are necessary.

I/O schema (per AgentCore Gateway interceptor contract):

  Input:
    {
      "interceptorInputVersion": "1.0",
      "mcp": {
        "gatewayRequest":  { "headers": {...}, "body": { ...tools/call... } },
        "gatewayResponse": {
          "statusCode": 200,
          "headers": {...},
          "body": {
            "jsonrpc": "2.0",
            "id": 1,
            "result": { "content": [{"type": "text", "text": "..."}] }
          }
        }
      }
    }

  Output:
    {
      "interceptorOutputVersion": "1.0",
      "mcp": {
        "transformedGatewayResponse": {
          "statusCode": <statusCode>,
          "body": { ...modified response... }
        }
      }
    }
"""
import json
from copy import deepcopy
import logging
import os
import re

import guardrail  # Bedrock Guardrails helper (no-op unless GUARDRAIL_ID is set)

logger = logging.getLogger()
logger.setLevel(os.environ.get("LOG_LEVEL", "INFO"))

OUTPUT_VERSION = "1.0"

# Order matters: SSN and credit card are matched before the generic phone
# pattern so that more specific structures are redacted with the right label.
PII_PATTERNS = (
    ("email", re.compile(r"[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}")),
    (
        "credit_card",
        re.compile(r"\b(?:\d[ -]?){13,16}\b"),
    ),
    ("ssn", re.compile(r"\b\d{3}-\d{2}-\d{4}\b")),
    (
        "phone",
        re.compile(r"\b(?:\+?1[-.\s]?)?\(?\d{3}\)?[-.\s]?\d{3}[-.\s]?\d{4}\b"),
    ),
)

# 50KB cap on a single text item's length (characters).
MAX_TEXT_SIZE = 50_000


def redact_pii(text: str):
    """Redact PII from text. Returns (redacted_text, {pii_type: count})."""
    counts = {}
    for pii_type, pattern in PII_PATTERNS:
        # Use a counter closure so we tally only genuine substitutions.
        n = [0]

        def _sub(_match, _label=pii_type, _n=n):
            _n[0] += 1
            return f"[REDACTED_{_label.upper()}]"

        text = pattern.sub(_sub, text)
        if n[0]:
            counts[pii_type] = n[0]
    return text, counts


def _redact_content(response_body: dict):
    """Redact PII in JSON-RPC error messages and every result text item.

    Mutates response_body in place. Returns aggregate redaction counts.
    """
    totals = {}
    error = response_body.get("error")
    if isinstance(error, dict) and isinstance(error.get("message"), str):
        error["message"], counts = redact_pii(error["message"])
        totals.update(counts)
    result = response_body.get("result")
    if not isinstance(result, dict):
        return totals
    content = result.get("content")
    if not isinstance(content, list):
        return totals
    for item in content:
        if isinstance(item, dict) and item.get("type") == "text" and isinstance(item.get("text"), str):
            redacted, counts = redact_pii(item["text"])
            item["text"] = redacted
            for key, value in counts.items():
                totals[key] = totals.get(key, 0) + value
    return totals


def _truncate_content(response_body: dict) -> bool:
    """Truncate any text content item exceeding MAX_TEXT_SIZE. Returns whether
    truncation occurred. Mutates response_body in place.
    """
    truncated = False
    result = response_body.get("result")
    if not isinstance(result, dict):
        return truncated
    content = result.get("content")
    if not isinstance(content, list):
        return truncated
    for item in content:
        if isinstance(item, dict) and item.get("type") == "text":
            text = item.get("text", "")
            if isinstance(text, str) and len(text) > MAX_TEXT_SIZE:
                item["text"] = (
                    text[:MAX_TEXT_SIZE]
                    + "\n\n[TRUNCATED: response exceeded 50KB limit]"
                )
                truncated = True
    return truncated


def _guardrail_content(response_body: dict, context=None, method="") -> dict:
    """Run each text content item through the Bedrock Guardrail (OUTPUT source).

    Mutates response_body in place, replacing text with the guardrail's anonymized
    output when it intervenes. No-op unless GUARDRAIL_ID is set. Returns a small
    summary {applied, intervened, reasons}.
    """
    summary = {"applied": False, "intervened": 0, "reasons": [], "denied": False}
    if isinstance(response_body, dict) and "error" in response_body:
        # Protocol errors carry text too. Bound the complete supported shape,
        # screen its message, and never forward unscanned error data/metadata.
        try:
            error = response_body["error"]
            if (set(response_body) != {"jsonrpc", "id", "error"}
                    or response_body["jsonrpc"] != "2.0"
                    or response_body["id"] is not None and guardrail.safe_id(response_body["id"]) is None
                    or not isinstance(error, dict) or set(error) != {"code", "message"}
                    or type(error["code"]) is not int or not -(2 ** 31) <= error["code"] < 2 ** 31
                    or not isinstance(error["message"], str)
                    or len(error["message"].encode("utf-8")) > guardrail.MAX_SCAN_BYTES):
                raise ValueError("Invalid error envelope")
        except (ValueError, TypeError, UnicodeError, OverflowError):
            summary.update(denied=True, reasons=["InvalidEnvelope"])
            return summary
        summary["applied"] = guardrail.enabled()
        decision = guardrail.apply(error["message"], source="OUTPUT", context=context)
        if decision["action"] != "NONE":
            # Changing an error's text can also change its meaning. Intervened
            # errors use the existing static refusal instead of partial output.
            summary.update(denied=True, reasons=decision["reasons"])
        return summary
    if not guardrail.enabled():
        return summary
    try:
        kind = guardrail.validate_response(response_body, method)
    except (ValueError, TypeError, UnicodeError, OverflowError):
        summary.update(denied=True, reasons=["InvalidEnvelope"])
        return summary
    if kind != "content":
        return summary
    result = response_body.get("result")
    if not isinstance(result, dict):
        if "error" in response_body:
            summary.update(denied=True, reasons=["UpstreamError"])
        return summary
    if "structuredContent" in result:
        summary.update(denied=True, reasons=["UnsupportedContent"])
        return summary
    content = result.get("content")
    if "content" not in result:
        return summary
    summary["applied"] = True
    if (not isinstance(content, list) or len(content) > guardrail.MAX_CONTENT_ITEMS
            or set(result) - {"content", "isError"}):
        summary.update(denied=True, reasons=["ContentLimit"])
        return summary
    total = 0
    for item in content:
        if (not isinstance(item, dict) or item.get("type") != "text"
                or not isinstance(item.get("text"), str)
                or set(item) - {"type", "text"}):
            # Managed text screening cannot certify images/resources/streamed
            # chunks. Refuse the whole result rather than forwarding a blind spot.
            summary.update(denied=True, reasons=["UnsupportedContent"])
            return summary
        total += len(item["text"].encode("utf-8"))
    if total > guardrail.MAX_SCAN_BYTES:
        summary.update(denied=True, reasons=["ContentLimit"])
        return summary
    if len(content) > 1:
        # Catch PII/policy content split between adjacent items. An anonymized
        # combined string cannot be mapped safely back into the original items.
        boundary = guardrail.apply("".join(item["text"] for item in content),
                                   source="OUTPUT", context=context)
        if boundary["action"] != "NONE":
            summary.update(denied=True, reasons=["MultipartIntervention"])
            return summary
    replacements = []
    for item in content:
        gr = guardrail.apply(item["text"], source="OUTPUT", context=context)
        if gr["action"] not in ("NONE", "ANONYMIZED"):
            summary.update(denied=True, reasons=gr["reasons"])
            return summary
        replacements.append(gr["outputText"])
        if gr["action"] == "ANONYMIZED":
            summary["intervened"] += 1
    # Commit only after every item has a valid decision.
    for item, replacement in zip(content, replacements):
        item["text"] = replacement
    return summary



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


def handler(event, context):
    """RESPONSE interceptor entry point."""
    notification_ack = _notification_ack(event)
    if notification_ack is not None:
        return notification_ack
    client_response_ack = _client_response_ack(event)
    if client_response_ack is not None:
        return client_response_ack
    mcp_data = event.get("mcp", {}) if isinstance(event, dict) else {}
    gateway_request = mcp_data.get("gatewayRequest", {}) or {}
    gateway_response = mcp_data.get("gatewayResponse", {}) or {}

    request_body = gateway_request.get("body", {})
    response_body = deepcopy(gateway_response.get("body", {}) or {})
    response_status = gateway_response.get("statusCode", 200)

    # --- MANAGED GUARDRAIL (Bedrock) — anonymize/block first, so the local regex
    #     redaction below is a defense-in-depth backstop for anything it misses. ---
    # Match the request interceptor's dictionary/JSON-string body handling without
    # mutating the event or trusting malformed request metadata.
    try:
        if isinstance(request_body, str):
            request_body = json.loads(request_body)
        if not isinstance(request_body, dict):
            raise ValueError("Invalid request body")
        request_params = request_body.get("params", {})
        if not isinstance(request_params, dict):
            raise ValueError("Invalid request parameters")
    except (ValueError, TypeError, RecursionError):
        tool_name = "unknown"
        guardrail_summary = {
            "applied": False, "intervened": 0, "reasons": ["InvalidRequest"], "denied": True,
        }
    else:
        tool_name = request_params.get("name", "unknown")
        guardrail_summary = _guardrail_content(response_body, context, request_body.get("method", ""))
    if guardrail_summary["denied"]:
        response_body = {
            "jsonrpc": "2.0", "id": guardrail.safe_id(response_body.get("id")) if isinstance(response_body, dict) else None,
            "error": {"code": -32603, "message": "Response withheld by guardrail screening."},
        }
        response_status = 200

    # --- PII REDACTION (before truncation, so redaction labels survive) ---
    redaction_counts = _redact_content(response_body)

    # --- TRUNCATION ---
    truncated = _truncate_content(response_body)

    # --- AUDIT LOG ---
    logger.info(
        json.dumps(
            {
                "event": "response_audit",
                "tool": tool_name,
                "status_code": response_status,
                "response_size": len(json.dumps(response_body, default=str)),
                "pii_redacted": redaction_counts,
                "truncated": truncated,
                "guardrail": guardrail_summary,
            }
        )
    )

    # --- RETURN MODIFIED RESPONSE ---
    return {
        "interceptorOutputVersion": OUTPUT_VERSION,
        "mcp": {
            "transformedGatewayResponse": {
                "statusCode": response_status,
                "body": response_body,
            }
        },
    }
