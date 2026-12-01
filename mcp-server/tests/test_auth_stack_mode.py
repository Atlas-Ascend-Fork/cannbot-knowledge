# ----------------------------------------------------------------------------------------------------------
# Copyright (c) 2026 Huawei Technologies Co., Ltd.
# This program is free software, you can redistribute it and/or modify it under the terms and conditions of
# CANN Open Software License Agreement Version 2.0 (the "License").
# Please refer to the License for details. You may not use this file except in compliance with the License.
# THIS SOFTWARE IS PROVIDED ON AN "AS IS" BASIS, WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, EITHER EXPRESS OR
# IMPLIED, INCLUDING BUT NOT LIMITED TO NON-INFRINGEMENT, MERCHANTABILITY, OR FITNESS FOR A PARTICULAR PURPOSE.
# See the License for the specific language governing permissions and limitations under the License.
# ----------------------------------------------------------------------------------------------------------

"""AuthStackMode assembly-time declaration tests (ticket A3, slimmed).

The auth-stack mode is decided when the module wiring assembles the
MCPServer and recorded as an explicit, immutable declaration;
build_http_app reads that declaration — or an explicitly injected
replacement — instead of reflecting MCPServer internal attributes.
These tests pin the three structural locks that survive the
single-track deletion: the default (URL-less) declaration content, the
declaration's immutability, that build_http_app never reflects SDK
internals, and that an injected declaration wins at build time. The
SDK-on wiring behaviour is locked by test_sdk_as_wiring /
test_sdk_rs_wiring.
"""
import asyncio
import dataclasses
import importlib
import inspect
import json
import os
import tempfile
import unittest
from pathlib import Path

import server
import state_store

PUBLIC_URL_ENV = "CANNBOT_MCP_PUBLIC_URL"
PUBLIC_URL = "http://127.0.0.1:9977"
RESOURCE_URL = PUBLIC_URL + "/mcp"

_OMIT = object()


class _RecordingInner:
    """Stub MCP app recording every scope it receives."""

    def __init__(self) -> None:
        self.scopes: list[dict] = []

    async def __call__(self, scope: dict, receive: object, send: object) -> None:
        self.scopes.append(scope)
        await send(
            {
                "type": "http.response.start",
                "status": 404,
                "headers": [(b"content-type", b"application/json")],
            }
        )
        await send({"type": "http.response.body", "body": b"{}"})


class _OffWiringEnv(unittest.TestCase):
    """Guarantee the module wiring is the SDK-off default for the class."""

    @classmethod
    def setUpClass(cls) -> None:
        cls._tmp = tempfile.TemporaryDirectory(prefix="auth-stack-mode-")
        names = (
            server.SDK_AUTH_ENV,
            PUBLIC_URL_ENV,
            server.AUTH_DB_ENV,
            server.AUTH_SECRET_ENV,
        )
        cls._saved = {name: os.environ.get(name) for name in names}
        os.environ.pop(server.SDK_AUTH_ENV, None)
        os.environ.pop(PUBLIC_URL_ENV, None)
        os.environ[server.AUTH_DB_ENV] = str(Path(cls._tmp.name) / "auth.db")
        os.environ[server.AUTH_SECRET_ENV] = "auth-stack-mode-secret"
        importlib.reload(server)

    @classmethod
    def tearDownClass(cls) -> None:
        for name, value in cls._saved.items():
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value
        importlib.reload(server)
        cls._tmp.cleanup()

    def setUp(self) -> None:
        self.inner = _RecordingInner()

    def _app(self, stub: object | None = None, auth_mode: object = _OMIT) -> object:
        inner_app = self.inner

        if stub is None:
            class StubMcpServer:
                def streamable_http_app(self, **_kwargs: object) -> object:
                    return inner_app

            stub = StubMcpServer()
        kwargs = {} if auth_mode is _OMIT else {"auth_mode": auth_mode}
        return server.build_http_app(
            stub,
            server.TokenList.parse("cbk_mode:mode"),
            server.SlidingWindowRateLimiter(state_store.open_state_store()),
            server.IpCooldown(state_store.open_state_store()),
            0,
            "127.0.0.1",
            **kwargs,
        )

    def _call(
        self,
        app: object,
        path: str,
        method: str = "GET",
        body: bytes = b"",
        token: str | None = None,
    ) -> tuple[int | None, bytes, dict | None]:
        sent: list[dict] = []

        async def receive() -> dict:
            return {"type": "http.request", "body": body, "more_body": False}

        async def send(message: dict) -> None:
            sent.append(message)

        headers: list[tuple[bytes, bytes]] = []
        if token is not None:
            headers.append((b"authorization", f"Bearer {token}".encode()))
        scope = {
            "type": "http",
            "method": method,
            "path": path,
            "query_string": b"",
            "headers": headers,
            "client": ("10.5.5.5", 44444),
        }
        asyncio.run(app(scope, receive, send))
        start = next((m for m in sent if m.get("type") == "http.response.start"), None)
        status = start["status"] if start else None
        payload = b"".join(
            m.get("body", b"") for m in sent if m["type"] == "http.response.body"
        )
        return status, payload, start


