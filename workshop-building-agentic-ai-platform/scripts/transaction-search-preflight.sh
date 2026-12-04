#!/usr/bin/env bash
# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0

# Print the ManageTransactionSearch parameter without changing account settings.
# An existing configuration outside this stack remains outside its ownership.
workshop_transaction_search_mode() {
  local region="$1" account="$2" state destination status detail
  local stack_id resource_type resource_status physical_id owned=false error_file
  if ! state=$(aws xray get-trace-segment-destination --region "$region" \
      --query '[Destination,Status]' --output text); then
    echo "ERROR: cannot read Transaction Search before deploying." >&2
    return 1
  fi
  read -r destination status <<<"$state"
  error_file=$(mktemp)
  if detail=$(aws cloudformation describe-stack-resource --region "$region" \
      --stack-name workshop-agentcore-stack --logical-resource-id TransactionSearchConfig \
      --query '[StackResourceDetail.StackId,StackResourceDetail.ResourceType,StackResourceDetail.ResourceStatus,StackResourceDetail.PhysicalResourceId]' \
      --output text 2>"$error_file"); then
    read -r stack_id resource_type resource_status physical_id <<<"$detail"
    if [[ "$stack_id" != arn:*:cloudformation:"$region":"$account":stack/workshop-agentcore-stack/* ||
          "$resource_type" != "AWS::XRay::TransactionSearchConfig" ]]; then
      rm -f "$error_file"
      echo "ERROR: unexpected Transaction Search stack ownership." >&2
      return 1
    fi
    if [[ -n "$physical_id" && "$physical_id" != "None" && "$resource_status" != "DELETE_COMPLETE" ]]; then
      case "$resource_status" in
        CREATE_COMPLETE|UPDATE_COMPLETE|UPDATE_IN_PROGRESS|UPDATE_FAILED|UPDATE_ROLLBACK_COMPLETE|DELETE_FAILED)
          owned=true ;;
        *)
          rm -f "$error_file"
          echo "ERROR: cannot establish ownership of the failed Transaction Search resource." >&2
          return 1 ;;
      esac
    fi
  else
    detail=$(cat "$error_file")
    if ! grep -qE '\(ValidationError\) when calling the DescribeStackResource operation: (Stack with id workshop-agentcore-stack does not exist|Resource TransactionSearchConfig does not exist for stack workshop-agentcore-stack)' <<<"$detail"; then
      cat "$error_file" >&2
      rm -f "$error_file"
      echo "ERROR: cannot read Transaction Search stack ownership." >&2
      return 1
    fi
  fi
  rm -f "$error_file"
  case "$destination:$status:$owned" in
    CloudWatchLogs:ACTIVE:true|CloudWatchLogs:PENDING:true)
      echo true ;;
    CloudWatchLogs:ACTIVE:false)
      echo false ;;
    XRay:ACTIVE:false)
      echo true ;;
    *)
      echo "ERROR: Transaction Search destination is $destination/$status; wait for a stable configuration or inspect its ownership before deploying." >&2
      return 1 ;;
  esac
}
