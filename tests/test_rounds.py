"""Prepared engagement, immutable artifacts, and revisable prior preferences."""
import asyncio
import copy
import json
import uuid

import pytest

from app import rounds
from app.engine import Engine, active_answers, candidates, select_card
from app.models import AnswerInput, Generation, NewSession, PlannerReply
from app.provider import ProviderError, question
from app.store import Store


@pytest.fixture
def engine(tmp_path, monkeypatch):
    monkeypatch.setenv('DEMO_DELAY', '0')
    monkeypatch.setenv('MAX_LLM_CALLS', '0')
    monkeypatch.delenv('LLM_DEBUG_DIR', raising=False)
    store = Store(tmp_path / 'rounds.db')
    yield Engine(store)
    store.close()


def drain(engine, sid):
    async def run():
        for _ in range(300):
            state = engine.store.get(sid)
            assert not state['error'], state['error']
            if state['phase'] not in ('preparing', 'assessing'):
                return state
            engine.schedule(state)
            await asyncio.gather(*engine.tasks.values())
        pytest.fail('Preparation did not terminate')
    return asyncio.run(run())


def prepared(engine):
    return drain(engine, engine.create(NewSession())['id'])


def answer(engine, state, option=None, **kwargs):
    q = select_card(state)
    return engine.answer(state['id'], AnswerInput(question_id=q['id'], question_version=q['version'],
        option_id=option or q['options'][0]['id'], request_id=uuid.uuid4().hex, **kwargs))


def card(qid, topic='Behavior', priority=5, requires=None, **kw):
    return question(qid, topic, 'Which behavior would work better?', [('a','Keep running'),('b','Stop work')],
                    ['input.md'], priority=priority, requires=requires or []) | kw


def custom(engine, questions):
    state = engine.create(NewSession(documents=[{'name':'input.md','content':'Choose behaviors.'}]))
    engine.merge(state, copy.deepcopy(state), Generation.model_validate({'summary':'Prepared choices','questions':questions}), 'prepare', [])
    engine.publish_package(state)
    engine.store.save(state)
    return state


def test_prepared_round_never_generates_while_answering(engine):
    state = prepared(engine)
    assert state['phase'] == 'ready' and state['max_calls'] == 0
    calls = state['calls']
    original = copy.deepcopy(state['documents'])
    assert state['answers'] == []  # Speculative paths never become human answers.
    package = next(a for a in state['artifacts'] if a['kind']=='question_package')['content']
    for _ in range(5):
        state = answer(engine, state)
        async def check():
            engine.schedule(state)
            assert all(t.done() for t in engine.tasks.values())
        asyncio.run(check())
        assert state['calls'] == calls
    assert state['documents'] == original
    assert next(a for a in state['artifacts'] if a['kind']=='question_package')['content'] == package
    submitted = engine.action(state['id'], 'submit_round')
    assert submitted['phase']=='assessing' and submitted['calls']==calls
    assert engine.action(state['id'],'submit_round')['feedback_files']==submitted['feedback_files']
    payload = json.loads(next(a for a in submitted['artifacts'] if a['kind']=='feedback')['content'])
    assert len(payload['answers']) == 5
    with pytest.raises(ValueError, match='not accepting'):
        answer(engine, state)
    result = drain(engine,state['id'])
    assert result['phase'] in ('ready','complete')
    assert result['documents']==original
    assert {'addendum','assessment','open_questions'} <= {a['kind'] for a in result['artifacts']}


def test_rejection_planner_reply_and_reopened_preference(engine):
    state = prepared(engine)
    state = answer(engine,state,'keep_running')
    original_answer=copy.deepcopy(state['answers'][0])
    state = answer(engine,state,'none_fit',rejection_reason='missing_option',response_text='I need a different option.')
    engine.action(state['id'],'submit_round')
    state=drain(engine,state['id'])
    assert state['phase']=='waiting_planners'
    assert any(a['kind']=='planner_request' for a in state['artifacts'])
    request=PlannerReply(request_id='reply-test-id',bundle_version=state['bundle_version'],
        message='Keeping jobs running is infeasible under the new constraints.',
        documents=[{'name':'feasibility.md','content':'The selected widget cannot support this behavior.'}],
        resolves=[q['id'] for q in state['planner_questions'] if q['status']=='open'])
    state=engine.planner_reply(state['id'],request)
    assert engine.planner_reply(state['id'],request)['bundle_version']==state['bundle_version']
    state=drain(engine,state['id'])
    q=select_card(state)
    assert q['reopens_answer_ids']==[original_answer['id']]
    assert q['change_reason']
    assert state['answers'][0]==original_answer
    assert any(d['name'].endswith('feasibility.md') for d in rounds.context_documents(state))
    old_artifacts=copy.deepcopy(state['artifacts'])
    state=answer(engine,state)
    assert state['answers'][0]['active'] is False
    assert state['answers'][0]['superseded_by']==state['answers'][-1]['id']
    assert state['artifacts']==old_artifacts
    state=engine.undo(state['id'],'undo-revised-choice')
    assert state['answers'][0]['active'] is True


