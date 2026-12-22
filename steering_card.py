"""Ephemeral steering card + Layer-1 auto facts.  [LOCAL PATCH steering-card]

State lives on the session object (``sess._steering_card``) so every backend
keeps its own flags. The module never touches ``history`` or the system
prompt; ``render()`` only produces text that llmcore attaches to the
per-request messages copy, so nothing persists across requests (zero
prefix-cache breakage).

Water levels are measured against the same ``cap`` trim_messages_history uses
(``sess.context_win * 3``):

* ``headroom(cap) = max(22_000, min(48_000, int(cap * 0.18)))``,
  ``soft_cap = cap - headroom`` (114k -> 92k, 240k -> 196.8k).
* ``pretrim_warned`` -- single-cycle lock: fires once above soft_cap, resets
  when cost falls back below soft_cap.
* ``pretrim_urgent_warned`` -- 95% urgent lock, same reset rule.
* ``post_trim_pending`` -- set when a hard trim actually cuts; consumed
  (cleared) by the next render that emits the post-trim notice.

Kill switch: env ``GA_STEERING_CARD`` (default on). ``"0"`` / ``"false"`` /
``"off"`` (case-insensitive, whitespace-trimmed) disables rendering entirely.
"""
import os

KEY_INFO_HARD_LIMIT = 2048
KEY_INFO_YELLOW_LIGHT = 1536  # 75% of the hard limit
FACTS_MAX_CHARS = 1200
MAX_RECENT_READS = 8
MAX_RECENT_WRITES = 8
MAX_RECENT_FAILURES = 5
URGENT_RATIO = 0.95

_READ_TOOLS = {'file_read', 'load_procedure', 'collect_file', 'rga_document_search'}
_WRITE_TOOLS = {'file_write', 'file_patch'}


def enabled():
    """GA_STEERING_CARD: default on; 0/false/off (any case, trimmed) = off."""
    return os.environ.get('GA_STEERING_CARD', 'on').strip().lower() not in ('0', 'false', 'off')


def headroom(cap):
    return max(22_000, min(48_000, int(cap * 0.18)))


def soft_cap(cap):
    return cap - headroom(cap)


def urgent_threshold(cap):
    return int(cap * URGENT_RATIO)


def _state(sess):
    if sess is None:
        return {}
    st = getattr(sess, '_steering_card', None)
    if st is None:
        st = {'last_cost': 0, 'last_cap': 0,
              'pretrim_warned': False, 'pretrim_urgent_warned': False,
              'post_trim_pending': False, 'key_info': '',
              'reads': [], 'writes': [], 'failures': []}
        try:
            sess._steering_card = st
        except Exception:
            pass
    return st


def on_trim_check(sess, cost, cap, trimmed):
    """Record one trim_messages_history observation (called from llmcore)."""
    st = _state(sess)
    if not st or not cap:
        return
    st['last_cost'] = cost
    st['last_cap'] = cap
    if cost < soft_cap(cap):
        st['pretrim_warned'] = False
    if cost < urgent_threshold(cap):
        st['pretrim_urgent_warned'] = False
    if trimmed:
        st['post_trim_pending'] = True


def set_key_info(sess, text):
    """Store the latest accepted key_info for the Ephemeral tail (ga.py)."""
    st = _state(sess)
    if st:
        st['key_info'] = text or ''


def _push_unique(lst, item, cap_n):
    if item in lst:
        lst.remove(item)
    lst.insert(0, item)
    del lst[cap_n:]


def record_read(sess, path):
    st = _state(sess)
    if st and path:
        _push_unique(st['reads'], str(path), MAX_RECENT_READS)


def record_write(sess, path):
    st = _state(sess)
    if st and path:
        _push_unique(st['writes'], str(path), MAX_RECENT_WRITES)


def record_failure(sess, tool_name, summary):
    st = _state(sess)
    if st and tool_name:
        entry = f"{tool_name}: {' '.join(str(summary or '').split())[:120]}"
        _push_unique(st['failures'], entry, MAX_RECENT_FAILURES)


