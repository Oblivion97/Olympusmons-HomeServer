/**
 * View render smoke tests (SPR1-A6-01) — every view mounted with the mock
 * adapter client. Uses Svelte 5's `mount`/`unmount` API directly (no extra
 * testing-library dependency) with vitest's jsdom environment.
 */

import { afterEach, describe, expect, it, vi } from 'vitest';
import { flushSync, mount, unmount, type Component } from 'svelte';
import App from '../../src/App.svelte';
import VolumesView from '../../src/views/VolumesView.svelte';
import ExplorerView from '../../src/views/ExplorerView.svelte';
import AdmissionView from '../../src/views/AdmissionView.svelte';
import AlertsView from '../../src/views/AlertsView.svelte';
import BackupView from '../../src/views/BackupView.svelte';
import MediaView from '../../src/views/MediaView.svelte';
import RolesView from '../../src/views/RolesView.svelte';
import { createClient } from '../../api/client';
import { MockAdapter } from '../../api/adapters/mock';

const client = createClient(new MockAdapter());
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

describe('App shell', () => {
  it('renders the read-only banner, nav and the volumes view by default', async () => {
    const target = render(App, { client });
    expect(target.querySelector('.scaffold-banner')?.textContent).toContain('Read-only scaffold');
    const navButtons = target.querySelectorAll('nav button');
    expect(navButtons.length).toBe(7);
    await vi.waitFor(() => {
      expect(target.querySelector('[data-testid="volume-card"]')).not.toBeNull();
    });
  });

  it('switches sections via the nav (keyboard-operable buttons)', async () => {
    const target = render(App, { client });
    const navButtons = target.querySelectorAll<HTMLElement>('nav button');
    const alertsButton = [...navButtons].find((b) => b.textContent?.includes('Alerts'));
    expect(alertsButton).toBeDefined();
    alertsButton?.click();
    flushSync();
    await vi.waitFor(() => {
      expect(target.querySelector('[data-testid="alert-feed"]')).not.toBeNull();
    });
    const current = [...target.querySelectorAll('nav button')].find((b) =>
      b.getAttribute('aria-current') === 'page',
    );
    expect(current?.textContent).toContain('Alerts');
  });
});

