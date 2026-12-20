/**
 * Transport tests (SPR2-A6-02) — the REAL transport path, fetch-mock only.
 *
 * Covers the validating transport layer over `createHttpTransport` with an
 * INJECTED fetch implementing the RECONCILED response shapes
 * (controlplane/models.py) including the adopted error envelope — no real
 * network, no live calls (brief constraint).
 */

import { describe, expect, it } from 'vitest';
import { ENDPOINTS, createClient, type AdminTransport } from '../../api/client';
import { createValidatingTransport } from '../../api/adapters/validate';
import { createHttpTransport } from '../../api/adapters/http';
import { UnconfiguredApiTransport, createDefaultClient, resolveApiMode } from '../../api/config';
import { ApiProblem, isApiProblem } from '../../api/errors';
import { API_ERROR_CODES } from '../../api/types';

/* ------------------------------------------------------------------ */
/* Fetch-mock fixtures — RECONCILED shapes (controlplane/models.py)   */
/* ------------------------------------------------------------------ */

const VOLUME_FIXTURE = {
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
  updated_at: '2026-12-19T18:30:00Z',
  last_seen_at: '2026-12-19T18:30:00Z',
};

const LIST_RESPONSE = {
  volumes: [VOLUME_FIXTURE],
  generated_at: '2026-12-19T18:30:00Z',
  count: 1,
};

const DEPENDENCY_RESPONSE = {
  volume_key: 'fs:3f2a9c1d5e7b4062',
  dependencies: [
    {
      dependency_id: 901,
      volume_key: 'fs:3f2a9c1d5e7b4062',
      category: 'active_read',
      owner: 'jellyfin',
      path: '/srv/media/library/movies/movie-sample-1080p.mkv',
      status: 'ok',
      last_seen: '2026-12-19T18:30:00Z',
      resolution_action: 'stop playback or wait',
      resolved_at: null,
      created_at: '2026-12-19T17:40:00Z',
      updated_at: '2026-12-19T18:30:00Z',
    },
  ],
  count: 1,
  generated_at: '2026-12-19T18:30:00Z',
};

const AUDIT_RESPONSE = {
  generated_at: '2026-12-19T18:30:00Z',
  count: 2,
  limit: 50,
  truncated: false,
  events: [
    {
      source: 'volume_registry',
      id: 101,
      occurred_at: '2026-12-15T10:00:00Z',
      actor: 'admin',
      category: 'allocation',
      volume_id: 1,
      event: 'set_allocation',
      details: { domain: 'media' },
    },
    {
      source: 'dependency_registry',
      id: 301,
      occurred_at: '2026-12-14T10:00:00Z',
      actor: 'dependency-scanner',
      category: 'dependency',
      volume_key: 'fs:3f2a9c1d5e7b4062',
      event: 'dependency_recorded',
      details: {},
    },
  ],
};

const ROLES_RESPONSE = {
  generated_at: '2026-12-19T18:30:00Z',
  roles: [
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
  ],
  cross_user_grant_capabilities: ['access_another_users_files', 'delete_another_users_data'],
  grant_rule: 'Administrative access must be explicit, logged and auditable.',
};

const CAPABILITIES_RESPONSE = {
  generated_at: '2026-12-19T18:30:00Z',
  media_capabilities: ['stream', 'view_limited_system_status'],
  backup_capabilities: ['view_own_files'],
  cross_user_grant_capabilities: ['access_another_users_files', 'delete_another_users_data'],
  cells: [
    {
      domain: 'backup',
      row: "Access another user's files",
      column: 'Backup admin',
      cell: 'Explicit audited permission',
      capability: 'access_another_users_files',
      granted_roles: [],
      requires_explicit_grant: true,
      note: 'Never role-derived.',
    },
  ],
};

/** A fetch-mock serving the reconciled GET routes (plus errors below). */
function httpFixture(
  responder: (url: string, init: RequestInit) => Response | Promise<Response>,
): AdminTransport {
  return createHttpTransport({
    baseUrl: 'http://127.0.0.1:8080',
    fetchImpl: (async (url: string | URL | Request, init?: RequestInit) =>
      responder(String(url), init ?? {})) as typeof fetch,
  });
}

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  });
}

