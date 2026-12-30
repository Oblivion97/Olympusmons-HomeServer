/**
 * Olympus Mons admin UI — contract-mirrored types.
 *
 * SPR2-A6-02: RECONCILED with the integrated read-only control-plane API
 * (SPR2-A0-01). `controlplane/README.md` §3 (route inventory) and §4
 * (CONTRACT.md reconciliation Q1–Q13) are the binding amendment source; where
 * this file disagreed with a UI draft assumption, the reconciliation won and
 * the change is noted inline. See `admin-ui/api/CONTRACT.md` for the full
 * reconciled contract document.
 *
 * Every type below mirrors a PUBLISHED contract source. The citation comment
 * above each type names the exact source (module + dataclass/DDL/README
 * section, or `controlplane/models.py` for API envelopes). Anything without a
 * published source is marked `ASSUMPTION` and listed in the README
 * contract-assumptions table — nothing is invented silently. Envelopes that
 * the integrated API deliberately does NOT serve yet (explorer/search, alerts,
 * backup/users, media/status, admission decision/policy stores) are marked
 * `DEFERRED (mock-only)` — the mock adapter still serves them for development;
 * against the live API they answer 404 `not_found`.
 *
 * Conventions mirrored from the Python contracts (all adopted per
 * controlplane/README.md §4 "Convention status"):
 * - field names are snake_case, exactly as the published dataclass fields;
 * - byte counts are integers (`number` in TS; JS cannot exceed 2^53 losslessly,
 *   all values stay well below that — adopted as JSON numbers, Q11);
 * - timestamps are ISO-8601 UTC strings exactly as stored by the registry;
 * - `null` maps Python's `Optional[...] = None` — unknown is `null`, never a
 *   fabricated default (C5).
 */

/* =========================================================================
 * Storage — registry (source: storage/registry.py `SCHEMA_DDL` v1 +
 * `VolumeRecord` dataclass; storage/README.md §4)
 * ========================================================================= */

/** Volume state machine states. Source: registry DDL `CHECK (state IN …)` and
 *  storage/README.md §4 state machine. There are no other states in the v1
 *  contract — a UI must never render an invented state. */
export type VolumeState =
  | 'unregistered'
  | 'pending'
  | 'registered'
  | 'unavailable'
  | 'eject_pending';

export const VOLUME_STATES: readonly VolumeState[] = [
  'unregistered',
  'pending',
  'registered',
  'unavailable',
  'eject_pending',
] as const;

/**
 * One registry volume row. Source: storage/registry.py `VolumeRecord` (fields
 * identical to the `volumes` DDL v1). `device_hint` is a runtime `/dev` name —
 * display-only, NEVER an identity (storage/README.md §1 invariant 1).
 */
export interface VolumeRecord {
  id: number;
  volume_key: string;
  fs_uuid: string | null;
  partition_uuid: string | null;
  serial: string | null;
  wwn: string | null;
  fstype: string | null;
  label: string | null;
  friendly_name: string | null;
  mount_point: string | null;
  /** `null` = unknown capacity — refuses all budget writes (DDL comment). */
  capacity_bytes: number | null;
  reserved_bytes: number;
  state: VolumeState;
  device_hint: string | null;
  /** ISO-8601 UTC (DDL comment). */
  created_at: string;
  updated_at: string;
  last_seen_at: string | null;
}

/**
 * Legal state-machine transitions. Source: storage/registry.py `TRANSITIONS`
 * (verbatim, 9 entries). Any other (state, action) combination raises
 * `IllegalTransition` — the UI may only ever display these arrows.
 */
export type VolumeTransitionAction =
  | 'request_registration'
  | 'approve'
  | 'reject'
  | 'mark_unavailable'
  | 'mark_reavailable'
  | 'request_eject'
  | 'cancel_eject'
  | 'complete_eject_deregister';

export interface VolumeTransition {
  from: VolumeState;
  action: VolumeTransitionAction;
  to: VolumeState;
}

export const VOLUME_TRANSITIONS: readonly VolumeTransition[] = [
  { from: 'unregistered', action: 'request_registration', to: 'pending' },
  { from: 'pending', action: 'approve', to: 'registered' },
  { from: 'pending', action: 'reject', to: 'unregistered' },
  { from: 'registered', action: 'mark_unavailable', to: 'unavailable' },
  { from: 'unavailable', action: 'mark_reavailable', to: 'registered' },
  { from: 'registered', action: 'request_eject', to: 'eject_pending' },
  { from: 'eject_pending', action: 'cancel_eject', to: 'registered' },
  { from: 'eject_pending', action: 'mark_unavailable', to: 'unavailable' },
  { from: 'eject_pending', action: 'complete_eject_deregister', to: 'unregistered' },
] as const;

/* =========================================================================
 * Storage — allocation model (source: storage/allocation.py `AllocationSummary`;
 * storage/README.md §5)
 * ========================================================================= */

/** v1 budget domains. Source: allocations DDL `CHECK (domain IN ('media','backup'))`.
 *  Unallocated is DERIVED, never stored (storage/README.md §5). */
export type AllocationDomain = 'media' | 'backup';

/**
 * Immutable allocation summary. Source: storage/allocation.py
 * `AllocationSummary` — field names copied verbatim.
 * Invariant: `total_budget + reserved_bytes ≤ capacity_bytes` and
 * `unallocated_bytes = usable_bytes − total_budget` (§5, §7.3).
 */
export interface AllocationSummary {
  capacity_bytes: number;
  reserved_bytes: number;
  media_budget: number;
  backup_budget: number;
  total_budget: number;
  usable_bytes: number;
  unallocated_bytes: number;
}

/* =========================================================================
 * Storage — threshold engine (source: storage/thresholds.py `ThresholdLevel`,
 * `ThresholdBehaviors`, `ThresholdDecision`, `_BEHAVIORS_BY_LEVEL`; ARCH §7.4)
 * ========================================================================= */

/** Threshold levels, in increasing severity. Source: thresholds.py
 *  `ThresholdLevel`; ARCHITECTURE §7.4 table (70/80/85/90/95 % defaults). */
export type ThresholdLevel =
  | 'ok'
  | 'notice'
  | 'warning'
  | 'critical'
  | 'protection'
  | 'emergency';

export const THRESHOLD_LEVELS: readonly ThresholdLevel[] = [
  'ok',
  'notice',
  'warning',
  'critical',
  'protection',
  'emergency',
] as const;

/**
 * Required §7.4 behaviors per level. Source: thresholds.py
 * `ThresholdBehaviors` (field names verbatim). `allow_existing_streams` is
 * ALWAYS true — a threshold never interrupts a running read-only stream, and
 * no behavior ever deletes backup data (storage/README.md §6).
 */
export interface ThresholdBehaviors {
  show_capacity_trend: boolean;
  notify_admins: boolean;
  forecast_exhaustion: boolean;
  require_reserve_check: boolean;
  pause_new_downloads: boolean;
  block_new_allocations: boolean;
  stop_nonessential_writes: boolean;
  protect_headroom: boolean;
  allow_existing_streams: boolean;
}

/**
 * The exact level→behaviors matrix of thresholds.py `_BEHAVIORS_BY_LEVEL`,
 * mirrored verbatim so the UI can explain what the engine requires.
 */
