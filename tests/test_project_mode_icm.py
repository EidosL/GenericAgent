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


def test_uninitialized_project_prompts_icm_bootstrap_without_project_memory(tmp_path, monkeypatch):
    project = _make_project(tmp_path, monkeypatch)

    injection = project_mode._build_injection("demo")

    assert "## ICM 工作区待初始化" in injection
    assert "../memory/icm-architect/SKILL.md" in injection
    assert "project_memory.md" not in injection
    assert "[[文件名]]" in injection
    assert str(project) in injection


def test_legacy_project_memory_is_readonly_migration_hint(tmp_path, monkeypatch):
    project = _make_project(tmp_path, monkeypatch)
    mem = project / "project_memory.md"
    mem.write_bytes(b"legacy note\n")

    injection = project_mode._build_injection("demo")

    assert "## ICM 工作区待初始化" in injection
    assert f"历史遗留参考：检测到旧版 {mem}（1 行 / 12 字节）" in injection
    assert "仅作只读参考" in injection
    assert "不再向其追加" in injection


def test_agents_entry_is_injected_without_context_body(tmp_path, monkeypatch):
    project = _make_project(tmp_path, monkeypatch)
    agents = project / "AGENTS.md"
    agents.write_text("# Entry\nRead stages/01 first.\n", encoding="utf-8")

    injection = project_mode._build_injection("demo")

    assert "## ICM 工作区入口" in injection
    assert "Status lives on disk" in injection
    assert str(agents) in injection
    assert "# Entry\nRead stages/01 first." in injection
    assert "以下为完整入口" in injection
    assert "- CONTEXT.md：" not in injection
    assert "需要流程或 schema 时再读" not in injection
    assert "project_memory.md" not in injection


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

