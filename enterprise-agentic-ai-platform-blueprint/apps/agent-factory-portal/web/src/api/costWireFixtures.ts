// Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
// SPDX-License-Identifier: MIT-0
import type { AgentCost, CostSummary } from './client';

/**
 * Answers of the API itself for the two billed cost reads, in the states a screen has to draw,
 * for the tests of the views that show them. Test data: nothing the portal ships imports this
 * module.
 *
 * Written by `scripts/sync-wire-fixtures.mjs` from `../api/tests/fixtures/wire-cost/*.json`,
 * which the API's own suite holds equal to what the application answers on its test fleet. Do
 * not edit it by hand: run the script again. Each answer carries the type the front end reads
 * it as, so the compiler refuses a field the API sends that the type does not declare. The
 * account ids are masked as the API masks them, and the amounts are those of its test fleet.
 */

/** `agent-cost.account-unreadable.json` */
export const AGENT_COST_ACCOUNT_UNREADABLE: AgentCost = {
  "agent_id": "recAlpha0001",
  "state": "account_unreadable",
  "detail": "The cost of the account of this agent's Runtime could not be read. The cost reader role of this account could not be assumed (AccessDenied). Either the account has not deployed the role, or the role does not trust this portal's collector with the external id it presents.",
  "collected_at": "2026-11-30T09:00:00.000000Z",
  "stale": false,
  "tag": {
    "key": "agent-id",
    "value": "alpha-agent"
  },
  "tenant_tag": {
    "key": "tenant-id",
    "value": "ws1"
  },
  "month": "2026-11",
  "previous_month": "2026-10",
  "month_to_date_usd": null,
  "previous_month_usd": null,
  "daily": [],
  "budget": null,
  "basis": "Billed cost (the unblended cost AWS Cost Explorer reports) of the resources in the account of this agent's Runtime that carry agent-id=alpha-agent and tenant-id=ws1. Credits, refunds and tax are left out. What the agent uses in another account, such as an inference profile or a Tool Gateway in the Platform account, is not in this figure.",
  "lag_note": "AWS Cost Explorer data can be up to 24 hours behind, and the figures of the current month are an estimate.",
  "tag_shared_with": 0
};

/** `agent-cost.active-since.json` */
export const AGENT_COST_ACTIVE_SINCE: AgentCost = {
  "agent_id": "recBeta00001",
  "state": "ok",
  "detail": "Billed cost that carries agent-id=beta-agent and tenant-id=ws2 in this account, as the collector last read it. The cost allocation tag(s) agent-id, tenant-id became active on 2026-11-29: cost that was billed before that day carries none of their values.",
  "collected_at": "2026-11-30T09:00:00.000000Z",
  "stale": false,
  "tag": {
    "key": "agent-id",
    "value": "beta-agent"
  },
  "tenant_tag": {
    "key": "tenant-id",
    "value": "ws2"
  },
  "month": "2026-11",
  "previous_month": "2026-10",
  "month_to_date_usd": 8.5,
  "previous_month_usd": 0,
  "daily": [
    {
      "date": "2026-11-01",
      "usd": 0
    },
    {
      "date": "2026-11-02",
      "usd": 0
    },
    {
      "date": "2026-11-03",
      "usd": 0
    },
    {
      "date": "2026-11-04",
      "usd": 0
    },
    {
      "date": "2026-11-05",
      "usd": 0
    },
    {
      "date": "2026-11-06",
      "usd": 0
    },
    {
      "date": "2026-11-07",
      "usd": 0
    },
    {
      "date": "2026-11-08",
      "usd": 0
    },
    {
      "date": "2026-11-09",
      "usd": 0
    },
    {
      "date": "2026-11-10",
      "usd": 0
    },
    {
      "date": "2026-11-11",
      "usd": 0
    },
    {
      "date": "2026-11-12",
      "usd": 0
    },
    {
      "date": "2026-11-13",
      "usd": 0
    },
    {
      "date": "2026-11-14",
      "usd": 0
    },
    {
      "date": "2026-11-15",
      "usd": 0
    },
    {
      "date": "2026-11-16",
      "usd": 0
    },
    {
      "date": "2026-11-17",
      "usd": 0
    },
    {
      "date": "2026-11-18",
      "usd": 0
    },
    {
      "date": "2026-11-19",
      "usd": 0
    },
    {
      "date": "2026-11-20",
      "usd": 0
    },
    {
      "date": "2026-11-21",
      "usd": 0
    },
    {
      "date": "2026-11-22",
      "usd": 0
    },
    {
      "date": "2026-11-23",
      "usd": 0
    },
    {
      "date": "2026-11-24",
      "usd": 0
    },
    {
      "date": "2026-11-25",
      "usd": 0
    },
    {
      "date": "2026-11-26",
      "usd": 0
    },
    {
      "date": "2026-11-27",
      "usd": 0
    },
    {
      "date": "2026-11-28",
      "usd": 0
    },
    {
      "date": "2026-11-29",
      "usd": 0
    },
    {
      "date": "2026-11-30",
      "usd": 8.5
    }
  ],
  "budget": {
    "name": "agenticai-prod-ws2",
    "account_alias": "place-two",
    "tenant_id": "ws2",
    "environment": "prod",
    "state": "not_found",
    "error_code": null,
    "limit_usd": null,
    "actual_usd": null,
    "forecast_usd": null,
    "used_pct": null,
    "filter_tag_key": null,
    "filter_tag_status": null,
    "note": "The account has no budget named agenticai-prod-ws2. The cell's Workload stack creates one when it is given a notification address."
  },
  "basis": "Billed cost (the unblended cost AWS Cost Explorer reports) of the resources in the account of this agent's Runtime that carry agent-id=beta-agent and tenant-id=ws2. Credits, refunds and tax are left out. What the agent uses in another account, such as an inference profile or a Tool Gateway in the Platform account, is not in this figure.",
  "lag_note": "AWS Cost Explorer data can be up to 24 hours behind, and the figures of the current month are an estimate.",
  "tag_shared_with": 0
};

/** `agent-cost.disabled.json` */
export const AGENT_COST_DISABLED: AgentCost = {
  "agent_id": "recAlpha0001",
  "state": "disabled",
  "detail": "Billed cost is not switched on in this deployment.",
  "collected_at": null,
  "stale": false,
  "tag": {
    "key": "agent-id",
    "value": "alpha-agent"
  },
  "tenant_tag": {
    "key": "tenant-id",
    "value": "ws1"
  },
  "month": null,
  "previous_month": null,
  "month_to_date_usd": null,
  "previous_month_usd": null,
  "daily": [],
  "budget": null,
  "basis": "Billed cost (the unblended cost AWS Cost Explorer reports) of the resources in the account of this agent's Runtime that carry agent-id=alpha-agent and tenant-id=ws1. Credits, refunds and tax are left out. What the agent uses in another account, such as an inference profile or a Tool Gateway in the Platform account, is not in this figure.",
  "lag_note": "AWS Cost Explorer data can be up to 24 hours behind, and the figures of the current month are an estimate.",
  "tag_shared_with": 0
};

/** `agent-cost.never-collected.json` */
export const AGENT_COST_NEVER_COLLECTED: AgentCost = {
  "agent_id": "recAlpha0001",
  "state": "never_collected",
  "detail": "The cost collector has not stored a snapshot yet. It runs on a schedule, and the first figures appear after its first run.",
  "collected_at": null,
  "stale": false,
  "tag": {
    "key": "agent-id",
    "value": "alpha-agent"
  },
  "tenant_tag": {
    "key": "tenant-id",
    "value": "ws1"
  },
  "month": null,
  "previous_month": null,
  "month_to_date_usd": null,
  "previous_month_usd": null,
  "daily": [],
  "budget": null,
  "basis": "Billed cost (the unblended cost AWS Cost Explorer reports) of the resources in the account of this agent's Runtime that carry agent-id=alpha-agent and tenant-id=ws1. Credits, refunds and tax are left out. What the agent uses in another account, such as an inference profile or a Tool Gateway in the Platform account, is not in this figure.",
  "lag_note": "AWS Cost Explorer data can be up to 24 hours behind, and the figures of the current month are an estimate.",
  "tag_shared_with": 0
};

