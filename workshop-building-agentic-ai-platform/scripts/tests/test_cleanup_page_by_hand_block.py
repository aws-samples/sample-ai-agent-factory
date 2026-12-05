# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0
"""The cleanup page's by-hand fallback does what the page says, in the shells a reader has.

`content/cleanup/index.en.md` gives a block of commands for a reader who cannot
run `deploy-cfn.sh destroy`. Its step 3 removes the Registry stack together
with what that stack retains: the DocumentDB cluster, two secrets and the
cluster's key. The block is cut from the page as it is and run here.

Nothing here reaches AWS: `aws` and `sleep` are stand-ins on PATH. The `aws`
stand-in keeps a small state file, answers only the calls the block makes,
each read with the exact `--query` of the page, and writes down every call it
refuses and every call that would remove a secret or schedule a key while the
cluster or the stack exists. The `by_hand` fixture fails a test whose run did
one of these. It models AWS as the block's author understands it; it is not AWS.

The block is sourced by every `bash` found (on macOS `/bin/bash` is 3.2) and
by `zsh` where it is installed, and it is pasted into an interactive bash and
into an interactive zsh on a terminal, because that is how a reader runs it.
The only change made to the text is the folder of the log files that the
steps other than step 3 write under /tmp. Step 3 keeps what its commands
answer in a file that `mktemp` makes for the paste. `mktemp` does not make that
file under TMPDIR everywhere (on macOS it prefers the user's own folder for
temporary files), so the `mktemp` on PATH here is a wrapper: it calls the real
one with the same arguments and writes down each file it made, and a test can
ask whether one of them is still there.

AWS CLI 2 writes an error in one of six formats, and only two of them name
the operation that failed. The stand-in writes its errors in the format that
the variable AWS_CLI_ERROR_FORMAT names, or else the one of the state's
`cli_error_format` (the setting of the config file), as the CLI does: the
classic line by default, and the code and the message alone for `json` and
`text` (both measured with CLI 2.34.29).
"""
from __future__ import annotations

import json
import os
import re
import select
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
PAGE = ROOT / "content/cleanup/index.en.md"
ACCOUNT = "123456789012"
REGION = "us-west-2"
REGISTRY = "workshop-registry-stack"
CLUSTER = "workshop-registry"
SECRETS = ["workshop/documentdb/auto-password", "workshop/documentdb/credentials"]
KEY = f"arn:aws:kms:{REGION}:{ACCOUNT}:key/33333333-3333-3333-3333-333333333333"
OLDER_KEY = f"arn:aws:kms:{REGION}:{ACCOUNT}:key/00000000-3333-3333-3333-333333333333"
OTHER_REGION = "eu-west-1"
OTHER_REGION_KEY = f"arn:aws:kms:{OTHER_REGION}:{ACCOUNT}:key/33333333-3333-3333-3333-333333333333"
OTHER_STACKS = ["workshop-agentcore-stack", "workshop-tools-gateway-stack", "workshop-llm-gateway-stack", "code-editor"]
OWN_BUCKET = f"cfn-deploy-workshop-{ACCOUNT}-{REGION}"
OTHER_BUCKET = f"cfn-deploy-workshop-{ACCOUNT}-eu-west-1"
LOG_GROUP = "/aws/lambda/ac-cognito-init"

# The reads of the block, word for word. The stand-in answers with fixed columns,
# which are right for these texts only, so it refuses any other.
QUERIES = {
    "account": "Account",
    "key": "DBClusters[0].KmsKeyId",
    "cluster-state": "DBClusters[0].[Status,DeletionProtection,length(DBClusterMembers)]",
    "stack-state": "Stacks[0].StackStatus",
    "key-date": "DeletionDate",
    "buckets": "Buckets[?starts_with(Name, 'cfn-deploy-')].Name",
}

# The calls that change something.
CHANGES = (
    ("cloudformation", "delete-stack"), ("docdb", "modify-db-cluster"), ("docdb", "delete-db-cluster"),
    ("secretsmanager", "delete-secret"), ("kms", "schedule-key-deletion"),
)

