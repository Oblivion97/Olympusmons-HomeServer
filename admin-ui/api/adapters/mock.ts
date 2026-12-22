/**
 * Mock adapter — in-memory transport seeded from contract-shaped fixtures.
 *
 * NO live network calls: this adapter routes the client's read endpoints onto
 * in-memory, contract-shaped fixtures (api/adapters/fixtures.ts), deep-copies
 * every response (callers cannot mutate the seed data), and fails closed on
 * unknown routes/keys with the same `ApiProblem` the HTTP adapter would
 * produce. Wrap it in `createValidatingTransport` (api/adapters/validate.ts)
 * to run every payload through the response guards — the default client
 * factory in `api/config.ts` always does.
 *
 * SPR2-A6-02: reconciled with the integrated control-plane API. The mock
 * mirrors the real routes and shapes: volume detail without inline audit and
 * with `thresholds`/`guard` always null (Q4), the merged `/audit` surface,
 * the §7.9 `/volumes/{key}/dependencies` route (Q6), the reconciled
 * identity responses, and the integrated notifications list (SPR2-A0-05,
 * ADR-0005 audience rule). Deferred server-side surfaces (explorer,
 * admission stores, backup users, media status) keep fixture service for
 * development — marked in `ENDPOINTS` and CONTRACT.md §1.
 */

const DEFAULT_NOTIFICATION_LIMIT = 50;
const MAX_NOTIFICATION_LIMIT = 500;

import type { AdminTransport, TransportSource } from '../client';
import { ApiProblem } from '../errors';
import {
  parseAllocationSummary,
  parseBackupUserStatus,
  parseDownloadQueueItem,
  parseFileRecord,
  parseMediaServiceStatus,
  parseAdmissionDecisionItem,
  parseAdmissionPolicy,
  parseNotificationRecord,
  parseRetentionPolicy,
  parseRoleView,
  parseThrottlingPlan,
  parseVolumeRecord,
  parseDependencyRecord,
  parseAuditEvent,
} from '../guards';
import {
  NOTIFICATION_SEVERITIES,
  NOTIFICATION_STATES,
  VOLUME_STATES,
  type AuditResponse,
  type NotificationListResponseView,
  type VolumeDetailResponse,
  type VolumeRecord,
} from '../types';
import {
  GENERATED_AT,
  buildVolumeInfo,
  buildAdmissionDecisions,
  buildAdmissionPolicy,
  buildNotifications,
  buildAllocation,
  buildBackupUsers,
  buildDependencies,
  buildDependencyAuditEvents,
  buildDownloadQueue,
  buildFileInventory,
  buildIdentityCapabilities,
  buildIdentityRoles,
  buildLastThrottlingPlan,
  buildLocateResult,
  buildMediaServices,
  buildReconciliation,
  buildRetentionPolicy,
  buildVolumeAuditEvents,
  buildVolumes,
} from './fixtures';

const DEFAULT_AUDIT_LIMIT = 50;
const MAX_AUDIT_LIMIT = 500;

function deepCopy<T>(value: T): T {
  return JSON.parse(JSON.stringify(value)) as T;
}

/**
 * In-memory transport seeded from contract-shaped fixtures.
 * `delayMs` simulates latency (0 in tests; a small value in the UI).
 */
export class MockAdapter implements AdminTransport {
  readonly source: TransportSource = {
    mode: 'mock',
    note: 'mock fixtures (contract-shaped synthetic data)',
  };

  private readonly volumes: VolumeRecord[];
  private readonly files: ReturnType<typeof parseFileRecord>[];
  private readonly decisions: ReturnType<typeof parseAdmissionDecisionItem>[];
  private readonly policy: ReturnType<typeof parseAdmissionPolicy>;
  private readonly notifications: ReturnType<typeof parseNotificationRecord>[];
  private readonly users: ReturnType<typeof parseBackupUserStatus>[];
  private readonly retention: ReturnType<typeof parseRetentionPolicy>;
  private readonly services: ReturnType<typeof parseMediaServiceStatus>[];
  private readonly queue: ReturnType<typeof parseDownloadQueueItem>[];
  private readonly throttlingPlan: ReturnType<typeof parseThrottlingPlan>;
  private readonly identityRoles: ReturnType<typeof buildIdentityRoles>;
  private readonly identityCapabilities: ReturnType<typeof buildIdentityCapabilities>;
  private readonly volumeAuditEvents: ReturnType<typeof buildVolumeAuditEvents>;
  private readonly dependencyAuditEvents: ReturnType<typeof buildDependencyAuditEvents>;
  private readonly dependenciesByVolume: Map<string, ReturnType<typeof parseDependencyRecord>[]>;
  private readonly delayMs: number;

