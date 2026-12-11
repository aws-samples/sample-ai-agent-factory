"""Offline tests for the RuntimeMemory credential-provider custom resource.

The custom resource ``InferenceCredProvider`` of
``apps/workload-account/lib/d03-workstream-runtime-memory-stack.ts`` is served by an
inline Python handler, the constant ``CREDENTIAL_PROVIDER_HANDLER``. That handler
creates, tags and deletes nothing itself. It checks its event, invokes one exact
published version of the owned identity broker (``scripts/owned-identity-broker``)
once, and passes the broker's answer on. The broker owns the lifecycle of the workload
identity and of the OAuth2 credential provider.

These tests EXECUTE the handler text taken from the stack file.

Part 1 runs it against a fake Lambda client: what it requires of its event, what it
refuses, and that it reaches AWS through one Invoke of the exact version and nothing
else.

Part 2 puts the published broker version behind that Invoke: the broker's own entry
point (``runtime.lambda_handler``) with its real protocol engine, native adapter and
ledger, on a synthetic clock, in front of fakes of the three services it reaches. The
fake AgentCore control plane models what was observed live on 2026-09-23:

* ``CreateWorkloadIdentity`` on an existing name -> ``ValidationException`` whose
  message contains ``already exists`` (not ``ConflictException``);
* ``TagResource`` on an EXISTING WorkloadIdentity -> deterministic
  ``InternalServerErrorException``;
* after ``DeleteWorkloadIdentity`` the name is TOMBSTONED: ``Get`` reports not-found
  while ``Create`` keeps reporting ``already exists``;
* create-time ``tags`` ARE persisted.

Contract under test in part 2: every Create mints ``<prefix>_<12 hex from RequestId>``
and tags it in the same call, never tags in place, never adopts a retained or foreign
name, returns the minted name as the ``WorkloadName`` attribute and records it in the
PhysicalResourceId; Update and Delete only ever touch what the broker's own ledger says
this resource created. Where the handler of 2026-09 repaired a state itself (a
replacement identity on Update, a compensating delete after a failed step, success on a
legacy physical id), the broker holds and asks for reconciliation; the tests of those
cases say so.

No AWS call is made: the SDK entry points of the handler and of the broker are
replaced, and ``boto3.Session``, ``boto3.client`` and ``boto3.resource`` fail the test
if they are reached.

Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
SPDX-License-Identifier: MIT-0
"""
from __future__ import annotations

import ast
import copy
import hashlib
import importlib.util
import json
import os
import sys
from decimal import Decimal
from pathlib import Path
from types import ModuleType, SimpleNamespace

import boto3
import pytest
from botocore.exceptions import ClientError

BLUEPRINT = Path(__file__).resolve().parents[2]
STACK_TS = BLUEPRINT / "apps" / "workload-account" / "lib" / "d03-workstream-runtime-memory-stack.ts"
BROKER_DIR = BLUEPRINT / "scripts" / "owned-identity-broker"

REGION = "eu-west-1"
ACCOUNT = "444444444444"
PLATFORM_ACCOUNT = "111111111111"
OWNER_TAGS = {
    "deployment-scope": "fresh-security-remediation",
    "application-id": "demo",
    "agent-id": "primary",
    "tenant-id": "demo",
    "cost-centre": "engineering",
    "environment": "nonprod",
}
PREFIX = "AgenticAI_D03_nonprod_demo_primary"
PROVIDER = f"{PREFIX}_inference"
DIRECTORY = f"arn:aws:bedrock-agentcore:{REGION}:{ACCOUNT}:workload-identity-directory/default"
VAULT = f"arn:aws:bedrock-agentcore:{REGION}:{ACCOUNT}:token-vault/default"
PROVIDER_ARN = f"{VAULT}/oauth2credentialprovider/{PROVIDER}"
MANAGED_SECRETS = (
    f"arn:aws:secretsmanager:{REGION}:{ACCOUNT}:secret:bedrock-agentcore-identity!default/oauth2/{PROVIDER}-"
)
SOURCE_SECRET = f"arn:aws:secretsmanager:{REGION}:{PLATFORM_ACCOUNT}:secret:agenticai/inference-m2m/synthetic-AbCdEf"
SOURCE_SECRET_VERSION = "9f8e7d6c-5b4a-4c3d-8e2f-1a0b9c8d7e6f"
PUBLIC_CLIENT = {
    "clientId": "syntheticclient",
    "scope": "synthetic/invoke",
    "issuer": "https://issuer.invalid/synthetic-pool",
    "authorizationEndpoint": "https://auth.invalid/oauth2/authorize",
    "tokenEndpoint": "https://auth.invalid/oauth2/token",
}
CLIENT_SECRET = "not-a-real-secret"

SOURCE_FUNCTION = "AgenticAI-D03-nonprod-demo-primary-idprov"
BROKER_NAME = "AgenticAI-D03-nonprod-demo-primary-idbroker"
BROKER_VERSION = "7"
BROKER_ARN = f"arn:aws:lambda:{REGION}:{ACCOUNT}:function:{BROKER_NAME}:{BROKER_VERSION}"
STACK_NAME = "AgenticAI-demo-primary-nonprod-RuntimeMemory"
STACK_ID = f"arn:aws:cloudformation:{REGION}:{ACCOUNT}:stack/{STACK_NAME}/0a1b2c3d-4e5f-4a6b-8c7d-9e0f1a2b3c4d"
LOGICAL_ID = "InferenceCredProvider"
SERVICE_TOKEN = f"arn:aws:lambda:{REGION}:{ACCOUNT}:function:synthetic-provider-framework"

# The configuration the published broker version carries, as render_foundation.py writes it.
BROKER_CONFIG = {
    "account": ACCOUNT,
    "region": REGION,
    "stage": "nonprod",
    "owner": OWNER_TAGS,
    "logicalResourceId": LOGICAL_ID,
    "stackName": STACK_NAME,
    "sourceSecretArn": SOURCE_SECRET,
    "sourceSecretVersion": SOURCE_SECRET_VERSION,
    "oauth": PUBLIC_CLIENT,
    "brokerFunctionName": BROKER_NAME,
    "ledgerTableName": f"{BROKER_NAME}-ledger",
    "sourceRoleArn": f"arn:aws:iam::{ACCOUNT}:role/{SOURCE_FUNCTION}",
    "sourceFunctionArn": f"arn:aws:lambda:{REGION}:{ACCOUNT}:function:{SOURCE_FUNCTION}",
}
BROKER_CONFIG_JSON = json.dumps(BROKER_CONFIG, sort_keys=True, separators=(",", ":"))
CONFIG_SHA256 = hashlib.sha256(BROKER_CONFIG_JSON.encode()).hexdigest()

REQUEST_ID = "6a340de1-2e6f-46bf-8f40-c560f402943f"
EXPECTED_NAME = f"{PREFIX}_6a340de12e6f"
SECOND_REQUEST_ID = "11111111-2222-3333-4444-555555555555"
THIRD_REQUEST_ID = "abcdefab-cdef-4abc-8def-abcdefabcdef"
THIRD_NAME = f"{PREFIX}_abcdefabcdef"
NOW = 1_800_000_000.25
REFUSAL = "Exact immutable broker handoff differs"


# --------------------------------------------------------------------------- the code under test


def _handler_source() -> str:
    """The Python text that ``Code.fromInline(CREDENTIAL_PROVIDER_HANDLER)`` deploys."""
    text = STACK_TS.read_text(encoding="utf-8")
    opening = "const CREDENTIAL_PROVIDER_HANDLER = `"
    assert text.count(opening) == 1, "CREDENTIAL_PROVIDER_HANDLER constant not found"
    start = text.index(opening) + len(opening)
    cooked = []
    position = start
    while text[position] != "`":
        character = text[position]
        if character == "\\":
            # A template literal may escape a backslash, a backtick or a dollar sign.
            character = text[position + 1]
            assert character in "\\`$", f"unsupported escape \\{character} in the handler constant"
            position += 1
        else:
            assert text[position:position + 2] != "${", "the handler constant must not interpolate"
        cooked.append(character)
        position += 1
    assert text[position:position + 2] == "`;"
    return "".join(cooked)


