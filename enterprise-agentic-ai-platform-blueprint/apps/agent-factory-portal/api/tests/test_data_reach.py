# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0
"""Data access: what a role's identity policies allow it to reach, beside what the registration declares.

The pure rules first (``portal_api/data_reach.py``), then the reads behind
them (``portal_api/aws/datastores.py``) against a fake that answers as IAM,
Amazon S3, Amazon Bedrock and Amazon Bedrock AgentCore do. Every request the
reads make is checked against the pinned SDK's model of its operation.
"""

from __future__ import annotations

import json
import re
import urllib.parse
from typing import Any

import pytest
from botocore.exceptions import ClientError

from portal_api import data_reach as d
from portal_api.aws import datastores
from portal_api.data_reach import Declared, GuardrailRead, MemoryRead, Observation, TagRead
from tests.conftest import CELL_ACCOUNT, OTHER_ACCOUNT, REGION
from tests.fakes import FakeCellServices, client_error
from tests.test_posture import accepted_by_the_sdk, model_of

BUCKET = "arn:aws:s3:::travel-documents"
KB = f"arn:aws:bedrock:{REGION}:{CELL_ACCOUNT}:knowledge-base/KB12345678"
MEMORY_ID = "travel_memory-AbCdEfGhIj"
MEMORY = f"arn:aws:bedrock-agentcore:{REGION}:{CELL_ACCOUNT}:memory/{MEMORY_ID}"
GUARDRAIL = f"arn:aws:bedrock:{REGION}:{CELL_ACCOUNT}:guardrail/gr1a2b3c4d"
TABLE = f"arn:aws:dynamodb:{REGION}:{CELL_ACCOUNT}:table/bookings"
SECRET = f"arn:aws:secretsmanager:{REGION}:{CELL_ACCOUNT}:secret:partner-api-key"
# How a role that is made before its Memory names it: the id ends in ten characters the service adds.
FAMILY = f"arn:aws:bedrock-agentcore:{REGION}:{CELL_ACCOUNT}:memory/travel_memory-*"
EVENTS = ["bedrock-agentcore:CreateEvent", "bedrock-agentcore:GetEvent"]


def allow(action: Any, resource: Any, **more: Any) -> dict[str, Any]:
    return {"Effect": "Allow", "Action": action, "Resource": resource, **more}


def policy(*statements: dict[str, Any]) -> dict[str, Any]:
    return {"Version": "2012-10-17", "Statement": list(statements)}


def reach(*statements: dict[str, Any], **more: Any) -> d.Reach:
    return d.reach([policy(*statements)], CELL_ACCOUNT, REGION, **more)


def kinds(found: d.Reach) -> list[tuple[str, str, str]]:
    return [(store.kind, store.resource, store.access) for store in found.stores]


# --- reading the policies -----------------------------------------------------------------------------


def test_a_store_named_by_its_arn_is_listed_with_what_the_actions_can_do():
    found = reach(
        allow(["s3:GetObject", "s3:ListBucket"], [BUCKET, f"{BUCKET}/*"]),
        allow("bedrock:Retrieve", KB),
        allow(["bedrock-agentcore:CreateEvent", "bedrock-agentcore:ListEvents"], MEMORY),
        allow("dynamodb:PutItem", [TABLE, f"{TABLE}/index/*"]),
        allow("secretsmanager:GetSecretValue", f"{SECRET}-??????"),
    )
    assert kinds(found) == [
        ("s3_bucket", BUCKET, "read"),
        ("knowledge_base", KB, "read"),
        ("memory", MEMORY, "read_write"),
        ("dynamodb_table", TABLE, "write"),
        ("secret", SECRET, "read"),
    ]
    assert [store.name for store in found.stores] == ["travel-documents", "KB12345678", MEMORY_ID, "bookings"] + [
        "partner-api-key"
    ]
    assert (found.unbounded, found.patterns, found.guardrails) == ((), 0, ())
    # A bucket's ARN names no account; every other store's does.
    assert [(store.account_id, store.region) for store in found.stores[:2]] == [(None, None), (CELL_ACCOUNT, REGION)]


def test_a_bucket_is_one_store_however_many_keys_and_statements_name_it():
    found = reach(
        allow("s3:GetObject", f"{BUCKET}/reports/*"),
        allow("s3:PutObject", f"{BUCKET}/uploads/*"),
        allow("s3:ListBucket", BUCKET),
    )
    assert kinds(found) == [("s3_bucket", BUCKET, "read_write")]


@pytest.mark.parametrize(
    ("action", "access"),
    [
        ("s3:GetObject", "read"),
        ("s3:Get*", "read"),
        ("S3:GETOBJECT", "read"),  # an action name has no case in IAM
        ("s3:List*", "read"),
        ("s3:PutObject", "write"),
        ("s3:Delete*", "write"),
        ("s3:*Object", "read_write"),
        ("s3:*", "read_write"),
        ("*", "read_write"),
        ("s3:?etObject", "read"),
    ],
)
def test_what_an_action_pattern_can_do_to_a_bucket(action, access):
    assert kinds(reach(allow(action, BUCKET))) == [("s3_bucket", BUCKET, access)]


@pytest.mark.parametrize(
    "action",
    [
        "s3:GetBucketLocation",  # about the bucket, not its data
        "s3:GetEncryptionConfiguration",
        "ec2:DescribeInstances",
        "bedrock:InvokeModel",
        "s3-object-lambda:GetObject",  # another service whose name begins the same way
        "s3:GetObjectX",
    ],
)
def test_an_action_that_reads_no_data_of_a_bucket_lists_nothing(action):
    found = reach(allow(action, [BUCKET, f"{BUCKET}/*", "*"]))
    assert (found.stores, found.unbounded) == ((), ())


def test_an_action_that_takes_no_resource_says_nothing_about_which_knowledge_bases_are_reached():
    """``bedrock:RetrieveAndGenerate`` can only be allowed on "*". ``bedrock:Retrieve`` names the knowledge base."""
    as_documented = reach(allow("bedrock:RetrieveAndGenerate", "*"), allow("bedrock:Retrieve", KB))
    assert as_documented.unbounded == () and kinds(as_documented) == [("knowledge_base", KB, "read")]
    assert reach(allow("bedrock:RetrieveAndGenerate", "*")) == d.Reach()
    assert reach(allow(["bedrock:RetrieveAndGenerate", "bedrock:GetDocumentContent"], "*")) == d.Reach()
    observation = Observation(reach=as_documented, policies_read=1, tags={KB: TagRead(True, "internal")})
    assessment = d.assess(REGISTERED, observation)
    assert (codes(assessment), assessment.unbounded, assessment.comparison) == ([], (), d.COMPLETE)
    # Twins: an action that does take a knowledge base, allowed on every resource, is every knowledge base.
    for action in ("bedrock:Retrieve", "bedrock:Retrieve*", "bedrock:*", "*"):
        assert "knowledge_base" in reach(allow(action, "*")).unbounded, action
    every = d.assess(REGISTERED, observed(allow("bedrock:Retrieve", "*")))
    assert codes(every) == ["DATA_REACH_UNBOUNDED"]


def test_a_statement_that_is_not_an_allow_is_not_read():
    found = reach(
        {"Effect": "Deny", "Action": "s3:*", "Resource": "*"},
        {"Effect": "Deny", "Action": "s3:GetObject", "Resource": f"{BUCKET}/*"},
        {"Action": "s3:GetObject", "Resource": f"{BUCKET}/*"},  # no effect at all
        "not a statement",  # type: ignore[arg-type]
    )
    assert found == d.Reach()
    # Twin: the same statement as an Allow is read.
    assert kinds(reach(allow("s3:GetObject", f"{BUCKET}/*"))) == [("s3_bucket", BUCKET, "read")]
    # A document whose Statement is one object, not a list, is read too.
    single = d.reach([{"Statement": allow("s3:GetObject", BUCKET)}], CELL_ACCOUNT, REGION)
    assert kinds(single) == [("s3_bucket", BUCKET, "read")]
    assert d.reach([None, "x", {}, {"Statement": None}], CELL_ACCOUNT, REGION) == d.Reach()


