"""Region-agnostic deployment: WAF scope and account-global resource naming.

The stack must synthesize for any region, not just us-east-1. Two things vary:

  * **WAF scope.** A CloudFront distribution accepts ONLY a ``scope=CLOUDFRONT``
    WebACL and AWS creates those exclusively in us-east-1. Outside us-east-1 the
    same rule set is applied REGIONALly to the Cognito user pool instead.
  * **Account-global names.** IAM roles and CloudFront resources share one
    account-wide namespace, so a second region has to qualify its names or the
    deploy collides with an existing us-east-1 deployment.

us-east-1 is the incumbent and must be byte-for-byte unchanged — several of
these tests exist specifically to pin that.
"""

import aws_cdk as cdk
import pytest
from stacks.platform.config import AWS_AGENT_REGISTRY_SUPPORTED_REGIONS
from stacks.platform_stack import PlatformStack

HOME_REGION = "us-east-1"
OTHER_REGION = "eu-west-3"


def _synth(region: str) -> dict:
    app = cdk.App()
    PlatformStack(
        app,
        "TestStack",
        environment_name="test",
        project_name="agentcore-workflow",
        env=cdk.Environment(region=region, account="123456789012"),
    )
    return app.synth().get_stack_by_name("TestStack").template


@pytest.fixture(scope="module")
def home_template() -> dict:
    return _synth(HOME_REGION)


@pytest.fixture(scope="module")
def other_template() -> dict:
    return _synth(OTHER_REGION)


def _resources(template: dict, res_type: str) -> dict:
    return {lid: r for lid, r in template["Resources"].items() if r["Type"] == res_type}


def _only(template: dict, res_type: str) -> dict:
    found = _resources(template, res_type)
    assert len(found) == 1, f"expected exactly one {res_type}, found {sorted(found)}"
    return next(iter(found.values()))


def _distribution_config(template: dict) -> dict:
    return _only(template, "AWS::CloudFront::Distribution")["Properties"]["DistributionConfig"]


# ---------------------------------------------------------------
# WAF — scope follows the region
# ---------------------------------------------------------------


