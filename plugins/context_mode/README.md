# plugins/context_mode

Python 蒸馏版 `mksglu/context-mode` (v2.2.21, `6595e7e`)：把大工具输出挡在上下文外（沙箱执行只回打印、超限自动入 FTS5 存储并给指针），并给 GA 增加跨调用可检索的知识/日志索引、session journal 与 resume 块。零第三方依赖（Python 标准库 + sqlite3 FTS5）。

## 组件决策（morphling 三元组）

| 上游组件 | 决策 | 理由 |
|---|---|---|
| ctx_execute / ctx_batch 沙箱（只回打印） | **重写** | 核心差异化能力；Python 标准库 subprocess 即可，去掉 11 个 agent 适配层与 MCP 传输 |
| ctx_index / ctx_search（FTS5 分块 + 排序 + 片段） | **重写** | 上游是 TS+node:sqlite；GA 是 Python，直接用 sqlite3 FTS5(porter) + trigram 回退，块打分/fence 感知片段算法按上游语义重写 |
| ctx_resume / journal / stats / purge | **重写** | 简单状态块（≤STATE_BUDGET）+ journal 表，几十行即可 |
| ctx_fetch_and_index（联网抓取） | **舍弃** | GA 已有 web_scan / anysearch / defuddle，不重复造 |
| MCP server、11 个 agent 插件、hooks、构建脚本 | **舍弃** | GA 无 MCP；工具形态是 Python 模块 + CLI |
| 常量（OUTPUT_CAP=16384, STATE_BUDGET=2048, SEARCH_REPLY_HITS=5, SNIPPET_MAX=800/CODE=2048, MAX_CHUNK=4096） | **调用(沿用数值)** | 保持与上游同口径可比 |

## 用法

```bash
# 索引文件/网页/归档日志（HTML 自动剥标签）
python plugins/context_mode/cli.py index path/to/doc.md --label mydoc
python plugins/context_mode/cli.py ingest .ga-output --pattern "*.log"
python plugins/context_mode/cli.py search "query1" "query2" [--source mydoc] [--limit 5]
# 沙箱执行：只回打印；>16KB 自动入 store 并回预览+指针
python plugins/context_mode/cli.py exec --lang python --intent "count errors" --code "print(open('x.log').read().count('ERROR'))"
python plugins/context_mode/cli.py batch "pytest -q" "git log -5" --queries "failed" "commit"
python plugins/context_mode/cli.py journal "决定用 X" --session s1
python plugins/context_mode/cli.py resume --session s1   # ≤2048B 状态块
python plugins/context_mode/cli.py stats | purge
```

Python API：`from plugins.context_mode import execute, batch, index_text, index_file, render_search, journal_add, resume, stats, purge, ingest_dir`。默认库 `CTX_MODE_DB` 或 `~/.context_mode_ga/context.db`。

## 同考卷实测（本机 win32-x64, node 24.16.0, 2026-12-18）

全量报告见 `BENCH_REPORT.md`（`python plugins/context_mode/bench_compare.py --target <上游基线 md>` 可复现，考卷与 fixtures 直接取上游 `bench/`）。

- **A 沙箱执行 29/29**：GA 回包 KB 与上游一致（0.1–1.1KB，省 89–100%），耗时 ~55ms（上游 ~53ms）。
- **B 知识检索 8/8 场景查询全命中**：Answer 3/3（HTML 场景）、代码块整块率全部 ≥ 上游（如 Skill refs 11/37 vs 8/37, Next.js 8/9 vs 6/9）；**回复体积约为上游 2 倍**（如 Next.js 11.5KB vs 4.4KB），这是已知残差——上游对每查询回复有额外字节收敛，GA 目前是 5 hits × ≤2KB 片段，仍低于 OUTPUT_CAP 与原文。
- **C 批量 3/3 ok**：Triage 91% vs 上游 92%；大输出场景 97% vs 94%；极小输出场景固定头部开销略大（0.2KB vs 0.1KB）。
- **D 大输出外置 4/4**：标记 3/3 全命中，回包 4.2KB（上游 2.3–4.0KB），仍省 95–99%。
- 测试：`python -m pytest tests/test_context_mode.py -q` → 15 passed。

## 与 GA 原生工具的同任务对照实测（2026-12-18）

全量报告见 `NATIVE_COMPARE_REPORT.md`（数据 `native_compare_results.json`，结论 `NATIVE_COMPARE_CONCLUSIONS.md`；`python plugins/context_mode/bench_native_compare.py --tasks A B C D` 复现，约 15 s）。

- **A 32.5MB 日志聚合**：Native 脚本 2,574 B / 211 ms vs CM execute 3,335 B / 306 ms，均 3/3 —— 单次聚合 Native 略省。
- **B 32.5MB 诊断输出 + 3 查询**：Native 直跑被 10 KB 头尾截断 0/3；CM batch 1 call 4,820 B 3/3；最优 Native 补救（重定向+过滤脚本）2 call 3,263 B / 532 ms。
- **C 719 文件 / 16.4MB 文档检索 4 查询**：CM 索引+检索 14,662 B / 4.1 s（索引后查询 3–5 ms），但 16 KB 回复封顶被 GA 10 KB 截断可见 3/4（`limit=3` 时 4/4）；Native grep 脚本 5,799 B / 404 ms 4/4。
- **D 5 命令批量排障**：CM batch 1 call 7,495 B 5/5；Native 直跑 5 call 58,927 B 0/5；重定向+脚本 2 call 3,866 B 5/5。
- 使用建议：经 GA `code_run` 调用时 `render_search` 用 `limit<=3`（避免 16 KB 回复被 GA 10 KB 截断）；小输出单次任务不必走 CM；多命令/多查询批量最能体现 CM 价值。

## 与 GA 现有机制的关系

- `trunc_policy.py`（头尾截断）仍负责"直接返回"的文本；context_mode 用于"该进沙箱/该外置入索引"的场景。
- `.ga-output` 7 天归档可用 `ingest` 变成可搜索来源，过期后 `purge`/重索引即可。
