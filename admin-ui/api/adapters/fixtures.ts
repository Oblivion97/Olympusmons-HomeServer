/**
 * Contract-shaped fixtures — SYNTHETIC DATA ONLY.
 *
 * Every fixture object is shaped exactly like the contract-mirrored types in
 * `api/types.ts` and cites its source contract. Names are synthetic
 * ("Media Drive Alpha", "movie-sample-1080p.mkv", "backup-user-1") — no
 * realistic personal data (brief constraint).
 *
 * SPR2-A6-02: reconciled with the integrated control-plane API
 * (controlplane/README.md §3–§4). The mock mirrors what the real API serves:
 * volume detail carries `allocation` for known-capacity volumes and
 * `thresholds`/`guard` ALWAYS null (Q4 — no telemetry path; the UI renders
 * the nulls as "unknown", never fabricated). Audit events come as the merged
 * two-source union. Dependency records use the real §7.9
 * `DependencyRecord.to_dict()` shape (Q6). Identity responses use the
 * reconciled `role_id`/`grant_rule` shape with SORTED capability sets.
 * Deferred surfaces (explorer, admission stores, alerts, backup users,
 * media status) keep mock-only fixtures so development and tests stay
 * self-contained; the live API answers 404 for them.
 *
 * Timestamps are fixed ISO-8601 UTC strings so tests are deterministic and
 * every value is visibly authored, not "live".
 */

import type {
  AdmissionDecisionItem,
  AdmissionPolicyView,
  NotificationRecordView,
  AllocationSummary,
  AuditEvent,
  BackupUserStatusView,
  DependencyRecordView,
  DownloadQueueItemView,
  ExplorerSearchResponseView,
  FileRecordView,
  IdentityCapabilitiesResponse,
  IdentityRolesResponse,
  LocateResultView,
  MediaServiceStatusView,
  ReconciliationSummaryView,
  RetentionPolicyView,
  ThrottlingPlanView,
  VolumeInfoView,
  VolumeRecord,
} from '../types';
import {
  DEFAULT_WORKLOAD_PRIORITY_ORDER,
  VOLUME_TRANSITIONS,
} from '../types';
import { ApiProblem } from '../errors';

export const GENERATED_AT = '2026-12-19T18:30:00Z';

/* ------------------------------------------------------------------ */
/* Volumes — one per state-machine state (storage/registry.py v1)      */
/* ------------------------------------------------------------------ */

export function buildVolumes(): VolumeRecord[] {
  return [
    {
      id: 1,
      volume_key: 'fs:3f2a9c1d5e7b4062',
      fs_uuid: '3f2a9c1d-5e7b-4062-9d1e-7a55c0de1111',
      partition_uuid: 'a1b2c3d4-0011-2222-3333-444455556666',
      serial: 'SYN-SER-000001',
      wwn: '0x5000cca000000001',
      fstype: 'ext4',
      label: 'media-alpha',
      friendly_name: 'Media Drive Alpha',
      mount_point: '/srv/media',
      capacity_bytes: 2_000_398_931_968,
      reserved_bytes: 20_000_000_000,
      state: 'registered',
      device_hint: '/dev/sda1',
      created_at: '2026-12-01T09:00:00Z',
      updated_at: GENERATED_AT,
      last_seen_at: GENERATED_AT,
    },
    {
      id: 2,
      volume_key: 'fs:7c1d3e5f9012ab34',
      fs_uuid: '7c1d3e5f-9012-ab34-8c7d-665544332211',
      partition_uuid: 'b2c3d4e5-1111-2222-3333-555566667777',
      serial: 'SYN-SER-000002',
      wwn: '0x5000cca000000002',
      fstype: 'ext4',
      label: 'backup-bravo',
      friendly_name: 'Backup Drive Bravo',
      mount_point: '/srv/backup',
      capacity_bytes: 4_000_785_964_032,
      reserved_bytes: 30_000_000_000,
      state: 'registered',
      device_hint: '/dev/sdb1',
      created_at: '2026-12-01T09:05:00Z',
      updated_at: GENERATED_AT,
      last_seen_at: GENERATED_AT,
    },
    {
      id: 3,
      volume_key: 'fs:9e8d7c6b50a41322',
      fs_uuid: '9e8d7c6b-50a4-1322-bb99-887766554433',
      partition_uuid: 'c3d4e5f6-2222-3333-4444-666677778888',
      serial: 'SYN-SER-000003',
      wwn: '0x5000cca000000003',
      fstype: 'ext4',
      label: 'archive-charlie',
      friendly_name: 'Archive Drive Charlie',
      mount_point: '/srv/archive',
      capacity_bytes: null,
      reserved_bytes: 0,
      state: 'unavailable',
      device_hint: '/dev/sdc1',
      created_at: '2026-11-20T14:00:00Z',
      updated_at: GENERATED_AT,
      last_seen_at: '2026-12-18T22:10:00Z',
    },
    {
      id: 4,
      volume_key: 'part:d4e5f6a7-3333-4444-5555-777788899999',
      fs_uuid: null,
      partition_uuid: 'd4e5f6a7-3333-4444-5555-777788899999',
      serial: 'SYN-SER-000004',
      wwn: null,
      fstype: 'ntfs',
      label: 'from-old-pc',
      friendly_name: null,
      // Observed at a mount point while pending approval — the expectation
      // for paths under it carries NO fs UUID (the identity_unknown fixture).
      mount_point: '/srv/pending',
      capacity_bytes: 500_107_862_016,
      reserved_bytes: 0,
      state: 'pending',
      device_hint: '/dev/sdd1',
      created_at: GENERATED_AT,
      updated_at: GENERATED_AT,
      last_seen_at: GENERATED_AT,
    },
    {
      id: 5,
      volume_key: 'fs:2b4d6f8a13579bdf',
      fs_uuid: '2b4d6f8a-1357-9bdf-aa11-223344556677',
      partition_uuid: 'e5f6a7b8-4444-5555-6666-888899990000',
      serial: 'SYN-SER-000005',
      wwn: '0x5000cca000000005',
      fstype: 'ext4',
      label: 'eject-echo',
      friendly_name: 'Eject Candidate Echo',
      mount_point: '/srv/eject-echo',
      capacity_bytes: 1_000_204_886_016,
      reserved_bytes: 10_000_000_000,
      state: 'eject_pending',
      device_hint: '/dev/sde1',
      created_at: '2026-12-10T11:00:00Z',
      updated_at: GENERATED_AT,
      last_seen_at: GENERATED_AT,
    },
    {
      id: 6,
      volume_key: 'hw:synser000006',
      fs_uuid: null,
      partition_uuid: null,
      serial: 'SYN-SER-000006',
      wwn: '0x5000cca000000006',
      fstype: 'ext4',
      label: 'old-foxtrot',
      friendly_name: 'Farewell Foxtrot',
      mount_point: null,
      capacity_bytes: 250_053_505_024,
      reserved_bytes: 0,
      state: 'unregistered',
      device_hint: '/dev/sdf1',
      created_at: '2026-12-19T20:00:00Z',
      updated_at: GENERATED_AT,
      last_seen_at: GENERATED_AT,
    },
  ];
}

/* ------------------------------------------------------------------ */
/* Allocation summaries (storage/allocation.py AllocationSummary)      */
/* ------------------------------------------------------------------ */