@pytest.mark.parametrize(
    ("statement", "unbounded"),
    [
        (allow("s3:GetObject", "*"), ("s3_bucket",)),
        (allow("s3:GetObject", "arn:aws:s3:::*"), ("s3_bucket",)),
        (allow("s3:GetObject", "arn:aws:s3:::*/*"), ("s3_bucket",)),
        (allow("s3:PutObject", "*"), ("s3_bucket",)),  # every bucket can be written to
        (allow("bedrock:Retrieve", f"arn:aws:bedrock:{REGION}:{CELL_ACCOUNT}:knowledge-base/*"), ("knowledge_base",)),
        (allow("bedrock:*", "arn:aws:bedrock:*:*:*"), ("knowledge_base",)),
        (allow("bedrock-agentcore:ListEvents", "arn:*:bedrock-agentcore:*:*:memory/*"), ("memory",)),
        (allow("*", "*"), d.KINDS),
        # A table and a secret are never compared, and every one of them is still said to be allowed.
        (allow("dynamodb:GetItem", "*"), ("dynamodb_table",)),
        (allow("dynamodb:*", f"arn:aws:dynamodb:{REGION}:{CELL_ACCOUNT}:table/*"), ("dynamodb_table",)),
        (allow("secretsmanager:GetSecretValue", "*"), ("secret",)),
        # NotAction: every action but those named. NotResource: every resource but those named.
        ({"Effect": "Allow", "NotAction": "iam:*", "Resource": "*"}, d.KINDS),
        ({"Effect": "Allow", "Action": "s3:GetObject", "NotResource": f"{BUCKET}/*"}, ("s3_bucket",)),
    ],
)
def test_every_store_of_a_kind_is_unbounded(statement, unbounded):
    found = reach(statement)
    assert found.unbounded == unbounded and found.stores == () and found.patterns == 0


@pytest.mark.parametrize(
    ("action", "resource"),
    [
        ("s3:GetObject", "arn:aws:s3:::portal-*"),
        ("s3:GetObject", "arn:aws:s3:::portal-*/*"),
        ("s3:GetObject", "arn:aws:s3:::p*"),
        ("s3:GetObject", "arn:aws:s3:::a*"),
        ("s3:GetObject", "arn:aws:s3:::*9"),
        ("s3:GetObject", "arn:aws:s3:::*-logs/*"),
        ("s3:GetObject", "arn:aws:s3:::????*"),  # no bucket whose name has three characters
        ("bedrock-agentcore:ListEvents", f"arn:aws:bedrock-agentcore:{REGION}:{CELL_ACCOUNT}:memory/portal*"),
        ("bedrock-agentcore:ListEvents", f"arn:aws:bedrock-agentcore:{REGION}:{CELL_ACCOUNT}:memory/a*"),
        ("bedrock:Retrieve", f"arn:aws:bedrock:{REGION}:{CELL_ACCOUNT}:knowledge-base/PORTAL*"),
        ("dynamodb:GetItem", f"arn:aws:dynamodb:{REGION}:{CELL_ACCOUNT}:table/portal*"),
        ("secretsmanager:GetSecretValue", f"arn:aws:secretsmanager:{REGION}:{CELL_ACCOUNT}:secret:portal/*"),
    ],
)
def test_a_name_family_is_a_pattern_whatever_names_it_happens_to_cover(action, resource):
    """Once "every store" was decided from two fixed names, and a family that covered both read as every store."""
    found = reach(allow(action, resource))
    assert (found.stores, found.unbounded, found.patterns) == ((), (), 1)
    assessment = d.assess(REGISTERED, Observation(reach=found, policies_read=1))
    assert "DATA_REACH_UNBOUNDED" not in codes(assessment) and assessment.comparison == d.PARTIAL


@pytest.mark.parametrize(
    ("action", "resource", "kind"),
    [
        ("s3:GetObject", "arn:aws:s3:::*/reports/*", "s3_bucket"),  # every bucket, whatever keys are named
        ("s3:GetObject", "arn:aws:s3:::*/probe/*", "s3_bucket"),
        ("s3:GetObject", "arn:aws:s3:::???*", "s3_bucket"),  # a bucket's name has three characters or more
        ("s3:GetObject", "arn:aws:s3:*", "s3_bucket"),
        ("dynamodb:Query", f"arn:aws:dynamodb:{REGION}:{CELL_ACCOUNT}:table/*/index/*", "dynamodb_table"),
        ("secretsmanager:GetSecretValue", f"arn:aws:secretsmanager:{REGION}:{CELL_ACCOUNT}:secret:*-??????", "secret"),
        ("bedrock-agentcore:GetEvent", f"arn:aws:bedrock-agentcore:{REGION}:{CELL_ACCOUNT}:memory/*-*", "memory"),
        ("bedrock:Retrieve", f"arn:aws:bedrock:{REGION}:{CELL_ACCOUNT}:knowledge-base/??????????", "knowledge_base"),
    ],
)
def test_every_store_is_decided_from_the_part_that_names_the_store_and_from_nothing_behind_it(action, resource, kind):
    found = reach(allow(action, resource))
    assert (found.stores, found.unbounded, found.patterns) == ((), (kind,), 0)


def test_the_two_names_every_is_decided_with_share_nothing_a_family_could_cover():
    for kind, (one, two) in d._PROBE_NAMES.items():
        shared = set(one.lower()) & set(two.lower())
        assert shared <= {"-"}, kind  # the hyphen every Memory id and every secret's ARN has
        first, second = d._probes(kind, "aws", REGION, CELL_ACCOUNT)
        assert first.endswith(one) and second.endswith(two) and first != second
    assert not set(d._GUARDRAIL_PROBE_NAMES[0]) & set(d._GUARDRAIL_PROBE_NAMES[1])
    # A bucket's name is 3 to 63 characters, a table's 3 to 255, a knowledge base's id is 10.
    assert [len(name) for name in d._PROBE_NAMES[d.S3_BUCKET]] == [3, 63]
    assert [len(name) for name in d._PROBE_NAMES[d.DYNAMODB_TABLE]] == [3, 255]
    assert [len(name) for name in d._PROBE_NAMES[d.KNOWLEDGE_BASE]] == [10, 10]


def test_an_s3_access_point_is_counted_and_what_is_behind_it_is_said_not_to_be_listed():
    point = f"arn:aws:s3:{REGION}:{CELL_ACCOUNT}:accesspoint/travel-point"
    found = reach(allow("s3:GetObject", [f"{point}/object/*", point]), allow("s3:GetObject", BUCKET))
    assert (found.access_points, found.patterns, kinds(found)) == (2, 0, [("s3_bucket", BUCKET, "read")])
    observation = Observation(reach=found, policies_read=1, tags={BUCKET: TagRead(True, "internal")})
    assessment = d.assess(REGISTERED, observation)
    assert (codes(assessment), assessment.comparison) == ([], d.PARTIAL)
    assert assessment.limits[-1] == (
        "2 resources name an S3 access point. The bucket behind an access point is not listed or compared."
    )
    # Twins: an access point under an action that reads no object, and the bucket alone.
    assert reach(allow("s3:GetAccessPoint", point)) == d.Reach()
    alone = d.assess(REGISTERED, observed(allow("s3:GetObject", BUCKET), tags={BUCKET: TagRead(True, "internal")}))
    assert (alone.limits, alone.comparison) == (d.ALWAYS_LIMITS, d.COMPLETE)


@pytest.mark.parametrize(
    "action", ["aoss:APIAccessAll", "rds-data:ExecuteStatement", "s3vectors:QueryVectors", "kendra:Retrieve"]
)
def test_a_store_of_a_kind_that_is_not_recognised_is_not_listed_and_every_answer_says_which_kinds_are(action):
    assessment = d.assess(REGISTERED, observed(allow(action, "*")))
    assert (assessment.stores, assessment.unbounded, assessment.counts, codes(assessment)) == ((), (), {}, [])
    recognised = d.ALWAYS_LIMITS[3]
    assert recognised in assessment.limits and "any other kind of store is not listed" in recognised
    for word in ("S3 buckets", "knowledge bases", "AgentCore Memory resources", "DynamoDB tables", "secrets"):
        assert word in recognised
    assert recognised.startswith("Five kinds") and len(d.KINDS) == 5


def test_not_action_on_one_bucket_is_that_bucket_and_not_every_bucket():
    found = reach({"Effect": "Allow", "NotAction": "s3:DeleteBucket", "Resource": [BUCKET, f"{BUCKET}/*"]})
    assert (kinds(found), found.unbounded) == ([("s3_bucket", BUCKET, "read_write")], ())


@pytest.mark.parametrize(
    "resource",
    [
        "arn:aws:s3:::team-*",
        "arn:aws:s3:::team-*/*",
        "arn:aws:s3:::travel-document?",
        "arn:aws:bedrock:us-east-1:*:knowledge-base/*",  # every knowledge base of another Region
        f"arn:aws:bedrock:{REGION}:{CELL_ACCOUNT}:knowledge-base/KB*",
    ],
)
def test_stores_named_by_a_pattern_are_counted_and_neither_listed_nor_unbounded(resource):
    found = reach(allow(["s3:GetObject", "bedrock:Retrieve"], resource))
    assert (found.stores, found.unbounded, found.patterns) == ((), (), 1)


