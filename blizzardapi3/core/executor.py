"""Unified request executor — one implementation, sync and async paths."""

from __future__ import annotations

import asyncio
import math
import random
import time
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from typing import Any

import httpx

from ..exceptions import (
    AuthenticationError,
    BadRequestError,
    ForbiddenError,
    NetworkError,
    NotFoundError,
    RateLimitError,
    RequestError,
    ServerError,
    TokenExpiredError,
)
from .auth import TokenManager
from .cache import CacheKey, ResponseCache, _make_key, _validators
from .response import ApiResponse, RawResponse

BASE_URL = "https://{region}.api.blizzard.com"
CN_BASE_URL = "https://gateway.battlenet.com.cn"  # China is served from its own gateway
REQUEST_TIMEOUT = 30.0
MAX_RETRIES = 2  # transient-failure retries (429/5xx), on top of the first attempt
BACKOFF_BASE = 0.5  # seconds; exponential base for retries lacking a Retry-After
BACKOFF_CAP = 8.0  # seconds; ceiling for computed (non-Retry-After) backoff
# Headers that describe a response's body. A 304 has no body, so its values for
# these must not replace the ones stored with the body being reused.
_BODY_HEADERS = frozenset({"content-length", "content-encoding", "content-type", "transfer-encoding"})
RETRY_AFTER_CAP = 60.0  # seconds; a longer Retry-After is surfaced as an error, not slept through


class _RequestPlan:
    """Every decision for one request, resolved once and without I/O.

    The sync and async executors differ only in how they perform I/O. Keeping
    the decisions here means there is one place to change policy, and it can be
    tested without a transport.
    """

    __slots__ = ("cache", "max_retries", "params", "path", "region", "stale", "url", "user_token")

    def __init__(
        self,
        region: str,
        path: str,
        params: dict[str, Any],
        cache: ResponseCache | None,
        max_retries: int,
        user_token: str | None = None,
    ):
        if "access_token" in params:
            # Older callers passed the user token as a query parameter. It must
            # never reach the URL, so lift it out here (an explicit user_token
            # wins). Copy rather than pop: the caller's dict is theirs, not ours.
            user_token = user_token or params["access_token"]
            params = {k: v for k, v in params.items() if k != "access_token"}

        self.region = region
        self.path = path
        self.params = params
        self.url = f"{_base_url(region)}{path}"
        self.user_token = user_token
        # User-token requests bypass the cache entirely: their responses may be
        # caller-scoped, so they must never be stored under a shared key nor
        # served to a different caller.
        self.cache = cache if user_token is None else None
        self.max_retries = max_retries
        # An expired response we still hold, to be revalidated rather than
        # downloaded again. Set by cached() when there is no fresh hit.
        self.stale: RawResponse | None = None

    def cached(self) -> RawResponse | None:
        if self.cache is None:
            return None
        fresh = self.cache.get(self.region, self.path, self.params)
        if fresh is None:
            self.stale = self.cache.get_stale(self.region, self.path, self.params)
        return fresh

    def headers(self, token: str) -> dict[str, str]:
        """Request headers: the bearer token, plus validators when revalidating."""
        headers = {"Authorization": f"Bearer {token}"}
        if self.stale is not None:
            headers.update(_validators(self.stale.headers))
        return headers

    def cache_key(self) -> CacheKey:
        return _make_key(self.region, self.path, self.params)

    def should_reauth(self, response: httpx.Response) -> bool:
        """A 401 is worth re-authenticating only for tokens we manage."""
        return response.status_code == 401 and not self.user_token

    def retry_delay(self, response: httpx.Response, attempt: int) -> float | None:
        """Seconds to wait before retrying, or ``None`` to accept this response."""
        if attempt >= self.max_retries or not _is_retryable(response.status_code):
            return None
        delay = _retry_delay(response, attempt)
        # The server may ask for a wait far longer than any caller expects a
        # single call to block. Past the cap, hand the error (which carries
        # retry_after) back and let the caller decide.
        return delay if delay <= RETRY_AFTER_CAP else None

    def transport_retry_delay(self, attempt: int) -> float | None:
        """Backoff before retrying a request that never got a response, or ``None`` to give up."""
        if attempt >= self.max_retries:
            return None
        return _backoff(attempt)

    def unauthorized(self, response: httpx.Response) -> AuthenticationError:
        """The error for a 401 that survived whatever recovery was possible."""
        try:
            body = response.json()
        except ValueError:
            body = None
        if self.user_token:
            # We cannot refresh a token the caller obtained; only they can.
            return TokenExpiredError(
                "The user access token was rejected; it has expired or been revoked",
                status_code=401,
                request_url=self.url,
                response_data=body,
            )
        return AuthenticationError(
            "Blizzard rejected the application token, even after refreshing it",
            status_code=401,
            request_url=self.url,
            response_data=body,
        )

    def network_error(self, exc: httpx.TransportError) -> NetworkError:
        return NetworkError(f"{type(exc).__name__}: {exc}" if str(exc) else type(exc).__name__, request_url=self.url)

    def finish(self, response: httpx.Response) -> RawResponse:
        if response.status_code == 401:
            raise self.unauthorized(response)
        if response.status_code == 304 and self.stale is not None:
            # Not modified: the body we already hold is current. Take the
            # fresh metadata (Date, Cache-Control, ...) from the 304 so the
            # entry's lifetime restarts from now.
            fresh = {k: v for k, v in response.headers.items() if k.lower() not in _BODY_HEADERS}
            raw = RawResponse(self.stale.body, {**self.stale.headers, **fresh}, 200)
        else:
            raw = _decode(response, self.url)
        if self.cache is not None:
            self.cache.store(self.region, self.path, self.params, raw)
        return raw


