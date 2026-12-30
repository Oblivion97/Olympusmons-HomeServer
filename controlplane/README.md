# controlplane/ — Phase 5 control-plane HTTP API (SPR2-A0-01, SPR2-A0-05, SPR2-A0-06, SPR2-A0-07)

REST surface over the integrated module contracts, per
[ADR-0003](../docs/adr/ADR-0003-control-plane-api.md) (read surfaces),
[ADR-0005](../docs/adr/ADR-0005-notification-mutations-and-audience.md)
(notification list + R2-for-runtime mutations) and
[storage/README.md §11](../storage/README.md) (Storage Explorer over the
integrated file-to-drive inventory, SPR2-A2-03): FastAPI + uvicorn +
pydantic v2, versioned under `/api/v1`, reconciling the admin-UI draft
[`admin-ui/api/CONTRACT.md`](../admin-ui/api/CONTRACT.md).

Owner: delegated integration engineer (A0) · Risk class **R1** (authoring) ·
Status: implemented + tested on the dev host; **Pi deployment is a separate,
owner-gated task** (nothing here has run on target hardware).

> **Read surfaces + two gated mutation groups.** The API exposes GET routes,
> the pure-computation admission POST, and — since SPR2-A0-05 — the
> notification ack/resolve POSTs, which are **R2-for-runtime** and **fail
> closed by default**: they return 503 `mutations_disabled` unless
> `OLYMPUS_NOTIFICATION_MUTATIONS_ENABLED` is set to exactly `1`, and the
> ADR-0005 proposal makes deployment enablement conditional on
> authentication existing (owner-gated). Since SPR2-A0-06 the Storage
> Explorer surface (§7.6/§7.7) adds three always-live READ routes plus ONE
> more R2-for-runtime mutation — `POST /api/v1/explorer/scan-ingest`, the
> interface for the Pi-gated walker's scan batches — which fails closed by
> default (503 `ingest_disabled` unless `OLYMPUS_INVENTORY_INGEST_ENABLED`
> is exactly `1`, checked BEFORE any store access; the ADR-0005 gating
> pattern). **Since SPR2-A0-07 the auth gateway is wired** (§1 "Auth
> posture"): when a session store is configured, every route except the
> exact public allowlist requires a valid `Authorization: Bearer <token>`;
> when none is configured the surface is the legacy unauthenticated API,
> stated loudly in `GET /api/v1/health`. **Since SPR2-A0-10 (ADR-0008) the
> console role gate** admits only subjects holding `platform_administrator`
> to every gated route except logout (§1 "Console role gate"). Neither gate
> makes capability decisions, so EVERY
> notification response still serves the `Audience.GENERAL` rendering — sensitive
> parameters render as `[redacted]` and raw parameter values never leave the
> store (ADR-0005; review SPR2-A8-08 R7-1). The route inventory — INCLUDING
> both gates — is machine-checked by
> `tests/controlplane/test_route_safety.py`; any new route must come with
> its own brief, an R2/R3 risk classification and an owner gate (ADR-0003
> §2, AGENT_SYSTEM §2 rule 3).

---

## 1. Run

```powershell
# from the repository root, system Python (3.14) — see §5 testing deviation
python -m pip install -r controlplane/requirements.txt

$env:OLYMPUS_VOLUME_DB     = "path\to\volume-registry.sqlite3"
$env:OLYMPUS_DEPENDENCY_DB = "path\to\dependency-registry.sqlite3"
python -m uvicorn controlplane.app:create_app --factory --host 127.0.0.1 --port 8080
```

* **Deployment run-form note (ADR-0004):** on the Pi, the service is exposed to the gateway over a
  **Unix domain socket** (`--uds <RUNTIME_DIR>/controlplane.sock`) — the loopback TCP form above is
  **development-only**; the controlplane has no TCP surface in deployment and no port claim in the
  platform port table.

* The service binds loopback by default guidance; network exposure (LAN /
  Tailscale / reverse proxy) is an R2/R3 deployment decision, not made here.
* **CORS: none** — no CORSMiddleware is installed (test-enforced). The admin
  UI will be served same-origin by the same service later (ADR-0003 §3).
* **Auth: session gate wired (SPR2-A0-07), active only when a session store
  is configured; console role gate (SPR2-A0-10, ADR-0008: Platform
  Administrator only) behind it** — see "Auth posture" below.

### Auth posture (SPR2-A0-07; ADR-0006, identity/README §9)

`controlplane/auth.py` mounts the integrated gateway core
(`identity/gateway.py` + `identity/sessions.py`, unmodified) as a pure ASGI
middleware that runs **before routing**:

| Configuration | Behavior |
|---|---|
| No session store (`OLYMPUS_SESSION_DB` unset, nothing injected) | **Legacy unauthenticated surface, unchanged except the additive health posture fields and the two new auth routes** (zero-regression; the pre-gateway 188 tests pin it). `GET /api/v1/health` carries `auth_enabled: false` + a loud `auth_posture_note`. Login/logout answer 503 `unavailable`. Safe ONLY on a trusted loopback/Unix-socket path (ADR-0004). |
| Store configured, opens | **Gate active, deny by default.** Public allowlist — path-based, exact, case-sensitive, no normalization: `/openapi.json`, `/api/v1/health`, `/api/v1/auth/login`. Any other method on those paths is not session-checked and gets the router's 405 (no data). Every other path — including unknown paths, which the gate sees before routing — needs `Authorization: Bearer <token>` (exactly one such header). |
| Store configured but missing / zero-byte / foreign schema | Protected routes → 503 `store_error`; the API never creates or initializes the session DB and **never falls back** to the legacy surface. The open is attempted once per process: **restart the service after provisioning the session DB.** |
| Store configured, no credential verifier | Login → 503 `verifier_not_configured` (fail closed); existing sessions still authenticate. |
| Store configured, no role resolver (`OLYMPUS_ROLE_ASSIGNMENTS` unset/empty, nothing injected) | Every gated route except logout → 503 `role_resolver_not_configured` (fail closed; warning logged at startup). Login and logout still work. |

Deny mapping (envelope `details.reason` carries the core's machine-readable
reason — never the presented bearer or credential):

* gate deny → 401 `unauthorized` + `WWW-Authenticate: Bearer`; reasons
  `missing_authorization`, `malformed_authorization` (also: more than one
  `Authorization` header), `unknown_scheme`, `unknown_session`, `expired`,
  `revoked`;
* store fault at the gate, or any unexpected gate fault → 503 `store_error`;
* console role gate (after an allow; see below) → 403 `forbidden` +
  `details.reason: role_not_permitted`, or 503 `role_resolver_not_configured`
  / `role_resolver_error` (code and `details.reason` equal);
* login: verifier says no / verifier pathology / store refusal → 401
  `unauthorized` (`invalid_credentials` / `verifier_error` /
  `session_create_failed`); rate-limited → 429 `rate_limited` +
  `Retry-After` header + `details.retry_after_seconds`; store fault → 503
  `store_error`; oversized subject/device label → 400 `validation_error`
  before the verifier runs (closes a credential-correctness oracle).

Tokens and session ids (ADR-0006 decision 4 / Q9; review SPR2-A8-17 F-1):
at login **this process** draws a random bearer token (256 bits, CSPRNG)
and returns it once as `access_token`. Only its SHA-256 hash is stored as
the opaque session id (identity/README §8.1 hash-derived surrogate). The
gate hashes each presented bearer before the core validates it, so the
token itself is never stored, logged or audited, and a stored hash
presented as a bearer does not authenticate. `identity/` is unchanged; the
core never generates or transforms ids. Logout revokes the caller's own session immediately
(store-audited); the next request with it denies `revoked`. The session
gate authenticates; the console role gate below admits by ROLE only —
capability authorization (`is_allowed`), audience upgrades (ADR-0005) and
admin revocation of other users' sessions are future, separately-briefed
work. The R2 gates (notification mutations,
scan-ingest) are unchanged and orthogonal to the session gate.

Login-audit records (`login_succeeded` / `login_failed` /
`login_rate_limited`) go to an injectable `login_audit_sink`; the default
logs them. They are secret-free: no credential, and `session_id` is the
hash reference, never the bearer. Rate-limit counters are
in-memory, per-process (ADR-0006 Q11).

#### Console role gate (SPR2-A0-10; ADR-0008 — Platform Administrator only)

After `authenticate` allows, every gated path **except exactly
`/api/v1/auth/logout`** requires the authenticated subject to hold
`platform_administrator` (the canonical `identity.model.Role` member,
imported — never retyped). Nothing else grants: no other role alone or
combined (Read-only Operator, Media/Backup Administrators and the general
users get no console access), no display name (`"Platform Administrator"`),
no casing/whitespace variant. Unknown and non-string entries are ignored —
they never grant. Public allowlist paths never reach the role gate;
unauthenticated requests are denied 401 before it runs; unknown paths are
role-checked too (the gate runs before routing). A non-admin CAN log in
(login is public) and CAN log out; everything else answers 403.

Role source — `create_app(role_resolver=…)`, a callable
`resolve(subject) -> iterable of role ids` (mirrors `credential_verifier`;
an injected resolver wins over the env). Otherwise the stdlib
`FileRoleResolver` over `OLYMPUS_ROLE_ASSIGNMENTS`:

```json
{ "owner-account": ["platform_administrator"] }
```

* JSON object, subject → list of role-id strings; validated strictly: a
  missing / non-regular / unreadable / > 64 KiB / non-UTF-8 / invalid JSON
  file, duplicate keys, `NaN`/`Infinity`, a non-object top level, an empty
  subject key, a non-list value or a non-string entry makes the **whole
  file unusable** → 503 `role_resolver_error` (never a partial read). The
  file is never created by the API.
* File safety (review SPR2-A8-24 F-3/F-6): the file is opened read-only
  and **non-blocking** (`O_NONBLOCK` where available) and the *opened
  descriptor* is `fstat`-checked to be a regular file (a FIFO swapped in at
  the path cannot block the event loop). On POSIX a **world-writable** file
  (`S_IWOTH`) is refused → 503 `role_resolver_error`; on Windows dev hosts
  the mode bits are synthesized from the read-only attribute, so the check
  is POSIX-only (the target is Debian).
* Unknown role ids are dropped (may result in a deny); the warning about
  them is logged **once per file version** (`st_mtime_ns` + `st_size`), not
  per request (F-2). A subject absent from the file holds no roles → 403.
* **Read per request, no cache:** a role removed from the file stops
  granting on the very next request (no stale-grant window, no mtime
  granularity edge, no restart needed). Cost: one ≤ 64 KiB read per gated
  request.

Error mapping (one rule: 403 = the role source answered "no"; 503 = no
trustworthy answer — both deny, nothing falls back to allow):

| Situation | Response |
|---|---|
| Well-formed answer without `platform_administrator` (empty, other roles, unknown strings, junk entries) | 403 `forbidden`, `details.reason: role_not_permitted` |
| No resolver configured | 503 `role_resolver_not_configured` |
| Resolver raised; returned `None`, a bare `str`/`bytes`, a mapping or mapping view (`keys()`/`values()`/`items()`), a non-iterable or > 64 entries; iteration failed; assignments file missing/malformed/world-writable/not a regular file | 503 `role_resolver_error` |

Configuration faults are deliberately 503, not 403: the admin UI treats
403 `role_not_permitted` as "this account may not use the console" and
signs out — the wrong message for an owner whose deployment merely lacks
its role assignment. Every role-gate denial is audited through the
login-audit sink as `console_access_denied` (`subject`, `reason`,
`method`, `path`, hash `session_id` — never the bearer). In the no-store
legacy posture roles are **not enforced** (stated in the health note).

Accepted for now, to be measured on the Pi (review SPR2-A8-24):

* **F-1:** the resolver runs synchronously inside the async gate (as the
  session store's `validate` already does). With `FileRoleResolver` that is
  one small `open`/`fstat`/read/JSON parse per gated request on the event
  loop; a slow injected resolver would stall every request. Accepted for a
  single-owner console; the cost is to be measured in the Pi target gate
  (offloading to a worker thread is the fallback if it matters).
* **F-7:** a `BaseException` that is not an `Exception` (e.g.
  `KeyboardInterrupt`, `CancelledError`) raised by a resolver propagates out
  of the app — no response is served, never an allow. Same as the existing
  gate; accepted.

**What deployment must configure (R2, Pi-gated — not done here):**

1. Create and initialize the session DB (`session-schema` v1, dedicated DB)
   and set `OLYMPUS_SESSION_DB` — this is what turns the gate on.
2. Inject the real credential verifier (`create_app(credential_verifier=…)`,
   `verify(subject, credential) -> bool`): credential storage, password
   policy and admin MFA live there (ADR-0006 §3, Q12). No secrets in repo.
3. Deliberately set the session TTL and rate-limit knobs (table below) —
   the defaults are policy starting points, not guarantees.
4. Inject a durable `login_audit_sink` if log-only audit is insufficient.
5. **Assign `platform_administrator` to the owner account** (ADR-0008):
   write the role-assignments JSON (`{"<owner subject>":
   ["platform_administrator"]}`, readable by the service user, not
   world-writable) and set `OLYMPUS_ROLE_ASSIGNMENTS` to its path — or
   inject `role_resolver`. Without it every console route answers 503
   `role_resolver_not_configured`.
6. Only after 1–2 and 5: consider the ADR-0005 notification-mutation switch
   (still owner-gated).

### Configuration (environment)

| Variable | Meaning | Missing / broken behavior |
|---|---|---|
| `OLYMPUS_VOLUME_DB` | SQLite volume-registry DB (storage schema v1) | 503 `unavailable` / `schema_error` |
| `OLYMPUS_DEPENDENCY_DB` | SQLite dependency-registry DB (dedicated DB, `dependency-schema` v1) | 503 `unavailable` / `schema_error` |
| `OLYMPUS_NOTIFICATION_DB` | SQLite notification-store DB (dedicated DB, `notification-schema` v1) | 503 `unavailable` / `schema_error` |
| `OLYMPUS_NOTIFICATION_MUTATIONS_ENABLED` | R2-for-runtime gate for ack/resolve (ADR-0005). Only the EXACT string `1` enables — unset, `true`, `yes`, `on`, `0`, `1 ` all stay OFF | ack/resolve → 503 `mutations_disabled` (no store interaction at all) |
| `OLYMPUS_NOTIFICATION_ACTORS` | Optional comma-separated authorized-actor list for the store the API opens (e.g. `admin, oncall`); default = the package default `("admin",)`. Entries are stripped; a value that parses to NO actors is refused 503 at open time (never silently widened) | ack/resolve → 403 `forbidden` for actors outside the list |
| `OLYMPUS_INVENTORY_DB` | SQLite file-inventory DB (dedicated DB, `file-inventory-schema` v1, storage/README.md §11) | 503 `unavailable` / `schema_error` |
| `OLYMPUS_INVENTORY_INGEST_ENABLED` | R2-for-runtime gate for `POST /explorer/scan-ingest` (the Pi-gated walker's interface). Only the EXACT string `1` enables — unset, `true`, `yes`, `on`, `0`, `1 ` all stay OFF | scan-ingest → 503 `ingest_disabled` (no inventory interaction at all) |
| `OLYMPUS_SESSION_DB` | SQLite session-store DB (dedicated DB, `session-schema` v1, identity/README §8). **Setting it activates the session gate** | unset → legacy unauthenticated surface (loud health posture); set but missing/zero-byte/foreign → protected routes 503 `store_error` (never a legacy fallback) |
| `OLYMPUS_SESSION_TTL_SECONDS` | Login session TTL (default 43 200 = 12 h; ceiling 1 year) | non-numeric / ≤ 0 / non-finite → default + warning; above ceiling → ceiling + warning |
| `OLYMPUS_LOGIN_MAX_ATTEMPTS`, `OLYMPUS_LOGIN_WINDOW_SECONDS` | Per-subject failure window (default 5 / 300 s) | invalid → documented default + warning (never disables the limiter) |
| `OLYMPUS_LOGIN_GLOBAL_MAX_ATTEMPTS`, `OLYMPUS_LOGIN_GLOBAL_WINDOW_SECONDS` | Platform-wide failure window (default 100 / 300 s) | same |
| `OLYMPUS_LOGIN_LOCKOUT_SECONDS` | Per-subject lockout after saturation (default 900 s) | same |
| `OLYMPUS_ROLE_ASSIGNMENTS` | Path to the console role-assignment JSON (`{subject: [role ids]}`, ADR-0008); read per request. Ignored while the session gate is inactive | unset/empty (and no injected resolver) → gated routes 503 `role_resolver_not_configured`; missing/malformed file → 503 `role_resolver_error` (never created) |

Fail-closed rules (all structured, never a stack trace):

* missing env var → 503 `unavailable` ("not configured");
* missing file or directory path → 503 `unavailable` (message names the path);
* **zero-byte file → 503 `unavailable` ("uninitialized")** — the read-only API
  never creates or initializes a database (the registries'/store's
  constructors would for a zero-byte file; SPR2-A8-03 LOW-1 precision: a
  NON-zero-byte file with no tables still gets the schema created by the
  constructor during a plain GET — package-documented recovery behavior, no
  user data at risk, but the API does not prevent it);
* garbage file / foreign tables / foreign shapes / wrong schema version →
  503 `schema_error` (the packages' documented zero-write open contract);
* unknown volume key → 404 `unknown_volume` (registry exception mapped);
* unknown notification id → 404 `unknown_notification` (store exception
  mapped; the store records the refusal audit itself);
* unknown inventory bookkeeping row → 404 `unknown_file` (inventory
  `UnknownFile` exception mapped — no current route raises it; mapped for
  contract completeness);
* explorer search for a path with no registered mount point → 404
  `unknown_volume` ("the §7.6 expectation cannot be resolved" — the API
  refuses rather than guessing an expectation);
* notification-store refusals: unauthorized actor → 403 `forbidden`,
  refused state (e.g. ack on resolved) → 409 `illegal_transition`,
  persisted corruption surfaced loudly → 500 `internal` envelope.

## 2. Endpoints (the exact machine-checked inventory)

| # | Method + path | Purpose | Response (pydantic mirror in `models.py`) |
|---|---|---|---|
| 1 | `GET /api/v1/health` | Service + registry dependency check (`notification_store` appears when `OLYMPUS_NOTIFICATION_DB` is configured; `file_inventory` when `OLYMPUS_INVENTORY_DB` is configured; `read_only` is true only when BOTH R2-for-runtime gates — notification mutations AND scan-ingest — are off) | `HealthResponse` (503 + checks detail when a dependency is unavailable) |
| 2 | `GET /api/v1/volumes[?state=]` | All registry records (state filter validated against the five registry states) | `VolumeListResponse` |
| 3 | `GET /api/v1/volumes/{volume_key}` | One record + allocation summary (`allocation: null` for unknown capacity) + `thresholds: null`, `guard: null` (no telemetry path in this task) | `VolumeDetailResponse` |
| 4 | `GET /api/v1/volumes/{volume_key}/dependencies` | §7.9 dependency rows for the volume (resolved included) | `DependencyListResponse` |
| 5 | `GET /api/v1/volumes/{volume_key}/eject-preview` | **Preview only**: `EjectCoordinator.scan()` + `decide()` — dependency classification + blocking reasons WITHOUT any state change, audit write, or OS probe (`probes_run` is always `false`) | `EjectPreviewResponse` |
| 6 | `GET /api/v1/audit[?volume_key=&category=&limit=]` | Recent audit events from BOTH registries, merged newest-first, capped (`limit` 1–500, default 50; `truncated` flag) | `AuditResponse` |
| 7 | `POST /api/v1/admission/evaluate` | Pure §9.1 admission evaluation of a posted snapshot (no state, no persistence); always the §9.4 conservative default policy | `AdmissionEvaluateResponse` |
| 8 | `GET /api/v1/identity/roles` | Six §6 roles + display names + per-domain capability sets + grant-gated capabilities + the §6 grant rule | `IdentityRolesResponse` |
| 9 | `GET /api/v1/identity/capabilities` | Capability ids per domain + the full cell-by-cell §6 table transcription (38 cells, table order) | `IdentityCapabilitiesResponse` |
| 10 | `GET /api/v1/notifications[?severity=&source=&state=&limit=&offset=]` | Notification list page, newest-first (severity `info/warning/critical`, `state` `active/acknowledged/resolved`, `source` equality; `limit` 1–500 default 50, `offset` ≥ 0; `total` exact). **Audience rule:** every item carries the `Audience.GENERAL` rendering (`message`), never raw `template`/`params` (ADR-0005, R7-1) | `NotificationListResponse` |
| 11 | `POST /api/v1/notifications/{notification_id}/ack` | **R2-for-runtime, fail-closed by default**: 503 `mutations_disabled` unless `OLYMPUS_NOTIFICATION_MUTATIONS_ENABLED=1` (checked BEFORE any store access). Body `{actor}` required; unknown id → 404 `unknown_notification`; unauthorized actor → 403; ack-on-resolved → 409; repeated acks are store-side no-ops (audited) | `NotificationMutationResponse` |
| 12 | `POST /api/v1/notifications/{notification_id}/resolve` | Same gate and actor model as ack; resolves from `active` or `acknowledged` (ack stamps preserved); repeated resolves are no-ops (audited) | `NotificationMutationResponse` |
| 13 | `GET /api/v1/explorer/search?path=` | **§7.6 file-to-drive answer** (always live, read-only): resolves the expected volume FROM THE VOLUME REGISTRY (walks the path's parent directories to the registered `mount_point`), then calls `FileInventory.locate(path, expectation)` — identity verification is the model's job. Verdicts served verbatim + honestly: `ok` (carries `record` + `volume_key` + registry display fields: `friendly_name`, `mount_point`, `fs_uuid`, state), `not_found`, `identity_mismatch` (DEVELOPMENT_PLAN §8 same-path/different-volume detection — `contenders` names every claimant), `identity_unknown` (expected identity has no fs UUID). A path with NO registered mount point → 404 `unknown_volume` (no expectation → no answer, never a guess) | `ExplorerSearchResponse` |
| 14 | `GET /api/v1/explorer/volume/{volume_key}/files` | §7.7 per-volume file view (always live, read-only): all inventory rows recorded for the key, sorted by path, each mirroring `FileRecord.to_dict()`. An unknown key is NOT an error: `volume: null` (C5) + empty list — identity is never fabricated | `ExplorerFileListResponse` |
| 15 | `GET /api/v1/explorer/reconciliation` | §7.7 reconciliation summary (always live, read-only): counts + drift of the latest applied scan, read from the inventory's own `inventory_scan_applied` audit events (storage/README.md §11 contract option b); `report: null` when no scan was ever applied (honest unknown) | `ExplorerReconciliationResponse` |
| 16 | `POST /api/v1/explorer/scan-ingest` | **R2-for-runtime, fail-closed by default**: the Pi-gated walker's interface — accepts one scan batch document (`volume_key`, `fs_uuid_seen_at_scan` MANDATORY, `scanned_at`, `actor`, `entries[]`) and applies it via the model's upsert contract: new → insert, changed → update, unchanged → refresh `last_verified`, **missing → row left in place (a scan never deletes)**. 503 `ingest_disabled` unless `OLYMPUS_INVENTORY_INGEST_ENABLED=1` (checked BEFORE any inventory access); duplicate/invalid paths or identity-evidence contradictions → 400 `validation_error` (zero-write refusals); returns the reconciliation report the model computed | `ScanIngestResponse` |
| 17 | `POST /api/v1/auth/login` | **Public (rate-limited); not role-gated** (a non-admin may log in, then gets 403 on console routes). Body `{subject, credential, device_label?}` → session via `LoginService` (verifier → rate limit → `SessionStore.create`). See §1 "Auth posture" for the deny mapping | `LoginResponse` (`access_token`, `token_type: "Bearer"`, `created_at`, `expires_at`) |
| 18 | `POST /api/v1/auth/logout` | **Protected, role-gate exempt** (ADR-0008 §2 — any authenticated session may revoke itself). Revokes the caller's own bearer session immediately (no body); actor = authenticated subject | `LogoutResponse` |
| — | `GET /openapi.json` | Machine-readable schema (ADR-0003 deliverable for the UI client) | OpenAPI 3 |

Interactive docs routes (`/docs`, `/redoc`, `/docs/oauth2-redirect`) are
deliberately disabled to keep the route inventory minimal.

### Error envelope (CONTRACT.md §3, adopted)

```json
{ "error": { "code": "unavailable", "message": "…", "details": {} } }
```

Codes: the nine contract-mirrored codes (`capacity_violation`,
`illegal_transition`, `validation_error`, `schema_error`, `unknown_volume`,
`snapshot_error`, `admission_policy_error`, `policy_error`,
`pruning_not_allowed` — the class exists; `policy_error`/
`pruning_not_allowed` cannot occur on this surface) plus transport codes
`not_found`, `bad_request`, `unauthorized`, `forbidden`, `unavailable`,
`internal`, the ADR-0005 additions `mutations_disabled` (503 gating) and
`unknown_notification` (404), and the SPR2-A0-06 additions `ingest_disabled`
(503 gating) and `unknown_file` (404, mapped for contract completeness — no
current route raises it). `contract_violation` remains a client-side
guard code and is never emitted. A 405 (e.g. `PUT /api/v1/volumes`) maps to
`bad_request` with the message "method not allowed on this route" — the
vocabulary has no `method_not_allowed` code (deliberate; the earlier
"this API is read-only" wording is retired now that the gated mutations
exist — see §4).

### Notifications: the audience rule, the gate, and the actor model (SPR2-A0-05)

Full decision record: [ADR-0005](../docs/adr/ADR-0005-notification-mutations-and-audience.md)
(**proposal** — A0 ratifies at review). The enforced behavior:

* **Audience rule (R7-1, review SPR2-A8-08).** No capability-based audience
  exists yet (the SPR2-A0-07 gate authenticates only), so EVERY notification-bearing response serves
  the package's own `Audience.GENERAL` rendering
  (`record.render(Audience.GENERAL)`): sensitive parameters render as
  `[redacted]`. The API response models deliberately omit the record's raw
  `template`/`params` — raw sensitive values (private filenames, mount
  paths, backup folder/job identifiers) never leave the store through this
  API. Test-proven with a download-path fixture across list, mutation and
  error responses (`test_notifications_fail_closed.py`).
* **R2-for-runtime gate.** `ack`/`resolve` fail closed by default:
  503 `mutations_disabled` unless `OLYMPUS_NOTIFICATION_MUTATIONS_ENABLED`
  is exactly `1`; the check runs BEFORE any store access. Enabling the flag
  is a runtime configuration step, NOT an approval: per the ADR-0005
  proposal, deployment enablement additionally requires authentication to
  exist (the Phase 5 gateway task) and remains owner-gated. Until then the
  sanctioned enablement contexts are development and testing.
* **Actor model.** The body must carry a non-empty `actor` (API-validated;
  the stripped value is what the store sees). The actor is never trusted
  blindly: the store's `authorized_actors` membership decides (default
  `("admin",)`; `OLYMPUS_NOTIFICATION_ACTORS` may widen/narrow it). Refused
  actors → 403 `forbidden`, with the store recording the refusal audit
  itself (`notification_ack_refused` / `notification_resolve_refused`).
* **Store-boundary honesty.** The store has no count/offset: the list
  endpoint fetches the filtered set once and slices the page (`total` is
  exact; admin-scale by design). The `source` filter is an equality filter
  on any non-empty string; `models.NOTIFICATION_RULE_SOURCES` documents the
  known rule-matrix sources without gating the filter. Notification audit
  events are NOT exposed by this API (no `/api/v1/notifications/*/events`
  route — the store keeps the trail; surfacing it is a later, briefed task).

### Storage Explorer: the §7.6 identity rule and the R2 ingest gate (SPR2-A0-06)

Consumes the integrated `storage.inventory` model (SPR2-A2-03;
storage/README.md §11) — a PURE data model: scan listings are consumed as
DATA and **no filesystem walking ships in this package or in this API**.
Enforced behavior:

* **The §7.6 rule: never infer physical location from a pathname alone.**
  `GET /explorer/search` resolves the expected volume identity from the
  volume registry (the path's parent directories are walked until the
  registered `mount_point` matches; `find_by_mount` semantics), builds the
  registry-backed `VolumeExpectation` (volume key + expected fs UUID) and
  hands it to `FileInventory.locate()` — identity verification is the
  MODEL's job, the API never verifies on its own. Verdicts are served
  verbatim and rendered honestly as first-class results:
  - `ok` — single claimant, identity verified; the answer carries the
    `FileRecord` and the registry display fields (`friendly_name`,
    `mount_point`, `fs_uuid`, state — names live ONLY in the registry).
  - `not_found` — no inventory row for the path (honest, not an error).
  - `identity_mismatch` — the path is claimed by a different volume than
    expected, the observed fs UUID differs from the expected one, or the
    path is CONTESTED (2+ distinct claimants — the DEVELOPMENT_PLAN §8
    same-path/different-volume case). `contenders` names every claimant;
    the lookup NEVER guesses. The API serves the EXPECTED volume's display
    info next to the refusal, never the claiming (wrong) drive as the
    answer (`volume_key` is `null` for mismatches — the model's contract).
  - `identity_unknown` — the expected identity carries no fs UUID, so the
    scan evidence cannot be verified: refused (fail closed).
  A query path under NO registered mount point → 404 `unknown_volume`
  (there is no registry expectation; the API refuses rather than inventing
  one — "the inventory never decides alone what should be mounted").
* **Reads are always live and read-only.** `search`, list-by-volume and
  reconciliation are NOT gated; they perform no state change and are not
  audited (storage/README.md §11: reads stay out of the audit trail).
  The reconciliation summary reads the inventory's own persisted
  `inventory_scan_applied` audit events (§11 contract option b) — the
  verdict list is not persisted; `drift` (changed + missing) is, capped at
  the package's `DRIFT_AUDIT_CAP` with an explicit `drift_truncated` flag
  and the true `drift_total` (event-size hygiene, never a silent omission).
* **R2-for-runtime ingest gate.** `POST /explorer/scan-ingest` — the
  interface for the future Pi-gated walker's scan batches — fails closed by
  default: 503 `ingest_disabled` unless `OLYMPUS_INVENTORY_INGEST_ENABLED`
  is exactly `1`; the check runs BEFORE any inventory access (a disabled
  deployment never even opens the store for an ingest; the gate also
  precedes body validation, mirroring the ADR-0005 actor-model layering).
  The batch is consumed as DATA against the model's upsert contract:
  duplicate paths, invalid path shapes (`..`, backslash, relative), missing
  identity evidence (`fs_uuid_seen_at_scan` is mandatory — a scan that
  could not observe the UUID carries no evidence and is refused) and
  identity contradictions vs stored rows → 400 `validation_error`
  (zero-write). Applying a batch classifies inside one transaction
  (`new` → insert, `changed` → update, `unchanged` → refresh
  `last_verified`, `missing` → row LEFT IN PLACE — a scan never deletes)
  and returns the reconciliation report. Enablement is a runtime
  configuration step, NOT an approval: the walker itself remains a
  Pi-gated host service (R1/R2 boundary per the brief).
* **Volume cross-reference.** `volume_key` cross-references the volume
  registry with no SQL foreign key (dedicated DBs). The API resolves
  display fields (friendly name, mount point, fs UUID) from the registry at
  read time — an unknown key serves `volume: null` (C5) instead of a
  fabricated identity, and the inventory stores no identity state of its
  own (storage/README.md §11).

## 3. Tests

```powershell
# from the repository root — SYSTEM Python only (ADR-0003 §4 deviation)
# SPR2-A0-05 session: the pinned wheel tree lives at
#   <repo>\.worktrees\api\tmp\py314-deps   (SPR2-A0-01 artifact; gitignored)
$env:PYTHONPATH = "<abs-path-to-dependencies>"
python -m unittest discover -s tests/controlplane -v
```

285 tests, nine modules (with a session store configured, routes 2–16 and unknown paths additionally require `platform_administrator` — ADR-0008):

| Module | What it pins |
|---|---|
| `test_route_safety.py` | The exact allowed route inventory (R1 machine check), INCLUDING the SPR2-A0-05 notification gating AND the SPR2-A0-06 ingest gating (503 `mutations_disabled` / 503 `ingest_disabled` with unchanged store/inventory state + audit trail by default; only the exact `1` enables each); no PUT/PATCH/DELETE anywhere; POST only for admission/evaluate + the two gated notification mutations + the gated scan-ingest; no CORS middleware; OpenAPI documents exactly the pinned inventory |
| `test_contract_crosscheck.py` | API shapes vs the live Python packages: states, transitions, dataclass fields, threshold behavior matrix (via the public engine), dependency categories/statuses, admission outcomes/actions/reason vocabulary (incl. codes the engine actually emits), §6 role/capability cells cell-by-cell, the nine published exception classes, the notification contract (severity/state enums, R7-1 served field set, live GENERAL renderings, rule-matrix sources), and the SPR2-A0-06 inventory contract (FILE_CATEGORIES, LocateKind verdicts, ScanVerdictKind matrix, `FileRecord`/`VolumeClaim`/`ScanEntry` field sets vs `to_dict()`, the served locate shape vs the model's own serialization, error codes) |
| `test_endpoints.py` | Every endpoint against seeded fixture DBs, including: eject preview performs NO state change and NO audit write (event counts compared before/after); unknown capacity → `allocation: null`; audit merge/filter/limit/truncation; §9.2 action ordering; snapshot echo (normalized); structured envelopes on transport errors; the notification list (filters, paging, GENERAL renderings) and the ack/resolve flows against the seeded store |
| `test_explorer_endpoints.py` | SPR2-A0-06: the file-to-drive search (registry-backed expectation proven by comparing against the model's own `locate()`; `ok` carries registry display fields; the mount-point prefix walk; honest `not_found`), `identity_mismatch` (different-volume claim; `volume_key` stays `null`; the EXPECTED drive's info attached, never the wrong one), `identity_unknown` (partition-UUID-only registry row), list-by-volume (sorted-by-path contract, unknown key → `volume: null`), the reconciliation summary (counts + drift from the persisted audit event; `report: null` when never applied) and the ingest flows with the gate enabled (apply + return report, empty batch marks all `missing`, duplicate/invalid-path/identity-contradiction 400s, zero-write refusals asserted) |
| `test_explorer_fail_closed.py` | Explorer-specific fail-closed behavior: unconfigured/missing/directory/zero-byte/garbage/foreign inventory DBs (zero-write refusals asserted byte-identical, SHA-256), volume-registry DB refused as inventory (dedicated-DB rule), the ingest gate (default-off with inventory-untouched assertions, env flag variants, gate-before-body/store ordering), health check includes `file_inventory` when configured, and the honest verdict shapes (`identity_mismatch` never names a drive; the model-side `fs_uuid_mismatch_vs_expected` refusal) |
| `test_notifications_fail_closed.py` | Notification-specific fail-closed behavior: unconfigured/missing/directory/zero-byte/garbage/foreign DBs (zero-write refusals asserted byte-identical), the default-off gate with body-state assertions, env flag parsing variants, actor validation (400) and store-side authorization (403 + refusal audit), unknown id → 404 `unknown_notification`, illegal state → 409, raw-params-never-leak (download-path fixture) across every surface, corrupt-row surfacing (500 envelope, no stack trace) |
| `test_auth_wiring.py` | SPR2-A0-07 session gate: no-store legacy surface unchanged + loud health posture; exact allowlist (case-sensitive, unnormalized); every protected route 401 without/with bad bearer (full deny-reason matrix, expired/revoked, no echo); unmatched paths and wrong methods denied before routing; 200 with a valid session; R2 gates orthogonal; login → bearer works; logout revokes and the next request denies; login deny mapping (401/429 + Retry-After/503); verifier-not-configured 503 while existing sessions authenticate; unopenable/foreign store → 503 without initializing it; audit-sink persistence and sink failure never opening a route; env activation + TTL parsing; injected and empty allowlist policies; bearer/id separation (token never in the session DB, audit records or logs; a stored hash is not a bearer); duplicate `Authorization` headers denied in any order; mirrored constants pinned against the live identity modules |
| `test_role_gate.py` | SPR2-A0-10 console role gate (ADR-0008): role sets × representative gated routes (only sets containing `platform_administrator` — id string or enum member — pass; none, each other role, multi-role without it, display name, casing/whitespace variants, unknown strings, non-string junk, a hostile `str` subclass → 403 `role_not_permitted`); mutation routes 403 before their R2 gates; resolver not configured → 503 `role_resolver_not_configured`; raising / `None` / bare string / bytes / mapping / mapping views / non-iterable / oversized / infinite / mid-iteration-failing → 503 `role_resolver_error`; logout works for a non-admin, without a resolver and with a broken one (resolver not consulted), exemption exact; every denial audited without the bearer, sink failure keeps the deny; public routes and unauthenticated 401s never consult the resolver; legacy surface ignores roles and says so; `FileRoleResolver` via `OLYMPUS_ROLE_ASSIGNMENTS` (valid, absent subject, unknown roles, missing file never created, malformed shapes, directory, oversize, non-UTF-8, duplicate keys, `NaN`/`Infinity` refused by the parser itself, world-writable refused (POSIX; skips on Windows), FIFO refused without blocking (skips without `os.mkfifo`), unknown-role warning once per file version, read per request, injected wins over env, empty env = not configured); vocabulary crosscheck |
| `test_fail_closed.py` | Unconfigured env, missing file, directory path, zero-byte file (asserted byte-identical afterwards), garbage file, foreign-table DB, volume DB refused as dependency DB (dedicated-DB rule), unknown volume keys, envelope shape everywhere, 500 handler leaks no stack trace |

Fixture DBs only (`tmp/spr2-a0-01-tests/`, gitignored); no real devices, no
secrets, no network.

## 4. Reconciliation of `admin-ui/api/CONTRACT.md`

The UI draft's endpoint table (10 read endpoints) vs this task's inventory
(17 routes + OpenAPI as of SPR2-A0-06):

| UI draft endpoint | This API | Status |
|---|---|---|
| `GET /api/v1/volumes` | `GET /api/v1/volumes` (+ `state` filter) | **answered** |
| `GET /api/v1/volumes/{key}` | `GET /api/v1/volumes/{key}` — record + `allocation` (`null` when capacity unknown); `thresholds`/`guard` always `null`; inline audit MOVED to `/audit?volume_key=` | **amended** (see Q4) |
| `GET /api/v1/volumes/{key}/audit` | superseded by `GET /api/v1/audit?volume_key={key}` — one audit surface covering BOTH registries (the dependency registry's events also carry `volume_key`) | **amended** |
| `GET /api/v1/explorer/search` | `GET /api/v1/explorer/search?path=` — the §7.6 file-to-drive answer over the INTEGRATED `storage.inventory` (SPR2-A0-06): registry-backed `VolumeExpectation`, verdicts `ok` / `not_found` / `identity_mismatch` / `identity_unknown` served honestly (mismatch/unknown never name a drive; `contenders` names claimants). Plus the §7.7 companion routes: `GET /explorer/volume/{volume_key}/files` (per-volume list, registry display fields), `GET /explorer/reconciliation` (latest scan summary from the inventory's audit events), and `POST /explorer/scan-ingest` (R2-for-runtime, default-off — the Pi-gated walker's interface; the walker itself is a separate host service, not part of this API) | **answered (SPR2-A0-06)** |
| `GET /api/v1/admission/decisions` | NOT implemented as a list — decisions are not persisted (the monitoring engine is a pure function with no store). Evaluation is served by `POST /admission/evaluate` | **amended/deferred** (a decision *store* would need its own task) |
| `GET /api/v1/admission/policy` | NOT implemented — no policy store exists; the active policy is always `DEFAULT_ADMISSION_POLICY` (§9.4 conservative), documented in every evaluate response (`policy_profile` + `policy_note`) | **deferred** |
| `GET /api/v1/alerts` | `GET /api/v1/notifications` (+ ack/resolve, gated) — the §12 store contract is INTEGRATED (SPR2-A7-03): the served shape mirrors `NotificationRecord` (id, severity, source, code, state, count, created_at/updated_at, ack_by/ack_at) plus `message` — the `Audience.GENERAL` rendering (ADR-0005; R7-1). The UI's `AlertRecordView` ASSUMPTION (`occurred_at`, `category`, `subject`, `references_volume_key`, 4-member severity incl. `notice`) is superseded: severity is the store's 3-member enum, `code`/`state`/`count` replace the assumed fields, and acknowledgement is the GATED mutation pair. Q8 answered in SPR2-A0-05. | **answered (amended)** |
| `GET /api/v1/backup/users` | NOT implemented — needs Syncthing telemetry (backup/README §8 plan, Pi-gated) + a policy store | **deferred** |
| `GET /api/v1/media/status` | NOT implemented — media group is AUTHORING ONLY; runtime health is Pi-gated; download queue executor is a later task | **deferred** |
| `GET /api/v1/identity/roles` | `GET /api/v1/identity/roles` + `GET /api/v1/identity/capabilities` (cell-level §6 transcription added) | **answered/amended** |

Plus routes the UI draft did not anticipate:
`GET /api/v1/volumes/{volume_key}/dependencies` (§7.9 registry — the UI's
`DependencyRecordView` draft now has its real source shape),
`GET /api/v1/volumes/{volume_key}/eject-preview` (read-only §7.8 preview),
and the §7.7 explorer companions `GET /explorer/volume/{volume_key}/files`,
`GET /explorer/reconciliation`, `POST /explorer/scan-ingest` (R2-gated).

### Q1–Q13 answers

| # | Question | Verdict | Detail |
|---|---|---|---|
| Q1 | Auth mechanism + which capability gates the UI shell | **mechanism answered (SPR2-A0-07); capability half still open** | Mechanism: session-gated `Bearer <token>` (stored as its SHA-256 opaque id) per ADR-0006, wired in §1 "Auth posture". The gate authenticates only — which capability gates the UI shell is still an open architecture decision (below). Original SPR2-A0-01 note: no authentication in that task. The gateway task must evaluate credentials against `identity.is_allowed` / `is_allowed_with_explicit_grants`. A concrete sub-question for that task: a read-only Operator role currently holds NO capabilities (identity Q2), so gating the shell "view" surfaces needs an explicit architecture decision, not a guess. |
| Q2 | Pagination/filtering for list endpoints | **answered (minimal)** | Convention C8 adopted: complete arrays + `generated_at`, no pagination. Filters only where the published contract already has them (`state`, audit `volume_key`/`category`/`limit` with a `truncated` flag). True pagination is deferred until a data volume justifies it. |
| Q3 | SSE vs polling for alerts/admission | **deferred** | No alert/admission store exists; nothing to stream. Revisit with the alert-center task. (Polling works today against `/admission/evaluate` for on-demand checks.) |
| Q4 | Volume detail: usage snapshot per volume / ThresholdDecisionView | **answered: not in this task** | `thresholds`/`guard` are always `null`: the read-only API has NO telemetry path and issues NO OS commands (a `UsageSnapshot` and a mount probe would require collectors/probes that don't exist yet — monitoring/README: telemetry adapters are Pi-gated later work). The threshold + guard *vocabularies* are mirrored and crosschecked in `models.py`/tests so the later telemetry task can add the field without a shape redesign. |
| Q5 | Carry `ResourceSnapshot` beside each `Decision` | **answered: yes** | `AdmissionEvaluateResponse` carries `snapshot` (the normalized snapshot evaluated) next to `decision`, plus `policy_profile`/`policy_note` for provenance. |
| Q6 | Dependency registry schema reconciliation | **answered** | §7.9 shipped in SPR2-A2-01: six categories, `ok`/`stale`/`unknown`, natural key `(volume_key, category, owner, path)`, dedicated DB. The API serves the exact `DependencyRecord.to_dict()` shape (crosscheck test). The UI's `DependencyRecordView` DRAFT should be replaced by these fields (`last_seen`, `resolution_action`, `resolved_at`, ids). |
| Q7 | `audit_events.details`: parse or raw string? | **answered: parse** | Served as a JSON object — the registries themselves parse the TEXT column via `json.loads` (`registry.events()` / `dependencies.events()`); the API mirrors that. |
| Q8 | Notification-center envelope | **answered (SPR2-A0-05)** | `GET /api/v1/notifications` serves the integrated store's `NotificationRecord` subset + the GENERAL-audience rendered `message` (ADR-0005 audience rule; R7-1 raw-params rule). Ack/resolve exist as the R2-for-runtime mutation pair, fail-closed by default (ADR-0005). The UI draft's `AlertRecordView` assumption (4-member severity with `notice`, `occurred_at`/`subject`/`category`/`references_volume_key`) is superseded — see the endpoint table above. Notification audit events are not exposed by this API (later task if needed). |
| Q9 | Media status envelope (compose vs runtime, `not_deployed` vs `unknown`) | **deferred** | Media group untouched by this task (authoring only; runtime is Pi-gated). |
| Q10 | Download-queue contract | **deferred** | No qBittorrent executor exists (media/README §6 D). |
| Q11 | Byte-count JSON encoding | **answered: JSON numbers** | C3 adopted: all byte counts are non-negative integers; the registries store SQLite INTEGERs (max 2^63) and every current fixture value is far below 2^53. Volumes beyond 9 PiB are outside the platform's target hardware; a string re-encoding would be a breaking contract change and is not introduced speculatively. |
| Q12 | Explorer search dimensions + privacy | **answered (SPR2-A0-06, partially)** | The §7.6/§7.7 file-to-drive lookup is INTEGRATED: `search` (registry-backed expectation, honest verdicts), list-by-volume, reconciliation summary, R2-gated ingest. Served per-file: path, size, mtime, content hash (when present), §7.7 category (`media`/`backup`/`system`), owner, `last_verified`, volume identity + registry display fields. The §6 privacy requirement (private backup filenames only for authorized viewers; §6 CROSS_USER_GRANT_RULE: no blanket-admin consent to browse personal files) is NOT yet enforceable here: since SPR2-A0-07 the API can authenticate a caller, but it makes no capability decisions yet (Q1 capability half), so it cannot distinguish viewers by role. Interim fail-closed posture (same philosophy as ADR-0005): the endpoints expose only registry/inventory metadata (no filesystem reads, no content); deployment is loopback/Unix-socket only (ADR-0004); the search surface is a READ surface — no mutation is possible through it. Full viewer-authorization filtering (e.g. redacting `backup`-category paths for unauthorized roles per the §6 capability `view_physical_drive_inventory`) requires the Phase 5 gateway task and is recorded as an OPEN dependency of the ExplorerView wiring, NOT silently dropped. Search dimensions limited to path-locate + volume listing + category (the §7.7 full-text/owner/path-prefix filters are model-side `list_by_volume` + client-side filtering; deeper SQL-side search is a later task). |
| Q13 | Per-surface capability checks (no subsumption) | **answered (data served)** | `/identity/capabilities` serves the full cell-by-cell §6 transcription (including which roles hold each capability and the two grant-gated cells), so the UI can gate each surface against exact capability ids. The open identity Q1/Q2 role-scope questions remain architecture decisions (see Q1). |

### Convention status (CONTRACT.md §0)

C1 base path `/api/v1`, JSON only — **adopted**. C2 snake_case mirror fields —
**adopted** (crosscheck-enforced). C3 integer bytes — **adopted** (Q11).
C4 ISO-8601 UTC stamps — **adopted**. C5 unknown → `null` — **adopted**
(allocation on unknown capacity, `state: null` in eject reasons, `subject: null`
in reasons, `volume: null` for keys the registry does not know, `report: null`
when no scan was ever applied). C6 UI consumes this API only —
**unchanged**. C7 auth assumption —
**unchanged, deferred (Q1)**; the ADR-0005 audience rule and default-off
mutation gates (notifications AND scan-ingest) are the interim fail-closed
posture. C8 complete arrays +
`generated_at` — **adopted** (Q2), extended by `count`/`limit`/`truncated` on
`/audit`, by explicit paging (`limit`/`offset`/`total`) on
`/api/v1/notifications` (the brief mandates paging there; `total` is exact —
ADR-0005 store-boundary note), and by `generated_at` on the explorer
surfaces (complete arrays; the inventory is admin-scale by design —
per-volume listing with no pagination; a `missing`-heavy reconciliation
drift list is bounded by the model's `DRIFT_AUDIT_CAP` on the PERSISTED
summary and returned in full only by the ingest response for the batch it
just applied).

### Audit category vocabulary amendment

The UI's `AuditCategory` is a closed set `discovery | lifecycle | allocation |
custom`. The published registries also write category **`eject`** (eject
coordinator, storage/README §9) and **`dependency`** (dependency registry,
SPR2-A2-01), and the `category` column is free-form TEXT in both DDLs. The API
therefore serves `category` as a string (not a closed literal) and the UI guard
should treat unknown categories as displayable data, not contract violations.

## 5. Testing deviation (ADR-0003 §4) — install + runtime

* API tests run under the **SYSTEM Python 3.14.6 ONLY**. Nothing was installed
  into the DSH bundled runtime; the core packages keep their dual-runtime
  guarantee. Recorded in every evidence record (see
  `docs/evidence/20261220-SPR2-A0-01-evidence-notes.md`).
* Dependency install deviation, specific to the SPR2-A0-01 session sandbox:
  `python -m pip install` could not execute — pip's work directories are
  `tempfile.mkdtemp` folders, and the session's file sandbox denies writes
  inside mkdtemp-created directories (system- and user-site-packages are
  equally out of scope; approval escalation is disabled in this session). The
  exact versions were therefore resolved via the PyPI JSON API and unpacked as
  wheels into a workspace-local directory (`tmp/py314-deps`, gitignored) used
  via `PYTHONPATH` — same interpreter, same versions as the pins in
  `requirements.txt`. On an unrestricted host the canonical command is simply
  `python -m pip install -r controlplane/requirements.txt`.
* Known environment note: starlette 1.11.2 emits a
  `StarletteDeprecationWarning` on import of `fastapi.testclient` ("using
  httpx with starlette.testclient is deprecated; install httpx2 instead").
  httpx remains the pinned test dependency per ADR-0003; revisit only if a
  future starlette drops the httpx TestClient path.
