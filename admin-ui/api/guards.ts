/**
 * Runtime shape guards for contract-mirrored types.
 *
 * The adapters validate every payload against the published contract shape
 * before it reaches a view — a malformed response becomes an
 * `ApiProblem('contract_violation', …)` instead of silently rendering wrong
 * state (fail closed, matching the platform's guards).
 *
 * These guards validate exactly what the published contracts define:
 * enum membership, field presence and primitive types, plus the few
 * engine-owned invariants the A8 review (SPR1-A8-02 LOW-2) required the UI to
 * mirror (role/service id membership, backup folder policy shapes, throttling
 * reason vocabulary, the §9.4 alternative-option invariant). They deliberately
 * do NOT re-adjudicate other engine invariants (e.g. allocation sum rules) —
 * the UI displays, it does not re-compute.
 *
 * SPR2-A6-02: reconciled with the integrated control-plane API
 * (controlplane/README.md §4) — audit categories are free-form strings
 * (amendment), envelope-level parsers pin the reconciled response shapes.
 */

import { contractViolation } from './errors';
import {
  ADMISSION_OUTCOMES,
  ADMISSION_REASON_CODES,
  BACKUP_CAPABILITIES,
  CROSS_USER_GRANT_CAPABILITIES,
  DEPENDENCY_CATEGORIES,
  DEPENDENCY_STATUSES,
  MEDIA_CAPABILITIES,
  MEDIA_SERVICE_NAMES,
  NOTIFICATION_SEVERITIES,
  NOTIFICATION_STATES,
  PROTECTION_ACTION_ORDER,
  ROLE_IDS,
  THRESHOLD_LEVELS,
  VOLUME_STATES,
  type AdmissionDecisionItem,
  type AdmissionDecisionListResponse,
  type AdmissionDecisionView,
  type AdmissionPolicyResponse,
  type AdmissionPolicyView,
  type AdmissionReasonView,
  type ActiveStreamView,
  type AllocationSummary,
  type AlternativeOptionView,
  type AuditEvent,
  type BackupAccessGrantView,
  type BackupStatusListResponse,
  type BackupUserStatusView,
  type CapabilityCellView,
  type DependencyListResponse,
  type DependencyRecordView,
  type DependencyStatus,
  type DownloadQueueItemView,
  type ExplorerFileListResponseView,
  type ExplorerReconciliationResponseView,
  type ExplorerSearchResponseView,
  type FileRecordView,
  type FolderPolicyView,
  type IdentityCapabilitiesResponse,
  type IdentityRolesResponse,
  type LocateKind,
  type LocateResultView,
  type MediaServiceStatusView,
  type MediaStatusResponse,
  type MetricStatus,
  type MountSafetyDecisionView,
  type MountSafetyReason,
  type NotificationListResponseView,
  type NotificationRecordView,
  type NotificationSeverity,
  type NotificationState,
  type ReadingView,
  type ReconciliationSummaryView,
  type RetentionPolicyView,
  type RoleId,
  type RoleView,
  type ScanVerdictView,
  type ThrottlingPlanView,
  type ThrottlingStepView,
  type ThresholdBehaviors,
  type ThresholdDecisionView,
  type ThresholdLevel,
  type VersioningStrategyView,
  type VolumeClaimView,
  type VolumeDetailResponse,
  type VolumeInfoView,
  type VolumeListResponse,
  type VolumeRecord,
  type VolumeState,
  type WorkloadClass,
  type HealthPostureView,
  type LoginResponseView,
  type LogoutResponseView,
} from './types';

/* ------------------------------------------------------------------ */
/* Primitive helpers (fail closed on the first mismatch)              */
/* ------------------------------------------------------------------ */

class GuardContext {
  readonly problems: string[] = [];
  fail(detail: string): void {
    this.problems.push(detail);
  }
}

function fail(ctx: GuardContext, field: string, expected: string, value: unknown): never {
  ctx.fail(`${field}: expected ${expected}, got ${typeof value} ${JSON.stringify(value) ?? ''}`);
  throw contractViolation(ctx.problems.join('; '));
}

function str(ctx: GuardContext, obj: Record<string, unknown>, field: string): string {
  const v = obj[field];
  if (typeof v !== 'string') fail(ctx, field, 'string', v);
  return v;
}

function nullableStr(
  ctx: GuardContext,
  obj: Record<string, unknown>,
  field: string,
): string | null {
  const v = obj[field];
  if (v === null) return null;
  if (typeof v !== 'string') fail(ctx, field, 'string|null', v);
  return v;
}

function num(ctx: GuardContext, obj: Record<string, unknown>, field: string): number {
  const v = obj[field];
  if (typeof v !== 'number' || !Number.isFinite(v)) fail(ctx, field, 'finite number', v);
  return v;
}

function nullableNum(
  ctx: GuardContext,
  obj: Record<string, unknown>,
  field: string,
): number | null {
  const v = obj[field];
  if (v === null) return null;
  if (typeof v !== 'number' || !Number.isFinite(v)) fail(ctx, field, 'number|null', v);
  return v;
}

function bool(ctx: GuardContext, obj: Record<string, unknown>, field: string): boolean {
  const v = obj[field];
  if (typeof v !== 'boolean') fail(ctx, field, 'boolean', v);
  return v;
}

function nullableBool(
  ctx: GuardContext,
  obj: Record<string, unknown>,
  field: string,
): boolean | null {
  const v = obj[field];
  if (v === null) return null;
  if (typeof v !== 'boolean') fail(ctx, field, 'boolean|null', v);
  return v;
}

function arr<T>(
  ctx: GuardContext,
  obj: Record<string, unknown>,
  field: string,
  item: (ctx: GuardContext, raw: unknown, index: number) => T,
): T[] {
  const v = obj[field];
  if (!Array.isArray(v)) fail(ctx, field, 'array', v);
  return v.map((entry, index) => item(ctx, entry, index));
}

function obj(ctx: GuardContext, value: unknown, field: string): Record<string, unknown> {
  if (typeof value !== 'object' || value === null || Array.isArray(value)) {
    fail(ctx, field, 'object', value);
  }
  return value as Record<string, unknown>;
}

function nullableObj(
  ctx: GuardContext,
  value: unknown,
  field: string,
): Record<string, unknown> | null {
  if (value === null) return null;
  return obj(ctx, value, field);
}

function enumOf<T extends string>(
  ctx: GuardContext,
  value: unknown,
  field: string,
  allowed: readonly T[],
): T {
  if (typeof value !== 'string' || !(allowed as readonly string[]).includes(value)) {
    fail(ctx, field, `one of ${allowed.join('|')}`, value);
  }
  return value as T;
}

function strArray(ctx: GuardContext, value: unknown, field: string): string[] {
  if (!Array.isArray(value)) fail(ctx, field, 'array of strings', value);
  return value.map((entry, i) => {
    if (typeof entry !== 'string') fail(ctx, `${field}[${i}]`, 'string', entry);
    return entry;
  });
}

/** `details` is arbitrary JSON; only its presence-as-object-or-null is checked. */
function jsonValue(ctx: GuardContext, value: unknown, field: string): Record<string, unknown> {
  if (typeof value !== 'object' || value === null || Array.isArray(value)) {
    fail(ctx, field, 'json object', value);
  }
  return value as Record<string, unknown>;
}

/* ------------------------------------------------------------------ */
/* Storage — registry                                                 */
/* ------------------------------------------------------------------ */

