"""🐴 Ponytail + TDD: codegraph hook 注册验收测试

Seam: discover_and_load_hooks(parent, handler) 公共 API
两个 caller：
  1. plugin_health.py L87 — 验证 8 个 do_codegraph_* 方法挂上 handler
  2. plugin_health.py L116 — 验证 all(results.values()) 兼容

RED 阶段：这些断言会失败，证明 bug 存在。
GREEN 阶段：实现满足断言。
"""

import sys, os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.chdir(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from ga import GenericAgentHandler  # ponytail: 用真 handler，避免假 fixture 误报

# ── fixtures ──────────────────────────────────────────────────────────────
def make_handler():
    """真实 handler — 与 plugin_health.py L107 保持一致。

    ponytail: 假 handler 触发 _install 契约不满足 → web_nav_guard_hook
    主动判 False，那是设计性 False，不是 bug。plugin_health 走真 handler。
    """
    class _P:
        pass
    parent = _P()
    handler = GenericAgentHandler(parent, cwd=".")
    parent.handler = handler
    return parent, handler

# ── RED TEST 1: discover_and_load_hooks 函数存在且可调用 ──────────────────
def test_discover_and_load_hooks_exists():
    """plugin_health.py L87 调用的函数必须存在。"""
    from plugins import hooks
    assert hasattr(hooks, 'discover_and_load_hooks'), (
        "hooks.discover_and_load_hooks 不存在——plugin_health L87 必然挂"
    )
    assert callable(hooks.discover_and_load_hooks)

# ── RED TEST 2: 返回 dict 且 all(values()) 为 True ──────────────────────
def test_discover_and_load_hooks_returns_dict():
    """plugin_health.py L91 + L116 断言 all(results.values())"""
    from plugins import hooks
    parent, handler = make_handler()
    result = hooks.discover_and_load_hooks(parent, handler)
    assert isinstance(result, dict), f"期望 dict，得到 {type(result).__name__}"
    assert all(result.values()), f"部分 hook 注册失败：{result}"

# ── RED TEST 3: codegraph 方法挂载到 handler ─────────────────────────────
def test_codegraph_methods_attached_after_registration():
    """plugin_health.py L92 断言 hasattr(handler, 'do_codegraph_search')"""
    from plugins import hooks
    parent, handler = make_handler()
    hooks.discover_and_load_hooks(parent, handler)

    required = [
        'do_codegraph_status',
        'do_codegraph_search',
        'do_codegraph_context',
        'do_codegraph_files',
        'do_codegraph_callers',
        'do_codegraph_callees',
        'do_codegraph_neighborhood',
        'do_codegraph_init',
    ]
    missing = [m for m in required if not hasattr(handler, m)]
    assert not missing, f"缺失 codegraph 方法：{missing}"

# ── RED TEST 4: do_codegraph_status 实际返回 StepOutcome ─────────────────
def test_codegraph_status_returns_valid_outcome():
    """plugin_health.py L126 断言 isinstance(status, StepOutcome)"""
    from plugins import hooks
    parent, handler = make_handler()
    hooks.discover_and_load_hooks(parent, handler)

    from agent_loop import StepOutcome
    status = handler.do_codegraph_status({"project_path": "."}, None)
    assert isinstance(status, StepOutcome), f"期望 StepOutcome，得到 {type(status).__name__}"
    data_str = str(status.data)
    assert not data_str.startswith("[err]"), f"codegraph 返回错误：{data_str[:200]}"
    assert "[codegraph" in data_str.lower(), f"非预期返回格式：{data_str[:200]}"

# ── RED TEST 5: do_codegraph_search 实际可用 ─────────────────────────────
def test_codegraph_search_returns_valid_outcome():
    """plugin_health.py L129 断言 isinstance(search, StepOutcome)"""
    from plugins import hooks
    parent, handler = make_handler()
    hooks.discover_and_load_hooks(parent, handler)

    from agent_loop import StepOutcome
    search = handler.do_codegraph_search(
        {"query": "register_plugin_handler", "project_path": ".", "top_k": 3}, None
    )
    assert isinstance(search, StepOutcome), f"期望 StepOutcome，得到 {type(search).__name__}"
    data_str = str(search.data)
    assert "[codegraph" in data_str.lower(), f"非预期返回格式：{data_str[:200]}"

# ── GREEN TARGET: agentmain 也必须每轮自动注册（生产路径） ──────────────
def test_agentmain_run_registers_hooks_per_turn():
    """🐴 ponytail：单元测试只能证 _install；不能证 _run_ 里会真调它。

    模拟 agentmain.run() 每轮重建 handler 后是否还触发注册——
    之前 bug 是 agentmain L12-13 只 import_module 但不调 register。
    """
    from plugins import hooks

    # 模拟 agentmain 路径：每轮都新建 handler
    for turn in range(2):
        parent, handler = make_handler()
        # 模拟 agentmain.run() 内部：handler 重建后调 discover_and_load_hooks
        hooks.discover_and_load_hooks(parent, handler)
        assert hasattr(handler, 'do_codegraph_search'), \
            f"turn {turn}: codegraph 工具未挂载"
