# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0
"""`deploy-cfn.sh destroy` and `cleanup` finish a stack whose templates retain resources.

The Registry's data stack keeps its DocumentDB cluster, the cluster's key and
two secrets when CloudFormation deletes it. The kept cluster still uses the
stack's subnet group, so CloudFormation alone stops at DELETE_FAILED. The
deploy engine removes what the stack kept and deletes the stack again. A stack
that is already gone when a run starts is looked up among the deleted stacks,
so that a teardown an earlier run did not see end is finished too, and so is a
stack that had failed, once the run has deleted it.

Nothing here reaches AWS: `aws`, `yq` and `sleep` are stand-ins on PATH. The
`aws` stand-in keeps a small state file and answers only the calls it knows,
each with the exact `--query` the engine sends. It refuses any other call and
writes the refusal into the state file; the `teardown` fixture fails a test
whose run was refused anything, so a new call cannot slip in unseen, not even
one whose failure the engine lets pass. It models AWS as the engine's author
understands it; it is not AWS.

The engine is run by the interpreter its own first line names, and also by the
`bash` on PATH when that is another program: on macOS the first is bash 3.2.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
ENGINE = ROOT / "deploy-cfn.sh"
ACCOUNT = "123456789012"
REGION = "us-west-2"
ROOT_STACK = "test-registry"
ROOT_ID = f"arn:aws:cloudformation:{REGION}:{ACCOUNT}:stack/{ROOT_STACK}/11111111"
DATA_ID = f"arn:aws:cloudformation:{REGION}:{ACCOUNT}:stack/{ROOT_STACK}-DataStack-AAAA/22222222"
NETWORK_ID = f"arn:aws:cloudformation:{REGION}:{ACCOUNT}:stack/{ROOT_STACK}-NetworkStack-BBBB/44444444"
CLUSTER = "test-registry-docdb"
KEY = "33333333-3333-3333-3333-333333333333"
SECRET_A = f"arn:aws:secretsmanager:{REGION}:{ACCOUNT}:secret:test/documentdb/auto-password-AbCdEf"
SECRET_B = f"arn:aws:secretsmanager:{REGION}:{ACCOUNT}:secret:test/documentdb/credentials-GhIjKl"

# A stack that was deleted earlier under the same name: its own ids, secrets and key.
OLDER_ROOT_ID = f"arn:aws:cloudformation:{REGION}:{ACCOUNT}:stack/{ROOT_STACK}/00000000"
OLDER_DATA_ID = f"arn:aws:cloudformation:{REGION}:{ACCOUNT}:stack/{ROOT_STACK}-DataStack-ZZZZ/00000022"
OLDER_KEY = "00000000-3333-3333-3333-333333333333"
OLDER_SECRET_A = f"arn:aws:secretsmanager:{REGION}:{ACCOUNT}:secret:test/documentdb/auto-password-OlDeRa"
OLDER_SECRET_B = f"arn:aws:secretsmanager:{REGION}:{ACCOUNT}:secret:test/documentdb/credentials-OlDeRb"

# The reads of the engine, word for word. The stand-in answers with fixed columns,
# which are right for these texts only, so it refuses any other.
QUERIES = {
    "stack-status": "Stacks[0].StackStatus",
    "stack-id": "Stacks[0].StackId",
    "deleted-stacks": "StackSummaries[].[DeletionTime,StackId,StackName]",
    "kept": ("StackResourceSummaries[?ResourceType=='AWS::CloudFormation::Stack' || ResourceStatus=='DELETE_SKIPPED']"
             ".[ResourceType,PhysicalResourceId,LogicalResourceId,ResourceStatus]"),
    "delete-failed-event": "StackEvents[?ResourceStatus=='DELETE_FAILED']|[0].[LogicalResourceId,ResourceStatusReason]",
    "nested-stacks": "StackResources[?ResourceType=='AWS::CloudFormation::Stack'].PhysicalResourceId",
    "vpcs": "StackResources[?ResourceType=='AWS::EC2::VPC' && ResourceStatus!='DELETE_COMPLETE'].PhysicalResourceId",
    "cluster-presence": "DBClusters[0].DBClusterIdentifier",
    "cluster-state": "DBClusters[0].[Status,DeletionProtection,length(DBClusterMembers)]",
    "cluster-wait": "DBClusters[0].Status",
    "secret": "ARN",
    "key-state": "KeyMetadata.KeyState",
    "key-date": "DeletionDate",
}

AWS_STAND_IN = r'''
import json, os, sys

args = sys.argv[1:]
state_path = os.environ["TEARDOWN_TEST_STATE"]
with open(state_path) as handle:
    state = json.load(handle)
with open(os.environ["TEARDOWN_TEST_TRACE"], "a") as log:
    log.write(json.dumps(args) + "\n")
QUERIES = json.loads(os.environ["TEARDOWN_TEST_QUERIES"])


def save():
    with open(state_path, "w") as handle:
        json.dump(state, handle)


def option(name):
    return args[args.index(name) + 1] if name in args else None


def refuse(text):
    """A call the engine must not make. To the engine it is a failed call, which it may
    let pass, so it is also written down: the fixture fails the test that holds one."""
    state["refused"].append(text)
    save()
    sys.exit(text)


def asked(*names):
    """The read is one of these, word for word, as text."""
    wanted = [QUERIES[name] for name in names]
    if query not in wanted or option("--output") != "text":
        refuse("Unexpected query: " + repr(args))
    return names[wanted.index(query)]


def fail(text, code=254):
    sys.stderr.write("\n" + text + "\n")
    sys.exit(code)


def asked_to_fail(name):
    """The test names the calls that fail: a list of call numbers (from 1), or "always"."""
    state["counts"][name] = state["counts"].get(name, 0) + 1
    save()
    plan = state["failing"].get(name)
    return plan == "always" or (isinstance(plan, list) and state["counts"][name] in plan)


def throttled(operation):
    fail("An error occurred (Throttling) when calling the " + operation + " operation: Rate exceeded")


def denied(operation, action):
    # The words "not found" and "does not exist" are in it on purpose: only the
    # service's own error for a missing resource may read as "gone".
    fail("An error occurred (AccessDeniedException) when calling the " + operation + " operation: "
         "User is not authorized to perform: " + action + " (the permission set was not found; "
         "the session does not exist any more)")


def token_expired():
    # What the CLI prints when the sign-in has run out. It names no operation.
    fail("Error loading SSO Token: Token for workshop does not exist", 255)


def stack_is_gone():
    state["stack"] = "GONE"
    state["skipped"] = True
    # CloudFormation lists a deleted stack, and the stacks that were nested in it.
    state["deleted_stacks"].append(["2026-12-04T10:00:00.000000+00:00", state["root_id"], state["root"]])
    state["deleted_stacks"].append(["2026-12-04T09:59:00.000000+00:00", state["data_id"], state["root"] + "-DataStack-AAAA"])


command = args[:2]
query = option("--query") or ""
root, root_id, data_id = state["root"], state["root_id"], state["data_id"]
earlier = state["earlier"]

# The engine reads error texts, so it has to pin the format they come in.
if os.environ.get("AWS_CLI_ERROR_FORMAT") != "legacy":
    refuse("AWS_CLI_ERROR_FORMAT is " + repr(os.environ.get("AWS_CLI_ERROR_FORMAT")) + ", not legacy")
if state["stderr_noise"]:
    sys.stderr.write("/opt/cli/vendored/thing.py:12: DeprecationWarning: something is deprecated\n")

if command == ["sts", "get-caller-identity"]:
    print("arn:aws:iam::123456789012:user/test" if "Arn" in query else "123456789012")
elif command == ["configure", "get"]:
    print("us-west-2")
elif command == ["s3api", "head-bucket"]:
    fail("An error occurred (404) when calling the HeadBucket operation: Not Found")
elif command[0] in ("s3", "s3api"):
    sys.exit(0)
elif command == ["ec2", "describe-vpcs"]:
    # The VPCs that carry the Workshop's tag (what `destroy` asks for).
    print("\t".join(state["vpcs"]))
elif command[0] == "ec2":
    # GuardDuty's endpoint and security group in the Workshop's VPC, which the engine
    # removes before a stack delete. Only for the VPCs the stand-in has, by their ids.
    vpc_filter = "Name=vpc-id,Values=" + ",".join(state["vpcs"])
    if command[1] == "describe-vpc-endpoints" and vpc_filter in args and state["vpcs"]:
        print("vpce-0bbb2222")
    elif command[1] == "describe-security-groups" and vpc_filter in args and state["vpcs"]:
        print("sg-0ccc3333")
    elif command[1] == "delete-vpc-endpoints" and option("--vpc-endpoint-ids") == "vpce-0bbb2222":
        print("{}")
    elif command[1] == "delete-security-group" and option("--group-id") == "sg-0ccc3333":
        pass
    else:
        refuse("Unexpected EC2 call: " + repr(args))
elif command == ["logs", "describe-log-groups"]:
    print("")
elif command == ["cloudformation", "describe-stacks"]:
    name = option("--stack-name")
    if name != root:
        refuse("Unexpected stack: " + repr(name))
    read = asked("stack-status", "stack-id")
    if asked_to_fail(read):
        if read == "stack-id":
            throttled("DescribeStacks")
        token_expired()
    if state["stack"] == "GONE":
        fail("An error occurred (ValidationError) when calling the DescribeStacks operation: "
             "Stack with id " + root + " does not exist")
    print(root_id if read == "stack-id" else state["stack"])
elif command == ["cloudformation", "describe-stack-resources"]:
    # Only `cleanup` asks, by name, for the VPCs of the stacks it is about to delete.
    if option("--stack-name") not in (root, data_id):
        refuse("Unexpected stack: " + repr(option("--stack-name")))
    if asked("nested-stacks", "vpcs") == "nested-stacks":
        print(data_id if option("--stack-name") == root else "None")
    else:
        print("\t".join(state["vpcs"]) if option("--stack-name") == data_id else "None")
elif command == ["cloudformation", "list-stacks"]:
    if option("--stack-status-filter") != "DELETE_COMPLETE":
        refuse("Unexpected list of stacks: " + repr(args))
    asked("deleted-stacks")
    if asked_to_fail("list-stacks"):
        throttled("ListStacks")
    print("")  # a page without a row
    for row in state["deleted_stacks"]:
        print("\t".join(row))
elif command == ["cloudformation", "delete-stack"]:
    if option("--stack-name") != root:
        refuse("Unexpected stack: " + repr(option("--stack-name")))
    outcomes = state["delete_outcomes"]
    outcome = outcomes[min(state["deletes"], len(outcomes) - 1)]
    state["deletes"] += 1
    if outcome == "AUTO":
        blocked = state["cluster"] != "GONE" and state["retains_cluster"]
        outcome = "FAILED" if blocked or state["other_failure"] else "GONE"
    if outcome == "REJECTED":
        save()
        throttled("DeleteStack")
    if outcome in ("FAILED", "IN_PROGRESS", "ERROR_AFTER_START"):
        state["stack"] = "DELETE_FAILED" if outcome == "FAILED" else "DELETE_IN_PROGRESS"
        # CloudFormation deleted the instance and skipped what the template keeps.
        if not state["instance_survives"]:
            state["members"] = 0
        state["skipped"] = True
    else:
        stack_is_gone()
    save()
    if outcome in ("ERROR_AFTER_START", "ERROR_AFTER_DELETE"):
        fail("Read timeout on endpoint URL: \"https://cloudformation.us-west-2.amazonaws.com/\"")
elif command == ["cloudformation", "wait"]:
    if asked_to_fail("wait"):
        fail("Waiter StackDeleteComplete failed: Max attempts exceeded", 255)
    if state["stack"] == "GONE":
        sys.exit(0)
    sys.stderr.write("\nWaiter StackDeleteComplete failed: the stack is " + state["stack"] + "\n")
    sys.exit(255)
elif command == ["cloudformation", "describe-stack-events"]:
    asked("delete-failed-event")
    print(state["reason"])
elif command == ["cloudformation", "list-stack-resources"]:
    name = option("--stack-name")
    if name not in (root_id, data_id) and name not in earlier:
        refuse("Unexpected stack id: " + repr(name))
    asked("kept")
    if name in earlier:
        # A stack that was deleted before the one the state file describes.
        if asked_to_fail("list-earlier"):
            throttled("ListStackResources")
        for row in earlier[name]:
            print("\t".join(row))
    elif asked_to_fail("list-root" if name == root_id else "list-data"):
        throttled("ListStackResources")
    elif name == root_id:
        status = {"GONE": "DELETE_COMPLETE", "DELETE_FAILED": "DELETE_FAILED"}.get(state["stack"], "CREATE_COMPLETE")
        print("\t".join(["AWS::CloudFormation::Stack", data_id, "DataStack", status]))
        if state["nested_without_id"]:
            # A nested stack whose create never got as far as an id.
            print("\t".join(["AWS::CloudFormation::Stack", "None", "OtherStack", "CREATE_FAILED"]))
        print("None")  # a page without a row
    elif state["skipped"]:
        for row in state["retained"]:
            print("\t".join(row + ["DELETE_SKIPPED"]))
elif command == ["docdb", "describe-db-clusters"]:
    cluster = option("--db-cluster-identifier")
    if cluster in state["other_clusters_gone"]:
        asked("cluster-presence")
        fail("An error occurred (DBClusterNotFoundFault) when calling the DescribeDBClusters operation: "
             "DBCluster " + cluster + " not found.")
    if cluster != state["cluster_id"]:
        refuse("Unexpected cluster: " + repr(cluster))
    read = asked("cluster-presence", "cluster-state", "cluster-wait")
    if asked_to_fail("cluster-wait" if read == "cluster-wait" else "cluster-read"):
        denied("DescribeDBClusters", "rds:DescribeDBClusters")
    if state["cluster"] == "GONE":
        fail("An error occurred (DBClusterNotFoundFault) when calling the DescribeDBClusters operation: "
             "DBCluster " + state["cluster_id"] + " not found.")
    status = state["cluster"]
    if status == "deleting" and not state["cluster_never_goes"]:
        state["deleting_reads"] -= 1
        if state["deleting_reads"] <= 0:
            state["cluster"] = "GONE"
        save()
    if read == "cluster-state":
        print("\t".join([status, "True" if state["protected"] else "False", str(state["members"])]))
    elif read == "cluster-presence":
        print(state["cluster_id"])
    else:
        print(status)
elif command == ["docdb", "modify-db-cluster"]:
    if option("--db-cluster-identifier") != state["cluster_id"] or "--no-deletion-protection" not in args:
        refuse("Unexpected change of a cluster: " + repr(args))
    if state["cluster_kept_by"] != "this stack":
        refuse("Deletion protection was switched off for a cluster that the stack of this run did not keep")
    if asked_to_fail("cluster-modify"):
        denied("ModifyDBCluster", "rds:ModifyDBCluster")
    state["protected"] = False
    save()
elif command == ["docdb", "delete-db-cluster"]:
    if option("--db-cluster-identifier") != state["cluster_id"]:
        refuse("Unexpected cluster: " + repr(option("--db-cluster-identifier")))
    if "--skip-final-snapshot" not in args:
        refuse("A final snapshot was asked for: " + repr(args))
    if state["stack"] == "GONE" and state["mode_earlier"]:
        refuse("A cluster was deleted for a stack that was gone when the run started")
    if state["cluster_kept_by"] != "this stack":
        refuse("A cluster was deleted that the stack of this run did not keep")
    if asked_to_fail("cluster-delete-finds-it-gone"):
        # The cluster went between the read and the delete.
        state["cluster"] = "GONE"
        save()
        fail("An error occurred (DBClusterNotFoundFault) when calling the DeleteDBCluster operation: "
             "DBCluster " + state["cluster_id"] + " not found.")
    if asked_to_fail("cluster-delete"):
        denied("DeleteDBCluster", "rds:DeleteDBCluster")
    if state["cluster"] == "deleting":
        refuse("A delete was asked for a cluster that is already being deleted")
    if state["busy_answers"] > 0:
        state["busy_answers"] -= 1
        save()
        fail("An error occurred (InvalidDBClusterStateFault) when calling the DeleteDBCluster operation: "
             "Cluster " + state["cluster_id"] + " is not currently in the available state.")
    if state["protected"] or state["protected_answers"] > 0:
        state["protected_answers"] = max(0, state["protected_answers"] - 1)
        save()
        fail("An error occurred (InvalidParameterCombination) when calling the DeleteDBCluster operation: "
             "Cannot delete protected Cluster, please disable deletion protection and try again.")
    if state["members"]:
        refuse("A delete was asked for a cluster that still has an instance")
    state["cluster"] = "deleting"
    save()
elif command[0] == "secretsmanager" and command[1] in ("describe-secret", "delete-secret"):
    secret = option("--secret-id")
    kept = [row[1] for row in state["retained"]] + [row[1] for rows in earlier.values() for row in rows]
    if secret not in kept or not secret.startswith("arn:"):
        refuse("A secret no stack retained: " + repr(secret))
    if command[1] == "describe-secret":
        asked("secret")
        if asked_to_fail("secret-read"):
            denied("DescribeSecret", "secretsmanager:DescribeSecret")
        if secret not in state["secrets"]:
            fail("An error occurred (ResourceNotFoundException) when calling the DescribeSecret operation: "
                 "Secrets Manager can't find the specified secret.")
        print(secret)
    else:
        if "--force-delete-without-recovery" not in args:
            refuse("A recovery window keeps the secret's name: " + repr(args))
        if state["cluster"] != "GONE":
            refuse("A secret was deleted while its cluster exists: " + repr(secret))
        if asked_to_fail("secret-delete"):
            denied("DeleteSecret", "secretsmanager:DeleteSecret")
        if secret in state["secrets"]:
            state["secrets"].remove(secret)
        state["secrets_deleted"].append(secret)
        save()
elif command == ["kms", "describe-key"]:
    key = option("--key-id")
    if key != state["key_id"] and key not in state["other_keys"]:
        refuse("A key no stack retained: " + repr(key))
    asked("key-state")
    if asked_to_fail("key-read"):
        denied("DescribeKey", "kms:DescribeKey")
    key_state = state["key"] if key == state["key_id"] else state["other_keys"][key]
    if key_state == "GONE":
        fail("An error occurred (NotFoundException) when calling the DescribeKey operation: "
             "Key 'arn:aws:kms:us-west-2:123456789012:key/" + key + "' does not exist")
    print(key_state)
elif command == ["kms", "schedule-key-deletion"]:
    if option("--key-id") != state["key_id"] or option("--pending-window-in-days") != "30":
        refuse("Unexpected key deletion: " + repr(args))
    asked("key-date")
    if state["mode_earlier"]:
        refuse("A key was scheduled for a stack that was gone when the run started")
    if state["cluster"] != "GONE" and state["cluster_kept_by"] == "this stack":
        refuse("A key was scheduled for deletion while its cluster exists")
    if asked_to_fail("key-schedule"):
        denied("ScheduleKeyDeletion", "kms:ScheduleKeyDeletion")
    state["key"] = "PendingDeletion"
    save()
    print("2027-01-03T00:00:00+00:00")
else:
    refuse("Unexpected AWS call: " + repr(args))
'''

YQ_STAND_IN = r'''
import re, sys
import yaml

expression, path = sys.argv[-2], sys.argv[-1]
templates = (yaml.safe_load(open(path)).get("infrastructure") or {}).get("cloudformationTemplates") or []
expression = " ".join(expression.split())
if expression == ".infrastructure.cloudformationTemplates // [] | length":
    print(len(templates))
    sys.exit(0)
match = re.fullmatch(r"\.infrastructure\.cloudformationTemplates\[(\d+)\]\.(label|templateLocation)", expression)
if match:
    print(templates[int(match.group(1))][match.group(2)])
    sys.exit(0)
match = re.match(r"\.infrastructure\.cloudformationTemplates\[(\d+)\]\.parameters // \[\] \| map\(select", expression)
if match:
    found = [p.get("defaultValue", "") for p in templates[int(match.group(1))].get("parameters") or []
             if p.get("templateParameter") == "EnvironmentName"]
    print(found[0] if found else "")
    sys.exit(0)
sys.exit("Unexpected yq expression: " + expression)
'''

# In the order CloudFormation gave them for a deleted data stack (2026-12-04):
# a secret comes before the cluster.
RETAINED = [
    ["AWS::SecretsManager::Secret", SECRET_A, "DocumentDBAutoPassword"],
    ["AWS::DocDB::DBCluster", CLUSTER, "DocumentDBCluster"],
    ["AWS::SecretsManager::Secret", SECRET_B, "DocumentDBCredentialsSecret"],
    ["AWS::KMS::Key", KEY, "DocumentDBKmsKey"],
]


def engine_shells() -> list[str]:
    """The interpreter the engine's first line names, and the `bash` on PATH when it is another one."""
    first_line = ENGINE.read_text().splitlines()[0]
    assert first_line.startswith("#!"), first_line
    shells = [first_line[2:].strip()]
    other = shutil.which("bash")
    if other and os.path.realpath(other) != os.path.realpath(shells[0]):
        shells.append(other)
    return shells


