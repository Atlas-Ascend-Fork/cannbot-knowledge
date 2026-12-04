# ----------------------------------------------------------------------------------------------------------
# Copyright (c) 2026 Huawei Technologies Co., Ltd.
# This program is free software: you can redistribute it and/or modify it under the terms and conditions of
# CANN Open Software License Agreement Version 2.0 (the "License").
# Please refer to the License for details. You may not use this file except in compliance with the License.
# THIS SOFTWARE IS PROVIDED ON AN "AS IS" BASIS, WITHOUT WARRANTIES OF ANY KIND, EITHER EXPRESS OR IMPLIED,
# INCLUDING BUT NOT LIMITED TO NON-INFRINGEMENT OF MERCHANTABILITY, OR FITNESS FOR A PARTICULAR PURPOSE.
# See LICENSE in the root of the software repository for the full text of the License.
# ----------------------------------------------------------------------------------------------------------

"""Regression locks for the authorize-path hardening (C1/C2/C3).

One method per finding: the decision is what must not regress, so all of a
finding's shapes (rejected and accepted) live in that method as subtests.
"""
import base64
import hashlib
import importlib
import os
import secrets
import tempfile
import unittest
import urllib.parse
from pathlib import Path

import server
import state_store

PUBLIC_URL = "http://127.0.0.1:9998"
REDIRECT_URI = "http://localhost:55685/callback"
CODE_MARKER = "name='code' value='"


def _pkce() -> tuple[str, str]:
    verifier = secrets.token_urlsafe(48)
    challenge = (
        base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest())
        .rstrip(b"=")
        .decode()
    )
    return verifier, challenge


class _EnvCase(unittest.TestCase):
    """Reloads `server` under a controlled environment.

    The authorize helpers resolve env at request time, but the SDK auth
    stack is assembled at import time, so each app build reloads the module.
    """

    _ENV_KEYS = (
        "CANNBOT_MCP_PUBLIC_URL",
        server.AUTH_SECRET_ENV,
        server.AUTH_DB_ENV,
        server.GITCODE_VERIFY_ENV,
        server.LOG_ENV,
        server.OAUTH_CLIENT_ID_ENV,
        server.OAUTH_CLIENT_SECRET_ENV,
        server.MANUAL_IDENTITY_ENV,
        server.REDIRECT_ALLOWLIST_ENV,
    )

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="authorize-hardening-")
        self._saved = {k: os.environ.get(k) for k in self._ENV_KEYS}
        os.environ["CANNBOT_MCP_PUBLIC_URL"] = PUBLIC_URL
        os.environ[server.AUTH_SECRET_ENV] = "hardening-secret"
        os.environ[server.AUTH_DB_ENV] = str(Path(self._tmp.name) / "auth.db")
        os.environ[server.GITCODE_VERIFY_ENV] = "off"
        os.environ[server.LOG_ENV] = "off"
        for key in (
            server.OAUTH_CLIENT_ID_ENV,
            server.OAUTH_CLIENT_SECRET_ENV,
            server.MANUAL_IDENTITY_ENV,
            server.REDIRECT_ALLOWLIST_ENV,
        ):
            os.environ.pop(key, None)

    def tearDown(self) -> None:
        for key, value in self._saved.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        importlib.reload(server)
        self._tmp.cleanup()

    def _app(self):
        importlib.reload(server)
        return server.build_http_app(
            server.mcp_server,
            server.TokenList.parse("cbk_ready:ready"),
            server.SlidingWindowRateLimiter(state_store.open_state_store()),
            server.IpCooldown(state_store.open_state_store()),
            0,
            "127.0.0.1",
        )

    def _get_authorize(self, client, redirect_uri: str, challenge: str):
        return client.get(
            "/authorize",
            params={
                "response_type": "code",
                "client_id": "cannbot-knowledge-public",
                "redirect_uri": redirect_uri,
                "code_challenge": challenge,
                "code_challenge_method": "S256",
                "state": "s",
            },
        )

    @staticmethod
    def _extract_code(html: str) -> str | None:
        if CODE_MARKER not in html:
            return None
        idx = html.index(CODE_MARKER) + len(CODE_MARKER)
        return html[idx : html.index("'", idx)]


