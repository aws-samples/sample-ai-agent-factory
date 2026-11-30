# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0
"""Reads for the data-access view of one agent (cell reader role, only in a cell that granted them).

Four things are read, and nothing inside a store ever is:

- the identity policies of the one role a Runtime names: the names of its
  inline policies and each document, its attached policies and the default
  version of each. At most ``MAX_POLICIES`` documents;
- the settings and tags of the AgentCore Memory resources those policies
  name. The Memory the registration names is read only when the policies
  grant it: by its ARN, by a pattern that covers it, or with every Memory;
- the sensitive-information policy of the guardrails that a
  ``bedrock:ApplyGuardrail`` statement names by ARN;
- the classification tag of the buckets and knowledge bases the policies
  name.

Only what is in the Runtime's own account and Region is read, and at most
``MAX_BUCKETS``, ``MAX_KNOWLEDGE_BASES``, ``MAX_MEMORIES`` and
``MAX_GUARDRAILS`` of each. What was not read has no entry in the
observation, and the comparison says so (``portal_api/data_reach.py``).

**What decides that a store is read is the role's policies, never the
registration.** A registration is written by the people it governs, and the
reader of a cell can read the settings of every Memory of its account and
Region: IAM has no condition that would hold it to one tenant's. So a
Memory that a registration names and the role is not granted is asked
nothing, whether it exists or not. In an account several tenants share it
can be another tenant's, and its settings, its tag and even whether there
is such a Memory are that tenant's to know. The same holds in an account
of one tenant: what the role cannot use tells nothing about the agent.

**Which API holds the tags of what.** Amazon Bedrock has two sets of tagging
operations, and a resource is served by the one of the API that made it
(Amazon Bedrock User Guide, "Tagging Amazon Bedrock resources"). A knowledge
base is made with the Agents for Amazon Bedrock API, so its tags are read
there: client ``bedrock-agent``, ``ListTagsForResource`` with
``resourceArn``, tags as a map. The operation of the same name of the
control plane (client ``bedrock``, ``resourceARN``, tags as a list) serves
models, guardrails and jobs, and answers a knowledge base's ARN with a
validation error. One IAM action, ``bedrock:ListTagsForResource``, authorizes
both. The tags of a Memory are read through the AgentCore control plane, and
those of a bucket through Amazon S3.

The role's policies are the one read that must succeed: without them there
is nothing to compare, and ``observe`` raises. Every other read fails on its
own, as an entry that says it could not be read, with the error code alone.
"""

from __future__ import annotations

import functools
import json
import logging
import urllib.parse
from collections.abc import Callable
from typing import Any

from botocore.exceptions import ClientError

from portal_api import data_reach
from portal_api.aws.parallel import pmap
from portal_api.aws.session import error_code, paginate
from portal_api.data_reach import GuardrailRead, MemoryRead, Observation, TagRead

logger = logging.getLogger(__name__)

ClientOf = Callable[[str], Any]

MAX_POLICIES = 20
MAX_BUCKETS = 25
MAX_KNOWLEDGE_BASES = 25
MAX_MEMORIES = 10
MAX_GUARDRAILS = 5
ACCESS_DENIED = ("AccessDenied", "AccessDeniedException")
AGENTCORE = "bedrock-agentcore-control"
BEDROCK = "bedrock"  # the control plane: guardrails
BEDROCK_AGENT = "bedrock-agent"  # Agents for Amazon Bedrock: knowledge bases, and their tags
# The id of an AgentCore Memory, as the service forms one. Nothing else is put in a request as one.
MEMORY_ID = data_reach.MEMORY_ID


def _document(value: Any) -> dict[str, Any]:
    """A policy document as the SDK or the service returns it: decoded already, as JSON, or URL-encoded JSON."""
    if isinstance(value, dict):
        return value
    if not isinstance(value, str):
        raise ValueError("a policy document that is neither an object nor a string")
    try:
        loaded = json.loads(value)
    except ValueError:
        loaded = json.loads(urllib.parse.unquote(value))
    if not isinstance(loaded, dict):
        raise ValueError("a policy document that is not a JSON object")
    return loaded


