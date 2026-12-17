"""Stdlib-only truncation / structured-file summaries.

Used by:
  - llmcore.compress_history_tags via cap_text (history, max_len=800)
  - ga.file_read via summarize_structured_file (large json/csv/jsonl/tsv)

Fail closed: parse/heuristic miss → None / original. No lean-ctx.
JSON schema only for arrays or dicts with an ``items`` list; a large dict
config is not a record list (file_read falls back to the line window).
"""
from __future__ import annotations

import csv
import io
import json
import os
import re

STRUCT_EXTS = {".json", ".csv", ".jsonl", ".tsv"}
STRUCT_MIN_RECORDS = 10
STRUCT_MIN_BYTES = 8 * 1024
JSON_PARSE_MAX_BYTES = 5 * 1024 * 1024
DEFAULT_SAMPLE = 2

PY_PARTIAL_HINT = (
    "[Hint] .py PARTIAL: 签名/调用图用 CodeGraph "
    "(codegraph_search / codegraph_context)，比继续翻页更省。"
)

_ERR_RE = re.compile(
    r"\b(ERROR|FATAL|CRITICAL|Exception|Traceback|WARN(?:ING)?)\b", re.I
)
_HEAD_TAIL_MARK = "\n...[Truncated]...\n"


def keyword_line_window(text, keyword, limit, *, match_info=None):
    """Clip a long line around its first lower()-matched literal.

    Offsets in the disclosure are zero-based Unicode character offsets, not
    bytes. Preserve historical prefix clipping if no keyword matches. A match
    longer than the budget is explicitly reported as only partially shown.

    match_info is an internal trusted hint for this exact text and keyword:
    (start, end, length) in text.lower(), or a negative start for no match.
    Callers must not reuse it after changing either input.
    """
    if limit < 1:
        raise ValueError('limit must be positive')
    if len(text) <= limit:
        return text
    # Internal hint: (lowered start, lowered end, lowered length), or a
    # negative start for a line already searched without a match. No text copy.
    if match_info is None:
        lowered = text.lower()
        needle = keyword.lower() if keyword else ''
        pos = lowered.find(needle) if needle else -1
        end, lowered_len = pos + len(needle), len(lowered)
        del lowered
    else:
        pos, end, lowered_len = match_info
    if pos < 0:
        return text[:limit] + ' ... [TRUNCATED]'
    # In current Unicode, dotted I is the sole length-expanding lowercase.
    # Verify the aggregate expansion before using C-level count + bisection;
    # retain the generic mapping for future Unicode additions.
    if lowered_len != len(text):
        if lowered_len - len(text) == text.count('\u0130'):
            def boundary(target, round_up):
                # Lowercasing never removes a source character. The start
                # uses upper_bound, so retain one position past equality.
                lo, hi = 0, min(len(text), target + (not round_up))
                while lo < hi:
                    mid = (lo + hi) // 2
                    offset = mid + text.count('\u0130', 0, mid)
                    if offset < target or (not round_up and offset == target):
                        lo = mid + 1
                    else:
                        hi = mid
                return lo if round_up else lo - 1
            pos, end = boundary(pos, False), boundary(end, True)
        else:
            offset = 0
            first = last = None
            for index, char in enumerate(text):
                next_offset = offset + len(char.lower())
                if first is None and next_offset > pos:
                    first = index
                if next_offset >= end:
                    last = index + 1
                    break
                offset = next_offset
            pos, end = first, last
    width = end - pos
    start = max(0, min(pos - max(0, (limit - width) // 2), len(text) - limit))
    stop = start + limit
    partial = '; match exceeds window' if width > limit else ''
    return (f'[TRUNCATED] [chars {start}:{stop} of {len(text)}; '
            f'match {pos}:{end}{partial}] ' + text[start:stop])


def _head_tail(s, max_len):
    if not isinstance(s, str) or len(s) <= max_len:
        return s
    half = max(1, max_len // 2)
    return s[:half] + _HEAD_TAIL_MARK + s[-half:]


def _clip(o, str_cap=120, depth=5):
    if depth <= 0:
        return "..."
    if isinstance(o, str) and len(o) > str_cap:
        return o[:str_cap] + f"...[+{len(o) - str_cap}]"
    if isinstance(o, list):
        return [_clip(x, str_cap, depth - 1) for x in o]
    if isinstance(o, dict):
        return {k: _clip(v, str_cap, depth - 1) for k, v in o.items()}
    return o


def _keys_of(items):
    keys = set()
    for it in items:
        if isinstance(it, dict):
            keys.update(it)
    return sorted(keys)


def schema_sample(items, extra=None, n=DEFAULT_SAMPLE, str_cap=120):
    """Counts + key union + first n clipped rows."""
    sample = [_clip(x, str_cap=str_cap) for x in items[:n]]
    out = {"_n": len(items), "_keys": _keys_of(items), "sample": sample}
    if extra:
        out.update(extra)
    return json.dumps(out, separators=(",", ":"), ensure_ascii=False)


def _maybe_json(s):
    t = s.strip()
    if not t or t[0] not in "{[":
        return None
    try:
        obj = json.loads(t)
    except Exception:
        return None
    if isinstance(obj, list):
        return schema_sample(obj, str_cap=80)
    if isinstance(obj, dict) and isinstance(obj.get("items"), list):
        extra = {k: _clip(v, str_cap=80) for k, v in obj.items() if k != "items"}
        return schema_sample(obj["items"], extra=extra, str_cap=80)
    try:
        return json.dumps(obj, separators=(",", ":"), ensure_ascii=False)
    except Exception:
        return None


def _log_error_tail(s, tail=20, head=2):
    lines = s.splitlines()
    if not lines:
        return s
    keep_idx = set()
    for i, ln in enumerate(lines):
        if _ERR_RE.search(ln):
            keep_idx.update(range(max(0, i - 1), min(len(lines), i + 2)))
    keep_idx.update(range(max(0, len(lines) - tail), len(lines)))
    keep_idx.update(range(min(head, len(lines))))
    ordered = sorted(keep_idx)
    out, prev = [], -2
    for i in ordered:
        gap = i - prev - 1
        if gap > 0 and prev >= 0:
            out.append(f"...[{gap} lines omitted]...")
        out.append(lines[i])
        prev = i
    omitted = len(lines) - len(ordered)
    header = f"[log {len(lines)} lines, kept {len(ordered)}, omitted ~{omitted}]"
    return header + "\n" + "\n".join(out)


def _maybe_log(s):
    if not _ERR_RE.search(s):
        return None
    return _log_error_tail(s)


def cap_text(s, max_len=800):
    """History-side cap: JSON schema+2 / ERROR cluster / head-tail. Never raises."""
    if not isinstance(s, str) or len(s) <= max_len:
        return s
    out = None
    try:
        out = _maybe_json(s)
    except Exception:
        out = None
    if out is None:
        try:
            out = _maybe_log(s)
        except Exception:
            out = None
    if out is None:
        out = s
    if len(out) > max_len:
        out = _head_tail(out, max_len)
    return out


def _passes_struct_gate(n_records, size):
    if n_records <= 0:
        return False
    return n_records >= STRUCT_MIN_RECORDS or size >= STRUCT_MIN_BYTES


def _file_header(path, kind, n, extra=""):
    name = os.path.basename(path)
    extra = f" | {extra}" if extra else ""
    return (
        f"[FILE] {name} | {kind} | {n} records | "
        f"schema + {DEFAULT_SAMPLE} samples "
        f"(default; start/count/keyword → raw window){extra}"
    )


def _summarize_json_file(path, size):
    if size > JSON_PARSE_MAX_BYTES:
        return None
    with open(path, "r", encoding="utf-8", errors="replace") as f:
        raw = f.read()
    try:
        obj = json.loads(raw)
    except Exception:
        return None
    extra_hdr = ""
    extra = None
    if isinstance(obj, list):
        items, kind = obj, "JSON array"
    elif isinstance(obj, dict) and isinstance(obj.get("items"), list):
        items, extra = obj["items"], {k: _clip(v) for k, v in obj.items() if k != "items"}
        kind, extra_hdr = "JSON {items: [...]}", "top-level keys kept"
    else:
        return None
    if not _passes_struct_gate(len(items), size):
        return None
    return _file_header(path, kind, len(items), extra_hdr) + "\n" + schema_sample(items, extra=extra)


def _summarize_jsonl_file(path, size):
    samples, keys, n = [], set(), 0
    with open(path, "r", encoding="utf-8", errors="replace") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                obj = json.loads(line)
            except Exception:
                return None
            n += 1
            if isinstance(obj, dict):
                keys.update(obj)
            if len(samples) < DEFAULT_SAMPLE:
                samples.append(_clip(obj))
    if not _passes_struct_gate(n, size):
        return None
    body = json.dumps(
        {"_n": n, "_keys": sorted(keys), "sample": samples},
        separators=(",", ":"),
        ensure_ascii=False,
    )
    return _file_header(path, "JSONL", n) + "\n" + body


def _infer_cell(v):
    if v is None or v == "":
        return "empty"
    try:
        int(v)
        return "int"
    except (TypeError, ValueError):
        pass
    try:
        float(v)
        return "float"
    except (TypeError, ValueError):
        pass
    return "str"


def _csv_dialect(peek, ext):
    try:
        return csv.Sniffer().sniff(peek, delimiters=",\t;|")
    except Exception:
        class _D(csv.excel):
            delimiter = "\t" if ext == ".tsv" else ","
        return _D


def _summarize_csv_file(path, size, ext):
    samples, header, n = [], None, 0
    with open(path, "r", encoding="utf-8", errors="replace", newline="") as f:
        peek = f.read(4096)
        if not peek.strip():
            return None
        f.seek(0)
        dialect = _csv_dialect(peek, ext)
        reader = csv.reader(f, dialect)
        for i, row in enumerate(reader):
            if i == 0:
                header = row
                continue
            n += 1
            if len(samples) < DEFAULT_SAMPLE:
                samples.append(row)
    if header is None or not _passes_struct_gate(n, size):
        return None
    types = []
    for col_i, name in enumerate(header):
        col_vals = [r[col_i] if col_i < len(r) else "" for r in samples]
        inferred = sorted({_infer_cell(v) for v in col_vals})
        types.append(f"{name}:{('|'.join(inferred) if inferred else 'empty')}")
    buf = io.StringIO()
    w = csv.writer(buf, dialect)
    w.writerow(header)
    for r in samples:
        w.writerow(r)
    delim = getattr(dialect, "delimiter", ",")
    kind = "TSV" if ext == ".tsv" or delim == "\t" else "CSV"
    hdr = _file_header(path, kind, n, extra=f"{len(header)} cols")
    return f"{hdr}\ncols: {', '.join(types)}\n_n: {n}\nsample:\n{buf.getvalue().rstrip()}"


def summarize_structured_file(path, start=1, keyword=None, count=200):
    """Return a schema+sample summary, or None to keep the line window.

    Escape hatches (always None): keyword set, start!=1, count!=200, wrong ext,
    too few records *and* small file, unparsable / dict-config JSON.
    """
    if start != 1 or keyword or count != 200:
        return None
    ext = os.path.splitext(path)[1].lower()
    if ext not in STRUCT_EXTS:
        return None
    size = os.path.getsize(path)
    if ext == ".json":
        return _summarize_json_file(path, size)
    if ext == ".jsonl":
        return _summarize_jsonl_file(path, size)
    if ext in (".csv", ".tsv"):
        return _summarize_csv_file(path, size, ext)
    return None