HANDLER_SOURCE = _handler_source()


def _load_handler(optimize: int = 0) -> ModuleType:
    module = ModuleType("idprov_handler")
    code = compile(HANDLER_SOURCE, "CREDENTIAL_PROVIDER_HANDLER", "exec", dont_inherit=True, optimize=optimize)
    exec(code, module.__dict__)
    return module


def _load_broker() -> tuple[ModuleType, ModuleType]:
    """The two modules of the broker package, loaded by path under private names.

    They are packaged flat: ``runtime`` imports ``protocol`` by that bare name, so the
    name is lent to it for the duration of its import and then given back.
    """

    def load(name: str, filename: str) -> ModuleType:
        spec = importlib.util.spec_from_file_location(name, BROKER_DIR / filename)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module

    protocol = load("_owned_identity_broker_protocol", "protocol.py")
    absent = object()
    previous = sys.modules.get("protocol", absent)
    sys.modules["protocol"] = protocol
    try:
        runtime = load("_owned_identity_broker_runtime", "runtime.py")
    finally:
        if previous is absent:
            del sys.modules["protocol"]
        else:
            sys.modules["protocol"] = previous
    return protocol, runtime


PROTOCOL, RUNTIME = _load_broker()
# Only for the ledger keys of this allocation; it reaches no service and no ledger.
KEYS = PROTOCOL.Engine(BROKER_CONFIG, None, None)


@pytest.fixture(autouse=True)
def no_sdk_client(monkeypatch):
    def forbidden(*args, **kwargs):
        raise AssertionError("these tests must not build an SDK client")

    for entry_point in ("Session", "client", "resource"):
        monkeypatch.setattr(boto3, entry_point, forbidden)


# --------------------------------------------------------------------------- shared doubles


class _Body:
    """The streaming body of an Invoke answer; it records how much was asked for."""

    def __init__(self, data: bytes) -> None:
        self.data = data
        self.reads: list[int | None] = []

    def read(self, amount: int | None = None) -> bytes:
        self.reads.append(amount)
        return self.data if amount is None else self.data[:amount]


class _Sdk:
    """Stands where the handler's global ``boto3`` stands: ``Session`` and nothing else."""

    def __init__(self, lambda_client) -> None:
        self.lambda_client = lambda_client
        self.sessions: list[dict] = []
        self.clients: list[tuple[str, dict]] = []

    def Session(self, **kwargs):
        self.sessions.append(kwargs)
        sdk = self

        class Session:
            def client(self, service, **options):
                sdk.clients.append((service, options))
                return sdk.lambda_client

        return Session()


class _Context:
    def __init__(self, remaining_seconds: float = 600.0) -> None:
        self.remaining_seconds = remaining_seconds

    def get_remaining_time_in_millis(self) -> int:
        return int(self.remaining_seconds * 1000)


def _event(request_type: str = "Create", *, physical: str | None = None, request_id: str = REQUEST_ID,
           properties: dict | None = None, **top_level) -> dict:
    """A CloudFormation custom-resource event as the provider framework hands it on."""
    resource_properties = {
        "ServiceToken": SERVICE_TOKEN,
        "Region": REGION,
        "BrokerVersionArn": BROKER_ARN,
        "BrokerConfigSha256": CONFIG_SHA256,
    }
    for name, value in (properties or {}).items():
        if value is None:
            del resource_properties[name]
        else:
            resource_properties[name] = value
    event = {
        "RequestType": request_type,
        "RequestId": request_id,
        "StackId": STACK_ID,
        "LogicalResourceId": LOGICAL_ID,
        "ResourceType": "AWS::CloudFormation::CustomResource",
        "ResponseURL": "https://cloudformation-response.invalid/synthetic",
        "ServiceToken": SERVICE_TOKEN,
        "ResourceProperties": resource_properties,
    }
    if physical is not None:
        event["PhysicalResourceId"] = physical
    event.update(top_level)
    return event


# --------------------------------------------------------------------------- part 1: the handler


def _success(request: dict) -> dict:
    """The shape of the broker's success answer (``protocol.Engine.handle``)."""
    name = (request["physicalResourceId"].split("|")[-1] if request["physicalResourceId"]
            else f"{PREFIX}_{request['requestId'].replace('-', '')[:12]}")
    return {
        "ok": True,
        "physicalResourceId": f"{PROVIDER}|{name}",
        "workloadName": name,
        "brokerOwnsCreatorReceipts": True,
        "brokerConfigSha256": CONFIG_SHA256,
        "requestId": request["requestId"],
        "requestType": request["requestType"],
    }


class _Lambda:
    """A Lambda client with the one operation the handler may use."""

    def __init__(self) -> None:
        self.invocations: list[dict] = []
        self.bodies: list[_Body] = []
        self.result_changes: dict = {}
        self.response_changes: dict = {}
        self.raw: bytes | None = None
        self.failure: Exception | None = None

    def invoke(self, **kwargs):
        self.invocations.append(kwargs)
        if self.failure is not None:
            raise self.failure
        result = _success(json.loads(kwargs["Payload"]))
        for name, value in self.result_changes.items():
            if value is None:
                del result[name]
            else:
                result[name] = value
        body = _Body(json.dumps(result).encode() if self.raw is None else self.raw)
        self.bodies.append(body)
        response = {"StatusCode": 200, "ExecutedVersion": kwargs["FunctionName"].rsplit(":", 1)[1], "Payload": body}
        for name, value in self.response_changes.items():
            if value is None:
                del response[name]
            else:
                response[name] = value
        return response


class _Handoff:
    """The handler with a fake Lambda client behind it and a clock that stands still."""

    def __init__(self) -> None:
        self.now = NOW
        self.client = _Lambda()
        self.sdk = _Sdk(self.client)
        self.module = _load_handler()
        self.module.boto3 = self.sdk
        self.module.time = SimpleNamespace(time=lambda: self.now)

    def run(self, event: dict, remaining_seconds: float = 600.0):
        return self.module.on_event(event, _Context(remaining_seconds))

    def refused_before_any_sdk_use(self, event: dict) -> None:
        with pytest.raises(RuntimeError, match=REFUSAL):
            self.run(event)
        assert self.sdk.sessions == [] and self.sdk.clients == [] and self.client.invocations == []

    def refused_after_one_invoke(self, event: dict) -> None:
        with pytest.raises(RuntimeError, match=REFUSAL):
            self.run(event)
        assert len(self.client.invocations) == 1


@pytest.fixture
def handoff() -> _Handoff:
    return _Handoff()


def test_handler_imports_only_what_one_invoke_needs_and_names_one_service():
    tree = ast.parse(HANDLER_SOURCE)
    imports = sorted(
        f"{node.module}.{alias.name}" if isinstance(node, ast.ImportFrom) else alias.name
        for node in ast.walk(tree) if isinstance(node, (ast.Import, ast.ImportFrom)) for alias in node.names
    )
    assert imports == ["boto3", "botocore.config.Config", "json", "re", "time"]
    assert [node.name for node in tree.body if isinstance(node, ast.FunctionDef)] == ["require", "on_event"]
    services = [
        [ast.literal_eval(argument) for argument in node.args]
        for node in ast.walk(tree)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
        and node.func.attr in {"client", "resource"}
    ]
    assert services == [["lambda"]]


def test_optimized_python_is_refused():
    # Under -O an assert-free interpreter must not run the handler at all.
    with pytest.raises(RuntimeError, match="Optimized Python is forbidden"):
        _load_handler(optimize=1)