  constructor(options?: { delayMs?: number }) {
    this.delayMs = options?.delayMs ?? 0;
    this.volumes = buildVolumes().map(parseVolumeRecord);
    this.files = buildFileInventory().map(parseFileRecord);
    this.decisions = buildAdmissionDecisions().map(parseAdmissionDecisionItem);
    this.policy = parseAdmissionPolicy(buildAdmissionPolicy());
    this.notifications = buildNotifications().map(parseNotificationRecord);
    this.users = buildBackupUsers().map(parseBackupUserStatus);
    this.retention = parseRetentionPolicy(buildRetentionPolicy());
    this.services = buildMediaServices().map(parseMediaServiceStatus);
    this.queue = buildDownloadQueue().map(parseDownloadQueueItem);
    this.throttlingPlan = parseThrottlingPlan(buildLastThrottlingPlan());
    this.identityRoles = buildIdentityRoles();
    this.identityCapabilities = buildIdentityCapabilities();
    this.volumeAuditEvents = buildVolumeAuditEvents().map(parseAuditEvent) as ReturnType<typeof buildVolumeAuditEvents>;
    this.dependencyAuditEvents = buildDependencyAuditEvents().map(parseAuditEvent) as ReturnType<typeof buildDependencyAuditEvents>;
    this.dependenciesByVolume = new Map();
  }

  async request<T>(path: string, init?: { query?: Record<string, string> }): Promise<T> {
    if (this.delayMs > 0) {
      await new Promise((resolve) => setTimeout(resolve, this.delayMs));
    }
    return deepCopy(this.route(path, init?.query ?? {})) as T;
  }

  private findVolume(key: string): VolumeRecord {
    const volume = this.volumes.find((v) => v.volume_key === key);
    if (!volume) {
      throw new ApiProblem(
        'unknown_volume',
        `no volume with key '${key}' in the volume registry`,
      );
    }
    return volume;
  }

  private dependenciesFor(key: string): ReturnType<typeof parseDependencyRecord>[] {
    const cached = this.dependenciesByVolume.get(key);
    if (cached) return cached;
    const parsed = buildDependencies(key).map(parseDependencyRecord);
    this.dependenciesByVolume.set(key, parsed);
    return parsed;
  }

  /**
   * Merged audit surface (both registries), mirroring the API's
   * `/api/v1/audit` (live-probed SPR2-A6-07): filter by volume/category,
   * merge, sort newest-first, cap at `limit`, report `truncated`.
   */
  private auditResponse(query: Record<string, string>): AuditResponse {
    // FastAPI validates Query constraints BEFORE the handler body runs, so
    // a bad `limit` answers 400 even alongside an unknown volume_key —
    // mirror that ordering (probed: ghost key + limit=0 → the limit 400).
    const rawLimit = query['limit'] ?? String(DEFAULT_AUDIT_LIMIT);
    const limit = Number(rawLimit);
    if (!Number.isInteger(limit)) {
      throw new ApiProblem('bad_request', 'request does not match the API contract', {
        details: [
          {
            loc: ['query', 'limit'],
            msg: 'Input should be a valid integer, unable to parse string as an integer',
            type: 'int_parsing',
          },
        ],
      });
    }
    if (limit < 1) {
      throw new ApiProblem('bad_request', 'request does not match the API contract', {
        details: [
          { loc: ['query', 'limit'], msg: 'Input should be greater than or equal to 1', type: 'greater_than_equal' },
        ],
      });
    }
    if (limit > MAX_AUDIT_LIMIT) {
      throw new ApiProblem('bad_request', 'request does not match the API contract', {
        details: [
          { loc: ['query', 'limit'], msg: `Input should be less than or equal to ${MAX_AUDIT_LIMIT}`, type: 'less_than_equal' },
        ],
      });
    }
    const volumeKey = query['volume_key'];
    let volumeId: number | null = null;
    if (volumeKey !== undefined) {
      // Live-probed: `volume_key=''` (present-but-empty) is NOT None — the
      // registry lookup runs and answers 404 unknown_volume. The typed
      // client omits empty filters, so this path is drift-proofing only.
      volumeId = this.findVolume(volumeKey).id;
    }
    const category = query['category'];

    let merged: Array<ReturnType<typeof parseAuditEvent>> = [
      ...this.volumeAuditEvents,
      ...this.dependencyAuditEvents,
    ];
    if (volumeKey !== undefined) {
      merged = merged.filter(
        (event) =>
          (event.source === 'volume_registry' && event.volume_id === volumeId) ||
          (event.source === 'dependency_registry' && event.volume_key === volumeKey),
      );
    }
    if (category !== undefined) {
      // Live-probed: `category=''` is an equality filter matching NOTHING
      // (honest empty feed, count 0) — NOT a "no filter" sentinel.
      merged = merged.filter((event) => event.category === category);
    }
    // Both registries stamp ISO-8601 UTC at second precision, so
    // lexicographic order is chronological (mirrors controlplane/app.py).
    merged.sort((a, b) => (a.occurred_at < b.occurred_at ? 1 : a.occurred_at > b.occurred_at ? -1 : 0));
    const truncated = merged.length > limit;
    const events = merged.slice(0, limit);
    return {
      generated_at: GENERATED_AT,
      count: events.length,
      limit,
      truncated,
      events,
    };
  }

