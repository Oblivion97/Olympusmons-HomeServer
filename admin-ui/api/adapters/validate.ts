/**
 * Validating transport layer (SPR2-A6-02).
 *
 * Wraps ANY `AdminTransport` (mock or http) and runs every response through
 * the per-route shape guards before it reaches a view. This is the single
 * fail-closed gate for contract drift: a payload that does not match the
 * reconciled response shape becomes an `ApiProblem('contract_violation', …)`
 * and nothing renders (the A8 drift probe proved this behavior end-to-end in
 * SPR1; this layer makes it uniform for both transports).
 *
 * The route table mirrors `ENDPOINTS` (api/client.ts) and
 * controlplane/README.md §2 exactly. An endpoint without a pinned parser
 * fails closed — the UI must never render unvalidated data.
 */

import { ENDPOINTS, type AdminTransport } from '../client';
import { contractViolation } from '../errors';
import {
  parseAdmissionDecisionListResponse,
  parseAdmissionPolicyResponse,
  parseAuditResponse,
  parseBackupStatusListResponse,
  parseDependencyListResponse,
  parseExplorerReconciliationListResponse,
  parseExplorerSearchResponse,
  parseExplorerVolumeFilesResponse,
  parseIdentityCapabilitiesResponse,
  parseIdentityRolesResponse,
  parseMediaStatusResponse,
  parseNotificationListResponse,
  parseVolumeDetailResponse,
  parseVolumeListResponse,
} from '../guards';

type ResponseParser = (raw: unknown) => unknown;

/** Exact-path routes. */
const EXACT_PARSERS: Readonly<Record<string, ResponseParser>> = {
  [ENDPOINTS.volumes]: parseVolumeListResponse,
  [ENDPOINTS.audit]: parseAuditResponse,
  [ENDPOINTS.notifications]: parseNotificationListResponse,
  [ENDPOINTS.identityRoles]: parseIdentityRolesResponse,
  [ENDPOINTS.identityCapabilities]: parseIdentityCapabilitiesResponse,
  // Storage Explorer (SPR2-A0-06 contract-first):
  [ENDPOINTS.explorerSearch]: parseExplorerSearchResponse,
  [ENDPOINTS.explorerReconciliation]: parseExplorerReconciliationListResponse,
  // DEFERRED server-side (mock-only fixtures) — still guard-pinned:
  [ENDPOINTS.admissionDecisions]: parseAdmissionDecisionListResponse,
  [ENDPOINTS.admissionPolicy]: parseAdmissionPolicyResponse,
  [ENDPOINTS.backupUsers]: parseBackupStatusListResponse,
  [ENDPOINTS.mediaStatus]: parseMediaStatusResponse,
};

/**
 * Volume-scoped routes. Order matters: the `/dependencies` pattern must be
 * tested before the bare volume-detail pattern, and the explorer files
 * route before the bare volume pattern.
 */
const VOLUME_SCOPED_PARSERS: ReadonlyArray<{ pattern: RegExp; parser: ResponseParser }> = [
  { pattern: /^\/api\/v1\/volumes\/[^/]+\/dependencies$/, parser: parseDependencyListResponse },
  {
    pattern: /^\/api\/v1\/explorer\/volume\/[^/]+\/files$/,
    parser: parseExplorerVolumeFilesResponse,
  },
  { pattern: /^\/api\/v1\/volumes\/[^/]+$/, parser: parseVolumeDetailResponse },
];

function findParser(path: string): ResponseParser | null {
  const exact = EXACT_PARSERS[path];
  if (exact) return exact;
  for (const scoped of VOLUME_SCOPED_PARSERS) {
    if (scoped.pattern.test(path)) return scoped.parser;
  }
  return null;
}

export function createValidatingTransport(inner: AdminTransport): AdminTransport {
  return {
    source: inner.source,
    async request<T>(path: string, init?: { query?: Record<string, string> }): Promise<T> {
      const raw: unknown = await inner.request(path, init);
      const parser = findParser(path);
      if (parser === null) {
        throw contractViolation(
          `no response guard is pinned for endpoint '${path}' — refusing to render unvalidated data`,
        );
      }
      return parser(raw) as T;
    },
  };
}