describe('VolumesView', () => {
  it('renders all mock volumes with contract states, capacity and thresholds', async () => {
    const target = render(VolumesView, { client });
    await vi.waitFor(() => {
      expect(target.querySelectorAll('[data-testid="volume-card"]').length).toBe(6);
    });
    expect(target.textContent).toContain('Media Drive Alpha');
    expect(target.textContent).toContain('Archive Drive Charlie');
    // Threshold levels derived from the §7.4 defaults in the fixtures.
    const levels = [...target.querySelectorAll('[data-testid="threshold-level"]')].map(
      (el) => el.textContent,
    );
    expect(levels).toContain('warning');   // Alpha ~82 %
    expect(levels).toContain('protection'); // Bravo ~91 %
    // State chips show only registry states.
    expect(target.textContent).toContain('eject pending');
    expect(target.textContent).toContain('unavailable');
    // The state machine legend renders the nine legal transitions.
    expect(target.textContent).toContain('complete_eject_deregister');
  });

  it('keeps mutations visible but disabled with the scaffold reason', async () => {
    const target = render(VolumesView, { client });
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

  it('shows the write-guard refusal for the unavailable volume', async () => {
    const target = render(VolumesView, { client });
    await vi.waitFor(() => {
      expect(target.querySelectorAll('[data-testid="volume-card"]').length).toBe(6);
    });
    expect(target.textContent).toContain('mount_absent');
    expect(target.textContent).toContain('never fall back to the root filesystem');
  });

  it('renders audit events with contract categories', async () => {
    const target = render(VolumesView, { client });
    await vi.waitFor(() => {
      expect(target.querySelectorAll('[data-testid="volume-card"]').length).toBe(6);
    });
    const details = [...target.querySelectorAll('details')];
    expect(details.length).toBeGreaterThan(0);
    const summaryText = details.map((d) => d.textContent).join(' ');
    expect(summaryText).toContain('Audit trail');
    expect(summaryText).toContain('request_eject');
    expect(summaryText).toContain('set_allocation');
  });
});

describe('ExplorerView', () => {
  it('answers the §7.6 question file → physical drive after a search', async () => {
    const target = render(ExplorerView, { client });
    const input = target.querySelector<HTMLInputElement>('#explorer-query');
    expect(input).not.toBeNull();
    input!.value = 'movie-sample';
    input!.dispatchEvent(new Event('input', { bubbles: true }));
    const form = target.querySelector('form[role="search"]')!;
    form.dispatchEvent(new SubmitEvent('submit', { bubbles: true, cancelable: true }));
    await vi.waitFor(() => {
      expect(target.querySelector('[data-testid="explorer-results"]')).not.toBeNull();
    });
    const table = target.querySelector('[data-testid="explorer-results"]');
    expect(table?.textContent).toContain('movie-sample-1080p.mkv');
    expect(table?.textContent).toContain('Media Drive Alpha');
    expect(table?.textContent).toContain('3f2a9c1d-5e7b-4062-9d1e-7a55c0de1111');
    // §7.6 honesty note present.
    expect(target.textContent).toContain('never proves location');
  });

  it('shows the unknown inventory coverage state, not a fake current state', async () => {
    const target = render(ExplorerView, { client });
    const input = target.querySelector<HTMLInputElement>('#explorer-query')!;
    input.value = 'photo-batch';
    input.dispatchEvent(new Event('input', { bubbles: true }));
    target
      .querySelector('form[role="search"]')!
      .dispatchEvent(new SubmitEvent('submit', { bubbles: true, cancelable: true }));
    await vi.waitFor(() => {
      expect(target.querySelector('.coverage')).not.toBeNull();
    });
    expect(target.querySelector('.coverage')?.textContent).toContain('unknown');
  });
});

describe('AdmissionView', () => {
  it('renders outcomes, reasons, §9.2 actions and the benchmark gate', async () => {
    const target = render(AdmissionView, { client });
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
    const target = render(AdmissionView, { client });
    await vi.waitFor(() => {
      expect(target.querySelectorAll('[data-testid="admission-decision"]').length).toBe(2);
    });
    expect(target.textContent).toContain('Snapshot is incomplete');
  });
});

describe('AlertsView', () => {
  it('renders the feed with severities and disabled acknowledgement', async () => {
    const target = render(AlertsView, { client });
    await vi.waitFor(() => {
      expect(target.querySelectorAll('[data-testid="alert-feed"] li').length).toBe(4);
    });
    expect(target.textContent).toContain('Ejection blocked');
    expect(target.textContent).toContain('unacknowledged');
    const ackButtons = [...target.querySelectorAll('button[disabled]')];
    expect(ackButtons.length).toBe(4);
    expect(target.textContent).toContain('Not available in scaffold');
    // aria-live region for new alerts.
    expect(target.querySelector('[aria-live="polite"]')).not.toBeNull();
  });
});

describe('BackupView', () => {
  it('renders users, quota bars, versioning defaults and retention attribution', async () => {
    const target = render(BackupView, { client });
    await vi.waitFor(() => {
      expect(target.querySelectorAll('[data-testid="backup-user"]').length).toBe(2);
    });
    expect(target.textContent).toContain('backup-user-1');
    expect(target.textContent).toContain('backup-user-2');
    expect(target.textContent).toContain('keep forever (fail-closed default)');
    expect(target.textContent).toContain('not opted in (deletion-safe default)');
    expect(target.textContent).toContain('platform-administrator');
    expect(target.textContent).toContain('R3');
    // Stale state shown, not hidden.
    const states = [...target.querySelectorAll('[data-testid="backup-state"]')].map(
      (el) => el.textContent,
    );
    expect(states).toEqual(['fresh', 'stale']);
  });
});

describe('MediaView', () => {
  it('shows the seven authored services as not_deployed (Pi-gated honesty)', async () => {
    const target = render(MediaView, { client });
    await vi.waitFor(() => {
      expect(target.querySelectorAll('[data-testid="media-services"] tbody tr').length).toBe(7);
    });
    expect(target.textContent).toContain('Nothing is deployed');
    expect(target.textContent).toContain('jellyfin/jellyfin:10.11.11');
    expect(target.textContent).toContain('not_deployed');
    expect(target.textContent).toContain('download-staging-sample.bin');
    expect(target.textContent).toContain('throttle_pause_background_downloads');
  });
});

describe('RolesView', () => {
  it('transcribes the six roles and flags grant-gated capabilities', async () => {
    const target = render(RolesView, { client });
    await vi.waitFor(() => {
      expect(target.querySelectorAll('[data-testid="roles-table"] tbody tr').length).toBe(6);
    });
    expect(target.textContent).toContain('Platform Administrator');
    expect(target.textContent).toContain('Read-only Operator');
    expect(target.textContent).toContain('no role');
    expect(target.textContent).toContain('revoked — inert');
    // Per-surface placeholder notes with open questions.
    expect(target.textContent).toContain('identity Q1/Q2');
    expect(target.textContent).toContain('grant-only');
  });
});
