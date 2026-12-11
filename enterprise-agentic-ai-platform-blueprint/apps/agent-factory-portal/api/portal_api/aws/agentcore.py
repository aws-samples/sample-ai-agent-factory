# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0
"""Amazon Bedrock AgentCore control-plane reads (cell accounts, reader role)."""

from __future__ import annotations

import logging
from typing import Any

from botocore.exceptions import ClientError, ConnectTimeoutError, ReadTimeoutError

from portal_api import containment_policy
from portal_api.aws import deadline
from portal_api.aws.parallel import pmap
from portal_api.aws.session import error_code, paginate

logger = logging.getLogger(__name__)

# The only runtime environment variable the portal reads. Environment variables are
# never returned to callers; this one names the Tool Gateway the runtime calls.
GATEWAY_URL_ENV = "AGENTCORE_GATEWAY_URL"
# A Runtime names a guardrail when a variable whose name contains this marker has a value
# (the blueprint sets AGENTCORE_GUARDRAIL_ID; other agents use names such as GUARDRAIL_ID).
GUARDRAIL_ENV_MARKER = "GUARDRAIL"
# The variable the blueprint sets to the platform inference gateway's URL, in every variant that sets one.
INFERENCE_GATEWAY_ENV: tuple[str, ...] = ("AGENTCORE_INFERENCE_GATEWAY_URL",)


def _tags(client: Any, arn: str) -> dict[str, str]:
    try:
        return dict(client.list_tags_for_resource(resourceArn=arn).get("tags") or {})
    except Exception as exc:  # noqa: BLE001 - tags are optional enrichment
        logger.warning("Tags could not be read: %s", error_code(exc))
        return {}


def resource_policy(client: Any, resource_arn: str) -> str | None:
    """The resource policy of a Runtime as stored, or ``None`` when it has none."""
    try:
        return client.get_resource_policy(resourceArn=resource_arn).get("policy") or None
    except ClientError as exc:
        if error_code(exc) == "ResourceNotFoundException":
            return None
        raise


def containment_state(client: Any, runtime_arn: str) -> str | None:
    """What the Runtime's resource policy says about its containment. ``None`` when it cannot be read.

    One of ``containment_policy.CONTAINED``, ``FOREIGN`` (a statement carries
    the portal's Sid but is not the statement the portal writes) and ``ABSENT``.
    ``runtime_arn`` is the ARN as the service or the portal spells it, never
    as a caller wrote it.
    """
    try:
        return containment_policy.state(resource_policy(client, runtime_arn), runtime_arn)
    except Exception as exc:  # noqa: BLE001 - unknown is reported as unknown
        logger.warning("Runtime resource policy could not be read: %s", error_code(exc))
        return None


def contained(client: Any, runtime_arn: str) -> bool | None:
    """Whether the Runtime's resource policy holds the containment statement. ``None`` when it cannot be read."""
    state = containment_state(client, runtime_arn)
    return None if state is None else state == containment_policy.CONTAINED


def policy_facts(client: Any, runtime_arn: str) -> tuple[bool | None, bool | None]:
    """What one read of the Runtime's resource policy says: whether it is contained, and whether it is open to all.

    The first is ``contained`` as above. The second is
    ``containment_policy.allows_any_principal``: a statement allows every
    principal without a condition. Each is ``None`` when it cannot be said:
    both when the policy cannot be read, and each on its own when the text
    that was read cannot be parsed.
    """
    try:
        try:
            policy = resource_policy(client, runtime_arn)
        except (ConnectTimeoutError, ReadTimeoutError):
            # Interactive inventory uses a single SDK attempt. A transient socket timeout
            # on this idempotent read can recover on a second send within the same deadline.
            if not deadline.active():
                raise
            deadline.check(deadline.SEND_RESERVE)
            policy = resource_policy(client, runtime_arn)
    except Exception as exc:  # noqa: BLE001 - unknown is reported as unknown
        logger.warning("Runtime resource policy could not be read: %s", error_code(exc))
        return None, None
    is_contained: bool | None = None
    try:
        is_contained = containment_policy.state(policy, runtime_arn) == containment_policy.CONTAINED
    except containment_policy.PolicyError as exc:
        logger.warning("Runtime resource policy could not be read: %s", error_code(exc))
    return is_contained, containment_policy.allows_any_principal(policy)


