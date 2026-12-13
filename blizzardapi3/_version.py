"""The installed package version, read from its metadata.

``pyproject.toml`` is the only place the version is written down; this reads it
back so ``__version__`` and the User-Agent can never disagree with what was
published.
"""

from importlib.metadata import PackageNotFoundError, version

try:
    __version__ = version("blizzardapi3")
except PackageNotFoundError:  # running from a source checkout that was never installed
    __version__ = "0+unknown"
