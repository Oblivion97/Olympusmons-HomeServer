# Independent Review Report — SPR1-A8-02 (admin-UI scaffold, SPR1-A6-01)

- **Task ID:** SPR1-A8-02 (A8 Independent Reviewer — independent review gate for SPR1-A6-01,
  M3 admin foundation)
- **Reviewer:** A8 Independent Reviewer / Security & Quality Auditor — fresh instance, separate
  from the implementing agent (AGENT_SYSTEM §3/§15).
- **Date:** 2026-12-20 (Asia/Dhaka)
- **Review scope:** branch `task/SPR1-A6-01` (tip `a0e31fe`) vs merge base `14a81f1`, reviewed in
  worktree `.worktrees/a6`. Diff: 35 files, **+7881 / −0** — 34 additions under `admin-ui/` +
  1 evidence log (`docs/evidence/20261220-SPR1-A6-01-node-pnpm.log`). Working tree clean before
  and after this review; nothing committed; no branch switches.
- **Risk class:** R0 (read-only toward the code under review).

> **⚠️ Report-location deviation (flagged, not silent).** The brief says the only permitted write
> is `docs/reviews/SPR1-A8-02.md`. That path already exists **and is tracked** on this branch —
> it holds the archived M2-era review of SPR1-A2-02 (task ID reuse; committed in `f14fb72`).
> Overwriting it would modify a tracked file of the tree under review, violating R0. This report
> is therefore written to **`docs/reviews/SPR1-A8-02-admin-ui.md` (untracked)** for A0 to collect
> and file under the canonical name on `main`. Finding **LOW-4** records the process issue.

---

## 1. Verdict summary (checklist 1–8)

| # | Checklist item | Verdict | Evidence basis |
|---|---|---|---|
| 1 | Scope purity + hygiene | **PASS** | `git diff --name-status`, secret grep, fixture audit |
| 2 | Build/test reproduction (bundled runtime) | **PASS** | All four pnpm commands re-run by A8, EXIT 0, outputs identical to evidence log |
| 3 | Contract mirroring | **PASS** | Live Python-vs-TS cross-check of every pinned vocabulary + drift probe |
| 4 | Read-only guarantee | **PASS** | Client/method/grep/wiring analysis |
| 5 | CONTRACT.md quality | **PASS** (2 wording nits) | Per-type citation audit, error-model check, assumption/question counts |
| 6 | Accessibility baseline | **PASS** | Verified in component/view code, not claims |
| 7 | Toolchain adjudication | **PASS** (Phase-5 follow-ups flagged) | Warning reproduced; adaptations documented in 3 places |
| 8 | Constraints | **PASS** | `git ls-files`, lockfile check, scope diff |

**Recommendation: APPROVE.** No Critical or High findings. Four Low findings and four
informational notes, none blocking integration of a read-only scaffold. The Phase 5 API task
must consume the flagged follow-ups.

---

## 2. What was verified, with what commands (not assumed)

### 2.1 Environment (bundled runtime, per brief)

```
C:\Users\mahmudu.hasan\.dsh\dsh-runtimes\dsh-primary-runtime\dependencies\node\bin\node.exe --version
  → v24.21.0
<node.exe> <...\dependencies\pnpm\bin\pnpm.mjs> --version → 11.28.5
```

Bundled node bin dir prepended to `PATH` for child scripts, exactly as `admin-ui/README.md` §3
documents (system Node v24.19.0 is on PATH; pnpm script children must resolve the bundled one).

### 2.2 Checklist 2 — reproduction, run by A8 (verbatim tails)

All from `admin-ui/`, bundled runtime, 2026-12-20:

- `pnpm install` → `Already up to date / Done in 348ms using pnpm v11.28.5` — **EXIT 0**.
- `pnpm run build` → `rolldown-vite v7.3.1 … ✓ 142 modules transformed.` /
  `dist/index.html 0.48 kB │ dist/assets/index-BTJVtidS.css 11.84 kB │ gzip: 2.59 kB │
  dist/assets/index-DlOJlGvu.js 124.63 kB │ gzip: 39.54 kB / ✓ built in 234ms` — **EXIT 0**.
  Bundle size matches the README claim (124.6 kB raw / 39.5 kB gzip) and the evidence log
  byte-for-byte (same content hashes in the asset names).
  The `vite-plugin-svelte` experimental warning reproduced verbatim:
  `!!! Support for vite 8 beta in vite-plugin-svelte is experimental (rolldown: 1.0.0-beta.53, vite: 7.3.1) !!!`
  citing vite-plugin-svelte#1143.