class TestWafScope:
    """First-ever assertions on the WAF; it was previously untested entirely."""

    def test_home_region_web_acl_is_cloudfront_scoped(self, home_template):
        acl = _only(home_template, "AWS::WAFv2::WebACL")
        assert acl["Properties"]["Scope"] == "CLOUDFRONT"
        assert acl["Properties"]["Name"] == "agentcore-workflow-test-cloudfront-waf"

    def test_home_region_attaches_web_acl_to_the_distribution(self, home_template):
        acl_logical_id = next(iter(_resources(home_template, "AWS::WAFv2::WebACL")))
        assert acl_logical_id == "CloudFrontWebACL", (
            "logical ID is load-bearing — the us-east-1 stack is deployed live and a rename would replace the WebACL"
        )
        assert _distribution_config(home_template)["WebACLId"] == {"Fn::GetAtt": [acl_logical_id, "Arn"]}

    def test_home_region_has_no_web_acl_association(self, home_template):
        """CLOUDFRONT ACLs attach via the distribution, never via an association."""
        assert _resources(home_template, "AWS::WAFv2::WebACLAssociation") == {}

    def test_other_region_web_acl_is_regional(self, other_template):
        acl = _only(other_template, "AWS::WAFv2::WebACL")
        assert acl["Properties"]["Scope"] == "REGIONAL"
        assert acl["Properties"]["Name"] == "agentcore-workflow-test-regional-waf"

    def test_other_region_associates_the_web_acl_with_the_user_pool(self, other_template):
        """The WAF protects the pool humans sign in to — the APP pool.

        The stack has two Cognito pools: the app pool (interactive sign-in, hosted
        UI, the thing a credential-stuffing bot attacks) and GatewayAuthUserPool
        (machine-to-machine client_credentials only, no sign-up, no login flow). This
        used to pick `next(iter(...))`, which silently assumed there was exactly one
        pool and would have started asserting against whichever one CDK happened to
        emit first. Select the app pool by exclusion so the test says which pool it
        means and cannot drift again.
        """
        pools = _resources(other_template, "AWS::Cognito::UserPool")
        app_pools = [lid for lid in pools if not lid.startswith("GatewayAuth")]
        assert len(app_pools) == 1, f"expected exactly one app user pool, found {app_pools}"
        assoc = _only(other_template, "AWS::WAFv2::WebACLAssociation")["Properties"]
        acl_logical_id = next(iter(_resources(other_template, "AWS::WAFv2::WebACL")))
        assert assoc["WebACLArn"] == {"Fn::GetAtt": [acl_logical_id, "Arn"]}
        assert assoc["ResourceArn"] == {"Fn::GetAtt": [app_pools[0], "Arn"]}

    def test_the_gateway_auth_pool_is_not_waf_associated(self, other_template):
        """Deliberate, not an omission.

        GatewayAuthUserPool exists only to issue client_credentials tokens for
        gateway invocation: self_sign_up is disabled, it holds no human users and
        exposes no hosted-UI login flow, so the WAFv2 rules that protect interactive
        sign-in have nothing to protect here. Only ONE WebACLAssociation exists and
        it points at the app pool (asserted above); this pins that the gateway pool
        was left out on purpose, so a reviewer does not "fix" it.
        """
        pools = _resources(other_template, "AWS::Cognito::UserPool")
        gw = [lid for lid in pools if lid.startswith("GatewayAuth")]
        assert len(gw) == 1, f"expected exactly one gateway-auth pool, found {gw}"
        associations = _resources(other_template, "AWS::WAFv2::WebACLAssociation")
        targets = [a["Properties"].get("ResourceArn") for a in associations.values()]
        assert {"Fn::GetAtt": [gw[0], "Arn"]} not in targets

    def test_other_region_distribution_has_no_web_acl(self, other_template):
        """CloudFront rejects a REGIONAL ACL, so there is nothing to attach."""
        assert _distribution_config(other_template).get("WebACLId") is None

    @pytest.mark.parametrize("region", [HOME_REGION, OTHER_REGION])
    def test_rule_set_is_identical_in_both_scopes(self, region, home_template, other_template):
        """Region changes the scope and the attachment point, never the rules."""
        template = home_template if region == HOME_REGION else other_template
        rules = _only(template, "AWS::WAFv2::WebACL")["Properties"]["Rules"]
        assert [r["Name"] for r in rules] == [
            "AWSManagedRulesCommonRuleSet",
            "AWSManagedRulesKnownBadInputsRuleSet",
            "RateLimitRule",
        ]
        rate_limit = next(r for r in rules if r["Name"] == "RateLimitRule")
        assert rate_limit["Statement"]["RateBasedStatement"]["Limit"] == 2000

    @pytest.mark.parametrize("region", [HOME_REGION, OTHER_REGION])
    def test_only_the_8_kb_body_size_rule_is_counted(self, region, home_template, other_template):
        """The managed 8 KB body rule blocked deploys of long-prompt canvases and webhooks the
        platform accepts up to 240 KB; it counts now, and nothing else in the group changes."""
        template = home_template if region == HOME_REGION else other_template
        rules = _only(template, "AWS::WAFv2::WebACL")["Properties"]["Rules"]
        common = next(r for r in rules if r["Name"] == "AWSManagedRulesCommonRuleSet")
        statement = common["Statement"]["ManagedRuleGroupStatement"]
        assert statement["RuleActionOverrides"] == [{"Name": "SizeRestrictions_BODY", "ActionToUse": {"Count": {}}}]
        assert common["OverrideAction"] == {"None": {}}
        bad_inputs = next(r for r in rules if r["Name"] == "AWSManagedRulesKnownBadInputsRuleSet")
        assert "RuleActionOverrides" not in bad_inputs["Statement"]["ManagedRuleGroupStatement"]

    def test_supplied_cloudfront_acl_arn_is_attached_outside_us_east_1(self):
        """The escape hatch: bring your own us-east-1 edge ACL."""
        arn = "arn:aws:wafv2:us-east-1:123456789012:global/webacl/byo/abc"
        app = cdk.App(context={"cloudfront_web_acl_arn": arn})
        PlatformStack(
            app,
            "TestStack",
            environment_name="test",
            project_name="agentcore-workflow",
            env=cdk.Environment(region=OTHER_REGION, account="123456789012"),
        )
        template = app.synth().get_stack_by_name("TestStack").template
        assert _distribution_config(template)["WebACLId"] == arn
        # The in-region REGIONAL ACL still exists and still guards Cognito.
        assert _only(template, "AWS::WAFv2::WebACL")["Properties"]["Scope"] == "REGIONAL"


