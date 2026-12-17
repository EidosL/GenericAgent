"""trunc_policy: history cap_text + structured file_read summaries."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

import trunc_policy as tp


def _array(n, bio="x" * 40):
    return [{"id": i, "name": f"u{i}", "bio": bio} for i in range(n)]


def test_cap_text_short_unchanged():
    assert tp.cap_text("hello", 800) == "hello"


def test_cap_text_json_array_keeps_schema_not_head_tail():
    raw = json.dumps(_array(25))
    assert len(raw) > 800
    out = tp.cap_text(raw, 800)
    obj = json.loads(out)
    assert obj["_n"] == 25
    assert set(obj["_keys"]) == {"id", "name", "bio"}
    assert len(obj["sample"]) == 2
    assert obj["sample"][0]["id"] == 0
    assert "...[Truncated]..." not in out


def test_cap_text_json_items_wrapper_keeps_top_keys():
    raw = json.dumps({"ok": True, "items": _array(20)})
    assert len(raw) > 800
    obj = json.loads(tp.cap_text(raw, 800))
    assert obj["_n"] == 20
    assert obj["ok"] is True
    assert "items" not in obj
    assert len(obj["sample"]) == 2


def test_cap_text_json_dict_config_is_not_schema_sample():
    raw = json.dumps({f"k{i}": "v" * 30 for i in range(80)})
    assert len(raw) > 800
    out = tp.cap_text(raw, 800)
    assert '"_n"' not in out
    assert '"sample"' not in out
    # minify or head-tail; must stay shorter than original
    assert len(out) <= len(raw)
    assert len(out) <= 800 + len(tp._HEAD_TAIL_MARK)


def test_cap_text_log_keeps_error_cluster_and_tail():
    lines = [f"INFO ok {i} " + "z" * 20 for i in range(90)]
    lines[12] = "ERROR boom happened"
    lines[13] = "Traceback (most recent call last):"
    lines[14] = "ValueError: nope"
    raw = "\n".join(lines)
    assert len(raw) > 800
    out = tp.cap_text(raw, 800)
    assert "ERROR boom happened" in out
    assert "Traceback" in out
    assert f"INFO ok 12 " not in out  # nearby non-error filler dropped
    assert "INFO ok 89 " in out or "INFO ok 89" in out
    assert "lines omitted" in out or "kept" in out


def test_cap_text_fallback_head_tail():
    raw = "plain " * 400
    assert len(raw) > 800
    out = tp.cap_text(raw, 800)
    assert out.startswith("plain ")
    assert "...[Truncated]..." in out
    assert out.endswith("plain ") or out.rstrip().endswith("plain")


def test_cap_text_never_raises_on_garbage():
    assert tp.cap_text(None, 800) is None
    out = tp.cap_text("{not json\nERROR x\n" + "n" * 900, 800)
    assert isinstance(out, str)


def test_summarize_json_array_and_escapes(tmp_path: Path):
    p = tmp_path / "rows.json"
    p.write_text(json.dumps(_array(12)), encoding="utf-8")
    out = tp.summarize_structured_file(str(p))
    assert out and "schema + 2 samples" in out
    assert '"_n":12' in out.replace(" ", "")
    assert tp.summarize_structured_file(str(p), keyword="u3") is None
    assert tp.summarize_structured_file(str(p), start=2) is None
    assert tp.summarize_structured_file(str(p), count=50) is None


def test_summarize_json_small_and_dict_config_skip(tmp_path: Path):
    small = tmp_path / "small.json"
    small.write_text(json.dumps(_array(3, bio="hi")), encoding="utf-8")
    assert tp.summarize_structured_file(str(small)) is None

    cfg = tmp_path / "cfg.json"
    cfg.write_text(json.dumps({f"k{i}": i for i in range(40)}), encoding="utf-8")
    assert tp.summarize_structured_file(str(cfg)) is None


def test_summarize_json_bytes_gate(tmp_path: Path):
    p = tmp_path / "fat.json"
    p.write_text(json.dumps(_array(3, bio="b" * 3000)), encoding="utf-8")
    assert p.stat().st_size >= tp.STRUCT_MIN_BYTES
    out = tp.summarize_structured_file(str(p))
    assert out and '"_n":3' in out.replace(" ", "")


def test_summarize_csv_and_jsonl(tmp_path: Path):
    csv_p = tmp_path / "t.csv"
    rows = ["id,name"] + [f"{i},n{i}" for i in range(12)]
    csv_p.write_text("\n".join(rows) + "\n", encoding="utf-8")
    csv_out = tp.summarize_structured_file(str(csv_p))
    assert csv_out and "CSV" in csv_out and "_n: 12" in csv_out
    assert "id:int" in csv_out and "name:str" in csv_out
    assert "n0" in csv_out and "n11" not in csv_out  # only 2 samples

    jl = tmp_path / "t.jsonl"
    jl.write_text(
        "".join(json.dumps({"id": i, "name": f"n{i}"}) + "\n" for i in range(12)),
        encoding="utf-8",
    )
    jl_out = tp.summarize_structured_file(str(jl))
    assert jl_out and "JSONL" in jl_out
    obj = json.loads(jl_out.split("\n", 1)[1])
    assert obj["_n"] == 12
    assert obj["_keys"] == ["id", "name"]


def test_summarize_jsonl_fail_closed_on_bad_line(tmp_path: Path):
    p = tmp_path / "bad.jsonl"
    p.write_text('{"id":1}\nNOT JSON\n{"id":2}\n', encoding="utf-8")
    assert tp.summarize_structured_file(str(p)) is None


def test_summarize_wrong_ext(tmp_path: Path):
    p = tmp_path / "note.txt"
    p.write_text("id,name\n" + "\n".join(f"{i},n{i}" for i in range(20)), encoding="utf-8")
    assert tp.summarize_structured_file(str(p)) is None


def test_file_read_uses_summary_and_escapes(tmp_path: Path):
    from ga import file_read

    p = tmp_path / "rows.json"
    p.write_text(json.dumps(_array(12)), encoding="utf-8")
    summary = file_read(str(p))
    assert summary.startswith("[FILE]") and "schema +" in summary[:400]
    assert "由于设置了show_linenos" not in summary

    raw = file_read(str(p), keyword="u3")
    assert "schema +" not in raw[:400]
    assert "u3" in raw

    paged = file_read(str(p), start=1, count=5)
    assert "schema +" not in paged[:400]


def test_file_read_py_partial_hint(tmp_path: Path):
    from ga import file_read

    p = tmp_path / "mod.py"
    p.write_text("\n".join(f"def f{i}():\n    return {i}" for i in range(220)), encoding="utf-8")
    out = file_read(str(p), count=200)
    assert "PARTIAL" in out
    assert tp.PY_PARTIAL_HINT in out
    short = tmp_path / "tiny.py"
    short.write_text("def f():\n    return 1\n", encoding="utf-8")
    assert tp.PY_PARTIAL_HINT not in file_read(str(short))


def test_compress_history_tags_caps_json_tool_result():
    import llmcore

    body = json.dumps(_array(30))
    assert len(body) > 800
    messages = [
        {"role": "user", "content": f"<tool_result>{body}</tool_result>"}
        for _ in range(2)
    ]
    out = llmcore.compress_history_tags(
        messages, keep_recent=0, max_len=800, force=True, interval=1
    )
    text = out[0]["content"]
    inner = text[len("<tool_result>") : -len("</tool_result>")]
    obj = json.loads(inner)
    assert obj["_n"] == 30
    assert len(obj["sample"]) == 2