export function parseVolumeRecord(raw: unknown): VolumeRecord {
  const ctx = new GuardContext();
  const o = obj(ctx, raw, 'volume');
  return {
    id: num(ctx, o, 'id'),
    volume_key: str(ctx, o, 'volume_key'),
    fs_uuid: nullableStr(ctx, o, 'fs_uuid'),
    partition_uuid: nullableStr(ctx, o, 'partition_uuid'),
    serial: nullableStr(ctx, o, 'serial'),
    wwn: nullableStr(ctx, o, 'wwn'),
    fstype: nullableStr(ctx, o, 'fstype'),
    label: nullableStr(ctx, o, 'label'),
    friendly_name: nullableStr(ctx, o, 'friendly_name'),
    mount_point: nullableStr(ctx, o, 'mount_point'),
    capacity_bytes: nullableNum(ctx, o, 'capacity_bytes'),
    reserved_bytes: num(ctx, o, 'reserved_bytes'),
    state: enumOf<VolumeState>(ctx, o['state'], 'state', VOLUME_STATES),
    device_hint: nullableStr(ctx, o, 'device_hint'),
    created_at: str(ctx, o, 'created_at'),
    updated_at: str(ctx, o, 'updated_at'),
    last_seen_at: nullableStr(ctx, o, 'last_seen_at'),
  };
}

/* ------------------------------------------------------------------ */
/* Storage — allocation                                               */
/* ------------------------------------------------------------------ */

export function parseAllocationSummary(raw: unknown): AllocationSummary {
  const ctx = new GuardContext();
  const o = obj(ctx, raw, 'allocation');
  return {
    capacity_bytes: num(ctx, o, 'capacity_bytes'),
    reserved_bytes: num(ctx, o, 'reserved_bytes'),
    media_budget: num(ctx, o, 'media_budget'),
    backup_budget: num(ctx, o, 'backup_budget'),
    total_budget: num(ctx, o, 'total_budget'),
    usable_bytes: num(ctx, o, 'usable_bytes'),
    unallocated_bytes: num(ctx, o, 'unallocated_bytes'),
  };
}

/* ------------------------------------------------------------------ */
/* Storage — thresholds                                               */
/* ------------------------------------------------------------------ */

export function parseThresholdLevel(value: unknown, field = 'level'): ThresholdLevel {
  const ctx = new GuardContext();
  return enumOf<ThresholdLevel>(ctx, value, field, THRESHOLD_LEVELS);
}

export function parseThresholdBehaviors(raw: unknown): ThresholdBehaviors {
  const ctx = new GuardContext();
  const o = obj(ctx, raw, 'behaviors');
  return {
    show_capacity_trend: bool(ctx, o, 'show_capacity_trend'),
    notify_admins: bool(ctx, o, 'notify_admins'),
    forecast_exhaustion: bool(ctx, o, 'forecast_exhaustion'),
    require_reserve_check: bool(ctx, o, 'require_reserve_check'),
    pause_new_downloads: bool(ctx, o, 'pause_new_downloads'),
    block_new_allocations: bool(ctx, o, 'block_new_allocations'),
    stop_nonessential_writes: bool(ctx, o, 'stop_nonessential_writes'),
    protect_headroom: bool(ctx, o, 'protect_headroom'),
    allow_existing_streams: bool(ctx, o, 'allow_existing_streams'),
  };
}

export function parseThresholdDecision(raw: unknown): ThresholdDecisionView {
  const ctx = new GuardContext();
  const o = obj(ctx, raw, 'thresholds');
  return {
    level: parseThresholdLevel(o['level'], 'level'),
    byte_level: parseThresholdLevel(o['byte_level'], 'byte_level'),
    inode_level:
      o['inode_level'] === null
        ? null
        : parseThresholdLevel(o['inode_level'], 'inode_level'),
    byte_usage_ratio: num(ctx, o, 'byte_usage_ratio'),
    inode_usage_ratio: nullableNum(ctx, o, 'inode_usage_ratio'),
    behaviors: parseThresholdBehaviors(o['behaviors']),
    read_only: bool(ctx, o, 'read_only'),
    note: str(ctx, o, 'note'),
  };
}

/* ------------------------------------------------------------------ */
/* Storage — mount guard                                              */
/* ------------------------------------------------------------------ */

const MOUNT_SAFETY_REASONS: readonly MountSafetyReason[] = [
  'ok',
  'mount_absent',
  'identity_mismatch',
  'identity_unknown',
  'probe_unavailable',
] as const;

export function parseMountSafetyDecision(raw: unknown): MountSafetyDecisionView {
  const ctx = new GuardContext();
  const o = obj(ctx, raw, 'guard');
  return {
    allowed: bool(ctx, o, 'allowed'),
    reason: enumOf<MountSafetyReason>(ctx, o['reason'], 'reason', MOUNT_SAFETY_REASONS),
    detail: str(ctx, o, 'detail'),
    expected_key: nullableStr(ctx, o, 'expected_key'),
    observed_fs_uuid: nullableStr(ctx, o, 'observed_fs_uuid'),
    observed_partuuid: nullableStr(ctx, o, 'observed_partuuid'),
  };
}

/* ------------------------------------------------------------------ */
/* Storage — audit events                                             */
/* ------------------------------------------------------------------ */

/**
 * One merged audit event. `category` is FREE-FORM TEXT in both DDLs (the
 * published registries also write `eject` and `dependency`) — the
 * reconciliation amendment says unknown categories are displayable data, so
 * the guard validates the category as a plain string, never a closed enum.
 * `source` discriminates the volume registry (`volume_id`) from the
 * dependency registry (`volume_key`).
 */
export function parseAuditEvent(raw: unknown): AuditEvent {
  const ctx = new GuardContext();
  const o = obj(ctx, raw, 'audit event');
  const source = enumOf(ctx, o['source'], 'source', [
    'volume_registry',
    'dependency_registry',
  ] as const);
  const common = {
    id: num(ctx, o, 'id'),
    occurred_at: str(ctx, o, 'occurred_at'),
    actor: str(ctx, o, 'actor'),
    category: str(ctx, o, 'category'),
    event: str(ctx, o, 'event'),
    details: jsonValue(ctx, o['details'], 'details'),
  };
  if (source === 'volume_registry') {
    return { source, ...common, volume_id: nullableNum(ctx, o, 'volume_id') };
  }
  return { source, ...common, volume_key: nullableStr(ctx, o, 'volume_key') };
}

/* ------------------------------------------------------------------ */
/* Identity — roles, capabilities, grants                             */
/* ------------------------------------------------------------------ */

function capabilityList(ctx: GuardContext, raw: unknown, field: string, domain: 'media' | 'backup'): string[] {
  const allowed = domain === 'media' ? MEDIA_CAPABILITIES : BACKUP_CAPABILITIES;
  const list = strArray(ctx, raw, field);
  for (const cap of list) {
    if (!(allowed as readonly string[]).includes(cap)) {
      ctx.fail(`${field}: '${cap}' is not a ${domain}-domain capability id`);
      throw contractViolation(ctx.problems.join('; '));
    }
  }
  return list;
}

