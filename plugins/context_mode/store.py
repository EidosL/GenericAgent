"""SQLite + FTS5 store for context_mode (stdlib only)."""
from __future__ import annotations

import hashlib
import os
import sqlite3
import time
from pathlib import Path

from . import constants as C
from .textutil import chunk_text, utf8_len

SCHEMA = """
CREATE TABLE IF NOT EXISTS sources(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  label TEXT NOT NULL UNIQUE,
  kind TEXT NOT NULL DEFAULT 'content',
  path TEXT,
  bytes INTEGER NOT NULL DEFAULT 0,
  sha TEXT,
  created_at REAL NOT NULL,
  session TEXT,
  chunks INTEGER NOT NULL DEFAULT -1
);
CREATE INDEX IF NOT EXISTS idx_sources_created ON sources(created_at DESC, id DESC);
CREATE VIRTUAL TABLE IF NOT EXISTS chunks_fts USING fts5(
  body, source_id UNINDEXED, ord UNINDEXED, tokenize='porter unicode61'
);
CREATE VIRTUAL TABLE IF NOT EXISTS chunks_tri USING fts5(
  body, source_id UNINDEXED, ord UNINDEXED, tokenize='trigram'
);
CREATE TABLE IF NOT EXISTS journal(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  session TEXT NOT NULL,
  ts REAL NOT NULL,
  kind TEXT NOT NULL,
  text TEXT NOT NULL
);
"""


def default_db_path() -> str:
    env = os.environ.get("CTX_MODE_DB")
    if env:
        return env
    return str(Path.home() / C.DEFAULT_DB_DIRNAME / C.DEFAULT_DB_NAME)


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8", "replace")).hexdigest()