class Teardown:
    """One scratch workshop with one stack, and one stand-in account. `run` can be called again for a re-run."""

    def __init__(self, tmp_path: Path, shell: str, **changes: object) -> None:
        self.shell = shell
        self.binaries = tmp_path / "bin"
        self.binaries.mkdir()
        # The `aws` stand-in is started some forty times a run and needs the standard
        # library only: -I and -S (one argument, as a first line allows) start it faster.
        for name, flags, body in (("aws", " -IS", AWS_STAND_IN), ("yq", "", YQ_STAND_IN)):
            script = self.binaries / name
            script.write_text(f"#!{sys.executable}{flags}\n{body}")
            script.chmod(0o700)
        # The engine waits between its reads of a cluster that is being deleted.
        pause = self.binaries / "sleep"
        pause.write_text("#!/bin/sh\nexit 0\n")
        pause.chmod(0o700)

        self.workshop = tmp_path / "workshop"
        (self.workshop / "static/cfn/registry").mkdir(parents=True)
        (self.workshop / "static/cfn/registry/root.yaml").write_text("Resources: {}\n")
        (self.workshop / "contentspec.yaml").write_text(
            "infrastructure:\n"
            "  cloudformationTemplates:\n"
            "    - templateLocation: static/cfn/registry/root.yaml\n"
            f"      label: {ROOT_STACK}\n"
            "      parameters:\n"
            "        - templateParameter: EnvironmentName\n"
            "          defaultValue: test\n"
        )
        state = {
            "root": ROOT_STACK, "root_id": ROOT_ID, "data_id": DATA_ID,
            "stack": "CREATE_COMPLETE", "deletes": 0, "delete_outcomes": ["AUTO"], "skipped": False,
            "retains_cluster": True, "other_failure": False, "instance_survives": False,
            "reason": "DataStack\tEmbedded stack was not successfully deleted: [DocumentDBSubnetGroup]",
            "retained": RETAINED, "deleted_stacks": [],
            "cluster_id": CLUSTER, "cluster": "available", "protected": True, "members": 1,
            # "this stack", or "an earlier stack" when the cluster of that name is one that a
            # stack deleted before this one kept: this run may not change it then.
            "cluster_kept_by": "this stack",
            "deleting_reads": 1, "cluster_never_goes": False, "busy_answers": 0, "protected_answers": 0,
            "key_id": KEY, "key": "Enabled", "secrets": [SECRET_A, SECRET_B], "secrets_deleted": [],
            "failing": {}, "counts": {}, "stderr_noise": False,
            # Stacks deleted before this one (id -> the rows CloudFormation lists for it), their
            # keys, clusters of other names that are gone, and a nested stack without an id.
            "earlier": {}, "other_keys": {}, "other_clusters_gone": [], "nested_without_id": False,
            # The VPCs of the stack, which carry the Workshop's tag.
            "vpcs": [],
            # True when the stack was gone before the run started: no cluster may be deleted
            # and no key scheduled then. Set by `run`.
            "mode_earlier": False,
            "refused": [],
        }
        state.update(changes)
        self.state_file = tmp_path / "state.json"
        self.state_file.write_text(json.dumps(state))
        self.trace = tmp_path / "trace.jsonl"
        self.calls: list = []

    @property
    def state(self) -> dict:
        return json.loads(self.state_file.read_text())

    def change(self, **changes: object) -> None:
        state = self.state
        state.update(changes)
        self.state_file.write_text(json.dumps(state))

    def cloudformation_finishes_alone(self) -> None:
        """What happens after a run that did not see its delete end, once the cluster is gone."""
        state = self.state
        assert state["stack"] == "DELETE_IN_PROGRESS" and state["cluster"] == "GONE", state
        deleted = state["deleted_stacks"] + [["2026-12-04T10:05:00.000000+00:00", ROOT_ID, ROOT_STACK]]
        self.change(stack="GONE", deleted_stacks=deleted)

    def run(self, operation: str = "destroy") -> subprocess.CompletedProcess:
        self.trace.write_text("")
        self.change(mode_earlier=self.state["stack"] == "GONE")
        environment = {k: v for k, v in os.environ.items() if not k.startswith("AWS_")}
        environment.update(
            PATH=f"{self.binaries}:{os.environ['PATH']}",
            AWS_REGION=REGION,
            # A participant's own setting must not take the error texts away.
            AWS_CLI_ERROR_FORMAT="json",
            TEARDOWN_TEST_STATE=str(self.state_file),
            TEARDOWN_TEST_TRACE=str(self.trace),
            TEARDOWN_TEST_QUERIES=json.dumps(QUERIES),
        )
        # A run takes seconds (the stand-in `sleep` returns at once). The limit turns
        # an engine that never leaves one of its wait loops into a failure of the test.
        result = subprocess.run(
            [self.shell, str(ENGINE), operation],
            cwd=self.workshop, env=environment, text=True, capture_output=True, timeout=300,
        )
        self.calls = [json.loads(line) for line in self.trace.read_text().splitlines()]
        return result

    def positions(self, *command: str) -> list[int]:
        return [index for index, call in enumerate(self.calls) if call[: len(command)] == list(command)]

    def listed(self) -> list[str]:
        """The stack ids whose resources were listed, each once, in the order of the first call."""
        ids: list[str] = []
        for call in self.calls:
            if call[:2] == ["cloudformation", "list-stack-resources"]:
                name = call[call.index("--stack-name") + 1]
                if name not in ids:
                    ids.append(name)
        return ids

    def changed_nothing_but_the_stack(self) -> bool:
        """No call that changes a cluster, a secret or a key."""
        return all(self.positions(*call) == [] for call in (
            ("docdb", "modify-db-cluster"), ("docdb", "delete-db-cluster"),
            ("secretsmanager", "delete-secret"), ("kms", "schedule-key-deletion"),
        ))


