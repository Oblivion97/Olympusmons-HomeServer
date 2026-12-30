# Olympus Mons — Admin UI (`admin-ui/`)

Owner: **A6 Admin UX / Product Engineer** · Tasks: **SPR1-A6-01** (scaffold) →
**SPR2-A6-02** (reconciled contract + real transport wiring) →
**SPR2-A6-05/-r1/r2** (Storage Explorer, reconciled to the merged API) →
**SPR2-A6-06** (A8-13 Low fixes) · Milestone: M3
admin foundation / M3-M5 UI wiring · Architecture:
`docs/OLYMPUS_MONs_ARCHITECTURE.md` §6, §7.3–7.9, §12, §13 · ADR-0001 §4 ·
API: ADR-0003.

> **Status: READ-ONLY console — mock default, live API opt-in.** No
> destructive action exists anywhere in this codebase; every mutation is a
> *visible, disabled stub*. By default the UI consumes contract-shaped
> synthetic fixtures (no network calls). With `VITE_API_MODE=http` it
> consumes the integrated read-only control-plane API (SPR2-A0-01) through a
> guard-validated fetch transport: the error envelope renders as typed
> degraded-state banners, contract drift fails closed
> (`contract_violation`), and every `null` the API serves (allocation on
> unknown capacity, `thresholds`, `guard`) renders as **"unknown"** — never
> fabricated data. No auth exists yet (API caveat: loopback/admin path
> only).

---

## 1. Contents

| Path | Purpose |
|---|---|
| `api/types.ts` | Contract-mirrored TypeScript types — reconciled with the integrated API (`controlplane/README.md` §3–§4); every type cites its published source |
| `api/guards.ts` | Runtime shape guards (fail closed on contract drift) + per-endpoint envelope parsers |
| `api/errors.ts` | `ApiProblem` — typed error carrier over the ADOPTED error envelope |
| `api/client.ts` | Typed read-only client + reconciled `ENDPOINTS` map + `AdminTransport` boundary (GET only) |
| `api/config.ts` | `VITE_API_MODE` selection (mock default / http opt-in) + the default client factory (fail-closed) |
| `api/adapters/mock.ts` | Fixture transport — reconciled routes/shapes (dev default, no network) |
| `api/adapters/fixtures.ts` | Synthetic, contract-shaped fixtures (all five volume states, §7.9 dependencies, two-source audit, 38 §6 capability cells, GENERAL-rendered notifications, deferred-surface fixtures) |
| `api/adapters/http.ts` | Real fetch transport — configurable base URL, injectable fetch, error-envelope → typed problem, 503 → degraded state, per-request bearer from the in-memory session + 401/403 deny reporting |
| `api/auth.ts` | SPR2-A6-08: in-memory `AuthSessionStore`, `login()`/`logout()` (the only POSTs), health auth posture, typed outcomes (§4d) |
| `api/adapters/validate.ts` | Validating transport layer — one response guard per route, applied to BOTH transports |
| `api/CONTRACT.md` | The reconciled admin-API contract (endpoint inventory, types, error model, deferrals, Q1–Q13 verdicts) |
| `src/App.svelte` | Shell: skip link, nav, main landmark, mode-aware data-source banner, auth posture gating + session bar (§4d) |
| `src/views/SignInView.svelte` | Sign-in form (labelled inputs, aria-live error region, pending-disabled submit) |
| `src/views/*.svelte` | Eight read-only views (§4/§4a/§4b/§4c below) |
| `src/lib/components/` | `StateChip`, `CapacityBar`, `DisabledAction`, `Notice`, `ProblemNotice` (shared degraded banner) |
| `src/lib/format.ts` | Byte/ratio/timestamp formatting (IEC units, UTC timestamps) |
| `tests/` | 195 vitest tests (incl. the SPR2-A6-08 auth module + sign-in shell suites): contract round-trips + drift pins (RECONCILED shapes incl. §11 explorer verdicts + the audit envelope integrity pins, all probed against the merged API), transport tests (fetch-mock: envelopes, 503s, drift), view render smoke (mock + http-mode fixtures) |

## 2. Framework decision (ADR-0001 §4 leaves this to A6)

**Chosen: Svelte 5 + TypeScript (strict) + Vite (rolldown-vite) + Vitest.**

Rationale:

1. **Smallest shipped runtime.** Svelte compiles components to direct DOM operations at
   build time — no virtual-DOM diffing runtime ships to the browser. The JS bundle is
   **201.99 kB raw / 60.50 kB gzip**; the full build (JS+CSS+HTML) totals **≈220.4 kB raw /
   ≈64.2 kB gzip** (JS 201.99 + CSS 17.94 + HTML 0.48 — re-measured after the SPR2-A6-08
   sign-in wiring + SPR2-A8-20 fixes, +13.09 kB JS / +4.32 kB gzip vs SPR2-A6-07's
   188.90 / 56.18 kB; the
   post-reconciliation SPR2-A6-05/06 build was 180.90 kB JS). The
   growth vs the SPR1 scaffold
   (124.6 kB JS) is the reconciled dependency/audit/identity/notification surfaces + the
   transport layers — which suits a statically hosted Pi UI. For a form-heavy, table-heavy
   read-only console, Svelte's single-file components (markup + scoped CSS + TS in one
   file) keep each view auditable at a glance.
2. **Reactivity without a state library.** Runes (`$state`, `$derived`, `$props`) cover the
   loading/error/ready states per view with zero extra dependencies.
