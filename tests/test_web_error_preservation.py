"""M1: structured error preservation through execute_js_rich / semantic_snapshot / TMWebDriver."""
import json
import socket
import time

import pytest

import simphtml


STRUCTURED = {
    "name": "Error",
    "message": "element is obscured at center (486,186) by div#overlay intercepts pointer events",
    "stack": "Error: element is obscured\n    at eval (eval at <anonymous> (chrome-extension://x/background.js:1:1), <anonymous>:1:1)\n" + "x" * 500,
    "kind": "transient",
    "code": "OBSCURED",
}


class RaisingDriver:
    default_session_id = "tab-A"

    def __init__(self, exc):
        self.exc = exc

    def get_session_dict(self):
        return {"tab-A": "https://a.example/"}

    def execute_js(self, script, **kw):
        raise self.exc


class ReturningDriver:
    default_session_id = "tab-A"

    def __init__(self, response):
        self.response = response

    def get_session_dict(self):
        return {"tab-A": "https://a.example/"}

    def execute_js(self, script, **kw):
        return self.response


def test_normalize_structured_error_keeps_kind_and_truncates_stack():
    raw = dict(STRUCTURED)
    msg, info = simphtml._ga_normalize_error(raw)
    assert msg == STRUCTURED["message"], msg
    assert not msg.startswith("{"), "must not flatten dict repr"
    assert info["name"] == "Error"
    assert info["kind"] == "transient" and info["code"] == "OBSCURED"
    assert "\n" not in info["stack"] and len(info["stack"]) <= 200, info["stack"]
    assert "stack" in raw, "normalizer must not mutate the incoming error dict"


def test_execute_js_rich_preserves_structured_error():
    rr = simphtml.execute_js_rich("return 1", RaisingDriver(Exception(dict(STRUCTURED))), no_monitor=True)
    assert rr["status"] == "failed" and rr["execution_status"] == "failed", rr
    assert rr["error"] == STRUCTURED["message"], rr["error"]
    assert "{'name'" not in rr["error"]
    assert rr["kind"] == "transient" and rr["code"] == "OBSCURED", rr
    assert rr["error_info"]["name"] == "Error"
    assert len(rr["error_info"]["stack"]) <= 200 and "\n" not in rr["error_info"]["stack"]
    assert rr["tab_id"] == "tab-A"


def test_execute_js_rich_plain_string_error_unchanged():
    rr = simphtml.execute_js_rich("return 1", RaisingDriver(Exception("plain boom")), no_monitor=True)
    assert rr["status"] == "failed"
    assert rr["error"] == "plain boom"
    assert "kind" not in rr and "code" not in rr


def test_semantic_snapshot_failure_propagates_kind_and_code():
    sem = simphtml.semantic_snapshot(RaisingDriver(Exception(dict(STRUCTURED))))
    assert sem["ok"] is False and sem["status"] == "failed" and sem["mode"] == "semantic", sem
    assert sem["error"] == STRUCTURED["message"], sem["error"]
    assert sem["kind"] == "transient" and sem["code"] == "OBSCURED", sem


def test_semantic_snapshot_helper_error_payload_propagates_kind():
    resp = {"data": {"ok": False, "error": "snapshot: no document root available",
                     "kind": "transient", "code": "NO_ROOT"}}
    sem = simphtml.semantic_snapshot(ReturningDriver(resp))
    assert sem["ok"] is False and sem["status"] == "failed", sem
    assert sem["error"] == "snapshot: no document root available"
    assert sem["kind"] == "transient" and sem["code"] == "NO_ROOT", sem


def test_semantic_snapshot_success_passes_opts_and_marks_status():
    captured = {}

    class CaptureDriver(ReturningDriver):
        def execute_js(self, script, **kw):
            try:
                _env = json.loads(script)
            except Exception:
                _env = None
            if not (isinstance(_env, dict) and _env.get("cmd") == "downloads"):
                captured["script"] = script
            return {"data": {
                "ok": True, "version": 3, "scope": "#box", "includeText": False,
                "snapshot": '- button "Go" [ref=e1]', "refs": 1, "nodes": 1,
                "chars": 25, "truncated": False, "totalNodes": 1, "omittedNodes": 0,
                "url": "https://a.example/", "title": "T",
            }}

    sem = simphtml.semantic_snapshot(CaptureDriver({}), {"scope": "#box", "includeText": False, "maxNodes": None})
    assert sem["ok"] is True and sem["status"] == "success" and sem["mode"] == "semantic", sem
    assert sem["snapshot"] == '- button "Go" [ref=e1]' and sem["scope"] == "#box", sem
    assert sem["includeText"] is False and sem["version"] == 3, sem
    script = captured["script"]
    call = script.rsplit("__ga.snapshot(", 1)[-1]
    assert '"scope": "#box"' in call and '"includeText": false' in call, call
    assert "maxNodes" not in call and "maxChars" not in call, call


def test_semantic_snapshot_non_object_payload_fails():
    sem = simphtml.semantic_snapshot(ReturningDriver({"data": "not-a-dict"}))
    assert sem["ok"] is False and sem["status"] == "failed" and sem["mode"] == "semantic", sem
    assert "non-object" in sem["error"], sem


def _free_port_pair():
    for _ in range(50):
        s = socket.socket()
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
        s.close()
        s2 = socket.socket()
        try:
            s2.bind(("127.0.0.1", port + 1))
            s2.close()
            return port
        except OSError:
            s2.close()
    pytest.skip("no consecutive free port pair")


def test_remote_link_preserves_structured_error_dict():
    import requests
    import TMWebDriver as tmw

    port = _free_port_pair()
    # Windows connect_ex() returns 0 for closed loopback ports, so __init__'s
    # remote probe is unreliable here; build the local-mode master state directly.
    master = tmw.TMWebDriver.__new__(tmw.TMWebDriver)
    master.host, master.port = "127.0.0.1", port
    master.sessions, master.results, master.acks = {}, {}, {}
    master.exec_events, master.exp_tokens = {}, {}
    master.default_session_id = master.latest_session_id = None
    master.is_remote = False
    master.start_ws_server()
    master.start_http_server()
    err = dict(STRUCTURED)

    def boom(*a, **k):
        raise Exception(err)

    master.execute_js = boom
    url = f"http://127.0.0.1:{port + 1}/link"
    last = None
    for _ in range(50):
        try:
            resp = requests.post(url, json={"cmd": "execute_js", "sessionId": "tab-A", "code": "return 1"}, timeout=5)
            last = resp.json()
            break
        except Exception:
            time.sleep(0.1)
    assert last is not None, "master /link did not start"
    got = last["r"]["error"]
    assert isinstance(got, dict), last
    assert got["message"] == STRUCTURED["message"]
    assert got["kind"] == "transient" and got["code"] == "OBSCURED", got

    # Remote client: the dict error must survive raise Exception(...) intact.
    client = tmw.TMWebDriver(host="127.0.0.1", port=port)
    with pytest.raises(Exception) as ei:
        client.execute_js("return 1", session_id="tab-A")
    assert isinstance(ei.value.args[0], dict), ei.value.args
    assert ei.value.args[0]["kind"] == "transient"
    assert ei.value.args[0]["message"] == STRUCTURED["message"]
