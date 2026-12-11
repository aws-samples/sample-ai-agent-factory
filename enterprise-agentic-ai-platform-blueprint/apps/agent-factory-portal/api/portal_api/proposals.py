# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0
"""Change proposals: what one person proposes for a Workstream, and what a second person decides. Pure, no AWS call.

Two things about a Workstream can be proposed in the portal: the mode of the
policy engine of its Tool Gateways (``LOG_ONLY`` to ``ENFORCE``, or back),
and the tools it subscribes to. One person proposes, and may take the
proposal back while it waits. A second person approves or rejects it. An
approval yields a change descriptor, a JSON document, and nothing else: the
portal holds no credential of any repository, opens no pull request and
changes nothing that is deployed.

**A descriptor takes effect only when it is merged and the Workload pipeline
has run with the new value.** Today that pipeline takes both values from CDK
context it was deployed with, not from a file of the repository
(``PIPELINE_SOURCE``), so the person who operates the pipeline applies a
merged descriptor. The descriptor says so itself.

This module holds what the read API and the two proposal functions share:
who may do what, the rules, how a proposal's state is read from the four
items it is made of, and the descriptor.

The rules. The first that fails decides.

- PRO-01: the role may propose, or decide, a change of this kind
  (``portal_api/authorities.py``).
- PRO-02: the caller holds the tenant of the Workstream. The tenant is the
  one the cells' configuration gives the Workstream, never one a
  registration claims. ``platform`` holds every tenant.
- PRO-03: the person who made a proposal does not decide it. ``platform``
  does not bypass it.
- PRO-04 (tool subscriptions): a tool to add is an APPROVED record of the
  Platform Registry, and a tool to remove is served by a Tool Gateway of the
  Workstream now.
- PRO-05 (a promotion to ``ENFORCE``): the promotion check of every Tool
  Gateway of the Workstream was read. ``clean`` passes. ``would_deny``
  passes only when the proposer acknowledged the denials. ``no_traffic`` and
  ``not_readable`` are refused.
- PRO-06: a Workstream holds at most ``MAX_OPEN`` proposals that wait, and
  at most one of them is a change of the policy mode. They are counted over
  the Workstream's newest ``COUNT_LIMIT`` proposals; a Workstream that holds
  more takes no further proposal.
- PRO-07: only the person who made a proposal takes it back.
- PRO-08 (the policy mode): ``from`` is the mode the reader reports for
  every Tool Gateway of the Workstream now.

PRO-04, PRO-05 and PRO-08 are asked when a proposal is made and again when
it is approved. A rejection and a withdrawal need none of them.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from portal_api.authorities import (
    DECIDE_POLICY_MODE_ROLES,
    DECIDE_TOOL_SUBSCRIPTION_ROLES,
    PROPOSE_POLICY_MODE_ROLES,
    PROPOSE_TOOL_SUBSCRIPTION_ROLES,
)
from portal_api.config import Cell

KIND_POLICY_MODE, KIND_TOOL_SUBSCRIPTION = "policy_mode", "tool_subscription"
KINDS = (KIND_POLICY_MODE, KIND_TOOL_SUBSCRIPTION)
# The two modes a proposal can name, as the pipeline's context value spells them. Attaching a
# policy engine (OFF to LOG_ONLY) and removing one cannot be proposed: they need the role names
# of each account, which stay with the people who operate the pipeline.
LOG_ONLY, ENFORCE = "LOG_ONLY", "ENFORCE"
MODES = (LOG_ONLY, ENFORCE)
# What a proposal is: it waits, or it is settled one of three ways.
PROPOSED, APPROVED, REJECTED, WITHDRAWN = "proposed", "approved", "rejected", "withdrawn"
STATUSES = (PROPOSED, APPROVED, REJECTED, WITHDRAWN)

CREATE, WITHDRAW, APPROVE, REJECT = "create", "withdraw", "approve", "reject"
PROPOSER_ACTIONS = (CREATE, WITHDRAW)  # the proposer function's
DECIDER_ACTIONS = (APPROVE, REJECT)  # the change approver function's
# What the audit trail calls each. Release approval reads the approvals under the third name
# (``portal_api.aws.audit.PROPOSAL_APPROVE``); a test holds the two equal.
EVENT_ACTION = {
    CREATE: "proposal_create",
    WITHDRAW: "proposal_withdraw",
    APPROVE: "proposal_approve",
    REJECT: "proposal_reject",
}
# What a decision makes of a proposal.
DECIDED_STATUS = {APPROVE: APPROVED, REJECT: REJECTED}

REASON_MIN, REASON_MAX = 10, 500
# The most proposals of one Workstream that wait for a decision at one time (PRO-06).
MAX_OPEN = 10
# The most tool ids one proposal adds, and the most it removes.
MAX_TOOL_IDS = 20
# A tool id, as the agent governance schema writes one (``schemas/agent-governance-1.0.json``).
TOOL_ID_PATTERN = r"^[a-z0-9][a-z0-9-]{0,62}$"
# How many of a Workstream's newest proposals a list shows. An older one that still waits is listed too.
LIST_LIMIT = 100
# How many of a Workstream's newest proposals are read to find the ones that wait: by the rule
# about waiting proposals (PRO-06), and by a list, which keeps the older ones that still wait. A
# Workstream that holds more is not counted and takes no further proposal (``TOO_MANY_TO_COUNT``):
# a count over a part would let the newest proposals push the ones that wait out of it.
COUNT_LIMIT = 1000
# The most proposals one answer of the list holds, over every Workstream the caller reads. With
# the largest rows the API takes (40 tool ids of 63 characters, two reasons of 500 characters of
# four bytes each) that is under 5 MB, and a function may answer 6 MB.
LIST_TOTAL = 500

# The CDK context key the Workload pipeline takes each value from today.
CONTEXT_KEY = {
    KIND_POLICY_MODE: "agenticai/gatewayPolicyEngineMode",
    KIND_TOOL_SUBSCRIPTION: "agenticai/gaRegistryExpectedToolIds",
}

# --- a Workstream, and the id of a proposal ----------------------------------------------------------


@dataclass(frozen=True)
class Workstream:
    """A tenant and an agent id of the cells' configuration, with every cell that carries them."""

    tenant_id: str
    agent_id: str
    cells: tuple[Cell, ...]

    @property
    def environments(self) -> list[str]:
        return sorted({cell.environment for cell in self.cells})


