"""Unit tests for native web_fetch and web_search tool wiring (Patch W)."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

import importlib
wf_mod = importlib.import_module("web_fetch.web_fetch")
from web_fetch.web_search import web_search


class _FakeCli:
    def __init__(self, payload: str = "", exit_code: int | None = None):
        self.payload = payload
        self.exit_code = exit_code
        self.calls: list[tuple[str, dict, str]] = []

    def _call_api(self, tool_name: str, arguments: dict, api_key: str) -> str:
        self.calls.append((tool_name, arguments, api_key))
        if self.exit_code is not None:
            sys.stderr.write("simulated API error\n")
            raise SystemExit(self.exit_code)
        return self.payload


@pytest.mark.parametrize("filename", ["tools_schema.json", "tools_schema_cn.json"])
def test_tools_schema_format_and_entries(filename: str):
    path = REPO_ROOT / "assets" / filename
    raw = path.read_bytes()
    assert not raw.startswith(b"\xef\xbb\xbf"), f"{filename} must not have UTF-8 BOM"
    assert b"\r\n" not in raw, f"{filename} must use LF line endings"

    data = json.loads(raw.decode("utf-8"))
    names = [entry["function"]["name"] for entry in data]
    assert "web_search" in names
    assert "web_fetch" in names
    assert "search_and_fetch" not in names

    by_name = {entry["function"]["name"]: entry["function"] for entry in data}
    assert by_name["web_search"]["parameters"]["required"] == ["query"]
    assert by_name["web_fetch"]["parameters"]["required"] == ["url"]

    # Verify Patch U / Handoff 1 web_execute_js description markers remain intact
    wej_desc = by_name["web_execute_js"]["description"]
    assert "@ga-after-nav" in wej_desc
    assert "close_tab_id" in wej_desc
    assert "new_tab_url" in wej_desc


def test_web_search_normalizes_json_dict_only_triples():
    payload = json.dumps(
        {
            "results": [
                {
                    "title": "Example A",
                    "url": "https://example.com/a",
                    "snippet": "Alpha snippet",
                    "score": 0.99,
                    "extra_field": "drop me",
                },
                {
                    "title": "Example B",
                    "link": "https://example.com/b",
                    "description": "Beta description",
                    "rank": 2,
                },
                {
                    "title": "Example C",
                    "url": "https://example.com/c",
                    "content": "Gamma content",
                },
            ]
        }
    )
    cli = _FakeCli(payload=payload)
    out = web_search("python testing", max_results=2, domain="code", _cli_mod=cli)
    assert len(out) == 2
    for item in out:
        assert set(item.keys()) == {"title", "url", "snippet"}
    assert out[0] == {"title": "Example A", "url": "https://example.com/a", "snippet": "Alpha snippet"}
    assert out[1] == {"title": "Example B", "url": "https://example.com/b", "snippet": "Beta description"}
    assert cli.calls[0][0] == "search"
    assert cli.calls[0][1] == {"query": "python testing", "max_results": 2, "domain": "code"}


def test_web_search_normalizes_markdown_fallback():
    md = (
        "1. [Doc Title](https://example.com/doc)\n"
        "   Summary line one.\n"
        "2. Plain Title\n"
        "   https://example.com/plain\n"
        "   Summary line two.\n"
    )
    cli = _FakeCli(payload=md)
    out = web_search("docs", _cli_mod=cli)
    assert out == [
        {"title": "Doc Title", "url": "https://example.com/doc", "snippet": "Summary line one."},
        {"title": "Plain Title", "url": "https://example.com/plain", "snippet": "Summary line two."},
    ]


def test_web_search_errors():
    cli = _FakeCli(exit_code=1)
    with pytest.raises(RuntimeError, match="simulated API error"):
        web_search("boom", _cli_mod=cli)
    with pytest.raises(ValueError, match="non-empty"):
        web_search("   ", _cli_mod=cli)
    with pytest.raises(ValueError, match="positive"):
        web_search("ok", max_results=0, _cli_mod=cli)


def test_promoted_paths_exist():
    assert wf_mod.REPO_ROOT == REPO_ROOT
    assert wf_mod.DEFAULT_BRIDGE_JS.is_file()
    assert wf_mod.DEFAULT_FIRECRAWL_BIN.is_file()


def test_ga_handler_methods_exist_and_validate():
    import ga

    assert hasattr(ga.GenericAgentHandler, "do_web_fetch")
    assert hasattr(ga.GenericAgentHandler, "do_web_search")

    handler = object.__new__(ga.GenericAgentHandler)
    handler._get_tool_maxlen = lambda base, args, growth_rate=0.0: base
    handler._get_anchor_prompt = lambda skip=False: "\n"

    gen_f = handler.do_web_fetch({"url": ""}, None)
    try:
        while True:
            next(gen_f)
    except StopIteration as stop:
        assert "url is required" in stop.value.data

    gen_s = handler.do_web_search({"query": "  "}, None)
    try:
        while True:
            next(gen_s)
    except StopIteration as stop:
        assert "query is required" in stop.value.data

    # Mocked dispatch end-to-end check
    import web_fetch as wf_pkg
    orig_pkg_wf = wf_pkg.web_fetch
    def _fake_wf(url, mode="auto", js="auto", timeout=20):
        return SimpleNamespace(format_output=lambda: f"[web_fetch] source=firecrawl | chars=5\n\n# Hi {url}")
    wf_pkg.web_fetch = _fake_wf
    try:
        gen = handler.do_web_fetch({"url": "https://example.com"}, None)
        try:
            while True:
                next(gen)
        except StopIteration as stop:
            assert "# Hi https://example.com" in stop.value.data
    finally:
        wf_pkg.web_fetch = orig_pkg_wf


def test_apply_windows_system_proxy_variants():
    # Simple host:port when unset
    env: dict[str, str] = {}
    wf_mod.apply_windows_system_proxy(env, _reader=lambda: (1, "127.0.0.1:8888"))
    assert env["HTTP_PROXY"] == "http://127.0.0.1:8888"
    assert env["HTTPS_PROXY"] == "http://127.0.0.1:8888"
    assert env["NO_PROXY"] == "localhost,127.0.0.1,::1"

    # Multi-scheme + merge existing NO_PROXY without duplicates
    env2 = {"NO_PROXY": "internal.local, LOCALHOST"}
    wf_mod.apply_windows_system_proxy(
        env2, _reader=lambda: (1, "http=127.0.0.1:8080;https=http://127.0.0.1:8443;ftp=127.0.0.1:2121")
    )
    assert env2["HTTP_PROXY"] == "http://127.0.0.1:8080"
    assert env2["HTTPS_PROXY"] == "http://127.0.0.1:8443"
    assert env2["NO_PROXY"] == "internal.local,LOCALHOST,127.0.0.1,::1"

    # Does not override explicit env vars (uppercase or lowercase)
    env3 = {"http_proxy": "http://explicit:9999"}
    wf_mod.apply_windows_system_proxy(env3, _reader=lambda: (1, "127.0.0.1:8888"))
    assert env3 == {"http_proxy": "http://explicit:9999"}

    # ProxyEnable != 1 or reader exception fails open
    env4: dict[str, str] = {}
    wf_mod.apply_windows_system_proxy(env4, _reader=lambda: (0, "127.0.0.1:8888"))
    assert env4 == {}

    def _boom():
        raise OSError("registry unavailable")

    env5: dict[str, str] = {}
    wf_mod.apply_windows_system_proxy(env5, _reader=_boom)
    assert env5 == {}


def test_run_firecrawl_requests_and_prefers_raw_html(monkeypatch):
    captured: dict = {}

    def _fake_sub(cmd, timeout_sec, env):
        captured["cmd"] = cmd
        captured["env"] = env
        payload = {
            "success": True,
            "data": {
                "markdown": "# Hello",
                "html": "<html><body>stripped</body></html>",
                "rawHtml": "<html><head><title>Full</title></head><body><div class='fatitem'>full</div></body></html>",
                "metadata": {"statusCode": 200, "engine": "http"},
            },
        }
        return SimpleNamespace(returncode=0, stdout=json.dumps(payload), stderr="")

    monkeypatch.setattr(wf_mod, "_run_subprocess", _fake_sub)
    res = wf_mod.run_firecrawl("https://news.ycombinator.com/item?id=8863")
    assert "markdown,html,rawHtml" in captured["cmd"]
    assert "fatitem" in res["html"]
    assert "stripped" not in res["html"]

def test_web_scan_schema_semantic_mode_and_canonical_json():
    for filename in ("tools_schema.json", "tools_schema_cn.json"):
        path = REPO_ROOT / "assets" / filename
        raw = path.read_text(encoding="utf-8")
        data = json.loads(raw)
        assert raw == json.dumps(data, ensure_ascii=False, indent=2) + "\n", filename
        by_name = {entry["function"]["name"]: entry["function"] for entry in data}
        props = by_name["web_scan"]["parameters"]["properties"]
        assert props["mode"]["enum"] == ["html", "semantic"]
        assert props["mode"]["default"] == "html"
        assert props["include_text"]["default"] is True
        assert props["max_nodes"]["default"] == 400
        assert props["max_chars"]["default"] == 20000
        assert "mode='semantic'" in by_name["web_scan"]["description"]
        assert "[ref=eN]" in by_name["web_execute_js"]["description"]