def test_topic_importance_can_go_deep_then_switch(engine):
    qs=[card('root'),card('child',requires=[{'question_id':'root','option_id':'a'}]),
        card('grandchild',requires=[{'question_id':'root','option_id':'a'},{'question_id':'child','option_id':'a'}]),
        card('other',topic='Another topic',priority=4), card('detail',priority=1)]
    state=custom(engine,qs)
    for expected in ['root','child','grandchild','other','detail']:
        assert select_card(state)['id']==expected
        state=answer(engine,state)


def test_indifference_is_reversible_and_never_agreement(engine):
    state=custom(engine,[card('q'+str(i),priority=3) for i in range(5)] + [card('important',priority=4)])
    state=answer(engine,state)
    for _ in range(3): state=answer(engine,state,'dont_care')
    assert rounds.indifference(state,'Behavior')
    assert select_card(state) is None
    assert all(a['alignment']=='delegated' for a in state['answers'][1:])
    state=engine.action(state['id'],'show_details')
    assert select_card(state) is not None


def test_uncertainty_and_wrong_framing_are_not_clear(engine):
    state=custom(engine,[card('first'),card('second',topic='Other')])
    state=answer(engine,state,'not_sure')
    assert rounds.coverage(state)['important_remaining']==2
    state=answer(engine,state,'none_fit',rejection_reason='wrong_framing')
    assert {i['status'] for i in rounds.coverage(state)['issues']}=={'uncertain','needs_reframing'}


def test_duplicate_branch_ids_rejected_and_children_topologically_capped(engine):
    state=engine.create(NewSession(documents=[{'name':'input.md','content':'Behavior'}]))
    state['preparation']['cap']=1
    child=card('child',requires=[{'question_id':'parent','option_id':'a'}])
    engine.merge(state,copy.deepcopy(state),Generation.model_validate({'summary':'Prepared choices','questions':[child,card('parent')]}),'prepare',[])
    assert state['preparation']['question_ids']==['parent']
    with pytest.raises(ProviderError,match='reused an ID'):
        engine.merge(state,copy.deepcopy(state),Generation.model_validate({'summary':'Prepared choices','questions':[card('parent')]}),'audit',[])


def test_unchanged_issues_suppressed_and_changed_answers_require_explanation(engine):
    state=custom(engine,[card('root',issue='behavior')])
    state=answer(engine,state)
    rounds.start_preparation(state)
    engine.merge(state,copy.deepcopy(state),Generation.model_validate({'summary':'Prepared choices','questions':[card('renamed',issue='behavior')]}),'prepare',[])
    assert not state['preparation']['question_ids']
    with pytest.raises(ValueError,match='explanation'):
        Generation.model_validate({'summary':'Prepared choices','questions':[card('changed',reopens_answer_ids=[state['answers'][0]['id']])]})


def test_saved_preparation_resumes_with_parent_prefix(engine):
    state=engine.create(NewSession())
    asyncio.run(engine.run_job(state['id'],'prepare'))
    state=engine.store.get(state['id'])
    history=copy.deepcopy(state['preparation']['nodes']['root'])
    restarted=Engine(engine.store)
    state=drain(restarted,state['id'])
    assert state['phase']=='ready'
    assert state['preparation']['nodes']['root']==history
    assert sum(j['kind']=='prepare' for j in state['jobs'])==1


