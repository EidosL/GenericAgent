"""Offline contract tests for web_execute_js after the Reflex merge.

Strictly offline: schemas are parsed with stdlib json only, and the
do_web_execute_js method is extracted verbatim against stub collaborators.
"""
import json
import os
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


def test_web_execute_js_param_contract_after_reflex_removal():
    for lang, path in SCHEMAS.items():
        fn = _tool_entry(path)
        props = fn["parameters"]["properties"]
        expected = {
            "script": "string",
            "new_tab_url": "string",
            "switch_tab_id": "string",
            "close_tab_id": "string",
            "save_to_file": "string",
            "no_monitor": "boolean",
        }
        for name, typ in expected.items():
            assert name in props, (lang, "missing param", name)
            assert props[name].get("type") == typ, (lang, name, props[name].get("type"))
        assert "reflex_steps" not in props, lang
        assert "nav_policy" not in props, lang


def test_schema_descriptions_steered_to_script_and_helpers():
    en = _tool_entry(SCHEMAS["en"])["description"]
    for phrase in [
        "__ga.click", "__ga.type", "__ga.press", "__ga.read", "__ga.wait",
        "__ga.verify", "__ga.shot", "__ga.cdp",
        "// @ga-after-nav", "same-origin", "cross-origin",
        "switch_tab_id", "web_scan tabs_only=true", "close_tab_id", "fail-closed",
    ]:
        assert phrase in en, ("en description missing", phrase)
    assert "reflex_steps" not in en and "nav_policy" not in en, en

    cn = _tool_entry(SCHEMAS["cn"])["description"]
    for phrase in [
        "__ga.click", "__ga.type", "__ga.press", "__ga.read", "__ga.wait",
        "__ga.verify", "__ga.shot", "__ga.cdp",
        "// @ga-after-nav", "同源", "跨源",
        "switch_tab_id", "web_scan tabs_only=true", "fail-closed",
    ]:
        assert phrase in cn, ("cn description missing", phrase)
    assert "reflex_steps" not in cn and "nav_policy" not in cn, cn


def test_param_descriptions_point_to_helper_and_nav_marker():
    for lang, path in SCHEMAS.items():
        props = _tool_entry(path)["parameters"]["properties"]
        script = props["script"]["description"]
        assert "__ga" in script and "@ga-after-nav" in script, (lang, script)
        sw = props["switch_tab_id"]["description"]
        assert "web_scan tabs_only=true" in sw, (lang, sw)
        close = props["close_tab_id"]["description"]
        assert "fail-closed" in close and "new_tab_url" in close, (lang, close)
        if lang == "en":
            assert "online ids" in sw and "mutually exclusive" in close
        else:
            assert "在线" in sw and "互斥" in close


def test_other_tool_entries_not_removed():
    for lang, path in SCHEMAS.items():
        tools = json.loads(path.read_text(encoding="utf-8"))
        names = [t["function"]["name"] for t in tools if t.get("type") == "function"]
        assert len(names) == 14, (lang, names)
        assert "web_scan" in names and "web_execute_js" in names, (lang, names)
        assert "web_search" in names and "web_fetch" in names, (lang, names)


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


def test_legacy_reflex_params_rejected_before_dispatch():
    fn, fake_self, calls = _load_do_web_execute_js()
    for args, removed_key in [
        ({"reflex_steps": [{"action": "observe", "params": {}}]}, "reflex_steps"),
        ({"nav_policy": "continue", "script": "1+1"}, "nav_policy"),
    ]:
        out = list(fn(fake_self, args, None))
        text = "\n".join(str(x) for x in out)
        assert "已移除" in text and "removed_param" in text, text
        assert removed_key in text and "@ga-after-nav" in text, text
        assert calls["web_execute_js"] == [], calls


def test_new_tab_url_ignores_script_and_dispatches_only_new_tab():
    fn, fake_self, calls = _load_do_web_execute_js()
    list(fn(fake_self, {"new_tab_url": " https://example.com/ ", "script": "1+1"}, None))
    assert calls["web_execute_js"] == [(None, {"new_tab_url": "https://example.com/"})], calls


