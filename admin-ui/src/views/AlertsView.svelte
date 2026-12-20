<script lang="ts">
  import { onMount } from 'svelte';
  import type { OlympusAdminClient } from '../../api/client';
  import type { AlertListResponse, AlertRecordView } from '../../api/types';
  import { ApiProblem, isApiProblem } from '../../api/errors';
  import DisabledAction from '../lib/components/DisabledAction.svelte';
  import Notice from '../lib/components/Notice.svelte';
  import ProblemNotice from '../lib/components/ProblemNotice.svelte';
  import { formatTimestamp } from '../lib/format';

  /**
   * Alerts feed (ARCHITECTURE §12, §13 §9). Read-only; acknowledgement is a
   * mutation and arrives with the real notification-center contract.
   * RECONCILED: no notification-center contract/store exists yet
   * (controlplane/README.md §4, Q8) — the envelope is a mock-only assumption;
   * the live API answers 404 and the degraded banner renders.
   */
  let { client }: { client: OlympusAdminClient } = $props();

  let alerts: AlertRecordView[] | null = $state(null);
  let problem: ApiProblem | null = $state(null);
  let loading = $state(true);
  const live = $derived(client.source.mode === 'http');

  onMount(async () => {
    try {
      const response: AlertListResponse = await client.listAlerts();
      alerts = response.alerts;
    } catch (cause) {
      problem = isApiProblem(cause) ? cause : new ApiProblem('unavailable', String(cause));
    } finally {
      loading = false;
    }
  });

  const tone: Record<string, 'info' | 'notice' | 'warning' | 'critical'> = {
    info: 'info',
    notice: 'notice',
    warning: 'warning',
    critical: 'critical',
  };
</script>

<h2>Alerts</h2>

{#if live}
  <Notice tone="warning" title="Surface deferred (live API)">
    This surface is <strong>deferred server-side</strong>: no
    notification-center contract or store exists yet (Q8,
    controlplane/README.md §4) — a live request answers
    <code>404 not_found</code> and the degraded banner below is the expected
    honest state. Seeing fixture data instead means the client is NOT in http
    mode.
  </Notice>
{:else}
  <Notice tone="info" title="Mock feed (dev fixtures)">
    Notification-center envelope is an assumption (CONTRACT.md §5 Q8),
    deferred server-side. Messages mirror the §12 notification list
    semantics.
  </Notice>
{/if}

{#if loading}
  <p role="status">Loading alerts…</p>
{:else if problem}
  <ProblemNotice {problem} />
{:else if alerts}

  <div aria-live="polite">
    <ol class="feed" data-testid="alert-feed">
      {#each alerts as alert (alert.id)}
        <li class={`row ${tone[alert.severity]}`}>
          <article>
            <header>
              <span class={`chip ${tone[alert.severity]}`}>{alert.severity}</span>
              <h3>{alert.subject}</h3>
              <span class="when">{formatTimestamp(alert.occurred_at)}</span>
            </header>
            <p>{alert.message}</p>
            <footer>
              <span class="meta">category: <code>{alert.category}</code></span>
              {#if alert.references_volume_key}
                <span class="meta">volume: <code>{alert.references_volume_key}</code></span>
              {/if}
              <span class="meta">status: {alert.acknowledged ? 'acknowledged' : 'unacknowledged'}</span>
              <DisabledAction
                label="Acknowledge"
                testId="ack-{alert.id}"
                reason="acknowledgement is a mutation (later task)"
              />
            </footer>
          </article>
        </li>
      {/each}
    </ol>
  </div>
{/if}

<style>
  .feed {
    list-style: none;
    margin: 0;
    padding: 0;
    display: grid;
    gap: 0.75rem;
  }
  .row article {
    border: 1px solid var(--line);
    border-left-width: 5px;
    border-radius: var(--radius);
    padding: 0.6rem 0.9rem;
    background: var(--panel);
  }
  .row.info article { border-left-color: #4d68a8; }
  .row.notice article { border-left-color: #2b3a55; }
  .row.warning article { border-left-color: #b57e10; }
  .row.critical article { border-left-color: #c0392b; }
  header {
    display: flex;
    align-items: baseline;
    gap: 0.6rem;
    flex-wrap: wrap;
  }
  h3 {
    margin: 0;
    font-size: 1rem;
  }
  .when {
    color: var(--muted);
    font-size: 0.82rem;
  }
  .chip {
    display: inline-block;
    padding: 0.05rem 0.5rem;
    border-radius: 999px;
    font-size: 0.8rem;
    font-weight: 600;
  }
  .chip.info { background: var(--notice-bg); color: var(--notice-ink); }
  .chip.notice { background: var(--accentchip-bg); color: var(--accentchip-ink); }
  .chip.warning { background: var(--warning-bg); color: var(--warning-ink); }
  .chip.critical { background: var(--critical-bg); color: var(--critical-ink); }
  .row p {
    margin: 0.3rem 0;
  }
  footer {
    display: flex;
    flex-wrap: wrap;
    gap: 0.35rem 1rem;
    align-items: center;
    border-top: 1px dashed var(--line);
    padding-top: 0.4rem;
  }
  .meta {
    font-size: 0.82rem;
    color: var(--muted);
  }
</style>