@pytest.mark.parametrize("request_type,physical,forwarded", [
    ("Create", None, ""),
    ("Create", "a-physical-id-on-a-create-is-not-forwarded", ""),
    ("Update", f"{PROVIDER}|{EXPECTED_NAME}", f"{PROVIDER}|{EXPECTED_NAME}"),
    ("Delete", f"{PROVIDER}|{EXPECTED_NAME}", f"{PROVIDER}|{EXPECTED_NAME}"),
    ("Delete", None, ""),
])
def test_hands_the_request_to_the_exact_broker_version_once(handoff, request_type, physical, forwarded):
    result = handoff.run(_event(request_type, physical=physical))

    # One session in the stack's Region, one Lambda client, one Invoke; nothing else.
    assert handoff.sdk.sessions == [{"region_name": REGION}]
    assert [service for service, _ in handoff.sdk.clients] == ["lambda"]
    assert len(handoff.client.invocations) == 1
    invocation = handoff.client.invocations[0]
    assert set(invocation) == {"FunctionName", "InvocationType", "Payload"}
    assert invocation["FunctionName"] == BROKER_ARN
    assert invocation["InvocationType"] == "RequestResponse"

    # The payload is the broker's envelope in canonical bytes: seven fields taken from the
    # event's own identity, none of its properties, its response URL or its service token.
    expected = {
        "schema": 1,
        "requestType": request_type,
        "stackId": STACK_ID,
        "logicalResourceId": LOGICAL_ID,
        "requestId": REQUEST_ID,
        "physicalResourceId": forwarded,
        "notAfter": int(NOW) + 570,
    }
    assert type(invocation["Payload"]) is bytes
    assert invocation["Payload"] == json.dumps(expected, sort_keys=True, separators=(",", ":")).encode()

    # What the broker answered is what CloudFormation is told.
    answer = _success(expected)
    assert result == {"PhysicalResourceId": answer["physicalResourceId"],
                      "Data": {"WorkloadName": answer["workloadName"]}}


def test_lambda_client_makes_one_attempt_and_takes_no_proxy_or_endpoint(handoff):
    handoff.run(_event())
    (service, options), = handoff.sdk.clients
    assert service == "lambda" and set(options) == {"config"}
    config = options["config"]
    assert config.retries == {"total_max_attempts": 1, "mode": "standard"}
    assert config.connect_timeout == 5 and config.read_timeout == 590
    assert config.proxies == {}


@pytest.mark.parametrize("arn", [
    BROKER_ARN,
    f"arn:aws:lambda:{REGION}:{ACCOUNT}:function:AgenticAI-D03-prod-demo-primary-idbroker:12",
])
def test_accepts_a_published_broker_version_of_either_stage(handoff, arn):
    handoff.run(_event(properties={"BrokerVersionArn": arn}))
    assert [invocation["FunctionName"] for invocation in handoff.client.invocations] == [arn]


@pytest.mark.parametrize("remaining_seconds,seconds_ahead", [
    (900.0, 570), (600.0, 570), (585.0, 570), (584.0, 569), (300.0, 285), (16.5, 1),
])
def test_deadline_is_570_seconds_or_the_function_time_left_less_15(handoff, remaining_seconds, seconds_ahead):
    # The broker accepts a deadline at most 580 seconds ahead (protocol.Engine.envelope).
    handoff.run(_event(), remaining_seconds)
    not_after = json.loads(handoff.client.invocations[0]["Payload"])["notAfter"]
    assert type(not_after) is int and not_after == int(NOW) + seconds_ahead


@pytest.mark.parametrize("remaining_seconds", [15.5, 15.0, 3.0])
def test_no_invoke_when_the_deadline_is_not_ahead(handoff, remaining_seconds):
    with pytest.raises(RuntimeError, match=REFUSAL):
        handoff.run(_event(), remaining_seconds)
    assert handoff.client.invocations == []


def test_no_invoke_when_the_deadline_passes_while_the_client_is_built(handoff):
    readings = iter([NOW, NOW + 571])
    handoff.module.time = SimpleNamespace(time=lambda: next(readings))
    with pytest.raises(RuntimeError, match=REFUSAL):
        handoff.run(_event())
    assert handoff.client.invocations == []


@pytest.mark.parametrize("properties", [
    {"ServiceToken": None},
    {"Region": None},
    {"BrokerVersionArn": None},
    {"BrokerConfigSha256": None},
    # The properties of the handler that owned the lifecycle itself.
    {"ProviderName": PROVIDER},
    {"ProviderArn": PROVIDER_ARN},
    {"WorkloadNamePrefix": PREFIX},
    {"WorkloadDirectoryArn": DIRECTORY},
    {"Tags": OWNER_TAGS},
    {"SecretArn": SOURCE_SECRET},
    {"Scope": "synthetic/invoke"},
], ids=lambda properties: next(iter(properties)) + ("-absent" if None in properties.values() else "-added"))
def test_refuses_any_property_set_but_its_four(handoff, properties):
    handoff.refused_before_any_sdk_use(_event(properties=properties))


@pytest.mark.parametrize("arn", [
    f"arn:aws:lambda:{REGION}:{ACCOUNT}:function:{BROKER_NAME}",
    f"arn:aws:lambda:{REGION}:{ACCOUNT}:function:{BROKER_NAME}:$LATEST",
    f"arn:aws:lambda:{REGION}:{ACCOUNT}:function:{BROKER_NAME}:live",
    f"arn:aws:lambda:{REGION}:{ACCOUNT}:function:{BROKER_NAME}:0",
    f"arn:aws:lambda:{REGION}:{ACCOUNT}:function:{BROKER_NAME}:07",
    f"arn:aws:lambda:{REGION}:{ACCOUNT}:function:{BROKER_NAME}:7:live",
    f"arn:aws:lambda:{REGION}:{ACCOUNT}:function:{BROKER_NAME}:7\n",
    f"arn:aws:lambda:{REGION}:{PLATFORM_ACCOUNT}:function:{BROKER_NAME}:7",
    f"arn:aws:lambda:us-east-1:{ACCOUNT}:function:{BROKER_NAME}:7",
    f"arn:aws-cn:lambda:{REGION}:{ACCOUNT}:function:{BROKER_NAME}:7",
    f"arn:aws:lambda:{REGION}:{ACCOUNT}:function:{SOURCE_FUNCTION}:7",
    f"arn:aws:lambda:{REGION}:{ACCOUNT}:function:AgenticAI-D03-dev-demo-primary-idbroker:7",
    f"arn:aws:lambda:{REGION}:{ACCOUNT}:function:other-idbroker:7",
    f"{BROKER_NAME}:7",
], ids=[
    "unqualified", "latest", "alias", "version-zero", "leading-zero", "version-and-alias", "trailing-newline",
    "other-account", "other-region", "other-partition", "not-a-broker", "unknown-stage", "foreign-name", "name-only",
])
def test_refuses_a_binding_that_is_not_an_exact_published_version_of_this_account(handoff, arn):
    handoff.refused_before_any_sdk_use(_event(properties={"BrokerVersionArn": arn}))


@pytest.mark.parametrize("region", ["us-east-1", "eu-west-.", ".*"])
def test_refuses_a_region_property_the_version_arn_does_not_carry(handoff, region):
    handoff.refused_before_any_sdk_use(_event(properties={"Region": region}))


def test_refuses_a_broker_in_another_account_than_the_stack(handoff):
    other_stack = STACK_ID.replace(ACCOUNT, PLATFORM_ACCOUNT)
    handoff.refused_before_any_sdk_use(_event(StackId=other_stack))


@pytest.mark.parametrize("config_sha256", [
    CONFIG_SHA256.upper(), CONFIG_SHA256[:63], CONFIG_SHA256 + "0", "g" + CONFIG_SHA256[1:], CONFIG_SHA256 + "\n", "",
], ids=["uppercase", "short", "long", "not-hex", "trailing-newline", "empty"])
def test_refuses_a_config_hash_that_is_not_64_lowercase_hex(handoff, config_sha256):
    handoff.refused_before_any_sdk_use(_event(properties={"BrokerConfigSha256": config_sha256}))


@pytest.mark.parametrize("request_type", ["Replace", "create", ""])
def test_refuses_an_unknown_request_type(handoff, request_type):
    handoff.refused_before_any_sdk_use(_event(request_type))


@pytest.mark.parametrize("response_changes", [
    {"StatusCode": 202},
    {"StatusCode": 500},
    {"FunctionError": "Unhandled"},
    {"FunctionError": "Handled"},
    {"ExecutedVersion": "$LATEST"},
    {"ExecutedVersion": "8"},
    {"ExecutedVersion": 7},
    {"ExecutedVersion": None},
], ids=lambda changes: "-".join(f"{name}={value}" for name, value in changes.items()))
def test_refuses_an_answer_that_does_not_prove_the_exact_version_ran(handoff, response_changes):
    handoff.client.response_changes = response_changes
    handoff.refused_after_one_invoke(_event())


