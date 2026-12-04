"""Independent regressions for the remaining Self-Service remediation boundaries."""

import socket
import ssl
import subprocess
import threading
from datetime import datetime, timezone
from types import SimpleNamespace

import boto3
import pytest
from app.models import WorkflowDefinition
from app.services import dynamodb_storage as ddb
from app.services import trigger_runtime
from app.services.codegen_templates import dynamic_tools_impl as web
from app.services.storage import WorkflowRevisionConflict
from app.services.validation import ValidationEngine
from fastapi import Request
from moto import mock_aws

ARN = "arn:aws:secretsmanager:us-east-1:123456789012:secret:independent-AbCdEf"


def _workflow(owner="owner", *, component=None, reference=ARN):
    now = datetime.now(timezone.utc)
    nodes = []
    if component:
        credentials = {"client_id": "client", "client_secret_ref": reference}
        if component == "identity":
            data = {
                "component_type": "identity",
                "name": "independent",
                "credential_type": "oauth2",
                "oauth2_config": {"provider": "google", **credentials},
            }
        else:
            data = {
                "component_type": "gateway",
                "name": "independent",
                "target_type": "openapi",
                "target_config": {"type": "openapi", "spec_content": '{"openapi":"3.0.0","paths":{}}'},
                "oauth2_credentials": {"discovery_url": "https://idp.example/discovery", **credentials},
            }
        nodes = [{"id": "node", "type": component, "position": {"x": 0, "y": 0}, "data": data}]
    return {
        "id": "independent-remaining",
        "name": "Independent",
        "version": "1.0.0",
        "owner_sub": owner,
        "nodes": nodes,
        "edges": [],
        "metadata": {"author": "Independent", "awsRegion": "us-east-1"},
        "created_at": now,
        "updated_at": now,
    }


@pytest.mark.parametrize("component", ["identity", "gateway"])
def test_historical_identity_literals_are_readable_for_owner_repair(component):
    """A historical valid canvas must remain repairable after its credential is removed."""
    data = _workflow(component=component, reference="historical-literal-to-remove")
    hydrated = WorkflowDefinition.model_validate(data)
    assert "historical-literal-to-remove" not in hydrated.model_dump_json()
    assert hydrated.nodes[0].type.value == component
    validation = ValidationEngine().validate_workflow(hydrated)
    assert validation.is_valid is False
    assert any(error.field.endswith("client_secret_ref") and error.severity == "error" for error in validation.errors)


@pytest.mark.parametrize("component", ["identity", "gateway"])
def test_legitimate_identity_secret_reference_remains_usable(component):
    hydrated = WorkflowDefinition.model_validate(_workflow(component=component))
    assert ARN in hydrated.model_dump_json()
    assert ValidationEngine().validate_workflow(hydrated).is_valid is True


def test_revision_zero_update_cannot_resurrect_deleted_workflow(monkeypatch):
    """Deletion during the conditional put must revoke the earlier authorized model."""
    with mock_aws():
        boto3.resource("dynamodb", region_name="us-east-1").create_table(
            TableName="independent-remaining-workflows",
            KeySchema=[{"AttributeName": "workflow_id", "KeyType": "HASH"}],
            AttributeDefinitions=[{"AttributeName": "workflow_id", "AttributeType": "S"}],
            BillingMode="PAY_PER_REQUEST",
        )
        store = ddb.DynamoDBWorkflowStorage("independent-remaining-workflows", "us-east-1")
        created = store.create(WorkflowDefinition.model_validate(_workflow()))
        conditional_put = ddb._conditional_put_item

        def delete_before_put(table, item, **kwargs):
            table.delete_item(Key={"workflow_id": created.id})
            return conditional_put(table, item, **kwargs)

        monkeypatch.setattr(ddb, "_conditional_put_item", delete_before_put)
        with pytest.raises(WorkflowRevisionConflict):
            store.update(created.id, created.model_copy(update={"name": "Delayed stale update"}))
        assert store.get(created.id) is None


def test_revision_zero_update_cannot_replace_new_owner_after_same_id_reimport(monkeypatch):
    """An imported document may reuse a now-free id; its new owner is a separate authority."""
    with mock_aws():
        boto3.resource("dynamodb", region_name="us-east-1").create_table(
            TableName="independent-remaining-workflows",
            KeySchema=[{"AttributeName": "workflow_id", "KeyType": "HASH"}],
            AttributeDefinitions=[{"AttributeName": "workflow_id", "AttributeType": "S"}],
            BillingMode="PAY_PER_REQUEST",
        )
        store = ddb.DynamoDBWorkflowStorage("independent-remaining-workflows", "us-east-1")
        created = store.create(WorkflowDefinition.model_validate(_workflow()))
        conditional_put = ddb._conditional_put_item

        def reimport_before_put(table, item, **kwargs):
            replacement = WorkflowDefinition.model_validate(_workflow("new-owner"))
            table.put_item(Item=ddb._serialize_workflow(replacement))
            return conditional_put(table, item, **kwargs)

        monkeypatch.setattr(ddb, "_conditional_put_item", reimport_before_put)
        with pytest.raises(WorkflowRevisionConflict):
            store.update(created.id, created.model_copy(update={"name": "Delayed stale update"}))
        assert store.get(created.id).owner_sub == "new-owner"


