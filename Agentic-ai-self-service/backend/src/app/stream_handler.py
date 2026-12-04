"""Lambda *response-streaming* entrypoint for long-running runtime tests.

Bug 157: ``POST /api/test-runtime[-stream]`` routes through API Gateway HTTP
API, which imposes a hard 30s integration timeout. Tool-heavy agents that run
longer than 30s time out at the *transport* even though the agent completes
server-side. API Gateway + Lambda (Mangum) also cannot truly stream — the whole
response is buffered before delivery.

This module is a SEPARATE Lambda entry point fronted by a **Lambda Function URL**.
It escapes the 30s cap: the function timeout is 900s and, measured live
2026-09-20, a signed request returned HTTP 200 after 240.6s. The same SSE wire
format the API-GW ``/api/test-runtime-stream`` path emits is reused so the
existing frontend SSE parser works unchanged:
``data: {"type":"token"|"done"|"error", ...}\\n\\n``.

**The URL's InvokeMode is BUFFERED, and delivery is NOT incremental.** This
module was written for ``RESPONSE_STREAM``, on the assumption that the runtime
would invoke ``lambda_handler(event, response_stream, context)`` with a writable
stream. On a **managed python3.12 runtime it never does** — response streaming is
a Node.js managed-runtime feature — so ``lambda_handler`` always falls through to
its buffered ``handler()``. Under RESPONSE_STREAM a Function URL does not unwrap
that buffered ``{statusCode, headers, body}`` envelope, so the client received the
envelope's JSON as the body and an SSE parser found zero frames, while the
response still carried HTTP 200 and ``Content-Type: text/event-stream``. Under
BUFFERED the envelope is unwrapped exactly as API Gateway unwraps it. See
``infra/stacks/platform/lambdas.py`` (``build_stream_lambda``) for the full
measurement, and ``backend/tests/test_stream_url_delivers_parseable_sse.py`` for
the guard that ties the two together.

SECURITY: the Function URL uses ``auth_type=AWS_IAM`` (a public ``NONE`` URL is
forbidden in this org — see ``_sigv4_caller``). Under AWS_IAM the caller must
SigV4-sign and SigV4 occupies the ``Authorization`` header, so a Cognito bearer
cannot travel with it: measured live, a request carrying a VALID Cognito access
token and no signature is rejected by AWS with HTTP 403 before this module runs.
The Cognito path below is therefore the FALLBACK branch — for a ``NONE`` URL and
for local tests — not a second gate in front of the deployed URL. It is kept
because it is the path that lights up the moment a Cognito Identity Pool fronts
the SPA. We replicate the API-GW Cognito JWT authorizer minimally and WITHOUT
third-party libraries:

  * fetch + cache the pool's JWKS,
  * verify the RS256 signature with a pure-stdlib RSA PKCS#1 v1.5 check,
  * verify ``iss`` (issuer), ``token_use == "access"``, ``client_id``
    (Cognito access tokens carry ``client_id``, not ``aud``), and ``exp``,
  * extract ``sub`` for tenant isolation.

This is NOT an unauthenticated invoke endpoint. A request without a valid
Cognito access token for our pool/client gets a 401 SSE error and no invoke.

Tenant isolation mirrors the delete/test handlers: the caller's ``sub`` must
match the deployment record's ``user_id`` (legacy ``user_id=None`` records stay
accessible), otherwise we return the same opaque "Runtime not found" the sync
path returns (404-equivalent over SSE).
"""

# Platform OTEL bootstrap — MUST be first import. See lambda_handler.py.
import base64
import hashlib
import json
import logging
import os
import re
import time
import urllib.request

import boto3

import app.services._otel_platform  # noqa: F401

# Reuse the exact resolver + parser the API-GW path uses so the two stay in
# lockstep (same ARN construction, same response-body parsing).
from app.deployment_handler import (
    _deployment_target_event,
    _parse_response_body,
    _runtime_payload,
    _scan_for_runtime,
)
from app.services import step_clients
from app.services.budget_store import (
    BudgetExceeded,
    get_budget_store,
)
from app.services.config import load_config
from app.services.delegated_identity import deployment_requires_obo
from app.services.deployment_state_store import DeploymentStateStore
from app.services.harness_deployer import invoke_harness
from app.services.invocation_identity import InvocationIdentityError, memory_invocation_identity
from app.services.production_safety import is_production_like_environment
from app.services.runtime_invocation import parse_tool_receipts, runtime_deployment_is_owned