class ModeDeclarationTests(_OffWiringEnv):
    """The off wiring records a fully handwritten declaration."""

    def test_default_declaration_and_immutability(self) -> None:
        # URL-less import state declares the unmounted declaration, and
        # runtime is read-only: nothing may flip the mode after the
        # wiring assembled it.
        mode = server._AUTH_STACK_MODE
        self.assertIsInstance(mode, server.AuthStackMode)
        self.assertFalse(mode.sdk_rs_active)
        self.assertIsNone(mode.sdk_bearer_verifier)
        with self.assertRaises(dataclasses.FrozenInstanceError):
            mode.sdk_as_active = True

    def test_build_http_app_does_not_reflect_sdk_internals(self) -> None:
        # The runtime path must be free of the former mode sniffing:
        # no read of the SDK server object's internal attribute names,
        # no getattr probing of the passed server at all.
        source = inspect.getsource(server.build_http_app)
        for name in (
            "_token_verifier",
            "_auth_server_provider",
            "_custom_starlette_routes",
        ):
            self.assertNotIn(name, source)
        self.assertNotIn("getattr(knowledge_server", source)


class InjectedModeTests(_OffWiringEnv):
    """Runtime defers to an explicitly injected declaration."""

    def test_injected_mode_wins_over_the_module_declaration(self) -> None:
        # The module is wired off, yet a build with an injected
        # SDK-AS declaration takes the SDK-mode branches: the
        # handwritten /oauth/authorize and /register legs yield, and
        # the 8414 document switches to the SDK endpoint shape.
        injected = server.AuthStackMode(
            sdk_rs_active=False,
            sdk_as_active=True,
            sdk_feature_endpoints=False,
            sdk_auth_settings=None,
        )
        app = self._app(auth_mode=injected)
        status, _, _ = self._call(app, "/oauth/authorize")
        self.assertEqual(404, status)
        status, _, _ = self._call(app, "/register", method="POST")
        self.assertEqual(404, status)
        self.assertEqual(1, len(self.inner.scopes))
        self.assertEqual("/register", self.inner.scopes[0]["path"])
        status, payload, _ = self._call(app, "/.well-known/oauth-authorization-server")
        assert status is not None
        metadata = json.loads(payload)
        self.assertTrue(metadata["token_endpoint"].endswith("/token"))
        self.assertTrue(metadata["authorization_endpoint"].endswith("/authorize"))