export function buildAllocation(volumeKey: string): AllocationSummary | null {
  const capacities: Record<string, { capacity: number; reserve: number; media: number; backup: number }> = {
    'fs:3f2a9c1d5e7b4062': {
      capacity: 2_000_398_931_968,
      reserve: 20_000_000_000,
      media: 1_600_000_000_000,
      backup: 0,
    },
    'fs:7c1d3e5f9012ab34': {
      capacity: 4_000_785_964_032,
      reserve: 30_000_000_000,
      media: 0,
      backup: 3_200_000_000_000,
    },
    'fs:2b4d6f8a13579bdf': {
      capacity: 1_000_204_886_016,
      reserve: 10_000_000_000,
      media: 400_000_000_000,
      backup: 200_000_000_000,
    },
    // Known-capacity volumes with NO budgets set mirror the real registry:
    // allocation_summary still computes (zero budgets, full usable headroom).
    // The API serves allocation for EVERY volume with known capacity
    // (controlplane/app.py gates only on `capacity_bytes is not None`).
    'part:d4e5f6a7-3333-4444-5555-777788899999': {
      capacity: 500_107_862_016,
      reserve: 0,
      media: 0,
      backup: 0,
    },
    'hw:synser000006': {
      capacity: 250_053_505_024,
      reserve: 0,
      media: 0,
      backup: 0,
    },
  };
  const entry = capacities[volumeKey];
  if (!entry) return null;
  const totalBudget = entry.media + entry.backup;
  const usable = entry.capacity - entry.reserve;
  return {
    capacity_bytes: entry.capacity,
    reserved_bytes: entry.reserve,
    media_budget: entry.media,
    backup_budget: entry.backup,
    total_budget: totalBudget,
    usable_bytes: usable,
    unallocated_bytes: usable - totalBudget,
  };
}

/* ------------------------------------------------------------------ */
/* Thresholds & mount guard: NO fixture data (reconciliation Q4)       */
/* ------------------------------------------------------------------ */
/* The integrated read-only API has NO telemetry path and NO mount-probe
 * path, so `thresholds` and `guard` are always null in every response
 * (controlplane/models.py VolumeDetailResponse). The mock mirrors that
 * truth: it fabricates neither. The threshold + guard VOCABULARIES stay
 * mirrored in `api/types.ts` (THRESHOLD_LEVELS / _BEHAVIORS_BY_LEVEL /
 * MountSafetyReason) exactly as `controlplane/models.py` mirrors them, so
 * the later telemetry task can add the fields without a shape redesign.
 * The volume-detail envelope parser (api/guards.ts) still validates a
 * full decision object if a future API ever serves one. */

/* ------------------------------------------------------------------ */
/* Audit events (merged two-source surface — controlplane/models.py    */
/* VolumeRegistryAuditEventModel / DependencyRegistryAuditEventModel)  */
/* ------------------------------------------------------------------ */

/** Volume-registry audit events (audit_events DDL v1). Categories are
 *  free-form TEXT (reconciliation amendment) — `eject` below is a real
 *  category the eject coordinator writes (storage/README.md §9). */
export function buildVolumeAuditEvents(): Extract<AuditEvent, { source: 'volume_registry' }>[] {
  return [
    {
      source: 'volume_registry',
      id: 101,
      occurred_at: '2026-12-15T10:00:00Z',
      actor: 'admin',
      category: 'allocation',
      volume_id: 1,
      event: 'set_allocation',
      details: { domain: 'media', budget_bytes: 1_600_000_000_000 },
    },
    {
      source: 'volume_registry',
      id: 102,
      occurred_at: GENERATED_AT,
      actor: 'monitor',
      category: 'discovery',
      volume_id: 1,
      event: 'last_seen',
      details: { source: 'lsblk' },
    },
    {
      source: 'volume_registry',
      id: 201,
      occurred_at: '2026-12-19T17:00:00Z',
      actor: 'admin',
      category: 'lifecycle',
      volume_id: 5,
      event: 'request_eject',
      details: { note: 'drive scheduled for removal' },
    },
    {
      source: 'volume_registry',
      id: 202,
      occurred_at: '2026-12-19T17:05:00Z',
      actor: 'dependency-scanner',
      category: 'lifecycle',
      volume_id: 5,
      event: 'eject_blocked',
      details: {
        reason: 'identity_mismatch',
        active_dependencies: 2,
      },
    },
    {
      // Free-form category demonstration: the eject coordinator writes
      // category `eject` — beyond the original four DDL-comment values.
      source: 'volume_registry',
      id: 203,
      occurred_at: '2026-12-19T17:06:00Z',
      actor: 'eject-coordinator',
      category: 'eject',
      volume_id: 5,
      event: 'scan_classified',
      details: { blockers: 2, resolvable: 0, probes_run: false },
    },
  ];
}

/** Dependency-registry audit events (dedicated DB, same event style; the
 *  registry's events carry `volume_key` instead of `volume_id`). */
export function buildDependencyAuditEvents(): Extract<AuditEvent, { source: 'dependency_registry' }>[] {
  return [
    {
      source: 'dependency_registry',
      id: 301,
      occurred_at: '2026-12-19T16:45:00Z',
      actor: 'dependency-scanner',
      category: 'dependency',
      volume_key: 'fs:2b4d6f8a13579bdf',
      event: 'dependency_recorded',
      details: { category: 'active_read', owner: 'jellyfin' },
    },
    {
      source: 'dependency_registry',
      id: 302,
      occurred_at: '2026-12-19T16:50:00Z',
      actor: 'dependency-scanner',
      category: 'dependency',
      volume_key: 'fs:7c1d3e5f9012ab34',
      event: 'dependency_stale',
      details: { category: 'stored_content', owner: 'syncthing' },
    },
  ];
}

/* ------------------------------------------------------------------ */
/* Dependency records (§7.9 registry — reconciled Q6: the real         */
/* DependencyRecord.to_dict() shape, dedicated dependency DB)          */
/* ------------------------------------------------------------------ */

export function buildDependencies(volumeKey: string): DependencyRecordView[] {
  const byVolume: Record<string, DependencyRecordView[]> = {
    'fs:2b4d6f8a13579bdf': [
      {
        dependency_id: 901,
        volume_key: 'fs:2b4d6f8a13579bdf',
        category: 'active_read',
        owner: 'jellyfin',
        path: '/srv/eject-echo/library/movie-sample-1080p.mkv',
        status: 'ok',
        last_seen: GENERATED_AT,
        resolution_action: 'stop playback or wait',
        resolved_at: null,
        created_at: '2026-12-19T17:40:00Z',
        updated_at: GENERATED_AT,
      },
      {
        dependency_id: 902,
        volume_key: 'fs:2b4d6f8a13579bdf',
        category: 'service_reference',
        owner: 'qbittorrent',
        path: '/srv/eject-echo/downloads',
        status: 'stale',
        last_seen: '2026-12-19T12:00:00Z',
        resolution_action: 'reconfigure container mount',
        resolved_at: null,
        created_at: '2026-12-18T09:00:00Z',
        updated_at: '2026-12-19T12:00:00Z',
      },
      {
        dependency_id: 903,
        volume_key: 'fs:2b4d6f8a13579bdf',
        category: 'stored_content',
        owner: 'syncthing',
        path: '/srv/eject-echo/downloads/staging/download-staging-sample.bin',
        status: 'ok',
        last_seen: GENERATED_AT,
        resolution_action: null,
        resolved_at: null,
        created_at: '2026-12-19T11:00:00Z',
        updated_at: GENERATED_AT,
      },
    ],
    'fs:7c1d3e5f9012ab34': [
      {
        dependency_id: 911,
        volume_key: 'fs:7c1d3e5f9012ab34',
        category: 'stored_content',
        owner: 'syncthing',
        path: '/srv/backup/users',
        status: 'unknown',
        last_seen: '2026-12-19T09:30:00Z',
        resolution_action: 'rescan on next backup window',
        resolved_at: null,
        created_at: '2026-12-10T09:00:00Z',
        updated_at: '2026-12-19T09:30:00Z',
      },
    ],
  };
  return byVolume[volumeKey] ?? [];
}

/* ------------------------------------------------------------------ */
/* Storage Explorer — §7.6/§7.7 inventory (storage/inventory.py §11;   */
/* RECONCILED SPR2-A6-05-r1 with the SPR2-A0-06 API models)            */
/* ------------------------------------------------------------------ */

