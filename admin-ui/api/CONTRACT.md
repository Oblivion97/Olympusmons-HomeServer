# Olympus Mons — Admin API contract (`admin-ui/api/CONTRACT.md`)

> **RECONCILED (SPR2-A6-02; explorer surfaces RECONCILED by SPR2-A6-05-r1/r2
> per the A8-11 §5.2 finding)** with the integrated read-only control-plane
> API (SPR2-A0-01 + the SPR2-A0-06 explorer contract). The binding amendment
> source is [`controlplane/README.md`](../../controlplane/README.md) — §2 route
> inventory (machine-checked by `tests/controlplane/test_route_safety.py`)
> and §4 (the Q1–Q13 reconciliation of THIS document, which superseded the
> SPR1-A6-01 draft). Where a UI draft assumption conflicted with the
> reconciliation, **the reconciliation won**; every such conflict is noted
> inline below. The TS source of truth for every shape is
> `admin-ui/api/types.ts`; runtime guards live in `admin-ui/api/guards.ts`
> (applied to BOTH transports by `api/adapters/validate.ts`).

Status: reconciled (SPR2-A6-02; explorer §2.8 RECONCILED to the merged
SPR2-A0-06 API, verified by live probe) · Owner: A6 · Consumers: the admin UI
(`VITE_API_MODE=http`), the later gateway/auth task, A8 review.

---

## 0. Conventions (statuses per controlplane/README.md §4)

| # | Convention | Status |
|---|---|---|
| C1 | Base path `/api/v1`, JSON bodies only. | **adopted** |
| C2 | Field names are snake_case, exactly as the published Python dataclass fields. | **adopted** (crosscheck-enforced server-side) |
| C3 | Byte counts are non-negative JSON **numbers** (safe far below 2^53; no volume > 9 PiB is representable on the target hardware; a string re-encoding would be a breaking change and was not introduced speculatively). | **adopted** (Q11) |
| C4 | Timestamps are ISO-8601 UTC strings, exactly as the registries store them. | **adopted** |
| C5 | Python `Optional[T] = None` maps to JSON `null` (TS `T | null`). An unknown value is `null`, never `0` or a fabricated default. The UI renders these nulls as **"unknown"**. | **adopted** (allocation on unknown capacity, `state: null`/`subject: null` in eject reasons, `thresholds`/`guard` today) |
| C6 | The admin UI consumes the control-plane HTTP API only — no direct filesystem or device access (role definition; ADR-0001 §4). | unchanged |
| C7 | Auth: the SPR2-A0-07 session gate (ADR-0006) — when a session store is configured, every route except `/openapi.json`, `/api/v1/health`, `/api/v1/auth/login` requires `Authorization: Bearer <token>`. The UI reads the posture from `GET /api/v1/health` (`auth_enabled`), signs in via `POST /api/v1/auth/login`, keeps the bearer **in memory only** (`api/auth.ts` `AuthSessionStore`) and attaches it per request. Console access is `platform_administrator` only (ADR-0008); the server role gate is **pending SPR2-A0-10** (403 `forbidden` / `role_not_permitted`, handled client-side, mocked in tests). See §2.10. | **adopted** (SPR2-A6-08; Q1 resolved by SPR2-A0-07) |
| C8 | Complete arrays + `generated_at`, no pagination. Filters only where the published contract already has them (`state` on `/volumes`; audit `volume_key`/`category`/`limit` with a `truncated` flag; `count` on list responses). | **adopted** (Q2), extended by `count`/`limit`/`truncated` on `/audit` |

## 1. Endpoints (reconciled inventory)

The integrated API serves exactly these routes (controlplane/README.md §2;
interactive docs routes deliberately disabled; `GET /openapi.json` is the
machine-readable schema):

| # | Method + path | Served | UI consumes | Response type (`api/types.ts`) |
|---|---|---|---|---|
| 1 | `GET /api/v1/health` | yes (public — on the gate allowlist) | yes — **auth posture only** (`auth_enabled`, `auth_posture_note`; SPR2-A6-08, `api/auth.ts`) | `HealthPostureView` (subset of `HealthResponse`) |
| 2 | `GET /api/v1/volumes[?state=]` | yes | yes | `VolumeListResponse` (`volumes`, `generated_at`, `count`) |
| 3 | `GET /api/v1/volumes/{volume_key}` | yes | yes | `VolumeDetailResponse` — `allocation` null on unknown capacity; `thresholds`/`guard` **always null** (Q4) |
| 4 | `GET /api/v1/volumes/{volume_key}/dependencies` | yes (**new route the draft did not anticipate**) | yes (Volumes view — LOW-1 wiring) | `DependencyListResponse` |
| 5 | `GET /api/v1/volumes/{volume_key}/eject-preview` | yes (read-only §7.8 preview; `probes_run` always false) | not yet (rendering is part of the later eject-workflow task) | `EjectPreviewResponse` (server-side model) |
| 6 | `GET /api/v1/audit[?volume_key=&category=&limit=]` | yes | yes — **AuditView (§13.10, SPR2-A6-07)** + VolumesView per-volume trails | `AuditResponse` — BOTH registries merged newest-first, `count`/`limit`/`truncated`; unknown `volume_key` → 404 `unknown_volume`; `limit` outside 1–500 → 400 `bad_request` (validated BEFORE the handler — live-probed) |
| 7 | `POST /api/v1/admission/evaluate` | yes (pure computation, no state) | **never** — the read-only client issues GET only | `AdmissionEvaluateResponse` (server-side model; mirrored as `AdmissionEvaluateResponseView`) |
| 8 | `GET /api/v1/identity/roles` | yes | yes | `IdentityRolesResponse` |
| 9 | `GET /api/v1/identity/capabilities` | yes (cell-by-cell §6 transcription added) | yes (Roles view) | `IdentityCapabilitiesResponse` |
| 13 | `GET /api/v1/explorer/search?path=` | yes (**INTEGRATED, SPR2-A0-06; UI reconciled SPR2-A6-05-r1/r2**) | yes (ExplorerView — §7.6 file→drive locate, the four §11 verdicts served verbatim; a path with no registered mount answers `404 unknown_volume`) | `ExplorerSearchResponseView` (nested `result`; see §2.8) |
| 14 | `GET /api/v1/explorer/volume/{volume_key}/files` | yes (read-only) | yes (per-volume §7.7 browse; unknown key → `volume: null` honestly, not an error) | `ExplorerFileListResponseView` |
| 15 | `GET /api/v1/explorer/reconciliation` | yes (read-only) | yes (§7.7 LATEST single report from the `inventory_scan_applied` audit event; `report: null` = honest unknown) | `ExplorerReconciliationResponseView` |
| 16 | `POST /api/v1/explorer/scan-ingest` | yes (R2-for-runtime, fail-closed default) | **never** — the read-only client issues GET only | `ScanIngestResponse` (server-side model; not a UI concern) |
| 17 | `POST /api/v1/auth/login` | yes (SPR2-A0-07; public — on the gate allowlist) | yes — `api/auth.ts` `login()` ONLY (never on `OlympusAdminClient`) | `LoginResponseView` (see §2.10) |
| 18 | `POST /api/v1/auth/logout` | yes (SPR2-A0-07; gated — needs the bearer) | yes — `api/auth.ts` `logout()` ONLY | `LogoutResponseView` (see §2.10) |
| — | `GET /openapi.json` | yes | not consumed by the UI | OpenAPI 3 |

