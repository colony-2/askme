# Design

## Approach

- **JobDB** stores a server-owned, nullable `archivedAt` separate from `state`. Archive and unarchive change the marker and advance the revision and `updatedAt`. Repeating the same action with the current revision is a no-op. A retired cell cannot be archived or unarchived; a successful retirement clears the marker atomically and retains its existing busy-cell checks.
- **JobDB’s agreed delivery** covers toy, SQLite, core and remote HTTP, with SQLite format 16 via the existing explicit `jobdb sqlite check-migrate` and `jobdb sqlite migrate` path. Existing cells start unarchived without changing their records or lifecycle state. The format-15-to-16 upgrade does not rerun historical conversions.
- **Separate downstream proposals**: pgjobdb would apply the same semantics in PostgreSQL. Migrate installed-project and other format 14 stores without rerunning the historical crash-budget conversion; rebuild budgets only below format 14 and read stored budgets in reports from format 14 onward. c2j would add Go helpers and admin CLI commands and publish optional capability forwarding through `jobdbschema.WorkflowEngine.Registry`. Cortex would pin that adapter, wire it through `NewRemoteServer` → `NewServer`, and add the Archived view. A JobDB update alone does not expose mutations through the wrapper; missing capability must not break registry reads.
- **Root** has accepted the JobDB-only agreement. Start JobDB delivery in Implementation, not Preparation. After the verified JobDB pin is available, negotiate pgjobdb and c2j adoption; Cortex then consumes the published c2j adapter and verifies against the upgraded backend candidate. Those three owner agreements are pending. A human will handle deployment separately.

The remaining Preparation decision concerns the review list, not these interfaces. The Recipes owner confirmed that pinned Adaptive3 revision `f49486566d47901e8654715ad1a5ef8650a97b7b` replaces both supplied and reused labels for negotiation attachments (`recipes/adaptive3/tools.yaml:105`) and that the review API offers no metadata edit (`c2j/pkg/input/management.go:69`). The [1P](one-pager.md) distinguishes the accepted agreement from the later advice without changing either record. Use those links instead of the generated labels only if the reviewer approves. Then request delivery from `jobdb` on thread `19a3b77ab9194198af625de0d878759b` in Implementation. Do not repeat the Preparation delivery request: the recipe remaps it to negotiation (`recipes/adaptive3/lifecycle.yaml:161`). A recipe fix is separate work.

## Affected interfaces

The JobDB interfaces and source handoff follow the [accepted JobDB agreement](negotiations/19a3b77ab9194198af625de0d878759b/report.md). Downstream interfaces are proposals for separate owner agreements.

| Interface | What callers observe |
| --- | --- |
| JobDB Go | Optional `ArchiveCell` and `UnarchiveCell` capability takes tenant, immutable cell ID and revision; no new mandatory methods on `CellRuntime` or `WorkflowRuntime`. No simulated writes on unsupported implementations. |
| JobDB REST | Add `POST /v1/tenants/{tenantId}/cells/{cellId}/archive` and `POST /v1/projects/{projectId}/cells/{cellId}/archive`, each with a matching `/unarchive` action. Register the actions in the existing project wire mapping and regenerate the REST bindings. Both families require trusted caller scope, `cells.get`, `cells.update`, and strong `If-Match`; missing, malformed and stale preconditions yield 428, 400 and 412 respectively. Success returns the cell and ETag. JSON omits `archivedAt` when unset. |
| Registry listing | Optional `Archived *bool` in Go and `archived=true\|false` on both tenant and project list routes. The project adapter preserves absent, true and false query values. Omission preserves existing list behavior. Keep lifecycle filters and defaults, filter before paging, and bind the archive selection to the authorized cursor. Only the proposed Cortex Cells view opts in by default. |
| JobDB CLI | `jobdb cell archive CELL_ID` and `jobdb cell unarchive CELL_ID` use the existing project client and the existing project, URL and bearer-token conventions. Scripts can pass `--revision REV` with the opaque revision they already observed; the command then does not fetch a replacement. Without the flag, the command reads the cell once by ID. Either way, it sends the unchanged revision as a strong `If-Match`. On 412, report a stale revision, exit nonzero, and never re-read or retry the mutation. |
| c2j Go and CLI (separate owner agreement pending) | `c2j cell archive NAME` and `c2j cell unarchive NAME` and their Go helpers resolve a name or alias to ID plus observed revision. `c2j cell list` can opt into the archive filter; default listings and `--dependencies` do not change. No worker or child broker mutation path. |
| Browser → Cortex → JobDB | Send the displayed opaque `revision` in the Cortex action’s JSON body. Cortex validates it and sends that same revision as a strong `If-Match` to JobDB. Never replace it with a newer revision. Existing cross-origin `POST` and `Content-Type: application/json` support suffice; do not expand CORS or require browser access to the ETag response header. |

**Source delivery and live authority are separate.** The [Cortex advice](cortex-authority.md) found no evidence identifying the intended instance, operator, or scoped browser-to-JobDB path. It did not find that a suitable path is absent. For code delivery, keep trusted caller scope mandatory for writes and verify it with a scoped test configuration through the production constructor, including denial when authority is missing or insufficient. The email cookie and unrestricted fixture grant are not authorization. Do not add a new identity system, identify an operator as a source prerequisite, or deploy or enable writes on a live instance. Document the upgrade and dependency order for the human who will deploy later.

## JobDB source handoff

