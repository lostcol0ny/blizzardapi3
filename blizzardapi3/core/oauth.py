"""The OAuth authorization-code flow, for endpoints that act on a player's behalf.

Application tokens (client credentials) are handled automatically by
:class:`~blizzardapi3.core.auth.TokenManager`. Endpoints that read a player's
own account need a *user* token instead, which the player grants through three
steps::

    request = api.authorization_url("https://example.com/callback", scopes=["wow.profile"])
    # 1. keep request.state in the player's session and send them to request.url
    # 2. Battle.net redirects back to the callback with ?code=...&state=...
    code = parse_callback(callback_url, expected_state=request.state)
    # 3. trade the code for a token
    token = api.exchange_code(code, "https://example.com/callback")

    api.wow.profile.get_account_profile_summary(access_token=token.access_token)

Nothing here stores the token: where a player's token lives (session, database,
keyring) is the application's decision.
"""

from __future__ import annotations

import secrets
import time
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any, NamedTuple
from urllib.parse import parse_qs, urlencode, urlsplit

import httpx

from ..exceptions import AuthenticationError, InvalidCredentialsError, TokenError
from .auth import TOKEN_TIMEOUT, _oauth_url, _safe_json


class AuthorizationRequest(NamedTuple):
    """Where to send the player, and the ``state`` value to expect back."""

    url: str
    state: str


@dataclass(frozen=True, slots=True)
class UserToken:
    """A player's access token from the authorization-code flow.

    The token and the raw response are left out of ``repr`` so that logging
    this object does not leak a credential.
    """

    access_token: str = field(repr=False)
    token_type: str
    expires_in: int
    #: Unix time at which the token stops working.
    expires_at: float
    scopes: tuple[str, ...]
    #: The token endpoint's full JSON answer.
    raw: dict[str, Any] = field(repr=False, compare=False)

    @property
    def is_expired(self) -> bool:
        return time.time() >= self.expires_at


def _authorize_url(region: str) -> str:
    # Same host as the token endpoint, so the two can never point at different realms.
    return _oauth_url(region).removesuffix("/token") + "/authorize"


def build_authorization_url(
    client_id: str,
    redirect_uri: str,
    scopes: Iterable[str],
    *,
    region: str = "us",
    state: str | None = None,
) -> AuthorizationRequest:
    """Build the URL a player visits to grant access.

    ``state`` is an unguessable value echoed back on the redirect; comparing it
    (see :func:`parse_callback`) is what stops a forged callback. One is
    generated when not given.
    """
    if isinstance(scopes, str):
        scopes = scopes.split()
    state = state or secrets.token_urlsafe(24)
    query = urlencode(
        {
            "client_id": client_id,
            "redirect_uri": redirect_uri,
            "response_type": "code",
            "scope": " ".join(scopes),
            "state": state,
        }
    )
    return AuthorizationRequest(f"{_authorize_url(region)}?{query}", state)


def parse_callback(callback: str, *, expected_state: str) -> str:
    """Pull the authorization code out of the redirect Battle.net sent back.

    ``callback`` is the full redirect URL or just its query string.

    Raises:
        AuthenticationError: If the player declined, the ``state`` does not
            match ``expected_state``, or there is no code.
    """
    query = urlsplit(callback).query if "://" in callback else callback.lstrip("?")
    params = {k: v[0] for k, v in parse_qs(query).items()}
    if "error" in params:
        detail = params.get("error_description") or params["error"]
        raise AuthenticationError(f"Authorization was not granted: {detail}", response_data=params)
    if not secrets.compare_digest(params.get("state", ""), expected_state):
        raise AuthenticationError("The state in the callback does not match the one sent; ignoring the callback")
    code = params.get("code")
    if not code:
        raise AuthenticationError("The callback carries no authorization code")
    return code


def _exchange_request(region: str, code: str, redirect_uri: str) -> tuple[str, dict[str, str]]:
    return _oauth_url(region), {"grant_type": "authorization_code", "code": code, "redirect_uri": redirect_uri}


def _user_token(response: httpx.Response, url: str) -> UserToken:
    data = _safe_json(response)
    if response.status_code == 401:
        raise InvalidCredentialsError(
            "Blizzard rejected the client ID / client secret",
            status_code=401,
            request_url=url,
            response_data=data,
        )
    if response.status_code != 200 or not data or "access_token" not in data:
        # 400 invalid_grant: the code is wrong, already used, expired, or was
        # issued for a different redirect URI.
        reason = (data or {}).get("error_description") or (data or {}).get("error") or "no token in the response"
        raise TokenError(
            f"Could not exchange the authorization code: {reason}",
            status_code=response.status_code,
            request_url=url,
            response_data=data,
        )
    expires_in = int(data.get("expires_in", 0))
    return UserToken(
        access_token=data["access_token"],
        token_type=data.get("token_type", "bearer"),
        expires_in=expires_in,
        expires_at=time.time() + expires_in,
        scopes=tuple(str(data.get("scope", "")).split()),
        raw=data,
    )


def exchange_code(
    client: httpx.Client, auth: httpx.Auth, code: str, redirect_uri: str, *, region: str = "us"
) -> UserToken:
    """Trade an authorization code for a :class:`UserToken`.

    ``redirect_uri`` must be the one the code was issued for.
    """
    url, data = _exchange_request(region, code, redirect_uri)
    return _user_token(client.post(url, auth=auth, data=data, timeout=TOKEN_TIMEOUT), url)


async def exchange_code_async(
    client: httpx.AsyncClient, auth: httpx.Auth, code: str, redirect_uri: str, *, region: str = "us"
) -> UserToken:
    """Async twin of :func:`exchange_code`."""
    url, data = _exchange_request(region, code, redirect_uri)
    return _user_token(await client.post(url, auth=auth, data=data, timeout=TOKEN_TIMEOUT), url)