export const THRESHOLD_BEHAVIORS_BY_LEVEL: Record<ThresholdLevel, ThresholdBehaviors> = {
  ok: {
    show_capacity_trend: false,
    notify_admins: false,
    forecast_exhaustion: false,
    require_reserve_check: false,
    pause_new_downloads: false,
    block_new_allocations: false,
    stop_nonessential_writes: false,
    protect_headroom: false,
    allow_existing_streams: true,
  },
  notice: {
    show_capacity_trend: true,
    notify_admins: false,
    forecast_exhaustion: false,
    require_reserve_check: false,
    pause_new_downloads: false,
    block_new_allocations: false,
    stop_nonessential_writes: false,
    protect_headroom: false,
    allow_existing_streams: true,
  },
  warning: {
    show_capacity_trend: true,
    notify_admins: true,
    forecast_exhaustion: true,
    require_reserve_check: false,
    pause_new_downloads: false,
    block_new_allocations: false,
    stop_nonessential_writes: false,
    protect_headroom: false,
    allow_existing_streams: true,
  },
  critical: {
    show_capacity_trend: true,
    notify_admins: true,
    forecast_exhaustion: true,
    require_reserve_check: true,
    pause_new_downloads: false,
    block_new_allocations: false,
    stop_nonessential_writes: false,
    protect_headroom: false,
    allow_existing_streams: true,
  },
  protection: {
    show_capacity_trend: true,
    notify_admins: true,
    forecast_exhaustion: true,
    require_reserve_check: true,
    pause_new_downloads: true,
    block_new_allocations: true,
    stop_nonessential_writes: false,
    protect_headroom: false,
    allow_existing_streams: true,
  },
  emergency: {
    show_capacity_trend: true,
    notify_admins: true,
    forecast_exhaustion: true,
    require_reserve_check: true,
    pause_new_downloads: true,
    block_new_allocations: true,
    stop_nonessential_writes: true,
    protect_headroom: true,
    allow_existing_streams: true,
  },
};

/** Default per-volume thresholds (storage/README.md §6 / ARCHITECTURE §7.4). */
export const DEFAULT_THRESHOLD_PERCENTS = {
  notice: 70,
  warning: 80,
  critical: 85,
  protection: 90,
  emergency: 95,
} as const;

/**
 * Threshold decision as the engine returns it. Source: thresholds.py
 * `ThresholdDecision` (fields verbatim; `as_dict()` is the JSON surface the
 * Phase 5 API is expected to expose per storage/README.md §7 "Contract for
 * Phase 5").
 */
export interface ThresholdDecisionView {
  level: ThresholdLevel;
  byte_level: ThresholdLevel;
  /** Inodes may be unmeasurable → null (UsageSnapshot optional fields). */
  inode_level: ThresholdLevel | null;
  byte_usage_ratio: number;
  inode_usage_ratio: number | null;
  behaviors: ThresholdBehaviors;
  read_only: boolean;
  note: string;
}

/**
 * Inputs of the threshold evaluation. Source: thresholds.py `UsageSnapshot`.
 */
export interface UsageSnapshotView {
  used_bytes: number;
  capacity_bytes: number;
  used_inodes: number | null;
  total_inodes: number | null;
  read_only: boolean;
}

/* =========================================================================
 * Storage — mount-safety guard (source: storage/mount_guard.py
 * `MountSafetyDecision`; storage/README.md §7)
 * ========================================================================= */

/** Guard decision reasons — only `ok` allows a write. Source: mount_guard.py
 *  `MountSafetyDecision.reason` comment; storage/README.md §7. */
export type MountSafetyReason =
  | 'ok'
  | 'mount_absent'
  | 'identity_mismatch'
  | 'identity_unknown'
  | 'probe_unavailable';

/**
 * Mount-safety decision (frozen dataclass → JSON). Source: mount_guard.py
 * `MountSafetyDecision`. Fail-closed: anything ≠ `ok` refuses the write and
 * must be surfaced to the admin verbatim (never hidden, A6 role rule).
 */
export interface MountSafetyDecisionView {
  allowed: boolean;
  reason: MountSafetyReason;
  detail: string;
  expected_key: string | null;
  observed_fs_uuid: string | null;
  observed_partuuid: string | null;
}

/* =========================================================================
 * Storage — discovery (source: storage/discovery.py `VolumeClass`,
 * `DiscoveredVolume`, `ScanClassification`; storage/README.md §3)
 * ========================================================================= */

/** Scan classification kinds. Source: discovery.py `VolumeClass` (lowercase
 *  values per VolumeClass(str, Enum) values used in README §3 table). */
export type ScanKind = 'new' | 'known' | 'duplicate' | 'unknown';

/** Stable-identity record. Source: storage/identity.py `VolumeIdentity`. */
export interface VolumeIdentityView {
  fs_uuid: string | null;
  partition_uuid: string | null;
  serial: string | null;
  wwn: string | null;
  fstype: string | null;
  label: string | null;
  device_hint: string | null;
}

/** Discovery scan volume candidate. Source: discovery.py `DiscoveredVolume`. */
export interface DiscoveredVolumeView {
  identity: VolumeIdentityView;
  device_path: string;
  size_bytes: number | null;
  fstype: string | null;
  label: string | null;
  mount_points: string[];
  mounts_root: boolean;
  mount_observed: boolean;
  source: 'lsblk' | 'blkid' | string;
}

/** One classified scan result. Source: discovery.py `ScanClassification`. */
export interface ScanClassificationView {
  volume: DiscoveredVolumeView;
  kind: ScanKind;
  stable_key: string | null;
  existing_volume_id: number | null;
  duplicate_occurrences: number;
  note: string;
}

/* =========================================================================
 * Storage — audit events (source: both registry DDLs; controlplane/models.py
 * VolumeRegistryAuditEventModel / DependencyRegistryAuditEventModel;
 * controlplane/README.md §4 audit-category amendment + Q7)
 * ========================================================================= */

/**
 * RECONCILED (audit-category amendment): `category` is free-form TEXT in both
 * DDLs, and the published registries also write `eject` (eject coordinator)
 * and `dependency` (dependency registry) beyond the DDL comment's original
 * `discovery | lifecycle | allocation | custom`. The API serves it as a plain
 * string and the UI treats unknown categories as DISPLAYABLE DATA, never as
 * contract violations. (The old closed `AuditCategory` union was a stale UI
 * assumption — reconciliation won.)
 */
export type AuditCategory = string;

/**
 * Audit events from the two registries share all fields except the volume
 * reference: the volume registry's DDL carries `volume_id`, the dependency
 * registry's carries `volume_key`. `source` discriminates the two (the
 * merged `/api/v1/audit` surface needs the provenance).
 */
export interface VolumeRegistryAuditEvent {
  source: 'volume_registry';
  id: number;
  occurred_at: string;
  actor: string;
  category: AuditCategory;
  volume_id: number | null;
  event: string;
  /** Parsed JSON object (reconciliation Q7: adopted — registries parse the TEXT column via json.loads). */
  details: Record<string, unknown>;
}

export interface DependencyRegistryAuditEvent {
  source: 'dependency_registry';
  id: number;
  occurred_at: string;
  actor: string;
  category: AuditCategory;
  volume_key: string | null;
  event: string;
  details: Record<string, unknown>;
}

export type AuditEvent = VolumeRegistryAuditEvent | DependencyRegistryAuditEvent;

