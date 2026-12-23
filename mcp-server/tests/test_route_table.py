# ----------------------------------------------------------------------------------------------------------
# Copyright (c) 2026 Huawei Technologies Co., Ltd.
# This program is free software, you can redistribute it and/or modify it under the terms and conditions of
# CANN Open Software License Agreement Version 2.0 (the "License").
# Please refer to the License for details. You may not use this file except in compliance with the License.
# THIS SOFTWARE IS PROVIDED ON AN "AS IS" BASIS, WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, EITHER EXPRESS OR
# IMPLIED, INCLUDING BUT NOT LIMITED TO NON-INFRINGEMENT, MERCHANTABILITY, OR FITNESS FOR A PARTICULAR PURPOSE.
# See the License for the specific language governing permissions and limitations under the License.
# ----------------------------------------------------------------------------------------------------------

"""Declarative route-table dispatch tests.

The ASGI dispatch in build_http_app is driven by a declarative route
table: ordered rows of (paths, methods) -> handler, first match wins,
and everything unmatched (unknown HTTP paths, non-http scopes) falls
through to the MCP app. These tests pin that contract — row coverage,
the /api/keys method rows, the request-time discovery path resolution —
plus the fallback behaviour. Endpoint response bodies stay locked by
the existing HTTP suites (the equivalence guardrail for the refactor);
the custom /authorize-page-over-SDK-route priority is covered by the
SDK wiring suites and is untouched here.
"""
import asyncio
import json
import os
import tempfile
import unittest
from pathlib import Path

import server
import state_store


class _RecordingInner:
    """Stub MCP app recording every scope it receives."""

    def __init__(self) -> None:
        self.scopes: list[dict] = []

    async def __call__(self, scope: dict, receive: object, send: object) -> None:
        self.scopes.append(scope)
        if scope.get("type") != "http":
            return
        await send(
            {
                "type": "http.response.start",
                "status": 404,
                "headers": [(b"content-type", b"application/json")],
            }
        )
        await send({"type": "http.response.body", "body": b"{}"})


