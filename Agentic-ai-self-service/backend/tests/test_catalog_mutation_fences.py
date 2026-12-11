"""Causal catalog races against moto's real conditional-write evaluator.

Each interposition represents an authorized original owner deleting a name,
then an ordinary publisher creating a new item at that released name. Tests
pause an API request after its authorization read and before its store call,
or immediately before the conditional DynamoDB write. No live AWS is used.
"""

from __future__ import annotations

import pytest
from app.routers import prompts, registry
from app.services import prompt_library_store, registry_store
from app.services.auth import get_caller_sub
from app.services.owned_slug import EntryOwnershipConflict
from app.services.prompt_library_store import PromptEntry, PromptLibraryStore, PromptVersion
from app.services.registry_providers.dynamo import DynamoRegistryProvider
from app.services.registry_store import DEFAULT_ORG_ID, RegistryEntry, RegistryStore
from fastapi import FastAPI
from fastapi.testclient import TestClient
from moto import mock_aws

from tests.registry_fakes import registry_snapshot_body
from tests.test_prompt_library import _create_table as create_prompt_table
from tests.test_registry_store import _create_table as create_registry_table


@pytest.fixture
def stores(monkeypatch):
    with mock_aws():
        create_prompt_table()
        create_registry_table()
        ps = PromptLibraryStore("PromptLibrary", "us-east-1")
        rs = RegistryStore("AgentRegistry", "us-east-1")
        monkeypatch.setattr(prompt_library_store, "_prompt_library_store", ps)
        monkeypatch.setattr(registry_store, "_registry_store", rs)
        monkeypatch.setattr(registry, "get_registry_provider", DynamoRegistryProvider)
        yield ps, rs


def client(caller="alice", *, admin=False):
    app = FastAPI()
    app.include_router(prompts.router)
    app.include_router(registry.router)
    app.dependency_overrides[get_caller_sub] = lambda: caller
    app.dependency_overrides[registry.caller_is_admin] = lambda: admin
    return TestClient(app)


def prompt_entry(owner="alice"):
    return PromptEntry(
        prompt_name="reused-name",
        display_name="Reused Name",
        owner_sub=owner,
        versions=[PromptVersion(version_id="initial-version", body="Original body", created_by=owner)],
        default_version_id="initial-version",
    )


def registry_entry(owner="alice"):
    return RegistryEntry(
        agent_slug="reused-name",
        display_name="Reused Name",
        owner_sub=owner,
        status="pending",
        canvas_snapshot=registry_snapshot_body("Reused Name"),
    )


def replace(store, model):
    key_name = "prompt_name" if isinstance(model, PromptEntry) else "agent_slug"
    store._table.delete_item(Key={"org_id": DEFAULT_ORG_ID, key_name: "reused-name"})
    replacement = store.put(model)
    return replacement


@pytest.mark.parametrize("owner", ["alice", "bob"])
@pytest.mark.parametrize(
    ("method", "verb", "path", "body"),
    [
        ("add_version", "post", "/api/prompts/reused-name/versions", {"body": "Injected body"}),
        ("update", "put", "/api/prompts/reused-name", {"description": "Injected metadata"}),
        ("delete", "delete", "/api/prompts/reused-name", None),
        ("put", "post", "/api/prompts", {"display_name": "Reused Name", "body": "Injected body"}),
    ],
)
def test_prompt_request_cannot_mutate_replacement(stores, monkeypatch, owner, method, verb, path, body):
    ps, _ = stores
    ps.put(prompt_entry())
    original = getattr(ps, method)
    replacement = prompt_entry(owner).model_copy(
        update={"description": "Replacement metadata", "versions": [PromptVersion(version_id="new", body="New body")]}
    )
    ran = False

    def raced(*args, **kwargs):
        nonlocal ran
        if not ran:
            ran = True
            replace(ps, replacement)
        return original(*args, **kwargs)

    monkeypatch.setattr(ps, method, raced)
    resp = getattr(client(), verb)(path, **({"json": body} if body else {}))
    assert resp.status_code == 409, resp.text
    current = ps.get(DEFAULT_ORG_ID, "reused-name")
    assert current.owner_sub == owner
    assert current.description == "Replacement metadata"
    assert [v.body for v in current.versions] == ["New body"]


