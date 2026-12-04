#!/usr/bin/env bash
# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0
# Each reserved demo identity receives its own password and bound secret.
# First run migrates shared credentials; subsequent runs preserve individual ones.
set -euo pipefail
umask 077
SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
python3 "$SCRIPT_DIR/user_credentials.py" seed
echo "Done. Mint a token with: source scripts/get-token.sh"
