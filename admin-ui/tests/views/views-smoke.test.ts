/**
 * View render smoke tests (SPR1-A6-01, reconciled SPR2-A6-02) — every view
 * mounted with Svelte 5's `mount`/`unmount` API + vitest's jsdom.
 *
 * Two client modes are exercised:
 * - the mock client (dev default) against the reconciled fixture shapes;
 * - an http-mode client whose injected fetch serves the RECONCILED response
 *   shapes (including 404s for the deferred surfaces) — no real network.
 */

import { afterEach, describe, expect, it, vi } from 'vitest';
import { flushSync, mount, unmount, type Component } from 'svelte';
import App from '../../src/App.svelte';
import VolumesView from '../../src/views/VolumesView.svelte';
import ExplorerView from '../../src/views/ExplorerView.svelte';
import AuditView from '../../src/views/AuditView.svelte';
import AdmissionView from '../../src/views/AdmissionView.svelte';
import AlertsView from '../../src/views/AlertsView.svelte';
import BackupView from '../../src/views/BackupView.svelte';
import MediaView from '../../src/views/MediaView.svelte';
import RolesView from '../../src/views/RolesView.svelte';
import { createClient, ENDPOINTS, type AdminTransport } from '../../api/client';
import { MockAdapter } from '../../api/adapters/mock';
import { createValidatingTransport } from '../../api/adapters/validate';
import { createHttpTransport } from '../../api/adapters/http';
import { ApiProblem } from '../../api/errors';

const mockClient = createClient(createValidatingTransport(new MockAdapter()));
const mounted: Array<ReturnType<typeof mount>> = [];

function render(component: Component<any>, props: Record<string, unknown> = {}) {
  const target = document.createElement('div');
  document.body.append(target);
  const instance = mount(component, { target, props });
  mounted.push(instance);
  flushSync();
  return target;
}

afterEach(() => {
  while (mounted.length > 0) {
    const instance = mounted.pop();
    if (instance) unmount(instance);
  }
  document.body.innerHTML = '';
});

/** A fetch-mock that behaves like the integrated API: reconciled GET routes
 *  succeed (served by a MockAdapter standing in for the server), the
 *  DEFERRED surfaces answer 404 not_found like the live API does. The
 *  explorer surfaces (SPR2-A0-06) are INTEGRATED and served by the MockAdapter
 *  here — RECONCILED pins, A8-11 §5.2 resolved. */
function integratedApiTransport(): AdminTransport {
  const server = new MockAdapter();
  const DEFERRED = new Set<string>([
    ENDPOINTS.admissionDecisions,
    ENDPOINTS.admissionPolicy,
    ENDPOINTS.backupUsers,
    ENDPOINTS.mediaStatus,
  ]);
  return createValidatingTransport(
    createHttpTransport({
      baseUrl: 'http://127.0.0.1:8080',
      fetchImpl: (async (url: string | URL | Request) => {
        const parsed = new URL(String(url));
        if (DEFERRED.has(parsed.pathname)) {
          return new Response(
            JSON.stringify({ error: { code: 'not_found', message: 'Not Found', details: {} } }),
            { status: 404, headers: { 'Content-Type': 'application/json' } },
          );
        }
        const payload = await server.request(parsed.pathname, {
          query: Object.fromEntries(parsed.searchParams.entries()),
        });
        return new Response(JSON.stringify(payload), {
          status: 200,
          headers: { 'Content-Type': 'application/json' },
        });
      }) as typeof fetch,
    }),
  );
}

const httpModeClient = createClient(integratedApiTransport());

describe('App shell', () => {
  it('renders the read-only banner, nav and the volumes view by default', async () => {
    const target = render(App, { client: mockClient });
    const banner = target.querySelector('[data-testid="source-banner"]')?.textContent ?? '';
    expect(banner).toContain('Read-only console');
    expect(banner).toContain('mock fixture data');
    expect(banner).toContain('No mutation is offered');
    const navButtons = target.querySelectorAll('nav button');
    expect(navButtons.length).toBe(8); // SPR2-A6-07: Audit history added
    await vi.waitFor(() => {
      expect(target.querySelector('[data-testid="volume-card"]')).not.toBeNull();
    });
  });

  it('labels live http data honestly in the banner', async () => {
    const target = render(App, { client: httpModeClient });
    const banner = target.querySelector('[data-testid="source-banner"]')?.textContent ?? '';
    expect(banner).toContain('live control-plane data');
    expect(banner).toContain('127.0.0.1:8080');
    // SPR2-A6-08: with no auth API injected the shell states it did not
    // check the posture (the auth-enabled/disabled paths: auth-shell.test.ts).
    expect(banner).toContain('Auth posture not checked');
  });

  it('switches sections via the nav (keyboard-operable buttons)', async () => {
    const target = render(App, { client: mockClient });
    const navButtons = target.querySelectorAll<HTMLElement>('nav button');
    const alertsButton = [...navButtons].find((b) => b.textContent?.includes('Alerts'));
    expect(alertsButton).toBeDefined();
    alertsButton?.click();
    flushSync();
    await vi.waitFor(() => {
      expect(target.querySelector('[data-testid="notification-feed"]')).not.toBeNull();
    });
    const current = [...target.querySelectorAll('nav button')].find((b) =>
      b.getAttribute('aria-current') === 'page',
    );
    expect(current?.textContent).toContain('Alerts');
  });
});

