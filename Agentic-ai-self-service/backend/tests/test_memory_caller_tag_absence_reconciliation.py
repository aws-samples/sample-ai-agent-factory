"""A tag-read failure permits no mutation; exact native memory absence is required."""

from unittest.mock import MagicMock

import pytest
from app.services.deletion_confirmation import delete_memory_confirmed
from app.services.resource_ownership import (
    OWNER_SUB_HASH_TAG_KEY,
    ResourceDeletionRefused,
    owner_sub_hash,
    owner_tags,
)
from botocore.exceptions import ClientError, EndpointConnectionError

MEMORY = "memory-AbCdEf1234"
OWNER = "memory-delete-owner"
ARN = "arn:aws:bedrock-agentcore:us-east-1:123456789012:memory/" + MEMORY


def error(code, status, request_id="native-request-id", operation="GetMemory"):
    return ClientError(
        {
            "Error": {"Code": code, "Message": "Native read rejected"},
            "ResponseMetadata": {"HTTPStatusCode": status, "RequestId": request_id, "RetryAttempts": 0},
        },
        operation,
    )


def client_for(second_memory_read):
    client = MagicMock()
    client.get_memory.side_effect = [
        {"memory": {"id": MEMORY, "arn": ARN, "status": "DELETING"}},
        second_memory_read,
    ]
    client.list_tags_for_resource.side_effect = [
        {"tags": owner_tags("us-east-1", {OWNER_SUB_HASH_TAG_KEY: owner_sub_hash(OWNER)})},
        error("NotFoundException", 404, operation="ListTagsForResource"),
    ]
    return client


def call(client):
    delete_memory_confirmed(
        client, MEMORY, region="us-east-1", owner_sub=OWNER, confirmation_attempts=1, delay_seconds=0
    )


def test_exact_native_absence_after_second_tag_error_completes_without_delete():
    client = client_for(error("ResourceNotFoundException", 404))
    call(client)
    assert client.get_memory.call_args_list == [
        ((), {"memoryId": MEMORY}),
        ((), {"memoryId": MEMORY}),
    ]
    assert client.list_tags_for_resource.call_count == 2
    client.delete_memory.assert_not_called()


@pytest.mark.parametrize(
    "readback",
    [
        {"memory": {"id": MEMORY, "arn": ARN, "status": "DELETING"}},
        {},
        None,
        error("AccessDeniedException", 403),
        error("ThrottlingException", 429),
        error("ResourceNotFoundException", 503),
        error("ResourceNotFoundException", 404, ""),
        error("ResourceNotFoundException", 404, "   "),
        error("NotFoundException", 404),
        RuntimeError("ResourceNotFoundException: resource does not exist"),
        EndpointConnectionError(endpoint_url="https://bedrock-agentcore-control.us-east-1.amazonaws.com"),
    ],
)
def test_every_present_ambiguous_or_unqualified_read_preserves_refusal(readback):
    client = client_for(readback)
    with pytest.raises(ResourceDeletionRefused, match="caller ownership tags could not be read"):
        call(client)
    assert client.get_memory.call_count == 2
    client.get_memory.assert_called_with(memoryId=MEMORY)
    client.delete_memory.assert_not_called()


def test_initial_foreign_stack_cannot_enter_the_reconciliation_branch():
    client = client_for(error("ResourceNotFoundException", 404))
    client.list_tags_for_resource.side_effect = [{"tags": {"OwnerStack": "foreign"}}]
    with pytest.raises(ResourceDeletionRefused, match="ownership"):
        call(client)
    assert client.get_memory.call_count == 1
    assert client.list_tags_for_resource.call_count == 1
    client.delete_memory.assert_not_called()


def test_current_wrong_caller_cannot_enter_the_reconciliation_branch():
    client = client_for(error("ResourceNotFoundException", 404))
    tags = owner_tags("us-east-1", {OWNER_SUB_HASH_TAG_KEY: owner_sub_hash("foreign-owner")})
    client.list_tags_for_resource.side_effect = [{"tags": tags}, {"tags": tags}]
    with pytest.raises(ResourceDeletionRefused, match="caller binding"):
        call(client)
    assert client.get_memory.call_count == 1
    assert client.list_tags_for_resource.call_count == 2
    client.delete_memory.assert_not_called()


def test_malformed_native_metadata_cannot_confirm_absence():
    bad = error("ResourceNotFoundException", 404)
    bad.response["ResponseMetadata"] = ["HTTPStatusCode", 404]
    client = client_for(bad)
    with pytest.raises(ResourceDeletionRefused, match="caller ownership tags could not be read"):
        call(client)
    client.delete_memory.assert_not_called()
