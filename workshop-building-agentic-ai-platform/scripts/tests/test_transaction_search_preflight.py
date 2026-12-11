# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0
"""Preserve existing account settings and keep stack-owned configuration managed."""
import json
import os
from pathlib import Path
import subprocess
import sys

import pytest
import yaml

from test_public_origin_bpa import CfnLoader

ROOT = Path(__file__).resolve().parents[2]


@pytest.mark.parametrize("destination,status,resource,expected", [
    ("CloudWatchLogs", "ACTIVE", "absent", "false"),
    ("XRay", "ACTIVE", "absent", "true"),
    ("CloudWatchLogs", "ACTIVE", "owned", "true"),
    ("CloudWatchLogs", "PENDING", "owned", "true"),
    ("CloudWatchLogs", "ACTIVE", "failed_without_id", "false"),
    ("CloudWatchLogs", "PENDING", "absent", None),
    ("XRay", "PENDING", "absent", None),
    ("Unknown", "ACTIVE", "absent", None),
    ("XRay", "ACTIVE", "owned", None),
    ("CloudWatchLogs", "ACTIVE", "wrong_account", None),
    ("CloudWatchLogs", "ACTIVE", "wrong_type", None),
    ("CloudWatchLogs", "ACTIVE", "unreadable", None),
    ("CloudWatchLogs", "ACTIVE", "unrelated_validation_error", None),
    ("unreadable", "ACTIVE", "absent", None),
])
def test_selection_is_read_only_and_fails_closed(tmp_path, destination, status, resource, expected):
    binaries = tmp_path / "bin"
    binaries.mkdir()
    trace = tmp_path / "calls.jsonl"
    mock = binaries / "aws"
    mock.write_text(f"""#!{sys.executable}
import json, os, sys
args=sys.argv[1:]
with open(os.environ['TS_TEST_TRACE'], 'a') as log:
    log.write(json.dumps(args)+'\\n')
if args[:2] == ['xray', 'get-trace-segment-destination']:
    if os.environ['TS_TEST_DESTINATION']=='unreadable':
        sys.exit('AccessDeniedException')
    print(os.environ['TS_TEST_DESTINATION']+'\\t'+os.environ['TS_TEST_STATUS'])
elif args[:2] == ['cloudformation', 'describe-stack-resource']:
    resource=os.environ['TS_TEST_RESOURCE']
    if resource=='absent':
        sys.exit('An error occurred (ValidationError) when calling the DescribeStackResource operation: Stack with id workshop-agentcore-stack does not exist')
    if resource=='unreadable':
        sys.exit('AccessDeniedException: failed to read resource')
    if resource=='unrelated_validation_error':
        sys.exit('An error occurred (ValidationError) when calling the DescribeStackResource operation: Token for other-resource does not exist')
    account='999999999999' if resource=='wrong_account' else '123456789012'
    kind='AWS::SSM::Parameter' if resource=='wrong_type' else 'AWS::XRay::TransactionSearchConfig'
    state='CREATE_FAILED' if resource=='failed_without_id' else 'CREATE_COMPLETE'
    physical='None' if resource=='failed_without_id' else 'us-west-2'
    print('\\t'.join([f'arn:aws:cloudformation:us-west-2:{{account}}:stack/workshop-agentcore-stack/uuid',kind,state,physical]))
else:
    sys.exit('Unexpected AWS mutation: '+repr(args))
""")
    mock.chmod(0o700)
    environment = {k: v for k, v in os.environ.items() if not k.startswith("AWS_")}
    environment.update(
        PATH=f"{binaries}:{os.environ['PATH']}",
        TS_TEST_TRACE=str(trace),
        TS_TEST_DESTINATION=destination,
        TS_TEST_STATUS=status,
        TS_TEST_RESOURCE=resource,
    )
    result = subprocess.run(
        ["bash", "-c", 'source "$1"; workshop_transaction_search_mode us-west-2 123456789012',
         "test", str(ROOT / "scripts/transaction-search-preflight.sh")],
        env=environment, text=True, capture_output=True,
    )
    if expected is None:
        assert result.returncode != 0
        assert "ERROR:" in result.stderr
        assert result.stdout == ""
    else:
        assert result.returncode == 0, result.stderr
        assert result.stdout.strip() == expected
    calls = [json.loads(line) for line in trace.read_text().splitlines()]
    assert calls
    assert all(call[:2] in [
        ["xray", "get-trace-segment-destination"],
        ["cloudformation", "describe-stack-resource"],
    ] for call in calls)


def test_unmanaged_configuration_is_not_a_dependency_of_the_space():
    template = yaml.load(
        (ROOT / "static/cfn/agentcore/workshop-agentcore-stack.yaml").read_text(),
        Loader=CfnLoader,
    )
    assert template["Parameters"]["ManageTransactionSearch"]["Default"] == "true"
    assert template["Parameters"]["ManageTransactionSearch"]["AllowedValues"] == ["true", "false"]
    assert template["Conditions"]["CreateTransactionSearchConfig"] == {
        "Equals": [{"Ref": "ManageTransactionSearch"}, "true"]
    }
    assert template["Resources"]["TransactionSearchConfig"]["Condition"] == "CreateTransactionSearchConfig"
    assert template["Resources"]["OmniSpace"]["DependsOn"] == "TransactionSearchLogsPolicy"