@pytest.mark.parametrize("result_changes", [
    {"ok": False},
    {"ok": 1},
    {"ok": "true"},
    {"ok": None},
    {"requestId": SECOND_REQUEST_ID},
    {"requestId": None},
    {"requestType": "Delete"},
    {"brokerConfigSha256": "0" * 64},
    {"brokerConfigSha256": None},
    {"brokerOwnsCreatorReceipts": False},
    {"brokerOwnsCreatorReceipts": 1},
    {"brokerOwnsCreatorReceipts": None},
    {"physicalResourceId": 7},
    {"physicalResourceId": None},
    {"workloadName": ["a-list"]},
    {"workloadName": None},
], ids=lambda changes: "-".join(f"{name}={'absent' if value is None else value}" for name, value in changes.items()))
def test_refuses_a_result_that_is_not_the_success_of_this_request(handoff, result_changes):
    handoff.client.result_changes = result_changes
    handoff.refused_after_one_invoke(_event())


def test_reads_at_most_4097_bytes_and_refuses_more_than_4096(handoff):
    answer = json.dumps(_success({"physicalResourceId": "", "requestId": REQUEST_ID, "requestType": "Create"}))
    handoff.client.raw = answer.encode().ljust(4096)
    assert handoff.run(_event())["Data"] == {"WorkloadName": EXPECTED_NAME}
    assert handoff.client.bodies[0].reads == [4097]

    handoff.client.raw = answer.encode().ljust(4097)
    with pytest.raises(RuntimeError, match=REFUSAL):
        handoff.run(_event())
    assert handoff.client.bodies[1].reads == [4097]
    assert len(handoff.client.invocations) == 2  # one per call above; the refusal is not retried


@pytest.mark.parametrize("raw", [b"", b"null", b"[]", b'"ok"', b"{", b"\xff"],
                         ids=["empty", "null", "list", "string", "truncated", "not-utf8"])
def test_an_answer_that_is_not_a_json_object_fails_the_request(handoff, raw):
    handoff.client.raw = raw
    # The kind of error is not the contract; that no success is reported and nothing is retried is.
    with pytest.raises(Exception):  # noqa: B017
        handoff.run(_event())
    assert len(handoff.client.invocations) == 1


def test_a_transport_error_is_raised_and_never_retried(handoff):
    handoff.client.failure = TimeoutError("synthetic read timeout")
    with pytest.raises(TimeoutError, match="synthetic read timeout"):
        handoff.run(_event())
    assert len(handoff.client.invocations) == 1


# --------------------------------------------------------------------------- part 2: handler and broker


def _sdk_error(code: str, status: int, message: str) -> ClientError:
    return ClientError(
        {"Error": {"Code": code, "Message": message},
         "ResponseMetadata": {"HTTPStatusCode": status, "RequestId": "synthetic-request-id"}},
        "SyntheticOperation",
    )


def _metadata(status: int) -> dict:
    return {"HTTPStatusCode": status, "RequestId": "synthetic-request-id"}


def _identity_arn(name: str) -> str:
    return f"{DIRECTORY}/workload-identity/{name}"


class _IdentityService:
    """AgentCore Identity's control plane, with tombstoned names (see the module docstring)."""

    def __init__(self, calls: list) -> None:
        self.calls = calls
        self.identities: dict[str, dict] = {}   # name -> {"tags": {...}}
        self.tombstones: set[str] = set()
        self.provider: dict | None = None
        self.managed_secrets: set[str] = set()
        self.providers_created = 0

    # -- workload identities -------------------------------------------
    def create_workload_identity(self, *, name, tags):
        self.calls.append(("create_workload_identity", name))
        if name in self.identities or name in self.tombstones:
            raise _sdk_error("ValidationException", 400, f"Workload identity with name '{name}' already exists")
        self.identities[name] = {"tags": dict(tags)}
        return {"name": name, "workloadIdentityArn": _identity_arn(name), "ResponseMetadata": _metadata(201)}

    def get_workload_identity(self, *, name):
        self.calls.append(("get_workload_identity", name))
        if name not in self.identities:
            raise _sdk_error("ResourceNotFoundException", 404, f"WorkloadIdentity with id {name} not found.")
        return {"name": name, "workloadIdentityArn": _identity_arn(name)}

    def delete_workload_identity(self, *, name):
        self.calls.append(("delete_workload_identity", name))
        if name not in self.identities:
            raise _sdk_error("ResourceNotFoundException", 404, f"WorkloadIdentity with id {name} not found.")
        del self.identities[name]
        self.tombstones.add(name)
        return {"ResponseMetadata": _metadata(204)}

    # -- credential provider -------------------------------------------
    def create_oauth2_credential_provider(self, *, name, credentialProviderVendor, oauth2ProviderConfigInput, tags):
        self.calls.append(("create_oauth2_credential_provider", name))
        if self.provider is not None:
            raise _sdk_error("ConflictException", 409, "exists")
        self.providers_created += 1
        secret = f"{MANAGED_SECRETS}generation{self.providers_created}"
        self.managed_secrets.add(secret)
        self.provider = {"name": name, "vendor": credentialProviderVendor, "tags": dict(tags), "status": "READY",
                         "secretArn": secret, "config": copy.deepcopy(oauth2ProviderConfigInput)}
        return {"name": name, "credentialProviderArn": f"{VAULT}/oauth2credentialprovider/{name}",
                "clientSecretArn": {"secretArn": secret}, "ResponseMetadata": _metadata(201)}

    def get_oauth2_credential_provider(self, *, name):
        self.calls.append(("get_oauth2_credential_provider", name))
        if self.provider is None or self.provider["name"] != name:
            raise _sdk_error("ResourceNotFoundException", 404, "Credential provider not found.")
        return {"name": name, "credentialProviderArn": f"{VAULT}/oauth2credentialprovider/{name}",
                "status": self.provider["status"], "clientSecretArn": {"secretArn": self.provider["secretArn"]}}

    def update_oauth2_credential_provider(self, *, name, credentialProviderVendor, oauth2ProviderConfigInput):
        self.calls.append(("update_oauth2_credential_provider", name))
        if self.provider is None or self.provider["name"] != name:
            raise _sdk_error("ResourceNotFoundException", 404, "Credential provider not found.")
        self.provider["config"] = copy.deepcopy(oauth2ProviderConfigInput)
        return {"name": name, "credentialProviderArn": f"{VAULT}/oauth2credentialprovider/{name}",
                "ResponseMetadata": _metadata(200)}

    def delete_oauth2_credential_provider(self, *, name):
        self.calls.append(("delete_oauth2_credential_provider", name))
        if self.provider is None or self.provider["name"] != name:
            raise _sdk_error("ResourceNotFoundException", 404, "Credential provider not found.")
        self.managed_secrets.discard(self.provider["secretArn"])
        self.provider = None
        return {"ResponseMetadata": _metadata(204)}

    # -- tags ----------------------------------------------------------
    def list_tags_for_resource(self, *, resourceArn):
        self.calls.append(("list_tags_for_resource", resourceArn))
        name = resourceArn.rsplit("/", 1)[-1]
        if resourceArn == _identity_arn(name) and name in self.identities:
            return {"tags": dict(self.identities[name]["tags"])}
        if self.provider is not None and resourceArn == f"{VAULT}/oauth2credentialprovider/{self.provider['name']}":
            return {"tags": dict(self.provider["tags"])}
        raise _sdk_error("ResourceNotFoundException", 404, "Resource not found.")

    def tag_resource(self, **kwargs):
        self.calls.append(("tag_resource", kwargs.get("resourceArn")))
        raise _sdk_error("InternalServerErrorException", 500, "Internal server error")


