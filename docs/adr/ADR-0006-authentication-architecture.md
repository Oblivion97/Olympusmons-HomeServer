# ADR-0006 — Authentication architecture: session-gated API with Bearer-of-opaque-id (ACCEPTED)

- **Status:** ACCEPTED — authored as a PROPOSAL by A3 (SPR2-A3-02); **A0 ratified at integration
  (2026-12-22), endorsed by A8 review SPR2-A8-11 (fail-closed matrix, rate limiting and verifier
  boundary independently probed).** This ADR
  deliberately does NOT enable anything at runtime: mounting the gate in the controlplane is a
  separate A0-delegated wiring task, and every deployment enablement named below remains
  R2/R3 owner-gated (consistent with ADR-0003 §2 and ADR-0005 decision 3). The keyword-only `now`
  deviation is endorsed (a `TypeError` beats a silent clock fallback).
- **Date:** 2026-12-22
- **Deciders:** A0 Lead Orchestrator (ratification pending)
- **Extends:** ADR-0003 (control-plane API; Q1 "auth mechanism" is hereby answered at the core
  level), ADR-0005 decision 3 (the deployment-enablement condition "authentication exists" —
  this proposal, once implemented and wired, is that condition's fulfillment), ADR-0001
  (stdlib-only, API ≤ 3.11).
- **Consumes:** `identity/sessions.py` (SPR2-A3-01 — the `SessionStore` contract,
  `identity/README.md` §8), `identity/authorize.py` (`is_allowed` — the *next* gate after
  authentication, untouched by this ADR).
- **Implements:** ARCHITECTURE §6 "Account security" (unique user accounts; session/device
  inventory and revocation; login rate limiting and audit events; MFA for administrators
  where supported) and §14 ("Rate limits for authentication and user requests"; "Secrets kept
  outside version control and protected backups").
- **Code:** `identity/gateway.py` (gateway CORE — pure logic, host-agnostic) +
  `tests/identity/test_gateway.py` (86 tests). The controlplane wiring is NOT part of this
  ADR's implementation (follow-up task; the wiring contract is published in
  `identity/README.md`, gateway section).

## Context

The plan-vs-code audit (SPR2-A1-03, §5(h)) confirmed the top P1 gap: the control-plane API is
unauthenticated — no middleware exists anywhere (`controlplane/README.md` §1: "Auth: none
yet"), every caller is unauthenticated, and ADR-0005 therefore forces every notification
response into the GENERAL audience and keeps the ack/resolve mutations disabled (503
`mutations_disabled`) even with the switch set. The session substrate exists (SPR2-A3-01):
`SessionStore.validate()` is the authentication gate, revocation is immediate and audited, and
the store contract pins the boundary — the gateway supplies **opaque session ids**, the store
never generates or inspects id content (`identity/README.md` §8.1).

What was missing is the gateway CORE that composes: the public-route exemption, the
Authorization-header parsing, the store-backed session validation, the login orchestration,
and the §6-mandated login rate limiting — none of which the store provides (deliberately:
§8.3 — the store answers exactly "is this caller logged in as this subject right now?").

## Decision (proposals, per deliverable)

1. **Session-gated API, deny by default.** Every route of the control-plane API requires a
   valid session EXCEPT the explicit public allowlist. The default exemption set is exactly
   `GET /openapi.json` and `GET /api/v1/health` (the machine-readable schema and the
   deployment probe — both are safe to expose unauthenticated; ADR-0003's docs routes stay
   disabled). Matching is **exact and case-sensitive with no normalization** — no
   trailing-slash tolerance, no prefix rules — because every normalization rule is a silent
   allowlist-widening vector. Unknown route classes, unrecognized paths and unknown shapes
   classify as **protected** (never public). The wiring MUST mount the gate so that a route
   not matched by any registered pattern also denies (fail closed at the framework layer,
   not only for known routes).
2. **Bearer-of-opaque-id authentication.** The sole accepted credential presentation is
   `Authorization: Bearer <opaque session id>` (RFC 7235: scheme case-insensitive; RFC 6750:
   a single token segment). The opaque id is validated **exclusively** through
   `SessionStore.validate(session_id, now=now)` — the store remains the single
   authentication authority; the gateway never re-implements expiry/revocation logic. Deny
   reasons are machine-readable constants: `missing_authorization`, `malformed_authorization`
   (structure), `unknown_scheme`, `unknown_session`, `expired`, `revoked`, plus a defensive
   `store_error` for unexpected store faults. Deny decisions carry **no attacker-controlled
   material** — the presented bearer value is never echoed into any decision, outcome, audit
   record or representation. An authenticated decision yields the `subject` (the account
   identity the wiring then capability-checks with `is_allowed` — the §8.3 boundary stands:
   session validity authenticates, roles authorize).
3. **The credential-verifier boundary (no credentials in the core).** The gateway core holds
   **no password hashing, no credential storage, no token/session-id generation, no secret
   material** (grep-proven by test). Login is orchestrated over an **injected verifier**
   interface: `verify(subject, credential) -> bool`. Its real implementation is
   **deployment-side (R2, Pi-gated)**: it owns secret handling per ARCHITECTURE §14/§15 —
   secrets outside version control, no secret material in logs or audit events. The core
   fail-closes on verifier pathology: a raise or a non-`bool` return is a
   `verifier_error` deny (counted as a login failure). Development/testing uses a fixture
   verifier only. This is the §6 "Strong passwords and MFA for administrators where
   supported" seam: password policy, MFA-for-admins and account lookup are verifier
   deployment concerns; the core provides the enforcement point where they plug in.
4. **Login issues sessions through the store — id and TTL are caller-supplied.** On a
   verified login the service calls `SessionStore.create(subject, session_id, ttl_seconds,
   device_label, now=now)` with an **opaque id generated by the deployment** (the R2
   deployment generates ids securely — e.g. a hash-derived surrogate per README §8.1 — never
   the core) and a **deployment-configured TTL** (README Q7). The core never generates,
   hashes, reformats or derives either value. Store refusals (duplicate opaque id, invalid
   TTL) deny with `session_create_failed` WITHOUT consuming rate-limit budget (a caller-contract
   failure is not a brute-force signal); unexpected store faults deny with `store_error`.
   Success yields `(session, created)` and an auditable structured record (`login_succeeded`).
5. **Public-route allowlist as the ONLY exemption.** `GatewayPolicy` is the single source of
   the exemption truth; it rejects malformed configuration at construction
   (`GatewayPolicyError`) so a typo can never become an accidental exemption, and supports an
   empty allowlist (deny everything — the most fail-closed posture, appropriate for
   maintenance mode). The composed gate (`evaluate_route`) returns the route class plus the
   authentication decision, so the wiring answers exactly one question per request.
6. **Login rate limiting — pure sliding-window policy (§6 requirement).** `RateLimitPolicy`
   is a pure, in-memory policy object with **caller-supplied time** (no clocks in the core —
   every check/record takes `now`). Semantics: a per-subject sliding window over recorded
   failures (`max_attempts` within `window_seconds` → deny), an optional per-subject lockout
   after saturation (fixed-length; not extended by later failures; `[start, end)` interval),
   and a platform-wide global window (deny every login under coordinated pressure). Limiter-
   denied attempts never reach the verifier and are not recorded (no budget self-extension);
   a successful login clears that subject's window and lock (default policy; the global
   window is never cleared by success). Deny reasons: `subject_locked`, `subject_window`,
   `global_window` — each with a `retry_after_seconds` hint. **Documented defaults are
   policy, not guarantees:** 5 attempts / 300 s per subject, 100 / 300 s global, 900 s
   lockout — a reviewed starting point the deployment MUST deliberately configure (and may
   disable the lockout with `lockout_seconds=0`). The wiring persists the structured login
   audit records (`login_succeeded` / `login_failed` / `login_rate_limited` — ARCHITECTURE §6
   "login rate limiting and audit events"); the policy's counters are per-process, so a
   deployment needing restart-persistent counters is a future, separately-briefed store
   task (open question below).
7. **No clocks in core — structural, not conventional.** Every gateway entry point takes
   `now` as a **required keyword-only, timezone-aware `datetime`** (the rate-limit policy
   additionally accepts numbers). The core never reads a clock and never relies on a store
   clock default: `validate`/`create` are always called with `now=` explicitly. Keyword-only
   enforcement makes an accidental clock use a `TypeError` rather than a silent fallback
   (a deliberate deviation from the brief's positional sketch — A0 adjudicates).

## Consequences

- **ADR-0005 decision 3's condition becomes satisfiable:** once this core is wired into the
  controlplane (follow-up A0-delegated task per the brief), a deployment MAY set
  `OLYMPUS_NOTIFICATION_MUTATIONS_ENABLED=1` — the switch itself remains R2 owner-gated and
  the operator step must be explicit and documented; A8 reviewers treat an enabled switch
  without a wired authentication gate as a finding.
- **ADR-0003 Q1 is answered at the core level** (mechanism: session-gated Bearer-of-opaque-id);
  its second half — *which capability gates the UI shell* — remains open (identity README
  Q2: the Read-only Operator holds no capabilities; an explicit architecture decision is
  needed, not a guess).
- **The audience rule (ADR-0005 decision 1) may be upgraded per surface** — an authenticated,
  capability-gated administrator surface serving `Audience.ADMIN` is now technically
  possible; that upgrade is a future, separately-briefed decision.
- **New API vocabulary for the wiring task** (proposal): `401 unauthorized` with a
  machine-readable deny reason for protected routes (the ADR-0005-era `unauthorized` envelope
  gains a reason field), `429 rate_limited` with `retry_after` for login, `503 store_error`
  for store faults. The route inventory grows by the login route (e.g. `POST /api/v1/auth/login`)
  — each with its own brief, R2/R3 classification and owner gate per ADR-0003 §2.
- **The rate-limit policy is in-memory and per-process** — adequate for the single-instance,
  LAN-only home server (§14); horizontal deployments would need a shared store (out of
  scope; open question below).
- **Nothing is enabled by this ADR.** The gateway core is inert until wired; the wiring task
  must preserve fail-closed behavior end-to-end (deny on any wiring fault, not only on
  rejected credentials).

## Open questions for the wiring/deployment tasks

- **Q9 — opaque-id generation policy (R2):** the exact secure id construction (e.g.
  hash-derived surrogate of a random token, per README §8.1) and its storage are
  deployment-side; the core's tests pin only that ids pass through verbatim.
- **Q10 — TTL and renewal policy (Q7 carry-forward):** the deployment configures the login
  TTL and any renewal/sliding-expiry policy; the store accepts any positive TTL.
- **Q11 — persistent rate-limit counters:** per-process counters reset on service restart;
  if the owner wants restart-persistent lockouts, that is a new store task (dedicated-DB
  rule applies).
- **Q12 — admin MFA (§6/§14):** "MFA for administrators where supported" is a verifier
  deployment feature (step-up at login or per-sensitive-operation); the core's verifier
  boundary is the plug point. An explicit decision is needed before any deployment claims
  MFA.
- **Q13 — login route shape:** the wiring task defines the login endpoint's request/response
  envelope (subject+credential body, session bearer response) and its exact rate-limit
  surface; this ADR fixes only the semantics behind it.

## Wiring notes (A0, 2026-12-27 — SPR2-A0-07, review SPR2-A8-17)

These record how the accepted decisions were wired. They do not change any decision.

- **Effective allowlist (decision 1/5):** the wired controlplane's allowlist is the core default
  (`/openapi.json`, `/api/v1/health`) **plus `/api/v1/auth/login`**, which cannot require a
  session and is protected by the mandatory rate limit instead. Matching is path-based; other
  methods on these paths get the router's 405.
- **Token vs id (decision 4, Q9):** the controlplane draws a random bearer token at login and
  stores only its SHA-256 hash as the opaque session id; the gate hashes the presented bearer
  before calling the core. The raw token is never stored, logged or audited (identity/README §8.1).
- **Duplicate `Authorization` headers** are denied `malformed_authorization` by the wiring.
- **Authorization is not wired yet:** any valid session has full API access until capability
  checks (`is_allowed`) are briefed. ADR-0005's mutation switch must not treat "authentication
  exists" as sufficient on its own.
