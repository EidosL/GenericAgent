"""Retain exactly the text needed by code_run's two smart_format views.

The live callback still receives every line. Nonpositive maxlen preserves the
original unbounded behavior (including smart_format's unusual zero slicing).
"""
import os
import stat
import threading
import time
from collections import OrderedDict

OMIT = '\n\n[omitted long output]\n\n'
RETENTION_DAYS = 7
_SCAN_INTERVAL = 3600
_scan_lock = threading.Lock()
_scan_times = OrderedDict()  # bounded, per-directory throttle; no background worker


def _lock_archive(fd):
    """Nonblocking process lock, released by closing fd (also after a crash)."""
    if os.name == 'nt':
        import msvcrt
        os.lseek(fd, 0, os.SEEK_SET)
        msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
    else:
        import fcntl
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)


def _plain_file(info):
    return (stat.S_ISREG(info.st_mode) and info.st_nlink == 1
            and not getattr(info, 'st_file_attributes', 0)
            & getattr(stat, 'FILE_ATTRIBUTE_REPARSE_POINT', 0))


def _cleanup_if_due(directory):
    key = os.path.normcase(os.path.abspath(os.fspath(directory)))
    with _scan_lock:
        now = time.monotonic()
        previous = _scan_times.get(key)
        if previous is not None and now - previous < _SCAN_INTERVAL:
            return dict(performed=False)
        report = cleanup_output_archives(directory)
        _scan_times[key] = now
        _scan_times.move_to_end(key)
        if len(_scan_times) > 128:
            _scan_times.popitem(last=False)
        return report


def _remove_expired(entry, cutoff, report):
    if not entry.name.startswith('code-') or not entry.name.endswith('.log'):
        return
    # Windows DirEntry.stat caches zero inode/link counts; use a real stat.
    info = os.stat(entry.path, follow_symlinks=False)
    if not _plain_file(info) or info.st_mtime > cutoff:
        return
    fd = os.open(entry.path, os.O_RDWR | getattr(os, 'O_NOFOLLOW', 0))
    try:
        current = os.fstat(fd)
        if (not _plain_file(current) or current.st_mtime > cutoff
                or (current.st_dev, current.st_ino) != (info.st_dev, info.st_ino)):
            return
        try:
            _lock_archive(fd)
        except OSError:
            report['skipped_active'] += 1
            return
        # The writer may have finished (and refreshed mtime) during lock handoff.
        current = os.fstat(fd)
        if not _plain_file(current) or current.st_mtime > cutoff:
            return
        # Published names are unique and never reopened for writing by GA.
        # Windows requires closing before unlink; POSIX retains the lock.
        if os.name == 'nt':
            os.close(fd)
            fd = None
        os.unlink(entry.path)
        report['deleted_files'] += 1
        report['deleted_bytes'] += current.st_size
    finally:
        if fd is not None:
            os.close(fd)


def cleanup_output_archives(directory, *, now=None):
    """Delete expired raw logs only. No recursion, links, model or worker thread.

    Safe to call explicitly while GA is idle; automatic calls are throttled.
    Legacy archives from before locking was introduced must not still be active.
    """
    report = dict(performed=True, deleted_files=0, deleted_bytes=0,
                  skipped_active=0, error_count=0, first_error=None)

    def record(error):
        report['error_count'] += 1
        if report['first_error'] is None:
            report['first_error'] = str(error)

    root = os.path.abspath(os.path.join(directory, '.ga-output'))
    cutoff = (time.time() if now is None else now) - RETENTION_DAYS * 86400
    try:
        info = os.lstat(root)
        if (not stat.S_ISDIR(info.st_mode)
                or getattr(info, 'st_file_attributes', 0)
                & getattr(stat, 'FILE_ATTRIBUTE_REPARSE_POINT', 0)):
            raise OSError('refusing non-directory or linked .ga-output')
        with os.scandir(root) as entries:
            for entry in entries:
                try:
                    _remove_expired(entry, cutoff, report)
                except FileNotFoundError:
                    pass  # concurrent cleanup already reclaimed this file
                except OSError as exc:
                    record(exc)
    except FileNotFoundError:
        pass
    except OSError as exc:
        record(exc)
    return report


