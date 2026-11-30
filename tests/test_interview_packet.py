import copy
import importlib.util
import json
import sys
from collections import Counter
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[1]
OP = ROOT / "ops/question-set"
sys.path.insert(0, str(OP))
try:
    from main import encode, request_payload, run
    from packet import INT64_MAX, MAX_WRAPPER, Invalid, ProviderFailure, apply_batch
finally:
    sys.path.pop(0)

stub_spec = importlib.util.spec_from_file_location("interview_stub", ROOT / "tests/integration/stub.py")
stub = importlib.util.module_from_spec(stub_spec)
stub_spec.loader.exec_module(stub)
DOCS = json.loads((stub.FIXTURE / "documents.json").read_text())
EXPECTED = json.loads((stub.FIXTURE / "expected.json").read_text())
FIXTURE_INPUTS = {"documents": DOCS, "model": "fixture-model", "api_key": "synthetic-key"}


def question(qid, count=2, *, priority=3, requires=()):
    return {"id": qid, "topic": "Example", "text": "How should this work?", "why": "Choose the behavior.",
            "options": [{"id": key, "label": key.upper()} for key in "abc"[:count]],
            "priority": priority, "sources": ["alerts.md"],
            "requires": [{"question_id": dep, "option_id": opt} for dep, opt in requires]}


def ok(questions=(), counts=(90, 20, 10), **payload):
    return 200, stub.response({"questions": list(questions), **payload}, counts)


def invocation(respond, options=None, *, inputs=None, **run_options):
    log = []

    def transport(endpoint, model, key, explicit, history):
        task = stub.task_key(history)
        log.append((task, history))
        return respond(task, len(log))

    body, error = run(encode({**FIXTURE_INPUTS, **(inputs or {}), "exploration": options or {}}),
                      transport=transport, **run_options)
    return body, error, log


def packet(body, error):
    assert error is None, error
    return body["output"]["packet"]


def metrics(body):
    for entry in body["metrics"]["mutations"]:
        assert entry["name"] == "llm_tokens_total"
        assert entry["kind"] == "counter" and entry["number_type"] == "int64" and entry["op"] == "add"
        assert entry["unit"] == "{token}"
        assert {k: v for k, v in entry["labels"].items() if k != "token_type"} == {
            "provider": "openai", "model": "fixture-model"}
    return {entry["labels"]["token_type"]: entry["value"] for entry in body["metrics"]["mutations"]}


def fixture(task, _attempt):
    return 200, stub.response(stub.TRANSCRIPT.get(task, {"questions": []}))


def test_fixture_audit_closure_retirement_scope_and_ancestry():
    body, error, log = invocation(fixture)
    out = packet(body, error)
    questions = out["questions"]
    assert {q["id"]: q["requires"] for q in questions} == EXPECTED
    assert [q["id"] for q in questions] == list(EXPECTED)
    assert out["exploration"]["audit_status"] == "provider_audited"
    branches = out["exploration"]["branches"]
    assert {item["disposition"] for item in branches if item["question_id"] == "history"} == {"audit_added"}
    assert len({task for task, _ in log}) == len(log)
    paths = dict(log)
    assert list(paths)[:6] == ["prepare:", "expand:frequency=immediate", "expand:frequency=daily",
                               "expand:frequency=weekly", "expand:redundant=yes", "expand:redundant=no"]
    first = paths["expand:frequency=immediate"]
    sibling = paths["expand:frequency=daily"]
    child = paths["expand:channel=push,frequency=immediate"]
    assert first[:-1] == sibling[:-1]
    assert child[:len(first)] == first
    assert sibling[-1] not in child
    assert paths["audit:"][:-1] == paths["prepare:"][:-1]
    assert "SYNTHETIC_DOCUMENT_SENTINEL" not in json.dumps(body)