logger = logging.getLogger(__name__)

config = load_config()

DEPLOYMENT_TABLE_NAME = os.environ.get(
    "DEPLOYMENTS_TABLE_NAME",
    os.environ.get("DEPLOYMENT_TABLE_NAME", "AgentCoreDeployments"),
)

# Cognito JWT verification config (injected by the CDK stack from the same
# user pool / client the API-GW HttpJwtAuthorizer uses).
COGNITO_USER_POOL_ID = os.environ.get("COGNITO_USER_POOL_ID", "")
COGNITO_CLIENT_ID = os.environ.get("COGNITO_CLIENT_ID", "")
COGNITO_REGION = os.environ.get("COGNITO_REGION", config.aws_region)


# ---------------------------------------------------------------------------
# Deployment state store (lazy-initialised, mirrors deployment_handler)
# ---------------------------------------------------------------------------

_state_store: DeploymentStateStore | None = None


def _get_state_store() -> DeploymentStateStore:
    global _state_store
    if _state_store is None:
        _state_store = DeploymentStateStore(
            table_name=DEPLOYMENT_TABLE_NAME,
            region=config.aws_region,
        )
    return _state_store


# ---------------------------------------------------------------------------
# Minimal, dependency-free Cognito access-token verification
# ---------------------------------------------------------------------------

_JWKS_CACHE: dict = {"keys": None, "fetched_at": 0.0}
_JWKS_TTL_SECONDS = 3600


def _issuer() -> str:
    return f"https://cognito-idp.{COGNITO_REGION}.amazonaws.com/{COGNITO_USER_POOL_ID}"


def _b64url_decode(data: str) -> bytes:
    """URL-safe base64 decode with padding restored."""
    padding = "=" * (-len(data) % 4)
    return base64.urlsafe_b64decode(data + padding)


def _b64url_to_int(data: str) -> int:
    return int.from_bytes(_b64url_decode(data), "big")


def _fetch_jwks() -> list:
    """Fetch + cache the pool JWKS (rotated rarely; 1h TTL is safe)."""
    now = time.time()
    if _JWKS_CACHE["keys"] is not None and (now - _JWKS_CACHE["fetched_at"]) < _JWKS_TTL_SECONDS:
        return _JWKS_CACHE["keys"]
    url = f"{_issuer()}/.well-known/jwks.json"
    # The URL is the service-constructed HTTPS Cognito discovery endpoint above.
    with urllib.request.urlopen(url, timeout=5) as resp:  # nosec B310
        body = json.loads(resp.read().decode("utf-8"))
    keys = body.get("keys", [])
    _JWKS_CACHE["keys"] = keys
    _JWKS_CACHE["fetched_at"] = now
    return keys


# ASN.1 DigestInfo prefix for SHA-256 (RFC 8017 / PKCS#1 v1.5 EMSA-PKCS1-v1_5).
_SHA256_DIGEST_INFO = bytes.fromhex("3031300d060960864801650304020105000420")


def _rsa_pkcs1v15_verify(n: int, e: int, message: bytes, signature: bytes) -> bool:
    """Verify an RS256 signature using only stdlib (RSA modexp + manual padding).

    Avoids pulling in PyJWT / python-jose / cryptography (none are bundled in the
    Lambda asset). Reconstructs the expected EMSA-PKCS1-v1_5 encoded message and
    compares it to RSA^e(signature) mod n.
    """
    k = (n.bit_length() + 7) // 8
    if len(signature) != k:
        return False
    sig_int = int.from_bytes(signature, "big")
    if sig_int >= n:
        return False
    em_int = pow(sig_int, e, n)
    em = em_int.to_bytes(k, "big")

    digest = hashlib.sha256(message).digest()
    t = _SHA256_DIGEST_INFO + digest
    # EM = 0x00 || 0x01 || PS (0xff...) || 0x00 || T  where PS >= 8 bytes.
    ps_len = k - len(t) - 3
    if ps_len < 8:
        return False
    expected = b"\x00\x01" + (b"\xff" * ps_len) + b"\x00" + t
    # Constant-time compare.
    return hashlib.sha256(em).digest() == hashlib.sha256(expected).digest()


class _AuthError(Exception):
    """Raised when the bearer token is missing or invalid."""


