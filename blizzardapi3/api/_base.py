"""Shared plumbing for the endpoint classes.

Every endpoint method funnels into :meth:`EndpointGroup._request` (or its async
twin). This is the one place that resolves the region and locale — falling back
to the client's defaults and rejecting values Blizzard does not serve — and
builds the query parameters, so the per-game modules hold nothing but paths.
"""

from __future__ import annotations

from typing import Any

from ..core.client import BaseClient
from ..core.executor import RequestExecutor
from ..core.response import ApiResponse
from ..types import Locale, Region


class EndpointGroup:
    """Base for a class of endpoint methods bound to one client and executor."""

    _client: BaseClient
    _executor: RequestExecutor

    def _prepare(
        self,
        region: Region | str | None,
        locale: Locale | str | None,
        namespace: str | None,
        extra: dict[str, Any],
        access_token: str | None,
    ) -> tuple[str, dict[str, Any]]:
        """Resolve region and locale, then build the query parameters.

        ``namespace`` is the namespace prefix (``static``, ``dynamic-classic``,
        ...) or ``None`` for the games that have no namespaces.
        """
        r, loc = self._client.resolve(region, locale)
        params: dict[str, Any] = {}
        if namespace is not None:
            params["namespace"] = f"{namespace}-{r}"
        params["locale"] = loc
        params.update(extra)
        if access_token is not None:
            params["access_token"] = access_token
        return r, params

    def _request(
        self,
        region: Region | str | None,
        locale: Locale | str | None,
        path: str,
        namespace: str | None,
        extra: dict[str, Any],
        *,
        access_token: str | None = None,
    ) -> ApiResponse:
        r, params = self._prepare(region, locale, namespace, extra, access_token)
        return self._executor.execute(region=r, path=path, params=params, client=self._client.sync_client)

    async def _request_async(
        self,
        region: Region | str | None,
        locale: Locale | str | None,
        path: str,
        namespace: str | None,
        extra: dict[str, Any],
        *,
        access_token: str | None = None,
    ) -> ApiResponse:
        r, params = self._prepare(region, locale, namespace, extra, access_token)
        return await self._executor.execute_async(region=r, path=path, params=params, client=self._client.async_client)
