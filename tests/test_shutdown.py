"""Exercise real server processes: an open SSE response must not block Ctrl-C."""
import asyncio
import http.client
import json
import os
import signal
import socket
import subprocess
import sys
import time
from pathlib import Path

import pytest

from app.engine import Engine, active_answers, select_card
from app.models import AnswerInput, NewSession
from app.store import Store


@pytest.mark.skipif(os.name != 'posix', reason='POSIX signal regression test')
@pytest.mark.parametrize('stop_signal', [signal.SIGINT, signal.SIGTERM])
def test_single_signal_stops_open_stream_and_generation(tmp_path, monkeypatch, stop_signal):
    monkeypatch.setenv('DEMO_DELAY', '0')
    monkeypatch.delenv('LLM_DEBUG_DIR', raising=False)
    database = tmp_path / 'shutdown.sqlite3'
    store = Store(database)
    engine = Engine(store)
    state = engine.create(NewSession())
    asyncio.run(engine.run_job(state['id'], 'prepare'))
    asyncio.run(engine.run_job(state['id'], 'audit'))
    state = store.get(state['id'])
    question = select_card(state)
    state = engine.answer(state['id'], AnswerInput(
        question_id=question['id'], question_version=question['version'],
        option_id=question['options'][0]['id'], request_id='saved-before-shutdown'))
    state = engine.action(state['id'], 'submit_round')
    original_answer = active_answers(state)[0]
    store.close()

    with socket.socket() as listener:
        listener.bind(('127.0.0.1', 0))
        port = listener.getsockname()[1]
    env = {**os.environ, 'DATABASE_PATH': str(database), 'DEMO_DELAY': '60',
           'LLM_DEBUG_DIR': '', 'LLM_API_KEY': '', 'LLM_MODEL': '', 'PYTHONUNBUFFERED': '1'}
    connection = stream = response = None
    log_path = tmp_path / 'server.log'
    with log_path.open('w') as logfile:
        proc = subprocess.Popen([sys.executable, '-m', 'app', '--port', str(port)],
                                cwd=Path(__file__).resolve().parents[1], env=env,
                                stdout=logfile, stderr=subprocess.STDOUT)
        try:
            deadline = time.monotonic() + 10
            while time.monotonic() < deadline:
                assert proc.poll() is None, log_path.read_text()
                try:
                    connection = http.client.HTTPConnection('127.0.0.1', port, timeout=1)
                    connection.request('GET', f'/api/sessions/{state["id"]}')
                    current = json.loads(connection.getresponse().read())
                    if current['jobs']:
                        break
                except OSError:
                    pass
                finally:
                    if connection:
                        connection.close()
                time.sleep(.05)
            else:
                pytest.fail('Server did not start a generation job: ' + log_path.read_text())

            stream = http.client.HTTPConnection('127.0.0.1', port, timeout=5)
            stream.request('GET', f'/api/sessions/{state["id"]}/events')
            response = stream.getresponse()
            assert response.status == 200
            assert response.readline().startswith(b'id:')
            # Keep the stream connected and the 60-second model call in flight.
            started = time.monotonic()
            proc.send_signal(stop_signal)
            proc.wait(timeout=5)
            assert time.monotonic() - started < 3
            assert b'event: shutdown' in response.read()
            log = log_path.read_text()
            assert 'Application shutdown complete.' in log
            assert 'timeout graceful shutdown exceeded' not in log
            assert 'Traceback' not in log
        finally:
            if response:
                response.close()
            if stream:
                stream.close()
            if proc.poll() is None:
                proc.kill()
                proc.wait()

    store = Store(database)
    try:
        final = store.get(state['id'])
        assert active_answers(final) == [original_answer]
        assert final['jobs'][-1]['status'] == 'interrupted'
        assert not any(job['status'] == 'running' for job in final['jobs'])
    finally:
        store.close()


