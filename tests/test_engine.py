import asyncio
import copy
import hashlib
import io
import json
import uuid
import zipfile

import pytest
from fastapi.testclient import TestClient

from app.engine import Engine, active_answers, candidates, select_card
from app.main import create_app
from app.models import AcceptInput, AnswerInput, Generation, NewSession
from app.provider import DemoProvider, ProviderError, question
from app.store import Store


@pytest.fixture
def engine(tmp_path, monkeypatch):
    monkeypatch.setenv('DEMO_DELAY', '0')
    monkeypatch.setenv('MAX_LLM_CALLS', '40')
    store = Store(tmp_path / 'test.sqlite3')
    result = Engine(store)
    yield result
    store.close()


def bootstrap(engine):
    state = engine.create(NewSession())
    # Retain regression coverage for archived v2 sessions and their merge rules.
    # Prepared v3 workflow behavior is exercised in test_rounds.py.
    state['workflow_version'] = 2
    state['phase'] = 'ready'
    engine.store.save(state)
    asyncio.run(engine.run_job(state['id'], 'bootstrap'))
    state = engine.store.get(state['id'])
    assert not state['error'], state['error']
    return state


def answer(engine, state, option=None, request_id=None):
    state = engine.store.get(state['id'])
    q = select_card(state)
    return engine.answer(state['id'], AnswerInput(question_id=q['id'], question_version=q['version'],
                                                option_id=option or q['options'][0]['id'], request_id=request_id or uuid.uuid4().hex))


def test_bootstrap_and_answer_idempotency(engine):
    state = bootstrap(engine)
    assert len(candidates(state)) == 8
    q = select_card(state)
    payload = AnswerInput(question_id=q['id'], question_version=q['version'], option_id='keep_running', request_id='same-request')
    first = engine.answer(state['id'], payload)
    second = engine.answer(state['id'], payload)
    assert first['version'] == second['version'] == 1
    assert len(active_answers(second)) == 1
    assert select_card(second)['topic'] == q['topic']


def test_conditional_prefetch_has_no_actual_effects(engine):
    state = bootstrap(engine)
    sid = state['id']
    path = [{'question_id': 'archive_behavior', 'option_id': 'stop_new'}]
    asyncio.run(engine.run_job(sid, 'expand', path, 'What archiving means'))
    prepared = engine.store.get(sid)
    child = next(q for q in prepared['questions'] if q['id'] == 'blocked_schedule')
    assert child not in candidates(prepared)
    assert prepared['drafts'] == state['drafts']
    assert prepared['answers'] == []
    assert prepared['findings'] == state['findings']
    state = answer(engine, prepared, 'stop_new')
    assert child['id'] in {q['id'] for q in candidates(state)}


def test_wrong_branch_stays_dormant(engine):
    state = bootstrap(engine)
    asyncio.run(engine.run_job(state['id'], 'expand', [{'question_id':'archive_behavior','option_id':'stop_new'}], 'What archiving means'))
    state = answer(engine, state, 'keep_running')
    assert 'blocked_schedule' not in {q['id'] for q in candidates(state)}


def test_special_responses_are_distinct(engine):
    state = bootstrap(engine)
    for option in ['not_sure', 'dont_care', 'none_fit']:
        state = answer(engine, state, option)
    assert [a['option_id'] for a in active_answers(state)] == ['not_sure','dont_care','none_fit']
    assert state['review'] is None
    assert state['drafts'] == state['documents']


def test_reconciliation_edits_have_provenance_and_undo_reverts(engine):
    state = bootstrap(engine)
    for option in ['keep_running', 'allow', 'archive_view', 'immediate']:
        state = answer(engine, state, option)
    asyncio.run(engine.run_job(state['id'], 'reconcile'))
    state = engine.store.get(state['id'])
    assert not state['error'], state['error']
    assert state['edits']
    assert any('## Elicited preferences' in d['content'] for d in state['drafts'])
    assert all(e['answer_ids'] for e in state['edits'])
    undone = engine.undo(state['id'], 'undo-request')
    assert undone['drafts'] == undone['documents']
    assert len(active_answers(undone)) == 3
    assert select_card(undone)['id'] == 'unarchive_confirmation'
    assert 'stale_change' in {q['id'] for q in candidates(undone)}
    assert engine.undo(state['id'], 'undo-request')['version'] == undone['version']