/* =========================================================================
 * Identity — roles, capabilities, grants (source: identity/model.py,
 * identity/grants.py; identity/README.md §3–§6)
 * ========================================================================= */

/** The six §6 roles. Source: identity/model.py `Role` (ids verbatim). */
export type RoleId =
  | 'platform_administrator'
  | 'media_administrator'
  | 'backup_administrator'
  | 'general_media_user'
  | 'general_backup_user'
  | 'read_only_operator';

/** Closed role-id membership list (guard input; LOW-2: role ids are now
 *  validated, not cast). Source: identity/model.py `Role`. */
export const ROLE_IDS: readonly RoleId[] = [
  'platform_administrator',
  'media_administrator',
  'backup_administrator',
  'general_media_user',
  'general_backup_user',
  'read_only_operator',
] as const;

/** Only two domains exist. Source: identity/model.py `Domain`; a host/platform
 *  domain does not exist in §6 (identity/README.md §8 Q1). */
export type DomainId = 'media' | 'backup';

/**
 * Media-domain capability ids — the exact transcription of the §6 media
 * permission table (identity/README.md §4.1; identity/model.py
 * CAPABILITY_CELLS). No subsumption between full and limited variants (Q3).
 */
export const MEDIA_CAPABILITIES: readonly string[] = [
  'browse_permitted_library',
  'stream',
  'personal_watch_history_and_continue_watching',
  'submit_movie_series_request',
  'approve_requests',
  'manage_download_queue',
  'change_quality_profiles',
  'delete_or_move_library_files',
  'manage_media_users',
  'view_system_resource_details',
  'view_limited_system_status',
] as const;

/**
 * Backup-domain capability ids — the exact transcription of the §6 backup
 * permission table (identity/README.md §4.2). The two cross-user capabilities
 * are held by NO role — explicit audited grant only (§4.2, §6 of README).
 */
export const BACKUP_CAPABILITIES: readonly string[] = [
  'view_own_files',
  'upload_sync_own_files',
  'restore_own_files',
  'access_another_users_files',
  'manage_quotas_and_retention',
  'configure_backup_jobs',
  'configure_own_device_backup_settings',
  'delete_another_users_data',
  'view_physical_drive_inventory',
  'manage_shared_folders',
  'access_assigned_shared_folders',
] as const;

/** Capabilities that no role carries — reachable only via explicit grants.
 *  Source: identity/model.py `CROSS_USER_BACKUP_CAPABILITIES`. */
export const CROSS_USER_GRANT_CAPABILITIES: readonly string[] = [
  'access_another_users_files',
  'delete_another_users_data',
] as const;

/**
 * Explicit auditable grant for cross-user backup access. Source:
 * identity/grants.py `BackupAccessGrant` (fields verbatim). Ordinary,
 * non-secret data. A revoked grant remains well-formed but is inert (L-1).
 */
export interface BackupAccessGrantView {
  grant_id: string;
  subject_user: string;
  data_owner_user: string;
  capabilities: string[];
  issued_by: string;
  issued_at: string;
  reason: string;
  revoked: boolean;
}

/**
 * Role row for UI gating. Source: controlplane/models.py `RoleModel` (the API
 * shape; RECONCILED — the field is `role_id`, and the API serves the per-role
 * capability sets SORTED). `identity/model.py ROLE_CAPABILITIES` +
 * `ROLE_DISPLAY_NAMES` remain the semantic source (capabilities are the exact
 * per-role sets, union over held roles per domain; roles never inherit, §5 of
 * identity README).
 */
export interface RoleView {
  role_id: RoleId;
  display_name: string;
  media_capabilities: string[];
  backup_capabilities: string[];
}

/**
 * One verbatim §6 permission-table cell. Source: identity/model.py
 * `MatrixCell` via controlplane/models.py `CapabilityCellModel` (served by
 * `GET /api/v1/identity/capabilities`, table order preserved — reconciliation
 * Q13 "answered (data served)": the UI can gate each surface against exact
 * capability ids). `row`/`column`/`cell` are verbatim §6 table text;
 * `capability` is null for plain "No" cells.
 */
export interface CapabilityCellView {
  domain: DomainId;
  row: string;
  column: string;
  cell: string;
  capability: string | null;
  granted_roles: RoleId[];
  requires_explicit_grant: boolean;
  note: string | null;
}

/* =========================================================================
 * Monitoring — admission decisions (source: monitoring/decision.py,
 * monitoring/policy.py, monitoring/readings.py, monitoring/snapshot.py;
 * monitoring/README.md)
 * ========================================================================= */

/** §9.1 outcomes — closed three-member enum. Source: decision.py
 *  `AdmissionOutcome`. There is no `terminate_existing` outcome anywhere. */
export type AdmissionOutcome = 'allow' | 'allow_with_warning' | 'temporarily_reject';

export const ADMISSION_OUTCOMES: readonly AdmissionOutcome[] = [
  'allow',
  'allow_with_warning',
  'temporarily_reject',
] as const;

/** §9.2 response steps, in the section's exact order. Source: decision.py
 *  `ProtectionAction` + `PROTECTION_ACTION_ORDER`. */
export type ProtectionAction =
  | 'preserve_active_streams'
  | 'throttle_pause_background_downloads'
  | 'defer_library_and_maintenance'
  | 'throttle_non_critical_backup'
  | 'reject_new_streams'
  | 'notify_admin_sustained_pressure';

export const PROTECTION_ACTION_ORDER: readonly ProtectionAction[] = [
  'preserve_active_streams',
  'throttle_pause_background_downloads',
  'defer_library_and_maintenance',
  'throttle_non_critical_backup',
  'reject_new_streams',
  'notify_admin_sustained_pressure',
] as const;

/** Alternative option kinds. Source: decision.py `AlternativeKind`. */
export type AlternativeKind = 'direct_play' | 'lower_bitrate';

/**
 * Machine-readable admission reason. Source: decision.py `Reason`
 * (code, detail, subject). Codes come from the stable vocabulary in
 * monitoring/README.md ("Reason-code vocabulary (stable)") — mirrored in
 * `ADMISSION_REASON_CODES` below.
 */
export interface AdmissionReasonView {
  code: string;
  detail: string;
  subject: string | null;
}

/** Source: decision.py `AlternativeOption` (fields verbatim). */
export interface AlternativeOptionView {
  kind: AlternativeKind;
  detail: string;
  max_bitrate_kbps: number | null;
}

/**
 * Admission decision. Source: decision.py `Decision` (fields verbatim).
 * `recommended_actions` always follows `PROTECTION_ACTION_ORDER` as a
 * subsequence (validated by the engine); existing streams are never
 * terminated.
 */
export interface AdmissionDecisionView {
  outcome: AdmissionOutcome;
  reasons: AdmissionReasonView[];
  recommended_actions: ProtectionAction[];
  alternative: AlternativeOptionView | null;
  retry_advisable: boolean;
}

/**
 * The stable reason-code vocabulary. Source: monitoring/README.md
 * "Reason-code vocabulary (stable)" — mirrored verbatim (30 codes).
 */
