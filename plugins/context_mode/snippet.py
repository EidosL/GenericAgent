"""Block-scoring, fence-aware snippet builder (port of upstream store/snippet.ts).

Rules:
- the snippet is one contiguous slice of the stored chunk text (verbatim);
- blocks = fenced code blocks (whole) and blank-line separated paragraphs;
- each block gets a BM25-style score from the query terms; the best block is the
  window, whole neighbour blocks join while the byte budget allows;
- a fence comes back whole up to code_max_bytes; bigger fences return the best
  run of whole lines plus a "[lines a-b of N]" marker;
- prose blocks over max_bytes return a line window grown from the best line.
"""
from __future__ import annotations

import math

from .textutil import utf8_len

K1 = 1.2
B = 0.75
MAX_POS = 4096


def _is_alnum(ch: str) -> bool:
    return ch.isalnum()


def _is_upper(ch: str) -> bool:
    return "A" <= ch <= "Z"


def _is_lower_or_digit(ch: str) -> bool:
    return ("a" <= ch <= "z") or ("0" <= ch <= "9")


def ident_parts(w: str) -> list[str]:
    """Split an identifier at non-alnum chars and at lower->Upper (camelCase)."""
    parts: list[str] = []
    cur = ""
    for i, c in enumerate(w):
        if not _is_alnum(c):
            if cur:
                parts.append(cur)
            cur = ""
            continue
        if cur and _is_upper(c) and _is_lower_or_digit(w[i - 1]):
            parts.append(cur)
            cur = ""
        cur += c
    if cur:
        parts.append(cur)
    return parts


def snippet_terms(words: list[str]) -> list[tuple[str, float, bool]]:
    """Query words -> weighted terms: whole symbol 2, its parts 1, plain word 1."""
    out: dict[str, tuple[float, bool]] = {}
    order: list[str] = []

    def add(text: str, weight: float, symbol: bool) -> None:
        if not text:
            return
        prev = out.get(text)
        if prev is None:
            out[text] = (weight, symbol)
            order.append(text)
        elif prev[0] < weight:
            out[text] = (weight, symbol)

    for raw in words:
        a, b = 0, len(raw)
        while a < b and not _is_alnum(raw[a]):
            a += 1
        while b > a and not _is_alnum(raw[b - 1]):
            b -= 1
        w = raw[a:b]
        if not w:
            continue
        parts = ident_parts(w)
        if len(parts) > 1:
            add(w.lower(), 2.0, True)
            for p in parts:
                if len(p) >= 2:
                    add(p.lower(), 1.0, False)
        else:
            add(w.lower(), 1.0, False)
    return [(t, out[t][0], out[t][1]) for t in order]


def _fence_of(line: str) -> str:
    p = 0
    while p < min(3, len(line)) and line[p] == " ":
        p += 1
    if p + 2 >= len(line):
        return ""
    c = line[p]
    if c in "`~" and line[p + 1] == c and line[p + 2] == c:
        return line[p:p + 3]
    return ""


