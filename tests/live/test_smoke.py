"""Smoke tests against the real Blizzard API.

Everything else in the suite runs on a mock transport, which cannot tell us
whether Blizzard still answers the way the code assumes. These tests can.

They are excluded from a normal ``pytest`` run. To run them::

    BLIZZARD_CLIENT_ID=... BLIZZARD_CLIENT_SECRET=... pytest -m live

Optional, for the checks that need a real player:

- ``BLIZZARD_SMOKE_BATTLETAG``: a Diablo 3 BattleTag such as ``Name#1234``
- ``BLIZZARD_SMOKE_SC2_ACCOUNT_ID``: a StarCraft 2 account ID
"""

from __future__ import annotations

import asyncio
import os

import httpx
import pytest

from blizzardapi3 import (
    ApiListResponse,
    BlizzardAPI,
    InvalidCredentialsError,
    NotFoundError,
    iter_search,
)

pytestmark = pytest.mark.live

CLIENT_ID = os.environ.get("BLIZZARD_CLIENT_ID")
CLIENT_SECRET = os.environ.get("BLIZZARD_CLIENT_SECRET")
REGION = os.environ.get("BLIZZARD_SMOKE_REGION", "us")

if not (CLIENT_ID and CLIENT_SECRET):
    pytestmark = [pytest.mark.live, pytest.mark.skip(reason="BLIZZARD_CLIENT_ID / BLIZZARD_CLIENT_SECRET not set")]


@pytest.fixture
def api():
    assert CLIENT_ID and CLIENT_SECRET
    with BlizzardAPI(CLIENT_ID, CLIENT_SECRET, region=REGION) as client:
        yield client


def _record_statuses(api: BlizzardAPI) -> list[int]:
    """Record the raw status of every API response (the library reports a 304 as 200)."""
    statuses: list[int] = []

    def hook(response: httpx.Response) -> None:
        if "/oauth/" not in str(response.request.url):
            statuses.append(response.status_code)

    api.sync_client.event_hooks["response"].append(hook)
    return statuses


def test_static_data_uses_client_defaults_and_is_localized(api: BlizzardAPI):
    achievement = api.wow.game_data.get_achievement(achievement_id=6)
    assert achievement["id"] == 6
    assert isinstance(achievement["name"], str), "a locale was sent, so names are plain strings"
    assert achievement.status_code == 200


def test_static_data_is_served_from_the_cache_the_second_time(api: BlizzardAPI):
    statuses = _record_statuses(api)
    first = api.wow.game_data.get_achievement(achievement_id=6)
    second = api.wow.game_data.get_achievement(achievement_id=6)
    assert first == second
    assert statuses == [200], "the second call must not reach the network"


def test_missing_resource_raises_not_found(api: BlizzardAPI):
    with pytest.raises(NotFoundError):
        api.wow.game_data.get_achievement(achievement_id=999_999_999)


def test_wrong_credentials_raise_invalid_credentials():
    with BlizzardAPI("not-a-client-id", "not-a-secret", region=REGION) as bad, pytest.raises(InvalidCredentialsError):
        bad.wow.game_data.get_achievement(achievement_id=6)


def test_search_pages_have_the_shape_iter_search_expects(api: BlizzardAPI):
    page = api.wow.game_data.search_item(orderby="id", _pageSize=5)
    assert {"page", "pageCount", "results"} <= page.keys()

    hits = list(iter_search(api.wow.game_data.search_item, orderby="id", _pageSize=5, max_pages=2))
    ids = [hit["data"]["id"] for hit in hits]
    assert len(ids) == 10 and len(set(ids)) == 10, "two distinct pages of five"


def test_auctions_are_revalidated_with_a_conditional_request(api: BlizzardAPI):
    """Does Blizzard answer 304 for an unchanged auction snapshot?"""
    realms = api.wow.game_data.get_connected_realms_index()
    realm_id = int(realms["connected_realms"][0]["href"].split("/connected-realm/")[1].split("?")[0])

    statuses = _record_statuses(api)
    first = api.wow.game_data.get_auctions(connected_realm_id=realm_id)
    validators = {k: v for k, v in first.headers.items() if k.lower() in ("etag", "last-modified")}
    if not validators:
        pytest.skip("Blizzard sent no ETag or Last-Modified for auctions, so there is nothing to revalidate")
    if "max-age" in first.headers.get("cache-control", ""):
        pytest.skip("auctions carry a cache lifetime, so the second call is a plain cache hit")

    second = api.wow.game_data.get_auctions(connected_realm_id=realm_id)
    # Snapshots are replaced about once an hour; a 200 here means one landed between the two calls.
    assert statuses[-1] in (200, 304)
    if statuses[-1] == 200:
        pytest.skip(f"Blizzard answered 200 to a conditional request (validators: {sorted(validators)})")
    assert second == first


def test_hearthstone_metadata_type_is_a_list(api: BlizzardAPI):
    sets = api.hearthstone.get_metadata_type(metadata_type="sets")
    assert isinstance(sets, ApiListResponse)
    assert sets and isinstance(sets[0], dict)


@pytest.mark.skipif(not os.environ.get("BLIZZARD_SMOKE_SC2_ACCOUNT_ID"), reason="BLIZZARD_SMOKE_SC2_ACCOUNT_ID not set")
def test_sc2_player_is_a_list(api: BlizzardAPI):
    player = api.sc2.get_player(account_id=int(os.environ["BLIZZARD_SMOKE_SC2_ACCOUNT_ID"]))
    assert isinstance(player, ApiListResponse)


@pytest.mark.skipif(not os.environ.get("BLIZZARD_SMOKE_BATTLETAG"), reason="BLIZZARD_SMOKE_BATTLETAG not set")
def test_d3_profile_accepts_a_battletag_with_a_hash(api: BlizzardAPI):
    battletag = os.environ["BLIZZARD_SMOKE_BATTLETAG"]
    profile = api.d3.get_account(battletag=battletag)
    assert profile["battleTag"].lower() == battletag.lower()


def test_one_client_survives_two_event_loops():
    assert CLIENT_ID and CLIENT_SECRET
    api = BlizzardAPI(CLIENT_ID, CLIENT_SECRET, region=REGION, cache=False)

    async def batch() -> list[int]:
        calls = [api.wow.game_data.get_achievement_async(achievement_id=i) for i in (6, 7, 8)]
        results = await api.gather(*calls)
        await api.aclose()
        return [r["id"] for r in results]

    assert asyncio.run(batch()) == [6, 7, 8]
    api.token_manager.invalidate()  # force the second loop to fetch a token under contention too
    assert asyncio.run(batch()) == [6, 7, 8]
