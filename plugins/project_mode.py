"""Project Mode plugin — 零核心代码改动实现 GA 项目模式（纯 ICM 工作区）。

机制：注册 agent_before hook（agent_loop.py 中每个用户轮触发一次）。
当项目模式激活时，把 L1 层（ICM 入口 + 规则 + 默认 wikilink 约定 + ICM 原生收尾纪律）
追加到最后一条 user message（str 直接拼接，多模态 list 追加 text block）。
两层设计：L1 每轮全量注入（轻量、稳定，AGENTS.md 有界注入）；L2（CONTEXT.md 与各阶段/概念文档）
全文不预加载，由模型按 AGENTS.md 路由按需用 file 工具读取。
利用 messages 是 list 引用的事实，直接 mutate 即反映到真正发给 LLM 的内容。

激活态保存在当前 GenericAgent 实例的 _ga_project_mode_name；各会话互不干扰。

目录约定（ICM 原生，Status lives on disk）：
  temp/projects/<项目名>/AGENTS.md            ICM 工作区总入口（有界注入）
  temp/projects/<项目名>/CONTEXT.md           ICM 形态、流程与 schema（按需读取）
  temp/projects/<项目名>/                     项目私域目录（阶段目录、concepts/、_tools/ 等）
  temp/projects/<项目名>/project_memory.md    [历史遗留只读] 旧项目迁移参考，新项目不再创建
"""
import os
import plugins.hooks as hooks

_PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_TEMP = os.path.join(_PROJECT_ROOT, 'temp')
_ICM_AGENTS_MAX_CHARS = 6000
_ICM_AGENTS_MAX_LINES = 80


def _active_project(ctx=None):
    """返回当前 Agent 实例激活的项目名；未激活返回 None。"""
    handler = ctx.get('handler') if isinstance(ctx, dict) else None
    parent = getattr(handler, 'parent', None)
    return getattr(parent, '_ga_project_mode_name', None) or None


def _project_dir(name):
    return os.path.join(_TEMP, 'projects', name)


def _mem_path(name):
    return os.path.join(_project_dir(name), 'project_memory.md')


def _memory_stat(name):
    """返回 project_memory.md 的 (存在, 行数, 字节数)，供 L1 指针给模型判断依据。"""
    path = _mem_path(name)
    if os.path.isfile(path):
        data = open(path, encoding='utf-8').read()
        return True, len(data.splitlines()), len(data.encode('utf-8'))
    return False, 0, 0


def _read_icm_agents(path):
    """读取 ICM 根入口；返回 (有界文本, 总行数, 字节数, 是否截断)。"""
    try:
        with open(path, encoding='utf-8', errors='replace') as fh:
            data = fh.read()
    except OSError:
        return None, 0, 0, False

    lines = data.splitlines()
    nbytes = len(data.encode('utf-8'))
    if not data.strip():
        return None, len(lines), nbytes, False

    text = '\n'.join(lines[:_ICM_AGENTS_MAX_LINES])
    truncated = len(lines) > _ICM_AGENTS_MAX_LINES or len(text) > _ICM_AGENTS_MAX_CHARS
    if len(text) > _ICM_AGENTS_MAX_CHARS:
        text = text[:_ICM_AGENTS_MAX_CHARS]
    return text, len(lines), nbytes, truncated


