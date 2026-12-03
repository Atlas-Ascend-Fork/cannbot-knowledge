# ----------------------------------------------------------------------------------------------------------
# Copyright (c) 2026 Huawei Technologies Co., Ltd.
# This program is free software, you can redistribute it and/or modify it under the terms and conditions of
# CANN Open Software License Agreement Version 2.0 (the "License").
# Please refer to the License for details. You may not use this file except in compliance with the License.
# THIS SOFTWARE IS PROVIDED ON AN "AS IS" BASIS, WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, EITHER EXPRESS OR
# IMPLIED, INCLUDING BUT NOT LIMITED TO NON-INFRINGEMENT, MERCHANTABILITY, OR FITNESS FOR A PARTICULAR PURPOSE.
# See the License for the specific language governing permissions and limitations under the License.
# ----------------------------------------------------------------------------------------------------------

"""AuthGate interface tests: four credential tracks, IP cooldown, per-principal
rate limiting and the local-credential never-leaves discipline, asserted
through the narrow authenticate(headers, client_ip) surface only."""
import asyncio
import os
import tempfile
import unittest
from pathlib import Path

import api_keys
import auth_gate
import server
import state_store


class _RecordingVerifier:
    """GitCode-track stand-in recording every token it is asked to verify."""

    def __init__(self, subject: str = "gitcode-user") -> None:
        self.seen: list[str] = []
        self._subject = subject

    async def verify_token(self, token: str):
        from mcp.server.auth.provider import AccessToken

        self.seen.append(token)
        return AccessToken(
            token=token,
            client_id=self._subject,
            scopes=["mcp"],
            subject=self._subject,
        )


class _RecordingLogger:
    def __init__(self) -> None:
        self.events: list[dict] = []

    def log_event(self, **fields) -> None:
        self.events.append(fields)


class AuthGateTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        env_keys = (
            server.AUTH_DB_ENV,
            server.AUTH_SECRET_ENV,
            server.AUTH_SERVER_ENV,
            server.GITCODE_VERIFY_ENV,
            auth_gate.RATE_KEY_ENV,
            auth_gate.IP_COOLDOWN_ENV,
        )
        self._saved = {k: os.environ.get(k) for k in env_keys}
        os.environ[server.AUTH_DB_ENV] = str(Path(self._tmp.name) / "auth.db")
        os.environ[server.AUTH_SECRET_ENV] = "test-secret"
        for key in (
            server.AUTH_SERVER_ENV,
            server.GITCODE_VERIFY_ENV,
            auth_gate.IP_COOLDOWN_ENV,
        ):
            os.environ.pop(key, None)
        os.environ.pop(auth_gate.RATE_KEY_ENV, None)
        self.authority = server.SelfIssuedTokenAuthority()

    def tearDown(self) -> None:
        for key, value in self._saved.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        self._tmp.cleanup()

    def _gate(self, **overrides) -> auth_gate.AuthGate:
        store = state_store.open_state_store()
        defaults: dict = dict(
            tokens=auth_gate.TokenList.parse("cbk_static:alice"),
            limiter=auth_gate.SlidingWindowRateLimiter(store),
            cooldown=auth_gate.IpCooldown(store),
            rate_limit=0,
        )
        defaults.update(overrides)
        return auth_gate.AuthGate(**defaults)


class _StubSdkVerifier:
    """Stand-in for the SDK bearer middleware's verifier of record.

    Maps presented tokens to subjects; unmapped tokens verify to None
    (the middleware's 401 verdict).
    """

    def __init__(self, subjects: dict[str, str]) -> None:
        from mcp.server.auth.provider import AccessToken

        self._access_token = AccessToken
        self.subjects = subjects
        self.seen: list[str] = []

    async def verify_token(self, token: str):
        self.seen.append(token)
        subject = self.subjects.get(token)
        if subject is None:
            return None
        return self._access_token(
            token=token, client_id=subject, scopes=["mcp"], subject=subject
        )


