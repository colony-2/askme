"""c2j stdin/stdout adapter and bounded Chat Completions transport."""

import copy
import http.client
import os
import re
import signal
import sys
from pathlib import Path
from urllib.parse import urlsplit

from packet import Invalid, Preparation, ProviderFailure, Usage, decode, encode, fields, settings, text


OPENAI = "https://api.openai.com/v1"
INPUT_BYTES = 3 * 1024 * 1024
RESPONSE_BYTES = 4 * 1024 * 1024
TRANSPORT_SECONDS = 120


def documents(inputs):
    if "documents" in inputs:
        if "documents_file" in inputs:
            raise Invalid("Provide exactly one document input")
        value = inputs["documents"]
    else:
        descriptor = inputs.get("documents_file")
        if not fields(descriptor, "ref path"):
            raise Invalid("Expected a c2j staged stored-artifact descriptor")
        ref, path = descriptor["ref"], descriptor["path"]
        if (not isinstance(ref, dict) or ref.get("kind") != "stored" or "external" in ref
                or not isinstance(ref.get("stored"), dict) or not isinstance(ref["stored"].get("key"), dict)
                or not {"jobId", "taskOrdinal", "name", "sizeBytes"} <= ref["stored"]["key"].keys()
                or not isinstance(path, str) or not os.path.isabs(path)):
            raise Invalid("Expected a c2j staged stored-artifact descriptor")
        try:
            with Path(path).open("rb") as staged:
                raw = staged.read(INPUT_BYTES + 1)
            if len(raw) > INPUT_BYTES:
                raise Invalid("Staged document JSON is too large")
            value = decode(raw.decode("utf-8"))
        except (OSError, UnicodeError):
            raise Invalid("Could not read staged UTF-8 documents") from None
    if not isinstance(value, list) or not 1 <= len(value) <= 12:
        raise Invalid("Expected 1–12 Markdown documents")
    names = set()
    length = 0
    for doc in value:
        if not fields(doc, "name content") or not text(doc["name"], 100) or not text(doc["content"], 120_000):
            raise Invalid("Invalid document fields")
        name = doc["name"]
        if not re.fullmatch(r"[\w .-]+\.md", name) or name.startswith(".") or ".." in name or name in names:
            raise Invalid("Use unique simple Markdown names")
        names.add(name)
        length += len(doc["content"])
    if length > 200_000:
        raise Invalid("Document text exceeds the combined limit")
    return value


def configuration(inputs):
    model, key = inputs.get("model"), inputs.get("api_key")
    base = inputs.get("api_base_url")
    base = OPENAI if base is None else base
    if not isinstance(base, str) or not re.fullmatch(r"https://[a-zA-Z0-9.\-:\[\]]+(?:/[a-zA-Z0-9._~/\-]*)?", base):
        raise Invalid("An HTTPS API base without credentials, query or fragment is required")
    try:
        endpoint = urlsplit(base.rstrip("/"))
        if not endpoint.hostname or endpoint.port == 0:
            raise ValueError
    except ValueError:
        raise Invalid("Invalid HTTPS API base") from None
    provider = inputs.get("provider")
    if provider is None:
        provider = "openai" if base.rstrip("/") == OPENAI else "openai_compatible"
    if (not isinstance(model, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:/-]{0,127}", model)
            or "://" in model
            or not isinstance(provider, str) or not re.fullmatch(r"[a-z][a-z0-9_-]{0,47}", provider)
            or not isinstance(key, str) or not re.fullmatch(r"[!-~]{1,4096}", key)):
        raise Invalid("A valid model, provider alias and secret API key are required")
    mode = inputs.get("cache_mode")
    mode = "auto" if mode is None else mode
    if mode not in ("auto", "implicit", "explicit"):
        raise Invalid("Invalid cache mode")
    version = re.match(r"gpt-(\d+)(?:\.(\d+))?", model)
    explicit = mode == "explicit" or bool(mode == "auto" and base.rstrip("/") == OPENAI and version and
                                          (int(version[1]), int(version[2] or 0)) >= (5, 6))
    if key in model or key in provider:
        raise Invalid("Model and provider labels must not contain credentials")
    return model, provider, key, endpoint, explicit


