"""Chat Completions for text, Responses with native files, and a scripted demo."""
import asyncio
import json
import hashlib
import os
from pathlib import Path

import httpx
from pydantic import ValidationError

from .models import Generation
from .diagnostics import current_trace, safe_endpoint, write_trace, current_file_reporter
from .usage import UsageRecorder
from .prefixes import root_messages, request_messages, explicit_cache, text_message, stable_json


class ProviderError(Exception):
    def __init__(self, message, *, details=None):
        super().__init__(message)
        self.details = details


class APIProvider:
    def __init__(self, store=None):
        self.store = store
        self.upload_locks = {}

    def file_event(self, kind, message, **details):
        reporter = current_file_reporter.get()
        if reporter:
            reporter(kind, message, details)

    async def file_id(self, client, base, key, attachment_id):
        from .attachments import get_file
        if self.store is None:
            raise ProviderError('File inputs require the local attachment store.')
        scope = hashlib.sha256((base + '\0' + key).encode()).hexdigest()
        async with self.upload_locks.setdefault((scope, attachment_id), asyncio.Lock()):
            row = self.store.db.execute('SELECT file_id FROM provider_files WHERE scope=? AND attachment_id=?',
                                        (scope, attachment_id)).fetchone()
            if row:
                self.file_event('file_upload_reused', 'Reusing an uploaded source file.', attachment_id=attachment_id)
                return row['file_id']
            original = get_file(self.store, attachment_id)
            self.file_event('file_upload_started', f'Uploading {original["name"]} to the model provider.',
                            name=original['name'], size=original['size'])
            try:
                response = await client.post(base + '/files', headers={'Authorization': 'Bearer ' + key},
                    data={'purpose': 'user_data'}, files={'file': (original['name'], original['data'], original['mime_type'])})
            except httpx.HTTPError as exc:
                raise ProviderError(f'Upload interrupted for {original["name"]}. Retry will reuse completed uploads.') from exc
            try:
                body = response.json()
            except ValueError:
                body = {}
            write_trace('file-upload-' + attachment_id[:16] + '.json', name=original['name'], size=original['size'],
                        http_status=response.status_code, file_id=body.get('id') if isinstance(body, dict) else None)
            if response.status_code not in (200, 201) or not isinstance(body, dict) or not isinstance(body.get('id'), str):
                raise ProviderError(f'Could not upload {original["name"]} (HTTP {response.status_code}). ' + self.error_message(body, key))
            with self.store.db:
                self.store.db.execute('INSERT OR REPLACE INTO provider_files VALUES (?,?,?)', (scope, attachment_id, body['id']))
            self.file_event('file_upload_completed', f'{original["name"]} uploaded; future requests will reuse it.', name=original['name'])
            return body['id']

    @staticmethod
    def error_message(body, key):
        error = body.get('error') if isinstance(body, dict) else None
        message = error.get('message') if isinstance(error, dict) else None
        return (message.replace(key, '[REDACTED]')[:800] if isinstance(message, str) else
                'Check that this provider and model support the requested file type and endpoint.')

    async def response_messages(self, messages, client, base, key, cache):
        from .attachments import get_file
        result = request_messages(messages, cache)
        for message in result:
            if message['role'] == 'system':
                message['role'] = 'developer'
            if isinstance(message['content'], str):
                continue
            for i, block in enumerate(message['content']):
                if block['type'] == 'text':
                    block['type'] = 'input_text'
                elif block['type'] == 'attachment':
                    file_id = await self.file_id(client, base, key, block['attachment_id'])
                    original = get_file(self.store, block['attachment_id'])
                    image = original['mime_type'] in ('image/png', 'image/jpeg', 'image/webp', 'image/gif')
                    message['content'][i] = {'type': 'input_image' if image else 'input_file', 'file_id': file_id}
        return result

    async def generate(self, kind, context):
        key = os.getenv('LLM_API_KEY', '')
        model = os.getenv('LLM_MODEL', '')
        if not key or not model:
            raise ProviderError('Set LLM_API_KEY and LLM_MODEL on the server, then retry.')
        base = os.getenv('LLM_BASE_URL', 'https://api.openai.com/v1').rstrip('/')
        messages = context.get('_history') or (root_messages(context) + [text_message('user', kind.upper())])
        messages = list(messages)
        cache = explicit_cache(model, base)
        responses = any(isinstance(m['content'], list) and any(b.get('type') == 'attachment' for b in m['content']) for m in messages)
        endpoint = base + ('/responses' if responses else '/chat/completions')
        accounting = UsageRecorder(model)
        async with httpx.AsyncClient(timeout=float(os.getenv('LLM_TIMEOUT', '120'))) as client:
            # One bounded repair attempt. No raw provider body or credentials in errors.
            for attempt in range(2):
                content = None
                payload = {'model': model, 'messages': request_messages(messages, cache),
                           'response_format': {'type': 'json_object'}}
                if responses:
                    payload = {'model': model, 'input': await self.response_messages(messages, client, base, key, cache),
                               'text': {'format': {'type': 'json_object'}}, 'store': False}
                if cache:
                    payload['prompt_cache_options'] = {'mode': 'explicit', 'ttl': '30m'}
                write_trace(f'request-{attempt + 1:02}.json', endpoint=safe_endpoint(endpoint),
                            attempt=attempt + 1, body=payload)
                accounting.start()
                try:
                    response = await client.post(endpoint, headers={
                        'Authorization': 'Bearer ' + key,
                    }, json=payload)
                except httpx.TimeoutException as exc:
                    accounting.mark('timeout')
                    raise ProviderError('Model request timed out. Saved answers are safe; retry when ready.') from exc
                except httpx.HTTPError as exc:
                    accounting.mark('network_error')
                    raise ProviderError('Could not reach the model endpoint. Check LLM_BASE_URL and your network.') from exc
                except asyncio.CancelledError:
                    accounting.mark('interrupted')
                    raise
                write_trace(f'response-{attempt + 1:02}.json', attempt=attempt + 1,
                            status_code=response.status_code, request_id=response.headers.get('x-request-id'),
                            raw_body=response.text)
                try:
                    body = response.json()
                except ValueError:
                    body = None
                accounting.received(body, response.status_code)
                if response.status_code != 200:
                    error = body.get('error') if isinstance(body, dict) else None
                    if responses and isinstance(error, dict) and error.get('code') in ('file_not_found', 'file_expired'):
                        scope = hashlib.sha256((base + '\0' + key).encode()).hexdigest()
                        ids = {block['attachment_id'] for message in messages if isinstance(message['content'], list)
                               for block in message['content'] if block.get('type') == 'attachment'}
                        with self.store.db:
                            self.store.db.executemany('DELETE FROM provider_files WHERE scope=? AND attachment_id=?',
                                                      [(scope, ident) for ident in ids])
                        raise ProviderError('The provider no longer has an attached file. Retry to upload the saved originals again.')
                    raise ProviderError(f'Model endpoint returned HTTP {response.status_code}. ' + self.error_message(body, key))
                try:
                    if responses:
                        if body.get('status') != 'completed':
                            accounting.mark('incomplete')
                            raise ProviderError('The model response was incomplete. Retry or check model output limits.')
                        content = ''.join(part['text'] for item in body.get('output', []) if item.get('type') == 'message'
                                          for part in item.get('content', []) if part.get('type') == 'output_text')
                    else:
                        content = body['choices'][0]['message']['content']
                    output = Generation.model_validate_json(content)
                    accounting.mark('complete')
                    return output, accounting.snapshot() | {'_conversation': messages + [text_message('assistant', content)]}
                except (ValueError, KeyError, IndexError, TypeError) as exc:
                    accounting.mark('invalid_output')
                    trace = current_trace.get()
                    if trace:
                        trace.failure(f'parse-error-{attempt + 1:02}.json', exc, attempt=attempt + 1)
                    if attempt:
                        raise ProviderError('Model output failed JSON/schema validation twice. Retry or choose another model.')
                    if isinstance(content, str):
                        messages.append({'role': 'assistant', 'content': content})
                    feedback = json.dumps(exc.errors(include_input=False, include_context=False, include_url=False)) if isinstance(exc, ValidationError) else 'Invalid JSON response structure.'
                    messages.append({'role': 'user', 'content': 'Repair the response and return complete valid JSON. Questions must elicit concrete behavioral preferences without referring to source documents. Validation details: ' + feedback})



