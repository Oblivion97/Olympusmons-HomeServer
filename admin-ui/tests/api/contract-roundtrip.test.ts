/**
 * Contract-type round-trip tests (SPR1-A6-01, reconciled SPR2-A6-02).
 *
 * Acceptance criterion: fixtures shaped after the published contracts survive
 * parse → serialize → re-parse with identical values, invalid payloads fail
 * closed, and enum/vocabulary inventories match the published sources exactly.
 * SPR2-A6-02: every pin is against the RECONCILED contract
 * (controlplane/README.md §3 route inventory + §4 reconciliation Q1–Q13), and
 * the five LOW-2 guard gaps (SPR1-A8-02) each have a rejection test.
 */

import { describe, expect, it } from 'vitest';
import { MockAdapter } from '../../api/adapters/mock';
import {
  buildAdmissionDecisions,
  buildAdmissionPolicy,
  buildBackupUsers,
  buildDependencies,
  buildDependencyAuditEvents,
  buildFileInventory,
  buildIdentityCapabilities,
  buildIdentityRoles,
  buildLocateResult,
  buildNotifications,
  buildReconciliation,
  buildRetentionPolicy,
  buildVolumeAuditEvents,
  buildVolumes,
} from '../../api/adapters/fixtures';
import {
  parseAdmissionDecisionItem,
  parseAdmissionPolicy,
  parseAuditEvent,
  parseAuditResponse,
  parseBackupAccessGrant,
  parseBackupUserStatus,
  parseDependencyListResponse,
  parseDependencyRecord,
  parseExplorerFileListResponse,
  parseExplorerReconciliationResponse,
  parseExplorerSearchResponse,
  parseFileRecord,
  parseIdentityCapabilitiesResponse,
  parseIdentityRolesResponse,
  parseMediaServiceStatus,
  parseNotificationListResponse,
  parseNotificationRecord,
  parseRetentionPolicy,
  parseRoleView,
  parseThrottlingPlan,
  parseVolumeDetailResponse,
  parseVolumeListResponse,
  parseVolumeRecord,
} from '../../api/guards';
import {
  ADMISSION_OUTCOMES,
  ADMISSION_REASON_CODES,
  BACKUP_CAPABILITIES,
  CROSS_USER_GRANT_CAPABILITIES,
  DEFAULT_WORKLOAD_PRIORITY_ORDER,
  DEPENDENCY_CATEGORIES,
  DEPENDENCY_STATUSES,
  MEDIA_CAPABILITIES,
  MEDIA_SERVICE_NAMES,
  NOTIFICATION_RULE_SOURCES,
  NOTIFICATION_SEVERITIES,
  NOTIFICATION_STATES,
  PROTECTION_ACTION_ORDER,
  ROLE_IDS,
  THRESHOLD_BEHAVIORS_BY_LEVEL,
  THRESHOLD_LEVELS,
  VOLUME_STATES,
  VOLUME_TRANSITIONS,
  type AlternativeOptionView,
  type BackupAccessGrantView,
  type MediaServiceStatusView,
} from '../../api/types';
import { ApiProblem } from '../../api/errors';

/** The package's redaction placeholder (ADR-0005; monitoring/alerts.py). */
const REDACTED = '[redacted]';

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

describe('reconciled volume envelopes (controlplane/models.py)', () => {
  it('pins the volume-list envelope: complete array + generated_at + count (C8)', () => {
    const adapter = new MockAdapter();
    return adapter.request<Record<string, unknown>>('/api/v1/volumes').then((raw) => {
      const parsed = parseVolumeListResponse(raw);
      expect(parsed.count).toBe(parsed.volumes.length);
      expect(parsed.count).toBe(6);
      expect(typeof parsed.generated_at).toBe('string');
      expect(roundTrip(parseVolumeListResponse, parsed)).toEqual(parsed);
    });
  });

  it('rejects a volume-list response missing the reconciled count field', () => {
    expect(() =>
      parseVolumeListResponse({ volumes: [], generated_at: 'x' }),
    ).toThrow(/count/);
  });

  it('volume detail: thresholds/guard always null, allocation null on unknown capacity (Q4/C5)', async () => {
    const adapter = new MockAdapter();
    const known = parseVolumeDetailResponse(
      await adapter.request('/api/v1/volumes/fs%3A3f2a9c1d5e7b4062'),
    );
    expect(known.thresholds).toBeNull(); // no telemetry path (Q4)
    expect(known.guard).toBeNull(); // no mount-probe path (Q4)
    expect(known.allocation).not.toBeNull();
    expect(known.allocation?.total_budget).toBe(1_600_000_000_000);

    // No inline audit anymore — the merged /audit surface replaced it (§4).
    expect('audit' in known).toBe(false);

    const unknownCapacity = parseVolumeDetailResponse(
      await adapter.request('/api/v1/volumes/fs%3A9e8d7c6b50a41322'),
    );
    expect(unknownCapacity.volume.capacity_bytes).toBeNull();
    expect(unknownCapacity.allocation).toBeNull(); // budgets refused → honest null
  });
});

describe('threshold vocabulary (storage/thresholds.py — mirrored, not served)', () => {
  it('mirrors the _BEHAVIORS_BY_LEVEL matrix including allow_existing_streams', () => {
    expect(THRESHOLD_LEVELS).toEqual([
      'ok',
      'notice',
      'warning',
      'critical',
      'protection',
      'emergency',
    ]);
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
    expect(THRESHOLD_BEHAVIORS_BY_LEVEL.warning.notify_admins).toBe(true);
    expect(THRESHOLD_BEHAVIORS_BY_LEVEL.warning.forecast_exhaustion).toBe(true);
    expect(THRESHOLD_BEHAVIORS_BY_LEVEL.protection.pause_new_downloads).toBe(true);
    expect(THRESHOLD_BEHAVIORS_BY_LEVEL.protection.block_new_allocations).toBe(true);
    expect(THRESHOLD_BEHAVIORS_BY_LEVEL.emergency.stop_nonessential_writes).toBe(true);
    expect(THRESHOLD_BEHAVIORS_BY_LEVEL.emergency.protect_headroom).toBe(true);
    for (const level of THRESHOLD_LEVELS) {
      expect(THRESHOLD_BEHAVIORS_BY_LEVEL[level].allow_existing_streams).toBe(true);
    }
  });
});

