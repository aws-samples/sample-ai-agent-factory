# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0
"""The golden-path catalog: versions, support windows, and which class an agent's declared path falls in.

Pure rules and one file read. No AWS call, no environment variable.

The catalog is a file that ``build.sh`` puts in the package as
``catalog/golden-paths.json`` (from ``blueprints/golden-paths.json``, or from
the file ``GOLDEN_PATHS_FILE`` names). Its contract is
``schemas/golden-paths-1.0.json``. The rules here are the same ones, plus
the few a JSON Schema cannot state (``SCHEMA_CANNOT_SAY``), and
``tests/test_golden_paths.py`` holds the two together. A file that breaks
them raises ``ConfigError``, which the application answers with a 500 that
says why. It is read once per execution environment.

Everything about an agent here is what its registration *declares*
(``goldenPath`` in the governance document). Nothing verifies it against the
image that is deployed.
"""

from __future__ import annotations

import datetime as dt
import json
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any

from portal_api.config import ConfigError

SCHEMA = "agenticai.golden-paths/1.0"
BASIS = "declared"

SUPPORTED = "supported"
DEPRECATED = "deprecated"
UNSUPPORTED = "unsupported"
# A version the catalog announces for a later day. It is listed, and it is not there yet: nobody can
# start from it, it is never the latest, and an agent that declares it is not on a supported version.
NOT_RELEASED = "not_released"
NOT_IN_CATALOG = "not_in_catalog"
NOT_DECLARED = "not_declared"
# The status of a version on a day.
VERSION_STATUSES = (SUPPORTED, DEPRECATED, UNSUPPORTED, NOT_RELEASED)
# The class of an agent, in the order they are reported.
SUPPORT_CLASSES = (SUPPORTED, DEPRECATED, UNSUPPORTED, NOT_RELEASED, NOT_IN_CATALOG, NOT_DECLARED)

# The kinds ``agenticai init --kind`` accepts (``packages/developer-cli/src/init.ts``, ``ScaffoldKind``).
KINDS = ("task", "chatbot", "langgraph", "crewai", "multi-agent")
MAX_FILE_BYTES = 256 * 1024
MAX_PATHS = 100
MAX_VERSIONS = 100
MAX_TITLE = 128
MAX_FRAMEWORK = 64
MAX_BEST_FIT = 256
MAX_NOTES = 500
# How many agents that declare something the catalog does not list are named in one answer.
MAX_NOT_IN_CATALOG = 50

# ASCII only and applied with ``fullmatch``: ``\d`` would also match digits of other scripts, and
# ``$`` would also match before a final line feed. A name and a version are values a registration
# can declare: at most 128 and 64 characters, as ``schemas/agent-governance-1.0.json`` allows.
NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}", re.ASCII)
VERSION = re.compile(r"[A-Za-z0-9][A-Za-z0-9._+-]{0,63}", re.ASCII)
DATE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", re.ASCII)
DIRECTORY = re.compile(r"[A-Za-z0-9][A-Za-z0-9._/-]{0,255}", re.ASCII)

_ROOT_KEYS = frozenset({"schema", "paths"})
_PATH_KEYS = frozenset({"name", "title", "framework", "kind", "bestFit", "directory", "versions"})
_VERSION_KEYS = frozenset({"version", "released", "supportedUntil", "deprecated", "notes"})
_VERSION_REQUIRED = frozenset({"version", "released"})

# What the parser refuses and the JSON Schema has no way to state.
SCHEMA_CANNOT_SAY = (
    "a date that is not a day of the calendar",
    "an end of support before the release date",
    "a golden path listed twice",
    "a version listed twice in one golden path",
    "a directory that leaves the repository",
)


@dataclass(frozen=True)
class Version:
    version: str
    released: dt.date
    supported_until: dt.date | None = None  # None: no end of support is published
    deprecated: bool = False
    notes: str = ""