def question(qid, topic, text, labels, sources, *, requires=None, kind='preference', why=None, priority=2, proposal_option_id=None):
    return {'id': qid, 'topic': topic, 'text': text,
            'why': why or 'This choice changes how the feature behaves in everyday use.',
            'kind': kind, 'options': [{'id': str(i), 'label': label} for i, label in labels],
            'requires': requires or [], 'sources': sources, 'priority': priority,
            'proposal_option_id': proposal_option_id}


class DemoProvider:
    """A scripted preference interview about cell archiving, without model calls."""
    async def generate(self, kind, context):
        if kind in ('prepare', 'audit', 'assess'):
            return await self.prepared(kind, context)
        await asyncio.sleep(float(os.getenv('DEMO_DELAY', '1.2')))
        docs = context['documents']
        sources = [d['name'] for d in docs]
        known = {q['id'] for q in context['questions']}
        answers = context['answers']
        qs, edits, findings = [], [], []
        if kind == 'bootstrap':
            qs = [
                question('archive_behavior', 'What archiving means', 'When you archive a cell, what should happen to its jobs?',
                         [('keep_running', 'Keep all jobs running'), ('stop_new', 'Stop new jobs from starting'),
                          ('pause_all', 'Pause all jobs')], sources,
                         why='Hiding a cell and stopping its work have different consequences for scheduled and running jobs.',
                         priority=5, proposal_option_id='keep_running'),
                question('archive_busy', 'What archiving means', 'Should you be able to archive a cell while it has unfinished work?',
                         [('allow', 'Yes, even while work is running'), ('wait', 'Only after the work finishes')], sources,
                         why='Waiting prevents a busy cell from disappearing from your everyday list.', priority=4, proposal_option_id='allow'),
                question('archive_visibility', 'Finding cells again', 'Where should an archived cell still be easy to find?',
                         [('archive_view', 'In a separate Archived view'), ('everywhere', 'In every list, with a badge'),
                          ('search', 'Through search and direct links')], sources,
                         why='This balances a quieter everyday list against how easily you can find old cells.', proposal_option_id='archive_view'),
                question('unarchive_confirmation', 'Finding cells again', 'Should restoring an archived cell take one action or ask for confirmation?',
                         [('immediate', 'Restore it immediately'), ('confirm', 'Ask me to confirm first')], sources,
                         why='Immediate restoration is faster; confirmation helps avoid accidental actions.'),
                question('stale_change', 'Avoiding surprises', 'Someone changes a cell after you open it. What should happen when you try to archive it?',
                         [('refresh', 'Ask me to refresh and try again'), ('retry', 'Use the latest version automatically')], sources,
                         why='Refreshing lets you inspect the change; an automatic retry saves a step.', proposal_option_id='refresh'),
                question('archive_permissions', 'Avoiding surprises', 'If you cannot archive a cell, how should the action appear?',
                         [('hidden', 'Hide the action'), ('disabled', 'Show it disabled with a reason')], sources,
                         why='A visible explanation helps discovery, while hiding unavailable actions keeps the screen simpler.'),
                question('delivery_scope', 'What matters first', 'Would you rather get command-line archiving sooner, or wait for command-line and web support together?',
                         [('together', 'Wait for both together'), ('cli_first', 'Command-line first, web later')], sources,
                         kind='scope', why='This trades an earlier usable release against a complete experience for both kinds of user.'),
                question('bulk_archive', 'What matters first', 'How important is archiving several cells in one action?',
                         [('later', 'Single-cell actions are enough initially'), ('first', 'Include bulk archiving from the start')], sources,
                         why='Bulk actions save time when cleaning up a large list, but add scope to the first release.', proposal_option_id='later'),
            ]
        elif kind == 'expand':
            path = context['hypothetical']
            parent = path[-1]
            if parent['question_id'] == 'archive_behavior' and parent['option_id'] == 'keep_running':
                qs = [question('running_archive_notice', 'What archiving means', 'Should archiving remind you that jobs will keep running?',
                               [('show', 'Show a short reminder'), ('skip', 'Archive without a reminder')], sources,
                               requires=path, why='A reminder makes it clear that hiding a cell does not stop its work.', proposal_option_id='show')]
            elif parent['question_id'] == 'archive_behavior' and parent['option_id'] == 'stop_new':
                qs = [question('blocked_schedule', 'What archiving means', 'A scheduled job becomes due while its cell is archived. What should happen?',
                               [('queue', 'Wait until the cell is restored'), ('skip', 'Skip it and notify me')], sources,
                               requires=path, why='Waiting preserves the work; skipping avoids a burst of delayed jobs after restoration.')]
            elif parent['question_id'] == 'delivery_scope' and parent['option_id'] == 'cli_first':
                qs = [question('cli_without_web', 'What matters first', 'While web support is being built, is using the command line acceptable for restoring cells?',
                               [('yes', 'Yes, a temporary workaround is fine'), ('no', 'No, restoration needs web support')], sources,
                               requires=path, why='Restoring an archived cell needs to be practical for the people using the first release.')]
        else:
            if kind == 'reconcile':
                extra = [
                    question('archive_search', 'Finding cells again', 'When you search for a cell by its exact name, should archived matches appear?',
                             [('include', 'Yes, include archived matches'), ('filter', 'Only if I enable archived results')], sources,
                             why='Including old cells makes them easier to find; filtering keeps them out of everyday searches.', proposal_option_id='include'),
                    question('archive_notice', 'Avoiding surprises', 'After a cell is archived, what feedback would help most?',
                             [('undo', 'A confirmation with an Undo action'), ('message', 'A brief confirmation message')], sources,
                             why='Undo helps recover from mistakes without finding the cell again.'),
                ]
                qs = [q for q in extra if q['id'] not in known]
            if answers:
                marker = '\n## Elicited preferences\n'
                lines = [marker, 'Recorded preferences from a scripted interview. These are not a complete revised specification.\n']
                for a in answers:
                    meaning = {'not_sure': 'Unresolved', 'dont_care': 'Delegated; no preference recorded',
                               'none_fit': 'Framing rejected; needs a new question'}.get(a['option_id'], a['label'])
                    lines.append(f"- {a['question_text']} **{a['label'] if a.get('rejection_reason') else meaning}**\n")
                    if a.get('response_text'):
                        lines.append('  Participant explanation: ' + a['response_text'] + '\n')
                notes = '\n'.join(lines)
                for doc in docs:
                    old = doc['content']
                    updated = old.split(marker)[0].rstrip() + '\n' + notes
                    if updated != old:
                        edits.append({'document': doc['name'], 'before': old, 'after': updated,
                                      'reason': 'Record elicited behavioral preferences for follow-up synthesis.',
                                      'answer_ids': [a['id'] for a in answers]})
            for a in answers:
                if a.get('alignment') == 'challenges_proposal':
                    findings.append({'text': f"Preference differs from the current recommendation: {a['question_text']} — {a['label']}",
                                     'sources': sources, 'status': 'unresolved'})
        summaries = {'bootstrap': 'The first preference questions are ready.',
                     'expand': 'Related follow-ups are prepared.',
                     'reconcile': 'Your choices have been recorded; follow-ups are ready.',
                     'synthesize': 'Your choices are ready to confirm.'}
        return Generation.model_validate({'summary': summaries[kind], 'questions': qs, 'edits': edits,
                                          'findings': findings, 'ready_for_review': kind == 'synthesize' or (kind == 'reconcile' and not qs)}), {
                                              'model': 'scripted-demo', 'input_tokens': 0,
                                              'cached_input_tokens': 0, 'output_tokens': 0,
                                              'http_requests': 0, 'usage_attempts': [], 'usage_missing': {}}


    async def prepared(self, kind, context):
        """Scripted rounds exercise handoffs and continuity without claiming analysis."""
        sources = [d['name'] for d in context['documents']]
        answers = context.get('answers', [])
        output = {'summary': 'Prepared round updated.'}
        if kind == 'prepare':
            generated, _ = await self.generate('bootstrap', context)
            selected = {a.get('issue', a['question_id']) for a in answers if a['active']}
            qs = []
            for q in generated.questions:
                q.issue = q.id
                q.level = 'direction' if q.id in ('archive_behavior', 'delivery_scope') else 'tradeoff'
                q.priority = 5 if q.id in ('archive_behavior', 'delivery_scope') else 4 if q.id == 'archive_visibility' else 3
                q.impact = q.why
                if q.issue not in selected:
                    qs.append(q.model_dump())
            if context.get('planner_replies') and answers:
                original = next((a for a in answers if a['question_id'] == 'archive_behavior'), None)
                if original and not any(a['question_id'].startswith('reconsider_archive_') for a in answers):
                    q = question('reconsider_archive_' + str(context.get('round', 2)), 'What archiving means',
                                 'Would you change the earlier job behavior to accommodate the new constraints?',
                                 [('keep', 'Keep my earlier preference'), ('change', 'Adjust the behavior')], sources,
                                 why='This practice follow-up demonstrates reconsidering a choice after planner input.', priority=5)
                    q.update(issue='archive_behavior', level='direction', reopens_answer_ids=[original['id']],
                             change_reason='The planners supplied follow-on context that may affect this choice.')
                    qs.insert(0, q)
            output.update(questions=qs)
        elif kind == 'audit':
            await asyncio.sleep(float(os.getenv('DEMO_DELAY', '1.2')))
            output['summary'] = 'The practice question package is ready.'
        else:
            await asyncio.sleep(float(os.getenv('DEMO_DELAY', '1.2')))
            rejected = [a for a in answers if a['option_id'] == 'none_fit']
            prior_replies = context.get('planner_replies', [])
            open_questions = [q for q in context.get('planner_questions', []) if q['status'] == 'open' and q['blocking']]
            outcome = 'planner_input' if (rejected and not prior_replies) or open_questions else 'more_questions' if context.get('coverage', {}).get('important_remaining', 0) else 'sufficient'
            if rejected and not prior_replies:
                output['planner_questions'] = [dict(id='clarify_alternatives', text='Which alternatives or assumptions should change in light of the participant’s rejected choices?',
                    why='The participant rejected the available framing; the plan authors can supply context and feasible alternatives.',
                    sources=sources, answer_ids=[a['id'] for a in rejected], blocking=True)]
            lines = ['# Refinement findings', '', 'Scripted practice output; the API mode supplies substantive analysis.', '',
                     '## Generally agreed directions and unresolved responses', '']
            for a in answers:
                lines.append(f"- {a['question_text']} **{a['label']}** (response {a['id']})")
                if a.get('response_text'):
                    lines.append('  Participant explanation: ' + a['response_text'])
            lines += ['', 'Prior agreements remain revisable when follow-on evidence changes their suitability.']
            output.update(addenda=[dict(name='findings.md', content='\n'.join(lines))], assessment=dict(outcome=outcome,
                reason='Scripted assessment uses important-choice coverage and unresolved framing.',
                participant_summary={'planner_input':'Your feedback is saved. The planners need to clarify some alternatives.',
                                     'more_questions':'Your feedback is saved. Another round will focus on important open choices.',
                                     'sufficient':'Your main preferences are clear. No more important questions are needed in this practice round.'}[outcome]))
        return Generation.model_validate(output), {'model':'scripted-demo', 'input_tokens':0, 'cached_input_tokens':0,
                                                   'output_tokens':0, 'http_requests':0, 'usage_attempts':[], 'usage_missing':{}}
