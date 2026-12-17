"""Explicit structural selection; no hidden history, inference, or execution.

Whole-file parsing is capped at 2 MiB. Output is budgeted atomically, never
clipped. Version checks detect ordinary mutation, not atomic FS snapshots.
"""
import hashlib
import json
import os
import re
import stat
from pathlib import Path

MAX_BYTES = 2 * 1024 * 1024


def line_preview(text, limit=1200):
    """Complete lines only; an oversized first line deliberately yields no body."""
    if len(text) <= limit:
        return text
    end = text.rfind('\n', 0, limit)
    return text[:end + 1] if end >= 0 else ''


def _stamp(s):
    return s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns, s.st_ctime_ns


def _integer(value, low, high):
    if type(value) is not int or not low <= value <= high:
        raise ValueError('integer outside allowed range')
    return value


def selective_read(path, selection, expected_version=None, max_output=15000):
    """JSON Pointer, line window, paragraphs or Markdown sections.

    seen is caller-owned inclusive line ranges from THIS version only. It is
    never inferred from a cache. Structural units are resent whole if partly
    seen; raw lines may be split into new spans. Completeness is selection-only,
    not a guarantee that task dependencies have been supplied.
    """
    def fail(kind, **extra):
        return dict(status='error', kind=kind, complete=False,
                    recovery='Choose a smaller selection or explicitly raise the budget; '
                             'on version mismatch discard seen ranges and reread. '
                             'Use legacy/code_run streaming for files over 2 MiB.', **extra)
    try:
        if not isinstance(selection, dict):
            return fail('invalid_selection')
        max_output = _integer(max_output, 256, 1000000)
        with open(path, 'rb') as f:
            before = os.fstat(f.fileno())
            if not stat.S_ISREG(before.st_mode):
                return fail('not_regular_file')
            if before.st_size > MAX_BYTES:
                return fail('file_too_large')
            raw = f.read(MAX_BYTES + 1)
            after = os.fstat(f.fileno())
        if len(raw) > MAX_BYTES:
            return fail('file_too_large')
        # Windows path stat and handle stat can disagree on creation time.
        # Keep full handle-before/after check; path identity/mtime/size suffice here.
        if _stamp(before) != _stamp(after) or _stamp(after)[:4] != _stamp(os.stat(path))[:4]:
            return fail('file_changed_during_read')
        text = raw.decode('utf-8')
        version = dict(path=os.path.normcase(str(Path(path).resolve())),
                       sha256=hashlib.sha256(raw).hexdigest(), bytes=len(raw), encoding='utf-8')
        if expected_version is not None and expected_version != version:
            return fail('version_mismatch', version=version)
        kind = selection.get('kind')
        seen = selection.get('seen', [])
        if not isinstance(seen, list) or len(seen) > 1024:
            return fail('invalid_seen')
        if seen and expected_version is None:
            return fail('seen_requires_version')
        result = dict(status='success', kind=kind, version=version,
                      complete=False, selection_complete=True)
        if kind == 'json':
            if seen:
                return fail('json_seen_not_supported')
            pointer = selection.get('pointer', '')
            if not isinstance(pointer, str) or (pointer and not pointer.startswith('/')):
                return fail('invalid_pointer')
            value = json.loads(text)
            for token in pointer.split('/')[1:]:
                if re.search(r'~(?![01])', token):
                    return fail('invalid_pointer')
                token = token.replace('~1', '/').replace('~0', '~')
                if isinstance(value, list):
                    if not re.fullmatch(r'0|[1-9][0-9]*', token):
                        return fail('invalid_array_index')
                    value = value[int(token)]
                elif isinstance(value, dict):
                    value = value[token]
                else:
                    return fail('pointer_not_container')
            result.update(pointer=pointer, selected=value,
                          scope='Exact JSON subtree; siblings and external references omitted.')
        elif kind in ('lines', 'paragraph', 'section'):
            lines = text.splitlines(keepends=True)
            n = len(lines)
            if not n:
                return fail('empty_file')
            for span in seen:
                if not isinstance(span, list) or len(span) != 2:
                    return fail('invalid_seen')
                _integer(span[0], 1, n); _integer(span[1], span[0], n)
            # Paragraphs respect fenced code blocks, even with blank lines inside.
            units, headings = [], []
            begin, fence = None, None
            for i, line in enumerate(lines, 1):
                stripped = line.strip()
                marker = re.match(r'^\s{0,3}(`{3,}|~{3,})', line)
                if fence is None and re.match(r'^#{1,6}\s+', line):
                    headings.append(dict(line=i, text=line.rstrip('\r\n')))
                if marker:
                    m = marker.group(1)
                    if fence is None:
                        fence = m
                    elif m[0] == fence[0] and len(m) >= len(fence) and not stripped[len(m):].strip():
                        fence = None
                if stripped or fence is not None:
                    if begin is None:
                        begin = i
                elif begin is not None:
                    units.append((begin, i - 1)); begin = None
            if begin is not None:
                units.append((begin, n))
            if kind == 'lines':
                start = _integer(selection.get('start', 1), 1, n)
                end = _integer(selection.get('end', min(n, start + 39)), start, n)
                requested = [(start, end)]
            else:
                target = _integer(selection.get('line', 1), 1, n)
                radius = _integer(selection.get('radius', 0), 0, 100)
                if kind == 'section':
                    starts = [h['line'] for h in headings]
                    if not starts or starts[0] != 1:
                        starts.insert(0, 1)
                    # Peer heading chunks, not an inferred dependency graph.
                    units = [(s, starts[j+1]-1 if j+1 < len(starts) else n) for j,s in enumerate(starts)]
                if not units:
                    return fail('no_structural_units')
                at = min(range(len(units)), key=lambda j: 0 if units[j][0] <= target <= units[j][1] else min(abs(target-units[j][0]), abs(target-units[j][1])))
                requested = units[max(0, at-radius):at+radius+1]
            new = []
            for a, b in requested:
                if kind != 'lines':
                    # Only omit if union of prior spans covers the entire unit.
                    cursor = a
                    for x,y in sorted(seen):
                        if x <= cursor <= y:
                            cursor = y+1
                    if cursor <= b:
                        new.append((a,b))
                else:
                    spans = [(a,b)]
                    for x,y in seen:
                        spans = [(lo,hi) for c,d in spans for lo,hi in ((c,min(d,x-1)),(max(c,y+1),d)) if lo <= hi]
                    new.extend(spans)
            # Return a short heading path around the first requested line, not the whole TOC.
            ancestry = []
            for h in headings:
                if h['line'] > requested[0][0]:
                    break
                level = len(h['text']) - len(h['text'].lstrip('#'))
                ancestry = [x for x in ancestry if x[0] < level] + [(level,h)]
            result.update(total_lines=n, requested_ranges=[list(x) for x in requested],
                          ranges=[list(x) for x in new], headings=[h for _,h in ancestry],
                          blocks=[dict(start=a,end=b,text=''.join(lines[a-1:b])) for a,b in new],
                          scope='Only requested units; dependencies outside these ranges are not included.')
        else:
            return fail('invalid_kind')
        result['next'] = ('Expand radius around the same line, widen start/end, or select a parent JSON pointer; '
                          'pass version as expected_version and accumulated ranges as seen for line deduplication. '
                          'Do not jump to full file unless needed.')
        needed = len(json.dumps(result, ensure_ascii=False))
        if needed > max_output:
            return fail('output_budget_exceeded', required_output_chars=needed, version=version)
        return result
    except (OSError, UnicodeError, ValueError, TypeError, KeyError, IndexError, RecursionError) as exc:
        return fail('selection_failed', error=str(exc)[:300])
