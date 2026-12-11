"""Pure synthetic handoff tests: no AWS clients, credentials or live versions."""
import copy
from datetime import datetime, timezone
import hashlib
import io
import json
import unittest

import runtime_canary_publication as p

META = {"HTTPStatusCode": 200, "RetryAttempts": 0}
EXECUTION = "11111111-2222-3333-4444-555555555555"
A1, A2 = "111111111111", "222222222222"
ALIAS = f"arn:aws:lambda:eu-west-1:{A1}:function:synthetic-router:live"
RUNTIME = f"arn:aws:bedrock-agentcore:eu-west-1:{A1}:runtime/synthetic_runtime-abcdefghij"
ROUTER_STACK = f"arn:aws:cloudformation:eu-west-1:{A1}:stack/SyntheticRouter/aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa"
RUNTIME_STACK = f"arn:aws:cloudformation:eu-west-1:{A1}:stack/SyntheticRuntime/bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb"
SOURCE = "s3-sha256:" + "a" * 64
SOURCE_VERSION = "synthetic-source-version"
SOURCE_BUCKET, SOURCE_KEY = "synthetic-source-bucket", "sources/" + "a" * 64 + ".zip"
DIGEST = f"{A1}.dkr.ecr.eu-west-1.amazonaws.com/synthetic@sha256:" + "b" * 64
KMS = f"arn:aws:kms:eu-west-1:{A2}:key/aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa"
APPROVER = f"arn:aws:iam::{A2}:user/SyntheticReviewer"


def stack(arn, values):
    return {"StackId": arn, "StackStatus": "UPDATE_COMPLETE", "Outputs": [
        {"OutputKey": key, "OutputValue": value} for key, value in values.items()]}


def fixture():
    # Fixture23/16 are synthetic; they never predict a future publication.
    publication = {
        "pipelineName": "synthetic-pipeline", "pipelineExecutionId": EXECUTION,
        "aliasArn": ALIAS, "baselineVersion": "7", "baselineRuntimeVersion": "14",
        "candidateVersion": "23", "runtimeVersion": "16", "runtimeArn": RUNTIME,
        "sourceRevision": SOURCE, "containerDigestUri": DIGEST,
        "sourceArtifactRevisions": [{"name": "Source", "revisionId": SOURCE_VERSION}],
        "sourcePublication": {"bucket": SOURCE_BUCKET, "key": SOURCE_KEY,
            "versionId": SOURCE_VERSION, "zipSha256": "a" * 64, "artifactName": "Source",
            "normalAssemblySha256": "c" * 64},
        "baselineAlias": {"AliasArn": ALIAS, "FunctionVersion": "7", "Name": "live",
            "RevisionId": "synthetic-reviewed-baseline", "RoutingConfig": {}},
        "assetQualificationReviews": [],
        "routerTemplate": {"Resources": {"LiveAlias": {"Type": "AWS::Lambda::Alias",
            "Properties": {"Name": "live", "FunctionVersion": "2"}}}},
        "runtimeTemplate": {"Resources": {"Runtime": {"Type": "AWS::BedrockAgentCore::Runtime"}}},
    }
    for reviewer in ("Root", "SyntheticDistinctPeer"):
        publication["assetQualificationReviews"].append({"status": "PASS",
            "reviewKind": "ACTUAL_NATIVE_ASSET_QUALIFICATION", "reviewer": reviewer,
            "sourceVersionId": SOURCE_VERSION, "sourceZipSha256": "a" * 64,
            "normalAssemblySha256": "c" * 64, "containerDigestUri": DIGEST,
            "completeNativeScans": True, "highFindings": 0, "criticalFindings": 0,
            "nativeEvidenceBundleSha256": "d" * 64})
    publication["routerStack"] = stack(ROUTER_STACK, {
        "AliasArn": ALIAS, "CandidateLambdaVersion": "23", "RuntimeArn": RUNTIME,
        "RuntimeVersion": "16", "SourceRevision": SOURCE, "ContainerDigestUri": DIGEST,
        "EndpointName": "pinned_v16"})
    publication["runtimeStack"] = stack(RUNTIME_STACK, {
        "RuntimeArn": RUNTIME, "RuntimeVersion": "16", "ContainerDigestUri": DIGEST})
    receipt = {"schema": "runtime-canary-reviewed-publication-v1", "publication": publication}
    for key, name in (("rootReview", "Root"), ("peerReview", "SyntheticDistinctPeer")):
        receipt[key] = {"status": "PASS", "reviewKind": "ACTUAL_RUNTIME_ROUTER_PUBLICATION",
            "reviewer": name, "publicationSha256": p.digest(publication),
            "aliasResourceUnchanged": True, "endpoint14AndExistingInvokeGrantsPreserved": True,
            "fullNativePlanAndTemplatesReviewed": True}
    return receipt


