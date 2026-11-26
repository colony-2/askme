"""Artifact-oriented prepared rounds. Derived issue coverage is not a decision ledger."""
import copy
import hashlib
import json
import os
import uuid

from .store import now


def fingerprint(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def issue_key(q):
    return q.get('issue') or q.get('question_id') or q['id']


def context_documents(state):
    # Original inputs remain intact. Addenda and planner material accumulate.
    return state['documents'] + [dict(name=a['name'], content=a['content']) for a in state.get('artifacts', [])
                                 if a['kind'] in ('addendum', 'planner_document', 'planner_reply')]


def artifact(state, kind, name, content, **metadata):
    entry = dict(id=uuid.uuid4().hex, kind=kind, name=name, content=content,
                 created_at=now(), round=state['round_number'], bundle_version=state['bundle_version'],
                 input_ids=[a['id'] for a in state.get('artifacts', []) if a['kind'] != 'question_package'], **metadata)
    entry['sha256'] = hashlib.sha256(content.encode()).hexdigest()
    state['artifacts'].append(entry)
    return entry


def initialize(state):
    state.update(workflow_version=3, round_number=1, bundle_version=1, phase='preparing',
                 artifacts=[], planner_questions=[], planner_replies=[], assessments=[],
                 preparations=[], feedback_files=[], round_start_seq=state['seq'],
                 show_details=False, package=None, preparation=None)
    start_preparation(state)


def start_preparation(state):
    if state.get('preparation'):
        state['preparations'].append(copy.deepcopy(state['preparation']))
    state['phase'] = 'preparing'
    state['review'] = None
    state['review_requested'] = False
    state['current'] = None
    state['show_details'] = False
    state['ready_for_review'] = False
    prep = dict(id=uuid.uuid4().hex, round=state['round_number'], started_at=now(),
                base_seq=state['seq'], bundle_version=state['bundle_version'],
                roots_done=False, audited=False, expanded=[], question_ids=[], nodes={},
                target=max(8, int(os.getenv('QUESTION_POOL_TARGET', '64'))),
                cap=max(16, int(os.getenv('QUESTION_POOL_CAP', '256'))),
                depth=max(1, min(6, int(os.getenv('PREFETCH_DEPTH', '3')))),
                # Freeze all shared input once. Sibling calls must not rewrite it.
                context={'title': state['title'], 'documents': copy.deepcopy(context_documents(state)),
                         'answers': copy.deepcopy(state['answers']),
                         'prior_questions': copy.deepcopy(state['questions']),
                         'planner_questions': copy.deepcopy(state['planner_questions']),
                         'planner_replies': copy.deepcopy(state['planner_replies']),
                         'round': state['round_number']})
    state['preparation'] = prep


def indifference(state, topic):
    answers = [a for a in state['answers'] if a['active'] and a['topic'] == topic]
    count = sum(a['option_id'] == 'dont_care' for a in answers)
    threshold = max(2, int(os.getenv('INDIFFERENCE_THRESHOLD', '3')))
    # Explicit, tunable heuristic. No irreversible pruning and no inferred consent.
    return count >= threshold and count / max(1, len(answers)) >= .6


def score(state, q):
    importance = q['priority']
    topic_answers = [a for a in state['answers'] if a['active'] and a['topic'] == q['topic']]
    same_topic = q['topic'] == state.get('topic')
    value = importance * 4 + (2 if same_topic else 0) + (1 if not topic_answers else 0)
    value += {'direction': 2, 'tradeoff': 1, 'detail': 0}.get(q.get('level'), 1)
    if indifference(state, q['topic']) and importance < 4:
        value -= 12
    return value


def coverage(state):
    ids = set((state.get('package') or {}).get('question_ids', []))
    active = [a for a in state['answers'] if a['active']]
    actual = {a['question_id']: a['option_id'] for a in active}
    issues = {}
    for q in state['questions']:
        if q['id'] not in ids:
            continue
        key = issue_key(q)
        answer = next((a for a in reversed(active) if issue_key(a) == key), None)
        if q.get('disabled') and not answer:
            # Rejected framing remains unresolved even when its descendants are quarantined.
            if not q.get('disabled_by'):
                continue
        if any(actual.get(c['question_id']) != c['option_id'] for c in q['requires']):
            continue
        status = 'unexamined'
        if answer:
            status = {'not_sure': 'uncertain', 'dont_care': 'delegated', 'none_fit': 'needs_reframing'}.get(answer['option_id'], 'clear')
            if answer.get('rejection_reason') == 'not_applicable':
                status = 'not_applicable'
        if q.get('reopens_answer_ids') and not any(a['question_id'] == q['id'] for a in active):
            status = 'changed_context'
        entry = dict(issue=key, topic=q['topic'], text=q['text'], importance=q['priority'], status=status)
        if key not in issues or issues[key]['importance'] < entry['importance']:
            issues[key] = entry
    remaining = [i for i in issues.values() if i['importance'] >= 4 and i['status'] not in ('clear','delegated','not_applicable')]
    resolved = sum(i['status'] in ('clear', 'delegated', 'not_applicable') for i in issues.values())
    return dict(provisional=True, issues=list(issues.values()), important_remaining=len(remaining),
                resolved=resolved, total=len(issues),
                message=(f"{len(remaining)} important choices still open" if remaining else
                         'Main choices covered; further details are optional') if issues else 'Coverage is being prepared',
                deprioritized_topics=list(dict.fromkeys(q['topic'] for q in state['questions'] if indifference(state, q['topic']))))


def feedback_snapshot(state):
    return dict(session_id=state['id'], round=state['round_number'], bundle_version=state['bundle_version'],
                package_id=(state.get('package') or {}).get('id'), sequence=state['seq'],
                created_at=now(), answers=copy.deepcopy(state['answers']),
                questions=copy.deepcopy(state['questions']), coverage=coverage(state))
