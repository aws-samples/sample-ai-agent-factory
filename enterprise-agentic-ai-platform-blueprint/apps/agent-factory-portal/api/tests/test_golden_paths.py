# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0
"""The golden-path catalog: the manifest's contract, the support rules, the adoption counts and the route.

1. The rules are pure: a version's status on a given day, an agent's support
   class, the adoption figures.
2. The manifest: what the reader accepts and refuses, and that its JSON Schema
   says the same, except for the few things a schema cannot state.
3. The file: where it is looked for, what a missing or broken one gives, and
   that it is read once.
4. The service and the route: the catalog with its counts for the caller's
   scope, the support class on every agent, the export, and what happens when
   the catalog cannot be read. Every refusal has an answer that is given
   beside it.
5. ``build.sh`` puts the catalog in the package and refuses one that is invalid.
"""

from __future__ import annotations

import copy
import csv
import datetime as dt
import io
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
from botocore.exceptions import ClientError

from portal_api import export, golden_paths
from portal_api.config import ConfigError
from portal_api.golden_paths import (
    DEPRECATED,
    NOT_DECLARED,
    NOT_IN_CATALOG,
    NOT_RELEASED,
    SUPPORTED,
    UNSUPPORTED,
    Declaration,
    catalog_view,
    classify,
    days_left,
    declared,
    parse_catalog,
    support_status,
)
from portal_api.service import ADOPTION_INCOMPLETE, MAX_MY_AGENTS, MY_AGENTS_NOTE
from tests import read_scope_world as w
from tests import schema_check
from tests.conftest import GOLDEN_PATHS_FIXTURE, ORPHAN_RUNTIME_ARN, agent_record, runtime_bundle, tool_record
from tests.read_scope_world import World
from tests.test_api import PLATFORM_CLAIMS, event, raw
from tests.test_inventory import Backend

ROOT = Path(__file__).resolve().parent.parent
REAL_CATALOG_FILE = golden_paths.catalog_file  # taken before any test replaces it
SCHEMA = schema_check.load("golden-paths-1.0.json")
DAY = dt.date(2026, 6, 15)  # "today" for the pure rules


def version(number: str = "1.0.0", released: str = "2026-01-15", **more: Any) -> dict[str, Any]:
    return {"version": number, "released": released, **more}


def path(name: str = "agenticai-task-agent", *versions: dict[str, Any], **more: Any) -> dict[str, Any]:
    return {
        "name": name,
        "title": "Task agent",
        "framework": "strands",
        "kind": "task",
        "bestFit": "Deterministic business task",
        "directory": f"blueprints/{name}",
        "versions": list(versions) or [version()],
        **more,
    }


def document(*paths: dict[str, Any]) -> dict[str, Any]:
    return {"schema": "agenticai.golden-paths/1.0", "paths": list(paths)}


def catalog(*paths: dict[str, Any]) -> golden_paths.Catalog:
    return parse_catalog(document(*paths))


# --- 1. the rules -------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("fields", "status", "left"),
    [
        ({}, SUPPORTED, None),  # no end of support published
        ({"supportedUntil": None}, SUPPORTED, None),
        ({"supportedUntil": "2026-06-16"}, SUPPORTED, 1),  # ends tomorrow
        ({"supportedUntil": "2026-06-15"}, SUPPORTED, 0),  # its last day is still supported
        ({"supportedUntil": "2026-06-14"}, UNSUPPORTED, None),  # ended yesterday
        ({"supportedUntil": "2027-06-15"}, SUPPORTED, 365),
        ({"deprecated": True}, DEPRECATED, None),
        ({"deprecated": True, "supportedUntil": "2026-06-16"}, DEPRECATED, 1),
        ({"deprecated": True, "supportedUntil": "2026-06-15"}, DEPRECATED, 0),
        ({"deprecated": True, "supportedUntil": "2026-06-14"}, UNSUPPORTED, None),  # the end wins over the flag
        ({"deprecated": False, "supportedUntil": "2026-06-14"}, UNSUPPORTED, None),
    ],
)
def test_the_status_of_a_version_on_a_day(fields, status, left):
    (listed,) = catalog(path("agenticai-task-agent", version(**fields))).paths[0].versions
    assert (support_status(listed, DAY), days_left(listed, DAY)) == (status, left)


VERSIONS_OUT_OF_ORDER = (
    version("1.0.0", "2026-01-01"),
    version("1.1.0", "2026-03-01"),
    version("1.0.1", "2026-02-01"),
)


def test_the_latest_version_is_the_one_released_last_wherever_it_is_listed():
    listed = catalog(path("agenticai-task-agent", *VERSIONS_OUT_OF_ORDER)).paths[0]
    assert listed.latest(DAY).version == "1.1.0"
    # The answer flags that one, in the place it is listed.
    shown = catalog_view(parse_catalog(document(path("agenticai-task-agent", *VERSIONS_OUT_OF_ORDER))), [], DAY)
    assert [(v["version"], v["latest"]) for v in shown["paths"][0]["versions"]] == [
        ("1.0.0", False),
        ("1.1.0", True),
        ("1.0.1", False),
    ]
    # Of two released on one day, the one listed later.
    tied = catalog(path("agenticai-task-agent", version("2.0.0", "2026-03-01"), version("2.0.1", "2026-03-01")))
    assert tied.paths[0].latest(DAY).version == "2.0.1"
    assert catalog(path()).paths[0].latest(DAY).version == "1.0.0"
    # Exactly one version of a path is the latest, also when the newest one is past its end of support.
    view = catalog_view(
        catalog(
            path(
                "agenticai-task-agent",
                version("1.0.0", "2026-01-01"),
                version("2.0.0", "2026-03-01", supportedUntil="2026-04-01"),
            )
        ),
        [],
        DAY,
    )
    assert [(v["version"], v["latest"], v["status"]) for v in view["paths"][0]["versions"]] == [
        ("1.0.0", False, SUPPORTED),
        ("2.0.0", True, UNSUPPORTED),
    ]


# GOLDEN-1: a version whose release date is ahead.

TODAY = dt.date(2026, 11, 29)
ANNOUNCING = catalog(
    path(
        "agenticai-task-agent",
        version("1.1.0", "2026-09-01"),
        version("2.0.0", "2027-03-01", supportedUntil="2028-03-01"),  # announced for a later day
    )
)


def test_a_version_that_is_announced_for_a_later_day_is_not_released_and_is_never_the_latest():
    """GOLDEN-1. It was reported as supported and as the latest, so both forms offered it first."""
    task = ANNOUNCING.paths[0]
    announced, released = task.version("2.0.0"), task.version("1.1.0")
    assert (support_status(announced, TODAY), days_left(announced, TODAY)) == (NOT_RELEASED, None)
    assert task.latest(TODAY) is released
    view = catalog_view(ANNOUNCING, [], TODAY)
    assert [(v["version"], v["status"], v["latest"], v["days_left"]) for v in view["paths"][0]["versions"]] == [
        ("1.1.0", "supported", True, None),
        ("2.0.0", "not_released", False, None),
    ]
    assert NOT_RELEASED == "not_released" and NOT_RELEASED in golden_paths.VERSION_STATUSES
    # Twin: from its release day on it is a released version, and the latest.
    for day, status, latest, left in (
        (dt.date(2027, 2, 28), NOT_RELEASED, "1.1.0", None),  # the day before
        (dt.date(2027, 3, 1), SUPPORTED, "2.0.0", 366),  # its release day
        (dt.date(2027, 3, 2), SUPPORTED, "2.0.0", 365),
        (dt.date(2028, 3, 1), SUPPORTED, "2.0.0", 0),
        (dt.date(2028, 3, 2), UNSUPPORTED, "2.0.0", None),
    ):
        assert (support_status(announced, day), days_left(announced, day)) == (status, left), day
        assert task.latest(day).version == latest, day
    # Whatever else the catalog says of it, it is not there yet.
    flagged = catalog(path("agenticai-task-agent", version("2.0.0", "2027-03-01", deprecated=True)))
    (only,) = flagged.paths[0].versions
    assert (support_status(only, TODAY), support_status(only, dt.date(2027, 3, 1))) == (NOT_RELEASED, DEPRECATED)
    # A path of which every version is announced for later has no latest version at all.
    assert flagged.paths[0].latest(TODAY) is None
    shown = catalog_view(flagged, [], TODAY)
    assert [(v["status"], v["latest"]) for v in shown["paths"][0]["versions"]] == [("not_released", False)]
    # Of two versions, the one released last by today is the latest, however many are announced.
    several = catalog(
        path(
            "agenticai-task-agent",
            version("3.0.0", "2027-06-01"),
            version("1.0.0", "2026-01-01"),
            version("2.0.0", "2027-03-01"),
            version("1.1.0", "2026-09-01"),
        )
    )
    assert several.paths[0].latest(TODAY).version == "1.1.0"
    assert sum(v["latest"] for v in catalog_view(several, [], TODAY)["paths"][0]["versions"]) == 1


