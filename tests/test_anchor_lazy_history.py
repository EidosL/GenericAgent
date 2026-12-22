"""Exercise production methods without importing GUI, credentials or plugins."""
import ast
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[1]


def load_methods():
    tree = ast.parse((ROOT / 'ga.py').read_text(encoding='utf-8'))
    cls = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == 'GenericAgentHandler')
    nodes = [n for n in cls.body if isinstance(n, ast.FunctionDef) and n.name in ('_fold_earlier', '_get_anchor_prompt')]
    ns = {}
    exec(compile(ast.Module(body=nodes, type_ignores=[]), 'ga.py', 'exec'), ns)
    return ns


METHODS = load_methods()


def handler(turn, history, key='', verbose=False):
    obj = SimpleNamespace(current_turn=turn, history_info=history,
                          working={'key_info': key}, parent=SimpleNamespace(verbose=verbose))
    obj._fold_earlier = lambda lines: METHODS['_fold_earlier'](obj, lines)
    obj.printed = []
    obj.print = obj.printed.append
    return obj


def reference(obj, skip=False):
    if skip:
        return '\n'
    h = obj.history_info
    earlier = f'<earlier_context>\n{obj._fold_earlier(h[:-30])}\n</earlier_context>\n' if len(h) > 30 and obj.current_turn % 4 == 1 else ''
    joined = '\n'.join(h[-30:])
    history = f'<history>\n{joined}\n</history>' if obj.current_turn % 2 == 1 else ''
    prompt = f'\n### [WORKING MEMORY]\n{earlier}{history}\nCurrent turn: {obj.current_turn}\n'
    if obj.working.get('key_info'):
        prompt += f"\n<key_info>{obj.working.get('key_info')}</key_info>"
    return prompt


@pytest.mark.parametrize('turn', range(1, 10))
@pytest.mark.parametrize('length', [0, 1, 29, 30, 31, 300])
@pytest.mark.parametrize('key', ['', '状态🙂\n<key_info>quoted</key_info>'])
def test_exact_prompt(turn, length, key, monkeypatch):
    # Steering card disabled -> anchor prompt falls back to inline <key_info>.
    monkeypatch.setenv('GA_STEERING_CARD', '0')
    lines = [('[USER] 请求' if i % 7 == 0 else '[Agent] 验证🙂') + str(i) for i in range(length)]
    obj = handler(turn, lines, key, verbose=True)
    before = list(lines)
    result = METHODS['_get_anchor_prompt'](obj)
    assert result == reference(obj)
    assert obj.printed == [result]
    assert lines == before


def test_steering_enabled_key_info_rides_ephemeral_tail(monkeypatch):
    # With the steering card on, key_info is delivered by the Ephemeral tail,
    # so the anchor prompt must not duplicate it inline.
    monkeypatch.setenv('GA_STEERING_CARD', '1')
    obj = handler(1, ['[USER] x'], 'SECRET-KEY-INFO', verbose=True)
    result = METHODS['_get_anchor_prompt'](obj)
    assert 'SECRET-KEY-INFO' not in result and '<key_info>' not in result


def test_skip_does_not_access_state():
    assert METHODS['_get_anchor_prompt'](object(), skip=True) == '\n'


def test_even_turn_does_not_slice_unused_history():
    class History(list):
        def __getitem__(self, item):
            if isinstance(item, slice):
                raise AssertionError('unused history sliced')
            return super().__getitem__(item)
    obj = handler(2, History(['[Agent] 保留原始证据'] * 40))
    assert '<history>' not in METHODS['_get_anchor_prompt'](obj)