def _extract_bearer(event: dict) -> str:
    """The caller's bearer token, or ``""`` when the Authorization header is not one.

    F-28: this used to return ANY non-bearer header value whole, so on the SigV4 path the
    ``AWS4-HMAC-SHA256 Credential=..., SignedHeaders=..., Signature=...`` string could be
    mistaken for a user credential. Only ``Bearer <token>`` -- or a bare JWT (three
    dot-separated segments, no whitespace) -- is a token.
    """
    headers = event.get("headers") or {}
    # Function URL lowercases header names, but be defensive.
    auth = (headers.get("authorization") or headers.get("Authorization") or "").strip()
    if auth.lower().startswith("bearer "):
        return auth[7:].strip()
    if auth and not any(ch.isspace() for ch in auth) and auth.count(".") == 2:
        return auth
    return ""


def _verify_cognito_token(token: str) -> str:
    """Verify a Cognito ACCESS token and return its ``sub``.

    Raises ``_AuthError`` on any failure. Checks signature (RS256 against the
    pool JWKS), issuer, token_use, client_id, and expiry.
    """
    if not token:
        raise _AuthError("missing bearer token")
    if not COGNITO_USER_POOL_ID or not COGNITO_CLIENT_ID:
        # Fail closed: if the stack didn't wire the pool, never allow invoke.
        raise _AuthError("token verification not configured")

    parts = token.split(".")
    if len(parts) != 3:
        raise _AuthError("malformed token")
    header_b64, payload_b64, sig_b64 = parts
    try:
        header = json.loads(_b64url_decode(header_b64))
        claims = json.loads(_b64url_decode(payload_b64))
        signature = _b64url_decode(sig_b64)
    except Exception as exc:  # noqa: BLE001
        raise _AuthError(f"unparseable token: {exc}") from exc

    if header.get("alg") != "RS256":
        raise _AuthError("unexpected alg")
    kid = header.get("kid")
    if not kid:
        raise _AuthError("missing kid")

    # Find the matching JWK (refresh cache once on miss in case of rotation).
    jwk = next((k for k in _fetch_jwks() if k.get("kid") == kid), None)
    if jwk is None:
        _JWKS_CACHE["keys"] = None
        jwk = next((k for k in _fetch_jwks() if k.get("kid") == kid), None)
    if jwk is None:
        raise _AuthError("unknown signing key")

    n = _b64url_to_int(jwk["n"])
    e = _b64url_to_int(jwk["e"])
    signing_input = f"{header_b64}.{payload_b64}".encode("ascii")
    if not _rsa_pkcs1v15_verify(n, e, signing_input, signature):
        raise _AuthError("bad signature")

    # Claim checks (Cognito access tokens use token_use=access + client_id).
    if claims.get("iss") != _issuer():
        raise _AuthError("bad issuer")
    if claims.get("token_use") != "access":
        raise _AuthError("not an access token")
    if claims.get("client_id") != COGNITO_CLIENT_ID:
        raise _AuthError("bad client_id")
    if float(claims.get("exp", 0)) < time.time():
        raise _AuthError("token expired")

    sub = claims.get("sub")
    if not sub:
        raise _AuthError("missing sub")
    return sub


def _sigv4_caller(event: dict) -> str:
    """Return the IAM caller identity when the Function URL is AWS_IAM-authed.

    Bug 147: the Function URL uses ``AuthType=AWS_IAM`` (a public ``NONE`` URL is
    forbidden in this org — Palisade/Epoxy auto-mitigate world-accessible
    Lambdas). With AWS_IAM the caller MUST SigV4-sign, and SigV4 occupies the
    ``Authorization`` header — so the request is ALREADY authenticated by IAM
    before the handler runs, and there is no room for a separate Cognito bearer
    in the same header. AWS injects the verified caller into
    ``requestContext.authorizer.iam`` (userId / arn). We use that as the caller
    identity. This makes the streaming path actually usable for SigV4 callers
    (e.g. a browser via a Cognito Identity Pool, or a signed backend/test client)
    instead of dead-on-arrival. Returns "" when no IAM context is present (e.g. a
    NONE URL or a local test), so the caller falls back to Cognito-bearer verify.
    """
    rc = event.get("requestContext") or {}
    authz = rc.get("authorizer") or {}
    iam = authz.get("iam") or {}
    # Prefer the unique principal id; fall back to the caller ARN / account.
    ident = iam.get("userId") or iam.get("userArn") or iam.get("accountId") or ""
    return str(ident).strip()


