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

"""Component search tools on the MCP tool face.

The acceptance seam is the real MCP SDK client: tools/list must advertise a
registry-declared component tool with its native inputSchema and tools/call
must run the component's own CLI read-only. One component is the real
ascendc-devkit entrypoint over the existing loopback archive fixture; the
other is a minimal stub with different parameters. No official network
access or installed Ascend environment is involved.
"""
from __future__ import annotations

import asyncio
import contextlib
import io
import json
import os
import re
import shutil
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path
from unittest import mock

import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT))
sys.path.insert(0, str(REPO_ROOT / "mcp-server"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import component_tools  # noqa: E402
import server  # noqa: E402
from evals.test_devkit_enhancement import DevkitOfflineCase, component_search  # noqa: E402
from retrieval.index import verify_index  # noqa: E402
from test_retrieval_engine import engine_fixture_root  # noqa: E402

DECLARED = Path("governance/schemas/component_mcp_tools/ascendc-devkit.yaml")
ENTRYPOINT = Path(".agents/skills/query/query-ascendc-capi/scripts/component_search.py")
TOOL = "query_ascendc_capi"
READ = "read_component_document"
BUILTINS = {"discover", "search", "read_card"}

DEMO_DECLARATION = {
    "name": "demo_lookup",
    "description": "Minimal second component whose parameters differ from the first.",
    "inputSchema": {
        "type": "object",
        "additionalProperties": False,
        "required": ["query"],
        "properties": {
            "query": {"type": "string", "minLength": 1},
            "count": {"type": "integer", "minimum": 1},
            "tags": {"type": "array", "items": {"type": "string"}},
            "strict": {"type": "boolean", "default": False},
            "note": {"type": ["string", "null"]},
        },
    },
}
DEMO_ENTRYPOINT = textwrap.dedent(
    '''\
    """Offline stub component: one hit for the query "known", otherwise none.

    It follows the component CLI contract the server binds: a ``search``
    subcommand behind the fixed --knowledge-root/--component/--no-prepare
    options, with this component's own parameters after them.
    """
    import argparse
    import json
    import sys

    parser = argparse.ArgumentParser()
    search = parser.add_subparsers(dest="command", required=True).add_parser("search")
    search.add_argument("--knowledge-root")
    search.add_argument("--component")
    search.add_argument("--no-prepare", action="store_true")
    search.add_argument("--query")
    search.add_argument("--count", type=int)
    search.add_argument("--tags", nargs="+")
    search.add_argument("--strict", action="store_true")
    search.add_argument("--note")
    options = search.parse_known_args(sys.argv[2:])[0]
    hits = [{"path": "docs/" + options.query + ".md"}] if options.query == "known" else []
    forwarded = sys.argv[2:]
    print(json.dumps({"schema": "demo-results/1", "count": len(hits), "results": hits,
                      "received": forwarded[forwarded.index("--no-prepare") + 1:]}))
    '''
)


def component_root(target: Path) -> Path:
    """Knowledge root carrying the real registry, declaration and component scripts."""
    (target / "knowledge").mkdir(parents=True)
    for relative in (Path("governance/schemas/registries.yaml"),
                     Path("governance/schemas/component_search.yaml"), DECLARED):
        (target / relative).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(REPO_ROOT / relative, target / relative)
    shutil.copytree(REPO_ROOT / ENTRYPOINT.parent, target / ENTRYPOINT.parent)
    shutil.copytree(REPO_ROOT / ".agents/skills/knowledge-query/scripts",
                    target / ".agents/skills/knowledge-query/scripts",
                    ignore=shutil.ignore_patterns("__pycache__"))
    return target


def synthetic_root(target: Path, components: dict, declarations: dict[str, dict]) -> Path:
    """Knowledge root with a written registry, declarations and the stub entrypoint."""
    tools = target / "governance/schemas/component_mcp_tools"
    tools.mkdir(parents=True)
    (target / "governance/schemas/component_search.yaml").write_text(
        yaml.safe_dump({"schema": "component-search/1", "components": components}), encoding="utf-8"
    )
    for name, declaration in declarations.items():
        (tools / f"{name}.yaml").write_text(yaml.safe_dump(declaration), encoding="utf-8")
    (target / "demo").mkdir()
    (target / "demo/component.py").write_text(DEMO_ENTRYPOINT, encoding="utf-8")
    return target


def active(tool: str, entrypoint: str = "demo/component.py", **extra) -> dict:
    return {"status": "active", "mcp": {"tool": f"component_mcp_tools/{tool}.yaml",
                                         "entrypoint": entrypoint}, **extra}


def declared(name: str, properties: dict | None = None) -> dict:
    return {"name": name, "description": "d",
            "inputSchema": {"type": "object", "properties": properties or {}}}


def raw_declaration(root: Path, name: str, document: str) -> None:
    """Write a tool document as raw YAML, for structures safe_dump cannot express."""
    (root / "governance/schemas/component_mcp_tools" / f"{name}.yaml").write_text(
        textwrap.dedent(document), encoding="utf-8")


# Declarations that crashed or slipped past loading: label -> (registry entry of
# the component "bad", raw YAML of its declaration when safe_dump cannot write it).
MALFORMED = {
    "dot tool path": ({"status": "active", "mcp": {"tool": ".", "entrypoint": "demo/component.py"}}, None),
    "dot entrypoint": (active("bad", "."), None),
    "list $schema": (active("bad"), """\
        name: bad
        description: d
        inputSchema: {$schema: [], type: object, properties: {}}
        """),
    "recursive schema": (active("bad"), """\
        name: bad
        description: d
        inputSchema: &schema
          type: object
          properties:
            q: *schema
        """),
    "date in schema": (active("bad"), """\
        name: bad
        description: d
        inputSchema:
          type: object
          properties:
            when: {type: string, enum: [2026-01-01]}
        """),
    "binary in schema": (active("bad"), """\
        name: bad
        description: d
        inputSchema:
          type: object
          properties:
            blob: {type: string, examples: [!!binary aGVsbG8=]}
        """),
    "integer property name": (active("bad"), """\
        name: bad
        description: d
        inputSchema:
          type: object
          properties:
            1: {type: string}
        """),
}
SKIP = re.compile(r"^[a-z-]+: component '[A-Za-z0-9_.?,-]*' is skipped: [a-z_]+$")


def sdk_call(name: str, arguments: object) -> object:
    from mcp import Client

    async def call() -> object:
        async with Client(server.mcp_server) as client:
            return await client.call_tool(name, arguments)  # type: ignore[arg-type]

    return asyncio.run(call())


def sdk_tools() -> dict:
    from mcp import Client

    async def listed() -> dict:
        async with Client(server.mcp_server) as client:
            return {tool.name: tool for tool in (await client.list_tools()).tools}

    return asyncio.run(listed())


def text_of(result: object) -> str:
    return "\n".join(block.text for block in result.content)  # type: ignore[attr-defined]


class ServerState(unittest.TestCase):
    """Keeps the module-level component tools of one test out of the others."""

    def enable(self, root: Path) -> dict:
        saved = (server._COMPONENT_TOOLS, server._COMPONENT_ROOT, server._COMPONENT_SECRETS)
        self.addCleanup(
            lambda: (
                setattr(server, "_COMPONENT_TOOLS", saved[0]),
                setattr(server, "_COMPONENT_ROOT", saved[1]),
                setattr(server, "_COMPONENT_SECRETS", saved[2]),
            )
        )
        server.enable_component_tools(root)
        return server._COMPONENT_TOOLS


class ComponentToolFaceTests(ServerState, DevkitOfflineCase):
    def setUp(self) -> None:
        DevkitOfflineCase.setUp(self)
        self.enable(component_root(self.knowledge_root))

    def publish(self, version: str = "9.2.0") -> None:
        result = component_search.prepare(
            self.knowledge_root, archive_url=self.server.url, platform="950", version=version,
            session_id="deployment:" + version, publish=True,
        )
        self.assert_status(result, "ready")

    def call(self, arguments: dict) -> object:
        return sdk_call(TOOL, arguments)

    def received(self, result: object) -> list[str]:
        """argv the stub machine core reports for the call (full view only)."""
        return result.structured_content["results"][0]["argv"]  # type: ignore[attr-defined]

    def assert_no_server_paths(self, result: object) -> None:
        exposed = text_of(result) + json.dumps(getattr(result, "structured_content", ""))
        for private in (str(self.base), str(self.base.resolve())):
            self.assertNotIn(private, exposed)

    def test_list_tools_advertises_the_declared_component_tool(self) -> None:
        tools = sdk_tools()
        declared = yaml.safe_load((REPO_ROOT / DECLARED).read_text(encoding="utf-8"))
        self.assertEqual(set(tools), BUILTINS | {TOOL, READ})
        self.assertEqual(tools[TOOL].input_schema, declared["inputSchema"])
        self.assertEqual(len(tools[TOOL].input_schema["properties"]), 22)
        self.assertEqual(tools[TOOL].description, declared["description"])
        self.assertIn(READ, tools[TOOL].description)
        self.assertIn("document_id", tools[READ].description)
        with mock.patch.object(server, "_COMPONENT_TOOLS", {}):
            original = sdk_tools()["search"].description
        self.assertNotEqual(tools["search"].description, original)
        self.assertTrue(tools["search"].description.endswith(original))
        self.assertEqual(sdk_tools()["search"].description, tools["search"].description)

    def test_wrong_target_is_rejected_before_issuing_document_ids(self):
        target = {"platform": "950", "arch": "3510", "cann_version": "9.2.0"}
        for name, value in (("platform", "a2"), ("arch", "2201"), ("cann_version", "9.3.0")):
            payload = {**target, name: value, "schema": "demo", "source_commit": "artifact:" + "a"*64,
                       "results": [{"path": "docs/demo.md"}]}
            run = server.component_runner.ComponentRunResult(0, payload, "")
            with self.subTest(name=name), mock.patch.object(server.component_runner, "run_component_cli", return_value=run):
                result = self.call({k: v for k, v in target.items() if k != "arch"})
                self.assertTrue(result.is_error)
                self.assertIn("protocol", text_of(result))
                self.assertNotIn("document_id", payload["results"][0])

    def test_known_api_returns_the_native_result_without_server_paths(self) -> None:
        self.publish()
        result = self.call({"platform": "950", "cann_version": "9.2.0", "api": "asc_abs"})
        self.assertFalse(result.is_error, text_of(result))  # type: ignore[attr-defined]
        payload = result.structured_content  # type: ignore[attr-defined]
        self.assertEqual(payload["schema"], "asc-search-results/1")
        self.assertEqual(payload["count"], 1)
        self.assertEqual(payload["results"][0]["path"], "docs/zh/api/SIMD-API/c_api/demo.md")
        self.assertEqual(json.loads(text_of(result)), payload)
        self.assert_no_server_paths(result)

    def test_unknown_api_name_is_forwarded_unchanged(self) -> None:
        self.publish()
        result = self.call({"platform": "950", "cann_version": "9.2.0", "api": "no_such_api"})
        self.assertFalse(result.is_error, text_of(result))  # type: ignore[attr-defined]
        self.assertEqual(self.received(result)[-2:], ["--api", "no_such_api"])

    def test_unpublished_target_is_reported_as_not_ready_without_the_cli_reason(self) -> None:
        result = self.call({"platform": "950", "cann_version": "9.3.0", "api": "asc_abs"})
        self.assertTrue(result.is_error)  # type: ignore[attr-defined]
        self.assertIn("not ready", text_of(result))
        self.assertNotIn("prepare.lock", text_of(result))
        self.assert_no_server_paths(result)

    def test_component_deactivated_after_startup_is_unavailable(self) -> None:
        self.publish()
        registry = self.knowledge_root / "governance/schemas/component_search.yaml"
        registry.write_text(registry.read_text(encoding="utf-8").replace("status: active", "status: pending"),
                            encoding="utf-8")
        result = self.call({"platform": "950", "cann_version": "9.2.0", "api": "asc_abs"})
        self.assertTrue(result.is_error)  # type: ignore[attr-defined]
        self.assertIn("not available", text_of(result))
        self.assert_no_server_paths(result)

    def test_invalid_or_controlling_arguments_are_rejected_before_any_process_starts(self) -> None:
        self.publish()
        invalid = (
            {"platform": "950", "cann_version": "9.2.0", "limit": "1"},
            {"platform": "950", "cann_version": "9.2.0", "limit": True},
            {"platform": "950", "cann_version": "9.2.0", "keywords": "GM"},
            {"platform": "930", "cann_version": "9.2.0"},
            {"cann_version": "9.2.0"},
            {"platform": "950", "cann_version": "9.2.0", "no_prepare": True},
            {"platform": "950", "cann_version": "9.2.0", "knowledge-root": "/"},
            {"platform": "950", "cann_version": "9.2.0", "filters": {"api": "asc_abs"}},
        )
        with mock.patch.object(
            asyncio, "create_subprocess_exec", side_effect=AssertionError("component process must not start")
        ):
            for arguments in invalid:
                with self.subTest(arguments=arguments):
                    result = self.call(arguments)
                    self.assertTrue(result.is_error)  # type: ignore[attr-defined]
                    self.assertIn("rejected the arguments", text_of(result))
                    # An unknown field name is caller input and never reaches the reply.
                    self.assertNotIn("knowledge-root", text_of(result))

    def test_option_like_values_stay_data(self) -> None:
        self.publish()
        result = self.call({"platform": "950", "cann_version": "9.2.0", "api": "--output=/etc/passwd"})
        self.assertFalse(result.is_error, text_of(result))  # type: ignore[attr-defined]
        self.assertEqual(self.received(result)[-2:], ["--api", "--output=/etc/passwd"])
        self.assertFalse((self.base / "etc").exists())
        with mock.patch.object(asyncio, "create_subprocess_exec", side_effect=AssertionError("must not start")):
            result = self.call({"platform": "950", "cann_version": "9.2.0", "keywords": ["GM", "--output", "/x"]})
        self.assertTrue(result.is_error)  # type: ignore[attr-defined]
        self.assertIn("rejected the arguments", text_of(result))

    def test_component_combination_rules_and_views_are_the_component_s_own(self) -> None:
        self.publish()
        result = self.call({"platform": "950", "cann_version": "9.2.0", "gap": "同步", "api": "asc_abs"})
        self.assertTrue(result.is_error)  # type: ignore[attr-defined]
        # The component's own rule decides; its reason text stays on the server.
        self.assertEqual(result.structured_content["error_kind"], "invalid_request")  # type: ignore[attr-defined]
        self.assertNotIn("--gap cannot be combined", text_of(result))
        filters = {"operation": "copy", "keywords": ["GM", "UB"], "reverse": True, "limit": 1}
        result = self.call({"platform": "950", "cann_version": "9.2.0", "arch": "3510",
                            **filters, "limit": 1.0, "kind": ""})
        self.assertFalse(result.is_error, text_of(result))  # type: ignore[attr-defined]
        # Types follow the CLI contract: an integral JSON number is an integer option,
        # an array is one option with several values, a boolean a bare flag and an
        # empty string no option at all.
        self.assertEqual(self.received(result)[-8:],
                         ["--operation", "copy", "--reverse", "--keywords", "GM", "UB", "--limit", "1"])
        result = self.call({"platform": "950", "cann_version": "9.2.0", "arch": "3510", **filters,
                            "view": "summary"})
        payload = result.structured_content  # type: ignore[attr-defined]
        self.assertEqual(payload["view"], "summary")
        local = component_search.search(
            self.knowledge_root, filters=filters, platform="950", version="9.2.0", arch="3510", no_prepare=True,
        )
        self.assertEqual([row["path"] for row in payload["results"]], [row["path"] for row in local["results"]])

    def test_call_log_keeps_component_and_argument_names_only(self) -> None:
        self.publish()
        log_dir = Path(self.temp.name) / "calls"
        logger = server.CallLogger()
        logger.configure(log_dir, enabled=True, repo_root=self.knowledge_root)
        saved, server._LOGGER = server._LOGGER, logger
        self.addCleanup(lambda: setattr(server, "_LOGGER", saved))
        self.call({"platform": "950", "cann_version": "9.2.0", "api": "asc_abs", "kw": "secret keyword"})
        self.call({"platform": "950", "cann_version": "9.3.0", "api": "asc_abs"})
        rows = [json.loads(line) for path in log_dir.glob("*.jsonl") for line in path.read_text().splitlines()]
        rows = [row for row in rows if row.get("tool") == TOOL]
        self.assertEqual([row["ok"] for row in rows], [True, False])
        self.assertEqual([row["error_kind"] for row in rows], [None, "not_ready"])
        for row in rows:
            self.assertEqual(row["args"], {
                "component": "ascendc-devkit",
                "argument_names": sorted(["api", "cann_version", "platform"] + (["kw"] if row["ok"] else [])),
            })
        self.assertNotIn("secret keyword", json.dumps(rows))
        self.assertLess(0, rows[0]["latency_ms"])


class ComponentToolLoadingTests(ServerState):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.base = Path(self.temporary.name)

    def load(self, components: dict, declarations: dict | None = None, extra: object = None) -> tuple[dict, str]:
        """Load ``components`` from a fresh synthetic root, returning tools and diagnostics."""
        root = synthetic_root(self.base / f"root{len(list(self.base.iterdir()))}", components,
                              declarations or {"demo": DEMO_DECLARATION})
        if extra is not None:
            extra(root)
        diagnostics = io.StringIO()
        with contextlib.redirect_stderr(diagnostics):
            return component_tools.load_tools(root, reserved_names=server.BUILTIN_TOOL_NAMES), diagnostics.getvalue()

    def test_minimal_component_loads_with_its_component_and_entrypoint(self) -> None:
        tools, _ = self.load({"demo": active("demo")})
        self.assertEqual(set(tools), {"demo_lookup"})
        self.assertEqual(tools["demo_lookup"].component, "demo")
        self.assertTrue(tools["demo_lookup"].entrypoint.is_absolute())

    def test_minimal_component_is_served_through_the_sdk(self) -> None:
        self.enable(synthetic_root(self.base / "served", {"demo": active("demo")}, {"demo": DEMO_DECLARATION}))
        self.assertEqual(set(sdk_tools()), BUILTINS | {"demo_lookup", READ})
        self.assertEqual(sdk_tools()["demo_lookup"].input_schema, DEMO_DECLARATION["inputSchema"])
        result = sdk_call("demo_lookup", {"query": "nothing"})
        self.assertFalse(result.is_error, text_of(result))  # type: ignore[attr-defined]
        self.assertEqual(result.structured_content["count"], 0)  # type: ignore[attr-defined]
        self.assertEqual(result.structured_content["results"], [])  # type: ignore[attr-defined]
        result = sdk_call("demo_lookup", {"query": "known", "count": 2.0, "tags": ["a", "b"], "strict": True,
                                          "note": None})
        self.assertFalse(result.is_error, text_of(result))  # type: ignore[attr-defined]
        self.assertEqual(result.structured_content["count"], 1)  # type: ignore[attr-defined]
        self.assertEqual(result.structured_content["received"],  # type: ignore[attr-defined]
                         ["--query=known", "--count=2", "--tags", "a", "b", "--strict"])
        for arguments in ({"query": "known", "count": 0}, {"query": ""}, {"query": "known", "other": 1}):
            with self.subTest(arguments=arguments):
                result = sdk_call("demo_lookup", arguments)
                self.assertTrue(result.is_error)  # type: ignore[attr-defined]
                self.assertIn("rejected the arguments", text_of(result))

    def test_unsafe_or_conflicting_declarations_are_skipped_and_the_rest_survive(self) -> None:
        def schema(name: str, properties: dict | None = None) -> dict:
            return {"name": name, "description": "d", "inputSchema": {"type": "object", "properties": properties or {}}}

        def linked(root: Path) -> None:
            (root / "demo/linked.py").symlink_to(root / "demo/component.py")

        cases = {
            "escaping tool path": ({"a": active("../component_search"), "demo": active("demo")}, None, None),
            "tool outside the tool directory": (
                {"a": {"status": "active", "mcp": {"tool": "component_search.yaml",
                                                    "entrypoint": "demo/component.py"}},
                 "demo": active("demo")}, None, None),
            "absolute entrypoint": ({"a": active("demo", "/etc/passwd"), "demo": active("demo")}, None, None),
            "missing entrypoint": ({"a": active("demo", "demo/absent.py"), "demo": active("demo")}, None, None),
            "symlinked entrypoint": ({"a": active("demo", "demo/linked.py"), "demo": active("demo")}, None, linked),
            "duplicate tool name": ({"first": active("demo"), "second": active("demo")}, None, None),
            "built-in tool name": ({"a": active("builtin"), "demo": active("demo")},
                                   {"builtin": schema("search", {"q": {"type": "string"}}), "demo": DEMO_DECLARATION},
                                   None),
            "shared read tool name": ({"a": active("shared"), "demo": active("demo")},
                                      {"shared": schema("read_component_document"), "demo": DEMO_DECLARATION}, None),
            "reserved control parameter": (
                {"a": active("reserved"), "demo": active("demo")},
                {"reserved": schema("reserved", {"no-prepare": {"type": "boolean"}}), "demo": DEMO_DECLARATION}, None),
            "remote schema reference": (
                {"a": active("remote"), "demo": active("demo")},
                {"remote": schema("remote", {"q": {"$ref": "https://example.invalid/schema.json"}}),
                 "demo": DEMO_DECLARATION}, None),
            "invalid schema": ({"a": active("array"), "demo": active("demo")},
                               {"array": {"name": "array", "description": "d", "inputSchema": {"type": "array"}},
                                "demo": DEMO_DECLARATION}, None),
            "declaration without properties": (
                {"a": active("bare"), "demo": active("demo")},
                {"bare": {"name": "bare", "description": "d", "inputSchema": {"type": "object"}},
                 "demo": DEMO_DECLARATION}, None),
            "invalid tool name": ({"a": active("name"), "demo": active("demo")},
                                  {"name": schema("has space"), "demo": DEMO_DECLARATION}, None),
        }
        for label, (components, declarations, extra) in cases.items():
            with self.subTest(label):
                tools, diagnostics = self.load(components, declarations, extra)
                self.assertEqual(set(tools), {"demo_lookup"}, diagnostics)
                self.assertIn("is skipped:", diagnostics)
                if label == "duplicate tool name":
                    self.assertEqual(tools["demo_lookup"].component, "first")
                    self.assertIn("component 'second' is skipped", diagnostics)

    def test_inactive_or_silent_entries_and_a_missing_registry_load_nothing(self) -> None:
        for entry in ({"status": "pending", "mcp": active("demo")["mcp"]},
                      {"status": "active", "mcp": {"tool": "component_mcp_tools/demo.yaml"}},
                      {"status": "active"}):
            self.assertEqual(self.load({"demo": entry})[0], {})
        with contextlib.redirect_stderr(io.StringIO()) as diagnostics:
            self.assertEqual(component_tools.load_tools(self.base / "absent"), {})
        self.assertIn("component registry is unusable", diagnostics.getvalue())

    def test_malformed_declarations_are_skipped_with_a_safe_reason_only(self) -> None:
        for label, (bad, document) in MALFORMED.items():
            with self.subTest(label):
                tools, diagnostics = self.load(
                    {"bad": bad, "demo": active("demo")}, {},
                    None if document is None else (lambda root: raw_declaration(root, "bad", document)))
                self.assertEqual(set(tools), {"demo_lookup"}, diagnostics)
                self.assertRegex(diagnostics, r"component 'bad' is skipped: [a-z_]+\n")
                self.assertTrue(SKIP.fullmatch(diagnostics.strip()), diagnostics)
        # An identifier that is not safe to echo is replaced, never printed.
        tools, diagnostics = self.load({"bad\nname": active("bad"), "demo": active("demo")})
        self.assertEqual(set(tools), {"demo_lookup"})
        self.assertEqual(diagnostics, "cannbot-mcp: component '?' is skipped: not_found\n")

    def test_control_options_and_unusable_property_names_are_rejected(self) -> None:
        def schema(name: str, properties: dict) -> dict:
            return {"name": name, "description": "d",
                    "inputSchema": {"type": "object", "properties": properties}}

        text = {"type": "string"}
        reserved = {
            "prepare cache": {"cache": text},
            "read-only flag": {"read_only": {"type": "boolean"}},
            "read-only hyphen spelling": {"read-only": {"type": "boolean"}},
            "read output format": {"json": {"type": "boolean"}},
            "document paths": {"paths": {"type": "array", "items": text}},
            "document size limit": {"max-bytes": {"type": "integer"}},
            "prepare source": {"source_commit": text},
        }
        unusable = {
            "option-like name": {"--output": text},
            "name carrying an option separator": {"api=x": text},
            "hyphenated spelling": {"api-class": text},
            "name with a space": {"has space": text},
            "empty name": {"": text},
            "leading digit": {"2d": text},
        }
        for label, properties in reserved.items():
            with self.subTest(label):
                tools, diagnostics = self.load({"bad": active("bad"), "demo": active("demo")},
                                               {"bad": schema("bad", properties), "demo": DEMO_DECLARATION})
                self.assertEqual(set(tools), {"demo_lookup"}, diagnostics)
                self.assertIn("component 'bad' is skipped: reserved_parameter\n", diagnostics)
        for label, properties in unusable.items():
            with self.subTest(label):
                tools, diagnostics = self.load({"bad": active("bad"), "demo": active("demo")},
                                               {"bad": schema("bad", properties), "demo": DEMO_DECLARATION})
                self.assertEqual(set(tools), {"demo_lookup"}, diagnostics)
                self.assertIn("component 'bad' is skipped: invalid_property_name\n", diagnostics)
        # Both spellings of the component's own parameter stay distinct from the control options.
        tools, _ = self.load({"demo": active("demo")},
                             {"demo": schema("demo_lookup", {"query": text, "output_dir": text,
                                                             "session_timeout": {"type": "integer"}})})
        self.assertEqual(tools["demo_lookup"].parameters, {"query", "output_dir", "session_timeout"})

    def test_builtin_tool_names_are_rejected_without_reserved_names(self) -> None:
        root = synthetic_root(self.base / "builtins", {name: active(name) for name in sorted(BUILTINS)},
                              {name: declared(name, {"q": {"type": "string"}}) for name in BUILTINS})
        with contextlib.redirect_stderr(io.StringIO()) as diagnostics:
            self.assertEqual(component_tools.load_tools(root), {})
        self.assertEqual(diagnostics.getvalue().count("is skipped: duplicate_tool_name"), len(BUILTINS))

    def test_cache_env_may_not_name_a_secret(self) -> None:
        for cache_env in ("CANNBOT_MCP_TOKENS", "CANNBOT_MCP_AUTH_SECRET", "MY_API_KEY", "GIT_PASSWORD",
                          "cannbot_asc_devkit_cache", "CANNBOT-ASC-DEVKIT-CACHE", 5):
            with self.subTest(cache_env=cache_env):
                tools, diagnostics = self.load({"demo": active("demo", cache_env=cache_env)})
                self.assertEqual(tools, {}, diagnostics)
                self.assertIn("component 'demo' is skipped: invalid_cache_env\n", diagnostics)
        tools, _ = self.load({"demo": active("demo", cache_env="CANNBOT_ASC_DEVKIT_CACHE")})
        self.assertEqual(tools["demo_lookup"].cache_env, "CANNBOT_ASC_DEVKIT_CACHE")
        tools, _ = self.load({"demo": active("demo")})
        self.assertEqual(tools["demo_lookup"].cache_env, "")

    def test_archive_env_may_only_name_a_component_archive_source(self) -> None:
        for archive_env in ("CANNBOT_MCP_AUTH_SECRET", "CANNBOT_ASC_DEVKIT_CACHE", "CANNBOT_X_ARCHIVE_URL_KEY",
                            "MY_ARCHIVE_URL", "CANNBOT-X-ARCHIVE-URL"):
            with self.subTest(archive_env=archive_env):
                tools, diagnostics = self.load({"demo": active("demo", archive_env=archive_env)})
                self.assertEqual(tools, {}, diagnostics)
                self.assertIn("component 'demo' is skipped: invalid_archive_env\n", diagnostics)
        tools, _ = self.load({"demo": active("demo", archive_env="CANNBOT_ASC_DEVKIT_ARCHIVE_URL")})
        self.assertEqual((tools["demo_lookup"].archive_env, tools["demo_lookup"].cache_env),
                         ("CANNBOT_ASC_DEVKIT_ARCHIVE_URL", ""))

    def test_component_cache_must_not_alias_the_managed_snapshot(self):
        root = synthetic_root(self.base / "overlap", {
            "demo": active("demo", cache_env="CANNBOT_DEMO_CACHE")}, {"demo": DEMO_DECLARATION})
        managed = root / "artifacts/mcp-cache"
        managed.mkdir(parents=True)
        (root / "alias").symlink_to(managed, target_is_directory=True)
        (root / ".cannbot").mkdir()
        (root / ".cannbot/knowledge.env").write_text("CANNBOT_DEMO_CACHE=alias/devkit\n")
        with self.assertRaises(component_tools.CacheConflict):
            component_tools.load_tools(root)

    def test_root_rejects_foreign_or_writable_resources(self):
        with tempfile.TemporaryDirectory() as tmp:
            resource = Path(tmp) / "script.py"
            resource.touch(mode=0o600)
            resource.chmod(0o666)
            with mock.patch.object(os, "geteuid", return_value=0, create=True):
                with self.assertRaisesRegex(component_tools.DeclarationError, "untrusted_component_path"):
                    component_tools._trusted(Path(tmp), recursive=True)

    def test_unresolvable_cache_location_skips_only_that_tool_with_a_safe_reason(self) -> None:
        root = synthetic_root(self.base / "cache-location", {
            "demo": active("demo", cache_env="CANNBOT_DEMO_CACHE"), "other": active("other")}, {
            "demo": DEMO_DECLARATION, "other": declared("other_lookup", {"query": {"type": "string"}})})
        with mock.patch.dict(os.environ, {"CANNBOT_DEMO_CACHE": "~nosuchuser/private-cache"}), \
                contextlib.redirect_stderr(io.StringIO()) as diagnostics:
            # The tool whose redirected cache cannot be located is not served at all;
            # the component without a redirected cache keeps its tool.
            self.assertEqual(set(self.enable(root)), {"other_lookup"})
        self.assertEqual(set(server._COMPONENT_SECRETS), {str(root), str(root.resolve())})
        self.assertIn("component 'demo' is skipped: unresolved_cache_path\n", diagnostics.getvalue())
        self.assertNotIn("nosuchuser", diagnostics.getvalue())

    def test_sdk_serves_the_valid_tools_beside_malformed_declarations(self) -> None:
        entries = {"demo": active("demo")}
        documents = {}
        for index, (bad, document) in enumerate(MALFORMED.values()):
            entries[f"bad{index}"] = {**bad, "mcp": {**bad["mcp"], "tool": f"component_mcp_tools/bad{index}.yaml"}}
            if document is not None:
                documents[f"bad{index}"] = document
        root = synthetic_root(self.base / "served-malformed", entries, {"demo": DEMO_DECLARATION})
        for name, document in documents.items():
            raw_declaration(root, name, document)
        with contextlib.redirect_stderr(io.StringIO()) as diagnostics:
            self.assertEqual(set(self.enable(root)), {"demo_lookup"})
        self.assertEqual(set(sdk_tools()), BUILTINS | {"demo_lookup", READ})
        result = sdk_call("demo_lookup", {"query": "known"})
        self.assertFalse(result.is_error, text_of(result))  # type: ignore[attr-defined]
        self.assertEqual(result.structured_content["count"], 1)  # type: ignore[attr-defined]
        self.assertEqual(diagnostics.getvalue().count("is skipped:"), len(MALFORMED))
        # Declarations are validated once at startup: a later edit changes nothing served.
        (root / "governance/schemas/component_mcp_tools/demo.yaml").write_text("name: [\n", encoding="utf-8")
        self.assertEqual(set(sdk_tools()), BUILTINS | {"demo_lookup", READ})
        result = sdk_call("demo_lookup", {"query": "known"})
        self.assertFalse(result.is_error, text_of(result))  # type: ignore[attr-defined]


class ComponentBootTests(ServerState, DevkitOfflineCase):
    """main() wiring: the switch, and the original root versus the card snapshot."""

    def setUp(self) -> None:
        DevkitOfflineCase.setUp(self)
        component_root(self.knowledge_root)
        # The read-only card snapshot is a different root without any component registry.
        self.snapshot = engine_fixture_root(Path(self.temp.name) / "snapshot")
        names = ("_ENGINE", "_READER", "_VERSION", "_COMPONENT_TOOLS", "_COMPONENT_ROOT", "_COMPONENT_SECRETS")
        saved = {name: getattr(server, name) for name in names}
        self.addCleanup(self.restore, saved)
        # The snapshot stands in for a release directory mounted read-only.
        readonly = mock.patch.object(server, "_is_writable", return_value=False)
        readonly.start()
        self.addCleanup(readonly.stop)

    def restore(self, saved: dict) -> None:
        booted = (server._ENGINE, server._READER)
        for name, value in saved.items():
            setattr(server, name, value)
        if isinstance(booted[0], server.InProcessEngine) and booted[0] is not saved["_ENGINE"]:
            booted[0].close()
        if booted[1] is not None and booted[1] is not saved["_READER"]:
            booted[1].close()

    def boot(self, switch: str | None, prepared: object = None) -> int:
        environment = {"CANNBOT_KNOWLEDGE_ROOT": str(self.knowledge_root), "CANNBOT_MCP_LOG": "off"}
        if switch is not None:
            environment[server.COMPONENT_SEARCH_ENV] = switch
        with mock.patch.dict(os.environ, environment):
            for name in (server.COMPONENT_SEARCH_ENV, server.READONLY_ENV, server.ENGINE_ENV):
                if name != server.COMPONENT_SEARCH_ENV or switch is None:
                    os.environ.pop(name, None)
            with mock.patch.object(server.mcp_server, "run"):
                if prepared is not None:
                    return server.main(["--transport", "stdio"], prepared=prepared)
                return server.main(["--transport", "stdio"])

    def test_switch_off_keeps_the_three_tools_and_reads_no_declaration(self) -> None:
        with mock.patch.object(server, "load_tools", side_effect=AssertionError("declarations must not be read")):
            for switch in (None, "off", ""):
                self.assertEqual(self.boot(switch), 0)
                self.assertEqual(set(sdk_tools()), BUILTINS)
                self.assertEqual(server._COMPONENT_TOOLS, {})

    def test_unknown_switch_value_refuses_to_start(self) -> None:
        with contextlib.redirect_stderr(io.StringIO()) as diagnostics:
            self.assertEqual(self.boot("yes"), 2)
        self.assertIn("invalid CANNBOT_MCP_COMPONENT_SEARCH='yes'; expected on or off", diagnostics.getvalue())

    def test_switch_on_binds_components_to_the_original_root_not_the_card_snapshot(self) -> None:
        # The deployer's binding of a pre-built snapshot, as verify_readonly_release ends up doing.
        prepared = server.bind_verified_index(
            self.snapshot, verify_index(self.snapshot), server.index_identity(server.index_path(self.snapshot))
        )
        self.assertEqual(self.boot("on", prepared), 0)
        self.assertFalse((self.snapshot / "governance/schemas/component_search.yaml").exists())
        self.publish()
        result = sdk_call(TOOL, {"platform": "950", "cann_version": "9.2.0", "api": "asc_abs"})
        self.assertFalse(result.is_error, text_of(result))  # type: ignore[attr-defined]
        self.assertEqual(set(sdk_tools()), BUILTINS | {TOOL, READ})
        # The component cache stayed under the original root.
        self.assertTrue((self.knowledge_root / "artifacts/ascendc-devkit").is_dir())
        self.assertFalse((self.snapshot / "artifacts/ascendc-devkit").exists())
        # Knowledge cards keep coming from the bound snapshot.
        discovered = sdk_call("discover", {})
        self.assertFalse(discovered.is_error, text_of(discovered))  # type: ignore[attr-defined]
        self.assertEqual(discovered.structured_content["cards"], 2)  # type: ignore[attr-defined]
        self.assertEqual(server._ENGINE.root, self.snapshot)

    def publish(self) -> None:
        result = component_search.prepare(
            self.knowledge_root, archive_url=self.server.url, platform="950", version="9.2.0",
            session_id="deployment:9.2.0", publish=True,
        )
        self.assert_status(result, "ready")


if __name__ == "__main__":
    unittest.main()