@pytest.fixture(params=engine_shells())
def shell(request: pytest.FixtureRequest) -> str:
    return request.param


@pytest.fixture
def teardown(tmp_path: Path, shell: str):
    made: list[Teardown] = []

    def make(**changes: object) -> Teardown:
        made.append(Teardown(tmp_path, shell, **changes))
        return made[-1]

    yield make
    # A call the stand-in refused is a call the engine must not make, whatever the
    # engine did with the failure.
    for run in made:
        assert run.state["refused"] == [], run.state["refused"]


def older_stack(secrets_exist: bool = False, key: str = "PendingDeletion") -> dict:
    """A stack that was deleted before the one the state describes, as CloudFormation lists it:
    its nested data stack, and what that kept (a cluster of the same name, its own secrets and key)."""
    return {
        "earlier": {
            OLDER_ROOT_ID: [["AWS::CloudFormation::Stack", OLDER_DATA_ID, "DataStack", "DELETE_COMPLETE"]],
            OLDER_DATA_ID: [
                ["AWS::SecretsManager::Secret", OLDER_SECRET_A, "DocumentDBAutoPassword", "DELETE_SKIPPED"],
                ["AWS::DocDB::DBCluster", CLUSTER, "DocumentDBCluster", "DELETE_SKIPPED"],
                ["AWS::SecretsManager::Secret", OLDER_SECRET_B, "DocumentDBCredentialsSecret", "DELETE_SKIPPED"],
                ["AWS::KMS::Key", OLDER_KEY, "DocumentDBKmsKey", "DELETE_SKIPPED"],
            ],
        },
        "other_keys": {OLDER_KEY: key},
        "secrets": [OLDER_SECRET_A, OLDER_SECRET_B] if secrets_exist else [],
    }


# What an earlier run leaves when it did not see its second delete end: the
# stack and the cluster are gone, the secrets and the key are not. The deleted
# stacks are listed as CloudFormation lists them: the newest first, the nested
# stacks among them (their names begin with the name of their root), and a stack
# of another name. The stack deleted before, whose teardown was complete, is there too.
def left_by_an_earlier_run(**changes: object) -> dict:
    older = older_stack()
    state: dict = {
        "stack": "GONE", "skipped": True, "cluster": "GONE", "protected": False, "members": 0,
        "deleted_stacks": [
            ["2026-12-04T11:00:00.000000+00:00", ROOT_ID.replace(ROOT_STACK, "another-stack"), "another-stack"],
            ["2026-12-04T10:05:00.000000+00:00", ROOT_ID, ROOT_STACK],
            ["2026-12-04T10:04:00.000000+00:00", DATA_ID, f"{ROOT_STACK}-DataStack-AAAA"],
            ["2026-12-04T10:03:00.000000+00:00", NETWORK_ID, f"{ROOT_STACK}-NetworkStack-BBBB"],
            ["2026-11-01T08:00:00.000000+00:00", OLDER_ROOT_ID, ROOT_STACK],
            ["2026-11-01T07:59:00.000000+00:00", OLDER_DATA_ID, f"{ROOT_STACK}-DataStack-ZZZZ"],
        ],
        "earlier": older["earlier"], "other_keys": older["other_keys"],
    }
    state.update(changes)
    return state


# --- The stack this run deletes --------------------------------------------------------------------------------------

def test_a_stack_that_retains_its_cluster_is_deleted_completely(teardown) -> None:
    run = teardown()
    result = run.run()
    state = run.state
    assert result.returncode == 0, result.stdout + result.stderr
    assert "All 1 stack(s) destroyed." in result.stdout
    assert "The following FAILED" not in result.stdout
    assert "WARNING" not in result.stdout + result.stderr
    # The waiter's own line would come before the explanation; it is shown only with a failure.
    assert "Waiter StackDeleteComplete failed" not in result.stdout + result.stderr

    # CloudFormation first, then only what it reports as kept, then CloudFormation again.
    deletes = run.positions("cloudformation", "delete-stack")
    unprotect = run.positions("docdb", "modify-db-cluster")
    remove = run.positions("docdb", "delete-db-cluster")
    assert len(deletes) == 2 and len(unprotect) == 1 and len(remove) == 1
    assert deletes[0] < unprotect[0] < remove[0] < deletes[1]
    assert state["stack"] == "GONE" and state["cluster"] == "GONE"

    # The secrets and the key go only once the stack is gone.
    secrets = run.positions("secretsmanager", "delete-secret")
    key = run.positions("kms", "schedule-key-deletion")
    assert sorted(state["secrets_deleted"]) == sorted([SECRET_A, SECRET_B])
    assert len(key) == 1 and state["key"] == "PendingDeletion"
    assert deletes[1] < min(secrets) and deletes[1] < key[0]
    # A cancelled deletion leaves the key disabled, so the hint names both calls.
    # Each command names the Region: the engine sets it for its own calls only.
    assert f"aws kms cancel-key-deletion --key-id {KEY} --region {REGION}" in result.stdout
    assert f"aws kms enable-key --key-id {KEY} --region {REGION}" in result.stdout
    # The stack was healthy, so no deleted stack is looked up.
    assert run.positions("cloudformation", "list-stacks") == []
    assert "an earlier teardown" not in result.stdout


def test_cleanup_finishes_a_failed_stack_the_same_way(teardown) -> None:
    run = teardown(stack="UPDATE_FAILED")
    result = run.run("cleanup")
    state = run.state
    assert result.returncode == 0, result.stdout + result.stderr
    assert "1 stack(s) cleaned up." in result.stdout
    assert len(run.positions("cloudformation", "delete-stack")) == 2
    assert state["stack"] == "GONE" and state["cluster"] == "GONE"
    assert sorted(state["secrets_deleted"]) == sorted([SECRET_A, SECRET_B])
    assert state["key"] == "PendingDeletion"


@pytest.mark.parametrize("status", ["CREATE_COMPLETE", "UPDATE_COMPLETE", "UPDATE_ROLLBACK_COMPLETE",
                                    "IMPORT_COMPLETE", "IMPORT_ROLLBACK_COMPLETE"])
def test_cleanup_leaves_a_healthy_stack_and_its_data_alone(teardown, status: str) -> None:
    # Also with a CLI that writes a warning to stderr on every call: the status
    # must not read as something that is neither healthy nor unknown. And with a
    # stack that was deleted earlier under the name: a healthy stack is not looked behind.
    run = teardown(stack=status, stderr_noise=True, **older_stack(secrets_exist=True),
                   deleted_stacks=[["2026-11-01T08:00:00.000000+00:00", OLDER_ROOT_ID, ROOT_STACK]])
    result = run.run("cleanup")
    assert result.returncode == 0, result.stdout + result.stderr
    # An empty line after it: what the run says next is not about this stack.
    assert f"Skipping '{ROOT_STACK}' (status: {status})\n\n" in result.stdout
    assert run.positions("cloudformation", "delete-stack") == []
    assert run.positions("cloudformation", "list-stacks") == [] and run.listed() == []
    assert run.changed_nothing_but_the_stack()
    assert run.state["cluster"] == "available" and run.state["protected"] is True


BUSY = ["CREATE_IN_PROGRESS", "ROLLBACK_IN_PROGRESS", "UPDATE_IN_PROGRESS", "UPDATE_COMPLETE_CLEANUP_IN_PROGRESS",
        "UPDATE_ROLLBACK_IN_PROGRESS", "UPDATE_ROLLBACK_COMPLETE_CLEANUP_IN_PROGRESS", "IMPORT_IN_PROGRESS",
        "IMPORT_ROLLBACK_IN_PROGRESS"]


@pytest.mark.parametrize("status", ["CREATE_IN_PROGRESS", "UPDATE_IN_PROGRESS", "UPDATE_ROLLBACK_IN_PROGRESS"])
def test_cleanup_leaves_a_stack_that_cloudformation_is_still_working_on(teardown, status: str) -> None:
    # A deploy in another terminal, or one that was stopped with Ctrl-C: not a failed stack.
    run = teardown(stack=status)
    result = run.run("cleanup")
    assert result.returncode == 1
    assert f"Skipping '{ROOT_STACK}': CloudFormation is still working on it (state {status})" in result.stdout
    assert f"aws cloudformation describe-stacks --stack-name {ROOT_STACK} --region {REGION}" in result.stdout
    assert f"{ROOT_STACK} (not deleted: CloudFormation is still working on it, state {status})" in result.stdout
    assert run.positions("cloudformation", "delete-stack") == []
    assert run.positions("cloudformation", "list-stacks") == []
    assert run.changed_nothing_but_the_stack()
    assert run.state["stack"] == status and run.state["cluster"] == "available" and run.state["protected"] is True