@dataclass(frozen=True)
class GoldenPath:
    name: str
    title: str
    framework: str
    kind: str
    best_fit: str
    directory: str
    versions: tuple[Version, ...]

    def version(self, version: str) -> Version | None:
        return next((v for v in self.versions if v.version == version), None)

    def latest(self, today: dt.date) -> Version | None:
        """The version released last, as of ``today``. Of two released on the same day, the one listed later.

        A version whose release date is after ``today`` is announced and
        not released, and is never the latest: a form that offers the
        latest version first must not offer one that does not exist yet.
        ``None`` when the path has no version that is released.
        """
        best: Version | None = None
        for candidate in self.versions:
            if candidate.released > today:
                continue
            if best is None or candidate.released >= best.released:
                best = candidate
        return best


@dataclass(frozen=True)
class Catalog:
    paths: tuple[GoldenPath, ...]

    def path(self, name: str) -> GoldenPath | None:
        return next((p for p in self.paths if p.name == name), None)


# --- reading the file ------------------------------------------------------------------------------


def catalog_file() -> Path | None:
    """Where the catalog is: in the package, or, in a source checkout, the blueprint's own file."""
    here = Path(__file__).resolve()
    candidates = [here.parent.parent / "catalog" / "golden-paths.json"]
    if len(here.parents) > 4:  # api/portal_api/golden_paths.py inside <blueprint>/apps/agent-factory-portal
        candidates.append(here.parents[4] / "blueprints" / "golden-paths.json")
    return next((path for path in candidates if path.is_file()), None)


def load_catalog() -> Catalog:
    """The catalog of this package. Raises ``ConfigError`` when there is none, or it breaks the contract."""
    path = catalog_file()
    if path is None:
        raise ConfigError(
            "the golden-path catalog (catalog/golden-paths.json) is not in the package. Build the API with build.sh"
        )
    return load_file(path)


def load_file(path: str | Path) -> Catalog:
    """The catalog a file states. Raises ``ConfigError`` when it cannot be read, or breaks the contract.

    ``build.sh`` checks the file it puts in the package with this.
    """
    return _load(str(path))


@lru_cache(maxsize=4)
def _load(path: str) -> Catalog:
    # A failure is not kept: the next call reads the file again.
    try:
        raw = Path(path).read_bytes()
    except OSError as exc:
        raise ConfigError(f"the golden-path catalog could not be read ({type(exc).__name__})") from exc
    if len(raw) > MAX_FILE_BYTES:
        raise ConfigError(f"the golden-path catalog is larger than {MAX_FILE_BYTES} bytes")
    try:
        document = json.loads(raw.decode("utf-8"))
    except (ValueError, RecursionError) as exc:
        raise ConfigError("the golden-path catalog is not valid JSON") from exc
    return parse_catalog(document)


def clear_cache() -> None:
    """Forget what was read. For tests: a deployed package never changes its catalog."""
    _load.cache_clear()


def _fail(where: str, problem: str) -> ConfigError:
    return ConfigError(f"the golden-path catalog is invalid: {where} {problem}")


def _shown(names: Iterable[Any]) -> str:
    """A few names of the file for a message: cut short, and never the whole of a long list."""
    listed = sorted(str(name)[:40] for name in names)
    return ", ".join(listed[:5]) + (" and others" if len(listed) > 5 else "")


def _keys(value: Any, where: str, allowed: frozenset[str], required: frozenset[str]) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise _fail(where, "must be an object")
    unknown = set(value) - allowed
    if unknown:
        raise _fail(where, f"has an unknown field: {_shown(unknown)}")
    missing = required - set(value)
    if missing:
        raise _fail(where, f"lacks a required field: {_shown(missing)}")
    return value


def _text(value: Any, where: str, *, maximum: int, minimum: int = 1) -> str:
    if not isinstance(value, str) or not minimum <= len(value) <= maximum:
        raise _fail(where, f"must be text of {minimum} to {maximum} characters")
    return value


def _matching(value: Any, where: str, pattern: re.Pattern[str]) -> str:
    if not isinstance(value, str) or not pattern.fullmatch(value):
        raise _fail(where, f"must match {pattern.pattern}")
    return value


