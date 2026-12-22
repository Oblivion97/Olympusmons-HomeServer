<script lang="ts">
  import { onMount } from 'svelte';
  import type { OlympusAdminClient } from '../../api/client';
  import type {
    ExplorerSearchResponseView,
    ExplorerVolumeFilesResponseView,
    ExplorerReconciliationListResponseView,
  } from '../../api/types';
  import { ApiProblem, isApiProblem } from '../../api/errors';
  import Notice from '../lib/components/Notice.svelte';
  import ProblemNotice from '../lib/components/ProblemNotice.svelte';
  import { formatBytes, formatTimestamp } from '../lib/format';

  /**
   * Storage Explorer (ARCHITECTURE §7.6, §7.7) — wired to the SPR2-A0-06
   * explorer contract (contract-first; storage/README.md §11 semantics).
   *
   * THE §7.6 GATE: a wrong answer is worse than an honest unknown. The
   * identity verdicts `identity_mismatch` and `identity_unknown` are
   * rendered as FIRST-CLASS result states with explanatory copy — the view
   * never names a guessed drive, and only `verdict: ok` (expected-identity
   * verification PASSED: volume key + fs UUID evidence) displays a physical
   * volume. Contested/mismatched diagnostics render verbatim with every
   * claimant named (§11: the lookup never guesses; remediation is an
   * explicit remove_volume, which is a mutation and stays disabled here).
   */
  let { client }: { client: OlympusAdminClient } = $props();

  let pathQuery = $state('');
  let result: ExplorerSearchResponseView | null = $state(null);
  let volumeFiles: ExplorerVolumeFilesResponseView | null = $state(null);
  let reconciliation: ExplorerReconciliationListResponseView | null = $state(null);
  let problem: ApiProblem | null = $state(null);
  let searching = $state(false);
  let browseLoading = $state(true);
  const live = $derived(client.source.mode === 'http');

  onMount(async () => {
    // §7.7 side panels: per-volume inventory + reconciliation summary.
    // Fail-closed: a failure here renders its own degraded banner and the
    // search stays usable.
    try {
      reconciliation = await client.listReconciliation();
      if (reconciliation.volumes.length > 0) {
        volumeFiles = await client.listVolumeFiles(reconciliation.volumes[0]!.volume_key);
      }
    } catch (cause) {
      problem = isApiProblem(cause) ? cause : new ApiProblem('unavailable', String(cause));
    } finally {
      browseLoading = false;
    }
  });

  async function onsubmit(event: SubmitEvent): Promise<void> {
    event.preventDefault();
    searching = true;
    problem = null;
    try {
      result = await client.locateFile(pathQuery);
    } catch (cause) {
      result = null;
      problem = isApiProblem(cause) ? cause : new ApiProblem('unavailable', String(cause));
    } finally {
      searching = false;
    }
  }

  async function browseVolume(volumeKey: string): Promise<void> {
    browseLoading = true;
    problem = null;
    try {
      volumeFiles = await client.listVolumeFiles(volumeKey);
    } catch (cause) {
      volumeFiles = null;
      problem = isApiProblem(cause) ? cause : new ApiProblem('unavailable', String(cause));
    } finally {
      browseLoading = false;
    }
  }
</script>

<h2>Storage Explorer</h2>