def test_cleanup_leaves_a_stack_in_a_state_it_does_not_know(teardown) -> None:
    run = teardown(stack="SOMETHING_NEW")
    result = run.run("cleanup")
    assert result.returncode == 1
    assert f"Skipping '{ROOT_STACK}': its state SOMETHING_NEW is not one this script knows as failed" in result.stdout
    assert f"{ROOT_STACK} (not deleted: state SOMETHING_NEW)" in result.stdout
    assert run.positions("cloudformation", "delete-stack") == [] and run.changed_nothing_but_the_stack()
    assert run.state["stack"] == "SOMETHING_NEW"


def test_which_states_cleanup_deletes(shell: str) -> None:
    """Every state CloudFormation has, by what `cleanup` does with a stack in it."""
    expected = {
        "left, healthy": ["CREATE_COMPLETE", "UPDATE_COMPLETE", "UPDATE_ROLLBACK_COMPLETE", "IMPORT_COMPLETE",
                          "IMPORT_ROLLBACK_COMPLETE"],
        "deleted": ["CREATE_FAILED", "ROLLBACK_COMPLETE", "ROLLBACK_FAILED", "UPDATE_FAILED", "UPDATE_ROLLBACK_FAILED",
                    "IMPORT_ROLLBACK_FAILED", "DELETE_FAILED", "DELETE_IN_PROGRESS", "REVIEW_IN_PROGRESS"],
        # DELETE_COMPLETE is never the state of a stack that is asked for by its name.
        "left, a failure of the run": BUSY + ["DELETE_COMPLETE", "SOMETHING_NEW"],
    }
    lines = ENGINE.read_text().splitlines()
    functions = ""
    for name in ("stack_is_healthy", "cleanup_takes"):
        start = lines.index(f"{name}() {{")
        functions += "\n".join(lines[start: lines.index("}", start) + 1]) + "\n"
    states = [state for group in expected.values() for state in group]
    assert len(states) == len(set(states)) == 24
    script = functions + "".join(
        f'if stack_is_healthy {state}; then echo "{state} left, healthy"; '
        f'elif cleanup_takes {state}; then echo "{state} deleted"; '
        f'else echo "{state} left, a failure of the run"; fi\n' for state in states)
    said = subprocess.run([shell, "-c", script], text=True, capture_output=True, timeout=60)
    assert said.returncode == 0, said.stderr
    found: dict = {}
    for line in said.stdout.splitlines():
        state, _, group = line.partition(" ")
        found.setdefault(group, []).append(state)
    assert found == expected
    # The cleanup branch asks in this order, and leaves what neither function takes.
    engine = ENGINE.read_text()
    healthy = engine.index('      if stack_is_healthy "$STATUS"; then\n        echo "Skipping')
    assert healthy < engine.index('      if ! cleanup_takes "$STATUS"; then') < engine.index('ROOT_ID=$(stack_id "$STACK_NAME")')


def test_a_warning_on_stderr_does_not_change_what_destroy_does(teardown) -> None:
    run = teardown(stderr_noise=True)
    result = run.run()
    state = run.state
    assert result.returncode == 0, result.stdout + result.stderr
    assert state["stack"] == "GONE" and state["cluster"] == "GONE" and state["key"] == "PendingDeletion"
    assert sorted(state["secrets_deleted"]) == sorted([SECRET_A, SECRET_B])


@pytest.mark.parametrize("operation, status", [("destroy", "CREATE_COMPLETE"), ("cleanup", "UPDATE_FAILED")])
def test_a_warning_on_stderr_does_not_reach_the_guardduty_unblock(teardown, operation: str, status: str) -> None:
    # The VPCs, and GuardDuty's endpoint and security group in them, are read with stderr
    # in the capture. The stand-in refuses a filter or an id that holds a word of the warning.
    run = teardown(stack=status, stderr_noise=True, vpcs=["vpc-0aaa1111"])
    result = run.run(operation)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "Removing GuardDuty VPC endpoints and managed security groups in: vpc-0aaa1111\n" in result.stdout
    assert len(run.positions("ec2", "delete-vpc-endpoints")) == 1
    assert len(run.positions("ec2", "delete-security-group")) == 1
    assert run.state["stack"] == "GONE" and run.state["cluster"] == "GONE"


def test_a_stack_that_retains_nothing_is_deleted_as_before(teardown) -> None:
    run = teardown(retains_cluster=False, retained=[])
    result = run.run()
    assert result.returncode == 0, result.stdout + result.stderr
    assert "All 1 stack(s) destroyed." in result.stdout
    assert len(run.positions("cloudformation", "delete-stack")) == 1
    for service in ("docdb", "secretsmanager", "kms"):
        assert run.positions(service) == []


def test_a_delete_that_fails_for_another_reason_removes_no_data(teardown) -> None:
    run = teardown(retains_cluster=False, other_failure=True, retained=[])
    result = run.run()
    assert result.returncode == 1
    assert "ERROR: stack 'test-registry' failed to delete (state DELETE_FAILED)." in result.stdout
    assert "DocumentDBSubnetGroup" in result.stdout
    assert "Waiter StackDeleteComplete failed" in result.stdout
    assert len(run.positions("cloudformation", "delete-stack")) == 1
    for service in ("docdb", "secretsmanager", "kms"):
        assert run.positions(service) == []
    assert run.state["cluster"] == "available" and run.state["protected"] is True


def test_a_delete_call_that_is_rejected_removes_no_data(teardown) -> None:
    # The stack stopped at DELETE_FAILED earlier and keeps its cluster. This run's
    # delete call is refused, so this run deletes nothing: no stack, and no cluster.
    run = teardown(stack="DELETE_FAILED", skipped=True, members=0, delete_outcomes=["REJECTED"])
    result = run.run()
    assert result.returncode == 1
    assert f"{ROOT_STACK} (delete-stack call failed, state DELETE_FAILED)" in result.stdout
    assert run.positions("docdb") == [] and run.changed_nothing_but_the_stack()
    assert run.positions("cloudformation", "wait") == []
    assert run.state["cluster"] == "available" and run.state["protected"] is True


def test_a_stack_that_was_delete_failed_before_the_run_is_finished_in_one_run(teardown) -> None:
    # A delete through CloudFormation alone, or a run that stopped before it removed the cluster.
    run = teardown(stack="DELETE_FAILED", skipped=True, members=0)
    result = run.run()
    state = run.state
    assert result.returncode == 0, result.stdout + result.stderr
    assert len(run.positions("cloudformation", "delete-stack")) == 2
    assert state["stack"] == "GONE" and state["cluster"] == "GONE" and state["key"] == "PendingDeletion"


def test_a_cluster_that_still_has_an_instance_is_left_alone(teardown) -> None:
    run = teardown(instance_survives=True)
    result = run.run()
    assert result.returncode == 1
    assert "still has 1 instance(s)" in result.stdout
    assert run.changed_nothing_but_the_stack()
    assert len(run.positions("cloudformation", "delete-stack")) == 1
    assert run.state["cluster"] == "available" and run.state["protected"] is True


def test_a_cluster_is_removed_only_when_the_delete_ended_delete_failed(teardown) -> None:
    # The waiter gave up while CloudFormation is still deleting: nothing is known yet.
    run = teardown(delete_outcomes=["IN_PROGRESS"])
    result = run.run()
    assert result.returncode == 1
    assert f"{ROOT_STACK} (still DELETE_IN_PROGRESS)" in result.stdout
    assert run.positions("docdb") == []
    assert run.changed_nothing_but_the_stack()
    assert len(run.positions("cloudformation", "delete-stack")) == 1


@pytest.mark.parametrize("reads", ["always", [2, 3, 4]], ids=["no read works", "the read of its state fails"])
def test_a_cluster_that_cannot_be_read_is_not_taken_for_gone(teardown, reads) -> None:
    # [2, 3, 4]: the cluster is seen to exist, and the read of its state, the one
    # before the removal, fails in each of its three tries. The error holds the
    # words "not found", which only DocumentDB's own error may mean.
    run = teardown(failing={"cluster-read": reads})
    result = run.run()
    assert result.returncode == 1
    assert "could not read DocumentDB cluster" in result.stdout + result.stderr
    assert f"DocumentDB cluster '{CLUSTER}' is already gone" not in result.stdout
    assert run.changed_nothing_but_the_stack()
    assert len(run.positions("cloudformation", "delete-stack")) == 1
    assert run.state["stack"] == "DELETE_FAILED" and run.state["cluster"] == "available"


def test_a_cluster_that_is_already_being_deleted_is_waited_for(teardown) -> None:
    # An earlier run asked for the delete and stopped: no second request, which would be refused.
    run = teardown(stack="DELETE_FAILED", skipped=True, members=0, protected=False,
                   cluster="deleting", deleting_reads=3)
    result = run.run()
    state = run.state
    assert result.returncode == 0, result.stdout + result.stderr
    assert "is already being deleted" in result.stdout
    assert run.positions("docdb", "modify-db-cluster") == [] and run.positions("docdb", "delete-db-cluster") == []
    assert len(run.positions("cloudformation", "delete-stack")) == 2
    assert state["stack"] == "GONE" and sorted(state["secrets_deleted"]) == sorted([SECRET_A, SECRET_B])


@pytest.mark.parametrize("answers", [{"busy_answers": 2}, {"protected_answers": 2}])
def test_a_cluster_that_is_busy_for_a_moment_is_asked_again(teardown, answers: dict) -> None:
    run = teardown(**answers)
    result = run.run()
    assert result.returncode == 0, result.stdout + result.stderr
    assert len(run.positions("docdb", "delete-db-cluster")) == 3
    assert run.state["stack"] == "GONE" and run.state["cluster"] == "GONE"


def test_a_cluster_that_stays_busy_is_given_up_after_five_minutes(teardown) -> None:
    run = teardown(busy_answers=1000)
    result = run.run()
    assert result.returncode == 1
    # 15 seconds between two requests, and none after 300 seconds.
    assert len(run.positions("docdb", "delete-db-cluster")) == 21
    assert f"DocumentDB cluster '{CLUSTER}' could not be deleted" in result.stdout
    # The change this run made to the cluster is said, with the way back.
    assert "Its deletion protection is off now" in result.stdout
    assert f"aws docdb modify-db-cluster --db-cluster-identifier {CLUSTER} --deletion-protection" in result.stdout
    assert len(run.positions("cloudformation", "delete-stack")) == 1
    assert run.positions("secretsmanager", "delete-secret") == [] and run.positions("kms", "schedule-key-deletion") == []


def test_a_delete_that_is_refused_for_another_reason_is_not_retried(teardown) -> None:
    run = teardown(failing={"cluster-delete": "always"})
    result = run.run()
    assert result.returncode == 1
    assert len(run.positions("docdb", "delete-db-cluster")) == 1
    assert len(run.positions("cloudformation", "delete-stack")) == 1
    assert run.positions("secretsmanager", "delete-secret") == []


def test_a_cluster_that_is_found_gone_by_its_delete_is_not_a_failed_delete(teardown) -> None:
    # The cluster went between the read of its state and the delete. DocumentDB's own
    # "not found" as the answer to the delete is the end the delete was asked for.
    run = teardown(failing={"cluster-delete-finds-it-gone": [1]})
    result = run.run()
    state = run.state
    assert result.returncode == 0, result.stdout + result.stderr
    assert len(run.positions("docdb", "delete-db-cluster")) == 1
    assert "could not be deleted" not in result.stdout
    assert len(run.positions("cloudformation", "delete-stack")) == 2
    assert state["stack"] == "GONE" and state["cluster"] == "GONE" and state["key"] == "PendingDeletion"
    assert sorted(state["secrets_deleted"]) == sorted([SECRET_A, SECRET_B])


