# ----------------------------------------------------------------------------------------------------------
# Copyright (c) 2026 Huawei Technologies Co., Ltd.
# This program is free software, you can redistribute it and/or modify it under the terms and conditions of
# CANN Open Software License Agreement Version 2.0 (the License).
# Please refer to the License for details. You may not use this file except in compliance with the License.
# THIS SOFTWARE IS PROVIDED ON AN "AS IS" BASIS, WITHOUT WARRANTIES OF ANY KIND, EITHER EXPRESS OR IMPLIED,
# INCLUDING BUT NOT LIMITED TO NON-INFRINGEMENT, MERCHANTABILITY, OR FITNESS FOR A PARTICULAR PURPOSE.
# See LICENSE in the root of the software repository for the full text of the License.
# ----------------------------------------------------------------------------------------------------------

"""SDK-mode /mcp admission through the AuthGate (ticket A4).

CANNBOT_MCP_SDK_AUTH=on with the real (reloaded) SDK-wired MCPServer:
the SDK bearer middleware keeps owning the credential verdicts and the
401 shape, but admission now flows through the same AuthGate as the
handwritten chain. The three phase-1 gaps documented in
TROUBLESHOOTING.md are closed here: the IP cooldown trips on repeated
SDK 401s (1 minute / 10 failures -> 5 minute ban), the rate limit bills
per principal, and the call log carries the verified principal.

Failure responses stay byte-identical to the pre-A4 SDK mode (the
middleware renders them); only the gate's own guards add 429s that did
not exist before — exactly the protections the ticket wires in.
"""
import importlib
import json
import os
import tempfile
import unittest
from pathlib import Path
from typing import Any

import api_keys
import server
import state_store
from starlette.testclient import TestClient

PUBLIC_URL_ENV = "CANNBOT_MCP_PUBLIC_URL"
PUBLIC_URL = "http://127.0.0.1:9988"
RESOURCE_URL = PUBLIC_URL + "/mcp"
INITIALIZE_BODY = {
    "jsonrpc": "2.0",
    "id": 1,
    "method": "initialize",
    "params": {
        "protocolVersion": "2025-06-18",
        "capabilities": {},
        "clientInfo": {"name": "sdk-gate-test", "version": "0"},
    },
}
TOOLS_CALL_BODY = {
    "jsonrpc": "2.0",
    "id": 2,
    "method": "tools/call",
    "params": {"name": "discover", "arguments": {}},
}


