#!/usr/bin/env python3
"""Shift real Lambda alias traffic to a version-pinned AgentCore router.

The router's published versions must each pin an AgentCore endpoint. This
controller refuses mutable Lambda versions, unexpected alias state and missing
or unhealthy alarms. An alarm/error during the soak restores the baseline only
when the alias still matches this deployment, never overwriting another rollout.
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import re
import time
from typing import Callable


class CanaryError(RuntimeError):
    pass


def require(condition, message):
    if not condition:
        raise CanaryError(message)


class StateJournal:
    """Exclusive, fsynced local dispatch history; never resumes an old action."""
    def __init__(self, path, scope):
        self.path = Path(path)
        fd = os.open(self.path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w") as handle:
            handle.write(json.dumps({"status": "PREPARED", **scope}) + "\n")
            handle.flush()
            os.fsync(handle.fileno())
        parent = os.open(self.path.parent, os.O_RDONLY)
        try:
            os.fsync(parent)
        finally:
            os.close(parent)

    def __call__(self, event):
        with self.path.open("a") as handle:
            handle.write(json.dumps(event) + "\n")
            handle.flush()
            os.fsync(handle.fileno())


def validate(alias_arn, baseline, candidate, percent, alarm, minutes):
    match = re.fullmatch(r"arn:aws:lambda:([a-z0-9-]+):(\d{12}):function:([A-Za-z0-9_-]+):([A-Za-z0-9_-]+)", alias_arn)
    require(match is not None, "canary alias must be a qualified Lambda ARN")
    require(not match[4].isdigit(), "canary target must be an alias")
    require(bool(re.fullmatch(r"[1-9]\d*", baseline)), "baseline must be a published version")
    require(bool(re.fullmatch(r"[1-9]\d*", candidate)), "candidate must be a published version")
    require(baseline != candidate, "canary requires distinct baseline and candidate versions")
    require(0 < percent < 100, "canary percentage must be between 0 and 100")
    require(1 <= minutes <= 120, "canary soak must be between 1 and 120 minutes")
    require(bool(re.fullmatch(r"[A-Za-z0-9_.-]{1,255}", alarm)), "canary alarm name is invalid")
    return match


def reviewed_publication_verifier(publication, binding, *, load, verify, expected_candidate):
    """Resolve Soak approval inside its owned rollback scope; cache only that receipt.

    Start's numeric K permits matching its exact owned weights for recovery.
    Only this execution's revalidated immutable receipt permits promotion.
    """
    def checked():
        if not publication:
            actual, actual_binding = load()
            require(actual.get("candidateVersion") == expected_candidate,
                    "approved candidate differs from Start's exact owned candidate")
            publication.update(actual)
            binding.update(actual_binding)
        require(publication.get("candidateVersion") == expected_candidate,
                "verified candidate differs from this owned rollout")
        verify(publication)
    return checked


def run_canary(lambdas, cloudwatch, agentcore, *, alias_arn, baseline, candidate,
               percent, alarm, minutes, action, owned_revision=None,
               record: Callable = lambda _: None, sleep: Callable = time.sleep,
               publication=None, verify_publication: Callable = lambda: None):
    match = validate(alias_arn, baseline, candidate, percent, alarm, minutes)
    require(action in {"start", "soak"}, "unsupported canary action")
    require(action != "soak" or isinstance(owned_revision, str) and bool(owned_revision),
            "soak requires the revision returned by this rollout's weighted update")
    function = alias_arn.rsplit(":", 1)[0]
    alias = match[4]
    weights = {candidate: percent / 100}
    ambiguous_update = False
    def get():
        return lambdas.get_alias(FunctionName=function, Name=alias)
    def matches(state, weighted):
        return (state.get("AliasArn") == alias_arn and state.get("FunctionVersion") == baseline
                and state.get("RoutingConfig", {}).get("AdditionalVersionWeights", {}) ==
                (weights if weighted else {}))
    def owns(state):
        return bool(owned_revision) and state.get("RevisionId") == owned_revision
    def healthy():
        response = cloudwatch.describe_alarms(AlarmNames=[alarm], AlarmTypes=["CompositeAlarm"])
        observed = response.get("CompositeAlarms", [])
        require(len(observed) == 1 and observed[0].get("AlarmName") == alarm
                and observed[0].get("StateValue") == "OK", "canary alarm is missing or not OK")
    def update(state, version, new_weights):
        nonlocal owned_revision, ambiguous_update
        require(isinstance(state.get("RevisionId"), str) and state["RevisionId"], "alias revision is missing")
        require(owned_revision is None or owns(state), "canary lost ownership of the alias revision")
        record({"status": "DISPATCH_INTENT", "revisionId": state["RevisionId"],
                "functionVersion": version, "weights": new_weights})
        ambiguous_update = True
        try:
            changed = lambdas.update_alias(
                FunctionName=function, Name=alias, FunctionVersion=version,
                RoutingConfig={"AdditionalVersionWeights": new_weights}, RevisionId=state["RevisionId"],
            )
            require(changed.get("AliasArn") == alias_arn and changed.get("FunctionVersion") == version and
                    changed.get("RoutingConfig", {}).get("AdditionalVersionWeights", {}) == new_weights and
                    isinstance(changed.get("RevisionId"), str) and bool(changed["RevisionId"]) and
                    changed["RevisionId"] != state["RevisionId"], "alias update readback differs")
            record({"status": "OWNED_UPDATE", "revisionId": changed["RevisionId"],
                    "functionVersion": version, "weights": new_weights})
        except Exception:
            record({"status": "AMBIGUOUS_ALIAS_UPDATE", "previousOwnedRevisionId": owned_revision,
                    "requiresReadOnlyReconciliation": True})
            raise CanaryError("alias update outcome requires read-only reconciliation; no retry or blind rollback") from None
        owned_revision = changed["RevisionId"]
        ambiguous_update = False
    def verify_pins():
        verify_publication()
        # Both versions must actually exist; a fake number must never pass.
        pinned = []
        for version in (baseline, candidate):
            config = lambdas.get_function_configuration(FunctionName=function, Qualifier=version)
            require(config.get("Version") == version and config.get("State") == "Active",
                    "router version is unavailable")
            env = config.get("Environment", {}).get("Variables", {})
            if publication is not None:
                expected_runtime = (publication["baselineRuntimeVersion"] if version == baseline
                                    else publication["runtimeVersion"])
                require(env.get("AGENTCORE_RUNTIME_ARN") == publication["runtimeArn"]
                        and env.get("AGENTCORE_VERSION") == expected_runtime
                        and env.get("AGENTCORE_ENDPOINT") == "pinned_v" + expected_runtime,
                        "published Router differs from the actual approved Runtime lineage")
                if version == candidate:
                    require(env.get("SOURCE_REVISION") == publication["sourceRevision"]
                            and env.get("AGENTCORE_CONTAINER_DIGEST_URI") == publication["containerDigestUri"],
                            "published candidate source or container digest differs from approval")
            runtime = env.get("AGENTCORE_RUNTIME_ARN", "")
            endpoint = env.get("AGENTCORE_ENDPOINT", "")
            runtime_match = re.fullmatch(rf"arn:aws:bedrock-agentcore:{match[1]}:{match[2]}:runtime/([A-Za-z][A-Za-z0-9_]{{0,99}}-[A-Za-z0-9]{{10}})", runtime)
            require(runtime_match is not None and
                    bool(re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{0,47}", endpoint)) and endpoint != "DEFAULT",
                    "router must pin a same-account named AgentCore endpoint")
            observed = agentcore.get_agent_runtime_endpoint(
                agentRuntimeId=runtime_match[1], endpointName=endpoint)
            # A settled READY endpoint may omit the optional targetVersion.
            require(observed.get("status") == "READY" and
                    str(observed.get("liveVersion", "")) == env.get("AGENTCORE_VERSION") and
                    ("targetVersion" not in observed or
                     observed["targetVersion"] == env.get("AGENTCORE_VERSION")),
                    "router endpoint does not match its reviewed ready runtime version")
            pinned.append((runtime, env.get("AGENTCORE_VERSION")))
        require(pinned[0][0] == pinned[1][0] and pinned[0][1] != pinned[1][1],
                "canary must route two distinct versions of the same runtime")
    if action == "start":
        healthy()
        state = get()
        require(matches(state, False), "baseline alias differs from reviewed state")
        if publication is not None:
            from runtime_canary_publication import canonical
            require(canonical({key: value for key, value in state.items() if key != "ResponseMetadata"})
                    == canonical(publication["baselineAlias"]),
                    "whole baseline alias differs from the actual approved revision")
        verify_pins()
        try:
            update(state, baseline, weights)
        except Exception:
            if not ambiguous_update:
                observed = get()
                if owns(observed) and matches(observed, True):
                    update(observed, baseline, {})
            raise
    elif action == "soak":
        try:
            for _ in range(minutes * 2 + 1):
                state = get()
                require(owns(state) and matches(state, True), "weighted alias revision changed during soak")
                verify_pins()
                healthy()
                if _ < minutes * 2:
                    sleep(30)
            state = get()
            require(owns(state) and matches(state, True), "weighted alias revision changed before promotion")
            verify_pins()
            healthy()
            update(state, candidate, {})
        except Exception:
            if not ambiguous_update:
                state = get()
                if owns(state) and matches(state, True):
                    update(state, baseline, {})
            raise
    return {"action": action, "status": "passed", "aliasArn": alias_arn,
            "baselineVersion": baseline, "candidateVersion": candidate, "percent": percent,
            "ownedRevisionId": owned_revision}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--action", choices=["start", "soak"], required=True)
    parser.add_argument("--alias-arn", required=True)
    parser.add_argument("--baseline-version", required=True)
    parser.add_argument("--baseline-runtime-version", required=True)
    parser.add_argument("--source-revision", required=True)
    parser.add_argument("--source-version-id", required=True)
    parser.add_argument("--source-bucket", required=True)
    parser.add_argument("--source-key", required=True)
    parser.add_argument("--router-stack-arn", required=True)
    parser.add_argument("--runtime-stack-arn", required=True)
    parser.add_argument("--minimum-runtime-exclusive", required=True)
    parser.add_argument("--pipeline-name", required=True)
    parser.add_argument("--pipeline-execution-id", required=True)
    parser.add_argument("--approver-arn", required=True)
    parser.add_argument("--receipt-bucket", required=True)
    parser.add_argument("--receipt-prefix", required=True)
    parser.add_argument("--receipt-bucket-owner", required=True)
    parser.add_argument("--receipt-kms-key-arn", required=True)
    parser.add_argument("--approved-receipt", help="exact encoded immutable pointer exported by Start")
    parser.add_argument("--publication-binding-sha256", help="exact binding SHA exported by Start")
    parser.add_argument("--start-candidate-version", help="Start's numeric K, for Soak ownership matching only")
    parser.add_argument("--percent", type=int, required=True)
    parser.add_argument("--alarm", required=True)
    parser.add_argument("--minutes", type=int, required=True)
    parser.add_argument("--assume-role-arn", required=True)
    parser.add_argument("--owned-revision", help="exact revision exported by the successful weighted start")
    parser.add_argument("--state-file", help="new local action journal; existing paths refuse replay")
    args = parser.parse_args(argv)
    # Actual candidate K is loaded only from this execution's approved receipt.
    # No CLI/synth candidate number can bypass publication validation.
    from runtime_canary_publication import load_publication, verify_runtime_artifact
    require(args.action != "soak" or (args.approved_receipt and
            re.fullmatch(r"[0-9a-f]{64}", args.publication_binding_sha256 or "")),
            "soak requires Start's exact immutable receipt and binding SHA")
    require(args.action != "start" or
            (args.approved_receipt is None and args.publication_binding_sha256 is None
             and args.start_candidate_version is None),
            "Start must obtain approval from the native execution")
    require(args.action != "soak" or
            (re.fullmatch(r"[1-9]\d*", args.start_candidate_version or "")
             and args.start_candidate_version != args.baseline_version),
            "Soak requires Start's distinct numeric candidate for exact owned recovery")
    require(re.fullmatch(r"[1-9]\d*", args.minimum_runtime_exclusive)
            and int(args.minimum_runtime_exclusive) >= 15,
            "new Runtime must be newer than the observed version15")
    # Validate alias/account before creating any clients.
    match = re.fullmatch(r"arn:aws:lambda:([a-z0-9-]+):(\d{12}):function:([A-Za-z0-9_-]+):live",
                         args.alias_arn)
    require(match is not None, "exact live alias is required")
    require(bool(re.fullmatch(rf"arn:aws:iam::{match[2]}:role/[A-Za-z0-9+=,.@_/-]+", args.assume_role_arn)),
            "routing role must belong to the alias account")
    require(args.action != "soak" or bool(args.owned_revision), "soak requires an owned revision")
    journal = StateJournal(args.state_file or f"runtime-canary-{args.action}-state.jsonl", {
        "action": args.action, "aliasArn": args.alias_arn, "baselineVersion": args.baseline_version,
        "ownedRevisionId": args.owned_revision,
        "approvedReceipt": args.approved_receipt,
        "publicationBindingSha256": args.publication_binding_sha256,
        "startCandidateVersion": args.start_candidate_version,
    })
    import boto3
    from botocore.config import Config
    config = Config(connect_timeout=3, read_timeout=10, retries={"total_max_attempts": 1})
    clients = []
    def client(session, service):
        observed = session.client(service, config=config, region_name=match[1])
        clients.append(observed)
        return observed
    routing_ready = False
    try:
        build_session = boto3.Session(region_name=match[1])
        codepipeline, s3 = client(build_session, "codepipeline"), client(build_session, "s3")
        creds = client(build_session, "sts").assume_role(RoleArn=args.assume_role_arn,
            RoleSessionName="reviewed-runtime-canary", DurationSeconds=3600)["Credentials"]
        routing_session = boto3.Session(aws_access_key_id=creds["AccessKeyId"],
            aws_secret_access_key=creds["SecretAccessKey"], aws_session_token=creds["SessionToken"],
            region_name=match[1])
        agentcore = client(routing_session, "bedrock-agentcore-control")
        lambdas, cloudwatch = client(routing_session, "lambda"), client(routing_session, "cloudwatch")
        routing_ready = True
        def load():
            return load_publication(
                codepipeline, s3, agentcore, pipeline_name=args.pipeline_name,
                execution_id=args.pipeline_execution_id, approver_arn=args.approver_arn,
                bucket=args.receipt_bucket, prefix=args.receipt_prefix,
                bucket_owner=args.receipt_bucket_owner, kms_key_arn=args.receipt_kms_key_arn,
                alias_arn=args.alias_arn, baseline=args.baseline_version,
                baseline_runtime=args.baseline_runtime_version, source_revision=args.source_revision,
                router_stack_arn=args.router_stack_arn, runtime_stack_arn=args.runtime_stack_arn,
                minimum_runtime_exclusive=args.minimum_runtime_exclusive,
                source_version_id=args.source_version_id, source_bucket=args.source_bucket,
                source_key=args.source_key,
                expected_pointer=args.approved_receipt,
                expected_binding_sha256=args.publication_binding_sha256)
        # Start has no weights to recover and validates before its first write.
        # Soak resolves even approval/S3 failures inside run_canary's owned try.
        publication, binding = load() if args.action == "start" else ({}, {})
        candidate = publication["candidateVersion"] if args.action == "start" else args.start_candidate_version
        verified = reviewed_publication_verifier(
            publication, binding, load=load, expected_candidate=candidate,
            verify=lambda actual: verify_runtime_artifact(agentcore, actual))
        result = run_canary(lambdas, cloudwatch, agentcore,
            alias_arn=args.alias_arn, baseline=args.baseline_version,
            candidate=candidate, percent=args.percent,
            alarm=args.alarm, minutes=args.minutes, action=args.action,
            owned_revision=args.owned_revision, record=journal, publication=publication,
            verify_publication=verified)
        result.update(binding)
    except Exception:
        if not routing_ready:
            journal({"status": "HELD_BEFORE_ROUTING_CLIENTS",
                     "requiresReadOnlyReconciliation": True})
        raise
    finally:
        for observed in clients:
            observed.close()
    print(json.dumps(result))


if __name__ == "__main__":
    main()
