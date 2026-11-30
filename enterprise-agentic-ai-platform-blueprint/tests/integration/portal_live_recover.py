#!/usr/bin/env python3
# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0
"""Put back what a live module of the Agent Factory Portal changed and could not put back itself.

The live modules that change something write every change they are about to
make into a state file, before they make it, and take it out again when it
was put back. A run that ends normally leaves no file. A run that was
killed outright (`kill -9`, a machine that went to sleep, AWS credentials
that ended) leaves the file as it was at that moment. This command reads it
and puts back what it lists:

    mapping           switches the sweeper's event source mapping on again
    containment       removes the portal's statement from the validation
                      Runtime's resource policy, with the cell account's
                      credentials
    dead_letter       takes the run's own message out of the dead-letter queue,
                      waiting for it if it has not been set aside yet (never
                      a purge)
    alarm             sets an alarm back to OK if it still holds the run's reason
    pipeline_execution
                      stops the executions of the release fixture pipeline that
                      the run started and that still wait at their approval:
                      the ones the pipeline service answered the run with, by
                      their ids. Only when a start of the run was never
                      answered is an execution taken by when it started, and
                      then only one that began within five minutes of that
                      start: what a person started by hand later is left
    proposals         rejects the change proposals of the run that still wait
                      for a decision, through the portal, as a user it makes
                      for that in a group that may decide, and deletes again.
                      Nothing is removed: a Workstream's history is never
                      shortened
    users             deletes the run's users from the portal's user pool
    federated_users   deletes the user pool profiles of the run's test people

Without --execute it lists what is pending and how to do each by hand. It
then changes nothing and makes no AWS call. With --execute each action is
repeated with growing pauses for up to 30 minutes. What was put back is taken
out of the file, and the file is removed when nothing is left. It can be run
as often as needed: putting back what was already put back does nothing.

    python3 tests/integration/portal_live_recover.py <state file>
    python3 tests/integration/portal_live_recover.py <state file> --execute

Credentials are taken as the live modules take them (the variables that
tests/integration/conftest.py reads). When the environment names no profile,
the profiles the run itself used are taken from the state file. They are
checked against the accounts of the run before anything is changed.

The command refuses a state file that names something a run of these modules
does not make: a user without the run's marker, a Runtime without the
validation tag, a mapping of another function, a pipeline without the fixture
tag, a portal that is not reached over TLS. It touches no proposal whose
reason does not name the run. It prints no account id.

Exit code: 0 when nothing is left (or nothing was asked to be changed), 1
when something is still pending, 2 when the file or the credentials are
refused, 130 when it was interrupted.
"""
from __future__ import annotations

import argparse
import importlib.util
import re
import sys
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

_SPEC = importlib.util.spec_from_file_location("portal_live_support", Path(__file__).with_name("portal_live_support.py"))
support = importlib.util.module_from_spec(_SPEC)
sys.modules["portal_live_support"] = support
_SPEC.loader.exec_module(support)

# The order in which changes are put back: what keeps an environment's background sweeps off
# first, the people's leftovers last.
ORDER = ("mapping", "containment", "dead_letter", "alarm", "pipeline_execution", "proposals", "users", "federated_users")
# The state file's key of the user a recovery makes to reject what a run left waiting.
RECOVERY_USER = "recovery_user"
# Where a portal's API is reached: over TLS, or on this machine (an offline rehearsal).
_API = re.compile(r"https://[A-Za-z0-9.-]+(:[0-9]+)?(/[A-Za-z0-9._~/-]*)?|http://127\.0\.0\.1:[0-9]+(/[A-Za-z0-9._~/-]*)?", re.ASCII)
_UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
# Said by `undo` for a message that has not been set aside yet and was not waited for.
STILL_TO_COME = "still to come"
Client = Callable[[str, str, str], Any]


def _refuse(key: str, why: str) -> support.Refused:
    return support.Refused(f"the state file's entry {key!r} {why}. Nothing was changed.")


