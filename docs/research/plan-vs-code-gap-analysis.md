# Plan-vs-Code Gap Analysis — SPR2-A1-03 (owner request)

- **Agent:** A1 Repository Scout (`a1-scout`, audit mode)
- **Date:** 2026-12-22 (UTC+06:00)
- **Risk class:** R0 (read-only + one report file). The only write is this report; no commits, no
  installs, no network mutations, no device operations.
- **Question answered:** "Is there any development left?" — answered phase-by-phase against the three
  planning documents, with the actual integrated code as the source of truth (STATUS.md claims were
  **verified by reading code and re-running suites**, not trusted).

## 1. Method and evidence

- Re-read `docs/OLYMPUS_MONs_DEVELOPMENT_PLAN.md` (§3–§19) and
  `docs/OLYMPUS_MONs_ARCHITECTURE.md` (§4–§20) (in context from SPR0/SPR1 sessions; unchanged
  since — verified by re-reading key sections).
- Walked every module: `storage/` (12 files, ~6,000+ lines), `identity/` (5 files),
  `monitoring/` (7 files), `media/` (4 code files + compose/env), `backup/` (5 files),
  `controlplane/` (app.py 1,109 lines + models.py), `platform/` (validator 730 lines + templates),
  `admin-ui/` (7 views, 10 API files, 121 vitest tests).
- **Re-executed every suite** (system Python 3.14.6; controlplane with the documented
  `PYTHONPATH` wheel tree; admin-ui vitest under Node 24.19.0): storage **377/377 OK**,
  identity **138/138 OK**, monitoring **251/251 OK**, media **155/155 OK**, backup **237/237 OK**,
  controlplane **136/136 OK**, platform **86/86 OK**, admin-ui **121/121 OK** = **1,501 green,
 measured 2026-12-22**. Dual-runtime spot-check: storage 377/377 **also OK under bundled
  Python 3.12.14**. Tags verified: `v0.1-m2-storage` … `v0.8-authoring-complete` (8 tags).
- Every claim below carries a file path (+ line where useful). Labels: **[V]** verified by direct
  execution/reading, **[I]** inference from code/docs, **[U]** unverified (needs Pi).

## 2. Answer in one paragraph

**No — development is not finished, but what remains is narrowly defined.** The authoring phase
(`v0.8-authoring-complete`) is real: every module's *decision/model/contract* layer exists, is
tested (1,501 green), and independently reviewed (28 A8 gates). What remains splits into three
buckets: **(A) a small authorable backlog** — surfaces the plan itself defers to "later tasks"
(explorer search endpoint serving the already-integrated inventory model, eject-workflow UI,
notification-emission wiring, decision/policy stores, Recovery-center and Settings views, a systemd
unit for the control plane, plus one test-infra defect found in this audit); **(B) everything the
plan explicitly gates on the Pi** — Phase 0/1, all executors (eject unmount, migration copy,
telemetry collectors, restore), runtime validation of every image pin, benchmarks; and
**(C) owner-gated R2/R3 enablements** (notification mutations, auth gateway, SMB activation).
STATUS's claim "REMAINING WORK IS DEPLOYMENT-PHASE ONLY" is **overstated by exactly bucket (A)**
— those items are authorable now and were deferred by briefs, not by hardware.

## 3. DEVELOPMENT_PLAN phase-by-phase classification

