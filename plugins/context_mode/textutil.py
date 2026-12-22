"""Text helpers for context_mode: HTML->text, fence-aware chunking, query tokens."""
from __future__ import annotations

import re
from html.parser import HTMLParser

FENCE_LINE_RE = re.compile(r"^\s*```")
FENCE_BLOCK_RE = re.compile(r"```[\s\S]*?```")
WORD_RE = re.compile(r"\w+", re.UNICODE)


def utf8_len(s: str) -> int:
    return len(s.encode("utf-8", "replace"))


def clip_bytes(s: str, max_bytes: int) -> str:
    """Cut a string to <= max_bytes of UTF-8 without breaking a code point."""
    b = s.encode("utf-8", "replace")
    if len(b) <= max_bytes:
        return s
    return b[:max_bytes].decode("utf-8", "ignore")


class _TextExtractor(HTMLParser):
    SKIP = {"script", "style", "noscript", "svg", "head", "template"}
    BLOCK = {
        "p", "div", "br", "li", "tr", "h1", "h2", "h3", "h4", "h5", "h6", "pre",
        "table", "section", "article", "blockquote", "hr", "ul", "ol", "dt", "dd",
        "header", "footer", "nav", "main", "aside", "figure", "figcaption",
    }

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self.skip = 0

    def handle_starttag(self, tag, attrs):
        if tag in self.SKIP:
            self.skip += 1
        if tag in self.BLOCK:
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag in self.SKIP and self.skip > 0:
            self.skip -= 1
        if tag in self.BLOCK:
            self.parts.append("\n")

    def handle_data(self, data):
        if not self.skip:
            self.parts.append(data)


def html_to_text(html: str) -> str:
    """Strip markup, keep readable text (code blocks keep their lines)."""
    p = _TextExtractor()
    p.feed(html)
    p.close()
    t = "".join(p.parts).replace("\r\n", "\n").replace("\r", "\n")
    out: list[str] = []
    blank = False
    for line in t.split("\n"):
        line = re.sub(r"[ \t]+", " ", line).strip()
        if not line:
            if out and not blank:
                out.append("")
                blank = True
            continue
        out.append(line)
        blank = False
    return "\n".join(out).strip() + "\n"


def _split_big(unit: str, max_bytes: int) -> list[str]:
    if utf8_len(unit) <= max_bytes:
        return [unit]
    out: list[str] = []
    cur: list[str] = []
    cur_b = 0
    for line in unit.split("\n"):
        lb = utf8_len(line) + 1
        if lb > max_bytes:
            if cur:
                out.append("\n".join(cur))
                cur, cur_b = [], 0
            # hard split one oversized line on character boundaries
            piece: list[str] = []
            pb = 0
            for ch in line:
                cb = len(ch.encode("utf-8", "replace"))
                if pb + cb > max_bytes:
                    out.append("".join(piece))
                    piece, pb = [], 0
                piece.append(ch)
                pb += cb
            if piece:
                out.append("".join(piece))
            continue
        if cur_b + lb > max_bytes:
            out.append("\n".join(cur))
            cur, cur_b = [], 0
        cur.append(line)
        cur_b += lb
    if cur:
        out.append("\n".join(cur))
    return out


def split_units(text: str) -> list[str]:
    """Split into atomic units: fenced code blocks stay whole, text by block."""
    units: list[str] = []
    buf: list[str] = []
    in_code = False
    code: list[str] = []
    for line in text.split("\n"):
        if FENCE_LINE_RE.match(line):
            if not in_code:
                if buf:
                    units.append("\n".join(buf))
                    buf = []
                in_code = True
                code = [line]
            else:
                code.append(line)
                units.append("\n".join(code))
                code = []
                in_code = False
            continue
        if in_code:
            code.append(line)
        else:
            buf.append(line)
    if in_code:
        units.append("\n".join(code))
    elif buf:
        units.append("\n".join(buf))
    return units


def chunk_text(text: str, max_bytes: int = 4096) -> list[str]:
    """Fence-aware chunker: pack atomic units greedily up to max_bytes."""
    text = text.replace("\r\n", "\n").replace("\r", "\n").replace("\x00", "")
    if not text.strip():
        return []
    units: list[str] = []
    for u in split_units(text):
        units.extend(_split_big(u, max_bytes))
    chunks: list[str] = []
    cur: list[str] = []
    cur_b = 0
    for u in units:
        ub = utf8_len(u)
        cost = ub + (1 if cur else 0)
        if cur and cur_b + cost > max_bytes:
            chunks.append("\n".join(cur))
            cur, cur_b = [], 0
            cost = ub
        cur.append(u)
        cur_b += cost
    if cur:
        chunks.append("\n".join(cur))
    return chunks


def query_terms(q: str) -> list[str]:
    """Word tokens for FTS5 (unicode61 splits on non word chars)."""
    seen: list[str] = []
    for t in WORD_RE.findall(q):
        if t not in seen:
            seen.append(t)
    return seen


def fenced_blocks(text: str) -> list[str]:
    return FENCE_BLOCK_RE.findall(text)