class ProgrammaticAuthorizeTests(_EnvCase):
    """C1: the consent-less POST /authorize mints nothing redeemable."""

    def test_post_authorize_mints_nothing(self) -> None:
        from starlette.testclient import TestClient

        _verifier, challenge = _pkce()
        with TestClient(self._app(), base_url=PUBLIC_URL) as client:
            registration = client.post(
                "/register",
                json={
                    "client_name": "attacker",
                    "redirect_uris": ["https://evil.example/cb"],
                    "grant_types": ["authorization_code", "refresh_token"],
                    "response_types": ["code"],
                    "token_endpoint_auth_method": "none",
                },
            )
            self.assertEqual(201, registration.status_code)

            response = client.post(
                "/authorize",
                data={
                    "response_type": "code",
                    "client_id": registration.json()["client_id"],
                    "redirect_uri": "https://evil.example/cb",
                    "code_challenge": challenge,
                    "code_challenge_method": "S256",
                    "state": "x",
                },
                follow_redirects=False,
            )
            # Pre-hardening this 302'd to the attacker's own host with a
            # redeemable code; now the same bounce carries only an error.
            self.assertEqual(302, response.status_code)
            query = urllib.parse.parse_qs(
                urllib.parse.urlsplit(response.headers["location"]).query
            )
            self.assertNotIn("code", query)
            self.assertEqual(["access_denied"], query.get("error"))


class RedirectPolicyTests(_EnvCase):
    """C2: codes only go to registered loopback targets or allowlisted hosts.

    The manual-identity bootstrap is opted in so the consent page gets past
    the identity-source gate and the redirect policy itself decides;
    otherwise every case would pass vacuously.
    """

    def test_codes_only_go_to_trusted_targets(self) -> None:
        from starlette.testclient import TestClient

        os.environ[server.MANUAL_IDENTITY_ENV] = "on"
        os.environ[server.REDIRECT_ALLOWLIST_ENV] = "https://client.example/app"
        _verifier, challenge = _pkce()
        with TestClient(self._app(), base_url=PUBLIC_URL) as client:
            for target in (
                "https://evil.example/cb",
                "https://cannbot.example@evil.example/cb",  # userinfo smuggling
                "javascript:alert(1)",
                "file:///etc/passwd",
                "https://client.example/other",  # sibling path of the allowlist entry
            ):
                with self.subTest(rejected=target):
                    page = self._get_authorize(client, target, challenge)
                    self.assertIsNone(self._extract_code(page.text))
            for target in (REDIRECT_URI, "https://client.example/app/cb"):
                with self.subTest(accepted=target):
                    page = self._get_authorize(client, target, challenge)
                    self.assertIsNotNone(self._extract_code(page.text))


class ManualIdentityTests(_EnvCase):
    """C3: typed usernames need an explicit opt-in and lose to GitCode."""

    def test_typed_username_needs_opt_in_and_loses_to_gitcode(self) -> None:
        from starlette.testclient import TestClient

        _verifier, challenge = _pkce()

        # No identity source at all: not even a code is generated.
        with TestClient(self._app(), base_url=PUBLIC_URL) as client:
            page = self._get_authorize(client, REDIRECT_URI, challenge)
            self.assertIsNone(self._extract_code(page.text))
            self.assertIn("身份源", page.text)

        # GitCode configured: the opt-in is ignored, the typed name never
        # becomes the principal (the user is sent to the login flow).
        os.environ[server.OAUTH_CLIENT_ID_ENV] = "cid_test"
        os.environ[server.OAUTH_CLIENT_SECRET_ENV] = "sec_test"
        os.environ[server.MANUAL_IDENTITY_ENV] = "on"
        with TestClient(self._app(), base_url=PUBLIC_URL) as client:
            code = self._extract_code(
                self._get_authorize(client, REDIRECT_URI, challenge).text
            )
            self.assertIsNotNone(code)
            confirm = client.post(
                "/oauth/authorize/confirm",
                data={"code": code, "username": "impersonated-admin", "action": "allow"},
                follow_redirects=False,
            )
            self.assertEqual(200, confirm.status_code)
            self.assertIn("登录会话", confirm.text)

        # Explicit opt-in without GitCode: the documented bootstrap shape.
        os.environ.pop(server.OAUTH_CLIENT_ID_ENV, None)
        os.environ.pop(server.OAUTH_CLIENT_SECRET_ENV, None)
        with TestClient(self._app(), base_url=PUBLIC_URL) as client:
            code = self._extract_code(
                self._get_authorize(client, REDIRECT_URI, challenge).text
            )
            self.assertIsNotNone(code)
            confirm = client.post(
                "/oauth/authorize/confirm",
                data={"code": code, "username": "opted-in", "action": "allow"},
                follow_redirects=False,
            )
            self.assertEqual(302, confirm.status_code)
            self.assertTrue(confirm.headers["location"].startswith(REDIRECT_URI))


if __name__ == "__main__":
    unittest.main()
