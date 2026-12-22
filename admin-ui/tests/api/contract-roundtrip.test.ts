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
  parseBackupAccessGrant,
  parseBackupUserStatus,
  parseDependencyListResponse,
  parseDependencyRecord,
  parseExplorerReconciliationListResponse,
  parseExplorerSearchResponse,
  parseExplorerVolumeFilesResponse,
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

describe('explorer + notification envelopes', () => {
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

  it('pins the §11 locate verdicts: ok, identity_mismatch (contested + swapped), identity_unknown', () => {
    // ok — verified: record + volume identity + friendly name.
    const ok = buildLocateResult('/srv/backup/users/backup-user-1/phone-photos/photo-batch-0001.jpg');
    expect(ok.verdict).toBe('ok');
    expect(ok.volume_key).toBe('fs:7c1d3e5f9012ab34');
    expect(ok.friendly_name).toBe('Backup Drive Bravo');
    expect(ok.record?.path).toContain('photo-batch-0001.jpg');
    expect(ok.contenders).toEqual([]);
    expect(parseExplorerSearchResponse(JSON.parse(JSON.stringify(ok)))).toEqual(ok);

    // identity_mismatch — swapped-disk scenario: NO drive named, claimant listed.
    const mismatch = buildLocateResult('/srv/media/library/movies/movie-sample-1080p.mkv');
    expect(mismatch.verdict).toBe('identity_mismatch');
    expect(mismatch.volume_key).toBeNull();
    expect(mismatch.friendly_name).toBeNull();
    expect(mismatch.record).toBeNull();
    expect(mismatch.contenders.length).toBeGreaterThan(0);

    // identity_mismatch — contested path: every claimant named.
    const contested = buildLocateResult('/srv/media/library/movies/contested-sample.mkv');
    expect(contested.verdict).toBe('identity_mismatch');
    expect(contested.contenders).toHaveLength(2);
    expect(new Set(contested.contenders.map((c) => c.volume_key)).size).toBe(2);

    // identity_unknown — expectation without fs UUID evidence: refused.
    const unknown = buildLocateResult('/srv/archive/unknown-identity-sample.mkv');
    expect(unknown.verdict).toBe('identity_unknown');
    expect(unknown.volume_key).toBeNull();
    expect(unknown.contenders).toEqual([]);

    // A miss is an honest non-answer (no drive named, no fabricated record).
    const miss = buildLocateResult('/srv/media/nowhere-sample.bin');
    expect(miss.volume_key).toBeNull();
    expect(miss.friendly_name).toBeNull();
    expect(miss.record).toBeNull();
    for (const result of [mismatch, contested, unknown, miss]) {
      expect(parseExplorerSearchResponse(JSON.parse(JSON.stringify(result)))).toEqual(result);
    }
  });

  it('rejects locate-shape drift: a mismatch/unknown must never name a drive', () => {
    // The §7.6 gate as a shape rule: a non-ok verdict carrying volume_key,
    // friendly_name or a record fails closed (never a guessed answer).
    const wrong = JSON.parse(JSON.stringify(buildLocateResult('/srv/media/library/movies/movie-sample-1080p.mkv')));
    wrong.volume_key = 'fs:3f2a9c1d5e7b4062';
    expect(() => parseExplorerSearchResponse(wrong)).toThrow(/never a guessed drive/);
    const guessed = JSON.parse(JSON.stringify(buildLocateResult('/srv/archive/unknown-identity-sample.mkv')));
    guessed.friendly_name = 'Archive Drive Charlie';
    expect(() => parseExplorerSearchResponse(guessed)).toThrow(/never a guessed drive/);
    const unnamed = JSON.parse(JSON.stringify(buildLocateResult('/srv/media/library/movies/movie-sample-1080p.mkv')));
    unnamed.contenders = [];
    expect(() => parseExplorerSearchResponse(unnamed)).toThrow(/contenders/);
    const unknownSeverity = JSON.parse(JSON.stringify(buildLocateResult('/srv/media/x.mkv')));
    unknownSeverity.verdict = 'not_found'; // §11 kind outside the brief's three search verdicts
    expect(() => parseExplorerSearchResponse(unknownSeverity)).toThrow(/verdict/);
  });

  it('round-trips the §7.7 per-volume files and reconciliation envelopes', () => {
    const files = buildFileInventory().filter((f) => f.volume_key === 'fs:7c1d3e5f9012ab34');
    const volumeFiles = {
      volume_key: 'fs:7c1d3e5f9012ab34',
      friendly_name: 'Backup Drive Bravo',
      files,
      count: files.length,
      generated_at: '2026-12-19T18:30:00Z',
    };
    const parsedFiles = parseExplorerVolumeFilesResponse(JSON.parse(JSON.stringify(volumeFiles)));
    expect(parsedFiles).toEqual(volumeFiles);
    expect(parsedFiles.count).toBe(parsedFiles.files.length);

    const recs = buildReconciliation();
    const list = { volumes: recs, count: recs.length, generated_at: '2026-12-19T18:30:00Z' };
    const parsedRecs = parseExplorerReconciliationListResponse(JSON.parse(JSON.stringify(list)));
    expect(parsedRecs).toEqual(list);
    expect(parsedRecs.count).toBe(parsedRecs.volumes.length);
    for (const rec of parsedRecs.volumes) {
      // counts + drift consistency (the store computes them; the envelope
      // must not contradict itself).
      expect(rec.counts.changed + rec.counts.missing).toBe(rec.drift.length);
      for (const entry of rec.drift) {
        expect(['changed', 'missing']).toContain(entry.kind);
      }
    }
  });

  it('rejects reconciliation drift: a drift kind outside changed|missing', () => {
    const recs = JSON.parse(JSON.stringify(buildReconciliation()));
    recs[0].drift[0].kind = 'vanished';
    expect(() =>
      parseExplorerReconciliationListResponse({
        volumes: recs,
        count: recs.length,
        generated_at: 'x',
      }),
    ).toThrow(/drift\[\]\.kind/);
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