- `pnpm run test` → `✓ tests/api/contract-roundtrip.test.ts (27 tests) 15ms ·
  ✓ tests/api/client.test.ts (10 tests) 11ms · ✓ tests/views/views-smoke.test.ts (14 tests) 948ms ·
  Test Files 3 passed (3) · Tests 51 passed (51)` — **EXIT 0**. 51/51, matching the claim.
- `pnpm run check` → `svelte-check found 0 errors and 0 warnings` — **EXIT 0**. The non-fatal
  `failed to load config from …vite.config.ts` line on stderr reproduced exactly as documented in
  README §3 (svelte-check's own config loader hits the sandbox boundary; `--tsconfig` is the
  operative configuration).

**Verdict: PASS.** The recorded evidence is honest and reproducible.

### 2.3 Checklist 1 — scope purity + hygiene

- `git diff 14a81f1...task/SPR1-A6-01 --name-status`: 34 × `A` under `admin-ui/`, 1 × `A` under
  `docs/evidence/`. No modified/deleted files anywhere else; no scope creep.
- Secrets: grep for `password|secret|api_key|apiKey|Bearer <literal>|PRIVATE KEY` over the whole
  package → only doc comments ("non-secret data", "No secrets exist…"). `http.ts` accepts a
  bearer token as a **runtime constructor argument only** — nothing stored, nothing committed.
- Fixtures (`api/adapters/fixtures.ts`, read in full): names are synthetic
  (`Media Drive Alpha`, `movie-sample-1080p.mkv`, `backup-user-1/2`, `SYN-SER-0000NN` serials,
  synthetic UUIDs, "case 2026-12-synthetic"). No realistic personal data, no real email/phone/
  account identifiers. Private-backup filenames appear only under owner-scoped rows, and the
  Roles view states the §6 no-browsing rule.
- Probe projects were created only under gitignored `tmp/` (`admin-ui/tmp/a8-drift-probe`,
  removed after the probe; `git status` clean afterwards; `tmp/` is in `.gitignore`).

**Verdict: PASS.**

### 2.4 Checklist 3 — contract mirroring (independently cross-checked against the live sources)

A8 did not trust the test pins or the README table. Two independent methods:

**(a) Live Python-vs-TS cross-check.** The actual Python packages were imported and their
contract constants dumped as JSON, then compared value-by-value against `admin-ui/api/types.ts`:

