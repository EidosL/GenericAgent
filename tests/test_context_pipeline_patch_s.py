"""Patch S / context_pipeline 回归测试（E2E 缺陷修复：trimmed journal + 文案）。

覆盖用户视角缺陷：
1. note_trimmed 必须能从 llmcore 传入的 json.dumps 转义文本中提取 source；
2. 真实修剪（trim_messages_history）后 journal 出现 trimmed 记录，
   resume_block 明确提示可用 context_search 找回；
3. 信封 / 空命中文案说明上下文库只含“工具已返回并入库”的片段；
4. 完整场景：被修剪掉的已入库片段可用 context_search 找回。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import context_pipeline as cp  # noqa: E402
from plugins.context_mode.constants import STATE_BUDGET  # noqa: E402

DEEP_MARKER = "DEEP-FRAGMENT-9F3A2C order=ORD-88213 gateway_timeout"


def _big_log(n_lines: int = 1800) -> str:
    lines = []
    for i in range(n_lines):
        if i == 1200:
            lines.append("2026-12-18T01:00:00Z ERROR " + DEEP_MARKER)
        else:
            lines.append(f"2026-12-18T00:{i % 60:02d}:00Z INFO heartbeat worker_{i % 7} ok latency_ms={i % 400}")
    return "\n".join(lines) + "\n"


def _label_of(envelope: str) -> str:
    return cp._SOURCE_IN_BOX_RE.search(envelope).group(1)


def _make_envelope(tmp_path, session="ga-pytest-1"):
    db = str(tmp_path / "ctx.db")
    env = cp.shape_tool_result("code_run", _big_log(), question="分析这份日志的异常",
                               session=session, db_path=db)
    assert env.startswith(cp.ENVELOPE_MARK)
    assert DEEP_MARKER not in env  # 深层片段不在信封预览里
    return db, session, env, _label_of(env)


def test_note_trimmed_extracts_source_from_json_escaped_message(tmp_path):
    db, session, env, label = _make_envelope(tmp_path)
    # llmcore 实际传入的形态：json.dumps(message)；引号会被转义成 \"
    escaped = json.dumps({"role": "user", "content": env}, ensure_ascii=False)
    assert 'source=\\"' in escaped and 'source="' not in escaped
    n = cp.note_trimmed([escaped], session=session, db_path=db)
    assert n == 1
    rows = cp.get_store(db).conn.execute(
        "SELECT kind,text FROM journal WHERE session=? AND kind='trimmed'", (session,)).fetchall()
    assert len(rows) == 1
    assert label in rows[0][1]
    assert "context_search" in rows[0][1]

    # ensure_ascii=True 的转义形态同样可提取
    escaped_ascii = json.dumps({"role": "user", "content": env}, ensure_ascii=True)
    assert set(cp._SOURCE_IN_BOX_RE.findall(escaped_ascii)) == {label}


def test_note_trimmed_rejects_non_envelope_and_unknown_source_and_dedupes(tmp_path):
    db, session, env, label = _make_envelope(tmp_path)
    assert cp.note_trimmed(["just plain text"], session=session, db_path=db) == 0
    fake = env.replace(label, "code_run:deadbeefdeadbeef")
    assert cp.note_trimmed([json.dumps({"content": fake}, ensure_ascii=False)],
                           session=session, db_path=db) == 0
    escaped = json.dumps({"role": "user", "content": env}, ensure_ascii=False)
    assert cp.note_trimmed([escaped], session=session, db_path=db) == 1
    assert cp.note_trimmed([escaped], session=session, db_path=db) == 1  # 去重，不重复写
    cnt = cp.get_store(db).conn.execute(
        "SELECT COUNT(*) FROM journal WHERE session=? AND kind='trimmed'", (session,)).fetchone()[0]
    assert cnt == 1


def test_resume_block_explicitly_hints_context_search_for_trimmed(tmp_path):
    db, session, env, label = _make_envelope(tmp_path)
    escaped = json.dumps({"role": "user", "content": env}, ensure_ascii=False)
    cp.note_trimmed([escaped], session=session, db_path=db)
    rb = cp.resume_block(session=session, db_path=db)
    assert "<context_mode_state>" in rb and "</context_mode_state>" in rb
    assert "[trimmed]" in rb
    assert label in rb                       # 未被 160B 截断吃掉
    assert "context_search" in rb and "找回" in rb
    assert "工具已返回" in rb                 # 来源范围提示
    assert len(rb.encode("utf-8")) <= STATE_BUDGET


def test_envelope_and_empty_search_explain_source_scope(tmp_path):
    db, session, env, label = _make_envelope(tmp_path)
    assert "来源范围" in env and "工具已返回" in env and "不含未读取的文件" in env

    miss = cp.search(["zzzz_unmatched_token"], source=label, session=session, db_path=db)
    assert "No hits" in miss
    assert "工具已返回" in miss and "不含未读取的文件" in miss

    bad_src = cp.search(["zzzz_unmatched_token"], source="no-such-source", session=session, db_path=db)
    assert "No hits" in bad_src and "未匹配到任何已入库来源" in bad_src

    empty_db = str(tmp_path / "empty.db")
    empty_hit = cp.search(["anything"], db_path=empty_db)
    assert "No hits" in empty_hit and "工具已返回" in empty_hit

    no_q = cp.search([])
    assert "需要非空 queries" in no_q and "工具已返回" in no_q


def test_trimmed_fragment_recovered_via_context_search(tmp_path):
    db, session, env, label = _make_envelope(tmp_path)
    # 历史被修剪：信封消息只以 json.dumps 转义文本离开上下文
    escaped = json.dumps({"role": "user", "content": env}, ensure_ascii=False)
    assert cp.note_trimmed([escaped], session=session, db_path=db) == 1

    rb = cp.resume_block(session=session, db_path=db)
    assert label in rb and "[trimmed]" in rb and "context_search" in rb

    out = cp.search(["DEEP-FRAGMENT-9F3A2C"], source=label, session=session, db_path=db)
    assert "DEEP-FRAGMENT-9F3A2C" in out and "ORD-88213" in out
    assert len(out.encode("utf-8")) <= cp.reply_cap()


def test_llmcore_trim_messages_history_writes_trimmed_journal(tmp_path, monkeypatch):
    db, session, env, label = _make_envelope(tmp_path, session="ga-trim-e2e")
    monkeypatch.setenv("CTX_MODE_DB", db)

    import llmcore

    class Sess:
        context_win = 60          # cap = 180 chars -> 必然触发修剪
        trim_keep_rate = 0.6
        trim_keep_prefix = 0
        cut_msg_interval = 9999   # 不裁历史标签
        ctx_session = session

    history = [{"role": "user", "content": env}]
    for i in range(12):
        history.append({"role": "user" if i % 2 == 0 else "assistant", "content": f"short msg {i}"})
    llmcore.trim_messages_history(history, Sess())

    rows = cp.get_store(db).conn.execute(
        "SELECT kind,text FROM journal WHERE session=? AND kind='trimmed'", (session,)).fetchall()
    assert rows, "real history trim must write a trimmed journal row"
    assert label in rows[0][1] and "context_search" in rows[0][1]
    rb = cp.resume_block(session=session, db_path=db)
    assert "[trimmed]" in rb and label in rb and "context_search" in rb


# --- search() 会话隔离 + 坏 db_path 不崩溃（Patch S 缺陷修复回归） ------------

OTHER_MARKER = "OTHER-SESSION-SECRET-7B1E order=ORD-99999"


def _ingest_other_session(db: str, session: str = "ga-pytest-other") -> str:
    lines = []
    for i in range(1800):
        lines.append(f"2026-12-18T00:{i % 60:02d}:00Z ERROR " + OTHER_MARKER if i == 1200
                     else f"2026-12-18T00:{i % 60:02d}:00Z INFO heartbeat other_{i} ok")
    env = cp.shape_tool_result("code_run", "\n".join(lines) + "\n",
                               question="other session log", session=session, db_path=db)
    assert env.startswith(cp.ENVELOPE_MARK)
    return _label_of(env)


def test_search_unknown_session_does_not_fall_back_to_global(tmp_path):
    db, session, _env, _label = _make_envelope(tmp_path, session="ga-pytest-1")
    out = cp.search(["DEEP-FRAGMENT-9F3A2C"], session="ga-pytest-UNKNOWN", db_path=db)
    assert out.startswith("No hits")
    assert DEEP_MARKER not in out
    assert "ga-pytest-UNKNOWN" in out


def test_search_session_isolation_between_known_sessions(tmp_path):
    db, _s1, _env1, _lab1 = _make_envelope(tmp_path, session="ga-pytest-1")
    _ingest_other_session(db, session="ga-pytest-other")

    out_a = cp.search(["DEEP-FRAGMENT-9F3A2C"], session="ga-pytest-1", db_path=db)
    assert DEEP_MARKER in out_a
    assert OTHER_MARKER not in out_a

    out_b = cp.search(["OTHER-SESSION-SECRET-7B1E"], session="ga-pytest-other", db_path=db)
    assert OTHER_MARKER in out_b
    assert DEEP_MARKER not in out_b

    # 全局（无 session）与空 session 保持原有行为：可检索全部已入库片段
    assert DEEP_MARKER in cp.search(["DEEP-FRAGMENT-9F3A2C"], session=None, db_path=db)
    assert DEEP_MARKER in cp.search(["DEEP-FRAGMENT-9F3A2C"], session="", db_path=db)


def test_search_explicit_source_ignores_session(tmp_path):
    db, _session, _env, label = _make_envelope(tmp_path, session="ga-pytest-1")
    out = cp.search(["DEEP-FRAGMENT-9F3A2C"], source=label,
                    session="ga-pytest-UNKNOWN", db_path=db)
    assert DEEP_MARKER in out


def test_search_directory_db_path_returns_error_not_crash(tmp_path):
    out = cp.search(["anything"], db_path=str(tmp_path))  # 目录而非文件
    assert "error" in out.lower()
    assert "OperationalError" in out
    assert repr(str(tmp_path)) in out  # repr 转义反斜杠，故用 repr 比对


@pytest.mark.parametrize("exc", [
    pytest.param(__import__("sqlite3").OperationalError("unable to open database file"), id="operational"),
    pytest.param(OSError("permission denied"), id="oserror"),
])
def test_search_get_store_failure_returns_error_not_crash(monkeypatch, exc):
    def _boom(db_path=None):
        raise exc
    monkeypatch.setattr(cp, "get_store", _boom)
    out = cp.search(["anything"], db_path="C:/nope/ctx.db")
    assert "error" in out.lower()
    assert type(exc).__name__ in out


# ---------------------------------------------------------------- retention scheduler

def test_retention_scheduler_background_throttle_and_fail_soft(tmp_path, monkeypatch):
    import time

    db = str(tmp_path / "ret.db")
    env = cp.shape_tool_result("code_run", _big_log(), question="分析日志",
                               session="ga-old-session", db_path=db)
    assert env.startswith(cp.ENVELOPE_MARK)
    store = cp.get_store(db)
    assert store.count_sources() == 1
    store.conn.execute("UPDATE sources SET created_at=?", (time.time() - 30 * 86400,))
    store.conn.commit()

    monkeypatch.setenv("GA_CTX_RETENTION_DAYS", "7")
    monkeypatch.setenv("GA_CTX_RETENTION_MAX_MB", "0")
    monkeypatch.setenv("GA_CTX_RETENTION_KEEP_MIN", "60")
    monkeypatch.setenv("GA_CTX_RETENTION_INTERVAL_S", "3600")
    cp._RETENTION_LAST.clear()
    try:
        # due -> schedules once in a background thread; second call within interval is throttled
        assert cp.maybe_schedule_retention(db, "ga-current-session") is True
        assert cp.maybe_schedule_retention(db, "ga-current-session") is False
        deadline = time.time() + 10
        while time.time() < deadline and cp.get_store(db).count_sources() != 0:
            time.sleep(0.05)
        assert cp.get_store(db).count_sources() == 0
        _assert_no_orphans(cp.get_store(db))

        # env interval 0 disables automatic retention entirely
        cp._RETENTION_LAST.clear()
        monkeypatch.setenv("GA_CTX_RETENTION_INTERVAL_S", "0")
        assert cp.maybe_schedule_retention(db, "x") is False

        # fail-soft: an unusable path must not raise
        cp._RETENTION_LAST.clear()
        monkeypatch.setenv("GA_CTX_RETENTION_INTERVAL_S", "3600")
        assert cp.maybe_schedule_retention(str(tmp_path)) is False
    finally:
        cp._RETENTION_LAST.clear()


def _assert_no_orphans(store):
    rows = store.conn.execute("SELECT COUNT(*) FROM chunks_fts").fetchone()[0]
    src = store.conn.execute("SELECT COUNT(*) FROM sources").fetchone()[0]
    assert (rows == 0) == (src == 0)