describe('VolumesView (mock fixtures, reconciled shapes)', () => {
  it('renders all mock volumes and the state-machine legend', async () => {
    const target = render(VolumesView, { client: mockClient });
    await vi.waitFor(() => {
      expect(target.querySelectorAll('[data-testid="volume-card"]').length).toBe(6);
    });
    expect(target.textContent).toContain('Media Drive Alpha');
    expect(target.textContent).toContain('Archive Drive Charlie');
    // The reconciled header count is rendered.
    expect(target.textContent).toContain('Volumes (6)');
    // State chips show only registry states.
    expect(target.textContent).toContain('eject pending');
    expect(target.textContent).toContain('unavailable');
    expect(target.textContent).toContain('complete_eject_deregister');
  });

  it('renders thresholds/guard/allocation nulls as unknown, never fabricated (Q4/C5)', async () => {
    const target = render(VolumesView, { client: mockClient });
    await vi.waitFor(() => {
      expect(target.querySelectorAll('[data-testid="volume-card"]').length).toBe(6);
    });
    // No threshold decision exists anywhere — the API serves null (Q4).
    expect(target.querySelectorAll('[data-testid="threshold-level"]').length).toBe(0);
    expect(target.textContent).toContain('Threshold state: unknown');
    expect(target.textContent).toContain('no telemetry path');
    // Unknown capacity → allocation null → unknown (C5).
    expect(target.textContent).toContain('Allocation: unknown');
    expect(target.textContent).toContain('refuses budgets on unknown capacity');
    // Guard null → unknown (no probe path).
    expect(target.textContent).toContain('Mount-guard decision: unknown');
  });

  it('renders allocation numbers for a known-capacity registered volume', async () => {
    const target = render(VolumesView, { client: mockClient });
    await vi.waitFor(() => {
      expect(target.querySelectorAll('[data-testid="volume-card"]').length).toBe(6);
    });
    expect(target.textContent).toContain('Media budget');
    expect(target.textContent).toContain('1.5 TiB'); // 1.6e12 bytes in IEC units
    // Zero-budget volumes still show a real (computed) allocation summary.
    expect(target.textContent).toContain('0 B');
  });

  it('renders the per-volume §7.9 dependency list (LOW-1 wiring)', async () => {
    const target = render(VolumesView, { client: mockClient });
    await vi.waitFor(() => {
      expect(target.querySelectorAll('[data-testid="volume-card"]').length).toBe(6);
    });
    const depTables = [...target.querySelectorAll('[data-testid="dependency-table"]')];
    expect(depTables.length).toBe(2); // eject-echo (3 rows) + backup drive (1 row)
    const allRows = [...target.querySelectorAll('[data-testid="dependency-row"]')];
    expect(allRows.length).toBe(4);
    const depText = depTables.map((t) => t.textContent).join(' ');
    expect(depText).toContain('active_read');
    expect(depText).toContain('jellyfin');
    expect(depText).toContain('stop playback or wait');
    expect(depText).toContain('stale');
    // Unknown status rendered honestly, and the count line is present.
    expect(depText).toContain('unknown');
    expect(target.textContent).toContain('safe-eject input');
    // A volume with no recorded dependencies says so.
    expect(target.textContent).toContain('No dependencies recorded for this volume.');
  });

  it('renders the merged audit trail with two-source provenance and free-form categories', async () => {
    const target = render(VolumesView, { client: mockClient });
    await vi.waitFor(() => {
      expect(target.querySelectorAll('[data-testid="volume-card"]').length).toBe(6);
    });
    const details = [...target.querySelectorAll('details')];
    expect(details.length).toBeGreaterThan(0);
    const summaryText = details.map((d) => d.textContent).join(' ');
    expect(summaryText).toContain('merged from both registries');
    expect(summaryText).toContain('request_eject');
    expect(summaryText).toContain('set_allocation');
    const bodyText = details.map((d) => d.outerHTML).join(' ');
    expect(bodyText).toContain('volume_registry');
    expect(bodyText).toContain('dependency_registry');
    expect(bodyText).toContain('>eject<'); // free-form category, rendered as data
  });

  it('keeps mutations visible but disabled with the scaffold reason', async () => {
    const target = render(VolumesView, { client: mockClient });
    await vi.waitFor(() => {
      expect(target.querySelectorAll('[data-testid="volume-card"]').length).toBe(6);
    });
    const disabled = [...target.querySelectorAll('button[disabled]')];
    expect(disabled.length).toBeGreaterThan(0);
    for (const button of disabled) {
      expect(button.getAttribute('aria-disabled')).toBe('true');
    }
    expect(target.textContent).toContain('Not available in scaffold');
    expect(target.textContent).toContain('Request eject');
  });
});