/** `agent-cost.no-runtime.json` */
export const AGENT_COST_NO_RUNTIME: AgentCost = {
  "agent_id": "recOmega0001",
  "state": "no_runtime",
  "detail": "This agent has no Runtime, so there are no tags to attribute billed cost by.",
  "collected_at": "2026-11-30T09:00:00.000000Z",
  "stale": false,
  "tag": {
    "key": "agent-id",
    "value": null
  },
  "tenant_tag": {
    "key": "tenant-id",
    "value": null
  },
  "month": "2026-11",
  "previous_month": "2026-10",
  "month_to_date_usd": null,
  "previous_month_usd": null,
  "daily": [],
  "budget": null,
  "basis": "Billed cost is attributed by tags: the unblended cost of the resources in the account of the agent's Runtime that carry the Runtime's agent-id and tenant-id. Credits, refunds and tax are left out. What the agent uses in another account is not in the figure.",
  "lag_note": "AWS Cost Explorer data can be up to 24 hours behind, and the figures of the current month are an estimate.",
  "tag_shared_with": null
};

/** `agent-cost.ok.json` */
export const AGENT_COST_OK: AgentCost = {
  "agent_id": "recAlpha0001",
  "state": "ok",
  "detail": "Billed cost that carries agent-id=alpha-agent and tenant-id=ws1 in this account, as the collector last read it.",
  "collected_at": "2026-11-30T09:00:00.000000Z",
  "stale": false,
  "tag": {
    "key": "agent-id",
    "value": "alpha-agent"
  },
  "tenant_tag": {
    "key": "tenant-id",
    "value": "ws1"
  },
  "month": "2026-11",
  "previous_month": "2026-10",
  "month_to_date_usd": 3.75,
  "previous_month_usd": 3,
  "daily": [
    {
      "date": "2026-11-01",
      "usd": 0
    },
    {
      "date": "2026-11-02",
      "usd": 0
    },
    {
      "date": "2026-11-03",
      "usd": 0
    },
    {
      "date": "2026-11-04",
      "usd": 0
    },
    {
      "date": "2026-11-05",
      "usd": 0
    },
    {
      "date": "2026-11-06",
      "usd": 0
    },
    {
      "date": "2026-11-07",
      "usd": 0
    },
    {
      "date": "2026-11-08",
      "usd": 0
    },
    {
      "date": "2026-11-09",
      "usd": 0
    },
    {
      "date": "2026-11-10",
      "usd": 0
    },
    {
      "date": "2026-11-11",
      "usd": 0
    },
    {
      "date": "2026-11-12",
      "usd": 0
    },
    {
      "date": "2026-11-13",
      "usd": 0
    },
    {
      "date": "2026-11-14",
      "usd": 0
    },
    {
      "date": "2026-11-15",
      "usd": 0
    },
    {
      "date": "2026-11-16",
      "usd": 0
    },
    {
      "date": "2026-11-17",
      "usd": 0
    },
    {
      "date": "2026-11-18",
      "usd": 0
    },
    {
      "date": "2026-11-19",
      "usd": 0
    },
    {
      "date": "2026-11-20",
      "usd": 0
    },
    {
      "date": "2026-11-21",
      "usd": 0
    },
    {
      "date": "2026-11-22",
      "usd": 0
    },
    {
      "date": "2026-11-23",
      "usd": 0
    },
    {
      "date": "2026-11-24",
      "usd": 0
    },
    {
      "date": "2026-11-25",
      "usd": 0
    },
    {
      "date": "2026-11-26",
      "usd": 0
    },
    {
      "date": "2026-11-27",
      "usd": 0
    },
    {
      "date": "2026-11-28",
      "usd": 0
    },
    {
      "date": "2026-11-29",
      "usd": 0
    },
    {
      "date": "2026-11-30",
      "usd": 3.75
    }
  ],
  "budget": {
    "name": "agenticai-nonprod-ws1",
    "account_alias": "place-one",
    "tenant_id": "ws1",
    "environment": "nonprod",
    "state": "ok",
    "error_code": null,
    "limit_usd": 100,
    "actual_usd": 40.5,
    "forecast_usd": 81,
    "used_pct": 40.5,
    "filter_tag_key": "application-id",
    "filter_tag_status": "active",
    "note": null
  },
  "basis": "Billed cost (the unblended cost AWS Cost Explorer reports) of the resources in the account of this agent's Runtime that carry agent-id=alpha-agent and tenant-id=ws1. Credits, refunds and tax are left out. What the agent uses in another account, such as an inference profile or a Tool Gateway in the Platform account, is not in this figure.",
  "lag_note": "AWS Cost Explorer data can be up to 24 hours behind, and the figures of the current month are an estimate.",
  "tag_shared_with": 0
};

/** `agent-cost.runtime-not-read.json` */
export const AGENT_COST_RUNTIME_NOT_READ: AgentCost = {
  "agent_id": "rogue_agent-RRRRRRRRRR",
  "state": "runtime_not_read",
  "detail": "There is no reader in this agent's account, so what its Runtime is tagged with cannot be read. Billed cost is attributed by the tags of the Runtime, so none can be shown.",
  "collected_at": "2026-11-30T09:00:00.000000Z",
  "stale": false,
  "tag": {
    "key": "agent-id",
    "value": null
  },
  "tenant_tag": {
    "key": "tenant-id",
    "value": null
  },
  "month": "2026-11",
  "previous_month": "2026-10",
  "month_to_date_usd": null,
  "previous_month_usd": null,
  "daily": [],
  "budget": null,
  "basis": "Billed cost is attributed by tags: the unblended cost of the resources in the account of the agent's Runtime that carry the Runtime's agent-id and tenant-id. Credits, refunds and tax are left out. What the agent uses in another account is not in the figure.",
  "lag_note": "AWS Cost Explorer data can be up to 24 hours behind, and the figures of the current month are an estimate.",
  "tag_shared_with": null
};

/** `agent-cost.snapshot-unreadable.json` */
export const AGENT_COST_SNAPSHOT_UNREADABLE: AgentCost = {
  "agent_id": "recAlpha0001",
  "state": "snapshot_unreadable",
  "detail": "The stored cost snapshot could not be read (InternalServerError).",
  "collected_at": null,
  "stale": false,
  "tag": {
    "key": "agent-id",
    "value": "alpha-agent"
  },
  "tenant_tag": {
    "key": "tenant-id",
    "value": "ws1"
  },
  "month": null,
  "previous_month": null,
  "month_to_date_usd": null,
  "previous_month_usd": null,
  "daily": [],
  "budget": null,
  "basis": "Billed cost (the unblended cost AWS Cost Explorer reports) of the resources in the account of this agent's Runtime that carry agent-id=alpha-agent and tenant-id=ws1. Credits, refunds and tax are left out. What the agent uses in another account, such as an inference profile or a Tool Gateway in the Platform account, is not in this figure.",
  "lag_note": "AWS Cost Explorer data can be up to 24 hours behind, and the figures of the current month are an estimate.",
  "tag_shared_with": 0
};

/** `agent-cost.stale.json` */
export const AGENT_COST_STALE: AgentCost = {
  "agent_id": "recAlpha0001",
  "state": "ok",
  "detail": "Billed cost that carries agent-id=alpha-agent and tenant-id=ws1 in this account, as the collector last read it.",
  "collected_at": "2026-11-30T09:00:00.000000Z",
  "stale": true,
  "tag": {
    "key": "agent-id",
    "value": "alpha-agent"
  },
  "tenant_tag": {
    "key": "tenant-id",
    "value": "ws1"
  },
  "month": "2026-11",
  "previous_month": "2026-10",
  "month_to_date_usd": 3.75,
  "previous_month_usd": 3,
  "daily": [
    {
      "date": "2026-11-01",
      "usd": 0
    },
    {
      "date": "2026-11-02",
      "usd": 0
    },
    {
      "date": "2026-11-03",
      "usd": 0
    },
    {
      "date": "2026-11-04",
      "usd": 0
    },
    {
      "date": "2026-11-05",
      "usd": 0
    },
    {
      "date": "2026-11-06",
      "usd": 0
    },
    {
      "date": "2026-11-07",
      "usd": 0
    },
    {
      "date": "2026-11-08",
      "usd": 0
    },
    {
      "date": "2026-11-09",
      "usd": 0
    },
    {
      "date": "2026-11-10",
      "usd": 0
    },
    {
      "date": "2026-11-11",
      "usd": 0
    },
    {
      "date": "2026-11-12",
      "usd": 0
    },
    {
      "date": "2026-11-13",
      "usd": 0
    },
    {
      "date": "2026-11-14",
      "usd": 0
    },
    {
      "date": "2026-11-15",
      "usd": 0
    },
    {
      "date": "2026-11-16",
      "usd": 0
    },
    {
      "date": "2026-11-17",
      "usd": 0
    },
    {
      "date": "2026-11-18",
      "usd": 0
    },
    {
      "date": "2026-11-19",
      "usd": 0
    },
    {
      "date": "2026-11-20",
      "usd": 0
    },
    {
      "date": "2026-11-21",
      "usd": 0
    },
    {
      "date": "2026-11-22",
      "usd": 0
    },
    {
      "date": "2026-11-23",
      "usd": 0
    },
    {
      "date": "2026-11-24",
      "usd": 0
    },
    {
      "date": "2026-11-25",
      "usd": 0
    },
    {
      "date": "2026-11-26",
      "usd": 0
    },
    {
      "date": "2026-11-27",
      "usd": 0
    },
    {
      "date": "2026-11-28",
      "usd": 0
    },
    {
      "date": "2026-11-29",
      "usd": 0
    },
    {
      "date": "2026-11-30",
      "usd": 3.75
    }
  ],
  "budget": {
    "name": "agenticai-nonprod-ws1",
    "account_alias": "place-one",
    "tenant_id": "ws1",
    "environment": "nonprod",
    "state": "ok",
    "error_code": null,
    "limit_usd": 100,
    "actual_usd": 40.5,
    "forecast_usd": 81,
    "used_pct": 40.5,
    "filter_tag_key": "application-id",
    "filter_tag_status": "active",
    "note": null
  },
  "basis": "Billed cost (the unblended cost AWS Cost Explorer reports) of the resources in the account of this agent's Runtime that carry agent-id=alpha-agent and tenant-id=ws1. Credits, refunds and tax are left out. What the agent uses in another account, such as an inference profile or a Tool Gateway in the Platform account, is not in this figure.",
  "lag_note": "AWS Cost Explorer data can be up to 24 hours behind, and the figures of the current month are an estimate.",
  "tag_shared_with": 0
};

