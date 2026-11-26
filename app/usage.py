"""Provider-reported token accounting, including repairs and unsuccessful jobs."""
from contextvars import ContextVar

from .store import now

current_usage_reporter = ContextVar('generation_usage_reporter', default=None)
TOKEN_FIELDS = ('input_tokens', 'cached_input_tokens', 'output_tokens')


def token_count(value):
    return value if type(value) is int and value >= 0 else None


class UsageRecorder:
    def __init__(self, model):
        self.model = model
        self.attempts = []

    def snapshot(self):
        result = {'model': self.model, 'http_requests': len(self.attempts),
                  'repair_attempts': max(0, len(self.attempts) - 1),
                  'usage_attempts': [dict(a) for a in self.attempts], 'usage_missing': {}}
        for field in TOKEN_FIELDS:
            known = [a[field] for a in self.attempts if a[field] is not None]
            result[field] = sum(known) if known else None
            result['usage_missing'][field] = len(self.attempts) - len(known)
        return result

    def publish(self):
        reporter = current_usage_reporter.get()
        if reporter:
            reporter(self.snapshot())

    def start(self):
        self.attempts.append({'attempt': len(self.attempts) + 1, 'started_at': now(),
                              'status': 'requesting', **{field: None for field in TOKEN_FIELDS}})
        self.publish()

    def received(self, body, status_code):
        usage = body.get('usage') if isinstance(body, dict) else None
        usage = usage if isinstance(usage, dict) else {}
        details = usage.get('prompt_tokens_details')
        details = details if isinstance(details, dict) else {}
        input_tokens = token_count(usage.get('prompt_tokens'))
        cached = token_count(details.get('cached_tokens'))
        if cached is not None and input_tokens is not None and cached > input_tokens:
            cached = None
        self.attempts[-1].update(input_tokens=input_tokens, cached_input_tokens=cached,
                                 output_tokens=token_count(usage.get('completion_tokens')),
                                 http_status=status_code)
        self.mark('received' if status_code == 200 else 'http_error')

    def mark(self, status):
        self.attempts[-1]['status'] = status
        self.publish()