def _date(value: Any, where: str) -> dt.date:
    if not isinstance(value, str) or not DATE.fullmatch(value):
        raise _fail(where, "must be a date written YYYY-MM-DD")
    try:
        return dt.date.fromisoformat(value)
    except ValueError as exc:
        raise _fail(where, "is not a day of the calendar") from exc


def _version(value: Any, where: str) -> Version:
    item = _keys(value, where, _VERSION_KEYS, _VERSION_REQUIRED)
    version = _matching(item["version"], f"{where}.version", VERSION)
    released = _date(item["released"], f"{where}.released")
    until = item.get("supportedUntil")
    supported_until = None if until is None else _date(until, f"{where}.supportedUntil")
    if supported_until is not None and supported_until < released:
        raise _fail(f"{where}.supportedUntil", "is before the release date")
    deprecated = item.get("deprecated", False)
    if not isinstance(deprecated, bool):
        raise _fail(f"{where}.deprecated", "must be true or false")
    return Version(
        version=version,
        released=released,
        supported_until=supported_until,
        deprecated=deprecated,
        notes=_text(item.get("notes", ""), f"{where}.notes", maximum=MAX_NOTES, minimum=0),
    )


def _path(value: Any, where: str) -> GoldenPath:
    item = _keys(value, where, _PATH_KEYS, _PATH_KEYS)
    name = _matching(item["name"], f"{where}.name", NAME)
    kind = item["kind"]
    if not isinstance(kind, str) or kind not in KINDS:
        raise _fail(f"{where}.kind", f"must be one of {', '.join(KINDS)}")
    directory = _matching(item["directory"], f"{where}.directory", DIRECTORY)
    if ".." in directory.split("/"):
        raise _fail(f"{where}.directory", "must not leave the repository")
    listed = item["versions"]
    if not isinstance(listed, list) or not 1 <= len(listed) <= MAX_VERSIONS:
        raise _fail(f"{where}.versions", f"must list 1 to {MAX_VERSIONS} versions")
    versions = tuple(_version(v, f"{where}.versions[{i}]") for i, v in enumerate(listed))
    seen: set[str] = set()
    for version in versions:
        if version.version in seen:
            raise _fail(f"{where}.versions", f"lists version {version.version} more than once")
        seen.add(version.version)
    return GoldenPath(
        name=name,
        title=_text(item["title"], f"{where}.title", maximum=MAX_TITLE),
        framework=_text(item["framework"], f"{where}.framework", maximum=MAX_FRAMEWORK),
        kind=kind,
        best_fit=_text(item["bestFit"], f"{where}.bestFit", maximum=MAX_BEST_FIT),
        directory=directory,
        versions=versions,
    )


def parse_catalog(document: Any) -> Catalog:
    """The catalog a manifest document states. Raises ``ConfigError`` naming the first thing that is wrong."""
    root = _keys(document, "the document", _ROOT_KEYS, _ROOT_KEYS)
    if root["schema"] != SCHEMA:
        raise _fail("schema", f"must be {SCHEMA}")
    listed = root["paths"]
    if not isinstance(listed, list) or len(listed) > MAX_PATHS:
        raise _fail("paths", f"must be a list of at most {MAX_PATHS} golden paths")
    paths = tuple(_path(p, f"paths[{i}]") for i, p in enumerate(listed))
    seen: set[str] = set()
    for path in paths:
        if path.name in seen:
            raise _fail("paths", f"lists the golden path {path.name} more than once")
        seen.add(path.name)
    return Catalog(paths=paths)


# --- the rules --------------------------------------------------------------------------------------


def support_status(version: Version, today: dt.date) -> str:
    """The status of a version on a day.

    ``not_released`` before its release date: the catalog announces it, and
    it is not there yet, whatever else the catalog says of it. From its
    release day on: ``unsupported`` once the end of support has passed;
    else ``deprecated`` when flagged; else ``supported``. The last day of
    support is still supported. No published end means supported.
    """
    if version.released > today:
        return NOT_RELEASED
    if version.supported_until is not None and version.supported_until < today:
        return UNSUPPORTED
    return DEPRECATED if version.deprecated else SUPPORTED


