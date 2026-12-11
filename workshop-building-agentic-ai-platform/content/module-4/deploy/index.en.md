---
title: "Deploy FAST"
weight: 72
---

In this step you will clone the FAST repository, create a travel agent pattern, and deploy the full stack with CDK.

::alert[**About stack naming.** The platform foundations in Modules 2 and 3 use lowercase `workshop-*-stack` names (`workshop-llm-gateway-stack`, `workshop-registry-stack`, `workshop-tools-gateway-stack`, `workshop-agentcore-stack`) because Workshop Studio provisions them for you from the `label` fields in `contentspec.yaml`. Module 4 is different — you deploy FAST yourself from the IDE using CDK, which creates a stack called `FAST-stack` by convention from the FAST repository. Both naming schemes are intentional.]{type="info"}

## Clone the repository

The IDE opens at `/workshop`, but previous steps may have left your terminal in a subdirectory. Return to `/workshop` first so the clone lands in the right place:

:::code{showCopyAction=true showLineNumbers=false language=bash}
cd /workshop
git clone https://github.com/awslabs/fullstack-solution-template-for-agentcore.git fast-agent
cd fast-agent
# Pin to the FAST release this workshop is built and tested against.
# Tracking main is not safe: upstream FAST evolves (e.g. a newer main builds an
# x86_64 CedarPolicyLambda that requires cross-arch Docker emulation on the
# arm64 IDE), which can break the deploy. This matches the notebook walkthrough.
git checkout v0.4.1
:::

Verify the clone succeeded and you are on the expected commit:

:::code{showCopyAction=true showLineNumbers=false language=bash}
git -C /workshop/fast-agent rev-parse --short HEAD && ls -d infra-cdk patterns
:::

Expected output: a short commit SHA on the first line, then `infra-cdk  patterns` on the second. If either directory is missing, re-run the clone.

## Create the travel agent pattern

FAST ships with a generic `strands-single-agent` pattern. You will create a `strands-travel-agent` pattern with a travel-specific system prompt.

Copy the baseline pattern. The `patterns/` directory lives at the **FAST repo root**, so make sure you are in `/workshop/fast-agent` (not `infra-cdk/`) — the `cd` below guarantees it:

:::code{showCopyAction=true showLineNumbers=false language=bash}
cd /workshop/fast-agent
cp -r patterns/strands-single-agent patterns/strands-travel-agent
# `cp -r` into an existing directory nests a copy instead of overwriting, so on a
# second run basic_agent.py has already been renamed and `mv` fails with
# "cannot stat". Only rename when the source is actually there.
if [ -f patterns/strands-travel-agent/basic_agent.py ]; then
  mv patterns/strands-travel-agent/basic_agent.py patterns/strands-travel-agent/travel_agent.py
else
  echo "travel_agent.py already in place - nothing to rename"
fi
:::

Your new pattern directory:

```text
patterns/strands-travel-agent/
├── travel_agent.py          # Agent code (you'll replace this next)
├── Dockerfile               # Container build instructions
├── requirements.txt         # Python dependencies
└── tools/
    ├── gateway.py           # MCP client for AgentCore Gateway (OAuth2 via Token Vault)
    └── code_interpreter.py  # AgentCore Code Interpreter wrapper
```

Replace the agent code with the travel agent. This is the only file you need to write — everything else (gateway auth, memory, code interpreter) is inherited from FAST:

:::code{showCopyAction=true showLineNumbers=false language=bash}
cd /workshop/fast-agent
cat > patterns/strands-travel-agent/travel_agent.py << 'PYEOF'
"""Travel Agent — Strands agent with Gateway MCP tools, Memory, and Code Interpreter."""

import json
import logging
import os

from bedrock_agentcore.memory.integrations.strands.config import AgentCoreMemoryConfig
from bedrock_agentcore.memory.integrations.strands.session_manager import (
    AgentCoreMemorySessionManager,
)
from bedrock_agentcore.runtime import BedrockAgentCoreApp, RequestContext
from strands import Agent
from strands.models import BedrockModel
from tools.gateway import create_gateway_mcp_client
from utils.auth import extract_user_id_from_context
from utils.ssm import get_ssm_parameter
from tools.code_interpreter import StrandsCodeInterpreterTools

logger = logging.getLogger(__name__)
app = BedrockAgentCoreApp()

