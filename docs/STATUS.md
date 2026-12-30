# Olympus Mons — Status Board

Maintained by A0 (AGENT_SYSTEM §14). Last updated: 2026-12-30 (Asia/Dhaka).

## Session handoff — how to pick up after a session ends (read after the governing docs)

**Completed (durable evidence committed in-repo):**

| Item | Evidence |
|---|---|
| Agent system installed (A0–A9 roles, templates, workflow, briefs) | baseline commit `445c5fa`; `agents/` tree |
| Sprint 0 discovery (A1) — pass | `docs/sprint-0-discovery.md`; commit `e1bc819` |
| Storage foundation M2 (A2; incl. dependency/eject/migration/inventory follow-ons) | tagged `v0.1-m2-storage` → `v0.8-authoring-complete`; 33 review reports in `docs/reviews/`; monitoring 300, storage 377 tests |
| Governance decisions | ADR-0001 (stack), ADR-0002 (branch model), ADR-0003 (controlplane API), ADR-0004 (unix-socket exposure), ADR-0005 (notification mutations, ACCEPTED), ADR-0006 (auth architecture, ACCEPTED), ADR-0007 (owner: restic / USB UPS+fsd drill / MIT license) |
| Operating mode (owner) | DEVELOP FIRST, DEPLOY LATER — hardware phases deferred to deployment, never assumed |

**2026-12-30:** main re-verified before new work — 7 Python suites ALL GREEN (1,655) + admin-ui
149/149, svelte-check 0 errors, build OK (run via `node node_modules/...`; pnpm not on PATH).
Stalled WIP preserved as commits; four specialists dispatched in parallel on disjoint modules.
**End of 2026-12-30 session:** all five tasks below INTEGRATED; main ALL GREEN — storage 377, identity 226,
monitoring 379, media 155, backup 334, controlplane 285, platform 122 (1,878) + admin-ui 196. Reviews
SPR2-A8-19..25 committed. **Next (suggested order):** decision/policy controlplane routes + AdmissionView
live feed → eject workflow UI + request/authorize routes → Recovery & Settings views → media status
contract/route → same-origin UI serving (resolve the empty `VITE_API_BASE_URL` contradiction first) →
controlplane sd_notify heartbeat → Low backlog (A8-23 N-1/N-2, dedup_key schema decision, restic
RetentionPolicy scope gap) → Pi-side code (unvalidated).

| Agent | Task | Worktree | Branch | Status |
|---|---|---|---|---|
| gateway-wiring | SPR2-A0-07 | `.worktrees/apie` | `task/SPR2-A0-07` | **INTEGRATED `af33cbc` (2026-12-27).** Uncommitted work preserved as `99acc8b`; A0 finished README; A8-17 approve-with-changes (F-1 High bearer==stored id, F-2/F-8 Medium, Lows) → fixed `860e71e`/`eda73b2` → A8-18 APPROVE; F-9 folded `433ae53`. Post-merge 7 suites ALL GREEN (controlplane 238) |
| a5-restic | SPR2-A5-03 | `.worktrees/a5c` | `task/SPR2-A5-03` | **INTEGRATED `d6bba40` (2026-12-30).** A8-19 approve-with-changes (F-1/F-2 Medium) → fixed → A8-22 APPROVE; new Lows F-8..F-10 fixed + A0-verified. backup 334 |
| a7-reliability | SPR2-A7-06 | `.worktrees/emit` | `task/SPR2-A7-06` | **INTEGRATED `efb02a1` (2026-12-30).** A8-21 approve-with-changes (F-1 Medium REPLACE rewrite) → fixed → A8-25; N-1 (reason-code bound) fixed per A0 decision (distinct codes, first-seen order) + A0-verified. **decision-schema v1 FROZEN.** monitoring 379 |
| a6-ux | SPR2-A6-08 | `.worktrees/a6f` | `task/SPR2-A6-08` | **INTEGRATED `4169465` (2026-12-30).** A8-20 approve-with-changes (F-1 Medium unbounded posture loop) → fixed → A8-23 APPROVE. UI 195 (196 after A0-11) |
| console-role-gate | SPR2-A0-10 | `.worktrees/apif` | `task/SPR2-A0-10` | **INTEGRATED `4ca2cd8` (2026-12-30).** A8-24 APPROVE; Lows folded + A0-verified; live probe matches the UI (403 role_not_permitted → sign-out; 503 resolver codes → no sign-out). 3 POSIX-only tests pending the Pi gate. controlplane 285 |
| a0 | SPR2-A0-11 | `.worktrees/a0k` | `task/SPR2-A0-11` | **INTEGRATED `9f67b78` (2026-12-30).** A8-24 F-8 fold: UI knows the role-gate 503 codes |

**Merged to `main` this turn (A8-16 approve-both, `c03e02d`):** AuditView (`879bba4` — reviewer
re-probed the live envelope, 32 assertions; guards strengthened count≤limit/newest-first/2-source
enum; 149/149 verified) × watchdog/NUT templates (`68b06a7` — inert-by-construction mutation-
proven, sd_notify spec honest, fsd-drill runbook §13-ordered; 122/122 verified). Non-blocking
notes carried: A-L1 (mock limit='' detail), B-L1 (host/username token scan hardening →
deployment-template task). Reports: 34 total (`docs/reviews/SPR2-A8-16.md`); 36 after SPR2-A8-17/-18 (2026-12-27).

