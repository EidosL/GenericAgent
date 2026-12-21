"""Offline tests for Patch P: web_execute_js close_tab_id fail-closed owned-tab close.

Strictly offline: no real driver, bridge, browser, or network.
- _probe_tab_absent / _close_owned_tab_via_extension_bridge / web_execute_js wrapper
  are exec'd verbatim from ga.py source against a scenario-driven FakeDriver that
  reproduces the TMWebDriver.execute_js contract:
    * success       -> dict containing 'data' (no 'ok' key)
    * bridge error  -> raise Exception(error text)
    * timeout       -> dict {"result": "No response data..."} (no 'data' key)
- do_web_execute_js close/mutex branch is exec'd against stub collaborators.
- Schemas are parsed with the stdlib json module only.
"""
import json
import os
import sys
import textwrap
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
GA_PY = ROOT / "ga.py"
SCHEMAS = {
    "en": ROOT / "assets" / "tools_schema.json",
    "cn": ROOT / "assets" / "tools_schema_cn.json",
}

_PC = "Page.close"
_RV = "Runtime.evaluate"


def _tool_entry(path):
    tools = json.loads(path.read_text(encoding="utf-8"))
    for t in tools:
        if t.get("type") == "function" and t["function"].get("name") == "web_execute_js":
            return t["function"]
    raise AssertionError("web_execute_js entry not found in %s" % path)


# ------------------------------------------------------------- extraction ---

def _load_close_ns(fake_driver, registry):
    """Exec format_error + probe/close block + web_execute_js wrapper verbatim.

    The three blocks share one namespace so the wrapper sees the close function
    and the module-level `driver` global the close function relies on.
    """
    src = GA_PY.read_text(encoding="utf-8")
    fmt_s = src.index("def format_error(e):")
    fmt_e = src.index("\ndef log_memory_access", fmt_s)
    close_s = src.index("def _is_tab_absent_error(")
    wrap_s = src.index("def web_execute_js(script=None")
    close_e = wrap_s
    wrap_e = src.index("\ndef expand_file_refs", wrap_s)
    ns = {
        "json": json, "os": os, "sys": sys, "traceback": traceback,
        "driver": fake_driver, "_GA_OWNED_TABS": registry,
        "first_init_driver": lambda: ns.__setitem__("driver", fake_driver),
    }
    exec(compile(src[fmt_s:fmt_e], "ga.py:format_error", "exec"), ns)
    exec(compile(src[close_s:close_e], "ga.py:close_block", "exec"), ns)
    exec(compile(src[wrap_s:wrap_e], "ga.py:web_execute_js", "exec"), ns)
    assert "_probe_tab_absent" in ns and "_close_owned_tab_via_extension_bridge" in ns
    assert "web_execute_js" in ns
    return ns


# ------------------------------------------------------------ fake driver ---

def _behave(beh, env):
    """Simulate one TMWebDriver.execute_js outcome per scenario name."""
    tid = env.get("tabId")
    if beh == "ok":
        return {"data": {"result": {"type": "undefined"}}}
    if beh == "alive":
        return {"data": {"result": {"type": "string", "value": "https://live.example/"}}}
    if beh == "absent":
        raise Exception("No tab with id: %s" % tid)
    if beh == "absent_period":
        raise Exception("No tab with id: %s." % tid)
    if beh == "absent_wrong_tid":
        raise Exception("No tab with id: 999999")
    if beh == "absent_native":
        # Chrome 原生 chrome.debugger 文案（live 实证，bridge 18766 remote 模式）
        raise Exception("No tab with given id %s." % tid)
    if beh == "absent_native_wrong_tid":
        raise Exception("No tab with given id 999999.")
    if beh == "other_err":
        raise Exception("Could not establish connection. Another debugger is attached.")
    if beh == "timeout_shape":
        return {"result": "No response data (timeout?). Please try again later."}
    if beh == "nondict":
        return "raw-string-response"
    raise AssertionError("unknown behaviour %r" % beh)


class FakeDriver:
    """Scenario-driven fake; records every execute_js call and enforces the
    allow_fallback=False contract of the close path."""

    def __init__(self, sessions=None, close_beh="ok", probe_beh="absent"):
        self.sessions = sessions if sessions is not None else [
            {"id": "100", "type": "ext_ws", "url": "chrome-extension://fake/"},
        ]
        self.close_beh = close_beh
        self.probe_beh = probe_beh
        self.calls = []  # (method, session_id, allow_fallback, timeout)

    def get_all_sessions(self):
        return self.sessions

    def execute_js(self, code, **kw):
        env = json.loads(code)
        method = env.get("method")
        self.calls.append((method, kw.get("session_id"),
                           kw.get("allow_fallback"), kw.get("timeout")))
        assert kw.get("allow_fallback") is False, "close path must never fall back"
        assert method in (_PC, _RV), method
        beh = self.close_beh if method == _PC else self.probe_beh
        return _behave(beh, env)