AWS_STAND_IN = r'''
import json, os, sys

args = sys.argv[1:]
path = os.environ["BY_HAND_TEST_STATE"]
with open(path) as handle:
    state = json.load(handle)
QUERIES = json.loads(os.environ["BY_HAND_TEST_QUERIES"])
with open(os.environ["BY_HAND_TEST_TRACE"], "a") as handle:
    handle.write(json.dumps(args) + "\n")
REGISTRY = state["registry"]
CLUSTER = state["cluster_id"]


def save():
    with open(path, "w") as handle:
        json.dump(state, handle)


def option(name):
    return args[args.index(name) + 1] if name in args and args.index(name) + 1 < len(args) else None


def refuse(text):
    state["refused"].append(text + ": " + " ".join(args))
    save()
    sys.stderr.write("\nStand-in: " + text + ": " + " ".join(args) + "\n")
    sys.exit(250)


def error(code, operation, message):
    # The variable wins over the setting of the config file, as in the CLI.
    chosen = os.environ.get("AWS_CLI_ERROR_FORMAT") or state["cli_error_format"] or "enhanced"
    if chosen == "json":
        sys.stderr.write("\n" + json.dumps({"Code": code, "Message": message}, indent=4) + "\n")
    elif chosen == "text":
        sys.stderr.write("\n%s\t%s\n" % (code, message))
    elif chosen in ("enhanced", "legacy"):
        sys.stderr.write("\nAn error occurred (%s) when calling the %s operation: %s\n" % (code, operation, message))
    else:
        refuse("an error format the stand-in does not know (" + chosen + ")")
    sys.exit(254)


def asked_to_fail(name):
    state["counts"][name] = state["counts"].get(name, 0) + 1
    save()
    plan = state["failing"].get(name)
    return plan == "always" or (isinstance(plan, list) and state["counts"][name] in plan)


def asked(name):
    if option("--query") != QUERIES[name] or option("--output") != "text":
        refuse("a read the page does not make (the query is not " + QUERIES[name] + ")")


def in_the_region():
    if option("--region") != state["region"]:
        refuse("a call that does not name the Region of the block")


def nothing_uses_it_any_more(what):
    if state["cluster"] != "GONE" or state["stack"] != "GONE":
        refuse(what + " while the cluster or the stack exists")


command = args[:2]
if command == ["configure", "get"]:
    if args[2:] != ["region"]:
        refuse("a call the page does not make")
    print(state["region"])
elif command == ["sts", "get-caller-identity"]:
    asked("account")
    print(state["account"])
elif command == ["docdb", "describe-db-clusters"]:
    in_the_region()
    if option("--db-cluster-identifier") != CLUSTER:
        refuse("a cluster of another name")
    if asked_to_fail("cluster-read"):
        error("AccessDenied", "DescribeDBClusters", "User is not authorized to perform: rds:DescribeDBClusters")
    if state["cluster"] == "deleting" and not state["cluster_never_goes"]:
        state["deleting_reads"] -= 1
        if state["deleting_reads"] <= 0:
            state["cluster"] = "GONE"
        save()
    if state["cluster"] == "GONE":
        error("DBClusterNotFoundFault", "DescribeDBClusters", "DBCluster " + CLUSTER + " not found.")
    query = option("--query")
    if query is None:
        print(json.dumps({"DBClusters": [{"DBClusterIdentifier": CLUSTER, "Status": state["cluster"]}]}))
    elif query == QUERIES["key"] and option("--output") == "text":
        print(state["key_of_cluster"])
    elif query == QUERIES["cluster-state"] and option("--output") == "text":
        print("\t".join([state["cluster"], str(state["protected"]), str(state["members"])]))
    else:
        refuse("a read of the cluster the page does not make")
elif command == ["cloudformation", "describe-stacks"]:
    in_the_region()
    if option("--stack-name") != REGISTRY:
        refuse("a stack the page does not read")
    asked("stack-state")
    if asked_to_fail("stack-read"):
        error("AccessDenied", "DescribeStacks", "User is not authorized to perform: cloudformation:DescribeStacks")
    if asked_to_fail("stack-read-token"):
        # What the CLI prints when the sign-in has run out. It names no operation, and it
        # holds the words "does not exist".
        sys.stderr.write("\nError loading SSO Token: Token for workshop does not exist\n")
        sys.exit(255)
    if state["stack"] == "GONE":
        error("ValidationError", "DescribeStacks", "Stack with id " + REGISTRY + " does not exist")
    print(state["stack"])
elif command == ["cloudformation", "delete-stack"]:
    in_the_region()
    name = option("--stack-name")
    if name in state["other_stacks"]:
        state["deleted_in_order"].append(name)
        save()
    elif name != REGISTRY:
        refuse("a stack the page does not delete")
    else:
        if asked_to_fail("delete-call"):
            error("ValidationError", "DeleteStack",
                  "Stack [" + REGISTRY + "] cannot be deleted while in status UPDATE_IN_PROGRESS")
        if state["stack"] != "GONE":
            state["stack"] = "DELETE_IN_PROGRESS"
            save()
elif command == ["cloudformation", "wait"]:
    in_the_region()
    if args[2:3] != ["stack-delete-complete"]:
        refuse("a waiter the page does not use")
    name = option("--stack-name")
    if name in state["other_stacks"]:
        sys.exit(0)
    if name != REGISTRY:
        refuse("a stack the page does not wait for")
    if state["stack"] == "DELETE_IN_PROGRESS":
        if asked_to_fail("wait") or state["waiter_gives_up"]:
            sys.stderr.write("\nWaiter StackDeleteComplete failed: Max attempts exceeded\n")
            sys.exit(255)
        if state["cluster"] != "GONE" or state["other_failure"]:
            state["stack"] = "DELETE_FAILED"
            if not state["instance_survives"]:
                state["members"] = 0
        else:
            state["stack"] = "GONE"
            state["deleted_in_order"].append(name)
        save()
    if state["stack"] != "GONE":
        sys.stderr.write('\nWaiter StackDeleteComplete failed: Waiter encountered a terminal failure state: '
                         'For expression "Stacks[].StackStatus" we matched expected path: "DELETE_FAILED" at least once\n')
        sys.exit(255)
elif command == ["docdb", "modify-db-cluster"]:
    in_the_region()
    switches = [a for a in args if a in ("--no-deletion-protection", "--deletion-protection")]
    if option("--db-cluster-identifier") != CLUSTER or switches != ["--no-deletion-protection"] \
            or "--apply-immediately" not in args:
        refuse("a change of a cluster the page does not make")
    if asked_to_fail("modify"):
        error("AccessDenied", "ModifyDBCluster", "User is not authorized to perform: rds:ModifyDBCluster")
    if state["cluster"] == "GONE":
        error("DBClusterNotFoundFault", "ModifyDBCluster", "DBCluster " + CLUSTER + " not found.")
    state["protected"] = False
    save()
    print(json.dumps({"DBCluster": {"DBClusterIdentifier": CLUSTER}}))
elif command == ["docdb", "delete-db-cluster"]:
    in_the_region()
    if option("--db-cluster-identifier") != CLUSTER or "--skip-final-snapshot" not in args:
        refuse("a delete of a cluster the page does not make")
    if asked_to_fail("cluster-delete"):
        error("AccessDenied", "DeleteDBCluster", "User is not authorized to perform: rds:DeleteDBCluster")
    if state["cluster"] == "GONE":
        error("DBClusterNotFoundFault", "DeleteDBCluster", "DBCluster " + CLUSTER + " not found.")
    if state["cluster"] == "deleting" or state["busy_answers"] > 0:
        state["busy_answers"] = max(0, state["busy_answers"] - 1)
        save()
        error("InvalidDBClusterStateFault", "DeleteDBCluster",
              "Cluster " + CLUSTER + " is not currently in the available state.")
    if state["protected"] or state["protected_answers"] > 0:
        state["protected_answers"] = max(0, state["protected_answers"] - 1)
        save()
        error("InvalidParameterCombination", "DeleteDBCluster",
              "Cannot delete protected Cluster, please disable deletion protection and try again.")
    if asked_to_fail("cluster-delete-instance") or state["members"]:
        error("InvalidDBClusterStateFault", "DeleteDBCluster",
              "Cluster cannot be deleted, it still contains DB instances in non-deleting state.")
    state["cluster"] = "deleting"
    save()
    print(json.dumps({"DBCluster": {"DBClusterIdentifier": CLUSTER, "Status": "available"}}))
elif command == ["secretsmanager", "describe-secret"]:
    in_the_region()
    secret = option("--secret-id")
    if secret not in state["secret_names"]:
        refuse("a secret the page does not name")
    if asked_to_fail("secret-read"):
        error("AccessDeniedException", "DescribeSecret", "User is not authorized to perform: secretsmanager:DescribeSecret")
    if secret not in state["secrets"]:
        error("ResourceNotFoundException", "DescribeSecret", "Secrets Manager can't find the specified secret.")
    print(json.dumps({"Name": secret}))
elif command == ["secretsmanager", "delete-secret"]:
    in_the_region()
    secret = option("--secret-id")
    if secret not in state["secret_names"]:
        refuse("a secret the page does not name")
    nothing_uses_it_any_more("a secret deleted")
    if "--force-delete-without-recovery" not in args:
        refuse("a secret deleted with a recovery window, which keeps its name taken")
    if asked_to_fail("secret-delete"):
        error("AccessDeniedException", "DeleteSecret", "User is not authorized to perform: secretsmanager:DeleteSecret")
    if secret in state["secrets"]:
        state["secrets"].remove(secret)
        state["secrets_deleted"].append(secret)
        save()
    print(json.dumps({"Name": secret}))
elif command == ["kms", "schedule-key-deletion"]:
    in_the_region()
    nothing_uses_it_any_more("a key scheduled for deletion")
    if option("--pending-window-in-days") != "30":
        refuse("a key scheduled with another waiting period than the page says")
    asked("key-date")
    key = option("--key-id")
    if asked_to_fail("key-schedule"):
        error("AccessDeniedException", "ScheduleKeyDeletion", "User is not authorized to perform: kms:ScheduleKeyDeletion")
    if asked_to_fail("key-schedule-token"):
        # The sign-in ran out before this call.
        sys.stderr.write("\nError loading SSO Token: Token for workshop does not exist\n")
        sys.exit(255)
    if str(key).startswith("arn:") and str(key).split(":")[3] != state["region"]:
        # Measured: KMS answers the ARN of a key of another Region with the error code of a key
        # that is unknown and with this text.
        error("NotFoundException", "ScheduleKeyDeletion", "Invalid arn " + str(key).split(":")[3])
    if not str(key).startswith("arn:") and [len(part) for part in str(key).split("-")] != [8, 4, 4, 4, 12]:
        # Measured: a text that is neither an ARN nor the id of a key is answered with the same
        # error code and with this text.
        error("NotFoundException", "ScheduleKeyDeletion", "Invalid keyId '" + str(key) + "'")
    if key not in state["keys"]:
        error("NotFoundException", "ScheduleKeyDeletion", "Key '" + str(key) + "' does not exist")
    if state["keys"][key] == "PendingDeletion":
        error("KMSInvalidStateException", "ScheduleKeyDeletion", str(key) + " is pending deletion.")
    state["keys"][key] = "PendingDeletion"
    state["scheduled"].append(key)
    save()
    print("2027-01-04T00:00:00+00:00")
elif command == ["logs", "delete-log-group"]:
    in_the_region()
    group = option("--log-group-name")
    if group not in state["log_groups"]:
        error("ResourceNotFoundException", "DeleteLogGroup", "The specified log group does not exist.")
    state["log_groups"].remove(group)
    save()
elif command == ["s3api", "list-buckets"]:
    asked("buckets")
    print("\t".join(state["buckets"]))
elif command == ["s3", "rb"]:
    name = args[2][len("s3://"):] if len(args) > 2 and args[2].startswith("s3://") else None
    if name not in state["buckets"] or "--force" not in args \
            or not name.endswith("-" + state["account"] + "-" + state["region"]):
        refuse("a bucket that is not the deploy bucket of this account and Region")
    state["buckets"].remove(name)
    save()
    print("remove_bucket: " + name)
else:
    refuse("a call the page does not make")
'''


def code_blocks(text: str) -> list[str]:
    return re.findall(r"^:::code\{[^}\n]*\}\n(.*?)^:::$", text, flags=re.S | re.M)


def fallback() -> str:
    """The part of the page under "Manual fallback", up to the end of its expand."""
    text = PAGE.read_text()
    start = text.index('::::expand{header="Manual fallback: delete stacks individually"}')
    return text[start:text.index("\n::::\n", start)]


def block() -> str:
    """The by-hand block: the one code block of the fallback that holds the numbered steps."""
    found = [code for code in code_blocks(fallback() + "\n") if "# 3. Delete the Registry stack" in code]
    assert len(found) == 1, len(found)
    return found[0]


def step_3() -> str:
    """Step 3 as a reader pastes it again: from its heading to the heading of step 4."""
    text = block()
    start = text.index("# 3. Delete the Registry stack")
    end = text.index("# 4. Delete the LLM Gateway stack")
    assert start < end
    return f"REGION={REGION}\n" + text[start:end]


def bashes() -> list[str]:
    """Every bash a reader of the page can have: /bin/bash, and the `bash` on PATH when it is another one."""
    found: list[str] = []
    for candidate in ("/bin/bash", shutil.which("bash")):
        if candidate and os.path.exists(candidate) and os.path.realpath(candidate) not in map(os.path.realpath, found):
            found.append(candidate)
    return found


ZSH = shutil.which("zsh")
# Found before PATH gets the stand-ins in front.
MKTEMP = shutil.which("mktemp")
CAT = shutil.which("cat")
SHELLS = [[bash, "--norc", "--noprofile"] for bash in bashes()] + ([[ZSH, "-f"]] if ZSH else [])


