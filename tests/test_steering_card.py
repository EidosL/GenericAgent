"""Steering card v2: dual water levels + Layer-1 ring-buffer facts.

Pure logic + attach purity only; no LLM/HTTP.
Run: python -m pytest tests/test_steering_card.py
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import steering_card as sc


class FakeSess:
    pass


class FakeOutcome:
    def __init__(self, is_error=False, data=""):
        self.is_error = is_error
        self.data = data


CAP = 100_000  # headroom 22_000 -> soft_cap 78_000; urgent at 95_000


def test_constants():
    assert sc.KEY_INFO_HARD_LIMIT == 2048
    assert sc.KEY_INFO_YELLOW_LIGHT == 1536
    assert sc.FACTS_MAX_CHARS == 1200
    assert sc.MAX_RECENT_READS == 8 and sc.MAX_RECENT_WRITES == 8
    assert sc.MAX_RECENT_FAILURES == 5


def test_headroom_and_soft_cap():
    assert sc.headroom(100_000) == 22_000
    assert sc.soft_cap(100_000) == 78_000
    assert sc.headroom(342_000) == 48_000
    assert sc.soft_cap(342_000) == 294_000
    assert sc.urgent_threshold(100_000) == 95_000


def test_enabled_kill_switch(monkeypatch):
    monkeypatch.delenv("GA_STEERING_CARD", raising=False)
    assert sc.enabled() is True
    for v in ("0", "false", "FALSE", "off", " off "):
        monkeypatch.setenv("GA_STEERING_CARD", v)
        assert sc.enabled() is False, v
    monkeypatch.setenv("GA_STEERING_CARD", "1")
    assert sc.enabled() is True


def test_silent_below_soft_water_level():
    s = FakeSess()
    sc.on_trim_check(s, 50_000, CAP, False)
    assert sc.render(s) is None


def test_pre_trim_fires_once_then_resets_below_soft():
    s = FakeSess()
    sc.on_trim_check(s, 80_000, CAP, False)
    text = sc.render(s)
    assert text and "[pre-trim]" in text and "update_working_checkpoint" in text
    assert sc.render(s) is None  # single-cycle lock
    sc.on_trim_check(s, 10_000, CAP, False)  # falls back below soft_cap
    sc.on_trim_check(s, 80_000, CAP, False)
    assert "[pre-trim]" in (sc.render(s) or "")


def test_urgent_fires_at_95_percent():
    s = FakeSess()
    sc.on_trim_check(s, 96_000, CAP, False)
    text = sc.render(s)
    assert "[urgent]" in text and "96%" in text
    assert sc.render(s) is None


def test_post_trim_notice_is_one_shot():
    s = FakeSess()
    sc.on_trim_check(s, 10_000, CAP, True)
    assert "[post-trim]" in (sc.render(s) or "")
    assert sc.render(s) is None


def test_key_info_rendered_with_header_and_yellow_light():
    s = FakeSess()
    sc.set_key_info(s, "short")
    text = sc.render(s)
    assert "### [STEERING CARD 5/2048 chars]" in text and "short" in text
    assert "[yellow-light]" not in text
    sc.set_key_info(s, "k" * 1536)
    assert "[yellow-light]" in (sc.render(s) or "")


def test_disabled_render_is_silent(monkeypatch):
    monkeypatch.setenv("GA_STEERING_CARD", "0")
    s = FakeSess()
    sc.set_key_info(s, "data")
    sc.record_read(s, "a.py")
    assert sc.render(s) is None


def test_record_tool_outcome_ring_buffers():
    s = FakeSess()
    for i in range(10):
        sc.record_tool_outcome(s, "file_read", {"path": f"f{i}.py"}, FakeOutcome())
    st = s._steering_card
    assert len(st["reads"]) == 8 and st["reads"][0] == "f9.py"
    sc.record_tool_outcome(s, "file_read", {"path": "f5.py"}, FakeOutcome())  # dedup, move-to-front
    assert st["reads"][0] == "f5.py" and st["reads"].count("f5.py") == 1
    sc.record_tool_outcome(s, "file_write", {"path": "w.py"}, FakeOutcome())
    assert st["writes"] == ["w.py"]
    sc.record_tool_outcome(s, "code_run", {"script": "x"}, FakeOutcome(True, "boom\nline"))
    assert st["failures"] == ["code_run: boom line"]


def test_render_facts_capped():
    s = FakeSess()
    for i in range(8):
        sc.record_read(s, f"p" * 200 + str(i))
    text = sc.render_facts(s)
    assert text.startswith("### [RECENT FACTS (auto)]") and len(text) <= 1200
    assert sc.render_facts(FakeSess()) is None


def test_strip_removes_card_and_facts_without_mutating():
    import llmcore
    msgs = [{"role": "user", "content": [
        {"type": "text", "text": "hi"},
        {"type": "text", "text": "### [STEERING CARD 1/2048 chars]\nx"},
        {"type": "text", "text": "### [RECENT FACTS (auto)]\n- read: a"},
    ]}]
    out = llmcore._strip_steering_card(msgs)
    assert [b["text"] for b in out[-1]["content"]] == ["hi"]
    assert len(msgs[-1]["content"]) == 3  # input untouched
    assert llmcore._strip_steering_card([]) == []


def test_attach_pure_and_no_stacking():
    import llmcore
    s = FakeSess()
    sc.set_key_info(s, "facts")
    msgs = [{"role": "user", "content": [{"type": "text", "text": "hi"}]}]
    out1 = llmcore._attach_steering_card(msgs, s)
    assert len(msgs[0]["content"]) == 1  # purity
    assert out1[-1]["content"][-1]["text"].startswith("### [STEERING CARD")
    out2 = llmcore._attach_steering_card(out1, s)
    assert len(out2[-1]["content"]) == 2  # strip-then-attach: still one card


def test_attach_silent_returns_same_list():
    import llmcore
    msgs = [{"role": "user", "content": [{"type": "text", "text": "hi"}]}]
    assert llmcore._attach_steering_card(msgs, FakeSess()) is msgs


def test_trim_records_observation_without_breaking():
    import llmcore
    s = FakeSess()
    s.context_win = 100
    s.trim_keep_prefix = 1
    history = [{"role": "user", "content": [{"type": "text", "text": "x" * 50}]}]
    llmcore.trim_messages_history(history, s)
    st = s._steering_card
    assert st["last_cap"] == 300 and st["last_cost"] > 0
