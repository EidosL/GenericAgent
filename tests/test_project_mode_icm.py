"""Regression tests for pure-ICM Project Mode & default wikilink support."""
import json
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from plugins import project_mode  # noqa: E402


def _make_project(tmp_path, monkeypatch):
    monkeypatch.setattr(project_mode, "_TEMP", str(tmp_path))
    project = tmp_path / "projects" / "demo"
    project.mkdir(parents=True)
    return project


def test_uninitialized_project_auto_creates_minimal_icm_skeleton(tmp_path, monkeypatch):
    project = _make_project(tmp_path, monkeypatch)

    injection = project_mode._build_injection("demo")

    agents = project / "AGENTS.md"
    context = project / "CONTEXT.md"
    inbox = project / "project_memory.md"
    assert agents.is_file()
    assert context.is_file()
    assert inbox.is_file()
    assert "type: inbox" in inbox.read_text(encoding="utf-8")
    assert "## ICM 工作区入口" in injection
    assert "已自动落盘最小 ICM 骨架（AGENTS.md, CONTEXT.md, project_memory.md）" in injection
    assert "[[CONTEXT]]" in agents.read_text(encoding="utf-8")
    assert "[[project_memory]]" in agents.read_text(encoding="utf-8")
    assert "[[文件名]]" in injection
    assert "## Inbox（暂存记忆）" in injection
    assert "整理提醒：Inbox 已达到阈值" not in injection
    assert str(project) in injection

    # 第二次进入幂等：不再提示“已自动落盘”，也不覆盖用户已改内容
    agents.write_text("# Custom Entry\n", encoding="utf-8")
    inbox.write_text("- keep this note\n", encoding="utf-8")
    second = project_mode._build_injection("demo")
    assert "已自动落盘最小 ICM 骨架" not in second
    assert agents.read_text(encoding="utf-8") == "# Custom Entry\n"
    assert inbox.read_text(encoding="utf-8") == "- keep this note\n"


def test_zero_byte_project_memory_gets_inbox_header_and_threshold_warns(tmp_path, monkeypatch):
    project = _make_project(tmp_path, monkeypatch)
    mem = project / "project_memory.md"
    mem.write_bytes(b"")

    injection = project_mode._build_injection("demo")

    assert (project / "AGENTS.md").is_file()
    assert (project / "CONTEXT.md").is_file()
    assert "type: inbox" in mem.read_text(encoding="utf-8")
    assert "## Inbox（暂存记忆）" in injection
    assert "整理提醒：Inbox 已达到阈值" not in injection

    # 超过行数阈值时触发整理提醒
    mem.write_text("".join(f"- item {i}\n" for i in range(35)), encoding="utf-8")
    warn_injection = project_mode._build_injection("demo")
    assert "整理提醒：Inbox 已达到阈值" in warn_injection
    assert "35 行" in warn_injection


def test_agents_entry_is_injected_without_context_body(tmp_path, monkeypatch):
    project = _make_project(tmp_path, monkeypatch)
    agents = project / "AGENTS.md"
    agents.write_text("# Entry\nRead stages/01 first.\n", encoding="utf-8")

    injection = project_mode._build_injection("demo")

    assert "## ICM 工作区入口" in injection
    assert "## Inbox（暂存记忆）" in injection
    assert "Status lives on disk" in injection
    assert str(agents) in injection
    assert "# Entry\nRead stages/01 first." in injection
    assert "以下为完整入口" in injection
    assert "- CONTEXT.md：" not in injection
    assert "需要流程或 schema 时再读" not in injection


def test_context_is_pointer_only_when_agents_exists(tmp_path, monkeypatch):
    project = _make_project(tmp_path, monkeypatch)
    (project / "AGENTS.md").write_text("# Entry\n", encoding="utf-8")
    context = project / "CONTEXT.md"
    context.write_text("# Context body must stay on demand\n", encoding="utf-8")

    injection = project_mode._build_injection("demo")

    assert str(context) in injection
    assert "需要流程或 schema 时再读" in injection
    assert "# Context body must stay on demand" not in injection


def test_context_only_project_gets_entry_pointer(tmp_path, monkeypatch):
    project = _make_project(tmp_path, monkeypatch)
    context = project / "CONTEXT.md"
    context.write_text("# Context\n", encoding="utf-8")

    injection = project_mode._build_injection("demo")

    assert "未找到非空 AGENTS.md" in injection
    assert str(context) in injection
    assert "[AGENTS.md]" not in injection