def workstreams(cells: Iterable[Cell]) -> tuple[Workstream, ...]:
    """The Workstreams the cells make up, each once, in order of tenant and agent id."""
    found: dict[tuple[str, str], list[Cell]] = {}
    for cell in cells:
        found.setdefault((cell.tenant_id, cell.agent_id), []).append(cell)
    return tuple(Workstream(tenant, agent, tuple(found[(tenant, agent)])) for tenant, agent in sorted(found))


def workstream_named(cells: Iterable[Cell], tenant_id: str, agent_id: str) -> Workstream | None:
    """The configured Workstream with this tenant and agent id, or ``None``."""
    own = tuple(cell for cell in cells if (cell.tenant_id, cell.agent_id) == (tenant_id, agent_id))
    return Workstream(tenant_id, agent_id, own) if own else None


# A proposal's id names its Workstream and carries a serial: ``<tenant>.<agent id>.<serial>``. The
# serial is the second the proposal was made and twelve hexadecimal digits, so serials sort by
# that time. Neither a tenant nor an agent id holds a dot. ASCII only, applied with ``fullmatch``.
_SLUG = r"[A-Za-z0-9][A-Za-z0-9_-]{0,127}"
SERIAL_PATTERN = r"[0-9]{8}T[0-9]{6}Z-[0-9a-f]{12}"
_SERIAL = re.compile(SERIAL_PATTERN, re.ASCII)
_PROPOSAL_ID = re.compile(rf"(?P<tenant>{_SLUG})\.(?P<agent>{_SLUG})\.(?P<serial>{SERIAL_PATTERN})", re.ASCII)


@dataclass(frozen=True)
class ProposalRef:
    """What a proposal's id says: the Workstream it is for, and its serial there."""

    tenant_id: str
    agent_id: str
    serial: str


def new_serial(stamp: str, random_hex: str) -> str:
    """The serial of a proposal made at ``stamp`` (an audit time, ``YYYY-MM-DDTHH:MM:SS.ffffffZ``)."""
    serial = f"{stamp[0:4]}{stamp[5:7]}{stamp[8:10]}T{stamp[11:13]}{stamp[14:16]}{stamp[17:19]}Z-{random_hex[:12]}"
    if not _SERIAL.fullmatch(serial):
        raise ValueError("a proposal's serial could not be made from this time")
    return serial


def proposal_id(tenant_id: str, agent_id: str, serial: str) -> str:
    return f"{tenant_id}.{agent_id}.{serial}"


def parse_proposal_id(value: Any) -> ProposalRef | None:
    """The Workstream and the serial an id names, or ``None`` for anything that is not a proposal's id."""
    found = _PROPOSAL_ID.fullmatch(value) if isinstance(value, str) else None
    return ProposalRef(found["tenant"], found["agent"], found["serial"]) if found else None


# --- what is proposed ----------------------------------------------------------------------------------


def is_promotion(kind: str, change: Mapping[str, Any]) -> bool:
    """Whether a proposal switches a policy engine from logging to enforcing: the one change that needs the check."""
    return kind == KIND_POLICY_MODE and (change.get("from"), change.get("to")) == (LOG_ONLY, ENFORCE)


def tool_ids(change: Mapping[str, Any], name: str) -> list[str]:
    """The tool ids a change adds (``add``) or removes (``remove``). A list that is missing is empty."""
    value = change.get(name)
    return [item for item in value if isinstance(item, str)] if isinstance(value, list) else []


def valid_change(kind: str, change: Any) -> bool:
    """Whether a stored change is one of the two forms a proposal can hold."""
    if not isinstance(change, Mapping):
        return False
    if kind == KIND_POLICY_MODE:
        return set(change) == {"from", "to"} and (change["from"], change["to"]) in (
            (LOG_ONLY, ENFORCE),
            (ENFORCE, LOG_ONLY),
        )
    if kind == KIND_TOOL_SUBSCRIPTION:
        lists = [change.get("add"), change.get("remove")]
        return set(change) == {"add", "remove"} and all(
            isinstance(ids, list) and all(isinstance(item, str) for item in ids) for ids in lists
        )
    return False


# --- the rules -----------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Refusal:
    """Why a request is refused, and the HTTP status that goes with it: 403, or 409 when a state is what refuses."""

    status: int
    reason: str


