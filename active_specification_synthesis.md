# Active Specification Synthesis

## Human-guided possibility-space pruning through adaptive questioning

*Concept note*

## 1. Core goal

Develop an LLM agent capable of transforming an underspecified human objective into a well-defined, actionable plan through a sequence of adaptive, low-complexity questions.

Rather than requiring the human to articulate a complete specification, the agent takes responsibility for generating possible solutions, identifying unresolved decisions, and determining which questions to ask. The human primarily acts as a possibility-space pruner: providing judgments that constrain, redirect, or refine the agent's search.

The intended outcome is a sufficiently formalized plan produced with minimal human cognitive effort, without sacrificing alignment with human intent.

## 2. Motivation

Conventional human--LLM planning interactions place a substantial burden on the human. They must articulate requirements, inspect lengthy proposals, identify omissions, and formulate corrections. This assumes that the human already knows what they want and can express it explicitly.

In practice, people may find it easier to recognize a suitable choice than to generate one. They may also have preferences that only become apparent when presented with a concrete decision.

The proposed architecture exploits this asymmetry by shifting generative and organizational work to the agent while reserving consequential judgments for the human.

The interaction moves from **human-generated specifications** toward **agent-elicited specifications**.

## 3. Core conceptual model

The agent begins with an initial objective and privately generates a provisional plan. This plan is a working hypothesis, not a commitment or a proposal the human must review.

The agent identifies assumptions, ambiguities, alternative approaches, unresolved constraints, and decisions that materially affect the plan. It then presents the human with one targeted question, typically binary or multiple-choice.

Each answer updates the agent's understanding of the objective and modifies the space of viable plans. The agent may eliminate alternatives, revise assumptions, generate new alternatives, or discover previously unrecognized subproblems.

This process repeats until the remaining uncertainty is sufficiently small or inconsequential that further questioning is not justified.

The human need not see the evolving plan during elicitation. The completed plan, its assumptions, and consequential decisions should be available for review before execution.

## 4. A dynamically generated decision tree

The interaction resembles computerized adaptive testing, but the objective is to formalize a plan rather than estimate a person's ability.

Unlike a conventional decision tree, neither the questions nor the branches need to be defined in advance. The agent generates them dynamically from its current understanding of the problem.

``` mermaid
flowchart TD
    A[Initial human objective] --> B[Generate private provisional plan and alternatives]
    B --> C[Identify consequential uncertainty]
    C --> D{Further human input worthwhile?}
    D -->|Yes| E[Generate targeted question]
    E --> F[Human selects an answer]
    F --> G[Update constraints and preferences]
    G --> H[Prune, revise or expand candidate plans]
    H --> C
    D -->|No| I[Synthesize plan and expose assumptions]
    I --> J[Human review before execution]
```

The decision tree is therefore an emergent representation of the interaction rather than a static questionnaire. Only the relevant portion of the tree needs to be generated.

## 5. The human as a possibility-space pruner

The agent is responsible for exploring what could be done. The human is responsible for resolving decisions that require their knowledge, preferences, authority, or judgment.

A human response may serve several functions:

-   Eliminate an incompatible class of solutions.
-   Establish a hard requirement or prohibition.
-   Express a preference between competing outcomes.
-   Supply missing factual information.
-   Delegate a decision to the agent.
-   Reveal that the current framing is incomplete or incorrect.

Pruning is not necessarily monotonic. An answer may expand the search space by revealing an overlooked objective or an entirely new approach. The human is therefore both a source of constraints and a mechanism for correcting the agent's model of the problem.

## 6. Question selection

The agent should not attempt to resolve every uncertainty. It should prioritize uncertainties whose resolution is likely to materially improve the final plan.

Useful questions tend to have high downstream impact, low cognitive cost, clear alternatives, and answers that the human is uniquely positioned to provide.

For example, rather than asking a stakeholder to design a reporting system, the agent might ask whether the primary objective is reducing manual work or improving access to information. The answer determines which technical and organizational decisions become relevant next.

Questions should generally support responses such as:

-   Yes / No
-   Select one of several meaningful alternatives
-   No preference --- delegate to the agent
-   Unsure / insufficient information
-   None of these / revise the framing

Options should be neutrally framed, with enough context to understand meaningful tradeoffs. The agent should avoid forcing choices between alternatives that are not mutually exclusive.

## 7. Formal interpretation

Let `P` denote the space of possible plans, `C_t` the constraints acquired by iteration `t`, and `b_t` the agent's current belief about which plans are appropriate.

A question produces an answer that updates this belief and potentially changes the feasible plan space.

One possible question-selection objective is:

$$
q^* = \arg\max_q \left[\operatorname{EVSI}(q)-\lambda c(q)\right]
$$

Here, `EVSI` is the expected value of sample information: the expected improvement in planning utility from obtaining an answer. `c(q)` is the cost of asking the question, including human effort, time, and interaction friction. The parameter `lambda` controls the tradeoff.

