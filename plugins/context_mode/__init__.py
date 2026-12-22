"""context_mode: sandboxed tool-output reduction + cross-call FTS5 search for GA.

Distilled from github.com/mksglu/context-mode (v2.2.21, commit 6595e7e).
"""
from . import constants as C
from .engine import (batch, execute, index_file, index_text, ingest_dir, journal_add,
                     prune, purge, render_search, resume, stats)
from .store import Store, default_db_path

__all__ = [
    "C", "Store", "default_db_path", "index_text", "index_file", "render_search",
    "execute", "batch", "journal_add", "resume", "stats", "purge", "prune", "ingest_dir",
]
__version__ = C.VERSION