| Contract family | Python source | UI constant | Result |
|---|---|---|---|
| Volume states (5) | `storage/registry.py:73 VOLUME_STATES` | `VOLUME_STATES` | **exact** |
| Transitions (9) | `storage/registry.py:79 TRANSITIONS` | `VOLUME_TRANSITIONS` | **exact** (all from/action/to pairs) |
| `VolumeRecord` fields | registry DDL v1 (17 columns) | `VolumeRecord` | **exact**, incl. `capacity_bytes: null = unknown` |
| Threshold levels (6) | `storage/thresholds.py` `ThresholdLevel` | `THRESHOLD_LEVELS` | **exact** |
| Behavior matrix | `thresholds.py:205 _BEHAVIORS_BY_LEVEL` | `THRESHOLD_BEHAVIORS_BY_LEVEL` | **exact**, all 6×9 cells; `allow_existing_streams` always true |
| `ThresholdBehaviors`/`ThresholdDecision` fields | `thresholds.py:159/241` | interfaces | **exact** (9 / 8 fields) |
| Admission outcomes (3) | `monitoring/decision.py:30` | `ADMISSION_OUTCOMES` | **exact**, closed enum, no terminate-existing |
| §9.2 action order (6) | `decision.py:121 PROTECTION_ACTION_ORDER` | `PROTECTION_ACTION_ORDER` | **exact** |
| Reason vocabulary (30) | 30 code literals extracted from `monitoring/admission.py` | `ADMISSION_REASON_CODES` | **exact — 30/30, no extras, none missing** |
| Workload classes (8) + §9.3 order | `monitoring/policy.py:64/79` | `WorkloadClass` / `DEFAULT_WORKLOAD_PRIORITY_ORDER` | **exact** |
| `MetricStatus`, `Trend`, `Reading` invariant | `monitoring/readings.py` | `MetricStatus`, `ReadingView` | **exact**; guard enforces "unknown never carries a value" |
| Snapshot fields | `monitoring/snapshot.py` | `ResourceSnapshotView` | **exact** |
| Capability ids (11 media + 11 backup) | `identity/model.py` `MEDIA_CAPABILITIES`/`BACKUP_CAPABILITIES` | `MEDIA_CAPABILITIES`/`BACKUP_CAPABILITIES` | **exact** |
| Grant-gated set (2) | `identity/model.py CROSS_USER_BACKUP_CAPABILITIES` | `CROSS_USER_GRANT_CAPABILITIES` | **exact**; role transcription of all six roles equals the live `ROLE_CAPABILITIES` dump |
| Grant fields + subject ≠ owner | `identity/grants.py:72-79,112,153` | `BackupAccessGrantView` + guard | **exact** |
| Backup policy shapes | `backup/policy.py` `VersioningStrategy/FolderPolicy/UserBackupPolicy/RetentionPolicy` | `*View` interfaces | **exact**, incl. keep-forever defaults `0/0` and mandatory approval attribution |
| Media service pins (7) | `media/README.md §2` table | fixtures `buildMediaServices()` | **exact** tags (`jellyfin/jellyfin:10.11.11`, `linuxserver/radarr:7.0.3.10918-ls331`, …) |
| Throttling plan shapes | `media/throttling.py:119/129` | `ThrottlingStepView/ThrottlingPlanView` | **exact**; fixture's expanded download steps carry correct §9.3 ranks (seeding 7 before media_downloads 6 per the documented yield order) |
| Error codes (9 contract codes) | `storage/allocation.py`, `storage/registry.py`, `monitoring/snapshot.py`, `monitoring/policy.py`, `backup/policy.py` | `API_ERROR_CODES` | **all 9 exception classes exist and mirror 1:1** |

**(b) Drift probe (brief item: "optionally mutate a tmp copy of a fixture").** A8 copied
`api/`+`tests/`+configs to gitignored `admin-ui/tmp/a8-drift-probe` (node_modules junction),
mutated one fixture volume from `state: 'unavailable'` to an invented `state: 'deleted'`, and
re-ran vitest with the bundled runtime:

```
Test Files  3 failed (3)
     Tests  4 failed | 23 passed (27)
ApiProblem: Response does not match the contract shape: state: expected one of
unregistered|pending|registered|unavailable|eject_pending, got string "deleted"
EXIT: 1
```

Fail-closed drift behavior demonstrated end-to-end: a payload that deviates from the published
shape is rejected by the guard and the suite fails. Probe deleted afterwards.

**Caveat recorded (INFO-2 below):** the vitest pins snapshot the Python contracts at authoring
time; they cannot detect *future* Python-side drift by themselves — runtime drift protection is
the guards (proven above). A cross-language consistency check for Phase 5 is recommended.

**Verdict: PASS.**

### 2.5 Checklist 4 — read-only guarantee

- `api/client.ts` (read in full): `OlympusAdminClient` exposes exactly **10 read methods**
  (list/get/search only). No mutation method exists anywhere in the client layer.
- `ENDPOINTS` contains 10 GET paths; CONTRACT.md §1 lists mutations as deliberately absent.
- HTTP-method grep across the package: the only request method in the codebase is
  `method: 'GET'` (`api/adapters/http.ts:50`). No POST/PUT/DELETE/PATCH.