def role_policies(client: Any, role_name: str) -> tuple[list[dict[str, Any]], bool, list[str]]:
    """The identity policies of one role: the documents, whether it carries more, and what could not be read.

    Listing the role's policies raises on failure. A single document that
    cannot be read does not: its error code is returned, so that the reader
    is told that what is listed can be incomplete.
    """
    inline = paginate(client, "list_role_policies", "PolicyNames", RoleName=role_name)
    attached = paginate(client, "list_attached_role_policies", "AttachedPolicies", RoleName=role_name)
    wanted: list[tuple[str, str]] = [("inline", name) for name in inline]
    wanted += [("managed", policy["PolicyArn"]) for policy in attached if policy.get("PolicyArn")]

    def fetch(item: tuple[str, str]) -> dict[str, Any]:
        kind, name = item
        if kind == "inline":
            return _document(client.get_role_policy(RoleName=role_name, PolicyName=name).get("PolicyDocument"))
        version = client.get_policy(PolicyArn=name)["Policy"]["DefaultVersionId"]
        return _document(client.get_policy_version(PolicyArn=name, VersionId=version)["PolicyVersion"]["Document"])

    documents: list[dict[str, Any]] = []
    unread: list[str] = []
    for result in pmap(fetch, wanted[:MAX_POLICIES]):
        if isinstance(result, BaseException):
            logger.warning("A policy of a Runtime's role could not be read: %s", error_code(result))
            unread.append(error_code(result))
        else:
            documents.append(result)
    return documents, len(wanted) > MAX_POLICIES, unread


def _tag_value(tags: Any, tag_key: str, key: str, value: str) -> str | None:
    """The value of one tag in a list of tags, by the names this service gives the two fields."""
    for tag in tags if isinstance(tags, list) else []:
        if isinstance(tag, dict) and tag.get(key) == tag_key:
            found = tag.get(value)
            return found if isinstance(found, str) else None
    return None


def bucket_tag(client: Any, bucket: str, account_id: str, tag_key: str) -> TagRead:
    """The classification tag of one bucket of the cell account. A bucket of another account is refused."""
    try:
        tags = client.get_bucket_tagging(Bucket=bucket, ExpectedBucketOwner=account_id).get("TagSet")
    except ClientError as exc:
        if error_code(exc) == "NoSuchTagSet":
            return TagRead(read=True)  # the bucket carries no tag at all
        return TagRead(error=error_code(exc))
    except Exception as exc:  # noqa: BLE001 - said as not read
        return TagRead(error=error_code(exc))
    return TagRead(read=True, value=_tag_value(tags, tag_key, "Key", "Value"))


def knowledge_base_tag(client: Any, arn: str, tag_key: str) -> TagRead:
    """The classification tag of one knowledge base, from the Agents for Amazon Bedrock API: tags are a map."""
    try:
        tags = client.list_tags_for_resource(resourceArn=arn).get("tags") or {}
        value = tags.get(tag_key) if isinstance(tags, dict) else None
    except Exception as exc:  # noqa: BLE001 - said as not read
        return TagRead(error=error_code(exc))
    return TagRead(read=True, value=value if isinstance(value, str) else None)


def memory(client: Any, memory_id: str, arn: str, tag_key: str) -> MemoryRead:
    """The settings and the classification tag of one AgentCore Memory. No event and no record is read.

    A Memory that is encrypted with a customer managed key can refuse a
    reader that may not use the key. The read is then tried once more
    without decryption, which is all these settings need.
    """
    try:
        try:
            response = client.get_memory(memoryId=memory_id)
        except ClientError as exc:
            if error_code(exc) not in ACCESS_DENIED:
                raise
            response = client.get_memory(memoryId=memory_id, view="without_decryption")
        found = response.get("memory") or {}
    except Exception as exc:  # noqa: BLE001 - said as not read
        return MemoryRead(memory_id=memory_id, resource=arn, error=error_code(exc))
    try:
        tags = client.list_tags_for_resource(resourceArn=found.get("arn") or arn).get("tags") or {}
        tag = TagRead(read=True, value=tags.get(tag_key) if isinstance(tags.get(tag_key), str) else None)
    except Exception as exc:  # noqa: BLE001 - the settings were read; the tag was not
        tag = TagRead(error=error_code(exc))
    expiry = found.get("eventExpiryDuration")
    strategies = found.get("strategies")
    return MemoryRead(
        memory_id=memory_id,
        resource=found.get("arn") or arn,
        read=True,
        customer_managed_key=bool(found.get("encryptionKeyArn")),
        event_expiry_days=expiry if isinstance(expiry, int) else None,
        strategies=len(strategies) if isinstance(strategies, list) else None,
        tag=tag,
    )


def guardrail(client: Any, arn: str) -> GuardrailRead:
    """The sensitive-information policy of one guardrail's working draft: types and counts, never a pattern."""
    try:
        response = client.get_guardrail(guardrailIdentifier=arn)
    except Exception as exc:  # noqa: BLE001 - said as not read
        return GuardrailRead(arn=arn, error=error_code(exc))
    policy = response.get("sensitiveInformationPolicy") or {}
    entities = policy.get("piiEntities") or []
    return GuardrailRead(
        arn=arn,
        read=True,
        pii={str(e.get("type")): str(e.get("action") or "NONE") for e in entities if isinstance(e, dict)},
        regexes=len(policy.get("regexes") or []),
    )


