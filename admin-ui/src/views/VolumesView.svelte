<script lang="ts">
  import { onMount } from 'svelte';
  import type { OlympusAdminClient } from '../../api/client';
  import type {
    AuditResponse,
    DependencyListResponse,
    VolumeDetailResponse,
    VolumeListResponse,
  } from '../../api/types';
  import { VOLUME_TRANSITIONS } from '../../api/types';
  import { ApiProblem, isApiProblem } from '../../api/errors';
  import CapacityBar from '../lib/components/CapacityBar.svelte';
  import DisabledAction from '../lib/components/DisabledAction.svelte';
  import Notice from '../lib/components/Notice.svelte';
  import ProblemNotice from '../lib/components/ProblemNotice.svelte';
  import StateChip from '../lib/components/StateChip.svelte';
  import { formatBytes, formatTimestamp } from '../lib/format';

  /**
   * Read-only Volumes & drives overview (ARCHITECTURE §13 §3, §7.3, §7.4).
   * SPR2-A6-02: wired to the reconciled control-plane surface — per-volume
   * §7.9 dependencies (carry-forward LOW-1), the merged audit surface
   * (both registries), and honest "unknown" rendering for the nulls the
   * API serves (`allocation` on unknown capacity; `thresholds`/`guard`
   * always null today — reconciliation Q4).
   */
  let { client }: { client: OlympusAdminClient } = $props();

  let list: VolumeListResponse | null = $state(null);
  let details: Record<string, VolumeDetailResponse> = $state({});
  let dependencies: Record<string, DependencyListResponse> = $state({});
  let audits: Record<string, AuditResponse> = $state({});
  let problem: ApiProblem | null = $state(null);
  let loading = $state(true);
  const live = $derived(client.source.mode === 'http');

  onMount(async () => {
    try {
      const response = await client.listVolumes();
      list = response;
      const loadedDetails: Record<string, VolumeDetailResponse> = {};
      const loadedDependencies: Record<string, DependencyListResponse> = {};
      const loadedAudits: Record<string, AuditResponse> = {};
      for (const volume of response.volumes) {
        const key = volume.volume_key;
        loadedDetails[key] = await client.getVolumeDetail(key);
        loadedDependencies[key] = await client.listVolumeDependencies(key);
        loadedAudits[key] = await client.listVolumeAudit(key);
      }
      details = loadedDetails;
      dependencies = loadedDependencies;
      audits = loadedAudits;
    } catch (cause) {
      problem = isApiProblem(cause)
        ? cause
        : new ApiProblem('unavailable', String(cause));
    } finally {
      loading = false;
    }
  });

  function detailFor(volumeKey: string): VolumeDetailResponse | null {
    return details[volumeKey] ?? null;
  }
</script>

<h2>Volumes &amp; drives</h2>

