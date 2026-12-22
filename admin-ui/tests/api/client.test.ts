/**
 * Client + adapter tests (SPR1-A6-01, reconciled SPR2-A6-02).
 * The HTTP adapter is exercised with an INJECTED fetch — no real network.
 * Deeper transport/fetch-mock coverage (error envelopes, contract drift,
 * 503 degraded states) lives in tests/api/transport.test.ts.
 */

import { describe, expect, it } from 'vitest';
import { createClient } from '../../api/client';
import { MockAdapter } from '../../api/adapters/mock';
import { createValidatingTransport } from '../../api/adapters/validate';
import { createHttpTransport } from '../../api/adapters/http';
import { ApiProblem } from '../../api/errors';

describe('typed client over the mock adapter (reconciled shapes)', () => {
  const client = createClient(new MockAdapter());

  it('lists volumes covering all five state-machine states, with the reconciled count', async () => {
    const { volumes, count, generated_at } = await client.listVolumes();
    expect(count).toBe(6);
    expect(typeof generated_at).toBe('string');
    expect(new Set(volumes.map((v) => v.state))).toEqual(
      new Set(['registered', 'unavailable', 'pending', 'eject_pending', 'unregistered']),
    );
  });

  it('filters volumes by state (mirrors the API query param)', async () => {
    const { volumes, count } = await client.listVolumes('eject_pending');
    expect(count).toBe(1);
    expect(volumes[0]?.state).toBe('eject_pending');
    await expect(client.listVolumes('deleted' as never)).rejects.toMatchObject({
      code: 'validation_error',
    });
  });

  it('returns volume detail with allocation and honest nulls (Q4/C5)', async () => {
    const detail = await client.getVolumeDetail('fs:3f2a9c1d5e7b4062');
    expect(detail.volume.friendly_name).toBe('Media Drive Alpha');
    expect(detail.allocation?.media_budget).toBe(1_600_000_000_000);
    expect(detail.thresholds).toBeNull(); // no telemetry path — never fabricated
    expect(detail.guard).toBeNull(); // no mount-probe path — never fabricated
    expect('audit' in detail).toBe(false); // moved to the merged /audit surface
  });

  it('serves the §7.9 dependency list per volume (LOW-1 wiring source)', async () => {
    const deps = await client.listVolumeDependencies('fs:2b4d6f8a13579bdf');
    expect(deps.volume_key).toBe('fs:2b4d6f8a13579bdf');
    expect(deps.count).toBe(3);
    expect(deps.dependencies.map((d) => d.status)).toEqual(['ok', 'stale', 'ok']);
    expect(deps.dependencies[0]?.resolution_action).toBe('stop playback or wait');

    const empty = await client.listVolumeDependencies('fs:3f2a9c1d5e7b4062');
    expect(empty.count).toBe(0);

    await expect(client.listVolumeDependencies('fs:nope')).rejects.toMatchObject({
      name: 'ApiProblem',
      code: 'unknown_volume',
    });
  });

  it('surfaces unknown_volume as a typed problem', async () => {
    await expect(client.getVolumeDetail('fs:nope')).rejects.toMatchObject({
      name: 'ApiProblem',
      code: 'unknown_volume',
    });
  });

  it('serves the merged audit surface with two-source provenance', async () => {
    const audit = await client.listVolumeAudit('fs:2b4d6f8a13579bdf');
    expect(audit.count).toBe(4);
    expect(new Set(audit.events.map((e) => e.source))).toEqual(
      new Set(['volume_registry', 'dependency_registry']),
    );
    // Newest-first across the merge.
    const times = audit.events.map((e) => e.occurred_at);
    expect([...times].sort().reverse()).toEqual(times);
  });

  it('locates a file by path with a verified identity verdict (§7.6/§11)', async () => {
    const ok = await client.locateFile(
      '/srv/backup/users/backup-user-1/phone-photos/photo-batch-0001.jpg',
    );
    expect(ok.verdict).toBe('ok');
    expect(ok.volume_key).toBe('fs:7c1d3e5f9012ab34');
    expect(ok.friendly_name).toBe('Backup Drive Bravo');
    expect(ok.record?.fs_uuid_seen_at_scan).toBe('7c1d3e5f-9012-ab34-8c7d-665544332211');
  });

  it('answers identity_mismatch and identity_unknown as first-class results (never a guessed drive)', async () => {
    // Swapped-disk scenario: evidence contradicts the expectation → NO drive named.
    const mismatch = await client.locateFile('/srv/media/library/movies/movie-sample-1080p.mkv');
    expect(mismatch.verdict).toBe('identity_mismatch');
    expect(mismatch.volume_key).toBeNull();
    expect(mismatch.friendly_name).toBeNull();
    expect(mismatch.contenders.length).toBe(1);

    // Contested path: two claimants named (§8 same-path/different-volume).
    const contested = await client.locateFile('/srv/media/library/movies/contested-sample.mkv');
    expect(contested.verdict).toBe('identity_mismatch');
    expect(contested.contenders).toHaveLength(2);

    // Expectation without fs UUID → refused, fail closed.
    const unknown = await client.locateFile('/srv/archive/unknown-identity-sample.mkv');
    expect(unknown.verdict).toBe('identity_unknown');
    expect(unknown.volume_key).toBeNull();

    // A miss is an honest non-answer.
    const miss = await client.locateFile('/srv/media/nowhere-sample.bin');
    expect(miss.volume_key).toBeNull();
    expect(miss.record).toBeNull();
  });

  it('serves the per-volume file list and the reconciliation summary (§7.7)', async () => {
    const reconciliation = await client.listReconciliation();
    expect(reconciliation.count).toBe(2);
    expect(reconciliation.volumes.map((v) => v.volume_key)).toEqual([
      'fs:3f2a9c1d5e7b4062',
      'fs:2b4d6f8a13579bdf',
    ]);

    const alpha = await client.listVolumeFiles('fs:3f2a9c1d5e7b4062');
    expect(alpha.friendly_name).toBe('Media Drive Alpha');
    expect(alpha.count).toBe(alpha.files.length);
    // Sorted by path (the model keeps one sorted accessor).
    const paths = alpha.files.map((f) => f.path);
    expect([...paths].sort()).toEqual(paths);

    const empty = await client.listVolumeFiles('fs:9e8d7c6b50a41322');
    expect(empty.count).toBe(0);

    await expect(client.listVolumeFiles('fs:missing')).rejects.toMatchObject({
      code: 'unknown_volume',
    });
  });

  it('serves admission, notifications, backup and media fixtures (notifications INTEGRATED)', async () => {
    const decisions = await client.listAdmissionDecisions();
    expect(decisions.decisions.map((d) => d.decision.outcome)).toEqual([
      'temporarily_reject',
      'allow_with_warning',
    ]);

    const policy = await client.getAdmissionPolicy();
    expect(policy.policy.requires_benchmark_evidence).toBe(true);

    const notifications = await client.listNotifications();
    expect(notifications.total).toBe(12);
    expect(notifications.count).toBe(12);
    expect(new Set(notifications.notifications.map((n) => n.state))).toEqual(
      new Set(['active', 'acknowledged', 'resolved']),
    );
    // ADR-0005 (R7-1): sensitive parameters are already redacted server-side.
    const failed = notifications.notifications.find((n) => n.code === 'backup_job_failed');
    expect(failed?.message).toBe('Backup job failed: [redacted]');

    const backup = await client.listBackupStatus();
    expect(backup.users.map((u) => u.state)).toEqual(['fresh', 'stale']);
    expect(backup.retention?.approved_by).toBe('platform-administrator');

    const media = await client.getMediaStatus();
    expect(media.services).toHaveLength(7);
    expect(media.services.every((s) => s.runtime_state === 'not_deployed')).toBe(true);
  });

  it('pages and filters notifications with the API constraints (SPR2-A0-05)', async () => {
    const page = await client.listNotifications({ limit: 3, offset: 6 });
    expect(page.count).toBe(3);
    expect(page.total).toBe(12);
    expect(page.offset).toBe(6);
    expect(page.limit).toBe(3);

    const filtered = await client.listNotifications({ severity: 'critical' });
    expect(filtered.total).toBe(2);
    expect(filtered.notifications.every((n) => n.severity === 'critical')).toBe(true);

    await expect(client.listNotifications({ severity: 'notice' as never })).rejects.toMatchObject(
      { code: 'validation_error' },
    );
    await expect(client.listNotifications({ limit: 0 })).rejects.toMatchObject({
      code: 'bad_request',
    });
    await expect(client.listNotifications({ offset: -1 })).rejects.toMatchObject({
      code: 'bad_request',
    });
  });

  it('serves the reconciled identity responses (roles + capabilities)', async () => {
    const roles = await client.getIdentityRoles();
    expect(roles.roles).toHaveLength(6);
    expect(roles.roles.map((r) => r.role_id)).toContain('read_only_operator');
    expect(roles.cross_user_grant_capabilities).toEqual([
      'access_another_users_files',
      'delete_another_users_data',
    ]);
    expect(roles.grant_rule).toContain('auditable');
    // Grant records are NOT part of the reconciled response (deferred).
    expect('grants' in roles).toBe(false);

    const caps = await client.getIdentityCapabilities();
    expect(caps.cells).toHaveLength(38);
    expect(caps.cells.filter((c) => c.requires_explicit_grant)).toHaveLength(2);
  });

  it('exposes the transport source for honest view labelling', () => {
    expect(client.source.mode).toBe('mock');
    expect(client.source.note).toContain('mock fixtures');
  });
});

