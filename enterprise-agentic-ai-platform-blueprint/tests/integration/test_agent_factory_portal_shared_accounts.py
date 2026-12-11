# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0
"""Live checks of what the Agent Factory Portal reports about accounts that several tenants share. Read-only.

In an account and Region where cells of more than one tenant run, the
account does not say whose a Runtime is: the Runtime's own `tenant-id` tag
does. The blueprint guards that tag with a service control policy (the
tenant-tag guard), and the portal reports for each shared account whether
the guard was found: `verified`, `not_found`, or `unknown` when it could not
be checked. It is a report and nothing else: who may contain an agent does
not depend on it. This module proves on a deployed portal that the report
says one of the three and why, that it is never `verified` or `not_found`
when the policies could not be read, that an agent's containment view says
the same as the fleet's list, and that a caller who holds one tenant of an
account is not told that others are there.

Every refusal has its positive twin in the same run:

  no token                            -> 401                a signed-in persona -> 200
  a user in no persona group          -> refused            (403 by the API, or 401 by the gateway
                                                             behind the distribution)
  a caller who reads one tenant of a
    shared account                    -> an empty list,     a caller who reads the fleet -> the
                                         and `shared_account:  account, its tenants and the state
                                         false` on the agent   of its guard
  an agent in an account of one
    tenant                            -> `shared_account:   an agent in a shared account ->
                                         false`, no state      `shared_account: true` and the state
                                                               the fleet's list gives its account
  a guard that could not be checked   -> `unknown` and why  a guard that was read -> `verified`
                                                               with the policy and where it is
                                                               attached, or `not_found` and why

It reads, and changes nothing but its own users: four users whose names
carry a per-run marker are created and exactly those are deleted. They are
on record in a state file before they are created
(portal-live-recover-shared-accounts-<run>.json in the report directory);
after `kill -9`: python3 tests/integration/portal_live_recover.py <state file> --execute

The guard is attached and detached by the organization's management stage,
never by this module. To see the state change, attach or detach it there,
wait for the 15 minutes the portal keeps a state, and name what is expected:
PORTAL_SHARED_ACCOUNTS_EXPECT_STATES.

This module changes no tag and asks the guard itself nothing: what it
compares is the portal's report with itself (the fleet's list, a tenant's
list, an agent's containment view) and with what is expected, and none of
those follows a tag. A live check that does ask the guard, with a tag
request to a Runtime or Tool Gateway whose tenant tag it has just changed,
must leave five minutes after the change and then ask until the answers
agree, before it calls an answer a difference. Measured on 2026-11-30, with
the guard's statements as an identity policy: a tag request was still
decided on the tag as it had been up to 244.5 seconds after a change, while
ListTagsForResource showed the new tag at once. Measured on 2026-12-01, with
the guard attached as a service control policy: up to 292.6 seconds.

Configuration: the variables of test_agent_factory_portal.py, plus

  PORTAL_SHARED_ACCOUNTS=1               opt in to this module
  PORTAL_SHARED_ACCOUNTS_EXPECT_STATES   optional: the state of the guard for each shared
                                         account, as JSON keyed by account id, for example
                                         {"<account id>": "verified"}. Every account named
                                         must be listed as shared
  PORTAL_SHARED_ACCOUNTS_EXPECT_NONE=1   optional: the deployment has no shared account: the
                                         list must be empty for everyone
  PORTAL_LIVE_REPORT_DIR                 optional: where the run's figures and its state file
                                         are written (default: the temporary directory)
"""
from __future__ import annotations

import importlib.util
import json
import os
import sys
import uuid
from pathlib import Path

import pytest

pytestmark = pytest.mark.integration

API = os.environ.get("PORTAL_API_BASE_URL", "").rstrip("/")
if not API or os.environ.get("PORTAL_SHARED_ACCOUNTS") != "1":
    pytest.skip("PORTAL_API_BASE_URL and PORTAL_SHARED_ACCOUNTS=1 are not set", allow_module_level=True)

_SPEC = importlib.util.spec_from_file_location("portal_live_support", Path(__file__).with_name("portal_live_support.py"))
support = importlib.util.module_from_spec(_SPEC)
sys.modules["portal_live_support"] = support
_SPEC.loader.exec_module(support)