  /**
   * Notification list page (SPR2-A0-05 store shape), mirroring the live
   * handler (controlplane/app.py): severity/state filters validated as
   * 400 `validation_error` (in-handler checks), `source` must be a
   * non-empty string, `limit` (1–500) and `offset` (≥ 0) are FastAPI
   * Query constraints → out-of-range/non-integer values answer 400
   * `bad_request` ("request does not match the API contract"). Newest-first
   * by created_at; `total` is the exact count matching the filters; the
   * page is the offset slice.
   */
  private notificationsResponse(query: Record<string, string>): NotificationListResponseView {
    const severity = query['severity'];
    if (severity !== undefined && severity !== '') {
      if (!(NOTIFICATION_SEVERITIES as readonly string[]).includes(severity)) {
        throw new ApiProblem(
          'validation_error',
          `unknown notification severity '${severity}'; expected one of ${JSON.stringify(
            NOTIFICATION_SEVERITIES,
          )}`,
        );
      }
    }
    const state = query['state'];
    if (state !== undefined && state !== '') {
      if (!(NOTIFICATION_STATES as readonly string[]).includes(state)) {
        throw new ApiProblem(
          'validation_error',
          `unknown notification state '${state}'; expected one of ${JSON.stringify(
            NOTIFICATION_STATES,
          )}`,
        );
      }
    }
    const source = query['source'];
    if (source !== undefined && source.trim() === '') {
      throw new ApiProblem(
        'validation_error',
        'source filter must be a non-empty string (store contract: equality filter)',
      );
    }
    const rawLimit = query['limit'] ?? String(DEFAULT_NOTIFICATION_LIMIT);
    const limit = Number(rawLimit);
    if (!Number.isInteger(limit) || limit < 1 || limit > MAX_NOTIFICATION_LIMIT) {
      throw new ApiProblem('bad_request', 'request does not match the API contract', {
        details: [
          {
            loc: ['query', 'limit'],
            msg: `Input should be an integer between 1 and ${MAX_NOTIFICATION_LIMIT}`,
            type: 'int_parsing',
          },
        ],
      });
    }
    const rawOffset = query['offset'] ?? '0';
    const offset = Number(rawOffset);
    if (!Number.isInteger(offset) || offset < 0) {
      throw new ApiProblem('bad_request', 'request does not match the API contract', {
        details: [
          {
            loc: ['query', 'offset'],
            msg: 'Input should be greater than or equal to 0',
            type: 'greater_than_equal',
          },
        ],
      });
    }

    let records = [...this.notifications];
    if (severity !== undefined && severity !== '') {
      records = records.filter((n) => n.severity === severity);
    }
    if (source !== undefined) {
      records = records.filter((n) => n.source === source);
    }
    if (state !== undefined && state !== '') {
      records = records.filter((n) => n.state === state);
    }
    // Newest-first (created_at), stable within equal stamps.
    records.sort((a, b) =>
      a.created_at < b.created_at ? 1 : a.created_at > b.created_at ? -1 : a.id - b.id,
    );
    const total = records.length;
    const page = records.slice(offset, offset + limit);
    return {
      generated_at: GENERATED_AT,
      notifications: page,
      count: page.length,
      total,
      limit,
      offset,
    };
  }

