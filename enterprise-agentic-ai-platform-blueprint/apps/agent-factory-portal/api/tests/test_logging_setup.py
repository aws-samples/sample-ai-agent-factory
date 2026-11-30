# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0
"""The log level of the portal's functions: ``PORTAL_LOG_LEVEL`` for the portal's own lines, never DEBUG for the SDK."""

from __future__ import annotations

import logging
from pathlib import Path

import pytest

from portal_api.actions import app as actions_app
from portal_api.app import create_app
from portal_api.logging_setup import SDK_LOGGERS, set_log_level

ROOT = Path(__file__).resolve().parent.parent
# What the SDK writes at DEBUG: the request it sends and the response it parsed, whole.
WIRE_LOGGERS = ("botocore.endpoint", "botocore.parsers", "botocore.auth", "boto3.resources", "urllib3.connectionpool")


@pytest.fixture
def levels():
    """Every level this module changes is put back."""
    names = ("", *SDK_LOGGERS)
    before = {name: logging.getLogger(name).level for name in names}
    yield
    for name, level in before.items():
        logging.getLogger(name).setLevel(level)


def test_debug_is_for_the_portals_own_lines_and_never_for_the_sdk(monkeypatch, levels):
    monkeypatch.setenv("PORTAL_LOG_LEVEL", "DEBUG")
    set_log_level()
    assert logging.getLogger().level == logging.DEBUG
    assert logging.getLogger("portal_api.actions.release_flow").isEnabledFor(logging.DEBUG)
    for name in (*SDK_LOGGERS, *WIRE_LOGGERS):
        logger = logging.getLogger(name)
        assert not logger.isEnabledFor(logging.DEBUG) and logger.isEnabledFor(logging.INFO), name
    # Twin: at any other level the SDK's loggers follow the portal's.
    for level, own in (("INFO", logging.INFO), ("WARNING", logging.WARNING)):
        monkeypatch.setenv("PORTAL_LOG_LEVEL", level)
        set_log_level()
        assert logging.getLogger().level == own
        for name in SDK_LOGGERS:
            assert logging.getLogger(name).level == logging.NOTSET
            assert logging.getLogger(name).getEffectiveLevel() == own
    monkeypatch.delenv("PORTAL_LOG_LEVEL")
    set_log_level()
    assert logging.getLogger().level == logging.INFO


def test_a_value_that_is_no_level_stops_the_function_as_before(monkeypatch, levels):
    monkeypatch.setenv("PORTAL_LOG_LEVEL", "LOUD")
    with pytest.raises(ValueError):
        set_log_level()


@pytest.mark.parametrize("make", [create_app, lambda: actions_app.create_action_app("release-approver")])
def test_an_application_that_is_run_at_debug_keeps_the_sdk_at_info(monkeypatch, levels, make):
    """The state of a pipeline holds the token of an approval. The SDK would write that answer whole at DEBUG."""
    monkeypatch.setenv("PORTAL_LOG_LEVEL", "DEBUG")
    make()
    assert logging.getLogger().level == logging.DEBUG
    assert not logging.getLogger("botocore.parsers").isEnabledFor(logging.DEBUG)
    assert not logging.getLogger("botocore.endpoint").isEnabledFor(logging.DEBUG)


def test_every_function_sets_its_level_in_the_one_place():
    sources = [*ROOT.glob("*_handler.py"), ROOT / "handler.py", *(ROOT / "portal_api").rglob("*.py")]
    where = sorted(str(path.relative_to(ROOT)) for path in sources if ".setLevel(" in path.read_text())
    assert where == ["portal_api/logging_setup.py"]
    # The three functions that are no web application call it themselves; the others through their application.
    for name in ("authorizer_handler.py", "cost_handler.py", "sweep_handler.py"):
        assert "set_log_level()" in (ROOT / name).read_text(), name
    for name in ("portal_api/app.py", "portal_api/actions/app.py"):
        assert "set_log_level()" in (ROOT / name).read_text(), name
    for name in ("handler.py", "registrar_handler.py", "approver_handler.py", "containment_handler.py"):
        assert "create_app()" in (ROOT / name).read_text() or "create_action_app(" in (ROOT / name).read_text()
    assert "create_action_app(" in (ROOT / "release_approver_handler.py").read_text()
