# ----------------------------------------------------------------------------------------------------------
# Copyright (c) 2026 Huawei Technologies Co., Ltd.
# This program is free software, you can redistribute it and/or modify it under the terms and conditions of
# CANN Open Software License Agreement Version 2.0 (the "License").
# Please refer to the License for details. You may not use this file except in compliance with the License.
# THIS SOFTWARE IS PROVIDED ON AN "AS IS" BASIS, WITHOUT WARRANTIES OF ANY KIND, EITHER EXPRESS OR IMPLIED,
# INCLUDING BUT NOT LIMITED TO NON-INFRINGEMENT, MERCHANTABILITY, OR FITNESS FOR A PARTICULAR PURPOSE.
# See LICENSE in the root of the software repository for the full text of the License.
# ----------------------------------------------------------------------------------------------------------

"""AuthGate: the /mcp admission deep module.

Narrow interface: request headers plus the client address go in, an identity
or a structured rejection comes out. The four credential tracks (static
tokens, GitCode opaque tokens, self-issued JWTs, self-service API keys),
the IP cooldown on authentication failures and the per-principal rate limit
are implementation details behind that interface; endpoints never route
credentials themselves. The local-credential discipline is structural: a
``cbk_live_`` key or a self-issued JWT that fails its local check returns a
rejection without ever reaching the GitCode track, so it can never leave
this process in an outbound Authorization header.

The SDK auth stack is the only implementation (single track): every
``/mcp`` admission calls :meth:`AuthGate.authenticate_delegated` with the
SDK bearer middleware's own verifier of record — the credential verdicts
stay the SDK's while the cooldown, the rate limit and the principal
attribution stay the gate's. On that delegated path the local ``cbk_``
namespace (self-service
``cbk_live_`` API keys, ``cbk_`` static tokens) splits INSIDE the gate
before the SDK verifier: those credentials verify through the gate's
own local stores and come back marked ``locally_verified`` (or, on a
local miss, as the usual anonymous forward), so they never reach the
SDK bearer middleware's verifier and can never leave this process.

server.py re-exports the moved components (TokenList, RateLimiter,
IpCooldown, GitCodeTokenVerifier, ...) so existing callers and tests keep
resolving them through the ``server`` namespace.
"""

from __future__ import annotations

import base64
import binascii
import json
import os
import secrets
import threading
import time
from dataclasses import dataclass
from typing import Any

import httpx
from mcp.server.auth.provider import AccessToken

import state_store

RATE_KEY_ENV = "CANNBOT_MCP_RATE_KEY"
GITCODE_API_ENV = "CANNBOT_MCP_GITCODE_API"
GITCODE_VERIFY_ENV = "CANNBOT_MCP_GITCODE_VERIFY"
AUTH_SERVER_ENV = "CANNBOT_MCP_AUTH_SERVER"
IP_COOLDOWN_ENV = "CANNBOT_MCP_IP_COOLDOWN"

TYP_ACCESS = "access"
TYP_REFRESH = "refresh"

_AUTH_FAILURE_WINDOW_S = 60.0
_AUTH_FAILURE_LIMIT = 10
_AUTH_BLOCK_S = 300.0


def _ip_cooldown_enabled() -> bool:
    """CANNBOT_MCP_IP_COOLDOWN: 'on' enables the IP cooldown.

    Default off. The cooldown counts failures per source IP — correct
    when each client reaches the service directly, dangerous behind a
    shared-egress gateway (all users share one failure budget, so a
    hostile client bans bystanders for the block window). Defaulting
    off keeps gateway deployments safe out of the box; direct-exposure
    deployments opt in with 'on'. The per-principal rate limit stays
    the abuse guard while off.
    """
    return (os.environ.get(IP_COOLDOWN_ENV) or "").strip().lower() == "on"


