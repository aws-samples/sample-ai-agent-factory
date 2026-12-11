# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0
"""A small JSON Schema check for the tests: the keywords the schemas of this package use, and no other.

The package validates with hand-written readers, not with a schema library.
The tests use this to hold a reader and its schema file together: the same
documents, judged by both. ``keywords`` lets a test fail when a schema starts
to use a keyword this check does not know, so that nothing is ignored in silence.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

SCHEMAS = Path(__file__).resolve().parent.parent / "schemas"
# Said about a schema, never checked against a value.
ANNOTATIONS = frozenset({"$schema", "$id", "title", "description"})
KEYWORDS = frozenset(
    {
        "type",
        "const",
        "enum",
        "properties",
        "required",
        "additionalProperties",
        "items",
        "minItems",
        "maxItems",
        "pattern",
        "minLength",
        "maxLength",
    }
)
_TYPES = {"object": dict, "array": list, "string": str, "boolean": bool}


def load(name: str) -> dict[str, Any]:
    return json.loads((SCHEMAS / name).read_text(encoding="utf-8"))


def nodes(schema: dict[str, Any]) -> list[dict[str, Any]]:
    """The schema and every schema inside it."""
    found = [schema]
    for child in schema.get("properties", {}).values():
        found.extend(nodes(child))
    if "items" in schema:
        found.extend(nodes(schema["items"]))
    return found


def keywords(schema: dict[str, Any]) -> set[str]:
    """Every keyword the schema uses anywhere, without the annotations."""
    return {key for node in nodes(schema) for key in node} - ANNOTATIONS


def _is(kind: str, value: Any) -> bool:
    if kind == "null":
        return value is None
    return isinstance(value, _TYPES[kind])


def accepts(schema: dict[str, Any], value: Any) -> bool:
    """Whether ``value`` satisfies ``schema``. A keyword applies only to a value of the type it is about."""
    if "const" in schema and (type(value) is not type(schema["const"]) or value != schema["const"]):
        return False
    if "type" in schema:
        kinds = [schema["type"]] if isinstance(schema["type"], str) else schema["type"]
        if not any(_is(kind, value) for kind in kinds):
            return False
    if "enum" in schema and not (isinstance(value, str) and value in schema["enum"]):
        return False
    if isinstance(value, str):
        if "pattern" in schema:
            pattern = schema["pattern"]
            # Every pattern of these schemas is anchored at both ends, which is ``fullmatch``.
            if not (pattern.startswith("^") and pattern.endswith("$")):
                raise AssertionError(f"a pattern that is not anchored: {pattern}")
            if not re.fullmatch(pattern[1:-1], value):
                return False
        if len(value) < schema.get("minLength", 0) or len(value) > schema.get("maxLength", len(value)):
            return False
    if isinstance(value, list):
        if len(value) < schema.get("minItems", 0) or len(value) > schema.get("maxItems", len(value)):
            return False
        if "items" in schema and not all(accepts(schema["items"], item) for item in value):
            return False
    if isinstance(value, dict):
        properties = schema.get("properties", {})
        if any(name not in value for name in schema.get("required", [])):
            return False
        if schema.get("additionalProperties") is False and set(value) - set(properties):
            return False
        if not all(accepts(properties[name], item) for name, item in value.items() if name in properties):
            return False
    return True