After candidate verification and approval, the normal C2 recipe owns Git publication; no separate publish hook, binary release, or deployment is required. In a checkout of the actual published commit, run `python3 -B scripts/verify-published-module.py FULL_PUBLISHED_HASH module-consumption.md` as documented in `.c2/recipes/hooks/build/README.md`. The helper resolves and downloads that exact commit from a fresh external Go consumer with `GOWORK=off`, an empty module cache and no replacements. It verifies the Git origin, resolved version and checksums, then runs public consumer checks. Give Root, pgjobdb and c2j the full commit, resolved tag or Go pseudo-version, verification result and receipt, shared conformance entry point, and SQLite upgrade notes. A failed or skipped fetch or consumer check is not a verified handoff.

## Tradeoffs

| Choice | Alternative and reason |
| --- | --- |
| Visibility marker, not retirement or an admission gate | Reusing `RETIRED` or blocking new work would change execution behavior. A separate marker is reversible while preserving history and identity. |
| Optional capability and explicit list filter | Extending the existing core interfaces or hiding cells from every list would break existing implementations or discovery. Cortex opts in only for the requested management view. |
| Pass the observed revision through JSON | A browser `If-Match` would require a CORS change; a fresh server-side lookup would hide stale writes. JSON preserves the exact revision without changing the browser header policy. |
| Keep Cortex writes unavailable without trusted scope | A permissive default would expose cell mutations. Candidate tests prove the scoped code works; they do not prove a future deployment is configured correctly. |
| Separate the archive upgrade from historical crash-budget conversion | A format bump alone can reset recorded budgets and alter lease eligibility. Keep the historical cutoff at 14 and prove preservation on authentic fixtures. |

## Cortex Cells page

The existing state selector becomes **View**. **Active** lists active, not-archived cells; **Archived** lists all visible archived cells, across pages; **Retired** works as before; **All** includes all three groups. The sketches use example data. Name or alias search, pagination, Refresh, and Create cell remain available.

```text
Cells                                               [ Create cell ]
Registered cells in this tenant
[ Exact name or alias         ]  [ View: Active ▾ ]     [ Refresh ]

Cell          Status    Repository        Jobs                   Actions
payments      Active    …/payments        Jobs for this cell     [ Archive ]
web           Active    …/web             Jobs for this cell     [ Archive ]
                                                              [ Next cells ]

Archive payments?
This hides payments from the Active view. Jobs and schedules keep working.
You can unarchive it from the Archived view.
                                             [ Cancel ]  [ Archive cell ]
```

```text
Cells                                               [ Create cell ]
[ Exact name or alias         ]  [ View: Archived ▾ ]   [ Refresh ]

Cell          Status    Repository        Jobs                   Actions
legacy-web    Archived  …/legacy-web      Jobs for this cell     [ Unarchive ]
payments      Archived  …/payments        Jobs for this cell     [ Unarchive ]
                                                              [ Next cells ]
```

On compact screens, keep the same View control and put Jobs and Archive/Unarchive on the existing cell card; do not require a hover menu. Disable the row action while its request is pending. On success, announce the result and reload the first page of the current view, preserving the name filter, as the changed row may no longer belong in the view. In All, show its new status and action. If Archived is empty, say so rather than inviting the operator to create a cell. Keep permission and stale-revision errors visible; on stale revision, require an explicit refresh and another action. Neither action appears on retired rows.

## Source evidence inspected

The Root checkout owns routing, not these implementations (`PURPOSE.md`). A read-only probe of the installed CLI showed that `c2j cell --help` offered `add`, `create`, and `list`, and `c2j cells --help` accepted `ACTIVE`, `RETIRED`, and `ALL`. No mutation was attempted. The registered owners’ source snapshots inspected for this plan were:

| Cell and revision | Where to start |
| --- | --- |
| `jobdb` `554937b` | `pkg/jobdb/cells.go`, `pkg/jobdb/runtime/cellstate/state.go`, `pkg/jobdb/runtime/sqlite/schema.go`, `pkg/jobdb/runtime/remote/cells.go`, `pkg/jobdb/cli/cells.go`, `openapi/jobdb-runtime.yaml`. The live contract uses `/retire`; the tenant cells spec’s `:retire` spelling is not an implementation template. |
| `pgjobdb` `794a897` | `pkg/pgjobdb/cells.go`, `pkg/pgjobdb/pgjobdb.sql`, `pkg/pgjobdb/runtime/internal/runtimeadapter/cells.go`, `pkg/pgjobdb/installer/conversion.go:190`, `:243` and `:524`. Mutations already serialize in the tenant transaction; project gating and crash-budget branches currently depend on the current format. |
| `c2j` `2baaf0c` | `cmd/c2j/internal/cmd/cell.go`, `cmd/c2j/internal/cmd/cells.go`, `pkg/cellref/context.go`, `pkg/jobdbschema/schema.go:1519`. Lookup already includes aliases; the workflow adapter does not automatically expose new registry methods. |
| `cortex` `0c4aebc` | `server/internal/cortex/runtime.go:18`, `server/internal/cortex/server.go:37`, `server/internal/cortex/server.go:185`, `server/internal/testjobdb/access.go:12`, `README.md:302`, `docs/Cortex-Cell-Registry-Upgrade-Plan.md:18`, and `web/app/src/components/CellsList.tsx`. The README distinguishes the email cookie from authentication; the fixture grant says production access is deployment-managed. No target deployment authority path or operator was verified. |
