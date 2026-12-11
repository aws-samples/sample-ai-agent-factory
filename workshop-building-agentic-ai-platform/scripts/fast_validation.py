"""Positive FAST evidence: match successful Gateway results to requested tools."""

import json
import math
import re


def _events(payload):
    if not isinstance(payload, str) or len(payload.encode()) > 8 * 1024 * 1024:
        raise ValueError("Invalid or oversized runtime stream")
    for line in payload.splitlines():
        line = line.strip()
        if line.startswith("data:"):
            line = line[5:].strip()
        if not line or line == "[DONE]" or line.startswith(("event:", "id:", ":")):
            continue
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(event, dict):
            yield event


def _flight_rows(value, depth=0):
    if depth > 6:
        return []
    if isinstance(value, str):
        try:
            return _flight_rows(json.loads(value), depth + 1)
        except (ValueError, TypeError):
            return []
    if isinstance(value, list):
        return [row for child in value for row in _flight_rows(child, depth + 1)]
    if not isinstance(value, dict) or value.get("isError") or value.get("status") == "error":
        return []
    if all(key in value for key in ("flight_id", "origin", "destination", "departure_time", "price")):
        return [value]
    return [row for key in ("flights", "result", "structuredContent", "content", "text")
            if key in value for row in _flight_rows(value[key], depth + 1)]


def successful_gateway_flights(payload, *, origin="SFO", destination="TYO", date="2026-09-15"):
    """Reject a named request, failed result, unrelated tool, or model prose."""
    events = list(_events(payload))
    requested = {}
    for event in events:
        tool = event.get("current_tool_use") or {}
        if not isinstance(tool, dict):
            continue
        name, tool_id = tool.get("name"), tool.get("toolUseId")
        if isinstance(name, str) and isinstance(tool_id, str) and tool_id:
            if re.fullmatch(r"(?:gw|gateway)_tg-[A-Za-z0-9_-]*search_flights", name):
                requested[tool_id] = name
    matched = {}
    for event in events:
        message = event.get("message") or {}
        if not isinstance(message, dict) or message.get("role") != "user":
            continue
        content = message.get("content") or []
        if not isinstance(content, list):
            continue
        for item in content:
            if not isinstance(item, dict):
                continue
            result = item.get("toolResult") or {}
            if not isinstance(result, dict):
                continue
            tool_id = result.get("toolUseId")
            if not isinstance(tool_id, str) or tool_id not in requested or result.get("status") != "success":
                continue
            for row in _flight_rows(result.get("content")):
                if (row["origin"] == origin and row["destination"] == destination
                        and isinstance(row["flight_id"], str) and row["flight_id"]
                        and isinstance(row["departure_time"], str)
                        and row["departure_time"].startswith(date)
                        and isinstance(row["price"], (int, float)) and not isinstance(row["price"], bool)
                        and math.isfinite(row["price"]) and row["price"] > 0):
                    matched[row["flight_id"]] = row
    if not matched:
        raise AssertionError("No successful Gateway flight data matched the requested synthetic fixture")
    return list(matched.values())