class DelegatedAdmissionTests(AuthGateTestCase):

    # Mechanism tests below exercise the opted-in cooldown; the
    # deployment default is OFF (see the default-off tests above).
    def setUp(self) -> None:
        super().setUp()
        os.environ[auth_gate.IP_COOLDOWN_ENV] = "on"

    """SDK-stack admission: delegated credential verdicts, same guards.

    authenticate_delegated mirrors the /mcp flow of SDK_AUTH=on: the
    token is verified by the verifier the SDK bearer middleware itself
    consults, credential failures are handed back as an anonymous
    identity (the middleware renders its own 401), and only the gate's
    own guards (IP cooldown, per-principal rate limit) reject.
    """

    def _delegate(self, gate, headers, client_ip="10.8.8.8", **kwargs):
        return asyncio.run(
            gate.authenticate_delegated(headers, client_ip, **kwargs)
        )

    def test_verified_token_returns_subject_identity(self) -> None:
        verifier = _StubSdkVerifier({"jwt-a": "alice"})
        gate = self._gate()
        outcome = self._delegate(
            gate, {"authorization": "Bearer jwt-a"}, verifier=verifier
        )
        self.assertEqual(auth_gate.AuthIdentity(principal="alice"), outcome)
        self.assertEqual(["jwt-a"], verifier.seen)

    def test_unknown_token_returns_anonymous_identity_not_rejection(self) -> None:
        # The SDK middleware owns the credential 401s; the gate hands the
        # failure back as "forward, no identity" instead of rejecting.
        verifier = _StubSdkVerifier({})
        gate = self._gate()
        outcome = self._delegate(
            gate, {"authorization": "Bearer wrong"}, verifier=verifier
        )
        self.assertEqual(auth_gate.AuthIdentity(principal=None), outcome)

    def test_credential_extraction_is_bearer_only_and_fails_closed(self) -> None:
        # One contract, three edges: no Authorization header, the
        # x-mcp-auth-token header the SDK middleware never reads, and a
        # None verifier (a malformed declaration) — all yield an
        # anonymous identity and never consult the verifier.
        verifier = _StubSdkVerifier({"cbk_static": "alice"})
        gate = self._gate()
        self.assertEqual(
            auth_gate.AuthIdentity(principal=None),
            self._delegate(gate, {}, verifier=verifier),
        )
        self.assertEqual(
            auth_gate.AuthIdentity(principal=None),
            self._delegate(
                gate, {"x-mcp-auth-token": "cbk_static"}, verifier=verifier
            ),
        )
        self.assertEqual(
            auth_gate.AuthIdentity(principal=None),
            self._delegate(
                gate, {"authorization": "Bearer anything"}, verifier=None
            ),
        )
        self.assertEqual([], verifier.seen)

    def test_delegated_failures_count_into_ip_cooldown(self) -> None:
        verifier = _StubSdkVerifier({"jwt-a": "alice"})
        gate = self._gate()
        for _ in range(10):
            self._delegate(
                gate, {"authorization": "Bearer wrong"}, verifier=verifier
            )
        # The ban precedes verification: even a token the verifier would
        # accept is refused while the IP is banned.
        outcome = self._delegate(
            gate, {"authorization": "Bearer jwt-a"}, verifier=verifier
        )
        self.assertEqual("ip_cooldown", outcome.reason)
        self.assertEqual(429, outcome.status)
        self.assertGreaterEqual(outcome.retry_after_s, 1)
        self.assertEqual(
            "too many failed authentication attempts; "
            f"retry after {outcome.retry_after_s}s",
            outcome.message,
        )
        self.assertIsNone(outcome.challenge)

    def test_delegated_success_resets_cooldown_generation(self) -> None:
        verifier = _StubSdkVerifier({"jwt-a": "alice"})
        gate = self._gate()
        for _ in range(9):
            self._delegate(
                gate, {"authorization": "Bearer wrong"}, verifier=verifier
            )
        self._delegate(
            gate, {"authorization": "Bearer jwt-a"}, verifier=verifier
        )
        outcome = self._delegate(
            gate, {"authorization": "Bearer wrong"}, verifier=verifier
        )
        self.assertEqual(auth_gate.AuthIdentity(principal=None), outcome)

    def test_delegated_rate_limit_keys_by_principal(self) -> None:
        verifier = _StubSdkVerifier({"jwt-a": "alice", "jwt-b": "alice"})
        gate = self._gate(rate_limit=1)
        first = self._delegate(
            gate, {"authorization": "Bearer jwt-a"}, verifier=verifier
        )
        self.assertEqual(auth_gate.AuthIdentity(principal="alice"), first)
        second = self._delegate(
            gate, {"authorization": "Bearer jwt-b"}, verifier=verifier
        )
        self.assertEqual("rate_limited", second.reason)
        self.assertEqual(429, second.status)
        self.assertGreaterEqual(second.retry_after_s, 1)
        self.assertEqual(
            f"rate limit exceeded; retry after {second.retry_after_s}s",
            second.message,
        )
        self.assertIsNone(second.challenge)

    def test_delegated_rate_limit_distinct_principals_independent(self) -> None:
        verifier = _StubSdkVerifier({"jwt-a": "alice", "jwt-b": "bob"})
        gate = self._gate(rate_limit=1)
        self.assertIsInstance(
            self._delegate(
                gate, {"authorization": "Bearer jwt-a"}, verifier=verifier
            ),
            auth_gate.AuthIdentity,
        )
        self.assertIsInstance(
            self._delegate(
                gate, {"authorization": "Bearer jwt-b"}, verifier=verifier
            ),
            auth_gate.AuthIdentity,
        )

    def test_delegated_rate_key_env_restores_per_token_keying(self) -> None:
        os.environ[auth_gate.RATE_KEY_ENV] = "token"
        try:
            verifier = _StubSdkVerifier({"jwt-a": "alice", "jwt-b": "alice"})
            gate = self._gate(rate_limit=1)
            self.assertIsInstance(
                self._delegate(
                    gate, {"authorization": "Bearer jwt-a"}, verifier=verifier
                ),
                auth_gate.AuthIdentity,
            )
            self.assertIsInstance(
                self._delegate(
                    gate, {"authorization": "Bearer jwt-b"}, verifier=verifier
                ),
                auth_gate.AuthIdentity,
            )
        finally:
            os.environ.pop(auth_gate.RATE_KEY_ENV, None)


