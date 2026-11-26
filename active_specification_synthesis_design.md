# Active specification synthesis: preference elicitation

Revised 2026-11-26 after the first implementation exposed a mistaken document-review framing.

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

The rejection follow-up keeps the original question visible. Left selects “Let me type / another reason,” right “The question is framed wrong,” up “An option is missing,” and down “I don’t care.” The text form offers Not sure and Not applicable as well as the other reason categories. Typed responses are limited to 2,000 characters. A reason and any text commit together as one answer; opening or cancelling the follow-up commits nothing. Draft text survives reload in the same tab. The actual reason and words are passed to the model and shown during confirmation.

Use a dedicated drag target, highlight the candidate selection, and commit only when the pointer is released beyond a deliberate threshold in an unambiguous direction. Short and diagonal drags cancel. Directional keys work from the drag target or answer controls; held-key repeat must not answer successive cards. Undo remains visible.

Keep normal page and explanation scrolling outside the gesture target. Use large touch targets, readable text, focus indicators, screen-reader labels, and reduced-motion support. Test geometry and behavior at phone and desktop widths rather than merely decorating a conventional list with arrows.

## 6. Topic continuity

Prefer runs of two to four related questions. Explore what archiving means before jumping to delivery timing. Switch naturally when a topic is resolved or no longer relevant; give a short topic label. Topic boundaries and four-answer processing batches are independent.

Urgent contradictions or a change of direction can interrupt a run. Topic continuity must not preserve irrelevant questions or exclude important topics indefinitely. Avoid showing a fixed total such as “question 7 of 100”; most candidates may never be asked.

## 7. Prefetch branches

Maintain a small ready queue backed by a larger conditional pool. Reserve at least half the call budget for actual-answer processing. By default allow four speculative jobs before any answers, releasing another for every two real answers; this allowance and the pool size are configurable. An idle session must not consume all processing capacity filling hypothetical branches. Discard reconciliation questions as well as edits when newer answers make their snapshot stale; discard prefetched branches contradicted by actual answers.

The generation cycle:

1. Bootstrap up to eight useful questions, without waiting for a huge bank.
2. In the background, ask what follow-ups would help under possible answers.
3. Store each conditional question with its full prerequisite path.
4. Activate matching branches locally as real answers arrive.
5. Reconcile actual answers approximately four at a time, revising internal state and preparing more useful questions.

For example:

```text
What should happen to jobs when a cell is archived?
├─ Keep running → Should archiving remind you that work continues?
├─ Stop new jobs → Should a scheduled job wait or be skipped?
└─ Pause all jobs → Which work must resume automatically after restoration?
```

Speculative answers never enter the real preference model, change the proposal, or count as confirmation. The model may iteratively expand branches, but the prototype limits depth and width rather than constructing a full exponential tree.

Starting defaults: ready target eight, reconcile threshold four, background pool target 64, cap 128, depth two, expansion of up to two substantive options at a time. The pool may grow to hundreds in experiments if that reduces actual waiting enough to justify cost. These are tuning parameters, not established optima. The current implementation stores fully written candidates; a separate cheap inventory of question intents can come later.

## 8. State, synthesis, and stale results

Keep sources, actual answers, speculative branches, internal draft changes, and preference confirmation separate. SQLite stores session state, immutable answer events, superseding/undo information, generation jobs, and operational events.

Questions carry stable IDs, source references, dependency predicates, a version, and the internal recommended option. Source references exist for the operator, not for presentation to the participant. Findings support multiple source filenames; legacy semicolon-separated findings are parsed without dropping citations.

Each generation job takes a real-answer watermark and an epoch. A late result cannot overwrite newer answers. Edits require real-answer provenance and an exact match against the current source passage. Undo rebuilds affected synthesis, retains appropriate earlier questions, and invalidates obsolete in-flight results.

Model reconciliation may retire irrelevant unanswered questions. Local dependency checks activate and disable branches between model calls. A missing or stale dependency can still escape model detection, so large changes of direction warrant conservative revalidation.

Edits are internal outputs driven by substantive preferences. A source requirement and its associated acceptance criteria should change together. Purely editorial work is not a reason to question the participant. Preserve source files; export revised artifacts separately.

## 9. Latency and visible progress

Use one reconciliation job and at most one speculative job per session, with a global concurrency bound. Real answers take priority over speculative expansion. Trigger early reconciliation for framing rejection, consequential scope changes, depletion, or an idle partial batch. Finishing includes every saved answer.

For generation latency `L`, average answer time `T`, and `R` eligible questions remaining, one pause is hidden roughly when `L < R × T`. Sustained generation must also keep up with answer consumption and invalidation. A large dormant pool does not guarantee an eligible next question.

When no useful question is ready, say so rather than asking filler. Participants see factual, plain-language progress such as saving a choice or preparing a related situation. Operators can inspect job IDs, model requests, watermarks, tokens, branch activation, errors, and document edits.

Opt-in traces under `LLM_DEBUG_DIR` preserve full context, API request and response bodies, parsed output, and validation errors, with known API keys redacted. The local launcher closes event streams and cancels generation before HTTP draining so Ctrl-C does not hang on an endless SSE response.

## 10. Completion means confirming preferences

The participant can stop and check their choices at any time. The summary contains what they actually selected, with uncertainty and delegation distinguished. They can confirm that this reflects what they want or continue answering.

This confirmation does not approve unseen documents, validate external agreements, or authorize execution. A preference that conflicts with the current proposal is still a legitimate preference to confirm. Internal contradictions and technical feasibility remain operator concerns and may motivate further substantive questions.

Confirmation binds the exact answer snapshot and version. Internal document hashes preserve provenance, but are not presented as documents the participant has reviewed. Later choices create a new snapshot; historical confirmations remain historical.

Older document-review rounds are retained in audit history and excluded from the new preference model. Their cached editorial cards are discarded when starting the new interview policy, so existing sessions do not keep serving the wrong questions.

## 11. Implementation and validation

Use Python/FastAPI, Pydantic, SQLite, and buildless HTML/CSS/JavaScript. The local app has a Chat Completions JSON adapter and a deterministic practice provider. The practice provider demonstrates a domain interview and records preferences; it does not claim to perform a complete model-driven rewrite.

Check these invariants:

- Source recommendations lead to concrete behavior or tradeoff questions, never editorial requests.
- A participant can finish without seeing source documents or filenames.
- All four answer positions match mouse/touch and keyboard selection.
- Not sure and Don't care never become inferred support for the recommendation.
- Conditional branches activate only from real matching answers.
- Undo and late results cannot silently change newer preferences.
- Internal conflicts do not prevent someone from confirming their own desires.
- Old editorial answers remain auditable without contaminating new preferences.
- The operator can inspect and export synthesis, diagnostics, and provenance.
- Ctrl-C exits with an open activity stream and a model call in progress.

Measure decision relevance, question redundancy, topic switches, perceived effort, revisions, gesture mistakes, missed alternatives, downstream rework, queue depletion, prefetch hits, discarded tokens, and total waiting. Compare sequential querying, eight/four batching, and branch prefetch. Compare pool caps and tap/swipe modes independently. Fewer questions are useful only if important preferences are still discovered.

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