class Store:
    def __init__(self, path: str | None = None) -> None:
        self.path = path or default_db_path()
        if self.path != ":memory:":
            Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(self.path, timeout=10.0)
        self.conn.execute("PRAGMA busy_timeout=5000")
        if self.path != ":memory:":
            self.conn.execute("PRAGMA journal_mode=WAL")
            self.conn.execute("PRAGMA synchronous=NORMAL")
            self.conn.execute("PRAGMA journal_size_limit=16777216")
        self.conn.executescript(SCHEMA)
        self._migrate_chunks_column()
        self.conn.commit()

    def _migrate_chunks_column(self) -> None:
        cols = {r[1] for r in self.conn.execute("PRAGMA table_info(sources)").fetchall()}
        if "chunks" not in cols:
            self.conn.execute("ALTER TABLE sources ADD COLUMN chunks INTEGER NOT NULL DEFAULT -1")
            self.conn.commit()
        missing = [r[0] for r in self.conn.execute(
            "SELECT id FROM sources WHERE chunks < 0"
        ).fetchall()]
        if missing:
            # Single scan of chunks_fts in the same read snapshot to backfill legacy/unknown rows.
            counts = dict(self.conn.execute(
                "SELECT source_id, COUNT(*) FROM chunks_fts GROUP BY source_id"
            ).fetchall())
            self.conn.executemany(
                "UPDATE sources SET chunks=? WHERE id=? AND chunks < 0",
                [(counts.get(sid, 0), sid) for sid in missing],
            )
            self.conn.commit()

    # -- sources ---------------------------------------------------------
    def get_source(self, label: str):
        return self.conn.execute(
            "SELECT id,label,kind,path,bytes,sha,created_at,session FROM sources WHERE label=?",
            (label,),
        ).fetchone()

    def put_source(self, label: str, text: str, kind: str = "content", path: str | None = None,
                   session: str | None = None) -> dict:
        sha = sha256_text(text)
        old = self.get_source(label)
        if old is not None and old[5] == sha:
            n = self.conn.execute("SELECT chunks FROM sources WHERE id=?", (old[0],)).fetchone()[0]
            if n < 0:
                n = self.conn.execute(
                    "SELECT COUNT(*) FROM chunks_fts WHERE source_id=?", (old[0],)
                ).fetchone()[0]
                self.conn.execute("UPDATE sources SET chunks=? WHERE id=? AND chunks < 0", (n, old[0]))
                self.conn.commit()
            return {"label": label, "chunks": n, "bytes": old[4], "unchanged": True}
        chunks = chunk_text(text, C.MAX_CHUNK_BYTES)
        if old is not None:
            self.delete_source(label)
        cur = self.conn.execute(
            "INSERT INTO sources(label,kind,path,bytes,sha,created_at,session,chunks) VALUES(?,?,?,?,?,?,?,?)",
            (label, kind, path, utf8_len(text), sha, time.time(), session, len(chunks)),
        )
        sid = cur.lastrowid
        rows = [(c, sid, i) for i, c in enumerate(chunks)]
        self.conn.executemany("INSERT INTO chunks_fts(body,source_id,ord) VALUES(?,?,?)", rows)
        self.conn.executemany("INSERT INTO chunks_tri(body,source_id,ord) VALUES(?,?,?)", rows)
        self.conn.commit()
        return {"label": label, "chunks": len(chunks), "bytes": utf8_len(text), "unchanged": False}

    def delete_source(self, label: str) -> bool:
        row = self.get_source(label)
        if row is None:
            return False
        self.conn.execute("DELETE FROM chunks_fts WHERE source_id=?", (row[0],))
        self.conn.execute("DELETE FROM chunks_tri WHERE source_id=?", (row[0],))
        self.conn.execute("DELETE FROM sources WHERE id=?", (row[0],))
        self.conn.commit()
        return True

    def count_sources(self) -> int:
        return self.conn.execute("SELECT COUNT(*) FROM sources").fetchone()[0]

    def list_sources(self, limit: int = 50) -> list[tuple]:
        rows = self.conn.execute(
            "SELECT id, label, kind, bytes, created_at, chunks FROM sources"
            " ORDER BY created_at DESC, id DESC LIMIT ?",
            (limit,),
        ).fetchall()
        if not rows:
            return []
        missing = [r[0] for r in rows if r[5] < 0]
        cnt: dict[int, int] = {}
        if missing:
            marks = ",".join("?" * len(missing))
            cnt = dict(self.conn.execute(
                f"SELECT source_id, COUNT(*) FROM chunks_fts WHERE source_id IN ({marks}) GROUP BY source_id",
                missing,
            ).fetchall())
        return [(r[1], r[2], r[3], r[4], cnt.get(r[0], 0) if r[5] < 0 else r[5]) for r in rows]

    # -- search ----------------------------------------------------------
    def _match(self, expr: str, ids: list[int] | None, limit: int,
               table: str = "chunks_fts") -> list[tuple]:
        sql = ("SELECT f.source_id, f.ord, f.body, bm25(%s) AS score"
               " FROM %s f WHERE %s MATCH ?") % (table, table, table)
        params: list = [expr]
        if ids is not None:
            sql += " AND f.source_id IN (%s)" % ",".join("?" * len(ids))
            params.extend(ids)
        sql += " ORDER BY score LIMIT ?"
        params.append(limit)
        try:
            return self.conn.execute(sql, params).fetchall()
        except sqlite3.OperationalError:
            return []

    def search_terms(self, terms: list[str], labels: list[str] | None = None,
                     limit: int = C.SEARCH_REPLY_HITS, allow_tri: bool = True) -> list[tuple]:
        """Return rows (source_id, ord, body, score); AND first, then OR."""
        if not terms:
            return []
        ids: list[int] | None = None
        if labels is not None:
            marks = ",".join("?" * len(labels))
            ids = [r[0] for r in self.conn.execute(
                f"SELECT id FROM sources WHERE label IN ({marks})", labels).fetchall()]
            if not ids:
                return []
        quoted = ['"' + t.replace('"', '""') + '"' for t in terms]
        rows = self._match(" AND ".join(quoted), ids, limit)
        if not rows and len(quoted) > 1:
            rows = self._match(" OR ".join(quoted), ids, limit)
        if not rows and allow_tri:
            # substring fallback (port of upstream chunks_tri): trigram index over
            # identifiers / partial words, e.g. "route" finds "Router".
            tri = ['"' + t.replace('"', '""') + '"' for t in terms if len(t) >= 3]
            if tri:
                rows = self._match(" OR ".join(tri), ids, limit, table="chunks_tri")
        return rows

    def label_of(self, source_id: int) -> str:
        r = self.conn.execute("SELECT label FROM sources WHERE id=?", (source_id,)).fetchone()
        return r[0] if r else f"#{source_id}"

    # -- journal ---------------------------------------------------------
    def journal_add(self, session: str, kind: str, text: str) -> None:
        self.conn.execute(
            "INSERT INTO journal(session,ts,kind,text) VALUES(?,?,?,?)",
            (session, time.time(), kind, text),
        )
        self.conn.commit()

    def journal_tail(self, session: str | None = None, limit: int = 20) -> list[tuple]:
        if session is None:
            return self.conn.execute(
                "SELECT session,ts,kind,text FROM journal ORDER BY id DESC LIMIT ?", (limit,)
            ).fetchall()
        return self.conn.execute(
            "SELECT session,ts,kind,text FROM journal WHERE session=? ORDER BY id DESC LIMIT ?",
            (session, limit),
        ).fetchall()

    # -- maintenance -----------------------------------------------------
    def stats(self) -> dict:
        s = self.conn.execute("SELECT COUNT(*), COALESCE(SUM(bytes),0) FROM sources").fetchone()
        c = self.conn.execute("SELECT COUNT(*) FROM chunks_fts").fetchone()[0]
        j = self.conn.execute("SELECT COUNT(*) FROM journal").fetchone()[0]
        return {"sources": s[0], "chunks": c, "indexed_bytes": s[1], "journal_events": j,
                "db_path": self.path}

    def purge(self) -> dict:
        s = self.conn.execute("SELECT COUNT(*) FROM sources").fetchone()[0]
        self.conn.execute("DELETE FROM chunks_fts")
        self.conn.execute("DELETE FROM chunks_tri")
        self.conn.execute("DELETE FROM sources")
        self.conn.execute("DELETE FROM journal")
        self.conn.commit()
        return {"removed_sources": s}

    def close(self) -> None:
        try:
            self.conn.close()
        except Exception:
            pass
