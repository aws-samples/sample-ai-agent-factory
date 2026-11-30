// Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
// SPDX-License-Identifier: MIT-0
import type { AgentDataAccess, AgentPosture, FleetPosture, SharedAccount } from './client';

/**
 * Answers of the API itself for the four posture reads, for the tests of the views that show
 * them. Test data: nothing the portal ships imports this module.
 *
 * Written by `scripts/sync-wire-fixtures.mjs` from `../api/tests/fixtures/wire/*.json`, which the
 * API's own suite holds equal to what the application answers on its test fleet. Do not edit it
 * by hand: run the script again. Each answer carries the type the front end reads it as, so the
 * compiler refuses a field the API sends that the type does not declare. The account ids are
 * placeholders, and every time is the one value the API's files hold in place of a time.
 */

/** `agent-posture.detail.json` */
export const AGENT_POSTURE_DETAIL: AgentPosture = {
  "agent_id": "recAlpha0001",
  "assessed_at": "2026-01-01T00:00:00Z",
  "readable": true,
  "detail": null,
  "details_shown": true,
  "runtime": {
    "role_arn": "arn:aws:iam::222222222222:role/alpha-runtime-role",
    "role_shared_with": 0,
    "artifact": "container",
    "container_image": "222222222222.dkr.ecr.eu-west-1.amazonaws.com/alpha:v7",
    "network_mode": "PUBLIC",
    "resource_policy_public": true,
    "inbound_authorizer": "CUSTOM_JWT"
  },
  "sources": [
    {
      "source": "guardduty",
      "state": "enabled",
      "detail": "The detector of the Runtime's Region was read. A finding that Amazon GuardDuty raised in another Region is not listed here.",
      "features": {
        "ai_protection": "not_enabled"
      },
      "counts": {
        "critical": 1,
        "high": 1,
        "medium": 0,
        "low": 0
      },
      "truncated": false,
      "evaluated": null,
      "account_findings_not_attributed": 3,
      "items": [
        {
          "id": "sequence-about-alpha",
          "type": "AttackSequence:IAM/CompromisedCredentials",
          "title": "Potential credential compromise of AssumedRole/alpha-runtime-role.",
          "severity": "critical",
          "status": null,
          "updated_at": "2026-01-01T00:00:00Z",
          "matched_on": "execution_role"
        },
        {
          "id": "finding-about-alpha",
          "type": "Impact:IAMUser/AnomalousBehavior",
          "title": "Unusual activity by alpha-runtime-role.",
          "severity": "high",
          "status": null,
          "updated_at": "2026-01-01T00:00:00Z",
          "matched_on": "execution_role"
        }
      ]
    },
    {
      "source": "security_hub",
      "state": "enabled",
      "detail": null,
      "features": null,
      "counts": {
        "critical": 0,
        "high": 1,
        "medium": 0,
        "low": 0
      },
      "truncated": false,
      "evaluated": 1,
      "account_findings_not_attributed": null,
      "items": [
        {
          "id": "arn:aws:securityhub:eu-west-1:222222222222:security-control/BedrockAgentCore.1/finding/bedrockagentcore.1-79",
          "type": "BedrockAgentCore.1",
          "title": "BedrockAgentCore.1 should hold",
          "severity": "high",
          "status": "FAILED",
          "updated_at": "2026-01-01T00:00:00Z",
          "matched_on": "runtime"
        }
      ]
    },
    {
      "source": "inspector",
      "state": "enabled",
      "detail": null,
      "features": null,
      "counts": {
        "critical": 0,
        "high": 1
      },
      "truncated": false,
      "evaluated": null,
      "account_findings_not_attributed": null,
      "items": [
        {
          "id": "CVE-2026-0001",
          "type": "PACKAGE_VULNERABILITY",
          "title": "CVE-2026-0001 - openssl",
          "severity": "high",
          "status": "ACTIVE",
          "updated_at": null,
          "matched_on": "container_image"
        }
      ]
    },
    {
      "source": "access_analyzer",
      "state": "enabled",
      "detail": "The analyzer that was read trusts this account alone.",
      "features": null,
      "counts": {
        "external_access": 1
      },
      "truncated": false,
      "evaluated": null,
      "account_findings_not_attributed": null,
      "items": [
        {
          "id": "access-alpha",
          "type": "ExternalAccess",
          "title": null,
          "severity": null,
          "status": "ACTIVE",
          "updated_at": null,
          "matched_on": "execution_role"
        }
      ]
    },
    {
      "source": "config",
      "state": "enabled",
      "detail": null,
      "features": null,
      "counts": {
        "non_compliant": 1
      },
      "truncated": false,
      "evaluated": 2,
      "account_findings_not_attributed": null,
      "items": [
        {
          "id": "runtime-private-network-required",
          "type": "AWS Config rule",
          "title": "runtime-private-network-required",
          "severity": null,
          "status": "NON_COMPLIANT",
          "updated_at": null,
          "matched_on": "runtime"
        },
        {
          "id": "a-custom-rule",
          "type": "AWS Config rule",
          "title": "a-custom-rule",
          "severity": null,
          "status": "COMPLIANT",
          "updated_at": null,
          "matched_on": "runtime"
        }
      ]
    }
  ]
};

