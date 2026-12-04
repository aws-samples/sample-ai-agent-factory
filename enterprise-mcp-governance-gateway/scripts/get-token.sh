#!/usr/bin/env bash
# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0
# Source under bash/zsh to export a JWT, or execute to emit it to stdout.
# Only the selected user's bound credential is read. Shared demo credentials,
# raw authentication responses, and predictable /tmp error files are not used.
_gateway_sourced=0
if [ -n "${ZSH_VERSION:-}" ]; then
  # zsh exposes a sourced file's path through this expansion.
  # shellcheck disable=SC2296
  _gateway_script_path="${(%):-%x}"
  case "${ZSH_EVAL_CONTEXT:-}" in *:file*) _gateway_sourced=1 ;; esac
else
  _gateway_script_path="${BASH_SOURCE[0]}"
  (return 0 2>/dev/null) && _gateway_sourced=1
fi
_gateway_get_token() {
  local script_dir gateway_token
  script_dir="$(cd "$(dirname "$_gateway_script_path")" && pwd)" || return 1
  gateway_token="$(python3 "$script_dir/user_credentials.py" token)" || return 1
  [ -n "$gateway_token" ] || return 1
  export AGENTCORE_JWT="$gateway_token"
  export AUTH_TOKEN="$gateway_token"
  if [ "$_gateway_sourced" -eq 0 ]; then
    printf '%s\n' "$gateway_token"
  else
    echo "Exported AGENTCORE_JWT and AUTH_TOKEN." >&2
  fi
}
if ! _gateway_get_token; then
  echo "Could not authenticate. Register/reset this user with individual credentials." >&2
  if [ "$_gateway_sourced" -eq 1 ]; then
    return 1
  else
    exit 1
  fi
fi
unset -f _gateway_get_token
unset _gateway_script_path _gateway_sourced