3. **First-class TS.** `svelte-check` type-checks `.svelte` and `.ts` together against one
   strict `tsconfig` (`strict`, `noUncheckedIndexedAccess`, `noImplicitOverride`) — 0 errors
   (§3 evidence).
4. **Accessibility is structural.** Svelte emits accessible markup warnings at compile time
   and stays close to plain HTML, which the accessibility baseline (§6) builds on.

Rejected alternatives: **React/Preact** (heavier runtime or hooks-model overhead; JSX splits
markup/styles/types across files — more surface to review for a safety-critical console);
**Vue** (fine, but larger runtime than needed); **plain Web Components** (no TS-first
ergonomics, more boilerplate per view); **Next/Nuxt or any SSR framework** (rejected: the Pi
serves static files; no Node server on the target, §7).

### Sandbox-mandated toolchain adjustments (unchanged from SPR1-A6-01)

The DSH development sandbox forbids Node→child-process pipes (`child_process.spawn`/
`exec` with `stdio: 'pipe'` fails with `EPERM`; `stdio: 'ignore'`/`'inherit'` and
`worker_threads` work). Three consequences, all recorded in `pnpm-workspace.yaml` and
`package.json`:

1. **`vite` → `rolldown-vite`** (pnpm override): stock Vite runs esbuild as a spawned child
   service over piped stdio, which cannot start in this sandbox. rolldown-vite performs all
   transforms in-process via native NAPI modules (oxc/rolldown). Same CLI and config surface.
   ⚠️ Note: `vite-plugin-svelte` 6.2.4 prints an *experimental-support* warning for this
   pairing at build time (vite-plugin-svelte#1143) — it builds and tests green here; keep
   re-evaluating (plain `vite@^8` may carry rolldown natively, which would remove the
   override).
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

## 3. Canonical runtime and verified commands

Canonical UI toolchain (bundled DSH runtime — same as SPR1-A6-01):

| Tool | Version | Path |
|---|---|---|
| Node.js | **v24.21.0** | `C:\Users\mahmudu.hasan\.dsh\dsh-runtimes\dsh-primary-runtime\dependencies\node\bin\node.exe` |
| pnpm | **11.28.5** | `C:\Users\mahmudu.hasan\.dsh\dsh-runtimes\dsh-primary-runtime\dependencies\pnpm\bin\pnpm.mjs` |

Invocation form: `<node.exe> <pnpm.mjs> <args>` (pnpm runs as a script of the bundled Node).

> ⚠️ PATH note: this host also has a system Node (`C:\Program Files\nodejs\node.exe`).
> pnpm's script runner uses the PATH Node for child scripts; prepend the bundled node's bin
> directory when running `pnpm run …` so the whole toolchain stays on v24.21.0.

**Commands (from `admin-ui/`), all exit 0 under the bundled runtime — final
re-run 2026-12-30 AFTER the SPR2-A6-08 sign-in wiring, via the direct
`node node_modules/...` entry points (vitest `run --configLoader native`,
svelte-check, `vite build --configLoader native`): 6 files / 195 tests
(after the SPR2-A8-20 fixes), svelte-check 0 errors / 0 warnings, build 152
modules → JS 201.99 kB (gzip 60.50), CSS 17.94 kB (gzip 3.37). The block below is the earlier
SPR2-A6-07 pnpm run (earlier still: SPR2-A6-05 tip 134 tests / 171.73 kB
JS; r2 + A6-06 137 / 180.90 kB):**

```
> node.exe pnpm.mjs install          → Already up to date; Done in 348ms using pnpm v11.28.5 … EXIT 0
> node.exe pnpm.mjs run build        → rolldown-vite v7.3.1 … ✓ 149 modules transformed.
                                        dist/index.html 0.48 kB │ dist/assets/index-*.css 16.30 kB │
                                        dist/assets/index-*.js 188.90 kB │ gzip: 56.18 kB
                                        ✓ built in 298ms … EXIT 0
> node.exe pnpm.mjs run test         → ✓ tests/api/client.test.ts (19 tests)
                                        ✓ tests/api/contract-roundtrip.test.ts (62 tests)
                                        ✓ tests/api/transport.test.ts (31 tests)
                                        ✓ tests/views/views-smoke.test.ts (37 tests)
                                        Test Files 4 passed (4) · Tests 149 passed (149) … EXIT 0
> node.exe pnpm.mjs run check        → svelte-check found 0 errors and 0 warnings … EXIT 0
```

Full verbatim transcripts are recorded in
`docs/evidence/20261223-SPR2-A6-07-node-pnpm.log` (the final run — source of
the block above) and `docs/evidence/20261223-SPR2-A6-07-api-probe.log` (the
live TestClient probe of `GET /api/v1/audit` whose served envelope the pins
mirror); prior-task logs:
`docs/evidence/20261222-SPR2-A6-05-r2-node-pnpm.log` (+ r2 probe log,
explorer_search) and the pre-reconciliation `…SPR2-A6-05-node-pnpm.log`,
plus the A6-06 verification line `…20261223-SPR2-A6-06-node-pnpm.log`.
Including the
`vite-plugin-svelte` experimental-support warning noted in §2. Note:
`svelte-check` prints a non-fatal "failed to load config" line — its own
config loader hits the same sandbox boundary described in §2 — then falls
back to the passed `--tsconfig` and completes with 0 errors (the tsconfig is
the operative configuration).

## 4. API wiring: modes and configuration (SPR2-A6-02)

The transport is selected at startup from the Vite environment
(`api/config.ts` → `createDefaultClient(import.meta.env)`):

| Setting | Values | Effect |
|---|---|---|
| `VITE_API_MODE` | `mock` (**default**; anything ≠ the exact string `http`, including typos) | The client serves contract-shaped fixtures through the same validating layer used for the live API — no network calls, deterministic tests. |
| `VITE_API_MODE` | `http` | The client consumes the real control-plane API (SPR2-A0-01) via `createHttpTransport`. |
| `VITE_API_BASE_URL` | e.g. `http://127.0.0.1:8080` (required in http mode) | Base URL the endpoint paths are appended to. An **empty string** issues same-origin requests (the planned Pi deployment shape). |

Local development against a live API:

```powershell
# terminal 1 — the control-plane API (see controlplane/README.md §1; loopback only, no auth yet)
python -m uvicorn controlplane.app:create_app --factory --host 127.0.0.1 --port 8080

# terminal 2 — the admin UI dev server in http mode
$env:VITE_API_MODE = "http"; $env:VITE_API_BASE_URL = "http://127.0.0.1:8080"
node.exe pnpm.mjs run dev -- --host 127.0.0.1        # then open the printed local URL
```

Behavior guarantees in http mode (fail-closed, per the API's honest-nulls
amendment):

- **Error envelope → typed problems.** Every non-2xx response
  (`{ "error": { "code", "message", "details" } }`) becomes an `ApiProblem`
  rendered verbatim in the shared degraded banner
  (`src/lib/components/ProblemNotice.svelte`): 503 `unavailable` /
  `schema_error` / `internal` get an explicit "no substitute state is shown —
  this UI never fabricates data while the API is degraded" line.
- **Contract drift fails closed.** The validating transport layer
  (`api/adapters/validate.ts`) applies one response guard per endpoint to
  BOTH transports; a payload that does not match the reconciled shape never
  reaches a view (`contract_violation`).
- **Honest nulls.** `allocation: null` (unknown capacity), `thresholds:
  null`, `guard: null` render as explicit "unknown" states — the fixtures do
  not fabricate them either (reconciliation Q4).
- **Honest mode labelling.** The app banner and per-view notices always
  state the active data source; the three deferred surfaces (admission
  stores, backup users, media status) are labelled as such
  and show their typed degraded banner when the live API answers
  `not_found`. (The notifications surface is served since SPR2-A0-05; the
  explorer contract is INTEGRATED and the UI pins are RECONCILED to it
  (SPR2-A6-05-r1/r2, A8-11 §5.2) — see §4a/§4b.)
- **http mode without a base URL never falls back to fixtures** — every
  request fails closed with a typed `unavailable` problem (presenting mock
  data as live data would be fabrication).
- **No mutations.** The client issues GET requests only; the API's POSTs
  (`/admission/evaluate` and the R2-for-runtime notification ack/resolve
  pair, fail-closed by default per ADR-0005) are deliberately not called
  (CONTRACT.md §1). `503 mutations_disabled` is a mutation-stubs'-copy
  concern only — never rendered as a list-surface error.

## 4a. Notifications wiring (SPR2-A6-04)

The Alerts view consumes `GET /api/v1/notifications` (SPR2-A0-05) in BOTH
modes:

- **Filters:** severity (`info|warning|critical`), source (equality on the
  five known §12 rule-matrix sources — the store contract allows any
  non-empty string, so the select is a convenience, not a gate), lifecycle
  state (`active|acknowledged|resolved`); page size (`limit` 10/25/50/100)
  and `offset` paging with the API's **exact `total`** ("Showing N of T …").
  Any filter change restarts at offset 0. In-band validation errors render
  exactly as the API answers them: unknown severity/state → `validation_error`;
  out-of-range `limit`/`offset` → `bad_request` (the ADR-0005 Query
  constraints; same mapping as the LOW-A audit-limit fix).
- **Audience rule (ADR-0005, R7-1):** every `message` is the
  `Audience.GENERAL` rendering the package produced — sensitive parameters
  are already `[redacted]` server-side; the view renders it VERBATIM
  (plain text) and never re-derives or re-redacts. Raw `template`/`params`
  are not served at all.
- **Mutations stay disabled:** ack/resolve are the R2-for-runtime pair,
  fail-closed by default (`503 mutations_disabled` unless the deployment
  gate is exactly `1`). The view keeps them as visible-disabled stubs with
  the ADR-0005 note ("mutations stay disabled until authentication exists");
  active rows offer both stubs, acknowledged rows resolve-only, resolved
  rows none.
- **Honest empty/degraded states:** an empty filtered page renders the
  explicit empty note (not an error, not fabricated data); store failures
  (`unavailable`/`schema_error`) render the shared degraded banner.

## 4b. Storage Explorer wiring (SPR2-A6-05, RECONCILED to the integrated SPR2-A0-06 API)

The Explorer view consumes the SPR2-A0-06 explorer contract in BOTH modes.
The A8-11 §5.2 drift is RESOLVED: the pins mirror the served envelopes
field-by-field (`controlplane/models.py`), verified by a live probe of
`explorer_search` over the integrated `storage/inventory.py locate()`
(see `api/CONTRACT.md` §2.8 and the SPR2-A6-05 evidence log):

- **Path locate (§7.6):** `locateFile(path)` → `GET /explorer/search?path=…`
  → `{generated_at, query_path, result}` (nested locate result).
  The result renders by verdict (all four kinds served verbatim):
  - `ok` — "Located — identity verified": friendly name + volume key +
    the verified record; `contenders` carries the verified claim as identity
    evidence (probed: `reason: identity_verified`);
  - `identity_mismatch` — "no drive named": `volume_key` is null (the
    guessed-drive shape fails closed in the guard); every claimant is listed
    in a table; a CONTESTED path (2+ distinct identities,
    `reason: path_claimed_by_multiple_volumes`) renders a CONTESTED marker
    and NO record (one claim is never privileged); a single-claimant
    mismatch shows the claiming row as explicit EVIDENCE, not the answer;
    copy states the §7.6 gate (a wrong answer is worse than an honest
    unknown) and that detection is sticky until an explicit `remove_volume`
    (a mutation, not offered here);
  - `identity_unknown` (`reason: expected_identity_has_no_fs_uuid`) —
    "lookup refused, fail closed"; the expected volume's info rides with
    `fs_uuid: null`, labeled as the expectation;
  - `not_found` (`reason: no_inventory_row_for_path`) — the honest
    non-answer, never an error.
  The response guards enforce the gate as SHAPE rules: a non-ok kind naming
  `volume_key` (a guessed drive), a contested result carrying a record, a
  record not echoing the queried path, a mismatch/unknown without claimants,
  or an `ok` without its verified record is a `contract_violation` and never
  renders. A path outside every registered mount answers `404
  unknown_volume` (typed degraded banner).
- **Per-volume browse + reconciliation (§7.7):** `listVolumeFiles(key)`
  (nested `volume` info; unknown key → honest `volume: null`) and
  `getReconciliation()` render the inventory rows (path/category/owner/
  size/mtime/hash state/last verified) and the LATEST SINGLE persisted scan
  report (`{generated_at, report, source}` — read from the inventory's
  `inventory_scan_applied` audit event, NOT a per-volume list): new/changed/
  unchanged/missing counts, the drift list with `missing` = the §7.7 orphaned
  view (with the explicit `drift_truncated`/`drift_total` honesty fields),
  hash-verified vs hash-unverified counts. `report: null` = the honest
  unknown (no scan ever applied).
- **Scan-ingest:** `POST /explorer/scan-ingest` is R2-gated scan ingestion —
  not a UI concern, never called.

## 4c. Audit history wiring (SPR2-A6-07, integrated route 6 — ARCHITECTURE §13 #10)

The Audit view consumes `GET /api/v1/audit` in BOTH modes. The pins mirror
the shapes **live-probed** on main (TestClient over `controlplane/app.py`
route 6 — see the SPR2-A6-07 evidence log):

- **Merged two-source feed:** events from the volume registry AND the
  dependency registry, newest-first, discriminated by `source` — the
  notification store is NOT part of this surface (probed; the view states
  that, and a third source value fails closed in the guard).
- **Filters travel as query params:** `volume_key` (unknown key → 404
  `unknown_volume` → typed degraded banner, never a guessed feed),
  `category` (FREE-FORM TEXT — the filter is a text input with suggestions,
  not a closed select; an unknown category is the honest empty feed, and a
  raw `category=''` is a match-nothing equality filter the typed client
  never sends), `limit` (25/50-default/100/500 select; violations → 400
  `bad_request`, validated BEFORE the handler — probed).
- **Truncated/limit honesty:** the summary line always shows
  `count`/`limit`; when the API sets `truncated`, a dedicated note explains
  more events exist beyond the cap (never a silent cut). Envelope
  integrity (count == events length, count ≤ limit, newest-first order) is
  guard-pinned — drift fails closed.
- **Source discriminator rendering:** `volume_registry` rows show
  `volume_id N`, `dependency_registry` rows show `volume_key fs:…` (the
  split the models encode); a null reference renders as the honest
  registry-level event label. `details` renders the PARSED JSON object
  verbatim (Q7 adopted) inside a disclosure, never re-derived.

## 4d. Sign-in and session handling (SPR2-A6-08, integrated auth gateway SPR2-A0-07)

In **http mode** the shell first reads `GET /api/v1/health` (public route)
and branches on its auth posture:

- `auth_enabled: false` (no session store on the API — the legacy
  unauthenticated surface): no sign-in; the views load and a persistent red
  **"Authentication is disabled"** banner shows the API's
  `auth_posture_note` verbatim.
- `auth_enabled: true`: a **Sign in** screen (subject + credential) is shown
  before any view; no data request is issued until a session exists. On
  success the views load and every request carries
  `Authorization: Bearer <token>`. The header shows "Signed in as …" + the
  session expiry and a **Sign out** control.
- health fails (unreachable / drift): a degraded "cannot tell whether
  sign-in is required" state with **Retry** — no views, no sign-in.
- **health 503 (any registry dependency down) locks the console** (SPR2-A8-20
  F-5, deliberate fail-closed): the screen says "API dependencies
  unavailable — sign-in disabled until health recovers" with **Retry**. No
  one can sign in and no view is shown until `/api/v1/health` answers 200
  again — the UI does not guess the posture from the 503 envelope.
- **posture contradiction** (SPR2-A8-20 F-1): if health says auth disabled
  (or omits `auth_enabled`) but a data route answers 401 without a bearer,
  the shell re-reads health ONCE; if it still says disabled it fails closed
  ("posture and gate contradict each other") with manual **Retry** only —
  never an automatic health ↔ data loop.

**Mock mode** is unchanged: no health read, no sign-in (auth is not
applicable — `createDefaultAuthApi` returns `null`).

Session-end handling:

| Event | Result |
|---|---|
| any **401** from a gated route for the current bearer (`expired`, `revoked`, `unknown_session`, …) | token cleared → sign-in with "Your session ended — <reason>" |
| **403 `forbidden` + `details.reason: role_not_permitted`** for the current bearer (ADR-0008 console role gate; **server side pending SPR2-A0-10**) | token cleared → sign-in with "This account is not permitted to use the admin console." + ONE best-effort `POST /auth/logout` with the ended token (outcome ignored; ADR-0008 "then sign out") — no automatic re-login |
| any other 403 | the view's refusal banner — the session is kept (SPR2-A8-20 F-3) |
| 503 on a gated route (`store_error`, role resolver fault) | the view's degraded banner (session kept) |
| Sign out | `POST /api/v1/auth/logout` with the bearer; local state is cleared **even if the call fails** (the notice then says the server did not confirm the revocation) |
| login 401 / 400 / 429 / 503 | inline error (aria-live): not accepted + reason / rejected / "wait N seconds" (Retry-After) / "Sign-in unavailable" (`verifier_not_configured`, `store_error`) — never a fake success |

**Token storage — memory only.** The bearer lives in a private field of the
module-level `AuthSessionStore` (`api/auth.ts`). It is never written to
`localStorage`, `sessionStorage` or cookies, never put in a URL, never logged
and never rendered; `login()` moves it straight from the response into the
store and returns only session metadata. **Reloading or closing the tab
therefore signs you out of the console — sign in again** (the server-side
session stays valid until it expires or is revoked). The credential field is
cleared as soon as the login request settles. Login/logout are the only
POSTs the UI issues and live in `api/auth.ts`, not on `OlympusAdminClient`
(which stays GET-only). Auth calls send `credentials: 'omit'` and
`cache: 'no-store'`.

Running against an auth-enabled API (development; the real credential
verifier is deployment-side and R2/Pi-gated, so locally a store without a
verifier answers login with 503 `verifier_not_configured` — the UI shows
"Sign-in unavailable"):

```powershell
# terminal 1 — API with the session gate active (temp session DB; loopback only)
$env:OLYMPUS_SESSION_DB = "$PWD\tmp\sessions.db"
python -m uvicorn controlplane.app:create_app --factory --host 127.0.0.1 --port 8080

# terminal 2 — UI in http mode (same as §4)
$env:VITE_API_MODE = "http"; $env:VITE_API_BASE_URL = "http://127.0.0.1:8080"
node node_modules/vite/bin/vite.js --configLoader native --host 127.0.0.1
```

Note: the API installs no CORS middleware (ADR-0003); a browser on a
different origin than the API cannot read its responses (the `Authorization`
header additionally triggers a preflight). Serve same-origin (reverse proxy)
for real use.

## 5. Views (read-only; ARCHITECTURE §13 command center mapping)

| View | §13 section | What it renders | Reconciled honesty notes |
|---|---|---|---|
| Volumes & drives | §13 #3 | All five registry states (one fixture each), state-machine legend with the nine legal transitions, allocation summary (media/backup/reserve/unallocated — or "unknown" when capacity is unknown), **per-volume §7.9 dependency list (LOW-1 wiring)**, merged audit trail (both registries, source column, free-form categories, truncation flag) | `thresholds`/`guard` are null everywhere (Q4) → rendered as explicit "unknown" states, never fabricated; /dev hints labelled "runtime hint, not identity" |
| Storage Explorer | §13 #4 | **§7.6 file→drive locate by path with first-class identity verdicts**: `ok` names the verified drive (friendly name + volume key + scan-time fs-UUID evidence); `identity_mismatch` (swapped disk or CONTESTED path) names NO drive as the answer but lists every claimant (a contested result carries no record; a single claimant's row shows as EVIDENCE); `identity_unknown` is a refused, fail-closed result; `not_found` is the honest non-answer; plus the §7.7 per-volume inventory browse and the LATEST-single-report reconciliation/orphan view (drift stays visible — a scan never deletes) | **RECONCILED (SPR2-A6-05-r1/r2)** with the merged SPR2-A0-06 API — nested `result` envelope, 4-member kind vocabulary served verbatim, probed reason strings, guard pins against guessed drives (A8-11 §5.2 resolved; live-probe verified, see §4b + evidence log). `POST /explorer/scan-ingest` is R2-gated, never called. "A path alone never proves location" note retained |
| Audit history | §13 #10 | **Integrated merged audit feed (`GET /api/v1/audit`, route 6)**: two-source events (volume_registry + dependency_registry) newest-first, `volume_key`/`category` filters, `limit` select (API default 50, max 500), `count`/`limit`/`truncated` honesty, source-discriminator volume references, parsed-JSON `details` verbatim (Q7) | INTEGRATED + live-probed (SPR2-A6-07, §4c): unknown volume_key → 404 `unknown_volume` typed banner; limit violations → 400 `bad_request` BEFORE the handler (probed ordering); unknown/empty category → honest empty feed; a third source value fails closed in the guard (the notification store lives on route 10's feed, not here) |
| Admission status | §13 #8 | Active policy (§9.4 conservative caps + benchmark-evidence gate), decisions with outcome chips, machine-readable reasons, §9.2-ordered actions, alternative offer, retry advisability, evidence-quality banner (mock fixtures) | Decision/policy stores DEFERRED server-side; the §9.4 defaults + benchmark gate are the honest active state; the evaluate POST is never called by the read-only client |
| Alerts | §13 #9 | **Live notifications feed (SPR2-A6-04)**: severity/source/state filter selects, page size + offset paging with the exact `total`, GENERAL-audience messages rendered verbatim (`[redacted]` as served), dedup counts, ack stamps, `aria-live` region | INTEGRATED (Q8 answered, SPR2-A0-05): consumes `GET /api/v1/notifications` in both modes; ack/resolve remain visible-disabled stubs with the ADR-0005 note ("mutations stay disabled until authentication exists"); honest empty + degraded states |
| Backup status | §13 #7 | Per-user quota bar, freshness state, folder versioning summaries ("keep forever" fail-closed defaults), bidirectional-deletion default off, retention policy with approval attribution (mock fixtures) | `/backup/users` DEFERRED (needs Syncthing telemetry + policy store); pruning is R3 — never offered, not even as a stub |
| Media status | §13 #6 | Seven authored services with pinned images + loopback ports, `not_deployed` runtime state, mock download queue, last throttling plan with §9.3 ranks | `/media/status` DEFERRED (authoring only, Pi-gated); plans labelled display-only |
| Roles & visibility | §6 | Six roles (`role_id`) with exact per-domain capability sets (served sorted), the §6 grant rule verbatim, the **38-cell §6 transcription** (`/identity/capabilities`, Q13), per-surface capability checks as placeholder table | Grant records are NOT served (deferred) — the view says so instead of rendering fixtures; open questions flagged as identity Q1/Q2, not decisions |

**Global UX rules honored (A6 role "Must not" list):** no success state before backend
confirmation (nothing mutates); uncertainty and missing telemetry are always visible
(`null` → "unknown", degraded banners); no destructive action exists (not even with
confirmation — that is the later impact-preview + confirmation work); private backup
filenames appear only in owner-scoped fixture rows and the Roles view states the §6 rule
that no role may browse another user's private data without an explicit audited grant.

## 6. Contract source map (summary)

The complete per-type mapping with citations lives in **`api/CONTRACT.md` §2**
(the reconciled authoritative document). Highlights:

| UI type(s) | Source contract |
|---|---|
| `VolumeRecord`, `VolumeState`, `VOLUME_TRANSITIONS`, `AllocationSummary` | `storage/registry.py` / `storage/allocation.py` (storage/README.md §4–§5); reconciled envelope rules from `controlplane/models.py` |
| `ThresholdLevel`, `ThresholdBehaviors`, `THRESHOLD_BEHAVIORS_BY_LEVEL`, `ThresholdDecisionView`, `MountSafetyDecisionView` | `storage/thresholds.py`, `storage/mount_guard.py` — vocabularies only today (Q4: nothing serves a decision) |
| `AuditEvent` (two-source union), `AuditResponse`, free-form `AuditCategory` | both registry DDLs via `controlplane/models.py`; amendment in controlplane/README.md §4; `details` parsed (Q7) |
| `DependencyRecordView`, `DEPENDENCY_CATEGORIES`, `DEPENDENCY_STATUSES` | `storage/dependencies.py` §7.9 registry via `controlplane/models.py` (Q6 answered — draft replaced) |
| `RoleId`, capability id lists, `RoleView` (`role_id`), `CapabilityCellView` | `identity/model.py` via `controlplane/models.py` (§3–§4; 38-cell transcription, Q13) |
| `BackupAccessGrantView` | `identity/grants.py` (type + guard only — grant records not served yet) |
| `AdmissionOutcome`, `ProtectionAction`, `Reason`, `AlternativeOptionView` (+ §9.4 invariant), `Decision` | `monitoring/decision.py` |
| `WorkloadClass`, priority order, `AdmissionPolicyView` (17 of 18 fields — LOW-3) | `monitoring/policy.py` |
| `MetricStatus`, `ReadingView`, snapshot fields, `AdmissionEvaluateResponseView` (snapshot echo, Q5) | `monitoring/readings.py`, `monitoring/snapshot.py`, `controlplane/models.py` |
| `VersioningType`, `FolderPolicyView`, `UserBackupPolicyView`, `RetentionPolicyView`, `BackupUserStatusView` | `backup/policy.py`; §8 stale-detection plan (ASSUMPTION; endpoint deferred) |
| `MediaServiceStatusView`, `ThrottlingStepView/PlanView`, `DownloadQueueItemView` | media/README.md §1–2, §6; `media/throttling.py`; queue = ASSUMPTION (endpoint deferred) |
| `FileRecordView`, `LocateKind`/`LocateResultView`, `ExplorerSearchResponseView`, `ExplorerFileListResponseView`, `ReconciliationSummaryView`, `ExplorerReconciliationResponseView` | **RECONCILED (SPR2-A6-05-r1/r2)** with the merged SPR2-A0-06 API: `controlplane/models.py` envelopes + `storage/inventory.py` §11 semantics, live-probe verified — see CONTRACT.md §2.8 |
| `NotificationRecordView`, `NotificationListResponseView`, `NOTIFICATION_SEVERITIES`/`_STATES`/`_RULE_SOURCES` | **integrated (SPR2-A0-05)** — `monitoring/alerts.py` store via `controlplane/models.py`; ADR-0005 audience rule (`message` = `Audience.GENERAL` rendering, `[redacted]` sensitive params, R7-1) |
| `ApiErrorBody`, `API_ERROR_CODES` | **adopted** — `controlplane/models.py` `ErrorResponse` + `app.py` `_HTTP_CODE_MAP`; ADR-0005 adds `mutations_disabled`/`unknown_notification`; `contract_violation` stays client-side |

## 7. Accessibility baseline

Unchanged from SPR1-A6-01 (verified in code): semantic HTML (one `<h1>`,
per-view `<h2>`, `<nav aria-label>` + `aria-current`, skip link,
`<table>` with `<caption>`/`<th scope>`, `<dl>` metadata, `<details>` audit
disclosure, `<ol>` for the ordered §9.2 actions); keyboard-operable native
controls with visible disabled reasons; `role="status"` loading regions,
`role="note"` notices/banners, `aria-live` alerts feed, `role="progressbar"`
capacity bar; contrast ≥ WCAG 2.1 AA pairs; `:focus-visible` outline never
removed; `prefers-reduced-motion` honored. New in SPR2-A6-02: the shared
`ProblemNotice` degraded banner is a `role="note"` element so screen-reader
users hear the degraded state and the no-fabrication guarantee, and the
dependency table follows the same `<caption>`/`<th scope>` pattern.

## 8. Tests (`pnpm test` — vitest 4.1.12, jsdom, threads pool)

| Suite | Coverage |
|---|---|
| `tests/api/contract-roundtrip.test.ts` (62) | Fixture → guard → serialize → guard round-trips; enum/vocabulary inventories pinned to the published sources (5 states, 9 transitions, threshold behavior matrix incl. always-true `allow_existing_streams`, 3 outcomes, §9.2 order, 8 workload classes in §9.3 order, 30 reason codes, 11+11 capability ids + 38 cells, 6 dependency categories, 3 dependency statuses, **3 notification severities / 3 lifecycle states / 5 rule-matrix sources**); reconciled envelope pins (`count`, `AuditResponse` fields, dependency field names, identity `role_id`/`grant_rule`, **notification `count`/`total`/`limit`/`offset`**); **all five LOW-2 guard-gap rejections** (role id, service name, shallow backup folders, plan reason codes, direct-play-vs-bitrate invariant); honest-nulls pins (detail without inline audit, allocation null on unknown capacity); **ADR-0005 redaction pins** (`[redacted]` in the GENERAL renderings, never raw params); **RECONCILED §11 locate pins (probed shapes: ok `identity_verified` + verified claim; single-claimant mismatch/unknown carrying the claim as evidence; contested `path_claimed_by_multiple_volumes` with NO record; `no_inventory_row_for_path`)**, plus drift rejections (guessed drive, contested-with-record, record not echoing the path, mismatch without claimants, ok without record, ok with contradicting volume info/contenders); **audit envelope pins (SPR2-A6-07: count==events.length, count≤limit, newest-first order, two-source discriminator (third source fails), truncated boolean; live per-field 400 limit details incl. validation-before-handler ordering; `category=''` equality match-nothing; merged mock feed provenance)**; mock adapter routing (state filter, merged audit merge/sort/truncate, unknown volume, bad audit limit → `bad_request` exactly like the live API — LOW-A, **notifications filters/paging/validation incl. `validation_error` and `bad_request` envelopes**) |
| `tests/api/client.test.ts` (19) | Typed client over the mock adapter on the reconciled routes; state-filter validation; merged audit provenance; **audit feed with the real API filters (`listAudit`: default limit 50 echo, category/volume_key filters, limit+truncated pair, empty filters omitted on the wire, unknown volume → `unknown_volume`)**; **notification paging/filters with the API constraints**; **explorer locate by path incl. all four §11 verdicts (probed reasons) + per-volume files + single latest reconciliation report**; identity roles+capabilities; validating-wrapper pass-through; HTTP adapter with **injected fetch only — no real network**: URL joining, error-body → typed problem, transport failure → `unavailable`; `ApiProblem` shape |
| `tests/api/transport.test.ts` (31) | The real transport path with fetch-mock serving the RECONCILED shapes incl. error envelopes: end-to-end GET surfaces; **audit feed (SPR2-A6-07: filters-in-URL assertion + empty-omission, envelope drift fail-closed — count mismatch, count>limit, oldest-first order, third source, raw-string details — and `bad_request`/`unknown_volume` mappings)**; **explorer success (all four verdicts + path-in-URL assertion + ok evidence-pin) + `validation_error`/`unknown_volume`/`unavailable` envelopes + drift fail-closed (a guessed drive on a refusal, a refusal without its expectation echo, a contested record-privileging, missing claimants, an ok without record, a verdict outside the §11 vocabulary, a file record without identity evidence) + per-volume/LATEST-single-report reconciliation envelopes + drift_total honesty**; **notifications success + filters-in-URL assertion + `validation_error`/`bad_request`/`unavailable`/`schema_error` envelopes + ADR-0005 vocabulary pin**; GET-only + Accept + query assertions; 404 `unknown_volume` + deferred `not_found`, 405 → `bad_request`, non-JSON body fallback; contract drift → `contract_violation` (state value, missing `count`, missing `source`, unknown `role_id`, draft dependency shape, notification drift, unpinned endpoint); config selection (`resolveApiMode` mock default incl. typo safety; http without base URL → fail-closed `unavailable`; same-origin empty base) |
| `tests/api/auth.test.ts` (27) | **SPR2-A6-08 auth module + bearer transport:** health/login/logout guard drift pins (posture fail-closed, `token_type` literal, token never echoed in drift messages), API error vocabulary; login outcomes for 200/401/400/429 (Retry-After header + details fallback)/503 (`verifier_not_configured`, `store_error`)/network; bearer absent when signed out and present once signed in on the SAME client (read per request); 401 → `session_ended` + token cleared; stale-session 401 ignored; 401 without bearer → `auth_required`; 403 `role_not_permitted` → `not_permitted` + cleared, no re-login (ADR-0008, mocked — pending SPR2-A0-10); gate 503 keeps the session; logout revokes with the bearer and clears even on network/503 failure; mode wiring (mock → no auth API, http w/o base → fail closed); **no persistence/logging:** `Storage.prototype.setItem/getItem` never called, both storages empty, `document.cookie` empty, no console call contains the token or credential, `JSON.stringify(store)` has no token |
| `tests/views/auth-shell.test.ts` (19) | **SPR2-A6-08 shell gating:** mock mode never shows sign-in; auth disabled → no sign-in + persistent posture banner (verbatim note) + no bearer; auth enabled → sign-in before any view (no data request), labelled inputs + aria-live region; sign-in → views with the bearer on every data request; credential cleared after success AND failure; submit disabled while pending (one login only); 429 "Wait 60 seconds"; 503 `verifier_not_configured` / `store_error` → "Sign-in unavailable"; 401 mid-session → "Your session ended — expired"; 403 → "This account is not permitted…" with exactly one login; sign-out (server-revoked and failed-call variants); health 503 → degraded posture state + Retry; token absent from the DOM and storage |
| `tests/views/views-smoke.test.ts` (37) | Every view mounted with the mock client: nav switching (`aria-current`, **8 sections incl. Audit history**), all five states + state-machine legend, **honest unknown rendering** (thresholds/guard/allocation nulls), **dependency table (LOW-1)**, merged audit with sources + free-form categories, disabled mutations with reasons, admission/backup/media fixtures, reconciled Roles view (grant rule + 38 cells + deferred-grant note), **plan-timestamp contract note instead of "generated never" (LOW-C)**; **AlertsView wired to `/notifications` in both modes** (12-record feed, verbatim `[redacted]` messages, ADR-0005 stubs ×13 with gating note, filter + paging interactions with honest totals, honest empty state, degraded banner without `mutations_disabled`); **ExplorerView RECONCILED to the merged SPR2-A0-06 API** (verified locate with identity evidence; identity_mismatch first-class — no ok-card, expectation labeled "shown for context", claim-evidence row, contested CONTESTED marker + remove_volume copy; identity_unknown refused via the /srv/pending expectation with the unknown_volume contrast; single latest reconciliation card with drift/orphans; degraded banner; **http-mode render smoke proving the reconciled envelopes travel the validating HTTP transport**); **AuditView wired to `/audit` (SPR2-A6-07)** — two-source chips + no third source rendered, source-split volume references (`volume_id N` vs `volume_key fs:…`), parsed-JSON details verbatim, count/limit summary, **truncated note on a capped feed**, honest empty feed for an unknown category, typed `unknown_volume` degraded banner, http-mode render; **degraded-state banners** (503 `unavailable`, `schema_error`) with no fabricated content; **http-mode render smoke** (fetch-mocked integrated API): live banner, volumes + dependencies + audit + notifications through the http path, deferred surfaces as degraded banners |

`pnpm run check` (svelte-check, strict) additionally type-checks all `.ts` and `.svelte`
sources: 0 errors, 0 warnings.

## 9. Raspberry Pi static-hosting note

The build output (`dist/`) is **plain static files** (`index.html` + hashed
assets, no SSR, no server runtime). Planned hosting: served same-origin by
the platform's reverse proxy/service alongside the control-plane API
(ADR-0003 §3 — the API installs no CORS middleware on purpose), from a
read-only directory on system storage — the UI process model is "files on
disk", matching ARCHITECTURE §5 ("Reverse proxy — unified entry point",
LAN/Tailscale only) and §14 (no public exposure; admin UI reachable only
through the gateway's access rules). ≈55.3 kB gzip total (JS 52.03 + CSS 2.96 +
HTML 0.31) is comfortably light for LAN delivery.