describe('dependency contract (§7.9 registry — reconciled Q6)', () => {
  it('pins the six categories and three statuses', () => {
    expect(DEPENDENCY_CATEGORIES).toEqual([
      'active_read',
      'active_write',
      'stored_content',
      'application_data',
      'service_reference',
      'system_reference',
    ]);
    expect(DEPENDENCY_STATUSES).toEqual(['ok', 'stale', 'unknown']);
  });

  it('round-trips dependency fixtures in the real to_dict() shape', () => {
    for (const record of buildDependencies('fs:2b4d6f8a13579bdf')) {
      const parsed = parseDependencyRecord(JSON.parse(JSON.stringify(record)));
      expect(parsed).toEqual(record);
      expect(roundTrip(parseDependencyRecord, parsed)).toEqual(record);
    }
  });

  it('uses the reconciled field names (dependency_id, last_seen, resolved_at)', () => {
    const [record] = buildDependencies('fs:2b4d6f8a13579bdf');
    expect(record).toBeDefined();
    expect(typeof record!.dependency_id).toBe('number');
    expect('last_seen' in record!).toBe(true);
    expect('last_seen_at' in record!).toBe(false); // draft name replaced (Q6)
    expect('resolved_at' in record!).toBe(true);
    expect('type' in record!).toBe(false); // draft-only field removed
  });

  it('rejects an unknown category or status (closed vocabularies)', () => {
    const bad = JSON.parse(JSON.stringify(buildDependencies('fs:2b4d6f8a13579bdf')[0]));
    bad.category = 'occupation';
    expect(() => parseDependencyRecord(bad)).toThrow(/category/);
    const badStatus = JSON.parse(
      JSON.stringify(buildDependencies('fs:2b4d6f8a13579bdf')[0]),
    );
    badStatus.status = 'open'; // the old draft value is NOT a contract value
    expect(() => parseDependencyRecord(badStatus)).toThrow(/status/);
  });

  it('pins the dependency-list envelope (volume_key, count, generated_at)', async () => {
    const adapter = new MockAdapter();
    const raw = await adapter.request('/api/v1/volumes/fs%3A2b4d6f8a13579bdf/dependencies');
    const parsed = parseDependencyListResponse(raw);
    expect(parsed.volume_key).toBe('fs:2b4d6f8a13579bdf');
    expect(parsed.count).toBe(parsed.dependencies.length);
    expect(parsed.count).toBe(3);
  });
});