/** `agent-posture.no-detail.json` */
export const AGENT_POSTURE_NO_DETAIL: AgentPosture = {
  "agent_id": "recAlpha0001",
  "assessed_at": "2026-01-01T00:00:00Z",
  "readable": true,
  "detail": null,
  "details_shown": false,
  "runtime": {
    "role_arn": null,
    "role_shared_with": 0,
    "artifact": "container",
    "container_image": null,
    "network_mode": "PUBLIC",
    "resource_policy_public": true,
    "inbound_authorizer": "CUSTOM_JWT"
  },
  "sources": [
    {
      "source": "guardduty",
      "state": "enabled",
      "detail": "The detector of the Runtime's Region was read. A finding that Amazon GuardDuty raised in another Region is not listed here.",
      "features": {
        "ai_protection": "not_enabled"
      },
      "counts": {
        "critical": 1,
        "high": 1,
        "medium": 0,
        "low": 0
      },
      "truncated": false,
      "evaluated": null,
      "account_findings_not_attributed": null,
      "items": []
    },
    {
      "source": "security_hub",
      "state": "enabled",
      "detail": null,
      "features": null,
      "counts": {
        "critical": 0,
        "high": 1,
        "medium": 0,
        "low": 0
      },
      "truncated": false,
      "evaluated": 1,
      "account_findings_not_attributed": null,
      "items": []
    },
    {
      "source": "inspector",
      "state": "enabled",
      "detail": null,
      "features": null,
      "counts": {
        "critical": 0,
        "high": 1
      },
      "truncated": false,
      "evaluated": null,
      "account_findings_not_attributed": null,
      "items": []
    },
    {
      "source": "access_analyzer",
      "state": "enabled",
      "detail": "The analyzer that was read trusts this account alone.",
      "features": null,
      "counts": {
        "external_access": 1
      },
      "truncated": false,
      "evaluated": null,
      "account_findings_not_attributed": null,
      "items": []
    },
    {
      "source": "config",
      "state": "enabled",
      "detail": null,
      "features": null,
      "counts": {
        "non_compliant": 1
      },
      "truncated": false,
      "evaluated": 2,
      "account_findings_not_attributed": null,
      "items": []
    }
  ]
};

