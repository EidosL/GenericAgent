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

_WEB_SCAN_SEMANTIC_DEFAULTS = {"scope": "page", "include_text": True, "max_nodes": 400, "max_chars": 20000}


def _web_scan_bool_arg(v, default):
    if v is None: return default
    if isinstance(v, str): return v.strip().lower() in ("1", "true", "yes", "y", "on")
    return bool(v)


def _web_scan_int_arg(name, raw, default, lo, hi):
    if raw is None: return default, None
    if isinstance(raw, bool):
        return None, f"{name} must be an integer, got bool {raw!r}"
    try:
        if isinstance(raw, float) and not raw.is_integer(): raise ValueError(raw)
        val = int(raw)
    except (TypeError, ValueError):
        return None, f"{name} must be an integer, got {raw!r}"
    return max(lo, min(hi, val)), None


def _web_scan_semantic_opts(scope=None, include_text=None, max_nodes=None, max_chars=None, maxlen=35000):
    """web_scan(mode='semantic') 的 snake_case 参数 -> (helper opts, error)。
    opts 用 __ga.snapshot 的 camelCase 键；数值先夹紧到范围，再与宿主 maxlen 取 min，
    避免宿主层先截断语义文本。"""
    nodes, err = _web_scan_int_arg("max_nodes", max_nodes, _WEB_SCAN_SEMANTIC_DEFAULTS["max_nodes"], 1, 1000)
    if err: return None, err
    chars, err = _web_scan_int_arg("max_chars", max_chars, _WEB_SCAN_SEMANTIC_DEFAULTS["max_chars"], 200, 50000)
    if err: return None, err
    try:
        host_cap = int(maxlen)
    except (TypeError, ValueError):
        host_cap = 0
    if host_cap > 0 and chars > host_cap: chars = host_cap
    scope_norm = str(scope).strip() if scope is not None and str(scope).strip() else _WEB_SCAN_SEMANTIC_DEFAULTS["scope"]
    inc_text = _web_scan_bool_arg(include_text, _WEB_SCAN_SEMANTIC_DEFAULTS["include_text"])
    return {"scope": scope_norm, "includeText": inc_text, "maxNodes": nodes, "maxChars": chars}, None


def _web_scan_semantic_result(sem, opts):
    """归一化 simphtml.semantic_snapshot 的返回为 web_scan(mode='semantic') 结果 dict。"""
    if not isinstance(sem, dict):
        return {"status": "error", "mode": "semantic",
                "error": f"semantic_snapshot returned {type(sem).__name__}, expected dict"}
    if sem.get("status") == "error" or sem.get("ok") is False or sem.get("error"):
        out = {"status": "error", "mode": "semantic"}
        for k in ("error", "msg", "detail", "kind", "code", "version", "tab_id"):
            if sem.get(k) is not None: out[k] = sem[k]
        if "error" not in out and "msg" not in out: out["error"] = str(sem)[:500]
        return out
    out = {"status": "success", "mode": "semantic"}
    for k in ("url", "title", "version", "scope", "includeText", "maxNodes", "maxChars"):
        if sem.get(k) is not None: out[k] = sem[k]
    out.setdefault("scope", opts.get("scope"))
    out.setdefault("includeText", opts.get("includeText"))
    out.setdefault("maxNodes", opts.get("maxNodes"))
    out.setdefault("maxChars", opts.get("maxChars"))
    for k in ("snapshot", "refs", "nodes", "chars", "truncated", "totalNodes", "omittedNodes", "tab_id"):
        if k in sem: out[k] = sem[k]
    if sem.get("hint"): out["hint"] = sem["hint"]
    return out