function errorEnvelope(code: string, message: string, status: number): Response {
  return jsonResponse({ error: { code, message, details: {} } }, status);
}

/* ------------------------------------------------------------------ */
/* Route → parser table                                               */
/* ------------------------------------------------------------------ */

describe('validating transport over the http adapter (fetch-mock, reconciled shapes)', () => {
  it('validates and passes the reconciled GET surfaces end-to-end', async () => {
    const transport = createValidatingTransport(
      httpFixture((url) => {
        if (url.endsWith(ENDPOINTS.volumes)) return jsonResponse(LIST_RESPONSE);
        if (url.includes('/dependencies')) return jsonResponse(DEPENDENCY_RESPONSE);
        if (url.includes(ENDPOINTS.audit)) return jsonResponse(AUDIT_RESPONSE);
        if (url.endsWith(ENDPOINTS.identityRoles)) return jsonResponse(ROLES_RESPONSE);
        if (url.endsWith(ENDPOINTS.identityCapabilities)) return jsonResponse(CAPABILITIES_RESPONSE);
        return jsonResponse({
          volume: VOLUME_FIXTURE,
          allocation: null, // honest null (unknown capacity case shape)
          thresholds: null, // Q4: always null today
          guard: null,
        });
      }),
    );
    const client = createClient(transport);

    const volumes = await client.listVolumes();
    expect(volumes.count).toBe(1);
    expect(volumes.volumes[0]?.friendly_name).toBe('Media Drive Alpha');

    const detail = await client.getVolumeDetail('fs:3f2a9c1d5e7b4062');
    expect(detail.thresholds).toBeNull();
    expect(detail.guard).toBeNull();
    expect(detail.allocation).toBeNull();

    const deps = await client.listVolumeDependencies('fs:3f2a9c1d5e7b4062');
    expect(deps.count).toBe(1);
    expect(deps.dependencies[0]?.status).toBe('ok');

    const audit = await client.listVolumeAudit('fs:3f2a9c1d5e7b4062');
    expect(audit.count).toBe(2);
    expect(audit.events.map((e) => e.source)).toEqual([
      'volume_registry',
      'dependency_registry',
    ]);
    expect(audit.truncated).toBe(false);

    const roles = await client.getIdentityRoles();
    expect(roles.roles[0]?.role_id).toBe('backup_administrator');
    expect(roles.grant_rule).toContain('auditable');

    const caps = await client.getIdentityCapabilities();
    expect(caps.cells[0]?.requires_explicit_grant).toBe(true);
  });

  it('sends GET requests with Accept: application/json and the volume_key query', async () => {
    const calls: Array<{ url: string; init: RequestInit }> = [];
    const transport = createValidatingTransport(
      httpFixture((url, init) => {
        calls.push({ url, init });
        return jsonResponse(AUDIT_RESPONSE);
      }),
    );
    await transport.request(ENDPOINTS.audit, { query: { volume_key: 'fs:abc' } });
    expect(calls).toHaveLength(1);
    expect(calls[0]?.init.method).toBe('GET'); // the client never mutates
    expect((calls[0]?.init.headers as Record<string, string>)['Accept']).toBe(
      'application/json',
    );
    expect(calls[0]?.url).toBe(
      'http://127.0.0.1:8080/api/v1/audit?volume_key=fs%3Aabc',
    );
  });

  it('maps the adopted error envelope to typed problems: 503 unavailable', async () => {
    const transport = createValidatingTransport(
      httpFixture(() =>
        errorEnvelope(
          'unavailable',
          'Volume registry database is not configured (set OLYMPUS_VOLUME_DB)',
          503,
        ),
      ),
    );
    const err = await transport.request(ENDPOINTS.volumes).catch((e: unknown) => e);
    expect(isApiProblem(err)).toBe(true);
    expect((err as ApiProblem).code).toBe('unavailable');
    expect((err as ApiProblem).status).toBe(503);
    expect((err as ApiProblem).message).toContain('OLYMPUS_VOLUME_DB');
  });

  it('maps 503 schema_error to a typed degraded-state problem', async () => {
    const transport = createValidatingTransport(
      httpFixture(() =>
        errorEnvelope('schema_error', 'file is not an olympus volume registry', 503),
      ),
    );
    await expect(transport.request(ENDPOINTS.volumes)).rejects.toMatchObject({
      code: 'schema_error',
      status: 503,
    });
  });

  it('maps 404 unknown_volume and deferred-surface not_found to typed problems', async () => {
    const failing = createValidatingTransport(
      httpFixture((url) =>
        url.includes('fs%3Anope')
          ? errorEnvelope('unknown_volume', "no volume with key 'fs:nope' in the volume registry", 404)
          : errorEnvelope('not_found', 'Not Found', 404),
      ),
    );
    await expect(failing.request('/api/v1/volumes/fs%3Anope')).rejects.toMatchObject({
      code: 'unknown_volume',
    });
    // Deferred surfaces (explorer, admission stores, backup users, …) answer
    // not_found on the live API. (Alerts are no longer deferred: the
    // notifications list is served — SPR2-A0-05.)
    await expect(failing.request(ENDPOINTS.explorerSearch)).rejects.toMatchObject({
      code: 'not_found',
      status: 404,
    });
  });

  it('maps a 405 read-only rejection to bad_request with the explicit message', async () => {
    const transport = createValidatingTransport(
      httpFixture(() =>
        errorEnvelope('bad_request', 'method not allowed: this API is read-only', 405),
      ),
    );
    await expect(transport.request(ENDPOINTS.volumes)).rejects.toMatchObject({
      code: 'bad_request',
      message: 'method not allowed: this API is read-only',
    });
  });

  it('falls back to the HTTP status for a non-JSON error body', async () => {
    const transport = createValidatingTransport(
      httpFixture(() => new Response('<html>gateway error</html>', { status: 502 })),
    );
    await expect(transport.request(ENDPOINTS.volumes)).rejects.toMatchObject({
      code: 'internal',
      message: 'HTTP 502',
    });
  });

  it('reports unavailable (never a fake result) when fetch rejects', async () => {
    const transport = createValidatingTransport(
      httpFixture(() => {
        throw new TypeError('simulated network failure');
      }),
    );
    await expect(transport.request(ENDPOINTS.volumes)).rejects.toMatchObject({
      code: 'unavailable',
    });
  });

  it('fails closed on contract drift: wrong state value → contract_violation', async () => {
    const drifted = {
      ...LIST_RESPONSE,
      volumes: [{ ...VOLUME_FIXTURE, state: 'deleted' }],
    };
    const transport = createValidatingTransport(httpFixture(() => jsonResponse(drifted)));
    const err = await transport.request(ENDPOINTS.volumes).catch((e: unknown) => e);
    expect((err as ApiProblem).code).toBe('contract_violation');
    expect((err as ApiProblem).message).toMatch(/state/);
  });

  it('fails closed on contract drift: missing reconciled fields (count, source)', async () => {
    const missingCount = { volumes: [VOLUME_FIXTURE], generated_at: 'x' };
    const noCount = createValidatingTransport(httpFixture(() => jsonResponse(missingCount)));
    await expect(noCount.request(ENDPOINTS.volumes)).rejects.toMatchObject({
      code: 'contract_violation',
    });

    const missingSource = {
      ...AUDIT_RESPONSE,
      events: [{ ...AUDIT_RESPONSE.events[0], source: undefined }],
    };
    const noSource = createValidatingTransport(httpFixture(() => jsonResponse(missingSource)));
    await expect(noSource.request(ENDPOINTS.audit)).rejects.toMatchObject({
      code: 'contract_violation',
    });
  });

  it('fails closed on wire-level LOW-2 drift: unknown role_id from a hypothetical API', async () => {
    const drifted = {
      ...ROLES_RESPONSE,
      roles: [{ ...ROLES_RESPONSE.roles[0], role_id: 'superuser' }],
    };
    const transport = createValidatingTransport(httpFixture(() => jsonResponse(drifted)));
    await expect(transport.request(ENDPOINTS.identityRoles)).rejects.toMatchObject({
      code: 'contract_violation',
      message: expect.stringContaining('role_id'),
    });
  });

  it('fails closed when a dependency record uses the old draft shape (status "open")', async () => {
    const drifted = {
      ...DEPENDENCY_RESPONSE,
      dependencies: [{ ...DEPENDENCY_RESPONSE.dependencies[0], status: 'open' }],
    };
    const transport = createValidatingTransport(
      httpFixture((url) =>
        url.includes('/dependencies') ? jsonResponse(drifted) : jsonResponse(LIST_RESPONSE),
      ),
    );
    await expect(
      transport.request('/api/v1/volumes/fs%3A3f2a9c1d5e7b4062/dependencies'),
    ).rejects.toMatchObject({ code: 'contract_violation' });
  });

  it('fails closed on an endpoint without a pinned response guard', async () => {
    const transport = createValidatingTransport(
      httpFixture(() => jsonResponse({ anything: true })),
    );
    await expect(transport.request('/api/v1/not-in-the-contract')).rejects.toMatchObject({
      code: 'contract_violation',
      message: expect.stringContaining('no response guard is pinned'),
    });
  });

  it('keeps the transport source visible for honest view labelling', () => {
    const transport = createValidatingTransport(
      httpFixture(() => jsonResponse(LIST_RESPONSE)),
    );
    expect(transport.source.mode).toBe('http');
    expect(transport.source.note).toContain('http://127.0.0.1:8080');
  });
});