export function parseRoleView(raw: unknown): RoleView {
  const ctx = new GuardContext();
  const o = obj(ctx, raw, 'role');
  const displayName = str(ctx, o, 'display_name');
  if (displayName.length === 0) fail(ctx, 'display_name', 'non-empty string', displayName);
  // LOW-2 fix: the role id is a closed six-member set (identity/model.py
  // `Role`) — validate membership instead of casting.
  const roleId = enumOf<RoleId>(ctx, o['role_id'], 'role_id', ROLE_IDS);
  return {
    role_id: roleId,
    display_name: displayName,
    media_capabilities: capabilityList(ctx, o['media_capabilities'], 'media_capabilities', 'media'),
    backup_capabilities: capabilityList(ctx, o['backup_capabilities'], 'backup_capabilities', 'backup'),
  };
}

export function parseBackupAccessGrant(raw: unknown): BackupAccessGrantView {
  const ctx = new GuardContext();
  const o = obj(ctx, raw, 'grant');
  const capabilities = strArray(ctx, o['capabilities'], 'capabilities');
  for (const cap of capabilities) {
    if (!CROSS_USER_GRANT_CAPABILITIES.includes(cap)) {
      ctx.fail(`capabilities: '${cap}' is not a cross-user grant capability`);
      throw contractViolation(ctx.problems.join('; '));
    }
  }
  const subject = str(ctx, o, 'subject_user');
  const owner = str(ctx, o, 'data_owner_user');
  if (subject === owner) {
    // identity/grants.py: a grant never applies to the owner's own data.
    ctx.fail('subject_user must differ from data_owner_user');
    throw contractViolation(ctx.problems.join('; '));
  }
  return {
    grant_id: str(ctx, o, 'grant_id'),
    subject_user: subject,
    data_owner_user: owner,
    capabilities,
    issued_by: str(ctx, o, 'issued_by'),
    issued_at: str(ctx, o, 'issued_at'),
    reason: str(ctx, o, 'reason'),
    revoked: bool(ctx, o, 'revoked'),
  };
}

/* ------------------------------------------------------------------ */
/* Monitoring — admission                                             */
/* ------------------------------------------------------------------ */

export function parseAdmissionReason(raw: unknown): AdmissionReasonView {
  const ctx = new GuardContext();
  const o = obj(ctx, raw, 'reason');
  const code = str(ctx, o, 'code');
  if (!(ADMISSION_REASON_CODES as readonly string[]).includes(code)) {
    ctx.fail(`reason code '${code}' is not in the stable vocabulary`);
    throw contractViolation(ctx.problems.join('; '));
  }
  return {
    code,
    detail: str(ctx, o, 'detail'),
    subject: nullableStr(ctx, o, 'subject'),
  };
}

export function parseAlternativeOption(raw: unknown): AlternativeOptionView | null {
  const ctx = new GuardContext();
  const o = nullableObj(ctx, raw, 'alternative');
  if (o === null) return null;
  const kind = enumOf(ctx, o['kind'], 'alternative.kind', ['direct_play', 'lower_bitrate'] as const);
  const maxBitrate = nullableNum(ctx, o, 'max_bitrate_kbps');
  // LOW-2 fix: mirror the engine invariant (monitoring/decision.py — §9.4):
  // a direct_play alternative carries max_bitrate_kbps: null; a lower_bitrate
  // alternative carries a POSITIVE ceiling.
  if (kind === 'direct_play' && maxBitrate !== null) {
    ctx.fail('alternative: a direct_play option carries max_bitrate_kbps: null');
    throw contractViolation(ctx.problems.join('; '));
  }
  if (kind === 'lower_bitrate' && (maxBitrate === null || maxBitrate <= 0)) {
    ctx.fail('alternative: a lower_bitrate option requires a positive max_bitrate_kbps');
    throw contractViolation(ctx.problems.join('; '));
  }
  return {
    kind,
    detail: str(ctx, o, 'detail'),
    max_bitrate_kbps: maxBitrate,
  };
}

export function parseAdmissionDecision(raw: unknown): AdmissionDecisionView {
  const ctx = new GuardContext();
  const o = obj(ctx, raw, 'decision');
  const actions = arr(ctx, o, 'recommended_actions', (c, entry) =>
    enumOf(c, entry, 'recommended_actions[]', PROTECTION_ACTION_ORDER),
  );
  // The engine validates the §9.2 order as a subsequence; mirror the check so
  // a malformed sequence surfaces instead of being displayed as ordered.
  const order = PROTECTION_ACTION_ORDER;
  let cursor = -1;
  for (const action of actions) {
    const idx = order.indexOf(action);
    if (idx <= cursor) {
      ctx.fail(`recommended_actions out of §9.2 order at '${action}'`);
      throw contractViolation(ctx.problems.join('; '));
    }
    cursor = idx;
  }
  return {
    outcome: enumOf(ctx, o['outcome'], 'outcome', ADMISSION_OUTCOMES),
    reasons: arr(ctx, o, 'reasons', (c, entry) => parseAdmissionReason(entry)),
    recommended_actions: actions,
    alternative: parseAlternativeOption(o['alternative']),
    retry_advisable: bool(ctx, o, 'retry_advisable'),
  };
}

export function parseReading(raw: unknown, field: string): ReadingView {
  const ctx = new GuardContext();
  const o = obj(ctx, raw, field);
  const status = enumOf<MetricStatus>(ctx, o['status'], `${field}.status`, [
    'ok',
    'degraded',
    'unknown',
  ] as const);
  const value = nullableNum(ctx, o, 'value');
  // readings.py: an unknown reading never carries a value.
  if (status === 'unknown' && value !== null) {
    ctx.fail(`${field}: an unknown reading never carries a value`);
    throw contractViolation(ctx.problems.join('; '));
  }
  return { status, value };
}

export function parseActiveStream(raw: unknown): ActiveStreamView {
  const ctx = new GuardContext();
  const o = obj(ctx, raw, 'active_streams[]');
  return {
    bitrate_kbps: nullableNum(ctx, o, 'bitrate_kbps'),
    is_direct_play: bool(ctx, o, 'is_direct_play'),
    label: str(ctx, o, 'label'),
  };
}

const WORKLOAD_CLASSES: readonly WorkloadClass[] = [
  'host_storage_safety',
  'existing_playback',
  'critical_backup',
  'new_playback_admission',
  'normal_backup',
  'media_downloads',
  'seeding',
  'maintenance',
] as const;

export function parseBackgroundWorkload(raw: unknown) {
  const ctx = new GuardContext();
  const o = obj(ctx, raw, 'background_workloads[]');
  return {
    kind: enumOf<WorkloadClass>(ctx, o['kind'], 'kind', WORKLOAD_CLASSES),
    label: str(ctx, o, 'label'),
  };
}

export function parseResourceSnapshot(raw: unknown): import('./types').ResourceSnapshotView {
  const ctx = new GuardContext();
  const o = obj(ctx, raw, 'snapshot');
  const trend = o['cpu_load_trend'];
  const trendAllowed = ['falling', 'stable', 'rising', 'unknown'] as const;
  return {
    cpu_percent: parseReading(o['cpu_percent'], 'cpu_percent'),
    cpu_load_trend: enumOf(ctx, trend, 'cpu_load_trend', trendAllowed),
    memory_percent: parseReading(o['memory_percent'], 'memory_percent'),
    temperature_c: parseReading(o['temperature_c'], 'temperature_c'),
    thermal_throttling: parseReading(o['thermal_throttling'], 'thermal_throttling'),
    network_available_kbps: parseReading(o['network_available_kbps'], 'network_available_kbps'),
    disk_read_latency_ms: parseReading(o['disk_read_latency_ms'], 'disk_read_latency_ms'),
    disk_queue_depth: parseReading(o['disk_queue_depth'], 'disk_queue_depth'),
    active_streams: arr(ctx, o, 'active_streams', (c, entry) => parseActiveStream(entry)),
    requested_bitrate_kbps: nullableNum(ctx, o, 'requested_bitrate_kbps'),
    requires_transcode: bool(ctx, o, 'requires_transcode'),
    direct_play_possible: nullableBool(ctx, o, 'direct_play_possible'),
    lower_bitrate_available: bool(ctx, o, 'lower_bitrate_available'),
    media_is_4k: nullableBool(ctx, o, 'media_is_4k'),
    background_workloads: arr(ctx, o, 'background_workloads', (c, entry) =>
      parseBackgroundWorkload(entry),
    ),
    backup_throttling_permitted: nullableBool(ctx, o, 'backup_throttling_permitted'),
    pressure_sustained: bool(ctx, o, 'pressure_sustained'),
  };
}

