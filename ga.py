import sys, os, re, json, time, threading, importlib, webbrowser
from datetime import datetime
from pathlib import Path
import tempfile, traceback, subprocess, itertools, collections, difflib, shutil
if sys.stdout is None: sys.stdout = open(os.devnull, "w")
if sys.stderr is None: sys.stderr = open(os.devnull, "w")
sys.path.append(os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))

from agent_loop import BaseHandler, StepOutcome, json_default
from output_capture import OutputCapture, OutputArchive
script_dir = os.path.dirname(os.path.abspath(__file__))

def safe_print(*args, **kwargs):
    try: print(*args, **kwargs)
    except: pass

def _narrow_execution(result, termination=None):
    """Bounded view, never a claim that the output body is complete."""
    archive = result.get('output_archive') or {}
    text = result.get('stdout', '')
    from delivery_selective_read import line_preview
    limit = 1200
    preview = line_preview(text, limit)
    omitted = len(preview) < len(text) or result.get('stdout_truncated', False)
    complete = bool(archive.get('complete') and archive.get('eof'))
    return dict(status=result.get('status', 'error'),
                summary=preview, summary_policy='complete_lines_up_to_1200_chars',
                exit_code=result.get('exit_code'),
                timing_ms=result.get('timing_ms'),
                error=result.get('msg'), termination=termination or 'unknown',
                timed_out=termination == 'timeout', stopped=termination == 'stopped',
                body_omitted=omitted, stdout_truncated=result.get('stdout_truncated', False),
                output_archive=archive, raw_output_complete=complete,
                recovery=('Read output_archive.path with file_read pages or stream bytes with code_run; '
                          'check bytes and sha256. Archive contains raw merged stdout/stderr only; '
                          'parent termination notices are not in it. Expires after retention_days.'
                          if complete else
                          'Raw output is NOT verified complete. Inspect archive error/eof; '
                          'retain available evidence and rerun only if side effects are safe.'),
                output_mode='narrow')


def code_run(code, code_type="python", timeout=60, cwd=None, code_cwd=None, stop_signal=None, maxlen=10000, myprint=safe_print, output_mode='legacy'):
    """代码执行器
    python: 运行复杂的 .py 脚本（文件模式）
    powershell/bash: 运行单行指令（命令模式）
    优先使用python，仅在必要系统操作时使用powershell"""
    preview = (code[:60].replace('\n', ' ') + '...') if len(code) > 60 else code.strip()
    yield f"[Action] Running {code_type} in {os.path.basename(cwd)}: {preview}\n"
    cwd = cwd or os.path.join(script_dir, 'temp'); tmp_path = None
    if code_type in ["python", "py"]:
        tmp_file = tempfile.NamedTemporaryFile(suffix=".ai.py", delete=False, mode='w', encoding='utf-8', dir=code_cwd)
        cr_header = os.path.join(script_dir, 'assets', 'code_run_header.py')
        if os.path.exists(cr_header): tmp_file.write(open(cr_header, encoding='utf-8').read())
        tmp_file.write(code)
        tmp_path = tmp_file.name
        tmp_file.close()
        cmd = [sys.executable, "-X", "utf8", "-u", tmp_path]   
    elif code_type in ["powershell", "bash", "sh", "shell", "ps1", "pwsh"]:
        if os.name == 'nt':
            _ps = "pwsh" if shutil.which("pwsh") else "powershell"
            utf8_prefix = "[Console]::OutputEncoding = [System.Text.Encoding]::UTF8; "
            cmd = [_ps, "-NoProfile", "-NonInteractive", "-Command", utf8_prefix + code]
        else: cmd = ["bash", "-c", code]
    else:
        return {"status": "error", "msg": f"不支持的类型: {code_type}"}
    myprint("code run output:")
    startupinfo = None
    if os.name == 'nt':
        startupinfo = subprocess.STARTUPINFO()
        startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        startupinfo.wShowWindow = 0 # SW_HIDE
    termination = 'exited'
    narrow = output_mode == 'narrow'
    full_stdout = OutputCapture(maxlen)
    output_archive = OutputArchive(cwd)
    spawn_t = time.time()
    timing = {"spawn": 0.0, "first_output": None, "eof": None, "exit": None}

    def stream_reader(proc, logs):
        try:
            for line_bytes in iter(proc.stdout.readline, b''):
                if timing["first_output"] is None: timing["first_output"] = (time.time() - spawn_t) * 1000
                output_archive.append(line_bytes)
                try: line = line_bytes.decode('utf-8')
                except UnicodeDecodeError: line = line_bytes.decode('gbk', errors='ignore')
                logs.append(line)
                myprint(line, end="")
            timing["eof"] = (time.time() - spawn_t) * 1000
            output_archive.mark_eof()
        except Exception as exc:
            output_archive.fail(exc)

    try:
        process = subprocess.Popen(
            cmd, stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            bufsize=-1, cwd=cwd, startupinfo=startupinfo,
            creationflags=0x08000000 if os.name == 'nt' else 0
        )
        start_t = time.time()
        t = threading.Thread(target=stream_reader, args=(process, full_stdout), daemon=True)
        t.start()

        child_done_at = None
        while t.is_alive() or process.poll() is None:
            istimeout = time.time() - start_t > timeout
            if istimeout or stop_signal:
                termination = 'timeout' if istimeout else 'stopped'
                process.kill()
                myprint("[Debug] Process killed due to timeout or stop signal.")
                if istimeout: full_stdout.append("\n[Timeout Error] 超时强制终止")
                else: full_stdout.append("\n[Stopped] 用户强制终止")
                break
            # Child exited but pipe held by inherited handles (descendants):
            # cap the EOF wait instead of freezing until timeout.
            if process.poll() is not None:
                if child_done_at is None:
                    child_done_at = time.time()
                    timing["exit"] = (child_done_at - spawn_t) * 1000
                elif time.time() - child_done_at > 2:
                    myprint("[Debug] Child exited; stdout pipe still held by inherited handles — proceeding without EOF (late descendant output may be missing).")
                    break
            # EOF can precede process exit; block on either phase, never spin.
            if t.is_alive():
                t.join(timeout=1)
            else:
                try: process.wait(timeout=1)
                except subprocess.TimeoutExpired: pass

        t.join(timeout=1)
        if narrow and termination in ('timeout', 'stopped'):
            try: process.wait(timeout=2)
            except subprocess.TimeoutExpired: pass
        exit_code = process.poll()
        if timing["exit"] is None and exit_code is not None:
            timing["exit"] = (time.time() - spawn_t) * 1000

        status = "success" if exit_code == 0 else "error"
        status_icon = "✅" if exit_code == 0 else "❌"
        if exit_code is None: status_icon = "⏳" 
        output_snippet, stdout_result = full_stdout.formats(600, maxlen)
        archive_meta = output_archive.finish()
        output_snippet = re.sub(r'`{4,}', lambda m: m.group(0)[:3] + '\u200b' + m.group(0)[3:], output_snippet)
        yield f"[Status] {status_icon} Exit Code: {exit_code}\n[Stdout]\n{output_snippet}\n"
        if process.stdout: threading.Thread(target=process.stdout.close, daemon=True).start()
        result = {
            "status": status,
            "stdout": stdout_result,
            "exit_code": exit_code,
            "stdout_truncated": full_stdout.is_truncated(maxlen),
            "output_archive": archive_meta,
            "timing_ms": {k: (round(v, 1) if v is not None else None) for k, v in timing.items()}
        }
        return _narrow_execution(result, termination) if narrow else result
    except Exception as e:
        if 'process' in locals(): process.kill()
        result = {"status": "error", "msg": str(e),
                  "output_archive": output_archive.finish()}
        return _narrow_execution(result, "exception") if narrow else result
    finally:
        output_archive.finish()
        if code_type == "python" and tmp_path and os.path.exists(tmp_path): os.remove(tmp_path)


def ask_user(question, candidates=None):
    """question: 向用户提出的问题。candidates: 可选的候选项列表"""
    return {"status": "INTERRUPT", "intent": "HUMAN_INTERVENTION",
        "data": {"question": question, "candidates": candidates or []}}

# HTML dependencies are loaded only by browser tools.
driver = None
def first_init_driver():
    global driver
    from TMWebDriver import TMWebDriver
    driver = TMWebDriver()
    for i in range(7):
        time.sleep(2)
        sess = driver.get_all_sessions()
        if len(sess) > 0: break
        if i == 4: webbrowser.open("https://example.com")