# AgentCore Runtime sets AWS_REGION; AWS_DEFAULT_REGION is not guaranteed.
# Reading only AWS_DEFAULT_REGION with a hardcoded default made the agent
# silently talk to another region's Memory / Code Interpreter.
REGION = os.environ.get("AWS_REGION") or os.environ.get("AWS_DEFAULT_REGION")
if not REGION:
    raise RuntimeError(
        "No AWS region in the environment: set AWS_REGION or AWS_DEFAULT_REGION."
    )

SYSTEM_PROMPT = """\
You are a helpful travel planning assistant. You have access to the following
tools through an AgentCore Gateway:

Flight tools:
- search_flights(origin, destination, date, max_results?) – search flights by route and date
- get_flight_details(flight_id) – get full details for a specific flight
- search_flights_by_budget(origin, destination, max_price, date?) – search within a budget

Hotel tools:
- search_hotels(city, check_in, check_out, max_results?) – search hotels by city and stay dates
- get_hotel_details(hotel_id) – get full details for a specific hotel
- search_hotels_by_budget(city, max_price_per_night, check_in?, check_out?) – search within a budget

You also have access to a Code Interpreter for calculations and data analysis.

When planning a trip:
1. Parse the user's request for origin, destination, dates, budget, and preferences.
2. Search for flights matching the route and dates.
3. Search for hotels in the destination city for the stay dates.
4. If a budget is provided, use the budget-filtered search tools.
5. Compare options and recommend the best combination of flight + hotel.
6. Present a clear, structured itinerary with prices and key details.

Use IATA airport codes (e.g. LAX, LHR, SFO, TYO) for flight searches.
Use city names (e.g. London, Tokyo, Paris) for hotel searches.
Dates should be in YYYY-MM-DD format.
If a tool listed above is not available to you, say so plainly and stop. Do not call an unrelated tool or write code to stand in for it.
"""


def _create_model():
    """Create the model — LiteLLM Gateway if configured, else direct Bedrock.

    Model ID matches the one Module 2 step-2 primes in a fresh Workshop Studio account
    (Claude Sonnet 4.6). The `global.` cross-region inference profile is used so the agent
    works in any deploy region without per-region geo-prefix derivation. Using a different
    Anthropic model here would hit a Bedrock Marketplace subscription gate the first time
    the agent calls it.
    """
    stack_name = os.environ.get("STACK_NAME", "")
    try:
        gateway_url = get_ssm_parameter(f"/{stack_name}/llm_gateway_url")
        gateway_key = get_ssm_parameter(f"/{stack_name}/llm_gateway_key")
        if gateway_url and gateway_key:
            from strands.models.litellm import LiteLLMModel
            logger.info("[MODEL] Using LiteLLM Gateway: %s", gateway_url)
            # Connection settings MUST go in client_args. LiteLLMModel passes
            # **model_config through validate_config_keys, which accepts only
            # model_id and params -- api_base/api_key given at the top level are
            # dropped with "UserWarning: Invalid configuration parameters", and
            # the agent then silently calls Bedrock directly, bypassing the
            # gateway while still logging "Using LiteLLM Gateway". The
            # "openai/<alias>" prefix selects the OpenAI-compatible proxy path;
            # the claude-sonnet alias is registered on the gateway by Module 2
            # and resolves to global.anthropic.claude-sonnet-4-6.
            return LiteLLMModel(
                client_args={"api_base": gateway_url, "api_key": gateway_key},
                model_id="openai/claude-sonnet",
            )
    except Exception as e:
        logger.info("[MODEL] LLM Gateway not configured (%s), using direct Bedrock", e)
    return BedrockModel(
        model_id="global.anthropic.claude-sonnet-4-6", temperature=0.1
    )


def _create_session_manager(user_id, session_id):
    memory_id = os.environ.get("MEMORY_ID")
    if not memory_id:
        raise ValueError("MEMORY_ID environment variable is required")
    config = AgentCoreMemoryConfig(
        memory_id=memory_id, session_id=session_id, actor_id=user_id
    )
    return AgentCoreMemorySessionManager(
        agentcore_memory_config=config,
        region_name=REGION,
    )


def create_travel_agent(user_id, session_id):
    model = _create_model()
    session_manager = _create_session_manager(user_id, session_id)
    code_tools = StrandsCodeInterpreterTools(REGION)
    gateway_client = create_gateway_mcp_client()
    return Agent(
        name="travel_agent",
        system_prompt=SYSTEM_PROMPT,
        tools=[gateway_client, code_tools.execute_python_securely],
        model=model,
        session_manager=session_manager,
        trace_attributes={"user.id": user_id, "session.id": session_id},
    )


