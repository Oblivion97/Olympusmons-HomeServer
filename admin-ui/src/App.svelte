<script lang="ts">
  import type { OlympusAdminClient } from '../api/client';
  import { createDefaultClient } from '../api/config';
  import VolumesView from './views/VolumesView.svelte';
  import ExplorerView from './views/ExplorerView.svelte';
  import AuditView from './views/AuditView.svelte';
  import AdmissionView from './views/AdmissionView.svelte';
  import AlertsView from './views/AlertsView.svelte';
  import BackupView from './views/BackupView.svelte';
  import MediaView from './views/MediaView.svelte';
  import RolesView from './views/RolesView.svelte';

  type ViewId =
    | 'volumes'
    | 'explorer'
    | 'audit'
    | 'admission'
    | 'alerts'
    | 'backup'
    | 'media'
    | 'roles';

  const NAV: ReadonlyArray<{ id: ViewId; label: string }> = [
    { id: 'volumes', label: 'Volumes & drives' },
    { id: 'explorer', label: 'Storage Explorer' },
    { id: 'audit', label: 'Audit history' },
    { id: 'admission', label: 'Admission status' },
    { id: 'alerts', label: 'Alerts' },
    { id: 'backup', label: 'Backup status' },
    { id: 'media', label: 'Media status' },
    { id: 'roles', label: 'Roles & visibility' },
  ];

  let {
    client = createDefaultClient(import.meta.env),
  }: { client?: OlympusAdminClient } = $props();

  let active: ViewId = $state('volumes');
  const source = $derived(client.source);

  const views: Record<ViewId, typeof VolumesView> = {
    volumes: VolumesView,
    explorer: ExplorerView,
    audit: AuditView,
    admission: AdmissionView,
    alerts: AlertsView,
    backup: BackupView,
    media: MediaView,
    roles: RolesView,
  };

  const ActiveView = $derived(views[active]);
</script>

<a class="skip-link" href="#main-content">Skip to content</a>

<div class="shell">
  <header class="masthead">
    <h1>Olympus Mons — Admin Command Center</h1>
    <p class="scaffold-banner" role="note" data-testid="source-banner">
      {#if source.mode === 'http'}
        <strong>Read-only console — live control-plane data.</strong>
        {source.note}. No authentication exists yet: this is safe only on a
        trusted loopback/admin path (API caveat, reconciliation Q1).
      {:else}
        <strong>Read-only console — mock fixture data.</strong>
        {source.note}; set <code>VITE_API_MODE=http</code> (+ base URL) to
        consume the live control-plane API (README §5).
      {/if}
      No mutation is offered anywhere; destructive workflows arrive only in a
      later task with impact preview + confirmation.
    </p>
  </header>

  <div class="columns">
    <nav aria-label="Admin sections">
      <ul>
        {#each NAV as item (item.id)}
          <li>
            <button
              type="button"
              class:active={active === item.id}
              aria-current={active === item.id ? 'page' : undefined}
              onclick={() => (active = item.id)}
            >
              {item.label}
            </button>
          </li>
        {/each}
      </ul>
    </nav>

    <main id="main-content">
      <ActiveView {client} />
    </main>
  </div>
</div>

<style>
  .shell {
    max-width: 1080px;
    margin: 0 auto;
    padding: 1rem;
  }
  .masthead h1 {
    font-size: 1.35rem;
  }
  .scaffold-banner {
    background: var(--warning-bg);
    color: var(--warning-ink);
    border-radius: var(--radius);
    padding: 0.5rem 0.75rem;
    font-size: 0.9rem;
  }
  .columns {
    display: grid;
    grid-template-columns: 15rem 1fr;
    gap: 1rem;
    align-items: start;
  }
  nav ul {
    list-style: none;
    margin: 0;
    padding: 0;
    display: grid;
    gap: 0.25rem;
    position: sticky;
    top: 1rem;
  }
  nav button {
    width: 100%;
    text-align: left;
    font: inherit;
    padding: 0.45rem 0.7rem;
    border-radius: var(--radius);
    border: 1px solid var(--line);
    background: var(--panel);
    cursor: pointer;
  }
  nav button.active {
    background: var(--accent);
    color: var(--accent-ink);
    border-color: var(--accent);
  }
  main {
    background: var(--panel);
    border: 1px solid var(--line);
    border-radius: var(--radius);
    padding: 1rem;
    box-shadow: var(--shadow);
    min-height: 60vh;
  }
  @media (max-width: 720px) {
    .columns {
      grid-template-columns: 1fr;
    }
    nav ul {
      position: static;
      grid-template-columns: repeat(auto-fit, minmax(10rem, 1fr));
    }
  }
</style>
