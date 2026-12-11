# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0
"""What the two proposal functions read to check a proposed change. Reads only; they change nothing anywhere.

Three reads, each made only for a change that needs it:

- the tool records of the Platform Registry, with the function's own role:
  which tool ids have an APPROVED record (a tool to add), and which record
  a Tool Gateway's target stands for (a tool to remove);
- the Tool Gateways of the Workstream, through the reader role of each of
  its cells: the gateways there that carry the Workstream's ``tenant-id``
  and ``agent-id`` tags, with their policy mode and the tools they serve;
- the promotion check of such a gateway, through the same reader role: the
  decision metrics of its policy engine, read and judged by the code the
  read API uses for ``/mcp-servers/{id}/promotion-check``.

**A cell is asked only where its account lets the two functions in.** The
reader role of a cell trusts the read API. It trusts the two proposal
functions as well only where the cell's account deployed it that way, and
the cell's configuration then says ``proposalChecks``. For any other cell
the functions hold no role and ask for nothing: ``NotGranted`` is raised
before any request, and the proposal is refused with that reason.

**Nothing is concluded from a list that may be incomplete.** The gateways
are read strictly: one that cannot be read, or whose tags cannot, raises
instead of being left out, because a gateway that was silently left out
would read as one that is not there. The same holds for a tool record that
could not be read.

Which gateways are a Workstream's: those that run in the account and Region
of one of the Workstream's cells and whose own ``tenant-id`` and ``agent-id``
tags name the Workstream, as the blueprint's Workstream gateway stack tags
them. That agrees with how the read scope and containment decide whose a
resource is in an account several tenants share: by its own tag. A gateway
there whose tags name nobody is nobody's, and is not looked at. That includes
a gateway whose tags hold the ``tenant-id`` key in more than one spelling: it
names no tenant, whatever the values are (``authorities.tenant_tag``).
"""

from __future__ import annotations

import datetime as dt
import logging
from typing import Any

from portal_api import authorities, proposals
from portal_api.aws import agentcore, cloudwatch, registry
from portal_api.aws.parallel import pmap
from portal_api.aws.session import AwsClients, error_code
from portal_api.config import ActionSettings, Cell
from portal_api.mappers import mcp as mcp_mapper
from portal_api.mappers import promotion as promotion_mapper
from portal_api.mappers import registry as registry_mapper
from portal_api.mappers.agents import TAG_AGENT, TAG_ENVIRONMENT
from portal_api.mappers.common import arn_parts
from portal_api.mappers.mcp import GatewayEntry
from portal_api.models.portal import PromotionCheck

logger = logging.getLogger(__name__)

APPROVED = "APPROVED"


class NotGranted(Exception):
    """The account of one of the Workstream's cells does not let the proposal functions read it. Nothing was asked."""

    def __init__(self, environments: list[str]) -> None:
        super().__init__(", ".join(environments))
        self.environments = environments


class ReadFailed(Exception):
    """A read a rule rests on failed, or came back incomplete. ``code`` is the error code, never a message."""

    def __init__(self, what: str, code: str) -> None:
        super().__init__(f"{what} ({code})")
        self.what = what
        self.code = code


