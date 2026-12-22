#!/usr/bin/env python3
"""Thin native web_search adapter over plugins/anysearch-skill.

Zero code duplication: dynamically imports ``anysearch_cli.py`` from the nested
``plugins/anysearch-skill`` repo and calls its ``_call_api("search", ...)``
directly. Normalizes every returned item to ONLY ``{title, url, snippet}``.
No composite ``search_and_fetch`` wrapper is provided here.
"""

from __future__ import annotations

import importlib.util
import io
import json
import os
import re
from contextlib import redirect_stderr
from pathlib import Path
from typing import Any, Optional

REPO_ROOT = Path(__file__).resolve().parent.parent
ANYSEARCH_CLI_PATH = REPO_ROOT / "plugins" / "anysearch-skill" / "scripts" / "anysearch_cli.py"

_ANYSEARCH_MOD = None


def _load_anysearch_cli():
    """Lazily load plugins/anysearch-skill/scripts/anysearch_cli.py."""
    global _ANYSEARCH_MOD
    if _ANYSEARCH_MOD is not None:
        return _ANYSEARCH_MOD
    if not ANYSEARCH_CLI_PATH.is_file():
        raise FileNotFoundError(f"anysearch_cli.py not found at {ANYSEARCH_CLI_PATH}")
    spec = importlib.util.spec_from_file_location("_ga_anysearch_cli", str(ANYSEARCH_CLI_PATH))
    if spec is None or spec.loader is None:
        raise RuntimeError(f"Failed to load spec for {ANYSEARCH_CLI_PATH}")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    _ANYSEARCH_MOD = mod
    return mod


def _item_to_triple(item: dict[str, Any]) -> Optional[dict[str, str]]:
    title = str(item.get("title") or "").strip()
    url = str(item.get("url") or item.get("link") or "").strip()
    snippet = str(
        item.get("snippet")
        or item.get("description")
        or item.get("content")
        or item.get("summary")
        or ""
    ).strip()
    if not (title or url or snippet):
        return None
    return {"title": title, "url": url, "snippet": snippet}


def _parse_markdown_results(text: str) -> list[dict[str, str]]:
    """Fallback parser if AnySearch returns formatted markdown text."""
    results: list[dict[str, str]] = []
    blocks = re.split(r"\n(?=\d+\.\s+|###\s+)", text.strip())
    for block in blocks:
        lines = [ln.strip() for ln in block.splitlines() if ln.strip()]
        if not lines:
            continue
        title = ""
        url = ""
        snippet_parts: list[str] = []
        m_link = re.search(r"\[([^\]]+)\]\((https?://[^)\s]+)\)", lines[0])
        if m_link:
            title, url = m_link.group(1).strip(), m_link.group(2).strip()
        else:
            title = re.sub(r"^(?:\d+\.\s+|###\s+)", "", lines[0]).strip()
        for ln in lines[1:]:
            if not url:
                m_url = re.search(r"(https?://\S+)", ln)
                if m_url:
                    url = m_url.group(1).rstrip(").,;")
                    continue
            snippet_parts.append(ln)
        if url:
            results.append({"title": title, "url": url, "snippet": " ".join(snippet_parts).strip()})
    return results


def _normalize_results(raw_text: str) -> list[dict[str, str]]:
    """Normalize AnySearch API text output into [{title, url, snippet}]."""
    raw_text = (raw_text or "").strip()
    if not raw_text:
        return []
    try:
        parsed = json.loads(raw_text)
    except json.JSONDecodeError:
        return _parse_markdown_results(raw_text)

    items: Any = None
    if isinstance(parsed, list):
        items = parsed
    elif isinstance(parsed, dict):
        for key in ("results", "data", "items", "organic"):
            if isinstance(parsed.get(key), list):
                items = parsed[key]
                break
        if items is None and isinstance(parsed.get("result"), dict):
            res_obj = parsed["result"]
            for key in ("results", "data", "items", "organic"):
                if isinstance(res_obj.get(key), list):
                    items = res_obj[key]
                    break
        if items is None and ("url" in parsed or "link" in parsed):
            items = [parsed]

    if not isinstance(items, list):
        return []

    out: list[dict[str, str]] = []
    for item in items:
        if isinstance(item, dict):
            triple = _item_to_triple(item)
            if triple is not None:
                out.append(triple)
    return out


def web_search(
    query: str,
    max_results: Optional[int] = None,
    domain: Optional[str] = None,
    *,
    _cli_mod: Any = None,
) -> list[dict[str, str]]:
    """Search the web via AnySearch core and return ONLY [{title, url, snippet}]."""
    q = (query or "").strip()
    if not q:
        raise ValueError("query must be a non-empty string")

    arguments: dict[str, Any] = {"query": q}
    if max_results is not None:
        n = int(max_results)
        if n <= 0:
            raise ValueError("max_results must be a positive integer")
        arguments["max_results"] = n
    if domain:
        arguments["domain"] = str(domain).strip()

    cli = _cli_mod if _cli_mod is not None else _load_anysearch_cli()
    api_key = os.environ.get("ANYSEARCH_API_KEY", "")

    err_buf = io.StringIO()
    try:
        with redirect_stderr(err_buf):
            raw = cli._call_api("search", arguments, api_key)
    except SystemExit as exc:
        detail = err_buf.getvalue().strip() or f"anysearch exited with code {exc.code}"
        raise RuntimeError(f"web_search failed: {detail}") from None

    results = _normalize_results(raw)
    if max_results is not None:
        results = results[: int(max_results)]
    return results