def _resolve_caller(event: dict) -> str:
    """Resolve the authenticated caller for the stream invoke.

    Two compliant auth modes are accepted (Bug 147):
      1. AWS_IAM (SigV4) — the Function URL already verified the signature; the
         caller identity comes from ``requestContext.authorizer.iam``.
      2. Cognito bearer — when there's no IAM context (NONE URL / local test) we
         verify the access JWT in the Authorization header (defence-in-depth and
         the path used once a Cognito Identity Pool fronts the SPA).
    Raises ``_AuthError`` only when NEITHER mode yields a caller.
    """
    iam_caller = _sigv4_caller(event)
    if iam_caller:
        return f"iam:{iam_caller}"
    # No SigV4 identity → require a valid Cognito access token.
    return _verify_cognito_token(_extract_bearer(event))


# ---------------------------------------------------------------------------
# SSE framing helpers
# ---------------------------------------------------------------------------


def _sse(obj: dict) -> bytes:
    return f"data: {json.dumps(obj)}\n\n".encode()


def _emit_tokens(write, text: str) -> None:
    """Emit ``text`` as word-by-word token events (matches the API-GW path)."""
    words = text.split(" ")
    for i, word in enumerate(words):
        token = word + (" " if i < len(words) - 1 else "")
        write(_sse({"type": "token", "token": token}))


# ---------------------------------------------------------------------------
# Core invoke (reuses deployment_handler resolver + invoke_harness)
# ---------------------------------------------------------------------------


def _resolve_runtime_arn(
    deployment_state: dict | None,
    runtime_id: str,
    region: str,
    *,
    target_session=None,
) -> str:
    """Return the record's ARN, synthesizing one from *runtime_id* if it has none.

    Synthesis is only sound because every caller has already required an OWNED record
    for *runtime_id* (F-9). Do not call this with a record you have not authorized:
    the id comes from the caller, so an unauthorized call here is an invoke of any
    runtime in the account.
    """
    runtime_arn = (deployment_state or {}).get("runtime_arn", "")
    if runtime_arn:
        return runtime_arn
    sts = (
        target_session.client("sts", region_name=region)
        if target_session is not None
        else boto3.client("sts", region_name=region)
    )
    account_id = sts.get_caller_identity()["Account"]
    return f"arn:aws:bedrock-agentcore:{region}:{account_id}:runtime/{runtime_id}"


def _stream_budget_reservation(deployment_state: dict, runtime_id: str, caller_sub: str | None):
    budget_table = os.environ.get("BUDGET_TABLE_NAME", "").strip()
    if not budget_table:
        if is_production_like_environment():
            raise RuntimeError("Production stream invocation has no budget table configured")
        return None, None
    budget_store = get_budget_store()
    owner_sub = str(deployment_state.get("user_id") or caller_sub or "")
    runtime_name = str(
        deployment_state.get("friendly_runtime_name") or deployment_state.get("agentcore_runtime_name") or runtime_id
    )
    reservation = budget_store.reserve_invocation(
        "default",
        owner_sub=owner_sub,
        runtime_name=runtime_name,
        resource_tags=deployment_state.get("resource_tags") or {},
        required=is_production_like_environment(),
    )
    return budget_store, reservation


