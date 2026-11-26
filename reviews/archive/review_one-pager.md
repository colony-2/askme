# 1P: Reversible cell archiving

The Recipes owner confirmed that the attachment list cannot be relabeled in place without changing the pinned review or job state. The four links below identify the records unambiguously; the generated list labels will stay as they are. **Review decision: May we use these links as the index to the records and move to Implementation, starting with JobDB?** The accepted agreement, four-cell scope, delivery order, and checks are unchanged. No implementation, candidate tests, or publication have started.

[Design](design.md) · [Tests](acceptance.md)

- [JobDB archive delivery agreement](negotiations/19a3b77ab9194198af625de0d878759b/report.md) — The agreed JobDB scope, candidate checks, and publication handoff.
- [JobDB offer and Root acceptance](negotiations/19a3b77ab9194198af625de0d878759b/transcript.md) — The exact offer and acceptance.
- [Advice on JobDB delivery routing](negotiations/38a859af5ef546b7a6e2b55fe4303e98/report.md) — Why the later delivery request did not start implementation. This was advice, not another agreement.
- [JobDB delivery request and advice reply](negotiations/38a859af5ef546b7a6e2b55fe4303e98/transcript.md) — The exact exchange about delivery routing and generated labels.

The requester clarified that all four cells should deliver code, including Cortex. In the human response recorded in scope question `3McNPTxBCmYaBphu2LNJTLf2lvE` (submission `bad326a4-ad0f-4ec0-918d-a60c08ab98ba`), they wrote: “do the code changes in the right order in the appropriate cells. afterwards, a human will manually deploy in the appropriate order.” This supersedes the proposed Cortex deferral. No live deployment, target identification, or live authority proof is required for source delivery.

## Problem Description

Operators need to put cells they no longer use regularly out of sight without losing the links, history, or ability to use them again. Today the registry offers active and retired views. Retirement is permanent, rejects cells with unfinished work, and prevents new work; it is not a way to tidy the cell list. Neither CLI offers archive or unarchive, and Cortex has no archive action. Recommend a separate, reversible archive marker, with an Archived view and an Unarchive action on Cortex’s Cells page.

## Non Goals

- Do not pause, cancel, drain, or block jobs, goals, submissions, leases, restarts, or scheduled work; do not change job and goal pickers or direct cell links.
- Do not delete cells, release their names or aliases, change repositories, or make retirement reversible. No bulk action or job-scoped archive authority.
- Do not build a new authentication system, add blanket write access, or treat the Cortex email cookie as authentication. Keep safe defaults: where trusted caller authority is not supplied, the actions remain unavailable.
- Do not modify the Root repository, deploy services, migrate live data, or enable live writes. Delivery means source changes, candidate verification, and dependency publication in the owning cells. A human handles deployment separately.
- Do not change the Adaptive3 recipe as part of the archive feature. Any recipe fix is separate work with its own approval.

## What we are planning to do

| Cell | Core code | Tests | Docs |
| --- | --- | --- | --- |
| `root` | none | none | small |
| `jobdb` | large | large | medium |
| `pgjobdb` | medium | large | medium |
| `c2j` | medium | medium | small |
| `cortex` | medium | medium | small |

- **JobDB (agreed; awaiting Implementation)** implements the shared optional archive API, both tenant and project REST transports, revision-guarded CLI, opt-in filtering, and SQLite format 16. It verifies the exact recipe-published commit in a fresh Go module and hands downstream owners its full SHA, resolved version, verification receipt, conformance entry point, and upgrade notes. No binary release or deployment.
- **pgjobdb** would consume the published JobDB pin and persist the marker in PostgreSQL. Its archive-only upgrade from format 14 must keep crash budgets and job eligibility unchanged.
- **c2j** would consume the same pin, expose archive and unarchive through its Go API and CLI, and publish optional capability forwarding through the workflow adapter used by Cortex.
- **Cortex** would consume the published c2j adapter, add the paginated Archived view and row actions, and check scoped success and denial against the upgraded backend candidate. It would forward the observed revision to JobDB as `If-Match`.
- **Root** requests delivery from JobDB on its accepted thread in Implementation, then uses the verified pin to coordinate pgjobdb and c2j adoption. Cortex consumes the published c2j adapter. The earlier [Cortex advice](cortex-authority.md) is deployment context, not an agreement or a source blocker.

The accepted JobDB agreement requires the full `.c2/recipes/hooks/build/verify.yaml` candidate hook and, after publication, `python3 -B scripts/verify-published-module.py FULL_PUBLISHED_HASH module-consumption.md` from the exact published checkout. See [Tests](acceptance.md) for the agreed checks and downstream candidates.

## Compat/Upgrade

Existing listings and operational lookups keep their results unless a caller requests an archive filter; Cortex’s default Cells view opts in to hiding archived cells. Existing SQLite and PostgreSQL installations need the documented storage upgrade before running the new runtime. Existing cells retain their active or retired state and start unarchived. Keep the supported cross-origin browser configuration; no new browser request header is required.

## Key challenges/design questions & answers

| Question | Answer |
| --- | --- |
| Does archive stop new or existing work? | No. Make it a visibility marker only. Operators can clean up the list even when a cell has unfinished work, and a scheduled or named submission behaves exactly as before. If archive is supposed to block work, approve that explicitly before implementation. |
| How does archive relate to retirement? | An active cell can be archived and unarchived. A retired cell cannot be restored by either action. If an archived cell is later retired through the existing operation, retirement still checks for unfinished work and clears the archive marker in the same change. |
| How can Cortex deliver without deploying? | Implement and verify the actions through the real constructor on a disposable candidate with appropriately scoped authority. With no trusted caller scope, fail closed. The actual target and its authority path remain unverified and are not source acceptance requirements. |
| What if two people edit the same cell? | Require the current revision for both actions. Cortex’s server sends that revision to JobDB without replacing it with a newer one. Ask the operator to reload on a conflict; do not silently retry a stale write. |
| How do we keep callers and jobs working during the upgrade? | Add an optional archive capability and filter, preserve old list behavior, and test both storage upgrades. In PostgreSQL, keep the historical crash-budget conversion and report cutoff fixed at format 14, not the current format number. |
