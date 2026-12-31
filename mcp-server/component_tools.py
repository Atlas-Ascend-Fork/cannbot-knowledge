#!/usr/bin/env python3
# ----------------------------------------------------------------------------------------------------------
# Copyright (c) 2026 Huawei Technologies Co., Ltd.
# This program is free software, you can redistribute it and/or modify it under the terms of
# CANN Open Software License Agreement Version 2.0 (the "License").
# Please refer to the License for details. You may not use this file except in compliance with
# the License.
# THIS SOFTWARE IS PROVIDED ON AN "AS IS" BASIS, WITHOUT WARRANTIES OF ANY KIND, EITHER EXPRESS OR IMPLIED,
# INCLUDING BUT NOT LIMITED TO NON-INFRINGEMENT, MERCHANTABILITY, OR FITNESS FOR A PARTICULAR PURPOSE.
# See LICENSE in the root of the software repository for the full text of the License.
# ----------------------------------------------------------------------------------------------------------

"""Component search tools declared by the trusted registry of one knowledge root.

The server never imports a component. load_tools reads the registry under
the original knowledge root once at startup and turns every active entry
that names a tool declaration and a Python entrypoint into a validated
ComponentTool. A declaration that is unsafe or malformed is skipped with a
diagnostic naming only the component and a reason, so one broken component
never hides the built-in tools or the other components.

Validation happens here, once at startup; nothing is re-read per request.
"""

from __future__ import annotations

import math
import os
import shlex
import stat
import re
import sys
from collections.abc import Collection
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Any

import jsonschema
import yaml

REGISTRY_RELPATH = PurePosixPath("governance/schemas/component_search.yaml")
TOOL_DIRECTORY = "component_mcp_tools"
SHARED_READ_TOOL = "read_component_document"
BUILTIN_TOOL_NAMES = frozenset({"discover", "search", "read_card"})
# CLI options the server fixes itself or reserves for its own use (the
# read-only search it runs and the shared document read); a declaration must
# not expose any of them as a query parameter, under either spelling.
RESERVED_PARAMETERS = frozenset({
    "help", "knowledge_root", "registry", "component", "archive_url",
    "session_id", "refresh", "output", "no_prepare",
    "cache", "read_only", "json", "json_output", "paths", "follow_links",
    "max_bytes", "result", "source_commit",
})
RESERVED_OPTIONS = frozenset(name.replace("_", "-") for name in RESERVED_PARAMETERS)
TOOL_NAME = re.compile(r"[A-Za-z0-9_-]{1,64}")
IDENTIFIER = re.compile(r"[A-Za-z0-9_.-]{1,64}")
# A query parameter becomes one long option: its name must be a single
# identifier, so that no "=" or option prefix can be smuggled into the argv.
PROPERTY_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
# Words marking an environment variable as a credential. The server hands the
# value of cache_env and archive_env to the component process, so neither may
# be one of them, name an MCP server setting, or leave its own CANNBOT_..._ form.
SENSITIVE_ENV_WORDS = frozenset({
    "TOKEN", "TOKENS", "SECRET", "SECRETS", "PASSWORD", "PASSWD", "CREDENTIAL", "CREDENTIALS",
    "PRIVATE", "KEY", "KEYS", "AUTH", "OAUTH", "COOKIE",
})
CACHE_ENV_NAME = re.compile(r"CANNBOT_(?!MCP_)[A-Z0-9]+(?:_[A-Z0-9]+)*_CACHE")
ARCHIVE_ENV_NAME = re.compile(r"CANNBOT_(?!MCP_)[A-Z0-9]+(?:_[A-Z0-9]+)*_ARCHIVE_URL")
JSON_SCALARS = (str, int, float, bool, type(None))


class DeclarationError(ValueError):
    """A registry entry, declaration or entrypoint that cannot be trusted.

    The message is a stable snake_case reason that is safe to log; it never
    carries a path, declaration content or exception text.
    """


@dataclass(frozen=True)
class ComponentTool:
    """One validated component tool: what the server advertises and runs."""

    name: str
    component: str
    entrypoint: Path
    description: str
    schema: dict[str, Any]
    parameters: frozenset[str]
    validator: Any
    cache_env: str = ""
    archive_env: str = ""
    cache_path: Path | None = None
    validated_guards: list[str] = field(default_factory=list, repr=False, compare=False)


def resource_env(value: Any, pattern: re.Pattern[str]) -> str:
    """A declared resource variable name (cache or archive source) when it is a
    component-scoped ``CANNBOT_...`` name that is neither an MCP setting nor a
    credential; ``""`` for anything else.

    Loading rejects a declaration whose name fails here; every consumer that
    hands the variable to a process checks through this same function, so a
    tool object built elsewhere cannot bypass the check.
    """
    if value in (None, ""):
        return ""
    if (not isinstance(value, str) or not pattern.fullmatch(value)
            or set(value.split("_")) & SENSITIVE_ENV_WORDS):
        return ""
    return value