class ByHand:
    """One scratch folder, one stand-in account and one shell. `run` sources a text once or several times."""

    def __init__(self, tmp_path: Path, shell: list[str], **changes: object) -> None:
        self.shell = shell
        self.folder = tmp_path
        self.binaries = tmp_path / "bin"
        self.binaries.mkdir()
        aws = self.binaries / "aws"
        # Started some forty times a run and in need of the standard library only:
        # -I and -S (one argument, as a first line allows) start it faster.
        aws.write_text(f"#!{sys.executable} -IS\n{AWS_STAND_IN}")
        aws.chmod(0o700)
        # The block waits between its tries and between its reads of a cluster that is going.
        pause = self.binaries / "sleep"
        pause.write_text("#!/bin/sh\nexit 0\n")
        pause.chmod(0o700)
        self.logs = tmp_path / "logs"
        self.logs.mkdir()
        # The real `mktemp`, called as the block calls it, with a note of each file it made.
        self.made = tmp_path / "mktemp.made"
        self.made.write_text("")
        self.stand_in("mktemp", f'made=$({MKTEMP} "$@") || exit $?\n'
                                'printf "%s\\n" "$made" >> "$BY_HAND_TEST_MADE"\n'
                                'printf "%s\\n" "$made"')
        state = {
            "region": REGION, "account": ACCOUNT, "registry": REGISTRY, "cluster_id": CLUSTER,
            "stack": "CREATE_COMPLETE", "waiter_gives_up": False, "other_failure": False, "instance_survives": False,
            "cluster": "available", "protected": True, "members": 1, "deleting_reads": 2,
            "cluster_never_goes": False, "busy_answers": 0, "protected_answers": 0,
            "key_of_cluster": KEY, "keys": {KEY: "Enabled", OLDER_KEY: "Enabled"}, "scheduled": [],
            "secret_names": SECRETS, "secrets": list(SECRETS), "secrets_deleted": [],
            "other_stacks": OTHER_STACKS, "deleted_in_order": [],
            "log_groups": [LOG_GROUP], "buckets": [OWN_BUCKET, OTHER_BUCKET],
            "failing": {}, "counts": {}, "refused": [], "cli_error_format": None,
        }
        state.update(changes)
        self.state_file = tmp_path / "state.json"
        self.state_file.write_text(json.dumps(state))
        self.trace = tmp_path / "trace.jsonl"
        self.trace.write_text("")
        self.calls: list = []

    @property
    def state(self) -> dict:
        return json.loads(self.state_file.read_text())

    def change(self, **changes: object) -> None:
        state = self.state
        state.update(changes)
        self.state_file.write_text(json.dumps(state))

    def environment(self) -> dict:
        environment = {k: v for k, v in os.environ.items() if not k.startswith("AWS_") and k != "DOCDB_KEY"}
        environment.update(
            PATH=f"{self.binaries}:{os.environ['PATH']}",
            HOME=str(self.folder), ZDOTDIR=str(self.folder), TERM="dumb", TMPDIR=str(self.logs),
            BY_HAND_TEST_STATE=str(self.state_file),
            BY_HAND_TEST_TRACE=str(self.trace),
            BY_HAND_TEST_MADE=str(self.made),
            BY_HAND_TEST_QUERIES=json.dumps(QUERIES),
        )
        return environment

    def text(self, text: str) -> str:
        """The page's text with its log files in this test's own folder, so that two tests can run at once."""
        return text.replace("/tmp/", f"{self.logs}/")

    def read_calls(self) -> None:
        self.calls = [json.loads(line) for line in self.trace.read_text().splitlines()]

    def run(self, text: str, times: int = 1, first: str = "", last: str = "") -> subprocess.CompletedProcess:
        """Source `text` in one new shell, `times` times, after the commands in `first` and
        before the commands in `last`."""
        self.trace.write_text("")
        (self.folder / "paste.sh").write_text(self.text(text))
        script = first + "; ".join([". ./paste.sh"] * times) + last
        # A run takes seconds (the stand-in `sleep` returns at once). The limit turns a
        # block that never leaves one of its wait loops into a failure of the test.
        result = subprocess.run(self.shell + ["-c", script], cwd=self.folder, env=self.environment(),
                                text=True, capture_output=True, timeout=300)
        self.read_calls()
        return result

    def positions(self, *command: str) -> list[int]:
        return [index for index, call in enumerate(self.calls) if call[: len(command)] == list(command)]

    def changes(self) -> list[str]:
        """The calls of the last run that change something, in order, as `service operation`."""
        return [" ".join(call[:2]) for call in self.calls if tuple(call[:2]) in CHANGES]

    def everything_is_gone(self) -> bool:
        state = self.state
        return (state["stack"] == "GONE" and state["cluster"] == "GONE" and state["secrets"] == []
                and state["keys"][KEY] == "PendingDeletion")

    def stand_in(self, name: str, body: str) -> None:
        """Another command on PATH, in front of the real one."""
        script = self.binaries / name
        script.write_text("#!/bin/sh\n" + body + "\n")
        script.chmod(0o700)

    def files_left(self) -> list[str]:
        """What the pastes left behind: in the folder for temporary files, and of the files `mktemp` made."""
        made = [line for line in self.made.read_text().splitlines() if line and os.path.exists(line)]
        return sorted(entry.name for entry in self.logs.iterdir()) + made


@pytest.fixture(params=SHELLS, ids=lambda shell: os.path.basename(shell[0]) + ":" + shell[0])
def shell(request: pytest.FixtureRequest) -> list[str]:
    return request.param


@pytest.fixture
def by_hand(tmp_path: Path, shell: list[str]):
    made: list[ByHand] = []

    def make(**changes: object) -> ByHand:
        folder = tmp_path / f"run{len(made)}"
        folder.mkdir()
        made.append(ByHand(folder, shell, **changes))
        return made[-1]

    yield make
    # A call the stand-in refused is a call the block must not make, whatever the
    # block did with the failure.
    for run in made:
        assert run.state["refused"] == [], run.state["refused"]


def said(result: subprocess.CompletedProcess) -> str:
    return result.stdout + result.stderr


# ----------------------------------------------------------------------------
# The text of the block
# ----------------------------------------------------------------------------

@pytest.mark.parametrize("bash", bashes())
def test_the_block_is_valid_bash(bash: str, tmp_path: Path) -> None:
    for name, text in (("block", block()), ("step 3", step_3())):
        script = tmp_path / "block.sh"
        script.write_text(text)
        checked = subprocess.run([bash, "-n", str(script)], text=True, capture_output=True)
        assert checked.returncode == 0, f"{name}: {checked.stderr}"


def test_the_comment_lines_of_the_block_are_words_a_shell_can_run_without_harm() -> None:
    """An interactive zsh runs a line that starts with `#` as a command unless the reader has set
    `interactive_comments`. Such a line must then be nothing but an unknown command with plain
    words: no quote that swallows the commands after it, no backtick or `$(` that runs
    something, no redirection that writes a file, no `!` that ends the whole paste."""
    lines = block().splitlines()
    comments = [line for line in lines if line.lstrip().startswith("#")]
    assert len(comments) > 40
    for line in comments:
        assert re.fullmatch(r"\s*#[A-Za-z0-9 .,:/_=+%-]*", line), line
        assert not re.search(r"(^|\s)[=~]", line.lstrip()[1:]), line
    # A comment after a command would be handed to that command as arguments.
    for line in lines:
        if not line.lstrip().startswith("#"):
            assert "#" not in line, line
    # A tab asks an interactive shell for completion.
    assert "\t" not in block()


def test_the_page_says_how_to_paste_into_zsh() -> None:
    before = fallback()[: fallback().index("# 1. Delete the AgentCore stack")]
    assert "zsh" in before and "bash" in before
    assert "setopt interactive_comments\n" in code_blocks(before + "\n:::\n")
    # The line is a command of its own: as the first line of the paste it would not help,
    # because the shell reads the whole paste before it runs any of it.
    assert "setopt" not in block()


def test_the_verify_command_shows_every_stack_that_still_exists() -> None:
    text = PAGE.read_text()
    verify = text[text.index("## Verify cleanup"):]
    command = code_blocks(verify)[0]
    assert "list-stacks" in command
    # A status filter hides a stack that is still being deleted, or one that failed another way.
    assert "--stack-status-filter" not in command
    assert "StackStatus!='DELETE_COMPLETE'" in command
    assert ".[StackName,StackStatus]" in command


# ----------------------------------------------------------------------------
# The block as a whole
# ----------------------------------------------------------------------------

def whole_block_is_done(run: ByHand) -> None:
    state = run.state
    assert run.everything_is_gone(), state
    assert state["deleted_in_order"] == [
        "workshop-agentcore-stack", "workshop-tools-gateway-stack", REGISTRY,
        "workshop-llm-gateway-stack", "code-editor",
    ]
    assert state["log_groups"] == []
    assert state["buckets"] == [OTHER_BUCKET]
    assert state["scheduled"] == [KEY]


