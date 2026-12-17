"""Regression tests for optional ICM workspace & default wikilink support in Project Mode."""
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


def test_default_project_injection_includes_wikilink_rule_without_icm(tmp_path, monkeypatch):
    project = _make_project(tmp_path, monkeypatch)
    mem = project / "project_memory.md"
    mem.write_bytes(b"known fact\n")

    injection = project_mode._build_injection("demo")

    expected = (
        f"\n\n---\n"
        f"[PROJECT MODE: demo]\n"
        f"你正在「demo」项目模式中。\n\n"
        f"## 规则\n"
        f"- 项目私域目录：{project}（todo、草稿、产物一律放这里，勿放 temp 根目录）\n"
        f"- 知识互联：概念、文档、决策互引默认使用 [[文件名]]（或 [[文件名|别名]]），核心概念用 [[概念名]] 标出，一份事实只放一个家；新建/沉淀笔记优先附 3~4 行极简 YAML frontmatter（type / status / tags / description）。\n"
        f"- 项目全量记忆在 {mem}（1 行 / 11 字节）。"
        f"本轮任务若涉及项目上下文（接续工作、查约定、避坑），先读它再动手；"
        f"若与项目认知无关（闲聊、独立小事），可不读。自行判断。\n\n"
        f"## 收尾纪律\n"
        f"干完本轮活后自问一个问题：「记忆归零、重新接手本项目的我，缺了本轮哪条信息会重复付出认知代价"
        f"——再踩一次坑、再摸索一次、再问一次用户？」会的，就用 file 工具把那条追加进 {mem}，"
        f"写成未来的自己能直接复用的一句话；不会的，一个字都不写。\n"
        f"---"
    )
    assert injection == expected
    assert "## ICM 工作区入口" not in injection


def test_agents_entry_is_injected_without_context_body(tmp_path, monkeypatch):
    project = _make_project(tmp_path, monkeypatch)
    agents = project / "AGENTS.md"
    agents.write_text("# Entry\nRead stages/01 first.\n", encoding="utf-8")

    injection = project_mode._build_injection("demo")

    assert "## ICM 工作区入口" in injection
    assert str(agents) in injection
    assert "# Entry\nRead stages/01 first." in injection
    assert "以下为完整入口" in injection
    assert "CONTEXT.md" not in injection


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
    assert "分工：稳定概念、阶段规则与产物沉淀在 ICM 对应目录与文档中" in block["text"]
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