class _SecretsService:
    """Secrets Manager: the Platform's source secret and the provider's managed secrets."""

    def __init__(self, calls: list, identity: _IdentityService) -> None:
        self.calls = calls
        self.identity = identity
        self.source = {**PUBLIC_CLIENT, "clientSecret": CLIENT_SECRET}

    def get_secret_value(self, *, SecretId, VersionId):
        self.calls.append(("get_secret_value", SecretId))
        if (SecretId, VersionId) != (SOURCE_SECRET, SOURCE_SECRET_VERSION):
            raise _sdk_error("ResourceNotFoundException", 400, "Secrets Manager can't find the specified secret.")
        return {"ARN": SecretId, "VersionId": VersionId, "SecretString": json.dumps(self.source),
                "ResponseMetadata": _metadata(200)}

    def describe_secret(self, *, SecretId):
        self.calls.append(("describe_secret", SecretId))
        if SecretId not in self.identity.managed_secrets:
            raise _sdk_error("ResourceNotFoundException", 400, "Secrets Manager can't find the specified secret.")
        return {"ARN": SecretId}

    def delete_secret(self, *, SecretId, ForceDeleteWithoutRecovery):
        self.calls.append(("delete_secret", SecretId))
        self.identity.managed_secrets.discard(SecretId)
        return {"ARN": SecretId, "ResponseMetadata": _metadata(200)}


class _LedgerTable:
    """The broker's DynamoDB table as the SDK resource presents it: consistent GetItem and
    conditional PutItem on the key ``pk``; numbers come back as ``Decimal``."""

    def __init__(self) -> None:
        self.items: dict[str, dict] = {}

    def get_item(self, *, Key, ConsistentRead):
        assert set(Key) == {"pk"} and ConsistentRead is True
        response = {"ResponseMetadata": _metadata(200)}
        if Key["pk"] in self.items:
            response["Item"] = self._as_read(self.items[Key["pk"]])
        return response

    def put_item(self, *, Item, ConditionExpression):
        if not self._holds(ConditionExpression, self.items.get(Item["pk"])):
            raise _sdk_error("ConditionalCheckFailedException", 400, "The conditional request failed")
        self.items[Item["pk"]] = copy.deepcopy(Item)
        return {"ResponseMetadata": _metadata(200)}

    @classmethod
    def _holds(cls, condition, item) -> bool:
        expression = condition.get_expression()
        operator, values = expression["operator"], expression["values"]
        if operator == "AND":
            return all(cls._holds(value, item) for value in values)
        if operator == "attribute_not_exists":
            return item is None or values[0].name not in item
        if operator == "=":
            return item is not None and values[0].name in item and item[values[0].name] == values[1]
        raise AssertionError(f"the ledger used an unexpected condition: {operator}")

    @classmethod
    def _as_read(cls, value):
        if type(value) is int:
            return Decimal(value)
        if isinstance(value, dict):
            return {name: cls._as_read(item) for name, item in value.items()}
        if isinstance(value, list):
            return [cls._as_read(item) for item in value]
        return value


class _PublishedBroker:
    """Lambda with one function in it: the broker, published as ``BROKER_VERSION``."""

    def __init__(self, allocation: _Allocation) -> None:
        self.allocation = allocation
        self.answers: list[dict] = []
        self.seconds_before_start = 0

    def invoke(self, *, FunctionName, InvocationType, Payload):
        assert FunctionName == BROKER_ARN and InvocationType == "RequestResponse"
        self.allocation.now += self.seconds_before_start
        answer = RUNTIME.lambda_handler(json.loads(Payload), _broker_context())
        self.answers.append(answer)
        return {"StatusCode": 200, "ExecutedVersion": BROKER_VERSION, "Payload": _Body(json.dumps(answer).encode())}


def _broker_context(version: str = BROKER_VERSION, arn: str = BROKER_ARN):
    # foundation_spec.py gives the broker function a timeout of 600 seconds.
    return SimpleNamespace(function_version=version, invoked_function_arn=arn,
                           get_remaining_time_in_millis=lambda: 600_000)


