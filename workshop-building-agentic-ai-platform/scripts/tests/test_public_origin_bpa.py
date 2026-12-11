# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0
"""Keep public-origin BPA exceptions explicit and fail before provisioning."""
import json
import copy
import os
from pathlib import Path
import subprocess
import sys

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]


class CfnLoader(yaml.SafeLoader):
    pass


def intrinsic(loader, tag, node):
    if isinstance(node, yaml.MappingNode):
        value = loader.construct_mapping(node, deep=True)
    elif isinstance(node, yaml.SequenceNode):
        value = loader.construct_sequence(node, deep=True)
    else:
        value = loader.construct_scalar(node)
    return {tag: value}


CfnLoader.add_multi_constructor("!", intrinsic)


def test_ide_exception_defaults_off_and_cannot_expand_to_a_vpc():
    document = yaml.load((ROOT / "static/cfn/code-editor.yaml").read_text(), Loader=CfnLoader)
    parameter = document["Parameters"]["AllowCloudFrontOriginBpaExclusions"]
    assert parameter["Default"] == "false"
    assert parameter["AllowedValues"] == ["true", "false"]
    exception = document["Resources"]["CloudFrontOriginBpaExclusion"]
    assert exception["Condition"] == "CreateCloudFrontOriginBpaExclusion"
    assert exception["Properties"]["SubnetId"] == {"Ref": "SubnetId"}
    assert "VpcId" not in exception["Properties"]
    assert exception["Properties"]["InternetGatewayExclusionMode"] == "allow-bidirectional"
    assert document["Conditions"]["CreateCloudFrontOriginBpaExclusion"] == {
        "And": [
            {"Equals": [{"Ref": "AllowCloudFrontOriginBpaExclusions"}, "true"]},
            {"Condition": "HasCustomNetwork"},
        ]
    }
    rule = document["Rules"]["BpaExclusionRequiresExplicitSubnet"]
    assert rule["RuleCondition"] == {
        "Equals": [{"Ref": "AllowCloudFrontOriginBpaExclusions"}, "true"]
    }
    assert rule["Assertions"][0]["Assert"] == {
        "And": [
            {"Not": [{"Equals": [{"Ref": "VpcId"}, ""]}]},
            {"Not": [{"Equals": [{"Ref": "SubnetId"}, ""]}]},
        ]
    }
    ingress = document["Resources"]["SecurityGroup"]["Properties"]["SecurityGroupIngress"]
    assert len(ingress) == 1
    assert ingress[0]["IpProtocol"] == "tcp"
    assert ingress[0]["FromPort"] == ingress[0]["ToPort"] == 80
    assert "SourcePrefixListId" in ingress[0]
    assert not {"CidrIp", "CidrIpv6", "SourceSecurityGroupId"} & set(ingress[0])


@pytest.mark.parametrize("mode,opt_in,exclusions", [
    ("block-ingress", False, "allowed"),
    ("block-bidirectional", False, "allowed"),
    ("block-ingress", True, "not-allowed"),
    ("block-bidirectional", True, "not-allowed"),
    ("future-mode", False, "allowed"),
    ("unreadable", True, "allowed"),
])
def test_preflight_stops_before_aws_mutations(tmp_path, mode, opt_in, exclusions):
    binaries = tmp_path / "bin"
    binaries.mkdir()
    trace = tmp_path / "calls.jsonl"
    mock = binaries / "aws"
    mock.write_text(f"""#!{sys.executable}
import json, os, sys
args = sys.argv[1:]
with open(os.environ['BPA_TEST_TRACE'], 'a') as log:
    log.write(json.dumps(args) + '\\n')
command = args[:2]
if command == ['sts', 'get-caller-identity']:
    print('arn:aws:iam::123456789012:user/test' if 'Arn' in args else '123456789012')
elif command == ['bedrock', 'list-inference-profiles']:
    print('us.anthropic.claude-sonnet-test')
elif command == ['bedrock-agentcore-control', 'list-gateways']:
    print('{{}}')
elif command == ['ec2', 'describe-vpc-block-public-access-options']:
    if os.environ['BPA_TEST_MODE'] == 'unreadable':
        sys.exit(2)
    print(os.environ['BPA_TEST_EXCLUSIONS'] if any('ExclusionsAllowed' in a for a in args) else os.environ['BPA_TEST_MODE'])
else:
    sys.exit('Unexpected AWS call: ' + repr(command))
""")
    mock.chmod(0o700)
    yq = binaries / "yq"
    yq.write_text("#!/bin/sh\nexit 91\n")
    yq.chmod(0o700)
    environment = {k: v for k, v in os.environ.items() if not k.startswith("AWS_")}
    environment.update(
        PATH=f"{binaries}:{os.environ['PATH']}",
        BPA_TEST_TRACE=str(trace),
        BPA_TEST_MODE=mode,
        BPA_TEST_EXCLUSIONS=exclusions,
    )
    arguments = ["bash", str(ROOT / "scripts/self-service-deploy.sh"), "--region", "us-west-2"]
    if opt_in:
        arguments.append("--allow-cloudfront-origin-bpa-exclusions")
    result = subprocess.run(arguments, env=environment, text=True, capture_output=True)
    assert result.returncode != 0
    assert "ERROR:" in result.stdout
    calls = [json.loads(line) for line in trace.read_text().splitlines()]
    assert calls
    assert all(call[:2] in [
        ["sts", "get-caller-identity"],
        ["bedrock", "list-inference-profiles"],
        ["bedrock-agentcore-control", "list-gateways"],
        ["ec2", "describe-vpc-block-public-access-options"],
    ] for call in calls)


def test_engine_rejects_malformed_opt_in_before_aws_calls():
    environment = dict(os.environ, WORKSHOP_ALLOW_CLOUDFRONT_ORIGIN_BPA_EXCLUSIONS="yes")
    result = subprocess.run(
        ["bash", str(ROOT / "deploy-cfn.sh"), "deploy"],
        cwd=ROOT, env=environment, text=True, capture_output=True,
    )
    assert result.returncode != 0
    assert "must be true or false" in result.stdout


def test_scoped_deployment_policies_fit_iam_size_limit_and_keep_bpa_read_only():
    policies = sorted((ROOT / "static/cfn").glob("self-service-deploy-policy-*.json"))
    assert len(policies) == 8
    bpa = []
    for path in policies:
        document = json.loads(path.read_text())
        normalized = copy.deepcopy(document)
        for statement in normalized["Statement"]:
            for key in ("Action", "NotAction", "Resource", "NotResource"):
                if isinstance(statement.get(key), str):
                    statement[key] = [statement[key]]
        assert len(json.dumps(normalized, separators=(",", ":"))) <= 6144, path.name
        for statement in document["Statement"]:
            actions = statement["Action"]
            actions = [actions] if isinstance(actions, str) else actions
            if any("VpcBlockPublicAccess" in action for action in actions):
                bpa.append(statement)
    assert len(bpa) == 1
    assert set(bpa[0]["Action"]) == {
        "ec2:DescribeVpcBlockPublicAccessOptions",
        "ec2:DescribeVpcBlockPublicAccessExclusions",
    }
    assert bpa[0]["Condition"]["StringEquals"]["aws:RequestedRegion"] == [
        "us-west-2", "us-east-1", "eu-west-1",
    ]