Numbering follows the authoritative route inventory in
[`controlplane/README.md`](../../controlplane/README.md) §2 (routes 10–12 are
the notifications surface + its R2-gated mutation pair — see the ANSWERED
note below). **L-1 fix (SPR2-A8-13 §7):** the explorer routes 13–16 moved
HERE from the deferred table — they are integrated; the gateway task must
protect them as served routes.

**DEFERRED server-side** (controlplane/README.md §4 — the UI mock still
serves fixture envelopes for development; the live API answers the error
envelope, typically `404 not_found`, and the views render a visible degraded
banner):

| Draft endpoint | Status | Why |
|---|---|---|
| `GET /api/v1/admission/decisions` | **amended/deferred** | decisions are not persisted (the monitoring engine is a pure function with no store); evaluation is served by `POST /admission/evaluate`; a decision *store* would need its own task |
| `GET /api/v1/admission/policy` | **deferred** | no policy store; the active policy is always `DEFAULT_ADMISSION_POLICY` (§9.4 conservative), documented in every evaluate response (`policy_profile` + `policy_note`) |
| `GET /api/v1/backup/users` | **deferred** | needs Syncthing telemetry (backup/README §8 plan, Pi-gated) + a policy store |
| `GET /api/v1/media/status` | **deferred** | media group is AUTHORING ONLY; runtime health is Pi-gated; download-queue executor is a later task |
| `GET /api/v1/volumes/{key}/audit` | **superseded** | replaced by `GET /api/v1/audit?volume_key={key}` — one audit surface covering BOTH registries (dependency events also carry `volume_key`) |

**ANSWERED since SPR2-A6-02 (SPR2-A0-05, ADR-0005):** the notification center
exists — `GET /api/v1/notifications` (route #10 in the inventory: severity
`info|warning|critical`, `state` `active|acknowledged|resolved`, `source`
equality; `limit` 1–500 default 50 and `offset` ≥ 0 as FastAPI constraints →
`bad_request`; `total` exact; every item carries the `Audience.GENERAL`
rendered `message`, never raw `template`/`params`). Plus the R2-for-runtime
mutation pair `POST /api/v1/notifications/{id}/ack` and `…/resolve` — **these
fail closed by default** (`503 mutations_disabled` unless
`OLYMPUS_NOTIFICATION_MUTATIONS_ENABLED` is exactly `1`, checked BEFORE any
store access); the read-only UI client never calls them, and the Alerts view
keeps ack/resolve as visible-disabled stubs with the ADR-0005 note
("mutations stay disabled until authentication exists"). Unknown
notification id → 404 `unknown_notification`; unauthorized actor → 403;
illegal state → 409. The §12 store contract is integrated (SPR2-A7-03) and
Q8 is ANSWERED (see §2.9/§5).

Mutations (registration approval, allocation changes, eject execution,
quota/retention changes, alert acknowledgement, download-queue control) do
not exist **anywhere** — the API is read-only by construction (ADR-0003 §2;
405 answers `bad_request` with "this API is read-only"). The UI keeps
mutations as visible disabled stubs with inline reasons; pruning is not
offered at all (R3).

## 2. Type reference — every UI type → source contract

### 2.1 Storage registry

**`VolumeState`** — the five registry states `'unregistered' | 'pending' |
'registered' | 'unavailable' | 'eject_pending'`. Source:
`storage/registry.py` schema v1 DDL `CHECK (state IN …)` + storage/README.md
§4 state machine; crosscheck-enforced server-side. Closed set; the UI refuses
to render any other value.

**`VolumeRecord`** — mirrors `storage/registry.py` `VolumeRecord` (fields
identical to the `volumes` DDL v1, 17 fields): `id`, `volume_key`, `fs_uuid`,
`partition_uuid`, `serial`, `wwn`, `fstype`, `label`, `friendly_name`,
`mount_point`, `capacity_bytes` (null = unknown — refuses budgets),
`reserved_bytes`, `state`, `device_hint` (runtime `/dev` hint, NEVER
identity), `created_at`, `updated_at`, `last_seen_at`. Source:
storage/README.md §2, §4.

**`VolumeTransition` / `VOLUME_TRANSITIONS`** — the nine legal transitions,
verbatim from `storage/registry.py` `TRANSITIONS` (server mirror uses
`from_state`/`to_state` keys; the UI keeps `from`/`action`/`to`). Any other
combination raises `IllegalTransition` server-side; the UI renders exactly
these arrows as the state-machine legend and may only ever display them.

**`AllocationSummary`** — mirrors `storage/allocation.py`
`AllocationSummary`: `capacity_bytes`, `reserved_bytes`, `media_budget`,
`backup_budget`, `total_budget`, `usable_bytes`, `unallocated_bytes`.
Domains: `media | backup` (`allocations` DDL CHECK); unallocated is derived,
never stored (storage/README.md §5). Served for EVERY volume with known
capacity (zero budgets when none set); **`null` when capacity is unknown**
(C5 honest null — RECONCILED; the draft's per-state null rules are replaced
by this single rule).

