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
                     function of the API answers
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
        if target == "/config.json":
            # Behind the distribution the web application calls the API on its own origin.
            config = {
                "apiBaseUrl": self.configured_api or ("/api/v1" if self.edge else self.api),
                "features": {"readOnly": not self.governed, "governedActions": self.governed},
            }
            return 200, config, SITE_HEADERS
        if target.startswith("/assets/"):
            return 404, b"not found", {"content-type": "text/plain"}
        return 200, b"<!doctype html><html><body>portal</body></html>", {"content-type": "text/html", **SITE_HEADERS}