def project_for_client(event):
    """Keep only the fields the frontend actually renders.

    A Strands stream event carries more than the UI needs: the raw provider
    envelope under `event`, agent-loop bookkeeping, and — on the final event —
    an `AgentResult` holding the entire conversation history plus token metrics.
    Relaying the whole dict makes all of that readable by whoever called the
    runtime. The allowlist below is the FAST frontend's parser contract
    (`frontend/src/lib/agentcore-client/parsers/strands.ts`), so the chat UI
    still shows text, tool names, tool arguments and tool results — you can
    watch the agent think — while internal state stays server-side.
    """
    out = {k: event[k] for k in ("data", "message", "init_event_loop",
                                "start_event_loop", "start") if k in event}
    tool = event.get("current_tool_use")
    if tool:
        out["current_tool_use"] = {"toolUseId": tool.get("toolUseId"),
                                   "name": tool.get("name")}
        # The UI distinguishes "tool starting" from "arguments streaming" by an
        # input of "" versus a non-empty string, so an empty string has to
        # survive the projection -- hence `is not None`, not a truthiness test.
        tool_input = (event.get("delta") or {}).get("toolUse", {}).get("input")
        if tool_input is not None:
            out["delta"] = {"toolUse": {"input": tool_input}}
    if "result" in event:
        out["result"] = {"stop_reason": getattr(event["result"], "stop_reason", None)}
    return out


@app.entrypoint
async def invocations(payload, context: RequestContext):
    user_query = payload.get("prompt")
    session_id = payload.get("runtimeSessionId")
    if not all([user_query, session_id]):
        yield {"status": "error", "error": "Missing required fields: prompt or runtimeSessionId"}
        return
    try:
        user_id = extract_user_id_from_context(context)
        agent = create_travel_agent(user_id, session_id)
        async for event in agent.stream_async(user_query):
            # An event made up entirely of internal keys projects to {}, which
            # would be an SSE frame the client can do nothing with. Skip it.
            projected = project_for_client(event)
            if projected:
                yield json.loads(json.dumps(projected, default=str))
    except Exception as e:
        # The full traceback goes to CloudWatch Logs; the caller gets the
        # exception type only. An exception message here can echo the SSM
        # parameter values, gateway URL and memory IDs read just above.
        logger.exception("Agent run failed")
        yield {"status": "error", "error": type(e).__name__}

if __name__ == "__main__":
    app.run()
PYEOF
:::

Verify the file was created correctly:

:::code{showCopyAction=true showLineNumbers=false language=bash}
cd /workshop/fast-agent
python3 -c "import ast; ast.parse(open('patterns/strands-travel-agent/travel_agent.py').read()); print('✓ Syntax OK')"
:::

Let's break down the key parts of this agent (no code to run here — this is a walkthrough of the file you just wrote):

**Model factory — `_create_model`.** The function looks up two SSM Parameter Store values under `/FAST-stack/`: the LLM Gateway URL and a virtual key. If both are present, the agent's model client is wired to the LLM Gateway (Module 2), so every chat completion is governed — budget-tracked, guardrail-filtered, and attributed to the virtual key's Cognito group. If either parameter is missing, the factory falls back to calling Amazon Bedrock directly. You will write those two SSM parameters in the next step, flipping the agent onto the gateway.

**Response projection — `project_for_client`.** The entrypoint does not hand the raw stream event to the caller. Each event is projected onto the fields the frontend renders, which drops the raw provider envelope and — on the final event — an `AgentResult` that would otherwise ship the whole conversation history and token metrics to the client. This is the same principle as the `except` clause below it, which returns `type(e).__name__` rather than the exception message: the runtime is an API boundary, so decide deliberately what crosses it instead of letting internal objects serialize themselves outward.

**Agent assembly.** The Strands `Agent` is constructed with two tool sources. First, an MCP client returned by `create_gateway_mcp_client()`. It connects to whatever AgentCore Gateway the `/FAST-stack/gateway_url` SSM parameter names. Right now that is FAST's own built-in gateway, which the `cdk deploy` below creates and which serves one sample tool (`text_analysis_tool`); the *Connect to Tools Gateway* pages later repoint the parameter at the Module 3a or 3b gateway that serves the flight and hotel tools. Second, a Code Interpreter wrapper that lets the agent run small Python snippets for calculations. Tool discovery is dynamic: at startup the agent calls `tools/list` on the gateway, so any tool added behind that gateway afterwards becomes available on the next restart without changing agent code.

## Update the Dockerfile

The Dockerfile needs to reference `travel_agent.py` instead of `basic_agent.py`:

:::code{showCopyAction=true showLineNumbers=false language=bash}
cd /workshop/fast-agent
python3 - << 'PYEOF'
from pathlib import Path

