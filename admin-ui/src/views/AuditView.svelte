<script lang="ts">
  import { onMount } from 'svelte';
  import type { OlympusAdminClient } from '../../api/client';
  import type { AuditEvent, AuditResponse } from '../../api/types';
  import { ApiProblem, isApiProblem } from '../../api/errors';
  import Notice from '../lib/components/Notice.svelte';
  import ProblemNotice from '../lib/components/ProblemNotice.svelte';
  import { formatTimestamp } from '../lib/format';

  /**
   * Audit history (ARCHITECTURE §13 item 10 / §14) — wired to the INTEGRATED
   * `GET /api/v1/audit` (controlplane/README §2 route 6).
   *
   * LIVE-PROBE truth (SPR2-A6-07, TestClient on main):
   * - the merged feed carries EXACTLY TWO sources — `volume_registry` and
   *   `dependency_registry`; the notification store is NOT part of this
   *   surface (its feed is route 10 / the Alerts view) — the source chips
   *   below reflect that, never a fabricated third source;
   * - the `source` discriminator splits the volume reference:
   *   `volume_id` (number|null) for the volume registry, `volume_key`
   *   (string|null) for the dependency registry;
   * - `category` is FREE-FORM TEXT (reconciliation amendment) — unknown
   *   categories are displayable data, so the filter is a text input with
   *   suggestions, not a closed select; `category=''` served on the wire is
   *   an equality filter matching NOTHING (probed) — the client simply
   *   omits empty filters instead;
   * - `limit` is Query(ge=1, le=500, default 50); violations answer 400
   *   `bad_request` (validated BEFORE the handler, probed — even
   *   alongside an unknown volume_key);
   * - an unknown `volume_key` → 404 `unknown_volume` (typed degraded
   *   banner — the API refuses to guess);
   * - `truncated` + `count`/`limit` are the honest cap signal: `count`
   *   never exceeds `limit`; more events may exist;
   * - `details` is the PARSED JSON object (Q7 adopted) — rendered
   *   verbatim as data, never interpreted.
   *
   * Read-only: this view never mutates; audit POSTs do not exist.
   */
  let { client }: { client: OlympusAdminClient } = $props();

  let volumeKeyFilter = $state('');
  let categoryFilter = $state('');
  let limit = $state(50);
  let response: AuditResponse | null = $state(null);
  let problem: ApiProblem | null = $state(null);
  let loading = $state(true);
  const live = $derived(client.source.mode === 'http');

  async function load(): Promise<void> {
    loading = true;
    problem = null;
    try {
      response = await client.listAudit({
        volume_key: volumeKeyFilter === '' ? undefined : volumeKeyFilter,
        category: categoryFilter === '' ? undefined : categoryFilter,
        limit,
      });
    } catch (cause) {
      response = null;
      problem = isApiProblem(cause) ? cause : new ApiProblem('unavailable', String(cause));
    } finally {
      loading = false;
    }
  }

  /** Filter changes refetch immediately (controlled inputs — the DOM value
   *  is read explicitly, same discipline as the Alerts feed). */
  function onVolumeChange(event: Event): void {
    volumeKeyFilter = (event.currentTarget as HTMLInputElement).value.trim();
    void load();
  }

  function onCategoryChange(event: Event): void {
    categoryFilter = (event.currentTarget as HTMLInputElement).value.trim();
    void load();
  }

  function onLimitChange(event: Event): void {
    limit = Number((event.currentTarget as HTMLSelectElement).value);
    void load();
  }

  function onSubmit(event: SubmitEvent): void {
    event.preventDefault();
    void load();
  }

  onMount(() => void load());

  /** Known categories observed in the published registries — SUGGESTIONS
   *  only (the column is free-form TEXT; unknown values stay valid). */
  const CATEGORY_SUGGESTIONS = ['discovery', 'lifecycle', 'allocation', 'custom', 'eject', 'dependency', 'inventory'] as const;

  const sourceTone: Record<string, 'volume' | 'dependency'> = {
    volume_registry: 'volume',
    dependency_registry: 'dependency',
  };

  /** The source discriminator splits the volume reference (probed):
   *  volume_registry → volume_id (int), dependency_registry → volume_key
   *  (string); null is the honest registry-level event (no reference). */
  function detailsLabel(event: AuditEvent): string {
    if (event.source === 'volume_registry') {
      return event.volume_id === null
        ? 'no volume reference (registry-level event)'
        : `volume_id ${event.volume_id}`;
    }
    return event.volume_key === null
      ? 'no volume reference (registry-level event)'
      : `volume_key ${event.volume_key}`;
  }
</script>

<h2>Audit history</h2>

