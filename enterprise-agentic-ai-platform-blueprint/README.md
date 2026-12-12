# Enterprise Agentic AI Platform Blueprint on AWS

[![version](https://img.shields.io/badge/version-1.0.0-blue)](#)
[![AWS CDK](https://img.shields.io/badge/AWS%20CDK-TypeScript-orange)](https://aws.amazon.com/cdk/)
[![reference Region](https://img.shields.io/badge/reference%20Region-eu--west--1-blue)](#15-known-limitations-and-support-envelope)
[![license](https://img.shields.io/badge/license-MIT--0-blue)](LICENSE)

An enterprise Agent Factory reference architecture for organizations where hundreds of engineers across many product teams need to build, govern, release, and operate agentic use cases. This repository provides a concrete AWS implementation centered on Amazon Bedrock AgentCore, while the architecture itself is expressed as capability contracts that can be implemented with suitable customer-selected technologies.

This is not a single-agent deployment example. It separates an **enterprise control plane**, operated as an internal platform product, from **repeatable workstream cells** where delivery teams own their agents, tools, data, and production outcomes. Central teams define paved roads, policy, approved models and tools, evidence requirements, and fleet visibility; engineering teams consume those capabilities through versioned interfaces and pipelines without waiting for the platform team to deploy every application.

This blueprint is the governed platform foundation in [AWS Samples — Sample AI Agent Factory](https://github.com/aws-samples/sample-ai-agent-factory).

> **Status:** Sample and reference content published under MIT-0. It is not an AWS service. It deploys real, billable AWS resources. Review the architecture, IAM policies, quotas, data handling, operating model, and costs before using it with production or regulated workloads.
>
> **Architecture versus implementation:** Labels such as LLM Gateway, Tool Gateway, agent runtime, memory, identity, registry, policy engine, delivery pipeline, and observability describe architectural capabilities. AgentCore Gateway inference targets, LiteLLM, AgentCore Runtime, AgentCore Memory, AgentCore Identity, AWS Agent Registry, CodePipeline, and CloudWatch are implementation choices. Customers can select alternatives that fit their standards, but each replacement must preserve the stated security, identity, tenancy, lifecycle, and evidence contracts. The live support envelope applies only to the exact reference implementation that was tested.

[![Enterprise Agent Factory operating model and governed flow](assets/enterprise-agent-factory-concept.svg)](assets/enterprise-agent-factory-concept.svg)

_Figure 1 — Enterprise operating model and governed flow. AWS labels illustrate this repository's reference choices; the capability boundaries are the architecture. [Open the editable Draw.io source](assets/enterprise-agent-factory-concept.drawio)._

---

## Table of Contents

1. [Overview](#1-overview)
2. [Enterprise architecture](#2-enterprise-architecture)
3. [Deviations and key design decisions](#3-deviations-and-key-design-decisions)
4. [AWS services used](#4-aws-services-used)
5. [Prerequisites](#5-prerequisites)
6. [Deployment](#6-deployment)
7. [Golden paths for engineering teams](#7-golden-paths-for-engineering-teams)
8. [Cost](#8-cost)
9. [Fleet operations](#9-fleet-operations)
10. [Security](#10-security)
11. [Choice architecture](#11-choice-architecture)
12. [Compliance](#12-compliance)
13. [Multi-account scaling model](#13-multi-account-scaling-model)
14. [Architecture decision record](#14-architecture-decision-record)
15. [Known limitations and support envelope](#15-known-limitations-and-support-envelope)
16. [Cleanup](#16-cleanup)
17. [Contributors and license](#17-contributors-and-license)

---

## 1. Overview

At enterprise scale, the difficult problem is not creating the first agent. It is enabling many teams to create agents without producing hundreds of inconsistent identity models, tool integrations, prompt controls, deployment paths, observability conventions, and security exceptions.

The blueprint treats the Agent Factory as a product with four planes:

1. **Developer experience plane** — versioned agent templates, CLI and repository workflows, approved extension points, and self-service onboarding.
2. **Platform control plane** — Registry governance, model and Guardrail policy, shared inference, release orchestration, and reusable account baselines.
3. **Workstream execution plane** — isolated cells containing team-owned Runtime, Memory, Tool Gateway, tools, and application data.
4. **Assurance and operations plane** — organization policy, evidence gates, fleet telemetry, audit, incident response, quota management, and chargeback.

The unit of scale is a **workstream cell**, not a manually configured agent. A cell can represent a product, business domain, regulated boundary, or portfolio team. It is created from the same baseline and connected to the same platform contracts, then operated independently to contain blast radius and deployment cadence.

These planes are consumed through code, descriptors, pipelines and AWS consoles. The optional [Agent Factory Portal](docs/AGENT_FACTORY_PORTAL.md) is a product surface over three of them: a golden-path catalog and an onboarding intake for the developer experience plane, a governance catalog for the platform control plane, and one inventory of every agent with its owner, state and risk level for the assurance and operations plane. It is opt-in and read-only by default. It adds no plane and has no surface in the Workstream execution plane: the portal does not change a Workstream cell, with the one exception of incident containment that a cell grants, and every other change remains a pull request that the cell's own pipeline deploys. A deployment without the portal behaves exactly as before. Its validated envelope is narrower than the blueprint's and is recorded separately in [§15](#15-known-limitations-and-support-envelope).

Three further opt-ins of the portal are built, each off unless a deployment asks for it, and none gives the portal a write into a cell. With release approval, an authorized person answers the production approval of a cell's Workload pipeline in the portal, with the evidence of the release beside it: the pipeline deploys, and the portal hands over the decision and records who took it. A pipeline that takes its production approval only with a release receipt is not approved in the portal, and a pause at another manual approval is shown there and answered in the pipeline. With change proposals, one person proposes a change to a policy mode or to tool subscriptions and a second person decides it: the result is a change descriptor for a pull request, and the portal holds no repository credential. With billed cost, the portal shows what AWS bills an account, by allocation tag, from a snapshot that a schedule stores.

### 1.1 What the platform solves at enterprise scale

| Enterprise pressure                                      | Platform mechanism                                                                    | Outcome for hundreds of engineers                                                     |
| -------------------------------------------------------- | ------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------- |
| Every team invents its own agent stack                   | Versioned golden-path templates and one Workload pipeline contract                    | Teams start from supported patterns instead of assembling infrastructure from scratch |
| A central platform team becomes a ticket queue           | Self-service onboarding and delegated Workstream ownership                            | Product teams ship independently inside pre-approved boundaries                       |
| Models, prompts, and tools proliferate without ownership | Platform model allow-list, Bedrock Guardrails, AWS Agent Registry, and exact aliases  | Every production dependency has an owner, policy, and review state                    |
| Shared services create organization-wide blast radius    | Environment isolation plus repeatable Workstream cells                                | Failures and rollbacks are contained to a bounded cell or platform environment        |
| Security review happens after implementation             | Policy, adversarial, mutation, image, and deployed-runtime gates in the delivery path | Controls are tested before production rather than documented afterward                |
| Operations cannot see across accounts                    | CloudWatch OAM links, common dimensions, and centralized audit                        | Platform SREs can operate the fleet without owning application code                   |
| Spend cannot be assigned to products                     | Five-tag contract, application budgets, quotas, and CUR reconciliation                | FinOps can allocate shared and team-owned costs consistently                          |
| Regional support is assumed rather than proven           | Region-specific availability, policy, rollback, observability, and teardown gates     | Adoption claims remain bounded to evidence                                            |

### 1.2 How an engineer ships an agent

1. **Discover a paved road.** The engineer selects a task, chatbot, supervisor/worker, LangGraph, or CrewAI template maintained by the platform team.
2. **Create in a team-owned repository.** The template supplies the approved Gateway clients, prompt and tool extension points, evaluation corpus, and metadata contract.
3. **Select governed capabilities.** Models come from the Platform allow-list. Tools come from approved AWS Agent Registry records. Guardrail profiles come from the supported catalog.
4. **Open a pull request.** Source review, static checks, manifest hashing, image scanning, policy validation, and evaluation run before deployment.
5. **Deploy to the Workstream cell.** The Workload pipeline creates stable roles, completes the Platform permission handoff, and deploys nonproduction Runtime, Memory, and Tool Gateway resources.
6. **Prove behavior.** The deployed Runtime is exercised with authorized and adversarial twins. Quality, tool success, refusal, latency, cost, rollback, and telemetry gates fail closed.
7. **Approve production.** A human reviews evidence rather than a generic “pipeline succeeded” signal.
8. **Operate with the fleet.** The team owns its application SLOs and data; the platform team owns shared service health and common controls; Management receives centralized telemetry and audit.

The Platform team is not in the application deployment loop. It owns the contracts that make independent deployment safe.

### 1.3 Enterprise operating model

| Persona                  | Owns                                                                                                        | Does not own                                                                 |
| ------------------------ | ----------------------------------------------------------------------------------------------------------- | ---------------------------------------------------------------------------- |
| Platform engineering     | Golden paths, shared inference, Registry integration, pipelines, account baselines, compatibility lifecycle | Product requirements, application data, or day-to-day agent behavior         |
| Product and domain teams | Agent code, prompts, tools, evaluation cases, application SLOs, data classification                         | Platform model admission, shared Guardrail baselines, or organization policy |
| Security and risk        | Policy requirements, threat model, exception process, adversarial acceptance criteria                       | Manual deployment of every agent                                             |
| Platform SRE             | Shared Gateway health, fleet telemetry, quotas, rollback tooling, platform incident response                | Business correctness of each product agent                                   |
| FinOps                   | Allocation taxonomy, shared-cost policy, budgets, portfolio reporting                                       | Individual prompt design or model behavior                                   |
| Human approvers          | Risk-based production decisions using deployed evidence                                                     | Re-running technical checks by hand                                          |

Where the Agent Factory Portal is deployed, each persona signs in with a portal role mapped from an identity-provider group (`platform`, `security`, `sre`, `finops`, `approver`, `developer`, `readonly`). The role decides what a person reads and, with the opt-ins, which governed decisions that person can take. By default the four central roles read the fleet and every other role reads the tenants its groups hold. Reading wide gives no authority, and the portal moves no ownership in the table above: it records decisions and evidence, and deploys nothing. With release approval and change proposals switched on, the `approver`, `security` and `platform` roles can answer the production approval of a release for the tenants they hold, and a change to a policy mode or to tool subscriptions is proposed by one person and decided by another.

---

## 2. Enterprise architecture

The architecture is layered so organizational scale does not weaken ownership or controls. Shared policy and services remain centralized; mutable application state and execution remain inside repeatable Workstream cells.

### Two complementary architecture views

Figure 1 is the **operating-model view**: people, ownership, shared capability planes, repeatable cells, and governed flows. Figure 2 is the **AWS reference-implementation view**: the concrete services deployed by this repository and the numbered release/run cycle used by its live evidence.

[![Enterprise Agent Factory AWS service-level reference architecture](assets/enterprise-agent-factory-aws-services.svg)](assets/enterprise-agent-factory-aws-services.svg)

_Figure 2 — AWS service-level reference implementation. Account IDs are documentation placeholders. [Open the editable Draw.io source](assets/enterprise-agent-factory-aws-services.drawio)._

### Capability contracts and replaceable implementations

The architecture standardizes **what each component must do**, not one product for every customer. The repository supplies one integrated implementation so that the contracts can be deployed and tested end to end.

| Architectural capability               | Reference implementation in this repository                                                                                                       | Contract a replacement must preserve                                                                                                                                                |
| -------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| LLM Gateway                            | AgentCore Gateway with inference targets; `LiteLLMModel` is the current agent client. A LiteLLM gateway is an alternative implementation pattern. | Central, non-bypassable authentication, tenant context, model routing and allow-listing, Guardrail/policy enforcement, quotas or traffic controls, usage attribution, and telemetry |
| Tool / MCP Gateway                     | AgentCore Gateway with `AWS_IAM`, MCP targets, and PolicyEngine integration                                                                       | Authenticated MCP discovery/invocation, exact approved targets, least-privilege execution identity, tenant propagation, policy enforcement, audit, and failure isolation            |
| Agent runtime                          | AgentCore Runtime                                                                                                                                 | Immutable deployable revision, workload identity, isolation, health, scaling, logs, safe update, rollback, and invocation contract                                                  |
| Agent memory                           | AgentCore Memory with actor-scoped events and customer-managed KMS keys                                                                           | Tenant and actor isolation, encryption, retention, deletion, access policy, and auditable reads/writes                                                                              |
| Workload identity and token brokerage  | AgentCore Identity plus Cognito M2M                                                                                                               | Short-lived credentials, audience and issuer validation, tenant binding, rotation, revocation, no secret exposure, and traceable identity exchange                                  |
| Governance catalog / registry          | AWS Agent Registry and approved governance records                                                                                                | Ownership, lifecycle state, immutable descriptor identity, approval separation, versioning, discovery, and prevention of unapproved use                                             |
| Policy decision and enforcement        | AgentCore PolicyEngine, IAM/SCP controls, and the retained Lambda Cedar wrapper                                                                   | Fail-closed authorization, explicit subject/resource/action context, policy versioning, decision telemetry, positive/negative tests, and rollback                                   |
| Software delivery                      | GitHub, CodeConnections, CodePipeline, CodeBuild, and ECR                                                                                         | Reviewed immutable source, reproducible build, provenance, image/package scanning, nonproduction proof, approval, production promotion, rollback, and retirement                    |
| Observability                          | CloudWatch, CloudWatch Logs, X-Ray, Transaction Search when enabled, and OAM                                                                      | Correlated logs/metrics/traces, cell and fleet views, access separation, retention, alarms, request attribution, and restoration of temporary settings                              |
| Secrets and encryption                 | Secrets Manager and KMS                                                                                                                           | No plaintext output, scoped retrieval, rotation, encryption at rest/in transit, separation of duties, and deletion lifecycle                                                        |
| Landing zone and preventive governance | Organizations, Control Tower where adopted, Identity Center, IAM, SCPs, Security Hub, GuardDuty, and Config                                       | Account isolation, workforce access, preventive/detective controls, audit, exception handling, and delegated administration                                                         |
| Cost governance                        | Allocation tags, Budgets, Cost Explorer, and CUR                                                                                                  | Application/agent/tenant/environment attribution, shared-cost policy, budgets, anomaly response, and portfolio reporting                                                            |

A substitute is **not** automatically a drop-in configuration change. It can require new adapters, IaC, runbooks, threat-model updates, and migration logic. The substitute becomes supported only after the same positive/adversarial, mutation, load, rollback, observability, and teardown obligations pass for that implementation and Region.

### 2.1 Logical topology and cardinality

| Layer                       | Typical cardinality                                      | Purpose                                                                                                               |
| --------------------------- | -------------------------------------------------------- | --------------------------------------------------------------------------------------------------------------------- |
| Enterprise landing zone     | One per AWS Organization or regulated boundary           | Identity Center, Organizations controls, audit, log archive, central observability, security posture, and cost policy |
| Agent Factory control plane | One per supported Region and environment class           | Golden paths, Registry governance, pipelines, Guardrails, shared inference, fleet operations                          |
| Workstream cell             | Many—usually per product/domain and environment boundary | Team-owned Runtime, Memory, Tool Gateway, tools, data, and application release cadence                                |
| Agent workload              | Many per cell, subject to quotas and isolation design    | One governed agentic use case with explicit ownership and cost metadata                                               |

The Management, Platform, and Workstream names describe **account roles**, not a permanently fixed three-account estate. An enterprise can have one Management foundation, multiple validated Platform environments, and tens or hundreds of Workstream account pairs.

> **Scale boundary:** The design scales organizationally through repeatable cells and versioned contracts. The live support envelope in §15 proves one bounded Ireland topology; it is not a benchmark of hundreds of simultaneous developers, agents, or requests. Capacity and organizational rollout require independent quota, concurrency, load, soak, and operating-model validation.

### 2.2 Agent Factory control plane

The Platform account is operated as an internal product and exposes five versioned capability surfaces:

| Capability surface    | Platform responsibility                                                                                       | Team-facing contract                                                                                                  |
| --------------------- | ------------------------------------------------------------------------------------------------------------- | --------------------------------------------------------------------------------------------------------------------- |
| Developer enablement  | Curate templates, examples, CLI workflows, metadata schema, and upgrade guidance                              | A paved-road repository that can be instantiated without custom infrastructure design                                 |
| Governance catalog    | Manage approved models, Guardrail profiles, tool records, ownership, and lifecycle states                     | Stable identifiers and descriptors resolved during synthesis                                                          |
| Software supply chain | Run source, build, image, policy, evaluation, approval, rollback, and teardown controls                       | One predictable promotion path from pull request to production                                                        |
| Shared inference      | Operate the selected LLM Gateway, workload identity exchange, safety/policy interception, and model admission | Stable governed inference contract; this repository maps it to AgentCore Gateway inference targets and `LiteLLMModel` |
| Fleet operations      | Aggregate logs, metrics, traces, security signals, quotas, and cost dimensions                                | Common telemetry and support interfaces without taking application ownership                                          |

Platform capabilities are consumed through code, descriptors, and pipeline interfaces—not bespoke tickets or administrator sessions.

**Optional product surface.** The Agent Factory Portal presents these surfaces to people without adding an administrator session. It is opt-in, and what it shows for each surface is:

| Capability surface | Portal view |
| --- | --- |
| Developer enablement | The golden-path catalog with versions, support status and the adoption that registrations declare; "my agents" with the newest run of each cell's Workload pipeline; an onboarding intake whose result is a descriptor and the text of a pull request. Read-only. |
| Governance catalog | Agent records, tool records, Guardrail profiles and the model allow-list. With governed actions on: registration and approval of agent records, by separate registrar and approver functions and roles. With change proposals on: a change to the policy mode of a Workstream's Tool Gateways or to the tools it subscribes to, proposed by one person, decided by a second, and handed over as a change descriptor. |
| Software supply chain | Read-only release evidence: executions of a cell's Workload pipeline with the evaluation gate result. With release approval on: the production approval of that pipeline that waits, with the evidence of the release beside it, answered by a person who may decide it. A pipeline with the managed runtime canary is not approved in the portal, and a pause at another manual approval is shown and not decided. The pipeline deploys. |
| Shared inference | Read-only: Guardrail profiles and the configured model allow-list. |
| Fleet operations | One inventory of every agent with state, owner and risk level; fleet health, access graph, effective policy and effective access per tool, a check before a policy engine is switched from logging to enforcing, traces and metrics, and a hand-off to CloudWatch Omni. With a cell's grants: security posture and data access for that cell's agents. With containment granted by a cell: incident containment. With billed cost on: what AWS bills each account that grants the read, by allocation tag, from a stored snapshot. |

The portal records decisions and evidence. It is not an administration console and it deploys nothing: where a change starts in the portal, the result is a descriptor for a pull request, and the portal holds no repository credential. With release approval, the portal hands a person's answer to the production approval of a pipeline, and the pipeline deploys. See [docs/AGENT_FACTORY_PORTAL.md](docs/AGENT_FACTORY_PORTAL.md).

### 2.3 Repeatable Workstream cell

Each Workstream cell is an isolated application execution boundary containing:

- a team-owned source repository and Workload pipeline instance;
- stable IAM roles created before cross-account grants;
- nonproduction and production AgentCore Runtime and Memory resources;
- an `AWS_IAM` AgentCore Tool Gateway;
- Registry-approved targets and exact Platform Lambda aliases;
- team-owned tools and application data;
- local alarms, budgets, KMS keys, tags, and retention policy;
- an OAM source link into the enterprise observability plane.

A cell can deploy, roll back, or fail without requiring another product team to coordinate its release. Platform changes are versioned and evaluated against representative cells before broad rollout.

### 2.4 Four governed flows

#### Software delivery flow

```text
Engineer → pull request → source/build/synth → policy and image gates
         → stable roles → permission handoff → nonproduction
         → deployed-runtime evaluation → human approval → production
```

No direct developer deployment path writes into a Workstream account.

#### Inference flow

The architectural requirement is a governed **LLM Gateway** between agent workloads and model providers. The current AWS reference flow is:

1. The generated agent runs in AgentCore Runtime.
2. `LiteLLMModel` obtains a short-lived token through AgentCore Identity and Cognito M2M.
3. The agent calls the AgentCore Gateway inference endpoint through the LLM Gateway contract.
4. A request interceptor applies the stage Bedrock Guardrail to every untrusted turn.
5. The Gateway role invokes only an allow-listed Bedrock model target.

`LiteLLMModel` is a client adapter; it is not itself the deployed LLM Gateway. Customers can use AgentCore Gateway inference targets, a LiteLLM gateway, or another suitable managed or self-managed gateway. The selected implementation must prevent bypass and preserve identity, model policy, safety enforcement, traffic controls, usage attribution, audit, and failure behavior. Direct model-provider access is architecture-compatible only when those gateway obligations are implemented elsewhere and proven—it cannot silently remove them.

#### Tool flow

The architectural requirement is a governed **Tool / MCP Gateway** between agents and enterprise actions. The current AWS reference flow is:

1. The generated agent uses `MCPClient` with AWS SigV4.
2. AgentCore Gateway authenticates the Runtime role with `AWS_IAM`.
3. Gateway targets are derived from approved AWS Agent Registry governance records.
4. The Gateway service role invokes only subscribed Platform Lambda aliases.
5. AgentCore PolicyEngine can enforce per-tool policy; the Lambda Cedar wrapper remains rollback and defense in depth.

Customers can use another MCP Gateway, registry, or policy engine when it preserves authenticated discovery/invocation, exact target admission, least privilege, tenant propagation, policy decisions, audit, and failure isolation. Generated-agent code must not bypass the selected Tool Gateway to call privileged tools directly.

#### Telemetry and assurance flow

- Every cell emits common logs, metrics, traces, deployment evidence, and allocation dimensions.
- OAM links make Platform and Workstream telemetry queryable from Management.
- CloudTrail and retained audit data provide independent control-plane corroboration.
- Security, SRE, and FinOps views aggregate the fleet while preserving account ownership.

### 2.5 Permission handoff and retirement

The two-phase handoff prevents a pipeline from deploying a Gateway target before its stable principal exists:

1. The Workload pipeline creates stable Workstream roles and pauses at `GatewayPermissionReady`.
2. The Platform pipeline grants each environment's exact aliases to its exact Tool Gateway service-role ARN.
3. The live alias policies are verified.
4. The Workload pipeline resumes and deploys application resources.

Retirement reverses the order: Platform grants are removed before Workstream roles. This is an enterprise lifecycle rule, not a one-time installation detail.

### 2.6 Trust, resilience, and blast-radius boundaries

| Boundary                     | Primary controls                                                    | Blast-radius intent                                                              |
| ---------------------------- | ------------------------------------------------------------------- | -------------------------------------------------------------------------------- |
| GitHub to pipeline           | CodeConnections, explicit source branch, review, immutable revision | One repository change cannot silently source another branch                      |
| Platform deployment          | Scoped bootstrap trust and execution policies                       | Platform mutations remain inside the intended account and Region                 |
| Workstream deployment        | Pipeline-only writes and exact account/Region context               | Product teams cannot bypass common gates                                         |
| Runtime to Tool Gateway      | AWS_IAM, SigV4, exact Runtime role                                  | Compromise remains inside the cell's approved tool surface                       |
| Runtime to Inference Gateway | AgentCore Identity, Cognito M2M, CUSTOM_JWT                         | Shared inference receives short-lived, environment-bound identity                |
| Gateway to tools             | Exact aliases and exact service-role principals                     | One cell cannot invoke another cell's unapproved tools                           |
| Gateway to model             | Model allow-list, mandatory Guardrail, account quotas               | Model and safety policy remain centrally governed                                |
| Memory                       | Actor-scoped namespace, exact Memory ARN, customer-managed KMS key  | Session and tenant data remain cell scoped                                       |
| Observability                | OAM source links and scoped sink policy                             | Central operators can read fleet signals without receiving workload write access |
| Workforce to portal API (opt-in) | Web distribution whose web ACL holds an allow list by default and request limits per person and per source address; an origin secret; a gateway authorizer for the token and the caller key; the token verified again in every function | The API's own endpoint answers nobody who did not pass the distribution; a flood by one person or one source address is limited at the edge, after the delay stated in §15 |
| Portal to Workstream cell (opt-in) | Read-only fleet reader role that trusts one Platform role with an external id, and the roles of the portal's two proposal functions only where the cell grants the proposal checks; a read-only cost reader role in an account that grants it; containment only through roles the cell itself deploys | Central visibility does not become central write access; a cell that grants nothing cannot be changed from the portal |
| Portal to Workload pipeline (opt-in) | A release approver role that reads the state of the pipelines the cells name and answers their production approval, and no other approval; it cannot start, stop, retry or change a pipeline | An answer the portal gives is the decision of a person who holds the tenant, recorded with who and why; the pipeline stays the only path that deploys |

Resilience principles:

- isolate nonproduction and production;
- replicate Platform environments only after independent regional validation;
- use Workstream cells to contain application failures and release cadence;
- evaluate the deployed Runtime before promotion;
- continuously sample serving revisions during updates and rollbacks;
- treat native Gateway rate limits as approximate, fail-open traffic shaping;
- use IAM, SCPs, Guardrails, and account quotas as hard boundaries;
- keep Transaction Search opt-in because it changes account-wide behavior and incurs cost.

---

## 3. Deviations and key design decisions

### 3.1 D-01 — LLM Gateway implementation choice

The architecture requires an LLM Gateway capability; it does not require one gateway product for every customer. The earlier repository path used a self-managed LiteLLM gateway. The current live-validated AWS reference uses AgentCore Gateway inference targets and keeps `LiteLLMModel` as the OpenAI-compatible agent client.

- **Architectural invariant:** model traffic crosses a centrally governed, non-bypassable boundary with workload identity, tenant context, model admission, safety policy, traffic controls, attribution, and telemetry.
- **Current repository implementation:** AgentCore Identity and Cognito M2M, AgentCore Gateway inference targets, a mandatory Guardrail interceptor, allow-listed Bedrock targets, account quotas, and pipeline evaluation.
- **Valid customer alternatives:** LiteLLM or another managed/self-managed LLM Gateway can be appropriate for multi-provider routing, virtual keys, gateway-specific policy, or existing enterprise standards.
- **Migration obligation:** replacing the gateway can change authentication, streaming, tool-call encoding, rate limits, attribution, availability, and failure behavior; adapters and runbooks must be explicit.
- **Evidence boundary:** this repository's Ireland results prove the AgentCore reference implementation only. An alternative must rerun the full contract matrix before inheriting a support claim.

### 3.2 D-02 — infrastructure authored in AWS CDK

Infrastructure is authored in TypeScript AWS CDK, with Python and shell utilities where those ecosystems are the natural fit, and synthesized to CloudFormation.

The synthesized artifacts—not plausible-looking source—are the review boundary. The build validates rendered IAM policies, resource policies, SCPs, stack dependencies, and cdk-nag reports. Construct moves and logical-ID changes can replace resources, so refactors require an explicit CloudFormation diff.

Terraform was not selected because a second state model and review workflow would split one control surface. Customers standardized on Terraform can port the design, but must preserve the same effective policy and adversarial evidence contracts.

### 3.3 D-03 — centralized governance with workstream execution

Shared governance and inference services live in Platform; agent execution, Memory, and the Tool Gateway live in Workstream.

- **Why:** central model, tool, and Guardrail governance without giving Platform ownership of product execution.
- **Availability trade-off:** each environment's central Inference Gateway is shared. Isolate environments, use managed service resilience, and gate Gateway changes through deployed-runtime evaluation.
- **Organizational trade-off:** Platform consistency can become a bottleneck if capabilities require tickets. Versioned self-service interfaces and delegated Workstream ownership are therefore part of the architecture.
- **Tenancy:** identities, Registry records, aliases, Memory actors, application tags, and environment context remain explicit at every boundary.
- **Cost attribution:** application tags and supported inference attribution records stay outside the agent's ability to rewrite.

### 3.4 Dependency exceptions

`npm audit --package-lock-only` reports one accepted high-severity finding in this package and nothing critical: a `brace-expansion` copy bundled inside the `aws-cdk-lib` tarball, where npm `overrides` cannot reach it. A newer `aws-cdk-lib` release bundles a fixed copy; this package has not moved to it, because the Workload pipeline's artifact cleanup provider carries a patched copy of the present release's handler and refuses to synthesize with another one until that patch is reviewed. It is a build-time denial-of-service issue in glob expansion, reachable only from the synthesizing project's own patterns and never from deployed infrastructure.

It also reports accepted moderate-severity findings in `glob` and `minimatch`, in the test and lint tooling and in the same bundle, for which no release inside the declared ranges exists. They are build-time as well.

Anything beyond these is new and needs fixing. See [DEPENDENCY_EXCEPTIONS.md](DEPENDENCY_EXCEPTIONS.md) for the exposure analysis and the retirement conditions.

---

## 4. AWS services used

The following services form this repository's deployable and live-tested AWS reference implementation. They are not a universal mandatory product list; substitutions follow the capability contracts in §2 and reset the affected evidence boundary until independently validated.

| Capability                   | AWS services                                                                               |
| ---------------------------- | ------------------------------------------------------------------------------------------ |
| Agent runtime and governance | Amazon Bedrock AgentCore Runtime, Gateway, Identity, Memory, Policy, Registry, Evaluations |
| Models and safety            | Amazon Bedrock, Bedrock Guardrails, Bedrock application inference profiles                 |
| Identity and authorization   | AWS IAM, AWS STS, Amazon Cognito, IAM Identity Center, Cedar policy controls               |
| Organization governance      | AWS Organizations, AWS Control Tower where adopted, service control policies               |
| Delivery                     | AWS CodePipeline, AWS CodeBuild, AWS CodeConnections, AWS CloudFormation, AWS CDK          |
| Networking                   | Amazon VPC, VPC endpoints, security groups                                                 |
| Tool execution               | AWS Lambda                                                                                 |
| Data and encryption          | AWS KMS, Amazon S3, Amazon DynamoDB, AWS Secrets Manager, Amazon ECR                       |
| Observability                | Amazon CloudWatch, CloudWatch Logs, OAM, AWS X-Ray and Transaction Search when enabled; CloudWatch Omni (hub space, organization centralization rule) when adopted |
| Agent evaluation             | Amazon Bedrock AgentCore Evaluations (built-in, third-party and code-based evaluators), surfaced in CloudWatch Omni or the CloudWatch GenAI Observability console |
| Security posture             | AWS CloudTrail, AWS Config, Security Hub, GuardDuty, Inspector                             |
| Cost governance              | AWS Budgets, Cost and Usage Reports, allocation tags                                       |
| Agent Factory Portal (opt-in) | Amazon CloudFront, AWS WAF, Amazon S3, Amazon API Gateway (HTTP API), AWS Lambda, AWS Secrets Manager, Amazon DynamoDB, Amazon SQS, AWS Agent Registry; sign-in through Amazon Cognito, optionally federated with AWS IAM Identity Center over SAML. With billed cost: an Amazon EventBridge schedule, AWS Cost Explorer and AWS Budgets. With release approval: AWS CodePipeline, for the answer to a production approval. Microsoft Entra ID sign-in is implemented and is not validated live ([§15](#15-known-limitations-and-support-envelope)) |

Not every optional construct is part of the Ireland support envelope. See [§15](#15-known-limitations-and-support-envelope).

---

## 5. Prerequisites

Technical prerequisites:

- Node.js 20 or later.
- Python 3.12 or later.
- AWS CLI v2.
- AWS CDK v2.
- An AWS Organizations landing zone or equivalent account-governance model.
- At least Management, Platform, and Workstream account roles; an enterprise rollout typically adds many Workstream accounts and can separate environments.
- AWS Organizations or an explicit trusted-account set for the OAM sink policy.
- A GitHub organization, repository strategy, and AWS CodeConnections connection.
- Access to the selected Bedrock model in the target Region.
- Administrator access for initial bootstrap only. Pipeline deployments use generated scoped execution policies.
- Capacity and quotas for AgentCore, Bedrock, Lambda, CodeBuild, VPC, CloudWatch Logs, OAM, KMS, and Cognito.

Organizational prerequisites:

- a Platform product owner and service ownership model;
- a workstream/account-vending process;
- model, tool, Guardrail, and data-classification governance;
- production approval and security-exception policy;
- platform and application SLO ownership;
- FinOps allocation and shared-cost policy;
- an onboarding and upgrade path for delivery teams.

The currently validated reference Region is `eu-west-1` (Ireland). A different Region is a new validation target, not a configuration-only substitution.

---

## 6. Deployment

An enterprise rollout should start with one representative Workstream cell, prove the complete lifecycle, then onboard additional cells from the same versioned baseline. Do not create many accounts before rollback, observability, support ownership, and teardown are proven.

### 6.1 One-time setup

```bash
git clone https://github.com/aws-samples/sample-ai-agent-factory.git
cd sample-ai-agent-factory/enterprise-agentic-ai-platform-blueprint
npm ci
npm run build
npm test
npm run lint
npm run scrub
```

Set all three Region variables for CDK commands. The CDK child process can derive its Region from the SDK session, so setting only `CDK_DEFAULT_REGION` is insufficient.

```bash
export AWS_REGION=eu-west-1
export AWS_DEFAULT_REGION="$AWS_REGION"
export CDK_DEFAULT_REGION="$AWS_REGION"
```

### 6.2 Configuration

The CDK application reads `agenticai/*` context values. Keep real account IDs, secret ARNs, tokens, generated Registry context, and environment inventory outside source control.

Core Platform context:

- `agenticai/githubRepo`
- `agenticai/githubBranch`
- `agenticai/githubConnectionArn`
- `agenticai/organizationId`
- `agenticai/auditAccountId`
- `agenticai/logArchiveAccountId`
- `agenticai/platformNonprodAccountId`
- `agenticai/platformProdAccountId`
- `agenticai/workloadAccountIds`
- `agenticai/inferenceModelRateLimits`
- `agenticai/auditOamSinkArn`

Core Workload context:

- `agenticai/tenantId`
- `agenticai/agentId`
- `agenticai/applicationId`
- `agenticai/costCentre`
- `agenticai/workloadNonprodAccountId`
- `agenticai/workloadProdAccountId`
- `agenticai/workloadNonprodAvailabilityZones`
- `agenticai/workloadProdAvailabilityZones`
- `agenticai/enableGaRegistryConsumer=true`
- `agenticai/gaRegistryExpectedToolIds`
- `agenticai/gaRegistryNonprodContextFile`
- `agenticai/gaRegistryProdContextFile`
- `agenticai/workstreamGatewayRegion`
- `agenticai/enablePipelineRuntimeMemory=true`
- `agenticai/agentImageVariant=generated-agent`
- `agenticai/generatedAgentInference`

The generated agent uses a Gateway-specific `LiteLLMModel` subclass for Strands request and response formats, with the OpenAI SDK's public HTTP API for chat dispatch. This avoids loading unused SDK endpoint modules during the first inference. Required client setup remains inside the first-token timer; inference still uses the configured Gateway, identity, model, Guardrail and service tier.

Pin `agenticai/githubBranch` when deploying an unmerged branch. If omitted, the pipeline can silently source the repository's default branch instead of the revision under review.

Management stage context:

- `agenticai/importExistingOrganization=true` with `agenticai/existingRootId=<r-xxxx>` adopts an AWS Organization that already exists (Control Tower, or one created by hand): the stage skips the `AWS::Organizations::Organization` resource and parents its OUs under the supplied root. Without these keys the stage creates a new Organization, which fails in an account that already manages one.
- The stage creates five OUs directly under the root, named `Security`, `SharedServices`, `AgenticAI-Platform`, `AgenticAI-Workloads` and `AgenticAI-Sandbox` by default. AWS Organizations rejects two sibling OUs with the same name (`DuplicateOrganizationalUnitException`), so when the root already holds an OU with one of those names, rename the blueprint's OU rather than the existing one: `agenticai/organizationalUnitNames` takes a JSON object keyed by `security`, `sharedServices`, `agenticaiPlatform`, `agenticaiWorkloads` or `sandbox`, for example `-c 'agenticai/organizationalUnitNames={"security":"AgenticAI-Security"}'`.
- In an AWS Control Tower landing zone the `Security` OU is Control Tower's. Never delete it: Control Tower refuses every further action until a landing-zone reset, and logging and controls can lapse in between. Renaming it outside Control Tower also requires a landing-zone reset when accounts come from Account Factory, so use the override above instead.
- Enable the SCP policy type on the root before deploying (`aws organizations enable-policy-type --root-id <r-xxxx> --policy-type SERVICE_CONTROL_POLICY`); Control Tower landing zones already have it enabled.

### 6.3 Bootstrap with scoped policies

Generate one CloudFormation execution policy per account and Region:

```bash
python3 pipelines/bootstrap/render-cfn-execution-policy.py platform \
  --account-id <PLATFORM_ACCOUNT> \
  --region eu-west-1 \
  --target-account-id <PLATFORM_ACCOUNT> \
  --target-account-id <WORKSTREAM_ACCOUNT> \
  --target-account-id <MANAGEMENT_ACCOUNT> \
  --connection-arn <CODECONNECTIONS_ARN> \
  > platform-policy.json

python3 pipelines/bootstrap/render-cfn-execution-policy.py workstream \
  --account-id <WORKSTREAM_ACCOUNT> \
  --region eu-west-1 \
  > workstream-policy.json

python3 pipelines/bootstrap/render-cfn-execution-policy.py management \
  --account-id <MANAGEMENT_ACCOUNT> \
  --region eu-west-1 \
  --organization-id <ORGANIZATION_ID> \
  > management-policy.json

python3 pipelines/bootstrap/render-cfn-execution-policy.py audit \
  --account-id <AUDIT_ACCOUNT> \
  --region eu-west-1 \
  > audit-policy.json

python3 pipelines/bootstrap/render-cfn-execution-policy.py hub-role-boundary \
  --account-id <AUDIT_ACCOUNT> \
  --region eu-west-1 \
  > hub-role-boundary.json
```

The `management` document carries the CloudWatch Omni organization domain and, with `--organization-id`, the OU and SCP lifecycle pinned to `<ORGANIZATION_ID>`. CloudFormation stamps every OU and SCP it creates with the reserved `aws:cloudformation:stack-name` tag, so the document lets the role create OUs and SCPs only as part of `AgenticAI-Management-OrgStack` (override with `--stack-name`) and rename, delete, re-tag, attach or detach only the ones that stack created; OUs and SCPs that operators or other stacks own stay out of its reach. A document pinned to an organization cannot also create that organization, so the `management` stage deploys against an existing one when it runs through this role: if the account has no organization yet, create it once (`aws organizations create-organization --feature-set ALL`), enable the SCP policy type, then render with the new id and deploy the stage with `importExistingOrganization`. Rendering `management` without `--organization-id` emits only the Omni organization-domain and LogArchive statements (no OU/SCP lifecycle; a note on stderr says so). The Omni hub statements that the management document used to carry (space, hub roles, centralization rule, Transaction Search) now render only as `audit`, together with the OAM sink: an Audit account whose execution role was bootstrapped from the old management document must be re-bootstrapped with the `audit` document before the hub stage is deployed again. The `audit` document enumerates its KMS, CloudWatch Logs and OAM actions from the CloudFormation handler schemas and pins every typed Omni action to the hub's own resources (this Region's spaces and dashboards, the organization domain read-only, the one centralization rule the hub stack names `agenticai-fleet-<REGION>`); only actions the Service Authorization Reference gives no resource type use `*`, and those are kept to the hub Region by `aws:RequestedRegion`. It creates, tags or changes no KMS key: the hub's two keys are deployed by operators with their own credentials through the `omni-hub-keys` stage, and the hub stage imports them (`agenticai/omniHubKeyArns`); the execution role may only use keys that carry the `agenticai:omni-hub=true` tag the keys stack puts on them (`kms:Decrypt` and `kms:GenerateDataKey`, which the `AWS::CloudWatch::Space` handler calls on the caller's behalf) and read key metadata (`kms:DescribeKey`). Tagging a key at creation would need `kms:TagResource` on every key of the account and Region (KMS, "Controlling access to tags"), which would let the role bring any existing key under hub management, so that path is deliberately absent. The OAM sink lifecycle is pinned to the sinks of `AgenticAI-Platform-AuditStack` and `Nonprod-Audit` through CloudFormation's reserved stack-name tag (deploying the AuditStack under another name means extending `AUDIT_STACK_NAMES` in the renderer), and the two Transaction Search log groups are named explicitly.

```bash
# Operators, once per hub Region, with their own credentials:
npx cdk deploy --context stage=omni-hub-keys \
  --context agenticai/omniHubAccountId=<AUDIT_ACCOUNT> \
  --context agenticai/omniSynthesizer=cli-credentials
# Then the hub stage through the execution role, with the two outputs
# (adopt mode needs only centralizedLogs):
npx cdk deploy --context stage=omni-hub ... \
  --context 'agenticai/omniHubKeyArns={"space":"<OmniSpaceKeyArn>","centralizedLogs":"<OmniCentralizedLogsKeyArn>"}'
```

Moving a hub that was deployed with operator credentials (its stack owns the keys, which predate the tag) to the execution role: tag both keys once, pass their ARNs as `agenticai/omniHubKeyArns`, deploy once more with operator credentials (the keys keep their ARNs and leave the stack retained, so the space and the centralization rule keep encrypting under them), then switch to the execution role. This only holds with the default `RemovalPolicy.RETAIN`; never combine it with `agenticai/omniRetainKeys=false`, which would schedule the keys for deletion.

```bash
for alias in alias/agenticai/omni-space-<REGION> alias/agenticai/omni-centralized-logs-<REGION>; do
  key_id=$(aws kms describe-key --region <REGION> --key-id "$alias" --query KeyMetadata.KeyId --output text)
  aws kms tag-resource --region <REGION> --key-id "$key_id" --tags TagKey=agenticai:omni-hub,TagValue=true
  aws kms describe-key --region <REGION> --key-id "$key_id" --query KeyMetadata.Arn --output text
done
```

Every role the hub stage creates must carry a permissions boundary. Create `hub-role-boundary.json` once per hub Region in the Audit account as the customer-managed policy `AgenticAI-OmniHubRoleBoundary-<REGION>` (`aws iam create-policy --policy-name AgenticAI-OmniHubRoleBoundary-<REGION> --policy-document file://hub-role-boundary.json`; the rendered document pins that Region's datasets, batch evaluations, evaluator functions and keys, and IAM policy names are account-wide, so two hub Regions cannot share one policy) and deploy the hub stage with `-c agenticai/omniHubRoleBoundary=AgenticAI-OmniHubRoleBoundary-<REGION>`. The `audit` document creates the operator role only with the AWS-managed `CloudWatchOmniSpaceAccessPolicy` boundary the Omni documentation prescribes and lets only the AWS-managed Omni policies be attached to it (it has no inline policy); it creates every other hub role, or changes it in any way IAM can condition on a boundary (permissions, trust policy, description, policy attachments, deletion), only while the role carries the boundary rendered for the same Region, so a hub role created before the boundary existed cannot be re-trusted or otherwise changed through the execution role until an operator puts the boundary on it (reads and tags stay open); the role names are pinned to the Region; and it grants neither `PutRolePermissionsBoundary` nor `DeleteRolePermissionsBoundary`, so a boundary is set only when `CreateRole` creates the role and bounding or unbounding an existing role is never the execution role's to do, so a template deployed through the execution role cannot turn a hub role into an administrator. The boundary grants nothing itself and caps the roles to what they do in this account: the account's log groups (no delete, no resource policy), its datasets and batch evaluations, judge models and inference profiles, and, by the `agenticai:omni-hub=true` tag that operators put on them, the hub keys and the code-evaluator functions (tag a code-based evaluator function with it before naming it in `codeEvaluatorFunctionArns`; an untagged function is outside the ceiling). Actions the Service Authorization Reference gives no resource type (`StartBatchEvaluation`, `ListBatchEvaluations`, the field-index policy calls, `DescribeLogGroups`, `DescribeQueries`, `StopQuery`, `PutRecords`, `PutMetricData`) are authorized against `*` only, so they take `*` in the boundary and in the roles' own policies; pinned to an ARN they would silently be denied (`StartBatchEvaluation` and `ListBatchEvaluations` are additionally kept to the hub Region through `aws:RequestedRegion`). `StartQuery` and `GetQueryResults` take the queried log groups and stay account-scoped. A hub deployed with operator credentials and no boundary must be redeployed once with the context key, still with operator credentials, before it is deployed through the execution role.

Each document must fit one IAM managed policy (6,144 characters without whitespace); the renderer exits non-zero instead of emitting a document IAM would refuse.

Validate every generated identity policy:

```bash
aws accessanalyzer validate-policy \
  --region eu-west-1 \
  --policy-type IDENTITY_POLICY \
  --policy-document file://platform-policy.json
```

Create each document under the same local managed-policy name, then bootstrap the accounts:

```bash
export CFN_EXECUTION_POLICY_NAME=AgenticAICdkExecutionPolicyEuWest1
bash pipelines/bootstrap/bootstrap-cross-account.sh
```

Do not use `AdministratorAccess` as the CloudFormation execution policy. Validate effective allow and deny decisions with IAM simulation after propagation.

A hand-made execution policy that is narrower than the rendered `workstream` document must still allow three sets of calls that CloudFormation makes for the Workload stages. The rendered document allows all of them, and `tests/bootstrap/test_workstream_covers_release_repairs.py` pins that.

- `bedrock-agentcore:CreateAgentRuntimeEndpoint`, `bedrock-agentcore:TagResource`, `bedrock-agentcore:UntagResource` and `bedrock-agentcore:ListTagsForResource` on `arn:aws:bedrock-agentcore:<REGION>:<WORKSTREAM_ACCOUNT>:runtime/*`. AgentCore authorizes the endpoint and the tags of a new Runtime against the resource family as written, so a statement that names only the blueprint's own Runtimes does not cover them.
- `bedrock-agentcore:DeleteWorkloadIdentity` and the same three tag actions on `arn:aws:bedrock-agentcore:<REGION>:<WORKSTREAM_ACCOUNT>:workload-identity-directory/default`. AgentCore authorizes the tags of a new Runtime's workload identity against the directory, and deleting a Runtime, which a rollback does, removes the identity from it.
- For production with `agenticai/bootstrapQualifier` set, the lifecycle of the image scan role `AgenticAI-D03-prod-<tenant>-<agent>-imgscan`: `iam:CreateRole`, `iam:DeleteRole`, `iam:PutRolePolicy`, `iam:DeleteRolePolicy`, `iam:UpdateRole`, `iam:UpdateRoleDescription` and `iam:UpdateAssumeRolePolicy`, and `iam:AttachRolePolicy` and `iam:DetachRolePolicy` for `AWSLambdaBasicExecutionRole`. The role is created with the permissions boundary `AgenticAI-<tenant>-<agent>-prod-ImageScanBoundary` that the same stack creates, so a policy that conditions role creation on `iam:PermissionsBoundary` must admit that boundary.

Of these, the endpoint call and the two `TagResource` calls were refused in a deployment that used a narrower policy. The other calls are the ones the resource types and the service authorization reference declare for the same operations.

### 6.4 Deploy the Platform control plane

Create or update `AgenticAI-PlatformPipelineStack` with Gateway invoke permissions disabled:

```text
agenticai/enableGaGatewayInvokePermissions=false
```

Run the Platform pipeline. It creates environment Registries, governance records, tool aliases, Guardrails, Inference Gateways, and Management resources.

Review Registry descriptors before approval:

```bash
python3 scripts/live-agent-registry-spike/approve_pipeline_registry.py verify ...
python3 scripts/live-agent-registry-spike/approve_pipeline_registry.py apply ...
```

The utility verifies every record before submitting or approving any record.

### 6.5 Onboard a Workstream cell

Resolve one non-secret Registry context file per environment:

```bash
python3 pipelines/resolve_ga_registry_context.py \
  --account-id <PLATFORM_ACCOUNT> \
  --region eu-west-1 \
  --environment nonprod \
  --application-id <APPLICATION_ID> \
  --agent-id <AGENT_ID> \
  --tenant-id <TENANT_ID> \
  --cost-centre <COST_CENTRE> \
  --expected-tool-id tool-echo \
  --expected-tool-id tool-ping \
  --source-revision "$(git rev-parse HEAD)" \
  --output <NONPROD_CONTEXT_FILE>
```

Repeat for production. The resolver is read-only and fails if ownership tags, record state, descriptor digests, or target ARNs differ.

Deploy only the Workload pipeline root. It creates stable Workstream roles, creates the account-and-Region OAM link, and pauses at `GatewayPermissionReady`.

Read the nonproduction and production `GatewayServiceRoleArn` outputs. Update the Platform pipeline root with:

```text
agenticai/enableGaGatewayInvokePermissions=true
agenticai/gaGatewayServiceRoleArns=[<NONPROD_ROLE_ARN>,<PROD_ROLE_ARN>]
```

Run the Platform pipeline and verify each Lambda alias policy names its matching role ARN. Only then approve `GatewayPermissionReady`.

The Workload pipeline deploys nonproduction, invokes the deployed Runtime through the evaluation gate, and pauses before production. Review evaluation and adversarial evidence before approving production.

With `agenticai/enablePipelineRuntimeMemory=true` and `agenticai/agentImageVariant=generated-agent` the pipeline pauses at four more manual approvals, six in all. In the order an execution meets them:

| Stage           | Manual approval                                                 | What is reviewed before it is approved                                                                           |
| --------------- | --------------------------------------------------------------- | ---------------------------------------------------------------------------------------------------------------- |
| `Assets`        | `AssetsQualifiedBeforeRegistryRoles`                            | The published image and file assets. An assets-only qualification stops the execution here and does not approve. |
| `RegistryRoles` | `<production RegistryRoles stack>.ProdRegistryRolesPlanReview`  | The prepared production change set of the roles stack, before it is executed.                                    |
| `RegistryRoles` | `GatewayPermissionReady`                                        | The Platform pipeline granted every tool alias to both Gateway service roles, as above.                          |
| `Prod`          | `ProdGatewayApproval`                                           | The evaluation gate's evidence. This is the production approval; the canary follows it.                          |
| `Prod`          | `<production ToolGateway stack>.ProdToolGatewayPlanReview`      | The prepared production change set of the Tool Gateway stack, before it is executed.                             |
| `Prod`          | `<production RuntimeMemory stack>.ProdRuntimeMemoryPlanReview`  | The prepared production change set of the Runtime and Memory stack, before it is executed.                       |

AWS CodePipeline shows each change-set review with its stack's name and a dot before it, for example `AgenticAI-<TENANT_ID>-<AGENT_ID>-prod-ToolGateway.ProdToolGatewayPlanReview`. An approval is for one execution and does not carry over to the next. With `agenticai/runtimeCanary`, `ProdGatewayApproval` counts only when the IAM user named in `approverArn` gives it, once, with the pointer to the publication receipt as its summary ([Runtime canary routing](docs/RUNTIME_CANARY.md)). An approval by anybody else, or with another summary, makes the canary step fail, and a second approval of the same execution is refused as well, so that execution cannot be released.

For the next cell, automate these same inputs through your account-vending and repository-bootstrap process. Do not fork the control model.

### 6.6 Validation

Local gates:

```bash
npm run build
npm test
npm run lint
npm run scrub

python3 -m pytest tests/adversarial/unit -q
python3 -m pytest scripts/test_final_teardown.py scripts/test_residue_inventory.py -q
```

The same gates run on every pull request that touches this directory: `.github/workflows/enterprise-blueprint-ci.yml` (Node.js 22, Python 3.13, no AWS credentials). To run what it runs, from this directory:

```bash
npm ci
npx tsc --noEmit -p .
npm run lint
npx jest -w 2                 # the workflow runs it in two halves: --shard=1/2 and --shard=2/2
npm run scrub

python3 -m venv .venv && . .venv/bin/activate
python -m pip install -r requirements-test.txt
python -m pytest -rs pipelines scripts packages blueprints \
  tests/adversarial tests/bootstrap tests/integration tests/scripts tests/smoke \
  --ignore=scripts/live-agentcore-gateway-spike --ignore=scripts/live-agentcore-runtime-memory-spike \
  --ignore=scripts/live-agentcore-generated-agent-spike --ignore=scripts/omni
```

Four folders under `scripts/` pin another AWS SDK version or bring an agent framework of their own, so each runs in its own virtual environment; the `python` job of the workflow gives the install line and the folders of each. The tests that need a deployed stack skip themselves without credentials, and `-rs` lists each with its reason.

The Agent Factory Portal has its own checks. In `apps/agent-factory-portal/api`: `python -m pip install -r requirements-dev.txt`, `python -m pytest`, `python -m ruff check .` (one test runs the Blueprint's permit compiler and needs Node.js 22.6 or later; it skips itself on an older one). In `apps/agent-factory-portal/web`: `npm ci`, `npx vitest run`, `npx tsc -b --noEmit`, `npx eslint .`, `npm run build`.

For infrastructure changes, synthesize the exact account and Region topology with `npx cdk synth --strict`, review the generated templates, and require clean cdk-nag reports.

A behavior-changing revision is complete only after:

1. reviewed pipeline deployment;
2. an authorized positive call;
3. an unauthorized adversarial twin with an exact denial;
4. a mutation proving the test fails when the control is removed;
5. rollback and re-run to green;
6. centralized logs, metrics, and traces where claimed;
7. dependency-ordered teardown and direct resource inventory.

Live mode fails closed. Missing credentials, probes, resources, or expected denials are errors—not passing skips.

### 6.7 Common issues

| Symptom                                             | Likely cause                                                     | Corrective action                                                                                                             |
| --------------------------------------------------- | ---------------------------------------------------------------- | ----------------------------------------------------------------------------------------------------------------------------- |
| Pipeline sources old code                           | `agenticai/githubBranch` omitted                                 | Pin the intended branch and verify the Source revision before promotion.                                                      |
| CDK deploys to an unexpected Region                 | Only one Region environment variable set                         | Set `AWS_REGION`, `AWS_DEFAULT_REGION`, and `CDK_DEFAULT_REGION`; inspect synthesized environments.                           |
| OAM `CreateLink` is denied                          | Sink policy or execution policy lacks the exact source-link path | Keep Organizations and explicit-account trust in separate statements; grant OAM lifecycle and required `*:Link` dependencies. |
| OAM stack is `ROLLBACK_COMPLETE`                    | First create failed before a resource survived                   | Verify the stack is empty, delete only that exact stack, and let the reviewed pipeline recreate it.                           |
| Tool target creation is denied                      | Alias grants do not name the exact stable Gateway role           | Re-run the two-phase permission handoff and verify live alias policies.                                                       |
| Runtime returns a configuration error               | Generated-agent environment is incomplete                        | Populate the full tenant, agent, environment, Guardrail, model, and Gateway URL contract.                                     |
| Teardown stalls on Registry deletion                | AgentCore Registry deletion is asynchronous                      | Retry conflicts while records settle, then poll Registry absence before handling its KMS key.                                 |
| CloudFormation delete is denied after an IAM update | New policy version has not propagated                            | Wait and verify effective permission with IAM simulation before retrying.                                                     |
| Management stage fails on the Organization or an OU   | The account already manages an Organization, or an OU with a blueprint name exists | Deploy with `agenticai/importExistingOrganization=true` and `agenticai/existingRootId`; give the blueprint's OU another name with `agenticai/organizationalUnitNames` (never delete or rename a Control Tower OU). |
| X-Ray `TRACES` delivery fails with 400 `X-Ray Delivery Destination is supported with CloudWatch Logs` | Transaction Search was switched on in the same deployment and is still `PENDING` | Make the delivery (or the Runtime that owns it) depend on `TransactionSearchConstruct`, or add it in a second update once the destination is `ACTIVE`. |
| `AWS::XRay::TransactionSearchConfig` is `DELETE_FAILED` and the stack `ROLLBACK_FAILED` | The destination cannot be updated or deleted while `PENDING`                | Wait for `aws xray get-trace-segment-destination` to report `ACTIVE`, then delete the stack again.                              |

### 6.8 Optional: Agent Factory Portal

The portal is not part of the Platform or Workload pipeline, and nothing else in the blueprint depends on its stages. The stages (`agent-factory-portal-edge`, `agent-factory-portal`, `agent-factory-portal-fleet-reader`, `agent-factory-portal-containment`, `agent-factory-portal-external-reader`, `agent-factory-portal-cost-reader`, `agent-factory-portal-billing-reader`, `agent-factory-portal-agent-registry`, `agent-factory-portal-discovery-registry`) are deployed one at a time with `npx cdk deploy --context stage=<stage>`, after the Platform control plane exists: the portal reads the Platform Registry, and it reads a cell once that cell has deployed the fleet reader stage. The order, the context keys, each opt-in and the order of an upgrade are in [docs/AGENT_FACTORY_PORTAL.md](docs/AGENT_FACTORY_PORTAL.md).

The stages have execution documents of their own, so the `platform` and `workstream` documents are not widened:

```bash
python3 pipelines/bootstrap/render-cfn-execution-policy.py portal \
  --account-id <PLATFORM_ACCOUNT> \
  --region eu-west-1 \
  > portal-policy.json

python3 pipelines/bootstrap/render-cfn-execution-policy.py portal-extension \
  --account-id <PLATFORM_ACCOUNT> \
  --region eu-west-1 \
  > portal-extension-policy.json

python3 pipelines/bootstrap/render-cfn-execution-policy.py portal-cell \
  --account-id <WORKSTREAM_ACCOUNT> \
  --region eu-west-1 \
  > portal-cell-policy.json

python3 pipelines/bootstrap/render-cfn-execution-policy.py portal-billing \
  --account-id <MANAGEMENT_ACCOUNT> \
  --region eu-west-1 \
  > portal-billing-policy.json
```

The `portal` document serves the edge stage in `us-east-1` and the portal stage in the platform Region. It is nearly at the size limit of a managed policy, so what the portal stage needs beyond it is the `portal-extension` document, which holds the origin secrets of the API, the schedules of the cost collector and of the Registry cache refresh, the time-to-live setting of the Registry cache table, and the roles of the release approval function and of the two proposal functions: attach both to the same execution role. `portal-cell` serves the stages a cell deploys. It also names the role of the cost reader stage of billed cost, and the fourth document, `portal-billing`, serves the one optional stage of the management account, the billing tag reader. Render the documents from the build you deploy and attach them again before an opt-in is switched on: an execution role that still carries an earlier rendering is refused the new resources. The two Registry stages create a Registry, which is a protected authority, and are deployed by operators with their own credentials.

Three opt-ins of the portal stage are switched on by context, and each is off by default: `agenticai/portalCost=true` for billed cost, which also needs the cost reader stage in each account whose cost the portal is to show and, optionally, the billing tag reader stage in the management account; `agenticai/portalReleaseApproval=true` for release approval, which needs governed actions and a cell that names its Workload pipeline; and `agenticai/portalChangeProposals=true` for change proposals, which needs governed actions and, where a proposal is to be checked against what a cell runs, `agenticai/portalProposalChecks=true` on that cell's fleet reader stage. The guide has a subsection for each under "Deploy".

For an account that several tenants share, the `management` stage can attach the opt-in tenant-tag guard, `AgenticAI-SCP-14-TenantTagGuard`, to exactly the accounts named in `agenticai/tenantTagGuardAccountIds`. Where that stage runs through its scoped execution role, render the `management` document with one `--scp-account-id` for each of those accounts first. The guide states what the guard closes and what it does not, and what to know before it is attached or detached. The guard was validated attached as a service control policy once, for 37 minutes 6 seconds, to one shared account, from a stack of the validation that held its ten statements and not through the `management` stage. [§15](#15-known-limitations-and-support-envelope) has the line with its record, and what is still not proven.

---

## 7. Golden paths for engineering teams

The blueprints under `blueprints/` are starting points for **versioned enterprise golden paths**, not disconnected demos. A Platform team should publish supported versions, compatibility windows, migration guidance, and end-of-life dates, then make repository creation self-service through its developer portal or internal scaffolding system.

| Golden path                 | Framework | Best fit                             | Enterprise contract                                            |
| --------------------------- | --------- | ------------------------------------ | -------------------------------------------------------------- |
| `agenticai-task-agent`      | Strands   | Deterministic business task          | Max-iteration guard, baseline Guardrail, optional durable HITL |
| `agenticai-chatbot-agent`   | Strands   | Customer or employee conversation    | Streaming, conversation memory, human handoff                  |
| `agenticai-multi-agent`     | Strands   | Supervisor and bounded workers       | Separate identities, explicit delegation, bounded fan-out      |
| `agenticai-langgraph-agent` | LangGraph | State-machine or graph orchestration | Same Gateway and governance boundaries through an adapter      |
| `agenticai-crewai-agent`    | CrewAI    | Role-oriented crew orchestration     | Same approved-tool and Guardrail contracts through an adapter  |

The versions and support windows of these golden paths are published in `blueprints/golden-paths.json`, which the optional Agent Factory Portal serves as its golden-path catalog. A conformance test (`tests/conformance/phase-32-portal-developer-experience.test.ts`) keeps that file, this table and the directories under `blueprints/` alike.

A production template should provide:

- repository metadata and ownership;
- supported model and Guardrail selection;
- `LiteLLMModel` and `MCPClient` wiring;
- prompt and tool extension points;
- evaluation and adversarial case structure;
- manifest and image provenance;
- deployment pipeline registration;
- dashboards, alarms, budgets, and on-call metadata;
- upgrade and retirement instructions.

Delivery teams customize agent logic, prompts, tools, evaluation cases, data access, and application SLOs. They consume an approved implementation profile and do not bypass the selected LLM Gateway or Tool Gateway contracts, governance approval, least-privilege roles, or pipeline path. Platform engineering can publish additional implementation profiles when each one has an owner, compatibility contract, migration path, and independent evidence.

The checked-in task and chatbot prompt assets use `.txt` so this blueprint keeps one canonical Markdown document. Generated projects can choose their own documentation and prompt extensions.

### Platform product metrics

At scale, platform success is measured by outcomes, not resource count:

- median time from approved use case to first nonproduction deployment;
- percentage of agents on a supported golden-path version;
- pipeline lead time and rollback success;
- policy and image gate failure rates;
- model, tool, and Guardrail reuse;
- support tickets per onboarded team;
- fleet SLO and incident trends;
- unallocated spend and tag coverage;
- time to retire a Workstream cell with zero residual resources.

The optional Agent Factory Portal presents part of this. Its golden-path catalog shows each version with a support status and counts adoption from the golden path each registration declares: that is the declared share of agents on a supported version, and it is not verified against the repository or the deployed image. Its onboarding intake produces the descriptor and the text of the pull request, and "my agents" shows the newest run of each cell's Workload pipeline. The portal holds no repository credential, so repository creation stays with the Platform team's own scaffolding. With billed cost switched on, which is an opt-in, the portal shows for each account that grants the read the cost by agent, tenant, application and cost centre, what carries no tag value, and the budget of each cell, from a snapshot that a schedule stores, and it counts how many of the Runtimes it reads carry each allocation tag. An allocation by tag is not validated live yet ([§15](#15-known-limitations-and-support-envelope)). The other metrics above are left out of the portal ([docs/AGENT_FACTORY_PORTAL.md](docs/AGENT_FACTORY_PORTAL.md#roadmap)).

---

## 8. Cost

The enterprise cost model has two layers:

1. **Shared Platform cost** — Inference Gateways, pipelines, Registry governance, security services, central observability, and platform operations.
2. **Workstream cost** — Runtime, Memory, Tool Gateway, tools, data, logs, builds, and model consumption attributable to an application or portfolio.

Costs depend on model traffic, Runtime duration, retention, VPC endpoints, build frequency, security services, and optional account-wide observability. Whole-account Cost Explorer totals are not blueprint attribution when accounts host unrelated workloads.

Recommended controls:

- allocation tags on every supported application resource;
- per-application and portfolio budgets;
- account-level Bedrock quotas;
- model routing by quality and latency need;
- bounded log, image, and build retention;
- monthly CUR reconciliation by cost centre, application, agent, tenant, and environment;
- an explicit policy for allocating shared Platform cost;
- approval before enabling Transaction Search.

Native Gateway rate limits are approximate traffic shaping. Do not use them as a billing ceiling or authorization control.

---

## 9. Fleet operations

Enterprise operation has two scopes: **cell operations**, owned by product teams, and **fleet operations**, owned by Platform SRE. Central visibility must not become central write access.

### 9.1 Release and fleet lifecycle

- Every production change flows through the reviewed pipeline.
- Nonproduction deploys and is invoked before production approval.
- Evaluation covers regression, quality, tool success, refusal, latency, and cost.
- Runtime changes require continuity sampling through update, rollback, and restore.
- A failing or missing evaluation blocks promotion.
- Golden-path versions have support and retirement windows.
- Platform changes are canaried against representative cells before fleet rollout.
- Direct Workstream deployment is outside the supported operating model.

### 9.2 Observability

The Platform pipeline root and every distinct Workstream account-and-Region create one OAM source link to the Management sink. A same-account nonproduction/production topology shares one link to avoid cardinality conflicts.

Fleet telemetry should support slicing by `application-id`, `agent-id`, `tenant-id`, `cost-centre`, `environment`, account, Region, golden-path version, model, tool, and deployment revision.

OAM links share Logs, Metrics, and Traces. Verify central visibility by owning account; link presence alone does not prove Management can query the data.

Gateway application logs require a CloudWatch Logs delivery. Gateway spans require Transaction Search and a `TRACES` delivery. Transaction Search changes account-wide behavior and incurs cost, so it is opt-in. Allow for regional propagation, correlate admitted and throttled requests, and restore every temporary source, destination, delivery, resource policy, log group, and account setting.

#### CloudWatch Omni (optional hub model)

CloudWatch Omni adds an off-console, SSO-fronted fleet experience (agent traces, sessions, topology, natural-language queries, evaluations) on top of the telemetry the blueprint already emits. It does not read OAM links: a space reads only the CloudWatch Dataset of the account and Region that host it, so the blueprint feeds one **hub space per Region** in the Audit/Observability account through one **organization centralization rule** (logs, metrics, traces and the Context Graph; destination log groups named by source account and Region; every copy encrypted under the hub CMK). OAM links stay in place for the CloudWatch console GenAI Observability view. See [`docs/CLOUDWATCH_OMNI_INTEGRATION.md`](docs/CLOUDWATCH_OMNI_INTEGRATION.md), the `omni-domain` and `omni-hub` CDK stages, `@agenticai/omni`, and ADR-15 to ADR-19.

[![CloudWatch Omni fleet telemetry flow into the Observability hub](assets/enterprise-agent-factory-omni-telemetry-flow.svg)](assets/enterprise-agent-factory-omni-telemetry-flow.svg)

_Figure 3 — CloudWatch Omni telemetry flow: what each source account emits, the one organization centralization rule that copies it into the hub, the Omni space surfaces that show it, and the table of what the hub holds per telemetry type. Account IDs are documentation placeholders. [Open the interactive version](assets/omni/telemetry-flow-interactive.html) (clone the repository and open the file in a browser; click a log-group chip, a surface card or a table row to follow one telemetry type end to end; the page loads nothing from the network) or [the editable Draw.io source](assets/enterprise-agent-factory-omni-telemetry-flow.drawio). All three files are generated by `scripts/omni/render_telemetry_flow_figure.py`; `scripts/omni/test_render_telemetry_flow_figure.py` fails when they drift._

Adopting Omni changes two defaults for the accounts it observes: Transaction Search must be on in every source account (`agenticai/enableTransactionSearch`), and a version under evaluation must keep prompt and response content in spans (`agenticai/runtimeKeepPromptContentInSpans`) with declared PII attributes redacted in-process (`agenticai/runtimeRedactSpanAttributes`). Both remain explicit opt-ins (ADR-13, ADR-18).

#### Production evaluation options

Continuous production evaluation runs through Amazon Bedrock AgentCore Evaluations in either of two supported shapes (ADR-17): **option A, CloudWatch Omni**, where the hub space runs online evaluations over centralized spans and shows scores beside the traces; or **option B, AgentCore native**, where each cell deploys `AgentCoreOnlineEvaluationConstruct` in the account that owns its spans and reads results in the CloudWatch GenAI Observability console across OAM links. Both use the same evaluator catalog (`@agenticai/agentcore-evaluations`), the same execution-role shape, the same deterministic code-based policy evaluator, and the same result contract (OpenTelemetry GenAI evaluation events in CloudWatch Logs plus CloudWatch metrics, alarmed into the evaluation-gates failures topic). The legacy `@agenticai/online-evaluation` Lambda watchdog remains outside the support envelope and is superseded by both options. Ahead of promotion, `scripts/golden_dataset_gate.py` closes the loop the other way: it curates golden scenarios from the hub's centralized traces into an immutable AgentCore Evaluations Dataset version, batch-evaluates the candidate against that version as ground truth (expected responses, assertions, expected tool trajectory), and applies the same `EVAL_*` thresholds as `scripts/evaluation_gate.py` (validated live: PASS on the agent's own golden version, FAIL on a version whose trajectory it no longer meets).

### 9.3 Incident ownership

| Signal                           | Primary owner       | First moves                                                                                                   |
| -------------------------------- | ------------------- | ------------------------------------------------------------------------------------------------------------- |
| One agent regresses              | Product team        | Compare revision and evaluation evidence, stop promotion, roll back the cell                                  |
| Shared inference degrades        | Platform SRE        | Isolate environment and target, inspect quotas and Gateway telemetry, communicate fleet impact                |
| Guardrail intervention spike     | Product + Security  | Correlate traces, classify attack/content/PII, add adversarial regression, change policy through review       |
| Tool-call loop                   | Product team        | Identify repeated qualified tool, stop affected workflow, fix termination signals                             |
| Cross-cell authorization anomaly | Security + Platform | Contain the principal, read effective policy and CloudTrail, verify exact aliases and Registry records        |
| Missing centralized telemetry    | Platform SRE        | Verify OAM and deliveries, check regional propagation, preserve workload operation while restoring visibility |
| Unallocated spend                | FinOps + owner      | Find missing tags or shared-cost mapping, cap through quotas/budgets rather than authorization changes        |

Where a cell has deployed the containment stage, "contain the principal" can be carried out from the Agent Factory Portal for an AgentCore Runtime: one deny statement on the Runtime's resource policy refuses every invocation and its running sessions are stopped; a release removes exactly that statement. Contain needs the `security`, `platform` or `sre` portal role for the agent's tenant, a release needs `security` or `platform`, and the person who contained an agent cannot release it. Enforcement is not instant. Measured on a live Runtime, an occasional invocation still succeeded for up to 52 seconds after a contain, and some calls were still refused four and a half minutes after a release, so the portal states about 90 seconds to close and about 5 minutes to reopen. Those delays were measured on the earlier portal release that [the inventory and containment record](docs/evidence/agent-factory-portal-inventory-and-containment.md) describes, on 2026-11-27 and 2026-11-28. Sessions are stopped in two stages: the request stops up to 1,000 of them within its time, and background sweeps finish the rest. On a Runtime with 2,200 live sessions, on the build of commit `4b082b8`, the request stopped 528 sessions and the first sweep stopped the 1,673 that still ran, in about 112 seconds, and left none running. Containment covers the Runtime only: revoking a tool grant, a credential or a Memory permission remains a pipeline change. A cell that has not deployed the stage cannot be contained from the portal.

### 9.4 Review cadence

Recommended cadence:

- platform service and architecture review quarterly;
- cost, capacity, and quota review monthly;
- dependency, image, and SBOM review monthly;
- IAM/SCP drift and Access Analyzer review quarterly;
- Guardrail and adversarial corpus review for every behavior change;
- representative-cell rollback and failure injection quarterly;
- teardown rehearsal before widening a Region or portfolio support envelope.

### 9.5 Agent Factory Portal (optional)

The Agent Factory Portal gives the personas of §1.3 one place to see the fleet and to take the decisions the operating model assigns to people. It is the system of record and decision for agents: which agents exist, who owns them, what they can reach, what was approved and by whom. CloudWatch Omni remains the place for telemetry; the portal links to it and does not repeat it.

| Portal capability | What it gives fleet operations | Opt-in |
| --- | --- | --- |
| Inventory | Every agent in one of three states (registered and detected, registered only, detected only), five flags and a risk level that lists its reasons; CSV and JSON export | Base. Organization-wide detection adds the discovery Registry stage and one management-account step |
| Assurance views | Fleet health from CloudWatch alarms, access graph, the deployed AgentCore Policy Engine policies and their mode, effective access per tool, a check before a policy engine is switched from logging to enforcing, release evidence from the Workload pipeline, traces and metrics | Base |
| Security posture and data access | What Amazon GuardDuty, AWS Security Hub CSPM, Amazon Inspector, IAM Access Analyzer and AWS Config of the cell's account hold about each agent, as inputs to the risk level; what a registration declares about data beside what the role of its Runtime can reach. The portal reads what is on, and enables or changes nothing | Per cell: two grants on that cell's fleet reader |
| Governance catalog | Agent and tool records, Guardrail profiles, the model allow-list | Base |
| Developer views | Golden-path catalog, "my agents", onboarding intake | Base |
| Governed registration and approval | Separate registrar and approver functions and roles, no self-approval, an append-only audit trail, periodic review, retirement, one evidence document per agent | `agenticai/portalGovernedActions=true` and the agent Registry stage |
| Incident containment | See §9.3 | Per cell: the containment stage in that cell |
| Billed cost | What AWS bills each account that grants the read, as AWS Cost Explorer reports it: the month to date and the previous month, the cost by agent, tenant, application and cost centre, what carries no tag value, the budget of each cell, and an agent's own billed figure on its page. The pages read a snapshot that a scheduled collector stores, so no request to the portal reaches AWS Cost Explorer. A figure that is not known is said to be not known and is never shown as zero. The fleet's cost is shown to the `finops` and `platform` roles | `agenticai/portalCost=true`; per account, the cost reader stage; optionally the billing tag reader stage in the management account |
| Release approval | The production approval of a cell's Workload pipeline that waits, shown on the agent's release evidence with the evidence of the release beside it. A person who holds the tenant and the `approver`, `security` or `platform` role approves or rejects it with a reason; whoever proposed a change that was approved for the Workstream in the last 30 days cannot approve its release. A pipeline with the managed runtime canary takes its production approval only from the approver it names, with the release receipt: the portal refuses an approval of it and takes a rejection. A pause at another manual approval of the pipeline is shown and is answered in the pipeline. The pipeline deploys: the portal hands over the decision and records who took it | `agenticai/portalReleaseApproval=true`, with governed actions and a cell that names its pipeline |
| Change proposals | A change to the policy mode of a Workstream's Tool Gateways, or to the tools it subscribes to, proposed by one person and approved or rejected by a second. An approval yields a change descriptor and nothing else | `agenticai/portalChangeProposals=true`, with governed actions; per cell, the proposal checks grant on that cell's fleet reader |

The portal keeps the rule this section opens with. Its API role and the reader role in each cell hold read actions only, and synthesis fails if a non-read action is added to the reader. It creates no resource in a Workstream account, and containment is the only write it can perform there; every other change to a cell is a pull request and the cell's pipeline. Reads are scoped by tenant by default, so a product team reads its own tenants and the central roles read the fleet. Every decision is recorded with who and why. Release approval answers an approval of a pipeline that runs in the Platform account, and a change proposal ends in a descriptor that a person carries into a pull request: neither is a write into a cell, and the portal holds no repository credential. Operator guide: [docs/AGENT_FACTORY_PORTAL.md](docs/AGENT_FACTORY_PORTAL.md). Live evidence: `docs/evidence/`. Validated envelope and open items: [§15](#15-known-limitations-and-support-envelope).

---

## 10. Security

### 10.1 Control summary

- Scoped CDK execution policies generated per account and Region.
- Organizations SCPs for model, Region, Guardrail, Registry, Gateway, and deployment boundaries.
- Mandatory Bedrock Guardrail request interceptor on the Inference Gateway.
- Model allow-list on the Gateway execution role.
- Cognito M2M and AgentCore Identity short-lived credentials.
- `AWS_IAM` authentication for the Workstream Tool Gateway.
- Registry-approved tool descriptors and exact Lambda alias ARNs.
- Exact Workstream role principals on Platform alias policies.
- Actor-scoped AgentCore Memory and customer-managed KMS keys.
- Digest-bound ECR image scanning that blocks Critical or High findings.
- Human approval after deployed-runtime evaluation.
- Five allocation tags: `application-id`, `agent-id`, `tenant-id`, `cost-centre`, and `environment`.
- OAM links for centralized Logs, Metrics, and Traces.
- Optional Agent Factory Portal: a read-only API role and read-only cell reader roles with an external id; separate registrar, approver, containment and sweeper roles; the API reached only through the web distribution, with an origin secret, a gateway authorizer for the token and the caller key, and request limits per person and per source address; token verification again in every function; reads scoped by tenant by default; and an append-only audit trail. Each further opt-in adds a function and a role of its own: a release approver role that can answer the production approval of the pipelines the cells name and no other approval; a proposer role and a change approver role, each of which writes a partition of the audit trail that the other cannot write; and a cost collector role that holds no billing action and reaches AWS Cost Explorer only through read-only reader roles that the accounts deploy.

### 10.2 Threat and evidence model

The [2026-11-25 remediation migration](docs/SECURITY_REMEDIATION_MIGRATION.md)
documents the Management SCP-09 account inputs, exact approved protocol
digests, legacy D-03 allocation migration, required deployment twins, and the
protected authority manifests and enrollment for exact SCP exception identities.

The design addresses STRIDE, the OWASP Top 10 for LLM Applications, and agent-specific risks such as prompt injection, excessive agency, insecure tools, cross-tenant memory access, supply-chain tampering, policy bypass, and unsafe rollback.

A denied request is evidence only when it proves the intended control:

- authentication failures do not prove authorization;
- missing resources do not prove policy denial;
- validation errors do not prove enforcement;
- timeouts and 5xx responses do not prove denial;
- every negative test requires an authorized positive twin in the same run;
- denial evidence names the exact error code and status and is independently correlated;
- a mutation removes the control and demonstrates that the adversarial test then fails.

The adversarial harness under `tests/adversarial/` validates the evidence schema, twin ledger, sanitization, and domain catalog offline. Live probes fail closed when requested evidence is unavailable. Evidence must not contain account IDs, credentials, tokens, prompts, or sensitive response content.

### 10.3 Shared responsibility

- **AWS** operates managed services under the AWS Shared Responsibility Model.
- **Platform engineering** owns the blueprint, shared services, interfaces, upgrades, and control evidence.
- **Product teams** own application code, tools, prompts, evaluation corpora, data classification, and application incidents.
- **Security and compliance** own requirements, exceptions, risk acceptance, and independent assurance.
- **Platform SRE** owns shared service reliability and fleet operations.
- **FinOps** owns allocation policy, shared-cost treatment, and portfolio reporting.

Report security issues privately through the [AWS vulnerability reporting process](https://aws.amazon.com/security/vulnerability-reporting/), not a public GitHub issue.

---

## 11. Choice architecture

The reference defaults below are integrated choices, not universal mandates. A customer-selected alternative is architecture-compatible only when it implements the capability contract, has a named owner and lifecycle, and passes the affected validation matrix.

| Decision                     | Reference default                                                   | Supported alternative or obligation                                                                                                                           |
| ---------------------------- | ------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Architecture profile         | AgentCore-centered AWS reference                                    | Publish each approved profile as a versioned bundle of gateway, identity, runtime, policy, telemetry, and delivery contracts                                  |
| Organizational unit          | Workstream cell per product/domain boundary                         | Define ownership, data boundary, environment model, implementation profile, and retirement contract before vending accounts                                   |
| LLM Gateway                  | AgentCore Gateway inference targets with `LiteLLMModel` client      | LiteLLM or another suitable gateway; preserve non-bypassable identity, routing, safety, model policy, traffic control, attribution, and telemetry             |
| Tool / MCP Gateway           | AgentCore Gateway with AWS_IAM and PolicyEngine                     | Another suitable MCP gateway; preserve authenticated discovery/invocation, exact target admission, tenant context, least privilege, policy, and audit         |
| Agent runtime                | AgentCore Runtime                                                   | Another managed runtime, container platform, or compute service; preserve identity, isolation, health, scaling, immutable deployment, logs, and rollback      |
| Agent memory                 | AgentCore Memory                                                    | Another state or memory service; preserve actor/tenant isolation, encryption, retention, access control, audit, and deletion                                  |
| Identity and token brokerage | AgentCore Identity plus Cognito M2M                                 | Enterprise IdP/token broker with equivalent issuer, audience, tenancy, short-lived credentials, rotation, revocation, and traceability                        |
| Governance catalog           | AWS Agent Registry                                                  | Another governed catalog with ownership, approval separation, immutable descriptors, versioning, lifecycle, discovery, and admission enforcement              |
| Policy enforcement           | AgentCore PolicyEngine, IAM/SCPs, retained Cedar wrapper            | Another PDP/PEP combination; preserve fail-closed decisions, context, versioning, telemetry, positive/negative tests, and rollback                            |
| Software delivery            | GitHub, CodeConnections, CodePipeline, CodeBuild, ECR               | Another enterprise delivery stack; preserve immutable reviewed source, provenance, scanning, nonproduction proof, approval, promotion, rollback, and teardown |
| Observability                | CloudWatch, X-Ray, Transaction Search when enabled, and OAM         | Another telemetry stack; preserve correlated logs/metrics/traces, cell/fleet views, alarms, access separation, attribution, and retention                     |
| Platform instance            | One validated Ireland environment                                   | Additional Region or regulatory boundary requires an independently operated and validated Platform instance                                                   |
| Account separation           | Management, Platform, Workstream roles                              | Nonproduction and production may use separate accounts; same-account profiles deduplicate singleton resources                                                 |
| Guardrail / safety policy    | Stage Bedrock Guardrail baseline                                    | Another safety enforcement layer requires pre-model enforcement, versioning, failure behavior, telemetry, and positive/adversarial proof                      |
| Models                       | Platform allow-list                                                 | Adding a provider or model requires availability, policy, residency, quality, cost, attribution, and denial validation                                        |
| Rate limiting                | Native Gateway profile                                              | Treat as fail-open shaping; use IAM/policy and provider quotas for hard boundaries                                                                            |
| Transaction Search           | Off                                                                 | Enable deliberately, account for cost, and verify restoration if temporary                                                                                    |
| Evaluation thresholds        | Platform defaults                                                   | Teams can tighten; weakening requires explicit risk acceptance                                                                                                |
| Product surface for people   | None: code, descriptors, pipelines and AWS consoles | Agent Factory Portal (opt-in), or an existing internal portal that keeps the same rules: read-only by default, no write to a Workstream account except containment that a cell grants, decisions separated by role and recorded |
| Portal sign-in               | Amazon Cognito user pool with TOTP MFA (validated live on the build of commit `dc8da49`, §15) | SAML federation into the same user pool, validated live with AWS IAM Identity Center on a second environment, on the builds of commits `4b082b8` and `dc8da49`. Microsoft Entra ID is implemented, is covered by unit and conformance tests and, by a decision of the blueprint's owner, is not validated live. Any other identity source is a new validation target |
| Portal read scope            | Scoped by tenant: the central roles read the fleet, every other role reads the tenants its groups hold | `agenticai/portalReadScope=fleet` lets every mapped role read the fleet, for an organization with one tenant or one that wants an open inventory. It changes no authority and is not validated live |
| Change that starts in the portal | A descriptor to download and, optionally, a pre-filled link that a person opens under their own identity; the change itself is the pull request and the cell's pipeline | A repository credential held by the portal is not built, by a decision of the blueprint's owner. Neither is the pipeline change that would make a merged change descriptor take effect by itself: the person who operates the pipeline applies it |

A choice that changes a trust boundary, ownership model, protocol, or failure behavior requires a documented decision, migration plan, and independent evidence. It is not supported merely because the replacement exposes a similar API.

---

## 12. Compliance

This blueprint provides implementation hooks and evidence surfaces; it does not provide certification or an authorization to operate.

- **AWS Well-Architected:** platform automation and runbooks support Operational Excellence; explicit identities, policies, encryption, and Guardrails support Security; cells and rollback support Reliability; evaluation and model choice support Performance Efficiency; allocation tags and budgets support Cost Optimization; managed services and right-sized model choice support Sustainability.
- **NIST SP 800-53 Rev. 5:** IAM, SCPs, Registry governance, encryption, logging, deployment controls, and evidence map principally to AC, AU, CM, IA, SC, SI, SR, and PT families. Customers build their own authoritative control matrix.
- **EU AI Act:** optional constructs support risk assessment, technical documentation, human oversight, evaluation, and retained governance artifacts. Customers determine risk classification, retention, legal basis, and whether immutable storage is appropriate.
- **Data protection:** customers classify prompts, responses, Memory events, tool payloads, and logs; configure retention; and avoid storing personal or regulated data without an approved design.

Generated compliance artifacts can use Markdown as an output format in customer-owned storage; that runtime output is separate from this repository's single-document source layout.

---

## 13. Multi-account scaling model

A common enterprise landing-zone shape is:

```text
AWS Organization
├── Security / Management
│   ├── Audit and security tooling
│   └── Log archive and CloudWatch OAM sink
├── Agent Platform
│   ├── Platform nonproduction
│   └── Platform production
└── Agent Workstreams
    ├── Product or domain A: nonproduction + production
    ├── Product or domain B: nonproduction + production
    ├── Product or domain C: nonproduction + production
    └── ...repeat from the same governed cell baseline
```

This is a logical model. Existing landing zones can map these roles differently if they preserve the trust, evidence, isolation, and ownership contracts.

### 13.1 Management foundation

- Owns organization policy, audit, security posture, and central observability.
- Applies preventive controls to Platform and Workstream organizational units.
- Receives cross-account telemetry without receiving workload mutation rights.
- Defines the allocation, retention, and exception policies used by every cell.
- Keeps Organizations and explicit-account OAM trust in separate policy statements.
- Optionally enables trusted access for AWS Agent Registry and registers the Platform account as its delegated administrator, so that the Agent Factory Portal's inventory also lists Runtimes and Gateways detected in accounts where nothing of the portal is deployed.
- Optionally attaches the tenant-tag guard (`AgenticAI-SCP-14-TenantTagGuard`) to exactly the accounts that several tenants share, and never to an organizational unit. The guard was validated attached once, for 37 minutes 6 seconds, to one shared account, from a stack of the validation that held its ten statements (§15). §15 says what that run showed and what is still not proven.
- Optionally deploys the billing tag reader stage for the portal's billed cost: a role that lists the cost allocation tags with their status, reads no amount and cannot activate a tag.

### 13.2 Platform environments

- Own Registry governance, Guardrails, Inference Gateways, tool aliases, golden paths, and pipelines.
- Separate nonproduction and production shared-service failure domains where required.
- Grant exact aliases to exact Workstream Gateway roles.
- Publish supported interface and template versions to teams.
- Cannot invoke serving Workstream Runtimes unless an explicit reviewed path is added.
- Optionally host the Agent Factory Portal. Its roles read cells through a reader role that each cell deploys, and none of them can invoke a Runtime.

### 13.3 Workstream fleet

- Each cell has a named product owner, technical owner, cost centre, data classification, on-call, and retirement date or lifecycle state.
- Cells consume Platform capabilities but own their deployment cadence and application outcome.
- A team receives no direct infrastructure mutation path; GitHub and the Workload pipeline are the control surface.
- A cell cannot mutate Registry governance, Platform aliases, or another cell's Runtime, Memory, tools, or data.
- OAM and common tags make cells fleet-operable without collapsing account isolation.
- A cell decides whether the Agent Factory Portal can read it (the fleet reader stage), which further reads it grants there (the account's security services, and what an agent's role can reach) and whether it can be contained from the portal (the containment stage). None of these is granted from the Platform side. With the further opt-ins, the cell's account also decides whether the portal's cost collector can read its billed cost (the cost reader stage) and whether the portal's two proposal functions can read the cell (the proposal checks grant on the fleet reader).

### 13.4 Onboarding factory

A scalable onboarding workflow should automate:

1. use-case intake, risk tier, owner, and data classification;
2. product/domain and environment-boundary selection;
3. account vending and baseline enrollment;
4. scoped bootstrap policy generation and validation;
5. repository creation from a supported golden path;
6. Registry subscriptions and descriptor approval;
7. Workload pipeline registration and permission handoff;
8. nonproduction evaluation, adversarial tests, and human approval;
9. dashboards, budgets, on-call metadata, and support registration;
10. periodic upgrade and eventual zero-residual retirement.

The first cell proves the process. Subsequent cells should require configuration and ownership decisions—not new platform architecture.

The Agent Factory Portal covers the decision and evidence parts of this workflow and none of the account or repository automation. Its onboarding intake serves step 1: it puts the tenant, the golden path, the owner group, the risk class and the data classification into a descriptor for a pull request, and with governed actions on the same answers start the agent's registration. The agent record of step 6 is approved by a person other than its submitter (tool record subscriptions stay with the Platform pipeline). After step 8 the agent appears in the inventory with its release evidence, and step 10 is supported by periodic review and retirement of the registration. Steps 2 to 5, 7 and 9 stay with account vending, the repository workflow and the pipelines. The portal holds no repository credential: it creates no repository and opens no pull request. With release approval switched on, the human approval of step 8 can be answered in the portal by a person who may decide it, with the evidence of the release beside it; the pipeline deploys.

---

## 14. Architecture decision record

The load-bearing decisions are consolidated here so this README remains the single Markdown source of truth:

1. **The Agent Factory is an enterprise platform product.** Golden paths, service ownership, compatibility, upgrades, and support are architecture, not optional process.
2. **The workstream cell is the unit of organizational scale and blast-radius isolation.** Do not scale by granting more teams access to one shared mutable workload account.
3. **AWS CDK and CloudFormation are the infrastructure implementation.** Review synthesized artifacts and effective policies, not only source intent.
4. **A governed LLM Gateway capability is required; one gateway product is not.** The reference uses AgentCore Gateway inference targets and `LiteLLMModel`; LiteLLM or another suitable gateway can implement the same contract after independent validation.
5. **Inference and tools remain separate capability and policy boundaries.** The reference uses AgentCore Identity and Cognito M2M/CUSTOM_JWT for inference and AWS_IAM/SigV4 for tools; alternatives must preserve equivalent separation and identity context.
6. **Platform governs; Workstream executes.** Platform owns shared controls, approved implementation profiles, and interfaces; teams own application runtime state and outcomes.
7. **A governed catalog is the tool source of truth.** The reference uses AWS Agent Registry; any replacement must preserve approved state, ownership, immutable descriptor identity, lifecycle, and admission enforcement.
8. **Workstream mutation is pipeline only.** There is no fast-track direct deployment path.
9. **Permissions are handed off and retired in dependency order.** Stable roles precede grants; grants disappear before role deletion.
10. **Memory namespaces are static at synth except for runtime actor scope.** Dynamic tenant or agent namespace substitution is not permitted.
11. **Rate limiting is not authorization.** It is approximate, fail-open shaping with fail-closed compensating controls.
12. **Every behavior claim is evidence bounded.** Region, revision, identity, positive twin, denial, rollback, observability, and teardown belong to the claim.
13. **Transaction Search is opt-in.** It is account-wide and billable. CloudWatch Omni and AgentCore Evaluations both require it in every account whose traces they read; adopting either turns the opt-in on for those accounts, never for the fleet by default.
14. **The Lambda Cedar wrapper remains a rollback control.** Native PolicyEngine adoption does not silently delete it.
15. **CloudWatch Omni is adopted as a hub, hosted in the Audit/Observability account, fed by one organization centralization rule.** Omni does not read OAM links. The Audit account acts as CloudWatch delegated administrator and owns the rule, the space, its grants and keys; only the organization domain is created from the management account. OAM links remain for the console GenAI Observability view. Per-cell spaces are the documented fallback only for a cell whose data classification forbids central custody of prompt and response content after capture-time redaction.
16. **Judge-model inference for custom evaluators is off by default.** Custom model-as-judge evaluators invoke Bedrock directly from an execution role and bypass the Inference Gateway (D-01). The shipped default runs built-in, third-party and code-based evaluators only. A customer may enable judge inference per hub or cell as governance-plane traffic, restricted to exact allow-listed, same-Region models, attributed to the platform cost centre, and proven by an adversarial denial test.
17. **Two production-evaluation options share one catalog and one result contract.** Option A (CloudWatch Omni online evaluations in the hub space) and option B (AgentCore online evaluation configurations deployed in the cell) are both supported; neither replaces the pre-promotion deployed-runtime gate, which stays the promotion decision.
18. **Span content is a per-version decision.** Prompt and response content enters telemetry only where the cell's data classification allows it for the version under evaluation (`AWS_GENAI_CONTENT_EXTRACTION_OPT_OUT`); declared PII attributes are redacted in-process before export (`AWS_REDACT_SPAN_ATTRIBUTES`). Redaction is irreversible and redacted traces score blank. Data scopes on grants filter rows, not fields, and do not filter DevOps Agent investigation content.
19. **A Region without CloudWatch Omni fails closed.** Paris (eu-west-3), Milan, Spain and Zurich cannot host a space. A cell there may centralize into another Region's hub only after an explicit, recorded residency and data-transfer decision; the pipeline refuses it otherwise.
20. **The Agent Factory Portal is read-only by default, and every governed action is an opt-in.** The portal is itself opt-in, and nothing else in the blueprint depends on it. It is a system of record and decision, not an administration console: it shows state and evidence, and with the opt-ins it records decisions about agents (registration, approval, review, retirement). It deploys nothing. Where a change starts in the portal, the result is a descriptor and, optionally, a pre-filled link that a person opens under their own identity; the change itself remains a pull request and the cell's pipeline (ADR-8), and the portal holds no repository credential. Each kind of decision runs in its own function under its own role, so no decision can be taken with the read role, and the role that creates a record cannot approve it. An agent record is decided by a person other than its submitter, in a Registry of its own that operators deploy; automatic approval stays with tool records (ADR-7). Every decision is appended to an audit trail that no function can change or delete. Telemetry stays in CloudWatch Omni (ADR-15); the portal links to it.
21. **Incident containment is the one change the portal makes in a Workstream cell, and the cell grants it.** Central visibility is not central write access. A cell opts in by deploying roles of its own, each of which trusts exactly one Platform role with an external id. The write is one deny statement on a Runtime's resource policy, followed by stopping its sessions; a release removes exactly that statement. Nothing is deleted or redeployed, and the agent's Gateway, Memory and identities are not touched. The person who contained an agent cannot release it. The background sweeper that stops the remaining sessions runs under a role of its own that cannot write a resource policy. Any further portal write into a cell reopens this decision.
22. **The portal API is reached only through the web distribution, and a caller key lets the edge limit each person.** The API is a second origin of the distribution, so the allow list and the web ACL stand in front of every request, and the API's own endpoint answers nobody who does not carry the origin secret that the distribution adds. A gateway authorizer runs before a request can use a route budget or reach a function: it checks the origin secret on every route, the token on every route but health, and the caller key on every route but health and the profile read, which is the route that hands the key out. Every function verifies the token again. The caller key is a keyed hash of a person's subject id, handed to that person by the profile read and by nothing else; it exists so that the web ACL, which runs before any portal code, can count requests per person. It is a counting key and never an identity: no function decides anything on it. The stack keeps the origin secret as four generations (three after a first deployment), makes caller keys with the generation after the one the distribution sends, and rotates by exactly one generation in one deployment. Rate limiting is still not authorization (ADR-11): what protects a decision is the token and the role.
23. **Portal reads are scoped by tenant by default.** Central visibility is for the central personas: `platform`, `security`, `sre` and `finops` read the fleet, and every other role reads the tenants its groups hold in the tenant map. An item of another tenant answers exactly as an id that does not exist. Reading wide gives no authority: every action stays bound to the role and to the tenants a caller's groups hold. `agenticai/portalReadScope=fleet` opts out, for an organization with one tenant or one that wants an open inventory, and a read-only auditors' group can be given the fleet without any authority. In an account that several tenants share, the `tenant-id` tag of a Runtime or Tool Gateway decides whose it is, so the tag is an authority there, and the opt-in tenant-tag guard (SCP-14) exists to protect it; the guard was validated attached as a service control policy once, to one shared account (§15).
24. **Billed cost reaches the portal only from a stored snapshot.** Every request to AWS Cost Explorer is billed, so no request to the portal causes one. A collector function that a schedule starts, and that no route reaches, asks AWS Cost Explorer and AWS Budgets and stores a snapshot, and the portal's pages read the snapshot. The collector holds no billing action of its own: it assumes a read-only cost reader role that each account deploys for itself and, optionally, a role in the management account that lists the cost allocation tags with their status and no amount. Neither role can change a budget or activate a tag, and the read function holds no billing action. A figure that is not known is said to be not known and is never shown as zero. The fleet's cost is the cost of whole accounts, so it is shown to the `finops` and `platform` roles only.
25. **Release approval is a governed decision that the portal hands to the pipeline.** A Workload pipeline stops before production at a manual approval. With the opt-in, a person who holds the tenant and the `approver`, `security` or `platform` role answers that approval in the portal, with the evidence of the release beside it. The answer is for the execution that was reviewed, an approval needs the evaluation gate of that execution to have succeeded or, in a pipeline without one, the person's statement that the evidence was reviewed, and whoever proposed a change that was approved for the Workstream in the last 30 days cannot approve its release. A pipeline with the managed runtime canary takes its production approval only from the approver it names, with the release receipt as the approval's summary, so the portal refuses an approval of such a pipeline, and of one whose declaration it could not read, and takes a rejection. At another manual approval the pipeline is paused: the portal says where and decides nothing there. A function with a role of its own sends the answer to the pipeline once and records who took the decision and why; that role reads the state, the declaration and the action executions of the pipelines the cells name, can answer their production approval and no other approval, and cannot start, stop, retry or change a pipeline. Release approval deploys nothing and adds no write into a cell (ADR-21): the pipeline runs in the Platform account and stays the only path that deploys to a cell (ADR-8). A rejection takes nothing back, and an approval answered in the AWS CodePipeline console is not in the portal's audit trail.
26. **A change that is proposed in the portal leaves it as a descriptor, and the portal holds no repository credential.** With change proposals, one person proposes a change to the policy mode of a Workstream's Tool Gateways or to the tools it subscribes to, and a second person approves or rejects it; no role bypasses that. An approval yields a change descriptor, a JSON document that carries a hash of itself, and nothing else: the portal opens no pull request, calls no repository and changes nothing that is deployed. A person downloads the descriptor, or opens a pre-filled link to the repository host under their own identity, and the change takes effect through the pull request and the cell's pipeline (ADR-8). By a decision of the blueprint's owner, the pipeline change that would make a merged descriptor take effect by itself is not built: today the Workload pipeline takes both values from the context its stack was deployed with, so the person who operates the pipeline applies a merged descriptor. The function that records a proposal and the function that records its decision run under separate roles, and each writes a partition of the audit trail that the other cannot write.

Reopen a decision when a proposed change alters a trust boundary, ownership model, shared-service failure domain, provider, Region, or compensating control.

---

## 15. Known limitations and support envelope

### Live-validated reference envelope

The complete **AWS reference implementation shipped by this repository** is validated in `eu-west-1` (Ireland):

- Platform and Workload pipelines through production.
- AWS Agent Registry record resolution and governance.
- Generated agents using `LiteLLMModel` and `MCPClient`.
- AgentCore Identity, Runtime, Memory, Inference Gateway, and Tool Gateway.
- Benign and adversarial Guardrail calls with exact admitted and blocked outcomes.
- Exact HTTP 429 behavior for an unallocated model.
- Direct cross-account Runtime denial.
- Runtime update cancellation, rollback, and re-run while sampled sessions remained available.
- Evaluation gates for regression, quality, tool success, refusal, latency, and cost.
- Management queries across linked Platform and Workstream logs and metrics.
- Gateway application-log and OTEL span correlation after regional propagation.
- Dependency-ordered teardown and direct zero-residual inventories across all three account roles.

### Agent Factory Portal envelope (opt-in)

The portal stages have an envelope of their own, and it is narrower than the one above. It is bounded by three evidence records, and nothing outside them is claimed: [the read-only milestone](docs/evidence/agent-factory-portal-read-only-milestone.md) (recorded 2026-11-27), [inventory and containment](docs/evidence/agent-factory-portal-inventory-and-containment.md) (2026-11-27 and 2026-11-28) and [the open items](docs/evidence/agent-factory-portal-open-items.md) (2026-11-29 to 2026-12-05).

What bounds every line below:

- **The build that was validated.** The build this branch publishes is the one made from commit `b54004e` of this repository. Its validation has three parts, on three builds. The final gate ran on the build of commit `dc8da49`: both application bundles were built from a clean checkout of that commit, and the deployed portal was updated to it. The build of `a946825` adds three things to that build: the corrected statements of the tenant-tag guard, the rule of the portal API that a Runtime or Tool Gateway whose tags hold the tenant key in more than one spelling names no tenant, and the reworded note of the fleet page on shared accounts. It was deployed over the build of `dc8da49` on 2026-12-01, from a clean checkout and through the scoped execution role. The regression was repeated on it, and the tenant-tag guard was attached once with it deployed: the sixth to the tenth line of the list below. The build of `b54004e` adds to it what the branch gained until 2026-12-05: the removal of twelve results of a code analysis, the report of a pause at a step the portal does not decide, the refusal of an approval that a pipeline takes only with a release receipt, the fixes of a review of release approval, and further attempts of a status change that the registry answers with a conflict. It was deployed on 2026-12-05, from a clean checkout and through the scoped execution role, and the gate was run on it: the first five lines of the list below have its counts. A run that was made on an earlier build and was not repeated on `b54004e` stands for `b54004e` only as far as the code that run exercises did not change between the two commits. The paragraph that opens the list says which runs were repeated, and what changed. Every line of the list names the commit whose build its run was made on, or says that its record names none. A deployment made from a later commit is the validated build only as far as the sources of the portal are unchanged since: the guide gives the command that lists what changed ([Support envelope](docs/AGENT_FACTORY_PORTAL.md#support-envelope)).
- **One nonproduction environment.** `eu-west-1`, with the edge stage in `us-east-1`: one organization management account, one Platform account that also hosts a cell, and one Workstream cell account. No production deployment is on record.
- **Deployed by operators, not by a pipeline.** Operators deployed the stages one at a time: the portal stage and the stages of the cell account through CloudFormation execution roles that hold only the rendered `portal`, `portal-extension` and `portal-cell` documents, and the two Registry stages with operator credentials. The billing tag reader stage of the management account was created through an execution role that holds only the rendered `portal-billing` document. That stage and the cost reader stage of the cell account were created with the build of commit `b4ae4c5` and kept for the final run: their sources are the same in `dc8da49`, in `a946825` and in `b54004e`. Neither the Platform pipeline nor the Workload pipeline deployed a portal stage.
- **Amazon Cognito sign-in.** A user pool with local users and TOTP. Workforce sign-in over SAML was validated with AWS IAM Identity Center on a second environment, which was created for each run and removed afterwards: once on the build of commit `4b082b8` and once on the build of commit `dc8da49`. It was not repeated on `a946825` or on `b54004e`. The list below has its line and its record. Microsoft Entra ID sign-in stays on unit and conformance tests, by a decision of the blueprint's owner, and is not validated live.
- **Switched on by the owner for the validation.** The security services that the posture views read were enabled in the Workstream cell account, and the five cost allocation tags were activated in the payer account, by the owner of the validation accounts for this validation, on 2026-11-29. The portal enables no security service and activates no tag.
- **No rollback on record.** The records hold the upgrade of a deployed portal in place and a second environment created from nothing. They hold no rollback and re-run.

**Validated live.** Each line ends with the record and the passage of it that the line rests on. The records pair every refusal with a positive twin. Each line names the commit whose build its run was made on, or says that its record names none. The lines are in five groups. The first five are of the build of commit `b54004e`, which is the build this branch publishes: the gate of 2026-12-05. It repeated the live modules and the browser flows of the final gate and the check of the alarm wiring, and it ran release approval against a fixture pipeline that pauses before its stage `Prod` and that, in a second run, declares that it takes its production approval only with a release receipt. The same gate was first run that day on the build of commit `061831e`, which is one commit earlier. There the registry answered one approval of a record with a conflict, three checks of the six modules failed on it, and the check of the alarm wiring was not run. From commit `b54004e` on such a status change is sent again, within bounds, and the gate was run again on the build of that commit, where the six modules passed. No status change of that gate met a conflict, so the further attempts themselves have not run against the registry: see "Outside the current envelope". The next five are of the build of commit `a946825`, which this branch published from 2026-12-01 to 2026-12-05: the regression that was repeated on it, the check of the alarm wiring, the tenant-tag guard attached as a service control policy, and what that run measured about sessions, tags and AWS CloudTrail. The gate of 2026-12-05 repeated the first three of those five, and not the attachment of the guard. The next thirteen are of the build of commit `dc8da49`, on which the final gate ran. The regression and the gate of 2026-12-05 each repeated the live modules and the browser flows behind the second to the eleventh of those thirteen: the counts of `b54004e` are in the first four lines, and those of `a946825` in the sixth and the seventh. Neither repeated the last two, workforce sign-in over SAML and the second environment. The record of the regression holds no figure of the flood and none of the checks after the update; after the update to `b54004e` the site and the liveness route were asked, and both answered. The next four are of the build of commit `4b082b8` and were repeated on none of `dc8da49`, `a946825` and `b54004e`. Between `4b082b8` and `dc8da49` the sweeper, the sweep rules, the containment flow and its rules, the sweep queue code, the cell roles, the gateway authorizer module, the token verification, the origin secret construct and the edge web ACL construct did not change, and the entry points of the sweeper and of the authorizer changed only in how they set the log level. Between `dc8da49` and `a946825` these sources changed, and no other: in the `organizations` package, the module that renders the tenant-tag guard, its statements file, one export added to each of the two index files and the note that synthesis prints about the guard; in the portal API, the modules that take a tenant from the tags of a Runtime or of a Tool Gateway and the reader of the guard, with their contract files; in the web application, the card of the fleet page on shared accounts. The sweeper, the sweep rules, the sweep queue code, the cell roles, the gateway authorizer module, the token verification, the user pool and its app clients, the alarms, the origin secret construct, the edge web ACL construct and the sign-in of the web application did not change. Of what changed, the runs that were not repeated went through two things: the read path of the API, and the containment flow with its rules. Each changed in how it takes the tenant of a Runtime or of a Tool Gateway from its tags, which the flow does only in an account that several tenants share, and the flow also changed in the sentence of one refusal. Both ran again on `a946825`: in the six modules, the edge module, the feature modules and the containment flow of the browser. Between `a946825` and `b54004e` these sources changed, and no other: in the portal API, release approval in its read and in its function, the four modules through which the approver function changes the status of a registry record, the gateway authorizer module in what its log lines call a generation of the origin secret and in the names of two constants, and how the version of a record is read; in the web application, the release approval panel and its view, the types of the API client, two paragraphs of the page's own documentation, comments, and one development dependency in the lock file; in the portal's constructs, one more read of the pipelines the cells name for the read role and for the release approver's role, and how the web construct reads the onboarding configuration; in the `organizations` package, the header comment of the module that renders the tenant-tag guard; in `pipelines/bootstrap`, two identifiers of the renderer of the execution documents, which renders the same documents as before; and, under the two account applications, three stacks of a Workstream and one statement of the identity provider framework, none of which is a stage of the portal. The sweeper, the sweep rules, the sweep queue code, the containment flow and its rules, the cell roles, the token verification, the sign-in of the web application, the origin secret construct, the edge web ACL construct, the statements of the tenant-tag guard and the portal's reader of the guard did not change. By the events of the stack, the two updates of 2026-12-05 changed its ten functions, two policies and the published web bundle, and nothing else of it. Of what changed, the runs that were not repeated went through three things: the read path of the API, the gateway authorizer module and, in the two governed-action modules of the second environment, the functions that register a record and that change its status. All three answered the gate on `b54004e`. A contain with thousands of sessions, a contain whose sweep fails, a rotation of the origin secret, a flood at 50 requests a second, workforce sign-in over SAML, a stack created from nothing and an attached tenant-tag guard were not repeated on `b54004e`. The last three are of earlier builds: the upgrade from an earlier portal, and two lines of the release before, whose records name no commit.

- **The gate of 2026-12-05.** On the build of commit `b54004e`, on 2026-12-05: the deployed portal was updated to it from a clean checkout, through the scoped execution role, and the live modules of the final gate were run again. The edge module passed 10 of 10 with its flood checks, the five feature modules passed 22 checks and 3 were skipped, the cost module passed 8 of 8 with one run of the cost collector, the change proposals module passed 8 checks and 1 was skipped, and the six modules of the earlier milestones passed 88 checks and 2 were skipped. Record: [open items](docs/evidence/agent-factory-portal-open-items.md), "The update to the build of `b54004e` completed"; [open items](docs/evidence/agent-factory-portal-open-items.md), "On the build of `b54004e` the six modules passed 88 checks, and 2 were skipped"; [open items](docs/evidence/agent-factory-portal-open-items.md), "The five feature modules passed 22 checks on the build of `b54004e`, and 3 were skipped".
- **Request flooding, in the gate of 2026-12-05.** On the build of commit `b54004e`, in the edge module: one person who sent 10 reads a second for 120 seconds was first limited by the web ACL after 44.5 seconds, with 445 requests served and 755 answered 429, and a second person beside them was served 120 of 120. Of 400 requests under a caller key that nobody was handed, all 400 were refused 403 at the gateway, and a reader beside them was served 75 of 75. Of 600 requests at the API's own endpoint, each was refused 403 at the gateway, and 21 of 21 requests through the distribution were served meanwhile. Record: [open items](docs/evidence/agent-factory-portal-open-items.md), "On the build of `b54004e` the first 429 came after 44.5 seconds"; [open items](docs/evidence/agent-factory-portal-open-items.md), "all 400 were refused 403 at the gateway on `b54004e`".
- **Release approval at a pause, and with the mark of a release receipt.** On the build of commit `b54004e`, against a fixture pipeline that deploys nothing and holds no canary, in two runs. With one more manual approval in a stage before `Prod`, which stands for a step the portal does not decide, the release approval module passed 12 checks and 1 was skipped: the pause was reported with its stage and its action to every person who reads the agent, nothing was offered for the step, an approval and a rejection were each refused while the pipeline was paused, and once the step was answered in the pipeline the portal showed the production approval as waiting. With the mark by which the portal tells a pipeline that takes its production approval only with a release receipt, the module passed 10 checks and 3 were skipped: no approval was offered, an approval was refused to each of the three people who may decide and still waited afterwards, a rejection was taken, and the marker action did not run. These runs reach a fixture, one pause at one step and a marker action: they show no Workload pipeline of the blueprint and no canary. Record: [open items](docs/evidence/agent-factory-portal-open-items.md), "With the pause the release approval module passed 12 checks on the build of `b54004e`, and 1 was skipped"; [open items](docs/evidence/agent-factory-portal-open-items.md), "With the receipt marker the release approval module passed 10 checks on the build of `b54004e`, and 3 were skipped"; [open items](docs/evidence/agent-factory-portal-open-items.md), "An approval is refused to each of the three, 403 with the sentence of `REL-05-N`, and is on record as refused".
- **Browser, in the gate of 2026-12-05.** On the build of commit `b54004e`, a real browser against the deployed site: the lifecycle flow 19 of 19, the containment flow 25 of 25, the scope notice, the profile gate, the download sentences and the state card 100 of 100, and looks at the earlier screens (35 of 35), at the posture, data-access, policy and developer screens (24 of 24) and at the cost, release approval and proposals screens (15 of 15). The containment flow and the flow of 100 checks went wrong in the gate, on a host that was overloaded while they ran, and passed with these counts when they were run again the same day, on the same build and with the same scripts. Record: [open items](docs/evidence/agent-factory-portal-open-items.md), "In a browser on the build of `b54004e`, each of the six flows of the final gate passed with the count it had on the final build".
- **The alarm wiring, last in the gate of 2026-12-05.** On the build of commit `b54004e`, once the sweep queue and its dead-letter queue were empty: set to ALARM by hand, each of the two sweep alarms executed its action on the topic, the notification was in the inbox queue within a second, and each alarm returned to OK by itself. The dead-letter path and the backlog alarm by a real breach were not repeated: their line is below, on the build of commit `4b082b8`. Record: [open items](docs/evidence/agent-factory-portal-open-items.md), "Set to ALARM by hand on the build of `b54004e`, each alarm executed its action on the topic".
- **The regression of 2026-12-01.** On the build of commit `a946825`, on 2026-12-01: the deployed portal was updated to it from a clean checkout, through the scoped execution role, and these live modules were run again. The edge module passed 10 of 10 with its flood checks, the five feature modules passed 22 checks and 3 were skipped, the cost module passed 8 of 8 with one run of the cost collector, the release approval module passed 11 of 11, the change proposals module passed 8 checks and 1 was skipped, and the six modules of the earlier milestones passed 88 checks and 2 were skipped. Record: [open items](docs/evidence/agent-factory-portal-open-items.md), "The update to the build of `a946825` completed"; [open items](docs/evidence/agent-factory-portal-open-items.md), "On the build of `a946825` the six modules passed 88 checks, and 2 were skipped"; [open items](docs/evidence/agent-factory-portal-open-items.md), "The five feature modules passed 22 checks on the build of `a946825`, and 3 were skipped".
- **Browser, in the regression.** On the build of commit `a946825`, a real browser against the deployed site: the lifecycle flow 19 of 19, the containment flow 25 of 25, the scope notice, the profile gate, the download sentences and the state card 100 of 100, and looks at the earlier screens (35 of 35), at the posture, data-access, policy and developer screens (24 of 24) and at the cost, release approval and proposals screens (15 of 15). Record: [open items](docs/evidence/agent-factory-portal-open-items.md), "In a browser on the build of `a946825`, the six flows of the final gate passed again".
- **The alarm wiring, after the regression.** On the build of commit `a946825`, after the regression: set to ALARM by hand, each of the two sweep alarms executed its action on the topic, the notification was in the inbox queue within a second, and each alarm returned to OK by itself. The dead-letter path and the backlog alarm by a real breach were not repeated: their line is below, on the build of commit `4b082b8`. Record: [open items](docs/evidence/agent-factory-portal-open-items.md), "Set to ALARM by hand on the build of `a946825`, each alarm executed its action on the topic".
- **The tenant-tag guard, attached as a service control policy.** With the ten statements of commit `a946825` as the policy and the portal of the build of that commit, on 2026-12-01: the guard was attached once, for 37 minutes 6 seconds, to one shared account in `eu-west-1`, from a stack in the management account that held that one policy. Inside the policy the matrix answered as the statements say: 175 steps, none differing, with 203 of the 205 cases of the cases file of the conformance suite sent. Each of the 93 refusals named the service control policy, all 255 other spellings of the tag key were refused, and 767 untag requests by another tenant after a create or an assignment were refused, with the tag never removed. The tenant a resource was just assigned to sent 202 untag requests for its own tag: 83 were refused while authorization did not yet see the tag, and 119 passed once it did. Under an execution role without a tenant tag, AWS CloudFormation created, updated and deleted stacks that carry the tag, and a twin stack with the key in another spelling was refused. A caller from an account that the policy does not bind, with a session tag, acted as the tenant the tag names, which is the limit the guide states. The portal reported the account as verified at its read 14 minutes 14 seconds after the attachment and as not found at its read 30 seconds after the detachment, and its shared accounts module passed 4 of 4 with each expectation. Record: [open items](docs/evidence/agent-factory-portal-open-items.md), "The guard was attached as a service control policy, once, for 37 minutes 6 seconds"; [open items](docs/evidence/agent-factory-portal-open-items.md), "203 of the 205 cases were sent inside the policy"; [open items](docs/evidence/agent-factory-portal-open-items.md), "The portal reported the shared account as verified at its read 14 minutes 14 seconds after the attachment".
- **What to know before the guard is attached or detached.** Measured in the same run, with the ten statements of commit `a946825` attached as a service control policy. A session that is already in use keeps its earlier answer from Amazon Bedrock AgentCore for 300 seconds from its first request, after the attachment and after the detachment alike, while a new session and AWS IAM had the new answer within seconds. A tag request was decided on the earlier tags up to 292.6 seconds after a change of the tenant tag, where the fourth measurement of the statements as an identity policy had seen 244.5 seconds: five minutes is the time to leave after a tag change. AWS CloudTrail records a request to Amazon Bedrock AgentCore that the policy refused as `AccessDenied` with no message, so a watch for refusals by the guard cannot go by the policy's name. Record: [open items](docs/evidence/agent-factory-portal-open-items.md), "A session that is already in use keeps its earlier answer from Amazon Bedrock AgentCore for 300 seconds from its first request"; [open items](docs/evidence/agent-factory-portal-open-items.md), "A tag request was decided on the earlier tags up to 292.6 seconds after a change of the tenant tag".
- **The update to the build of the final gate.** On the build of commit `dc8da49`: the deployed portal was updated to it through the scoped execution role on the first attempt, with billed cost, release approval and change proposals switched on. Afterwards the site answered, the address of a page whose last part holds dots was answered with the web application, and the sweeper's event source mapping was `Enabled`. Record: [open items](docs/evidence/agent-factory-portal-open-items.md), "The update to the final build completed on the first attempt".
- **The earlier milestones, again.** On the build of commit `dc8da49`: the six live modules of the read-only portal, governed registration and approval, the inventory, reads scoped by tenant, life after approval and containment passed again, through the distribution and with the caller key: 88 passed and 2 opt-in checks were skipped. Among their checks: every data route answers a signed-in persona and refuses a missing or forged token and a user in no persona group; the read API has `GET` routes only; a Platform principal that the fleet reader role of a cell does not trust cannot assume that role, even with the correct external id; registrar and approver are separate, and a submitter cannot approve their own record even with the `platform` role; and a registration is reviewed, retired and described in one evidence document. Record: [open items](docs/evidence/agent-factory-portal-open-items.md), "On the final build the six modules passed 88 checks again, and the same 2 opt-in checks were skipped"; [read-only milestone](docs/evidence/agent-factory-portal-read-only-milestone.md), "Another principal of the Platform account, with the correct external id, is denied"; [read-only milestone](docs/evidence/agent-factory-portal-read-only-milestone.md), "the submitter cannot approve their own record, even with the platform role"; [inventory and containment](docs/evidence/agent-factory-portal-inventory-and-containment.md), "An approver retires a registration".
- **Reads scoped by tenant.** On the build of commit `dc8da49`, in the read-scope module of those six, and first on the build of commit `2dff939`: a scoped person lists only the agents of the tenants held; an agent or a registration of another tenant, and a Tool Gateway of another tenant that none of the person's agents links to, answer as an id that does not exist; the exports hold exactly what the person lists. Record: [open items](docs/evidence/agent-factory-portal-open-items.md), "Reads are scoped by tenant by default"; [open items](docs/evidence/agent-factory-portal-open-items.md), "An agent of another tenant is not found on the agent route and on the eight routes under it".
- **Incident containment.** On the build of commit `dc8da49`, in the containment module of those six and in a browser, where the containment flow passed 25 of 25: on a validation Runtime, invocation refused for new and running sessions, sessions stopped, release by a second person only, a statement that was in the resource policy before left identical, and background sweeps. The background sweeper runs under a role of its own, and the role it assumes in a cell holds no policy write. Record: [open items](docs/evidence/agent-factory-portal-open-items.md), "The sweeper has a role of its own, the role it assumes in a cell holds no policy write".
- **Request path.** On the build of commit `dc8da49`, in the edge module, which passed 9 of its 10 checks: the profile read hands a person a caller key; every other route refuses a missing, foreign, guessed or altered key at the gateway; a person in no persona group is handed no key and reaches no function but the profile read; the API's own endpoint answers nobody who does not come through the distribution. The tenth check, a burst at the API's own endpoint, asked for more than the portal promises and was corrected afterwards: its figures are in the next line. Record: [open items](docs/evidence/agent-factory-portal-open-items.md), "The API's own endpoint answers nobody who does not come through the distribution".
- **Request flooding.** On the build of commit `dc8da49`: one person who sent 10 reads a second for 120 seconds was first limited by the web ACL after 43.5 seconds, with 435 requests served and 765 answered 429, and a second person beside them was served 120 of 120. Of 400 requests under a caller key that nobody was handed, 393 were refused 403 at the gateway and 7 were answered 429 by the web ACL, and a reader beside them was served 75 of 75. Of 600 requests in six seconds at the API's own endpoint, each with another origin header, 459 were refused 403 and 141 were answered 503 by the gateway: none was served, and 21 of 21 requests through the distribution were served meanwhile. Record: [open items](docs/evidence/agent-factory-portal-open-items.md), "On the final build the web ACL's first 429 came after 43.5 seconds"; [open items](docs/evidence/agent-factory-portal-open-items.md), "393 were refused 403 at the gateway and 7 were answered 429 by the web ACL"; [open items](docs/evidence/agent-factory-portal-open-items.md), "459 were refused 403 and 141 were answered 503 by the gateway, and none was served".
- **Security posture, data access, policy views, developer views and shared accounts.** On the build of commit `dc8da49`, in the five feature modules: 22 passed and 3 were skipped. Security posture in a cell account whose security services were on, with a cell that did not grant the reads as the twin; data access; effective access per tool; the golden-path catalog and "my agents"; and the report on a shared account without the tenant-tag guard, which the portal reported as not found. Record: [open items](docs/evidence/agent-factory-portal-open-items.md), "The five feature modules passed 22 checks on the final build, and 3 were skipped"; [open items](docs/evidence/agent-factory-portal-open-items.md), "An agent of the cell that granted the posture reads is told what each service holds".
- **Billed cost.** On the build of commit `dc8da49`, with one run of the cost collector: the cost module passed 8 of 8. The month to date and the previous month of an account equal what AWS Cost Explorer answers when it is asked directly; the five cost allocation tags are reported active from the reader of the payer account; with no cost carrying a tag value yet, the whole cost reads as unallocated; a budget that does not exist is reported as not found; an account without a cost reader is named; the cost of the fleet is refused to every role but `finops` and `platform`; and reading cost collects nothing. Record: [open items](docs/evidence/agent-factory-portal-open-items.md), "The cost module passed 8 of 8 on the final build"; [open items](docs/evidence/agent-factory-portal-open-items.md), "The totals of the cell account equal what AWS Cost Explorer answers when it is asked directly".
- **Release approval.** On the build of commit `dc8da49`, against a fixture pipeline that deploys nothing: the release approval module passed 11 of 11. The approval that waits is shown with its evidence, with the time it began to wait and without its token; a person of another tenant who may decide elsewhere is answered as if there were no such agent; the proposer of an approved change cannot approve the release; an approver approves, and the approval action of the pipeline shows the summary of the portal under the role of the release approver; a decision cannot be taken twice; a rejection fails the execution; and no answer and no log line held an approval token. Record: [open items](docs/evidence/agent-factory-portal-open-items.md), "The release approval module passed 11 of 11 on the final build, with none skipped"; [open items](docs/evidence/agent-factory-portal-open-items.md), "An approver approved, and the pipeline's approval action showed the portal's summary within a second".
- **Change proposals.** On the build of commit `dc8da49`, for the addition of a tool to a Workstream: the change proposals module passed 8 checks and 1 was skipped. The proposer cannot decide their own proposal and a second person approves it; the descriptor every reader downloads is byte for byte the same file, 2,509 bytes, and is refused to a person who does not read the tenant; a row of the list holds no descriptor and no check; and a decider of another tenant is answered 404 on read and on decide. Record: [open items](docs/evidence/agent-factory-portal-open-items.md), "The change proposals module passed 8 checks on the final build, and 1 was skipped"; [open items](docs/evidence/agent-factory-portal-open-items.md), "The file every reader downloads is byte for byte the same, 2,509 bytes".
- **Browser.** On the build of commit `dc8da49`, a real browser against the deployed site, signed in as users of the run: the lifecycle flow 19 of 19, the containment flow 25 of 25, the scope notice, the profile gate, the download sentences and the state card 100 of 100, and looks at the earlier screens (35 of 35), at the posture, data-access, policy and developer screens (24 of 24) and at the cost, release approval and proposals screens (15 of 15). Record: [open items](docs/evidence/agent-factory-portal-open-items.md), "A look at the cost, release approval and proposals screens".
- **Workforce sign-in over SAML.** On the build of commit `dc8da49`, and before it on the build of commit `4b082b8`, each time through AWS IAM Identity Center on a second environment that was created for the run and removed afterwards: roles and tenants follow the group ids, a person whose groups map to no role is answered 403, nobody can write their own groups, and the switch replaces the app client and leaves the user pool. On `dc8da49` the committed federated module passed 7 checks in SAML mode and 3 were skipped, the profile of a person in two groups lists exactly the two group ids, and the web application words the sign-in for the organization. Record: [open items](docs/evidence/agent-factory-portal-open-items.md), "The committed federated module passed 7 checks in SAML mode on the final build, and 3 were skipped"; [open items](docs/evidence/agent-factory-portal-open-items.md), "The switch to SAML replaced the app client and left the user pool".
- **A second environment: create, test and delete.** On the build of commit `dc8da49`: a second environment was created from nothing through the scoped execution role on the first attempt, the two governed-action modules, for registration and approval and for life after approval, passed 15 of 15 against it, and it was torn down with nothing left. Record: [open items](docs/evidence/agent-factory-portal-open-items.md), "The second environment was created from nothing with the final build on the first attempt"; [open items](docs/evidence/agent-factory-portal-open-items.md), "the two governed-action modules passed 15 of 15 against it".
- **The dead-letter path of the sweep queue, and both sweep alarms.** On the build of commit `4b082b8`, not repeated on `dc8da49`: the operations module passed 4 of 4 in 1 h 59 min. A sweep whose two deliveries failed was set aside in the dead-letter queue 1,970 s after its contain, and the notification of its alarm arrived on the topic 2,091 s after the contain. With the event source mapping of the sweeper switched off for about 70 minutes, the oldest waiting sweep reached the threshold of 3,600 s, and the notification of the backlog alarm arrived 3,922 s after the contain. Both alarms were OK at the end. On `dc8da49` the wiring alone was checked again: set to ALARM by hand, each alarm notified the topic and returned to OK by itself. Record: [open items](docs/evidence/agent-factory-portal-open-items.md), "The operations module passed 4 of 4 in 1 h 59 min"; [open items](docs/evidence/agent-factory-portal-open-items.md), "The message was set aside to the dead-letter queue 1,970 s after the contain"; [open items](docs/evidence/agent-factory-portal-open-items.md), "Set to ALARM by hand on the final build, each alarm executed its action on the topic".
- **A Runtime with 2,200 live sessions.** On the build of commit `4b082b8`, not repeated on `dc8da49`: a Runtime with 2,200 live sessions was contained through the portal. The request found 1,000 sessions, which is its limit, stopped 528 of them within its time and answered that it had been cut. The first background sweep found 2,201 sessions, stopped the 1,673 that still ran and left none running, in about 112 s, and the two sweeps after it found none running. The usage figure that the service reports for the Runtime fell back within about two and a half minutes of the contain. The last check of the module failed on a defect of the check: it judged a stopped session by the boot id it answered with afterwards, and the validation agent answered with two boot ids across 2,200 sessions, so that id does not tell a stopped session from a kept one. Record: [open items](docs/evidence/agent-factory-portal-open-items.md), "A Runtime with 2,200 live sessions was contained through the portal"; [open items](docs/evidence/agent-factory-portal-open-items.md), "Sweep 1 found 2,201 sessions, stopped 1,673 and found that 528 had already ended".
- **A rotation of the origin secret.** On the build of commit `4b082b8`, not repeated on `dc8da49`: the deployed stack was rotated from generation 1 to generation 2 through the scoped execution role while a probe ran for 22 minutes. A person who held a caller key from before the rotation was served 1,320 of 1,320 reads, a second person who read the profile again every 15 seconds was served 88 of 88 reads with the key just handed out, and of 1,408 rounds none went unserved. Record: [open items](docs/evidence/agent-factory-portal-open-items.md), "A person who had been handed a caller key before the rotation was served 1,320 of 1,320 reads"; [open items](docs/evidence/agent-factory-portal-open-items.md), "Of 1,408 rounds, none went unserved".
- **Request flooding at 50 requests a second.** On the build of commit `4b082b8`, not repeated on `dc8da49`: one person who sent 50 reads a second was first limited by the web ACL at second 18.2, and until then a second person, who sent from another source address, lost 11 of 90 reads to the shared read budget; the same flood on the contain route cost the second person nothing. At 10 reads a second on that build the first limit came after 46.4 seconds. Record: [open items](docs/evidence/agent-factory-portal-open-items.md), "The 11 refused were the shared read budget, in the first seconds"; [open items](docs/evidence/agent-factory-portal-open-items.md), "The web ACL's first 429 came after 46.4 seconds".
- **The upgrade from an earlier portal.** On the builds of commits `2dff939` and `4b082b8`, in two steps through the scoped execution roles: first the containment stage of the cell and then the portal stage, for the sweeper's own role and the scoped reads; later the edge stage, the second execution document and then the portal stage, for the API behind the distribution. On `4b082b8` a second environment was also created from nothing through the same role with the same build. Record: [open items](docs/evidence/agent-factory-portal-open-items.md), "The update ran in the designed order: sweeper role created, queue policy updated, sweeper function updated, containment policy updated"; [open items](docs/evidence/agent-factory-portal-open-items.md), "Created from nothing through the same scoped role, with the same build".
- **Organization-wide inventory, the enforcement delay, the external inventory reader and teardown.** On the earlier portal release that the inventory and containment record describes, on 2026-11-27 and 2026-11-28; that record names no commit. The discovery Registry detected every Runtime and Gateway of the management account in the Region, with nothing deployed in that account. The delay before a contain and a release are enforced was measured in both directions, and the portal states 90 seconds and 5 minutes from it. The external inventory reader was created, exercised and deleted. A second environment was removed with `scripts/agent_factory_portal_teardown.py`, with no difference in `scripts/residue_inventory.py` before and after. Record: [inventory and containment](docs/evidence/agent-factory-portal-inventory-and-containment.md), "every Runtime and Gateway of the management account in the Region, with nothing deployed in that account"; [inventory and containment](docs/evidence/agent-factory-portal-inventory-and-containment.md), "The portal states 90 seconds for a contain and 5 minutes for a release"; [inventory and containment](docs/evidence/agent-factory-portal-inventory-and-containment.md), "taken before the create and after the delete, listed no difference".
- **The audit trail of governed registration and approval.** On the earlier portal release that the read-only milestone record describes, on 2026-11-27; that record names no commit. As IAM evaluated the deployed roles, the registrar function and the approver function could append to the audit table, and no function could change or delete an entry. Record: [read-only milestone](docs/evidence/agent-factory-portal-read-only-milestone.md), "Audit table: append for both functions, read for the approver and the read API, update, delete and scan denied for all".

Of the seven conditions in [§6.6](#66-validation), these records hold the authorized positive call, the adversarial twin with an exact denial, and teardown with a direct inventory. They hold no reviewed pipeline deployment, no live mutation that removes a control, and no rollback and re-run. Role boundaries are instead asserted both ways on the synthesized stacks by the portal conformance suites (`tests/conformance/phase-27` to `phase-34`), and `tests/conformance/portal-published-alignment.test.ts` fails when a line of the list above cites no record and passage, says anything after them, cites a passage that its record does not hold or lists as not validated, rests on a passage another line rests on, prints a figure that no record it cites holds, names no commit for the build its run was made on, or names a commit that no record it cites names. Whether a cited passage supports its line, and whether a run was made on the build its line names, is a reviewer's judgement, and the suite does not read what this subsection says outside the list. What is not validated is listed under "Outside the current envelope" below, and every known limit of the portal is in one place in the operator guide ([Known limits](docs/AGENT_FACTORY_PORTAL.md#known-limits)). The guide also lists everything that is not validated live, item by item ([Not validated live](docs/AGENT_FACTORY_PORTAL.md#not-validated-live)).

### Outside the current envelope

- Any substituted LLM Gateway, Tool Gateway, runtime, memory, identity, registry, policy, delivery, observability, or safety implementation until its full contract matrix passes.
- A demonstrated rollout to hundreds of engineers or a measured fleet-capacity benchmark.
- Any Region other than `eu-west-1` until independently validated.
- Legacy direct-Bedrock evaluation, online-evaluation, ECS LiteLLM, and direct circuit-breaker paths that rely on cross-Region profiles.
- VPC Lattice private endpoints.
- Transaction Search enabled by default.
- CloudWatch Omni: Identity Center user/group grant isolation, the live denial twin of SCP-13 (the Omni telemetry lockdown ships synth-validated), cost measurement and a backup Region are not yet exercised live. Everything else in the hub model has passed live in eu-west-1 (2026-11-06, three accounts, two runs): the organization domain (Identity Center primary Region), a default-mode hub in a member account acting as `observabilityadmin` delegated administrator, the organization centralization rule copying spans, logs, evaluation results and metrics into hub-CMK-encrypted destinations with propagated tags, an Omni telemetry query over the hub Dataset, member-account isolation, **option A** (an online evaluation inside the hub space scoring a live session with built-in judges), **option B** (a cell-side online evaluation through the code-based policy evaluator, including a live `FAIL` verdict), the CMK fail-closed twin, and teardown to zero residue. See `docs/CLOUDWATCH_OMNI_INTEGRATION.md` §5.
- CloudWatch Omni in Paris (eu-west-3), Milan, Spain or Zurich: no hosting Region exists; cross-Region centralization is a customer residency decision.
- Agent Factory Portal: a production deployment, any Region other than `eu-west-1`, deployment through the Platform or Workload pipeline, and a rollback. The portal stages were validated in one nonproduction environment, deployed by operators through scoped CloudFormation execution roles. The portal envelope says of each run which build it was made on.
- Agent Factory Portal sign-in through Microsoft Entra ID. It is implemented and covered by unit and conformance tests, token verification inside the functions included, and by a decision of the blueprint's owner it is not validated live.
- Agent Factory Portal workforce sign-in over SAML beyond what was run: any provider other than AWS IAM Identity Center, containment by federated responders, turning the option off again, a person in more than two groups, the limit of 2,048 characters on a person's groups, and group values with spaces or punctuation. A key of the role map or of the tenant map that is named after Amazon Cognito's own group of federated users was not deployed either: that such a key gives nobody a role rests on unit tests.
- Agent Factory Portal containment at scale beyond what was run: a sweep that has to go through many thousands of ended sessions in the eight-hour window, and two tools changing one Runtime resource policy at the same moment. A Runtime with 2,200 live sessions was contained on the build of commit `4b082b8`, where one sweep went through 2,201 sessions in about 112 seconds; the reach of about 17,000 sessions for one sweep is derived from that rate and was not run.
- Agent Factory Portal request flooding before the web ACL acts. It needed 18 to 46 seconds in the validation runs, and until then the route budgets are the bound, so one signed-in person who floods the read routes can make other people's reads fail. Several people behind one source address above its limit were not measured. A burst at the API's own endpoint with a new origin header in each request is served to nobody; when few execution environments of the authorizer function are warm, part of it is answered 503 for about a second: 141 of 600 such requests on the build of commit `dc8da49`. What a signed-in person whose authorizer answer has to be made in that second is answered was not measured.
- Agent Factory Portal rotation of the origin secret beyond one step: a second and a third rotation on one stack, and a step larger than one, were not run.
- Agent Factory Portal in an account that several tenants share, beyond the one attachment of the tenant-tag guard that was run. The `tenant-id` tag decides there who reads a Runtime or a Tool Gateway and who may contain a Runtime, so the tag is an authority, and the opt-in tenant-tag guard (SCP-14) holds it. The guard was attached as a service control policy once, for 37 minutes 6 seconds, to one shared account in `eu-west-1`, from a stack of the validation that held its ten statements and not through the `management` stage: the portal envelope above has the line. Not proven: any other Region; how soon a new session is bound after an attachment, because none was made in the first 219 seconds; an attachment that stays, in an account with real tenant deployments; an attachment through the `management` stage itself; and a harness and IAM users beyond the cases that were sent. The portal looks for the statements of its own build: the build of commit `dc8da49`, on which the final gate ran, looks for the nine statements of that commit, and the builds of commits `a946825` and `b54004e` look for the ten.
- Agent Factory Portal authorities that IAM cannot narrow. The permission that writes the containment statement could write any statement on a Runtime's resource policy in a cell that opted in, so the portal's functions, their code and their roles are protected authorities of the Platform account; and the two-person rule is as strong as the identity provider's guarantee of one subject per person. With the further opt-ins: the cost reader of an account can read every cost figure that AWS Cost Explorer has for it, which in a management account is the cost of every account of the organization; where a cell grants the proposal checks, the portal's two proposal functions can use every read of that cell's fleet reader; and whoever may invoke the cost collector starts a billed run.
- Agent Factory Portal views and options whose live checks were not run, or had nothing to run against, in the validation environment: the read-scope opt-out, the pre-promotion check on a policy engine that only logs, verdicts of effective access per tool against a Tool Gateway whose policies are known in advance, Amazon Inspector's read of a container image, a GuardDuty finding on a Runtime's role, golden-path adoption for agents that declare a golden path, and the latest pipeline run in "my agents". On the build of commit `dc8da49` the check that an approver is sent the names of an agent's role and data stores was skipped as well, because no approver of that deployment's tenant map holds the agent's tenant; it passed on the build of commit `4b082b8`.
- Agent Factory Portal with SCP-11 attached (the approver role in the protected authority manifest), the agent record step running inside the Workload pipeline, and organization-wide telemetry: the Omni read covers the portal's own account.
- Agent Factory Portal billed cost beyond what was run: an allocation by tag, and an agent's billed figure. AWS Cost Explorer attributes cost by a tag only from the activation of the tag in the payer account on, unless a backfill is requested there. The tags of the validation accounts were activated on 2026-11-29, and at the final run on the build of commit `dc8da49` no cost carried a tag value yet. Also not run: a budget that exists, a cost reader in a management account, a portal without the billing tag reader, an account that several tenants hold, a reading that is cut at its page limit, a run that the schedule started, and the alarm of the cost collector reaching a topic.
- Agent Factory Portal release approval on a Workload pipeline of the blueprint. The live checks ran against a fixture pipeline that holds a source and manual approvals and deploys nothing. Not run: the approval action `ProdGatewayApproval`, a pipeline with an evaluation gate, a list of what was deployed before the approval that is not empty, a stage that was retried, a pipeline whose executions run in parallel, and an answer that the pipeline service refuses or does not reply to. Two parts of release approval were added after the build of commit `a946825`. Each ran against that fixture on 2026-12-05, on the build of commit `b54004e`, and the portal envelope above has the line. One is the report of a pause at a manual approval that the portal does not decide. The fixture held one such step, before its stage `Prod`. Not run: any of the manual approvals of a Workload pipeline that the portal does not decide, two pauses at once, and a pause while a production approval waits. The other is the refusal of an approval of a pipeline with the managed runtime canary, whose canary takes the production approval only from the approver the pipeline names, with the release receipt as its summary. The portal tells such a pipeline from its declaration (the action `CanaryDeploy` of the stage `Prod` is handed `CANARY_PIPELINE_EXECUTION_ID`), refuses an approval of it and takes a rejection. A rejection is final for that execution, because the canary takes exactly one approval attempt. For one run the fixture declared that action, with a build project that does not exist, and it ran no canary. Not run: a Workload pipeline with a real canary, an approval given through the portal that a real canary then refuses, and a declaration that cannot be read. Neither part was seen in a browser: the look at the release approval screen ran while nothing waited.
- Agent Factory Portal change proposals beyond the addition of a tool: a change of the policy mode with its promotion check, the removal of a tool, the read of a cell through its fleet reader by the two proposal functions, the answer to a proposer of another tenant, the link to the new-file page of the repository host, and a merged descriptor applied by the operator of a pipeline. A pull request opened by the portal is left out by a decision of the blueprint's owner: the portal holds no repository credential. The pipeline change that would make a merged descriptor take effect by itself is not built either.
- Agent Factory Portal release decisions and change proposals made by a click in a browser. The browser runs on the builds of commits `dc8da49`, `a946825` and `b54004e` looked at those screens; the decisions and the proposals of the live checks were sent to the API.
- Agent Factory Portal further attempts of a status change that the registry answers with a conflict. An approval, a rejection and a retirement each end in one status change of a registry record. On 2026-12-05, on the build of commit `061831e`, the registry answered one approval with a conflict, within a second of the record's submission, and the portal answered 409, which leaves the approver to decide a second time. It was the one conflict among 259 status changes that the status of the record allowed. From commit `b54004e` on the approver function sends such a change again: three attempts at most, and only while two reads of the record show it as the decision found it. In the gate on the build of commit `b54004e` no status change met a conflict, and one cannot be brought about at will, so the further attempts have not run against the registry. They rest on the tests of the API.
- Native Gateway rate limiting as a hard quota or authorization control.
- Automatic retirement of the Lambda Cedar wrapper.
- A compliance certification, availability SLA, or guarantee that future AWS changes preserve behavior.

Before enterprise-wide adoption, validate account-vending throughput, repository automation, support staffing, quotas, concurrency, rate limits, load, soak, shared-service failure modes, cell isolation, portfolio cost allocation, upgrade waves, and incident communication using your expected fleet shape.

A Region is supportable only after independent service-availability, model and residency, IAM/SCP, availability-zone, strict synth, positive/adversarial, rollback, observability, and teardown gates pass there. Do not extrapolate from Ireland.

---

## 16. Cleanup

A single Workstream cell should be independently retireable. Removing the shared Platform or Management layers is a separate enterprise decision performed only after all cells and OAM links are gone.

Always retire Platform alias grants before deleting Workstream roles:

1. Set `agenticai/enableGaGatewayInvokePermissions=false` in Platform configuration.
2. Run the Platform pipeline through production.
3. Verify all current and stale alias policies no longer name a Workstream role principal.

Then use the fail-closed teardown in this order.

Where the Agent Factory Portal is deployed, remove it first. `scripts/final_teardown.py` plans only the stacks the Platform and Workload pipelines deploy. Release every contained agent, then delete the portal stack with `scripts/agent_factory_portal_teardown.py`, then the containment, external reader, cost reader and fleet reader stacks in each cell, then the billing reader stack in the management account, then the edge stack; the two Registries are removed last and deliberately. The order and the reasons are in [docs/AGENT_FACTORY_PORTAL.md](docs/AGENT_FACTORY_PORTAL.md#removal).

### 16.1 Workstream cell

```bash
python3 scripts/final_teardown.py \
  --account-role workstream \
  --expected-account <WORKSTREAM_ACCOUNT> \
  --region eu-west-1

# After reviewing the exact dry-run plan:
python3 scripts/final_teardown.py \
  --account-role workstream \
  --expected-account <WORKSTREAM_ACCOUNT> \
  --region eu-west-1 \
  --apply
```

### 16.2 Platform

Run only when the relevant Workstream cells and grants are gone:

```bash
python3 scripts/final_teardown.py \
  --account-role platform \
  --expected-account <PLATFORM_ACCOUNT> \
  --region eu-west-1

python3 scripts/final_teardown.py \
  --account-role platform \
  --expected-account <PLATFORM_ACCOUNT> \
  --region eu-west-1 \
  --apply
```

### 16.3 Management and Governance

Run only after every source link is absent:

```bash
python3 scripts/final_teardown.py \
  --account-role management \
  --expected-account <MANAGEMENT_ACCOUNT> \
  --region eu-west-1

python3 scripts/final_teardown.py \
  --account-role management \
  --expected-account <MANAGEMENT_ACCOUNT> \
  --region eu-west-1 \
  --apply
```

### 16.4 Independent inventory

Measure each account directly after teardown:

```bash
python3 scripts/residue_inventory.py \
  --expected-account <ACCOUNT_ID> \
  --region eu-west-1 \
  --global
```

Zero CloudFormation stacks is not sufficient. Inventory Runtime, Memory, Gateways, Registry records, Registries, Cognito pools, IAM roles and policies, log groups, ECR images, secrets, buckets, and alias-less KMS keys.

Expected terminal state is zero live project resources. Customer-managed keys can remain in AWS's seven-day pending-deletion window. Object Lock can intentionally make objects undeletable until retention expires; review the plan before deploying an optional retention control.

`CDKToolkit` stacks and scoped bootstrap policies can remain for future cells. Remove them only as a separate account-retirement decision.

---

## 17. Contributors and license

Issues and pull requests are welcome. See the repository-level [contribution guidelines](https://github.com/aws-samples/sample-ai-agent-factory/blob/main/CONTRIBUTING.md) and [code of conduct](https://github.com/aws-samples/sample-ai-agent-factory/blob/main/CODE_OF_CONDUCT.md).

This project is distributed under the MIT-0 License. See [LICENSE](LICENSE).

Report security issues through the [AWS vulnerability reporting process](https://aws.amazon.com/security/vulnerability-reporting/), not a public issue.

---

Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
SPDX-License-Identifier: MIT-0