/** The (mock) volume registry — the API resolves ALL display info from it
 *  (§11: the inventory stores no names). Mirrors buildVolumes() plus the
 *  display fields the real registry would hold. */
export function buildVolumeInfo(volumeKey: string): VolumeInfoView | null {
  const byKey: Record<string, VolumeInfoView> = {
    'fs:3f2a9c1d5e7b4062': {
      volume_key: 'fs:3f2a9c1d5e7b4062',
      friendly_name: 'Media Drive Alpha',
      mount_point: '/srv/media',
      fs_uuid: '3f2a9c1d-5e7b-4062-9d1e-7a55c0de1111',
      state: 'registered',
    },
    'fs:7c1d3e5f9012ab34': {
      volume_key: 'fs:7c1d3e5f9012ab34',
      friendly_name: 'Backup Drive Bravo',
      mount_point: '/srv/backup',
      fs_uuid: '7c1d3e5f-9012-ab34-8c7d-665544332211',
      state: 'registered',
    },
    'fs:2b4d6f8a13579bdf': {
      volume_key: 'fs:2b4d6f8a13579bdf',
      friendly_name: 'Eject Candidate Echo',
      mount_point: '/srv/eject-echo',
      fs_uuid: '2b4d6f8a-1357-9bdf-aa11-223344556677',
      state: 'eject_pending',
    },
    'fs:9e8d7c6b50a41322': {
      volume_key: 'fs:9e8d7c6b50a41322',
      friendly_name: 'Archive Drive Charlie',
      mount_point: '/srv/archive',
      fs_uuid: '9e8d7c6b-50a4-1322-bb99-887766554433',
      state: 'unavailable',
    },
    'part:d4e5f6a7-3333-4444-5555-777788899999': {
      volume_key: 'part:d4e5f6a7-3333-4444-5555-777788899999',
      friendly_name: null,
      mount_point: '/srv/pending',
      fs_uuid: null, // the identity_unknown fixture: expectation without fs-UUID evidence
      state: 'pending',
    },
    'hw:synser000006': {
      volume_key: 'hw:synser000006',
      friendly_name: 'Farewell Foxtrot',
      mount_point: null,
      fs_uuid: null,
      state: 'unregistered',
    },
  };
  return byKey[volumeKey] ?? null;
}

/** Mock mount-point → volume resolution (the API walks the path's parents
 *  through the registry; the mock mirrors that walk). */
const MOCK_MOUNT_EXPECTATIONS: Record<string, { volume_key: string; fs_uuid: string | null }> = {
  '/srv/media': { volume_key: 'fs:3f2a9c1d5e7b4062', fs_uuid: '3f2a9c1d-5e7b-4062-9d1e-7a55c0de1111' },
  '/srv/backup': { volume_key: 'fs:7c1d3e5f9012ab34', fs_uuid: '7c1d3e5f-9012-ab34-8c7d-665544332211' },
  '/srv/eject-echo': { volume_key: 'fs:2b4d6f8a13579bdf', fs_uuid: '2b4d6f8a-1357-9bdf-aa11-223344556677' },
  '/srv/archive': { volume_key: 'fs:9e8d7c6b50a41322', fs_uuid: '9e8d7c6b-50a4-1322-bb99-887766554433' },
  '/srv/pending': { volume_key: 'part:d4e5f6a7-3333-4444-5555-777788899999', fs_uuid: null },
};

/**
 * Inventory file rows mirroring the integrated `FileRecord` (§11): identity
 * evidence, absolute POSIX paths, §7.7 categories, owner, optional opaque
 * hash. Deliberate fixture scenarios (each one locate-verdict case):
 * - the Alpha movie row's scan evidence is a DIFFERENT UUID than the
 *   registry expects → `fs_uuid_mismatch_vs_expected` (disk swapped);
 * - `contested-sample.mkv` is claimed by BOTH Alpha and Echo →
 *   `path_claimed_by_multiple_volumes` (the §8 same-path/different-volume
 *   case — the probed reason string, served verbatim);
 * - the pending volume's row sits under an expectation with no fs UUID →
 *   `identity_unknown` (refused).
 */
export function buildFileInventory(): FileRecordView[] {
  return [
    {
      file_id: 11,
      volume_key: 'fs:3f2a9c1d5e7b4062',
      // Mismatch fixture: the scan saw a DIFFERENT filesystem UUID than the
      // registry expects at /srv/media (disk swapped or recreated).
      fs_uuid_seen_at_scan: '00000000-0000-0000-0000-000000000000',
      path: '/srv/media/library/movies/movie-sample-1080p.mkv',
      size_bytes: 4_718_592_000,
      mtime: '2026-12-10T21:14:00Z',
      content_hash: 'sha256:1f3a9c00d4e5b6a7c8d9e0f1a2b3c4d5e6f70819a2b3c4d5e6f7a8b9c0d1e2f3a',
      category: 'media',
      owner: 'jellyfin',
      last_verified: '2026-12-19T03:00:00Z',
      created_at: '2026-12-12T03:00:00Z',
      updated_at: '2026-12-19T03:00:00Z',
    },
    {
      file_id: 12,
      volume_key: 'fs:3f2a9c1d5e7b4062',
      fs_uuid_seen_at_scan: '3f2a9c1d-5e7b-4062-9d1e-7a55c0de1111',
      path: '/srv/media/library/movies/contested-sample.mkv',
      size_bytes: 640_000_000,
      mtime: '2026-12-13T10:00:00Z',
      content_hash: null,
      category: 'media',
      owner: 'jellyfin',
      last_verified: '2026-12-19T03:00:00Z',
      created_at: '2026-12-13T03:00:00Z',
      updated_at: '2026-12-19T03:00:00Z',
    },
    {
      file_id: 13,
      volume_key: 'fs:3f2a9c1d5e7b4062',
      fs_uuid_seen_at_scan: '3f2a9c1d-5e7b-4062-9d1e-7a55c0de1111',
      path: '/srv/media/library/series/series-sample-s01e01.mkv',
      size_bytes: 1_288_490_188,
      mtime: '2026-12-11T18:40:00Z',
      content_hash: null,
      category: 'media',
      owner: 'jellyfin',
      last_verified: '2026-12-19T03:00:00Z',
      created_at: '2026-12-12T03:00:00Z',
      updated_at: '2026-12-19T03:00:00Z',
    },
    {
      file_id: 21,
      volume_key: 'fs:2b4d6f8a13579bdf',
      fs_uuid_seen_at_scan: '2b4d6f8a-1357-9bdf-aa11-223344556677',
      path: '/srv/eject-echo/downloads/staging/download-staging-sample.bin',
      size_bytes: 812_000_000,
      mtime: '2026-12-19T11:42:00Z',
      content_hash: null,
      category: 'media',
      owner: 'qbittorrent',
      last_verified: '2026-12-19T03:00:00Z',
      created_at: '2026-12-19T03:00:00Z',
      updated_at: '2026-12-19T03:00:00Z',
    },
    {
      file_id: 22,
      volume_key: 'fs:2b4d6f8a13579bdf',
      fs_uuid_seen_at_scan: '2b4d6f8a-1357-9bdf-aa11-223344556677',
      path: '/srv/media/library/movies/contested-sample.mkv',
      size_bytes: 640_000_000,
      mtime: '2026-12-13T10:00:00Z',
      content_hash: null,
      category: 'media',
      owner: 'qbittorrent',
      last_verified: '2026-12-19T03:00:00Z',
      created_at: '2026-12-13T03:00:00Z',
      updated_at: '2026-12-19T03:00:00Z',
    },
    {
      file_id: 31,
      volume_key: 'fs:7c1d3e5f9012ab34',
      fs_uuid_seen_at_scan: '7c1d3e5f-9012-ab34-8c7d-665544332211',
      path: '/srv/backup/users/backup-user-1/phone-photos/photo-batch-0001.jpg',
      size_bytes: 3_847_192,
      mtime: '2026-12-18T09:30:00Z',
      content_hash: 'sha256:9d8c7b6a5f4e3d2c1b0a99887766554433221100ffeeddccbbaa998877665544',
      category: 'backup',
      owner: 'syncthing',
      last_verified: '2026-12-19T03:00:00Z',
      created_at: '2026-12-14T09:30:00Z',
      updated_at: '2026-12-19T03:00:00Z',
    },
    {
      file_id: 32,
      volume_key: 'fs:7c1d3e5f9012ab34',
      fs_uuid_seen_at_scan: '7c1d3e5f-9012-ab34-8c7d-665544332211',
      path: '/srv/backup/users/backup-user-2/pc-docs/doc-archive-2026.zip',
      size_bytes: 152_043_520,
      mtime: '2026-12-17T20:05:00Z',
      content_hash: null,
      category: 'backup',
      owner: 'syncthing',
      last_verified: '2026-12-19T03:00:00Z',
      created_at: '2026-12-14T09:30:00Z',
      updated_at: '2026-12-19T03:00:00Z',
    },
    {
      file_id: 33,
      volume_key: 'fs:7c1d3e5f9012ab34',
      fs_uuid_seen_at_scan: '7c1d3e5f-9012-ab34-8c7d-665544332211',
      path: '/srv/backup/system/state-2026-12.db',
      size_bytes: 4_096_000,
      mtime: '2026-12-19T02:58:00Z',
      content_hash: null,
      category: 'system',
      owner: 'backup-agent',
      last_verified: '2026-12-19T03:00:00Z',
      created_at: '2026-12-14T09:30:00Z',
      updated_at: '2026-12-19T03:00:00Z',
    },
    {
      file_id: 41,
      volume_key: 'part:d4e5f6a7-3333-4444-5555-777788899999',
      fs_uuid_seen_at_scan: 'e5f6a7b8-4444-5555-6666-888899990000',
      path: '/srv/pending/unknown-identity-sample.mkv',
      size_bytes: 96_000_000,
      mtime: '2026-12-16T08:00:00Z',
      content_hash: null,
      category: 'system',
      owner: 'scan-walker',
      last_verified: '2026-12-19T03:00:00Z',
      created_at: '2026-12-16T03:00:00Z',
      updated_at: '2026-12-19T03:00:00Z',
    },
  ];
}