def web_scan(tabs_only=False, switch_tab_id=None, text_only=False, maxlen=35000):
    """获取当前页面的简化HTML内容和标签页列表。注意：简化过程会过滤边栏、浮动元素等非主体内容。
    tabs_only: 仅返回标签页列表，不获取HTML内容（节省token）。
    switch_tab_id: 可选参数，如果提供，则在扫描前切换到该标签页。
    应当多用execute_js，少全量观察html"""
    global driver
    try:
        if driver is None: first_init_driver()
        sessions = driver.get_all_sessions()
        if len(sessions) == 0:
            return {"status": "error", "msg": "没有可用的浏览器标签页，查L3记忆分析原因。"}
        tabs = []
        for sess in sessions: 
            sess.pop('connected_at', None)
            sess.pop('type', None)
            sess['url'] = sess.get('url', '')[:50] + ("..." if len(sess.get('url', '')) > 50 else "")
            tabs.append(sess)
        if switch_tab_id: driver.default_session_id = switch_tab_id
        result = {
            "status": "success",
            "metadata": {
                "tabs_count": len(tabs), "tabs": tabs,
                "active_tab": driver.default_session_id
            }
        }
        if not tabs_only: 
            import simphtml
            importlib.reload(simphtml); result["content"] = simphtml.get_html(driver, cutlist=True, maxchars=maxlen, text_only=text_only)
            if text_only: result['content'] = smart_format(result['content'], max_str_len=maxlen//3, omit_str='\n\n[omitted long content]\n\n')
        return result
    except Exception as e:
        return {"status": "error", "msg": format_error(e)}
    
def format_error(e):
    exc_type, exc_value, exc_traceback = sys.exc_info()
    tb = traceback.extract_tb(exc_traceback)
    if tb:
        f = tb[-1]
        fname = os.path.basename(f.filename)
        return f"{exc_type.__name__}: {str(e)} @ {fname}:{f.lineno}, {f.name} -> `{f.line}`"
    return f"{exc_type.__name__}: {str(e)}"

def log_memory_access(path):
    if 'memory' not in path: return
    stats_file = os.path.join(script_dir, 'memory/file_access_stats.json')
    try:
        with open(stats_file, 'r', encoding='utf-8') as f: stats = json.load(f)
    except: stats = {}
    fname = os.path.basename(path)
    stats[fname] = {'count': stats.get(fname, {}).get('count', 0) + 1, 'last': datetime.now().strftime('%Y-%m-%d')}
    with open(stats_file, 'w', encoding='utf-8') as f: json.dump(stats, f, indent=2, ensure_ascii=False)

# Patch P: 登记本进程经 new_tab_url 创建的后台标签（进程内存；close_tab_id fail-closed 判定依据）
_GA_OWNED_TABS = {}

def _new_tab_via_extension_bridge(url):
    """通过 TMWD 扩展 background 的 tabs.create 命令新建后台标签。

    发送 JSON cmd 对象时 background.js 会直接路由到 handleExtMessage，
    仅调用 chrome.tabs.create，不会执行 executeScript 或 attach chrome.debugger。
    命令自带 tabId=-1，阻止 background 填入已有标签 id；不选中/不读取/不切换任何已有标签。
    """
    from urllib.parse import urlparse
    u = (url or '').strip()
    parsed = urlparse(u)
    if parsed.scheme not in ('http', 'https') or not parsed.netloc:
        return {"status": "error", "msg": "new_tab_url 必须是带主机名的完整 http/https URL"}
    global driver
    if driver is None: first_init_driver()
    sessions = driver.get_all_sessions()
    if len(sessions) == 0:
        return {"status": "error", "msg": "没有可用的浏览器扩展桥会话，无法新建标签页。"}
    # 仅复用扩展共享 WebSocket 作为命令通道；命令是 cmd 对象，不在该标签页执行 JS。
    carrier = next((s.get('id') for s in sessions if s.get('type') == 'ext_ws'), None)
    if not carrier:
        return {"status": "error", "msg": "没有可用的 ext_ws 扩展桥会话，无法新建标签页。"}
    envelope = {"cmd": "tabs", "method": "create", "url": u, "active": False, "tabId": -1}
    try:
        response = driver.execute_js(json.dumps(envelope, ensure_ascii=False), timeout=20,
                                     session_id=str(carrier), allow_fallback=False)
    except Exception as e:
        return {"status": "error", "error": "carrier_unavailable",
                "msg": "扩展桥 carrier 会话失活或不可用，已 fail-closed，未回退到其他标签",
                "detail": format_error(e)}
    data = response.get('data') if isinstance(response, dict) else None
    if not isinstance(data, dict) or not isinstance(data.get('id'), int) or isinstance(data.get('id'), bool):
        return {"status": "error", "msg": "扩展桥未返回有效新标签ID", "raw_response": response}
    tab_id = str(data['id'])
    # Patch P: 创建成功即登记（即使后续会话登记超时，tab 可能已创建，仍保留记录以便按 id 关闭）
    _GA_OWNED_TABS.setdefault(tab_id, {"url": data.get('url') or u, "created_at": time.time()})
    registered = False
    deadline = time.time() + 20
    while time.time() < deadline:
        if any(str(s.get('id')) == tab_id for s in driver.get_all_sessions()):
            registered = True
            break
        time.sleep(0.3)
    result = {
        "status": "success",
        "tab_id": tab_id,
        "url": data.get('url') or u,
        "title": data.get('title') or '',
        "registered": registered,
        "bridge_receipt": {"ok": True, "data": {"id": data.get('id'), "url": data.get('url'), "title": data.get('title')}},
        "note": "后台新建标签，未选中/未附加任何已有标签"
    }
    if not registered:
        result.update({
            "status": "timeout",
            "error": "tab_registration_timeout",
            "msg": f"tabs.create 已返回 tab_id={tab_id}，但 20 秒内未在会话列表登记；标签可能已创建，请按 tab_id 确认并清理",
            "note": "新标签未登记但可能已创建；未选中/未附加任何已有标签，调用方应按 tab_id 清理"
        })
    return result


def _is_tab_absent_error(msg, tid):
    """tab 不存在的错误文案精确判定（fail-closed：仅允许两种已实证文案精确匹配）。

    - 扩展桥会话层：'No tab with id: <tid>'（TMWD exp_close L341-357 先例文案）；
    - Chrome 原生 chrome.debugger（对已关闭标签操作）：'No tab with given id <tid>.'
      （live 实证：bridge 18766 remote 模式 response['error'] 原文，句尾可带句号）。
    其余任何错误（断连/超时/其他调试器占用/未知文案）一律不算消失证据。
    """
    m = str(msg or '').strip().lower().rstrip('.')
    return m in ('no tab with id: %s' % tid, 'no tab with given id %s' % tid)


def _probe_tab_absent(carrier, tid):
    """探针：经 carrier 通道用 CDP Runtime.evaluate 判定标签是否已精确消失。

    返回 (state, evidence)：state ∈ {'absent','alive','uncertain'}。
    契约依据（TMWebDriver.execute_js + background.js handleCDP/ws响应层 L377/385 拍平内层）：
    - tab 存活：execute_js 返回含 'data' 的 dict（值为 CDP Runtime.evaluate 结果）；
    - tab 消失：chrome.debugger attach 报错，ws 层发 type:'error'，execute_js raise
      Exception，异常消息=桥错误原文（经 _is_tab_absent_error 精确匹配两种实证文案）；
    - 超时：返回无 'data' 的 dict（{"result": "No response data..."}）。
    其他错误/异常（断连、超时、其他调试器占用）=uncertain，不作为消失证据。
    """
    envelope = {"cmd": "cdp", "tabId": int(tid), "method": "Runtime.evaluate",
                "params": {"expression": "location.href"}}
    try:
        resp = driver.execute_js(json.dumps(envelope, ensure_ascii=False), timeout=15,
                                 session_id=str(carrier), allow_fallback=False)
    except Exception as e:
        msg = str(e).strip()
        if _is_tab_absent_error(msg, tid):
            return "absent", msg[:300]
        return "uncertain", format_error(e)
    if not isinstance(resp, dict):
        return "uncertain", repr(resp)[:300]
    if 'data' in resp:
        return "alive", resp.get('data')
    return "uncertain", str(resp)[:300]


def _close_owned_tab_via_extension_bridge(tab_id):
    """关闭本进程经 new_tab_url 创建的后台标签，并核验其精确消失。

    fail-closed 边界：
    - tab_id 必须已登记在 _GA_OWNED_TABS（本进程 new_tab_url 创建），否则直接拒绝，不发送任何命令；
    - 命令只走 ext_ws carrier 通道（allow_fallback=False），用 CDP Page.close
      （与 TMWD exp_close 同通道），随后 Runtime.evaluate 探针核验精确消失；
    - 不解锁 /link exp_*，不触碰任何未登记标签，不切换默认会话；
    - 关闭失败/探针不确定时如实报告（verified_gone=False），登记保留，不吞错不谎报。
    """
    tid = str(tab_id or '').strip()
    if not tid.isdigit():
        return {"status": "error", "mode": "close_tab",
                "error": "close_tab_id 必须是数字 tab id（new_tab_url 返回的 tab_id）",
                "got": str(tab_id)[:50]}
    if tid not in _GA_OWNED_TABS:
        return {"status": "error", "mode": "close_tab",
                "error": "标签未由本进程 new_tab_url 登记创建，拒绝关闭（fail-closed，不回退到任何标签）",
                "tab_id": tid, "owned_tabs": sorted(_GA_OWNED_TABS.keys())[:50]}
    global driver
    if driver is None: first_init_driver()
    sessions = driver.get_all_sessions()
    carrier = next((s.get('id') for s in sessions if s.get('type') == 'ext_ws'), None)
    if carrier is None:
        return {"status": "error", "mode": "close_tab",
                "error": "无可用 ext_ws 扩展桥 carrier 会话，拒绝关闭（不回退到任何标签）",
                "tab_id": tid, "registry_retained": True}
    owned = _GA_OWNED_TABS.get(tid, {})
    close_envelope = {"cmd": "cdp", "tabId": int(tid), "method": "Page.close"}
    try:
        close_resp = driver.execute_js(json.dumps(close_envelope, ensure_ascii=False), timeout=20,
                                       session_id=str(carrier), allow_fallback=False)
    except Exception as e:
        # execute_js 契约：桥错误 → raise Exception(错误原文)。若精确报标签不存在
        # （已被外部关闭或从未创建成功，两种实证文案经 _is_tab_absent_error 匹配）
        # → 仍用探针确认后才摘除登记；其他异常 → fail-closed
        if _is_tab_absent_error(str(e), tid):
            state, evidence = _probe_tab_absent(carrier, tid)
            if state == 'absent':
                _GA_OWNED_TABS.pop(tid, None)
                return {"status": "success", "mode": "close_tab", "tab_id": tid,
                        "closed": False, "already_absent": True, "verified_gone": True,
                        "evidence": evidence, "created_url": owned.get('url'),
                        "note": "标签已不存在，探针确认精确消失，摘除登记"}
            return {"status": "error", "mode": "close_tab", "tab_id": tid,
                    "error": "关闭命令报标签不存在，但探针无法确认（不确定不作为消失证据）",
                    "closed": False, "verified_gone": False, "probe_state": state,
                    "evidence": str(evidence)[:300], "registry_retained": True}
        return {"status": "error", "mode": "close_tab", "tab_id": tid,
                "error": "Page.close 通道异常，fail-closed，不回退其他标签、不报已关闭",
                "closed": False, "verified_gone": False, "detail": format_error(e),
                "registry_retained": True}
    if not isinstance(close_resp, dict) or 'data' not in close_resp:
        # 非法响应或超时形状（{"result": "No response data..."} 无 data 键）→ Page.close 结果未知，不报已关闭
        return {"status": "error", "mode": "close_tab", "tab_id": tid,
                "error": "扩展桥返回非法响应或超时，Page.close 结果未知，不报已关闭",
                "closed": False, "verified_gone": False,
                "raw_response": str(close_resp)[:300], "registry_retained": True}
    # Page.close 成功（CDP 返回）→ 探针核验精确消失，确认后才报 success
    state, evidence = _probe_tab_absent(carrier, tid)
    if state == 'absent':
        _GA_OWNED_TABS.pop(tid, None)
        return {"status": "success", "mode": "close_tab", "tab_id": tid,
                "closed": True, "verified_gone": True, "evidence": evidence,
                "created_url": owned.get('url'), "created_at": owned.get('created_at'),
                "note": "CDP Page.close 成功且 Runtime.evaluate 探针确认 No tab with id，摘除登记"}
    if state == 'alive':
        return {"status": "error", "mode": "close_tab", "tab_id": tid,
                "error": "Page.close 返回成功但探针显示标签仍存活，不报已关闭",
                "closed": False, "verified_gone": False,
                "evidence": str(evidence)[:300], "registry_retained": True}
    return {"status": "error", "mode": "close_tab", "tab_id": tid,
            "error": "Page.close 返回成功但探针不确定（断连/超时/其他调试器占用不作为消失证据）",
            "closed": False, "verified_gone": False, "probe_state": state,
            "evidence": str(evidence)[:300], "registry_retained": True}

# ===================== Reflex 步骤模式（A 边界） =====================
# 复用现有扩展桥 cmd:batch + 固定 CDP/JS 模板；调用方只提供白名单动作参数，
# 不下发任意 JS。所有步骤必须在调用方显式指定的 ext_ws 标签上执行，禁止回退。
import os, re  # 块内自足：离线测试 exec 本块时依赖这两个名字
_REFLEX_MAX_STEPS = 32
_REFLEX_SELECTOR_MAX = 300
_REFLEX_TEXT_MAX = 500
_REFLEX_TURBO_MAX_OPS = 16
_REFLEX_WAIT_TIMEOUT_MAX = 30000
_REFLEX_ACTIONS = ("click", "type", "press", "read", "observe", "verify", "wait", "turbo", "shot")
_REFLEX_CONDITION_TYPES = ("text_contains", "text_not_contains", "element_exists",
                           "element_missing", "url_contains", "event_fired")
_REFLEX_WAIT_TYPES = ("selector", "text", "url_contains", "event")
_REFLEX_WAIT_CTYPE = {"selector": "element_exists", "text": "text_contains", "event": "event_fired"}
_REFLEX_TURBO_OPS = ("click", "set_text", "get_text")
# press 白名单（公共键名）+ CDP dispatchKeyEvent 定义：公共键 -> (CDP key, code, 虚拟键码, text)
# Enter/Space 带 text（触发浏览器默认行为：提交/插入空格）；其余键 text=None（纯导航/编辑键）。
_REFLEX_PRESS_KEYS = ("Enter", "Tab", "Escape", "Backspace", "Delete",
                      "ArrowUp", "ArrowDown", "ArrowLeft", "ArrowRight", "Space")
_REFLEX_KEY_DEFS = {
    "Enter": ("Enter", "Enter", 13, "\r"),
    "Tab": ("Tab", "Tab", 9, None),
    "Escape": ("Escape", "Escape", 27, None),
    "Backspace": ("Backspace", "Backspace", 8, None),
    "Delete": ("Delete", "Delete", 46, None),
    "ArrowUp": ("ArrowUp", "ArrowUp", 38, None),
    "ArrowDown": ("ArrowDown", "ArrowDown", 40, None),
    "ArrowLeft": ("ArrowLeft", "ArrowLeft", 37, None),
    "ArrowRight": ("ArrowRight", "ArrowRight", 39, None),
    "Space": (" ", "Space", 32, " "),
}


class _ReflexError(Exception):
    pass


def _rs_validate_selector(sel):
    if not isinstance(sel, str) or not sel.strip() or len(sel) > _REFLEX_SELECTOR_MAX:
        raise _ReflexError(f"bad selector (must be non-empty string <= {_REFLEX_SELECTOR_MAX} chars): {sel!r}")
    return sel


def _rs_validate_text(t, allow_empty=False):
    if not isinstance(t, str) or len(t) > _REFLEX_TEXT_MAX:
        raise _ReflexError(f"bad text (must be string <= {_REFLEX_TEXT_MAX} chars): {str(t)[:80]!r}")
    if not allow_empty and not t:
        raise _ReflexError(f"bad text (must be a non-empty string <= {_REFLEX_TEXT_MAX} chars)")
    return t


def _rs_validate_cond(cond):
    if not isinstance(cond, dict):
        raise _ReflexError(f"condition must be an object: {cond!r}")
    extra = set(cond) - {"type", "value"}
    if extra:
        raise _ReflexError(f"unsupported condition keys: {sorted(extra)}")
    ctype = cond.get("type")
    if ctype not in _REFLEX_CONDITION_TYPES:
        raise _ReflexError(f"unknown condition type: {ctype!r} (allowed: {list(_REFLEX_CONDITION_TYPES)})")
    v = cond.get("value")
    if ctype in ("element_exists", "element_missing"):
        _rs_validate_selector(v)
    else:
        _rs_validate_text(v)
    return cond


def _rs_validate_timeout(v):
    if isinstance(v, bool) or not isinstance(v, int) or not (1 <= v <= _REFLEX_WAIT_TIMEOUT_MAX):
        raise _ReflexError(f"bad timeout_ms (must be integer 1..{_REFLEX_WAIT_TIMEOUT_MAX}): {v!r}")
    return v


def _rs_validate_turbo_ops(ops):
    if not isinstance(ops, list) or not (1 <= len(ops) <= _REFLEX_TURBO_MAX_OPS):
        raise _ReflexError(f"turbo: 'ops' must be a list of 1..{_REFLEX_TURBO_MAX_OPS} items")
    for i, op in enumerate(ops):
        if not isinstance(op, dict):
            raise _ReflexError(f"turbo op[{i}] must be an object")
        extra = set(op) - {"op", "selector", "text"}
        if extra:
            raise _ReflexError(f"turbo op[{i}]: unsupported keys {sorted(extra)}")
        kind = op.get("op")
        if kind not in _REFLEX_TURBO_OPS:
            raise _ReflexError(f"turbo op[{i}]: op not in whitelist {list(_REFLEX_TURBO_OPS)}: {kind!r}")
        _rs_validate_selector(op.get("selector"))
        if kind == "set_text":
            if "text" not in op:
                raise _ReflexError(f"turbo op[{i}]: missing params ['text']")
            _rs_validate_text(op["text"], allow_empty=True)
        elif "text" in op:
            raise _ReflexError(f"turbo op[{i}]: 'text' is only allowed for set_text")
    return ops


def _rs_validate_step(i, step):
    if not isinstance(step, dict):
        raise _ReflexError(f"step[{i}] must be an object")
    extra = set(step) - {"action", "params", "pre", "post"}
    if extra:
        raise _ReflexError(f"step[{i}]: unsupported keys {sorted(extra)}")
    name = step.get("action")
    if name == "navigate":
        raise _ReflexError(f"step[{i}]: action 'navigate' is forbidden in reflex_steps")
    if name not in _REFLEX_ACTIONS:
        raise _ReflexError(f"step[{i}]: action not in whitelist {list(_REFLEX_ACTIONS)}: {name!r}")
    params = step.get("params", {})
    if params is None:
        params = {}
    if not isinstance(params, dict):
        raise _ReflexError(f"step[{i}]: params must be an object")

    def _keys(allowed, required=()):
        ex = set(params) - set(allowed)
        if ex:
            raise _ReflexError(f"step[{i}] {name}: unsupported params {sorted(ex)}")
        miss = [k for k in required if k not in params]
        if miss:
            raise _ReflexError(f"step[{i}] {name}: missing params {miss}")

    if name == "click":
        _keys(("selector",), ("selector",))
        _rs_validate_selector(params["selector"])
    elif name == "type":
        _keys(("selector", "text"), ("selector", "text"))
        _rs_validate_selector(params["selector"])
        _rs_validate_text(params["text"])
    elif name == "press":
        _keys(("key",), ("key",))
        k = params["key"]
        if not isinstance(k, str):
            raise _ReflexError(f"step[{i}] press: key must be a string: {k!r}")
        if k not in _REFLEX_PRESS_KEYS:
            raise _ReflexError(f"step[{i}] press: key not in whitelist {list(_REFLEX_PRESS_KEYS)}: {k!r}")
    elif name == "read":
        _keys(("selector",), ("selector",))
        _rs_validate_selector(params["selector"])
    elif name == "observe":
        _keys(())
    elif name == "verify":
        _keys(("condition",), ("condition",))
        _rs_validate_cond(params["condition"])
    elif name == "wait":
        _keys(("type", "value", "timeout_ms"), ("type", "value"))
        wtype = params["type"]
        if wtype not in _REFLEX_WAIT_TYPES:
            raise _ReflexError(f"step[{i}] wait: type not in whitelist {list(_REFLEX_WAIT_TYPES)}: {wtype!r}")
        if wtype == "selector":
            _rs_validate_selector(params["value"])
        else:
            _rs_validate_text(params["value"])
        if "timeout_ms" in params:
            _rs_validate_timeout(params["timeout_ms"])
    elif name == "turbo":
        _keys(("ops",), ("ops",))
        _rs_validate_turbo_ops(params["ops"])
    elif name == "shot":
        _keys(())
    if "pre" in step:
        _rs_validate_cond(step["pre"])
    if "post" in step:
        _rs_validate_cond(step["post"])
    return step


def _rs_parse_steps(raw):
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except Exception as e:
            raise _ReflexError(f"reflex_steps JSON parse failed: {e}")
    if not isinstance(raw, list) or not raw:
        raise _ReflexError("reflex_steps must be a non-empty list")
    if len(raw) > _REFLEX_MAX_STEPS:
        raise _ReflexError(f"too many steps: {len(raw)} > {_REFLEX_MAX_STEPS}")
    return [_rs_validate_step(i, st) for i, st in enumerate(raw)]


def _rs_cdp(method, params):
    return {"cmd": "cdp", "method": method, "params": params or {}}


def _rs_batch(driver, tab_id, commands, timeout=20):
    envelope = {"cmd": "batch", "tabId": int(tab_id), "commands": commands}
    try:
        resp = driver.execute_js(json.dumps(envelope, ensure_ascii=False), timeout=timeout,
                                 session_id=str(tab_id), allow_fallback=False)
    except Exception as e:
        err = _ReflexError(f"cdp batch failed on tab {tab_id}: {e}")
        err.partial_n = len(e.args[0]) if e.args and isinstance(e.args[0], list) else None
        raise err
    if not isinstance(resp, dict) or 'data' not in resp:
        raise _ReflexError(f"session unavailable/no response on tab {tab_id} (no fallback): {str(resp)[:200]}")
    data = resp.get('data')
    if not isinstance(data, list) or len(data) != len(commands):
        raise _ReflexError(f"unexpected batch response on tab {tab_id}: {str(data)[:300]}")
    return data


def _rs_eval(driver, tab_id, expr, timeout=20):
    res = _rs_batch(driver, tab_id, [_rs_cdp("Runtime.evaluate", {
        "expression": expr, "returnByValue": True, "awaitPromise": True})], timeout=timeout)[0]
    msg = _rs_page_exception_msg(res)
    if msg:
        raise _ReflexError(msg)
    return (res.get('result') or {}).get('value')


def _rs_page_exception_msg(res):
    """从单条 Runtime.evaluate 结果提取页级异常消息；无异常返回 None。"""
    if not isinstance(res, dict):
        raise _ReflexError(f"bad Runtime.evaluate result: {str(res)[:200]}")
    if 'exceptionDetails' in res:
        d = res.get('exceptionDetails') or {}
        ex = d.get('exception') or {}
        msg = ex.get('description') or d.get('text') or str(d)
        return f"page JS exception: {str(msg)[:300]}"
    return None


_RS_INFO_EXPR = ("(()=>JSON.stringify({url:location.href,origin:location.origin,"
                 "title:document.title,ready:document.readyState,timeOrigin:performance.timeOrigin,"
                 "text:(document.body?document.body.innerText:'').slice(0,4000)}))()")


def _rs_info(driver, tab_id):
    raw = _rs_eval(driver, tab_id, _RS_INFO_EXPR)
    try:
        info = json.loads(raw)
    except Exception:
        raise _ReflexError(f"bad page info payload: {str(raw)[:200]}")
    if not isinstance(info, dict) or not isinstance(info.get('origin'), str) or not isinstance(info.get('url'), str):
        raise _ReflexError("page info missing url/origin")
    return info


def _rs_setup(driver, tab_id):
    """批次 setup：info0 + focusEmu + 事件收集器注入合并为单次 batch RPC（3→1）。
    语义保持：子命令顺序执行、首个失败即停（background.js handleBatch 顺序语义）、
    失败归因（stage 属性 + 错误消息前缀）与旧三次串行 RPC 路径逐一对应：
      cmd0 info0    -> probe_failed / "initial page probe failed"
      cmd1 focus    -> probe_failed / "focus emulation setup failed"
      cmd2 collector-> event_collector_failed / "event collector injection failed"
    """
    cmds = [_rs_cdp("Runtime.evaluate", {
                "expression": _RS_INFO_EXPR, "returnByValue": True, "awaitPromise": True}),
            _rs_cdp("Emulation.setFocusEmulationEnabled", {"enabled": True}),
            # 事件能力：注入只读 DOM 事件收集器（固定模板、幂等、fail-closed），
            # 为后续 wait(event) / verify(event_fired) 提供真实页面事件源
            _rs_cdp("Runtime.evaluate", {
                "expression": _RS_EVENT_COLLECTOR_JS, "returnByValue": True,
                "awaitPromise": True})]
    stages = [("probe_failed", "initial page probe failed"),
              ("probe_failed", "focus emulation setup failed"),
              ("event_collector_failed", "event collector injection failed")]
    try:
        R = _rs_batch(driver, tab_id, cmds)
    except _ReflexError as e:
        # CDP 级 reject：handleBatch 顺序执行，失败时携带已完成前缀 → 按前缀长度归因
        n = getattr(e, "partial_n", None)
        stage, prefix = stages[n] if isinstance(n, int) and 0 <= n <= 2 else stages[0]
        e.stage = stage
        e.args = (f"{prefix}: {e.args[0]}",) + tuple(e.args[1:])
        raise
    for i, (stage, prefix) in enumerate(stages):
        msg = _rs_page_exception_msg(R[i])
        if msg:
            err = _ReflexError(f"{prefix}: {msg}")
            err.stage = stage
            raise err
    raw = R[0].get('result') or {}
    try:
        info = json.loads(raw.get('value'))
    except Exception:
        err = _ReflexError(f"initial page probe failed: bad page info payload: {str(raw.get('value'))[:200]}")
        err.stage = "probe_failed"
        raise err
    if not isinstance(info, dict) or not isinstance(info.get('origin'), str) or not isinstance(info.get('url'), str):
        err = _ReflexError("initial page probe failed: page info missing url/origin")
        err.stage = "probe_failed"
        raise err
    return info


_RS_COND_JS = ("(function(c){"
               "if(c.type==='element_exists')return !!document.querySelector(c.value);"
               "if(c.type==='element_missing')return !document.querySelector(c.value);"
               "if(c.type==='url_contains')return location.href.indexOf(c.value)>=0;"
               "if(c.type==='event_fired')return (window.__reflexEvents||[]).some(function(e){return e&&e.name===c.value;});"
               "const b=document.body?document.body.innerText:'';"
               "if(c.type==='text_contains')return b.indexOf(c.value)>=0;"
               "if(c.type==='text_not_contains')return b.indexOf(c.value)<0;"
               "throw new Error('unsupported condition: ' + c.type);})(%s)")

_RS_WAIT_JS = ("(new Promise((resolve)=>{const spec=%s;const t0=Date.now();"
               "if(spec.type==='element_exists'||spec.type==='element_missing'){document.querySelector(spec.value);}"
               "const done=(ok)=>resolve({ok:ok,waited_ms:Date.now()-t0});"
               "const check=()=>{try{"
               "if(spec.type==='element_exists')return !!document.querySelector(spec.value);"
               "if(spec.type==='element_missing')return !document.querySelector(spec.value);"
               "if(spec.type==='event_fired')return (window.__reflexEvents||[]).some(function(e){return e&&e.name===spec.value;});"
               "const b=document.body?document.body.innerText:'';"
               "if(spec.type==='text_contains')return b.includes(spec.value);"
               "if(spec.type==='text_not_contains')return !b.includes(spec.value);"
               "throw new Error('unsupported wait condition: ' + spec.type);}catch(e){"
               "if(String(e && e.message || e).indexOf('unsupported wait condition') === 0) throw e; return false;}};"
               "if(check())return done(true);"
               "let mo=null;try{mo=new MutationObserver(()=>{if(check()){if(mo)mo.disconnect();done(true);}});"
               "mo.observe(document.documentElement,{childList:true,subtree:true,characterData:true,attributes:true});}catch(e){}"
               "const iv=setInterval(()=>{if(check()){if(mo)mo.disconnect();clearInterval(iv);clearTimeout(to);done(true);}},100);"
               "const to=setTimeout(()=>{if(mo)mo.disconnect();clearInterval(iv);done(false);},spec.timeout_ms);"
               "}))")

# 固定内部模板：只读 DOM 事件收集器（语义镜像 ga_reflex_runner._EVENT_COLLECTOR_SCRIPT，
# 桥内自持以免依赖 runner 模块）。wait(type='event') / verify(event_fired) 依赖它提供
# 真实页面事件源，而非页面自备的 window.__reflexEvents：
# - 不覆盖页面已提供的 window.__reflexEvents（与页面自定义事件名共存）；
# - window capture 阶段监听固定白名单事件名，记录 {name,t}，cap 500；
# - 每条记录后 bump documentElement 的 data-ga-reflex-events 属性，唤醒
#   _RS_WAIT_JS 的 MutationObserver（observe documentElement attributes:true），
#   使自身不改 DOM 的页面也能被 wait(event) 唤醒解析；
# - 所有分支 try/catch，收集器永不可破坏页面；__gaReflexCollector 保证幂等。
_RS_EVENT_COLLECTOR_JS = ("(() => {"
                          "  try {"
                          "    if (!window.__reflexEvents) { window.__reflexEvents = []; }"
                          "    if (window.__gaReflexCollector) { return; }"
                          "    window.__gaReflexCollector = true;"
                          "    var names = ['click', 'dblclick', 'contextmenu', 'mousedown', 'mouseup',"
                          "      'mouseover', 'mouseout', 'pointerdown', 'pointerup', 'keydown', 'keyup',"
                          "      'input', 'change', 'submit', 'focus', 'focusin', 'blur', 'focusout',"
                          "      'scroll', 'load', 'error', 'unhandledrejection', 'hashchange', 'popstate',"
                          "      'touchstart', 'touchend', 'dragstart', 'dragend', 'transitionend',"
                          "      'animationend'];"
                          "    function record(type) {"
                          "      try {"
                          "        var ev = window.__reflexEvents;"
                          "        if (!ev || typeof ev.push !== 'function') {"
                          "          ev = window.__reflexEvents = [];"
                          "        }"
                          "        ev.push({ name: type, t: Date.now() });"
                          "        if (ev.length > 500) { ev.splice(0, ev.length - 500); }"
                          "        if (document.documentElement) {"
                          "          document.documentElement.setAttribute('data-ga-reflex-events',"
                          "            String(ev.length));"
                          "        }"
                          "      } catch (e) { /* recorder must never break the page */ }"
                          "    }"
                          "    for (var i = 0; i < names.length; i++) {"
                          "      try {"
                          "        window.addEventListener(names[i], function (e) {"
                          "          record(e && e.type ? String(e.type) : 'unknown');"
                          "        }, true);"
                          "      } catch (e) { /* unsupported event name: skip */ }"
                          "    }"
                          "  } catch (e) { /* recorder must never break the page */ }"
                          "})();")

# Fixed template: read event names recorded by the page-side collector
# (window.__reflexEvents). Mirrors upstream Reflex cdp.event_names():
# "(window.__reflexEvents?window.__reflexEvents.map(e=>e.name):[])" -> a list
# of event-name strings; [] when nothing was recorded. JSON round-trip per the
# GA fixed-template convention. Never any caller-supplied JS.
_RS_EVENT_NAMES_JS = ("(function(){var a=[];try{a=(window.__reflexEvents||[])"
                      ".map(function(e){return e&&e.name;})"
                      ".filter(function(n){return typeof n==='string';});}"
                      "catch(err){a=[];}"
                      "return JSON.stringify(a);})()")

_RS_TURBO_JS = ("(() => {"
                "const ops = %s; const out = { ok: false, stopped_at_op: -1, results: [] };"
                "for (let i = 0; i < ops.length; i++) {"
                "  const op = ops[i]; const sel = op.selector;"
                "  try {"
                "    if (op.op === 'click') {"
                "      if (!sel) throw new Error('missing selector');"
                "      const els = document.querySelectorAll(sel);"
                "      if (!els.length) throw new Error('element not found: ' + sel);"
                "      if (els.length > 1) throw new Error('selector ambiguous (' + els.length + ' elements): ' + sel);"
                "      const el = els[0];"
                "      if (el.disabled || el.getAttribute('aria-disabled') === 'true') throw new Error('element is disabled: ' + sel);"
                "      if (typeof el.click === 'function') el.click(); else el.dispatchEvent(new MouseEvent('click', { bubbles: true, cancelable: true, view: window }));"
                "      out.results.push({ index: i, op: 'click', selector: sel, synthetic: true });"
                "    } else if (op.op === 'set_text') {"
                "      if (!sel) throw new Error('missing selector');"
                "      const els = document.querySelectorAll(sel);"
                "      if (!els.length) throw new Error('element not found: ' + sel);"
                "      if (els.length > 1) throw new Error('selector ambiguous (' + els.length + ' elements): ' + sel);"
                "      const el = els[0];"
                "      if (el.disabled || el.getAttribute('aria-disabled') === 'true') throw new Error('element is disabled: ' + sel);"
                "      if (el.readOnly || el.getAttribute('aria-readonly') === 'true') throw new Error('element is read-only: ' + sel);"
                "      const isInput = el.tagName === 'INPUT', isTextarea = el.tagName === 'TEXTAREA';"
                "      if (isInput) { const t = (el.getAttribute('type') || 'text').toLowerCase(); if (['button','submit','reset','checkbox','radio','file','hidden','image','range','color'].indexOf(t) >= 0) throw new Error('input is not text-editable: ' + sel); }"
                "      const editable = (isInput || isTextarea) ? !el.disabled && !el.readOnly : !!el.isContentEditable;"
                "      if (!editable) throw new Error('element is not editable: ' + sel);"
                "      const text = String(op.text ?? '');"
                "      if (el.focus) el.focus();"
                "      if (isInput || isTextarea) { el.value = text; } else { el.textContent = text; }"
                "      el.dispatchEvent(new Event('input', { bubbles: true }));"
                "      el.dispatchEvent(new Event('change', { bubbles: true }));"
                "      out.results.push({ index: i, op: 'set_text', selector: sel, typed_len: text.length });"
                "    } else if (op.op === 'get_text') {"
                "      if (!sel) throw new Error('missing selector');"
                "      const els = document.querySelectorAll(sel);"
                "      if (!els.length) throw new Error('element not found: ' + sel);"
                "      if (els.length > 1) throw new Error('selector ambiguous (' + els.length + ' elements): ' + sel);"
                "      const el = els[0];"
                "      const full = String(el.textContent || '').trim();"
                "      const text = full.slice(0, 2000);"
                "      out.results.push({ index: i, op: 'get_text', selector: sel, text: text, truncated: full.length > 2000 });"
                "    } else { throw new Error('unsupported op: ' + op.op); }"
                "  } catch (e) {"
                "    out.results.push({ index: i, op: op.op, selector: sel, error: String(e && e.message ? e.message : e) });"
                "    out.stopped_at_op = i; out.error = String(e && e.message ? e.message : e); return out;"
                "  }"
                "}"
                "out.ok = true; return out;"
                "})()")


def _rs_rect_payload(driver, tab_id, sel):
    expr = ("(async()=>{const sel=%s;"
            "const els=document.querySelectorAll(sel);"
            "if(!els.length)return JSON.stringify({ok:false,reason:'not_found'});"
            "if(els.length>1)return JSON.stringify({ok:false,reason:'ambiguous',count:els.length});"
            "const el=els[0];"
            "const tag=el.tagName;const it=tag==='INPUT'?(el.getAttribute('type')||'text').toLowerCase():'';"
            "const disabled=!!(el.disabled||el.getAttribute('aria-disabled')==='true');"
            "const readonly=!!(el.readOnly||el.getAttribute('aria-readonly')==='true');"
            "const textual=['button','submit','reset','checkbox','radio','file','hidden','image','range','color'].indexOf(it)<0;"
            "const textCtl=tag==='INPUT'?textual:(tag==='TEXTAREA');"
            "const editable=textCtl?(!disabled&&!readonly):!!el.isContentEditable;"
            "if(disabled)return JSON.stringify({ok:false,reason:'disabled'});"
            "el.scrollIntoView({block:'center',inline:'center',behavior:'instant'});"
            "void el.offsetWidth;"
            "await new Promise(r=>setTimeout(r, 30));"
            "const r=el.getBoundingClientRect();const vw=window.innerWidth,vh=window.innerHeight;"
            "const x=r.x+r.width/2,y=r.y+r.height/2;"
            "const base={x:x,y:y,w:r.width,h:r.height,vw:vw,vh:vh,disabled:disabled,readonly:readonly,editable:!!editable};"
            "if(!(r.width>0&&r.height>0))return JSON.stringify(Object.assign({},base,{ok:false,reason:'zero_size'}));"
            "if(!(x>=0&&y>=0&&x<vw&&y<vh))return JSON.stringify(Object.assign({},base,{ok:false,reason:'out_of_viewport'}));"
            "const hit=document.elementFromPoint(x,y);"
            "const hitDesc=hit?(hit.tagName.toLowerCase()+(hit.id?'#'+hit.id:'')+(hit.className&&typeof hit.className==='string'&&hit.className.trim()?'.'+hit.className.trim().split(/\\s+/).join('.'):'')):null;"
            "if(!hit||!(hit===el||el.contains(hit)))return JSON.stringify(Object.assign({},base,{ok:false,reason:'obscured',hit:hitDesc}));"
            "return JSON.stringify(Object.assign({},base,{ok:true,hit:hitDesc}));})()") % json.dumps(sel)
    raw = _rs_eval(driver, tab_id, expr)
    try:
        data = json.loads(raw) if raw else None
    except Exception:
        raise _ReflexError(f"bad rect payload: {str(raw)[:200]}")
    if not isinstance(data, dict) or not data:
        raise _ReflexError(f"bad rect payload: {str(raw)[:200]}")
    return data


def _rs_rect_raise(sel, data, hover=None):
    """reason -> error text mapping (unchanged messages). hover=None => no
    hover fallback was attempted; otherwise evidence is appended."""
    reason = data.get("reason")
    note = ""
    if hover is not None:
        note = (f" [hover fallback tried: anchor src={hover.get('anchor_src')} "
                f"anchor={hover.get('anchor')}, after_ok={hover.get('after_ok')}]")
    if reason == "not_found":
        raise _ReflexError(f"element not found: {sel}{note}")
    if reason == "ambiguous":
        raise _ReflexError(f"selector ambiguous ({data.get('count')} elements): {sel}{note}")
    if reason == "disabled":
        raise _ReflexError(f"element is disabled: {sel}{note}")
    if reason == "zero_size":
        raise _ReflexError(f"element has zero size (w={data.get('w')}, h={data.get('h')}): {sel}{note}")
    if reason == "out_of_viewport":
        raise _ReflexError(f"element center outside viewport after scrollIntoView "
                           f"(x={data.get('x')}, y={data.get('y')}, viewport={data.get('vw')}x{data.get('vh')}): {sel}{note}")
    if reason == "obscured":
        raise _ReflexError(f"element is obscured at center ({data.get('x')}, {data.get('y')}) "
                           f"by {data.get('hit')!r}: {sel}{note}")
    raise _ReflexError(f"element not clickable ({reason}): {sel}{note}")


def _rs_rect(driver, tab_id, sel):
    """strict rect precheck: raises on any non-ok reason (no hover fallback)."""
    data = _rs_rect_payload(driver, tab_id, sel)
    if not data.get("ok"):
        _rs_rect_raise(sel, data)
    return data


_RS_HOVER_ANCHOR_JS = ("(()=>{const sel=%s;"
                       "const els=document.querySelectorAll(sel);"
                       "if(!els.length)return JSON.stringify({src:'not_found'});"
                       "const el=els[0];"
                       "el.scrollIntoView({block:'center',inline:'center',behavior:'instant'});"
                       "let node=el,src='self',r=el.getBoundingClientRect();"
                       "if(!(r.width>0&&r.height>0)){"
                       "node=el.parentElement;src='ancestor';"
                       "while(node&&!(node.getBoundingClientRect().width>0&&node.getBoundingClientRect().height>0)){"
                       "node=node.parentElement;}"
                       "if(!node)return JSON.stringify({src:'none'});"
                       "r=node.getBoundingClientRect();}"
                       "return JSON.stringify({x:r.x+r.width/2,y:r.y+r.height/2,w:r.width,h:r.height,src:src});})()") % "%s"


def _rs_hover_anchor(driver, tab_id, sel):
    """Return {x,y,w,h,src} hover anchor point: element center, or nearest
    non-zero-size ancestor center (src='ancestor') when the element itself
    is zero-size (e.g. .destroy revealed only on li:hover)."""
    raw = _rs_eval(driver, tab_id, _RS_HOVER_ANCHOR_JS % json.dumps(sel))
    try:
        data = json.loads(raw) if raw else None
    except Exception:
        raise _ReflexError(f"bad hover anchor payload: {str(raw)[:200]}")
    if not isinstance(data, dict):
        raise _ReflexError(f"bad hover anchor payload: {str(raw)[:200]}")
    return data


def _rs_resolve_point(driver, tab_id, sel):
    """rect probe with hover fallback for zero_size/obscured.

    Returns (ok_rect_data, hover_evidence_or_None). Raises via _rs_rect_raise
    on unrecoverable reasons (incl. after a failed hover fallback)."""
    data = _rs_rect_payload(driver, tab_id, sel)
    if data.get("ok"):
        return data, None
    reason = data.get("reason")
    if reason not in ("zero_size", "obscured"):
        _rs_rect_raise(sel, data)
    anchor = _rs_hover_anchor(driver, tab_id, sel)
    hover = {"anchor_src": anchor.get("src"),
             "anchor": ({"x": anchor.get("x"), "y": anchor.get("y")}
                        if anchor.get("src") not in ("none", "not_found") else None)}
    if anchor.get("src") in ("none", "not_found"):
        _rs_rect_raise(sel, data, hover)
    # 同批前置 focusEmu（rs_diag_mousemoved 实证：窗口失焦时单发 mouseMoved 被
    # Chrome 延迟 ~5s；同批先 focusEmu → ~0.13s。Emulation 状态随 handleBatch
    # detach 重置，故必须同批前置而非依赖 _rs_setup/_rs_click_commands 的旧设置）。
    # 本批返回值未使用 → 无 R[i] 索引影响；_rs_batch 顺序执行/首败即停语义不变。
    _rs_batch(driver, tab_id, [
        _rs_cdp("Emulation.setFocusEmulationEnabled", {"enabled": True}),
        _rs_cdp("Input.dispatchMouseEvent",
                dict(type="mouseMoved", x=anchor["x"], y=anchor["y"], buttons=0))])
    time.sleep(0.15)  # :hover style application + rect stability
    data2 = _rs_rect_payload(driver, tab_id, sel)
    # live Chrome 实证：:hover rect 可滞后于样式应用（激活 tab 下 ~0.5s 才生效），
    # 单次查询易误判 after_ok=False → 轮询至多再 4 次（每次 +0.1s）。
    for _ in range(4):
        if data2.get("ok"):
            break
        time.sleep(0.1)
        data2 = _rs_rect_payload(driver, tab_id, sel)
    hover["after_ok"] = bool(data2.get("ok"))
    if data2.get("ok"):
        return data2, hover
    _rs_rect_raise(sel, data2, hover)


def _rs_click_commands(x, y):
    # 隐藏 tab 根因（diag_click_root 实证）：background tab 无焦点时 Chrome 丢弃
    # mousePressed/mouseReleased（mousemove/:hover 正常送达），必须先
    # Emulation.setFocusEmulationEnabled(true)。_rs_run_steps 已做同样设置；
    # 此处冗余设置保证直接调 _rs_action 的路径（离线/诊断脚本）同样生效。
    # 无 mouseMoved：探针 v3 证明 press+release（带 button/clickCount）
    # 直接派发 DOM click/mousedown/focus，无需先 move。省一个 CDP 命令。
    pos = {"x": x, "y": y}
    return [
        _rs_cdp("Emulation.setFocusEmulationEnabled", {"enabled": True}),
        _rs_cdp("Input.dispatchMouseEvent", dict(pos, type="mousePressed", button="left", buttons=1, clickCount=1)),
        _rs_cdp("Input.dispatchMouseEvent", dict(pos, type="mouseReleased", button="left", buttons=0, clickCount=1)),
    ]


def _rs_press_commands(key):
    # 固定模板：公共键名 -> CDP dispatchKeyEvent 三连（rawKeyDown/keyDown/keyUp）。
    # Enter/Space 带 text（触发浏览器默认行为：提交/插入空格）；其余键无 text。
    # 绝不用页面内合成 KeyboardEvent；页面收到的是可信 CDP 键盘事件。
    cdp_key, code, vk, text = _REFLEX_KEY_DEFS[key]
    base = {"key": cdp_key, "code": code,
            "windowsVirtualKeyCode": vk, "nativeVirtualKeyCode": vk}
    kd = dict(base, type="keyDown")
    if text is not None:
        kd["text"] = text
    return [
        _rs_cdp("Input.dispatchKeyEvent", dict(base, type="rawKeyDown")),
        _rs_cdp("Input.dispatchKeyEvent", kd),
        _rs_cdp("Input.dispatchKeyEvent", dict(base, type="keyUp")),
    ]


# 固定模板：只读焦点证据（document.activeElement 的 tag/id/cls），供 press 步骤记录。
_RS_ACTIVE_ELEMENT_JS = ("(()=>{const el=document.activeElement;"
                         "if(!el)return JSON.stringify({tag:null,id:null,cls:null});"
                         "return JSON.stringify({tag:String(el.tagName||null),"
                         "id:String(el.id||null),cls:String(el.className||null)});})()")


def _rs_check_cond(driver, tab_id, cond):
    _rs_validate_cond(cond)
    return bool(_rs_eval(driver, tab_id, _RS_COND_JS % json.dumps(cond, ensure_ascii=False)))


_RS_RUN_ID_RE = r"R\d{6}-[0-9a-f]{6}"


def _rs_new_run_id():
    # 服务端生成的 per-run 证据 id：调用方不可传入；join 路径前必经 _RS_RUN_ID_RE 校验
    import uuid
    return "R" + time.strftime("%H%M%S") + "-" + uuid.uuid4().hex[:6]


def _rs_evidence_base():
    # GA 根：优先服务进程 script_dir，缺失时回退 cwd（离线测试场景）
    return globals().get("script_dir") or os.getcwd()


def _rs_evidence_append(base, run_id, rec):
    # 向 temp/reflex_evidence/<run_id>/evidence.jsonl 追加一条证据记录（run_id 必须已通过正则校验）
    ev_root = os.path.join(base, "temp", "reflex_evidence", run_id)
    os.makedirs(ev_root, exist_ok=True)
    with open(os.path.join(ev_root, "evidence.jsonl"), "a", encoding="utf-8") as f:
        f.write(json.dumps(rec, ensure_ascii=False) + "\n")


def _rs_shot(driver, tab_id, ctx):
    # shot: viewport-only 截图（固定 CDP 模板，绝不发送 captureBeyondViewport/full_page）；
    # run_id/seq/页面信息全部由 _rs_run_steps 服务端经 ctx 注入，调用方不可传入；
    # 任何捕获/解码/校验/落盘失败 => 步骤失败（fail-closed），失败时尽力补记 shot_error 证据
    import base64, uuid
    t0 = time.time()
    ctx = ctx or {}
    run_id = ctx.get("run_id")
    seq = ctx.get("seq")
    info = ctx.get("info") or {}
    base = _rs_evidence_base()
    rec = {"ts": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "run_id": run_id, "path_id": "native",
           "url": info.get("url"), "origin": info.get("origin"), "title": info.get("title"),
           "seq": seq, "action": "shot"}
    rid_ok = isinstance(run_id, str) and re.fullmatch(_RS_RUN_ID_RE, run_id) is not None
    seq_ok = isinstance(seq, int) and not isinstance(seq, bool) and seq >= 0
    try:
        if not rid_ok:
            raise _ReflexError(f"invalid server run_id {run_id!r}")
        if not seq_ok:
            raise _ReflexError(f"invalid seq {seq!r}")
        res = _rs_batch(driver, tab_id, [_rs_cdp("Page.captureScreenshot", {"format": "png"})], timeout=25)[0]
        if not isinstance(res, dict) or not isinstance(res.get("data"), str):
            raise _ReflexError("bad captureScreenshot result: %s" % str(res)[:200])
        try:
            raw = base64.b64decode(res["data"], validate=True)
        except Exception as e:
            raise _ReflexError("base64 decode failed: %s" % e)
        if len(raw) < 24 or raw[:8] != b"\x89PNG\r\n\x1a\n":
            raise _ReflexError("response is not a valid PNG (magic/size mismatch, %d bytes)" % len(raw))
        width = int.from_bytes(raw[16:20], "big")
        height = int.from_bytes(raw[20:24], "big")
        out_dir = os.path.join(base, "temp", "reflex_evidence", run_id, "shots")
        os.makedirs(out_dir, exist_ok=True)
        fname = "shot_seq%02d_%s.png" % (seq, uuid.uuid4().hex[:8])
        fpath = os.path.join(out_dir, fname)
        with open(fpath, "wb") as f:
            f.write(raw)
        rel = os.path.relpath(fpath, base).replace("\\", "/")
        ms = round((time.time() - t0) * 1000)
        rec.update({"ok": True, "ms": ms, "shot": {"path": rel, "bytes": len(raw)}, "full_page": False})
        _rs_evidence_append(base, run_id, rec)  # 证据落盘失败 => 步骤失败（不允许假成功）
        return {"shot": True, "path": rel, "bytes": len(raw), "width": width, "height": height,
                "format": "png", "full_page": False,
                "capture": "viewport-only (captureBeyondViewport not sent)", "ms": ms}
    except Exception as e:
        msg = str(e) if isinstance(e, _ReflexError) else f"{type(e).__name__}: {e}"
        err = _ReflexError("shot: " + msg)
        rec.update({"ok": False, "ms": round((time.time() - t0) * 1000),
                    "shot_error": str(err)[:300], "full_page": False})
        if rid_ok and seq_ok:
            try:
                _rs_evidence_append(base, run_id, rec)
            except Exception:
                pass  # 尽力而为：证据写失败不得掩盖原始 shot 错误
        raise err


def _rs_action(driver, tab_id, name, params, ctx=None):
    t0 = time.time()
    if name == "click":
        sel = params["selector"]
        rect, hover = _rs_resolve_point(driver, tab_id, sel)
        _rs_batch(driver, tab_id, _rs_click_commands(rect["x"], rect["y"]))
        res = {"selector": sel,
               "rect": {k: rect.get(k) for k in ("x", "y", "w", "h", "vw", "vh", "hit")},
               "ms": round((time.time() - t0) * 1000)}
        if hover is not None:
            res["hover"] = hover
        return res
    if name == "type":
        sel = params["selector"]
        text = params["text"]
        rect, hover = _rs_resolve_point(driver, tab_id, sel)
        if not rect.get("editable"):
            raise _ReflexError(f"element is not editable (requires input/textarea/contenteditable): {sel}")
        _rs_batch(driver, tab_id, _rs_click_commands(rect["x"], rect["y"]))
        time.sleep(0.15)
        _rs_batch(driver, tab_id, [_rs_cdp("Input.insertText", {"text": text})])
        res = {"selector": sel, "typed_len": len(text),
               "rect": {k: rect.get(k) for k in ("x", "y", "w", "h", "vw", "vh", "hit")},
               "ms": round((time.time() - t0) * 1000)}
        if hover is not None:
            res["hover"] = hover
        return res
    if name == "press":
        key = params["key"]
        # 焦点证据：派发前记录 document.activeElement（固定模板、只读）；
        # 解析失败降级为 None，不杀步骤。
        active = None
        try:
            raw = _rs_eval(driver, tab_id, _RS_ACTIVE_ELEMENT_JS)
            parsed = json.loads(raw) if isinstance(raw, str) else raw
            if isinstance(parsed, dict):
                active = parsed
        except Exception:
            active = None
        cmds = _rs_press_commands(key)
        _rs_batch(driver, tab_id, cmds)
        return {"key": key,
                "active_element": active,
                "cdp": [{"method": c["method"], "type": (c["params"] or {}).get("type")} for c in cmds],
                "ms": round((time.time() - t0) * 1000)}
    if name == "read":
        sel = params["selector"]
        raw = _rs_eval(driver, tab_id,
                       "(()=>{const sel=%s;const els=document.querySelectorAll(sel);"
                       "if(!els.length)return JSON.stringify({found:false,reason:'not_found',text:''});"
                       "if(els.length>1)return JSON.stringify({found:false,reason:'ambiguous',count:els.length,text:''});"
                       "return JSON.stringify({found:true,text:String(els[0].textContent||'').trim()});})()"
                       % json.dumps(sel))
        try:
            payload = json.loads(raw)
        except Exception:
            raise _ReflexError(f"bad read payload for {sel}: {str(raw)[:200]}")
        if not isinstance(payload, dict) or not payload.get("found"):
            if isinstance(payload, dict) and payload.get("reason") == "ambiguous":
                raise _ReflexError(f"selector ambiguous for read ({payload.get('count')} elements): {sel}")
            raise _ReflexError(f"element not found for read: {sel}")
        full_text = str(payload.get("text", ""))
        return {"selector": sel, "found": True, "text": full_text[:2000],
                "truncated": len(full_text) > 2000, "ms": round((time.time() - t0) * 1000)}
    if name == "observe":
        info = _rs_info(driver, tab_id)
        # events: names recorded by the page-side collector during this batch
        # (upstream Reflex observe semantics: info["events"] = event_names()).
        # A failed event read degrades to [] instead of killing the batch
        # (collector injection itself is fail-closed at batch start).
        events = []
        try:
            raw = _rs_eval(driver, tab_id, _RS_EVENT_NAMES_JS)
            parsed = json.loads(raw) if isinstance(raw, str) else raw
            if isinstance(parsed, list):
                events = [str(x) for x in parsed]
        except Exception:
            events = []
        return {"url": info["url"], "title": info.get("title", ""), "ready": info.get("ready", ""),
                "text": info.get("text", ""), "events": events,
                "ms": round((time.time() - t0) * 1000)}
    if name == "verify":
        cond = params["condition"]
        ok = _rs_check_cond(driver, tab_id, cond)
        return {"condition": cond, "ok": bool(ok), "ms": round((time.time() - t0) * 1000)}
    if name == "wait":
        wtype = params["type"]
        value = params["value"]
        timeout_ms = _rs_validate_timeout(params.get("timeout_ms", 5000))
        if wtype == "url_contains":
            deadline = t0 + timeout_ms / 1000.0
            ok = False
            while time.time() < deadline:
                try:
                    if value in _rs_info(driver, tab_id)["url"]:
                        ok = True
                        break
                except _ReflexError:
                    pass
                time.sleep(0.12)
            mode = "host polling (page-context loss treated as not-yet)"
        else:
            spec = {"type": _REFLEX_WAIT_CTYPE[wtype], "value": value, "timeout_ms": timeout_ms}
            val = _rs_eval(driver, tab_id, _RS_WAIT_JS % json.dumps(spec, ensure_ascii=False),
                           timeout=timeout_ms / 1000.0 + 15)
            ok = bool(isinstance(val, dict) and val.get("ok"))
            mode = "page-side MutationObserver+interval, single CDP call"
        if not ok:
            raise _ReflexError(f"wait timeout after {timeout_ms}ms: {wtype}={value!r}")
        return {"type": wtype, "value": value, "ok": True,
                "waited_ms": round((time.time() - t0) * 1000), "mode": mode}
    if name == "turbo":
        ops = _rs_validate_turbo_ops(params["ops"])
        raw = _rs_eval(driver, tab_id, _RS_TURBO_JS % json.dumps(ops, ensure_ascii=False))
        if isinstance(raw, str):
            try:
                res = json.loads(raw)
            except Exception:
                raise _ReflexError(f"bad turbo payload: {str(raw)[:200]}")
        elif isinstance(raw, dict):
            res = raw
        else:
            raise _ReflexError(f"bad turbo result type: {type(raw).__name__}")
        out = {"input_mode": "page-side synthetic (untrusted el.click()/events; not trusted Input CDP)",
               "cdp_calls": 1, "n_ops": len(ops), "results": res.get("results", []),
               "stopped_at_op": res.get("stopped_at_op"), "error": res.get("error"),
               "ms": round((time.time() - t0) * 1000)}
        if not res.get("ok"):
            raise _ReflexError(f"turbo halted at op {out['stopped_at_op']}: {out['error']}")
        return out
    if name == "shot":
        return _rs_shot(driver, tab_id, ctx)
    raise _ReflexError(f"unsupported action: {name}")


def _rs_probe_after(driver, tab_id, settle=0.15):
    time.sleep(settle)
    deadline = time.time() + 2.0
    last_err = None
    while True:
        try:
            return _rs_info(driver, tab_id), None
        except _ReflexError as e:
            last_err = e
        if time.time() >= deadline:
            return None, last_err
        time.sleep(0.15)


def _rs_run_steps(driver, tab_id, steps, nav_policy="halt"):
    run_id = _rs_new_run_id()  # 每次调用服务端生成一次，调用方不可传入
    base = {"status": "success", "mode": "reflex_steps", "tab_id": tab_id, "run_id": run_id}
    try:
        info0 = _rs_setup(driver, tab_id)
    except _ReflexError as e:
        return dict(base, status="error", stop_reason=getattr(e, "stage", "probe_failed"),
                    error=str(e), steps=[], shots=[])
    start_origin = info0["origin"]
    cur = {"url": info0["url"], "origin": info0["origin"], "timeOrigin": info0.get("timeOrigin")}
    records = []
    shots = []
    status = "success"
    stopped_at = None
    stop_reason = None
    error = None
    for i, step in enumerate(steps):
        name = step["action"]
        params = step.get("params") or {}
        t0 = time.time()
        rec = {"index": i, "action": name, "ok": False}
        out = None
        step_err = None
        try:
            if "pre" in step and not _rs_check_cond(driver, tab_id, step["pre"]):
                raise _ReflexError(f"pre-condition not met: {step['pre']}")
            out = _rs_action(driver, tab_id, name, params,
                             ctx={"run_id": run_id, "seq": i, "info": info0})
            if name == "verify" and not out.get("ok"):
                step_err = f"verify failed: condition not met: {params['condition']}"
            elif "post" in step and not _rs_check_cond(driver, tab_id, step["post"]):
                step_err = f"post-condition not met: {step['post']}"
        except _ReflexError as e:
            step_err = str(e)
        except Exception as e:
            step_err = f"{type(e).__name__}: {e}"
        rec["ms"] = round((time.time() - t0) * 1000)
        if out is not None:
            rec["result"] = out
        if step_err:
            rec["ok"] = False
            rec["error"] = step_err
        else:
            rec["ok"] = True
        if name == "shot":
            ent = {"seq": i, "path": (out or {}).get("path"), "bytes": (out or {}).get("bytes"),
                   "width": (out or {}).get("width"), "height": (out or {}).get("height"),
                   "ms": rec.get("ms")}
            if step_err:
                ent["error"] = step_err
            shots.append(ent)
        settle = 0.25 if name in ("click", "type", "press", "turbo", "wait") else 0.08
        after, perr = _rs_probe_after(driver, tab_id, settle)
        nav = None
        if after is not None:
            rec["url"] = after["url"]
            rec["origin"] = after["origin"]
            if after["origin"] != start_origin:
                nav = "cross_origin"
            elif after["url"] != cur["url"] or after.get("timeOrigin") != cur.get("timeOrigin"):
                nav = "navigation"
        records.append(rec)
        if step_err:
            status = "failed"
            stopped_at = i
            stop_reason = "step_failed"
            error = step_err
            if nav:
                rec["navigation"] = nav
            break
        if after is None:
            status = "failed"
            stopped_at = i
            stop_reason = "probe_failed"
            error = f"post-step probe failed: {perr}"
            break
        if nav == "cross_origin":
            status = "error"
            stopped_at = i
            stop_reason = "cross_origin_navigation"
            error = (f"cross-origin navigation detected after step {i}: "
                     f"{cur['origin']} -> {after['origin']} ({after['url'][:200]}); batch halted")
            break
        if nav == "navigation":
            if nav_policy != "continue":
                status = "stopped"
                stopped_at = i
                stop_reason = "navigation"
                error = (f"navigation detected after step {i}: {cur['url'][:200]} -> {after['url'][:200]}; "
                         f"batch halted, continue with a new call on the new page")
                break
            # nav_policy == "continue"：同源导航不停批。确认【新文档】就绪后重置基线、
            # 重新注入焦点仿真与事件收集器，然后在新页面上继续执行剩余步骤；
            # 旧页面绝不被当作新页面，截止约3秒无法确认 => 停批（不继续）。
            old_time_origin = cur.get("timeOrigin")
            new_info = None
            deadline = time.time() + 3.0
            while True:
                try:
                    cand = _rs_info(driver, tab_id)
                    if (cand["url"] == after["url"]
                            and (cand.get("timeOrigin") != old_time_origin
                                 or after["url"] != cur["url"])):
                        new_info = cand
                        break
                except _ReflexError:
                    pass
                if time.time() >= deadline:
                    break
                time.sleep(0.1)
            if new_info is None:
                status = "stopped"
                stopped_at = i
                stop_reason = "navigation"
                error = (f"navigation detected after step {i}: {cur['url'][:200]} -> {after['url'][:200]}; "
                         f"new document not confirmed within 3s; batch halted")
                break
            try:
                R_nav = _rs_batch(driver, tab_id, [
                    _rs_cdp("Emulation.setFocusEmulationEnabled", {"enabled": True}),
                    _rs_cdp("Runtime.evaluate", {
                        "expression": _RS_EVENT_COLLECTOR_JS, "returnByValue": True,
                        "awaitPromise": True})])
                nav_msg = _rs_page_exception_msg(R_nav[1])
                if nav_msg:
                    raise _ReflexError(nav_msg)
            except _ReflexError as e:
                status = "failed"
                stopped_at = i
                stop_reason = "navigation_setup_failed"
                error = f"post-navigation setup failed on {after['url'][:200]}: {e}"
                break
            cur = {"url": new_info["url"], "origin": new_info["origin"],
                   "timeOrigin": new_info.get("timeOrigin")}
            rec["navigation"] = "continued"
            continue
    ok_count = sum(1 for r in records if r.get("ok"))
    result = dict(base)
    result.update({
        "status": status,
        "origin": start_origin,
        "steps_total": len(steps),
        "steps_completed": ok_count,
        "stopped_at": stopped_at,
        "stop_reason": stop_reason,
        "steps": records,
        "shots": shots,
    })
    if error:
        result["error"] = error
    return result


def _reflex_web_execute(driver, switch_tab_id, reflex_steps, nav_policy="halt"):
    tab = "" if switch_tab_id is None else str(switch_tab_id).strip()
    if not tab:
        return {"status": "error", "mode": "reflex_steps",
                "error": "reflex_steps requires explicit switch_tab_id (online tab id); refusing default_session_id fallback"}
    if not tab.isdigit():
        return {"status": "error", "mode": "reflex_steps",
                "error": f"switch_tab_id must be a numeric tab id: {tab!r}"}
    if nav_policy is None:
        nav_policy = "halt"
    if nav_policy not in ("halt", "continue"):
        return {"status": "error", "mode": "reflex_steps",
                "error": f"nav_policy must be 'halt' or 'continue': {nav_policy!r}"}
    try:
        steps = _rs_parse_steps(reflex_steps)
    except _ReflexError as e:
        return {"status": "error", "mode": "reflex_steps", "error": f"validation failed: {e}"}
    sessions = driver.get_all_sessions()
    target = next((s for s in sessions if str(s.get("id")) == tab), None)
    if target is None:
        return {"status": "error", "mode": "reflex_steps",
                "error": f"switch_tab_id {tab} is not an online tab/session; refusing fallback"}
    if target.get("type") != "ext_ws":
        return {"status": "error", "mode": "reflex_steps",
                "error": f"switch_tab_id {tab} is not an ext_ws extension-bridge session; refusing fallback"}
    return _rs_run_steps(driver, tab, steps, nav_policy=nav_policy)


def web_execute_js(script=None, switch_tab_id=None, no_monitor=False, new_tab_url=None, reflex_steps=None, close_tab_id=None, nav_policy=None):
    """执行 JS 脚本来控制浏览器，并捕获结果和页面变化；new_tab_url 则仅通过扩展桥新建后台标签；
    reflex_steps 则按 A 边界在显式 switch_tab_id 上执行固定模板白名单步骤（不执行调用方 JS），
    nav_policy（仅 reflex_steps）控制步骤后检测到导航时的行为：halt(默认)=停批，
    continue=同源导航确认新文档后在新页面继续执行剩余步骤；
    close_tab_id 仅关闭本进程经 new_tab_url 创建的后台标签（登记 fail-closed），与其他入口互斥"""
    global driver
    try:
        if driver is None: first_init_driver()
        if close_tab_id is not None and str(close_tab_id).strip():
            # Patch P: 关闭模式——与 reflex_steps/script/new_tab_url 互斥；只走登记关闭，fail-closed
            if reflex_steps is not None or new_tab_url or (script is not None and str(script).strip()):
                return {"status": "error", "mode": "close_tab",
                        "error": "close_tab_id 与 reflex_steps/script/new_tab_url 互斥，不可同时提供"}
            return _close_owned_tab_via_extension_bridge(str(close_tab_id).strip())
        if reflex_steps is not None:
            if new_tab_url:
                return {"status": "error", "mode": "reflex_steps", "error": "reflex_steps 与 new_tab_url 互斥，不能同时使用"}
            if script is not None and str(script).strip():
                return {"status": "error", "mode": "reflex_steps", "error": "reflex_steps 与 script 互斥；步骤模式不执行调用方 JS"}
            return _reflex_web_execute(driver, switch_tab_id, reflex_steps, nav_policy=nav_policy)
        if len(driver.get_all_sessions()) == 0: return {"status": "error", "msg": "没有可用的浏览器标签页，查L3记忆分析原因。"}
        if new_tab_url:
            return _new_tab_via_extension_bridge(new_tab_url)
        if not script or not str(script).strip():
            return {"status": "error", "msg": "script missing"}
        if switch_tab_id: driver.default_session_id = str(switch_tab_id)
        import simphtml
        result = simphtml.execute_js_rich(script, driver, no_monitor=no_monitor)
        return result
    except Exception as e: return {"status": "error", "msg": format_error(e)}

def expand_file_refs(text, base_dir=None):
    """展开文本中的 {{file:路径:起始行:结束行}} 引用为实际文件内容。
    可与普通文本混排。展开失败抛 ValueError。
    base_dir: 相对路径的基准目录，默认为进程 cwd"""
    pattern = r'\{\{file:(.+?):(\d+):(\d+)\}\}'
    def replacer(match):
        path, start, end = match.group(1), int(match.group(2)), int(match.group(3))
        path = os.path.abspath(os.path.join(base_dir or '.', path))
        if not os.path.isfile(path): raise ValueError(f"引用文件不存在: {path}")
        with open(path, 'r', encoding='utf-8') as f: lines = f.readlines()
        if start < 1 or end > len(lines) or start > end: raise ValueError(f"行号越界: {path} 共{len(lines)}行, 请求{start}-{end}")
        return ''.join(lines[start-1:end])
    return re.sub(pattern, replacer, text)
    
def _file_newline(path):
    endings = set(re.findall(rb'\r\n|[\r\n]', Path(path).read_bytes())) if os.path.exists(path) else set()
    return next(iter(endings)).decode() if len(endings) == 1 else None

def _arg(args, name, default, type=None):
    v = args.get(name, default)
    if type is int:
        try: return int(v)
        except (TypeError, ValueError): return default
    if type is bool:
        if isinstance(v, str): return v.strip().lower() in ('1','true','yes','y','on')
        return default if v is None else bool(v)
    return v

def file_patch(path: str, old_content: str, new_content: str):
    """在文件中寻找唯一的 old_content 块并替换为 new_content"""
    path = str(Path(path).resolve())
    try:
        if not os.path.exists(path): return {"status": "error", "msg": "file not found"}
        with open(path, 'r', encoding='utf-8') as f: full_text = f.read()
        if not old_content: return {"status": "error", "msg": "old_content is blank"}
        count = full_text.count(old_content)
        if count == 0: return {"status": "error", "msg": "old_content is not found. Suggestion: use file_read to check current file content, make more small patches. Don't huge overwrite (even with code)"}
        if count > 1: return {"status": "error", "msg": f"find {count} matches, unable to determine unique position. Provide a longer, more specific old_content to ensure uniqueness. Suggestion: include context lines to enhance features, or modify in smaller segments."}
        updated_text = full_text.replace(old_content, new_content)
        with open(path, 'w', encoding='utf-8', newline=_file_newline(path)) as f: f.write(updated_text)
        return {"status": "success", "msg": "file patched successfully"}
    except Exception as e: return {"status": "error", "msg": str(e)}

_read_dirs = set()
def _scan_files(base, depth=2):
    try:
        for e in os.scandir(base):
            if e.is_file(): yield (e.name, e.path)
            elif depth > 0 and e.is_dir(follow_symlinks=False): yield from _scan_files(e.path, depth - 1)
    except (PermissionError, OSError): pass
def file_read(path, start=1, keyword=None, count=200, show_linenos=True):
    # [LOCAL PATCH I] 结构化文件（json/jsonl/csv）默认调用返回 schema+2 samples，
    # 比逐行翻页省 tokens；keyword/start/count 分页时 fail-closed 保留原始窗口。
    try:
        from trunc_policy import summarize_structured_file, PY_PARTIAL_HINT
    except Exception:
        summarize_structured_file = None
        PY_PARTIAL_HINT = ""
    try:
        if summarize_structured_file is not None:
            _sum = summarize_structured_file(path, start=start, keyword=keyword, count=count)
            if _sum:
                _read_dirs.add(os.path.dirname(os.path.abspath(path)))
                return _sum
    except Exception:
        pass
    try:
        with open(path, 'r', encoding='utf-8', errors='replace') as f:
            stream = ((i, l.rstrip('\r\n')) for i, l in enumerate(f, 1))
            stream = itertools.dropwhile(lambda x: x[0] < start, stream)
            keyword_fallback = False
            fallback_notice = ""
            last_line = start - 1
            if keyword:
                before = collections.deque(maxlen=count//3)
                fallback_res = []
                needle = keyword.lower()
                for i, l in stream:
                    last_line = i
                    if len(fallback_res) < count:
                        fallback_res.append((i, l))
                    lowered = l.lower()
                    pos = lowered.find(needle)
                    if pos >= 0:
                        match_line = i
                        match_info = (pos, pos + len(needle), len(lowered))
                        del lowered
                        res = list(before) + [(i, l)] + list(itertools.islice(stream, count - len(before) - 1))
                        break
                    del lowered
                    before.append((i, l))
                else:
                    keyword_fallback = True
                    res = fallback_res
            else:
                res = list(itertools.islice(stream, count))
            realcnt = len(res); L_MAX = min(max(100, 256000//max(realcnt,1)), 8000); TAG = " ... [TRUNCATED]"
            if keyword_fallback:
                # The old fallback reopened the file. Reuse the first page while
                # preserving its capped 5000-line total-size disclosure.
                remaining = min(5000, max(0, last_line - (start - 1 + realcnt)))
            else:
                remaining = sum(1 for _ in itertools.islice(stream, 5000))
            total_lines = (res[0][0] - 1 if res else start - 1) + realcnt + remaining
            tl_str = f"{total_lines}+" if remaining >= 5000 else str(total_lines)
            partial = total_lines > realcnt
            total_tag = f"[FILE] {tl_str} lines" + (f" | PARTIAL showing {realcnt}; assess need for more" if partial else "") + "\n"
            if keyword and not keyword_fallback:
                from trunc_policy import keyword_line_window
                res = [(i, keyword_line_window(l, keyword, L_MAX,
                        match_info=match_info if i == match_line else
                        ((-1, -1, 0) if i < match_line else None))) for i, l in res]
            elif keyword_fallback:
                fallback_notice = f"Keyword '{keyword}' not found after line {start}. Falling back to content from line {start}:\n\n"
            else:
                res = [(i, l if len(l) <= L_MAX else l[:L_MAX] + TAG) for i, l in res]
            result = "\n".join(f"{i}|{l}" if show_linenos else l for i, l in res)
            if show_linenos: result = total_tag + result
            if fallback_notice: result = fallback_notice + result
            elif partial: result += f"\n\n[FILE PARTIAL: showing {realcnt}/{tl_str} lines; assess need for more]"
            if partial and PY_PARTIAL_HINT and str(path).lower().endswith(".py"):
                result += "\n\n" + PY_PARTIAL_HINT
            _read_dirs.add(os.path.dirname(os.path.abspath(path)))
            return result
    except FileNotFoundError:
        msg = f"Error: File not found: {path}"
        try:
            tgt = os.path.basename(path); parent = os.path.dirname(os.path.abspath(path)); scan = os.path.dirname(parent)
            roots = [parent, scan] + [d for d in _read_dirs if not d.startswith(scan)]
            cands = list(dict.fromkeys(itertools.islice((c for base in roots for c in _scan_files(base)), 2000)))
            top = sorted([(difflib.SequenceMatcher(None, tgt.lower(), c[0].lower()).ratio(), c) for c in cands[:2000]], key=lambda x: -x[0])[:5]
            top = [(s, c) for s, c in top if s > 0.3]
            if top: msg += "\n\nDid you mean:\n" + "\n".join(f"  {c[1]}  ({s:.0%})" for s, c in top)
        except Exception: pass
        return msg
    except Exception as e: return f"Error: {str(e)}"

def smart_format(data, max_str_len=100, omit_str=' ... '):
    if not isinstance(data, str): data = str(data)
    if len(data) < max_str_len + len(omit_str)*2: return data
    return f"{data[:max_str_len//2]}{omit_str}{data[-max_str_len//2:]}"

def consume_file(dr, file):
    if dr and os.path.exists(os.path.join(dr, file)): 
        with open(os.path.join(dr, file), encoding='utf-8', errors='replace') as f: content = f.read()
        os.remove(os.path.join(dr, file))
        return content

class GenericAgentHandler(BaseHandler):
    '''Generic Agent 工具库，包含多种工具的实现。工具函数自动加上了 do_ 前缀。实际工具名没有前缀。'''
    def __init__(self, parent, last_history=None, cwd='./temp'):
        self.parent = parent
        self.working = {}
        self.cwd = cwd;  self.current_turn = 0
        self.history_info = last_history if last_history else []
        self.code_stop_signal = []
        self._done_hooks = []
        self.print = safe_print

    def _get_tool_maxlen(self, l, args, growth_rate=1.0):
        multiplier = 1 + (self.parent.get_ctx_multiplier() - 1) * growth_rate
        return int(l * multiplier / args.get('_tool_num', 1))
    def _get_abs_path(self, path):
        if not path: return ""
        return os.path.abspath(os.path.join(self.cwd, path))   

    def _extract_code_block(self, response, code_type):
        code_type = {'python':'python|py', 'powershell':'powershell|ps1|pwsh', 'bash':'bash|sh|shell'}.get(code_type, re.escape(code_type))
        matches = re.findall(rf"```(?:{code_type})\n(.*?)\n```", response.content, re.DOTALL)
        return matches[-1].strip() if matches else None

    def do_code_run(self, args, response):
        '''执行代码片段，有长度限制，不允许代码中放大量数据，如有需要应当通过文件读取进行。'''
        mode = args.get('output_mode', 'legacy')
        if mode not in ('legacy', 'narrow') or (mode == 'narrow' and args.get('inline_eval')):
            return StepOutcome({'status': 'error', 'msg': 'output_mode must be legacy/narrow; narrow requires subprocess execution (no inline_eval).'}, next_prompt='')
        code_type = args.get("type") or "python"
        code = args.get("code") or args.get("script")
        if not code:
            code = self._extract_code_block(response, code_type)
            if not code: return StepOutcome("[Error] Code missing. Must use reply code block or 'script' arg.", next_prompt="\n")
        if not args.get("type") and re.match(r"^\s*(ls|cd|pwd|dir|echo|cat|git|pip|npm|curl|ssh)(\s|$)", code): code_type = "shell"
        timeout = _arg(args, "timeout", 60, int)
        raw_path = os.path.join(self.cwd, args.get("cwd", './'))
        cwd = os.path.normpath(os.path.abspath(raw_path))
        code_cwd = os.path.normpath(self.cwd)
        maxlen = self._get_tool_maxlen(10000, args)
        if timeout > 600: result = '[ERROR] Timeout must be <= 600 seconds; code not executed. Run time-consuming code in the background instead of waiting for it to finish in the foreground, verify it started successfully, and monitor it until completion or failure.'
        elif code_type == 'python' and _arg(args, "inline_eval", False, bool):
            ns = {'handler':self, 'parent':self.parent, 'history':json.dumps(self.parent.llmclient.backend.history)}
            old_cwd = os.getcwd()
            try:
                os.chdir(cwd)
                try:
                    try: result = repr(eval(code, ns))
                    except SyntaxError: exec(code, ns); result = ns.get('_r', 'OK')
                except Exception as e: result = f'Error: {e}'
            finally: os.chdir(old_cwd)
        else: result = yield from code_run(code, code_type, timeout, cwd, code_cwd=code_cwd, stop_signal=self.code_stop_signal, maxlen=maxlen, myprint=self.print, output_mode=mode)
        next_prompt = self._get_anchor_prompt(skip=args.get('_index', 0) > 0)
        return StepOutcome(result, next_prompt=next_prompt)
    
    def do_ask_user(self, args, response):
        question = args.get("question", "请提供输入：")
        candidates = args.get("candidates", [])
        result = ask_user(question, candidates)
        yield f"Waiting for your answer ...\n"
        return StepOutcome(result, next_prompt="", should_exit=True)
    
    def do_web_scan(self, args, response):
        '''获取当前页面内容和标签页列表。也可用于切换标签页。
        注意：HTML经过简化，边栏/浮动元素等可能被过滤。如需查看被过滤的内容请用execute_js。
        tabs_only=true时仅返回标签页列表，不获取HTML（省token）'''
        tabs_only = _arg(args, "tabs_only", False, bool)
        switch_tab_id = args.get("switch_tab_id", None)
        text_only = _arg(args, "text_only", False, bool)
        maxlen = self._get_tool_maxlen(35000, args, growth_rate=0.5)
        result = web_scan(tabs_only=tabs_only, switch_tab_id=switch_tab_id, text_only=text_only, maxlen=maxlen)
        content = result.pop("content", None)
        yield f'[Info] {str(result)}\n'
        if content: result = json.dumps(result, ensure_ascii=False, default=json_default) + f"\n```html\n{content}\n```"
        next_prompt = "\n"
        return StepOutcome(result, next_prompt=next_prompt)
    
    def do_web_execute_js(self, args, response):
        '''web情况下的优先使用工具，基于 Reflex 执行层。浏览交互默认使用 reflex_steps 步骤模式：白名单语义步骤（click/type/read/observe/verify/wait/turbo/shot），必须显式 switch_tab_id 指定在线 ext_ws 标签，无在线标签时明确报错、不回退；script 仅在 reflex_steps 无法表达的复杂操作时作为逃生通道显式使用，不作默认。new_tab_url 用于新建后台标签开页，与 reflex_steps/script 互斥。close_tab_id 用于关闭本进程经 new_tab_url 创建的后台标签（登记 fail-closed，只关自己建的），与其他入口互斥。支持将结果保存到文件供后续读取分析。'''
        new_tab_url = (args.get("new_tab_url") or "").strip()
        reflex_steps = args.get("reflex_steps", None)
        close_tab_id = args.get("close_tab_id", None)
        close_tab_id = str(close_tab_id).strip() if close_tab_id is not None else ""
        if close_tab_id:
            # Patch P: 关闭模式——互斥校验在前；只走登记关闭（fail-closed），不提取 script
            script_arg = args.get("script", "")
            has_script = (script_arg.strip() if isinstance(script_arg, str) else bool(script_arg))
            if reflex_steps is not None or new_tab_url or has_script:
                result = {"status": "error", "mode": "close_tab",
                          "error": "close_tab_id 与 reflex_steps/script/new_tab_url 互斥，不可同时提供"}
            else:
                result = web_execute_js(None, close_tab_id=close_tab_id)
        elif reflex_steps is not None:
            # 步骤模式：不执行调用方 JS，不做 code-block/文件路径提取，不允许 new_tab_url；
            # switch_tab_id 必须由调用方显式给出（不接受 tab_id 别名/default_session_id 回退）
            if new_tab_url:
                result = {"status": "error", "mode": "reflex_steps", "error": "reflex_steps 与 new_tab_url 互斥，不能同时使用"}
            else:
                script_arg = args.get("script", "")
                result = web_execute_js(script_arg if isinstance(script_arg, str) and script_arg.strip() else None,
                                        switch_tab_id=args.get("switch_tab_id"),
                                        reflex_steps=reflex_steps)
        else:
            script = args.get("script", "") or self._extract_code_block(response, "javascript")
            if new_tab_url:
                result = web_execute_js(None, new_tab_url=new_tab_url)
            else:
                if not isinstance(script, str): script = json.dumps(script, ensure_ascii=False, default=json_default) if isinstance(script, (dict, list)) else str(script)
                if not script or not script.strip(): return StepOutcome("[Error] Script missing. Use ```javascript block or 'script' arg.", next_prompt="\n")
                abs_path = self._get_abs_path(script.strip())
                if os.path.isfile(abs_path):
                    with open(abs_path, 'r', encoding='utf-8') as f: script = f.read()
                switch_tab_id = args.get("switch_tab_id") or args.get("tab_id")
                no_monitor = _arg(args, "no_monitor", False, bool)
                result = web_execute_js(script, switch_tab_id=switch_tab_id, no_monitor=no_monitor)
        save_to_file = args.get("save_to_file", "")
        if save_to_file and "js_return" in result:
            content = str(result["js_return"] or '')
            abs_path = self._get_abs_path(save_to_file)
            result["js_return"] = smart_format(content, max_str_len=170)
            try:
                with open(abs_path, 'w', encoding='utf-8') as f: f.write(str(content))
                result["js_return"] += f"\n\n[已保存完整内容到 {abs_path}]"
            except: result['js_return'] += f"\n\n[保存失败，无法写入文件 {abs_path}]"
        show = smart_format(json.dumps(result, ensure_ascii=False, indent=2, default=json_default), max_str_len=300)
        self.print("Web Execute JS Result:", show)
        yield f"JS 执行结果:\n{show}\n"
        next_prompt = self._get_anchor_prompt(skip=args.get('_index', 0) > 0)
        result = json.dumps(result, ensure_ascii=False, default=json_default)
        maxlen = self._get_tool_maxlen(8000, args)
        return StepOutcome(smart_format(result, max_str_len=maxlen), next_prompt=next_prompt)
    
    def do_file_patch(self, args, response):
        path = self._get_abs_path(args.get("path", ""))
        yield f"[Action] Patching file: {path}\n"
        old_content = args.get("old_content", "")
        new_content = args.get("new_content", "")
        try: new_content = expand_file_refs(new_content, base_dir=self.cwd)
        except ValueError as e:
            yield f"[Status] ❌ 引用展开失败: {e}\n"
            return StepOutcome({"status": "error", "msg": str(e)}, next_prompt="\n")
        result = file_patch(path, old_content, new_content)
        yield f"\n{str(result)}\n"
        next_prompt = self._get_anchor_prompt(skip=args.get('_index', 0) > 0)
        return StepOutcome(result, next_prompt=next_prompt)
    
    def do_file_write(self, args, response):
        '''用于对整个文件的大量处理，精细修改要用file_patch。
        需要将要写入的内容放在<file_content>标签内，或者放在代码块中'''
        path = self._get_abs_path(args.get("path", ""))
        mode = args.get("mode", "overwrite")  # overwrite/append/prepend
        action_str = {"prepend": "Prepending to", "append": "Appending to"}.get(mode, "Overwriting")
        yield f"[Action] {action_str} file: {os.path.basename(path)}\n"
        if 'global_mem_insight.txt' in path:
            return StepOutcome({"status": "error", "msg": "L1 must be patched carefully, no whole write! See template in assets/, the patch should be **short**, **literal** index, **general** enough to reuse next time in different context!"}, next_prompt="\n")

        def extract_robust_content(text):
            tags = re.findall(r"<file_content[^>]*>(.*?)</file_content>", text, re.DOTALL)
            if tags: return tags[-1].strip()
            blocks = re.findall(r"```[^\n]*\n([\s\S]*?)```", text)
            if blocks: return blocks[-1].strip()
            return None
        
        content = args.get('content') or extract_robust_content(response.content)
        if not content:
            yield f"[Status] ❌ 失败: 未在回复中找到<file_content>代码块内容\n"
            return StepOutcome({"status": "error", "msg": "No content found. Blank is not supported. Put content inside <file_content>...</file_content> tags in your reply body before call file_write."}, next_prompt="\n")
        try:
            new_content = expand_file_refs(content, base_dir=self.cwd)
            if mode == "prepend":
                old = open(path, 'r', encoding="utf-8").read() if os.path.exists(path) else ""
                open(path, 'w', encoding="utf-8", newline=_file_newline(path)).write(new_content + old)
            else:
                with open(path, 'a' if mode == "append" else 'w', encoding="utf-8", newline=_file_newline(path)) as f: f.write(new_content)
            yield f"[Status] ✅ {mode.capitalize()} 成功 ({len(new_content)} bytes)\n"
            next_prompt = self._get_anchor_prompt(skip=args.get('_index', 0) > 0)
            if len(new_content) > 5000: next_prompt = "\n[SYSTEM TIPS] WRITE TOO LONG! MUST RECHECK HALLUCINATIONS! SMALL WRITES OR PATCHES NEXT TIME!"
            return StepOutcome({"status": "success", 'writed_bytes': len(new_content)}, next_prompt=next_prompt)
        except Exception as e:
            yield f"[Status] ❌ 写入异常: {str(e)}\n"
            return StepOutcome({"status": "error", "msg": str(e)}, next_prompt="\n")
        
    def do_file_read(self, args, response):
        '''读取文件内容。从第start行开始读取。如有keyword则返回第一个keyword(忽略大小写)周边内容'''
        path = self._get_abs_path(args.get("path", ""))
        yield f"\n[Action] Reading file: {path}\n"
        version_mode = args.get('version_mode', 'legacy')
        if 'selection' in args:
            if version_mode != 'legacy' or any(k in args for k in ('start', 'count', 'keyword', 'show_linenos', 'baseline')):
                return StepOutcome({'status': 'error', 'complete': False,
                                    'kind': 'selection_options_conflict'}, next_prompt='\n')
            from delivery_selective_read import selective_read
            result = selective_read(path, args['selection'],
                                    expected_version=args.get('expected_version'),
                                    max_output=self._get_tool_maxlen(15000, args))
            log_memory_access(path)
            return StepOutcome(result, next_prompt=self._get_anchor_prompt(skip=args.get('_index', 0) > 0))
        if 'expected_version' in args:
            return StepOutcome({'status': 'error', 'kind': 'expected_version_requires_selection',
                                'complete': False}, next_prompt='\n')
        if version_mode != 'legacy':
            from delivery_version_read import version_read
            if any(k in args for k in ('start', 'count', 'keyword', 'show_linenos')):
                return StepOutcome({'status': 'error', 'complete': False,
                                    'kind': 'version_mode_requires_whole_file',
                                    'recovery': 'Omit paging/keyword/line-number options, or use legacy mode.'}, next_prompt='\n')
            result = version_read(path, mode=version_mode, baseline=args.get('baseline'),
                                  max_output=self._get_tool_maxlen(15000, args))
            log_memory_access(path)
            return StepOutcome(result, next_prompt=self._get_anchor_prompt(skip=args.get('_index', 0) > 0))
        start = _arg(args, "start", 1, int)
        count = _arg(args, "count", 200, int)
        keyword = args.get("keyword")
        show_linenos = _arg(args, "show_linenos", True, bool)
        result = file_read(path, start=start, keyword=keyword,
                           count=count, show_linenos=show_linenos)
        if show_linenos and not result.startswith("Error:"): result = '由于设置了show_linenos，以下返回信息为：(行号|)内容 。\n' + result 
        import re
        keyword_truncated = re.search(
            r'(?m)^(?:\d+\|)?\[TRUNCATED\] \[chars \d+:\d+ of \d+; '
            r'match -?\d+:-?\d+(?:; match exceeds window)?\] ', result)
        if ' ... [TRUNCATED]' in result:
            result += '\n\n（某些行被截断，如需完整内容可改用 code_run 读取）'
        elif keyword_truncated:
            result += '\n\n（检测到截断标记；如需核实完整内容可改用 code_run 读取）'
        maxlen = self._get_tool_maxlen(15000, args)
        result = smart_format(result, max_str_len=maxlen, omit_str='\n\n[omitted long content]\n\n')
        next_prompt = self._get_anchor_prompt(skip=args.get('_index', 0) > 0)
        log_memory_access(path)
        if 'memory' in path or 'sop' in path: 
            next_prompt += "\n[SYSTEM TIPS] 正在读取记忆或SOP文件，若决定按sop执行请提取sop中的关键点（特别是靠后的）update working memory."
        return StepOutcome(result, next_prompt=next_prompt)
    
    def export_history(self, fn):
        with open(fn, 'w', encoding='utf-8') as f: json.dump(self.parent.llmclient.backend.history, f, ensure_ascii=False)
    def enter_project_mode(self, name): self.parent._ga_project_mode_name = name
    
    def do_update_working_checkpoint(self, args, response):
        '''为整个任务设定后续需要临时记忆的重点。'''
        key_info = args.get("key_info", "")
        if "key_info" in args: self.working['key_info'] = key_info
        self.working['passed_sessions'] = 0
        yield f"[Info] Updated key_info.\n"
        next_prompt = self._get_anchor_prompt(skip=args.get('_index', 0) > 0)
        if self.current_turn <= 1: next_prompt += "\n[TIPS] Working checkpoint updated. Do not call update_working_checkpoint again unless new, non-obvious facts appear. Skip for short tasks.\n"
        #next_prompt += '\n[SYSTEM TIPS] 此函数一般在任务开始或中间时调用，如果任务已成功完成应该是start_long_term_update用于结算长期记忆。\n'
        return StepOutcome({"result": "working key_info updated"}, next_prompt=next_prompt)

    def _retry_or_exit(self, prompt):
        self._empty_ct = getattr(self, '_empty_ct', 0) + 1
        if self._empty_ct >= 3: return StepOutcome({}, should_exit=True)
        return StepOutcome({}, next_prompt=prompt)

    def do_no_tool(self, args, response):
        '''这是一个特殊工具，由引擎自主调用，不要包含在TOOLS_SCHEMA里。
        当模型在一轮中未显式调用任何工具时，由引擎自动触发。
        二次确认仅在回复几乎只包含<thinking>/<summary>和一段大代码块时触发。'''
        content = getattr(response, 'content', '') or ""
        thinking = getattr(response, 'thinking', '') or ""
        if not response or (not content.strip() and not thinking.strip()):
            yield "[Warn] LLM returned an empty response. Retrying...\n"
            return self._retry_or_exit("[ERROR] Blank response, regenerate and tooluse")
        if '[!!! 流异常中断' in content[-100:] or '!!!Error:' in content[50:][-100:] or (content.endswith('</summary>') and len(content) < 100):
            return self._retry_or_exit("[ERROR] Incomplete response. Regenerate and tooluse.")
        tail = content.rstrip()[-50:]
        if 'DSML' in tail and '｜' in tail and tail.endswith('>'):
            return self._retry_or_exit("[ERROR] Tool call format invalid; no tool was called. Regenerate using proper tool calls.")
        if 'max_tokens !!!]' in content[-100:]:
            return self._retry_or_exit("[ERROR] max_tokens limit reached. Use multi small steps to do it.")
        
        # 2. 检测"包含较大代码块但未调用工具"的情况
        # 关键特征：恰好1个大代码块 + 代码块直接结尾（后面只有空白）
        code_block_pattern = r"```[a-zA-Z0-9_]*\n[\s\S]{50,}?```"
        blocks = re.findall(code_block_pattern, content)
        if len(blocks) == 1:
            m = re.search(code_block_pattern, content)
            after_block = content[m.end():]
            if not after_block.strip():
                residual = content.replace(m.group(0), "")
                residual = re.sub(r"<thinking>[\s\S]*?</thinking>", "", residual, flags=re.IGNORECASE)
                residual = re.sub(r"<summary>[\s\S]*?</summary>", "", residual, flags=re.IGNORECASE)
                clean_residual = re.sub(r"\s+", "", residual)
                if len(clean_residual) <= 30:
                    yield "[Info] Detected large code block without tool call and no extra natural language. Requesting clarification.\n"
                    next_prompt = (
                        "[System] 检测到你在上一轮回复中主要内容是较大代码块，且本轮未调用任何工具。\n"
                        "如果这些代码需要执行、写入文件或进一步分析，请重新组织回复并显式调用相应工具"
                        "（例如：code_run、file_write、file_patch 等）；\n"
                        "如果只是向用户展示或讲解代码片段，请在回复中补充自然语言说明，"
                        "并明确是否还需要额外的实际操作。"
                    )
                    return StepOutcome({}, next_prompt=next_prompt)
        #yield "[Info] Final response to user.\n"
        return StepOutcome(response, next_prompt=None)
    
    def do_start_long_term_update(self, args, response):
        '''Agent觉得当前任务完成后有重要信息需要记忆时调用此工具。'''
        prompt = get_global_memory() + '''【记忆提纯】任务完成或到达重要检查点后，按L0提取最近一次任务中【事实验证成功且长期有效】的环境事实、用户偏好、重要步骤；已在整理则不重复启动。
先读后patch，将已验证、长期有用且难以重建的新知识融入旧条目，合并重复、压缩冗述，不堆叠流水账。以更少文字保留更高复用价值；无提纯价值则跳过，索引按需同步，非必要不可增加触发词。
禁止：临时状态、推理过程、未验证信息、通用常识、易重建细节；不得将模型推测或建议记作用户要求。
记忆整理仅是内部收尾；完成或跳过后，仍须向用户报告原任务结果。'''
        yield "[Info] Start distilling good memory for long-term storage.\n"
        path = os.path.join(script_dir, 'memory', 'memory_management_sop.md')
        if os.path.exists(path): result = 'This is L0:\n' + file_read(path, show_linenos=False)
        else: result = "Memory Management SOP not found. Do not update memory."
        if (l1 := load_L1()) and len(l1) > 6000: result += 'L1 (insight or index) is too large, follow L0 and cleanup sop to fix it!'
        if self.current_turn < 10: result, prompt = 'start_long_term_update is only used after completing a long turn task!', '\n'
        return StepOutcome(result, next_prompt=prompt)

    def _fold_earlier(self, lines):
        FALLBACK = '直接回答了用户问题'
        parts, cnt, last = [], 0, ''
        def flush():
            if cnt:
                if FALLBACK in last: parts.append(f'[Agent]（{cnt} turns）')
                else: parts.append(f'{last}（{cnt} turns）')
        for line in lines:
            if line.startswith('[USER]'):
                flush(); parts.append(line); cnt = 0; last = ''
            else: cnt += 1; last = line
        flush()
        return "\n".join(parts[-70:])

    def enable_task_context(self, enabled=True):
        """Opt in only for native sessions; safety/system prompts remain untouched."""
        from llmcore import NativeClaudeSession
        backend = self.parent.llmclient.backend
        if not isinstance(backend, NativeClaudeSession):
            raise ValueError('task context requires a native session')
        backend.task_state_provider = self._task_state_snapshot if enabled else None
        self._task_context_enabled = bool(enabled)

    def _task_state_snapshot(self):
        return dict(project=os.path.abspath(getattr(self.parent, 'task_dir', None) or self.cwd),
                    current_turn=self.current_turn, working=dict(self.working),
                    recent_history=list(self.history_info[-30:]),
                    earlier_context=self._fold_earlier(self.history_info[:-30]))

    def do_collect_file(self, args, response):
        """Explicit bounded local file-page chain; no execution or approval bridge."""
        from delivery_page_chain import collect_file
        if not isinstance(args.get('path'), str) or not args['path']:
            return StepOutcome({'status': 'error', 'complete': False,
                                'kind': 'explicit_path_required'}, next_prompt='\n')
        options = {k: args[k] for k in ('page_bytes', 'max_steps', 'max_read_bytes',
                                       'max_output_chars', 'timeout_seconds') if k in args}
        host_limit = self._get_tool_maxlen(15000, args)
        requested = options.get('max_output_chars', host_limit)
        if type(requested) is int:
            options['max_output_chars'] = min(requested, host_limit)
        result = collect_file(self._get_abs_path(args['path']), **options)
        return StepOutcome(result, next_prompt=self._get_anchor_prompt(skip=args.get('_index', 0) > 0))

    def do_load_procedure(self, args, response):
        """Explicit full procedure read; never removes safety or user rules."""
        if not args.get('path'):
            return StepOutcome({'status': 'error', 'complete': False,
                                'recovery': 'Select an explicit procedure path; no automatic selection.'}, next_prompt='')
        return (yield from self.do_file_read({'path': args['path'], 'version_mode': 'full'}, response))

    def _get_anchor_prompt(self, skip=False):
        if skip or getattr(self, '_task_context_enabled', False): return "\n"
        h = self.history_info; W = 30
        earlier = f'<earlier_context>\n{self._fold_earlier(h[:-W])}\n</earlier_context>\n' if len(h) > W and self.current_turn % 4 == 1 else ""
        history = ""
        if self.current_turn % 2 == 1:
            joined_history = "\n".join(h[-W:])
            history = f'<history>\n{joined_history}\n</history>'
        prompt = f"\n### [WORKING MEMORY]\n{earlier}{history}"
        prompt += f"\nCurrent turn: {self.current_turn}\n"
        if self.working.get('key_info'): prompt += f"\n<key_info>{self.working.get('key_info')}</key_info>"
        if getattr(self.parent, 'verbose', False): self.print(prompt)
        return prompt
    
    def turn_end_callback(self, response, tool_calls, tool_results, turn, next_prompt, exit_reason):
        _c = re.sub(r'```.*?```|<thinking>.*?</thinking>', '', response.content, flags=re.DOTALL)
        rsumm = re.search(r"<summary>(.*?)</summary>", _c, re.DOTALL)
        raw = (rsumm.group(1) if rsumm else _c).strip()
        if raw:
            summary = smart_format(raw.replace('\n', ''), max_str_len=80)
            self.history_info.append('[Agent] ' + summary)
        if not rsumm and tool_calls and tool_calls[0]['tool_name'] != 'no_tool':
            next_prompt += "\n\n\n[TIPS] 必须在回复文本中包含<summary>！\n\n"

        if turn % 175 == 0:
            next_prompt += f"\n\n[DANGER] Turn {turn}. Must call ask_user to summarize progress and get direction. No more blind retries."
        elif turn % 17 == 0:
            next_prompt += f"\n\n[DANGER] Turn {turn}. Call update_working_checkpoint to save key context. Stop ineffective retries; if no progress, switch strategy: 1) Probe physical boundaries 2) **Re-read relevant SOPs**"
        elif turn % 41 == 0:
            next_prompt += f"\n\n[DANGER] Turn {turn}. Write checkpoints/key findings/tried approaches to a **file** for future reference (not only working_checkpoint!). Avoid losing critical info."
        elif turn % 15 == 0: next_prompt += f'<global_memory>{get_global_memory()}</global_memory>'

        injkeyinfo = self.parent.extrakeyinfo or consume_file(self.parent.task_dir, '_keyinfo')
        injprompt = self.parent.intervene or consume_file(self.parent.task_dir, '_intervene')
        if injkeyinfo: self.working['key_info'] = self.working.get('key_info', '') + f"\n[MASTER] {injkeyinfo}"
        if injprompt: next_prompt += f"\n\n[MASTER] {injprompt}\n"
        self.parent.intervene = self.parent.extrakeyinfo = None
        for hook in list(getattr(self.parent, '_turn_end_hooks', {}).values()): hook(locals())  # current readonly
        return next_prompt

def load_L1():
    try:
        with open(os.path.join(script_dir, 'memory/global_mem_insight.txt'), 'r', encoding='utf-8', errors='replace') as f: content = f.read()
        return content
    except FileNotFoundError: return ''

def get_global_memory():
    prompt = "\n"
    try:
        suffix = '_en' if os.environ.get('GA_LANG', '') == 'en' else ''
        insight = load_L1()
        with open(os.path.join(script_dir, f'assets/insight_fixed_structure{suffix}.txt'), 'r', encoding='utf-8') as f: structure = f.read()
        prompt += f'cwd = {os.path.join(script_dir, "temp")} (./)\n'
        prompt += f"\n[Memory] (../memory)\n"
        prompt += structure + '\n../memory/global_mem_insight.txt:\n'
        prompt += insight + "\n"
    except FileNotFoundError: pass
    return prompt
