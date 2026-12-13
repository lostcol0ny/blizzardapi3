"""Walk every page of a search endpoint.

Search endpoints answer one page at a time (``page``, ``pageCount``,
``results``), so reading a whole result set means repeating the call with an
increasing ``_page`` until the last page. These helpers do that loop::

    for hit in iter_search(api.wow.game_data.search_item, **{"name.en_US": "sword"}):
        print(hit["data"]["id"])

    async for hit in aiter_search(api.wow.game_data.search_item_async, orderby="id"):
        ...

These follow the World of Warcraft search endpoints (``search_*`` under
``api.wow``), which page with ``_page`` and answer with ``results``. Hearthstone's
card search uses different names (``page``, ``cards``) and is not covered.

Pages are fetched lazily, one request per page, only as the loop reaches them —
stopping early costs nothing more.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Awaitable, Callable, Iterator, Mapping
from typing import Any


def _next_page(response: Mapping[str, Any], page: int, fetched: int, max_pages: int | None) -> int | None:
    """The page to fetch next, or ``None`` when ``response`` was the last one wanted."""
    if not response.get("results"):
        return None  # an empty page means there is nothing further, whatever pageCount says
    if max_pages is not None and fetched >= max_pages:
        return None
    current = response.get("page", page)
    if current >= response.get("pageCount", current):
        return None
    return current + 1


def iter_search(
    search: Callable[..., Mapping[str, Any]],
    /,
    *,
    max_pages: int | None = None,
    **params: Any,
) -> Iterator[dict[str, Any]]:
    """Yield every result of a search, fetching further pages as needed.

    Args:
        search: A sync search method, e.g. ``api.wow.game_data.search_item``.
        max_pages: Stop after this many pages. ``None`` (default) reads them all.
        **params: Passed to ``search`` on every call: ``region``, ``locale``,
            filters, ``orderby``, ``_pageSize``. ``_page`` sets the page to
            start from (default 1).
    """
    page: int | None = params.pop("_page", 1)
    fetched = 0
    while page is not None:
        response = search(**params, _page=page)
        fetched += 1
        yield from response.get("results") or []
        page = _next_page(response, page, fetched, max_pages)


async def aiter_search(
    search: Callable[..., Awaitable[Mapping[str, Any]]],
    /,
    *,
    max_pages: int | None = None,
    **params: Any,
) -> AsyncIterator[dict[str, Any]]:
    """Async twin of :func:`iter_search`; ``search`` is an ``*_async`` search method."""
    page: int | None = params.pop("_page", 1)
    fetched = 0
    while page is not None:
        response = await search(**params, _page=page)
        fetched += 1
        for result in response.get("results") or []:
            yield result
        page = _next_page(response, page, fetched, max_pages)