/**
 * The LATEST persisted reconciliation summary (§7.7 view — read from the
 * inventory's `inventory_scan_applied` audit event at the API layer).
 * Consistent with the Alpha inventory: one scan entry (the movie) that
 * CHANGED since the last scan, and the series row MISSING from the scan
 * (a scan never deletes — the row stays for the orphan view).
 */
export function buildReconciliation(): ReconciliationSummaryView {
  return {
    volume_key: 'fs:3f2a9c1d5e7b4062',
    occurred_at: '2026-12-19T03:05:00Z',
    scanned_at: '2026-12-19T03:00:00Z',
    counts: { new: 0, changed: 1, unchanged: 0, missing: 1 },
    scan_entry_count: 1,
    inventory_row_count: 2,
    hash_compared: 0,
    hash_unverified: 1,
    drift: [
      {
        path: '/srv/media/library/movies/movie-sample-1080p.mkv',
        kind: 'changed',
        reason: 'size or mtime changed outside the application since the last scan',
      },
      {
        path: '/srv/media/library/series/series-sample-s01e01.mkv',
        kind: 'missing',
        reason: 'in the inventory but absent from the latest scan (orphaned/missing, §7.7)',
      },
    ],
    drift_truncated: false,
    drift_total: 2,
    note: 'Latest applied scan for fs:3f2a9c1d5e7b4062; a scan never deletes — missing rows stay visible for the §7.7 orphan view.',
  };
}

/**
 * Locate semantics mirroring the API handler VERBATIM (controlplane/app.py
 * explorer_search + locate_result_model over storage/inventory.py locate() —
 * probed live against `.worktrees/apic`, 2026-12-22): resolve the expectation
 * from the REGISTRY by walking the path's parent mount points, then apply
 * the model's branch order:
 * 1. no rows → `not_found` (`reason: no_inventory_row_for_path`) — the honest
 *    non-answer, served verbatim;
 * 2. 2+ distinct claiming identities → `identity_mismatch`
 *    (`reason: path_claimed_by_multiple_volumes`, the §8 CONTESTED case),
 *    EVERY claimant named and NO record (one claim is never privileged);
 * 3. expectation with no fs UUID → `identity_unknown`
 *    (`reason: expected_identity_has_no_fs_uuid`) — refused;
 * 4. claiming volume ≠ expected → `identity_mismatch`
 *    (`reason: path_belongs_to_different_volume`);
 * 5. scan UUID ≠ expected UUID → `identity_mismatch`
 *    (`reason: fs_uuid_mismatch_vs_expected`);
 * 6. otherwise `ok` (`reason: identity_verified`).
 * The §7.6 gate holds everywhere: ONLY `ok` carries `volume_key` (the answer)
 * and a matching `volume`. For the refusal kinds the model DOES carry the
 * single claimant's `record` — inventory EVIDENCE for what contradicted the
 * expectation (`volume_key` stays null), never the answer — and `volume`
 * (when non-null) is the EXPECTED identity's info, which the UI labels as
 * such. A multi-claimant (contested) result carries no record.
 */
