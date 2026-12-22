"""High level context_mode API (Python rewrite of mksglu/context-mode tools).

Public surface mirrors the upstream tools:
  index_text / index_file   <- ctx_index
  render_search             <- ctx_search
  execute                   <- ctx_execute
  batch                     <- ctx_batch
  resume                    <- ctx_resume
  stats / purge             <- ctx_stats / ctx_purge
"""
from __future__ import annotations

import os
import re
import subprocess
import sys
import time
from pathlib import Path

from . import constants as C
from .snippet import build_snippet
from .store import Store
from .textutil import (FENCE_BLOCK_RE, clip_bytes, fenced_blocks, html_to_text,
                       query_terms, utf8_len)

HTML_SUFFIXES = {".html", ".htm"}

JS_PRELUDE = 'const FILE_CONTENT = require("fs").readFileSync(process.env.CTX_FILE, "utf-8");\n'
PY_PRELUDE = (
    'import os\n'
    'with open(os.environ["CTX_FILE"], "r", encoding="utf-8") as _f:\n'
    '    FILE_CONTENT = _f.read()\n'
)


def _slug(s: str, n: int = 40) -> str:
    s = re.sub(r"[^A-Za-z0-9._-]+", "-", s or "").strip("-")
    return (s[:n] or "output")


def _qstr(s: str, n: int = 60) -> str:
    return re.sub(r'[\r\n"]+', " ", s or "").strip()[:n]


def _first_line(text: str, n: int = 60) -> str:
    for line in text.split("\n"):
        if line.strip():
            return line.strip()[:n]
    return "output"


# ---------------------------------------------------------------------------
# indexing
# ---------------------------------------------------------------------------
def index_text(store: Store, text: str, *, label: str | None = None,
               kind: str = "content", path: str | None = None,
               session: str | None = None) -> dict:
    lab = label or f"{kind}:{_slug(_first_line(text))}"
    t0 = time.perf_counter()
    r = store.put_source(lab, text, kind=kind, path=path, session=session)
    r["ms"] = round((time.perf_counter() - t0) * 1000, 2)
    return r


def index_file(store: Store, path: str, *, label: str | None = None,
               kind: str | None = None, session: str | None = None) -> dict:
    p = Path(path)
    raw = p.read_text(encoding="utf-8", errors="replace")
    is_html = p.suffix.lower() in HTML_SUFFIXES
    text = html_to_text(raw) if is_html else raw
    k = kind or ("html" if is_html else "file")
    lab = label or str(p)
    t0 = time.perf_counter()
    r = store.put_source(lab, text, kind=k, path=str(p), session=session)
    r["ms"] = round((time.perf_counter() - t0) * 1000, 2)
    return r


# ---------------------------------------------------------------------------
# search
# ---------------------------------------------------------------------------
def _snippet(body: str, terms: list[str]) -> str:
    """Block-scoring, fence-aware snippet (see snippet.build_snippet)."""
    return build_snippet(body, terms, C.SNIPPET_MAX_BYTES, C.SNIPPET_CODE_MAX_BYTES)


def render_search(store: Store, queries: list[str], *, labels: list[str] | None = None,
                  limit: int = C.SEARCH_REPLY_HITS, cap: int = C.OUTPUT_CAP) -> str:
    """Reply text: `Query "<q>":` blocks, one per query, hits under each."""
    blocks: list[str] = []
    for q in queries:
        terms = query_terms(q)
        rows = store.search_terms(terms, labels=labels, limit=limit)
        lines = [f'Query "{q}":']
        for sid, ord_, body, _score in rows:
            lab = store.label_of(sid)
            lines.append(f"[{lab} #{ord_}] {_snippet(body, terms)}")
        blocks.append("\n".join(lines))
    if not any(len(b.split("\n")) > 1 for b in blocks):
        return "No hits.\n"
    out = ""
    for b in blocks:
        piece = b + "\n"
        if utf8_len(out) + utf8_len(piece) > cap:
            out += clip_bytes(piece, max(0, cap - utf8_len(out)))
            break
        out += piece
    return out