/** `agent-data-access.detail.json` */
export const AGENT_DATA_ACCESS_DETAIL: AgentDataAccess = {
  "agent_id": "recAlpha0001",
  "assessed_at": "2026-01-01T00:00:00Z",
  "readable": true,
  "detail": null,
  "details_shown": true,
  "declared": {
    "data_classification": "confidential",
    "memory_id": "AgenticAI_D03_nonprod_ws1_alpha_memory-AbCdEfGhIj",
    "registered": true
  },
  "observed": {
    "basis": "the identity policies of the role the Runtime runs as",
    "role_arn": "arn:aws:iam::222222222222:role/alpha-runtime-role",
    "policies_read": 1,
    "policies_truncated": false,
    "unbounded": [
      "dynamodb_table"
    ],
    "stores": [
      {
        "kind": "s3_bucket",
        "resource": "arn:aws:s3:::alpha-data-bucket",
        "access": "read",
        "conditional": false,
        "label": null,
        "classification": "restricted",
        "declared": null
      },
      {
        "kind": "s3_bucket",
        "resource": "arn:aws:s3:::alpha-uploads",
        "access": "read_write",
        "conditional": false,
        "label": null,
        "classification": null,
        "declared": null
      },
      {
        "kind": "knowledge_base",
        "resource": "arn:aws:bedrock:eu-west-1:222222222222:knowledge-base/KB12345678",
        "access": "read",
        "conditional": false,
        "label": null,
        "classification": "internal",
        "declared": null
      },
      {
        "kind": "memory",
        "resource": "arn:aws:bedrock-agentcore:eu-west-1:222222222222:memory/AgenticAI_D03_nonprod_ws1_alpha_memory-AbCdEfGhIj",
        "access": "read_write",
        "conditional": false,
        "label": null,
        "classification": "confidential",
        "declared": true
      }
    ],
    "counts": {
      "s3_bucket": 2,
      "knowledge_base": 1,
      "memory": 1
    },
    "memory": [
      {
        "memory_id": "AgenticAI_D03_nonprod_ws1_alpha_memory-AbCdEfGhIj",
        "resource": "arn:aws:bedrock-agentcore:eu-west-1:222222222222:memory/AgenticAI_D03_nonprod_ws1_alpha_memory-AbCdEfGhIj",
        "declared": true,
        "granted": true,
        "customer_managed_key": false,
        "event_expiry_days": 90,
        "strategies": 1,
        "classification": "confidential"
      }
    ],
    "guardrail": {
      "state": "named",
      "count": 1,
      "detail": null,
      "sensitive_information": {
        "pii_entity_types": 1,
        "blocked": 0,
        "anonymized": 1,
        "regexes": 0
      }
    }
  },
  "findings": [
    {
      "code": "DATA_CLASSIFICATION_EXCEEDED",
      "severity": "high",
      "detail": "1 store the role can reach carries a classification above the declared one (confidential). The highest is restricted."
    },
    {
      "code": "MEMORY_WITHOUT_CUSTOMER_KEY",
      "severity": "medium",
      "detail": "The registration declares confidential data, and 1 AgentCore Memory resource the role can use is not encrypted with a customer managed key."
    },
    {
      "code": "DATA_STORE_UNCLASSIFIED",
      "severity": "low",
      "detail": "1 store the role can reach carries no classification tag, so it could not be compared with the declared classification."
    }
  ],
  "comparison": "partial",
  "limits": [
    "Deny statements, conditions, permissions boundaries and organization policies were not evaluated.",
    "The resource policies of the stores and session policies were not evaluated, so a store that grants the role through its own policy is not listed.",
    "Data reached by a tool behind the Tool Gateway is reached with the tool's identity and is not listed.",
    "Five kinds of store are recognised: S3 buckets, knowledge bases, AgentCore Memory resources, DynamoDB tables and Secrets Manager secrets. Data the role reaches in any other kind of store is not listed.",
    "1 resource is named by a pattern. Of what a pattern covers, only the Memory the registration names was listed and compared.",
    "DynamoDB tables and Secrets Manager secrets are listed, and are not classified or compared with the registration.",
    "Of each guardrail the working draft was read, which can differ from the version the Runtime applies."
  ]
};