### 2.2 Storage thresholds & guard — vocabularies only (Q4)

**`ThresholdLevel`**, **`ThresholdBehaviors`**,
**`THRESHOLD_BEHAVIORS_BY_LEVEL`**, **`ThresholdDecisionView`** and
**`MountSafetyDecisionView`** remain mirrored verbatim (sources:
`storage/thresholds.py`, `storage/mount_guard.py`; ARCHITECTURE §7.4;
storage/README.md §6–§7) — exactly as `controlplane/models.py` mirrors them —
**but nothing serves a decision yet**: the read-only API has NO telemetry
path and issues NO OS commands, so `thresholds`/`guard` are **always null**
in every volume detail (reconciliation Q4). The UI renders the nulls as
explicit "unknown" states, never fabricated values. The vocabularies are
kept so the later telemetry task can add the fields without a shape
redesign; the envelope guard still validates a full decision object if one
ever appears.

### 2.3 Storage discovery & audit

**`ScanKind` / `ScanClassificationView` / `DiscoveredVolumeView` /
`VolumeIdentityView`** — mirror `storage/discovery.py` (`VolumeClass`:
`new | known | duplicate | unknown`), `ScanClassification`, `DiscoveredVolume`,
and `storage/identity.py` `VolumeIdentity`. Sources: storage/README.md §2–§3.
Not served by the API yet (no discovery surface — a later task); the mock
does not fabricate scans either.

**Audit — RECONCILED (supersedes the draft §2.3):**

- **`AuditCategory` is FREE-FORM TEXT.** The draft's closed union
  `discovery | lifecycle | allocation | custom` was a stale UI assumption:
  the published registries also write **`eject`** (eject coordinator,
  storage/README.md §9) and **`dependency`** (dependency registry,
  SPR2-A2-01), and the `category` column is free-form TEXT in both DDLs
  (controlplane/README.md §4 "Audit category vocabulary amendment"). The API
  serves `category: string` and the UI guard treats unknown categories as
  displayable data — never contract violations.
- **`AuditEvent` is a two-source union** (discriminated by `source`):
  `VolumeRegistryAuditEvent` (`volume_id: number | null`) and
  `DependencyRegistryAuditEvent` (`volume_key: string | null`). Source:
  `controlplane/models.py` `VolumeRegistryAuditEventModel` /
  `DependencyRegistryAuditEventModel` over the two DDLs.
- **`details` is a parsed JSON object** — ADOPTED (Q7): the registries
  themselves parse the TEXT column via `json.loads`; the API mirrors that.
- **`AuditResponse`** — `generated_at`, `count`, `limit` (1–500, default 50),
  `truncated`, `events` (merged newest-first from BOTH registries). Source:
  `controlplane/models.py` `AuditResponse`; controlplane/README.md §2 #6.
- **Live-probe facts the guard now pins (SPR2-A6-07, TestClient on main):**
  the merged feed carries EXACTLY the two registry sources — the
  notification store is NOT part of `/audit` (its feed is route 10; a third
  `source` value fails closed); `count` equals the events length AND never
  exceeds the served `limit` (the API caps before counting — a count above
  limit contradicts the cap and fails closed); the served order is
  newest-first (`occurred_at` descending — an oldest-first feed is drift);
  a `limit` violation (non-integer / <1 / >500) answers 400 `bad_request`
  with the specific per-field detail (`int_parsing` /
  `greater_than_equal` / `less_than_equal`) and is validated BEFORE the
  handler, so a bad limit + unknown volume_key is the 400, never the 404;
  `category=''` on the raw wire is an EQUALITY filter matching nothing
  (honest empty feed, probed) — the typed client omits empty filters rather
  than sending them; unknown `volume_key` → 404 `unknown_volume`.

### 2.4 Identity (roles, capabilities, grants) — RECONCILED

**`RoleId` / `ROLE_IDS`** — the six §6 roles verbatim
(`platform_administrator`, `media_administrator`, `backup_administrator`,
`general_media_user`, `general_backup_user`, `read_only_operator`). Source:
`identity/model.py` `Role`; identity/README.md §3. The id set is closed and
guard-checked (LOW-2 fix — no unchecked casts).

