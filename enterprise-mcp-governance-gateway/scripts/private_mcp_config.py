#!/usr/bin/env python3
# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0
"""Atomically write token configurations and backups with owner-only access."""
import argparse
import json
import os
import tempfile
import uuid
from pathlib import Path


def private_write(path, content):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    if path.is_symlink():
        raise ValueError("Refusing a symlink configuration")
    descriptor, temporary = tempfile.mkstemp(prefix=".mcp-", dir=path.parent)
    try:
        with os.fdopen(descriptor, "w") as stream:
            stream.write(content)
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def write_config(path, url, jwt, kind="kiro", backup=False):
    path = Path(path)
    if path.is_symlink():
        raise ValueError("Refusing a symlink configuration")
    config = {}
    backup_path = None
    if path.exists():
        os.chmod(path, 0o600)
        original = path.read_text()
        config = json.loads(original)
        if not isinstance(config, dict) or not isinstance(config.get("mcpServers", {}), dict):
            raise ValueError("Invalid existing MCP configuration")
        if backup:
            backup_path = path.with_name(path.name + ".backup-" + uuid.uuid4().hex)
            private_write(backup_path, original)
    server = {"type": "http", "url": url, "headers": {"Authorization": "Bearer " + jwt}}
    if kind == "kiro":
        server.update(disabled=False, autoApprove=[])
    if kind == "agent":
        config = {
            "name": "governance-test",
            "description": "Isolated governance test agent.",
            "prompt": "Call gateway tools exactly as asked and report the result.",
            "tools": ["@enterprise-gateway", "fs_read"],
            "allowedTools": ["@enterprise-gateway", "fs_read"], "resources": [],
        }
    config.setdefault("mcpServers", {})["enterprise-gateway"] = server
    private_write(path, json.dumps(config, indent=2) + "\n")
    return backup_path


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("path")
    parser.add_argument("--kind", choices=["claude", "kiro", "agent"], default="kiro")
    parser.add_argument("--backup", action="store_true")
    arguments = parser.parse_args()
    try:
        saved = write_config(arguments.path, os.environ["GATEWAY_URL"], os.environ["JWT"],
                             arguments.kind, arguments.backup)
        if saved:
            print(saved)
    except Exception:
        parser.exit(1, "Could not write a private MCP configuration; check file ownership and JSON format.\n")
