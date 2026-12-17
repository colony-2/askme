"""Adaptive scheduling. Human answers are authoritative; speculative jobs are read-only."""
import asyncio
import copy
import hashlib
import json
import os
import re
import time
import uuid
from pathlib import Path

from .models import SPECIAL, REJECTION_REASONS, Finding, Generation
from .provider import APIProvider, DemoProvider, ProviderError
from .store import now
from .diagnostics import Trace, current_trace, current_file_reporter
from .usage import current_usage_reporter, billing_usage
from . import rounds
from .prefixes import root_messages, text_message, stable_json

ROOT = Path(__file__).resolve().parent.parent
QUESTION_POLICY_VERSION = 2


def uid():
    return uuid.uuid4().hex


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


def active_answers(state):
    return [a for a in state['answers'] if a['active']]


def values(state):
    return {a['question_id']: a['option_id'] for a in active_answers(state)}


def eligible(state, q):
    actual = values(state)
    if state.get('workflow_version') == 3:
        if q['id'] not in set((state.get('package') or {}).get('question_ids', [])):
            return False
        previous = [a for a in active_answers(state) if rounds.issue_key(a) == rounds.issue_key(q) and a['option_id'] not in ('not_sure', 'none_fit')]
        if previous and not q.get('reopens_answer_ids'):
            return False
    return not q.get('disabled') and len(q['options']) <= 3 and q['id'] not in actual and all(
        actual.get(c['question_id']) == c['option_id'] for c in q['requires'])


def candidates(state):
    return [q for q in state['questions'] if eligible(state, q)]


def select_card(state):
    available = candidates(state)
    current = next((q for q in available if q['id'] == state.get('current')), None)
    if current:
        return current
    topic = state.get('topic')
    if state.get('workflow_version') == 3:
        if not state.get('show_details'):
            available = [q for q in available if not (q['priority'] < 4 and rounds.indifference(state, q['topic']))]
        available.sort(key=lambda q: -rounds.score(state, q))
    else:
        available.sort(key=lambda q: (q['topic'] != topic, -q['priority']))
    card = available[0] if available else None
    state['current'] = card['id'] if card else None
    if card:
        state['topic'] = card['topic']
    return card


def missing_links(documents):
    names = {d['name'] for d in documents}
    aliases = {'design.md': 'review_design.md', 'acceptance.md': 'review_acceptance.md', 'one-pager.md': 'review_one-pager.md'}
    missing = []
    for d in documents:
        for target in re.findall(r'\]\(([^)]+)\)', d['content']):
            path = target.split('#')[0]
            if path and '://' not in path and path not in names and aliases.get(path) not in names:
                missing.append({'document': d['name'], 'target': target})
    return missing