p = Path("patterns/strands-travel-agent/Dockerfile")
text = p.read_text()

# Point the pattern at the file you just wrote.
text = text.replace("strands-single-agent", "strands-travel-agent")
text = text.replace("basic_agent", "travel_agent")

# Then make every path copied in as root readable and traversable before the
# image drops to the non-root runtime user.
#
# `COPY` preserves the *directory modes of the build context*, and CDK creates
# the directories it stages with a plain `mkdir`, so they inherit whatever umask
# the shell running `cdk deploy` happens to have. Under a restrictive umask the
# image ends up with mode-0700 root-owned directories such as
# `/app/agentcore_tools/code_interpreter/`; uid 1000 cannot traverse them, the
# agent dies on `ModuleNotFoundError` at import, and AgentCore Runtime reports
# `READY` while every invocation returns HTTP 424. One chmod removes the whole
# failure mode regardless of the environment the image was built in.
if "chmod -R a+rX /app" not in text:
    text = text.replace(
        "USER bedrock_agentcore", "RUN chmod -R a+rX /app\nUSER bedrock_agentcore", 1
    )

p.write_text(text)
print(f"✓ Dockerfile updated ({p})")
PYEOF

grep -nE 'travel_agent|chmod -R a\+rX' patterns/strands-travel-agent/Dockerfile
:::

The `grep` output should show the `RUN chmod -R a+rX /app` line sitting immediately above `USER bedrock_agentcore`, and every `COPY`/`CMD` referring to `strands-travel-agent`/`travel_agent`.

## Keep prompts and responses on the spans

AgentCore Runtime exports every agent run as OpenTelemetry spans, but by default the AWS Distro for OpenTelemetry (ADOT) strips the prompt and response text out of them. Module 5 reads that text in CloudWatch Omni's agent traces, and its evaluators score it. Two settings put it back, and a third pins where spans land.

The pinned FAST release ships ADOT 0.16.0; content extraction needs 0.18.0 or later. The patch below bumps the distro in the Dockerfile and adds two environment variables to the runtime in `infra-cdk/lib/backend-stack.ts`, three settings in total:

:::code{showCopyAction=true showLineNumbers=false language=bash}
cd /workshop/fast-agent
python3 - << 'PYEOF'
from pathlib import Path

dockerfile = Path("patterns/strands-travel-agent/Dockerfile")
text = dockerfile.read_text()
# AWS_GENAI_CONTENT_EXTRACTION_OPT_OUT requires ADOT >= 0.18.0.
text = text.replace("aws-opentelemetry-distro==0.16.0", "aws-opentelemetry-distro==0.22.0")
dockerfile.write_text(text)

stack = Path("infra-cdk/lib/backend-stack.ts")
text = stack.read_text()
marker = "GATEWAY_CREDENTIAL_PROVIDER_NAME:"
extra = (
    "      // Module 5: keep prompt/response text on spans (Omni traces and evaluators read it),\n"
    "      // and send spans to the shared aws/spans log group that Transaction Search,\n"
    "      // the GenAI Observability dashboard and the evaluation role all read.\n"
    '      AWS_GENAI_CONTENT_EXTRACTION_OPT_OUT: "true",\n'
    '      UNIFIED_TRACES_DESTINATION_ENABLED: "false",\n'
)
if "AWS_GENAI_CONTENT_EXTRACTION_OPT_OUT" not in text:
    lines = text.splitlines(keepends=True)
    idx = next(i for i, line in enumerate(lines) if marker in line)
    lines.insert(idx + 1, extra)
    stack.write_text("".join(lines))
print("Dockerfile ADOT pin:", [l.strip() for l in dockerfile.read_text().splitlines() if "opentelemetry-distro" in l])
print("Runtime env additions present:", "UNIFIED_TRACES_DESTINATION_ENABLED" in stack.read_text())
PYEOF
:::

You can expect the following output:

:::code{showCopyAction=false showLineNumbers=false language=text}
Dockerfile ADOT pin: ['uv pip install --no-cache aws-opentelemetry-distro==0.22.0']
Runtime env additions present: True
:::

`AWS_GENAI_CONTENT_EXTRACTION_OPT_OUT=true` keeps the model payloads and tool request and response data on the spans. `UNIFIED_TRACES_DESTINATION_ENABLED=false` sends spans to the account's shared `aws/spans` log group instead of the agent's own log group (the default for agents created after July 2026), so the trace destination, the evaluation role's index permissions and Module 5's queries all point at the same place.