/** `agent-cost.tag-not-active.json` */
export const AGENT_COST_TAG_NOT_ACTIVE: AgentCost = {
  "agent_id": "recAlpha0001",
  "state": "tag_not_active",
  "detail": "agent-id is not an active cost allocation tag in the payer account, so no cost carries a value of it and none can be attributed to this agent. Activate this tag as a cost allocation tag in the payer account. It can take up to 24 hours to take effect, and it applies to cost from then on unless a backfill is requested.",
  "collected_at": "2026-11-30T09:00:00.000000Z",
  "stale": false,
  "tag": {
    "key": "agent-id",
    "value": "alpha-agent"
  },
  "tenant_tag": {
    "key": "tenant-id",
    "value": "ws1"
  },
  "month": "2026-11",
  "previous_month": "2026-10",
  "month_to_date_usd": null,
  "previous_month_usd": null,
  "daily": [],
  "budget": {
    "name": "agenticai-nonprod-ws1",
    "account_alias": "place-one",
    "tenant_id": "ws1",
    "environment": "nonprod",
    "state": "ok",
    "error_code": null,
    "limit_usd": 100,
    "actual_usd": 40.5,
    "forecast_usd": 81,
    "used_pct": 40.5,
    "filter_tag_key": "application-id",
    "filter_tag_status": "inactive",
    "note": "The budget filters on a tag that is not an active cost allocation tag, so AWS Budgets counts no spend against it."
  },
  "basis": "Billed cost (the unblended cost AWS Cost Explorer reports) of the resources in the account of this agent's Runtime that carry agent-id=alpha-agent and tenant-id=ws1. Credits, refunds and tax are left out. What the agent uses in another account, such as an inference profile or a Tool Gateway in the Platform account, is not in this figure.",
  "lag_note": "AWS Cost Explorer data can be up to 24 hours behind, and the figures of the current month are an estimate.",
  "tag_shared_with": 0
};

/** `agent-cost.tag-status-unknown.json` */
export const AGENT_COST_TAG_STATUS_UNKNOWN: AgentCost = {
  "agent_id": "recAlpha0001",
  "state": "tag_status_unknown",
  "detail": "It is not known whether agent-id is an active cost allocation tag: either it is not activated in the payer account, or nothing that carries it has been billed yet. No cost with a value of it came back, so none can be attributed to this agent.",
  "collected_at": "2026-11-30T09:00:00.000000Z",
  "stale": false,
  "tag": {
    "key": "agent-id",
    "value": "alpha-agent"
  },
  "tenant_tag": {
    "key": "tenant-id",
    "value": "ws1"
  },
  "month": "2026-11",
  "previous_month": "2026-10",
  "month_to_date_usd": null,
  "previous_month_usd": null,
  "daily": [],
  "budget": {
    "name": "agenticai-nonprod-ws1",
    "account_alias": "place-one",
    "tenant_id": "ws1",
    "environment": "nonprod",
    "state": "ok",
    "error_code": null,
    "limit_usd": 100,
    "actual_usd": 40.5,
    "forecast_usd": 81,
    "used_pct": 40.5,
    "filter_tag_key": "application-id",
    "filter_tag_status": "unknown",
    "note": "The budget filters on the tag application-id, and it is not known whether that tag is an active cost allocation tag. If it is not, AWS Budgets counts no spend against the budget."
  },
  "basis": "Billed cost (the unblended cost AWS Cost Explorer reports) of the resources in the account of this agent's Runtime that carry agent-id=alpha-agent and tenant-id=ws1. Credits, refunds and tax are left out. What the agent uses in another account, such as an inference profile or a Tool Gateway in the Platform account, is not in this figure.",
  "lag_note": "AWS Cost Explorer data can be up to 24 hours behind, and the figures of the current month are an estimate.",
  "tag_shared_with": 0
};