  private route(path: string, query: Record<string, string>): unknown {
    const explorerFiles = /^\/api\/v1\/explorer\/volume\/([^/]+)\/files$/.exec(path);
    if (explorerFiles) {
      // RECONCILED §7.7 per-volume view: nested `volume` info from the
      // registry, sorted by path. An UNKNOWN key is NOT an error — the
      // API serves `volume: null` with an empty list (honest C5 null; the
      // inventory may hold rows for a key the registry no longer lists).
      const key = decodeURIComponent(explorerFiles[1] as string);
      if (!this.volumes.some((v) => v.volume_key === key)) {
        return { generated_at: GENERATED_AT, volume: null, files: [], count: 0 };
      }
      const files = this.files
        .filter((f) => f.volume_key === key)
        .sort((a, b) => (a.path < b.path ? -1 : a.path > b.path ? 1 : 0));
      return {
        generated_at: GENERATED_AT,
        volume: buildVolumeInfo(key),
        files,
        count: files.length,
      };
    }

    const volumeDetail = /^\/api\/v1\/volumes\/([^/]+)$/.exec(path);
    if (volumeDetail) {
      const key = decodeURIComponent(volumeDetail[1] as string);
      const volume = this.findVolume(key);
      // Reconciliation Q4/C5: allocation only for KNOWN capacity; thresholds
      // and guard are always null (no telemetry path, no mount-probe path).
      const detail: VolumeDetailResponse = {
        volume,
        allocation:
          volume.capacity_bytes !== null
            ? parseAllocationSummary(buildAllocation(key) ?? {})
            : null,
        thresholds: null,
        guard: null,
      };
      return detail;
    }

    const volumeDependencies = /^\/api\/v1\/volumes\/([^/]+)\/dependencies$/.exec(path);
    if (volumeDependencies) {
      const key = decodeURIComponent(volumeDependencies[1] as string);
      this.findVolume(key); // cross-reference integrity (mirrors the API)
      const dependencies = this.dependenciesFor(key);
      return {
        volume_key: key,
        dependencies,
        count: dependencies.length,
        generated_at: GENERATED_AT,
      };
    }

    switch (path) {
      case '/api/v1/volumes': {
        const state = query['state'];
        if (state !== undefined && !(VOLUME_STATES as readonly string[]).includes(state)) {
          throw new ApiProblem(
            'validation_error',
            `unknown volume state '${state}'; expected one of ${JSON.stringify(VOLUME_STATES)}`,
          );
        }
        const volumes =
          state === undefined ? this.volumes : this.volumes.filter((v) => v.state === state);
        return { volumes, generated_at: GENERATED_AT, count: volumes.length };
      }
      case '/api/v1/audit':
        return this.auditResponse(query);
      case '/api/v1/identity/roles':
        return this.identityRoles;
      case '/api/v1/identity/capabilities':
        return this.identityCapabilities;
      // ---- Storage Explorer (SPR2-A0-06 INTEGRATED; §11 semantics) ----
      case '/api/v1/explorer/search': {
        const path = query['path'];
        if (path === undefined || path.trim() === '') {
          throw new ApiProblem(
            'validation_error',
            'path query parameter is required (the explorer answers per path, §7.6)',
          );
        }
        return buildLocateResult(path);
      }
      case '/api/v1/explorer/reconciliation': {
        // RECONCILED: the API serves the LATEST single report (read from
        // the inventory's `inventory_scan_applied` audit event), not a
        // per-volume list; `report: null` would be the honest unknown.
        return {
          generated_at: GENERATED_AT,
          report: buildReconciliation(),
          source: 'inventory_scan_applied audit event',
        };
      }
      case '/api/v1/admission/decisions':
        return { decisions: this.decisions, generated_at: GENERATED_AT };
      case '/api/v1/admission/policy':
        return { policy: this.policy, generated_at: GENERATED_AT };
      case '/api/v1/notifications':
        return this.notificationsResponse(query);
      case '/api/v1/backup/users':
        return { users: this.users, retention: this.retention, generated_at: GENERATED_AT };
      case '/api/v1/media/status':
        return {
          services: this.services,
          download_queue: this.queue,
          last_throttling_plan: this.throttlingPlan,
          generated_at: GENERATED_AT,
        };
      default:
        throw new ApiProblem(
          'not_found',
          `Unknown endpoint: ${path} (this mock serves the reconciled read-only surface — see api/CONTRACT.md §1)`,
        );
    }
  }
}
