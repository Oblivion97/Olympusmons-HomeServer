# ADR-0002 — Branch model and remote policy (owner-confirmed)

- **Status:** Accepted (owner decision, 2026-12-20)
- **Deciders:** Owner via direct confirmation; recorded by A0

## Context

On 2026-12-20 at 01:11 (+06), outside the agent session, the repository was restructured:
`develop` was force-renamed to `main` (tip preserved; the original baseline branch pointer was
overwritten) and an `origin` remote (https://github.com/Oblivion97/Olympusmons-HomeServer) was
added and pushed, tracking `origin/main`. This conflicted with the documented branch policy
(AGENT_SYSTEM §11: protected `main`, integration on `develop`). Per AGENT_SYSTEM §14 the
discrepancy was reported rather than silently absorbed, and the owner confirmed intent.

## Decision

1. **`main` is the primary branch.** Task work happens on `task/<TASK-ID>` branches; A0 integrates
   approved work with `--no-ff` merges; releases are tagged (e.g., `v0.1-m2`).
2. **Specialists never commit to `main`.** Direct `main` commits are limited to A0's governance and
   integration commits (docs, ADRs, review reports, status updates, merges).
3. **AGENCY note:** AGENT_SYSTEM §11's "no direct commits to the protected `main` branch" is
   superseded for this repository by this ADR. The underlying intent is preserved: no specialist
   ever touches `main`, review gates still block integration, and history stays reviewable via
   task branches.
4. **Push policy: manual only.** Pushes to `origin` happen exclusively on explicit owner request.
   A0 never pushes (and never force-pushes) autonomously.

## Consequences

- `origin/main` may lag `main` between owner-requested pushes; STATUS.md notes the last known
  pushed state after each push.
- Future briefs branch from `main`, not `develop`; references to `develop` in older briefs are
  historical.
- The baseline commit of the original protected `main` (445c5fa) remains reachable via reflog and
  is an ancestor of `main`.
