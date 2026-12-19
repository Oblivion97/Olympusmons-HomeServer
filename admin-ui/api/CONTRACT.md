# Olympus Mons — Admin API contract draft (`admin-ui/api/CONTRACT.md`)

> **⚠️ PRE-API-SPEC DRAFT — the Phase 5 API task must reconcile or amend.**
> No HTTP API is implemented server-side yet (storage/README.md §10: "No HTTP API, no UI …
> Phase 5/6 tasks consume these contracts"). Everything below is the A6 UI's reading of the
> **published** contracts; every type cites its source. Where the published contracts do not
> define an HTTP shape, the entry is marked **ASSUMPTION** and is listed in
> `admin-ui/README.md` (contract-assumptions table) and in §5 (open questions). Nothing is
> invented silently. The TS source of truth for every shape is `admin-ui/api/types.ts`;
> runtime guards live in `admin-ui/api/guards.ts`.

Status: draft (SPR1-A6-01) · Owner: A6 · Consumers: Phase 5 API task (A2/A3/A7 territory), A8 review.

---

## 0. Conventions (ASSUMPTIONS unless cited)

| # | Convention | Status |
|---|---|---|
| C1 | Base path `/api/v1`, JSON bodies only. | ASSUMPTION |
| C2 | Field names are snake_case, exactly as the published Python dataclass fields (so the API can serialize frozen dataclasses with minimal mapping). | follows sources |
| C3 | Byte counts are non-negative integers. JSON numbers must stay below 2^53 (JS `number`); all current fixture values are far below (max ~4.0 TB). | follows sources + note |
| C4 | Timestamps are ISO-8601 UTC strings, exactly as the storage registry stores them (`created_at`/`updated_at`/`last_seen_at` DDL comment). | follows sources |
| C5 | Python `Optional[T] = None` maps to JSON `null` (TS `T | null`). An unknown value is `null`, never `0` or a fabricated default. | follows sources |
| C6 | The admin UI consumes the control-plane HTTP API only — no direct filesystem or device access (role definition; ADR-0001 §4). | follows sources |
| C7 | Auth: assumed bearer/session credential evaluated by the Phase 5 gateway against the identity contract (`is_allowed` / `is_allowed_with_explicit_grants`). The scaffold sends no credentials. | ASSUMPTION (§5 Q1) |
| C8 | Pagination: **not designed yet**; list responses are complete arrays with a `generated_at` stamp. | ASSUMPTION (§5 Q2) |

## 1. Endpoints

Read endpoints **used by this scaffold** (implemented against `MockAdapter`, see
`api/adapters/mock.ts`; the real fetch transport is interface-only,
`api/adapters/http.ts`, with configurable base URL):

| # | Method + path | Response type (`api/types.ts`) | Serves view |
|---|---|---|---|
| 1 | `GET /api/v1/volumes` | `VolumeListResponse` | Volumes & drives |
| 2 | `GET /api/v1/volumes/{volume_key}` | `VolumeDetailResponse` | Volumes & drives (per-volume detail) |
| 3 | `GET /api/v1/volumes/{volume_key}/audit` | `AuditEventListResponse` | Volumes & drives (audit trail) |
| 4 | `GET /api/v1/explorer/search?q={query}` | `FileSearchResponse` | Storage Explorer |
| 5 | `GET /api/v1/admission/decisions` | `AdmissionDecisionListResponse` | Admission status |
| 6 | `GET /api/v1/admission/policy` | `AdmissionPolicyResponse` | Admission status |
| 7 | `GET /api/v1/alerts` | `AlertListResponse` | Alerts |
| 8 | `GET /api/v1/backup/users` | `BackupStatusListResponse` | Backup status |
| 9 | `GET /api/v1/media/status` | `MediaStatusResponse` | Media status |
| 10 | `GET /api/v1/identity/roles` | `IdentityOverviewResponse` | Roles & visibility |

Mutations (registration approval, allocation changes, eject workflow, quota/retention
changes, alert acknowledgement, download-queue control) are **deliberately absent** from this
scaffold — read-only UI per the task brief. They are later tasks that must ship impact-preview
+ confirmation UX and honest backend-rejection rendering (A6 role rules). §2 lists which
contract operations they will wrap.

## 2. Type reference — every UI type → source contract

### 2.1 Storage registry

**`VolumeState`** — the five registry states `'unregistered' | 'pending' | 'registered' |
'unavailable' | 'eject_pending'`. Source: `storage/registry.py` schema v1 DDL `CHECK (state IN …)`
+ storage/README.md §4 state machine. Closed set; the UI refuses to render any other value.

**`VolumeRecord`** — mirrors `storage/registry.py` `VolumeRecord` (fields identical to the
`volumes` DDL v1): `id`, `volume_key`, `fs_uuid`, `partition_uuid`, `serial`, `wwn`, `fstype`,
`label`, `friendly_name`, `mount_point`, `capacity_bytes` (null = unknown — refuses budgets),
`reserved_bytes`, `state`, `device_hint` (runtime `/dev` hint, NEVER identity),
`created_at`, `updated_at`, `last_seen_at`. Source: storage/README.md §2, §4.

**`VolumeTransition` / `VOLUME_TRANSITIONS`** — the nine legal transitions, verbatim from
`storage/registry.py` `TRANSITIONS`:
`unregistered→pending (request_registration)`, `pending→registered (approve)`,
`pending→unregistered (reject)`, `registered→unavailable (mark_unavailable)`,
`unavailable→registered (mark_reavailable)`, `registered→eject_pending (request_eject)`,
`eject_pending→registered (cancel_eject)`, `eject_pending→unavailable (mark_unavailable)`,
`eject_pending→unregistered (complete_eject_deregister)`. Any other combination raises
`IllegalTransition` server-side; the UI renders exactly these arrows as the state-machine
legend and may only ever display them.

**`AllocationSummary`** — mirrors `storage/allocation.py` `AllocationSummary`:
`capacity_bytes`, `reserved_bytes`, `media_budget`, `backup_budget`, `total_budget`,
`usable_bytes`, `unallocated_bytes`. Domains: `media | backup` (`allocations` DDL CHECK);
unallocated is derived, never stored (storage/README.md §5).

### 2.2 Storage thresholds & guard

**`ThresholdLevel`** — `ok | notice | warning | critical | protection | emergency`. Source:
`storage/thresholds.py` `ThresholdLevel`; ARCHITECTURE §7.4 (70/80/85/90/95 % defaults,
inclusive; byte and inode levels computed separately, the more severe wins).

**`ThresholdBehaviors`** — mirrors `storage/thresholds.py` `ThresholdBehaviors`:
`show_capacity_trend`, `notify_admins`, `forecast_exhaustion`, `require_reserve_check`,
`pause_new_downloads`, `block_new_allocations`, `stop_nonessential_writes`, `protect_headroom`,
`allow_existing_streams`. The level→behaviors matrix `THRESHOLD_BEHAVIORS_BY_LEVEL` mirrors
`_BEHAVIORS_BY_LEVEL` exactly. Invariants carried into the UI: `allow_existing_streams` is
always `true`; no behavior ever deletes backup data; thresholds never replace per-write
free-bytes checks (storage/README.md §6).

**`ThresholdDecisionView`** — mirrors `storage/thresholds.py` `ThresholdDecision`: `level`,
`byte_level`, `inode_level` (null when inode telemetry is unavailable), `byte_usage_ratio`,
`inode_usage_ratio`, `behaviors`, `read_only`, `note`. The Phase 5 API is expected to expose
this via `behaviors.as_dict()` per storage/README.md §7 ("Contract for Phase 5").

**`MountSafetyDecisionView`** — mirrors `storage/mount_guard.py` `MountSafetyDecision`:
`allowed`, `reason` (`ok | mount_absent | identity_mismatch | identity_unknown |
probe_unavailable`), `detail`, `expected_key`, `observed_fs_uuid`, `observed_partuuid`.
Only `reason = 'ok'` allows writes; every refusal must be surfaced to the admin verbatim
(storage/README.md §7; §11.2 "never fall back").

### 2.3 Storage discovery & audit

**`ScanKind` / `ScanClassificationView` / `DiscoveredVolumeView` / `VolumeIdentityView`** —
mirror `storage/discovery.py` `VolumeClass` (`new | known | duplicate | unknown`),
`ScanClassification`, `DiscoveredVolume`, and `storage/identity.py` `VolumeIdentity`.
Sources: storage/README.md §2–§3. `mount_observed = false` volumes can never be registered
(findings F3); `mounts_root` volumes are refused (`record_discovery`).

**`AuditCategory` / `AuditEvent`** — mirror the `audit_events` DDL (storage/README.md §4):
`occurred_at`, `actor`, `category` (`discovery | lifecycle | allocation | custom`),
`volume_id`, `event`, `details` (JSON). The admin UI must render them with category filters
(storage/README.md §7). `details` is a JSON TEXT column; the API parsing it into a JSON
object is an ASSUMPTION (§5 Q7).

### 2.4 Identity (roles, capabilities, grants)

**`RoleId`** — the six §6 roles verbatim (`platform_administrator`, `media_administrator`,
`backup_administrator`, `general_media_user`, `general_backup_user`, `read_only_operator`).
Source: `identity/model.py` `Role`; identity/README.md §3.

**Capability ids** — `MEDIA_CAPABILITIES` (11 ids) and `BACKUP_CAPABILITIES` (11 ids) are the
exact cell-by-cell transcription of the §6 tables per identity/README.md §4 (drift is
test-enforced in `tests/api/contract-roundtrip.test.ts`). No subsumption between full and
limited variants (Q3): `view_system_resource_details` ⊄ `view_limited_system_status`,
`configure_backup_jobs` ≠ `configure_own_device_backup_settings`, `manage_shared_folders` ≠
`access_assigned_shared_folders`.

**Grant-gated capabilities** — `CROSS_USER_GRANT_CAPABILITIES` =
`access_another_users_files`, `delete_another_users_data`; held by **no role** — explicit
audited grant only (identity/README.md §4.2, §6; test-proven over all 64 role subsets).

**`BackupAccessGrantView`** — mirrors `identity/grants.py` `BackupAccessGrant`: `grant_id`,
`subject_user`, `data_owner_user` (must differ from subject), `capabilities` (subset of the
two cross-user capabilities), `issued_by`, `issued_at`, `reason`, `revoked`. A revoked grant
remains well-formed but is inert (review L-1). The UI renders grants with their revocation
state and never treats a role as blanket consent to private files (§6 normative text).

**`RoleView`** — UI envelope around `identity/model.py` `ROLE_CAPABILITIES` +
`ROLE_DISPLAY_NAMES` (exact per-role capability sets, per domain).

### 2.5 Monitoring (admission)

**`AdmissionOutcome`** — closed three-member enum `allow | allow_with_warning |
temporarily_reject`. Source: `monitoring/decision.py` `AdmissionOutcome` (there is no
`terminate_existing` outcome anywhere; §9.2 protects existing streams).

**`ProtectionAction` / `PROTECTION_ACTION_ORDER`** — the six §9.2 steps in section order,
verbatim from `decision.py`: `preserve_active_streams`,
`throttle_pause_background_downloads`, `defer_library_and_maintenance`,
`throttle_non_critical_backup`, `reject_new_streams`, `notify_admin_sustained_pressure`.

**`AdmissionReasonView`** — mirrors `decision.py` `Reason(code, detail, subject)`; codes come
from the stable 30-code vocabulary mirrored in `ADMISSION_REASON_CODES`
(monitoring/README.md "Reason-code vocabulary (stable)"). Unknown codes are rejected by the
guard, not displayed.

**`AlternativeOptionView`** — mirrors `decision.py` `AlternativeOption`
(`kind: direct_play | lower_bitrate`, `detail`, `max_bitrate_kbps`).

**`AdmissionDecisionView`** — mirrors `decision.py` `Decision`: `outcome`, `reasons`,
`recommended_actions` (always a §9.2 subsequence — the guard re-checks order),
`alternative`, `retry_advisable`.

**`WorkloadClass` / `DEFAULT_WORKLOAD_PRIORITY_ORDER`** — the eight §9.3 classes and their
default order, verbatim from `monitoring/policy.py`. The order is policy data and must
round-trip as a **sequence** (SPR1-A8-06 LOW-1 — never a set).

**`MetricStatus` / `ReadingView`** — mirror `monitoring/readings.py` `MetricStatus`
(`ok | degraded | unknown`) and `Reading`; an unknown reading never carries a value
(guard-enforced).

**`AdmissionPolicyView`** — mirrors `monitoring/policy.py` `AdmissionPolicy` (all 17 fields,
§9.4 conservative defaults: 2 Direct Play / 0 transcode / 2 total,
`requires_benchmark_evidence: true`). While the flag is true, caps above the conservative
baseline are mechanically unavailable; every decision under unverified defaults carries the
reason `policy_defaults_require_benchmark_evidence` — the UI surfaces this, never presents
defaults as benchmark-proven (§9.4/§9.5).

**`ActiveStreamView` / `BackgroundWorkloadView` / `ResourceSnapshotView`** — mirror
`monitoring/snapshot.py` `ActiveStream(bitrate_kbps, is_direct_play, label)`,
`BackgroundWorkload(kind, label)`, and the `ResourceSnapshot` fields. Carrying the snapshot
next to the decision in the admin API is an ASSUMPTION (the published `Decision` does not
embed it) so the UI can show which metrics were unknown/degraded — §5 Q5.

### 2.6 Backup

**`VersioningType`** — `trashcan | simple | staggered | external | ''` (empty = disabled,
refused for backup folders). Source: `backup/policy.py` `VERSIONING_*` constants
(Syncthing docs; backup/README.md §5).

**`ServerFolderType`** — `send_receive | send_only | receive_only` (`FOLDER_TYPE_*`).
**`FolderDeviceClass`** — `phone | pc` (`DEVICE_CLASS_*`).

**`VersioningStrategyView`** — mirrors `backup/policy.py` `VersioningStrategy`:
`versioning_type`, `cleanout_days`, `keep_versions`, `max_age_days`, `versions_path`,
`cleanup_interval_s`, `external_command`. `cleanout_days = 0` / `max_age_days = 0` mean
"keep forever" (fail-closed defaults). The `maxAge` unit ambiguity (prose says days, config
reference says seconds) is flagged in backup/README.md §5.2 — the Phase 8 config emitter
must resolve it on the Pi; the UI displays the policy value verbatim and never converts.

**`FolderPolicyView`** — mirrors `FolderPolicy`: `name`, `device_class`, `rel_path`,
`server_folder_type` (receive-only = deletion protection), `versioning`,
`bidirectional_deletion_opt_in` (default `false`; §10.2 — bidirectional deletion is an
explicit user choice).

**`UserBackupPolicyView`** — mirrors `UserBackupPolicy`: `username`, `quota_bytes`,
`folders`. A user without a policy is simply not provisioned (no area, no share, nothing to
prune).

**`RetentionPolicyView`** — mirrors `RetentionPolicy`: `approved_by`, `approved_at`,
`reason`, `keep_last_versions`, `max_age_days`. A policy cannot exist without approval
attribution; no policy ⇒ no prune action is representable (fail closed). Planned prune
actions are R3, owner-gated — the UI is display-only here, always.

**`BackupUserStatusView`** — ASSUMPTION per the stale-detection plan backup/README.md §8:
`username`, `quota_bytes`, `used_bytes` (null = not measured), `state` (`fresh | stale |
unknown`; fresh = device completed scan+sync within interval × slack), `last_sync_at`,
`folders`. Stale never triggers automatic action — alerts only.

### 2.7 Media

**`MediaServiceName` / `MediaServiceStatusView`** — the seven authored services
(`jellyfin`, `seerr`, `radarr`, `sonarr`, `prowlarr`, `bazarr`, `qbittorrent`) with their
pinned image references (media/README.md §2, e.g. `jellyfin/jellyfin:10.11.11`), loopback
ports (§9), and `runtime_state`. Because the group is AUTHORING ONLY — never executed
(media/README.md §1) — the only honest runtime state today is `not_deployed` (Pi-gated, §13);
`unknown` is reserved for post-deployment telemetry gaps. Envelope is an ASSUMPTION (§5 Q9).

**`ThrottlingStepView` / `ThrottlingPlanView`** — mirror `media/throttling.py`
`ThrottlingStep(action, detail, workload_class, priority_rank)` and `ThrottlingPlan(outcome,
steps, alternative, retry_advisable, reason_codes)`. Plans are data — displayed with §9.3
ranks; the scaffold never executes them (executor is a later task, media/README.md §6).

**`DownloadQueueItemView`** — ASSUMPTION stub (`id`, `title`, `volume_key`, `state`,
`size_bytes`); no published queue contract exists yet (qBittorrent wiring is Pi-gated,
media/README.md §6 D) — §5 Q10.

### 2.8 Storage Explorer (§7.6/§7.7)

**`FileLocationRecord`** — maps the §7.6 required display list: `display_name`, `path`,
`volume_key` (physical volume identity), `drive_friendly_name`, `fs_uuid`, `partition_uuid`,
`mount_point`, `ownership` (`application`, `user` where applicable), `size_bytes`,
`allocated_bytes`, `last_verified_at`, `active_references` (`reads`/`writes`, "where
detectable"). Source: ARCHITECTURE §7.6. Normative carry-over: physical location is answered
by volume identity, never by pathname alone (§7.6; same mount path, different device must be
detectable).

**`InventoryCoverage`** — §7.7 "Last inventory scan and reconciliation status": `last_scan_at`,
`last_reconciled_at`, `state` (`current | stale | unknown`). The file-inventory indexer is a
later task (storage/README.md §10), so the honest scaffold state is `unknown` — shown, not
hidden.

**`DependencyCategory` / `DependencyRecordView`** — draft mapping of the §7.9 dependency
registry field list ("owner, type, volume ID, path, status, last-seen time and resolution
action") over the six §7.9 categories (`active_read`, `active_write`, `stored_content`,
`application_data`, `service_reference`, `system_reference`). The §7.9 schema is a later
serialized task (storage/README.md §10) — this shape is a DRAFT, §5 Q6.

### 2.9 Alerts

**`AlertSeverity` / `AlertRecordView`** — ASSUMPTION envelope per ARCHITECTURE §12/§13 §9:
`id`, `occurred_at`, `category`, `severity` (`info | notice | warning | critical`),
`subject`, `message`, `acknowledged`, `references_volume_key`. The §12 notification list
(drive events, threshold warnings, backup staleness, eject blocked) is the semantic source;
acknowledgement is a mutation — disabled in this scaffold. §5 Q8.

## 3. Error model (ASSUMPTION envelope)

Body shape:

```json
{ "error": { "code": "<machine-readable>", "message": "<human-readable>", "details": {} } }
```

`code` vocabulary mirrors the published contract exceptions, so Phase 5 can adopt or rename
deliberately (`api/types.ts` `API_ERROR_CODES`):

| Code | Mirrors |
|---|---|
| `capacity_violation` | `storage.allocation.CapacityViolation` |
| `illegal_transition` | `storage.registry.IllegalTransition` |
| `validation_error` | `storage.registry.ValidationError` |
| `schema_error` | `storage.registry.SchemaError` |
| `unknown_volume` | `storage.registry.UnknownVolume` |
| `snapshot_error` | `monitoring.snapshot.SnapshotError` |
| `admission_policy_error` | `monitoring.policy.AdmissionPolicyError` |
| `policy_error` | `backup.policy.PolicyError` |
| `pruning_not_allowed` | `backup.policy.PruningNotAllowed` |
| `not_found`, `bad_request`, `unauthorized`, `forbidden`, `unavailable`, `internal` | transport-level (no published source) |

Client-side only: `contract_violation` — a response failed the shape guard
(`api/guards.ts`); the UI shows it as "data does not match the published shape" and never
renders a best-effort guess. Transport failures become `unavailable` (never a fake empty
result).

## 4. What the Phase 5 API task must provide per endpoint

1. `/volumes` — serialize `registry.list_volumes()` records.
2. `/volumes/{key}` — record + `allocation_summary(key)` (or nulls for non-registered) +
   latest `evaluate_thresholds` decision for the volume's usage snapshot + latest
   `verify_expected_volume` guard decision + audit events (`events(volume_id=…)`).
3. `/volumes/{key}/audit` — `registry.events(...)` with category filters.
4. `/explorer/search` — over the future indexed file inventory (§7.6 reconciliation
   required); until the indexer exists the honest coverage state is `unknown`.
5. `/admission/decisions` — decision + snapshot pairs as evaluated by
   `monitoring.evaluate_admission` (logged with reasons per the Phase 9 gate).
6. `/admission/policy` — the active `AdmissionPolicy` as configured.
7. `/alerts` — notification-center records (§12 list; §13 §9 acknowledgement).
8. `/backup/users` — `UserBackupPolicy` + per-folder status from Syncthing telemetry
   (backup/README.md §8 plan) + the approved `RetentionPolicy` if one exists.
9. `/media/status` — service inventory from the compose authoring + (post-deployment)
   health; download queue from the future executor; last `ThrottlingPlan`.
10. `/identity/roles` — `ROLE_CAPABILITIES` + `ROLE_DISPLAY_NAMES` + grant records
    (issuing/listing grants is Phase 5/auth-service scope, identity/README.md §6).

## 5. Open questions for the Phase 5 API task

| # | Question | Where flagged |
|---|---|---|
| Q1 | Auth mechanism (bearer vs session cookie), token exchange with the auth service, and which capability gates the admin UI shell itself. | §0 C7; identity/README.md §8 (Q1/Q2) |
| Q2 | Pagination/filtering for list endpoints (volumes, audit, alerts, decisions). | §0 C8 |
| Q3 | Server-sent events vs polling for alerts/admission updates; freshness contract. | §2.9 |
| Q4 | Volume detail: does the API expose a usage snapshot per volume (for `ThresholdDecisionView`) via a telemetry path, or only on-demand evaluation? | §2.2 |
| Q5 | Carry `ResourceSnapshot` beside each `Decision` (transparency) or reasons-only? The UI needs evidence quality; published `Decision` does not embed the snapshot. | §2.5 |
| Q6 | Dependency registry schema (§7.9) is a later serialized task — the UI's `DependencyRecordView` is a draft mapping to reconcile with A2's schema. | §2.8 |
| Q7 | `audit_events.details`: JSON TEXT column in the DDL — parse into a JSON object in the API (assumed) or return the raw string? | §2.3 |
| Q8 | Notification-center envelope (categories, severity scale, acknowledgement semantics) — no published contract yet. | §2.9 |
| Q9 | Media status envelope: which fields come from compose authoring vs runtime telemetry after deployment; how `not_deployed` vs `unknown` is encoded. | §2.7 |
| Q10 | Download-queue contract (qBittorrent executor is a later task; media/README.md §6 D). | §2.7 |
| Q11 | Byte-count JSON encoding: `number` is safe below 2^53 — confirm no volume > 9 PiB will ever be represented, or switch to strings. | §0 C3 |
| Q12 | Explorer search dimensions: §7.7 lists file, movie, series, folder, owner, drive — the mock matches by substring across name/path/owner/application/drive; the real API should define exact per-dimension matching (and privacy: private backup filenames must only be visible to authorized viewers, §6/§12). | §2.8 |
| Q13 | Capability checks per surface (identity/README.md §8 Q3, no subsumption): the Roles view lists per-surface capability checks as placeholders — confirm each, especially storage-inventory visibility for non-backup-admin roles (identity Q1/Q2). | Roles view |
