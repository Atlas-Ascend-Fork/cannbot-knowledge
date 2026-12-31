#!/usr/bin/env python3
# ----------------------------------------------------------------------------------------------------------
# Copyright (c) 2026 Huawei Technologies Co., Ltd.
# This program is free software, you can redistribute it and/or modify it under the terms of
# CANN Open Software License Agreement Version 2.0 (the "License").
# Please refer to the License for details. You may not use this file except in compliance with the License.
# THIS SOFTWARE IS PROVIDED ON AN "AS IS" BASIS, WITHOUT WARRANTIES OF ANY KIND, EITHER EXPRESS OR IMPLIED,
# INCLUDING BUT NOT LIMITED TO NON-INFRINGEMENT, MERCHANTABILITY, OR FITNESS FOR A PARTICULAR PURPOSE.
# See LICENSE in the root of the software repository for the full text of the License.
# ----------------------------------------------------------------------------------------------------------
"""Prepare component search targets when the managed HTTP deployment starts.

The deployer lists targets in ``CANNBOT_MCP_COMPONENT_TARGETS`` as a JSON array of
``component``, ``platform``, ``cann_version`` and optional ``arch``. Each target is
prepared through the component's own CLI entry as the service user, then
``capabilities`` reports the targets that are actually ready. Nothing here knows a
specific component or downloads anything itself; a failing target never stops the
others or the knowledge-card server.
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import sys
import time
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

import component_runner
from component_tools import ARCHIVE_ENV_NAME, CACHE_ENV_NAME, resource_env

SWITCH_ENV = "CANNBOT_MCP_COMPONENT_SEARCH"
TARGETS_ENV = "CANNBOT_MCP_COMPONENT_TARGETS"
REQUIRED_FIELDS = ("component", "platform", "cann_version")
VERSION = re.compile(r"[0-9]+(?:\.[0-9]+)*(?:-[0-9A-Za-z.-]+)?")
# Component IDs, platforms and architectures are plain tokens that never start with "-".
TOKEN = re.compile(r"[0-9A-Za-z_][0-9A-Za-z_.-]*")
# Statuses that mean "this target cannot be served", not "preparation broke".
UNREADY_STATUSES = ("unsupported", "needs_context", "unavailable")
# CLI statuses that may be reported; any other status text is replaced by the command state.
KNOWN_STATUSES = frozenset((*UNREADY_STATUSES, "error", "pending"))
PREPARE_TIMEOUT = 1800
CAPABILITIES_TIMEOUT = 120
MAX_OUTPUT_BYTES = 4 * 1024 * 1024
# Every component command needs a locale and a place for temporary files; server
# secrets, auth state and the caller's environment stay behind.
BASE_ENV = ("PATH", "HOME", "LANG", "LC_ALL", "LC_CTYPE", "TZ", "TMPDIR")
# Only ``prepare`` downloads, so only it sees the certificates and proxies.
DOWNLOAD_ENV = (
    "SSL_CERT_FILE", "SSL_CERT_DIR",
    "HTTP_PROXY", "HTTPS_PROXY", "NO_PROXY", "ALL_PROXY",
    "http_proxy", "https_proxy", "no_proxy", "all_proxy",
)
# The component's cache and archive variables reach a child only through the
# same whitelist the registry loader applied; the deployer re-checks it so a
# stub can never name an MCP setting such as CANNBOT_MCP_AUTH_SECRET.
RESOURCE_ENV = (("cache_env", CACHE_ENV_NAME), ("archive_env", ARCHIVE_ENV_NAME))
FIELDS = ("component", "platform", "cann_version", "arch")


def enabled(env: Mapping[str, str] = os.environ) -> bool:
    """Use the same strict switch before cache preparation and at server boot."""
    value = env.get(SWITCH_ENV, "").strip().lower()
    if value not in ("", "off", "on"):
        raise ValueError(f"invalid {SWITCH_ENV}={env[SWITCH_ENV]!r}; expected on or off")
    return value == "on"


def _target_problem(item: Any) -> dict[str, Any] | None:
    """Describe why one list entry is not a target, without echoing its value."""
    if not isinstance(item, dict):
        return {"reason": "not_object"}
    allowed = (*REQUIRED_FIELDS, "arch")
    if set(item) - set(allowed):
        return {"reason": "unknown_field"}
    missing = [key for key in REQUIRED_FIELDS if not item.get(key)]
    if missing:
        return {"reason": "missing_field", "field": missing[0]}
    for key in allowed:
        value = item.get(key)
        if value is not None and (not isinstance(value, str)
                                  or not (VERSION if key == "cann_version" else TOKEN).fullmatch(value)):
            return {"reason": "invalid_field", "field": key}
    return None


def load_targets(raw: str | None) -> tuple[list[dict[str, str]], list[dict[str, Any]]]:
    """Split the deployer's target list into valid targets and per-position problems.

    A malformed entry is reported by its position and a fixed ``reason`` and never
    echoes the rejected value; the other entries are still deployed.
    """
    text = (raw or "").strip()
    if not text:
        return [], []
    try:
        items = json.loads(text)
    except ValueError:
        return [], [{"reason": "not_json"}]
    if not isinstance(items, list):
        return [], [{"reason": "not_array"}]
    targets, problems = [], []
    for position, item in enumerate(items):
        problem = _target_problem(item)
        if problem is None:
            targets.append({key: item[key] for key in (*REQUIRED_FIELDS, "arch") if item.get(key) is not None})
        else:
            problems.append({"position": position, **problem})
    return targets, problems


def child_environment(tool: Any, env: Mapping[str, str], *, download: bool = False) -> dict[str, str]:
    """Pass only what the component command needs, never the whole service environment."""
    # Both commands locate the prepared index through the cache variable; only the
    # downloading ``prepare`` also sees the archive source, certificates and proxies.
    keys = RESOURCE_ENV if download else RESOURCE_ENV[:1]
    names = [*BASE_ENV, *(DOWNLOAD_ENV if download else ()),
             *(resource_env(getattr(tool, field, None), pattern) for field, pattern in keys)]
    child = {name: env[name] for name in names if name and env.get(name)}
    cache_env = resource_env(getattr(tool, "cache_env", None), CACHE_ENV_NAME)
    if cache_env and getattr(tool, "cache_path", None):
        child[cache_env] = str(tool.cache_path)
    child["PYTHONDONTWRITEBYTECODE"] = "1"
    return child


# ``error_kind`` values the component CLI's ``error_payload`` defines; anything else
# could be free text and is never reported.
KNOWN_ERROR_KINDS = frozenset(("permission", "transient", "execution", "integrity",
                               "configuration", "protocol", "invalid_request"))


def _error_kind(payload: Mapping[str, Any]) -> str | None:
    """Only a kind the component CLI defines, such as ``permission``, is ever reported."""
    kind = payload.get("error_kind")
    return kind if isinstance(kind, str) and kind in KNOWN_ERROR_KINDS else None


def _ready_target(item: Any) -> dict[str, str] | None:
    """Accept a published target only when every field is a plain token or version."""
    if not isinstance(item, dict):
        return None
    target = {}
    for key in ("platform", "cann_version", "arch"):
        value = item.get(key)
        if not isinstance(value, str) or not (VERSION if key == "cann_version" else TOKEN).fullmatch(value):
            return None
        target[key] = value
    return target


def _label(target: Mapping[str, str]) -> str:
    arch = f"/{target['arch']}" if target.get("arch") else ""
    return f"{target['component']} {target['platform']}{arch} {target['cann_version']}"


async def _run(tool: Any, arguments: list[str], root: Path, env: Mapping[str, str],
               timeout: int, *, download: bool = False) -> tuple[str, dict]:
    try:
        run = await component_runner.run_process(
            tool, root, arguments, env=child_environment(tool, env, download=download),
            deadline=asyncio.get_running_loop().time() + timeout, timeout_s=timeout,
            output_limit=MAX_OUTPUT_BYTES, discard_stderr=True,
        )
    except OSError:
        return "execution", {}
    payload = run.payload
    if not isinstance(payload, dict):
        return "protocol" if run.returncode == 0 else "execution", {}
    status = payload.get("status")
    if payload.get("error_kind") == component_runner.TIMEOUT:
        return "timeout", {}
    if payload.get("error_kind") == component_runner.OUTPUT_LIMIT:
        return "protocol", {}
    if isinstance(status, str) and status in KNOWN_STATUSES:
        return status, payload
    if run.returncode == 0 and not payload.get("error_kind"):
        return "ready" if status == "ready" else "ok", payload
    return "execution", payload


def _record(report: dict, log: Callable[[str], None], label: str, category: str, status: str,
             target: Mapping[str, str] | None = None, **details: Any) -> None:
    """Report one failure; ``details`` hold only fixed reason codes and validated fields."""
    failure = {key: target[key] for key in FIELDS if target and target.get(key)}
    details = {key: value for key, value in details.items() if value is not None}
    failure.update(category=category, status=status, **details)
    report["failures"].append(failure)
    suffix = "".join(f" {key}={value}" for key, value in details.items())
    log(f"[component-deploy] {label}: {category} status={status}{suffix}")


async def deploy(root: Path, raw_targets: str | None, *, load_tools: Callable[[Path], Mapping[str, Any]],
           env: Mapping[str, str] = os.environ, log: Callable[[str], None] | None = None) -> dict:
    """Prepare the listed targets, then report the ready targets of every component.

    Failures are classified as ``configuration`` (the list or the component cannot be
    used), ``not_prepared`` (the target is not served) or ``prepare_failed`` (one
    preparation broke). This function never raises for component problems.
    """
    log = log or (lambda line: print(line, file=sys.stderr))
    root = Path(root)
    report: dict = {"components": [], "ready_targets": [], "failures": []}
    try:
        tools = {tool.component: tool for tool in load_tools(root).values()}
    except Exception as exc:
        log(f"[component-deploy] component tools unavailable: {type(exc).__name__}")
        tools = {}
    report["components"] = sorted(tools)
    targets, problems = load_targets(raw_targets)
    for problem in problems:
        label = TARGETS_ENV + (f"[{problem['position']}]" if "position" in problem else "")
        _record(report, log, label, "configuration", "invalid_target", **problem)
    log(f"[component-deploy] component search enabled: components={','.join(report['components']) or 'none'} "
        f"targets={len(targets)}")
    prepared = []
    for target in targets:
        tool = tools.get(target["component"])
        if tool is None:
            _record(report, log, _label(target), "configuration", "no_enabled_tool", target)
            continue
        arguments = ["prepare", "--knowledge-root", str(root), "--component", target["component"],
                     "--platform", target["platform"], "--cann-version", target["cann_version"]]
        if target.get("arch"):
            arguments += ["--arch", target["arch"]]
        # A fresh session per deployment always re-selects the archive snapshot.
        arguments += ["--session-id", f"mcp-deploy-{os.getpid()}-{time.time_ns()}"]
        status, payload = await _run(tool, arguments, root, env, PREPARE_TIMEOUT, download=True)
        if status == "ready":
            prepared.append(target)
        else:
            category = "prepare_failed" if status not in UNREADY_STATUSES else "not_prepared"
            _record(report, log, f"prepare {_label(target)}", category, status, target,
                    error_kind=_error_kind(payload))
    for component in report["components"]:
        arguments = ["capabilities", "--knowledge-root", str(root), "--component", component]
        status, payload = await _run(tools[component], arguments, root, env, CAPABILITIES_TIMEOUT)
        listed = payload.get("ready_targets")
        if (status != "ok" or payload.get("status") != "active" or payload.get("available") is not True
                or not isinstance(listed, list)):
            failure = payload.get("status")
            failure = failure if isinstance(failure, str) and failure in KNOWN_STATUSES else (
                "invalid_capabilities" if status == "ok" else f"capabilities_{status}")
            _record(report, log, f"capabilities {component}", "not_prepared", failure,
                    {"component": component}, error_kind=_error_kind(payload))
            continue
        ready = [{"component": component, **item} for item in map(_ready_target, listed) if item]
        if len(ready) != len(listed):
            log(f"[component-deploy] {component}: {len(listed) - len(ready)} ready target(s) failed validation")
        report["ready_targets"].extend(ready)
        log(f"[component-deploy] ready targets for {component}: "
            + (", ".join(f"{item['platform']}/{item['arch']} {item['cann_version']}" for item in ready) or "none"))
        # Private process state only. Bound the child environment and never
        # forward arbitrary CLI text, even for a malformed capabilities result.
        guards = payload.get("validated_guards", [])
        if isinstance(guards, list) and hasattr(tools[component], "validated_guards"):
            tools[component].validated_guards[:] = [
                value for value in guards[:256] if isinstance(value, str) and re.fullmatch(r"[a-f0-9]{64}", value)
            ]
        errors = payload.get("readiness_errors")
        for error in errors if isinstance(errors, list) else ():
            failed = _ready_target(error)
            target = {"component": component, **(failed or {})}
            label = _label(target) if failed else component
            _record(report, log, f"capabilities {label}", "not_prepared", "not_ready", target,
                    error_kind=_error_kind(error) if isinstance(error, dict) else None)
    for target in prepared:
        if any(target.items() <= item.items() for item in report["ready_targets"]):
            log(f"[component-deploy] prepare {_label(target)}: ready")
        elif not any(target.items() <= item.items() for item in report["failures"]):
            _record(report, log, f"prepare {_label(target)}", "not_prepared", "not_ready", target)
    return report

def with_preparation(app, root: Path, tools: Mapping[str, Any]):
    """Tie one preparation task to the HTTP lifespan. Never delay startup for it."""
    async def prepare():
        try:
            await deploy(root, os.getenv(TARGETS_ENV), load_tools=lambda _: tools)
        except Exception as exc:
            print(f"[deploy] component deployment failed: {type(exc).__name__}", file=sys.stderr)

    async def wrapped(scope, receive, send):
        if scope["type"] != "lifespan":
            return await app(scope, receive, send)
        task = None

        async def on_event(message):
            nonlocal task
            await send(message)
            if message["type"] == "lifespan.startup.complete" and task is None:
                task = asyncio.create_task(prepare(), name="component-prepare")

        try:
            await app(scope, receive, on_event)
        finally:
            if task is not None:
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)

    return wrapped
