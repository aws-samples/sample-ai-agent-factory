"""Offline contract and differential tests; no SDK clients or requests are used."""
import base64
import codecs
import copy
import hashlib
from importlib.machinery import SourceFileLoader
import importlib.util
import json
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).parent))
import index

# Immutable test oracle outside the Lambda asset directory: never a runtime path.
BASELINE_FIXTURE = (Path(__file__).parents[2]
                    / "test/fixtures/guardrail-interceptor-baseline-790e88.py.txt")
assert hashlib.sha256(BASELINE_FIXTURE.read_bytes()).hexdigest() == (
    "790e88db21742348fddbdb992cdf5a4dfe4dea72e4d20218323f24369364c62f")
loader = SourceFileLoader("baseline_index", str(BASELINE_FIXTURE))
spec = importlib.util.spec_from_loader(loader.name, loader)
baseline = importlib.util.module_from_spec(spec)
spec.loader.exec_module(baseline)

MODEL = "agenticai-workload-test-nonprod-bedrock/openai.gpt-oss-120b"
DEFAULTS = {"reasoning_effort": "low", "service_tier": "priority"}
PATH = "/v1/chat/completions"
SECRET_TEXT = "wire-preservation-sentinel Ω with braces } and escaped quote \""


class Bedrock:
    def __init__(self, mode="allow"):
        self.mode, self.calls = mode, []

    def apply_guardrail(self, **request):
        self.calls.append(copy.deepcopy(request))
        if self.mode == "error":
            raise index.GuardrailUnavailable("offline guardrail unavailable")
        if self.mode == "malformed":
            return {}
        if self.mode == "block":
            return {"action": "GUARDRAIL_INTERVENED", "assessments": [
                {"contentPolicy": {"filters": [{"type": "PROMPT_ATTACK", "action": "BLOCKED"}]}}]}
        if self.mode == "anonymize":
            return {"action": "GUARDRAIL_INTERVENED", "assessments": [
                {"sensitiveInformationPolicy": {"piiEntities": [{"type": "EMAIL", "action": "ANONYMIZED"}]}}]}
        return {"action": "NONE"}


def event(payload=None, *, raw=None, method="POST", path=PATH):
    if raw is None:
        raw = json.dumps(payload).encode()
    return {"interceptorInputVersion": "1.0", "http": {"gatewayRequest": {
        "path": path, "httpMethod": method, "body": base64.b64encode(raw).decode(),
        "headers": {"x-caller-retained": "unchanged"},
    }}}


def payload(**extra):
    return {"model": MODEL, "messages": [{"role": "user", "content": SECRET_TEXT}], **extra}


def decoded(result):
    return json.loads(base64.b64decode(result["http"]["transformedGatewayRequest"]["body"]))


@pytest.fixture(autouse=True)
def environment(monkeypatch):
    monkeypatch.setenv("GUARDRAIL_IDENTIFIER", "offline-only")
    monkeypatch.setenv("GUARDRAIL_VERSION", "DRAFT")
    monkeypatch.setenv("MAX_GUARDED_CHARACTERS", "200000")
    for key in ("INFERENCE_REQUEST_DEFAULTS_MODEL", "INFERENCE_REQUEST_DEFAULTS_JSON",
                "TRUSTED_SYSTEM_PROMPT_SHA256", "BLOCKED_MESSAGE"):
        monkeypatch.delenv(key, raising=False)
    # A new accidental SDK client construction is a test failure, never a network attempt.
    monkeypatch.setattr(index.boto3, "client", lambda *a, **k: pytest.fail("No SDK client in offline tests"))


@pytest.fixture
def bedrock(monkeypatch):
    fake = Bedrock()
    monkeypatch.setattr(index, "_bedrock_runtime", lambda: fake)
    return fake


@pytest.fixture
def enabled(monkeypatch):
    monkeypatch.setenv("INFERENCE_REQUEST_DEFAULTS_MODEL", MODEL)
    monkeypatch.setenv("INFERENCE_REQUEST_DEFAULTS_JSON", json.dumps(DEFAULTS))


