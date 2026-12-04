#!/usr/bin/env python3
# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0
"""Individual Cognito credentials; no shared password or secret CLI arguments."""
import argparse
import hashlib
import json
import os
import secrets
import sys

import boto3
from botocore.exceptions import ClientError

VERSION = "individual-v1"


def credential_name(pool, username):
    digest = hashlib.sha256(f"{pool}\0{username}".encode()).hexdigest()
    return f"enterprise-mcp-gateway/users/{digest}"


def _not_found(error):
    return error.response["Error"]["Code"] in ("ResourceNotFoundException", "UserNotFoundException")


def credential(sm, pool, username, create=True):
    name = credential_name(pool, username)
    try:
        value = json.loads(sm.get_secret_value(SecretId=name)["SecretString"])
    except ClientError as error:
        if not _not_found(error) or not create:
            raise
        value = {"pool": pool, "username": username, "version": VERSION,
                 "password": "Aa1!" + secrets.token_urlsafe(32)}
        try:
            sm.create_secret(
                Name=name, SecretString=json.dumps(value),
                Tags=[{"Key": "UserPoolId", "Value": pool},
                      {"Key": "UsernameHash", "Value": name.rsplit("/", 1)[1]}],
            )
        except ClientError as error:
            if error.response["Error"]["Code"] != "ResourceExistsException":
                raise
            value = json.loads(sm.get_secret_value(SecretId=name)["SecretString"])
    if value.get("pool") != pool or value.get("username") != username or value.get("version") != VERSION:
        raise ValueError("Credential owner/version mismatch")
    if not isinstance(value.get("password"), str) or not value["password"]:
        raise ValueError("Invalid individual credential")
    return value["password"]


def register(cognito, sm, pool, username, role):
    try:
        existing = cognito.admin_get_user(UserPoolId=pool, Username=username)
    except ClientError as error:
        if not _not_found(error):
            raise
        existing = {}
        created = cognito.admin_create_user(
            UserPoolId=pool, Username=username, MessageAction="SUPPRESS",
            UserAttributes=[{"Name": "email", "Value": username},
                            {"Name": "email_verified", "Value": "true"}],
        )
        username = created.get("User", {}).get("Username", username)
    else:
        username = existing.get("Username", username)
    if existing.get("UserStatus") == "EXTERNAL_PROVIDER":
        raise ValueError("Federated identities must authenticate through their provider")
    attrs = {a["Name"]: a["Value"] for a in existing.get("UserAttributes", [])}
    needs_reset = attrs.get("custom:credential_version") != VERSION or existing.get("UserStatus") != "CONFIRMED"
    if needs_reset:
        password = credential(sm, pool, username)
    else:
        try:
            password = credential(sm, pool, username, create=False)
        except ClientError as error:
            if not _not_found(error):
                raise
            # Recover an administratively deleted individual record by replacing
            # only this user's password and revoking their previous sessions.
            password = credential(sm, pool, username)
            needs_reset = True
    if needs_reset:
        cognito.admin_set_user_password(
            UserPoolId=pool, Username=username, Password=password, Permanent=True,
        )
        cognito.admin_user_global_sign_out(UserPoolId=pool, Username=username)
    cognito.admin_update_user_attributes(
        UserPoolId=pool, Username=username,
        UserAttributes=[{"Name": "custom:role", "Value": role},
                        {"Name": "custom:credential_version", "Value": VERSION}],
    )


def token(cognito, sm, pool, client, username):
    user = cognito.admin_get_user(UserPoolId=pool, Username=username)
    attrs = {a["Name"]: a["Value"] for a in user.get("UserAttributes", [])}
    if attrs.get("custom:credential_version") != VERSION or user.get("UserStatus") != "CONFIRMED":
        raise ValueError("Register/reset this user with individual credentials first")
    username = user.get("Username", username)
    password = os.environ.get("COGNITO_PASSWORD") or credential(sm, pool, username, create=False)
    response = cognito.admin_initiate_auth(
        UserPoolId=pool, ClientId=client, AuthFlow="ADMIN_USER_PASSWORD_AUTH",
        AuthParameters={"USERNAME": username, "PASSWORD": password},
    )
    if response.get("ChallengeName"):
        raise ValueError("Complete the user's password/reset challenge first")
    key = "IdToken" if os.environ.get("TOKEN_TYPE", "access") == "id" else "AccessToken"
    result = (response.get("AuthenticationResult") or {}).get(key)
    if not result:
        raise ValueError("Authentication returned no requested token")
    return result


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("operation", choices=["register", "seed", "token"])
    parser.add_argument("email", nargs="?")
    parser.add_argument("role", nargs="?", default="analyst")
    args = parser.parse_args()
    region = os.environ.get("AWS_REGION", os.environ.get("AWS_DEFAULT_REGION", "us-west-2"))
    ssm = boto3.client("ssm", region_name=region)
    prefix = os.environ.get("SSM_PREFIX", "/enterprise-mcp-gateway")
    pool = os.environ.get("COGNITO_USER_POOL_ID") or ssm.get_parameter(
        Name=f"{prefix}/cognito/pool-id")["Parameter"]["Value"]
    cognito = boto3.client("cognito-idp", region_name=region)
    sm = boto3.client("secretsmanager", region_name=region)
    if args.operation == "token":
        client = os.environ.get("COGNITO_APP_CLIENT_ID") or ssm.get_parameter(
            Name=f"{prefix}/cognito/client-id")["Parameter"]["Value"]
        print(token(cognito, sm, pool, client, os.environ.get("COGNITO_USERNAME", "admin@example.com")))
    else:
        users = [("admin@example.com", "admin"), ("analyst@example.com", "analyst"),
                 ("security-admin@example.com", "admin")] if args.operation == "seed" else [
            (args.email or os.environ.get("EMAIL", ""), args.role)]
        for username, role in users:
            if not username or "@" not in username or len(role) > 64:
                raise ValueError("A valid email and role are required")
            register(cognito, sm, pool, username, role)
            print(f"Registered {username} with an individual credential.", file=sys.stderr)


if __name__ == "__main__":
    try:
        main()
    except Exception:
        sys.exit("Credential operation failed. Check account permissions and run the individual registration/reset flow.")