**Merged to `main` this turn:** emission follow-ups (`b11f067`; monitoring 300/300 + controlplane
188/188 verified post-merge; A8-15 approve-with-changes → M-A/L-A/L-B doc tickets to backlog),
test plan + fixes (`5f98e69`), explorer pair (verified), gateway core (`99136fc`), systemd/runner
(`722b126`). ADR-0007 + LICENSE committed (`5c0f4de`). Total review reports: 33.

**OWNER DECISIONS RECORDED (ADR-0007, 2026-12-23): restic ✅ · USB UPS + NUT/fsd drill ✅ · MIT ✅** — LICENSE
+ ADR committed `5c0f4de`. Governance incidents this turn: (1) task-ID collision — I briefly
overwrote the historical SPR2-A5-02 brief; original was never committed (lost), reconstruction
recorded; restic work renumbered SPR2-A5-03; (2) the a5b worktree is active again (idle list below
stale until integration).
| a1-research-2 | SPR2-A1-04 | main (report-only) | — | Decision briefs: versioned-PC-backup tool + Pi 5 watchdog/UPS (§10.2/§11.4 research). *Incident: first instance (a1-scout) failed pre-write with no output — re-dispatched fresh with incremental-write rule; partial work now always survives* |

**Idle worktrees (all their work INTEGRATED to `main`; active writers: apie, emit, a9, a6e):** a2,
a2b, a3, a3b, a3c, a4, a5, a5b, a6, a6b, a6c, a6d, a7, a7b, api, apib, apic, apid, plat, plat2.

**DEPLOYMENT STATUS (owner directive, 2026-12-22): Pi work STARTS ONLY AFTER remaining authoring
development is finished.** Pi connectivity ready (`olympusmons-1`, 100.111.216.108, port 22
confirmed; agent SSH keypair at `~/.ssh/olympusmons_ed25519` — owner runs the key-install command
when deployment begins). Never claim hardware facts (rule 5).

**Remaining authoring after the 3 in-flight items:** P2 — eject-workflow UI + request/authorize
endpoints · admission decision/policy stores + live feed · Recovery/Settings/Audit views ·
media-status contracts. P3 — Phase-11 failure-test plan · versioned-backup + watchdog decision
notes · LICENSE (owner choice).

**If a session ended while the above ran:** inspect each branch (`git log main..<branch>`,
`git diff main...<branch> --stat`, run its suite under documented runtimes). Complete → A8 gate
(fresh instance) → integrate. Incomplete → re-dispatch the same brief to a fresh specialist (it
sees the partial commits) or drop the branch and restart. Batched A8 reviews are permitted for
small disjoint branches.

**Resume protocol (any new session or fresh A0):**
1. Read `AGENTS.md`, then the governing docs in order (AGENT_SYSTEM → ARCHITECTURE → DEVELOPMENT_PLAN), then this file in full.
2. Reconcile reality: `git log --oneline -15`, `git branch -a`, `git worktree list`, `git status -sb` (note: `main` runs ahead of `origin/main` — pushes are manual, on explicit owner request only). **If repository state conflicts with this board, STOP and report the discrepancy (AGENT_SYSTEM §14) — never silently assume either side is correct.**
3. Follow the in-flight table above; then work the queue. One implementation specialist per module at a time; every task needs a written brief and an A8 gate before integration.
4. Never claim hardware facts. Pi phases stay deferred until the owner starts deployment.
5. R3 operations remain owner-only. All work happens in this workspace; no production improvisation.

**Sprint 1 — COMPLETE (software track), tagged `v0.3-sprint1-baseline`.** 722 tests green under both
dev runtimes; 11 A8 review gates passed; next: deployment-phase tasks (Pi-gated) or further
development waves per owner direction.

## Delivery milestone tracker (DEVELOPMENT_PLAN §17)

| Milestone | Scope | Status | Evidence / notes |
|---|---|---|---|
| M0 | Discovery (host + drive inventory) | **Deferred — deployment phase** | Hardware facts are screenshot-derived [D] only; verified when deployment starts (DEVELOPMENT_PLAN §3). Development does not depend on it. |
| M1 | Safe platform (OS, network, container baseline) | **Deferred — deployment phase** | Executed on the Pi at deployment; Compose artifacts are authored in-repo meanwhile. |
| M2 | Storage foundation | **Software complete — tagged `v0.1-m2-storage`** | Registry v1, identity, discovery, allocation, thresholds, mount/write guard + remediations; 377 tests both runtimes; 9 A8 gates total on storage. Target-validation gate deferred to deployment |
| M3 | Admin foundation | **Software complete — gateway wiring integrated `af33cbc` (A8-17/-18)**; capability authorization (`is_allowed`) not yet wired — any valid session has full API access | UI scaffold+views (`0cc0e67`, `06e61f8`, `7a5ba9a`, branch `task/SPR2-A6-07`), controlplane API (`76a95e1`, `6a306cd`, `55766c6`), auth core (`99136fc`); ADR-0003/0005/0006 accepted. Final gate = gateway wiring merge + its A8 |
| M4 | Safe storage operations | **Software complete** | Dependency registry, eject coordinator, migration preflight + emission (`e4901cb`, `dcc2602`, `680889d`, `b11f067`); executors Pi-gated by design |
| M5 | Media beta | **Authoring complete; validation Pi-gated** | Compose + validator + throttling planner (`e56d052`, `bb5a60c`); runtime acceptance deferred |
| M6 | Backup beta | **Authoring complete; restic integration in flight** | Syncthing/Samba/policy/recovery model (`5fc56ac`, `f9278a8`, `6850d15`); ADR-0007 restic → `task/SPR2-A5-03` running |
| M7 | Resource-aware beta | **Policy-model complete; telemetry adapters Pi-gated** | Admission 138→300 monitoring suite; benchmark replacement = deployment gate |
| M8 | Reliability candidate | **Groundwork in progress** | Notification center + emission integrated; watchdog/UPS templates under review (`task/SPR2-A0-09`); failure-test plan authored (`5f98e69`, 40 cases) |
| M9 | Production | **pending — deployment phase** | Owner-initiated |