def test_a_cluster_wait_that_can_no_longer_read_does_not_take_the_cluster_for_gone(teardown) -> None:
    run = teardown(failing={"cluster-wait": "always"})
    result = run.run()
    assert result.returncode == 1
    assert "can no longer be read, so it is not confirmed gone" in result.stdout
    # Five reads, not ninety: an error that stays is not waited on for half an hour.
    waits = [call for call in run.calls if call[:2] == ["docdb", "describe-db-clusters"]
             and "DBClusters[0].Status" in call]
    assert len(waits) == 5
    assert len(run.positions("cloudformation", "delete-stack")) == 1
    assert run.positions("secretsmanager", "delete-secret") == [] and run.positions("kms", "schedule-key-deletion") == []


def test_a_cluster_that_does_not_go_is_given_up_after_thirty_minutes(teardown) -> None:
    run = teardown(cluster_never_goes=True)
    result = run.run()
    assert result.returncode == 1
    assert "is not confirmed gone after 30 minutes" in result.stdout
    # A read every 20 seconds, the last one at 1,800 seconds: the time the message names.
    waits = [call for call in run.calls if call[:2] == ["docdb", "describe-db-clusters"]
             and "DBClusters[0].Status" in call]
    assert len(waits) == 91
    assert len(run.positions("cloudformation", "delete-stack")) == 1
    assert run.positions("secretsmanager", "delete-secret") == [] and run.positions("kms", "schedule-key-deletion") == []


# --- The second delete ---------------------------------------------------------------------------------------------

def test_a_second_delete_that_fails_leaves_the_secrets_and_the_key(teardown) -> None:
    run = teardown(delete_outcomes=["AUTO", "FAILED"], reason="DataStack\tEmbedded stack was not successfully deleted: [Other]")
    result = run.run()
    assert result.returncode == 1
    assert "ERROR: stack 'test-registry' failed to delete (state DELETE_FAILED)." in result.stdout
    assert run.state["cluster"] == "GONE"
    assert run.positions("secretsmanager") == [] and run.positions("kms") == []


def test_a_second_delete_that_is_rejected_is_reported_as_a_failed_call(teardown) -> None:
    run = teardown(delete_outcomes=["AUTO", "REJECTED", "AUTO"])
    result = run.run()
    assert result.returncode == 1
    # Not the reason of the first attempt: the cluster that caused it is gone.
    assert f"{ROOT_STACK} (delete-stack call failed, state DELETE_FAILED)" in result.stdout
    assert "failed to delete (state DELETE_FAILED)" not in result.stdout
    assert "DocumentDBSubnetGroup" not in result.stdout
    assert len(run.positions("cloudformation", "wait")) == 1
    assert run.positions("secretsmanager") == [] and run.positions("kms") == []

    # The stack is still there, so a second run deletes it and finishes.
    again = run.run()
    state = run.state
    assert again.returncode == 0, again.stdout + again.stderr
    assert "keeps a DocumentDB cluster" not in again.stdout
    assert state["stack"] == "GONE" and state["key"] == "PendingDeletion"
    assert sorted(state["secrets_deleted"]) == sorted([SECRET_A, SECRET_B])


def test_a_second_delete_that_returns_an_error_after_it_worked_is_read_back(teardown) -> None:
    run = teardown(delete_outcomes=["AUTO", "ERROR_AFTER_DELETE"])
    result = run.run()
    state = run.state
    assert result.returncode == 0, result.stdout + result.stderr
    assert f"delete-stack returned an error, but '{ROOT_STACK}' is gone." in result.stdout
    assert sorted(state["secrets_deleted"]) == sorted([SECRET_A, SECRET_B]) and state["key"] == "PendingDeletion"


def test_a_waiter_that_fails_after_the_stack_went_is_read_back(teardown) -> None:
    # The second wait returns an error (it gave up, or its last read failed) although the delete worked.
    run = teardown(failing={"wait": [2]})
    result = run.run()
    state = run.state
    assert result.returncode == 0, result.stdout + result.stderr
    assert f"Stack '{ROOT_STACK}' is confirmed gone despite the waiter error." in result.stdout
    assert "All 1 stack(s) destroyed." in result.stdout
    assert sorted(state["secrets_deleted"]) == sorted([SECRET_A, SECRET_B]) and state["key"] == "PendingDeletion"


@pytest.mark.parametrize("second", ["IN_PROGRESS", "ERROR_AFTER_START"])
def test_a_rerun_finishes_a_teardown_whose_second_delete_was_not_seen_to_end(teardown, second: str) -> None:
    run = teardown(delete_outcomes=["AUTO", second])
    result = run.run()
    assert result.returncode == 1
    assert f"{ROOT_STACK} (still DELETE_IN_PROGRESS)" in result.stdout
    assert run.state["cluster"] == "GONE"
    assert run.positions("secretsmanager") == [] and run.positions("kms") == []

    # The cluster is gone, so CloudFormation finishes alone. The stack is absent
    # for the second run, and the secrets, whose names fail the next deploy, are not.
    run.cloudformation_finishes_alone()
    again = run.run()
    state = run.state
    assert again.returncode == 0, again.stdout + again.stderr
    assert f"Stack '{ROOT_STACK}' does not exist -- already gone." in again.stdout
    assert run.positions("cloudformation", "delete-stack") == []
    assert sorted(state["secrets_deleted"]) == sorted([SECRET_A, SECRET_B]) and state["secrets"] == []
    # The key is named and left: one whose scheduled deletion was cancelled to keep a snapshot looks the same.
    assert run.positions("kms", "schedule-key-deletion") == [] and state["key"] == "Enabled"
    assert f"aws kms schedule-key-deletion --key-id {KEY} --pending-window-in-days 30" in again.stdout


# --- A stack that is absent when the run starts --------------------------------------------------------------------------

@pytest.mark.parametrize("operation", ["destroy", "cleanup"])
def test_an_absent_stack_gets_the_secrets_of_its_last_delete_removed(teardown, operation: str) -> None:
    run = teardown(**left_by_an_earlier_run())
    result = run.run(operation)
    state = run.state
    assert result.returncode == 0, result.stdout + result.stderr
    assert run.positions("cloudformation", "delete-stack") == []
    assert sorted(state["secrets_deleted"]) == sorted([SECRET_A, SECRET_B])
    assert run.positions("kms", "schedule-key-deletion") == []
    assert f"Stack '{ROOT_STACK}' is already gone. Of what the stacks that were deleted last under this name" in result.stdout
    # The stacks deleted under the name, by their ids, the newest first, each once, and
    # the stacks nested in them. A nested stack is no stack of the name, although its
    # name begins with it, and neither is a stack of another name.
    assert run.listed() == [ROOT_ID, OLDER_ROOT_ID, DATA_ID, OLDER_DATA_ID]
    assert len(run.positions("cloudformation", "list-stack-resources")) == 4
    assert len(run.positions("cloudformation", "list-stacks")) == 1
    # The last line counts stacks; this one says that the run did something.
    assert "Of what an earlier teardown left behind, 2 secret(s) were deleted in this run" in result.stdout


def test_an_absent_stack_whose_cluster_exists_keeps_everything(teardown) -> None:
    # The stack was deleted while its cluster was kept (by hand, with retained resources),
    # or a newer cluster carries the name. Either way it is not this run's to delete.
    run = teardown(**left_by_an_earlier_run(cluster="available", protected=True))
    result = run.run()
    assert result.returncode == 1
    assert run.changed_nothing_but_the_stack()
    assert f"DocumentDB cluster '{CLUSTER}' (DocumentDBCluster) exists and is left in place" in result.stdout
    # Both deleted stacks report a cluster of this name. It is one cluster, and is named once.
    assert result.stdout.count("exists and is left in place") == 1
    assert (f"aws docdb delete-db-cluster --db-cluster-identifier {CLUSTER} --skip-final-snapshot --region {REGION}"
            in result.stdout)
    for secret in (SECRET_A, SECRET_B):
        assert (f"aws secretsmanager delete-secret --secret-id {secret} --force-delete-without-recovery"
                f" --region {REGION}") in result.stdout
    assert "With the cluster gone, run" in result.stdout
    assert "an earlier teardown left behind" not in result.stdout
    assert run.state["cluster"] == "available" and run.state["protected"] is True


def test_one_cluster_that_is_gone_does_not_release_what_another_cluster_keeps(teardown) -> None:
    # Two kept clusters are outside the Workshop's templates. The rule is the same: every one of them.
    second = ["AWS::DocDB::DBCluster", "test-registry-docdb-2", "SecondCluster"]
    rows = RETAINED[:2] + [second] + RETAINED[2:]
    run = teardown(**left_by_an_earlier_run(cluster="available", protected=True, retained=rows,
                                            other_clusters_gone=["test-registry-docdb-2"]))
    result = run.run()
    assert result.returncode == 1
    assert run.changed_nothing_but_the_stack()
    assert "With the cluster gone, run" in result.stdout


def test_an_absent_stack_whose_cluster_cannot_be_read_keeps_everything(teardown) -> None:
    run = teardown(**left_by_an_earlier_run(failing={"cluster-read": "always"}))
    result = run.run()
    assert result.returncode == 1
    assert run.changed_nothing_but_the_stack()
    assert "still exists could not be read" in result.stdout


def test_an_absent_stack_that_retained_another_type_is_told_and_does_not_fail_every_later_run(teardown) -> None:
    # Whether that resource still exists is not checked, so it cannot be what fails a run for ever.
    bucket = ["AWS::S3::Bucket", "test-registry-archive", "ArchiveBucket"]
    run = teardown(**left_by_an_earlier_run(retained=RETAINED + [bucket]))
    result = run.run()
    assert result.returncode == 0, result.stdout + result.stderr
    assert ("Not checked, and yours to delete if it still exists: "
            "AWS::S3::Bucket test-registry-archive (ArchiveBucket)") in result.stdout
    assert sorted(run.state["secrets_deleted"]) == sorted([SECRET_A, SECRET_B])
    assert run.positions("s3") == [] and run.positions("s3api", "delete-bucket") == []


@pytest.mark.parametrize("key", ["PendingDeletion", "GONE"])
def test_an_absent_stack_with_nothing_left_is_passed_over_quietly(teardown, key: str) -> None:
    # Not said again by every later run: the secrets are gone and the key is scheduled, or gone.
    run = teardown(**left_by_an_earlier_run(secrets=[], key=key))
    result = run.run()
    assert result.returncode == 0, result.stdout + result.stderr
    assert "Nothing to destroy" in result.stdout
    assert "is already gone. Of what" not in result.stdout and "Encryption key" not in result.stdout
    assert "an earlier teardown left behind" not in result.stdout
    assert run.changed_nothing_but_the_stack()


def earlier_root(number: int) -> str:
    return f"arn:aws:cloudformation:{REGION}:{ACCOUNT}:stack/{ROOT_STACK}/9999000{number}"


@pytest.mark.parametrize("later", [2, 3], ids=["the third from last is read", "the fourth from last is not"])
def test_the_three_stacks_deleted_last_under_the_name_are_read(teardown, later: int) -> None:
    # A teardown left two secrets. Deploys failed on their names, and each failed stack was
    # deleted in the console: it retained nothing and now stands in front. The list comes
    # oldest first here; no order is promised.
    older = older_stack(secrets_exist=True, key="GONE")
    older["earlier"].update({earlier_root(number): [] for number in range(1, later + 1)})
    deleted = [["2026-11-01T08:00:00.000000+00:00", OLDER_ROOT_ID, ROOT_STACK]]
    deleted += [[f"2026-11-0{number + 1}T08:00:00+00:00", earlier_root(number), ROOT_STACK]
                for number in range(1, later + 1)]
    run = teardown(stack="GONE", cluster="GONE", members=0, retained=[], deleted_stacks=deleted, **older)
    result = run.run()
    assert result.returncode == 0, result.stdout + result.stderr
    if later == 2:
        assert run.listed() == [earlier_root(2), earlier_root(1), OLDER_ROOT_ID, OLDER_DATA_ID]
        assert sorted(run.state["secrets_deleted"]) == sorted([OLDER_SECRET_A, OLDER_SECRET_B])
    else:
        assert run.listed() == [earlier_root(3), earlier_root(2), earlier_root(1)]
        assert run.state["secrets_deleted"] == []