def test_an_agent_that_declares_a_version_that_is_not_released_is_not_on_a_supported_version():
    """GOLDEN-1. It counted as adopted: on a supported version, of a version nobody can run yet."""
    task = "agenticai-task-agent"
    ahead, current = {"name": task, "version": "2.0.0"}, {"name": task, "version": "1.1.0"}
    assert classify(ahead, ANNOUNCING, TODAY) == NOT_RELEASED and NOT_RELEASED in golden_paths.SUPPORT_CLASSES
    view = catalog_view(ANNOUNCING, agents(ahead, current, None), TODAY)
    assert view["adoption"] == {
        "agents_total": 3,
        "by_class": {
            "supported": 1,
            "deprecated": 0,
            "unsupported": 0,
            "not_released": 1,
            "not_in_catalog": 0,
            "not_declared": 1,
        },
        "on_supported_version": 1,
        "share_of_all_pct": 33.3,
        "share_of_declared_pct": 50.0,
        # It is in the catalog: it is not named among what the catalog does not list.
        "not_in_catalog": [],
    }
    # The version's row still says how many agents declare it.
    assert [(v["version"], v["agents"]) for v in view["paths"][0]["versions"]] == [("1.1.0", 1), ("2.0.0", 1)]
    assert sum(view["adoption"]["by_class"].values()) == view["adoption"]["agents_total"]
    # Twin: on the release day the same agent is on a supported version.
    assert classify(ahead, ANNOUNCING, dt.date(2027, 3, 1)) == SUPPORTED
    later = catalog_view(ANNOUNCING, agents(ahead, current, None), dt.date(2027, 3, 1))
    assert (later["adoption"]["on_supported_version"], later["adoption"]["by_class"]["not_released"]) == (2, 0)


@pytest.mark.parametrize(
    ("stated", "expected"),
    [
        (None, None),
        ({}, None),
        ({"name": "", "version": ""}, None),
        ({"name": "  ", "version": None}, None),
        ("agenticai-task-agent", None),  # not a document
        ({"name": "agenticai-task-agent", "version": "1.0.0"}, ("agenticai-task-agent", "1.0.0")),
        ({"name": " agenticai-task-agent ", "version": " 1.0.0\n"}, ("agenticai-task-agent", "1.0.0")),
        ({"name": "agenticai-task-agent"}, ("agenticai-task-agent", "")),  # a record that names only one part
        ({"version": "1.0.0"}, ("", "1.0.0")),
    ],
)
def test_what_a_registration_declares(stated, expected):
    assert declared(stated) == expected


RULES = catalog(
    path(
        "agenticai-task-agent",
        version("1.0.0", "2025-01-01", supportedUntil="2026-06-14"),
        version("1.1.0", "2025-09-01", supportedUntil="2026-12-31", deprecated=True),
        version("2.0.0", "2026-05-01"),
    ),
    path("agenticai-chatbot-agent", version("1.0.0", "2026-02-01", supportedUntil="2026-06-15")),
)


@pytest.mark.parametrize(
    ("stated", "expected"),
    [
        ({"name": "agenticai-task-agent", "version": "2.0.0"}, SUPPORTED),
        ({"name": "agenticai-chatbot-agent", "version": "1.0.0"}, SUPPORTED),  # on its last day
        ({"name": "agenticai-task-agent", "version": "1.1.0"}, DEPRECATED),
        ({"name": "agenticai-task-agent", "version": "1.0.0"}, UNSUPPORTED),
        ({"name": "agenticai-task-agent", "version": "9.9.9"}, NOT_IN_CATALOG),  # the version is not listed
        ({"name": "agenticai-chatbot-agent", "version": "2.0.0"}, NOT_IN_CATALOG),  # listed for another path only
        ({"name": "home-grown", "version": "1.0.0"}, NOT_IN_CATALOG),  # the name is not listed
        ({"name": "Agenticai-Task-Agent", "version": "2.0.0"}, NOT_IN_CATALOG),  # compared letter for letter
        ({"name": "agenticai-task-agent", "version": "v2.0.0"}, NOT_IN_CATALOG),
        ({"name": "agenticai-task-agent"}, NOT_IN_CATALOG),  # no version
        ({"version": "2.0.0"}, NOT_IN_CATALOG),  # no name
        ({"name": " agenticai-task-agent ", "version": "2.0.0 "}, SUPPORTED),  # space around it is not part of it
        (None, NOT_DECLARED),
        ({}, NOT_DECLARED),
        ({"name": "", "version": ""}, NOT_DECLARED),
    ],
)
def test_the_support_class_of_what_an_agent_declares(stated, expected):
    assert classify(stated, RULES, DAY) == expected
    assert expected in golden_paths.SUPPORT_CLASSES


def test_the_class_follows_the_day():
    stated = {"name": "agenticai-chatbot-agent", "version": "1.0.0"}
    assert classify(stated, RULES, dt.date(2026, 6, 15)) == SUPPORTED
    assert classify(stated, RULES, dt.date(2026, 6, 16)) == UNSUPPORTED


def agents(*stated: dict[str, str] | None) -> list[Declaration]:
    return [
        Declaration(agent_id=f"rec{index:09d}", name=f"agent-{index}", golden_path=s) for index, s in enumerate(stated)
    ]


def test_the_catalog_view_counts_one_agent_of_each_class():
    task, chat = "agenticai-task-agent", "agenticai-chatbot-agent"
    view = catalog_view(
        RULES,
        agents(
            {"name": task, "version": "2.0.0"},
            {"name": chat, "version": "1.0.0"},
            {"name": task, "version": "1.1.0"},
            {"name": task, "version": "1.0.0"},
            {"name": task, "version": "9.9.9"},
            {"name": "home-grown", "version": "1.0.0"},
            None,
            {},
        ),
        DAY,
    )
    assert view == {
        "paths": [
            {
                "name": task,
                "title": "Task agent",
                "framework": "strands",
                "kind": "task",
                "best_fit": "Deterministic business task",
                "directory": f"blueprints/{task}",
                "versions": [
                    {
                        "version": "1.0.0",
                        "released": "2025-01-01",
                        "supported_until": "2026-06-14",
                        "status": "unsupported",
                        "latest": False,
                        "days_left": None,
                        "notes": "",
                        "agents": 1,
                    },
                    {
                        "version": "1.1.0",
                        "released": "2025-09-01",
                        "supported_until": "2026-12-31",
                        "status": "deprecated",
                        "latest": False,
                        "days_left": 199,
                        "notes": "",
                        "agents": 1,
                    },
                    {
                        "version": "2.0.0",
                        "released": "2026-05-01",
                        "supported_until": None,
                        "status": "supported",
                        "latest": True,
                        "days_left": None,
                        "notes": "",
                        "agents": 1,
                    },
                ],
            },
            {
                "name": chat,
                "title": "Task agent",
                "framework": "strands",
                "kind": "task",
                "best_fit": "Deterministic business task",
                "directory": f"blueprints/{chat}",
                "versions": [
                    {
                        "version": "1.0.0",
                        "released": "2026-02-01",
                        "supported_until": "2026-06-15",
                        "status": "supported",
                        "latest": True,
                        "days_left": 0,
                        "notes": "",
                        "agents": 1,
                    }
                ],
            },
        ],
        "adoption": {
            "agents_total": 8,
            "by_class": {
                "supported": 2,
                "deprecated": 1,
                "unsupported": 1,
                "not_released": 0,
                "not_in_catalog": 2,
                "not_declared": 2,
            },
            "on_supported_version": 3,  # deprecated is still supported
            "share_of_all_pct": 37.5,  # 3 of 8
            "share_of_declared_pct": 50.0,  # 3 of the 6 that declare a golden path
            "not_in_catalog": [
                {"agent_id": "rec000000004", "name": "agent-4", "declared": {"name": task, "version": "9.9.9"}},
                {"agent_id": "rec000000005", "name": "agent-5", "declared": {"name": "home-grown", "version": "1.0.0"}},
            ],
        },
        "warnings": [],
    }


def test_with_no_agent_the_shares_are_null_and_never_zero_or_not_a_number():
    adoption = catalog_view(RULES, [], DAY)["adoption"]
    assert adoption == {
        "agents_total": 0,
        "by_class": dict.fromkeys(golden_paths.SUPPORT_CLASSES, 0),
        "on_supported_version": 0,
        "share_of_all_pct": None,
        "share_of_declared_pct": None,
        "not_in_catalog": [],
    }
    assert json.loads(json.dumps(adoption, allow_nan=False)) == adoption
    # Agents, and none of them declares a golden path: a share of nothing is still null, the other is 0.
    undeclared = catalog_view(RULES, agents(None, None, {}), DAY)["adoption"]
    assert (undeclared["agents_total"], undeclared["share_of_all_pct"], undeclared["share_of_declared_pct"]) == (
        3,
        0.0,
        None,
    )
    # Twin: one agent on a supported version gives both.
    one = catalog_view(RULES, agents({"name": "agenticai-task-agent", "version": "2.0.0"}, None, None), DAY)
    assert (one["adoption"]["share_of_all_pct"], one["adoption"]["share_of_declared_pct"]) == (33.3, 100.0)


def test_at_most_fifty_agents_outside_the_catalog_are_named_and_the_answer_says_so():
    outside = {"name": "home-grown", "version": "1.0.0"}
    fifty = catalog_view(RULES, agents(*[outside] * 50), DAY)
    assert len(fifty["adoption"]["not_in_catalog"]) == 50 and fifty["warnings"] == []
    more = catalog_view(RULES, agents(*[outside] * 53), DAY)
    assert len(more["adoption"]["not_in_catalog"]) == 50 == golden_paths.MAX_NOT_IN_CATALOG
    assert more["adoption"]["by_class"]["not_in_catalog"] == 53  # the count is whole
    assert more["warnings"] == [
        "53 agents declare a golden path or a version the catalog does not list. The first 50 are named."
    ]