class CacheConflict(ValueError):
    """Continuing deployment could discard a component publication."""


def _trusted(path: Path, *, recursive: bool = False) -> None:
    """Root must not execute scripts supplied through another account's writable tree."""
    if getattr(os, "geteuid", lambda: -1)() != 0:
        return

    def check(item: Path, ancestor: bool = False) -> None:
        info = item.lstat()
        sticky_parent = ancestor and stat.S_ISDIR(info.st_mode) and info.st_mode & stat.S_ISVTX
        if (info.st_uid != 0 or stat.S_ISLNK(info.st_mode)
                or (info.st_mode & 0o022 and not sticky_parent)):
            raise DeclarationError("untrusted_component_path")

    for parent in reversed(path.parents):
        if parent.exists() or parent.is_symlink():
            check(parent, ancestor=True)
    if path.exists() or path.is_symlink():
        check(path)
        if recursive and path.is_dir():
            for child in path.rglob("*"):
                check(child)


def _cache_location(root: Path, entry: dict) -> Path | None:
    # Match the CLI's working directory and project configuration. Pin the
    # validated value in both child environments even if configuration changes.
    key = resource_env(entry.get("cache_env"), CACHE_ENV_NAME)
    value = os.getenv(key) if key else None
    if key and not value:
        for parent in (root, *root.parents):
            config = parent / ".cannbot/knowledge.env"
            if config.is_file():
                _trusted(config)
                for line in config.read_text(encoding="utf-8").splitlines():
                    for token in shlex.split(line, comments=True):
                        if token.startswith(key + "="):
                            value = token.split("=", 1)[1]
                            break
                    if value is not None:
                        break
            if value is not None:
                break
    value = entry.get("cache_dir") if value is None else value
    if value is None:
        return None
    try:
        return root / Path(value).expanduser()
    except (OSError, RuntimeError, TypeError):
        raise DeclarationError("unresolved_cache_path") from None


def _check_storage(root: Path, directory: Path) -> None:
    actual = directory.resolve()
    artifacts = (root / "artifacts").resolve()
    managed = (artifacts / "mcp-cache").resolve()
    if actual.is_relative_to(managed) or managed.is_relative_to(actual):
        raise CacheConflict("component storage overlaps the managed MCP cache; move it before startup")
    if not actual.is_relative_to(artifacts) or not artifacts.is_relative_to(root):
        raise DeclarationError("invalid_component_storage")
    _trusted(directory, recursive=True)


def load_tools(
    root: Path, *, reserved_names: Collection[str] = ()
) -> dict[str, ComponentTool]:
    """Validated tools of the active components under ``root``, keyed by name.

    ``reserved_names`` are tool names the caller already serves; a component
    tool never replaces them, the built-in tools, the shared read tool or an
    earlier component.
    """
    tools: dict[str, ComponentTool] = {}
    taken = set(reserved_names) | BUILTIN_TOOL_NAMES | {SHARED_READ_TOOL}
    try:
        root = root.resolve()
        entries, downloads = _active_entries(root)
        if downloads:
            _check_storage(root, root / downloads)
    except CacheConflict:
        raise
    except Exception as exc:
        print(f"cannbot-mcp: component registry is unusable ({_reason(exc)})", file=sys.stderr)
        return tools
    for component, entry in entries.items():
        try:
            tool = _load_tool(root, component, entry)
        except CacheConflict:
            raise
        except Exception as exc:
            # Whatever is wrong with one entry, the others must still load.
            _skip(component, _reason(exc))
            continue
        if tool.name in taken:
            _skip(component, "duplicate_tool_name")
            continue
        taken.add(tool.name)
        tools[tool.name] = tool
    return tools


def _skip(component: str, reason: str) -> None:
    safe = component if IDENTIFIER.fullmatch(component) else "?"
    print(f"cannbot-mcp: component {safe!r} is skipped: {reason}", file=sys.stderr)


def _reason(error: Exception) -> str:
    """Stable, log-safe category of a failure."""
    if isinstance(error, DeclarationError):
        return str(error)
    if isinstance(error, OSError):
        return "unreadable"
    if isinstance(error, yaml.YAMLError):
        return "malformed_yaml"
    return "invalid_declaration"