{#if live}
  <Notice tone="info" title="Live audit feed">
    Rendered from <code>GET /api/v1/audit</code> — events merged
    newest-first from BOTH registries (volume + dependency). The merged
    feed carries no notification-store events (that surface is the Alerts
    view). Unknown <code>category</code> values are displayable data, not
    errors (free-form TEXT in both DDLs — reconciliation amendment);
    <code>details</code> renders the parsed JSON the registries store (Q7).
  </Notice>
{:else}
  <Notice tone="info" title="Mock audit fixtures (dev default)">
    Shaped exactly like the integrated API (controlplane/models.py
    <code>AuditResponse</code>): two-source union, merged newest-first,
    <code>count</code>/<code>limit</code>/<code>truncated</code>,
    free-form categories and parsed <code>details</code>.
  </Notice>
{/if}

<form role="search" aria-label="Audit filters" onsubmit={onSubmit}>
  <fieldset class="filters">
    <legend>Filter the merged feed</legend>
    <label for="audit-volume">Volume key</label>
    <input
      id="audit-volume"
      type="text"
      data-testid="audit-volume-filter"
      placeholder="e.g. fs:3f2a9c1d5e7b4062 (blank = all volumes)"
      value={volumeKeyFilter}
      onchange={onVolumeChange}
    />
    <label for="audit-category">Category</label>
    <input
      id="audit-category"
      type="text"
      data-testid="audit-category-filter"
      list="audit-category-options"
      placeholder="free-form (unknown categories stay valid)"
      value={categoryFilter}
      onchange={onCategoryChange}
    />
    <datalist id="audit-category-options">
      {#each CATEGORY_SUGGESTIONS as cat (cat)}
        <option value={cat}></option>
      {/each}
    </datalist>
    <label for="audit-limit">Limit</label>
    <select id="audit-limit" data-testid="audit-limit" value={limit} onchange={onLimitChange}>
      <option value={25}>25</option>
      <option value={50}>50 (API default)</option>
      <option value={100}>100</option>
      <option value={500}>500 (API max)</option>
    </select>
    <button type="submit">Refresh</button>
  </fieldset>
</form>

{#if loading}
  <p role="status">Loading audit events…</p>
{:else if problem}
  <ProblemNotice {problem} />
{:else if response}
  <p class="summary" role="status" data-testid="audit-summary">
    {response.count} event{response.count === 1 ? '' : 's'} shown · limit
    {response.limit} · merged from the volume-registry + dependency-registry
    audit tables, newest-first · feed generated {formatTimestamp(response.generated_at)}.
  </p>
  {#if response.truncated}
    <p class="truncated" role="note" data-testid="audit-truncated">
      <strong>Truncated:</strong> more events existed than the limit
      ({response.limit}) allows — the API says so explicitly rather than
      silently cutting the list. Raise the limit (max 500) or narrow the
      filters.
    </p>
  {/if}
  {#if response.events.length === 0}
    <p class="empty" role="status" data-testid="audit-empty">
      No audit events match the current filters. This is the honest empty
      state — not an error, not fabricated data. (An equality filter on a
      category nobody has written yet returns exactly this.)
    </p>
  {:else}
    <table data-testid="audit-table">
      <caption class="sr-only">
        Merged audit events (both registries), newest-first, capped at {response.limit}
      </caption>
      <thead>
        <tr>
          <th scope="col">When (UTC)</th>
          <th scope="col">Source</th>
          <th scope="col">Volume ref</th>
          <th scope="col">Actor</th>
          <th scope="col">Category</th>
          <th scope="col">Event</th>
          <th scope="col">Details (parsed JSON, Q7)</th>
        </tr>
      </thead>
      <tbody>
        {#each response.events as event (event.source + ':' + event.id)}
          <tr data-testid="audit-row">
            <td>{formatTimestamp(event.occurred_at)}</td>
            <td>
              <span class={`chip ${sourceTone[event.source] ?? 'volume'}`} data-testid="audit-source">
                {event.source}
              </span>
            </td>
            <td><code>{detailsLabel(event)}</code></td>
            <td>{event.actor}</td>
            <td><code>{event.category}</code></td>
            <td>{event.event}</td>
            <td>
              <details>
                <summary>{Object.keys(event.details).length} key{Object.keys(event.details).length === 1 ? '' : 's'}</summary>
                <pre data-testid="audit-details-json">{JSON.stringify(event.details, null, 2)}</pre>
              </details>
            </td>
          </tr>
        {/each}
      </tbody>
    </table>
  {/if}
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
  input,
  select {
    font: inherit;
    padding: 0.25rem 0.4rem;
    border: 1px solid var(--line);
    border-radius: var(--radius);
    background: var(--bg);
  }
  input {
    min-width: 14rem;
  }
  button {
    font: inherit;
    padding: 0.3rem 0.8rem;
    border-radius: var(--radius);
    border: 1px solid var(--accent);
    background: var(--accent);
    color: var(--accent-ink);
    cursor: pointer;
  }
  .summary,
  .truncated,
  .empty {
    font-size: 0.88rem;
    color: var(--muted);
  }
  .truncated {
    background: var(--warning-bg);
    color: var(--warning-ink);
    border-radius: var(--radius);
    padding: 0.4rem 0.6rem;
  }
  .empty {
    background: var(--unknown-bg, var(--panel));
    border: 1px dashed var(--line);
    border-radius: var(--radius);
    padding: 0.5rem 0.75rem;
  }
  table {
    width: 100%;
    border-collapse: collapse;
    font-size: 0.85rem;
    margin: 0.4rem 0;
  }
  caption {
    text-align: left;
    color: var(--muted);
    padding-bottom: 0.3rem;
  }
  th,
  td {
    text-align: left;
    border-bottom: 1px solid var(--line);
    padding: 0.35rem 0.45rem;
    vertical-align: top;
  }
  .chip {
    display: inline-block;
    padding: 0.05rem 0.5rem;
    border-radius: 999px;
    font-size: 0.8rem;
    font-weight: 600;
    white-space: nowrap;
  }
  .chip.volume {
    background: var(--notice-bg);
    color: var(--notice-ink);
  }
  .chip.dependency {
    background: var(--ok-bg);
    color: var(--ok-ink);
  }
  pre {
    margin: 0.2rem 0 0;
    font-size: 0.8rem;
    overflow-wrap: anywhere;
    white-space: pre-wrap;
  }
</style>