def test_a_condition_marks_a_store_conditional_unless_another_statement_grants_it_without_one():
    condition = {"StringEquals": {"aws:ResourceTag/team": "travel"}}
    only = reach(allow("s3:GetObject", f"{BUCKET}/*", Condition=condition))
    assert [store.conditional for store in only.stores] == [True]
    both = reach(allow("s3:GetObject", f"{BUCKET}/*", Condition=condition), allow("s3:ListBucket", BUCKET))
    assert [store.conditional for store in both.stores] == [False]
    assert [store.conditional for store in reach(allow("s3:GetObject", BUCKET)).stores] == [False]
    # Every bucket under a condition is still unbounded: the condition is not evaluated, and that is said.
    every = reach(allow("s3:GetObject", "*", Condition=condition))
    assert (every.unbounded, every.unbounded_conditional) == (("s3_bucket",), frozenset({"s3_bucket"}))
    mixed = reach(allow("s3:GetObject", "*", Condition=condition), allow("s3:GetObject", "arn:aws:s3:::*"))
    assert mixed.unbounded_conditional == frozenset()


def test_the_guardrails_a_role_may_apply():
    named = reach(allow("bedrock:ApplyGuardrail", GUARDRAIL), allow("bedrock:InvokeModel", "*"))
    assert (named.guardrails, named.guardrails_unbounded) == ((GUARDRAIL,), False)
    for resource in ("*", f"arn:aws:bedrock:{REGION}:{CELL_ACCOUNT}:guardrail/*", "arn:aws:bedrock:*:*:guardrail/gr*"):
        found = reach(allow("bedrock:ApplyGuardrail", resource))
        assert (found.guardrails, found.guardrails_unbounded) == ((), True), resource
    # Twins: a guardrail ARN under an action that applies none, and no statement about guardrails.
    assert reach(allow("bedrock:GetGuardrail", GUARDRAIL)).guardrails == ()
    assert reach(allow("s3:GetObject", BUCKET)) == reach(allow("s3:GetObject", BUCKET), allow("x:y", GUARDRAIL))


def test_a_pattern_is_read_as_iam_reads_it():
    assert d.matches("s3:Get*", "s3:GetObject") and d.matches("S3:GETOBJECT", "s3:getobject")
    assert d.matches("*", "anything:At-All") and d.matches("s3:?etObject", "s3:GetObject")
    assert not d.matches("s3:Get", "s3:GetObject") and not d.matches("s3:GetObject", "s3:GetObjectAcl")
    # Nothing but * and ? is special: a bracket or a dot in a pattern is itself.
    assert not d.matches("s3:[GP]etObject", "s3:GetObject") and d.matches("a.b", "a.b") and not d.matches("a.b", "axb")


def test_the_classification_and_the_memory_a_registration_names():
    assert [d.classification(v) for v in ("Restricted", " internal ", "PUBLIC", "confidential")] == [
        "restricted",
        "internal",
        "public",
        "confidential",
    ]
    assert [d.classification(v) for v in ("secret", "", None, 3, "top-secret")] == [None] * 5
    assert d.memory_id_of(MEMORY) == MEMORY_ID and d.memory_id_of(f"  {MEMORY_ID} ") == MEMORY_ID
    assert d.memory_id_of("mem-0001") == "mem-0001" and d.memory_id_of("") is None and d.memory_id_of(None) is None


# --- the comparison -----------------------------------------------------------------------------------

REGISTERED = Declared(registered=True, data_classification="internal", memory_id=None)
SENSITIVE = Declared(registered=True, data_classification="restricted", memory_id=None)


def observed(*statements: dict[str, Any], **read: Any) -> Observation:
    return Observation(reach=reach(*statements), policies_read=1, **read)


def codes(assessment: d.Assessment) -> list[str]:
    return [finding.code for finding in assessment.findings]


def test_nothing_to_report_still_says_what_was_not_evaluated():
    assessment = d.assess(REGISTERED, observed(allow("bedrock:InvokeModel", "*")))
    assert assessment.findings == () and assessment.stores == () and assessment.counts == {}
    assert assessment.limits == d.ALWAYS_LIMITS and len(d.ALWAYS_LIMITS) == 4
    assert assessment.guardrail == d.GuardrailView(state="none", count=0)
    assert assessment.comparison == d.COMPLETE
    for sentence in d.ALWAYS_LIMITS:
        assert sentence.endswith(".") and "\u2014" not in sentence  # no dash of that kind in a sentence


def test_reach_that_is_not_bounded_is_a_finding_for_any_agent():
    for declared in (REGISTERED, Declared(registered=False)):
        assessment = d.assess(declared, observed(allow("s3:GetObject", "*"), allow("bedrock:Retrieve", "*")))
        assert codes(assessment) == ["DATA_REACH_UNBOUNDED"]
        (finding,) = assessment.findings
        assert finding.severity == "high"
        assert finding.detail == (
            "The role's policies allow access to every S3 bucket and every knowledge base, so what the agent "
            "can reach is not bounded by its registration."
        )
        assert assessment.unbounded == ("s3_bucket", "knowledge_base")
    # Twin: the same actions on named stores raise nothing of the kind.
    named = d.assess(REGISTERED, observed(allow("s3:GetObject", BUCKET), allow("bedrock:Retrieve", KB)))
    assert "DATA_REACH_UNBOUNDED" not in codes(named)
    # Every table and every secret: said, with what is never compared, and no finding. The finding
    # names the kinds whose classification is compared, and those alone.
    others = d.assess(REGISTERED, observed(allow(["dynamodb:Query", "secretsmanager:GetSecretValue"], "*")))
    assert (others.unbounded, codes(others)) == (("dynamodb_table", "secret"), [])
    assert others.limits == (*d.ALWAYS_LIMITS, d.NEVER_COMPARED)
    everything = d.assess(REGISTERED, observed(allow("*", "*")))
    assert everything.unbounded == d.KINDS
    assert everything.findings[0].detail.startswith(
        "The role's policies allow access to every S3 bucket and every knowledge base and every AgentCore "
        "Memory resource, so"
    )
    assert "DynamoDB" not in everything.findings[0].detail and d.NEVER_COMPARED in everything.limits
    # Under a condition the finding stands and says that the condition was not evaluated.
    conditional = d.assess(REGISTERED, observed(allow("s3:GetObject", "*", Condition={"Bool": {"x": "true"}})))
    assert conditional.findings[0].detail.endswith("carry conditions, which were not evaluated.")


@pytest.mark.parametrize(
    ("declared", "tag", "expected"),
    [
        ("internal", "restricted", ["DATA_CLASSIFICATION_EXCEEDED"]),
        ("internal", "Confidential", ["DATA_CLASSIFICATION_EXCEEDED"]),
        ("public", "internal", ["DATA_CLASSIFICATION_EXCEEDED"]),
        # Twins: a tag equal to or below the declared classification raises nothing.
        ("internal", "internal", []),
        ("restricted", "confidential", []),
        ("confidential", "public", []),
    ],
)
def test_a_store_classified_above_the_declared_classification(declared, tag, expected):
    observation = observed(allow("s3:GetObject", BUCKET), tags={BUCKET: TagRead(read=True, value=tag)})
    assessment = d.assess(Declared(registered=True, data_classification=declared), observation)
    assert codes(assessment) == expected
    assert assessment.stores[0].classification == tag.lower()
    if expected:
        assert assessment.findings[0].severity == "high"
        assert assessment.findings[0].detail == (
            f"1 store the role can reach carries a classification above the declared one ({declared}). "
            f"The highest is {tag.lower()}."
        )
        assert BUCKET not in assessment.findings[0].detail  # no sentence names a store


def test_a_store_with_no_classification_tag_is_a_low_finding_and_an_unreadable_one_is_a_limit():
    untagged = observed(allow("s3:GetObject", BUCKET), allow("bedrock:Retrieve", KB)).__class__(
        reach=reach(allow("s3:GetObject", BUCKET), allow("bedrock:Retrieve", KB)),
        policies_read=1,
        tags={BUCKET: TagRead(read=True), KB: TagRead(read=True, value="top-secret")},
    )
    assessment = d.assess(REGISTERED, untagged)
    assert codes(assessment) == ["DATA_STORE_UNCLASSIFIED"] and assessment.findings[0].severity == "low"
    assert assessment.findings[0].detail.startswith("2 stores the role can reach carry no classification tag")
    # A value that is none of the four counts as no classification, and that is said.
    assert any("whose value is not one of public, internal, confidential, restricted" in s for s in assessment.limits)
    # Twins: a tag that could not be read, and a store that was not asked about, raise nothing and are limits.
    unread = d.assess(
        REGISTERED,
        observed(
            allow("s3:GetObject", BUCKET), allow("bedrock:Retrieve", KB), tags={BUCKET: TagRead(error="AccessDenied")}
        ),
    )
    assert codes(unread) == []
    assert "The classification tag of 1 store could not be read (AccessDenied)." in unread.limits
    assert any(s.startswith("1 store was not read for a classification tag") for s in unread.limits)
    # And a store that is classified, at or below the declared classification, raises nothing.
    tagged = d.assess(REGISTERED, observed(allow("s3:GetObject", BUCKET), tags={BUCKET: TagRead(True, "internal")}))
    assert codes(tagged) == [] and tagged.limits == d.ALWAYS_LIMITS