@pytest.mark.parametrize("depth,ceiling,expected,shortened,audit", [
    (3, 48, 48, 13, "local_validated"), (1, 48, 38, 0, "provider_audited"),
    (3, 62, 62, 0, "provider_audited"),
])
def test_request_ceiling_example(depth, ceiling, expected, shortened, audit):
    def respond(task, _attempt):
        if task == "prepare:":
            return ok(question(f"root{index:02}", 3) for index in range(12))
        if task == "audit:":
            return ok(retire=[])
        if task.startswith("expand:root") and task.endswith("=a"):
            return ok([question("follow" + task[11:13])])
        return ok()

    body, error, log = invocation(respond, {"depth": depth, "max_requests": ceiling})
    out = packet(body, error)
    assert len(log) == expected and len(out["questions"]) == 24
    explore = out["exploration"]
    assert explore["audit_status"] == audit
    assert explore["requests_started"] == expected
    assert explore["budget_reasons"] == ([{"kind": "request_limit"}] if shortened else [])
    assert explore["stop_reason"] == ("budget_limit" if shortened else "frontier_closed")
    assert Counter(b["disposition"] for b in explore["branches"])["budget_boundary"] == shortened
    assert Counter(b["disposition"] for b in explore["branches"])["depth_boundary"] == (24 if depth == 1 else 0)
    assert metrics(body) == {"input": expected * 90, "cached_input": expected * 20, "output": expected * 10}


@pytest.mark.parametrize("kind,limit", [("input", 115), ("input", 100), ("cached_input", 40), ("output", 15)])
def test_gate_admits_whole_last_response(kind, limit):
    body, error, log = invocation(
        lambda _task, attempt: ok([question("root" if attempt == 1 else "child")],
                                 (90 if attempt == 1 else 25, 20, 10)), {"token_targets": {kind: limit}})
    out = packet(body, error)
    assert len(log) == 2
    assert [q["id"] for q in out["questions"]] == ["root", "child"]
    assert out["exploration"]["reported_tokens"] == {"input": 115, "cached_input": 40, "output": 20}
    assert out["exploration"]["budget_reasons"] == [{"kind": "token_target", "token_type": kind}]


@pytest.mark.parametrize("cached", [0, 20])
def test_cached_input_target_and_metric_work_without_total_input(cached):
    def respond(task, _attempt):
        if task == "prepare:":
            status, body = ok([question("root")], (None, cached, 10))
        else:
            assert task == "audit:"
            status, body = ok([], (None, 0, 10), retire=[])
        del body["usage"]["prompt_tokens"]
        return status, body

    body, error, log = invocation(respond, {"depth": 0, "token_targets": {"cached_input": 40}})
    explore = packet(body, error)["exploration"]
    assert [task for task, _ in log] == ["prepare:", "audit:"]
    assert explore["audit_status"] == "provider_audited"
    assert explore["budget_reasons"] == []
    assert explore["reported_tokens"] == {"input": None, "cached_input": cached, "output": 20}
    assert explore["missing_usage_attempts"] == {"input": 2, "cached_input": 0, "output": 0}
    assert metrics(body) == {"cached_input": cached, "output": 20}


@pytest.mark.parametrize("bad_cached", [None, -1, True, 91])
def test_target_unknown_blocks_and_keeps_observed_zero(bad_cached):
    body, error, log = invocation(lambda _task, _attempt: ok([question("root")], (90, bad_cached, 0)),
                                  {"token_targets": {"input": 80, "cached_input": 20}})
    explore = packet(body, error)["exploration"]
    assert len(log) == 1
    assert explore["budget_reasons"] == [{"kind": "token_target", "token_type": "input"},
                                         {"kind": "usage_unavailable", "token_type": "cached_input"}]
    assert explore["missing_usage_attempts"] == {"input": 0, "cached_input": 1, "output": 0}
    assert metrics(body) == {"input": 90, "output": 0}


def test_inconsistent_cached_input_is_rejected_even_if_total_overflows():
    def respond(task, _attempt):
        if task == "prepare:":
            return ok([question("root")], (INT64_MAX, 0, 10))
        assert task == "expand:root=a"
        return ok([], (1, 2, 10))

    body, error, log = invocation(respond, {"token_targets": {"cached_input": 40}})
    explore = packet(body, error)["exploration"]
    assert len(log) == 2
    assert explore["budget_reasons"] == [{"kind": "usage_unavailable", "token_type": "cached_input"}]
    assert metrics(body) == {"input": INT64_MAX, "cached_input": 0, "output": 20}


