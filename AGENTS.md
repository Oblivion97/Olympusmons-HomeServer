# Olympus Mons — Agent System Entry Point

This repository implements the **Olympus Mons home-server platform** (target: Raspberry Pi 5,
8 GB, Debian 13 Trixie, ARM64). Development is executed by the role-based agent team defined in
[docs/OLYMPUS_MONs_AGENT_SYSTEM.md](docs/OLYMPUS_MONs_AGENT_SYSTEM.md).

**Governing documents — read in this order at the start of every work session (AGENT_SYSTEM §14):**

1. [docs/OLYMPUS_MONs_AGENT_SYSTEM.md](docs/OLYMPUS_MONs_AGENT_SYSTEM.md) — agent roles, orchestration, guardrails
2. [docs/OLYMPUS_MONs_ARCHITECTURE.md](docs/OLYMPUS_MONs_ARCHITECTURE.md) — architecture baseline V6
3. [docs/OLYMPUS_MONs_DEVELOPMENT_PLAN.md](docs/OLYMPUS_MONs_DEVELOPMENT_PLAN.md) — phased implementation plan
4. [docs/STATUS.md](docs/STATUS.md) — live status board: milestone tracker, tasks, decisions, approvals

## The installed team

| Role | Definition file | How it is instantiated |
|------|-----------------|------------------------|
| A0 Lead Orchestrator | [agents/roles/A0-lead-orchestrator.md](agents/roles/A0-lead-orchestrator.md) | The top-level session agent (never a subagent) |
| A1 Repository Scout | [agents/roles/A1-repo-scout.md](agents/roles/A1-repo-scout.md) | Subagent `a1-scout` |
| A2 Platform & Storage Engineer | [agents/roles/A2-platform-storage-engineer.md](agents/roles/A2-platform-storage-engineer.md) | Subagent `a2-storage` |
| A3 Identity & Security Engineer | [agents/roles/A3-identity-security-engineer.md](agents/roles/A3-identity-security-engineer.md) | Subagent `a3-identity` |
| A4 Media Platform Engineer | [agents/roles/A4-media-platform-engineer.md](agents/roles/A4-media-platform-engineer.md) | Subagent `a4-media` |
| A5 Backup & Recovery Engineer | [agents/roles/A5-backup-recovery-engineer.md](agents/roles/A5-backup-recovery-engineer.md) | Subagent `a5-backup` |
| A6 Admin UX / Product Engineer | [agents/roles/A6-admin-ux-engineer.md](agents/roles/A6-admin-ux-engineer.md) | Subagent `a6-ux` (activates after storage + identity contracts stabilize, §15) |
| A7 Resource & Reliability Engineer | [agents/roles/A7-resource-reliability-engineer.md](agents/roles/A7-resource-reliability-engineer.md) | Subagent `a7-reliability` |
| A8 Independent Reviewer | [agents/roles/A8-independent-reviewer.md](agents/roles/A8-independent-reviewer.md) | Subagent `a8-reviewer` — **always a fresh instance, never the implementer** |
| A9 Test & Release Engineer | [agents/roles/A9-test-release-engineer.md](agents/roles/A9-test-release-engineer.md) | Subagent `a9-test` |

Active-role policy (AGENT_SYSTEM §15): A0 + A1/A2 + A3/A8 + A4-or-A5 + A7/A9 are active from the
start; other specialists activate when their milestone begins.

## Non-negotiable rules (AGENT_SYSTEM §2, §8)

1. **One accountable orchestrator (A0).** Specialists never self-assign scope or expand it silently.
2. **Plan before edit. Inspect before plan.** Evidence over assumptions; report what was actually run and observed.
3. **R3 is human-only.** No formatting, partitioning, erasing, destructive migration, backup pruning,
   port exposure or access-policy change without explicit owner approval. A general instruction to
   "build the system" never implies R3 approval.
4. **No production improvisation.** No experiments on the live Pi; no uncontrolled destructive or
   failure tests on real user data.
5. **Never claim hardware results that were not measured.** Target validation is a named gate —
   it is recorded as pending, never assumed.
6. **Serialize shared surfaces.** Storage mount config, registry schema migrations, eject/migration
   engine, shared auth core, shared DB schema, host-level config and anything touching real drives
   are single-owner, one-at-a-time.
7. **A task is complete only when acceptance criteria and evidence are satisfied** — not when code exists.

## Working agreements

- Every specialist task is assigned with a written brief: [agents/templates/task-brief.md](agents/templates/task-brief.md)
  (mandatory fields per AGENT_SYSTEM §9). Briefs are archived under `agents/briefs/`, one file per task ID (`SPR<milestone>-<role>-<nn>`).
- Every specialist returns the standard report: [agents/templates/completion-report.md](agents/templates/completion-report.md)
  (mandatory items per AGENT_SYSTEM §10).
- Task lifecycle: [agents/workflows/execution-workflow.md](agents/workflows/execution-workflow.md)
  (define → inspect → plan → implement → self-test → independent review → integrate → target-validate → human approval → document).
- Architecture decisions are recorded in `docs/adr/`; integration status and approvals in [docs/STATUS.md](docs/STATUS.md).
- How this team maps to subagent execution in the running harness: [agents/README.md](agents/README.md).
- Branch model (ADR-0002, owner-confirmed): `main` is the primary branch — task work happens on
  `task/<TASK-ID>` branches, A0 integrates approved work with `--no-ff` merges, releases are tagged;
  specialists never commit to `main`. Pushes to `origin` are manual only, on explicit owner request.