export function buildLocateResult(path: string): ExplorerSearchResponseView {
  const trimmed = path.trim();
  // Expectation resolution: walk the path's parents until a registered
  // mount point matches (mirrors controlplane/app.py; stop before '/').
  let candidate = trimmed;
  let expectation: { volume_key: string; fs_uuid: string | null } | null = null;
  while (true) {
    const hit = MOCK_MOUNT_EXPECTATIONS[candidate];
    if (hit) {
      expectation = hit;
      break;
    }
    const parent = candidate.slice(0, Math.max(candidate.lastIndexOf('/'), 0));
    if (parent === '/' || parent === candidate || parent === '') break;
    candidate = parent;
  }
  const generated = GENERATED_AT;
  if (expectation === null) {
    // The API answers 404 unknown_volume here (the §7.6 expectation cannot
    // be resolved); the UI renders the typed degraded/not-found banner.
    throw new ApiProblem(
      'unknown_volume',
      `no registered volume expects a mount point at or above '${trimmed}' — the §7.6 expectation cannot be resolved from the registry`,
    );
  }
  const expectedInfo = buildVolumeInfo(expectation.volume_key);
  // The model queries rows for the path ORDER BY volume_key, id — mirror it.
  const claims = buildFileInventory()
    .filter((f) => f.path === trimmed)
    .sort(
      (a, b) =>
        a.volume_key < b.volume_key ? -1 : a.volume_key > b.volume_key ? 1 : a.file_id! - b.file_id!,
    );
  const contenders = claims.map((c) => ({
    volume_key: c.volume_key,
    fs_uuid_seen_at_scan: c.fs_uuid_seen_at_scan,
  }));
  // storage/identity.py normalize_token (compare-normalized identity):
  // lowercase, drop separators/prefixes.
  const norm = (token: string): string =>
    token.toLowerCase().replace(/[^0-9a-z]/g, '').replace(/^(uuid|partuuid|wwn)/, '');

  const finish = (result: LocateResultView): ExplorerSearchResponseView => ({
    generated_at: generated,
    query_path: trimmed,
    result,
  });

  if (claims.length === 0) {
    return finish({
      kind: 'not_found',
      path: trimmed,
      reason: 'no_inventory_row_for_path',
      record: null,
      volume_key: null,
      expected_volume_key: expectation.volume_key,
      contenders: [],
      volume: expectedInfo,
    });
  }
  const distinct = new Set(
    claims.map((c) => `${c.volume_key}|${norm(c.fs_uuid_seen_at_scan)}`),
  );
  if (distinct.size > 1) {
    // Contested path (§8): EVERY claimant named, no record privileged,
    // no drive named — checked BEFORE the fs-UUID-None branch, exactly
    // like the model (storage/inventory.py locate()).
    return finish({
      kind: 'identity_mismatch',
      path: trimmed,
      reason: 'path_claimed_by_multiple_volumes',
      record: null,
      volume_key: null,
      expected_volume_key: expectation.volume_key,
      contenders,
      volume: expectedInfo,
    });
  }
  const claim = claims[0]!;
  if (expectation.fs_uuid === null) {
    // §11: an expectation without fs UUID cannot be verified — refused.
    // The single claim row is attached as EVIDENCE (volume_key stays null).
    return finish({
      kind: 'identity_unknown',
      path: trimmed,
      reason: 'expected_identity_has_no_fs_uuid',
      record: claim,
      volume_key: null,
      expected_volume_key: expectation.volume_key,
      contenders,
      volume: expectedInfo,
    });
  }
  if (claim.volume_key !== expectation.volume_key) {
    return finish({
      kind: 'identity_mismatch',
      path: trimmed,
      reason: 'path_belongs_to_different_volume',
      record: claim,
      volume_key: null,
      expected_volume_key: expectation.volume_key,
      contenders,
      volume: expectedInfo,
    });
  }
  if (norm(claim.fs_uuid_seen_at_scan) !== norm(expectation.fs_uuid)) {
    return finish({
      kind: 'identity_mismatch',
      path: trimmed,
      reason: 'fs_uuid_mismatch_vs_expected',
      record: claim,
      volume_key: null,
      expected_volume_key: expectation.volume_key,
      contenders,
      volume: expectedInfo,
    });
  }
  return finish({
    kind: 'ok',
    path: trimmed,
    reason: 'identity_verified',
    record: claim,
    volume_key: claim.volume_key,
    expected_volume_key: expectation.volume_key,
    // The served ok carries its verified claim (identity evidence).
    contenders,
    volume: buildVolumeInfo(claim.volume_key),
  });
}

/* ------------------------------------------------------------------ */
/* Admission (monitoring/decision.py + policy.py)                      */
/* ------------------------------------------------------------------ */

export function buildAdmissionPolicy(): AdmissionPolicyView {
  // §9.4 conservative defaults, verbatim from monitoring/policy.py.
  return {
    max_concurrent_direct_play_streams: 2,
    max_concurrent_transcode_streams: 0,
    max_total_streams: 2,
    requires_benchmark_evidence: true,
    cpu_percent_warning: 80,
    cpu_percent_reject: 90,
    cpu_trend_rising_escalates_warning: true,
    memory_percent_warning: 75,
    memory_percent_reject: 90,
    max_temperature_c_warning: 75,
    max_temperature_c_reject: 80,
    disk_read_latency_ms_warning: 20,
    disk_read_latency_ms_reject: 50,
    disk_queue_depth_warning: 4,
    disk_queue_depth_reject: 8,
    network_reserve_kbps: null,
    unknown_inputs_action: 'allow_with_warning',
  };
}

export function buildAdmissionDecisions(): AdmissionDecisionItem[] {
  return [
    {
      decision: {
        outcome: 'temporarily_reject',
        reasons: [
          {
            code: 'total_stream_cap_reached',
            detail:
              '2 active streams equal max_total_streams=2 (§9.4 conservative cap; a third requires §9.5 benchmark evidence).',
            subject: 'max_total_streams',
          },
          {
            code: 'policy_defaults_require_benchmark_evidence',
            detail: 'Decision made under unverified §9.4 defaults — not benchmark-proven.',
            subject: 'requires_benchmark_evidence',
          },
        ],
        recommended_actions: [
          'preserve_active_streams',
          'throttle_pause_background_downloads',
          'defer_library_and_maintenance',
          'reject_new_streams',
        ],
        alternative: {
          kind: 'lower_bitrate',
          detail: 'A lower-bitrate rendition exists; ceiling from available bandwidth.',
          max_bitrate_kbps: 8_000,
        },
        retry_advisable: true,
      },
      snapshot: {
        cpu_percent: { status: 'ok', value: 61 },
        cpu_load_trend: 'stable',
        memory_percent: { status: 'ok', value: 58 },
        temperature_c: { status: 'ok', value: 68 },
        thermal_throttling: { status: 'ok', value: 0 },
        network_available_kbps: { status: 'ok', value: 25_000 },
        disk_read_latency_ms: { status: 'ok', value: 11 },
        disk_queue_depth: { status: 'ok', value: 2 },
        active_streams: [
          { bitrate_kbps: 12_000, is_direct_play: true, label: 'living-room-client' },
          { bitrate_kbps: 9_000, is_direct_play: true, label: 'bedroom-client' },
        ],
        requested_bitrate_kbps: 12_000,
        requires_transcode: false,
        direct_play_possible: true,
        lower_bitrate_available: true,
        media_is_4k: false,
        background_workloads: [{ kind: 'media_downloads', label: 'download-staging-sample.bin' }],
        backup_throttling_permitted: null,
        pressure_sustained: false,
      },
      evaluated_at: '2026-12-19T18:00:00Z',
    },
    {
      decision: {
        outcome: 'allow_with_warning',
        reasons: [
          {
            code: 'cpu_trend_rising',
            detail: 'CPU load trend rising; warning-level load escalates by default policy (§9.2).',
            subject: 'cpu_load_trend',
          },
          {
            code: 'metric_unknown',
            detail: 'Disk queue depth has no telemetry — fail closed to at least a warning.',
            subject: 'disk_queue_depth',
          },
          {
            code: 'policy_defaults_require_benchmark_evidence',
            detail: 'Decision made under unverified §9.4 defaults — not benchmark-proven.',
            subject: 'requires_benchmark_evidence',
          },
        ],
        recommended_actions: ['preserve_active_streams', 'notify_admin_sustained_pressure'],
        alternative: null,
        retry_advisable: false,
      },
      snapshot: {
        cpu_percent: { status: 'ok', value: 72 },
        cpu_load_trend: 'rising',
        memory_percent: { status: 'degraded', value: 66 },
        temperature_c: { status: 'ok', value: 70 },
        thermal_throttling: { status: 'ok', value: 0 },
        network_available_kbps: { status: 'ok', value: 40_000 },
        disk_read_latency_ms: { status: 'ok', value: 9 },
        disk_queue_depth: { status: 'unknown', value: null },
        active_streams: [{ bitrate_kbps: 8_000, is_direct_play: true, label: 'laptop-client' }],
        requested_bitrate_kbps: 10_000,
        requires_transcode: false,
        direct_play_possible: true,
        lower_bitrate_available: false,
        media_is_4k: false,
        background_workloads: [],
        backup_throttling_permitted: null,
        pressure_sustained: true,
      },
      evaluated_at: '2026-12-19T17:40:00Z',
    },
  ];
}

/* ------------------------------------------------------------------ */
/* Notifications (SPR2-A0-05 store shape; ADR-0005 audience rule)      */
/* ------------------------------------------------------------------ */

/**
 * Notification fixtures mirroring the integrated store exactly as the API
 * serves it: the reconciled `NotificationRecord` fields and — critically —
 * `message` is the **`Audience.GENERAL` rendering** (ADR-0005, R7-1): codes,
 * severities and sources come from the published §12 rule matrix
 * (`monitoring/alerts.py DEFAULT_ALERT_RULES`), and every sensitive
 * parameter (job identifiers, backup folder names, mount points, error
 * text) renders as `[redacted]` — exactly what `record.render(Audience.GENERAL)`
 * produces. The UI displays these messages VERBATIM; it never re-derives
 * them and never sees raw `template`/`params`.
 * States cover all three lifecycle values; ack stamps are attributed.
 */