def test_late_reconciliation_cannot_overwrite_newer_answers(engine):
    state = bootstrap(engine)
    state = answer(engine, state, 'keep_running')
    demo = DemoProvider()

    async def scenario():
        started, release = asyncio.Event(), asyncio.Event()
        class Delayed:
            async def generate(self, kind, context):
                started.set()
                await release.wait()
                return await demo.generate(kind, context)
        engine.providers['demo'] = Delayed()
        task = asyncio.create_task(engine.run_job(state['id'], 'reconcile'))
        await started.wait()
        newer = answer(engine, state, 'allow')
        release.set()
        await task
        return newer
    newer = asyncio.run(scenario())
    result = engine.store.get(state['id'])
    assert result['version'] == newer['version']
    assert len(active_answers(result)) == 2
    assert result['watermark'] == 1
    assert result['drafts'] == result['documents']


def test_undo_invalidates_inflight_generation(engine):
    state = bootstrap(engine)
    state = answer(engine, state, 'keep_running')
    demo = DemoProvider()
    async def scenario():
        started, release = asyncio.Event(), asyncio.Event()
        class Delayed:
            async def generate(self, kind, context):
                started.set(); await release.wait()
                return await demo.generate(kind, context)
        engine.providers['demo'] = Delayed()
        task = asyncio.create_task(engine.run_job(state['id'], 'reconcile'))
        await started.wait()
        engine.undo(state['id'], 'undo-while-running')
        release.set(); await task
    asyncio.run(scenario())
    result = engine.store.get(state['id'])
    assert result['jobs'][-1]['status'] == 'discarded'
    assert not active_answers(result)
    assert result['drafts'] == result['documents']


def test_speculation_cannot_mutate_proposal(engine):
    state = bootstrap(engine)
    malicious = Generation(summary='Oops', findings=[{'text':'Fake acceptance','source':state['documents'][0]['name'],'status':'reported'}])
    with pytest.raises(ProviderError, match='Speculative'):
        engine.validate_result(state, malicious, 'expand', [])


def test_cycle_and_invalid_edit_rejected_atomically(engine):
    state = bootstrap(engine)
    name = state['documents'][0]['name']
    first = question('cycle-a','T','First?', [('yes','Yes'),('no','No')], [name], requires=[{'question_id':'cycle-b','option_id':'yes'}])
    second = question('cycle-b','T','Second?', [('yes','Yes'),('no','No')], [name], requires=[{'question_id':'cycle-a','option_id':'yes'}])
    with pytest.raises(ProviderError, match='cycle'):
        engine.validate_result(state, Generation(summary='Cycle',questions=[first,second]),'reconcile',[])
    state = answer(engine, state, 'keep_running')
    output = Generation(summary='Invalid edit', edits=[{'document':name,'before':'does not occur','after':'new','reason':'Test','answer_ids':[active_answers(state)[0]['id']]}])
    with pytest.raises(ProviderError, match='exactly one'):
        engine.merge(state, copy.deepcopy(state), output, 'reconcile', [])
    assert engine.store.get(state['id'])['drafts'] == state['documents']


def test_finish_flushes_partial_batch_and_stale_acceptance_fails(engine):
    state = answer(engine, bootstrap(engine), 'keep_running')
    asyncio.run(engine.run_job(state['id'], 'synthesize'))
    state = engine.store.get(state['id'])
    assert state['review']['watermark'] == state['seq'] == 1
    for doc in state['review']['documents']:
        assert state['review']['document_hashes'][doc['name']] == hashlib.sha256(doc['content'].encode()).hexdigest()
    snapshot = state['review']['id']
    accepted = engine.accept(state['id'], AcceptInput(snapshot_id=snapshot,reviewer='Reviewer'))
    assert accepted['acceptances'][0]['document_hashes'] == state['review']['document_hashes']
    engine.action(state['id'], 'continue')
    engine.undo(state['id'], 'undo-after-acceptance')
    with pytest.raises(ValueError, match='stale'):
        engine.accept(state['id'], AcceptInput(snapshot_id=snapshot, reviewer='Reviewer'))
    assert len(engine.store.get(state['id'])['acceptances']) == 1


