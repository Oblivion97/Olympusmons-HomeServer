# Olympus Mons — Identity & Permission Model (SPR1-A3-01, SPR1-A3-02, SPR2-A3-01, SPR2-A3-02)

Owner: **A3 Identity & Security Engineer** · Milestone: **M3 admin foundation (groundwork, software track)** ·
Sessions: **M3/M5 auth-session groundwork** (`agents/briefs/SPR2-A3-01.md`) · Gateway: **SPR2-A3-02** (`agents/briefs/SPR2-A3-02.md`, § 9)
Brief: `agents/briefs/SPR1-A3-01.md` · Architecture: `docs/OLYMPUS_MONs_ARCHITECTURE.md` §6, §13.2, §14
Stack: Python API surface ≤ 3.11, standard library only (ADR-0001), unittest, host-agnostic pure logic.

> **Status:** the authorization model, its contracts, the session/revocation substrate and the
> fail-closed authentication-gateway CORE are implemented and unit-tested host-agnostically
> (224 tests, green under both dev runtimes 3.14.6 and 3.12.14).  No claim in this README
> depends on hardware; deployment-phase validation is a separate gate.  The gateway core is
> **not wired into the controlplane** — that is a separate A0-delegated task (§ 9.7).

---

## 1. Scope — what this package is, and is not

This package is the platform's **authorization core**: the six roles of ARCHITECTURE §6, the
per-domain capability matrices, the `is_allowed` evaluation contract, the explicit auditable
grant concept for cross-user backup access, the §6 session/device lifecycle substrate (§ 8,
SPR2-A3-01) and — since SPR2-A3-02 — the **fail-closed authentication-gateway core** (§ 9).

It still contains **no credential or secret handling, no password logic, no password hashing,
no token or session-id generation, no user database and no clocks** — the gateway core inherits
exactly the same boundary (§ 9.1).  The credential-verifier behind the login service is an
**injected interface**; its real implementation is deployment-side (R2, Pi-gated).  The future
auth service / controlplane wiring owns identity resolution (which roles a real person
currently holds), the login route, MFA and the audit trail's persistence; it calls into this
package for authentication (gateway + sessions) and the actual "may X do Y?" decision.  The
authorization *decisions* and the gateway *decisions* stay pure functions; the session store
is the lifecycle substrate with a dedicated SQLite database (§ 8).

The shared authorization core is a **serialized surface** (AGENT_SYSTEM §6): one A3 task at a
time.  Changes to the matrices, evaluation semantics or the session contract must go through A3.

## 2. Published contract

| Module | Publishes | Purpose |
|---|---|---|
| `identity.model` | `Role`, `Domain`, capability constants, `ROLE_CAPABILITIES`, `CAPABILITY_CELLS` | Pure data: roles, domains, both §6 tables transcribed cell by cell |
| `identity.authorize` | `is_allowed`, `allowed_capabilities`, `split_roles`, `coerce_domain` | Deny-by-default evaluation + introspection |
| `identity.grants` | `BackupAccessGrant`, `grant_allows`, `is_allowed_with_explicit_grants`, `is_well_formed_grant` | Explicit, auditable, revocable cross-user backup access |
| `identity.sessions` | `SessionRecord`, `SessionStore`, `AuditEvent`, typed errors | §6 session/device inventory and revocation on a dedicated `session-schema` v1 DB (§ 8) |
| `identity.gateway` | `GatewayPolicy`, `authenticate`, `LoginService`, `RateLimitPolicy`, typed decisions + deny-reason constants | Fail-closed authentication-gateway core: public-route allowlist, Bearer-of-opaque-id validation, login orchestration, login rate limiting (§ 9) |

Consumed as a submodule import (`from identity.gateway import …`) — the gateway does not
re-export through the package `__init__` (its surface is wiring-facing, not model-facing).

The primary entry point is:

```python
is_allowed(roles, domain, capability) -> bool
```

* `roles` — a `Role` enum value, a role id string (`"media_administrator"`), a verbatim §6
  display name string (`"Media Administrator"`, case-sensitive), or any iterable mixing these.
  Duplicates are harmless.  `None`/empty deny.
  **Warning (L-3, review SPR1-A8-05):** a comma-joined string such as
  `"media_administrator, backup_administrator"` is **one** role input, not a list of roles — it
  matches no role, denies, and `split_roles` reports the whole string as a single unknown entry.
  Always pass a list/set/tuple of separate role values; never join roles into one string.
