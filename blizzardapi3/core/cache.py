"""In-process response cache that honors HTTP ``Cache-Control`` directives.

Blizzard marks static game data ``public, max-age=86400`` — a full day — so
the same achievement/item/realm fetch is a wasted round-trip until the next
patch. This cache reads that directive and serves the stored response until it
expires, turning every repeat into a local JSON parse instead of an ~80 ms
request.

Profile endpoints (character equipment, etc.) send *no* ``Cache-Control`` at
all, because gear changes. Those are never cached by default. A caller who
knows their tolerance for staleness can pass ``default_ttl`` to cache them for
a chosen number of seconds — but an explicit ``no-store``/``no-cache``/
``private`` from the server is always obeyed and never overridden.

A response that has gone stale is not thrown away if it carries a validator
(``ETag`` or ``Last-Modified``). The next request for it is sent conditionally
(``If-None-Match`` / ``If-Modified-Since``); when the server answers ``304 Not
Modified`` the stored body is reused, so polling a multi-megabyte auction
snapshot that has not changed costs a few hundred bytes instead of the whole
download. The same goes for a response with a validator but no usable lifetime:
it is kept only for revalidation and is never served without asking the server.
"""

from __future__ import annotations

import threading
import time
from collections import OrderedDict
from typing import TYPE_CHECKING

from .response import RawResponse

if TYPE_CHECKING:
    from typing import Any

DEFAULT_MAX_BYTES = 64 * 1024 * 1024

# (region, path, sorted (key, value) pairs) — two logically identical requests
# produce identical keys regardless of param ordering.
CacheKey = tuple[str, str, tuple[tuple[str, str], ...]]


def _make_key(region: str, path: str, params: dict[str, Any]) -> CacheKey:
    return (region, path, tuple(sorted((str(k), str(v)) for k, v in params.items())))


def _max_age(headers: dict[str, str], default: int | None) -> int | None:
    """Resolve a TTL in seconds from a response's ``Cache-Control``.

    Returns ``None`` (don't cache) when the server forbids it or no usable
    lifetime is available. ``default`` applies only when the header is absent —
    an explicit ``no-store``/``no-cache``/``private`` always wins.
    """
    cache_control = headers.get("cache-control")
    if cache_control is None:
        return default

    directives = [d.strip().lower() for d in cache_control.split(",")]
    if any(d in ("no-store", "no-cache", "private") for d in directives):
        return None

    for directive in directives:
        if directive.startswith("max-age="):
            try:
                age = int(directive.split("=", 1)[1])
            except ValueError:
                return default
            return age if age > 0 else None

    return default


def _forbids_storing(headers: dict[str, str]) -> bool:
    cache_control = headers.get("cache-control")
    if cache_control is None:
        return False
    directives = {d.strip().lower().split("=", 1)[0] for d in cache_control.split(",")}
    return bool(directives & {"no-store", "private"})


def _validators(headers: dict[str, str]) -> dict[str, str]:
    """Request headers that ask the server whether a stored response is still current."""
    conditional: dict[str, str] = {}
    etag = headers.get("etag")
    if etag:
        conditional["If-None-Match"] = etag
    last_modified = headers.get("last-modified")
    if last_modified:
        conditional["If-Modified-Since"] = last_modified
    return conditional


class ResponseCache:
    """Thread-safe, bounded, TTL response cache keyed by request identity.

    Stores undecoded :class:`RawResponse` material rather than parsed responses,
    so a hit costs one JSON parse and no caller can reach into what the next one
    will read. It also holds far less memory: 223 KB of achievement-index bytes
    instead of the ~1 MB of Python objects they inflate into.

    Bounded two ways, both with least-recently-used eviction: ``max_entries``
    caps the count and ``max_bytes`` caps the total body size. The byte cap is
    the one that matters for memory — a thousand achievements are a few
    megabytes, a thousand auction snapshots are several gigabytes. A response
    larger than ``max_bytes`` on its own is not stored. Expiry uses a monotonic
    clock so it is immune to wall-clock adjustments.

    ``revalidate`` (default on) keeps stale responses that carry an ``ETag`` or
    ``Last-Modified`` so they can be refreshed with a conditional request.
    """

    def __init__(
        self,
        max_entries: int = 1024,
        default_ttl: int | None = None,
        max_bytes: int = DEFAULT_MAX_BYTES,
        revalidate: bool = True,
    ):
        self._store: OrderedDict[CacheKey, tuple[RawResponse, float]] = OrderedDict()
        self._max_entries = max_entries
        self._default_ttl = default_ttl
        self._max_bytes = max_bytes
        self._revalidate = revalidate
        self._bytes = 0
        self._lock = threading.Lock()

    @property
    def size_bytes(self) -> int:
        """Total size of the stored response bodies."""
        return self._bytes

    def __len__(self) -> int:
        return len(self._store)

    def get(self, region: str, path: str, params: dict[str, Any]) -> RawResponse | None:
        """The stored response if it is still fresh, else ``None``."""
        key = _make_key(region, path, params)
        with self._lock:
            entry = self._store.get(key)
            if entry is None:
                return None
            raw, expires_at = entry
            if time.monotonic() >= expires_at:
                if not (self._revalidate and _validators(raw.headers)):
                    self._drop(key)
                return None
            self._store.move_to_end(key)
            return raw

    def get_stale(self, region: str, path: str, params: dict[str, Any]) -> RawResponse | None:
        """A stored response that has expired but can be revalidated, else ``None``."""
        if not self._revalidate:
            return None
        key = _make_key(region, path, params)
        with self._lock:
            entry = self._store.get(key)
            if entry is None:
                return None
            raw, expires_at = entry
            if time.monotonic() < expires_at or not _validators(raw.headers):
                return None
            return raw

    def store(self, region: str, path: str, params: dict[str, Any], raw: RawResponse) -> None:
        key = _make_key(region, path, params)
        ttl = _max_age(raw.headers, self._default_ttl)
        if ttl is None:
            # No usable lifetime. Worth keeping only as revalidation material,
            # and only if the server did not forbid storing it at all.
            keep = self._revalidate and bool(_validators(raw.headers)) and not _forbids_storing(raw.headers)
            if not keep:
                with self._lock:
                    self._drop(key)
                return
            ttl = 0
        with self._lock:
            self._drop(key)
            if len(raw.body) > self._max_bytes:
                return
            self._store[key] = (raw, time.monotonic() + ttl)
            self._bytes += len(raw.body)
            while len(self._store) > self._max_entries or self._bytes > self._max_bytes:
                _, (evicted, _) = self._store.popitem(last=False)
                self._bytes -= len(evicted.body)

    def clear(self) -> None:
        with self._lock:
            self._store.clear()
            self._bytes = 0

    def _drop(self, key: CacheKey) -> None:
        """Remove ``key`` if present. Caller holds the lock."""
        entry = self._store.pop(key, None)
        if entry is not None:
            self._bytes -= len(entry[0].body)