def test_audit_crosses_time_and_token_targets_but_is_committed():
    now = [0]

    def respond(task, _attempt):
        if task == "prepare:":
            now[0] = 599
            return ok([question("root")], (90, 0, None))
        assert task == "audit:"
        now[0] = 650
        return ok([question("added")], (25, 0, None), retire=[])

    body, error, log = invocation(respond, {"depth": 0, "token_targets": {"input": 100}}, clock=lambda: now[0])
    out = packet(body, error)
    assert len(log) == 2 and len(out["questions"]) == 2
    assert out["exploration"]["stop_reason"] == "frontier_closed"
    assert out["exploration"]["audit_status"] == "provider_audited"
    assert out["exploration"]["reported_tokens"] == {"input": 115, "cached_input": 0, "output": None}


def test_expansion_crosses_start_cutoff_and_no_audit_or_more_expansion_starts():
    now = [0]

    def respond(task, _attempt):
        if task == "prepare:":
            now[0] = 599
            return ok([question("root")])
        now[0] = 650
        return ok([question("child")])

    body, error, log = invocation(respond, {}, clock=lambda: now[0])
    out = packet(body, error)
    assert len(log) == 2 and len(out["questions"]) == 2
    assert out["exploration"]["budget_reasons"] == [{"kind": "time_limit"}]
    assert out["exploration"]["audit_status"] == "local_validated"


@pytest.mark.parametrize("phase,depth,limit,size,expected", [
    ("prepare", 3, 90, 0, set()), ("expand", 3, 180, 1, {"budget_boundary"}),
    ("audit", 0, 180, 1, {"depth_boundary"}),
])
def test_gate_denies_repair_without_applying_invalid_response(phase, depth, limit, size, expected):
    def respond(task, _attempt):
        if task.startswith(phase + ":"):
            return 200, stub.response("invalid SUPPLIER_SENTINEL")
        return ok([question("root")])

    body, error, log = invocation(respond, {"depth": depth, "token_targets": {"input": limit}})
    out = packet(body, error)
    assert len(log) == limit // 90 and len(out["questions"]) == size
    assert {b["disposition"] for b in out["exploration"]["branches"]} == expected
    assert "SUPPLIER_SENTINEL" not in json.dumps(body)


def test_target_boundaries_when_audit_alone_is_blocked():
    body, error, log = invocation(lambda *_: ok(question(f"q{index}") for index in range(8)),
                                  {"target_questions": 8, "token_targets": {"input": 90}})
    out = packet(body, error)
    assert len(log) == 1 and out["exploration"]["stop_reason"] == "budget_limit"
    assert {b["disposition"] for b in out["exploration"]["branches"]} == {"target_boundary"}


@pytest.mark.parametrize("fail", [False, True])
def test_usage_retention_and_repaired_parent(fail):
    def respond(task, attempt):
        if attempt == 1:
            return ok([question("root")], (1000, 0, 100))
        if attempt == 2:
            return 200, stub.response("invalid JSON", (800, 600, 40))
        if attempt == 3:
            return ok([question("child")], (820, 650, 50))
        if attempt == 4:
            return ok([], (750, 500, 25))
        if fail:
            return 503, {"error": "UPSTREAM_SENTINEL", "usage": stub.response({}, (900, 500, 30))["usage"]}
        return ok([], (900, 500, 30), retire=[])

    body, error, log = invocation(respond, {"depth": 1})
    assert len(log) == 5
    assert metrics(body) == {"input": 4270, "cached_input": 2250, "output": 245}
    if fail:
        assert body["output"] is None and error == "Provider returned an HTTP error"
        assert "UPSTREAM_SENTINEL" not in json.dumps(body)
    else:
        assert packet(body, error)["exploration"]["audit_status"] == "provider_audited"


