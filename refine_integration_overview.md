# Refine: concept and integration overview

This describes the integration concept without prescribing code APIs or a particular execution framework. The local prototype now implements prepared rounds, feedback assessment, composable addenda, and planner handoffs. Distributed execution, multi-party authority, and empirical quality/cache evaluation remain integration work; see [TODO.md](TODO.md).

Refine turns private planning documents into a prepared, adaptive preference interview. The participant answers questions about desired behavior, outcomes, and tradeoffs without needing to read the documents. The system converts those answers into planning feedback, revised documents, and questions that require the original planners' knowledge.

Agents are the primary consumers of the resulting documents. A useful output may be the original plan plus a refinement addendum, generally agreed directions, outstanding questions, and later responses. Consolidating everything into one canonical document is optional. The design does not require a central decision ledger: continuity comes from carrying the relevant documents and actual feedback into follow-on work, with clear provenance and explanations of changes.

The objective is few human engagement rounds and no waiting for an LLM during a round. Preparation may use substantial speculative generation. Human attention is the scarce resource we are optimizing around.

## 1. The basic cycle

At the highest level, the workflow is a series of artifact transformations:

```text
1. prepare(context bundle: documents, prior refinement outputs, prior feedback)
      → structured question package for the UI

2. collect(question package, participant response events)
      → feedback file

3. assess(context bundle, question package, feedback file)
      → refinement documents and an assessment:
          enough clarity       → usable output bundle for downstream agents
          participant needed   → another prepared question package
          planner input needed → questions / follow-on work for planners

Repeat 2–3 as needed. Planner replies re-enter the cycle as new evidence
and/or follow-on documents, alongside the earlier context and feedback.
```

Each transformation can be a durable workflow containing multiple activities and model calls. One human round is not one LLM call. Workers can be stateless because all meaningful state travels through persisted, versioned artifacts.

An assessment may produce several artifacts at once: an addendum describing what was learned or agreed, planner questions, and additional participant questions. It need not rewrite the original plan or turn every answer into a formal decision. The workflow must explicitly identify what can proceed independently and what is waiting on another party. Merely producing updated text does not mean refinement is complete.

## 2. Artifacts that cross integration boundaries

| Artifact | Purpose |
| --- | --- |
| **Context bundle** | The documents and feedback supplied to a particular refinement or planning run: original plans, prior refinement outputs, follow-on documents, and relevant responses. A manifest or equivalent description identifies exact artifacts and their roles. New documents can supplement earlier ones; they do not automatically replace them. |
| **Refinement documents** | What the engagement established: preferences, decisions where appropriate, generally agreed directions, assumptions, unanswered questions, and implications for the plan. These can be separate documents or addenda, with references to supporting responses and source material. |
| **Question package** | A versioned question tree or dependency graph, answer options, eligibility rules, topic information, importance, decision links, and provisional coverage criteria. It contains enough material for an engagement without live generation. |
| **Feedback file** | An immutable snapshot of actual responses for a round, including exact question/option versions, typed explanations, uncertainty, indifference, undo/corrections, participant identity, and the document/package revisions involved. |
| **Assessment** | What is sufficiently clear, what remains consequentially uncertain, what changed, and whether the next input is needed from the participant, planners, both, or neither. |
| **Planner request and reply** | A durable exchange containing open questions, relevant preferences, source references, and requested clarification or follow-on work; the reply provides findings, supporting evidence, and new or revised documents. |
| **Refinement result** | A usable bundle for downstream agents: source references plus additions or revisions, what is generally agreed, and any explicitly deferred or delegated matters. It identifies which feedback and planner replies it incorporates; it need not be a consolidated plan. |

Artifacts reference their inputs and related documents. Their relationship should be clear: adds detail, records a preference, answers an open question, challenges an assumption, or revises an earlier position. A document's timestamp alone does not settle a contradiction. Precise artifact and question references support traceability; a universal registry of decision IDs is not required.

The feedback file preserves what the person actually said. Refinement documents express the system's interpretation and cite the relevant responses. A changed interpretation must not overwrite the original response. Generated topic inventories or indexes can help navigation and deduplication, but remain derived aids rather than a mandatory canonical source of truth.

For example, a follow-on planning agent might receive `initial-plan`, `round-one-findings`, `outstanding-questions`, and the supporting feedback, with the instruction: “These are directions we generally agree on. Build on them; if new information changes their suitability, explain the conflict and proposed revision.” The agent's follow-on documents can then become the focus of another Refine run with those earlier materials retained as context.

Optimize these artifacts for reliable agent consumption: explicit scope, evidence, relationships, and unresolved issues. Human-friendly consolidation can be generated when useful, but is not a prerequisite for downstream work. Participant-facing questions and explanations still need to be concise and understandable.

## 3. Prepare an engagement