class FakePipeline:
    def __init__(self, pointer, publication):
        self.rows = [{"pipelineExecutionId": EXECUTION, "actionExecutionId": "approval-attempt",
            "stageName": "Prod", "actionName": "ProdGatewayApproval", "status": "Succeeded",
            "updatedBy": APPROVER, "input": {"actionTypeId": {
                "category": "Approval", "owner": "AWS", "provider": "Manual", "version": "1"}},
            "output": {"executionResult": {"externalExecutionSummary": json.dumps(pointer)}}}]
        self.revisions = copy.deepcopy(publication["sourceArtifactRevisions"])
        self.pages = None
        self.calls = []
        self.metadata = META
    def list_action_executions(self, **kwargs):
        assert kwargs["filter"]["pipelineExecutionId"] == EXECUTION
        self.calls.append(kwargs)
        if self.pages is not None:
            return {"ResponseMetadata": self.metadata, **self.pages[len(self.calls) - 1]}
        return {"ResponseMetadata": self.metadata, "actionExecutionDetails": self.rows}
    def get_pipeline_execution(self, **kwargs):
        assert kwargs["pipelineExecutionId"] == EXECUTION
        return {"ResponseMetadata": self.metadata, "pipelineExecution": {
            "pipelineExecutionId": EXECUTION, "status": "InProgress", "artifactRevisions": self.revisions}}


class FakeS3:
    def __init__(self, raw):
        self.raw, self.last_stream, self.overrides = raw, None, {}
    def get_object(self, **kwargs):
        assert kwargs == {"Bucket": "synthetic-artifact-bucket",
            "Key": "canary-publications/" + EXECUTION + ".json",
            "VersionId": "synthetic-object-version", "ExpectedBucketOwner": A2}
        self.last_stream = io.BytesIO(self.raw)
        return {"ResponseMetadata": META, "Body": self.last_stream, "ContentLength": len(self.raw),
                "VersionId": "synthetic-object-version", "ServerSideEncryption": "aws:kms",
                "SSEKMSKeyId": KMS, **self.overrides}


class FakeRuntime:
    def __init__(self):
        self.response = {"ResponseMetadata": META, "agentRuntimeArn": RUNTIME,
            "agentRuntimeId": RUNTIME.rsplit("/", 1)[1], "agentRuntimeVersion": "16", "status": "READY",
            "agentRuntimeArtifact": {"containerConfiguration": {"containerUri": DIGEST}}}
        self.calls = []
    def get_agent_runtime(self, **kwargs):
        self.calls.append(kwargs)
        assert kwargs == {"agentRuntimeId": RUNTIME.rsplit("/", 1)[1], "agentRuntimeVersion": "16"}
        return self.response