class RequestExecutor:
    """Executes a request with automatic token refresh on 401.

    Both paths are pure I/O drivers over :class:`_RequestPlan`, which owns the
    caching, re-auth, retry, and decoding policy. They deal in
    :class:`RawResponse` throughout and parse exactly once, on the way out — the
    single point where a caller stops sharing anything with the cache or with
    the peers it was coalesced against.
    """

    def __init__(
        self,
        token_manager: TokenManager,
        cache: ResponseCache | None = None,
        max_retries: int = MAX_RETRIES,
    ):
        self._tokens = token_manager
        self._cache = cache
        self._max_retries = max_retries
        self._inflight: dict[CacheKey, asyncio.Task[RawResponse]] = {}

    def _plan(self, region: str, path: str, params: dict[str, Any], access_token: str | None) -> _RequestPlan:
        return _RequestPlan(region, path, params, self._cache, self._max_retries, access_token)

    def execute(
        self,
        *,
        region: str,
        path: str,
        params: dict[str, Any],
        client: httpx.Client,
        access_token: str | None = None,
    ) -> ApiResponse:
        """Send a GET and return the parsed response.

        ``access_token`` is a user token from the authorization-code flow. When
        given it is sent as the bearer token in place of the application token,
        and the request bypasses the cache.
        """
        plan = self._plan(region, path, params, access_token)
        raw = plan.cached()
        if raw is None:
            raw = self._send(plan, client)
        return raw.parse()

    async def execute_async(
        self,
        *,
        region: str,
        path: str,
        params: dict[str, Any],
        client: httpx.AsyncClient,
        access_token: str | None = None,
    ) -> ApiResponse:
        """Async twin of :meth:`execute`."""
        plan = self._plan(region, path, params, access_token)
        raw = plan.cached()
        if raw is None:
            raw = await self._coalesced_async(plan, client)
        return raw.parse()

    def _send(self, plan: _RequestPlan, client: httpx.Client) -> RawResponse:
        attempt = 0
        while True:
            try:
                response = self._attempt(plan, client)
            except httpx.TransportError as exc:
                # Timeouts, refused or dropped connections: no response at all.
                delay = plan.transport_retry_delay(attempt)
                if delay is None:
                    raise plan.network_error(exc) from exc
            else:
                delay = plan.retry_delay(response, attempt)
                if delay is None:
                    return plan.finish(response)
            time.sleep(delay)
            attempt += 1

    def _attempt(self, plan: _RequestPlan, client: httpx.Client) -> httpx.Response:
        """One request, plus a single re-auth if our own token was rejected."""
        token = plan.user_token or self._tokens.get_token(plan.region, client)
        response = client.get(plan.url, params=plan.params, headers=plan.headers(token), timeout=REQUEST_TIMEOUT)
        if plan.should_reauth(response):
            self._tokens.invalidate(token)
            token = self._tokens.get_token(plan.region, client)
            response = client.get(plan.url, params=plan.params, headers=plan.headers(token), timeout=REQUEST_TIMEOUT)
        return response

    async def _coalesced_async(self, plan: _RequestPlan, client: httpx.AsyncClient) -> RawResponse:
        if plan.cache is None:
            return await self._send_async(plan, client)

        # Cacheable and not yet cached: a fan-out over one resource would
        # otherwise send N identical requests, because every caller misses
        # before any of them stores. Share one in-flight request instead.
        key = plan.cache_key()
        leader = self._inflight.get(key)
        if leader is None:
            leader = asyncio.ensure_future(self._send_async(plan, client))
            self._inflight[key] = leader
            leader.add_done_callback(lambda _: self._inflight.pop(key, None))
        # Shielded: a caller that gets cancelled must not cancel the request
        # the other callers are waiting on.
        return await asyncio.shield(leader)

    async def _send_async(self, plan: _RequestPlan, client: httpx.AsyncClient) -> RawResponse:
        attempt = 0
        while True:
            try:
                response = await self._attempt_async(plan, client)
            except httpx.TransportError as exc:
                delay = plan.transport_retry_delay(attempt)
                if delay is None:
                    raise plan.network_error(exc) from exc
            else:
                delay = plan.retry_delay(response, attempt)
                if delay is None:
                    return plan.finish(response)
            await asyncio.sleep(delay)
            attempt += 1

    async def _attempt_async(self, plan: _RequestPlan, client: httpx.AsyncClient) -> httpx.Response:
        """One request, plus a single re-auth if our own token was rejected."""
        token = plan.user_token or await self._tokens.get_token_async(plan.region, client)
        response = await client.get(plan.url, params=plan.params, headers=plan.headers(token), timeout=REQUEST_TIMEOUT)
        if plan.should_reauth(response):
            self._tokens.invalidate(token)
            token = await self._tokens.get_token_async(plan.region, client)
            response = await client.get(
                plan.url, params=plan.params, headers=plan.headers(token), timeout=REQUEST_TIMEOUT
            )
        return response