Operational notes for the deployment task:

- Serve over the reverse proxy; the UI must never be exposed publicly. The
  API's session gate (SPR2-A0-07) must be active (`OLYMPUS_SESSION_DB` +
  the deployment verifier) — with it disabled the UI shows a persistent
  AUTH DISABLED banner and the API stays loopback/admin-path-only. Console
  authorization (ADR-0008, `platform_administrator` only) is pending
  SPR2-A0-10 server-side.
- On the Pi the natural wiring is same-origin: `VITE_API_MODE=http` +
  `VITE_API_BASE_URL=""` (empty → requests resolve against the serving
  origin). A cross-origin setup would need a CORS decision — out of scope by
  design (ADR-0003 §1).
- `dist/` is reproducible from the committed sources with the pinned
  toolchain (§3); `node_modules/` stays gitignored. No secrets exist in this
  package (fixtures are synthetic; the session bearer exists only in the
  tab's memory at runtime — §4d).
- In http mode the shell reads the API's auth posture; when auth is
  disabled the persistent banner states it with the API's own note.

## 10. What this UI deliberately does NOT do

- No mutations of any kind (no approve/eject/allocation/ack/queue endpoints
  in the client; GET only — the evaluate POST is never called).
- No destructive-action UI — the impact-preview + confirmation flow is a
  later task; adding any destructive control before that flow exists is
  forbidden by the role.
- No fabricated telemetry: `thresholds`, `guard`, unknown-capacity
  allocation and the deferred surfaces render as unknown/degraded states,
  in mock mode as well.
- No persistent sign-in: the session token is kept in memory only, so a
  reload requires signing in again (§4d). No "remember me", no token in
  storage, cookies or URLs.
- No grant-record rendering (the API does not serve them yet — the view says
  so; the type + guard are ready for the gateway task).
