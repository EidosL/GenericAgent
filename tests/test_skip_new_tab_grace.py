# -*- coding: utf-8 -*-
"""Offline verification for skipNewTabGrace fast-path wiring (audit item a/b/c).

Covers:
  (a) TMWD local WS path: payload omits skipNewTabGrace by default, includes it
      (True) when skip_new_tab_grace=True is passed.
  (b) TMWD remote path: client-side _remote_cmd payload propagation, and the
      real /link HTTP server (wsgiref ThreadingMixIn) propagating
      skipNewTabGrace -> execute_js(skip_new_tab_grace=...).
  (c) simphtml: helper duck-typing fallback; _wej_baseline / _wej_visible_settle /
      get_temp_texts / get_main_block all route through the helper (skip=True);
      execute_js_rich user-script RPC stays plain (no skip kwarg); full visible
      path (baseline -> user script -> settle) wiring.
  + static source assertions for the /link and remote-branch propagation lines.

No browser, no network beyond 127.0.0.1 loopback, no ga.py / memory / SOP changes.
Run:  python -m pytest tests/test_skip_new_tab_grace.py -q
  or  python tests/test_skip_new_tab_grace.py
"""
import io
import json
import os
import socket
import sys
import time
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import TMWebDriver  # noqa: E402
import simphtml  # noqa: E402

TMWD = TMWebDriver.TMWebDriver
Session = TMWebDriver.Session


def free_port_pair():
    """Return a base port P such that both P and P+1 are bindable."""
    for base in range(28900, 29900):
        try:
            s1 = socket.socket()
            s1.bind(('127.0.0.1', base))
            s1.close()
            s2 = socket.socket()
            s2.bind(('127.0.0.1', base + 1))
            s2.close()
            return base
        except OSError:
            continue
    raise RuntimeError('no free consecutive port pair found')


class FakeClient:
    """Stands in for the extension WS client: records payloads, answers sync."""

    def __init__(self, driver):
        self.driver = driver
        self.payloads = []

    def send_message(self, payload):
        if isinstance(payload, bytes):
            payload = payload.decode('utf-8')
        self.payloads.append(payload)
        d = json.loads(payload)
        self.driver._put_result(d['id'], {'success': True, 'data': 'ok'})


# ---------------------------------------------------------------- (a) local WS
def test_local_ws_payload_propagation():
    P = free_port_pair()
    drv = TMWD('127.0.0.1', P)
    assert not drv.is_remote, 'test requires local mode (port+1 must be free)'
    client = FakeClient(drv)
    sess = Session('fake-1', {'url': 'offline-test', 'type': 'ws'}, client)
    drv.sessions['fake-1'] = sess

    r1 = drv.execute_js('return 1', timeout=5, session_id='fake-1')
    assert r1.get('data') == 'ok', r1
    p1 = json.loads(client.payloads[-1])
    assert 'skipNewTabGrace' not in p1, 'default must NOT add the key: %r' % p1

    r2 = drv.execute_js('return 1', timeout=5, session_id='fake-1',
                        skip_new_tab_grace=True)
    assert r2.get('data') == 'ok', r2
    p2 = json.loads(client.payloads[-1])
    assert p2.get('skipNewTabGrace') is True, p2
    print('PASS (a) local ws payload: default omits key, skip=True adds key')


# ------------------------------------------------------- (b1) remote client cmd
def test_remote_client_cmd_propagation():
    P = free_port_pair()
    drv = TMWD('127.0.0.1', P)
    captured = []

    def fake_remote_cmd(cmd):
        captured.append(cmd)
        return {'r': {'success': True, 'data': 'ok'}}

    drv.is_remote = True
    drv.remote = 'http://127.0.0.1:%d/link' % (P + 1)
    drv._remote_cmd = fake_remote_cmd

    drv.execute_js('return 1', timeout=5, session_id='fake-1',
                   skip_new_tab_grace=True)
    assert captured[-1].get('cmd') == 'execute_js'
    assert captured[-1].get('skipNewTabGrace') is True, captured[-1]

    drv.execute_js('return 1', timeout=5, session_id='fake-1')
    assert 'skipNewTabGrace' not in captured[-1], captured[-1]
    print('PASS (b1) remote client: cmd carries skipNewTabGrace only when asked')