# --- 2. the manifest: the reader and its schema say the same ------------------------------------------------

BASE = document(
    path(
        "agenticai-task-agent",
        version("1.0.0", "2026-01-15", supportedUntil="2027-01-15", deprecated=True, notes="Replaced by 1.1.0."),
        version("1.1.0", "2026-03-01", supportedUntil=None, deprecated=False, notes=""),
    ),
    path("agenticai-chatbot-agent", title="Chatbot agent", kind="chatbot", bestFit="Customer or employee conversation"),
)
FIRST = ("paths", 0)
V0 = ("paths", 0, "versions", 0)
MISSING = object()


def changed(base: Any, keys: tuple[Any, ...], value: Any) -> Any:
    """``base`` with the value at ``keys`` replaced, or removed for ``MISSING``. No keys: the document itself."""
    if not keys:
        return copy.deepcopy(value)
    result = copy.deepcopy(base)
    node = result
    for key in keys[:-1]:
        node = node[key]
    if value is MISSING:
        del node[keys[-1]]
    else:
        node[keys[-1]] = copy.deepcopy(value)
    return result


# (what is wrong, where, the value put there, the words of the refusal)
REFUSED_BY_BOTH = [
    ("the document is a list", (), [], "the document must be an object"),
    ("the document is text", (), "agenticai.golden-paths/1.0", "the document must be an object"),
    ("an unknown field", ("owner",), "platform", "the document has an unknown field: owner"),
    ("no schema", ("schema",), MISSING, "the document lacks a required field: schema"),
    ("no paths", ("paths",), MISSING, "the document lacks a required field: paths"),
    ("another schema", ("schema",), "agenticai.golden-paths/2.0", "schema must be agenticai.golden-paths/1.0"),
    ("a schema that is not text", ("schema",), 1, "schema must be agenticai.golden-paths/1.0"),
    ("paths is an object", ("paths",), {}, "paths must be a list of at most 100 golden paths"),
    ("101 paths", ("paths",), [path(f"p{i}") for i in range(101)], "paths must be a list of at most 100 golden paths"),
    ("a path that is text", FIRST, "agenticai-task-agent", "paths[0] must be an object"),
    ("an unknown path field", (*FIRST, "owner"), "platform", "paths[0] has an unknown field: owner"),
    *[
        (f"a path without {name}", (*FIRST, name), MISSING, f"paths[0] lacks a required field: {name}")
        for name in ("name", "title", "framework", "kind", "bestFit", "directory", "versions")
    ],
    ("an empty name", (*FIRST, "name"), "", "paths[0].name must match"),
    ("a name with a space", (*FIRST, "name"), "task agent", "paths[0].name must match"),
    ("a name that starts with a hyphen", (*FIRST, "name"), "-task", "paths[0].name must match"),
    ("a name of 129 characters", (*FIRST, "name"), "a" * 129, "paths[0].name must match"),
    ("a name with a letter outside ASCII", (*FIRST, "name"), "tâche", "paths[0].name must match"),
    ("a name that ends with a line feed", (*FIRST, "name"), "agenticai-task-agent\n", "paths[0].name must match"),
    ("a name that is a number", (*FIRST, "name"), 5, "paths[0].name must match"),
    ("an empty title", (*FIRST, "title"), "", "paths[0].title must be text of 1 to 128 characters"),
    ("a title of 129 characters", (*FIRST, "title"), "t" * 129, "paths[0].title must be text of 1 to 128 characters"),
    ("a title that is a number", (*FIRST, "title"), 7, "paths[0].title must be text of 1 to 128 characters"),
    ("an empty framework", (*FIRST, "framework"), "", "paths[0].framework must be text of 1 to 64 characters"),
    ("a framework of 65 characters", (*FIRST, "framework"), "f" * 65, "paths[0].framework must be text of 1 to 64"),
    ("no framework value", (*FIRST, "framework"), None, "paths[0].framework must be text of 1 to 64 characters"),
    ("a kind the CLI does not scaffold", (*FIRST, "kind"), "agent", "paths[0].kind must be one of task, chatbot"),
    ("a kind in another case", (*FIRST, "kind"), "Task", "paths[0].kind must be one of"),
    ("a kind that is a number", (*FIRST, "kind"), 3, "paths[0].kind must be one of"),
    ("a kind that is a list", (*FIRST, "kind"), ["task"], "paths[0].kind must be one of"),
    ("an empty best fit", (*FIRST, "bestFit"), "", "paths[0].bestFit must be text of 1 to 256 characters"),
    ("a best fit of 257 characters", (*FIRST, "bestFit"), "b" * 257, "paths[0].bestFit must be text of 1 to 256"),
    ("a best fit that is a list", (*FIRST, "bestFit"), [], "paths[0].bestFit must be text of 1 to 256 characters"),
    ("an empty directory", (*FIRST, "directory"), "", "paths[0].directory must match"),
    ("an absolute directory", (*FIRST, "directory"), "/blueprints/task", "paths[0].directory must match"),
    ("a directory with a backslash", (*FIRST, "directory"), "blueprints\\task", "paths[0].directory must match"),
    ("a directory that starts above", (*FIRST, "directory"), "../task", "paths[0].directory must match"),
    ("a directory of 257 characters", (*FIRST, "directory"), "d" * 257, "paths[0].directory must match"),
    ("a directory that is a number", (*FIRST, "directory"), 9, "paths[0].directory must match"),
    ("no version at all", (*FIRST, "versions"), [], "paths[0].versions must list 1 to 100 versions"),
    ("versions is an object", (*FIRST, "versions"), {}, "paths[0].versions must list 1 to 100 versions"),
    (
        "101 versions",
        (*FIRST, "versions"),
        [version(f"1.0.{i}") for i in range(101)],
        "paths[0].versions must list 1 to 100 versions",
    ),
    ("a version that is text", V0, "1.0.0", "paths[0].versions[0] must be an object"),
    (
        "an unknown version field",
        (*V0, "endOfLife"),
        "2027-01-01",
        "paths[0].versions[0] has an unknown field: endOfLife",
    ),
    ("a version without a number", (*V0, "version"), MISSING, "paths[0].versions[0] lacks a required field: version"),
    (
        "a version without a release",
        (*V0, "released"),
        MISSING,
        "paths[0].versions[0] lacks a required field: released",
    ),
    ("an empty version", (*V0, "version"), "", "paths[0].versions[0].version must match"),
    ("a version with a space", (*V0, "version"), "1.0 final", "paths[0].versions[0].version must match"),
    ("a version that starts with a plus", (*V0, "version"), "+1", "paths[0].versions[0].version must match"),
    ("a version of 65 characters", (*V0, "version"), "1" * 65, "paths[0].versions[0].version must match"),
    ("a version that is a number", (*V0, "version"), 1.0, "paths[0].versions[0].version must match"),
    ("a release with slashes", (*V0, "released"), "2026/01/15", "paths[0].versions[0].released must be a date written"),
    ("a release without hyphens", (*V0, "released"), "20260115", "paths[0].versions[0].released must be a date"),
    ("a release with one digit", (*V0, "released"), "2026-1-5", "paths[0].versions[0].released must be a date"),
    (
        "a release with a time",
        (*V0, "released"),
        "2026-01-15T00:00:00Z",
        "paths[0].versions[0].released must be a date",
    ),
    ("a release in digits of another script", (*V0, "released"), "٢٠٢٦-٠١-١٥", "paths[0].versions[0].released must be"),
    ("a release that is a number", (*V0, "released"), 20260115, "paths[0].versions[0].released must be a date"),
    ("no release value", (*V0, "released"), None, "paths[0].versions[0].released must be a date"),
    (
        "an end of support in words",
        (*V0, "supportedUntil"),
        "soon",
        "paths[0].versions[0].supportedUntil must be a date",
    ),
    ("an end of support that is a number", (*V0, "supportedUntil"), 5, "paths[0].versions[0].supportedUntil must be"),
    ("an end of support that is a flag", (*V0, "supportedUntil"), True, "paths[0].versions[0].supportedUntil must be"),
    ("deprecated in words", (*V0, "deprecated"), "true", "paths[0].versions[0].deprecated must be true or false"),
    ("deprecated as a number", (*V0, "deprecated"), 1, "paths[0].versions[0].deprecated must be true or false"),
    ("no deprecated value", (*V0, "deprecated"), None, "paths[0].versions[0].deprecated must be true or false"),
    ("notes of 501 characters", (*V0, "notes"), "n" * 501, "paths[0].versions[0].notes must be text of 0 to 500"),
    ("notes that are a number", (*V0, "notes"), 5, "paths[0].versions[0].notes must be text of 0 to 500 characters"),
    ("no notes value", (*V0, "notes"), None, "paths[0].versions[0].notes must be text of 0 to 500 characters"),
    ("a problem in the second path", ("paths", 1, "kind"), "bot", "paths[1].kind must be one of"),
    ("a problem in the second version", ("paths", 0, "versions", 1, "released"), "", "paths[0].versions[1].released"),
]

