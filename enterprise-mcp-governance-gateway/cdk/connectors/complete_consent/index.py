# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0
"""HTTP JWT-authorized, caller-bound confidential OAuth completion."""
import base64
import json
import re

import boto3


def _response(status, message):
    return {"statusCode": status, "headers": {"Content-Type": "application/json"},
            "body": json.dumps({"message": message})}


def handler(event, _context):
    # API Gateway validates issuer, signature, client, expiry, and access scope.
    # A body-supplied subject or an unverified JWT payload is never authoritative.
    claims = (((event.get("requestContext") or {}).get("authorizer") or {}).get("jwt") or {}).get("claims") or {}
    sub = claims.get("sub")
    if not isinstance(sub, str) or not sub or claims.get("token_use") != "access":
        return _response(401, "Authentication required")
    headers = {str(k).lower(): v for k, v in (event.get("headers") or {}).items()}
    authorization = headers.get("authorization", "")
    if not isinstance(authorization, str) or not authorization.startswith("Bearer "):
        return _response(401, "Authentication required")
    token = authorization[7:]
    if not token or len(token) > 8192:
        return _response(401, "Authentication required")
    try:
        user = boto3.client("cognito-idp").get_user(AccessToken=token)
        verified_sub = next((a["Value"] for a in user["UserAttributes"] if a["Name"] == "sub"), None)
    except Exception:
        return _response(401, "Authentication required")
    if verified_sub != sub:
        return _response(403, "Caller token does not match authenticated user")
    try:
        raw = event.get("body") or ""
        if event.get("isBase64Encoded"):
            raw = base64.b64decode(raw, validate=True).decode()
        if len(raw) > 4096:
            raise ValueError
        body = json.loads(raw)
        if not isinstance(body, dict) or set(body) != {"sessionUri"}:
            raise ValueError
        session = body["sessionUri"]
        if not isinstance(session, str) or not re.fullmatch(r"[A-Za-z0-9._~:/?%=&+-]{1,2048}", session):
            raise ValueError
    except (ValueError, TypeError, UnicodeError):
        return _response(400, "Invalid consent session")
    try:
        # AgentCore binds sessionUri to the exact userToken that initiated its
        # OAuth session. Forward the service-validated authenticated token, never
        # a caller-selected userId/token, so another subject's session cannot bind.
        boto3.client("bedrock-agentcore").complete_resource_token_auth(
            sessionUri=session, userIdentifier={"userToken": token},
        )
    except Exception:
        # Provider errors may contain OAuth material: do not log/return/chaining it.
        return _response(403, "Consent session could not be completed")
    return _response(200, "Authorization completed")
