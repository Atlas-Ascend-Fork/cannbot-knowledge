# ----------------------------------------------------------------------------------------------------------
# Copyright (c) 2026 Huawei Technologies Co., Ltd.
# This program is free software, you can redistribute it and/or modify it under the terms of
# CANN Open Software License Agreement Version 2.0 (the "License").
# Please refer to the License for details. You may not use this file except in compliance with the License.
# THIS SOFTWARE IS PROVIDED ON AN "AS IS" BASIS, WITHOUT WARRANTIES OF ANY KIND, EITHER EXPRESS OR IMPLIED,
# INCLUDING BUT NOT LIMITED TO NON-INFRINGEMENT, MERCHANTABILITY, OR FITNESS FOR A PARTICULAR PURPOSE.
# See the License in the specific language governing permissions and limitations under the License.
# ----------------------------------------------------------------------------------------------------------

"""Managed deployment prepares component search targets through each component's own CLI.

The stand-in component CLI below honours the public ``prepare`` and
``capabilities`` contract, so the deployment is exercised through real
subprocess calls without the official archive or any MCP component module.
"""
from __future__ import annotations

import asyncio
import json
import os
import shutil
import signal
import stat
import sys
import tempfile
import textwrap
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

TESTS_DIR = Path(__file__).resolve().parent
REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "mcp-server"))
sys.path.insert(0, str(TESTS_DIR))

import component_deploy  # noqa: E402
import server  # noqa: E402

SWITCH = component_deploy.SWITCH_ENV
TARGETS = component_deploy.TARGETS_ENV
REGISTRY = """\
schema: component-search/1
components:
  demo-devkit:
    status: active
    cache_env: CANNBOT_DEMO_CACHE
    archive_env: CANNBOT_DEMO_ARCHIVE_URL
"""

# Records every call, then answers prepare/capabilities from behaviour.json.
COMPONENT_CLI = textwrap.dedent(
    '''\
    """Offline stand-in for a registered component CLI."""
    import argparse
    import json
    import os
    import sys
    from pathlib import Path

    here = Path(__file__).resolve().parent
    parser = argparse.ArgumentParser()
    parser.add_argument("command", choices=["prepare", "capabilities"])
    parser.add_argument("--knowledge-root")
    parser.add_argument("--component")
    parser.add_argument("--platform")
    parser.add_argument("--cann-version")
    parser.add_argument("--arch")
    parser.add_argument("--session-id")
    args = parser.parse_args()
    record = {"argv": sys.argv[1:], "env": {name: value for name, value in os.environ.items()
                                         if name.startswith("CANNBOT_") or name in ("DEMO_CACHE", "DEPLOY_SECRET")}}
    with (here / "calls.jsonl").open("a", encoding="utf-8") as stream:
        stream.write(json.dumps(record) + "\\n")
    behaviour = json.loads((here / "behaviour.json").read_text(encoding="utf-8"))
    if args.command == "prepare":
        if behaviour.get("flood") == "stdout":
            while True:
                sys.stdout.write("x" * 65536)
        if behaviour.get("flood") == "stderr":
            sys.stderr.write("x" * (8 * 1024 * 1024))
        if behaviour.get("hang"):
            import subprocess
            import time
            (here / "deploy_pgid").write_text(str(os.getpgrp()), encoding="utf-8")
            subprocess.Popen([sys.executable, "-c",
                              "import sys, time; from pathlib import Path; here = Path(sys.argv[1]); "
                              "(here / 'grandchild_started').write_text(''); time.sleep(float(sys.argv[2])); "
                              "(here / 'grandchild_late').write_text('')",
                              str(here), str(behaviour["grandchild_delay"])])
            while not (here / "grandchild_started").exists():
                time.sleep(0.05)
            if behaviour["hang"] == "exit":
                sys.exit(0)
            time.sleep(300)
        if args.cann_version in behaviour.get("failing_versions", []):
            print(json.dumps(behaviour.get("prepare_error") or {"status": "error", "error_kind": "integrity",
                                                                "error": "index build failed below " + str(here)}))
            sys.exit(2)
        print(json.dumps({"status": "ready", "platform": args.platform,
                          "cann_version": args.cann_version, "arch": args.arch or "3510",
                          "data_root": str(here)}))
        sys.exit(0)
    print(json.dumps(behaviour.get("capabilities") or {
        "available": True, "status": "active", "archive": "https://example.invalid/?key=secret",
        "ready_targets": behaviour.get("ready_targets", []),
        "readiness_errors": behaviour.get("readiness_errors", [])}))
    '''
)

