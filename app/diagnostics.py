"""Opt-in, per-job local traces. Never record authorization headers or API keys."""
import contextvars
import json
import logging
import os
import traceback
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

from .store import now

current_trace = contextvars.ContextVar('generation_trace', default=None)
current_file_reporter = contextvars.ContextVar('file_reporter', default=None)
log = logging.getLogger('synthesis')


class Trace:
    def __init__(self, session_id, job_id):
        root = os.getenv('LLM_DEBUG_DIR')
        self.path = Path(root).expanduser().resolve() / session_id / job_id if root else None

    def redact(self, value):
        if isinstance(value, dict):
            return {key: '[REDACTED]' if key.lower().replace('-', '_') in
                    {'authorization', 'api_key', 'llm_api_key', 'openai_api_key', 'cookie', 'set_cookie'}
                    else self.redact(item) for key, item in value.items()}
        if isinstance(value, list):
            return [self.redact(item) for item in value]
        if isinstance(value, str):
            for name in ('LLM_API_KEY', 'OPENAI_API_KEY'):
                secret = os.getenv(name)
                if secret:
                    value = value.replace(secret, '[REDACTED]')
        return value

    def write(self, filename, payload):
        if self.path is None:
            return
        try:
            self.path.mkdir(parents=True, exist_ok=True, mode=0o700)
            document = {'time': now(), **payload}
            # A new job/attempt has its own file; restrictive mode also applies
            # when the caller's shell uses a permissive umask.
            fd = os.open(self.path / filename, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, 'w', encoding='utf-8') as stream:
                json.dump(self.redact(document), stream, ensure_ascii=False, indent=2)
                stream.write('\n')
        except OSError as exc:
            # Diagnostics must not turn a successful generation into a failure.
            log.error(json.dumps({'event': 'debug_log_failed', 'job_id': self.path.name,
                                  'error_type': type(exc).__name__, 'errno': exc.errno}))

    def failure(self, filename, exc, **extra):
        self.write(filename, {'error_type': type(exc).__name__, 'message': str(exc),
                              'details': getattr(exc, 'details', None),
                              'traceback': ''.join(traceback.format_exception(exc)), **extra})


def write_trace(filename, **payload):
    trace = current_trace.get()
    if trace is not None:
        trace.write(filename, payload)


def safe_endpoint(url):
    parts = urlsplit(url)
    # Drop URL credentials, query strings, and fragments as well as all headers.
    return urlunsplit((parts.scheme, parts.netloc.rsplit('@', 1)[-1], parts.path, '', ''))
