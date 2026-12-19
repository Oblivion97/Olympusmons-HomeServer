/**
 * Typed admin client (SPR1-A6-01) — READ-ONLY surface.
 *
 * The client exposes exactly the read endpoints the scaffold's views need;
 * every method maps 1:1 to an entry in `api/CONTRACT.md`. There are NO
 * mutation methods: destructive and state-changing flows (approve, eject,
 * allocation changes, acknowledgement …) are later tasks with impact-preview
 * + confirmation UX, and this scaffold must not offer them at all.
 *
 * ⚠️ PRE-API-SPEC DRAFT — Phase 5 must reconcile or amend.
 */

import type {
  AdmissionDecisionListResponse,
  AdmissionPolicyResponse,
  AlertListResponse,
  AuditEventListResponse,
  BackupStatusListResponse,
  FileSearchResponse,
  IdentityOverviewResponse,
  MediaStatusResponse,
  VolumeDetailResponse,
  VolumeListResponse,
} from './types';

/**
 * Transport boundary: a `AdminTransport` turns a relative endpoint path into
 * a typed JSON payload. Implementations: `MockAdapter` (fixtures, default in
 * this scaffold) and `createHttpTransport` (real fetch, configurable base
 * URL — interface-only, not wired into the UI).
 */
export interface AdminTransport {
  request<T>(path: string, init?: { query?: Record<string, string> }): Promise<T>;
}

/**
 * Endpoint paths (single source of truth, mirrored in api/CONTRACT.md §1).
 * Paths are relative; adapters resolve them against their base URL.
 */
export const ENDPOINTS = {
  volumes: '/api/v1/volumes',
  volumeDetail: '/api/v1/volumes/{volume_key}',
  volumeAudit: '/api/v1/volumes/{volume_key}/audit',
  explorerSearch: '/api/v1/explorer/search',
  admissionDecisions: '/api/v1/admission/decisions',
  admissionPolicy: '/api/v1/admission/policy',
  alerts: '/api/v1/alerts',
  backupUsers: '/api/v1/backup/users',
  mediaStatus: '/api/v1/media/status',
  identityOverview: '/api/v1/identity/roles',
} as const;

export interface OlympusAdminClient {
  listVolumes(): Promise<VolumeListResponse>;
  getVolumeDetail(volumeKey: string): Promise<VolumeDetailResponse>;
  listVolumeAudit(volumeKey: string): Promise<AuditEventListResponse>;
  searchFiles(query: string): Promise<FileSearchResponse>;
  listAdmissionDecisions(): Promise<AdmissionDecisionListResponse>;
  getAdmissionPolicy(): Promise<AdmissionPolicyResponse>;
  listAlerts(): Promise<AlertListResponse>;
  listBackupStatus(): Promise<BackupStatusListResponse>;
  getMediaStatus(): Promise<MediaStatusResponse>;
  getIdentityOverview(): Promise<IdentityOverviewResponse>;
}

export function createClient(transport: AdminTransport): OlympusAdminClient {
  return {
    listVolumes: () => transport.request<VolumeListResponse>(ENDPOINTS.volumes),
    getVolumeDetail: (volumeKey) =>
      transport.request<VolumeDetailResponse>(resolvePath(ENDPOINTS.volumeDetail, volumeKey)),
    listVolumeAudit: (volumeKey) =>
      transport.request<AuditEventListResponse>(resolvePath(ENDPOINTS.volumeAudit, volumeKey)),
    searchFiles: (query) =>
      transport.request<FileSearchResponse>(ENDPOINTS.explorerSearch, { query: { q: query } }),
    listAdmissionDecisions: () =>
      transport.request<AdmissionDecisionListResponse>(ENDPOINTS.admissionDecisions),
    getAdmissionPolicy: () =>
      transport.request<AdmissionPolicyResponse>(ENDPOINTS.admissionPolicy),
    listAlerts: () => transport.request<AlertListResponse>(ENDPOINTS.alerts),
    listBackupStatus: () => transport.request<BackupStatusListResponse>(ENDPOINTS.backupUsers),
    getMediaStatus: () => transport.request<MediaStatusResponse>(ENDPOINTS.mediaStatus),
    getIdentityOverview: () =>
      transport.request<IdentityOverviewResponse>(ENDPOINTS.identityOverview),
  };
}

function resolvePath(template: string, value: string): string {
  return template.replace('{volume_key}', encodeURIComponent(value));
}
