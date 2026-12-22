"""P1 slice W4: node mock-DOM harness driver for the 35 new helper contract cases
(select/scroll/hover/check/press/dialogs/setFiles) plus Python-side tests for the
W5 integration in simphtml.execute_js_rich (downloads poll / newTabs / hint).
"""
import json
import shutil
import subprocess
from pathlib import Path

import pytest

import simphtml

ROOT = Path(__file__).resolve().parents[1]
HARNESS = Path(__file__).resolve().parent / "fixtures" / "ga_helper_harness.js"

P1_CHECK_NAMES = [
    "select_single_value_label_index", "select_multi_values", "select_not_select",
    "select_option_not_found_lists_options", "select_not_multiple",
    "select_disabled_option", "select_no_change_no_events",
    "scroll_center_returns_rect", "scroll_gate_waits_for_element",
    "hover_moves_dispatches_mousemoved_only", "hover_obscured_retries_then_times_out",
    "hover_force_skips_obscured", "check_toggles_and_dispatches_once",
    "check_noop_already_checked", "check_radio_cannot_uncheck", "check_aria_checkbox",
    "click_force_skips_disabled_and_obscured", "click_force_missing_rect_no_rect",
    "press_ctrl_a_modifiers_mask_2_no_text", "press_shift_tab_mask_8",
    "press_enter_matches_legacy_calls", "press_alias_ctrl_return",
    "press_bad_combo_errors", "press_unknown_key_errors", "press_plus_key",
    "dialogs_missing_shim_installed_false", "dialogs_default_cursor_no_duplicates",
    "dialogs_policy_confirm_dismiss", "action_result_includes_dialogs_once",
    "bad_policy_permanent", "setfiles_bad_args_and_not_absolute", "setfiles_ref_rejected",
    "setfiles_non_input_no_file_input", "setfiles_batch_calls_exact_three_with_refs",
    "setfiles_success_reads_files",
]

# Known contract gap (W1): __ga.scrollIntoView is NOT wrapped in _actionGate, so
# '#late' throws transient immediately with no auto-wait, failing AC-A3
# ("#missing 超时 transient（消息含 auto-wait）"). Remove from this set once fixed.
KNOWN_CONTRACT_GAPS = set()


def _run_harness(tmp_path):
    node = shutil.which("node")
    if not node:
        pytest.skip("node not available")
    helper = tmp_path / "ga_helpers.js"
    helper.write_text(simphtml._GA_HELPERS_JS, encoding="utf-8")
    p = subprocess.run(
        [node, str(HARNESS), str(helper)],
        capture_output=True, text=True, encoding="utf-8", timeout=180,
    )
    data = json.loads(p.stdout)
    return p, data


FRAME_CHECK_NAMES = [
    "frame01_snapshot_merges_same_origin_iframe",
    "frame02_click_ref_in_frame_uses_top_coords",
    "frame03_type_in_frame_both_modes",
    "frame04_verify_text_scroll_and_scoped_snapshot",
    "frame05_selector_spanning_docs_hint",
    "frame06_setfiles_in_iframe_rejected",
    "frame07_top_overlay_obscures_frame_target",
    "frame08_inner_overlay_obscures_and_force_bypasses",
    "frame09_cross_origin_marker_and_errors",
    "frame10_nested_same_origin_frames_offsets",
]


def test_same_origin_iframe_contract_cases(tmp_path):
    p, data = _run_harness(tmp_path)
    assert "fatal" not in data or not data.get("fatal"), data.get("fatal")
    results = {r["name"]: r for r in data["results"]}
    for n in FRAME_CHECK_NAMES:
        assert n in results, n
        assert results[n]["pass"], (n, results[n].get("detail"))
    assert data["total"] == len(data["results"]) and data["total"] >= 104, data["total"]
    assert not [r for r in data["results"] if not r["pass"]]


