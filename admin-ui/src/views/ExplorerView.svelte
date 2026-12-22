<script lang="ts">
  import { onMount } from 'svelte';
  import type { OlympusAdminClient } from '../../api/client';
  import type {
    ExplorerFileListResponseView,
    ExplorerReconciliationResponseView,
    ExplorerSearchResponseView,
  } from '../../api/types';
  import { ApiProblem, isApiProblem } from '../../api/errors';
  import Notice from '../lib/components/Notice.svelte';
  import ProblemNotice from '../lib/components/ProblemNotice.svelte';
  import { formatBytes, formatTimestamp } from '../lib/format';

  /**
   * Storage Explorer (ARCHITECTURE §7.6, §7.7) — wired to the INTEGRATED
   * SPR2-A0-06 API (RECONCILED per A8-11 §5.2: nested locate result,
   * 4-member kind vocabulary, registry-resolved `volume` info, the LATEST
   * single reconciliation report). The §11 SEMANTIC pins are unchanged:
   *
   * THE §7.6 GATE: a wrong answer is worse than an honest unknown. Only
   * `kind: ok` (expected-identity verification PASSED) displays a physical
   * volume AS THE ANSWER. `identity_mismatch` / `identity_unknown` /
   * `not_found` are explicit result states: the lookup never guesses, and
   * the `volume` info attached to the refusals is labeled as the EXPECTED
   * identity — never as the answer.
   */
  let { client }: { client: OlympusAdminClient } = $props();

  let pathQuery = $state('');
  let result: ExplorerSearchResponseView | null = $state(null);
  let volumeFiles: ExplorerFileListResponseView | null = $state(null);
  let reconciliation: ExplorerReconciliationResponseView | null = $state(null);
  let problem: ApiProblem | null = $state(null);
  let searching = $state(false);
  let browseLoading = $state(true);
  const live = $derived(client.source.mode === 'http');

  onMount(async () => {
    // §7.7 side panels: the latest reconciliation + one volume's inventory.
    try {
      reconciliation = await client.getReconciliation();
      if (reconciliation.report !== null) {
        volumeFiles = await client.listVolumeFiles(reconciliation.report.volume_key);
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

  const kindLabels: Record<string, string> = {
    ok: 'Located — identity verified',
    not_found: 'Not in the inventory — honest non-answer',
    identity_mismatch: 'Identity mismatch — no drive named',
    identity_unknown: 'Identity unknown — lookup refused, fail closed',
  };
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
    {@const located = result.result}
    {#if located.kind === 'ok'}
      <article class="result ok" data-testid="locate-result-ok">
        <h4>{kindLabels.ok}</h4>
        <dl>
          <dt>File (§7.6)</dt>
          <dd><code>{located.record!.path}</code></dd>
          <dt>Physical drive (the answer)</dt>
          <dd data-testid="located-drive">
            <strong>{located.volume?.friendly_name ?? 'unknown (registry has no name)'}</strong>
            <span class="muted">({located.volume_key})</span>
          </dd>
          <dt>Identity evidence at scan time</dt>
          <dd><code>{located.record!.fs_uuid_seen_at_scan}</code> — matches the expected filesystem UUID</dd>
          <dt>Size</dt>
          <dd>{formatBytes(located.record!.size_bytes)} · modified {formatTimestamp(located.record!.mtime)}</dd>
          <dt>Owner</dt>
          <dd>{located.record!.owner}</dd>
          <dt>Category</dt>
          <dd>{located.record!.category}</dd>
          <dt>Content hash</dt>
          <dd>{located.record!.content_hash ?? 'not verified by hash (size+mtime only)'}</dd>
          <dt>Last verified</dt>
          <dd>{formatTimestamp(located.record!.last_verified)}</dd>
        </dl>
        <p class="muted">
          A path alone never proves location: this answer passed the §7.6
          identity verification (claiming volume key + scan-time fs UUID
          against the registry expectation).
        </p>
      </article>
    {:else if located.kind === 'identity_mismatch'}
      <article class="result mismatch" data-testid="locate-result-mismatch" role="note">
        <h4>{kindLabels.identity_mismatch}</h4>
        <p>
          Cause (served verbatim): <code data-testid="mismatch-reason">{located.reason ?? 'unknown'}</code>
          {#if located.contenders.length > 1}
            — <strong data-testid="contested-marker">CONTESTED path</strong>: {located.contenders.length} distinct
            volume identities claim it; no single claim is privileged.
          {/if}
        </p>
        <p>
          §7.6 gate: a wrong answer is worse than an honest unknown — this
          result deliberately names NO drive. Detection is sticky: remediation
          is an explicit <code>remove_volume</code> of the stale claimant (a
          mutation — not offered in this read-only UI).
        </p>
        {#if located.volume && located.expected_volume_key}
          <p class="muted">
            What the registry EXPECTED here: <code>{located.expected_volume_key}</code>
            {#if located.volume.friendly_name}
              ({located.volume.friendly_name})
            {/if}
            — shown for context, not as the answer.
          </p>
        {/if}
        {#if located.record}
          <p class="muted" data-testid="claim-evidence">
            Claiming row (evidence, NOT the answer):
            <code>{located.record.path}</code> · owner {located.record.owner} ·
            scan-time fs UUID <code>{located.record.fs_uuid_seen_at_scan}</code>
          </p>
        {/if}
        <h5>Claiming identities (every claimant named — the lookup never guesses)</h5>
        <table>
          <caption class="sr-only">Contending volume identities for this path</caption>
          <thead>
            <tr><th scope="col">Volume key</th><th scope="col">Scan-time fs UUID</th></tr>
          </thead>
          <tbody>
            {#each located.contenders as contender (contender.volume_key + contender.fs_uuid_seen_at_scan)}
              <tr data-testid="contender-row">
                <td><code>{contender.volume_key}</code></td>
                <td><code>{contender.fs_uuid_seen_at_scan}</code></td>
              </tr>
            {/each}
          </tbody>
        </table>
      </article>
    {:else if located.kind === 'identity_unknown'}
      <article class="result unknown" data-testid="locate-result-unknown" role="note">
        <h4>{kindLabels.identity_unknown}</h4>
        <p>
          Cause (served verbatim): <code data-testid="unknown-reason">{located.reason ?? 'unknown'}</code>
        </p>
        <p>
          The expected volume identity carries no filesystem UUID, so the
          scan evidence for this path cannot be verified. The lookup is
          refused, fail closed (§11).
        </p>
        {#if located.volume && located.expected_volume_key}
          <p class="muted">
            What the registry EXPECTED here: <code>{located.expected_volume_key}</code>
            {#if located.volume.friendly_name}
              ({located.volume.friendly_name})
            {/if}
            {#if located.volume.fs_uuid === null}
              — the expected identity has <strong>no filesystem UUID</strong>
            {/if}
            — shown for context, not as the answer.
          </p>
        {/if}
        {#if located.record}
          <p class="muted" data-testid="claim-evidence">
            Claiming row (evidence, NOT the answer):
            <code>{located.record.path}</code> · owner {located.record.owner} ·
            scan-time fs UUID <code>{located.record.fs_uuid_seen_at_scan}</code>
          </p>
        {/if}
        <p class="muted">
          No drive can be honestly named from the available evidence.
        </p>
      </article>
    {:else}
      <article class="result unknown" data-testid="locate-result-not-found" role="note">
        <h4>{kindLabels.not_found}</h4>
        <p>
          No inventory row claims <code>{located.path}</code>. The explorer
          answers only what the inventory can verify — an unknown path is not
          a located file (§11: served verbatim, not an error).
        </p>
        <p class="muted">
          The registry expected a volume at <code>{located.expected_volume_key}</code>;
          no drive is named — there is no verified evidence for this path.
        </p>
      </article>
    {/if}
  {/if}
</section>

<section aria-labelledby="browse-heading">
  <h3 id="browse-heading">Per-volume inventory (§7.7)</h3>
  {#if reconciliation && reconciliation.report}
    {@const report = reconciliation.report}
    <div class="volume-tabs" role="group" aria-label="Choose a volume to browse">
      <button
        type="button"
        class:active={volumeFiles?.volume?.volume_key === report.volume_key}
        onclick={() => void browseVolume(report.volume_key)}
      >
        {report.volume_key}
      </button>
    </div>
  {/if}
  {#if browseLoading}
    <p role="status">Loading volume inventory…</p>
  {:else if volumeFiles}
    {#if volumeFiles.files.length === 0}
      <p class="muted" data-testid="volume-files-empty">
        No inventory rows for <code>{volumeFiles.volume?.volume_key ?? 'the requested key'}</code>.
        {#if volumeFiles.volume === null}
          The registry does not currently list this key — served honestly as
          an unknown identity (C5), not an error.
        {/if}
      </p>
    {:else}
      <table data-testid="volume-files">
        <caption>
          {volumeFiles.count} inventoried file{volumeFiles.count === 1 ? '' : 's'} on
          {volumeFiles.volume?.friendly_name ?? volumeFiles.volume?.volume_key ?? 'an unknown volume identity'}
          (§7.7 browse — sorted by path)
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
          {#each volumeFiles.files as file, index (file.volume_key + file.path + String(index))}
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

{#if reconciliation}
  <section aria-labelledby="reconciliation-heading">
    <h3 id="reconciliation-heading">Scan reconciliation &amp; orphans (§7.7)</h3>
    <p class="muted">
      The LATEST persisted scan report (read from the inventory's
      <code>inventory_scan_applied</code> audit trail). <strong>changed</strong>
      files were modified outside the application; <strong>missing</strong>
      entries are the §7.7 orphaned view — a scan never deletes, so drift
      stays visible until an explicit removal.
    </p>
    {#if reconciliation.report === null}
      <p class="muted" data-testid="reconciliation-unknown" role="status">
        No scan has ever been applied — the honest unknown (the API serves
        <code>report: null</code>), never a fabricated clean state.
      </p>
    {:else}
      {@const report = reconciliation.report}
      <article class="reconciliation" data-testid="reconciliation-card">
        <h4>{report.volume_key}</h4>
        <p data-testid="reconciliation-counts">
          new: {report.counts['new'] ?? 0} · changed: <strong class="drift-yes">{report.counts['changed'] ?? 0}</strong> ·
          unchanged: {report.counts['unchanged'] ?? 0} · missing: <strong class="drift-yes">{report.counts['missing'] ?? 0}</strong>
          · scan entries: {report.scan_entry_count} · inventory rows: {report.inventory_row_count}
          · hash-verified comparisons: {report.hash_compared} · hash-unverified: {report.hash_unverified}
          <span class="muted">(scanned {formatTimestamp(report.scanned_at)}, applied {formatTimestamp(report.occurred_at)})</span>
        </p>
        {#if report.drift_truncated}
          <p class="muted" data-testid="drift-truncated">
            Drift list truncated for event-size hygiene: showing {report.drift.length} of
            {report.drift_total} entries (never a silent omission — the flag is explicit).
          </p>
        {/if}
        {#if report.drift.length === 0}
          <p class="muted">No drift recorded.</p>
        {:else}
          <table>
            <caption class="sr-only">Drift list for {report.volume_key} (sorted by path)</caption>
            <thead>
              <tr><th scope="col">Kind</th><th scope="col">Path</th><th scope="col">Reason</th></tr>
            </thead>
            <tbody>
              {#each report.drift as entry, index (entry.path + entry.kind + String(index))}
                <tr data-testid="drift-row">
                  <td><strong>{entry.kind}</strong></td>
                  <td><code>{entry.path}</code></td>
                  <td>{entry.reason ?? '—'}</td>
                </tr>
              {/each}
            </tbody>
          </table>
        {/if}
        {#if report.note}
          <p class="muted">{report.note}</p>
        {/if}
      </article>
    {/if}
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