/** `cost-summary.account-not-read.json` */
export const COST_SUMMARY_ACCOUNT_NOT_READ: CostSummary = {
  "state": "ok",
  "detail": null,
  "collected_at": "2026-11-30T09:00:00.000000Z",
  "interval_hours": 12,
  "month": "2026-11",
  "previous_month": "2026-10",
  "currency": "USD",
  "metric": "UnblendedCost",
  "excludes": [
    "Credit",
    "Refund",
    "Tax"
  ],
  "estimated": true,
  "lag_note": "AWS Cost Explorer data can be up to 24 hours behind, and the figures of the current month are an estimate.",
  "accounts": [
    {
      "account_alias": "place-one",
      "account": "********2222",
      "state": "role_missing",
      "error_code": "AccessDenied",
      "detail": "The cost reader role of this account could not be assumed (AccessDenied). Either the account has not deployed the role, or the role does not trust this portal's collector with the external id it presents.",
      "collected_at": "2026-11-30T09:00:00.000000Z",
      "month_to_date_usd": null,
      "previous_month_usd": null,
      "cells": [
        "hub9/hub-tools/nonprod",
        "ws1/alpha-agent/nonprod"
      ]
    },
    {
      "account_alias": "place-two",
      "account": "********3333",
      "state": "ok",
      "error_code": null,
      "detail": null,
      "collected_at": "2026-11-30T09:00:00.000000Z",
      "month_to_date_usd": 42.75,
      "previous_month_usd": 26.25,
      "cells": [
        "ws2/beta-agent/prod"
      ]
    }
  ],
  "accounts_without_cost_reader": [],
  "tags": [
    {
      "key": "agent-id",
      "status": "active",
      "source": "payer",
      "what_to_do": null,
      "active_since": "2026-11-29T00:15:00Z",
      "grouped": true
    },
    {
      "key": "tenant-id",
      "status": "active",
      "source": "payer",
      "what_to_do": null,
      "active_since": "2026-11-29T00:15:00Z",
      "grouped": true
    },
    {
      "key": "application-id",
      "status": "active",
      "source": "payer",
      "what_to_do": null,
      "active_since": "2026-11-29T00:15:00Z",
      "grouped": true
    },
    {
      "key": "cost-centre",
      "status": "active",
      "source": "payer",
      "what_to_do": null,
      "active_since": "2026-11-29T00:15:00Z",
      "grouped": true
    },
    {
      "key": "environment",
      "status": "active",
      "source": "payer",
      "what_to_do": null,
      "active_since": "2026-11-29T00:15:00Z",
      "grouped": false
    }
  ],
  "totals": {
    "month_to_date_usd": 42.75,
    "previous_month_usd": 26.25
  },
  "allocation": {
    "agent": {
      "tag_key": "agent-id",
      "available": true,
      "allocated_usd": 12.75,
      "unallocated_usd": 30,
      "not_read_usd": 0,
      "coverage_pct": 29.8
    },
    "tenant": {
      "tag_key": "tenant-id",
      "available": true,
      "allocated_usd": 12.75,
      "unallocated_usd": 30,
      "not_read_usd": 0,
      "coverage_pct": 29.8
    },
    "application": {
      "tag_key": "application-id",
      "available": true,
      "allocated_usd": 12.75,
      "unallocated_usd": 30,
      "not_read_usd": 0,
      "coverage_pct": 29.8
    },
    "cost_centre": {
      "tag_key": "cost-centre",
      "available": true,
      "allocated_usd": 12.75,
      "unallocated_usd": 30,
      "not_read_usd": 0,
      "coverage_pct": 29.8
    }
  },
  "by_agent": [
    {
      "agent_tag": "beta-agent",
      "tenant_tag": "ws2",
      "account_alias": "place-two",
      "agent_ref": "recBeta00001",
      "month_to_date_usd": 8.5,
      "previous_month_usd": 0,
      "folded": false
    },
    {
      "agent_tag": "delta-agent",
      "tenant_tag": "ws2",
      "account_alias": "place-two",
      "agent_ref": "recCross0001",
      "month_to_date_usd": 2.25,
      "previous_month_usd": 0,
      "folded": false
    },
    {
      "agent_tag": "gamma-agent",
      "tenant_tag": "ws2",
      "account_alias": "place-two",
      "agent_ref": "gamma_agent-GGGGGGGGGG",
      "month_to_date_usd": 1.5,
      "previous_month_usd": 0,
      "folded": false
    },
    {
      "agent_tag": "ws2-tools",
      "tenant_tag": "ws2",
      "account_alias": "place-two",
      "agent_ref": null,
      "month_to_date_usd": 0.5,
      "previous_month_usd": 0,
      "folded": false
    }
  ],
  "by_tenant": [
    {
      "value": "ws2",
      "month_to_date_usd": 12.75,
      "previous_month_usd": 0,
      "folded": false
    }
  ],
  "by_application": [
    {
      "value": "ws2",
      "month_to_date_usd": 12.75,
      "previous_month_usd": 0,
      "folded": false
    }
  ],
  "by_cost_centre": [
    {
      "value": "cc-ws2",
      "month_to_date_usd": 12.25,
      "previous_month_usd": 0,
      "folded": false
    },
    {
      "value": "none",
      "month_to_date_usd": 0.5,
      "previous_month_usd": 0,
      "folded": false
    }
  ],
  "budgets": [
    {
      "name": "agenticai-prod-ws2",
      "account_alias": "place-two",
      "tenant_id": "ws2",
      "environment": "prod",
      "state": "not_found",
      "error_code": null,
      "limit_usd": null,
      "actual_usd": null,
      "forecast_usd": null,
      "used_pct": null,
      "filter_tag_key": null,
      "filter_tag_status": null,
      "note": "The account has no budget named agenticai-prod-ws2. The cell's Workload stack creates one when it is given a notification address."
    }
  ],
  "resource_tag_coverage": {
    "runtimes_readable": 5,
    "runtimes_unreadable": 1,
    "by_key": {
      "agent-id": {
        "tagged": 4,
        "untagged": 1
      },
      "tenant-id": {
        "tagged": 4,
        "untagged": 1
      },
      "application-id": {
        "tagged": 0,
        "untagged": 5
      },
      "cost-centre": {
        "tagged": 4,
        "untagged": 1
      },
      "environment": {
        "tagged": 4,
        "untagged": 1
      }
    }
  },
  "truncated": false,
  "warnings": [
    "The cost allocation tag(s) agent-id, tenant-id, application-id, cost-centre became active on 2026-11-29. Cost that was billed before that day carries none of their values and is counted as unallocated, unless a backfill was requested in the payer account.",
    "1 account(s) with a cost reader gave no figures, so their cost is in no total."
  ],
  "read_scope": {
    "mode": "fleet",
    "tenants": []
  }
};

/** `cost-summary.disabled.json` */
export const COST_SUMMARY_DISABLED: CostSummary = {
  "state": "disabled",
  "detail": "Billed cost is not switched on in this deployment.",
  "collected_at": null,
  "interval_hours": null,
  "month": null,
  "previous_month": null,
  "currency": "USD",
  "metric": "UnblendedCost",
  "excludes": [
    "Credit",
    "Refund",
    "Tax"
  ],
  "estimated": true,
  "lag_note": "AWS Cost Explorer data can be up to 24 hours behind, and the figures of the current month are an estimate.",
  "accounts": [],
  "accounts_without_cost_reader": [],
  "tags": [],
  "totals": {
    "month_to_date_usd": null,
    "previous_month_usd": null
  },
  "allocation": {
    "agent": {
      "tag_key": "agent-id",
      "available": false,
      "allocated_usd": null,
      "unallocated_usd": null,
      "not_read_usd": null,
      "coverage_pct": null
    },
    "tenant": {
      "tag_key": "tenant-id",
      "available": false,
      "allocated_usd": null,
      "unallocated_usd": null,
      "not_read_usd": null,
      "coverage_pct": null
    },
    "application": {
      "tag_key": "application-id",
      "available": false,
      "allocated_usd": null,
      "unallocated_usd": null,
      "not_read_usd": null,
      "coverage_pct": null
    },
    "cost_centre": {
      "tag_key": "cost-centre",
      "available": false,
      "allocated_usd": null,
      "unallocated_usd": null,
      "not_read_usd": null,
      "coverage_pct": null
    }
  },
  "by_agent": [],
  "by_tenant": [],
  "by_application": [],
  "by_cost_centre": [],
  "budgets": [],
  "resource_tag_coverage": {
    "runtimes_readable": 5,
    "runtimes_unreadable": 1,
    "by_key": {
      "agent-id": {
        "tagged": 4,
        "untagged": 1
      },
      "tenant-id": {
        "tagged": 4,
        "untagged": 1
      },
      "application-id": {
        "tagged": 0,
        "untagged": 5
      },
      "cost-centre": {
        "tagged": 4,
        "untagged": 1
      },
      "environment": {
        "tagged": 4,
        "untagged": 1
      }
    }
  },
  "truncated": false,
  "warnings": [],
  "read_scope": {
    "mode": "fleet",
    "tenants": []
  }
};

/** `cost-summary.never-collected.json` */
export const COST_SUMMARY_NEVER_COLLECTED: CostSummary = {
  "state": "never_collected",
  "detail": "The cost collector has not stored a snapshot yet. It runs on a schedule, and the first figures appear after its first run.",
  "collected_at": null,
  "interval_hours": null,
  "month": null,
  "previous_month": null,
  "currency": "USD",
  "metric": "UnblendedCost",
  "excludes": [
    "Credit",
    "Refund",
    "Tax"
  ],
  "estimated": true,
  "lag_note": "AWS Cost Explorer data can be up to 24 hours behind, and the figures of the current month are an estimate.",
  "accounts": [],
  "accounts_without_cost_reader": [],
  "tags": [],
  "totals": {
    "month_to_date_usd": null,
    "previous_month_usd": null
  },
  "allocation": {
    "agent": {
      "tag_key": "agent-id",
      "available": false,
      "allocated_usd": null,
      "unallocated_usd": null,
      "not_read_usd": null,
      "coverage_pct": null
    },
    "tenant": {
      "tag_key": "tenant-id",
      "available": false,
      "allocated_usd": null,
      "unallocated_usd": null,
      "not_read_usd": null,
      "coverage_pct": null
    },
    "application": {
      "tag_key": "application-id",
      "available": false,
      "allocated_usd": null,
      "unallocated_usd": null,
      "not_read_usd": null,
      "coverage_pct": null
    },
    "cost_centre": {
      "tag_key": "cost-centre",
      "available": false,
      "allocated_usd": null,
      "unallocated_usd": null,
      "not_read_usd": null,
      "coverage_pct": null
    }
  },
  "by_agent": [],
  "by_tenant": [],
  "by_application": [],
  "by_cost_centre": [],
  "budgets": [],
  "resource_tag_coverage": {
    "runtimes_readable": 5,
    "runtimes_unreadable": 1,
    "by_key": {
      "agent-id": {
        "tagged": 4,
        "untagged": 1
      },
      "tenant-id": {
        "tagged": 4,
        "untagged": 1
      },
      "application-id": {
        "tagged": 0,
        "untagged": 5
      },
      "cost-centre": {
        "tagged": 4,
        "untagged": 1
      },
      "environment": {
        "tagged": 4,
        "untagged": 1
      }
    }
  },
  "truncated": false,
  "warnings": [],
  "read_scope": {
    "mode": "fleet",
    "tenants": []
  }
};

