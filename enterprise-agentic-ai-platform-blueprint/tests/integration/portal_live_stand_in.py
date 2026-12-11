# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0
"""A stand-in for the Agent Factory Portal as a client meets it. No AWS, no network but the loopback address.

Not a test module: pytest does not collect it. It is loaded by path by the
tests of the live modules' shared helper (test_portal_live_caller_key.py) and
by offline rehearsals of the live modules. It serves, on two ports of the
loopback address, what a deployed portal serves:

  the distribution   the web application's files, and under /api/v1 the API:
                     first the firewall (the two request limits, and the
                     block of a body over 8 KB outside the API's paths), then
                     the API's gateway and its authorizer, then what a
                     function of the API answers. An address that is no
                     file of the bundle is a page and is answered with the
                     application, also one whose last segment holds dots
                     (`is_bundle_file`)
  the API's own      the same API without the distribution in front of it: it
  endpoint           answers nobody who does not bring the origin secret

`edge=False` is the API as it was before it was put behind the distribution:
a token is all a route asks for, and the profile holds no caller key.

It behaves as the designs say the portal behaves, which is not the same as
how AWS behaves: a pass against it proves that a live module's own logic
holds together, and nothing about Amazon CloudFront, AWS WAF or Amazon API
Gateway. `defects` switches single rules off, so that a test can show that a
check of a live module fails when the portal does not do what it should.
"""
from __future__ import annotations

import base64
import collections
import hashlib
import hmac
import http.server
import json
import posixpath
import threading
import time
import types
import uuid
from collections.abc import Iterable
from typing import Any

UNAUTHORIZED = (401, {"message": "Unauthorized"})
FORBIDDEN = (403, {"message": "Forbidden"})
NOT_FOUND = (404, {"message": "Not Found"})
NO_ROLE = (403, {"detail": "Your account is signed in but no group maps it to a portal role."})
LIMITED = {"detail": "Too many requests. Wait a minute and try again."}
BLOCK_PAGE = b"<html><body><h1>403 ERROR</h1>The request could not be satisfied. Request blocked.</body></html>"
NOT_ALLOWED_PAGE = b"<html><body><h1>403 ERROR</h1>This distribution is not configured to allow the HTTP request method.</body></html>"
SITE_HEADERS = {
    "x-frame-options": "DENY",
    "content-security-policy": "default-src 'self'; frame-ancestors 'none'",
    "strict-transport-security": "max-age=63072000",
}
# The application shell, and the kinds of file the web application's bundle holds here.
SITE_SHELL = b"<!doctype html><html><body>portal</body></html>"
SITE_FILE_KINDS = frozenset({"css", "js", "json", "svg"})
# What the bucket answers a reader that may not list it, for a file that is not there.
SITE_NO_FILE = b"<Error><Code>AccessDenied</Code><Message>Access Denied</Message></Error>"


def is_bundle_file(path: str, kinds: Iterable[str] = SITE_FILE_KINDS) -> bool:
    """Whether the portal's distribution takes a path for a file of the web application's bundle.

    As its viewer-request function decides it (`portalShellRewriteCode` of
    the portal's web construct): the last segment of the path ends in a
    dot, which is not its first character, and a kind of file the bundle
    holds. The path is compared as it was sent, so an encoded dot (`%2E`)
    is no dot and `.JS` is not `.js`. Every other path is a page, also one
    whose last segment holds dots: a proposal's address ends in
    `<tenant>.<agent id>.<serial>`.
    """
    last = path[path.rfind("/") + 1 :]
    dot = last.rfind(".")
    return dot > 0 and last[dot + 1 :] in kinds


# What a registration must hold, and what else it may hold.
REGISTRATION_REQUIRED = {"tenant_id", "agent_id", "environment", "owner_group", "business_purpose", "risk_class", "data_classification", "cost_centre"}
REGISTRATION_OPTIONAL = {"subscribed_tool_ids", "golden_path", "runtime_arn", "gateway_arn", "memory_id", "review_by"}
# The rules that can be switched off, one by one (`StandIn.defects`).
DEFECTS = frozenset(
    {
        "the subject is taken for a key",  # the gateway accepts the token's subject in the caller header
        "any key is taken",  # the gateway accepts every value that has the form of a key
        "a key in another case is taken",  # the gateway compares the caller header without regard to case
        "the profile may be kept",  # the profile's answer does not forbid a cache to keep it
        "a renewed token is handed another key",  # the profile's key is made from the token and not from the person alone
        "the API's own endpoint is open",  # the endpoint asks for no origin secret
        "a client's origin header is passed on",  # the distribution does not put its own origin header in its place
        "an error is kept for the next person",  # the distribution serves an error again to whoever asks next
        "an error is kept and not said to be",  # the same, and the answer does not say that it came from a cache
        "a large body is blocked on an API path",  # the firewall blocks a body over 8 KB everywhere
        "a large body is let through everywhere",  # the firewall blocks it nowhere
        "a person is not limited",  # the firewall has no limit for one person
        "refusals use up a budget",  # a request the gateway refuses is counted against the route's request budget
        "any dot in an address makes a file",  # the distribution takes every last segment that holds a dot for a file
        "a file that is not there is answered with a page",  # the distribution hands the application to whoever asks for a missing file
    }
)