- Network-API grep: `fetch` appears **only** in `api/adapters/http.ts` (interface-only,
  injectable `fetchImpl`, default `globalThis.fetch`) and its test (injected stubs against
  `.example.invalid`). **No** `XMLHttpRequest`, `WebSocket`, `EventSource`, `sendBeacon`
  anywhere. No `{@html}`/`eval`/`new Function` (XSS-vector sweep clean; single `innerHTML = ''`
  is test cleanup).
- Wiring: `createHttpTransport` is imported **only** by `tests/api/client.test.ts`. `App.svelte`
  constructs `createClient(new MockAdapter(...))`; no view or the shell imports `http.ts`. The
  UI cannot make a live network call as shipped.
- Every mutation in views is a `DisabledAction` stub: disabled `<button aria-disabled="true">`
  **plus visible inline reason text** (not tooltip-only) — verified in VolumesView (approve /
  request registration / mark re-available / cancel eject / allocation editor / request eject),
  AlertsView (acknowledge ×4), BackupView (retention actions, edit quota), MediaView (queue
  control). Pruning is **not offered even as a stub** (R3), as the README claims.
- Mock adapter deep-copies every response (mutation-isolation test at
  `contract-roundtrip.test.ts:311` proves the seed cannot be mutated through a response).

**Verdict: PASS.**

### 2.6 Checklist 5 — CONTRACT.md quality

- **Per-type citations: present and correct.** Every §2 type names its source module/README §;
  A8 verified the load-bearing citations against the actual sources (§2.4 table). Nothing is
  invented silently: every non-contract shape carries an explicit ASSUMPTION/DRAFT marker.
- **Error model: present** (§3, body shape + code table). All 9 contract-mirrored codes verified
  against real exception classes. Client-only `contract_violation` + transport `unavailable`
  are clearly separated. Failure states render verbatim (errors.ts + all views).
- **8 assumption envelopes + 13 open questions: counted and present.** Envelopes
  (README §5): error body, response envelopes, `BackupUserStatusView`, `DownloadQueueItemView`,
  `DependencyRecordView` (DRAFT), `AlertRecordView`, `MediaServiceStatusView` envelope,
  `AdmissionDecisionItem` snapshot-beside-decision. Questions: CONTRACT.md §5 Q1–Q13, each with
  a "where flagged" pointer; all reasonable (auth, pagination, live updates, per-volume
  telemetry, snapshot transparency, §7.9 schema, details JSON, notification envelope, media
  envelope, queue contract, byte encoding, search semantics/privacy, per-surface capability
  checks).
- Conventions C1–C8 are explicit (snake_case mirrors, null-not-fabricated, 2^53 note).

Wording nits (non-blocking): see LOW-3 and INFO-3.

**Verdict: PASS.**

### 2.7 Checklist 6 — accessibility baseline (verified in code)

- **Semantic structure:** single `<h1>` (App), per-view `<h2>`, logical h3–h5 nesting; `<nav
  aria-label>` with `aria-current="page"`; `<main id="main-content">`; skip link is the first
  focusable element (`href="#main-content"`, target exists); `<figure>/<figcaption>` state legend;
  `<dl>` for metadata; native `<details>/<summary>` audit disclosure; tables with `<caption>`,
  `<th scope="col|row">`; `<ol>` for the order-significant §9.2 actions; `role="search"` form with
  explicit `<label for>`.
- **Keyboard:** all interactive elements are native `button`/`input`/`a` (Enter/Space for free);
  nav switching test proves buttons are operable and `aria-current` moves.
- **Screen readers:** `role="status"` loading regions; `role="note"` notices/banners;
  alerts feed in `aria-live="polite"`; `CapacityBar` uses `role="progressbar"` with
  `aria-valuemin/max/now` + human `aria-valuetext`; threshold state is text+chip, never
  color-only; decorative arrows marked `aria-hidden`.
- **Focus/motion/contrast:** global 3px `:focus-visible` outline with offset, never removed;
  `prefers-reduced-motion` honored; contrast tokens documented in `app.css` (chip pairs listed in
  README §6; muted `#44484d` on light panels ≥ 7:1 — consistent with the values in the file).
- **DisabledAction pattern:** reason is visible text beside the disabled control — identical
  information for keyboard/screen-reader and sighted users.