class SdkAuthGateWiringTests(unittest.TestCase):
    """Acceptance locks for the SDK-mode protections, all under
    CANNBOT_MCP_SDK_AUTH=on with the real SDK stack."""

    @classmethod
    def setUpClass(cls) -> None:
        cls._tmp = tempfile.TemporaryDirectory(prefix="sdk-gate-wiring-")
        cls._saved = {
            name: os.environ.get(name)
            for name in (
                server.SDK_AUTH_ENV,
                PUBLIC_URL_ENV,
                server.AUTH_SECRET_ENV,
                server.AUTH_DB_ENV,
                server.GITCODE_VERIFY_ENV,
                server.LOG_ENV,
            )
        }
        os.environ[server.SDK_AUTH_ENV] = "on"
        os.environ[PUBLIC_URL_ENV] = PUBLIC_URL
        os.environ[server.AUTH_SECRET_ENV] = "sdk-gate-wiring-secret"
        os.environ[server.AUTH_DB_ENV] = str(Path(cls._tmp.name) / "auth.db")
        # No outbound track in these tests: the wiring hands the adapter
        # gitcode_verifier=None.
        os.environ[server.GITCODE_VERIFY_ENV] = "off"
        os.environ[server.LOG_ENV] = "off"
        importlib.reload(server)
        cls.authority = server._SDK_TOKEN_AUTHORITY
        assert cls.authority is not None
        # Call log on for the principal-attribution lock: the module
        # singleton the gate logs through, configured outside the repo.
        cls.logs_dir = Path(cls._tmp.name) / "logs"
        server._LOGGER.configure(
            cls.logs_dir, True, Path(cls._tmp.name) / "repo"
        )

    @classmethod
    def tearDownClass(cls) -> None:
        for name, value in cls._saved.items():
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value
        # Restore the default (SDK-off) module wiring for the suites
        # that run after this one.
        importlib.reload(server)
        assert server._SDK_AUTH_SETTINGS is None
        assert server._LOGGER.enabled is False
        cls._tmp.cleanup()

    def setUp(self) -> None:
        # Per-test cooldown/limiter state: point AUTH_DB at a fresh
        # subdir before the app (and its StateStores) is built, so one
        # test's failures never bleed into another's windows.
        self._state_dir = Path(tempfile.mkdtemp(dir=self._tmp.name))
        os.environ[server.AUTH_DB_ENV] = str(self._state_dir / "auth.db")
        # Per-test call log too: several tests assert exact event/call
        # row counts, and rows accumulate across tests when the log
        # directory is shared.
        self.logs_dir = self._state_dir / "logs"
        server._LOGGER.configure(
            self.logs_dir, True, Path(self._tmp.name) / "repo"
        )
        # One app (and therefore one StreamableHTTPSessionManager) per
        # test: the SDK session manager cannot be reused after its run()
        # context exits, and each TestClient context enters that lifespan.
        self.app = server.build_http_app(
            server.mcp_server,
            server.TokenList.parse("cbk_ready:ready"),
            server.SlidingWindowRateLimiter(state_store.open_state_store()),
            server.IpCooldown(state_store.open_state_store()),
            0,
            "127.0.0.1",
        )

    def tearDown(self) -> None:
        os.environ[server.AUTH_DB_ENV] = str(Path(self._tmp.name) / "auth.db")

    def _client(self) -> TestClient:
        # Host with an explicit port: the SDK's DNS-rebinding protection
        # for host 127.0.0.1 allows "127.0.0.1:*" only.
        return TestClient(self.app, base_url=PUBLIC_URL)

    def _initialize(self, client: TestClient, token: str | None):
        headers = {
            "Accept": "application/json, text/event-stream",
            "Content-Type": "application/json",
        }
        if token is not None:
            headers["Authorization"] = f"Bearer {token}"
        return client.post("/mcp", json=INITIALIZE_BODY, headers=headers)

    def _signed(self, subject: str) -> str:
        token, _ttl = self.authority.sign(subject, "access", audience=RESOURCE_URL)
        return token

    def _log_rows(self) -> list[dict]:
        rows: list[dict] = []
        for path in sorted(self.logs_dir.glob("*.jsonl")):
            for line in path.read_text(encoding="utf-8").splitlines():
                if line.strip():
                    rows.append(json.loads(line))
        return rows

    def test_call_log_carries_sdk_principal_attribution(self) -> None:
        # Gap 3: the RequestMeta principal is the SDK-verified subject,
        # so the call row (tools/call) attributes the caller in SDK mode
        # exactly like the handwritten chain does. The runner is not
        # initialized here, so the tool errors — the row is still
        # written, which is all the attribution lock needs.
        token = self._signed("device-user")
        with self._client() as client:
            response = self._initialize(client, token)
            self.assertEqual(200, response.status_code)
            headers = {
                "Accept": "application/json, text/event-stream",
                "Content-Type": "application/json",
                "Authorization": f"Bearer {token}",
            }
            call = client.post("/mcp", json=TOOLS_CALL_BODY, headers=headers)
            self.assertEqual(200, call.status_code)
        rows = [
            row
            for row in self._log_rows()
            if row.get("tool") == "discover" and row.get("schema")
        ]
        self.assertEqual(1, len(rows))
        self.assertEqual("device-user", rows[0]["principal"])
        self.assertEqual(2, rows[0]["jsonrpc_id"])

    def test_sdk_401s_count_into_ip_cooldown(self) -> None:
        # Gap 1: ten SDK-rendered 401s within the window ban the source
        # IP for the cooldown period. The 401s themselves stay the
        # middleware's (its JSON error body — the failure shape is
        # unchanged from before this ticket); the 11th request is
        # refused by the gate with the same 429 the handwritten chain
        # renders, even though its token is valid.
        with self._client() as client:
            for index in range(10):
                response = self._initialize(client, "definitely-wrong")
                self.assertEqual(401, response.status_code)
                if index == 0:
                    self.assertEqual(
                        "invalid_token", response.json()["error"]
                    )
            banned = self._initialize(client, self._signed("late-user"))
            self.assertEqual(429, banned.status_code)
            self.assertEqual(-32600, banned.json()["error"]["code"])
            self.assertIn(
                "too many failed authentication attempts",
                banned.json()["error"]["message"],
            )
            retry_after = banned.headers.get("retry-after")
            self.assertIsNotNone(retry_after)
            self.assertGreaterEqual(int(retry_after), 1)
        # The gate logs the failures it counted (one row per SDK 401).
        events = [
            row
            for row in self._log_rows()
            if row.get("event") == "auth_failed"
            and row.get("reason") == "no_match"
        ]
        self.assertEqual(10, len(events))

    def test_rate_limit_bills_per_principal(self) -> None:
        # Gap 2: the limit window follows the verified principal, so a
        # second token for the SAME subject shares the budget while a
        # different subject gets its own.
        app = server.build_http_app(
            server.mcp_server,
            server.TokenList.parse("cbk_ready:ready"),
            server.SlidingWindowRateLimiter(state_store.open_state_store()),
            server.IpCooldown(state_store.open_state_store()),
            1,
            "127.0.0.1",
        )
        with TestClient(app, base_url=PUBLIC_URL) as client:
            first = self._initialize(client, self._signed("rate-user"))
            self.assertEqual(200, first.status_code)
            same_principal = self._initialize(
                client, self._signed("rate-user")
            )
            self.assertEqual(429, same_principal.status_code)
            self.assertEqual(-32600, same_principal.json()["error"]["code"])
            self.assertIn(
                "rate limit exceeded",
                same_principal.json()["error"]["message"],
            )
            self.assertIsNotNone(same_principal.headers.get("retry-after"))
            other_principal = self._initialize(
                client, self._signed("other-user")
            )
            self.assertEqual(200, other_principal.status_code)

    def test_valid_resource_jwt_still_admitted_after_gate(self) -> None:
        # Equivalence guard: the delegated admission must not reject a
        # token the SDK stack accepts (the pre-verification is the very
        # verifier the middleware consults).
        with self._client() as client:
            response = self._initialize(client, self._signed("plain-user"))
        self.assertEqual(200, response.status_code)
        self.assertIn("cannbot-knowledge", response.text)

    def _api_key(self, owner: str = "demo-user", label: str = "my-ci") -> str:
        # The app's gate opens <state dir>/apikeys.db (derived from the
        # AUTH_DB env setUp points at the per-test state dir); create the
        # key through a second connection to that same file.
        store = api_keys.ApiKeyStore(self._state_dir / "apikeys.db")
        try:
            created = store.create(owner, label)
            self.assertIsNotNone(created)
            return created[0]
        finally:
            store.close()

    def _call(self, client: TestClient, token: str) -> Any:
        headers = {
            "Accept": "application/json, text/event-stream",
            "Content-Type": "application/json",
            "Authorization": f"Bearer {token}",
        }
        return client.post("/mcp", json=TOOLS_CALL_BODY, headers=headers)

    def test_api_key_request_succeeds_with_owner_label_principal(self) -> None:
        # Ticket A5 gap A: a valid self-service key used to die in the
        # SDK verifier (401) AND burned the IP failure budget. Now the
        # gate verifies it locally, the request rides the SDK transport
        # past the bearer middleware, and the call log attributes
        # "owner/label" exactly like the handwritten chain.
        full_key = self._api_key()
        with self._client() as client:
            response = self._initialize(client, full_key)
            self.assertEqual(200, response.status_code)
            call = self._call(client, full_key)
            self.assertEqual(200, call.status_code)
        rows = [
            row
            for row in self._log_rows()
            if row.get("tool") == "discover" and row.get("schema")
        ]
        self.assertEqual(1, len(rows))
        self.assertEqual("demo-user/my-ci", rows[0]["principal"])

    def test_wrong_api_key_401s_count_into_ip_cooldown(self) -> None:
        # Wrong keys keep the handwritten semantics end to end: the SDK
        # middleware renders the 401s (its error shape), the gate counts
        # them, and the 11th request from a valid key is refused with
        # the gate's 429 while the IP is banned.
        full_key = self._api_key()
        with self._client() as client:
            for index in range(10):
                response = self._initialize(client, "cbk_live_definitelywrong")
                self.assertEqual(401, response.status_code)
                if index == 0:
                    self.assertEqual("invalid_token", response.json()["error"])
            banned = self._initialize(client, full_key)
            self.assertEqual(429, banned.status_code)
            self.assertEqual(-32600, banned.json()["error"]["code"])
            self.assertIn(
                "too many failed authentication attempts",
                banned.json()["error"]["message"],
            )
        events = [
            row
            for row in self._log_rows()
            if row.get("event") == "auth_failed"
            and row.get("reason") == "no_match"
        ]
        self.assertEqual(10, len(events))

    def test_auth_server_off_closes_api_key_track(self) -> None:
        # Track-closure semantics survive the split: the API key leg can
        # only be entered through AS-issued JWTs, so AUTH_SERVER=off
        # closes it in SDK mode too — the key fails locally (counted as
        # no_match) and the middleware renders the 401 for what it
        # cannot judge.
        full_key = self._api_key()
        saved = os.environ.get(server.AUTH_SERVER_ENV)
        try:
            os.environ[server.AUTH_SERVER_ENV] = "off"
            with self._client() as client:
                response = self._initialize(client, full_key)
                self.assertEqual(401, response.status_code)
                self.assertEqual("invalid_token", response.json()["error"])
        finally:
            if saved is None:
                os.environ.pop(server.AUTH_SERVER_ENV, None)
            else:
                os.environ[server.AUTH_SERVER_ENV] = saved
        events = [
            row
            for row in self._log_rows()
            if row.get("event") == "auth_failed"
            and row.get("reason") == "no_match"
        ]
        self.assertEqual(1, len(events))

    def test_static_token_request_succeeds_with_label_principal(self) -> None:
        # The bootstrap static track works in SDK mode: the gate matches
        # the TokenList entry, the request rides the transport, the call
        # log carries the token's label.
        with self._client() as client:
            response = self._initialize(client, "cbk_ready")
            self.assertEqual(200, response.status_code)
            call = self._call(client, "cbk_ready")
            self.assertEqual(200, call.status_code)
        rows = [
            row
            for row in self._log_rows()
            if row.get("tool") == "discover" and row.get("schema")
        ]
        self.assertEqual(1, len(rows))
        self.assertEqual("ready", rows[0]["principal"])

    def test_anonymous_static_token_stays_anonymous(self) -> None:
        # Bare static tokens keep the handwritten anonymous semantics:
        # a null principal in the call log, not a fabricated identity.
        app = server.build_http_app(
            server.mcp_server,
            server.TokenList.parse("cbk_bare"),
            server.SlidingWindowRateLimiter(state_store.open_state_store()),
            server.IpCooldown(state_store.open_state_store()),
            0,
            "127.0.0.1",
        )
        with TestClient(app, base_url=PUBLIC_URL) as client:
            response = self._initialize(client, "cbk_bare")
            self.assertEqual(200, response.status_code)
            call = self._call(client, "cbk_bare")
            self.assertEqual(200, call.status_code)
        rows = [
            row
            for row in self._log_rows()
            if row.get("tool") == "discover" and row.get("schema")
        ]
        self.assertEqual(1, len(rows))
        self.assertIsNone(rows[0]["principal"])

    def test_split_credentials_never_reach_the_sdk_verifier(self) -> None:
        # The gate and the middleware share one verifier of record; a
        # spy on it proves gate-verified local credentials are never
        # handed to it (no SDK verification, no GitCode leg behind it).
        verifier = server._SDK_TOKEN_VERIFIER
        self.assertIsNotNone(verifier)
        seen: list[str] = []
        original = verifier.verify_token

        async def spy(token: str):
            seen.append(token)
            return await original(token)

        verifier.verify_token = spy
        try:
            full_key = self._api_key()
            with self._client() as client:
                self.assertEqual(200, self._initialize(client, full_key).status_code)
                self.assertEqual(
                    200, self._initialize(client, "cbk_ready").status_code
                )
        finally:
            del verifier.verify_token
        self.assertEqual([], seen)


if __name__ == "__main__":
    unittest.main()