def test_an_absent_stack_that_was_never_deleted_here_asks_for_nothing_more(teardown) -> None:
    run = teardown(stack="GONE", deleted_stacks=[])
    result = run.run()
    assert result.returncode == 0, result.stdout + result.stderr
    assert "Nothing to destroy" in result.stdout
    assert run.positions("cloudformation", "list-stack-resources") == []
    for service in ("docdb", "secretsmanager", "kms"):
        assert run.positions(service) == []


def test_a_list_of_deleted_stacks_that_cannot_be_read_is_not_an_all_clear(teardown) -> None:
    run = teardown(**left_by_an_earlier_run(failing={"list-stacks": "always"}))
    result = run.run()
    assert result.returncode == 1
    assert len(run.positions("cloudformation", "list-stacks")) == 3
    assert "the list of deleted stacks could not be read" in result.stdout
    assert run.changed_nothing_but_the_stack()


def test_what_an_absent_stack_retained_that_cannot_be_read_fails_the_run_and_a_rerun_reads_again(teardown) -> None:
    # No all-clear after a read that failed: the two secrets are still there.
    run = teardown(**left_by_an_earlier_run(failing={"list-data": "always"}))
    result = run.run()
    assert result.returncode == 1
    assert "Nothing to destroy" not in result.stdout
    assert "Nothing of it is removed in this run." in result.stdout
    assert f"aws cloudformation list-stack-resources --stack-name {DATA_ID}" in result.stdout
    assert f"{ROOT_STACK} is deleted, but what its templates retain could not be read" in result.stdout
    assert run.changed_nothing_but_the_stack() and run.state["secrets"] == [SECRET_A, SECRET_B]

    run.change(failing={})
    again = run.run()
    assert again.returncode == 0, again.stdout + again.stderr
    assert sorted(run.state["secrets_deleted"]) == sorted([SECRET_A, SECRET_B])


# --- Reads that fail ---------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("operation, status", [("destroy", "CREATE_COMPLETE"), ("cleanup", "UPDATE_FAILED")])
def test_a_stack_whose_id_cannot_be_read_is_not_deleted(teardown, operation: str, status: str) -> None:
    run = teardown(stack=status, failing={"stack-id": "always"})
    result = run.run(operation)
    assert result.returncode == 1
    assert f"{ROOT_STACK} (not deleted: its id could not be read)" in result.stdout
    assert run.positions("cloudformation", "delete-stack") == []
    assert run.changed_nothing_but_the_stack()
    assert run.state["stack"] == status


def test_a_read_that_fails_once_or_twice_is_tried_again(teardown) -> None:
    run = teardown(failing={"stack-id": [1], "list-root": [1], "list-data": [1, 3],
                            "cluster-read": [1, 2, 4], "secret-read": [1, 2], "key-read": [1, 2]})
    result = run.run()
    state = run.state
    assert result.returncode == 0, result.stdout + result.stderr
    assert "WARNING" not in result.stdout + result.stderr
    assert state["stack"] == "GONE" and state["key"] == "PendingDeletion"
    assert sorted(state["secrets_deleted"]) == sorted([SECRET_A, SECRET_B])


def test_a_list_of_deleted_stacks_that_fails_once_is_read_again(teardown) -> None:
    run = teardown(**left_by_an_earlier_run(failing={"list-stacks": [1], "list-earlier": [1]}))
    result = run.run()
    assert result.returncode == 0, result.stdout + result.stderr
    assert len(run.positions("cloudformation", "list-stacks")) == 2
    assert sorted(run.state["secrets_deleted"]) == sorted([SECRET_A, SECRET_B])


@pytest.mark.parametrize("operation", ["destroy", "cleanup"])
def test_a_stack_whose_state_cannot_be_read_is_left_alone(teardown, operation: str) -> None:
    # The sign-in has run out. The error holds the words "does not exist" and says nothing
    # about the stack: it is not absent, and it is not failed.
    run = teardown(failing={"stack-status": [1]})
    result = run.run(operation)
    assert result.returncode == 1
    assert f"{ROOT_STACK} (state could not be read)" in result.stdout
    for words in ("does not exist -- already gone", "Nothing to destroy", "cleaning up", "Deleting stack"):
        assert words not in result.stdout
    assert run.positions("cloudformation", "delete-stack") == [] and run.changed_nothing_but_the_stack()
    assert run.positions("cloudformation", "list-stacks") == [] and run.listed() == []
    assert run.state["stack"] == "CREATE_COMPLETE" and run.state["cluster"] == "available"


def test_a_cluster_that_cannot_be_read_once_the_stack_is_gone_leaves_the_key_to_its_owner(teardown) -> None:
    # The third read of the cluster in a run is the one after the stack went. It fails in each of its three tries.
    run = teardown(failing={"cluster-read": [3, 4, 5]})
    result = run.run()
    assert result.returncode == 1
    assert run.state["stack"] == "GONE" and run.state["cluster"] == "GONE"
    assert run.positions("secretsmanager", "delete-secret") == [] and run.positions("kms", "schedule-key-deletion") == []
    assert "still exists could not be read" in result.stdout
    # A second run deletes the secrets. No later run schedules the key, and both lines say so.
    assert "No later run schedules it." in result.stdout
    assert f"aws kms schedule-key-deletion --key-id {KEY} --pending-window-in-days 30 --region {REGION}" in result.stdout
    assert ("what is named above as yours is yours to finish (a command is printed where there is one), and "
            in result.stdout)
    assert "retries the rest when you run it again" in result.stdout

    again = run.run()
    assert again.returncode == 0, again.stdout + again.stderr
    assert sorted(run.state["secrets_deleted"]) == sorted([SECRET_A, SECRET_B])
    assert run.positions("kms", "schedule-key-deletion") == [] and run.state["key"] == "Enabled"
    assert f"Encryption key {KEY} (DocumentDBKmsKey) is not scheduled for deletion, and this run leaves it" in again.stdout


def test_what_a_stack_retains_that_cannot_be_read_fails_the_run_and_a_rerun_reads_again(teardown) -> None:
    # The cluster went in an earlier run, so this delete succeeds at once; then the list cannot be read.
    run = teardown(cluster="GONE", protected=False, members=0, failing={"list-data": "always"})
    result = run.run()
    assert result.returncode == 1
    assert run.state["stack"] == "GONE"
    assert "could not be read" in result.stdout
    assert f"aws cloudformation list-stack-resources --stack-name {DATA_ID}" in result.stdout
    assert "All 1 stack(s) destroyed." not in result.stdout
    # What the next run does and what it leaves to the reader, as the failure line says it.
    assert (f"{ROOT_STACK} is deleted, but what its templates retain could not be read, so none of it was removed; "
            f"run '{ENGINE} destroy' again: it reads the list again, deletes the secrets, and names a cluster or a "
            "key that is left, with the command for each") in result.stdout
    assert run.positions("secretsmanager") == [] and run.positions("kms") == []

    run.change(failing={})
    again = run.run()
    assert again.returncode == 0, again.stdout + again.stderr
    assert sorted(run.state["secrets_deleted"]) == sorted([SECRET_A, SECRET_B])


def test_what_a_failed_delete_retains_that_cannot_be_read_removes_nothing(teardown) -> None:
    run = teardown(failing={"list-data": "always"})
    result = run.run()
    assert result.returncode == 1
    assert "could not be read" in result.stdout
    assert run.changed_nothing_but_the_stack()
    assert len(run.positions("cloudformation", "delete-stack")) == 1
    assert run.state["stack"] == "DELETE_FAILED"


# --- What is left once the stack is gone -----------------------------------------------------------------------------------

def test_a_retained_resource_of_another_type_is_named_and_left(teardown) -> None:
    bucket = ["AWS::S3::Bucket", "test-registry-archive", "ArchiveBucket"]
    run = teardown(retained=RETAINED + [bucket])
    result = run.run()
    state = run.state
    assert result.returncode == 1
    assert "Left in place, and yours to delete: AWS::S3::Bucket test-registry-archive (ArchiveBucket)" in result.stdout
    assert "not everything its templates retain is removed" in result.stdout
    # No command is printed for a type the engine does not know, and the line does not promise one.
    assert "what is named above is yours to finish (a command is printed where there is one)" in result.stdout
    # The stack itself is gone and what the engine knows how to remove is removed.
    assert state["stack"] == "GONE" and state["cluster"] == "GONE"
    assert sorted(state["secrets_deleted"]) == sorted([SECRET_A, SECRET_B])
    assert run.positions("s3") == [] and run.positions("s3api", "delete-bucket") == []


def test_a_row_without_a_physical_id_is_never_used_as_an_identifier(teardown) -> None:
    # A retained resource whose create did not get as far as an id.
    rows = [
        ["AWS::SecretsManager::Secret", "None", "DocumentDBAutoPassword"],
        ["AWS::SecretsManager::Secret", "", "DocumentDBCredentialsSecret"],
        ["AWS::DocDB::DBCluster", "", "DocumentDBCluster"],
        ["AWS::KMS::Key", KEY, "DocumentDBKmsKey"],
    ]
    # And a nested stack that never got an id: it is not asked for its resources.
    run = teardown(retains_cluster=False, retained=rows, cluster="GONE", members=0, nested_without_id=True)
    result = run.run()
    assert result.returncode == 0, result.stdout + result.stderr
    # The stand-in refuses a stack, cluster, secret or key id it does not know.
    assert run.positions("docdb") == [] and run.positions("secretsmanager") == []
    assert run.listed() == [ROOT_ID, DATA_ID]
    assert run.state["key"] == "PendingDeletion"


def test_a_secret_or_a_key_that_is_not_reported_by_its_identifier_is_named_and_left(teardown) -> None:
    # CloudFormation reports a retained secret by its ARN and a key by its id. A row that
    # holds something else is named, and is not handed to a command.
    odd_secret, odd_key = "test/documentdb/credentials", "alias/test documentdb"
    rows = [
        ["AWS::SecretsManager::Secret", odd_secret, "DocumentDBCredentialsSecret"],
        ["AWS::DocDB::DBCluster", CLUSTER, "DocumentDBCluster"],
        ["AWS::SecretsManager::Secret", SECRET_A, "DocumentDBAutoPassword"],
        ["AWS::KMS::Key", odd_key, "DocumentDBKmsKey"],
    ]
    run = teardown(retained=rows)
    result = run.run()
    state = run.state
    assert result.returncode == 1
    assert f"yours to delete: secret '{odd_secret}' (DocumentDBCredentialsSecret)" in result.stdout
    assert f"yours to delete: encryption key '{odd_key}' (DocumentDBKmsKey)" in result.stdout
    assert "is yours to finish" in result.stdout and "retries" not in result.stdout
    assert not [call for call in run.calls if odd_secret in call or odd_key in call]
    assert run.positions("kms") == []
    # What is reported as it should be is removed all the same.
    assert state["stack"] == "GONE" and state["cluster"] == "GONE" and state["secrets_deleted"] == [SECRET_A]


def test_a_cluster_is_removed_before_the_secrets_and_the_key_when_the_stack_went_first(teardown) -> None:
    # CloudFormation lists a secret before the cluster. The stand-in ends the run
    # if a secret or the key goes while the cluster exists.
    run = teardown(retains_cluster=False, members=0)
    result = run.run()
    state = run.state
    assert result.returncode == 0, result.stdout + result.stderr
    assert len(run.positions("cloudformation", "delete-stack")) == 1
    remove = run.positions("docdb", "delete-db-cluster")
    assert len(remove) == 1 and remove[0] < min(run.positions("secretsmanager", "delete-secret"))
    assert state["cluster"] == "GONE" and state["key"] == "PendingDeletion"
    assert sorted(state["secrets_deleted"]) == sorted([SECRET_A, SECRET_B])


