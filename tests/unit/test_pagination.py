"""iter_search / aiter_search walk search pages lazily and stop at the right place."""

from __future__ import annotations

from typing import Any

import httpx

from blizzardapi3 import BlizzardAPI, aiter_search, iter_search

PAGES = {
    1: [{"data": {"id": 1}}, {"data": {"id": 2}}],
    2: [{"data": {"id": 3}}, {"data": {"id": 4}}],
    3: [{"data": {"id": 5}}],
}


def _handler(seen: list[httpx.Request], page_count: int = 3):
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/token"):
            return httpx.Response(200, json={"access_token": "t", "expires_in": 86400})
        seen.append(request)
        page = int(request.url.params.get("_page", 1))
        body = {
            "page": page,
            "pageSize": 2,
            "maxPageSize": 100,
            "pageCount": page_count,
            "results": PAGES.get(page, []),
        }
        return httpx.Response(200, json=body)

    return handler


def _api(page_count: int = 3) -> tuple[BlizzardAPI, list[httpx.Request]]:
    seen: list[httpx.Request] = []
    api = BlizzardAPI("id", "secret", region="eu", locale="en_GB")
    api._sync_client = httpx.Client(transport=httpx.MockTransport(_handler(seen, page_count)))
    api._async_client = httpx.AsyncClient(transport=httpx.MockTransport(_handler(seen, page_count)))
    return api, seen


def _ids(results) -> list[int]:
    return [r["data"]["id"] for r in results]


def test_iter_search_reads_every_page_in_order():
    api, seen = _api()
    filters: dict[str, Any] = {"name.en_US": "sword"}
    results = list(iter_search(api.wow.game_data.search_item, orderby="id", **filters))

    assert _ids(results) == [1, 2, 3, 4, 5]
    assert [r.url.params["_page"] for r in seen] == ["1", "2", "3"]
    for request in seen:  # filters and client defaults travel with every page
        assert request.url.params["name.en_US"] == "sword"
        assert request.url.params["orderby"] == "id"
        assert request.url.params["namespace"] == "static-eu"


def test_iter_search_is_lazy():
    api, seen = _api()
    results = iter_search(api.wow.game_data.search_item)
    assert seen == [], "nothing is requested until the first result is asked for"
    assert next(results)["data"]["id"] == 1
    assert next(results)["data"]["id"] == 2
    assert len(seen) == 1, "page 2 is not fetched until page 1 is used up"


def test_iter_search_honors_max_pages_and_a_starting_page():
    api, seen = _api()
    assert _ids(iter_search(api.wow.game_data.search_item, max_pages=2)) == [1, 2, 3, 4]
    assert len(seen) == 2

    seen.clear()
    assert _ids(iter_search(api.wow.game_data.search_item, _page=2)) == [3, 4, 5]
    assert [r.url.params["_page"] for r in seen] == ["2", "3"]


def test_iter_search_stops_on_an_empty_page_even_if_page_count_says_more():
    api, seen = _api(page_count=99)
    assert _ids(iter_search(api.wow.game_data.search_item)) == [1, 2, 3, 4, 5]
    assert len(seen) == 4, "pages 1-3 plus the first empty one"


def test_iter_search_with_no_results():
    api, seen = _api()
    assert list(iter_search(api.wow.game_data.search_item, _page=7)) == []
    assert len(seen) == 1


async def test_aiter_search_reads_every_page():
    api, seen = _api()
    results = [hit async for hit in aiter_search(api.wow.game_data.search_item_async, orderby="id")]
    await api.aclose()

    assert _ids(results) == [1, 2, 3, 4, 5]
    assert [r.url.params["_page"] for r in seen] == ["1", "2", "3"]


async def test_aiter_search_honors_max_pages():
    api, seen = _api()
    results = [hit async for hit in aiter_search(api.wow.game_data.search_item_async, max_pages=1)]
    await api.aclose()
    assert _ids(results) == [1, 2]
    assert len(seen) == 1
