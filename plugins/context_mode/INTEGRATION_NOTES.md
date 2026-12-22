# context_mode → GA 核心整合：改动说明（Patch S）

整合原则：**一条统一管线，不做模型侧路由、不做两套并行路径**。模型正常调用 `code_run` / 任意工具，
`agent_loop` 在工具结果出口无条件经过 `context_pipeline`：≤10KB 原样直通（逐字节不变），
>10KB 自动入库 FTS5 并换成统一信封；模型只用原生 `context_search` 工具就能找回完整内容。
插件 `plugins/context_mode/` 原样保留（可继续作为独立引擎/对照基线使用），核心不 import 插件的运行时状态。

## 一、新增文件

| 文件 | 作用 |
|---|---|
| `context_pipeline.py`（GA 根，约 400 行） | 核心管线。常量：`TRIGGER_BYTES=10000`（超过才入上下文库）、`REPLY_CAP=9000`（信封/检索回复上限字节）、`PREVIEW_BYTES=4096`（信封预览）、`AUTO_QUERIES=4`（按当前用户问题自动检索片段数）、`ARCHIVE_MAX_BYTES=64MB`。API：`shape_tool_result(tool, datastr, *, question, session, db_path)`（写侧：判定/入库/自动检索/拼信封，幂等，坏 DB fail-soft 返回原文）、`shape_for_handler(tool, datastr, handler)`（从 handler 取 question/session 的薄包装）、`search(queries, *, source, limit, session, db_path)`（读侧，回复封顶 9KB）、`resume_block(session, budget, db_path)`（会话开始注入的找回提示，≤ STATE_BUDGET）、`note_trimmed(texts, session, db_path=None)`（历史实际被移除后登记库中实存 source 标签进 journal，去重；兼容 json.dumps 转义文本）、`session_of(obj)` / `question_of(handler)` / `get_store()`（DB 路径 `CTX_MODE_DB` 或 `.context_mode_ga/context.db`）。 |
| `tests/test_context_mode.py` | 插件原有 15 个单测（回归基线）。 |
| `tests/test_context_pipeline_patch_s.py` | Patch S 回归 6 项：json.dumps 转义 source 提取、note_trimmed 过滤实存/去重/未修剪不登记、信封与空命中文案、resume_block 提示、llmcore 只登记实际被移除消息、修剪后 context_search 找回完整场景。 |
| `temp/_test_pipeline.py` / `temp/_test_archive_pipe.py` | 管线单测 34 项 + 归档全文入库专项 16 项（验证脚本，非生产代码）。 |
| `plugins/context_mode/INTEGRATED_COMPARE_REPORT.md` / `integrated_compare_results.json` | 整合后同一考卷（A–D）实测报告与原始数据（含 Integrated 变体）。 |
| `plugins/context_mode/INTEGRATED_COMPARE_REPORT_CONCLUSIONS.md` | 结论章节（已嵌入报告）。 |

## 二、对 GA 核心的改动（全部带 `[LOCAL PATCH S context-pipeline]` 注释，共 6 个文件 +191/−7 行）

| 文件 | 位置 | 改动 |
|---|---|---|
| `agent_loop.py` | 工具结果出口（`datastr = ...` 之后、`tool_results.append` 之前） | `datastr = context_pipeline.shape_for_handler(tool_name, datastr, handler)`，外层 try/except 兜底。这是唯一写侧入口——所有工具统一生效，无工具白名单。 |
| `agent_loop.py` | 文件头 `READ_ONLY_TOOLS` | 加入 `'context_search'`（只读工具，可与其他只读调用并行/无需确认）。 |
| `ga.py` | `GenericAgentHandler.do_context_search(self, args, response)`（新增方法，放在 `_get_anchor_prompt` 之前） | 原生工具实现：取 `queries`（str 自动包成 list）/`source`/`limit`，session 用 `context_pipeline.session_of(self.parent)`，调用 `context_pipeline.search(...)`，`yield` 一行提示，返回 `StepOutcome(out, next_prompt='\n')`；异常时返回 `[context_search] 检索失败: ...`。dispatch 走既有 `do_<tool>` 约定，无需改路由。 |
| `agentmain.py` | 系统提示拼装（`[Context] 上下文被修剪时占位符 ...` 那行之后） | 取 `_ctx_sess = context_pipeline.session_of(self)`，写入 `self.llmclient.backend.ctx_session = _ctx_sess`（供 llmcore 修剪钩子用），并 `sys_prompt += context_pipeline.resume_block(session=_ctx_sess)`（输出追加 `_RESUME_HINT`：说明库中仅含工具已返回并入库的片段、不含未读文件或未执行命令的输出，并给出 context_search 用法；整块 ≤ STATE_BUDGET）；空块时追加空串，无副作用。 |
| `llmcore.py` | `trim_messages_history` 内实际移除消息之后 | 仅对实际被移除的消息 `history[kp:kp+i]` 调 `context_pipeline.note_trimmed([json.dumps(m) for m in removed], session, db_path)`：`_SOURCE_IN_BOX_RE` 兼容 json.dumps 转义的 `source=\"label\"`，只登记库中实存且去重后的标签，没有新增则不写 journal；下一次 `resume_block` 的 `recent:` 显示 `[trimmed] 已修剪，可用 context_search 找回: ...`。整体 try/except 兜底。 |
| `assets/tools_schema.json` / `assets/tools_schema_cn.json` | 数组末尾 | 追加 `context_search` 工具定义（`queries` 必填、`source`/`limit` 可选），中英各 31 行。 |