def _active_entries(root: Path) -> tuple[dict[str, dict[str, Any]], str | None]:
    _trusted(root / REGISTRY_RELPATH)
    registry = yaml.safe_load(_plain_file(root, REGISTRY_RELPATH).read_text(encoding="utf-8"))
    components = registry.get("components") if isinstance(registry, dict) else None
    if not isinstance(components, dict):
        raise DeclarationError("invalid_registry")
    active: dict[str, dict[str, Any]] = {}
    for name, entry in components.items():
        declared = entry.get("mcp") if isinstance(entry, dict) else None
        if (isinstance(name, str) and isinstance(entry, dict) and entry.get("status") == "active"
                and isinstance(declared, dict) and "tool" in declared and "entrypoint" in declared):
            active[name] = entry
    return active, (registry.get("archive") or {}).get("download_cache")


def _load_tool(root: Path, component: str, entry: dict[str, Any]) -> ComponentTool:
    declared = entry["mcp"]
    tool_relative = _relative(declared["tool"])
    if tool_relative.parts[0] != TOOL_DIRECTORY or tool_relative.suffix not in {".yaml", ".yml"}:
        raise DeclarationError("unsafe_path")
    tool_path = _plain_file(root / REGISTRY_RELPATH.parent, tool_relative)
    entrypoint = _plain_file(root, _relative(declared["entrypoint"]))
    if entrypoint.suffix != ".py":
        raise DeclarationError("unsafe_path")
    cache = _cache_location(root, entry)
    if cache is not None:
        _check_storage(root, cache)
    _trusted(tool_path)
    _trusted(entrypoint)
    document = yaml.safe_load(tool_path.read_text(encoding="utf-8"))
    if not isinstance(document, dict):
        raise DeclarationError("invalid_declaration")
    name = document.get("name")
    if not isinstance(name, str) or not TOOL_NAME.fullmatch(name):
        raise DeclarationError("invalid_declaration")
    description = document.get("description")
    schema = document.get("inputSchema")
    if not isinstance(description, str) or not isinstance(schema, dict):
        raise DeclarationError("invalid_declaration")
    if schema.get("type") != "object" or not isinstance(schema.get("properties"), dict):
        raise DeclarationError("invalid_schema")
    for prop in schema["properties"]:
        key = prop.replace("_", "-") if isinstance(prop, str) else ""
        if key in RESERVED_OPTIONS:
            raise DeclarationError("reserved_parameter")
        if not isinstance(prop, str) or not PROPERTY_NAME.fullmatch(prop):
            raise DeclarationError("invalid_property_name")
    if not isinstance(schema.get("$schema", ""), str) or _unsafe_schema(schema):
        raise DeclarationError("invalid_schema")
    try:
        validator_class = jsonschema.validators.validator_for(schema)
        validator_class.check_schema(schema)
    except Exception:
        raise DeclarationError("invalid_schema") from None
    for field, pattern in (("cache_env", CACHE_ENV_NAME), ("archive_env", ARCHIVE_ENV_NAME)):
        if entry.get(field) not in (None, "") and not resource_env(entry[field], pattern):
            raise DeclarationError(f"invalid_{field}")
    return ComponentTool(
        name=name,
        component=component,
        entrypoint=entrypoint,
        description=description,
        schema=schema,
        parameters=frozenset(schema["properties"]),
        validator=validator_class(schema),
        cache_env=entry.get("cache_env") or "",
        archive_env=entry.get("archive_env") or "",
        cache_path=cache.resolve() if cache else None,
    )


def _relative(value: Any) -> PurePosixPath:
    if not isinstance(value, str) or not value.strip():
        raise DeclarationError("unsafe_path")
    relative = PurePosixPath(value)
    if (not relative.parts or relative.is_absolute() or ".." in relative.parts
            or "\\" in value or ":" in value):
        raise DeclarationError("unsafe_path")
    return relative


def _plain_file(boundary: Path, relative: PurePosixPath) -> Path:
    """Path of a regular file reached from ``boundary`` without a symlink."""
    current = boundary.resolve()
    for part in relative.parts:
        current /= part
        if current.is_symlink():
            raise DeclarationError("unsafe_path")
    if not current.is_file():
        raise DeclarationError("not_found")
    return current


def _unsafe_schema(node: Any, ancestors: frozenset[int] = frozenset()) -> bool:
    """Whether ``node`` is recursive, references another document or is not
    JSON: the schema is advertised and applied exactly as declared."""
    if isinstance(node, (dict, list)):
        if id(node) in ancestors:
            return True
        ancestors = ancestors | {id(node)}
        if isinstance(node, list):
            return any(_unsafe_schema(item, ancestors) for item in node)
        for key, value in node.items():
            if not isinstance(key, str):
                return True
            if key in ("$ref", "$dynamicRef") and (not isinstance(value, str) or not value.startswith("#")):
                return True
            if _unsafe_schema(value, ancestors):
                return True
        return False
    if isinstance(node, float):
        return not math.isfinite(node)
    return not isinstance(node, JSON_SCALARS)
