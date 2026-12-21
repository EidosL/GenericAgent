"""Browser wrapper contracts without importing GA, keys, or starting servers."""
import ast
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[1]


class Driver:
    default_session_id = 'tab-A'

    def __init__(self, response):
        self.response = response

    def get_session_dict(self):
        return {'tab-A': 'https://example.invalid'}

    def execute_js(self, script):
        if isinstance(self.response, Exception):
            raise self.response
        return self.response


def run(response, no_monitor=True):
    tree = ast.parse((ROOT / 'simphtml.py').read_text(encoding='utf-8-sig'))
    node = next(n for n in tree.body if isinstance(n, ast.FunctionDef)
                and n.name == 'execute_js_rich')
    sleeps = []
    env = {
        'time': SimpleNamespace(sleep=sleeps.append), 'print': lambda *a: None,
        'temp_monitor_js': '', 'get_html': lambda *a, **kw: '<p>same</p>',
        'get_temp_texts': lambda *a: [],
        'find_changed_elements': lambda *a: {'changed': 0},
        '_GA_HELPERS_JS': '/* helper prelude */',
        '_ga_is_cmd_envelope': lambda s: False,
        '_ga_split_phases': lambda s: [s],
        '_ga_persist_shots': lambda v: (v, 0),
    }
    exec(compile(ast.Module(body=[node], type_ignores=[]), 'simphtml.py', 'exec'), env)
    return env['execute_js_rich']('1+1', Driver(response), no_monitor=no_monitor), sleeps


@pytest.mark.parametrize('data', [None, False, 0, '', [], {}, 'ok'])
@pytest.mark.parametrize('no_monitor', [False, True])
def test_received_data_including_falsy_values(data, no_monitor):
    out, sleeps = run({'data': data}, no_monitor)
    assert out['js_return'] == data and out['status'] == 'success'
    assert out['execution_status'] == 'result_received'
    assert sleeps == ([] if no_monitor else [1])


@pytest.mark.parametrize('message', [
    'No response data in 15s (ACK received, script may still be running)',
    'No response data in 15s (no ACK, script may not have been delivered)',
    'Session tab-A no response in 15s (delivered but no result)',
    'Session tab-A no response in 15s (script not polled)',
])
@pytest.mark.parametrize('no_monitor', [False, True])
def test_missing_result_is_explicitly_unverifiable(message, no_monitor):
    out, _ = run({'result': message}, no_monitor)
    assert out['status'] == 'success'  # Legacy wrapper status, not action success.
    assert out['js_return'] == message
    assert out['execution_status'] == 'unverifiable'
    assert out['execution_note']


@pytest.mark.parametrize('response', [{}, {'result': 'reloaded', 'closed': 1}])
def test_empty_or_reload_receipt_is_not_a_script_result(response):
    out, _ = run(response)
    assert out['execution_status'] == 'unverifiable'
    assert out.get('reloaded', False) == bool(response.get('closed'))


@pytest.mark.parametrize('message', ['script failed', ''])
def test_exception_is_failed_even_when_message_is_empty(message):
    out, _ = run(RuntimeError(message))
    assert out['status'] == 'failed'
    assert out['execution_status'] == 'failed'


def test_new_tabs_metadata_preserved():
    tabs = [{'id': 'tab-B', 'url': 'https://example.invalid/new'}]
    out, _ = run({'data': 2, 'newTabs': tabs})
    assert out['newTabs'] == tabs and out['tab_id'] == 'tab-A'
