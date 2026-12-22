"""Static contract tests for the GA browser bridge (P1 slice W6).

Offline only: parses the schema JSON files, the __ga helper block inside
simphtml.py and the extension bridge files; no browser, no network.
"""
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCHEMAS = {
    "en": ROOT / "assets" / "tools_schema.json",
    "cn": ROOT / "assets" / "tools_schema_cn.json",
}
SIMPHTML_PY = ROOT / "simphtml.py"
BRIDGE_DIR = ROOT / "assets" / "tmwd_cdp_bridge"

EXPECTED_CDP_WHITELIST = {
    "Emulation.setFocusEmulationEnabled",
    "Input.dispatchMouseEvent",
    "Input.insertText",
    "Input.dispatchKeyEvent",
    "Page.captureScreenshot",
    "DOM.getDocument",
    "DOM.querySelector",
    "DOM.setFileInputFiles",
}
# 11 pre-P1 + 7 new = 18 exported helper keys
EXPECTED_HELPER_KEYS = {
    "cdp", "cdpCall", "click", "type", "press", "read", "verify", "wait",
    "sleep", "shot", "snapshot", "hover", "scrollIntoView", "check",
    "uncheck", "selectOption", "setFiles", "dialogs",
}
NEW_HELPER_METHODS = [
    "hover", "scrollIntoView", "check", "uncheck", "selectOption", "setFiles", "dialogs",
]


def _helpers_js():
    src = SIMPHTML_PY.read_text(encoding="utf-8")
    marker = '_GA_HELPERS_JS = r"""'
    start = src.index(marker) + len(marker)
    end = src.index('"""', start)
    return src[start:end]


def _js_object_keys(body):
    return set(re.findall(r"""["']([^"']+)["']\s*:""", body))


def _schema_tools(path):
    tools = json.loads(path.read_text(encoding="utf-8"))
    assert isinstance(tools, list), path
    return tools


def _tool_fn(path, name):
    for t in _schema_tools(path):
        if t.get("type") == "function" and t["function"].get("name") == name:
            return t["function"]
    raise AssertionError("tool %r not found in %s" % (name, path))


def _helper_list_from_desc(desc):
    m = re.search(r"__ga:\s*([A-Za-z0-9_/]+)", desc)
    assert m, "helper list `__ga: a/b/c...` not found in description"
    return [x for x in m.group(1).split("/") if x]


def test_cdp_whitelist_matches_content_js_allowed():
    helpers = _helpers_js()
    m = re.search(r"CDP_WHITELIST\s*=\s*\{(.*?)\};", helpers, re.S)
    assert m, "CDP_WHITELIST literal not found in _GA_HELPERS_JS"
    py_methods = _js_object_keys(m.group(1))

    content = (BRIDGE_DIR / "content.js").read_text(encoding="utf-8")
    m2 = re.search(r"ALLOWED\s*=\s*\{(.*?)\};", content, re.S)
    assert m2, "ALLOWED literal not found in content.js"
    js_methods = _js_object_keys(m2.group(1))

    assert py_methods == js_methods, (
        "whitelist mismatch", sorted(py_methods), sorted(js_methods))
    assert py_methods == EXPECTED_CDP_WHITELIST, sorted(py_methods)
    assert len(py_methods) == 8


def test_manifest_has_downloads_permission():
    manifest = json.loads((BRIDGE_DIR / "manifest.json").read_text(encoding="utf-8"))
    assert "downloads" in manifest.get("permissions", []), manifest.get("permissions")


def test_background_routes_downloads_command():
    bg = (BRIDGE_DIR / "background.js").read_text(encoding="utf-8")
    assert "msg.cmd === 'downloads'" in bg or 'msg.cmd === "downloads"' in bg
    assert "function handleDownloads" in bg
    for method in ("poll", "get", "cancel"):
        assert ("method === '%s'" % method) in bg or ('method === "%s"' % method) in bg, method


def test_dialogs_shim_exposes_ga_dialogs_schema_v1():
    shim = (BRIDGE_DIR / "disable_dialogs.js").read_text(encoding="utf-8")
    assert "__gaDialogs" in shim
    assert re.search(r"schema\s*:\s*1", shim), "window.__gaDialogs schema must be 1"


def test_tools_count_is_14_in_both_schemas():
    for lang, path in SCHEMAS.items():
        tools = _schema_tools(path)
        fns = [t for t in tools if t.get("type") == "function"]
        assert len(tools) == 14 and len(fns) == 14, (lang, len(tools))


def test_helper_export_keys_are_18():
    helpers = _helpers_js().strip()
    # the export object is the LAST `return {` before the closing `})();`
    tail = helpers[helpers.rfind("return {"):]
    m = re.search(r"return\s*\{(.*?)\};\s*\}\)\(\);\s*$", tail, re.S)
    assert m, "helper export `return {...};})();` block not found"
    pairs = re.findall(r"(\w+)\s*:\s*(\w+)", m.group(1))
    assert pairs, "no exported keys parsed"
    for k, v in pairs:
        assert k == v, ("export must be shorthand key: value", k, v)
    keys = {k for k, _ in pairs}
    assert keys == EXPECTED_HELPER_KEYS, sorted(keys)
    assert len(keys) == 18


def test_both_schemas_document_helper_list_matching_exports():
    for lang, path in SCHEMAS.items():
        desc = _tool_fn(path, "web_execute_js")["description"]
        listed = _helper_list_from_desc(desc)
        assert set(listed) == EXPECTED_HELPER_KEYS, (lang, sorted(set(listed) ^ EXPECTED_HELPER_KEYS))
        assert len(listed) == len(set(listed)) == 18, (lang, listed)


def test_both_schemas_mention_new_p1_helper_methods():
    for lang, path in SCHEMAS.items():
        desc = _tool_fn(path, "web_execute_js")["description"]
        for method in NEW_HELPER_METHODS:
            assert "__ga.%s(" % method in desc, (lang, "missing helper", method)
        assert "force" in desc, lang
        assert "`dialogs`" in desc, lang
        assert "rr['downloads']" in desc, lang
        assert '"cmd":"downloads"' in desc, lang
        assert "DOM.setFileInputFiles" in desc, lang
        assert "cannot_uncheck_radio" in desc, lang
    en = _tool_fn(SCHEMAS["en"], "web_execute_js")["description"]
    cn = _tool_fn(SCHEMAS["cn"], "web_execute_js")["description"]
    assert "modifier" in en and "Ctrl+Shift+Tab" in en
    assert "CDP whitelist is now 8 methods" in en
    assert "修饰键" in cn and "Ctrl+Shift+Tab" in cn
    assert "CDP 白名单为 8 个方法" in cn