def test_error_is_visible_and_budget_is_bounded(engine):
    state = engine.create(NewSession())
    class Broken:
        async def generate(self, *args):
            raise ProviderError('Test provider unavailable')
    engine.providers['demo'] = Broken()
    asyncio.run(engine.run_job(state['id'], 'bootstrap'))
    state = engine.store.get(state['id'])
    assert state['error'] == 'Test provider unavailable'
    assert state['calls'] == 1
    state = engine.action(state['id'], 'retry')
    state['calls'] = state['max_calls']
    engine.store.save(state)
    asyncio.run(engine.run_job(state['id'], 'bootstrap'))
    assert 'budget' in engine.store.get(state['id'])['error']


def test_http_import_export_and_persistence(tmp_path, monkeypatch):
    monkeypatch.setenv('DEMO_DELAY','0')
    path = tmp_path / 'http.sqlite3'
    with TestClient(create_app(path)) as client:
        assert client.get('/').status_code == 200
        assert client.post('/api/sessions', json={'documents':[{'name':'../escape.md','content':'x'}]}).status_code == 422
        response = client.post('/api/sessions', json={'title':'Custom proposal','documents':[{'name':'proposal.md','content':'# Proposal\nPreserve this.\n'}]})
        assert response.status_code == 200, response.text
        sid = response.json()['id']
        exported = client.get(f'/api/sessions/{sid}/export')
        with zipfile.ZipFile(io.BytesIO(exported.content)) as archive:
            assert archive.read('proposal.md').decode() == '# Proposal\nPreserve this.\n'
            assert 'decisions.json' in archive.namelist()
        assert client.post(f'/api/sessions/{sid}/actions/pause', json={},headers={'Origin':'https://other.example'}).status_code == 403
        client.post(f'/api/sessions/{sid}/actions/pause',json={})
    with TestClient(create_app(path)) as client:
        assert client.get(f'/api/sessions/{sid}').json()['paused']


def test_reconciliation_can_retire_visible_question_without_erasing_answers(engine):
    state = bootstrap(engine)
    state = answer(engine, state, 'keep_running')
    visible = select_card(state)
    result = Generation(summary='Retire irrelevant question', invalidations=[{'question_id':visible['id'],'reason':'Scope is already established by the source.'}])
    events = engine.merge(state, copy.deepcopy(state), result, 'reconcile', [])
    engine.store.save(state, events)
    assert select_card(state)['id'] != visible['id']
    assert len(active_answers(state)) == 1
    with pytest.raises(ValueError, match='card changed'):
        engine.answer(state['id'], AnswerInput(question_id=visible['id'],question_version=visible['version'],option_id=visible['options'][0]['id'],request_id='old-card-request'))


def test_pool_cap_never_leaves_child_without_parent(engine):
    state = bootstrap(engine)
    engine.pool_cap = len(state['questions']) + 1
    source = state['documents'][0]['name']
    child = question('child','T','Child question?', [('yes','Yes'),('no','No')],[source],requires=[{'question_id':'parent','option_id':'yes'}])
    parent = question('parent','T','Parent question?', [('yes','Yes'),('no','No')],[source])
    engine.merge(state, copy.deepcopy(state), Generation(summary='Prepare branches',questions=[child,parent]),'reconcile',[])
    ids = {q['id'] for q in state['questions']}
    assert 'parent' in ids
    assert 'child' not in ids


@pytest.mark.parametrize('source_fields', [
    {'source': 'review_design.md'},
    {'source': 'review_design.md; review_acceptance.md; review_one-pager.md'},
    {'sources': ['review_design.md', 'review_acceptance.md', 'review_one-pager.md']},
])
def test_findings_preserve_single_and_multiple_document_sources(engine, source_fields):
    state = engine.create(NewSession())
    result = Generation.model_validate({'summary': 'Imported reported evidence.', 'findings': [
        {'text': 'The supplied documents report an agreement.', 'status': 'reported', **source_fields}]})
    events = engine.merge(state, copy.deepcopy(state), result, 'bootstrap', [])
    engine.store.save(state, events)
    saved = engine.store.get(state['id'])
    expected = ['review_design.md'] if source_fields.get('source') == 'review_design.md' else [
        'review_design.md', 'review_acceptance.md', 'review_one-pager.md']
    assert saved['bootstrapped']
    assert saved['findings'][0]['sources'] == expected
    assert 'source' not in saved['findings'][0]


