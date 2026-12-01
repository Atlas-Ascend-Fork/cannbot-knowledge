# ----------------------------------------------------------------------------------------------------------
# Copyright (c) 2026 Huawei Technologies Co., Ltd.
# This program is free software, you can redistribute it and/or modify it under the terms and conditions of
# CANN Open Software License Agreement Version 2.0 (the "License").
# Please refer to the License for details. You may not use this file except in compliance with the License.
# THIS SOFTWARE IS PROVIDED ON AN "AS IS" BASIS, WITHOUT WARRANTIES OF ANY KIND, EITHER EXPRESS OR IMPLIED,
# INCLUDING BUT NOT LIMITED TO NON-INFRINGEMENT, MERCHANTABILITY, OR FITNESS FOR A PARTICULAR PURPOSE.
# See LICENSE in the root of the software repository for the full text of the License.
# ----------------------------------------------------------------------------------------------------------

"""_logged_call principal fallback (ticket A5): when RequestMeta carries
no principal the call row falls back to the SDK auth context's access
token subject — the identity the SDK bearer middleware verified — and
never fabricates one when no context exists (off-mode wiring, non-/mcp
paths). RequestMeta keeps precedence: an explicit principal is never
overwritten by the fallback.
"""
import asyncio
import json
import os
import tempfile
import unittest
from pathlib import Path

import server
from mcp.server.auth.middleware.auth_context import auth_context_var
from mcp.server.auth.middleware.bearer_auth import AuthenticatedUser
from mcp.server.auth.provider import AccessToken


class LoggedCallPrincipalFallbackTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self._logs_dir = Path(self._tmp.name) / "logs"
        self._saved_logger = (
            server._LOGGER.enabled,
            server._LOGGER.directory,
        )
        server._LOGGER.configure(
            self._logs_dir, True, Path(self._tmp.name) / "repo"
        )

    def tearDown(self) -> None:
        # Restore the pre-test logger state; when the saved directory is
        # None (logger off) any directory works because enabled is False.
        enabled, directory = self._saved_logger
        server._LOGGER.configure(
            directory if directory is not None else Path(self._tmp.name),
            enabled,
            Path(self._tmp.name),
        )
        self._tmp.cleanup()

    def _logged_call(self, action) -> None:
        asyncio.run(server._logged_call("discover", {}, action))

    def _call_rows(self) -> list[dict]:
        rows: list[dict] = []
        for path in sorted(self._logs_dir.glob("*.jsonl")):
            for line in path.read_text(encoding="utf-8").splitlines():
                if line.strip():
                    row = json.loads(line)
                    if row.get("schema"):
                        rows.append(row)
        return rows

    @staticmethod
    def _authenticated_action(subject: str):
        # The action runs inside the request's task context, exactly
        # where AuthContextMiddleware would have set the SDK auth
        # context before a tool call — so the contextvar set here does
        # not leak past the call.
        async def action() -> dict:
            auth_context_var.set(
                AuthenticatedUser(
                    AccessToken(
                        token="jwt",
                        client_id=subject,
                        scopes=["mcp"],
                        subject=subject,
                    )
                )
            )
            return {"count": 1}

        return action

    def test_sdk_context_subject_fills_missing_principal(self) -> None:
        # (a) A call whose RequestMeta has no principal (a path where
        # the gate did not write one) still attributes: the row carries
        # the SDK-verified access token's subject.
        self._logged_call(self._authenticated_action("device-user"))
        rows = self._call_rows()
        self.assertEqual(1, len(rows))
        self.assertEqual("device-user", rows[0]["principal"])

    def test_request_meta_principal_wins_over_context(self) -> None:
        # (b) An explicit RequestMeta principal is never overwritten by
        # the context fallback.
        token = server.request_meta.set(
            server.RequestMeta(transport="http", principal="alice", jsonrpc_id=1)
        )
        try:
            self._logged_call(self._authenticated_action("device-user"))
        finally:
            server.request_meta.reset(token)
        rows = self._call_rows()
        self.assertEqual(1, len(rows))
        self.assertEqual("alice", rows[0]["principal"])

    def test_no_context_logs_null_principal_without_raising(self) -> None:
        # (c) No SDK auth context (off-mode wiring, non-/mcp paths): the
        # fallback consults nothing, raises nothing, and the row keeps
        # a null principal.
        async def action() -> dict:
            return {"count": 1}

        self._logged_call(action)
        rows = self._call_rows()
        self.assertEqual(1, len(rows))
        self.assertIsNone(rows[0]["principal"])

    def test_off_mode_wiring_keeps_fallback_dormant(self) -> None:
        # (d) Off-mode regression: the guarded import resolves (the SDK
        # package is installed), the wiring carries no SDK auth stack,
        # and the fallback consults the context only to find None —
        # off-mode log rows are byte-identical to before this ticket.
        self.assertIsNone(server._SDK_AUTH_SETTINGS)
        self.assertIsNotNone(server._sdk_get_access_token)
        self.assertIsNone(server._sdk_get_access_token())
        async def action() -> dict:
            return {"count": 1}

        self._logged_call(action)
        rows = self._call_rows()
        self.assertEqual(1, len(rows))
        self.assertIsNone(rows[0]["principal"])


if __name__ == "__main__":
    unittest.main()
