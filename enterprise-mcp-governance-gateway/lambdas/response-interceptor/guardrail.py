# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0

"""Strict, bounded Bedrock Guardrails decisions for Gateway interceptors.

An empty GUARDRAIL_ID explicitly disables managed screening. When configured,
only a validated NONE permits original content; errors never carry that content.
Keep this file identical in the request and response Lambda asset directories.
"""
from __future__ import annotations

import os
import json
import math
import logging
import re
import time
try:
    import boto3
    from botocore.config import Config
except ImportError:  # A configured guardrail must still fail closed.
    boto3 = None
    Config = None

GUARDRAIL_ID = os.environ.get("GUARDRAIL_ID", "").strip()
GUARDRAIL_VERSION = os.environ.get("GUARDRAIL_VERSION", "DRAFT")
MAX_SCAN_BYTES = 10_000
MAX_CONTENT_ITEMS = 8
MIN_REMAINING_MS = 4_000
_client = None
logger = logging.getLogger(__name__)


def enabled() -> bool:
    return bool(GUARDRAIL_ID)


def _runtime():
    global _client
    if boto3 is None or Config is None:
        raise RuntimeError("Guardrail SDK unavailable")
    if _client is None:
        _client = boto3.client(
            "bedrock-runtime", region_name=os.environ.get("AWS_REGION"),
            config=Config(connect_timeout=1, read_timeout=2,
                          retries={"total_max_attempts": 1}),
        )
    return _client


def _error(reason):
    return {"action": "ERROR", "outputText": None, "reasons": [reason]}


def _record_failure(reason, source, context, elapsed_ms, service_code=""):
    """Failure-only EMF, scoped to the Lambda; no input/output/exception text."""
    request_id = getattr(context, "aws_request_id", "") if context is not None else ""
    request_id = request_id if isinstance(request_id, str) and re.fullmatch(r"[a-zA-Z0-9-]{1,64}", request_id) else ""
    service_code = service_code if isinstance(service_code, str) and re.fullmatch(r"[a-zA-Z0-9_.-]{1,64}", service_code) else ""
    logger.error(json.dumps({
        "_aws": {"Timestamp": int(time.time() * 1000),
                 "CloudWatchMetrics": [{"Namespace": "AgentCoreGateway",
                                        "Dimensions": [["FunctionName"]],
                                        "Metrics": [{"Name": "GuardrailFailure", "Unit": "Count"}]}]},
        "FunctionName": os.environ.get("AWS_LAMBDA_FUNCTION_NAME", "local"),
        "GuardrailFailure": 1, "event": "managed_guardrail_unavailable",
        "where": source, "correlationId": request_id, "errorClass": reason,
        "serviceErrorCode": service_code, "durationMs": elapsed_ms,
    }))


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


def _decision(resp, text):
    if not isinstance(resp, dict) or resp.get("action") not in (
        "NONE", "GUARDRAIL_INTERVENED"
    ):
        return _error("InvalidDecision")
    try:
        assessments = resp.get("assessments", [])
        if not isinstance(assessments, list):
            raise ValueError("Malformed assessments")
        actions = _assessment_actions(assessments)
        outputs = resp.get("outputs", [])
        if not isinstance(outputs, list) or any(
            not isinstance(item, dict) or not isinstance(item.get("text"), str)
            for item in outputs
        ):
            raise ValueError("Malformed outputs")
        if resp["action"] == "NONE":
            if any(action != "NONE" for action in actions):
                raise ValueError("Contradictory decision")
            return {"action": "NONE", "outputText": text, "reasons": []}
        # An intervention without proven anonymization is a block. Never use
        # the service's block message, which could include original content.
        if "BLOCKED" in actions or "ANONYMIZED" not in actions:
            return {"action": "BLOCKED", "outputText": None, "reasons": ["Policy"]}
        if len(outputs) != 1 or not outputs[0]["text"].strip():
            raise ValueError("Missing mapped anonymization")
        masked = outputs[0]["text"]
        if masked == text or len(masked.encode("utf-8")) > MAX_SCAN_BYTES:
            raise ValueError("Invalid anonymization")
        return {"action": "ANONYMIZED", "outputText": masked, "reasons": ["Anonymized"]}
    except (TypeError, ValueError, UnicodeError):
        return _error("InvalidDecision")


def apply(text: str, source: str, context=None) -> dict:
    """Screen one complete text item; return a static failure on uncertainty."""
    if not enabled():
        return {"action": "NONE", "outputText": text, "reasons": []}
    started = time.perf_counter()
    def failure(reason, service_code=""):
        _record_failure(reason, source, context, round((time.perf_counter() - started) * 1000), service_code)
        return _error(reason)
    if not isinstance(text, str) or source not in ("INPUT", "OUTPUT"):
        return failure("InvalidInput")
    try:
        if len(text.encode("utf-8")) > MAX_SCAN_BYTES:
            return failure("ScanLimit")
        if context is not None and context.get_remaining_time_in_millis() < MIN_REMAINING_MS:
            return failure("TimeBudget")
        if boto3 is None or Config is None:
            return failure("SDKUnavailable")
        if not text:
            return {"action": "NONE", "outputText": text, "reasons": []}
        resp = _runtime().apply_guardrail(
            guardrailIdentifier=GUARDRAIL_ID, guardrailVersion=GUARDRAIL_VERSION,
            source=source, content=[{"text": {"text": text}}],
        )
        decision = _decision(resp, text)
        if decision["action"] == "ERROR":
            return failure(decision["reasons"][0])
        return decision
    except Exception as exc:
        # Class only: exception messages can echo caller or tool content.
        details = getattr(exc, "response", {})
        service_code = details.get("Error", {}).get("Code", "") if isinstance(details, dict) else ""
        return failure(type(exc).__name__, service_code)