# The rules that refuse a caller for who the caller is: the role, the tenant, and being (or not
# being) the person who made the proposal. Every other rule refuses for what the Workstream, the
# proposal or what is deployed is at that moment, whoever asks. Both kinds answer 403 (PRO-02 is
# answered 404), and every refusal's sentence ends with the id of its rule, so a front end that
# words a refusal tells the two apart by that id. One line, as a frozenset of rule ids, like the
# role lists of ``authorities.py``: the front end's tests can read it and hold their own list equal.
AUTHORITY_RULES = frozenset({"PRO-01", "PRO-02", "PRO-03", "PRO-07"})

PROPOSE_ROLES = {KIND_POLICY_MODE: PROPOSE_POLICY_MODE_ROLES, KIND_TOOL_SUBSCRIPTION: PROPOSE_TOOL_SUBSCRIPTION_ROLES}
DECIDE_ROLES = {KIND_POLICY_MODE: DECIDE_POLICY_MODE_ROLES, KIND_TOOL_SUBSCRIPTION: DECIDE_TOOL_SUBSCRIPTION_ROLES}
# Every role that may propose a change of some kind, and every role that may decide one.
ANY_PROPOSE_ROLES = PROPOSE_POLICY_MODE_ROLES | PROPOSE_TOOL_SUBSCRIPTION_ROLES
ANY_DECIDE_ROLES = DECIDE_POLICY_MODE_ROLES | DECIDE_TOOL_SUBSCRIPTION_ROLES

_KIND_SAID = {KIND_POLICY_MODE: "a change of the policy mode", KIND_TOOL_SUBSCRIPTION: "a change of tool subscriptions"}
_VERB = {CREATE: "proposed", WITHDRAW: "withdrawn", APPROVE: "approved", REJECT: "rejected"}

ROLE_REFUSED = "{what} needs the {roles} role; principal holds '{role}' (PRO-01-N)"
TENANT_REFUSED = "the principal does not hold the tenant of the Workstream (PRO-02-N)"
OWN_PROPOSAL = "the person who made a proposal cannot approve or reject it; a second person decides (PRO-03-N)"
TOOLS_NOT_APPROVED = (
    "not an approved record of the Platform Registry, so it cannot be subscribed to: {tools} (PRO-04-N)"
)
TOOLS_NOT_SERVED = (
    "not served by a Tool Gateway of this Workstream now, so there is nothing to remove: {tools} (PRO-04-N)"
)
CHECK_NOT_READ = (
    "the promotion check could not be read for {gateways}, so nothing says what enforcing would block; "
    "the proposal cannot be {verb} (PRO-05-N)"
)
CHECK_NO_TRAFFIC = (
    "the promotion check found no decision on a single action for {gateways} in its window, so nothing says "
    "what enforcing would block; the proposal cannot be {verb} (PRO-05-N)"
)
CHECK_WOULD_DENY = (
    "the promotion check counted {denials} decision(s) that would have been denied ({gateways}); the proposal "
    "goes on all the same only when its proposer acknowledges them, with acknowledge_denies in the request "
    "(PRO-05-N)"
)
CHECK_WOULD_DENY_NOW = (
    "the promotion check now counts {denials} decision(s) that would have been denied ({gateways}), and the "
    "proposal does not acknowledge them; reject it, and propose the change again with the acknowledgement "
    "(PRO-05-N)"
)
TOO_MANY_OPEN = (
    f"this Workstream already has {MAX_OPEN} proposals that wait for a decision, which is the most it can "
    "have; decide or withdraw one first (PRO-06-N)"
)
MODE_ALREADY_PROPOSED = (
    "a change of the policy mode of this Workstream already waits for a decision; decide or withdraw it "
    "first (PRO-06-N)"
)
TOO_MANY_TO_COUNT = (
    f"this Workstream holds more than {COUNT_LIMIT} proposals, which is more than are read to count the "
    "ones that wait for a decision; the count is not known, so no further proposal is taken (PRO-06-N)"
)
NOT_THE_PROPOSER = "only the person who made a proposal can withdraw it (PRO-07-N)"
NO_GATEWAY = (
    "no Tool Gateway that carries the tenant-id and agent-id tags of this Workstream was found in its cells, "
    "so the policy mode it is in now is not known (PRO-08-N)"
)
MODE_DIFFERS = (
    "the proposal starts from {expected}, and the reader reports another mode now: {found}; a change of "
    "mode is proposed from the mode every Tool Gateway of the Workstream is in (PRO-08-N)"
)
NOT_WAITING = "this proposal is {status}; only a proposal that waits for a decision can be {verb}"
# The mode of a gateway as the reader reports it, in the words of a proposal.
MODE_WORD = {"log_only": LOG_ONLY, "enforce": ENFORCE, "none": "no policy engine", "unknown": "not known"}


def _roles_said(roles: Iterable[str]) -> str:
    names = sorted(roles)
    return names[0] if len(names) == 1 else f"{', '.join(names[:-1])} or {names[-1]}"


def role_refusal(action: str, role: str, principal_id: str) -> Refusal | None:
    """PRO-01, before anything is looked up: the role may propose, or decide, a change of some kind."""
    if action not in EVENT_ACTION:
        return Refusal(403, f"unknown action '{action}' - fail closed")
    if not principal_id or not role:
        return Refusal(403, "missing or incomplete principal - fail closed")
    if action in PROPOSER_ACTIONS and role not in ANY_PROPOSE_ROLES:
        return Refusal(403, ROLE_REFUSED.format(what="a proposal", roles=_roles_said(ANY_PROPOSE_ROLES), role=role))
    if action in DECIDER_ACTIONS and role not in ANY_DECIDE_ROLES:
        what = "a decision on a proposal"
        return Refusal(403, ROLE_REFUSED.format(what=what, roles=_roles_said(ANY_DECIDE_ROLES), role=role))
    return None