class TokenList:
    """Parsed CANNBOT_MCP_TOKENS list: bare tokens are anonymous."""

    def __init__(self, entries: list[tuple[str, str | None]]) -> None:
        self.entries = entries

    @classmethod
    def parse(cls, raw: str | None) -> "TokenList":
        entries: list[tuple[str, str | None]] = []
        seen: set[str] = set()
        for item in (raw or "").split(","):
            item = item.strip()
            if not item:
                continue
            token, _, label = item.partition(":")
            token = token.strip()
            label = label.strip() or None
            if not token or token in seen:
                continue
            seen.add(token)
            entries.append((token, label))
        return cls(entries)

    def __len__(self) -> int:
        return len(self.entries)

    def match(self, presented: str) -> tuple[bool, str | None]:
        for token, label in self.entries:
            if secrets.compare_digest(token, presented):
                return True, label
        return False, None

@dataclass
class RateDecision:
    allowed: bool
    retry_after_s: int = 0

class RateLimiter:
    """Replaceable rate-limit interface; swap the in-memory implementation for
    a shared (e.g. Redis) one without touching call sites."""

    def check(self, key: str, *, limit: int, window_s: float = 60.0) -> RateDecision:
        raise NotImplementedError

class SlidingWindowRateLimiter(RateLimiter):
    """Sliding-window limiter backed by the shared StateStore event stream.

    Every allowed request appends one event under ``rl:<key>`` and the
    decision counts the trailing window, so replicas share one global
    limit instead of one per process. As in the in-memory version this
    replaces, the count is checked before appending: a rejected request
    does not consume a slot. ``retry_after`` is the conservative
    full-window bound: the store exposes counts, not timestamps, so the
    exact time until the oldest event leaves the window is no longer
    known.
    """

    def __init__(self, store: state_store.StateStore) -> None:
        self._store = store

    def check(self, key: str, *, limit: int, window_s: float = 60.0) -> RateDecision:
        if limit <= 0:
            return RateDecision(True)
        if self._store.count(f"rl:{key}", window_s) >= limit:
            return RateDecision(False, max(1, int(window_s) + 1))
        self._store.record(f"rl:{key}")
        return RateDecision(True)

    def close(self) -> None:
        """No-op: the backing store is owned and closed by the caller."""

class IpCooldown:
    """Temporary block for source IPs with repeated authentication failures.

    Failure events accumulate in the shared StateStore under a
    generation-namespaced key ``cd:<ip>:<gen>`` (60-second window); when
    the count reaches the limit an explicit ban key ``cd:block:<ip>`` is
    written for the block duration. Replicas share one global cooldown
    instead of one per process, and the ban is a stored state, not a
    derived one, so it does not flicker as events age out mid-ban.

    ``record_success`` restores the observable semantics exactly: bumping
    the generation namespaces subsequent failures under a fresh key, so
    the old history stops counting immediately (the orphaned events
    simply age out of their own TTL) and the ban is lifted. It takes a
    fresh full set of failures to re-ban, same as before.
    """

    def __init__(self, store: state_store.StateStore) -> None:
        self._store = store

    def _generation_key(self, ip: str) -> str:
        return f"cd:gen:{ip}"

    def _current_key(self, ip: str) -> str:
        generation = self._store.get(self._generation_key(ip)) or "0"
        return f"cd:{ip}:{generation}"

    def check(self, ip: str) -> RateDecision:
        if not _ip_cooldown_enabled():
            return RateDecision(True)
        if self._store.get(f"cd:block:{ip}") is not None:
            return RateDecision(False, max(1, int(_AUTH_BLOCK_S)))
        return RateDecision(True)

    def record_failure(self, ip: str) -> None:
        if not _ip_cooldown_enabled():
            return
        key = self._current_key(ip)
        self._store.record(key)
        if (
            self._store.count(key, _AUTH_FAILURE_WINDOW_S)
            >= _AUTH_FAILURE_LIMIT
        ):
            self._store.put(f"cd:block:{ip}", "1", _AUTH_BLOCK_S)

    def record_success(self, ip: str) -> None:
        # Lift the current ban and namespace the failure history away:
        # bump the generation so the next failure starts counting fresh.
        self._store.take(f"cd:block:{ip}")
        generation = self._store.get(self._generation_key(ip)) or "0"
        try:
            next_generation = str(int(generation) + 1)
        except ValueError:
            next_generation = "0"
        self._store.put(
            self._generation_key(ip), next_generation, _AUTH_FAILURE_WINDOW_S
        )

    def close(self) -> None:
        """No-op: the backing store is owned and closed by the caller."""

