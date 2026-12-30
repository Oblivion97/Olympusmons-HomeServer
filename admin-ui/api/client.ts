/**
 * Typed admin client — READ-ONLY surface.
 *
 * SPR2-A6-02: reconciled with the integrated control-plane API
 * (controlplane/README.md §3 route inventory). GET requests only — there are
 * NO mutation methods: destructive and state-changing flows (approve, eject,
 * allocation changes, acknowledgement …) are later tasks with impact-preview
 * + confirmation UX, and this client must not offer them at all. The API's
 * one POST (`/api/v1/admission/evaluate`, pure computation) is deliberately
 * NOT called by this client — the read-only UI consumes no admission store
 * (see CONTRACT.md §1/§4).
 */

import type {
  AdmissionDecisionListResponse,
  AdmissionPolicyResponse,
  AuditResponse,
  BackupStatusListResponse,
  DependencyListResponse,
  ExplorerReconciliationResponseView,
  ExplorerSearchResponseView,
  ExplorerFileListResponseView,
  IdentityCapabilitiesResponse,
  IdentityRolesResponse,
  MediaStatusResponse,
  NotificationListResponseView,
  NotificationSeverity,
  NotificationState,
  VolumeDetailResponse,
  VolumeListResponse,
  VolumeState,
} from './types';

/** Where a transport's data comes from — surfaced by the views so the UI
 *  never mislabels live data as fixtures or vice versa. */
export interface TransportSource {
  mode: 'mock' | 'http';
  /** One-line human description rendered in the app banner / view notices. */
  note: string;
}

/**
 * Transport boundary: an `AdminTransport` turns a relative endpoint path into
 * a typed JSON payload. Implementations: `MockAdapter` (fixtures, the default)
 * and `createHttpTransport` (real fetch against the control-plane API,
 * opt-in via `VITE_API_MODE=http`).
 */
export interface AdminTransport {
  readonly source: TransportSource;
  request<T>(path: string, init?: { query?: Record<string, string> }): Promise<T>;
}

/**
 * Endpoint paths (single source of truth, mirrored in api/CONTRACT.md §1).
 * Paths are relative; adapters resolve them against their base URL.
 *
 * Served by the integrated API (controlplane/README.md §2): volumes, volume
 * detail, volume dependencies, merged audit, identity roles/capabilities.
 * Mock-only (deferred server-side, §4): explorer/search, admission
 * admission decision/policy stores, backup/users, media/status. The Storage Explorer routes are INTEGRATED (SPR2-A0-06) and the UI pins are RECONCILED to the served shapes (SPR2-A6-05-r1/r2, A8-11 §5.2).
 */
export const ENDPOINTS = {
  volumes: '/api/v1/volumes',
  volumeDetail: '/api/v1/volumes/{volume_key}',
  volumeDependencies: '/api/v1/volumes/{volume_key}/dependencies',
  /** Merged audit surface (both registries) — replaces the old per-volume
   *  audit route. `volume_key`/`category`/`limit` travel as query params. */
  audit: '/api/v1/audit',
  /** Notification list page (SPR2-A0-05, integrated; ADR-0005 audience rule).
   *  Filters: severity/source(state)/state(lifecycle); limit/offset paging
   *  with an exact `total`. Ack/resolve POSTs exist but are R2-for-runtime,
   *  fail-closed by default — this read-only client never calls them. */
  notifications: '/api/v1/notifications',
  identityRoles: '/api/v1/identity/roles',
  identityCapabilities: '/api/v1/identity/capabilities',
  /** Storage Explorer (SPR2-A0-06 INTEGRATED; storage/README.md §11
   *  LocateResult semantics). The path search answers the §7.6 question
   *  with a first-class identity verdict. `POST /explorer/scan-ingest` is
   *  R2-gated scan ingestion — NOT a UI concern; never called here. */
  explorerSearch: '/api/v1/explorer/search',
  explorerVolumeFiles: '/api/v1/explorer/volume/{volume_key}/files',
  explorerReconciliation: '/api/v1/explorer/reconciliation',
  // DEFERRED server-side (mock-only fixtures):
  admissionDecisions: '/api/v1/admission/decisions',
  admissionPolicy: '/api/v1/admission/policy',
  backupUsers: '/api/v1/backup/users',
  mediaStatus: '/api/v1/media/status',
} as const;

/** Query params of `GET /api/v1/audit` (all optional; the API validates
 *  them exactly as here — live-probed controlplane/app.py, SPR2-A6-07):
 *  `volume_key` must reference a known volume (unknown → 404
 *  `unknown_volume`), `category` is a free-form equality filter (unknown →
 *  the honest empty feed), `limit` is a FastAPI Query(ge=1, le=500)
 *  constraint (violations → 400 `bad_request`; default 50). */
export interface AuditQuery {
  volume_key?: string;
  category?: string;
  limit?: number;
}

/** Query params of `GET /api/v1/notifications` (all optional; the API
 *  validates them exactly as here — see CONTRACT.md §1). */
export interface NotificationQuery {
  severity?: NotificationSeverity;
  /** Equality filter on any non-empty string (store contract). */
  source?: string;
  state?: NotificationState;
  /** Page size; the API constraint is 1–500 (out-of-range → bad_request). */
  limit?: number;
  /** Items to skip; the API constraint is ≥ 0 (violations → bad_request). */
  offset?: number;
}