/** `cost-summary.ok.json` */
export const COST_SUMMARY_OK: CostSummary = {
  "state": "ok",
  "detail": null,
  "collected_at": "2026-11-30T09:00:00.000000Z",
  "interval_hours": 12,
  "month": "2026-11",
  "previous_month": "2026-10",
  "currency": "USD",
  "metric": "UnblendedCost",
  "excludes": [
    "Credit",
    "Refund",
    "Tax"
  ],
  "estimated": true,
  "lag_note": "AWS Cost Explorer data can be up to 24 hours behind, and the figures of the current month are an estimate.",
  "accounts": [
    {
      "account_alias": "place-one",
      "account": "********2222",
      "state": "ok",
      "error_code": null,
      "detail": null,
      "collected_at": "2026-11-30T09:00:00.000000Z",
      "month_to_date_usd": 35.75,
      "previous_month_usd": 24.5,
      "cells": [
        "hub9/hub-tools/nonprod",
        "ws1/alpha-agent/nonprod"
      ]
    },
    {
      "account_alias": "place-two",
      "account": "********3333",
      "state": "ok",
      "error_code": null,
      "detail": null,
      "collected_at": "2026-11-30T09:00:00.000000Z",
      "month_to_date_usd": 42.75,
      "previous_month_usd": 26.25,
      "cells": [
        "ws2/beta-agent/prod"
      ]
    }
  ],
  "accounts_without_cost_reader": [],
  "tags": [
    {
      "key": "agent-id",
      "status": "active",
      "source": "payer",
      "what_to_do": null,
      "active_since": "2020-01-01T00:00:00Z",
      "grouped": true
    },
    {
      "key": "tenant-id",
      "status": "active",
      "source": "payer",
      "what_to_do": null,
      "active_since": "2020-01-01T00:00:00Z",
      "grouped": true
    },
    {
      "key": "application-id",
      "status": "active",
      "source": "payer",
      "what_to_do": null,
      "active_since": "2020-01-01T00:00:00Z",
      "grouped": true
    },
    {
      "key": "cost-centre",
      "status": "active",
      "source": "payer",
      "what_to_do": null,
      "active_since": "2020-01-01T00:00:00Z",
      "grouped": true
    },
    {
      "key": "environment",
      "status": "active",
      "source": "payer",
      "what_to_do": null,
      "active_since": "2020-01-01T00:00:00Z",
      "grouped": false
    }
  ],
  "totals": {
    "month_to_date_usd": 78.5,
    "previous_month_usd": 50.75
  },
  "allocation": {
    "agent": {
      "tag_key": "agent-id",
      "available": true,
      "allocated_usd": 18.5,
      "unallocated_usd": 60,
      "not_read_usd": 0,
      "coverage_pct": 23.6
    },
    "tenant": {
      "tag_key": "tenant-id",
      "available": true,
      "allocated_usd": 18.5,
      "unallocated_usd": 60,
      "not_read_usd": 0,
      "coverage_pct": 23.6
    },
    "application": {
      "tag_key": "application-id",
      "available": true,
      "allocated_usd": 18.5,
      "unallocated_usd": 60,
      "not_read_usd": 0,
      "coverage_pct": 23.6
    },
    "cost_centre": {
      "tag_key": "cost-centre",
      "available": true,
      "allocated_usd": 18.5,
      "unallocated_usd": 60,
      "not_read_usd": 0,
      "coverage_pct": 23.6
    }
  },
  "by_agent": [
    {
      "agent_tag": "beta-agent",
      "tenant_tag": "ws2",
      "account_alias": "place-two",
      "agent_ref": "recBeta00001",
      "month_to_date_usd": 8.5,
      "previous_month_usd": 6,
      "folded": false
    },
    {
      "agent_tag": "alpha-agent",
      "tenant_tag": "ws1",
      "account_alias": "place-one",
      "agent_ref": "recAlpha0001",
      "month_to_date_usd": 3.75,
      "previous_month_usd": 3,
      "folded": false
    },
    {
      "agent_tag": "delta-agent",
      "tenant_tag": "ws2",
      "account_alias": "place-two",
      "agent_ref": "recCross0001",
      "month_to_date_usd": 2.25,
      "previous_month_usd": 0,
      "folded": false
    },
    {
      "agent_tag": "gamma-agent",
      "tenant_tag": "ws2",
      "account_alias": "place-two",
      "agent_ref": "gamma_agent-GGGGGGGGGG",
      "month_to_date_usd": 1.5,
      "previous_month_usd": 0,
      "folded": false
    },
    {
      "agent_tag": "hub9-tools",
      "tenant_tag": "hub9",
      "account_alias": "place-one",
      "agent_ref": null,
      "month_to_date_usd": 1.25,
      "previous_month_usd": 1,
      "folded": false
    },
    {
      "agent_tag": "ws1-tools",
      "tenant_tag": "ws1",
      "account_alias": "place-one",
      "agent_ref": null,
      "month_to_date_usd": 0.75,
      "previous_month_usd": 0.5,
      "folded": false
    },
    {
      "agent_tag": "ws2-tools",
      "tenant_tag": "ws2",
      "account_alias": "place-two",
      "agent_ref": null,
      "month_to_date_usd": 0.5,
      "previous_month_usd": 0.25,
      "folded": false
    }
  ],
  "by_tenant": [
    {
      "value": "ws2",
      "month_to_date_usd": 12.75,
      "previous_month_usd": 6.25,
      "folded": false
    },
    {
      "value": "ws1",
      "month_to_date_usd": 4.5,
      "previous_month_usd": 3.5,
      "folded": false
    },
    {
      "value": "hub9",
      "month_to_date_usd": 1.25,
      "previous_month_usd": 1,
      "folded": false
    }
  ],
  "by_application": [
    {
      "value": "ws2",
      "month_to_date_usd": 12.75,
      "previous_month_usd": 6.25,
      "folded": false
    },
    {
      "value": "ws1",
      "month_to_date_usd": 4.5,
      "previous_month_usd": 3.5,
      "folded": false
    },
    {
      "value": "hub9",
      "month_to_date_usd": 1.25,
      "previous_month_usd": 1,
      "folded": false
    }
  ],
  "by_cost_centre": [
    {
      "value": "cc-ws2",
      "month_to_date_usd": 12.25,
      "previous_month_usd": 6,
      "folded": false
    },
    {
      "value": "cc-ws1",
      "month_to_date_usd": 3.75,
      "previous_month_usd": 3,
      "folded": false
    },
    {
      "value": "none",
      "month_to_date_usd": 2.5,
      "previous_month_usd": 1.75,
      "folded": false
    }
  ],
  "budgets": [
    {
      "name": "agenticai-nonprod-hub9",
      "account_alias": "place-one",
      "tenant_id": "hub9",
      "environment": "nonprod",
      "state": "ok",
      "error_code": null,
      "limit_usd": 999,
      "actual_usd": 77.7,
      "forecast_usd": null,
      "used_pct": 7.8,
      "filter_tag_key": "application-id",
      "filter_tag_status": "active",
      "note": null
    },
    {
      "name": "agenticai-nonprod-ws1",
      "account_alias": "place-one",
      "tenant_id": "ws1",
      "environment": "nonprod",
      "state": "ok",
      "error_code": null,
      "limit_usd": 100,
      "actual_usd": 40.5,
      "forecast_usd": 81,
      "used_pct": 40.5,
      "filter_tag_key": "application-id",
      "filter_tag_status": "active",
      "note": null
    },
    {
      "name": "agenticai-prod-ws2",
      "account_alias": "place-two",
      "tenant_id": "ws2",
      "environment": "prod",
      "state": "ok",
      "error_code": null,
      "limit_usd": 250,
      "actual_usd": 12,
      "forecast_usd": 24,
      "used_pct": 4.8,
      "filter_tag_key": "application-id",
      "filter_tag_status": "active",
      "note": null
    }
  ],
  "resource_tag_coverage": {
    "runtimes_readable": 5,
    "runtimes_unreadable": 1,
    "by_key": {
      "agent-id": {
        "tagged": 4,
        "untagged": 1
      },
      "tenant-id": {
        "tagged": 4,
        "untagged": 1
      },
      "application-id": {
        "tagged": 0,
        "untagged": 5
      },
      "cost-centre": {
        "tagged": 4,
        "untagged": 1
      },
      "environment": {
        "tagged": 4,
        "untagged": 1
      }
    }
  },
  "truncated": false,
  "warnings": [],
  "read_scope": {
    "mode": "fleet",
    "tenants": []
  }
};