def kind_refusal(action: str, kind: str, role: str) -> Refusal | None:
    """PRO-01 for one proposal: the role may propose, or decide, a change of this kind."""
    if kind not in KINDS:
        return Refusal(403, f"unknown kind '{kind}' - fail closed")
    roles = PROPOSE_ROLES[kind] if action in PROPOSER_ACTIONS else DECIDE_ROLES[kind]
    if role not in roles:
        what = f"{'a proposal of' if action in PROPOSER_ACTIONS else 'a decision on'} {_KIND_SAID[kind]}"
        return Refusal(403, ROLE_REFUSED.format(what=what, roles=_roles_said(roles), role=role))
    return None


def tenant_refusal(tenant_id: str, held_tenants: Iterable[str], holds_all_tenants: bool) -> Refusal | None:
    """PRO-02: the caller holds the tenant of the Workstream."""
    if not tenant_id:
        return Refusal(403, "the tenant of the Workstream cannot be determined - fail closed (PRO-02-N)")
    if not holds_all_tenants and tenant_id not in set(held_tenants):
        return Refusal(403, TENANT_REFUSED)
    return None


def has_part(action: str, kind: str, role: str, tenant_id: str, held_tenants: Iterable[str], all_tenants: bool) -> bool:
    """Whether a caller has a part in a proposal of this kind for this Workstream, as far as ``action`` goes.

    The role may take the action on a change of this kind, and the caller
    holds the Workstream's tenant. Only such a caller writes into a
    Workstream's history; a refusal of anyone else is logged.
    """
    return (
        role_refusal(action, role, "known") is None
        and kind_refusal(action, kind, role) is None
        and tenant_refusal(tenant_id, held_tenants, all_tenants) is None
    )


def own_refusal(principal_id: str, proposed_by: str) -> Refusal | None:
    """PRO-03: whoever made the proposal does not decide it."""
    if not proposed_by:
        return Refusal(403, "who made the proposal cannot be determined - fail closed (PRO-03-N)")
    return Refusal(403, OWN_PROPOSAL) if principal_id == proposed_by else None


def proposer_refusal(principal_id: str, proposed_by: str) -> Refusal | None:
    """PRO-07: only whoever made the proposal takes it back."""
    return None if proposed_by and principal_id == proposed_by else Refusal(403, NOT_THE_PROPOSER)


def status_refusal(action: str, status: str) -> Refusal | None:
    """A proposal that is settled is decided or withdrawn no more."""
    return None if status == PROPOSED else Refusal(409, NOT_WAITING.format(status=status, verb=_VERB[action]))


def open_refusal(kind: str, waiting_kinds: Sequence[str], counted: bool = True) -> Refusal | None:
    """PRO-06: the kinds of the Workstream's proposals that wait leave room for one more of this kind.

    ``waiting_kinds`` are the kinds of every proposal of the Workstream
    that waits. ``counted`` is false when they could not all be read (the
    Workstream holds more than ``COUNT_LIMIT`` proposals): how many wait is
    then not known, and the rule refuses rather than count a part.
    """
    if not counted:
        return Refusal(403, TOO_MANY_TO_COUNT)
    if len(waiting_kinds) >= MAX_OPEN:
        return Refusal(403, TOO_MANY_OPEN)
    if kind == KIND_POLICY_MODE and KIND_POLICY_MODE in waiting_kinds:
        return Refusal(403, MODE_ALREADY_PROPOSED)
    return None


def tools_refusal(
    add: Sequence[str], remove: Sequence[str], approved: Iterable[str], served: Iterable[str]
) -> Refusal | None:
    """PRO-04: every tool to add is an approved record, and every tool to remove is served now.

    ``approved`` are the tool ids of the APPROVED records of the Platform
    Registry, and ``served`` the tool ids the Tool Gateways of the Workstream
    serve. Each is asked for only when the change needs it.
    """
    known, there = set(approved), set(served)
    unknown = sorted(tool for tool in add if tool not in known)
    if unknown:
        return Refusal(403, TOOLS_NOT_APPROVED.format(tools=", ".join(unknown)))
    absent = sorted(tool for tool in remove if tool not in there)
    if absent:
        return Refusal(403, TOOLS_NOT_SERVED.format(tools=", ".join(absent)))
    return None


@dataclass(frozen=True)
class GatewayMode:
    """A Tool Gateway of the Workstream as a rule needs it: its name, its environment and its policy mode."""

    name: str
    environment: str | None
    mode: str  # none | log_only | enforce | unknown, as the reader reports it

    @property
    def said(self) -> str:
        where = f" ({self.environment})" if self.environment else ""
        return f"{self.name}{where}: {MODE_WORD.get(self.mode, self.mode)}"


def mode_refusal(expected: str, gateways: Sequence[GatewayMode]) -> Refusal | None:
    """PRO-08: every Tool Gateway of the Workstream is in the mode the proposal starts from."""
    if not gateways:
        return Refusal(409, NO_GATEWAY)
    differing = [gateway.said for gateway in gateways if MODE_WORD.get(gateway.mode) != expected]
    if differing:
        return Refusal(409, MODE_DIFFERS.format(expected=expected, found="; ".join(differing)))
    return None