# ---------------------------------------------------------------
# Account-global names — region-qualified only outside us-east-1
# ---------------------------------------------------------------


class TestAccountGlobalNames:
    """These names live in one account-wide namespace, so two regional
    deployments in the same account collide unless the region is in the name.

    us-east-1 keeps the legacy un-qualified name on purpose: it is deployed
    live, and renaming would replace the resource for no benefit.
    """

    def _role_names(self, template: dict) -> set[str]:
        return {
            r["Properties"]["RoleName"]
            for r in _resources(template, "AWS::IAM::Role").values()
            if r["Properties"].get("RoleName")
        }

    def _rhp_name(self, template: dict) -> str:
        rhp = _only(template, "AWS::CloudFront::ResponseHeadersPolicy")
        return rhp["Properties"]["ResponseHeadersPolicyConfig"]["Name"]

    def _oac_name(self, template: dict) -> str:
        oac = _only(template, "AWS::CloudFront::OriginAccessControl")
        return oac["Properties"]["OriginAccessControlConfig"]["Name"]

    def test_home_region_names_are_unchanged(self, home_template):
        assert self._role_names(home_template) == {
            "AgentCoreRuntime-agentcore-workflow-test-shared",
            "AgentCoreRuntime-agentcore-workflow-test-mcp-shared",
        }
        assert self._rhp_name(home_template) == "agentcore-workflow-test-security-headers"

    def test_other_region_qualifies_the_shared_runtime_roles(self, other_template):
        assert self._role_names(other_template) == {
            f"AgentCoreRuntime-agentcore-workflow-test-{OTHER_REGION}-shared",
            f"AgentCoreRuntime-agentcore-workflow-test-{OTHER_REGION}-mcp-shared",
        }

    def test_other_region_qualifies_the_response_headers_policy(self, other_template):
        assert self._rhp_name(other_template) == f"agentcore-workflow-test-{OTHER_REGION}-security-headers"

    def test_origin_access_control_names_differ_across_regions(self, home_template, other_template):
        """CDK's generated OAC name embeds no region, so the second region must
        supply its own or the account-global name collides."""
        assert self._oac_name(home_template) != self._oac_name(other_template)
        assert OTHER_REGION in self._oac_name(other_template)

    def test_home_region_origin_access_control_logical_id_is_unchanged(self, home_template):
        """Pinning the CDK-generated construct path: introducing an explicit OAC
        in us-east-1 would replace the live one."""
        assert list(_resources(home_template, "AWS::CloudFront::OriginAccessControl")) == [
            "FrontendDistributionOrigin1S3OriginAccessControl51A3EFC6"
        ]

    def test_cloudfront_function_name_already_carries_the_region(self, home_template, other_template):
        """CDK auto-generates this one WITH the region, so we deliberately do not
        set it — asserted so a future CDK change that drops the region is caught."""
        home = _only(home_template, "AWS::CloudFront::Function")["Properties"]["Name"]
        other = _only(other_template, "AWS::CloudFront::Function")["Properties"]["Name"]
        assert HOME_REGION in home
        assert home != other

    def test_regional_namespaces_are_not_region_qualified(self, other_template):
        """Lambda/DynamoDB/state-machine names live in per-region namespaces.
        Adding the region there would be churn with no collision to fix."""
        fn_names = {
            r["Properties"]["FunctionName"]
            for r in _resources(other_template, "AWS::Lambda::Function").values()
            if r["Properties"].get("FunctionName")
        }
        assert "agentcore-workflow-test-deployment" in fn_names
        assert not any(OTHER_REGION in n for n in fn_names)

        table_names = {
            r["Properties"]["TableName"]
            for r in _resources(other_template, "AWS::DynamoDB::Table").values()
            if r["Properties"].get("TableName")
        }
        assert "agentcore-workflow-test-deployments" in table_names
        assert not any(OTHER_REGION in n for n in table_names)


