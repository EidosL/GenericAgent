"""Experimental opt-in byte paging; no cache, archive copy or default integration.

Read existing files (including OutputArchive paths) using bounded code_run calls.
Stat tokens detect ordinary changes, not adversarial rewrites or atomic snapshots.
Legacy base64 is authoritative; opt-in single representations are also lossless.
Compact favors readable UTF-8, not minimum JSON size; base64 avoids escape growth.
"""
import base64
import os
import stat

MAX_BYTES = 65536


def _version(info):
    # Windows fstat/stat may expose different ctime semantics (change vs birth).
    # Compare only fields with consistent meaning across both APIs.
    return dict(device=info.st_dev, inode=info.st_ino, size=info.st_size,
                mtime_ns=info.st_mtime_ns)


def _read_raw_page(path, *, offset=0, budget=8192, expected_version=None):
    """Internal bounded bytes with shared stat checks; never a JSON tool result."""
    if type(offset) is not int or offset < 0:
        raise ValueError('offset must be a nonnegative integer')
    if type(budget) is not int or not 1 <= budget <= MAX_BYTES:
        raise ValueError('budget must be an integer in 1..65536')
    with open(path, 'rb', buffering=0) as stream:
        before = os.fstat(stream.fileno())
        if not stat.S_ISREG(before.st_mode):
            raise ValueError('regular files only')
        version = _version(before)
        if expected_version is not None and version != expected_version:
            return dict(status='version_mismatch', version=version, restart_required=True)
        stream.seek(offset)
        data = stream.read(min(budget, max(0, before.st_size - offset)))
        after = _version(os.fstat(stream.fileno()))
        current = _version(os.stat(path))
    if after != version or current != version:
        return dict(status='changed_during_read', version=current, restart_required=True)
    if not data and offset < before.st_size:
        raise OSError('read made no progress before expected EOF')
    next_offset = offset + len(data)
    result = dict(status='ok', version=version, offset=offset,
                  next_offset=next_offset, bytes_read=len(data), budget=budget,
                  eof=next_offset >= before.st_size,
                  stopped_by_budget=next_offset < before.st_size and len(data) == budget,
                  consistency='best-effort stat check; not an atomic snapshot')
    result['data'] = data
    return result


def read_bytes_page(path, *, offset=0, budget=8192, expected_version=None,
                    representation='legacy'):
    """Lossless JSON page; budget bounds raw bytes, not encoded output size.

    Pass version to continue. Detected changes discard data; OSError propagates.
    Legacy returns both forms; compact uses strict UTF-8 or base64, never replacement.
    """
    if representation not in ('legacy', 'compact', 'base64'):
        raise ValueError('representation must be legacy, compact or base64')
    result = _read_raw_page(path, offset=offset, budget=budget,
                            expected_version=expected_version)
    if result['status'] != 'ok':
        return result
    data = result.pop('data')
    text = None
    if representation != 'base64':
        try:
            text = data.decode('utf-8', errors='strict')
        except UnicodeDecodeError:
            pass
    if representation == 'legacy':
        result.update(data_base64=base64.b64encode(data).decode('ascii'), text=text)
    elif representation == 'compact' and text is not None:
        result.update(encoding='utf-8', data=text)
    else:
        result.update(encoding='base64', data=base64.b64encode(data).decode('ascii'))
    return result
