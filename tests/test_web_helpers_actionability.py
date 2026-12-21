"""Node mock-DOM harness for __ga actionability (phase 1) + snapshot/ref (phase 2).

The harness (tests/fixtures/ga_helper_harness.js) loads the live `_GA_HELPERS_JS`
source from simphtml.py into a Node vm sandbox with a minimal mock DOM, then
asserts observable behavior: composed-tree shadow/slot piercing, fieldset/aria
disabled inheritance, overlay interception messages, multi-rect click points,
error `.kind` grading, snapshot shape/limits and ref resolution/staleness.
"""
import json
import shutil
import subprocess
from pathlib import Path

import pytest

import simphtml

HARNESS = Path(__file__).resolve().parent / "fixtures" / "ga_helper_harness.js"


def _run_harness(tmp_path):
    node = shutil.which("node")
    if not node:
        pytest.skip("node not available")
    helper = tmp_path / "ga_helpers.js"
    helper.write_text(simphtml._GA_HELPERS_JS, encoding="utf-8")
    return subprocess.run(
        [node, str(HARNESS), str(helper)],
        capture_output=True, text=True, encoding="utf-8", timeout=120,
    )


def test_ga_helpers_actionability_and_snapshot(tmp_path):
    p = _run_harness(tmp_path)
    assert p.returncode == 0, (p.stdout[-3000:] + "\n" + p.stderr[-2000:])
    data = json.loads(p.stdout)
    failed = [r for r in data["results"] if not r["pass"]]
    assert not failed, failed
    assert data["total"] >= 55, data["total"]
    names = {r["name"] for r in data["results"]}
    for must in ("shadow_click_resolves_unique", "fieldset_first_legend_enabled",
                 "aria_disabled_false_truncates", "overlay_obscured_described",
                 "snapshot_shape_exact", "ref_forms_resolve", "stale_ref_detached",
                 "stale_ref_unknown", "session_on_window", "session_ref_persists_across_injection",
                 "session_version_continues", "ref_unknown_fresh_session",
                 "snapshot_scope_selector", "snapshot_scope_ref_previous_version",
                 "snapshot_include_text_false", "snapshot_scope_viewport",
                 "snapshot_maxchars_lower_clamp", "snapshot_maxnodes_upper_cap",
                 "actiongate_click_auto_wait", "actiongate_type_auto_wait",
                 "actiongate_timeout_reports_attempts", "actiongate_timeout_zero_single_attempt",
                 "actiongate_ref_unknown_not_retried", "actiongate_interval_clamped_min20"):
        assert must in names, must


def test_ga_helpers_errors_all_carry_kind():
    js = simphtml._GA_HELPERS_JS
    # only gaError() itself may construct an Error; all throws go through it
    assert js.count("new Error(") == 1
    assert 'function gaError(' in js
