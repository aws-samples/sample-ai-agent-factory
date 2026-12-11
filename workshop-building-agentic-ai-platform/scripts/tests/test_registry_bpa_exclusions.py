# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0
"""Keep the Registry's optional BPA exceptions limited to its ALB subnets."""
from copy import deepcopy
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
PARAMETER = "AllowCloudFrontOriginBpaExclusions"
CONDITION = "CreatePublicIngressExclusions"


class CfnLoader(yaml.SafeLoader):
    pass


def intrinsic(loader, tag, node):
    if isinstance(node, yaml.MappingNode):
        value = loader.construct_mapping(node)
    elif isinstance(node, yaml.SequenceNode):
        value = loader.construct_sequence(node)
    else:
        value = loader.construct_scalar(node)
    return {("Ref" if tag == "Ref" else "Fn::" + tag): value}


CfnLoader.add_multi_constructor("!", intrinsic)


def template(name):
    return yaml.load(
        (ROOT / "static/cfn/registry" / name).read_text(), Loader=CfnLoader
    )


def assert_scope(network, parent):
    for document in (network, parent):
        parameter = document["Parameters"][PARAMETER]
        assert parameter["Default"] == "false"
        assert parameter["AllowedValues"] == ["true", "false"]
    assert parent["Resources"]["NetworkStack"]["Properties"]["Parameters"][
        PARAMETER
    ] == {"Ref": PARAMETER}
    assert network["Conditions"][CONDITION] == {
        "Fn::Equals": [{"Ref": PARAMETER}, "true"]
    }
    exclusions = {
        name: value for name, value in network["Resources"].items()
        if value["Type"] == "AWS::EC2::VPCBlockPublicAccessExclusion"
    }
    assert set(exclusions) == {
        f"PublicSubnet{i}IngressExclusion" for i in (1, 2, 3)
    }
    for i in (1, 2, 3):
        exclusion = exclusions[f"PublicSubnet{i}IngressExclusion"]
        assert exclusion.get("Condition") == CONDITION
        properties = exclusion["Properties"]
        assert properties["SubnetId"] == {"Ref": f"PublicSubnet{i}"}
        assert "VpcId" not in properties
        assert properties["InternetGatewayExclusionMode"] == "allow-bidirectional"
    ingress = network["Resources"]["MainAlbSG"]["Properties"][
        "SecurityGroupIngress"
    ]
    http_rules = [rule for rule in ingress if rule["FromPort"] == 80]
    assert len(http_rules) == 1
    assert http_rules[0]["SourcePrefixListId"] == {
        "Fn::GetAtt": "CloudFrontPrefixList.PrefixListId"
    }
    assert not {"CidrIp", "CidrIpv6", "SourceSecurityGroupId"} & http_rules[0].keys()


@pytest.mark.parametrize("enabled,expected", [("false", 0), ("true", 3)])
def test_exclusions_require_explicit_opt_in(enabled, expected):
    network = template("network-stack.yaml")
    parent = template("workshop-registry-stack.yaml")
    assert_scope(network, parent)
    condition = network["Conditions"][CONDITION]["Fn::Equals"]
    values = {PARAMETER: enabled}
    active = values[condition[0]["Ref"]] == condition[1]
    resources = [
        value for value in network["Resources"].values()
        if value["Type"] == "AWS::EC2::VPCBlockPublicAccessExclusion"
        and active
    ]
    assert len(resources) == expected


@pytest.mark.parametrize("mutation", [
    "default_enabled", "unconditional", "vpc_wide", "private_subnet",
    "world_http", "no_parent_binding", "missing_subnet", "egress_only",
])
def test_scope_gate_rejects_broader_or_nonfunctional_exclusions(mutation):
    network = deepcopy(template("network-stack.yaml"))
    parent = deepcopy(template("workshop-registry-stack.yaml"))
    resource = network["Resources"]["PublicSubnet1IngressExclusion"]
    if mutation == "default_enabled":
        network["Parameters"][PARAMETER]["Default"] = "true"
    elif mutation == "unconditional":
        resource.pop("Condition")
    elif mutation == "vpc_wide":
        resource["Properties"]["VpcId"] = {"Ref": "VPC"}
    elif mutation == "private_subnet":
        resource["Properties"]["SubnetId"] = {"Ref": "PrivateSubnet1"}
    elif mutation == "world_http":
        network["Resources"]["MainAlbSG"]["Properties"]["SecurityGroupIngress"][
            0
        ]["CidrIp"] = "0.0.0.0/0"
    elif mutation == "no_parent_binding":
        parent["Resources"]["NetworkStack"]["Properties"]["Parameters"][
            PARAMETER
        ] = "true"
    elif mutation == "missing_subnet":
        network["Resources"].pop("PublicSubnet3IngressExclusion")
    elif mutation == "egress_only":
        resource["Properties"]["InternetGatewayExclusionMode"] = "allow-egress"
    with pytest.raises(AssertionError):
        assert_scope(network, parent)