export const ADMISSION_REASON_CODES: readonly string[] = [
  'within_envelope',
  'policy_defaults_require_benchmark_evidence',
  'stream_cap_reached',
  'total_stream_cap_reached',
  'transcode_not_permitted_by_policy',
  'transcode_cap_reached',
  'transcode_4k_not_planned',
  'software_transcode_discouraged',
  'direct_play_4k_conditional',
  'cpu_load_high',
  'cpu_load_critical',
  'cpu_trend_rising',
  'memory_pressure_high',
  'memory_pressure_critical',
  'temperature_high',
  'temperature_critical',
  'thermal_throttling_active',
  'network_bandwidth_insufficient',
  'network_reserve_below_floor',
  'disk_read_latency_high',
  'disk_read_latency_critical',
  'disk_queue_depth_high',
  'disk_queue_depth_critical',
  'metric_unknown',
  'metric_degraded',
  'snapshot_inconsistent_direct_play',
  'active_streams_reported',
  'background_workload_active',
  'backup_throttling_forbidden_by_policy',
  'sustained_pressure_reported',
] as const;

/** The eight §9.3 workload classes. Source: policy.py `WorkloadClass`
 *  (values verbatim). */
export type WorkloadClass =
  | 'host_storage_safety'
  | 'existing_playback'
  | 'critical_backup'
  | 'new_playback_admission'
  | 'normal_backup'
  | 'media_downloads'
  | 'seeding'
  | 'maintenance';

/** §9.3 default priority order (1 = most protected). Source: policy.py
 *  `DEFAULT_WORKLOAD_PRIORITY_ORDER` (README: host/storage safety > existing
 *  playback > critical backup > new playback > normal backup > media
 *  downloads > seeding > maintenance). */
export const DEFAULT_WORKLOAD_PRIORITY_ORDER: readonly WorkloadClass[] = [
  'host_storage_safety',
  'existing_playback',
  'critical_backup',
  'new_playback_admission',
  'normal_backup',
  'media_downloads',
  'seeding',
  'maintenance',
] as const;

/** Evidence status of one metric reading. Source: readings.py `MetricStatus`
 *  (ok / degraded / unknown; unknown readings never carry a value). */
export type MetricStatus = 'ok' | 'degraded' | 'unknown';

/** Source: readings.py `Reading` — status + optional value. */
export interface ReadingView {
  status: MetricStatus;
  value: number | null;
}

/** §9.3 priority order is policy data and MUST round-trip as a sequence
 *  (SPR1-A8-06 LOW-1 — never a set). */
export type UnknownInputsAction = 'allow_with_warning' | 'temporarily_reject';

/**
 * Admission policy as configured. Source: policy.py `AdmissionPolicy`
 * (fields verbatim; defaults = §9.4 conservative profile). While
 * `requires_benchmark_evidence` is true the caps above the conservative
 * baseline are mechanically unavailable (§9.4/§9.5 gate).
 */
export interface AdmissionPolicyView {
  max_concurrent_direct_play_streams: number;
  max_concurrent_transcode_streams: number;
  max_total_streams: number;
  requires_benchmark_evidence: boolean;
  cpu_percent_warning: number;
  cpu_percent_reject: number;
  cpu_trend_rising_escalates_warning: boolean;
  memory_percent_warning: number;
  memory_percent_reject: number;
  max_temperature_c_warning: number;
  max_temperature_c_reject: number;
  disk_read_latency_ms_warning: number;
  disk_read_latency_ms_reject: number;
  disk_queue_depth_warning: number;
  disk_queue_depth_reject: number;
  network_reserve_kbps: number | null;
  unknown_inputs_action: UnknownInputsAction;
}

/** One active stream. Source: snapshot.py `ActiveStream`. */
export interface ActiveStreamView {
  bitrate_kbps: number | null;
  is_direct_play: boolean;
  label: string;
}

/** One background workload. Source: snapshot.py `BackgroundWorkload`. */
export interface BackgroundWorkloadView {
  kind: WorkloadClass;
  label: string;
}

/**
 * The telemetry snapshot behind a decision. Source: snapshot.py
 * `ResourceSnapshot` (fields verbatim). NOTE: the published `Decision`
 * dataclass does NOT embed the snapshot; carrying it next to the decision in
 * the admin API is an ASSUMPTION so the UI can show which metrics were
 * unknown/degraded (fail-closed honesty) — CONTRACT.md §5 Q5.
 */
export interface ResourceSnapshotView {
  cpu_percent: ReadingView;
  cpu_load_trend: 'falling' | 'stable' | 'rising' | 'unknown';
  memory_percent: ReadingView;
  temperature_c: ReadingView;
  thermal_throttling: ReadingView;
  network_available_kbps: ReadingView;
  disk_read_latency_ms: ReadingView;
  disk_queue_depth: ReadingView;
  active_streams: ActiveStreamView[];
  requested_bitrate_kbps: number | null;
  requires_transcode: boolean;
  direct_play_possible: boolean | null;
  lower_bitrate_available: boolean;
  media_is_4k: boolean | null;
  background_workloads: BackgroundWorkloadView[];
  backup_throttling_permitted: boolean | null;
  pressure_sustained: boolean;
}

/* =========================================================================
 * Backup — policies and status (source: backup/policy.py; backup/README.md)
 * ========================================================================= */

/** Syncthing versioning strategies; `''` = disabled (refused for backup
 *  folders). Source: policy.py `VERSIONING_*` constants. */
export type VersioningType = 'trashcan' | 'simple' | 'staggered' | 'external' | '';

/** Server-side folder types. Source: policy.py `FOLDER_TYPE_*` constants. */
export type ServerFolderType = 'send_receive' | 'send_only' | 'receive_only';

/** Device classes. Source: policy.py `DEVICE_CLASS_PHONE` / `_PC`. */
export type FolderDeviceClass = 'phone' | 'pc';

/**
 * Per-folder versioning configuration. Source: policy.py
 * `VersioningStrategy` (fields verbatim). `cleanout_days = 0` and
 * `max_age_days = 0` mean "keep forever" — the fail-closed defaults.
 */
export interface VersioningStrategyView {
  versioning_type: VersioningType;
  cleanout_days: number;
  keep_versions: number | null;
  max_age_days: number;
  versions_path: string;
  cleanup_interval_s: number;
  external_command: string;
}

/**
 * One per-user sync-folder policy. Source: policy.py `FolderPolicy`
 * (fields verbatim). Server folders are receive-only (deletion protection).
 */
export interface FolderPolicyView {
  name: string;
  device_class: FolderDeviceClass;
  rel_path: string;
  server_folder_type: ServerFolderType;
  versioning: VersioningStrategyView;
  bidirectional_deletion_opt_in: boolean;
}

/**
 * Per-user backup policy. Source: policy.py `UserBackupPolicy` (fields
 * verbatim); a user without one is simply not provisioned.
 */
export interface UserBackupPolicyView {
  username: string;
  quota_bytes: number;
  folders: FolderPolicyView[];
}

/**
 * Retention policy with mandatory approval attribution. Source: policy.py
 * `RetentionPolicy` — a policy cannot exist without `approved_by`, `approved_at`
 * and `reason`; no retention policy ⇒ no prune action is representable.
 * Planned prune actions are R3, owner-gated — display-only here.
 */
export interface RetentionPolicyView {
  approved_by: string;
  approved_at: string;
  reason: string;
  keep_last_versions: number;
  max_age_days: number | null;
}

/**
 * Per-user backup status for the admin view. ASSUMPTION: the stale/fresh
 * definition follows the plan in backup/README.md §8 (fresh = device completed
 * a scan+sync cycle within the expected interval × slack; stale never triggers
 * automatic action — alerts only). No published API shape exists yet.
 */
