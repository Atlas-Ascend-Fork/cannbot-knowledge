# ----------------------------------------------------------------------------------------------------------
# Copyright (c) 2026 Huawei Technologies Co., Ltd.
# This program is free software: you can redistribute it and/or modify it under the terms and conditions of
# CANN Open Software License Agreement Version 2.0 (the "License").
# Please refer to the License for details. You may not use this file except in compliance with the License.
# THIS SOFTWARE IS PROVIDED ON AN "AS IS" BASIS, WITHOUT WARRANTIES OF ANY KIND, EITHER EXPRESS OR IMPLIED,
# INCLUDING BUT NOT LIMITED TO NON-INFRINGEMENT OF MERCHANTABILITY, OR FITNESS FOR A PARTICULAR PURPOSE.
# See LICENSE in the root of the software repository for the full text of the License.
# ----------------------------------------------------------------------------------------------------------

"""Gateway mount-prefix stripping (CANNBOT_MCP_MOUNT_PREFIX).

A front proxy may forward ``/gateway/mcp`` verbatim instead of
stripping its prefix. The entry ASGI app must then move that prefix into
``root_path`` so both the exact-match route table and the SDK app inside
``inner`` keep working, while URL generation still carries the prefix.
"""
import asyncio
import os
import tempfile
import unittest
from pathlib import Path

import server
import state_store

PREFIX = "/gateway"


class _RecordingInner:
    """Stub MCP app recording the scope it receives."""

    def __init__(self) -> None:
        self.scopes: list[dict] = []

    async def __call__(self, scope: dict, receive: object, send: object) -> None:
        self.scopes.append(scope)
        if scope.get("type") != "http":
            return
        await send({"type": "http.response.start", "status": 404, "headers": []})
        await send({"type": "http.response.body", "body": b"{}"})


