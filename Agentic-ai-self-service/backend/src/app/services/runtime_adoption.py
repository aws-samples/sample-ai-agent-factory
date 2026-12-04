"""Live resource-owner authorization for adopting and using imported runtimes."""

import re

from fastapi import HTTPException

from app.services.resource_ownership import OWNER_SUB_HASH_TAG_KEY, owner_sub_hash, tag_map


def verify_runtime_adoption(control_client, runtime_arn: str, owner_sub: str, *, described=None) -> str:
    try:
        match = re.fullmatch(r"arn:aws:bedrock-agentcore:([a-z0-9-]+):(\d{12}):runtime/([A-Za-z0-9_-]+)", runtime_arn)
        if not owner_sub or not match:
            raise ValueError("Missing runtime owner or canonical ARN")
        runtime = described or control_client.get_agent_runtime(agentRuntimeId=match.group(3))
        if runtime.get("agentRuntimeArn") != runtime_arn:
            raise ValueError("Runtime ARN mismatch")
        tags = tag_map(control_client.list_tags_for_resource(resourceArn=runtime_arn).get("tags"))
        expected = owner_sub_hash(owner_sub)
        if tags.get(OWNER_SUB_HASH_TAG_KEY) != expected:
            raise ValueError("Runtime owner has not authorized adoption")
        return expected
    except Exception as exc:  # noqa: BLE001 — unreadable ownership fails closed
        raise HTTPException(status_code=404, detail="Runtime not found or not authorized for import") from exc


def require_imported_runtime_authorization(deployment: dict, runtime_arn: str, session, region: str) -> None:
    imported = deployment.get("imported") or str(deployment.get("workflow_id") or "").startswith("imported-")
    if not imported:
        return
    owner_sub = str(deployment.get("user_id") or "")
    try:
        control = session.client("bedrock-agentcore-control", region_name=region)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=404, detail="Runtime not found or not authorized for import") from exc
    verified = verify_runtime_adoption(control, runtime_arn, owner_sub)
    recorded = deployment.get("import_authorization_owner_hash")
    if recorded and recorded != verified:
        raise HTTPException(status_code=404, detail="Runtime not found or not authorized for import")
