"""BlizzardAPI — modern Python wrapper for Blizzard's Battle.net API."""

from ._version import __version__
from .blizzard_api import BlizzardAPI
from .core.batch import gather_limited
from .core.cache import ResponseCache
from .core.oauth import AuthorizationRequest, UserToken, parse_callback
from .core.pagination import aiter_search, iter_search
from .core.response import ApiListResponse, ApiResponse
from .exceptions import (
    AuthenticationError,
    BadRequestError,
    BlizzardAPIError,
    ForbiddenError,
    InvalidCredentialsError,
    InvalidLocaleError,
    InvalidRegionError,
    MissingParameterError,
    NetworkError,
    NotFoundError,
    RateLimitError,
    RequestError,
    ServerError,
    TokenError,
    TokenExpiredError,
    ValidationError,
)
from .types import ClassicTrack, Locale, Region

__all__ = [
    "__version__",
    # Core
    "BlizzardAPI",
    "ApiResponse",
    "ApiListResponse",
    "ResponseCache",
    "gather_limited",
    "iter_search",
    "aiter_search",
    "AuthorizationRequest",
    "UserToken",
    "parse_callback",
    # Types
    "ClassicTrack",
    "Locale",
    "Region",
    # Exceptions
    "AuthenticationError",
    "BadRequestError",
    "BlizzardAPIError",
    "ForbiddenError",
    "InvalidCredentialsError",
    "InvalidLocaleError",
    "InvalidRegionError",
    "MissingParameterError",
    "NetworkError",
    "NotFoundError",
    "RateLimitError",
    "RequestError",
    "ServerError",
    "TokenError",
    "TokenExpiredError",
    "ValidationError",
]