describe('VolumesView degraded states', () => {
  it('shows the visible degraded banner on 503 unavailable (never fabricated data)', async () => {
    const failingTransport: AdminTransport = {
      source: { mode: 'http', note: 'live control-plane API at http://127.0.0.1:8080' },
      request: () =>
        Promise.reject(
          new ApiProblem(
            'unavailable',
            'Volume registry database is not configured (set OLYMPUS_VOLUME_DB)',
            { status: 503 },
          ),
        ),
    };
    const target = render(VolumesView, { client: createClient(failingTransport) });
    await vi.waitFor(() => {
      expect(target.querySelector('[data-testid="problem-banner"]')).not.toBeNull();
    });
    const banner = target.querySelector('[data-testid="problem-banner"]')?.textContent ?? '';
    expect(banner).toContain('Degraded — data unavailable (unavailable)');
    expect(banner).toContain('OLYMPUS_VOLUME_DB');
    expect(banner).toContain('never fabricates data');
    // No volume content of any kind is rendered alongside the banner.
    expect(target.querySelector('[data-testid="volume-card"]')).toBeNull();
  });

  it('shows the degraded banner for schema_error from the live API', async () => {
    const schemaTransport: AdminTransport = {
      source: { mode: 'http', note: 'live control-plane API at http://127.0.0.1:8080' },
      request: () =>
        Promise.reject(
          new ApiProblem('schema_error', 'file is not an olympus volume registry', { status: 503 }),
        ),
    };
    const target = render(VolumesView, { client: createClient(schemaTransport) });
    await vi.waitFor(() => {
      expect(target.querySelector('[data-testid="problem-banner"]')?.textContent).toContain(
        'schema_error',
      );
    });
  });
});

describe('http-mode rendering (fetch-mocked, reconciled shapes)', () => {
  it('renders volumes + dependencies + merged audit from the http path', async () => {
    const target = render(VolumesView, { client: httpModeClient });
    await vi.waitFor(() => {
      expect(target.querySelectorAll('[data-testid="volume-card"]').length).toBe(6);
    });
    expect(target.textContent).toContain('Live control-plane data');
    expect(target.textContent).toContain('served as null');
    // Same data quality as the mock mode: dependencies + audit both render.
    expect(target.querySelectorAll('[data-testid="dependency-row"]').length).toBe(4);
    const detailsText = [...target.querySelectorAll('details')].map((d) => d.outerHTML).join(' ');
    expect(detailsText).toContain('dependency_registry');
  });

  it('renders the deferred surfaces as visible degraded banners (not_found)', async () => {
    // Explorer is RECONCILED to the merged SPR2-A0-06 API; the remaining
    // deferred read surface with a view is backup/users.
    const backupTarget = render(BackupView, { client: httpModeClient });
    expect(backupTarget.textContent).toContain('deferred server-side');
    await vi.waitFor(() => {
      expect(backupTarget.querySelector('[data-testid="problem-banner"]')?.textContent).toContain(
        'not_found',
      );
    });
  });

  it('renders the notifications feed through the live path (no longer deferred)', async () => {
    const target = render(AlertsView, { client: httpModeClient });
    await vi.waitFor(() => {
      expect(target.querySelectorAll('[data-testid="notification-row"]').length).toBeGreaterThan(
        0,
      );
    });
    // The deferred notice is GONE; the live notice is present.
    expect(target.textContent).not.toContain('deferred server-side');
    expect(target.textContent).toContain('Live notification data');
    expect(target.textContent).toContain('Audience.GENERAL');
    expect(target.textContent).toContain('[redacted]');
    expect(target.querySelector('[data-testid="paging-summary"]')?.textContent).toContain('12');
  });
});

