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

  it('queries the merged audit feed with the API filters (SPR2-A6-07)', async () => {
    // Unfiltered: default limit 50, honest count/truncated pair.
    const feed = await client.listAudit();
    expect(feed.limit).toBe(50);
    expect(feed.count).toBe(feed.events.length);
    expect(feed.truncated).toBe(false);
    // Category filter (free-form text on the wire; unknown → empty feed).
    const lifecycle = await client.listAudit({ category: 'lifecycle' });
    expect(lifecycle.events.every((e) => e.category === 'lifecycle')).toBe(true);
    const nobody = await client.listAudit({ category: 'nonexistent_category' });
    expect(nobody.count).toBe(0);
    // Volume filter keeps the two-source union (echo of the route behavior).
    const perVolume = await client.listAudit({ volume_key: 'fs:2b4d6f8a13579bdf' });
    expect(perVolume.count).toBe(4);
    // limit + truncation honesty: cap below the merged count.
    const capped = await client.listAudit({ limit: 2 });
    expect(capped.limit).toBe(2);
    expect(capped.count).toBe(2);
    expect(capped.truncated).toBe(true);
    // Empty-string filters are OMITTED on the wire (typed client; the raw
    // live API treats category='' as a match-nothing equality filter —
    // pinned in contract-roundtrip against the raw route).
    const asAll = await client.listAudit({ volume_key: '', category: '' });
    expect(asAll.count).toBe(feed.count);
    // Unknown volume → typed unknown_volume (404-shaped), never a guess.
    await expect(client.listAudit({ volume_key: 'fs:ghost' })).rejects.toMatchObject({
      code: 'unknown_volume',
    });
  });

  it('locates a file by path with a verified identity verdict (§7.6/§11, reconciled shapes)', async () => {
    const response = await client.locateFile(
      '/srv/backup/users/backup-user-1/phone-photos/photo-batch-0001.jpg',
    );
    // Reconciled: nested result; the envelope carries query_path.
    expect(response.query_path).toBe(
      '/srv/backup/users/backup-user-1/phone-photos/photo-batch-0001.jpg',
    );
    expect(response.result.kind).toBe('ok');
    expect(response.result.volume_key).toBe('fs:7c1d3e5f9012ab34');
    expect(response.result.volume?.friendly_name).toBe('Backup Drive Bravo');
    expect(response.result.record?.fs_uuid_seen_at_scan).toBe('7c1d3e5f-9012-ab34-8c7d-665544332211');
    // Probed API truth: ok carries reason identity_verified + the verified
    // claim in contenders (evidence, not ambiguity).
    expect(response.result.reason).toBe('identity_verified');
    expect(response.result.contenders).toEqual([
      { volume_key: 'fs:7c1d3e5f9012ab34', fs_uuid_seen_at_scan: '7c1d3e5f-9012-ab34-8c7d-665544332211' },
    ]);
  });

  it('answers the refusal kinds as first-class results (never a guessed drive)', async () => {
    // Swapped-disk scenario: evidence contradicts the expectation → NO drive
    // named (volume_key null); the single claim row rides as EVIDENCE.
    const mismatch = await client.locateFile('/srv/media/library/movies/movie-sample-1080p.mkv');
    expect(mismatch.result.kind).toBe('identity_mismatch');
    expect(mismatch.result.volume_key).toBeNull();
    expect(mismatch.result.record?.path).toBe('/srv/media/library/movies/movie-sample-1080p.mkv');
    expect(mismatch.result.reason).toBe('fs_uuid_mismatch_vs_expected');
    expect(mismatch.result.contenders.length).toBe(1);
    // The `volume` on a refusal is the EXPECTED identity's info — labeled
    // as the expectation by the view, never the answer.
    expect(mismatch.result.expected_volume_key).toBe('fs:3f2a9c1d5e7b4062');
    expect(mismatch.result.volume?.volume_key).toBe('fs:3f2a9c1d5e7b4062');

    // Contested path: two claimants named (§8 same-path/different-volume);
    // probed reason verbatim; NO record (one claim is never privileged).
    const contested = await client.locateFile('/srv/media/library/movies/contested-sample.mkv');
    expect(contested.result.kind).toBe('identity_mismatch');
    expect(contested.result.reason).toBe('path_claimed_by_multiple_volumes');
    expect(contested.result.record).toBeNull();
    expect(contested.result.contenders).toHaveLength(2);

    // Expectation without fs UUID → refused, fail closed (the pending
    // volume's expectation carries no fs UUID).
    const unknown = await client.locateFile('/srv/pending/unknown-identity-sample.mkv');
    expect(unknown.result.kind).toBe('identity_unknown');
    expect(unknown.result.volume_key).toBeNull();
    expect(unknown.result.reason).toBe('expected_identity_has_no_fs_uuid');
    expect(unknown.result.expected_volume_key).toBe('part:d4e5f6a7-3333-4444-5555-777788899999');
    // The single claim rides as evidence; the expectation names the pending
    // volume with fs_uuid: null (honest, no guess).
    expect(unknown.result.record?.volume_key).toBe('part:d4e5f6a7-3333-4444-5555-777788899999');
    expect(unknown.result.volume?.fs_uuid).toBeNull();

    // `not_found` is served VERBATIM (reconciled: the 4-member vocabulary) —
    // the honest non-answer, not an error.
    const miss = await client.locateFile('/srv/media/library/movies/nowhere-sample.bin');
    expect(miss.result.kind).toBe('not_found');
    expect(miss.result.reason).toBe('no_inventory_row_for_path');
    expect(miss.result.volume_key).toBeNull();
    expect(miss.result.record).toBeNull();
    expect(miss.result.expected_volume_key).toBe('fs:3f2a9c1d5e7b4062');

    // A path outside every registered mount point → 404 unknown_volume
    // (the §7.6 expectation cannot be resolved from the registry).
    await expect(client.locateFile('/mnt/external/nowhere.bin')).rejects.toMatchObject({
      code: 'unknown_volume',
    });
  });

  it('serves the per-volume file list and the LATEST reconciliation report (§7.7, reconciled)', async () => {
    const reconciliation = await client.getReconciliation();
    // Reconciled: a single latest report (not a per-volume list).
    expect(reconciliation.report).not.toBeNull();
    expect(reconciliation.report?.volume_key).toBe('fs:3f2a9c1d5e7b4062');
    expect(reconciliation.source).toContain('inventory_scan_applied');
    expect(reconciliation.report?.drift).toHaveLength(2);
    expect(reconciliation.report?.drift[0]?.kind).toBe('changed');
    expect(reconciliation.report?.drift[1]?.kind).toBe('missing');
    expect(reconciliation.report?.counts['missing']).toBe(1);

    const alpha = await client.listVolumeFiles('fs:3f2a9c1d5e7b4062');
    expect(alpha.volume?.friendly_name).toBe('Media Drive Alpha');
    expect(alpha.count).toBe(alpha.files.length);
    // Sorted by path (the model keeps one sorted accessor).
    const paths = alpha.files.map((f) => f.path);
    expect([...paths].sort()).toEqual(paths);

    const empty = await client.listVolumeFiles('fs:9e8d7c6b50a41322');
    expect(empty.count).toBe(0);
    expect(empty.volume?.friendly_name).toBe('Archive Drive Charlie');

    // Reconciled behavior: an unknown key answers `volume: null` honestly
    // (NOT an error) — the inventory may hold rows for a key the registry
    // no longer lists; §7.6 forbids guessing identity either way.
    const unknownKey = await client.listVolumeFiles('fs:missing');
    expect(unknownKey.volume).toBeNull();
    expect(unknownKey.count).toBe(0);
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