This is preferable in principle to maximizing information gain alone, because eliminating uncertainty is not inherently valuable if it does not affect the resulting plan.

An initial implementation need not compute calibrated probabilities or exact utilities. An LLM can approximate question value using explicit criteria such as downstream impact, uncertainty, reversibility, and human effort. Such scores should be treated as heuristics rather than validated probability estimates.

## 8. Proposed agent state

The agent should maintain an explicit working state separate from the conversational interface.

  State component        Purpose
  ---------------------- -----------------------------------------------------
  Objective              Current interpretation of the desired outcome
  Provisional plan       Best current working solution
  Alternatives           Plausible competing approaches
  Hard constraints       Requirements that viable plans must satisfy
  Soft preferences       Desirable properties and tradeoffs
  Assumptions            Unconfirmed beliefs used in planning
  Unresolved decisions   Questions that may affect the plan
  Dependencies           Relationships between decisions and plan components
  Decision history       Human answers, delegated choices, and revisions

Separating confirmed requirements from agent assumptions is essential. The system should preserve provenance so that decisions can be traced, revisited, or reversed.

## 9. Stopping criteria and output

The interaction should stop when the agent has a feasible plan, consequential ambiguities have been resolved or explicitly accepted, and the expected benefit of further questioning no longer justifies its cost.

The objective is not necessarily to identify a unique plan. Multiple acceptable plans may remain, and the agent can choose among them where discretion has been delegated.

The resulting artifact should contain the objective, scope, requirements, constraints, selected approach, actionable steps, dependencies, acceptance criteria, unresolved risks, and relevant assumptions. Its level of detail should match the intended use.

Planning completion does not itself authorize execution. Consequential or irreversible actions require appropriate review and authorization.

## 10. Relationship to prior art

The concept draws on several established research traditions:

  ----------------------------------------------------------------------------------------------------------------------
  Research tradition                            Relevant mechanism
  --------------------------------------------- ------------------------------------------------------------------------
  Active preference elicitation                 Selectively query humans about preferences relevant to decisions

  Mixed-initiative planning                     Allocate planning responsibilities between humans and machines

  Active constraint acquisition (e.g., QUACQ)   Learn constraints through targeted membership queries

  Computerized adaptive testing                 Choose subsequent questions based on an evolving latent-state estimate

  Generalized binary search                     Reduce a hypothesis space through informative queries

  Bayesian decision theory                      Prioritize questions by their expected decision value

  Requirements elicitation                      Discover and formalize stakeholder needs

  Counterexample-guided synthesis               Refine candidate solutions using corrective feedback
  ----------------------------------------------------------------------------------------------------------------------

The proposed synthesis emphasizes an open-ended, generative plan space, a private provisional plan, dynamically constructed questions, and low-complexity human decisions. These are design emphases, not established claims of novelty. A dedicated literature review would be required to determine whether the complete architecture has already been implemented.

## 11. Principal risks

The most significant risk is premature convergence around the agent's initial proposal. If the agent only asks questions consistent with its first interpretation, the human may never encounter better alternatives.

Other risks include leading questions, false dichotomies, inconsistent answers, overconfident assumptions, excessive questioning, and mistaking a delegated choice for an explicit human preference.

Mitigations include maintaining competing hypotheses, periodically reconsidering the problem framing, offering rejection and delegation options, preserving decision provenance, allowing revisions, and exposing the final plan for review.

The hidden provisional plan is intended to reduce cognitive load and anchoring, not to conceal material consequences from the human.

## 12. Research hypothesis and evaluation

**Hypothesis:** Human intent can be formalized more efficiently through adaptively selected, low-complexity decisions over an agent-generated solution space than through direct specification or iterative review of complete plans.

This hypothesis can be evaluated against static questionnaires, conventional open-ended LLM clarification, upfront requirements gathering, and full-plan critique.

Relevant metrics include human time, number of questions, perceived cognitive effort, specification completeness, preference alignment, final plan quality, downstream rework, and the frequency with which important alternatives are missed.

A useful initial experiment would compare these approaches on identical underspecified planning tasks using independent evaluation of the resulting specifications and plans.

## 13. Minimum viable implementation

An initial prototype could use a single LLM with a structured state representation and a repeated planning loop:

1.  Generate a provisional plan and several competing approaches.
2.  Extract assumptions and consequential unresolved decisions.
3.  Generate candidate questions and rank their expected usefulness.
4.  Present the highest-value question to the human.
5.  Update the structured state and regenerate affected plan components.
6.  Check whether further elicitation is worthwhile.
7.  Produce a reviewable specification and plan when the stopping condition is met.

More advanced implementations could separate planning, question generation, question evaluation, and consistency checking into specialized components. These are implementation options rather than prerequisites of the concept.

## 14. Central principle

The human should not have to know how to specify the solution in order to obtain a solution that reflects their intent.

The agent generates possibilities. The human supplies consequential judgments. The agent uses those judgments to progressively discover and formalize what needs to be done.
