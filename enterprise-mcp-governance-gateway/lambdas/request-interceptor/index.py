# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0

"""AgentCore Gateway REQUEST Interceptor.

Runs BEFORE a request reaches the target tool. Responsibilities:
  1. Emit a structured JSON audit record to stdout (CloudWatch Logs).
  2. Block SQL-injection / destructive SQL patterns in any tool argument.
  3. Block sensitive tools outside business hours (09:00-17:00 UTC).
  4. Pass everything else through unchanged.

I/O schema (per AgentCore Gateway interceptor contract):

  Input:
    {
      "interceptorInputVersion": "1.0",
      "mcp": {
        "gatewayRequest": {
          "headers": { "Authorization": "Bearer ...", "Mcp-Session-Id": "..." },
          "body": {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": { "name": "Target___tool", "arguments": {...} }
          }
        }
      }
    }

  Output (pass-through):
    {
      "interceptorOutputVersion": "1.0",
      "mcp": { "transformedGatewayRequest": { "body": {...} } }
    }

  Output (block / short-circuit):
    {
      "interceptorOutputVersion": "1.0",
      "mcp": {
        "transformedGatewayResponse": {
          "statusCode": 200,
          "body": { "jsonrpc": "2.0", "id": <id>, "error": {...} }
        }
      }
    }
"""
import base64
import binascii
import json
import logging
import math
import os
import re
from datetime import datetime, timezone

import guardrail  # Bedrock Guardrails helper (no-op unless GUARDRAIL_ID is set)

logger = logging.getLogger()
logger.setLevel(os.environ.get("LOG_LEVEL", "INFO"))

INPUT_VERSION = "1.0"
OUTPUT_VERSION = "1.0"
ENTERPRISE_TOKEN_HEADER = "X-Enterprise-Access-Token"

# JSON-RPC error code for an invalid request that the gateway rejects.
JSONRPC_INVALID_REQUEST = -32600

# Destructive / injection SQL patterns. Matches statement separators followed by
# dangerous verbs, classic tautologies, and inline comment terminators.
DANGEROUS_SQL = re.compile(
    r"(\b(DROP\s+TABLE|DROP\s+DATABASE|DELETE\s+FROM|TRUNCATE(\s+TABLE)?|"
    r"ALTER\s+TABLE|GRANT|REVOKE|INSERT\s+INTO|UPDATE\s+\w+\s+SET|EXEC(UTE)?|"
    r"UNION\s+(ALL\s+)?SELECT)\b"
    r"|--|;\s*\w"
    r"|\bOR\s+['\"]?\d+['\"]?\s*=\s*['\"]?\d+"
    r"|\bUNION\b)",
    re.IGNORECASE,
)

# String argument keys that may contain a raw SQL statement.
SQL_ARG_KEYS = ("query", "where", "sql", "statement", "filter")

# Tools that may only be invoked during business hours (UTC).
SENSITIVE_TOOLS = frozenset(
    {"DatabaseAPI___query_audit_logs", "DatabaseAPI___export_pii_report"}
)
BUSINESS_HOUR_START = int(os.environ.get("BUSINESS_HOUR_START", "9"))
BUSINESS_HOUR_END = int(os.environ.get("BUSINESS_HOUR_END", "17"))


def _decode_jwt_segment(segment: str) -> dict:
    """Base64url-decode a JWT segment into a dict, tolerating missing padding."""
    padded = segment + "=" * (-len(segment) % 4)
    raw = base64.urlsafe_b64decode(padded.encode("ascii"))
    return json.loads(raw)


def extract_user_from_jwt(headers: dict) -> str:
    """Best-effort user identity from the Authorization Bearer JWT.

    The signature is NOT verified here -- the gateway already validated the JWT
    before invoking this interceptor. This is purely for audit attribution.
    """
    auth = headers.get("Authorization") or headers.get("authorization") or ""
    if not auth.startswith("Bearer "):
        return "unknown"
    try:
        token = auth.split(" ", 1)[1]
        parts = token.split(".")
        if len(parts) < 2:
            return "unknown"
        claims = _decode_jwt_segment(parts[1])
    except (ValueError, binascii.Error, json.JSONDecodeError, UnicodeDecodeError):
        return "unknown"
    return (
        claims.get("sub")
        or claims.get("email")
        or claims.get("username")
        or claims.get("client_id")
        or "unknown"
    )