class GitCodeTokenVerifier:
    """Verify GitCode access tokens against the public user API."""

    _CACHE_TTL_S = 60.0
    _DEFAULT_API_BASE = "https://api.gitcode.com"

    def __init__(self) -> None:
        api_base = (
            os.environ.get(GITCODE_API_ENV, "").strip().rstrip("/")
            or self._DEFAULT_API_BASE
        )
        self._user_url = f"{api_base}/api/v5/user"
        self._cache: dict[str, tuple[float, AccessToken | None]] = {}
        self._lock = threading.Lock()

    async def verify_token(self, token: str) -> AccessToken | None:
        now = time.monotonic()
        with self._lock:
            cached = self._cache.get(token)
            if cached is not None and cached[0] > now:
                return cached[1]

        try:
            async with httpx.AsyncClient() as client:
                response = await client.get(
                    self._user_url,
                    headers={"Authorization": f"Bearer {token}"},
                )
        except httpx.HTTPError:
            # Network errors are transient (gateway down, timeouts): do not
            # negatively cache them, or a brief outage would 401 human users
            # into the IP cooldown for a full window.
            return None

        verified: AccessToken | None = None
        cacheable = 200 <= response.status_code < 500
        if response.status_code == 200:
            try:
                login = response.json().get("login")
            except ValueError:
                login = None
            if login:
                verified = AccessToken(
                    token=token,
                    client_id=login,
                    scopes=["mcp"],
                    subject=login,
                )
        if not cacheable:
            # 5xx: server-side trouble, retry next request instead of locking
            # a None into the cache for the whole TTL.
            return verified

        with self._lock:
            self._cache[token] = (time.monotonic() + self._CACHE_TTL_S, verified)
        return verified


def _looks_like_jwt(token: str) -> bool:
    """True for compact JWS tokens (``header.payload.signature``)."""
    parts = token.split(".")
    if len(parts) != 3 or not all(parts):
        return False
    return all(
        set(part) <= set(
            "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-_"
        )
        for part in parts
    )


def _b64url_decode(part: str) -> bytes:
    padding = "=" * (-len(part) % 4)
    return base64.urlsafe_b64decode(part + padding)


def _is_self_issued_jwt(token: str) -> bool:
    """Structurally marks one of OUR JWTs, checked WITHOUT verification.

    Our tokens carry a custom payload claim ``typ`` with the value
    ``access`` or ``refresh`` (GitCode OAuth tokens do not). The /mcp auth
    chain uses this to route a JWT-shaped credential to local-only
    verification — including our refresh tokens, which fail the access
    check and are then rejected locally — so a self-issued credential can
    never be sent to GitCode in an outbound Authorization header. Foreign
    JWT-shaped tokens (e.g. GitCode OAuth access tokens) lack the marker
    and still take the GitCode track.
    """
    if not _looks_like_jwt(token):
        return False
    try:
        payload = json.loads(_b64url_decode(token.split(".")[1]))
    except (ValueError, binascii.Error):
        return False
    return isinstance(payload, dict) and payload.get("typ") in (
        TYP_ACCESS,
        TYP_REFRESH,
    )


def _gitcode_verify_enabled() -> bool:
    """CANNBOT_MCP_GITCODE_VERIFY: 'off' disables the GitCode auth track."""
    return (os.environ.get(GITCODE_VERIFY_ENV) or "").strip().lower() != "off"


