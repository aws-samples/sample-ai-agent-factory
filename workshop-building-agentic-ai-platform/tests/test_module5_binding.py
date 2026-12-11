import importlib.util
from pathlib import Path

import pytest

spec = importlib.util.spec_from_file_location(
    "module5_binding", Path(__file__).parents[1] / "scripts/module5_binding.py"
)
binding = importlib.util.module_from_spec(spec)
spec.loader.exec_module(binding)
ACCOUNT, REGION = "111122223333", "us-west-2"


class Cfn:
    def describe_stacks(self, **kwargs):
        assert kwargs == {"StackName": "workshop-agentcore-stack"}
        return {"Stacks": [{
            "StackId": f"arn:aws:cloudformation:{REGION}:{ACCOUNT}:stack/workshop-agentcore-stack/id",
            "StackStatus": "UPDATE_COMPLETE",
            "Outputs": [{"OutputKey": "OmniDomainId", "OutputValue": "current-domain"},
                        {"OutputKey": "OmniSpaceId", "OutputValue": "current-space"}],
        }]}


class Omni:
    def __init__(self, **override):
        self.override = override

    def get_domain(self, **kwargs):
        assert kwargs == {"domainId": "current-domain"}
        return {"domain": {"domainId": "current-domain", "domainArn": "current-arn", "region": REGION}}

    def get_space(self, **kwargs):
        assert kwargs == {"spaceId": "current-space"}
        return {"space": {"spaceId": "current-space", "domainArn": "current-arn",
                          "ownerAccountId": ACCOUNT, "region": REGION, **self.override}}

    def list_domains(self, **kwargs):
        raise AssertionError("Unrelated domain inventory must never determine the selection")


def test_current_stack_outputs_bind_the_exact_owned_space():
    assert binding.current_omni_space(Omni(), Cfn(), account=ACCOUNT, region=REGION)[1]["spaceId"] == "current-space"


@pytest.mark.parametrize("override", [
    {"domainArn": "unrelated-domain"}, {"ownerAccountId": "444455556666"},
    {"region": "us-east-1"}, {"spaceId": "unrelated-space"},
])
def test_stale_or_foreign_space_fails_closed(override):
    with pytest.raises(RuntimeError, match="binding mismatch"):
        binding.current_omni_space(Omni(**override), Cfn(), account=ACCOUNT, region=REGION)


class FastCfn:
    def __init__(self, account=ACCOUNT, region=REGION):
        self.account, self.region = account, region

    def describe_stacks(self, **kwargs):
        assert kwargs == {"StackName": "FAST-stack"}
        return {"Stacks": [{"StackId": f"arn:aws:cloudformation:{self.region}:{self.account}:stack/FAST-stack/current",
                            "StackStatus": "CREATE_COMPLETE", "Outputs": [{"OutputKey": "RuntimeArn", "OutputValue":
                                f"arn:aws:bedrock-agentcore:{self.region}:{self.account}:runtime/FAST_stack_FASTAgent-current"}]}]}


class Parameters:
    def __init__(self, stale=False):
        self.stale = stale

    def get_parameter(self, **kwargs):
        assert kwargs == {"Name": "/FAST-stack/runtime-arn"}
        return {"Parameter": {"Value": f"arn:aws:bedrock-agentcore:{REGION}:{ACCOUNT}:runtime/FAST_stack_FASTAgent-" +
                              ("old" if self.stale else "current")}}


def test_current_runtime_selects_exact_new_group_despite_old_fast_groups():
    arn, group = binding.current_fast_runtime(FastCfn(), Parameters(), account=ACCOUNT, region=REGION)
    assert arn.endswith("-current") and group.endswith("FAST_stack_FASTAgent-current-DEFAULT")


@pytest.mark.parametrize("cfn,parameters", [(FastCfn(account="444455556666"), Parameters()),
                                           (FastCfn(region="us-east-1"), Parameters()),
                                           (FastCfn(), Parameters(stale=True))])
def test_foreign_stack_or_stale_runtime_pointer_cannot_select_old_telemetry(cfn, parameters):
    with pytest.raises(RuntimeError):
        binding.current_fast_runtime(cfn, parameters, account=ACCOUNT, region=REGION)


def evaluation(**override):
    return {"onlineEvaluationConfigId": "old-id", "evaluationExecutionRoleArn": "current-role",
            "dataSourceConfig": {"cloudWatchLogs": {"logGroupNames": ["current-runtime", "aws/spans"],
                                                      "serviceNames": ["current-service"]}},
            "status": "ACTIVE", "executionStatus": "ENABLED", **override}


def require(config):
    return binding.require_matching_online_evaluation(config, role_arn="current-role",
                                                       log_groups=["aws/spans", "current-runtime"],
                                                       service_names=["current-service"])


def test_matching_evaluation_is_reused_without_mutating_its_history():
    config = evaluation()
    assert require(config) is config


@pytest.mark.parametrize("override", [{"status": "ERROR"}, {"executionStatus": "DISABLED"},
    {"evaluationExecutionRoleArn": "old-role"},
    {"dataSourceConfig": {"cloudWatchLogs": {"logGroupNames": ["aws/spans", "old-runtime"], "serviceNames": ["current-service"]}}},
    {"dataSourceConfig": {"cloudWatchLogs": {"logGroupNames": ["aws/spans", "current-runtime"], "serviceNames": ["old-service"]}}}])
def test_old_failed_or_foreign_config_cannot_count_as_current_evaluation(override):
    with pytest.raises(RuntimeError, match="old-id"):
        require(evaluation(**override))


@pytest.mark.parametrize("name", ["", "1leading", "unsafe'name", "a" * 49, None, "with-dash"])
def test_invalid_config_name_fails_before_service_selection_or_creation(name):
    with pytest.raises(ValueError):
        binding.online_evaluation_name(name)


def test_exact_service_name_grammar_accepts_owned_custom_name():
    assert binding.online_evaluation_name("workshop_travel_agent_26_owned") == "workshop_travel_agent_26_owned"
