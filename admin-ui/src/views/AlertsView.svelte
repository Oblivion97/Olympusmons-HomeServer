<script lang="ts">
  import { onMount } from 'svelte';
  import type { OlympusAdminClient } from '../../api/client';
  import type {
    NotificationListResponseView,
    NotificationSeverity,
    NotificationState,
  } from '../../api/types';
  import { NOTIFICATION_RULE_SOURCES, NOTIFICATION_SEVERITIES, NOTIFICATION_STATES } from '../../api/types';
  import { ApiProblem, isApiProblem } from '../../api/errors';
  import DisabledAction from '../lib/components/DisabledAction.svelte';
  import Notice from '../lib/components/Notice.svelte';
  import ProblemNotice from '../lib/components/ProblemNotice.svelte';
  import { formatTimestamp } from '../lib/format';

  /**
   * Notifications feed (ARCHITECTURE §12/§13 §9) — wired to the INTEGRATED
   * notifications API (SPR2-A0-05, `GET /api/v1/notifications`).
   *
   * Read-only: ack/resolve are the R2-for-runtime mutation pair (ADR-0005),
   * fail-closed by default (`503 mutations_disabled` unless the deployment
   * gate is set) — they remain visible-disabled stubs whose copy carries the
   * ADR-0005 note: mutations stay disabled until authentication exists. The
   * `mutations_disabled` code is a MUTATION-stub concern; the list fetch
   * itself never produces it.
   *
   * ADR-0005 audience rule (R7-1): every `message` is the
   * `Audience.GENERAL` rendering the package produced — sensitive
   * parameters are already `[redacted]` by the API. This view renders the
   * message VERBATIM (plain text, never interpreted) and never re-derives
   * or re-redacts content; raw `template`/`params` are not served at all.
   */
  let { client }: { client: OlympusAdminClient } = $props();

  let severityFilter: NotificationSeverity | '' = $state('');
  let sourceFilter: string = $state('');
  let stateFilter: NotificationState | '' = $state('');
  let limit: number = $state(25);
  let offset = $state(0);

  let page: NotificationListResponseView | null = $state(null);
  let problem: ApiProblem | null = $state(null);
  let loading = $state(true);
  const live = $derived(client.source.mode === 'http');

  async function load(newOffset: number): Promise<void> {
    loading = true;
    problem = null;
    offset = newOffset;
    try {
      page = await client.listNotifications({
        severity: severityFilter === '' ? undefined : severityFilter,
        source: sourceFilter === '' ? undefined : sourceFilter,
        state: stateFilter === '' ? undefined : stateFilter,
        limit,
        offset,
      });
    } catch (cause) {
      page = null;
      problem = isApiProblem(cause) ? cause : new ApiProblem('unavailable', String(cause));
    } finally {
      loading = false;
    }
  }

  /** Filter changes restart paging (offset 0). The DOM value is read
   *  explicitly (controlled selects — no bind/binding-order subtleties). */
  function onSeverityChange(event: Event): void {
    severityFilter = (event.currentTarget as HTMLSelectElement).value as NotificationSeverity | '';
    void load(0);
  }

  function onSourceChange(event: Event): void {
    sourceFilter = (event.currentTarget as HTMLSelectElement).value;
    void load(0);
  }

  function onStateChange(event: Event): void {
    stateFilter = (event.currentTarget as HTMLSelectElement).value as NotificationState | '';
    void load(0);
  }

  function onLimitChange(event: Event): void {
    limit = Number((event.currentTarget as HTMLSelectElement).value);
    void load(0);
  }

  onMount(() => void load(0));

  const severityTone: Record<string, 'ok' | 'warning' | 'critical'> = {
    info: 'ok',
    warning: 'warning',
    critical: 'critical',
  };

  const stateTone: Record<string, 'unknown' | 'notice' | 'ok'> = {
    active: 'unknown',
    acknowledged: 'notice',
    resolved: 'ok',
  };

  const MUTATION_NOTE =
    'ack/resolve are R2-for-runtime mutations (ADR-0005) — disabled until authentication exists';
</script>

<h2>Alerts</h2>

