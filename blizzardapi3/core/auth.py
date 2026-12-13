"""OAuth client-credentials token management (httpx-based)."""

from __future__ import annotations

import asyncio
import threading
import time
import weakref
from typing import Any

import httpx

from ..exceptions import InvalidCredentialsError, TokenError

TOKEN_BUFFER_SECONDS = 300
TOKEN_TIMEOUT = 10.0

# Token realms. A token issued by the global OAuth service works in us/eu/kr/tw
# alike, but China runs a separate Battle.net with its own OAuth host, and the
# two do not accept each other's tokens — so each gets its own cached token.
_GLOBAL = "global"
_CN = "cn"


def _realm(region: str) -> str:
    return _CN if region == _CN else _GLOBAL


class TokenManager:
    """Caches OAuth tokens and refreshes them when near expiry.

    A single TokenManager is shared across sync and async clients — the
    underlying token is the same regardless of transport.

    Acquisition is coalesced: concurrent callers that find no valid token queue
    on a lock and re-check inside it, so a cold fan-out of N requests costs one
    token round-trip rather than N.
    """

    def __init__(self, client_id: str, client_secret: str):
        self._basic_auth = httpx.BasicAuth(client_id, client_secret)
        # realm -> (token, expires_at)
        self._tokens: dict[str, tuple[str, float]] = {}
        # Separate locks because a threading.Lock cannot be held across an
        # await. Sync and async callers therefore only coalesce among
        # themselves; the worst case for a program using both is one redundant
        # token fetch, never a corrupt token.
        self._sync_lock = threading.Lock()
        # An asyncio.Lock binds to the first event loop that contends on it, so
        # one lock stored on the instance breaks a client reused across two
        # asyncio.run() calls. Keep one per loop instead; the weak keys let a
        # finished loop's lock go with it.
        self._async_locks: weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, asyncio.Lock] = (
            weakref.WeakKeyDictionary()
        )

    # ``_token`` / ``_expires_at`` are the global-realm token, kept as plain
    # attributes for anything that primes or inspects the manager directly.

    @property
    def _token(self) -> str | None:
        entry = self._tokens.get(_GLOBAL)
        return entry[0] if entry else None

    @_token.setter
    def _token(self, value: str | None) -> None:
        if value is None:
            self._tokens.pop(_GLOBAL, None)
        else:
            self._tokens[_GLOBAL] = (value, self._tokens.get(_GLOBAL, ("", 0.0))[1])

    @property
    def _expires_at(self) -> float | None:
        entry = self._tokens.get(_GLOBAL)
        return entry[1] if entry else None

    @_expires_at.setter
    def _expires_at(self, value: float | None) -> None:
        entry = self._tokens.get(_GLOBAL)
        if entry is not None:
            self._tokens[_GLOBAL] = (entry[0], value or 0.0)

    def _current(self, region: str) -> str | None:
        """The cached token for ``region``'s realm, or ``None`` if absent or near expiry."""
        entry = self._tokens.get(_realm(region))
        if entry is None:
            return None
        token, expires_at = entry
        return token if time.time() < (expires_at - TOKEN_BUFFER_SECONDS) else None

    def is_valid(self, region: str = "us") -> bool:
        return self._current(region) is not None

    def invalidate(self, stale: str | None = None) -> None:
        """Discard cached tokens.

        Pass the token that just failed. 401s from a burst of in-flight
        requests arrive staggered, so a caller holding an old token can return
        long after someone else refreshed — an unconditional clear would throw
        away that fresh token and restart the stampede. Naming the stale token
        makes the clear a no-op once it is no longer current.
        """
        if stale is None:
            self._tokens.clear()
            return
        for realm, (token, _) in list(self._tokens.items()):
            if token == stale:
                self._tokens.pop(realm, None)

    def get_token(self, region: str, client: httpx.Client) -> str:
        token = self._current(region)
        if token is not None:
            return token
        with self._sync_lock:
            token = self._current(region)
            if token is not None:
                return token
            url = _oauth_url(region)
            response = client.post(
                url,
                auth=self._basic_auth,
                data={"grant_type": "client_credentials"},
                timeout=TOKEN_TIMEOUT,
            )
            return self._store(region, response, url)

    async def get_token_async(self, region: str, client: httpx.AsyncClient) -> str:
        token = self._current(region)
        if token is not None:
            return token
        async with self._async_lock():
            token = self._current(region)
            if token is not None:
                return token
            url = _oauth_url(region)
            response = await client.post(
                url,
                auth=self._basic_auth,
                data={"grant_type": "client_credentials"},
                timeout=TOKEN_TIMEOUT,
            )
            return self._store(region, response, url)

    def _async_lock(self) -> asyncio.Lock:
        loop = asyncio.get_running_loop()
        lock = self._async_locks.get(loop)
        if lock is None:
            lock = self._async_locks[loop] = asyncio.Lock()
        return lock

    def _store(self, region: str, response: httpx.Response, url: str) -> str:
        if response.status_code in (400, 401):
            # OAuth answers bad client credentials with 401 invalid_client (or 400).
            raise InvalidCredentialsError(
                "Blizzard rejected the client ID / client secret",
                status_code=response.status_code,
                request_url=url,
                response_data=_safe_json(response),
            )
        if response.status_code != 200:
            raise TokenError(
                f"Failed to obtain token: {response.status_code}",
                status_code=response.status_code,
                request_url=url,
                response_data=_safe_json(response),
            )
        data = response.json()
        token: str = data["access_token"]
        self._tokens[_realm(region)] = (token, time.time() + data["expires_in"])
        return token


def _oauth_url(region: str) -> str:
    if region == _CN:
        return "https://oauth.battlenet.com.cn/token"
    return f"https://{region}.battle.net/oauth/token"


def _safe_json(response: httpx.Response) -> dict[str, Any] | None:
    try:
        return response.json()
    except ValueError:
        return None
