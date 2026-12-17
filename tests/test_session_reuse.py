import asyncio

import pytest
from fastapi.testclient import TestClient

from app.engine import Engine
from app.main import create_app
from app.models import NewSession
from app.store import Store


def test_create_retry_reuses_id_but_new_intent_is_separate(tmp_path,monkeypatch):
    monkeypatch.setenv('DEMO_DELAY','0')
    store=Store(tmp_path/'reuse.db');engine=Engine(store)
    try:
        request=NewSession(request_id='same-creation-request')
        first=engine.create(request)
        asyncio.run(engine.run_job(first['id'],'prepare'))
        again=engine.create(request)
        assert again['id']==first['id'] and again['calls']==1
        assert again['preparation']['roots_done']
        with pytest.raises(ValueError,match='different inputs'):
            engine.create(NewSession(request_id=request.request_id,title='Different'))
        distinct=engine.create(NewSession(request_id='intentional-new-request'))
        assert distinct['id']!=first['id']
    finally: store.close()


def test_visits_from_multiple_clients_never_create_or_restart_generation(tmp_path,monkeypatch):
    monkeypatch.setenv('DEMO_DELAY','0')
    path=tmp_path/'clients.db';store=Store(path);engine=Engine(store)
    state=engine.create(NewSession())
    asyncio.run(engine.run_job(state['id'],'prepare'))
    asyncio.run(engine.run_job(state['id'],'audit'))
    before=store.get(state['id']);store.close()
    with TestClient(create_app(path)) as client:
        for _ in range(4):
            assert client.get('/').status_code==200
            assert client.get('/?session='+state['id']).status_code==200
            assert len(client.get('/api/sessions').json())==1
            current=client.get('/api/sessions/'+state['id']).json()
            assert current['calls']==before['calls']
            assert current['package_id']==before['package']['id']