class SdkOnDeclarationTests(unittest.TestCase):
    """SDK_AUTH=on with PUBLIC_URL records the SDK-stack declaration."""

    @classmethod
    def setUpClass(cls) -> None:
        cls._tmp = tempfile.TemporaryDirectory(prefix="auth-stack-mode-on-")
        names = (
            server.SDK_AUTH_ENV,
            PUBLIC_URL_ENV,
            server.AUTH_SECRET_ENV,
            server.AUTH_DB_ENV,
            server.GITCODE_VERIFY_ENV,
            server.LOG_ENV,
        )
        cls._saved = {name: os.environ.get(name) for name in names}
        os.environ[server.SDK_AUTH_ENV] = "on"
        os.environ[PUBLIC_URL_ENV] = PUBLIC_URL
        os.environ[server.AUTH_SECRET_ENV] = "auth-stack-mode-on-secret"
        os.environ[server.AUTH_DB_ENV] = str(Path(cls._tmp.name) / "auth.db")
        os.environ[server.GITCODE_VERIFY_ENV] = "off"
        os.environ[server.LOG_ENV] = "off"
        importlib.reload(server)

    @classmethod
    def tearDownClass(cls) -> None:
        for name, value in cls._saved.items():
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value
        importlib.reload(server)
        assert server._SDK_AUTH_SETTINGS is None
        cls._tmp.cleanup()

    def test_on_wiring_declares_sdk_mode(self) -> None:
        mode = server._AUTH_STACK_MODE
        self.assertIsInstance(mode, server.AuthStackMode)
        self.assertTrue(mode.sdk_rs_active)
        self.assertTrue(mode.sdk_as_active)
        self.assertTrue(mode.sdk_feature_endpoints)
        self.assertIs(mode.sdk_auth_settings, server._SDK_AUTH_SETTINGS)
        # The delegated admission reads the SDK bearer middleware's
        # verifier of record off the declaration (never off the server
        # object): same object the wiring installed, or None when the
        # module is wired off.
        self.assertIs(mode.sdk_bearer_verifier, server._SDK_TOKEN_VERIFIER)
        self.assertIsNotNone(mode.sdk_bearer_verifier)
        self.assertEqual(RESOURCE_URL, str(mode.sdk_auth_settings.resource_server_url))
        self.assertEqual(PUBLIC_URL, str(mode.sdk_auth_settings.issuer_url))


class FailClosedDeclarationTests(unittest.TestCase):
    """SDK_AUTH=on without PUBLIC_URL fails closed to handwritten."""

    @classmethod
    def setUpClass(cls) -> None:
        cls._tmp = tempfile.TemporaryDirectory(prefix="auth-stack-mode-fc-")
        names = (
            server.SDK_AUTH_ENV,
            PUBLIC_URL_ENV,
            server.AUTH_DB_ENV,
            server.AUTH_SECRET_ENV,
        )
        cls._saved = {name: os.environ.get(name) for name in names}
        os.environ[server.SDK_AUTH_ENV] = "on"
        os.environ.pop(PUBLIC_URL_ENV, None)
        os.environ[server.AUTH_DB_ENV] = str(Path(cls._tmp.name) / "auth.db")
        os.environ[server.AUTH_SECRET_ENV] = "auth-stack-mode-fc-secret"
        # Reload emits the documented "staying on the handwritten auth
        # chain" stderr line; the import-time gate must NOT raise.
        importlib.reload(server)

    @classmethod
    def tearDownClass(cls) -> None:
        for name, value in cls._saved.items():
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value
        importlib.reload(server)
        cls._tmp.cleanup()

    def test_on_without_public_url_declares_handwritten_mode(self) -> None:
        mode = server._AUTH_STACK_MODE
        self.assertIsInstance(mode, server.AuthStackMode)
        self.assertFalse(mode.sdk_rs_active)
        self.assertFalse(mode.sdk_as_active)
        self.assertFalse(mode.sdk_feature_endpoints)
        self.assertIsNone(mode.sdk_auth_settings)
        self.assertIsNone(mode.sdk_bearer_verifier)


if __name__ == "__main__":
    unittest.main()
