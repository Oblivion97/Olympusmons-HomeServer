<script lang="ts">
  import type { OlympusAdminClient } from '../../api/client';
  import type { FileSearchResponse } from '../../api/types';
  import { ApiProblem, isApiProblem } from '../../api/errors';
  import Notice from '../lib/components/Notice.svelte';
  import ProblemNotice from '../lib/components/ProblemNotice.svelte';
  import { formatBytes, formatTimestamp } from '../lib/format';

  /**
   * Storage Explorer placeholder (ARCHITECTURE §7.6, §7.7).
   * Search-by-file → drive lookup against contract-shaped mock inventory.
   * §7.6: physical location is answered by volume identity, never by path.
   * RECONCILED: `/api/v1/explorer/search` is DEFERRED server-side (the
   * §7.6/§7.7 file-inventory indexer does not exist yet — controlplane
   * README §4); the mock serves fixtures, the live API answers 404 and this
   * view renders the typed degraded banner.
   */
  let { client }: { client: OlympusAdminClient } = $props();

  let query = $state('');
  let result: FileSearchResponse | null = $state(null);
  let problem: ApiProblem | null = $state(null);
  let searching = $state(false);
  const live = $derived(client.source.mode === 'http');

  async function onsubmit(event: SubmitEvent): Promise<void> {
    event.preventDefault();
    searching = true;
    problem = null;
    try {
      result = await client.searchFiles(query);
    } catch (cause) {
      problem = isApiProblem(cause) ? cause : new ApiProblem('unavailable', String(cause));
    } finally {
      searching = false;
    }
  }
</script>

<h2>Storage Explorer</h2>

<Notice tone="info" title={live ? 'Surface deferred (live API)' : 'Placeholder (dev fixtures)'}>
  {#if live}
    This surface is <strong>deferred server-side</strong>: the §7.6/§7.7
    file-inventory indexer does not exist yet (controlplane/README.md §4), so
    a live search answers <code>404 not_found</code> and the degraded banner
    below is the expected honest state.
  {:else}
    Searches run against mock fixtures seeded from the §7.6 field list — the
    real indexed file inventory is a later storage task (storage/README.md
    §10). Until it exists, coverage state is shown as <code>unknown</code>.
  {/if}
</Notice>

<form role="search" onsubmit={onsubmit}>
  <label for="explorer-query">Find a file, movie, series, folder, owner or drive</label>
  <div class="row">
    <input
      id="explorer-query"
      type="search"
      bind:value={query}
      placeholder="e.g. movie-sample, backup-user-1, Media Drive Alpha"
    />
    <button type="submit" disabled={searching}>{searching ? 'Searching…' : 'Search'}</button>
  </div>
</form>

{#if problem}
  <ProblemNotice {problem} />
{/if}

{#if result}
  <p class="coverage" role="status">
    Inventory coverage:
    <strong>{result.coverage.state}</strong>
    — last scan {formatTimestamp(result.coverage.last_scan_at)},
    last reconciled {formatTimestamp(result.coverage.last_reconciled_at)}.
  </p>

  {#if result.matches.length === 0}
    <p>No matches for “{result.query}” in the mock inventory.</p>
  {:else}
    <table data-testid="explorer-results">
      <caption>
        {result.matches.length} match{result.matches.length === 1 ? '' : 'es'} — file → physical drive (§7.6)
      </caption>
      <thead>
        <tr>
          <th scope="col">File</th>
          <th scope="col">Path</th>
          <th scope="col">Physical drive</th>
          <th scope="col">Volume identity</th>
          <th scope="col">Mount</th>
          <th scope="col">Ownership</th>
          <th scope="col">Size</th>
          <th scope="col">Active refs</th>
          <th scope="col">Verified</th>
        </tr>
      </thead>
      <tbody>
        {#each result.matches as file (file.path)}
          <tr>
            <th scope="row">{file.display_name}</th>
            <td><code>{file.path}</code></td>
            <td>
              {file.drive_friendly_name ?? 'unknown'}
              <span class="muted">({file.volume_key})</span>
            </td>
            <td>
              <span class="muted">fs:</span> <code>{file.fs_uuid ?? 'unknown'}</code><br />
              <span class="muted">part:</span> <code>{file.partition_uuid ?? 'unknown'}</code>
            </td>
            <td><code>{file.mount_point ?? 'unknown'}</code></td>
            <td>
              {file.ownership.application ?? '—'}
              {#if file.ownership.user}<br /><span class="muted">user: {file.ownership.user}</span>{/if}
            </td>
            <td>{formatBytes(file.size_bytes)}</td>
            <td>{file.active_references.reads}R / {file.active_references.writes}W</td>
            <td>{formatTimestamp(file.last_verified_at)}</td>
          </tr>
        {/each}
      </tbody>
    </table>
    <p class="muted">
      A path alone never proves location: if a different disk were mounted at the
      same mount point, the identity columns above are what would have changed (§7.6).
    </p>
  {/if}
{/if}

<style>
  .row {
    display: flex;
    gap: 0.5rem;
    margin-top: 0.3rem;
  }
  input {
    flex: 1;
    font: inherit;
    padding: 0.45rem 0.6rem;
    border: 1px solid var(--line);
    border-radius: var(--radius);
  }
  button {
    font: inherit;
    padding: 0.45rem 1rem;
    border-radius: var(--radius);
    border: 1px solid var(--accent);
    background: var(--accent);
    color: var(--accent-ink);
    cursor: pointer;
  }
  .coverage {
    background: var(--notice-bg);
    color: var(--notice-ink);
    border-radius: var(--radius);
    padding: 0.4rem 0.7rem;
    font-size: 0.9rem;
  }
  table {
    width: 100%;
    border-collapse: collapse;
    font-size: 0.85rem;
    margin-top: 0.5rem;
  }
  caption {
    text-align: left;
    color: var(--muted);
    padding-bottom: 0.3rem;
  }
  th, td {
    text-align: left;
    border-bottom: 1px solid var(--line);
    padding: 0.35rem 0.45rem;
    vertical-align: top;
  }
  .muted {
    color: var(--muted);
    font-size: 0.85em;
  }
</style>