def test_the_whole_block_removes_the_five_stacks_and_what_the_registry_retains(by_hand) -> None:
    run = by_hand()
    result = run.run(block())
    assert result.returncode == 0, said(result)
    whole_block_is_done(run)
    out = result.stdout
    for line in ("AgentCore stack deleted", "Tools Gateway stack deleted", "Registry stack deleted",
                 "LLM Gateway stack deleted", "Code Editor stack deleted",
                 f"Deleted orphaned log group: {LOG_GROUP}", f"Deleted deploy bucket: {OWN_BUCKET}"):
        assert out.count(line) == 1, line
    assert "ERROR" not in said(result) and "did not finish" not in said(result)


@pytest.mark.parametrize("bash", bashes())
def test_the_block_typed_into_an_interactive_bash_works(bash: str, tmp_path: Path) -> None:
    """As a terminal hands a paste to a bash that reads it line by line. An interactive bash
    expands `!` in what it reads, which a sourced file does not show."""
    run = ByHand(tmp_path, [bash, "--norc", "--noprofile"])
    result = subprocess.run([bash, "--norc", "--noprofile", "-i"], input=run.text(block()) + "\n", cwd=run.folder,
                            env=run.environment(), text=True, capture_output=True, timeout=300)
    run.read_calls()
    assert run.state["refused"] == []
    whole_block_is_done(run)
    assert "event not found" not in result.stderr and "command not found" not in result.stderr, result.stderr[-2000:]


def paste_into_zsh(run: ByHand, text: str, first: str = "") -> str:
    """Paste `text` into an interactive zsh on a terminal, as one bracketed paste, which is what
    Terminal and iTerm2 send. Returns what the terminal showed."""
    import pty

    environment = run.environment()
    environment["TERM"] = "xterm-256color"
    pid, terminal = pty.fork()
    if pid == 0:
        os.chdir(run.folder)
        os.execve(ZSH, ["zsh", "-f", "-i"], environment)
    shown = b""

    def read(seconds: float, until: bytes = b"") -> bool:
        nonlocal shown
        end = time.time() + seconds
        while time.time() < end:
            if until and until in shown:
                return True
            ready, _, _ = select.select([terminal], [], [], 0.1)
            if ready:
                try:
                    data = os.read(terminal, 65536)
                except OSError:
                    return False
                if not data:
                    return False
                shown += data
        return bool(until) and until in shown

    def write(data: bytes) -> None:
        # In pieces, reading in between: the shell echoes what it is given, and a
        # terminal that is not read stops the shell.
        for start in range(0, len(data), 256):
            os.write(terminal, data[start:start + 256])
            read(0.02)

    try:
        read(1.0)
        if first:
            write(first.encode() + b"\r")
            read(0.5)
        write(b"\x1b[200~" + run.text(text).encode() + b"\x1b[201~")
        read(0.5)
        write(b"\r")
        # Typed ahead, and run when the paste has ended. The text typed is not the text printed.
        write(b"print end-of-paste-$((6 * 7))\r")
        assert read(240, until=b"end-of-paste-42"), "the paste did not end: " + shown[-1500:].decode(errors="replace")
        write(b"exit\r")
        read(2.0)
    finally:
        try:
            os.kill(pid, 9)
        except OSError:
            pass
        try:
            os.waitpid(pid, 0)
        except OSError:
            pass
        os.close(terminal)
    run.read_calls()
    return re.sub(rb"\x1b\[[0-9;?]*[A-Za-z]", b"", shown).decode(errors="replace")


def test_zsh_is_there_where_the_run_asks_for_it() -> None:
    """The workflow installs zsh and sets WORKSHOP_TESTS_REQUIRE_ZSH=1: there a run that has
    no zsh fails, where it would otherwise pass by skipping every zsh case."""
    if os.environ.get("WORKSHOP_TESTS_REQUIRE_ZSH") == "1":
        assert ZSH is not None, "WORKSHOP_TESTS_REQUIRE_ZSH=1 and no zsh is on PATH"


@pytest.mark.skipif(ZSH is None, reason="zsh is not installed")
def test_the_block_pasted_into_an_interactive_zsh_works_as_the_page_says(tmp_path: Path) -> None:
    run = ByHand(tmp_path, [ZSH, "-f"])
    shown = paste_into_zsh(run, block(), first="setopt interactive_comments")
    assert run.state["refused"] == []
    whole_block_is_done(run)
    assert "command not found" not in shown and "parse error" not in shown and "event not found" not in shown


@pytest.mark.skipif(ZSH is None, reason="zsh is not installed")
def test_a_reader_who_missed_the_zsh_line_still_gets_a_block_that_runs(tmp_path: Path) -> None:
    """Without `interactive_comments` zsh runs each comment line as a command named `#`. The
    comment lines are plain words (see above), so that is noise and nothing else."""
    run = ByHand(tmp_path, [ZSH, "-f"])
    shown = paste_into_zsh(run, block())
    assert run.state["refused"] == []
    whole_block_is_done(run)
    assert "command not found: #" in shown
    assert "parse error" not in shown and "event not found" not in shown and "quote>" not in shown


# ----------------------------------------------------------------------------
# Step 3
# ----------------------------------------------------------------------------

def test_step_3_removes_the_cluster_then_the_stack_then_the_secrets_and_the_key(by_hand) -> None:
    run = by_hand()
    result = run.run(step_3())
    assert result.returncode == 0, said(result)
    assert run.everything_is_gone(), run.state
    assert run.changes() == [
        "cloudformation delete-stack", "docdb modify-db-cluster", "docdb delete-db-cluster",
        "cloudformation delete-stack", "secretsmanager delete-secret", "secretsmanager delete-secret",
        "kms schedule-key-deletion",
    ]
    assert run.state["secrets_deleted"] == SECRETS and run.state["scheduled"] == [KEY]
    lines = result.stdout.splitlines()
    assert lines == [
        f"Deleting {REGISTRY}. This can take 40 minutes, and nothing is printed until",
        "the delete has ended ...",
        "The first delete stopped, as expected while the cluster is retained",
        f"Deleting DocumentDB cluster {CLUSTER} (a few minutes) ...",
        f"DocumentDB cluster {CLUSTER} is gone",
        f"Deleting {REGISTRY} again ...",
        "Registry stack deleted",
        f"Deleted secret: {SECRETS[0]}",
        f"Deleted secret: {SECRETS[1]}",
        f"Scheduled encryption key {KEY} for deletion on 2027-01-04T00:00:00+00:00",
    ], lines
    assert result.stderr == ""
    # The file for the answers of the commands is removed when the step has ended.
    assert run.files_left() == []


def test_a_second_paste_in_the_same_shell_changes_nothing_and_says_what_it_found(by_hand) -> None:
    run = by_hand()
    result = run.run(step_3(), times=2)
    assert result.returncode == 0, said(result)
    assert run.everything_is_gone()
    # The key id is forgotten once the key is scheduled: a key whose deletion the reader
    # cancelled afterwards, to keep a snapshot, is not scheduled again by a later paste.
    assert len(run.positions("kms", "schedule-key-deletion")) == 1
    assert len(run.positions("cloudformation", "delete-stack")) == 2
    assert len(run.positions("secretsmanager", "delete-secret")) == 2
    second = result.stdout.split(f"Scheduled encryption key {KEY}")[1]
    assert f"No stack named {REGISTRY} in {REGION}" in second
    assert f"DocumentDB cluster {CLUSTER} is gone" in second
    assert "Registry stack deleted" not in second and "Deleted secret" not in second
    for secret in SECRETS:
        assert f"Secret {secret}: already gone" in second
    assert "the encryption key of the cluster is not known here" in result.stderr
    assert "NOT scheduled" not in said(result) and "ERROR" not in said(result)


def test_a_paste_when_nothing_is_left_changes_nothing(by_hand) -> None:
    run = by_hand(stack="GONE", cluster="GONE", secrets=[], keys={KEY: "PendingDeletion"})
    result = run.run(step_3())
    assert result.returncode == 0, said(result)
    assert run.changes() == []
    assert f"No stack named {REGISTRY} in {REGION}" in result.stdout
    assert "Registry stack deleted" not in result.stdout and "Deleted secret" not in result.stdout
    assert "the encryption key of the cluster is not known here" in result.stderr
    assert "aws kms schedule-key-deletion --key-id <key id> --pending-window-in-days 30 --region " + REGION in result.stderr
    assert "ERROR" not in said(result) and "did not finish" not in said(result)


@pytest.mark.parametrize("first", ["set -u; ", "set -o pipefail; ", "set -euo pipefail; "])
def test_step_3_works_under_the_options_a_script_sets(by_hand, first: str) -> None:
    run = by_hand()
    result = run.run(step_3(), first=first)
    assert result.returncode == 0, said(result)
    assert run.everything_is_gone(), said(result)
    assert "unbound variable" not in result.stderr and "parameter not set" not in result.stderr
    again = run.run(step_3(), first=first)
    assert again.returncode == 0 and run.changes() == [], said(again)