def web_scan(tabs_only=False, switch_tab_id=None, text_only=False, maxlen=35000,
             mode=None, scope=None, include_text=None, max_nodes=None, max_chars=None):
    """获取当前页面的简化HTML内容和标签页列表。注意：简化过程会过滤边栏、浮动元素等非主体内容。
    tabs_only: 仅返回标签页列表，不获取HTML内容（节省token）；此时忽略 mode 与 semantic 参数。
    switch_tab_id: 可选参数，如果提供，则在扫描前切换到该标签页。
    mode: "html"（默认，旧行为逐字节不变）或 "semantic"（语义快照，带 [ref=eN]，后续 web_execute_js 可直接 @eN）。
    scope/include_text/max_nodes/max_chars: 仅 semantic 模式有效；与 mode="html" 同传会返回参数错误。
    应当多用execute_js，少全量观察html"""
    global driver
    mode_norm = "html" if mode is None else str(mode).strip().lower()
    sem_opts = None
    if not tabs_only:
        if mode_norm not in ("html", "semantic"):
            return {"status": "error", "mode": "bad_param",
                    "error": f"非法 mode {mode!r}：只支持 'html'（默认）或 'semantic'",
                    "got": str(mode)[:80]}
        sem_only = [name for name, val in (("scope", scope), ("include_text", include_text),
                                           ("max_nodes", max_nodes), ("max_chars", max_chars)) if val is not None]
        if mode_norm == "html":
            if sem_only:
                return {"status": "error", "mode": "bad_param",
                        "error": f"{'/'.join(sem_only)} 仅在 mode='semantic' 时有效；mode='html' 保持原 HTML 输出不动",
                        "params": sem_only}
        else:
            if text_only:
                return {"status": "error", "mode": "bad_param",
                        "error": "mode='semantic' 时不能传 text_only=true；文本由 include_text/scope 控制"}
            sem_opts, err = _web_scan_semantic_opts(scope=scope, include_text=include_text,
                                                    max_nodes=max_nodes, max_chars=max_chars, maxlen=maxlen)
            if err:
                return {"status": "error", "mode": "bad_param", "error": err}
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
            if mode_norm == "semantic":
                sem = simphtml.semantic_snapshot(driver, sem_opts)
                result.update(_web_scan_semantic_result(sem, sem_opts))
                return result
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
        return {"status": "error", "msg": "new_tab_url 必须是带主机名的完整 http/https URL；本地文件请先起本地 HTTP 服务（如 python -m http.server 8000），再用 http://127.0.0.1:8000/... 打开"}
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

