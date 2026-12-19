/**
 * Mock adapter (SPR1-A6-01) — the ONLY transport the UI uses.
 *
 * NO live network calls: this adapter routes the client's read endpoints onto
 * in-memory, contract-shaped fixtures (api/adapters/fixtures.ts), deep-copies
 * every response (callers cannot mutate the seed data), and fails closed on
 * unknown routes/keys with the same `ApiProblem` the HTTP adapter would
 * produce. Fixture payloads pass the same shape guards the HTTP adapter
 * applies, so a fixture that drifts from the contract fails in tests.
 *
 * ⚠️ PRE-API-SPEC DRAFT — Phase 5 must reconcile or amend.
 */

import type { AdminTransport } from '../client';
import { ApiProblem } from '../errors';
import {
  parseAdmissionDecisionItem,
  parseAdmissionPolicy,
  parseAlertRecord,
  parseAllocationSummary,
  parseAuditEvent,
  parseBackupAccessGrant,
  parseBackupUserStatus,
  parseDownloadQueueItem,
  parseFileLocationRecord,
  parseInventoryCoverage,
  parseMediaServiceStatus,
  parseMountSafetyDecision,
  parseRetentionPolicy,
  parseRoleView,
  parseThresholdDecision,
  parseThrottlingPlan,
  parseVolumeRecord,
} from '../guards';
import type {
  AdmissionDecisionItem,
  AdmissionPolicyView,
  AlertRecordView,
  AllocationSummary,
  AuditEvent,
  BackupAccessGrantView,
  BackupUserStatusView,
  DependencyRecordView,
  DownloadQueueItemView,
  FileLocationRecord,
  IdentityOverviewResponse,
  InventoryCoverage,
  MediaServiceStatusView,
  MountSafetyDecisionView,
  RetentionPolicyView,
  RoleView,
  ThrottlingPlanView,
  ThresholdDecisionView,
  VolumeDetailResponse,
  VolumeRecord,
} from '../types';
import {
  GENERATED_AT,
  buildAdmissionDecisions,
  buildAdmissionPolicy,
  buildAlerts,
  buildAllocation,
  buildAuditEvents,
  buildBackupUsers,
  buildDependencies,
  buildDownloadQueue,
  buildFileInventory,
  buildGuard,
  buildIdentityOverview,
  buildInventoryCoverage,
  buildLastThrottlingPlan,
  buildMediaServices,
  buildRetentionPolicy,
  buildThresholds,
  buildVolumes,
} from './fixtures';

function deepCopy<T>(value: T): T {
  return JSON.parse(JSON.stringify(value)) as T;
}

/**
 * In-memory transport seeded from contract-shaped fixtures.
 * `delayMs` simulates latency (0 in tests; a small value in the UI).
 */
export class MockAdapter implements AdminTransport {
  private readonly volumes: VolumeRecord[];
  private readonly files: FileLocationRecord[];
  private readonly coverage: InventoryCoverage;
  private readonly decisions: AdmissionDecisionItem[];
  private readonly policy: AdmissionPolicyView;
  private readonly alerts: AlertRecordView[];
  private readonly users: BackupUserStatusView[];
  private readonly retention: RetentionPolicyView | null;
  private readonly services: MediaServiceStatusView[];
  private readonly queue: DownloadQueueItemView[];
  private readonly throttlingPlan: ThrottlingPlanView;
  private readonly identity: IdentityOverviewResponse;
  private readonly delayMs: number;

  constructor(options?: { delayMs?: number }) {
    this.delayMs = options?.delayMs ?? 0;
    this.volumes = buildVolumes().map(parseVolumeRecord);
    this.files = buildFileInventory().map(parseFileLocationRecord);
    this.coverage = parseInventoryCoverage(buildInventoryCoverage());
    this.decisions = buildAdmissionDecisions().map(parseAdmissionDecisionItem);
    this.policy = parseAdmissionPolicy(buildAdmissionPolicy());
    this.alerts = buildAlerts().map(parseAlertRecord);
    this.users = buildBackupUsers().map(parseBackupUserStatus);
    this.retention = parseRetentionPolicy(buildRetentionPolicy());
    this.services = buildMediaServices().map(parseMediaServiceStatus);
    this.queue = buildDownloadQueue().map(parseDownloadQueueItem);
    this.throttlingPlan = parseThrottlingPlan(buildLastThrottlingPlan());
    this.identity = {
      roles: buildIdentityOverview().roles.map(parseRoleView),
      grants: buildIdentityOverview().grants.map(parseBackupAccessGrant),
      grant_gated_capabilities: buildIdentityOverview().grant_gated_capabilities,
      generated_at: GENERATED_AT,
    };
  }

