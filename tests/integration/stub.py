"""HTTPS Chat Completions fixture. Logs only phase and hypothetical path."""

import argparse
import json
import os
import ssl
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path


FIXTURE = Path(__file__).resolve().parents[1] / "fixtures/interview/v1"
TRANSCRIPT = json.loads((FIXTURE / "transcript.json").read_text())


def task_key(messages):
    task = json.loads(next(item["content"] for item in reversed(messages)
                           if item["role"] == "user" and isinstance(item["content"], str)
                           and item["content"].startswith('{"phase":')))
    return task["phase"] + ":" + ",".join(f'{entry["question_id"]}={entry["option_id"]}' for entry in task["path"])


def response(payload, counts=(90, 20, 10)):
    return {"choices": [{"message": {"content": payload if isinstance(payload, str) else json.dumps(payload)}}],
            "usage": {"prompt_tokens": counts[0], "prompt_tokens_details": {"cached_tokens": counts[1]},
                      "completion_tokens": counts[2]}}


class Handler(BaseHTTPRequestHandler):
    def do_POST(self):
        if self.path != "/v1/chat/completions":
            self.send_error(404)
            return
        if self.headers.get("Authorization") != "Bearer " + os.environ.get("ASK_STUB_API_KEY", "synthetic-key"):
            self.send_error(401)
            return
        raw = self.rfile.read(int(self.headers['Content-Length']))
        key = task_key(json.loads(raw)["messages"])
        print(key, flush=True)
        if self.server.failure and key == self.server.failure:
            body = {"error": "UPSTREAM_ERROR_SENTINEL", "usage": response({})["usage"]}
            status = 503
        else:
            body = response(TRANSCRIPT.get(key, {"questions": []}))
            status = 200
        data = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, format, *args):
        pass


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cert", required=True)
    parser.add_argument("--key", required=True)
    parser.add_argument("--listen", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8443)
    parser.add_argument("--failure", help="optional failing phase:path key")
    args = parser.parse_args()
    server = ThreadingHTTPServer((args.listen, args.port), Handler)
    server.failure = args.failure
    tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    tls.load_cert_chain(args.cert, args.key)
    server.socket = tls.wrap_socket(server.socket, server_side=True)
    server.serve_forever()
