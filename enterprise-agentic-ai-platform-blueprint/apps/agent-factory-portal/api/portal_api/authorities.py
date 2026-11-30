# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0
"""Which portal role holds the registrar and the approver authority, and for which tenants.

Shared by the read API (to tell the front end what to offer, and to decide
what a caller reads) and the action functions (which enforce it through the
authorization core).
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping

REGISTRAR_ROLES = frozenset({"platform", "developer"})
APPROVER_ROLES = frozenset({"platform", "approver", "security"})
CONTAIN_ROLES = frozenset({"security", "platform", "sre"})
RELEASE_ROLES = frozenset({"security", "platform"})
# The roles that may answer the production approval of a Workload pipeline (release approval):
# those that decide a registration. Not ``RELEASE_ROLES`` above, which release a contained
# Runtime. A decision also needs the tenant of the pipeline (``portal_api/release.py``).
RELEASE_APPROVER_ROLES = APPROVER_ROLES
# Change proposals: who may propose a change of each kind, and who may decide one. The person
# who proposes never decides their own proposal, whatever the role, and both need the tenant of
# the Workstream (``portal_api/proposals.py``). Each list is one line, as a frozenset of role
# words: the front end's tests read these four lines and hold their own lists equal to them.
PROPOSE_POLICY_MODE_ROLES = frozenset({"security", "platform"})
PROPOSE_TOOL_SUBSCRIPTION_ROLES = frozenset({"developer", "platform"})
DECIDE_POLICY_MODE_ROLES = frozenset({"security", "platform"})
DECIDE_TOOL_SUBSCRIPTION_ROLES = frozenset({"approver", "security", "platform"})
# The roles that read the whole fleet. Every other role reads the tenants its groups hold
# (``portal_api/read_scope.py``). Reading wide gives no authority: each action is still bound to
# the tenants the caller holds.
FLEET_READ_ROLES = frozenset({"platform", "security", "sre", "finops"})
# The roles that are shown the detail of an agent's security posture: the findings themselves,
# the role the Runtime runs as and its container image. Every other mapped role is shown the
# state of each security service and its counts.
POSTURE_DETAIL_ROLES = frozenset({"security", "platform", "sre"})
# The roles that are shown the names of the role and of the data stores it can reach. An
# approver decides on a registration's data classification, so the approver is among them.
DATA_ACCESS_DETAIL_ROLES = frozenset({"security", "platform", "sre", "approver"})
# Of those, the roles that are shown the names only for the agents of the tenants the caller holds:
# the agents whose registration an approver may decide on. What a caller reads can be wider than
# that (a second group of the caller can read the fleet), and gives no authority over what it adds.
DATA_ACCESS_DETAIL_BY_TENANT_ROLES = frozenset({"approver"})
# The roles that are shown the billed cost of the whole fleet (``/cost/summary``). The billed
# cost of one agent is not among it: that follows the read scope, like every read of an agent.
COST_OVERVIEW_ROLES = frozenset({"finops", "platform"})
ALL_TENANTS = "*"


def reads_fleet_cost(role: str, groups: Iterable[str], role_map: Mapping[str, str]) -> bool:
    """Whether a caller is shown the cost of the fleet: one of its groups gives the finops or the platform role.

    Decided on every group and not on the caller's single highest role, as
    the read scope is: a member of a ``finops`` group who is also in an
    ``approver`` group has the role ``approver``, and is still shown what
    the ``finops`` group gives. It is a read and gives no authority.
    """
    return role in COST_OVERVIEW_ROLES or any(role_map.get(group) in COST_OVERVIEW_ROLES for group in groups)


def holds_all_tenants(role: str) -> bool:
    """The platform role acts for every tenant."""
    return role == "platform"


def tenants_of(groups: Iterable[str], tenant_map: Mapping[str, tuple[str, ...]]) -> tuple[str, ...]:
    """Tenant ids held through the caller's groups, in first-seen order."""
    held: list[str] = []
    for group in groups:
        for tenant in tenant_map.get(group, ()):
            if tenant != ALL_TENANTS and tenant not in held:
                held.append(tenant)
    return tuple(held)


def tenant_for(cell_tenants: Iterable[str], runtime_tenant_tag: str | None = None) -> str | None:
    """The tenant that decides who may act on a Runtime and who may read it, or ``None`` when it cannot be determined.

    ``cell_tenants`` are the tenants of the cells configured for the Runtime's
    account and Region. That configuration is the operator's, so it is the
    authority. A registration plays no part: it is written by the people it
    governs, approved or not, and cannot move a Runtime into their tenant.

    - One tenant there: that tenant.
    - Several (a shared account): the value of the Runtime's own ``tenant-id``
      tag, when it is one of those tenants. Only the cell's pipeline changes a
      Runtime, so the tag is set by the cell, not by a registration.
    - Otherwise unknown, which only the ``platform`` role may act on. That
      includes a Runtime with no such tag, a tag that names a tenant the
      account does not host, and a tag that could not be read.

    One rule for containment (``actions/containment_rules.py``) and for the
    read scope (``read_scope.py``), so who may contain and who may read are
    decided the same way.
    """
    tenants = set(cell_tenants)
    if len(tenants) == 1:
        return next(iter(tenants))
    if runtime_tenant_tag and runtime_tenant_tag in tenants:
        return runtime_tenant_tag
    return None