def test_absent_defaults_only_after_real_guardrail_allow(enabled, bedrock, monkeypatch):
    called = []
    original = index.allowed_request_defaults

    def after_allow(request, body, request_id):
        assert bedrock.calls and bedrock.calls[0]["source"] == "INPUT"
        called.append(True)
        return original(request, body, request_id)

    monkeypatch.setattr(index, "allowed_request_defaults", after_allow)
    request = event(payload())
    original_request = copy.deepcopy(request)
    result = index.handler(request, None)
    assert decoded(result) == payload(**DEFAULTS)
    assert called == [True] and request == original_request
    assert set(result["http"]["transformedGatewayRequest"]) == {"body"}
    assert bedrock.calls[0]["content"] == [{"text": {"text": SECRET_TEXT}}]


@pytest.mark.parametrize("key,value", [
    ("reasoning_effort", None), ("reasoning_effort", "high"), ("reasoning_effort", ""),
    ("reasoning_effort", 7), ("reasoning_effort", {"invalid": True}),
    ("service_tier", None), ("service_tier", "standard"), ("service_tier", False),
])
def test_explicit_values_including_invalid_are_preserved_for_upstream_validation(enabled, bedrock, caplog, key, value):
    body = payload(**{key: value})
    result = decoded(index.handler(event(body), None))
    assert result[key] == value
    other = (set(DEFAULTS) - {key}).pop()
    assert result[other] == DEFAULTS[other]
    assert {k: v for k, v in result.items() if k not in DEFAULTS} == body_without_defaults(body)
    records = [json.loads(record.message) for record in caplog.records]
    assert next(row["parameterCount"] for row in records if row["decision"] == "request_defaults_applied") == 1


def body_without_defaults(body):
    return {k: v for k, v in body.items() if k not in DEFAULTS}


def test_both_explicit_values_leave_original_body_untouched(enabled, bedrock):
    request = event(payload(reasoning_effort=None, service_tier={"invalid": 42}))
    before = copy.deepcopy(request)
    assert index.handler(request, None) == baseline.passthrough()
    assert request == before


@pytest.mark.parametrize("method,path,model", [
    ("GET", PATH, MODEL), ("post", PATH, MODEL), ("PUT", PATH, MODEL),
    ("POST", PATH + "/", MODEL), ("POST", "/inference/v1/responses", MODEL),
    ("POST", "/inference/v1/chat/completions", MODEL),
    ("POST", "/mcp", MODEL), ("POST", PATH + "?x=1", MODEL),
    ("POST", PATH, "openai.gpt-oss-120b"),
    ("POST", PATH, "agenticai-workload-test-prod-bedrock/openai.gpt-oss-120b"),
    ("POST", PATH, MODEL + "-other"), ("POST", PATH, None),
])
def test_exact_method_route_and_model_boundary(enabled, bedrock, method, path, model):
    request = event(payload(model=model), method=method, path=path)
    original = copy.deepcopy(request)
    assert index.handler(request, None) == baseline.passthrough()
    assert request == original and bedrock.calls


