# ADR-0005 — Notification mutations and the audience rule (control-plane API)

- **Status:** ACCEPTED — authored by the delegated integration engineer
  (SPR2-A0-05); **A0 ratified as written at integration (2026-12-20, commit `6a306cd`),
  endorsed by A8 review SPR2-A8-09 (all 5 decisions verified against the code).** The
  runtime enablement decision below is deliberately NOT granted by the code approval:
  `OLYMPUS_NOTIFICATION_MUTATIONS_ENABLED=1` on any deployment remains R2 owner-gated
  per decision 3 until authentication exists (development/testing only).
- **Date:** 2026-12-20
- **Deciders:** A0 Lead Orchestrator (ratification pending)
- **Extends:** ADR-0003 §2 (read-only first; every future mutating endpoint
  requires its own brief, R2/R3 classification and owner gate) — this is that
  first mutating-surface decision.

## Context

The notification store (SPR2-A7-03, monitoring/README.md §12) is integrated:
`NotificationStore` with list/ack/resolve, refusals, dedup, audit trail, and
the audience model (`Audience.ADMIN` sees everything; `Audience.GENERAL`
renders sensitive parameters as `[redacted]`). Review SPR2-A8-08 R7-1 closed
the handoff gap: `NotificationRecord.to_dict()` serializes RAW sensitive
parameters, so the control-plane API (the non-admin surface) must carry the
RENDERED message, never the raw params.

Meanwhile the admin-UI AlertsView awaits the API. Without authentication
(reconciliation Q1 is deferred to the Phase 5 gateway task), every caller is
unauthenticated — and yet ack/resolve are mutations of admin-meaningful state
(R2-for-runtime). The API must therefore ship the endpoints the UI needs while
making it impossible for an unauthenticated deployment to mutate
notifications silently.

## Decision (proposals, per deliverable)

1. **Audience rule (R7-1).** Without authentication every caller is
   unauthenticated. Therefore EVERY notification-bearing response of this API
   — list items, mutation responses, and (trivially) error envelopes — serves
   the `Audience.GENERAL` rendering produced by the package itself
   (`record.render(Audience.GENERAL)`); sensitive parameters render as
   `[redacted]` (`monitoring.alerts.REDACTED_PLACEHOLDER`). The raw
   `template` and `params` are deliberately NOT mirrored into the API
   response model at all: nothing raw leaves the store through this API.
   Test-proven with a download-path fixture (a sensitive download path is
   seeded into the store and asserted absent from every response body, while
   `[redacted]` is asserted present in the rendered message).
   When authentication exists, an authenticated, capability-gated
   administrator surface may upgrade to `Audience.ADMIN` — that is a future,
   separately-briefed decision, not part of this proposal.

2. **Default-off mutation switch.** `POST /api/v1/notifications/{id}/ack` and
   `/resolve` exist but fail CLOSED: they return 503 `mutations_disabled`
   unless the environment sets
   `OLYMPUS_NOTIFICATION_MUTATIONS_ENABLED` to EXACTLY the string `1`
   (unset, `true`, `yes`, `on`, `0`, `1 ` — anything else — stays OFF; parsed
   fail-closed at settings load and checked BEFORE any store interaction, so
   a disabled deployment never even opens the store for a mutation). The
   route-safety test asserts the inventory INCLUDING this gating: with the
   default configuration the routes answer `mutations_disabled` and the store
   state and audit trail remain byte-for-byte unchanged.

3. **Deployment-enable condition = authentication exists.** The ack/resolve
   surface is R2-for-runtime. Enabling it in a DEPLOYED control plane requires
   (proposal) that the Phase 5 gateway authentication exists and that the
   operator's decision to set the switch is an explicit, documented,
   owner-accountable step — the flag alone does not constitute approval. Until
   then the only sanctioned enablement contexts are development and testing.
   A8 reviewers should treat any deployment with the switch enabled before
   authentication exists as a finding.

4. **Actor model (until authentication exists).** The request body must carry
   a non-empty `actor` (validated by the API: non-empty after whitespace
   stripping; the stripped value is what the store sees, for clean audit
   attribution). The actor is NEVER trusted blindly: authorization is the
   store's `authorized_actors` membership check (`NotificationPermissionError`
   → 403 `forbidden` envelope), and the store itself records the refusal
   audit event. The API opens the store with `OLYMPUS_NOTIFICATION_ACTORS`
   (comma-separated, optional; default = the package default `("admin",)`);
   an env value that parses to no actors is refused 503 at open time instead
   of silently widening the set.

5. **Store-boundary honesty.** The store contract has no count operation and
   no offset: the list endpoint therefore fetches the filtered set once
   (newest-first), computes the exact `total`, and slices `limit`/`offset`.
   The notification store is admin-scale by design (dedup coalescing bounds
   per-rule record growth); if volume ever justifies a store-level
   count/pagination method, that is a new store task with its own review. The
   `source` filter is an equality filter on any non-empty string (store
   contract); the known source vocabulary
   (`models.NOTIFICATION_RULE_SOURCES`) is served for the UI but does not
   gate the filter.

## Consequences

- The route inventory grows from 10 to 13 routes; the machine-checked
  inventory (`tests/controlplane/test_route_safety.py`) pins all 13 and the
  gating. No PUT/PATCH/DELETE exists anywhere.
- The API's HealthResponse `read_only` flag now reports the ACTUAL posture:
  `true` unless the mutation switch is enabled in this process.
- Health gains a conditional `notification_store` check (only when
  `OLYMPUS_NOTIFICATION_DB` is configured); configured-but-broken fails
  health closed like the registries.
- New error codes enter the API vocabulary: `mutations_disabled` (503) and
  `unknown_notification` (404); the store's permission/state refusals map to
  the established `forbidden` (403) / `illegal_transition` (409). The
  admin-UI contract's client vocabulary needs no change (`contract_violation`
  remains client-side); the CONTRACT.md endpoint table gains a real answer
  for Q8 (notification envelope) — reconciled in `controlplane/README.md`.
- If A0 amends any of these decisions at review, the amending commit must
  update this ADR, `controlplane/README.md`, and the pinning tests together —
  the tests are the enforcement, the ADR is the record.
