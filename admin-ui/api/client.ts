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
  AlertListResponse,
  AuditResponse,
  BackupStatusListResponse,
  DependencyListResponse,
  FileSearchResponse,
  IdentityCapabilitiesResponse,
  IdentityRolesResponse,
  MediaStatusResponse,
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
 * decisions/policy stores, alerts, backup/users, media/status.
 */
export const ENDPOINTS = {
  volumes: '/api/v1/volumes',
  volumeDetail: '/api/v1/volumes/{volume_key}',
  volumeDependencies: '/api/v1/volumes/{volume_key}/dependencies',
  /** Merged audit surface (both registries) — replaces the old per-volume
   *  audit route. `volume_key`/`category`/`limit` travel as query params. */
  audit: '/api/v1/audit',
  identityRoles: '/api/v1/identity/roles',
  identityCapabilities: '/api/v1/identity/capabilities',
  // DEFERRED server-side (mock-only fixtures):
  explorerSearch: '/api/v1/explorer/search',
  admissionDecisions: '/api/v1/admission/decisions',
  admissionPolicy: '/api/v1/admission/policy',
  alerts: '/api/v1/alerts',
  backupUsers: '/api/v1/backup/users',
  mediaStatus: '/api/v1/media/status',
} as const;

export interface OlympusAdminClient {
  /** Data-source metadata (mode + human note) for honest view labelling. */
  readonly source: TransportSource;
  listVolumes(state?: VolumeState): Promise<VolumeListResponse>;
  getVolumeDetail(volumeKey: string): Promise<VolumeDetailResponse>;
  listVolumeDependencies(volumeKey: string): Promise<DependencyListResponse>;
  /** Audit events for one volume, merged from BOTH registries
   *  (`GET /api/v1/audit?volume_key=…`). */
  listVolumeAudit(volumeKey: string): Promise<AuditResponse>;
  searchFiles(query: string): Promise<FileSearchResponse>;
  listAdmissionDecisions(): Promise<AdmissionDecisionListResponse>;
  getAdmissionPolicy(): Promise<AdmissionPolicyResponse>;
  listAlerts(): Promise<AlertListResponse>;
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
    searchFiles: (query) =>
      transport.request<FileSearchResponse>(ENDPOINTS.explorerSearch, { query: { q: query } }),
    listAdmissionDecisions: () =>
      transport.request<AdmissionDecisionListResponse>(ENDPOINTS.admissionDecisions),
    getAdmissionPolicy: () =>
      transport.request<AdmissionPolicyResponse>(ENDPOINTS.admissionPolicy),
    listAlerts: () => transport.request<AlertListResponse>(ENDPOINTS.alerts),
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
