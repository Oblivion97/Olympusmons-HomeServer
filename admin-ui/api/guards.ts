/**
 * Runtime shape guards for contract-mirrored types (SPR1-A6-01).
 *
 * The adapters validate every payload against the published contract shape
 * before it reaches a view — a malformed response becomes an
 * `ApiProblem('contract_violation', …)` instead of silently rendering wrong
 * state (fail closed, matching the platform's guard philosophy).
 *
 * These guards validate exactly what the published contracts define:
 * enum membership, field presence and primitive types. They deliberately do
 * NOT enforce invariants the engine owns (e.g. allocation sum rules) — the
 * UI displays, it does not re-adjudicate.
 *
 * ⚠️ PRE-API-SPEC DRAFT — Phase 5 must reconcile or amend.
 */

import { contractViolation } from './errors';
import {
  ADMISSION_OUTCOMES,
  ADMISSION_REASON_CODES,
  BACKUP_CAPABILITIES,
  CROSS_USER_GRANT_CAPABILITIES,
  MEDIA_CAPABILITIES,
  PROTECTION_ACTION_ORDER,
  THRESHOLD_LEVELS,
  VOLUME_STATES,
  type AdmissionDecisionItem,
  type AdmissionDecisionView,
  type AdmissionPolicyView,
  type AdmissionReasonView,
  type ActiveStreamView,
  type AlertRecordView,
  type AlertSeverity,
  type AllocationSummary,
  type AlternativeOptionView,
  type AuditCategory,
  type AuditEvent,
  type BackupAccessGrantView,
  type BackupUserStatusView,
  type DownloadQueueItemView,
  type FileLocationRecord,
  type InventoryCoverage,
  type MediaServiceStatusView,
  type MetricStatus,
  type MountSafetyDecisionView,
  type MountSafetyReason,
  type ReadingView,
  type RetentionPolicyView,
  type RoleView,
  type ThrottlingPlanView,
  type ThrottlingStepView,
  type ThresholdBehaviors,
  type ThresholdDecisionView,
  type ThresholdLevel,
  type VolumeRecord,
  type VolumeState,
  type WorkloadClass,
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

const AUDIT_CATEGORIES: readonly AuditCategory[] = [
  'discovery',
  'lifecycle',
  'allocation',
  'custom',
] as const;

export function parseAuditEvent(raw: unknown): AuditEvent {
  const ctx = new GuardContext();
  const o = obj(ctx, raw, 'audit event');
  return {
    id: num(ctx, o, 'id'),
    occurred_at: str(ctx, o, 'occurred_at'),
    actor: str(ctx, o, 'actor'),
    category: enumOf<AuditCategory>(ctx, o['category'], 'category', AUDIT_CATEGORIES),
    volume_id: nullableNum(ctx, o, 'volume_id'),
    event: str(ctx, o, 'event'),
    details: jsonValue(ctx, o['details'], 'details'),
  };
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
  return {
    role: str(ctx, o, 'role') as RoleView['role'],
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
  return {
    kind,
    detail: str(ctx, o, 'detail'),
    max_bitrate_kbps: nullableNum(ctx, o, 'max_bitrate_kbps'),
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
    folders: arr(ctx, o, 'folders', (c, entry) => obj(c, entry, 'folders[]') as never),
  };
}

/* ------------------------------------------------------------------ */
/* Media                                                              */
/* ------------------------------------------------------------------ */

export function parseMediaServiceStatus(raw: unknown): MediaServiceStatusView {
  const ctx = new GuardContext();
  const o = obj(ctx, raw, 'media service');
  return {
    service: str(ctx, o, 'service') as MediaServiceStatusView['service'],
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
  return {
    outcome: enumOf(ctx, o['outcome'], 'outcome', ADMISSION_OUTCOMES),
    steps: arr(ctx, o, 'steps', (c, entry) => parseThrottlingStep(entry)),
    alternative: parseAlternativeOption(o['alternative']),
    retry_advisable: bool(ctx, o, 'retry_advisable'),
    reason_codes: strArray(ctx, o['reason_codes'], 'reason_codes'),
  };
}

/* ------------------------------------------------------------------ */
/* Storage Explorer                                                   */
/* ------------------------------------------------------------------ */

export function parseFileLocationRecord(raw: unknown): FileLocationRecord {
  const ctx = new GuardContext();
  const o = obj(ctx, raw, 'file');
  const ownership = obj(ctx, o['ownership'], 'ownership');
  const refs = obj(ctx, o['active_references'], 'active_references');
  return {
    display_name: str(ctx, o, 'display_name'),
    path: str(ctx, o, 'path'),
    volume_key: str(ctx, o, 'volume_key'),
    drive_friendly_name: nullableStr(ctx, o, 'drive_friendly_name'),
    fs_uuid: nullableStr(ctx, o, 'fs_uuid'),
    partition_uuid: nullableStr(ctx, o, 'partition_uuid'),
    mount_point: nullableStr(ctx, o, 'mount_point'),
    ownership: {
      application: nullableStr(ctx, ownership, 'application'),
      user: nullableStr(ctx, ownership, 'user'),
    },
    size_bytes: nullableNum(ctx, o, 'size_bytes'),
    allocated_bytes: nullableNum(ctx, o, 'allocated_bytes'),
    last_verified_at: nullableStr(ctx, o, 'last_verified_at'),
    active_references: {
      reads: num(ctx, refs, 'reads'),
      writes: num(ctx, refs, 'writes'),
    },
  };
}

export function parseInventoryCoverage(raw: unknown): InventoryCoverage {
  const ctx = new GuardContext();
  const o = obj(ctx, raw, 'coverage');
  return {
    last_scan_at: nullableStr(ctx, o, 'last_scan_at'),
    last_reconciled_at: nullableStr(ctx, o, 'last_reconciled_at'),
    state: enumOf(ctx, o['state'], 'state', ['current', 'stale', 'unknown'] as const),
  };
}

/* ------------------------------------------------------------------ */
/* Alerts                                                             */
/* ------------------------------------------------------------------ */

export function parseAlertRecord(raw: unknown): AlertRecordView {
  const ctx = new GuardContext();
  const o = obj(ctx, raw, 'alert');
  return {
    id: str(ctx, o, 'id'),
    occurred_at: str(ctx, o, 'occurred_at'),
    category: str(ctx, o, 'category'),
    severity: enumOf<AlertSeverity>(ctx, o['severity'], 'severity', [
      'info',
      'notice',
      'warning',
      'critical',
    ] as const),
    subject: str(ctx, o, 'subject'),
    message: str(ctx, o, 'message'),
    acknowledged: bool(ctx, o, 'acknowledged'),
    references_volume_key: nullableStr(ctx, o, 'references_volume_key'),
  };
}