def checked(journal: Any) -> list[tuple[str, dict[str, Any]]]:
    """The pending changes, in the order they are put back. Refuses a file that names what a run does not make.

    Everything is checked before anything is put back, so that a refusal
    leaves nothing half done.
    """
    run = journal.document["run"]
    entries: list[tuple[str, dict[str, Any]]] = []
    for key, entry in journal.document["pending"].items():
        kind = entry.get("kind") if isinstance(entry, dict) else None
        if kind not in ORDER:
            raise _refuse(key, "is of a kind this command does not know")
        if kind == "users":
            names = entry.get("usernames")
            if not isinstance(names, list) or not all(isinstance(n, str) and n.startswith(f"{run}-") for n in names):
                raise _refuse(key, f"names a user that does not carry the run's marker {run}")
        elif kind == "federated_users":
            names, addresses = entry.get("usernames"), entry.get("addresses")
            prefix = f"{support.FEDERATED_PROVIDER}_"
            if entry.get("provider") != support.FEDERATED_PROVIDER or not isinstance(names, list) or not isinstance(addresses, list):
                raise _refuse(key, "does not describe profiles of the portal's SAML provider")
            if not all(isinstance(n, str) and n.lower().startswith(prefix) for n in names):
                raise _refuse(key, f"names a user that is not a profile of the provider {support.FEDERATED_PROVIDER}")
        elif kind == "containment":
            try:
                support.runtime_parts(str(entry.get("runtime_arn")))
            except RuntimeError as error:
                raise _refuse(key, "does not name an AgentCore Runtime") from error
        elif kind == "mapping":
            if not _UUID.fullmatch(str(entry.get("uuid"))) or not entry.get("function"):
                raise _refuse(key, "does not name an event source mapping and its function")
        elif kind == "dead_letter":
            queues = (entry.get("dead_letter_queue"), entry.get("sweep_queue"))
            if not _UUID.fullmatch(str(entry.get("request_id"))) or not all(str(q).startswith("https://sqs.") for q in queues):
                raise _refuse(key, "does not name a contain and the two queues")
            if not isinstance(entry.get("deadline"), (int, float)):
                raise _refuse(key, "does not say until when its message can arrive")
        elif kind == "alarm" and not (isinstance(entry.get("name"), str) and entry["name"]):
            raise _refuse(key, "does not name an alarm")
        elif kind == "pipeline_execution":
            ids, pipeline = entry.get("execution_ids"), entry.get("pipeline")
            if not (isinstance(pipeline, str) and support.PIPELINE_NAME.fullmatch(pipeline)) or not isinstance(entry.get("since"), (int, float)):
                raise _refuse(key, "does not name a pipeline and the moment from which the run started its executions")
            if not isinstance(ids, list) or not all(isinstance(i, str) and support.EXECUTION_ID.fullmatch(i) for i in ids):
                raise _refuse(key, "names something that is not the id of a pipeline execution")
            # How many starts the run asked for, and when it asked for the last one. A state file
            # of an earlier version of the modules holds neither.
            asked, asked_at = entry.get("asked"), entry.get("asked_at")
            if "asked" in entry and (not isinstance(asked, int) or isinstance(asked, bool) or asked < len(ids) or not isinstance(asked_at, (int, float))):
                raise _refuse(key, "does not say how many executions the run asked for, and when")
        elif kind == "proposals":
            parts = (entry.get("tenant_id"), entry.get("agent_id"))
            if not all(isinstance(part, str) and support.WORKSTREAM_PART.fullmatch(part) for part in parts):
                raise _refuse(key, "does not name a Workstream by its tenant and its agent id")
            if not all(isinstance(entry.get(name), str) and entry[name] for name in ("pool", "client", "group")):
                raise _refuse(key, "does not name the user pool, its app client and the group of a person who may decide")
            # A token of a person who may decide is sent there, so it is not sent to anything a file can name.
            if not _API.fullmatch(str(journal.document.get("api") or "")):
                raise _refuse(key, "is of a run against something that is not a portal's API reached over TLS")
        entries.append((key, entry))
    return sorted(entries, key=lambda item: ORDER.index(item[1]["kind"]))