READY = [
    {"platform": "950", "arch": "3510", "cann_version": "9.2.0"},
    {"platform": "950", "arch": "3510", "cann_version": "9.3.0-beta.1"},
]
ENV = {
    "PATH": os.environ.get("PATH", ""),
    "CANNBOT_DEMO_CACHE": "/srv/component-cache",
    "CANNBOT_DEMO_ARCHIVE_URL": "https://example.invalid/archive/",
    "CANNBOT_MCP_AUTH_SECRET": "Bearer s3cr3t",
    "CANNBOT_MCP_TOKENS": "/srv/auth/tokens.json",
    "DEPLOY_SECRET": "s3cr3t",
    "CANNBOT_KNOWLEDGE_PLATFORM": "930",
}


def stub_tool(cli, cache_env="CANNBOT_DEMO_CACHE", archive_env="CANNBOT_DEMO_ARCHIVE_URL"):
    """A loaded component tool as ``component_tools.load_tools`` would hand it over."""
    return SimpleNamespace(component="demo-devkit", entrypoint=cli, cache_env=cache_env, archive_env=archive_env)


class ComponentDeployTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.root = self.tmp / "repo"
        (self.root / "governance/schemas").mkdir(parents=True)
        (self.root / "governance/schemas/component_search.yaml").write_text(REGISTRY, encoding="utf-8")
        self.cli = self.tmp / "fixture/component_cli.py"
        self.cli.parent.mkdir()
        self.cli.write_text(COMPONENT_CLI, encoding="utf-8")
        self.behaviour(ready_targets=READY)
        self.tools = {"query_demo": stub_tool(self.cli)}
        self.logs: list[str] = []

    def behaviour(self, **value):
        (self.cli.parent / "behaviour.json").write_text(json.dumps(value), encoding="utf-8")

    def deploy(self, raw_targets, env=ENV, tools=None):
        return asyncio.run(component_deploy.deploy(
            self.root, raw_targets, load_tools=lambda root: self.tools if tools is None else tools(root),
            env=env, log=self.logs.append,
        ))

    def calls(self):
        path = self.cli.parent / "calls.jsonl"
        if not path.exists():
            return []
        return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]

    def test_switch_enables_component_search_only_for_on(self):
        for value, expected in (("on", True), (" ON ", True), ("off", False), ("", False)):
            with self.subTest(value=value):
                self.assertEqual(component_deploy.enabled({SWITCH: value}), expected)
        self.assertFalse(component_deploy.enabled({}))
        with self.assertRaises(ValueError):
            component_deploy.enabled({SWITCH: "yes"})

    def test_prepares_each_target_then_reports_ready_targets_from_capabilities(self):
        report = self.deploy(json.dumps([
            {"component": "demo-devkit", "platform": "950", "cann_version": "9.2.0"},
            {"component": "demo-devkit", "platform": "950", "cann_version": "9.3.0-beta.1", "arch": "3510"},
        ]))
        calls = self.calls()
        common = ["--knowledge-root", str(self.root), "--component", "demo-devkit"]
        session = ["--session-id", mock.ANY]
        self.assertEqual(calls[0]["argv"], ["prepare", *common, "--platform", "950",
                                            "--cann-version", "9.2.0", *session])
        self.assertEqual(calls[1]["argv"], ["prepare", *common, "--platform", "950",
                                            "--cann-version", "9.3.0-beta.1", "--arch", "3510", *session])
        sessions = [call["argv"][-1] for call in calls[:2]]
        self.assertTrue(all(value.startswith("mcp-deploy-") for value in sessions))
        self.assertNotEqual(sessions[0], sessions[1])
        self.assertEqual(calls[2]["argv"], ["capabilities", *common])
        self.assertEqual(len(calls), 3)
        self.assertEqual(report["components"], ["demo-devkit"])
        self.assertEqual(report["failures"], [])
        self.assertEqual(report["ready_targets"], [{"component": "demo-devkit", **item} for item in READY])
        self.assertTrue(any("ready targets" in line and "9.2.0" in line for line in self.logs))
        self.assertFalse(any(str(self.tmp) in line for line in self.logs))

    def test_child_process_receives_only_the_whitelisted_environment(self):
        self.deploy(json.dumps([{"component": "demo-devkit", "platform": "950", "cann_version": "9.2.0"}]))
        prepare, capabilities = self.calls()
        self.assertEqual(prepare["env"], {"CANNBOT_DEMO_CACHE": "/srv/component-cache",
                                          "CANNBOT_DEMO_ARCHIVE_URL": "https://example.invalid/archive/"})
        # Readiness discovery never downloads: it sees the same validated cache, not the
        # archive source or proxies, which only prepare receives.
        self.assertEqual(capabilities["env"], {"CANNBOT_DEMO_CACHE": "/srv/component-cache"})

    def test_child_environment_only_accepts_validated_component_resource_names(self):
        # The deployment re-checks what the registry loader validated: only a component-scoped,
        # non-MCP cache and archive variable ever reach a child, whatever a stub tool claims.
        cases = [
            ("CANNBOT_DEMO_CACHE", "CANNBOT_DEMO_ARCHIVE_URL", {"CANNBOT_DEMO_CACHE", "CANNBOT_DEMO_ARCHIVE_URL"}),
            ("DEMO_CACHE", "CANNBOT_DEMO_ARCHIVE_URL", {"CANNBOT_DEMO_ARCHIVE_URL"}),
            ("CANNBOT_DEMO_CACHE", "CANNBOT_MCP_TOKENS", {"CANNBOT_DEMO_CACHE"}),
            ("CANNBOT_MCP_AUTH_SECRET", "CANNBOT_DEMO_ARCHIVE_URL", {"CANNBOT_DEMO_ARCHIVE_URL"}),
            ("CANNBOT_MCP_COMPONENT_TARGETS", "CANNBOT_MCP_AUTH_SECRET", set()),
        ]
        for cache, archive, expected in cases:
            with self.subTest(cache=cache, archive=archive):
                tools = lambda root, cache=cache, archive=archive: {  # noqa: E731
                    "query_demo": stub_tool(self.cli, cache_env=cache, archive_env=archive)}
                (self.cli.parent / "calls.jsonl").unlink(missing_ok=True)
                self.deploy(json.dumps([{"component": "demo-devkit", "platform": "950", "cann_version": "9.2.0"}]),
                            tools=tools)
                self.assertEqual(set(self.calls()[0]["env"]), expected)
                self.assertEqual(set(self.calls()[1]["env"]), expected & {"CANNBOT_DEMO_CACHE"})

    def test_without_targets_only_capabilities_is_called(self):
        report = self.deploy("")
        self.assertEqual([call["argv"][0] for call in self.calls()], ["capabilities"])
        self.assertEqual(report["ready_targets"], [{"component": "demo-devkit", **item} for item in READY])

    def test_invalid_targets_are_reported_by_position_with_a_safe_reason(self):
        invalid = [
            ("not json", {"reason": "not_json"}),
            ('{"component": "demo-devkit"}', {"reason": "not_array"}),
            (json.dumps(["--refresh"]), {"position": 0, "reason": "not_object"}),
            (json.dumps([{"component": "demo-devkit", "platform": "950"}]),
             {"position": 0, "reason": "missing_field", "field": "cann_version"}),
            (json.dumps([{"component": "demo-devkit", "platform": "950", "cann_version": "9.2.0", "extra": 1}]),
             {"position": 0, "reason": "unknown_field"}),
            (json.dumps([{"component": "demo-devkit", "platform": "950", "cann_version": "9.2.0", "/private/key": 1}]),
             {"position": 0, "reason": "unknown_field"}),
            (json.dumps([{"component": "demo-devkit", "platform": "--refresh", "cann_version": "9.2.0"}]),
             {"position": 0, "reason": "invalid_field", "field": "platform"}),
            (json.dumps([{"component": "demo-devkit", "platform": "950", "cann_version": "-"}]),
             {"position": 0, "reason": "invalid_field", "field": "cann_version"}),
            (json.dumps([{"component": "demo-devkit", "platform": "950", "cann_version": 9.2}]),
             {"position": 0, "reason": "invalid_field", "field": "cann_version"}),
        ]
        for raw, expected in invalid:
            with self.subTest(raw=raw):
                self.logs.clear()
                report = self.deploy(raw)
                failure = {"category": "configuration", "status": "invalid_target", **expected}
                self.assertEqual(report["failures"], [failure])
                self.assertEqual(report["ready_targets"], [{"component": "demo-devkit", **item} for item in READY])
                label = f"{TARGETS}[{expected['position']}]" if "position" in expected else TARGETS
                self.assertTrue(any(f"{label}: configuration status=invalid_target" in line for line in self.logs), self.logs)
                self.assertFalse(any("--refresh" in line or "/private" in line for line in self.logs))
        self.assertEqual({call["argv"][0] for call in self.calls()}, {"capabilities"})
        self.assertFalse(any(str(self.tmp) in line for line in self.logs))

    def test_one_invalid_target_does_not_discard_the_valid_targets(self):
        report = self.deploy(json.dumps([
            {"component": "demo-devkit", "platform": "950", "cann_version": "9.2.0"},
            {"component": "demo-devkit", "platform": "--refresh", "cann_version": "9.2.0"},
            {"component": "demo-devkit", "platform": "950", "cann_version": "9.3.0-beta.1"},
        ]))
        self.assertEqual([call["argv"][0] for call in self.calls()], ["prepare", "prepare", "capabilities"])
        self.assertEqual(report["ready_targets"], [{"component": "demo-devkit", **item} for item in READY])
        self.assertEqual(report["failures"], [{"category": "configuration", "status": "invalid_target", "position": 1,
                                               "reason": "invalid_field", "field": "platform"}])

    def test_one_failing_target_is_reported_without_blocking_the_others(self):
        self.behaviour(ready_targets=READY[:1], failing_versions=["9.3.0-beta.1"],
                       prepare_error={"status": "error", "error_kind": "transient", "error": "download failed"})
        report = self.deploy(json.dumps([
            {"component": "demo-devkit", "platform": "950", "cann_version": "9.2.0"},
            {"component": "demo-devkit", "platform": "950", "cann_version": "9.3.0-beta.1"},
        ]))
        self.assertEqual(report["ready_targets"], [{"component": "demo-devkit", **READY[0]}])
        self.assertEqual(report["failures"], [{
            "component": "demo-devkit", "platform": "950", "cann_version": "9.3.0-beta.1",
            "category": "prepare_failed", "status": "error", "error_kind": "transient",
        }])
        self.assertTrue(any("prepare_failed" in line and "transient" in line for line in self.logs))
        self.assertFalse(any(str(self.tmp) in line for line in self.logs))

    def test_cli_free_text_and_unvalidated_ready_fields_never_reach_the_report_or_log(self):
        for kind in ("Bearer s3cr3t", "s3cr3t", "unlisted_kind"):
            with self.subTest(kind=kind):
                self.logs.clear()
                (self.cli.parent / "calls.jsonl").unlink(missing_ok=True)
                self.behaviour(failing_versions=["9.2.0"], prepare_error={
                    "status": "error", "error_kind": kind, "reason": "/private/token Bearer abc",
                    "error": "download https://example.invalid/?token=abc failed"}, capabilities={
                    "status": "active", "available": True, "archive": "https://example.invalid/archive/", "ready_targets": [
                        {"platform": "/private/950", "arch": "3510", "cann_version": "9.2.0"},
                        {"platform": "950", "arch": "3510", "cann_version": "Bearer abc"},
                        {"platform": "950", "arch": "3510", "cann_version": "9.3.0"},
                    ]})
                report = self.deploy(json.dumps([{"component": "demo-devkit", "platform": "950", "cann_version": "9.2.0"}]))
                self.assertEqual(report["failures"], [{"component": "demo-devkit", "platform": "950", "cann_version": "9.2.0",
                                                       "category": "prepare_failed", "status": "error"}])
                self.assertEqual(report["ready_targets"], [{"component": "demo-devkit", "platform": "950",
                                                            "arch": "3510", "cann_version": "9.3.0"}])
                self.assertTrue(any("2 ready target(s) failed validation" in line for line in self.logs), self.logs)
                for secret in ("Bearer", "/private", "token=", "s3cr3t", "https://", "unlisted_kind"):
                    self.assertNotIn(secret, "\n".join(self.logs))

    def test_capabilities_failure_status_is_restricted_to_a_known_status(self):
        for status, expected in (("pending", "pending"), ("/private/status", "invalid_capabilities"), ("s3cr3t", "invalid_capabilities")):
            with self.subTest(status=status):
                self.logs.clear()
                self.behaviour(capabilities={"available": False, "status": status, "ready_targets": "oops"})
                report = self.deploy("")
                self.assertEqual(report["failures"], [{"component": "demo-devkit", "category": "not_prepared",
                                                       "status": expected}])
                self.assertEqual(report["ready_targets"], [])
                self.assertFalse(any(status in line and "/" in line or "s3cr3t" in line for line in self.logs))

    def test_unavailable_component_cannot_advertise_stale_targets(self):
        for status, available in (("pending", False), ("error", True), ("active", False)):
            with self.subTest(status=status):
                self.behaviour(capabilities={"available": available, "status": status, "ready_targets": READY})
                report = self.deploy("")
                self.assertEqual(report["ready_targets"], [])
                self.assertEqual(report["failures"][0]["category"], "not_prepared")

    def test_only_verified_local_guard_format_can_reach_request_children(self):
        tool = self.tools["query_demo"]
        tool.validated_guards = []
        self.behaviour(capabilities={"status": "active", "available": True, "ready_targets": READY,
                                    "validated_guards": ["a" * 64, "/private/path", None]})
        report = self.deploy("")
        self.assertEqual(component_deploy.component_runner._environment(tool)["_CANNBOT_MCP_VALIDATED_GUARDS"],
                         "a" * 64)
        self.assertNotIn("validated_guards", report)

    def test_deployment_reports_failed_publications_without_leaking_cli_details(self):
        self.behaviour(ready_targets=READY[:1], readiness_errors=[
            dict(READY[1], error_kind="integrity", error="/private/path"),
            "/private/legacy", {"error_kind": "/private/kind", "platform": "/private/platform"}])
        report = self.deploy("")
        self.assertEqual(report["failures"][0], dict(READY[1], component="demo-devkit",
                         category="not_prepared", status="not_ready", error_kind="integrity"))
        self.assertNotIn("/private", json.dumps([self.logs, report]))
        self.assertEqual(len(report["failures"]), 3)

    def test_unready_component_tools_and_unready_targets_are_reported(self):
        self.behaviour(ready_targets=[])
        report = self.deploy(json.dumps([{"component": "demo-devkit", "platform": "950", "cann_version": "9.2.0"}]))
        self.assertEqual(report["ready_targets"], [])
        self.assertEqual([(item["category"], item["status"]) for item in report["failures"]],
                         [("not_prepared", "not_ready")])
        self.assertFalse(any(line.endswith(": ready") for line in self.logs))
        self.logs.clear()
        before = len(self.calls())
        report = self.deploy("", tools=lambda root: (_ for _ in ()).throw(ValueError("/private/registry")))
        self.assertEqual(report, {"components": [], "ready_targets": [], "failures": []})
        self.assertEqual(len(self.calls()), before)
        self.assertFalse(any("/private" in line for line in self.logs))


