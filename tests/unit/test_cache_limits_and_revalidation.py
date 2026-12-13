"""The cache's byte budget, and conditional requests for stale entries."""

from __future__ import annotations

import time
from collections.abc import Callable

import httpx

from blizzardapi3 import BlizzardAPI
from blizzardapi3.core.cache import ResponseCache, _make_key
from blizzardapi3.core.response import RawResponse

DAY = {"cache-control": "public, max-age=86400"}
MODIFIED = "Wed, 09 Dec 2026 10:00:00 GMT"


def _raw(size: int, headers: dict[str, str] | None = None) -> RawResponse:
    return RawResponse(b"x" * size, dict(DAY if headers is None else headers), 200)


def _expire(cache: ResponseCache, path: str) -> None:
    key = _make_key("us", path, {})
    raw, _ = cache._store[key]
    cache._store[key] = (raw, time.monotonic() - 1)


# ---------------------------------------------------------------------------
# Byte budget
# ---------------------------------------------------------------------------


def test_byte_budget_evicts_least_recently_used():
    cache = ResponseCache(max_bytes=100)
    cache.store("us", "/a", {}, _raw(40))
    cache.store("us", "/b", {}, _raw(40))
    assert cache.get("us", "/a", {}) is not None  # /a is now the most recently used
    cache.store("us", "/c", {}, _raw(40))

    assert cache.get("us", "/b", {}) is None
    assert cache.get("us", "/a", {}) is not None
    assert cache.get("us", "/c", {}) is not None
    assert cache.size_bytes == 80
    assert len(cache) == 2


def test_response_larger_than_the_budget_is_not_stored_and_evicts_nothing():
    cache = ResponseCache(max_bytes=100)
    cache.store("us", "/small", {}, _raw(60))
    cache.store("us", "/huge", {}, _raw(101))

    assert cache.get("us", "/huge", {}) is None
    assert cache.get("us", "/small", {}) is not None
    assert cache.size_bytes == 60


def test_replacing_an_entry_does_not_double_count_it():
    cache = ResponseCache(max_bytes=100)
    cache.store("us", "/a", {}, _raw(60))
    cache.store("us", "/a", {}, _raw(70))
    assert cache.size_bytes == 70
    assert len(cache) == 1


def test_expiry_and_clear_release_their_bytes():
    cache = ResponseCache(max_bytes=100)
    cache.store("us", "/a", {}, _raw(60))  # no validator, so it is dropped once expired
    _expire(cache, "/a")
    assert cache.get("us", "/a", {}) is None
    assert cache.size_bytes == 0

    cache.store("us", "/b", {}, _raw(60))
    cache.clear()
    assert cache.size_bytes == 0 and len(cache) == 0


def test_facade_passes_the_byte_budget_through():
    api = BlizzardAPI("id", "secret", cache_max_bytes=1234)
    assert api.cache is not None
    assert api.cache._max_bytes == 1234


# ---------------------------------------------------------------------------
# What is kept for revalidation
# ---------------------------------------------------------------------------


def test_stale_entry_with_a_validator_is_kept_but_never_served_fresh():
    cache = ResponseCache()
    cache.store("us", "/a", {}, _raw(10, {**DAY, "etag": '"v1"'}))
    assert cache.get_stale("us", "/a", {}) is None, "still fresh, so nothing to revalidate"
    _expire(cache, "/a")

    assert cache.get("us", "/a", {}) is None
    stale = cache.get_stale("us", "/a", {})
    assert stale is not None and stale.headers["etag"] == '"v1"'


def test_validator_without_a_lifetime_is_stored_for_revalidation_only():
    cache = ResponseCache()
    cache.store("us", "/a", {}, _raw(10, {"last-modified": MODIFIED}))
    assert cache.get("us", "/a", {}) is None
    assert cache.get_stale("us", "/a", {}) is not None


def test_no_cache_is_revalidated_but_no_store_and_private_are_never_kept():
    cache = ResponseCache()
    cache.store("us", "/nc", {}, _raw(10, {"cache-control": "no-cache", "etag": '"v1"'}))
    cache.store("us", "/ns", {}, _raw(10, {"cache-control": "no-store", "etag": '"v1"'}))
    cache.store("us", "/pr", {}, _raw(10, {"cache-control": "private, max-age=60", "etag": '"v1"'}))

    assert cache.get_stale("us", "/nc", {}) is not None
    assert cache.get_stale("us", "/ns", {}) is None
    assert cache.get_stale("us", "/pr", {}) is None
    assert len(cache) == 1


def test_revalidation_can_be_turned_off():
    cache = ResponseCache(revalidate=False)
    cache.store("us", "/a", {}, _raw(10, {"last-modified": MODIFIED}))
    assert len(cache) == 0
    cache.store("us", "/b", {}, _raw(10, {**DAY, "etag": '"v1"'}))
    _expire(cache, "/b")
    assert cache.get("us", "/b", {}) is None
    assert len(cache) == 0