# The verdicts of the promotion check (``portal_api/mappers/promotion.py``).
CLEAN, WOULD_DENY, NO_TRAFFIC, NOT_READABLE = "clean", "would_deny", "no_traffic", "not_readable"
# From the one that lets a promotion pass to the one that says least. Any other word says nothing.
_SEVERITY = {CLEAN: 0, WOULD_DENY: 1, NO_TRAFFIC: 2, NOT_READABLE: 3}


def _verdict(check: Mapping[str, Any]) -> str:
    verdict = check.get("verdict")
    return verdict if verdict in _SEVERITY else NOT_READABLE


def _gateways_said(checks: Iterable[Mapping[str, Any]]) -> str:
    return ", ".join(str(check.get("gateway_name") or check.get("gateway_id") or "a gateway") for check in checks)


def check_summary(checks: Sequence[Mapping[str, Any]], acknowledged: bool) -> dict[str, Any]:
    """The promotion checks of a Workstream's Tool Gateways as one check, to store with a proposal.

    ``checks`` holds one entry for each gateway: ``gateway_id``,
    ``gateway_name``, ``environment`` and, of its promotion check,
    ``verdict``, ``totals``, ``window``, ``check_sha256`` and ``warnings``.
    The verdict of the whole is the one that says least; the totals are
    sums, and a total that one gateway does not know is not known for the
    whole. ``check_sha256`` identifies what was counted: the SHA-256 of the
    summary as canonical JSON, without the hash and without the
    acknowledgement, which is the proposer's and not the check's.

    ``acknowledged`` is kept only with a check that counted denials
    (``would_deny``): an acknowledgement is of denials a person was shown.
    Sent with a check that counted none, it acknowledges nothing and is not
    recorded, so it cannot stand for denials that are counted later.
    """
    gateways = [
        {
            "gateway_id": check.get("gateway_id"),
            "gateway_name": check.get("gateway_name"),
            "environment": check.get("environment"),
            "verdict": _verdict(check),
            "totals": check.get("totals"),
            "check_sha256": check.get("check_sha256"),
            "warnings": list(check.get("warnings") or []),
        }
        for check in checks
    ]
    counted = [gateway["totals"] for gateway in gateways if isinstance(gateway["totals"], Mapping)]
    totals: dict[str, int | None] | None = None
    if counted and len(counted) == len(gateways):
        totals = {}
        for name in ("allow", "deny", "no_determining_policy", "mismatch_errors"):
            values = [each.get(name) for each in counted]
            totals[name] = sum(values) if all(isinstance(value, int) for value in values) else None
    summary: dict[str, Any] = {
        "verdict": max((gateway["verdict"] for gateway in gateways), key=_SEVERITY.__getitem__, default=NOT_READABLE),
        "totals": totals,
        "window": next((check.get("window") for check in checks if check.get("window")), None),
        "gateways": gateways,
    }
    summary["check_sha256"] = canonical_sha256(summary)
    summary["acknowledged"] = bool(acknowledged) and summary["verdict"] == WOULD_DENY
    return summary


def promotion_refusal(summary: Mapping[str, Any], acknowledged: bool, action: str) -> Refusal | None:
    """PRO-05: what the promotion checks of the Workstream's gateways let a promotion do.

    ``summary`` is ``check_summary`` of the checks that were just made, and
    ``acknowledged`` says whether the proposer acknowledged the denials:
    in the request, when a proposal is made, and as the proposal holds it,
    when one is approved. The acknowledgement is the proposer's alone: a
    person who approves cannot give it.
    """
    gateways = [gateway for gateway in summary.get("gateways") or [] if isinstance(gateway, Mapping)]
    verb = _VERB[action] if action == APPROVE else "made"
    unread = [gateway for gateway in gateways if _verdict(gateway) == NOT_READABLE]
    if unread or not gateways:
        return Refusal(403, CHECK_NOT_READ.format(gateways=_gateways_said(unread) or "this Workstream", verb=verb))
    quiet = [gateway for gateway in gateways if _verdict(gateway) == NO_TRAFFIC]
    if quiet:
        return Refusal(403, CHECK_NO_TRAFFIC.format(gateways=_gateways_said(quiet), verb=verb))
    denying = [gateway for gateway in gateways if _verdict(gateway) == WOULD_DENY]
    if denying and not acknowledged:
        totals = [gateway.get("totals") or {} for gateway in denying]
        denials = sum(int(each.get("deny") or 0) + int(each.get("no_determining_policy") or 0) for each in totals)
        sentence = CHECK_WOULD_DENY_NOW if action == APPROVE else CHECK_WOULD_DENY
        return Refusal(403, sentence.format(denials=denials, gateways=_gateways_said(denying)))
    return None


def allow_reason(action: str, kind: str, held: Sequence[str]) -> str:
    """What is recorded for an action that is allowed: the rules that held, by their ids."""
    what = {
        CREATE: f"proposal of {_KIND_SAID.get(kind, kind)}",
        WITHDRAW: "withdrawal of a proposal by the person who made it",
        APPROVE: f"approval of {_KIND_SAID.get(kind, kind)} by a second person",
        REJECT: f"rejection of {_KIND_SAID.get(kind, kind)} by a second person",
    }[action]
    return f"{what}; held: {', '.join(held)}"


# --- what a proposal is made of ---------------------------------------------------------------------------