@pytest.mark.parametrize("owner", ["owner", "new-owner"])
def test_same_revision_new_incarnation_is_not_authority_to_save_old_model(owner):
    """The storage reread must not reauthorize an older server-loaded model."""
    with mock_aws():
        boto3.resource("dynamodb", region_name="us-east-1").create_table(
            TableName="independent-remaining-workflows",
            KeySchema=[{"AttributeName": "workflow_id", "KeyType": "HASH"}],
            AttributeDefinitions=[{"AttributeName": "workflow_id", "AttributeType": "S"}],
            BillingMode="PAY_PER_REQUEST",
        )
        store = ddb.DynamoDBWorkflowStorage("independent-remaining-workflows", "us-east-1")
        old = store.create(WorkflowDefinition.model_validate(_workflow()))
        store.delete(old.id)
        new = store.create(WorkflowDefinition.model_validate(_workflow(owner)))
        with pytest.raises(WorkflowRevisionConflict):
            store.update(old.id, old.model_copy(update={"name": "Old authorized model"}))
        assert store.get(old.id).created_at == new.created_at
        assert store.get(old.id).owner_sub == owner


@pytest.mark.parametrize("host", ["public.example", "wrong.example"])
def test_native_pinned_tls_verifies_original_hostname_and_preserves_host(monkeypatch, tmp_path, host):
    """A locally trusted certificate proves both the legitimate TLS path and hostname rejection."""
    key = tmp_path / "key.pem"
    certificate = tmp_path / "certificate.pem"
    subprocess.run(
        [
            "openssl",
            "req",
            "-x509",
            "-newkey",
            "rsa:2048",
            "-nodes",
            "-keyout",
            str(key),
            "-out",
            str(certificate),
            "-subj",
            "/CN=public.example",
            "-addext",
            "subjectAltName=DNS:public.example",
            "-days",
            "1",
        ],
        check=True,
        capture_output=True,
    )
    server_context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    server_context.load_cert_chain(certificate, key)
    client_context = ssl.create_default_context(cafile=str(certificate))
    assert client_context.check_hostname
    assert client_context.verify_mode == ssl.CERT_REQUIRED
    monkeypatch.setattr(web.ssl, "create_default_context", lambda: client_context)
    observed = []
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen()
        listener.settimeout(3)
        port = listener.getsockname()[1]

        def serve():
            connection, _ = listener.accept()
            try:
                with server_context.wrap_socket(connection, server_side=True) as secure:
                    observed.append(secure.recv(8192))
                    secure.sendall(b"HTTP/1.1 200 OK\r\nContent-Length: 5\r\nConnection: close\r\n\r\nhello")
            except ssl.SSLError:
                connection.close()

        thread = threading.Thread(target=serve, daemon=True)
        thread.start()
        record = (socket.AF_INET, socket.SOCK_STREAM, socket.IPPROTO_TCP, "", ("127.0.0.1", port))
        if host == "public.example":
            assert web._http_get(f"https://{host}:{port}/", timeout=3, retries=0, address_records=[record]) == b"hello"
        else:
            with pytest.raises(web.ToolUnavailable, match="The read-only dependency request failed") as failure:
                web._http_get(f"https://{host}:{port}/", timeout=3, retries=0, address_records=[record])
            assert isinstance(failure.value.__cause__, ssl.SSLCertVerificationError)
            assert "Hostname mismatch" in failure.value.__cause__.verify_message
        thread.join(timeout=3)
        assert not thread.is_alive()
    if host == "public.example":
        assert f"Host: {host}:{port}\r\n".encode() in observed[0]
    else:
        assert not observed


@pytest.mark.parametrize("group", ["g-users-default", "editor", "registry-admin", "org-admin"])
def test_shared_event_authority_is_server_admin_even_with_advisory_rbac(monkeypatch, group):
    from app.routers.triggers import _shared_event_admin

    monkeypatch.setenv("RBAC_ENFORCE", "false")
    request = Request(
        {
            "type": "http",
            "aws.event": {
                "requestContext": {"authorizer": {"jwt": {"claims": {"cognito:groups": group}}}},
            },
        }
    )
    assert _shared_event_admin(request) is (group == "org-admin")


@pytest.mark.parametrize("authorized", [False, "true", 1, None])
@pytest.mark.parametrize("kind", ["eventbridge", "s3"])
def test_legacy_or_forged_event_source_authority_never_reaches_deployment(monkeypatch, kind, authorized):
    trigger = SimpleNamespace(type=kind, event_source_authorized=authorized)
    monkeypatch.setattr(
        trigger_runtime,
        "_deployment_for_trigger",
        lambda *_: pytest.fail("Unauthorized shared events must be quarantined"),
    )
    with pytest.raises(trigger_runtime.TriggerDispatchError, match="administrator"):
        trigger_runtime.invoke_trigger(trigger, {"detail": {"owner": "foreign"}})
