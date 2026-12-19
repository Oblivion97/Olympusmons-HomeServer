/**
 * Contract-type round-trip tests (SPR1-A6-01).
 *
 * Acceptance criterion: fixtures shaped after the published contracts survive
 * parse → serialize → re-parse with identical values, invalid payloads fail
 * closed, and enum/vocabulary inventories match the published sources exactly.
 */

import { describe, expect, it } from 'vitest';
import { MockAdapter } from '../../api/adapters/mock';
import {
  buildAdmissionDecisions,
  buildAdmissionPolicy,
  buildAlerts,
  buildBackupUsers,
  buildFileInventory,
  buildIdentityOverview,
  buildRetentionPolicy,
  buildVolumes,
} from '../../api/adapters/fixtures';
import {
  parseAdmissionDecisionItem,
  parseAdmissionPolicy,
  parseAlertRecord,
  parseBackupAccessGrant,
  parseBackupUserStatus,
  parseFileLocationRecord,
  parseRetentionPolicy,
  parseRoleView,
  parseVolumeRecord,
} from '../../api/guards';
import {
  ADMISSION_REASON_CODES,
  ADMISSION_OUTCOMES,
  BACKUP_CAPABILITIES,
  CROSS_USER_GRANT_CAPABILITIES,
  DEFAULT_WORKLOAD_PRIORITY_ORDER,
  MEDIA_CAPABILITIES,
  PROTECTION_ACTION_ORDER,
  THRESHOLD_BEHAVIORS_BY_LEVEL,
  THRESHOLD_LEVELS,
  VOLUME_STATES,
  VOLUME_TRANSITIONS,
} from '../../api/types';
import { ApiProblem } from '../../api/errors';

function roundTrip<T>(parse: (raw: unknown) => T, value: T): T {
  const first = parse(JSON.parse(JSON.stringify(value)));
  const second = parse(JSON.parse(JSON.stringify(first)));
  return second;
}

describe('storage registry contract (storage/registry.py v1)', () => {
  it('mirrors the five registry states and nine transitions verbatim', () => {
    expect(VOLUME_STATES).toEqual([
      'unregistered',
      'pending',
      'registered',
      'unavailable',
      'eject_pending',
    ]);
    expect(VOLUME_TRANSITIONS).toHaveLength(9);
    expect(VOLUME_TRANSITIONS.map((t) => `${t.from} --${t.action}--> ${t.to}`)).toEqual([
      'unregistered --request_registration--> pending',
      'pending --approve--> registered',
      'pending --reject--> unregistered',
      'registered --mark_unavailable--> unavailable',
      'unavailable --mark_reavailable--> registered',
      'registered --request_eject--> eject_pending',
      'eject_pending --cancel_eject--> registered',
      'eject_pending --mark_unavailable--> unavailable',
      'eject_pending --complete_eject_deregister--> unregistered',
    ]);
  });

  it('round-trips every volume fixture through parse/serialize/parse', () => {
    for (const volume of buildVolumes()) {
      const parsed = parseVolumeRecord(JSON.parse(JSON.stringify(volume)));
      expect(parsed).toEqual(volume);
      expect(roundTrip(parseVolumeRecord, parsed)).toEqual(volume);
    }
  });

  it('rejects a volume state outside the registry CHECK constraint', () => {
    const bad = { ...buildVolumes()[0], state: 'formatting' };
    expect(() => parseVolumeRecord(bad)).toThrow(ApiProblem);
    expect(() => parseVolumeRecord(bad)).toThrow(/state/);
  });

  it('rejects a volume missing contract fields (fail closed)', () => {
    const partial = { volume_key: 'fs:x', state: 'registered' };
    expect(() => parseVolumeRecord(partial)).toThrow(ApiProblem);
  });
});

describe('threshold contract (storage/thresholds.py)', () => {
  it('mirrors the _BEHAVIORS_BY_LEVEL matrix including allow_existing_streams', () => {
    expect(THRESHOLD_LEVELS).toEqual([
      'ok',
      'notice',
      'warning',
      'critical',
      'protection',
      'emergency',
    ]);
    // ok level: all behaviors off except the always-true stream preservation.
    expect(THRESHOLD_BEHAVIORS_BY_LEVEL.ok).toEqual({
      show_capacity_trend: false,
      notify_admins: false,
      forecast_exhaustion: false,
      require_reserve_check: false,
      pause_new_downloads: false,
      block_new_allocations: false,
      stop_nonessential_writes: false,
      protect_headroom: false,
      allow_existing_streams: true,
    });
    // warning: §7.4 "notify administrators; forecast exhaustion".
    expect(THRESHOLD_BEHAVIORS_BY_LEVEL.warning.notify_admins).toBe(true);
    expect(THRESHOLD_BEHAVIORS_BY_LEVEL.warning.forecast_exhaustion).toBe(true);
    expect(THRESHOLD_BEHAVIORS_BY_LEVEL.warning.require_reserve_check).toBe(false);
    // protection: §7.4 "pause new downloads; block new allocations".
    expect(THRESHOLD_BEHAVIORS_BY_LEVEL.protection.pause_new_downloads).toBe(true);
    expect(THRESHOLD_BEHAVIORS_BY_LEVEL.protection.block_new_allocations).toBe(true);
    expect(THRESHOLD_BEHAVIORS_BY_LEVEL.protection.stop_nonessential_writes).toBe(false);
    // emergency: adds stop_nonessential_writes + protect_headroom.
    expect(THRESHOLD_BEHAVIORS_BY_LEVEL.emergency.stop_nonessential_writes).toBe(true);
    expect(THRESHOLD_BEHAVIORS_BY_LEVEL.emergency.protect_headroom).toBe(true);
    // No threshold ever stops an existing stream.
    for (const level of THRESHOLD_LEVELS) {
      expect(THRESHOLD_BEHAVIORS_BY_LEVEL[level].allow_existing_streams).toBe(true);
    }
  });
});

