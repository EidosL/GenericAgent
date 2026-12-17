"""Explicit regular-file paging only. No code execution, approval or polling.
Deadline is cooperative between bounded local reads, not an OS I/O interrupt.
Stat consistency is best effort, not an atomic or adversary-proof snapshot.
"""
import hashlib
import json
import time
from delivery_byte_pages import _read_raw_page


def collect_file(path, *, page_bytes=4096, max_steps=64, max_read_bytes=256000,
                 max_output_chars=15000, timeout_seconds=5):
    steps = read_bytes = offset = 0
    version = None
    start = time.monotonic()

    def finish(kind, **extra):
        result = dict(status='success' if kind == 'complete' else 'error',
                      complete=kind == 'complete', kind=kind,
                      steps=steps, bytes_read=read_bytes, next_offset=offset,
                      version=version, elapsed_seconds=time.monotonic()-start,
                      consistency='best-effort stat checks; not atomic', **extra)
        if kind != 'complete':
            result['recovery'] = ('No partial aggregate returned. Correct the error/budget and restart at 0; '
                                  'or explicitly read pages retaining their versions. EOF is not process success.')
        if (type(max_output_chars) is int and max_output_chars >= 512 and
                len(json.dumps(result, ensure_ascii=False)) > max_output_chars):
            return dict(status='error', complete=False, kind='output_budget',
                        cause=kind, steps=steps, bytes_read=read_bytes,
                        recovery='No aggregate returned. Increase output budget and restart at 0.')
        return result

    if (any(type(x) is not int or x <= 0 for x in
            (page_bytes, max_steps, max_read_bytes, max_output_chars)) or
            page_bytes > 65536 or max_steps > 1024 or max_read_bytes > 4_000_000 or
            not 512 <= max_output_chars <= 4_000_000 or
            type(timeout_seconds) not in (int, float) or not 0 < timeout_seconds <= 30):
        return finish('invalid_limits')
    chunks = []
    try:
        while True:
            if time.monotonic()-start >= timeout_seconds:
                return finish('timeout')
            if steps >= max_steps:
                return finish('step_budget')
            remaining = max_read_bytes-read_bytes
            if remaining <= 0:
                return finish('read_budget')
            budget = min(page_bytes, remaining)
            steps += 1
            page = _read_raw_page(path, offset=offset, budget=budget,
                                  expected_version=version)
            if page.get('status') != 'ok':
                return finish(page.get('status', 'invalid_page'))
            data = page.get('data')
            if type(data) is not bytes:
                return finish('invalid_page')
            read_bytes += len(data)
            if time.monotonic()-start >= timeout_seconds:
                return finish('timeout')
            if (len(data) > budget or page.get('offset') != offset or
                    page.get('next_offset') != offset+len(data) or
                    page.get('bytes_read') != len(data)):
                return finish('invalid_page')
            current = page.get('version')
            if not isinstance(current, dict) or type(current.get('size')) is not int:
                return finish('invalid_page')
            if version is not None and current != version:
                return finish('version_mismatch')
            version = current
            if offset+len(data) > current['size']:
                return finish('invalid_page')
            if not data and not page.get('eof'):
                return finish('no_progress')
            chunks.append(data)
            offset += len(data)
            if page.get('eof'):
                if offset != current['size']:
                    return finish('invalid_terminal')
                break
        # Recheck the path after the final page, without rereading its bytes.
        from delivery_byte_pages import _version
        import os
        if _version(os.stat(path)) != version:
            return finish('version_mismatch')
        data = b''.join(chunks)
        try:
            text = data.decode('utf-8', errors='strict')
            encoding = 'utf-8'
        except UnicodeDecodeError:
            import base64
            text = base64.b64encode(data).decode('ascii')
            encoding = 'base64'
        result = finish('complete', data=text, encoding=encoding,
                        sha256=hashlib.sha256(data).hexdigest())
        # Budget covers JSON result, not external tool-protocol framing.
        if len(json.dumps(result, ensure_ascii=False)) > max_output_chars:
            return finish('output_budget')
        if time.monotonic()-start >= timeout_seconds:
            return finish('timeout')
        return result
    except (OSError, ValueError, TypeError) as exc:
        return finish('source_error', error_type=type(exc).__name__)