**Operating mode (owner direction, 2026-12-20): DEVELOP FIRST, DEPLOY LATER.** All development —
code, unit tests, Compose authoring, documentation — proceeds in this workspace without the
Raspberry Pi. The Pi is required only when **deployment begins**: Phase 0 host/drive discovery,
Phase 1–2 host hardening and container platform, and every target-validation/benchmark gate
(AGENT_SYSTEM §5 step 8; DEVELOPMENT_PLAN Phases 0–2 and 11). Those items are **deferred to the
deployment phase** — recorded, never assumed during development. See
`docs/adr/ADR-0001-implementation-stack.md`.

## Active tasks

| Task ID | Role | Brief | Status |
|---|---|---|---|
| SPR0-A1-01 | A1 | [agents/briefs/SPR0-A1-01.md](../agents/briefs/SPR0-A1-01.md) | **Completed — pass (2026-12-20)**; report: [docs/sprint-0-discovery.md](sprint-0-discovery.md) |
| SPR1-A2-01 | A2 | [agents/briefs/SPR1-A2-01.md](../agents/briefs/SPR1-A2-01.md) | **Integrated (2026-12-20)** — merged `dfc135a` into `develop`; suite 164/164 post-merge; review: [docs/reviews/SPR1-A8-01.md](reviews/SPR1-A8-01.md) |
| SPR1-A2-02 | A2 | [agents/briefs/SPR1-A2-02.md](../agents/briefs/SPR1-A2-02.md) | **Integrated (2026-12-20)** — merged `a3984a6` into `main`; post-merge suite 179/179 under both runtimes; re-review: [docs/reviews/SPR1-A8-02.md](reviews/SPR1-A8-02.md) |
| SPR1-A2-03 | A2 | [agents/briefs/SPR1-A2-03.md](../agents/briefs/SPR1-A2-03.md) | **Integrated** — merged `a68b361`, tagged `v0.1-m2-storage`; post-merge 183/183 both runtimes |
| SPR1-A9-01 | A9 | [agents/briefs/SPR1-A9-01.md](../agents/briefs/SPR1-A9-01.md) | **Integrated** — merged `dd3707f` into `main`; post-merge 183/183 both runtimes; 4 Low doc-polish follow-ups optional |
| SPR1-A8-04 | A8 | [agents/briefs/SPR1-A8-04.md](../agents/briefs/SPR1-A8-04.md) | **Completed — APPROVE** (0 Critical/High/Medium, 4 Low doc-polish; runtime-vs-PATH distinction + Pi-honesty verified by fresh execution); report: [docs/reviews/SPR1-A8-04.md](reviews/SPR1-A8-04.md) |
| SPR1-A3-01 | A3 | [agents/briefs/SPR1-A3-01.md](../agents/briefs/SPR1-A3-01.md) | **Integrated** — merged `ff4c159` into `main`; post-merge 92/92 identity (both runtimes) + storage/monitoring regressions green; Q1–Q5 confirmed by review |
| SPR1-A3-02 | A3 | [agents/briefs/SPR1-A3-02.md](../agents/briefs/SPR1-A3-02.md) | **Integrated** — merged `6dfc538`; post-merge identity 99/99 both runtimes + regressions green; tagged `v0.2-sprint1-core` |
| SPR1-A4-01 | A4 | [agents/briefs/SPR1-A4-01.md](../agents/briefs/SPR1-A4-01.md) | **Integrated** — merged `e56d052`; post-merge 100/100 media (both runtimes) + storage/identity/monitoring regressions green; 2 Low → SPR1-A4-02 |
| SPR1-A5-01 | A5 | [agents/briefs/SPR1-A5-01.md](../agents/briefs/SPR1-A5-01.md) | **Integrated** — merged `5fc56ac`; post-merge 135/135 both runtimes; 3 Low → SPR1-A5-02 / SPR1-A9-02 |
| SPR1-A5-02 | A5 | [agents/briefs/SPR1-A5-02.md](../agents/briefs/SPR1-A5-02.md) | **Integrated** — merged `f9278a8`; post-merge backup 140/140 |
| SPR1-A9-02 | A9 | [agents/briefs/SPR1-A9-02.md](../agents/briefs/SPR1-A9-02.md) | **Integrated** — merged `95ff8af`; probe committed as `tests/test_capture_env.py` (7/7 both runtimes, A8-10-verified path fix) |
| SPR1-A9-03 | A9 | (micro: tests/README pointer fix) | **Implementation complete — PASS** (single commit `79d89b8`; drift-tolerant phrasing); integration ORDERED after SPR2-A2-01 (forward §12/302 reference becomes true at that merge) |
| SPR1-A4-02 | A4 | [agents/briefs/SPR1-A4-02.md](../agents/briefs/SPR1-A4-02.md) | **Integrated** — merged `bb5a60c`; post-merge media 155/155 |
| SPR1-A6-01 | A6 | [agents/briefs/SPR1-A6-01.md](../agents/briefs/SPR1-A6-01.md) | **Integrated** — merged `0cc0e67` (+7,881 lines, Svelte 5 scaffold); reviewer's live Python-vs-TS contract cross-check exact; 4 Low → Phase 5 API task carry-forward |
| SPR1-A8-02-admin-ui | A8 | [docs/reviews/SPR1-A8-02-admin-ui.md](reviews/SPR1-A8-02-admin-ui.md) | **Completed — APPROVE** (8/8 checklist; build/test/check reproduced; drift probe proven; 4 Low non-blocking). NOTE: task-ID collision with the M2-era SPR1-A8-02 — report filed under disambiguated name; A0 governance: review task IDs must be unique going forward (LOW-4) |
| SPR2-A0-01 | A0-delegated | [agents/briefs/SPR2-A0-01.md](../agents/briefs/SPR2-A0-01.md) | **Integrated** — merged `76a95e1` (+3,299 lines); post-merge controlplane 81/81; pip-workaround accepted (canonical install = Pi deployment condition) |
| SPR2-A6-02 | A6 | [agents/briefs/SPR2-A6-02.md](../agents/briefs/SPR2-A6-02.md) | **Integrated** — merged `06e61f8` (+3,595/−1,070 across 25 files); post-merge admin-ui 103/103 in the main worktree; 3 Low doc items carried forward |
| SPR2-A8-06 | A8 | [agents/briefs/SPR2-A8-06.md](../agents/briefs/SPR2-A8-06.md) | **Completed — APPROVE** (all 8 checklist items; live cross-checks vs `controlplane/models.py` byte-identical; build assets byte-identical to evidence); report: [docs/reviews/SPR2-A8-06.md](reviews/SPR2-A8-06.md) |
| SPR2-A2-03 | A2 | [agents/briefs/SPR2-A2-03.md](../agents/briefs/SPR2-A2-03.md) | **Integrated** — merged `dcc2602` (+5,307 lines); post-merge storage 377/377 both runtimes; **A0 gate PASSED: controlplane 81/81 re-run** (quirk 409 path verified with the live API) |
| SPR2-A8-06 | A8 | [agents/briefs/SPR2-A8-06.md](../agents/briefs/SPR2-A8-06.md) | In progress — review of SPR2-A6-02 (fresh instance, in `.worktrees/a6b`) |
| SPR2-A8-05 | A8 | [agents/briefs/SPR2-A8-05.md](../agents/briefs/SPR2-A8-05.md) | **Completed — APPROVE** — *incident: the reviewer instance failed AFTER writing its complete, self-evidenced report (265 lines: method table, 52/52 probes both runtimes, mutation-kill evidence, per-item verdicts); A0 verified completeness and collected it post-failure*; report: [docs/reviews/SPR2-A8-05.md](reviews/SPR2-A8-05.md) |
| SPR2-A0-02 | A0-delegated | [agents/briefs/SPR2-A0-02.md](../agents/briefs/SPR2-A0-02.md) | **REJECTED by review (F-1 HIGH: upstream contract + port collision) — remediation dispatched on the same task branch per ADR-0004** |
| SPR2-A8-04 | A8 | [agents/briefs/SPR2-A8-04.md](../agents/briefs/SPR2-A8-04.md) | **Completed — REJECT (1 HIGH F-1 upstream contract; 1 Medium F-2 validator comment-blindness; 3 Low); re-review limited to F-1+F-2**; report: [docs/reviews/SPR2-A8-04.md](reviews/SPR2-A8-04.md) |
| SPR2-A0-02 | A0-delegated | [agents/briefs/SPR2-A0-02.md](../agents/briefs/SPR2-A0-02.md) | **Integrated** — merged `41dd4c7` (+2,367 lines); post-merge platform 70/70 + validator OK; A0 fold-back applied (controlplane README TCP-annotation) |
| SPR2-A0-03 | A0-delegated | (remediation of SPR2-A0-02, same branch `task/SPR2-A0-02`) | **Integrated with SPR2-A0-02** (`41dd4c7`) — the recovery + limited re-review path completed the reject→fix→approve cycle |
| SPR2-A7-03 | A7 | [agents/briefs/SPR2-A7-03.md](../agents/briefs/SPR2-A7-03.md) | **Integrated** — merged `e4901cb` (+4,440 lines); post-merge monitoring 251/251 both runtimes |
| SPR2-A0-05 | A0-delegated | [agents/briefs/SPR2-A0-05.md](../agents/briefs/SPR2-A0-05.md) | **Implementation complete — PASS** (136/136; route inventory 13+OpenAPI incl. gating; raw sensitive params never served — test-proven; mutations fail-closed by default; ADR-0005 proposal authored) on `task/SPR2-A0-05` (3 commits); **A0 RATIFIES ADR-0005 as written** (status line flips to Accepted at integration); awaiting batched A8-09 |
| SPR2-A5-01 | A5 | [agents/briefs/SPR2-A5-01.md](../agents/briefs/SPR2-A5-01.md) | **Integrated** — merged `6850d15` (+3,624 lines); post-merge backup 237/237 both runtimes |
| SPR2-A0-05 | A0-delegated | [agents/briefs/SPR2-A0-05.md](../agents/briefs/SPR2-A0-05.md) | **Integrated** — merged `6a306cd` (+2,026 lines); post-merge controlplane 136/136; ADR-0005 status flipped to ACCEPTED |
| SPR2-A6-04 | A6 | [agents/briefs/SPR2-A6-04.md](../agents/briefs/SPR2-A6-04.md) | **Integrated** — merged `7a5ba9a`; post-merge admin-ui 121/121; Low doc/mock-parity items → backlog |
| SPR2-A1-03 | A1 | [docs/research/plan-vs-code-gap-analysis.md](research/plan-vs-code-gap-analysis.md) | **Completed — audit delivered**: Phases DONE 1 / PARTIAL 8 / PI-GATED 2 / NOT STARTED 2; ~10 authorable items remain (P1: auth gateway, explorer API+UI, notification-emission wiring, systemd unit; P2: eject-workflow UI, decision/policy stores, Recovery/Settings/Audit views, media-status contracts, full-suite invocation fix; P3: versioned-backup, watchdog/UPS, Phase-11 plan, CHANGELOG/CI). **STATUS correction: "deployment-phase only" was overstated**; test-count drift noted (1,501 measured vs 1,530 claimed). Sprint 3 wave 1 dispatched below |
| SPR2-A3-02 | A3 | [agents/briefs/SPR2-A3-02.md](../agents/briefs/SPR2-A3-02.md) | **Integrated** — merged `99136fc` (+3,424 lines); post-merge identity 226/226 both runtimes; **ADR-0006 ratified** (status ACCEPTED; wiring is a separate task) |
| SPR2-A0-08 | A0-delegated | [agents/briefs/SPR2-A0-08.md](../agents/briefs/SPR2-A0-08.md) | **Integrated** — merged `722b126` (+2,668 lines incl. rename); all 7 suites green post-merge; board test counts now: storage 377 + identity 226 + monitoring 251 + media 155 + backup 237 + controlplane 188* + platform_suite 100 + admin-ui (vitest) — see SPR2-A8-11 for the *pair-pending note |
| SPR2-A0-06 | A0-delegated | [agents/briefs/SPR2-A0-06.md](../agents/briefs/SPR2-A0-06.md) | **Integrated** — merged `55766c6` (+2,585); controlplane 188/188 on main |
| SPR2-A6-05 | A6 | [agents/briefs/SPR2-A6-05.md](../agents/briefs/SPR2-A6-05.md) | **Integrated (M-1 closed)** — merged `b0ac559` (+2,694/−373); admin-ui 137/137 on main; r2 live-probe found + fixed unfaithful r1 pins (guards strengthened); post-integration verification SPR2-A8-13 dispatched |
| SPR2-A8-13 | A8 | [agents/briefs/SPR2-A8-13.md](../agents/briefs/SPR2-A8-13.md) | In progress — post-integration verification of the reconciled pair (truth-chain: inventory ↔ API ↔ guards); fresh instance, main worktree |
| SPR2-A0-07 | A0-delegated | [agents/briefs/SPR2-A0-07.md](../agents/briefs/SPR2-A0-07.md) | **Integrated** — merged `af33cbc`; post-merge 7 suites ALL GREEN (controlplane 238); reviews [SPR2-A8-17](reviews/SPR2-A8-17.md) + [SPR2-A8-18](reviews/SPR2-A8-18.md). Carried: authorization not wired (precondition for the ADR-0005 mutation switch); deployment must provision session DB + real verifier (R2) |
| SPR2-A8-11 | A8 | [agents/briefs/SPR2-A8-11.md](../agents/briefs/SPR2-A8-11.md) | **Completed — A3-02 + A0-08 APPROVE (both integrated: `99136fc`, `722b126`); A6-05/A0-06 approve-with-changes (M-1 pair reconciliation, in flight)**; report: [docs/reviews/SPR2-A8-11.md](reviews/SPR2-A8-11.md) |
| SPR2-A7-04 | A7 | [agents/briefs/SPR2-A7-04.md](../agents/briefs/SPR2-A7-04.md) | **Integrated** — merged `8562188` (+2,314; merge-tree-verified vs post-explorer main); post-merge monitoring 292/292 + controlplane 188/188 on main |
| SPR2-A8-12 | A8 | [agents/briefs/SPR2-A8-12.md](../agents/briefs/SPR2-A8-12.md) | **Completed — APPROVE-WITH-CHANGES** (crosscheck teeth proven via shadow mutation of live packages; hygiene proven by planted imports; 0C/0H; M1 dedup-swallow, M2 unpersisted detail, M3 severity split + L1/L2 → ticketed); report: [docs/reviews/SPR2-A8-12.md](reviews/SPR2-A8-12.md) |
| SPR2-A7-05 | A7 | [agents/briefs/SPR2-A7-05.md](../agents/briefs/SPR2-A7-05.md) | In progress — M1–M3/L1–L2 follow-ups (dedup_key, detail-as-param, severity unification) (worktree `.worktrees/emit`, branch `task/SPR2-A7-05`) |
| SPR2-A0-07 (gateway wiring) | A0-delegated | (to be briefed at dispatch) | **QUEUED with ordering constraint**: must branch AFTER the A0-06/A6-05 pair merges (both touch controlplane surfaces — one-writer rule prevents conflict) |
| P3: CHANGELOG + CI (A0) | A0 | — | **DONE (governance files, `main`)**: `CHANGELOG.md` (milestone history) + `.github/workflows/tests.yml` (Python 3.12 on ubuntu+windows via `scripts/run_all_tests.py`; admin-ui Node 24 + pnpm 11). NOTE: first CI run verifies on push to GitHub — owner credentials pending; if the runner envs differ from the dev host the workflow is the fixable surface. **LICENSE remains owner-decisioned** (not authored) |
| SPR2-A0-06 | A0-delegated | [agents/briefs/SPR2-A0-06.md](../agents/briefs/SPR2-A0-06.md) | **Implementation complete — PASS** (188/188 tests; 4 explorer routes over the integrated inventory model; registry-backed expectations; ingest R2-gated default-off; deferral replaced with the real contract) on `task/SPR2-A0-06` (1 commit); awaiting batched A8-11 |
| SPR2-A6-05 | A6 | [agents/briefs/SPR2-A6-05.md](../agents/briefs/SPR2-A6-05.md) | **Implementation complete — PASS** (134/134 vitest + 0 svelte-check; §11 semantics pinned; identity verdicts first-class; contract-first shapes pending reconcile-on-merge with SPR2-A0-06) on `task/SPR2-A6-05` (5 commits); awaiting batched A8-11 |
| SPR2-A0-08 | A0-delegated | [agents/briefs/SPR2-A0-08.md](../agents/briefs/SPR2-A0-08.md) | **Implementation complete — PASS** (rename clean: all 7 suites green with brief counts — storage 377/identity 138/monitoring 251/media 155/backup 237/controlplane 136/platform_suite 100; systemd unit authored + 11-probe checker; full-tree runner works) on `task/SPR2-A0-08` (4 commits); awaiting batched A8-11 |
| SPR2-A8-11 | A8 | [agents/briefs/SPR2-A8-11.md](../agents/briefs/SPR2-A8-11.md) | In progress — batched review of wave-1 (A3-02 / A0-06 / A6-05 / A0-08) (fresh instance, main worktree) |
| SPR2-A8-10 | A8 | [agents/briefs/SPR2-A8-10.md](../agents/briefs/SPR2-A8-10.md) | In progress — batched review of A3-01 / A6-04 (fresh instance, main worktree) |
| SPR2-A3-01 | A3 | [agents/briefs/SPR2-A3-01.md](../agents/briefs/SPR2-A3-01.md) | **Implementation complete — PASS** (138/138 both runtimes; session lifecycle + audited revocation; zero credential/secret material grep-proven; capability boundary documented) on `task/SPR2-A3-01` (4 commits); awaiting batched A8 review with SPR2-A6-04 |
| SPR2-A3-01 | A3 | [agents/briefs/SPR2-A3-01.md](../agents/briefs/SPR2-A3-01.md) | **Integrated** — merged `fdc5c5d` (+2,190 lines); post-merge identity 138/138 both runtimes; carried constraint: gateway must supply opaque session ids (README §8.1); future admin-API revocation exposure MUST gate behind authentication + authorization (A8-OBS-2) |
| SPR2-A1-03 | A1 | (audit task, inline brief) | In progress — PLAN-vs-CODE gap analysis (owner request): every phase/section of the three planning documents classified against actual code (DONE / PARTIAL / PI-GATED / DEFERRED / NOT STARTED); report → `docs/research/plan-vs-code-gap-analysis.md` |
| SPR2-A8-10 | A8 | [agents/briefs/SPR2-A8-10.md](../agents/briefs/SPR2-A8-10.md) | **Completed — APPROVE ALL** (55-check probe script; zero-write refusal parity byte-identical; capability model bit-identical; GET-only client; pairwise merges clean; Low doc items → backlog); report: [docs/reviews/SPR2-A8-10.md](reviews/SPR2-A8-10.md) |

