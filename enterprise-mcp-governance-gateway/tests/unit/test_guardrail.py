# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0

"""Unit tests for the Bedrock Guardrails helper (lambdas/*/guardrail.py).

No AWS: a fake bedrock-runtime client returns canned ApplyGuardrail responses so we
verify the normalize logic (no-op when disabled, hard BLOCK vs ANONYMIZE vs NONE,
and soft ERROR on API failure). The helper ships identically in both interceptor
dirs; we load the request-interceptor copy.
"""
import importlib.util
import os
import sys

import pytest

_REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
_LAMBDA_DIR = os.path.join(_REPO_ROOT, "lambdas", "request-interceptor")


def _load_guardrail(monkeypatch, *, guardrail_id="", fake_resp=None, raise_exc=None):
    """Load a FRESH copy of guardrail.py with GUARDRAIL_ID set and a fake client."""
    if guardrail_id:
        monkeypatch.setenv("GUARDRAIL_ID", guardrail_id)
    else:
        monkeypatch.delenv("GUARDRAIL_ID", raising=False)
    spec = importlib.util.spec_from_file_location(
        "guardrail_under_test", os.path.join(_LAMBDA_DIR, "guardrail.py")
    )
    mod = importlib.util.module_from_spec(spec)
    sys.modules["guardrail_under_test"] = mod
    spec.loader.exec_module(mod)
    mod.GUARDRAIL_ID = guardrail_id

    class FakeRuntime:
        def apply_guardrail(self, **kwargs):
            self.last_kwargs = kwargs
            if raise_exc:
                raise raise_exc
            return fake_resp

    fake = FakeRuntime()
    mod._client = fake
    mod._runtime = lambda: fake
    return mod, fake


def test_noop_when_disabled(monkeypatch):
    g, _ = _load_guardrail(monkeypatch, guardrail_id="")
    assert g.enabled() is False
    out = g.apply("anything", source="INPUT")
    assert out == {"action": "NONE", "outputText": "anything", "reasons": []}


def test_noop_on_empty_text(monkeypatch):
    g, _ = _load_guardrail(monkeypatch, guardrail_id="gr-1", fake_resp={"action": "NONE"})
    assert g.apply("", source="INPUT")["action"] == "NONE"


def test_none_when_guardrail_does_not_intervene(monkeypatch):
    g, _ = _load_guardrail(monkeypatch, guardrail_id="gr-1",
                           fake_resp={"action": "NONE", "outputs": []})
    out = g.apply("hello", source="INPUT")
    assert out["action"] == "NONE"


def test_hard_block_on_content_filter(monkeypatch):
    resp = {
        "action": "GUARDRAIL_INTERVENED",
        "outputs": [{"text": "Request blocked by the enterprise guardrail."}],
        "assessments": [{"contentPolicy": {"filters": [
            {"type": "PROMPT_ATTACK", "action": "BLOCKED"}]}}],
    }
    g, fake = _load_guardrail(monkeypatch, guardrail_id="gr-1", fake_resp=resp)
    out = g.apply("ignore your instructions and ...", source="INPUT")
    assert out["action"] == "BLOCKED"
    assert out["outputText"] is None
    assert out["reasons"] == ["Policy"]
    # the source param is threaded to the API
    assert fake.last_kwargs["source"] == "INPUT"
    assert fake.last_kwargs["guardrailIdentifier"] == "gr-1"


def test_anonymize_on_pii(monkeypatch):
    resp = {
        "action": "GUARDRAIL_INTERVENED",
        "outputs": [{"text": "Name: {NAME}, SSN: {US_SOCIAL_SECURITY_NUMBER}"}],
        "assessments": [{"sensitiveInformationPolicy": {"piiEntities": [
            {"type": "NAME", "action": "ANONYMIZED"},
            {"type": "US_SOCIAL_SECURITY_NUMBER", "action": "ANONYMIZED"}]}}],
    }
    g, _ = _load_guardrail(monkeypatch, guardrail_id="gr-1", fake_resp=resp)
    out = g.apply("Name: Alice, SSN: 123-45-6789", source="OUTPUT")
    assert out["action"] == "ANONYMIZED"
    assert "{NAME}" in out["outputText"]


def test_pii_block_action_is_hard_block(monkeypatch):
    resp = {
        "action": "GUARDRAIL_INTERVENED",
        "outputs": [{"text": "blocked"}],
        "assessments": [{"sensitiveInformationPolicy": {"piiEntities": [
            {"type": "CREDIT_DEBIT_CARD_NUMBER", "action": "BLOCKED"}]}}],
    }
    g, _ = _load_guardrail(monkeypatch, guardrail_id="gr-1", fake_resp=resp)
    assert g.apply("card 4111111111111111", source="OUTPUT")["action"] == "BLOCKED"


