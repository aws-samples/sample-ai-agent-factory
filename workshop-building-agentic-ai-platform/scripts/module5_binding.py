"""Bind Omni validation to the current Workshop deployment, never list order."""


def current_omni_space(omni, cfn, *, account, region):
    stack = cfn.describe_stacks(StackName="workshop-agentcore-stack")["Stacks"][0]
    if stack["StackStatus"] not in ("CREATE_COMPLETE", "UPDATE_COMPLETE"):
        raise RuntimeError("Workshop AgentCore stack is not complete")
    if stack["StackId"].split(":")[3:5] != [region, account]:
        raise RuntimeError("Workshop stack identity does not match the current account and Region")
    outputs = {item["OutputKey"]: item["OutputValue"] for item in stack.get("Outputs", [])}
    domain_id, space_id = outputs.get("OmniDomainId"), outputs.get("OmniSpaceId")
    if not domain_id or not space_id:
        raise RuntimeError("Workshop stack is missing its Omni domain/space outputs")
    domain = omni.get_domain(domainId=domain_id)["domain"]
    space = omni.get_space(spaceId=space_id)["space"]
    if (domain.get("domainId") != domain_id or space.get("spaceId") != space_id
            or space.get("domainArn") != domain.get("domainArn")
            or space.get("ownerAccountId") != account
            or domain.get("region") != region or space.get("region") != region):
        raise RuntimeError(f"Workshop Omni binding mismatch: domain={domain_id} space={space_id}")
    return domain, space


def current_fast_runtime(cfn, ssm, *, account, region):
    """Return only the current stack's Runtime and exact DEFAULT log group."""
    stack = cfn.describe_stacks(StackName="FAST-stack")["Stacks"][0]
    if (stack["StackStatus"] not in ("CREATE_COMPLETE", "UPDATE_COMPLETE")
            or stack["StackId"].split(":")[3:5] != [region, account]):
        raise RuntimeError("Current FAST stack identity/status mismatch")
    outputs = {item["OutputKey"]: item["OutputValue"] for item in stack.get("Outputs", [])}
    arn = outputs.get("RuntimeArn", "")
    parts = arn.split(":", 5)
    if (len(parts) != 6 or parts[2:5] != ["bedrock-agentcore", region, account]
            or not parts[5].startswith("runtime/") or parts[5].count("/") != 1):
        raise RuntimeError("Current FAST Runtime output identity mismatch")
    if ssm.get_parameter(Name="/FAST-stack/runtime-arn")["Parameter"]["Value"] != arn:
        raise RuntimeError("FAST Runtime parameter differs from current stack output")
    return arn, "/aws/bedrock-agentcore/runtimes/" + parts[5].split("/", 1)[1] + "-DEFAULT"


def require_matching_online_evaluation(config, *, role_arn, log_groups, service_names):
    """Reject a stale/foreign or failed config before using its name or history."""
    actual = config.get("dataSourceConfig", {}).get("cloudWatchLogs", {})
    if (config.get("evaluationExecutionRoleArn") != role_arn
            or sorted(actual.get("logGroupNames", [])) != sorted(log_groups)
            or sorted(actual.get("serviceNames", [])) != sorted(service_names)
            or config.get("status") not in ("ACTIVE", "CREATING")
            or config.get("executionStatus") != "ENABLED"):
        identifier = config.get("onlineEvaluationConfigId", "unknown")
        raise RuntimeError(f"Evaluation config {identifier} does not match the current deployment; "
                           "preserve it and set WORKSHOP_ONLINE_EVALUATION_CONFIG_NAME to a distinct owned name")
    return config


def online_evaluation_name(value):
    """Validate the service's exact name grammar before choosing or creating it."""
    import re
    if not isinstance(value, str) or not re.fullmatch(r"[a-zA-Z][a-zA-Z0-9_]{0,47}", value):
        raise ValueError("WORKSHOP_ONLINE_EVALUATION_CONFIG_NAME must match [a-zA-Z][a-zA-Z0-9_]{0,47}")
    return value