def _mk(registry_tabs=("4242",), close_beh="ok", probe_beh="absent", sessions=None):
    d = FakeDriver(sessions=sessions, close_beh=close_beh, probe_beh=probe_beh)
    reg = {t: {"url": "https://created.example/", "created_at": 1} for t in registry_tabs}
    ns = _load_close_ns(d, reg)
    return d, reg, ns


# ------------------------------------------------- probe contract matrix ---

def test_probe_tab_absent_contract_matrix():
    """_probe_tab_absent maps the unified TMWD contract onto absent/alive/uncertain."""
    cases = [
        ("alive", "alive"),              # dict with 'data' -> tab exists
        ("absent", "absent"),            # raise 'No tab with id: <tid>'
        ("absent_period", "absent"),     # trailing period tolerated
        ("absent_wrong_tid", "uncertain"),  # evidence for another tab id
        ("absent_native", "absent"),        # Chrome native 'No tab with given id <tid>.'
        ("absent_native_wrong_tid", "uncertain"),  # native wording, other tab id
        ("other_err", "uncertain"),      # unrelated bridge error
        ("timeout_shape", "uncertain"),  # dict without 'data'
        ("nondict", "uncertain"),        # non-dict response
    ]
    for beh, expected in cases:
        d, reg, ns = _mk(close_beh=beh, probe_beh=beh)
        state, ev = ns["_probe_tab_absent"]("100", "4242")
        assert state == expected, (beh, state, ev)


# --------------------------------------------------- close fail-closed ---

def test_close_unregistered_tab_rejected_without_any_command():
    d, reg, ns = _mk(registry_tabs=())
    res = ns["_close_owned_tab_via_extension_bridge"]("4242")
    assert res["status"] == "error", res
    assert "fail-closed" in res["error"], res
    assert d.calls == [], d.calls


def test_close_non_digit_tid_rejected():
    d, reg, ns = _mk()
    for bad in ["abc", "42.5", "", None, "4 2", "-1"]:
        res = ns["_close_owned_tab_via_extension_bridge"](bad)
        assert res["status"] == "error", (bad, res)
        assert "数字 tab id" in res["error"], (bad, res)
    assert d.calls == [], d.calls


def test_close_without_extws_carrier_refused_and_registry_retained():
    d, reg, ns = _mk(sessions=[{"id": "700", "type": "ws", "url": "https://x/"}])
    res = ns["_close_owned_tab_via_extension_bridge"]("4242")
    assert res["status"] == "error" and "ext_ws" in res["error"], res
    assert res.get("registry_retained") is True
    assert "4242" in reg
    assert d.calls == [], d.calls


def test_close_success_requires_probe_absent_and_pops_registry():
    d, reg, ns = _mk(close_beh="ok", probe_beh="absent")
    res = ns["_close_owned_tab_via_extension_bridge"]("4242")
    assert res["status"] == "success", res
    assert res["closed"] is True and res["verified_gone"] is True, res
    assert "4242" not in reg
    methods = [c[0] for c in d.calls]
    assert methods == [_PC, _RV], methods
    assert all(c[1] == "100" for c in d.calls), "must ride the ext_ws carrier session"


def test_close_success_but_probe_alive_not_reported_closed():
    d, reg, ns = _mk(close_beh="ok", probe_beh="alive")
    res = ns["_close_owned_tab_via_extension_bridge"]("4242")
    assert res["status"] == "error" and res["closed"] is False, res
    assert res["verified_gone"] is False
    assert res.get("registry_retained") is True and "4242" in reg


def test_close_success_probe_uncertain_keeps_registry():
    d, reg, ns = _mk(close_beh="ok", probe_beh="timeout_shape")
    res = ns["_close_owned_tab_via_extension_bridge"]("4242")
    assert res["status"] == "error" and res.get("probe_state") == "uncertain", res
    assert res["verified_gone"] is False and "4242" in reg


def test_close_raises_absent_probe_confirms_already_absent():
    d, reg, ns = _mk(close_beh="absent", probe_beh="absent")
    res = ns["_close_owned_tab_via_extension_bridge"]("4242")
    assert res["status"] == "success", res
    assert res.get("already_absent") is True, res
    assert res["closed"] is False and res["verified_gone"] is True, res
    assert "4242" not in reg


