import asyncio
import copy
import json

import httpx

from app.models import Generation
from app.prefixes import explicit_cache, request_messages, root_messages, text_message
from app.provider import APIProvider


def test_stable_sources_precede_changing_round_context():
    docs=[dict(name='b.md',content='B'),dict(name='a.md',content='A')]
    first=root_messages(dict(documents=docs,answers=[],round=1))
    second=root_messages(dict(documents=docs[::-1],answers=[{'choice':'a'}],round=2))
    assert first[:2]==second[:2]
    assert first[2]!=second[2]


def test_recursive_parent_prefixes_are_immutable_and_siblings_isolated(monkeypatch):
    monkeypatch.setenv('LLM_API_KEY','test-key')
    monkeypatch.setenv('LLM_MODEL','test-model')
    monkeypatch.setenv('LLM_CACHE_MODE','explicit')
    requests=[]
    def respond(request):
        body=json.loads(request.content)
        requests.append(body)
        assert body['prompt_cache_options']=={'mode':'explicit','ttl':'30m'}
        assert sum(isinstance(m['content'],list) for m in body['messages'])<=4
        return httpx.Response(200,json={'choices':[{'message':{'content':Generation(summary=f'Node {len(requests)}').model_dump_json()}}],
            'usage':{'prompt_tokens':1000,'prompt_tokens_details':{'cached_tokens':800},'completion_tokens':40}})
    client=httpx.AsyncClient
    monkeypatch.setattr('app.provider.httpx.AsyncClient',lambda **kw:client(transport=httpx.MockTransport(respond),**kw))
    root=root_messages({'documents':[{'name':'input.md','content':'Plan'}]})
    original=copy.deepcopy(root)
    async def generate(history,branch):
        result,usage=await APIProvider().generate('expand',{'_history':history+[text_message('user',branch)]})
        assert usage['cached_input_tokens']==800
        return usage['_conversation']
    async def run():
        docs=await generate(root,'PREPARE')
        a=await generate(docs,'Hypothetical A')
        b=await generate(docs,'Hypothetical B')
        aa=await generate(a,'Hypothetical AA')
        ab=await generate(a,'Hypothetical AB')
        aaa=await generate(aa,'Hypothetical AAA')
        assert a[:len(docs)]==b[:len(docs)]==docs
        assert aa[:len(a)]==ab[:len(a)]==a
        assert aaa[:len(aa)]==aa
        assert not any('Hypothetical B' in m['content'] for m in aaa)
        assert request_messages(aa,True) != aa
    asyncio.run(run())
    assert root==original
    assert requests[3]['messages'][:-1]==requests[4]['messages'][:-1]


def test_auto_cache_does_not_send_new_fields_to_unknown_providers(monkeypatch):
    monkeypatch.setenv('LLM_CACHE_MODE','auto')
    assert explicit_cache('gpt-5.6','https://api.openai.com/v1')
    assert not explicit_cache('custom-model','https://api.openai.com/v1')
    assert not explicit_cache('gpt-5.6','https://compat.example/v1')
    assert not explicit_cache('gpt-4.1','https://api.openai.com/v1')
    history=[text_message('system','schema'),text_message('user','docs'),text_message('user','task')]
    assert request_messages(history,False)==history
