"""Offline steering/contract tests for the web_execute_js Reflex-default layer.

Strictly offline: no real services, models, browsers, or network are touched.
- Schemas are parsed with the stdlib ``json`` module only.
- Reflex contract cases (migrated in minimal form from
  temp/test_reflex_steps_offline.py) exec the reflex block extracted
  verbatim from ga.py source against a minimal in-memory fake driver.
- The reflex_steps/new_tab_url mutex case runs the do_web_execute_js
  method source extracted verbatim from ga.py against stub collaborators
  (no ga import, no side effects).
"""
import json
import os
import re
import textwrap
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
GA_PY = ROOT / "ga.py"
SCHEMAS = {
    "en": ROOT / "assets" / "tools_schema.json",
    "cn": ROOT / "assets" / "tools_schema_cn.json",
}


def _tool_entry(path):
    tools = json.loads(path.read_text(encoding="utf-8"))
    assert isinstance(tools, list), path
    for t in tools:
        if t.get("type") == "function" and t["function"].get("name") == "web_execute_js":
            return t["function"]
    raise AssertionError("web_execute_js entry not found in %s" % path)


# ---------------------------------------------------------------- schema ---

def test_web_execute_js_exists_and_param_contract_kept():
    """The reflex_steps/script/new_tab_url/switch_tab_id contract is intact."""
    for lang, path in SCHEMAS.items():
        fn = _tool_entry(path)
        props = fn["parameters"]["properties"]
        expected = {
            "reflex_steps": "array",
            "script": "string",
            "new_tab_url": "string",
            "switch_tab_id": "string",
        }
        for name, typ in expected.items():
            assert name in props, (lang, "missing param", name)
            assert props[name].get("type") == typ, (lang, name, props[name].get("type"))
        assert props["reflex_steps"].get("items", {}).get("type") == "object", lang


def test_schema_descriptions_steered_to_reflex_steps_default():
    """Descriptions flip the default to reflex_steps; script is an escape hatch."""
    en = _tool_entry(SCHEMAS["en"])["description"]
    for phrase in [
        "DEFAULT for browsing/interaction",
        "reflex_steps",
        "click/type/press/read/observe/verify/wait/turbo/shot",
        "escape hatch",
        "mutually exclusive with script/new_tab_url",
        "EXPLICIT switch_tab_id",
        "online ext_ws tab",
        "errors out explicitly instead of falling back",
        "web_scan tabs_only=true",
    ]:
        assert phrase in en, ("en description missing", phrase)

    cn = _tool_entry(SCHEMAS["cn"])["description"]
    for phrase in [
        "默认使用 reflex_steps",
        "click/type/press/read/observe/verify/wait/turbo/shot",
        "逃生通道",
        "互斥",
        "显式",
        "switch_tab_id",
        "在线 ext_ws 标签",
        "不回退",
        "web_scan tabs_only=true",
    ]:
        assert phrase in cn, ("cn description missing", phrase)


def test_switch_tab_id_param_keeps_explicit_requirement_wording():
    en = _tool_entry(SCHEMAS["en"])["parameters"]["properties"]["switch_tab_id"]["description"]
    assert "Required and explicit when reflex_steps is used" in en
    cn = _tool_entry(SCHEMAS["cn"])["parameters"]["properties"]["switch_tab_id"]["description"]
    assert "使用 reflex_steps 时必须显式提供" in cn


def test_other_tool_entries_not_removed():
    """Sanity: the schema files still expose the full tool set (11 entries)."""
    for lang, path in SCHEMAS.items():
        tools = json.loads(path.read_text(encoding="utf-8"))
        names = [t["function"]["name"] for t in tools if t.get("type") == "function"]
        assert len(names) == 11, (lang, names)
        assert "web_scan" in names and "web_execute_js" in names, (lang, names)


# ------------------------------------------------- offline reflex contract ---

