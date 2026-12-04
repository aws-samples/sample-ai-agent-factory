# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0
"""Disable shared local passwords before admitting the public consent client."""
import hashlib
import json
import secrets

import boto3
from botocore.exceptions import ClientError


def individual_password(sm, pool, username):
    """Only a server-owned record establishes an individual credential."""
    digest = hashlib.sha256(f"{pool}\0{username}".encode()).hexdigest()
    try:
        value = json.loads(sm.get_secret_value(
            SecretId=f"enterprise-mcp-gateway/users/{digest}"
        )["SecretString"])
    except ClientError as error:
        if error.response["Error"]["Code"] == "ResourceNotFoundException":
            return None
        # Missing permission or an unavailable service must fail deployment.
        raise
    except (ValueError, KeyError, TypeError):
        return None
    if not isinstance(value, dict):
        return None
    if value.get("pool") != pool or value.get("username") != username or value.get("version") != "individual-v1":
        return None
    password = value.get("password")
    return password if isinstance(password, str) and password else None


def on_event(event, _context):
    pool = event["ResourceProperties"]["UserPoolId"]
    if event["RequestType"] == "Delete":
        return {"PhysicalResourceId": f"individual-credentials-{pool}"}
    client = boto3.client("cognito-idp")
    sm = boto3.client("secretsmanager")
    for page in client.get_paginator("list_users").paginate(UserPoolId=pool):
        for user in page["Users"]:
            status = user.get("UserStatus")
            if status not in ("CONFIRMED", "FORCE_CHANGE_PASSWORD"):
                continue
            # A mutable user attribute is never migration authority: an old
            # public client might have allowed the user to set that attribute.
            # Restore the exact server-owned password even when a marker exists.
            # With no valid record, use an independent unknown temporary value.
            # FORCE_CHANGE_PASSWORD can also hold an old shared temporary
            # credential. Replace it rather than trusting the challenge status.
            # A retry may replace an unknown temporary password again safely.
            password = individual_password(sm, pool, user["Username"])
            client.admin_set_user_password(
                UserPoolId=pool, Username=user["Username"],
                Password=password or ("Aa1!" + secrets.token_urlsafe(32)),
                Permanent=password is not None,
            )
            client.admin_user_global_sign_out(UserPoolId=pool, Username=user["Username"])
    return {"PhysicalResourceId": f"individual-credentials-{pool}"}
