import asyncio

import httpx
import pytest

from app.engine import Engine
from app.models import Generation, NewSession
from app.store import Store
from app.usage import current_usage_reporter


def response(content, input_tokens=100, cached=40, output=10):
    usage = {'prompt_tokens': input_tokens, 'completion_tokens': output}
    if cached is not None:
        usage['prompt_tokens_details'] = {'cached_tokens': cached}
    return httpx.Response(200, json={'choices': [{'message': {'content': content}}], 'usage': usage})


@pytest.fixture
def api_engine(tmp_path, monkeypatch):
    monkeypatch.setenv('LLM_API_KEY', 'test-secret')
    monkeypatch.setenv('LLM_MODEL', 'usage-test')
    monkeypatch.delenv('LLM_DEBUG_DIR', raising=False)
    store = Store(tmp_path / 'usage.sqlite3')
    engine = Engine(store)
    state = engine.create(NewSession(provider='api'))
    yield engine, state['id']
    store.close()


def install_handler(monkeypatch, handler):
    original = httpx.AsyncClient
    monkeypatch.setattr('app.provider.httpx.AsyncClient', lambda **kwargs: original(
        transport=httpx.MockTransport(handler), **kwargs))


def test_usage_includes_repair_without_double_counting(api_engine, monkeypatch):
    engine, sid = api_engine
    responses = iter([response('invalid', 100, 40, 10),
                      response(Generation(summary='Ready').model_dump_json(), 160, 100, 30)])
    install_handler(monkeypatch, lambda req: next(responses))
    asyncio.run(engine.run_job(sid, 'bootstrap'))
    job, = engine.public(engine.store.get(sid))['usage_history']
    assert job['status'] == 'complete'
    assert (job['input_tokens'], job['cached_input_tokens'], job['output_tokens']) == (120, 140, 40)
    assert job['http_requests'] == 2 and job['repair_attempts'] == 1
    assert [a['status'] for a in job['usage_attempts']] == ['invalid_output', 'complete']
    assert not any(job['usage_missing'].values())
    assert current_usage_reporter.get() is None


@pytest.mark.parametrize('failure', ['invalid_output', 'invalid_source', 'timeout'])
def test_failed_cycles_keep_reported_usage(api_engine, monkeypatch, failure):
    engine, sid = api_engine
    calls = []
    def handler(req):
        calls.append(req)
        if failure == 'timeout' and len(calls) == 2:
            raise httpx.ReadTimeout('Timeout')
        if failure == 'invalid_source':
            content = Generation(summary='Wrong source', findings=[{
                'text': 'Reported information', 'sources': ['not-supplied.md'], 'status': 'reported'}]).model_dump_json()
        else:
            content = 'invalid'
        return response(content)
    install_handler(monkeypatch, handler)
    asyncio.run(engine.run_job(sid, 'bootstrap'))
    state = engine.store.get(sid)
    job, = engine.public(state)['usage_history']
    assert job['status'] == 'failed'
    paid_responses = 2 if failure == 'invalid_output' else 1
    assert job['input_tokens'] == 60 * paid_responses
    assert job['total_input_tokens'] == 100 * paid_responses
    assert job['cached_input_tokens'] == 40 * paid_responses
    assert job['output_tokens'] == 10 * paid_responses
    assert job['usage_missing']['input_tokens'] == (1 if failure == 'timeout' else 0)
    assert any(e['kind'] == 'generation_usage' for e in engine.store.events(sid))


@pytest.mark.parametrize('cached', [None, 0])
def test_missing_cache_usage_is_not_zero(api_engine, monkeypatch, cached):
    engine, sid = api_engine
    install_handler(monkeypatch, lambda req: response(Generation(summary='Ready').model_dump_json(), cached=cached))
    asyncio.run(engine.run_job(sid, 'bootstrap'))
    job, = engine.public(engine.store.get(sid))['usage_history']
    assert job['cached_input_tokens'] == cached
    assert job['usage_missing']['cached_input_tokens'] == (1 if cached is None else 0)


def test_cancelled_repair_retains_usage_from_first_response(api_engine, monkeypatch):
    engine, sid = api_engine
    async def scenario():
        repair_started = asyncio.Event()
        calls = []
        async def handler(req):
            calls.append(req)
            if len(calls) == 1:
                return response('invalid')
            repair_started.set()
            await asyncio.Event().wait()
        install_handler(monkeypatch, handler)
        task = asyncio.create_task(engine.run_job(sid, 'bootstrap'))
        await asyncio.wait_for(repair_started.wait(), 2)
        task.cancel()
        await task
    asyncio.run(scenario())
    job, = engine.public(engine.store.get(sid))['usage_history']
    assert job['status'] == 'interrupted'
    assert job['input_tokens'] == 60
    assert job['total_input_tokens'] == 100
    assert job['usage_missing']['input_tokens'] == 1
    assert [a['status'] for a in job['usage_attempts']] == ['invalid_output', 'interrupted']


def test_old_jobs_keep_unknown_cache_counts(api_engine):
    engine, sid = api_engine
    state = engine.store.get(sid)
    state['jobs'] = [{'id': 'old', 'kind': 'bootstrap', 'status': 'complete',
                      'input_tokens': 500, 'output_tokens': 50}]
    job, = engine.public(state)['usage_history']
    assert job['input_tokens'] is None
    assert job['total_input_tokens'] == 500
    assert 'cached_input_tokens' not in job


def test_uncached_counts_require_matching_request_evidence():
    from app.usage import billing_usage
    raw = dict(input_tokens=300,cached_input_tokens=40,usage_attempts=[
        dict(input_tokens=100,cached_input_tokens=40),
        dict(input_tokens=200,cached_input_tokens=None)])
    shown=billing_usage(raw)
    assert shown['input_tokens']==60  # Not 300 - 40: second cache count is unknown.
    assert shown['usage_missing']['input_tokens']==1
    assert shown['total_input_tokens']==300
    assert raw['input_tokens']==300  # Preserve original evidence.
    assert shown['usage_attempts'][1]['input_tokens'] is None
    assert billing_usage(dict(input_tokens=300,cached_input_tokens=300))['input_tokens']==0
    assert billing_usage(dict(input_tokens=100,cached_input_tokens=200))['input_tokens'] is None
