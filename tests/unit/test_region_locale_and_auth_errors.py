"""Region/locale defaults and validation, and the errors raised for a 401."""

from __future__ import annotations

from collections.abc import Callable

import httpx
import pytest

from blizzardapi3 import (
    AuthenticationError,
    BlizzardAPI,
    InvalidCredentialsError,
    InvalidLocaleError,
    InvalidRegionError,
    Locale,
    Region,
    RequestError,
    TokenError,
    TokenExpiredError,
)
from blizzardapi3.types import parse_locale, parse_region

Handler = Callable[[httpx.Request], httpx.Response]


def _api(
    handler: Handler | None = None, *, token_status: int = 200, **kwargs
) -> tuple[BlizzardAPI, list[httpx.Request]]:
    seen: list[httpx.Request] = []

    def wrapped(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if request.url.path.endswith("/token"):
            if token_status != 200:
                return httpx.Response(token_status, json={"error": "invalid_client"})
            return httpx.Response(200, json={"access_token": "app-token", "expires_in": 86400})
        return handler(request) if handler else httpx.Response(200, json={"ok": True})

    api = BlizzardAPI("id", "secret", **kwargs)
    api._sync_client = httpx.Client(transport=httpx.MockTransport(wrapped))
    return api, seen


def _data(seen: list[httpx.Request]) -> httpx.Request:
    return [r for r in seen if not r.url.path.endswith("/token")][-1]


# ---------------------------------------------------------------------------
# Defaults
# ---------------------------------------------------------------------------


def test_endpoints_fall_back_to_the_constructor_region_and_locale():
    api, seen = _api(region="eu", locale="de_DE")
    api.wow.game_data.get_achievement(achievement_id=6)
    request = _data(seen)
    assert request.url.host == "eu.api.blizzard.com"
    assert request.url.params["namespace"] == "static-eu"
    assert request.url.params["locale"] == "de_DE"


def test_default_locale_follows_the_default_region_when_not_given():
    api, seen = _api(region="kr")
    api.wow.game_data.get_achievement(achievement_id=6)
    assert _data(seen).url.params["locale"] == "ko_KR"


def test_explicit_arguments_override_the_defaults():
    api, seen = _api(region="eu", locale="de_DE")
    api.wow.game_data.get_achievement(region="us", locale="es_MX", achievement_id=6)
    request = _data(seen)
    assert request.url.host == "us.api.blizzard.com"
    assert request.url.params["namespace"] == "static-us"
    assert request.url.params["locale"] == "es_MX"


def test_another_region_without_a_locale_uses_that_regions_locale():
    api, seen = _api(region="us", locale="en_US")
    api.wow.game_data.get_achievement(region="kr", achievement_id=6)
    assert _data(seen).url.params["locale"] == "ko_KR"


def test_a_locale_alone_keeps_the_default_region():
    api, seen = _api(region="eu")
    api.wow.game_data.get_achievement(locale="fr_FR", achievement_id=6)
    request = _data(seen)
    assert request.url.host == "eu.api.blizzard.com"
    assert request.url.params["locale"] == "fr_FR"


def test_defaults_reach_every_kind_of_endpoint_class():
    api, seen = _api(region="eu", locale="en_GB")
    api.d3.get_act_index()
    assert "namespace" not in _data(seen).url.params
    api.wow.classic_era.game_data.get_item(item_id=19019)
    assert _data(seen).url.params["namespace"] == "static-classic1x-eu"
    api.wow.profile.get_character_profile_summary(realm_slug="Ragnaros", character_name="Thrall")
    assert _data(seen).url.params["namespace"] == "profile-eu"
    assert {r.url.host for r in seen if not r.url.path.endswith("/token")} == {"eu.api.blizzard.com"}


async def test_defaults_apply_on_the_async_path():
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if request.url.path.endswith("/token"):
            return httpx.Response(200, json={"access_token": "t", "expires_in": 86400})
        return httpx.Response(200, json={"ok": True})

    api = BlizzardAPI("id", "secret", region="tw")
    api._async_client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    await api.wow.game_data.get_achievement_async(achievement_id=6)
    await api.aclose()
    assert seen[-1].url.host == "tw.api.blizzard.com"
    assert seen[-1].url.params["locale"] == "zh_TW"


# ---------------------------------------------------------------------------
# Validation
# ---------------------------------------------------------------------------


def test_unknown_region_is_rejected_before_any_request():
    api, seen = _api()
    with pytest.raises(InvalidRegionError) as excinfo:
        api.wow.game_data.get_achievement(region="narnia", locale="en_US", achievement_id=6)
    assert seen == []
    assert excinfo.value.invalid_value == "narnia"
    assert excinfo.value.valid_regions == ["us", "eu", "kr", "tw", "cn"]


def test_unknown_locale_is_rejected_before_any_request():
    api, seen = _api()
    with pytest.raises(InvalidLocaleError) as excinfo:
        api.wow.game_data.get_achievement(region="us", locale="xx_XX", achievement_id=6)
    assert seen == []
    assert excinfo.value.invalid_value == "xx_XX"
    assert "en_US" in (excinfo.value.valid_locales or [])


def test_constructor_rejects_unknown_region_and_locale():
    with pytest.raises(InvalidRegionError):
        BlizzardAPI("id", "secret", region="narnia")
    with pytest.raises(InvalidLocaleError):
        BlizzardAPI("id", "secret", locale="xx_XX")


def test_region_and_locale_accept_enums_and_forgive_case():
    assert parse_region("US") is Region.US
    assert parse_region(Region.EU) is Region.EU
    assert parse_locale("en_us") is Locale.EN_US
    assert parse_locale("en-GB") is Locale.EN_GB
    assert parse_locale(Locale.KO_KR) is Locale.KO_KR

    api, seen = _api()
    api.wow.game_data.get_achievement(region=Region.EU, locale="FR_fr", achievement_id=6)
    request = _data(seen)
    assert request.url.params["namespace"] == "static-eu"
    assert request.url.params["locale"] == "fr_FR"


# ---------------------------------------------------------------------------
# 401s
# ---------------------------------------------------------------------------


def test_rejected_user_token_raises_token_expired():
    api, seen = _api(lambda r: httpx.Response(401, json={"code": 401, "detail": "Unauthorized"}))
    with pytest.raises(TokenExpiredError) as excinfo:
        api.wow.profile.get_account_profile_summary(access_token="expired")

    assert isinstance(excinfo.value, AuthenticationError)
    assert not isinstance(excinfo.value, RequestError)
    assert excinfo.value.status_code == 401
    assert excinfo.value.response_data == {"code": 401, "detail": "Unauthorized"}
    assert len(seen) == 1, "a user token is not ours to refresh, so there is no retry and no token fetch"


def test_app_token_rejected_after_refresh_raises_authentication_error():
    api, seen = _api(lambda r: httpx.Response(401, json={}))
    with pytest.raises(AuthenticationError) as excinfo:
        api.wow.game_data.get_achievement(achievement_id=6)

    assert not isinstance(excinfo.value, TokenExpiredError)
    assert str(excinfo.value).startswith("AuthenticationError: ")
    data_calls = [r for r in seen if not r.url.path.endswith("/token")]
    assert len(data_calls) == 2, "one attempt, one retry with a fresh token"


@pytest.mark.parametrize("status", [400, 401])
def test_bad_client_credentials_raise_invalid_credentials(status):
    api, _ = _api(token_status=status)
    with pytest.raises(InvalidCredentialsError) as excinfo:
        api.wow.game_data.get_achievement(achievement_id=6)
    assert isinstance(excinfo.value, TokenError)
    assert excinfo.value.status_code == status
    assert excinfo.value.response_data == {"error": "invalid_client"}


def test_oauth_outage_is_a_plain_token_error():
    api, _ = _api(token_status=503)
    with pytest.raises(TokenError) as excinfo:
        api.wow.game_data.get_achievement(achievement_id=6)
    assert not isinstance(excinfo.value, InvalidCredentialsError)
