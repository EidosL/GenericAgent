"""Opt-in caller-owned file snapshots. No implicit model/history cache."""
import difflib
import hashlib
import os
from pathlib import Path

LIMIT = 256000

def _stamp(s):
    return (s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns, s.st_ctime_ns)

def _version(path, raw):
    return {'path': os.path.normcase(str(Path(path).resolve())),
            'sha256': hashlib.sha256(raw).hexdigest(), 'bytes': len(raw), 'encoding': 'utf-8'}

def version_read(path, mode='full', baseline=None, max_output=15000):
    """Caller supplies {version,text}; never infers possession from a disk cache.

    Stat checks detect ordinary mutation/replacement, not an atomic FS snapshot.
    Limits apply before decoding/diffing; oversized output fails closed.
    """
    recovery = 'Read again with version_mode=full; use bounded legacy/code_run reads for files exceeding limits. Never merge versions.'
    def fail(reason):
        return {'status': 'error', 'kind': reason, 'complete': False, 'recovery': recovery}
    if mode not in ('full', 'refresh'):
        return fail('invalid_mode')
    try:
        with open(path, 'rb') as f:
            before = os.fstat(f.fileno())
            if before.st_size > LIMIT: return fail('file_too_large')
            raw = f.read(LIMIT + 1)
            after = os.fstat(f.fileno())
        if len(raw) > LIMIT: return fail('file_too_large')
        # Windows stat(path) and fstat(handle) can expose different ctime
        # semantics. Keep ctime for same-interface checks only; compare identity,
        # size and mtime across interfaces. This is detection, not atomicity.
        if (_stamp(before) != _stamp(after)
                or _stamp(after)[:4] != _stamp(os.stat(path))[:4]
                or len(raw) != after.st_size):
            return fail('changed_during_read')
        text = raw.decode('utf-8', errors='strict')
    except FileNotFoundError: return fail('deleted_or_missing')
    except UnicodeDecodeError: return fail('encoding_not_utf8')
    except OSError as e: return fail('io_error:' + type(e).__name__)
    ver = _version(path, raw)
    result = {'status': 'success', 'kind': 'full', 'complete': True, 'version': ver,
              'consistency': 'stat-checked, NOT atomic snapshot', 'text': text,
              'baseline_policy': 'Retain exact complete text and version explicitly; absent/cropped history requires full recovery.'}
    valid = False
    if mode == 'refresh' and isinstance(baseline, dict):
        old = baseline.get('text')
        if isinstance(old, str) and len(old) <= LIMIT:
            try:
                oldraw = old.encode('utf-8')
                valid = len(oldraw) <= LIMIT and baseline.get('version') == _version(path, oldraw)
            except UnicodeEncodeError: pass
        if valid:
            if baseline['version'] == ver:
                result.pop('text'); result.update(kind='unchanged', base_version=ver)
            else:
                # Bound quadratic SequenceMatcher work as well as input bytes.
                a, b = old.splitlines(keepends=True), text.splitlines(keepends=True)
                if len(a) * len(b) <= 1000000 and old.endswith('\n') and text.endswith('\n'):
                    patch = ''.join(difflib.unified_diff(a, b, fromfile='baseline', tofile='current'))
                    if len(patch) < len(text):
                        result.pop('text'); result.update(kind='diff', base_version=baseline['version'], diff=patch)
        else:
            result['fallback'] = 'baseline_missing_or_invalid'
    elif mode == 'refresh': result['fallback'] = 'baseline_missing_or_invalid'
    # Do not return a clipped snapshot or claim baseline completeness after clipping.
    import json
    if len(json.dumps(result, ensure_ascii=False)) > max_output:
        return fail('output_budget_exceeded')
    return result