def test_multisource_finding_still_rejects_unavailable_evidence(engine):
    state = engine.create(NewSession())
    result = Generation.model_validate({'summary': 'Evidence', 'findings': [
        {'text': 'An agreement is referenced.', 'status': 'reported',
         'source': 'review_design.md; negotiations/missing/report.md'}]})
    with pytest.raises(ProviderError) as error:
        engine.validate_result(state, result, 'bootstrap', [])
    assert error.value.details['unknown'] == ['negotiations/missing/report.md']
    assert engine.store.get(state['id'])['findings'] == []


def test_legacy_saved_findings_are_migrated_for_model_context(engine):
    state = engine.create(NewSession())
    state['findings'] = [{'text': 'Reported scope.', 'status': 'reported', 'source': 'review_design.md'}]
    context = engine.context(state)
    assert context['findings'][0]['sources'] == ['review_design.md']
    # Reading old sessions does not rewrite historical acceptance snapshots.
    assert state['findings'][0]['source'] == 'review_design.md'


def test_finding_schema_asks_for_sources_array():
    finding = Generation.model_json_schema()['$defs']['Finding']
    assert finding['properties']['sources']['type'] == 'array'
    assert 'sources' in finding['required']
    assert 'source' not in finding['properties']


@pytest.mark.parametrize('option, expected', [
    ('keep_running', 'supports_proposal'), ('stop_new', 'challenges_proposal'),
    ('not_sure', 'uncertain'), ('dont_care', 'delegated'), ('none_fit', 'reframe'),
])
def test_answers_measure_alignment_without_treating_uncertainty_as_consent(engine, option, expected):
    state = answer(engine, bootstrap(engine), option)
    assert active_answers(state)[0]['alignment'] == expected


@pytest.mark.parametrize('text', [
    'Where should the evidence index appear?',
    'What should this review focus on?',
    'Should the details go in an appendix?',
    'Where should the source snapshots and standing-hook command details appear in the review?',
])
def test_editorial_questions_are_rejected_before_display(text):
    from pydantic import ValidationError
    with pytest.raises(ValidationError, match='behavior and user preferences'):
        Generation.model_validate({'summary': 'Questions', 'questions': [question(
            'editorial', 'Review', text, [('one','First choice'),('two','Second choice')], ['review_design.md'])]})


def test_old_editorial_round_is_archived_and_never_becomes_a_preference(engine):
    state = answer(engine, bootstrap(engine), 'keep_running')
    state['question_policy_version'] = 1
    state['answers'][0]['question_text'] = 'Where should the evidence index appear?'
    state['answers'][0]['label'] = 'In the tests document'
    state['drafts'][0]['content'] += '\nA previous editorial change.\n'
    old_draft = state['drafts'][0]['content']
    state['paused'] = True
    engine.store.save(state)
    async def restart():
        await engine.start()
        await engine.stop()
    asyncio.run(restart())
    fresh = engine.store.get(state['id'])
    assert fresh['question_policy_version'] == 2
    assert fresh['paused']
    assert fresh['questions'] == [] and fresh['bootstrapped'] is False
    assert active_answers(fresh) == []
    assert fresh['answers'][0]['label'] == 'In the tests document'
    assert fresh['answers'][0]['superseded_reason'] == 'previous_document_review_round'
    assert fresh['previous_rounds'][0]['drafts'][0]['content'] == old_draft
    assert fresh['drafts'] == fresh['documents']
    assert engine.context(fresh)['answers'] == []
    asyncio.run(restart())
    assert len(engine.store.get(state['id'])['previous_rounds']) == 1


def test_confirming_preferences_does_not_approve_or_require_a_consistent_source_plan(engine):
    state = answer(engine, bootstrap(engine), 'stop_new')
    asyncio.run(engine.run_job(state['id'], 'synthesize'))
    state = engine.store.get(state['id'])
    state['review']['blockers'] = ['This preference conflicts with an internal constraint.']
    engine.store.save(state)
    confirmed = engine.accept(state['id'], AcceptInput(snapshot_id=state['review']['id']))
    assert confirmed['acceptances'][-1]['reviewer'] == 'Participant'
    assert 'does not approve unseen documents' in confirmed['acceptances'][-1]['scope']
    assert active_answers(confirmed)[0]['alignment'] == 'challenges_proposal'