{#if loading}
  <p role="status">Loading volumes…</p>
{:else if problem}
  <ProblemNotice {problem} />
{:else if list}
  {#if live}
    <Notice tone="info" title="Live control-plane data">
      Rendered from the integrated read-only API ({client.source.note}).
      Thresholds and mount-guard decisions are served as null (no telemetry
      or probe path yet — reconciliation Q4) and appear below as
      <strong>unknown</strong>, never as fabricated values.
    </Notice>
  {:else}
    <Notice tone="info" title="Mock data (dev default)">
      Values are synthetic fixtures shaped exactly like the integrated
      control-plane API's responses (controlplane/README.md §2). /dev names
      are runtime hints, never identities.
    </Notice>
  {/if}

  <section aria-labelledby="state-machine-heading">
    <h3 id="state-machine-heading">Volume state machine (registry v1)</h3>
    <figure>
      <ul class="transitions">
        {#each VOLUME_TRANSITIONS as transition (transition.from + transition.action + transition.to)}
          <li>
            <code>{transition.from}</code>
            <span aria-hidden="true">—</span>
            <code class="action">{transition.action}</code>
            <span aria-hidden="true">→</span>
            <code>{transition.to}</code>
          </li>
        {/each}
      </ul>
      <figcaption>
        Only these transitions exist in the registry; anything else fails closed
        (<code>IllegalTransition</code>). Eject requires the full dependency
        workflow (ARCHITECTURE §7.8) before any unmount.
      </figcaption>
    </figure>
  </section>

  <section aria-labelledby="volumes-heading">
    <h3 id="volumes-heading">Volumes ({list.count})</h3>
    <div class="cards">
      {#each list.volumes as volume (volume.volume_key)}
        {@const detail = detailFor(volume.volume_key)}
        {@const deps = dependencies[volume.volume_key] ?? null}
        {@const audit = audits[volume.volume_key] ?? null}
        <article class="card" data-testid="volume-card" aria-label={volume.friendly_name ?? volume.volume_key}>
          <header>
            <h4>{volume.friendly_name ?? volume.label ?? volume.volume_key}</h4>
            <StateChip state={volume.state} />
          </header>
          <dl>
            <dt>Volume key (stable identity)</dt>
            <dd><code>{volume.volume_key}</code></dd>
            <dt>Runtime device hint (not identity)</dt>
            <dd><code>{volume.device_hint ?? 'unknown'}</code></dd>
            <dt>Mount point</dt>
            <dd><code>{volume.mount_point ?? '— not registered for mount —'}</code></dd>
            <dt>Filesystem</dt>
            <dd>{volume.fstype ?? 'unknown'} {volume.fs_uuid ? `(fs UUID ${volume.fs_uuid})` : ''}</dd>
            <dt>Capacity</dt>
            <dd>{formatBytes(volume.capacity_bytes)}</dd>
            <dt>Last seen</dt>
            <dd>{formatTimestamp(volume.last_seen_at)}</dd>
          </dl>

          {#if detail?.thresholds}
            {@const used = detail.thresholds.byte_usage_ratio * (volume.capacity_bytes ?? 0)}
            <CapacityBar
              label="Capacity & threshold state"
              usedBytes={volume.capacity_bytes === null ? null : used}
              capacityBytes={volume.capacity_bytes}
              level={detail.thresholds.level}
            />
            <p class="threshold-line">
              Threshold level: <strong data-testid="threshold-level">{detail.thresholds.level}</strong>
              {#if detail.thresholds.inode_level === null}
                <span class="degraded">(inode telemetry unknown)</span>
              {/if}
            </p>
            <ul class="behaviors">
              {#each Object.entries(detail.thresholds.behaviors) as [behavior, on] (behavior)}
                <li class:required={on}>
                  {behavior}: {on ? 'required' : '—'}
                </li>
              {/each}
            </ul>
          {:else}
            <Notice tone="warning" title="Threshold state: unknown">
              No threshold evaluation exists — the integrated read-only API has
              no telemetry path and serves <code>thresholds: null</code>
              (reconciliation Q4). Shown as unknown, never fabricated.
            </Notice>
          {/if}

          {#if detail?.allocation}
            <h5>Allocation (media / backup / unallocated)</h5>
            <dl class="allocation">
              <dt>Media budget</dt><dd>{formatBytes(detail.allocation.media_budget)}</dd>
              <dt>Backup budget</dt><dd>{formatBytes(detail.allocation.backup_budget)}</dd>
              <dt>Reserve (operational headroom)</dt><dd>{formatBytes(detail.allocation.reserved_bytes)}</dd>
              <dt>Unallocated</dt><dd>{formatBytes(detail.allocation.unallocated_bytes)}</dd>
            </dl>
          {:else}
            <p class="unknown-line" role="note">
              <strong>Allocation: unknown</strong> — the API serves
              <code>allocation: null</code> for volumes with unknown capacity
              (the registry refuses budgets on unknown capacity; honest-nulls
              rule C5).
            </p>
          {/if}

          {#if detail?.guard && !detail.guard.allowed}
            <Notice tone={detail.guard.reason === 'mount_absent' ? 'critical' : 'warning'} title={`Write guard: ${detail.guard.reason}`}>
              {detail.guard.detail}
            </Notice>
          {:else}
            <p class="unknown-line" role="note">
              <strong>Mount-guard decision: unknown</strong> — the read-only
              API runs no mount probes and serves <code>guard: null</code> (Q4).
            </p>
          {/if}

          <h5>Dependencies (§7.9 registry)</h5>
          {#if deps}
            <p class="muted" data-testid="dependency-count">
              {deps.count} recorded dependenc{deps.count === 1 ? 'y' : 'ies'} —
              the safe-eject input (§7.8); resolved entries included.
            </p>
            {#if deps.dependencies.length === 0}
              <p class="muted">No dependencies recorded for this volume.</p>
            {:else}
              <table class="deps" data-testid="dependency-table">
                <caption class="sr-only">Dependencies recorded for {volume.volume_key}</caption>
                <thead>
                  <tr>
                    <th scope="col">Category</th>
                    <th scope="col">Owner</th>
                    <th scope="col">Path</th>
                    <th scope="col">Status</th>
                    <th scope="col">Last seen</th>
                    <th scope="col">Resolution action</th>
                    <th scope="col">Resolved</th>
                  </tr>
                </thead>
                <tbody>
                  {#each deps.dependencies as dep (dep.dependency_id ?? `${dep.category}:${dep.owner}:${dep.path ?? ''}`)}
                    <tr data-testid="dependency-row">
                      <td><code>{dep.category}</code></td>
                      <td>{dep.owner}</td>
                      <td><code>{dep.path ?? 'unknown'}</code></td>
                      <td class:dep-unknown={dep.status === 'unknown'}>{dep.status}</td>
                      <td>{formatTimestamp(dep.last_seen)}</td>
                      <td>{dep.resolution_action ?? '—'}</td>
                      <td>{dep.resolved_at ? formatTimestamp(dep.resolved_at) : '— (active)'}</td>
                    </tr>
                  {/each}
                </tbody>
              </table>
            {/if}
          {:else}
            <p class="muted">Dependency list not loaded.</p>
          {/if}

          <footer>
            {#if volume.state === 'pending'}
              <DisabledAction
                label="Approve registration"
                reason="registration approval is a mutation (later task)"
              />
            {:else if volume.state === 'unregistered'}
              <DisabledAction
                label="Request registration"
                reason="registration is a mutation (later task)"
              />
            {:else if volume.state === 'unavailable'}
              <DisabledAction
                label="Mark re-available"
                reason="resume requires identity re-verification — a mutation (later task)"
              />
            {:else if volume.state === 'eject_pending'}
              <DisabledAction
                label="Cancel eject"
                reason="eject workflow (dependency scan → impact preview → confirmation) is a later task"
              />
            {:else}
              <DisabledAction
                label="Open allocation editor"
                reason="allocation changes are mutations (later task)"
              />
              <DisabledAction
                label="Request eject"
                reason="eject workflow (dependency scan → impact preview → confirmation) is a later task"
              />
            {/if}
          </footer>

          {#if audit && audit.events.length > 0}
            <details>
              <summary>
                Audit trail ({audit.count}) — merged from both registries
                {#if audit.truncated}(truncated at limit {audit.limit}){/if}
              </summary>
              <table>
                <caption class="sr-only">Audit events for this volume</caption>
                <thead>
                  <tr>
                    <th scope="col">When (UTC)</th>
                    <th scope="col">Actor</th>
                    <th scope="col">Category</th>
                    <th scope="col">Source</th>
                    <th scope="col">Event</th>
                  </tr>
                </thead>
                <tbody>
                  {#each audit.events as event (event.source + ':' + event.id)}
                    <tr>
                      <td>{formatTimestamp(event.occurred_at)}</td>
                      <td>{event.actor}</td>
                      <td>{event.category}</td>
                      <td><code>{event.source}</code></td>
                      <td>{event.event}</td>
                    </tr>
                  {/each}
                </tbody>
              </table>
            </details>
          {/if}
        </article>
      {/each}
    </div>
  </section>
{/if}

<style>
  .transitions {
    list-style: none;
    padding: 0;
    display: grid;
    gap: 0.2rem;
    font-size: 0.9rem;
  }
  .transitions .action {
    background: var(--accentchip-bg);
    color: var(--accentchip-ink);
    padding: 0 0.3rem;
    border-radius: 4px;
  }
  figure {
    margin: 0 0 1rem;
  }
  figcaption {
    color: var(--muted);
    font-size: 0.85rem;
    margin-top: 0.3rem;
  }
  .cards {
    display: grid;
    gap: 1rem;
  }
  .card {
    border: 1px solid var(--line);
    border-radius: var(--radius);
    padding: 0.75rem 1rem;
    background: var(--panel);
  }
  .card header {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 0.5rem;
    flex-wrap: wrap;
  }
  .card h4 {
    margin: 0;
  }
  dl {
    display: grid;
    grid-template-columns: max-content 1fr;
    gap: 0.15rem 1rem;
    margin: 0.5rem 0;
    font-size: 0.92rem;
  }
  dt {
    color: var(--muted);
  }
  dd {
    margin: 0;
    overflow-wrap: anywhere;
  }
  h5 {
    margin: 0.6rem 0 0.2rem;
  }
  .allocation {
    font-size: 0.9rem;
  }
  .unknown-line {
    font-size: 0.88rem;
    color: var(--muted);
    background: var(--unknown-bg, var(--panel));
    border: 1px dashed var(--line);
    border-radius: var(--radius);
    padding: 0.35rem 0.6rem;
  }
  .threshold-line {
    margin: 0.4rem 0 0.2rem;
  }
  .degraded {
    color: var(--warning-ink);
    font-size: 0.85rem;
  }
  .behaviors {
    list-style: none;
    padding: 0;
    display: flex;
    flex-wrap: wrap;
    gap: 0.3rem 0.9rem;
    font-size: 0.82rem;
    color: var(--muted);
    margin: 0.3rem 0 0.6rem;
  }
  .behaviors .required {
    color: var(--accentchip-ink);
    font-weight: 600;
  }
  .muted {
    color: var(--muted);
    font-size: 0.88rem;
  }
  .deps {
    width: 100%;
    border-collapse: collapse;
    font-size: 0.85rem;
    margin: 0.3rem 0 0.4rem;
  }
  .dep-unknown {
    color: var(--warning-ink);
    font-weight: 600;
  }
  footer {
    display: flex;
    flex-wrap: wrap;
    gap: 0.5rem 1.25rem;
    border-top: 1px dashed var(--line);
    padding-top: 0.5rem;
    margin-top: 0.5rem;
  }
  table {
    width: 100%;
    border-collapse: collapse;
    font-size: 0.85rem;
    margin-top: 0.5rem;
  }
  th, td {
    text-align: left;
    border-bottom: 1px solid var(--line);
    padding: 0.25rem 0.4rem;
  }
</style>
