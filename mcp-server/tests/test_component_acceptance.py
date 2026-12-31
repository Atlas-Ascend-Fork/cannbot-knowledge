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

"""Cross-ticket acceptance of component search on the real MCP SDK client.

Two registry components with different parameters are served side by side:
the parameter stub of the tool-face tests and a second stub whose read holds
its process for a while. The seams are tools/list, tools/call and the HTTP
entry; no official archive or network is involved.
"""
from __future__ import annotations

import asyncio
import hashlib
import importlib
import json
import os
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT))
sys.path.insert(0, str(REPO_ROOT / "mcp-server"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import component_runner  # noqa: E402
import server  # noqa: E402
import state_store  # noqa: E402
from test_component_tools import (  # noqa: E402
    BUILTINS, DEMO_DECLARATION, READ, active, sdk_call, sdk_tools, synthetic_root, text_of,
)

PUBLIC_URL = "http://127.0.0.1:9988"
SLOW_DECLARATION = {
    "name": "slow_lookup",
    "description": "Second component whose parameters differ from the first.",
    "inputSchema": {"type": "object", "additionalProperties": False, "required": ["term"],
                    "properties": {"term": {"type": "string", "minLength": 1},
                                   "offset": {"type": "integer", "minimum": 0}}},
}
SLOW_ENTRYPOINT = textwrap.dedent(
    '''\
    """Offline stub component: one hit; its read holds the process for the configured delay."""
    import hashlib
    import json
    import sys
    import time
    from pathlib import Path

    options = sys.argv[1:]
    root = Path(options[options.index("--knowledge-root") + 1])
    identity = {"source_commit": "artifact:" + "b" * 64, "platform": "950", "cann_version": "9.2.0",
                "arch": "3510"}
    if options[0] == "search":
        print(json.dumps({**identity, "schema": "slow-results/1", "results": [{"path": "docs/slow.md"}]}))
    else:
        time.sleep(float((root / "slow/delay").read_text()))
        text = (root / "docs/slow.md").read_text()
        print(json.dumps({**identity, "files": [{"path": "docs/slow.md", "text": text, "complete": True,
                                                  "sha256": hashlib.sha256(text.encode()).hexdigest()}]}))
    '''
)
TEXT = "# slow\nbody\n"


class ComponentAcceptanceTests(unittest.TestCase):
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.base = Path(temporary.name)
        self.root = synthetic_root(
            self.base / "knowledge", {"demo": active("demo"), "slow": active("slow", "slow/component.py")},
            {"demo": DEMO_DECLARATION, "slow": SLOW_DECLARATION},
        )
        (self.root / "slow").mkdir()
        (self.root / "slow/component.py").write_text(SLOW_ENTRYPOINT, encoding="utf-8")
        (self.root / "slow/delay").write_text("0", encoding="utf-8")
        (self.root / "docs").mkdir()
        (self.root / "docs/slow.md").write_text(TEXT, encoding="utf-8")
        names = ("_COMPONENT_TOOLS", "_COMPONENT_ROOT", "_COMPONENT_SECRETS")
        saved = {name: getattr(server, name) for name in names}
        self.addCleanup(lambda: [setattr(server, name, value) for name, value in saved.items()])
        server.enable_component_tools(self.root)

    def slow_hit(self) -> str:
        result = sdk_call("slow_lookup", {"term": "anything"})
        self.assertFalse(result.is_error, text_of(result))  # type: ignore[attr-defined]
        return result.structured_content["results"][0]["document_id"]  # type: ignore[attr-defined]

    def test_two_components_keep_their_own_schemas_and_share_one_read_tool(self) -> None:
        tools = sdk_tools()
        self.assertEqual(set(tools), BUILTINS | {"demo_lookup", "slow_lookup", READ})
        self.assertEqual(tools["demo_lookup"].input_schema, DEMO_DECLARATION["inputSchema"])
        self.assertEqual(tools["slow_lookup"].input_schema, SLOW_DECLARATION["inputSchema"])
        first = sdk_call("demo_lookup", {"query": "known", "count": 3})
        second = sdk_call("slow_lookup", {"term": "anything", "offset": 1})
        self.assertEqual(first.structured_content["received"], ["--query=known", "--count=3"])  # type: ignore[attr-defined]
        self.assertEqual(second.structured_content["results"][0]["path"], "docs/slow.md")  # type: ignore[attr-defined]
        # Each component validates the parameters it declared itself.
        for tool, arguments in (("slow_lookup", {"query": "known"}), ("demo_lookup", {"term": "x"})):
            with self.subTest(tool=tool):
                result = sdk_call(tool, arguments)
                self.assertTrue(result.is_error)  # type: ignore[attr-defined]
                self.assertIn("rejected the arguments", text_of(result))
        read = sdk_call(READ, {"document_id": second.structured_content["results"][0]["document_id"]})  # type: ignore[attr-defined]
        self.assertFalse(read.is_error, text_of(read))  # type: ignore[attr-defined]
        page = read.structured_content["files"][0]  # type: ignore[attr-defined]
        self.assertEqual((page["path"], page["text"], page["sha256"]),
                         ("docs/slow.md", TEXT, hashlib.sha256(TEXT.encode()).hexdigest()))
        self.assertNotIn(str(self.base), json.dumps(read.structured_content))  # type: ignore[attr-defined]

    def test_a_slow_read_and_a_search_share_one_bounded_runner(self) -> None:
        saved, component_runner._RUNNER = component_runner._RUNNER, component_runner.ComponentRunner(
            concurrency=1, queue_depth=1, queue_timeout_s=0.3
        )
        self.addCleanup(lambda: setattr(component_runner, "_RUNNER", saved))
        (self.root / "slow/delay").write_text("1", encoding="utf-8")
        document_id = self.slow_hit()

        async def interleave() -> tuple[object, object, object]:
            from mcp import Client

            async with Client(server.mcp_server) as client:
                read = asyncio.create_task(client.call_tool(READ, {"document_id": document_id}))
                await asyncio.sleep(0.3)
                refused = await client.call_tool("demo_lookup", {"query": "known"})
                return refused, await read, await client.call_tool("demo_lookup", {"query": "known"})

        refused, read, after = asyncio.run(interleave())
        self.assertTrue(refused.is_error)  # type: ignore[attr-defined]
        self.assertEqual(refused.structured_content["error_kind"], "overloaded")  # type: ignore[attr-defined]
        self.assertIn("failed (overloaded)", text_of(refused))
        self.assertFalse(read.is_error, text_of(read))  # type: ignore[attr-defined]
        self.assertEqual(read.structured_content["files"][0]["text"], TEXT)  # type: ignore[attr-defined]
        self.assertFalse(after.is_error, text_of(after))  # type: ignore[attr-defined]

    def test_component_calls_inherit_the_http_auth_and_rate_limit(self) -> None:
        names = (server.SDK_AUTH_ENV, "CANNBOT_MCP_PUBLIC_URL", server.AUTH_SECRET_ENV, server.AUTH_DB_ENV,
                 server.GITCODE_VERIFY_ENV, server.LOG_ENV)
        saved = {name: os.environ.get(name) for name in names}
        state = self.base / "state"
        os.environ.update({
            server.SDK_AUTH_ENV: "on", "CANNBOT_MCP_PUBLIC_URL": PUBLIC_URL,
            server.AUTH_SECRET_ENV: "component-acceptance-secret", server.AUTH_DB_ENV: str(state / "auth.db"),
            server.GITCODE_VERIFY_ENV: "off", server.LOG_ENV: "off",
        })
        from starlette.testclient import TestClient

        def reload() -> None:
            importlib.reload(server)
            server.enable_component_tools(self.root)

        def restore() -> None:
            for name, value in saved.items():
                if value is None:
                    os.environ.pop(name, None)
                else:
                    os.environ[name] = value
            reload()

        self.addCleanup(restore)
        reload()
        app = server.build_http_app(
            server.mcp_server, server.TokenList.parse("cbk_ready:ready"),
            server.SlidingWindowRateLimiter(state_store.open_state_store()),
            server.IpCooldown(state_store.open_state_store()), 2, "127.0.0.1",
        )
        token = server._SDK_TOKEN_AUTHORITY.sign("component-user", "access", audience=PUBLIC_URL + "/mcp")[0]
        headers = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json",
                   "Authorization": f"Bearer {token}"}
        call = {"jsonrpc": "2.0", "id": 2, "method": "tools/call",
                "params": {"name": "demo_lookup", "arguments": {"query": "known"}}}
        initialize = {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
            "protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "acceptance", "version": "0"}}}
        no_token = {key: value for key, value in headers.items() if key != "Authorization"}
        with TestClient(app, base_url=PUBLIC_URL) as client:
            # The gate decides before the request reaches any tool: no token, or a
            # spent budget, never starts a component process.
            refused = mock.patch.object(
                asyncio, "create_subprocess_exec", side_effect=AssertionError("component process must not start")
            )
            with refused:
                self.assertEqual(401, client.post("/mcp", json=call, headers=no_token).status_code)
            self.assertEqual(200, client.post("/mcp", json=initialize, headers=headers).status_code)
            admitted = client.post("/mcp", json=call, headers=headers)
            with refused:
                limited = client.post("/mcp", json=call, headers=headers)
            self.assertEqual(429, limited.status_code)
        self.assertEqual(200, admitted.status_code)
        self.assertIn("demo-results/1", admitted.text)


if __name__ == "__main__":
    unittest.main()
