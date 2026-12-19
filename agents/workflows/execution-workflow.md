# Execution Workflow (AGENT_SYSTEM §5, §6, §11)

Every specialist task follows the same controlled lifecycle. A0 owns steps 1, 6, 7, 9 and 10;
the specialist owns steps 2–5.

| Step | Owner | What happens | Gate |
|---|---|---|---|
| 1 Define | A0 | Written brief in `agents/briefs/<TASK-ID>.md`: objective, scope, allowed files, dependencies, acceptance criteria, risk class, required tests, rollback, approval needs | Brief complete before any specialist is spawned |
| 2 Inspect | Specialist | Read current implementation, docs, tests, runtime evidence; report assumptions and conflicts **before** editing | Conflicts surfaced, not assumed away |
| 3 Plan | Specialist | Smallest implementation approach; data-model/API changes; migration impact; security implications; failure modes; rollback; test cases | — |
| 4 Implement | Specialist | Only assigned scope; no unrelated refactors; small changes | — |
| 5 Self-test | Specialist | Run relevant checks; report exact results; list tests not run explicitly | — |
| 6 Independent review | A8 (fresh instance) | Review diff + evidence against acceptance criteria; findings Critical/High/Medium/Low | Critical or High block integration |
| 7 Integration | A0 | Merge approved work; resolve contracts; run cross-module tests | — |
| 8 Target validation | A9 + specialists | Raspberry Pi 5 / Debian 13 ARM64 validation | Required before any "production-ready" claim |
| 9 Human approval | Owner | High-risk, production rollout, storage changes, security exposure, destructive actions (R2/R3) | Mandatory for R3 — never inferred |
| 10 Document | A0 | Update ADRs, runbooks, test evidence, known limitations | — |

## Parallelization policy (AGENT_SYSTEM §6)

**Safe in parallel:** repository/documentation review, independent UX mockups, threat-model research,
application compatibility research, separate modules with stable API contracts, test design that
does not mutate shared environments.

**Parallel only with explicit file ownership:** media↔backup integration, UI↔backend work after API
contracts are agreed, monitoring dashboards vs isolated service health checks.

**Always serialized:** storage mount configuration, storage registry schema migrations, safe-eject
and migration engine, shared authentication/authorization core, shared database schema changes,
production deployment and host-level configuration, any operation involving actual external drives.

Only one agent may modify a shared schema or host-level configuration at a time.

## Branch policy (AGENT_SYSTEM §11, adapted by ADR-0002 — owner-confirmed 2026-12-20)

- One branch per task: `task/<TASK-ID>` (branched from `main`).
- Small commits with clear purpose. Specialists never commit to `main`; A0 integrates approved work
  with `--no-ff` merges and tags releases (`vX.Y-mN`).
- Required independent review for storage, identity, backup, network and deployment changes.
- No secrets, private data, media or backup contents in Git. Pin known-good container versions for releases.
- Pushes to `origin` (github.com/Oblivion97/Olympusmons-HomeServer) are manual only — on explicit
  owner request; A0 never pushes autonomously and never force-pushes.
- Keep a changelog and architecture decision records.
