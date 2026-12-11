---
title: "Agent traces and sessions"
weight: 84
---

**Tracks 1 and 3.** Requires Module 4: the FAST agent is deployed and the [Keep prompts and responses on the spans](/module-4/deploy#keep-prompts-and-responses-on-the-spans) patch was applied before `cdk deploy`.

::alert[This step provides both a CLI walkthrough and a Jupyter notebook walkthrough. You can follow either approach, both achieve the same result.]{type="info"}

Module 4's observe page showed the agent's runtime logs and a trace in the GenAI Observability dashboard. Here you read a whole conversation the way Omni represents it: a session of traces, each trace a tree of spans for the model calls (through the LLM Gateway), the tool calls (through the AgentCore Gateway), Memory and the Code Interpreter, with the prompt and response text on the spans.

## Scenario: trace a request you made in the FAST UI

Start with a request of your own. In the FAST UI from [Run the agent](/module-4/run-the-agent), send the Test 3 prompt:

> Search for flights from SFO to Tokyo for 2026-09-20

Then open your space and choose **Agent sessions** (under *Agent observability*). The list shows each session's first input and last output, so find the row whose first input is that prompt and select it: the session shows its traces, one per turn, and the span table in Step 3 below tells you what to check in each span. If you sent earlier prompts in the same browser tab, they are in the same row, because the frontend keeps one session for the life of the page; look for the first prompt you sent there. If you want this prompt to start a new session, reload the FAST page before sending it. The FAST frontend generates a random session ID when the chat loads and never displays it, so there is no ID to search for. That is why the CLI walkthrough drives a conversation with a session ID you choose: step 5 reads that session ID and the agent's service name from the file the blocks below write, and step 6 relies on the online evaluation step 5 configures with that service name, so Step 1 is required even if you traced your UI request here.

## CLI walkthrough

### Step 1: Drive one conversation with a known session ID (required for steps 5 and 6)

The frontend generates its own session IDs and never shows them. To find your traces quickly, and to give step 5 a session it can name, send a three-turn conversation from the terminal with a session ID you choose. This is the same invocation path as Test 5 on the [Run the agent](/module-4/run-the-agent) page (throwaway Cognito user, access token, HTTPS POST):

:::code{showCopyAction=true showLineNumbers=false language=bash}
REGION="${AWS_REGION:-${AWS_DEFAULT_REGION:-$(aws configure get region 2>/dev/null || true)}}"
[ -n "$REGION" ] || { echo "Set AWS_REGION or configure a default AWS Region" >&2; exit 1; }
RUNTIME_ARN=$(aws ssm get-parameter --name /FAST-stack/runtime-arn \
  --query Parameter.Value --output text --region $REGION)
USER_POOL_ID=$(aws ssm get-parameter --name /FAST-stack/cognito-user-pool-id \
  --query Parameter.Value --output text --region $REGION)
CLIENT_ID=$(aws ssm get-parameter --name /FAST-stack/cognito-user-pool-client-id \
  --query Parameter.Value --output text --region $REGION)

SMOKE_USER="omni-$(openssl rand -hex 4)@example.com"
SMOKE_PASS="$(openssl rand -base64 18 | tr -d '/+=')"'!Aa1'
aws cognito-idp admin-create-user --user-pool-id $USER_POOL_ID \
  --username "$SMOKE_USER" --message-action SUPPRESS \
  --user-attributes Name=email,Value="$SMOKE_USER" Name=email_verified,Value=true \
  --region $REGION >/dev/null
aws cognito-idp admin-set-user-password --user-pool-id $USER_POOL_ID \
  --username "$SMOKE_USER" --password "$SMOKE_PASS" --permanent --region $REGION
ACCESS_TOKEN=$(aws cognito-idp initiate-auth --auth-flow USER_PASSWORD_AUTH \
  --client-id $CLIENT_ID \
  --auth-parameters USERNAME="$SMOKE_USER",PASSWORD="$SMOKE_PASS" \
  --query 'AuthenticationResult.AccessToken' --output text --region $REGION)

# One session, three turns. The ID must be at least 33 characters.
SESSION_ID="omni-$(openssl rand -hex 16)-session"
ENCODED_ARN=$(python3 -c "import urllib.parse,sys; print(urllib.parse.quote(sys.argv[1], safe=''))" "$RUNTIME_ARN")

ask() {
  local http
  http=$(curl -s -o /tmp/omni-turn.txt -w '%{http_code}' -X POST \
    "https://bedrock-agentcore.${REGION}.amazonaws.com/runtimes/${ENCODED_ARN}/invocations?qualifier=DEFAULT" \
    -H "Authorization: Bearer $ACCESS_TOKEN" \
    -H "Content-Type: application/json" \
    -H "X-Amzn-Bedrock-AgentCore-Runtime-Session-Id: $SESSION_ID" \
    -d "{\"prompt\": \"$1\", \"runtimeSessionId\": \"$SESSION_ID\"}")
  echo "HTTP $http  <- $1"
}
ask "Find flights from SFO to TYO on 2026-09-15"
ask "Which of those is cheapest, and find me a hotel in Tokyo for 3 nights from that date"
ask "Compare the total cost of the two cheapest flight and hotel combinations"

aws cognito-idp admin-delete-user --user-pool-id $USER_POOL_ID \
  --username "$SMOKE_USER" --region $REGION
echo "export OMNI_SESSION_ID=$SESSION_ID" >> ~/.workshop-omni.env
echo "Session: $SESSION_ID"
:::

Three `HTTP 200` lines, then the session ID. The third turn usually makes the agent run the Code Interpreter, which gives the trace a span type the first two turns do not have.

### Step 2: Confirm the spans landed, and learn the agent's service name

Spans reach the shared `aws/spans` log group within about a minute. This Logs Insights query lists the spans of your session in order, and extracts the OpenTelemetry service name that identifies the agent everywhere in Omni and in the evaluation configuration you create next:

:::code{showCopyAction=true showLineNumbers=false language=bash}
SERVICE_NAME=$(python3 - "$REGION" "$RUNTIME_ARN" "$SESSION_ID" <<'PY'
import json, os, re, subprocess, sys, time

region, runtime_arn, session_id = sys.argv[1:]
assert re.fullmatch(r"[a-z]{2}(?:-[a-z]+)+-\d", region)
assert re.fullmatch(r"[A-Za-z0-9_-]{33,256}", session_id)
assert re.fullmatch(rf"arn:aws:bedrock-agentcore:{re.escape(region)}:\d{{12}}:runtime/[A-Za-z0-9_-]+", runtime_arn)
deadline = time.monotonic() + 300

def aws(*arguments, text=False):
    remaining = deadline - time.monotonic()
    assert remaining > 0, "Span verification deadline"
    command = ["aws", *arguments, "--region", region, "--cli-connect-timeout", "5",
               "--cli-read-timeout", "10", "--no-cli-pager"]
    environment = os.environ.copy()
    environment["AWS_MAX_ATTEMPTS"] = "1"
    try:
        result = subprocess.run(command, capture_output=True, text=True, check=False,
                                timeout=min(20, remaining), env=environment)
    except (OSError, subprocess.TimeoutExpired):
        raise RuntimeError("Read-only AWS CLI request did not finish; saved state is unchanged") from None
    assert deadline > time.monotonic(), "Span verification deadline"
    assert len(result.stdout.encode()) <= 200_000 and len(result.stderr.encode()) <= 200_000
    if result.returncode:
        raise RuntimeError("Read-only AWS CLI request failed; saved state is unchanged")
    if text:
        return result.stdout.strip()
    try:
        return json.loads(result.stdout)
    except ValueError:
        raise RuntimeError("Read-only AWS CLI returned invalid JSON; saved state is unchanged") from None

runtime = aws("bedrock-agentcore-control", "get-agent-runtime",
    "--agent-runtime-id", runtime_arn.rsplit("/", 1)[-1], "--output", "json",
    "--query", "{agentRuntimeArn:agentRuntimeArn,agentRuntimeName:agentRuntimeName,status:status}")
assert runtime["agentRuntimeArn"] == runtime_arn and runtime["status"] == "READY"
assert re.fullmatch(r"[A-Za-z][A-Za-z0-9_]*", runtime["agentRuntimeName"])
expected_service = runtime["agentRuntimeName"] + ".DEFAULT"
query = (
    "fields @timestamp, name, traceId, resource.attributes.service.name as service"
    f' | filter attributes.session.id = "{session_id}"'
    " | filter ispresent(scope.name) and ispresent(spanId)"
    " | sort @timestamp asc | limit 200"
)
verified = False
for _ in range(15):
    if time.monotonic() >= deadline:
        break
    identifier = aws("logs", "start-query", "--log-group-names", "aws/spans",
        "--start-time", str(int(time.time())-1800), "--end-time", str(int(time.time())+300),
        "--query-string", query, "--query", "queryId", "--output", "text", text=True)
    assert re.fullmatch(r"[A-Za-z0-9-]{1,128}", identifier)
    for _ in range(30):
        if time.monotonic() >= deadline:
            break
        result = aws("logs", "get-query-results", "--query-id", identifier, "--output", "json")
        assert result["status"] not in {"Failed", "Cancelled", "Timeout", "Unknown"}
        if result["status"] == "Complete":
            assert len(result["results"]) <= 200
            spans = [{field["field"]: field["value"] for field in row} for row in result["results"]]
            services = {span["service"] for span in spans if span.get("service")}
            roots = {span["traceId"] for span in spans if span.get("traceId")
                     and str(span.get("name", "")).startswith("invoke_agent")
                     and span.get("service") == expected_service}
            if services == {expected_service} and len(roots) >= 3:
                print(f"{len(spans)} spans and {len(roots)} Runtime traces verified", file=sys.stderr)
                verified = True
            break
        time.sleep(2)
    if verified:
        break
    time.sleep(min(10, max(0, deadline-time.monotonic())))
assert verified, "Current Runtime spans did not arrive within five minutes; saved state is unchanged"
print(expected_service)
PY
) || { echo "Current Runtime spans not verified; saved service state is unchanged" >&2; exit 1; }
[ -n "$SERVICE_NAME" ] || { echo "No verified current service name" >&2; exit 1; }
echo "export OMNI_SERVICE_NAME=$SERVICE_NAME" >> ~/.workshop-omni.env
:::

Expect a few dozen spans across three traces. Span names include `invoke_agent`, the model calls (`chat`), the Gateway tool calls (`execute_tool ...`) and, on the third turn, the Code Interpreter. The service name looks like `FAST_stack_FASTAgent.DEFAULT`: the runtime name and its endpoint. The query retries for up to five minutes until at least three Runtime traces match the deployed runtime's service name. It writes `OMNI_SERVICE_NAME` only after that proof. If verification times out, saved state stays unchanged; inspect the Module 4 span patch and runtime logging configuration before retrying this query block.

### Step 3: Read the trace in Omni

Open your space and choose **Agent traces** (under *Agent observability*). Search for your `SESSION_ID` and open one of its traces. The header gives the whole-turn picture — session ID, status (`OK`, or `Fault` when a tool call failed), span count, duration, tokens and the agent's service name — and the **Timeline** tab shows the span tree; **Span view** on the right opens any span's input/output and attributes.

![An agent trace in Omni: the invoke_agent root with event-loop, model, gateway tool, memory and code interpreter spans](/static/img/module-5/omni-agent-trace.png)

Read the tree top to bottom and match it to the platform you built:

| Span | What to check |
|------|---------------|
| `invoke_agent travel_agent` root | One trace per turn; the session ID and user ID from `trace_attributes` in `travel_agent.py` are on it |
| `execute_event_loop_cycle` | One Strands reasoning cycle; a turn that calls tools has several, nested |
| `chat` (with its `POST`) and `gen_ai.*` attributes, `server.address` = the LLM Gateway URL | Each model call's `server.address` is Module 2's gateway and its status is OK, with the prompt and response text attached (the Module 4 patch); the token count sits on the span |
| `execute_tool gateway_tg-workshop-…` → `mcp tools/call tg-workshop-…` | The agent's tool call and, nested under it, the runtime's client-side span for the MCP request it sent to the AgentCore Gateway (every span in this tree carries the runtime's service name, so this is the call as the agent saw it, not the Gateway's own span); latency and status per tool, and a `Fault` marker when the tool returned an error |
| `Bedrock AgentCore.CreateEvent` | The session manager stored a turn in AgentCore Memory; check the span completed without error |
| `execute_tool execute_python_securely` → `Bedrock AgentCore.StartCodeInterpreterSession` / `InvokeCodeInterpreter` (third turn) | The Code Interpreter sandbox ran: check its status and result; usually the longest tool span in the trace |

Choose **Agent sessions** to see the three traces as one conversation, and **Agent topology** to see the agent, the gateway and the tools as a graph derived from these spans. Open **Agent overview** for the agent's headline numbers — evaluations, sessions, traces, total tokens, error rate and average latency — with charts over time (tokens, failed traces, latency, volume) and an Omni-generated latency-percentile table. Token usage is the number that drives cost.

![Agent overview: evaluations, sessions, traces, tokens, error rate and latency, with the latency-percentile table](/static/img/module-5/omni-agent-dashboard.png)

## What you observed

The GenAI Observability dashboard from Module 4 and Omni read the same spans. The difference is who they serve: the console dashboard gives prebuilt per-service views; the Omni space puts agent telemetry next to the platform telemetry from step 3, in one identity model, and is where evaluation scores attach to traces in the next step.

---

## Notebook walkthrough (optional alternative)

> This notebook (05-agent-traces.ipynb) drives the same three-turn conversation and runs the same Logs Insights query from Python. Follow *either* path.
>
> **How to run it:** open the notebook from the path below, then execute every cell top-to-bottom (click the cell and press `Shift+Enter`, or use the *Run All* button).
>
> **Kernel:** when VS Code prompts, pick **`Python 3 (workshop)`** from the kernel picker.
>
> Navigate to `source/module-5-omni/notebooks/` and open **`05-agent-traces.ipynb`**.