# ---------------------------------------------------------------------------
# execute
# ---------------------------------------------------------------------------
def _build_command(code: str, language: str, file: str | None) -> list[str]:
    lang = (language or "python").lower()
    if lang in ("javascript", "js", "node"):
        pre = JS_PRELUDE if (file and "FILE_CONTENT" in code) else ""
        return ["node", "-e", pre + code]
    if lang in ("python", "py"):
        pre = PY_PRELUDE if (file and "FILE_CONTENT" in code) else ""
        return [sys.executable, "-c", pre + code]
    if lang in ("powershell", "ps1"):
        return ["powershell", "-NoProfile", "-NonInteractive", "-Command", code]
    if lang in ("shell", "bash", "sh"):
        if os.name == "nt":
            return [os.environ.get("COMSPEC", "cmd.exe"), "/c", code]
        return ["/bin/sh", "-c", code]
    raise ValueError(f"unsupported language: {language}")


def execute(store: Store, code: str, *, language: str = "python", intent: str = "",
            timeout: float = 120, file: str | None = None, cwd: str | None = None,
            env: dict | None = None, session: str | None = None) -> dict:
    """Run code in a child process; only printed output returns to context.

    Output over OUTPUT_CAP is indexed and replaced by a preview + pointer.
    """
    t0 = time.perf_counter()
    argv = _build_command(code, language, file)
    run_env = os.environ.copy()
    if file:
        run_env["CTX_FILE"] = str(Path(file).resolve())
    if env:
        run_env.update(env)
    timed_out = False
    try:
        p = subprocess.run(argv, capture_output=True, timeout=timeout, cwd=cwd, env=run_env)
        rc, out_b, err_b = p.returncode, p.stdout or b"", p.stderr or b""
    except subprocess.TimeoutExpired as e:
        timed_out = True
        rc = -1
        out_b = e.stdout or b""
        err_b = e.stderr or b""
    text = out_b.decode("utf-8", "replace")
    if err_b:
        et = err_b.decode("utf-8", "replace")
        if text and not text.endswith("\n"):
            text += "\n"
        text += et
    nbytes = utf8_len(text)
    ms = round((time.perf_counter() - t0) * 1000, 1)
    indexed = None
    if nbytes > C.OUTPUT_CAP:
        label = f"exec:{language}:{_slug(intent) if intent else time.strftime('%H%M%S')}"
        res = store.put_source(label, text, kind="exec", session=session)
        indexed = label
        preview = clip_bytes(text, C.EXEC_PREVIEW_BYTES)
        q = _qstr(intent or _first_line(text))
        flag = " (timeout)" if timed_out else ""
        reply = (
            f'exit {rc}{flag} · {nbytes} B · full output indexed as "{label}" '
            f'({res["chunks"]} chunks)\n'
            f"{preview}\n"
            f'… [{nbytes - utf8_len(preview)} B more in store] '
            f'ctx_search(queries=["{q}"], source="{label}")\n'
        )
        reply = clip_bytes(reply, C.OUTPUT_CAP)
    else:
        reply = text if text else f"exit {rc} (no output)\n"
    return {"text": reply, "bytes": nbytes, "exit_code": rc, "ms": ms,
            "indexed": indexed, "timed_out": timed_out}