# ---------------------------------------------------------------------------
# Conditional requests end to end
# ---------------------------------------------------------------------------

Handler = Callable[[httpx.Request], httpx.Response]


def _api(handler: Handler, **kwargs) -> tuple[BlizzardAPI, list[httpx.Request]]:
    seen: list[httpx.Request] = []

    def wrapped(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/token"):
            return httpx.Response(200, json={"access_token": "t", "expires_in": 86400})
        seen.append(request)
        return handler(request)

    api = BlizzardAPI("id", "secret", **kwargs)
    api._sync_client = httpx.Client(transport=httpx.MockTransport(wrapped))
    return api, seen


def _auctions(api: BlizzardAPI):
    return api.wow.game_data.get_auctions(connected_realm_id=1)


def test_unchanged_resource_is_revalidated_with_a_304_and_reuses_the_body():
    def handler(request: httpx.Request) -> httpx.Response:
        if request.headers.get("if-modified-since") == MODIFIED:
            return httpx.Response(304, headers={"Last-Modified": MODIFIED, "Date": "later"})
        return httpx.Response(200, json={"auctions": [1, 2, 3]}, headers={"Last-Modified": MODIFIED, "Date": "first"})

    api, seen = _api(handler)
    first = _auctions(api)
    second = _auctions(api)

    assert first == second == {"auctions": [1, 2, 3]}
    assert "if-modified-since" not in seen[0].headers
    assert seen[1].headers["if-modified-since"] == MODIFIED
    assert second.status_code == 200
    assert second.headers["date"] == "later", "metadata comes from the 304"
    assert second.headers["content-type"] == "application/json", "body headers stay with the stored body"
    assert len(seen) == 2


def test_changed_resource_replaces_the_stored_body():
    version = {"n": 1}

    def handler(request: httpx.Request) -> httpx.Response:
        etag = f'"v{version["n"]}"'
        if request.headers.get("if-none-match") == etag:
            return httpx.Response(304, headers={"ETag": etag})
        return httpx.Response(200, json={"version": version["n"]}, headers={"ETag": etag})

    api, seen = _api(handler)
    assert _auctions(api) == {"version": 1}
    version["n"] = 2
    assert _auctions(api) == {"version": 2}
    assert seen[1].headers["if-none-match"] == '"v1"'
    assert _auctions(api) == {"version": 2}
    assert seen[2].headers["if-none-match"] == '"v2"'


def test_a_304_restarts_the_lifetime_so_the_next_call_skips_the_network():
    def handler(request: httpx.Request) -> httpx.Response:
        headers = {"ETag": '"v1"', "Cache-Control": "public, max-age=60"}
        if request.headers.get("if-none-match") == '"v1"':
            return httpx.Response(304, headers=headers)
        return httpx.Response(200, json={"ok": True}, headers=headers)

    api, seen = _api(handler)
    _auctions(api)
    assert api.cache is not None
    key = next(iter(api.cache._store))
    raw, _ = api.cache._store[key]
    api.cache._store[key] = (raw, time.monotonic() - 1)

    _auctions(api)  # stale: revalidated with a 304
    _auctions(api)  # fresh again: served from memory
    assert len(seen) == 2
    assert seen[1].headers["if-none-match"] == '"v1"'


def test_user_token_requests_are_never_conditional():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"ok": True}, headers={"ETag": '"v1"'})

    api, seen = _api(handler)
    for _ in range(2):
        api.wow.profile.get_account_profile_summary(access_token="user-token")
    assert all("if-none-match" not in r.headers for r in seen)
    assert api.cache is not None and len(api.cache) == 0


def test_cache_off_sends_no_conditional_requests():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"ok": True}, headers={"ETag": '"v1"'})

    api, seen = _api(handler, cache=False)
    _auctions(api)
    _auctions(api)
    assert all("if-none-match" not in r.headers for r in seen)


async def test_async_path_revalidates_too():
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/token"):
            return httpx.Response(200, json={"access_token": "t", "expires_in": 86400})
        seen.append(request)
        if request.headers.get("if-none-match") == '"v1"':
            return httpx.Response(304, headers={"ETag": '"v1"'})
        return httpx.Response(200, json={"ok": True}, headers={"ETag": '"v1"'})

    api = BlizzardAPI("id", "secret")
    api._async_client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    first = await api.wow.game_data.get_auctions_async(connected_realm_id=1)
    second = await api.wow.game_data.get_auctions_async(connected_realm_id=1)
    await api.aclose()

    assert first == second == {"ok": True}
    assert seen[1].headers["if-none-match"] == '"v1"'