def build_snippet(row: str, words: list[str], max_bytes: int = 800,
                  code_max_bytes: int = 2048) -> str:
    if not row:
        return ""
    code_cap = max(max_bytes, code_max_bytes)
    lines = row.split("\n")
    L = len(lines)
    cb = [0] * L          # byte offset of line start
    lb = [0] * L          # byte length of line
    acc = 0
    for i, ln in enumerate(lines):
        cb[i] = acc
        lb[i] = utf8_len(ln)
        acc += lb[i] + 1

    def range_bytes(i: int, j: int) -> int:
        return cb[j] + lb[j] - cb[i]

    def slice_lines(i: int, j: int) -> str:
        return "\n".join(lines[i:j + 1])

    # ---- blocks ----
    blocks: list[tuple[int, int, bool]] = []
    fence_close: dict[int, int] = {}
    i = 0
    while i < L:
        f = _fence_of(lines[i])
        if f:
            j = i + 1
            while j < L and _fence_of(lines[j]) != f:
                j += 1
            closed = j < L
            fence_close[len(blocks)] = j if closed else -1
            blocks.append((i, j if closed else L - 1, True))
            i = (j if closed else L - 1) + 1
            continue
        if not lines[i].strip():
            i += 1
            continue
        j = i
        while j + 1 < L and lines[j + 1].strip() and not _fence_of(lines[j + 1]):
            j += 1
        blocks.append((i, j, False))
        i = j + 1
    if not blocks:
        return _clip_line(row, 0, len(row), 0, max_bytes)

    # ---- term positions ----
    low = row.lower()
    terms = snippet_terms(words)

    def find(text: str) -> list[int]:
        out: list[int] = []
        if not text:
            return out
        p = low.find(text)
        while p >= 0 and len(out) < MAX_POS:
            prev = " " if p == 0 else row[p - 1]
            if not _is_alnum(prev) or (_is_lower_or_digit(prev) and _is_upper(row[p])):
                out.append(p)
            p = low.find(text, p + 1)
        return out

    pos = [find(t[0]) for t in terms]
    # typo / partial fallback: 5+ char terms match by their first max(4, len-2) chars
    if terms and all(not p for p in pos):
        terms = [(t[0][:max(4, len(t[0]) - 2)], t[1], t[2]) for t in terms if len(t[0]) >= 5]
        pos = [find(t[0]) for t in terms]

    N = len(blocks)
    blen = [range_bytes(a, b) for a, b, _ in blocks]
    avg = (sum(blen) / N) if N else 1.0

    def count(ti: int, a: int, b: int) -> int:
        return sum(1 for p in pos[ti] if a <= p < b)

    tf = [[count(ti, cb[a], cb[b] + lb[b]) for ti in range(len(terms))] for a, b, _ in blocks]
    idf: list[float] = []
    for ti in range(len(terms)):
        df = sum(1 for k in range(N) if tf[k][ti] > 0)
        idf.append(math.log(1 + (N - df + 0.5) / (df + 0.5)))

    def weight(ti: int, code: bool) -> float:
        w, sym = terms[ti][1], terms[ti][2]
        return w * (2.0 if (sym and code) else 1.0) * idf[ti]

    def block_score(k: int) -> float:
        a, b, code = blocks[k]
        s = 0.0
        for ti in range(len(terms)):
            f = tf[k][ti]
            if f <= 0:
                continue
            norm = 1 - B + B * (blen[k] / avg if avg else 1.0)
            s += weight(ti, code) * (f * (K1 + 1)) / (f + K1 * norm)
        return s

    scores = [block_score(k) for k in range(N)]
    best = max(range(N), key=lambda k: (scores[k], -k))

    def line_score(i: int) -> float:
        a, b = cb[i], cb[i] + lb[i]
        s = 0.0
        for ti in range(len(terms)):
            if count(ti, a, b) > 0:
                s += weight(ti, blocks[best][2])
        return s

    def line_window(a: int, b: int, budget: int):
        top, anchor = -1.0, a
        for i in range(a, b + 1):
            s = line_score(i)
            if s > top:
                top, anchor = s, i
        if lb[anchor] > budget:
            return None
        i = j = anchor
        while True:
            up = i > a and range_bytes(i - 1, j) <= budget
            down = j < b and range_bytes(i, j + 1) <= budget
            if not up and not down:
                break
            if up and down:
                if line_score(i - 1) > line_score(j + 1):
                    i -= 1
                else:
                    j += 1
            elif up:
                i -= 1
            else:
                j += 1
        return i, j

    def grow(k: int) -> str:
        a = b = k
        code = blocks[k][2]
        while True:
            up = a > 0 and range_bytes(blocks[a - 1][0], blocks[b][1]) <= (code_cap if (code or blocks[a - 1][2]) else max_bytes)
            down = b < N - 1 and range_bytes(blocks[a][0], blocks[b + 1][1]) <= (code_cap if (code or blocks[b + 1][2]) else max_bytes)
            if not up and not down:
                break
            if up and down:
                if scores[a - 1] > scores[b + 1]:
                    a -= 1
                else:
                    b += 1
            elif up:
                a -= 1
            else:
                b += 1
            code = code or blocks[a][2] or blocks[b][2]
        return slice_lines(blocks[a][0], blocks[b][1])

    a, b, code = blocks[best]
    if code:
        if blen[best] <= code_cap:
            return grow(best)
        close = fence_close.get(best, -1)
        inner_a = a + 1
        inner_b = (close - 1) if close >= 0 else b
        total = inner_b - inner_a + 1
        if total <= 0:
            return slice_lines(a, b)[:code_cap]
        open_text = lines[a]
        close_text = lines[close] if close >= 0 else _fence_of(lines[a])
        marker = f"\n[lines {total}-{total} of {total}]"
        budget = code_cap - utf8_len(open_text) - 2 - utf8_len(close_text) - utf8_len(marker)
        win = line_window(inner_a, inner_b, budget)
        if win is None:
            anchor = max(range(inner_a, inner_b + 1), key=lambda i: line_score(i))
            return "\n".join([open_text, _clip_line(lines[anchor], 0, len(lines[anchor]), 0, max(0, budget)), close_text]) + marker
        i, j = win
        return f"{open_text}\n{slice_lines(i, j)}\n{close_text}\n[lines {i - inner_a + 1}-{j - inner_a + 1} of {total}]"

    if blen[best] <= max_bytes:
        return grow(best)
    win = line_window(a, b, max_bytes)
    if win is not None:
        return slice_lines(win[0], win[1])
    anchor = max(range(a, b + 1), key=lambda i: line_score(i))
    return _clip_line(lines[anchor], 0, len(lines[anchor]), 0, max_bytes)


def _clip_line(row: str, s: int, e: int, hit: int, budget: int) -> str:
    """Cut [s, e) to budget bytes on code point boundaries (space-aware at the end)."""
    if budget <= 0:
        return ""
    start = s
    if hit > s:
        start = max(s, hit - (budget >> 2))
    seg = row[start:e]
    if utf8_len(seg) <= budget:
        return seg
    used = 0
    end = 0
    for idx, ch in enumerate(seg):
        n = utf8_len(ch)
        if used + n > budget:
            break
        used += n
        end = idx + 1
    cut = seg[:end]
    sp = cut.rfind(" ")
    if sp > 0 and sp >= len(cut) // 2:
        cut = cut[:sp]
    return cut