@pytest.mark.parametrize("owner", ["alice", "bob"])
@pytest.mark.parametrize(
    ("method", "verb", "path", "body"),
    [
        ("update", "put", "/api/registry/reused-name", {"description": "Injected metadata"}),
        ("delete", "delete", "/api/registry/reused-name", None),
        (
            "put",
            "post",
            "/api/registry",
            {"display_name": "Reused Name", "canvas_snapshot": registry_snapshot_body("Reused Name")},
        ),
    ],
)
def test_registry_request_cannot_mutate_replacement(stores, monkeypatch, owner, method, verb, path, body):
    _, rs = stores
    rs.put(registry_entry())
    original = getattr(rs, method)
    replacement = registry_entry(owner).model_copy(update={"description": "Replacement metadata"})
    ran = False

    def raced(*args, **kwargs):
        nonlocal ran
        if not ran:
            ran = True
            replace(rs, replacement)
        return original(*args, **kwargs)

    monkeypatch.setattr(rs, method, raced)
    resp = getattr(client(), verb)(path, **({"json": body} if body else {}))
    assert resp.status_code == 409, resp.text
    current = rs.get(DEFAULT_ORG_ID, "reused-name")
    assert current.owner_sub == owner
    assert current.description == "Replacement metadata"


@pytest.mark.parametrize("replacement", [False, True])
def test_clone_telemetry_never_recreates_deleted_or_changes_replaced_row(stores, monkeypatch, replacement):
    _, rs = stores
    rs.put(registry_entry())
    original = rs.increment_usage

    def raced(*args, **kwargs):
        rs._table.delete_item(Key={"org_id": DEFAULT_ORG_ID, "agent_slug": "reused-name"})
        if replacement:
            rs.put(registry_entry("bob"))
        return original(*args, **kwargs)

    monkeypatch.setattr(rs, "increment_usage", raced)
    resp = client().post("/api/registry/reused-name/clone")
    assert resp.status_code == 200, resp.text
    row = rs._table.get_item(Key={"org_id": DEFAULT_ORG_ID, "agent_slug": "reused-name"}).get("Item")
    if replacement:
        assert row["owner_sub"] == "bob"
        assert row["usage_count"] == 0
    else:
        assert row is None
    assert client().get("/api/registry").status_code == 200
    assert client(admin=True).get("/api/registry?scope=pending").status_code == 200


def test_usage_cannot_add_fields_to_an_existing_malformed_row(stores):
    _, rs = stores
    expected = rs.put(registry_entry())
    malformed = {"org_id": DEFAULT_ORG_ID, "agent_slug": "reused-name", "usage_count": 1}
    rs._table.put_item(Item=malformed)
    rs.increment_usage(DEFAULT_ORG_ID, "reused-name", expected_entry=expected)
    actual = rs._table.get_item(Key={"org_id": DEFAULT_ORG_ID, "agent_slug": "reused-name"})["Item"]
    assert actual == malformed


@pytest.mark.parametrize("operation", ["approve", "reject"])
def test_admin_review_cannot_move_to_a_recreated_identical_canvas(stores, monkeypatch, operation):
    _, rs = stores
    original_entry = rs.put(registry_entry())
    original = rs.update

    def raced(*args, **kwargs):
        replace(rs, registry_entry("bob"))
        return original(*args, **kwargs)

    monkeypatch.setattr(rs, "update", raced)
    body = (
        {"expected_content_digest": original_entry.content_digest}
        if operation == "approve"
        else {"reason": "Old review"}
    )
    resp = client("admin", admin=True).post(f"/api/registry/reused-name/{operation}", json=body)
    assert resp.status_code == 409, resp.text
    current = rs.get(DEFAULT_ORG_ID, "reused-name")
    assert current.owner_sub == "bob"
    assert current.status == "pending"
    assert current.reviewed_by is None


@pytest.mark.parametrize("explicit_empty_id", [False, True])
def test_usage_assigns_identity_to_a_valid_legacy_row(stores, explicit_empty_id):
    _, rs = stores
    legacy = registry_store._serialize(registry_entry())
    legacy.pop("entry_id")
    legacy.pop("revision")
    if explicit_empty_id:
        legacy["entry_id"] = ""
    rs._table.put_item(Item=legacy)
    expected = rs.get(DEFAULT_ORG_ID, "reused-name")
    rs.increment_usage(DEFAULT_ORG_ID, "reused-name", expected_entry=expected)
    actual = rs.get(DEFAULT_ORG_ID, "reused-name")
    assert actual.entry_id
    assert actual.usage_count == 1
    # A second old request cannot change the migrated row.
    rs.increment_usage(DEFAULT_ORG_ID, "reused-name", expected_entry=expected)
    assert rs.get(DEFAULT_ORG_ID, "reused-name").usage_count == 1


