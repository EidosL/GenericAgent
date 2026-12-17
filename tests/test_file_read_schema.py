"""Schema/handler contract for the existing opt-in keyword reader."""
import ast
import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize('name', ['tools_schema.json', 'tools_schema_cn.json'])
def test_keyword_is_optional_string(name):
    tools = json.loads((ROOT / 'assets' / name).read_text(encoding='utf-8'))
    spec = next(t['function'] for t in tools if t['function']['name'] == 'file_read')
    params = spec['parameters']
    assert params['properties']['keyword']['type'] == 'string'
    assert 'keyword' not in params.get('required', [])
    assert 'default' not in params['properties']['keyword']


def test_handler_forwards_keyword_without_changing_defaults():
    tree = ast.parse((ROOT / 'ga.py').read_text(encoding='utf-8'))
    method = next(n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name == 'do_file_read')
    calls = []
    def read(path, **kw):
        calls.append((path, kw))
        return 'content'
    env = dict(file_read=read, _arg=lambda a, k, d, t: t(a.get(k, d)),
               smart_format=lambda s, **kw: s, log_memory_access=lambda p: None,
               StepOutcome=lambda result, **kw: result)
    exec(compile(ast.Module(body=[method], type_ignores=[]), '<handler>', 'exec'), env)
    class Handler:
        _get_abs_path = lambda self, p: p
        _get_tool_maxlen = lambda self, n, args: n
        _get_anchor_prompt = lambda self, **kw: ''
    for extra in [{}, {'keyword': 'Needle', 'start': 3, 'count': 9}]:
        gen = env['do_file_read'](Handler(), {'path': 'sample.txt', **extra}, None)
        list(gen)
    assert calls == [('sample.txt', dict(start=1, keyword=None, count=200, show_linenos=True)),
                     ('sample.txt', dict(start=3, keyword='Needle', count=9, show_linenos=True))]


def test_real_reader_keyword_contract(tmp_path):
    import collections
    import difflib
    import itertools
    import os
    tree = ast.parse((ROOT / 'ga.py').read_text(encoding='utf-8'))
    nodes = [n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name in ('file_read', '_scan_files')]
    env = dict(os=os, itertools=itertools, collections=collections, difflib=difflib, _read_dirs=set())
    exec(compile(ast.Module(body=nodes, type_ignores=[]), '<real-reader>', 'exec'), env)
    read = env['file_read']
    path = tmp_path / 'sample.txt'
    path.write_text('before\nNeEdLe first\nafter\nneedle second\n', encoding='utf-8')
    out = read(path, keyword='needle', count=3)
    assert '1|before' in out and '2|NeEdLe first' in out and '3|after' in out
    assert '4|needle second' not in out
    assert '4|needle second' in read(path, start=3, keyword='needle', count=1)
    assert 'not found' in read(path, keyword='absent', count=2)
    assert '1|before' in read(path, keyword='absent', count=2)
    assert read(path, keyword='', count=2) == read(path, count=2)
    path.write_text('前文\n中文目标\n后文\n', encoding='utf-8')
    assert '2|中文目标' in read(path, keyword='目标', count=3)
