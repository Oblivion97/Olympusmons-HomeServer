# Task Brief — `<TASK-ID>`

> Fill **every** field before instantiating the specialist. A specialist must refuse a brief with
> empty mandatory fields and report back instead of guessing (AGENT_SYSTEM §9).

- **Task ID:** `SPR<milestone>-<role>-<nn>`
- **Milestone:** (M0…M9 / phase per docs/OLYMPUS_MONs_DEVELOPMENT_PLAN.md §17)
- **Agent role:** (A0–A9)
- **Problem statement:** (what is missing or wrong, in one paragraph)
- **User-visible expected behavior:** (what the owner/user observes when this is done)
- **Architecture reference:** (section references into docs/OLYMPUS_MONs_ARCHITECTURE.md)
- **Scope and files/modules owned:** (exact paths; exactly one owner)
- **Dependencies and API contracts:** (which modules/interfaces this consumes or must publish)
- **Constraints and forbidden actions:** (including risk class R0–R3 per AGENT_SYSTEM §8)
- **Acceptance criteria:** (testable statements — binary pass/fail)
- **Tests to run:** (exact commands; stdlib-first; note the Python/Node runtime to use)
- **Evidence to return:** (what the completion report must contain as proof)
- **Rollback strategy:** (how to revert this task safely)
- **Human approval requirement:** (none / R2 task-level / R3 owner-mandatory — never leave blank)

## Risk class quick reference (AGENT_SYSTEM §8)

| Class | Meaning | Approval |
|---|---|---|
| R0 | Read-only inspection | None |
| R1 | Reversible development change | Independent review before integration |
| R2 | Operationally significant (service config, migration, deployment) | Explicit task-level approval |
| R3 | Destructive or security-critical | **Owner approval mandatory — never inferred** |