**`RoleView`** — mirrors `controlplane/models.py` `RoleModel`: **`role_id`**
(the draft's `role` field name is replaced — reconciliation), `display_name`
(verbatim §6), `media_capabilities` + `backup_capabilities` (the exact
per-role sets, SERVED SORTED). Semantic source: `identity/model.py`
`ROLE_CAPABILITIES` + `ROLE_DISPLAY_NAMES` (roles never inherit, §5).

**Capability ids** — `MEDIA_CAPABILITIES` (11 ids) and `BACKUP_CAPABILITIES`
(11 ids) are the exact cell-by-cell transcription of the §6 tables per
identity/README.md §4 (drift is test-enforced). No subsumption between full
and limited variants (Q3): `view_system_resource_details` ⊄
`view_limited_system_status`, `configure_backup_jobs` ≠
`configure_own_device_backup_settings`, `manage_shared_folders` ≠
`access_assigned_shared_folders`.

**`CapabilityCellView` / `IdentityCapabilitiesResponse`** — the FULL
cell-by-cell §6 transcription (38 cells, table order preserved: 20 media +
18 backup), served by `GET /api/v1/identity/capabilities` so the UI can gate
each surface against exact capability ids (Q13 **answered — data served**).
Source: `identity/model.py` `CAPABILITY_CELLS` via `controlplane/models.py`
`CapabilityCellModel`.

**Grant-gated capabilities** — `CROSS_USER_GRANT_CAPABILITIES` =
`access_another_users_files`, `delete_another_users_data`; held by **no
role** — explicit audited grant only (identity/README.md §4.2, §6;
test-proven over all 64 role subsets). `IdentityRolesResponse` serves them
plus the **§6 grant rule verbatim** (`grant_rule` — new reconciled field).

**Grant records are NOT served** (reconciliation): listing/issuing grants is
auth-service scope (identity/README.md §6). The draft response's `grants`
array was removed from the reconciled shape; the `BackupAccessGrantView`
type + guard remain (mirroring `identity/grants.py` `BackupAccessGrant`,
subject ≠ owner) for the later gateway task that will serve them.

### 2.5 Monitoring (admission)

**`AdmissionOutcome`** — closed three-member enum `allow |
allow_with_warning | temporarily_reject`. Source: `monitoring/decision.py`
`AdmissionOutcome` (no `terminate_existing` anywhere; §9.2 protects existing
streams).

**`ProtectionAction` / `PROTECTION_ACTION_ORDER`** — the six §9.2 steps in
section order, verbatim from `decision.py`.

**`AdmissionReasonView`** — mirrors `decision.py` `Reason(code, detail,
subject)`; codes come from the stable 30-code vocabulary
(`ADMISSION_REASON_CODES`). Unknown codes are rejected by the guard, not
displayed.

**`AlternativeOptionView`** — mirrors `decision.py` `AlternativeOption`,
plus the engine invariant the UI now enforces (LOW-2 fix): a `direct_play`
alternative carries `max_bitrate_kbps: null`; a `lower_bitrate` alternative
carries a POSITIVE ceiling (`decision.py` §9.4 invariant, engine-enforced
Python-side).

**`AdmissionDecisionView`** — mirrors `decision.py` `Decision`: `outcome`,
`reasons`, `recommended_actions` (always a §9.2 subsequence — the guard
re-checks order), `alternative`, `retry_advisable`.

**`WorkloadClass` / `DEFAULT_WORKLOAD_PRIORITY_ORDER`** — the eight §9.3
classes and their default order, verbatim from `monitoring/policy.py`. The
order is policy data and must round-trip as a **sequence** (SPR1-A8-06
LOW-1 — never a set).

**`MetricStatus` / `ReadingView`** — mirror `monitoring/readings.py`
`MetricStatus` (`ok | degraded | unknown`) and `Reading`; an unknown reading
never carries a value (guard-enforced).

**`ActiveStreamView` / `BackgroundWorkloadView` / `ResourceSnapshotView`** —
mirror `monitoring/snapshot.py`.

**`AdmissionEvaluateResponseView`** — documented mirror of
`POST /admission/evaluate` (the ONE non-GET route; pure computation, no
state): `decision` + **`snapshot` echoed beside the decision (Q5 ANSWERED:
yes)** + `policy_profile: 'default_conservative_9_4'` + `policy_note`
provenance. The read-only UI never issues the POST; the type documents the
shape for the later executor UI.

**`AdmissionPolicyView`** — mirrors `monitoring/policy.py` `AdmissionPolicy`
**all fields except `workload_priority` (17 of the engine's 18 fields —
LOW-3 fix; the default §9.3 order is surfaced separately as
`DEFAULT_WORKLOAD_PRIORITY_ORDER`)**. §9.4 conservative defaults: 2 Direct
Play / 0 transcode / 2 total, `requires_benchmark_evidence: true`. While the
flag is true, caps above the conservative baseline are mechanically
unavailable; every decision under unverified defaults carries the reason
`policy_defaults_require_benchmark_evidence` — the UI surfaces this, never
presents defaults as benchmark-proven (§9.4/§9.5). NOTE: there is NO
`/admission/policy` GET — no policy store exists (deferred); the view
envelope is mock-only.

### 2.6 Backup (mock-only until the deferred surface lands)

**`VersioningType`** — `trashcan | simple | staggered | external | ''`
(empty = disabled, refused for backup folders). Source: `backup/policy.py`
`VERSIONING_*` constants (Syncthing docs; backup/README.md §5).

**`ServerFolderType`** — `send_receive | send_only | receive_only`
(`FOLDER_TYPE_*`). **`FolderDeviceClass`** — `phone | pc` (`DEVICE_CLASS_*`).

**`VersioningStrategyView`** — mirrors `backup/policy.py`
`VersioningStrategy`: `versioning_type`, `cleanout_days`, `keep_versions`,
`max_age_days`, `versions_path`, `cleanup_interval_s`, `external_command`.
`cleanout_days = 0` / `max_age_days = 0` mean "keep forever" (fail-closed
defaults). The `maxAge` unit ambiguity (prose says days, config reference
says seconds) is flagged in backup/README.md §5.2 — the Phase 8 config
emitter must resolve it on the Pi; the UI displays the policy value verbatim
and never converts.

**`FolderPolicyView`** — mirrors `FolderPolicy`: `name`, `device_class`,
`rel_path`, `server_folder_type` (receive-only = deletion protection),
`versioning`, `bidirectional_deletion_opt_in` (default `false`; §10.2).
Guard-applied in FULL to `BackupUserStatusView.folders` (LOW-2 fix — no
bare-object passes).

**`UserBackupPolicyView`** — mirrors `UserBackupPolicy`: `username`,
`quota_bytes`, `folders`. A user without a policy is simply not provisioned.

**`RetentionPolicyView`** — mirrors `RetentionPolicy`: `approved_by`,
`approved_at`, `reason`, `keep_last_versions`, `max_age_days`. A policy
cannot exist without approval attribution; no policy ⇒ no prune action is
representable (fail closed). Planned prune actions are R3, owner-gated —
the UI is display-only here, always.

**`BackupUserStatusView`** — ASSUMPTION per the stale-detection plan
backup/README.md §8 (the endpoint is deferred): `username`, `quota_bytes`,
`used_bytes` (null = not measured), `state` (`fresh | stale | unknown`),
`last_sync_at`, `folders` (full `FolderPolicyView[]`).

### 2.7 Media (mock-only until the deferred surface lands)

**`MediaServiceName` / `MEDIA_SERVICE_NAMES` / `MediaServiceStatusView`** —
the seven authored services (`jellyfin`, `seerr`, `radarr`, `sonarr`,
`prowlarr`, `bazarr`, `qbittorrent`) with their pinned image references
(media/README.md §2), loopback ports (§9), and `runtime_state`
(`not_deployed | unknown`). The name set is closed and guard-checked (LOW-2
fix). Because the group is AUTHORING ONLY — never executed
(media/README.md §1) — the only honest runtime state today is
`not_deployed`; `unknown` is reserved for post-deployment telemetry gaps.
The `/api/v1/media/status` endpoint is DEFERRED (§4/Q9): the envelope stays
an ASSUMPTION for the later media-status task.

**`ThrottlingStepView` / `ThrottlingPlanView`** — mirror
`media/throttling.py` `ThrottlingStep` and `ThrottlingPlan(outcome, steps,
alternative, retry_advisable, reason_codes)`. `reason_codes` are validated
against `ADMISSION_REASON_CODES` (LOW-2 fix). Plans are data — displayed
with §9.3 ranks; never executed (executor is a later task, media/README.md
§6).

**`DownloadQueueItemView`** — ASSUMPTION stub (`id`, `title`, `volume_key`,
`state`, `size_bytes`); no published queue contract exists yet (Q10).

### 2.8 Storage Explorer (§7.6/§7.7) — **RECONCILED** (SPR2-A0-06 merged)

> **Provenance note (UPDATED — reconciliation LANDED, SPR2-A6-05-r1/r2):**
> The A8-11 §5.2 contract drift is RESOLVED. These pins now mirror the
> INTEGRATED API exactly — verified field-by-field against
> `controlplane/models.py` (`LocateResultModel`, `ExplorerSearchResponse`,
> `ExplorerFileListResponse`, `ReconciliationSummaryModel`,
> `ExplorerReconciliationResponse`) and by a LIVE probe of
> `controlplane/app.py explorer_search` (TestClient over the package's own
> `storage/inventory.py locate()`), not against the pre-merge brief draft.
> The earlier "reconcile-on-merge" deferral is GONE: the UI adapts to the
> API; the §11 semantics were always the stable part and are unchanged.
>
> Probe-established truths the draft had wrong (all pinned by the guard):
> * `ok` carries `reason: "identity_verified"` and its verified claim in
>   `contenders` (identity EVIDENCE, not ambiguity);
> * a single-claimant refusal carries the claiming `record` as EVIDENCE —
>   never the answer (`volume_key` stays null); a CONTESTED result (2+
>   distinct claimant identities) carries NO record (one claim is never
>   privileged);
> * the contested reason is `path_claimed_by_multiple_volumes` (the draft's
>   `contested_path` does not exist in the model);
> * `not_found` carries `reason: "no_inventory_row_for_path"`;
> * branch order: no rows → contested (checked BEFORE the no-fs-UUID
>   expectation) → `identity_unknown` → different-volume → fs-UUID mismatch
>   → ok;
> * the refusal `volume` is the EXPECTED volume's registry info (with
>   `fs_uuid: null` for the identity_unknown case) — the UI labels it as the
>   expectation, never as the answer.