**Verdict: PASS.** (No automated a11y audit was run — none claimed; this is a code-level
verification of the claimed baseline. A screen-reader pass belongs to a later, UI-complete task.)

### 2.8 Checklist 7 — toolchain adjudication

- The Svelte 5 + rolldown-vite experimental pairing is **real and honestly documented in three
  places** (`pnpm-workspace.yaml` rationale block, README §2 with the #1143 pointer, evidence
  log). A8 reproduced the exact experimental-support warning at build time.
- Sandbox adaptations are minimal, justified, and confined to this package:
  `vite → npm:rolldown-vite@^7` override; `--configLoader native` on every vite/vitest script
  (avoids the piped-spawn config bundling that EPERMs in this sandbox); vitest `pool: 'threads'`;
  `allowBuilds: esbuild: false` + `nodeLinker: hoisted`; no `vitePreprocess` (Svelte 5 strips TS
  natively, removing the esbuild dependency). All four commands succeed under these settings —
  A8 re-ran them. The trade-offs (why not plain vite, why no vitePreprocess) are written down.
- **Acceptable for a scaffold: yes.** Nothing here is production-hosted yet; the build output is
  plain static files.
- **Phase-5 production risks to carry forward (already self-flagged by A6, confirmed by A8):**
  1. The experimental pairing must be re-evaluated when Phase 5 starts (plain `vite@^8` may
     carry rolldown natively and remove the override). The lockfile pins `rolldown-vite 7.3.1`
     with plugin `6.2.4` — a known-issues list is referenced.
  2. `engines.node: ">=22.12"` allows system Node; the README correctly states the **bundled**
     runtime is canonical and documents the PATH prepend requirement — the Phase 5 task should
     keep asserting the bundled runtime in evidence.
  3. No CI exists yet for this package (commands are dev-host only); target/CI validation is a
     later gate and is correctly not claimed here.
  4. `svelte-check`'s own config loader fails in this sandbox (non-fatal, documented, falls back
     to `--tsconfig`) — acceptable, but a Phase 5 environment without the sandbox boundary
     should re-run `check` without that caveat to confirm parity.

**Verdict: PASS** (with the four carry-forward notes above).

### 2.9 Checklist 8 — constraints

- Authoring-only honored: no HTTP API implemented, no deployment artifacts, no service changes;
  the UI is explicitly a mock-data scaffold (banner + per-view notices).
- No scope creep: diff contains exactly the admin-ui package + its evidence log (§2.3).
- `git ls-files` proves `node_modules/` and `dist/` are **not tracked** (0 matches) while
  `admin-ui/pnpm-lock.yaml` **is tracked**; `pnpm install` reports the lockfile up to date
  ("Already up to date", "Lockfile is up to date, resolution step is skipped" in the cold-install
  evidence). Resolved versions in the log (svelte 5.61.1, plugin 6.2.4, TS 5.9.3, vitest 4.1.12)
  are consistent with the committed lockfile.
- A8's own footprint: no file under review edited, nothing committed, probe under `tmp/` deleted;
  `git status --porcelain` = 0 lines at the end (only this untracked report remains, by design).

**Verdict: PASS.**

---

## 3. Findings

No Critical findings. No High findings.

### Low (none blocking; hand to A6/Phase 5)