def describe(entry: dict[str, Any], document: dict[str, Any]) -> tuple[str, str]:
    """What is pending, and how a person puts it back. Neither holds an account id."""
    kind, region = entry["kind"], document.get("region")
    if kind == "mapping":
        return (
            f"the sweeper's event source mapping {entry['uuid']} was switched off: no background sweep runs",
            f"aws lambda update-event-source-mapping --uuid {entry['uuid']} --enabled --region {region}",
        )
    if kind == "containment":
        runtime_region, _account, runtime_id = support.runtime_parts(entry["runtime_arn"])
        return (
            f"the validation Runtime {runtime_id} was contained by this run",
            "release it in the portal as a second responder, or with the cell account's credentials remove the "
            f"statement {support.CONTAINMENT_SID} from the Runtime's resource policy (aws bedrock-agentcore-control "
            f"get-resource-policy, then put-resource-policy or delete-resource-policy, --region {runtime_region}; the "
            "Runtime's ARN is in the state file)",
        )
    if kind == "dead_letter":
        name = str(entry["dead_letter_queue"]).rsplit("/", 1)[-1]
        by = time.strftime("%H:%M:%S on %d %B", time.localtime(entry["deadline"]))
        return (
            f"sweep 2 of contain {entry['request_id']} was claimed and is set aside in the dead-letter queue {name} "
            f"(there by {by} at the latest), where it keeps the dead-letter alarm in ALARM",
            "once it is there, receive from that queue and delete the message that names that contain; never purge the queue",
        )
    if kind == "alarm":
        return (
            f"the alarm {entry['name']} was set to ALARM by hand",
            f'aws cloudwatch set-alarm-state --alarm-name {entry["name"]} --state-value OK --state-reason "restored by hand" '
            f"--region {region}",
        )
    if kind == "pipeline_execution":
        known = ", ".join(entry["execution_ids"]) or "not known by id"
        unanswered = _unanswered(entry)
        if unanswered:
            known += f"; and {unanswered} whose start was not answered, looked for by when it started"
        return (
            f"executions of the release fixture pipeline {entry['pipeline']} that this run started and that may still wait "
            f"at their approval ({known})",
            f"aws codepipeline list-pipeline-executions --pipeline-name {entry['pipeline']} --region {region} shows the ones "
            f"that are InProgress; for each: aws codepipeline stop-pipeline-execution --pipeline-name {entry['pipeline']} "
            f'--pipeline-execution-id <id> --abandon --reason "left by a live validation run" --region {region}',
        )
    if kind == "proposals":
        return (
            f"change proposals of this run for the Workstream {entry['tenant_id']}/{entry['agent_id']} that may still wait "
            f"for a decision (asked of the portal at {document.get('api')})",
            "sign in to the portal as a person who may decide changes of that Workstream, and reject every proposal that "
            f"waits and whose reason names {document['run']}",
        )
    pool = entry.get("pool") or document.get("pool")
    by_hand = f"aws cognito-idp admin-delete-user --user-pool-id {pool} --username <each of them> --region {region}"
    if kind == "users":
        return f"{len(entry['usernames'])} users of the user pool {pool}: {', '.join(entry['usernames'])}", by_hand
    known = ", ".join(entry["usernames"]) or "none by name"
    return (
        f"user pool profiles of the test people in the pool {pool}: {known}; and any profile of the provider "
        f"{entry['provider']} with one of the {len(entry['addresses'])} test addresses",
        by_hand,
    )


def _unanswered(entry: dict[str, Any]) -> int:
    """How many starts of a run were never answered with an execution id. One, for a state file that does not count them."""
    if "asked" not in entry:
        return 0 if entry["execution_ids"] else 1
    return entry["asked"] - len(entry["execution_ids"])


def _window(entry: dict[str, Any]) -> tuple[float | None, float | None]:
    """From when to when an execution is taken for the run's by its start alone, or (None, None): by its id only.

    A state file of an earlier version of the modules does not say how many
    starts were asked for. For such a file every execution that started
    after the run's first start is taken, as that version did.
    """
    if "asked" not in entry:
        return entry["since"], None
    return support.unanswered_window(entry["since"], entry["asked"], len(entry["execution_ids"]), entry.get("asked_at"))


