"""Run the shipped browser script with isolated storage and a mocked fetch sink."""

import json
import shutil
import subprocess
from pathlib import Path

import pytest


PAGE = Path(__file__).resolve().parents[2] / "connectors/authorize-spa/index.html"
NODE_SCRIPT = r"""
const fs = require("node:fs");
const vm = require("node:vm");
const { webcrypto, createHash } = require("node:crypto");
const input = JSON.parse(fs.readFileSync(0, "utf8"));
const html = fs.readFileSync(process.argv[1], "utf8");
let script = html.split('<script type="module">')[1].split("</script>")[0];
script = script.replace(/main\(\)\.catch\([^\n]+/, "globalThis.runMain = main;");
const store = (initial) => {
  const data = new Map(Object.entries(initial || {}));
  return { getItem: k => data.has(k) ? data.get(k) : null,
    setItem: (k, v) => data.set(k, String(v)), removeItem: k => data.delete(k),
    snapshot: () => Object.fromEntries(data) };
};
const sessionStorage = store(input.storage);
const localStorage = store({ auth_provider: "jira" });
const exchanges = [];
const probes = [];
const elements = new Map();
const cfg = { providers: { jira: { probeTool: "jira__read" } }, userPoolClientId: "synthetic-client",
  cognitoLoginDomain: "https://synthetic-login.invalid", redirectUri: "https://synthetic-spa.invalid",
  gatewayUrl: "https://synthetic-gateway.invalid" };
class Clock extends Date { static now() { return input.now; } }
const context = {
  sessionStorage, localStorage, URL, URLSearchParams, TextEncoder, crypto: webcrypto, Date: Clock,
  btoa: value => Buffer.from(value, "binary").toString("base64"),
  atob: value => Buffer.from(value, "base64").toString("binary"),
  window: { location: { href: cfg.redirectUri + input.query }, history: { replaceState() {} } },
  document: { getElementById(id) {
    if (!elements.has(id)) elements.set(id, { textContent: "", className: "" });
    return elements.get(id);
  }},
  fetch: async (url, options) => {
    if (url === "./config.json") return { json: async () => cfg };
    if (url === cfg.cognitoLoginDomain + "/oauth2/token") {
      exchanges.push({ body: Object.fromEntries(options.body),
        transactionConsumedBeforeDispatch: sessionStorage.getItem("oauth_transaction") === null });
      if (input.acceptExchange) {
        const token = "synthetic." + Buffer.from(JSON.stringify({
          exp: input.now / 1000 + 600, email: "synthetic-user",
        })).toString("base64") + ".synthetic";
        return { ok: true, json: async () => ({ access_token: token, id_token: token }) };
      }
      return { ok: false, text: async () => "synthetic exchange declined" };
    }
    if (url === cfg.gatewayUrl && input.acceptExchange) {
      probes.push({ body: JSON.parse(options.body),
        usesInstalledAccessToken: options.headers.Authorization === "Bearer " + localStorage.getItem("access_token") });
      return { json: async () => ({ result: { isError: false } }) };
    }
    throw new Error("Unexpected fetch destination");
  },
};
vm.createContext(context);
vm.runInContext(script, context);
(async () => {
  const errors = [];
  for (let i = 0; i < (input.runs || 1); i++) {
    try { await context.runMain(); } catch (error) { errors.push(error.message); }
  }
  const pending = sessionStorage.getItem("oauth_transaction");
  const redirect = context.window.location.href;
  let challengeMatches = null;
  if (!input.query && pending) {
    const transaction = JSON.parse(pending);
    challengeMatches = createHash("sha256").update(transaction.verifier).digest("base64url")
      === new URL(redirect).searchParams.get("code_challenge");
  }
  console.log(JSON.stringify({ errors, exchanges, probes, storage: sessionStorage.snapshot(),
    local: localStorage.snapshot(), redirect, challengeMatches }));
})().catch(error => { console.error(error); process.exitCode = 1; });
"""
NOW = 1_800_000
STATE = "s" * 43
VERIFIER = "v" * 43