/** `cost-summary.snapshot-unreadable.json` */
export const COST_SUMMARY_SNAPSHOT_UNREADABLE: CostSummary = {
  "state": "snapshot_unreadable",
  "detail": "The stored cost snapshot could not be read (InternalServerError).",
  "collected_at": null,
  "interval_hours": null,
  "month": null,
  "previous_month": null,
  "currency": "USD",
  "metric": "UnblendedCost",
  "excludes": [
    "Credit",
    "Refund",
    "Tax"
  ],
  "estimated": true,
  "lag_note": "AWS Cost Explorer data can be up to 24 hours behind, and the figures of the current month are an estimate.",
  "accounts": [],
  "accounts_without_cost_reader": [],
  "tags": [],
  "totals": {
    "month_to_date_usd": null,
    "previous_month_usd": null
  },
  "allocation": {
    "agent": {
      "tag_key": "agent-id",
      "available": false,
      "allocated_usd": null,
      "unallocated_usd": null,
      "not_read_usd": null,
      "coverage_pct": null
    },
    "tenant": {
      "tag_key": "tenant-id",
      "available": false,
      "allocated_usd": null,
      "unallocated_usd": null,
      "not_read_usd": null,
      "coverage_pct": null
    },
    "application": {
      "tag_key": "application-id",
      "available": false,
      "allocated_usd": null,
      "unallocated_usd": null,
      "not_read_usd": null,
      "coverage_pct": null
    },
    "cost_centre": {
      "tag_key": "cost-centre",
      "available": false,
      "allocated_usd": null,
      "unallocated_usd": null,
      "not_read_usd": null,
      "coverage_pct": null
    }
  },
  "by_agent": [],
  "by_tenant": [],
  "by_application": [],
  "by_cost_centre": [],
  "budgets": [],
  "resource_tag_coverage": {
    "runtimes_readable": 5,
    "runtimes_unreadable": 1,
    "by_key": {
      "agent-id": {
        "tagged": 4,
        "untagged": 1
      },
      "tenant-id": {
        "tagged": 4,
        "untagged": 1
      },
      "application-id": {
        "tagged": 0,
        "untagged": 5
      },
      "cost-centre": {
        "tagged": 4,
        "untagged": 1
      },
      "environment": {
        "tagged": 4,
        "untagged": 1
      }
    }
  },
  "truncated": false,
  "warnings": [
    "The stored cost snapshot could not be read (InternalServerError)."
  ],
  "read_scope": {
    "mode": "fleet",
    "tenants": []
  }
};

/** `cost-summary.stale.json` */
export const COST_SUMMARY_STALE: CostSummary = {
  "state": "stale",
  "detail": "The last collection finished more than 24 hours ago, which is twice the collector's interval, so the figures can be out of date.",
  "collected_at": "2026-11-30T09:00:00.000000Z",
  "interval_hours": 12,
  "month": "2026-11",
  "previous_month": "2026-10",
  "currency": "USD",
  "metric": "UnblendedCost",
  "excludes": [
    "Credit",
    "Refund",
    "Tax"
  ],
  "estimated": true,
  "lag_note": "AWS Cost Explorer data can be up to 24 hours behind, and the figures of the current month are an estimate.",
  "accounts": [
    {
      "account_alias": "place-one",
      "account": "********2222",
      "state": "ok",
      "error_code": null,
      "detail": null,
      "collected_at": "2026-11-30T09:00:00.000000Z",
      "month_to_date_usd": 35.75,
      "previous_month_usd": 24.5,
      "cells": [
        "hub9/hub-tools/nonprod",
        "ws1/alpha-agent/nonprod"
      ]
    },
    {
      "account_alias": "place-two",
      "account": "********3333",
      "state": "ok",
      "error_code": null,
      "detail": null,
      "collected_at": "2026-11-30T09:00:00.000000Z",
      "month_to_date_usd": 42.75,
      "previous_month_usd": 26.25,
      "cells": [
        "ws2/beta-agent/prod"
      ]
    }
  ],
  "accounts_without_cost_reader": [],
  "tags": [
    {
      "key": "agent-id",
      "status": "active",
      "source": "payer",
      "what_to_do": null,
      "active_since": "2020-01-01T00:00:00Z",
      "grouped": true
    },
    {
      "key": "tenant-id",
      "status": "active",
      "source": "payer",
      "what_to_do": null,
      "active_since": "2020-01-01T00:00:00Z",
      "grouped": true
    },
    {
      "key": "application-id",
      "status": "active",
      "source": "payer",
      "what_to_do": null,
      "active_since": "2020-01-01T00:00:00Z",
      "grouped": true
    },
    {
      "key": "cost-centre",
      "status": "active",
      "source": "payer",
      "what_to_do": null,
      "active_since": "2020-01-01T00:00:00Z",
      "grouped": true
    },
    {
      "key": "environment",
      "status": "active",
      "source": "payer",
      "what_to_do": null,
      "active_since": "2020-01-01T00:00:00Z",
      "grouped": false
    }
  ],
  "totals": {
    "month_to_date_usd": 78.5,
    "previous_month_usd": 50.75
  },
  "allocation": {
    "agent": {
      "tag_key": "agent-id",
      "available": true,
      "allocated_usd": 18.5,
      "unallocated_usd": 60,
      "not_read_usd": 0,
      "coverage_pct": 23.6
    },
    "tenant": {
      "tag_key": "tenant-id",
      "available": true,
      "allocated_usd": 18.5,
      "unallocated_usd": 60,
      "not_read_usd": 0,
      "coverage_pct": 23.6
    },
    "application": {
      "tag_key": "application-id",
      "available": true,
      "allocated_usd": 18.5,
      "unallocated_usd": 60,
      "not_read_usd": 0,
      "coverage_pct": 23.6
    },
    "cost_centre": {
      "tag_key": "cost-centre",
      "available": true,
      "allocated_usd": 18.5,
      "unallocated_usd": 60,
      "not_read_usd": 0,
      "coverage_pct": 23.6
    }
  },
  "by_agent": [
    {
      "agent_tag": "beta-agent",
      "tenant_tag": "ws2",
      "account_alias": "place-two",
      "agent_ref": "recBeta00001",
      "month_to_date_usd": 8.5,
      "previous_month_usd": 6,
      "folded": false
    },
    {
      "agent_tag": "alpha-agent",
      "tenant_tag": "ws1",
      "account_alias": "place-one",
      "agent_ref": "recAlpha0001",
      "month_to_date_usd": 3.75,
      "previous_month_usd": 3,
      "folded": false
    },
    {
      "agent_tag": "delta-agent",
      "tenant_tag": "ws2",
      "account_alias": "place-two",
      "agent_ref": "recCross0001",
      "month_to_date_usd": 2.25,
      "previous_month_usd": 0,
      "folded": false
    },
    {
      "agent_tag": "gamma-agent",
      "tenant_tag": "ws2",
      "account_alias": "place-two",
      "agent_ref": "gamma_agent-GGGGGGGGGG",
      "month_to_date_usd": 1.5,
      "previous_month_usd": 0,
      "folded": false
    },
    {
      "agent_tag": "hub9-tools",
      "tenant_tag": "hub9",
      "account_alias": "place-one",
      "agent_ref": null,
      "month_to_date_usd": 1.25,
      "previous_month_usd": 1,
      "folded": false
    },
    {
      "agent_tag": "ws1-tools",
      "tenant_tag": "ws1",
      "account_alias": "place-one",
      "agent_ref": null,
      "month_to_date_usd": 0.75,
      "previous_month_usd": 0.5,
      "folded": false
    },
    {
      "agent_tag": "ws2-tools",
      "tenant_tag": "ws2",
      "account_alias": "place-two",
      "agent_ref": null,
      "month_to_date_usd": 0.5,
      "previous_month_usd": 0.25,
      "folded": false
    }
  ],
  "by_tenant": [
    {
      "value": "ws2",
      "month_to_date_usd": 12.75,
      "previous_month_usd": 6.25,
      "folded": false
    },
    {
      "value": "ws1",
      "month_to_date_usd": 4.5,
      "previous_month_usd": 3.5,
      "folded": false
    },
    {
      "value": "hub9",
      "month_to_date_usd": 1.25,
      "previous_month_usd": 1,
      "folded": false
    }
  ],
  "by_application": [
    {
      "value": "ws2",
      "month_to_date_usd": 12.75,
      "previous_month_usd": 6.25,
      "folded": false
    },
    {
      "value": "ws1",
      "month_to_date_usd": 4.5,
      "previous_month_usd": 3.5,
      "folded": false
    },
    {
      "value": "hub9",
      "month_to_date_usd": 1.25,
      "previous_month_usd": 1,
      "folded": false
    }
  ],
  "by_cost_centre": [
    {
      "value": "cc-ws2",
      "month_to_date_usd": 12.25,
      "previous_month_usd": 6,
      "folded": false
    },
    {
      "value": "cc-ws1",
      "month_to_date_usd": 3.75,
      "previous_month_usd": 3,
      "folded": false
    },
    {
      "value": "none",
      "month_to_date_usd": 2.5,
      "previous_month_usd": 1.75,
      "folded": false
    }
  ],
  "budgets": [
    {
      "name": "agenticai-nonprod-hub9",
      "account_alias": "place-one",
      "tenant_id": "hub9",
      "environment": "nonprod",
      "state": "ok",
      "error_code": null,
      "limit_usd": 999,
      "actual_usd": 77.7,
      "forecast_usd": null,
      "used_pct": 7.8,
      "filter_tag_key": "application-id",
      "filter_tag_status": "active",
      "note": null
    },
    {
      "name": "agenticai-nonprod-ws1",
      "account_alias": "place-one",
      "tenant_id": "ws1",
      "environment": "nonprod",
      "state": "ok",
      "error_code": null,
      "limit_usd": 100,
      "actual_usd": 40.5,
      "forecast_usd": 81,
      "used_pct": 40.5,
      "filter_tag_key": "application-id",
      "filter_tag_status": "active",
      "note": null
    },
    {
      "name": "agenticai-prod-ws2",
      "account_alias": "place-two",
      "tenant_id": "ws2",
      "environment": "prod",
      "state": "ok",
      "error_code": null,
      "limit_usd": 250,
      "actual_usd": 12,
      "forecast_usd": 24,
      "used_pct": 4.8,
      "filter_tag_key": "application-id",
      "filter_tag_status": "active",
      "note": null
    }
  ],
  "resource_tag_coverage": {
    "runtimes_readable": 5,
    "runtimes_unreadable": 1,
    "by_key": {
      "agent-id": {
        "tagged": 4,
        "untagged": 1
      },
      "tenant-id": {
        "tagged": 4,
        "untagged": 1
      },
      "application-id": {
        "tagged": 0,
        "untagged": 5
      },
      "cost-centre": {
        "tagged": 4,
        "untagged": 1
      },
      "environment": {
        "tagged": 4,
        "untagged": 1
      }
    }
  },
  "truncated": false,
  "warnings": [
    "The last collection finished more than 24 hours ago, which is twice the collector's interval, so the figures can be out of date."
  ],
  "read_scope": {
    "mode": "fleet",
    "tenants": []
  }
};