class DelegatedGateLoggingTests(AuthGateTestCase):
    """auth_failed / rate_limited events on the delegated path."""

    def _gate(self, **overrides) -> auth_gate.AuthGate:
        self.logger = _RecordingLogger()
        overrides.setdefault("logger", self.logger)
        overrides.setdefault("boot_id", "boot-43")
        return super()._gate(**overrides)

    def _delegate(self, gate, headers, client_ip="10.0.0.11", **kwargs):
        return asyncio.run(
            gate.authenticate_delegated(headers, client_ip, **kwargs)
        )

    def test_ip_cooldown_default_off(self) -> None:
        # CANNBOT_MCP_IP_COOLDOWN defaults OFF: with no env set, failures
        # keep flowing (anonymous identity, no 429) even past the limit,
        # and record_failure is skipped so the store carries no ban key.
        # The default protects shared-egress gateway deployments where
        # bystanders share one source IP; the opt-in ('on') lock is the
        # next test, the mechanism itself lives in IpCooldownTests.
        gate = self._gate()
        verifier = _StubSdkVerifier({})
        for _ in range(12):
            outcome = self._delegate(
                gate, {"authorization": "Bearer wrong"}, verifier=verifier
            )
            self.assertEqual(auth_gate.AuthIdentity(principal=None), outcome)
        self.assertIsNone(
            gate._cooldown._store.get("cd:block:10.0.0.11")
        )

    def test_ip_cooldown_on_keeps_the_ban(self) -> None:
        # Explicit 'on' restores the cooldown end to end: the failure
        # budget fills and the eleventh request is an ip_cooldown
        # rejection even for a token the verifier would accept.
        os.environ[auth_gate.IP_COOLDOWN_ENV] = "on"
        try:
            gate = self._gate()
            verifier = _StubSdkVerifier({"jwt-a": "alice"})
            for _ in range(10):
                self._delegate(
                    gate, {"authorization": "Bearer wrong"}, verifier=verifier
                )
            banned = self._delegate(
                gate, {"authorization": "Bearer jwt-a"}, verifier=verifier
            )
            self.assertEqual("ip_cooldown", banned.reason)
            self.assertEqual(429, banned.status)
        finally:
            os.environ.pop(auth_gate.IP_COOLDOWN_ENV, None)


    def test_delegation_logs_failure_and_success_silently(self) -> None:
        # One logging contract: a delegated failure writes one
        # auth_failed event; a successful verification writes nothing.
        # The rate_limited / ip_cooldown event shapes are locked
        # end-to-end in test_sdk_auth_gate_wiring.
        verifier = _StubSdkVerifier({"jwt-a": "alice"})
        gate = self._gate()
        self._delegate(gate, {}, verifier=verifier)  # no token
        self._delegate(
            gate, {"authorization": "Bearer wrong"}, verifier=verifier
        )  # unknown token
        self.assertEqual(
            {
                "event": "auth_failed",
                "src_ip": "10.0.0.11",
                "reason": "no_token",
                "boot_id": "boot-43",
            },
            self.logger.events[0],
        )
        self.assertEqual("no_match", self.logger.events[1]["reason"])
        self._delegate(
            gate, {"authorization": "Bearer jwt-a"}, verifier=verifier
        )
        self.assertEqual(2, len(self.logger.events))

    def test_wrong_api_key_logs_no_match_event(self) -> None:
        # Split-path failure keeps the handwritten no_match event: the
        # cooldown audit trail answers for local-credential failures too.
        store = api_keys.ApiKeyStore(Path(self._tmp.name) / "apikeys.db")
        try:
            store.create("demo-user", "my-ci")
            gate = self._gate(api_key_store=store)
            self._delegate(
                gate,
                {"authorization": "Bearer cbk_live_definitelywrong"},
                verifier=_StubSdkVerifier({}),
            )
            self.assertEqual(
                [
                    {
                        "event": "auth_failed",
                        "src_ip": "10.0.0.11",
                        "reason": "no_match",
                        "boot_id": "boot-43",
                    }
                ],
                self.logger.events,
            )
        finally:
            store.close()


