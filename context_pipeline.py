"""GA 统一上下文管线 [LOCAL PATCH S context-pipeline].

所有 GA 工具结果（agent_loop 的 datastr 出口）都经过 shape_tool_result()：
  - <= TRIGGER_BYTES : 原样返回（与无管线时逐字节相同，零额外开销）
  - >  TRIGGER_BYTES : 写入 plugins/context_mode 的 SQLite FTS5 库，返回 <= REPLY_CAP 的统一信封
      [context_pipeline] 头 + 元信息(tool/bytes/chunks/source) + 预览 + 针对当前用户问题的
      自动检索片段 + context_search 调用提示。
对齐截断窗口：TRIGGER_BYTES=10000 与 GA code_run 标准 trunc 上限一致；REPLY_CAP=9000 < TRIGGER_BYTES，
因此信封/检索回复既不会被 GA 的 10KB 窗口二次截断，也不会被管线自己二次外部化。

原生检索工具: ga.GenericAgentHandler.do_context_search (+ tools_schema 的 context_search)。
journal/resume: 每次外部化写 journal(kind='tool_result')；agentmain 拼 sys_prompt 时注入 resume 状态块；
llmcore.trim_messages_history 修剪掉的消息若含已入库信封，记 journal(kind='trimmed')。

失败语义: 管线内部任何异常都不得改变/丢失工具结果 -> 退回原 datastr。
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import sys
import threading
import time

_GA_ROOT = os.path.dirname(os.path.abspath(__file__))
DEFAULT_DB_PATH = os.path.join(_GA_ROOT, ".context_mode_ga", "context.db")
ENVELOPE_MARK = "[context_pipeline]"


def _int_env(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, "") or default)
    except ValueError:
        return default


TRIGGER_BYTES = _int_env("GA_CTX_TRIGGER", 10000)
REPLY_CAP = _int_env("GA_CTX_REPLY_CAP", 9000)
PREVIEW_BYTES = _int_env("GA_CTX_PREVIEW", 4096)
AUTO_QUERIES = _int_env("GA_CTX_AUTO_QUERIES", 4)
AUTO_SNIPPET_BYTES = _int_env("GA_CTX_AUTO_SNIPPET_BYTES", 700)
CODE_SNIPPET_BYTES = 800
MAX_QUESTION_CHARS = 12000
LONG_PROMPT_RE = re.compile(r"^Long user prompt saved to (.+?)\. Read and execute\.\s*$", re.S)
# source 标签可能出现在原始文本，也可能出现在 json.dumps 转义文本（source=\"label\"）
_SOURCE_IN_BOX_RE = re.compile(r'source\\*=\\*"([^"\\]+)\\*"')

_MODS = None
_LOCAL = threading.local()


def _mods():
    global _MODS
    if _MODS is None:
        if _GA_ROOT not in sys.path:
            sys.path.insert(0, _GA_ROOT)
        from plugins.context_mode import constants as C
        from plugins.context_mode import engine, textutil
        from plugins.context_mode.snippet import build_snippet
        from plugins.context_mode.store import Store
        _MODS = (C, engine, textutil, build_snippet, Store)
    return _MODS


def reply_cap() -> int:
    """信封/检索回复字节上限：严格小于触发阈值，保证永不二次处理。"""
    return max(512, min(REPLY_CAP, TRIGGER_BYTES - 512))


def get_store(db_path: str | None = None):
    path = db_path or os.environ.get("CTX_MODE_DB") or DEFAULT_DB_PATH
    stores = getattr(_LOCAL, "stores", None)
    if stores is None:
        stores = _LOCAL.stores = {}
    st = stores.get(path)
    if st is None:
        Store = _mods()[4]
        st = stores[path] = Store(path)
    return st


# --------------------------------------------------------------------------- #
# retention 自动清理（时间 + 容量上限；后台线程执行，绝不阻塞热路径）
# --------------------------------------------------------------------------- #
_RETENTION_LAST: dict[str, float] = {}


def maybe_schedule_retention(db_path: str | None = None, session: str | None = None) -> bool:
    """非阻塞自动清理调度（仅写路径调用；resume_block 等热路径不碰）。

    - 至多每 GA_CTX_RETENTION_INTERVAL_S 秒/进程/db 触发一次（0 = 关闭自动清理）
    - 同步只做 O(1)/索引级阈值探测（Store.retention_due）；真正的删除 + VACUUM 在
      daemon 线程里用独立连接执行
    - 任何异常静默返回 False（fail-soft，不影响工具结果）
    返回 True 表示本轮已排入后台线程。
    """
    try:
        from plugins.context_mode.store import retention_config
        cfg = retention_config()
        if cfg["interval_s"] <= 0:
            return False
        if cfg["max_age_days"] <= 0 and cfg["max_db_mb"] <= 0:
            return False
        path = db_path or os.environ.get("CTX_MODE_DB") or DEFAULT_DB_PATH
        if path == ":memory:":
            return False
        now = time.time()
        if now - _RETENTION_LAST.get(path, 0.0) < cfg["interval_s"]:
            return False
        store = get_store(db_path)
        if not store.retention_due(now=now, cfg=cfg):
            _RETENTION_LAST[path] = now  # 记住这次廉价阴性探测，避免每次写都查
            return False
        _RETENTION_LAST[path] = now
        protect = session or None

        def _worker():
            st = None
            try:
                Store = _mods()[4]
                st = Store(path)
                st.run_retention(protect_session=protect)
            except Exception:
                pass
            finally:
                try:
                    if st is not None:
                        st.close()
                except Exception:
                    pass

        threading.Thread(target=_worker, name="ctx-retention", daemon=True).start()
        return True
    except Exception:
        return False


# --------------------------------------------------------------------------- #
# 会话 / 问题上下文（来自 GenericAgent parent）
# --------------------------------------------------------------------------- #
def session_of(parent=None) -> str:
    lp = getattr(parent, "log_path", None) if parent is not None else None
    if isinstance(lp, str) and lp:
        m = re.search(r"(\d+)(?=\.\w+$)", os.path.basename(lp))
        if m:
            return "ga-" + m.group(1)
    return "ga-default"


def question_of(parent=None) -> str:
    """当前用户问题：parent.all_outputs[-1]['input']；Long prompt 指针则读文件头。"""
    if parent is None:
        return ""
    try:
        outputs = getattr(parent, "all_outputs", None) or []
        for o in reversed(outputs):
            q = (o or {}).get("input") if isinstance(o, dict) else None
            if not q or not isinstance(q, str):
                continue
            m = LONG_PROMPT_RE.match(q.strip())
            if m:
                try:
                    with open(m.group(1).strip(), encoding="utf-8", errors="replace") as f:
                        return f.read(MAX_QUESTION_CHARS)
                except OSError:
                    return q
            return q
    except Exception:
        pass
    return ""


# --------------------------------------------------------------------------- #
# 写侧：工具结果分流
# --------------------------------------------------------------------------- #
def _slug_tool(tool_name: str) -> str:
    s = re.sub(r"[^A-Za-z0-9_]+", "_", str(tool_name or "tool")).strip("_")
    return s or "tool"


def _question_terms(question: str) -> list[tuple[str, float]]:
    """把用户问题挑成少量“标识性”检索词（带数字/下划线/大写/足够长的优先）。"""
    if not question:
        return []
    query_terms = _mods()[2].query_terms
    seen: dict[str, float] = {}
    for t in query_terms(question):
        if len(t) < 3 or len(t) > 48:
            continue
        if t.lower() in seen:
            continue
        score = 0.0
        if any(ch.isdigit() for ch in t):
            score += 2.0
        if "_" in t:
            score += 1.5
        if any("A" <= ch <= "Z" for ch in t):
            score += 1.0
        if len(t) >= 6:
            score += 0.5
        seen[t.lower()] = score + min(len(t), 24) / 100.0
    ranked = sorted(seen.items(), key=lambda kv: (-kv[1], -len(kv[0])))
    return [(t, s) for t, s in ranked]


def _auto_retrieval(store, question: str, label: str, budget: int, body_text: str = "") -> str:
    """针对当前用户问题，在刚入库的 source 内自动找 2-4 个最相关片段（<= budget 字节）。"""
    if budget < 300 or not question:
        return ""
    _, _, textutil, build_snippet, _ = _mods()
    ranked = _question_terms(question)
    if not ranked:
        return ""
    terms = [t for t, _ in ranked]
    body_low = body_text.lower() if body_text else None
    keep = set(t.lower() for t in terms)
    snippets: list[str] = []
    used_terms: list[str] = []
    for t in terms[:AUTO_QUERIES]:
        allow_tri = True if body_low is None else (len(t) >= 3 and t.lower() in body_low)
        try:
            rows = store.search_terms([t], labels=[label], limit=1, allow_tri=allow_tri)
        except Exception:
            rows = []
        if not rows:
            continue
        _sid, ord_, body, _score = rows[0]
        snip = build_snippet(body, [x for x in terms if x.lower() in body.lower()] or [t],
                             AUTO_SNIPPET_BYTES, CODE_SNIPPET_BYTES)
        used_terms.append(t)
        snippets.append(f'Query "{t}" -> [{label} #{ord_}] {snip}')
    if not snippets:
        # 兜底：整问 AND/OR 检索
        fb_terms = terms[:12]
        allow_tri = True if body_low is None else any(len(x) >= 3 and x.lower() in body_low for x in fb_terms)
        try:
            rows = store.search_terms(fb_terms, labels=[label], limit=2, allow_tri=allow_tri)
        except Exception:
            rows = []
        for _sid, ord_, body, _score in rows:
            snip = build_snippet(body, fb_terms, AUTO_SNIPPET_BYTES, CODE_SNIPPET_BYTES)
            snippets.append(f"[{label} #{ord_}] {snip}")
    if not snippets:
        return ""
    head = f"--- auto_retrieval: 针对当前用户问题的命中（{len(snippets)} 条）---\n"
    out = head
    for s in snippets:
        piece = s.rstrip() + "\n"
        if textutil.utf8_len(out) + textutil.utf8_len(piece) > budget:
            piece = textutil.clip_bytes(piece, max(0, budget - textutil.utf8_len(out)))
            if piece:
                out += piece
            break
        out += piece
    return out if out.strip() else ""


ARCHIVE_MAX_BYTES = _int_env("GA_CTX_ARCHIVE_MAX", 64 * 1024 * 1024)


def _archive_text(datastr: str):
    """code_run 等工具结果 JSON 若带 output_archive.path，返回 (path, 归档全文)。

    GA 的 code_run 把超长 stdout 截断成 10KB 头尾，全文只落在 .ga-output 归档文件里；
    统一管线的"完整内容"必须以归档为准，否则 context_search 搜不到深层内容。
    """
    try:
        obj = json.loads(datastr)
    except Exception:
        return None, None
    if not isinstance(obj, dict):
        return None, None
    ar = obj.get("output_archive")
    if not isinstance(ar, dict):
        return None, None
    p = ar.get("path")
    if not isinstance(p, str) or not p or not os.path.isfile(p):
        return None, None
    try:
        if os.path.getsize(p) > ARCHIVE_MAX_BYTES:
            return None, None
        with open(p, encoding="utf-8", errors="replace") as f:
            return p, f.read()
    except OSError:
        return None, None


def _externalize(tool_name: str, datastr: str, question: str, session: str, db_path: str | None) -> str:
    C, engine, textutil, _bs, _Store = _mods()
    store = get_store(db_path)
    n_in = textutil.utf8_len(datastr)
    digest = hashlib.sha1(datastr.encode("utf-8", "replace")).hexdigest()[:16]
    label = f"{_slug_tool(tool_name)}:{digest}"
    arc_path, arc_text = _archive_text(datastr)
    if arc_text is not None and textutil.utf8_len(arc_text) > n_in:
        body_text = arc_text
        res = engine.index_text(store, body_text, label=label, kind="tool_result", path=arc_path, session=session)
        body_note = f"archive={arc_path} · archive_bytes={textutil.utf8_len(arc_text)} · result_json={n_in} B · "
    else:
        body_text = datastr
        res = engine.index_text(store, datastr, label=label, kind="tool_result", path=None, session=session)
        body_note = ""
    chunks = res.get("chunks")
    n_body = textutil.utf8_len(body_text)
    preview = textutil.clip_bytes(body_text, PREVIEW_BYTES)
    n_prev = textutil.utf8_len(preview)
    cap = reply_cap()
    footer = (
        f'… [{max(0, n_body - n_prev)} B more in store]\n'
        f'检索其余内容: context_search(queries=["关键词", ...], source="{label}")；'
        f'省略 source 只搜本会话已返回并入库的结果；库中不含未读取的文件或未执行命令的输出。\n'
    )
    head = (
        f"{ENVELOPE_MARK} 结果超出上下文窗口，已存入上下文库(FTS5)；完整内容不在本消息中，按需检索。\n"
        f"来源范围: 上下文库只保存工具已返回并超过阈值的结果片段，不含未读取的文件或未执行命令的输出。\n"
        f'tool={tool_name} · result_bytes={n_in} · {body_note}chunks={chunks} · source="{label}" · '
        f'journal=context_mode(store)\n'
        f"--- preview (前 {n_prev} B / 共 {n_body} B) ---\n"
    )
    head_b = textutil.utf8_len(head) + n_prev + 1
    auto_budget = max(0, cap - head_b - textutil.utf8_len(footer) - 64)
    auto = _auto_retrieval(store, question, label, auto_budget, body_text=body_text)
    envelope = head + preview + "\n" + footer
    if auto:
        envelope = head + preview + "\n" + auto + footer
    out = textutil.clip_bytes(envelope, cap)
    try:
        engine.journal_add(store, f"tool_result {tool_name} -> source=\"{label}\" bytes={n_in} chunks={chunks}",
                           kind="tool_result", session=session)
    except Exception:
        pass
    try:
        maybe_schedule_retention(db_path, session)
    except Exception:
        pass
    return out


def shape_tool_result(tool_name: str, datastr, *, question: str = "", session: str = "",
                      db_path: str | None = None) -> str:
    """统一管线入口：小输出原样返回；大输出入 FTS5 + 统一信封；任何故障退回原文。"""
    if not isinstance(datastr, str):
        datastr = str(datastr)
    try:
        textutil = _mods()[2]
        n = textutil.utf8_len(datastr)
    except Exception:
        n = len(datastr.encode("utf-8", "replace"))
    if n <= TRIGGER_BYTES:
        return datastr
    if datastr.lstrip().startswith(ENVELOPE_MARK) or n <= reply_cap():
        return datastr  # 已是信封/未超上限: 不再二次外部化
    try:
        return _externalize(tool_name, datastr, question or "", session or "ga-default", db_path)
    except Exception:
        return datastr


def shape_for_handler(tool_name: str, datastr, handler) -> str:
    """agent_loop 调用：从 handler.parent 取当前用户问题与会话 id。"""
    parent = getattr(handler, "parent", None)
    return shape_tool_result(tool_name, datastr, question=question_of(parent), session=session_of(parent))


# --------------------------------------------------------------------------- #
# 读侧：原生 context_search 工具
# --------------------------------------------------------------------------- #
def _resolve_labels(store, source) -> list[str] | None:
    if not source:
        return None
    wanted = [source] if isinstance(source, str) else [str(s) for s in source]
    all_labs = [r[0] for r in store.conn.execute("SELECT label FROM sources ORDER BY id DESC").fetchall()]
    out: list[str] = []
    for w in wanted:
        w = str(w).strip()
        if not w:
            continue
        if w in all_labs:
            out.append(w)
        else:
            out.extend(l for l in all_labs if w.lower() in l.lower())
    return sorted(set(out)) if out else ["\x00__no_such_source__"]


def search(queries, *, source=None, limit: int | None = None, session: str | None = None,
           db_path: str | None = None) -> str:
    """context_search 工具实现：render_search(cap=reply_cap(), labels=...)。"""
    C, engine, textutil, _, _Store = _mods()
    if isinstance(queries, str):
        queries = [queries]
    qs = [str(q).strip() for q in (queries or []) if str(q).strip()]
    if not qs:
        return "[context_search] 需要非空 queries（关键词短语列表）；上下文库只包含此前工具已返回并入库的片段。"
    try:
        store = get_store(db_path)
        labels = _resolve_labels(store, source)
        no_such_source = labels == ["\x00__no_such_source__"]
        if labels is None and session:
            try:
                labs = [r[0] for r in store.conn.execute(
                    "SELECT label FROM sources WHERE session=? ORDER BY id DESC", (session,)).fetchall()]
            except Exception:
                labs = []
            if not labs:
                # 会话隔离：非空 session 无已入库来源时不得回退到全局检索
                return ("No hits.\n"
                        f"说明: 会话 {session!r} 尚无已入库来源；上下文库只包含此前工具已返回并入库的片段"
                        "（工具输出超过阈值才会入库）。\n")
            labels = labs
        try:
            lim = int(limit) if limit else C.SEARCH_REPLY_HITS
        except (TypeError, ValueError):
            lim = C.SEARCH_REPLY_HITS
        lim = max(1, min(lim, 20))
        text = engine.render_search(store, qs, labels=labels, limit=lim, cap=reply_cap())
        if text.startswith("No hits"):
            avail = [r[0] for r in store.conn.execute("SELECT label FROM sources ORDER BY id DESC LIMIT 5").fetchall()]
            scope = ("说明: 上下文库只包含此前工具已返回并入库的片段（工具输出超过阈值才会入库），"
                     "不含未读取的文件内容或未执行过的命令输出。")
            if no_such_source:
                text += f"source={source!r} 未匹配到任何已入库来源。\n"
            if avail:
                text += scope + "\n可用 source: " + ", ".join(avail) + "\n"
            else:
                text += scope + "\n（上下文库当前为空；工具返回的大结果会自动入库）\n"
            text = textutil.clip_bytes(text, reply_cap())
        return text
    except Exception as e:
        return (f"[context_search] error: 无法访问上下文库 db_path={db_path!r} "
                f"({type(e).__name__}: {e})；请检查数据库路径是否有效。")


# --------------------------------------------------------------------------- #
# journal / resume / 历史修剪
# --------------------------------------------------------------------------- #
_RESUME_HINT = (
    "提示: 以上 source 仅来自工具已返回并入库的结果片段（不含未读取的文件）；"
    "用 context_search(queries=[\"关键词\"], source=\"<label>\") 找回，省略 source 搜本会话全部已存结果。"
)


def resume_block(session: str | None = None, budget: int | None = None, db_path: str | None = None) -> str:
    """<= STATE_BUDGET 字节的上下文库状态块；库为空时返回 ""。"""
    C, engine, textutil, _bs, _Store = _mods()
    try:
        store = get_store(db_path)
        has_sources = store.count_sources() > 0
        has_journal = bool(store.journal_tail(session=session, limit=1))
        if not has_sources and not has_journal:
            return ""
        total = budget or C.STATE_BUDGET
        hint_b = textutil.utf8_len(_RESUME_HINT) + 2
        core = engine.resume(store, session=session, budget=max(256, total - hint_b))
        if not core:
            return ""
        close = "</context_mode_state>"
        idx = core.rfind(close)
        if idx >= 0:
            merged = core[:idx].rstrip("\n") + "\n" + _RESUME_HINT + "\n" + core[idx:]
        else:
            merged = core.rstrip("\n") + "\n" + _RESUME_HINT + "\n"
        return textutil.clip_bytes(merged, total)
    except Exception:
        return ""


def note_trimmed(texts, session: str | None = None, db_path: str | None = None) -> int:
    """历史修剪钩子：记录被修剪掉、但仍可从上下文库检索的信封 source。"""
    try:
        labs: list[str] = []
        for t in texts or []:
            if not isinstance(t, str) or ENVELOPE_MARK not in t:
                continue
            for m in _SOURCE_IN_BOX_RE.finditer(t):
                lab = m.group(1)
                if lab not in labs:
                    labs.append(lab)
        if not labs:
            return 0
        _, engine, _tu, _, _Store = _mods()
        store = get_store(db_path)
        try:  # 只登记库里真实存在的 source（防模型转述信封文本造成误报）
            have = {r[0] for r in store.conn.execute("SELECT label FROM sources").fetchall()}
            labs = [l for l in labs if l in have]
        except Exception:
            pass
        if not labs:
            return 0
        shown = ", ".join(labs[:3])
        if len(labs) > 3:
            shown += f" 等{len(labs)}个"
        note = "已修剪，可用 context_search 找回: " + shown
        try:
            dup = store.conn.execute(
                "SELECT 1 FROM journal WHERE session=? AND kind='trimmed' AND text=? LIMIT 1",
                (session or "ga-default", note)).fetchone()
        except Exception:
            dup = None
        if not dup:
            engine.journal_add(store, note, kind="trimmed", session=session or "ga-default")
        return len(labs)
    except Exception:
        return 0
