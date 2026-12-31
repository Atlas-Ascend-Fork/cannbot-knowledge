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

"""Runs one trusted component CLI entrypoint for the MCP server.

The server fixes every execution option (interpreter, entrypoint, knowledge
root, component, subcommand, read-only mode); only the arguments a tool
declaration whitelists reach the process, and they travel as an argv array
without a shell. Results come back as the component's native JSON so the
server can bind snapshot identities before redacting server paths.
"""

from __future__ import annotations

import asyncio
import contextvars
import json
import os
import re
import signal
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Awaitable

import anyio

from component_tools import CACHE_ENV_NAME, ComponentTool, resource_env

SEARCH_SUBCOMMAND = "search"
READ_ONLY_OPTION = "--no-prepare"
# Component processes run behind their own bound so a slow or flooding
# component cannot hold knowledge-card callers. One deadline covers the
# queue wait and the run; the queue wait is additionally capped so a full
# bound rejects promptly instead of holding every caller to the deadline,
# and the queue itself is bounded so a burst rejects instead of piling up.
CONCURRENCY_ENV = "CANNBOT_MCP_COMPONENT_CONCURRENCY"
QUEUE_TIMEOUT_ENV = "CANNBOT_MCP_COMPONENT_QUEUE_TIMEOUT"
QUEUE_DEPTH_ENV = "CANNBOT_MCP_COMPONENT_QUEUE_DEPTH"
TIMEOUT_ENV = "CANNBOT_MCP_COMPONENT_TIMEOUT"
CONCURRENCY_DEFAULT = 4
QUEUE_TIMEOUT_DEFAULT_S = 5.0
QUEUE_DEPTH_DEFAULT = 32
TIMEOUT_DEFAULT_S = 60.0
KILL_GRACE_S = 2.0
EXIT_POLL_S = 0.01
STDOUT_LIMIT = 8 * 1024 * 1024
STDERR_LIMIT = 2000
STDERR_TOTAL_LIMIT = 64 * 1024
# Process environment the component may see: no credentials, tokens or
# unrelated service configuration of the MCP process.
_ENVIRONMENT_PASSTHROUGH = (
    "PATH", "HOME", "LANG", "LC_ALL", "LC_CTYPE", "TMPDIR", "TEMP", "TMP",
    "SYSTEMROOT", "WINDIR",
)
# Fields of native component payloads that only carry server locations.
_PATH_FIELDS = frozenset({"local_path", "root", "data_root", "index_dir", "machine_skill_dir", "search_script"})
# argparse's own rule for a value that looks negative yet stays data.
NEGATIVE_NUMBER = re.compile(r"-\d+|-\d*\.\d+")
REDACTED = "<redacted>"
OVERLOADED = "overloaded"
TIMEOUT = "timeout"
OUTPUT_LIMIT = "output_limit"
NO_PROCESS_RETURN_CODE = -1
# Stage timings the server's call log publishes for one component call.
run_timing: contextvars.ContextVar[dict[str, float] | None] = contextvars.ContextVar(
    "cannbot_mcp_component_run_timing", default=None
)


class ComponentInputError(ValueError):
    """Call arguments that the tool declaration does not accept."""


@dataclass(frozen=True)
class ComponentRunResult:
    """One finished CLI run; ``payload`` is the native JSON or None."""

    returncode: int
    payload: dict[str, Any] | None
    stderr: str

    @classmethod
    def failed(cls, kind: str, message: str, returncode: int = NO_PROCESS_RETURN_CODE) -> ComponentRunResult:
        """Protection outcome in the component's own error shape so the server
        passes ``error_kind`` through without learning the process details."""
        return cls(returncode=returncode, payload={"status": "error", "error_kind": kind, "error": message}, stderr="")