describe('ExplorerView (SPR2-A0-06 RECONCILED, §11 verdicts served verbatim)', () => {
  function search(target: HTMLElement, value: string): void {
    const input = target.querySelector<HTMLInputElement>('#explorer-path')!;
    input.value = value;
    input.dispatchEvent(new Event('input', { bubbles: true }));
    target
      .querySelector('form[role="search"]')!
      .dispatchEvent(new SubmitEvent('submit', { bubbles: true, cancelable: true }));
  }

  it('answers the §7.6 question file → drive ONLY after identity verification', async () => {
    const target = render(ExplorerView, { client: mockClient });
    search(
      target,
      '/srv/backup/users/backup-user-1/phone-photos/photo-batch-0001.jpg',
    );
    await vi.waitFor(() => {
      expect(target.querySelector('[data-testid="locate-result-ok"]')).not.toBeNull();
    });
    const result = target.querySelector('[data-testid="locate-result-ok"]')?.textContent ?? '';
    expect(result).toContain('Located — identity verified');
    expect(result).toContain('Backup Drive Bravo');
    expect(result).toContain('fs:7c1d3e5f9012ab34');
    expect(result).toContain('7c1d3e5f-9012-ab34-8c7d-665544332211');
    expect(result).toContain('never proves location');
  });

  it('renders identity_mismatch as a FIRST-CLASS result — no drive named, claimants listed', async () => {
    const target = render(ExplorerView, { client: mockClient });
    // Swapped-disk scenario. POSTURE (reconciled design): only `ok` renders
    // the answer card; for refusal kinds the served `volume` is the
    // EXPECTED identity's info, explicitly labeled as such — never the answer.
    search(target, '/srv/media/library/movies/movie-sample-1080p.mkv');
    await vi.waitFor(() => {
      expect(target.querySelector('[data-testid="locate-result-mismatch"]')).not.toBeNull();
    });
    // No ok-result element exists — no drive is named AS THE ANSWER.
    expect(target.querySelector('[data-testid="locate-result-ok"]')).toBeNull();
    expect(target.querySelector('[data-testid="located-drive"]')).toBeNull();
    let banner = target.querySelector('[data-testid="locate-result-mismatch"]')?.textContent ?? '';
    expect(banner).toContain('Identity mismatch — no drive named');
    // The probed served reason renders verbatim.
    expect(banner).toContain('fs_uuid_mismatch_vs_expected');
    expect(banner).toContain('a wrong answer is worse than an honest unknown');
    // The expected-volume key, labeled as the expectation (the friendly name
    // may ride along FOR CONTEXT, never as the answer):
    expect(banner).toContain('What the registry EXPECTED here: fs:3f2a9c1d5e7b4062');
    expect(banner).toContain('shown for context, not as the answer');
    // The single claim row is served as EVIDENCE, explicitly not the answer.
    expect(banner).toContain('Claiming row (evidence, NOT the answer)');

    // Contested path: BOTH claimants named, CONTESTED marker, explicit
    // remove_volume remediation copy (storage/README.md §11: sticky until
    // the stale claimant's rows are removed explicitly).
    search(target, '/srv/media/library/movies/contested-sample.mkv');
    await vi.waitFor(() => {
      expect(target.querySelectorAll('[data-testid="contender-row"]').length).toBe(2);
    });
    banner = target.querySelector('[data-testid="locate-result-mismatch"]')?.textContent ?? '';
    expect(target.querySelector('[data-testid="locate-result-ok"]')).toBeNull();
    expect(banner).toContain('path_claimed_by_multiple_volumes'); // probed reason, verbatim
    expect(target.querySelector('[data-testid="contested-marker"]')?.textContent).toContain('CONTESTED');
    expect(banner).toContain('fs:2b4d6f8a13579bdf');
    expect(banner).toContain('fs:3f2a9c1d5e7b4062');
    expect(banner).toContain('remove_volume');
    // A contested result privileges NO claim: the model serves record null.
    expect(banner).not.toContain('Claiming row (evidence, NOT the answer)');
  });

  it('renders identity_unknown as a refused, fail-closed result', async () => {
    const target = render(ExplorerView, { client: mockClient });
    // API semantics (probed storage/inventory.py + app.py): identity_unknown
    // = an EXPECTATION EXISTS but carries no fs UUID (the pending volume at
    // /srv/pending), refused; a path under NO registered mount must instead
    // answer the typed unknown_volume error (pinned below).
    search(target, '/srv/pending/unknown-identity-sample.mkv');
    await vi.waitFor(() => {
      expect(target.querySelector('[data-testid="locate-result-unknown"]')).not.toBeNull();
    });
    expect(target.querySelector('[data-testid="locate-result-ok"]')).toBeNull();
    const banner = target.querySelector('[data-testid="locate-result-unknown"]')?.textContent ?? '';
    expect(banner).toContain('Identity unknown — lookup refused, fail closed');
    expect(banner).toContain('expected_identity_has_no_fs_uuid'); // probed reason, verbatim
    expect(banner).toContain('part:d4e5f6a7-3333-4444-5555-777788899999');
    expect(banner).toContain('no filesystem UUID');
    expect(banner).toContain('shown for context, not as the answer');
    // The single claim row rides as EVIDENCE; no drive is named as the answer.
    expect(banner).toContain('Claiming row (evidence, NOT the answer)');
    expect(banner).toContain('/srv/pending/unknown-identity-sample.mkv');
    // The /srv/archive expectation HAS an fs UUID — it is not the
    // identity_unknown scenario (a probe there would be not_found/mismatch).
    expect(banner).not.toContain('Archive Drive Charlie');

    // Contrast (the rule the fixture choice encodes): a path under no
    // registered mount → typed unknown_volume problem, NOT a refusal verdict.
    search(target, '/mnt/external/nowhere.bin');
    await vi.waitFor(() => {
      expect(target.querySelector('[data-testid="problem-banner"]')?.textContent).toContain(
        'unknown_volume',
      );
    });
    expect(target.querySelector('[data-testid="locate-result-unknown"]')).toBeNull();
  });

  it('renders the per-volume inventory and the §7.7 reconciliation with drift', async () => {
    const target = render(ExplorerView, { client: mockClient });
    await vi.waitFor(() => {
      expect(target.querySelector('[data-testid="volume-files"]')).not.toBeNull();
    });
    // Reconciled view: the initial browse is the LATEST REPORT's volume
    // (Alpha — the single report's volume_key button drives it).
    const files = target.querySelector('[data-testid="volume-files"]')?.textContent ?? '';
    expect(files).toContain('/srv/media/library/movies/movie-sample-1080p.mkv');
    expect(files).toContain('jellyfin');
    // The single report's volume-key browse button exists.
    const tabs = [...target.querySelectorAll('.volume-tabs button')].map((b) => b.textContent);
    expect(tabs).toEqual(['fs:3f2a9c1d5e7b4062']);

    // RECONCILED contract: the API serves the LATEST SINGLE report
    // ({generated_at, report, source}) — exactly one card, not a list.
    const recs = [...target.querySelectorAll('[data-testid="reconciliation-card"]')];
    expect(recs.length).toBe(1);
    const driftRows = [...target.querySelectorAll('[data-testid="drift-row"]')];
    expect(driftRows.length).toBe(2); // buildReconciliation: changed 1 + missing 1
    const counts =
      target.querySelector('[data-testid="reconciliation-counts"]')?.textContent ?? '';
    // Counts from buildReconciliation (changed: 1, missing: 1).
    expect(counts).toContain('changed: 1');
    expect(counts).toContain('missing: 1');
    expect(counts).toContain('hash-unverified: 1');
    expect(target.textContent).toContain('hash-unverified');
    // §7.7 honesty: a scan never deletes — the orphan stays visible.
    expect(target.textContent).toContain('a scan never deletes');
    expect(target.textContent).toContain('orphaned/missing');
  });

  it('renders the degraded banner when the explorer call fails (never fabricated data)', async () => {
    const failingTransport: AdminTransport = {
      source: { mode: 'http', note: 'live control-plane API at http://127.0.0.1:8080' },
      request: () =>
        Promise.reject(
          new ApiProblem(
            'unavailable',
            'File inventory database is not configured (set OLYMPUS_INVENTORY_DB)',
            { status: 503 },
          ),
        ),
    };
    const target = render(ExplorerView, { client: createClient(failingTransport) });
    await vi.waitFor(() => {
      expect(target.querySelector('[data-testid="problem-banner"]')).not.toBeNull();
    });
    const banner = target.querySelector('[data-testid="problem-banner"]')?.textContent ?? '';
    expect(banner).toContain('OLYMPUS_INVENTORY_DB');
    expect(banner).toContain('never fabricates data');
  });

  it('renders the SAME verdicts through the http path (fetch-mocked integrated API, RECONCILED)', async () => {
    // The A8-11 §5.2 reconciliation proved end-to-end: the reconciled shapes
    // travel the validating HTTP transport (not just the mock) and render.
    const target = render(ExplorerView, { client: httpModeClient });
    expect(target.textContent).toContain('Live explorer data');
    await vi.waitFor(() => {
      // The LATEST single report drives the initial browse.
      expect(target.querySelector('[data-testid="reconciliation-card"]')).not.toBeNull();
    });
    search(target, '/srv/media/library/movies/movie-sample-1080p.mkv');
    await vi.waitFor(() => {
      expect(target.querySelector('[data-testid="locate-result-mismatch"]')).not.toBeNull();
    });
    expect(target.querySelector('[data-testid="locate-result-ok"]')).toBeNull();
    search(target, '/srv/backup/users/backup-user-1/phone-photos/photo-batch-0001.jpg');
    await vi.waitFor(() => {
      expect(target.querySelector('[data-testid="locate-result-ok"]')).not.toBeNull();
    });
    expect(target.querySelector('[data-testid="located-drive"]')?.textContent).toContain(
      'Backup Drive Bravo',
    );
  });
});