def _iter_string_args(arguments: dict):
    """Yield (key, value) pairs for string arguments worth scanning for SQL."""
    if not isinstance(arguments, dict):
        return
    for key, value in arguments.items():
        if isinstance(value, str):
            yield key, value


def _find_dangerous_sql(arguments: dict):
    """Return (key, value) of the first argument containing a dangerous pattern."""
    for key, value in _iter_string_args(arguments):
        if key.lower() in SQL_ARG_KEYS and DANGEROUS_SQL.search(value):
            return key, value
    return None


def _scan_arguments(arguments):
    """Serialize all nested JSON arguments without silently skipping a tail."""
    if not isinstance(arguments, dict):
        raise ValueError("Invalid arguments")
    remaining = 2048

    def check(value, depth=0):
        nonlocal remaining
        remaining -= 1
        if remaining < 0 or depth > 16:
            raise ValueError("Argument limit")
        if isinstance(value, dict):
            for key, child in value.items():
                if not isinstance(key, str):
                    raise ValueError("Invalid key")
                check(key, depth + 1)
                check(child, depth + 1)
        elif isinstance(value, list):
            for child in value:
                check(child, depth + 1)
        elif value is not None and not isinstance(value, (str, bool, int, float)):
            raise ValueError("Invalid value")
    check(arguments)
    text = json.dumps(arguments, ensure_ascii=False, allow_nan=False,
                      separators=(",", ":"))
    if len(text.encode("utf-8")) > guardrail.MAX_SCAN_BYTES:
        raise ValueError("Argument limit")
    return text


def _compatible_max_rows(value):
    """Preserve numeric value; never round an unsafe integer or relax the limit."""
    if type(value) not in (int, float):
        raise ValueError("Invalid maxRows value.")
    if type(value) is float and not math.isfinite(value):
        raise ValueError("Invalid maxRows value.")
    # Match the existing Cedar forbid using the original value before conversion.
    if value > 1000:
        raise ValueError("Request exceeds maximum row limit.")
    # Binary64 exactly represents every integer in this conservative interval.
    # Larger negative integers remain unchanged, never rounded or clamped.
    if type(value) is int and -(2 ** 53 - 1) <= value <= 2 ** 53 - 1:
        converted = float(value)
        if not math.isfinite(converted) or int(converted) != value:
            raise ValueError("Invalid maxRows value.")
        return converted
    return value


def _block(request_id, message: str) -> dict:
    """Build a short-circuit JSON-RPC error response."""
    return {
        "interceptorOutputVersion": OUTPUT_VERSION,
        "mcp": {
            "transformedGatewayResponse": {
                "statusCode": 200,
                "body": {
                    "jsonrpc": "2.0",
                    "id": request_id,
                    "error": {
                        "code": JSONRPC_INVALID_REQUEST,
                        "message": message,
                    },
                },
            }
        },
    }


def _passthrough(body: dict, enterprise_authorization: str = "") -> dict:
    """Forward the body and overwrite the connector's enterprise JWT header.

    The Gateway has already authenticated Authorization. Copy that exact token,
    never a caller-provided custom identity header; leave Authorization itself
    to the target's per-user provider OAuth credential configuration.
    """
    transformed = {"body": body}
    if enterprise_authorization:
        transformed["headers"] = {ENTERPRISE_TOKEN_HEADER: enterprise_authorization}
    return {
        "interceptorOutputVersion": OUTPUT_VERSION,
        "mcp": {"transformedGatewayRequest": transformed},
    }