def web_execute_js(script=None, switch_tab_id=None, no_monitor=False, new_tab_url=None, close_tab_id=None, reflex_steps=None, nav_policy=None):
    """执行 JS 脚本来控制浏览器，并捕获结果和页面变化。script 内可使用注入的 __ga helper
    (click/type/press/read/wait/verify/shot/sleep/cdp)；多阶段脚本用独占行 // @ga-after-nav 分段，
    同源导航后在新文档续跑，跨源导航报错。new_tab_url 仅通过扩展桥新建后台标签；close_tab_id 仅关闭
    本进程经 new_tab_url 创建的后台标签（登记 fail-closed），与 script/new_tab_url 互斥。
    旧参数 reflex_steps/nav_policy 已移除，传入会返回明确错误。"""
    if reflex_steps is not None or nav_policy is not None:
        return {"status": "error", "mode": "removed_param",
                "error": "reflex_steps/nav_policy 已移除；请改用 script + __ga helper（click/type/press/read/wait/verify/shot/sleep/cdp），多阶段用独占行 // @ga-after-nav 分段",
                "removed": ["reflex_steps", "nav_policy"]}
    global driver
    try:
        if driver is None: first_init_driver()
        if close_tab_id is not None and str(close_tab_id).strip():
            # Patch P: 关闭模式——与 script/new_tab_url 互斥；只走登记关闭，fail-closed
            if new_tab_url or (script is not None and str(script).strip()):
                return {"status": "error", "mode": "close_tab",
                        "error": "close_tab_id 与 script/new_tab_url 互斥，不可同时提供"}
            return _close_owned_tab_via_extension_bridge(str(close_tab_id).strip())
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
        tabs_only=true时仅返回标签页列表，不获取HTML（省token）。
        mode="semantic" 返回带 [ref=eN] 的语义快照（后续 web_execute_js 可直接 @eN）。'''
        tabs_only = _arg(args, "tabs_only", False, bool)
        switch_tab_id = args.get("switch_tab_id", None)
        text_only = _arg(args, "text_only", False, bool)
        mode = args.get("mode", None)
        scope = args.get("scope", None)
        include_text = args.get("include_text", None)
        max_nodes = args.get("max_nodes", None)
        max_chars = args.get("max_chars", None)
        maxlen = self._get_tool_maxlen(35000, args, growth_rate=0.5)
        result = web_scan(tabs_only=tabs_only, switch_tab_id=switch_tab_id, text_only=text_only, maxlen=maxlen,
                          mode=mode, scope=scope, include_text=include_text, max_nodes=max_nodes, max_chars=max_chars)
        content = result.pop("content", None)
        snapshot = None
        if result.get("mode") == "semantic" and result.get("status") == "success":
            snapshot = result.pop("snapshot", "")
        yield f'[Info] {str(result)}\n'
        if content:
            result = json.dumps(result, ensure_ascii=False, default=json_default) + f"\n```html\n{content}\n```"
        elif snapshot is not None:
            result = json.dumps(result, ensure_ascii=False, default=json_default) + f"\n```semantic\n{snapshot}\n```"
        next_prompt = "\n"
        return StepOutcome(result, next_prompt=next_prompt)
    def do_web_execute_js(self, args, response):
        '''在浏览器中执行 JS（浏览/交互优先工具）。script 中自动注入 __ga helper：
        __ga.click(sel,{trusted}) 受信CDP点击（唯一匹配、可见、命中测试）；__ga.type(sel,text) 受信输入；
        __ga.press(key) 白名单按键；__ga.read(sel) 读文本；__ga.wait(cond,timeoutMs)；__ga.verify(cond)；
        __ga.shot() 截图（dataURL 由宿主落盘为路径）；__ga.sleep(ms)；__ga.cdp(calls) 受限CDP。
        多阶段脚本用独占行 // @ga-after-nav 分段：每段在宿主侧检测导航并等待新文档 ready，同源导航继续、
        跨源导航报错。switch_tab_id 可选指定目标标签；new_tab_url 新建后台标签（忽略 script）；
        close_tab_id 仅关闭本进程经 new_tab_url 创建的后台标签（fail-closed，与 script/new_tab_url 互斥）。
        旧参数 reflex_steps/nav_policy 已移除，传入会返回明确错误。支持将结果保存到文件供后续读取分析。'''
        new_tab_url = (args.get("new_tab_url") or "").strip()
        legacy_reflex = args.get("reflex_steps", None)
        legacy_nav = args.get("nav_policy", None)
        close_tab_id = args.get("close_tab_id", None)
        close_tab_id = str(close_tab_id).strip() if close_tab_id is not None else ""
        if legacy_reflex is not None or legacy_nav is not None:
            result = {"status": "error", "mode": "removed_param",
                      "error": "reflex_steps/nav_policy 已移除；请改用 script + __ga helper（click/type/press/read/wait/verify/shot/sleep/cdp），多阶段用独占行 // @ga-after-nav 分段",
                      "removed": [k for k in ("reflex_steps", "nav_policy") if args.get(k) is not None]}
        elif close_tab_id:
            # Patch P: 关闭模式——互斥校验在前；只走登记关闭（fail-closed），不提取 script
            script_arg = args.get("script", "")
            has_script = (script_arg.strip() if isinstance(script_arg, str) else bool(script_arg))
            if new_tab_url or has_script:
                result = {"status": "error", "mode": "close_tab",
                          "error": "close_tab_id 与 script/new_tab_url 互斥，不可同时提供"}
            else:
                result = web_execute_js(None, close_tab_id=close_tab_id)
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

    def do_web_fetch(self, args, response):
        '''读取已知 URL 的正文并返回精简 Markdown（Firecrawl Local + Defuddle）。
        静态/已知 URL 优先于 web_scan；需登录态或交互操作时用 web_execute_js。'''
        url = (args.get("url") or "").strip()
        mode = (args.get("mode") or "auto").strip()
        js = (args.get("js") or "auto").strip()
        timeout = _arg(args, "timeout", 20, int)
        yield f"[web_fetch] {url} (mode={mode}, js={js})\n"
        if not url:
            return StepOutcome("[web_fetch error] url is required", next_prompt="\n")
        try:
            from web_fetch import web_fetch as _wf
            res = _wf(url=url, mode=mode, js=js, timeout=timeout)
            out = res.format_output()
        except Exception as e:
            out = f"[web_fetch error] {type(e).__name__}: {e}"
        maxlen = self._get_tool_maxlen(35000, args, growth_rate=0.5)
        next_prompt = self._get_anchor_prompt(skip=args.get('_index', 0) > 0)
        return StepOutcome(smart_format(out, max_str_len=maxlen), next_prompt=next_prompt)

    def do_web_search(self, args, response):
        '''搜索网页并返回精简结果列表 [{title, url, snippet}]（不抓取正文，需读正文再调 web_fetch）。'''
        query = (args.get("query") or "").strip()
        max_results = args.get("max_results", None)
        if max_results is not None:
            try:
                max_results = int(max_results)
            except (TypeError, ValueError):
                return StepOutcome("[web_search error] max_results must be an integer", next_prompt="\n")
        domain = args.get("domain", None)
        yield f"[web_search] query={query!r}\n"
        if not query:
            return StepOutcome("[web_search error] query is required", next_prompt="\n")
        try:
            from web_fetch import web_search as _ws
            results = _ws(query=query, max_results=max_results, domain=domain)
            out = json.dumps(results, ensure_ascii=False, indent=2)
        except Exception as e:
            out = f"[web_search error] {type(e).__name__}: {e}"
        maxlen = self._get_tool_maxlen(16000, args)
        next_prompt = self._get_anchor_prompt(skip=args.get('_index', 0) > 0)
        return StepOutcome(smart_format(out, max_str_len=maxlen), next_prompt=next_prompt)
    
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
        if "key_info" in args:
            try:  # [LOCAL PATCH steering-card] hard cap + yellow-light on key_info
                import steering_card as _sc
                _KI_MAX, _KI_YELLOW = _sc.KEY_INFO_HARD_LIMIT, _sc.KEY_INFO_YELLOW_LIGHT
            except Exception:
                _sc = None; _KI_MAX, _KI_YELLOW = 2048, 1536
            if len(key_info) > _KI_MAX:
                yield f"[Error] key_info rejected: {len(key_info)} chars > {_KI_MAX} limit; previous checkpoint kept. Condense and retry.\n"
                return StepOutcome({"status": "error", "result": f"key_info too long: {len(key_info)} > {_KI_MAX}; previous checkpoint kept"},
                                   next_prompt=self._get_anchor_prompt(skip=args.get('_index', 0) > 0))
            self.working['key_info'] = key_info
            if len(key_info) >= _KI_YELLOW:
                yield f"[Warn] key_info is {len(key_info)}/{_KI_MAX} chars (yellow-light >= {_KI_YELLOW}): merge or drop stale entries before adding more.\n"
            if _sc is not None:
                try: _sc.set_key_info(self.parent.llmclient.backend, key_info)
                except Exception: pass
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
        _w = dict(self.working)
        try:  # [LOCAL PATCH steering-card] key_info rides the Ephemeral tail; keep it out of the snapshot to avoid double delivery
            import steering_card as _sc
            if _sc.enabled(): _w.pop('key_info', None)
        except Exception: pass
        return dict(project=os.path.abspath(getattr(self.parent, 'task_dir', None) or self.cwd),
                    current_turn=self.current_turn, working=_w,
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

    def do_context_search(self, args, response):
        """[LOCAL PATCH S context-pipeline] 检索已存入上下文库(FTS5)的大体积工具结果。"""
        import context_pipeline
        queries = args.get('queries') or args.get('query') or []
        if isinstance(queries, str): queries = [queries]
        source = args.get('source'); limit = args.get('limit')
        session = context_pipeline.session_of(getattr(self, 'parent', None))
        try:
            out = context_pipeline.search(queries, source=source, limit=limit, session=session)
        except Exception as e:
            out = f'[context_search] 检索失败: {type(e).__name__}: {e}'
        yield f"[context_search] queries={queries} source={source or '(本会话)'}\n"
        return StepOutcome(out, next_prompt='\n')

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
        try:  # [LOCAL PATCH steering-card] key_info rides the Ephemeral tail when enabled; anchor appends it only as fallback
            import steering_card as _sc; _ki_in_tail = _sc.enabled()
        except Exception: _ki_in_tail = False
        if self.working.get('key_info') and not _ki_in_tail: prompt += f"\n<key_info>{self.working.get('key_info')}</key_info>"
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