**HISTORIC: Sprint 2 closed at tag `v0.8-authoring-complete` (1,530 tests, 28 review gates at the
time).** **CORRECTION (SPR2-A1-03 audit, 2026-12-22): the "authoring complete / deployment-only"
claim was overstated** — the gap analysis found ~10 authorable items still open. Since then:
gateway core (`99136fc`) + systemd/rename/runner (`722b126`) integrated; emission wiring recovered
and under review; explorer pair awaiting its reconciliation (in recovery). Remaining authoring is
tracked in the tasks table + P2/P3 backlog above; PI work stays owner-initiated, never assumed.

**Sprint 2 wave 4 — COMPLETE, tagged `v0.7-phase10-groundwork`.** Platform spans 10 modules —
storage 377, identity 99, monitoring 251, media 155, backup 237, admin-ui 105, controlplane 136,
platform 86, recovery (in backup), notifications API — **1,751 tests** green under documented
runtimes, **27 A8 review gates** (including one REJECT→recovery→approve cycle). The Phase 10
groundwork (notifications + recovery) is complete; runtime mutation enablement remains R2
owner-gated per ADR-0005. Remaining: auth gateway, telemetry adapters (Pi), deferred surfaces —
then the deployment phase.
| SPR2-A8-08 | A8 | [agents/briefs/SPR2-A8-08.md](../agents/briefs/SPR2-A8-08.md) | **Completed — APPROVE ALL THREE** (suites re-run independently; red-first re-derived for A6/A0; 16+32 probes; R0-1 polish applied, R7-1 handoff rule recorded for the notifications-API task); report: [docs/reviews/SPR2-A8-08.md](reviews/SPR2-A8-08.md) |
| SPR2-A0-04 | A0-delegated | [agents/briefs/SPR2-A0-04.md](../agents/briefs/SPR2-A0-04.md) | **Integrated** — merged `fa0446c`; post-merge platform 86/86 (+ A0 R0-1 polish corrected after an initial scripting error — see `298fd58`) |
| SPR2-A6-03 | A6 | [agents/briefs/SPR2-A6-03.md](../agents/briefs/SPR2-A6-03.md) | **Integrated** — merged `4d089ca`; post-merge admin-ui 105/105 |
| SPR2-A8-07 | A8 | [agents/briefs/SPR2-A8-07.md](../agents/briefs/SPR2-A8-07.md) | **Completed — APPROVE** (F-1/F-2 fixed; 32 own probes incl. socket-mount + evasion + TCP-restoration; 70/70 regression; 4 Low non-blocking → platform backlog); report: [docs/reviews/SPR2-A8-07.md](reviews/SPR2-A8-07.md) |
| SPR2-A8-03 | A8 | [agents/briefs/SPR2-A8-03.md](../agents/briefs/SPR2-A8-03.md) | **Completed — APPROVE** (9/9 checklist; 78-check probe script incl. SHA-256 no-write proof and OpenAPI enumeration; 1 Low folded at integration); report: [docs/reviews/SPR2-A8-03.md](reviews/SPR2-A8-03.md) |
| SPR2-A2-01 | A2 | [agents/briefs/SPR2-A2-01.md](../agents/briefs/SPR2-A2-01.md) | **Integrated** — merged `680889d` (+6,691 lines); post-merge storage 302/302 both runtimes; pointer fix SPR1-A9-03 merged after (`28bcd99`) |
| SPR2-A8-01 | A8 | [agents/briefs/SPR2-A8-01.md](../agents/briefs/SPR2-A8-01.md) | **Completed — APPROVE-WITH-CHANGES** (0 Critical/High; 2 Medium F-1/F-2 + 5 Low; 57/57 probes; BLOCKER/RESOLVABLE adjudicated faithful); report: [docs/reviews/SPR2-A8-01.md](reviews/SPR2-A8-01.md) |
| SPR1-A9-03 | A9 | (micro: tests/README pointer fix) | **Integrated** — merged `28bcd99` (immediately after SPR2-A2-01 per ordering note) |
| SPR2-A2-02 | A2 | [agents/briefs/SPR2-A2-02.md](../agents/briefs/SPR2-A2-02.md) | **Integrated** — merged `3556f56`-side merge; post-merge storage 315/315 both runtimes; reviewer's doc corrections (L-1/L-3) applied by A0 at integration |
| SPR2-A8-02 | A8 | [agents/briefs/SPR2-A8-02.md](../agents/briefs/SPR2-A8-02.md) | **Completed — approve-with-changes** (F-1…F-7 all verified fixed; 55/55 probes; red regenerated independently via git archive; 3 Low doc-only, L-1/L-3 applied at integration); report: [docs/reviews/SPR2-A8-02.md](reviews/SPR2-A8-02.md) |
| SPR1-A8-10 | A8 | [docs/reviews/SPR1-A8-10.md](reviews/SPR1-A8-10.md) | **Completed — APPROVE ALL FOUR** (combined-tree suites proven under both runtimes; red evidence regenerated independently; 6 pairwise merges clean; 5 Low non-blocking) |
| SPR1-A7-02 | A7 | [agents/briefs/SPR1-A7-02.md](../agents/briefs/SPR1-A7-02.md) | **Integrated** — merged `b0585aa`; post-merge monitoring 138/138 |
| SPR1-A8-08 | A8 | [agents/briefs/SPR1-A8-08.md](../agents/briefs/SPR1-A8-08.md) | **Completed — APPROVE** (7/7 pins registry-re-verified; Radarr correction confirmed; validator survived all 6 mutation probes; 2 Low non-blocking); report: [docs/reviews/SPR1-A8-08.md](reviews/SPR1-A8-08.md) |
| SPR1-A8-09 | A8 | [agents/briefs/SPR1-A8-09.md](../agents/briefs/SPR1-A8-09.md) | **Completed — APPROVE** (9/9 checklist; guest-impossible mutation-proven; no delete executor ships; 3 Low non-blocking); report: [docs/reviews/SPR1-A8-09.md](reviews/SPR1-A8-09.md) |
| SPR1-A8-07 | A8 | [agents/briefs/SPR1-A8-07.md](../agents/briefs/SPR1-A8-07.md) | **Completed — APPROVE** (all 4 fixes verified fixed; 14/14 hostile-probe groups both runtimes; red evidence independently reproduced; semantics unchanged); report: [docs/reviews/SPR1-A8-07.md](reviews/SPR1-A8-07.md) |
| SPR1-A8-05 | A8 | [agents/briefs/SPR1-A8-05.md](../agents/briefs/SPR1-A8-05.md) | **Completed — APPROVE-WITH-CHANGES** (0 Critical/High; M-1 Medium grants TypeError + 3 Low; Q1–Q5 all CONFIRMED vs §6; 4,536 hostile-input probes + 64-subset sweep + mutation testing); report: [docs/reviews/SPR1-A8-05.md](reviews/SPR1-A8-05.md) |
| SPR1-A1-02 | A1 | [agents/briefs/SPR1-A1-02.md](../agents/briefs/SPR1-A1-02.md) | **Completed — pass**; report: [docs/research/arm64-image-survey.md](research/arm64-image-survey.md). All 11 services have linux/arm64 confirmed at registry level (24 primary-source fetches); pinned-image proposal + 7 open decisions inside. A0 proposed defaults (Seerr `seerr/seerr:v3.5.2`, Caddy proxy, Beszel+Uptime-Kuma light monitoring, host-package Samba, linuxserver.io *arr images, transcoding disabled) — **pending owner confirmation** before Compose authoring. Note: `web_search` endpoint returned HTTP 401 (provider credential) — environment issue for the owner; the scout worked around it via direct fetches |
| SPR1-A7-01 | A7 | [agents/briefs/SPR1-A7-01.md](../agents/briefs/SPR1-A7-01.md) | **Integrated** — merged `7ce5b7e` into `main`; post-merge 125/125 both runtimes + storage 183/183; LOW-1/2/4 hardening folded into the A4 media-throttling follow-up |
| SPR1-A8-06 | A8 | [agents/briefs/SPR1-A8-06.md](../agents/briefs/SPR1-A8-06.md) | **Completed — APPROVE** (0 Critical/High, 4 Low non-blocking; 30/30 own probes both runtimes); report: [docs/reviews/SPR1-A8-06.md](reviews/SPR1-A8-06.md) |
| SPR1-A8-01 | A8 | [agents/briefs/SPR1-A8-01.md](../agents/briefs/SPR1-A8-01.md) | **Completed — APPROVE-WITH-CHANGES** (0 Critical/High, 3 Medium F1–F3, 5 Low F4–F7); report: [docs/reviews/SPR1-A8-01.md](reviews/SPR1-A8-01.md) |
| SPR1-A8-02 | A8 | [agents/briefs/SPR1-A8-02.md](../agents/briefs/SPR1-A8-02.md) | **Completed — APPROVE-WITH-CHANGES** (F1–F7 all verified fixed; new N1 Medium, N2–N4 Low); report: [docs/reviews/SPR1-A8-02.md](reviews/SPR1-A8-02.md) |
| SPR1-A8-03 | A8 | [agents/briefs/SPR1-A8-03.md](../agents/briefs/SPR1-A8-03.md) | **Completed — APPROVE** (N1+N2 verified fixed, F1–F7 hold, 0 Critical/High, N5–N8 Low recorded); report: [docs/reviews/SPR1-A8-03.md](reviews/SPR1-A8-03.md) |
| SPR1-A8-03 | A8 | (brief pending) | Queued — re-review of SPR1-A2-03 |
| SPR1-A9-01 | A9 | [agents/briefs/SPR1-A9-01.md](../agents/briefs/SPR1-A9-01.md) | Briefed — queued; launches after SPR1-A2-02 integrates |

