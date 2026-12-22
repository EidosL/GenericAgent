"""Behaviour tests for plugins.context_mode (distilled from mksglu/context-mode).

Each test pins a caller-visible behaviour: what enters the model context,
what the search reply looks like, and what the CLI round-trip returns.
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from plugins.context_mode import (  # noqa: E402
    C,
    Store,
    batch,
    execute,
    index_file,
    index_text,
    ingest_dir,
    journal_add,
    purge,
    render_search,
    resume,
    stats,
)


@pytest.fixture()
def store(tmp_path):
    s = Store(str(tmp_path / "ctx.db"))
    try:
        yield s
    finally:
        s.close()


def _hits(reply: str) -> int:
    # Every hit line in render_search starts with "[n] "
    return sum(1 for ln in reply.splitlines() if ln.lstrip().startswith("[") and "] " in ln)


# ---------------------------------------------------------------- execute


def test_execute_returns_only_printed_output(store):
    res = execute(store, "x = 1 + 1\nprint('hello-ctx', x)")
    assert res["exit_code"] == 0
    assert "hello-ctx 2" in res["text"]
    assert res["indexed"] is None


def test_execute_failure_surfaces_stderr(store):
    res = execute(store, "import sys\nsys.stderr.write('boom-err\\n')\nraise SystemExit(3)")
    assert res["exit_code"] == 3
    assert "boom-err" in res["text"]


def test_execute_caps_large_output_and_indexes_it(store):
    res = execute(store, "print('MARKER-XYZ ' * 4000)", intent="big marker log")
    assert res["bytes"] > C.OUTPUT_CAP
    assert res["indexed"]
    assert len(res["text"].encode("utf-8")) <= C.OUTPUT_CAP
    assert "ctx_search" in res["text"]
    assert "MARKER-XYZ" in res["text"]
    reply = render_search(store, ["MARKER-XYZ"], labels=[res["indexed"]])
    assert "MARKER-XYZ" in reply


def test_execute_exposes_file_to_script(store, tmp_path):
    f = tmp_path / "data.txt"
    f.write_text("first-line-payload\nrest\n", encoding="utf-8")
    res = execute(store, "import os; print(open(os.environ['CTX_FILE'], encoding='utf-8').readline().strip())", file=str(f))
    assert res["exit_code"] == 0
    assert "first-line-payload" in res["text"]


# ---------------------------------------------------------------- search


def test_index_and_search_ranks_the_relevant_document(store):
    index_text(store, "# React\n\nuseEffect runs after render and cleans up.\n", label="react")
    index_text(store, "# Tailwind\n\nUtility classes for spacing and colour.\n", label="tailwind")
    reply = render_search(store, ["useEffect cleanup"])
    assert 'Query "useEffect cleanup"' in reply
    assert "useEffect" in reply
    assert _hits(reply) >= 1


def test_search_returns_fenced_code_block_whole(store):
    doc = (
        "# Guide\n\n"
        "Intro prose that is not relevant.\n\n"
        "```python\n"
        "def unique_fence_token_42():\n"
        "    return 'inside-fence-42'\n"
        "```\n\n"
        "Trailing prose.\n"
    )
    index_text(store, doc, label="guide")
    reply = render_search(store, ["unique_fence_token_42"])
    assert "unique_fence_token_42" in reply
    assert "inside-fence-42" in reply
    # the snippet must carry the fence marker, not a mid-block cut
    assert "```" in reply


def test_search_respects_label_filter(store):
    index_text(store, "alpha token shared_word\n", label="src-a")
    index_text(store, "beta token shared_word\n", label="src-b")
    reply = render_search(store, ["shared_word"], labels=["src-b"])
    assert "beta token" in reply
    assert "alpha token" not in reply


def test_search_no_hits_is_explicit(store):
    index_text(store, "nothing relevant here\n", label="doc")
    reply = render_search(store, ["zzzz_unmatched_token"])
    assert "No hits" in reply or "0 hit" in reply.lower()
    # allow_tri=False skips trigram substring fallback while allow_tri=True matches
    index_text(store, "RouterToken handler\n", label="tri-doc")
    assert store.search_terms(["outer"], labels=["tri-doc"], allow_tri=False) == []
    assert len(store.search_terms(["outer"], labels=["tri-doc"], allow_tri=True)) == 1


def test_index_file_strips_html(store, tmp_path):
    p = tmp_path / "page.html"
    p.write_text("<html><body><p>html_only_marker_77</p></body></html>", encoding="utf-8")
    res = index_file(store, str(p), label="html-page")
    assert res["chunks"] >= 1
    reply = render_search(store, ["html_only_marker_77"])
    assert "html_only_marker_77" in reply
    assert "<p>" not in reply


def test_search_reply_is_capped(store):
    body = "\n\n".join(f"para {i} shared_cap_word " + "filler " * 120 for i in range(60))
    index_text(store, body, label="big")
    reply = render_search(store, ["shared_cap_word"])
    assert len(reply.encode("utf-8")) <= C.OUTPUT_CAP + 64


# ---------------------------------------------------------------- batch


def test_batch_runs_commands_and_answers_queries(store):
    cmds = [
        f'"{sys.executable}" -c "print(\'suite result: 12 passed\')"',
        f'"{sys.executable}" -c "print(\'build failed at module_xyz\')"',
    ]
    res = batch(store, cmds, ["module_xyz"], limit=2)
    text = res["text"]
    assert "## batch:0" in text and "## batch:1" in text
    assert len(res["labels"]) == 2
    assert "module_xyz" in text


# ---------------------------------------------------------------- journal / resume


def test_journal_and_resume_stay_within_budget(store):
    for i in range(80):
        journal_add(store, f"step {i}: " + "detail " * 20, session="s1")
    journal_add(store, "final-decision-marker", session="s1")
    block = resume(store, session="s1")
    assert len(block.encode("utf-8")) <= C.STATE_BUDGET
    assert "final-decision-marker" in block


# ---------------------------------------------------------------- ingest / stats / purge


def test_ingest_dir_is_incremental(store, tmp_path):
    d = tmp_path / "logs"
    d.mkdir()
    (d / "a.log").write_text("alpha line one\n" * 50, encoding="utf-8")
    (d / "b.log").write_text("beta line two\n" * 50, encoding="utf-8")
    first = ingest_dir(store, str(d), pattern="*.log")
    assert len(first) == 2 and all(not r.get("unchanged") for r in first)
    second = ingest_dir(store, str(d), pattern="*.log")
    assert all(r.get("unchanged") for r in second)
    reply = render_search(store, ["alpha line"])
    assert "alpha line" in reply


def test_stats_and_purge(store):
    index_text(store, "some searchable RouterToken text\n", label="doc1")
    st = stats(store)
    assert st["sources"] >= 1
    assert store.conn.execute("SELECT COUNT(*) FROM chunks_tri").fetchone()[0] >= 1
    purge(store)
    st2 = stats(store)
    assert st2["sources"] == 0
    assert st2["chunks"] == 0
    assert st2["journal_events"] == 0
    assert store.conn.execute("SELECT COUNT(*) FROM chunks_tri").fetchone()[0] == 0
    assert store.search_terms(["outer"], labels=None) == []


def test_list_sources_order_counts_and_index(store):
    assert store.list_sources(limit=6) == []
    r1 = index_text(store, "alpha " * 10, label="s1")
    r2 = index_text(store, ("beta " * 600 + "\n\n") * 8, label="s2")
    r3 = index_text(store, "gamma " * 10, label="s3")
    # Pin identical created_at on s2/s3 to verify id DESC tie-break
    store.conn.execute("UPDATE sources SET created_at = 100.0 WHERE label = 's1'")
    store.conn.execute("UPDATE sources SET created_at = 200.0 WHERE label = 's2'")
    store.conn.execute("UPDATE sources SET created_at = 200.0 WHERE label = 's3'")
    store.conn.execute(
        "INSERT INTO sources(label, kind, path, bytes, sha, created_at, session)"
        " VALUES('s0', 'content', NULL, 0, 'x', 50.0, NULL)"
    )
    store.conn.commit()

    rows = store.list_sources(limit=4)
    assert [r[0] for r in rows] == ["s3", "s2", "s1", "s0"]
    assert all(len(r) == 5 for r in rows)
    assert rows[0][4] == r3["chunks"]
    assert rows[1][4] == r2["chunks"] >= 2  # multi-chunk source
    assert rows[2][4] == r1["chunks"]
    assert rows[3][4] == 0  # source without chunks
    assert store.list_sources(limit=2) == rows[:2]
    assert store.list_sources(limit=0) == []

    # Verify index exists and is used without temp B-tree sort
    plan = store.conn.execute(
        "EXPLAIN QUERY PLAN SELECT id, label, kind, bytes, created_at FROM sources"
        " ORDER BY created_at DESC, id DESC LIMIT ?",
        (6,),
    ).fetchall()
    plan_txt = " ".join(str(p) for p in plan)
    assert "idx_sources_created" in plan_txt
    assert "TEMP B-TREE" not in plan_txt

    # Re-opening an existing DB must be idempotent
    store2 = Store(store.path)
    try:
        assert store2.list_sources(limit=2) == rows[:2]
    finally:
        store2.close()

    # :memory: store must initialize and re-run SCHEMA idempotently
    from plugins.context_mode.store import SCHEMA

    mem = Store(":memory:")
    try:
        mem.conn.executescript(SCHEMA)
        assert mem.list_sources(limit=6) == []
        rm = index_text(mem, "mem hello", label="m1")
        assert mem.list_sources(limit=6)[0][4] == rm["chunks"]
    finally:
        mem.close()


def test_chunks_migration_and_stale_worker_safety(tmp_path):
    import sqlite3
    from plugins.context_mode.store import sha256_text

    # Build a legacy DB without the `chunks` column
    legacy_path = str(tmp_path / "legacy.db")
    conn = sqlite3.connect(legacy_path)
    conn.executescript(
        """
        CREATE TABLE sources(
          id INTEGER PRIMARY KEY AUTOINCREMENT,
          label TEXT NOT NULL UNIQUE,
          kind TEXT NOT NULL DEFAULT 'content',
          path TEXT,
          bytes INTEGER NOT NULL DEFAULT 0,
          sha TEXT,
          created_at REAL NOT NULL,
          session TEXT
        );
        CREATE VIRTUAL TABLE chunks_fts USING fts5(
          body, source_id UNINDEXED, ord UNINDEXED, tokenize='porter unicode61'
        );
        CREATE VIRTUAL TABLE chunks_tri USING fts5(
          body, source_id UNINDEXED, ord UNINDEXED, tokenize='trigram'
        );
        CREATE TABLE journal(
          id INTEGER PRIMARY KEY AUTOINCREMENT,
          session TEXT NOT NULL,
          ts REAL NOT NULL,
          kind TEXT NOT NULL,
          text TEXT NOT NULL
        );
        """
    )
    conn.execute(
        "INSERT INTO sources(label, kind, bytes, sha, created_at) VALUES('old-multi', 'content', 100, 'sha1', 10.0)"
    )
    conn.execute(
        "INSERT INTO sources(label, kind, bytes, sha, created_at) VALUES('old-zero', 'content', 0, 'sha0', 20.0)"
    )
    conn.executemany(
        "INSERT INTO chunks_fts(body, source_id, ord) VALUES(?,?,?)",
        [("chunk a", 1, 0), ("chunk b", 1, 1), ("chunk c", 1, 2)],
    )
    conn.commit()
    conn.close()

    # Opening with new Store migrates schema and backfills exact counts
    s = Store(legacy_path)
    try:
        rows = s.list_sources(limit=10)
        assert [(r[0], r[4]) for r in rows] == [("old-zero", 0), ("old-multi", 3)]
        persisted = dict(s.conn.execute("SELECT label, chunks FROM sources").fetchall())
        assert persisted == {"old-zero": 0, "old-multi": 3}
        assert s.count_sources() == 2

        # Simulate a stale pre-restart worker inserting without `chunks` (gets DEFAULT -1)
        s.conn.execute(
            "INSERT INTO sources(label, kind, bytes, sha, created_at) VALUES('stale-new', 'content', 50, ?, 30.0)",
            (sha256_text("stale body"),),
        )
        sid = s.conn.execute("SELECT id FROM sources WHERE label='stale-new'").fetchone()[0]
        s.conn.executemany(
            "INSERT INTO chunks_fts(body, source_id, ord) VALUES(?,?,?)",
            [("stale 0", sid, 0), ("stale 1", sid, 1)],
        )
        s.conn.commit()

        # list_sources falls back for the -1 row and returns exact count
        assert s.list_sources(limit=1)[0][0] == "stale-new"
        assert s.list_sources(limit=1)[0][4] == 2

        # put_source unchanged branch reads real count and self-heals chunks column
        res = s.put_source("stale-new", "stale body")
        assert res["unchanged"] is True and res["chunks"] == 2
        assert s.conn.execute("SELECT chunks FROM sources WHERE id=?", (sid,)).fetchone()[0] == 2

        # Replacing a source keeps chunks accurate
        res2 = s.put_source("old-multi", "replacement text")
        assert res2["unchanged"] is False and res2["chunks"] == 1
        assert dict((r[0], r[4]) for r in s.list_sources(limit=10))["old-multi"] == 1
    finally:
        s.close()


# ---------------------------------------------------------------- CLI round-trip


def test_cli_index_search_and_resume_roundtrip(tmp_path):
    db = str(tmp_path / "cli.db")
    f = tmp_path / "doc.md"
    f.write_text("# CLI doc\n\nThe cli_roundtrip_marker lives here.\n", encoding="utf-8")
    cli = [sys.executable, str(ROOT / "plugins" / "context_mode" / "cli.py"), "--db", db]
    r = subprocess.run(cli + ["index", str(f), "--label", "cli-doc"], capture_output=True, text=True, encoding="utf-8")
    assert r.returncode == 0, r.stderr
    assert json.loads(r.stdout)["chunks"] >= 1
    r = subprocess.run(cli + ["search", "cli_roundtrip_marker"], capture_output=True, text=True, encoding="utf-8")
    assert r.returncode == 0, r.stderr
    assert "cli_roundtrip_marker" in r.stdout
    r = subprocess.run(cli + ["journal", "cli-note-marker", "--session", "s"], capture_output=True, text=True, encoding="utf-8")
    assert r.returncode == 0, r.stderr
    r = subprocess.run(cli + ["resume", "--session", "s"], capture_output=True, text=True, encoding="utf-8")
    assert r.returncode == 0, r.stderr
    assert "cli-note-marker" in r.stdout


# ---------------------------------------------------------------- retention

def _add_aged(store, label, text, age_seconds, *, now, session=None):
    res = index_text(store, text, label=label, session=session)
    store.conn.execute("UPDATE sources SET created_at=? WHERE label=?", (now - age_seconds, label))
    store.conn.commit()
    return res


def _labels(store):
    return {r[0] for r in store.list_sources(limit=1000)}


def _assert_chunks_consistent(store):
    """chunks_fts / chunks_tri must have no orphan rows and match sources.chunks."""
    fts = dict(store.conn.execute("SELECT source_id, COUNT(*) FROM chunks_fts GROUP BY source_id").fetchall())
    tri = dict(store.conn.execute("SELECT source_id, COUNT(*) FROM chunks_tri GROUP BY source_id").fetchall())
    rows = store.conn.execute("SELECT id, chunks FROM sources").fetchall()
    assert fts == tri
    assert {r[0]: fts.get(r[0], 0) for r in rows} == {r[0]: r[1] for r in rows}
    assert store.stats()["chunks"] == sum(fts.values())


def test_retention_age_eviction_keeps_recent_and_counts_consistent(store):
    now = 1_800_000_000.0
    old_a = _add_aged(store, "old-a", ("alpha " * 300 + "\n\n") * 4, 30 * 86400, now=now)
    old_b = _add_aged(store, "old-b", "beta " * 50, 20 * 86400, now=now)
    _add_aged(store, "new-c", "gamma " * 50, 2 * 86400, now=now)
    store.conn.execute(
        "INSERT INTO journal(session,ts,kind,text) VALUES('s',?,'note','old-journal')",
        (now - 30 * 86400,))
    store.conn.execute(
        "INSERT INTO journal(session,ts,kind,text) VALUES('s',?,'note','new-journal')",
        (now - 60,))
    store.conn.commit()

    res = store.run_retention(now=now, max_age_days=14, max_db_mb=0, keep_min=60, vacuum=False)
    assert res["dry_run"] is False
    assert res["age_evicted"]["sources"] == 2
    assert res["age_evicted"]["chunks"] == old_a["chunks"] + old_b["chunks"]
    assert res["size_evicted"]["sources"] == 0
    assert _labels(store) == {"new-c"}
    assert res["journal_removed"] == 1
    assert [r[0] for r in store.conn.execute("SELECT text FROM journal").fetchall()] == ["new-journal"]
    _assert_chunks_consistent(store)
    # removed content is no longer searchable
    assert store.search_terms(["alpha"], labels=["old-a"]) == []


def test_retention_size_eviction_is_oldest_first(store):
    now = 2_000_000_000.0
    body = "delta " * 400  # identical byte size per source -> deterministic ranking
    for i, age in enumerate([40 * 86400, 30 * 86400, 20 * 86400, 10 * 86400]):
        _add_aged(store, f"s{i}", body, age, now=now)
    live = store._size_info()["live_bytes"]
    assert live > 0
    cap_bytes = live * 0.6
    res = store.run_retention(now=now, max_age_days=0, max_db_mb=cap_bytes / (1024 * 1024),
                              keep_min=60, vacuum=False)
    assert res["age_evicted"]["sources"] == 0
    assert res["size_evicted"]["sources"] == 2
    assert _labels(store) == {"s2", "s3"}  # the two oldest were evicted
    assert res["after"]["live_bytes"] < live
    _assert_chunks_consistent(store)


def test_retention_safety_floor_and_protect_session(store):
    now = 2_000_000_000.0
    _add_aged(store, "very-old", "x " * 40, 10 * 86400, now=now)
    _add_aged(store, "recent", "y " * 40, 30 * 60, now=now)  # inside keep_min floor
    _add_aged(store, "cur-sess", "z " * 40, 10 * 86400, now=now, session="cur")

    res = store.run_retention(now=now, max_age_days=7, max_db_mb=0, keep_min=60,
                              protect_session="cur", vacuum=False)
    assert res["age_evicted"]["sources"] == 1
    assert res["protected_recent"] == 1
    assert res["protected_session"] == 1
    assert _labels(store) == {"recent", "cur-sess"}

    # The size rule must respect the same floor/session protection: with an absurdly
    # small cap it still evicts nothing because the only survivors are protected.
    res2 = store.run_retention(now=now, max_age_days=0, max_db_mb=0.000001,
                               keep_min=60, protect_session="cur", vacuum=False)
    assert res2["size_evicted"]["sources"] == 0
    assert _labels(store) == {"recent", "cur-sess"}


def test_retention_disabled_flags_and_env_overrides(store, monkeypatch):
    now = 2_000_000_000.0
    _add_aged(store, "old", "x " * 40, 100 * 86400, now=now)

    res = store.run_retention(now=now, max_age_days=0, max_db_mb=0, vacuum=False)
    assert res["age_evicted"]["sources"] == 0
    assert res["size_evicted"]["sources"] == 0
    assert res["after"]["sources"] == 1

    from plugins.context_mode.store import retention_config

    monkeypatch.setenv("GA_CTX_RETENTION_DAYS", "0")
    monkeypatch.setenv("GA_CTX_RETENTION_MAX_MB", "0")
    monkeypatch.setenv("GA_CTX_RETENTION_INTERVAL_S", "0")
    cfg = retention_config()
    assert cfg["max_age_days"] == 0 and cfg["max_db_mb"] == 0 and cfg["interval_s"] == 0
    assert store.retention_due(now=now) is False

    monkeypatch.setenv("GA_CTX_RETENTION_DAYS", "1")
    assert retention_config()["max_age_days"] == 1
    assert store.retention_due(now=now) is True

    monkeypatch.setenv("GA_CTX_RETENTION_DAYS", "14")
    assert store.retention_due(now=now) is True  # 100-day-old source is past cutoff


def test_retention_dry_run_idempotent_and_vacuum_reclaims(store):
    now = 2_000_000_000.0
    ages = [30, 29, 13, 12, 11, 10]
    big = ("omega " * 2000 + "\n\n") * 2  # ~24KB each -> real pages to reclaim
    for i, age in enumerate(ages):
        _add_aged(store, f"d{i}", big, age * 86400, now=now)

    before = store.stats()
    dry = store.run_retention(now=now, max_age_days=14, max_db_mb=0, keep_min=60,
                              dry_run=True, vacuum=True)
    assert dry["dry_run"] is True
    assert dry["age_evicted"]["sources"] == 2
    assert dry["after"]["sources"] == 4 and dry["after"]["estimated"] is True
    assert store.stats() == before  # dry run changed nothing
    assert _labels(store) == {f"d{i}" for i in range(6)}

    real = store.run_retention(now=now, max_age_days=14, max_db_mb=0, keep_min=60, vacuum=False)
    assert real["age_evicted"]["sources"] == 2
    assert _labels(store) == {"d2", "d3", "d4", "d5"}
    _assert_chunks_consistent(store)

    again = store.run_retention(now=now, max_age_days=14, max_db_mb=0, keep_min=60, vacuum=False)
    assert again["age_evicted"]["sources"] == 0 and again["size_evicted"]["sources"] == 0
    assert again["after"]["sources"] == 4

    size_before = store._size_info()
    total_before = size_before["file_bytes"] + size_before["wal_bytes"]
    final = store.run_retention(now=now, max_age_days=1, max_db_mb=0, keep_min=60,
                                vacuum=True, vacuum_min_bytes=0, vacuum_min_ratio=0.0)
    assert final["age_evicted"]["sources"] == 4
    assert final["after"]["sources"] == 0
    assert final["vacuum"]["performed"] is True
    assert final["vacuum"]["total_bytes_after"] < total_before
    assert final["after"]["file_bytes"] + final["after"]["wal_bytes"] < total_before
    _assert_chunks_consistent(store)


def test_cli_prune_dry_run_and_apply(tmp_path):
    import time

    db = str(tmp_path / "prune.db")
    s = Store(db)
    try:
        now = time.time()
        _add_aged(s, "old", "alpha " * 60, 30 * 86400, now=now)
        _add_aged(s, "new", "beta " * 60, 60, now=now)
    finally:
        s.close()
    cli = [sys.executable, str(ROOT / "plugins" / "context_mode" / "cli.py"), "--db", db]
    r = subprocess.run(cli + ["prune", "--dry-run", "--days", "7", "--max-mb", "0",
                              "--keep-min", "60"],
                       capture_output=True, text=True, encoding="utf-8")
    assert r.returncode == 0, r.stderr
    out = json.loads(r.stdout)
    assert out["dry_run"] is True and out["age_evicted"]["sources"] == 1
    s2 = Store(db)
    try:
        assert _labels(s2) == {"old", "new"}  # dry run left the DB untouched
    finally:
        s2.close()
    r = subprocess.run(cli + ["prune", "--days", "7", "--max-mb", "0", "--keep-min", "60",
                              "--no-vacuum"],
                       capture_output=True, text=True, encoding="utf-8")
    assert r.returncode == 0, r.stderr
    out = json.loads(r.stdout)
    assert out["dry_run"] is False and out["age_evicted"]["sources"] == 1
    s3 = Store(db)
    try:
        assert _labels(s3) == {"new"}
    finally:
        s3.close()