def reject_what_waits(entry: dict[str, Any], document: dict[str, Any], idp: Any, journal: Any) -> str:
    """Reject the proposals of a run that still wait, as a second person who is made for it and deleted again.

    The run's own people cannot be signed in a second time: each set up a
    second factor when the run signed them in, and it is gone with the run.
    So one more user of the run is made in the group the run recorded, a
    group whose people may decide. It is on record in the state file before
    it exists, and is deleted whatever happens. Only a proposal that waits
    and whose reason names the run is rejected.
    """
    run, pool = document["run"], entry["pool"]
    people = support.LocalPersonas(idp, pool, entry["client"], run)
    name = f"{run}-recover@example.com"
    if journal is not None:
        journal.intend(RECOVERY_USER, "users", pool=pool, usernames=[name])
    try:
        # One that an earlier try left has a second factor nobody holds: it is made anew.
        support.delete_users(idp, pool, [name])
        token = people.add("recover", entry["group"])["IdToken"]
        where = (document["api"], token, entry["tenant_id"], entry["agent_id"], run)
        rejected = support.settle_proposals(*where, "reject")
        left = support.waiting_proposals(*where)
        if left:
            raise RuntimeError(f"{len(left)} proposals of this run still wait for a decision")
    finally:
        support.delete_users(idp, pool, [name])
        if journal is not None:
            journal.done(RECOVERY_USER)
    return f"{len(rejected)} rejected; none of this run's proposals waits any more"


def undo(
    entry: dict[str, Any], document: dict[str, Any], client: Client, say: Callable[[str], None], wait: bool, journal: Any = None
) -> str:
    """Put one change back. What was done; raises when it could not be done, so that it is tried again."""
    kind, region = entry["kind"], document.get("region")
    if kind == "mapping":
        functions = client("platform", "lambda", region)
        mapping = functions.get_event_source_mapping(UUID=entry["uuid"])
        # The function's name, without the version or alias a mapping's ARN can end with.
        named = str(mapping.get("FunctionArn", "")).partition(":function:")[2].split(":")[0]
        if named != entry["function"]:
            raise support.Refused(f"the event source mapping {entry['uuid']} is not the one of the function {entry['function']}")
        state = support.enable_mapping(functions, entry["uuid"])
        if state != "Enabled":
            raise RuntimeError(f"the event source mapping is {state}")
        return "Enabled"
    if kind == "containment":
        runtime_region = support.runtime_parts(entry["runtime_arn"])[0]
        return support.remove_own_statement(client("cell", "bedrock-agentcore-control", runtime_region), entry["runtime_arn"])
    if kind == "dead_letter":
        try:
            decode = support.product("portal_api.sweeps").decode
        except RuntimeError:
            decode = support.sweep_of  # this Python cannot import the product: the message is plain JSON
        removed, others, ended = support.take_out_when_set_aside(
            client("platform", "sqs", region),
            entry["dead_letter_queue"],
            entry["sweep_queue"],
            entry["request_id"],
            entry["deadline"],
            decode,
            say,
            describe(entry, document)[1],
            wait,
        )
        if ended == "removed":
            return f"{len(removed)} message removed, {others} of other contains left in place"
        if ended == "none":
            return "nothing was set aside, and the sweep queue is empty: nothing can come any more"
        if not wait:
            return STILL_TO_COME
        raise RuntimeError("its message is not in the dead-letter queue yet, and the sweep queue still holds messages")
    if kind == "alarm":
        return support.restore_alarm(client("platform", "cloudwatch", region), entry["name"], document["run"])
    if kind == "pipeline_execution":
        # Only a pipeline that carries the fixture tag is touched: `stop_executions` asks first, and raises `Refused` otherwise.
        run = document["run"]
        since, until = _window(entry)
        stopped = support.stop_executions(
            client("platform", "codepipeline", region),
            entry["pipeline"],
            entry["execution_ids"],
            since,
            f"Left by the live validation run {run}, which started it and ended without stopping it.",
            until=until,
            reason_by_start=f"Left by the live validation run {run}: a start of that run was not answered, and this execution began at that time.",
        )
        return f"{len(stopped)} stopped; none of this run's executions is on its way any more"
    idp = client("platform", "cognito-idp", region)
    if kind == "proposals":
        return reject_what_waits(entry, document, idp, journal)
    pool = entry.get("pool") or document.get("pool")
    if kind == "users":
        support.delete_users(idp, pool, entry["usernames"])
        return f"{len(entry['usernames'])} deleted or already gone"
    support.delete_users(idp, pool, entry["usernames"])
    strays = support.federated_profiles(idp, pool, entry["provider"], entry["addresses"])
    support.delete_users(idp, pool, strays)
    return f"{len(entry['usernames'])} known by name and {len(strays)} found by address: deleted or already gone"