@pytest.mark.skipif(os.name != 'posix', reason='POSIX process group signals')
@pytest.mark.parametrize('pipeline',[False,True])
def test_ctrl_c_with_real_http_request_and_logging(tmp_path, pipeline):
    """Actual blocked API socket + SSE, with both tee and built-in file logging."""
    import shlex
    import threading
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    entered, release = threading.Event(), threading.Event()
    class SlowAPI(BaseHTTPRequestHandler):
        def do_POST(self):
            self.rfile.read(int(self.headers['Content-Length']))
            entered.set()
            release.wait(12)
        def log_message(self,*args): pass
    endpoint=ThreadingHTTPServer(('127.0.0.1',0),SlowAPI)
    threading.Thread(target=endpoint.serve_forever,daemon=True).start()
    database=tmp_path/'real-http.db'
    store=Store(database)
    state=Engine(store).create(NewSession(provider='api'))
    store.close()
    with socket.socket() as sock:
        sock.bind(('127.0.0.1',0)); port=sock.getsockname()[1]
    env={**os.environ,'DATABASE_PATH':str(database),'LLM_API_KEY':'fake-test-key','LLM_MODEL':'test-model',
         'LLM_BASE_URL':f'http://127.0.0.1:{endpoint.server_port}/v1','LLM_DEBUG_DIR':'','LLM_TIMEOUT':'60'}
    log=tmp_path/'server.log'
    args=[sys.executable,'-m','app','--port',str(port),'--log-file',str(log)]
    if pipeline:
        args=['bash','-c',shlex.join(args)+' 2>&1 | tee '+shlex.quote(str(tmp_path/'tee.log'))]
    stream=None
    with (tmp_path/'console.log').open('w') as output:
        proc=subprocess.Popen(args,env=env,cwd=Path(__file__).resolve().parents[1],start_new_session=True,
                              stdout=output,stderr=subprocess.STDOUT)
        try:
            assert entered.wait(8), (tmp_path/'console.log').read_text()
            stream=http.client.HTTPConnection('127.0.0.1',port,timeout=8)
            stream.request('GET',f'/api/sessions/{state["id"]}/events')
            response=stream.getresponse()
            assert response.readline().startswith(b'id:')
            started=time.monotonic()
            os.killpg(proc.pid,signal.SIGINT)
            proc.wait(timeout=8)
            assert time.monotonic()-started<7
            # tee itself receives Ctrl-C; direct file logging remains reliable.
            deadline=time.monotonic()+3
            while time.monotonic()<deadline and 'Application shutdown complete' not in log.read_text():
                time.sleep(.05)
            assert 'shutdown_requested' in log.read_text()
            assert 'Application shutdown complete' in log.read_text()
        finally:
            release.set()
            if stream: stream.close()
            if proc.poll() is None:
                os.killpg(proc.pid,signal.SIGKILL);proc.wait()
            endpoint.shutdown();endpoint.server_close()
    store=Store(database)
    try:
        saved=store.get(state['id'])
        assert saved['jobs'][-1]['status']=='interrupted'
        assert saved['jobs'][-1]['usage_attempts'][-1]['status']=='interrupted'
    finally: store.close()


def test_shutdown_deadline_survives_cancellation_resistant_cleanup(tmp_path):
    # A transport or executor can ignore cancellation. Verify the wall-clock
    # deadline itself, not just ordinary graceful cancellation.
    script='''
import asyncio, signal
from app.__main__ import LocalServer
server=LocalServer.__new__(LocalServer)
server.should_exit=False
server.force_exit=False
server._captured_signals=[]
server.handle_exit(signal.SIGINT,None)
async def stuck():
    while True:
        try: await asyncio.sleep(60)
        except asyncio.CancelledError: pass
asyncio.run(stuck())
'''
    started=time.monotonic()
    result=subprocess.run([sys.executable,'-c',script],capture_output=True,text=True,timeout=9)
    assert result.returncode==130
    assert time.monotonic()-started<8
    assert 'Shutdown deadline reached' in result.stderr