/** `cost-summary.tag-status-unknown.json` */
export const COST_SUMMARY_TAG_STATUS_UNKNOWN: CostSummary = {
  "state": "ok",
  "detail": null,
  "collected_at": "2026-11-30T09:00:00.000000Z",
  "interval_hours": 12,
  "month": "2026-11",
  "previous_month": "2026-10",
  "currency": "USD",
  "metric": "UnblendedCost",
  "excludes": [
    "Credit",
    "Refund",
    "Tax"
  ],
  "estimated": true,
  "lag_note": "AWS Cost Explorer data can be up to 24 hours behind, and the figures of the current month are an estimate.",
  "accounts": [
    {
      "account_alias": "place-one",
      "account": "********2222",
      "state": "ok",
      "error_code": null,
      "detail": null,
      "collected_at": "2026-11-30T09:00:00.000000Z",
      "month_to_date_usd": 35.75,
      "previous_month_usd": 24.5,
      "cells": [
        "hub9/hub-tools/nonprod",
        "ws1/alpha-agent/nonprod"
      ]
    },
    {
      "account_alias": "place-two",
      "account": "********3333",
      "state": "ok",
      "error_code": null,
      "detail": null,
      "collected_at": "2026-11-30T09:00:00.000000Z",
      "month_to_date_usd": 42.75,
      "previous_month_usd": 26.25,
      "cells": [
        "ws2/beta-agent/prod"
      ]
    }
  ],
  "accounts_without_cost_reader": [],
  "tags": [
    {
      "key": "agent-id",
      "status": "unknown",
      "source": "none",
      "what_to_do": "A member account cannot read whether this tag is active, and no cost came back with a value of it. Either it is not activated in the payer account, or nothing that carries it has been billed yet. Deploy the billing tag reader in the payer account to know which.",
      "active_since": null,
      "grouped": true
    },
    {
      "key": "tenant-id",
      "status": "unknown",
      "source": "none",
      "what_to_do": "A member account cannot read whether this tag is active, and no cost came back with a value of it. Either it is not activated in the payer account, or nothing that carries it has been billed yet. Deploy the billing tag reader in the payer account to know which.",
      "active_since": null,
      "grouped": true
    },
    {
      "key": "application-id",
      "status": "unknown",
      "source": "none",
      "what_to_do": "A member account cannot read whether this tag is active, and no cost came back with a value of it. Either it is not activated in the payer account, or nothing that carries it has been billed yet. Deploy the billing tag reader in the payer account to know which.",
      "active_since": null,
      "grouped": true
    },
    {
      "key": "cost-centre",
      "status": "unknown",
      "source": "none",
      "what_to_do": "A member account cannot read whether this tag is active, and no cost came back with a value of it. Either it is not activated in the payer account, or nothing that carries it has been billed yet. Deploy the billing tag reader in the payer account to know which.",
      "active_since": null,
      "grouped": true
    },
    {
      "key": "environment",
      "status": "unknown",
      "source": "none",
      "what_to_do": "No figure is grouped by this tag, so its status is known only from the payer account. Deploy the billing tag reader there to read it.",
      "active_since": null,
      "grouped": false
    }
  ],
  "totals": {
    "month_to_date_usd": 78.5,
    "previous_month_usd": 50.75
  },
  "allocation": {
    "agent": {
      "tag_key": "agent-id",
      "available": false,
      "allocated_usd": null,
      "unallocated_usd": null,
      "not_read_usd": null,
      "coverage_pct": null
    },
    "tenant": {
      "tag_key": "tenant-id",
      "available": false,
      "allocated_usd": null,
      "unallocated_usd": null,
      "not_read_usd": null,
      "coverage_pct": null
    },
    "application": {
      "tag_key": "application-id",
      "available": false,
      "allocated_usd": null,
      "unallocated_usd": null,
      "not_read_usd": null,
      "coverage_pct": null
    },
    "cost_centre": {
      "tag_key": "cost-centre",
      "available": false,
      "allocated_usd": null,
      "unallocated_usd": null,
      "not_read_usd": null,
      "coverage_pct": null
    }
  },
  "by_agent": [],
  "by_tenant": [],
  "by_application": [],
  "by_cost_centre": [],
  "budgets": [
    {
      "name": "agenticai-nonprod-hub9",
      "account_alias": "place-one",
      "tenant_id": "hub9",
      "environment": "nonprod",
      "state": "ok",
      "error_code": null,
      "limit_usd": 999,
      "actual_usd": 77.7,
      "forecast_usd": null,
      "used_pct": 7.8,
      "filter_tag_key": "application-id",
      "filter_tag_status": "unknown",
      "note": "The budget filters on the tag application-id, and it is not known whether that tag is an active cost allocation tag. If it is not, AWS Budgets counts no spend against the budget."
    },
    {
      "name": "agenticai-nonprod-ws1",
      "account_alias": "place-one",
      "tenant_id": "ws1",
      "environment": "nonprod",
      "state": "ok",
      "error_code": null,
      "limit_usd": 100,
      "actual_usd": 40.5,
      "forecast_usd": 81,
      "used_pct": 40.5,
      "filter_tag_key": "application-id",
      "filter_tag_status": "unknown",
      "note": "The budget filters on the tag application-id, and it is not known whether that tag is an active cost allocation tag. If it is not, AWS Budgets counts no spend against the budget."
    },
    {
      "name": "agenticai-prod-ws2",
      "account_alias": "place-two",
      "tenant_id": "ws2",
      "environment": "prod",
      "state": "ok",
      "error_code": null,
      "limit_usd": 250,
      "actual_usd": 12,
      "forecast_usd": 24,
      "used_pct": 4.8,
      "filter_tag_key": "application-id",
      "filter_tag_status": "unknown",
      "note": "The budget filters on the tag application-id, and it is not known whether that tag is an active cost allocation tag. If it is not, AWS Budgets counts no spend against the budget."
    }
  ],
  "resource_tag_coverage": {
    "runtimes_readable": 5,
    "runtimes_unreadable": 1,
    "by_key": {
      "agent-id": {
        "tagged": 4,
        "untagged": 1
      },
      "tenant-id": {
        "tagged": 4,
        "untagged": 1
      },
      "application-id": {
        "tagged": 0,
        "untagged": 5
      },
      "cost-centre": {
        "tagged": 4,
        "untagged": 1
      },
      "environment": {
        "tagged": 4,
        "untagged": 1
      }
    }
  },
  "truncated": false,
  "warnings": [
    "The status of the cost allocation tags could not be read from the payer account (AccessDeniedException), so it is taken from the cost that came back."
  ],
  "read_scope": {
    "mode": "fleet",
    "tenants": []
  }
};