describe('AuditView (SPR2-A6-07 — INTEGRATED GET /api/v1/audit)', () => {
  it('renders the merged two-source feed with provenance, refs and parsed details', async () => {
    const target = render(AuditView, { client: mockClient });
    await vi.waitFor(() => {
      expect(target.querySelectorAll('[data-testid="audit-row"]').length).toBe(7);
    });
    // Two sources only (live-probed) — chips render the discriminator.
    const chips = [...target.querySelectorAll('[data-testid="audit-source"]')].map(
      (el) => el.textContent,
    );
    expect(new Set(chips)).toEqual(new Set(['volume_registry', 'dependency_registry']));
    expect(target.textContent).not.toContain('notification_store');
    // The summary line carries the honest cap metadata (count/limit/merge).
    const summary = (
      target.querySelector('[data-testid="audit-summary"]')?.textContent ?? ''
    ).replace(/\s+/g, ' ');
    expect(summary).toContain('7 events');
    expect(summary).toContain('limit 50');
    // The source discriminator splits the volume reference (probed):
    // volume_registry → volume_id N; dependency_registry → volume_key fs:…
    expect(target.textContent).toContain('volume_id 1');
    expect(target.textContent).toContain('volume_key fs:7c1d3e5f9012ab34');
    // details renders the PARSED JSON object verbatim (Q7) — the
    // allocation_set fixture event's parsed keys are visible.
    const detailBlocks = [...target.querySelectorAll('[data-testid="audit-details-json"]')]
      .map((el) => el.textContent)
      .join(' ');
    expect(detailBlocks).toContain('"domain": "media"');
    expect(detailBlocks).toContain('"budget_bytes"');
    // Free-form categories render as DATA (reconciliation amendment).
    expect(target.textContent).toContain('eject');
    // No truncation at limit 50 with 7 events — the note must be absent.
    expect(target.querySelector('[data-testid="audit-truncated"]')).toBeNull();
  });

  it('honors the truncated flag when the cap cuts the merged feed', async () => {
    const target = render(AuditView, { client: mockClient });
    await vi.waitFor(() => {
      expect(target.querySelectorAll('[data-testid="audit-row"]').length).toBe(7);
    });
    const limitSelect = target.querySelector<HTMLSelectElement>('[data-testid="audit-limit"]')!;
    limitSelect.value = '25'; // still above 7 — no truncation yet
    limitSelect.dispatchEvent(new Event('change', { bubbles: true }));
    await vi.waitFor(() => {
      expect(target.querySelectorAll('[data-testid="audit-row"]').length).toBe(7);
    });
    expect(target.querySelector('[data-testid="audit-truncated"]')).toBeNull();
    // The mock enforces the API default (50); a raw small limit truncates —
    // exercise it through the raw transport so the honest note renders:
    const cappedPayload = {
      generated_at: '2026-12-19T18:30:00Z',
      count: 2,
      limit: 2,
      truncated: true,
      events: [
        {
          source: 'volume_registry',
          id: 1,
          occurred_at: '2026-12-15T10:00:00Z',
          actor: 'admin',
          category: 'lifecycle',
          volume_id: 1,
          event: 'approve',
          details: {},
        },
        {
          source: 'dependency_registry',
          id: 2,
          occurred_at: '2026-12-14T10:00:00Z',
          actor: 'scanner',
          category: 'dependency',
          volume_key: null,
          event: 'dependency_recorded',
          details: {},
        },
      ],
    };
    const cappedTransport: AdminTransport = {
      source: { mode: 'http', note: 'live control-plane API at http://127.0.0.1:8080' },
      request: (<T>() => Promise.resolve(cappedPayload as unknown as T)) as AdminTransport['request'],
    };
    const cappedTarget = render(AuditView, { client: createClient(cappedTransport) });
    await vi.waitFor(() => {
      expect(cappedTarget.querySelector('[data-testid="audit-truncated"]')).not.toBeNull();
    });
    expect(cappedTarget.querySelector('[data-testid="audit-truncated"]')?.textContent).toContain(
      'Truncated',
    );
    expect(
      (cappedTarget.querySelector('[data-testid="audit-summary"]')?.textContent ?? '')
        .replace(/\s+/g, ' ')
        .trim(),
    ).toContain('limit 2');
    // Registry-level events: null volume reference renders honestly.
    expect(cappedTarget.textContent).toContain('no volume reference (registry-level event)');
  });

  it('renders the honest empty feed for an unknown category filter', async () => {
    const target = render(AuditView, { client: mockClient });
    await vi.waitFor(() => {
      expect(target.querySelectorAll('[data-testid="audit-row"]').length).toBe(7);
    });
    const category = target.querySelector<HTMLInputElement>('[data-testid="audit-category-filter"]')!;
    category.value = 'nobody_writes_this_category';
    category.dispatchEvent(new Event('change', { bubbles: true }));
    await vi.waitFor(() => {
      expect(target.querySelector('[data-testid="audit-empty"]')).not.toBeNull();
    });
    expect(target.textContent).toContain('No audit events match the current filters');
    expect(target.querySelector('[data-testid="audit-row"]')).toBeNull();
    expect(target.querySelector('[data-testid="problem-banner"]')).toBeNull();
  });

  it('renders typed degraded banners for API refusals (never fabricated data)', async () => {
    const ghostTransport: AdminTransport = {
      source: { mode: 'http', note: 'live control-plane API at http://127.0.0.1:8080' },
      request: () =>
        Promise.reject(
          new ApiProblem('unknown_volume', "no volume with key 'fs:ghost' in the volume registry", {
            status: 404,
          }),
        ),
    };
    const target = render(AuditView, { client: createClient(ghostTransport) });
    await vi.waitFor(() => {
      expect(target.querySelector('[data-testid="problem-banner"]')?.textContent).toContain(
        'unknown_volume',
      );
    });
    expect(target.querySelector('[data-testid="audit-row"]')).toBeNull();
  });

  it('renders the same feed through the http path (fetch-mocked integrated API)', async () => {
    const target = render(AuditView, { client: httpModeClient });
    expect(target.textContent).toContain('Live audit feed');
    await vi.waitFor(() => {
      expect(target.querySelectorAll('[data-testid="audit-row"]').length).toBe(7);
    });
    expect(target.textContent).toContain('volume_registry');
    expect(target.textContent).toContain('dependency_registry');
  });
});