def _auth_server_enabled() -> bool:
    """CANNBOT_MCP_AUTH_SERVER: self-hosted AS (default on).

    'off' closes the self-hosted authorization server END TO END: the
    issuance endpoints (device code/token, authorize, activate, api-keys,
    GitCode login legs) 404, and the /mcp acceptance of self-issued JWTs
    and API keys stops. What remains is the GitCode-forwarding behaviour
    of the dual-track era: 8414 republishes GitCode's endpoints and
    /register no longer hands out credentials.
    """
    return (os.environ.get(AUTH_SERVER_ENV) or "").strip().lower() != "off"


def _rate_limit_key(presented: str, principal: str | None) -> str:
    """Rate-limit key: principal when known, otherwise the raw token.

    CANNBOT_MCP_RATE_KEY=token restores the legacy per-token keying.
    """
    if (os.environ.get(RATE_KEY_ENV) or "").strip().lower() == "token":
        return presented
    return principal or presented


def _request_public_url(headers: dict[str, str], server_host: str | None) -> str:
    """The URL clients use to reach this server, as used in metadata.

    Header-level view of ``server._public_url``: CANNBOT_MCP_PUBLIC_URL
    env, else the request's Host header, else the ASGI server host, else
    ``http://localhost``.
    """
    public_url = os.environ.get("CANNBOT_MCP_PUBLIC_URL")
    if not public_url:
        request_host = headers.get("host")
        if not request_host:
            request_host = server_host or "localhost"
        public_url = f"http://{request_host}"
    return public_url.rstrip("/")


def _request_audience(headers: dict[str, str], server_host: str | None) -> str:
    """Audience used when none is given.

    Header-level view of
    ``SelfIssuedTokenAuthority._default_audience``: the same derivation
    as ``_request_public_url`` except the env value is stripped, so a
    token minted on a request (aud = _public_url(scope)) is verifiable on
    a later request whose headers carry the same Host.
    """
    public_url = os.environ.get("CANNBOT_MCP_PUBLIC_URL")
    if public_url:
        return public_url.strip().rstrip("/")
    request_host = headers.get("host")
    if not request_host:
        request_host = server_host or "localhost"
    return f"http://{request_host}".rstrip("/")


def _challenge_header(
    headers: dict[str, str], server_host: str | None
) -> tuple[bytes, bytes]:
    """WWW-Authenticate header for 401s, with the RFC 6750 + RFC 9728 hint.

    MCP 2026-07-28 recommends pointing clients straight at the protected
    resource metadata so the discovery round-trip is one hop.
    """
    metadata_url = (
        f"{_request_public_url(headers, server_host)}"
        "/.well-known/oauth-protected-resource"
    )
    value = f'Bearer resource_metadata="{metadata_url}"'
    return b"www-authenticate", value.encode("ascii")


@dataclass
class AuthIdentity:
    """Who is calling: the principal call logging and rate limiting bill.

    ``locally_verified`` is True only on the delegated path's in-gate
    split: the credential was a local one (``cbk_live_`` API key or
    ``cbk_`` static token) verified by the gate itself instead of the
    SDK verifier of record. The caller must then dispatch the request
    past the SDK bearer middleware — which does not recognize these
    credentials and would render its own 401 — while the identity the
    gate produced (principal here, RequestMeta at the endpoint) stays
    the one the protections and the call log consume.
    """

    principal: str | None
    locally_verified: bool = False


@dataclass
class AuthRejection:
    """Structured refusal: everything the endpoint needs to answer with.

    ``reason`` is the error category (also the auth_failed log reason):
    ``ip_cooldown`` and ``rate_limited`` carry a ``retry_after_s`` hint,
    credential failures carry the RFC 6750/9728 ``challenge`` header.
    ``message`` is the exact JSON-RPC error text clients see.
    """

    reason: str
    status: int
    message: str
    retry_after_s: int = 0
    challenge: tuple[bytes, bytes] | None = None