export function parseAdmissionDecisionItem(raw: unknown): AdmissionDecisionItem {
  const ctx = new GuardContext();
  const o = obj(ctx, raw, 'admission item');
  return {
    decision: parseAdmissionDecision(o['decision']),
    snapshot: parseResourceSnapshot(o['snapshot']),
    evaluated_at: str(ctx, o, 'evaluated_at'),
  };
}

export function parseAdmissionPolicy(raw: unknown): AdmissionPolicyView {
  const ctx = new GuardContext();
  const o = obj(ctx, raw, 'policy');
  return {
    max_concurrent_direct_play_streams: num(ctx, o, 'max_concurrent_direct_play_streams'),
    max_concurrent_transcode_streams: num(ctx, o, 'max_concurrent_transcode_streams'),
    max_total_streams: num(ctx, o, 'max_total_streams'),
    requires_benchmark_evidence: bool(ctx, o, 'requires_benchmark_evidence'),
    cpu_percent_warning: num(ctx, o, 'cpu_percent_warning'),
    cpu_percent_reject: num(ctx, o, 'cpu_percent_reject'),
    cpu_trend_rising_escalates_warning: bool(ctx, o, 'cpu_trend_rising_escalates_warning'),
    memory_percent_warning: num(ctx, o, 'memory_percent_warning'),
    memory_percent_reject: num(ctx, o, 'memory_percent_reject'),
    max_temperature_c_warning: num(ctx, o, 'max_temperature_c_warning'),
    max_temperature_c_reject: num(ctx, o, 'max_temperature_c_reject'),
    disk_read_latency_ms_warning: num(ctx, o, 'disk_read_latency_ms_warning'),
    disk_read_latency_ms_reject: num(ctx, o, 'disk_read_latency_ms_reject'),
    disk_queue_depth_warning: num(ctx, o, 'disk_queue_depth_warning'),
    disk_queue_depth_reject: num(ctx, o, 'disk_queue_depth_reject'),
    network_reserve_kbps: nullableNum(ctx, o, 'network_reserve_kbps'),
    unknown_inputs_action: enumOf(ctx, o['unknown_inputs_action'], 'unknown_inputs_action', [
      'allow_with_warning',
      'temporarily_reject',
    ] as const),
  };
}

/* ------------------------------------------------------------------ */
/* Backup                                                             */
/* ------------------------------------------------------------------ */

export function parseVersioningStrategy(raw: unknown): VersioningStrategyView {
  const ctx = new GuardContext();
  const o = obj(ctx, raw, 'versioning');
  const type = str(ctx, o, 'versioning_type');
  // `''` = disabled — refused for backup folders (backup/policy.py), but the
  // shape guard only checks the five documented values.
  if (!['trashcan', 'simple', 'staggered', 'external', ''].includes(type)) {
    ctx.fail(`versioning_type: '${type}' is not a documented versioning strategy`);
    throw contractViolation(ctx.problems.join('; '));
  }
  return {
    versioning_type: type as VersioningStrategyView['versioning_type'],
    cleanout_days: num(ctx, o, 'cleanout_days'),
    keep_versions: nullableNum(ctx, o, 'keep_versions'),
    max_age_days: num(ctx, o, 'max_age_days'),
    versions_path: str(ctx, o, 'versions_path'),
    cleanup_interval_s: num(ctx, o, 'cleanup_interval_s'),
    external_command: str(ctx, o, 'external_command'),
  };
}

export function parseFolderPolicy(raw: unknown): FolderPolicyView {
  const ctx = new GuardContext();
  const o = obj(ctx, raw, 'folder');
  return {
    name: str(ctx, o, 'name'),
    device_class: enumOf(ctx, o['device_class'], 'device_class', ['phone', 'pc'] as const),
    rel_path: str(ctx, o, 'rel_path'),
    server_folder_type: enumOf(ctx, o['server_folder_type'], 'server_folder_type', [
      'send_receive',
      'send_only',
      'receive_only',
    ] as const),
    versioning: parseVersioningStrategy(o['versioning']),
    bidirectional_deletion_opt_in: bool(ctx, o, 'bidirectional_deletion_opt_in'),
  };
}

export function parseRetentionPolicy(raw: unknown): RetentionPolicyView | null {
  const ctx = new GuardContext();
  const o = nullableObj(ctx, raw, 'retention');
  if (o === null) return null;
  return {
    approved_by: str(ctx, o, 'approved_by'),
    approved_at: str(ctx, o, 'approved_at'),
    reason: str(ctx, o, 'reason'),
    keep_last_versions: num(ctx, o, 'keep_last_versions'),
    max_age_days: nullableNum(ctx, o, 'max_age_days'),
  };
}

export function parseBackupUserStatus(raw: unknown): BackupUserStatusView {
  const ctx = new GuardContext();
  const o = obj(ctx, raw, 'backup user');
  return {
    username: str(ctx, o, 'username'),
    quota_bytes: num(ctx, o, 'quota_bytes'),
    used_bytes: nullableNum(ctx, o, 'used_bytes'),
    state: enumOf(ctx, o['state'], 'state', ['fresh', 'stale', 'unknown'] as const),
    last_sync_at: nullableStr(ctx, o, 'last_sync_at'),
    // LOW-2 fix: folder entries are validated against the full
    // FolderPolicyView shape (versioning included), not accepted as bare
    // objects.
    folders: arr(ctx, o, 'folders', (c, entry) => parseFolderPolicy(entry)),
  };
}

/* ------------------------------------------------------------------ */
/* Media                                                              */
/* ------------------------------------------------------------------ */

export function parseMediaServiceStatus(raw: unknown): MediaServiceStatusView {
  const ctx = new GuardContext();
  const o = obj(ctx, raw, 'media service');
  return {
    // LOW-2 fix: the service name is a closed seven-member set
    // (media/README.md §1/§2) — validate membership instead of casting.
    service: enumOf<MediaServiceStatusView['service']>(
      ctx,
      o['service'],
      'service',
      MEDIA_SERVICE_NAMES,
    ),
    image: str(ctx, o, 'image'),
    ports: strArray(ctx, o['ports'], 'ports'),
    runtime_state: enumOf(ctx, o['runtime_state'], 'runtime_state', [
      'not_deployed',
      'unknown',
    ] as const),
  };
}

