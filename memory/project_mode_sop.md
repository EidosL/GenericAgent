# Project Mode SOP

## 定义

Project Mode = 基于 ICM（Interpretable Context Methodology）的跨会话项目工作模式。
载体：`./projects/<项目名>/` 下的 ICM 工作区（`AGENTS.md` + `CONTEXT.md` + 阶段目录 / `concepts/` / `_tools/`）。
**不再维护平行的 `project_memory.md`，也不另建集中式状态文件**——严格遵循 ICM 原生原则 **Status lives on disk**：阶段进展看实际落盘文件与 `check.md`，文档状态记在各自 YAML frontmatter 的 `status` 字段。
两层注入：每轮 L1 自动注入 `AGENTS.md`（最多 80 行 / 6000 字符）与 `CONTEXT.md` 指针；L2（`CONTEXT.md` 与各阶段/概念文档）按需用 file 工具读取。

## ICM 工作区规范

- **建项即 ICM（取消简单/复杂二分）**：凡是进入 Project Mode 的任务都视为多阶段演进项目，统一以最小 ICM 骨架起步（`AGENTS.md` + `CONTEXT.md`），随推进自然生长阶段目录与 `concepts/`。
- **运行时自动路由**：
  - 含 `AGENTS.md` / `CONTEXT.md` 时，Project Mode 自动有界注入 `AGENTS.md` 并给出 `CONTEXT.md` 指针；
  - 尚未建立 `AGENTS.md` / `CONTEXT.md` 时，L1 自动提醒先按 `../memory/icm-architect/SKILL.md` 初始化骨架。
- **建项（Build）与重构（Restructure）**：读取 `../memory/icm-architect/SKILL.md` 并完整复用其能力：
  - **5 种形态按需选型**：`Pipeline`（顺序阶段交付）/ `Record library`（按记录单元积累）/ `Knowledge bundle`（概念与来源知识包）/ `Context map`（组织与数据流映射）/ `System map`（代码与系统影响图谱）。
  - **脚手架与工具**：从 `../memory/icm-architect/assets/templates/` 复制所需模板到 `_templates/`，从 `../memory/icm-architect/scripts/` 复制 `links.py` / `index.py` / `viz.py` / `quotes.py` 到 `_tools/`。
  - **验收**：完成冷启动 Walk Test，并运行 `python -I _tools/links.py` 校验相对链接、Inputs 与 `[[wikilink]]`（按需加 `--graph` 输出图谱或 `--allow-dangling-wikilinks` 放行纯概念高亮）。
- **历史旧项目兼容**：若旧项目目录遗留非空 `project_memory.md`，仅作只读迁移参考，逐步拆入 ICM 对应目录/概念后删除，不再向其追加。

## 默认双链与极简元数据（Obsidian 兼容）

- **全项目默认启用，无需声明 Vault**：无论项目目录是否含 `.obsidian` 或是否用 Obsidian 打开，默认统一采用 `[[wikilink]]` 约定——在 Obsidian 中直接构成图谱与反链，在纯文本/Agent 场景下也起到核心概念高亮与索引锚点作用。
- **互引规范**：概念、上下文、决策、记忆之间的关联优先用 `[[文件名]]` 或 `[[文件名|别名]]`；遵循「一份事实一个家（one home per fact）」，用双链代替复制粘贴。
- **极简 YAML Frontmatter**：新建或沉淀的专题笔记 / concept 优先附 3~4 行 frontmatter（`type` / `status` / `tags` / `description`），同时服务 ICM `_tools/index.py` 自动索引与 Obsidian Bases（`.base`）视图。
- **高级 Obsidian 能力按需加载**：需要编写 `.base` 视图、`.canvas` 白板、Callouts/Embeds 或调用 Obsidian CLI 时，按需读取 `../memory/obsidian-skills/SKILL.md`。

## 进入

激活态保存在当前 Agent 实例；各会话互不干扰，关闭 GA 自动失效。（下文路径以 cwd (./temp) 为基准，禁重复写 `temp/xxx` 前缀以免temp/temp/...）

- 用户只说「进入项目模式」未指明项目：列出 `./projects/` 下各项目（名字 + 是否已建 `AGENTS.md` + 最后修改时间），ask_user 让用户选定后再继续
- 用户明确说「进入/切换到 <项目名> 项目」：视为已确认，直接执行：

1. 建目录 `./projects/<项目名>/`（不再创建 `project_memory.md`）
2. 用 `code_run` 的 `inline_eval=true` 绑定当前 Agent（`handler` 已注入，无需 import）：
   `handler.enter_project_mode('<项目名>')`
3. 若尚无 `AGENTS.md` / `CONTEXT.md`，读取 `../memory/icm-architect/SKILL.md` 并结合用户目标建立最小 ICM 骨架（`AGENTS.md` + `CONTEXT.md`）；若已有，则读 `AGENTS.md`（按需读 `CONTEXT.md`）向用户复述项目现状

## 期间纪律

- 项目文件（阶段目录、概念笔记、todo、草稿、产物）一律放 `./projects/<项目名>/`，禁止丢 temp 根目录
- 入库判据（唯一标准）：每得到一条信息，自问「记忆归零、重新接手本项目的我，缺了这条会不会重复付出认知代价——再踩一次坑、再摸索一次、再问一次用户？」会则立即落盘到对应 ICM 位置（阶段产物、`concepts/` 概念卡、或对应 `CONTEXT.md` 规则/避坑），并同步相关文件的 `status` 字段或 `check.md`，用 `[[文件名]]` 互引；不会则不记
- 一条一句、一份事实一个家；已有文档增量更新，不整篇重写

## 离开

明确要求离开时，用 `code_run`（`inline_eval=true`）执行 `handler.enter_project_mode(None)`。
切换项目直接换项目名
