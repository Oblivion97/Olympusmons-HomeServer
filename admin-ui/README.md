# Olympus Mons — Admin UI (`admin-ui/`)

Owner: **A6 Admin UX / Product Engineer** · Task: **SPR1-A6-01** · Milestone: **M3 admin
foundation (scaffold, software track)** · Brief: delivered inline by A0 (see report note) ·
Architecture: `docs/OLYMPUS_MONs_ARCHITECTURE.md` §6, §7.3–7.9, §12, §13 · ADR-0001 §4.

> **Status: READ-ONLY SCAFFOLD — mock data only.** No destructive action exists anywhere in
> this codebase; every mutation is a *visible, disabled stub* labelled "Not available in
> scaffold". No live network calls are made: the UI consumes a mock adapter seeded from
> contract-shaped synthetic fixtures. The real fetch transport exists as an interface with a
> configurable base URL (`api/adapters/http.ts`) and is **not wired into the UI**. Nothing
> here reflects a running server; the Phase 5 API task must reconcile or amend
> `api/CONTRACT.md`.

---

## 1. Contents

| Path | Purpose |
|---|---|
| `api/types.ts` | Contract-mirrored TypeScript types — every type cites its published source contract |
| `api/guards.ts` | Runtime shape guards (fail closed on contract drift, like the platform's guards) |
| `api/errors.ts` | `ApiProblem` — typed error carrier mirroring contract exception names |
| `api/client.ts` | Typed read-only client + `ENDPOINTS` map + `AdminTransport` boundary |
| `api/adapters/mock.ts` | The ONLY transport the UI uses — routes endpoints onto fixtures |
| `api/adapters/fixtures.ts` | Synthetic, contract-shaped fixtures (5 volume states incl. `unavailable`/`eject_pending`, files, decisions, alerts, policies) |
| `api/adapters/http.ts` | Real fetch adapter — interface-only, injectable fetch, configurable base URL |
| `api/CONTRACT.md` | Draft admin-API contract (pre-API-spec; Phase 5 must reconcile/amend) |
| `src/App.svelte` | Shell: skip link, nav, main landmark, read-only banner |
| `src/views/*.svelte` | Seven read-only views (§4 below) |
| `src/lib/components/` | `StateChip`, `CapacityBar`, `DisabledAction`, `Notice` |
| `src/lib/format.ts` | Byte/ratio/timestamp formatting (IEC units, UTC timestamps) |
| `tests/` | 51 vitest tests: contract round-trips, adapter behavior, HTTP adapter with injected fetch, view render smoke tests |

## 2. Framework decision (ADR-0001 §4 leaves this to A6)

**Chosen: Svelte 5 + TypeScript (strict) + Vite (rolldown-vite) + Vitest.**

Rationale:

1. **Smallest shipped runtime.** Svelte compiles components to direct DOM operations at
   build time — no virtual-DOM diffing runtime ships to the browser. The production build is
   **124.6 kB raw / 39.5 kB gzip** (JS+CSS+HTML, unminified-size sanity below), which suits a
   statically hosted Pi UI. Preact would be comparable in bytes but brings a JSX/hooks
   programming model and no scoped styles; Vue ships a larger reactive runtime. For a
   form-heavy, table-heavy read-only console, Svelte's single-file components (markup + scoped
   CSS + TS in one file) keep each view auditable at a glance.
2. **Reactivity without a state library.** Runes (`$state`, `$derived`, `$props`) cover the
   loading/error/ready states per view with zero extra dependencies.
3. **First-class TS.** `svelte-check` type-checks `.svelte` and `.ts` together against one
   strict `tsconfig` (`strict`, `noUncheckedIndexedAccess`, `noImplicitOverride`) — 0 errors
   (§7 evidence).
4. **Accessibility is structural.** Svelte emits accessible markup warnings at compile time
   and stays close to plain HTML, which the accessibility baseline (§6) builds on.

Rejected alternatives: **React/Preact** (heavier runtime or hooks-model overhead; JSX splits
markup/styles/types across files — more surface to review for a safety-critical console);
**Vue** (fine, but larger runtime than needed); **plain Web Components** (no TS-first
ergonomics, more boilerplate per view); **Next/Nuxt or any SSR framework** (rejected: the Pi
serves static files; no Node server on the target, §8).