::alert[In production, decide deliberately whether prompt and response text may be stored in CloudWatch. The workshop's travel chat is synthetic; a real agent handling personal data needs redaction or the default stripped spans. See [Protect sensitive data](https://docs.aws.amazon.com/AmazonCloudWatch/latest/monitoring/omni-data-protection.html) in the CloudWatch Omni guide.]{type="warning"}

## Add LiteLLM dependency

Add the `litellm` package to the travel agent's requirements:

:::code{showCopyAction=true showLineNumbers=false language=bash}
cd /workshop/fast-agent
REQ=patterns/strands-travel-agent/requirements.txt
# Re-runnable by design: drop any pin a previous run of this block added, then
# append. A bare `>>` grows the file every time you run it, and the moment the
# pinned version differs from the one already there the container build dies on
# "Because you require litellm==1.83.0 and litellm==1.88.6 ... unsatisfiable".
# Only these two lines are removed; FAST's own `strands-agents==1.32.0` stays.
grep -vE '^(litellm|strands-agents\[litellm\])==' "$REQ" > "$REQ.new" && mv "$REQ.new" "$REQ"
# Pinned for supply-chain reproducibility. litellm==1.88.6 matches the Module 2
# gateway version; strands-agents==1.32.0 matches the version FAST v0.4.1 already
# pins in this pattern's requirements.txt (the [litellm] extra adds no version drift).
printf '%s\n' 'litellm==1.88.6' 'strands-agents[litellm]==1.32.0' >> "$REQ"
cat "$REQ"
:::

## Configure FAST

Update `config.yaml` to use the travel agent pattern:

:::code{showCopyAction=true showLineNumbers=false language=bash}
cd /workshop/fast-agent
cat > infra-cdk/config.yaml << 'EOF'
stack_name_base: FAST-stack
admin_user_email:

backend:
  pattern: strands-travel-agent
  deployment_type: docker
  network_mode: PUBLIC
EOF
:::

::alert[This workshop uses `PUBLIC` network mode for simplicity. In production, set `network_mode: VPC` and deploy the AgentCore Runtime into private subnets with VPC endpoints. See the [FAST Deployment Guide](https://github.com/awslabs/fullstack-solution-template-for-agentcore/blob/main/docs/DEPLOYMENT.md) for VPC configuration details.]{type="warning"}

## Tag the FAST stacks and set the permissions boundary

Record two things in `infra-cdk/cdk.json` so that **every** `cdk deploy` (this one and the redeploys later in the module) carries them. First, the workshop tag: FAST's stacks are stamped with `Workshop=AgentCore-Platform`. CloudFormation propagates stack tags to the resources FAST creates, including its Cognito user pool — and the Workshop IDE's participant policy only allows the Cognito admin calls you run in *Run the agent* and Module 5 (`admin-create-user`, `admin-set-user-password`, …) on pools that carry this tag:

:::code{showCopyAction=true showLineNumbers=false language=bash}
cd /workshop/fast-agent
python3 - <<'PYEOF'
import json
from pathlib import Path

cdk_json = Path("infra-cdk/cdk.json")
cfg = json.loads(cdk_json.read_text())
tags = [t for t in cfg.get("tags", []) if t.get("Key") != "Workshop"]
tags.append({"Key": "Workshop", "Value": "AgentCore-Platform"})
cfg["tags"] = tags
cfg.setdefault("context", {})["@aws-cdk/core:permissionsBoundary"] = {"name": "workshop-permissions-boundary"}
cdk_json.write_text(json.dumps(cfg, indent=2) + "\n")
print("cdk.json tags:", cfg["tags"])
print("cdk.json permissions boundary:", cfg["context"]["@aws-cdk/core:permissionsBoundary"])
PYEOF
:::

Expected output: `cdk.json tags: [{'Key': 'Workshop', 'Value': 'AgentCore-Platform'}]` and `cdk.json permissions boundary: {'name': 'workshop-permissions-boundary'}`.

Second, the permissions boundary. `workshop-permissions-boundary` is an IAM managed policy the workshop stacks created in this account; every IAM role the workshop creates runs under it, and it caps those roles to the workshop's Regions (model inference excepted, because cross-Region inference profiles route to other Regions) and to everything *except* identity, organization and billing management — in particular, creating or changing a role that does not carry the same boundary. The `@aws-cdk/core:permissionsBoundary` context makes the FAST CDK app attach it to every role FAST creates (agent runtime role, Lambda roles, …), and the bootstrap command below attaches it to the five CDK roles — including the CloudFormation execution role, which CDK would otherwise create with `AdministratorAccess`. Your Workshop IDE role is only allowed to create CDK roles that carry this boundary, so the two settings are not optional.

## Bootstrap and deploy

Install CDK dependencies:

:::code{showCopyAction=true showLineNumbers=false language=bash}
cd /workshop/fast-agent/infra-cdk
# `npm ci` installs the exact versions from FAST v0.4.1's committed
# package-lock.json (reproducible, supply-chain-safe) instead of
# re-resolving ranges like `npm install` would.
npm ci
:::

::alert[**Expected npm output.** `npm ci` prints `npm warn deprecated` lines and an audit summary; both come from FAST's upstream lockfile. The lab pins FAST v0.4.1 for reproducibility, so do **not** run `npm audit fix` or `npm audit fix --force` during the lab: either one rewrites the pinned manifests and can break CDK compatibility, and `npx cdk deploy` can then fail with `Cloud assembly schema version mismatch`. Maintainers must assess build-tool and frontend advisories separately and provide tested updates. If you already ran an audit fix here, restore the pinned files with `git -C /workshop/fast-agent checkout -- infra-cdk/package.json infra-cdk/package-lock.json` and re-run the block above. `deploy-frontend.py` later prints its own npm summary for `frontend/`, and the same advice applies there: if you ran an audit fix in that directory, restore `frontend/package.json` and `frontend/package-lock.json` the same way (this discards any local edits to those manifests), run `(cd /workshop/fast-agent/frontend && npm ci --no-fund)` so the installed packages match the restored lockfile again, and re-run the **Deploy the frontend** step.]{type="info"}

Verify `node_modules/` was populated and the CDK CLI is on PATH:

:::code{showCopyAction=true showLineNumbers=false language=bash}
test -d node_modules && npx cdk --version
:::

Expected: a single line like `2.x.y (build ...)`. If `node_modules/` is missing or `npx cdk --version` errors out, re-run `npm ci`.

Bootstrap CDK in your account (only needed once per account/region). Use `npx cdk` so the deploy uses the project-local CDK CLI (matching `aws-cdk-lib` in `node_modules/`) rather than any older globally-installed `cdk`, pass the workshop permissions boundary, and point `--template` at the bootstrap template the workshop ships. That file is the CDK CLI's own template with one change: every one of the five bootstrap roles carries the boundary, not only the CloudFormation execution role. The stock template leaves the file-publishing, image-publishing, lookup and deployment roles unbounded, and your IDE role is only allowed to create CDK roles that carry the boundary, so the stock bootstrap fails on `FilePublishingRole` with `AccessDenied`.

:::code{showCopyAction=true showLineNumbers=false language=bash}
npx cdk bootstrap \
  --template /workshop/source/module-4b-fast/cdk-bootstrap-template.yaml \
  --custom-permissions-boundary workshop-permissions-boundary
:::

Verify the bootstrap stack reached `CREATE_COMPLETE` (or already existed):

:::code{showCopyAction=true showLineNumbers=false language=bash}
aws cloudformation describe-stacks --stack-name CDKToolkit \
  --query "Stacks[0].StackStatus" --output text --region $(aws configure get region)
:::

Expected output: `CREATE_COMPLETE` or `UPDATE_COMPLETE`. If the command errors with `Stack with id CDKToolkit does not exist`, the bootstrap did not complete — re-run the `npx cdk bootstrap` command above. If it fails with `AccessDenied` on `iam:CreateRole`, either the `--custom-permissions-boundary` flag or the `--template` flag was left off: the IDE role may only create CDK roles that carry the boundary, and only the shipped template puts it on all five.

Confirm the CloudFormation execution role CDK will deploy with is bounded (the policy name should end the ARN):

:::code{showCopyAction=true showLineNumbers=false language=bash}
aws iam get-role --role-name "cdk-hnb659fds-cfn-exec-role-$(aws sts get-caller-identity --query Account --output text)-$(aws configure get region)" \
  --query Role.PermissionsBoundary.PermissionsBoundaryArn --output text
:::

Expected output: `arn:aws:iam::<account>:policy/workshop-permissions-boundary`.

Authenticate Docker with ECR (required to push the agent container):

:::code{showCopyAction=true showLineNumbers=false language=bash}
ACCOUNT_ID=$(aws sts get-caller-identity --query Account --output text)
REGION=$(aws configure get region)
echo '{}' > ~/.docker/config.json
aws ecr get-login-password --region $REGION | docker login --username AWS --password-stdin ${ACCOUNT_ID}.dkr.ecr.${REGION}.amazonaws.com
:::

You should see `Login Succeeded` on the last line. If instead you see `Error saving credentials` or a permission error, confirm the Docker daemon is running (`docker info`) and retry.

::alert[If using Finch instead of Docker, run `export CDK_DOCKER=finch` in your terminal before deploying.]{type="info"}

FAST's CDK stack **owns** the `/FAST-stack/gateway_url` SSM parameter, and the *Connect to Tools Gateway* pages later overwrite it and create `/FAST-stack/gateway_credential_provider` with `put-parameter`. An overwritten parameter survives `cdk destroy`, so if this account has ever deployed and torn down FAST-stack, those parameters can still be sitting there unmanaged — and CloudFormation then refuses to recreate the stack. Clear any orphans first (this is a no-op if FAST-stack already exists, because the parameters are legitimately in use then):

:::code{showCopyAction=true showLineNumbers=false language=bash}
if ! aws cloudformation describe-stacks --stack-name FAST-stack >/dev/null 2>&1; then
  for p in gateway_url gateway_credential_provider; do
    aws ssm delete-parameter --name "/FAST-stack/${p}" >/dev/null 2>&1 \
      && echo "Removed orphaned SSM parameter /FAST-stack/${p}"
  done
  echo "Preflight complete."
else
  echo "FAST-stack exists — leaving its SSM parameters alone."
fi
:::

Deploy the stack:

:::code{showCopyAction=true showLineNumbers=false language=bash}
npx cdk deploy --require-approval never
:::

Confirm the stack carries the workshop tag (the Cognito steps later depend on it):

:::code{showCopyAction=true showLineNumbers=false language=bash}
aws cloudformation describe-stacks --stack-name FAST-stack \
  --query "Stacks[0].Tags[?Key=='Workshop'].Value" --output text --region $(aws configure get region)
:::

Expected output: `AgentCore-Platform`. If it is empty, re-run the **Tag the FAST stacks** step and deploy again.

::alert[The deployment takes approximately 5–10 minutes. CDK builds the agent container, pushes it to ECR, creates the Cognito User Pool, provisions AgentCore Runtime, Memory, and Gateway.]{type="info"}

::alert[If the deploy fails with `Validation failure detected. See the operation's FAILED event for details.`, CloudFormation is hiding the real reason. `describe-stack-events` will not show it — ask for the validation events instead: `aws cloudformation describe-events --stack-name FAST-stack --filters FailedEvents=true --query "OperationEvents[?EventType=='VALIDATION_ERROR'].[ResourceType,LogicalResourceId,ValidationStatusReason]" --output table`. A `NAME_CONFLICT_VALIDATION` result names the exact leftover resource to delete before retrying.]{type="warning"}

You should see output ending with:

```text
 ✅ FAST-stack

Outputs:
FAST-stack.AmplifyUrl = https://main.xxxxxxxxxx.amplifyapp.com
FAST-stack.CognitoUserPoolId = us-west-2_xxxxxxxxx
FAST-stack.RuntimeArn = arn:aws:bedrock-agentcore:...
...
```

## Deploy the frontend

Return to the repository root and deploy the React frontend to Amplify:

:::code{showCopyAction=true showLineNumbers=false language=bash}
cd /workshop/fast-agent
python3 scripts/deploy-frontend.py
:::

The output will include the application URL:

```text
ℹ App URL: https://main.xxxxxxxxxx.amplifyapp.com
```

Note the App URL — you will open this in your browser after creating a user.

## Create a Cognito user

Create a user so you can log in to the frontend:

:::code{showCopyAction=true showLineNumbers=false language=bash}
REGION=$(aws configure get region)

USER_POOL_ID=$(aws cloudformation describe-stacks \
  --stack-name FAST-stack \
  --query "Stacks[0].Outputs[?OutputKey=='CognitoUserPoolId'].OutputValue" \
  --output text --region $REGION)

# Generate a random temporary password that satisfies Cognito's default policy
# (>=8 chars, upper + lower + number + symbol). You will rotate it on first
# login — this just avoids shipping a well-known hardcoded value.
# Single-quote the literal suffix so bash does not try history-expand `!`.
TEMP_PASSWORD="$(openssl rand -base64 18 | tr -d '/+=')"'!Aa1'

if aws cognito-idp admin-create-user \
     --user-pool-id $USER_POOL_ID \
     --username workshop@example.com \
     --temporary-password "$TEMP_PASSWORD" \
     --user-attributes Name=email,Value=workshop@example.com Name=email_verified,Value=true \
     --region $REGION > /dev/null 2> /tmp/create-user.err; then
  echo "Created user workshop@example.com"
  CREATED=yes
elif grep -q UsernameExistsException /tmp/create-user.err; then
  # Re-running this block generates a fresh $TEMP_PASSWORD. Without this branch
  # the block would fail here and still write that new password to the file
  # below, leaving you with a credential that was never applied to the user.
  aws cognito-idp admin-set-user-password \
    --user-pool-id $USER_POOL_ID \
    --username workshop@example.com \
    --password "$TEMP_PASSWORD" \
    --region $REGION
  echo "User workshop@example.com already existed — temporary password reset"
  CREATED=yes
else
  cat /tmp/create-user.err >&2
  CREATED=no
fi

if [ "$CREATED" = "yes" ]; then
  # Save the password to a 0600 file rather than echoing it. `echo` would put a
  # live credential in your terminal scrollback and shell history; a file you
  # `cat` on demand keeps it out of both and survives opening a new terminal.
  #
  # The `umask` is confined to a subshell on purpose. A bare `umask 077` here
  # would persist for the rest of this terminal, and CDK creates the directories
  # it stages into with `mkdir` — so the next `cdk deploy` would stage the whole
  # build context with mode-0700 directories, `COPY` would preserve them, and the
  # container (which runs as a non-root user) could no longer traverse them. The
  # agent then dies at import and the runtime answers HTTP 424.
  ( umask 077
    printf 'username=workshop@example.com\npassword=%s\n' "$TEMP_PASSWORD" \
      > /workshop/.fast-agent-login )

  echo ""
  echo "Temporary password set. You will change it on first login."
  echo "Read it with:  cat /workshop/.fast-agent-login"
fi
:::

::alert[`admin-set-user-password` without `--permanent` sets another *temporary* password, so the first-login prompt behaves the same whether the user was just created or already existed. If you had already chosen a permanent password in the frontend, re-running this block resets you to the temporary one in `/workshop/.fast-agent-login`.]{type="info"}

You will use these credentials to log in:

| Field | Value |
|-------|-------|
| Email | `workshop@example.com` |
| Temporary password | run `cat /workshop/.fast-agent-login` |

::alert[You will be prompted to set a new password on first login.]{type="info"}

## Test the baseline

Open the Amplify URL in your browser and log in. Send a test message:

> Search for flights from SFO to Tokyo for 2026-09-15

`cdk deploy` created FAST's own built-in gateway, and that is what `/FAST-stack/gateway_url` points at right now. It serves a single sample tool, `text_analysis_tool`, under the target `sample-tool-target`. The system prompt lists `search_flights` and the other travel tools, but this gateway does not serve them, so the agent cannot call them. The prompt's last rule tells the agent to say so plainly when a listed tool is unavailable, so the expected reply says that the flight tools are not available. The model may instead call the sample tool or the Code Interpreter, so the chat may also show a tool chip such as `gateway_sample-tool-target___text_analysis_tool` or `execute_python_securely`, or return an error. A `search_flights` chip would mean the model requested a tool the gateway never offered; that call would fail, typically with an unknown-tool error, so inspect its result.

Read the tool chips rather than the agent's prose: each chip names a tool the agent requested, not one that ran successfully. Click a chip to expand its arguments and result (FAST collapses them by default), and read the result to tell a successful call from an unknown-tool or authentication error. This shows the travel tools are listed in the system prompt but not connected to the gateway yet.

You will wire them in the **Connect to Tools Gateway** step. After that, the same request shows a chip named `gw_tg-workshop-flights-mcp___search_flights` (MCP path) or `gateway_tg-workshop-flights-mcp___search_flights` (AgentCore path): the second half of the name is the gateway target encoded in the tool name the agent requested (the expanded result or the trace shows whether it was reached and answered).

::alert[If the agent does not respond at all, check the AgentCore Runtime logs in CloudWatch under `/aws/bedrock-agentcore/runtimes/`.]{type="warning"}

## Notebook walkthrough (optional alternative)

> This notebook covers the same material as the CLI section above — follow *either* path, you do not need to do both.
>
> **How to run it:** open the notebook from the path below, then execute every cell top-to-bottom (click the cell and press `Shift+Enter`, or use the *Run All* button).
>
> **Kernel:** when VS Code prompts, pick **`Python 3 (workshop-fast)`** from the kernel picker. If you see `ModuleNotFoundError`, the wrong kernel is selected — switch it from the kernel name in the top-right.
>
> Navigate to `source/module-4b-fast/notebooks/` and open **`02-deploy-fast.ipynb`**.
