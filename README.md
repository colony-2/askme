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

The `python -m app` launcher closes activity streams and cancels generation before draining HTTP connections on Ctrl-C or SIGTERM. A six-second wall-clock deadline bounds even stuck transport/executor cleanup; a second interrupt exits immediately. Saved work recovers on restart, including interrupted jobs. Use this launcher for the bounded shutdown behavior.

Open **http://127.0.0.1:8000** for the participant experience. It uses the configured API, or a scripted practice session when no key is configured. Participants see questions, practical explanations, progress, and their preferences—not source documents.

Open **http://127.0.0.1:8000/?setup=1** for operator setup: choose the engine, supply Markdown files, inspect refinement artifacts and diagnostic activity, or export artifacts. To share a prepared session with a participant, use `http://127.0.0.1:8000/#SESSION_ID` without `?setup=1`. These are separate views in a local single-user app, not an authentication boundary.

The practice session asks about cell-archiving behavior: whether work continues, how cells are found again, confirmations, conflicts, and delivery priorities. It exercises prepared rounds, assessment, and planner handoffs without claiming model analysis. API mode produces separate refinement addenda and open questions, preserving the original sources.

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
  --log-file data/debug/server.log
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
- **Down always means None fit / something else:** opens an immediate follow-up with left = the framing is wrong, right = let me type / another reason, up = an option is missing, and down = I don’t care. The text form also offers Not sure and Not applicable. Back cancels without recording a choice.
- **One response per question:** the reason and optional text are saved together, passed to synthesis, and shown in the preference summary. An unfinished text draft survives reload in the same browser tab. None of these responses implies approval of the current recommendation.
- **Undo:** retract the latest choice and reconsider related questions. Original answers remain in the audit trail.
- **Why this question?:** see the practical consequence of the choice. Source excerpts appear only in operator mode.
- **Activity:** see choices being saved and follow-ups being prepared. Operator mode additionally shows request details, usage, source changes, and errors.
- **Usage:** inspect session totals and each generation cycle’s input, cached input, and output tokens. Expand a cycle to see individual API requests, including repairs. Cached input is part of total input; missing counts show as unknown and partial totals are marked. Failed and discarded work is included when usage was reported. Old sessions may lack cached counts. Exports include `generation-usage.json`.
- **How well defined is this?:** inspect important choices still open and your saved answers. Coverage is provisional, not numerical confidence. Uncertainty and rejection stay unresolved; delegation does not mean agreement.
- **Use my feedback:** immediately save the round and leave while assessment runs. Return when important questions are ready. Completion means enough clarity for this refinement; it does not authorize execution. Optional details remain available.

The model must compare substantive alternatives, not ask about document structure, wording, evidence indexes, or review logistics. Internal `proposal_option_id` metadata identifies the source's current recommendation without labeling it on the question card. Answers record whether they support or challenge it; uncertainty and delegation stay distinct.

Sessions persist in `data/synthesis.sqlite3`. Pause to stop scheduling work; requests already sent may still incur cost. Refresh or restart and resume from the home screen. Operator exports include original sources, immutable question packages, feedback snapshots, addenda, assessments, open questions, planner exchanges, an artifact manifest, usage, and activity. Operator view accepts planner replies and follow-on Markdown. Prior responses accompany subsequent preparation; changed choices require an explanation. Concrete revised answers supersede affected earlier choices and dependent responses without deleting their history.

On the first restart after the preference-flow update, old document-review rounds are retained in the audit history, their cached question decks are discarded, and their answers are excluded from the new preference model. This prevents an answer about an evidence index from becoming a product preference. Original source files remain intact. On the directional-rejection update, saved preferences stay active; unanswered cached cards with four substantive options are retired intact and replaced through generation, rather than silently dropping an alternative.

## Background behavior

Preparation generates broad initial coverage, explores conditional branches, and audits the bank before publishing it. The participant then answers entirely locally: **no model call is scheduled per answer, on idle, or when the bank runs out**. Unexpected responses defer the affected topic; independent topics remain available. The participant explicitly submits the batch when ready.

Assessment produces addenda plus an outcome: sufficient clarity, another important question round, or waiting for planners. Waiting holds no generation worker. Planner replies enter as new context with previous artifacts and actual answers. Prior issue keys and matching question text suppress repeats; the model also checks semantic equivalence. Materially changed choices carry references to earlier answers and a visible explanation. There is no required consolidated plan or canonical decision ledger.

Selection scores importance first, then abstraction level, topic continuity, and uncovered topics. Important same-topic follow-ups can run several levels deep. Repeated indifference deprioritizes optional details after at least three such answers and a 60% share in the topic; important choices remain eligible and details can be reopened. These are configurable prototype heuristics, not empirically calibrated estimates.

