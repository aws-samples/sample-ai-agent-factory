"""Independent registry approval race and generated enforcement regressions."""

import ast
import socket
import ssl
import threading
import urllib.error
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import boto3
import pytest
from app.models.deployment_models import RuntimeConfig
from app.services import code_generator, litellm_gateway_deployer, outbound_http
from app.services.owned_slug import EntryOwnershipConflict
from app.services.registry_store import DEFAULT_ORG_ID, RegistryEntry, RegistryStore
from moto import mock_aws


def _registry():
    boto3.resource("dynamodb", region_name="us-east-1").create_table(
        TableName="independent-registry-review",
        KeySchema=[{"AttributeName": "org_id", "KeyType": "HASH"}, {"AttributeName": "agent_slug", "KeyType": "RANGE"}],
        AttributeDefinitions=[
            {"AttributeName": "org_id", "AttributeType": "S"},
            {"AttributeName": "agent_slug", "AttributeType": "S"},
        ],
        BillingMode="PAY_PER_REQUEST",
    )
    return RegistryStore("independent-registry-review", "us-east-1")


def test_cached_unchanged_approved_republish_cannot_undo_admin_rejection():
    with mock_aws():
        store = _registry()
        store.put(
            RegistryEntry(
                agent_slug="independent",
                display_name="Reviewed",
                owner_sub="publisher",
                status="approved",
                canvas_snapshot={"name": "Reviewed", "nodes": [], "edges": []},
                reviewed_by="admin",
                reviewed_at="initial-review",
            )
        )
        stale_publisher = store.get(DEFAULT_ORG_ID, "independent")
        store.update(
            DEFAULT_ORG_ID,
            "independent",
            {"status": "rejected", "reviewed_by": "admin", "reviewed_at": "later-rejection"},
            expected_entry=store.get(DEFAULT_ORG_ID, "independent"),
        )
        with pytest.raises(EntryOwnershipConflict):
            store.put(stale_publisher)
        assert store.get(DEFAULT_ORG_ID, "independent").status == "rejected"


def test_unchanged_still_approved_republish_remains_usable():
    with mock_aws():
        store = _registry()
        store.put(
            RegistryEntry(
                agent_slug="independent",
                display_name="Reviewed",
                owner_sub="publisher",
                status="approved",
                canvas_snapshot={"name": "Reviewed", "nodes": [], "edges": []},
                reviewed_by="admin",
                reviewed_at="initial-review",
            )
        )
        publisher = store.get(DEFAULT_ORG_ID, "independent")
        publisher.display_name = "Metadata rename"
        store.put(publisher)
        assert store.get(DEFAULT_ORG_ID, "independent").status == "approved"


@pytest.mark.parametrize("mutation", ["before-read", "before-write"])
def test_reviewed_digest_cannot_approve_changed_actual_canvas(monkeypatch, mutation):
    with mock_aws():
        store = _registry()
        store.put(
            RegistryEntry(
                agent_slug="independent",
                display_name="Reviewed",
                owner_sub="publisher",
                status="pending",
                canvas_snapshot={"name": "Reviewed", "nodes": [], "edges": []},
            )
        )
        reviewed = store.get(DEFAULT_ORG_ID, "independent")
        changed = reviewed.model_copy(
            update={
                "canvas_snapshot": {"name": "Changed", "nodes": [{"id": "write-tool"}], "edges": []},
                "status": "pending",
            }
        )
        if mutation == "before-read":
            store.put(changed)
        else:
            update = store._table.update_item

            def change_before_update(**kwargs):
                store.put(changed)
                return update(**kwargs)

            monkeypatch.setattr(store._table, "update_item", change_before_update)
        with pytest.raises(EntryOwnershipConflict):
            store.update(
                DEFAULT_ORG_ID,
                "independent",
                {
                    "status": "approved",
                    "reviewed_by": "admin",
                    "reviewed_at": "current-review",
                },
                expected_content_digest=reviewed.content_digest,
                expected_entry=store.get(DEFAULT_ORG_ID, "independent"),
            )
        current = store.get(DEFAULT_ORG_ID, "independent")
        assert current.status == "pending"
        assert current.canvas_snapshot["name"] == "Changed"


@pytest.mark.parametrize("legacy", [False, True])
def test_exact_reviewed_canvas_is_approvable_even_without_historical_digest(legacy):
    with mock_aws():
        store = _registry()
        store.put(
            RegistryEntry(
                agent_slug="independent",
                display_name="Reviewed",
                owner_sub="publisher",
                status="pending",
                canvas_snapshot={"name": "Reviewed", "nodes": [], "edges": []},
            )
        )
        if legacy:
            store._table.update_item(
                Key={"org_id": DEFAULT_ORG_ID, "agent_slug": "independent"},
                UpdateExpression="REMOVE content_digest",
            )
        reviewed = store.get(DEFAULT_ORG_ID, "independent")
        approved = store.update(
            DEFAULT_ORG_ID,
            "independent",
            {
                "status": "approved",
                "reviewed_by": "admin",
                "reviewed_at": "current-review",
            },
            expected_content_digest=reviewed.content_digest,
            expected_entry=store.get(DEFAULT_ORG_ID, "independent"),
        )
        assert approved.status == "approved"
        assert approved.reviewed_by == "admin"
        assert approved.content_digest == reviewed.content_digest


