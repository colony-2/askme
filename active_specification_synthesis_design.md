# Active specification synthesis: preference elicitation

Revised 2026-11-26 for prepared engagement rounds, composable artifacts, and planner continuity.

## 1. Purpose

An internal proposal recommends doing A. The system asks a person whether they would prefer A, B, or another concrete outcome, then uses their answers to validate or revise that recommendation.

The proposal is input to the question generator. The participant has not read it and should not need to know it exists. The system discovers the key choices inside the proposal and takes responsibility for exploring alternatives. The human supplies preferences about behavior, outcomes, scope, priorities, and tradeoffs.

This implements [the concept note](active_specification_synthesis.md). It is not an editor that asks where to put a paragraph, whether to add an evidence index, how to organize a document, or what a reviewer should read. Those interactions were a mistake in the initial version and are superseded by this design.

## 2. Two experiences

**Participant:** a topic, one short question at a time, concrete alternatives, a practical explanation when requested, progress, undo, and a final summary of their own choices. No document tabs, source excerpts, file names, editorial questions, internal review history, or document approval.

**Operator:** supplies source material, selects the model, inspects question quality, sees how answers support or challenge recommendations, reviews internal synthesis, and exports artifacts. Request/response traces and technical activity remain available here and in terminal logs.

In the local prototype, `/` is the participant view and `/?setup=1` is operator setup. A prepared session can be opened as `/#SESSION_ID` without the setup parameter. These views are an interaction distinction, not authentication or multi-user access control.

## 3. Derive decisions, not an editorial checklist

For each important recommendation, identify:

- The actual behavior or outcome being proposed.
- A plausible alternative with a materially different consequence.
- The preference the human is uniquely positioned to supply.
- Which design and acceptance criteria depend on the answer.
- Whether the existing proposal takes a position, or leaves the decision open.

An existing recommendation is a hypothesis to validate. It is not proof of this person's preference, even if the source reports earlier agreement. Historical agreements remain attributed facts about the process; new preferences do not rewrite someone else's consent or make technical constraints disappear.

The first fixture is the three files in `reviews/archive`. It suggests questions such as:

| Choice | Participant question | Alternatives |
| --- | --- | --- |
| Meaning of archive | When you archive a cell, what should happen to its jobs? | Keep jobs running; stop new jobs; pause all jobs |
| Busy cells | Should you be able to archive a cell while it has unfinished work? | Allow it; wait until work finishes |
| Discoverability | Where should an archived cell still be easy to find? | Separate Archived view; all lists with a badge; search and direct links |
| Restoration | Should restoring an archived cell take one action or ask for confirmation? | Immediate; confirmation |
| Conflicting changes | Someone changes a cell after you open it. What should happen when you try to archive it? | Refresh and try again; automatically use the latest version |
| Delivery priority | Would you rather get command-line archiving sooner, or wait for command-line and web support together? | Wait for both; command-line first |
| Scope reduction | How important is archiving several cells in one action? | Single-cell actions are enough initially; include bulk actions from the start |

Questions about attachment labels, inline evidence indexes, source snapshot presentation, appendices, and document layout are not preference elicitation for this product and must not be asked.

## 4. Question and answer rules

A stem asks one decision in at most two short sentences. Alternatives are short labels or concrete one-sentence scenarios. The card must make sense without reading the source material. Its optional explanation describes a practical consequence, not a change to a document.

Offer two or three neutral substantive choices. Do not mark the proposal's recommendation, preselect an answer, or phrase alternatives so one appears obviously virtuous. Avoid overlapping choices unless the question explicitly asks for a primary preference.

Down always opens an immediate local rejection follow-up. Its reasons preserve distinct meanings:

| Response | Meaning |
| --- | --- |
| Not sure | Preserve uncertainty; a simpler scenario or more context may help |
| Don't care | Delegate this specific choice within existing constraints; do not infer approval of the proposed option |
| Wrong framing | Reconsider the question’s conceptual model |
| Missing option | Seek the missing alternative, optionally using the participant’s own words |
| Not applicable | Do not assume this situation is relevant to the participant |
| My own response | Preserve the exact text as evidence for a better question |

The internal `proposal_option_id` identifies which substantive option matches the current recommendation, or is null when no single option matches. This metadata is never displayed on the participant's card. Each actual answer records one of: supports proposal, challenges proposal, new preference, uncertain, delegated, not applicable, or reframe. The association is the model's interpretation of the source and must remain inspectable by the operator.