/* ------------------------------------------------------------------ */
/* Notifications (SPR2-A0-05 reconciled shapes, ADR-0005 audience)    */
/* ------------------------------------------------------------------ */

const NOTIFICATIONS_RESPONSE = {
  generated_at: '2026-12-19T18:30:00Z',
  notifications: [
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
      // R7-1: the GENERAL rendering — sensitive params are [redacted] server-side.
      message: 'Backup for [redacted] is stale (36 h since last sync, limit 24 h)',
    },
  ],
  count: 2,
  total: 8,
  limit: 2,
  offset: 0,
};

describe('notifications endpoint over the http adapter (fetch-mock, SPR2-A0-05)', () => {
  it('passes the reconciled notification page through the guards, filters included', async () => {
    const calls: Array<{ url: string; init: RequestInit }> = [];
    const transport = createValidatingTransport(
      httpFixture((url, init) => {
        calls.push({ url, init });
        return jsonResponse(NOTIFICATIONS_RESPONSE);
      }),
    );
    const client = createClient(transport);
    const page = await client.listNotifications({
      severity: 'warning',
      source: 'backup',
      state: 'acknowledged',
      limit: 2,
      offset: 0,
    });
    expect(page.count).toBe(2);
    expect(page.total).toBe(8); // the honest, exact total
    expect(page.notifications[1]?.message).toContain('[redacted]');
    expect(page.notifications[1]?.ack_by).toBe('backup-administrator');
    // All five filters travel as query params on the GET.
    expect(calls[0]?.url).toBe(
      'http://127.0.0.1:8080/api/v1/notifications?severity=warning&source=backup&state=acknowledged&limit=2&offset=0',
    );
    expect(calls[0]?.init.method).toBe('GET');
  });

  it('maps the notification error envelopes to typed problems exactly like the API', async () => {
    // In-handler checks → validation_error (400):
    const validator = createValidatingTransport(
      httpFixture((url) =>
        url.includes('severity=')
          ? errorEnvelope(
              'validation_error',
              "unknown notification severity 'notice'; expected one of ['info', 'warning', 'critical']",
              400,
            )
          : errorEnvelope('unavailable', 'x', 503),
      ),
    );
    await expect(validator.request(ENDPOINTS.notifications, { query: { severity: 'notice' } }))
      .rejects.toMatchObject({ code: 'validation_error', status: 400 });

    // FastAPI Query constraints (limit/offset) → bad_request (400):
    const constrained = createValidatingTransport(
      httpFixture(() =>
        errorEnvelope('bad_request', 'request does not match the API contract', 400),
      ),
    );
    await expect(
      constrained.request(ENDPOINTS.notifications, { query: { limit: '501' } }),
    ).rejects.toMatchObject({ code: 'bad_request', status: 400 });
  });

  it('renders degraded states for notification-store failures (never fabricated data)', async () => {
    const unavailable = createValidatingTransport(
      httpFixture(() =>
        errorEnvelope(
          'unavailable',
          'Notification store database is not configured (set OLYMPUS_NOTIFICATION_DB)',
          503,
        ),
      ),
    );
    await expect(unavailable.request(ENDPOINTS.notifications)).rejects.toMatchObject({
      code: 'unavailable',
      status: 503,
    });
    const schema = createValidatingTransport(
      httpFixture(() => errorEnvelope('schema_error', 'not an olympus notification store', 503)),
    );
    await expect(schema.request(ENDPOINTS.notifications)).rejects.toMatchObject({
      code: 'schema_error',
      status: 503,
    });
  });

  it('pins the ADR-0005 vocabulary: mutations_disabled belongs to the mutation pair, never the list', () => {
    // The client exposes no ack/resolve (GET-only), so 503 mutations_disabled
    // can only ever be a mutation stubs' copy concern — the list surface
    // cannot produce it. The vocabulary pins the code's existence.
    expect(API_ERROR_CODES).toContain('mutations_disabled');
    expect(API_ERROR_CODES).toContain('unknown_notification');
  });

  it('fails closed on notification contract drift', async () => {
    // Missing the honest total → contract_violation.
    const missingTotal = { ...NOTIFICATIONS_RESPONSE };
    delete (missingTotal as Record<string, unknown>)['total'];
    const noTotal = createValidatingTransport(httpFixture(() => jsonResponse(missingTotal)));
    await expect(noTotal.request(ENDPOINTS.notifications)).rejects.toMatchObject({
      code: 'contract_violation',
    });

    // A severity outside the store enum (the old 4-member UI assumption) →
    // contract_violation, never rendered.
    const withNotice = JSON.parse(JSON.stringify(NOTIFICATIONS_RESPONSE));
    withNotice.notifications[0].severity = 'notice';
    const badSeverity = createValidatingTransport(httpFixture(() => jsonResponse(withNotice)));
    await expect(badSeverity.request(ENDPOINTS.notifications)).rejects.toMatchObject({
      code: 'contract_violation',
      message: expect.stringContaining('severity'),
    });

    // An empty message (R7-1: the GENERAL rendering is always present) →
    // contract_violation.
    const emptyMessage = JSON.parse(JSON.stringify(NOTIFICATIONS_RESPONSE));
    emptyMessage.notifications[0].message = '';
    const badMessage = createValidatingTransport(httpFixture(() => jsonResponse(emptyMessage)));
    await expect(badMessage.request(ENDPOINTS.notifications)).rejects.toMatchObject({
      code: 'contract_violation',
      message: expect.stringContaining('message'),
    });
  });
});