# ----------------------------------------------------- (b2) real /link server
def _post_link(url, body, tries=60):
    last = None
    for _ in range(tries):
        try:
            req = urllib.request.Request(
                url, data=json.dumps(body).encode('utf-8'),
                headers={'Content-Type': 'application/json'})
            return json.loads(urllib.request.urlopen(req, timeout=3).read().decode('utf-8'))
        except Exception as e:  # server not up yet
            last = e
            time.sleep(0.1)
    raise AssertionError('/link server never became ready: %r' % last)


def test_link_server_handler_propagation():
    P = free_port_pair()
    drv = TMWD('127.0.0.1', P)
    assert not drv.is_remote
    calls = []

    def fake_execute_js(code, timeout=15, session_id=None, allow_fallback=True,
                        skip_new_tab_grace=False):
        calls.append({'code': code, 'timeout': timeout, 'session_id': session_id,
                      'allow': allow_fallback, 'skip': skip_new_tab_grace})
        return {'success': True, 'data': 'srv-ok'}

    drv.execute_js = fake_execute_js
    url = 'http://127.0.0.1:%d/link' % (P + 1)

    resp = _post_link(url, {'cmd': 'execute_js', 'code': 'return 1',
                            'sessionId': 'fake-1', 'skipNewTabGrace': True})
    assert resp['r'].get('data') == 'srv-ok', resp
    assert calls[-1]['skip'] is True, calls[-1]
    assert calls[-1]['allow'] is True, calls[-1]

    resp2 = _post_link(url, {'cmd': 'execute_js', 'code': 'return 1',
                             'sessionId': 'fake-1'})
    assert resp2['r'].get('data') == 'srv-ok', resp2
    assert calls[-1]['skip'] is False, 'absent skipNewTabGrace must map to False'
    print('PASS (b2) /link server: skipNewTabGrace -> skip_new_tab_grace (True/False)')


# ------------------------------------------------------------- (c) simphtml
HTML = '<html><body><p>hi</p></body></html>'


class RecDriver:
    """Records every execute_js call (js text + kwargs) and replies per shape."""

    def __init__(self, vis=False):
        self.calls = []          # list of (js, kwargs)
        self.vis = vis

    def execute_js(self, js, skip_new_tab_grace=False, *args, **kwargs):
        # Explicit param so the helper's signature inspection recognizes it.
        # Recorded value: True = fast-path kwarg passed; False = plain/default.
        self.calls.append((js, skip_new_tab_grace))
        if '__h1' in js:  # _wej_baseline
            return {'data': {'__h1': HTML, '__vis': self.vis}}
        if '__wejTr' in js:  # settle / MEGA2 collect
            return {'data': {'__wejTr': [], '__wejH1': HTML,
                             '__settle': {'settled': True, 'waited_ms': 3,
                                          'mutations': 0}}}
        if 'stopStrMonitor' in js:  # get_temp_texts
            return {'data': ['t1', 't2']}
        if 'optHTML' in js:  # get_main_block
            return {'data': HTML}
        return {'data': 42}  # user script / anything else

    def get_session_dict(self):
        return {'tab-A': 'https://example.invalid/'}

    @property
    def default_session_id(self):
        return 'tab-A'


def test_helper_duck_typing():
    d = RecDriver()
    out = simphtml._exec_js_maybe_skip_grace(d, 'X')
    assert out.get('data') == 42
    assert d.calls[-1][1] is True, d.calls[-1]

    class Plain:
        def __init__(self):
            self.js = None

        def execute_js(self, js):
            self.js = js
            return {'data': 'plain'}

    pd = Plain()
    assert simphtml._exec_js_maybe_skip_grace(pd, 'Y') == {'data': 'plain'}
    assert pd.js == 'Y'
    print('PASS (c1) helper: kwarg driver gets skip=True; plain driver unchanged')