class _RouteTableEnv(unittest.TestCase):
    """Shared env scaffolding: hermetic auth state, recording inner app."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        env_keys = (server.AUTH_DB_ENV, server.AUTH_SECRET_ENV)
        self._saved = {k: os.environ.get(k) for k in env_keys}
        os.environ[server.AUTH_DB_ENV] = str(Path(self._tmp.name) / "auth.db")
        os.environ[server.AUTH_SECRET_ENV] = "test-secret"
        self.inner = _RecordingInner()
        inner_app = self.inner

        class StubMcpServer:
            def streamable_http_app(self, **_kwargs: object) -> object:
                return inner_app

        self.app = server.build_http_app(
            StubMcpServer(),
            server.TokenList.parse("cbk_route:route"),
            server.SlidingWindowRateLimiter(state_store.open_state_store()),
            server.IpCooldown(state_store.open_state_store()),
            0,
            "127.0.0.1",
        )

    def tearDown(self) -> None:
        for k, v in self._saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        self._tmp.cleanup()

    def _call(
        self,
        path: str,
        method: str = "GET",
        body: bytes = b"",
        headers: list | None = None,
    ) -> tuple[int | None, bytes, list[dict]]:
        sent: list[dict] = []

        async def receive() -> dict:
            return {"type": "http.request", "body": body, "more_body": False}

        async def send(message: dict) -> None:
            sent.append(message)

        scope = {
            "type": "http",
            "method": method,
            "path": path,
            "query_string": b"",
            "headers": headers or [],
            "client": ("10.6.6.6", 44444),
        }
        asyncio.run(self.app(scope, receive, send))
        status = sent[0]["status"] if sent else None
        payload = b"".join(
            m.get("body", b"") for m in sent if m["type"] == "http.response.body"
        )
        return status, payload, sent


class RouteTableContractTests(_RouteTableEnv):
    """The app exposes the ordered table; rows cover every endpoint."""

    def _table(self) -> list:
        table = getattr(self.app, "http_route_table", None)
        self.assertIsNotNone(
            table, "build_http_app must attach its declarative route table"
        )
        return list(table)

    def _static_paths(self) -> list[str]:
        paths: list[str] = []
        for row in self._table():
            self.assertTrue(callable(getattr(row, "handler", None)))
            resolved = row.paths() if callable(row.paths) else row.paths
            self.assertTrue(resolved)
            if not callable(row.paths):
                paths.extend(resolved)
        return paths

    def test_static_rows_cover_the_endpoint_surface(self) -> None:
        expected = [
            "/health",
            "/ready",
            "/api/keys",
            "/api/keys",
            "/api/keys",
            "/api/keys",
            "/oauth/authorize",
            "/oauth/authorize/confirm",
            "/oauth/device/code",
            "/oauth/device/token",
            "/oauth/gitcode/login",
            "/oauth/gitcode/callback",
            "/activate",
            "/register",
            "/mcp",
        ]
        self.assertEqual(expected, self._static_paths())

    def test_discovery_rows_resolve_paths_per_request(self) -> None:
        dynamic = [
            row
            for row in self._table()
            if callable(row.paths)
        ]
        self.assertEqual(2, len(dynamic))
        resolved = sorted(tuple(sorted(row.paths())) for row in dynamic)
        self.assertEqual(
            [
                (
                    "/.well-known/oauth-authorization-server",
                    "/.well-known/oauth-authorization-server/mcp",
                ),
                (
                    "/.well-known/oauth-protected-resource",
                    "/.well-known/oauth-protected-resource/mcp",
                ),
            ],
            resolved,
        )

    def test_api_keys_method_rows_are_specific_then_wildcard(self) -> None:
        keys_rows = [
            row
            for row in self._table()
            if not callable(row.paths) and "/api/keys" in row.paths
        ]
        self.assertEqual(4, len(keys_rows))
        self.assertEqual(
            [frozenset({"POST"}), frozenset({"GET"}), frozenset({"DELETE"}), None],
            [row.methods for row in keys_rows],
        )

    def test_health_is_first_and_mcp_is_last(self) -> None:
        table = self._table()
        self.assertEqual("/health", table[0].paths[0])
        self.assertEqual("/mcp", table[-1].paths[0])


class DispatchBehaviorTests(_RouteTableEnv):
    """Dispatch outcomes through the table, via a recording inner app."""

    def test_unknown_http_path_falls_through_to_inner(self) -> None:
        status, _, _ = self._call("/no-such-path")
        self.assertEqual(404, status)
        self.assertEqual(1, len(self.inner.scopes))
        self.assertEqual("/no-such-path", self.inner.scopes[0]["path"])

    def test_non_http_scope_falls_through_to_inner(self) -> None:
        async def receive() -> dict:
            return {"type": "lifespan", "message": "lifespan.startup"}

        async def send(message: dict) -> None:
            pass

        scope = {"type": "lifespan", "message": "lifespan.startup"}
        asyncio.run(self.app(scope, receive, send))
        self.assertEqual(1, len(self.inner.scopes))

    def test_health_row_answers_without_auth(self) -> None:
        status, payload, _ = self._call("/health")
        self.assertEqual(200, status)
        self.assertEqual({"status": "ok"}, json.loads(payload))
        self.assertEqual([], self.inner.scopes)

    def test_api_keys_guard_runs_before_method_dispatch(self) -> None:
        # A method the /api/keys rows do not name still passes through
        # the JWT guard first: no bearer -> 401 (not the 405 the
        # wildcard row would send with a valid identity).
        status, payload, _ = self._call("/api/keys", method="PUT")
        self.assertEqual(401, status)
        self.assertEqual("unauthorized", json.loads(payload)["error"])
        self.assertEqual([], self.inner.scopes)

    def test_register_row_answers_without_reaching_inner(self) -> None:
        status, payload, _ = self._call("/register")
        self.assertEqual(200, status)
        self.assertEqual(
            "cannbot-knowledge-public", json.loads(payload)["client_id"]
        )
        self.assertEqual([], self.inner.scopes)

    def test_suffixed_9728_row_answers_without_reaching_inner(self) -> None:
        status, payload, _ = self._call("/.well-known/oauth-protected-resource/mcp")
        self.assertEqual(200, status)
        self.assertEqual(
            "cannbot-knowledge", json.loads(payload)["resource_name"]
        )
        self.assertEqual([], self.inner.scopes)

    def test_mcp_row_uses_the_gate_before_the_inner_app(self) -> None:
        # Single track: a no-token request passes the gate (which counts
        # the failure toward the IP cooldown) and forwards anonymously to
        # the inner app — the stub answers 404, proving the row dispatched
        # through the gate path into inner rather than the 401 render the
        # deleted handwritten chain used to produce.
        status, _, _ = self._call("/mcp", method="POST", body=b"{}")
        self.assertEqual(404, status)
        self.assertEqual(1, len(self.inner.scopes))


class DiscoveryPathRequestTimeTests(_RouteTableEnv):
    """Discovery rows keep resolving PUBLIC_PATH at request time."""

    PREFIX = "/gw/prefix"

    def test_prefix_set_after_build_still_routes_discovery(self) -> None:
        saved = os.environ.get(server.PUBLIC_PATH_ENV)
        os.environ[server.PUBLIC_PATH_ENV] = self.PREFIX
        try:
            for path in (
                f"/.well-known/oauth-protected-resource{self.PREFIX}",
                f"/.well-known/oauth-protected-resource{self.PREFIX}/mcp",
                f"/.well-known/oauth-authorization-server{self.PREFIX}",
            ):
                with self.subTest(path=path):
                    status, _, _ = self._call(path)
                    self.assertEqual(200, status)
                    self.assertEqual([], self.inner.scopes)
        finally:
            if saved is None:
                os.environ.pop(server.PUBLIC_PATH_ENV, None)
            else:
                os.environ[server.PUBLIC_PATH_ENV] = saved


if __name__ == "__main__":
    unittest.main()