def test_the_bucket_of_the_runtimes_own_code_takes_part_in_no_finding():
    observation = observed(allow("s3:GetObject", f"{BUCKET}/*"), tags={BUCKET: TagRead(read=True, value="restricted")})
    as_data = d.assess(Declared(registered=True, data_classification="public"), observation)
    assert codes(as_data) == ["DATA_CLASSIFICATION_EXCEEDED"] and as_data.stores[0].label is None
    as_code = d.assess(Declared(True, "public"), observation, code_bucket="travel-documents")
    assert codes(as_code) == [] and as_code.stores[0].label == "code_artifact"
    assert as_code.counts == {"s3_bucket": 1}  # it is still a bucket the role can reach
    untagged = d.assess(REGISTERED, observed(allow("s3:GetObject", BUCKET), tags={BUCKET: TagRead(read=True)}))
    assert codes(untagged) == ["DATA_STORE_UNCLASSIFIED"]
    assert codes(d.assess(REGISTERED, untagged_observation(), code_bucket="travel-documents")) == []


def untagged_observation() -> Observation:
    return observed(allow("s3:GetObject", BUCKET), tags={BUCKET: TagRead(read=True)})


def test_a_table_and_a_secret_are_listed_and_never_classified():
    assessment = d.assess(
        REGISTERED, observed(allow("dynamodb:GetItem", TABLE), allow("secretsmanager:GetSecretValue", SECRET))
    )
    assert [(s.kind, s.classification, s.declared) for s in assessment.stores] == [
        ("dynamodb_table", None, None),
        ("secret", None, None),
    ]
    # No finding, and the answer says that these kinds are not compared.
    assert codes(assessment) == [] and assessment.limits == (*d.ALWAYS_LIMITS, d.NEVER_COMPARED)
    # Twin: with a bucket alone nothing of the sort is said.
    assert d.NEVER_COMPARED not in d.assess(REGISTERED, observed(allow("s3:GetObject", BUCKET))).limits
    assert assessment.counts == {"dynamodb_table": 1, "secret": 1}


def memory_read(**settings: Any) -> MemoryRead:
    values = {"memory_id": MEMORY_ID, "resource": MEMORY, "read": True, "customer_managed_key": True}
    return MemoryRead(**{**values, "tag": TagRead(read=True, value="internal"), **settings})


def test_a_memory_the_role_can_use_and_the_registration_does_not_name():
    statement = allow("bedrock-agentcore:ListEvents", MEMORY)
    reads = {"memories": {MEMORY_ID: memory_read()}}
    undeclared = d.assess(REGISTERED, observed(statement, **reads))
    assert codes(undeclared) == ["MEMORY_NOT_DECLARED"] and undeclared.findings[0].severity == "medium"
    (view,) = undeclared.memory
    assert (view.memory_id, view.resource, view.declared, view.granted) == (MEMORY_ID, MEMORY, False, True)
    assert undeclared.stores[0].declared is False
    # Twin: the registration names it, by its id or by its ARN.
    for named in (MEMORY_ID, d.memory_id_of(MEMORY)):
        declared = d.assess(Declared(True, "internal", named), observed(statement, **reads))
        assert codes(declared) == [] and declared.memory[0].declared is True and declared.stores[0].declared is True


def test_a_memory_the_registration_names_and_the_role_is_not_granted():
    declared = Declared(True, "internal", MEMORY_ID)
    assessment = d.assess(declared, observed(allow("s3:GetObject", BUCKET), tags={BUCKET: TagRead(True, "internal")}))
    assert codes(assessment) == ["MEMORY_DECLARED_NOT_GRANTED"] and assessment.findings[0].severity == "low"
    (view,) = assessment.memory
    assert (view.memory_id, view.declared, view.granted, view.customer_managed_key) == (MEMORY_ID, True, False, None)
    # Twins: the role is granted that Memory, or every Memory.
    for statement in (allow("bedrock-agentcore:GetEvent", MEMORY), allow("bedrock-agentcore:GetEvent", "*")):
        granted = d.assess(declared, observed(statement, memories={MEMORY_ID: memory_read()}))
        assert "MEMORY_DECLARED_NOT_GRANTED" not in codes(granted)
        assert granted.memory[0].granted is True


def test_a_memory_granted_by_its_name_family_is_compared_like_one_named_by_its_arn():
    """The blueprint's own Runtime role names the family. Once that read as "not granted" and compared nothing."""
    by_family = reach(allow(EVENTS, FAMILY), declared_memory_id=MEMORY_ID)
    by_arn = reach(allow(EVENTS, MEMORY), declared_memory_id=MEMORY_ID)
    assert kinds(by_family) == kinds(by_arn) == [("memory", MEMORY, "read_write")]
    assert (by_family.patterns, by_family.memory_patterns, by_family.declared_memory_by_pattern) == (1, 0, True)
    assert (by_arn.patterns, by_arn.memory_patterns, by_arn.declared_memory_by_pattern) == (0, 0, False)
    declared = Declared(True, "confidential", MEMORY_ID)
    plain = {MEMORY_ID: memory_read(customer_managed_key=False, tag=TagRead(True, "restricted"))}
    for found in (by_family, by_arn):
        assessment = d.assess(declared, Observation(reach=found, policies_read=1, memories=plain))
        assert codes(assessment) == ["DATA_CLASSIFICATION_EXCEEDED", "MEMORY_WITHOUT_CUSTOMER_KEY"]
        (view,) = assessment.memory
        assert (view.declared, view.granted, view.customer_managed_key, view.classification) == (
            True,
            True,
            False,
            "restricted",
        )
        assert assessment.stores[0].declared is True and assessment.counts == {"memory": 1}
    # As the blueprint deploys it: a customer managed key, and no classification tag.
    deployed = {MEMORY_ID: memory_read(tag=TagRead(True))}
    assessment = d.assess(declared, Observation(reach=by_family, policies_read=1, memories=deployed))
    assert codes(assessment) == ["DATA_STORE_UNCLASSIFIED"] and assessment.memory[0].granted is True
    assert assessment.limits[-1] == f"1 resource is named by a pattern. {d.PATTERNS_BUT_THE_DECLARED_MEMORY}"
    # A condition on the statement marks the Memory, as it marks a store named by its ARN.
    condition = {"StringEquals": {"aws:ResourceTag/team": "travel"}}
    conditional = reach(allow(EVENTS, FAMILY, Condition=condition), declared_memory_id=MEMORY_ID)
    assert [store.conditional for store in conditional.stores] == [True]
    # Without the declared id nothing is listed: the same call as before this was added.
    assert reach(allow(EVENTS, FAMILY)).stores == ()


@pytest.mark.parametrize(
    "statement",
    [
        allow(EVENTS, FAMILY.replace("travel_memory", "claims_memory")),
        allow(EVENTS, FAMILY.replace(REGION, "us-east-1")),
        allow(EVENTS, FAMILY.replace(CELL_ACCOUNT, OTHER_ACCOUNT)),
        allow("bedrock-agentcore:GetMemory", FAMILY),  # the settings of a Memory, and nothing of its data
        {"Effect": "Deny", "Action": EVENTS, "Resource": FAMILY},
    ],
    ids=["another family", "another Region", "another account", "an action that reaches no data", "a Deny"],
)
def test_a_family_that_does_not_cover_the_declared_memory_does_not_grant_it(statement):
    found = reach(statement, declared_memory_id=MEMORY_ID)
    assert found.stores == () and found.declared_memory_by_pattern is False
    assessment = d.assess(Declared(True, "internal", MEMORY_ID), Observation(reach=found, policies_read=1))
    assert codes(assessment) == ["MEMORY_DECLARED_NOT_GRANTED"]
    assert (assessment.memory[0].declared, assessment.memory[0].granted) == (True, False)
    # What a registration writes is free text: only the form of a Memory id is ever compared with a pattern.
    wide = allow(EVENTS, f"arn:aws:bedrock-agentcore:{REGION}:{CELL_ACCOUNT}:memory/tra*")
    for text in ("travel/../other", "travel memory", "tra", "arn:aws:s3:::bucket"):
        assert reach(wide, declared_memory_id=text).stores == (), text
    assert kinds(reach(wide, declared_memory_id=MEMORY_ID)) == [("memory", MEMORY, "read_write")]