class Engine:
    def __init__(self, store, providers=None):
        self.store = store
        self.providers = providers or {'demo': DemoProvider(), 'api': APIProvider(store)}
        self.tasks = {}
        self.loop_task = None
        self.stopping = False
        self.semaphore = asyncio.Semaphore(max(1, int(os.getenv('GENERATION_CONCURRENCY', '4'))))
        self.prefetch_concurrency = max(1, min(16, int(os.getenv('PREFETCH_CONCURRENCY', '4'))))
        self.pool_cap = int(os.getenv('QUESTION_POOL_CAP', '128'))
        self.pool_target = min(int(os.getenv('QUESTION_POOL_TARGET', '64')), self.pool_cap)
        self.max_calls = max(0, int(os.getenv('MAX_LLM_CALLS', '0')))
        self.prefetch_ahead = max(0, int(os.getenv('PREFETCH_AHEAD_CALLS', '4')))

    def create(self, request):
        signature = digest(request.model_dump(exclude={'request_id'}))
        if request.request_id:
            for existing in self.store.all():
                if existing.get('creation_request_id') == request.request_id:
                    if existing.get('creation_signature') != signature:
                        raise ValueError('This creation request was already used for different inputs.')
                    return existing
        from .attachments import resolve_sources
        docs = resolve_sources(self.store, request.documents)
        if not docs:
            docs = [{'name': p.name, 'content': p.read_text()} for p in sorted((ROOT / 'reviews/archive').glob('*.md'))]
        if not docs:
            raise ValueError('No documents supplied and archive fixture is unavailable')
        state = {'id': uid(), 'title': request.title, 'provider': request.provider,
                 'question_policy_version': QUESTION_POLICY_VERSION, 'answer_layout_version': 2,
                 'created_at': now(), 'updated_at': now(), 'documents': docs, 'drafts': copy.deepcopy(docs),
                 'questions': [], 'answers': [], 'seq': 0, 'version': 0, 'epoch': 0, 'watermark': 0,
                 'current': None, 'topic': None, 'bootstrapped': False, 'paused': False, 'error': None,
                 'jobs': [], 'calls': 0, 'max_calls': self.max_calls, 'expanded': [], 'last_refill': None,
                 'force': False, 'review_requested': False, 'review': None, 'reviews': [],
                 'acceptances': [], 'edits': [], 'findings': [], 'ready_for_review': False,
                 'missing_links': missing_links(docs), 'requests': {}, 'last_answer_at': time.time()}
        state.update(creation_request_id=request.request_id, creation_signature=signature)
        rounds.initialize(state)
        self.store.save(state, [('imported', f'Imported {len(docs)} documents. {len(state["missing_links"])} unavailable local references.', {'provider': request.provider})])
        return state

    def public(self, state):
        if self.ensure_navigation(state):
            self.store.save(state)
        card = select_card(state)
        available = candidates(state)
        active = active_answers(state)
        running = [j for j in state['jobs'] if j['status'] == 'running']
        topics = list(dict.fromkeys(q['topic'] for q in state['questions']))
        return {k: state[k] for k in ['id', 'title', 'provider', 'created_at', 'updated_at', 'version', 'paused', 'error', 'bootstrapped', 'review_requested', 'review', 'ready_for_review', 'missing_links', 'calls', 'max_calls']} | {
            'navigation': self.public_navigation(state),
            'phase': state.get('phase', 'ready'), 'round_number': state.get('round_number', 1),
            'bundle_version': state.get('bundle_version', 1), 'package_id': (state.get('package') or {}).get('id'),
            'coverage': rounds.coverage(state) if state.get('workflow_version') == 3 else None,
            'artifacts': state.get('artifacts', []), 'planner_questions': state.get('planner_questions', []),
            'assessments': state.get('assessments', []),
            'preparation_progress': {k: state['preparation'][k] for k in ('id','roots_done','audited','target','question_ids')} if state.get('preparation') else None,
            'question': card if not state['paused'] and not state['review_requested'] and not state['review'] and state.get('phase', 'ready') == 'ready' else None,
            'counts': {'answered': len(active), 'ready': min(8, len(available)), 'eligible': len(available),
                       'conditional': len([q for q in state['questions'] if q['id'] not in values(state) and not eligible(state, q) and not q.get('disabled')]),
                       'pool': len(state['questions']), 'pending': len([a for a in active if a['seq'] > state['watermark']])},
            'topics': [{'name': t, 'answered': sum(a['topic'] == t for a in active)} for t in topics],
            'jobs': running, 'answers': active, 'findings': state['findings'],
            'usage_history': [billing_usage({k: j[k] for k in (
                'id', 'kind', 'round', 'status', 'started_at', 'elapsed_seconds', 'model',
                'input_tokens', 'cached_input_tokens', 'output_tokens', 'http_requests',
                'repair_attempts', 'usage_attempts', 'usage_missing') if k in j}) for j in state['jobs']],
            'documents': state['drafts'], 'originals': state['documents'], 'edits': state['edits'],
            'acceptances': state['acceptances'],
        }

    # Checkpoints contain interview state only, never documents or provider jobs.
    NAV_FIELDS = ('questions', 'answers', 'package', 'round_number', 'phase', 'paused',
                  'error', 'review', 'review_requested', 'current', 'topic', 'show_details',
                  'ready_for_review', 'force', 'watermark')

    def navigation_signature(self, state):
        return digest([state.get('package'), [a['id'] for a in active_answers(state)],
                       state.get('phase'), state.get('paused'), state.get('show_details')])

    def navigation_checkpoint(self, state):
        select_card(state)
        return {'id': uid(), 'exception': False,
                'snapshot': copy.deepcopy({k: state.get(k) for k in self.NAV_FIELDS})}

    def ensure_navigation(self, state):
        if state.get('workflow_version') != 3 or state.get('phase') != 'ready' or not state.get('package'):
            return False
        signature = self.navigation_signature(state)
        if state.get('navigation', {}).get('signature') == signature:
            return False
        # Older saved sessions also get a path back through their actual answers.
        from .models import RewindInput
        nodes = []
        for answer in active_answers(state):
            prior = self._rewind_state(copy.deepcopy(state), RewindInput(
                request_id=uid(), answer_id=answer['id']))
            node = self.navigation_checkpoint(prior)
            node['exception'] = bool(answer.get('rejection_reason'))
            node['answer'] = copy.deepcopy(answer)
            nodes.append(node)
        nodes.append(self.navigation_checkpoint(state))
        state['navigation'] = {'nodes': nodes, 'index': len(nodes)-1, 'signature': signature}
        return True

    def record_navigation(self, state, answer):
        nav = state.get('navigation')
        if not nav:
            return
        # A new answer replaces the forward branch; inactive answers stay audited.
        nav['nodes'] = nav['nodes'][:nav['index']+1]
        nav['nodes'][-1]['exception'] = bool(answer.get('rejection_reason'))
        nav['nodes'][-1]['answer'] = copy.deepcopy(answer)
        nav['nodes'].append(self.navigation_checkpoint(state))
        nav['index'] += 1
        nav['signature'] = self.navigation_signature(state)

    def public_navigation(self, state):
        nav = state.get('navigation')
        if not nav or state.get('phase') != 'ready':
            return None
        return {'index': nav['index'], 'nodes': [
            {'id': n['id'], 'exception': n['exception'], 'question_id': n['snapshot']['current'], 'answer': n.get('answer')}
            for n in nav['nodes']]}

    def navigate_answers(self, sid, request):
        state = self.store.get(sid)
        if request.request_id in state['requests']:
            return state
        if state['version'] != request.expected_version or state.get('phase') != 'ready':
            raise ValueError('This session changed. Refresh before navigating saved answers.')
        self.ensure_navigation(state)
        nav = state['navigation']
        index = next((i for i, node in enumerate(nav['nodes']) if node['id'] == request.cursor), None)
        if index is None:
            raise ValueError('That forward path was replaced by a changed answer.')
        snapshot = copy.deepcopy(nav['nodes'][index]['snapshot'])
        # Keep every historical response, even ones beyond the restored cursor.
        known = {a['id'] for a in snapshot['answers']}
        snapshot['answers'].extend(dict(a, active=False) for a in state['answers'] if a['id'] not in known)
        state.update(snapshot)
        state['version'] += 1
        state['seq'] += 1
        state['epoch'] += 1
        for q in state['questions']:
            q['version'] = digest([q['version'], state['epoch']])[:20]
        replay = dict(state['package'], questions=copy.deepcopy([
            q for q in state['questions'] if q['id'] in state['package']['question_ids']]))
        rounds.artifact(state, 'question_package', f'navigation-{uid()}-questions.json', json.dumps(replay, indent=2))
        nav['index'] = index
        nav['signature'] = self.navigation_signature(state)
        state['requests'][request.request_id] = request.cursor
        self.store.save(state, [('answers_navigated', 'Moved through saved answers without generation.',
                                 {'cursor': request.cursor, 'index': index})])
        return state

    def answer(self, sid, answer):
        state = self.store.get(sid)
        if answer.request_id in state['requests']:
            return state
        if state.get('workflow_version') == 3 and state['phase'] != 'ready':
            raise ValueError('This round is not accepting answers. Wait for a prepared package.')
        if state['paused'] or state['review_requested'] or state['review']:
            raise ValueError('Resume refining before answering')
        card = select_card(state)
        if not card or card['id'] != answer.question_id or card['version'] != answer.question_version:
            raise ValueError('This card changed. Your choice was not recorded; use the current question.')
        options = {o['id']: o['label'] for o in card['options']} | SPECIAL
        if answer.option_id not in options:
            raise ValueError('Unknown answer option')
        self.ensure_navigation(state)
        nav = state.get('navigation')
        if nav and nav['index']+1 < len(nav['nodes']):
            prior = nav['nodes'][nav['index']].get('answer', {})
            normalized = answer.rejection_reason if answer.rejection_reason in ('dont_care', 'not_sure') else answer.option_id
            if (prior.get('question_id') == answer.question_id and prior.get('option_id') == normalized
                    and prior.get('rejection_reason') == answer.rejection_reason
                    and prior.get('response_text', '') == answer.response_text):
                from .models import AnswerNavigationInput
                return self.navigate_answers(sid, AnswerNavigationInput(request_id=answer.request_id,
                    cursor=nav['nodes'][nav['index']+1]['id'], expected_version=state['version']))
        state['seq'] += 1
        state['version'] += 1
        event = {'id': uid(), 'seq': state['seq'], 'question_id': card['id'], 'question_version': card['version'],
                 'question_text': card['text'], 'topic': card['topic'], 'kind': card['kind'],
                 'option_id': answer.option_id, 'label': options[answer.option_id], 'active': True,
                 'method': answer.method, 'elapsed_ms': answer.elapsed_ms, 'time': now()}
        event.update(issue=rounds.issue_key(card), level=card.get('level', 'tradeoff'),
                     priority=card['priority'], round=state.get('round_number', 1),
                     reopens_answer_ids=card.get('reopens_answer_ids', []))
        if answer.rejection_reason:
            event['rejection_reason'] = answer.rejection_reason
            event['response_text'] = answer.response_text
            event['label'] = REJECTION_REASONS[answer.rejection_reason]
            if answer.rejection_reason in ('dont_care', 'not_sure'):
                event['option_id'] = answer.rejection_reason
        position = card.get('proposal_option_id')
        event['alignment'] = {'not_sure': 'uncertain', 'dont_care': 'delegated', 'none_fit': 'reframe'}.get(
            event['option_id'],
            'new_preference' if position is None else 'supports_proposal' if position == answer.option_id else 'challenges_proposal')
        if answer.rejection_reason == 'not_applicable':
            event['alignment'] = 'not_applicable'
        before = {q['id'] for q in candidates(state)}
        # Keep the exact original responses as history. A concrete revised choice
        # supersedes the affected answer and choices that depended on it.
        if event['reopens_answer_ids'] and event['option_id'] not in SPECIAL:
            affected = set(event['reopens_answer_ids'])
            while True:
                question_ids = {a['question_id'] for a in state['answers'] if a['id'] in affected}
                dependents = {q['id'] for q in state['questions'] if any(c['question_id'] in question_ids for c in q['requires'])}
                extended = affected | {a['id'] for a in active_answers(state) if a['question_id'] in dependents}
                if extended == affected:
                    break
                affected = extended
            for prior in active_answers(state):
                if prior['id'] in affected:
                    prior.update(active=False, superseded_by=event['id'], superseded_at=now())
        state['answers'].append(event)
        state['requests'][answer.request_id] = event['id']
        state['last_answer_at'] = time.time()
        state['current'] = None
        state['ready_for_review'] = False
        # Quarantine questions with an uncertain framing or unmodeled scope dependency.
        if event['option_id'] == 'none_fit' or (card['kind'] == 'scope' and state.get('workflow_version') != 3):
            for q in state['questions']:
                explicitly_depends = any(c['question_id'] == card['id'] for c in q['requires'])
                if q['topic'] == card['topic'] and q['id'] != card['id'] and not explicitly_depends:
                    q['disabled'] = True
                    q['disabled_by'] = card['id']
            state['force'] = True
        select_card(state)
        after = {q['id'] for q in candidates(state)}
        events = [('answer_saved', f'Answer saved: {event["label"]}', {'answer_id': event['id'], 'sequence': state['seq'], 'method': answer.method})]
        if after - before:
            events.append(('branches_activated', f'{len(after - before)} prefetched questions activated.', {'question_ids': sorted(after - before)}))
        removed = before - after - {card['id']}
        if removed:
            events.append(('questions_invalidated', f'{len(removed)} questions no longer eligible.', {'question_ids': sorted(removed)}))
        self.record_navigation(state, event)
        self.store.save(state, events)
        return state

    def rewind(self, sid, request):
        state = self.store.get(sid)
        if request.request_id in state['requests']:
            return state
        state = self._rewind_state(state, request)
        state.pop('navigation', None)
        self.store.save(state, [('session_rewound', 'Returned to saved questions. Later answers remain in history but no longer apply.',
                                {'before_answer_id':request.answer_id, 'package_id':state['package']['id']})])
        for key, task in self.tasks.items():
            if key[0] == sid and not task.done():
                task.cancel()
        return state

    def _rewind_state(self, state, request):
        packages = [a for a in state.get('artifacts', []) if a['kind'] == 'question_package']
        if not packages:
            raise ValueError('No saved question package is ready to replay yet.')
        target = None
        if request.answer_id:
            target = next((a for a in active_answers(state) if a['id'] == request.answer_id), None)
            if not target:
                raise ValueError('That answer is no longer active. Refresh the saved choices.')
        chosen = None
        for entry in packages:
            package = json.loads(entry['content'])
            if target is None or any(q['id'] == target['question_id'] and q['version'] == target['question_version'] for q in package['questions']):
                chosen = package
                break
        if chosen is None:
            raise ValueError('The original question package for this answer is unavailable.')
        cutoff = target['seq'] if target else 0
        removed = {a['id'] for a in state['answers'] if a['seq'] >= cutoff}
        for answer in state['answers']:
            if answer['id'] in removed:
                if answer['active']:
                    answer.update(active=False, rewound_by=request.request_id)
            elif answer.get('superseded_by') in removed:
                answer['active'] = True
                answer.pop('superseded_by', None)
                answer.pop('superseded_at', None)
        if state['phase'] != 'ready' or state['package']['id'] != chosen['id']:
            state['round_number'] += 1
        state['seq'] += 1
        state['version'] += 1
        state['epoch'] += 1
        replay = copy.deepcopy(chosen)
        replay.update(id=uid(), round=state['round_number'], created_at=now(), replayed_from=chosen['id'])
        # New card versions reject late writes from another device's old view.
        for q in replay['questions']:
            q['version'] = digest([q['version'], state['epoch']])[:20]
        restored = {q['id']:q for q in replay['questions']}
        state['questions'] = [q for q in state['questions'] if q['id'] not in restored] + list(restored.values())
        for prior in active_answers(state):
            if prior['option_id'] == 'none_fit':
                for q in state['questions']:
                    if q.get('generated_at', 0) < prior['seq'] and q['topic'] == prior['topic'] and q['id'] != prior['question_id'] and not any(c['question_id'] == prior['question_id'] for c in q['requires']):
                        q.update(disabled=True, disabled_by=prior['question_id'])
        state['package'] = {k:v for k,v in replay.items() if k != 'questions'}
        state.update(phase='ready', paused=False, error=None, review=None, review_requested=False,
                     current=target['question_id'] if target else None, topic=target['topic'] if target else None,
                     show_details=False, ready_for_review=False)
        rounds.artifact(state, 'question_package', f'replay-{replay["id"]}-questions.json', json.dumps(replay, indent=2))
        event = rounds.artifact(state, 'rewind', f'rewind-{uid()}.json',
                                json.dumps({'before_answer_id':request.answer_id, 'cutoff_sequence':cutoff,
                                            'replayed_package':chosen['id'], 'sequence':state['seq']}, indent=2))
        state['requests'][request.request_id] = event['id']
        return state

    def undo(self, sid, request_id):
        state = self.store.get(sid)
        if request_id in state['requests']:
            return state
        if state.get('workflow_version') == 3 and state['phase'] != 'ready':
            raise ValueError('This feedback round has been submitted. Reopen the round before changing it.')
        active = active_answers(state)
        if not active:
            raise ValueError('There is no answer to undo')
        answer = active[-1]
        answer['active'] = False
        answer['superseded_at'] = now()
        for prior in state['answers']:
            if prior.get('superseded_by') == answer['id']:
                prior['active'] = True
                prior.pop('superseded_by', None)
                prior.pop('superseded_at', None)
        undone = next(q for q in state['questions'] if q['id'] == answer['question_id'])
        state['requests'][request_id] = answer['id']
        state['version'] += 1
        state['epoch'] += 1
        state['seq'] += 1
        # Rebuild drafts from source to avoid retaining edits based on the undone answer.
        state['drafts'] = copy.deepcopy(state['documents'])
        state['edits'] = []
        state['findings'] = []
        state['watermark'] = 0
        state['questions'] = [q for q in state['questions']
                              if q['id'] in values(state) or q['id'] == undone['id']
                              or q.get('generated_at', 0) < answer['seq']]
        # Questions written before the undone answer remain usable; predicates
        # still gate their branches. Quarantined roots can be considered again.
        for q in state['questions']:
            if q.get('disabled_by') == undone['id'] or q.get('invalidated_at', -1) >= answer['seq']:
                q['disabled'] = False
        undone['disabled'] = False
        state['current'] = undone['id']
        state['topic'] = undone['topic']
        state['force'] = True
        state['expanded'] = []
        state['review'] = None
        state['review_requested'] = False
        state['error'] = None
        self.store.save(state, [('answer_undone', 'Last answer undone. Dependent drafts and questions will be rebuilt.', {'answer_id': answer['id']})])
        return state

    def action(self, sid, action):
        state = self.store.get(sid)
        if state.get('workflow_version') == 3 and action in ('review', 'submit_round'):
            return self.submit_round(state)
        if state.get('workflow_version') == 3 and action == 'continue':
            return self.reopen_round(state)
        if action == 'show_details':
            state['show_details'] = True
            state['current'] = None
            self.store.save(state, [('details_enabled', 'Optional details are available.', {})])
            return state
        if action == 'pause':
            state['paused'] = True
        elif action == 'resume':
            state['paused'] = False
        elif action == 'retry':
            state['error'] = None
            if state['max_calls'] and state['calls'] >= state['max_calls']:
                state['max_calls'] += 20
        elif action == 'review':
            state['paused'] = False
            state['review_requested'] = True
        elif action == 'continue':
            state['review'] = None
            state['review_requested'] = False
            state['paused'] = False
        else:
            raise ValueError('Unknown action')
        self.store.save(state, [(action, {'pause': 'Paused. Answers are saved.', 'resume': 'Review resumed.', 'retry': 'Retry requested.', 'review': 'Preparing a review from all saved answers.', 'continue': 'Continuing refinement.'}[action], {})])
        return state

    def accept(self, sid, request):
        state = self.store.get(sid)
        review = state['review']
        if not review or review['id'] != request.snapshot_id or review['version'] != state['version']:
            raise ValueError('Review snapshot is stale. Prepare a new review before accepting.')
        if not review['answers']:
            raise ValueError('Record at least one choice before confirming your preferences.')
        existing = next((a for a in state['acceptances'] if a['snapshot_id'] == review['id']), None)
        if not existing:
            record = {'snapshot_id': review['id'], 'reviewer': request.reviewer, 'time': now(),
                      'document_hashes': review['document_hashes'], 'version': state['version'],
                      'scope': 'Confirmation of recorded preferences and disclosed unresolved choices. This does not approve unseen documents or authorize execution.'}
            state['acceptances'].append(record)
            state['paused'] = True
            self.store.save(state, [('accepted', 'The participant confirmed their recorded preferences.', {'snapshot_id': review['id'], 'reviewer': request.reviewer})])
        return state

    def context(self, state, hypothetical=None, topic=None):
        return {'title': state['title'], 'documents': state['drafts'], 'original_documents': state['documents'],
                'answers': active_answers(state), 'questions': state['questions'],
                'findings': [Finding.model_validate(f).model_dump() for f in state['findings']],
                'missing_references': state['missing_links'], 'hypothetical': hypothetical or [], 'topic': topic,
                'answer_watermark': state['seq'], 'state_version': state['version']}

    def validate_result(self, state, result, kind, hypothetical):
        sources = {d['name'] for d in rounds.context_documents(state)}
        known = {q['id']: q for q in state['questions']}
        if len({q.id for q in result.questions}) != len(result.questions):
            raise ProviderError('Generated duplicate question IDs; retry to regenerate.')
        for q in result.questions:
            if state.get('workflow_version') == 3 and q.id in state['preparation']['question_ids']:
                raise ProviderError('Generated question reused an ID in this preparation; use fresh IDs for each branch.')
            known[q.id] = q.model_dump()
        for index, q in enumerate(result.questions):
            if not set(q.reopens_answer_ids) <= {a['id'] for a in state['answers']}:
                raise ProviderError('Question reopened an unknown answer.')
            if not set(q.sources) <= sources:
                raise ProviderError('Generated question referenced a missing source document.', details={
                    'field': f'questions[{index}].sources', 'received': q.sources,
                    'allowed': sorted(sources), 'unknown': sorted(set(q.sources) - sources)})
            for c in q.requires:
                parent = known.get(c.question_id)
                if not parent or c.option_id not in {o['id'] for o in parent['options']} | set(SPECIAL):
                    raise ProviderError('Generated branch has an invalid prerequisite.')
            if kind == 'expand' and not all(c in [x.model_dump() for x in q.requires] for c in hypothetical):
                raise ProviderError('Speculative question omitted its hypothetical prerequisites.')
        def visit(qid, path):
            if qid in path:
                raise ProviderError('Generated question dependencies contain a cycle.')
            for c in known[qid]['requires']:
                visit(c['question_id'], path | {qid})
        for q in result.questions:
            visit(q.id, set())
        if kind == 'expand' and (result.edits or result.findings or result.invalidations or result.addenda or result.planner_questions or result.assessment):
            raise ProviderError('Speculative generation attempted to change actual proposal state.')
        existing_ids = {q['id'] for q in state['questions']}
        if any(i.question_id not in existing_ids for i in result.invalidations):
            raise ProviderError('Invalidation referenced an unknown question.')
        if kind == 'bootstrap' and result.edits:
            raise ProviderError('Bootstrap cannot edit documents before human answers.')
        for index, finding in enumerate(result.findings):
            if not set(finding.sources) <= sources:
                raise ProviderError('Generated finding referenced a missing source document.', details={
                    'field': f'findings[{index}].sources', 'received': finding.sources,
                    'allowed': sorted(sources), 'unknown': sorted(set(finding.sources) - sources)})
        active_ids = {a['id'] for a in active_answers(state)}
        for q in result.planner_questions:
            if not set(q.sources) <= sources or not set(q.answer_ids) <= {a['id'] for a in state['answers']}:
                raise ProviderError('Planner question lacked valid source or answer provenance.')
        for edit in result.edits:
            if edit.document not in sources or not set(edit.answer_ids) <= active_ids:
                raise ProviderError('Document edit lacked valid source or real-answer provenance.')

    def merge(self, state, base, result, kind, hypothetical):
        if state.get('workflow_version') == 3 and kind in ('prepare', 'expand', 'audit', 'assess'):
            return self.merge_round(state, base, result, kind, hypothetical)
        # Follow-up wording and relevance depend on the answer snapshot too,
        # not just document edits. A newer answer can reject that whole framing.
        if kind in ('reconcile', 'synthesize') and state['version'] != base['version']:
            state['watermark'] = base['seq']
            state['force'] = True
            return [('stale_generation_skipped', 'Newer answers arrived; follow-ups and synthesis will be regenerated.',
                     {'job_watermark': base['seq'], 'current_sequence': state['seq']})]
        if kind == 'expand' and any(values(state).get(c['question_id'], c['option_id']) != c['option_id'] for c in hypothetical):
            return [('stale_generation_skipped', 'The participant ruled out this prefetched branch; its questions were discarded.', {})]
        self.validate_result(state, result, kind, hypothetical)
        retired = []
        # Relevance judgments also depend on the real-answer snapshot.
        if state['version'] == base['version']:
            for invalidation in result.invalidations:
                if invalidation.question_id in values(state):
                    continue
                q = next(q for q in state['questions'] if q['id'] == invalidation.question_id)
                q['disabled'] = True
                q['disabled_reason'] = invalidation.reason
                q['invalidated_at'] = base['seq']
                retired.append(invalidation.model_dump())
        known = {q['id'] for q in state['questions']}
        added = 0
        pending = [q for q in result.questions if q.id not in known]
        while pending and len(state['questions']) < self.pool_cap:
            model = next((q for q in pending if all(c.question_id in known for c in q.requires)), None)
            if model is None:
                break
            pending.remove(model)
            q = model.model_dump()
            q['version'] = digest([q, state['epoch']])[:20]
            q['origin'] = kind
            q['generated_at'] = base['seq']
            q['disabled'] = False
            state['questions'].append(q)
            known.add(q['id'])
            added += 1
        events = [('questions_prepared', f'{added} questions prepared ({kind}).', {'added': added, 'pool': len(state['questions'])})]
        if retired:
            events.append(('questions_invalidated', f'{len(retired)} irrelevant questions retired.', {'invalidations': retired}))
        if kind != 'expand':
            # Never apply prose against a state that acquired newer human answers.
            if state['version'] == base['version']:
                updated = copy.deepcopy(state['drafts'])
                for edit in result.edits:
                    doc = next(d for d in updated if d['name'] == edit.document)
                    if doc['content'].count(edit.before) != 1:
                        raise ProviderError('A proposed edit did not match exactly one current passage. No edits applied.')
                    doc['content'] = doc['content'].replace(edit.before, edit.after, 1)
                state['drafts'] = updated
                for edit in result.edits:
                    state['edits'].append(edit.model_dump() | {'time': now(), 'version': state['version']})
                state['findings'] = [f.model_dump() for f in result.findings]
                state['ready_for_review'] = result.ready_for_review
                if result.edits:
                    events.append(('draft_updated', f'{len(result.edits)} document edits applied to the draft.', {'version': state['version']}))
            elif result.edits:
                events.append(('stale_edits_skipped', 'Newer answers arrived; document edits will be regenerated.', {}))
            state['watermark'] = base['seq']
            # New scope answers may have requested another early reconciliation.
            if state['version'] == base['version']:
                state['force'] = False
            if kind == 'bootstrap':
                state['bootstrapped'] = True
            if kind == 'synthesize' and state['version'] == base['version']:
                unresolved = [{'text': a['question_text'], 'response': a['label']} for a in active_answers(state) if a['option_id'] in SPECIAL]
                blockers = [f['text'] for f in state['findings'] if f['status'] == 'conflict']
                blockers += [a['question_text'] for a in active_answers(state)
                             if a['kind'] in ('scope', 'readiness') and a['option_id'] in ('not_sure', 'none_fit')]
                snapshot = {'id': uid(), 'version': state['version'], 'watermark': state['seq'], 'created_at': now(),
                            'summary': result.summary,
                            'document_hashes': {d['name']: hashlib.sha256(d['content'].encode('utf-8')).hexdigest()
                                                for d in state['drafts']},
                            'documents': copy.deepcopy(state['drafts']), 'findings': copy.deepcopy(state['findings']),
                            'answers': copy.deepcopy(active_answers(state)), 'unresolved': unresolved, 'blockers': blockers}
                state['review'] = snapshot
                state['reviews'].append(copy.deepcopy(snapshot))
                state['review_requested'] = False
                events.append(('review_ready', 'Versioned review snapshot is ready for your inspection.', {'snapshot_id': snapshot['id']}))
        select_card(state)
        return events

    async def run_job(self, sid, kind, hypothetical=None, topic=None):
        hypothetical = hypothetical or []
        base = self.store.get(sid)
        if base['paused'] or base['error']:
            return
        if base['max_calls'] and base['calls'] >= base['max_calls']:
            if kind != 'expand' or base.get('workflow_version') == 3:
                base['error'] = 'Session call budget reached. Continue with 20 more calls to process your saved answers.'
                self.store.save(base, [('budget_reached', base['error'], {})])
            return
        job = {'id': uid(), 'kind': kind, 'status': 'running', 'started_at': now(), 'watermark': base['seq'],
               'epoch': base['epoch'], 'hypothetical': hypothetical, 'round': base.get('round_number', 1)}
        trace = Trace(sid, job['id'])
        debug_details = {'debug_dir': str(trace.path)} if trace.path else {}
        job.update(debug_details)
        base['jobs'].append(job)
        base['calls'] += 1
        if kind == 'reconcile':
            base['last_refill'] = base['seq']
        if kind == 'expand' and base.get('workflow_version') != 3:
            base['expanded'].append(digest(hypothetical))
        self.store.save(base, [('job_started', f'{kind.capitalize()} started.', {'job_id': job['id'], 'watermark': base['seq'], 'hypothetical': hypothetical, **debug_details})])
        started = time.monotonic()
        trace_token = current_trace.set(trace)
        def record_usage(usage):
            # Commit usage before parsing/merging, so failed output, cancellation,
            # and stale results cannot erase requests that already used tokens.
            latest = self.store.get(sid)
            target = next(j for j in latest['jobs'] if j['id'] == job['id'])
            target.update(usage)
            self.store.save(latest, [('generation_usage', 'Generation token usage updated.',
                                     {'job_id': job['id'], **billing_usage(usage)})])
        def record_file(kind, message, details):
            latest = self.store.get(sid)
            self.store.save(latest, [(kind, message, {'job_id': job['id'], **details})])
        file_token = current_file_reporter.set(record_file)
        usage_token = current_usage_reporter.set(record_usage)
        try:
            context = self.round_context(base, kind, hypothetical, topic) if base.get('workflow_version') == 3 and kind in ('prepare','expand','audit','assess') else self.context(base, hypothetical, topic)
            trace.write('context.json', {'session_id': sid, 'job_id': job['id'], 'kind': kind,
                                         'provider': base['provider'], 'epoch': base['epoch'], 'context': context})
            async with self.semaphore:
                current = self.store.get(sid)
                if current['paused'] or current['epoch'] != base['epoch'] or (kind == 'expand' and current['review_requested']):
                    raise asyncio.CancelledError()
                output, usage = await self.providers[base['provider']].generate(kind, context)
            conversation = usage.pop('_conversation', None)
            trace.write('generation.json', {'output': output.model_dump(), 'usage': usage})
            state = self.store.get(sid)
            target = next(j for j in state['jobs'] if j['id'] == job['id'])
            target.update(status='complete', elapsed_seconds=round(time.monotonic() - started, 2), **usage)
            if state['epoch'] != base['epoch'] or state['paused'] or (kind == 'expand' and (state['review_requested'] or state['review'])):
                target['status'] = 'discarded'
                events = [('job_discarded', 'An obsolete generation result was discarded.', {'job_id': job['id']})]
            else:
                events = self.merge(state, base, output, kind, hypothetical)
                if state.get('workflow_version') == 3 and kind in ('prepare', 'expand'):
                    node = digest(hypothetical) if hypothetical else 'root'
                    state['preparation']['nodes'][node] = conversation or context['_history'] + [text_message('assistant', output.model_dump_json())]
                    if kind == 'expand':
                        parent = next(q for q in base['questions'] if q['id'] == hypothetical[-1]['question_id'])
                        warmed = state['preparation'].setdefault('warmed_nodes', [])
                        if parent['prefix_node'] not in warmed:
                            warmed.append(parent['prefix_node'])
                events.append(('job_completed', output.summary, {'job_id': job['id'], 'elapsed_seconds': target['elapsed_seconds'], **billing_usage(usage)}))
            self.store.save(state, events)
            trace.write('result.json', {'status': target['status'], 'events': events,
                                        'state_version': state['version'], 'watermark': state['watermark']})
        except asyncio.CancelledError:
            state = self.store.get(sid)
            target = next(j for j in state['jobs'] if j['id'] == job['id'])
            target['status'] = 'interrupted'
            target['elapsed_seconds'] = round(time.monotonic() - started, 2)
            self.store.save(state, [('job_interrupted', f'{kind.capitalize()} interrupted; saved answers are intact.', {'job_id': job['id']})])
        except Exception as exc:
            trace.failure('failure.json', exc, stage='generation_or_validation')
            state = self.store.get(sid)
            target = next(j for j in state['jobs'] if j['id'] == job['id'])
            target['status'] = 'failed'
            target['elapsed_seconds'] = round(time.monotonic() - started, 2)
            message = str(exc) if isinstance(exc, ProviderError) else f'Generation failed ({type(exc).__name__}). Saved answers are intact.'
            target['error'] = message
            if (kind != 'expand' or state.get('workflow_version') == 3) and state['epoch'] == base['epoch']:
                state['error'] = message
            self.store.save(state, [('job_failed', message, {'job_id': job['id'], 'kind': kind, **debug_details})])
        finally:
            current_file_reporter.reset(file_token)
            current_usage_reporter.reset(usage_token)
            current_trace.reset(trace_token)

    def round_context(self, state, kind, hypothetical, topic):
        prep = state['preparation']
        context = copy.deepcopy(prep['context'])
        if kind == 'assess':
            context['documents'] = copy.deepcopy(rounds.context_documents(state))
            context['answers'] = copy.deepcopy(state['answers'])
        context.update(hypothetical=hypothetical, topic=topic, questions=state['questions'],
                       answers=active_answers(state), coverage=rounds.coverage(state),
                       planner_questions=state['planner_questions'], phase=state['phase'])
        if kind == 'expand':
            # The generating node of the selected question is its exact parent
            # transcript; do not splice in siblings or reserialize older turns.
            parent = next(q for q in state['questions'] if q['id'] == hypothetical[-1]['question_id'])
            history = prep['nodes'].get(parent.get('prefix_node', 'root'))
            if history is None:
                raise ProviderError('Missing persisted parent prefix; prepare this branch again.')
            context['_history'] = history + [text_message('user', 'EXPAND this hypothetical path; never treat it as actual feedback:\n' + stable_json(hypothetical))]
        else:
            shared = prep['context'] if kind != 'assess' else prep['context'] | {'documents': rounds.context_documents(state), 'answers': state['answers']}
            history = root_messages(shared)
            task = {'kind': kind, 'questions': state['questions'], 'answers': active_answers(state),
                    'coverage': context['coverage'], 'planner_questions': state['planner_questions'],
                    'round': state['round_number']}
            context['_history'] = history + [text_message('user', kind.upper() + '\n' + stable_json(task))]
        return context

    def publish_package(self, state):
        prep = state['preparation']
        ids = prep['question_ids']
        package = dict(id=uid(), round=state['round_number'], bundle_version=state['bundle_version'],
                       created_at=now(), question_ids=list(ids), source_hashes={d['name']: digest(d['content']) for d in rounds.context_documents(state)})
        state['package'] = package
        state['phase'] = 'ready'
        state['bootstrapped'] = True
        state['current'] = None
        payload = package | {'questions': [q for q in state['questions'] if q['id'] in ids]}
        rounds.artifact(state, 'question_package', f'round-{state["round_number"]}-questions.json', json.dumps(payload, indent=2))
        select_card(state)
        return [('package_ready', f'Round {state["round_number"]} is ready with {len(ids)} prepared questions.', {'package_id': package['id'], 'round': state['round_number']})]

    def merge_round(self, state, base, result, kind, hypothetical):
        if state['version'] != base['version'] or state['bundle_version'] != base['bundle_version']:
            raise ProviderError('The input bundle changed during generation. Retry against the saved context.')
        self.validate_result(state, result, kind, hypothetical)
        if result.edits:
            raise ProviderError('Prepared rounds produce addenda; original documents must not be rewritten.')
        if kind == 'assess' and result.questions:
            raise ProviderError('Assessment must hand off to preparation instead of publishing questions directly.')
        if kind == 'assess' and result.assessment is None:
            raise ProviderError('Assessment output must say whether clarity is sufficient, more questions are needed, or planners must reply.')
        if kind != 'assess' and (result.addenda or result.assessment):
            raise ProviderError('Only feedback assessment may publish refinement addenda.')
        prep = state['preparation']
        for finding in result.findings:
            item = finding.model_dump()
            if item not in state['findings']:
                state['findings'].append(item)
        for p in result.planner_questions:
            key = f'r{state["round_number"]}-{p.id}'
            if not any(q['id'] == key for q in state['planner_questions']):
                state['planner_questions'].append(p.model_dump() | {'id': key, 'status': 'open', 'round': state['round_number']})
        if kind == 'assess':
            if not result.addenda:
                raise ProviderError('Assessment must produce a refinement addendum describing feedback and outstanding questions.')
            for index, doc in enumerate(result.addenda):
                name = f'round-{state["round_number"]}-{index + 1}-{doc.name}'
                rounds.artifact(state, 'addendum', name, doc.content,
                                feedback_id=state['feedback_files'][-1]['id'])
            assessment = result.assessment.model_dump() | {'id': uid(), 'round': state['round_number'],
                          'created_at': now(), 'feedback_id': state['feedback_files'][-1]['id']}
            blocking = [q for q in state['planner_questions'] if q['status'] == 'open' and q['blocking']]
            if assessment['outcome'] == 'planner_input' and not blocking:
                raise ProviderError('Planner-input outcome must include an open blocking planner question.')
            # A local model cannot silently close an unanswered planner dependency.
            if blocking:
                assessment['outcome'] = 'planner_input'
            state['assessments'].append(assessment)
            rounds.artifact(state, 'assessment', f'round-{state["round_number"]}-assessment.json', json.dumps(assessment, indent=2))
            state['watermark'] = state['seq']
            state['review_requested'] = False
            state['force'] = False
            state['review'] = None
            outstanding = [q for q in state['planner_questions'] if q['status'] == 'open']
            rounds.artifact(state, 'open_questions', f'round-{state["round_number"]}-open-questions.json',
                            json.dumps({'questions': outstanding, 'feedback_id': assessment['feedback_id']}, indent=2))
            if assessment['outcome'] == 'more_questions':
                state['round_number'] += 1
                state['round_start_seq'] = state['seq']
                rounds.start_preparation(state)
            elif assessment['outcome'] == 'planner_input':
                state['phase'] = 'waiting_planners'
                request = {'session_id': state['id'], 'bundle_version': state['bundle_version'],
                           'questions': blocking, 'feedback_id': assessment['feedback_id'],
                           'context': rounds.context_documents(state), 'answers': state['answers']}
                rounds.artifact(state, 'planner_request', f'round-{state["round_number"]}-planner-questions.json', json.dumps(request, indent=2))
            else:
                state['phase'] = 'complete'
            return [('assessment_ready', assessment['participant_summary'], {'outcome': assessment['outcome'], 'round': assessment['round']})]
        known = {q['id']: q for q in state['questions']}
        actual = values(state)
        answered_issues = {rounds.issue_key(a) for a in active_answers(state) if a['option_id'] not in ('not_sure', 'none_fit')}
        normalized_answers = {re.sub(r'\W+', '', a['question_text']).lower() for a in active_answers(state)}
        added = 0
        for invalidation in result.invalidations:
            q = known[invalidation.question_id]
            if q['id'] not in actual:
                q.update(disabled=True, disabled_reason=invalidation.reason)
        pending = list(result.questions)
        usable = set(actual) | set(prep['question_ids'])
        while pending:
            model = next((m for m in pending if all(c.question_id in usable for c in m.requires)), None)
            if model is None:
                break  # Suppressed or capped parent: never publish an orphan.
            pending.remove(model)
            q = model.model_dump()
            if q['id'] in actual:
                continue
            if not q['reopens_answer_ids'] and (rounds.issue_key(q) in answered_issues or re.sub(r'\W+', '', q['text']).lower() in normalized_answers):
                continue
            if len(prep['question_ids']) >= prep['cap']:
                break
            # Refuse orphaned children if a parent was omitted as already settled.
            if any(c['question_id'] not in known and c['question_id'] not in {m.id for m in result.questions} for c in q['requires']):
                continue
            q.update(version=digest([q, prep['id']])[:20], origin=kind, generated_at=state['seq'],
                     disabled=False, prefix_node=digest(hypothetical) if hypothetical else 'root',
                     package_round=state['round_number'])
            if q['id'] in known:
                # Reusing an unanswered ID updates the current bank; published
                # packages remain immutable artifacts with their original wording.
                state['questions'][state['questions'].index(known[q['id']])] = q
            else:
                state['questions'].append(q)
            known[q['id']] = q
            usable.add(q['id'])
            if q['id'] not in prep['question_ids']:
                prep['question_ids'].append(q['id'])
                added += 1
        if kind == 'prepare':
            prep['roots_done'] = True
        if kind == 'expand':
            prep['expanded'].append(digest(hypothetical))
        events = [('questions_prepared', f'{added} questions prepared ({kind}).', {'added': added, 'pool':len(prep['question_ids'])})]
        if kind == 'audit':
            prep['audited'] = True
            events += self.publish_package(state)
        return events

    def preparation_branch(self, state, reserved=(), warming=()):
        prep = state['preparation']
        if len(prep['question_ids']) >= min(prep['target'], prep['cap']):
            return None
        questions = [q for q in state['questions'] if q['id'] in prep['question_ids'] and not q.get('disabled')]
        # Explore breadth and importance first, while allowing recursive depth.
        questions.sort(key=lambda q: (len(q['requires']), -q['priority'], q['topic']))
        actual = values(state)
        for q in questions:
            if q.get('prefix_node', 'root') in warming and q.get('prefix_node', 'root') not in prep.get('warmed_nodes', []):
                continue
            if len(q['requires']) >= prep['depth'] or q['id'] in actual:
                continue
            if any(c['question_id'] in actual and actual[c['question_id']] != c['option_id'] for c in q['requires']):
                continue
            for option in q['options']:
                path = q['requires'] + [{'question_id':q['id'], 'option_id':option['id']}]
                if digest(path) not in prep['expanded'] and digest(path) not in reserved:
                    return path, q['topic']
        return None

    def schedule_round(self, state):
        self.tasks = {k:t for k,t in self.tasks.items() if not t.done()}
        if self.stopping or state['paused'] or state['error']:
            return
        key = (state['id'], 'main')
        if key in self.tasks and not self.tasks[key].done():
            return
        if state['phase'] == 'assessing':
            self.tasks[key] = asyncio.create_task(self.run_job(state['id'], 'assess'))
            return
        if state['phase'] != 'preparing':
            return  # Opening or answering a ready session never schedules work.
        prep = state['preparation']
        if not prep['roots_done']:
            self.tasks[key] = asyncio.create_task(self.run_job(state['id'], 'prepare'))
            return
        if prep['audited']:
            return
        active = [k for k,t in self.tasks.items() if k[0] == state['id'] and k[1] == 'expand' and not t.done()]
        reserved = {k[2] for k in active}
        warming = {k[3] for k in active}
        while len(active) < self.prefetch_concurrency:
            branch = self.preparation_branch(state, reserved, warming)
            if not branch:
                break
            path, topic = branch
            parent = next(q for q in state['questions'] if q['id'] == path[-1]['question_id'])['prefix_node']
            branch_key = (state['id'], 'expand', digest(path), parent)
            # One first child establishes the reusable parent prefix. Subsequent
            # siblings may run together; actual provider cache hits are measured.
            self.tasks[branch_key] = asyncio.create_task(self.run_job(state['id'], 'expand', path, topic))
            active.append(branch_key)
            reserved.add(branch_key[2])
            warming.add(parent)
        # All concurrent results must be merged before auditing/publishing.
        if not active:
            self.tasks[key] = asyncio.create_task(self.run_job(state['id'], 'audit'))

    def submit_round(self, state, submission=None):
        if submission:
            if submission.request_id in state['requests']:
                return state
            if submission.package_id != (state.get('package') or {}).get('id'):
                raise ValueError('This question package has changed. Refresh before submitting feedback.')
        if state['phase'] in ('assessing', 'waiting_planners', 'complete'):
            return state
        if state['phase'] != 'ready':
            raise ValueError('Wait for preparation to finish before submitting this round.')
        snapshot = rounds.feedback_snapshot(state)
        entry = rounds.artifact(state, 'feedback', f'round-{state["round_number"]}-feedback.json', json.dumps(snapshot, indent=2))
        if submission:
            state['requests'][submission.request_id] = entry['id']
        state['feedback_files'].append({'id':entry['id'], 'round':state['round_number'], 'sequence':state['seq']})
        state.update(phase='assessing', paused=False, review_requested=True, current=None)
        self.store.save(state, [('feedback_submitted', 'Your feedback is saved. You can leave while we assess it.', {'round':state['round_number'], 'feedback_id':entry['id']})])
        return state

    def reopen_round(self, state):
        if state['phase'] not in ('complete', 'waiting_planners', 'ready'):
            raise ValueError('Wait for the current preparation or assessment to finish.')
        state.update(phase='ready', paused=False, review=None, review_requested=False, show_details=True)
        state['epoch'] += 1
        state['round_number'] += 1
        state['round_start_seq'] = state['seq']
        self.store.save(state, [('round_reopened', 'You can continue choosing or undo your last answer.', {})])
        return state

    def planner_reply(self, sid, reply):
        state = self.store.get(sid)
        if reply.request_id in state['requests']:
            return state
        if state['phase'] not in ('waiting_planners', 'complete', 'ready') or reply.bundle_version != state['bundle_version']:
            raise ValueError('The context changed or generation is running. Refresh before supplying the reply.')
        pending = {q['id'] for q in state['planner_questions'] if q['status'] == 'open'}
        if not set(reply.resolves) <= pending:
            raise ValueError('Reply references a planner question that is not open.')
        state['bundle_version'] += 1
        reply_id = uid()
        if reply.message.strip():
            rounds.artifact(state, 'planner_reply', f'planner-{reply_id[:8]}-reply.md', reply.message.strip(), reply_id=reply_id)
        for i, doc in enumerate(reply.documents):
            rounds.artifact(state, 'planner_document', f'planner-{reply_id[:8]}-{i+1}-{doc.name}', doc.content, reply_id=reply_id)
        for q in state['planner_questions']:
            if q['id'] in reply.resolves:
                q.update(status='answered', reply_id=reply_id)
        state['planner_replies'].append(dict(id=reply_id, request_id=reply.request_id, resolves=reply.resolves,
                                             bundle_version=state['bundle_version'], message=reply.message, created_at=now()))
        state['requests'][reply.request_id] = reply_id
        state['round_number'] += 1
        state['version'] += 1
        state['epoch'] += 1
        state['round_start_seq'] = state['seq']
        state['error'] = None
        state['paused'] = False
        rounds.start_preparation(state)
        self.store.save(state, [('planner_reply_received', 'Follow-on context received. Preparing questions only where clarification is needed.', {'reply_id': reply_id, 'bundle_version':state['bundle_version']})])
        return state

    def next_branch(self, state):
        if len(state['questions']) >= self.pool_target or state['calls'] >= state['max_calls'] - 2:
            return None
        # Prefetch cannot spend the reconciliation budget, or run indefinitely
        # while the person is idle. Real answers gradually release more work.
        speculative_calls = sum(j['kind'] == 'expand' for j in state['jobs'])
        allowance = min(state['max_calls'] // 2, self.prefetch_ahead + len(active_answers(state)) // 2)
        if speculative_calls >= allowance:
            return None
        # Include recently answered parents so their unused branches can be prefetched.
        ordered = sorted(state['questions'], key=lambda q: (q['id'] != state.get('current'), q['topic'] != state.get('topic'), -q['priority']))
        for q in ordered:
            if q.get('disabled') or len(q['requires']) >= 2:
                continue
            actual = values(state)
            if any(c['question_id'] in actual and actual[c['question_id']] != c['option_id'] for c in q['requires']):
                continue
            for option in q['options'][:2]:
                if q['id'] in actual and actual[q['id']] != option['id']:
                    continue
                path = q['requires'] + [{'question_id': q['id'], 'option_id': option['id']}]
                if digest(path) not in state['expanded']:
                    return path, q['topic']
        return None

    def schedule(self, state):
        if state.get('workflow_version') == 3:
            return self.schedule_round(state)
        sid = state['id']
        if state['paused'] or state['error'] or state['review']:
            return
        main_key, spec_key = (sid, 'main'), (sid, 'spec')
        main_busy = main_key in self.tasks and not self.tasks[main_key].done()
        spec_busy = spec_key in self.tasks and not self.tasks[spec_key].done()
        pending = [a for a in active_answers(state) if a['seq'] > state['watermark']]
        kind = None
        if not main_busy:
            if not state['bootstrapped']:
                kind = 'bootstrap'
            elif state['review_requested']:
                kind = 'synthesize'  # Synthesis reconciles the complete actual-answer snapshot, including partial batches.
            elif state['force'] or len(pending) >= 4 or (pending and (len(candidates(state)) <= 2 or time.time() - state['last_answer_at'] >= 30)):
                kind = 'reconcile'
            elif not candidates(state) and not state['ready_for_review'] and state['last_refill'] != state['seq']:
                kind = 'reconcile'
        if kind:
            self.tasks[main_key] = asyncio.create_task(self.run_job(sid, kind))
        if state['bootstrapped'] and not state['review_requested'] and not spec_busy and not kind and not main_busy and not state['ready_for_review']:
            branch = self.next_branch(state)
            if branch:
                self.tasks[spec_key] = asyncio.create_task(self.run_job(sid, 'expand', *branch))

    async def loop(self):
        while not self.stopping:
            for state in self.store.all():
                self.schedule(state)
            await asyncio.sleep(.2)

    async def start(self):
        for state in self.store.all():
            if state.get('question_policy_version', 1) < QUESTION_POLICY_VERSION:
                # Keep the previous round for audit, but do not turn editorial
                # answers into product preferences or show its cached cards.
                state.setdefault('previous_rounds', []).append({
                    'policy_version': state.get('question_policy_version', 1), 'questions': state['questions'],
                    'drafts': state['drafts'], 'edits': state['edits'], 'review': state['review']})
                for answer in state['answers']:
                    if answer['active']:
                        answer['active'] = False
                        answer['superseded_reason'] = 'previous_document_review_round'
                state.update(question_policy_version=QUESTION_POLICY_VERSION, questions=[], current=None, topic=None,
                             bootstrapped=False, expanded=[], last_refill=None, error=None, force=False,
                             review=None, review_requested=False, ready_for_review=False, findings=[], edits=[],
                             drafts=copy.deepcopy(state['documents']), watermark=state['seq'])
                state['epoch'] += 1
                state['version'] += 1
                self.store.save(state, [('preference_round_started', 'Starting a fresh preference interview; the previous round remains in the audit history.', {})])
            # Retire incompatible cached cards intact; never silently remove a
            # fourth alternative or discard an existing preference.
            if state.get('answer_layout_version', 1) < 2:
                retired = {q['id'] for q in state['questions'] if len(q['options']) > 3 and q['id'] not in values(state)}
                while True:
                    descendants = {q['id'] for q in state['questions'] if q['id'] not in values(state)
                                   and any(c['question_id'] in retired for c in q['requires'])}
                    if descendants <= retired:
                        break
                    retired |= descendants
                for q in state['questions']:
                    if q['id'] in retired:
                        q['disabled'] = True
                        q['disabled_reason'] = 'Replace this cached card with at most three substantive choices.'
                state['answer_layout_version'] = 2
                if retired:
                    state['current'] = None
                    state['force'] = True
                    state['epoch'] += 1
                    state['version'] += 1
                    state['expanded'] = []
                self.store.save(state, [('answer_layout_updated', 'Down now opens a rejection follow-up. Existing answers are preserved.', {'retired_questions': sorted(retired)})])
            if state.get('workflow_version') != 3:
                rounds.initialize(state)
                state['epoch'] += 1
                state['review'] = None
                state['review_requested'] = False
                state['max_calls'] = self.max_calls
                if state.get('error', '') and 'budget reached' in state['error']:
                    state['error'] = None
                self.store.save(state, [('prepared_rounds_enabled', 'Preparing an interview package from saved documents and prior answers.', {})])
            interrupted = [j for j in state['jobs'] if j['status'] == 'running']
            for job in interrupted:
                job['status'] = 'interrupted'
            if interrupted:
                state['force'] = True
                self.store.save(state, [('recovered', 'Recovered saved session after interrupted generation.', {})])
        self.loop_task = asyncio.create_task(self.loop())

    async def stop(self):
        self.stopping = True
        if self.loop_task:
            self.loop_task.cancel()
        for task in self.tasks.values():
            task.cancel()
        await asyncio.gather(*(list(self.tasks.values()) + ([self.loop_task] if self.loop_task else [])), return_exceptions=True)