{#if live}
  <Notice tone="info" title="Live explorer data">
    Rendered from the SPR2-A0-06 explorer contract. The §7.6 gate applies:
    a drive is named ONLY after expected-identity verification passes —
    <code>identity_mismatch</code> and <code>identity_unknown</code> are
    explicit result states below, never errors and never a guessed answer.
  </Notice>
{:else}
  <Notice tone="info" title="Mock explorer fixtures (dev default)">
    Shaped per the SPR2-A0-06 brief and pinned to the integrated
    storage/README.md §11 <code>LocateResult</code> semantics (identity
    verdicts, claimants, §7.7 reconciliation). Fixtures exercise every
    verdict, including the contested-path case.
  </Notice>
{/if}

<section aria-labelledby="locate-heading">
  <h3 id="locate-heading">Which physical drive contains this file? (§7.6)</h3>
  <form role="search" onsubmit={onsubmit}>
    <label for="explorer-path">File path (absolute POSIX)</label>
    <div class="row">
      <input
        id="explorer-path"
        type="search"
        bind:value={pathQuery}
        placeholder="/srv/media/library/movies/movie-sample-1080p.mkv"
      />
      <button type="submit" disabled={searching}>{searching ? 'Locating…' : 'Locate'}</button>
    </div>
  </form>

  {#if problem}
    <ProblemNotice {problem} />
  {/if}

  {#if result}
    {#if result.verdict === 'ok'}
      <article class="result ok" data-testid="locate-result-ok">
        <h4>Located — identity verified</h4>
        <dl>
          <dt>File (§7.6)</dt>
          <dd><code>{result.record!.path}</code></dd>
          <dt>Physical drive</dt>
          <dd data-testid="located-drive">
            <strong>{result.friendly_name}</strong>
            <span class="muted">({result.volume_key})</span>
          </dd>
          <dt>Identity evidence at scan time</dt>
          <dd><code>{result.record!.fs_uuid_seen_at_scan}</code> — matches the expected filesystem UUID</dd>
          <dt>Size</dt>
          <dd>{formatBytes(result.record!.size_bytes)} · modified {formatTimestamp(result.record!.mtime)}</dd>
          <dt>Owner</dt>
          <dd>{result.record!.owner}</dd>
          <dt>Category</dt>
          <dd>{result.record!.category}</dd>
          <dt>Content hash</dt>
          <dd>{result.record!.content_hash ?? 'not verified by hash (size+mtime only)'}</dd>
          <dt>Last verified</dt>
          <dd>{formatTimestamp(result.record!.last_verified)}</dd>
        </dl>
        <p class="muted">
          A path alone never proves location: this answer passed the §7.6
          identity verification (claiming volume key + scan-time fs UUID
          against the registry expectation).
        </p>
      </article>
    {:else if result.verdict === 'identity_mismatch'}
      <article class="result mismatch" data-testid="locate-result-mismatch" role="note">
        <h4>Identity mismatch — no drive named</h4>
        <p>
          {result.details}
        </p>
        {#if result.contenders.length > 0}
          <h5>Claiming identities (every claimant named — the lookup never guesses)</h5>
          <table>
            <caption class="sr-only">Contending volume identities for this path</caption>
            <thead>
              <tr><th scope="col">Volume key</th><th scope="col">Scan-time fs UUID</th></tr>
            </thead>
            <tbody>
              {#each result.contenders as contender (contender.volume_key + contender.fs_uuid_seen_at_scan)}
                <tr data-testid="contender-row">
                  <td><code>{contender.volume_key}</code></td>
                  <td><code>{contender.fs_uuid_seen_at_scan}</code></td>
                </tr>
              {/each}
            </tbody>
          </table>
        {/if}
        <p class="muted">
          §7.6 gate: a wrong answer is worse than an honest unknown — this
          result deliberately names NO drive. Detection is sticky until the
          stale claimant's rows are removed explicitly (a mutation — not
          offered in this read-only UI).
        </p>
      </article>
    {:else}
      <article class="result unknown" data-testid="locate-result-unknown" role="note">
        <h4>Identity unknown — lookup refused, fail closed</h4>
        <p>{result.details}</p>
        <p class="muted">
          No drive can be honestly named from the available evidence (§11:
          an expectation without fs UUID cannot be verified; a path with no
          inventory row is not a located file).
        </p>
      </article>
    {/if}
  {/if}
</section>

<section aria-labelledby="browse-heading">
  <h3 id="browse-heading">Per-volume inventory (§7.7)</h3>
  {#if reconciliation && reconciliation.volumes.length > 0}
    <p class="muted">
      Inventoried volumes: {reconciliation.volumes.map((v) => v.volume_key).join(', ')}
    </p>
    <div class="volume-tabs" role="group" aria-label="Choose a volume to browse">
      {#each reconciliation.volumes as rec (rec.volume_key)}
        <button
          type="button"
          class:active={volumeFiles?.volume_key === rec.volume_key}
          onclick={() => void browseVolume(rec.volume_key)}
        >
          {rec.volume_key}
        </button>
      {/each}
    </div>
  {/if}
  {#if browseLoading}
    <p role="status">Loading volume inventory…</p>
  {:else if volumeFiles}
    {#if volumeFiles.files.length === 0}
      <p class="muted">No inventory rows for {volumeFiles.volume_key}.</p>
    {:else}
      <table data-testid="volume-files">
        <caption>
          {volumeFiles.count} inventoried file{volumeFiles.count === 1 ? '' : 's'} on
          {volumeFiles.friendly_name ?? volumeFiles.volume_key} (§7.7 browse — sorted by path)
        </caption>
        <thead>
          <tr>
            <th scope="col">Path</th>
            <th scope="col">Category</th>
            <th scope="col">Owner</th>
            <th scope="col">Size</th>
            <th scope="col">Modified</th>
            <th scope="col">Hash</th>
            <th scope="col">Last verified</th>
          </tr>
        </thead>
        <tbody>
          {#each volumeFiles.files as file (file.file_id)}
            <tr>
              <th scope="row"><code>{file.path}</code></th>
              <td>{file.category}</td>
              <td>{file.owner}</td>
              <td>{formatBytes(file.size_bytes)}</td>
              <td>{formatTimestamp(file.mtime)}</td>
              <td>{file.content_hash ? 'verified' : 'size+mtime only'}</td>
              <td>{formatTimestamp(file.last_verified)}</td>
            </tr>
          {/each}
        </tbody>
      </table>
      <p class="muted">
        Drive names and mount points are resolved by the API from the volume
        registry — the inventory stores identity evidence only (§11).
      </p>
    {/if}
  {/if}
</section>

{#if reconciliation && reconciliation.volumes.length > 0}
  <section aria-labelledby="reconciliation-heading">
    <h3 id="reconciliation-heading">Scan reconciliation &amp; orphans (§7.7)</h3>
    <p class="muted">
      The latest persisted scan per volume. <strong>changed</strong> files were
      modified outside the application; <strong>missing</strong> entries are
      the §7.7 orphaned view — a scan never deletes, so drift stays visible
      until an explicit removal. <code>hash_unverified</code> pairs (size+mtime
      equal, no hash on one side) are counted transparently, never guessed.
    </p>
    {#each reconciliation.volumes as rec (rec.volume_key)}
      <article class="reconciliation" data-testid="reconciliation-card">
        <h4>{rec.volume_key}</h4>
        <p data-testid="reconciliation-counts">
          new: {rec.counts.new} · changed: <strong class="drift-yes">{rec.counts.changed}</strong> ·
          unchanged: {rec.counts.unchanged} · missing: <strong class="drift-yes">{rec.counts.missing}</strong>
          · hash-verified comparisons: {rec.hash_compared} · hash-unverified: {rec.hash_unverified}
          <span class="muted">(scanned {formatTimestamp(rec.generated_at)})</span>
        </p>
        {#if rec.drift.length === 0}
          <p class="muted">No drift recorded.</p>
        {:else}
          <table>
            <caption class="sr-only">Drift list for {rec.volume_key} (sorted by path)</caption>
            <thead>
              <tr><th scope="col">Kind</th><th scope="col">Path</th><th scope="col">Detail</th></tr>
            </thead>
            <tbody>
              {#each rec.drift as entry (entry.path)}
                <tr data-testid="drift-row">
                  <td><strong>{entry.kind}</strong></td>
                  <td><code>{entry.path}</code></td>
                  <td>{entry.detail}</td>
                </tr>
              {/each}
            </tbody>
          </table>
        {/if}
      </article>
    {/each}
  </section>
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
  .result {
    border: 1px solid var(--line);
    border-left-width: 5px;
    border-radius: var(--radius);
    padding: 0.6rem 0.9rem;
    margin-top: 0.6rem;
    background: var(--panel);
  }
  .result.ok { border-left-color: #2b8a3e; }
  .result.mismatch { border-left-color: #b57e10; background: var(--warning-bg); color: var(--warning-ink); }
  .result.unknown { border-left-color: #4d68a8; background: var(--notice-bg); color: var(--notice-ink); }
  .result h4 {
    margin: 0 0 0.3rem;
  }
  .result.mismatch h4, .result.unknown h4 {
    font-size: 1rem;
  }
  dl {
    display: grid;
    grid-template-columns: max-content 1fr;
    gap: 0.15rem 1rem;
    font-size: 0.92rem;
    margin: 0.4rem 0;
  }
  dt {
    color: var(--muted);
  }
  dd {
    margin: 0;
    overflow-wrap: anywhere;
  }
  h5 {
    margin: 0.5rem 0 0.2rem;
  }
  .muted {
    color: var(--muted);
    font-size: 0.85em;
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
  th, td {
    text-align: left;
    border-bottom: 1px solid var(--line);
    padding: 0.35rem 0.45rem;
    vertical-align: top;
  }
  .volume-tabs {
    display: flex;
    flex-wrap: wrap;
    gap: 0.4rem;
    margin: 0.4rem 0;
  }
  .volume-tabs button {
    padding: 0.3rem 0.7rem;
    font-size: 0.88rem;
  }
  .volume-tabs button.active {
    outline: 3px solid var(--accent);
    outline-offset: 1px;
  }
  .reconciliation {
    border: 1px solid var(--line);
    border-radius: var(--radius);
    padding: 0.6rem 0.9rem;
    margin-bottom: 0.75rem;
  }
  .reconciliation h4 {
    margin: 0 0 0.3rem;
  }
  .drift-yes {
    color: var(--warning-ink);
  }
  section {
    margin-bottom: 1.25rem;
  }
</style>