| Phase (plan ref) | Class | Verified state | Missing layers (exact) |
|---|---|---|---|
| §3 Phase 0 — host/drive discovery | **PI-GATED** | Nothing executed on hardware; no hardware facts gathered (SPR0 report §5). | Entire phase. Owner direction defers M0/M1 to deployment (STATUS "operating mode"). |
| §4 Phase 1 — OS hardening | **PI-GATED** | No host config authored (no systemd units, no firewall/SSH runbook artifacts in repo). | Entire phase; a deployment-conditional runbook/unit files would be authorable-now docs (backlog P3). |
| §5 Phase 2 — container platform | **PARTIAL** | Compose authored for media (7 pinned digest-ref services, `media/compose.yaml`, `.env.example`, validator 155 tests incl. throttling+transport) and platform (`platform/compose.yaml`, `Caddyfile.template`, validator 86 tests: loopback exposure, no docker socket, unix-socket upstream, hardening, Seerr-standalone rule at `platform/validate_platform.py:46-47,586-616`). | Execution/validation of any compose (no Docker on dev host — [V] SPR0 §4.2); service-group networks exist on paper only; secrets store = placeholder env (real secret handling R2); monitoring stack not composed (open decision). |
| §6 Phase 3 — storage foundation | **DONE** (software track) | Registry v1 + stable identity + discovery (`lsblk`/`blkid` adapter) + classification + allocation + thresholds + dependencies + mount/write guard + eject coordinator + migration preflight + file-inventory model — 377 tests, both runtimes ([V]). | Quota enforcement at filesystem level (plan §3C "where supported") is deliberately out of scope of the registry; scan *walker* and scan *scheduler* are Pi-gated host services (storage/README.md:73,911-914). |
| §7 Phase 4 — identity | **PARTIAL** | Role/capability model + grants + audit + session store (create/validate/revoke/revoke-all, audited) — 138 tests ([V], `identity/sessions.py:1-36`). | **Gateway/auth service** (R2): no middleware anywhere — the API is unauthenticated (`controlplane/README.md:51-53`); capability *enforcement at surfaces* absent (Q1/Q13 deferred); admin MFA, login rate limiting = deployment. Sessions model is the substrate, consumed by nothing yet. |
| §8 Phase 5 — admin command center + Storage Explorer | **PARTIAL** | Admin-ui scaffold (Svelte 5, 7 views, GET-only client, 121 tests); controlplane 13 routes + OpenAPI, fail-closed (136 tests) — [V]. | Explorer **endpoint** not served (route `/api/v1/explorer/search` deferred — `controlplane/README.md:193`) even though the §7.6/§7.7 inventory **model is now integrated** (`storage/inventory.py:1-39`) — the README line "the indexer does not exist yet" is stale re: model, accurate re: walker+endpoint; **Recovery-center view missing** (§13 item 11 — no `RecoveryView.svelte` in `admin-ui/src/views/`); **Settings view missing** (§13 item 12); eject-preview rendering "not yet" (`admin-ui/api/CONTRACT.md:44`); decision/policy stores not implemented (`controlplane/README.md:194-195`); same-origin UI serving (ADR-0003 §3) not done. |
| §9 Phase 6 — safe eject + migration | **PARTIAL** | Eject: request/scan/classify/decide/authorize state machine + fail-closed classification + read-only lsof probe — but "**The coordinator never unmounts**" (`storage/eject.py:18-22`); `REQUIRED_HOST_STEPS` tuple (`eject.py:78-84`) names the 5 steps the Pi-gated host service must perform. Migration: capacity/identity preflight + approval-token-protected `SourceDeletionAction` (DATA ONLY; `migration.py:15-17,26-30`) — 97+97 tests in `tests/storage/test_eject.py`/`test_migration.py` ([V]). | Eject **executor** (flush→sync→verify→unmount→confirm) — PI-GATED; migration **copy/verify engine** — PI-GATED; eject UI workflow rendering — authorable-now (P1); controlplane routes for eject request/authorize (beyond preview) — future briefed R2/R3 task. |
| §10 Phase 7 — media services | **PARTIAL** | Compose authored with survey-corrected pins (Radarr stable `7.0.3.10918-ls331` — `media/README.md:47-53`); throttling planner + transport *interface* with in-memory FakeTransport ([V], `media/transport.py:3-13`: "No real client is implemented here on purpose"). | **Request-to-playback integration code does not exist** — no Seerr/Radarr/Sonarr/Prowlarr/Bazarr/qBittorrent API clients anywhere (grep: service names appear only as image names in validators, `media/validate_compose.py:52-58`) — Pi-gated by brief; library paths = env placeholders; download staging/import workflow absent; partial-media ("in progress") state absent (§8.3); notifications wiring absent (FakeTransport only, `media/transport.py:126-175`). |
| §11 Phase 8 — backup services | **PARTIAL** | Compose (Syncthing/SMB) + `smb.conf.template` with guest-off/hardening invariants (23 backup tests incl. `test_smb_template_invariants.py:82-253`); retention policy model fail-closed (no approved policy ⇒ no deletion); recovery manifest/restore-plan model (1,440 lines, `backup/recovery.py:1-60`) — 237 tests [V]. | Syncthing **telemetry adapter** (Pi-gated, `backup/README.md` §8 plan); restore/backup **executors** (explicitly absent: "no backup execution, no file copying" `recovery.py:13-20`); retention **pruner** (R3 owner-gated); per-user provisioning; versioned PC backup client selection open (`backup/README.md` §11, Pi-gated selection). |
| §12 Phase 9 — resource manager + admission | **PARTIAL** | Admission engine + conservative §9.4 policy + §9.3 priority + snapshot/readings models + throttling plan + decision mapping — 251 tests [V]; served by `POST /api/v1/admission/evaluate` (pure) [V]. | **Telemetry adapters absent by design** (`controlplane/README.md` Q4: thresholds/guard always null, "no telemetry path"); measured baselines (§9.5) — Pi-gated; stream-admission enforcement point (media runtime) absent; **decision/policy stores** absent (Q3/Q8 amended-deferred). |
| §13 Phase 10 — monitoring, audit, recovery | **PARTIAL** | Alert rules matrix + NotificationStore (dedicated DB, redaction, dedup, ack/resolve, audit) + channels **interface** (no network code — `monitoring/alerts.py:8-32`) + recovery manifest model; audit API merged across registries [V]. | Notification **emission call-sites** (nothing emits: grep over storage/backup/media finds only the FakeTransport string appends and recovery's DB-item references); **metrics collectors** (Pi); **channel delivery** (interface only); watchdog config; config/DB **backup execution** (Pi-gated owner-approved — `recovery.py:13-20`); replacement-host rehearsal (Pi); mutation **enablement** (R2 owner-gated, code fail-closed — ADR-0005). |
| §14 Phase 11 — performance/failure testing | **NOT STARTED** | All tests are unit/fixture tests on the dev host. No benchmark harness, no failure-injection scripts, no target test plan authored. | Entire phase (Pi-gated); test-*design* authoring is possible now (P3). |
| §15 Phase 12 — production readiness | **NOT STARTED** | — | Entire phase (deployment). |

**Counts: DONE 1 · PARTIAL 8 · PI-GATED 2 · NOT STARTED 2** (13 phases §3–§15).
§16 priorities: P0 largely authored except host inventory/restore-execution; P1 storage/identity/
dependency/threshold done, explorer/eject-execution/services partial; P2 engine layers done,
executors/collectors pending; P3 (forecasting, duplicate detection, advanced device mgmt,
off-site automation) — **not started**, correctly last.
§17 milestones: M2 software-complete; M3 substantially authored; M4/M5/M6/M7/M8 authored-to-
groundwork depth; M0/M1/M9 deferred-not-started. §19 definition of done: every runtime-flavored
criterion is unmet (and unmeetable) until deployment — the *code-level* counterparts all exist.

## 4. ARCHITECTURE §4–§20 classification

| Section | Class | Note |
|---|---|---|
| §4 high-level architecture | PARTIAL | Proxy authored (Caddyfile, loopback, unix-socket upstream — `platform/validate_platform.py:38-47`); platform services = libraries, not running services; managed volumes = registry model only. |
| §5 application stack | PARTIAL | 9 of 11 rows authored in compose/templates (Jellyfin→qBittorrent, Syncthing, SMB template, Caddy proxy); **"optional versioned backup service" not selected** (open decision); **monitoring stack not composed**. Selection criteria (maintenance/ARM64/security/footprint) discharged by `docs/research/arm64-image-survey.md` + per-README pin tables. |
| §6 identity | PARTIAL | Model/grants/sessions done; enforcement, user management UI flows (RolesView is capability-table rendering), MFA absent. |
| §7 storage | PARTIAL | 7.1–7.5 + 7.9 engine/registry DONE; 7.6/7.7 model DONE, walker/indexer service PI-GATED, **UI still mock** ([e] below); 7.8 coordinator DONE, executor PI-GATED, UI workflow missing; 7.10 preflight DONE, engine PI-GATED. |
| §8 media | PARTIAL | Compose + planner; §8.2 download workflow = interface only; §8.3 partial-media state unauthored. |
| §9 resources | PARTIAL | Engine done; admission enforcement + measured policy pending (§9.5). |
| §10 backup | PARTIAL | Policy/recovery models done; runtime services/quotas/restore absent. |
| §11 reliability | PARTIAL | Compose isolation + mount-guard logic + recovery manifest done; watchdog absent; boot volume-validation = plan invariant in model (`recovery.py:47-55`). |
| §12 monitoring | PARTIAL | Rules+store done; collectors/delivery absent. |
| §13 command center | PARTIAL | 10 of 12 required sections have views or are served; **Recovery center (11) and Settings (12) views missing**; audit history only inside Volumes view. |
| §14 security | PARTIAL | Auth-free-by-design posture, loopback-only templates, no docker-socket, no-new-privileges, cap_drop ALL, no secrets in repo ([V] validator rules); enforcement/auth/MFA/firewall = deployment. |
| §15 data ownership | PARTIAL (model DONE) | Ownership encoded in models (secret locations demand encryption; no secret values ever — `recovery.py:31-46`). |
| §16 operational policies | PARTIAL | Runbook-level docs in module READMEs; update automation absent. |
| §17 acceptance criteria | **PI-GATED** | Every criterion requires the runtime. |
| §18 risks/mitigations | PARTIAL | Mitigations encoded where code-level (mount guard, preflight, fail-closed stores); hardware mitigations pending. |
| §19 implementation sequence | N/A | Pointer to the plan. |
| §20 final decisions | **DONE** | All 14 decision areas encoded in ADRs/models (runtime verification pending). |

**Counts: DONE 1 (§20) · PARTIAL 14 · PI-GATED 1 (§17) · N/A 1** (17 sections).

## 5. The eight audit points (verified by code, not STATUS)

| # | Point | Verified finding |
|---|---|---|
| (a) | Deferred controlplane endpoints (SPR2-A0-01) | **Explorer/search: still deferred** — no route in `controlplane/app.py`; the inventory *model* is integrated (`storage/inventory.py`, file-inventory-schema v1) but nothing serves it (walker absent, API absent; `controlplane/README.md:193` stale re: model). **Alerts list: DONE** — `GET /api/v1/notifications` + gated ack/resolve integrated (SPR2-A0-05; `app.py:987-1107`; ADR-0005 ACCEPTED). **Backup/users: not implemented** (deferred; needs Syncthing telemetry + policy store — `README.md:197`). **Media/status: not implemented** (`README.md:198`). **Decision/policy stores: not implemented** — evaluate is pure POST with `DEFAULT_ADMISSION_POLICY` pinned in every response (`app.py:165-170,916-926`). |
| (b) | Do storage/backup/media EMIT notifications? | **No.** Nothing emits. `monitoring/alerts.py` defines the rule matrix + store; grep over storage/backup/media for `NotificationStore|notification` finds only: recovery listing the notification DB as a *backed-up item* (`backup/recovery.py:159-196`), and the media FakeTransport appending strings in memory (`media/transport.py:126-175`). Emission wiring = **NOT STARTED** (authorable: rule inputs already exist as library outputs — [I]). |
| (c) | Eject/migration executors? | **Do not exist — by explicit, documented design.** `storage/eject.py:18-22` ("The coordinator never unmounts… a future Pi-gated host service executes (flush → sync → unmount → confirm safe-to-remove)"); `REQUIRED_HOST_STEPS` (`eject.py:78-84`); `storage/migration.py:15-17` ("The actual copy/verify is executed by a future, separately reviewed migration service"); source-deletion is a token-guarded DATA object (`migration.py:22-30`). |
| (d) | Host-service/systemd layer? | **None.** Zero `*.service`/`*.timer`/`*.socket` files in the repo ([V] glob). ADR-0001 §1 mandates systemd deployment of the control plane — the unit file is unauthored (backlog P1). |
| (e) | Storage Explorer UI | **Placeholder against mock fixtures.** `admin-ui/src/views/ExplorerView.svelte:9-17`: "Search-by-file → drive lookup against contract-shaped mock inventory… the mock serves fixtures, the live API answers 404 and this view renders the typed degraded banner." The §7.6 identity-verification *answer* logic exists in the model (`inventory.py:23-28` LocateKind.IDENTITY_MISMATCH) but is not consumed by UI or API yet. |
| (f) | Request-to-playback code | **Compose-only.** No API-integration code for Seerr/Radarr/Sonarr/Prowlarr/Bazarr/qBittorrent exists ([V] grep + `media/README.md:7-12` "AUTHORING ONLY — never executed", §1 transport row "real qBittorrent/*arr wiring is Pi-gated deployment work"). |
| (g) | Telemetry adapters | **Absent by design.** `controlplane/README.md` Q4: "the read-only API has NO telemetry path and issues NO OS commands"; `monitoring/README` (Pi-gated adapters); `media/transport.py` implements an in-memory fake only. |
| (h) | Auth gateway | **Substrate done, gateway missing.** `identity/sessions.py` (opaque-id session store, revocation, audit; "the gateway generates session tokens securely and supplies only opaque strings" `:9-18`) has no consumer — the API mounts no auth dependency (`app.py:698-733`); ADR-0005 conditions runtime mutation enablement on authentication existing; identity/README §8.5 lists open gateway questions. **DEFERRED-BY-DECISION** (Phase 5 gateway task; R2 enablement) — the gateway *code* is authorable in principle, but every brief so far scoped it out; it must be brief-led, not self-assigned. |

## 6. Authorable-now vs Pi-gated per gap

**AUTHORABLE NOW** (pure logic / contract-backed, completable in this workspace):
1. `/api/v1/explorer/search` serving the integrated `FileInventory` (fixture DBs only) + UI
   unmocking — closes Q12, CONTRACT row "deferred" (P1).
2. Eject-preview UI rendering (CONTRACT row 5 "not yet") and an eject *request/authorize* API
   design brief (execution stays Pi-gated) (P1/P2).
3. Notification-emission wiring: rule-matrix call-sites fed by existing library outputs
   (threshold engine results, registry/dependency audit events, allocation violations), with
   fixture-driven tests (P1).
4. Decision/policy stores (persist admission decisions; configurable policy profile replacing
   `DEFAULT_ADMISSION_POLICY`) + SSE/polling decision (Q3 now actionable) (P2).
5. Recovery-center view (§13.11) + Settings view (§13.12) + dedicated audit-history view (§13.10)
   in admin-ui, against existing models (P2).
6. systemd unit(s) for the control plane + deployment-conditional runbook artifacts (P1/P2).
7. Media status envelope + download-queue contract definition (contract-first, before executors)
   (P2).
8. Gateway/auth service design + implementation on top of `identity.sessions` + `is_allowed`
   (fail-closed middleware; runtime enablement stays R2) — **brief-led** per AGENT_SYSTEM §2 rule 1
   (P1 if A0 briefs it).
9. Test-infra fix: a working full-suite invocation (P2 — see §7 finding 3).
10. Phase 11 failure-test *plan*, CHANGELOG/LICENSE (P3).

**PI-GATED** (cannot be authored-or-executed without the Pi, with plan reference): Phase 0/1/2
execution; image pull/start validation; telemetry collectors (§12/Phase 9); eject unmount executor
(§9 Phase 6); migration copy/verify engine (§7.10); Syncthing telemetry + backup/restore executors
(Phase 8/10); benchmarks §9.5/Phase 11; watchdog/UPS (§11.4); secrets provisioning; SMB activation;
R2 enablements (notification mutations, auth gateway enablement, SMB share activation).

## 7. Audit observations (new findings, verified)

1. **STATUS test-count drift [V]:** STATUS.md:124-125 claims "1,530 tests" at `v0.8-authoring-complete`;
   measured today the 8 suites sum to **1,501** (377+138+251+155+237+136+86 Python + 121 vitest).
   Harmless drift (older/wave counts), but per AGENTS.md rule 2 it is reported, not absorbed.
2. **controlplane README staleness [V]:** `controlplane/README.md:193` says the §7.6/§7.7 indexer
   "does not exist yet" — the *model* now exists (SPR2-A2-03, `storage/README.md:723-989`); only the
   walker and the API endpoint are still missing. Same for `admin-ui/api/CONTRACT.md:58`.
3. **Full-suite discovery defect [V, measured]:** `python -m unittest discover -s tests` from the
   repo root **fails**: discovery puts `tests/` at `sys.path[0]`, where the regular package
   `tests/platform/` shadows stdlib `platform` for `scripts/capture_env.py:44,120` (`platform.node()`
   → AttributeError; 15 test errors). The documented per-module invocations and the
   namespace-import form (`python -m unittest tests.test_capture_env`, from repo root → 7/7 OK)
   work; `python scripts/capture_env.py` emits the evidence record correctly. There is therefore
   **no single full-tree test command that works on this host** — a small P2 test-infra task.
4. **Dual-runtime:** spot-verified for storage (377/377 under 3.12.14); controlplane by design runs
   system-3.14-only (ADR-0003 §4). Remaining suites were not re-run under 3.12.14 in this audit
   (STATUS claims dual green; risk accepted as low, recorded).

## 8. Prioritized remaining authoring backlog

**P1 — close contract loops (authorable now):**
1. Explorer search endpoint + UI unmock (inventory model → API → UI).
2. Notification-emission wiring from existing library outputs (+ rule-coverage tests).
3. Auth-gateway brief + implementation (fail-closed middleware over sessions + is_allowed).
4. Controlplane systemd unit + deployment runbook artifacts.

**P2 — plan-mandated surfaces still unauthored (authorable now):**
5. Eject-workflow UI (+ request/authorize API brief; execution Pi-gated).
6. Decision/policy stores + SSE/polling decision (Q3).
7. Recovery-center, Settings, dedicated Audit-history views (§13.10–12).
8. Media status envelope + download-queue contract (Q9/Q10).
9. Full-suite test-invocation fix (tests/platform shadowing).

**P3 — decisions/docs/polish:**
10. Versioned-PC-backup service selection decision; watchdog/UPS authoring (runbook-level).
11. Phase 11 failure-test plan (design-only). CHANGELOG/LICENSE/CI.

## 9. What CANNOT be done without the Pi (explicit)

Phase 0 discovery; Phase 1 hardening; Phase 2 compose execution; ARM64 runtime validation of every
pin; telemetry collection; eject flush/sync/unmount; migration copy/verify; backup/restore
executors; Syncthing telemetry; §9.5 benchmarks; Phase 11 failure/performance testing; watchdog;
secrets provisioning; SMB activation; R2 enablement of notification mutations and of authentication.
None of these can be substituted by dev-host results (AGENT_SYSTEM §2 rule 7; tests/README rule zero).

## 10. Evidence — commands executed

Per-module unittest discovery ×7 (plus storage re-run under bundled 3.12.14, capture-env via
`python -m unittest tests.test_capture_env` → 7/7 OK, and `python scripts/capture_env.py` to
stdout); `node node_modules\vitest\vitest.mjs run --configLoader native` in `admin-ui/` → 4 files,
121 tests passed; `git tag -l`, `git log --oneline -3`, `git status -sb` (main ahead of origin/main
by 1 — push is owner-manual per ADR-0002); greps for executors/notifications/service names/systemd
artifacts; ~25 file reads (module sources, READMEs, ADR-0003/0005, CONTRACT.md, models, tests).
Only write: this report.