class ComponentProcessLimitTests(unittest.TestCase):
    """A looping, chatty or hanging component CLI cannot grow or outlive the deployment."""

    setUp = ComponentDeployTests.setUp
    behaviour = ComponentDeployTests.behaviour
    deploy = ComponentDeployTests.deploy
    calls = ComponentDeployTests.calls

    # The hanging command leaves a grandchild that marks the fixture directory when
    # it starts and again GRANDCHILD_DELAY seconds later; the deployment must kill it
    # before the second mark. The grandchild starts less than the 2 s deadline after the
    # deployment began, so waiting GRANDCHILD_DELAY after it returned is enough.
    GRANDCHILD_DELAY = 3
    MARKERS = ("deploy_pgid", "grandchild_started", "grandchild_late")

    @staticmethod
    def kill_group(pgid_file):
        try:
            os.killpg(int(pgid_file.read_text(encoding="utf-8")), signal.SIGKILL)
        except (OSError, ValueError):
            pass

    def test_unbounded_stdout_is_cut_off_and_reported_as_a_protocol_failure(self):
        target = json.dumps([{"component": "demo-devkit", "platform": "950", "cann_version": "9.2.0"}])
        self.behaviour(ready_targets=READY, flood="stdout")
        with mock.patch.object(component_deploy, "PREPARE_TIMEOUT", 30):
            started = time.monotonic()
            report = self.deploy(target)
        self.assertLess(time.monotonic() - started, 20)
        self.assertEqual([(item["category"], item["status"]) for item in report["failures"]],
                         [("prepare_failed", "protocol")])
        self.assertEqual(report["ready_targets"], [{"component": "demo-devkit", **item} for item in READY])

    def test_large_stderr_is_discarded_without_affecting_the_result(self):
        self.behaviour(ready_targets=READY, flood="stderr")
        report = self.deploy(json.dumps([{"component": "demo-devkit", "platform": "950", "cann_version": "9.2.0"}]))
        self.assertEqual(report["failures"], [])

    def test_timeout_kills_the_process_group_and_the_deployment_continues(self):
        target = json.dumps([{"component": "demo-devkit", "platform": "950", "cann_version": "9.2.0"}])
        # "stay": the command itself hangs; "exit": the command exits but its grandchild keeps stdout open.
        for mode in ("stay", "exit"):
            with self.subTest(mode=mode):
                for name in self.MARKERS:
                    (self.cli.parent / name).unlink(missing_ok=True)
                self.behaviour(ready_targets=READY, hang=mode, grandchild_delay=self.GRANDCHILD_DELAY)
                self.addCleanup(self.kill_group, self.cli.parent / "deploy_pgid")
                with mock.patch.object(component_deploy, "PREPARE_TIMEOUT", 2):
                    report = self.deploy(target)
                self.assertEqual([(item["category"], item["status"]) for item in report["failures"]],
                                 [("prepare_failed", "timeout")])
                self.assertEqual(report["ready_targets"], [{"component": "demo-devkit", **item} for item in READY])
                self.assertTrue((self.cli.parent / "grandchild_started").exists(), "the grandchild never started")
                time.sleep(self.GRANDCHILD_DELAY)
                self.assertFalse((self.cli.parent / "grandchild_late").exists(),
                                 "the grandchild outlived the deployment")


