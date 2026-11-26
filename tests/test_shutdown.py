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
    asyncio.run(engine.run_job(state['id'], 'bootstrap'))
    state = store.get(state['id'])
    question = select_card(state)
    state = engine.answer(state['id'], AnswerInput(
        question_id=question['id'], question_version=question['version'],
        option_id=question['options'][0]['id'], request_id='saved-before-shutdown'))
    state['force'] = True
    store.save(state)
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
