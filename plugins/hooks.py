import os
import sys
import importlib

# 模块级注册表: event_name -> [callback, ...]
_registry = {}
_PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def register(event):
    def decorator(fn):
        _registry.setdefault(event, []).append(fn)
        return fn
    return decorator


def trigger(event, ctx: dict):
    for fn in _registry.get(event, []):
        try:
            r = fn(ctx)
            if isinstance(r, dict):
                ctx = r
        except Exception as e:
            sys.stderr.write(f"[hooks] {event} callback error: {e}\n")
    return ctx


def unregister(event, fn):
    try:
        _registry[event] = [f for f in _registry[event] if f is not fn]
    except KeyError:
        pass


def clear(event=None):
    if event:
        _registry.pop(event, None)
    else:
        _registry.clear()


def has(event):
    return bool(_registry.get(event))


def discover_and_load(plugin_dir=None):
    if plugin_dir is None:
        plugin_dir = os.path.join(_PROJECT_ROOT, 'plugins')
    if not os.path.isdir(plugin_dir):
        return
    parent = os.path.dirname(plugin_dir)
    if parent not in sys.path:
        sys.path.insert(0, parent)
    for fn in sorted(os.listdir(plugin_dir)):
        if fn.startswith('_') or not fn.endswith('.py'):
            continue
        name = fn[:-3]
        load(name)


def load(name):
    try:
        importlib.import_module(f'plugins.{name}')
        return True
    except Exception as e:
        sys.stderr.write(f"[hooks] plugin '{name}' load failed: {e}\n")
        return False


# ponytail: 窄白名单——只自动 register 已知稳定的 hook；不扫整目录，避免
# 新 plugin 静默注入 handler。需要额外 hook 的调用方显式传 enabled=（见 agentmain Patch E）。
DEFAULT_ENABLED_PLUGINS = ('semble_hook', 'codegraph_hook')
DEFAULT_ENABLED_HOOKS = DEFAULT_ENABLED_PLUGINS  # 兼容旧名

_loaded_plugins = {}                # name -> module（import 只做一次）
_registered_targets = {}            # name -> 已注册的 handler/target（同一 target 只注册一次）
_registered_without_target = set()  # name -> 无 target 的全局注册已完成


def load_plugin(name, parent=None, handler=None):
    """import 一次插件，并按 target 幂等 register。

    ponytail: register 返回 falsy（如 web_nav_guard 需要真 handler）时不记缓存，
    下一次带真 handler 调用会重试；registrable 以 handler 优先、否则 parent 为目标。
    """
    mod = _loaded_plugins.get(name)
    if mod is None:
        try:
            mod = importlib.import_module(f'plugins.{name}')
        except Exception as e:
            sys.stderr.write(f"[hooks] plugin '{name}' load failed: {e}\n")
            return False
        _loaded_plugins[name] = mod
    target = handler if handler is not None else parent
    if target is None:
        if name in _registered_without_target:
            return True
    elif _registered_targets.get(name) is target:
        return True
    reg = getattr(mod, 'register', None)
    ok = True
    try:
        if callable(reg):
            r = reg(parent, handler)
            ok = True if r is None else bool(r)
    except Exception as e:
        sys.stderr.write(f"[hooks] {name} register failed: {e}\n")
        ok = False
    if ok:
        if target is None:
            _registered_without_target.add(name)
        else:
            _registered_targets[name] = target
    return ok


def discover_and_load_hooks(parent=None, handler=None, plugin_dir=None, enabled=None):
    """按白名单 import + register 插件 hook。plugin_health.py / agentmain Patch E 共用。

    ponytail: enabled 缺省用窄白名单 DEFAULT_ENABLED_PLUGINS；调用方可显式追加。
    返回 {plugin: bool} 以兼容 plugin_health.py 的 `all(... .values())` 断言。
    """
    if plugin_dir is None:
        plugin_dir = os.path.join(_PROJECT_ROOT, 'plugins')
    names = tuple(enabled) if enabled is not None else DEFAULT_ENABLED_PLUGINS
    if plugin_dir and os.path.isdir(plugin_dir):
        parent_dir = os.path.dirname(os.path.abspath(plugin_dir))
        if parent_dir not in sys.path:
            sys.path.insert(0, parent_dir)
    result = {}
    for name in names:
        if plugin_dir and not os.path.isfile(os.path.join(plugin_dir, f'{name}.py')):
            sys.stderr.write(f"[hooks] plugin '{name}' missing in {plugin_dir}\n")
            result[name] = False
            continue
        result[name] = load_plugin(name, parent, handler)
    return result