export function buildNotifications(): NotificationRecordView[] {
  return [
    {
      id: 1,
      severity: 'critical',
      source: 'storage',
      code: 'storage_capacity_critical',
      state: 'active',
      count: 1,
      created_at: '2026-12-19T17:20:00Z',
      updated_at: '2026-12-19T17:20:00Z',
      ack_by: null,
      ack_at: null,
      message: "Storage capacity critical on volume 'Backup Drive Bravo' (level: 85)",
    },
    {
      id: 2,
      severity: 'critical',
      source: 'backup',
      code: 'backup_job_failed',
      state: 'active',
      count: 3,
      created_at: '2026-12-19T16:05:00Z',
      updated_at: '2026-12-19T18:10:00Z',
      ack_by: null,
      ack_at: null,
      // Job identifiers are sensitive (monitoring/alerts.py: `_param("job", …, sensitive=True)`)
      // → the GENERAL rendering redacts them.
      message: 'Backup job failed: [redacted]',
    },
    {
      id: 3,
      severity: 'warning',
      source: 'storage',
      code: 'ejection_blocked',
      state: 'active',
      count: 1,
      created_at: '2026-12-19T15:40:00Z',
      updated_at: '2026-12-19T15:40:00Z',
      ack_by: null,
      ack_at: null,
      message: "Ejection blocked for volume 'Eject Candidate Echo'",
    },
    {
      id: 4,
      severity: 'warning',
      source: 'backup',
      code: 'backup_stale',
      state: 'acknowledged',
      count: 1,
      created_at: '2026-12-19T12:00:00Z',
      updated_at: '2026-12-19T13:30:00Z',
      ack_by: 'backup-administrator',
      ack_at: '2026-12-19T13:30:00Z',
      // Folder names are sensitive → redacted in the GENERAL rendering.
      message: 'Backup for [redacted] is stale (36 h since last sync, limit 24 h)',
    },
    {
      id: 5,
      severity: 'warning',
      source: 'monitoring',
      code: 'playback_admission_rejected',
      state: 'active',
      count: 2,
      created_at: '2026-12-19T11:00:00Z',
      updated_at: '2026-12-19T18:00:00Z',
      ack_by: null,
      ack_at: null,
      message: 'Playback admission rejected for a new stream',
    },
    {
      id: 6,
      severity: 'info',
      source: 'media',
      code: 'download_paused',
      state: 'resolved',
      count: 1,
      created_at: '2026-12-19T09:15:00Z',
      updated_at: '2026-12-19T10:00:00Z',
      ack_by: null,
      ack_at: null,
      message: 'Download paused due to storage/resource pressure',
    },
    {
      id: 7,
      severity: 'info',
      source: 'storage',
      code: 'ejection_completed',
      state: 'resolved',
      count: 1,
      created_at: '2026-12-18T22:12:00Z',
      updated_at: '2026-12-18T23:00:00Z',
      ack_by: null,
      ack_at: null,
      message: "Ejection completed for volume 'Farewell Foxtrot'",
    },
    {
      id: 8,
      severity: 'warning',
      source: 'host',
      code: 'host_thermal_issue',
      state: 'active',
      count: 1,
      created_at: '2026-12-18T20:00:00Z',
      updated_at: '2026-12-18T20:00:00Z',
      ack_by: null,
      ack_at: null,
      message: 'Host temperature high: 76 °C (limit 75 °C)',
    },
    {
      id: 9,
      severity: 'warning',
      source: 'storage',
      code: 'drive_removed',
      state: 'resolved',
      count: 1,
      created_at: '2026-12-18T18:30:00Z',
      updated_at: '2026-12-18T19:00:00Z',
      ack_by: null,
      ack_at: null,
      message: "Drive removed: 'Archive Drive Charlie'",
    },
    {
      id: 10,
      severity: 'info',
      source: 'storage',
      code: 'drive_attached',
      state: 'resolved',
      count: 1,
      created_at: '2026-12-18T17:00:00Z',
      updated_at: '2026-12-18T17:10:00Z',
      ack_by: null,
      ack_at: null,
      message: "Drive attached: 'Archive Drive Charlie'",
    },
    {
      id: 11,
      severity: 'info',
      source: 'storage',
      code: 'migration_completed',
      state: 'resolved',
      count: 1,
      created_at: '2026-12-18T10:00:00Z',
      updated_at: '2026-12-18T12:00:00Z',
      ack_by: null,
      ack_at: null,
      message: "Migration completed for volume 'Farewell Foxtrot'",
    },
    {
      id: 12,
      severity: 'warning',
      source: 'host',
      code: 'host_network_issue',
      state: 'active',
      count: 1,
      created_at: '2026-12-18T08:00:00Z',
      updated_at: '2026-12-18T08:00:00Z',
      ack_by: null,
      ack_at: null,
      message: 'Host network bandwidth low: 8000 kbps (floor 10000 kbps)',
    },
  ];
}

/* ------------------------------------------------------------------ */
/* Backup (backup/policy.py + backup/README.md §7–§8)                  */
/* ------------------------------------------------------------------ */

export function buildBackupUsers(): BackupUserStatusView[] {
  return [
    {
      username: 'backup-user-1',
      quota_bytes: 500_000_000_000,
      used_bytes: 320_000_000_000,
      state: 'fresh',
      last_sync_at: '2026-12-19T09:30:00Z',
      folders: [
        {
          name: 'phone-photos',
          device_class: 'phone',
          rel_path: 'phone-photos',
          server_folder_type: 'receive_only',
          versioning: {
            versioning_type: 'trashcan',
            cleanout_days: 0,
            keep_versions: null,
            max_age_days: 0,
            versions_path: '',
            cleanup_interval_s: 0,
            external_command: '',
          },
          bidirectional_deletion_opt_in: false,
        },
      ],
    },
    {
      username: 'backup-user-2',
      quota_bytes: 1_000_000_000_000,
      used_bytes: 410_000_000_000,
      state: 'stale',
      last_sync_at: '2026-12-17T21:00:00Z',
      folders: [
        {
          name: 'pc-docs',
          device_class: 'pc',
          rel_path: 'pc-docs',
          server_folder_type: 'receive_only',
          versioning: {
            versioning_type: 'staggered',
            cleanout_days: 0,
            keep_versions: null,
            max_age_days: 0,
            versions_path: '',
            cleanup_interval_s: 0,
            external_command: '',
          },
          bidirectional_deletion_opt_in: false,
        },
      ],
    },
  ];
}

export function buildRetentionPolicy(): RetentionPolicyView | null {
  return {
    approved_by: 'platform-administrator',
    approved_at: '2026-12-05T10:00:00Z',
    reason: 'Keep last 3 archived versions; older staggered versions beyond 365 days may be reviewed for pruning (R3 — display only in this scaffold).',
    keep_last_versions: 3,
    max_age_days: 365,
  };
}

/* ------------------------------------------------------------------ */
/* Media (media/README.md §1–§2, §6; authored pins, never deployed)    */
/* ------------------------------------------------------------------ */