@pytest.mark.parametrize("coordinate", [1.0, 1.25])
def test_published_numeric_canvas_token_survives_storage_and_denies_changed_coordinate(coordinate):
    with mock_aws():
        store = _registry()
        published = store.put(
            RegistryEntry(
                agent_slug="numeric",
                display_name="Numeric canvas",
                owner_sub="publisher",
                status="pending",
                canvas_snapshot={"nodes": [{"id": "tool", "position": {"x": coordinate}}], "edges": []},
            )
        )
        current = store.get(DEFAULT_ORG_ID, "numeric")
        assert current.content_digest == published.content_digest
        approved = store.update(
            DEFAULT_ORG_ID,
            "numeric",
            {"status": "approved", "reviewed_by": "admin", "reviewed_at": "numeric-review"},
            expected_content_digest=published.content_digest,
            expected_entry=store.get(DEFAULT_ORG_ID, "numeric"),
        )
        assert approved.status == "approved"
        store.put(
            approved.model_copy(
                update={
                    "status": "pending",
                    "canvas_snapshot": {
                        "nodes": [{"id": "tool", "position": {"x": coordinate + 0.5}}],
                        "edges": [],
                    },
                }
            )
        )
        with pytest.raises(EntryOwnershipConflict):
            store.update(
                DEFAULT_ORG_ID,
                "numeric",
                {"status": "approved"},
                expected_content_digest=published.content_digest,
                expected_entry=store.get(DEFAULT_ORG_ID, "numeric"),
            )


@pytest.mark.parametrize("redirect_status", [301, 302, 303, 307, 308])
def test_litellm_redirect_never_contacts_second_authority_or_forwards_bearer(monkeypatch, redirect_status):
    requests = []

    class Destination(BaseHTTPRequestHandler):
        def do_GET(self):
            requests.append(("destination", self.headers.get("x-litellm-api-key")))
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"{}")

        def log_message(self, *_):
            pass

    with ThreadingHTTPServer(("127.0.0.1", 0), Destination) as destination:
        destination_url = f"http://127.0.0.1:{destination.server_port}/not-authorized"

        class Initial(BaseHTTPRequestHandler):
            def do_GET(self):
                requests.append(("initial", self.headers.get("x-litellm-api-key")))
                self.send_response(redirect_status)
                self.send_header("Location", destination_url)
                self.end_headers()

            def log_message(self, *_):
                pass

        with ThreadingHTTPServer(("127.0.0.1", 0), Initial) as initial:
            threads = [
                threading.Thread(target=destination.serve_forever, daemon=True),
                threading.Thread(target=initial.serve_forever, daemon=True),
            ]
            for thread in threads:
                thread.start()
            initial_url = f"https://127.0.0.1:{initial.server_port}/approved"
            validated = []
            monkeypatch.setattr(
                litellm_gateway_deployer, "_validate_outbound_url", lambda url, *_a, **_k: validated.append(url) or url
            )
            # The transport accepts HTTPS only and pins a validated public peer. The first
            # loopback listener stands in for the approved hop, so only the resolver and
            # the TLS layer are substituted here; public-address validation and certificate
            # checks have their own tests. The redirect still names a plain-HTTP listener:
            # a transport that followed it would leave the pinned peer and hand the
            # bearer to that second authority, which is what this test must see.
            monkeypatch.setattr(
                outbound_http,
                "_resolve_public_addresses",
                lambda host, port: [(socket.AF_INET, socket.SOCK_STREAM, socket.IPPROTO_TCP, "", ("127.0.0.1", port))],
            )

            class LocalTls:
                def wrap_socket(self, connection, *, server_hostname):
                    assert server_hostname == "127.0.0.1"
                    return connection

            monkeypatch.setattr(ssl, "create_default_context", LocalTls)
            try:
                with pytest.raises(urllib.error.HTTPError):
                    litellm_gateway_deployer._get_json(initial_url, "independent-fake-control")
                assert validated == [initial_url]
                assert requests == [("initial", "Bearer independent-fake-control")]
            finally:
                initial.shutdown()
                destination.shutdown()
                for thread in threads:
                    thread.join(timeout=2)


@pytest.mark.parametrize("tools", [[], ["memory"], ["gateway"], ["a2a"], ["browser"]])
def test_mandatory_hook_is_installed_on_each_generated_agent_without_optional_tool(tools):
    code = code_generator.generate_agent_code(
        RuntimeConfig(name="independent", model={"modelId": "us.anthropic.claude-sonnet-5"}),
        tools=tools,
        portable=True,
        gateway_config={"gatewayUrl": "https://reviewed.example/mcp"} if "gateway" in tools else None,
        a2a_config={"peerAllowlist": ["https://reviewed.example"]} if "a2a" in tools else None,
    )
    calls = [
        node
        for node in ast.walk(ast.parse(code))
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "Agent"
    ]
    assert calls
    for call in calls:
        hooks = next(keyword.value for keyword in call.keywords if keyword.arg == "hooks")
        assert any(isinstance(node, ast.Name) and node.id == "_APPROVAL_HOOKS" for node in ast.walk(hooks))
        tool_expressions = [keyword.value for keyword in call.keywords if keyword.arg == "tools"]
        assert not any(
            isinstance(node, ast.Name) and node.id == "human_approval"
            for expression in tool_expressions
            for node in ast.walk(expression)
        )
