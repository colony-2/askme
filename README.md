# Refine — active specification synthesis

A local, mobile-first preference interview. An internal proposal supplies the consequential choices; the participant answers concrete questions about what they want to happen. Source documents stay out of the participant experience.

## Run locally

Requires Python 3.11 or later. No Node build step is needed.

```sh
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python -m app --host 127.0.0.1 --port 8000
```

The `python -m app` launcher handles Ctrl-C and SIGTERM by closing live activity streams and cancelling generation before draining HTTP connections. Saved answers remain intact. After restarting, reload the browser to resume. If launching Uvicorn directly, include `--timeout-graceful-shutdown 3` to bound its wait for open streams.

Open **http://127.0.0.1:8000** for the participant experience. It uses the configured API, or a scripted practice session when no key is configured. Participants see questions, practical explanations, progress, and their preferences—not source documents.

Open **http://127.0.0.1:8000/?setup=1** for operator setup: choose the engine, supply Markdown files, inspect internal drafts and diagnostic activity, or export artifacts. To share a prepared session with a participant, use `http://127.0.0.1:8000/#SESSION_ID` without `?setup=1`. These are separate views in a local single-user app, not an authentication boundary.

The practice session asks about cell-archiving behavior: whether work continues, how cells are found again, confirmations, conflicts, and delivery priorities. It records choices in internal notes but does not perform a complete substantive rewrite. API mode elicits preferences from the supplied material and updates internal recommendations accordingly.

## Use an LLM

Set these variables in the server's environment before starting it:

```sh
export LLM_API_KEY='your-api-key'
export LLM_MODEL='your-model-name'
# Optional, defaults to the OpenAI endpoint:
export LLM_BASE_URL='https://api.openai.com/v1'
python -m app --host 127.0.0.1 --port 8000
```

Or copy `.env.example` to `.env`, edit it, and load it with `set -a; source .env; set +a` in Bash. The application does not automatically load `.env`.

The first adapter uses **Chat Completions with JSON object response format**, validated locally against a Pydantic schema. Choose a model/endpoint that supports this protocol. A configurable base URL does not guarantee compatibility with other provider protocols. Model errors are shown in Activity and the terminal; invalid JSON/schema output gets one repair attempt. An API session never silently falls back to demo.

The key stays on the server. API mode sends proposal text and answers to the configured provider. Logs include operational events and token usage when supplied, but omit credentials and full prompts. This is a local, single-user prototype with no authentication; use one Uvicorn worker. To test from a phone on your own network, bind to `0.0.0.0` and open the computer's LAN address on the phone. Do not expose the server publicly.

### Capture a generation failure

With your API environment already set, stop the old server and run this from the repository root:

```sh
mkdir -p data/debug
LLM_DEBUG_DIR="$PWD/data/debug" PYTHONUNBUFFERED=1 \
  .venv/bin/python -m app --host 127.0.0.1 --port 8000 --log-level info \
  2>&1 | tee -a data/debug/server.log
```

Reopen the failed session and click **Retry generation**. It does not require a new session. The startup and failure events identify the per-job directory:

```text
data/debug/<session-id>/<job-id>/
  context.json          Documents, answers, and generation snapshot
  request-01.json       Exact API request body (without authorization headers)
  response-01.json      HTTP status, provider request ID, and raw response body
  parse-error-01.json   Parse/schema error, if any
  request-02.json       Repair request, if needed
  response-02.json      Repair response, if needed
  generation.json      Parsed model output, before application validation
  failure.json         Error, traceback, and available field-level details
  result.json          Successful or discarded result, if completed
```

Tracing is off by default. It includes full proposal text and answers; known API keys are redacted, and authorization headers are never captured. Files use owner-only permissions and `data/` is ignored by Git. The trace preserves invalid source references for diagnosis rather than guessing which document the model intended. For source-validation failures, `failure.json` records the exact field, returned reference, and allowed document names.

## Participant flow

- **Start choosing:** answer situations without reading or knowing about the source proposal.
- **Directional choices:** left and right answers sit beside the central drag target; up and down answers sit above and below it. Tap the answer, drag toward its position, or press the corresponding arrow key. Short or diagonal drags cancel.
- **Down always means None fit / something else:** opens an immediate follow-up with left = let me type / another reason, right = the framing is wrong, up = an option is missing, and down = I don’t care. The text form also offers Not sure and Not applicable. Back cancels without recording a choice.
- **One response per question:** the reason and optional text are saved together, passed to synthesis, and shown in the preference summary. An unfinished text draft survives reload in the same browser tab. None of these responses implies approval of the current recommendation.
- **Undo:** retract the latest choice and reconsider related questions. Original answers remain in the audit trail.
- **Why this question?:** see the practical consequence of the choice. Source excerpts appear only in operator mode.
- **Activity:** see choices being saved and follow-ups being prepared. Operator mode additionally shows request details, usage, source changes, and errors.
- **Usage:** inspect session totals and each generation cycle’s input, cached input, and output tokens. Expand a cycle to see individual API requests, including repairs. Cached input is part of total input; missing counts show as unknown and partial totals are marked. Failed and discarded work is included when usage was reported. Old sessions may lack cached counts. Exports include `generation-usage.json`.
- **Check my preferences:** confirm a summary of the choices you actually made, or keep choosing. This does not approve unseen documents or authorize execution.