- **LOW-1 — Dead dependency-record surface (doc-vs-code mismatch).**
  `MockAdapter.dependenciesFor()` (`api/adapters/mock.ts:220`, comment says "used by the volumes
  view") and `fixtures.ts buildDependencies()` (§7.9 draft records) are **not called by any
  view** — the VolumesView renders no dependency list. Harmless for a scaffold, but the comment
  is wrong and §7.9 dependency display (§13 #5) silently doesn't exist even in placeholder form.
  Fix: either render a placeholder dependency list in VolumesView or remove the dead surface /
  correct the comment.

- **LOW-2 — Guard completeness gaps (fail-open spots inside an otherwise fail-closed layer).**
  In `api/guards.ts`: `parseRoleView` casts `role` to `RoleId` without checking membership in the
  six role ids (display_name *is* checked); `parseMediaServiceStatus` casts `service` without
  checking the seven `MediaServiceName` values; `parseBackupUserStatus` validates folder entries
  only as bare objects (`as never`), not against `FolderPolicyView`; `parseThrottlingPlan`
  does not validate `reason_codes` against `ADMISSION_REASON_CODES` (decision reasons *are*
  validated); `parseAlternativeOption` does not enforce the engine invariant that
  `direct_play` alternatives carry `max_bitrate_kbps: null` and `lower_bitrate` a positive value
  (`decision.py:80-97` enforces this Python-side). Not exploitable today (fixtures comply; no
  live API), but each gap lets a slightly-off Phase 5 payload render instead of failing closed.
  Fix: add the five membership/invariant checks.

- **LOW-3 — "all 17 fields" wording in CONTRACT.md §2.5.** `monitoring/policy.py AdmissionPolicy`
  has **18** fields; `AdmissionPolicyView` deliberately omits `workload_priority` (the default
  §9.3 order is surfaced separately as `DEFAULT_WORKLOAD_PRIORITY_ORDER`, and README §5 lists
  them as separate rows — the design is sound). Reword to "all fields except `workload_priority`
  (exposed separately as the priority order)" so Phase 5 doesn't read the view as complete.

- **LOW-4 — Process: SPR1-A8-02 task-ID collision.** The ID was already used for the M2 re-review
  of SPR1-A2-02; that report is tracked at `docs/reviews/SPR1-A8-02.md` (this branch), and this
  brief was authored assuming the path was free. A8 did not overwrite the tracked file (R0);
  this report lives at `docs/reviews/SPR1-A8-02-admin-ui.md` (untracked). A0 should file it
  under the canonical name on main and avoid reusing archived review IDs for new tasks.

### Informational

- **INFO-1 — MediaView renders `generated never`** for the last throttling plan
  (`formatTimestamp(null)`, MediaView.svelte:107) because `ThrottlingPlanView` has no timestamp
  field. Honest, but reads oddly; a "no timestamp in contract" note or an explicit
  `generated_at` question (Q-numbered) would be clearer.
- **INFO-2 — Drift protection is snapshot-based.** The vitest pins freeze the Python contracts at
  authoring time; future Python-side drift is caught at runtime by the guards (probe-proven),
  not at UI test time. Recommendation for Phase 5: generate a JSON dump of the Python contract
  constants in CI and assert it against `types.ts` (the same trick `tests/identity` uses for §6).
- **INFO-3 — pnpm self-update notice** ("11.28.5 → 12.30.1") appears in install output; ignore —
  the bundled runtime is canonical (already the README's position).
- **INFO-4 — `buildIdentityOverview()` is called three times** in the MockAdapter constructor
  (roles, grants, then again) — trivial waste, no behavior impact.

### Security & data-loss review (A8 mandate)

No mutation capability exists anywhere in the shipped UI (§2.5); no network egress; no XSS
vectors; no secrets; no user-data fixtures; no destructive affordance even disabled (pruning is
absent entirely, R3 respected); mock data cannot leak (deep-copied, synthetic). The scaffold's
honesty patterns (unknown ≠ zero, refusals quoted verbatim, fail-closed guards) align with the
platform's guard philosophy. No data-loss risk is reachable from this package.

---

## 4. Recommendation

**APPROVE** — integrate `task/SPR1-A6-01` as the admin-UI scaffold.

Conditions carried to the Phase 5 API task (non-blocking, from §2.8/§3): re-evaluate the
rolldown-vite experimental pairing; close the five guard gaps (LOW-2); resolve the dead
dependency surface (LOW-1); fix the two wording nits (LOW-3, INFO-1); add a cross-language
contract-consistency check (INFO-2); keep the bundled runtime as the canonical evidence runtime.

*Verified facts vs. assumptions:* everything in §2 is a fact A8 measured or read directly (commands
re-run, sources cross-checked, probe executed). The Phase-5 risk items in §2.8 are A8 judgments,
marked as such. No hardware/target claims exist in this review — none are claimed by the task
either (authoring-only).
