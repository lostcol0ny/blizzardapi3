# Changelog

## Unreleased

### Breaking changes

- A 401 no longer raises a generic `RequestError`. A call made with a user
  `access_token` raises `TokenExpiredError`; a rejected application token
  raises `AuthenticationError`. Neither is a `RequestError`, so code that
  relied on `except RequestError` to catch a 401 must catch
  `AuthenticationError` (or `BlizzardAPIError`) instead.
- An unknown `region` or `locale` raises `InvalidRegionError` /
  `InvalidLocaleError` before any request is sent. Passing an unknown region
  to `BlizzardAPI(...)` used to raise `ValueError`.
- A `Retry-After` longer than 60 seconds is no longer waited out. The call
  raises `RateLimitError` with `retry_after` set.
- Endpoints that answer with a top-level JSON array return `ApiListResponse`
  (a `list`) instead of a `dict` built from the array.
- Timeouts and connection failures raise `NetworkError` instead of the
  underlying `httpx` exception, which is still available as `__cause__`.
- Stale responses that carry an `ETag` or `Last-Modified` now stay in the
  cache for revalidation, including responses with no cache lifetime. They are
  never returned without a conditional request to the server.

### Added

- `region` and `locale` are optional on every endpoint and default to the
  values given to `BlizzardAPI(...)`.
- `iter_search` and `aiter_search` walk every page of a World of Warcraft
  search.
- Conditional requests: an expired cache entry is revalidated with
  `If-None-Match` / `If-Modified-Since`, and a `304 Not Modified` reuses the
  stored body.
- `cache_max_bytes` (default 64 MiB) caps the total size of cached responses.
- `NetworkError`, `ApiListResponse`, and `InvalidCredentialsError` for rejected
  client credentials (a `TokenError` subclass).
- Timeouts and connection failures are retried within `max_retries`.
- Python 3.14 is tested and declared as supported.

### Fixed

- Diablo 3 BattleTags containing `#` no longer cut the request URL short.
- The China region uses `gateway.battlenet.com.cn`, and its token is cached
  apart from the global one.
- `RateLimitError` no longer fails to construct when `Retry-After` is
  fractional or an HTTP date.
- One `BlizzardAPI` instance can be used across several `asyncio.run()` calls.
- Error messages name their own exception class.
- The README quick start indexes a localized name correctly.

### Internal

- Endpoint modules share one `EndpointGroup` base class instead of repeating
  the request helpers.
- CI installs from `uv.lock`, the release workflow runs the tests before
  publishing and supports PyPI trusted publishing, and the shared PR-Agent
  workflow is pinned to a commit.
