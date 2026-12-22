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

# --- retention: automatic time-and-size based cleanup of the context store ---
# Sources older than this many days are eligible for age-based eviction.
# 0 disables the age rule. Env override: GA_CTX_RETENTION_DAYS.
RETENTION_DAYS = 14

# Live DB size cap in MiB. If the live DB is still larger, the oldest sources
# are evicted until the estimated live size fits. 0 disables the size rule.
# Env override: GA_CTX_RETENTION_MAX_MB.
RETENTION_MAX_MB = 100

# Safety floor: sources younger than this many minutes are never evicted
# (neither by the age rule nor by the size rule). 0 disables the floor.
# Env override: GA_CTX_RETENTION_KEEP_MIN.
RETENTION_KEEP_MIN = 60

# Automatic background retention runs at most once per this many seconds per
# process and DB path. 0 disables automatic retention. Env override:
# GA_CTX_RETENTION_INTERVAL_S.
RETENTION_INTERVAL_S = 3600

# Automatic VACUUM after real deletions: 1 = enabled, 0 = disabled.
# Env override: GA_CTX_RETENTION_VACUUM.
RETENTION_VACUUM = 1

# VACUUM only runs when free pages are at least this many bytes AND at least
# this ratio of the whole DB file (so small cleanups never pay a full rewrite).
VACUUM_MIN_BYTES = 8 * 1024 * 1024
VACUUM_MIN_RATIO = 0.15

VERSION = "0.1.0"
UPSTREAM = "github.com/mksglu/context-mode@6595e7e (v2.2.21)"