def _historical_catalog_rows(store):
    store.put(
        RegistryEntry(
            agent_slug="valid-shared",
            display_name="Shared",
            owner_sub="alice",
            visibility="public",
            status="approved",
            canvas_snapshot=registry_snapshot_body("Shared"),
        )
    )
    store.put(
        RegistryEntry(
            agent_slug="valid-pending",
            display_name="Pending",
            owner_sub="bob",
            visibility="private",
            status="pending",
            canvas_snapshot=registry_snapshot_body("Pending"),
        )
    )
    poison = [
        {"org_id": DEFAULT_ORG_ID, "agent_slug": "historical-counter-only", "usage_count": 1},
        {
            "org_id": DEFAULT_ORG_ID,
            "agent_slug": "historical-indexed-invalid",
            "owner_sub": "alice",
            "visibility": "public",
            "display_name": "",
            "description": "sensitive-body-must-not-appear",
            "source": "sensitive-provider-must-not-appear",
        },
    ]
    for row in poison:
        store._table.put_item(Item=row)
    return poison


@pytest.mark.parametrize(
    ("query", "argument", "expected"),
    [
        ("list_for_org", DEFAULT_ORG_ID, {"valid-shared", "valid-pending"}),
        ("list_pending", DEFAULT_ORG_ID, {"valid-pending"}),
        ("list_for_owner", "alice", {"valid-shared"}),
        ("list_public", None, {"valid-shared"}),
    ],
)
def test_historical_invalid_rows_do_not_block_valid_catalog_queries(stores, caplog, query, argument, expected):
    _, rs = stores
    poison = _historical_catalog_rows(rs)
    caplog.clear()
    with caplog.at_level("WARNING", logger="app.services.registry_store"):
        result = getattr(rs, query)(argument) if argument else getattr(rs, query)()
    assert {entry.agent_slug for entry in result} == expected
    diagnostics = [r for r in caplog.records if r.name == "app.services.registry_store"]
    assert len(diagnostics) == 1
    assert "invalid catalog row" in diagnostics[0].getMessage()
    assert diagnostics[0].exc_info is None
    for sensitive in (
        "historical-counter-only",
        "historical-indexed-invalid",
        "sensitive-body-must-not-appear",
        "sensitive-provider-must-not-appear",
        "alice",
        "bob",
        "display_name",
        "owner_sub",
        "ValidationError",
    ):
        assert sensitive not in caplog.text
    for row in poison:
        actual = rs._table.get_item(Key={"org_id": DEFAULT_ORG_ID, "agent_slug": row["agent_slug"]})["Item"]
        assert actual == row, "read isolation must leave persistence for controlled operator repair"


def test_historical_poison_preserves_browse_visibility_and_admin_pending_queue(stores, caplog):
    _, rs = stores
    _historical_catalog_rows(rs)
    caplog.clear()
    with caplog.at_level("WARNING", logger="app.services.registry_store"):
        response = client().get("/api/registry")
        pending = client("reviewer", admin=True).get("/api/registry?scope=pending")
    assert response.status_code == 200, response.text
    assert {row["agent_slug"] for row in response.json()} == {"valid-shared"}
    assert pending.status_code == 200, pending.text
    assert {row["agent_slug"] for row in pending.json()} == {"valid-pending"}
    assert response.json()[0]["source"] == "platform"
    for output in (response.text, pending.text, caplog.text):
        for hidden in (
            "historical-counter-only",
            "historical-indexed-invalid",
            "sensitive-body-must-not-appear",
            "sensitive-provider-must-not-appear",
        ):
            assert hidden not in output


def test_historical_row_isolation_does_not_hide_a_backend_query_failure(stores, monkeypatch):
    from botocore.exceptions import ClientError

    _, rs = stores
    _historical_catalog_rows(rs)

    def unavailable(**kwargs):
        raise ClientError({"Error": {"Code": "ProvisionedThroughputExceededException"}}, "Query")

    monkeypatch.setattr(rs._table, "query", unavailable)
    with pytest.raises(ClientError):
        rs.list_for_org(DEFAULT_ORG_ID)


def test_independent_clone_requests_share_a_snapshot_and_preserve_valid_fields(stores):
    _, rs = stores
    # Both requests authorize before either atomic increment. Usage telemetry
    # does not advance revision, so both conditions remain valid.
    expected = rs.put(registry_entry())
    original = rs._table.get_item(Key={"org_id": DEFAULT_ORG_ID, "agent_slug": "reused-name"})["Item"]
    rs.increment_usage(DEFAULT_ORG_ID, "reused-name", expected_entry=expected)
    rs.increment_usage(DEFAULT_ORG_ID, "reused-name", expected_entry=expected)
    current = rs._table.get_item(Key={"org_id": DEFAULT_ORG_ID, "agent_slug": "reused-name"})["Item"]
    assert current.pop("usage_count") == 2
    original.pop("usage_count")
    assert current == original