describe('config: VITE_API_MODE selection (mock default, http opt-in)', () => {
  it('resolves only the exact string "http" to http mode', () => {
    expect(resolveApiMode({})).toBe('mock');
    expect(resolveApiMode({ VITE_API_MODE: 'mock' })).toBe('mock');
    expect(resolveApiMode({ VITE_API_MODE: 'HTTP' })).toBe('mock'); // case-sensitive
    expect(resolveApiMode({ VITE_API_MODE: 'htt' })).toBe('mock'); // typo → safe default
    expect(resolveApiMode({ VITE_API_MODE: 'http' })).toBe('http');
  });

  it('default client runs on the validating mock transport', () => {
    const client = createDefaultClient({});
    expect(client.source.mode).toBe('mock');
  });

  it('http mode without a base URL fails closed with unavailable (never falls back to fixtures)', async () => {
    const client = createClient(new UnconfiguredApiTransport());
    expect(client.source.mode).toBe('http');
    expect(client.source.note).toContain('NOT CONFIGURED');
    await expect(client.listVolumes()).rejects.toMatchObject({
      code: 'unavailable',
      message: expect.stringContaining('VITE_API_BASE_URL'),
    });
  });

  it('http mode with a same-origin base (empty string) issues origin-resolved requests', async () => {
    const calls: string[] = [];
    const transport = createHttpTransport({
      baseUrl: '',
      fetchImpl: (async (url: string | URL | Request) => {
        calls.push(String(url));
        return jsonResponse(LIST_RESPONSE);
      }) as typeof fetch,
    });
    const payload = await transport.request<{ count: number }>(ENDPOINTS.volumes);
    expect(payload.count).toBe(1);
    // jsdom's location origin (whatever port it uses) + the endpoint path —
    // the same-origin deployment shape.
    expect(calls[0]?.endsWith('/api/v1/volumes')).toBe(true);
    expect(calls[0]?.startsWith('http://localhost')).toBe(true);
  });
});