export interface BackupUserStatusView {
  username: string;
  quota_bytes: number;
  /** null = usage not measured yet (must display as unknown, never 0). */
  used_bytes: number | null;
  state: 'fresh' | 'stale' | 'unknown';
  last_sync_at: string | null;
  folders: FolderPolicyView[];
}

/* =========================================================================
 * Media — service group status (source: media/README.md; media/throttling.py)
 * ========================================================================= */

/** The seven authored media services. Source: media/README.md §1/§2. */
export type MediaServiceName =
  | 'jellyfin'
  | 'seerr'
  | 'radarr'
  | 'sonarr'
  | 'prowlarr'
  | 'bazarr'
  | 'qbittorrent';

/** Closed service-name membership list (guard input; LOW-2: service names are
 *  now validated, not cast). Source: media/README.md §1/§2. */
export const MEDIA_SERVICE_NAMES: readonly MediaServiceName[] = [
  'jellyfin',
  'seerr',
  'radarr',
  'sonarr',
  'prowlarr',
  'bazarr',
  'qbittorrent',
] as const;

/**
 * Media service status row. ASSUMPTION envelope: media/README.md §1 says the
 * group is "AUTHORING ONLY — never executed", so the only honest runtime state
 * the scaffold can show today is `not_deployed` (Pi-gated, media/README.md
 * §13). Image strings mirror the authored pins (repo:tag, media/README.md §2).
 */
export interface MediaServiceStatusView {
  service: MediaServiceName;
  image: string;
  ports: string[];
  runtime_state: 'not_deployed' | 'unknown';
}

/**
 * One throttling-plan step. Source: media/throttling.py `ThrottlingStep`
 * (fields verbatim; priority_rank is the 1-based §9.3 rank, 1 = most
 * protected). Plans are data — never executed in this scaffold.
 */
export interface ThrottlingStepView {
  action: string;
  detail: string;
  workload_class: WorkloadClass | null;
  priority_rank: number | null;
}

/** Source: media/throttling.py `ThrottlingPlan` (fields verbatim). */
export interface ThrottlingPlanView {
  outcome: AdmissionOutcome;
  steps: ThrottlingStepView[];
  alternative: AlternativeOptionView | null;
  retry_advisable: boolean;
  reason_codes: string[];
}

/**
 * Download-queue item. ASSUMPTION: no published queue contract exists yet
 * (qBittorrent wiring is Pi-gated; media/README.md §6 D). Shape kept minimal
 * and flagged for the Phase 5 API task.
 */
export interface DownloadQueueItemView {
  id: string;
  title: string;
  volume_key: string | null;
  state: 'staging' | 'completed' | 'paused' | 'unknown';
  size_bytes: number | null;
}

/* =========================================================================
 * Storage Explorer — file-to-drive inventory (source:
 * docs/OLYMPUS_MONs_ARCHITECTURE.md §7.6, §7.7; storage/README.md §10)
 * ========================================================================= */

/** §7.9 dependency categories. Source: storage/dependencies.py
 *  `DEPENDENCY_CATEGORIES` (six, crosscheck-enforced server-side). */
export type DependencyCategory =
  | 'active_read'
  | 'active_write'
  | 'stored_content'
  | 'application_data'
  | 'service_reference'
  | 'system_reference';

export const DEPENDENCY_CATEGORIES: readonly DependencyCategory[] = [
  'active_read',
  'active_write',
  'stored_content',
  'application_data',
  'service_reference',
  'system_reference',
] as const;

/** Dependency freshness. Source: storage/dependencies.py
 *  `DEPENDENCY_STATUSES` (`ok | stale | unknown`). */
export type DependencyStatus = 'ok' | 'stale' | 'unknown';

export const DEPENDENCY_STATUSES: readonly DependencyStatus[] = [
  'ok',
  'stale',
  'unknown',
] as const;

/**
 * One dependency record — RECONCILED (Q6 answered: the §7.9 registry shipped
 * in SPR2-A2-01, so the UI DRAFT mapping is replaced by the real
 * `DependencyRecord.to_dict()` shape, served verbatim by
 * `GET /api/v1/volumes/{key}/dependencies`): ids (`dependency_id`), `last_seen`
 * (not `last_seen_at`), `resolution_action`, `resolved_at` and the record
 * timestamps are the fields the draft lacked. Natural key:
 * `(volume_key, category, owner, path)` in the dedicated dependency DB.
 * Source: storage/dependencies.py `DependencyRecord` via
 * controlplane/models.py `DependencyRecordModel`.
 */
export interface DependencyRecordView {
  dependency_id: number | null;
  volume_key: string;
  category: DependencyCategory;
  owner: string;
  path: string | null;
  status: DependencyStatus;
  /** ISO-8601 UTC. NOTE the reconciled field name: `last_seen` (no `_at`). */
  last_seen: string;
  resolution_action: string | null;
  resolved_at: string | null;
  created_at: string | null;
  updated_at: string | null;
}

/** Active read/write references "where detectable" (§7.6). */
export interface ActiveReferencesView {
  reads: number;
  writes: number;
}

/** Application/library ownership and user ownership where applicable (§7.6). */
export interface FileOwnershipView {
  application: string | null;
  user: string | null;
}

/* =========================================================================
 * Storage Explorer — the §7.6/§7.7 file-to-drive inventory
 * (RECONCILED with the integrated SPR2-A0-06 API: controlplane/models.py
 * FileRecordModel / VolumeInfoModel / VolumeClaimModel / LocateResultModel /
 * ExplorerSearchResponse / ExplorerFileListResponse / ScanVerdictModel /
 * ReconciliationSummaryModel / ExplorerReconciliationResponse; semantics:
 * storage/inventory.py §11. SPR2-A6-05-r1 — the A8-11 §5.2 reconciliation:
 * the UI adapts to the API; the §11 SEMANTIC pins are unchanged.)
 * ========================================================================= */

/** §7.7 file category. Source: file-inventory DDL `CHECK (category IN …)`. */
export type FileCategory = 'media' | 'backup' | 'system';

/**
 * One file row of the §7.6/§7.7 file inventory. Mirrors the integrated
 * `storage/inventory.py FileRecord` via `controlplane/models.py
 * FileRecordModel`: identity evidence (`fs_uuid_seen_at_scan` — REQUIRED by
 * the store: a scan that could not observe the filesystem UUID carries no
 * identity evidence), absolute POSIX `path`, `category`
 * (`media | backup | system` — the §7.7 filters and nothing else), `owner`
 * (application/library ownership), optional opaque `content_hash`
 * (recommended `sha256:<hex>`; the UI displays it verbatim, never parses).
 * `file_id`/`created_at`/`updated_at` are nullable (bookkeeping fields the
 * API serves as honest nulls before a row is persisted). Drive names,
 * friendly names, mount points are NOT stored in the inventory — the API
 * resolves them by `volume_key` through the volume registry at read time.
 * NOTE §7.6 (the gate): physical location is answered by the identity
 * verdict, never by a pathname alone.
 */
export interface FileRecordView {
  file_id: number | null;
  volume_key: string;
  /** Identity evidence at scan time (normalized compare is server-side). */
  fs_uuid_seen_at_scan: string;
  /** Absolute POSIX path. */
  path: string;
  size_bytes: number;
  /** tz-aware ISO-8601 observation. */
  mtime: string;
  /** Optional opaque checksum (e.g. `sha256:<hex>`); null = unverified. */
  content_hash: string | null;
  category: FileCategory;
  owner: string;
  last_verified: string;
  created_at: string | null;
  updated_at: string | null;
}