class Reader:
    """The reads of one request. What was read of the Platform Registry is kept for the request."""

    def __init__(self, settings: ActionSettings, clients: AwsClients, registry_client: Any) -> None:
        self.settings = settings
        self.clients = clients
        self.registry_client = registry_client
        self._records: list[dict[str, Any]] | None = None

    # --- the Platform Registry ------------------------------------------------------------------------

    def _tool_records(self) -> list[dict[str, Any]]:
        """Every record of the Platform Registry, with its descriptors. Raises when one could not be read."""
        if self._records is None:
            try:
                records = registry.list_records(self.registry_client, self.settings.registry_id)
            except Exception as exc:  # noqa: BLE001 - reported with its code
                raise ReadFailed(
                    "The tool records of the Platform Registry could not be read", error_code(exc)
                ) from exc
            if any("descriptors" not in record for record in records):
                # The list keeps a record it could not fetch as its summary. Such a record names no
                # tool, so a tool it stands for would read as one that has no record.
                raise ReadFailed("A tool record of the Platform Registry could not be read", "RecordNotRead")
            self._records = records
        return self._records

    def approved_tool_ids(self) -> frozenset[str]:
        """The tool ids that have an APPROVED record of the Platform Registry."""
        approved = [record for record in self._tool_records() if str(record.get("status") or "").upper() == APPROVED]
        return frozenset(registry_mapper.tool_index(approved))

    # --- the Workstream's Tool Gateways ---------------------------------------------------------------

    def gateways(self, workstream: proposals.Workstream, *, with_tools: bool = False) -> list[GatewayEntry]:
        """The Tool Gateways of a Workstream, as the reader of each of its cells reports them.

        ``with_tools`` joins the gateways' targets with the tool records of
        the Platform Registry, which is what says which tool a target
        serves. Raises ``NotGranted`` before any request when a cell of the
        Workstream does not let the functions read it, and ``ReadFailed``
        when a read fails.
        """
        closed = sorted({cell.environment for cell in workstream.cells if not cell.proposal_checks})
        if closed:
            raise NotGranted(closed)
        tool_index = registry_mapper.tool_index(self._tool_records()) if with_tools else {}
        places: dict[tuple[Any, ...], list[Cell]] = {}
        for cell in workstream.cells:
            places.setdefault(cell.scope, []).append(cell)

        def read(cells: list[Cell]) -> list[GatewayEntry]:
            client = self.clients.cell(cells[0], "bedrock-agentcore-control")
            found = []
            for bundle in agentcore.list_gateways(client, strict=True):
                tags = bundle.get("tags") or {}
                # The place is a cell of the Workstream, so it hosts the Workstream's tenant. The
                # gateway's own tags must name the Workstream: in a place several tenants share
                # nothing else says whose a gateway is.
                named = (authorities.tenant_tag(tags), tags.get(TAG_AGENT))
                if named != (workstream.tenant_id, workstream.agent_id):
                    continue
                cell = next((c for c in cells if c.environment == tags.get(TAG_ENVIRONMENT)), cells[0])
                found.append(mcp_mapper.gateway_entry(bundle, cell, tool_index))
            return found

        entries: list[GatewayEntry] = []
        for result in pmap(read, list(places.values())):
            if isinstance(result, BaseException):
                logger.warning("The Tool Gateways of a Workstream could not be read: %s", error_code(result))
                raise ReadFailed("The Tool Gateways of the Workstream could not be read", error_code(result))
            entries.extend(result)
        return sorted(entries, key=lambda entry: (entry.server.environment or "", entry.server.name, entry.server.id))

    @staticmethod
    def modes(gateways: list[GatewayEntry]) -> list[proposals.GatewayMode]:
        """Each gateway as the rule about the policy mode needs it."""
        return [
            proposals.GatewayMode(entry.server.name, entry.server.environment, entry.enforcement_mode)
            for entry in gateways
        ]

    @staticmethod
    def served_tool_ids(gateways: list[GatewayEntry]) -> frozenset[str]:
        """The tool ids of the catalog that the gateways serve now."""
        return frozenset(tool.tool_id for entry in gateways for tool in entry.server.available_tools if tool.tool_id)

    # --- the promotion check ----------------------------------------------------------------------------

    def promotion_checks(self, gateways: list[GatewayEntry], now: dt.datetime) -> list[dict[str, Any]]:
        """The promotion check of each gateway, as ``proposals.check_summary`` takes them. Never raises.

        The window is the read API's default, ending with the running hour.
        A check that could not be read says so itself (``not_readable``,
        with the reason), as it does in the read API.
        """
        days = promotion_mapper.DEFAULT_DAYS
        start, end = promotion_mapper.window(now, days)

        def check(entry: GatewayEntry) -> PromotionCheck:
            cell, engine = entry.cell, arn_parts(entry.policy_engine_arn)
            if entry.enforcement_mode != promotion_mapper.LOG_ONLY or cell is None or not engine:
                return promotion_mapper.not_applicable(entry)
            if (engine["account"], engine["region"]) != (cell.account_id, cell.region):
                return promotion_mapper.not_readable(entry, start, end, days, [promotion_mapper.ENGINE_OUTSIDE_CELL])
            try:
                decisions = cloudwatch.policy_decision_metrics(
                    self.clients.cell(cell, "cloudwatch"),
                    engine["resource_id"],
                    (entry.server.id, entry.arn),
                    start,
                    end,
                )
            except Exception as exc:  # noqa: BLE001 - the check then says that it has no result, and why
                code = error_code(exc)
                logger.warning("The decision metrics of a gateway could not be read: %s", code)
                return promotion_mapper.not_readable(entry, start, end, days, promotion_mapper.refused(code))
            return promotion_mapper.check(entry, start, end, days, decisions)

        found = []
        for entry in gateways:
            result = check(entry).model_dump(mode="json")
            found.append(
                {
                    "gateway_id": entry.server.id,
                    "gateway_name": entry.server.name,
                    "environment": entry.server.environment,
                    "verdict": result["verdict"],
                    "totals": result["totals"],
                    "window": result["window"],
                    "check_sha256": result["check_sha256"],
                    "warnings": result["warnings"],
                }
            )
        return found