def test_feedback_submission_cannot_submit_a_different_package(engine):
    from app.models import FeedbackSubmission
    state=prepared(engine)
    submission=FeedbackSubmission(package_id=state['package']['id'],request_id='same-feedback-request')
    state=engine.submit_round(state,submission)
    first=copy.deepcopy(state['feedback_files'])
    state=drain(engine,state['id'])
    assert state['package']['id'] != submission.package_id
    assert engine.submit_round(state,submission)['feedback_files']==first
    with pytest.raises(ValueError,match='package has changed'):
        engine.submit_round(state,FeedbackSubmission(package_id=submission.package_id,request_id='different-request'))


def test_explicit_limit_stops_preparation_visibly(engine):
    state=engine.create(NewSession())
    state['max_calls']=1
    engine.store.save(state)
    asyncio.run(engine.run_job(state['id'],'prepare'))
    state=engine.store.get(state['id'])
    path,topic=engine.preparation_branch(state)
    asyncio.run(engine.run_job(state['id'],'expand',path,topic))
    state=engine.store.get(state['id'])
    assert 'budget reached' in state['error']
    assert state['calls']==1
    state=engine.action(state['id'],'retry')
    assert state['max_calls']==21 and not state['error']


def test_assessment_keeps_nonblocking_planner_questions_in_export(engine,tmp_path):
    from fastapi.testclient import TestClient
    from app.main import create_app
    import io, zipfile
    state=custom(engine,[card('root')])
    state=answer(engine,state)
    state=engine.action(state['id'],'submit_round')
    result=Generation.model_validate(dict(summary='Clear enough',
        assessment=dict(outcome='sufficient',reason='The main preference is clear.',participant_summary='Your main choice is clear.'),
        addenda=[dict(name='préférences.md',content='A generally agreed direction, subject to feasibility.')],
        planner_questions=[dict(id='feasibility',text='Which widget supports this?',why='Implementation needs this fact.',
                                sources=['input.md'],answer_ids=[state['answers'][0]['id']],blocking=False)]))
    engine.merge(state,copy.deepcopy(state),result,'assess',[])
    assert state['phase']=='complete'
    context=engine.round_context(state,'assess',[],None)
    assert any('préférences.md' in d['name'] for d in context['documents'])
    # Run the read-only export endpoints against the saved completed snapshot.
    path=tmp_path/'export.db';store=Store(path);store.save(state);store.close()
    with TestClient(create_app(path)) as client:
        addendum=next(a for a in state['artifacts'] if a['kind']=='addendum')
        response=client.get(f'/api/sessions/{state["id"]}/artifacts/{addendum["id"]}')
        assert response.status_code==200 and response.text==addendum['content']
        assert "filename*=UTF-8''" in response.headers['content-disposition']
        response=client.get(f'/api/sessions/{state["id"]}/export')
        with zipfile.ZipFile(io.BytesIO(response.content)) as archive:
            manifest=json.loads(archive.read('manifest.json'))
            assert any(a['kind']=='open_questions' for a in manifest['artifacts'])
            assert archive.read('originals/input.md').decode()==state['documents'][0]['content']
            assert manifest['planner_questions'][0]['status']=='open'


def test_engine_forks_from_exact_persisted_parent(engine):
    class TreeProvider:
        async def generate(self,kind,context):
            path=context['hypothetical']
            q=card('root' if not path else 'child_'+str(len(path))+'_'+path[-1]['option_id'], requires=path)
            result=Generation.model_validate({'summary':'Next branch','questions':[q]})
            return result, {'_conversation':context['_history']+[{'role':'assistant','content':result.model_dump_json()}]}
    engine.providers['demo']=TreeProvider()
    state=engine.create(NewSession(documents=[{'name':'input.md','content':'Behavior'}]))
    sid=state['id']
    asyncio.run(engine.run_job(sid,'prepare'))
    a=[{'question_id':'root','option_id':'a'}]
    b=[{'question_id':'root','option_id':'b'}]
    asyncio.run(engine.run_job(sid,'expand',a,'Behavior'))
    state=engine.store.get(sid)
    from app.engine import digest
    parent=copy.deepcopy(state['preparation']['nodes'][digest(a)])
    asyncio.run(engine.run_job(sid,'expand',b,'Behavior'))
    state=engine.store.get(sid)
    deeper=a+[{'question_id':'child_1_a','option_id':'a'}]
    history=engine.round_context(state,'expand',deeper,'Behavior')['_history']
    assert history[:-1]==parent
    assert 'child_1_b' not in str(history)
    assert state['answers']==[]