# What the reader refuses and a JSON Schema cannot state: (which of ``SCHEMA_CANNOT_SAY``, where, value, words).
REFUSED_BY_THE_READER_ALONE = [
    (
        "a date that is not a day of the calendar",
        (*V0, "released"),
        "2026-02-30",
        "paths[0].versions[0].released is not a day of the calendar",
    ),
    (
        "a date that is not a day of the calendar",
        (*V0, "released"),
        "2026-13-01",
        "paths[0].versions[0].released is not a day of the calendar",
    ),
    (
        "a date that is not a day of the calendar",
        (*V0, "supportedUntil"),
        "2027-02-29",  # 2027 is not a leap year
        "paths[0].versions[0].supportedUntil is not a day of the calendar",
    ),
    (
        "an end of support before the release date",
        (*V0, "supportedUntil"),
        "2026-01-14",
        "paths[0].versions[0].supportedUntil is before the release date",
    ),
    (
        "a golden path listed twice",
        ("paths", 1, "name"),
        "agenticai-task-agent",
        "paths lists the golden path agenticai-task-agent more than once",
    ),
    (
        "a version listed twice in one golden path",
        ("paths", 0, "versions", 1, "version"),
        "1.0.0",
        "paths[0].versions lists version 1.0.0 more than once",
    ),
    (
        "a directory that leaves the repository",
        (*FIRST, "directory"),
        "blueprints/../../etc",
        "paths[0].directory must not leave the repository",
    ),
    (
        "a directory that leaves the repository",
        (*FIRST, "directory"),
        "blueprints/..",
        "paths[0].directory must not leave the repository",
    ),
]

# The twins: each of these is accepted, by the reader and by the schema.
ACCEPTED = [
    ("as it is", (), BASE),
    ("no path at all", ("paths",), []),
    ("100 paths", ("paths",), [path(f"p{i}") for i in range(100)]),
    ("100 versions", (*FIRST, "versions"), [version(f"1.0.{i}") for i in range(100)]),
    ("a name of 128 characters", (*FIRST, "name"), "a" * 128),
    ("a name with capitals, a dot and an underscore", (*FIRST, "name"), "Acme_Agent.v2"),
    ("a name of one character", (*FIRST, "name"), "a"),
    ("a title of 128 characters", (*FIRST, "title"), "t" * 128),
    ("a title outside ASCII", (*FIRST, "title"), "Agent de tâches"),
    ("a framework of 64 characters", (*FIRST, "framework"), "f" * 64),
    ("a best fit of 256 characters", (*FIRST, "bestFit"), "b" * 256),
    ("a directory of 256 characters", (*FIRST, "directory"), "d" * 256),
    ("a directory with dots that are not a parent", (*FIRST, "directory"), "templates/agents/task.v1/..hidden"),
    ("the same version in two paths", ("paths", 1, "versions"), [version("1.0.0")]),
    ("a pre-release version", (*V0, "version"), "1.0.0-rc.1"),
    ("a version with build data", (*V0, "version"), "1.0.0+build.5"),
    ("a calendar version", (*V0, "version"), "2026.11"),
    ("a version of 64 characters", (*V0, "version"), "1" * 64),
    ("a leap day", (*V0, "released"), "2024-02-29"),
    ("no end of support field", (*V0, "supportedUntil"), MISSING),
    ("an end of support of null", (*V0, "supportedUntil"), None),
    ("an end of support on the release day", (*V0, "supportedUntil"), "2026-01-15"),
    ("no deprecated field", (*V0, "deprecated"), MISSING),
    ("no notes field", (*V0, "notes"), MISSING),
    ("notes of 500 characters", (*V0, "notes"), "n" * 500),
    ("only what is required", V0, version()),
]


def refused(manifest: Any) -> str | None:
    """The reader's refusal of a manifest, or ``None`` when it accepts it."""
    try:
        parse_catalog(manifest)
    except ConfigError as exc:
        return str(exc)
    return None


@pytest.mark.parametrize(("what", "keys", "value", "words"), REFUSED_BY_BOTH, ids=[c[0] for c in REFUSED_BY_BOTH])
def test_a_manifest_that_breaks_the_contract_is_refused_by_the_reader_and_by_the_schema(what, keys, value, words):
    broken = changed(BASE, keys, value)
    reason = refused(broken)
    assert reason is not None and reason.startswith(f"the golden-path catalog is invalid: {words}"), reason
    assert schema_check.accepts(SCHEMA, broken) is False
    # Twin: without the defect both accept it.
    assert refused(BASE) is None and schema_check.accepts(SCHEMA, BASE) is True


@pytest.mark.parametrize(
    ("kind", "keys", "value", "words"), REFUSED_BY_THE_READER_ALONE, ids=[c[3] for c in REFUSED_BY_THE_READER_ALONE]
)
def test_the_reader_also_refuses_what_a_schema_cannot_state(kind, keys, value, words):
    broken = changed(BASE, keys, value)
    assert refused(broken) == f"the golden-path catalog is invalid: {words}"
    assert schema_check.accepts(SCHEMA, broken) is True  # the schema has no way to say it


def test_what_the_schema_cannot_state_is_exactly_what_the_module_and_the_schema_say_it_is():
    assert {kind for kind, *_ in REFUSED_BY_THE_READER_ALONE} == set(golden_paths.SCHEMA_CANNOT_SAY)
    said = " ".join(SCHEMA["description"].split())
    for words in (
        "a date that is not a day of the calendar",
        "an end of support before the release date",
        "a golden path listed twice",
        "a version listed twice in one golden path",
        "a directory with a '..' segment",
    ):
        assert words in said


@pytest.mark.parametrize(("what", "keys", "value"), ACCEPTED, ids=[c[0] for c in ACCEPTED])
def test_a_manifest_within_the_contract_is_accepted_by_the_reader_and_by_the_schema(what, keys, value):
    manifest = changed(BASE, keys, value)
    assert refused(manifest) is None
    assert schema_check.accepts(SCHEMA, manifest) is True


def test_the_schema_and_the_reader_state_the_same_limits():
    assert schema_check.keywords(SCHEMA) <= schema_check.KEYWORDS  # nothing in it is ignored by the check above
    assert (SCHEMA["$id"], SCHEMA["properties"]["schema"]["const"]) == (golden_paths.SCHEMA,) * 2
    assert SCHEMA["additionalProperties"] is False and sorted(SCHEMA["required"]) == ["paths", "schema"]
    paths = SCHEMA["properties"]["paths"]
    assert paths["maxItems"] == golden_paths.MAX_PATHS and "minItems" not in paths
    item = paths["items"]
    assert item["additionalProperties"] is False
    assert sorted(item["required"]) == sorted(item["properties"]) == sorted(golden_paths._PATH_KEYS)
    fields = item["properties"]
    assert fields["name"]["pattern"] == f"^{golden_paths.NAME.pattern}$"
    assert fields["directory"]["pattern"] == f"^{golden_paths.DIRECTORY.pattern}$"
    assert tuple(fields["kind"]["enum"]) == golden_paths.KINDS
    assert (fields["title"]["minLength"], fields["title"]["maxLength"]) == (1, golden_paths.MAX_TITLE)
    assert (fields["framework"]["minLength"], fields["framework"]["maxLength"]) == (1, golden_paths.MAX_FRAMEWORK)
    assert (fields["bestFit"]["minLength"], fields["bestFit"]["maxLength"]) == (1, golden_paths.MAX_BEST_FIT)
    versions = fields["versions"]
    assert (versions["minItems"], versions["maxItems"]) == (1, golden_paths.MAX_VERSIONS)
    listed = versions["items"]
    assert listed["additionalProperties"] is False
    assert sorted(listed["properties"]) == sorted(golden_paths._VERSION_KEYS)
    assert sorted(listed["required"]) == sorted(golden_paths._VERSION_REQUIRED)
    assert listed["properties"]["version"]["pattern"] == f"^{golden_paths.VERSION.pattern}$"
    for name in ("released", "supportedUntil"):
        assert listed["properties"][name]["pattern"] == f"^{golden_paths.DATE.pattern}$"
    assert listed["properties"]["supportedUntil"]["type"] == ["string", "null"]
    assert listed["properties"]["deprecated"]["type"] == "boolean"
    assert listed["properties"]["notes"] == {"type": "string", "maxLength": golden_paths.MAX_NOTES}


def test_a_golden_path_can_be_declared_by_a_registration_and_scaffolded_by_the_cli():
    """A catalog name and version fit the governance document, and the kinds are the ones ``agenticai init`` takes."""
    governed = schema_check.load("agent-governance-1.0.json")["properties"]["goldenPath"]["properties"]
    for name in ("a" * 128, "Acme_Agent.v2", "agenticai-task-agent"):
        assert golden_paths.NAME.fullmatch(name) and schema_check.accepts(governed["name"], name)
    for number in ("1" * 64, "1.0.0-rc.1+build.5"):
        assert golden_paths.VERSION.fullmatch(number) and schema_check.accepts(governed["version"], number)
    init = ROOT.parents[2] / "packages" / "developer-cli" / "src" / "init.ts"
    union = init.read_text(encoding="utf-8").split("export type ScaffoldKind =", 1)[1].split(";", 1)[0]
    assert tuple(part.strip().strip('"') for part in union.split("|") if part.strip()) == golden_paths.KINDS