def token_for(subject: str, email: str | None = None, **claims: Any) -> str:
    """A token as a client holds one. The stand-in reads whom it names; nothing checks a signature."""

    def part(document: dict) -> str:
        return base64.urlsafe_b64encode(json.dumps(document).encode()).rstrip(b"=").decode()

    document = {"sub": subject, "email": email or f"{subject}@example.com", "exp": 4_102_444_800, **claims}
    return f"{part({'alg': 'RS256', 'kid': 'key-1'})}.{part(document)}.c2lnbmF0dXJl"


def claims_of(token: str) -> dict[str, Any] | None:
    try:
        payload = token.split(".")[1]
        claims = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
    except (ValueError, IndexError):
        return None
    return claims if isinstance(claims, dict) else None


class StandIn:
    """The portal as a client meets it. `edge`: behind the distribution. `governed`: deployed with governed actions."""

    def __init__(self, edge: bool = True, governed: bool = False) -> None:
        self.edge, self.governed = edge, governed
        self.generation = b"generation-1-of-the-origin-secret"
        self.people: dict[str, str | None] = {}  # subject -> portal role; None: signed in, and no group maps to a role
        self.seen: list[types.SimpleNamespace] = []  # every request to the API, in the order it arrived
        self.script: dict[tuple[str, str], list] = {}  # (method, path) -> answers given before any other
        self.configured_api: str | None = None  # what config.json names as the API, when it is not this one
        self.published: dict[str, Any] = {}  # what else config.json holds, for example {"federatedSignIn": True}
        self.site_asked: list[str] = []  # every path asked of the web application, as it was sent
        self.defects: set[str] = set()
        self.registrations: dict[str, dict[str, Any]] = {}
        # The firewall's two limits, for one person and for one address, over `window` seconds.
        self.person_limit, self.address_limit, self.window = 300, 900, 60.0
        # The liveness route's request budget, a second (the smallest of the API).
        self.health_budget = 5
        self._lock = threading.Lock()
        self._counted: dict[str, collections.deque] = collections.defaultdict(collections.deque)
        self._kept: dict[str, tuple[float, tuple]] = {}
        self._servers = [self._serve(at_origin=False), self._serve(at_origin=True)]
        self.url = f"http://127.0.0.1:{self._servers[0].server_address[1]}"
        self.api = f"{self.url}/api/v1"
        # The API's own endpoint, where the distribution sends what it is asked under /api/.
        self.origin_api = f"http://127.0.0.1:{self._servers[1].server_address[1]}/api/v1"

    def _serve(self, at_origin: bool) -> http.server.ThreadingHTTPServer:
        stand_in = self

        class Handler(http.server.BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *arguments: Any) -> None:  # noqa: D102 - quiet
                return

            def _answer(self) -> None:
                length = int(self.headers.get("content-length") or 0)
                body = self.rfile.read(length) if length else b""
                headers = {name.lower(): value for name, value in self.headers.items()}
                status, document, extra = stand_in.answer(self.command, self.path, headers, body, at_origin)
                raw = document if isinstance(document, bytes) else json.dumps(document).encode()
                self.send_response(status)
                for name, value in {"content-type": "application/json", **extra}.items():
                    self.send_header(name, value)
                self.send_header("content-length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            do_GET = do_POST = do_PUT = do_PATCH = do_DELETE = _answer

        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        server.daemon_threads = True
        threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True).start()
        return server

    def close(self) -> None:
        for server in self._servers:
            server.shutdown()
            server.server_close()

    # --- what a test sets up and looks at -------------------------------------------------------

    @property
    def origin_secret(self) -> str:
        return self.generation.decode()

    def key(self, subject: str) -> str:
        """The caller key of a subject under the generation in use, made as the design of the caller key says."""
        derived = hmac.new(self.generation, b"agent-factory-portal/caller-key/v1", hashlib.sha256).digest()
        return base64.urlsafe_b64encode(hmac.new(derived, subject.encode(), hashlib.sha256).digest()).rstrip(b"=").decode()

    def person(self, subject: str, role: str | None = "platform", **claims: Any) -> str:
        """A signed-in person, and that person's token."""
        self.people[subject] = role
        return token_for(subject, **claims)

    def asked(self, path: str | None = None, method: str | None = None) -> list[types.SimpleNamespace]:
        """The requests that reached the API, all of them or those for one path of it."""
        return [r for r in self.seen if (path is None or r.path == path) and (method is None or r.method == method)]

    # --- the distribution, the firewall and the API's own endpoint -------------------------------

    def answer(self, method: str, target: str, headers: dict[str, str], body: bytes, at_origin: bool = False) -> tuple[int, Any, dict[str, str]]:
        if at_origin:
            if not target.startswith("/api/v1"):
                return (*NOT_FOUND, {})
            return self._gateway(method, target, headers, body, at_origin=True)
        if self.edge:
            blocked = self._firewall(target, headers, body)
            if blocked is not None:
                return blocked
        if not target.startswith("/api/v1"):
            if self.edge and posixpath.normpath(target.split("?", 1)[0]).startswith("/api/"):
                # The distribution matches a path to a behaviour after it has taken dot segments
                # and doubled slashes out of it, and sends the path on as it was written: a
                # roundabout spelling of an API path reaches the gateway, which has no route for it.
                return (*NOT_FOUND, {})
            if method != "GET":
                return 403, NOT_ALLOWED_PAGE, {"content-type": "text/html"}
            return self._site(target)
        if not self.edge:
            return self._gateway(method, target, headers, body, at_origin=False)
        kept = self._kept.get(target)
        if kept is not None and time.monotonic() - kept[0] < 10:
            said = "Miss from cloudfront" if "an error is kept and not said to be" in self.defects else "Hit from cloudfront"
            return kept[1][0], kept[1][1], {**kept[1][2], "x-cache": said}
        sent_on = dict(headers)
        if "a client's origin header is passed on" not in self.defects or "x-origin-verify" not in sent_on:
            sent_on["x-origin-verify"] = self.origin_secret
        status, document, extra = self._gateway(method, target, sent_on, body, at_origin=True)
        answered = (status, document, {**extra, "x-cache": "Error from cloudfront" if status >= 400 else "Miss from cloudfront"})
        if status >= 400 and self.defects & {"an error is kept for the next person", "an error is kept and not said to be"}:
            self._kept[target] = (time.monotonic(), answered)
        return answered

    def _over(self, counted: str, limit: int) -> bool:
        """Count one request for a person or the address. Whether that is now over the limit."""
        now = time.monotonic()
        with self._lock:
            moments = self._counted[counted]
            moments.append(now)
            while moments and now - moments[0] > self.window:
                moments.popleft()
            return len(moments) > limit

    def _firewall(self, target: str, headers: dict[str, str], body: bytes) -> tuple[int, Any, dict[str, str]] | None:
        """What the firewall answers itself, or None when it lets the request through."""
        on_api_path = target.startswith("/api/")
        large = len(body) > 8192
        if large and "a large body is let through everywhere" not in self.defects:
            if not on_api_path or "a large body is blocked on an API path" in self.defects:
                return 403, BLOCK_PAGE, {"content-type": "text/html"}
        if not on_api_path:
            return None
        limited = (429, LIMITED, {"retry-after": str(int(self.window))})
        # A request without the header is not counted for a person. One the person's limit blocks is not counted for the address.
        key = headers.get("x-portal-caller")
        if key and "a person is not limited" not in self.defects and self._over(f"person {key}", self.person_limit):
            return limited
        return limited if self._over("address", self.address_limit) else None

    # --- the API's gateway and its authorizer ---------------------------------------------------

    def _gateway(self, method: str, target: str, headers: dict[str, str], body: bytes, at_origin: bool) -> tuple[int, Any, dict[str, str]]:
        path = target.removeprefix("/api/v1")
        query = path.partition("?")[2]
        path = path.split("?", 1)[0]
        self.seen.append(types.SimpleNamespace(method=method, path=path, query=query, headers=headers, body=body))
        scripted = self.script.get((method, path))
        if scripted:
            status, document, *extra = scripted.pop(0)
            return status, document, (extra[0] if extra else {})
        route = self._route(method, path)
        if route is None:
            return (*NOT_FOUND, {})
        subject = self._subject(headers.get("authorization"))
        if self.edge:
            # The gateway refuses a request that lacks something its route asks for without asking anything.
            needs = ["x-origin-verify"] + ([] if route == "health" else ["authorization"]) + ([] if route in ("health", "profile") else ["x-portal-caller"])
            if "the API's own endpoint is open" in self.defects:
                needs.remove("x-origin-verify")
            if any(name not in headers or (name != "x-origin-verify" and not headers[name]) for name in needs):
                return (*UNAUTHORIZED, {})
            # The authorizer: the origin secret, then the token, then the caller key.
            refused = None
            if "x-origin-verify" in needs and headers["x-origin-verify"] != self.origin_secret:
                refused = FORBIDDEN
            elif route != "health" and subject is None:
                refused = UNAUTHORIZED
            elif route == "other" and not self._is_key_of(headers["x-portal-caller"], subject):
                refused = FORBIDDEN
            if refused is not None:
                if route == "health" and "refusals use up a budget" in self.defects:
                    self._over("health budget", 10**9)
                return (*refused, {})
        if route == "health":
            # The route's request budget: more than it allows in a second is refused by the gateway.
            now = time.monotonic()
            with self._lock:
                recent = [at for at in self._counted["health budget"] if now - at < 1.0]
            if len(recent) >= self.health_budget:
                return 429, {"message": "Too Many Requests"}, {}
            self._over("health budget", 10**9)
            return 200, {"status": "ok"}, {}
        return self._function(method, path, query, headers, body, subject)

    def _route(self, method: str, path: str) -> str | None:
        """The route of the gateway a request matches: `health`, `profile`, `other`, or None where there is none."""
        if method == "GET":
            return "health" if path == "/health" else "profile" if path == "/users/me" else "other"
        if path.endswith(("/containment/contain", "/containment/release")) and method == "POST":
            return "other"
        # Without governed actions the API has no route that takes a registration.
        return "other" if self.governed and (path == "/registrations" or path.startswith("/registrations/")) else None

    def _is_key_of(self, presented: str, subject: str) -> bool:
        if "any key is taken" in self.defects and len(presented) == 43:
            return True
        if "the subject is taken for a key" in self.defects and presented == subject:
            return True
        if "a key in another case is taken" in self.defects:
            return presented.lower() == self.key(subject).lower()
        return hmac.compare_digest(presented.encode(), self.key(subject).encode())

    def _subject(self, authorization: str | None) -> str | None:
        """Whom a bearer token names, when it names a person this stand-in knows."""
        if not authorization or not authorization.startswith("Bearer "):
            return None
        claims = claims_of(authorization.removeprefix("Bearer "))
        subject = claims.get("sub") if claims else None
        return subject if subject in self.people else None

    # --- the functions of the API ---------------------------------------------------------------

    def _function(self, method: str, path: str, query: str, headers: dict[str, str], body: bytes, subject: str | None) -> tuple[int, Any, dict[str, str]]:
        # A function verifies the token itself and decides on the role.
        if subject is None:
            return 401, {"detail": "Not authenticated"}, {}
        role = self.people[subject]
        if role is None:
            return (*NO_ROLE, {})
        scope = {"x-portal-read-scope": "fleet"}
        if method == "GET":
            return self._read(path, query, subject, role, headers, scope)
        try:
            document = json.loads(body) if body else {}
        except ValueError:
            return 422, {"detail": [{"loc": ["body"], "msg": "not JSON"}]}, {}
        if path.endswith("/containment/contain"):
            if not isinstance(document, dict) or not document.get("reason"):
                return 422, {"detail": [{"loc": ["body", "reason"], "msg": "Field required"}]}, {}
            if role not in ("security", "platform", "sre"):
                return 403, {"detail": "CON-01-N: your role may not contain an agent."}, {}
            return 200, {"changed": True, "received": len(body)}, {}
        if path == "/registrations" and method == "POST":
            if not isinstance(document, dict) or not REGISTRATION_REQUIRED <= set(document) or set(document) - REGISTRATION_REQUIRED - REGISTRATION_OPTIONAL:
                return 422, {"detail": [{"loc": ["body"], "msg": "the document is not a registration"}]}, {}
            if role not in ("platform", "developer"):
                return 403, {"detail": "REG-07-N: your role may not register an agent."}, {}
            record_id = uuid.uuid4().hex[:12]
            self.registrations[record_id] = {
                "record_id": record_id,
                "name": f"agent-{document['tenant_id']}-{document['agent_id']}-{document['environment']}",
                "agent_id": document["agent_id"],
                "tenant_id": document["tenant_id"],
                "business_purpose": document["business_purpose"],
                "status": "DRAFT",
            }
            return 201, {"registration": dict(self.registrations[record_id])}, {}
        record = self.registrations.get(path.split("/")[2]) if path.startswith("/registrations/") else None
        if path.startswith("/registrations/") and record is None:
            return 404, {"detail": "Registration not found"}, {}
        if record is not None and method == "POST" and path.endswith("/retire"):
            record["status"] = "DEPRECATED"
            return 200, {"outcome": "allowed", "registration": dict(record)}, {}
        if record is not None and method == "DELETE":
            if record["status"] == "APPROVED":
                # An approved record is retired first: it cannot be deleted.
                return 409, {"detail": "An approved registration cannot be deleted. Retire it first."}, {}
            del self.registrations[record["record_id"]]
            return 200, {"outcome": "deleted"}, {}
        return 404, {"detail": "Not Found"}, {}

    def _read(self, path: str, query: str, subject: str, role: str, headers: dict[str, str], scope: dict[str, str]) -> tuple[int, Any, dict[str, str]]:
        if path == "/users/me":
            claims = claims_of(headers["authorization"].removeprefix("Bearer ")) or {}
            named = f"{subject} {headers['authorization']}" if "a renewed token is handed another key" in self.defects else subject
            me = {
                "email": claims.get("email"),
                "oid": subject,
                "portal_role": role,
                "authorities": [],
                "caller_key": self.key(named) if self.edge else None,
            }
            return 200, me, {**({} if "the profile may be kept" in self.defects else {"cache-control": "no-store"}), **scope}
        if path == "/agents":
            return 200, [{"id": "agent-1", "tenant_id": "ws1"}], scope
        if path == "/agents/export":
            return 200, b"agent_id,name\r\nagent-1,one\r\n", {"content-type": "text/csv", "content-disposition": 'attachment; filename="agents.csv"', **scope}
        if path == "/registrations":
            return 200, list(self.registrations.values()), scope
        if path.startswith("/registrations/"):
            record = self.registrations.get(path.split("/")[2])
            return (200, dict(record), scope) if record else (404, {"detail": "Registration not found"}, scope)
        if path == "/observability/settings":
            return 200, {"backend": "cloudwatch"}, scope
        if path == "/observability/metrics":
            if "scope=tenant" not in query and role != "platform":
                return 403, {"detail": "The platform scope requires the platform role"}, scope
            return 200, {"read_scope": {"mode": "fleet", "tenants": []}, "agents": []}, scope
        if path.startswith(("/fleet/", "/omni/")):
            answered = {"access-control-allow-origin": headers["origin"]} if "origin" in headers else {}
            return 200, {"read_scope": {"mode": "fleet", "tenants": []}}, {**scope, **answered}
        if path.startswith("/agents/"):
            return 404, {"detail": "Agent not found"}, scope
        return 404, {"detail": "Not Found"}, scope

    # --- the web application's files --------------------------------------------------------------

    def _site(self, target: str) -> tuple[int, Any, dict[str, str]]:
        path = target.split("?", 1)[0]  # as it was sent: nothing is decoded
        self.site_asked.append(path)
        if path == "/config.json":
            # Behind the distribution the web application calls the API on its own origin.
            config = {
                "apiBaseUrl": self.configured_api or ("/api/v1" if self.edge else self.api),
                "features": {"readOnly": not self.governed, "governedActions": self.governed},
                **self.published,
            }
            return 200, config, SITE_HEADERS
        if "any dot in an address makes a file" in self.defects:
            is_file = "." in path[path.rfind("/") + 1 :]
        else:
            is_file = is_bundle_file(path)
        if is_file and "a file that is not there is answered with a page" not in self.defects:
            # The bundle here holds no file but config.json, and a file that is not there is no page.
            return 403, SITE_NO_FILE, {"content-type": "application/xml"}
        return 200, SITE_SHELL, {"content-type": "text/html", **SITE_HEADERS}


