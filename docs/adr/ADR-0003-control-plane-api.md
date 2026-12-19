# ADR-0003 — Control-plane HTTP API: FastAPI, read-only first

- **Status:** Accepted by A0 (development-start decision for Phase 5) — flagged for owner review
  (extends ADR-0001 §6, which deferred this decision to the Phase 5 task)
- **Date:** 2026-12-20
- **Deciders:** A0 Lead Orchestrator

## Context

The admin-UI scaffold (SPR1-A6-01, integrated) drafted `admin-ui/api/CONTRACT.md` — the REST surface
it expects — with 8 assumption envelopes and 13 open questions. The control-plane HTTP API is the
piece that reconciles that draft and exposes the integrated module contracts (storage registry +
dependencies + eject preview, admission evaluation, identity roles/capabilities, audit) to the UI.
The dev host has no Docker; the API is pure Python over the module libraries.

## Decision

1. **Framework: FastAPI + uvicorn, pydantic v2 models** mirroring the published contracts. Rationale:
   automatic OpenAPI (the UI client can be generated/validated against it), pydantic validation
   aligns with the fail-closed guard philosophy, first-class async for the future host service,
   mature ARM64 support. `httpx` added as a test-only dependency (FastAPI TestClient).
2. **Read-only first.** The Phase 5 API task ships ONLY safe surfaces: GET endpoints plus the pure
   admission `evaluate` POST (computation, no state). NO mutating endpoints (eject execution,
   registration approval, pruning, user management) — those are later tasks, each owner-gated per
   the R2/R3 regime. A machine-checked route-safety test enforces this.
3. **Versioned prefix** `/api/v1/…`; UI served as static files by the same service later
   (same-origin, no CORS in this task).
4. **Testing deviation (documented):** API tests run under the system Python 3.14 only — the DSH
   bundled runtime does not carry the web stack and A0 will not install packages into the harness
   runtime. Core libraries keep their dual-runtime guarantee; this deviation applies to the API
   layer only and is recorded in every evidence record.
5. **Dependencies pinned** in `controlplane/requirements.txt` (exact versions recorded at install);
   Pi deployment installs the same pins in a venv (target-validation gate).

## Consequences

- `pydantic` models must track contract drift — the admin-UI drift-pinning philosophy extends to
  the API (a crosscheck test asserts API shapes vs the Python contract constants).
- The API task must reconcile `admin-ui/api/CONTRACT.md` (Q1–Q13) and publish a reconciliation
  table; amendments are expected and documented.
- Read-only now does not mean read-only forever: every future mutating endpoint requires its own
  brief, risk classification (R2/R3), and owner gate.