## 三、写侧行为（`shape_tool_result`）

1. `len(datastr.encode('utf-8')) <= 10000` → 原样返回，逐字节一致，无 DB 写入。
2. >10KB：解析 `datastr`；若 `datastr` 是 `code_run` 返回的 JSON 且含 `output_archive.path`（GA 自己的头尾截断归档），
   **以归档正文为索引来源**（这是深层 token 能被搜到的关键——只索引 10KB 截断 JSON 会漏掉被截断的中间内容）；
   归档缺失或 > `ARCHIVE_MAX_BYTES` 时退回索引 `datastr` 自身。
3. 以内容哈希做 label（`<tool>:<hash>`）写入 FTS5 store（`sources` / `chunks` / `fts` / `journal` 表），**幂等**（同哈希不重复入库）。
4. 用 `question_of(handler)`（当前用户问题）生成 ≤`AUTO_QUERIES` 条查询自动检索，把最相关的 ≤4 条片段放入信封的 `auto_retrieval` 区；
   同时给出 ≤`PREVIEW_BYTES` 的预览、source label、检索提示。
5. 信封总字节 ≤ `REPLY_CAP`（9000B）。
6. 任何异常（坏 DB / 不可写 / 解析失败）→ 返回原 `datastr`，不阻断对话。

## 四、读侧行为（`context_search` 工具）

- 输入：`queries: list[str]`（也接受 `query` 字符串）、`source`（信封 label 或子串，缺省=本会话）、`limit`（1–20，默认 4）。
- 检索：FTS5，每查询先 AND 后 OR 回退；按 session 过滤（`source` 指定时按 label 过滤）；输出片段带 `[label #chunk]` 标记；总输出 ≤9KB。
- 空 `queries` → 返回 `[context_search] 需要非空 queries（关键词短语列表）。`，不抛错。

## 五、验证与回滚

- 验证：`pytest tests/test_context_mode.py -q` → 15 passed；`python temp/_test_pipeline.py` → 34/34；`python temp/_test_archive_pipe.py` → 16/16；
  假模型客户端驱动 `agent_runner_loop` 端到端 8/8；`bench_native_compare.py` 四任务（Integrated 3/3、3/3、4/4、5/5）。
- 冒烟：`GenericAgentHandler.do_context_search` 可调用、`agent_loop.READ_ONLY_TOOLS` 含 `context_search`、`TOOLS_SCHEMA` 12 项含 `context_search`、`resume_block` 返回 str。
- 回滚：`temp/_s_backup/` 存有改动前 6 个文件备份；改动均以 `LOCAL PATCH S context-pipeline` 注释标记，可按注释剥离。
  更新 GA（git pull）前请先读 `memory/local_patches_sop.md` 的 Patch S 条目。
- 注意：`.context_mode_ga/context.db` 是运行时 DB（已 gitignore 由 GA 自身产生）；`CTX_MODE_DB` 环境变量可改路径。
- 修复与复验（2026-12-19）：`pytest tests/test_context_mode.py tests/test_context_pipeline_patch_s.py -q` → 21 passed；`temp/_test_pipeline.py` → 34/34；`temp/_test_archive_pipe.py` → 16/16。真实 GA 会话复验（`temp/_user_e2e_fix/`，模型 grok-4.7，`--llm_no 1`，DB `context.db` session `ga-939758`）：两次 file_read 大结果入库 2 个 source（各 15064 B、4 chunks）；`/session.context_win=3000` 后 turn2 真实修剪 126138→76830 chars（21→9 msgs），`journal` 出现 `(3, 'ga-939758', 'trimmed', '已修剪，可用 context_search 找回: file_read:51d2645f786db511, file_read:06fa853d966f5ed4')`；turn3 再修剪 2 次（77512→66305、76051→46519），模型在回复中完整复述系统提示 `<context_mode_state>`（含 `[trimmed]` 行与来源范围提示），并按提示调用 `context_search` 从 `file_read:51d2645f786db511` 找回 `24|...orderId=ORD-32486...` 原文。证据：`temp/_user_e2e_fix/outbox/turn_2.json`、`turn_3.json`、`session_stdout.log`、`context.db`，以及 `temp/model_responses/model_responses_939758.txt`（含信封“来源范围”文案与 turn3 完整回复）。用户视角报告见 `temp/_user_e2e/USER_E2E_REPORT.md` §6 与 `FINDINGS.md`。
- 合规模型复验（2026-12-19，覆盖上条 grok 记录）：按用户铁律（禁 grok；只用 deepseek 或 local 35B）以 `--llm_no 20`（DeepSeek-V4.1-Flash-1214-Event，`temp/_user_e2e_compliant20/`，session `ga-859280`）重跑真实 GA 会话：file_read 大日志→信封 `source="file_read:8ec65f05378f548e"`（15064 B/4 chunks，含来源范围文案）；`/session.context_win=3000` 后真实修剪；`journal` 出现 `trimmed` 行 `已修剪，可用 context_search 找回: file_read:8ec65f05378f548e`；系统提示 5973→6038（+65，与 trimmed 行长度一致）证明 resume_block 已注入；模型 turn_5/6/7 调用 `context_search` 命中第 24 行 `requestId=REQ-7F829C event=ORDER_SHIPPED orderId=ORD-32486`。细节与残余见 `USER_E2E_REPORT.md` §7；21 passed。
