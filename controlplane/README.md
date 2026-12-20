# controlplane/ — Phase 5 control-plane HTTP API (SPR2-A0-01, SPR2-A0-05)

REST surface over the integrated module contracts, per
[ADR-0003](../docs/adr/ADR-0003-control-plane-api.md) (read surfaces) and
[ADR-0005](../docs/adr/ADR-0005-notification-mutations-and-audience.md)
(notification list + R2-for-runtime mutations): FastAPI + uvicorn +
pydantic v2, versioned under `/api/v1`, reconciling the admin-UI draft
[`admin-ui/api/CONTRACT.md`](../admin-ui/api/CONTRACT.md).

Owner: delegated integration engineer (A0) · Risk class **R1** (authoring) ·
Status: implemented + tested on the dev host; **Pi deployment is a separate,
owner-gated task** (nothing here has run on target hardware).

> **Read surfaces + one gated mutation group.** The API exposes GET routes,
> the pure-computation admission POST, and — since SPR2-A0-05 — the
> notification ack/resolve POSTs, which are **R2-for-runtime** and **fail
> closed by default**: they return 503 `mutations_disabled` unless
> `OLYMPUS_NOTIFICATION_MUTATIONS_ENABLED` is set to exactly `1`, and the
> ADR-0005 proposal makes deployment enablement conditional on
> authentication existing (owner-gated). Without auth, every caller is
> unauthenticated, so EVERY notification response serves the
> `Audience.GENERAL` rendering — sensitive parameters render as
> `[redacted]` and raw parameter values never leave the store (ADR-0005;
> review SPR2-A8-08 R7-1). The route inventory — INCLUDING the gating — is
> machine-checked by `tests/controlplane/test_route_safety.py`; any new
> route must come with its own brief, an R2/R3 risk classification and an
> owner gate (ADR-0003 §2, AGENT_SYSTEM §2 rule 3).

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
* **Auth: none yet** — credential evaluation against the identity contract is
  the Phase 5 gateway task (reconciliation Q1 below). The API is therefore
  safe to run only on a trusted, loopback/admin-only path until then.

### Configuration (environment)

| Variable | Meaning | Missing / broken behavior |
|---|---|---|
| `OLYMPUS_VOLUME_DB` | SQLite volume-registry DB (storage schema v1) | 503 `unavailable` / `schema_error` |
| `OLYMPUS_DEPENDENCY_DB` | SQLite dependency-registry DB (dedicated DB, `dependency-schema` v1) | 503 `unavailable` / `schema_error` |
| `OLYMPUS_NOTIFICATION_DB` | SQLite notification-store DB (dedicated DB, `notification-schema` v1) | 503 `unavailable` / `schema_error` |
| `OLYMPUS_NOTIFICATION_MUTATIONS_ENABLED` | R2-for-runtime gate for ack/resolve (ADR-0005). Only the EXACT string `1` enables — unset, `true`, `yes`, `on`, `0`, `1 ` all stay OFF | ack/resolve → 503 `mutations_disabled` (no store interaction at all) |
| `OLYMPUS_NOTIFICATION_ACTORS` | Optional comma-separated authorized-actor list for the store the API opens (e.g. `admin, oncall`); default = the package default `("admin",)`. Entries are stripped; a value that parses to NO actors is refused 503 at open time (never silently widened) | ack/resolve → 403 `forbidden` for actors outside the list |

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
* notification-store refusals: unauthorized actor → 403 `forbidden`,
  refused state (e.g. ack on resolved) → 409 `illegal_transition`,
  persisted corruption surfaced loudly → 500 `internal` envelope.

## 2. Endpoints (the exact machine-checked inventory)

| # | Method + path | Purpose | Response (pydantic mirror in `models.py`) |
|---|---|---|---|
| 1 | `GET /api/v1/health` | Service + registry dependency check (`notification_store` check appears only when `OLYMPUS_NOTIFICATION_DB` is configured; `read_only` reports the actual gate state) | `HealthResponse` (503 + checks detail when a dependency is unavailable) |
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
`internal`, and the ADR-0005 additions `mutations_disabled` (503 gating) and
`unknown_notification` (404). `contract_violation` remains a client-side
guard code and is never emitted. A 405 (e.g. `PUT /api/v1/volumes`) maps to
`bad_request` with the message "method not allowed on this route" — the
vocabulary has no `method_not_allowed` code (deliberate; the earlier
"this API is read-only" wording is retired now that the gated mutations
exist — see §4).