The model must compare substantive alternatives, not ask about document structure, wording, evidence indexes, or review logistics. Internal `proposal_option_id` metadata identifies the source's current recommendation without labeling it on the question card. Answers record whether they support or challenge it; uncertainty and delegation stay distinct.

Sessions persist in `data/synthesis.sqlite3`. Pause to stop scheduling work; requests already sent may still incur cost. Refresh or restart and resume from the home screen. Operator exports include revised Markdown, originals, diffs, answers, internal findings, and activity logs.

On the first restart after the preference-flow update, old document-review rounds are retained in the audit history, their cached question decks are discarded, and their answers are excluded from the new preference model. This prevents an answer about an evidence index from becoming a product preference. Original source files remain intact. On the directional-rejection update, saved preferences stay active; unanswered cached cards with four substantive options are retired intact and replaced through generation, rather than silently dropping an alternative.

## Background behavior

The bootstrap prepares up to eight questions. Real answers are normally reconciled every four answers, with earlier work for scope/framing changes, a depleted queue, or 30 seconds of idle time with pending answers. Checking preferences synthesizes the full actual-answer snapshot directly. The participant confirms choices; document synthesis remains internal.

A background expansion pass asks what to ask under possible answers. Questions carry explicit prerequisite paths. A matching answer activates its branch without another model request; speculative answers never alter real documents. Expansion explores up to two substantive options at each step, to a depth of two, with a bounded pool. Related eligible questions are preferred within the current topic.

Only one reconciliation and one expansion per session can be in flight. Speculation may consume at most half the session call budget, and may run only `PREFETCH_AHEAD_CALLS + floor(active answers / 2)` times in total. This prevents an idle session from spending the budget needed to interpret real answers. A global limit of two requests bounds concurrent work. Generation snapshots have answer watermarks and an epoch. Late reconciliation questions and edits are discarded together when newer answers arrive; contradicted speculative branches are discarded; undo invalidates in-flight results. If no useful question is eligible, the UI reports the wait rather than showing filler.

Configuration:

| Variable | Default | Meaning |
| --- | --- | --- |
| `DATABASE_PATH` | `data/synthesis.sqlite3` | Local state and event database |
| `LLM_API_KEY` | unset | Server-only API credential |
| `LLM_MODEL` | unset | Model identifier |
| `LLM_BASE_URL` | `https://api.openai.com/v1` | Chat Completions API root |
| `LLM_TIMEOUT` | `120` | Request timeout in seconds |
| `LLM_DEBUG_DIR` | unset | Opt-in full local traces, grouped by session and job |
| `MAX_LLM_CALLS` | `40` | Per-session generation-job budget; a repair can make a second HTTP request |
| `PREFETCH_AHEAD_CALLS` | `4` | Initial speculative-job allowance; two real answers release one more, capped at half the total call budget |
| `QUESTION_POOL_TARGET` | `64` | Background expansion target; not a required question count |
| `QUESTION_POOL_CAP` | `128` | Maximum stored questions per session |
| `DEMO_DELAY` | `1.2` | Artificial seconds per demo generation call |

Set a larger pool target/cap, `PREFETCH_AHEAD_CALLS`, and call budget to experiment with hundreds of candidates. This first version stores fully written questions, rather than a separate inventory of cheap question intents. It does not implement pool eviction or learned prefetch ranking yet. A budget stop has an explicit **Continue with 20 more calls** action.

## Validation

```sh
pip install -e '.[test]'
pytest -q
node --check app/static/app.js  # optional, if Node is available
```

For browser checks, install Playwright separately:

```sh
pip install playwright
playwright install chromium
# Start the app in another terminal, then:
python tests/browser_smoke.py
```

Browser checks use the demo engine and verify spatial positions at mobile and desktop widths, all four arrow keys, rejection reasons, typed responses and draft recovery, real touch swipes, undo, participant/operator separation, preference confirmation, export, and refresh. Screenshots are written under ignored `test-results/`.

## First-version limits

- Generated questions still need evaluation for relevance, neutral framing, and coverage. Internal dependency edges and document edits need operator review. Validation catches malformed references, cycles, missing provenance, and stale edits; it cannot prove semantic completeness or neutral wording.
- Internal documents are available only in operator view, as escaped Markdown with before/after passages. There is no rich editor, semantic merge engine, or automatic source-file replacement.
- Internal findings distinguish reported evidence, assumptions, unknowns, and conflicts. Participant confirmation applies to recorded choices, not the documents. Unresolved consequential choices remain available for further questioning. Internal plan conflicts do not prevent someone from confirming what they want. The app cannot verify outside agreements or grant execution authority.
- The single-process scheduler stores job status durably and recovers interrupted jobs. It is not a distributed job service. Interrupted provider requests can incur costs again on retry.
- Up to three substantive choices occupy left/right/up; down always opens rejection. The rejection follow-up also uses at most four directions. Gesture ergonomics need testing with actual users and phones.

See [the design](active_specification_synthesis_design.md) for the intended architecture and prior art.

See [the integration overview](refine_integration_overview.md) for the planned artifact flow, prepared engagement rounds, durable planner handoffs, and continuity across original documents, refinement findings, and follow-on addenda. It assumes the remaining TODO work and is not a description of current feature completeness.