Preparation extracts the important decisions implicit in the plan, separating the plan's current recommendations from established participant preferences. It identifies plausible alternatives, dependencies, and questions the planners must answer because the local model lacks sufficient context.

The model then explores hypothetical answers and generates conditional follow-ups. Prompt histories form a tree of reusable prefixes: descendants of `docs.A` share that entire parent history, descendants of `docs.A.B` share the longer history, and so on. Cache reuse is an optimization for this preparation work; correctness and recovery must depend on persisted artifacts, not the continued existence of a provider cache.

Preparation may iterate through generation, coverage checks, deduplication, and validation before publishing a package. Hypothetical answers are clearly labeled and never become participant decisions. The final UI package can consolidate equivalent branches into a graph instead of retaining a separate copy of every generated path.

The package supplies enough metadata for local selection:

- The decision addressed, its importance, and what its answer could change.
- Its topic and whether it concerns overall direction, a major tradeoff, or a detail.
- Preconditions and the decisions or evidence on which it depends.
- What counts as clarified, delegated, unresolved, or inapplicable for coverage purposes.

Validation checks references, eligibility, provenance, and whether the questions ask meaningful preferences. An exhausted generation allowance or an empty queue must not masquerade as sufficient clarity.

## 4. Run the UI and produce feedback

The UI loads a published package and saves response events durably. It selects eligible questions locally, activates matching branches, and skips branches ruled out by actual answers. A disconnected client can resume from acknowledged events without keeping a model process alive.

Ordering balances decision importance, useful clarification, and the cost of changing topics. The interview can go several steps deep when follow-ups remain important. It favors continuity when two questions have comparable value, while ensuring important unexplored areas are not indefinitely postponed. Depth alone does not make a question low priority.

Questions have at most three substantive alternatives. Down opens a rejection follow-up. On that follow-up, down means “I don't care,” right allows typing, and the other directions identify a missing option or incorrect framing. These are different kinds of evidence. Repeated indifference can lower a branch's priority; it is not agreement with the plan. Unanticipated text can defer an affected branch while independent topics continue.

The UI presents provisional progress against consequential decisions, rather than progress through an ever-growing question count. The participant can choose **“Use my feedback — come back if important questions remain.”** This closes the engagement immediately and publishes a feedback snapshot for assessment. It does not make them wait for synthesis or claim that synthesis has already finished.

## 5. Assess feedback and choose the next dependency

Assessment reads the feedback alongside prior context, compares preferences with the proposed plan, and produces refinement documents describing what was learned and what remains open. It distinguishes three kinds of unresolved work:

| Missing information | Who should resolve it? |
| --- | --- |
| What the participant wants, or which tradeoff they prefer | The participant, through another prepared engagement if material |
| Whether an approach is feasible, what a system supports, or why the planners chose it | The planners or another source with the relevant context |
| Optional implementation detail within an already delegated boundary | The responsible planner, without requiring another participant engagement |

The local model can produce an addendum or propose revisions grounded in the recorded preferences. Changes requiring knowledge held by the original planning agents must be routed to them instead of being invented locally. A planner can return follow-on design documents, answers to open questions, or a complete revision, depending on what the work requires.

"Enough" is relative to the purpose of this refinement run. A run intended to clarify preferences can finish with generally agreed directions and explicit questions for planners; those outputs start follow-on work. A run claiming to establish a feasible implementation must also resolve its important feasibility questions or identify explicit deferrals. Finishing a useful refinement output does not imply that every downstream planning issue is settled. The participant's engagement can be finished while planner work continues.

Confirmation of preferences does not constitute approval of unseen documents or authorization to execute the plan. Any separate approval or execution process belongs to the integrating system.

## 6. External planner work is a durable pause

When assessment needs planner input, it publishes a request bundle and records that dependency. The workflow can stop consuming worker resources while waiting for a reply. It does not need to keep an HTTP request, UI connection, or LLM conversation running.

The request includes the source revision, important decisions and their rationale, unresolved questions, and what a reply should clarify. Each open question links to the evidence or response that prompted it. The planners retain their own richer context; Refine does not have to reproduce that context to make the handoff useful.

The integration layer delivers the request and later supplies a reply associated with the originating work. The reply may contain follow-on documents, answers, constraints, alternatives, and an explanation of how the new information affects earlier directions. That impact explanation is valuable, but Refine also compares the returned documents with prior refinement outputs and actual feedback; silence about a previous preference is not permission to drop it. Follow-on work may be a continuation of the same workflow or a related workflow supplied with the earlier context.

Independent topics can proceed while a dependency is pending. Questions whose framing depends on the planner's reply should wait. Several planner replies can arrive separately; the workflow records which dependencies each one resolves.

## 7. Resume with memory, not a fresh interview

The next refinement round receives the follow-on documents **alongside prior plans, refinement outputs, and feedback**. Earlier agreements are working context: generally accepted, but revisable when new information warrants it. Preparation compares the new material against that context before generating questions; it does not require a pre-existing normalized decision ledger.