describe('admission contract (monitoring/decision.py + policy.py)', () => {
  it('keeps the closed three-member outcome enum', () => {
    expect(ADMISSION_OUTCOMES).toEqual(['allow', 'allow_with_warning', 'temporarily_reject']);
  });

  it('mirrors the §9.2 protection-action order', () => {
    expect(PROTECTION_ACTION_ORDER).toEqual([
      'preserve_active_streams',
      'throttle_pause_background_downloads',
      'defer_library_and_maintenance',
      'throttle_non_critical_backup',
      'reject_new_streams',
      'notify_admin_sustained_pressure',
    ]);
  });

  it('mirrors the §9.3 default workload priority (sequence, not set)', () => {
    expect(DEFAULT_WORKLOAD_PRIORITY_ORDER).toEqual([
      'host_storage_safety',
      'existing_playback',
      'critical_backup',
      'new_playback_admission',
      'normal_backup',
      'media_downloads',
      'seeding',
      'maintenance',
    ]);
  });

  it('carries the complete stable reason-code vocabulary (30 codes)', () => {
    expect(ADMISSION_REASON_CODES).toHaveLength(30);
    expect(ADMISSION_REASON_CODES).toContain('policy_defaults_require_benchmark_evidence');
    expect(ADMISSION_REASON_CODES).toContain('metric_unknown');
    expect(ADMISSION_REASON_CODES).toContain('total_stream_cap_reached');
  });

  it('round-trips decision fixtures, snapshot included', () => {
    for (const item of buildAdmissionDecisions()) {
      const parsed = parseAdmissionDecisionItem(JSON.parse(JSON.stringify(item)));
      expect(parsed).toEqual(item);
    }
  });

  it('rejects recommended_actions that break the §9.2 order', () => {
    const item = JSON.parse(JSON.stringify(buildAdmissionDecisions()[0]));
    item.decision.recommended_actions = ['reject_new_streams', 'preserve_active_streams'];
    expect(() => parseAdmissionDecisionItem(item)).toThrow(/§9\.2 order/);
  });

  it('rejects an unknown reason code (vocabulary is closed)', () => {
    const item = JSON.parse(JSON.stringify(buildAdmissionDecisions()[0]));
    item.decision.reasons[0].code = 'made_up_code';
    expect(() => parseAdmissionDecisionItem(item)).toThrow(ApiProblem);
  });

  it('rejects an unknown reading that carries a value (readings.py rule)', () => {
    const item = JSON.parse(JSON.stringify(buildAdmissionDecisions()[0]));
    item.snapshot.disk_queue_depth = { status: 'unknown', value: 3 };
    expect(() => parseAdmissionDecisionItem(item)).toThrow(/never carries a value/);
  });

  it('round-trips the §9.4 policy defaults', () => {
    const policy = parseAdmissionPolicy(JSON.parse(JSON.stringify(buildAdmissionPolicy())));
    expect(policy.max_concurrent_direct_play_streams).toBe(2);
    expect(policy.max_concurrent_transcode_streams).toBe(0);
    expect(policy.max_total_streams).toBe(2);
    expect(policy.requires_benchmark_evidence).toBe(true);
    expect(policy.unknown_inputs_action).toBe('allow_with_warning');
  });
});