A dissenting answer is useful evidence. Do not coach the participant back toward the original recommendation. Missing facts remain missing, and a preference cannot itself verify a factual claim.

## 5. Spatial interaction

The answers occupy the positions their gestures and keys select:

```text
                    [ Up answer ]

       [ Left answer ]   Drag   [ Right answer ]

                   [ None fit / something else ]
```

The question sits above this arrangement so it stays readable on a phone. Two options occupy left/right; a third adds up; down always opens rejection. No fourth substantive alternative is allowed. Buttons do not move while the participant considers the card. Tapping any answer is equivalent to dragging toward it or pressing the corresponding arrow key.

The rejection follow-up keeps the original question visible. Left selects “The question is framed wrong,” right “Let me type / another reason,” up “An option is missing,” and down “I don’t care.” The text form offers Not sure and Not applicable as well as the other reason categories. Typed responses are limited to 2,000 characters. A reason and any text commit together as one answer; opening or cancelling the follow-up commits nothing. Draft text survives reload in the same tab. The actual reason and words are passed to the model and shown among saved choices.

Use a dedicated drag target, highlight the candidate selection, and commit only when the pointer is released beyond a deliberate threshold in an unambiguous direction. Short and diagonal drags cancel. Directional keys work from the drag target or answer controls; held-key repeat must not answer successive cards. Undo remains visible.

Keep normal page and explanation scrolling outside the gesture target. Use large touch targets, readable text, focus indicators, screen-reader labels, and reduced-motion support. Test geometry and behavior at phone and desktop widths rather than merely decorating a conventional list with arrows.

## 6. Topic continuity and importance

Generation assigns each question a local issue key, topic, level (direction/tradeoff/detail), importance 1–5, impact, and prerequisites. Issue keys support coverage and deduplication; they are derived aids, not a canonical decision ledger.

Selection weights importance first (four points per priority level), adds two for the current topic, one for an uncovered topic, and two/one/zero for direction/tradeoff/detail. Comparable important questions stay together; materially more important uncovered questions win. Depth alone does not reduce importance. No fixed run length or round-robin traversal is imposed.

At least three indifferent responses comprising 60% of a topic's responses deprioritize optional detail. Important choices remain available, and the participant can reopen details. These starting weights and thresholds require participant evaluation. Don't care remains delegation, never agreement with the recommendation.

## 7. Prepare before engagement

1. Freeze the context bundle: original documents, prior addenda, planner replies, and actual responses.
2. Generate broad initial coverage, then explore hypothetical paths recursively. Each question includes its complete prerequisite path.
3. Store immutable parent transcripts. Siblings share their parent prefix; deeper descendants share full ancestry. Documents and recent ancestor results receive cache boundaries on supported models.
4. Audit coverage and duplicates, validate dependencies and provenance, and publish the question package.
5. Run the interview entirely locally. Matching real answers activate branches; rejected framing defers the affected topic. No background model requests run during engagement.

For example:

```text
What should happen to jobs when a cell is archived?
├─ Keep running → Should archiving remind you that work continues?
├─ Stop new jobs → Should a scheduled job wait or be skipped?
└─ Pause all jobs → Which work must resume automatically after restoration?
```

The bank target defaults to 64, cap 256, and path depth 3. All substantive options can be explored. Exploration may finish below target when useful branches are exhausted. Limits are configurable, and there is no default generation-call budget. Unused questions are expected overhead; human engagement rounds matter more than speculative token efficiency.

Cache reuse reduces repeated processing, not retransmission. Correctness and restart recovery depend on persisted histories, not a provider cache remaining available. Live cache hits and retention must be measured with the selected model.

## 8. Feedback and composable outputs

“Use my feedback” freezes an immutable response snapshot and releases the participant immediately. Assessment produces refinement addenda and one of three outcomes: enough clarity, another important question round, or waiting for planner input. Optional polish does not justify another required engagement.

Keep original plans, question packages, exact responses, interpretations, open questions, and planner replies separate and linked. Output may be original documents plus several addenda; no consolidated plan or central decision ledger is required. Agent consumers receive generally accepted directions as revisable context, with explanations for later changes.

Planner questions identify what is missing, why it matters, source/response provenance, owner, and blocking status. Operator replies and follow-on documents resume preparation with earlier answers retained. Prior settled issue keys and matching question wording are suppressed locally; model preparation also checks semantic equivalence and applicability. Questions reopening affected choices require earlier answer references and a visible explanation of what changed. Concrete revised responses supersede affected earlier answers and dependent responses while preserving history; undo restores them.