describe('AdmissionView (mock fixtures)', () => {
  it('renders outcomes, reasons, §9.2 actions and the benchmark gate', async () => {
    const target = render(AdmissionView, { client: mockClient });
    await vi.waitFor(() => {
      expect(target.querySelectorAll('[data-testid="admission-decision"]').length).toBe(2);
    });
    expect(target.textContent).toContain('temporarily_reject');
    expect(target.textContent).toContain('allow_with_warning');
    expect(target.textContent).toContain('total_stream_cap_reached');
    expect(target.textContent).toContain('policy_defaults_require_benchmark_evidence');
    expect(target.textContent).toContain('preserve_active_streams');
    expect(target.textContent).toContain('Benchmark evidence required');
  });

  it('surfaces incomplete snapshots as fail-closed warnings', async () => {
    const target = render(AdmissionView, { client: mockClient });
    await vi.waitFor(() => {
      expect(target.querySelectorAll('[data-testid="admission-decision"]').length).toBe(2);
    });
    expect(target.textContent).toContain('Snapshot is incomplete');
  });

  it('states the reconciled store status (no decision/policy store server-side)', async () => {
    const target = render(AdmissionView, { client: mockClient });
    expect(target.textContent).toContain('deferred server-side');
  });
});

describe('AlertsView (notifications API, both modes)', () => {
  it('renders the reconciled feed: GENERAL messages verbatim, states, ack attribution', async () => {
    const target = render(AlertsView, { client: mockClient });
    await vi.waitFor(() => {
      expect(target.querySelectorAll('[data-testid="notification-row"]').length).toBe(12);
    });
    // Messages render verbatim — [redacted] appears exactly as the API served it.
    expect(target.textContent).toContain('Backup job failed: [redacted]');
    expect(target.textContent).toContain('Backup for [redacted] is stale');
    expect(target.textContent).toContain("Storage capacity critical on volume 'Backup Drive Bravo'");
    // Lifecycle states render; ack attribution shows for the acknowledged row.
    expect(target.textContent).toContain('acknowledged');
    expect(target.textContent).toContain('resolved');
    expect(target.textContent).toContain('ack by backup-administrator');
    // Dedup counts shown when coalesced.
    expect(target.textContent).toContain('occurrences merged');
    expect(target.textContent).toContain('Not available in scaffold');
    expect(target.querySelector('[aria-live="polite"]')).not.toBeNull();
    // The honest total in the paging summary.
    expect(target.querySelector('[data-testid="paging-summary"]')?.textContent).toContain('12');
  });

  it('carries the ADR-0005 note on the mutation stubs (mutations stay disabled until auth)', async () => {
    const target = render(AlertsView, { client: mockClient });
    await vi.waitFor(() => {
      expect(target.querySelectorAll('[data-testid="notification-row"]').length).toBe(12);
    });
    const stubText = target.textContent ?? '';
    expect(stubText).toContain('disabled until authentication exists');
    expect(stubText).toContain('ADR-0005');
    // Active rows carry BOTH stubs; acknowledged rows carry resolve only;
    // resolved rows carry none. 6 active ×2 + 1 acknowledged ×1 = 13 stubs
    // (the count is scoped to the DisabledAction stubs, excluding the pager).
    const disabledButtons = [...target.querySelectorAll('.stub button[disabled]')];
    expect(disabledButtons.length).toBe(13);
    for (const button of disabledButtons) {
      expect(button.getAttribute('aria-disabled')).toBe('true');
    }
  });

  it('filters by severity/source/state and resets to the first page', async () => {
    const target = render(AlertsView, { client: mockClient });
    await vi.waitFor(() => {
      expect(target.querySelectorAll('[data-testid="notification-row"]').length).toBe(12);
    });
    const severity = target.querySelector<HTMLSelectElement>('[data-testid="severity-filter"]')!;
    severity.value = 'critical';
    severity.dispatchEvent(new Event('change', { bubbles: true }));
    await vi.waitFor(() => {
      expect(target.querySelectorAll('[data-testid="notification-row"]').length).toBe(2);
    });
    expect(target.querySelectorAll('[data-testid="notification-state"]')[0]?.textContent).toBe(
      'active',
    );

    const source = target.querySelector<HTMLSelectElement>('[data-testid="source-filter"]')!;
    source.value = 'host';
    source.dispatchEvent(new Event('change', { bubbles: true }));
    await vi.waitFor(() => {
      expect(target.querySelector('[data-testid="notifications-empty"]')).not.toBeNull();
    });
    expect(target.textContent).toContain('No notifications match the current filters');
    expect(target.querySelector('[data-testid="problem-banner"]')).toBeNull();
  });

  it('pages with honest totals (limit 10 → two pages, prev/next wired)', async () => {
    const target = render(AlertsView, { client: mockClient });
    await vi.waitFor(() => {
      expect(target.querySelectorAll('[data-testid="notification-row"]').length).toBe(12);
    });
    const limitSelect = target.querySelector<HTMLSelectElement>('[data-testid="limit-filter"]')!;
    limitSelect.value = '10';
    limitSelect.dispatchEvent(new Event('change', { bubbles: true }));
    await vi.waitFor(() => {
      expect(target.querySelectorAll('[data-testid="notification-row"]').length).toBe(10);
    });
    expect(target.querySelector('[data-testid="paging-summary"]')?.textContent).toContain(
      '10 of 12',
    );
    expect((target.querySelector('[data-testid="prev-page"]') as HTMLButtonElement).disabled).toBe(
      true,
    );
    const next = target.querySelector('[data-testid="next-page"]') as HTMLButtonElement;
    next.click();
    await vi.waitFor(() => {
      expect(target.querySelector('[data-testid="paging-summary"]')?.textContent).toContain(
        'from item 11',
      );
    });
    expect(target.querySelectorAll('[data-testid="notification-row"]').length).toBe(2);
    expect(
      (target.querySelector('[data-testid="next-page"]') as HTMLButtonElement).disabled,
    ).toBe(true);
    const prev = target.querySelector('[data-testid="prev-page"]') as HTMLButtonElement;
    prev.click();
    await vi.waitFor(() => {
      expect(target.querySelector('[data-testid="paging-summary"]')?.textContent).toContain(
        'from item 1',
      );
    });
  });

  it('shows the degraded banner when the notifications call fails (never fabricated data)', async () => {
    const failingTransport: AdminTransport = {
      source: { mode: 'http', note: 'live control-plane API at http://127.0.0.1:8080' },
      request: () =>
        Promise.reject(
          new ApiProblem(
            'unavailable',
            'Notification store database is not configured (set OLYMPUS_NOTIFICATION_DB)',
            { status: 503 },
          ),
        ),
    };
    const target = render(AlertsView, { client: createClient(failingTransport) });
    await vi.waitFor(() => {
      expect(target.querySelector('[data-testid="problem-banner"]')).not.toBeNull();
    });
    const banner = target.querySelector('[data-testid="problem-banner"]')?.textContent ?? '';
    expect(banner).toContain('OLYMPUS_NOTIFICATION_DB');
    expect(banner).toContain('never fabricates data');
    expect(target.querySelector('[data-testid="notification-row"]')).toBeNull();
    // 503 mutations_disabled is a MUTATION-stub concern — the LIST error
    // copy never claims it.
    expect(banner).not.toContain('mutations_disabled');
  });
});