def _is_retryable(status: int) -> bool:
    """A 429 or any 5xx is a transient failure worth retrying (GETs are idempotent)."""
    return status == 429 or 500 <= status < 600


def _retry_delay(response: httpx.Response, attempt: int) -> float:
    """Seconds to wait before the next attempt.

    A ``Retry-After`` (sent on 429) is authoritative — the server is telling us
    exactly when to come back, so we honor it. Otherwise we use full-jitter
    exponential backoff: ``random(0, min(cap, base * 2**attempt))``. The jitter
    spreads a fleet of concurrent callers out instead of having them all retry
    on the same beat (the thundering-herd problem).
    """
    retry_after = _parse_retry_after(response.headers.get("retry-after"))
    if retry_after is not None:
        return retry_after
    return _backoff(attempt)


def _backoff(attempt: int) -> float:
    return random.uniform(0, min(BACKOFF_CAP, BACKOFF_BASE * 2**attempt))


def _parse_retry_after(value: str | None) -> float | None:
    """Seconds from a ``Retry-After`` header, or ``None`` if absent or unreadable.

    The header is either a number of seconds or an HTTP-date (RFC 9110).
    """
    if value is None:
        return None
    try:
        seconds = float(value)
    except ValueError:
        try:
            when = parsedate_to_datetime(value)
        except ValueError:
            return None
        if when.tzinfo is None:
            when = when.replace(tzinfo=UTC)
        seconds = (when - datetime.now(UTC)).total_seconds()
    if not math.isfinite(seconds):
        return None
    return max(0.0, seconds)


def _base_url(region: str) -> str:
    return CN_BASE_URL if region == "cn" else BASE_URL.format(region=region)


def _decode(response: httpx.Response, url: str) -> RawResponse:
    """Turn an ``httpx.Response`` into :class:`RawResponse` or raise an error.

    Works for both sync and async — the body has already been read by the time
    a response object exists in either transport.
    """
    if response.status_code == 200:
        return RawResponse(response.content, dict(response.headers), 200)

    try:
        body = response.json()
    except ValueError:
        body = None

    status = response.status_code
    match status:
        case 400:
            raise BadRequestError("Bad request", status_code=400, request_url=url, response_data=body)
        case 403:
            raise ForbiddenError("Forbidden", status_code=403, request_url=url, response_data=body)
        case 404:
            raise NotFoundError("Not found", status_code=404, request_url=url, response_data=body)
        case 429:
            retry_after = _parse_retry_after(response.headers.get("Retry-After"))
            raise RateLimitError(
                "Rate limit exceeded",
                status_code=429,
                request_url=url,
                retry_after=math.ceil(retry_after) if retry_after is not None else None,
                response_data=body,
            )
        case _ if 500 <= status < 600:
            raise ServerError(f"Server error: {status}", status_code=status, request_url=url, response_data=body)
        case _:
            raise RequestError(f"Request failed: {status}", status_code=status, request_url=url, response_data=body)