@pytest.mark.parametrize("encoding,bom", [
    ("utf-8", b""), ("utf-8", codecs.BOM_UTF8),
    ("utf-16-le", b""), ("utf-16-be", b""),
    ("utf-16-le", codecs.BOM_UTF16_LE), ("utf-16-be", codecs.BOM_UTF16_BE),
    ("utf-32-le", b""), ("utf-32-be", b""),
    ("utf-32-le", codecs.BOM_UTF32_LE), ("utf-32-be", codecs.BOM_UTF32_BE),
])
def test_original_wire_bytes_unicode_numbers_security_fields_and_headers_are_lossless(enabled, bedrock, encoding, bom):
    message = json.dumps({"role": "user", "content": 'Ω unicode \\n braces } "'},
                         ensure_ascii=False, separators=(",", ":"))
    text = (' \n{\n "model": "' + MODEL + '",\n'
            ' "messages": [' + message + '],'
            ' "system":"system input", "instructions":"instructions input",'
            ' "tools":[{"type":"function","function":{"name":"echo","parameters":{"type":"object"}}}],'
            ' "guardrail_identifier":"caller-value", "stream":true, "temperature":1.2300e-09,'
            ' "huge":1234567890123456789012345678901234567890, "other":1, "other":2'
            ' }\r\n\t')
    raw = bom + text.encode(encoding)
    request = event(raw=raw)
    before = copy.deepcopy(request)
    result = index.handler(request, None)
    transformed = base64.b64decode(result["http"]["transformedGatewayRequest"]["body"])
    suffix = text.rfind("}")
    inserted = ',"reasoning_effort":"low","service_tier":"priority"'
    assert transformed == bom + (text[:suffix] + inserted + text[suffix:]).encode(encoding)
    restored = transformed.decode(encoding).replace(inserted, "", 1).encode(encoding)
    assert restored == raw
    expected = json.loads(raw)
    expected.update(DEFAULTS)
    assert decoded(result) == expected
    assert request == before
    assert set(result["http"]["transformedGatewayRequest"]) == {"body"}
    assert len(bedrock.calls) == 4  # user, system, instructions, tools remain individually guarded.


@pytest.mark.parametrize("mode,status", [("block", 403), ("anonymize", 403),
                                        ("error", 503), ("malformed", 503)])
def test_blocked_and_unavailable_guardrail_never_reaches_adapter(enabled, monkeypatch, mode, status):
    fake = Bedrock(mode)
    monkeypatch.setattr(index, "_bedrock_runtime", lambda: fake)
    monkeypatch.setattr(index, "allowed_request_defaults",
                        lambda *a: pytest.fail("Adapter must not run before guardrail allow"))
    result = index.handler(event(payload()), None)
    assert result["http"]["transformedGatewayResponse"]["statusCode"] == status
    assert "transformedGatewayRequest" not in result["http"]


@pytest.mark.parametrize("model,configured", [
    (None, json.dumps(DEFAULTS)), (MODEL, None), ("", json.dumps(DEFAULTS)),
    (MODEL + "-wrong", json.dumps(DEFAULTS)), (MODEL, ""), (MODEL, "{bad-json"),
    (MODEL, "[]"), (MODEL, "null"),
    (MODEL, '{"reasoning_effort":"high","service_tier":"priority"}'),
    (MODEL, '{"reasoning_effort":"low","service_tier":"standard"}'),
    (MODEL, '{"reasoning_effort":"low","service_tier":"priority","extra":1}'),
    (MODEL, '{"reasoning_effort":"high","reasoning_effort":"low","service_tier":"priority"}'),
])
def test_invalid_opt_in_configuration_fails_closed_after_guardrail_allow(monkeypatch, bedrock, model, configured):
    if model is not None:
        monkeypatch.setenv("INFERENCE_REQUEST_DEFAULTS_MODEL", model)
    if configured is not None:
        monkeypatch.setenv("INFERENCE_REQUEST_DEFAULTS_JSON", configured)
    result = index.handler(event(payload()), None)
    assert bedrock.calls
    assert result["http"]["transformedGatewayResponse"]["statusCode"] == 503
    assert "transformedGatewayRequest" not in result["http"]


@pytest.mark.parametrize("body", [
    {"model": MODEL}, {"model": MODEL, "messages": []},
    {"model": MODEL, "messages": [{"role": "user", "content": ""}]},
])
def test_no_text_never_runs_adapter_even_with_invalid_configuration(monkeypatch, body):
    monkeypatch.setenv("INFERENCE_REQUEST_DEFAULTS_MODEL", "invalid")
    monkeypatch.setattr(index, "_bedrock_runtime", lambda: pytest.fail("No text must not call guardrail"))
    assert index.handler(event(body), None) == baseline.passthrough()