class ComponentRunner:
    """Bounded capacity shared by every component call of one server."""

    def __init__(
        self, *, concurrency: int = CONCURRENCY_DEFAULT, queue_timeout_s: float = QUEUE_TIMEOUT_DEFAULT_S,
        timeout_s: float = TIMEOUT_DEFAULT_S, output_limit: int = STDOUT_LIMIT,
        queue_depth: int = QUEUE_DEPTH_DEFAULT,
    ) -> None:
        self.queue_timeout_s = queue_timeout_s
        self.timeout_s = timeout_s
        self.output_limit = output_limit
        self.queue_depth = max(0, queue_depth)
        self._slots = asyncio.Semaphore(max(1, concurrency))
        self._inflight = 0
        self._capacity = max(1, concurrency) + self.queue_depth

    @classmethod
    def from_environment(cls) -> ComponentRunner:
        return cls(
            concurrency=_env_int(CONCURRENCY_ENV, CONCURRENCY_DEFAULT),
            queue_timeout_s=_env_float(QUEUE_TIMEOUT_ENV, QUEUE_TIMEOUT_DEFAULT_S),
            timeout_s=_env_float(TIMEOUT_ENV, TIMEOUT_DEFAULT_S),
            queue_depth=_env_int(QUEUE_DEPTH_ENV, QUEUE_DEPTH_DEFAULT),
        )

    async def run(self, tool: ComponentTool, root: Path, argv: list[str]) -> ComponentRunResult:
        timing = run_timing.get()
        entered = time.perf_counter()
        # The queue holds only the calls beyond the running ones, so a depth
        # of 0 still admits a call whenever a slot is free.
        if self._inflight >= self._capacity:
            return self._rejected(timing, entered, f"the component queue is full ({self.queue_depth}); retry later")
        self._inflight += 1
        try:
            loop = asyncio.get_running_loop()
            deadline = loop.time() + self.timeout_s
            try:
                await asyncio.wait_for(
                    self._slots.acquire(), min(self.queue_timeout_s, max(0.0, deadline - loop.time()))
                )
            except asyncio.TimeoutError:
                return self._rejected(
                    timing, entered, f"every component slot was busy for {self.queue_timeout_s:g}s; retry later"
                )
            _stamp(timing, "queue_ms", entered)
            try:
                return await run_process(tool, root, argv, env=_environment(tool), deadline=deadline,
                                         timeout_s=self.timeout_s, output_limit=self.output_limit)
            finally:
                # Reached once the process group is confirmed gone (or never started).
                self._slots.release()
        finally:
            self._inflight -= 1

    def _rejected(self, timing: dict[str, float] | None, entered: float, message: str) -> ComponentRunResult:
        _stamp(timing, "queue_ms", entered)
        return ComponentRunResult.failed(OVERLOADED, message)


async def run_process(
    tool: ComponentTool, root: Path, argv: list[str], *, env: dict[str, str], deadline: float,
    timeout_s: float, output_limit: int, discard_stderr: bool = False,
) -> ComponentRunResult:
    """Shared process group, timeout, cancellation and output limits for deployment and requests."""
    started = time.perf_counter()
    process = await asyncio.create_subprocess_exec(
        sys.executable, str(tool.entrypoint), *argv,
        cwd=str(root), env=env, stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL if discard_stderr else asyncio.subprocess.PIPE,
        start_new_session=True,
    )
    try:
        stdout, stderr = await asyncio.wait_for(
            _collect(process, output_limit), max(0.0, deadline - asyncio.get_running_loop().time())
        )
    except asyncio.CancelledError:
        await _uninterrupted(_terminate(process))
        raise
    except (asyncio.TimeoutError, _OutputExceeded) as exc:
        returncode = await _uninterrupted(_terminate(process))
        if isinstance(exc, _OutputExceeded):
            return ComponentRunResult.failed(
                OUTPUT_LIMIT, f"the component produced more than {output_limit} bytes", returncode
            )
        return ComponentRunResult.failed(
            TIMEOUT, f"the component exceeded the {timeout_s:g}s limit and was terminated", returncode
        )
    finally:
        # Also on a deadline, overflow or cancellation: how long the slot was held.
        _stamp(run_timing.get(), "execute_ms", started)
    return ComponentRunResult(
        returncode=process.returncode,
        payload=_payload(stdout),
        stderr=stderr.decode("utf-8", errors="replace")[-STDERR_LIMIT:],
    )


_RUNNER: ComponentRunner | None = None


def _default_runner() -> ComponentRunner:
    global _RUNNER
    if _RUNNER is None:
        _RUNNER = ComponentRunner.from_environment()
    return _RUNNER