export function buildMediaServices(): MediaServiceStatusView[] {
  return [
    { service: 'jellyfin', image: 'jellyfin/jellyfin:10.11.11', ports: ['8096/tcp (loopback)'], runtime_state: 'not_deployed' },
    { service: 'seerr', image: 'seerr/seerr:v3.5.2', ports: ['5055/tcp (loopback)'], runtime_state: 'not_deployed' },
    { service: 'radarr', image: 'linuxserver/radarr:7.0.3.10918-ls331', ports: ['7878/tcp (loopback)'], runtime_state: 'not_deployed' },
    { service: 'sonarr', image: 'linuxserver/sonarr:4.0.20', ports: ['8989/tcp (loopback)'], runtime_state: 'not_deployed' },
    { service: 'prowlarr', image: 'linuxserver/prowlarr:3.1.0', ports: ['9696/tcp (loopback)'], runtime_state: 'not_deployed' },
    { service: 'bazarr', image: 'linuxserver/bazarr:v1.6.3-ls377', ports: ['6767/tcp (loopback)'], runtime_state: 'not_deployed' },
    { service: 'qbittorrent', image: 'qbittorrentofficial/qbittorrent-nox:5.3.1-lt1-1', ports: ['8080/tcp (loopback)', '6881/tcp+udp'], runtime_state: 'not_deployed' },
  ];
}

export function buildDownloadQueue(): DownloadQueueItemView[] {
  return [
    {
      id: 'dl-001',
      title: 'download-staging-sample.bin',
      volume_key: 'fs:2b4d6f8a13579bdf',
      state: 'staging',
      size_bytes: 812_000_000,
    },
    {
      id: 'dl-002',
      title: 'series-sample-s01e02.mkv',
      volume_key: 'fs:3f2a9c1d5e7b4062',
      state: 'completed',
      size_bytes: 1_310_720_000,
    },
  ];
}

export function buildLastThrottlingPlan(): ThrottlingPlanView {
  return {
    outcome: 'temporarily_reject',
    steps: [
      {
        action: 'preserve_active_streams',
        detail: 'Guarantee, never a control call (§9.2 #1).',
        workload_class: 'existing_playback',
        priority_rank: 2,
      },
      {
        action: 'throttle_pause_background_downloads',
        detail: 'qBittorrent global rate limit / pause (§9.2 #2), expanded per §9.3 yield order.',
        workload_class: 'seeding',
        priority_rank: 7,
      },
      {
        action: 'throttle_pause_background_downloads',
        detail: 'Media downloads yield after seeding (§9.3).',
        workload_class: 'media_downloads',
        priority_rank: 6,
      },
      {
        action: 'defer_library_and_maintenance',
        detail: 'Postpone *arr scans and metadata refreshes (§9.2 #3).',
        workload_class: 'maintenance',
        priority_rank: 8,
      },
      {
        action: 'reject_new_streams',
        detail: 'New playback refused while caps are exhausted (§9.2 #5).',
        workload_class: 'new_playback_admission',
        priority_rank: 4,
      },
    ],
    alternative: { kind: 'lower_bitrate', detail: 'Lower-bitrate rendition available.', max_bitrate_kbps: 8_000 },
    retry_advisable: true,
    reason_codes: ['total_stream_cap_reached', 'policy_defaults_require_benchmark_evidence'],
  };
}

/* ------------------------------------------------------------------ */
/* Identity (controlplane/models.py IdentityRolesResponse /            */
/* IdentityCapabilitiesResponse; identity/model.py CAPABILITY_CELLS)   */
/* ------------------------------------------------------------------ */

/**
 * Reconciled identity-roles response: `role_id` (not `role`), SORTED
 * per-domain capability sets (the API sorts), the grant-gated ids and the
 * §6 grant rule as text. Grant RECORDS are not served (deferred).
 */
export function buildIdentityRoles(): IdentityRolesResponse {
  return {
    generated_at: GENERATED_AT,
    roles: [
      {
        role_id: 'platform_administrator',
        display_name: 'Platform Administrator',
        media_capabilities: [],
        backup_capabilities: [],
      },
      {
        role_id: 'media_administrator',
        display_name: 'Media Administrator',
        media_capabilities: [
          'approve_requests',
          'browse_permitted_library',
          'change_quality_profiles',
          'delete_or_move_library_files',
          'manage_download_queue',
          'manage_media_users',
          'personal_watch_history_and_continue_watching',
          'stream',
          'submit_movie_series_request',
          'view_system_resource_details',
        ],
        backup_capabilities: [],
      },
      {
        role_id: 'backup_administrator',
        display_name: 'Backup Administrator',
        media_capabilities: [],
        backup_capabilities: [
          'configure_backup_jobs',
          'manage_quotas_and_retention',
          'manage_shared_folders',
          'restore_own_files',
          'upload_sync_own_files',
          'view_own_files',
          'view_physical_drive_inventory',
        ],
      },
      {
        role_id: 'general_media_user',
        display_name: 'General Media User',
        media_capabilities: [
          'browse_permitted_library',
          'personal_watch_history_and_continue_watching',
          'stream',
          'submit_movie_series_request',
          'view_limited_system_status',
        ],
        backup_capabilities: [],
      },
      {
        role_id: 'general_backup_user',
        display_name: 'General Backup User',
        media_capabilities: [],
        backup_capabilities: [
          'access_assigned_shared_folders',
          'configure_own_device_backup_settings',
          'restore_own_files',
          'upload_sync_own_files',
          'view_own_files',
        ],
      },
      {
        role_id: 'read_only_operator',
        display_name: 'Read-only Operator',
        media_capabilities: [],
        backup_capabilities: [],
      },
    ],
    cross_user_grant_capabilities: [
      'access_another_users_files',
      'delete_another_users_data',
    ],
    grant_rule:
      "Administrative access to another user's private backup data must be " +
      'explicit, logged and auditable. Do not treat a generic administrator ' +
      'role as blanket consent to browse personal files.',
  };
}

/** Sorted capability id lists (the API serves them sorted). */
const MEDIA_CAPABILITY_IDS_SORTED = [
  'approve_requests',
  'browse_permitted_library',
  'change_quality_profiles',
  'delete_or_move_library_files',
  'manage_download_queue',
  'manage_media_users',
  'personal_watch_history_and_continue_watching',
  'stream',
  'submit_movie_series_request',
  'view_limited_system_status',
  'view_system_resource_details',
];

const BACKUP_CAPABILITY_IDS_SORTED = [
  'access_another_users_files',
  'access_assigned_shared_folders',
  'configure_backup_jobs',
  'configure_own_device_backup_settings',
  'delete_another_users_data',
  'manage_quotas_and_retention',
  'manage_shared_folders',
  'restore_own_files',
  'upload_sync_own_files',
  'view_own_files',
  'view_physical_drive_inventory',
];

/**
 * The 38 §6 permission-table cells (20 media + 18 backup, table order),
 * transcribed verbatim from identity/model.py `CAPABILITY_CELLS` — the same
 * transcription the server crosscheck test pins against the live model.
 */