def nothing_was_changed(run: ByHand, stack: str = "CREATE_COMPLETE") -> None:
    state = run.state
    assert run.changes() == [] or run.changes() == ["cloudformation delete-stack"], run.changes()
    assert state["stack"] == stack and state["cluster"] == "available" and state["protected"] is True
    assert state["secrets"] == SECRETS and state["scheduled"] == []


@pytest.mark.parametrize("changes, words", [
    ({"failing": {"cluster-read": [1]}}, f"DocumentDB cluster {CLUSTER} could not be read, so nothing is deleted"),
    ({"key_of_cluster": "None"}, "its encryption key could not be"),
], ids=["the read fails", "the answer is no key"])
def test_a_cluster_whose_key_cannot_be_read_stops_the_step_before_it_deletes_anything(
        by_hand, changes: dict, words: str) -> None:
    """Without the key id the step could not schedule the key once the cluster is gone."""
    run = by_hand(**changes)
    result = run.run(step_3())
    assert run.changes() == []
    nothing_was_changed(run)
    assert words in result.stderr
    assert result.stderr.count("Step 3 did not finish") == 1


def test_a_stack_whose_state_cannot_be_read_stops_the_step(by_hand) -> None:
    run = by_hand(failing={"stack-read": [1]})
    result = run.run(step_3())
    assert run.changes() == []
    nothing_was_changed(run)
    assert f"the state of {REGISTRY} could not be read, so nothing is deleted" in result.stderr
    assert "cloudformation:DescribeStacks" in result.stderr


def test_a_delete_that_cloudformation_refuses_changes_nothing_else(by_hand) -> None:
    """A stack that is being updated is in use. Its cluster keeps deletion protection."""
    run = by_hand(stack="UPDATE_IN_PROGRESS", failing={"delete-call": [1]})
    result = run.run(step_3())
    nothing_was_changed(run, stack="UPDATE_IN_PROGRESS")
    assert f"CloudFormation did not accept the delete of {REGISTRY}" in result.stderr
    assert "UPDATE_IN_PROGRESS" in result.stderr
    assert "as expected while the cluster is retained" not in said(result)


def test_a_delete_the_waiter_did_not_see_end_changes_nothing_else(by_hand) -> None:
    run = by_hand(waiter_gives_up=True)
    result = run.run(step_3())
    nothing_was_changed(run, stack="DELETE_IN_PROGRESS")
    assert "neither gone nor in" in result.stderr and "state now: DELETE_IN_PROGRESS" in result.stderr
    assert "as expected while the cluster is retained" not in said(result)
    # The state was read, so there is no failed read to explain.
    assert "The state could not be read" not in result.stderr


def test_a_stack_that_cannot_be_read_after_its_delete_changes_nothing_else(by_hand) -> None:
    run = by_hand(failing={"stack-read": [2]})
    result = run.run(step_3())
    assert run.changes() == ["cloudformation delete-stack"]
    assert run.state["cluster"] == "available" and run.state["protected"] is True and run.state["secrets"] == SECRETS
    assert "state now: UNREADABLE" in result.stderr
    # The reason of the failed read is shown with it, not left to the next paste.
    assert result.stderr.index("The state could not be read:") < result.stderr.index("cloudformation:DescribeStacks")
    assert result.stderr.count("Step 3 did not finish") == 1


def test_a_cluster_that_still_has_an_instance_is_not_changed(by_hand) -> None:
    """The first delete stopped before it reached the instance: another resource failed first."""
    run = by_hand(instance_survives=True, other_failure=True)
    result = run.run(step_3())
    nothing_was_changed(run, stack="DELETE_FAILED")
    assert f"DocumentDB cluster {CLUSTER} still has an instance" in result.stderr
    assert "The cluster is not changed." in result.stderr
    assert result.stderr.count("Step 3 did not finish") == 1


def test_protection_that_cannot_be_switched_off_ends_the_step_without_a_delete(by_hand) -> None:
    run = by_hand(failing={"modify": [1]})
    result = run.run(step_3())
    assert run.changes() == ["cloudformation delete-stack", "docdb modify-db-cluster"]
    assert run.state["cluster"] == "available" and run.state["protected"] is True
    assert run.state["secrets"] == SECRETS and run.state["scheduled"] == []
    assert "could not be switched" in result.stderr and "rds:ModifyDBCluster" in result.stderr
    assert "To switch it on again" not in result.stderr


@pytest.mark.parametrize("answers", [{"busy_answers": 3}, {"protected_answers": 2}])
def test_a_cluster_that_is_busy_for_a_moment_is_asked_again(by_hand, answers: dict) -> None:
    run = by_hand(**answers)
    result = run.run(step_3())
    assert result.returncode == 0, said(result)
    assert run.everything_is_gone()
    assert len(run.positions("docdb", "delete-db-cluster")) == 1 + list(answers.values())[0]
    assert len(run.positions("docdb", "modify-db-cluster")) == 1
    assert "ERROR" not in said(result)


def test_a_cluster_that_stays_busy_is_given_up_and_the_way_back_is_printed(by_hand) -> None:
    run = by_hand(busy_answers=1000)
    result = run.run(step_3())
    assert len(run.positions("docdb", "delete-db-cluster")) == 21
    assert run.state["cluster"] == "available" and run.state["protected"] is False
    assert run.state["stack"] == "DELETE_FAILED" and run.state["secrets"] == SECRETS and run.state["scheduled"] == []
    assert f"DocumentDB cluster {CLUSTER} was NOT deleted" in result.stderr
    assert "Its deletion protection is off now. To switch it on again:" in result.stderr
    assert (f"  aws docdb modify-db-cluster --db-cluster-identifier {CLUSTER} --deletion-protection "
            f"--apply-immediately --region {REGION}") in result.stderr


def test_a_delete_that_is_refused_for_another_reason_is_not_retried(by_hand) -> None:
    run = by_hand(failing={"cluster-delete": "always"})
    result = run.run(step_3())
    assert len(run.positions("docdb", "delete-db-cluster")) == 1
    assert run.state["cluster"] == "available" and run.state["secrets"] == SECRETS and run.state["scheduled"] == []
    assert "rds:DeleteDBCluster" in result.stderr
    assert "Its deletion protection is off now. To switch it on again:" in result.stderr
    assert len(run.positions("cloudformation", "delete-stack")) == 1


def test_the_way_back_is_printed_only_when_this_step_switched_the_protection_off(by_hand) -> None:
    """Deletion protection was off before the step began: the step did not change it, and has
    nothing to say about switching it on again."""
    run = by_hand(protected=False, failing={"cluster-delete": "always"})
    result = run.run(step_3())
    assert run.positions("docdb", "modify-db-cluster") == []
    assert len(run.positions("docdb", "delete-db-cluster")) == 1
    assert run.state["cluster"] == "available" and run.state["secrets"] == SECRETS and run.state["scheduled"] == []
    assert f"DocumentDB cluster {CLUSTER} was NOT deleted" in result.stderr
    assert "rds:DeleteDBCluster" in result.stderr
    assert "deletion protection is off now" not in result.stderr and "To switch it on again" not in result.stderr
    assert result.stderr.count("Step 3 did not finish") == 1


def test_a_cluster_that_is_already_being_deleted_is_waited_for(by_hand) -> None:
    """An earlier paste asked for the delete and did not see it end."""
    run = by_hand(stack="DELETE_FAILED", cluster="deleting", protected=False, members=0, deleting_reads=4)
    result = run.run(step_3())
    assert result.returncode == 0, said(result)
    assert run.positions("docdb", "modify-db-cluster") == [] and run.positions("docdb", "delete-db-cluster") == []
    assert f"DocumentDB cluster {CLUSTER} is already being deleted" in result.stdout
    assert run.everything_is_gone()
    assert "ERROR" not in said(result)


def test_a_cluster_that_does_not_go_keeps_the_stack_the_secrets_and_the_key(by_hand) -> None:
    run = by_hand(cluster_never_goes=True)
    result = run.run(step_3())
    # One read by the step before the wait, ninety in the wait, one after it.
    assert len(run.positions("docdb", "describe-db-clusters")) == 2 + 90 + 1
    assert len(run.positions("cloudformation", "delete-stack")) == 1
    assert run.state["stack"] == "DELETE_FAILED" and run.state["secrets"] == SECRETS and run.state["scheduled"] == []
    assert f"DocumentDB cluster {CLUSTER} is not confirmed gone" in result.stderr
    assert "is gone\n" not in result.stdout


def test_a_cluster_that_can_no_longer_be_read_is_not_taken_for_gone(by_hand) -> None:
    """Credentials that expire during the wait: every read fails, none of them says "not found"."""
    run = by_hand(failing={"cluster-read": list(range(3, 200))})
    result = run.run(step_3())
    assert run.state["stack"] == "DELETE_FAILED" and run.state["secrets"] == SECRETS and run.state["scheduled"] == []
    assert len(run.positions("cloudformation", "delete-stack")) == 1
    assert f"DocumentDB cluster {CLUSTER} is not confirmed gone" in result.stderr