async def run_component_cli(tool: ComponentTool, root: Path, argv: list[str]) -> ComponentRunResult:
    """Run ``tool``'s entrypoint with ``argv`` and collect its JSON output."""
    return await _default_runner().run(tool, root, argv)


class _OutputExceeded(Exception):
    """The component wrote more than the server keeps."""


async def _collect(process: asyncio.subprocess.Process, limit: int) -> tuple[bytes, bytes]:
    readers = [
        asyncio.ensure_future(_read(process.stdout, limit, tail=False)),
        asyncio.ensure_future(_read(process.stderr, STDERR_TOTAL_LIMIT, tail=True)),
    ]
    try:
        stdout, stderr = await asyncio.gather(*readers)
    finally:
        for reader in readers:
            reader.cancel()
    await process.wait()
    return stdout, stderr


async def _read(stream: asyncio.StreamReader | None, limit: int, *, tail: bool) -> bytes:
    if stream is None:
        return b""
    data = bytearray()
    seen = 0
    while True:
        chunk = await stream.read(64 * 1024)
        if not chunk:
            return bytes(data)
        seen += len(chunk)
        if tail:
            data += chunk
            del data[:-limit]
        elif len(data) < limit:
            data += chunk[:limit - len(data)]
        if seen > limit:
            raise _OutputExceeded


async def _uninterrupted(awaitable: Awaitable[Any]) -> Any:
    """Wait for cleanup that must finish however often the caller is cancelled.

    AnyIO re-cancels the calling task at every checkpoint of a cancelled
    scope, so a plain ``await`` (or ``shield``) would abandon the cleanup,
    and absorbing each delivery in a loop pins a core for the whole wait.
    The work runs as a task of its own, which that cancellation never
    reaches, a shielded scope keeps the AnyIO deliveries out of the loop,
    and the loop still absorbs the plain ``Task.cancel()`` of an asyncio
    caller until the work has finished."""
    task = asyncio.ensure_future(awaitable)
    with anyio.CancelScope(shield=True):
        while not task.done():
            try:
                await asyncio.shield(task)
            except asyncio.CancelledError:
                continue
    return task.result()


async def _terminate(process: asyncio.subprocess.Process) -> int:
    """Stop the component's process group and confirm the leader is gone."""
    _signal_group(process.pid, signal.SIGTERM)
    await _exited(process)
    # Descendants may outlive a leader that honoured SIGTERM.
    _signal_group(process.pid, signal.SIGKILL)
    await _exited(process)
    # Release the pipes first: after an output flood a paused, unread pipe
    # would keep ``wait()`` pending even though the process is gone. The
    # wait itself then confirms the kill was reaped before the slot frees.
    transport = getattr(process, "_transport", None)
    if transport is not None:
        transport.close()
    await process.wait()
    return process.returncode if process.returncode is not None else NO_PROCESS_RETURN_CODE


async def _exited(process: asyncio.subprocess.Process) -> bool:
    """Whether the leader was reaped within ``KILL_GRACE_S``.

    The exit is read from ``returncode``, which the child watcher sets on
    its own; ``wait()`` additionally waits for every pipe to disconnect."""
    loop = asyncio.get_running_loop()
    deadline = loop.time() + KILL_GRACE_S
    while process.returncode is None:
        if loop.time() >= deadline:
            return False
        await asyncio.sleep(EXIT_POLL_S)
    return True


def _signal_group(pid: int, sig: int) -> None:
    try:
        os.killpg(pid, sig)
    except ProcessLookupError:
        pass
    except AttributeError:
        try:
            os.kill(pid, sig)
        except ProcessLookupError:
            pass


def _stamp(timing: dict[str, float] | None, key: str, started: float) -> None:
    if timing is not None:
        timing[key] = (time.perf_counter() - started) * 1000


def _env_int(name: str, default: int) -> int:
    try:
        return int((os.environ.get(name) or "").strip() or default)
    except ValueError:
        return default


def _env_float(name: str, default: float) -> float:
    try:
        value = float((os.environ.get(name) or "").strip() or default)
    except ValueError:
        return default
    return value if value > 0 else default