## Architecture decisions

| ADR | Decision | Status |
|---|---|---|
| [ADR-0001](adr/ADR-0001-implementation-stack.md) | Python control plane on host (systemd), stdlib-only core, unittest, TS+Vite UI, Compose for apps | Accepted by A0 — owner review requested |
| [ADR-0008](adr/ADR-0008-admin-console-access.md) | Admin console API is Platform Administrator only (403 `role_not_permitted` otherwise; logout always allowed; injected role resolver, fail closed) | **Accepted — owner decision 2026-12-30** |

## Risks and blockers

1. **Pi not connected (by design until deployment)** — development is **not** blocked. Real-device behavior, target-validation gates and benchmarks (DEVELOPMENT_PLAN Phases 0–2 and 11; ARCHITECTURE §9.5) execute when the owner starts deployment; until then they are recorded as deferred, never assumed.
2. **No Docker on dev host** — Compose artifacts will be authored and reviewed, not executed, until the Pi is available.
3. **Unknown external-drive state** — per DEVELOPMENT_PLAN §3, no formatting/partitioning until the drive's identity and contents are confirmed (requires the Pi).
4. **Python version skew** (SPR0 finding §8.3) — dev runtimes are 3.14.6 (system) and 3.12.14 (DSH-bundled); the Pi's Python (expected 3.13) is unverified. Rule: API surface ≤ 3.11; every suite runs under both dev runtimes.
5. **No git remote; single-commit history** — the repo exists only on this disk. Owner decision pending on a private remote (ARCHITECTURE §14).
6. **One shared git worktree** — **resolved by per-agent worktrees**: parallel specialists each get their own git worktree under `.worktrees/<agent>` (inside the workspace), pre-created by A0 on the task's branch from `main`. Specialists never switch branches and never see each other's working trees; A0's main worktree stays on `main` for governance. Serialized checkouts only apply to legacy single-worktree operations.
7. **Repository structure changed externally (2026-12-20 01:11 +06)** — outside this session, `develop` was force-renamed to `main` (tip preserved at `5292994`; the original baseline-branch pointer was overwritten) and an `origin` remote (github.com/Oblivion97/Olympusmons-HomeServer) was added and pushed, tracking `origin/main`. Per AGENT_SYSTEM §14 this was **reported, not silently absorbed**. **RESOLVED (2026-12-20):** owner confirmed — `main` is the primary branch (ADR-0002); push policy is manual, only on explicit owner request.

## Human approvals log

| Date | Request | Decision |
|---|---|---|
| 2026-12-20 | Proceed with development per the three planning documents (owner instruction) | Granted — "install the agent and carry out the development according to plan, architecture and documents" |
| 2026-12-20 | ADR-0001 implementation stack | Pending owner review (non-blocking for host-agnostic library code) |
| 2026-12-20 | **Owner actions requested (SPR0 report §9)** | Remote: done by owner (ADR-0002). **Owner direction: develop first, deploy later** — the Pi is only needed at deployment time, never for development. ADR-0001 review still pending |
| 2026-12-20 | Branch model + remote policy (external repo change reported per AGENT_SYSTEM §14) | **Confirmed by owner:** keep `main` as primary; push only on owner request → [ADR-0002](adr/ADR-0002-branch-model-and-remote-policy.md) |