def _has_value(value: Any) -> bool:
    return bool(str(value if value is not None else "").strip())


def names_inference_gateway(env: dict[str, Any]) -> bool:
    """Whether the Runtime's configuration names the platform inference gateway. No value leaves this function."""
    return any(_has_value(env.get(name)) for name in INFERENCE_GATEWAY_ENV)


def guardrail_covered(env: dict[str, Any]) -> bool:
    """Whether the Runtime's configuration names a guardrail or the platform inference gateway.

    In the blueprint a guardrail is applied to every model call at the
    inference gateway, so a Runtime that is configured with the gateway is
    covered even when it names no guardrail of its own. Only the variable
    names and whether they are empty are looked at; no value leaves this
    function or is logged.
    """
    names_guardrail = any(GUARDRAIL_ENV_MARKER in key.upper() and _has_value(value) for key, value in env.items())
    return names_guardrail or names_inference_gateway(env)


def artifact_facts(response: dict[str, Any]) -> dict[str, Any]:
    """What a Runtime is deployed from and how it is connected, from its configuration. No environment value.

    ``artifactKind`` is ``container`` or ``code``, and ``None`` when the
    configuration names neither. ``containerUri`` is the image a container
    Runtime runs, ``codeBucket`` the bucket that holds the code of a code
    Runtime, ``networkMode`` the service's own word (``PUBLIC`` or ``VPC``).
    """
    artifact = response.get("agentRuntimeArtifact") or {}
    container = (artifact.get("containerConfiguration") or {}).get("containerUri")
    code = artifact.get("codeConfiguration")
    bucket = (((code or {}).get("code") or {}).get("s3") or {}).get("bucket")
    return {
        "artifactKind": "container" if container else "code" if code else None,
        "containerUri": container or None,
        "codeBucket": bucket or None,
        "networkMode": (response.get("networkConfiguration") or {}).get("networkMode"),
    }


def list_runtimes(client: Any) -> list[dict[str, Any]]:
    """Runtimes in one account and Region: ``{"summary", "detail", "tags"}`` each."""
    summaries = paginate(client, "list_agent_runtimes", "agentRuntimes")

    def fetch(summary: dict[str, Any]) -> dict[str, Any]:
        detail: dict[str, Any] = {}
        try:
            response = client.get_agent_runtime(agentRuntimeId=summary["agentRuntimeId"])
            env = response.get("environmentVariables") or {}
            authorizer = response.get("authorizerConfiguration") or {}
            # Only derived facts leave this function. Environment values are never returned.
            detail = {
                "createdAt": response.get("createdAt"),
                "gatewayUrl": env.get(GATEWAY_URL_ENV),
                "guardrailConfigured": guardrail_covered(env),
                "authorizerType": "CUSTOM_JWT" if authorizer.get("customJWTAuthorizer") else "AWS_IAM",
                # The IAM role the Runtime runs as: a field of its configuration, not an environment
                # value. A policy of a Tool Gateway that authorizes with AWS IAM names its callers
                # by role, so this is what such a policy is matched against. The security services
                # of the account name a Runtime by this role too.
                "roleArn": response.get("roleArn"),
                # What it is deployed from and its network mode: fields of its configuration.
                **artifact_facts(response),
                # Whether it names the platform inference gateway, where the guardrail is applied.
                "inferenceGateway": names_inference_gateway(env),
            }
        except Exception as exc:  # noqa: BLE001 - the summary alone is still useful
            logger.warning("Runtime detail could not be read: %s", error_code(exc))
        # One read of the resource policy answers both questions.
        detail["contained"], detail["resourcePolicyPublic"] = policy_facts(client, summary["agentRuntimeArn"])
        return {"summary": summary, "detail": detail, "tags": _tags(client, summary["agentRuntimeArn"])}

    return [r for r in pmap(fetch, summaries) if not isinstance(r, BaseException)]