export function parseDownloadQueueItem(raw: unknown): DownloadQueueItemView {
  const ctx = new GuardContext();
  const o = obj(ctx, raw, 'queue item');
  return {
    id: str(ctx, o, 'id'),
    title: str(ctx, o, 'title'),
    volume_key: nullableStr(ctx, o, 'volume_key'),
    state: enumOf(ctx, o['state'], 'state', [
      'staging',
      'completed',
      'paused',
      'unknown',
    ] as const),
    size_bytes: nullableNum(ctx, o, 'size_bytes'),
  };
}

export function parseThrottlingStep(raw: unknown): ThrottlingStepView {
  const ctx = new GuardContext();
  const o = obj(ctx, raw, 'step');
  const workloadClass = o['workload_class'];
  return {
    action: str(ctx, o, 'action'),
    detail: str(ctx, o, 'detail'),
    workload_class:
      workloadClass === null ? null : enumOf<WorkloadClass>(ctx, workloadClass, 'workload_class', WORKLOAD_CLASSES),
    priority_rank: nullableNum(ctx, o, 'priority_rank'),
  };
}

export function parseThrottlingPlan(raw: unknown): ThrottlingPlanView {
  const ctx = new GuardContext();
  const o = obj(ctx, raw, 'throttling plan');
  // LOW-2 fix: plan reason codes come from the same stable 30-code vocabulary
  // as decision reasons (media/throttling.py mirrors the admission engine) —
  // validate them instead of accepting any string.
  const reasonCodes = strArray(ctx, o['reason_codes'], 'reason_codes');
  for (const code of reasonCodes) {
    if (!(ADMISSION_REASON_CODES as readonly string[]).includes(code)) {
      ctx.fail(`reason_codes: '${code}' is not in the stable vocabulary`);
      throw contractViolation(ctx.problems.join('; '));
    }
  }
  return {
    outcome: enumOf(ctx, o['outcome'], 'outcome', ADMISSION_OUTCOMES),
    steps: arr(ctx, o, 'steps', (c, entry) => parseThrottlingStep(entry)),
    alternative: parseAlternativeOption(o['alternative']),
    retry_advisable: bool(ctx, o, 'retry_advisable'),
    reason_codes: reasonCodes,
  };
}

/* ------------------------------------------------------------------ */
/* Storage Explorer (§7.6/§7.7 via storage/inventory.py, §11)         */
/* ------------------------------------------------------------------ */

/**
 * One inventory file row (mirrors the integrated `FileRecord` via
 * `FileRecordModel`). The server refuses paths that are not absolute POSIX
 * (backslash/relative/`..`); the guard re-checks the shape-level rule so
 * drift cannot render. `file_id`/`created_at`/`updated_at` are honest nulls
 * before a row is persisted.
 */
export function parseFileRecord(raw: unknown): FileRecordView {
  const ctx = new GuardContext();
  const o = obj(ctx, raw, 'file record');
  const path = str(ctx, o, 'path');
  if (path.includes('\\') || !path.startsWith('/') || path.includes('/../')) {
    ctx.fail('path: must be an absolute POSIX path (backslash, relative and .. are refused)');
    throw contractViolation(ctx.problems.join('; '));
  }
  return {
    file_id: nullableNum(ctx, o, 'file_id'),
    volume_key: str(ctx, o, 'volume_key'),
    // Identity evidence is REQUIRED (storage/README.md §11: a scan that
    // could not observe the fs UUID carries no evidence and is refused).
    fs_uuid_seen_at_scan: str(ctx, o, 'fs_uuid_seen_at_scan'),
    path,
    size_bytes: num(ctx, o, 'size_bytes'),
    mtime: str(ctx, o, 'mtime'),
    content_hash: nullableStr(ctx, o, 'content_hash'),
    category: enumOf(ctx, o['category'], 'category', ['media', 'backup', 'system'] as const),
    owner: str(ctx, o, 'owner'),
    last_verified: str(ctx, o, 'last_verified'),
    created_at: nullableStr(ctx, o, 'created_at'),
    updated_at: nullableStr(ctx, o, 'updated_at'),
  };
}

export function parseVolumeClaim(raw: unknown): VolumeClaimView {
  const ctx = new GuardContext();
  const o = obj(ctx, raw, 'contender');
  return {
    volume_key: str(ctx, o, 'volume_key'),
    fs_uuid_seen_at_scan: str(ctx, o, 'fs_uuid_seen_at_scan'),
  };
}

export function parseVolumeInfo(raw: unknown): VolumeInfoView {
  const ctx = new GuardContext();
  const o = obj(ctx, raw, 'volume info');
  const volumeKey = str(ctx, o, 'volume_key');
  if (volumeKey.length === 0) fail(ctx, 'volume_key', 'non-empty string', volumeKey);
  return {
    volume_key: volumeKey,
    friendly_name: nullableStr(ctx, o, 'friendly_name'),
    mount_point: nullableStr(ctx, o, 'mount_point'),
    fs_uuid: nullableStr(ctx, o, 'fs_uuid'),
    state: nullableStr(ctx, o, 'state'),
  };
}

/**
 * The §7.6/§11 locate result (RECONCILED against the SPR2-A0-06 API —
 * probed live at `.worktrees/apic`, controlplane/app.py `locate_result_model`
 * over storage/inventory.py `locate()`; nested shape, 4-member kind
 * vocabulary served verbatim). The §7.6 gate pinned as SHAPE rules:
 * - ONLY `ok` names a drive as the ANSWER: `volume_key` non-null, `record`
 *   non-null, `record.volume_key` equals the answered key, and when
 *   `volume` is present its key equals it too. The served `ok` carries
 *   `contenders` = [the verified claim] (identity evidence, not ambiguity)
 *   — any contender naming a DIFFERENT volume than the answer fails closed.
 * - Every non-ok kind has `volume_key: null` — a refusal NEVER names a
 *   drive as the answer (the guessed-drive drift this rule kills).
 * - `expected_volume_key` is non-null for EVERY kind: locate always echoes
 *   the registry expectation (an unresolved expectation answers 404
 *   `unknown_volume` before locate runs).
 * - `not_found` → no record, no contenders (no row exists — the honest
 *   non-answer, served verbatim, not an error).
 * - `identity_mismatch` → every claimant named (contenders non-empty);
 *   a CONTESTED path (2+ claimants) carries NO record (the model refuses
 *   to privilege one claim row); a single-claimant mismatch may carry the
 *   claiming row as EVIDENCE (never the answer — `volume_key` is null).
 * - `identity_unknown` → claimants named (the refusal only happens when
 *   rows exist under an expectation with no fs UUID) and at most a single
 *   identity (2+ distinct identities are the contested mismatch branch).
 * - a `record` on any kind must echo the queried `path` (claim evidence
 *   consistency); `volume`, when present, is the registry info — for ok
 *   the ANSWER, for the other kinds the EXPECTATION (labeled by the UI).
 */
