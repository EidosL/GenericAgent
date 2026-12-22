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


def _env_int(name: str, default: int) -> int:
    try:
        raw = os.environ.get(name, "")
        if raw == "":
            return default
        return int(raw)
    except (TypeError, ValueError):
        return default


def retention_config() -> dict:
    """Retention thresholds read from env at call time (0 = rule disabled).

    Env vars (all optional, ints, 0 disables):
      GA_CTX_RETENTION_DAYS        max source age in days       (default 14)
      GA_CTX_RETENTION_MAX_MB      live DB size cap in MiB       (default 100)
      GA_CTX_RETENTION_KEEP_MIN    safety floor in minutes       (default 60)
      GA_CTX_RETENTION_INTERVAL_S  min seconds between auto runs (default 3600)
      GA_CTX_RETENTION_VACUUM      1 = auto VACUUM, 0 = off      (default 1)
    """
    return {
        "max_age_days": max(0, _env_int("GA_CTX_RETENTION_DAYS", C.RETENTION_DAYS)),
        "max_db_mb": max(0, _env_int("GA_CTX_RETENTION_MAX_MB", C.RETENTION_MAX_MB)),
        "keep_min": max(0, _env_int("GA_CTX_RETENTION_KEEP_MIN", C.RETENTION_KEEP_MIN)),
        "interval_s": max(0, _env_int("GA_CTX_RETENTION_INTERVAL_S", C.RETENTION_INTERVAL_S)),
        "vacuum": _env_int("GA_CTX_RETENTION_VACUUM", C.RETENTION_VACUUM) != 0,
    }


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

    # -- retention (automatic time-and-size based cleanup) ---------------
    def _size_info(self) -> dict:
        """Cheap PRAGMA-only view of on-disk size (no table scans). :memory: -> zeros."""
        out = {"page_size": 0, "page_count": 0, "freelist_count": 0,
               "live_bytes": 0, "file_bytes": 0, "wal_bytes": 0}
        if self.path == ":memory:":
            return out
        try:
            ps = int(self.conn.execute("PRAGMA page_size").fetchone()[0])
            pc = int(self.conn.execute("PRAGMA page_count").fetchone()[0])
            fl = int(self.conn.execute("PRAGMA freelist_count").fetchone()[0])
        except sqlite3.Error:
            ps = pc = fl = 0
        try:
            fb = os.path.getsize(self.path)
        except OSError:
            fb = 0
        try:
            wb = os.path.getsize(self.path + "-wal")
        except OSError:
            wb = 0
        out.update(page_size=ps, page_count=pc, freelist_count=fl,
                   live_bytes=max(0, pc - fl) * ps, file_bytes=fb, wal_bytes=wb)
        return out

    def retention_due(self, *, now: float | None = None, cfg: dict | None = None) -> bool:
        """Cheap threshold probe: indexed MIN(created_at) + PRAGMAs, no full scans."""
        cfg = cfg or retention_config()
        now = time.time() if now is None else float(now)
        if cfg["max_age_days"] <= 0 and cfg["max_db_mb"] <= 0:
            return False
        try:
            if cfg["max_age_days"] > 0:
                cutoff = now - max(cfg["max_age_days"] * 86400.0, cfg["keep_min"] * 60.0)
                row = self.conn.execute("SELECT MIN(created_at) FROM sources").fetchone()
                if row and row[0] is not None and row[0] < cutoff:
                    return True
            if cfg["max_db_mb"] > 0:
                sz = self._size_info()
                live = sz["live_bytes"] or (sz["file_bytes"] + sz["wal_bytes"])
                if live > cfg["max_db_mb"] * 1024 * 1024:
                    return True
        except sqlite3.Error:
            return False
        return False

    def run_retention(self, *, now: float | None = None, max_age_days: int | None = None,
                      max_db_mb: float | None = None, keep_min: int | None = None,
                      protect_session: str | None = None, dry_run: bool = False,
                      vacuum: bool | None = None,
                      vacuum_min_bytes: int | None = None,
                      vacuum_min_ratio: float | None = None) -> dict:
        """Automatic time-and-size based cleanup.

        1. Age rule: evict sources older than max_age_days (0 = off).
        2. Size rule: if the live DB is still above max_db_mb, evict oldest sources
           first until the estimated live size fits (0 = off).
        Safety: sources younger than keep_min minutes and sources belonging to
        protect_session are never evicted. One transaction deletes sources +
        their chunks_fts/chunks_tri rows + old journal rows. VACUUM runs only
        after real deletions and only when free pages are significant.
        """
        cfg = retention_config()
        now = time.time() if now is None else float(now)
        days = cfg["max_age_days"] if max_age_days is None else max(0, int(max_age_days))
        max_mb = cfg["max_db_mb"] if max_db_mb is None else max(0.0, float(max_db_mb))
        keep_min = cfg["keep_min"] if keep_min is None else max(0, int(keep_min))
        do_vacuum = cfg["vacuum"] if vacuum is None else bool(vacuum)
        vmin_b = C.VACUUM_MIN_BYTES if vacuum_min_bytes is None else int(vacuum_min_bytes)
        vmin_r = C.VACUUM_MIN_RATIO if vacuum_min_ratio is None else float(vacuum_min_ratio)

        age_cutoff = now - days * 86400.0 if days > 0 else None
        keep_cutoff = now - keep_min * 60.0 if keep_min > 0 else None

        size_before = self._size_info()
        before = self.stats()
        before["live_bytes"] = size_before["live_bytes"]
        before["file_bytes"] = size_before["file_bytes"]
        before["wal_bytes"] = size_before["wal_bytes"]

        rows = self.conn.execute(
            "SELECT id, label, bytes, created_at, session, chunks FROM sources"
            " ORDER BY created_at ASC, id ASC"
        ).fetchall()
        unknown = [r[0] for r in rows if r[5] is None or r[5] < 0]
        cnt_map: dict[int, int] = {}
        for i in range(0, len(unknown), 400):
            part = unknown[i:i + 400]
            marks = ",".join("?" * len(part))
            cnt_map.update(dict(self.conn.execute(
                f"SELECT source_id, COUNT(*) FROM chunks_fts WHERE source_id IN ({marks})"
                " GROUP BY source_id", part).fetchall()))

        def nchunks(r):
            return cnt_map.get(r[0], 0) if (r[5] is None or r[5] < 0) else int(r[5])

        protected_recent = 0
        protected_session = 0
        age_ids: list[tuple] = []
        survivors: list[tuple] = []
        eligible: list[tuple] = []  # non-protected survivors, oldest first (size-rule candidates)
        for r in rows:
            _sid, _label, _b, created, sess, _ch = r
            if protect_session and sess == protect_session:
                protected_session += 1
                survivors.append(r)
                continue
            if keep_cutoff is not None and created >= keep_cutoff:
                protected_recent += 1
                survivors.append(r)
                continue
            if age_cutoff is not None and created < age_cutoff:
                age_ids.append(r)
            else:
                survivors.append(r)
                eligible.append(r)

        total_indexed = sum(int(r[2] or 0) for r in rows)
        live = size_before["live_bytes"] or (size_before["file_bytes"] + size_before["wal_bytes"])
        ratio = (live / total_indexed) if total_indexed > 0 else 0.0
        freed_est = 0.0
        if ratio:
            freed_est += sum(int(r[2] or 0) for r in age_ids) * ratio
        est_live = live - freed_est

        size_ids: list[tuple] = []
        if max_mb > 0 and ratio > 0:
            cap = max_mb * 1024 * 1024
            evict_ids: set[int] = set()
            for r in eligible:  # oldest first; protected sources are never eligible
                if est_live <= cap:
                    break
                est_live -= int(r[2] or 0) * ratio
                freed_est += int(r[2] or 0) * ratio
                evict_ids.add(r[0])
            size_ids = [r for r in eligible if r[0] in evict_ids]
            if evict_ids:
                survivors = [r for r in survivors if r[0] not in evict_ids]
        est_live = max(0.0, est_live)

        def summarize(items):
            return {"sources": len(items),
                    "chunks": sum(nchunks(r) for r in items),
                    "bytes": sum(int(r[2] or 0) for r in items)}

        age_sum = summarize(age_ids)
        size_sum = summarize(size_ids)
        all_evict = age_ids + size_ids

        jcut = None
        if age_cutoff is not None:
            jcut = age_cutoff
        if size_ids:
            newest_size_ts = max(r[3] for r in size_ids)
            jcut = newest_size_ts if jcut is None else max(jcut, newest_size_ts)
        journal_removed = 0
        if jcut is not None:
            journal_removed = int(self.conn.execute(
                "SELECT COUNT(*) FROM journal WHERE ts < ?", (jcut,)).fetchone()[0])

        vacuum_info: dict = {"performed": False, "skipped": True, "reason": None,
                             "ms": 0.0,
                             "file_bytes_before": size_before["file_bytes"],
                             "file_bytes_after": size_before["file_bytes"],
                             "total_bytes_before": size_before["file_bytes"] + size_before["wal_bytes"],
                             "total_bytes_after": size_before["file_bytes"] + size_before["wal_bytes"]}

        if dry_run:
            freelist_bytes = size_before["freelist_count"] * size_before["page_size"]
            total_bytes = size_before["page_count"] * size_before["page_size"]
            freelist_est = freelist_bytes + int(round(freed_est))
            total_est = max(1, total_bytes)
            would = bool(do_vacuum and all_evict and freelist_est >= vmin_b
                         and freelist_est / total_est >= vmin_r)
            vacuum_info.update(
                skipped=not would,
                reason=None if would else ("disabled" if not do_vacuum else
                                           "nothing_deleted" if not all_evict else
                                           "below_threshold"),
                would_run=would,
                estimated_freelist_bytes=freelist_est,
            )
            after = {
                "sources": before["sources"] - age_sum["sources"] - size_sum["sources"],
                "chunks": before["chunks"] - age_sum["chunks"] - size_sum["chunks"],
                "indexed_bytes": before["indexed_bytes"] - age_sum["bytes"] - size_sum["bytes"],
                "journal_events": before["journal_events"] - journal_removed,
                "live_bytes": int(round(est_live)),
                "file_bytes": before["file_bytes"],
                "wal_bytes": before["wal_bytes"],
                "estimated": True,
            }
        else:
            if all_evict or (jcut is not None and journal_removed):
                ids = [r[0] for r in all_evict]
                with self.conn:
                    for i in range(0, len(ids), 400):
                        part = ids[i:i + 400]
                        marks = ",".join("?" * len(part))
                        self.conn.execute(f"DELETE FROM chunks_fts WHERE source_id IN ({marks})", part)
                        self.conn.execute(f"DELETE FROM chunks_tri WHERE source_id IN ({marks})", part)
                        self.conn.execute(f"DELETE FROM sources WHERE id IN ({marks})", part)
                    if jcut is not None and journal_removed:
                        self.conn.execute("DELETE FROM journal WHERE ts < ?", (jcut,))
            deleted_any = bool(all_evict or journal_removed)
            opt_ms = 0.0
            if do_vacuum and deleted_any:
                # FTS5 deletes only leave tombstones; 'optimize' merges the segments so the
                # freed pages actually reach the freelist (measured on a real DB copy:
                # 117.7 MB live with tombstones -> 43.4 MB live after optimize).
                t0 = time.perf_counter()
                try:
                    self.conn.commit()
                    for tbl in ("chunks_fts", "chunks_tri"):
                        self.conn.execute(f"INSERT INTO {tbl}({tbl}) VALUES('optimize')")
                    self.conn.commit()
                except sqlite3.Error as e:
                    vacuum_info["optimize_error"] = f"{type(e).__name__}: {e}"
                opt_ms = round((time.perf_counter() - t0) * 1000.0, 2)
            # Fold the WAL into the main file: in WAL mode pages freed by this session
            # are not visible in PRAGMA freelist_count until a checkpoint, and an
            # unchecked WAL would otherwise keep the deleted bytes on disk.
            try:
                self.conn.commit()
                self.conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            except sqlite3.Error:
                pass
            vacuum_info["optimize_ms"] = opt_ms
            size_del = self._size_info()
            freelist_bytes = size_del["freelist_count"] * size_del["page_size"]
            total_bytes = size_del["page_count"] * size_del["page_size"]
            if not do_vacuum:
                vacuum_info["reason"] = "disabled"
            elif not deleted_any:
                vacuum_info["reason"] = "nothing_deleted"
            elif freelist_bytes < vmin_b or (total_bytes > 0 and freelist_bytes / total_bytes < vmin_r):
                vacuum_info["reason"] = "below_threshold"
            else:
                t0 = time.perf_counter()
                try:
                    self.conn.commit()
                    self.conn.execute("VACUUM")
                    try:
                        self.conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
                    except sqlite3.Error:
                        pass
                    vacuum_info.update(performed=True, skipped=False, reason=None)
                except sqlite3.Error as e:
                    vacuum_info.update(skipped=True, reason="error",
                                       error=f"{type(e).__name__}: {e}")
                vacuum_info["ms"] = round((time.perf_counter() - t0) * 1000.0, 2)
                vacuum_info["file_bytes_after"] = self._size_info()["file_bytes"]
            size_after = self._size_info()
            vacuum_info["total_bytes_after"] = size_after["file_bytes"] + size_after["wal_bytes"]
            after = self.stats()
            after["live_bytes"] = size_after["live_bytes"]
            after["file_bytes"] = size_after["file_bytes"]
            after["wal_bytes"] = size_after["wal_bytes"]

        return {
            "dry_run": dry_run,
            "now": now,
            "rules": {"max_age_days": days, "max_db_mb": max_mb,
                      "keep_min": keep_min, "vacuum": do_vacuum},
            "before": before,
            "age_evicted": age_sum,
            "size_evicted": size_sum,
            "journal_removed": journal_removed,
            "protected_recent": protected_recent,
            "protected_session": protected_session,
            "after": after,
            "vacuum": vacuum_info,
        }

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
