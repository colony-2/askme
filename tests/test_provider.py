import asyncio
import json

import httpx
import pytest

from app.models import Generation
from app.provider import APIProvider, ProviderError


def test_api_protocol_and_bounded_repair(monkeypatch):
    monkeypatch.setenv('LLM_API_KEY', 'test-secret')
    monkeypatch.setenv('LLM_MODEL', 'test-model')
    monkeypatch.setenv('LLM_BASE_URL', 'https://api.test/v1')
    calls = []
    def handler(request):
        calls.append(request)
        assert request.headers['authorization'] == 'Bearer test-secret'
        body = json.loads(request.content)
        assert body['model'] == 'test-model'
        assert body['response_format'] == {'type':'json_object'}
        assert str(request.url) == 'https://api.test/v1/chat/completions'
        content = 'invalid' if len(calls) == 1 else Generation(summary='Valid').model_dump_json()
        return httpx.Response(200, json={'choices':[{'message':{'content':content}}], 'usage':{'prompt_tokens':50,'completion_tokens':10}})
    original = httpx.AsyncClient
    monkeypatch.setattr('app.provider.httpx.AsyncClient', lambda **kwargs: original(transport=httpx.MockTransport(handler), **kwargs))
    result, usage = asyncio.run(APIProvider().generate('bootstrap', {'documents':[]}))
    assert result.summary == 'Valid'
    assert usage['repair_attempts'] == 1
    assert usage['input_tokens'] == 100
    assert len(calls) == 2


def test_http_errors_do_not_expose_credentials_or_raw_body(monkeypatch):
    monkeypatch.setenv('LLM_API_KEY','private-key')
    monkeypatch.setenv('LLM_MODEL','model')
    original = httpx.AsyncClient
    monkeypatch.setattr('app.provider.httpx.AsyncClient', lambda **kwargs: original(transport=httpx.MockTransport(lambda req: httpx.Response(401,text='private-key sensitive source text')), **kwargs))
    with pytest.raises(ProviderError) as result:
        asyncio.run(APIProvider().generate('bootstrap',{}))
    assert '401' in str(result.value)
    assert 'private-key' not in str(result.value)
    assert 'sensitive source' not in str(result.value)


def test_four_choice_generation_is_repaired_to_reserve_down(monkeypatch):
    from app.provider import question
    monkeypatch.setenv('LLM_API_KEY', 'test-secret')
    monkeypatch.setenv('LLM_MODEL', 'test-model')
    calls = []
    card = question('archive', 'Jobs', 'What should archiving do?',
                    [('keep', 'Keep jobs running'), ('stop', 'Stop new jobs'),
                     ('pause', 'Pause all jobs'), ('ask', 'Ask each time')], ['source.md'])
    def handler(request):
        body = json.loads(request.content)
        calls.append(body)
        if len(calls) == 2:
            assert 'at most 3' in body['messages'][-1]['content']
            card['options'].pop()
        return httpx.Response(200, json={'choices': [{'message': {'content': json.dumps({
            'summary': 'Choices ready', 'questions': [card]})}}]})
    original = httpx.AsyncClient
    monkeypatch.setattr('app.provider.httpx.AsyncClient', lambda **kwargs: original(transport=httpx.MockTransport(handler), **kwargs))
    result, usage = asyncio.run(APIProvider().generate('bootstrap', {'documents': []}))
    assert len(result.questions[0].options) == 3
    assert usage['repair_attempts'] == 1
    assert len(calls) == 2