describe('audit contract (both registries, merged — reconciled amendment)', () => {
  it('keeps categories FREE-FORM: unknown categories are displayable data, not violations', () => {
    // The published registries write `eject` and `dependency` beyond the
    // original DDL-comment set (controlplane/README.md §4 amendment).
    for (const event of [...buildVolumeAuditEvents(), ...buildDependencyAuditEvents()]) {
      const parsed = parseAuditEvent(JSON.parse(JSON.stringify(event)));
      expect(parsed).toEqual(event);
    }
    const arbitrary = {
      source: 'volume_registry',
      id: 999,
      occurred_at: '2026-12-19T10:00:00Z',
      actor: 'someone',
      category: 'a_category_nobody_has_seen_yet',
      volume_id: 1,
      event: 'future_event',
      details: {},
    };
    expect(parseAuditEvent(arbitrary).category).toBe('a_category_nobody_has_seen_yet');
  });

  it('discriminates the two sources: volume_id vs volume_key', () => {
    const volumeEvent = parseAuditEvent(buildVolumeAuditEvents()[0]);
    expect(volumeEvent.source).toBe('volume_registry');
    expect('volume_id' in volumeEvent).toBe(true);
    const dependencyEvent = parseAuditEvent(buildDependencyAuditEvents()[0]);
    expect(dependencyEvent.source).toBe('dependency_registry');
    expect('volume_key' in dependencyEvent).toBe(true);
  });

  it('rejects a missing/unknown source and a non-object details payload', () => {
    expect(() => parseAuditEvent({ ...buildVolumeAuditEvents()[0], source: 'elsewhere' })).toThrow(
      /source/,
    );
    expect(() =>
      parseAuditEvent({ ...buildVolumeAuditEvents()[0], source: undefined }),
    ).toThrow(ApiProblem);
    expect(() =>
      parseAuditEvent({ ...buildVolumeAuditEvents()[0], details: 'not-json' }),
    ).toThrow(/details/);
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

  it('round-trips decision fixtures, snapshot included (Q5: snapshot beside decision)', () => {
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

  it('round-trips the §9.4 policy defaults (17 mirrored fields — workload_priority is exposed separately, LOW-3)', () => {
    const policy = parseAdmissionPolicy(JSON.parse(JSON.stringify(buildAdmissionPolicy())));
    expect(policy.max_concurrent_direct_play_streams).toBe(2);
    expect(policy.max_concurrent_transcode_streams).toBe(0);
    expect(policy.max_total_streams).toBe(2);
    expect(policy.requires_benchmark_evidence).toBe(true);
    expect(policy.unknown_inputs_action).toBe('allow_with_warning');
    // LOW-3 field-count pin: the UI view mirrors 17 of the engine's 18
    // AdmissionPolicy fields — `workload_priority` is deliberately exposed
    // separately as DEFAULT_WORKLOAD_PRIORITY_ORDER.
    expect(Object.keys(policy)).toHaveLength(17);
    expect('workload_priority' in policy).toBe(false);
    expect(DEFAULT_WORKLOAD_PRIORITY_ORDER).toHaveLength(8);
  });
});

describe('identity contract (identity/model.py via controlplane models)', () => {
  it('keeps the closed six-role id set', () => {
    expect(ROLE_IDS).toEqual([
      'platform_administrator',
      'media_administrator',
      'backup_administrator',
      'general_media_user',
      'general_backup_user',
      'read_only_operator',
    ]);
  });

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
    for (const role of buildIdentityRoles().roles) {
      expect(role.media_capabilities.some((c) => CROSS_USER_GRANT_CAPABILITIES.includes(c))).toBe(
        false,
      );
      expect(role.backup_capabilities.some((c) => CROSS_USER_GRANT_CAPABILITIES.includes(c))).toBe(
        false,
      );
    }
  });

  it('round-trips the reconciled roles response (role_id, sorted sets, grant_rule)', () => {
    const response = buildIdentityRoles();
    const parsed = parseIdentityRolesResponse(JSON.parse(JSON.stringify(response)));
    expect(parsed).toEqual(response);
    expect(parsed.roles.map((r) => r.role_id)).toEqual(ROLE_IDS);
    for (const role of parsed.roles) {
      expect([...role.media_capabilities]).toEqual([...role.media_capabilities].sort());
      expect([...role.backup_capabilities]).toEqual([...role.backup_capabilities].sort());
    }
    expect(parsed.grant_rule).toContain('explicit, logged and auditable');
  });

  it('LOW-2 fix: rejects a role id outside the six §6 roles (no unchecked cast)', () => {
    const role = JSON.parse(JSON.stringify(buildIdentityRoles().roles[1]));
    role.role_id = 'superuser';
    expect(() => parseRoleView(role)).toThrow(/role_id/);
  });

  it('rejects a role carrying a foreign-domain capability', () => {
    const role = JSON.parse(JSON.stringify(buildIdentityRoles().roles[1]));
    role.backup_capabilities = ['stream']; // a media-domain id in the backup list
    expect(() => parseRoleView(role)).toThrow(/backup-domain capability/);
  });

  it('round-trips grants and enforces subject ≠ owner (guard level; records not served yet)', () => {
    const grant: BackupAccessGrantView = {
      grant_id: 'grant-synthetic-001',
      subject_user: 'support-operator',
      data_owner_user: 'backup-user-2',
      capabilities: ['access_another_users_files'],
      issued_by: 'backup-administrator',
      issued_at: '2026-12-19T10:00:00Z',
      reason: 'Restore assistance (case 2026-12-synthetic).',
      revoked: false,
    };
    expect(parseBackupAccessGrant(JSON.parse(JSON.stringify(grant)))).toEqual(grant);
    const bad = JSON.parse(JSON.stringify(grant));
    bad.data_owner_user = bad.subject_user;
    expect(() => parseBackupAccessGrant(bad)).toThrow(/must differ/);
    const nonGrant = JSON.parse(JSON.stringify(grant));
    nonGrant.capabilities = ['manage_quotas_and_retention'];
    expect(() => parseBackupAccessGrant(nonGrant)).toThrow(ApiProblem);
  });

  it('serves the 38-cell §6 transcription with the two grant-gated cells', () => {
    const response = buildIdentityCapabilities();
    const parsed = parseIdentityCapabilitiesResponse(JSON.parse(JSON.stringify(response)));
    expect(parsed).toEqual(response);
    expect(parsed.cells).toHaveLength(38);
    expect(parsed.cells.filter((c) => c.domain === 'media')).toHaveLength(20);
    expect(parsed.cells.filter((c) => c.domain === 'backup')).toHaveLength(18);

    const grantGated = parsed.cells.filter((c) => c.requires_explicit_grant);
    expect(grantGated.map((c) => c.capability)).toEqual([
      'access_another_users_files',
      'delete_another_users_data',
    ]);
    for (const cell of grantGated) {
      expect(cell.granted_roles).toEqual([]);
    }

    // Every capability id belongs to its domain list; granted roles are real ids.
    for (const cell of parsed.cells) {
      if (cell.capability !== null) {
        const pool = cell.domain === 'media' ? MEDIA_CAPABILITIES : BACKUP_CAPABILITIES;
        expect(pool).toContain(cell.capability);
      }
      for (const role of cell.granted_roles) {
        expect(ROLE_IDS).toContain(role);
      }
    }
    expect(parsed.media_capabilities).toEqual([...MEDIA_CAPABILITIES].sort());
    expect(parsed.backup_capabilities).toEqual([...BACKUP_CAPABILITIES].sort());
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

  it('LOW-2 fix: rejects a folder entry that is not a full FolderPolicyView', () => {
    const user = JSON.parse(JSON.stringify(buildBackupUsers()[0]));
    user.folders = [{ name: 'just-a-name' }]; // shallow object — no longer accepted
    expect(() => parseBackupUserStatus(user)).toThrow(ApiProblem);
    const badVersioning = JSON.parse(JSON.stringify(buildBackupUsers()[0]));
    badVersioning.folders[0].versioning.versioning_type = 'zip-bomb';
    expect(() => parseBackupUserStatus(badVersioning)).toThrow(/versioning_type/);
  });

  it('keeps retention approval attribution mandatory', () => {
    const retention = parseRetentionPolicy(JSON.parse(JSON.stringify(buildRetentionPolicy())));
    expect(retention?.approved_by).toBe('platform-administrator');
    expect(retention?.reason).not.toBe('');
    expect(retention?.keep_last_versions).toBeGreaterThanOrEqual(1);
  });
});

describe('media contract (media/README.md + throttling.py)', () => {
  it('LOW-2 fix: rejects a service name outside the seven authored services', () => {
    const service: MediaServiceStatusView = {
      service: 'jellyfin',
      image: 'jellyfin/jellyfin:10.11.11',
      ports: ['8096/tcp (loopback)'],
      runtime_state: 'not_deployed',
    };
    expect(parseMediaServiceStatus(JSON.parse(JSON.stringify(service)))).toEqual(service);
    const bad = JSON.parse(JSON.stringify(service));
    bad.service = 'plex';
    expect(() => parseMediaServiceStatus(bad)).toThrow(/service/);
    expect(MEDIA_SERVICE_NAMES).toHaveLength(7);
  });

  it('LOW-2 fix: rejects throttling-plan reason codes outside the stable vocabulary', () => {
    const plan = {
      outcome: 'temporarily_reject',
      steps: [
        {
          action: 'reject_new_streams',
          detail: 'Caps exhausted.',
          workload_class: 'new_playback_admission',
          priority_rank: 4,
        },
      ],
      alternative: null,
      retry_advisable: true,
      reason_codes: ['total_stream_cap_reached'],
    };
    expect(parseThrottlingPlan(plan)).toBeDefined();
    const bad = JSON.parse(JSON.stringify(plan));
    bad.reason_codes = ['made_up_plan_reason'];
    expect(() => parseThrottlingPlan(bad)).toThrow(/stable vocabulary/);
  });
});

describe('alternative-option invariant (decision.py §9.4 — LOW-2 fix)', () => {
  const directPlay: AlternativeOptionView = {
    kind: 'direct_play',
    detail: 'Direct play is possible.',
    max_bitrate_kbps: null,
  };
  const lowerBitrate: AlternativeOptionView = {
    kind: 'lower_bitrate',
    detail: 'A lower-bitrate rendition exists.',
    max_bitrate_kbps: 8_000,
  };

  it('accepts engine-conforming alternatives', () => {
    const item = JSON.parse(JSON.stringify(buildAdmissionDecisions()[0]));
    item.decision.alternative = lowerBitrate;
    expect(parseAdmissionDecisionItem(item).decision.alternative).toEqual(lowerBitrate);
    const item2 = JSON.parse(JSON.stringify(buildAdmissionDecisions()[1]));
    item2.decision.alternative = directPlay;
    expect(parseAdmissionDecisionItem(item2).decision.alternative).toEqual(directPlay);
  });

  it('rejects a direct_play option that carries a bitrate ceiling', () => {
    const bad = JSON.parse(JSON.stringify(directPlay));
    bad.max_bitrate_kbps = 8_000;
    expect(() => parseAdmissionDecisionItem({
      decision: {
        outcome: 'allow',
        reasons: [{ code: 'within_envelope', detail: 'ok', subject: null }],
        recommended_actions: [],
        alternative: bad,
        retry_advisable: false,
      },
      snapshot: buildAdmissionDecisions()[0]!.snapshot,
      evaluated_at: '2026-12-19T18:00:00Z',
    })).toThrow(/direct_play/);
  });

  it('rejects a lower_bitrate option without a positive ceiling', () => {
    const base = {
      decision: {
        outcome: 'allow' as const,
        reasons: [{ code: 'within_envelope', detail: 'ok', subject: null }],
        recommended_actions: [] as string[],
        alternative: null as AlternativeOptionView | null,
        retry_advisable: false,
      },
      snapshot: buildAdmissionDecisions()[0]!.snapshot,
      evaluated_at: '2026-12-19T18:00:00Z',
    };
    const nullCeiling = { ...JSON.parse(JSON.stringify(lowerBitrate)), max_bitrate_kbps: null };
    expect(() =>
      parseAdmissionDecisionItem({ ...base, decision: { ...base.decision, alternative: nullCeiling } }),
    ).toThrow(/lower_bitrate/);
    const zeroCeiling = { ...JSON.parse(JSON.stringify(lowerBitrate)), max_bitrate_kbps: 0 };
    expect(() =>
      parseAdmissionDecisionItem({ ...base, decision: { ...base.decision, alternative: zeroCeiling } }),
    ).toThrow(/lower_bitrate/);
  });
});

describe('explorer + notification envelopes (RECONCILED SPR2-A0-06 shapes)', () => {
  it('round-trips FileRecord rows (§11: identity evidence required, POSIX paths)', () => {
    for (const file of buildFileInventory()) {
      const parsed = parseFileRecord(JSON.parse(JSON.stringify(file)));
      expect(parsed).toEqual(file);
      expect(roundTrip(parseFileRecord, parsed)).toEqual(file);
      expect(parsed.volume_key).toMatch(/^(fs|part|hw):/);
      expect(parsed.fs_uuid_seen_at_scan).not.toBe('');
      expect(parsed.path.startsWith('/')).toBe(true);
      expect(['media', 'backup', 'system']).toContain(parsed.category);
    }
  });

  it('rejects a file record without identity evidence or with a non-POSIX path', () => {
    const noEvidence = JSON.parse(JSON.stringify(buildFileInventory()[0]));
    noEvidence.fs_uuid_seen_at_scan = null; // §11: a scan without fs-UUID evidence is refused
    expect(() => parseFileRecord(noEvidence)).toThrow(/fs_uuid_seen_at_scan/);
    const windowsPath = JSON.parse(JSON.stringify(buildFileInventory()[0]));
    windowsPath.path = '\\srv\\media\\movie.mkv';
    expect(() => parseFileRecord(windowsPath)).toThrow(/absolute POSIX/);
    const relative = JSON.parse(JSON.stringify(buildFileInventory()[0]));
    relative.path = 'srv/media/movie.mkv';
    expect(() => parseFileRecord(relative)).toThrow(/absolute POSIX/);
  });

  it('pins the §11 locate kinds VERBATIM (probed SPR2-A0-06 API shapes)', () => {
    // ok — verified: nested record + volume info + registry answer + the
    // verified claim as contender (probed: reason identity_verified; the
    // model's ok carries its single claim in contenders).
    const ok = buildLocateResult('/srv/backup/users/backup-user-1/phone-photos/photo-batch-0001.jpg');
    expect(ok.result.kind).toBe('ok');
    expect(ok.query_path).toBe('/srv/backup/users/backup-user-1/phone-photos/photo-batch-0001.jpg');
    expect(ok.result.reason).toBe('identity_verified');
    expect(ok.result.volume_key).toBe('fs:7c1d3e5f9012ab34');
    expect(ok.result.volume?.friendly_name).toBe('Backup Drive Bravo');
    expect(ok.result.record?.path).toContain('photo-batch-0001.jpg');
    expect(ok.result.contenders).toEqual([
      { volume_key: 'fs:7c1d3e5f9012ab34', fs_uuid_seen_at_scan: '7c1d3e5f-9012-ab34-8c7d-665544332211' },
    ]);
    expect(parseExplorerSearchResponse(JSON.parse(JSON.stringify(ok)))).toEqual(ok);

    // identity_mismatch — swapped-disk scenario: NO drive named as the
    // answer (volume_key null), the claimant listed, the expected key +
    // info attached for context, and the single claim row attached as
    // EVIDENCE (probed storage/inventory.py behavior).
    const mismatch = buildLocateResult('/srv/media/library/movies/movie-sample-1080p.mkv');
    expect(mismatch.result.kind).toBe('identity_mismatch');
    expect(mismatch.result.reason).toBe('fs_uuid_mismatch_vs_expected');
    expect(mismatch.result.volume_key).toBeNull();
    expect(mismatch.result.record?.path).toBe('/srv/media/library/movies/movie-sample-1080p.mkv');
    expect(mismatch.result.contenders.length).toBe(1);
    expect(mismatch.result.expected_volume_key).toBe('fs:3f2a9c1d5e7b4062');
    expect(mismatch.result.volume?.volume_key).toBe('fs:3f2a9c1d5e7b4062');

    // identity_mismatch — contested path: every claimant named, NO record
    // (one claim is never privileged), probed reason verbatim.
    const contested = buildLocateResult('/srv/media/library/movies/contested-sample.mkv');
    expect(contested.result.kind).toBe('identity_mismatch');
    expect(contested.result.reason).toBe('path_claimed_by_multiple_volumes');
    expect(contested.result.record).toBeNull();
    expect(contested.result.contenders).toHaveLength(2);
    expect(new Set(contested.result.contenders.map((c) => c.volume_key)).size).toBe(2);

    // identity_unknown — expectation without fs UUID evidence: refused,
    // claim row attached as evidence (volume_key stays null).
    const unknown = buildLocateResult('/srv/pending/unknown-identity-sample.mkv');
    expect(unknown.result.kind).toBe('identity_unknown');
    expect(unknown.result.reason).toBe('expected_identity_has_no_fs_uuid');
    expect(unknown.result.volume_key).toBeNull();
    expect(unknown.result.record?.path).toBe('/srv/pending/unknown-identity-sample.mkv');
    expect(unknown.result.contenders).toHaveLength(1);
    expect(unknown.result.expected_volume_key).toBe('part:d4e5f6a7-3333-4444-5555-777788899999');
    expect(unknown.result.volume?.fs_uuid).toBeNull();

    // not_found — served VERBATIM (the reconciled 4-member vocabulary).
    const miss = buildLocateResult('/srv/media/library/movies/nowhere-sample.bin');
    expect(miss.result.kind).toBe('not_found');
    expect(miss.result.reason).toBe('no_inventory_row_for_path');
    expect(miss.result.volume_key).toBeNull();
    expect(miss.result.record).toBeNull();
    expect(miss.result.expected_volume_key).toBe('fs:3f2a9c1d5e7b4062');

    // The §7.6 expectation cannot be resolved outside registered mounts →
    // the API answers 404 unknown_volume (the mock mirrors it).
    expect(() => buildLocateResult('/mnt/external/nowhere.bin')).toThrow(ApiProblem);

    for (const result of [mismatch, contested, unknown, miss]) {
      expect(parseExplorerSearchResponse(JSON.parse(JSON.stringify(result)))).toEqual(result);
    }
  });

  it('rejects locate-shape drift: a refusal never names a drive; a contested never privileges one claim', () => {
    // The §7.6 gate as a shape rule on the nested shape: a non-ok kind
    // naming a volume_key (a GUESSED DRIVE — never served by the API)
    // fails closed.
    const guessedDrive = JSON.parse(JSON.stringify(buildLocateResult('/srv/media/library/movies/movie-sample-1080p.mkv')));
    guessedDrive.result.volume_key = 'fs:3f2a9c1d5e7b4062';
    expect(() => parseExplorerSearchResponse(guessedDrive)).toThrow(/never a guessed drive/);
    const unnamed = JSON.parse(JSON.stringify(buildLocateResult('/srv/media/library/movies/movie-sample-1080p.mkv')));
    unnamed.result.contenders = [];
    unnamed.result.record = null;
    expect(() => parseExplorerSearchResponse(unnamed)).toThrow(/contenders/);
    const unverified = JSON.parse(JSON.stringify(buildLocateResult('/srv/media/library/movies/movie-sample-1080p.mkv')));
    unverified.result.expected_volume_key = null;
    expect(() => parseExplorerSearchResponse(unverified)).toThrow(/expected_volume_key/);
    // A contested result (2+ claimants) carrying one claim's record →
    // contract_violation (one claim is never privileged).
    const contestedWithRecord = JSON.parse(JSON.stringify(buildLocateResult('/srv/media/library/movies/contested-sample.mkv')));
    contestedWithRecord.result.record = buildFileInventory()[1];
    expect(() => parseExplorerSearchResponse(contestedWithRecord)).toThrow(/never privileges/);
    // A record that does not echo the queried path → contract_violation.
    const foreignRecord = JSON.parse(JSON.stringify(buildLocateResult('/srv/media/library/movies/movie-sample-1080p.mkv')));
    foreignRecord.result.record.path = '/srv/elsewhere/other.mkv';
    expect(() => parseExplorerSearchResponse(foreignRecord)).toThrow(/must echo the queried path/);
    // ok without its verified record → contract_violation.
    const incomplete = JSON.parse(JSON.stringify(buildLocateResult('/srv/backup/users/backup-user-1/phone-photos/photo-batch-0001.jpg')));
    incomplete.result.record = null;
    expect(() => parseExplorerSearchResponse(incomplete)).toThrow(/kind ok/);
    // ok with mismatched volume info → contract_violation.
    const wrongInfo = JSON.parse(JSON.stringify(buildLocateResult('/srv/backup/users/backup-user-1/phone-photos/photo-batch-0001.jpg')));
    wrongInfo.result.volume.volume_key = 'fs:3f2a9c1d5e7b4062';
    expect(() => parseExplorerSearchResponse(wrongInfo)).toThrow(/kind ok: volume info/);
    // ok with a contender naming a DIFFERENT volume than the answer →
    // contract_violation (contradicts a verified answer).
    const withContenders = JSON.parse(JSON.stringify(buildLocateResult('/srv/backup/users/backup-user-1/phone-photos/photo-batch-0001.jpg')));
    withContenders.result.contenders = [{ volume_key: 'fs:x', fs_uuid_seen_at_scan: 'y' }];
    expect(() => parseExplorerSearchResponse(withContenders)).toThrow(/must name the answered volume/);
  });

  it('round-trips the reconciled §7.7 envelopes (nested volume info; single latest report)', () => {
    const files = buildFileInventory().filter((f) => f.volume_key === 'fs:7c1d3e5f9012ab34');
    const volumeFiles = {
      generated_at: '2026-12-19T18:30:00Z',
      volume: {
        volume_key: 'fs:7c1d3e5f9012ab34',
        friendly_name: 'Backup Drive Bravo',
        mount_point: '/srv/backup',
        fs_uuid: '7c1d3e5f-9012-ab34-8c7d-665544332211',
        state: 'registered',
      },
      files,
      count: files.length,
    };
    const parsedFiles = parseExplorerFileListResponse(JSON.parse(JSON.stringify(volumeFiles)));
    expect(parsedFiles).toEqual(volumeFiles);
    expect(parsedFiles.count).toBe(parsedFiles.files.length);

    // Unknown registry key → volume: null (honest C5, NOT an error).
    const unknownKey = {
      generated_at: '2026-12-19T18:30:00Z',
      volume: null,
      files: [],
      count: 0,
    };
    expect(parseExplorerFileListResponse(JSON.parse(JSON.stringify(unknownKey)))).toEqual(unknownKey);

    const report = buildReconciliation();
    const response = {
      generated_at: '2026-12-19T18:30:00Z',
      report,
      source: 'inventory_scan_applied audit event',
    };
    const parsedRecs = parseExplorerReconciliationResponse(JSON.parse(JSON.stringify(response)));
    expect(parsedRecs).toEqual(response);
    expect(parsedRecs.report?.drift.length).toBe(parsedRecs.report?.drift_total);
    expect(parsedRecs.report?.drift_truncated).toBe(false);
  });

  it('rejects reconciliation drift: verdict kinds, count consistency, truncation honesty', () => {
    const response = JSON.parse(JSON.stringify({
      generated_at: 'x',
      report: buildReconciliation(),
      source: 'inventory_scan_applied audit event',
    }));
    response.report.drift[0].kind = 'vanished';
    expect(() => parseExplorerReconciliationResponse(response)).toThrow(/kind/);
    response.report.drift[0].kind = 'changed';
    response.report.drift_total = 1; // smaller than the served list
    expect(() => parseExplorerReconciliationResponse(response)).toThrow(/drift_total/);
    response.report.drift_total = 2;
    response.report.drift_truncated = false;
    response.report.drift = response.report.drift.slice(0, 1); // 1 of 2, not truncated
    expect(() => parseExplorerReconciliationResponse(response)).toThrow(/when not truncated/);
  });

  it('accepts the honest unknown: report null with source null', () => {
    const noScan = { generated_at: '2026-12-19T18:30:00Z', report: null, source: null };
    expect(parseExplorerReconciliationResponse(JSON.parse(JSON.stringify(noScan)))).toEqual(noScan);
    const badSource = { generated_at: 'x', report: null, source: 'inventory_scan_applied audit event' };
    expect(() => parseExplorerReconciliationResponse(badSource)).toThrow(/honest unknown/);
  });

  it('round-trips notification records with the reconciled 3-member severity', () => {
    for (const notification of buildNotifications()) {
      const parsed = parseNotificationRecord(JSON.parse(JSON.stringify(notification)));
      expect(parsed).toEqual(notification);
      expect(roundTrip(parseNotificationRecord, parsed)).toEqual(notification);
    }
    const bad = JSON.parse(JSON.stringify(buildNotifications()[0]));
    bad.severity = 'notice'; // the old 4-member UI assumption is SUPERSEDED
    expect(() => parseNotificationRecord(bad)).toThrow(/severity/);
    const badState = JSON.parse(JSON.stringify(buildNotifications()[0]));
    badState.state = 'dismissed';
    expect(() => parseNotificationRecord(badState)).toThrow(/state/);
  });

  it('pins the notification vocabularies (SPR2-A0-05 reconciled shapes)', () => {
    expect(NOTIFICATION_SEVERITIES).toEqual(['info', 'warning', 'critical']);
    expect(NOTIFICATION_STATES).toEqual(['active', 'acknowledged', 'resolved']);
    expect(NOTIFICATION_RULE_SOURCES).toEqual([
      'backup',
      'host',
      'media',
      'monitoring',
      'storage',
    ]);
  });

  it('pins the ADR-0005 audience rule: sensitive parameters render [redacted], never raw', () => {
    // R7-1: the API serves message = record.render(Audience.GENERAL); job
    // identifiers and backup folder names are sensitive (monitoring/alerts.py)
    // and must appear redacted in the fixtures — the UI renders verbatim.
    for (const notification of buildNotifications()) {
      if (notification.code === 'backup_job_failed' || notification.code === 'backup_stale') {
        expect(notification.message).toContain(REDACTED);
        expect(notification.message).not.toMatch(/job=|folder: '/i);
      }
    }
    const failed = buildNotifications().find((n) => n.code === 'backup_job_failed');
    expect(failed?.message).toBe('Backup job failed: [redacted]');
  });

  it('pins the notification list envelope (count/total/limit/offset, ADR-0005 paging)', () => {
    const parsed = parseNotificationListResponse({
      generated_at: '2026-12-19T18:30:00Z',
      notifications: buildNotifications().slice(0, 2),
      count: 2,
      total: 8,
      limit: 2,
      offset: 0,
    });
    expect(parsed.count).toBe(2);
    expect(parsed.total).toBe(8);
    expect(roundTrip(parseNotificationListResponse, parsed)).toEqual(parsed);
    expect(() =>
      parseNotificationListResponse({
        generated_at: 'x',
        notifications: [],
        count: 0,
        limit: 10,
        offset: 0,
      }),
    ).toThrow(/total/); // the honest total is mandatory
  });
});

describe('mock adapter behavior (reconciled routes)', () => {
  it('serves the reconciled read-only surface from fixtures', async () => {
    const adapter = new MockAdapter();
    const volumes = await adapter.request<{ volumes: unknown[]; count: number }>(
      '/api/v1/volumes',
    );
    expect(volumes.volumes).toHaveLength(6);
    expect(volumes.count).toBe(6);

    const dependencies = await adapter.request<{ dependencies: unknown[]; count: number }>(
      '/api/v1/volumes/fs%3A2b4d6f8a13579bdf/dependencies',
    );
    expect(dependencies.count).toBe(3);

    const identity = await adapter.request<{ roles: unknown[]; grant_rule: string }>(
      '/api/v1/identity/roles',
    );
    expect(identity.roles).toHaveLength(6);
    expect(identity.grant_rule).toContain('auditable');
  });

  it('validates the state filter and fails closed on unknown volumes (mirrors the API)', async () => {
    const adapter = new MockAdapter();
    const filtered = await adapter.request<{ volumes: Array<{ state: string }> }>(
      '/api/v1/volumes',
      { query: { state: 'registered' } },
    );
    expect(filtered.volumes.every((v) => v.state === 'registered')).toBe(true);

    await expect(
      adapter.request('/api/v1/volumes', { query: { state: 'deleted' } }),
    ).rejects.toMatchObject({ code: 'validation_error' });
    await expect(adapter.request('/api/v1/volumes/fs:missing')).rejects.toMatchObject({
      code: 'unknown_volume',
    });
    await expect(
      adapter.request('/api/v1/volumes/fs:missing/dependencies'),
    ).rejects.toMatchObject({ code: 'unknown_volume' });
  });

  it('serves the notifications list with filters, paging and an exact total (SPR2-A0-05)', async () => {
    const adapter = new MockAdapter();
    const all = await adapter.request<{
      notifications: Array<{ id: number }>;
      count: number;
      total: number;
      limit: number;
      offset: number;
    }>('/api/v1/notifications');
    expect(all.total).toBe(12);
    expect(all.count).toBe(12);
    expect(all.limit).toBe(50); // the API default
    expect(all.offset).toBe(0);

    const filtered = await adapter.request<{
      notifications: Array<{ severity: string; source: string }>;
      count: number;
      total: number;
    }>('/api/v1/notifications', { query: { severity: 'critical', source: 'backup' } });
    expect(filtered.total).toBe(1);
    expect(filtered.notifications[0]?.source).toBe('backup');

    const stateFiltered = await adapter.request<{ total: number }>(
      '/api/v1/notifications',
      { query: { state: 'acknowledged' } },
    );
    expect(stateFiltered.total).toBe(1);

    // Paging: offset slice with the exact total (the honest-total mandate).
    const paged = await adapter.request<{ count: number; total: number; offset: number }>(
      '/api/v1/notifications',
      { query: { limit: '3', offset: '6' } },
    );
    expect(paged.total).toBe(12);
    expect(paged.count).toBe(3);
    expect(paged.offset).toBe(6);

    // Newest-first ordering.
    const order = await adapter.request<{ notifications: Array<{ created_at: string }> }>(
      '/api/v1/notifications',
      { query: { limit: '2' } },
    );
    const [firstItem, secondItem] = order.notifications;
    expect(firstItem).toBeDefined();
    expect(secondItem).toBeDefined();
    expect(firstItem!.created_at >= secondItem!.created_at).toBe(true);
  });

  it('validates notification filters and paging exactly like the live API', async () => {
    const adapter = new MockAdapter();
    // In-handler checks → validation_error (400), with the live messages.
    await expect(
      adapter.request('/api/v1/notifications', { query: { severity: 'notice' } }),
    ).rejects.toMatchObject({
      code: 'validation_error',
      message: expect.stringContaining('unknown notification severity'),
    });
    await expect(
      adapter.request('/api/v1/notifications', { query: { state: 'dismissed' } }),
    ).rejects.toMatchObject({
      code: 'validation_error',
      message: expect.stringContaining('unknown notification state'),
    });
    await expect(
      adapter.request('/api/v1/notifications', { query: { source: '   ' } }),
    ).rejects.toMatchObject({
      code: 'validation_error',
      message: expect.stringContaining('source filter must be a non-empty string'),
    });
    // FastAPI Query constraints → bad_request (400), "request does not match
    // the API contract" (the same mapping the LOW-A audit-limit fix pinned).
    for (const badLimit of ['0', '501', 'nope']) {
      await expect(
        adapter.request('/api/v1/notifications', { query: { limit: badLimit } }),
      ).rejects.toMatchObject({
        code: 'bad_request',
        message: expect.stringContaining('request does not match the API contract'),
      });
    }
    await expect(
      adapter.request('/api/v1/notifications', { query: { offset: '-1' } }),
    ).rejects.toMatchObject({
      code: 'bad_request',
      message: expect.stringContaining('request does not match the API contract'),
    });
  });

  it('merges audit from BOTH registries, newest-first, with truncation', async () => {
    const adapter = new MockAdapter();
    const merged = await adapter.request<{
      count: number;
      limit: number;
      truncated: boolean;
      events: Array<{ source: string; id: number }>;
    }>('/api/v1/audit', { query: { volume_key: 'fs:2b4d6f8a13579bdf' } });
    expect(merged.count).toBe(4); // 3 volume-registry + 1 dependency-registry
    expect(merged.truncated).toBe(false);
    expect(merged.events.map((e) => e.source)).toEqual([
      'volume_registry',
      'volume_registry',
      'volume_registry',
      'dependency_registry',
    ]);

    const capped = await adapter.request<{
      count: number;
      limit: number;
      truncated: boolean;
    }>('/api/v1/audit', { query: { volume_key: 'fs:2b4d6f8a13579bdf', limit: '2' } });
    expect(capped.count).toBe(2);
    expect(capped.truncated).toBe(true);

    const byCategory = await adapter.request<{ events: Array<{ category: string }> }>(
      '/api/v1/audit',
      { query: { category: 'eject' } },
    );
    expect(byCategory.events.map((e) => e.category)).toEqual(['eject']);
  });

  it('rejects a bad audit limit with the LIVE per-field 400 details (SPR2-A6-07 probe)', async () => {
    // Probed live (TestClient on main): FastAPI Query(ge=1, le=500) answers
    // 400 `bad_request` with the specific per-field detail messages, and
    // the validation runs BEFORE the handler (a ghost volume_key + a bad
    // limit is the 400, not the 404).
    const adapter = new MockAdapter();
    await expect(adapter.request('/api/v1/audit', { query: { limit: 'nope' } })).rejects.toMatchObject({
      code: 'bad_request',
      details: [
        {
          loc: ['query', 'limit'],
          msg: 'Input should be a valid integer, unable to parse string as an integer',
          type: 'int_parsing',
        },
      ],
    });
    await expect(adapter.request('/api/v1/audit', { query: { limit: '0' } })).rejects.toMatchObject({
      code: 'bad_request',
      details: [
        { loc: ['query', 'limit'], msg: 'Input should be greater than or equal to 1', type: 'greater_than_equal' },
      ],
    });
    await expect(adapter.request('/api/v1/audit', { query: { limit: '501' } })).rejects.toMatchObject({
      code: 'bad_request',
      details: [
        { loc: ['query', 'limit'], msg: 'Input should be less than or equal to 500', type: 'less_than_equal' },
      ],
    });
    // Validation precedes the volume lookup (probed order): ghost + 0 → the
    // limit 400, never the volume 404.
    await expect(
      adapter.request('/api/v1/audit', { query: { volume_key: 'fs:ghost', limit: '0' } }),
    ).rejects.toMatchObject({ code: 'bad_request' });
    // Unknown volume key → 404-shaped unknown_volume (the API refuses).
    await expect(
      adapter.request('/api/v1/audit', { query: { volume_key: 'fs:ghost' } }),
    ).rejects.toMatchObject({ code: 'unknown_volume' });
    // Probed: category='' is an EQUALITY filter — it matches nothing and
    // answers the honest empty feed (200, count 0), not "no filter".
    const emptyCat = await adapter.request<{ count: number }>('/api/v1/audit', {
      query: { category: '' },
    });
    expect(emptyCat.count).toBe(0);
  });

  it('pins the audit envelope integrity (count/limit/truncated/order — SPR2-A6-07)', () => {
    // Honest envelope: merged feed passes the strengthened guard.
    const events = [...buildVolumeAuditEvents(), ...buildDependencyAuditEvents()].sort((a, b) =>
      a.occurred_at < b.occurred_at ? 1 : a.occurred_at > b.occurred_at ? -1 : 0,
    );
    const good = {
      generated_at: '2026-12-19T18:30:00Z',
      count: events.length,
      limit: 50,
      truncated: false,
      events,
    };
    const parsed = parseAuditResponse(JSON.parse(JSON.stringify(good)));
    expect(parsed).toEqual(good);
    // count ≠ events length → violation.
    expect(() => parseAuditResponse({ ...good, count: events.length + 1 })).toThrow(/count/);
    // count beyond the served limit → violation (the API caps before counting).
    expect(() => parseAuditResponse({ ...good, limit: 3 })).toThrow(/exceeds the served limit/);
    // oldest-first ordering (the API serves newest-first) → violation.
    const reversed = [...events].reverse();
    expect(() => parseAuditResponse({ ...good, count: reversed.length, events: reversed })).toThrow(
      /newest-first/,
    );
    // truncated is a BOOLEAN flag (honest cap signal), never a count.
    expect(() => parseAuditResponse({ ...good, truncated: 1 })).toThrow(/truncated/);
    // Three-source drift (a notifications-sourced event): the merged audit
    // surface serves EXACTLY two sources (live-probed) — a third fails
    // closed on the source discriminator.
    expect(() =>
      parseAuditResponse({
        ...good,
        events: [{ ...events[0], source: 'notification_store' }],
      }),
    ).toThrow(/source/);
  });

  it('serves the merged audit feed through the mock with two-source provenance (SPR2-A6-07)', async () => {
    const adapter = new MockAdapter();
    const feed = await adapter.request<{
      count: number;
      limit: number;
      truncated: boolean;
      events: Array<{ source: string; category: string; occurred_at: string }>;
    }>('/api/v1/audit');
    expect(feed.count).toBe(feed.events.length);
    expect(feed.limit).toBe(50); // the API default (probed)
    expect(feed.truncated).toBe(false);
    expect(new Set(feed.events.map((e) => e.source))).toEqual(
      new Set(['volume_registry', 'dependency_registry']),
    );
    // Newest-first across the merge.
    const times = feed.events.map((e) => e.occurred_at);
    expect([...times].sort().reverse()).toEqual(times);
  });

  it('maps a bad audit limit to bad_request, exactly like the live API (LOW-A)', async () => {
    // Live behavior (controlplane/app.py): the audit `limit` is a FastAPI
    // Query(ge=1, le=500) constraint, so an out-of-range/non-integer limit
    // trips RequestValidationError → the handler answers 400 `bad_request`
    // with the message "request does not match the API contract" (NOT
    // `validation_error`, which is reserved for the registry's own errors
    // and the in-handler `state` filter check).
    const adapter = new MockAdapter();
    for (const badLimit of ['0', '501', 'not-a-number']) {
      await expect(
        adapter.request('/api/v1/audit', { query: { limit: badLimit } }),
      ).rejects.toMatchObject({
        code: 'bad_request',
        message: expect.stringContaining('request does not match the API contract'),
      });
    }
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