* `domain` — `Domain.MEDIA`/`Domain.BACKUP` or their exact lowercase strings `"media"`/`"backup"`.
* `capability` — a capability identifier string (§ 4 below).

Result is `True` only when at least one known held role carries that capability in that domain.
Introspection counterparts: `allowed_capabilities(roles, domain)` (the full held set, for UI
gating) and `split_roles(roles)` (separates recognized roles from unrecognized entries so a
caller or the admin UI can surface configuration typos **without** weakening the deny default).

## 3. Roles (ARCHITECTURE §6, verbatim names)

| Role id | §6 name | §6 definition (abridged) | Media capabilities | Backup capabilities |
|---|---|---|---|---|
| `platform_administrator` | Platform Administrator | manages host-level settings, storage, users, service lifecycle, security and recovery | **none** (Q1) | **none** (Q1) |
| `media_administrator` | Media Administrator | manages media requests, libraries, quality profiles, download policies and media services | all 10 admin-column capabilities | none |
| `backup_administrator` | Backup Administrator | manages backup policies, quotas, retention, recovery and backup health | none | 7 admin-column capabilities |
| `general_media_user` | General Media User | browses and streams permitted libraries, manages personal watch state and submits requests | 5 general-column capabilities | none |
| `general_backup_user` | General Backup User | accesses only their own backup space and explicitly shared folders | none | 5 general-column capabilities |
| `read_only_operator` | Read-only Operator (optional) | views health and inventory without making changes | **none** (Q2) | **none** (Q2) |

A single person may hold multiple roles (§6); capabilities are the **union** over held roles per
domain.  Roles never inherit from each other: §6 keeps "Platform administration … separately
protected from ordinary media administration", and the brief binds the encoding: Platform
Administrator does **not** silently gain media-admin capabilities (Q1).

## 4. Capability matrices (encoded exactly per §6; verbatim row and cell text)

Every capability mirrors exactly one §6 table cell.  `identity.model.CAPABILITY_CELLS` holds the
complete transcription (20 media + 18 backup cells) and `tests/identity/` compares it against an
independent transcription of §6, so drift fails the build.

### 4.1 Media domain (`Domain.MEDIA`)

| §6 row (verbatim) | §6 Admin cell | §6 General-user cell | Capability id(s) |
|---|---|---|---|
| Browse permitted library | Yes | Yes | `browse_permitted_library` (both roles) |
| Stream | Yes | Yes | `stream` (both roles) |
| Personal watch history and continue watching | Yes | Yes | `personal_watch_history_and_continue_watching` (both roles) |
| Submit movie/series request | Yes | Yes | `submit_movie_series_request` (both roles) |
| Approve requests | Yes | No | `approve_requests` → Media Administrator |
| Manage download queue | Yes | No | `manage_download_queue` → Media Administrator |
| Change quality profiles | Yes | No | `change_quality_profiles` → Media Administrator |
| Delete or move library files | Yes | No | `delete_or_move_library_files` → Media Administrator |
| Manage media users | Yes | No | `manage_media_users` → Media Administrator |
| View system resource details | Yes | Limited status only | `view_system_resource_details` → Media Administrator; `view_limited_system_status` → General Media User |

### 4.2 Backup domain (`Domain.BACKUP`)