def test_script_routed_with_explicit_tab_and_monitor_flag():
    fn, fake_self, calls = _load_do_web_execute_js()
    list(fn(fake_self, {"script": "1+1", "switch_tab_id": "101", "no_monitor": True}, None))
    assert calls["web_execute_js"] == [("1+1", {"switch_tab_id": "101", "no_monitor": True})], calls


def test_close_tab_id_mutex_with_script_and_new_tab_url():
    fn, fake_self, calls = _load_do_web_execute_js()
    for args in (
        {"close_tab_id": "4242", "script": "1+1"},
        {"close_tab_id": "4242", "new_tab_url": "https://example.com/"},
    ):
        out = list(fn(fake_self, args, None))
        text = "\n".join(str(x) for x in out)
        assert "互斥" in text, text
    assert calls["web_execute_js"] == [], calls


# ------------------------------------------- W2/W3 web_scan semantic ------


import sys
import types

import pytest


def _tool_fn(path, name):
    tools = json.loads(path.read_text(encoding="utf-8"))
    for t in tools:
        if t.get("type") == "function" and t["function"].get("name") == name:
            return t["function"]
    raise AssertionError(name)


def test_web_scan_schema_semantic_params_both_langs():
    for lang, path in SCHEMAS.items():
        fn = _tool_fn(path, "web_scan")
        props = fn["parameters"]["properties"]
        for name in ("tabs_only", "switch_tab_id", "text_only", "mode", "scope",
                     "include_text", "max_nodes", "max_chars"):
            assert name in props, (lang, name)
        assert props["mode"].get("type") == "string"
        assert props["mode"].get("enum") == ["html", "semantic"], (lang, props["mode"])
        assert props["scope"].get("type") == "string"
        assert props["include_text"].get("type") == "boolean"
        assert props["max_nodes"].get("type") == "integer" and props["max_nodes"].get("default") == 400
        assert props["max_chars"].get("type") == "integer" and props["max_chars"].get("default") == 20000
        desc = fn["description"]
        assert "mode='semantic'" in desc and "[ref=eN]" in desc and "@eN" in desc, (lang, desc)
        assert "mode" in props["tabs_only"]["description"], (lang, props["tabs_only"]["description"])


def test_web_execute_js_schema_mentions_semantic_refs():
    for lang, path in SCHEMAS.items():
        fn = _tool_fn(path, "web_execute_js")
        desc = fn["description"]
        assert "__ga.snapshot" in desc and "web_scan(mode='semantic')" in desc and "@eN" in desc, (lang, desc)
        assert "ref_unknown" in desc and "ref_detached" in desc, (lang, desc)
        assert "@eN" in fn["parameters"]["properties"]["script"]["description"], lang


class _FakeDriver:
    def __init__(self):
        self.default_session_id = "sess-1"

    def get_all_sessions(self):
        return [
            {"id": "sess-1", "url": "https://example.com/" + "a" * 80, "connected_at": 1.0, "type": "page"},
            {"id": "sess-2", "url": "https://b.example/", "connected_at": 2.0, "type": "page"},
        ]


@pytest.fixture()
def fake_web(monkeypatch):
    import ga
    calls = {"get_html": [], "semantic": [], "reload": 0, "smart": []}
    mod = types.ModuleType("simphtml")

    def _get_html(driver, cutlist=True, maxchars=None, text_only=False):
        calls["get_html"].append({"driver": driver, "cutlist": cutlist,
                                  "maxchars": maxchars, "text_only": text_only})
        return "<main>hi</main>"

    def _semantic(driver, opts):
        calls["semantic"].append({"driver": driver, "opts": dict(opts)})
        return {"ok": True, "version": 1, "snapshot": "- e1 button \"Go\"",
                "refs": 1, "nodes": 1, "chars": 19, "tab_id": "sess-1",
                "truncated": False, "totalNodes": 1, "omittedNodes": 0,
                "url": "https://example.com/", "title": "Example"}

    mod.get_html = _get_html
    mod.semantic_snapshot = _semantic
    monkeypatch.setitem(sys.modules, "simphtml", mod)

    def _reload(m):
        calls["reload"] += 1
        return m

    monkeypatch.setattr(ga.importlib, "reload", _reload)
    monkeypatch.setattr(ga, "smart_format",
                        lambda s, **kw: (calls["smart"].append(kw), s.upper())[1])
    monkeypatch.setattr(ga, "driver", _FakeDriver())
    return ga, calls