# ---------------------------------------------------------------------------
# batch
# ---------------------------------------------------------------------------
def batch(store: Store, commands: list[str], queries: list[str], *, timeout: float = 120,
          cwd: str | None = None, session: str | None = None,
          limit: int = 3) -> dict:
    """Run several shell commands, index every output, then answer queries."""
    t0 = time.perf_counter()
    headers: list[str] = []
    labels: list[str] = []
    for i, cmd in enumerate(commands):
        label = f"batch:{i}:{_slug(cmd, 32)}"
        try:
            p = subprocess.run(cmd, shell=True, capture_output=True, timeout=timeout, cwd=cwd)
            text = (p.stdout or b"").decode("utf-8", "replace")
            err = (p.stderr or b"").decode("utf-8", "replace")
            if err:
                text = text + ("\n" if text and not text.endswith("\n") else "") + err
            rc = p.returncode
        except subprocess.TimeoutExpired:
            text, rc = "", -1
        res = store.put_source(label, text, kind="batch", session=session)
        labels.append(label)
        headers.append(f"## {label} · exit {rc} · {res['bytes']} B · {res['chunks']} chunks")
    hits = render_search(store, queries, labels=labels, limit=limit,
                         cap=max(1024, C.OUTPUT_CAP - utf8_len("\n".join(headers)) - 64))
    reply = "\n".join(headers) + "\n" + hits
    reply = clip_bytes(reply, C.OUTPUT_CAP)
    return {"text": reply, "bytes": utf8_len(reply), "ms": round((time.perf_counter() - t0) * 1000, 1),
            "labels": labels}


# ---------------------------------------------------------------------------
# journal + resume
# ---------------------------------------------------------------------------
def journal_add(store: Store, text: str, *, kind: str = "note",
                session: str = "default") -> dict:
    store.journal_add(session, kind, text)
    return {"session": session, "kind": kind, "bytes": utf8_len(text)}


def _assemble(src_lines: list[str], ev_lines: list[str], total: int) -> str:
    parts = ["<context_mode_state>", f"sources: {total} indexed"] + src_lines
    if ev_lines:
        parts.append("recent:")
        parts.extend(ev_lines)
    parts.append("</context_mode_state>")
    return "\n".join(parts) + "\n"


def resume(store: Store, session: str | None = None, budget: int = C.STATE_BUDGET) -> str:
    """<= budget bytes state block: recent sources + recent journal entries."""
    total = store.count_sources()
    src_lines = [f"- {lab} ({b} B, {n} chunks)"
                 for lab, _kind, b, _ts, n in store.list_sources(limit=6)]
    ev_lines = [f"- [{kind}] {clip_bytes(text, 160)}"
                for _s, _ts, kind, text in store.journal_tail(session=session, limit=6)]
    out = _assemble(src_lines, ev_lines, total)
    while utf8_len(out) > budget and (src_lines or ev_lines):
        if src_lines:
            src_lines.pop()
        elif ev_lines:
            ev_lines.pop()
        else:
            break
        out = _assemble(src_lines, ev_lines, total)
    return clip_bytes(out, budget)


# ---------------------------------------------------------------------------
# maintenance
# ---------------------------------------------------------------------------
def stats(store: Store) -> dict:
    return store.stats()


def purge(store: Store) -> dict:
    return store.purge()


def prune(store: Store, **kwargs) -> dict:
    """Automatic time-and-size based retention (see Store.run_retention).

    Accepts now / max_age_days / max_db_mb / keep_min / protect_session /
    dry_run / vacuum / vacuum_min_bytes / vacuum_min_ratio. Unspecified
    thresholds come from env (GA_CTX_RETENTION_*), 0 = rule disabled.
    """
    return store.run_retention(**kwargs)


def ingest_dir(store: Store, directory: str, pattern: str = "*.log",
               kind: str = "ga-output", session: str | None = None) -> list[dict]:
    """Index archived GA outputs (.ga-output/*.log) so old runs stay searchable."""
    out: list[dict] = []
    for f in sorted(Path(directory).glob(pattern)):
        if not f.is_file():
            continue
        label = f"{kind}:{f.name}"
        try:
            text = f.read_text(encoding="utf-8", errors="replace")
        except OSError as e:
            out.append({"label": label, "error": str(e)})
            continue
        r = store.put_source(label, text, kind=kind, path=str(f), session=session)
        out.append(r)
    return out