def test_a_cluster_that_cannot_be_removed_keeps_its_secrets_and_its_key(teardown) -> None:
    run = teardown(retains_cluster=False, members=0, failing={"cluster-delete": "always"})
    result = run.run()
    state = run.state
    assert result.returncode == 1
    assert state["stack"] == "GONE" and state["cluster"] == "available"
    assert run.positions("secretsmanager", "delete-secret") == [] and run.positions("kms", "schedule-key-deletion") == []
    assert f"aws docdb delete-db-cluster --db-cluster-identifier {CLUSTER} --skip-final-snapshot" in result.stdout
    assert f"aws kms schedule-key-deletion --key-id {KEY} --pending-window-in-days 30" in result.stdout
    assert "is yours to finish" in result.stdout


@pytest.mark.parametrize("key", ["PendingDeletion", "GONE"], ids=["its key is already scheduled", "its key is already gone"])
def test_a_cluster_that_cannot_be_removed_fails_the_run_whatever_became_of_its_key(teardown, key: str) -> None:
    # Without a key to schedule, nothing but the cluster itself says that something is left.
    run = teardown(retains_cluster=False, members=0, key=key, failing={"cluster-delete": "always"})
    result = run.run()
    state = run.state
    assert result.returncode == 1, result.stdout + result.stderr
    assert state["stack"] == "GONE" and state["cluster"] == "available"
    assert run.positions("secretsmanager", "delete-secret") == [] and run.positions("kms", "schedule-key-deletion") == []
    assert f"aws docdb delete-db-cluster --db-cluster-identifier {CLUSTER} --skip-final-snapshot" in result.stdout
    assert "Left in place while the cluster is not confirmed gone: secret" in result.stdout
    assert "is yours to finish" in result.stdout


def test_a_cluster_whose_protection_cannot_be_switched_off_is_left_alone(teardown) -> None:
    run = teardown(failing={"cluster-modify": "always"})
    result = run.run()
    assert result.returncode == 1
    assert f"deletion protection of '{CLUSTER}' could not be switched off" in result.stdout
    assert run.positions("docdb", "delete-db-cluster") == []
    assert len(run.positions("cloudformation", "delete-stack")) == 1
    assert run.positions("secretsmanager", "delete-secret") == [] and run.positions("kms", "schedule-key-deletion") == []
    state = run.state
    assert state["stack"] == "DELETE_FAILED" and state["cluster"] == "available" and state["protected"] is True


@pytest.mark.parametrize("noise", [False, True], ids=["a bare answer", "a warning on stderr with the answer"])
def test_a_key_that_is_already_scheduled_is_not_scheduled_again(teardown, noise: bool) -> None:
    run = teardown(key="PendingDeletion", stderr_noise=noise)
    result = run.run()
    assert result.returncode == 0, result.stdout + result.stderr
    assert run.positions("kms", "schedule-key-deletion") == []
    assert "is already scheduled for deletion" in result.stdout


def test_a_key_whose_replicas_are_being_deleted_first_counts_as_scheduled(teardown) -> None:
    # The state of a multi-Region primary key that is scheduled while it has replicas.
    run = teardown(key="PendingReplicaDeletion")
    result = run.run()
    assert result.returncode == 0, result.stdout + result.stderr
    assert run.positions("kms", "schedule-key-deletion") == []
    assert f"Encryption key {KEY} (DocumentDBKmsKey) is already scheduled for deletion." in result.stdout


def test_a_secret_and_a_key_that_are_already_gone_are_not_asked_for_again(teardown) -> None:
    run = teardown(secrets=[SECRET_B], key="GONE")
    result = run.run()
    assert result.returncode == 0, result.stdout + result.stderr
    assert run.state["secrets_deleted"] == [SECRET_B]
    assert "auto-password-AbCdEf (DocumentDBAutoPassword) is already gone." in result.stdout
    assert f"Encryption key {KEY} (DocumentDBKmsKey) is already gone." in result.stdout
    assert run.positions("kms", "schedule-key-deletion") == []
    # "Not found" is an answer and no failed read: it is asked for once, not three times.
    assert len([call for call in run.calls if call[:2] == ["secretsmanager", "describe-secret"] and SECRET_A in call]) == 1
    assert len(run.positions("kms", "describe-key")) == 1


def test_a_secret_that_cannot_be_deleted_fails_the_run_and_a_rerun_deletes_it(teardown) -> None:
    run = teardown(failing={"secret-delete": "always"})
    result = run.run()
    state = run.state
    assert result.returncode == 1
    assert state["stack"] == "GONE" and state["cluster"] == "GONE"
    for secret in (SECRET_A, SECRET_B):
        command = f"aws secretsmanager delete-secret --secret-id {secret} --force-delete-without-recovery"
        assert command in result.stdout
    assert "retries it when you run it again" in result.stdout
    # One failure does not stop the rest: the key is still scheduled.
    assert state["key"] == "PendingDeletion"

    run.change(failing={})
    again = run.run()
    assert again.returncode == 0, again.stdout + again.stderr
    assert sorted(run.state["secrets_deleted"]) == sorted([SECRET_A, SECRET_B])


def test_a_secret_that_cannot_be_read_fails_the_run_and_a_rerun_deletes_it(teardown) -> None:
    run = teardown(failing={"secret-read": "always"})
    result = run.run()
    assert result.returncode == 1
    assert "could not read secret" in result.stdout
    assert "retries it when you run it again" in result.stdout
    # Three tries for each of the two, and no delete of a secret that was not read.
    assert len(run.positions("secretsmanager", "describe-secret")) == 6
    assert run.positions("secretsmanager", "delete-secret") == []
    assert run.state["key"] == "PendingDeletion"

    run.change(failing={})
    again = run.run()
    assert again.returncode == 0, again.stdout + again.stderr
    assert sorted(run.state["secrets_deleted"]) == sorted([SECRET_A, SECRET_B])


def test_a_key_that_cannot_be_read_fails_the_run_that_deleted_its_stack_and_no_later_one(teardown) -> None:
    run = teardown(failing={"key-read": "always"})
    result = run.run()
    command = f"aws kms schedule-key-deletion --key-id {KEY} --pending-window-in-days 30 --region {REGION}"
    assert result.returncode == 1
    assert f"could not read encryption key {KEY} (DocumentDBKmsKey)" in result.stdout and command in result.stdout
    assert "is yours to finish" in result.stdout and "retries" not in result.stdout
    assert len(run.positions("kms", "describe-key")) == 3 and run.positions("kms", "schedule-key-deletion") == []
    assert sorted(run.state["secrets_deleted"]) == sorted([SECRET_A, SECRET_B])

    # For a stack that is already gone no key is scheduled in any case. The key is
    # named again, with its command, and that does not fail every later run.
    again = run.run()
    assert again.returncode == 0, again.stdout + again.stderr
    assert f"could not read encryption key {KEY} (DocumentDBKmsKey)" in again.stdout and command in again.stdout
    assert run.positions("kms", "schedule-key-deletion") == []


def test_a_key_whose_state_is_not_a_word_is_left_and_fails_the_run_that_deleted_its_stack(teardown) -> None:
    # The read worked, and what it printed is no key state. The key is not scheduled on a guess.
    run = teardown(key="")
    result = run.run()
    command = f"aws kms schedule-key-deletion --key-id {KEY} --pending-window-in-days 30 --region {REGION}"
    assert result.returncode == 1
    assert (f"the state of encryption key {KEY} (DocumentDBKmsKey) could not be read; it is left in place."
            in result.stdout) and command in result.stdout
    assert "is yours to finish" in result.stdout and "retries" not in result.stdout
    assert run.positions("kms", "schedule-key-deletion") == []
    assert sorted(run.state["secrets_deleted"]) == sorted([SECRET_A, SECRET_B])

    # As for a key that could not be read: named again by a later run, which does not fail for it.
    again = run.run()
    assert again.returncode == 0, again.stdout + again.stderr
    assert f"the state of encryption key {KEY} (DocumentDBKmsKey) could not be read" in again.stdout
    assert command in again.stdout and run.positions("kms", "schedule-key-deletion") == []


def test_a_key_that_cannot_be_scheduled_fails_the_run_with_the_command_to_finish(teardown) -> None:
    run = teardown(failing={"key-schedule": "always"})
    result = run.run()
    state = run.state
    assert result.returncode == 1
    assert f"aws kms schedule-key-deletion --key-id {KEY} --pending-window-in-days 30" in result.stdout
    # A later run schedules no key, so this is not called a retry.
    assert "is yours to finish" in result.stdout and "retries" not in result.stdout
    assert sorted(state["secrets_deleted"]) == sorted([SECRET_A, SECRET_B])
    assert state["key"] == "Enabled"


# --- A stack that had failed: the stacks deleted before it ------------------------------------------------------------

def failed_on_what_an_earlier_teardown_left(**changes: object) -> dict:
    """A deploy that ran into the two secrets an earlier teardown left behind. The failed stack has
    its own key and never had a cluster or a secret: CloudFormation reports those without an id."""
    state: dict = {
        "stack": "CREATE_FAILED", "retains_cluster": False, "cluster": "GONE", "protected": False, "members": 0,
        "retained": [
            ["AWS::SecretsManager::Secret", "None", "DocumentDBAutoPassword"],
            ["AWS::DocDB::DBCluster", "None", "DocumentDBCluster"],
            ["AWS::SecretsManager::Secret", "None", "DocumentDBCredentialsSecret"],
            ["AWS::KMS::Key", KEY, "DocumentDBKmsKey"],
        ],
        "deleted_stacks": [
            ["2026-12-01T08:00:00.000000+00:00", OLDER_ROOT_ID, ROOT_STACK],
            ["2026-12-01T07:59:00.000000+00:00", OLDER_DATA_ID, f"{ROOT_STACK}-DataStack-ZZZZ"],
        ],
    }
    state.update(older_stack(secrets_exist=True, key="Enabled"))
    state.update(changes)
    return state


@pytest.mark.parametrize("operation, status", [("cleanup", "CREATE_FAILED"), ("destroy", "CREATE_FAILED"),
                                               ("cleanup", "ROLLBACK_COMPLETE")])
def test_a_failed_stack_gets_what_the_stacks_before_it_left_removed(teardown, operation: str, status: str) -> None:
    run = teardown(**failed_on_what_an_earlier_teardown_left(stack=status))
    result = run.run(operation)
    state = run.state
    assert result.returncode == 0, result.stdout + result.stderr
    assert state["stack"] == "GONE" and len(run.positions("cloudformation", "delete-stack")) == 1
    # Of its own, the failed stack kept a key.
    assert state["key"] == "PendingDeletion"
    # The secrets its deploy failed on, by the ARNs the earlier stack reports. Without
    # this the next deploy fails on the same names, and so does the one after `cleanup`.
    assert sorted(state["secrets_deleted"]) == sorted([OLDER_SECRET_A, OLDER_SECRET_B]) and state["secrets"] == []
    assert (f"Stack '{ROOT_STACK}' had failed, and a deploy can fail on what an earlier teardown left behind."
            in result.stdout)
    assert "Of what an earlier teardown left behind, 2 secret(s) were deleted in this run" in result.stdout
    # The earlier stack's key is named and left, as for a stack that was gone when the run started.
    assert f"Encryption key {OLDER_KEY} (DocumentDBKmsKey) is not scheduled for deletion" in result.stdout
    assert state["other_keys"][OLDER_KEY] == "Enabled"
    # The stack this run deleted is in the list of deleted stacks by now. It is left out:
    # two lists for it and its nested stack, two for the earlier stack and its nested stack.
    assert run.listed() == [ROOT_ID, DATA_ID, OLDER_ROOT_ID, OLDER_DATA_ID]
    assert len(run.positions("cloudformation", "list-stack-resources")) == 4
    assert len(run.positions("cloudformation", "list-stacks")) == 1