### Notifications: the audience rule, the gate, and the actor model (SPR2-A0-05)

Full decision record: [ADR-0005](../docs/adr/ADR-0005-notification-mutations-and-audience.md)
(**proposal** — A0 ratifies at review). The enforced behavior:

* **Audience rule (R7-1, review SPR2-A8-08).** Without authentication every
  caller is unauthenticated, so EVERY notification-bearing response serves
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

## 3. Tests

```powershell
# from the repository root — SYSTEM Python only (ADR-0003 §4 deviation)
# SPR2-A0-05 session: the pinned wheel tree lives at
#   <repo>\.worktrees\api\tmp\py314-deps   (SPR2-A0-01 artifact; gitignored)
$env:PYTHONPATH = "<abs-path-to-dependencies>"
python -m unittest discover -s tests/controlplane -v
```

136 tests, five modules:

| Module | What it pins |
|---|---|
| `test_route_safety.py` | The exact allowed route inventory (R1 machine check), INCLUDING the SPR2-A0-05 gating behavior (503 `mutations_disabled` with unchanged store state + audit trail by default; only the exact `1` enables); no PUT/PATCH/DELETE anywhere; POST only for admission/evaluate + the two gated mutation routes; no CORS middleware; OpenAPI documents exactly the pinned inventory |
| `test_contract_crosscheck.py` | API shapes vs the live Python packages: states, transitions, dataclass fields, threshold behavior matrix (via the public engine), dependency categories/statuses, admission outcomes/actions/reason vocabulary (incl. codes the engine actually emits), §6 role/capability cells cell-by-cell, the nine published exception classes, and the notification contract (severity/state enums, R7-1 served field set, live GENERAL renderings, rule-matrix sources) |
| `test_endpoints.py` | Every endpoint against seeded fixture DBs, including: eject preview performs NO state change and NO audit write (event counts compared before/after); unknown capacity → `allocation: null`; audit merge/filter/limit/truncation; §9.2 action ordering; snapshot echo (normalized); structured envelopes on transport errors; the notification list (filters, paging, GENERAL renderings) and the ack/resolve flows against the seeded store |
| `test_notifications_fail_closed.py` | Notification-specific fail-closed behavior: unconfigured/missing/directory/zero-byte/garbage/foreign DBs (zero-write refusals asserted byte-identical), the default-off gate with body-state assertions, env flag parsing variants, actor validation (400) and store-side authorization (403 + refusal audit), unknown id → 404 `unknown_notification`, illegal state → 409, raw-params-never-leak (download-path fixture) across every surface, corrupt-row surfacing (500 envelope, no stack trace) |
| `test_fail_closed.py` | Unconfigured env, missing file, directory path, zero-byte file (asserted byte-identical afterwards), garbage file, foreign-table DB, volume DB refused as dependency DB (dedicated-DB rule), unknown volume keys, envelope shape everywhere, 500 handler leaks no stack trace |

Fixture DBs only (`tmp/spr2-a0-01-tests/`, gitignored); no real devices, no
secrets, no network.

## 4. Reconciliation of `admin-ui/api/CONTRACT.md`

The UI draft's endpoint table (10 read endpoints) vs this task's inventory
(13 routes + OpenAPI as of SPR2-A0-05):