@pytest.mark.parametrize("mode,status", [("block", 403), ("error", 503)])
def test_invalid_defaults_do_not_mask_mandatory_guardrail_outcomes(monkeypatch, mode, status):
    monkeypatch.setenv("INFERENCE_REQUEST_DEFAULTS_MODEL", "invalid")
    fake = Bedrock(mode)
    monkeypatch.setattr(index, "_bedrock_runtime", lambda: fake)
    result = index.handler(event(payload()), None)
    assert result["http"]["transformedGatewayResponse"]["statusCode"] == status
    assert "transformedGatewayRequest" not in result["http"]


def test_invalid_defaults_do_not_change_other_model_or_route(monkeypatch, bedrock):
    monkeypatch.setenv("INFERENCE_REQUEST_DEFAULTS_MODEL", "invalid")
    assert index.handler(event(payload(model="other")), None) == baseline.passthrough()
    assert index.handler(event(payload(), path="/inference/v1/responses"), None) == baseline.passthrough()


def test_guardrail_misconfiguration_invalid_json_and_size_limit_remain_closed(enabled, monkeypatch, bedrock):
    monkeypatch.delenv("GUARDRAIL_IDENTIFIER")
    assert index.handler(event(payload()), None)["http"]["transformedGatewayResponse"]["statusCode"] == 503
    monkeypatch.setenv("GUARDRAIL_IDENTIFIER", "offline-only")
    assert index.handler(event(raw=b"{bad"), None)["http"]["transformedGatewayResponse"]["statusCode"] == 400
    monkeypatch.setenv("MAX_GUARDED_CHARACTERS", "3")
    assert index.handler(event(payload()), None)["http"]["transformedGatewayResponse"]["statusCode"] == 413
    assert not bedrock.calls


def test_mcp_and_response_shapes_unchanged_even_with_invalid_configuration(monkeypatch):
    monkeypatch.setenv("INFERENCE_REQUEST_DEFAULTS_MODEL", "invalid")
    monkeypatch.setattr(index, "_bedrock_runtime", lambda: pytest.fail("No HTTP input to guard"))
    mcp = {"mcp": {"gatewayRequest": {"body": {"method": "tools/list"}}}}
    response = {"http": {"gatewayResponse": {"body": "opaque"}}}
    assert index.handler(mcp, None) == baseline.handler(mcp, None)
    assert index.handler(response, None) == baseline.handler(response, None)


def test_ambiguous_duplicate_model_is_not_adapted(enabled, bedrock):
    raw = ('{"model":"other","model":"' + MODEL
           + '","messages":[{"role":"user","content":"hello"}]}').encode()
    assert index.handler(event(raw=raw), None) == baseline.passthrough()
    assert bedrock.calls


@pytest.mark.parametrize("mode,body", [
    ("allow", payload()), ("allow", payload(reasoning_effort=None, service_tier=False)),
    ("allow", {"model": MODEL}), ("block", payload()), ("anonymize", payload()),
    ("malformed", payload()), ("allow", []), ("allow", None),
])
def test_disabled_behavior_and_guarded_inputs_equal_baseline(monkeypatch, mode, body):
    old_fake, new_fake = Bedrock(mode), Bedrock(mode)
    monkeypatch.setattr(baseline, "_bedrock_runtime", lambda: old_fake)
    monkeypatch.setattr(index, "_bedrock_runtime", lambda: new_fake)
    request = event(body)
    old, new = baseline.handler(copy.deepcopy(request), None), index.handler(copy.deepcopy(request), None)
    assert new == old and new_fake.calls == old_fake.calls


def test_body_never_logged(enabled, bedrock, caplog):
    index.handler(event(payload()), None)
    assert SECRET_TEXT not in caplog.text
    records = [json.loads(record.message) for record in caplog.records]
    applied = next(row for row in records if row["decision"] == "request_defaults_applied")
    assert applied == {"decision": "request_defaults_applied", "path": PATH,
                       "requestId": "", "parameterCount": 2}
    assert all(value not in caplog.text for value in (MODEL, "reasoning_effort", "service_tier", "priority"))