describe('BackupView (mock fixtures)', () => {
  it('renders users, quota bars, versioning defaults and retention attribution', async () => {
    const target = render(BackupView, { client: mockClient });
    await vi.waitFor(() => {
      expect(target.querySelectorAll('[data-testid="backup-user"]').length).toBe(2);
    });
    expect(target.textContent).toContain('backup-user-1');
    expect(target.textContent).toContain('backup-user-2');
    expect(target.textContent).toContain('keep forever (fail-closed default)');
    expect(target.textContent).toContain('not opted in (deletion-safe default)');
    expect(target.textContent).toContain('platform-administrator');
    expect(target.textContent).toContain('R3');
    const states = [...target.querySelectorAll('[data-testid="backup-state"]')].map(
      (el) => el.textContent,
    );
    expect(states).toEqual(['fresh', 'stale']);
  });
});

describe('MediaView (mock fixtures)', () => {
  it('shows the seven authored services as not_deployed (Pi-gated honesty)', async () => {
    const target = render(MediaView, { client: mockClient });
    await vi.waitFor(() => {
      expect(target.querySelectorAll('[data-testid="media-services"] tbody tr').length).toBe(7);
    });
    expect(target.textContent).toContain('Nothing is deployed');
    expect(target.textContent).toContain('jellyfin/jellyfin:10.11.11');
    expect(target.textContent).toContain('not_deployed');
    expect(target.textContent).toContain('download-staging-sample.bin');
    expect(target.textContent).toContain('throttle_pause_background_downloads');
  });

  it('states the missing plan-timestamp contract instead of rendering "generated never" (LOW-C)', async () => {
    const target = render(MediaView, { client: mockClient });
    await vi.waitFor(() => {
      expect(target.querySelectorAll('[data-testid="media-services"] tbody tr').length).toBe(7);
    });
    // ThrottlingPlanView has no timestamp field — the view says so explicitly
    // (deferred-surface notice pattern), never a fabricated "generated never".
    expect(target.textContent).toContain('No plan timestamp in the contract');
    expect(target.textContent).toContain('no generated_at field');
    expect(target.textContent).not.toContain('generated never');
  });
});