class OutputCapture:
    def __init__(self, maxlen):
        limit = max(600, maxlen)
        self._head_limit = limit // 2 + len(OMIT)
        self._tail_limit = (limit + 1) // 2 + len(OMIT)
        self._head = self._tail = ''
        self._parts = [] if maxlen <= 0 else None
        self._length = 0
        self._lock = threading.Lock()

    def append(self, text):
        with self._lock:
            self._length += len(text)
            if self._parts is not None:
                self._parts.append(text)
                return
            remaining = self._head_limit - len(self._head)
            if remaining > 0:
                self._head += text[:remaining]
            self._tail = (self._tail + text)[-self._tail_limit:]

    @property
    def stored_chars(self):
        with self._lock:
            return (sum(map(len, self._parts)) if self._parts is not None
                    else len(self._head) + len(self._tail))

    def is_truncated(self, limit, omit=OMIT):
        with self._lock:
            return self._length >= limit + len(omit) * 2

    def format(self, limit, omit=OMIT):
        return self.formats(limit, omit=omit)[0]

    def formats(self, *limits, omit=OMIT):
        """Freeze every view under one lock, even if a reader is still alive."""
        with self._lock:
            text = ''.join(self._parts) if self._parts is not None else None
            def view(limit):
                if text is not None:
                    if len(text) < limit + len(omit) * 2:
                        return text
                    return f'{text[:limit//2]}{omit}{text[-limit//2:]}'
                if self._length < limit + len(omit) * 2:
                    missing = self._length - len(self._head)
                    return self._head + (self._tail[-missing:] if missing > 0 else '')
                return self._head[:limit//2] + omit + self._tail[-limit//2:]
            return tuple(view(limit) for limit in limits)


class OutputArchive:
    """One local, lossless copy of the merged child pipe; never buffers all output.

    finish() closes and freezes the archive. EOF means the pipe was drained, not
    that the child succeeded. Parent-generated timeout/stop notes are not bytes
    emitted by the child and therefore are not inserted into this raw file.
    """
    def __init__(self, directory):
        import hashlib
        import os
        import tempfile
        self._lock = threading.Lock()
        self._file = None
        self._path = None
        self._error = None
        self._eof = False
        self._bytes = 0
        self._hash = hashlib.sha256()
        self._result = None
        self._expires_at = None
        self._cleanup = dict(performed=False)
        try:
            self._cleanup = _cleanup_if_due(directory)
            directory = os.path.abspath(os.path.join(directory, '.ga-output'))
            os.makedirs(directory, exist_ok=True)
            self._file = tempfile.NamedTemporaryFile(
                mode='wb', prefix='code-', suffix='.log', dir=directory,
                delete=False, buffering=65536)
            self._path = self._file.name
            _lock_archive(self._file.fileno())
        except Exception as exc:
            self._error = f'archive create failed: {exc}'

    def append(self, data):
        with self._lock:
            if self._result is not None or self._error:
                return
            try:
                if self._file.write(data) != len(data):
                    raise OSError('short archive write')
                self._hash.update(data)
                self._bytes += len(data)
            except Exception as exc:
                self._error = f'archive write failed: {exc}'

    def mark_eof(self):
        with self._lock:
            self._eof = True

    def fail(self, error):
        with self._lock:
            if self._result is None and not self._error:
                self._error = f'pipe reader failed: {error}'

    def finish(self):
        """Return stable metadata, including explicit missing-EOF / I/O failures."""
        with self._lock:
            if self._result is not None:
                return dict(self._result)
            if self._file is not None:
                try:
                    self._file.flush()
                    # Start the seven-day clock at finish, including empty logs.
                    # Touch while still locked so cleanup cannot see stale mtime.
                    os.utime(self._path, None)
                    self._expires_at = os.stat(self._path).st_mtime + RETENTION_DAYS * 86400
                except Exception as exc:
                    self._error = self._error or f'archive finalize failed: {exc}'
                finally:
                    try:
                        self._file.close()  # closes fd and releases process lock
                    except Exception as exc:
                        self._error = self._error or f'archive close failed: {exc}'
            if not self._eof:
                self._error = self._error or 'pipe EOF not reached; archive may be partial'
            complete = self._error is None and self._eof
            hint = ('Raw merged stdout/stderr bytes; UTF-8: file_read(path, start, count). '
                    'For keyword search, long lines, or other encodings use code_run '
                    'to stream/search/decode this path; do not load the whole file. '
                    'Parent timeout/stop notes remain in stdout, not in this raw file. '
                    'Retention: 7 days after finish (expires_at is Unix seconds); '
                    'expired raw files are deleted on a later cleanup. '
                    'Save important evidence elsewhere before expiry. '
                    'Automatic cleanup runs on archive creation, at most hourly per '
                    'directory/process; idle directories wait for reuse.')
            if self._cleanup.get('error_count'):
                hint += ' WARNING: archive cleanup failed; see cleanup.first_error.'
            if not complete:
                hint = 'WARNING: raw output NOT fully archived: ' + str(self._error) + '. ' + hint
            self._result = dict(path=self._path, complete=complete, eof=self._eof,
                                bytes=self._bytes,
                                sha256=self._hash.hexdigest() if complete else None,
                                error=self._error, read_hint=hint,
                                retention_days=RETENTION_DAYS,
                                expires_at=self._expires_at, cleanup=dict(self._cleanup))
            return dict(self._result)