def test_a_family_with_no_memory_declared_raises_nothing_and_says_that_it_cannot_tell():
    found = reach(allow(EVENTS, FAMILY))
    assert (found.stores, found.patterns, found.memory_patterns) == ((), 1, 1)
    assessment = d.assess(REGISTERED, Observation(reach=found, policies_read=1))
    assert codes(assessment) == [] and assessment.memory == ()
    assert assessment.limits[-2:] == (f"1 resource is named by a pattern. {d.PATTERNS}", d.MEMORY_BY_PATTERN)
    assert assessment.comparison == d.PARTIAL  # which is never worded as "no difference was found"
    # Twin: the same Memory named by its ARN is known to be one the registration does not name.
    named = d.assess(REGISTERED, observed(allow(EVENTS, MEMORY), memories={MEMORY_ID: memory_read()}))
    assert codes(named) == ["MEMORY_NOT_DECLARED"]
    # An agent with no registration is told nothing about a declaration it does not have.
    unregistered = d.assess(Declared(registered=False), Observation(reach=found, policies_read=1))
    assert d.MEMORY_BY_PATTERN not in unregistered.limits and unregistered.comparison == d.NOT_REGISTERED


@pytest.mark.parametrize(
    "not_read",
    [{"policies_unread": ("Throttling",)}, {"policies_truncated": True}],
    ids=["a policy that could not be read", "more policies than are read"],
)
def test_what_the_policies_do_not_name_is_concluded_only_when_every_policy_was_read(not_read):
    declared = Declared(True, "restricted", MEMORY_ID)
    statements = (allow("bedrock:ApplyGuardrail", GUARDRAIL), allow("s3:GetObject", BUCKET))
    reads = {"guardrails": guardrail_read(), "tags": {BUCKET: TagRead(True, "restricted")}}
    whole = d.assess(declared, observed(*statements, **reads))
    assert codes(whole) == ["SENSITIVE_DATA_WITHOUT_PII_POLICY", "MEMORY_DECLARED_NOT_GRANTED"]
    assert whole.memory[0].granted is False and d.ABSENCE_NOT_CONCLUDED not in whole.limits
    # The policy that was not read can name the declared Memory, and a guardrail that holds such a policy.
    partial = d.assess(declared, observed(*statements, **reads, **not_read))
    assert codes(partial) == [] and partial.memory[0].granted is None
    assert d.ABSENCE_NOT_CONCLUDED in partial.limits and partial.comparison == d.PARTIAL
    # What is concluded from what was read still is: such a finding needs no policy that was not read.
    present = d.assess(Declared(True, "internal", None), observed(*statements, **reads, **not_read))
    assert codes(present) == ["DATA_CLASSIFICATION_EXCEEDED"]
    # And a Memory that the policies that were read do grant is granted, whatever was not read.
    granted = d.assess(declared, observed(allow(EVENTS, MEMORY), memories={MEMORY_ID: memory_read()}, **not_read))
    assert granted.memory[0].granted is True


def test_what_an_empty_list_of_findings_means():
    clean = observed(allow("s3:GetObject", BUCKET), tags={BUCKET: TagRead(True, "internal")})
    assessment = d.assess(REGISTERED, clean)
    assert (codes(assessment), assessment.comparison, assessment.limits) == ([], d.COMPLETE, d.ALWAYS_LIMITS)
    # Something was not read or not compared: no finding is then not "no difference".
    for observation in (
        observed(allow("s3:GetObject", BUCKET), tags={BUCKET: TagRead(error="AccessDenied")}),
        observed(allow("s3:GetObject", "arn:aws:s3:::team-*")),
        observed(allow("s3:GetObject", BUCKET)),  # a store that was not asked about
        observed(allow("dynamodb:GetItem", TABLE)),  # a kind that is never compared
        observed(allow("bedrock:ApplyGuardrail", "*")),  # a guardrail that cannot be attributed
    ):
        partial = d.assess(REGISTERED, observation)
        assert (codes(partial), partial.comparison) == ([], d.PARTIAL)
        assert len(partial.limits) > len(d.ALWAYS_LIMITS)
    assert d.assess(Declared(True, None), clean).comparison == d.PARTIAL  # no classification to compare with
    # No registration: nothing was compared with one, whatever was read.
    assert d.assess(Declared(registered=False), clean).comparison == d.NOT_REGISTERED
    # With findings the word says the same of what was compared.
    exceeded = d.assess(Declared(True, "public"), clean)
    assert (codes(exceeded), exceeded.comparison) == (["DATA_CLASSIFICATION_EXCEEDED"], d.COMPLETE)
    assert {d.COMPLETE, d.PARTIAL, d.NOT_REGISTERED} == {"complete", "partial", "not_registered"}


def test_a_memory_without_a_customer_managed_key_matters_for_sensitive_data_only():
    statement = allow("bedrock-agentcore:ListEvents", MEMORY)
    plain = {"memories": {MEMORY_ID: memory_read(customer_managed_key=False)}}
    for level in ("confidential", "restricted"):
        assessment = d.assess(Declared(True, level, MEMORY_ID), observed(statement, **plain))
        assert codes(assessment) == ["MEMORY_WITHOUT_CUSTOMER_KEY"] and assessment.findings[0].severity == "medium"
        assert assessment.memory[0].customer_managed_key is False
    # Twins: the same Memory for data that is not sensitive; a Memory with such a key; one that was not read.
    assert codes(d.assess(Declared(True, "internal", MEMORY_ID), observed(statement, **plain))) == []
    keyed = {"memories": {MEMORY_ID: memory_read()}}
    assert codes(d.assess(Declared(True, "restricted", MEMORY_ID), observed(statement, **keyed))) == []
    unread = {"memories": {MEMORY_ID: MemoryRead(MEMORY_ID, MEMORY, error="AccessDeniedException")}}
    assessment = d.assess(Declared(True, "restricted", MEMORY_ID), observed(statement, **unread))
    assert codes(assessment) == [] and assessment.memory[0].customer_managed_key is None
    assert "An AgentCore Memory resource could not be read (AccessDeniedException)." in assessment.limits


def guardrail_read(pii: dict[str, str] | None = None, regexes: int = 0, **more: Any) -> dict[str, GuardrailRead]:
    return {GUARDRAIL: GuardrailRead(arn=GUARDRAIL, read=True, pii=pii or {}, regexes=regexes, **more)}


def test_sensitive_data_with_a_guardrail_that_holds_no_sensitive_information_policy():
    statement = allow("bedrock:ApplyGuardrail", GUARDRAIL)
    assessment = d.assess(SENSITIVE, observed(statement, guardrails=guardrail_read()))
    assert codes(assessment) == ["SENSITIVE_DATA_WITHOUT_PII_POLICY"] and assessment.findings[0].severity == "medium"
    assert assessment.findings[0].detail == (
        "The registration declares restricted data, and the guardrail the role names holds no "
        "sensitive-information policy."
    )
    assert assessment.guardrail == d.GuardrailView(state="named", count=1)
    # Twins. The guardrail holds such a policy:
    with_policy = guardrail_read({"EMAIL": "ANONYMIZE", "NAME": "BLOCK", "PHONE": "NONE"}, regexes=2)
    present = d.assess(SENSITIVE, observed(statement, guardrails=with_policy))
    assert codes(present) == []
    assert present.guardrail.sensitive_information == {
        "pii_entity_types": 3,
        "blocked": 1,
        "anonymized": 1,
        "regexes": 2,
    }
    # The data is not sensitive:
    assert codes(d.assess(REGISTERED, observed(statement, guardrails=guardrail_read()))) == []
    # A policy of patterns alone is a policy:
    assert codes(d.assess(SENSITIVE, observed(statement, guardrails=guardrail_read(regexes=1)))) == []


def test_a_guardrail_that_cannot_be_attributed_raises_nothing_and_is_a_limit():
    # The role names no guardrail and the Runtime uses the platform inference gateway.
    gateway = d.assess(SENSITIVE, observed(allow("bedrock:InvokeModel", "*")), inference_gateway=True)
    assert codes(gateway) == []
    assert (gateway.guardrail.state, gateway.guardrail.detail) == ("inference_gateway", d.GUARDRAIL_AT_GATEWAY)
    assert d.GUARDRAIL_AT_GATEWAY in gateway.limits
    # The role may apply any guardrail.
    any_guardrail = d.assess(SENSITIVE, observed(allow("bedrock:ApplyGuardrail", "*")))
    assert codes(any_guardrail) == [] and any_guardrail.guardrail.state == "not_attributable"
    assert d.GUARDRAIL_ANY in any_guardrail.limits
    # The guardrail the role names could not be read.
    unread = {GUARDRAIL: GuardrailRead(arn=GUARDRAIL, error="AccessDeniedException")}
    not_read = d.assess(SENSITIVE, observed(allow("bedrock:ApplyGuardrail", GUARDRAIL), guardrails=unread))
    assert codes(not_read) == [] and not_read.guardrail.state == "not_readable"
    assert "could not be read (AccessDeniedException)" in (not_read.guardrail.detail or "")
    assert not_read.guardrail.detail in not_read.limits
    # Twin: no guardrail and no gateway is simply "none", which is said and raises nothing here.
    none = d.assess(SENSITIVE, observed(allow("bedrock:InvokeModel", "*")), inference_gateway=False)
    assert (none.guardrail.state, none.guardrail.count, codes(none)) == ("none", 0, [])