describe('identity contract (identity/model.py + grants.py)', () => {
  it('transcribes the §4 capability matrices', () => {
    expect(MEDIA_CAPABILITIES).toHaveLength(11);
    expect(BACKUP_CAPABILITIES).toHaveLength(11);
    expect(MEDIA_CAPABILITIES).toContain('view_limited_system_status');
    expect(BACKUP_CAPABILITIES).toContain('access_assigned_shared_folders');
  });

  it('keeps the cross-user capabilities grant-gated (no role holds them)', () => {
    expect(CROSS_USER_GRANT_CAPABILITIES).toEqual([
      'access_another_users_files',
      'delete_another_users_data',
    ]);
    for (const role of buildIdentityOverview().roles) {
      expect(role.media_capabilities.some((c) => CROSS_USER_GRANT_CAPABILITIES.includes(c))).toBe(false);
      expect(role.backup_capabilities.some((c) => CROSS_USER_GRANT_CAPABILITIES.includes(c))).toBe(false);
    }
  });

  it('round-trips role rows and validates capability ids', () => {
    for (const role of buildIdentityOverview().roles) {
      expect(parseRoleView(JSON.parse(JSON.stringify(role)))).toEqual(role);
    }
  });

  it('rejects a role carrying a foreign-domain capability', () => {
    const role = JSON.parse(JSON.stringify(buildIdentityOverview().roles[1]));
    role.backup_capabilities = ['stream']; // a media-domain id in the backup list
    expect(() => parseRoleView(role)).toThrow(/backup-domain capability/);
  });

  it('round-trips grants and enforces subject ≠ owner', () => {
    for (const grant of buildIdentityOverview().grants) {
      expect(parseBackupAccessGrant(JSON.parse(JSON.stringify(grant)))).toEqual(grant);
    }
    const bad = JSON.parse(JSON.stringify(buildIdentityOverview().grants[0]));
    bad.data_owner_user = bad.subject_user;
    expect(() => parseBackupAccessGrant(bad)).toThrow(/must differ/);
  });

  it('rejects a grant carrying a non-grant capability', () => {
    const bad = JSON.parse(JSON.stringify(buildIdentityOverview().grants[0]));
    bad.capabilities = ['manage_quotas_and_retention'];
    expect(() => parseBackupAccessGrant(bad)).toThrow(ApiProblem);
  });
});

describe('backup contract (backup/policy.py)', () => {
  it('round-trips user statuses with fail-closed versioning defaults', () => {
    for (const user of buildBackupUsers()) {
      expect(parseBackupUserStatus(JSON.parse(JSON.stringify(user)))).toEqual(user);
    }
    const [first] = buildBackupUsers();
    const folder = first?.folders[0];
    expect(folder?.versioning.versioning_type).toBe('trashcan');
    expect(folder?.versioning.cleanout_days).toBe(0);
    expect(folder?.bidirectional_deletion_opt_in).toBe(false);
  });

  it('keeps retention approval attribution mandatory', () => {
    const retention = parseRetentionPolicy(JSON.parse(JSON.stringify(buildRetentionPolicy())));
    expect(retention?.approved_by).toBe('platform-administrator');
    expect(retention?.reason).not.toBe('');
    expect(retention?.keep_last_versions).toBeGreaterThanOrEqual(1);
  });
});

describe('explorer + alerts envelopes', () => {
  it('round-trips file records with identity fields (§7.6)', () => {
    for (const file of buildFileInventory()) {
      const parsed = parseFileLocationRecord(JSON.parse(JSON.stringify(file)));
      expect(parsed).toEqual(file);
      expect(parsed.volume_key).toMatch(/^(fs|part|hw):/);
    }
  });

  it('round-trips alert records with the four severities', () => {
    for (const alert of buildAlerts()) {
      expect(parseAlertRecord(JSON.parse(JSON.stringify(alert)))).toEqual(alert);
    }
    const bad = JSON.parse(JSON.stringify(buildAlerts()[0]));
    bad.severity = 'catastrophic';
    expect(() => parseAlertRecord(bad)).toThrow(ApiProblem);
  });
});

describe('mock adapter behavior', () => {
  it('serves all read endpoints from fixtures', async () => {
    const adapter = new MockAdapter();
    const volumes = await adapter.request<{ volumes: unknown[] }>('/api/v1/volumes');
    expect(volumes.volumes).toHaveLength(6);
    const detail = await adapter.request<Record<string, unknown>>(
      '/api/v1/volumes/fs%3A3f2a9c1d5e7b4062',
    );
    expect(detail['allocation']).not.toBeNull();
    expect(detail['thresholds']).not.toBeNull();
  });

  it('fails closed on unknown volumes and unknown endpoints', async () => {
    const adapter = new MockAdapter();
    await expect(adapter.request('/api/v1/volumes/fs:missing')).rejects.toThrow(ApiProblem);
    await expect(adapter.request('/api/v1/does-not-exist')).rejects.toThrow(/not_found|Unknown endpoint/);
  });

  it('returns deep copies (callers cannot mutate the seed data)', async () => {
    const adapter = new MockAdapter();
    const first = await adapter.request<{ volumes: Array<Record<string, unknown>> }>(
      '/api/v1/volumes',
    );
    first.volumes[0]!['state'] = 'unavailable';
    const second = await adapter.request<{ volumes: Array<Record<string, unknown>> }>(
      '/api/v1/volumes',
    );
    expect(second.volumes[0]!['state']).toBe('registered');
  });
});