def _stream_invoke(write, body: dict, caller_sub: str | None) -> None:
    """Resolve the deployment, enforce tenant isolation, invoke, and emit SSE."""
    region = config.aws_region

    if body.get("simulated"):
        _emit_tokens(write, "[Simulated] Mock response - deploy a real agent to test.")
        write(_sse({"type": "done"}))
        return

    runtime_id = body.get("runtimeId") or body.get("runtime_id") or ""
    if not runtime_id or not re.match(r"^[a-zA-Z0-9_-]+$", runtime_id) or len(runtime_id) > 128:
        write(_sse({"type": "error", "error": "Invalid runtime_id"}))
        return

    # Build prompt with conversation history (same shaping as the sync path).
    prompt = body.get("input", "")
    history = body.get("history") or []
    if history:
        history_text = "\n".join(
            f"{'User' if m.get('role') == 'user' else 'Assistant'}: {m.get('content', '')}" for m in history[-6:]
        )
        prompt = f"Previous conversation:\n{history_text}\n\nUser: {body.get('input', '')}"

    session_id = body.get("sessionId") or body.get("session_id")

    store = _get_state_store()
    try:
        deployment_state = _scan_for_runtime(store._table, runtime_id)
    except Exception:
        # F-9: this used to leave deployment_state=None and fall through, and the
        # check below was `if deployment_state and ...`, so breaking the lookup
        # disabled the check. Fail closed, and do not call it "not found".
        logger.warning("stream: deployment lookup failed for %s", runtime_id, exc_info=True)
        write(_sse({"type": "error", "error": "Could not verify this runtime right now. Try again shortly."}))
        return

    # Tenant isolation — identical rule to handle_test_runtime / delete, with
    # one carve-out: a SigV4 (AWS_IAM) caller is identified by its IAM principal
    # ("iam:<id>"), NOT the Cognito sub that owns the deployment, so it can never
    # match owner==sub. The AWS_IAM Function URL is itself a trusted boundary
    # (only signed AWS principals in this account reach the handler), so for an
    # IAM caller we DON'T enforce the per-Cognito-sub ownership check — otherwise
    # every SigV4-authed stream invoke 404s on a deployment it legitimately may
    # test. Cognito-bearer callers still get full owner-scoped isolation.
    #
    # F-9: the carve-out is about OWNERSHIP, not EXISTENCE. It used to be written as
    # `if deployment_state and not is_iam_caller:`, which also skipped *having a record
    # at all* — so the trusted boundary decayed into "any signed principal in the
    # account may invoke any runtime id it can name", including the foreign runtimes
    # this account holds. A record is required of every caller, IAM included; only the
    # per-sub owner compare is waived for a SigV4 principal.
    is_iam_caller = isinstance(caller_sub, str) and caller_sub.startswith("iam:")
    if not deployment_state:
        write(_sse({"type": "error", "error": "Runtime not found"}))
        return
    if not is_iam_caller and not runtime_deployment_is_owned(deployment_state, caller_sub):
        write(_sse({"type": "error", "error": "Runtime not found"}))
        return

    if deployment_requires_obo(deployment_state):
        write(
            _sse(
                {
                    "type": "error",
                    "error": "OBO invocation requires the authenticated production-slot endpoint",
                }
            )
        )
        return

    target_event = _deployment_target_event(deployment_state, region)
    region = target_event["target_region"]
    target_session = step_clients.session_for_event(target_event)

    # HARNESS mode → data-plane invoke_harness (Phase B).
    if deployment_state.get("deployment_mode") == "harness":
        harness_arn = deployment_state.get("harness_arn", "")
        if not harness_arn:
            write(_sse({"type": "error", "error": "Harness ARN not found for this deployment"}))
            return
        try:
            budget_store, reservation = _stream_budget_reservation(deployment_state, runtime_id, caller_sub)
        except BudgetExceeded:
            write(_sse({"type": "error", "error": "Monthly invocation authorization exhausted"}))
            return
        except Exception as exc:  # noqa: BLE001
            logger.error("Stream budget authorization failed (%s)", type(exc).__name__)
            write(_sse({"type": "error", "error": "Budget authorization unavailable"}))
            return
        dispatched = False
        try:
            dispatched = True
            result = invoke_harness(
                region,
                harness_arn,
                prompt,
                session_id or runtime_id,
                agentcore_data_client=target_session.client(
                    "bedrock-agentcore",
                    region_name=region,
                ),
            )
        finally:
            if reservation is not None:
                try:
                    budget_store.settle_reservation(reservation, success=dispatched)
                except Exception as exc:  # noqa: BLE001
                    logger.error("Stream budget settlement failed (%s)", type(exc).__name__)
        if not result.get("success"):
            # SECURITY (CodeQL py/stack-trace-exposure): never surface
            # invoke_harness's raw exception text to the external caller.
            logger.warning("Harness stream invoke failed: %s", result.get("error"))
            write(_sse({"type": "error", "error": "Harness invocation failed"}))
            return
        output = result.get("output", "")
        _emit_tokens(write, output)
        write(
            _sse(
                {
                    "type": "done",
                    "session_id": session_id or runtime_id,
                    "full_response": output,
                    "trace_id": result.get("trace_id"),
                }
            )
        )
        return

    # F-56: the shared Memory identity gate, before anything is invoked. For an IAM
    # caller the actor is the record's stored owner, never the IAM principal.
    try:
        memory_identity = memory_invocation_identity(deployment_state, session_id, caller_sub)
    except InvocationIdentityError as exc:
        write(_sse({"type": "error", "error": str(exc)}))
        return
    if memory_identity:
        session_id = memory_identity.session_id

    # RUNTIME mode → data-plane invoke_agent_runtime.
    try:
        runtime_arn = _resolve_runtime_arn(
            deployment_state,
            runtime_id,
            region,
            target_session=target_session,
        )
    except Exception:  # noqa: BLE001
        logger.exception("stream: cannot resolve runtime ARN for %s", runtime_id)
        write(_sse({"type": "error", "error": "Cannot resolve runtime ARN"}))
        return

    try:
        from app.services.runtime_adoption import require_imported_runtime_authorization

        require_imported_runtime_authorization(deployment_state, runtime_arn, target_session, region)
    except Exception:  # noqa: BLE001 — ownership cannot be inferred from an imported row
        write(_sse({"type": "error", "error": "Runtime not found"}))
        return

    try:
        budget_store, reservation = _stream_budget_reservation(deployment_state, runtime_id, caller_sub)
    except BudgetExceeded:
        write(_sse({"type": "error", "error": "Monthly invocation authorization exhausted"}))
        return
    except Exception as exc:  # noqa: BLE001
        logger.error("Stream budget authorization failed (%s)", type(exc).__name__)
        write(_sse({"type": "error", "error": "Budget authorization unavailable"}))
        return
    dispatched = False
    try:
        # Long read timeout: the whole point of the Function URL path is to let
        # tool-heavy agents run well past API Gateway's 30s cap.
        from botocore.config import Config as _BotoConfig

        agentcore_client = target_session.client(
            "bedrock-agentcore",
            region_name=region,
            config=_BotoConfig(read_timeout=870, connect_timeout=10, retries={"max_attempts": 0}),
        )
        payload_body = _runtime_payload(prompt, session_id, memory_identity)
        invoke_params: dict = {
            "agentRuntimeArn": runtime_arn,
            "payload": json.dumps(payload_body),
        }
        if session_id:
            invoke_params["runtimeSessionId"] = session_id

        dispatched = True
        resp = agentcore_client.invoke_agent_runtime(**invoke_params)
        out_session = (
            session_id if memory_identity else (resp.get("runtimeSessionId") or resp.get("sessionId") or session_id)
        )

        raw_response = resp.get("response", "") or resp.get("body", b"")
        if hasattr(raw_response, "read"):
            raw_response = raw_response.read()
        if isinstance(raw_response, bytes):
            raw_response = raw_response.decode("utf-8", errors="replace")

        parsed = _parse_response_body(str(raw_response))
        tool_receipts = parse_tool_receipts(raw_response)
        _emit_tokens(write, parsed)
        done = {"type": "done", "session_id": out_session, "full_response": parsed}
        if tool_receipts is not None:
            done["tool_receipts"] = tool_receipts
        write(_sse(done))
    except Exception as e:  # noqa: BLE001
        msg = str(e)
        if "ResourceNotFound" in msg:
            write(_sse({"type": "error", "error": "Runtime not found. It may have been deleted."}))
        else:
            logger.exception("stream: runtime invocation failed")
            write(_sse({"type": "error", "error": "Internal error"}))
    finally:
        if reservation is not None:
            try:
                budget_store.settle_reservation(reservation, success=dispatched)
            except Exception as exc:  # noqa: BLE001
                logger.error("Stream budget settlement failed (%s)", type(exc).__name__)