def test_a_refusal_names_few_fields_and_cuts_long_ones():
    many = changed(BASE, (), {**BASE, **{f"extra{i}": 1 for i in range(9)}, "x" * 300: 1})
    reason = refused(many)
    assert reason == (
        "the golden-path catalog is invalid: the document has an unknown field: "
        "extra0, extra1, extra2, extra3, extra4 and others"
    )
    long = refused(changed(BASE, ("y" * 300,), 1))
    assert long == f"the golden-path catalog is invalid: the document has an unknown field: {'y' * 40}"


def test_the_fixture_of_the_suite_has_the_shape_the_blueprint_ships():
    manifest = json.loads(GOLDEN_PATHS_FIXTURE.read_text(encoding="utf-8"))
    assert schema_check.accepts(SCHEMA, manifest) and refused(manifest) is None
    listed = parse_catalog(manifest)
    assert [p.name for p in listed.paths] == [
        "agenticai-task-agent",
        "agenticai-chatbot-agent",
        "agenticai-multi-agent",
        "agenticai-langgraph-agent",
        "agenticai-crewai-agent",
    ]
    assert sorted(p.kind for p in listed.paths) == sorted(golden_paths.KINDS)
    for item in listed.paths:
        assert item.directory == f"blueprints/{item.name}"
        assert [(v.version, v.supported_until, v.deprecated) for v in item.versions] == [("1.0.0", None, False)]


BLUEPRINT_MANIFEST = ROOT.parents[2] / "blueprints" / "golden-paths.json"


@pytest.mark.skipif(not BLUEPRINT_MANIFEST.is_file(), reason="the blueprint's own golden-paths.json is not there yet")
def test_the_blueprints_own_manifest_is_one_the_api_serves():
    """The file ``build.sh`` puts in the package by default. The suite reads it here and nowhere else."""
    manifest = json.loads(BLUEPRINT_MANIFEST.read_text(encoding="utf-8"))
    assert refused(manifest) is None, refused(manifest)
    assert schema_check.accepts(SCHEMA, manifest)
    for item in parse_catalog(manifest).paths:
        assert (BLUEPRINT_MANIFEST.parent.parent / item.directory).is_dir(), item.directory


# --- 3. the file ----------------------------------------------------------------------------------------


def write(target: Path, manifest: Any) -> Path:
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(manifest if isinstance(manifest, str) else json.dumps(manifest), encoding="utf-8")
    return target


def test_the_catalog_of_the_suite_is_the_fixture(golden_path_catalog):
    assert len(golden_paths.load_catalog().paths) == 5
    assert golden_paths.catalog_file() == GOLDEN_PATHS_FIXTURE


def test_without_a_catalog_in_the_package_the_reason_says_how_to_get_one(golden_path_catalog):
    golden_path_catalog(None)
    with pytest.raises(ConfigError) as refusal:
        golden_paths.load_catalog()
    assert str(refusal.value) == (
        "the golden-path catalog (catalog/golden-paths.json) is not in the package. Build the API with build.sh"
    )


@pytest.mark.parametrize(
    ("content", "reason"),
    [
        ("{not json", "the golden-path catalog is not valid JSON"),
        ("", "the golden-path catalog is not valid JSON"),
        ("[" * 100_000, "the golden-path catalog is not valid JSON"),  # nested too deep to read
        (b"\xff\xfe{}", "the golden-path catalog is not valid JSON"),  # not UTF-8
        (" " * (golden_paths.MAX_FILE_BYTES + 1), "the golden-path catalog is larger than 262144 bytes"),
        ("[]", "the golden-path catalog is invalid: the document must be an object"),
    ],
)
def test_a_file_that_cannot_be_a_catalog_is_refused_with_the_reason(tmp_path, golden_path_catalog, content, reason):
    target = tmp_path / "golden-paths.json"
    target.write_bytes(content if isinstance(content, bytes) else content.encode("utf-8"))
    golden_path_catalog(target)
    with pytest.raises(ConfigError) as refusal:
        golden_paths.load_catalog()
    assert str(refusal.value) == reason
    # Twin: a catalog in the same place is read.
    write(target, BASE)
    assert [p.name for p in golden_paths.load_catalog().paths] == ["agenticai-task-agent", "agenticai-chatbot-agent"]


def test_a_file_that_cannot_be_opened_is_refused_with_the_kind_of_failure_only(tmp_path, golden_path_catalog):
    golden_path_catalog(tmp_path)  # a directory
    with pytest.raises(ConfigError) as refusal:
        golden_paths.load_catalog()
    assert str(refusal.value) in (
        "the golden-path catalog could not be read (IsADirectoryError)",
        "the golden-path catalog could not be read (PermissionError)",
    )
    assert str(tmp_path) not in str(refusal.value)


def test_the_catalog_is_read_once_and_a_failure_is_not_kept(tmp_path, golden_path_catalog, monkeypatch):
    target = write(tmp_path / "golden-paths.json", "{broken")
    golden_path_catalog(target)
    with pytest.raises(ConfigError):
        golden_paths.load_catalog()
    write(target, BASE)  # the failure was not kept: the file is read again
    first = golden_paths.load_catalog()
    reads = []
    original = Path.read_bytes
    monkeypatch.setattr(Path, "read_bytes", lambda self: reads.append(self) or original(self))
    write(target, document(path("another")))
    assert golden_paths.load_catalog() is first and golden_paths.load_file(target) is first and reads == []
    golden_paths.clear_cache()
    assert [p.name for p in golden_paths.load_catalog().paths] == ["another"] and reads == [target]


def test_where_the_catalog_is_looked_for(tmp_path, monkeypatch):
    """In the package first (``catalog/`` beside ``portal_api/``), then the blueprint's own file in a checkout."""
    module = tmp_path / "blueprint" / "apps" / "agent-factory-portal" / "api" / "portal_api" / "golden_paths.py"
    monkeypatch.setattr(golden_paths, "__file__", str(module))
    assert REAL_CATALOG_FILE() is None  # neither is there
    blueprint = write(tmp_path / "blueprint" / "blueprints" / "golden-paths.json", BASE)
    assert REAL_CATALOG_FILE() == blueprint.resolve()
    packaged = write(module.parent.parent / "catalog" / "golden-paths.json", BASE)
    assert REAL_CATALOG_FILE() == packaged.resolve()  # what the build put in the package wins
    # As deployed: the package is the root of the function's file system tree, with nothing above it to look in.
    monkeypatch.setattr(golden_paths, "__file__", "/var/task/portal_api/golden_paths.py")
    assert REAL_CATALOG_FILE() is None
    # A directory of that name is not a catalog.
    monkeypatch.setattr(golden_paths, "__file__", str(module))
    packaged.unlink()
    packaged.mkdir()
    assert REAL_CATALOG_FILE() == blueprint.resolve()


# --- 4. the service and the route ---------------------------------------------------------------------------

TASK, CHAT = "agenticai-task-agent", "agenticai-chatbot-agent"


def dated(offset: int) -> str:
    return (dt.datetime.now(dt.UTC).date() + dt.timedelta(days=offset)).isoformat()


def dated_manifest() -> dict[str, Any]:
    """A catalog whose windows are set around today, so that every status occurs."""
    return document(
        path(
            TASK,
            version("1.0.0", dated(-400), supportedUntil=dated(-10)),
            version("1.1.0", dated(-200), supportedUntil=dated(30), deprecated=True, notes="Move to 2.0.0."),
            version("2.0.0", dated(-20)),
        ),
        path(CHAT, version("1.0.0", dated(-100), supportedUntil=dated(90)), title="Chatbot agent", kind="chatbot"),
    )


def registration(record_id: str, agent_id: str, golden: dict[str, str] | None, status: str = "APPROVED") -> dict:
    return agent_record(
        status,
        record_id=record_id,
        agentId=agent_id,
        runtimeArn=None,
        gatewayArn=None,
        policyEngineArn=None,
        goldenPath=golden,
    )


# One agent of every class, and one whose obligations are closed.
RECORDS = [
    registration("recGolden0001", "on-latest", {"name": TASK, "version": "2.0.0"}),
    registration("recGolden0002", "on-deprecated", {"name": TASK, "version": "1.1.0"}),
    registration("recGolden0003", "on-ended", {"name": TASK, "version": "1.0.0"}),
    registration("recGolden0004", "on-unlisted-version", {"name": TASK, "version": "9.9.9"}),
    registration("recGolden0005", "on-unlisted-path", {"name": "home-grown", "version": "1.0.0"}),
    registration("recGolden0006", "declares-nothing", None),
    registration("recGolden0007", "on-chat", {"name": CHAT, "version": "1.0.0"}),
    registration("recGolden0008", "retired", {"name": TASK, "version": "2.0.0"}, status="DEPRECATED"),
]
ORPHAN_ID = ORPHAN_RUNTIME_ARN.rsplit("/", 1)[-1]
EXPECTED = {
    "recGolden0001": "supported",
    "recGolden0002": "deprecated",
    "recGolden0003": "unsupported",
    "recGolden0004": "not_in_catalog",
    "recGolden0005": "not_in_catalog",
    "recGolden0006": "not_declared",
    "recGolden0007": "supported",
    "recGolden0008": None,  # a retired registration with nothing deployed: it does not apply
    ORPHAN_ID: "not_declared",  # a Runtime with no registration
}


