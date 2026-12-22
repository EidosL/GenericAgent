"""Constants distilled from mksglu/context-mode v2.2.21 (src/constants.ts).

Single tuning surface for the Python rewrite so behaviour stays comparable
to the upstream benchmark.
"""

# Hard cap on what a single execute / search / batch reply may put into the
# model context (bytes).
OUTPUT_CAP = 16384

# How much of a large output is echoed inline as a preview before pointing
# the caller at the searchable store.
EXEC_PREVIEW_BYTES = 4096

# Cap for the session state block returned by resume().
STATE_BUDGET = 2048

# Maximum bytes of one indexed chunk (heading/fence aware splitter).
MAX_CHUNK_BYTES = 4096

# Default number of hits per query in a search reply.
SEARCH_REPLY_HITS = 5

# Per-hit snippet sizes.
SNIPPET_MAX_BYTES = 800
SNIPPET_CODE_MAX_BYTES = 2048

# Above this size a tool output is considered "worth externalising".
REPLACE_TRIGGER = 4096

# Default sqlite file (overridable by CTX_MODE_DB).
DEFAULT_DB_DIRNAME = ".context_mode_ga"
DEFAULT_DB_NAME = "context.db"

VERSION = "0.1.0"
UPSTREAM = "github.com/mksglu/context-mode@6595e7e (v2.2.21)"