  async request<T>(path: string, init?: { query?: Record<string, string> }): Promise<T> {
    if (this.delayMs > 0) {
      await new Promise((resolve) => setTimeout(resolve, this.delayMs));
    }
    return deepCopy(this.route(path, init?.query ?? {})) as T;
  }

  private findVolume(key: string): VolumeRecord {
    const volume = this.volumes.find((v) => v.volume_key === key);
    if (!volume) throw new ApiProblem('unknown_volume', `No volume with key ${key}`);
    return volume;
  }

  private allocationOf(key: string): AllocationSummary | null {
    const raw = buildAllocation(key);
    return raw ? parseAllocationSummary(raw) : null;
  }

  private thresholdsOf(key: string): ThresholdDecisionView | null {
    const raw = buildThresholds(key);
    return raw ? parseThresholdDecision(raw) : null;
  }

  private guardOf(key: string): MountSafetyDecisionView | null {
    const raw = buildGuard(key);
    return raw ? parseMountSafetyDecision(raw) : null;
  }

  private auditOf(key: string): AuditEvent[] {
    return buildAuditEvents(key).map(parseAuditEvent);
  }

  private route(path: string, query: Record<string, string>): unknown {
    const volumeAudit = /^\/api\/v1\/volumes\/([^/]+)\/audit$/.exec(path);
    if (volumeAudit) {
      const key = decodeURIComponent(volumeAudit[1] as string);
      this.findVolume(key);
      return { events: this.auditOf(key), generated_at: GENERATED_AT };
    }

    const volumeDetail = /^\/api\/v1\/volumes\/([^/]+)$/.exec(path);
    if (volumeDetail) {
      const key = decodeURIComponent(volumeDetail[1] as string);
      const volume = this.findVolume(key);
      const detail: VolumeDetailResponse = {
        volume,
        allocation: this.allocationOf(key),
        thresholds: this.thresholdsOf(key),
        guard: this.guardOf(key),
        audit: this.auditOf(key),
      };
      return detail;
    }

    switch (path) {
      case '/api/v1/volumes':
        return { volumes: this.volumes, generated_at: GENERATED_AT };
      case '/api/v1/explorer/search': {
        const q = (query['q'] ?? '').trim().toLowerCase();
        const matches = q
          ? this.files.filter((f) =>
              [
                f.display_name,
                f.path,
                f.drive_friendly_name ?? '',
                f.ownership.user ?? '',
                f.ownership.application ?? '',
              ]
                .join(' ')
                .toLowerCase()
                .includes(q),
            )
          : [];
        return { query: q, matches, coverage: this.coverage, generated_at: GENERATED_AT };
      }
      case '/api/v1/admission/decisions':
        return { decisions: this.decisions, generated_at: GENERATED_AT };
      case '/api/v1/admission/policy':
        return { policy: this.policy, generated_at: GENERATED_AT };
      case '/api/v1/alerts':
        return { alerts: this.alerts, generated_at: GENERATED_AT };
      case '/api/v1/backup/users':
        return { users: this.users, retention: this.retention, generated_at: GENERATED_AT };
      case '/api/v1/media/status':
        return {
          services: this.services,
          download_queue: this.queue,
          last_throttling_plan: this.throttlingPlan,
          generated_at: GENERATED_AT,
        };
      case '/api/v1/identity/roles':
        return this.identity;
      default:
        throw new ApiProblem('not_found', `Unknown endpoint: ${path}`);
    }
  }

  /** §7.9 draft dependency records for a volume (used by the volumes view). */
  dependenciesFor(volumeKey: string): DependencyRecordView[] {
    return deepCopy(buildDependencies(volumeKey));
  }
}