Preparation freezes its input snapshot and stores append-only parent transcripts. Siblings reuse the same parent; grandchildren reuse their complete ancestry. Stable instructions/schema and sorted documents come first. `LLM_CACHE_MODE=auto` enables explicit document/ancestor boundaries for recognized OpenAI GPT-5.6+ models; other configurations use implicit caching. Override with `explicit` only for compatible endpoints, or `implicit` to omit these fields. Chat Completions explicit mode requests a 30-minute TTL. Cache hits depend on provider/model support, prefix length, retention, and routing; documents are still sent with requests. The Usage screen reports actual provider counts, including zero hits, rather than assuming reuse. Live cache retention and savings must be measured with your configured model. See [OpenAI prompt caching](https://developers.openai.com/api/docs/guides/prompt-caching/).

Preparation substeps, parent histories, question packages, feedback, and usage persist in SQLite. Restart resumes unfinished work. Each session runs one generation job at a time; at most two run across sessions. The local scheduler is a prototype implementation of the artifact boundaries in the integration overview, not a distributed durable execution framework. Readiness appears in the app and survives closing the browser; there are no email or push notifications.

Configuration:

| Variable | Default | Meaning |
| --- | --- | --- |
| `DATABASE_PATH` | `data/synthesis.sqlite3` | Local state and event database |
| `LLM_API_KEY` | unset | Server-only API credential |
| `LLM_MODEL` | unset | Model identifier |
| `LLM_BASE_URL` | `https://api.openai.com/v1` | Chat Completions API root |
| `LLM_TIMEOUT` | `120` | Request timeout in seconds |
| `LLM_DEBUG_DIR` | unset | Opt-in full local traces, grouped by session and job |
| `MAX_LLM_CALLS` | `0` | Unlimited by default; optional explicit per-session generation-job limit. Repairs can add HTTP requests |
| `LLM_CACHE_MODE` | `auto` | `auto`, `explicit`, or `implicit` prefix caching |
| `PREFETCH_DEPTH` | `3` | Maximum hypothetical path depth, clamped to 1–6 |
| `INDIFFERENCE_THRESHOLD` | `3` | Minimum indifferent responses before deprioritizing a topic; also requires 60% of its responses |
| `QUESTION_POOL_TARGET` | `64` | Prepared bank target; exploration may finish earlier; minimum 8 |
| `QUESTION_POOL_CAP` | `256` | Maximum questions per preparation; minimum 16 |
| `DEMO_DELAY` | `1.2` | Artificial seconds per demo generation call |

Increase the target/cap and depth to experiment with hundreds of candidates. Exploration stops at its target, depth, or when branches are exhausted, then audits coverage. Limits are recorded per preparation. Explicit call-limit stops are shown separately from API failures and offer **Continue with 20 more calls**. There is no default 40-call budget or per-answer speculation allowance in prepared rounds.

## Reuse outside Ask

- [`ops/question-set`](ops/question-set/README.md) prepares one versioned, walkable interview packet from named Markdown. A budget stop returns the validated questions already prepared, with shortened paths marked.
- [`@askme/interview-card`](packages/interview-card/README.md) renders one question at a time in a React 18 host. The host selects questions and stores answers; the card does not call Ask or a model.
- [Integration checks](tests/integration/README.md) show how to pass the actual op output to a clean host installed from the tarball.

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

Browser checks use the demo engine and verify spatial positions at mobile and desktop widths, all four arrow keys, rejection reasons, typed responses and draft recovery, real touch swipes, undo, participant/operator separation, round submission, planner replies, reopened choices, export, and refresh. Screenshots are written under ignored `test-results/`.

## First-version limits

- Importance, coverage, semantic equivalence, and indifference thresholds need evaluation with participants and real plans. Schema/dependency checks cannot prove neutral wording or semantic completeness.
- Planner input is supplied manually in operator view. No agents are contacted automatically. Multi-party authority, authentication, and concurrent distributed workers remain integration work.
- Original documents and addenda remain separate. Generated interpretation must be reviewed by downstream agents; no semantic merge engine or source-file replacement is implied.
- Completed substeps resume from stored results, but a provider request interrupted before its result was saved can cost tokens again on retry.
- Cache histories and request construction are tested locally; actual provider cache hits, retention, and costs require a live configured model. Swipe ergonomics and interview fatigue require real-user evaluation.

See [the design](active_specification_synthesis_design.md) for the intended architecture and prior art.

See [the integration overview](refine_integration_overview.md) for the artifact flow and future durable-framework integration. The local prototype implements the round and handoff lifecycle; framework adapters and multi-party coordination remain separate integration work.
