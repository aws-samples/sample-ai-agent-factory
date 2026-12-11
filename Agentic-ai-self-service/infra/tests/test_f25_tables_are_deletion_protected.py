"""Persistent tables are protected even in dev; only explicit fixtures opt out."""

from __future__ import annotations

import os

import aws_cdk as cdk
import pytest
from aws_cdk.assertions import Template
from stacks.platform_stack import PlatformStack

TABLE = "AWS::DynamoDB::Table"


def _tables(environment_name: str, *, disposable_tables: bool = False) -> dict[str, dict]:
    os.environ.pop("AGENTCORE_ALLOW_DESTROY", None)
    app = cdk.App()
    stack = PlatformStack(
        app,
        f"F25Protect{environment_name.title()}",
        environment_name=environment_name,
        project_name="acf",
        env=cdk.Environment(region="us-east-1", account="123456789012"),
        disposable_tables=disposable_tables,
    )
    res = Template.from_stack(stack).to_json()["Resources"]
    return {lid: r for lid, r in res.items() if r["Type"] == TABLE}


@pytest.fixture(scope="module")
def prod_like() -> dict[str, dict]:
    return _tables("p0925")  # not in platform_stack's _destroy_envs, like the review's stack


@pytest.fixture(scope="module")
def destroy_env() -> dict[str, dict]:
    return _tables("dev", disposable_tables=True)


@pytest.fixture(scope="module")
def persistent_dev() -> dict[str, dict]:
    return _tables("dev")


def test_the_walk_finds_the_tables(prod_like, destroy_env):
    assert len(prod_like) >= 15 and set(prod_like) == set(destroy_env), (len(prod_like), len(destroy_env))


def test_every_table_in_a_prod_like_env_is_deletion_protected(prod_like):
    """The assertion that fails on the pre-fix tree."""
    for lid, res in prod_like.items():
        assert res["Properties"].get("DeletionProtectionEnabled") is True, lid
        assert res.get("DeletionPolicy") == "RetainExceptOnCreate", (lid, res.get("DeletionPolicy"))


def test_destroy_envs_stay_destroyable(destroy_env):
    for lid, res in destroy_env.items():
        assert res["Properties"].get("DeletionProtectionEnabled") is not True, lid
        assert res.get("DeletionPolicy") == "Delete", (lid, res.get("DeletionPolicy"))


def test_dev_name_does_not_disable_persistent_protection(persistent_dev):
    for lid, resource in persistent_dev.items():
        assert resource["Properties"]["DeletionProtectionEnabled"] is True, lid
        assert resource["DeletionPolicy"] == "RetainExceptOnCreate", lid
        assert resource["UpdateReplacePolicy"] == "Retain", lid


def test_disposable_opt_in_is_refused_for_prod():
    with pytest.raises(ValueError, match="restricted"):
        _tables("production", disposable_tables=True)