def checked_arguments(tool: ComponentTool, arguments: Any) -> dict[str, Any]:
    """Return ``arguments`` once they are exactly what the declaration allows."""
    if not isinstance(arguments, dict):
        raise ComponentInputError("arguments must be an object")
    unknown = sorted(str(key) for key in arguments if key not in tool.parameters)
    if unknown:
        # Client-supplied names may be sensitive; only the count is reported.
        raise ComponentInputError(f"{len(unknown)} unsupported argument(s)")
    for error in tool.validator.iter_errors(arguments):
        raise ComponentInputError(_describe(error)) from None
    return arguments


def search_command(tool: ComponentTool, root: Path, arguments: dict[str, Any]) -> list[str]:
    """argv of one read-only component search behind the fixed server options."""
    return [
        SEARCH_SUBCOMMAND, "--knowledge-root", str(root), "--component", tool.component,
        READ_ONLY_OPTION, *_forwarded(arguments),
    ]


def _forwarded(arguments: dict[str, Any]) -> list[str]:
    argv: list[str] = []
    for name, value in arguments.items():
        if value is None:
            continue
        flag = "--" + name.replace("_", "-")
        if isinstance(value, bool):
            if value:
                argv.append(flag)
            continue
        if isinstance(value, list):
            if any(str(item).startswith("-") and not NEGATIVE_NUMBER.fullmatch(str(item)) for item in value):
                # argparse would read such an item as another option; a plain negative
                # number is the one option-like spelling it keeps as a value.
                raise ComponentInputError(f"argument {name!r} must not contain values starting with '-'")
            argv += [flag, *(str(item) for item in value)]
            continue
        if isinstance(value, float) and value.is_integer():
            value = int(value)
        # ``--flag=value`` keeps a value that starts with '-' data, not an option.
        argv.append(f"{flag}={value}")
    return argv


def _describe(error: Any) -> str:
    if error.validator == "required":
        missing = sorted(str(name) for name in error.validator_value if name not in error.instance)
        return "missing required argument(s): " + ", ".join(missing)
    name = ".".join(str(part) for part in error.absolute_path)
    return f"argument {name!r} violates {error.validator}"


def _environment(tool: ComponentTool) -> dict[str, str]:
    environment = {name: os.environ[name] for name in _ENVIRONMENT_PASSTHROUGH if os.environ.get(name)}
    # The registry loader already applied this whitelist; a tool object built
    # elsewhere gets the same check before its cache location is handed over.
    cache_env = resource_env(tool.cache_env, CACHE_ENV_NAME)
    if cache_env and (cache := getattr(tool, "cache_path", None) or os.getenv(cache_env)):
        environment[cache_env] = str(cache)
    if guards := getattr(tool, "validated_guards", None):
        environment["_CANNBOT_MCP_VALIDATED_GUARDS"] = ",".join(guards)
    environment["PYTHONIOENCODING"] = "utf-8"
    environment["PYTHONDONTWRITEBYTECODE"] = "1"
    return environment


def _payload(stdout: bytes) -> dict[str, Any] | None:
    try:
        payload = json.loads(stdout)
    except ValueError:
        return None
    return payload if isinstance(payload, dict) else None


def redact(value: Any, prefixes: tuple[str, ...]) -> Any:
    """Copy of a native payload without fields and strings carrying server paths.

    Locations under the payload's own ``root`` become relative to it first,
    so a hit's header location reads ``include/foo.h`` rather than a redacted
    server path with the component's private layout still attached.
    """
    root = value.get("root") if isinstance(value, dict) else None
    relative = root.rstrip("/\\") + "/" if isinstance(root, str) and root else ""
    return _redact(value, prefixes, relative)


def _redact(value: Any, prefixes: tuple[str, ...], relative: str) -> Any:
    if isinstance(value, dict):
        return {key: _redact(item, prefixes, relative) for key, item in value.items() if key not in _PATH_FIELDS}
    if isinstance(value, list):
        return [_redact(item, prefixes, relative) for item in value]
    if isinstance(value, str):
        if relative and value.startswith(relative):
            return value[len(relative):]
        for prefix in prefixes:
            value = value.replace(prefix, REDACTED)
    return value