/** `agent-data-access.no-detail.json` */
export const AGENT_DATA_ACCESS_NO_DETAIL: AgentDataAccess = {
  "agent_id": "recAlpha0001",
  "assessed_at": "2026-01-01T00:00:00Z",
  "readable": true,
  "detail": null,
  "details_shown": false,
  "declared": {
    "data_classification": "confidential",
    "memory_id": "AgenticAI_D03_nonprod_ws1_alpha_memory-AbCdEfGhIj",
    "registered": true
  },
  "observed": {
    "basis": "the identity policies of the role the Runtime runs as",
    "role_arn": null,
    "policies_read": 1,
    "policies_truncated": false,
    "unbounded": [
      "dynamodb_table"
    ],
    "stores": [],
    "counts": {
      "s3_bucket": 2,
      "knowledge_base": 1,
      "memory": 1
    },
    "memory": [
      {
        "memory_id": "AgenticAI_D03_nonprod_ws1_alpha_memory-AbCdEfGhIj",
        "resource": null,
        "declared": true,
        "granted": true,
        "customer_managed_key": false,
        "event_expiry_days": 90,
        "strategies": 1,
        "classification": "confidential"
      }
    ],
    "guardrail": {
      "state": "named",
      "count": 1,
      "detail": null,
      "sensitive_information": {
        "pii_entity_types": 1,
        "blocked": 0,
        "anonymized": 1,
        "regexes": 0
      }
    }
  },
  "findings": [
    {
      "code": "DATA_CLASSIFICATION_EXCEEDED",
      "severity": "high",
      "detail": "1 store the role can reach carries a classification above the declared one (confidential). The highest is restricted."
    },
    {
      "code": "MEMORY_WITHOUT_CUSTOMER_KEY",
      "severity": "medium",
      "detail": "The registration declares confidential data, and 1 AgentCore Memory resource the role can use is not encrypted with a customer managed key."
    },
    {
      "code": "DATA_STORE_UNCLASSIFIED",
      "severity": "low",
      "detail": "1 store the role can reach carries no classification tag, so it could not be compared with the declared classification."
    }
  ],
  "comparison": "partial",
  "limits": [
    "Deny statements, conditions, permissions boundaries and organization policies were not evaluated.",
    "The resource policies of the stores and session policies were not evaluated, so a store that grants the role through its own policy is not listed.",
    "Data reached by a tool behind the Tool Gateway is reached with the tool's identity and is not listed.",
    "Five kinds of store are recognised: S3 buckets, knowledge bases, AgentCore Memory resources, DynamoDB tables and Secrets Manager secrets. Data the role reaches in any other kind of store is not listed.",
    "1 resource is named by a pattern. Of what a pattern covers, only the Memory the registration names was listed and compared.",
    "DynamoDB tables and Secrets Manager secrets are listed, and are not classified or compared with the registration.",
    "Of each guardrail the working draft was read, which can differ from the version the Runtime applies."
  ]
};

/** `agent-data-access.not-registered.json` */
export const AGENT_DATA_ACCESS_NOT_REGISTERED: AgentDataAccess = {
  "agent_id": "gamma_agent-GGGGGGGGGG",
  "assessed_at": "2026-01-01T00:00:00Z",
  "readable": true,
  "detail": null,
  "details_shown": true,
  "declared": {
    "data_classification": null,
    "memory_id": null,
    "registered": false
  },
  "observed": {
    "basis": "the identity policies of the role the Runtime runs as",
    "role_arn": "arn:aws:iam::333333333333:role/gamma-runtime-role",
    "policies_read": 1,
    "policies_truncated": false,
    "unbounded": [],
    "stores": [
      {
        "kind": "s3_bucket",
        "resource": "arn:aws:s3:::gamma-data-bucket",
        "access": "read",
        "conditional": false,
        "label": null,
        "classification": "restricted",
        "declared": null
      }
    ],
    "counts": {
      "s3_bucket": 1
    },
    "memory": [],
    "guardrail": {
      "state": "none",
      "count": 0,
      "detail": null,
      "sensitive_information": null
    }
  },
  "findings": [],
  "comparison": "not_registered",
  "limits": [
    "Deny statements, conditions, permissions boundaries and organization policies were not evaluated.",
    "The resource policies of the stores and session policies were not evaluated, so a store that grants the role through its own policy is not listed.",
    "Data reached by a tool behind the Tool Gateway is reached with the tool's identity and is not listed.",
    "Five kinds of store are recognised: S3 buckets, knowledge bases, AgentCore Memory resources, DynamoDB tables and Secrets Manager secrets. Data the role reaches in any other kind of store is not listed.",
    "The agent has no registration, so nothing is declared to compare with."
  ]
};

/** `agent-data-access.not-readable.json` */
export const AGENT_DATA_ACCESS_NOT_READABLE: AgentDataAccess = {
  "agent_id": "rogue_agent-RRRRRRRRRR",
  "assessed_at": "2026-01-01T00:00:00Z",
  "readable": false,
  "detail": "There is no reader in this agent's account, so what its role can reach cannot be read.",
  "details_shown": true,
  "declared": {
    "data_classification": null,
    "memory_id": null,
    "registered": false
  },
  "observed": null,
  "findings": [],
  "comparison": null,
  "limits": [
    "Deny statements, conditions, permissions boundaries and organization policies were not evaluated.",
    "The resource policies of the stores and session policies were not evaluated, so a store that grants the role through its own policy is not listed.",
    "Data reached by a tool behind the Tool Gateway is reached with the tool's identity and is not listed.",
    "Five kinds of store are recognised: S3 buckets, knowledge bases, AgentCore Memory resources, DynamoDB tables and Secrets Manager secrets. Data the role reaches in any other kind of store is not listed."
  ]
};