@pytest.fixture
def fleet(monkeypatch, tmp_path, golden_path_catalog) -> Backend:
    backend = Backend(monkeypatch)
    backend.records = [tool_record("tool-echo"), *RECORDS]
    backend.control.runtimes = [runtime_bundle(ORPHAN_RUNTIME_ARN, tags={})]
    backend.catalog_path = write(tmp_path / "catalog" / "golden-paths.json", dated_manifest())
    golden_path_catalog(backend.catalog_path)
    return backend


def get(backend: Backend, address: str, claims: dict | None = PLATFORM_CLAIMS, query: str = "") -> tuple[int, Any]:
    status, body, _ = raw((backend.service, None), address, query, claims)
    return status, json.loads(body)


def test_every_agent_carries_the_support_class_of_what_it_declares(fleet):
    status, listed = get(fleet, "/agents")
    assert status == 200
    assert {agent["id"]: agent["golden_path_support"] for agent in listed} == EXPECTED
    closed = next(agent for agent in listed if agent["id"] == "recGolden0008")
    assert closed["obligations_closed"] is True and closed["governance"]["golden_path"]["version"] == "2.0.0"
    # The agent's own page says the same.
    for agent_id, support in EXPECTED.items():
        assert get(fleet, f"/agents/{agent_id}")[1]["golden_path_support"] == support


@pytest.mark.parametrize(
    ("released", "status", "latest", "support", "on_supported"),
    [(30, "not_released", "2.0.0", "not_released", 1), (1, "not_released", "2.0.0", "not_released", 1)]
    + [(0, "supported", "3.0.0", "supported", 2), (-1, "supported", "3.0.0", "supported", 2)],
    ids=["in a month", "tomorrow", "today", "yesterday"],
)
def test_a_version_the_catalog_announces_for_a_later_day_through_the_routes(
    monkeypatch, tmp_path, golden_path_catalog, released, status, latest, support, on_supported
):
    """GOLDEN-1: the catalog, the adoption counts, the class on the agent and the export column."""
    backend = Backend(monkeypatch)
    manifest = dated_manifest()
    manifest["paths"][0]["versions"].append(version("3.0.0", dated(released), supportedUntil=dated(400)))
    backend.records = [
        tool_record("tool-echo"),
        registration("recGolden0001", "on-current", {"name": TASK, "version": "2.0.0"}),
        registration("recGolden0009", "on-announced", {"name": TASK, "version": "3.0.0"}),
    ]
    backend.control.runtimes = []
    golden_path_catalog(write(tmp_path / "catalog" / "golden-paths.json", manifest))
    code, body = get(backend, "/catalog/golden-paths")
    assert code == 200
    announced = body["paths"][0]["versions"][-1]
    assert (announced["version"], announced["status"], announced["agents"]) == ("3.0.0", status, 1)
    assert announced["latest"] is (latest == "3.0.0")
    assert announced["days_left"] == (None if status == "not_released" else 400)
    assert [v["version"] for v in body["paths"][0]["versions"] if v["latest"]] == [latest]  # exactly one
    adoption = body["adoption"]
    assert adoption["by_class"]["not_released"] == (1 if status == "not_released" else 0)
    assert (adoption["agents_total"], adoption["on_supported_version"], adoption["not_in_catalog"]) == (
        2,
        on_supported,
        [],
    )
    assert adoption["share_of_all_pct"] == (50.0 if on_supported == 1 else 100.0)
    assert set(adoption["by_class"]) == set(golden_paths.SUPPORT_CLASSES)
    listed = {agent["id"]: agent["golden_path_support"] for agent in get(backend, "/agents")[1]}
    assert listed == {"recGolden0001": "supported", "recGolden0009": support}
    assert get(backend, "/agents/recGolden0009")[1]["golden_path_support"] == support
    # The export says the same word in its last column.
    code, text, _ = raw((backend.service, None), "/agents/export", "format=csv", PLATFORM_CLAIMS)
    rows = {row["agent_id"]: row for row in csv.DictReader(io.StringIO(text))}
    assert code == 200 and rows["recGolden0009"]["golden_path_support"] == support
    assert (rows["recGolden0009"]["golden_path_name"], rows["recGolden0009"]["golden_path_version"]) == (TASK, "3.0.0")


def test_the_catalog_route_gives_every_version_its_status_and_counts_the_agents(fleet):
    status, body = get(fleet, "/catalog/golden-paths")
    assert status == 200
    assert sorted(body) == ["adoption", "basis", "generated_at", "paths", "read_scope", "warnings"]
    assert body["basis"] == "declared"
    # The second cell account of this fleet cannot be read, and the answer says what that means here.
    assert body["warnings"] == ["1 cell account(s) could not be read.", ADOPTION_INCOMPLETE]
    assert body["read_scope"] == {"mode": "fleet", "tenants": []}
    assert dt.datetime.fromisoformat(body["generated_at"].replace("Z", "+00:00")).tzinfo is not None
    task, chat = body["paths"]
    assert (task["name"], task["title"], task["framework"], task["kind"], task["best_fit"], task["directory"]) == (
        TASK,
        "Task agent",
        "strands",
        "task",
        "Deterministic business task",
        f"blueprints/{TASK}",
    )
    assert task["versions"] == [
        {
            "version": "1.0.0",
            "released": dated(-400),
            "supported_until": dated(-10),
            "status": "unsupported",
            "latest": False,
            "days_left": None,
            "notes": "",
            "agents": 1,
        },
        {
            "version": "1.1.0",
            "released": dated(-200),
            "supported_until": dated(30),
            "status": "deprecated",
            "latest": False,
            "days_left": 30,
            "notes": "Move to 2.0.0.",
            "agents": 1,
        },
        {
            "version": "2.0.0",
            "released": dated(-20),
            "supported_until": None,
            "status": "supported",
            "latest": True,
            "days_left": None,
            "notes": "",
            "agents": 1,  # the retired registration that declares it too is not counted
        },
    ]
    assert (chat["name"], chat["kind"]) == (CHAT, "chatbot")
    assert [(v["status"], v["days_left"], v["latest"], v["agents"]) for v in chat["versions"]] == [
        ("supported", 90, True, 1)
    ]
    # Eight agents count: seven registrations and the Runtime with none. The retired one does not.
    assert body["adoption"] == {
        "agents_total": 8,
        "by_class": {
            "supported": 2,
            "deprecated": 1,
            "unsupported": 1,
            "not_released": 0,
            "not_in_catalog": 2,
            "not_declared": 2,
        },
        "on_supported_version": 3,
        "share_of_all_pct": 37.5,
        "share_of_declared_pct": 50.0,
        "not_in_catalog": [
            {
                "agent_id": "recGolden0005",
                "name": "on-unlisted-path",
                "declared": {"name": "home-grown", "version": "1.0.0"},
            },
            {
                "agent_id": "recGolden0004",
                "name": "on-unlisted-version",
                "declared": {"name": TASK, "version": "9.9.9"},
            },
        ],
    }
    # The counts are those of the list of agents, class by class.
    listed = [a for a in get(fleet, "/agents")[1] if not a["obligations_closed"]]
    assert body["adoption"]["agents_total"] == len(listed)
    for name, count in body["adoption"]["by_class"].items():
        assert count == sum(1 for agent in listed if agent["golden_path_support"] == name), name


def test_a_catalog_with_no_agents_has_no_shares(fleet):
    fleet.records = [tool_record("tool-echo")]
    fleet.control.runtimes = []
    fleet.service.cache.clear()
    adoption = get(fleet, "/catalog/golden-paths")[1]["adoption"]
    assert (adoption["agents_total"], adoption["share_of_all_pct"], adoption["share_of_declared_pct"]) == (
        0,
        None,
        None,
    )
    assert adoption["by_class"] == dict.fromkeys(golden_paths.SUPPORT_CLASSES, 0)


@pytest.mark.parametrize(
    ("change", "reason"),
    [
        ((("owner",), "platform"), "the golden-path catalog is invalid: the document has an unknown field: owner"),
        (
            (("paths", 0, "versions", 1, "version"), "1.0.0"),
            "the golden-path catalog is invalid: paths[0].versions lists version 1.0.0 more than once",
        ),
        (
            (("paths", 0, "versions", 0, "released"), "2026-02-30"),
            "the golden-path catalog is invalid: paths[0].versions[0].released is not a day of the calendar",
        ),
    ],
    ids=["unknown-field", "duplicate-version", "bad-date"],
)
def test_an_invalid_catalog_answers_500_with_the_reason_and_the_inventory_is_still_served(
    fleet, caplog, change, reason
):
    write(fleet.catalog_path, changed(dated_manifest(), *change))
    golden_paths.clear_cache()
    assert get(fleet, "/catalog/golden-paths") == (500, {"detail": f"Portal configuration error: {reason}"})
    assert fleet.clients.cell_calls == []  # refused before any cell was read
    assert reason in caplog.text
    # The inventory does not fail with it: the agents are listed, with no support class.
    status, listed = get(fleet, "/agents")
    assert status == 200 and len(listed) == 9
    assert {agent["golden_path_support"] for agent in listed} == {None}
    assert get(fleet, "/fleet/summary")[0] == 200 and get(fleet, "/agents/recGolden0001")[0] == 200
    rows = json.loads(raw((fleet.service, None), "/agents/export", "format=json")[1])
    assert {row["golden_path_support"] for row in rows} == {None}
    assert {row["golden_path_name"] for row in rows} == {TASK, CHAT, "home-grown", None}  # what is declared stays
    # Twin: with the catalog repaired the route answers, and the next inventory carries the classes.
    write(fleet.catalog_path, dated_manifest())
    golden_paths.clear_cache()
    fleet.service.cache.clear()
    assert get(fleet, "/catalog/golden-paths")[0] == 200
    assert {a["id"]: a["golden_path_support"] for a in get(fleet, "/agents")[1]} == EXPECTED