# ---------------------------------------------------------------------------
# Lambda response-streaming entry points
# ---------------------------------------------------------------------------


def _handle(event: dict, write) -> None:
    """Shared request handling: auth → parse body → stream invoke."""
    # CORS/preflight: Function URLs deliver OPTIONS too; just close cleanly.
    method = ((event.get("requestContext", {}) or {}).get("http", {}) or {}).get("method", "POST")
    if method == "OPTIONS":
        return

    # Authenticate BEFORE any invoke. Accept either the AWS_IAM SigV4 caller
    # (Function URL already verified it) or a Cognito access token (Bug 147).
    try:
        caller_sub = _resolve_caller(event)
    except _AuthError as exc:
        logger.warning("stream: auth rejected: %s", exc)
        write(_sse({"type": "error", "error": "Unauthorized"}))
        return

    # Parse the JSON body (Function URL may base64-encode it).
    raw = event.get("body") or "{}"
    if event.get("isBase64Encoded"):
        try:
            raw = base64.b64decode(raw).decode("utf-8")
        except Exception:  # noqa: BLE001
            raw = "{}"
    try:
        body = json.loads(raw) if isinstance(raw, str) else (raw or {})
    except Exception:  # noqa: BLE001
        write(_sse({"type": "error", "error": "Invalid JSON body"}))
        return

    _stream_invoke(write, body, caller_sub)