def _load_reflex_ns():
    """Exec the reflex block extracted verbatim from ga.py (no ga import)."""
    src = GA_PY.read_text(encoding="utf-8")
    s = src.index("# ===================== Reflex 步骤模式")
    e = src.index("\ndef web_execute_js(", s)
    ns = {"json": json, "time": __import__("time"), "re": re, "os": os}
    exec(compile(src[s:e], "ga.py:reflex_block", "exec"), ns)
    assert "_reflex_web_execute" in ns and "_rs_rect" in ns
    return ns


class _MinDriver:
    """Minimal in-memory driver: sessions list + call recorder only."""

    def __init__(self, sessions=None):
        self.sessions = sessions if sessions is not None else [
            {"id": "101", "url": "https://a.example/", "type": "ext_ws"},
        ]
        self.calls = []

    def get_all_sessions(self):
        return self.sessions

    def execute_js(self, code, **kw):
        self.calls.append(code)
        return {"data": []}


def test_reflex_whitelist_and_navigate_forbidden_offline():
    ns = _load_reflex_ns()
    d = _MinDriver()
    res = ns["_reflex_web_execute"](d, "101", [{"action": "eval", "params": {}}])
    assert res["status"] == "error" and "not in whitelist" in res["error"], res
    assert d.calls == []

    d = _MinDriver()
    res = ns["_reflex_web_execute"](d, "101", [{"action": "navigate", "params": {"url": "https://x"}}])
    assert res["status"] == "error" and "navigate" in res["error"] and "forbidden" in res["error"], res
    assert d.calls == []


def test_reflex_requires_explicit_online_extws_tab():
    ns = _load_reflex_ns()
    step = {"action": "observe", "params": {}}

    d = _MinDriver()
    res = ns["_reflex_web_execute"](d, None, [step])
    assert res["status"] == "error" and "explicit switch_tab_id" in res["error"], res
    assert d.calls == []

    d = _MinDriver()
    res = ns["_reflex_web_execute"](d, "999", [step])
    assert res["status"] == "error" and "not an online tab" in res["error"], res
    assert d.calls == []

    d = _MinDriver(sessions=[{"id": "303", "url": "https://a.example/", "type": "ws"}])
    res = ns["_reflex_web_execute"](d, "303", [step])
    assert res["status"] == "error" and "not an ext_ws" in res["error"], res
    assert d.calls == []


# ------------------------------------------- mutex via extracted dispatch ---

def _load_do_web_execute_js():
    """Extract the do_web_execute_js method source verbatim; stub collaborators."""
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
        "json": json,
        "os": os,
        "web_execute_js": _stub_web_execute_js,
        "_arg": lambda args, k, d=None, t=None: args.get(k, d),
        "smart_format": lambda s, **k: s,
        "json_default": str,
        "StepOutcome": _StepOutcome,
    }
    exec(compile(method_src, "ga.py:do_web_execute_js", "exec"), ns)
    return ns["do_web_execute_js"], _FakeSelf(), calls


def test_reflex_steps_new_tab_url_mutex_offline():
    """reflex_steps + new_tab_url is rejected before anything executes."""
    fn, fake_self, calls = _load_do_web_execute_js()
    step = {"action": "observe", "params": {}}
    out = list(fn(fake_self, {"reflex_steps": [step],
                              "new_tab_url": "https://example.com/"}, None))
    text = "\n".join(str(x) for x in out)
    assert "互斥" in text, text
    assert calls["web_execute_js"] == [], calls


def test_reflex_steps_routed_without_new_tab_url():
    """reflex_steps alone dispatches to the reflex runner with explicit tab."""
    fn, fake_self, calls = _load_do_web_execute_js()
    step = {"action": "observe", "params": {}}
    list(fn(fake_self, {"reflex_steps": [step], "switch_tab_id": "101"}, None))
    assert len(calls["web_execute_js"]) == 1, calls
    script, kw = calls["web_execute_js"][0]
    assert script is None
    assert kw.get("switch_tab_id") == "101"
    assert kw.get("reflex_steps") == [step]