class DelegatedLocalSplitTests(AuthGateTestCase):

    # Mechanism test (wrong keys count into the budget) runs with the
    # cooldown opted in; deployment default is OFF.
    def setUp(self) -> None:
        super().setUp()
        os.environ[auth_gate.IP_COOLDOWN_ENV] = "on"

    """In-gate split on the delegated path (ticket A5): cbk_live_ API keys
    and cbk_ static tokens verify INSIDE the gate — the SDK bearer
    middleware does not recognize them — so they never reach the SDK
    verifier (and can never leave for GitCode). Passes carry the same
    principals the handwritten chain produces and are marked
    ``locally_verified``; failures keep the handwritten ``no_match``
    semantics: failure count into the IP cooldown, then forward for the
    SDK middleware to render its 401.
    """

    def _delegate(self, gate, headers, client_ip="10.8.8.8", **kwargs):
        return asyncio.run(
            gate.authenticate_delegated(headers, client_ip, **kwargs)
        )

    def _gate_with_key(self, **overrides):
        store = api_keys.ApiKeyStore(Path(self._tmp.name) / "apikeys.db")
        created = store.create("demo-user", "my-ci")
        self.assertIsNotNone(created)
        gate = self._gate(api_key_store=store, **overrides)
        return gate, store, created[0]

    def test_api_key_split_returns_owner_label_identity(self) -> None:
        gate, store, full_key = self._gate_with_key()
        try:
            verifier = _StubSdkVerifier({})
            outcome = self._delegate(
                gate, {"authorization": f"Bearer {full_key}"}, verifier=verifier
            )
            self.assertEqual(
                auth_gate.AuthIdentity(
                    principal="demo-user/my-ci", locally_verified=True
                ),
                outcome,
            )
            self.assertEqual([], verifier.seen)
        finally:
            store.close()

    def test_wrong_api_keys_count_into_ip_cooldown(self) -> None:
        # Semantics identical to the handwritten chain: ten wrong cbk_live_
        # keys in the window ban the IP for the cooldown period — and the
        # ban precedes verification, so even a valid key is refused.
        gate, store, full_key = self._gate_with_key()
        try:
            verifier = _StubSdkVerifier({})
            for _ in range(10):
                outcome = self._delegate(
                    gate,
                    {"authorization": "Bearer cbk_live_definitelywrong"},
                    verifier=verifier,
                )
                self.assertEqual(auth_gate.AuthIdentity(principal=None), outcome)
            banned = self._delegate(
                gate, {"authorization": f"Bearer {full_key}"}, verifier=verifier
            )
            self.assertEqual("ip_cooldown", banned.reason)
            self.assertEqual(429, banned.status)
            self.assertGreaterEqual(banned.retry_after_s, 1)
            self.assertEqual([], verifier.seen)
        finally:
            store.close()

    def test_valid_api_key_no_longer_burns_the_failure_budget(self) -> None:
        # The gap this ticket closes: a VALID key is a success, not a
        # failure. Nine wrong keys, one valid key (generation reset), and
        # a tenth wrong key alone does not ban the IP.
        gate, store, full_key = self._gate_with_key()
        try:
            verifier = _StubSdkVerifier({})
            for _ in range(9):
                self._delegate(
                    gate,
                    {"authorization": "Bearer cbk_live_definitelywrong"},
                    verifier=verifier,
                )
            success = self._delegate(
                gate, {"authorization": f"Bearer {full_key}"}, verifier=verifier
            )
            self.assertEqual(
                auth_gate.AuthIdentity(
                    principal="demo-user/my-ci", locally_verified=True
                ),
                success,
            )
            after = self._delegate(
                gate,
                {"authorization": "Bearer cbk_live_definitelywrong"},
                verifier=verifier,
            )
            self.assertEqual(auth_gate.AuthIdentity(principal=None), after)
        finally:
            store.close()

    def test_auth_server_off_closes_split_api_key_track(self) -> None:
        # The API key track is only reachable through AS-issued JWTs, so
        # CANNBOT_MCP_AUTH_SERVER=off must close it here too — the key
        # verifies to a forwarded failure, never to an identity.
        os.environ[server.AUTH_SERVER_ENV] = "off"
        gate, store, full_key = self._gate_with_key()
        try:
            verifier = _StubSdkVerifier({})
            outcome = self._delegate(
                gate, {"authorization": f"Bearer {full_key}"}, verifier=verifier
            )
            self.assertEqual(auth_gate.AuthIdentity(principal=None), outcome)
            self.assertEqual([], verifier.seen)
        finally:
            store.close()

    def test_static_token_split_returns_label_identity(self) -> None:
        verifier = _StubSdkVerifier({})
        gate = self._gate()
        outcome = self._delegate(
            gate, {"authorization": "Bearer cbk_static"}, verifier=verifier
        )
        self.assertEqual(
            auth_gate.AuthIdentity(principal="alice", locally_verified=True),
            outcome,
        )
        self.assertEqual([], verifier.seen)

    def test_bare_static_token_split_returns_anonymous_identity(self) -> None:
        verifier = _StubSdkVerifier({})
        gate = self._gate(tokens=auth_gate.TokenList.parse("cbk_bare"))
        outcome = self._delegate(
            gate, {"authorization": "Bearer cbk_bare"}, verifier=verifier
        )
        self.assertEqual(
            auth_gate.AuthIdentity(principal=None, locally_verified=True),
            outcome,
        )
        self.assertEqual([], verifier.seen)

    def test_configured_bare_static_token_stays_local(self) -> None:
        # Review P1 regression: TokenList.parse accepts bare (unprefixed)
        # static tokens too, and a configured secret must keep verifying
        # locally after the single-track upgrade - never re-routed into
        # the delegated/GitCode leg, whatever its spelling.
        verifier = _StubSdkVerifier({"legacy-secret": "would-be-gitcode-user"})
        gate = self._gate(tokens=auth_gate.TokenList.parse("legacy-secret:ops"))
        outcome = self._delegate(
            gate, {"authorization": "Bearer legacy-secret"}, verifier=verifier
        )
        self.assertEqual(
            auth_gate.AuthIdentity(principal="ops", locally_verified=True),
            outcome,
        )
        self.assertEqual([], verifier.seen)

    def test_configured_prefixed_static_token_stays_local(self) -> None:
        # Same contract with the cbk_ spelling: both spellings verify
        # locally, keep their configured principal and never touch the
        # delegated verifier.
        verifier = _StubSdkVerifier({"cbk_static": "would-be-gitcode-user"})
        gate = self._gate(tokens=auth_gate.TokenList.parse("cbk_static:alice"))
        outcome = self._delegate(
            gate, {"authorization": "Bearer cbk_static"}, verifier=verifier
        )
        self.assertEqual(
            auth_gate.AuthIdentity(principal="alice", locally_verified=True),
            outcome,
        )
        self.assertEqual([], verifier.seen)

    def test_unknown_bare_credential_still_delegates(self) -> None:
        # The fix must not overreach: a credential NOT in the static
        # list and NOT cbk_-prefixed is still a foreign credential and
        # takes the delegated (SDK/GitCode) track exactly as before.
        verifier = _StubSdkVerifier({"some-gitcode-pat": "gitcode-user"})
        gate = self._gate(tokens=auth_gate.TokenList.parse("legacy-secret:ops"))
        outcome = self._delegate(
            gate, {"authorization": "Bearer some-gitcode-pat"}, verifier=verifier
        )
        self.assertEqual(
            auth_gate.AuthIdentity(principal="gitcode-user"), outcome,
        )

    def test_unknown_cbk_token_fails_locally_without_verifier(self) -> None:
        # A cbk_-prefixed token absent from the static list is a local
        # namespace credential that failed its local check: it never
        # falls through to the SDK verifier (the GitCode track behind
        # it), mirroring the cbk_live_ discipline.
        verifier = _StubSdkVerifier({})
        gate = self._gate()
        outcome = self._delegate(
            gate, {"authorization": "Bearer cbk_nope"}, verifier=verifier
        )
        self.assertEqual(auth_gate.AuthIdentity(principal=None), outcome)
        self.assertEqual([], verifier.seen)

    def test_split_rate_limit_bills_by_principal(self) -> None:
        # Same budget as the handwritten chain: the limiter keys on the
        # local track's principal once it is known.
        gate, store, full_key = self._gate_with_key(rate_limit=1)
        try:
            verifier = _StubSdkVerifier({})
            first = self._delegate(
                gate, {"authorization": f"Bearer {full_key}"}, verifier=verifier
            )
            self.assertIsInstance(first, auth_gate.AuthIdentity)
            second = self._delegate(
                gate, {"authorization": f"Bearer {full_key}"}, verifier=verifier
            )
            self.assertEqual("rate_limited", second.reason)
            self.assertEqual(429, second.status)
            self.assertEqual([], verifier.seen)
        finally:
            store.close()


if __name__ == "__main__":
    unittest.main()