class DeploySwitchTests(unittest.TestCase):
    """deploy.py only touches component tools when the switch is on; the server always starts."""

    @unittest.skipUnless(sys.platform.startswith("linux"), "Linux deployment")
    def test_deploy_entry_prepares_components_only_when_enabled(self):
        import deploy
        from test_readonly_release import release_fixture

        with tempfile.TemporaryDirectory() as tmp:
            source, _ = release_fixture(Path(tmp) / "source")
            self.addCleanup(self.force_remove, source / "artifacts")
            with mock.patch.dict(os.environ, {server.ENV_KEY: str(source), SWITCH: "yes"}), \
                    mock.patch.object(server, "_SDK_AUTH_SETTINGS", object()), \
                    mock.patch.object(server, "main", return_value=0) as serve, \
                    mock.patch.object(server, "load_tools", return_value={"demo": object()}) as load:
                with self.assertRaises(ValueError):
                    deploy.main()
                self.assertFalse((source / "artifacts/mcp-cache").exists())
                os.environ[SWITCH] = "off"
                deploy.main()
                load.assert_not_called()
                self.assertEqual(serve.call_args.kwargs["deployed_tools"], {})
                os.environ[SWITCH] = "on"
                deploy.main()
                load.assert_called_once_with(source)
                self.assertIs(serve.call_args.kwargs["deployed_tools"], load.return_value)
                self.assertEqual(serve.call_args.kwargs["prepared"].root.parent, source / "artifacts/mcp-cache")

    def test_background_preparation_does_not_block_http_and_stops_with_lifespan(self):
        async def exercise():
            started, stopped = asyncio.Event(), asyncio.Event()

            async def slow(*args, **kwargs):
                try:
                    started.set()
                    await asyncio.Event().wait()
                finally:
                    stopped.set()

            async def app(scope, receive, send):
                if scope["type"] == "http":
                    return "ready"
                await send({"type": "lifespan.startup.complete"})
                await asyncio.wait_for(started.wait(), 2)
                self.assertEqual(await wrapped({"type": "http"}, None, None), "ready")
                self.assertFalse(stopped.is_set())

            wrapped = component_deploy.with_preparation(app, Path.cwd(), {})
            with mock.patch.object(component_deploy, "deploy", side_effect=slow):
                await wrapped({"type": "lifespan"}, None, mock.AsyncMock())
            self.assertTrue(stopped.is_set())

        asyncio.run(exercise())

    @staticmethod
    def force_remove(path: Path):
        for parent, directories, _ in os.walk(path):
            for name in directories:
                directory = Path(parent) / name
                directory.chmod(directory.stat().st_mode | stat.S_IRWXU)
        shutil.rmtree(path, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
