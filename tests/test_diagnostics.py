import asyncio
import json
import stat

import httpx

from app.diagnostics import Trace, current_trace
from app.engine import Engine
from app.models import Generation, NewSession
from app.store import Store


def test_failed_api_generation_preserves_response_and_exact_validation_error(tmp_path, monkeypatch):
    monkeypatch.setenv('LLM_DEBUG_DIR', str(tmp_path / 'debug'))
    monkeypatch.setenv('LLM_API_KEY', 'secret-not-for-logs')
    monkeypatch.setenv('LLM_MODEL', 'test-model')
    output = Generation(summary='Result', findings=[{
        'text': 'An agreement is referenced.', 'source': 'design.md', 'status': 'reported'}])
    original = httpx.AsyncClient
    def handler(request):
        assert request.headers['authorization'] == 'Bearer secret-not-for-logs'
        return httpx.Response(200, headers={'x-request-id':'provider-request-123'}, json={
            'choices': [{'message': {'content': output.model_dump_json()}}],
            # Even accidental echoes of the actual key are redacted from the raw body.
            'debug_echo': 'secret-not-for-logs',
            'usage': {'prompt_tokens': 100, 'completion_tokens': 50}})
    monkeypatch.setattr('app.provider.httpx.AsyncClient', lambda **kwargs: original(transport=httpx.MockTransport(handler), **kwargs))
    store = Store(tmp_path / 'sessions.sqlite3')
    try:
        engine = Engine(store)
        state = engine.create(NewSession(provider='api'))
        asyncio.run(engine.run_job(state['id'], 'bootstrap'))
        state = store.get(state['id'])
        job = state['jobs'][-1]
        folder = tmp_path / 'debug' / state['id'] / job['id']
        assert job['status'] == 'failed'
        assert job['debug_dir'] == str(folder)
        failure = json.loads((folder / 'failure.json').read_text())
        assert failure['details'] == {
            'field': 'findings[0].sources', 'received': ['design.md'], 'unknown': ['design.md'],
            'allowed': ['review_acceptance.md', 'review_design.md', 'review_one-pager.md']}
        assert 'validate_result' in failure['traceback']
        response = json.loads((folder / 'response-01.json').read_text())
        assert response['request_id'] == 'provider-request-123'
        assert json.loads(response['raw_body'])['debug_echo'] == '[REDACTED]'
        assert json.loads((folder / 'generation.json').read_text())['output']['findings'][0]['sources'] == ['design.md']
        assert json.loads((folder / 'context.json').read_text())['kind'] == 'bootstrap'
        request = json.loads((folder / 'request-01.json').read_text())
        assert request['body']['model'] == 'test-model'
        for path in folder.glob('*.json'):
            assert 'secret-not-for-logs' not in path.read_text()
            assert stat.S_IMODE(path.stat().st_mode) == 0o600
        assert current_trace.get() is None
    finally:
        store.close()


def test_tracing_is_disabled_by_default(tmp_path, monkeypatch):
    monkeypatch.delenv('LLM_DEBUG_DIR', raising=False)
    monkeypatch.chdir(tmp_path)
    trace = Trace('session', 'job')
    trace.write('context.json', {'secret': 'contents'})
    assert trace.path is None
    assert not list(tmp_path.iterdir())


def test_trace_write_failure_does_not_fail_generation(tmp_path, monkeypatch, caplog):
    blocked = tmp_path / 'file-not-directory'
    blocked.write_text('existing')
    monkeypatch.setenv('LLM_DEBUG_DIR', str(blocked))
    Trace('session', 'job').write('context.json', {'value': 'contents'})
    assert 'debug_log_failed' in caplog.text
    assert blocked.read_text() == 'existing'