export function parseLocateResult(raw: unknown): LocateResultView {
  const ctx = new GuardContext();
  const o = obj(ctx, raw, 'locate result');
  const kind = enumOf<LocateKind>(ctx, o['kind'], 'kind', [
    'ok',
    'not_found',
    'identity_mismatch',
    'identity_unknown',
  ] as const);
  const record =
    o['record'] === null || o['record'] === undefined ? null : parseFileRecord(o['record']);
  const volume = o['volume'] === null || o['volume'] === undefined ? null : parseVolumeInfo(o['volume']);
  const volumeKey = nullableStr(ctx, o, 'volume_key');
  const expectedKey = nullableStr(ctx, o, 'expected_volume_key');
  const contenders = arr(ctx, o, 'contenders', (c, entry) => parseVolumeClaim(entry));
  const path = str(ctx, o, 'path');

  if (expectedKey === null) {
    ctx.fail(`${kind}: expected_volume_key is required (unresolved expectations answer 404)`);
    throw contractViolation(ctx.problems.join('; '));
  }
  if (record !== null && record.path !== path) {
    ctx.fail(`${kind}: a carried record must echo the queried path (claim evidence)`);
    throw contractViolation(ctx.problems.join('; '));
  }

  if (kind === 'ok') {
    if (record === null || volumeKey === null) {
      ctx.fail('kind ok: requires the verified record and the volume_key');
      throw contractViolation(ctx.problems.join('; '));
    }
    if (record.volume_key !== volumeKey) {
      ctx.fail('kind ok: the verified record must claim the answered volume');
      throw contractViolation(ctx.problems.join('; '));
    }
    if (volume !== null && volume.volume_key !== volumeKey) {
      ctx.fail('kind ok: volume info must describe the verified volume');
      throw contractViolation(ctx.problems.join('; '));
    }
    // The served ok carries its verified claim (reason identity_verified);
    // a contender naming a different volume contradicts a VERIFIED answer.
    for (const claim of contenders) {
      if (claim.volume_key !== volumeKey) {
        ctx.fail('kind ok: contenders must name the answered volume (a contradiction fails closed)');
        throw contractViolation(ctx.problems.join('; '));
      }
    }
  } else {
    if (volumeKey !== null) {
      ctx.fail(`${kind}: must NOT name a drive as the answer (volume_key must be null — never a guessed drive)`);
      throw contractViolation(ctx.problems.join('; '));
    }
    if (kind === 'not_found') {
      // A record is a ROW CLAIM — not_found says no rows exist; the two
      // contradict (storage/inventory.py never sets record on this branch).
      // L-2 (A8-13): the asymmetry vs not_found+contenders is closed.
      if (record !== null) {
        ctx.fail('kind not_found: must NOT carry a record (no inventory row exists to claim)');
        throw contractViolation(ctx.problems.join('; '));
      }
      if (contenders.length !== 0) {
        ctx.fail('kind not_found: no inventory row exists, so no contenders may be named');
        throw contractViolation(ctx.problems.join('; '));
      }
    }
    if (kind === 'identity_mismatch' && contenders.length === 0) {
      ctx.fail('identity_mismatch: must name its claimants (contenders)');
      throw contractViolation(ctx.problems.join('; '));
    }
    if (kind === 'identity_mismatch' && contenders.length > 1 && record !== null) {
      ctx.fail('contested path (2+ claimants): carries NO record — the lookup never privileges one claim');
      throw contractViolation(ctx.problems.join('; '));
    }
    if (kind === 'identity_unknown') {
      if (contenders.length === 0) {
        ctx.fail('identity_unknown: must name its claimant (rows exist under an unverifiable expectation)');
        throw contractViolation(ctx.problems.join('; '));
      }
      if (new Set(contenders.map((c) => c.volume_key)).size > 1) {
        ctx.fail('identity_unknown: 2+ distinct identities is the contested identity_mismatch branch');
        throw contractViolation(ctx.problems.join('; '));
      }
    }
  }
  return {
    kind,
    path,
    reason: nullableStr(ctx, o, 'reason'),
    record,
    volume_key: volumeKey,
    expected_volume_key: expectedKey,
    contenders,
    volume,
  };
}

/** RECONCILED envelope: `query_path` + the nested locate result. */
export function parseExplorerSearchResponse(raw: unknown): ExplorerSearchResponseView {
  const ctx = new GuardContext();
  const o = obj(ctx, raw, 'explorer search');
  return {
    generated_at: str(ctx, o, 'generated_at'),
    query_path: str(ctx, o, 'query_path'),
    result: parseLocateResult(o['result']),
  };
}

/** RECONCILED envelope: nested `volume` info; unknown key → `volume: null`
 *  with an (honest, C5) empty/possibly-nonempty file list, NOT an error. */
export function parseExplorerFileListResponse(raw: unknown): ExplorerFileListResponseView {
  const ctx = new GuardContext();
  const o = obj(ctx, raw, 'explorer file list');
  const volume =
    o['volume'] === null || o['volume'] === undefined ? null : parseVolumeInfo(o['volume']);
  const files = arr(ctx, o, 'files', (c, entry) => parseFileRecord(entry));
  const count = num(ctx, o, 'count');
  if (count !== files.length) {
    ctx.fail('count: must equal the files array length');
    throw contractViolation(ctx.problems.join('; '));
  }
  return {
    generated_at: str(ctx, o, 'generated_at'),
    volume,
    files,
    count,
  };
}

function parseScanVerdict(raw: unknown): ScanVerdictView {
  const ctx = new GuardContext();
  const o = obj(ctx, raw, 'scan verdict');
  return {
    path: str(ctx, o, 'path'),
    kind: enumOf(ctx, o['kind'], 'kind', ['new', 'changed', 'unchanged', 'missing'] as const),
    reason: nullableStr(ctx, o, 'reason'),
  };
}

/** RECONCILED: the LATEST single report (not a per-volume list), read from
 *  the inventory's `inventory_scan_applied` audit event; `report: null` is
 *  the honest unknown when no scan has ever been applied. */
export function parseExplorerReconciliationResponse(
  raw: unknown,
): ExplorerReconciliationResponseView {
  const ctx = new GuardContext();
  const o = obj(ctx, raw, 'reconciliation');
  const reportRaw = o['report'];
  if (reportRaw === null || reportRaw === undefined) {
    const source = nullableStr(ctx, o, 'source');
    if (source !== null) {
      ctx.fail('source: must be null when no report exists (honest unknown)');
      throw contractViolation(ctx.problems.join('; '));
    }
    return { generated_at: str(ctx, o, 'generated_at'), report: null, source: null };
  }
  const r = obj(ctx, reportRaw, 'report');
  const countsRaw = obj(ctx, r['counts'], 'counts');
  const counts: Record<string, number> = {};
  for (const [key, value] of Object.entries(countsRaw)) {
    if (typeof value !== 'number' || !Number.isFinite(value)) {
      fail(ctx, `counts.${key}`, 'finite number', value);
    }
    counts[key] = value;
  }
  const drift = arr(ctx, r, 'drift', (c: GuardContext, entry: unknown) => parseScanVerdict(entry));
  const driftTruncated = bool(ctx, r, 'drift_truncated');
  const driftTotal = num(ctx, r, 'drift_total');
  if (driftTotal < drift.length) {
    ctx.fail('drift_total: must not be smaller than the served drift list');
    throw contractViolation(ctx.problems.join('; '));
  }
  if (!driftTruncated && driftTotal !== drift.length) {
    ctx.fail('drift_total: must equal the drift list length when not truncated');
    throw contractViolation(ctx.problems.join('; '));
  }
  return {
    generated_at: str(ctx, o, 'generated_at'),
    source: str(ctx, o, 'source'),
    report: {
      volume_key: str(ctx, r, 'volume_key'),
      occurred_at: str(ctx, r, 'occurred_at'),
      scanned_at: str(ctx, r, 'scanned_at'),
      counts,
      scan_entry_count: num(ctx, r, 'scan_entry_count'),
      inventory_row_count: num(ctx, r, 'inventory_row_count'),
      hash_compared: num(ctx, r, 'hash_compared'),
      hash_unverified: num(ctx, r, 'hash_unverified'),
      drift,
      drift_truncated: driftTruncated,
      drift_total: driftTotal,
      note: str(ctx, r, 'note'),
    },
  };
}