{#if live}
  <Notice tone="info" title="Live notification data">
    Rendered from <code>GET /api/v1/notifications</code>. Every message is the
    <code>Audience.GENERAL</code> rendering the API produced (ADR-0005
    audience rule, R7-1): sensitive parameters are already
    <code>[redacted]</code> server-side; this view displays them verbatim and
    never re-derives content. Ack/resolve remain disabled — R2-for-runtime
    mutations, gated fail-closed by default (ADR-0005).
  </Notice>
{:else}
  <Notice tone="info" title="Mock notifications (dev fixtures)">
    Shaped exactly like the integrated store responses
    (controlplane/models.py): 3-member severity, lifecycle states, dedup
    counts, and GENERAL-audience messages with sensitive parameters already
    <code>[redacted]</code>.
  </Notice>
{/if}

<form role="search" aria-label="Notification filters" onsubmit={(e) => e.preventDefault()}>
  <fieldset class="filters">
    <legend>Filter the feed</legend>
    <label for="notif-severity">Severity</label>
    <select
      id="notif-severity"
      data-testid="severity-filter"
      value={severityFilter}
      onchange={onSeverityChange}
    >
      <option value="">all severities</option>
      {#each NOTIFICATION_SEVERITIES as sev (sev)}
        <option value={sev}>{sev}</option>
      {/each}
    </select>
    <label for="notif-source">Source</label>
    <select
      id="notif-source"
      data-testid="source-filter"
      value={sourceFilter}
      onchange={onSourceChange}
    >
      <option value="">all sources</option>
      {#each NOTIFICATION_RULE_SOURCES as src (src)}
        <option value={src}>{src}</option>
      {/each}
    </select>
    <label for="notif-state">State</label>
    <select
      id="notif-state"
      data-testid="state-filter"
      value={stateFilter}
      onchange={onStateChange}
    >
      <option value="">all states</option>
      {#each NOTIFICATION_STATES as st (st)}
        <option value={st}>{st}</option>
      {/each}
    </select>
    <label for="notif-limit">Page size</label>
    <select
      id="notif-limit"
      data-testid="limit-filter"
      value={limit}
      onchange={onLimitChange}
    >
      <option value={10}>10</option>
      <option value={25}>25</option>
      <option value={50}>50</option>
      <option value={100}>100</option>
    </select>
  </fieldset>
</form>

{#if loading}
  <p role="status">Loading notifications…</p>
{:else if problem}
  <ProblemNotice {problem} />
{:else if page}
  <p class="paging" role="status" data-testid="paging-summary">
    Showing {page.count} of {page.total} notification{page.total === 1 ? '' : 's'} matching
    the current filters ({page.limit} per page, from item {page.offset + 1}).
  </p>
  {#if page.notifications.length === 0}
    <p class="empty" role="status" data-testid="notifications-empty">
      No notifications match the current filters. This is the honest empty
      state — not an error, not fabricated data.
    </p>
  {:else}
    <div aria-live="polite">
      <ol class="feed" data-testid="notification-feed">
        {#each page.notifications as notification (notification.id)}
          <li class={`row ${severityTone[notification.severity]}`}>
            <article data-testid="notification-row">
              <header>
                <span class={`chip ${severityTone[notification.severity]}`}>{notification.severity}</span>
                <h3>{notification.message}</h3>
                <span class="when">{formatTimestamp(notification.created_at)}</span>
              </header>
              <p class="meta">
                source: <code>{notification.source}</code> ·
                code: <code>{notification.code}</code> ·
                state: <strong data-testid="notification-state">{notification.state}</strong>
                {#if notification.count > 1}
                  · occurrences merged: <strong>{notification.count}</strong>
                {/if}
              </p>
              <p class="meta">
                updated: {formatTimestamp(notification.updated_at)}
                {#if notification.ack_by || notification.ack_at}
                  · ack by {notification.ack_by ?? 'unknown'}
                  at {formatTimestamp(notification.ack_at)}
                {/if}
              </p>
              <footer>
                {#if notification.state === 'active'}
                  <DisabledAction label="Acknowledge" testId={`ack-${notification.id}`} reason={MUTATION_NOTE} />
                  <DisabledAction label="Resolve" testId={`resolve-${notification.id}`} reason={MUTATION_NOTE} />
                {:else if notification.state === 'acknowledged'}
                  <DisabledAction label="Resolve" testId={`resolve-${notification.id}`} reason={MUTATION_NOTE} />
                {/if}
              </footer>
            </article>
          </li>
        {/each}
      </ol>
    </div>
  {/if}

  <nav class="pager" aria-label="Notification pages">
    <button
      type="button"
      data-testid="prev-page"
      disabled={page.offset === 0}
      onclick={() => void load(Math.max(0, page!.offset - page!.limit))}
    >
      ← Previous page
    </button>
    <button
      type="button"
      data-testid="next-page"
      disabled={page.offset + page.count >= page.total}
      onclick={() => void load(page!.offset + page!.limit)}
    >
      Next page →
    </button>
  </nav>
{/if}

<style>
  .filters {
    display: flex;
    flex-wrap: wrap;
    gap: 0.4rem 1rem;
    align-items: center;
    border: 1px dashed var(--line);
    border-radius: var(--radius);
    padding: 0.5rem 0.75rem;
    margin: 0.25rem 0 0.75rem;
    font-size: 0.92rem;
  }
  .filters legend {
    color: var(--muted);
    font-size: 0.85rem;
    padding: 0 0.35rem;
  }
  select {
    font: inherit;
    padding: 0.25rem 0.4rem;
    border: 1px solid var(--line);
    border-radius: var(--radius);
    background: var(--bg);
  }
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
    font-weight: 600;
    overflow-wrap: anywhere;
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
  .chip.ok { background: var(--ok-bg); color: var(--ok-ink); }
  .chip.warning { background: var(--warning-bg); color: var(--warning-ink); }
  .chip.critical { background: var(--critical-bg); color: var(--critical-ink); }
  .meta {
    margin: 0.3rem 0;
    font-size: 0.85rem;
    color: var(--muted);
  }
  footer {
    display: flex;
    flex-wrap: wrap;
    gap: 0.35rem 1rem;
    align-items: center;
    border-top: 1px dashed var(--line);
    padding-top: 0.4rem;
  }
  .paging {
    font-size: 0.88rem;
    color: var(--muted);
  }
  .empty {
    background: var(--unknown-bg, var(--panel));
    border: 1px dashed var(--line);
    border-radius: var(--radius);
    padding: 0.5rem 0.75rem;
    font-size: 0.92rem;
  }
  .pager {
    display: flex;
    gap: 0.5rem;
    margin-top: 0.75rem;
  }
  .pager button {
    font: inherit;
    padding: 0.35rem 0.8rem;
    border-radius: var(--radius);
    border: 1px solid var(--accent);
    background: var(--accent);
    color: var(--accent-ink);
    cursor: pointer;
  }
  .pager button:disabled {
    border-color: var(--line);
    background: var(--bg);
    color: var(--muted);
    cursor: not-allowed;
  }
</style>