def test_p1_harness_contract_cases(tmp_path):
    p, data = _run_harness(tmp_path)
    assert "fatal" not in data or not data.get("fatal"), data.get("fatal")
    results = data["results"]
    names = [r["name"] for r in results]
    for n in P1_CHECK_NAMES:
        assert n in names, n
    assert len(names) == len(set(names)), "duplicate check names"
    assert data["total"] == len(results) and data["total"] >= 94, data["total"]
    legacy = [r for r in results if r["name"] not in P1_CHECK_NAMES]
    assert len(legacy) >= 59, len(legacy)
    failed_legacy = [r for r in legacy if not r["pass"]]
    assert not failed_legacy, failed_legacy
    failed_new = {r["name"]: r.get("detail") for r in results if r["name"] in P1_CHECK_NAMES and not r["pass"]}
    assert set(failed_new) <= KNOWN_CONTRACT_GAPS, failed_new


def test_scroll_gate_waits_for_element_contract(tmp_path):
    p, data = _run_harness(tmp_path)
    failed = [r for r in data["results"] if not r["pass"]]
    assert not failed, failed


# --------------------------------------------------------------- W5 Python side

class FakeDriver:
    default_session_id = "tab-A"

    def __init__(self, script_resp=None, poll_resp=None, sessions=None,
                 sessions_after=None, script_exc=None):
        self.script_resp = {"data": "ok"} if script_resp is None else script_resp
        self.poll_resp = {"data": {"ok": True, "downloads": []}} if poll_resp is None else poll_resp
        self.sessions = {"tab-A": "https://a.example/"} if sessions is None else sessions
        self.sessions_after = sessions_after
        self.script_exc = script_exc
        self.first_script = None
        self.calls = []

    def get_session_dict(self):
        return dict(self.sessions)

    def execute_js(self, script, **kw):
        self.calls.append(script)
        try:
            env = json.loads(script)
        except Exception:
            env = None
        if script == self.first_script:
            return self.script_resp
        if isinstance(env, dict) and env.get("cmd") == "downloads":
            if isinstance(self.poll_resp, Exception):
                raise self.poll_resp
            return self.poll_resp
        if self.script_exc is not None:
            raise self.script_exc
        if self.sessions_after is not None:
            self.sessions = self.sessions_after
        return self.script_resp


def test_downloads_poll_sends_exact_envelope_and_unwraps_data():
    d = FakeDriver(poll_resp={"data": {"ok": True, "downloads": [{"id": 7}]}})
    out = simphtml._ga_downloads_poll(d, 123456)
    assert out == [{"id": 7}]
    assert len(d.calls) == 1
    assert json.loads(d.calls[0]) == {"cmd": "downloads", "method": "poll",
                                        "since": 123456, "limit": 10}


def test_downloads_poll_accepts_bare_list_and_unwrapped_dict():
    d = FakeDriver(poll_resp={"data": [{"id": 1}]})
    assert simphtml._ga_downloads_poll(d, 1) == [{"id": 1}]
    d2 = FakeDriver(poll_resp={"ok": True, "downloads": [{"id": 2}]})
    assert simphtml._ga_downloads_poll(d2, 1) == [{"id": 2}]


def test_downloads_poll_old_extension_and_bad_shapes_return_none():
    for resp in (
        {"data": {"ok": False, "error": "unknown cmd"}},   # old extension
        {"data": "pong"},                                   # non-dict / non-list
        {"data": None},
        {},
        ["not", "a", "dict"],
    ):
        assert simphtml._ga_downloads_poll(FakeDriver(poll_resp=resp), 1) is None, resp


def test_downloads_poll_exception_is_silent_none():
    d = FakeDriver(poll_resp=RuntimeError("bridge down"))
    assert simphtml._ga_downloads_poll(d, 1) is None


def test_normalize_downloads_caps_and_truncates_filename():
    items = [{"id": i, "filename": "f%d.txt" % i} for i in range(12)]
    out = simphtml._ga_normalize_downloads(items, limit=10)
    assert len(out) == 10 and out[0]["id"] == 0 and out[-1]["id"] == 9
    long_name = "x" * 401
    out2 = simphtml._ga_normalize_downloads([{"filename": long_name}])
    assert len(out2[0]["filename"]) == 400
    assert out2[0]["filename_truncated"] is True
    out3 = simphtml._ga_normalize_downloads([{"filename": "short.txt", "id": 3}])
    assert out3 == [{"filename": "short.txt", "id": 3}]