/* ------------------------------------------------------------------ */
/* Notifications (SPR2-A0-05 — reconciled store shape)                */
/* ------------------------------------------------------------------ */

/**
 * One stored notification, served WITHOUT raw parameters (R7-1/ADR-0005).
 * `message` is the Audience.GENERAL rendering — the guard checks only that
 * it is a non-empty string; the UI renders it VERBATIM and never re-derives
 * or re-redacts it. `source` is a free-form string (the store contract's
 * equality filter — the known rule-matrix sources are documented, not
 * gated).
 */
export function parseNotificationRecord(raw: unknown): NotificationRecordView {
  const ctx = new GuardContext();
  const o = obj(ctx, raw, 'notification');
  const message = str(ctx, o, 'message');
  if (message.length === 0) fail(ctx, 'message', 'non-empty string', message);
  return {
    id: num(ctx, o, 'id'),
    severity: enumOf<NotificationSeverity>(ctx, o['severity'], 'severity', NOTIFICATION_SEVERITIES),
    source: str(ctx, o, 'source'),
    code: str(ctx, o, 'code'),
    state: enumOf<NotificationState>(ctx, o['state'], 'state', NOTIFICATION_STATES),
    count: num(ctx, o, 'count'),
    created_at: str(ctx, o, 'created_at'),
    updated_at: str(ctx, o, 'updated_at'),
    ack_by: nullableStr(ctx, o, 'ack_by'),
    ack_at: nullableStr(ctx, o, 'ack_at'),
    message,
  };
}

/* ------------------------------------------------------------------ */
/* Storage — dependencies (§7.9 registry, reconciled Q6)              */
/* ------------------------------------------------------------------ */

export function parseDependencyRecord(raw: unknown): DependencyRecordView {
  const ctx = new GuardContext();
  const o = obj(ctx, raw, 'dependency');
  return {
    dependency_id: nullableNum(ctx, o, 'dependency_id'),
    volume_key: str(ctx, o, 'volume_key'),
    category: enumOf<DependencyRecordView['category']>(
      ctx,
      o['category'],
      'category',
      DEPENDENCY_CATEGORIES,
    ),
    owner: str(ctx, o, 'owner'),
    path: nullableStr(ctx, o, 'path'),
    status: enumOf<DependencyStatus>(ctx, o['status'], 'status', DEPENDENCY_STATUSES),
    last_seen: str(ctx, o, 'last_seen'),
    resolution_action: nullableStr(ctx, o, 'resolution_action'),
    resolved_at: nullableStr(ctx, o, 'resolved_at'),
    created_at: nullableStr(ctx, o, 'created_at'),
    updated_at: nullableStr(ctx, o, 'updated_at'),
  };
}

/* ------------------------------------------------------------------ */
/* Envelope parsers — one per client-called endpoint                  */
/* ------------------------------------------------------------------ */
/* The validating transport layer (api/adapters/validate.ts) applies these
 * per route, so BOTH transports (mock and http) return guard-passed payloads.
 * Envelopes marked DEFERRED are served by the mock only (fixtures); against
 * the live API they answer the error envelope and never reach a parser. */

export function parseVolumeListResponse(raw: unknown): VolumeListResponse {
  const ctx = new GuardContext();
  const o = obj(ctx, raw, 'volume list');
  return {
    volumes: arr(ctx, o, 'volumes', (c, entry) => parseVolumeRecord(entry)),
    generated_at: str(ctx, o, 'generated_at'),
    count: num(ctx, o, 'count'),
  };
}

export function parseVolumeDetailResponse(raw: unknown): VolumeDetailResponse {
  const ctx = new GuardContext();
  const o = obj(ctx, raw, 'volume detail');
  return {
    volume: parseVolumeRecord(o['volume']),
    allocation:
      o['allocation'] === null ? null : parseAllocationSummary(o['allocation']),
    // Reconciliation Q4: thresholds/guard are null in the integrated API
    // (no telemetry / no mount-probe path). A non-null payload must still
    // match the full decision shape if a later telemetry task serves one.
    thresholds:
      o['thresholds'] === null ? null : parseThresholdDecision(o['thresholds']),
    guard: o['guard'] === null ? null : parseMountSafetyDecision(o['guard']),
  };
}

export function parseDependencyListResponse(raw: unknown): DependencyListResponse {
  const ctx = new GuardContext();
  const o = obj(ctx, raw, 'dependency list');
  return {
    volume_key: str(ctx, o, 'volume_key'),
    dependencies: arr(ctx, o, 'dependencies', (c, entry) => parseDependencyRecord(entry)),
    generated_at: str(ctx, o, 'generated_at'),
    count: num(ctx, o, 'count'),
  };
}

/**
 * The merged audit envelope (live-probed SPR2-A6-07, controlplane/app.py
 * route 6): `count` ≤ `limit` (the API slices to the cap before counting),
 * `truncated` true when events existed BEYOND the cap (never a silent
 * omission), and the served newest-first order is preserved. A cap-
 * exceeding `count` would mean the served list contradicts the limit —
 * drift fails closed.
 */
export function parseAuditResponse(raw: unknown): import('./types').AuditResponse {
  const ctx = new GuardContext();
  const o = obj(ctx, raw, 'audit response');
  const count = num(ctx, o, 'count');
  const limit = num(ctx, o, 'limit');
  const truncated = bool(ctx, o, 'truncated');
  const events = arr(ctx, o, 'events', (c, entry) => parseAuditEvent(entry));
  if (count !== events.length) {
    ctx.fail('count: must equal the events array length');
    throw contractViolation(ctx.problems.join('; '));
  }
  if (count > limit) {
    ctx.fail(`count ${count} exceeds the served limit ${limit} — the API caps the merged feed at limit before counting`);
    throw contractViolation(ctx.problems.join('; '));
  }
  for (let i = 1; i < events.length; i += 1) {
    if (events[i - 1]!.occurred_at < events[i]!.occurred_at) {
      ctx.fail('events: the API serves the merged feed newest-first (occurred_at descending)');
      throw contractViolation(ctx.problems.join('; '));
    }
  }
  return {
    generated_at: str(ctx, o, 'generated_at'),
    count,
    limit,
    truncated,
    events,
  };
}

export function parseIdentityRolesResponse(raw: unknown): IdentityRolesResponse {
  const ctx = new GuardContext();
  const o = obj(ctx, raw, 'identity roles');
  const grantCaps = strArray(ctx, o['cross_user_grant_capabilities'], 'cross_user_grant_capabilities');
  for (const cap of grantCaps) {
    if (!CROSS_USER_GRANT_CAPABILITIES.includes(cap)) {
      ctx.fail(`cross_user_grant_capabilities: '${cap}' is not a cross-user grant capability`);
      throw contractViolation(ctx.problems.join('; '));
    }
  }
  return {
    generated_at: str(ctx, o, 'generated_at'),
    roles: arr(ctx, o, 'roles', (c, entry) => parseRoleView(entry)),
    cross_user_grant_capabilities: grantCaps,
    grant_rule: str(ctx, o, 'grant_rule'),
  };
}

