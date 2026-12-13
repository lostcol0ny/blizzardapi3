"""Base client with httpx session management."""

from __future__ import annotations

from collections.abc import Awaitable, Iterable
from importlib.metadata import PackageNotFoundError, version
from typing import Any, Self, TypeVar

import httpx

from ..types import Locale, Region, get_default_locale, parse_locale, parse_region
from .auth import TokenManager
from .batch import gather_limited
from .executor import REQUEST_TIMEOUT
from .oauth import AuthorizationRequest, UserToken, build_authorization_url, exchange_code, exchange_code_async

T = TypeVar("T")

try:
    _VERSION = version("blizzardapi3")
except PackageNotFoundError:  # running from a source checkout
    _VERSION = "unknown"

USER_AGENT = f"blizzardapi3/{_VERSION} (+https://github.com/lostcol0ny/blizzardapi3)"

# Every value is spelled out because httpx.Limits does not merge with its own
# defaults — passing keepalive_expiry alone would silently make max_connections
# unlimited. The connection count matches httpx's default; only the expiry is
# tuned, because a cold connection to Blizzard costs ~140 ms of TCP and TLS
# handshake and httpx discards idle ones after 5 s, so anything polling on a
# slower interval than that re-handshakes on every single call.
LIMITS = httpx.Limits(max_connections=100, max_keepalive_connections=20, keepalive_expiry=30.0)


def _client_kwargs() -> dict[str, Any]:
    """Shared configuration, so the sync and async sessions cannot drift apart."""
    return {"limits": LIMITS, "timeout": REQUEST_TIMEOUT, "headers": {"User-Agent": USER_AGENT}}


class BaseClient:
    """Owns the httpx sync/async sessions and the token manager.

    Use as a context manager::

        with BlizzardAPI(client_id, client_secret) as api:
            ...
        async with BlizzardAPI(client_id, client_secret) as api:
            ...
    """

    def __init__(
        self,
        client_id: str,
        client_secret: str,
        region: Region | str = Region.US,
        locale: Locale | str | None = None,
    ):
        self.client_id = client_id
        self.client_secret = client_secret
        self.default_region = parse_region(region)
        self.default_locale = get_default_locale(self.default_region) if locale is None else parse_locale(locale)

        self.token_manager = TokenManager(client_id, client_secret)
        self._sync_client: httpx.Client | None = None
        self._async_client: httpx.AsyncClient | None = None

    def resolve(self, region: Region | str | None, locale: Locale | str | None) -> tuple[str, str]:
        """Validate a call's region and locale, filling gaps from the client defaults.

        An omitted region is the client's default region. An omitted locale is
        the client's default locale when the call targets the default region,
        and otherwise the first locale of the region being called — so
        ``BlizzardAPI(region="us")`` asked for ``region="kr"`` answers in
        Korean rather than insisting on ``en_US``.

        Raises:
            InvalidRegionError: If ``region`` is not a Blizzard region.
            InvalidLocaleError: If ``locale`` is not a Blizzard locale.
        """
        r = self.default_region if region is None else parse_region(region)
        if locale is not None:
            loc = parse_locale(locale)
        elif r == self.default_region:
            loc = self.default_locale
        else:
            loc = get_default_locale(r)
        return r.value, loc.value

    # ------------------------------------------------------------------
    # Authorization-code flow (user tokens)
    # ------------------------------------------------------------------

    def authorization_url(
        self,
        redirect_uri: str,
        scopes: Iterable[str] = ("wow.profile",),
        *,
        region: Region | str | None = None,
        state: str | None = None,
    ) -> AuthorizationRequest:
        """The URL a player visits to grant this application access, and its ``state``.

        ``redirect_uri`` must be registered for the client in the Battle.net
        developer portal. Keep the returned ``state`` and check it against the
        callback with :func:`~blizzardapi3.parse_callback`.
        """
        r, _ = self.resolve(region, None)
        return build_authorization_url(self.client_id, redirect_uri, scopes, region=r, state=state)

    def exchange_code(self, code: str, redirect_uri: str, *, region: Region | str | None = None) -> UserToken:
        """Trade the authorization code from the callback for a :class:`UserToken`.

        Pass ``token.access_token`` as ``access_token=`` to the endpoints that
        need a player's permission.

        Raises:
            TokenError: The code is wrong, expired, already used, or was issued
                for a different ``redirect_uri``.
            InvalidCredentialsError: The client ID / secret were rejected.
        """
        r, _ = self.resolve(region, None)
        return exchange_code(self.sync_client, self.token_manager._basic_auth, code, redirect_uri, region=r)

    async def exchange_code_async(
        self, code: str, redirect_uri: str, *, region: Region | str | None = None
    ) -> UserToken:
        """Async twin of :meth:`exchange_code`."""
        r, _ = self.resolve(region, None)
        return await exchange_code_async(
            self.async_client, self.token_manager._basic_auth, code, redirect_uri, region=r
        )

    @property
    def sync_client(self) -> httpx.Client:
        if self._sync_client is None or self._sync_client.is_closed:
            self._sync_client = httpx.Client(**_client_kwargs())
        return self._sync_client

    @property
    def async_client(self) -> httpx.AsyncClient:
        if self._async_client is None or self._async_client.is_closed:
            self._async_client = httpx.AsyncClient(**_client_kwargs())
        return self._async_client

    def close(self) -> None:
        if self._sync_client is not None and not self._sync_client.is_closed:
            self._sync_client.close()
        self._sync_client = None

    async def aclose(self) -> None:
        if self._async_client is not None and not self._async_client.is_closed:
            await self._async_client.aclose()
        self._async_client = None

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(self, *_: object) -> None:
        await self.aclose()

    async def gather(self, *awaitables: Awaitable[T], max_concurrency: int = 10) -> list[T]:
        """Run many async calls concurrently, bounded by ``max_concurrency``.

        Convenience wrapper around :func:`~blizzardapi3.core.batch.gather_limited`
        for bulk pulls::

            async with BlizzardAPI(cid, secret) as api:
                realms = await api.gather(
                    *(api.wow.game_data.get_connected_realm_async(
                        region="us", locale="en_US", connected_realm_id=rid)
                      for rid in ids),
                    max_concurrency=10,
                )
        """
        return await gather_limited(*awaitables, max_concurrency=max_concurrency)