def test_close_raises_absent_error_for_other_tid_is_not_evidence():
    d, reg, ns = _mk(close_beh="absent_wrong_tid", probe_beh="absent")
    res = ns["_close_owned_tab_via_extension_bridge"]("4242")
    assert res["status"] == "error" and "通道异常" in res["error"], res
    assert "4242" in reg
    assert [c[0] for c in d.calls] == [_PC], d.calls  # no fallback probe


def test_close_raises_absent_but_probe_alive_keeps_registry():
    d, reg, ns = _mk(close_beh="absent", probe_beh="alive")
    res = ns["_close_owned_tab_via_extension_bridge"]("4242")
    assert res["status"] == "error" and res["verified_gone"] is False, res
    assert res.get("registry_retained") is True and "4242" in reg


def test_close_other_channel_error_failclosed_no_probe_no_registry_change():
    d, reg, ns = _mk(close_beh="other_err", probe_beh="absent")
    res = ns["_close_owned_tab_via_extension_bridge"]("4242")
    assert res["status"] == "error" and "通道异常" in res["error"], res
    assert res["verified_gone"] is False and "4242" in reg
    assert [c[0] for c in d.calls] == [_PC], d.calls


def test_close_timeout_shape_not_reported_closed():
    d, reg, ns = _mk(close_beh="timeout_shape", probe_beh="absent")
    res = ns["_close_owned_tab_via_extension_bridge"]("4242")
    assert res["status"] == "error", res
    assert res["closed"] is False and "4242" in reg


def test_close_absent_error_tolerates_trailing_period():
    d, reg, ns = _mk(close_beh="absent_period", probe_beh="absent")
    res = ns["_close_owned_tab_via_extension_bridge"]("4242")
    assert res["status"] == "success" and res.get("already_absent") is True, res
    assert "4242" not in reg


def test_close_native_absent_wording_confirmed_by_probe():
    """live 实证文案 'No tab with given id <tid>.'（Chrome 原生 chrome.debugger）
    在 Page.close 通道被接受，探针确认后摘除登记。"""
    d, reg, ns = _mk(close_beh="absent_native", probe_beh="absent")
    res = ns["_close_owned_tab_via_extension_bridge"]("4242")
    assert res["status"] == "success" and res.get("already_absent") is True, res
    assert res.get("verified_gone") is True, res
    assert "4242" not in reg


def test_native_absent_wording_for_other_tid_is_not_evidence():
    d, reg, ns = _mk(close_beh="absent_native_wrong_tid", probe_beh="absent")
    res = ns["_close_owned_tab_via_extension_bridge"]("4242")
    assert res["status"] == "error", res
    assert res.get("closed") is False and "4242" in reg


def test_is_tab_absent_error_helper_matrix():
    d, reg, ns = _mk()
    f = ns["_is_tab_absent_error"]
    assert f("No tab with id: 4242", "4242") is True
    assert f("No tab with id: 4242.", "4242") is True
    assert f("No tab with given id 4242.", "4242") is True   # live 实证原文
    assert f("no tab with given id 4242", "4242") is True    # 大小写/句号宽容
    assert f("No tab with given id 999999.", "4242") is False
    assert f("Could not establish connection.", "4242") is False
    assert f("", "4242") is False and f(None, "4242") is False


# ------------------------------------------------------ wrapper contract ---

def test_wrapper_close_tab_id_routes_to_close():
    d, reg, ns = _mk()
    res = ns["web_execute_js"](close_tab_id="4242")
    assert res["status"] == "success" and res["closed"] is True, res
    assert "4242" not in reg
    assert [c[0] for c in d.calls] == [_PC, _RV], d.calls


def test_wrapper_legacy_reflex_params_removed_clearly():
    d, reg, ns = _mk()
    for kw in ({"reflex_steps": [{"action": "observe"}]}, {"nav_policy": "continue"}):
        res = ns["web_execute_js"](close_tab_id="4242", **kw)
        assert res["status"] == "error" and res["mode"] == "removed_param", res
        assert "已移除" in res["error"] and "script" in res["error"] and "@ga-after-nav" in res["error"], res
        assert list(kw)[0] in res["removed"], res
    assert d.calls == [], d.calls


def test_wrapper_close_tab_id_mutex_with_script_and_new_tab_url():
    d, reg, ns = _mk()
    res = ns["web_execute_js"](close_tab_id="4242", script="1+1")
    assert res["status"] == "error" and "互斥" in res["error"], res
    res = ns["web_execute_js"](close_tab_id="4242", new_tab_url="https://example.com/")
    assert res["status"] == "error" and "互斥" in res["error"], res
    assert d.calls == [], d.calls


def test_wrapper_close_tab_id_unregistered_rejected():
    d, reg, ns = _mk(registry_tabs=())
    res = ns["web_execute_js"](close_tab_id="4242")
    assert res["status"] == "error" and "fail-closed" in res["error"], res
    assert d.calls == [], d.calls


