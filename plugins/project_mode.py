"""Project Mode plugin — 零核心代码改动实现 GA 项目模式（纯 ICM 工作区）。

机制：注册 agent_before hook（agent_loop.py 中每个用户轮触发一次）。
当项目模式激活时，把 L1 层（ICM 入口 + 规则 + 默认 wikilink 约定 + ICM 原生收尾纪律）
追加到最后一条 user message（str 直接拼接，多模态 list 追加 text block）。
两层设计：L1 每轮全量注入（轻量、稳定，AGENTS.md 有界注入）；L2（CONTEXT.md 与各阶段/概念文档）
全文不预加载，由模型按 AGENTS.md 路由按需用 file 工具读取。
利用 messages 是 list 引用的事实，直接 mutate 即反映到真正发给 LLM 的内容。

激活态保存在当前 GenericAgent 实例的 _ga_project_mode_name；各会话互不干扰。

目录约定（ICM 原生 + Inbox 缓冲，Status lives on disk）：
  temp/projects/<项目名>/AGENTS.md            ICM 工作区总入口（有界注入）
  temp/projects/<项目名>/CONTEXT.md           ICM 形态、流程与 schema（按需读取）
  temp/projects/<项目名>/project_memory.md    Inbox 暂存区（对话中低摩擦捕获，节点整理进 ICM 后清空）
  temp/projects/<项目名>/                     项目私域目录（阶段目录、concepts/、_tools/ 等）
"""
import os
import plugins.hooks as hooks

_PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_TEMP = os.path.join(_PROJECT_ROOT, 'temp')
_ICM_AGENTS_MAX_CHARS = 6000
_ICM_AGENTS_MAX_LINES = 80
_INBOX_WARN_LINES = 30
_INBOX_WARN_BYTES = 2048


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


def _ensure_icm_skeleton(name):
    """幂等落盘最小 ICM 骨架（AGENTS.md + CONTEXT.md）与 Inbox（project_memory.md）。

    AGENTS.md 与 CONTEXT.md 仅在两者均不存在时创建，绝不覆盖已有文件；
    project_memory.md 在不存在或为空（0 字节，如官方 ga-admin 初建）时写入极简 inbox 头。
    返回实际新建的文件名列表。
    """
    pdir = _project_dir(name)
    agents_path = os.path.join(pdir, 'AGENTS.md')
    context_path = os.path.join(pdir, 'CONTEXT.md')
    created = []
    if not os.path.exists(agents_path) and not os.path.exists(context_path):
        os.makedirs(pdir, exist_ok=True)
        agents_body = (
            f"---\n"
            f"type: entry\n"
            f"status: draft\n"
            f"description: {name} ICM 工作区入口与路由\n"
            f"---\n"
            f"# {name}\n\n"
            f"一句话说明本项目的目标与交付产物（首次推进时补全）。\n\n"
            f"## Where things live\n\n"
            f"| Path | What it holds |\n"
            f"|---|---|\n"
            f"| [[CONTEXT]] | 工作区形态、流程、规则与 schema（按需读取） |\n"
            f"| [[project_memory]] | 对话暂存 Inbox（节点整理进 ICM 后清空） |\n\n"
            f"## Route by what just happened\n\n"
            f"| If | Go to | Then stop at |\n"
            f"|---|---|---|\n"
            f"| 首次规划或调整流程 | [[CONTEXT]] | 确认阶段与检查标准 |\n"
            f"| 对话中产生新事实/决策/坑 | [[project_memory]] | 追加 1~3 条极简 bullet |\n"
            f"| 被问项目状态 | 扫描现有目录产物与 `check.md` | 仅报告磁盘事实 |\n\n"
            f"## The one rule\n\n"
            f"Status lives on disk：阶段产物通过对应 check 后再推进，不另建并行汇总日志。\n"
        )
        context_body = (
            f"---\n"
            f"type: context\n"
            f"status: draft\n"
            f"description: {name} ICM 工作区契约与约定\n"
            f"---\n"
            f"# {name} — Context\n\n"
            f"## Goal\n\n"
            f"待补全：本项目要解决的问题与最终产出。\n\n"
            f"## Structure\n\n"
            f"- 暂存入口：`[[project_memory]]`（Inbox，仅作对话中低摩擦捕获；节点整理后清空）。\n"
            f"- 阶段目录（按需建立）：`01_<stage>/`、`02_<stage>/` ... 每个工作目录附 `CONTEXT.md`（输入 / 处理 / 输出 / Check）。\n"
            f"- 共享知识（按需建立）：`concepts/` 存放可复用概念卡，`_shared/` 存放稳定规则与参考，`_tools/` 存放辅助脚本。\n"
            f"- 完整方法论参考：`../memory/icm-architect/SKILL.md`。\n\n"
            f"## Conventions\n\n"
            f"- 内部互引与核心概念使用 `[[文件名]]` 或 `[[文件名|别名]]`；一份事实只放一个家。\n"
            f"- 新建/沉淀笔记优先附 3~4 行极简 YAML frontmatter（`type` / `status` / `tags` / `description`）。\n"
            f"- 状态以磁盘实际产物、各文档 `status` 字段及 `check.md` 为准。\n"
        )
        for fname, body in (('AGENTS.md', agents_body), ('CONTEXT.md', context_body)):
            fpath = os.path.join(pdir, fname)
            try:
                with open(fpath, 'x', encoding='utf-8') as fh:
                    fh.write(body)
                created.append(fname)
            except FileExistsError:
                pass

    mem_path = _mem_path(name)
    inbox_body = (
        f"---\n"
        f"type: inbox\n"
        f"status: active\n"
        f"description: {name} 对话暂存 Inbox（节点整理进 ICM 后清空）\n"
        f"---\n"
        f"# Inbox — {name}\n\n"
        f"> 临时捕获新事实、决策、踩坑与待办；阶段收尾或超阈值时整理进 `CONTEXT.md` / `concepts/` / 阶段目录并清空。\n\n"
    )
    if not os.path.exists(mem_path):
        os.makedirs(pdir, exist_ok=True)
        try:
            with open(mem_path, 'x', encoding='utf-8') as fh:
                fh.write(inbox_body)
            created.append('project_memory.md')
        except FileExistsError:
            pass
    elif os.path.isfile(mem_path) and os.path.getsize(mem_path) == 0:
        with open(mem_path, 'w', encoding='utf-8') as fh:
            fh.write(inbox_body)
        created.append('project_memory.md')

    return created