REGION = support.required("PORTAL_REGION")
POOL = support.required("PORTAL_USER_POOL_ID")
CLIENT = support.required("PORTAL_CLIENT_ID")
STATES = ("verified", "not_found", "unknown")
EXPECT_STATES = json.loads(os.environ.get("PORTAL_SHARED_ACCOUNTS_EXPECT_STATES") or "{}")
if not isinstance(EXPECT_STATES, dict) or set(EXPECT_STATES.values()) - set(STATES) or not all(key.isdigit() and len(key) == 12 for key in EXPECT_STATES):
    raise RuntimeError(f"live mode: PORTAL_SHARED_ACCOUNTS_EXPECT_STATES must map 12-digit account ids to one of {', '.join(STATES)}")
EXPECT_NONE = support.opted_in("PORTAL_SHARED_ACCOUNTS_EXPECT_NONE")
if EXPECT_NONE and EXPECT_STATES:
    raise RuntimeError("live mode: PORTAL_SHARED_ACCOUNTS_EXPECT_NONE and PORTAL_SHARED_ACCOUNTS_EXPECT_STATES contradict each other")

RUN = uuid.uuid4().hex[:10]
MARKER = f"portal-live-{RUN}"
GROUPS = {"security": "security-and-risk", "developer": "product-teams", "readonly": "portal-readonly", "nogroup": None}
EVERYONE = ("security", "developer", "readonly")
PATH = "/fleet/shared-accounts"
ACCOUNT_KEYS = {"account_id", "account_alias", "region", "tenants", "tenant_tag_guard"}
GUARD_KEYS = {"state", "checked_at", "policy_name", "attached_to", "detail"}
# How many agents of a caller have their containment view compared with the fleet's list.
LOOKED_AT = 12


def _get(path: str, token=None):
    """One read through the helper every live module uses: (status, body)."""
    return support.api_call(API, "GET", path, token, tries=3)


@pytest.fixture(scope="module")
def live(request, platform_session):
    """Four signed-in people, what each is told of themselves, and the run's figures."""

    def say(text: str) -> None:
        support.announce(request.config, text)

    report: dict = {"run": MARKER, "checks": {}}
    with support.signed_in("shared-accounts", MARKER, API, REGION, POOL, CLIENT, platform_session, GROUPS, say) as personas:
        tokens = {persona: personas.token(persona) for persona in GROUPS}
        me = {}
        for persona in EVERYONE:
            status, me[persona] = _get("/users/me", tokens[persona])
            assert status == 200, (persona, status, me[persona])
        try:
            yield {"tokens": tokens, "me": me, "report": report["checks"]}
        finally:
            support.write_report("shared-accounts", report)


def _shared(token) -> list[dict]:
    status, accounts = _get(PATH, token)
    assert status == 200 and isinstance(accounts, list), (status, accounts)
    return accounts


def _check_account(account: dict) -> None:
    """What one shared account of the list must hold, whatever the state of its guard."""
    assert set(account) == ACCOUNT_KEYS and set(account["tenant_tag_guard"]) == GUARD_KEYS, (sorted(account), sorted(account["tenant_tag_guard"]))
    assert account["account_id"].isdigit() and len(account["account_id"]) == 12 and account["region"], account
    # Shared means more than one tenant, and they are listed in order.
    assert len(account["tenants"]) > 1 and account["tenants"] == sorted(set(account["tenants"])), account["tenants"]
    guard = account["tenant_tag_guard"]
    assert guard["state"] in STATES and guard["checked_at"], guard
    if guard["state"] == "verified":
        # Every statement was found where it binds the account: which policy, and where it is attached.
        assert guard["policy_name"] and guard["attached_to"] in ("account", "ou", "root"), guard
    else:
        # Why it was not found, or why it could not be checked, is always said.
        assert guard["policy_name"] is None and guard["attached_to"] is None and isinstance(guard["detail"], str) and guard["detail"], guard


def test_the_report_needs_a_signed_in_persona(live):
    tokens = live["tokens"]
    assert _get(PATH)[0] == 401
    assert _get(PATH, "a.b.c")[0] == 401
    # Refused by the API (403) where it is reached directly, and by the gateway (401) behind the
    # distribution: a person the profile read refuses is never handed a caller key.
    assert _get(PATH, tokens["nogroup"])[0] == support.refusal_without_a_role(API, tokens["security"])
    for persona in EVERYONE:
        status, body = _get(PATH, tokens[persona])
        assert status == 200 and isinstance(body, list), (persona, status, body)