def test_a_package_without_a_catalog_answers_500_and_says_how_to_get_one(fleet, golden_path_catalog):
    golden_path_catalog(None)
    assert get(fleet, "/catalog/golden-paths") == (
        500,
        {
            "detail": "Portal configuration error: the golden-path catalog (catalog/golden-paths.json) is not in "
            "the package. Build the API with build.sh"
        },
    )
    assert {agent["golden_path_support"] for agent in get(fleet, "/agents")[1]} == {None}
    # Twin: with the fixture back, it is served.
    golden_path_catalog(GOLDEN_PATHS_FIXTURE)
    assert len(get(fleet, "/catalog/golden-paths")[1]["paths"]) == 5


def test_the_export_carries_what_is_declared_and_its_class_at_the_end(fleet):
    assert export.COLUMNS[-3:] == ("golden_path_name", "golden_path_version", "golden_path_support")
    assert export.COLUMNS[:26] == (
        "agent_id",
        "name",
        "record_name",
        "tenant_id",
        "environment",
        "owner_group",
        "sponsor",
        "contact",
        "risk_class",
        "data_classification",
        "inventory_state",
        "detection_sources",
        "lifecycle_state",
        "unmanaged",
        "ownerless",
        "review_overdue",
        "inactive",
        "contained",
        "risk_level",
        "risk_reasons",
        "runtime_arn",
        "account_alias",
        "region",
        "updated_at",
        "review_by",
        "last_reviewed_at",
    )  # the columns that were there keep their positions
    rows = {row["agent_id"]: row for row in fleet.service.export_rows()}
    shown = {
        agent_id: (row["golden_path_name"], row["golden_path_version"], row["golden_path_support"])
        for agent_id, row in rows.items()
    }
    assert shown == {
        "recGolden0001": (TASK, "2.0.0", "supported"),
        "recGolden0002": (TASK, "1.1.0", "deprecated"),
        "recGolden0003": (TASK, "1.0.0", "unsupported"),
        "recGolden0004": (TASK, "9.9.9", "not_in_catalog"),
        "recGolden0005": ("home-grown", "1.0.0", "not_in_catalog"),
        "recGolden0006": (None, None, "not_declared"),
        "recGolden0007": (CHAT, "1.0.0", "supported"),
        "recGolden0008": (TASK, "2.0.0", None),
        ORPHAN_ID: (None, None, "not_declared"),
    }
    header, *lines = export.to_csv(list(rows.values())).splitlines()
    assert header.endswith(",golden_path_name,golden_path_version,golden_path_support")
    by_id = {line.split(",", 1)[0]: line for line in lines}
    assert by_id["recGolden0001"].endswith(f",{TASK},2.0.0,supported")
    assert by_id["recGolden0006"].endswith(",,,not_declared")  # nothing declared: two empty cells
    assert by_id["recGolden0008"].endswith(f",{TASK},2.0.0,")  # the class does not apply: an empty cell


def test_a_declared_name_that_looks_like_a_formula_is_neutralised_in_the_csv(fleet):
    fleet.records = [
        tool_record("tool-echo"),
        registration("recGolden0009", "hostile", {"name": "=1+1", "version": "@x"}),
    ]
    fleet.service.cache.clear()
    (line,) = export.to_csv(fleet.service.export_rows()).splitlines()[1:2]
    assert line.endswith(",'=1+1,'@x,not_in_catalog")
    # Twin: the JSON export, which no spreadsheet evaluates, keeps what the registration says.
    (row,) = [r for r in json.loads(export.to_json(fleet.service.export_rows())) if r["agent_id"] == "recGolden0009"]
    assert (row["golden_path_name"], row["golden_path_version"]) == ("=1+1", "@x")


# --- the adoption counts are those of the caller's scope ---------------------------------------------------

STRANDS = document(path("strands-runtime", version("1.2.0", "2026-01-15")))


def test_the_catalog_is_the_same_for_everyone_and_the_counts_are_the_callers(
    monkeypatch, tmp_path, golden_path_catalog
):
    golden_path_catalog(write(tmp_path / "golden-paths.json", STRANDS))
    world = World(monkeypatch)

    def catalog_of(claims: dict[str, str]) -> dict[str, Any]:
        status, body = world.get("/catalog/golden-paths", claims)
        assert status == 200
        return body

    def static(body: dict[str, Any]) -> list[dict[str, Any]]:
        """The paths without the one field that is counted for the caller."""
        return [
            {**p, "versions": [{k: v for k, v in ver.items() if k != "agents"} for ver in p["versions"]]}
            for p in body["paths"]
        ]

    one, two, nobody, whole = (catalog_of(c) for c in (w.DEV1, w.DEV2, w.READER0, w.SECURITY))
    assert static(one) == static(two) == static(nobody) == static(whole)
    # Every registration of this fleet declares strands-runtime 1.2.0; a Runtime with none declares nothing.
    assert [body["paths"][0]["versions"][0]["agents"] for body in (one, two, nobody, whole)] == [2, 1, 0, 4]
    assert one["adoption"] == {
        "agents_total": 2,
        "by_class": {
            "supported": 2,
            "deprecated": 0,
            "unsupported": 0,
            "not_released": 0,
            "not_in_catalog": 0,
            "not_declared": 0,
        },
        "on_supported_version": 2,
        "share_of_all_pct": 100.0,
        "share_of_declared_pct": 100.0,
        "not_in_catalog": [],
    }
    assert (two["adoption"]["agents_total"], two["adoption"]["by_class"]["not_declared"]) == (2, 1)
    assert (two["adoption"]["share_of_all_pct"], two["adoption"]["share_of_declared_pct"]) == (50.0, 100.0)
    assert (nobody["adoption"]["agents_total"], nobody["adoption"]["share_of_all_pct"]) == (0, None)
    assert whole["adoption"]["agents_total"] == 7 and whole["adoption"]["by_class"]["not_declared"] == 3
    assert (whole["adoption"]["share_of_all_pct"], whole["adoption"]["share_of_declared_pct"]) == (57.1, 100.0)
    assert one["read_scope"] == {"mode": "tenants", "tenants": ["ws1"]}
    assert nobody["read_scope"] == {"mode": "tenants", "tenants": []}
    assert whole["read_scope"] == {"mode": "fleet", "tenants": []}
    # For each caller the total is the caller's own list of agents.
    for claims, body in ((w.DEV1, one), (w.DEV2, two), (w.READER0, nobody), (w.SECURITY, whole)):
        assert body["adoption"]["agents_total"] == len(world.get("/agents", claims)[1])


def test_the_agents_outside_the_catalog_that_are_named_are_the_callers_own(monkeypatch):
    world = World(monkeypatch)  # the fixture catalog lists none of what this fleet declares

    def outside(claims: dict[str, str]) -> list[str]:
        return sorted(
            row["agent_id"] for row in world.get("/catalog/golden-paths", claims)[1]["adoption"]["not_in_catalog"]
        )

    assert outside(w.DEV1) == sorted([w.REC_ALPHA, w.REC_OMEGA])
    assert outside(w.DEV2) == [w.REC_BETA]
    assert outside(w.READER0) == []
    assert outside(w.SECURITY) == sorted([w.REC_ALPHA, w.REC_OMEGA, w.REC_BETA, w.REC_CROSS])


def test_the_counts_say_when_a_source_of_the_inventory_was_not_read(monkeypatch):
    world = World(monkeypatch)
    denied = ClientError({"Error": {"Code": "AccessDenied", "Message": "x"}}, "AssumeRole")
    world.clients.clients[(w.PLACE_TWO, "bedrock-agentcore-control")] = denied
    expected = ["1 cell account(s) could not be read.", ADOPTION_INCOMPLETE]
    assert world.get("/catalog/golden-paths", w.DEV2)[1]["warnings"] == expected
    assert world.get("/catalog/golden-paths", w.SECURITY)[1]["warnings"] == expected
    assert ADOPTION_INCOMPLETE == (
        "Agents known only from a source that was not read are missing from the adoption counts."
    )
    # Twin: a caller whose tenants run elsewhere is told nothing about that account.
    assert world.get("/catalog/golden-paths", w.DEV1)[1]["warnings"] == []
    # The registrations are still counted: only what that account alone would have shown is missing.
    assert world.get("/catalog/golden-paths", w.DEV2)[1]["adoption"]["agents_total"] == 1


