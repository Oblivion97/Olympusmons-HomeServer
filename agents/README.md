# How this agent team is instantiated (DeepSeek Harness)

The DSH session runs **one top-level agent ("lead")**, which plays role **A0**.
Specialists are created on demand as **isolated subagents** that receive:

1. their role file (`agents/roles/<role>.md`), and
2. the written task brief (`agents/briefs/<TASK-ID>.md`),

and are instructed to read the governing documents before planning. Subagents do not share the
lead's conversation context, so every prompt must point them at the files above.

## Instantiation rules

- **Fresh instance per task.** A specialist is not reused across unrelated tasks; its context dies with the task.
- **A8 independence.** The reviewer is always a separate, freshly spawned subagent instance from any implementer (AGENT_SYSTEM §15) — the same underlying model in a separate session is acceptable; the same session is not.
- **Naming.** Subagents take the role name: `a1-scout`, `a2-storage`, `a3-identity`, `a4-media`, `a5-backup`, `a6-ux`, `a7-reliability`, `a8-reviewer`, `a9-test`.
- **One writer per file domain.** Only one implementation subagent holds write ownership of a module at a time (AGENT_SYSTEM §6). Read-only roles may run in parallel with an implementer.
- **Reports.** Every specialist's final message must follow `agents/templates/completion-report.md`. A0 archives outcomes in `docs/STATUS.md`.

## Subagent prompt skeleton (A0 uses this)

```text
You are agent <ROLE> of the Olympus Mons development team.

1. Read agents/roles/<role-file>.md — it is your complete role definition.
2. Read agents/briefs/<TASK-ID>.md — it is your assignment; treat its mandatory fields as binding.
3. Read the governing documents it references under docs/.
4. Follow the lifecycle in agents/workflows/execution-workflow.md (inspect → plan → implement → self-test).
5. Forbidden: any R3 operation (destructive or security-critical) — see AGENTS.md. If a step
   appears to require one, stop and report instead of proceeding.
6. Return your completion report exactly in agents/templates/completion-report.md format.
   Distinguish verified facts from assumptions. Report commands actually run.
```

## What lives where

| Path | Contents |
|------|----------|
| `agents/roles/` | Role definitions A0–A9 (source: docs/OLYMPUS_MONs_AGENT_SYSTEM.md §3) |
| `agents/templates/` | Task-brief and completion-report templates |
| `agents/workflows/` | Execution lifecycle and parallelization policy |
| `agents/briefs/` | Actual task briefs, one file per task ID |