def recover(
    journal: Any,
    client: Client,
    execute: bool,
    wait: bool = True,
    say: Callable[[str], None] = support.tell,
    limit: float | None = None,
) -> int:
    """List what a state file holds as pending and, with `execute`, put it back. The exit code."""
    document = journal.document
    entries = checked(journal)
    say(f"state file of the {document['module']} run {document['run']}, started {document.get('started_at')}: {len(entries)} pending")
    left: list[str] = []
    for key, entry in entries:
        what, by_hand = describe(entry, document)
        say(f"pending   {what}")
        say(f"by hand   {by_hand}")
        if not execute:
            continue
        try:
            outcome = support.insist(
                lambda entry=entry: undo(entry, document, client, say, wait, journal), f"putting back: {what}", say, f"By hand: {by_hand}", limit
            )
        except Exception:  # noqa: BLE001 - said by `insist`; what comes next is still put back
            left.append(key)
            continue
        if outcome == STILL_TO_COME:
            left.append(key)
            say("not yet   its message has not been set aside. Run this command again after the time above.")
            continue
        journal.done(key)
        say(f"put back  {outcome}")
    if not execute:
        say("dry run: nothing was changed (pass --execute)" if entries else "nothing is pending")
        return 0
    if journal.close(say):
        return 1
    say("everything this run changed is put back; the state file was removed")
    return 0


def needed_accounts(journal: Any) -> list[str]:
    """Which of the two accounts the pending changes are in: `platform`, `cell` or both."""
    kinds = {entry.get("kind") for entry in journal.document["pending"].values() if isinstance(entry, dict)}
    return [account for account, there in (("platform", kinds - {"containment"}), ("cell", kinds & {"containment"})) if there]


def check_credentials(journal: Any, client: Client) -> None:
    """Refuse at once, and before anything is put back, credentials that cannot be used or are of another account."""
    region = journal.document.get("region")
    for account in needed_accounts(journal):
        try:
            client(account, "sts", region)
        except support.Refused:
            raise
        except Exception as error:  # noqa: BLE001 - whatever it is, nothing was changed yet
            raise support.Refused(
                f"the {account} credentials cannot be used ({support.error_words(error)}). They are taken as the live modules "
                f"take them: set AWS_PROFILE_{'PLATFORM' if account == 'platform' else 'WORKLOAD'}, or the access key variables "
                "of that name. Nothing was changed"
            ) from error


def _clients(document: dict[str, Any]) -> Client:
    """Clients of the two accounts, with the credentials the live modules use. Each account is checked at its first use."""
    cell = [e["runtime_arn"] for e in document["pending"].values() if isinstance(e, dict) and e.get("kind") == "containment"]
    expected = {"platform": document.get("platform_account"), "cell": support.runtime_parts(cell[0])[1] if cell else None}
    sessions: dict[str, Any] = {}

    def client(account: str, service: str, region: str) -> Any:
        if account not in sessions:
            prefix = "PLATFORM" if account == "platform" else "WORKLOAD"
            session = support.session_for(prefix, region, (document.get("credentials") or {}).get(account))
            held = session.client("sts").get_caller_identity()["Account"]
            if expected[account] and held != expected[account]:
                raise support.Refused(
                    f"the {account} credentials belong to ...{held[-4:]}, and the run used ...{str(expected[account])[-4:]}"
                )
            sessions[account] = session
        return sessions[account].client(service, region_name=region)

    return client


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("state", help="the state file a live run left: portal-live-recover-<module>-<run>.json")
    parser.add_argument("--execute", action="store_true", help="put back what the file lists; default lists it and changes nothing")
    parser.add_argument("--no-wait", action="store_true", help="do not wait for a message that has not been set aside yet")
    args = parser.parse_args(argv)
    try:
        journal = support.Journal.read(args.state)
        if support.still_running(journal.document):
            pid = journal.document["pid"]
            raise support.Refused(
                f"the run that wrote {args.state} is still going (process {pid}). End it first with Ctrl-C or `kill {pid}`: "
                "it then puts back what it changed itself"
            )
        client = _clients(journal.document)
        if args.execute:
            checked(journal)
            check_credentials(journal, client)
        with support.cleanup_on_termination():
            return recover(journal, client, args.execute, not args.no_wait)
    except support.Refused as refusal:
        print(f"REFUSING: {support.redact(str(refusal))}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        print("interrupted. What is still pending is in the state file: run this command again", file=sys.stderr)
        return 130


if __name__ == "__main__":
    sys.exit(main())