/** One volume identity claiming a path (identity_mismatch diagnostics).
 *  Source: storage/inventory.py `VolumeClaim.to_dict()` via
 *  `VolumeClaimModel`. */
export interface VolumeClaimView {
  volume_key: string;
  fs_uuid_seen_at_scan: string;
}

/**
 * The §7.6 physical-drive display fields, resolved from the volume registry
 * by `volume_key` (single source of truth — the inventory stores no names).
 * Every field is `null` when the registry does not know it; an unknown
 * volume key serves `volume: null` honestly (C5). Source:
 * `controlplane/models.py VolumeInfoModel`.
 */
export interface VolumeInfoView {
  volume_key: string;
  friendly_name: string | null;
  mount_point: string | null;
  fs_uuid: string | null;
  state: string | null;
}

/**
 * The §7.6/§11 identity verdict of a file-to-drive lookup — served VERBATIM
 * by the API (all four kinds; the reconciliation: the UI union now INCLUDES
 * `not_found` and renders it as the honest non-answer, not an error).
 * Source: `storage/inventory.py LocateResult.kind` via
 * `controlplane/models.py LocateResultModel`.
 *
 * The GATE (§7.6/§11, probed against the integrated API): ONLY `ok` carries
 * `volume_key` + `record` + a `volume` naming the ANSWER. Every refusal has
 * `volume_key: null` — a drive is never named as the answer — while the
 * model DOES serve, for refusals, the claim data as EVIDENCE: a
 * single-claimant mismatch/unknown carries the claiming `record` (never
 * privileged as the answer), a contested (multi-claimant) mismatch carries
 * NO record, and `volume` (when non-null) is the EXPECTED identity's display
 * info which the UI labels as such.
 * - `ok` — single claimant, expected-identity verification PASSED (the
 *   claiming row's volume_key equals the expected key AND its
 *   `fs_uuid_seen_at_scan` matches the expected filesystem UUID, normalized).
 *   `reason: identity_verified`; `contenders` carries the verified claim as
 *   identity evidence.
 * - `not_found` — no inventory row for the path
 *   (`reason: no_inventory_row_for_path`); the honest non-answer.
 * - `identity_mismatch` — the path is claimed by a different volume than
 *   expected (`path_belongs_to_different_volume`), the observed fs UUID
 *   differs (disk swapped/recreated — `fs_uuid_mismatch_vs_expected`), or
 *   the path is contested (`path_claimed_by_multiple_volumes`, 2+ distinct
 *   identities — the §8 case). `contenders` names every claimant; a
 *   single-claimant result also carries the claiming `record` as evidence.
 *   Detection is sticky until an explicit `remove_volume`.
 * - `identity_unknown` — the expectation carries no fs UUID, so the scan
 *   evidence cannot be verified; refused, fail closed
 *   (`expected_identity_has_no_fs_uuid`). The single claim's `record` rides
 *   as evidence; `volume`, when non-null, is the EXPECTED identity's info.
 */
export type LocateKind = 'ok' | 'not_found' | 'identity_mismatch' | 'identity_unknown';

/** The §11 locate result, nested under the search envelope (probed against
 *  the integrated API — controlplane/app.py + storage/inventory.py). */
export interface LocateResultView {
  kind: LocateKind;
  path: string;
  /** Stable machine-readable cause, served VERBATIM
   *  (`identity_verified`, `no_inventory_row_for_path`,
   *  `path_claimed_by_multiple_volumes`, `expected_identity_has_no_fs_uuid`,
   *  `path_belongs_to_different_volume`, `fs_uuid_mismatch_vs_expected`) —
   *  rendered as-is. */
  reason: string | null;
  /** The verified row (ok — the ANSWER) or, for a single-claimant refusal,
   *  the claiming row as EVIDENCE (never the answer: `volume_key` stays
   *  null). Null for not_found and for contested (multi-claimant) results —
   *  one claim is never privileged. */
  record: FileRecordView | null;
  /** The answered volume — non-null ONLY for `kind: ok` (§7.6 gate). */
  volume_key: string | null;
  /** The registry-resolved expectation (non-null for every kind — the API
   *  refuses unresolved expectations with 404 `unknown_volume`). */
  expected_volume_key: string | null;
  /** Claiming identities (§11: every claimant named, never a guess). For
   *  `ok` this is the single VERIFIED claim (identity evidence). */
  contenders: VolumeClaimView[];
  /** Registry-resolved display info: for ok, THE ANSWER; for the other
   *  kinds, the EXPECTED identity's info (labeled as expectation by the
   *  UI); null when the registry does not know the key. */
  volume: VolumeInfoView | null;
}

/**
 * `GET /api/v1/explorer/search?path=…` — the file-to-drive answer envelope
 * (RECONCILED: `query_path` at the envelope; the locate result nested under
 * `result`). Source: `controlplane/models.py ExplorerSearchResponse`.
 */
export interface ExplorerSearchResponseView {
  generated_at: string;
  query_path: string;
  result: LocateResultView;
}

/**
 * `GET /api/v1/explorer/volume/{volume_key}/files` — the §7.7 per-volume
 * inventory view, with the registry-resolved display fields. RECONCILED:
 * `volume` is the nested `VolumeInfoView` and is `null` when the key is
 * unknown to the registry (honest C5 null, NOT an error — the inventory may
 * legitimately hold rows for a key the registry no longer lists; §7.6
 * forbids guessing identity either way). Source:
 * `controlplane/models.py ExplorerFileListResponse`.
 */
export interface ExplorerFileListResponseView {
  generated_at: string;
  volume: VolumeInfoView | null;
  files: FileRecordView[];
  count: number;
}

/** One per-file scan verdict. Source: storage/inventory.py
 *  `ScanVerdict.to_dict()` via `ScanVerdictModel`. */
export interface ScanVerdictView {
  path: string;
  kind: 'new' | 'changed' | 'unchanged' | 'missing';
  reason: string | null;
}

/**
 * The LATEST persisted reconciliation summary (§7.7 view), read from the
 * inventory's own `inventory_scan_applied` audit event. The verdict list is
 * not persisted — `drift` (changed+missing) is, capped at the package's
 * `DRIFT_AUDIT_CAP` with an explicit `drift_truncated` flag and the true
 * `drift_total` (event-size hygiene, never a silent omission). Source:
 * `controlplane/models.py ReconciliationSummaryModel`.
 */
export interface ReconciliationSummaryView {
  volume_key: string;
  occurred_at: string;
  scanned_at: string;
  /** Verbatim store counters (`new`/`changed`/`unchanged`/`missing`). */
  counts: Record<string, number>;
  scan_entry_count: number;
  inventory_row_count: number;
  hash_compared: number;
  hash_unverified: number;
  drift: ScanVerdictView[];
  drift_truncated: boolean;
  drift_total: number;
  note: string;
}

/**
 * `GET /api/v1/explorer/reconciliation` — RECONCILED: the API serves the
 * LATEST single report (not a per-volume list). `report` is `null` (honest
 * unknown, C5) when no scan has ever been applied; `source` names where the
 * summary came from. Source:
 * `controlplane/models.py ExplorerReconciliationResponse`.
 */