describe('RolesView (reconciled identity shape)', () => {
  it('transcribes the six roles with role_id + grant rule + 38 capability cells', async () => {
    const target = render(RolesView, { client: mockClient });
    await vi.waitFor(() => {
      expect(target.querySelectorAll('[data-testid="roles-table"] tbody tr').length).toBe(6);
    });
    expect(target.textContent).toContain('Platform Administrator');
    expect(target.textContent).toContain('Read-only Operator');
    expect(target.textContent).toContain('deny-by-default');
    // The §6 grant rule is rendered verbatim from the reconciled response.
    const rule = target.querySelector('[data-testid="grant-rule"]')?.textContent ?? '';
    expect(rule).toContain('explicit, logged and auditable');
    // The cell-by-cell transcription (Q13) renders with the grant-gated cells.
    const cells = target.querySelectorAll('[data-testid="capability-cells"] tbody tr');
    expect(cells.length).toBe(38);
    expect(target.textContent).toContain('Explicit audited permission');
    expect(target.textContent).toContain('yes — explicit audited grant');
    // Grant RECORDS are not served (deferred) — the view says so.
    expect(target.textContent).toContain('Grant');
    expect(target.textContent).toContain('not served by the read-only API yet');
    // Per-surface placeholder notes with open questions remain.
    expect(target.textContent).toContain('identity Q1/Q2');
    expect(target.textContent).toContain('grant-only');
  });
});