def run(query, pending=None, *, storage=None, runs=1, accept_exchange=False):
    node = shutil.which("node")
    assert node, "Node.js is required to execute the shipped browser script regression"
    stored = dict(storage or {})
    if pending is not None:
        stored["oauth_transaction"] = json.dumps(pending)
    result = subprocess.run(
        [node, "-e", NODE_SCRIPT, str(PAGE)],
        input=json.dumps({"query": query, "storage": stored, "now": NOW, "runs": runs, "acceptExchange": accept_exchange}),
        text=True, capture_output=True, timeout=10, check=True,
    )
    return json.loads(result.stdout)


def transaction(**changes):
    return {"state": STATE, "provider": "jira", "verifier": VERIFIER, "createdAt": NOW - 1_000, **changes}


@pytest.mark.parametrize("query,pending,storage", [
    ("?code=unsolicited&state=" + STATE, None, {"pkce_verifier": VERIFIER}),
    ("?code=unsolicited", transaction(), {}),
    ("?code=unsolicited&state=foreign", transaction(), {}),
    ("?code=unsolicited&state=" + STATE, transaction(createdAt=NOW - 600_001), {}),
    ("?code=unsolicited&state=" + STATE, transaction(createdAt=NOW + 1), {}),
    ("?code=unsolicited&state=" + STATE, transaction(createdAt="1799000"), {}),
    ("?code=unsolicited&state=" + STATE, transaction(verifier=""), {}),
    ("?code=unsolicited&state=" + STATE, transaction(verifier=" " * 43), {}),
    ("?code=unsolicited&state=" + STATE, transaction(verifier="v" * 129), {}),
    ("?code=unsolicited&state=" + STATE, transaction(provider="foreign"), {}),
    ("?code=unsolicited&state=" + STATE, transaction(state="predictable-provider"), {}),
    ("?code=&state=" + STATE, transaction(), {}),
    ("?code=a&code=b&state=" + STATE, transaction(), {}),
    ("?code=a&state=" + STATE + "&state=foreign", transaction(), {}),
    ("?code=a&state=" + STATE, None, {"oauth_transaction": "{malformed"}),
])
def test_hostile_missing_or_stale_transaction_never_dispatches_exchange(query, pending, storage):
    result = run(query, pending, storage=storage)
    assert result["exchanges"] == []
    assert result["errors"]
    assert "access_token" not in result["local"]
    assert "id_token" not in result["local"]


def test_valid_transaction_is_consumed_before_exchange_and_cannot_be_replayed():
    result = run("?code=synthetic-code&state=" + STATE, transaction(), runs=2)
    assert len(result["exchanges"]) == 1
    exchange = result["exchanges"][0]
    assert exchange["transactionConsumedBeforeDispatch"]
    assert exchange["body"]["code_verifier"] == VERIFIER
    assert exchange["body"]["redirect_uri"] == "https://synthetic-spa.invalid"
    assert exchange["body"]["client_id"] == "synthetic-client"
    assert "oauth_transaction" not in result["storage"]
    assert result["errors"] == ["Sign-in transaction missing or expired. Start again."]


def test_legitimate_login_creates_random_tab_local_state_bound_to_pkce_and_provider():
    from urllib.parse import parse_qs, urlsplit
    first, second = run(""), run("")
    for result in [first, second]:
        pending = json.loads(result["storage"]["oauth_transaction"])
        query = parse_qs(urlsplit(result["redirect"]).query)
        assert result["errors"] == []
        assert pending["provider"] == "jira"
        assert pending["createdAt"] == NOW
        assert len(pending["state"]) == 43
        assert len(pending["verifier"]) == 43
        assert query["state"] == [pending["state"]]
        assert query["code_challenge_method"] == ["S256"]
        assert result["challengeMatches"]
        assert "pkce_verifier" not in result["storage"]
    assert first["storage"]["oauth_transaction"] != second["storage"]["oauth_transaction"]


def test_bound_successful_exchange_preserves_the_gateway_probe():
    result = run("?code=synthetic-code&state=" + STATE, transaction(), accept_exchange=True)
    assert result["errors"] == []
    assert len(result["exchanges"]) == 1
    assert result["exchanges"][0]["transactionConsumedBeforeDispatch"]
    assert len(result["probes"]) == 1
    assert result["probes"][0]["usesInstalledAccessToken"]
    assert result["probes"][0]["body"]["params"]["name"] == "jira__read"
    assert "access_token" in result["local"] and "id_token" in result["local"]
    assert "oauth_transaction" not in result["storage"]
