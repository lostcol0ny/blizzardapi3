"""Regression tests for bugs found by exercising the public facade end to end.

Every test drives ``BlizzardAPI`` through ``httpx.MockTransport`` — no network.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from email.utils import format_datetime

import httpx
import pytest

from blizzardapi3 import ApiListResponse, ApiResponse, BlizzardAPI, BlizzardAPIError, NetworkError, RateLimitError
from blizzardapi3.core import executor as executor_module
from blizzardapi3.core.executor import RETRY_AFTER_CAP, _parse_retry_after

Handler = Callable[[httpx.Request], httpx.Response]


def _token_or(handler: Handler, seen: list[httpx.Request]) -> Handler:
    """Answer OAuth token requests (naming the issuing host), delegate the rest."""

    def wrapped(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if request.url.path.endswith("/token"):
            return httpx.Response(200, json={"access_token": f"tok-{request.url.host}", "expires_in": 86400})
        return handler(request)

    return wrapped


def _api(handler: Handler, **kwargs) -> tuple[BlizzardAPI, list[httpx.Request]]:
    seen: list[httpx.Request] = []
    api = BlizzardAPI("id", "secret", **kwargs)
    api._sync_client = httpx.Client(transport=httpx.MockTransport(_token_or(handler, seen)))
    return api, seen


def _ok(_: httpx.Request) -> httpx.Response:
    return httpx.Response(200, json={"ok": True})


@pytest.fixture
def no_sleep(monkeypatch):
    """Record requested sleeps instead of waiting them out."""
    slept: list[float] = []
    monkeypatch.setattr(executor_module.time, "sleep", slept.append)
    return slept


# ---------------------------------------------------------------------------
# D3 BattleTag
# ---------------------------------------------------------------------------


def test_d3_battletag_hash_stays_in_the_path():
    api, seen = _api(_ok)
    api.d3.get_account(region="us", locale="en_US", battletag="Name#1234")
    url = seen[-1].url
    assert url.raw_path.split(b"?")[0] == b"/d3/profile/Name%231234/"
    assert url.fragment == ""


def test_d3_hero_path_keeps_the_battletag_whole():
    api, seen = _api(_ok)
    api.d3.get_hero(region="us", locale="en_US", battletag="Name#1234", hero_id=7)
    assert seen[-1].url.raw_path.split(b"?")[0] == b"/d3/profile/Name%231234/hero/7"


# ---------------------------------------------------------------------------
# China: own gateway, own token
# ---------------------------------------------------------------------------


def test_cn_requests_go_to_the_china_gateway():
    api, seen = _api(_ok)
    api.wow.game_data.get_achievement(region="cn", locale="zh_CN", achievement_id=6)
    assert [r.url.host for r in seen] == ["oauth.battlenet.com.cn", "gateway.battlenet.com.cn"]


def test_cn_and_global_tokens_are_kept_apart():
    api, seen = _api(_ok)
    api.wow.game_data.get_achievement(region="cn", locale="zh_CN", achievement_id=6)
    api.wow.game_data.get_achievement(region="us", locale="en_US", achievement_id=6)
    api.wow.game_data.get_achievement(region="cn", locale="zh_CN", achievement_id=7)
    api.wow.game_data.get_achievement(region="eu", locale="en_GB", achievement_id=6)

    data_calls = [r for r in seen if not r.url.path.endswith("/token")]
    assert [r.headers["authorization"] for r in data_calls] == [
        "Bearer tok-oauth.battlenet.com.cn",
        "Bearer tok-us.battle.net",
        "Bearer tok-oauth.battlenet.com.cn",
        "Bearer tok-us.battle.net",  # eu reuses the global token
    ]
    assert sum(r.url.path.endswith("/token") for r in seen) == 2


# ---------------------------------------------------------------------------
# Transport failures
# ---------------------------------------------------------------------------


def test_transport_error_is_retried_then_wrapped(no_sleep):
    attempts = 0

    def boom(request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        raise httpx.ConnectTimeout("timed out", request=request)

    api, _ = _api(boom, max_retries=2)
    with pytest.raises(NetworkError) as excinfo:
        api.wow.game_data.get_achievement(region="us", locale="en_US", achievement_id=6)

    assert attempts == 3
    assert len(no_sleep) == 2
    assert isinstance(excinfo.value, BlizzardAPIError)
    assert isinstance(excinfo.value.__cause__, httpx.ConnectTimeout)
    assert excinfo.value.request_url == "https://us.api.blizzard.com/data/wow/achievement/6"


def test_transport_error_recovers_on_a_later_attempt(no_sleep):
    attempts = 0

    def flaky(request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            raise httpx.ReadError("connection reset", request=request)
        return _ok(request)

    api, _ = _api(flaky)
    assert api.wow.game_data.get_achievement(region="us", locale="en_US", achievement_id=6) == {"ok": True}
    assert attempts == 2


def test_transport_error_is_not_retried_when_retries_are_off(no_sleep):
    attempts = 0

    def boom(request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        raise httpx.ConnectError("refused", request=request)

    api, _ = _api(boom, max_retries=0)
    with pytest.raises(NetworkError):
        api.wow.game_data.get_achievement(region="us", locale="en_US", achievement_id=6)
    assert attempts == 1
    assert no_sleep == []


async def test_transport_error_is_wrapped_on_the_async_path(monkeypatch):
    async def instant(_: float) -> None:
        return None

    monkeypatch.setattr(executor_module.asyncio, "sleep", instant)

    def boom(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/token"):
            return httpx.Response(200, json={"access_token": "t", "expires_in": 86400})
        raise httpx.ConnectTimeout("timed out", request=request)

    api = BlizzardAPI("id", "secret")
    api._async_client = httpx.AsyncClient(transport=httpx.MockTransport(boom))
    with pytest.raises(NetworkError):
        await api.wow.game_data.get_achievement_async(region="us", locale="en_US", achievement_id=6)
    await api.aclose()


# ---------------------------------------------------------------------------
# Retry-After
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(("header", "expected"), [("0.5", 1), ("7", 7), ("0", 0)])
def test_rate_limit_error_survives_any_numeric_retry_after(header, expected):
    api, _ = _api(lambda r: httpx.Response(429, headers={"Retry-After": header}, json={}), max_retries=0)
    with pytest.raises(RateLimitError) as excinfo:
        api.wow.game_data.get_achievement(region="us", locale="en_US", achievement_id=6)
    assert excinfo.value.retry_after == expected


def test_rate_limit_error_survives_an_http_date_retry_after():
    when = format_datetime(datetime.now(UTC) + timedelta(seconds=30), usegmt=True)
    api, _ = _api(lambda r: httpx.Response(429, headers={"Retry-After": when}, json={}), max_retries=0)
    with pytest.raises(RateLimitError) as excinfo:
        api.wow.game_data.get_achievement(region="us", locale="en_US", achievement_id=6)
    assert 25 <= (excinfo.value.retry_after or 0) <= 31


def test_rate_limit_error_survives_a_garbage_retry_after():
    api, _ = _api(lambda r: httpx.Response(429, headers={"Retry-After": "soon"}, json={}), max_retries=0)
    with pytest.raises(RateLimitError) as excinfo:
        api.wow.game_data.get_achievement(region="us", locale="en_US", achievement_id=6)
    assert excinfo.value.retry_after is None


def test_parse_retry_after():
    assert _parse_retry_after(None) is None
    assert _parse_retry_after("2.5") == 2.5
    assert _parse_retry_after("-3") == 0.0
    assert _parse_retry_after("nan") is None
    assert _parse_retry_after("Wed, 21 Oct 2015 07:28:00 GMT") == 0.0  # in the past


def test_retry_after_beyond_the_cap_is_raised_not_slept(no_sleep):
    calls = 0

    def limited(_: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(429, headers={"Retry-After": str(int(RETRY_AFTER_CAP) + 3540)}, json={})

    api, _ = _api(limited)
    with pytest.raises(RateLimitError) as excinfo:
        api.wow.game_data.get_achievement(region="us", locale="en_US", achievement_id=6)
    assert calls == 1
    assert no_sleep == []
    assert excinfo.value.retry_after == int(RETRY_AFTER_CAP) + 3540


def test_retry_after_within_the_cap_is_still_honored(no_sleep):
    calls = 0

    def limited_once(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(429, headers={"Retry-After": "3"}, json={}) if calls == 1 else _ok(request)

    api, _ = _api(limited_once)
    api.wow.game_data.get_achievement(region="us", locale="en_US", achievement_id=6)
    assert no_sleep == [3.0]


# ---------------------------------------------------------------------------
# Top-level JSON arrays
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "body",
    [
        [{"name": "x", "profileId": 1}],  # two-key objects: dict() would turn this into {"name": "profileId"}
        [{"a": 1, "b": 2, "c": 3}],
        [1, 2, 3],
        [],
    ],
)
def test_array_response_comes_back_as_a_list(body):
    api, _ = _api(lambda r: httpx.Response(200, json=body, headers={"X-Test": "1"}))
    result = api.sc2.get_player(region="us", locale="en_US", account_id=1)
    assert isinstance(result, ApiListResponse)
    assert list(result) == body
    assert result.status_code == 200
    assert result.headers["x-test"] == "1"


def test_object_response_is_still_an_api_response():
    api, _ = _api(_ok)
    result = api.sc2.get_player(region="us", locale="en_US", account_id=1)
    assert type(result) is ApiResponse


def test_cached_array_response_is_not_shared_between_callers():
    api, seen = _api(lambda r: httpx.Response(200, json=[{"id": 1}], headers={"Cache-Control": "public, max-age=60"}))
    first = api.sc2.get_player(region="us", locale="en_US", account_id=1)
    first.append("mutated")  # type: ignore[attr-defined]
    second = api.sc2.get_player(region="us", locale="en_US", account_id=1)
    assert list(second) == [{"id": 1}]
    assert sum(not r.url.path.endswith("/token") for r in seen) == 1


# ---------------------------------------------------------------------------
# One client, several event loops
# ---------------------------------------------------------------------------


def test_client_survives_reuse_across_event_loops():
    """A cold token plus concurrent callers makes them queue on the token lock."""

    async def handler(request: httpx.Request) -> httpx.Response:
        await asyncio.sleep(0.01)  # really suspend, so callers contend
        if request.url.path.endswith("/token"):
            return httpx.Response(200, json={"access_token": "t", "expires_in": 86400})
        return httpx.Response(200, json={"ok": True}, headers={"Cache-Control": "public, max-age=60"})

    api = BlizzardAPI("id", "secret")

    async def burst(start: int) -> list[ApiResponse]:
        api._async_client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
        api.token_manager.invalidate()
        try:
            return await asyncio.wait_for(
                asyncio.gather(
                    *(
                        api.wow.game_data.get_achievement_async(region="us", locale="en_US", achievement_id=start + i)
                        for i in range(5)
                    )
                ),
                timeout=5,
            )
        finally:
            await api.aclose()

    assert len(asyncio.run(burst(100))) == 5
    assert len(asyncio.run(burst(200))) == 5


def test_array_endpoints_are_annotated_as_lists():
    import inspect

    from blizzardapi3.api.hearthstone import HearthstoneAPI
    from blizzardapi3.api.sc2 import SC2API

    for method in (
        SC2API.get_player,
        SC2API.get_player_async,
        HearthstoneAPI.get_metadata_type,
        HearthstoneAPI.get_metadata_type_async,
    ):
        assert inspect.signature(method).return_annotation == "ApiListResponse", method.__qualname__