def observe(
    client_of: ClientOf,
    *,
    account_id: str,
    region: str,
    partition: str,
    role_name: str,
    declared_memory_id: str | None,
    tag_key: str,
) -> Observation:
    """Everything the data-access view reads for one role. Raises when the role's policies cannot be listed."""
    documents, truncated, unread = role_policies(client_of("iam"), role_name)
    # What a registration names as its Memory is free text. ``reach`` compares it with the patterns
    # of the policies only when it has the form of a Memory id, so only such a value can become a
    # store that is read.
    found = data_reach.reach(documents, account_id, region, partition, declared_memory_id=declared_memory_id)

    def here(store: data_reach.Store) -> bool:
        return (store.account_id, store.region) == (account_id, region)

    buckets = [s for s in found.stores if s.kind == data_reach.S3_BUCKET][:MAX_BUCKETS]
    bases = [s for s in found.stores if s.kind == data_reach.KNOWLEDGE_BASE and here(s)][:MAX_KNOWLEDGE_BASES]
    memories = {s.name: s.resource for s in found.stores if s.kind == data_reach.MEMORY and here(s)}
    malformed: dict[str, MemoryRead] = {}
    if declared_memory_id and declared_memory_id not in memories:
        if not MEMORY_ID.fullmatch(declared_memory_id):
            # What the registration wrote is not a Memory id: it is put in no request.
            malformed[declared_memory_id] = MemoryRead(
                memory_id=declared_memory_id, resource=None, error=data_reach.NOT_A_MEMORY_ID
            )
        elif data_reach.MEMORY in found.unbounded:
            # The role may use every Memory of the Runtime's account and Region, so the one the
            # registration names is one the role is granted. A Memory the policies name by its ARN or
            # by a pattern that covers it is among ``memories`` already.
            memories[declared_memory_id] = (
                f"arn:{partition}:bedrock-agentcore:{region}:{account_id}:memory/{declared_memory_id}"
            )
        # Otherwise the policies that were read do not grant it, and nothing is asked about it: a
        # registration brings no resource into the reader's view (see the module's text).
    memory_ids = list(memories)[:MAX_MEMORIES]
    guardrails = [arn for arn in found.guardrails if f":{region}:{account_id}:" in arn][:MAX_GUARDRAILS]

    made: dict[str, Any] = {}

    def client(service: str) -> Any:
        """The client of a service, made once. A failure to make it is raised by every read that needs it."""
        if service not in made:
            try:
                made[service] = client_of(service)
            except Exception as exc:  # noqa: BLE001 - raised again by each read of this service
                made[service] = exc
        if isinstance(made[service], BaseException):
            raise made[service]
        return made[service]

    def read_bucket(store: data_reach.Store) -> TagRead:
        return bucket_tag(client("s3"), store.name, account_id, tag_key)

    def read_base(store: data_reach.Store) -> TagRead:
        return knowledge_base_tag(client(BEDROCK_AGENT), store.resource, tag_key)

    def read_memory(memory_id: str) -> MemoryRead:
        return memory(client(AGENTCORE), memory_id, memories[memory_id], tag_key)

    def read_guardrail(arn: str) -> GuardrailRead:
        return guardrail(client(BEDROCK), arn)

    tasks: list[tuple[str, str, Callable[[], Any]]] = [
        *(("tag", store.resource, functools.partial(read_bucket, store)) for store in buckets),
        *(("tag", store.resource, functools.partial(read_base, store)) for store in bases),
        *(("memory", memory_id, functools.partial(read_memory, memory_id)) for memory_id in memory_ids),
        *(("guardrail", arn, functools.partial(read_guardrail, arn)) for arn in guardrails),
    ]
    results = pmap(lambda task: task[2](), tasks)
    tags: dict[str, TagRead] = {}
    memory_reads: dict[str, MemoryRead] = dict(malformed)
    guardrail_reads: dict[str, GuardrailRead] = {}
    for (kind, key, _), result in zip(tasks, results, strict=True):
        if kind == "tag":
            tags[key] = result if isinstance(result, TagRead) else TagRead(error=error_code(result))
        elif kind == "memory":
            memory_reads[key] = (
                result
                if isinstance(result, MemoryRead)
                else MemoryRead(memory_id=key, resource=memories[key], error=error_code(result))
            )
        else:
            guardrail_reads[key] = (
                result if isinstance(result, GuardrailRead) else GuardrailRead(arn=key, error=error_code(result))
            )
    return Observation(
        reach=found,
        policies_read=len(documents),
        policies_truncated=truncated,
        policies_unread=tuple(unread),
        tags=tags,
        memories=memory_reads,
        guardrails=guardrail_reads,
    )