def test_oversized_agents_is_bounded_and_points_to_full_file(tmp_path, monkeypatch):
    project = _make_project(tmp_path, monkeypatch)
    agents = project / "AGENTS.md"
    agents.write_text(
        "\n".join([f"line {i}" for i in range(200)] + ["TAIL_MARKER"]),
        encoding="utf-8",
    )

    injection = project_mode._build_injection("demo")

    assert "以下为有界摘录" in injection
    assert "完整内容请按需读取" in injection
    assert "line 0" in injection
    assert "TAIL_MARKER" not in injection


def test_agents_character_limit_is_enforced(tmp_path, monkeypatch):
    project = _make_project(tmp_path, monkeypatch)
    agents = project / "AGENTS.md"
    agents.write_text("x" * 7000, encoding="utf-8")

    text, lines, nbytes, truncated = project_mode._read_icm_agents(str(agents))

    assert len(text) == project_mode._ICM_AGENTS_MAX_CHARS
    assert lines == 1
    assert nbytes == 7000
    assert truncated is True


def test_multimodal_hook_appends_icm_text_block(tmp_path, monkeypatch):
    project = _make_project(tmp_path, monkeypatch)
    (project / "AGENTS.md").write_text("# Entry\n", encoding="utf-8")
    handler = SimpleNamespace(parent=SimpleNamespace(_ga_project_mode_name="demo"))
    messages = [{"role": "user", "content": [{"type": "text", "text": "hello"}]}]

    project_mode.inject_project_context({"handler": handler, "messages": messages})

    block = messages[0]["content"][-1]
    assert block["type"] == "text"
    assert "## ICM 工作区入口" in block["text"]
    assert "Status lives on disk" in block["text"]
    assert "# Entry" in block["text"]


def test_icm_links_script_checks_wikilinks_and_emits_graph_edges(tmp_path):
    script = ROOT / "memory" / "icm-architect" / "scripts" / "links.py"
    concepts = tmp_path / "concepts"
    concepts.mkdir()
    (concepts / "alpha.md").write_text(
        "---\ntype: concept\n---\n# Alpha\nSee [[beta|Beta Doc]] and [[concepts/gamma#sec]].\n"
        "Inline code `[[ignored-example]]` should not be flagged.\n",
        encoding="utf-8",
    )
    (concepts / "beta.md").write_text("# Beta\nBack to [[alpha]].\n", encoding="utf-8")
    (concepts / "gamma.md").write_text("# Gamma\n", encoding="utf-8")
    graph_file = tmp_path / "graph.jsonl"

    proc = subprocess.run(
        [sys.executable, "-I", str(script), str(tmp_path), "--graph", str(graph_file)],
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "0 broken" in proc.stdout

    lines = [json.loads(line) for line in graph_file.read_text(encoding="utf-8").splitlines()]
    edges = {tuple(item["edge"]) for item in lines if "edge" in item}
    assert ("concepts/alpha.md", "concepts/beta.md") in edges
    assert ("concepts/alpha.md", "concepts/gamma.md") in edges
    assert ("concepts/beta.md", "concepts/alpha.md") in edges


def test_icm_links_script_dangling_wikilink_modes(tmp_path):
    script = ROOT / "memory" / "icm-architect" / "scripts" / "links.py"
    (tmp_path / "note.md").write_text("# Note\nMentions [[UnbackedConcept]].\n", encoding="utf-8")

    strict = subprocess.run(
        [sys.executable, "-I", str(script), str(tmp_path)],
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    assert strict.returncode == 1
    assert "[[UnbackedConcept]]" in strict.stdout

    lenient = subprocess.run(
        [sys.executable, "-I", str(script), str(tmp_path), "--allow-dangling-wikilinks"],
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    assert lenient.returncode == 0, lenient.stdout + lenient.stderr
    assert "WARN note.md: [[UnbackedConcept]]" in lenient.stdout
    assert "0 broken, 1 dangling wikilinks" in lenient.stdout


def test_workspace_cmd_prepare_and_registry_use_icm_without_project_memory(tmp_path, monkeypatch):
    from frontends import workspace_cmd

    monkeypatch.setattr(workspace_cmd, "_REPO_ROOT", str(tmp_path))

    target = tmp_path / "repo_demo"
    target.mkdir()

    r = workspace_cmd.prepare(str(target))
    assert r["ok"], r
    assert r["has_icm"] is False
    assert "mem_text" not in r
    assert not (target / "project_memory.md").exists()

    items = workspace_cmd.registry_list()
    assert len(items) == 1
    assert items[0]["has_icm"] is False
    assert items[0]["icm_lines"] == 0
    assert "mem_lines" not in items[0]

    (target / "CONTEXT.md").write_text("# Demo\n\nline 2\n", encoding="utf-8")
    items2 = workspace_cmd.registry_list()
    assert items2[0]["has_icm"] is True
    assert items2[0]["icm_lines"] == 3

    # Clean up junction safely before tmp_path teardown
    workspace_cmd.remove_dir_link(r["link"])