class _Allocation:
    """One allocation offline: the handler, the published broker version behind its Invoke,
    and the services the broker reaches."""

    def __init__(self) -> None:
        self.now = NOW
        self.sleeps: list[float] = []
        self.calls: list[tuple[str, str]] = []
        self.identity = _IdentityService(self.calls)
        self.secrets = _SecretsService(self.calls, self.identity)
        self.table = _LedgerTable()
        self.broker = _PublishedBroker(self)
        self.handler = _load_handler()
        self.handler.boto3 = _Sdk(self.broker)
        self.handler.time = SimpleNamespace(time=self.clock)

    def clock(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.now += seconds

    def client(self, service: str):
        return {"bedrock-agentcore-control": self.identity, "secretsmanager": self.secrets}[service]

    def engine(self, config, native, ledger):
        return PROTOCOL.Engine(config, native, ledger, clock=self.clock, sleep=self.sleep)

    # -- what CloudFormation does ---------------------------------------
    def request(self, request_type: str, *, physical: str | None = None, request_id: str = REQUEST_ID) -> dict:
        return self.handler.on_event(_event(request_type, physical=physical, request_id=request_id), _Context())

    def held(self, request_type: str, **kwargs) -> dict:
        """The request fails, and the broker's answer forbids an automatic retry of it."""
        answered = len(self.broker.answers)
        with pytest.raises(RuntimeError, match=REFUSAL):
            self.request(request_type, **kwargs)
        assert len(self.broker.answers) == answered + 1
        answer = self.broker.answers[-1]
        assert answer["ok"] is False
        assert answer["automaticMutationRetryAllowed"] is False
        assert answer["unknownOrPartialDispatchRequiresReadOnlyReconciliation"] is True
        return answer

    # -- what the tests look at -----------------------------------------
    def writes(self) -> list[tuple[str, str]]:
        return [call for call in self.calls if call[0].split("_")[0] in {"create", "update", "delete", "tag"}]

    def row(self, kind: str, name: str = PROVIDER) -> dict | None:
        arn = PROVIDER_ARN if kind == "provider" else _identity_arn(name)
        return self.table.items.get(KEYS.owner_key(arn))

    def state(self, kind: str, name: str = PROVIDER) -> str | None:
        row = self.row(kind, name)
        return None if row is None else row["state"]


@pytest.fixture
def allocation(monkeypatch) -> _Allocation:
    world = _Allocation()
    # The entry point runs as deployed; only what would reach AWS or the wall clock is replaced.
    monkeypatch.setattr(RUNTIME.Native, "sdk_client", lambda self, service: world.client(service))
    monkeypatch.setattr(RUNTIME.Ledger, "sdk_table", lambda self: world.table)
    monkeypatch.setattr(RUNTIME, "Engine", world.engine)
    monkeypatch.setattr(RUNTIME, "time", SimpleNamespace(time=world.clock))
    monkeypatch.setenv("BROKER_CONFIG", BROKER_CONFIG_JSON)
    monkeypatch.setenv("BROKER_CONFIG_SHA256", CONFIG_SHA256)
    # The broker refuses to run with a custom AWS transport; a developer's shell may carry one.
    for name in [name for name in os.environ if name.startswith("AWS_ENDPOINT_URL") or name == "AWS_CA_BUNDLE"]:
        monkeypatch.delenv(name)
    return world


def test_create_mints_a_name_from_the_request_id_and_returns_it(allocation):
    result = allocation.request("Create")

    assert result == {"PhysicalResourceId": f"{PROVIDER}|{EXPECTED_NAME}", "Data": {"WorkloadName": EXPECTED_NAME}}
    # Both children carry the owner tags from their own create call: nothing is tagged in place.
    assert allocation.identity.identities[EXPECTED_NAME]["tags"] == OWNER_TAGS
    assert allocation.identity.provider["tags"] == OWNER_TAGS
    assert allocation.identity.provider["vendor"] == "CognitoOauth2"
    assert allocation.writes() == [
        ("create_workload_identity", EXPECTED_NAME),
        ("create_oauth2_credential_provider", PROVIDER),
    ]
    assert allocation.state("identity", EXPECTED_NAME) == allocation.state("provider") == "OWNED_TAGGED"
    assert allocation.broker.answers[-1]["brokerConfigSha256"] == CONFIG_SHA256
    assert allocation.sleeps == []


def test_the_client_secret_reaches_the_provider_and_nothing_else(allocation):
    result = allocation.request("Create")

    assert allocation.identity.provider["config"] == {"includedOauth2ProviderConfig": {
        "clientId": PUBLIC_CLIENT["clientId"],
        "clientSecret": CLIENT_SECRET,
        "issuer": PUBLIC_CLIENT["issuer"],
        "authorizationEndpoint": PUBLIC_CLIENT["authorizationEndpoint"],
        "tokenEndpoint": PUBLIC_CLIENT["tokenEndpoint"],
    }}
    for kept in (result, allocation.broker.answers, allocation.table.items):
        assert CLIENT_SECRET not in json.dumps(kept)


def test_create_never_touches_a_retained_fixed_name(allocation):
    # The fixed deterministic name of the first implementation, retained (untagged) by a failed run.
    allocation.identity.identities[PREFIX] = {"tags": {}}

    result = allocation.request("Create")

    assert result["Data"]["WorkloadName"] == EXPECTED_NAME
    assert allocation.identity.identities[PREFIX] == {"tags": {}}
    assert not any(target in {PREFIX, _identity_arn(PREFIX)} for _, target in allocation.calls)


@pytest.mark.parametrize("kind", ["provider", "identity"])
@pytest.mark.parametrize("tags", [{}, OWNER_TAGS], ids=["untagged", "with-the-owner-tags"])
def test_create_never_adopts_a_child_that_already_exists(allocation, kind, tags):
    # Made by another actor, or by a run whose answer was lost: a name, an ARN and even the
    # right tags prove nothing. The broker created what its ledger holds a receipt for.
    if kind == "provider":
        allocation.identity.provider = {"name": PROVIDER, "tags": dict(tags), "status": "READY",
                                        "secretArn": f"{MANAGED_SECRETS}foreign"}
    else:
        allocation.identity.identities[EXPECTED_NAME] = {"tags": dict(tags)}

    answer = allocation.held("Create")

    assert answer["phase"] == f"{kind}-new-generation-fresh-absence" and answer["errorClass"] == "Refused"
    assert allocation.writes() == []
    assert allocation.identity.provider is None or allocation.identity.provider["tags"] == tags
    assert list(allocation.identity.identities) == ([EXPECTED_NAME] if kind == "identity" else [])


def test_create_fails_closed_on_a_tombstoned_minted_name(allocation):
    # A per-request name can only collide through a real defect or a tombstone.
    allocation.identity.tombstones.add(EXPECTED_NAME)

    answer = allocation.held("Create")

    assert answer["phase"] == "identity-create-dispatch" and answer["errorClass"] == "Refused"
    # The service's own words stay in the broker: its answer carries allowlisted metadata only.
    assert answer["nativeFailure"] == {
        "service": "bedrock-agentcore-control", "method": "create_workload_identity",
        "phase": "identity-create-dispatch", "errorClass": "ClientError",
        "awsErrorCode": "ValidationException", "awsRequestId": "synthetic-request-id", "httpStatus": 400,
    }
    assert "already exists" not in json.dumps(answer)
    # The provider step was never reached, and the Platform secret was not read for it.
    assert allocation.identity.provider is None
    assert allocation.writes() == [("create_workload_identity", EXPECTED_NAME)]
    assert ("get_secret_value", SOURCE_SECRET) not in allocation.calls
    assert allocation.state("identity", EXPECTED_NAME) == "CREATE_DISPATCHED"


def test_create_fails_closed_on_ownership_mismatch(allocation):
    real_get = allocation.identity.get_workload_identity
    allocation.identity.get_workload_identity = lambda *, name: {
        **real_get(name=name), "workloadIdentityArn": _identity_arn("other")}

    answer = allocation.held("Create")

    assert answer["phase"] == "identity-atomic-create-live-tag-verification"
    assert allocation.identity.provider is None
    assert allocation.writes() == [("create_workload_identity", EXPECTED_NAME)]
    assert allocation.state("identity", EXPECTED_NAME) == "CREATED_TAGGED_UNVERIFIED"


def test_update_keeps_the_owned_identity(allocation):
    created = allocation.request("Create")
    allocation.calls.clear()

    updated = allocation.request("Update", physical=created["PhysicalResourceId"], request_id=SECOND_REQUEST_ID)

    assert updated == created
    assert allocation.writes() == [("update_oauth2_credential_provider", PROVIDER)]
    assert allocation.state("identity", EXPECTED_NAME) == allocation.state("provider") == "OWNED_TAGGED"


def test_update_holds_when_the_owned_identity_is_gone(allocation):
    """The handler of 2026-09 minted a replacement identity here. The broker does not:
    an owned child that is missing is a difference for a person to reconcile."""
    created = allocation.request("Create")
    del allocation.identity.identities[EXPECTED_NAME]  # vanished out-of-band
    allocation.calls.clear()

    answer = allocation.held("Update", physical=created["PhysicalResourceId"], request_id=THIRD_REQUEST_ID)

    assert answer["nativeFailure"]["method"] == "get_workload_identity"
    assert answer["nativeFailure"]["awsErrorCode"] == "ResourceNotFoundException"
    assert allocation.writes() == []
    assert THIRD_NAME not in allocation.identity.identities


def test_update_refuses_foreign_tags_on_the_owned_name(allocation):
    created = allocation.request("Create")
    allocation.identity.identities[EXPECTED_NAME]["tags"] = {"owner": "someone-else"}
    allocation.calls.clear()

    answer = allocation.held("Update", physical=created["PhysicalResourceId"], request_id=SECOND_REQUEST_ID)

    assert answer["errorClass"] == "Refused"
    assert allocation.writes() == []
    assert allocation.identity.identities[EXPECTED_NAME]["tags"] == {"owner": "someone-else"}


def test_delete_removes_only_the_owned_provider_and_identity(allocation):
    created = allocation.request("Create")
    sibling = f"{PREFIX}_runtime-4FWnYiEydR"  # managed by the Runtime, under the same prefix
    allocation.identity.identities[sibling] = {"tags": {}}
    allocation.calls.clear()

    result = allocation.request("Delete", physical=created["PhysicalResourceId"], request_id=SECOND_REQUEST_ID)

    assert result == created
    assert allocation.writes() == [
        ("delete_oauth2_credential_provider", PROVIDER),
        ("delete_workload_identity", EXPECTED_NAME),
    ]
    assert allocation.identity.provider is None and allocation.identity.managed_secrets == set()
    assert list(allocation.identity.identities) == [sibling]
    assert allocation.state("identity", EXPECTED_NAME) == allocation.state("provider") == "DELETED_ABSENT"


def test_delete_with_a_legacy_physical_id_is_held_and_touches_nothing(allocation):
    """The handler of 2026-09 answered success here and deleted no identity. The broker
    refuses the request before any call: a resource it did not create is not its to close."""
    allocation.identity.identities[PREFIX] = {"tags": {}}

    answer = allocation.held("Delete", physical=PROVIDER)

    assert answer["phase"] == "envelope"
    assert allocation.calls == [] and allocation.table.items == {}
    assert PREFIX in allocation.identity.identities


@pytest.mark.parametrize("physical", [
    f"{PROVIDER}|Other_prefix_abcdefabcdef",
    f"{PROVIDER}|{PREFIX}_runtime-4FWnYiEydR",
    f"{PROVIDER}|{PREFIX}_ABCDEFABCDEF",
    f"{PROVIDER}|{PREFIX}",
    f"Other_inference|{EXPECTED_NAME}",
    f"{PROVIDER}|{EXPECTED_NAME}|{EXPECTED_NAME}",
    "",
], ids=["foreign-prefix", "runtime-sibling", "uppercase", "fixed-name", "foreign-provider", "three-parts", "empty"])
@pytest.mark.parametrize("request_type", ["Update", "Delete"])
def test_refuses_a_physical_id_outside_this_allocation(allocation, request_type, physical):
    for name in ("Other_prefix_abcdefabcdef", f"{PREFIX}_runtime-4FWnYiEydR", PREFIX, EXPECTED_NAME):
        allocation.identity.identities[name] = {"tags": dict(OWNER_TAGS)}
    before = copy.deepcopy(allocation.identity.identities)

    answer = allocation.held(request_type, physical=physical)

    assert answer["phase"] == "envelope"
    assert allocation.calls == [] and allocation.table.items == {}
    assert allocation.identity.identities == before


@pytest.mark.parametrize("request_id", [
    "not-hex-at-all", REQUEST_ID.upper(), REQUEST_ID.replace("-", ""), REQUEST_ID[:-1], "",
], ids=["not-hex", "uppercase", "no-hyphens", "short", "empty"])
def test_minted_name_requires_a_request_id_in_uuid_form(allocation, request_id):
    answer = allocation.held("Create", request_id=request_id)

    assert answer["phase"] == "envelope"
    assert allocation.calls == [] and allocation.table.items == {}


def test_failed_provider_step_leaves_the_minted_identity_for_reconciliation(allocation):
    """The handler of 2026-09 deleted the identity it had minted in the same request. The
    broker compensates nothing: the identity stays, owned and tagged, and the request is
    marked for reconciliation."""

    def denied(**kwargs):
        allocation.calls.append(("create_oauth2_credential_provider", kwargs["name"]))
        raise _sdk_error("AccessDeniedException", 403, "not authorized to perform: secretsmanager:CreateSecret")

    allocation.identity.create_oauth2_credential_provider = denied

    answer = allocation.held("Create")

    assert answer["phase"] == "provider-create-dispatch"
    assert answer["nativeFailure"]["awsErrorCode"] == "AccessDeniedException"
    assert "secretsmanager:CreateSecret" not in json.dumps(answer)
    assert allocation.writes() == [
        ("create_workload_identity", EXPECTED_NAME),
        ("create_oauth2_credential_provider", PROVIDER),
    ]
    assert allocation.identity.identities[EXPECTED_NAME]["tags"] == OWNER_TAGS
    assert allocation.state("identity", EXPECTED_NAME) == "OWNED_TAGGED"
    assert allocation.state("provider") == "CREATE_DISPATCHED"
    request_row = allocation.table.items[KEYS.request_key(REQUEST_ID)]
    assert request_row["state"] == "FAILED_REQUIRES_RECONCILIATION"


def test_failed_update_keeps_the_identity_and_is_never_replayed(allocation):
    created = allocation.request("Create")

    def failing(**kwargs):
        allocation.calls.append(("update_oauth2_credential_provider", kwargs["name"]))
        raise _sdk_error("InternalServerErrorException", 500, "Internal server error")

    allocation.identity.update_oauth2_credential_provider = failing
    allocation.calls.clear()

    allocation.held("Update", physical=created["PhysicalResourceId"], request_id=SECOND_REQUEST_ID)

    assert allocation.writes() == [("update_oauth2_credential_provider", PROVIDER)]
    assert EXPECTED_NAME in allocation.identity.identities
    assert allocation.state("provider") == "UPDATE_DISPATCHED"

    # The same request delivered again reaches no service at all ...
    allocation.calls.clear()
    allocation.held("Update", physical=created["PhysicalResourceId"], request_id=SECOND_REQUEST_ID)
    assert allocation.calls == []
    # ... and while the outcome of that update is unknown, no later request writes either.
    allocation.held("Update", physical=created["PhysicalResourceId"], request_id=THIRD_REQUEST_ID)
    allocation.held("Delete", physical=created["PhysicalResourceId"], request_id="00000000-0000-4000-8000-000000000004")
    assert allocation.writes() == []
    assert EXPECTED_NAME in allocation.identity.identities and allocation.identity.provider is not None


def test_children_are_tagged_by_their_create_call_and_there_is_no_tag_route(allocation):
    allocation.request("Create")

    assert not any(operation == "tag_resource" for operation, _ in allocation.calls)
    assert all("tag_resource" not in routes for routes in RUNTIME.ROUTES.values())
    adapter = RUNTIME.Native(REGION)
    with pytest.raises(PROTOCOL.Refused, match="Native route is forbidden"):
        adapter(lambda: None, "bedrock-agentcore-control", "tag_resource", resourceArn=PROVIDER_ARN, tags=OWNER_TAGS)
    assert adapter.calls == 0 and not any(operation == "tag_resource" for operation, _ in allocation.calls)


def test_every_sdk_client_of_the_broker_makes_one_attempt_and_takes_no_proxy(monkeypatch):
    built = []

    class Session:
        def __init__(self, **kwargs):
            self.kwargs = kwargs

        def client(self, service, **options):
            built.append((service, self.kwargs, options))

        def resource(self, service, **options):
            built.append((service, self.kwargs, options))
            return SimpleNamespace(Table=lambda name: name)

    monkeypatch.setattr(boto3, "Session", Session)
    RUNTIME.Native(REGION).sdk_client("bedrock-agentcore-control")
    RUNTIME.Native(REGION).sdk_client("secretsmanager")
    RUNTIME.Ledger(BROKER_CONFIG["ledgerTableName"], REGION, lambda: None).sdk_table()

    assert [service for service, _, _ in built] == ["bedrock-agentcore-control", "secretsmanager", "dynamodb"]
    for _, session, options in built:
        assert session == {"region_name": REGION} and set(options) == {"config"}
        config = options["config"]
        assert config.retries == {"total_max_attempts": 1, "mode": "standard"}
        assert config.connect_timeout == 5 and config.read_timeout == 20
        assert config.proxies == {}


@pytest.mark.parametrize("live_tags", [{}, {"owner": "another-actor"}, {**OWNER_TAGS, "extra": "tag"}],
                         ids=["untagged", "foreign", "one-more"])
def test_created_child_whose_tags_differ_is_neither_repaired_nor_deleted(allocation, live_tags):
    """The handler of 2026-09 tagged the provider after creating it and deleted a creation it
    knew to be untagged. The broker has no tag call and no compensating delete: it holds."""
    real_create = allocation.identity.create_oauth2_credential_provider

    def create(**kwargs):
        response = real_create(**kwargs)
        allocation.identity.provider["tags"] = dict(live_tags)
        return response

    allocation.identity.create_oauth2_credential_provider = create

    answer = allocation.held("Create")

    assert answer["phase"] == "provider-atomic-create-live-tag-verification"
    assert allocation.identity.provider["tags"] == live_tags
    assert allocation.writes() == [
        ("create_workload_identity", EXPECTED_NAME),
        ("create_oauth2_credential_provider", PROVIDER),
    ]
    assert allocation.state("provider") == "CREATED_TAGGED_UNVERIFIED"


def test_create_response_loss_never_adopts_tags_or_deletes_the_provider(allocation):
    real_create = allocation.identity.create_oauth2_credential_provider

    def lose_response(**kwargs):
        real_create(**kwargs)
        raise TimeoutError("ambiguous create")

    allocation.identity.create_oauth2_credential_provider = lose_response

    answer = allocation.held("Create")

    assert answer["phase"] == "provider-create-dispatch"
    assert answer["nativeFailure"] == {
        "service": "bedrock-agentcore-control", "method": "create_oauth2_credential_provider",
        "phase": "provider-create-dispatch", "errorClass": "TimeoutError",
    }
    assert allocation.identity.provider is not None  # it exists; the broker holds no receipt for it
    assert allocation.state("provider") == "CREATE_DISPATCHED"
    assert allocation.row("provider").get("creatorReceipt") is None

    # Neither the same request again nor a new one adopts it, creates beside it or reaches a service.
    allocation.calls.clear()
    allocation.held("Create")
    allocation.held("Create", request_id=SECOND_REQUEST_ID)
    assert allocation.calls == []
    assert list(allocation.identity.identities) == [EXPECTED_NAME]


@pytest.mark.parametrize("field,value", [
    ("credentialProviderArn", PROVIDER_ARN + "-foreign"),
    ("name", "foreign"),
    ("clientSecretArn", {"secretArn": f"arn:aws:secretsmanager:{REGION}:{ACCOUNT}:secret:foreign"}),
    ("ResponseMetadata", {"RequestId": "create-proof", "HTTPStatusCode": 200}),
    ("ResponseMetadata", {"HTTPStatusCode": 201}),
], ids=["foreign-arn", "foreign-name", "foreign-secret", "http-200", "no-request-id"])
def test_unproven_create_response_confers_no_ownership(allocation, field, value):
    real_create = allocation.identity.create_oauth2_credential_provider
    allocation.identity.create_oauth2_credential_provider = lambda **kwargs: {**real_create(**kwargs), field: value}

    answer = allocation.held("Create")

    assert answer["phase"] == "provider-create-dispatch"
    assert allocation.state("provider") == "CREATE_DISPATCHED"
    assert allocation.row("provider").get("creatorReceipt") is None
    assert allocation.writes() == [
        ("create_workload_identity", EXPECTED_NAME),
        ("create_oauth2_credential_provider", PROVIDER),
    ]


def test_changed_managed_secret_after_creation_is_held(allocation):
    real_get = allocation.identity.get_oauth2_credential_provider

    def changed(*, name):
        response = real_get(name=name)
        response["clientSecretArn"] = {"secretArn": response["clientSecretArn"]["secretArn"] + "-changed"}
        return response

    allocation.identity.get_oauth2_credential_provider = changed

    answer = allocation.held("Create")

    assert answer["phase"] == "provider-atomic-create-live-tag-verification"
    assert allocation.writes() == [
        ("create_workload_identity", EXPECTED_NAME),
        ("create_oauth2_credential_provider", PROVIDER),
    ]
    assert allocation.state("provider") == "CREATED_TAGGED_UNVERIFIED"


def test_a_completed_request_delivered_again_returns_its_answer_and_reaches_no_service(allocation):
    created = allocation.request("Create")
    allocation.calls.clear()

    assert allocation.request("Create") == created
    assert allocation.calls == []


def test_a_new_generation_after_a_closed_delete_mints_a_new_name(allocation):
    created = allocation.request("Create")
    allocation.request("Delete", physical=created["PhysicalResourceId"], request_id=SECOND_REQUEST_ID)
    allocation.calls.clear()

    again = allocation.request("Create", request_id=THIRD_REQUEST_ID)

    # The first name is a tombstone now; the new generation never asks for it.
    assert again == {"PhysicalResourceId": f"{PROVIDER}|{THIRD_NAME}", "Data": {"WorkloadName": THIRD_NAME}}
    assert EXPECTED_NAME in allocation.identity.tombstones
    assert not any(target == EXPECTED_NAME for _, target in allocation.calls)
    assert allocation.writes() == [
        ("create_workload_identity", THIRD_NAME),
        ("create_oauth2_credential_provider", PROVIDER),
    ]
    assert allocation.identity.provider["tags"] == OWNER_TAGS
    assert allocation.state("identity", EXPECTED_NAME) == "DELETED_ABSENT"
    assert allocation.state("identity", THIRD_NAME) == allocation.state("provider") == "OWNED_TAGGED"


def test_a_new_generation_never_adopts_a_provider_that_reappeared(allocation):
    created = allocation.request("Create")
    allocation.request("Delete", physical=created["PhysicalResourceId"], request_id=SECOND_REQUEST_ID)
    # Another actor makes a provider of the same name, with the owner tags, after the delete closed.
    allocation.identity.provider = {"name": PROVIDER, "tags": dict(OWNER_TAGS), "status": "READY",
                                    "secretArn": f"{MANAGED_SECRETS}foreign"}
    allocation.calls.clear()

    answer = allocation.held("Create", request_id=THIRD_REQUEST_ID)

    assert answer["phase"] == "provider-closed-generation-fresh-absence" and answer["errorClass"] == "Refused"
    assert allocation.writes() == []
    assert allocation.state("provider") == "DELETED_ABSENT"
    assert allocation.identity.identities == {}


def test_create_after_a_delete_of_unknown_outcome_is_held(allocation):
    created = allocation.request("Create")
    real_delete = allocation.identity.delete_oauth2_credential_provider

    def lose_response(**kwargs):
        real_delete(**kwargs)
        raise TimeoutError("ambiguous delete")

    allocation.identity.delete_oauth2_credential_provider = lose_response
    allocation.held("Delete", physical=created["PhysicalResourceId"], request_id=SECOND_REQUEST_ID)
    assert allocation.identity.provider is None  # deleted; the broker holds no receipt of it
    assert allocation.state("provider") == "DELETE_DISPATCHED"
    allocation.calls.clear()

    answer = allocation.held("Create", request_id=THIRD_REQUEST_ID)

    # An absent provider is not proof that the generation closed: nothing is read, nothing is made.
    assert answer["phase"] == "envelope" and answer["errorClass"] == "Refused"
    assert allocation.calls == []
    assert allocation.identity.provider is None and list(allocation.identity.identities) == [EXPECTED_NAME]


def test_a_request_that_reaches_the_broker_after_its_deadline_changes_nothing(allocation):
    allocation.broker.seconds_before_start = 571  # the handler's deadline is 570 seconds ahead

    answer = allocation.held("Create")

    assert answer["phase"] == "envelope"
    assert allocation.calls == [] and allocation.table.items == {}


def _envelope(not_after: int = int(NOW) + 570) -> dict:
    return {"schema": 1, "requestType": "Create", "stackId": STACK_ID, "logicalResourceId": LOGICAL_ID,
            "requestId": REQUEST_ID, "physicalResourceId": "", "notAfter": not_after}


def test_the_broker_accepts_no_deadline_more_than_580_seconds_ahead(allocation):
    # The handler asks for 570 at most; a caller cannot buy the broker more time.
    answer = RUNTIME.lambda_handler(_envelope(int(NOW) + 581), _broker_context())

    assert answer["ok"] is False and answer["phase"] == "envelope"
    assert allocation.calls == [] and allocation.table.items == {}
    assert RUNTIME.lambda_handler(_envelope(int(NOW) + 580), _broker_context())["ok"] is True


@pytest.mark.parametrize("name,value", [
    ("BROKER_CONFIG_SHA256", "0" * 64),
    ("BROKER_CONFIG", BROKER_CONFIG_JSON.replace('"cost-centre":"engineering"', '"cost-centre":"another"')),
    ("BROKER_CONFIG", json.dumps(BROKER_CONFIG, sort_keys=True)),
    ("AWS_ENDPOINT_URL", "https://endpoint.invalid"),
    ("AWS_ENDPOINT_URL_SECRETS_MANAGER", "https://endpoint.invalid"),
    ("AWS_CA_BUNDLE", "/synthetic/bundle.pem"),
], ids=["another-hash", "another-config", "config-not-canonical", "endpoint", "service-endpoint", "ca-bundle"])
def test_the_broker_runs_only_with_its_hashed_configuration_and_the_default_transport(
        allocation, monkeypatch, name, value):
    monkeypatch.setenv(name, value)

    answer = RUNTIME.lambda_handler(_envelope(), _broker_context())

    assert answer["ok"] is False and answer["phase"] == "immutable-runtime-contract"
    assert allocation.calls == [] and allocation.table.items == {}


@pytest.mark.parametrize("version,arn", [
    ("$LATEST", BROKER_ARN.rsplit(":", 1)[0]),
    ("$LATEST", BROKER_ARN.rsplit(":", 1)[0] + ":$LATEST"),
    ("8", BROKER_ARN),
    (BROKER_VERSION, BROKER_ARN.replace("-primary-", "-secondary-")),
    (BROKER_VERSION, BROKER_ARN.replace(ACCOUNT, PLATFORM_ACCOUNT)),
], ids=["unqualified", "latest", "version-not-in-arn", "another-allocation", "another-account"])
def test_the_broker_answers_only_as_its_own_published_version(allocation, version, arn):
    answer = RUNTIME.lambda_handler(_envelope(), _broker_context(version, arn))

    assert answer["ok"] is False and answer["phase"] == "immutable-runtime-contract"
    assert answer["automaticMutationRetryAllowed"] is False
    assert allocation.calls == [] and allocation.table.items == {}
    # The same envelope is served when the context is the published version's own.
    assert RUNTIME.lambda_handler(_envelope(), _broker_context())["ok"] is True
