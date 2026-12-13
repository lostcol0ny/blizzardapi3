# blizzardapi3

A modern Python wrapper for the Blizzard API with full async support, response caching, automatic retries, and comprehensive error handling.

## Table of Contents

- [Features](#features)
- [Installation](#installation)
- [Quick Start](#quick-start)
- [Configuration](#configuration)
- [Accessing Response Headers](#accessing-response-headers)
- [Using Search Endpoints](#using-search-endpoints)
- [Error Handling](#error-handling)
- [User Authorization](#user-authorization)
- [Comprehensive Examples](#comprehensive-examples)
- [Supported Games](#supported-games)
- [Documentation](#documentation)
- [Development](#development)
- [Architecture](#architecture)

## Features

- 🚀 **Async/Await Support** - First-class async support with both sync and async methods
- 🔒 **Type Hints** - Ships `py.typed`; every endpoint has a typed signature, and responses are plain dicts
- 📝 **Explicit Endpoints** - Every endpoint is a real method, so autocomplete and go-to-definition just work
- 🎯 **Better Errors** - Specific exception types with detailed context
- ⚡ **Response Caching** - On by default; honors `Cache-Control` so repeat calls skip the network, and revalidates stale data with conditional requests
- 🔁 **Automatic Retries** - Transient 429/5xx failures retried with `Retry-After` and full-jitter backoff
- 🧵 **Concurrent Fan-Out** - `api.gather()` runs many async calls with a bounded concurrency cap
- 🔑 **User Authorization** - Helpers for the OAuth authorization-code flow that user endpoints need
- 📄 **Search Pagination** - `iter_search()` walks every page of a search for you
- 📊 **Response Headers** - Access HTTP headers for caching, rate limits, and metadata
- 🎮 **Complete Coverage** - Supports WoW, Diablo 3, Hearthstone, and StarCraft 2

## Installation

```bash
pip install blizzardapi3
```

> **Version stability:** blizzardapi3 is under active development and is not yet considered stable. Breaking changes may land between minor versions as internal patterns are refined. For production use, pin to an exact version and review the [release notes](https://github.com/lostcol0ny/blizzardapi3/releases) before upgrading:
>
> ```bash
> pip install blizzardapi3==5.0.0
> ```

## Quick Start

### Synchronous Usage

```python
from blizzardapi3 import BlizzardAPI

# Use context manager for proper cleanup
with BlizzardAPI(client_id="your_id", client_secret="your_secret") as api:
    # Get WoW achievement
    achievement = api.wow.game_data.get_achievement(
        region="us",
        locale="en_US",
        achievement_id=6
    )
    print(achievement["name"])  # localized by the locale you asked for
```

### Asynchronous Usage

```python
import asyncio
from blizzardapi3 import BlizzardAPI

async def main():
    async with BlizzardAPI(client_id="your_id", client_secret="your_secret") as api:
        # Async methods end with _async
        achievement = await api.wow.game_data.get_achievement_async(
            region="us",
            locale="en_US",
            achievement_id=6
        )
        print(achievement["name"])

asyncio.run(main())
```

## Configuration

`BlizzardAPI` accepts a few keyword options that tune caching and reliability. All are optional and chosen so the defaults are safe for most users.

```python
api = BlizzardAPI(
    client_id="your_id",
    client_secret="your_secret",
    cache=True,        # response cache (default on)
    cache_ttl=None,    # seconds to cache responses that send no Cache-Control
    max_retries=2,     # automatic retries on transient failures
    region="us",       # default region for calls that do not pass one
    locale=None,       # default locale; None picks the region's first locale
    cache_max_bytes=64 * 1024 * 1024,  # upper bound on cached response bodies
)
```

| Option | Default | Behavior |
| --- | --- | --- |
| `cache` | `True` | Caches responses according to their `Cache-Control` header. Static game data (`max-age=86400`) is served from memory until it expires; profile data, which sends no cache directive, is not cached. Set `cache=False` to disable. |
| `cache_ttl` | `None` | Caches responses that carry *no* `Cache-Control` (e.g. character profiles) for this many seconds — a deliberate staleness-for-speed trade you opt into. A server `no-store` / `private` is always honored regardless. |
| `cache_max_bytes` | 64 MiB | Caps the total size of cached response bodies. Least-recently-used entries are evicted to stay under it, and a single response larger than the cap is not cached. |
| `max_retries` | `2` | Bounds automatic retries on transient failures: HTTP 429 and 5xx, plus timeouts and connection errors. Honors `Retry-After` and otherwise backs off with full jitter. A `Retry-After` longer than 60 seconds is not waited out; `RateLimitError` is raised with `retry_after` set so you can decide. Set to `0` to disable and surface the error immediately. |
| `region` | `"us"` | Region used when a call does not pass `region=`. |
| `locale` | `None` | Locale used when a call does not pass `locale=`. `None` means the first locale of the region (`en_US` for `us`, `en_GB` for `eu`, `ko_KR` for `kr`, ...). |

### Default Region and Locale

`region` and `locale` are optional on every endpoint. Set them once on the client and leave them off the calls:

```python
with BlizzardAPI(client_id, client_secret, region="eu", locale="de_DE") as api:
    achievement = api.wow.game_data.get_achievement(achievement_id=6)        # eu, de_DE
    korean = api.wow.game_data.get_achievement(region="kr", achievement_id=6)  # kr, ko_KR
```

A call that names a different region without a locale gets that region's first locale. Region and locale strings are checked before any request is sent: an unknown value raises `InvalidRegionError` or `InvalidLocaleError`.

### Conditional Requests

When a cached response has expired but carries an `ETag` or `Last-Modified`, the next call sends `If-None-Match` / `If-Modified-Since`. If the server answers `304 Not Modified`, the stored body is reused and nothing is downloaded again. The same happens for responses that have a validator but no cache lifetime: they are kept only for revalidation and are never returned without asking the server first. This makes polling large, slow-changing resources such as auction house snapshots cheap. Responses marked `no-store` or `private`, and calls made with a user `access_token`, are never stored.

## Accessing Response Headers

All API responses include HTTP headers that provide useful metadata. The response object behaves like a dict for data access while also exposing headers:

```python
from blizzardapi3 import BlizzardAPI

with BlizzardAPI(client_id, client_secret) as api:
    result = api.wow.game_data.get_achievement(
        region="us",
        locale="en_US",
        achievement_id=6
    )

    # Access data (unchanged - full backwards compatibility)
    print(result["name"])
    print(result.get("points"))

    # Access response headers
    print(result.headers.get("Last-Modified"))
    print(result.headers.get("Cache-Control"))
    print(result.status_code)

    # List all headers
    for name, value in result.headers.items():
        print(f"{name}: {value}")
```

### Useful Headers

| Header | Description |
|--------|-------------|
| `Last-Modified` | When the data was last updated by Blizzard |
| `Cache-Control` | Caching policy (e.g., `max-age=86400` = 24 hours) |
| `Battlenet-Namespace` | The namespace/version of the data |
| `blizzard-token-expires` | When the OAuth token expires |

## Using Search Endpoints

blizzardapi3 provides search functionality for various game resources. Search methods accept flexible keyword arguments for filtering and pagination.

### Basic Search

```python
from blizzardapi3 import BlizzardAPI, Region, Locale

with BlizzardAPI(client_id, client_secret) as api:
    # Search for decor items containing "wall"
    results = api.wow.game_data.search_decor(
        region=Region.US,
        locale=Locale.EN_US,
        **{"name.en_US": "wall"}
    )

    print(f"Found {len(results['results'])} items")
    for item in results['results']:
        data = item['data']
        print(f"{data['name']['en_US']} (ID: {data['id']})")
```

### Pagination and Ordering

```python
with BlizzardAPI(client_id, client_secret) as api:
    # Get first page, ordered by ID
    results = api.wow.game_data.search_decor(
        region=Region.US,
        locale=Locale.EN_US,
        orderby="id",
        _page=1
    )

    print(f"Page {results['page']} of {results['pageCount']}")
    print(f"Results per page: {results['pageSize']}")
```

### Reading Every Page

`iter_search` (and `aiter_search` for async) repeats a search with an increasing `_page` until the last page and yields each result. Pages are fetched lazily, one request per page:

```python
from blizzardapi3 import BlizzardAPI, aiter_search, iter_search

with BlizzardAPI(client_id, client_secret) as api:
    for hit in iter_search(api.wow.game_data.search_item, orderby="id", **{"name.en_US": "sword"}):
        print(hit["data"]["id"])

    # Stop after three pages
    first_pages = list(iter_search(api.wow.game_data.search_decor, max_pages=3))

async with BlizzardAPI(client_id, client_secret) as api:
    async for hit in aiter_search(api.wow.game_data.search_mount_async):
        print(hit["data"]["id"])
```

These helpers cover the World of Warcraft `search_*` endpoints. Hearthstone's card search pages with different field names and is not covered.

### Advanced Filtering

Search endpoints support locale-specific filtering using dot notation:

```python
with BlizzardAPI(client_id, client_secret) as api:
    # Search with multiple filters
    results = api.wow.game_data.search_decor(
        region=Region.US,
        locale=Locale.EN_US,
        **{
            "name.en_US": "mirror",
            "orderby": "id:desc",
            "_page": 1
        }
    )
```

### Available Search Methods

#### World of Warcraft Game Data

- `search_azerite_essence()` - Search azerite essences
- `search_covenant()` - Search covenants
- `search_creature()` - Search creatures
- `search_decor()` - Search housing decor items
- `search_item()` - Search items
- `search_media()` - Search media assets
- `search_mount()` - Search mounts
- `search_pet()` - Search battle pets
- `search_profession()` - Search professions
- `search_spell()` - Search spells

### Common Search Parameters

| Parameter       | Description              | Example              |
| --------------- | ------------------------ | -------------------- |
| `name.{locale}` | Filter by localized name | `name.en_US: "wall"` |
| `orderby`       | Sort results             | `"id"`, `"id:desc"`  |
| `_page`         | Page number (1-indexed)  | `1`, `2`, `3`        |

### Search Response Structure

```python
{
    "page": 1,
    "pageSize": 100,
    "maxPageSize": 100,
    "pageCount": 10,
    "results": [
        {
            "key": {"href": "..."},
            "data": {
                "id": 534,
                "name": {"en_US": "Plain Interior Wall"},
                # ... additional fields
            }
        }
    ]
}
```

## Error Handling

```python
from blizzardapi3 import BlizzardAPI
from blizzardapi3.exceptions import NotFoundError, RateLimitError

with BlizzardAPI(client_id, client_secret) as api:
    try:
        data = api.wow.game_data.get_achievement(
            region="us",
            locale="en_US",
            achievement_id=999999
        )
    except NotFoundError:
        print("Achievement not found")
    except RateLimitError as e:
        print(f"Rate limited. Retry after {e.retry_after} seconds")
```

Every exception derives from `BlizzardAPIError`, so one `except BlizzardAPIError` catches anything the library raises:

| Exception | Raised when |
| --- | --- |
| `BadRequestError`, `ForbiddenError`, `NotFoundError`, `ServerError` | The API answered 400, 403, 404, or 5xx. All are `RequestError`s. |
| `RateLimitError` | The API answered 429 and retries ran out, or it asked for a wait longer than 60 seconds. `retry_after` holds the wait in seconds when the server gave one. |
| `NetworkError` | The request never got a response (timeout, connection failure) after all retries. The underlying `httpx` error is the `__cause__`. A `RequestError`. |
| `TokenExpiredError` | A call made with a user `access_token` was answered 401: the token has expired or been revoked. |
| `AuthenticationError` | The application token was rejected even after it was refreshed. Base class of the token errors. |
| `InvalidCredentialsError` | The OAuth service rejected the client ID / client secret. A `TokenError`. |
| `TokenError` | Fetching an application token failed for another reason, such as an OAuth outage. |
| `InvalidRegionError`, `InvalidLocaleError` | A `region` or `locale` value is not one Blizzard serves. Raised before any request is sent. |

A few endpoints answer with a JSON array instead of an object. Those return an `ApiListResponse`, a `list` with the same `.headers` and `.status_code` attributes as `ApiResponse`.

## User Authorization

Endpoints that read a player's own account need a user token, which the player grants through the OAuth authorization-code flow:

```python
from blizzardapi3 import BlizzardAPI, parse_callback

REDIRECT_URI = "https://yourdomain.com/oauth/callback"

with BlizzardAPI(client_id, client_secret) as api:
    request = api.authorization_url(REDIRECT_URI, scopes=["wow.profile"])
    # Send the player to request.url and keep request.state.
    # Battle.net redirects back with ?code=...&state=...
    code = parse_callback(callback_url, expected_state=request.state)
    token = api.exchange_code(code, REDIRECT_URI)

    summary = api.wow.profile.get_account_profile_summary(access_token=token.access_token)
```

See the [OAuth Guide](docs/OAUTH_GUIDE.md) for the full walkthrough.

## Comprehensive Examples

### Character Profile Information

```python
from blizzardapi3 import BlizzardAPI, Region, Locale

with BlizzardAPI(client_id, client_secret) as api:
    # Get character appearance
    appearance = api.wow.profile.get_character_appearance_summary(
        region=Region.US,
        locale=Locale.EN_US,
        realm_slug="illidan",
        character_name="beyloc"
    )

    print(f"Character: {appearance['character']['name']}")
    print(f"Race: {appearance['playable_race']['name']}")
    print(f"Class: {appearance['playable_class']['name']}")
    print(f"Spec: {appearance['active_spec']['name']}")

    # Get character equipment
    equipment = api.wow.profile.get_character_equipment_summary(
        region=Region.US,
        locale=Locale.EN_US,
        realm_slug="illidan",
        character_name="beyloc"
    )

    for item in equipment['equipped_items']:
        print(f"{item['slot']['name']}: {item['name']}")
```

### Building a Decor Browser

```python
from blizzardapi3 import BlizzardAPI, Region, Locale

def search_decor_by_name(api, search_term, page=1):
    """Search for decor items by name with pagination."""
    results = api.wow.game_data.search_decor(
        region=Region.US,
        locale=Locale.EN_US,
        **{
            "name.en_US": search_term,
            "orderby": "id",
            "_page": page
        }
    )

    items = []
    for result in results['results']:
        data = result['data']
        items.append({
            'id': data['id'],
            'name': data['name']['en_US'],
            'href': result['key']['href']
        })

    return {
        'items': items,
        'page': results['page'],
        'total_pages': results['pageCount'],
        'has_more': results['page'] < results['pageCount']
    }

with BlizzardAPI(client_id, client_secret) as api:
    # Search for walls
    result = search_decor_by_name(api, "wall", page=1)

    for item in result['items']:
        print(f"{item['name']} (ID: {item['id']})")

    if result['has_more']:
        print(f"\nShowing page {result['page']} of {result['total_pages']}")
```

### Item Search with Filtering

```python
with BlizzardAPI(client_id, client_secret) as api:
    # Search for epic quality items
    items = api.wow.game_data.search_item(
        region=Region.US,
        locale=Locale.EN_US,
        **{
            "name.en_US": "sword",
            "orderby": "id:desc",
            "_page": 1
        }
    )

    for result in items['results'][:10]:
        item = result['data']
        print(f"{item['name']['en_US']} (ID: {item['id']})")
```

### Async Batch Operations

```python
import asyncio
from blizzardapi3 import BlizzardAPI, Region, Locale

async def get_multiple_achievements(api, achievement_ids):
    """Fetch multiple achievements concurrently with a bounded concurrency cap."""
    tasks = [
        api.wow.game_data.get_achievement_async(
            region=Region.US,
            locale=Locale.EN_US,
            achievement_id=aid
        )
        for aid in achievement_ids
    ]
    # api.gather caps in-flight requests (default 10) so a large batch
    # doesn't overrun Blizzard's rate limiter. Results keep input order.
    return await api.gather(*tasks, max_concurrency=10)

async def main():
    async with BlizzardAPI(client_id, client_secret) as api:
        achievement_ids = [6, 7, 8, 9, 10]
        achievements = await get_multiple_achievements(api, achievement_ids)

        for ach in achievements:
            print(f"{ach['name']} - {ach['points']} points")

asyncio.run(main())
```

### Guild Information

```python
with BlizzardAPI(client_id, client_secret) as api:
    # Get guild roster
    roster = api.wow.profile.get_guild_roster(
        region=Region.US,
        locale=Locale.EN_US,
        realm_slug="illidan",
        name_slug="your-guild-name"
    )

    for member in roster['members']:
        char = member['character']
        print(f"{char['name']} - Level {char['level']} {char.get('playable_class', {}).get('name', 'Unknown')}")
```

### Diablo 3 Examples

```python
from blizzardapi3 import BlizzardAPI, Region, Locale

with BlizzardAPI(client_id, client_secret) as api:
    # Get D3 season index
    seasons = api.d3.game_data.get_season_index(
        region=Region.US,
        locale=Locale.EN_US
    )
    print(f"Current season: {seasons['current_season']}")

    # Get a player's career profile
    profile = api.d3.community.get_career(
        region=Region.US,
        locale=Locale.EN_US,
        battle_tag="BattleTag-1234"
    )
    print(f"Paragon level: {profile['paragonLevel']}")

    # Get item type index
    item_types = api.d3.game_data.get_item_type_index(
        region=Region.US,
        locale=Locale.EN_US
    )
```

### Hearthstone Examples

```python
from blizzardapi3 import BlizzardAPI, Region, Locale

with BlizzardAPI(client_id, client_secret) as api:
    # Search for cards
    cards = api.hearthstone.game_data.search_cards(
        region=Region.US,
        locale=Locale.EN_US,
        **{"class": "mage", "manaCost": 3}
    )
    for card in cards['cards'][:5]:
        print(f"{card['name']} - {card['manaCost']} mana")

    # Get card backs
    card_backs = api.hearthstone.game_data.search_card_backs(
        region=Region.US,
        locale=Locale.EN_US
    )

    # Get metadata
    metadata = api.hearthstone.game_data.get_metadata(
        region=Region.US,
        locale=Locale.EN_US
    )
```

### StarCraft 2 Examples

```python
from blizzardapi3 import BlizzardAPI, Region, Locale

with BlizzardAPI(client_id, client_secret) as api:
    # Get league data
    league = api.sc2.game_data.get_league_data(
        region=Region.US,
        locale=Locale.EN_US,
        season_id=44,
        queue_id=201,
        team_type="0",
        league_id=6
    )

    # Get static profile data
    static = api.sc2.community.get_static_profile(
        region=Region.US,
        locale=Locale.EN_US,
        region_id=1
    )

    # Get grandmaster leaderboard
    gm_ladder = api.sc2.community.get_grandmaster_leaderboard(
        region=Region.US,
        locale=Locale.EN_US,
        region_id=1
    )
```

## Supported Games

- **World of Warcraft** - Game Data & Profile APIs (~290 endpoints)
  - Game Data: Achievements, Items, Mounts, Pets, Auctions, Housing/Decor, and more
  - Profile: Characters, Guilds, Mythic+, PvP, Collections, Equipment
- **Diablo 3** - Community & Game Data APIs (39 endpoints)
  - Game Data: Items, item types, seasons, eras
  - Community: Career profiles, heroes, items, followers
- **Hearthstone** - Game Data API (12 endpoints)
  - Cards, card backs, decks, metadata search
- **StarCraft 2** - Community & Game Data APIs (22 endpoints)
  - Game Data: League data
  - Community: Profiles, ladders, grandmaster leaderboards

**Total: 363 endpoints** (726 methods including async variants)

## Documentation

### Core Documentation

- **[Search Guide](docs/SEARCH_GUIDE.md)** - Comprehensive guide to using search endpoints with real-world examples
- **[Search Quick Reference](docs/SEARCH_QUICK_REFERENCE.md)** - Quick reference for all search methods and parameters
- **[OAuth Guide](docs/OAUTH_GUIDE.md)** - Complete guide to OAuth authorization code flow for user-specific endpoints

### Additional Resources

- [Blizzard API Official Documentation](https://develop.battle.net/documentation)
- [GitHub Repository](https://github.com/lostcol0ny/blizzardapi3)
- [Issue Tracker](https://github.com/lostcol0ny/blizzardapi3/issues)

## Development

```bash
# Clone the repository
git clone https://github.com/lostcol0ny/blizzardapi3.git
cd blizzardapi3

# Install the locked development dependencies into .venv
uv sync --locked --extra dev

# Run tests
uv run pytest

# Format and lint
uv run black .
uv run ruff check .
uv run pyright

# Smoke tests against the real API (needs BLIZZARD_CLIENT_ID and BLIZZARD_CLIENT_SECRET)
uv run pytest -m live -rs
```

To release, change `version` in `pyproject.toml` (the only place it is written), run `uv lock`, and push a matching `v*` tag.

### IDE Autocomplete

Autocomplete works out of the box, with no generation step. Every endpoint is
an ordinary method with a real signature, and the package ships `py.typed`, so
editors and type checkers read the annotations directly from the source.

## Architecture

- **Hand-Written Endpoints** - Each endpoint is an explicit method rather than
  generated at runtime, so signatures are readable in the source and editors
  need no stub-generation step.
- **Two Sessions, One Config** - A sync and an async `httpx` client built from
  shared settings, with connections kept warm between calls.
- **Response Caching** - Honors `Cache-Control`; cached bodies are stored
  unparsed and decoded per caller, so no two callers share a response object.
  Bounded by entry count and by total bytes, and stale entries are refreshed
  with conditional requests.
- **Request Coalescing** - Concurrent async calls for the same cacheable
  resource share one in-flight request instead of racing.
- **Token Management** - Concurrent callers needing a token coalesce onto a
  single fetch rather than stampeding the OAuth endpoint.
- **Custom Exceptions** - Detailed error hierarchy.

`httpx` is the only runtime dependency.
