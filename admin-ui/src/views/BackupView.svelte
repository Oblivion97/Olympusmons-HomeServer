<script lang="ts">
  import { onMount } from 'svelte';
  import type { OlympusAdminClient } from '../../api/client';
  import type { BackupStatusListResponse } from '../../api/types';
  import { ApiProblem, isApiProblem } from '../../api/errors';
  import CapacityBar from '../lib/components/CapacityBar.svelte';
  import DisabledAction from '../lib/components/DisabledAction.svelte';
  import Notice from '../lib/components/Notice.svelte';
  import ProblemNotice from '../lib/components/ProblemNotice.svelte';
  import { formatBytes, formatTimestamp } from '../lib/format';

  /**
   * Backup status stub (ARCHITECTURE §13 §7; backup/policy.py contracts).
   * Read-only: quotas, folder versioning, retention attribution, staleness.
   * Pruning is R3 (owner-gated) — never offered here, not even as a stub.
   * RECONCILED: `/api/v1/backup/users` is DEFERRED server-side (needs
   * Syncthing telemetry + a policy store — controlplane/README.md §4); the
   * live API answers 404 and the degraded banner renders.
   */
  let { client }: { client: OlympusAdminClient } = $props();

  let status: BackupStatusListResponse | null = $state(null);
  let problem: ApiProblem | null = $state(null);
  let loading = $state(true);
  const live = $derived(client.source.mode === 'http');

  onMount(async () => {
    try {
      status = await client.listBackupStatus();
    } catch (cause) {
      problem = isApiProblem(cause) ? cause : new ApiProblem('unavailable', String(cause));
    } finally {
      loading = false;
    }
  });

  function versioningSummary(type: string, cleanout: number, maxAge: number): string {
    if (type === '') return 'versioning disabled (refused for backup folders)';
    const keepForever = cleanout === 0 && maxAge === 0;
    return `${type}${keepForever ? ' — keep forever (fail-closed default)' : ''}`;
  }

  const stateTone: Record<string, 'ok' | 'warning' | 'unknown'> = {
    fresh: 'ok',
    stale: 'warning',
    unknown: 'unknown',
  };
</script>

<h2>Backup status</h2>

{#if live}
  <Notice tone="warning" title="Surface deferred (live API)">
    <code>/api/v1/backup/users</code> is deferred server-side: it needs
    Syncthing telemetry (Pi-gated) and a policy store
    (controlplane/README.md §4) — a live request answers
    <code>404 not_found</code> and the degraded banner below is the expected
    honest state. Seeing fixture data instead means the client is NOT in http
    mode.
  </Notice>
{:else}
  <Notice tone="info" title="Status stub (dev fixtures)">
    Per-folder sync state, staleness and quota usage mirror backup/README.md
    §7–§8 (policy model + stale-detection plan). No live Syncthing data —
    nothing is deployed yet (Pi-gated).
  </Notice>
{/if}

{#if loading}
  <p role="status">Loading backup status…</p>
{:else if problem}
  <ProblemNotice {problem} />
{:else if status}

  {#if status.retention}
    <section aria-labelledby="retention-heading">
      <h3 id="retention-heading">Retention policy (approved — display only)</h3>
      <dl class="retention">
        <dt>Approved by</dt><dd>{status.retention.approved_by}</dd>
        <dt>Approved at</dt><dd>{formatTimestamp(status.retention.approved_at)}</dd>
        <dt>Keep last versions</dt><dd>{status.retention.keep_last_versions} (newest versions are structurally unprunable)</dd>
        <dt>Max age (days)</dt><dd>{status.retention.max_age_days ?? 'no limit'}</dd>
        <dt>Reason</dt><dd>{status.retention.reason}</dd>
      </dl>
      <DisabledAction
        label="Retention actions"
        reason="planned prune actions execute only as owner-gated R3 steps with user-visible reporting"
      />
    </section>
  {:else}
    <Notice tone="warning" title="No retention policy on record">
      No retention policy ⇒ no prune action is representable (backup/policy.py
      fail-closed rule). Nothing is pruned; this is displayed, not hidden.
    </Notice>
  {/if}

  <section aria-labelledby="users-heading">
    <h3 id="users-heading">Per-user backup status</h3>
    <div class="cards">
      {#each status.users as user (user.username)}
        <article class="card" data-testid="backup-user">
          <header>
            <h4>{user.username}</h4>
            <span class={`chip ${stateTone[user.state]}`} data-testid="backup-state">{user.state}</span>
          </header>
          <CapacityBar
            label="Quota usage"
            usedBytes={user.used_bytes}
            capacityBytes={user.quota_bytes}
            level={null}
          />
          <p class="muted">
            Last successful sync: {formatTimestamp(user.last_sync_at)} ·
            {user.folders.length} folder{user.folders.length === 1 ? '' : 's'}
          </p>
          <ul class="folders">
            {#each user.folders as folder (folder.name)}
              <li>
                <strong>{folder.name}</strong> ({folder.device_class})
                — server folder: <code>{folder.server_folder_type}</code>;
                versioning: {versioningSummary(folder.versioning.versioning_type, folder.versioning.cleanout_days, folder.versioning.max_age_days)};
                bidirectional deletion: {folder.bidirectional_deletion_opt_in ? 'opted in' : 'not opted in (deletion-safe default)'}
              </li>
            {/each}
          </ul>
          <footer>
            <DisabledAction
              label="Edit quota"
              reason="quota/retention changes are the Backup Administrator's mutation (later task)"
            />
          </footer>
        </article>
      {/each}
    </div>
  </section>

  <Notice tone="info" title="Restore guidance (read-only)">
    Users restore their own files from their share's <code>.stversions</code>
    (capability <code>restore_own_files</code>); delegated admin recovery requires
    an explicit audited grant — never blanket admin consent (backup/README.md §6).
  </Notice>
{/if}

<style>
  .retention {
    display: grid;
    grid-template-columns: max-content 1fr;
    gap: 0.15rem 1rem;
    font-size: 0.92rem;
    margin: 0.4rem 0 0.6rem;
  }
  .retention dt {
    color: var(--muted);
  }
  .retention dd {
    margin: 0;
  }
  .cards {
    display: grid;
    gap: 1rem;
  }
  .card {
    border: 1px solid var(--line);
    border-radius: var(--radius);
    padding: 0.75rem 1rem;
  }
  header {
    display: flex;
    justify-content: space-between;
    align-items: center;
    gap: 0.5rem;
  }
  h4 {
    margin: 0;
  }
  .chip {
    display: inline-block;
    padding: 0.05rem 0.5rem;
    border-radius: 999px;
    font-size: 0.8rem;
    font-weight: 600;
  }
  .chip.ok { background: var(--ok-bg); color: var(--ok-ink); }
  .chip.warning { background: var(--warning-bg); color: var(--warning-ink); }
  .chip.unknown { background: var(--unknown-bg); color: var(--unknown-ink); }
  .muted {
    color: var(--muted);
    font-size: 0.88rem;
  }
  .folders {
    margin: 0.4rem 0;
    padding-left: 1.1rem;
    font-size: 0.9rem;
  }
  footer {
    border-top: 1px dashed var(--line);
    padding-top: 0.5rem;
  }
</style>