export interface ExplorerReconciliationResponseView {
  generated_at: string;
  report: ReconciliationSummaryView | null;
  source: string | null;
}

/* =========================================================================
 * Notifications (SPR2-A0-05, integrated; ADR-0005 audience rule)
 * source: monitoring/alerts.py NotificationStore/NotificationRecord via
 * controlplane/models.py NotificationModel / NotificationListResponse
 * ========================================================================= */

/** Notification severities — the store's 3-member enum. Source:
 *  monitoring/alerts.py `AlertSeverity` (crosscheck-enforced server-side).
 *  The old 4-member UI ASSUMPTION (`info | notice | warning | critical`) is
 *  SUPERSEDED — there is no `notice` severity in the published contract. */
export type NotificationSeverity = 'info' | 'warning' | 'critical';

export const NOTIFICATION_SEVERITIES: readonly NotificationSeverity[] = [
  'info',
  'warning',
  'critical',
] as const;

/** Notification lifecycle states. Source: monitoring/alerts.py
 *  `NotificationState` (`active | acknowledged | resolved`). */
export type NotificationState = 'active' | 'acknowledged' | 'resolved';

export const NOTIFICATION_STATES: readonly NotificationState[] = [
  'active',
  'acknowledged',
  'resolved',
] as const;

/**
 * The distinct sources of the published §12 rule matrix
 * (monitoring/README.md §12 `DEFAULT_ALERT_RULES`). NOTE: the API's `source`
 * filter is an EQUALITY filter on any non-empty string (the store contract) —
 * this list documents the known set for the UI's filter control; it does NOT
 * gate the filter, and the guard does not reject other source values.
 * Source: controlplane/models.py `NOTIFICATION_RULE_SOURCES`.
 */
export const NOTIFICATION_RULE_SOURCES: readonly string[] = [
  'backup',
  'host',
  'media',
  'monitoring',
  'storage',
] as const;

/**
 * One stored notification, served WITHOUT raw parameters (R7-1).
 *
 * RECONCILED (SPR2-A0-05): the old `AlertRecordView` ASSUMPTION
 * (`occurred_at`, `category`, `subject`, `acknowledged: boolean`,
 * `references_volume_key`, 4-member severity) is superseded by the
 * integrated store shape: `severity` is the 3-member enum, `code`/`state`/
 * `count` replace the assumed fields, acknowledgement lives in `state` +
 * `ack_by`/`ack_at`, and the only human-readable text is `message` — the
 * **`Audience.GENERAL` rendering produced by the package itself**
 * (`record.render(Audience.GENERAL)`), in which sensitive parameters render
 * as `[redacted]` (monitoring/alerts.py `REDACTED_PLACEHOLDER`). The UI
 * renders `message` VERBATIM and never re-derives or re-redacts: the raw
 * `template`/`params` are deliberately not served (ADR-0005, R7-1; pinned
 * server-side by test_notifications_fail_closed.py). Ack/resolve are the
 * R2-for-runtime mutation pair, fail-closed by default — the UI keeps them
 * as visible-disabled stubs (ADR-0005 note: mutations stay disabled until
 * authentication exists).
 */
export interface NotificationRecordView {
  id: number;
  severity: NotificationSeverity;
  source: string;
  code: string;
  state: NotificationState;
  /** Dedup coalescing count (how many occurrences this record merged). */
  count: number;
  created_at: string;
  updated_at: string;
  ack_by: string | null;
  ack_at: string | null;
  /** The Audience.GENERAL rendering (ADR-0005) — display verbatim. */
  message: string;
}

/**
 * Notification list page (newest-first) with explicit paging (the brief
 * mandates paging here per ADR-0005; `total` is the EXACT number of records
 * matching the filters across all pages — the store has no count operation,
 * so the API fetches the filtered set once and slices the page;
 * admin-scale by design). `count` = items on THIS page. Source:
 * controlplane/models.py `NotificationListResponse`.
 */
export interface NotificationListResponseView {
  generated_at: string;
  notifications: NotificationRecordView[];
  /** Items on THIS page. */
  count: number;
  /** Records matching the filters across all pages (exact). */
  total: number;
  limit: number;
  offset: number;
}

/* =========================================================================
 * API envelope — error model
 * ========================================================================= */

/**
 * Error body shape — ADOPTED by the integrated API (controlplane/models.py
 * `ErrorResponse`; controlplane/README.md §2 "Error envelope"). Every error
 * response is exactly this envelope, never a stack trace. `code` values:
 * the nine contract-mirrored codes plus the transport codes the API emits
 * (`not_found`, `bad_request`, `unauthorized`, `forbidden`, `unavailable`,
 * `internal`); a 405 maps to `bad_request` with an explicit "this API is
 * read-only" message (the vocabulary has no `method_not_allowed` code —
 * deliberate per controlplane/README.md §4 note).
 */
export interface ApiErrorBody {
  error: {
    code: string;
    message: string;
    details?: unknown;
  };
}

/**
 * Error codes mirrored from published contract exceptions:
 * storage — `CapacityViolation`, `IllegalTransition`, `ValidationError`,
 * `SchemaError`, `UnknownVolume`; monitoring — `SnapshotError`,
 * `AdmissionPolicyError`; backup — `PolicyError`, `PruningNotAllowed`;
 * plus transport-level codes the API emits (not_found, bad_request,
 * unauthorized, forbidden, unavailable, internal) and the ADR-0005
 * notification additions `mutations_disabled` (503 — the R2-for-runtime gate;
 * belongs ONLY to the ack/resolve mutation stubs' copy, never the list
 * surface) and `unknown_notification` (404).
 * `contract_violation` is a CLIENT-side guard code: a response that does not
 * match the published shape. It is never emitted by the API
 * (controlplane/models.py `API_ERROR_CODES` deliberately omits it).
 */
export const API_ERROR_CODES: readonly string[] = [
  'capacity_violation',
  'illegal_transition',
  'validation_error',
  'schema_error',
  'unknown_volume',
  'unknown_notification',
  'snapshot_error',
  'admission_policy_error',
  'policy_error',
  'pruning_not_allowed',
  'mutations_disabled',
  'not_found',
  'bad_request',
  'unauthorized',
  'forbidden',
  'unavailable',
  'contract_violation',
  'internal',
  // SPR2-A0-07 session gate / login route (controlplane/models.py
  // API_ERROR_CODES; live-probed SPR2-A6-08): 503 store_error (gate or
  // login store fault), 429 rate_limited (login only), 503
  // verifier_not_configured (store configured, no credential verifier).
  'store_error',
  'rate_limited',
  'verifier_not_configured',
  // SPR2-A0-10 console role gate (ADR-0008; live-probed at integration):
  // 503 when no role resolver is configured or it/the role file is unusable.
  // NOT a sign-out signal — only 403 forbidden/role_not_permitted is.
  'role_resolver_not_configured',
  'role_resolver_error',
] as const;

/* =========================================================================
 * API envelope — response payloads
 * (source: controlplane/models.py response models, reconciled SPR2-A0-01;
 * envelopes the API does NOT serve yet are marked DEFERRED (mock-only) and
 * remain assumption envelopes for their later backend tasks)
 * ========================================================================= */

/** `GET /api/v1/volumes[?state=]` — C8: complete array + `generated_at`. */
export interface VolumeListResponse {
  volumes: VolumeRecord[];
  generated_at: string;
  /** Reconciled: the API reports the array length (C8, extended). */
  count: number;
}