def canonical(document: Any) -> str:
    """A document as canonical JSON: sorted keys, no white space, ASCII only."""
    return json.dumps(document, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


def canonical_sha256(document: Mapping[str, Any], without: str | None = None) -> str:
    """SHA-256 of a document as canonical JSON, without the field that holds the hash itself."""
    body = {key: value for key, value in document.items() if key != without}
    return hashlib.sha256(canonical(body).encode("utf-8")).hexdigest()


def as_built(document: Any) -> str:
    """A document as compact JSON with its fields in the order it was built in. ASCII only.

    For a document that people are handed as a file: read back, it has the
    fields in the order it was handed out in, so the file a page offers
    after a reload is the one the approval handed out, line for line.
    """
    return json.dumps(document, separators=(",", ":"), ensure_ascii=True)


def _object(text: str | None) -> dict[str, Any] | None:
    """A stored JSON object, or ``None`` when there is none or the text is not one."""
    if not text:
        return None
    try:
        value = json.loads(text)
    except ValueError:
        return None
    return value if isinstance(value, dict) else None


@dataclass(frozen=True)
class Made:
    """A proposal as it was made. Written once, by the proposer function."""

    proposal_id: str
    tenant_id: str
    agent_id: str
    kind: str
    change: dict[str, Any]
    reason: str
    proposed_by: str  # the subject of the person who made it: what the two-person rule compares
    proposed_by_label: str
    proposed_by_role: str
    proposed_at: str  # no event of the proposal is older
    request_id: str
    # A promotion: the promotion check as it stood when the proposal was made, with the proposer's
    # acknowledgement. ``None`` for every other proposal.
    check: dict[str, Any] | None = None

    @property
    def acknowledged(self) -> bool:
        """Whether the proposer acknowledged denials the check of the proposal counted.

        Only a check that counted denials holds an acknowledgement
        (``check_summary``). A stored one that says so beside any other
        verdict is not taken for one: nobody was shown a denial.
        """
        check = self.check or {}
        return check.get("acknowledged") is True and check.get("verdict") == WOULD_DENY

    def fields(self) -> dict[str, str | None]:
        return {
            "kind": "made",
            "proposal_id": self.proposal_id,
            "tenant_id": self.tenant_id,
            "agent_id": self.agent_id,
            "proposal_kind": self.kind,
            "change": canonical(self.change),
            "reason": self.reason,
            "proposed_by": self.proposed_by,
            "proposed_by_label": self.proposed_by_label,
            "proposed_by_role": self.proposed_by_role,
            "proposed_at": self.proposed_at,
            "request_id": self.request_id,
            "check": canonical(self.check) if self.check else None,
        }

    @classmethod
    def of(cls, fields: Mapping[str, str]) -> Made | None:
        """The proposal an item holds, or ``None`` for an item that is not a complete one."""
        ref = parse_proposal_id(fields.get("proposal_id"))
        kind, change = fields.get("proposal_kind") or "", _object(fields.get("change"))
        needed = ("reason", "proposed_by", "proposed_at", "request_id")
        if ref is None or change is None or not valid_change(kind, change) or not all(fields.get(n) for n in needed):
            return None
        if (ref.tenant_id, ref.agent_id) != (fields.get("tenant_id"), fields.get("agent_id")):
            return None
        return cls(
            proposal_id=str(fields["proposal_id"]),
            tenant_id=ref.tenant_id,
            agent_id=ref.agent_id,
            kind=kind,
            change=change,
            reason=str(fields["reason"]),
            proposed_by=str(fields["proposed_by"]),
            proposed_by_label=fields.get("proposed_by_label") or str(fields["proposed_by"]),
            proposed_by_role=fields.get("proposed_by_role") or "",
            proposed_at=str(fields["proposed_at"]),
            request_id=str(fields["request_id"]),
            check=_object(fields.get("check")),
        )


@dataclass(frozen=True)
class Withdrawal:
    """The claim of a withdrawal: the proposer asked to take the proposal back. Written once."""

    at: str
    reason: str
    request_id: str
    actor_subject: str
    actor_label: str
    actor_role: str

    def fields(self, proposal_id: str) -> dict[str, str | None]:
        return {"kind": "withdrawn", "proposal_id": proposal_id, **_actor_fields(self)}

    @classmethod
    def of(cls, fields: Mapping[str, str]) -> Withdrawal | None:
        return cls(**_actor_of(fields)) if _complete(fields) else None


@dataclass(frozen=True)
class Verdict:
    """The claim of a decision: the first decision a second person asked to record. Written once."""

    decision: str  # approve | reject
    at: str
    reason: str
    request_id: str
    actor_subject: str
    actor_label: str
    actor_role: str
    # An approval: the change descriptor, exactly as it was handed to the person who approved.
    descriptor: dict[str, Any] | None = None
    # The approval of a promotion: the promotion check as it stood when the proposal was approved.
    check: dict[str, Any] | None = None

    def fields(self, proposal_id: str, proposed_by: str) -> dict[str, str | None]:
        return {
            "kind": "verdict",
            "proposal_id": proposal_id,
            "proposed_by": proposed_by,
            "decision": self.decision,
            **_actor_fields(self),
            # In the order it was handed out in: every reader is sent the same file, line for line.
            "descriptor": as_built(self.descriptor) if self.descriptor else None,
            "check": canonical(self.check) if self.check else None,
        }

    @classmethod
    def of(cls, fields: Mapping[str, str]) -> Verdict | None:
        if not _complete(fields) or fields.get("decision") not in DECIDED_STATUS:
            return None
        descriptor = _object(fields.get("descriptor"))
        if fields.get("decision") == APPROVE and descriptor is None:
            return None  # an approval is its descriptor: without one it is not a complete item
        return cls(
            decision=str(fields["decision"]),
            descriptor=descriptor if fields.get("decision") == APPROVE else None,
            check=_object(fields.get("check")),
            **_actor_of(fields),
        )


def _actor_fields(item: Withdrawal | Verdict) -> dict[str, str | None]:
    return {
        "at": item.at,
        "reason": item.reason,
        "request_id": item.request_id,
        "actor_subject": item.actor_subject,
        "actor_label": item.actor_label,
        "actor_role": item.actor_role,
    }


def _complete(fields: Mapping[str, str]) -> bool:
    return all(fields.get(name) for name in ("at", "request_id", "actor_subject"))


def _actor_of(fields: Mapping[str, str]) -> dict[str, str]:
    return {
        "at": str(fields["at"]),
        "reason": fields.get("reason") or "",
        "request_id": str(fields["request_id"]),
        "actor_subject": str(fields["actor_subject"]),
        "actor_label": fields.get("actor_label") or str(fields["actor_subject"]),
        "actor_role": fields.get("actor_role") or "",
    }


def stands_fields(proposal_id: str, at: str, request_id: str) -> dict[str, str | None]:
    """The confirmation that a decision stands: written by the function that holds the claim, after its last look."""
    return {"kind": "stands", "proposal_id": proposal_id, "at": at, "request_id": request_id}


@dataclass(frozen=True)
class State:
    """A proposal and what was settled about it, as its four items say.

    Two functions settle a proposal, each in a partition the other cannot
    write: the proposer function withdraws it, the change approver function
    decides it. No write can span the two, so each claims first and looks
    for the other's claim afterwards, with a strongly consistent read:

    - a decision **stands** when, after its claim was written, no claim of
      a withdrawal was there. The function then confirms it (``stands``);
    - a withdrawal stands when, after its claim was written, no claim of a
      decision was there.

    Of two that claim at the same moment at least one sees the other, so
    never both stand. ``status`` reads the four items in that light:

    1. a decision that was confirmed decides: ``approved`` or ``rejected``;
    2. else a claim of a withdrawal says ``withdrawn``: also when a decision
       was claimed beside it and never confirmed, which nobody was told
       stands;
    3. else a claim of a decision decides, confirmed or not: nothing
       contests it, and what is missing is only its confirmation;
    4. else the proposal waits: ``proposed``.

    For the moment in which a decision and a withdrawal are being recorded
    side by side, a read can say ``withdrawn`` and the next one ``approved``,
    when the decision's confirmation arrives. Nothing else changes a status
    that is not ``proposed``.
    """

    made: Made
    withdrawal: Withdrawal | None = None
    verdict: Verdict | None = None
    stands: bool = False

    @property
    def status(self) -> str:
        if self.verdict is not None and self.stands:
            return DECIDED_STATUS[self.verdict.decision]
        if self.withdrawal is not None:
            return WITHDRAWN
        if self.verdict is not None:
            return DECIDED_STATUS[self.verdict.decision]
        return PROPOSED

    @property
    def decision(self) -> Verdict | None:
        """The decision that settled the proposal, or ``None`` when none did."""
        return self.verdict if self.status in (APPROVED, REJECTED) else None

    @property
    def descriptor(self) -> dict[str, Any] | None:
        """The change descriptor of an approved proposal, as it was handed out. ``None`` for every other."""
        return self.verdict.descriptor if self.verdict is not None and self.status == APPROVED else None


# --- the change descriptor -------------------------------------------------------------------------------

DESCRIPTOR_SCHEMA = "agenticai.portal-change-descriptor/1.0"

# Said in every descriptor: what the file is, and that it changes nothing by itself.
EFFECT = (
    "This file records a change that one person proposed and a second person approved in the Agent Factory "
    "Portal. It changes nothing by itself. It takes effect only when it is merged in the repository and the "
    "Workload pipeline of the Workstream has run with the new value."
)
# Where the Workload pipeline takes each value from today, as ``bin/agentic-ai-platform.ts`` and
# ``pipelines/workload-pipeline-stack.ts`` of the blueprint have it. A test reads those files,
# where they are beside the API, and fails when one of these sentences no longer holds. They are
# short on purpose: the front end puts the whole descriptor into the address of the repository
# host's new-file page, and offers that link only for an address of at most 6,000 characters. A
# test holds the size of a descriptor to what leaves room for the two people's reasons.
PIPELINE_SOURCE = {
    KIND_POLICY_MODE: (
        "Today the Workload pipeline takes the policy mode from the CDK context value "
        "agenticai/gatewayPolicyEngineMode that its stack was deployed with: OFF when it is not set, and one "
        "value for both stages.",
        "bin/agentic-ai-platform.ts reads it, and pipelines/workload-pipeline-stack.ts writes it into the Synth "
        "step as a --context argument.",
        "No file of the repository sets it, so merging this file changes no run of the pipeline. The person who "
        "operates the pipeline deploys the Workload pipeline stack again with the new value, and the mode "
        "changes when the pipeline has then run.",
    ),
    KIND_TOOL_SUBSCRIPTION: (
        "Today the Workload pipeline takes the tools of the Workstream from the CDK context value "
        "agenticai/gaRegistryExpectedToolIds that its stack was deployed with: a JSON list of tool ids, and one "
        "list for both stages.",
        "bin/agentic-ai-platform.ts reads it, and pipelines/workload-pipeline-stack.ts writes it into the Synth "
        "step as a --context argument and into the command of pipelines/resolve_ga_registry_context.py as "
        "--expected-tool-id arguments.",
        "No file of the repository sets it, so merging this file changes no run of the pipeline. The person who "
        "operates the pipeline deploys the Workload pipeline stack again with the new list, and the "
        "subscriptions change when the pipeline has then run.",
    ),
}
# What the portal checked when it approved, said in the descriptor: only what the change needed.
MODE_CHECKED = (
    "Every Tool Gateway of the Workstream that the portal's reader found was in the mode this change starts "
    "from when the proposal was approved."
)
ADD_CHECKED = "Each tool to add was an APPROVED record of the Platform Registry when the proposal was approved."
REMOVE_CHECKED = "Each tool to remove was served by a Tool Gateway of the Workstream when the proposal was approved."
PROMOTION_CHECKED = (
    "The promotion check of every Tool Gateway of the Workstream was read when the proposal was approved. "
    "Its counts are in promotion_check."
)
# What a descriptor holds of the promotion check that was made when its proposal was approved.
DESCRIPTOR_CHECK_FIELDS = ("verdict", "totals", "window", "check_sha256", "acknowledged")
CURRENT_LIST = "the list the Workload pipeline stack was deployed with, which the portal cannot read"
NEW_LIST = "that list with the tools to add added and the tools to remove taken out"


def descriptor_path(tenant_id: str, agent_id: str, serial: str) -> str:
    """Where a descriptor goes in the repository that receives the portal's descriptors: a relative path."""
    return f"changes/{tenant_id}/{agent_id}/{descriptor_file_name(serial)}"


def applies_to(kind: str, change: Mapping[str, Any]) -> dict[str, Any]:
    """The value a descriptor changes, by the context key the pipeline takes it from, and what it becomes."""
    if kind == KIND_POLICY_MODE:
        return {
            "context_key": CONTEXT_KEY[kind],
            "expected_current_value": change.get("from"),
            "new_value": change.get("to"),
        }
    return {
        "context_key": CONTEXT_KEY[kind],
        "expected_current_value": CURRENT_LIST,
        "new_value": NEW_LIST,
        "add": tool_ids(change, "add"),
        "remove": tool_ids(change, "remove"),
    }


def descriptor_file_name(serial: str) -> str:
    """The name of a descriptor's file: the last segment of its path in the repository."""
    return f"{serial}.json"


def descriptor_file(document: Mapping[str, Any]) -> str:
    """A descriptor as the file a person adds to the repository: indented JSON with a final newline.

    The fields are in the order the document holds them in, and nothing is
    escaped that JSON does not ask for. It is the text the front end writes
    from the same document, so whoever downloads the file is handed the same
    one, whichever way it is fetched.
    """
    return json.dumps(document, indent=2, ensure_ascii=False) + "\n"


def checked_sentences(kind: str, change: Mapping[str, Any]) -> list[str]:
    """What the portal checked about the deployed fleet when it approved a change: only what that change needed."""
    if kind == KIND_POLICY_MODE:
        return [MODE_CHECKED]
    said = []
    if tool_ids(change, "add"):
        said.append(ADD_CHECKED)
    if tool_ids(change, "remove"):
        said.append(REMOVE_CHECKED)
    return said


def descriptor(
    made: Made,
    *,
    environments: Sequence[str],
    approved_by_role: str,
    approved_at: str,
    approval_reason: str,
    approval_request_id: str,
    check: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """The change descriptor of an approval: what to change, where the pipeline takes it from, and who agreed.

    It names roles and the portal's request ids, and no person: who
    proposed and who approved are in the portal's audit trail under those
    ids. The reasons are the two people's own words. ``sha256`` is the
    SHA-256 of the document as canonical JSON without that field. Whoever
    merges the file compares it with the hash the proposal shows in the
    portal, and so can tell that it is the document that was approved. It
    is not a signature: the comparison is with the portal, never with the
    file alone.
    """
    ref = parse_proposal_id(made.proposal_id)
    serial = ref.serial if ref is not None else made.proposal_id
    checked = checked_sentences(made.kind, made.change)
    document: dict[str, Any] = {
        "schema_version": DESCRIPTOR_SCHEMA,
        "proposal_id": made.proposal_id,
        "kind": made.kind,
        "tenant_id": made.tenant_id,
        "agent_id": made.agent_id,
        "environments": list(environments),
        "change": made.change,
        "path": descriptor_path(made.tenant_id, made.agent_id, serial),
        "applies_to": applies_to(made.kind, made.change),
        "effect": EFFECT,
        "where_the_pipeline_takes_the_value": list(PIPELINE_SOURCE.get(made.kind, ())),
        "proposed": {
            "by_role": made.proposed_by_role,
            "at": made.proposed_at,
            "reason": made.reason,
            "request_id": made.request_id,
        },
        "approved": {
            "by_role": approved_by_role,
            "at": approved_at,
            "reason": approval_reason,
            "request_id": approval_request_id,
        },
    }
    if check is not None:
        checked.append(PROMOTION_CHECKED)
        # The verdict, the counts and the hash, which ties them to the check the portal holds
        # with the proposal. Not the gateways themselves: a descriptor names no resource.
        document["promotion_check"] = {name: check.get(name) for name in DESCRIPTOR_CHECK_FIELDS}
    document["checked"] = checked
    document["sha256"] = canonical_sha256(document, without="sha256")
    return document