def _icm_injection(name):
    """检测 ICM 工作区入口并构造 L1 入口段；尚未初始化时返回初始化引导段。"""
    pdir = _project_dir(name)
    agents_path = os.path.join(pdir, 'AGENTS.md')
    context_path = os.path.join(pdir, 'CONTEXT.md')
    agents, lines, nbytes, truncated = _read_icm_agents(agents_path)
    context_exists = os.path.isfile(context_path)

    if not agents and not context_exists:
        return (
            "\n## ICM 工作区待初始化\n"
            "- 本项目尚未建立 ICM 工作区骨架（缺少 AGENTS.md / CONTEXT.md）。\n"
            "- 请先读取 ../memory/icm-architect/SKILL.md，根据项目目标建立最小 ICM 入口（AGENTS.md + CONTEXT.md）后再推进，勿退回单文件堆积。\n"
        )

    routing = (
        "需要流程或 schema 时再读 CONTEXT.md，不要预加载其他阶段。"
        if context_exists
        else "严格按该入口路由，不要预加载其他阶段。"
    )
    parts = [
        "\n## ICM 工作区入口\n",
        f"- 本项目为 ICM 工作区。任务开始先遵循 AGENTS.md 的入口与路由；{routing}\n",
        "- 状态原则（Status lives on disk）：阶段进展由磁盘实际产物与 check.md 体现，文档状态记在各自 YAML frontmatter 的 status 字段中，不另建平行的汇总日志。\n",
    ]
    if agents:
        scope = "以下为有界摘录" if truncated else "以下为完整入口"
        parts.append(
            f"- AGENTS.md：{agents_path}（{lines} 行 / {nbytes} 字节；{scope}）\n"
        )
        if truncated:
            parts.append(
                f"- AGENTS.md 超过 L1 注入上限，完整内容请按需读取 {agents_path}。\n"
            )
        parts.append("\n[AGENTS.md]\n")
        parts.append(agents)
        parts.append("\n[/AGENTS.md]\n")
    elif context_exists:
        parts.append("- 未找到非空 AGENTS.md；请以下列 CONTEXT.md 为入口线索。\n")

    if context_exists:
        try:
            context_bytes = os.path.getsize(context_path)
        except OSError:
            context_bytes = 0
        parts.append(
            f"- CONTEXT.md：{context_path}（{context_bytes} 字节）；"
            "需要流程或 schema 时再读。\n"
        )
    return ''.join(parts)


def _build_injection(name):
    """构造追加到 user message 末尾的内容（两层设计的 L1 层）。

    L1（每轮全量注入）：ICM 入口（AGENTS.md 有界内容 + CONTEXT.md 指针）+ 规则 + 收尾纪律。
    L2（按需）：CONTEXT.md 与各阶段/概念文档正文不预加载，按路由用 file 工具读取。
    """
    pdir = _project_dir(name)
    mem_path = _mem_path(name)
    exists, lines, nbytes = _memory_stat(name)
    legacy_line = ""
    if exists and nbytes > 0:
        legacy_line = (
            f"- 历史遗留参考：检测到旧版 {mem_path}（{lines} 行 / {nbytes} 字节）；"
            "仅作只读参考，请逐步迁入 ICM 对应阶段或概念文档后删除，不再向其追加。\n"
        )
    icm_hint = _icm_injection(name)
    return (
        f"\n\n---\n"
        f"[PROJECT MODE: {name}]\n"
        f"你正在「{name}」项目模式中。\n"
        f"{icm_hint}"
        f"\n## 规则\n"
        f"- 项目私域目录：{pdir}（阶段目录、概念笔记、草稿、产物一律放这里，勿放 temp 根目录）\n"
        f"- 知识互联：概念、文档、决策互引默认使用 [[文件名]]（或 [[文件名|别名]]），核心概念用 [[概念名]] 标出，一份事实只放一个家；新建/沉淀笔记优先附 3~4 行极简 YAML frontmatter（type / status / tags / description）。\n"
        f"{legacy_line}\n"
        f"## 收尾纪律\n"
        f"干完本轮活后自问一个问题：「记忆归零、重新接手本项目的我，缺了本轮哪条信息会重复付出认知代价"
        f"——再踩一次坑、再摸索一次、再问一次用户？」会的，直接落盘到对应的 ICM 位置"
        f"（阶段产物、对应 concepts/ 概念卡、或对应 CONTEXT.md 的规则/避坑），并更新相关文件的 status 字段或 check.md，"
        f"用 [[文件名]] 互引；不会的，一个字都不写。\n"
        f"---"
    )


@hooks.register('agent_before')
def inject_project_context(ctx):
    """每个用户轮起始时，若项目模式激活，把项目上下文追加到 user message。"""
    name = _active_project(ctx)
    if not name:
        return  # 未激活，普通模式，什么都不做

    # 从尾部找最后一条 user message（不依赖 messages[1] 的位置约定）
    um = next((m for m in reversed(ctx.get('messages') or [])
               if isinstance(m, dict) and m.get('role') == 'user'), None)
    if um is None:
        return
    content = um.get('content')
    if isinstance(content, str):
        um['content'] = content + _build_injection(name)
    elif isinstance(content, list):  # 多模态：追加 text block
        content.append({'type': 'text', 'text': _build_injection(name)})