def test_a_cluster_that_cannot_be_read_after_the_first_delete_is_left_in_place(by_hand) -> None:
    """The read of the cluster's state fails for another reason than "not found". The step says
    so with the answer it got, and does not go on to ask whether the cluster is gone."""
    run = by_hand(failing={"cluster-read": [2]})
    result = run.run(step_3())
    assert run.changes() == ["cloudformation delete-stack"]
    assert len(run.positions("docdb", "describe-db-clusters")) == 2
    assert run.state["stack"] == "DELETE_FAILED" and run.state["cluster"] == "available"
    assert run.state["protected"] is True and run.state["secrets"] == SECRETS and run.state["scheduled"] == []
    assert f"DocumentDB cluster {CLUSTER} could not be read, so it is left in place:" in result.stderr
    assert "rds:DescribeDBClusters" in result.stderr
    assert "is not confirmed gone" not in result.stderr
    assert result.stderr.count("Step 3 did not finish") == 1


def test_a_second_delete_that_fails_keeps_the_secrets_and_the_key(by_hand) -> None:
    run = by_hand(other_failure=True)
    result = run.run(step_3())
    assert run.state["stack"] == "DELETE_FAILED" and run.state["cluster"] == "GONE"
    assert run.state["secrets"] == SECRETS and run.state["scheduled"] == []
    assert f"{REGISTRY} was not deleted, so the two secrets and the encryption key" in result.stderr
    assert "Registry stack deleted" not in result.stdout
    assert result.stderr.count("Step 3 did not finish") == 1

    # The reader fixed the other reason and pastes step 3 again, in a new shell: the cluster is
    # gone, so its key is not known any more, and the step says how to find it.
    run.change(other_failure=False)
    again = run.run(step_3())
    assert again.returncode == 0, said(again)
    assert run.state["stack"] == "GONE" and run.state["secrets"] == [] and run.state["scheduled"] == []
    assert "Registry stack deleted" in again.stdout
    assert "the encryption key of the cluster is not known here" in again.stderr
    assert "Name=workshop-documentdb-kms" in again.stderr


def test_a_second_paste_in_the_same_shell_still_knows_the_key(by_hand) -> None:
    """The first paste read the key id and ended before it scheduled the key."""
    run = by_hand(failing={"key-schedule": [1]})
    result = run.run(step_3(), times=2)
    assert run.everything_is_gone(), said(result)
    assert len(run.positions("kms", "schedule-key-deletion")) == 2
    assert f"encryption key {KEY} was NOT scheduled for deletion" in result.stderr
    assert result.stderr.count("Step 3 did not finish") == 1
    assert f"Scheduled encryption key {KEY} for deletion on" in result.stdout


def test_a_key_that_is_already_scheduled_is_said_so(by_hand) -> None:
    keys = {KEY: "PendingDeletion", OLDER_KEY: "Enabled"}
    run = by_hand(keys=keys)
    result = run.run(step_3())
    assert result.returncode == 0, said(result)
    assert f"Encryption key {KEY} is already scheduled for deletion" in result.stdout
    assert "ERROR" not in said(result) and "did not finish" not in said(result)
    assert run.state["scheduled"] == []


def test_a_key_id_the_shell_still_holds_is_named_when_it_is_scheduled(by_hand) -> None:
    """The cluster is gone when the step starts and the shell holds a key id from an earlier
    paste. The step uses it, and says which key that is."""
    run = by_hand(stack="GONE", cluster="GONE", secrets=[])
    result = run.run(step_3(), first=f"DOCDB_KEY={OLDER_KEY}; ")
    assert result.returncode == 0, said(result)
    assert run.state["scheduled"] == [OLDER_KEY]
    assert f"Scheduled encryption key {OLDER_KEY} for deletion on" in result.stdout


@pytest.mark.parametrize("plan, words", [("secret-read", "could not be read, so it is left in place"),
                                         ("secret-delete", "was NOT deleted")])
def test_a_secret_that_is_left_is_reported_and_a_new_paste_removes_it(by_hand, plan: str, words: str) -> None:
    run = by_hand(failing={plan: [1]})
    result = run.run(step_3())
    assert run.state["secrets"] == [SECRETS[0]]
    assert f"secret {SECRETS[0]} {words}" in result.stderr
    assert result.stderr.count("Step 3 did not finish") == 1
    again = run.run(step_3())
    assert run.state["secrets"] == [] and "ERROR" not in said(again)
    assert f"Deleted secret: {SECRETS[0]}" in again.stdout and f"Secret {SECRETS[1]}: already gone" in again.stdout


def test_step_3_goes_by_names_and_says_so(by_hand) -> None:
    """A cluster of the Workshop's name whose stack is gone (deleted in the console with the
    cluster retained) is removed with its secrets and its key. The page says that the step
    goes by names."""
    run = by_hand(stack="GONE", members=0)
    result = run.run(step_3())
    assert result.returncode == 0, said(result)
    assert run.everything_is_gone()
    assert run.changes() == ["docdb modify-db-cluster", "docdb delete-db-cluster", "secretsmanager delete-secret",
                             "secretsmanager delete-secret", "kms schedule-key-deletion"]
    assert f"No stack named {REGISTRY} in {REGION}" in result.stdout
    comment = "\n".join(line for line in step_3().splitlines() if line.startswith("#"))
    assert "The step goes by names" in comment and "also when no Registry stack is left that owns it" in comment
    assert "goes by the workshop's fixed names" in fallback()


# ----------------------------------------------------------------------------
# Step 3: what it decides by
# ----------------------------------------------------------------------------

def test_step_3_keeps_no_answer_in_a_file_of_a_fixed_name() -> None:
    """A file of a fixed name under /tmp can be one that an earlier paste or another user left,
    and one that this shell cannot write: the command is then not run, and what the file
    holds is another call's answer."""
    assert "/tmp/" not in step_3()
    assert "STEP3_TMP=$(mktemp)" in step_3()


def test_a_file_that_a_paste_leaves_behind_is_seen_here(by_hand) -> None:
    """The check that step 3 removes its file is worth something only when a file that is left
    is seen, wherever `mktemp` makes it on this system."""
    run = by_hand()
    result = run.run("STEP3_TMP=$(mktemp)\n")
    assert result.returncode == 0, said(result)
    left = run.files_left()
    assert left != [], "a file that mktemp made and nothing removed is not seen"
    for path in run.made.read_text().split():
        os.unlink(path)
    assert run.files_left() == []


@pytest.mark.parametrize("first", ["set -o noclobber; ", "set -C; "])
def test_step_3_works_in_a_shell_that_does_not_overwrite_files(by_hand, first: str) -> None:
    """With `noclobber` a plain `>` on a file that exists fails, and the command behind it is not run."""
    run = by_hand()
    result = run.run(step_3(), times=2, first=first)
    assert result.returncode == 0, said(result)
    assert run.everything_is_gone(), said(result)
    assert "ERROR" not in said(result) and "did not finish" not in said(result)
    # What bash and zsh say when a redirection is refused for this reason.
    assert "cannot overwrite existing file" not in result.stderr and "file exists" not in result.stderr, result.stderr
    assert len(run.positions("kms", "schedule-key-deletion")) == 1
    assert run.files_left() == []


@pytest.mark.parametrize("first, changes, afterwards", [
    ("export AWS_CLI_ERROR_FORMAT=json; ", {}, "json"),
    ("export AWS_CLI_ERROR_FORMAT=text; ", {}, "text"),
    ("", {"cli_error_format": "json"}, "not set"),
], ids=["the variable says json", "the variable says text", "the config file says json"])
def test_step_3_works_whatever_error_format_the_shell_has_set_for_the_cli(
        by_hand, first: str, changes: dict, afterwards: str) -> None:
    """AWS CLI 2 names the operation that failed in two of its six error formats only. The step
    reads that text to tell a stack and a key that are gone from a call that failed, so it asks
    for the form that it reads, for each of its calls and for no longer: the shell holds
    afterwards the format that it held before."""
    run = by_hand(**changes)
    result = run.run(step_3(), times=2, first=first,
                     last='; printf "the format of the shell afterwards: %s\\n" "${AWS_CLI_ERROR_FORMAT-not set}"')
    assert result.returncode == 0, said(result)
    assert run.everything_is_gone(), said(result)
    second = result.stdout.split(f"Scheduled encryption key {KEY}")[1]
    assert f"No stack named {REGISTRY} in {REGION}" in second
    assert "ERROR" not in said(result) and "did not finish" not in said(result)
    assert result.stdout.endswith(f"the format of the shell afterwards: {afterwards}\n"), result.stdout[-200:]

    # The shell holds the id of a key that no longer exists.
    gone = by_hand(stack="GONE", cluster="GONE", secrets=[], keys={}, **changes)
    result = gone.run(step_3(), first=first + f"DOCDB_KEY={OLDER_KEY}; ")
    assert result.returncode == 0, said(result)
    assert f"KMS says that encryption key {OLDER_KEY} does not exist, so there is nothing to schedule" in result.stdout
    assert "ERROR" not in said(result) and "did not finish" not in said(result)