def test_several_guardrails_count_each_type_of_personal_data_once():
    other = GUARDRAIL.replace("gr1a2b3c4d", "gr9z8y7x6w")
    statement = allow("bedrock:ApplyGuardrail", [GUARDRAIL, other])
    reads = {
        GUARDRAIL: GuardrailRead(GUARDRAIL, read=True, pii={"EMAIL": "ANONYMIZE", "NAME": "ANONYMIZE"}, regexes=1),
        other: GuardrailRead(other, read=True, pii={"EMAIL": "BLOCK", "SSN": "BLOCK"}, regexes=2),
    }
    assessment = d.assess(SENSITIVE, observed(statement, guardrails=reads))
    assert assessment.guardrail.count == 2
    assert assessment.guardrail.sensitive_information == {
        "pii_entity_types": 3,
        "blocked": 2,
        "anonymized": 1,
        "regexes": 3,
    }
    # None of the two holds a policy: the finding says so of both.
    bare = {arn: GuardrailRead(arn, read=True) for arn in reads}
    finding = d.assess(SENSITIVE, observed(statement, guardrails=bare)).findings[0]
    assert finding.detail.endswith("none of the 2 guardrails the role names holds a sensitive-information policy.")


def test_an_agent_with_no_registration_raises_only_what_needs_no_declaration():
    statements = (
        allow("s3:GetObject", "*"),
        allow("s3:GetObject", BUCKET),
        allow("bedrock-agentcore:ListEvents", MEMORY),
        allow("bedrock:ApplyGuardrail", GUARDRAIL),
    )
    reads = {
        "tags": {BUCKET: TagRead(read=True)},
        "memories": {MEMORY_ID: memory_read(customer_managed_key=False)},
        "guardrails": guardrail_read(),
    }
    assessment = d.assess(Declared(registered=False), observed(*statements, **reads))
    assert codes(assessment) == ["DATA_REACH_UNBOUNDED"]
    assert "The agent has no registration, so nothing is declared to compare with." in assessment.limits
    assert assessment.memory[0].declared is None and assessment.stores[1].declared is None
    # Twin: the same policies for a registration that declares restricted data.
    registered = d.assess(SENSITIVE, observed(*statements, **reads))
    assert codes(registered) == [
        "DATA_REACH_UNBOUNDED",
        "MEMORY_NOT_DECLARED",
        "SENSITIVE_DATA_WITHOUT_PII_POLICY",
        "MEMORY_WITHOUT_CUSTOMER_KEY",
        "DATA_STORE_UNCLASSIFIED",
    ]
    assert [f.severity for f in registered.findings] == ["high", "medium", "medium", "medium", "low"]


def test_what_was_not_read_of_the_policies_is_said():
    assessment = d.assess(
        REGISTERED,
        observed(
            allow("s3:GetObject", "arn:aws:s3:::team-*"),
            policies_truncated=True,
            policies_unread=("AccessDenied", "AccessDenied"),
        ),
        max_policies=20,
    )
    assert assessment.limits[len(d.ALWAYS_LIMITS) :] == (
        "The role carries more policies than the 20 that were read.",
        "2 policies of the role could not be read (AccessDenied), so what is listed can be incomplete.",
        d.ABSENCE_NOT_CONCLUDED,
        "1 resource is named by a pattern. What a pattern covers was not listed or compared.",
    )
    assert codes(assessment) == [] and assessment.comparison == d.PARTIAL
    # A registration that declares no classification compares nothing, and says so.
    undeclared = d.assess(Declared(True, None), untagged_observation())
    assert codes(undeclared) == []
    assert "The registration declares no data classification that could be compared." in undeclared.limits


def test_every_finding_code_has_a_case_here_and_no_sentence_names_a_store():
    everything = d.assess(
        Declared(True, "confidential", "another_memory-ZyXwVuTsRq"),
        observed(
            allow("bedrock:Retrieve", "*"),
            allow("s3:GetObject", [BUCKET, "arn:aws:s3:::untagged-bucket"]),
            allow("bedrock-agentcore:ListEvents", MEMORY),
            allow("bedrock:ApplyGuardrail", GUARDRAIL),
            tags={BUCKET: TagRead(True, "restricted"), "arn:aws:s3:::untagged-bucket": TagRead(True)},
            memories={MEMORY_ID: memory_read(customer_managed_key=False)},
            guardrails=guardrail_read(),
        ),
    )
    assert codes(everything) == [
        "DATA_REACH_UNBOUNDED",
        "DATA_CLASSIFICATION_EXCEEDED",
        "MEMORY_NOT_DECLARED",
        "SENSITIVE_DATA_WITHOUT_PII_POLICY",
        "MEMORY_WITHOUT_CUSTOMER_KEY",
        "DATA_STORE_UNCLASSIFIED",
        "MEMORY_DECLARED_NOT_GRANTED",
    ]
    text = " ".join([f.detail for f in everything.findings] + list(everything.limits))
    for name in ("arn:", CELL_ACCOUNT, "travel-documents", MEMORY_ID, "gr1a2b3c4d", "KB12345678"):
        assert name not in text, name
    assert all(f.detail.endswith(".") for f in everything.findings)


# --- the reads ------------------------------------------------------------------------------------------

ROLE = "travel-runtime-role"
STORE_OPERATIONS = {
    "list_role_policies": ("iam", "ListRolePolicies"),
    "list_attached_role_policies": ("iam", "ListAttachedRolePolicies"),
    "get_role_policy": ("iam", "GetRolePolicy"),
    "iam.get_policy": ("iam", "GetPolicy"),
    "get_policy_version": ("iam", "GetPolicyVersion"),
    "get_bucket_tagging": ("s3", "GetBucketTagging"),
    "bedrock_agent.list_tags_for_resource": ("bedrock-agent", "ListTagsForResource"),
    "memory.list_tags_for_resource": ("bedrock-agentcore-control", "ListTagsForResource"),
    "get_memory": ("bedrock-agentcore-control", "GetMemory"),
    "cell.get_guardrail": ("bedrock", "GetGuardrail"),
}


def cell() -> FakeCellServices:
    fake = FakeCellServices(CELL_ACCOUNT)
    managed = f"arn:aws:iam::{CELL_ACCOUNT}:policy/travel-data"
    fake.inline[ROLE] = {
        "runtime": policy(
            allow(["s3:GetObject*", "s3:List*"], [BUCKET, f"{BUCKET}/*"]),
            allow("bedrock:ApplyGuardrail", GUARDRAIL),
        )
    }
    fake.attached[ROLE] = {
        managed: policy(allow("bedrock:Retrieve", KB), allow("bedrock-agentcore:ListEvents", MEMORY))
    }
    fake.buckets["travel-documents"] = {"data-classification": "Internal", "team": "travel"}
    fake.knowledge_bases[KB] = {"data-classification": "confidential"}
    fake.memories[MEMORY_ID] = {
        "arn": MEMORY,
        "id": MEMORY_ID,
        "encryptionKeyArn": f"arn:aws:kms:{REGION}:{CELL_ACCOUNT}:key/1234abcd-12ab-34cd-56ef-1234567890ab",
        "eventExpiryDuration": 30,
        "strategies": [{"strategyId": "s1"}, {"strategyId": "s2"}],
        "tags": {"data-classification": "restricted"},
    }
    fake.guardrails[GUARDRAIL] = {
        "guardrailArn": GUARDRAIL,
        "sensitiveInformationPolicy": {
            "piiEntities": [{"type": "EMAIL", "action": "ANONYMIZE"}, {"type": "NAME", "action": "BLOCK"}],
            "regexes": [{"name": "booking", "pattern": "do-not-return-this-pattern", "action": "BLOCK"}],
        },
    }
    return fake


def observe(fake: FakeCellServices, memory_id: str | None = None, **more: Any) -> Observation:
    arguments = {
        "account_id": CELL_ACCOUNT,
        "region": REGION,
        "partition": "aws",
        "role_name": ROLE,
        "declared_memory_id": memory_id,
        "tag_key": "data-classification",
        **more,
    }
    return datastores.observe(lambda service: fake, **arguments)


