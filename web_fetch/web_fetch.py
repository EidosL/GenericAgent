#!/usr/bin/env python3
"""
Standalone single-entry web_fetch wrapper (Handoff 3 prototype).

Architecture:
  Firecrawl Local (single scrape -> html + markdown, FIRECRAWL_CLOUD=off)
    -> Deterministic 3-tier router (zero LLM calls)
    -> Optional local Defuddle v0.19.3 Node bridge (passes original URL!)
    -> Quality gate + automatic silent fallback to Firecrawl raw Markdown
    -> raw_cache escape hatch (zero re-fetch)
    -> JSONL observability log (never pollutes Agent return body)
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass, asdict
from html.parser import HTMLParser
from pathlib import Path
from typing import Any, Optional
from urllib.parse import urlparse

SCRIPT_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPT_DIR.parent
DEFAULT_FIRECRAWL_BIN = Path(
    os.environ.get(
        "FIRECRAWL_LOCAL_BIN",
        str(REPO_ROOT / "temp" / "hive_flashwright" / "work" / "firecrawl_build" / "build_src" / "apps" / "local" / "target" / "release" / "firecrawl-local.exe"),
    )
)
DEFAULT_BRIDGE_JS = SCRIPT_DIR / "defuddle_bridge.js"
DEFAULT_CACHE_DIR = Path(
    os.environ.get(
        "WEBFETCH_CACHE_DIR",
        str(REPO_ROOT / "temp" / "webfetch_cache"),
    )
)
DEFAULT_LOG_PATH = Path(
    os.environ.get(
        "WEBFETCH_LOG",
        str(DEFAULT_CACHE_DIR / "webfetch_log.jsonl"),
    )
)

CACHE_MAX_FILES = 200
CACHE_TTL_SECONDS = 7 * 24 * 3600
DEFUDDLE_MIN_CHARS = 200
DEFUDDLE_MIN_RATIO = 0.15
DEFUDDLE_TIMEOUT_SEC = 3.0
NAV_LINK_RATIO_THRESHOLD = 0.55

# Tier-1 whitelist patterns corresponding to Defuddle's 26 site extractors.
# Carefully scoped where needed (e.g. GitHub issues/pulls vs repo tree).
EXTRACTOR_HOST_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("reddit", re.compile(r"^https?://(?:[^/]+\.)?reddit\.com/", re.I)),
    ("hackernews", re.compile(r"^https?://news\.ycombinator\.com/", re.I)),
    ("github_issue_pr", re.compile(r"^https?://github\.com/[^/]+/[^/]+/(?:issues|pull|discussions)/\d+", re.I)),
    ("twitter_x", re.compile(r"^https?://(?:www\.|mobile\.)?(?:x|twitter)\.com/", re.I)),
    ("youtube", re.compile(r"^https?://(?:www\.)?(?:youtube\.com|youtu\.be)/", re.I)),
    ("bilibili", re.compile(r"^https?://(?:www\.)?bilibili\.com/video/BV[0-9A-Za-z]+", re.I)),
    ("medium", re.compile(r"^https?://(?:[^/]+\.)?medium\.com/", re.I)),
    ("substack", re.compile(r"^https?://(?:[^/]+\.)?substack\.com/", re.I)),
    ("nytimes", re.compile(r"^https?://(?:[^/]+\.)?nytimes\.com/", re.I)),
    ("wikipedia", re.compile(r"^https?://(?:[^/]+\.)?wikipedia\.org/", re.I)),
    ("lwn", re.compile(r"^https?://(?:www\.)?lwn\.net/", re.I)),
    ("discourse", re.compile(r"^https?://[^/]+/t/[^/]+/\d+", re.I)),
    ("mastodon", re.compile(r"^https?://[^/]+/@[^/]+/\d+", re.I)),
    ("linkedin", re.compile(r"^https?://(?:[^/]+\.)?linkedin\.com/", re.I)),
    ("threads", re.compile(r"^https?://(?:www\.)?threads\.(?:net|com)/", re.I)),
    ("bluesky", re.compile(r"^https?://bsky\.app/", re.I)),
    ("leetcode", re.compile(r"^https?://(?:www\.)?leetcode\.com/", re.I)),
    ("c2_wiki", re.compile(r"^https?://wiki\.c2\.com/", re.I)),
    ("chatgpt", re.compile(r"^https?://chatgpt\.com/(?:c|share)/", re.I)),
    ("claude", re.compile(r"^https?://claude\.ai/(?:chat|share)/", re.I)),
    ("grok", re.compile(r"^https?://grok\.com/(?:chat|share)(?:/|$)", re.I)),
    ("gemini", re.compile(r"^https?://gemini\.google\.com/app/", re.I)),
    ("gmail", re.compile(r"^https?://mail\.google\.com/", re.I)),
]


class _HtmlMetricsParser(HTMLParser):
    """Lightweight single-pass HTML analyzer for link ratio and semantic markers."""

    SKIP_TAGS = {"script", "style", "noscript", "svg", "template"}

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.skip_depth = 0
        self.in_a_depth = 0
        self.total_text_chars = 0
        self.link_text_chars = 0
        self.has_article = False
        self.has_main = False
        self.has_og_article = False
        self.has_schema_article = False
        self.p_count = 0
        self.p_text_chars = 0
        self.in_p_depth = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, Optional[str]]]) -> None:
        t = tag.lower()
        if t in self.SKIP_TAGS:
            self.skip_depth += 1
            return
        if self.skip_depth > 0:
            return
        if t == "a":
            self.in_a_depth += 1
        elif t == "article":
            self.has_article = True
        elif t == "main":
            self.has_main = True
        elif t == "p":
            self.p_count += 1
            self.in_p_depth += 1
        elif t == "meta":
            ad = {k.lower(): (v or "").lower() for k, v in attrs}
            if ad.get("property") == "og:type" and "article" in ad.get("content", ""):
                self.has_og_article = True
        for k, v in attrs:
            if k.lower() == "itemtype" and v and re.search(r"/(Article|BlogPosting|NewsArticle)\b", v, re.I):
                self.has_schema_article = True

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        if t in self.SKIP_TAGS and self.skip_depth > 0:
            self.skip_depth -= 1
            return
        if self.skip_depth > 0:
            return
        if t == "a" and self.in_a_depth > 0:
            self.in_a_depth -= 1
        elif t == "p" and self.in_p_depth > 0:
            self.in_p_depth -= 1

    def handle_data(self, data: str) -> None:
        if self.skip_depth > 0:
            return
        s = re.sub(r"\s+", " ", data).strip()
        if not s:
            return
        n = len(s)
        self.total_text_chars += n
        if self.in_a_depth > 0:
            self.link_text_chars += n
        if self.in_p_depth > 0:
            self.p_text_chars += n


def analyze_html(html: str) -> dict[str, Any]:
    parser = _HtmlMetricsParser()
    try:
        parser.feed(html)
        parser.close()
    except Exception:
        pass
    has_ld_article = bool(
        re.search(r'"@type"\s*:\s*"(Article|BlogPosting|NewsArticle)"', html, re.I)
    )
    link_ratio = (
        parser.link_text_chars / parser.total_text_chars
        if parser.total_text_chars > 0
        else 0.0
    )
    return {
        "total_text_chars": parser.total_text_chars,
        "link_text_chars": parser.link_text_chars,
        "link_ratio": round(link_ratio, 4),
        "has_article": parser.has_article,
        "has_main": parser.has_main,
        "has_og_article": parser.has_og_article,
        "has_schema_article": parser.has_schema_article or has_ld_article,
        "p_count": parser.p_count,
        "p_text_chars": parser.p_text_chars,
    }


def markdown_top_link_ratio(md: str, lines: int = 30) -> float:
    sample = "\n".join(md.splitlines()[:lines])
    total = len(re.sub(r"\s+", "", sample))
    if total == 0:
        return 0.0
    link_chars = sum(len(re.sub(r"\s+", "", m.group(0))) for m in re.finditer(r"\[[^\]]+\]\([^)]+\)", sample))
    return round(link_chars / total, 4)


def _kill_process_tree(pid: int) -> None:
    """Terminate a process and all child processes (prevents Windows Chrome pipe hangs)."""
    if os.name == "nt":
        try:
            subprocess.run(
                ["taskkill", "/PID", str(pid), "/T", "/F"],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=5,
            )
        except Exception:
            pass
    else:
        import signal
        try:
            os.killpg(os.getpgid(pid), signal.SIGKILL)
        except Exception:
            pass


def _run_subprocess(
    cmd: list[str],
    timeout_sec: float,
    env: Optional[dict[str, str]] = None,
) -> subprocess.CompletedProcess[str]:
    popen_kwargs: dict[str, Any] = {
        "stdin": subprocess.DEVNULL,
        "stdout": subprocess.PIPE,
        "stderr": subprocess.PIPE,
        "text": True,
        "encoding": "utf-8",
        "errors": "replace",
        "env": env,
    }
    if os.name != "nt":
        popen_kwargs["start_new_session"] = True
    proc = subprocess.Popen(cmd, **popen_kwargs)
    try:
        stdout, stderr = proc.communicate(timeout=timeout_sec)
    except subprocess.TimeoutExpired:
        _kill_process_tree(proc.pid)
        try:
            proc.kill()
        except OSError:
            pass
        try:
            proc.wait(timeout=3)
        except subprocess.TimeoutExpired:
            pass
        raise
    return subprocess.CompletedProcess(cmd, proc.returncode, stdout, stderr)


def _prepend_title_if_missing(md: str, title: str) -> str:
    """Prepend '# <title>' when Defuddle stripped the heading into metadata.title."""
    clean_title = (title or "").strip()
    if not clean_title:
        return md
    stripped = md.lstrip()
    if re.match(r"^#\s+", stripped):
        return md
    return f"# {clean_title}\n\n{stripped}" if stripped else f"# {clean_title}"


def match_whitelist_extractor(url: str) -> Optional[str]:
    for name, pat in EXTRACTOR_HOST_PATTERNS:
        if pat.search(url):
            return name
    return None


def is_github_tree_or_root(url: str) -> bool:
    p = urlparse(url)
    if p.netloc.lower() not in ("github.com", "www.github.com"):
        return False
    parts = [x for x in p.path.split("/") if x]
    if len(parts) <= 2:
        return True
    if parts[2] in ("tree", "blob", "commits", "branches", "tags", "releases", "actions", "network", "graphs"):
        return True
    return False


def decide_route(
    url: str,
    html: str,
    raw_md: str,
    content_type: str,
    mode: str = "auto",
) -> tuple[bool, str, dict[str, Any]]:
    """
    Returns (should_run_defuddle, rule_hit, metrics).
    Deterministic, zero-LLM 3-tier routing.
    """
    metrics = analyze_html(html) if html else {
        "total_text_chars": 0, "link_text_chars": 0, "link_ratio": 0.0,
        "has_article": False, "has_main": False, "has_og_article": False,
        "has_schema_article": False, "p_count": 0, "p_text_chars": 0,
    }
    metrics["md_top30_link_ratio"] = markdown_top_link_ratio(raw_md, 30)

    if mode == "raw":
        return False, "explicit_mode_raw", metrics
    if mode == "article":
        return True, "explicit_mode_article", metrics

    # Tier 1: High-priority whitelist (26 Defuddle site extractors)
    ext_name = match_whitelist_extractor(url)
    if ext_name:
        return True, f"tier1_whitelist:{ext_name}", metrics

    # Tier 2: Blacklist (non-HTML, index/tree/listing pages, link ratio > 55%)
    ct = (content_type or "").lower()
    if ct and any(k in ct for k in ("application/json", "text/plain", "text/csv", "application/xml")):
        return False, f"tier2_blacklist:content_type={ct}", metrics

    if is_github_tree_or_root(url):
        return False, "tier2_blacklist:github_repo_or_tree", metrics

    parsed = urlparse(url)
    if parsed.path in ("", "/") and not metrics["has_article"] and not metrics["has_og_article"]:
        if metrics["link_ratio"] >= 0.35 or metrics["p_count"] < 3:
            return False, "tier2_blacklist:root_index_no_article", metrics

    if metrics["link_ratio"] > NAV_LINK_RATIO_THRESHOLD:
        return False, f"tier2_blacklist:link_ratio={metrics['link_ratio']:.2f}", metrics

    # Tier 3: Heuristic article density
    semantic_hit = (
        metrics["has_article"]
        or metrics["has_main"]
        or metrics["has_og_article"]
        or metrics["has_schema_article"]
    )
    if semantic_hit:
        return True, "tier3_heuristic:semantic_article_marker", metrics

    if metrics["md_top30_link_ratio"] >= 0.40 and metrics["p_count"] >= 3 and metrics["p_text_chars"] >= 200:
        return True, "tier3_heuristic:noisy_top_with_prose", metrics

    return False, "tier3_default:firecrawl_raw", metrics


_LOCAL_NO_PROXY_HOSTS = ("localhost", "127.0.0.1", "::1")


def _normalize_proxy_url(raw: str) -> str:
    val = raw.strip()
    if not val:
        return ""
    if "://" in val:
        return val
    return f"http://{val}"


def _parse_windows_proxy_server(proxy_server: str) -> dict[str, str]:
    """Parse Windows Internet Settings ProxyServer value into {'http': ..., 'https': ...}."""
    raw = (proxy_server or "").strip()
    if not raw:
        return {}
    if "=" in raw:
        parsed: dict[str, str] = {}
        for part in raw.split(";"):
            part = part.strip()
            if "=" not in part:
                continue
            scheme, addr = part.split("=", 1)
            scheme = scheme.strip().lower()
            if scheme in ("http", "https"):
                url = _normalize_proxy_url(addr)
                if url:
                    parsed[scheme] = url
        return parsed
    url = _normalize_proxy_url(raw)
    return {"http": url, "https": url} if url else {}


def _merge_no_proxy(existing: str, required: tuple[str, ...] = _LOCAL_NO_PROXY_HOSTS) -> str:
    parts = [p.strip() for p in (existing or "").split(",") if p.strip()]
    seen = {p.lower() for p in parts}
    for host in required:
        if host.lower() not in seen:
            parts.append(host)
            seen.add(host.lower())
    return ",".join(parts)


def _read_windows_inet_proxy() -> tuple[int, str]:
    """Read (ProxyEnable, ProxyServer) from HKCU Internet Settings. Fails open."""
    if sys.platform != "win32":
        return 0, ""
    try:
        import winreg

        subkey = r"Software\Microsoft\Windows\CurrentVersion\Internet Settings"
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, subkey) as key:
            enable, _ = winreg.QueryValueEx(key, "ProxyEnable")
            server, _ = winreg.QueryValueEx(key, "ProxyServer")
        return int(enable or 0), str(server or "")
    except Exception:
        return 0, ""


def apply_windows_system_proxy(env: dict[str, str], _reader=None) -> dict[str, str]:
    """Populate HTTP(S)_PROXY from Windows registry only when both are unset in env.

    Never overrides explicit user/process proxy env vars. Always merges
    localhost,127.0.0.1,::1 into NO_PROXY when applying a system proxy.
    """
    has_http = bool((env.get("HTTP_PROXY") or env.get("http_proxy") or "").strip())
    has_https = bool((env.get("HTTPS_PROXY") or env.get("https_proxy") or "").strip())
    if has_http or has_https:
        return env

    reader = _reader or _read_windows_inet_proxy
    if _reader is None and sys.platform != "win32":
        return env

    try:
        enable, server = reader()
    except Exception:
        return env

    if enable != 1 or not str(server or "").strip():
        return env

    parsed = _parse_windows_proxy_server(str(server))
    if not parsed:
        return env

    if parsed.get("http"):
        env["HTTP_PROXY"] = parsed["http"]
    if parsed.get("https"):
        env["HTTPS_PROXY"] = parsed["https"]

    existing_no_proxy = env.get("NO_PROXY") or env.get("no_proxy") or ""
    env["NO_PROXY"] = _merge_no_proxy(existing_no_proxy)
    return env


def run_firecrawl(
    url: str,
    js: str = "auto",
    timeout_sec: int = 20,
    firecrawl_bin: Path = DEFAULT_FIRECRAWL_BIN,
) -> dict[str, Any]:
    """Single Firecrawl Local scrape returning html + markdown + metadata."""
    env = os.environ.copy()
    env["FIRECRAWL_CLOUD"] = "off"
    apply_windows_system_proxy(env)
    timeout_ms = max(1000, int(timeout_sec * 1000))
    cmd = [
        str(firecrawl_bin),
        "scrape",
        url,
        "--format",
        "markdown,html,rawHtml",
        "--browser",
        js,
        "--timeout",
        str(timeout_ms),
    ]
    t0 = time.perf_counter()
    try:
        proc = _run_subprocess(cmd, timeout_sec=timeout_sec + 5, env=env)
    except subprocess.TimeoutExpired:
        elapsed_ms = round((time.perf_counter() - t0) * 1000, 1)
        raise RuntimeError(
            f"firecrawl-local timed out after {timeout_sec + 5}s for {url} (process tree killed, elapsed={elapsed_ms}ms)"
        )
    elapsed_ms = round((time.perf_counter() - t0) * 1000, 1)

    if proc.returncode != 0:
        raise RuntimeError(
            f"firecrawl-local failed (rc={proc.returncode}): {proc.stderr.strip() or proc.stdout[:300]}"
        )

    try:
        payload = json.loads(proc.stdout)
    except json.JSONDecodeError as e:
        raise RuntimeError(f"firecrawl-local invalid JSON output: {e} | head={proc.stdout[:200]}")

    if not payload.get("success"):
        raise RuntimeError(f"firecrawl-local success=false: {payload.get('error', 'unknown')}")

    data = payload.get("data") or {}
    meta = data.get("metadata") or {}
    status_code = meta.get("statusCode")
    # Mandatory statusCode check (CLI exits 0 even on 404/500!)
    if isinstance(status_code, int) and status_code >= 400:
        raise RuntimeError(f"HTTP {status_code} for {url} (engine={meta.get('engine')})")

    return {
        "markdown": data.get("markdown") or "",
        "html": data.get("rawHtml") or data.get("html") or "",
        "metadata": meta,
        "status_code": status_code,
        "content_type": meta.get("contentType") or "",
        "engine": meta.get("engine") or "unknown",
        "elapsed_ms": elapsed_ms,
    }


def run_defuddle_bridge(
    html: str,
    original_url: str,
    timeout_sec: float = DEFUDDLE_TIMEOUT_SEC,
    bridge_js: Path = DEFAULT_BRIDGE_JS,
) -> tuple[Optional[dict[str, Any]], float, Optional[str]]:
    """Run local Node.js Defuddle bridge passing original_url. Returns (result, ms, err)."""
    t0 = time.perf_counter()
    tmp_path = None
    try:
        with tempfile.NamedTemporaryFile("w", encoding="utf-8", suffix=".html", delete=False) as tf:
            tf.write(html)
            tmp_path = tf.name
        cmd = [
            "node",
            str(bridge_js),
            "--url",
            original_url,
            "--input",
            tmp_path,
        ]
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout_sec,
        )
        elapsed_ms = round((time.perf_counter() - t0) * 1000, 1)
        if proc.returncode != 0:
            return None, elapsed_ms, f"rc={proc.returncode}: {proc.stderr.strip()[:200]}"
        parsed = json.loads(proc.stdout)
        return parsed, elapsed_ms, None
    except subprocess.TimeoutExpired:
        elapsed_ms = round((time.perf_counter() - t0) * 1000, 1)
        return None, elapsed_ms, f"timeout>{timeout_sec}s"
    except Exception as e:
        elapsed_ms = round((time.perf_counter() - t0) * 1000, 1)
        return None, elapsed_ms, str(e)[:200]
    finally:
        if tmp_path and os.path.exists(tmp_path):
            try:
                os.unlink(tmp_path)
            except OSError:
                pass


def prune_cache(cache_dir: Path) -> None:
    if not cache_dir.exists():
        return
    now = time.time()
    files = []
    for p in cache_dir.glob("*.raw.md"):
        try:
            st = p.stat()
            if now - st.st_mtime > CACHE_TTL_SECONDS:
                p.unlink(missing_ok=True)
            else:
                files.append((st.st_mtime, p))
        except OSError:
            pass
    if len(files) > CACHE_MAX_FILES:
        files.sort(key=lambda x: x[0])
        for _, p in files[: len(files) - CACHE_MAX_FILES]:
            try:
                p.unlink(missing_ok=True)
            except OSError:
                pass


def save_raw_cache(url: str, raw_md: str, cache_dir: Path = DEFAULT_CACHE_DIR) -> str:
    cache_dir.mkdir(parents=True, exist_ok=True)
    prune_cache(cache_dir)
    url_hash = hashlib.sha256(url.encode("utf-8")).hexdigest()[:12]
    out_path = cache_dir / f"{url_hash}.raw.md"
    out_path.write_text(raw_md, encoding="utf-8")
    return str(out_path)


def append_log(record: dict[str, Any], log_path: Path = DEFAULT_LOG_PATH) -> None:
    try:
        log_path.parent.mkdir(parents=True, exist_ok=True)
        with log_path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(record, ensure_ascii=False) + "\n")
    except OSError:
        pass


@dataclass
class FetchResult:
    url: str
    mode: str
    source: str
    rule_hit: str
    status_code: Optional[int]
    engine: str
    link_ratio: float
    extractor: Optional[str]
    raw_chars: int
    out_chars: int
    firecrawl_ms: float
    defuddle_ms: float
    total_ms: float
    fallback_reason: Optional[str]
    raw_cache: Optional[str]
    header_line: str
    markdown: str

    def format_output(self) -> str:
        return f"{self.header_line}\n\n{self.markdown}"


def web_fetch(
    url: str,
    mode: str = "auto",
    js: str = "auto",
    timeout: int = 20,
    defuddle_timeout: float = DEFUDDLE_TIMEOUT_SEC,
    cache_dir: Path = DEFAULT_CACHE_DIR,
    log_path: Path = DEFAULT_LOG_PATH,
    firecrawl_bin: Path = DEFAULT_FIRECRAWL_BIN,
    bridge_js: Path = DEFAULT_BRIDGE_JS,
    _min_chars: int = DEFUDDLE_MIN_CHARS,
    _min_ratio: float = DEFUDDLE_MIN_RATIO,
) -> FetchResult:
    t_total = time.perf_counter()

    fc = run_firecrawl(url, js=js, timeout_sec=timeout, firecrawl_bin=firecrawl_bin)
    raw_md = fc["markdown"]
    html = fc["html"]
    raw_chars = len(raw_md)

    should_defuddle, rule_hit, metrics = decide_route(
        url=url,
        html=html,
        raw_md=raw_md,
        content_type=fc["content_type"],
        mode=mode,
    )

    source = "firecrawl (raw)" if mode == "raw" else "firecrawl"
    out_md = raw_md
    defuddle_ms = 0.0
    extractor = None
    fallback_reason = None
    raw_cache_path = None

    if should_defuddle:
        if not html.strip():
            source = "firecrawl (fallback)"
            fallback_reason = "no_html_from_firecrawl"
        else:
            d_res, defuddle_ms, d_err = run_defuddle_bridge(
                html=html,
                original_url=url,
                timeout_sec=defuddle_timeout,
                bridge_js=bridge_js,
            )
            if d_err or not d_res:
                source = "firecrawl (fallback)"
                fallback_reason = f"defuddle_error:{d_err}"
            else:
                d_md = d_res.get("content") or ""
                d_chars = len(d_md)
                extractor = d_res.get("extractor")
                min_ratio_chars = int(raw_chars * _min_ratio)
                if d_chars < _min_chars:
                    source = "firecrawl (fallback)"
                    fallback_reason = f"collapse_min_chars:{d_chars}<{_min_chars}"
                elif raw_chars > 0 and d_chars < min_ratio_chars:
                    source = "firecrawl (fallback)"
                    fallback_reason = f"collapse_ratio:{d_chars}<{min_ratio_chars} ({_min_ratio:.0%})"
                else:
                    source = "firecrawl+defuddle"
                    out_md = _prepend_title_if_missing(d_md, d_res.get("title") or "")
                    raw_cache_path = save_raw_cache(url, raw_md, cache_dir=cache_dir)

    out_chars = len(out_md)
    total_ms = round((time.perf_counter() - t_total) * 1000, 1)

    if source == "firecrawl+defuddle" and raw_cache_path:
        header_line = (
            f"[web_fetch] source={source} | chars={raw_chars}->{out_chars} | raw_cache={raw_cache_path}"
        )
    elif fallback_reason:
        header_line = (
            f"[web_fetch] source={source} | chars={raw_chars} | fallback={fallback_reason}"
        )
    else:
        header_line = f"[web_fetch] source={source} | chars={raw_chars}"

    log_record = {
        "ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "url": url,
        "mode": mode,
        "js": js,
        "source": source,
        "rule_hit": rule_hit,
        "status_code": fc["status_code"],
        "engine": fc["engine"],
        "link_ratio": metrics.get("link_ratio", 0.0),
        "md_top30_link_ratio": metrics.get("md_top30_link_ratio", 0.0),
        "extractor": extractor,
        "raw_chars": raw_chars,
        "out_chars": out_chars,
        "firecrawl_ms": fc["elapsed_ms"],
        "defuddle_ms": defuddle_ms,
        "total_ms": total_ms,
        "fallback_reason": fallback_reason,
        "raw_cache": raw_cache_path,
    }
    append_log(log_record, log_path=log_path)

    return FetchResult(
        url=url,
        mode=mode,
        source=source,
        rule_hit=rule_hit,
        status_code=fc["status_code"],
        engine=fc["engine"],
        link_ratio=metrics.get("link_ratio", 0.0),
        extractor=extractor,
        raw_chars=raw_chars,
        out_chars=out_chars,
        firecrawl_ms=fc["elapsed_ms"],
        defuddle_ms=defuddle_ms,
        total_ms=total_ms,
        fallback_reason=fallback_reason,
        raw_cache=raw_cache_path,
        header_line=header_line,
        markdown=out_md,
    )


def main() -> int:
    parser = argparse.ArgumentParser(description="Single-entry web_fetch (Firecrawl Local + Defuddle)")
    parser.add_argument("url", help="Target URL to fetch")
    parser.add_argument("--mode", choices=("auto", "raw", "article"), default="auto")
    parser.add_argument("--js", choices=("auto", "never", "always"), default="auto")
    parser.add_argument("--timeout", type=int, default=20, help="Per-page timeout in seconds")
    parser.add_argument("--json", action="store_true", help="Output structured JSON instead of markdown")
    args = parser.parse_args()

    try:
        res = web_fetch(args.url, mode=args.mode, js=args.js, timeout=args.timeout)
    except Exception as e:
        sys.stderr.write(f"[web_fetch] ERROR: {e}\n")
        return 1

    if args.json:
        print(json.dumps(asdict(res), ensure_ascii=False, indent=2))
    else:
        print(res.format_output())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
