# Olympus Mons — Status Board

Maintained by A0 (AGENT_SYSTEM §14). Last updated: 2026-12-20 (Asia/Dhaka).

## Delivery milestone tracker (DEVELOPMENT_PLAN §17)

| Milestone | Scope | Status | Evidence / notes |
|---|---|---|---|
| M0 | Discovery (host + drive inventory) | **Deferred — deployment phase** | Hardware facts are screenshot-derived [D] only; verified when deployment starts (DEVELOPMENT_PLAN §3). Development does not depend on it. |
| M1 | Safe platform (OS, network, container baseline) | **Deferred — deployment phase** | Executed on the Pi at deployment; Compose artifacts are authored in-repo meanwhile. |
| M2 | Storage foundation | **IN PROGRESS (software track)** | Code + unit tests developed host-agnostically per ADR-0001; the acceptance gate itself requires the Pi. |
| M3 | Admin foundation | pending | Starts after storage + identity contracts stabilize. |
| M4 | Safe storage operations | pending | — |
| M5 | Media beta | pending | Sequenced after M2–M4 (plan §16). |
| M6 | Backup beta | pending | — |
| M7 | Resource-aware beta | pending | — |
| M8 | Reliability candidate | pending | — |
| M9 | Production | pending | — |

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
| SPR1-A2-03 | A2 | [agents/briefs/SPR1-A2-03.md](../agents/briefs/SPR1-A2-03.md) | **Implementation complete — PASS** (183/183 both runtimes; red evidence per fix) on `task/SPR1-A2-03` (2 commits, 3 files); awaiting re-review |
| SPR1-A8-01 | A8 | [agents/briefs/SPR1-A8-01.md](../agents/briefs/SPR1-A8-01.md) | **Completed — APPROVE-WITH-CHANGES** (0 Critical/High, 3 Medium F1–F3, 5 Low F4–F7); report: [docs/reviews/SPR1-A8-01.md](reviews/SPR1-A8-01.md) |
| SPR1-A8-02 | A8 | [agents/briefs/SPR1-A8-02.md](../agents/briefs/SPR1-A8-02.md) | **Completed — APPROVE-WITH-CHANGES** (F1–F7 all verified fixed; new N1 Medium, N2–N4 Low); report: [docs/reviews/SPR1-A8-02.md](reviews/SPR1-A8-02.md) |
| SPR1-A8-03 | A8 | [agents/briefs/SPR1-A8-03.md](../agents/briefs/SPR1-A8-03.md) | In progress — re-review of `task/SPR1-A2-03` (fresh instance) |
| SPR1-A8-03 | A8 | (brief pending) | Queued — re-review of SPR1-A2-03 |
| SPR1-A9-01 | A9 | [agents/briefs/SPR1-A9-01.md](../agents/briefs/SPR1-A9-01.md) | Briefed — queued; launches after SPR1-A2-02 integrates |

## Architecture decisions

| ADR | Decision | Status |
|---|---|---|
| [ADR-0001](adr/ADR-0001-implementation-stack.md) | Python control plane on host (systemd), stdlib-only core, unittest, TS+Vite UI, Compose for apps | Accepted by A0 — owner review requested |

## Risks and blockers

1. **Pi not connected (by design until deployment)** — development is **not** blocked. Real-device behavior, target-validation gates and benchmarks (DEVELOPMENT_PLAN Phases 0–2 and 11; ARCHITECTURE §9.5) execute when the owner starts deployment; until then they are recorded as deferred, never assumed.
2. **No Docker on dev host** — Compose artifacts will be authored and reviewed, not executed, until the Pi is available.
3. **Unknown external-drive state** — per DEVELOPMENT_PLAN §3, no formatting/partitioning until the drive's identity and contents are confirmed (requires the Pi).
4. **Python version skew** (SPR0 finding §8.3) — dev runtimes are 3.14.6 (system) and 3.12.14 (DSH-bundled); the Pi's Python (expected 3.13) is unverified. Rule: API surface ≤ 3.11; every suite runs under both dev runtimes.
5. **No git remote; single-commit history** — the repo exists only on this disk. Owner decision pending on a private remote (ARCHITECTURE §14).
6. **One shared git worktree** — specialist subagents share this working directory; branch `checkout` operations must be serialized by A0 (only one active agent may switch branches at a time). Parallel subagents are limited to read-only analysis or file writes that survive checkout. **A0 discipline:** commit governance only from a verified `main` checkout; when a specialist holds the worktree mid-task, A0 applies governance to `main` via plumbing (temp index + `commit-tree` + `update-ref`, used 2026-12-20 `ecf990b`) instead of checkout/cherry-pick — never touches the specialist's working tree.
7. **Repository structure changed externally (2026-12-20 01:11 +06)** — outside this session, `develop` was force-renamed to `main` (tip preserved at `5292994`; the original baseline-branch pointer was overwritten) and an `origin` remote (github.com/Oblivion97/Olympusmons-HomeServer) was added and pushed, tracking `origin/main`. Per AGENT_SYSTEM §14 this was **reported, not silently absorbed**. **RESOLVED (2026-12-20):** owner confirmed — `main` is the primary branch (ADR-0002); push policy is manual, only on explicit owner request.

## Human approvals log

| Date | Request | Decision |
|---|---|---|
| 2026-12-20 | Proceed with development per the three planning documents (owner instruction) | Granted — "install the agent and carry out the development according to plan, architecture and documents" |
| 2026-12-20 | ADR-0001 implementation stack | Pending owner review (non-blocking for host-agnostic library code) |
| 2026-12-20 | **Owner actions requested (SPR0 report §9)** | Remote: done by owner (ADR-0002). **Owner direction: develop first, deploy later** — the Pi is only needed at deployment time, never for development. ADR-0001 review still pending |
| 2026-12-20 | Branch model + remote policy (external repo change reported per AGENT_SYSTEM §14) | **Confirmed by owner:** keep `main` as primary; push only on owner request → [ADR-0002](adr/ADR-0002-branch-model-and-remote-policy.md) |