def test_repaired_history_is_exact_with_and_without_explicit_breakpoints():
    def respond(task, attempt):
        if task == "prepare:":
            return (200, stub.response("bad content")) if attempt == 1 else ok([question("root")])
        return ok(retire=[]) if task == "audit:" else ok()

    body, error, log = invocation(respond)
    packet(body, error)
    repair = log[1][1]
    left, right = log[2][1], log[3][1]
    assert left[:-1] == right[:-1] and left[:len(repair)] == repair
    assert not isinstance(left[1]["content"], list)
    explicit = request_payload("fixture-model", left, True)
    assert explicit["messages"] == request_payload("fixture-model", right, True)["messages"][:-1] + [explicit["messages"][-1]]
    assert explicit["prompt_cache_options"] == {"mode": "explicit", "ttl": "30m"}
    assert [i for i, item in enumerate(explicit["messages"]) if isinstance(item["content"], list)] == [1, 3, 5]
    assert "prompt_cache_options" not in request_payload("fixture-model", left, False)


def test_overflow_usage_and_exhausted_repair_do_not_mask_failure():
    body, error, log = invocation(lambda *_: (200, stub.response("bad JSON", (INT64_MAX, 0, 1))),
                                  {"max_requests": 2})
    assert len(log) == 2 and body["output"] is None and "after repair" in error
    assert metrics(body) == {"input": INT64_MAX, "cached_input": 0, "output": 2}


@pytest.mark.parametrize("options", [{"depth": True}, {"depth": 7}, {"max_questions": 16},
                                      {"token_targets": {"input": 0}}, {"token_targets": {"other": 10}},
                                      {"token_targets": {"input": 1 << 53}}, {"max_requests": 97}])
def test_reject_invalid_settings_before_any_send(options):
    body, error, log = invocation(fixture, options)
    assert error and body["output"] is None and not log


@pytest.mark.parametrize("inputs", [
    {"api_key": None}, {"model": "https://example.invalid/looks-like-a-url"},
    {"model": "model?private=untrusted"}, {"provider": "a\nprivate"},
    {"api_base_url": "http://example.invalid"}, {"api_base_url": "https://user@example.invalid"},
    {"api_base_url": "https://example.invalid/v1?private=untrusted"},
])
def test_reject_invalid_endpoint_credentials_and_metric_labels(inputs):
    body, error, log = invocation(fixture, inputs=inputs)
    assert error and body["output"] is None and not log
    assert metrics(body) == {}
    assert not any(marker in error for marker in ("example.invalid", "private", "untrusted"))


@pytest.mark.parametrize("bad", ["cycle", "unknown", "conflict", "duplicate", "depth", "source", "orphan"])
def test_graph_rejects_impossible_questions(bad):
    initial = [question("root"), question("child", requires=[("root", "a")]),
               question("leaf", requires=[("child", "a")])]
    phase, depth, retire = "prepare", 3, []
    if bad == "cycle":
        initial[0] = question("root", requires=[("leaf", "a")])
    elif bad == "unknown":
        initial[1] = question("child", requires=[("root", "missing")])
    elif bad == "conflict":
        initial[2] = question("leaf", requires=[("child", "a"), ("root", "b")])
    elif bad == "duplicate":
        initial[2] = question("leaf", requires=[("child", "a"), ("child", "a")])
    elif bad == "depth":
        depth = 1
    elif bad == "source":
        initial[0]["sources"] = ["guessed.md"]
    elif bad == "orphan":
        phase, retire = "audit", ["root"]
    bank = {item["id"]: item for item in initial[:2]} if phase == "audit" else {}
    batch = {"questions": initial[2:] if bank else initial, **({"retire": retire} if retire else {})}
    with pytest.raises(Invalid):
        apply_batch(bank, batch, phase, {"alerts.md"}, depth, {})


@pytest.mark.parametrize("size_stop", [False, True])
def test_capacity_rejects_whole_batch(size_stop):
    def respond(_task, attempt):
        return ok(question(f"q{attempt}_{index}") for index in range(12 if attempt == 1 else 8))

    kwargs = {"max_wrapper": 10000} if size_stop else {}
    body, error, log = invocation(respond, {"max_questions": 16 if not size_stop else 256, "target_questions": 16}, **kwargs)
    out = packet(body, error)
    assert len(log) == 2 and len(out["questions"]) == 12
    assert out["exploration"]["budget_reasons"] == [{"kind": "output_limit" if size_stop else "question_limit"}]
    assert all(branch["disposition"] == "budget_boundary" for branch in out["exploration"]["branches"])