describe('validating wrapper over the mock adapter (default client shape)', () => {
  it('passes every reconciled endpoint through the response guards', async () => {
    const client = createClient(createValidatingTransport(new MockAdapter()));
    const volumes = await client.listVolumes();
    expect(volumes.count).toBe(6);
    const detail = await client.getVolumeDetail('fs:3f2a9c1d5e7b4062');
    expect(detail.thresholds).toBeNull();
    const deps = await client.listVolumeDependencies('fs:2b4d6f8a13579bdf');
    expect(deps.count).toBe(3);
    const audit = await client.listVolumeAudit('fs:2b4d6f8a13579bdf');
    expect(audit.count).toBe(4);
    const roles = await client.getIdentityRoles();
    expect(roles.roles[0]?.role_id).toBe('platform_administrator');
    const notifications = await client.listNotifications();
    expect(notifications.total).toBe(12);
    expect(notifications.notifications[0]?.message.length).toBeGreaterThan(0);
  });
});

describe('HTTP transport (injected fetch — no network)', () => {
  it('joins the configured base URL with endpoint paths and sends the query', async () => {
    const calls: Array<{ url: string; init: RequestInit }> = [];
    const transport = createHttpTransport({
      baseUrl: 'https://olympus.example.invalid/api/',
      fetchImpl: (async (url: string | URL | Request, init?: RequestInit) => {
        calls.push({ url: String(url), init: init ?? {} });
        return new Response(JSON.stringify({ volumes: [], generated_at: 'x', count: 0 }), {
          status: 200,
          headers: { 'Content-Type': 'application/json' },
        });
      }) as typeof fetch,
    });
    const payload = await transport.request<{ volumes: unknown[] }>('/api/v1/volumes');
    expect(payload.volumes).toEqual([]);
    expect(calls).toHaveLength(1);
    expect(calls[0]?.url).toBe('https://olympus.example.invalid/api/api/v1/volumes');
  });

  it('maps non-2xx error bodies to typed problems', async () => {
    const transport = createHttpTransport({
      baseUrl: 'https://olympus.example.invalid',
      fetchImpl: (async () =>
        new Response(
          JSON.stringify({ error: { code: 'unknown_volume', message: 'no such volume' } }),
          { status: 404 },
        )) as typeof fetch,
    });
    await expect(transport.request('/api/v1/volumes/fs:x')).rejects.toMatchObject({
      code: 'unknown_volume',
      message: 'no such volume',
      status: 404,
    });
  });

  it('reports unavailable (never a fake result) when fetch rejects', async () => {
    const transport = createHttpTransport({
      baseUrl: 'https://olympus.example.invalid',
      fetchImpl: (async () => {
        throw new TypeError('simulated network failure');
      }) as typeof fetch,
    });
    await expect(transport.request('/api/v1/volumes')).rejects.toMatchObject({
      code: 'unavailable',
    });
  });
});

describe('ApiProblem', () => {
  it('carries code, message and optional details', () => {
    const problem = new ApiProblem('capacity_violation', 'budgets exceed usable', {
      details: { over_by: 1_000 },
      status: 409,
    });
    expect(problem).toBeInstanceOf(Error);
    expect(problem.code).toBe('capacity_violation');
    expect(problem.details).toEqual({ over_by: 1_000 });
    expect(problem.status).toBe(409);
  });
});