def days_left(version: Version, today: dt.date) -> int | None:
    """Days until the end of support, 0 on its last day.

    None when no end is published, when it has passed, and for a version
    that is not released yet: its support has not begun.
    """
    if version.released > today or version.supported_until is None or version.supported_until < today:
        return None
    return (version.supported_until - today).days


def declared(golden_path: Mapping[str, Any] | None) -> tuple[str, str] | None:
    """The name and version a registration declares, or None when it declares neither."""
    if not isinstance(golden_path, Mapping):
        return None
    name = str(golden_path.get("name") or "").strip()
    version = str(golden_path.get("version") or "").strip()
    return (name, version) if name or version else None


def classify(golden_path: Mapping[str, Any] | None, catalog: Catalog, today: dt.date) -> str:
    """The support class of what a registration declares.

    ``not_declared``: no registration, or one without a golden path.
    ``not_in_catalog``: the name or the version is not listed. Names and
    versions are compared as written, letter for letter. Otherwise the
    status of the declared version today, ``not_released`` included: a
    registration that declares a version the catalog only announces is
    not on a supported version.
    """
    stated = declared(golden_path)
    if stated is None:
        return NOT_DECLARED
    path = catalog.path(stated[0])
    version = path.version(stated[1]) if path is not None else None
    if version is None:
        return NOT_IN_CATALOG
    return support_status(version, today)


@dataclass(frozen=True)
class Declaration:
    """One agent, as far as the catalog is concerned."""

    agent_id: str
    name: str
    golden_path: Mapping[str, Any] | None


def _pct(part: int, whole: int) -> float | None:
    return round(100 * part / whole, 1) if whole else None


def catalog_view(catalog: Catalog, agents: Iterable[Declaration], today: dt.date) -> dict[str, Any]:
    """The catalog with a status per version, and how the given agents spread over the support classes.

    The caller decides which agents count: the service passes the ones the
    caller reads, without those whose obligations are closed. Returns plain
    data in the shape of ``models.portal.GoldenPathCatalog`` (``paths``,
    ``adoption``, ``warnings``).
    """
    by_class = dict.fromkeys(SUPPORT_CLASSES, 0)
    per_version: dict[tuple[str, str], int] = {}
    unlisted: list[dict[str, Any]] = []
    total = 0
    for agent in agents:
        total += 1
        support = classify(agent.golden_path, catalog, today)
        by_class[support] += 1
        stated = declared(agent.golden_path)
        if stated is None:
            continue
        if support == NOT_IN_CATALOG:
            unlisted.append(
                {"agent_id": agent.agent_id, "name": agent.name, "declared": {"name": stated[0], "version": stated[1]}}
            )
        else:
            per_version[stated] = per_version.get(stated, 0) + 1
    on_supported = by_class[SUPPORTED] + by_class[DEPRECATED]
    warnings = []
    if len(unlisted) > MAX_NOT_IN_CATALOG:
        warnings.append(
            f"{len(unlisted)} agents declare a golden path or a version the catalog does not list. "
            f"The first {MAX_NOT_IN_CATALOG} are named."
        )
    paths = []
    for path in catalog.paths:
        latest = path.latest(today)
        paths.append(
            {
                "name": path.name,
                "title": path.title,
                "framework": path.framework,
                "kind": path.kind,
                "best_fit": path.best_fit,
                "directory": path.directory,
                "versions": [
                    {
                        "version": version.version,
                        "released": version.released.isoformat(),
                        "supported_until": version.supported_until.isoformat() if version.supported_until else None,
                        "status": support_status(version, today),
                        "latest": version is latest,
                        "days_left": days_left(version, today),
                        "notes": version.notes,
                        "agents": per_version.get((path.name, version.version), 0),
                    }
                    for version in path.versions
                ],
            }
        )
    return {
        "paths": paths,
        "adoption": {
            "agents_total": total,
            "by_class": by_class,
            "on_supported_version": on_supported,
            "share_of_all_pct": _pct(on_supported, total),
            "share_of_declared_pct": _pct(on_supported, total - by_class[NOT_DECLARED]),
            "not_in_catalog": unlisted[:MAX_NOT_IN_CATALOG],
        },
        "warnings": warnings,
    }