def test_maximum_inventory_passes_encoded_result_bound():
    names = [f"{index}-" + "𐀀" * 43 + ".md" for index in range(12)]

    def full(qid):
        item = question(qid + "q" * (64 - len(qid)), 3)
        item.update(topic="🌿" * 60, text="🌿" * 280, why="🌿" * 400, sources=names)
        for option in item["options"]:
            option["id"] += "x" * 47
            option["label"] = "🌿" * 150
        return item

    def respond(task, attempt):
        if task == "audit:":
            return ok(retire=[])
        count = 12 if attempt == 1 else 4 if attempt == 32 else 8
        return ok(full(f"q{attempt}_{index}-") for index in range(count))

    body, error, log = invocation(respond, {"target_questions": 256},
                                  inputs={"documents": [{"name": name, "content": "# Source"} for name in names]})
    out = packet(body, error)
    assert len(log) == 33 and len(out["questions"]) == 256
    assert out["exploration"]["audit_status"] == "provider_audited"
    assert 1_600_000 < len(encode(body)) < MAX_WRAPPER


def test_audit_cap_keeps_pre_audit_target_boundaries():
    def respond(task, _attempt):
        if task == "audit:":
            return ok([question(f"audit{index}") for index in range(8)], retire=["root0"])
        return ok([question(f"root{index}") for index in range(12)])

    body, error, log = invocation(respond, {"target_questions": 12, "max_questions": 16})
    out = packet(body, error)
    assert len(log) == 2 and out["questions"][0]["id"] == "root0"
    assert out["exploration"]["audit_status"] == "local_validated"
    assert out["exploration"]["budget_reasons"] == [{"kind": "question_limit"}]
    assert all(branch["disposition"] == "target_boundary" for branch in out["exploration"]["branches"])


def test_transport_failure_is_not_a_budget_packet():
    def respond(task, _attempt):
        if task == "prepare:":
            return ok([question("root")])
        raise ProviderFailure("Provider transport failed or timed out")

    body, error, log = invocation(respond, {"max_requests": 2})
    assert len(log) == 2 and error == "Provider transport failed or timed out" and body["output"] is None
    assert metrics(body) == {"input": 90, "cached_input": 20, "output": 10}


def test_stored_adapter_uses_transient_descriptor_not_a_path_input(tmp_path):
    staged = tmp_path / "000000"
    staged.write_bytes(encode(DOCS))
    ref = {"kind": "stored", "name": "docs", "stored": {"key": {
        "jobId": "fixture", "taskOrdinal": 0, "name": "documents.json", "sizeBytes": staged.stat().st_size}}}
    inputs = {"model": "fixture-model", "api_key": "synthetic-key"}
    descriptor = {"ref": ref, "path": str(staged)}
    body, error = run(encode({**inputs, "documents_file": descriptor}),
                      transport=lambda *args: fixture(stub.task_key(args[-1]), 0))
    assert packet(body, error)["questions"]
    assert str(staged) not in json.dumps(body)
    for invalid in [str(staged), {**descriptor, "ref": {"kind": "external"}}, {**descriptor, "path": "relative"}]:
        body, error = run(encode({**inputs, "documents_file": invalid}))
        assert error and body["output"] is None


def test_versions_stable_across_invocations_and_changes_detected():
    first = packet(*invocation(fixture)[:2])

    def modified(task, attempt):
        if task == "prepare:":
            response = copy.deepcopy(stub.TRANSCRIPT[task]["questions"])
            response[0]["why"] = "A different explanation."
            return ok(response)
        return fixture(task, attempt)

    second = packet(*invocation(modified)[:2])
    assert first["packet_id"] != second["packet_id"]
    assert first["questions"][0]["version"] != second["questions"][0]["version"]
    assert first["questions"][1:] == second["questions"][1:]