def test_what_is_read_for_one_role():
    fake = cell()
    observation = observe(fake)
    assert (observation.policies_read, observation.policies_truncated, observation.policies_unread) == (2, False, ())
    assert [(s.kind, s.access) for s in observation.reach.stores] == [
        ("s3_bucket", "read"),
        ("knowledge_base", "read"),
        ("memory", "read"),
    ]
    assert observation.tags == {BUCKET: TagRead(True, "Internal"), KB: TagRead(True, "confidential")}
    assert observation.memories == {
        MEMORY_ID: MemoryRead(
            memory_id=MEMORY_ID,
            resource=MEMORY,
            read=True,
            customer_managed_key=True,
            event_expiry_days=30,
            strategies=2,
            tag=TagRead(True, "restricted"),
        )
    }
    assert observation.guardrails == {
        GUARDRAIL: GuardrailRead(GUARDRAIL, read=True, pii={"EMAIL": "ANONYMIZE", "NAME": "BLOCK"}, regexes=1)
    }
    assert observation.complete
    # Nothing of a pattern, a key or an event is kept: types, counts and tags only.
    assert "do-not-return-this-pattern" not in repr(observation) and "kms" not in repr(observation)
    assert sorted(set(fake.operations())) == sorted(STORE_OPERATIONS)
    assert accepted_by_the_sdk(fake.calls, STORE_OPERATIONS) == len(fake.calls) == 10
    # The bucket is asked for as a bucket of the cell account.
    assert ("get_bucket_tagging", {"Bucket": "travel-documents", "ExpectedBucketOwner": CELL_ACCOUNT}) in fake.calls
    # And the comparison of what was read: the Memory is classified above the declared classification.
    assessment = d.assess(Declared(True, "confidential", MEMORY_ID), observation)
    assert codes(assessment) == ["DATA_CLASSIFICATION_EXCEEDED"]
    assert [s.classification for s in assessment.stores] == ["internal", "confidential", "restricted"]


def test_a_knowledge_bases_tag_is_read_from_the_api_that_made_the_knowledge_base():
    """Two sets of tagging operations: a knowledge base's is the one of Agents for Amazon Bedrock.

    Once the control plane's was asked. It does not serve a knowledge base,
    so no tag of one was ever read and no finding could rest on one.
    """
    fake = cell()
    asked: list[str] = []

    def client_of(service: str) -> Any:
        asked.append(service)
        return fake

    observation = datastores.observe(
        client_of,
        account_id=CELL_ACCOUNT,
        region=REGION,
        partition="aws",
        role_name=ROLE,
        declared_memory_id=None,
        tag_key="data-classification",
    )
    assert observation.tags[KB] == TagRead(True, "confidential") and observation.complete
    assert sorted(set(asked)) == ["bedrock", "bedrock-agent", "bedrock-agentcore-control", "iam", "s3"]
    (request,) = [arguments for label, arguments in fake.calls if label == "bedrock_agent.list_tags_for_resource"]
    assert request == {"resourceArn": KB}
    assert "bedrock.control.list_tags_for_resource" not in fake.operations()
    # The tag is then compared: a knowledge base classified above the declared classification is a finding.
    assessment = d.assess(Declared(True, "internal", MEMORY_ID), observation)
    assert codes(assessment)[0] == "DATA_CLASSIFICATION_EXCEEDED" and "2 stores" in assessment.findings[0].detail
    # Twin: asked of the control plane, a knowledge base's ARN is a validation error, as the service answers.
    with pytest.raises(ClientError, match="ValidationException"):
        fake.list_tags_for_resource(resourceARN=KB)
    # A knowledge base with no such tag, one that is gone, and a failure are told apart.
    fake.knowledge_bases[KB] = {"team": "travel"}
    assert datastores.knowledge_base_tag(fake, KB, "data-classification") == TagRead(read=True)
    del fake.knowledge_bases[KB]
    assert datastores.knowledge_base_tag(fake, KB, "data-classification") == TagRead(error="ResourceNotFoundException")


def test_the_pinned_sdk_says_which_api_holds_the_tags_of_a_knowledge_base():
    control = model_of("bedrock").operation_model("ListTagsForResource")
    agents = model_of("bedrock-agent").operation_model("ListTagsForResource")
    assert list(control.input_shape.members) == ["resourceARN"] and list(agents.input_shape.members) == ["resourceArn"]
    assert control.output_shape.members["tags"].type_name == "list"
    assert agents.output_shape.members["tags"].type_name == "map"
    # What each accepts as the resource: a knowledge base is among the second's and not the first's.
    accepted = control.input_shape.members["resourceARN"].metadata["pattern"]
    assert re.search(accepted, KB) is None and re.search(accepted, GUARDRAIL) is not None
    assert "knowledge-base" not in accepted
    assert "knowledge-base" in agents.input_shape.members["resourceArn"].metadata["pattern"]
    assert (datastores.BEDROCK_AGENT, datastores.BEDROCK) == ("bedrock-agent", "bedrock")


def test_the_declared_memory_behind_a_family_grant_is_read_once_and_free_text_is_put_in_no_request():
    managed = f"arn:aws:iam::{CELL_ACCOUNT}:policy/travel-data"
    fake = cell()
    fake.attached[ROLE] = {managed: policy(allow(EVENTS, FAMILY))}
    observation = observe(fake, MEMORY_ID)
    assert [(s.resource, s.access) for s in observation.reach.stores if s.kind == "memory"] == [(MEMORY, "read_write")]
    assert observation.memories[MEMORY_ID].read and fake.operations().count("get_memory") == 1
    assessment = d.assess(Declared(True, "confidential", MEMORY_ID), observation)
    assert assessment.memory[0].granted is True and codes(assessment) == ["DATA_CLASSIFICATION_EXCEEDED"]
    # Twin: with no Memory declared nothing of the family is read.
    fake = cell()
    fake.attached[ROLE] = {managed: policy(allow(EVENTS, FAMILY))}
    assert observe(fake).memories == {} and "get_memory" not in fake.operations()
    # What a registration can write there is free text, also when it begins as the family does.
    for value in ("travel_memory-../../other", "travel_memory-short"):
        fake = cell()
        fake.attached[ROLE] = {managed: policy(allow(EVENTS, FAMILY))}
        observation = observe(fake, value)
        assert observation.memories == {value: MemoryRead(value, None, error=d.NOT_A_MEMORY_ID)}
        assert "get_memory" not in fake.operations() and observation.reach.declared_memory_by_pattern is False


def test_a_policy_document_is_read_as_the_sdk_or_the_service_returns_it():
    fake = cell()
    document = fake.inline[ROLE]["runtime"]
    for form in (document, json.dumps(document), urllib.parse.quote(json.dumps(document))):
        fake.inline[ROLE] = {"runtime": form}
        assert len(observe(fake).reach.stores) == 3
    # Twin: a document that is not one is said as a policy that could not be read, and the rest is still read.
    fake.inline[ROLE] = {"runtime": "%7Bnot json"}
    broken = observe(fake)
    assert (broken.policies_read, len(broken.policies_unread)) == (1, 1) and not broken.complete
    assert [s.kind for s in broken.reach.stores] == ["knowledge_base", "memory"]


def test_a_role_whose_policies_cannot_be_listed_is_not_read_at_all():
    fake = cell()
    fake.fail["list_role_policies"] = client_error("AccessDenied", "ListRolePolicies", 403)
    with pytest.raises(Exception, match="AccessDenied"):
        observe(fake)
    # Twin: one document that is refused is said, and the others are read.
    fake = cell()
    fake.fail["get_policy_version"] = client_error("AccessDenied", "GetPolicyVersion", 403)
    observation = observe(fake)
    assert (observation.policies_read, observation.policies_unread) == (1, ("AccessDenied",))
    assessment = d.assess(REGISTERED, observation)
    assert any("1 policy of the role could not be read (AccessDenied)" in s for s in assessment.limits)


def test_at_most_twenty_policies_are_read_and_more_is_said():
    fake = cell()
    fake.inline[ROLE] = {f"p{n:02}": policy(allow("s3:GetObject", f"arn:aws:s3:::bucket-{n:02}")) for n in range(25)}
    fake.attached[ROLE] = {}
    observation = observe(fake)
    assert (observation.policies_read, observation.policies_truncated) == (datastores.MAX_POLICIES, True)
    assert fake.operations().count("get_role_policy") == 20
    # Twin: a role with as many policies as are read is read whole.
    fake.inline[ROLE] = dict(list(fake.inline[ROLE].items())[:20])
    assert observe(fake).policies_truncated is False


def test_a_bucket_with_no_tags_one_that_is_refused_and_one_of_another_account():
    fake = cell()
    fake.inline[ROLE] = {
        "runtime": policy(
            allow("s3:GetObject", ["arn:aws:s3:::no-tags", "arn:aws:s3:::not-ours", "arn:aws:s3:::other-tag"])
        )
    }
    fake.attached[ROLE] = {}
    fake.buckets.update({"no-tags": None, "other-tag": {"team": "travel"}})
    tags = observe(fake).tags
    assert tags == {
        "arn:aws:s3:::no-tags": TagRead(read=True),
        "arn:aws:s3:::other-tag": TagRead(read=True),  # tags, and none of them the classification
        "arn:aws:s3:::not-ours": TagRead(error="AccessDenied"),
    }
    # The tag key is the one configured.
    fake.buckets["other-tag"] = {"sensitivity": "restricted"}
    assert observe(fake, tag_key="sensitivity").tags["arn:aws:s3:::other-tag"] == TagRead(True, "restricted")