def test_a_failed_stack_whose_own_cluster_is_left_is_not_looked_behind_in_this_run(teardown) -> None:
    # The earlier stack reports a cluster of the same name, and that name is taken by the
    # cluster this run could not remove: the next run looks, once that cluster is gone.
    run = teardown(**failed_on_what_an_earlier_teardown_left(
        stack="UPDATE_FAILED", retained=RETAINED, cluster="available", protected=False,
        failing={"cluster-delete": "always"}))
    result = run.run("cleanup")
    assert result.returncode == 1
    assert run.state["stack"] == "GONE" and run.state["cluster"] == "available"
    assert run.positions("cloudformation", "list-stacks") == [] and run.listed() == [ROOT_ID, DATA_ID]
    assert run.positions("secretsmanager", "delete-secret") == []
    assert "had failed, and a deploy can fail" not in result.stdout


def test_a_failed_stack_that_retained_nothing_is_looked_behind_all_the_same(teardown) -> None:
    """The deploy failed before its data stack made anything that a template retains, so
    CloudFormation reports no row of the failed stack as kept. What the stack before it
    left is in the way of the next deploy all the same."""
    run = teardown(**failed_on_what_an_earlier_teardown_left(retained=[]))
    result = run.run("cleanup")
    state = run.state
    assert result.returncode == 0, result.stdout + result.stderr
    assert state["stack"] == "GONE" and len(run.positions("cloudformation", "delete-stack")) == 1
    assert sorted(state["secrets_deleted"]) == sorted([OLDER_SECRET_A, OLDER_SECRET_B]) and state["secrets"] == []
    assert (f"Stack '{ROOT_STACK}' had failed, and a deploy can fail on what an earlier teardown left behind."
            in result.stdout)
    assert "Of what an earlier teardown left behind, 2 secret(s) were deleted in this run" in result.stdout
    # The failed stack kept no key, and the key of the earlier stack is named and left.
    assert run.positions("kms", "schedule-key-deletion") == []
    assert f"Encryption key {OLDER_KEY} (DocumentDBKmsKey) is not scheduled for deletion" in result.stdout
    assert run.listed() == [ROOT_ID, DATA_ID, OLDER_ROOT_ID, OLDER_DATA_ID]


def test_a_failed_stack_whose_own_list_cannot_be_read_is_not_looked_behind_in_this_run(teardown) -> None:
    """What the failed stack itself retains is not known, a cluster of its own included. The
    run does not go on to the stacks before it: it fails, and the next run reads both."""
    run = teardown(**failed_on_what_an_earlier_teardown_left(failing={"list-data": "always"}))
    result = run.run("cleanup")
    state = run.state
    assert result.returncode == 1
    assert state["stack"] == "GONE"
    assert "Nothing of it is removed in this run." in result.stdout
    assert f"{ROOT_STACK} is deleted, but what its templates retain could not be read" in result.stdout
    assert run.positions("cloudformation", "list-stacks") == [] and run.listed() == [ROOT_ID, DATA_ID]
    assert run.changed_nothing_but_the_stack()
    assert state["secrets"] == [OLDER_SECRET_A, OLDER_SECRET_B] and state["key"] == "Enabled"
    assert "had failed, and a deploy can fail" not in result.stdout

    # The stack is absent for the next run. It reads what that stack and the one before
    # it retained, deletes the secrets, and names the two keys.
    run.change(failing={})
    again = run.run("cleanup")
    assert again.returncode == 0, again.stdout + again.stderr
    assert sorted(run.state["secrets_deleted"]) == sorted([OLDER_SECRET_A, OLDER_SECRET_B])
    assert run.positions("kms", "schedule-key-deletion") == [] and run.state["key"] == "Enabled"
    for key in (KEY, OLDER_KEY):
        assert f"Encryption key {key} (DocumentDBKmsKey) is not scheduled for deletion" in again.stdout


@pytest.mark.parametrize("members", [1, 0], ids=["the cluster has an instance", "the cluster has no instance"])
def test_a_failed_stack_leaves_the_cluster_that_an_earlier_stack_kept_and_what_belongs_to_it(
        teardown, members: int) -> None:
    """The earlier stack was deleted with its data kept on purpose, a deploy then failed on the
    names that were taken, and `cleanup` deletes the failed stack. The cluster is not this run's
    to delete, and its secrets and its key are in use. A stack delete leaves a kept cluster
    without an instance, and nothing but the rule holds the run back from such a cluster: the
    stand-in refuses a change of it."""
    run = teardown(**failed_on_what_an_earlier_teardown_left(
        cluster="available", protected=True, members=members, cluster_kept_by="an earlier stack"))
    result = run.run("cleanup")
    state = run.state
    assert result.returncode == 1
    # Of its own, the failed stack kept a key, and that one is scheduled.
    assert state["stack"] == "GONE" and state["key"] == "PendingDeletion"
    assert (f"Stack '{ROOT_STACK}' had failed, and a deploy can fail on what an earlier teardown left behind."
            in result.stdout)
    # The cluster keeps its deletion protection and is named with the commands for it.
    assert run.positions("docdb", "modify-db-cluster") == [] and run.positions("docdb", "delete-db-cluster") == []
    assert state["cluster"] == "available" and state["protected"] is True
    assert f"DocumentDB cluster '{CLUSTER}' (DocumentDBCluster) exists and is left in place" in result.stdout
    assert (f"aws docdb delete-db-cluster --db-cluster-identifier {CLUSTER} --skip-final-snapshot --region {REGION}"
            in result.stdout)
    # Its secrets are left while it exists, and its key is named and left.
    assert run.positions("secretsmanager", "delete-secret") == []
    assert state["secrets"] == [OLDER_SECRET_A, OLDER_SECRET_B]
    for secret in (OLDER_SECRET_A, OLDER_SECRET_B):
        assert (f"aws secretsmanager delete-secret --secret-id {secret} --force-delete-without-recovery"
                f" --region {REGION}") in result.stdout
    assert f"Encryption key {OLDER_KEY} (DocumentDBKmsKey) is not scheduled for deletion" in result.stdout
    assert state["other_keys"][OLDER_KEY] == "Enabled"
    assert "With the cluster gone, run" in result.stdout
    assert "an earlier teardown left behind, " not in result.stdout


@pytest.mark.parametrize("found", ["CREATE_FAILED", "DELETE_IN_PROGRESS"])
def test_a_look_behind_that_cannot_read_a_list_says_which_list_and_a_rerun_reads_again(teardown, found: str) -> None:
    """What the stack that this run deleted retained was read and removed. The list that could
    not be read is the one of the stack that was deleted before it."""
    run = teardown(**failed_on_what_an_earlier_teardown_left(stack=found, skipped=found == "DELETE_IN_PROGRESS",
                                                             failing={"list-earlier": "always"}))
    result = run.run("cleanup")
    state = run.state
    assert result.returncode == 1
    assert state["stack"] == "GONE" and state["key"] == "PendingDeletion"
    assert state["secrets"] == [OLDER_SECRET_A, OLDER_SECRET_B] and state["secrets_deleted"] == []
    assert "Nothing of it is removed in this run." in result.stdout
    assert (f"{ROOT_STACK} is deleted, but what the stacks that were deleted before it under this name retain "
            f"could not be read, so none of that was removed; run '{ENGINE} cleanup' again: it reads the lists again, "
            "deletes the secrets, and names a cluster or a key that is left, with the command for each") in result.stdout
    assert "but what its templates retain could not be read" not in result.stdout

    # The stack is absent for the next run, which reads the lists again.
    run.change(failing={})
    again = run.run("cleanup")
    assert again.returncode == 0, again.stdout + again.stderr
    assert sorted(run.state["secrets_deleted"]) == sorted([OLDER_SECRET_A, OLDER_SECRET_B])


@pytest.mark.parametrize("operation", ["destroy", "cleanup"])
def test_a_stack_that_was_being_deleted_is_not_said_to_have_failed(teardown, operation: str) -> None:
    """A teardown that was interrupted during its second delete: the run finds the stack
    DELETE_IN_PROGRESS, waits for it, removes what it retained and looks behind it."""
    older = older_stack(key="Enabled")
    run = teardown(stack="DELETE_IN_PROGRESS", skipped=True, cluster="GONE", protected=False, members=0,
                   deleted_stacks=[["2026-12-01T08:00:00.000000+00:00", OLDER_ROOT_ID, ROOT_STACK],
                                   ["2026-12-01T07:59:00.000000+00:00", OLDER_DATA_ID, f"{ROOT_STACK}-DataStack-ZZZZ"]],
                   earlier=older["earlier"], other_keys=older["other_keys"])
    result = run.run(operation)
    state = run.state
    assert result.returncode == 0, result.stdout + result.stderr
    assert state["stack"] == "GONE" and state["key"] == "PendingDeletion"
    assert sorted(state["secrets_deleted"]) == sorted([SECRET_A, SECRET_B])
    assert f"Stack '{ROOT_STACK}' was already being deleted when this run found it" in result.stdout
    assert f"Stack '{ROOT_STACK}' had failed" not in result.stdout
    assert f"Encryption key {OLDER_KEY} (DocumentDBKmsKey) is not scheduled for deletion" in result.stdout
    assert state["other_keys"][OLDER_KEY] == "Enabled"


# --- A second look at a stack whose cluster went earlier ----------------------------------------------------------------

def test_a_stack_whose_cluster_went_in_an_earlier_run_is_not_deleted_twice_for_nothing(teardown) -> None:
    run = teardown(stack="DELETE_FAILED", skipped=True, cluster="GONE", protected=False, members=0,
                   other_failure=True, reason="NetworkStack\tThe vpc has dependencies and cannot be deleted.")
    result = run.run()
    assert result.returncode == 1
    assert len(run.positions("cloudformation", "delete-stack")) == 1
    # No statement about a cluster that is not there.
    assert "keeps a DocumentDB cluster" not in result.stdout
    assert "The vpc has dependencies" in result.stdout
    assert run.positions("secretsmanager", "delete-secret") == [] and run.positions("kms", "schedule-key-deletion") == []


# --- What the engine says about `cleanup` -----------------------------------------------------------------------------

def test_every_advice_to_run_cleanup_says_that_it_deletes_what_a_stack_retains(shell: str) -> None:
    lines = ENGINE.read_text().splitlines()
    advice = [number for number, line in enumerate(lines)
              if line.lstrip().startswith("echo ") and "deploy-cfn.sh cleanup" in line]
    assert len(advice) >= 6, advice
    for number in advice:
        assert any("cleanup_deletes_retained_note" in line for line in lines[number + 1: number + 4]), lines[number]

    # What the note says, as the shell prints it.
    start = lines.index("cleanup_deletes_retained_note() {")
    function = "\n".join(lines[start: lines.index("}", start) + 1])
    said = subprocess.run([shell, "-c", function + "\ncleanup_deletes_retained_note"],
                          text=True, capture_output=True, timeout=60)
    assert said.returncode == 0, said.stderr
    note = " ".join(said.stdout.split())
    for words in ("'cleanup' deletes every failed stack, each together with what its templates retain",
                  "the DocumentDB cluster with its records and automated backups, without a snapshot",
                  "docs/data-recovery.md says how to keep them first"):
        assert words in note, note


def test_every_command_the_engine_prints_names_the_region() -> None:
    # The engine sets the Region for its own calls. A command a reader pastes into
    # a shell whose default Region is another one would go there. That holds for the
    # commands of the deploy path as for those of the teardown.
    lines = ENGINE.read_text().splitlines()
    printed = [line for line in lines
               if re.match(r'\s*echo "\s+aws (docdb|secretsmanager|kms|cloudformation) ', line)]
    assert len(printed) >= 18, printed
    for line in printed:
        assert line.rstrip().endswith('--region $REGION"'), line