class MountPrefixTests(unittest.TestCase):
    ENV_KEYS = (
        server.AUTH_DB_ENV,
        server.AUTH_SECRET_ENV,
        server.MOUNT_PREFIX_ENV,
        server.PUBLIC_PATH_ENV,
        "CANNBOT_MCP_PUBLIC_URL",
    )

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="mount-prefix-")
        self._saved = {k: os.environ.get(k) for k in self.ENV_KEYS}
        os.environ[server.AUTH_DB_ENV] = str(Path(self._tmp.name) / "auth.db")
        os.environ[server.AUTH_SECRET_ENV] = "mount-prefix-secret"
        for key in (server.MOUNT_PREFIX_ENV, server.PUBLIC_PATH_ENV,
                    "CANNBOT_MCP_PUBLIC_URL"):
            os.environ.pop(key, None)
        self.inner = _RecordingInner()
        inner_app = self.inner

        class StubMcpServer:
            def streamable_http_app(self, **_kwargs: object) -> object:
                return inner_app

        self.app = server.build_http_app(
            StubMcpServer(),
            server.TokenList.parse("cbk_mount:mount"),
            server.SlidingWindowRateLimiter(state_store.open_state_store()),
            server.IpCooldown(state_store.open_state_store()),
            0,
            "127.0.0.1",
        )

    def tearDown(self) -> None:
        for key, value in self._saved.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        self._tmp.cleanup()

    def _call(self, path: str, method: str = "GET", body: bytes = b"") -> int | None:
        sent: list[dict] = []

        async def receive() -> dict:
            return {"type": "http.request", "body": body, "more_body": False}

        async def send(message: dict) -> None:
            sent.append(message)

        scope = {
            "type": "http",
            "method": method,
            "path": path,
            "raw_path": path.encode(),
            "query_string": b"",
            "headers": [],
            "client": ("10.6.6.6", 44444),
        }
        asyncio.run(self.app(scope, receive, send))
        return sent[0]["status"] if sent else None

    def test_prefix_resolution(self) -> None:
        os.environ[server.MOUNT_PREFIX_ENV] = "/from-env"
        os.environ["CANNBOT_MCP_PUBLIC_URL"] = "http://h/from-public-url"
        self.assertEqual("/from-env", server._mount_prefix())
        os.environ.pop(server.MOUNT_PREFIX_ENV)
        self.assertEqual("/from-public-url", server._mount_prefix())
        os.environ["CANNBOT_MCP_PUBLIC_URL"] = "http://h"
        self.assertEqual("", server._mount_prefix())
        for raw, expected in (
            ("gateway", PREFIX),
            ("/gateway/", PREFIX),
            ("  /gateway  ", PREFIX),
            ("/", ""),
            ("", ""),
        ):
            with self.subTest(raw=raw):
                os.environ[server.MOUNT_PREFIX_ENV] = raw
                self.assertEqual(expected, server._mount_prefix())

    def test_prefixed_paths_reach_the_app_unprefixed(self) -> None:
        os.environ[server.MOUNT_PREFIX_ENV] = PREFIX

        self.assertEqual(404, self._call(f"{PREFIX}/mcp", method="POST", body=b"{}"))
        scope = self.inner.scopes[-1]
        self.assertEqual("/mcp", scope["path"])
        self.assertEqual(PREFIX, scope["root_path"])
        self.assertEqual(b"/mcp", scope["raw_path"])

        # The route table sees the bare path too, so /health works under it.
        self.assertEqual(200, self._call(f"{PREFIX}/health"))
        self.assertEqual(1, len(self.inner.scopes))

        # /gatewayx is NOT under /gateway.
        self.assertNotEqual(200, self._call(f"{PREFIX}x/health"))
        self.assertEqual(f"{PREFIX}x/health", self.inner.scopes[-1]["path"])

        self._call(PREFIX)
        self.assertEqual("/", self.inner.scopes[-1]["path"])
        self.assertEqual(PREFIX, server._link_prefix())

    def test_discovery_paths_are_served(self) -> None:
        os.environ[server.MOUNT_PREFIX_ENV] = PREFIX
        # RFC 9728 insertion form: the well-known doc lives at the origin,
        # so its path never starts with the mount, and the suffixed form
        # clients derive is served as well.
        for path in (
            "/.well-known/oauth-protected-resource",
            "/.well-known/oauth-protected-resource" + PREFIX + "/mcp",
        ):
            with self.subTest(path=path):
                self.assertEqual(200, self._call(path))
        self.assertEqual([], self.inner.scopes)

    def test_unset_prefix_never_rewrites(self) -> None:
        # Only paths that fall through to `inner` can show the rewrite;
        # /health and / are answered by the route table itself.
        for path in ("/mcp", f"{PREFIX}/mcp", "/unknown/path"):
            with self.subTest(path=path):
                self.inner.scopes.clear()
                self._call(path)
                self.assertEqual(path, self.inner.scopes[0]["path"])
                self.assertEqual("", self.inner.scopes[0].get("root_path") or "")

    def test_path_shapes_that_used_to_escape_the_mount(self) -> None:
        os.environ[server.MOUNT_PREFIX_ENV] = PREFIX

        def scope(path: str, root_path: str = "") -> dict:
            built = {
                "type": "http",
                "method": "GET",
                "path": path,
                "raw_path": path.encode(),
                "query_string": b"",
                "headers": [],
                "client": ("10.6.6.6", 44444),
            }
            if root_path:
                built["root_path"] = root_path
            return built

        # Starlette's 307 fix-up builds its target from path only, so
        # /<prefix>/mcp/ used to redirect to /mcp — outside the mount.
        stripped = server._strip_mount_prefix(scope(f"{PREFIX}/mcp/"))
        self.assertEqual("/mcp", stripped["path"])
        self.assertEqual(PREFIX, stripped["root_path"])

        # A front proxy that already announced the prefix (uvicorn
        # --root-path) must not get it appended twice.
        stripped = server._strip_mount_prefix(scope(f"{PREFIX}/mcp", root_path=PREFIX))
        self.assertEqual("/mcp", stripped["path"])
        self.assertEqual(PREFIX, stripped["root_path"])


if __name__ == "__main__":
    unittest.main()