### Sandbox-mandated toolchain adjustments (recorded per SPR0 §8.6 style)

The DSH development sandbox forbids Node→child-process pipes (`child_process.spawn`/
`exec` with `stdio: 'pipe'` fails with `EPERM`; `stdio: 'ignore'`/`'inherit'` and
`worker_threads` work). Three consequences, all recorded in `pnpm-workspace.yaml` and
`package.json`:

1. **`vite` → `rolldown-vite`** (pnpm override): stock Vite runs esbuild as a spawned child
   service over piped stdio, which cannot start in this sandbox. rolldown-vite performs all
   transforms in-process via native NAPI modules (oxc/rolldown). Same CLI and config surface.
   ⚠️ Note: `vite-plugin-svelte` 6.2.4 prints an *experimental-support* warning for this
   pairing at build time (vite-plugin-svelte#1143) — it builds and tests green here, but the
   Phase 5 task should re-evaluate (plain `vite@^8` may carry rolldown natively by then,
   which would remove the override).
2. **`--configLoader native`** on all vite/vitest invocations: the default config *bundling*
   step resolves imports through a Windows-only `net use` probe (piped spawn → `EPERM`). The
   native loader imports `vite.config.ts` directly (Node 24 strips TS types natively), so
   neither esbuild nor the probe is ever used.
3. **`esbuild: false` in `allowBuilds`** (and `nodeLinker: hoisted`): esbuild's postinstall
   is only a startup-time optimization (the platform binary ships as
   `@esbuild/win32-x64`), and in this sandbox it would fail anyway (piped spawn). esbuild is
   not part of the resolved graph under rolldown-vite. Hoisted linker avoids Windows junction
   resolution issues observed with the bundled Node's ESM resolver.

`svelte.config.js` uses **no `vitePreprocess`**: Svelte 5 strips `<script lang="ts">` types
natively; markup expressions in this codebase are plain JS. This also removes the
vitePreprocess → esbuild dependency.

## 3. Canonical runtime and verified commands (SPR0 finding §8.6)

Canonical UI toolchain (bundled DSH runtime):

| Tool | Version | Path |
|---|---|---|
| Node.js | **v24.21.0** | `C:\Users\mahmudu.hasan\.dsh\dsh-runtimes\dsh-primary-runtime\dependencies\node\bin\node.exe` |
| pnpm | **11.28.5** | `C:\Users\mahmudu.hasan\.dsh\dsh-runtimes\dsh-primary-runtime\dependencies\pnpm\bin\pnpm.mjs` |

Invocation form: `<node.exe> <pnpm.mjs> <args>` (pnpm runs as a script of the bundled Node).

> ⚠️ PATH note: this host also has a system Node (`C:\Program Files\nodejs\node.exe`,
> v24.19.0). pnpm's script runner uses the PATH Node for child scripts; prepend the bundled
> node's bin directory when running `pnpm run …` so the whole toolchain stays on v24.21.0.

**Commands (from `admin-ui/`), all exit 0 under the bundled runtime (2026-12-20):**

```
> node.exe pnpm.mjs install          → Done in 345ms (already up to date) … EXIT 0
> node.exe pnpm.mjs run build        → rolldown-vite v7.3.1 … ✓ 142 modules transformed.
                                        dist/index.html 0.48 kB │ dist/assets/index-*.css 11.84 kB │
                                        dist/assets/index-*.js 124.63 kB │ gzip: 39.54 kB
                                        ✓ built in 247ms … EXIT 0
> node.exe pnpm.mjs run test         → RUN v4.1.12 …
                                        ✓ tests/api/contract-roundtrip.test.ts (27 tests)
                                        ✓ tests/api/client.test.ts (10 tests)
                                        ✓ tests/views/views-smoke.test.ts (14 tests)
                                        Test Files 3 passed (3) · Tests 51 passed (51) … EXIT 0
> node.exe pnpm.mjs run check        → svelte-check found 0 errors and 0 warnings … EXIT 0
```

Full verbatim transcripts are recorded in `docs/evidence/20261220-SPR1-A6-01-node-pnpm.log`
(bytes emitted by the run, including the `vite-plugin-svelte` experimental-support warning
noted in §2). Note: `svelte-check` prints a non-fatal "failed to load config" line — its own
config loader hits the same sandbox boundary described in §2 — then falls back to the passed
`--tsconfig` and completes with 0 errors (the tsconfig is the operative configuration).

## 4. Views (read-only; ARCHITECTURE §13 command center mapping)

| View | §13 section | What it renders | Scaffold honesty notes |
|---|---|---|---|
| Volumes & drives | §13 #3 | All five registry states (one fixture each: `registered`, `unavailable`, `pending`, `eject_pending`, `unregistered`), state-machine legend with the nine legal transitions, capacity bar + threshold level + `ThresholdBehaviors` matrix, allocation summary (media/backup/reserve/unallocated), mount-guard refusals, audit trail | `/dev` hints labelled "runtime hint, not identity"; unknown capacity/inodes shown as unknown; guard refusals quoted verbatim ("never fall back to the root filesystem") |
| Storage Explorer | §13 #4 | §7.6 file→drive lookup table (file, path, drive, volume identity, mount, ownership, size, active refs, verified-at); coverage banner | Matches mock inventory only; coverage state rendered `unknown` until the real indexer exists (§7.7); "a path alone never proves location" note |
| Admission status | §13 #8 | Active policy (§9.4 conservative caps + benchmark-evidence gate), recent decisions with outcome chips, machine-readable reasons, §9.2-ordered actions, alternative offer, retry advisability, evidence-quality banner | Decisions are mock; incomplete snapshots (unknown/degraded readings) always flagged — never rendered as clean allows |
| Alerts | §13 #9 | Severity-chipped feed (`aria-live` region) mirroring the §12 notification list; acknowledgement state | Acknowledge button disabled with visible scaffold reason |
| Backup status | §13 #7 | Per-user quota bar, freshness state (`fresh`/`stale`), folder versioning summaries ("keep forever" fail-closed defaults), bidirectional-deletion default off, retention policy with approval attribution | Pruning is R3 — never offered, not even as a stub; "restore own files from `.stversions` / grant-only admin recovery" guidance shown |
| Media status | §13 #6 | Seven authored services with pinned images + loopback ports, `not_deployed` runtime state, mock download queue, last throttling plan with §9.3 ranks | "Nothing is deployed (authoring only)" banner; plans labelled display-only |
| Roles & visibility | §6 | Six roles with exact per-domain capability sets, grant-gated cross-user capabilities, example grants (one active, one revoked-inert), per-surface capability checks as placeholder table | Placeholder notes marked as open questions (identity Q1/Q2/Q3), not decisions |

**Global UX rules honored (A6 role "Must not" list):** no success state before backend
confirmation (nothing mutates); uncertainty and missing telemetry are always visible
(`null` → "unknown", degraded banners); no destructive action exists (not even with
confirmation — that is the *next* task's impact-preview + confirmation work); private backup
filenames appear only in owner-scoped fixture rows and the Roles view states the §6 rule
that no role may browse another user's private data without an explicit audited grant.

## 5. Contract-assumptions table (every UI type → source contract)

The complete per-type mapping with citations lives in **`api/CONTRACT.md` §2** (the
authoritative table). Summary of source coverage:

| UI type(s) | Source contract |
|---|---|
| `VolumeRecord`, `VolumeState`, `VOLUME_TRANSITIONS` | `storage/registry.py` v1 DDL + `VolumeRecord` + `TRANSITIONS` (storage/README.md §4) |
| `AllocationSummary`, `AllocationDomain` | `storage/allocation.py` (storage/README.md §5) |
| `ThresholdLevel`, `ThresholdBehaviors`, `ThresholdDecisionView`, `THRESHOLD_BEHAVIORS_BY_LEVEL` | `storage/thresholds.py` (storage/README.md §6; ARCH §7.4) |
| `MountSafetyDecisionView`, `MountSafetyReason` | `storage/mount_guard.py` (storage/README.md §7) |
| `ScanKind`, `ScanClassificationView`, `DiscoveredVolumeView`, `VolumeIdentityView` | `storage/discovery.py`, `storage/identity.py` (storage/README.md §2–3) |
| `AuditEvent`, `AuditCategory` | `audit_events` DDL (storage/README.md §4, §7) |
| `RoleId`, capability id lists, `RoleView` | `identity/model.py` (identity/README.md §3–4) |
| `BackupAccessGrantView`, grant-gated capabilities | `identity/grants.py` (identity/README.md §6) |
| `AdmissionOutcome`, `ProtectionAction`, `Reason`, `AlternativeOption`, `Decision` | `monitoring/decision.py` (monitoring/README.md) |
| `WorkloadClass`, priority order, `AdmissionPolicyView` | `monitoring/policy.py` (monitoring/README.md; §9.3, §9.4) |
| `MetricStatus`, `ReadingView`, snapshot fields | `monitoring/readings.py`, `monitoring/snapshot.py` |
| `VersioningType`, `FolderPolicyView`, `UserBackupPolicyView`, `RetentionPolicyView` | `backup/policy.py` (backup/README.md §5, §7) |
| `BackupUserStatusView` | **ASSUMPTION** — backup/README.md §8 stale-detection plan |
| `MediaServiceStatusView`, `ThrottlingStepView/PlanView` | media/README.md §1–2, §6; `media/throttling.py` |
| `DownloadQueueItemView` | **ASSUMPTION** (no published queue contract) |
| `FileLocationRecord`, `InventoryCoverage` | ARCH §7.6/§7.7 field lists (indexer itself is a later task) |
| `DependencyRecordView`, `DependencyCategory` | **DRAFT** mapping of ARCH §7.9 field list (§7.9 schema is a later serialized task) |
| `AlertRecordView`, `AlertSeverity` | **ASSUMPTION** envelope over ARCH §12/§13 #9 semantics |
| `ApiErrorBody`, `API_ERROR_CODES` | **ASSUMPTION** envelope; codes mirror published exception names |

**ASSUMPTION envelopes are exactly eight**: error-body shape, response envelopes
(`generated_at`, list wrappers), `BackupUserStatusView`, `DownloadQueueItemView`,
`DependencyRecordView` (draft), `AlertRecordView`, `MediaServiceStatusView` envelope, and
`AdmissionDecisionItem` carrying the snapshot beside the decision. All are listed with open
questions in `api/CONTRACT.md` §5 (Q1–Q13).

## 6. Accessibility baseline

- **Semantic HTML**: one `<h1>`, per-view `<h2>` headings; `<nav aria-label>` +
  `aria-current="page"`; `<main id="main-content">` landmark; `<table>` with `<caption>` and
  `<th scope="col|row">`; definition lists (`<dl>`) for name/value metadata; native
  `<details>`/`<summary>` for per-volume audit disclosure; `<ol>` for the ordered §9.2
  actions (order is meaningful); `<figure>/<figcaption>` for the state-machine legend.
- **Keyboard**: skip link ("Skip to content") as first focusable element; all nav items and
  actions are real `<button>`s (native focus, Enter/Space); search input has an explicit
  `<label for>`; disabled actions remain visible with an inline reason (not tooltip-only),
  so keyboard and screen-reader users get identical information.
- **Screen readers**: `role="status"` loading regions; `role="note"` notices; alerts feed
  wrapped in `aria-live="polite"`; capacity bar uses `role="progressbar"` with
  `aria-valuenow`/`aria-valuetext`; charts-free design (threshold state is text + chip, not
  color-only); decorative separators marked `aria-hidden`.
- **Contrast**: all chip/background text pairs meet WCAG 2.1 AA (≥ 4.5:1) — e.g. `#0f5c26`
  on `#dff3e4`, `#6b4b00` on `#fdeeca`, `#8f1d1d` on `#fbdcdc`, `#2b3a55` on `#e4e9f2`;
  body text `#1a1c1e` on `#f4f5f7`/`#ffffff` (≥ 15:1); muted text `#44484d` (≥ 7:1).
- **Focus**: `:focus-visible` 3px `#0b5cad` outline with 2px offset, never removed.
- **Motion**: `@media (prefers-reduced-motion: reduce)` disables animations/transitions.
- **Language**: `<html lang="en">`; §-references and states spelled out, not abbreviated.

## 7. Tests (`pnpm test` — vitest 4.1.12, jsdom, threads pool)

| Suite | Coverage |
|---|---|
| `tests/api/contract-roundtrip.test.ts` (27) | Fixture → guard → serialize → guard round-trips for every contract family; enum/vocabulary inventories pinned to the published sources (5 states, 9 transitions, threshold behavior matrix incl. always-true `allow_existing_streams`, 3 outcomes, §9.2 order, 8 workload classes in §9.3 order, 30 reason codes, 11+11 capability ids, grant-gated set); fail-closed rejections (bad state, unknown reason code, out-of-order actions, unknown-reading-with-value, subject = owner, foreign-domain capability, non-grant capability); mock adapter routing, typed problems, deep-copy isolation |
| `tests/api/client.test.ts` (10) | Typed client over the mock adapter (all 10 endpoints); typed `unknown_volume` problem; §7.7 search dimensions (file/owner/drive); honest coverage state; HTTP adapter with **injected fetch only — no real network**: URL joining, error-body → typed problem, transport failure → `unavailable`; `ApiProblem` shape |
| `tests/views/views-smoke.test.ts` (14) | Every view mounted with the mock client: nav switching (`aria-current`), all five states + state-machine legend rendered, disabled mutations carry the scaffold reason, guard refusal quoted, audit table, explorer search → drive answer, admission reasons/benchmark gate/incomplete-evidence banner, alerts feed + disabled acks + `aria-live`, backup versioning/retention attribution, media `not_deployed` × 7, roles/grant transcription |

`pnpm run check` (svelte-check, strict) additionally type-checks all `.ts` and `.svelte`
sources: 0 errors, 0 warnings.

## 8. Raspberry Pi static-hosting note

The build output (`dist/`) is **plain static files** (`index.html` + hashed assets, no SSR,
no server runtime). Planned hosting: served by the platform reverse proxy (Caddy per the
survey proposal, platform group) from a read-only directory on system storage — the UI
process model is "files on disk", matching ARCHITECTURE §5 ("Reverse proxy — unified entry
point", LAN/Tailscale only) and §14 (no public exposure; admin UI reachable only through the
gateway's access rules). 39.5 kB gzip total is comfortably light for LAN delivery.

Operational notes for the deployment task:

- Serve over the reverse proxy with authenticated access (gateway capability checks per
  `api/CONTRACT.md` §5 Q1); the UI must never be exposed publicly.
- The base URL of the control-plane API is a deployment setting for
  `createHttpTransport({ baseUrl })` (`api/adapters/http.ts`); until Phase 5 wires it, the
  app runs on the mock adapter by design.
- `dist/` is reproducible from the committed sources with the pinned toolchain (§3);
  `node_modules/` stays gitignored. No secrets exist in this package (fixtures are
  synthetic; `http.ts` accepts a token as a runtime argument only).

## 9. Open questions (Phase 5 API task)

Maintained in `api/CONTRACT.md` §5 (Q1–Q13). Headlines: auth/capability gating of the admin
shell (Q1); pagination (Q2); live update mechanism (Q3); snapshot-beside-decision (Q5);
§7.9 dependency schema reconciliation (Q6); notification-center envelope (Q8); role
visibility for storage inventory — identity Q1/Q2 (Q13/Roles view). Additionally, this
task's *brief* was delivered inline by A0; `agents/briefs/SPR1-A6-01.md` was not present in
the worktree at task time (reported to A0; no disagreement with the inline text was found).

## 10. What this scaffold deliberately does NOT do

- No mutations of any kind (no approve/eject/allocation/ack/queue endpoints in the client).
- No destructive-action UI — the impact-preview + confirmation flow is the next task per the
  brief; adding any destructive control before that flow exists is forbidden by the role.
- No live network calls; no secrets; no telemetry collection; no realistic personal data
  (all names synthetic: "Media Drive Alpha", "movie-sample-1080p.mkv", "backup-user-1", …).
- No authentication — the banner states the mock/read-only nature unconditionally.