/**
 * `GET /api/v1/volumes/{key}` — RECONCILED: inline audit MOVED to
 * `GET /api/v1/audit?volume_key=`; `allocation` is null when capacity is
 * unknown (the registry refuses budgets on unknown capacity — C5 honest
 * null); `thresholds`/`guard` are ALWAYS null in the integrated read-only
 * API (no telemetry path and no mount-probe path exists — reconciliation
 * Q4). The views render these nulls as "unknown", never fabricated data.
 */
export interface VolumeDetailResponse {
  volume: VolumeRecord;
  allocation: AllocationSummary | null;
  thresholds: ThresholdDecisionView | null;
  guard: MountSafetyDecisionView | null;
}

/** `GET /api/v1/volumes/{key}/dependencies` — the §7.9 dependency list for
 *  one volume (resolved entries included). Unknown volume key → 404
 *  `unknown_volume`. */
export interface DependencyListResponse {
  volume_key: string;
  dependencies: DependencyRecordView[];
  generated_at: string;
  count: number;
}

/**
 * `GET /api/v1/audit[?volume_key=&category=&limit=]` — RECONCILED: one audit
 * surface covering BOTH registries, merged newest-first, capped
 * (`limit` 1–500, default 50; `truncated` flags a cut). This supersedes the
 * UI draft's `GET /volumes/{key}/audit` + `AuditEventListResponse`.
 */
export interface AuditResponse {
  generated_at: string;
  count: number;
  limit: number;
  truncated: boolean;
  events: AuditEvent[];
}

/**
 * Admission item = decision + the snapshot it was evaluated from
 * (reconciliation Q5 ANSWERED: yes — `POST /api/v1/admission/evaluate`
 * carries `snapshot` beside `decision` for evidence transparency). The
 * decision LIST store is DEFERRED (decisions are not persisted — the
 * monitoring engine is a pure function with no store), so this list
 * envelope is mock-only until a decision store task lands.
 */
export interface AdmissionDecisionItem {
  decision: AdmissionDecisionView;
  snapshot: ResourceSnapshotView;
  evaluated_at: string;
}

/** DEFERRED (mock-only): no decision store exists (§4 — amended/deferred). */
export interface AdmissionDecisionListResponse {
  decisions: AdmissionDecisionItem[];
  generated_at: string;
}

/** DEFERRED (mock-only): no policy store exists; the active policy is always
 *  `DEFAULT_ADMISSION_POLICY` (§9.4 conservative), documented in every
 *  evaluate response via `policy_profile` + `policy_note` (§4 — deferred). */
export interface AdmissionPolicyResponse {
  policy: AdmissionPolicyView;
  generated_at: string;
}

/**
 * Documented mirror of `POST /api/v1/admission/evaluate` (the ONE non-GET
 * route: pure §9.1 computation, no state, always the §9.4 conservative
 * default policy). RECONCILED Q5: the normalized snapshot is echoed beside
 * the decision, with policy provenance. The read-only UI issues no POST —
 * this type documents the shape the later executor UI will consume.
 */
export interface AdmissionEvaluateResponseView {
  generated_at: string;
  decision: AdmissionDecisionView;
  snapshot: ResourceSnapshotView;
  policy_profile: 'default_conservative_9_4';
  policy_note: string;
}

/** DEFERRED (mock-only): needs Syncthing telemetry + a policy store (Q8/§4). */
export interface BackupStatusListResponse {
  users: BackupUserStatusView[];
  retention: RetentionPolicyView | null;
  generated_at: string;
}

/** DEFERRED (mock-only): media group is authoring only; runtime health is
 *  Pi-gated (Q9/Q10). */
export interface MediaStatusResponse {
  services: MediaServiceStatusView[];
  download_queue: DownloadQueueItemView[];
  last_throttling_plan: ThrottlingPlanView | null;
  generated_at: string;
}

/**
 * `GET /api/v1/identity/roles` — RECONCILED: `role_id` per role, the sorted
 * per-domain capability sets, the grant-gated capability ids, and the §6
 * normative grant rule as text. Grant RECORDS are not served (listing grants
 * is auth-service scope, identity/README.md §6 — deferred).
 */
export interface IdentityRolesResponse {
  generated_at: string;
  roles: RoleView[];
  cross_user_grant_capabilities: string[];
  grant_rule: string;
}

/**
 * `GET /api/v1/identity/capabilities` — the capability ids per domain plus
 * the full cell-by-cell §6 transcription (38 cells, table order preserved;
 * reconciliation Q13 answered (data served)).
 */
export interface IdentityCapabilitiesResponse {
  generated_at: string;
  media_capabilities: string[];
  backup_capabilities: string[];
  cross_user_grant_capabilities: string[];
  cells: CapabilityCellView[];
}

/* =========================================================================
 * Auth gateway (SPR2-A0-07, INTEGRATED af33cbc) — consumed by api/auth.ts
 * (SPR2-A6-08). Source: controlplane/models.py HealthResponse /
 * LoginResponse / LogoutResponse + AUTH_DENY_REASONS / LOGIN_DENY_REASONS;
 * every shape below was LIVE-PROBED in-process (FastAPI TestClient) against
 * main — see CONTRACT.md §2.10.
 * ========================================================================= */

/** identity.gateway `authenticate` deny reasons — served in
 *  `details.reason` of the gate's 401 (and 503 `store_error`) envelope. */
export const AUTH_DENY_REASONS = [
  'missing_authorization',
  'malformed_authorization',
  'unknown_scheme',
  'unknown_session',
  'expired',
  'revoked',
  'store_error',
] as const;
export type AuthDenyReason = (typeof AUTH_DENY_REASONS)[number];

/** identity.gateway `LoginService` deny reasons (`rate_limited` is served as
 *  the 429 envelope code; the rest ride in `details.reason` of 401/503). */
export const LOGIN_DENY_REASONS = [
  'rate_limited',
  'invalid_credentials',
  'verifier_error',
  'session_create_failed',
  'store_error',
] as const;
export type LoginDenyReason = (typeof LOGIN_DENY_REASONS)[number];

/** The auth-posture subset of `GET /api/v1/health` (public route). The UI
 *  only needs the posture; `checks` and the rest of the payload stay
 *  unrendered. `auth_enabled`/`auth_posture_note` have legacy-safe server
 *  defaults (`false`/`null`) — a payload WITHOUT them is a pre-gateway API
 *  and is read as `auth_enabled: false` with no note (honest legacy). */
export interface HealthPostureView {
  service: string;
  api_version: string;
  status: 'ok';
  time: string;
  auth_enabled: boolean;
  auth_posture_note: string | null;
}

/** `POST /api/v1/auth/login` 200 body. `access_token` is the bearer —
 *  api/auth.ts moves it straight into the in-memory store; it is never
 *  returned to a component, rendered, logged or persisted. */
export interface LoginResponseView {
  generated_at: string;
  subject: string;
  access_token: string;
  token_type: 'Bearer';
  created_at: string;
  expires_at: string;
  device_label: string | null;
}

/** `POST /api/v1/auth/logout` 200 body (self-logout; the session is revoked
 *  immediately — the next request with the same bearer denies `revoked`). */
export interface LogoutResponseView {
  generated_at: string;
  logged_out: true;
  subject: string;
  revoked_at: string | null;
}