The generation instructions explicitly ask what was already answered, which answers still apply, and what new information changes their applicability. Proposed questions are checked against earlier questions and responses so a paraphrase does not cause the participant to repeat an answer. Any needed index can be generated for this run from the supplied artifacts.

For each affected decision, it identifies one of these outcomes:

- **Still applicable:** retain the answer and suppress equivalent questions.
- **New decision:** ask only if participant input is consequential and not already implied by existing preferences or delegation.
- **Needs reconsideration:** new evidence, scope, or a conflicting response undermines the prior decision. Preserve the old answer, record the reason for reopening, and ask a targeted question.
- **No longer applicable:** retain the history but stop using the decision to constrain an unrelated or removed part of the plan.

Impact can propagate through dependencies. A choice about a widget might affect integration details but leave the desired user outcome intact. Reopen the affected choices, not every decision in the original interview. If equivalence or impact is ambiguous, record that uncertainty instead of silently treating a new question as settled or a settled choice as revoked.

A planner's statement of a technical constraint is evidence to evaluate; it is not a new participant preference. Likewise, one participant's later response must not silently replace another person's decision. Conflicts retain attribution and follow the project's decision authority.

### Example: the selected widget cannot meet a requirement

1. In round one, the participant chooses **XYZ widget** and separately says **offline operation is important**. Both choices and their rationale are preserved.
2. The planners return a new revision explaining that XYZ lacks the necessary offline support, with supporting evidence. They propose alternatives and their tradeoffs.
3. Reconciliation flags the widget choice as needing reconsideration because it conflicts with the offline requirement. The historical choice remains recorded. Offline operation remains the preference unless the participant changes it.
4. The next package contains a focused question, such as: “XYZ cannot provide the offline behavior you wanted. Would you prefer a different widget, narrower offline support, or more time to build an adapter?” Alternatives must be grounded in what the planners say is feasible; unknown feasibility goes back to them first.
5. If the participant chooses another widget, the next refinement addendum explains that this changes the earlier widget choice and cites the new feedback and feasibility finding. If they instead relax offline support, the addendum records that change. Unaffected choices carry forward; the original documents and answers remain available.
6. The planners consume the original material plus the new addendum and incorporate the change into follow-on work. Refine checks alignment and asks further questions only if important gaps remain. A consolidated rewrite is optional.

Reconsideration has an explicit cause and a documented outcome. It can be expressed through linked documents and feedback rather than a ledger state transition. The UI explains the relevant change in ordinary language without requiring the participant to inspect document revisions.

## 8. Fit with stateless durable execution

The durable system owns the execution record: the exact artifact bundle used by each run, pending human/planner dependencies, completed activities, and the next runnable work. Each worker loads an explicit input snapshot, performs a bounded activity, and persists its output before advancing the workflow. This operational bookkeeping does not require the framework to maintain a canonical semantic model of the plan's decisions.

Natural integration hooks are **documents supplied**, **question package ready**, **feedback submitted**, **planner input requested**, **planner reply supplied**, **assessment completed**, and **refinement completed**. These describe lifecycle events, not prescribed endpoints or transports.

The execution design should preserve these properties:

- **Resume from artifacts.** No essential state lives only in process memory, an open connection, or a cache. Checkpoint preparation substeps so a long exploration need not restart from the root.
- **Deduplicate submissions and deliveries.** Repeated answers, round submissions, and planner replies must not create duplicate decisions or engagements.
- **Persist completed model results.** Replaying a completed activity uses its stored output. Reissuing a request after an uncertain failure may produce different text or incur additional usage; it is not inherently an exactly-once operation.
- **Keep lineage explicit when publishing.** Every result identifies the input bundle and feedback snapshot it used. Work based on an older context may remain useful as an addendum or separate branch, but cannot silently claim to incorporate newer feedback. Check applicability before feeding it into subsequent work.
- **Record provenance and usage.** Link documents, decisions, questions, feedback, and planner replies. Track uncached model input, cached input, and output tokens as separate categories (retain provider total input separately) per generation cycle, including known usage from repairs and discarded work. Missing usage remains unknown.
- **Separate waiting from failure.** Waiting for a participant or planner is normal durable workflow state. A provider failure or worker interruption retries or resumes the same work; it does not imply insufficient clarity or require the participant to start over.

The main integration boundary is a context bundle in and refinement artifacts out, with explicit lineage between runs. Agents can consume original documents, findings, open questions, and follow-on addenda together. Continuity means retaining and using what was learned, not forcing the work into one canonical document or decision ledger.

The local prototype also supports rewind by replaying a persisted question package and changing which historical responses are active. This creates a new package revision and invalidates in-flight work; it does not invoke the model. Parallel preparation shares immutable parent histories, warms each parent before sibling fan-out, and waits for all child results before publishing the package.