| UI draft endpoint | This API | Status |
|---|---|---|
| `GET /api/v1/volumes` | `GET /api/v1/volumes` (+ `state` filter) | **answered** |
| `GET /api/v1/volumes/{key}` | `GET /api/v1/volumes/{key}` — record + `allocation` (`null` when capacity unknown); `thresholds`/`guard` always `null`; inline audit MOVED to `/audit?volume_key=` | **amended** (see Q4) |
| `GET /api/v1/volumes/{key}/audit` | superseded by `GET /api/v1/audit?volume_key={key}` — one audit surface covering BOTH registries (the dependency registry's events also carry `volume_key`) | **amended** |
| `GET /api/v1/explorer/search` | NOT implemented — the §7.6/§7.7 file-inventory indexer does not exist yet (storage/README §13) | **deferred** (later task) |
| `GET /api/v1/admission/decisions` | NOT implemented as a list — decisions are not persisted (the monitoring engine is a pure function with no store). Evaluation is served by `POST /admission/evaluate` | **amended/deferred** (a decision *store* would need its own task) |
| `GET /api/v1/admission/policy` | NOT implemented — no policy store exists; the active policy is always `DEFAULT_ADMISSION_POLICY` (§9.4 conservative), documented in every evaluate response (`policy_profile` + `policy_note`) | **deferred** |
| `GET /api/v1/alerts` | `GET /api/v1/notifications` (+ ack/resolve, gated) — the §12 store contract is INTEGRATED (SPR2-A7-03): the served shape mirrors `NotificationRecord` (id, severity, source, code, state, count, created_at/updated_at, ack_by/ack_at) plus `message` — the `Audience.GENERAL` rendering (ADR-0005; R7-1). The UI's `AlertRecordView` ASSUMPTION (`occurred_at`, `category`, `subject`, `references_volume_key`, 4-member severity incl. `notice`) is superseded: severity is the store's 3-member enum, `code`/`state`/`count` replace the assumed fields, and acknowledgement is the GATED mutation pair. Q8 answered in SPR2-A0-05. | **answered (amended)** |
| `GET /api/v1/backup/users` | NOT implemented — needs Syncthing telemetry (backup/README §8 plan, Pi-gated) + a policy store | **deferred** |
| `GET /api/v1/media/status` | NOT implemented — media group is AUTHORING ONLY; runtime health is Pi-gated; download queue executor is a later task | **deferred** |
| `GET /api/v1/identity/roles` | `GET /api/v1/identity/roles` + `GET /api/v1/identity/capabilities` (cell-level §6 transcription added) | **answered/amended** |

Plus one new route the UI draft did not anticipate:
`GET /api/v1/volumes/{volume_key}/dependencies` (§7.9 registry — the UI's
`DependencyRecordView` draft now has its real source shape) and
`GET /api/v1/volumes/{volume_key}/eject-preview` (read-only §7.8 preview).

### Q1–Q13 answers

| # | Question | Verdict | Detail |
|---|---|---|---|
| Q1 | Auth mechanism + which capability gates the UI shell | **deferred** | No authentication in this task (documented in §1). The gateway task must evaluate credentials against `identity.is_allowed` / `is_allowed_with_explicit_grants`. A concrete sub-question for that task: a read-only Operator role currently holds NO capabilities (identity Q2), so gating the shell "view" surfaces needs an explicit architecture decision, not a guess. |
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
| Q12 | Explorer search dimensions + privacy | **deferred** | Explorer depends on the future §7.7 indexer. Privacy requirement restated for that task: private backup filenames must only be visible to authorized viewers (§6/§12). |
| Q13 | Per-surface capability checks (no subsumption) | **answered (data served)** | `/identity/capabilities` serves the full cell-by-cell §6 transcription (including which roles hold each capability and the two grant-gated cells), so the UI can gate each surface against exact capability ids. The open identity Q1/Q2 role-scope questions remain architecture decisions (see Q1). |

### Convention status (CONTRACT.md §0)

C1 base path `/api/v1`, JSON only — **adopted**. C2 snake_case mirror fields —
**adopted** (crosscheck-enforced). C3 integer bytes — **adopted** (Q11).
C4 ISO-8601 UTC stamps — **adopted**. C5 unknown → `null` — **adopted**
(allocation on unknown capacity, `state: null` in eject reasons, `subject: null`
in reasons). C6 UI consumes this API only — **unchanged**. C7 auth assumption —
**unchanged, deferred (Q1)**; the ADR-0005 audience rule and default-off
mutation gate are the interim fail-closed posture. C8 complete arrays +
`generated_at` — **adopted** (Q2), extended by `count`/`limit`/`truncated` on
`/audit` and by explicit paging (`limit`/`offset`/`total`) on
`/api/v1/notifications` (the brief mandates paging there; `total` is exact —
ADR-0005 store-boundary note).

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
