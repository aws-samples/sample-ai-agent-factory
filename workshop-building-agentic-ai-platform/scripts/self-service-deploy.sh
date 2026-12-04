#!/usr/bin/env bash
# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0
#
# Self-paced (self-service) deployer for "Building an Enterprise Agentic AI
# Platform on Amazon Bedrock AgentCore".
#
# This is the single entry point for participants running the workshop in their
# OWN AWS account (outside an AWS-run Workshop Studio event). It is a thin front
# end over the repository's deploy-cfn.sh engine: it resolves your target region,
# runs a few preflight checks (region allow-list + Bedrock/AgentCore dependency
# probes), deploys ALL workshop CloudFormation stacks listed in contentspec.yaml
# (including the browser-based Code Editor IDE), and then prints the IDE URL and
# password secret ARN so you can open the same environment AWS-run event participants get.
#
# The workshop deploys into your chosen supported region. Region is resolved
# from (in order): --region flag, AWS_REGION, AWS_DEFAULT_REGION, then
# `aws configure get region`. The recommended (validated) regions are:
#   us-west-2 (default), us-east-1, eu-west-1
# (AgentCore Registry is not GA in eu-central-1 / ap-southeast-1 — those break
#  Modules 3b/4, so they are intentionally excluded.)
#
# Usage:   ./scripts/self-service-deploy.sh [--region <region>] [--allow-cloudfront-origin-bpa-exclusions]
# Cleanup: ./deploy-cfn.sh destroy        (see content/cleanup/)

set -euo pipefail

# Recommended/validated regions. Outside this list we WARN (not hard-fail) and
# rely on the live Bedrock/AgentCore dependency probes below to confirm support.
ALLOWED_REGIONS=(us-west-2 us-east-1 eu-west-1)

# --- Region resolver: flag > AWS_REGION > AWS_DEFAULT_REGION > aws config -----
# Refuse ONLY when empty; never refuse on inequality to a literal, and never
# silently fall back to a default region.
REGION_FLAG=""
ALLOW_ORIGIN_BPA_EXCLUSIONS=false
while [[ $# -gt 0 ]]; do
  case "$1" in
    --region) REGION_FLAG="${2:-}"; shift 2 ;;
    --region=*) REGION_FLAG="${1#*=}"; shift ;;
    --allow-cloudfront-origin-bpa-exclusions) ALLOW_ORIGIN_BPA_EXCLUSIONS=true; shift ;;
    -h|--help)
      echo "Usage: $0 [--region <region>] [--allow-cloudfront-origin-bpa-exclusions]"
      exit 0 ;;
    *)
      echo "ERROR: unknown argument '$1'"
      echo "Usage: $0 [--region <region>] [--allow-cloudfront-origin-bpa-exclusions]"
      exit 1 ;;
  esac
done

REGION="$REGION_FLAG"
[[ -n "$REGION" ]] || REGION="${AWS_REGION:-}"
[[ -n "$REGION" ]] || REGION="${AWS_DEFAULT_REGION:-}"
[[ -n "$REGION" ]] || REGION="$(aws configure get region 2>/dev/null || true)"

if [[ -z "$REGION" ]]; then
  echo "ERROR: no AWS region resolved. Set one of the following and re-run:"
  echo "  - pass --region <region>            (e.g. --region us-west-2)"
  echo "  - export AWS_REGION=<region>"
  echo "  - aws configure set region <region>"
  echo
  echo "Recommended regions: ${ALLOWED_REGIONS[*]}"
  exit 1
fi

# Propagate to every child aws/CFN call so they all target the same region.
export AWS_REGION="$REGION"
export WORKSHOP_ALLOW_CLOUDFRONT_ORIGIN_BPA_EXCLUSIONS="$ALLOW_ORIGIN_BPA_EXCLUSIONS"

# deploy-cfn.sh and contentspec.yaml live at the repository root; this wrapper
# lives in scripts/. Run everything from the repo root so deploy-cfn.sh can find
# contentspec.yaml.
REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$REPO_ROOT"

echo "=============================================================="
echo " Agentic AI Platform — Self-Paced Deployment"
echo "=============================================================="
echo "Repo root: $REPO_ROOT"
echo

# --- Preflight: required tooling -------------------------------------------
missing=()
for tool in aws yq; do
  command -v "$tool" >/dev/null 2>&1 || missing+=("$tool")