Version checks and epochs prevent stale generation from publishing over changed input. Preparation substeps and transcripts survive restart. Answer, feedback, and planner submissions are deduplicated. A provider request interrupted before its result is saved may still cost tokens again on retry.

## 9. Visible progress and shutdown

The participant sees preparation, readiness, saved feedback, assessment, and planner-waiting states. During a round, coverage describes important choices still open rather than a fraction of the bank answered. It distinguishes clear preference, delegation, uncertainty, rejected framing, changed context, and inapplicability. Coverage is provisional; assessment can find new gaps.

Operators can inspect artifacts, generation cycles, input/cached/output tokens, repairs, unknown usage, and failure traces. Optional traces preserve exact requests and results with known API keys redacted. `--log-file` writes operational logs directly without a shell pipeline.

The launcher stops streams and cancels model requests before HTTP draining. A six-second wall-clock deadline also bounds cancellation-resistant cleanup; a second interrupt exits immediately. Tests cover an open SSE stream, blocked HTTP request, logging pipeline, and forced deadline. Saved progress recovers on restart.

## 10. Completion and later refinement

Sufficient clarity means enough preference information for this refinement's purpose. It does not approve unseen documents, establish external facts, or authorize execution. The participant can inspect saved choices, stop early, or voluntarily continue details.

When new planner evidence undermines an earlier choice, revisit only the affected decisions with an explanation. Preserve unrelated preferences and original responses. The [integration overview](refine_integration_overview.md) describes the widget/feasibility example and durable artifact boundaries.

## 11. Implementation and validation

Python/FastAPI, Pydantic, SQLite, and buildless HTML/CSS/JavaScript support rapid iteration. The scripted provider exercises the lifecycle without claiming semantic analysis. The real adapter uses Chat Completions JSON mode and validates model output. One generation job runs per session, with at most two across sessions.

Tests cover local routing without model calls, importance versus topic continuity, reversible indifference, planner waiting/replies, affected-answer reopening, immutable artifacts, restart checkpoints, recursive prefixes, usage accounting, dependency validation, and shutdown. Browser checks exercise spatial controls, touch/keyboard, typed draft recovery, handoff, planner context, and export.

Live-provider caching and human question-quality evaluation remain open. Measure engagement rounds, meaningful answers, consequential gaps, topic switches, fatigue, gesture errors, unused candidates, and actual token cost. Framework adapters and multi-party coordination are future integration work.

## 12. Relevant prior art

The proposed workflow adapts useful mechanisms; these sources do not validate this exact product or establish novelty.

| Work | Mechanism to borrow and limitation |
| --- | --- |
| [Boutilier, preference elicitation as a POMDP (2002)](https://www.cs.toronto.edu/~cebly/Papers/pefa-abs.html) | Select questions by their effect on decision quality relative to human effort. Exact probabilistic optimization is unnecessary initially. |
| [Bıyık and Sadigh, batch active preference learning (2018)](https://proceedings.mlr.press/v87/biyik18a.html) | Batch preference queries to reduce generation delays while managing redundancy. Robotics reward-learning guarantees do not transfer directly to open-ended plans. |
| [van der Linden, constrained adaptive testing (2021/2022)](https://link.springer.com/article/10.1007/s41237-021-00150-y) | Combine adaptive selection with content and grouping constraints. This app has no calibrated item bank or latent ability model. |
| [Bessiere et al., QUACQ (2013)](https://www.lirmm.fr/constraintacquisition/docs/papers/ijcai13-quacq.pdf) | Use small acceptability judgments to discover constraints. Natural-language preference judgments lack its formal guarantees. |
| [Horvitz, mixed-initiative interfaces (1999)](https://www.erichorvitz.com/uiact.htm) | Let automation prepare possibilities while humans redirect, revise, and decide. |
| [Solar-Lezama et al., combinatorial sketching (2006)](https://people.csail.mit.edu/asolar/papers/asplos06-final.pdf) | Treat corrective feedback as input to candidate revision. A person and an LLM are not formal verification oracles. |
| [Pew Research Center, writing survey questions](https://www.pewresearch.org/writing-survey-questions/) | Use clear neutral wording and coherent topic order; evaluate priming and position effects rather than assuming grouping removes bias. |