class PublicationTests(unittest.TestCase):
    def setUp(self):
        self.receipt = fixture()
        raw = p.canonical(self.receipt)
        self.pointer = {"v": 1, "b": "synthetic-artifact-bucket",
            "k": "canary-publications/" + EXECUTION + ".json",
            "i": "synthetic-object-version", "h": hashlib.sha256(raw).hexdigest()}
        self.pipeline = FakePipeline(self.pointer, self.receipt["publication"])
        self.s3, self.runtime = FakeS3(raw), FakeRuntime()
    def load(self, **kwargs):
        return p.load_publication(self.pipeline, self.s3, self.runtime,
            pipeline_name="synthetic-pipeline", execution_id=EXECUTION, approver_arn=APPROVER,
            bucket="synthetic-artifact-bucket", prefix="canary-publications/",
            bucket_owner=A2, kms_key_arn=KMS, alias_arn=ALIAS, baseline="7",
            baseline_runtime="14", source_revision=SOURCE, source_version_id=SOURCE_VERSION,
            source_bucket=SOURCE_BUCKET, source_key=SOURCE_KEY,
            router_stack_arn=ROUTER_STACK, runtime_stack_arn=RUNTIME_STACK,
            minimum_runtime_exclusive="15", **kwargs)
    def replace_body(self, *, resign_reviews=False):
        if resign_reviews:
            for key in ("rootReview", "peerReview"):
                self.receipt[key]["publicationSha256"] = p.digest(self.receipt["publication"])
        self.s3.raw = p.canonical(self.receipt)
        self.pointer["h"] = hashlib.sha256(self.s3.raw).hexdigest()
        self.pipeline.rows[0]["output"]["executionResult"]["externalExecutionSummary"] = json.dumps(self.pointer)
    def test_complete_handoff_closes_stream_and_pins_runtime_version(self):
        publication, binding = self.load()
        self.assertEqual(publication["candidateVersion"], "23")
        self.assertTrue(self.s3.last_stream.closed)
        self.assertLessEqual(len(json.dumps(self.pointer)), 512)
        self.load(expected_pointer=binding["approvedReceipt"],
                  expected_binding_sha256=binding["publicationBindingSha256"])
        self.assertEqual(len(self.runtime.calls), 2)
    def test_complete_two_page_history_is_admitted(self):
        self.pipeline.pages = [{"actionExecutionDetails": [], "nextToken": "second"},
                               {"actionExecutionDetails": self.pipeline.rows}]
        self.load()
        self.assertEqual(self.pipeline.calls[1]["nextToken"], "second")
    def test_optional_native_datetime_joins_aware_receipt_json_without_dropping_fields(self):
        self.pipeline.revisions[0]["created"] = datetime(2026, 12, 1, 12, 30, tzinfo=timezone.utc)
        self.receipt["publication"]["sourceArtifactRevisions"][0]["created"] = "2026-12-01T12:30:00Z"
        self.replace_body(resign_reviews=True)
        self.load()
        self.pipeline.revisions[0]["created"] = datetime(2026, 12, 1, 12, 31, tzinfo=timezone.utc)
        with self.assertRaises(p.PublicationError): self.load()
    def test_other_execution_or_changed_approver_rejected(self):
        for field, value in (("pipelineExecutionId", "other"), ("updatedBy", "unreviewed")):
            with self.subTest(field=field):
                self.setUp(); self.pipeline.rows[0][field] = value
                with self.assertRaises(p.PublicationError): self.load()
                self.assertEqual(self.runtime.calls, [])
    def test_retried_approval_and_duplicate_action_id_rejected(self):
        for action_id in ("retry", "approval-attempt"):
            with self.subTest(action_id=action_id):
                self.setUp()
                self.pipeline.rows.append({**self.pipeline.rows[0], "actionExecutionId": action_id})
                with self.assertRaises(p.PublicationError): self.load()
    def test_page_overflow_or_repeated_token_rejected(self):
        for token in ("second", "third"):
            with self.subTest(token=token):
                self.setUp()
                self.pipeline.pages = [{"actionExecutionDetails": self.pipeline.rows, "nextToken": "second"},
                                       {"actionExecutionDetails": [], "nextToken": token}]
                with self.assertRaises(p.PublicationError): self.load()
                self.assertEqual(len(self.pipeline.calls), 2)
    def test_malformed_summary_or_duplicate_json_keys_rejected(self):
        for summary in ('{"v":1,"v":1}', '{bad', '[]', 'NaN', 'x' * 513):
            with self.subTest(summary=summary[:20]):
                self.setUp()
                self.pipeline.rows[0]["output"]["executionResult"]["externalExecutionSummary"] = summary
                with self.assertRaises((p.PublicationError, ValueError)): self.load()
    def test_wrong_pointer_scope_rejected(self):
        for key, value in (("b", "other-bucket"), ("k", "another-execution.json"), ("i", "null"), ("h", "invalid")):
            with self.subTest(key=key):
                self.setUp(); self.pointer[key] = value
                self.pipeline.rows[0]["output"]["executionResult"]["externalExecutionSummary"] = json.dumps(self.pointer)
                with self.assertRaises(p.PublicationError): self.load()
    def test_receipt_metadata_and_length_require_exact_version_kms_and_bounded_body(self):
        for override in ({"VersionId": "other"}, {"ServerSideEncryption": "AES256"},
                         {"SSEKMSKeyId": "other"}, {"ContentLength": 512 * 1024 + 1},
                         {"ContentLength": 1}, {"ResponseMetadata": {"HTTPStatusCode": 200, "RetryAttempts": 1}}):
            with self.subTest(override=override):
                self.setUp(); self.s3.overrides = override
                with self.assertRaises(p.PublicationError): self.load()
                # Body is closed even if admission fails before parsing it.
                self.assertTrue(self.s3.last_stream.closed)
    def test_changed_body_digest_rejected(self):
        self.s3.raw += b" "
        with self.assertRaises(p.PublicationError): self.load()
        self.assertTrue(self.s3.last_stream.closed)
    def test_substituted_source_version_zip_hash_or_native_artifact_rejected(self):
        for change in ("source-version", "zip-sha", "artifact-revision"):
            with self.subTest(change=change):
                self.setUp()
                if change == "source-version": self.receipt["publication"]["sourcePublication"]["versionId"] = "other"
                elif change == "zip-sha": self.receipt["publication"]["sourcePublication"]["zipSha256"] = "f" * 64
                else: self.pipeline.revisions[0]["revisionId"] = "other"
                self.replace_body(resign_reviews=True)
                with self.assertRaises(p.PublicationError): self.load()
    def test_changed_template_is_not_covered_by_original_reviews(self):
        self.receipt["publication"]["routerTemplate"]["Resources"]["LiveAlias"]["Properties"]["FunctionVersion"] = "7"
        self.replace_body()
        with self.assertRaises(p.PublicationError): self.load()
    def test_missing_or_nonzero_native_scan_evidence_rejected(self):
        for key, value in (("completeNativeScans", False), ("highFindings", 1), ("sourceVersionId", "other")):
            with self.subTest(key=key):
                self.setUp(); self.receipt["publication"]["assetQualificationReviews"][1][key] = value
                self.replace_body(resign_reviews=True)
                with self.assertRaises(p.PublicationError): self.load()
    def test_stale_or_same_runtime_and_same_router_rejected(self):
        for field, value in (("runtimeVersion", "15"), ("runtimeVersion", "14"), ("candidateVersion", "7")):
            with self.subTest(field=field, value=value):
                self.setUp(); self.receipt["publication"][field] = value
                self.replace_body(resign_reviews=True)
                with self.assertRaises(p.PublicationError): self.load()
                self.assertEqual(self.runtime.calls, [])
    def test_router_output_source_or_digest_mismatch_rejected(self):
        for key in ("SourceRevision", "ContainerDigestUri"):
            with self.subTest(key=key):
                self.setUp()
                for output in self.receipt["publication"]["routerStack"]["Outputs"]:
                    if output["OutputKey"] == key: output["OutputValue"] = "changed"
                self.replace_body(resign_reviews=True)
                with self.assertRaises(p.PublicationError): self.load()
    def test_native_runtime_artifact_or_version_mismatch_rejected(self):
        for field in ("digest", "version"):
            with self.subTest(field=field):
                self.setUp()
                if field == "digest": self.runtime.response["agentRuntimeArtifact"]["containerConfiguration"]["containerUri"] = "changed"
                else: self.runtime.response["agentRuntimeVersion"] = "17"
                with self.assertRaises(p.PublicationError): self.load()
    def test_soak_keeps_approved_candidate_without_mutable_stack_lookup(self):
        _, binding = self.load()
        publication, _ = self.load(expected_pointer=binding["approvedReceipt"],
            expected_binding_sha256=binding["publicationBindingSha256"])
        self.assertEqual(publication["candidateVersion"], "23")
        self.assertFalse(hasattr(self.runtime, "describe_stacks"))
    def test_soak_rejects_changed_pointer_or_binding(self):
        for field in ("pointer", "binding"):
            with self.subTest(field=field):
                self.setUp(); _, binding = self.load()
                with self.assertRaises(p.PublicationError):
                    self.load(expected_pointer="changed" if field == "pointer" else binding["approvedReceipt"],
                        expected_binding_sha256="0" * 64 if field == "binding" else binding["publicationBindingSha256"])
    def test_soak_rejects_even_reviewed_changed_candidate_receipt(self):
        _, binding = self.load()
        self.receipt["publication"]["candidateVersion"] = "24"
        for output in self.receipt["publication"]["routerStack"]["Outputs"]:
            if output["OutputKey"] == "CandidateLambdaVersion": output["OutputValue"] = "24"
        self.replace_body(resign_reviews=True)
        with self.assertRaises(p.PublicationError):
            self.load(expected_pointer=binding["approvedReceipt"],
                expected_binding_sha256=binding["publicationBindingSha256"])


if __name__ == "__main__":
    unittest.main()