def record_tool_outcome(sess, tool_name, args, outcome):
    """Layer-1 fact recording from the agent_loop tool-dispatch convergence
    point. Read-only; callers wrap in try/except. ``outcome`` is a StepOutcome
    (or anything with ``is_error`` / ``data``)."""
    if sess is None or not tool_name:
        return
    args = args if isinstance(args, dict) else {}
    path = args.get('path')
    if tool_name in _READ_TOOLS:
        record_read(sess, path)
    elif tool_name in _WRITE_TOOLS:
        record_write(sess, path)
    if getattr(outcome, 'is_error', False):
        record_failure(sess, tool_name, getattr(outcome, 'data', ''))


def render_facts(sess):
    """``### [RECENT FACTS (auto)]`` block, deduplicated, most-recent first,
    hard-capped at FACTS_MAX_CHARS by dropping the oldest items."""
    st = _state(sess)
    if not st or not (st['reads'] or st['writes'] or st['failures']):
        return None
    reads, writes, failures = list(st['reads']), list(st['writes']), list(st['failures'])

    def build():
        lines = ['### [RECENT FACTS (auto)]']
        if reads:
            lines.append('- read: ' + ', '.join(reads))
        if writes:
            lines.append('- wrote: ' + ', '.join(writes))
        if failures:
            lines.append('- failed: ' + ' | '.join(failures))
        return '\n'.join(lines)

    text = build()
    while len(text) > FACTS_MAX_CHARS and (reads or writes or failures):
        # Drop the oldest (last) item from the longest section.
        if len(failures) >= len(reads) and len(failures) >= len(writes) and failures:
            failures.pop()
        elif len(writes) >= len(reads) and writes:
            writes.pop()
        else:
            reads.pop()
        text = build()
    if len(text) > FACTS_MAX_CHARS:  # a single item alone exceeds the cap
        text = text[:FACTS_MAX_CHARS - 1] + '…'
    return text


def render(sess):
    """Return the Ephemeral tail text for this request, or None to stay silent.

    Two short blocks when applicable: the STEERING CARD (key_info plus any
    yellow-light / pre-trim / urgent / post-trim reminder) and the
    RECENT FACTS (auto) ring-buffer tail.
    """
    if not enabled():
        return None
    st = _state(sess)
    if not st:
        return None
    ki = st.get('key_info') or ''
    cap, cost = st.get('last_cap') or 0, st.get('last_cost') or 0

    lines = []
    if ki or st.get('post_trim_pending') or (cap and (cost >= urgent_threshold(cap)
            and not st.get('pretrim_urgent_warned'))
            or (cap and cost >= soft_cap(cap) and not st.get('pretrim_warned'))):
        lines.append(f"### [STEERING CARD {len(ki)}/{KEY_INFO_HARD_LIMIT} chars]")
        if len(ki) >= KEY_INFO_YELLOW_LIGHT:
            lines.append(f"[yellow-light] key_info is {len(ki)}/{KEY_INFO_HARD_LIMIT} chars "
                         f"(>= {KEY_INFO_YELLOW_LIGHT}, 75%): merge or drop stale entries "
                         "before adding more.")
        if st.get('post_trim_pending'):
            lines.append("[post-trim] History was just hard-trimmed and old messages are "
                         "gone. Re-save key facts with update_working_checkpoint if unsure.")
            st['post_trim_pending'] = False  # one-shot: consumed by this render
        elif cap and cost >= urgent_threshold(cap) and not st.get('pretrim_urgent_warned'):
            lines.append(f"[urgent] Context is at {int(cost * 100 / cap)}% of its trim cap "
                         f"(>= 95%). Call update_working_checkpoint now.")
            st['pretrim_urgent_warned'] = True
            st['pretrim_warned'] = True  # urgent subsumes the pre-trim reminder
        elif cap and cost >= soft_cap(cap) and not st.get('pretrim_warned'):
            lines.append(f"[pre-trim] Context is at {int(cost * 100 / cap)}% of its trim cap "
                         f"(soft water {soft_cap(cap)}). Call update_working_checkpoint "
                         "soon to preserve key facts before history is cut.")
            st['pretrim_warned'] = True
        if ki:
            lines.append(ki)

    facts = render_facts(sess)
    if facts:
        lines.append(facts)
    return '\n'.join(lines) if lines else None