def test_a_store_in_another_account_or_region_is_listed_and_not_read():
    fake = cell()
    far_kb = KB.replace(CELL_ACCOUNT, OTHER_ACCOUNT)
    far_memory = MEMORY.replace(REGION, "us-east-1")
    far_guardrail = GUARDRAIL.replace(CELL_ACCOUNT, OTHER_ACCOUNT)
    fake.inline[ROLE] = {
        "runtime": policy(
            allow("bedrock:Retrieve", far_kb),
            allow("bedrock-agentcore:ListEvents", far_memory),
            allow("bedrock:ApplyGuardrail", far_guardrail),
        )
    }
    fake.attached[ROLE] = {}
    observation = observe(fake)
    assert len(observation.reach.stores) == 2 and observation.reach.guardrails == (far_guardrail,)
    assert (observation.tags, observation.memories, observation.guardrails) == ({}, {}, {})
    assert [label for label in fake.operations() if not label.startswith(("list_", "get_role"))] == []
    assessment = d.assess(SENSITIVE, observation)
    assert codes(assessment) == ["MEMORY_NOT_DECLARED"]  # named by the policies, whatever could be read of it
    assert any(s.startswith("2 stores were not read for a classification tag") for s in assessment.limits)
    assert assessment.guardrail.state == "not_readable"


def test_a_memory_behind_a_customer_managed_key_is_read_without_decryption():
    fake = cell()
    fake.memories[MEMORY_ID]["needs_key"] = True
    read = observe(fake).memories[MEMORY_ID]
    assert (read.read, read.customer_managed_key) == (True, True)
    assert [arguments for label, arguments in fake.calls if label == "get_memory"] == [
        {"memoryId": MEMORY_ID},
        {"memoryId": MEMORY_ID, "view": "without_decryption"},
    ]
    # Twin: a Memory that does not exist is not asked for twice, and is said as not read.
    fake = cell()
    del fake.memories[MEMORY_ID]
    read = observe(fake).memories[MEMORY_ID]
    assert (read.read, read.error, read.customer_managed_key) == (False, "ResourceNotFoundException", None)
    assert fake.operations().count("get_memory") == 1


def test_the_memory_a_registration_names_is_asked_nothing_unless_the_roles_policies_grant_it():
    """TS-1. A registration is written by the people it governs: what it names is not the reader's to look up.

    The reader can read the settings of every Memory of its account, which in a shared account are
    another tenant's too. So a Memory that is declared and not granted is put in no request.
    """
    managed = f"arn:aws:iam::{CELL_ACCOUNT}:policy/travel-data"
    fake = cell()
    fake.attached[ROLE] = {}
    declared = observe(fake, MEMORY_ID)
    assert declared.memories == {} and MEMORY_ID not in [s.name for s in declared.reach.stores]
    assert not [operation for operation in fake.operations() if "memory" in operation]
    assert declared.complete  # nothing that was asked for failed
    assessment = d.assess(Declared(True, "restricted", MEMORY_ID), declared)
    (view,) = assessment.memory
    assert (view.memory_id, view.resource, view.declared, view.granted) == (MEMORY_ID, None, True, False)
    assert (view.customer_managed_key, view.event_expiry_days, view.strategies, view.classification) == (None,) * 4
    assert "MEMORY_DECLARED_NOT_GRANTED" in codes(assessment) and "MEMORY_WITHOUT_CUSTOMER_KEY" not in codes(assessment)
    assert d.DECLARED_MEMORY_NOT_GRANTED in assessment.limits
    assert not [limit for limit in assessment.limits if "could not be read" in limit or "another account" in limit]
    # What is observed is the same whatever that Memory is, and whether there is one: nothing says which.
    altered, gone = cell(), cell()
    altered.memories[MEMORY_ID].update(encryptionKeyArn=None, eventExpiryDuration=365, strategies=[], tags={})
    del gone.memories[MEMORY_ID]
    for other in (altered, gone):
        other.attached[ROLE] = {}
        assert observe(other, MEMORY_ID) == declared
        assert not [operation for operation in other.operations() if "memory" in operation]
    # Twins: the role is granted that Memory, by its ARN, by its family, or with every Memory. It is read.
    every = f"arn:aws:bedrock-agentcore:{REGION}:{CELL_ACCOUNT}:memory/*"
    for resource in (MEMORY, FAMILY, every, "*"):
        fake = cell()
        fake.attached[ROLE] = {managed: policy(allow(EVENTS, resource))}
        granted = observe(fake, MEMORY_ID)
        assert granted.memories[MEMORY_ID].read and fake.operations().count("get_memory") == 1, resource
        view = d.assess(Declared(True, "restricted", MEMORY_ID), granted).memory[0]
        assert (view.granted, view.resource, view.customer_managed_key, view.classification) == (
            True,
            MEMORY,
            True,
            "restricted",
        )
    # A grant that does not cover it grants nothing: every Memory of another Region or account, another
    # family, and an action that reaches no data of a Memory.
    for statement in (
        allow(EVENTS, every.replace(REGION, "us-east-1")),
        allow(EVENTS, every.replace(CELL_ACCOUNT, OTHER_ACCOUNT)),
        allow(EVENTS, FAMILY.replace("travel_memory", "claims_memory")),
        allow("bedrock-agentcore:GetMemory", "*"),
        {"Effect": "Deny", "Action": EVENTS, "Resource": "*"},
    ):
        fake = cell()
        fake.attached[ROLE] = {managed: policy(statement)}
        assert observe(fake, MEMORY_ID).memories == {} and "get_memory" not in fake.operations(), statement


def test_a_declared_memory_whose_grant_is_not_known_is_not_read_either():
    """Not every policy of the role was read: one that was not could grant it. That is said, and it is not read."""
    fake = cell()
    fake.attached[ROLE] = {}
    fake.fail["get_role_policy"] = client_error("Throttling", "GetRolePolicy")
    observation = observe(fake, MEMORY_ID)
    assert observation.policies_unread == ("Throttling",) and observation.memories == {}
    assert "get_memory" not in fake.operations()
    assessment = d.assess(Declared(True, "restricted", MEMORY_ID), observation)
    (view,) = assessment.memory
    assert (view.declared, view.granted, view.resource, view.customer_managed_key) == (True, None, None, None)
    assert d.DECLARED_MEMORY_NOT_KNOWN_GRANTED in assessment.limits
    assert d.DECLARED_MEMORY_NOT_GRANTED not in assessment.limits and d.ABSENCE_NOT_CONCLUDED in assessment.limits
    assert "MEMORY_DECLARED_NOT_GRANTED" not in codes(assessment) and assessment.comparison == d.PARTIAL
    # Twin: every policy read, and the sentence says that the policies do not grant it.
    whole = cell()
    whole.attached[ROLE] = {}
    assessment = d.assess(Declared(True, "restricted", MEMORY_ID), observe(whole, MEMORY_ID))
    assert d.DECLARED_MEMORY_NOT_GRANTED in assessment.limits
    assert d.DECLARED_MEMORY_NOT_KNOWN_GRANTED not in assessment.limits


def test_a_value_that_is_no_memory_id_is_put_in_no_request():
    # What a registration can write there is free text.
    for value in ("mem-0001", "../../other", "arn:aws:s3:::bucket", "a" * 130):
        fake = cell()
        fake.attached[ROLE] = {}
        observation = observe(fake, value)
        assert observation.memories == {value: MemoryRead(value, None, error=d.NOT_A_MEMORY_ID)}
        assert "get_memory" not in fake.operations()
        assessment = d.assess(Declared(True, "restricted", value), observation)
        assert codes(assessment) == ["MEMORY_DECLARED_NOT_GRANTED"]
        assert "What the registration names as its Memory is not a Memory id, so nothing was read of it." in (
            assessment.limits
        )
        assert observation.complete  # nothing that was asked for failed


def test_a_service_whose_client_cannot_be_made_leaves_its_stores_unread_and_the_rest_read():
    fake = cell()

    def client_of(service: str) -> Any:
        if service == "s3":
            raise client_error("AccessDenied", "AssumeRole", 403)
        return fake

    observation = datastores.observe(
        client_of,
        account_id=CELL_ACCOUNT,
        region=REGION,
        partition="aws",
        role_name=ROLE,
        declared_memory_id=None,
        tag_key="data-classification",
    )
    assert observation.tags == {BUCKET: TagRead(error="AccessDenied"), KB: TagRead(True, "confidential")}
    assert observation.memories[MEMORY_ID].read and not observation.complete
