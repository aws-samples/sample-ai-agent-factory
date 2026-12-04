"""Shared request inventory for admission and approval of deployed integrations."""

from __future__ import annotations

import hashlib
import json
import re
from typing import Any


def configuration_digest(config: dict[str, Any]) -> str:
    return hashlib.sha256(
        json.dumps(config, sort_keys=True, separators=(",", ":"), default=str).encode("utf-8")
    ).hexdigest()


def gateway_targets(config: dict[str, Any] | None) -> list[dict[str, Any]]:
    if not config:
        return []
    supplied = [(key, config[key]) for key in ("targets", "target_config", "targetConfig") if key in config]
    if not supplied:
        return []
    normalized = []
    for key, value in supplied:
        targets = [value] if isinstance(value, dict) else value
        if not isinstance(targets, list) or any(not isinstance(target, dict) for target in targets):
            raise ValueError("Gateway targets must be a list of target configurations")
        normalized.append((key, value, targets))
    # The modal mirrors the first target into a legacy dict. Lists describe the
    # complete inventory; a dict mirror must match the primary target exactly.
    canonical = next((entry for entry in normalized if entry[0] == "targets"), None)
    if canonical is None:
        canonical = next((entry for entry in normalized if isinstance(entry[1], list)), normalized[0])
    targets = canonical[2]
    for _, value, candidate in normalized:
        if candidate == targets:
            continue
        if isinstance(value, dict) and targets and value == targets[0]:
            continue
        raise ValueError("Gateway target aliases disagree")
    return targets


def external_mcp_endpoint(selection: dict[str, Any]) -> str:
    """Pure resolution of exactly the endpoint the Gateway catalog path uses."""
    from app.services.mcp_catalog import get_mcp_server

    server_id = selection.get("server_id") or selection.get("serverId")
    if server_id:
        entry = get_mcp_server(str(server_id))
        if not entry:
            raise ValueError(f"Unknown MCP server id: {server_id}")
        endpoint = str(entry.get("endpoint") or "")
    else:
        endpoint = str(
            selection.get("endpoint")
            or selection.get("url")
            or selection.get("server_url")
            or selection.get("serverUrl")
            or ""
        )
    variables = selection.get("endpoint_vars") or selection.get("endpointVars") or {}
    if not isinstance(variables, dict):
        raise ValueError("MCP endpoint variables must be an object")
    for key in re.findall(r"\{([a-zA-Z0-9_]+)\}", endpoint):
        value = str(variables.get(key) or "").strip()
        if not value:
            raise ValueError("External MCP endpoint has unresolved variables")
        if "://" in value or "/" in value or any(char.isspace() for char in value):
            raise ValueError("MCP endpoint variables must be host or segment tokens")
        endpoint = endpoint.replace("{" + key + "}", value)
    if not endpoint or re.search(r"\{[^{}]+\}", endpoint):
        raise ValueError("External MCP endpoint is missing or has unresolved variables")
    return endpoint


def deployment_integration_identifiers(request) -> list[str]:
    identifiers: list[str] = []
    for server in request.external_mcp_servers or []:
        if not isinstance(server, dict):
            raise ValueError("External MCP selections must be objects")
        # Catalog names do not authorize endpoint template variables.
        identifiers.append(external_mcp_endpoint(server))
    for target in gateway_targets(request.gateway_config):
        if (target.get("type") or target.get("target_type")) in {"mcp", "mcp_server"}:
            identifiers.append(external_mcp_endpoint(target))
    mcp = request.mcp_server_config or {}
    for key in ("endpoint", "url", "name", "server_url", "serverUrl"):
        if mcp.get(key):
            identifiers.append(str(mcp[key]))
    a2a = request.a2a_config or {}
    identifiers.extend(str(value) for value in a2a.get("peer_allowlist") or a2a.get("peerAllowlist") or [])
    return list(dict.fromkeys(identifiers))


def declared_integration_endpoints(document: Any) -> set[str]:
    """Read structured connection fields, never descriptions/tool metadata."""
    endpoints: set[str] = set()
    endpoint_keys = {
        "url",
        "uri",
        "endpoint",
        "endpointurl",
        "serverurl",
        "serverendpoint",
        "baseurl",
        "mcpserverendpoint",
    }
    containers = {
        "descriptors",
        "mcpserver",
        "a2aagentcard",
        "custom",
        "data",
        "optionalvalue",
        "remotes",
        "mcpinfo",
        "mcpparams",
        "connectionparams",
        "params",
        "connection",
    }

    def walk(value):
        if isinstance(value, str):
            try:
                decoded = json.loads(value)
            except (ValueError, TypeError):
                return
            if isinstance(decoded, (dict, list)):
                walk(decoded)
        elif isinstance(value, list):
            for child in value:
                walk(child)
        elif isinstance(value, dict):
            for key, child in value.items():
                normalized = re.sub(r"[^a-z0-9]", "", str(key).lower())
                if normalized in endpoint_keys and isinstance(child, str):
                    endpoints.add(child)
                elif normalized in containers:
                    walk(child)

    walk(document)
    return endpoints
