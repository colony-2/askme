"""Provider-native files: exact bytes, durable uploads, branching, and token usage."""
import asyncio
import copy
import io
import json
import zipfile

import httpx
import pytest
from fastapi.testclient import TestClient

from app.attachments import save_file, get_file
from app.engine import Engine
from app.main import create_app
from app.models import Generation, NewSession
from app.prefixes import root_messages, text_message
from app.provider import APIProvider, ProviderError
from app.store import Store
from app.usage import billing_usage


@pytest.fixture
def files(tmp_path, monkeypatch):
    monkeypatch.setenv('LLM_API_KEY', 'file-test-key')
    monkeypatch.setenv('LLM_MODEL', 'gpt-5.6')
    monkeypatch.setenv('LLM_CACHE_MODE', 'explicit')
    monkeypatch.delenv('LLM_BASE_URL', raising=False)
    store = Store(tmp_path/'files.db')
    yield store
    store.close()


def result(text=None):
    return httpx.Response(200, json={'status':'completed', 'output':[{
        'type':'message', 'content':[{'type':'output_text', 'text': text or Generation(summary='Prepared').model_dump_json()}]}],
        'usage':{'input_tokens':1000,'input_tokens_details':{'cached_tokens':700},'output_tokens':50}})


def install(monkeypatch, handler):
    original = httpx.AsyncClient
    monkeypatch.setattr('app.provider.httpx.AsyncClient', lambda **kw: original(transport=httpx.MockTransport(handler), **kw))


def test_original_binary_roundtrip_and_export_without_extraction(tmp_path):
    raw = b'PK\x03\x04\x00\xff original office bytes'
    with TestClient(create_app(tmp_path/'binary.db')) as client:
        response = client.post('/api/files?name=Plan%20(v2).docx', content=raw)
        assert response.status_code == 200
        doc = response.json()
        assert doc['size']==len(raw) and doc['name']=='Plan (v2).docx'
        assert client.post('/api/files?name=Plan%20(v2).docx',content=raw).json()['attachment_id']==doc['attachment_id']
        assert client.get('/api/files/'+doc['attachment_id']).content==raw
        assert client.get('/api/sessions').json()==[]  # Saving files starts no generation.
        created=client.post('/api/sessions',json={'documents':[{'name':doc['name'],'attachment_id':doc['attachment_id']}]}).json()
        assert created['originals'][0]['attachment_id']==doc['attachment_id']
        assert 'sha256' in created['originals'][0]
        exported=zipfile.ZipFile(io.BytesIO(client.get('/api/sessions/'+created['id']+'/export').content))
        assert exported.read('originals/'+doc['name'])==raw
        assert client.post('/api/files?name=../escape.pdf',content=raw).status_code==409
        assert client.post('/api/files?name=empty.pdf',content=b'').status_code==409
        assert client.post('/api/sessions',json={'documents':[{'name':'renamed.docx','attachment_id':doc['attachment_id']}]}).status_code==409


def test_native_upload_reuse_parallel_branches_restart_and_usage(files, monkeypatch):
    raw = b'%PDF-1.7\n\x00\xff no local decoding'
    doc = save_file(files,'plan.pdf',raw)
    history = root_messages({'documents':[doc]})
    original = copy.deepcopy(history)
    requests=[]; uploads=[]
    async def handler(req):
        if req.url.path.endswith('/files'):
            uploads.append(req)
            assert raw in req.content and b'user_data' in req.content
            await asyncio.sleep(.02)  # Siblings contend for one upload.
            return httpx.Response(200,json={'id':'file-shared'})
        assert req.url.path.endswith('/responses')
        payload=json.loads(req.content);requests.append(payload)
        assert payload['text']=={'format':{'type':'json_object'}} and payload['store'] is False
        assert payload['prompt_cache_options']=={'mode':'explicit','ttl':'30m'}
        source=payload['input'][1]['content']
        assert {'type':'input_file','file_id':'file-shared'} in source
        assert source[-1]['prompt_cache_breakpoint']=={'mode':'explicit'}
        assert payload['input'][0]['role']=='developer'
        assert 'attachment_id' not in json.dumps(source)
        return result()
    install(monkeypatch,handler)
    async def run():
        provider=APIProvider(files)
        a,b=await asyncio.gather(*[provider.generate('expand',{'_history':history+[text_message('user',branch)]}) for branch in ('A','B')])
        usage=billing_usage(a[1])
        assert (usage['input_tokens'],usage['cached_input_tokens'],usage['output_tokens'])==(300,700,50)
        assert usage['http_requests']==1  # File upload is not a token-bearing model request.
        await APIProvider(files).generate('expand',{'_history':a[1]['_conversation']+[text_message('user','AA')]})
    asyncio.run(run())
    assert len(uploads)==1 and len(requests)==3
    assert requests[0]['input'][:-1]==requests[1]['input'][:-1]
    assert history==original
    # Reopen SQLite and the provider: completed uploads survive a process restart.
    reopened=Store(files.db.execute('PRAGMA database_list').fetchone()['file'])
    try:
        asyncio.run(APIProvider(reopened).generate('prepare',{'_history':history}))
    finally: reopened.close()
    assert len(uploads)==1