export function buildIdentityCapabilities(): IdentityCapabilitiesResponse {
  return {
    generated_at: GENERATED_AT,
    media_capabilities: MEDIA_CAPABILITY_IDS_SORTED,
    backup_capabilities: BACKUP_CAPABILITY_IDS_SORTED,
    cross_user_grant_capabilities: [
      'access_another_users_files',
      'delete_another_users_data',
    ],
    cells: [
      // ---- §6 "Media permissions" table (20 cells, table order) ----
      { domain: 'media', row: 'Browse permitted library', column: 'Admin', cell: 'Yes', capability: 'browse_permitted_library', granted_roles: ['media_administrator'], requires_explicit_grant: false, note: null },
      { domain: 'media', row: 'Browse permitted library', column: 'General user', cell: 'Yes', capability: 'browse_permitted_library', granted_roles: ['general_media_user'], requires_explicit_grant: false, note: null },
      { domain: 'media', row: 'Stream', column: 'Admin', cell: 'Yes', capability: 'stream', granted_roles: ['media_administrator'], requires_explicit_grant: false, note: null },
      { domain: 'media', row: 'Stream', column: 'General user', cell: 'Yes', capability: 'stream', granted_roles: ['general_media_user'], requires_explicit_grant: false, note: null },
      { domain: 'media', row: 'Personal watch history and continue watching', column: 'Admin', cell: 'Yes', capability: 'personal_watch_history_and_continue_watching', granted_roles: ['media_administrator'], requires_explicit_grant: false, note: null },
      { domain: 'media', row: 'Personal watch history and continue watching', column: 'General user', cell: 'Yes', capability: 'personal_watch_history_and_continue_watching', granted_roles: ['general_media_user'], requires_explicit_grant: false, note: null },
      { domain: 'media', row: 'Submit movie/series request', column: 'Admin', cell: 'Yes', capability: 'submit_movie_series_request', granted_roles: ['media_administrator'], requires_explicit_grant: false, note: null },
      { domain: 'media', row: 'Submit movie/series request', column: 'General user', cell: 'Yes', capability: 'submit_movie_series_request', granted_roles: ['general_media_user'], requires_explicit_grant: false, note: null },
      { domain: 'media', row: 'Approve requests', column: 'Admin', cell: 'Yes', capability: 'approve_requests', granted_roles: ['media_administrator'], requires_explicit_grant: false, note: null },
      { domain: 'media', row: 'Approve requests', column: 'General user', cell: 'No', capability: null, granted_roles: [], requires_explicit_grant: false, note: null },
      { domain: 'media', row: 'Manage download queue', column: 'Admin', cell: 'Yes', capability: 'manage_download_queue', granted_roles: ['media_administrator'], requires_explicit_grant: false, note: null },
      { domain: 'media', row: 'Manage download queue', column: 'General user', cell: 'No', capability: null, granted_roles: [], requires_explicit_grant: false, note: null },
      { domain: 'media', row: 'Change quality profiles', column: 'Admin', cell: 'Yes', capability: 'change_quality_profiles', granted_roles: ['media_administrator'], requires_explicit_grant: false, note: null },
      { domain: 'media', row: 'Change quality profiles', column: 'General user', cell: 'No', capability: null, granted_roles: [], requires_explicit_grant: false, note: null },
      { domain: 'media', row: 'Delete or move library files', column: 'Admin', cell: 'Yes', capability: 'delete_or_move_library_files', granted_roles: ['media_administrator'], requires_explicit_grant: false, note: null },
      { domain: 'media', row: 'Delete or move library files', column: 'General user', cell: 'No', capability: null, granted_roles: [], requires_explicit_grant: false, note: null },
      { domain: 'media', row: 'Manage media users', column: 'Admin', cell: 'Yes', capability: 'manage_media_users', granted_roles: ['media_administrator'], requires_explicit_grant: false, note: null },
      { domain: 'media', row: 'Manage media users', column: 'General user', cell: 'No', capability: null, granted_roles: [], requires_explicit_grant: false, note: null },
      { domain: 'media', row: 'View system resource details', column: 'Admin', cell: 'Yes', capability: 'view_system_resource_details', granted_roles: ['media_administrator'], requires_explicit_grant: false, note: null },
      { domain: 'media', row: 'View system resource details', column: 'General user', cell: 'Limited status only', capability: 'view_limited_system_status', granted_roles: ['general_media_user'], requires_explicit_grant: false, note: "§6 general cell is 'Limited status only': a lesser view than the admin's full details, encoded as a distinct capability.  No implicit subsumption — see README open question Q3." },
      // ---- §6 "Backup permissions" table (18 cells, table order) ----
      { domain: 'backup', row: 'View own files', column: 'Backup admin', cell: 'Yes', capability: 'view_own_files', granted_roles: ['backup_administrator'], requires_explicit_grant: false, note: null },
      { domain: 'backup', row: 'View own files', column: 'General user', cell: 'Yes', capability: 'view_own_files', granted_roles: ['general_backup_user'], requires_explicit_grant: false, note: null },
      { domain: 'backup', row: 'Upload/synchronize own files', column: 'Backup admin', cell: 'Yes', capability: 'upload_sync_own_files', granted_roles: ['backup_administrator'], requires_explicit_grant: false, note: null },
      { domain: 'backup', row: 'Upload/synchronize own files', column: 'General user', cell: 'Yes', capability: 'upload_sync_own_files', granted_roles: ['general_backup_user'], requires_explicit_grant: false, note: null },
      { domain: 'backup', row: 'Restore own files', column: 'Backup admin', cell: 'Yes', capability: 'restore_own_files', granted_roles: ['backup_administrator'], requires_explicit_grant: false, note: null },
      { domain: 'backup', row: 'Restore own files', column: 'General user', cell: 'Yes', capability: 'restore_own_files', granted_roles: ['general_backup_user'], requires_explicit_grant: false, note: null },
      { domain: 'backup', row: "Access another user's files", column: 'Backup admin', cell: 'Explicit audited permission', capability: 'access_another_users_files', granted_roles: [], requires_explicit_grant: true, note: "Never role-derived (brief SPR1-A3-01 criterion 4 and §6 CROSS_USER_GRANT_RULE).  Reachable only via an explicit, auditable BackupAccessGrant." },
      { domain: 'backup', row: "Access another user's files", column: 'General user', cell: 'No', capability: null, granted_roles: [], requires_explicit_grant: false, note: null },
      { domain: 'backup', row: 'Manage quotas and retention', column: 'Backup admin', cell: 'Yes', capability: 'manage_quotas_and_retention', granted_roles: ['backup_administrator'], requires_explicit_grant: false, note: null },
      { domain: 'backup', row: 'Manage quotas and retention', column: 'General user', cell: 'No', capability: null, granted_roles: [], requires_explicit_grant: false, note: null },
      { domain: 'backup', row: 'Configure backup jobs', column: 'Backup admin', cell: 'Yes', capability: 'configure_backup_jobs', granted_roles: ['backup_administrator'], requires_explicit_grant: false, note: null },
      { domain: 'backup', row: 'Configure backup jobs', column: 'General user', cell: 'Limited device settings', capability: 'configure_own_device_backup_settings', granted_roles: ['general_backup_user'], requires_explicit_grant: false, note: "§6 general cell is 'Limited device settings': the user configures backup settings for their own devices only (§6 role text: 'accesses only their own backup space')." },
      { domain: 'backup', row: "Delete another user's data", column: 'Backup admin', cell: 'Restricted, audited', capability: 'delete_another_users_data', granted_roles: [], requires_explicit_grant: true, note: "Never role-derived.  'Restricted, audited' is not a role grant: §6 CROSS_USER_GRANT_RULE applies to all administrative access to another user's private backup data, deletion included." },
      { domain: 'backup', row: "Delete another user's data", column: 'General user', cell: 'No', capability: null, granted_roles: [], requires_explicit_grant: false, note: null },
      { domain: 'backup', row: 'View physical drive inventory', column: 'Backup admin', cell: 'Yes', capability: 'view_physical_drive_inventory', granted_roles: ['backup_administrator'], requires_explicit_grant: false, note: null },
      { domain: 'backup', row: 'View physical drive inventory', column: 'General user', cell: 'No', capability: null, granted_roles: [], requires_explicit_grant: false, note: null },
      { domain: 'backup', row: 'Manage shared folders', column: 'Backup admin', cell: 'Yes', capability: 'manage_shared_folders', granted_roles: ['backup_administrator'], requires_explicit_grant: false, note: null },
      { domain: 'backup', row: 'Manage shared folders', column: 'General user', cell: 'Only assigned shares', capability: 'access_assigned_shared_folders', granted_roles: ['general_backup_user'], requires_explicit_grant: false, note: "§6 general cell is 'Only assigned shares'; the §6 role text says the General Backup User 'accesses ... explicitly shared folders' — encoded as an access scope, not share administration." },
    ],
  };
}

/** §9.3 default order re-exported for the media view display. */
export { DEFAULT_WORKLOAD_PRIORITY_ORDER, VOLUME_TRANSITIONS };