export function parseCapabilityCell(raw: unknown): CapabilityCellView {
  const ctx = new GuardContext();
  const o = obj(ctx, raw, 'capability cell');
  const grantedRoles = strArray(ctx, o['granted_roles'], 'granted_roles');
  for (const role of grantedRoles) {
    if (!(ROLE_IDS as readonly string[]).includes(role)) {
      ctx.fail(`granted_roles: '${role}' is not one of the six §6 role ids`);
      throw contractViolation(ctx.problems.join('; '));
    }
  }
  const capability = nullableStr(ctx, o, 'capability');
  return {
    domain: enumOf(ctx, o['domain'], 'domain', ['media', 'backup'] as const),
    row: str(ctx, o, 'row'),
    column: str(ctx, o, 'column'),
    cell: str(ctx, o, 'cell'),
    capability,
    granted_roles: grantedRoles as RoleId[],
    requires_explicit_grant: bool(ctx, o, 'requires_explicit_grant'),
    note: nullableStr(ctx, o, 'note'),
  };
}

export function parseIdentityCapabilitiesResponse(raw: unknown): IdentityCapabilitiesResponse {
  const ctx = new GuardContext();
  const o = obj(ctx, raw, 'identity capabilities');
  return {
    generated_at: str(ctx, o, 'generated_at'),
    media_capabilities: capabilityList(ctx, o['media_capabilities'], 'media_capabilities', 'media'),
    backup_capabilities: capabilityList(
      ctx,
      o['backup_capabilities'],
      'backup_capabilities',
      'backup',
    ),
    cross_user_grant_capabilities: (() => {
      const caps = strArray(ctx, o['cross_user_grant_capabilities'], 'cross_user_grant_capabilities');
      for (const cap of caps) {
        if (!CROSS_USER_GRANT_CAPABILITIES.includes(cap)) {
          ctx.fail(`cross_user_grant_capabilities: '${cap}' is not a cross-user grant capability`);
          throw contractViolation(ctx.problems.join('; '));
        }
      }
      return caps;
    })(),
    cells: arr(ctx, o, 'cells', (c, entry) => parseCapabilityCell(entry)),
  };
}

export function parseAdmissionDecisionListResponse(raw: unknown): AdmissionDecisionListResponse {
  const ctx = new GuardContext();
  const o = obj(ctx, raw, 'admission decision list');
  return {
    decisions: arr(ctx, o, 'decisions', (c, entry) => parseAdmissionDecisionItem(entry)),
    generated_at: str(ctx, o, 'generated_at'),
  };
}

export function parseAdmissionPolicyResponse(raw: unknown): AdmissionPolicyResponse {
  const ctx = new GuardContext();
  const o = obj(ctx, raw, 'admission policy');
  return {
    policy: parseAdmissionPolicy(o['policy']),
    generated_at: str(ctx, o, 'generated_at'),
  };
}

export function parseNotificationListResponse(raw: unknown): NotificationListResponseView {
  const ctx = new GuardContext();
  const o = obj(ctx, raw, 'notification list');
  return {
    generated_at: str(ctx, o, 'generated_at'),
    notifications: arr(ctx, o, 'notifications', (c, entry) => parseNotificationRecord(entry)),
    count: num(ctx, o, 'count'),
    total: num(ctx, o, 'total'),
    limit: num(ctx, o, 'limit'),
    offset: num(ctx, o, 'offset'),
  };
}

export function parseBackupStatusListResponse(raw: unknown): BackupStatusListResponse {
  const ctx = new GuardContext();
  const o = obj(ctx, raw, 'backup status list');
  return {
    users: arr(ctx, o, 'users', (c, entry) => parseBackupUserStatus(entry)),
    retention: parseRetentionPolicy(o['retention']),
    generated_at: str(ctx, o, 'generated_at'),
  };
}

export function parseMediaStatusResponse(raw: unknown): MediaStatusResponse {
  const ctx = new GuardContext();
  const o = obj(ctx, raw, 'media status');
  return {
    services: arr(ctx, o, 'services', (c, entry) => parseMediaServiceStatus(entry)),
    download_queue: arr(ctx, o, 'download_queue', (c, entry) => parseDownloadQueueItem(entry)),
    last_throttling_plan:
      o['last_throttling_plan'] === null
        ? null
        : parseThrottlingPlan(o['last_throttling_plan']),
    generated_at: str(ctx, o, 'generated_at'),
  };
}

/* ------------------------------------------------------------------ */
/* Auth gateway (SPR2-A6-08; live-probed SPR2-A0-07 shapes)            */
/* ------------------------------------------------------------------ */

/** `GET /api/v1/health` posture subset. `status` must be exactly `ok` (the
 *  API answers a degraded health as a 503 envelope, never a 200 with another
 *  status). `auth_enabled` ABSENT → `false` (the server-side legacy default:
 *  a pre-gateway API has no gate); PRESENT but non-boolean → drift, fail
 *  closed (an ambiguous posture must never be read as "no sign-in needed"). */
export function parseHealthPosture(raw: unknown): HealthPostureView {
  const ctx = new GuardContext();
  const o = obj(ctx, raw, 'health');
  const status = o['status'];
  if (status !== 'ok') fail(ctx, 'status', "'ok'", status);
  const authEnabled = 'auth_enabled' in o ? bool(ctx, o, 'auth_enabled') : false;
  const note = 'auth_posture_note' in o ? nullableStr(ctx, o, 'auth_posture_note') : null;
  return {
    service: str(ctx, o, 'service'),
    api_version: str(ctx, o, 'api_version'),
    status: 'ok',
    time: str(ctx, o, 'time'),
    auth_enabled: authEnabled,
    auth_posture_note: note,
  };
}

/** `POST /api/v1/auth/login` 200. The failure messages of this guard NEVER
 *  echo `access_token` (a drifted token value must not reach an error
 *  banner): the token field is checked without the generic value-echoing
 *  helper. `token_type` is pinned to the exact `Bearer` literal. */
export function parseLoginResponse(raw: unknown): LoginResponseView {
  const ctx = new GuardContext();
  if (typeof raw !== 'object' || raw === null || Array.isArray(raw)) {
    // Value withheld: a non-object login body could BE a token.
    ctx.fail('login response: expected object (value withheld)');
    throw contractViolation(ctx.problems.join('; '));
  }
  const o = raw as Record<string, unknown>;
  const token = o['access_token'];
  if (typeof token !== 'string' || token.length === 0 || /\s/.test(token)) {
    ctx.fail('access_token: expected a non-empty whitespace-free string (value withheld)');
    throw contractViolation(ctx.problems.join('; '));
  }
  const tokenType = o['token_type'];
  if (tokenType !== 'Bearer') fail(ctx, 'token_type', "'Bearer'", tokenType);
  return {
    generated_at: str(ctx, o, 'generated_at'),
    subject: str(ctx, o, 'subject'),
    access_token: token,
    token_type: 'Bearer',
    created_at: str(ctx, o, 'created_at'),
    expires_at: str(ctx, o, 'expires_at'),
    device_label: nullableStr(ctx, o, 'device_label'),
  };
}

/** `POST /api/v1/auth/logout` 200 — `logged_out` pinned to literal `true`. */
export function parseLogoutResponse(raw: unknown): LogoutResponseView {
  const ctx = new GuardContext();
  const o = obj(ctx, raw, 'logout response');
  if (o['logged_out'] !== true) fail(ctx, 'logged_out', 'true', o['logged_out']);
  return {
    generated_at: str(ctx, o, 'generated_at'),
    logged_out: true,
    subject: str(ctx, o, 'subject'),
    revoked_at: nullableStr(ctx, o, 'revoked_at'),
  };
}