def test_web_scan_html_default_path_unchanged(fake_web):
    ga, calls = fake_web
    r = ga.web_scan()
    assert calls["get_html"] == [{"driver": ga.driver, "cutlist": True,
                                  "maxchars": 35000, "text_only": False}]
    assert calls["reload"] == 1 and calls["semantic"] == []
    assert r["status"] == "success" and r["content"] == "<main>hi</main>"
    assert [t["id"] for t in r["metadata"]["tabs"]] == ["sess-1", "sess-2"]
    assert r["metadata"]["active_tab"] == "sess-1"
    assert "connected_at" not in r["metadata"]["tabs"][0]
    assert r["metadata"]["tabs"][0]["url"].endswith("...")
    r2 = ga.web_scan(mode="html", maxlen=5000)
    assert calls["get_html"][-1]["maxchars"] == 5000 and r2["content"] == "<main>hi</main>"
    assert "mode" not in r2


def test_web_scan_html_text_only_still_applies_smart_format(fake_web):
    ga, calls = fake_web
    r = ga.web_scan(text_only=True, maxlen=9000)
    assert calls["get_html"][-1]["text_only"] is True
    assert calls["smart"] == [{"max_str_len": 3000, "omit_str": "\n\n[omitted long content]\n\n"}]
    assert r["content"] == "<MAIN>HI</MAIN>"


def test_web_scan_tabs_only_ignores_mode_and_semantic_params(fake_web):
    ga, calls = fake_web
    r = ga.web_scan(tabs_only=True, mode="bogus", scope="viewport", max_nodes="oops", text_only=True)
    assert r["status"] == "success" and "content" not in r
    assert calls["get_html"] == [] and calls["semantic"] == []
    r2 = ga.web_scan(tabs_only=True, mode="semantic")
    assert r2["status"] == "success" and calls["semantic"] == []


@pytest.mark.parametrize("kwargs,needle", [
    ({"mode": "bogus"}, "mode"),
    ({"scope": "viewport"}, "scope"),
    ({"include_text": False}, "include_text"),
    ({"max_nodes": 10}, "max_nodes"),
    ({"max_chars": 1000}, "max_chars"),
    ({"mode": "html", "scope": "page"}, "scope"),
    ({"mode": "semantic", "text_only": True}, "text_only"),
    ({"mode": "semantic", "max_nodes": 0.5}, "max_nodes"),
    ({"mode": "semantic", "max_chars": "abc"}, "max_chars"),
    ({"mode": "semantic", "max_nodes": True}, "max_nodes"),
])
def test_web_scan_bad_params_fail_before_observation(fake_web, kwargs, needle):
    ga, calls = fake_web
    r = ga.web_scan(**kwargs)
    assert r["status"] == "error" and r["mode"] == "bad_param", r
    assert needle in r["error"], r
    assert calls["get_html"] == [] and calls["semantic"] == [] and calls["reload"] == 0


def test_web_scan_semantic_defaults_and_fields(fake_web):
    ga, calls = fake_web
    r = ga.web_scan(mode="semantic")
    assert calls["semantic"] == [{"driver": ga.driver, "opts": {
        "scope": "page", "includeText": True, "maxNodes": 400, "maxChars": 20000}}]
    assert calls["get_html"] == [] and calls["reload"] == 0
    assert r["status"] == "success" and r["mode"] == "semantic"
    for k in ("url", "title", "version", "scope", "includeText", "maxNodes", "maxChars",
              "refs", "nodes", "chars", "truncated", "totalNodes", "omittedNodes", "snapshot"):
        assert k in r, k
    assert r["scope"] == "page" and r["includeText"] is True
    assert r["snapshot"].startswith("- e1") and r["refs"] == 1 and r["tab_id"] == "sess-1"
    assert r["metadata"]["tabs_count"] == 2


