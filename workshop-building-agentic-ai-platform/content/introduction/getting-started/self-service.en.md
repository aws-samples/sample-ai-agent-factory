---
title: "Self-paced setup"
weight: 13
---

::alert[**Scripted self-service is available now.** Clone this repository and run one deploy script (below) to provision the full platform — including the browser IDE — into your own AWS account. The one-click CloudFormation console buttons and the published Workshop Studio asset bundle are still being prepared and will be added once the workshop is public; until then, use the scripted flow on this page.]{header="Self-paced setup" type="info"}

::alert[Provisioning this workshop environment in your own AWS account will create resources and there will be costs associated with them. For per-service pricing, see [Amazon Bedrock pricing](https://aws.amazon.com/bedrock/pricing/), [Amazon ECS pricing](https://aws.amazon.com/ecs/pricing/), [Amazon DocumentDB pricing](https://aws.amazon.com/documentdb/pricing/), [Amazon EFS pricing](https://aws.amazon.com/efs/pricing/), [Amazon CloudFront pricing](https://aws.amazon.com/cloudfront/pricing/), [AWS Lambda pricing](https://aws.amazon.com/lambda/pricing/), and [NAT Gateway pricing](https://aws.amazon.com/vpc/pricing/). The cleanup section provides a guide to remove all provisioned resources to prevent further charges.]{header="Warning" type="error"}

Follow these instructions if you are running this workshop independently in your own AWS account. The deploy script provisions the **same environment** that AWS-run events provision automatically — including the browser-based IDE — so every module works exactly as written, with no path changes.

## Prerequisites

### Local tooling

The deploy script runs from your laptop and needs only a few tools on your `PATH`:

| Tool | Why it's needed | Install |
|---|---|---|
| **AWS CLI v2** | Authenticates to your account and drives every CloudFormation, S3, and EC2 call in the deploy. | [Install AWS CLI v2](https://docs.aws.amazon.com/cli/latest/userguide/getting-started-install.html) |
| **`yq`** | The deploy script reads `contentspec.yaml` (stack list, parameters) with `yq`. | [`yq` (mikefarah)](https://github.com/mikefarah/yq) — `brew install yq`, or see the releases page |
| **Git** | To clone this repository. | [Install Git](https://git-scm.com/downloads) |
| **A modern browser** | Chrome, Firefox, or Edge — to open the workshop IDE. | — |

The deploy wrapper checks for `aws` and `yq` up front and exits with an install hint if either is missing.

::alert[You do **not** need to install Python, JupyterLab, Node.js, or the AWS CDK on your laptop. The workshop IDE that the deploy script provisions comes with all of these — plus the workshop source code — pre-installed. Every module command is meant to run in that IDE's terminal.]{type="info"}

### Region

Deploy into any of the **validated regions** below. The same three regions apply to both paths: the self-service deploy policies fence every call to them, `contentspec.yaml` lists them as the deployable regions for Workshop Studio events (`us-west-2` is the default), and the workshop has been built and tested against the Amazon Bedrock model and Amazon Bedrock AgentCore availability in each.

| Region | Location |
|---|---|
| `us-west-2` | US West (Oregon) — default |
| `us-east-1` | US East (N. Virginia) |
| `eu-west-1` | Europe (Ireland) |

The deploy script reads your region from your AWS CLI configuration and adapts automatically (model IDs and CloudFormation resources are region-agnostic). A preflight check confirms the required Bedrock and AgentCore capabilities are available in your region before any stack is created. Set your region with:

:::code{showCopyAction=true showLineNumbers=false language=bash}
aws configure set region <region>   # one of: us-west-2, us-east-1, eu-west-1
:::

::alert[Serverless Bedrock foundation models are enabled automatically on first invocation (the console's **Model access** page was retired in 2025), so a failed model call means an IAM policy or Service Control Policy denies it, or a Marketplace subscription or first-use form is still pending. Anthropic models need a one-time use case submission per account — Module 2 step 2 walks through it in the **Model catalog** playground (confirm the console region selector matches your deploy region).]{type="info"}

### AWS account and permissions

We recommend running this in a **dedicated AWS account** you can tear down afterwards, rather than a shared or production account — the deploy creates IAM roles, networking, and compute across many services.

#### Service quota headroom

The workshop builds **two VPCs** — one for the Module 2 LLM gateway, one for the Module 3 registry — each with its own NAT gateway. The default **VPCs per Region** quota is **5**, and it is the quota most likely to stop you, because it counts your default VPC and every VPC any other workload in the account already created. Check your headroom in the region you are deploying into:

:::code{showCopyAction=true showLineNumbers=false language=bash}
aws ec2 describe-vpcs --query 'length(Vpcs)'
aws service-quotas get-service-quota \
  --service-code vpc --quota-code L-F678F1CE \
  --query 'Quota.Value' --output text
:::

If the first number is within 1 of the second, the registry stack fails partway through with:

:::code{showLineNumbers=false}
VPC  CREATE_FAILED  The maximum number of VPCs has been reached.
:::

Request an increase from **Service Quotas → Amazon VPC → VPCs per Region** before you start, or deploy into a region with more room. The other quotas the deploy touches sit well inside their defaults: 2 Elastic IPs (the LLM gateway's NAT gateway and the Code Editor instance; the registry's regional NAT gateway manages its own addresses), 2 NAT gateways (LLM gateway and registry VPCs), 2 Application Load Balancers (the LLM gateway's internal ALB and the registry ALB) and 2 CloudFront distributions (the registry and the Code Editor IDE).

The deploying principal needs permission to create that infrastructure (CloudFormation, EC2/VPC, ECS, Lambda, IAM roles, Secrets Manager, DocumentDB/RDS, Cognito, Bedrock, AgentCore, CloudFront, and more). Attach the **scoped deploy policies** included in this repository:

- `static/cfn/self-service-deploy-policy-1.json`
- `static/cfn/self-service-deploy-policy-2.json`
- `static/cfn/self-service-deploy-policy-3.json`
- `static/cfn/self-service-deploy-policy-4.json`
- `static/cfn/self-service-deploy-policy-5.json`
- `static/cfn/self-service-deploy-policy-6.json`
- `static/cfn/self-service-deploy-policy-7.json`
- `static/cfn/self-service-deploy-policy-8.json`

They grant only the **explicit actions the workshop stacks actually use** (no `service:*` wildcards), with every regional statement restricted to the validated regions via an `aws:RequestedRegion` condition. Where an action supports resource-level permissions the statement names concrete ARN patterns; the statements that must use `Resource: "*"` are the ones for actions AWS authorizes only at the account level (for example `bedrock:CreateGuardrail` and `lambda:ListFunctions`), and those are grouped into clearly-labelled `…NoResourceLevel` statements. The action list is split across eight files because it exceeds a single IAM managed policy's 6,144-character limit.

The paths above are relative to the repository root, so clone the repository first (the [Clone the Workshop Repository](#clone-the-workshop-repository) step below), then run this from that root to create each file as a customer-managed policy and attach all eight to the user or role that runs the deploy:

:::code{showCopyAction=true showLineNumbers=false language=bash}
for n in 1 2 3 4 5 6 7 8; do
  # Safe to re-run: if the policy already exists, update it in place rather
  # than failing with EntityAlreadyExists.
  arn=$(aws iam list-policies --scope Local \
    --query "Policies[?PolicyName=='AgenticPlatformWorkshopDeploy${n}'].Arn" --output text)
  if [ -n "$arn" ]; then
    # IAM keeps at most 5 versions per policy, so drop the oldest non-default
    # one before adding a new one.
    old=$(aws iam list-policy-versions --policy-arn "$arn" \
      --query 'Versions[?IsDefaultVersion==`false`]|[-1].VersionId' --output text)
    if [ -n "$old" ] && [ "$old" != "None" ]; then
      aws iam delete-policy-version --policy-arn "$arn" --version-id "$old"
    fi
    # Report the outcome, not the attempt: an unconditional "updated" line here
    # would print even when IAM rejected the document, and the participant would
    # start the deploy believing all eight policies were current.
    if aws iam create-policy-version --policy-arn "$arn" --set-as-default \
         --policy-document "file://static/cfn/self-service-deploy-policy-${n}.json" >/dev/null; then
      echo "updated $arn"
    else
      echo "FAILED to update AgenticPlatformWorkshopDeploy${n} - see the error above" >&2
    fi
  else
    if ! aws iam create-policy \
         --policy-name "AgenticPlatformWorkshopDeploy${n}" \
         --policy-document "file://static/cfn/self-service-deploy-policy-${n}.json" \
         --query 'Policy.Arn' --output text; then
      echo "FAILED to create AgenticPlatformWorkshopDeploy${n} - see the error above" >&2
    fi
  fi
done
# then attach each policy ARN printed above to your deploy user/role, e.g.:
# aws iam attach-user-policy --user-name <you> --policy-arn <arn-from-above>
:::

::alert[An IAM user or role can have at most **10** managed policies attached by default, so all eight fit alongside up to two policies already attached. If you hit `LimitExceeded`, attach them to a dedicated deploy role instead.]{type="info"}

::alert[Prefer not to manage eight policies? `AdministratorAccess` on the deploying principal also works for a dedicated workshop account — the scoped policies are the least-privilege option for accounts where that matters.]{type="info"}

::alert[**What the scoped policies do and do not contain.** They stop the deploy from touching resources outside the workshop's own naming prefixes, tags and regions, and since 2026-11 every IAM role the deploy creates carries the `workshop-permissions-boundary` managed policy (created by the first stack): the deploying principal may only create or change roles that carry that boundary, and a bounded role cannot shed it or grant anything IAM-shaped beyond creating further bounded roles. That closes the create-a-role-and-attach-admin path the earlier policies left open. They are still *not* a containment boundary for the account itself — the deploying principal is you, and the real isolation remains a dedicated, disposable AWS account. `static/cfn/POLICY_NOTES.md` has the full argument.]{type="warning"}

::alert[If your account is part of an AWS Organization and you want an extra guardrail, you can apply [`static/cfn/self-service-scp.json`](https://github.com/aws-samples/sample-ai-agent-factory/blob/main/workshop-building-agentic-ai-platform/static/cfn/self-service-scp.json) as a Service Control Policy — it restricts the account to the validated regions and blocks account/billing changes. This is optional hardening, not required to run the workshop.]{type="info"}

::alert[The deploy provisions a Code Editor IDE on an EC2 instance with a scoped instance role (it mirrors the workshop's permission set plus the CDK actions Module 4 needs). This is the environment you run module commands from — another reason to use a dedicated, disposable account and tear it down when finished.]{type="warning"}

::alert[**Do not run this in an account with automated resource-governance or "janitor" tooling.** The MCP Gateway & Registry stack stands up an Amazon DocumentDB cluster that the registry service connects to during stack creation. Some corporate or sandbox accounts run schedulers that automatically delete or stop RDS/DocumentDB instances shortly after they are created — if one deletes the registry's DocumentDB instance, the registry ECS service can never connect and the `workshop-registry-stack` deploy fails (you will see repeated DNS resolution errors for the `*.docdb.amazonaws.com` endpoint in the registry container logs). Use an account where you can keep the database running for the duration of the workshop.]{type="warning"}

## Clone the workshop repository

:::code{showCopyAction=true showLineNumbers=false language=bash}
git clone https://github.com/aws-samples/sample-ai-agent-factory.git
cd sample-ai-agent-factory/workshop-building-agentic-ai-platform
:::

::alert[The workshop lives in the public `aws-samples` repository above (`https://github.com/aws-samples/sample-ai-agent-factory`, directory `workshop-building-agentic-ai-platform`). If you received this content as a different repository copy or an archive, use that copy: `cd` into its root (the directory containing `deploy-cfn.sh` and `contentspec.yaml`) and continue.]{type="info"}

## Deploy the platform

From the repository root, run the self-paced deployer:

:::code{showCopyAction=true showLineNumbers=false language=bash}
./scripts/self-service-deploy.sh
:::

If the preflight reports VPC Block Public Access blocking ingress, explicitly enable the workshop origin subnet exceptions:

:::code{showCopyAction=true showLineNumbers=false language=bash}
./scripts/self-service-deploy.sh --allow-cloudfront-origin-bpa-exclusions
:::

This adds exceptions only for the Registry's three public ALB subnets and the IDE's selected public subnet. The account-wide block remains enabled. The origin security groups still accept only CloudFront on port 80. If your account prohibits exclusions, ask its administrator for an approved network design before deploying.

With scoped deployment permissions, the deploying principal or CloudFormation executor also needs exclusion create, modify, delete and creation-time tag permissions for these workshop subnets and tagged exclusions. The workshop participant roles do not receive those write permissions.

The deployer also checks Transaction Search before creating any stacks. If an
active CloudWatchLogs destination already exists outside the AgentCore stack, it
reuses that configuration and preserves its indexing percentage and ownership.
A configuration the workshop created remains managed on later updates. Direct
CloudFormation deployments can set `ManageTransactionSearch=false` to reuse an
existing active configuration.

This script:

1. Confirms your AWS credentials, required tools (`aws`, `yq`), and resolves your configured region (warning you if it is outside the supported-region allow-list).
2. Deploys all workshop CloudFormation stacks in dependency order — LLM Gateway, MCP Gateway & Registry, Tools Gateway, AgentCore, and the Code Editor IDE.
3. Prints the IDE **URL** and **password secret ARN** when it finishes.

The AgentCore stack also pre-provisions the CloudWatch Omni domain and space that Module 5 uses. The identity running the deploy creates the space, and Omni makes the creator its first Space Admin (an IAM user as itself, an assumed role as its role ARN), so you can open Omni from the CloudWatch console later with no extra grant; the script prints `CloudWatch Omni: … creates the space and becomes its Space Admin`. If you deploy with one identity but use the console as another, set `OMNI_CONSOLE_PRINCIPAL_ARN` to that role or user ARN (and `OMNI_CONSOLE_PRINCIPAL_TYPE=IAM_USER` for a user) before running the script, and the stack grants it Space Admin too — or add the grant later from the IDE, as Module 5 step 1 shows.

::alert[The full deployment takes approximately **30–45 minutes** (the Registry stack alone is 20–30 minutes). Keep the terminal open — the script runs synchronously and reports each stack as it completes. If a stack fails, the script prints the failure reason and stops. A stack left in `CREATE_FAILED` or `UPDATE_FAILED` keeps the resources it did create (rollback is disabled), so fix the cause and run the deploy again to update it in place; only a stack in `ROLLBACK_COMPLETE`, `ROLLBACK_FAILED` or `DELETE_FAILED` has to be removed first with `./deploy-cfn.sh cleanup`. `cleanup` deletes every stack that is in a failed state, a `CREATE_FAILED` or `UPDATE_FAILED` stack that you meant to update in place included, each together with what CloudFormation alone retains of it: for the Registry stack that is the DocumentDB cluster with its records and automated backups, so read `docs/data-recovery.md` in the repository first if the cluster holds records you want to keep. It also takes a stack whose delete is already running, and one that holds nothing but a change set that was never executed (`REVIEW_IN_PROGRESS`). It leaves a healthy stack alone, and one that CloudFormation is still creating, updating or rolling back.]{type="info"}

When the script finishes it prints a table like this — keep these values handy:

```
-------------------------------------------------------------
|                      DescribeStacks                       |
+--------------+--------------------------------------------+
|  URL         |  https://dxxxxxxxxxxxxx.cloudfront.net     |
|  IdePasswordSecretArn |  <Secrets Manager ARN>             |
+--------------+--------------------------------------------+
```

::alert[If you ever lose these values, retrieve them again with:
`aws cloudformation describe-stacks --stack-name code-editor --region "$(aws configure get region)" --query "Stacks[0].Outputs[?OutputKey=='URL' || OutputKey=='IdePasswordSecretArn']" --output table`]{type="info"}

## Open the workshop IDE

Your workshop environment includes a browser-based VS Code IDE with all required tools pre-installed (AWS CLI, Python, Git, Docker, Node.js, the AWS CDK, and Strands Agents). **All workshop commands should be run in this IDE's terminal.**

Open the **`URL`** value printed by the deploy script (the `code-editor` stack's `URL` output) in a new browser tab.

::alert[Once the IDE is open in a new tab, return to this page to continue — leave the IDE tab open so you can switch to it when a module asks you to run commands.]{type="info"}

### Sign in to the IDE

The first time you open the IDE URL you will see a password prompt from code-server. This gates the IDE so only you — not anyone who happens to stumble on the CloudFront URL — can reach it.

Retrieve the secret referenced by the `code-editor` stack's **`IdePasswordSecretArn`** output using your authorized Secrets Manager console session. Copy its **password** field and paste that password into the login form. With the CLI, use `aws secretsmanager get-secret-value --secret-id <IdePasswordSecretArn> --query SecretString --output text` and copy the returned password:

| Output key | What to do with it |
|---|---|
| `URL` | Click to open the IDE (you did this already) |
| `IdePasswordSecretArn` | Retrieve the secret with authorized Secrets Manager access; paste its password field into code-server |

::alert[The password is **randomly generated** on every fresh deploy and is not shared across deployments. code-server remembers your session via a cookie, so you won't be prompted again unless you close the browser.]{type="info"}

You should see the VS Code IDE with the `/workshop/` folder pre-populated with the workshop source code:

![VS Code IDE with workshop source pre-staged at /workshop/](/static/img/getting-started/code-editor-landing.png)

::alert[The IDE runs on an EC2 instance in your account with pre-configured AWS credentials. You do not need to paste CLI credentials into the IDE terminal — they are available automatically via the instance role. The default AWS region is also pre-set to the region you deployed into.]{type="info"}

## Verify the environment

Before starting the modules, confirm everything is healthy. From the repository root (in your local terminal, where you ran the deploy), run the self-test:

:::code{showCopyAction=true showLineNumbers=false language=bash}
./scripts/self-test.sh -r "$(aws configure get region)"
:::

This checks that all five stacks are `*_COMPLETE` and that the LLM Gateway, MCP Registry, AgentCore Gateway, and Bedrock are reachable. It should report `0 failed`.

::alert[A transient failure immediately after a stack reaches `CREATE_COMPLETE` is possible — public endpoints (CloudFront, load balancers) can take a few minutes to start serving traffic. If a health check fails, wait 2–3 minutes and re-run the self-test.]{type="info"}

## Where to run CLI commands

::alert[**Every `aws` / `bash` / `python` command in every module is intended for the Workshop IDE's terminal.** Open a terminal in the IDE with **Terminal → New Terminal** (`` Ctrl+` ``). The terminal already runs in the `/workshop/` folder with pre-configured AWS credentials and the correct default region (the region you deployed into). The only commands you run from your **local** terminal are the deploy (`./scripts/self-service-deploy.sh`), the self-test (`./scripts/self-test.sh`), and cleanup (`./deploy-cfn.sh destroy`).]{type="warning"}

## Cleanup

When you are finished, tear everything down to stop charges. From the repository root in your local terminal:

:::code{showCopyAction=true showLineNumbers=false language=bash}
./deploy-cfn.sh destroy
:::

This removes all five stacks in reverse dependency order (including the GuardDuty VPC-endpoint pre-cleanup that otherwise blocks VPC deletion). It also deletes what the Registry stack retains when CloudFormation alone deletes it: the DocumentDB cluster with its records and automated backups, its two credential secrets and, after a 30-day waiting period, its encryption key. To keep the records, take a manual snapshot first, as `docs/data-recovery.md` in the repository describes. `./deploy-cfn.sh cleanup` deletes a failed Registry stack in the same way. If you completed **Module 4**, tear down its FAST CDK resources **first** — see the [Cleanup](../../cleanup/) page for the complete teardown order and a verification checklist.

## What's next

Proceed to **Module 1: The vision** to understand the platform architecture and choose your track.