@pytest.mark.parametrize(
    ("kind", "operation"),
    [("prompt", "update"), ("prompt", "delete"), ("prompt", "promote"), ("registry", "update"), ("registry", "delete")],
)
def test_replacement_between_read_and_atomic_write_is_fenced(stores, monkeypatch, kind, operation):
    ps, rs = stores
    store = ps if kind == "prompt" else rs
    model = prompt_entry() if kind == "prompt" else registry_entry()
    authorized = store.put(model)
    write_name = "delete_item" if operation == "delete" else ("put_item" if kind == "prompt" else "update_item")
    write = getattr(store._table, write_name)
    ran = False

    def raced(**kwargs):
        nonlocal ran
        if not ran:
            ran = True
            replace(store, prompt_entry() if kind == "prompt" else registry_entry())
        return write(**kwargs)

    monkeypatch.setattr(store._table, write_name, raced)
    with pytest.raises(EntryOwnershipConflict):
        if operation == "delete":
            store.delete(DEFAULT_ORG_ID, "reused-name", expected_entry=authorized)
        elif operation == "promote":
            store.promote(DEFAULT_ORG_ID, "reused-name", "initial-version", expected_entry=authorized)
        else:
            store.update(DEFAULT_ORG_ID, "reused-name", {"description": "Injected"}, expected_entry=authorized)
    assert store.get(DEFAULT_ORG_ID, "reused-name").description == ""


@pytest.mark.parametrize("kind", ["prompt", "registry"])
@pytest.mark.parametrize("explicit_empty_id", [False, True])
def test_legacy_first_mutation_assigns_identity_and_old_snapshot_is_stale(stores, kind, explicit_empty_id):
    ps, rs = stores
    store = ps if kind == "prompt" else rs
    model = prompt_entry() if kind == "prompt" else registry_entry()
    serializer = prompt_library_store._serialize if kind == "prompt" else registry_store._serialize
    legacy = serializer(model)
    legacy.pop("entry_id")
    legacy.pop("revision")
    if explicit_empty_id:
        legacy["entry_id"] = ""
        legacy["revision"] = 0
    store._table.put_item(Item=legacy)
    key = model.prompt_name if kind == "prompt" else model.agent_slug
    expected = store.get(DEFAULT_ORG_ID, key)
    updated = store.update(DEFAULT_ORG_ID, key, {"description": "Legitimate owner edit"}, expected_entry=expected)
    assert updated.entry_id
    assert updated.revision == 1
    assert updated.owner_sub == "alice"
    with pytest.raises(EntryOwnershipConflict):
        store.delete(DEFAULT_ORG_ID, key, expected_entry=expected)
    assert store.get(DEFAULT_ORG_ID, key).description == "Legitimate owner edit"


@pytest.mark.parametrize("kind", ["prompt", "registry"])
def test_concurrent_metadata_edit_cannot_overwrite_new_revision(stores, kind):
    ps, rs = stores
    store = ps if kind == "prompt" else rs
    original = store.put(prompt_entry() if kind == "prompt" else registry_entry())
    key = "reused-name"
    winner = store.update(DEFAULT_ORG_ID, key, {"description": "Winning edit"}, expected_entry=original)
    with pytest.raises(EntryOwnershipConflict):
        store.update(DEFAULT_ORG_ID, key, {"description": "Stale edit"}, expected_entry=original)
    assert store.get(DEFAULT_ORG_ID, key).description == winner.description


def test_owner_versioning_republish_and_shared_clone_still_work(stores):
    ps, rs = stores
    owner = client()
    created = owner.post("/api/prompts", json={"display_name": "Reusable", "body": "v1"})
    assert created.status_code == 200, created.text
    added = owner.post("/api/prompts/reusable/versions", json={"body": "v2"})
    assert added.status_code == 200, added.text
    version_id = added.json()["version_id"]
    assert owner.post(f"/api/prompts/reusable/promote/{version_id}").status_code == 200
    assert client("bob").get("/api/prompts/reusable/resolve").json()["body"] == "v2"
    assert owner.post("/api/prompts", json={"display_name": "Reusable", "body": "v3"}).status_code == 200
    assert owner.delete("/api/prompts/reusable").status_code == 200
    assert ps.get(DEFAULT_ORG_ID, "reusable") is None
    created = owner.post(
        "/api/registry", json={"display_name": "Reusable", "canvas_snapshot": registry_snapshot_body("Reusable")}
    )
    assert created.status_code == 200, created.text
    approved = client("reviewer", admin=True).post(
        "/api/registry/reusable/approve", json={"expected_content_digest": created.json()["content_digest"]}
    )
    assert approved.status_code == 200, approved.text
    assert client("bob").post("/api/registry/reusable/clone").status_code == 200
    assert rs.get(DEFAULT_ORG_ID, "reusable").usage_count == 1
    assert owner.put("/api/registry/reusable", json={"description": "Owner edit"}).status_code == 200
    assert owner.delete("/api/registry/reusable").status_code == 200
    assert rs.get(DEFAULT_ORG_ID, "reusable") is None