def _icm_injection(name, created=None):
    """检测 ICM 工作区入口并构造 L1 入口段。"""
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
    ]
    if created:
        parts.append(
            f"- 已自动落盘最小 ICM 骨架（{', '.join(created)}）；"
            "请按项目目标补全条目与按需建立阶段目录（方法论参考 ../memory/icm-architect/SKILL.md）。\n"
        )
    parts.extend([
        f"- 本项目为 ICM 工作区。任务开始先遵循 AGENTS.md 的入口与路由；{routing}\n",
        "- 状态原则（Status lives on disk）：阶段进展由磁盘实际产物与 check.md 体现，文档状态记在各自 YAML frontmatter 的 status 字段中，不另建平行的汇总日志。\n",
    ])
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


def _inbox_injection(name):
    """构造 project_memory.md（Inbox 暂存区）的 L1 指针与超阈值提醒。"""
    mem_path = _mem_path(name)
    exists, lines, nbytes = _memory_stat(name)
    if not exists:
        return (
            f"\n## Inbox（暂存记忆）\n"
            f"- 文件：{mem_path}（尚未创建）\n"
        )
    warn = ""
    if lines >= _INBOX_WARN_LINES or nbytes >= _INBOX_WARN_BYTES:
        warn = (
            f"- 整理提醒：Inbox 已达到阈值（{lines} 行 / {nbytes} 字节），"
            f"请在本轮收尾或下一节点整理进 ICM（`CONTEXT.md` / `concepts/` / 阶段目录）并清空。\n"
        )
    return (
        f"\n## Inbox（暂存记忆）\n"
        f"- 文件：{mem_path}（{lines} 行 / {nbytes} 字节）\n"
        f"- 定位：对话中的临时收件箱（不是长期汇总日志），节点整理进 ICM 后清空。\n"
        f"{warn}"
    )


def _build_injection(name):
    """构造追加到 user message 末尾的内容（两层设计的 L1 层）。

    L1（每轮全量注入）：ICM 入口（AGENTS.md 有界内容 + CONTEXT.md 指针）+ Inbox 指针 + 规则 + 收尾纪律。
    L2（按需）：CONTEXT.md 与各阶段/概念文档正文不预加载，按路由用 file 工具读取。
    """
    pdir = _project_dir(name)
    created = _ensure_icm_skeleton(name)
    icm_hint = _icm_injection(name, created=created)
    inbox_hint = _inbox_injection(name)
    return (
        f"\n\n---\n"
        f"[PROJECT MODE: {name}]\n"
        f"你正在「{name}」项目模式中。\n"
        f"{icm_hint}"
        f"{inbox_hint}"
        f"\n## 规则\n"
        f"- 项目私域目录：{pdir}（阶段目录、概念笔记、草稿、产物一律放这里，勿放 temp 根目录）\n"
        f"- 知识互联：概念、文档、决策互引默认使用 [[文件名]]（或 [[文件名|别名]]），核心概念用 [[概念名]] 标出，一份事实只放一个家；新建/沉淀笔记优先附 3~4 行极简 YAML frontmatter（type / status / tags / description）。\n"
        f"\n## 收尾纪律\n"
        f"- 捕获（零摩擦，默认做）：本轮若产生新事实/根因、用户拍板或偏好、避坑点、方案决策、待办或状态变化，直接向 `project_memory.md` 追加 1~3 条极简 bullet（可附 [[关键词]]），不要因「还没想好放哪个 ICM 目录」而跳过；仅纯寒暄或纯复述时跳过。\n"
        f"- 整理（节点触发）：阶段告一段落、用户要求整理、或 Inbox 触发整理提醒时，将 `project_memory.md` 条目拆入对应 ICM 位置（`CONTEXT.md` / `concepts/` / 阶段目录，用 [[文件名]] 互引）并清空 Inbox。\n"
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