# The streaming branch below is DORMANT on this deployment — see the docstring.
# The buffered fallback is the production path, and the Function URL is BUFFERED
# so that its envelope is unwrapped into clean SSE bytes for the client.
def lambda_handler(event, response_stream=None, context=None):  # noqa: D401
    """Function URL entry point.

    Two branches, and on this deployment only the second one ever runs:

    1. If the second positional arg is a writable stream, write ``data:`` framed
       chunks to it incrementally (attaching ``text/event-stream`` via the
       ``HttpResponseStream`` helper when the runtime exposes it). **This branch
       does not execute on a managed python3.12 runtime** — Lambda response
       streaming is a Node.js managed-runtime feature, and measured live
       2026-09-20 via ``invoke_with_response_stream``, the real function emits
       exactly ONE PayloadChunk, at completion, containing the branch-2 envelope.
       It is kept, not deleted, because it is what lights up if the function ever
       moves to a Node.js handler or a custom runtime — but its unit test proves
       only that the code works when given a stream, NOT that anything gives it
       one. Do not read that test's coverage as evidence this product streams.
    2. Otherwise return the buffered ``{statusCode, headers, body}`` envelope so
       the caller still gets a complete SSE payload. A Function URL in **BUFFERED**
       mode unwraps this envelope exactly as API Gateway does. It does NOT do so
       under RESPONSE_STREAM: there the client receives the envelope's own JSON as
       the body and an SSE parser finds zero frames, while HTTP 200 and
       ``Content-Type: text/event-stream`` make the response look healthy.

    Bug (caught live 2026-06-25): the second positional arg is NOT guaranteed to
    be the writable stream — depending on how the runtime/Function-URL invokes
    the function (and for buffered callers / some RIC paths) the second arg is
    the LambdaContext, which has no ``.write`` (every write then threw
    AttributeError and the client saw ``null``). So we DETECT a writable stream
    (``hasattr(arg, "write")``). That fix was right, but it left the *wire*
    contract unexamined for three months: the fallback's return value was
    unit-tested and correct, and still unparseable by any client, because nobody
    had paired the return shape with the URL's invoke mode. Fixed 2026-09-20.
    """
    if response_stream is None or not hasattr(response_stream, "write"):
        # No real stream object (second arg was the context, or absent) — serve
        # the buffered response so the caller still gets the full SSE payload.
        ctx = response_stream if context is None else context
        return handler(event, ctx)

    stream = response_stream
    try:
        from awslambdaric.lambda_response_stream import HttpResponseStream  # type: ignore

        stream = HttpResponseStream.from_content_type(response_stream, "text/event-stream")
    except Exception:  # noqa: BLE001
        stream = response_stream

    def write(chunk: bytes) -> None:
        try:
            stream.write(chunk)
        except Exception:  # noqa: BLE001
            logger.exception("stream: write failed")

    try:
        if not isinstance(event, dict):
            write(_sse({"type": "error", "error": "Invalid event"}))
            return
        _handle(event, write)
    finally:
        try:
            stream.end()
        except Exception:  # noqa: BLE001
            try:
                stream.close()
            except Exception:  # noqa: BLE001 — last-ditch stream teardown; nothing left to do
                logger.debug("stream: end() and close() both failed", exc_info=True)


# Buffered fallback (non-streaming). Some local/test harnesses invoke a Lambda
# with the classic 2-arg (event, context) signature. Detect that and return a
# normal Function-URL-shaped buffered SSE response so the same code path is
# testable without the streaming runtime.
def handler(event, context=None):
    """Classic (buffered) entry point — collects SSE then returns it once."""
    chunks: list[bytes] = []

    def write(chunk: bytes) -> None:
        chunks.append(chunk)

    if not isinstance(event, dict):
        write(_sse({"type": "error", "error": "Invalid event"}))
    else:
        _handle(event, write)

    return {
        "statusCode": 200,
        "headers": {"Content-Type": "text/event-stream", "Cache-Control": "no-cache"},
        "body": b"".join(chunks).decode("utf-8"),
    }