# --- the pipeline service, as far as a release approval meets it ------------------------------


class ServiceFailure(Exception):
    """An answer of a service that refuses, in the form the SDK raises one: a code and what the service said."""

    def __init__(self, code: str, message: str = "") -> None:
        super().__init__(f"{code}: {message}" if message else code)
        self.response = {"Error": {"Code": code, "Message": message}}


class _Pages:
    """A paginator that has one page."""

    def __init__(self, call: Any) -> None:
        self.call = call

    def paginate(self, **arguments: Any) -> list[dict[str, Any]]:
        return [self.call(**arguments)]


class PipelineService:
    """A stand-in for AWS CodePipeline as the release approval checks meet it. No network.

    It behaves as the service's documentation says, as far as that goes: a
    pipeline that is made starts an execution; a stage holds one execution
    at a time; a manual approval waits with a token that only the
    pipeline's state hands out, and takes one decision; a decision with a
    token that is not the waiting one's is refused; an execution that waits
    can be stopped and one that has ended cannot. What it shows of an
    approval after a decision (status, summary, who decided) is what the
    documentation lists for an action's latest execution. Executions that
    wait before a stage are let in oldest first: that a newer one overtakes
    an older one there is not modelled. It proves that the callers' own
    logic holds together, and nothing about the service.

    Two things it does as they were measured on a deployed pipeline on
    2026-11-30, because a stand-in that was kinder than the service had
    hidden what the service does. The state of an approval that still waits
    holds no `lastStatusChange`: the time it began to wait is the
    `startTime` of its action execution, which `list_action_executions`
    gives. And an execution can end in its source action, whose state then
    says why in `errorDetails` (`fail_source`): seen on a pipeline whose
    service role had been made seconds before. `hold_source` keeps an
    execution in its source action until `release_source`, as a source
    that is only slow does.

    One object stands for the pipelines of one account and Region.
    `client(caller)` is the same object seen by another caller: what that
    caller decides is on record under its ARN.
    """

    def __init__(self, account: str = "111111111111", region: str = "eu-west-1", caller: str | None = None, shared: dict[str, Any] | None = None) -> None:
        self.account, self.region = account, region
        self.caller = caller or f"arn:aws:iam::{account}:user/operator"
        self._shared = shared if shared is not None else {
            "pipelines": {},
            "tokens": {},
            "calls": [],
            "clock": [1_800_000_000.0],
            "source_failures": [],  # what the next executions' source actions fail with, one for each
            "held_sources": set(),  # the pipelines whose executions stay in their source action
        }
        self.pipelines: dict[str, dict[str, Any]] = self._shared["pipelines"]
        self.calls: list[tuple[str, str]] = self._shared["calls"]  # (operation, caller), in the order they came

    def client(self, caller: str) -> PipelineService:
        return PipelineService(self.account, self.region, caller, self._shared)

    # --- what a test sets up and looks at -------------------------------------------------------

    def _now(self) -> Any:
        import datetime as dt

        self._shared["clock"][0] += 1.0
        return dt.datetime.fromtimestamp(self._shared["clock"][0], dt.timezone.utc)  # noqa: UP017 - also on a Python older than 3.11

    def _called(self, operation: str) -> None:
        self.calls.append((operation, self.caller))

    def _pipeline(self, name: str) -> dict[str, Any]:
        if name not in self.pipelines:
            raise ServiceFailure("PipelineNotFoundException", f"Account '{self.account}' does not have a pipeline with name '{name}'")
        return self.pipelines[name]

    def approvals(self, name: str) -> list[tuple[str, str]]:
        """(stage, action) of every manual approval of a pipeline, in the order an execution meets them."""
        return [
            (stage["name"], action["name"])
            for stage in self.pipelines[name]["declaration"]["stages"]
            for action in stage["actions"]
            if action["actionTypeId"]["category"] == "Approval"
        ]

    def expire(self, name: str) -> None:
        """The time of every approval that waits has run out: it fails, as an approval nobody decided does."""
        for execution in self.pipelines[name]["executions"]:
            if execution["status"] == "InProgress" and execution["waiting"] is not None:
                self._decide(self.pipelines[name], execution, "Failed", None, None)

    def fail_source(self, message: str = "The provided role does not have permissions", times: int = 1) -> None:
        """The next `times` executions that start end in their source action, which says `message`.

        As an execution does whose pipeline's service role cannot read the
        source yet. It never reaches an approval, and nothing starts another.
        """
        self._shared["source_failures"] += [message] * times

    def hold_source(self, name: str) -> None:
        """From now on an execution of this pipeline stays in its source action, on its way, until `release_source`."""
        self._shared["held_sources"].add(name)

    def release_source(self, name: str) -> None:
        """The source actions that were held hand over, and the executions go on to their approval."""
        self._shared["held_sources"].discard(name)
        pipeline = self._pipeline(name)
        for execution in pipeline["executions"]:
            if execution["status"] == "InProgress" and execution.get("in_source"):
                execution["in_source"] = False
                self._source_of(pipeline, execution).update(status="Succeeded", lastUpdateTime=self._now())
        self._advance(pipeline)

    @staticmethod
    def _source_of(pipeline: dict[str, Any], execution: dict[str, Any]) -> dict[str, Any]:
        """The run of the source action in one execution."""
        first = pipeline["declaration"]["stages"][0]["name"]
        return next(run for run in pipeline["actions"] if run["pipelineExecutionId"] == execution["id"] and run["stageName"] == first)

    # --- the operations ---------------------------------------------------------------------------

    def create_pipeline(self, pipeline: dict[str, Any], tags: list[dict[str, str]] | None = None) -> dict[str, Any]:
        self._called("CreatePipeline")
        if pipeline["name"] in self.pipelines:
            raise ServiceFailure("PipelineNameInUseException", "A pipeline with this name already exists")
        if len(pipeline["stages"]) < 2 or pipeline["stages"][0]["actions"][0]["actionTypeId"]["category"] != "Source":
            raise ServiceFailure("InvalidStructureException", "A pipeline has at least two stages, and the first holds its sources")
        self.pipelines[pipeline["name"]] = {"declaration": {**pipeline, "version": 1}, "tags": list(tags or []), "executions": [], "decided": {}, "actions": []}
        # A pipeline that is made starts an execution by itself.
        self._start(self.pipelines[pipeline["name"]], "CreatePipeline")
        return {"pipeline": pipeline, "tags": list(tags or [])}

    def delete_pipeline(self, name: str) -> dict[str, Any]:
        self._called("DeletePipeline")
        self.pipelines.pop(name, None)
        return {}

    def get_pipeline(self, name: str) -> dict[str, Any]:
        self._called("GetPipeline")
        pipeline = self._pipeline(name)
        return {"pipeline": pipeline["declaration"], "metadata": {"pipelineArn": f"arn:aws:codepipeline:{self.region}:{self.account}:{name}"}}

    def list_tags_for_resource(self, resourceArn: str) -> dict[str, Any]:  # noqa: N803 - the SDK's own name
        self._called("ListTagsForResource")
        return {"tags": list(self._pipeline(resourceArn.rsplit(":", 1)[-1])["tags"])}

    def _start(self, pipeline: dict[str, Any], trigger: str) -> dict[str, Any]:
        execution = {
            "id": str(uuid.uuid4()),
            "status": "InProgress",
            "started": self._now(),
            "updated": None,
            "trigger": trigger,
            "waiting": None,  # (stage, action) of the approval it waits at
            "next": 0,  # which of the pipeline's approvals it meets next
            "in_source": False,  # it is still in its source action
        }
        execution["updated"] = execution["started"]
        pipeline["executions"].append(execution)
        first = pipeline["declaration"]["stages"][0]
        # Every run of an action is on record, as the service lists them (`list_action_executions`).
        source = {
            "pipelineExecutionId": execution["id"],
            "actionExecutionId": str(uuid.uuid4()),
            "stageName": first["name"],
            "actionName": first["actions"][0]["name"],
            "status": "InProgress",
            "startTime": execution["started"],
            "lastUpdateTime": execution["started"],
        }
        pipeline["actions"].append(source)
        if self._shared["source_failures"]:
            # The source action is refused: the execution ends there and never reaches an approval.
            message = self._shared["source_failures"].pop(0)
            source.update(status="Failed", lastUpdateTime=self._now(), errorDetails={"code": "PermissionError", "message": message})
            execution["status"], execution["updated"] = "Failed", source["lastUpdateTime"]
        elif pipeline["declaration"]["name"] in self._shared["held_sources"]:
            execution["in_source"] = True
        else:
            source["status"] = "Succeeded"
            self._advance(pipeline)
        return execution

    def _advance(self, pipeline: dict[str, Any]) -> None:
        """Let every execution go as far as it can: a stage holds one execution at a time, and the oldest goes first."""
        approvals = [
            (stage["name"], action["name"])
            for stage in pipeline["declaration"]["stages"]
            for action in stage["actions"]
            if action["actionTypeId"]["category"] == "Approval"
        ]
        for execution in pipeline["executions"]:
            if execution["status"] != "InProgress" or execution["waiting"] is not None or execution.get("in_source"):
                continue
            if execution["next"] >= len(approvals):
                execution["status"], execution["updated"] = "Succeeded", self._now()
                continue
            stage, action = approvals[execution["next"]]
            held = [other for other in pipeline["executions"] if other["status"] == "InProgress" and other["waiting"] and other["waiting"][0] == stage]
            if held:
                continue  # it waits before the stage
            execution["waiting"] = (stage, action)
            token = str(uuid.uuid4())
            self._shared["tokens"][token] = (pipeline["declaration"]["name"], execution["id"], stage, action)
            began = self._now()
            run = {
                "pipelineExecutionId": execution["id"],
                "actionExecutionId": str(uuid.uuid4()),
                "stageName": stage,
                "actionName": action,
                "status": "InProgress",
                "startTime": began,
                "lastUpdateTime": began,
            }
            pipeline["actions"].append(run)
            # While it waits the state says that it is in progress and hands out its token, and holds no
            # time: `lastStatusChange` comes with the decision (measured on a deployed pipeline).
            pipeline["decided"][(stage, action)] = {
                "execution_id": execution["id"],
                "run": run,
                "latest": {"actionExecutionId": run["actionExecutionId"], "status": "InProgress", "token": token},
            }

    def _decide(self, pipeline: dict[str, Any], execution: dict[str, Any], status: str, summary: str | None, by: str | None) -> None:
        stage, action = execution["waiting"]
        latest, run = pipeline["decided"][(stage, action)]["latest"], pipeline["decided"][(stage, action)]["run"]
        self._shared["tokens"].pop(latest.pop("token", None), None)
        changed = self._now()
        latest.update(status=status, lastStatusChange=changed)
        run.update(status=status, lastUpdateTime=changed)
        if summary is not None:
            latest["summary"] = run["summary"] = summary
        if by is not None:
            latest["lastUpdatedBy"] = run["updatedBy"] = by
        execution["waiting"] = None
        if status == "Succeeded":
            execution["next"] += 1
        else:
            execution["status"], execution["updated"] = ("Stopped" if status == "Abandoned" else "Failed"), self._now()
        self._advance(pipeline)

    def start_pipeline_execution(self, name: str, clientRequestToken: str | None = None) -> dict[str, Any]:  # noqa: N803
        self._called("StartPipelineExecution")
        pipeline = self._pipeline(name)
        started = pipeline.setdefault("requests", {})
        if clientRequestToken and clientRequestToken in started:
            return {"pipelineExecutionId": started[clientRequestToken]}
        execution = self._start(pipeline, "StartPipelineExecution")
        if clientRequestToken:
            started[clientRequestToken] = execution["id"]
        return {"pipelineExecutionId": execution["id"]}

    def stop_pipeline_execution(self, pipelineName: str, pipelineExecutionId: str, abandon: bool = False, reason: str = "") -> dict[str, Any]:  # noqa: N803
        self._called("StopPipelineExecution")
        pipeline = self._pipeline(pipelineName)
        if len(reason) > 200:
            raise ServiceFailure("ValidationException", "reason: at most 200 characters")
        found = [execution for execution in pipeline["executions"] if execution["id"] == pipelineExecutionId]
        if not found:
            raise ServiceFailure("PipelineExecutionNotFoundException", "The pipeline execution was not found")
        if found[0]["status"] != "InProgress":
            raise ServiceFailure("PipelineExecutionNotStoppableException", "The pipeline execution is already in a final state")
        if found[0]["waiting"] is not None:
            self._decide(pipeline, found[0], "Abandoned", None, None)
        else:
            found[0]["status"], found[0]["updated"] = "Stopped", self._now()
            if found[0].get("in_source"):
                found[0]["in_source"] = False
                self._source_of(pipeline, found[0]).update(status="Abandoned", lastUpdateTime=found[0]["updated"])
            self._advance(pipeline)
        return {"pipelineExecutionId": pipelineExecutionId}

    def _summary(self, execution: dict[str, Any]) -> dict[str, Any]:
        return {
            "pipelineExecutionId": execution["id"],
            "status": execution["status"],
            "startTime": execution["started"],
            "lastUpdateTime": execution["updated"],
            "sourceRevisions": [{"actionName": "Source", "revisionId": "stand-in-revision", "revisionSummary": "Stand-in source"}],
            "trigger": {"triggerType": execution["trigger"]},
        }

    def list_pipeline_executions(self, pipelineName: str, maxResults: int = 100, **_more: Any) -> dict[str, Any]:  # noqa: N803
        self._called("ListPipelineExecutions")
        newest_first = sorted(self._pipeline(pipelineName)["executions"], key=lambda execution: execution["started"], reverse=True)
        return {"pipelineExecutionSummaries": [self._summary(execution) for execution in newest_first[:maxResults]]}

    def get_pipeline_execution(self, pipelineName: str, pipelineExecutionId: str) -> dict[str, Any]:  # noqa: N803
        self._called("GetPipelineExecution")
        for execution in self._pipeline(pipelineName)["executions"]:
            if execution["id"] == pipelineExecutionId:
                return {"pipelineExecution": {"pipelineName": pipelineName, "pipelineExecutionId": pipelineExecutionId, "status": execution["status"]}}
        raise ServiceFailure("PipelineExecutionNotFoundException", "The pipeline execution was not found")

    def list_action_executions(self, pipelineName: str, filter: dict[str, Any] | None = None, **_more: Any) -> dict[str, Any]:  # noqa: A002, N803
        """Every run of an action, newest first: the source and each approval an execution has met.

        `startTime` is when a run began: for an approval, when it began to
        wait. `filter` narrows the list to the runs of one execution. `input`
        is what the action was given, in the form the API reference gives it
        (`ActionExecutionInput`): the type of the action as the pipeline
        declares it, its settings, its Region, and its role when it names one.
        """
        self._called("ListActionExecutions")
        pipeline = self._pipeline(pipelineName)
        wanted = (filter or {}).get("pipelineExecutionId")
        declared = {(stage["name"], action["name"]): action for stage in pipeline["declaration"]["stages"] for action in stage["actions"]}
        details = []
        for run in sorted(pipeline["actions"], key=lambda run: run["startTime"], reverse=True):
            if wanted not in (None, run["pipelineExecutionId"]):
                continue
            result: dict[str, Any] = {"externalExecutionSummary": run.get("summary")}
            if run.get("errorDetails"):
                result["errorDetails"] = dict(run["errorDetails"])
            action = declared.get((run["stageName"], run["actionName"]), {})
            given: dict[str, Any] = {
                "actionTypeId": dict(action.get("actionTypeId") or {}),
                "configuration": dict(action.get("configuration") or {}),
                "resolvedConfiguration": dict(action.get("configuration") or {}),
                "region": action.get("region") or self.region,
                "inputArtifacts": [],
            }
            for optional in ("roleArn", "namespace"):
                if action.get(optional):
                    given[optional] = action[optional]
            details.append(
                {
                    "pipelineExecutionId": run["pipelineExecutionId"],
                    "actionExecutionId": run["actionExecutionId"],
                    "pipelineVersion": 1,
                    "stageName": run["stageName"],
                    "actionName": run["actionName"],
                    "status": run["status"],
                    "startTime": run["startTime"],
                    "lastUpdateTime": run["lastUpdateTime"],
                    "updatedBy": run.get("updatedBy"),
                    "input": given,
                    "output": {"executionResult": result},
                }
            )
        return {"actionExecutionDetails": details}

    def get_paginator(self, operation: str) -> _Pages:
        return _Pages(getattr(self, operation))

    def get_pipeline_state(self, name: str) -> dict[str, Any]:
        self._called("GetPipelineState")
        pipeline = self._pipeline(name)
        stages = []
        for stage in pipeline["declaration"]["stages"]:
            actions, holder = [], None
            for action in stage["actions"]:
                state: dict[str, Any] = {"actionName": action["name"]}
                decided = pipeline["decided"].get((stage["name"], action["name"]))
                ran = [run for run in pipeline["actions"] if (run["stageName"], run["actionName"]) == (stage["name"], action["name"])]
                if decided is not None:
                    state["latestExecution"] = dict(decided["latest"])
                    holder = decided["execution_id"]
                elif ran:
                    # An action that is no approval: here the source. When it failed it says why.
                    newest = ran[-1]
                    latest: dict[str, Any] = {"actionExecutionId": newest["actionExecutionId"], "status": newest["status"]}
                    if newest["status"] != "InProgress":
                        latest["lastStatusChange"] = newest["lastUpdateTime"]
                    if newest.get("errorDetails"):
                        latest["errorDetails"] = dict(newest["errorDetails"])
                    state["latestExecution"] = latest
                    holder = newest["pipelineExecutionId"]
                actions.append(state)
            stage_state: dict[str, Any] = {"stageName": stage["name"], "inboundTransitionState": {"enabled": True}, "actionStates": actions}
            if holder is not None:
                execution = next(e for e in pipeline["executions"] if e["id"] == holder)
                stage_state["latestExecution"] = {"pipelineExecutionId": holder, "status": execution["status"]}
            stages.append(stage_state)
        return {"pipelineName": name, "pipelineVersion": 1, "stageStates": stages}

    def put_approval_result(self, pipelineName: str, stageName: str, actionName: str, result: dict[str, str], token: str) -> dict[str, Any]:  # noqa: N803
        self._called("PutApprovalResult")
        pipeline = self._pipeline(pipelineName)
        if result.get("status") not in ("Approved", "Rejected") or len(result.get("summary", "")) > 512:
            raise ServiceFailure("ValidationException", "result: status is Approved or Rejected, and summary has at most 512 characters")
        if (stageName, actionName) not in self.approvals(pipelineName):
            raise ServiceFailure("ActionNotFoundException", "The specified action cannot be found")
        # The token of the approval that waits, and no other: one that was used or belongs elsewhere is refused.
        waits = self._shared["tokens"].get(token)
        if waits is None or waits[0] != pipelineName or waits[2:] != (stageName, actionName):
            raise ServiceFailure("InvalidApprovalTokenException", "The approval request already received a response or has expired")
        execution = next(e for e in pipeline["executions"] if e["id"] == waits[1])
        self._decide(pipeline, execution, "Succeeded" if result["status"] == "Approved" else "Failed", result["summary"], self.caller)
        return {"approvedAt": self._now()}