def test_external_widget_cors_is_token_only_and_exposes_retry_after(other_template):
    policy = _only(other_template, "AWS::CloudFront::ResponseHeadersPolicy")
    cors = policy["Properties"]["ResponseHeadersPolicyConfig"]["CorsConfig"]
    assert cors["AccessControlAllowCredentials"] is False
    assert cors["AccessControlAllowOrigins"]["Items"] == ["*"]
    assert cors["AccessControlAllowMethods"]["Items"] == ["ALL"]
    assert "Authorization" in cors["AccessControlAllowHeaders"]["Items"]
    assert "Content-Type" in cors["AccessControlAllowHeaders"]["Items"]
    assert cors["AccessControlExposeHeaders"]["Items"] == ["Retry-After"]
    assert cors["OriginOverride"] is True


# ---------------------------------------------------------------
# Region threading
# ---------------------------------------------------------------


class TestRegionThreading:
    def test_lambdas_receive_the_deployment_region(self, other_template):
        for r in _resources(other_template, "AWS::Lambda::Function").values():
            env = r["Properties"].get("Environment", {}).get("Variables", {})
            if "APP_AWS_REGION" in env:
                assert env["APP_AWS_REGION"] == OTHER_REGION

    def test_tool_generator_model_is_a_profile_the_deployment_region_has(self, other_template):
        """The tool generator's inference profile must exist in the deployment Region.

        A geography profile of another geography does not: a ``us.`` id in an EU
        Region fails on every invoke. The Region's own geography prefix (``eu.``
        here) is right, and so is ``global.``, which is not tied to one geography.
        """
        models = {
            r["Properties"]["Environment"]["Variables"]["TOOL_GENERATOR_MODEL_ID"]
            for r in _resources(other_template, "AWS::Lambda::Function").values()
            if "TOOL_GENERATOR_MODEL_ID" in r["Properties"].get("Environment", {}).get("Variables", {})
        }
        assert models
        assert all(m.startswith(("eu.", "global.")) for m in models), models

    def test_csp_names_the_deployment_regions_cognito_endpoint(self, other_template):
        rhp = _only(other_template, "AWS::CloudFront::ResponseHeadersPolicy")
        csp = rhp["Properties"]["ResponseHeadersPolicyConfig"]["SecurityHeadersConfig"]["ContentSecurityPolicy"][
            "ContentSecurityPolicy"
        ]
        parts = csp["Fn::Join"][1] if isinstance(csp, dict) else [csp]
        static_csp = "".join(part for part in parts if isinstance(part, str))
        assert f"https://cognito-idp.{OTHER_REGION}.amazonaws.com" in static_csp
        assert f"cognito-idp.{HOME_REGION}.amazonaws.com" not in static_csp


# ---------------------------------------------------------------
# Optional regional services — permissions follow availability
# ---------------------------------------------------------------


def _all_iam_actions(template: dict) -> set[str]:
    actions: set[str] = set()
    for resource in template["Resources"].values():
        documents: list[dict] = []
        if resource["Type"] == "AWS::IAM::Policy":
            documents.append(resource["Properties"]["PolicyDocument"])
        if resource["Type"] == "AWS::IAM::Role":
            documents.extend(policy["PolicyDocument"] for policy in resource["Properties"].get("Policies", []))
        for document in documents:
            for statement in document.get("Statement", []):
                raw = statement.get("Action", [])
                actions.update([raw] if isinstance(raw, str) else raw)
    return actions


class TestOptionalRegionalServicePermissions:
    def test_the_reviewed_agent_registry_region_set_is_exact(self):
        assert AWS_AGENT_REGISTRY_SUPPORTED_REGIONS == {
            "ap-northeast-1",
            "ap-southeast-2",
            "ca-central-1",
            "eu-central-1",
            "eu-west-1",
            "eu-west-2",
            "us-east-1",
            "us-east-2",
            "us-west-2",
        }

    def test_supported_region_retains_agent_registry_permissions(self, home_template):
        actions = _all_iam_actions(home_template)
        assert "agent-registry:GetRegistry" in actions
        assert "agent-registry:CreateRegistryRecord" in actions

    def test_reduced_region_has_no_agent_registry_permissions(self, other_template):
        actions = _all_iam_actions(other_template)
        assert not any(action.startswith("agent-registry:") for action in actions)