def list_runtime_versions(client: Any, runtime_id: str) -> list[dict[str, Any]]:
    return paginate(client, "list_agent_runtime_versions", "agentRuntimes", agentRuntimeId=runtime_id)


def list_gateways(client: Any, *, strict: bool = False) -> list[dict[str, Any]]:
    """Gateways in one account and Region: ``{"gateway", "targets", "tags"}`` each.

    For the inventory, what cannot be read is left out and logged: a gateway
    that fails is not listed, a target that fails keeps its summary, and
    tags that fail are empty. With ``strict`` each of those raises instead.
    That is for a decision that rests on the whole list (a change proposal
    is checked against every Tool Gateway of its Workstream): a gateway that
    was silently left out, or whose tags were, must not read as one that is
    not there.
    """
    summaries = paginate(client, "list_gateways", "items")

    def fetch(summary: dict[str, Any]) -> dict[str, Any]:
        gateway_id = summary["gatewayId"]
        gateway = client.get_gateway(gatewayIdentifier=gateway_id)
        gateway.pop("ResponseMetadata", None)
        target_summaries = paginate(client, "list_gateway_targets", "items", gatewayIdentifier=gateway_id)

        def fetch_target(target: dict[str, Any]) -> dict[str, Any]:
            try:
                detail = client.get_gateway_target(gatewayIdentifier=gateway_id, targetId=target["targetId"])
                detail.pop("ResponseMetadata", None)
                return {**target, **detail}
            except Exception as exc:  # noqa: BLE001 - keep the summary
                if strict:
                    raise
                logger.warning("Gateway target could not be read: %s", error_code(exc))
                return target

        targets = [fetch_target(t) for t in target_summaries]
        if strict:
            tags = dict(client.list_tags_for_resource(resourceArn=gateway["gatewayArn"]).get("tags") or {})
        else:
            tags = _tags(client, gateway["gatewayArn"])
        return {"gateway": gateway, "targets": targets, "tags": tags}

    bundles: list[dict[str, Any]] = []
    for result in pmap(fetch, summaries):
        if isinstance(result, BaseException):
            if strict:
                raise result
            logger.warning("Gateway could not be read: %s", error_code(result))
        else:
            bundles.append(result)
    return bundles


# The members of a policy's definition that hold a statement, in the order they are looked at.
# The service models a definition as one of three: ``cedar`` (a Cedar statement), ``policy`` (a
# statement in the service's own policy language, which adds clauses such as ``when guardrails``
# to Cedar's) and ``policyGeneration`` (a reference to a generated policy, with no statement).
CEDAR_FORM, POLICY_FORM = "cedar", "policy"
STATEMENT_FORMS = (CEDAR_FORM, POLICY_FORM)


def policy_statement(policy: Any) -> tuple[str | None, str]:
    """The form a policy's statement is stored in, and the statement. ``(None, "")`` when it holds none.

    Read from ``definition.cedar.statement``, else from
    ``definition.policy.statement``. Nothing else is taken for a statement.
    """
    definition = policy.get("definition") if isinstance(policy, dict) else None
    for form in STATEMENT_FORMS:
        held = definition.get(form) if isinstance(definition, dict) else None
        statement = held.get("statement") if isinstance(held, dict) else None
        if isinstance(statement, str) and statement:
            return form, statement
    return None, ""


def list_policies(client: Any, policy_engine_id: str) -> list[dict[str, Any]]:
    """Policies of one policy engine, each with its statement in whichever form it is stored.

    A policy whose list entry holds no statement, in either form, is read
    on its own for it.
    """
    policies = paginate(client, "list_policies", "policies", policyEngineId=policy_engine_id)
    complete: list[dict[str, Any]] = []
    for policy in policies:
        if policy_statement(policy)[0] is None:
            detail = client.get_policy(policyEngineId=policy_engine_id, policyId=policy["policyId"])
            detail.pop("ResponseMetadata", None)
            policy = {**policy, **detail}
        complete.append(policy)
    return complete