done
if [[ ${#missing[@]} -gt 0 ]]; then
  echo "ERROR: required tool(s) not found on PATH: ${missing[*]}"
  echo "  - aws : AWS CLI v2  (https://docs.aws.amazon.com/cli/latest/userguide/getting-started-install.html)"
  echo "  - yq  : YAML processor  (https://github.com/mikefarah/yq)"
  exit 1
fi

# --- Preflight: authenticated AWS account ----------------------------------
if ! CALLER_ARN="$(aws sts get-caller-identity --query Arn --output text 2>/dev/null)"; then
  echo "ERROR: unable to call AWS STS. Configure credentials for a dedicated,"
  echo "       disposable AWS account you own. The deploy creates IAM roles and"
  echo "       infrastructure, so the principal needs broad permissions:"
  echo "       use AdministratorAccess, or attach the scoped"
  echo "       policies in static/cfn/self-service-deploy-policy-{1..8}.json."
  echo "       Try:  aws configure   (or set AWS_PROFILE / AWS_ACCESS_KEY_ID etc.)"
  exit 1
fi
ACCOUNT_ID="$(aws sts get-caller-identity --query Account --output text)"
echo "AWS identity : $CALLER_ARN"
echo "AWS account  : $ACCOUNT_ID"

# --- Preflight: region allow-list (warn only) ------------------------------
echo "Region       : $REGION"
in_allow_list="no"
for r in "${ALLOWED_REGIONS[@]}"; do
  [[ "$r" == "$REGION" ]] && in_allow_list="yes" && break
done
if [[ "$in_allow_list" == "no" ]]; then
  echo "WARNING: '$REGION' is not in the recommended/validated region list:"
  echo "         ${ALLOWED_REGIONS[*]}"
  echo "         Continuing, but the dependency probes below decide if it works."
fi
echo

# --- Preflight: live Bedrock + AgentCore dependency probes ------------------
# These run BEFORE any CloudFormation call so we fail loud and early instead of
# half-deploying into a region missing a required dependency. We never silently
# fall back to another region.
echo "Preflight: checking required services in $REGION ..."

# Bedrock: a Claude Sonnet cross-region inference profile must exist.
if ! PROFILES="$(aws bedrock list-inference-profiles --region "$REGION" \
      --query "inferenceProfileSummaries[].inferenceProfileId" \
      --output text 2>/dev/null)"; then
  echo
  echo "ERROR: unable to call 'bedrock list-inference-profiles' in $REGION."
  echo "       Amazon Bedrock may not be available there, or your principal"
  echo "       lacks bedrock:ListInferenceProfiles. The workshop agents require"
  echo "       a Claude Sonnet cross-region inference profile."
  echo "       Bedrock console: https://console.aws.amazon.com/bedrock/home?region=$REGION#/overview"
  exit 1
fi
if ! grep -qi 'claude-sonnet' <<<"$PROFILES"; then
  echo
  echo "ERROR: no Claude Sonnet inference profile found in $REGION."
  echo "       The workshop's default agent model requires a"
  echo "       'claude-sonnet' cross-region inference profile, which is not"
  echo "       available (or not enabled) in this region."
  echo "       Request model access / pick a supported region:"
  echo "       https://console.aws.amazon.com/bedrock/home?region=$REGION#/modelaccess"
  echo "       Recommended regions: ${ALLOWED_REGIONS[*]}"
  exit 1
fi
echo "  [OK] Bedrock Claude Sonnet inference profile available"

# AgentCore: control plane must be reachable in the region.
if ! aws bedrock-agentcore-control list-gateways --region "$REGION" \
      --max-results 1 >/dev/null 2>&1; then
  echo
  echo "ERROR: Amazon Bedrock AgentCore is not available in $REGION (the"
  echo "       'bedrock-agentcore-control list-gateways' probe failed), or your"
  echo "       principal lacks bedrock-agentcore-control permissions."
  echo "       AgentCore Gateway is required by this workshop."
  echo "       AgentCore console: https://console.aws.amazon.com/bedrock-agentcore/home?region=$REGION"
  echo "       Recommended regions: ${ALLOWED_REGIONS[*]}"
  exit 1
fi
echo "  [OK] AgentCore control plane reachable"

# Public origins need a subnet exception when the account blocks IGW ingress.
# This is an explicit deployment choice and never changes the account-wide mode.
if ! BPA_MODE="$(aws ec2 describe-vpc-block-public-access-options --region "$REGION" \
      --query 'VpcBlockPublicAccessOptions.InternetGatewayBlockMode' --output text)"; then
  echo "ERROR: cannot read VPC Block Public Access settings before deploying public origins."
  exit 1
fi
case "$BPA_MODE" in
  off) ;;
  block-ingress|block-bidirectional)
    if [[ "$ALLOW_ORIGIN_BPA_EXCLUSIONS" != "true" ]]; then
      echo "ERROR: VPC Block Public Access is $BPA_MODE; CloudFront cannot reach the workshop origins."
      echo "Use --allow-cloudfront-origin-bpa-exclusions to provision exceptions for the workshop's public origin subnets."
      exit 1
    fi
    BPA_EXCLUSIONS="$(aws ec2 describe-vpc-block-public-access-options --region "$REGION" \
      --query 'VpcBlockPublicAccessOptions.ExclusionsAllowed' --output text)"
    if [[ "$BPA_EXCLUSIONS" != "allowed" ]]; then
      echo "ERROR: account VPC Block Public Access settings do not allow subnet exclusions."
      exit 1
    fi
    echo "  [OK] Explicit public origin subnet exclusions enabled; account-wide BPA remains $BPA_MODE"
    ;;
  *) echo "ERROR: unrecognized VPC Block Public Access mode '$BPA_MODE'."; exit 1 ;;