def handler(event, context):
    """REQUEST interceptor entry point."""
    mcp_data = event.get("mcp", {}) if isinstance(event, dict) else None
    if not isinstance(mcp_data, dict):
        return _block(None, "Invalid request envelope.")
    gateway_request = mcp_data.get("gatewayRequest", {})
    if not isinstance(gateway_request, dict):
        return _block(None, "Invalid request envelope.")
    headers = gateway_request.get("headers", {})
    body = gateway_request.get("body", {})
    if isinstance(body, str):
        try:
            body = json.loads(body)
        except (ValueError, TypeError):
            return _block(None, "Invalid request body.")
    if not isinstance(body, dict) or not isinstance(headers, dict):
        return _block(None, "Invalid request envelope.")
    method = body.get("method", "")
    params = body.get("params", {})
    request_id = guardrail.safe_id(body.get("id"))
    if not isinstance(params, dict):
        return _block(request_id, "Invalid request parameters.")
    tool_name = params.get("name", "unknown")
    tool_args = params.get("arguments", {})
    if method == "tools/call" and (not isinstance(tool_args, dict) or not isinstance(tool_name, str)):
        return _block(request_id, "Invalid tool arguments.")

    user_id = extract_user_from_jwt(headers)

    # --- AUDIT LOG ---
    # PII-safe by construction: we log only METADATA — the caller, the method, the tool,
    # the argument KEY NAMES (`arguments_keys`, never the values) and the session id.
    # Argument VALUES are deliberately excluded because they can carry customer data
    # (queries, page content, PII). Do not add `tool_args` itself to this record.
    logger.info(
        json.dumps(
            {
                "event": "request_audit",
                "timestamp": datetime.now(timezone.utc).isoformat(),
                "user": user_id,
                "method": method,
                "tool": tool_name,
                "arguments_keys": sorted(tool_args.keys())
                if isinstance(tool_args, dict)
                else [],
                "session_id": headers.get("Mcp-Session-Id")
                or headers.get("mcp-session-id")
                or "none",
            }
        )
    )

    # Only enforce guardrails on actual tool invocations.
    if method == "tools/call":
        # --- SQL injection / destructive SQL detection ---
        hit = _find_dangerous_sql(tool_args)
        if hit is not None:
            arg_key, arg_val = hit
            # Log WHICH argument tripped the rule, not its content: a blocked payload can
            # still contain customer data (e.g. a legitimate query with PII plus an
            # injected clause). Length is safe and useful for triage; the value is not.
            logger.warning(
                json.dumps(
                    {
                        "event": "request_blocked",
                        "reason": "dangerous_sql_pattern",
                        "user": user_id,
                        "tool": tool_name,
                        "argument": arg_key,
                        "value_length": len(arg_val) if isinstance(arg_val, str) else None,
                    }
                )
            )
            return _block(
                request_id,
                f"Request blocked: dangerous SQL pattern detected in tool "
                f"'{tool_name}' (argument '{arg_key}').",
            )

        # --- BUSINESS HOURS CHECK ---
        if tool_name in SENSITIVE_TOOLS:
            current_hour = datetime.now(timezone.utc).hour
            if current_hour < BUSINESS_HOUR_START or current_hour >= BUSINESS_HOUR_END:
                logger.warning(
                    json.dumps(
                        {
                            "event": "request_blocked",
                            "reason": "outside_business_hours",
                            "user": user_id,
                            "tool": tool_name,
                            "current_hour_utc": current_hour,
                        }
                    )
                )
                return _block(
                    request_id,
                    f"Tool '{tool_name}' is only available during business hours "
                    f"({BUSINESS_HOUR_START:02d}:00-{BUSINESS_HOUR_END:02d}:00 UTC).",
                )

        # Normalize only this registered numeric field before full managed scanning.
        if tool_name == "DatabaseAPI___execute_query" and "maxRows" in tool_args:
            try:
                normalized = _compatible_max_rows(tool_args["maxRows"])
            except ValueError as error:
                return _block(request_id, str(error))
            if type(normalized) is not type(tool_args["maxRows"]):
                tool_args = {**tool_args, "maxRows": normalized}
                params = {**params, "arguments": tool_args}
                body = {**body, "params": params}

        # --- BEDROCK GUARDRAILS (managed) ---
        # Screen the complete nested JSON representation. An input intervention
        # cannot be safely mapped back into individual tool arguments; refuse it.
        if guardrail.enabled():
            try:
                scan_text = _scan_arguments(tool_args)
            except (ValueError, TypeError, UnicodeError, RecursionError):
                return _block(request_id, "Request cannot be screened safely.")
            gr = guardrail.apply(scan_text, source="INPUT", context=context)
            if gr["action"] != "NONE":
                logger.warning(json.dumps({
                    "event": "guardrail_denied", "where": "request",
                    "decision": gr["action"], "reasons": gr["reasons"],
                }))
                return _block(request_id, "Request denied by guardrail policy."
                              if gr["action"] in ("BLOCKED", "ANONYMIZED")
                              else "Guardrail screening unavailable.")

    # --- PASS THROUGH ---
    if not isinstance(tool_name, str) or not tool_name.startswith("Atlassian___"):
        return _passthrough(body)
    auth_values = [
        value for key, value in headers.items()
        if isinstance(key, str) and key.lower() == "authorization"
    ]
    if len(auth_values) != 1 or not isinstance(auth_values[0], str):
        return _block(request_id, "Enterprise authorization header missing or ambiguous.")
    return _passthrough(body, auth_values[0])