@pytest.mark.parametrize('reason, option, alignment, forced', [
    ('dont_care', 'dont_care', 'delegated', False),
    ('not_sure', 'not_sure', 'uncertain', False),
    ('not_applicable', 'none_fit', 'not_applicable', True),
    ('missing_option', 'none_fit', 'reframe', True),
    ('wrong_framing', 'none_fit', 'reframe', True),
    ('other', 'none_fit', 'reframe', True),
])
def test_rejection_is_one_answer_with_reason_and_exact_words(engine, reason, option, alignment, forced):
    state = bootstrap(engine)
    q = select_card(state)
    body = AnswerInput(question_id=q['id'], question_version=q['version'], option_id='none_fit',
                       rejection_reason=reason, response_text='Keep my custom schedule, please.', request_id='rejection-1')
    state = engine.answer(state['id'], body)
    state = engine.answer(state['id'], body)  # Retry cannot duplicate the answer.
    a, = active_answers(state)
    assert (a['option_id'], a['alignment'], state['force']) == (option, alignment, forced)
    assert a['rejection_reason'] == reason
    assert engine.context(state)['answers'][0]['response_text'] == body.response_text
    asyncio.run(engine.run_job(state['id'], 'synthesize'))
    snapshot = engine.store.get(state['id'])['review']
    assert snapshot['answers'][0]['response_text'] == body.response_text
    undone = engine.undo(state['id'], 'undo-rejection')
    assert not active_answers(undone)
    assert undone['answers'][0]['response_text'] == body.response_text
    assert select_card(undone)['id'] == q['id']


def test_invalid_rejection_payloads():
    from pydantic import ValidationError
    base = dict(question_id='q', question_version='v', request_id='request-123')
    for fields in [dict(option_id='yes', rejection_reason='missing_option'),
                   dict(option_id='none_fit', rejection_reason='other', response_text='  '),
                   dict(option_id='none_fit', response_text='unclassified'),
                   dict(option_id='none_fit', rejection_reason='other', response_text='x' * 2001)]:
        with pytest.raises(ValidationError):
            AnswerInput(**base, **fields)


def test_stale_followups_never_enter_the_queue(engine):
    state = answer(engine, bootstrap(engine), 'keep_running')
    base = copy.deepcopy(state)
    state = answer(engine, state, 'none_fit')
    q = question('obsolete', 'What archiving means', 'Should busy cells have a badge?',
                 [('yes', 'Yes'), ('no', 'No')], [state['documents'][0]['name']])
    events = engine.merge(state, base, Generation(summary='Old assumptions', questions=[q]), 'reconcile', [])
    assert all(item['id'] != 'obsolete' for item in state['questions'])
    assert state['force']
    assert events[0][0] == 'stale_generation_skipped'


def test_prefetch_stops_when_idle_and_reserves_half_budget(engine):
    state = bootstrap(engine)
    state['jobs'] += [{'kind': 'expand'}] * engine.prefetch_ahead
    assert engine.next_branch(state) is None
    for _ in range(2):
        engine.store.save(state)
        state = answer(engine, state)
    assert engine.next_branch(state) is not None
    state['jobs'] += [{'kind': 'expand'}] * state['max_calls']
    assert engine.next_branch(state) is None


def test_contradicted_prefetch_result_is_discarded(engine):
    base = bootstrap(engine)
    state = answer(engine, base, 'keep_running')
    path = [{'question_id': 'archive_behavior', 'option_id': 'stop_new'}]
    q = question('obsolete', 'Jobs', 'Should jobs wait?', [('yes', 'Yes'), ('no', 'No')],
                 [state['documents'][0]['name']], requires=path)
    events = engine.merge(state, base, Generation(summary='Old branch', questions=[q]), 'expand', path)
    assert len(state['questions']) == len(base['questions'])
    assert events[0][0] == 'stale_generation_skipped'


def test_layout_migration_preserves_answers_and_retires_four_option_cards(engine):
    state = answer(engine, bootstrap(engine), 'keep_running')
    state.pop('answer_layout_version')
    state['questions'][1]['options'] += [{'id':'third', 'label':'Third'}, {'id':'fourth', 'label':'Fourth'}]
    state['paused'] = True
    engine.store.save(state)
    async def restart():
        await engine.start()
        await engine.stop()
    asyncio.run(restart())
    fresh = engine.store.get(state['id'])
    assert fresh['answer_layout_version'] == 2
    assert len(active_answers(fresh)) == 1
    assert len(fresh['questions'][1]['options']) == 4  # Original alternatives retained for audit.
    assert fresh['questions'][1]['disabled']
    assert fresh['force']
    assert all(len(q['options']) <= 3 for q in candidates(fresh))
