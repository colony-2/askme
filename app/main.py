import asyncio
import difflib
import hashlib
import io
import json
import logging
import os
import zipfile
from urllib.parse import quote
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles

from .engine import Engine
from .models import AcceptInput, AnswerInput, NewSession, UndoInput, PlannerReply, FeedbackSubmission, RewindInput, AnswerNavigationInput
from .store import Store
from .attachments import save_file, get_file, validate_filename, MAX_FILE_BYTES

STATIC = Path(__file__).with_name('static')
logging.basicConfig(level=logging.INFO, format='%(asctime)s %(message)s')


async def stop_services(app):
    """Notify long-lived streams before the HTTP server starts draining them."""
    if hasattr(app.state, 'shutdown_requested'):
        app.state.shutdown_requested.set()
    if hasattr(app.state, 'engine'):
        await app.state.engine.stop()


def create_app(db_path=None, providers=None):
    @asynccontextmanager
    async def lifespan(app):
        app.state.shutdown_requested = asyncio.Event()
        app.state.store = Store(db_path or os.getenv('DATABASE_PATH', 'data/synthesis.sqlite3'))
        app.state.engine = Engine(app.state.store, providers)
        try:
            await app.state.engine.start()
            yield
        finally:
            try:
                await stop_services(app)
            finally:
                app.state.store.close()

    app = FastAPI(title='Active specification synthesis', lifespan=lifespan)

    @app.exception_handler(KeyError)
    async def missing(request, exc):
        from fastapi.responses import JSONResponse
        return JSONResponse({'detail': 'Session not found'}, status_code=404)

    @app.exception_handler(ValueError)
    async def conflict(request, exc):
        from fastapi.responses import JSONResponse
        return JSONResponse({'detail': str(exc)}, status_code=409)

    @app.middleware('http')
    async def local_guard(request, call_next):
        from fastapi.responses import JSONResponse
        if app.state.shutdown_requested.is_set():
            return JSONResponse({'detail': 'Server is shutting down. Saved progress is intact.'}, status_code=503)
        if request.method == 'POST':
            origin = request.headers.get('origin')
            if origin and origin.rstrip('/') != str(request.base_url).rstrip('/'):
                return JSONResponse({'detail': 'Cross-origin writes are not supported'}, status_code=403)
            limit = MAX_FILE_BYTES if request.url.path == '/api/files' else 1_000_000
            if int(request.headers.get('content-length', '0')) > limit:
                return JSONResponse({'detail': 'Proposal upload is too large'}, status_code=413)
        response = await call_next(request)
        response.headers['X-Content-Type-Options'] = 'nosniff'
        response.headers['Referrer-Policy'] = 'no-referrer'
        if request.url.path.startswith('/api/'):
            response.headers['Cache-Control'] = 'no-store'
        elif request.url.path == '/' or request.url.path.startswith('/static/'):
            response.headers['Cache-Control'] = 'no-cache'
        return response

    @app.get('/api/config')
    async def config():
        return {'api_configured': bool(os.getenv('LLM_API_KEY') and os.getenv('LLM_MODEL')),
                'model': os.getenv('LLM_MODEL', ''), 'default_provider': 'api' if os.getenv('LLM_API_KEY') and os.getenv('LLM_MODEL') else 'demo'}

    @app.post('/api/files')
    async def upload_file(request: Request, name: str):
        validate_filename(name)
        data = bytearray()
        async for chunk in request.stream():
            if len(data) + len(chunk) > MAX_FILE_BYTES:
                raise HTTPException(413, 'Files must be smaller than 49 MB.')
            data.extend(chunk)
        result = save_file(app.state.store, name, bytes(data))
        logging.getLogger('synthesis').info(json.dumps({'event': 'file_received',
            'name': name, 'size': result['size'], 'attachment_id': result['attachment_id']}))
        return result

    @app.get('/api/files/{attachment_id}')
    async def download_file(attachment_id: str):
        original = get_file(app.state.store, attachment_id)
        return Response(original['data'], media_type='application/octet-stream',
                        headers={'Content-Disposition': "attachment; filename*=UTF-8''" + quote(original['name'], safe='')})

    @app.get('/api/sessions')
    async def sessions():
        return [{'id': s['id'], 'title': s['title'], 'provider': s['provider'], 'updated_at': s['updated_at'],
                 'phase': s.get('phase', 'ready'), 'round': s.get('round_number', 1), 'error': s.get('error'), 'calls': s['calls'],
                 'answered': len([a for a in s['answers'] if a['active']])}
                for s in sorted(app.state.store.all(), key=lambda s: s['updated_at'], reverse=True)]

    @app.post('/api/sessions')
    async def create(body: NewSession):
        if body.provider == 'api' and not (os.getenv('LLM_API_KEY') and os.getenv('LLM_MODEL')):
            raise HTTPException(400, 'Set LLM_API_KEY and LLM_MODEL on the server before starting an API session.')
        state = app.state.engine.create(body)
        return app.state.engine.public(state)

    @app.get('/api/sessions/{sid}')
    async def session(sid: str):
        return app.state.engine.public(app.state.store.get(sid))

    @app.post('/api/sessions/{sid}/answers')
    async def answer(sid: str, body: AnswerInput):
        return app.state.engine.public(app.state.engine.answer(sid, body))

    @app.post('/api/sessions/{sid}/navigation')
    async def navigate_answers(sid: str, body: AnswerNavigationInput):
        return app.state.engine.public(app.state.engine.navigate_answers(sid, body))

    @app.post('/api/sessions/{sid}/rewind')
    async def rewind(sid: str, body: RewindInput):
        return app.state.engine.public(app.state.engine.rewind(sid, body))

    @app.post('/api/sessions/{sid}/undo')
    async def undo(sid: str, body: UndoInput):
        return app.state.engine.public(app.state.engine.undo(sid, body.request_id))

    @app.post('/api/sessions/{sid}/accept')
    async def accept(sid: str, body: AcceptInput):
        return app.state.engine.public(app.state.engine.accept(sid, body))

    @app.post('/api/sessions/{sid}/feedback')
    async def feedback(sid: str, body: FeedbackSubmission):
        engine = app.state.engine
        return engine.public(engine.submit_round(app.state.store.get(sid), body))

    @app.post('/api/sessions/{sid}/planner-replies')
    async def planner_reply(sid: str, body: PlannerReply):
        return app.state.engine.public(app.state.engine.planner_reply(sid, body))

    @app.get('/api/sessions/{sid}/artifacts/{artifact_id}')
    async def artifact(sid: str, artifact_id: str):
        state = app.state.store.get(sid)
        item = next((a for a in state.get('artifacts', []) if a['id'] == artifact_id), None)
        if not item:
            raise HTTPException(404, 'Artifact not found')
        return Response(item['content'], media_type='application/json' if item['name'].endswith('.json') else 'text/markdown',
                        headers={'Content-Disposition': "attachment; filename*=UTF-8''" + quote(item['name'])})

    @app.post('/api/sessions/{sid}/actions/{action}')
    async def action(sid: str, action: str):
        return app.state.engine.public(app.state.engine.action(sid, action))

    @app.get('/api/sessions/{sid}/activity')
    async def activity(sid: str, after: int = 0):
        app.state.store.get(sid)
        return app.state.store.events(sid, after)

    @app.get('/api/sessions/{sid}/events')
    async def events(sid: str, request: Request, after: int = 0):
        app.state.store.get(sid)
        try:
            cursor = int(request.headers.get('last-event-id', after))
        except ValueError:
            raise HTTPException(400, 'Invalid event cursor')

        async def stream():
            nonlocal cursor
            ticks = 0
            stopping = app.state.shutdown_requested
            while not await request.is_disconnected():
                if stopping.is_set():
                    yield 'event: shutdown\ndata: {"message":"Server is stopping. Saved progress is intact."}\n\n'
                    return
                batch = app.state.store.events(sid, cursor)
                for event in batch:
                    cursor = event['id']
                    yield f'id: {cursor}\ndata: {json.dumps(event)}\n\n'
                ticks += 1
                if ticks % 20 == 0:
                    yield ': heartbeat\n\n'
                try:
                    await asyncio.wait_for(stopping.wait(), timeout=.5)
                except asyncio.TimeoutError:
                    pass
        return StreamingResponse(stream(), media_type='text/event-stream', headers={'X-Accel-Buffering': 'no'})

    @app.get('/api/sessions/{sid}/export')
    async def export(sid: str):
        state = app.state.store.get(sid)
        buffer = io.BytesIO()
        aliases = {'design.md': 'review_design.md', 'acceptance.md': 'review_acceptance.md', 'one-pager.md': 'review_one-pager.md'}
        names = {d['name'] for d in state['drafts']}
        with zipfile.ZipFile(buffer, 'w', zipfile.ZIP_DEFLATED) as archive:
            artifacts = state.get('artifacts', [])
            for item in artifacts:
                archive.writestr('artifacts/' + item['id'] + '/' + item['name'], item['content'])
            archive.writestr('manifest.json', json.dumps({
                'sources': [{k:v for k,v in doc.items() if k != 'content'} for doc in state['documents']],
                'session_id': sid, 'phase': state.get('phase'), 'bundle_version': state.get('bundle_version'),
                'artifacts': [{k:v for k,v in a.items() if k != 'content'} for a in artifacts],
                'planner_questions': state.get('planner_questions', []), 'planner_replies': state.get('planner_replies', []),
                'preparations': [{k:v for k,v in p.items() if k not in ('context','nodes')} for p in
                                 state.get('preparations', []) + ([state['preparation']] if state.get('preparation') else [])]
            }, indent=2))
            for original, draft in zip(state['documents'], state['drafts']):
                if original.get('attachment_id'):
                    raw = get_file(app.state.store, original['attachment_id'])['data']
                    if original['name'] not in {'manifest.json', 'decisions.json', 'generation-usage.json', 'review.json', 'activity.jsonl', 'EXPORT_README.txt'}:
                        archive.writestr(original['name'], raw)
                    archive.writestr('originals/' + original['name'], raw)
                    continue
                # Keep snapshot bytes exact. Export aliases as copies to preserve original links.
                archive.writestr(draft['name'], draft['content'])
                archive.writestr('originals/' + original['name'], original['content'])
                diff = ''.join(difflib.unified_diff(original['content'].splitlines(True), draft['content'].splitlines(True), fromfile='original/' + original['name'], tofile=draft['name']))
                archive.writestr('diffs/' + draft['name'] + '.diff', diff)
            for alias, target in aliases.items():
                if alias not in names and target in names:
                    archive.writestr(alias, next(d['content'] for d in state['drafts'] if d['name'] == target))
            archive.writestr('decisions.json', json.dumps({'answers': state['answers'], 'findings': state['findings'], 'edits': state['edits']}, indent=2))
            archive.writestr('generation-usage.json', json.dumps(app.state.engine.public(state)['usage_history'], indent=2))
            archive.writestr('review.json', json.dumps({'current': state['review'], 'history': state['reviews'],
                                                       'previous_rounds': state.get('previous_rounds', []),
                                                       'acceptances': state['acceptances'], 'missing_references': state['missing_links'], 'provider': state['provider']}, indent=2))
            all_events, cursor = [], 0
            while batch := app.state.store.events(sid, cursor):
                all_events.extend(batch)
                cursor = batch[-1]['id']
            archive.writestr('activity.jsonl', '\n'.join(json.dumps(e) for e in all_events))
            archive.writestr('EXPORT_README.txt', 'Composable refinement bundle: original sources plus versioned feedback, question packages, addenda, assessments, and planner exchanges.\nSee manifest.json for input lineage and workflow status. Preferences do not approve unseen documents or authorize execution.\nUnavailable references remain unavailable.\n')
        return Response(buffer.getvalue(), media_type='application/zip', headers={'Content-Disposition': f'attachment; filename="proposal-{sid[:8]}.zip"'})

    @app.get('/')
    async def index():
        html = (STATIC / 'index.html').read_text()
        for filename in ('style.css', 'practice-board.css', 'app.js'):
            if f'/static/{filename}' not in html:
                continue
            version = hashlib.sha256((STATIC / filename).read_bytes()).hexdigest()[:16]
            html = html.replace(f'/static/{filename}', f'/static/{filename}?v={version}')
        return HTMLResponse(html)

    app.mount('/static', StaticFiles(directory=STATIC), name='static')
    return app


app = create_app()