def test_normalize_newtabs_shapes_and_missing_fields():
    out = simphtml._ga_normalize_newtabs([{"id": "t1", "url": "https://b/", "ts": 9},
                                          {"url": "https://c/"}])
    assert out == [{"id": "t1", "url": "https://b/", "title": ""},
                   {"id": "", "url": "https://c/", "title": ""}]


def test_execute_js_rich_attaches_downloads_truncated():
    dls = [{"id": i, "filename": ("y" * 450 if i == 0 else "f%d.txt" % i),
            "state": "complete"} for i in range(12)]
    d = FakeDriver(poll_resp={"data": {"ok": True, "downloads": dls}})
    rr = simphtml.execute_js_rich("return 1", d, no_monitor=True)
    assert rr["status"] == "success", rr
    assert len(d.calls) == 2
    assert d.calls[0].startswith(simphtml._GA_HELPERS_JS + "\nreturn 1")
    assert len(rr["downloads"]) == 10
    assert len(rr["downloads"][0]["filename"]) == 400
    assert rr["downloads"][0]["filename_truncated"] is True
    assert "downloads_hint" not in rr


def test_execute_js_rich_downloads_hint_when_in_progress():
    d = FakeDriver(poll_resp={"data": {"ok": True, "downloads": [
        {"id": 1, "filename": "a.bin", "state": "inProgress"}]}})
    rr = simphtml.execute_js_rich("return 1", d, no_monitor=True)
    assert "downloads_hint" in rr and "inProgress" in rr["downloads_hint"], rr


def test_execute_js_rich_downloads_omitted_when_poll_empty():
    d = FakeDriver(poll_resp={"data": {"ok": True, "downloads": []}})
    rr = simphtml.execute_js_rich("return 1", d, no_monitor=True)
    assert "downloads" not in rr and "downloads_hint" not in rr, rr


def test_execute_js_rich_hint_only_when_newtabs_nonempty():
    d = FakeDriver(script_resp={"data": "ok", "newTabs": [
        {"id": "tab-B", "url": "https://b.example/", "title": "B", "ts": 5}]})
    rr = simphtml.execute_js_rich("return 1", d, no_monitor=True)
    assert rr["status"] == "success"
    assert rr["newTabs"] == [{"id": "tab-B", "url": "https://b.example/", "title": "B"}]
    assert "switch_tab_id" in rr["hint"] and "newTabs" in rr["hint"]
    d2 = FakeDriver(script_resp={"data": "ok", "newTabs": []})
    rr2 = simphtml.execute_js_rich("return 1", d2, no_monitor=True)
    assert "hint" not in rr2 and "newTabs" not in rr2, rr2


def test_execute_js_rich_hint_from_session_diff_normalized():
    d = FakeDriver(sessions_after={"tab-A": "https://a.example/", "tab-C": "https://c.example/"})
    rr = simphtml.execute_js_rich("return 1", d, no_monitor=True)
    assert rr["newTabs"] == [{"id": "tab-C", "url": "https://c.example/", "title": ""}]
    assert "hint" in rr


def test_execute_js_rich_envelope_downloads_passthrough_not_overwritten():
    env = json.dumps({"cmd": "downloads", "method": "poll", "since": 42, "limit": 3})
    resp_payload = {"ok": True, "downloads": [{"id": 9, "filename": "manual.bin",
                                               "state": "complete"}]}
    d = FakeDriver(script_resp={"data": resp_payload},
                   poll_resp={"data": {"ok": True, "downloads": [{"id": 99}]}})
    d.first_script = env
    rr = simphtml.execute_js_rich(env, d, no_monitor=True)
    assert rr["status"] == "success"
    assert d.calls == [env], d.calls          # envelope unchanged, no helper prelude, no auto-poll
    assert rr["js_return"] == resp_payload    # manual poll result passed through verbatim
    assert "downloads" not in rr              # no top-level override from auto-collect