**`FileRecordView`** — mirrors the integrated `storage/inventory.py
FileRecord` (file-inventory-schema v1, dedicated DB): `file_id`,
`volume_key` (registry cross-ref), **`fs_uuid_seen_at_scan`** (REQUIRED
identity evidence — a scan that could not observe the fs UUID is refused
server-side; the guard re-checks it), `path` (absolute POSIX;
backslash/relative/`..` refused — shape-level rule mirrored in the guard),
`size_bytes` (int ≥ 0), `mtime` (tz-aware ISO-8601), `content_hash`
(optional opaque checksum, `sha256:<hex>` recommended — displayed verbatim,
never parsed), `category` (`media | backup | system` — the §7.7 filters and
nothing else), `owner`, `last_verified`, `created_at`, `updated_at`.
Drive names, friendly names and mount points are NOT in the inventory — the
API resolves them by `volume_key` through the volume registry (single
source of truth, §11).

**Identity verdicts (`LocateKind`)** — the §7.6 GATE, first-class, served
VERBATIM: `ok | not_found | identity_mismatch | identity_unknown` (the §11
`LocateResult.kind`; the draft's 3-member union that mapped `not_found`
away is SUPERSEDED). Only `ok` (single claimant AND
`fs_uuid_seen_at_scan` matches the expected UUID, normalized) names a
physical volume AS THE ANSWER (`volume_key` + `record` + `volume`).
`identity_mismatch` (different claiming volume / differing fs UUID /
CONTESTED path) names NO drive as the answer but lists EVERY claimant
(`contenders`); a single-claimant mismatch additionally carries the claiming
`record` as evidence. Detection is sticky until an explicit `remove_volume`
(a mutation, never offered here). `identity_unknown` (expectation without
fs UUID) is refused, fail closed, with the claim row attached as evidence.
`not_found` is the honest non-answer. **A wrong answer is worse than an
honest unknown — the UI renders all four as explicit result states with
explanatory copy, never as errors and never as a guessed drive.**