def test_failed_generation_retry_and_repair_do_not_reupload(files, monkeypatch):
    doc=save_file(files,'options.xlsx',b'PK\x00binary')
    history=root_messages({'documents':[doc]})
    upload_count=0; calls=0
    def handler(req):
        nonlocal upload_count,calls
        if req.url.path.endswith('/files'):
            upload_count+=1
            return httpx.Response(200,json={'id':'file-sheet'})
        calls+=1
        if calls==1: return httpx.Response(503,json={'error':{'message':'Please retry'}})
        return result('not JSON' if calls==2 else None)
    install(monkeypatch,handler)
    with pytest.raises(ProviderError,match='503'):
        asyncio.run(APIProvider(files).generate('prepare',{'_history':history}))
    output,usage=asyncio.run(APIProvider(files).generate('prepare',{'_history':history}))
    assert output.summary=='Prepared' and upload_count==1
    assert usage['repair_attempts']==1 and usage['input_tokens']==2000


def test_upload_scope_and_provider_rejection(files, monkeypatch):
    doc=save_file(files,'custom.weird',b'\x00binary')
    history=root_messages({'documents':[doc]})
    uploads=[]
    def handler(req):
        if req.url.path.endswith('/files'):
            uploads.append(req.headers['Authorization'])
            return httpx.Response(200,json={'id':f'file-{len(uploads)}'})
        return httpx.Response(400,json={'error':{'message':'Unsupported file type custom.weird'}})
    install(monkeypatch,handler)
    for key in ['file-test-key','different-project-key']:
        monkeypatch.setenv('LLM_API_KEY',key)
        with pytest.raises(ProviderError,match='Unsupported file type'):
            asyncio.run(APIProvider(files).generate('prepare',{'_history':history}))
    assert len(uploads)==2


def test_images_are_provider_native_image_inputs(files, monkeypatch):
    doc=save_file(files,'diagram.png',b'\x89PNG\x00binary')
    def handler(req):
        if req.url.path.endswith('/files'): return httpx.Response(200,json={'id':'file-image'})
        blocks=json.loads(req.content)['input'][1]['content']
        assert {'type':'input_image','file_id':'file-image'} in blocks
        return result()
    install(monkeypatch,handler)
    asyncio.run(APIProvider(files).generate('prepare',{'documents':[doc]}))


def test_engine_persists_file_prefix_and_upload_progress(files, monkeypatch):
    from app.provider import question
    doc=save_file(files,'plan.docx',b'PK\x00original')
    engine=Engine(files)
    session=engine.create(NewSession(provider='api',documents=[{'name':doc['name'],'attachment_id':doc['attachment_id']}]))
    def handler(req):
        if req.url.path.endswith('/files'):
            return httpx.Response(200,json={'id':'file-plan'})
        generated=Generation(summary='Ready',questions=[question('choice','Behavior','Which behavior works better?',
            [('a','Keep running'),('b','Stop work')],['plan.docx'])])
        return result(generated.model_dump_json())
    install(monkeypatch,handler)
    asyncio.run(engine.run_job(session['id'],'prepare'))
    saved=files.get(session['id'])
    assert not saved['error']
    assert saved['jobs'][-1]['status']=='complete'
    assert saved['preparation']['nodes']
    kinds={event['kind'] for event in files.events(session['id'])}
    assert {'file_upload_started','file_upload_completed','generation_usage'} <= kinds
    assert 'attachment' in json.dumps(saved['preparation']['nodes'])
    assert 'file-plan' not in json.dumps(saved['preparation']['nodes'])
    assert get_file(files,doc['attachment_id'])['data']==b'PK\x00original'


def test_expired_provider_file_can_be_reuploaded_on_retry(files, monkeypatch):
    doc=save_file(files,'reference.pdf',b'%PDF-1.7\x00')
    history=root_messages({'documents':[doc]})
    uploads=[]; generations=[]
    def handler(req):
        if req.url.path.endswith('/files'):
            uploads.append(req)
            return httpx.Response(200,json={'id':f'file-{len(uploads)}'})
        generations.append(req)
        if len(generations)==1:
            return httpx.Response(400,json={'error':{'code':'file_not_found','message':'Missing file'}})
        return result()
    install(monkeypatch,handler)
    with pytest.raises(ProviderError,match='Retry to upload'):
        asyncio.run(APIProvider(files).generate('prepare',{'_history':history}))
    asyncio.run(APIProvider(files).generate('prepare',{'_history':history}))
    assert len(uploads)==2


def test_upload_failure_keeps_completed_files_for_retry(files, monkeypatch):
    docs=[save_file(files,'a.pdf',b'%PDF-1'),save_file(files,'b.docx',b'PK\x00file')]
    history=root_messages({'documents':docs})
    uploads=[]
    def handler(req):
        if req.url.path.endswith('/files'):
            uploads.append(req.content)
            if len(uploads)==2:
                return httpx.Response(503,json={'error':{'message':'Temporarily unavailable'}})
            return httpx.Response(200,json={'id':f'file-{len(uploads)}'})
        return result()
    install(monkeypatch,handler)
    with pytest.raises(ProviderError,match='Could not upload b.docx'):
        asyncio.run(APIProvider(files).generate('prepare',{'_history':history}))
    asyncio.run(APIProvider(files).generate('prepare',{'_history':history}))
    assert len(uploads)==3
    assert b'filename="a.pdf"' in uploads[0]
    assert all(b'filename="b.docx"' in data for data in uploads[1:])