esac

# VPCs per Region: the workshop needs two (Module 2 LLM gateway, Module 3
# registry network stack). The default quota is 5 and it counts the default VPC
# plus anything else already in the account, so on a shared account this is the
# quota that actually bites. Without this check the failure surfaces ~10 minutes
# in, as "The maximum number of VPCs has been reached" on the registry's nested
# NetworkStack, leaving four stacks half-deployed.
VPC_TOTAL="$(aws ec2 describe-vpcs --region "$REGION" \
  --query 'length(Vpcs)' --output text 2>/dev/null || echo "")"
# VPCs this workshop already owns don't count against what we still need.
VPC_OURS="$(aws ec2 describe-vpcs --region "$REGION" \
  --filters "Name=tag:aws:cloudformation:stack-name,Values=workshop-*" \
  --query 'length(Vpcs)' --output text 2>/dev/null || echo 0)"
VPC_QUOTA="$(aws service-quotas get-service-quota --region "$REGION" \
  --service-code vpc --quota-code L-F678F1CE \
  --query 'Quota.Value' --output text 2>/dev/null || echo "")"
if [[ -z "$VPC_TOTAL" || -z "$VPC_QUOTA" ]]; then
  echo "  [WARN] could not read the VPCs-per-Region quota; skipping the check."
  echo "         The workshop needs 2 VPCs. If the registry stack later fails"
  echo "         with \"The maximum number of VPCs has been reached\", raise"
  echo "         Service Quotas > Amazon VPC > VPCs per Region."
else
  VPC_QUOTA_INT="${VPC_QUOTA%%.*}"
  VPC_NEEDED=$(( 2 - VPC_OURS )); (( VPC_NEEDED < 0 )) && VPC_NEEDED=0
  if (( VPC_TOTAL + VPC_NEEDED > VPC_QUOTA_INT )); then
    echo
    echo "ERROR: not enough VPC headroom in $REGION."
    echo "       VPCs in use: $VPC_TOTAL   quota: $VPC_QUOTA_INT   this workshop still needs: $VPC_NEEDED"
    echo "       The Module 3 registry stack would fail partway through with"
    echo "       \"The maximum number of VPCs has been reached\"."
    echo "       Raise the quota, or delete unused VPCs:"
    echo "       https://console.aws.amazon.com/servicequotas/home/services/vpc/quotas/L-F678F1CE?region=$REGION"
    exit 1
  fi
  echo "  [OK] VPC headroom ($VPC_TOTAL in use of $VPC_QUOTA_INT; need $VPC_NEEDED more)"
fi
echo

echo "This will deploy ALL workshop stacks (LLM Gateway, MCP Registry,"
echo "Tools Gateway, AgentCore, and the Code Editor IDE) into account"
echo "$ACCOUNT_ID / $REGION. This creates billable resources"
echo "(DocumentDB, ECS Fargate, CloudFront, NAT Gateway, Lambda) and takes"
echo "roughly 30-45 minutes. Tear down afterwards with: ./deploy-cfn.sh destroy"
echo

# --- Deploy ----------------------------------------------------------------
./deploy-cfn.sh deploy

# --- Print IDE access details ----------------------------------------------
echo
echo "=============================================================="
echo " Workshop IDE access (code-editor stack)"
echo "=============================================================="
if ! aws cloudformation describe-stacks \
  --stack-name code-editor \
  --region "$REGION" \
  --query "Stacks[0].Outputs[?OutputKey=='URL' || OutputKey=='IdePasswordSecretArn'].[OutputKey,OutputValue]" \
  --output table 2>/dev/null; then
  echo "WARNING: could not read code-editor outputs. Check the stack in the"
  echo "         CloudFormation console (region $REGION)."
fi

echo
echo "Next steps:"
echo "  1. Verify the environment:   ./scripts/self-test.sh -r $REGION"
echo "  2. Retrieve the password field from IdePasswordSecretArn using your"
echo "     authorized Secrets Manager access, then sign in at the URL above."
echo "  3. In the IDE, the workshop source is pre-staged at /workshop. Run all"
echo "     module commands in the IDE terminal."
echo "  4. Proceed to Module 1 in the workshop guide."
echo