**Endpoints consumed by the view:**
`GET /api/v1/explorer/search?path=…` → `ExplorerSearchResponseView`
(`generated_at`, `query_path`, `result: LocateResultView` — NESTED; the
draft's flat `query`/`verdict`/`details` envelope is SUPERSEDED);
`GET /api/v1/explorer/volume/{volume_key}/files` →
`ExplorerFileListResponseView` (nested `volume: VolumeInfoView | null` — an
unknown key serves null honestly, not an error; §7.7 browse sorted by
path); `GET /api/v1/explorer/reconciliation` →
`ExplorerReconciliationResponseView` (`{generated_at, report, source}` —
the LATEST SINGLE report read from the inventory's
`inventory_scan_applied` audit event, NOT the draft's per-volume list;
`report: null` = no scan ever, the honest unknown; drift entries carry
`reason`, `drift_truncated` + `drift_total` make truncation explicit).
`POST /api/v1/explorer/scan-ingest` is R2-gated scan ingestion — NOT a UI
concern; the read-only client never calls it. Guard shape rules (pinned,
strengthened by the reconciliation): a non-ok kind carrying `volume_key`
fails closed (**never a guessed drive**); `identity_mismatch`/
`identity_unknown` without claimants fail closed; a contested result
(2+ claimants) carrying a record fails closed (never privileges one
claim); a `not_found` carrying a record or contenders fails closed (the
model never emits either — L-2, A8-13); a carried record must echo the
queried `result.path`; `expected_volume_key` is required for every kind
(unresolved expectations answer 404 `unknown_volume` before locate runs);
an `ok` without its verified record, or whose `volume`/`contenders`
contradict the answered key, fails closed.

**`query_path` vs `result.path` (L-3, A8-13 — documentation-grade):**
the handler serves `query_path = path.strip()` while `locate()` NORMPATHS
the value it echoes into `result.path` (`storage/inventory.py`
`_normalize_file_path` → `posixpath.normpath`), so for exotic inputs the
two can legitimately DIFFER for the same file (e.g. `/srv/media//x.mkv`
→ `query_path: '/srv/media//x.mkv'`, `result.path: '/srv/media/x.mkv'`;
a trailing slash behaves the same way). This is NOT drift — it is the
handler echoing the caller's input next to the model's canonical path.
The UI deliberately does NOT guard strict equality between the two (such
a rule would reject today's VALID served responses); the record-echo
check above applies to `result.path`, and the views render `query_path`
as "what you asked" and `result.path` as the canonical located path.
A stricter form (serving the normalized value in both fields) is a
possible future server-side refinement — not a UI contract requirement.

**`DependencyCategory` / `DependencyStatus` / `DependencyRecordView`** —
RECONCILED (Q6 ANSWERED: the §7.9 registry shipped in SPR2-A2-01, so the
UI DRAFT mapping is REPLACED by the real `DependencyRecord.to_dict()` shape
served by `GET /api/v1/volumes/{key}/dependencies`):
`dependency_id: number | null`, `volume_key`, `category` (six §7.9
categories, closed), `owner`, `path: string | null`, `status`
(`ok | stale | unknown`), **`last_seen`** (the draft's `last_seen_at` is
renamed), `resolution_action: string | null`, `resolved_at`, `created_at`,
`updated_at` (the fields the draft lacked — ids, resolution and record
timestamps). Natural key `(volume_key, category, owner, path)` in the
dedicated dependency DB. Source: `storage/dependencies.py` via
`controlplane/models.py` `DependencyRecordModel`. **The Volumes view renders
this list per volume (carry-forward LOW-1).**

### 2.9 Notifications — INTEGRATED (SPR2-A0-05; ADR-0005 audience rule)

**`NotificationSeverity` / `NOTIFICATION_SEVERITIES`** — the store's
3-member enum `info | warning | critical`. Source: `monitoring/alerts.py`
`AlertSeverity` (crosscheck-enforced server-side). **The old 4-member UI
ASSUMPTION (with `notice`) is SUPERSEDED** — there is no `notice` severity
in the published contract; the guard rejects it.

**`NotificationState` / `NOTIFICATION_STATES`** — the lifecycle
`active | acknowledged | resolved`. Source: `monitoring/alerts.py`
`NotificationState`. Acknowledgement is no longer a boolean field: it is the
state machine (ack stamps `ack_by`/`ack_at`; resolve preserves them).

**`NOTIFICATION_RULE_SOURCES`** — the known sources of the published §12
rule matrix (`backup | host | media | monitoring | storage`). The API's
`source` filter is an EQUALITY filter on any non-empty string (store
contract) — this list feeds the UI's filter control and is NOT a gate; the
guard never rejects other source values.

**`NotificationRecordView`** — mirrors `controlplane/models.py`
`NotificationModel` (which mirrors the integrated store's
`NotificationRecord` subset per the §4 reconciliation): `id` (int),
`severity`, `source`, `code`, `state`, `count` (dedup coalescing),
`created_at`, `updated_at`, `ack_by`, `ack_at`, `message`. The old
`AlertRecordView` ASSUMPTION fields (`occurred_at`, `category`, `subject`,
`acknowledged: boolean`, `references_volume_key`, string id) are gone.

**Audience rule (ADR-0005, R7-1 — binding for the UI):** `message` is ALWAYS
the `Audience.GENERAL` rendering produced by the package itself
(`record.render(Audience.GENERAL)`); sensitive parameters render as
`[redacted]` (`monitoring/alerts.py REDACTED_PLACEHOLDER`) and the raw
`template`/`params` are deliberately NOT served. The UI renders `message`
**verbatim** (plain text) and never re-derives, re-redacts, or augments it.

**`NotificationListResponseView`** — mirrors `NotificationListResponse`:
`generated_at`, `notifications`, `count` (items on this page), `total`
(the EXACT number matching the filters across all pages — the store has no
count operation, so the API fetches the filtered set once and slices;
admin-scale by design per ADR-0005), `limit`, `offset`.

**Mutations (visible-disabled stubs only):** `POST /api/v1/notifications/{id}/ack`
and `…/resolve` are R2-for-runtime, fail-closed by default
(`503 mutations_disabled` unless the deployment gate is exactly `1`).
The read-only client exposes NEITHER; the Alerts view carries the ADR-0005
note ("mutations stay disabled until authentication exists") on the stub
copy. `503 mutations_disabled` is therefore a MUTATION-stub concern only —
it is never rendered as a list-surface error.

### 2.10 Auth gateway — INTEGRATED (SPR2-A0-07) · UI wiring SPR2-A6-08

Source: `controlplane/models.py` `HealthResponse` / `LoginRequest` /
`LoginResponse` / `LogoutResponse`, `controlplane/auth.py` `AuthMiddleware`,
controlplane/README.md "Auth posture", ADR-0006. **Every envelope below was
live-probed** in-process (FastAPI TestClient over `create_app` on main
`eb52dbd`, real `SessionStore` on a temp DB, the fixture credential verifier
from `tests/controlplane/_fixtures.py`) — token values redacted here.

| Situation | Status | Body (`error.code` / `details`) | Headers | UI outcome |
|---|---|---|---|---|
| health, no store | 200 | `auth_enabled: false`, `auth_posture_note: "AUTH DISABLED: …"` | — | views load, no sign-in; persistent AUTH DISABLED banner with the note verbatim |
| health, store configured | 200 | `auth_enabled: true`, `auth_posture_note: "AUTH ENABLED: …"` | — | sign-in screen before any view |
| login ok | 200 | `{generated_at, subject, access_token, token_type: "Bearer", created_at, expires_at, device_label}` (credential never echoed — probed) | — | token → in-memory store; views load |
| login wrong/blank credential | 401 | `unauthorized` / `{reason: "invalid_credentials"}` (also `verifier_error`, `session_create_failed`) | **no** `WWW-Authenticate` | "Sign-in failed — not accepted" + reason |
| login subject > 256 chars | 400 | `validation_error` / `{}` | — | "Sign-in request rejected" + message (input also has `maxlength=256`) |
| login rate-limited | 429 | `rate_limited` / `{reason: "subject_window", retry_after_seconds: 59.99…}` | `Retry-After: 60` | "Too many failed attempts — wait N seconds" (header first, else ceil(details)) |
| login, no verifier | 503 | `verifier_not_configured` / `{}` | — | "Sign-in unavailable" (degraded, never a success) |
| login, store fault | 503 | `store_error` / `{reason: "store_error"}` | — | "Sign-in unavailable" |
| login/logout, no store (gate inactive) | 503 | `unavailable` / `{}` | — | not reached (posture says auth disabled) |
| gated route, no/bad/revoked/expired bearer | 401 | `unauthorized` / `{reason: missing_authorization \| malformed_authorization \| unknown_scheme \| unknown_session \| expired \| revoked}` | `WWW-Authenticate: Bearer` | token cleared → sign-in with "Your session ended — <reason>" |
| gated route, store fault | 503 | `store_error` / `{reason: "store_error"}` | — | per-view degraded banner (session kept) |
| logout ok | 200 | `{generated_at, logged_out: true, subject, revoked_at}` | — | local state cleared → sign-in "Signed out" |
| logout without/with revoked bearer | 401 | `unauthorized` / `{reason: missing_authorization \| revoked}` | `WWW-Authenticate: Bearer` | local state cleared anyway; "server did not confirm the revocation" |
| **gated route, role not permitted (ADR-0008)** | 403 | `forbidden` / `{reason: "role_not_permitted"}` | — | **pending SPR2-A0-10 — mocked only, not on main.** Token cleared → sign-in "This account is not permitted to use the admin console." + one best-effort logout with the ended token, outcome ignored (no automatic re-login). ONLY this code+reason pair ends the session (SPR2-A8-20 F-3) |
| gated route, any other 403 | 403 | `forbidden` / other reason | — | per-view refusal banner; session kept |
| health 503 (registry dependency down) | 503 | `unavailable` / … | — | fail closed: "API dependencies unavailable — sign-in disabled until health recovers" + Retry (SPR2-A8-20 F-5) |
| posture says disabled, data route 401 without bearer | 200 / 401 | — | — | one health re-check; still disabled → fail-closed "posture and gate contradict" + manual Retry (SPR2-A8-20 F-1) |
| gated route, role resolver unconfigured/faulty (ADR-0008) | 503 | (pending SPR2-A0-10) | — | per-view degraded banner (existing behavior) |

Guards (`api/guards.ts`): `parseHealthPosture` (status pinned `ok`;
`auth_enabled` absent → `false` = pre-gateway legacy, present-but-non-boolean
→ `contract_violation`), `parseLoginResponse` (`token_type` pinned `Bearer`;
non-empty whitespace-free `access_token`; drift messages **never echo the
token**), `parseLogoutResponse` (`logged_out` pinned `true`). Deny-reason
vocabularies mirrored as `AUTH_DENY_REASONS` / `LOGIN_DENY_REASONS`
(`api/types.ts`).

Token handling (binding): memory only — never `localStorage`,
`sessionStorage`, cookies, URLs, logs or the DOM; auth calls use
`credentials: 'omit'` + `cache: 'no-store'`; a reload requires signing in
again. A 401/403 is acted on only when it answers a request sent with the
CURRENT bearer (a late deny from an older session is ignored).

## 3. Error model — ADOPTED (no longer an assumption)

Body shape (every error response, never a stack trace —
`controlplane/models.py` `ErrorResponse`):

```json
{ "error": { "code": "<machine-readable>", "message": "<human-readable>", "details": {} } }
```

| Code | Mirrors |
|---|---|
| `capacity_violation` | `storage.allocation.CapacityViolation` (409) |
| `illegal_transition` | `storage.registry.IllegalTransition` (409) |
| `validation_error` | `storage.registry.ValidationError` / dependency `ValidationError` (400; also the API's own in-handler `state`-filter check on `GET /volumes`) |
| `schema_error` | `storage.registry.SchemaError` / `DependencySchemaError` — **503** (fail-closed open refusal) |
| `unknown_volume` | `storage.registry.UnknownVolume` (404) |
| `unknown_notification` | `monitoring.alerts.NotificationNotFound` (404; ADR-0005) |
| `mutations_disabled` | **503** — the ADR-0005 R2-for-runtime gate: ack/resolve fail closed by default unless `OLYMPUS_NOTIFICATION_MUTATIONS_ENABLED` is exactly `1` (belongs ONLY to the mutation stubs' copy in the UI, never a list-surface error) |
| `snapshot_error` | `monitoring.snapshot.SnapshotError` (422) |
| `admission_policy_error` | `monitoring.policy.AdmissionPolicyError` (422) |
| `policy_error` | `backup.policy.PolicyError` (the class exists; cannot occur on this read-only surface) |
| `pruning_not_allowed` | `backup.policy.PruningNotAllowed` (same — cannot occur here) |
| `store_error` | **503** — session-store fault at the gate or in login (SPR2-A0-07) |
| `rate_limited` | **429** — login only; `Retry-After` header + `details.retry_after_seconds` |
| `verifier_not_configured` | **503** — store configured, no credential verifier (login refused; existing sessions still authenticate) |
| `not_found`, `bad_request`, `unauthorized`, `forbidden`, `unavailable`, `internal` | transport-level, emitted by the API (`controlplane/app.py` `_HTTP_CODE_MAP`). A 405 maps to **`bad_request`** with the explicit message "method not allowed: this API is read-only" — the vocabulary deliberately has no `method_not_allowed` code. A FastAPI request-validation failure (e.g. an out-of-range or non-integer audit `limit` — the `Query(ge=1, le=500)` constraint) **also maps to `bad_request`** ("request does not match the API contract", with the per-field `details` array) — LOW-A, verified live: NOT `validation_error`, which is reserved for the registries' own errors and the `state` filter. |

Client-side only: `contract_violation` — a response failed the shape guard
(`api/guards.ts` via `api/adapters/validate.ts`); the UI shows it as
"response does not match the published shape" and never renders a
best-effort guess. Transport failures (DNS/abort/offline) become
`unavailable` — never a fake empty result.

**Fail-closed UI behavior (SPR2-A6-02):** every failed fetch renders the
shared degraded banner (`src/lib/components/ProblemNotice.svelte`) with the
code + message verbatim; for the service-level codes (`unavailable`,
`schema_error`, `internal`) it adds an explicit no-fabrication line. The UI
never substitutes cached, zeroed or fixture data for a degraded live
surface.

## 4. What the API provides vs what stays deferred

Provided (reconciled; see §1 for the route list): volume registry records +
state filter + allocation summaries (null on unknown capacity), the §7.9
dependency registry per volume, the read-only §7.8 eject preview (UI
rendering is part of the later eject-workflow task), the merged two-source
audit surface with filters/limit/truncation, pure §9.1 admission evaluation
(snapshot echoed beside the decision + policy provenance; not called by the
read-only UI), the identity roles + cell-by-cell capability transcription,
and the explorer read surfaces (routes 13–15: §7.6 locate, §7.7 per-volume
files, latest reconciliation — SPR2-A0-06 integrated) plus the R2-gated
scan-ingest POST (never called by the UI).

Deferred (with the owning future work): the Pi-side filesystem walker that
PRODUCES scan batches (the ingest endpoint accepts scan batches as DATA —
storage §13/R1 boundary; the walker itself is a Pi-gated host service);
decision store → admission decisions list; policy
store → admission policy GET; Syncthing telemetry + policy store →
backup/users (Pi-gated); media runtime health + download-queue executor →
media/status; notification-center → alerts. The auth gateway is INTEGRATED
(SPR2-A0-07; UI sign-in SPR2-A6-08, §2.10); admin-shell gating is decided
(ADR-0008: `platform_administrator` only) with the server role gate pending
SPR2-A0-10; per-surface capability checks remain future work (identity
Q1/Q2 — the Roles view lists them as placeholders, not decisions).

## 5. Open questions (Q1–Q13) — verdicts per controlplane/README.md §4

| # | Question | Verdict |
|---|---|---|
| Q1 | Auth mechanism + which capability gates the UI shell | **resolved by SPR2-A0-07** (mechanism: session bearer, ADR-0006; UI wiring SPR2-A6-08 — §2.10) + **ADR-0008** (shell gate: `platform_administrator` only; server role gate **pending SPR2-A0-10**, its 403 `role_not_permitted` already handled client-side) |
| Q2 | Pagination/filtering for list endpoints | **answered (minimal)** — C8: complete arrays + `generated_at`; filters only where the contract already has them; true pagination deferred until a data volume justifies it |
| Q3 | SSE vs polling for alerts/admission | **deferred** — no alert/admission store; polling works today against `/admission/evaluate` |
| Q4 | Volume detail: usage snapshot per volume / ThresholdDecisionView | **answered: not in this task** — `thresholds`/`guard` always null (no telemetry path, no OS commands); vocabularies mirrored so the later telemetry task adds fields without a shape redesign |
| Q5 | Carry `ResourceSnapshot` beside each `Decision` | **answered: yes** — `AdmissionEvaluateResponse` carries `snapshot` next to `decision` + `policy_profile`/`policy_note` provenance |
| Q6 | Dependency registry schema reconciliation | **answered** — §7.9 shipped in SPR2-A2-01; the API serves the exact `DependencyRecord.to_dict()` shape; the UI draft `DependencyRecordView` was replaced by those fields |
| Q7 | `audit_events.details`: parse or raw string? | **answered: parse** — served as a JSON object (the registries parse the TEXT column via `json.loads`) |
| Q8 | Notification-center envelope | **answered (SPR2-A0-05)** — `GET /api/v1/notifications` serves the integrated store's `NotificationRecord` subset + the GENERAL-audience rendered `message` (ADR-0005 audience rule; R7-1). Ack/resolve exist as the R2-for-runtime mutation pair, fail-closed by default. The UI draft's `AlertRecordView` assumption (4-member severity with `notice`, `occurred_at`/`subject`/`category`/`references_volume_key`) is superseded — see §2.9. Notification audit events are not exposed by this API (later task if needed). |
| Q9 | Media status envelope (compose vs runtime) | **deferred** — media group untouched (authoring only; runtime Pi-gated) |
| Q10 | Download-queue contract | **deferred** — no qBittorrent executor exists |
| Q11 | Byte-count JSON encoding | **answered: JSON numbers** — C3 adopted (all values far below 2^53) |
| Q12 | Explorer search dimensions + privacy | **answered (RECONCILED, SPR2-A6-05-r1/r2)** — the search is per-PATH (the §7.6/§11 locate contract, `ExplorerSearchResponse {generated_at, query_path, result}`), not multi-dimension substring matching; the old draft's multi-dimension matching is retired. The A8-11 §5.2 shape drift is RESOLVED against the integrated models + a live probe of `explorer_search` (see §2.8). Privacy restated for the API task: private backup filenames must only be visible to authorized viewers (§6/§12) — authentication now exists (SPR2-A0-07, resolved Q1); console authorization (ADR-0008) is pending SPR2-A0-10, so per-viewer filtering is still not enforced server-side |
| Q13 | Per-surface capability checks (no subsumption) | **answered (data served)** — `/identity/capabilities` serves the full 38-cell transcription incl. grant-gated cells; the open identity Q1/Q2 role-scope questions remain architecture decisions (see Q1) |