@pytest.mark.parametrize("first, afterwards", [("IFS=,; ", ","), ("IFS=$'\\n'; ", "\n")],
                         ids=["a comma", "a newline"])
def test_step_3_works_in_a_shell_whose_field_separator_holds_no_tab(by_hand, first: str, afterwards: str) -> None:
    """The CLI separates the state of the cluster, its deletion protection and the number of its
    instances with tabs. The step splits them at blanks, tabs and newlines, whatever `IFS` the
    shell has, and the shell holds afterwards the `IFS` that it held before."""
    run = by_hand()
    result = run.run(step_3(), first=first,
                     last='; printf "the separator of the shell afterwards: [%s]\\n" "$IFS"')
    assert result.returncode == 0, said(result)
    assert run.everything_is_gone(), said(result)
    assert "ERROR" not in said(result) and "did not finish" not in said(result)
    assert result.stdout.endswith(f"the separator of the shell afterwards: [{afterwards}]\n"), result.stdout[-200:]


def test_a_temporary_file_that_cannot_be_made_stops_the_step_before_its_first_call(by_hand) -> None:
    run = by_hand()
    run.stand_in("mktemp", "echo 'mktemp: no space left on device' >&2\nexit 1")
    result = run.run(step_3())
    assert run.calls == []
    nothing_was_changed(run)
    assert "Step 3 did not finish: mktemp could not make a temporary file, so nothing is deleted." in result.stderr
    assert result.stderr.count("Step 3 did not finish") == 1


def test_a_temporary_file_that_cannot_be_written_stops_the_step_before_its_first_call(by_hand) -> None:
    """The command is not run when its error text has nowhere to go, and the call counts as one
    that failed for another reason than "not found"."""
    run = by_hand()
    run.stand_in("mktemp", f"echo '{run.folder}/no-such-folder/answers'")
    result = run.run(step_3())
    assert run.calls == []
    nothing_was_changed(run)
    assert f"DocumentDB cluster {CLUSTER} could not be read, so nothing is deleted:" in result.stderr
    assert f"the temporary file of this step could not be written: {run.folder}/no-such-folder/answers" in result.stderr
    assert result.stderr.count("Step 3 did not finish") == 1


def test_a_file_that_stops_being_writable_does_not_pass_on_the_answer_of_the_call_before(by_hand) -> None:
    """The first secret is gone and the second exists. After the read of the first, the file of
    the step can no longer be written: a `cat` in front of the real one puts a folder in its
    place. The read of the second secret is then not run and counts as failed. It is not
    decided by the "not found" that the read before it left behind."""
    run = by_hand(stack="GONE", cluster="GONE", secrets=[SECRETS[1]])
    run.stand_in("cat", f'{CAT} "$1"; status=$?\n'
                        f'case "$({CAT} "$1" 2> /dev/null)" in *ResourceNotFoundException*)\n'
                        '  rm -f "$1"; mkdir "$1" ;;\nesac\nexit $status')
    result = run.run(step_3())
    # What is left is the folder that this test put in the place of the file. It is removed
    # here, before the first assertion, so that a test that fails leaves nothing behind.
    left = [made for made in run.made.read_text().split() if os.path.exists(made)]
    folders = [made for made in left if os.path.isdir(made)]
    for folder in folders:
        os.rmdir(folder)
    assert run.changes() == [] and run.state["secrets"] == [SECRETS[1]]
    assert len(run.positions("secretsmanager", "describe-secret")) == 1
    assert f"Secret {SECRETS[0]}: already gone" in result.stdout
    assert f"Secret {SECRETS[1]}: already gone" not in result.stdout
    assert f"secret {SECRETS[1]} could not be read, so it is left in place:" in result.stderr
    assert "the temporary file of this step could not be written: " in result.stderr
    assert result.stderr.count("Step 3 did not finish") == 1
    assert len(left) == 1 and folders == left, left
    assert run.files_left() == []


@pytest.mark.parametrize("read, words", [
    (1, f"the state of {REGISTRY} could not be read, so nothing is deleted"),
    (2, "state now: UNREADABLE"),
], ids=["before the delete", "after the delete"])
def test_an_error_that_only_holds_the_words_does_not_exist_is_not_an_absent_stack(by_hand, read: int, words: str) -> None:
    """The sign-in ran out: "Error loading SSO Token: Token for workshop does not exist". Only
    CloudFormation's own answer to DescribeStacks says that the stack is gone."""
    run = by_hand(failing={"stack-read-token": [read]})
    result = run.run(step_3())
    assert words in result.stderr
    assert "No stack named" not in result.stdout and "Registry stack deleted" not in result.stdout
    assert run.changes() == ([] if read == 1 else ["cloudformation delete-stack"])
    state = run.state
    assert state["cluster"] == "available" and state["protected"] is True
    assert state["secrets"] == SECRETS and state["scheduled"] == []
    assert result.stderr.count("Step 3 did not finish") == 1
    assert run.files_left() == []


# ----------------------------------------------------------------------------
# Step 3: what it says, and what it asks for once only
# ----------------------------------------------------------------------------

def test_a_cluster_with_an_instance_and_no_stack_is_not_blamed_on_a_stack(by_hand) -> None:
    """The stack is gone and a cluster of the name still has its instance. No stack will delete
    that instance, and the step deletes none."""
    run = by_hand(stack="GONE")
    result = run.run(step_3())
    assert run.changes() == []
    assert f"DocumentDB cluster {CLUSTER} still has an instance" in result.stderr
    assert f"no stack named {REGISTRY}" in result.stderr and "This step deletes no instance." in result.stderr
    assert "The cluster is not changed." in result.stderr
    assert "The instance belongs to the Registry stack" not in result.stderr
    assert "Read the events of the stack" not in result.stderr
    assert run.state["cluster"] == "available" and run.state["protected"] is True and run.state["secrets"] == SECRETS


def test_a_stack_that_stops_for_another_reason_with_the_cluster_gone_is_deleted_once(by_hand) -> None:
    """An earlier paste removed the cluster, and the stack is DELETE_FAILED for a reason of its
    own. One delete is asked for, and the cluster is not named as the reason."""
    run = by_hand(stack="DELETE_FAILED", cluster="GONE", protected=False, members=0, other_failure=True)
    result = run.run(step_3())
    assert run.changes() == ["cloudformation delete-stack"]
    assert "stopped at DELETE_FAILED, and no DocumentDB" in result.stderr
    assert "Read" in result.stderr and "the events of the stack, fix what they report, then paste step 3 again." in result.stderr
    assert "as expected while the cluster is retained" not in said(result)
    assert "Registry stack deleted" not in result.stdout
    assert run.state["stack"] == "DELETE_FAILED" and run.state["secrets"] == SECRETS and run.state["scheduled"] == []
    assert result.stderr.count("Step 3 did not finish") == 1

    # The reason is fixed: the next paste deletes the stack and the secrets.
    run.change(other_failure=False)
    again = run.run(step_3())
    assert again.returncode == 0, said(again)
    assert run.changes() == ["cloudformation delete-stack", "secretsmanager delete-secret", "secretsmanager delete-secret"]
    assert run.state["stack"] == "GONE" and run.state["secrets"] == []


def test_a_second_delete_the_waiter_did_not_see_end_keeps_the_secrets_and_the_key(by_hand) -> None:
    """The step goes by the state it reads after the wait, and says which state that is."""
    run = by_hand(failing={"wait": [2]})
    result = run.run(step_3())
    assert run.state["stack"] == "DELETE_IN_PROGRESS" and run.state["cluster"] == "GONE"
    assert run.state["secrets"] == SECRETS and run.state["scheduled"] == []
    assert f"{REGISTRY} was not deleted, so the two secrets and the encryption key" in result.stderr
    assert "state now: DELETE_IN_PROGRESS" in result.stderr
    assert "The state could not be read" not in result.stderr
    assert "Registry stack deleted" not in result.stdout
    assert result.stderr.count("Step 3 did not finish") == 1

    # A new paste, in a new shell, waits for that delete and finishes the step.
    again = run.run(step_3())
    assert again.returncode == 0, said(again)
    assert "Registry stack deleted" in again.stdout
    assert run.state["stack"] == "GONE" and run.state["secrets"] == []
    assert "the encryption key of the cluster is not known here" in again.stderr