def request_payload(model, history, explicit):
    messages = copy.deepcopy(history)
    payload = {"model": model, "messages": messages, "response_format": {"type": "json_object"}}
    if explicit:
        payload["prompt_cache_options"] = {"mode": "explicit", "ttl": "30m"}
        ancestors = [index for index, entry in enumerate(messages[:-1]) if entry["role"] == "assistant"]
        for index in [1, *ancestors[-3:]]:
            entry = messages[index]
            entry["content"] = [{"type": "text", "text": entry["content"],
                                 "prompt_cache_breakpoint": {"mode": "explicit"}}]
    return payload


def send(endpoint, model, key, explicit, history):
    def deadline(_signal, _frame):
        raise TimeoutError

    content = encode(request_payload(model, history, explicit))
    connection = http.client.HTTPSConnection(endpoint.hostname, endpoint.port, timeout=TRANSPORT_SECONDS)
    previous = signal.signal(signal.SIGALRM, deadline)
    signal.setitimer(signal.ITIMER_REAL, TRANSPORT_SECONDS)
    try:
        connection.request("POST", endpoint.path + "/chat/completions", body=content,
                           headers={"Content-Type": "application/json", "Authorization": "Bearer " + key})
        with connection.getresponse() as response:
            status = response.status
            raw = response.read(RESPONSE_BYTES + 1)
        if len(raw) > RESPONSE_BYTES:
            raise ProviderFailure("Provider response exceeded the transport bound")
        try:
            body = decode(raw)
        except Invalid:
            body = None
        return status, body
    except (OSError, http.client.HTTPException):
        raise ProviderFailure("Provider transport failed or timed out") from None
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, previous)
        connection.close()


def result(packet, usage, model=None, provider=None):
    return {"output": {"packet": packet} if packet is not None else None,
            "metrics": {"version": 1, "mutations": [
                {"name": "llm_tokens_total", "kind": "counter", "number_type": "int64", "unit": "{token}",
                 "labels": {"provider": provider, "model": model, "token_type": kind}, "op": "add", "value": count}
                for kind, count in usage.total.items() if count is not None]}}


def run(raw, *, transport=send, **preparation_options):
    usage = Usage()
    model = provider = None
    try:
        inputs = decode(raw)
        if not isinstance(inputs, dict) or inputs.keys() - {
                "documents", "documents_file", "title", "exploration", "model", "provider", "api_base_url",
                "api_key", "cache_mode"}:
            raise Invalid("Invalid inputs")
        options = settings(inputs.get("exploration", {}))
        docs = documents(inputs)
        title = inputs.get("title", "Interview")
        if not text(title, 120):
            raise Invalid("Invalid interview title")
        model, provider, key, endpoint, explicit = configuration(inputs)

        def request(history):
            return transport(endpoint, model, key, explicit, history)

        def wrapper(packet):
            return result(packet, usage, model, provider)

        packet = Preparation(docs, title, options, request, usage, wrapper, **preparation_options).run()
        return wrapper(packet), None
    except (Invalid, ProviderFailure) as exc:
        return result(None, usage, model, provider), str(exc)
    except Exception:
        return result(None, usage, model, provider), "Unexpected question-set failure"


def main():
    raw = sys.stdin.buffer.read(INPUT_BYTES + 1)
    if len(raw) > INPUT_BYTES:
        wrapped, error = result(None, Usage()), "Input exceeds the JSON size bound"
    else:
        wrapped, error = run(raw)
    sys.stdout.buffer.write(encode(wrapped) + b"\n")
    if error:
        print("question-set: " + error, file=sys.stderr)
    return int(error is not None)


if __name__ == "__main__":
    raise SystemExit(main())
