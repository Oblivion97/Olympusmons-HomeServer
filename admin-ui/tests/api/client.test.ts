/**
 * Client + HTTP adapter tests (SPR1-A6-01).
 * The HTTP adapter is exercised with an INJECTED fetch — no real network.
 */

import { describe, expect, it } from 'vitest';
import { createClient } from '../../api/client';
import { MockAdapter } from '../../api/adapters/mock';
import { createHttpTransport } from '../../api/adapters/http';
import { ApiProblem } from '../../api/errors';

describe('typed client over the mock adapter', () => {
  const client = createClient(new MockAdapter());

  it('lists volumes covering all five state-machine states', async () => {
    const { volumes } = await client.listVolumes();
    expect(volumes).toHaveLength(6);
    expect(new Set(volumes.map((v) => v.state))).toEqual(
      new Set(['registered', 'unavailable', 'pending', 'eject_pending', 'unregistered']),
    );
  });

  it('returns volume detail with allocation + thresholds for registered volumes', async () => {
    const detail = await client.getVolumeDetail('fs:3f2a9c1d5e7b4062');
    expect(detail.volume.friendly_name).toBe('Media Drive Alpha');
    expect(detail.allocation?.media_budget).toBe(1_600_000_000_000);
    expect(detail.thresholds?.level).toBe('warning');
    expect(detail.guard?.allowed).toBe(true);
  });

  it('surfaces unknown_volume as a typed problem', async () => {
    await expect(client.getVolumeDetail('fs:nope')).rejects.toMatchObject({
      name: 'ApiProblem',
      code: 'unknown_volume',
    });
  });

  it('matches files by name, owner and drive (§7.7 search dimensions)', async () => {
    const byFile = await client.searchFiles('movie-sample');
    expect(byFile.matches).toHaveLength(1);
    expect(byFile.matches[0]?.drive_friendly_name).toBe('Media Drive Alpha');

    const byOwner = await client.searchFiles('backup-user-2');
    expect(byOwner.matches.length).toBeGreaterThanOrEqual(1);

    const byDrive = await client.searchFiles('Eject Candidate Echo');
    expect(byDrive.matches.length).toBeGreaterThanOrEqual(1);

    const none = await client.searchFiles('zzz-not-anywhere');
    expect(none.matches).toEqual([]);
  });

  it('keeps inventory coverage honest (unknown until the real indexer exists)', async () => {
    const { coverage } = await client.searchFiles('movie-sample');
    expect(coverage.state).toBe('unknown');
    expect(coverage.last_reconciled_at).toBeNull();
  });

  it('serves admission, alerts, backup, media and identity endpoints', async () => {
    const decisions = await client.listAdmissionDecisions();
    expect(decisions.decisions.map((d) => d.decision.outcome)).toEqual([
      'temporarily_reject',
      'allow_with_warning',
    ]);

    const policy = await client.getAdmissionPolicy();
    expect(policy.policy.requires_benchmark_evidence).toBe(true);

    const alerts = await client.listAlerts();
    expect(alerts.alerts.length).toBeGreaterThanOrEqual(3);

    const backup = await client.listBackupStatus();
    expect(backup.users.map((u) => u.state)).toEqual(['fresh', 'stale']);
    expect(backup.retention?.approved_by).toBe('platform-administrator');

    const media = await client.getMediaStatus();
    expect(media.services).toHaveLength(7);
    expect(media.services.every((s) => s.runtime_state === 'not_deployed')).toBe(true);

    const identity = await client.getIdentityOverview();
    expect(identity.roles).toHaveLength(6);
  });
});

describe('HTTP transport (interface-only, injected fetch — no network)', () => {
  it('joins the configured base URL with endpoint paths and sends the query', async () => {
    const calls: Array<{ url: string; init: RequestInit }> = [];
    const transport = createHttpTransport({
      baseUrl: 'https://olympus.example.invalid/api/',
      fetchImpl: (async (url: string | URL | Request, init?: RequestInit) => {
        calls.push({ url: String(url), init: init ?? {} });
        return new Response(JSON.stringify({ volumes: [], generated_at: 'x' }), {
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