def test_a_stack_that_cannot_be_read_after_its_second_delete_keeps_the_secrets_and_the_key(by_hand) -> None:
    """The second delete stopped for a reason of the stack's own, and the read after it failed:
    the sign-in ran out during the wait. A state that could not be read is not a stack that is
    gone, and the reason of the failed read is shown with it."""
    run = by_hand(other_failure=True, failing={"stack-read": [3]})
    result = run.run(step_3())
    assert run.changes() == ["cloudformation delete-stack", "docdb modify-db-cluster", "docdb delete-db-cluster",
                             "cloudformation delete-stack"]
    assert run.positions("secretsmanager", "describe-secret") == []
    assert run.state["stack"] == "DELETE_FAILED" and run.state["cluster"] == "GONE"
    assert run.state["secrets"] == SECRETS and run.state["scheduled"] == []
    assert f"{REGISTRY} was not deleted, so the two secrets and the encryption key" in result.stderr
    assert "state now: UNREADABLE" in result.stderr
    assert result.stderr.index("The state could not be read:") < result.stderr.index("cloudformation:DescribeStacks")
    assert "Registry stack deleted" not in result.stdout and "Deleted secret" not in result.stdout
    assert result.stderr.count("Step 3 did not finish") == 1
    assert run.files_left() == []


def test_a_second_delete_that_cloudformation_refuses_ends_the_step_there(by_hand) -> None:
    """The stack is not waited for and not read again after a delete that was not accepted,
    and the reason is given once."""
    run = by_hand(failing={"delete-call": [2]})
    result = run.run(step_3())
    assert run.changes() == ["cloudformation delete-stack", "docdb modify-db-cluster", "docdb delete-db-cluster",
                             "cloudformation delete-stack"]
    assert run.calls[-1][:2] == ["cloudformation", "delete-stack"]
    assert len(run.positions("cloudformation", "wait")) == 1
    assert run.state["stack"] == "DELETE_FAILED" and run.state["cluster"] == "GONE"
    assert run.state["secrets"] == SECRETS and run.state["scheduled"] == []
    assert f"CloudFormation did not accept the second delete of {REGISTRY}, so the" in result.stderr
    assert "two secrets and the encryption key are left in place. Paste step 3 again." in result.stderr
    assert f"{REGISTRY} was not deleted, so the two secrets and the encryption key" not in result.stderr
    assert result.stderr.count("ERROR:") == 1 and result.stderr.count("Step 3 did not finish") == 1
    assert "Registry stack deleted" not in result.stdout
    assert run.files_left() == []

    # The next paste, in a new shell, deletes the stack and the secrets.
    run.change(failing={})
    again = run.run(step_3())
    assert again.returncode == 0, said(again)
    assert run.changes() == ["cloudformation delete-stack", "secretsmanager delete-secret", "secretsmanager delete-secret"]
    assert run.state["stack"] == "GONE" and run.state["secrets"] == []
    assert "Registry stack deleted" in again.stdout


def test_a_delete_that_is_refused_because_of_an_instance_is_asked_once(by_hand) -> None:
    """The read saw no instance and the delete is refused for one. That answer carries the same
    error code as a cluster that is busy for a moment, and it is not one to wait for."""
    run = by_hand(failing={"cluster-delete-instance": "always"})
    result = run.run(step_3())
    assert len(run.positions("docdb", "delete-db-cluster")) == 1
    assert f"DocumentDB cluster {CLUSTER} was NOT deleted" in result.stderr and "DB instances" in result.stderr
    assert run.state["cluster"] == "available" and run.state["secrets"] == SECRETS and run.state["scheduled"] == []
    assert len(run.positions("cloudformation", "delete-stack")) == 1


# ----------------------------------------------------------------------------
# Step 3: the key id that the shell holds
# ----------------------------------------------------------------------------

def test_the_key_of_the_cluster_that_exists_wins_over_a_key_id_the_shell_holds(by_hand) -> None:
    """The shell holds the key id of an older cluster, from a paste for an earlier deployment.
    The key that is scheduled is the one the cluster of this deployment is encrypted with."""
    run = by_hand()
    result = run.run(step_3(), first=f"DOCDB_KEY={OLDER_KEY}; ")
    assert result.returncode == 0, said(result)
    assert run.everything_is_gone()
    assert run.state["scheduled"] == [KEY] and run.state["keys"][OLDER_KEY] == "Enabled"
    assert f"Scheduled encryption key {KEY} for deletion on" in result.stdout


def test_a_key_that_was_found_scheduled_is_forgotten_by_the_shell(by_hand) -> None:
    """A key whose deletion the reader cancels afterwards, to keep a snapshot, is not asked for
    again by a later paste in the same shell."""
    run = by_hand(keys={KEY: "PendingDeletion", OLDER_KEY: "Enabled"})
    result = run.run(step_3(), times=2)
    assert result.returncode == 0, said(result)
    assert len(run.positions("kms", "schedule-key-deletion")) == 1
    assert result.stdout.count(f"Encryption key {KEY} is already scheduled for deletion") == 1
    assert "the encryption key of the cluster is not known here" in result.stderr


def test_a_key_that_no_longer_exists_does_not_fail_every_later_paste(by_hand) -> None:
    """The shell holds a key id and KMS says that there is no such key. Nothing is left to
    schedule: the step says so, and the shell forgets the id."""
    run = by_hand(stack="GONE", cluster="GONE", secrets=[], keys={})
    result = run.run(step_3(), times=2, first=f"DOCDB_KEY={OLDER_KEY}; ")
    assert result.returncode == 0, said(result)
    assert len(run.positions("kms", "schedule-key-deletion")) == 1
    assert f"KMS says that encryption key {OLDER_KEY} does not exist, so there is nothing to schedule" in result.stdout
    assert "ERROR" not in said(result) and "did not finish" not in said(result)
    assert "the encryption key of the cluster is not known here" in result.stderr


def test_a_schedule_call_that_fails_for_another_reason_is_not_a_key_that_is_gone(by_hand) -> None:
    """The sign-in ran out before the last call: "Error loading SSO Token: Token for workshop does
    not exist". Only KMS's own answer says that there is no such key. The shell keeps the id,
    and the next paste schedules the key."""
    run = by_hand(failing={"key-schedule-token": [1]})
    result = run.run(step_3(), times=2)
    assert len(run.positions("kms", "schedule-key-deletion")) == 2
    assert result.stderr.count(f"encryption key {KEY} was NOT scheduled for deletion") == 1
    assert "Error loading SSO Token" in result.stderr
    assert "does not exist, so there is nothing to schedule" not in result.stdout
    assert result.stderr.count("Step 3 did not finish") == 1
    assert f"Scheduled encryption key {KEY} for deletion on" in result.stdout
    assert run.everything_is_gone(), said(result)


def test_a_key_id_of_another_region_is_not_a_key_that_is_gone(by_hand) -> None:
    """The shell holds a key id from a paste for another Region. KMS answers it with the error
    code of a key that is unknown and with another text (measured: "Invalid arn" and the name
    of that Region). The key can exist where it lives, so the step does not say that it is gone,
    and the shell keeps the id until the reader drops it."""
    run = by_hand(stack="GONE", cluster="GONE", secrets=[])
    result = run.run(step_3(), times=2, first=f"DOCDB_KEY={OTHER_REGION_KEY}; ")
    assert len(run.positions("kms", "schedule-key-deletion")) == 2
    assert result.stderr.count(f"encryption key {OTHER_REGION_KEY} was NOT scheduled for deletion") == 2
    assert f"Invalid arn {OTHER_REGION}" in result.stderr
    assert "does not exist, so there is nothing to schedule" not in result.stdout
    assert "run this before you paste again: unset DOCDB_KEY" in result.stderr
    assert result.stderr.count("Step 3 did not finish") == 2
    assert run.state["scheduled"] == []


def test_a_text_that_is_no_key_id_is_not_a_key_that_is_gone(by_hand) -> None:
    """The shell holds a text that is no key id, from a line that was mistyped. KMS answers it
    with the error code of a key that is unknown and with another text (measured: "Invalid
    keyId" and the text). The step does not say that a key is gone, and the shell keeps the
    text until the reader drops it."""
    run = by_hand(stack="GONE", cluster="GONE", secrets=[])
    result = run.run(step_3(), times=2, first="DOCDB_KEY=not-a-key; ")
    assert len(run.positions("kms", "schedule-key-deletion")) == 2
    assert result.stderr.count("encryption key not-a-key was NOT scheduled for deletion") == 2
    assert "Invalid keyId 'not-a-key'" in result.stderr
    assert "does not exist, so there is nothing to schedule" not in result.stdout
    assert "run this before you paste again: unset DOCDB_KEY" in result.stderr
    assert result.stderr.count("Step 3 did not finish") == 2
    assert run.state["scheduled"] == []


def test_a_key_that_cannot_be_scheduled_is_kept_and_the_step_says_how_to_drop_it(by_hand) -> None:
    run = by_hand(failing={"key-schedule": "always"})
    result = run.run(step_3(), times=2)
    assert len(run.positions("kms", "schedule-key-deletion")) == 2
    assert result.stderr.count(f"encryption key {KEY} was NOT scheduled for deletion") == 2
    assert "kms:ScheduleKeyDeletion" in result.stderr
    assert "run this before you paste again: unset DOCDB_KEY" in result.stderr
    assert result.stderr.count("Step 3 did not finish") == 2
    assert run.state["keys"][KEY] == "Enabled"