class AuthGate:
    """Deep module owning /mcp admission: verify credentials, keep the
    IP cooldown, enforce the per-principal rate limit.

    The interface is one call — request headers plus the client address
    in, an :class:`AuthIdentity` or an :class:`AuthRejection` out. The
    four credential tracks, the cooldown bookkeeping, the rate-limit
    keying and the auth_failed/rate_limited event logging are all inside;
    callers never route credentials or touch the guards directly.
    ``server_host`` is the ASGI server hostname used when no Host header
    is present (audience/challenge derivation), ``tool_name`` only feeds
    the rate_limited log event.
    """

    def __init__(
        self,
        *,
        tokens: TokenList,
        limiter: RateLimiter,
        cooldown: IpCooldown,
        rate_limit: int,
        verifier: GitCodeTokenVerifier | None = None,
        api_key_store: Any | None = None,
        token_authority: Any | None = None,
        logger: Any | None = None,
        boot_id: str | None = None,
    ) -> None:
        self._tokens = tokens
        self._limiter = limiter
        self._cooldown = cooldown
        self._rate_limit = rate_limit
        self._verifier = verifier
        self._api_key_store = api_key_store
        self._token_authority = token_authority
        self._logger = logger
        self._boot_id = boot_id

    def _log_event(self, **fields: Any) -> None:
        if self._logger is None:
            return
        fields.setdefault("boot_id", self._boot_id)
        self._logger.log_event(**fields)

    def _ip_cooldown_rejection(
        self, client_ip: str, blocked: RateDecision
    ) -> AuthRejection:
        self._log_event(
            event="auth_failed",
            src_ip=client_ip,
            reason="ip_cooldown",
            retry_after_s=blocked.retry_after_s,
        )
        return AuthRejection(
            reason="ip_cooldown",
            status=429,
            message=(
                "too many failed authentication attempts; "
                f"retry after {blocked.retry_after_s}s"
            ),
            retry_after_s=blocked.retry_after_s,
        )

    def _rate_limited_rejection(
        self,
        principal: str | None,
        tool_name: str | None,
        decision: RateDecision,
    ) -> AuthRejection:
        self._log_event(
            event="rate_limited",
            principal=principal,
            tool=tool_name,
            retry_after_s=decision.retry_after_s,
        )
        return AuthRejection(
            reason="rate_limited",
            status=429,
            message=(
                "rate limit exceeded; "
                f"retry after {decision.retry_after_s}s"
            ),
            retry_after_s=decision.retry_after_s,
        )

    def _verify_local_credential(
        self, presented: str
    ) -> tuple[bool, str | None]:
        """Local credential split: verify inside the gate, never
        through the SDK verifier.

        Routing mirrors the handwritten chain: the static token list
        answers first — ANY spelling a deployer listed, bare or
        ``cbk_``-prefixed alike (review P1: a configured secret must
        keep verifying locally after the single-track upgrade, never
        re-routed into the delegated/GitCode leg) — then the
        ``cbk_live_`` self-service keys through the scrypt ApiKeyStore —
        gated on the self-hosted AS, because keys can only be
        minted through an AS-issued JWT. The credential never reaches
        the SDK verifier on this path, so it can never leave this
        process in an outbound Authorization header.
        """
        matched, principal = self._tokens.match(presented)
        if not matched and presented.startswith("cbk_live_"):
            if self._api_key_store is not None and _auth_server_enabled():
                api_key_hit = self._api_key_store.verify(presented)
                if api_key_hit is not None:
                    matched = True
                    principal = f"{api_key_hit[0]}/{api_key_hit[1]}"
        return matched, principal

    async def _verify_delegated_credential(
        self,
        presented: str,
        verifier: Any,
    ) -> Any:
        """Delegated verdict for every credential OUTSIDE the cbk_
        namespace: the SDK verifier of record (the very object the
        bearer middleware consults, so the verdicts agree).
        """
        if presented and verifier is not None:
            return await verifier.verify_token(presented)
        return None

    async def authenticate_delegated(
        self,
        headers: dict[str, str],
        client_ip: str,
        *,
        verifier: Any,
        tool_name: str | None = None,
    ) -> AuthIdentity | AuthRejection:
        """SDK-stack admission: same gate, delegated credential verdicts.

        The official SDK auth stack keeps its bearer middleware as the
        verifier of record for /mcp — ``verifier`` is the very object
        that middleware consults, so the verdict reached here is the
        verdict the middleware will reach. What flows through THIS gate
        are the protections the mode must not lose: the IP cooldown on
        authentication failures, the per-principal rate limit and the
        principal the caller attributes to the call log.

        In-gate split (ticket A5): credentials in the local ``cbk_``
        namespace — ``cbk_live_`` self-service API keys and ``cbk_``
        static tokens — never enter the SDK verifier. The gate verifies
        them itself (ApiKeyStore scrypt check / TokenList match) and
        returns the identity marked ``locally_verified``; the caller
        then dispatches past the middleware, which does not recognize
        these credentials and would render its own 401. A FAILED local
        credential stays local too (no verifier call, so no outbound
        GitCode leg): it counts as a ``no_match`` failure into the IP
        cooldown exactly like the handwritten chain and comes back as an
        anonymous identity the caller forwards — the SDK middleware
        keeps rendering its own 401 for what is, to it, an unfamiliar
        credential.

        Contract differences from :meth:`authenticate`: a credential
        failure is NOT a rejection here — it comes back as
        ``AuthIdentity(principal=None)`` and the caller forwards the
        request, letting the SDK middleware render its own 401 (its
        WWW-Authenticate contract, byte-identical to before). Only the
        gate's own guards reject (``ip_cooldown`` / ``rate_limited``),
        with the same fields the handwritten chain produces. Token
        extraction mirrors the SDK's BearerAuthBackend exactly — the
        ``Authorization: Bearer`` header only, no x-mcp-auth-token
        fallback — so this gate and the middleware behind it always
        judge the same credential. A ``verifier`` of None fails closed:
        every credential counts as a failure (a declaration without a
        verifier is malformed; the real wiring always provides one).
        """
        blocked = self._cooldown.check(client_ip)
        if not blocked.allowed:
            return self._ip_cooldown_rejection(client_ip, blocked)
        authorization = headers.get("authorization", "")
        presented = (
            authorization[7:]
            if authorization.lower().startswith("bearer ")
            else None
        )
        matched, principal = self._verify_local_credential(presented or "")
        if presented and matched:
            # Configured static tokens match FIRST, whatever their
            # spelling (review P1: TokenList.parse accepts bare and
            # prefixed spellings alike, so a listed token must never be
            # re-routed into the delegated verifier - an outbound
            # GitCode leg would both break the upgrade compatibility of
            # an existing configured secret and change its transport
            # boundary). A hit stays local; the SDK verifier is never
            # consulted, so the credential cannot leave this process.
            self._cooldown.record_success(client_ip)
            decision = self._limiter.check(
                _rate_limit_key(presented, principal), limit=self._rate_limit
            )
            if not decision.allowed:
                return self._rate_limited_rejection(principal, tool_name, decision)
            return AuthIdentity(principal=principal, locally_verified=True)
        if presented and presented.startswith("cbk_"):
            # cbk_ namespace split, miss: the SDK verifier is never
            # consulted, so a local credential cannot leave this
            # process. The cooldown and the rate limit run on the same
            # bookkeeping the handwritten chain uses.
            self._cooldown.record_failure(client_ip)
            self._log_event(
                event="auth_failed", src_ip=client_ip, reason="no_match"
            )
            return AuthIdentity(principal=None)
        access = await self._verify_delegated_credential(presented, verifier)
        if access is None:
            self._cooldown.record_failure(client_ip)
            self._log_event(
                event="auth_failed",
                src_ip=client_ip,
                reason="no_token" if not presented else "no_match",
            )
            return AuthIdentity(principal=None)
        self._cooldown.record_success(client_ip)
        principal = getattr(access, "subject", None)
        decision = self._limiter.check(
            _rate_limit_key(presented, principal), limit=self._rate_limit
        )
        if not decision.allowed:
            return self._rate_limited_rejection(principal, tool_name, decision)
        return AuthIdentity(principal=principal)
