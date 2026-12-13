"""The authorization-code helpers: URL, callback parsing, and the code exchange."""

from __future__ import annotations

from urllib.parse import parse_qs, urlsplit

import httpx
import pytest

from blizzardapi3 import (
    AuthenticationError,
    BlizzardAPI,
    InvalidCredentialsError,
    TokenError,
    UserToken,
    parse_callback,
)

REDIRECT = "https://example.com/callback"


def _api(handler, **kwargs) -> BlizzardAPI:
    api = BlizzardAPI("my-id", "my-secret", **kwargs)
    api._sync_client = httpx.Client(transport=httpx.MockTransport(handler))
    api._async_client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    return api


def _ok(request: httpx.Request) -> httpx.Response:
    return httpx.Response(
        200,
        json={"access_token": "user-tok", "token_type": "bearer", "expires_in": 86399, "scope": "wow.profile openid"},
    )


def test_authorization_url_carries_everything_battle_net_needs():
    api = BlizzardAPI("my-id", "my-secret", region="eu")
    request = api.authorization_url(REDIRECT, scopes=["wow.profile", "sc2.profile"])

    parts = urlsplit(request.url)
    query = {k: v[0] for k, v in parse_qs(parts.query).items()}
    assert f"{parts.scheme}://{parts.netloc}{parts.path}" == "https://eu.battle.net/oauth/authorize"
    assert query == {
        "client_id": "my-id",
        "redirect_uri": REDIRECT,
        "response_type": "code",
        "scope": "wow.profile sc2.profile",
        "state": request.state,
    }
    assert len(request.state) >= 24
    assert "my-secret" not in request.url


def test_authorization_url_state_is_fresh_each_time_unless_given():
    api = BlizzardAPI("my-id", "my-secret")
    assert api.authorization_url(REDIRECT).state != api.authorization_url(REDIRECT).state
    assert api.authorization_url(REDIRECT, state="fixed").state == "fixed"
    assert "scope=wow.profile+openid" in api.authorization_url(REDIRECT, scopes="wow.profile openid").url


def test_authorization_url_uses_the_china_host():
    api = BlizzardAPI("my-id", "my-secret")
    assert api.authorization_url(REDIRECT, region="cn").url.startswith("https://oauth.battlenet.com.cn/authorize?")


def test_parse_callback_returns_the_code_from_a_url_or_a_query_string():
    assert parse_callback(f"{REDIRECT}?code=abc&state=s1", expected_state="s1") == "abc"
    assert parse_callback("?code=abc&state=s1", expected_state="s1") == "abc"
    assert parse_callback("state=s1&code=abc", expected_state="s1") == "abc"


@pytest.mark.parametrize(
    ("callback", "match"),
    [
        (f"{REDIRECT}?code=abc&state=other", "state"),
        (f"{REDIRECT}?code=abc", "state"),
        (f"{REDIRECT}?state=s1", "no authorization code"),
        (f"{REDIRECT}?error=access_denied&error_description=User+said+no&state=s1", "User said no"),
    ],
)
def test_parse_callback_rejects_bad_callbacks(callback: str, match: str):
    with pytest.raises(AuthenticationError, match=match):
        parse_callback(callback, expected_state="s1")


def test_exchange_code_posts_the_grant_and_returns_a_user_token():
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return _ok(request)

    token = _api(handler).exchange_code("the-code", REDIRECT)

    request = seen[0]
    assert str(request.url) == "https://us.battle.net/oauth/token"
    assert request.headers["authorization"].startswith("Basic ")
    assert {k: v[0] for k, v in parse_qs(request.content.decode()).items()} == {
        "grant_type": "authorization_code",
        "code": "the-code",
        "redirect_uri": REDIRECT,
    }
    assert isinstance(token, UserToken)
    assert token.access_token == "user-tok"
    assert token.scopes == ("wow.profile", "openid")
    assert token.expires_in == 86399 and not token.is_expired
    assert "user-tok" not in repr(token), "the token must not leak through repr"


def test_exchanged_token_works_with_a_profile_endpoint_and_leaves_the_app_token_alone():
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if request.url.path.endswith("/token"):
            return _ok(request)
        return httpx.Response(200, json={"id": 1})

    api = _api(handler)
    token = api.exchange_code("the-code", REDIRECT)
    api.wow.profile.get_account_profile_summary(access_token=token.access_token)

    assert seen[-1].headers["authorization"] == "Bearer user-tok"
    assert not api.token_manager.is_valid(), "a user token is never stored as the application token"


def test_exchange_code_errors():
    def bad_code(request: httpx.Request) -> httpx.Response:
        return httpx.Response(400, json={"error": "invalid_grant", "error_description": "Invalid authorization code"})

    with pytest.raises(TokenError, match="Invalid authorization code") as excinfo:
        _api(bad_code).exchange_code("nope", REDIRECT)
    assert not isinstance(excinfo.value, InvalidCredentialsError)
    assert excinfo.value.status_code == 400

    def bad_client(request: httpx.Request) -> httpx.Response:
        return httpx.Response(401, json={"error": "invalid_client"})

    with pytest.raises(InvalidCredentialsError):
        _api(bad_client).exchange_code("code", REDIRECT)

    def not_json(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text="<html>")

    with pytest.raises(TokenError, match="no token"):
        _api(not_json).exchange_code("code", REDIRECT)


async def test_exchange_code_async():
    api = _api(_ok, region="kr")
    token = await api.exchange_code_async("the-code", REDIRECT)
    await api.aclose()
    assert token.access_token == "user-tok"