def test_web_scan_semantic_opts_clamped_to_ranges_and_host_maxlen(fake_web):
    ga, calls = fake_web
    ga.web_scan(mode="semantic", scope=" viewport ", include_text="false",
                max_nodes=0, max_chars=999999, maxlen=35000)
    o = calls["semantic"][-1]["opts"]
    assert o == {"scope": "viewport", "includeText": False, "maxNodes": 1, "maxChars": 35000}, o
    ga.web_scan(mode="semantic", max_nodes=5000, max_chars=1, maxlen=8000)
    o = calls["semantic"][-1]["opts"]
    assert o["maxNodes"] == 1000 and o["maxChars"] == 200, o
    ga.web_scan(mode="semantic", scope="@e3", include_text=False, max_nodes="120",
                max_chars=5000, maxlen=100000)
    o = calls["semantic"][-1]["opts"]
    assert o == {"scope": "@e3", "includeText": False, "maxNodes": 120, "maxChars": 5000}, o


def test_web_scan_semantic_helper_error_and_hint_are_surfaced(fake_web):
    ga, calls = fake_web
    mod = sys.modules["simphtml"]
    mod.semantic_snapshot = lambda driver, opts: {"ok": False, "status": "failed", "mode": "semantic", "error": "boom", "code": "not_document", "tab_id": "sess-9"}
    r = ga.web_scan(mode="semantic")
    assert r["status"] == "error" and r["mode"] == "semantic"
    assert r["error"] == "boom" and r["code"] == "not_document" and r["tab_id"] == "sess-9"
    mod.semantic_snapshot = lambda driver, opts: {
        "ok": True, "version": 2, "snapshot": "- e1 link \"Go\"", "refs": 1, "nodes": 1, "chars": 14,
        "truncated": True, "totalNodes": 5000, "omittedNodes": 4999, "hint": "raise max_nodes"}
    r = ga.web_scan(mode="semantic")
    assert r["status"] == "success" and r["truncated"] is True
    assert r["totalNodes"] == 5000 and r["omittedNodes"] == 4999
    assert r["hint"] == "raise max_nodes"


def _scan_handler(ga):
    handler = object.__new__(ga.GenericAgentHandler)
    handler._get_tool_maxlen = lambda base, args, growth_rate=0.0: base
    return handler


def _run_gen(gen):
    info = []
    try:
        while True:
            info.append(next(gen))
    except StopIteration as stop:
        return "\n".join(info), stop.value


def test_do_web_scan_semantic_renders_snapshot_in_semantic_fence(fake_web):
    ga, calls = fake_web
    handler = _scan_handler(ga)
    info, out = _run_gen(handler.do_web_scan({"mode": "semantic"}, None))
    data = out.data
    assert "```semantic\n" in data and "- e1 button \"Go\"" in data, data
    head = data.split("```semantic")[0]
    assert "snapshot" not in head and '"mode": "semantic"' in head, head
    assert out.next_prompt == "\n"


def test_do_web_scan_html_fence_and_semantic_args_forwarded(fake_web):
    ga, calls = fake_web
    handler = _scan_handler(ga)
    info, out = _run_gen(handler.do_web_scan({"text_only": True}, None))
    assert "```html\n<MAIN>HI</MAIN>\n```" in out.data, out.data
    info, out = _run_gen(handler.do_web_scan({
        "mode": "semantic", "scope": "viewport", "include_text": False,
        "max_nodes": 50, "max_chars": 4000}, None))
    assert calls["semantic"][-1]["opts"] == {
        "scope": "viewport", "includeText": False, "maxNodes": 50, "maxChars": 4000}
    assert "```semantic" in out.data
    info, out = _run_gen(handler.do_web_scan({"mode": "bogus"}, None))
    assert isinstance(out.data, dict) and out.data.get("mode") == "bad_param", out.data
    assert "```" not in str(out.data) and out.is_error is True