def test_call_sites_use_helper():
    d = RecDriver()
    html, vis = simphtml._wej_baseline(d)
    assert d.calls[-1][1] is True
    assert vis is False and html  # __vis False -> visibility False

    d = RecDriver()
    rr = simphtml._wej_visible_settle(d, HTML, {}, [])
    assert rr is not None and 'diff' in rr and 'transients' in rr
    assert d.calls[-1][1] is True

    d = RecDriver()
    texts = simphtml.get_temp_texts(d)
    assert sorted(texts) == ['t1', 't2']
    assert d.calls[-1][1] is True

    d = RecDriver()
    page = simphtml.get_main_block(d)
    assert page and d.calls[-1][1] is True
    print('PASS (c2) baseline/settle/get_temp_texts/get_main_block all via helper')


def _is_downloads_poll(script):
    try:
        obj = json.loads(script)
    except Exception:
        return False
    return isinstance(obj, dict) and obj.get('cmd') == 'downloads'


def test_execute_js_rich_user_script_gets_helper_prelude():
    d = RecDriver()
    rr = simphtml.execute_js_rich('return 42', d, no_monitor=True)
    assert rr.get('status') == 'success' and rr.get('js_return') == 42
    calls = [c for c in d.calls if not _is_downloads_poll(c[0])]
    assert len(calls) == 1, d.calls
    assert calls[0][0] == simphtml._GA_HELPERS_JS + '\nreturn 42'
    assert calls[0][1] is False, 'user-script RPC must NOT take the fast path'
    print('PASS (c3) execute_js_rich(no_monitor): single RPC = helper prelude + user script')


def test_execute_js_rich_full_visible_path():
    d = RecDriver(vis=False)  # __vis False -> document.hidden False -> visible
    rr = simphtml.execute_js_rich('return 42', d)
    assert rr.get('status') == 'success'
    assert 'diff' in rr and 'settle' in rr, 'visible settle path should populate rr'
    kinds = []
    for js, skip in d.calls:
        if '__h1' in js:
            kinds.append(('baseline', skip))
        elif '__wejTr' in js:
            kinds.append(('settle', skip))
        elif js.endswith('\nreturn 42'):
            kinds.append(('user', skip))
    assert ('baseline', True) in kinds, kinds
    assert ('settle', True) in kinds, kinds
    assert ('user', False) in kinds, 'user script RPC must stay plain: %r' % kinds
    print('PASS (c4) full visible path: baseline+settle skip=True, user plain: %r' % kinds)


# ------------------------------------------------------- static source checks
def test_static_source_assertions():
    tml = io.open(os.path.join(ROOT, 'TMWebDriver.py'), encoding='utf-8').read()
    sh = io.open(os.path.join(ROOT, 'simphtml.py'), encoding='utf-8').read()
    # /link server -> execute_js propagation
    assert "skip_new_tab_grace=bool(data.get('skipNewTabGrace', False))" in tml
    # client-side remote branch propagation
    assert 'if skip_new_tab_grace: cmd["skipNewTabGrace"] = True' in tml
    # settle wired through the helper (audit item c)
    assert 'resp = _exec_js_maybe_skip_grace(driver, js)' in sh
    # user-script path in execute_js_rich injects helper; JSON cmd envelope stays plain
    assert '_GA_HELPERS_JS + "\\n"' in sh
    assert 'response = driver.execute_js(_code)' in sh
    assert 'response = driver.execute_js(_script)' in sh
    print('PASS (d) static source: /link + remote + settle wiring present')


ALL = [test_local_ws_payload_propagation,
       test_remote_client_cmd_propagation,
       test_link_server_handler_propagation,
       test_helper_duck_typing,
       test_call_sites_use_helper,
       test_execute_js_rich_user_script_gets_helper_prelude,
       test_execute_js_rich_full_visible_path,
       test_static_source_assertions]

if __name__ == '__main__':
    fails = 0
    for fn in ALL:
        try:
            fn()
        except Exception as e:
            fails += 1
            import traceback
            print('FAIL %s: %r' % (fn.__name__, e))
            traceback.print_exc()
    print('OFFLINE_RESULT: %d/%d passed' % (len(ALL) - fails, len(ALL)))
    sys.stdout.flush()
    os._exit(1 if fails else 0)  # daemon-thread safety: never hang the runner