| §6 row (verbatim) | §6 Backup-admin cell | §6 General-user cell | Capability id(s) |
|---|---|---|---|
| View own files | Yes | Yes | `view_own_files` (both backup roles) |
| Upload/synchronize own files | Yes | Yes | `upload_sync_own_files` (both backup roles) |
| Restore own files | Yes | Yes | `restore_own_files` (both backup roles) |
| Access another user's files | **Explicit audited permission** | No | `access_another_users_files` — **no role**; explicit grant only (§ 6) |
| Manage quotas and retention | Yes | No | `manage_quotas_and_retention` → Backup Administrator |
| Configure backup jobs | Yes | Limited device settings | `configure_backup_jobs` → Backup Administrator; `configure_own_device_backup_settings` → General Backup User |
| Delete another user's data | **Restricted, audited** | No | `delete_another_users_data` — **no role**; explicit grant only (§ 6) |
| View physical drive inventory | Yes | No | `view_physical_drive_inventory` → Backup Administrator |
| Manage shared folders | Yes | Only assigned shares | `manage_shared_folders` → Backup Administrator; `access_assigned_shared_folders` → General Backup User (named "access" because §6's role text says the General Backup User "accesses … explicitly shared folders" — the cell is an access scope, not share administration) |

The two **grant-gated** capabilities (`access_another_users_files`, `delete_another_users_data`)
are in no role's capability set — not Backup Administrator's, not Platform Administrator's, not
the union of all six roles.  §6: *"Administrative access to another user's private backup data
must be explicit, logged and auditable.  Do not treat a generic administrator role as blanket
consent to browse personal files."*  Brief SPR1-A3-01 criterion 4 binds this encoding.

## 5. Evaluation semantics (normative)

1. **Deny by default, always.**  Unknown roles, unknown domains, unknown capabilities, empty or
   wrongly typed inputs evaluate to `False` — evaluation never raises, never guesses.
2. **Domain coercion.**  Only `media` and `backup` exist.  Different casing, or a host/platform
   domain (§6 defines no capability table for one), denies.
3. **Capability coercion.**  Capability must be a `str`.  There is no "wildcard".
4. **Role coercion.**  Exact match against role ids or §6 display names (case-sensitive).
   Unrecognized entries are ignored for evaluation and reported by `split_roles(roles)` so
   callers can detect persisted typos.  Unknown entries never poison known ones.
5. **Multi-role union, per domain.**  Allowed = union of the held roles' sets for the requested
   domain.  The two domains share no capability identifiers (disjoint namespaces, test-enforced).
6. **No implicit anything.**  Holding a "full" capability does not imply its "limited" variant
   and vice versa (`view_system_resource_details` ⊄ `view_limited_system_status` etc.); each §6
   cell is its own capability.  Cross-user backup capabilities are reachable only via grants.
7. **Purity.**  Evaluation performs no I/O, reads no clock, generates no identifiers, and never
   mutates its inputs; identical inputs always produce identical results.  This makes the core
   trivially unit-testable and lets the auth service cache decisions safely.
8. **Grants input totality (M-1, review SPR1-A8-05).**  In
   `is_allowed_with_explicit_grants` and `grant_allows`, evaluation never raises for any input
   shape: a `grants` entry that is not a `BackupAccessGrant` (e.g. a deserialized JSON row) is
   ignored — deny-contributing, exactly like an unknown role entry — and a non-iterable
   `grants` argument denies.  `is_well_formed_grant` likewise denies type-foreign input instead
   of raising.

## 6. Explicit auditable grants (cross-user backup access)

`BackupAccessGrant` is ordinary (non-secret) data — a recorded, revocable administrator
decision:

| Field | Meaning |
|---|---|
| `grant_id` | Caller-supplied unique id (the auth service issues it; the pure core never generates ids) |
| `subject_user` | The user who may act under the grant |
| `data_owner_user` | The user whose private backup space is addressed; must differ from subject |
| `capabilities` | Subset of `CROSS_USER_BACKUP_CAPABILITIES` (anything else is inert) |
| `issued_by` | Administrator identity for audit attribution |
| `issued_at` | Opaque ISO-8601 creation timestamp (data only — see Q4) |
| `reason` | Human-readable justification for the audit trail |
| `revoked` | Revocation flag.  Revocation is record state, not malformedness (L-1, review SPR1-A8-05): a revoked grant remains well formed (`is_well_formed_grant`) but is inert — it allows nothing |

Semantics: a grant matches **exactly** (subject, owner, capability), never applies to the
owner's own data, never reaches outside the backup domain, and is denied when revoked,
malformed, or non-matching.  `is_well_formed_grant` is the write-time structural check: it
**accepts** revoked grants (so a revocation update stays a storable, well-formed record) and
rejects malformed records, type-foreign input included — failing closed either way.  The
combined evaluator
`is_allowed_with_explicit_grants(roles, grants, domain=…, capability=…, subject_user=…,
data_owner_user=…)` returns role-derived **or** grant-derived allow, everything else deny — it
is the entry point the auth service should use wherever cross-user backup access is in play.
Like `is_allowed`, it is total: type-foreign `grants` entries are ignored, a non-iterable
`grants` argument denies, and no input shape raises (§ 5, item 8).

**Out of scope here (Phase 5 / auth service):** issuing, storing and listing grants; writing
the audit-log records ("logged and auditable" per §6); enforcing validity windows (Q4); and
rendering grants in the admin UX.

## 7. Domain independence (brief criterion 5, test-proven)

`tests/identity/` proves, exhaustively over **all 64 subsets of the six roles**:

* any combination of Media roles grants nothing in Backup, and vice versa;
* no media capability is ever allowed in the backup domain for any role subset (and the reverse);
* the two cross-user backup capabilities are denied for every role subset (roles can never
  imply them — only an explicit grant can);
* Platform Administrator and Read-only Operator hold nothing in either domain;
* media and backup capability namespaces are disjoint.

## 8. Sessions and device revocation (SPR2-A3-01)

Brief: `agents/briefs/SPR2-A3-01.md` · Architecture: §6 account security ("Session/device
inventory and revocation"), §13.2 ("devices and sessions"), §14 (audit events) · **Unlocks the
ADR-0005 decision-3 deployment-enablement condition** ("authentication exists") — see below.

### 8.1 The gateway boundary (hard constraint — no credential logic)

* **No credential/password/token-GENERATION logic, no password hashing, no secret material**
  exists in this module.  The gateway generates session tokens **securely** (R2 deployment
  work, Pi-gated) and supplies only *opaque strings*; this module records and validates the
  lifecycle and never creates, inspects, transforms or derives anything from token or id
  content.
* `session_id` must be an **opaque reference** — e.g. a hash-derived surrogate — not a raw
  bearer token.  The store records it verbatim as the correlation key.  A gateway that passed
  raw token material would violate this boundary (and put secret material into the audit
  trail); the contract treats the id as opaque so a correct gateway leaks nothing.
* The store requires a non-empty `actor` and a non-empty `reason` on every revocation for
  **audit attribution and quality**.  WHO may revoke is the admin API's authorization decision
  (capability model + gateway), not the store's — §6 defines no revocation capability, and
  inventing a second permission source in the store would be less auditable, not more.
* Defensive bounds are store-level sanity limits, not credential constraints: `session_id`
  ≤ 8192 chars, `device_label` ≤ 256, revocation reason ≤ 1024, subject/actor ≤ 256.

### 8.2 Store contract (`SessionStore` — dedicated SQLite DB, `session-schema` v1)

Dedicated database (never the volume/dependency/notification/file-inventory DBs — dedicated-DB
rule).  Open contract = the established N1/N2/F-6 zero-write refusal parity: refused opens
raise `SessionSchemaError` with the database left byte-identical and stable across repeated
opens (foreign tables **and views/triggers** with or without a stamp; own-named wrong-shape
tables never adopted; wrong version stamp refused; unreadable files refused; recovery DDL
atomic).  Mutations run inside `BEGIN IMMEDIATE` (F-1) and return records built from the same
transaction's committed state (F-6).  State refusals are audited in their own transaction
(F-4 style: `session_id` column NULL, the attempted id in the details).

| Method | Contract |
|---|---|
| `create(subject, session_id, ttl_seconds, device_label=None, *, now=None)` | Gateway at login.  Opaque id from caller; duplicate id → audited `session_create_refused` + `SessionExistsError`, existing record untouched.  Returns `(record, created)` (F-6).  The `session_created` audit event attributes the session to its subject. |
| `get(session_id)` | Raw record view (no validity judgment); unknown id → `SessionUnknownError`. |
| `validate(session_id, *, now=None)` | **The authentication gate.**  Returns the record iff not revoked and `now` is strictly before `expires_at` (the expiry instant itself is expired — fail closed).  Invalid → `SessionInvalidError` (`.reason` = `"expired"`/`"revoked"`); unknown → `SessionUnknownError`. |
| `revoke(session_id, *, actor, reason, now=None)` | Immediate and audited (`session_revoked`).  Already-revoked → audited no-op (`session_revoke_noop`; first revocation wins).  Unknown → audited refusal + `SessionUnknownError`. |
| `revoke_all_for_subject(subject, *, actor, reason, now=None)` | One audited `session_revoked` **per session revoked**, plus one `session_revoke_all` summary (recorded even when zero — the administrative action is always traceable).  Already-revoked sessions untouched.  Returns revoked records oldest-first. |
| `list_by_subject(subject)` | The §6 per-user session/device inventory (active + revoked, newest first). |
| `list_active(*, now=None)` | Platform-wide currently-valid sessions (§13.2 admin view); expiry evaluated on parsed timestamps in Python. |
| `events(*, session_id=None, category=None, limit=100)` | Audit trail, newest first (established store style). |

Audit vocabulary (category `sessions`): `session_created`, `session_create_refused`,
`session_revoked`, `session_revoke_noop`, `session_revoke_refused`, `session_revoke_all`.
Audit details never contain secret material (the id is an opaque reference by contract;
device labels and reasons are audit attribution data the caller controls).

### 8.3 Session validity gates AUTHENTICATION only (the precise boundary)

* `validate()` answers exactly one question: **"is this caller logged in as this subject
  right now?"**  It does not decide what the subject may do.
* Capability evaluation is **untouched**: `is_allowed(roles, domain, capability)` and the
  grants model are functions of role assignments and explicit grants only.  Creating,
  expiring or revoking sessions changes nothing in the model — pinned by tests
  (`BoundaryTests`).
* The gateway composes the two layers: an unauthenticated caller has no subject to authorize;
  an authenticated caller with a revoked/expired session fails the authentication gate before
  any capability check; a valid session does **not** itself confer capabilities — the
  subject's roles do (deny-by-default throughout).
* Revocation is immediate (the next `validate` denies) and audited (§6 account security).

### 8.4 ADR-0005 connection (deployment-enablement condition)

ADR-0005 decision 3 requires that control-plane notification mutations (ack/resolve) are
R2-for-runtime and may only be enabled in a deployment **when authentication exists**.  This
module is that condition's substrate: `SessionStore.validate()` is the authentication
existence primitive the gateway will build on.  This task enables nothing by itself — the
mutation switch remains owner-gated (R2), and the gateway work that consumes this contract is
a separately-briefed task.

### 8.5 Open questions carried by the gateway (R2)

The gateway CORE now exists (§ 9); these questions are consumed by its wiring/deployment
(ADR-0006 §"Open questions" continues the list):

* **Q6 — device identity:** `device_label` is display-only inventory text today; real device
  registration/identity (§13.2 "device registration and access revocation") is future work.
* **Q7 — TTL policy:** the store accepts any positive TTL; a deployment TTL/renewal policy
  belongs to gateway/deployer configuration, not this model (the gateway core already treats
  the TTL as caller-supplied — § 9.4).
* **Q8 — audit retention:** `events()` is bounded by `limit` (admin-scale by design, in the
  ADR-0005 decision-5 style); retention/pagination policy is future store work if volume ever
  demands it.

## 9. The authentication-gateway core (SPR2-A3-02)

Brief: `agents/briefs/SPR2-A3-02.md` · Architecture: §6 (account security), §14 (secrets, MFA,
rate limits) · ADR: `docs/adr/ADR-0006-authentication-architecture.md` (**PROPOSAL** — A0
ratifies at review) · Substrate: § 8 (`SessionStore`, SPR2-A3-01).

This section is **the contract for the A0-delegated controlplane wiring task**: what the wiring
injects, what it must call, and what it must never do.

### 9.1 The gateway boundary (hard constraints — inherited and extended)

* **No password hashing, no credential storage, no token/session-id generation, no secret
  material, no clocks** — grep-proven by test (`GatewayBoundaryTests`): the module contains
  none of `hashlib` / `secrets` / `urandom` / `random` / clock imports, and no credential
  value can appear in any decision, outcome or audit record it produces.
* **The credential-verifier is an injected interface**: `verify(subject, credential) -> bool`.
  The REAL verifier is deployment-side (R2, Pi-gated secret handling per §14/§15); development
  and testing use a fixture verifier only.  The core fail-closes on verifier pathology: a
  raise or a non-`bool` return → `verifier_error` deny, counted as a login failure.
* **The opaque session id and the TTL are caller-supplied at login.**  The deployment
  generates ids securely (§ 8.1 — e.g. a hash-derived surrogate of a random token) and
  configures the TTL (§ 8.5 Q7); the core passes both to the store verbatim and never
  generates, hashes, reformats or derives either.
* **`now` is a required keyword-only, timezone-aware `datetime`** on every store-facing
  entry point (`authenticate`, `LoginService.login`; the rate-limit policy also accepts
  numbers).  The core never reads a clock and never relies on a store clock default —
  `validate`/`create` are always called with `now=` explicitly.  (Deliberate deviation from
  the brief's positional sketch, flagged for A8/A0: keyword-only enforcement turns an
  accidental clock use into a `TypeError` instead of a silent fallback.)
* **Deny decisions carry no attacker-controlled material** — the presented bearer value is
  never echoed into any decision, outcome, audit record or representation (test-pinned).

### 9.2 Route policy (`GatewayPolicy`) — deny by default

```python
GatewayPolicy(public_routes=None)     # None → ("/openapi.json", "/api/v1/health")
policy.route_class(path) -> "public" | "protected"
policy.is_public(path) -> bool
policy.public_routes -> tuple         # verbatim, de-duplicated, in order
```

* Public routes are served only from the explicit allowlist; **everything else — including
  unknown route classes, non-string paths, `None` — is protected**.
* Matching is **exact and case-sensitive**: no normalization, no trailing-slash tolerance, no
  prefix rules (every normalization rule is a silent allowlist-widening vector).
* The default exemptions are exactly `GET /openapi.json` and `GET /api/v1/health` (the
  machine-readable schema and the deployment probe).  An **empty allowlist is valid** and
  denies every route (maintenance mode — the most fail-closed posture).
* Malformed configuration (non-string, empty-string, or non-iterable entries) raises
  `GatewayPolicyError` **at construction** — a typo must never become an accidental exemption.

### 9.3 Authentication (`authenticate`) — Bearer of opaque id

```python
authenticate(request_headers, session_store, *, now) -> AuthDecision
```

* Accepts any headers object exposing `.items()` (dict included); the `Authorization` header
  name is matched **case-insensitively** (HTTP), the value used verbatim.
* Parses `Bearer <opaque session id>` — scheme case-insensitive (RFC 7235), exactly one
  credential segment (RFC 6750); anything else is `malformed_authorization` or
  `unknown_scheme`.
* Validates **exclusively** through `session_store.validate(session_id, now=now)` — the store
  is the single authentication authority (§ 8.2); the gateway never re-implements
  expiry/revocation logic and never judges id content.
* `AuthDecision` (frozen dataclass, `.to_dict()`): allow → `subject` + `session_id` +
  `session` record; deny → machine-readable `reason` from:

  | Reason | Case |
  |---|---|
  | `missing_authorization` | no usable Authorization header |
  | `malformed_authorization` | present but not `scheme + single token` (incl. an oversized reference the store must refuse) |
  | `unknown_scheme` | non-Bearer scheme |
  | `unknown_session` | store: `SessionUnknownError` |
  | `expired` | store: `SessionInvalidError("expired")` — the expiry instant itself is expired (fail closed, § 8.2) |
  | `revoked` | store: `SessionInvalidError("revoked")` — revocation is immediate (§ 8.3) |
  | `store_error` | unexpected store fault or a record without a usable subject — defensive, denies |

* Total on hostile request data: **every failure denies, none raises**.  `GatewayPolicyError`
  is reserved for caller contract violations (a naive/absent `now`).
* `evaluate_route(policy, path, headers, store, *, now)` composes the two gates for the
  wiring: public → `(public, None)`; everything else → `(protected, authenticate(...))`.

### 9.4 Login (`LoginService`) — verifier in, session out

```python
service = LoginService(verifier, session_store, rate_limit_policy)
service.login(subject, credential, session_id, ttl_seconds, *,
              now, device_label=None) -> LoginOutcome
```

* Flow: rate-limit check → subject shape → credential shape (`str`) → **injected verifier**
  → `store.create(subject, session_id, ttl_seconds, device_label, now=now)` → success clears
  the subject's rate-limit state.
* Allow: `LoginOutcome.allowed=True` with the created session's `session_id`/`session` and an
  audit record `{"event": "login_succeeded", "subject", "session_id", "at"}`.
* Deny (never raises): machine-readable `reason` — `rate_limited` (with
  `retry_after_seconds`), `invalid_credentials` (verifier said no / bad subject or credential
  shape; **counts against the rate limit**), `verifier_error` (verifier raised or returned a
  non-`bool`; counts), `session_create_failed` (store refused: duplicate opaque id, invalid
  TTL — caller-contract failure, **does not count**), `store_error` (unexpected store fault;
  does not count).  Every deny carries a structured audit record
  (`login_failed` / `login_rate_limited` + `reason` + optional `detail`).
* The credential is **never** stored on the outcome, in `audit`, or in any derived
  representation (test-pinned by rendering every deny outcome and asserting absence).

### 9.5 Rate limiting (`RateLimitPolicy`) — pure sliding windows

```python
RateLimitPolicy(*, max_attempts=5, window_seconds=300.0,
                global_max_attempts=100, global_window_seconds=300.0,
                lockout_seconds=900.0, reset_on_success=True)
policy.check(subject, now)          -> RateLimitDecision   # pure read
policy.record_failure(subject, now) -> RateLimitDecision   # credential-stage failure
policy.record_success(subject, now) -> None                 # clears subject window + lock
```

* **No clocks**: `now` is an aware `datetime` or a real number; window arithmetic happens on
  caller-supplied instants only — deterministic given the call sequence (test-pinned).
* **Per-subject sliding window**: `max_attempts` failures inside `window_seconds` → deny
  (`subject_window`) until enough age out (an event at exactly `now - window_seconds` is
  already expired — strict boundary).
* **Lockout**: recording the failure that saturates the window locks the subject for
  `lockout_seconds` (`subject_locked`; interval `[start, end)`; never extended by later
  failures; `lockout_seconds=0` disables lockout).  Limiter-denied attempts never reach the
  verifier and are **not recorded** (no budget self-extension).
* **Global window**: every recorded failure also fills a platform-wide window;
  `global_max_attempts` failures inside `global_window_seconds` → deny every subject
  (`global_window`) until enough age out.  Successes never clear it.
* Deny precedence: subject lock → subject window → global window; each deny carries a
  `retry_after_seconds` hint.
* **The documented defaults are POLICY, NOT GUARANTEES.**  ARCHITECTURE §6 mandates login
  rate limiting but fixes no numbers; 5/300 s per subject, 100/300 s global, 900 s lockout is
  a reviewed starting point that the deployment MUST deliberately configure (ADR-0006 §6).
* State is in-memory and per-process (a restart clears counters); bucket keys are bounded
  (`MAX_RATE_LIMIT_KEY_LENGTH = 256`; long/whitespace-padded subjects share buckets — hostile
  shapes can neither crash nor bloat the policy).  Restart-persistent counters would be a
  future store task (ADR-0006 Q11).

### 9.6 What the wiring must never do (the §6/§14 invariants, restated for the wiring task)

1. **Never pass credential material into the core** beyond the verifier call: no password
   storage, no hashing, no secret material in headers parsed by `authenticate` (the bearer
   value is consumed, never stored).
2. **Never generate session ids in the core's place** — the wiring/deployment generates the
   opaque id securely (§ 8.1) and the TTL; the store refuses duplicates.
3. **Never read a clock into the gateway** — always pass `now` explicitly (aware `datetime`).
4. **Never widen the allowlist implicitly** — public routes only by explicit, reviewed
   configuration change; a new public route is an R2 decision with its own brief.
5. **Never serve a protected route on a wiring fault** — a broken store, a missing policy or
   any unexpected exception must deny (the core already does; the wiring must not catch-and-
   allow anything).
6. **Never decide capabilities from session validity** — after `authenticate` allows, the
   wiring authorizes with `is_allowed` / `is_allowed_with_explicit_grants` (§ 8.3 boundary);
   session validity authenticates, roles authorize.
7. **Never persist the structured login audit records nowhere** — ARCHITECTURE §6 requires
   "login rate limiting and audit events"; the wiring persists `LoginOutcome.audit` verbatim
   (it contains no secret material by construction).
8. **Never expose the login route unthrottled** — `LoginService` already applies the policy;
   the wiring must not bypass it (e.g. by calling the store directly).

### 9.7 Enablement status (nothing is switched on by this task)

The gateway core is a library: **no controlplane route requires authentication yet** because
the wiring does not exist.  Consequences, in order:

1. The A0-delegated wiring task mounts `evaluate_route`/`authenticate` + `LoginService` in
   the controlplane (per ADR-0006 §5/§7: `401 unauthorized` + reason on protected routes,
   `429 rate_limited` + `retry_after` on login, `503 store_error` for store faults).
2. Only after that wiring does ADR-0005 decision 3's condition ("authentication exists")
   hold in a deployment — and even then `OLYMPUS_NOTIFICATION_MUTATIONS_ENABLED=1` remains
   R2 owner-gated (the flag alone is not approval).
3. The real verifier, secure id generation, TTL policy, MFA-for-admins (§6/§14; ADR-0006
   Q10/Q12) and audit persistence are deployment/wiring work, Pi-gated where they touch
   secrets.

## 10. Open questions / flagged ambiguities (for A6 and Phase 5)

These are the spots where §6 does not fully determine the encoding.  Per the brief, the model
encodes what §6 states and **flags rather than guesses**:

* **Q1 — Platform Administrator's service-domain capabilities.**  §6 assigns the role
  host-level duties ("host-level settings, storage, users, service lifecycle, security and
  recovery") but gives it **no cells** in either permission table.  Encoded: no media or backup
  capabilities at all (deny-by-default; §6 keeps platform administration "separately protected
  from ordinary media administration", and the brief forbids silently granting media-admin
  powers).  If the owner wants the Platform Administrator to operate media/backup services
  directly, the §6-conformant options are (a) assign the person both roles (multi-role is
  supported), or (b) extend the matrices by an explicit decision.  A host/platform **domain**
  with its own capability table does not exist in §6 and was deliberately not invented here.
* **Q2 — Read-only Operator's viewing scope.**  §6 defines the role ("views health and
  inventory without making changes") but gives it **no cells** in either permission table, and
  the two table columns only cover Admin and General user.  Encoded: no capabilities in either
  domain.  Note §5 of the architecture lists "Monitoring stack — Admin" access, which suggests
  health viewing is platform-tier; a future architecture decision should either add explicit
  view-only cells or define a platform-domain capability set.  Until then the role denies
  everything here.
* **Q3 — Full vs. limited capability pairs, no subsumption.**  Three §6 rows have asymmetric
  cells and were encoded as **distinct** capabilities (§ 4): full-detail vs "Limited status
  only", backup jobs vs "Limited device settings", shared-folder administration vs "Only
  assigned shares".  Consequence: a Media Administrator answering a "limited status" UI check
  with `view_limited_system_status` would be denied — there is no implicit subsumption (and
  symmetrically, the Backup Administrator does not hold the general user's scoped cells).  A6
  must check the specific capability each UI surface needs, or request a subsumption rule as an
  explicit matrix change.  The intended scope of "Only assigned shares" (access vs. manage) is
  disambiguated from §6's role text ("accesses … explicitly shared folders"); confirm.
* **Q4 — Grant validity windows and audit trail.**  Grants carry `issued_at` as opaque data and
  a `revoked` flag; time-based expiry enforcement is deliberately excluded from the pure core
  (it would break determinism/purity).  The auth service must (a) enforce any validity window,
  (b) write the audit records §6 requires ("explicit, logged and auditable"), and (c) confirm
  with A0 how grant records are persisted and who may revoke.
* **Q5 — Capability granularity feedback.**  Capability ids are stable strings documented in
  § 4; if the Phase 5 UI or the auth service needs finer granularity (e.g. per-request-queue
  operations inside "Manage download queue"), extend the matrix by splitting a §6 cell —
  do not overload existing ids.

## 11. Tests

```bash
# system runtime (3.14.6)
python -m unittest discover -s tests/identity -v
# DSH-bundled runtime (3.12.14)
C:\Users\mahmudu.hasan\.dsh\dsh-runtimes\dsh-primary-runtime\dependencies\python\python.exe -m unittest discover -s tests/identity -v
```

Run from the repository root (the `identity` package is resolved from the working directory).
Fixture-only; no network, no hardware.  The session-store tests use temporary SQLite files
under the gitignored `tmp/` tree; the gateway tests use fixture stores (real `SessionStore`
instances on temp files, plus contract-shaped stand-ins) and fixture verifiers.

## 12. Compatibility

Standard library only; the newest Python feature used is compatible with the ≤ 3.11 API-surface
rule (ADR-0001 and STATUS risk 4); verified under Python 3.14.6 and 3.12.14.  The package is
host-agnostic (no OS calls anywhere — the gateway core performs no I/O beyond the injected
`SessionStore` contract).
