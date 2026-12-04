#!/usr/bin/env bash
# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0
# Register/reset a local identity with its own generated credential. Repeated
# registration preserves an existing individual password. Shared PASSWORD and
# DEMO_SECRET_ID values are deliberately not consumed.
set -euo pipefail
umask 077
SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
python3 "$SCRIPT_DIR/user_credentials.py" register "${1:-${EMAIL:-}}" "${2:-${ROLE:-analyst}}"
echo "Mint a token with COGNITO_USERNAME=<your-email> source scripts/get-token.sh"