export interface OlympusAdminClient {
  /** Data-source metadata (mode + human note) for honest view labelling. */
  readonly source: TransportSource;
  listVolumes(state?: VolumeState): Promise<VolumeListResponse>;
  getVolumeDetail(volumeKey: string): Promise<VolumeDetailResponse>;
  listVolumeDependencies(volumeKey: string): Promise<DependencyListResponse>;
  /** Audit events for one volume, merged from BOTH registries
   *  (`GET /api/v1/audit?volume_key=…`). */
  listVolumeAudit(volumeKey: string): Promise<AuditResponse>;
  /** The merged §13.10 audit feed with the API's real filters
   *  (`GET /api/v1/audit?volume_key=&category=&limit=` — SPR2-A6-07). */
  listAudit(query?: AuditQuery): Promise<AuditResponse>;
  /** §7.6 file→drive lookup by path — the answer carries a FIRST-CLASS
   *  identity verdict (`ok | not_found | identity_mismatch |
   *  identity_unknown`, §11 LocateResult semantics served verbatim);
   *  mismatched/unknown/not_found results never name a drive as the answer. */
  locateFile(path: string): Promise<ExplorerSearchResponseView>;
  /** §7.7 per-volume inventory (browse/filter). Unknown keys answer
   *  `volume: null` honestly, not an error. */
  listVolumeFiles(volumeKey: string): Promise<ExplorerFileListResponseView>;

  /** §7.7 reconciliation: the LATEST single report (null = no scan ever; honest unknown). */
  getReconciliation(): Promise<ExplorerReconciliationResponseView>;
  listAdmissionDecisions(): Promise<AdmissionDecisionListResponse>;
  getAdmissionPolicy(): Promise<AdmissionPolicyResponse>;
  listNotifications(query?: NotificationQuery): Promise<NotificationListResponseView>;
  listBackupStatus(): Promise<BackupStatusListResponse>;
  getMediaStatus(): Promise<MediaStatusResponse>;
  getIdentityRoles(): Promise<IdentityRolesResponse>;
  getIdentityCapabilities(): Promise<IdentityCapabilitiesResponse>;
}

export function createClient(transport: AdminTransport): OlympusAdminClient {
  return {
    source: transport.source,
    listVolumes: (state) =>
      transport.request<VolumeListResponse>(
        ENDPOINTS.volumes,
        state === undefined ? undefined : { query: { state } },
      ),
    getVolumeDetail: (volumeKey) =>
      transport.request<VolumeDetailResponse>(resolvePath(ENDPOINTS.volumeDetail, volumeKey)),
    listVolumeDependencies: (volumeKey) =>
      transport.request<DependencyListResponse>(
        resolvePath(ENDPOINTS.volumeDependencies, volumeKey),
      ),
    listVolumeAudit: (volumeKey) =>
      transport.request<AuditResponse>(ENDPOINTS.audit, {
        query: { volume_key: volumeKey },
      }),
    listAudit: (query?: AuditQuery) => {
      const params: Record<string, string> = {};
      if (query?.volume_key !== undefined && query.volume_key !== '') {
        params['volume_key'] = query.volume_key;
      }
      if (query?.category !== undefined && query.category !== '') {
        params['category'] = query.category;
      }
      if (query?.limit !== undefined) params['limit'] = String(query.limit);
      return transport.request<AuditResponse>(ENDPOINTS.audit, { query: params });
    },
    locateFile: (path) =>
      transport.request<ExplorerSearchResponseView>(ENDPOINTS.explorerSearch, {
        query: { path },
      }),
    listVolumeFiles: (volumeKey) =>
      transport.request<ExplorerFileListResponseView>(
        resolvePath(ENDPOINTS.explorerVolumeFiles, volumeKey),
      ),
    getReconciliation: () =>
      transport.request<ExplorerReconciliationResponseView>(ENDPOINTS.explorerReconciliation),
    listAdmissionDecisions: () =>
      transport.request<AdmissionDecisionListResponse>(ENDPOINTS.admissionDecisions),
    getAdmissionPolicy: () =>
      transport.request<AdmissionPolicyResponse>(ENDPOINTS.admissionPolicy),
    listNotifications: (query?: NotificationQuery) => {
      const params: Record<string, string> = {};
      if (query?.severity !== undefined) params['severity'] = query.severity;
      if (query?.source !== undefined && query.source !== '') params['source'] = query.source;
      if (query?.state !== undefined) params['state'] = query.state;
      if (query?.limit !== undefined) params['limit'] = String(query.limit);
      if (query?.offset !== undefined) params['offset'] = String(query.offset);
      return transport.request<NotificationListResponseView>(ENDPOINTS.notifications, {
        query: params,
      });
    },
    listBackupStatus: () => transport.request<BackupStatusListResponse>(ENDPOINTS.backupUsers),
    getMediaStatus: () => transport.request<MediaStatusResponse>(ENDPOINTS.mediaStatus),
    getIdentityRoles: () => transport.request<IdentityRolesResponse>(ENDPOINTS.identityRoles),
    getIdentityCapabilities: () =>
      transport.request<IdentityCapabilitiesResponse>(ENDPOINTS.identityCapabilities),
  };
}

function resolvePath(template: string, value: string): string {
  return template.replace('{volume_key}', encodeURIComponent(value));
}