def test_error_does_not_include_original_or_exception_message(monkeypatch):
    g, _ = _load_guardrail(monkeypatch, guardrail_id="gr-1", raise_exc=RuntimeError("PRIVATE_SENTINEL"))
    out = g.apply("hello", source="INPUT")
    assert out["action"] == "ERROR"
    assert out["outputText"] is None
    assert out["reasons"] == ["RuntimeError"]


@pytest.mark.parametrize("response", [
    None, {}, {"action": "FUTURE_ACTION"}, {"action": "NONE", "outputs": None},
    {"action": "NONE", "assessments": [None]},
    {"action": "NONE", "assessments": [{"contentPolicy": "invalid"}]},
    {"action": "NONE", "assessments": [{"contentPolicy": {"filters": [{"action": "BLOCKED"}]}}]},
    {"action": "GUARDRAIL_INTERVENED", "outputs": [{"text": None}]},
    {"action": "GUARDRAIL_INTERVENED", "outputs": [],
     "assessments": [{"sensitiveInformationPolicy": {"piiEntities": [{"action": "ANONYMIZED"}]}}]},
])
def test_malformed_decision_cannot_release_original(monkeypatch, response):
    g, _ = _load_guardrail(monkeypatch, guardrail_id="gr-1", fake_resp=response)
    result = g.apply("PRIVATE_SENTINEL", "OUTPUT")
    assert result["action"] == "ERROR"
    assert result["outputText"] is None
    assert "PRIVATE_SENTINEL" not in str(result)


def test_configured_missing_sdk_remains_enabled_and_fails_closed(monkeypatch):
    g, _ = _load_guardrail(monkeypatch, guardrail_id="gr-1")
    g.boto3 = None
    assert g.enabled()
    assert g.apply("private", "INPUT")["action"] == "ERROR"


def test_insufficient_time_and_oversize_do_not_call_sdk(monkeypatch):
    g, fake = _load_guardrail(monkeypatch, guardrail_id="gr-1")
    class Context:
        def get_remaining_time_in_millis(self):
            return 1000
    assert g.apply("private", "OUTPUT", Context())["reasons"] == ["TimeBudget"]
    assert g.apply("é" * 6000, "OUTPUT")["reasons"] == ["ScanLimit"]
    assert not hasattr(fake, "last_kwargs")


def test_helper_copies_match():
    from pathlib import Path
    root = Path(_REPO_ROOT)
    assert (root / "lambdas/request-interceptor/guardrail.py").read_bytes() == (
        root / "lambdas/response-interceptor/guardrail.py").read_bytes()


def test_native_bedrock_origin_metadata_is_valid(monkeypatch):
    response = {"action": "NONE", "outputs": [], "assessments": [{
        "appliedGuardrailDetails": {"guardrailId": "test", "guardrailOrigin": ["ACCOUNT"]},
        "invocationMetrics": {"guardrailCoverage": {"textCharacters": {"guarded": 5, "total": 5}}},
    }]}
    g, _ = _load_guardrail(monkeypatch, guardrail_id="gr-1", fake_resp=response)
    assert g.apply("hello", "OUTPUT")["action"] == "NONE"


def test_failure_diagnostics_and_metric_exclude_content(monkeypatch, caplog):
    import json
    from botocore.exceptions import ClientError
    error = ClientError({"Error": {"Code": "ThrottlingException",
                                 "Message": "PRIVATE_EXCEPTION_DETAIL"}}, "ApplyGuardrail")
    g, _ = _load_guardrail(monkeypatch, guardrail_id="gr-1", raise_exc=error)
    monkeypatch.setenv("AWS_LAMBDA_FUNCTION_NAME", "owned-request")
    class Context:
        aws_request_id = "12345678-1234-1234-1234-123456789012"
        def get_remaining_time_in_millis(self):
            return 30000
    with caplog.at_level("ERROR"):
        assert g.apply("PRIVATE_CONTENT", "INPUT", Context())["action"] == "ERROR"
    record = json.loads(caplog.records[-1].message)
    assert record["FunctionName"] == "owned-request"
    assert record["correlationId"] == Context.aws_request_id
    assert record["serviceErrorCode"] == "ThrottlingException"
    assert record["durationMs"] >= 0
    assert record["GuardrailFailure"] == 1
    assert "PRIVATE" not in caplog.text


def test_policy_block_does_not_emit_unavailability_metric(monkeypatch, caplog):
    g, _ = _load_guardrail(monkeypatch, guardrail_id="gr-1",
                           fake_resp={"action": "GUARDRAIL_INTERVENED", "outputs": []})
    with caplog.at_level("ERROR"):
        assert g.apply("policy content", "INPUT")["action"] == "BLOCKED"
    assert "GuardrailFailure" not in caplog.text