@pytest.mark.parametrize("method", ["POST", "PUT", "PATCH", "DELETE"])
@pytest.mark.parametrize("address", ["/catalog/golden-paths", "/me/agents"])
def test_the_new_routes_are_read_only(monkeypatch, method, address):
    world = World(monkeypatch)
    response = world.handler(event(address, method, w.PLATFORM), None)
    headers = {name.lower(): value for name, value in response["headers"].items()}
    assert response["statusCode"] == 405 and headers["allow"] == "GET"
    # Twin: the same caller reads it.
    assert world.get(address, w.PLATFORM)[0] == 200


def test_the_documents_say_what_the_code_does():
    readme = " ".join((ROOT / "README.md").read_text(encoding="utf-8").split())
    for words in (
        "| `/catalog/golden-paths` |",
        "| `/me/agents` |",
        "`unsupported` once `supportedUntil` has passed",
        "The last day of support is still supported",
        "Agents whose obligations are closed are not counted",
        "`golden_path_name`, `golden_path_version` and `golden_path_support`",
        "It is declared, not verified",
        "GOLDEN_PATHS_FILE",
        "dist/catalog/golden-paths.json",
        "[schemas/golden-paths-1.0.json](schemas/golden-paths-1.0.json)",
        "[schemas/agent-onboarding-1.0.json](schemas/agent-onboarding-1.0.json)",
        "the golden-path catalog (catalog/golden-paths.json) is not in the package. Build the API with build.sh",
        ADOPTION_INCOMPLETE,
        MY_AGENTS_NOTE,
        "A pipeline is two requests",
        "never an execution whose gate did not run",
        "at most 50 agents are listed",
        '`"*"` names no tenant',
    ):
        assert words in readme, words
    for name in golden_paths.SUPPORT_CLASSES:
        assert f"| `{name}` |" in readme, name
    for state in ("ok", "no_cell", "no_pipeline_configured", "no_executions", "unreadable"):
        assert f"| `{state}` |" in readme, state
    assert MAX_MY_AGENTS == 50 == golden_paths.MAX_NOT_IN_CATALOG
    for words in golden_paths.SCHEMA_CANNOT_SAY:
        assert words in readme, words
    iam = " ".join((ROOT / "IAM_ACTIONS.md").read_text(encoding="utf-8").split())
    assert "`/agents/{id}/evals/runs`, `/me/agents`" in iam
    assert "`/catalog/golden-paths` and `/me/agents` need no action of their own" in iam


# --- 5. the build ---------------------------------------------------------------------------------------------

HANDLERS = (
    "handler.py",
    "registry_cache_handler.py",
    "registrar_handler.py",
    "approver_handler.py",
    "containment_handler.py",
    "sweep_handler.py",
    "authorizer_handler.py",
    "cost_handler.py",
    "release_approver_handler.py",
    "proposer_handler.py",
    "change_approver_handler.py",
)


class Build:
    """``build.sh`` in a copy of the package inside a temporary blueprint, with an interpreter that installs nothing."""

    def __init__(self, root: Path) -> None:
        self.blueprint = root / "blueprint"
        self.api = self.blueprint / "apps" / "agent-factory-portal" / "api"
        self.api.mkdir(parents=True)
        for name in ("build.sh", "requirements.txt", *HANDLERS):
            shutil.copy(ROOT / name, self.api / name)
        shutil.copytree(ROOT / "portal_api", self.api / "portal_api", ignore=shutil.ignore_patterns("__pycache__"))
        shutil.copytree(ROOT / "schemas", self.api / "schemas")
        self.manifest = self.blueprint / "blueprints" / "golden-paths.json"
        # The build also packages the statements of the tenant-tag guard, from the blueprint around
        # it (``tests/test_tenant_guard.py`` holds what the build does with them). One statement here.
        self.guard = self.blueprint / "tests" / "conformance" / "fixtures" / "tenant-tag-guard.json"
        self.guard.parent.mkdir(parents=True)
        self.guard.write_text(json.dumps([{"Sid": "One", "Effect": "Deny", "Action": "s3:*", "Resource": "*"}]))
        # Stands in for the interpreter: the dependency install is skipped, everything else is the real one.
        self.python = root / "python"
        self.python.write_text(
            "#!/usr/bin/env bash\n"
            'if [ "$1" = "-m" ] && [ "$2" = "pip" ]; then exit 0; fi\n'
            f'exec "{sys.executable}" "$@"\n'
        )
        self.python.chmod(0o755)
        self.dist = self.api / "dist"

    def run(self, cwd: Path | None = None, **env: str) -> subprocess.CompletedProcess[str]:
        environment = {k: v for k, v in os.environ.items() if k not in ("GOLDEN_PATHS_FILE", "GUARD_STATEMENTS_FILE")}
        return subprocess.run(  # noqa: S603 - the script under test, in a temporary copy
            [shutil.which("bash") or "bash", str(self.api / "build.sh")],
            cwd=cwd or self.blueprint,
            env={**environment, "PYTHON": str(self.python), **env},
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
        )

    def packaged(self) -> Any:
        return json.loads((self.dist / "catalog" / "golden-paths.json").read_text(encoding="utf-8"))


needs_bash = pytest.mark.skipif(shutil.which("bash") is None, reason="build.sh is a bash script")


@needs_bash
def test_the_build_puts_the_blueprints_catalog_in_the_package_where_the_api_looks_for_it(tmp_path):
    build = Build(tmp_path)
    shutil.copy(GOLDEN_PATHS_FIXTURE, write(build.manifest, "{}"))
    result = build.run()
    assert result.returncode == 0, result.stderr
    assert "Golden-path catalog: 5 golden path(s)" in result.stdout
    assert (build.dist / "catalog" / "golden-paths.json").read_bytes() == GOLDEN_PATHS_FIXTURE.read_bytes()
    for name in ("golden-paths-1.0.json", "agent-onboarding-1.0.json", "agent-governance-1.0.json"):
        assert (build.dist / "schemas" / name).is_file(), name
    assert (build.dist / "portal_api" / "golden_paths.py").is_file() and (build.dist / "handler.py").is_file()
    assert not list(build.dist.rglob("__pycache__"))
    # The packaged reader, on its own, finds what the build put there.
    found = subprocess.run(  # noqa: S603 - the packaged module, in a temporary copy
        [sys.executable, "-B", "-c", "from portal_api import golden_paths as g; print(len(g.load_catalog().paths))"],
        cwd=build.dist,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert (found.returncode, found.stdout.strip()) == (0, "5"), found.stderr


@needs_bash
def test_the_build_takes_another_catalog_from_a_path_relative_to_where_it_was_started(tmp_path):
    build = Build(tmp_path)
    shutil.copy(GOLDEN_PATHS_FIXTURE, write(build.manifest, "{}"))
    own = write(tmp_path / "elsewhere" / "ours.json", document(path("acme-agent")))
    result = build.run(cwd=own.parent, GOLDEN_PATHS_FILE="ours.json")
    assert result.returncode == 0, result.stderr
    assert [p["name"] for p in build.packaged()["paths"]] == ["acme-agent"]
    # An absolute path means the same file.
    assert build.run(GOLDEN_PATHS_FILE=str(own)).returncode == 0
    assert [p["name"] for p in build.packaged()["paths"]] == ["acme-agent"]
    # Twin: without the variable it is the blueprint's own again.
    assert build.run().returncode == 0 and len(build.packaged()["paths"]) == 5


@needs_bash
def test_the_build_stops_without_a_catalog_and_leaves_the_last_package_alone(tmp_path):
    build = Build(tmp_path)
    kept = write(build.dist / "kept.txt", "the package that was built before")
    result = build.run()
    assert result.returncode == 1
    assert "the golden-path catalog was not found at ../../../blueprints/golden-paths.json" in result.stderr
    assert kept.is_file()
    missing = tmp_path / "nowhere.json"
    result = build.run(GOLDEN_PATHS_FILE=str(missing))
    assert result.returncode == 1 and f"was not found at {missing}" in result.stderr and kept.is_file()
    # Twin: with the catalog there the build runs, and replaces the package.
    shutil.copy(GOLDEN_PATHS_FIXTURE, write(build.manifest, "{}"))
    assert build.run().returncode == 0 and not kept.exists()


@needs_bash
def test_the_build_refuses_a_catalog_the_api_would_answer_500_for(tmp_path):
    build = Build(tmp_path)
    broken = changed(BASE, ("paths", 0, "versions", 1, "version"), "1.0.0")
    write(build.manifest, broken)
    result = build.run()
    assert result.returncode == 1
    assert "the golden-path catalog is invalid: paths[0].versions lists version 1.0.0 more than once" in result.stderr
    assert "cannot be shipped" in result.stderr
    assert not build.dist.exists()  # nothing is left that could be zipped by mistake
    # Twin: the same catalog without the defect is built.
    write(build.manifest, BASE)
    result = build.run()
    assert result.returncode == 0 and build.packaged() == BASE


@needs_bash
def test_the_build_goes_on_and_says_so_when_the_reader_cannot_be_loaded(tmp_path):
    """An interpreter too old for the package's source cannot run the check. That never stops a build."""
    build = Build(tmp_path)
    write(build.manifest, BASE)
    (build.api / "portal_api" / "config.py").write_text("raise RuntimeError('cannot be loaded here')\n")
    result = build.run()
    assert result.returncode == 0, result.stderr
    assert "the golden-path catalog was not checked (RuntimeError: cannot be loaded here)" in result.stderr
    assert "continuing with a golden-path catalog that was not checked" in result.stderr
    assert build.packaged() == BASE