def test_wrapper_blank_close_tab_id_is_not_close_mode():
    d, reg, ns = _mk()
    res = ns["web_execute_js"](close_tab_id="   ", script=None)
    # 空白 close_tab_id 不进入关闭分支；无 script 时报 script missing，绝不发 Page.close
    assert "4242" in reg
    assert [c[0] for c in d.calls] == [], d.calls


# --------------------------------------------------- do_web_execute_js ---

def _load_do_web_execute_js():
    """Extract do_web_execute_js verbatim; stub collaborators (steering-test pattern)."""
    src = GA_PY.read_text(encoding="utf-8")
    start = src.index("    def do_web_execute_js(self, args, response):")
    nxt = src.index("\n    def ", start + 10)
    method_src = textwrap.dedent(src[start:nxt])
    calls = {"web_execute_js": []}

    def _stub_web_execute_js(script=None, **kw):
        calls["web_execute_js"].append((script, kw))
        return {"status": "ok", "js_return": "stub"}

    class _StepOutcome:
        def __init__(self, content, next_prompt=None):
            self.content = content
            self.next_prompt = next_prompt

    class _FakeSelf:
        def print(self, *a, **k):
            pass

        def _get_abs_path(self, p):
            return p

        def _get_anchor_prompt(self, **k):
            return ""

        def _get_tool_maxlen(self, default, *a, **k):
            return default

        def _extract_code_block(self, *a, **k):
            return ""

    ns = {
        "json": json, "os": os,
        "web_execute_js": _stub_web_execute_js,
        "_arg": lambda args, k, d=None, t=None: args.get(k, d),
        "smart_format": lambda s, **k: s,
        "json_default": str,
        "StepOutcome": _StepOutcome,
    }
    exec(compile(method_src, "ga.py:do_web_execute_js", "exec"), ns)
    return ns["do_web_execute_js"], _FakeSelf(), calls


def test_do_legacy_reflex_params_removed_clearly():
    fn, fs, calls = _load_do_web_execute_js()
    out = list(fn(fs, {"close_tab_id": "4242",
                       "reflex_steps": [{"action": "observe", "params": {}}]}, None))
    text = "\n".join(str(x) for x in out)
    assert "已移除" in text and "removed_param" in text and "@ga-after-nav" in text, text
    assert calls["web_execute_js"] == [], calls


def test_do_close_branch_mutex_with_script():
    fn, fs, calls = _load_do_web_execute_js()
    out = list(fn(fs, {"close_tab_id": "4242", "script": "1+1"}, None))
    text = "\n".join(str(x) for x in out)
    assert "互斥" in text, text
    assert calls["web_execute_js"] == [], calls


def test_do_close_branch_mutex_with_new_tab_url():
    fn, fs, calls = _load_do_web_execute_js()
    out = list(fn(fs, {"close_tab_id": "4242",
                       "new_tab_url": "https://example.com/"}, None))
    text = "\n".join(str(x) for x in out)
    assert "互斥" in text, text
    assert calls["web_execute_js"] == [], calls


def test_do_close_branch_routes_stripped_tid_to_wrapper():
    fn, fs, calls = _load_do_web_execute_js()
    out = list(fn(fs, {"close_tab_id": " 4242 "}, None))
    text = "\n".join(str(x) for x in out)
    assert "stub" in text, text
    assert calls["web_execute_js"] == [(None, {"close_tab_id": "4242"})], calls


def test_do_blank_close_tab_id_falls_through_to_script_mode():
    fn, fs, calls = _load_do_web_execute_js()
    out = list(fn(fs, {"close_tab_id": "", "script": "1+1"}, None))
    text = "\n".join(str(x) for x in out)
    assert "stub" in text, text
    assert len(calls["web_execute_js"]) == 1, calls
    script, kw = calls["web_execute_js"][0]
    assert script == "1+1" and "close_tab_id" not in kw, calls


# ------------------------------------------------------------- schemas ---

def test_schemas_declare_close_tab_id():
    for lang, path in SCHEMAS.items():
        f = _tool_entry(path)
        props = f["parameters"]["properties"]
        assert "close_tab_id" in props, (lang, sorted(props))
        prop = props["close_tab_id"]
        assert prop["type"] == "string", (lang, prop)
        assert "fail-closed" in prop["description"], (lang, prop["description"])
        assert "互斥" in prop["description"] or "mutually exclusive" in prop["description"], lang
        assert "close_tab_id" in f["description"], lang
        # 互斥声明必须同时出现在 function description 与 property description
        assert "new_tab_url" in prop["description"], lang