"""Offline tests for execute_js_rich phases, helper prelude, and shot persistence."""
import base64
import json
import os
import shutil
from pathlib import Path

import simphtml

ROOT = Path(__file__).resolve().parents[1]
PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 24
PNG_URL = "data:image/png;base64," + base64.b64encode(PNG).decode("ascii")


class PhaseDriver:
    default_session_id = "tab-A"

    def __init__(self, url="https://a.example/start", effects=None):
        self.url = url
        self.effects = effects or {}
        self.calls = []

    def get_session_dict(self):
        return {"tab-A": self.url}

    def execute_js(self, script, **kw):
        self.calls.append(script)
        if script == simphtml._GA_PROBE_JS:
            return {"data": {"url": self.url, "origin": self.url.split("/")[0] + "//" + self.url.split("/")[2],
                             "readyState": "complete", "title": "t"}}
        for marker, effect in self.effects.items():
            if script.endswith("\n" + marker):
                return effect(self) if callable(effect) else effect
        return {"data": "default"}


def _is_downloads_poll(call):
    try:
        obj = json.loads(call)
    except Exception:
        return False
    return isinstance(obj, dict) and obj.get("cmd") == "downloads"


def _phase_calls(driver):
    return [c for c in driver.calls if c != simphtml._GA_PROBE_JS and not _is_downloads_poll(c)]


def test_split_phases_requires_own_line_and_handles_crlf():
    marker = simphtml._GA_PHASES_MARKER
    assert simphtml._ga_split_phases("return 1\n" + marker + "\nreturn 2") == ["return 1", "return 2"]
    assert simphtml._ga_split_phases("return 1\r\n" + marker + "\r\nreturn 2") == ["return 1", "return 2"]
    inline = 'var x = "' + marker + '"; return x'
    assert simphtml._ga_split_phases(inline) == [inline]


def test_same_origin_navigation_continues_next_phase():
    def phase1(d):
        d.url = "https://a.example/next"
        return {"closed": 1}

    d = PhaseDriver(effects={"return 'p1'": phase1, "return 'p2'": {"data": "done"}})
    script = "return 'p1'\n" + simphtml._GA_PHASES_MARKER + "\nreturn 'p2'"
    rr = simphtml.execute_js_rich(script, d, no_monitor=True)
    assert rr["status"] == "success" and rr["js_return"] == "done", rr
    phases = rr["phases"]
    assert len(phases) == 2, phases
    assert phases[0]["navigated"] is True and phases[0]["url_changed"] is True, phases
    assert phases[0]["url"] == "https://a.example/next", phases
    assert phases[1]["url"] == "https://a.example/next" and phases[1]["index"] == 2, phases
    pcs = _phase_calls(d)
    assert len(pcs) == 2 and pcs[0].endswith("\nreturn 'p1'") and pcs[1].endswith("\nreturn 'p2'"), pcs
    assert all(c.startswith(simphtml._GA_HELPERS_JS + "\n") for c in pcs)


def test_cross_origin_navigation_blocks_remaining_phases():
    def phase1(d):
        d.url = "https://b.example/x"
        return {"closed": 1}

    d = PhaseDriver(effects={"return 'p1'": phase1, "return 'p2'": {"data": "should-not-run"}})
    script = "return 'p1'\n" + simphtml._GA_PHASES_MARKER + "\nreturn 'p2'"
    rr = simphtml.execute_js_rich(script, d, no_monitor=True)
    assert rr["status"] == "failed" and rr["execution_status"] == "failed", rr
    assert "cross-origin" in rr.get("error", ""), rr
    pcs = _phase_calls(d)
    assert len(pcs) == 1 and pcs[0].endswith("\nreturn 'p1'"), pcs


def test_json_cmd_envelope_passthrough_has_no_helper_or_probe():
    d = PhaseDriver(effects={"": {"data": {"ok": 1}}})
    env = json.dumps({"cmd": "cdp", "method": "Runtime.evaluate"})
    d.effects = {}
    d.execute_js = lambda script, **kw: (d.calls.append(script) or {"data": {"ok": 1}})
    rr = simphtml.execute_js_rich(env, d, no_monitor=True)
    assert rr["status"] == "success" and rr["js_return"] == {"ok": 1}, rr
    assert d.calls == [env], d.calls
    assert "phases" not in rr


def test_single_phase_injects_helper_with_zero_extra_rpc():
    d = PhaseDriver()
    d.execute_js = lambda script, **kw: (d.calls.append(script) or {"data": 42})
    rr = simphtml.execute_js_rich("return 42", d, no_monitor=True)
    assert rr["status"] == "success" and rr["js_return"] == 42, rr
    assert _phase_calls(d) == [simphtml._GA_HELPERS_JS + "\nreturn 42"], d.calls
    assert "phases" not in rr


def test_persist_shots_writes_png_and_returns_paths_only():
    run_id = "test_phases_%d" % os.getpid()
    out, n = simphtml._ga_persist_shots(
        {"shot": {"dataUrl": PNG_URL, "x": 1}, "raw": PNG_URL, "list": [PNG_URL], "keep": "v"},
        run_id=run_id,
    )
    base = ROOT / "temp" / "ga_evidence" / run_id
    try:
        assert n == 3, n
        assert out["shot"]["x"] == 1 and "dataUrl" not in out["shot"]
        assert out["raw"]["type"] == "image_path" and out["list"][0]["type"] == "image_path"
        paths = [out["shot"]["path"], out["raw"]["path"], out["list"][0]["path"]]
        assert len(set(paths)) == 3
        for p in paths:
            assert Path(p).is_file() and Path(p).read_bytes() == PNG, p
            assert str(base) in p, p
        assert out["keep"] == "v"
    finally:
        shutil.rmtree(base, ignore_errors=True)


def test_execute_js_rich_persists_shot_result():
    d = PhaseDriver()
    d.execute_js = lambda script, **kw: (d.calls.append(script) or {"data": {"shot": {"dataUrl": PNG_URL}}})
    rr = simphtml.execute_js_rich("return __ga.shot()", d, no_monitor=True)
    assert rr["status"] == "success", rr
    shot = rr["js_return"]["shot"]
    assert shot.get("mime") == "image/png" and "dataUrl" not in shot and shot.get("bytes") == len(PNG), shot
    path = Path(shot["path"])
    try:
        assert path.is_file() and path.read_bytes() == PNG, path
    finally:
        shutil.rmtree(path.parents[1], ignore_errors=True)
