# ----------------------------------------------------------------------------------------------------------
# Copyright (c) 2026 Huawei Technologies Co., Ltd.
# This program is free software, you can redistribute it and/or modify it under the terms of
# CANN Open Software License Agreement Version 2.0 (the "License").
# Please refer to the License for details. You may not use this file except in compliance with
# the License.
# THIS SOFTWARE IS PROVIDED ON AN "AS IS" BASIS, WITHOUT WARRANTIES OF ANY EXPRESS OR IMPLIED,
# INCLUDING BUT NOT LIMITED TO NON-INFRINGEMENT, MERCHANTABILITY, OR FITNESS FOR A PARTICULAR PURPOSE.
# See LICENSE in the root of the software repository for the full text of the License.
# ----------------------------------------------------------------------------------------------------------

"""Component process isolation behind the shared component call entry.

Every scenario runs the real ``run_component_cli`` against an offline stub
entrypoint: a slow component hits the deadline, a flooding one exceeds the
output bound, a queued caller is rejected and a cancelled caller releases
its slot. One test drives the real MCP SDK client to show a knowledge-card
call still completes next to a slow component and the call log names the
stage timings and the failure without server paths.
"""
from __future__ import annotations

import asyncio
import dataclasses
import json
import os
import sys
import tempfile
import textwrap
import time
import unittest
from pathlib import Path
from unittest import mock