/** `fleet-posture.fleet-reader.json` */
export const FLEET_POSTURE_FLEET_READER: FleetPosture = {
  "generated_at": "2026-01-01T00:00:00Z",
  "accounts": [
    {
      "account_alias": "place-one",
      "account_id": "222222222222",
      "region": "eu-west-1",
      "granted": true,
      "sources": {
        "guardduty": "enabled",
        "security_hub": "enabled",
        "inspector": "enabled",
        "access_analyzer": "enabled",
        "config": "enabled"
      },
      "source_details": {
        "guardduty": null,
        "security_hub": null,
        "inspector": null,
        "access_analyzer": null,
        "config": null
      },
      "ai_protection": "not_enabled",
      "findings_attributed": 3,
      "findings_not_attributed": 2
    },
    {
      "account_alias": "place-two",
      "account_id": "333333333333",
      "region": "eu-west-1",
      "granted": true,
      "sources": {
        "guardduty": "not_readable",
        "security_hub": "not_readable",
        "inspector": "not_applicable",
        "access_analyzer": "not_readable",
        "config": "not_readable"
      },
      "source_details": {
        "guardduty": "AccessDeniedException",
        "security_hub": "AccessDeniedException",
        "inspector": null,
        "access_analyzer": "AccessDeniedException",
        "config": "AccessDeniedException"
      },
      "ai_protection": null,
      "findings_attributed": null,
      "findings_not_attributed": null
    }
  ],
  "read_scope": {
    "mode": "fleet",
    "tenants": []
  }
};

/** `fleet-posture.one-tenant.json` */
export const FLEET_POSTURE_ONE_TENANT: FleetPosture = {
  "generated_at": "2026-01-01T00:00:00Z",
  "accounts": [
    {
      "account_alias": "place-one",
      "account_id": "222222222222",
      "region": "eu-west-1",
      "granted": true,
      "sources": {
        "guardduty": "enabled",
        "security_hub": "enabled",
        "inspector": "enabled",
        "access_analyzer": "enabled",
        "config": "enabled"
      },
      "source_details": {
        "guardduty": null,
        "security_hub": null,
        "inspector": null,
        "access_analyzer": null,
        "config": null
      },
      "ai_protection": "not_enabled",
      "findings_attributed": 2,
      "findings_not_attributed": null
    }
  ],
  "read_scope": {
    "mode": "tenants",
    "tenants": [
      "ws1"
    ]
  }
};

/** `fleet-shared-accounts.fleet-reader.json` */
export const FLEET_SHARED_ACCOUNTS_FLEET_READER: SharedAccount[] = [
  {
    "account_id": "222222222222",
    "account_alias": "place-one",
    "region": "eu-west-1",
    "tenants": [
      "hub9",
      "ws1"
    ],
    "tenant_tag_guard": {
      "state": "verified",
      "checked_at": "2026-01-01T00:00:00Z",
      "policy_name": "AgenticAI-SCP-14-TenantTagGuard",
      "attached_to": "account",
      "detail": null
    }
  }
];

/** Each answer under the name of the API's file it was copied from. */
export const WIRE_FIXTURES: Record<string, unknown> = {
  'agent-posture.detail.json': AGENT_POSTURE_DETAIL,
  'agent-posture.no-detail.json': AGENT_POSTURE_NO_DETAIL,
  'agent-data-access.detail.json': AGENT_DATA_ACCESS_DETAIL,
  'agent-data-access.no-detail.json': AGENT_DATA_ACCESS_NO_DETAIL,
  'agent-data-access.not-registered.json': AGENT_DATA_ACCESS_NOT_REGISTERED,
  'agent-data-access.not-readable.json': AGENT_DATA_ACCESS_NOT_READABLE,
  'fleet-posture.fleet-reader.json': FLEET_POSTURE_FLEET_READER,
  'fleet-posture.one-tenant.json': FLEET_POSTURE_ONE_TENANT,
  'fleet-shared-accounts.fleet-reader.json': FLEET_SHARED_ACCOUNTS_FLEET_READER,
};