def test_every_shared_account_says_whether_its_guard_was_found_and_why_not(live):
    accounts = _shared(live["tokens"]["security"])
    for account in accounts:
        _check_account(account)
    places = [(account["account_id"], account["region"]) for account in accounts]
    assert places == sorted(places) and len(set(places)) == len(places), "the list is not by account and Region, each once"
    live["report"]["fleet"] = [
        {
            "alias": account["account_alias"],
            "region": account["region"],
            "tenants": account["tenants"],
            "state": account["tenant_tag_guard"]["state"],
            "policy_name": account["tenant_tag_guard"]["policy_name"],
            "attached_to": account["tenant_tag_guard"]["attached_to"],
            "detail": account["tenant_tag_guard"]["detail"],
        }
        for account in accounts
    ]
    if EXPECT_NONE:
        assert accounts == [], f"{len(accounts)} shared accounts are listed"
    if EXPECT_STATES:
        states = {account["account_id"]: account["tenant_tag_guard"]["state"] for account in accounts}
        missing = sorted(set(EXPECT_STATES) - set(states))
        assert not missing, f"{len(missing)} of the accounts that are expected are not listed as shared"
        wrong = {f"...{account[-4:]}": (states[account], expected) for account, expected in EXPECT_STATES.items() if states[account] != expected}
        details = {f"...{account['account_id'][-4:]}": account["tenant_tag_guard"]["detail"] for account in accounts}
        assert not wrong, f"the guard's state and what was expected: {wrong}; {details}"
    if not accounts and not EXPECT_NONE:
        pytest.skip("this deployment has no account that several tenants share")


def test_a_caller_is_told_of_a_shared_account_only_when_it_reads_more_than_one_tenant_there(live):
    tokens = live["tokens"]
    fleet = {(account["account_id"], account["region"]): account for account in _shared(tokens["security"])}
    figures = {}
    for persona in ("developer", "readonly"):
        scope = live["me"][persona]["read_scope"]
        mine = _shared(tokens[persona])
        for account in mine:
            _check_account(account)
            place = (account["account_id"], account["region"])
            # Never an account the fleet's list does not hold, and never a tenant the caller does not read.
            assert place in fleet and set(account["tenants"]) <= set(fleet[place]["tenants"]), persona
            if scope["mode"] == "tenants":
                assert set(account["tenants"]) <= set(scope["tenants"]), f"{persona} was told of a tenant it does not hold"
            assert account["tenant_tag_guard"]["state"] == fleet[place]["tenant_tag_guard"]["state"], persona
        if scope["mode"] == "tenants":
            # That another tenant runs in the same account is not said to a caller who holds one tenant of it.
            told = {(account["account_id"], account["region"]) for account in mine}
            for place, account in fleet.items():
                held = set(account["tenants"]) & set(scope["tenants"])
                assert (place in told) == (len(held) > 1), f"{persona} holds {len(held)} of the tenants of a shared account"
        figures[persona] = {"read_scope": scope["mode"], "listed": len(mine)}
    live["report"]["scoped"] = figures
    if not fleet:
        pytest.skip("this deployment has no account that several tenants share")


def test_an_agents_containment_view_says_what_the_list_says_of_its_account(live):
    tokens = live["tokens"]
    figures = {}
    for persona in EVERYONE:
        shared = {(account["account_id"], account["region"]): account["tenant_tag_guard"]["state"] for account in _shared(tokens[persona])}
        status, agents = _get("/agents", tokens[persona])
        assert status == 200, (persona, status, agents)
        # Agents of shared accounts first, so that both kinds are looked at where both exist.
        readable = [agent for agent in agents if agent.get("reader_status") == "ok" and agent.get("agent_arn")]
        ordered = sorted(readable, key=lambda agent: (agent["account_id"], agent["region"]) not in shared)
        seen = {"shared": 0, "not_shared": 0}
        for agent in ordered[:LOOKED_AT]:
            status, view = _get(f"/agents/{agent['id']}/containment", tokens[persona])
            assert status == 200, (persona, agent["id"], status, view)
            state = shared.get((agent["account_id"], agent["region"]))
            assert view["shared_account"] is (state is not None), (persona, agent["id"], view["shared_account"])
            # The state alone, and only for an account that is shared as this caller reads.
            assert view["tenant_tag_guard"] == state, (persona, agent["id"], view["tenant_tag_guard"], state)
            seen["shared" if state is not None else "not_shared"] += 1
        figures[persona] = seen
    live["report"]["containment_views"] = figures
    if not sum(seen["shared"] + seen["not_shared"] for seen in figures.values()):
        pytest.skip("no agent of this deployment has a Runtime that a cell reader reads")
