"""Native orthogonal web tools: web_search (URL discovery) and web_fetch (URL -> Markdown)."""

from .web_fetch import FetchResult, web_fetch
from .web_search import web_search

__all__ = ["FetchResult", "web_fetch", "web_search"]