import jsonschema

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT))
sys.path.insert(0, str(REPO_ROOT / "mcp-server"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import component_runner  # noqa: E402
import component_tools  # noqa: E402
import server  # noqa: E402
from test_component_tools import DEMO_DECLARATION, active, sdk_tools, synthetic_root  # noqa: E402
from test_retrieval_engine import engine_fixture_root  # noqa: E402

# Offline stub component: ``--mode`` selects the behaviour, ``--pid-file``
# and ``--child-pid`` report the PIDs whose death the tests verify. A call
# without ``--mode``, as the server forwards it, is a slow query.
STUB = textwrap.dedent(
    '''\
    import json, os, signal, subprocess, sys, time
    from pathlib import Path

    args = sys.argv[1:]

    def value(flag):
        return args[args.index(flag) + 1]

    if "--pid-file" in args:
        Path(value("--pid-file")).write_text(str(os.getpid()))
    if "--child-pid" in args:
        child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
        Path(value("--child-pid")).write_text(str(child.pid))
    mode = value("--mode") if "--mode" in args else "slow"
    if mode in ("flood", "stubborn"):
        signal.signal(signal.SIGTERM, signal.SIG_IGN)
    if mode == "env":
        print(json.dumps({"environ": sorted(os.environ)}))
        sys.exit(0)
    if mode == "flood":
        while True:
            print("x" * 65536, flush=True)
    if mode in ("slow", "stubborn"):
        time.sleep(60)
    print(json.dumps({"schema": "stub-results/1", "status": "ready", "count": 0, "results": []}))
    '''
)


def argv(mode: str, **files: Path) -> list[str]:
    command = ["search", "--mode", mode]
    for flag, path in files.items():
        command += ["--" + flag.replace("_", "-"), str(path)]
    return command


class RunnerCase(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        (self.root / "stub.py").write_text(STUB, encoding="utf-8")
        self.tool = component_tools.ComponentTool(
            name="stub", component="stub", entrypoint=self.root / "stub.py", description="",
            schema={}, parameters=frozenset(), validator=None, cache_env="CANNBOT_ASC_DEVKIT_CACHE",
        )
        self.saved_runner = component_runner._RUNNER
        self.addCleanup(setattr, component_runner, "_RUNNER", self.saved_runner)

    def runner(self, **budgets: object) -> None:
        component_runner._RUNNER = component_runner.ComponentRunner(**budgets)

    def run_cli(self, mode: str, **files: Path) -> component_runner.ComponentRunResult:
        command = argv(mode, **files)
        return asyncio.run(component_runner.run_component_cli(self.tool, self.root, command))

    def assert_dead(self, pid_file: Path) -> None:
        pid = int(pid_file.read_text())
        for _ in range(50):
            try:
                state = (Path("/proc") / str(pid) / "stat").read_text().rsplit(")", 1)[1].split()[0]
            except OSError:
                return
            if state == "Z":
                return
            time.sleep(0.1)
        self.fail(f"process {pid} outlived its component call")

    def test_deadline_reclaims_the_component_and_keeps_the_slot_usable(self) -> None:
        self.runner(timeout_s=0.5)
        pid_file = self.root / "stub.pid"
        timing: dict[str, float] = {}

        async def scenario() -> component_runner.ComponentRunResult:
            component_runner.run_timing.set(timing)
            return await component_runner.run_component_cli(self.tool, self.root, argv("slow", pid_file=pid_file))

        run = asyncio.run(scenario())
        self.assertEqual((run.returncode < 0, run.payload), (
            True, {"status": "error", "error_kind": "timeout", "error": run.payload["error"]},
        ))
        self.assertEqual(set(timing), {"queue_ms", "execute_ms"})
        self.assert_dead(pid_file)
        self.assertEqual(self.run_cli("ok").payload["schema"], "stub-results/1")

    @mock.patch.object(component_runner, "KILL_GRACE_S", 0.1)
    def test_output_limit_reclaims_the_whole_process_group(self) -> None:
        self.runner(output_limit=64 * 1024)
        child_pid = self.root / "child.pid"
        run = self.run_cli("flood", child_pid=child_pid)
        self.assertEqual((run.returncode < 0, run.payload["error_kind"]), (True, "output_limit"))
        self.assert_dead(child_pid)
        self.assertEqual(self.run_cli("ok").returncode, 0)

    def test_queue_is_bounded_rejected_and_cancellation_frees_the_slot(self) -> None:
        self.runner(concurrency=1, queue_timeout_s=0.2, queue_depth=1, timeout_s=5)

        async def scenario() -> component_runner.ComponentRunResult:
            timing: dict[str, float] = {}

            async def call(mode: str) -> component_runner.ComponentRunResult:
                component_runner.run_timing.set(timing)
                return await component_runner.run_component_cli(self.tool, self.root, argv(mode))

            slow = asyncio.create_task(call("slow"))
            await asyncio.sleep(0.2)
            waiting = asyncio.create_task(call("slow"))
            await asyncio.sleep(0.05)
            flooded = await call("ok")
            self.assertEqual((flooded.payload["error_kind"], set(timing)), ("overloaded", {"queue_ms"}))
            self.assertIn("queue is full", flooded.payload["error"])
            rejected = await waiting
            self.assertEqual((rejected.returncode, rejected.payload["error_kind"]), (-1, "overloaded"))
            # ``waiting`` was admitted behind the busy slot, not refused at the door.
            self.assertIn("busy", rejected.payload["error"])
            self.assertEqual(set(timing), {"queue_ms"})
            slow.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await slow
            return await component_runner.run_component_cli(self.tool, self.root, argv("ok"))

        self.assertEqual(asyncio.run(scenario()).payload["schema"], "stub-results/1")

    def test_zero_queue_depth_admits_calls_while_a_slot_is_free(self) -> None:
        self.runner(concurrency=1, queue_depth=0, timeout_s=5)

        async def scenario() -> component_runner.ComponentRunResult:
            slow = asyncio.create_task(component_runner.run_component_cli(self.tool, self.root, argv("slow")))
            await asyncio.sleep(0.2)
            self.assertFalse(slow.done())
            flooded = await component_runner.run_component_cli(self.tool, self.root, argv("ok"))
            self.assertEqual(flooded.payload["error_kind"], "overloaded")
            self.assertIn("queue is full", flooded.payload["error"])
            slow.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await slow
            return await component_runner.run_component_cli(self.tool, self.root, argv("ok"))

        self.assertEqual(asyncio.run(scenario()).payload["schema"], "stub-results/1")

    @mock.patch.object(component_runner, "KILL_GRACE_S", 0.1)
    def test_anyio_cancellation_reclaims_the_process_group_before_the_slot_is_free(self) -> None:
        import anyio

        self.runner(concurrency=1, timeout_s=5)
        pid_file = self.root / "stub.pid"

        async def scenario() -> None:
            with anyio.move_on_after(0.35):
                await component_runner.run_component_cli(self.tool, self.root, argv("stubborn", pid_file=pid_file))
            self.assert_dead(pid_file)
            run = await component_runner.run_component_cli(self.tool, self.root, argv("ok"))
            self.assertEqual(run.payload["schema"], "stub-results/1")

        # A cancelled AnyIO scope re-cancels at every checkpoint: absorbing
        # those deliveries in a loop would pin a core for the whole grace period.
        with mock.patch.object(asyncio, "shield", wraps=asyncio.shield) as shield:
            asyncio.run(scenario())
        self.assertLess(shield.call_count, 100, "cleanup spun on repeated AnyIO cancellations")

    def test_unknown_arguments_are_not_echoed(self) -> None:
        tool = dataclasses.replace(self.tool, validator=jsonschema.Draft202012Validator({}))
        for arguments in ({"api_name": "secret-api"}, {"secret-key": 1}, ["secret"]):
            with self.assertRaises(component_runner.ComponentInputError) as raised:
                component_runner.checked_arguments(tool, arguments)
            self.assertNotIn("secret", str(raised.exception))
        self.assertEqual(component_runner.checked_arguments(tool, {}), {})

    def test_array_arguments_forward_negative_numbers_but_no_other_option_like_value(self) -> None:
        tool = dataclasses.replace(self.tool, parameters=frozenset({"keywords"}),
                                   validator=jsonschema.Draft202012Validator({}))
        forwarded = lambda value: component_runner.search_command(  # noqa: E731
            tool, self.root, component_runner.checked_arguments(tool, {"keywords": value}))
        self.assertEqual(forwarded(["-1", "-2.5", "GM"])[forwarded([]).index("--no-prepare") + 1:],
                         ["--keywords", "-1", "-2.5", "GM"])
        for value in (["--output"], ["-x"], ["-1.5e3"], ["-"], ["-1", "--refresh"]):
            with self.subTest(value=value), self.assertRaises(component_runner.ComponentInputError):
                forwarded(value)

    def test_environment_passes_only_the_declared_component_cache(self) -> None:
        self.runner()
        environ = {
            "PATH": "/usr/bin", "HOME": "/home/svc", "LANG": "C.UTF-8",
            "CANNBOT_ASC_DEVKIT_CACHE": "/cache/devkit", "CANNBOT_MCP_COMPONENT_CACHE": "/cache/mcp",
            "OAUTH_TOKEN": "secret", "CANNBOT_MCP_AUTH_KEY": "secret", "HTTPS_PROXY": "http://proxy",
        }
        allowed = {"PATH", "HOME", "LANG", "PYTHONIOENCODING", "PYTHONDONTWRITEBYTECODE"}
        with mock.patch.dict(os.environ, environ, clear=True):
            seen = self.run_cli("env").payload["environ"]
            self.assertEqual(set(seen), allowed | {"CANNBOT_ASC_DEVKIT_CACHE"})
            for cache_env in ("CANNBOT_MCP_COMPONENT_CACHE", "OAUTH_TOKEN", "PATH"):
                self.tool = dataclasses.replace(self.tool, cache_env=cache_env)
                self.assertEqual(set(self.run_cli("env").payload["environ"]), allowed)

    def test_redact_relativizes_locations_under_the_payload_root(self) -> None:
        root = "/srv/knowledge/artifacts/component_search/data"
        payload = {
            "schema": "x/1", "root": root, "local_path": "/srv/knowledge/hidden",
            "results": [{"header_locations": [root + "/include/a.h", "/elsewhere/b.h"],
                         "content": "Set the flag before " + root + "/include/a.h is read."}],
        }
        redacted = component_runner.redact(payload, ("/srv/knowledge",))
        self.assertEqual(redacted["results"][0]["header_locations"], ["include/a.h", "/elsewhere/b.h"])
        self.assertEqual(redacted["results"][0]["content"], "Set the flag before <redacted>/artifacts/component_search/data/include/a.h is read.")
        self.assertEqual(set(redacted), {"schema", "results"})


class ComponentIsolationOnSdkTests(unittest.TestCase):
    def test_slow_component_leaves_knowledge_cards_available_and_logs_the_reason(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        base = Path(temporary.name)
        snapshot = engine_fixture_root(base / "snapshot")
        engine = server.InProcessEngine(snapshot)
        self.addCleanup(engine.close)
        saved = (server._LOGGER, server._ENGINE, server._READER, component_runner._RUNNER,
                 server._COMPONENT_TOOLS, server._COMPONENT_ROOT, server._COMPONENT_SECRETS)
        self.addCleanup(
            lambda: (
                setattr(server, "_LOGGER", saved[0]), setattr(server, "_ENGINE", saved[1]),
                setattr(server, "_READER", saved[2]), setattr(component_runner, "_RUNNER", saved[3]),
                setattr(server, "_COMPONENT_TOOLS", saved[4]), setattr(server, "_COMPONENT_ROOT", saved[5]),
                setattr(server, "_COMPONENT_SECRETS", saved[6]),
            )
        )
        root = synthetic_root(base / "components", {"demo": active("demo")}, {"demo": DEMO_DECLARATION})
        (root / "demo/component.py").write_text(STUB, encoding="utf-8")
        server.enable_component_tools(root)
        self.assertIn("demo_lookup", sdk_tools())
        server._ENGINE, server._READER = engine, server.CardReader(root=snapshot, transport="http")
        log_dir = base / "logs"
        logger = server.CallLogger()
        logger.configure(log_dir, enabled=True, repo_root=snapshot)
        server._LOGGER = logger
        component_runner._RUNNER = component_runner.ComponentRunner(timeout_s=0.5)

        async def scenario() -> tuple[object, object]:
            from mcp import Client

            async with Client(server.mcp_server) as client:
                slow = asyncio.create_task(client.call_tool("demo_lookup", {"query": "secret query"}))
                await asyncio.sleep(0.1)
                card = await asyncio.wait_for(client.call_tool("discover", {}), 5.0)
                # The slow query was still running next to the knowledge-card call.
                self.assertFalse(slow.done())
                return card, await asyncio.wait_for(slow, 10.0)

        card, component = asyncio.run(scenario())
        self.assertFalse(card.is_error)
        self.assertTrue(component.is_error)
        rows = [json.loads(line) for path in log_dir.glob("*.jsonl") for line in path.read_text().splitlines()]
        row = next(row for row in rows if row.get("tool") == "demo_lookup")
        self.assertFalse(row["ok"])
        self.assertEqual(row["error_kind"], "timeout")
        self.assertEqual(set(row["timings"]), {"queue_ms", "execute_ms"})
        self.assertGreaterEqual(row["timings"]["execute_ms"], 490)
        exposed = json.dumps(rows) + json.dumps(component.model_dump())
        for private in (str(base), str(base.resolve()), "secret query"):
            self.assertNotIn(private, exposed)