/** `cost-summary.tags-not-active.json` */
export const COST_SUMMARY_TAGS_NOT_ACTIVE: CostSummary = {
  "state": "ok",
  "detail": null,
  "collected_at": "2026-11-30T09:00:00.000000Z",
  "interval_hours": 12,
  "month": "2026-11",
  "previous_month": "2026-10",
  "currency": "USD",
  "metric": "UnblendedCost",
  "excludes": [
    "Credit",
    "Refund",
    "Tax"
  ],
  "estimated": true,
  "lag_note": "AWS Cost Explorer data can be up to 24 hours behind, and the figures of the current month are an estimate.",
  "accounts": [
    {
      "account_alias": "place-one",
      "account": "********2222",
      "state": "ok",
      "error_code": null,
      "detail": null,
      "collected_at": "2026-11-30T09:00:00.000000Z",
      "month_to_date_usd": 35.75,
      "previous_month_usd": 24.5,
      "cells": [
        "hub9/hub-tools/nonprod",
        "ws1/alpha-agent/nonprod"
      ]
    },
    {
      "account_alias": "place-two",
      "account": "********3333",
      "state": "ok",
      "error_code": null,
      "detail": null,
      "collected_at": "2026-11-30T09:00:00.000000Z",
      "month_to_date_usd": 42.75,
      "previous_month_usd": 26.25,
      "cells": [
        "ws2/beta-agent/prod"
      ]
    }
  ],
  "accounts_without_cost_reader": [],
  "tags": [
    {
      "key": "agent-id",
      "status": "inactive",
      "source": "payer",
      "what_to_do": "Activate this tag as a cost allocation tag in the payer account. It can take up to 24 hours to take effect, and it applies to cost from then on unless a backfill is requested.",
      "active_since": null,
      "grouped": true
    },
    {
      "key": "tenant-id",
      "status": "inactive",
      "source": "payer",
      "what_to_do": "Activate this tag as a cost allocation tag in the payer account. It can take up to 24 hours to take effect, and it applies to cost from then on unless a backfill is requested.",
      "active_since": null,
      "grouped": true
    },
    {
      "key": "application-id",
      "status": "inactive",
      "source": "payer",
      "what_to_do": "Activate this tag as a cost allocation tag in the payer account. It can take up to 24 hours to take effect, and it applies to cost from then on unless a backfill is requested.",
      "active_since": null,
      "grouped": true
    },
    {
      "key": "cost-centre",
      "status": "inactive",
      "source": "payer",
      "what_to_do": "Activate this tag as a cost allocation tag in the payer account. It can take up to 24 hours to take effect, and it applies to cost from then on unless a backfill is requested.",
      "active_since": null,
      "grouped": true
    },
    {
      "key": "environment",
      "status": "inactive",
      "source": "payer",
      "what_to_do": "Activate this tag as a cost allocation tag in the payer account. It can take up to 24 hours to take effect, and it applies to cost from then on unless a backfill is requested.",
      "active_since": null,
      "grouped": false
    }
  ],
  "totals": {
    "month_to_date_usd": 78.5,
    "previous_month_usd": 50.75
  },
  "allocation": {
    "agent": {
      "tag_key": "agent-id",
      "available": false,
      "allocated_usd": null,
      "unallocated_usd": null,
      "not_read_usd": null,
      "coverage_pct": null
    },
    "tenant": {
      "tag_key": "tenant-id",
      "available": false,
      "allocated_usd": null,
      "unallocated_usd": null,
      "not_read_usd": null,
      "coverage_pct": null
    },
    "application": {
      "tag_key": "application-id",
      "available": false,
      "allocated_usd": null,
      "unallocated_usd": null,
      "not_read_usd": null,
      "coverage_pct": null
    },
    "cost_centre": {
      "tag_key": "cost-centre",
      "available": false,
      "allocated_usd": null,
      "unallocated_usd": null,
      "not_read_usd": null,
      "coverage_pct": null
    }
  },
  "by_agent": [],
  "by_tenant": [],
  "by_application": [],
  "by_cost_centre": [],
  "budgets": [
    {
      "name": "agenticai-nonprod-hub9",
      "account_alias": "place-one",
      "tenant_id": "hub9",
      "environment": "nonprod",
      "state": "ok",
      "error_code": null,
      "limit_usd": 999,
      "actual_usd": 77.7,
      "forecast_usd": null,
      "used_pct": 7.8,
      "filter_tag_key": "application-id",
      "filter_tag_status": "inactive",
      "note": "The budget filters on a tag that is not an active cost allocation tag, so AWS Budgets counts no spend against it."
    },
    {
      "name": "agenticai-nonprod-ws1",
      "account_alias": "place-one",
      "tenant_id": "ws1",
      "environment": "nonprod",
      "state": "ok",
      "error_code": null,
      "limit_usd": 100,
      "actual_usd": 40.5,
      "forecast_usd": 81,
      "used_pct": 40.5,
      "filter_tag_key": "application-id",
      "filter_tag_status": "inactive",
      "note": "The budget filters on a tag that is not an active cost allocation tag, so AWS Budgets counts no spend against it."
    },
    {
      "name": "agenticai-prod-ws2",
      "account_alias": "place-two",
      "tenant_id": "ws2",
      "environment": "prod",
      "state": "ok",
      "error_code": null,
      "limit_usd": 250,
      "actual_usd": 12,
      "forecast_usd": 24,
      "used_pct": 4.8,
      "filter_tag_key": "application-id",
      "filter_tag_status": "inactive",
      "note": "The budget filters on a tag that is not an active cost allocation tag, so AWS Budgets counts no spend against it."
    }
  ],
  "resource_tag_coverage": {
    "runtimes_readable": 5,
    "runtimes_unreadable": 1,
    "by_key": {
      "agent-id": {
        "tagged": 4,
        "untagged": 1
      },
      "tenant-id": {
        "tagged": 4,
        "untagged": 1
      },
      "application-id": {
        "tagged": 0,
        "untagged": 5
      },
      "cost-centre": {
        "tagged": 4,
        "untagged": 1
      },
      "environment": {
        "tagged": 4,
        "untagged": 1
      }
    }
  },
  "truncated": false,
  "warnings": [],
  "read_scope": {
    "mode": "fleet",
    "tenants": []
  }
};

/** The answers of the cost overview, each under the name of the API's file it was copied from. */
export const COST_SUMMARY_FIXTURES: Record<string, CostSummary> = {
  'cost-summary.account-not-read.json': COST_SUMMARY_ACCOUNT_NOT_READ,
  'cost-summary.disabled.json': COST_SUMMARY_DISABLED,
  'cost-summary.never-collected.json': COST_SUMMARY_NEVER_COLLECTED,
  'cost-summary.ok.json': COST_SUMMARY_OK,
  'cost-summary.snapshot-unreadable.json': COST_SUMMARY_SNAPSHOT_UNREADABLE,
  'cost-summary.stale.json': COST_SUMMARY_STALE,
  'cost-summary.tag-status-unknown.json': COST_SUMMARY_TAG_STATUS_UNKNOWN,
  'cost-summary.tags-not-active.json': COST_SUMMARY_TAGS_NOT_ACTIVE,
};

/** The answers of the billed cost of one agent, each under the name of the API's file it was copied from. */
export const AGENT_COST_FIXTURES: Record<string, AgentCost> = {
  'agent-cost.account-unreadable.json': AGENT_COST_ACCOUNT_UNREADABLE,
  'agent-cost.active-since.json': AGENT_COST_ACTIVE_SINCE,
  'agent-cost.disabled.json': AGENT_COST_DISABLED,
  'agent-cost.never-collected.json': AGENT_COST_NEVER_COLLECTED,
  'agent-cost.no-runtime.json': AGENT_COST_NO_RUNTIME,
  'agent-cost.ok.json': AGENT_COST_OK,
  'agent-cost.runtime-not-read.json': AGENT_COST_RUNTIME_NOT_READ,
  'agent-cost.snapshot-unreadable.json': AGENT_COST_SNAPSHOT_UNREADABLE,
  'agent-cost.stale.json': AGENT_COST_STALE,
  'agent-cost.tag-not-active.json': AGENT_COST_TAG_NOT_ACTIVE,
  'agent-cost.tag-status-unknown.json': AGENT_COST_TAG_STATUS_UNKNOWN,
};
