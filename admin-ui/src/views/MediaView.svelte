<script lang="ts">
  import { onMount } from 'svelte';
  import type { OlympusAdminClient } from '../../api/client';
  import type { MediaStatusResponse } from '../../api/types';
  import { ApiProblem, isApiProblem } from '../../api/errors';
  import DisabledAction from '../lib/components/DisabledAction.svelte';
  import Notice from '../lib/components/Notice.svelte';
  import ProblemNotice from '../lib/components/ProblemNotice.svelte';
  import { formatBitrate, formatBytes } from '../lib/format';

  /**
   * Media status stub (ARCHITECTURE §13 §6; media/README.md).
   * The service group is AUTHORING ONLY (never executed, Pi-gated), so the only
   * honest runtime state is "not deployed". Queue + throttling plan are mock
   * shapes pending the real executor (media/README.md §6).
   * RECONCILED: `/api/v1/media/status` is DEFERRED server-side (media group
   * is authoring only; runtime health is Pi-gated — controlplane README §4);
   * the live API answers 404 and the degraded banner renders.
   */
  let { client }: { client: OlympusAdminClient } = $props();

  let status: MediaStatusResponse | null = $state(null);
  let problem: ApiProblem | null = $state(null);
  let loading = $state(true);
  const live = $derived(client.source.mode === 'http');

  onMount(async () => {
    try {
      status = await client.getMediaStatus();
    } catch (cause) {
      problem = isApiProblem(cause) ? cause : new ApiProblem('unavailable', String(cause));
    } finally {
      loading = false;
    }
  });
</script>

<h2>Media status</h2>

{#if live}
  <Notice tone="warning" title="Surface deferred (live API)">
    <code>/api/v1/media/status</code> is deferred server-side (media group is
    authoring only; runtime health is Pi-gated — controlplane README §4) — a
    live request answers <code>404 not_found</code> and the degraded banner
    below is the expected honest state. Seeing fixture data instead means the
    client is NOT in http mode.
  </Notice>
{:else}
  <Notice tone="warning" title="Nothing is deployed (authoring only)">
    The media compose group has never been executed — Pi-gated deployment is
    a separate, owner-approved task (media/README.md §1). Showing "not
    deployed" rather than a fake healthy state.
  </Notice>
{/if}

{#if loading}
  <p role="status">Loading media status…</p>
{:else if problem}
  <ProblemNotice {problem} />
{:else if status}

  <section aria-labelledby="services-heading">
    <h3 id="services-heading">Service group (authored pins)</h3>
    <table data-testid="media-services">
      <thead>
        <tr>
          <th scope="col">Service</th>
          <th scope="col">Pinned image</th>
          <th scope="col">Ports (loopback default)</th>
          <th scope="col">Runtime state</th>
        </tr>
      </thead>
      <tbody>
        {#each status.services as service (service.service)}
          <tr>
            <th scope="row">{service.service}</th>
            <td><code>{service.image}</code></td>
            <td>{service.ports.join(', ')}</td>
            <td>{service.runtime_state}</td>
          </tr>
        {/each}
      </tbody>
    </table>
  </section>

  <section aria-labelledby="queue-heading">
    <h3 id="queue-heading">Download queue (mock)</h3>
    <table>
      <thead>
        <tr>
          <th scope="col">Item</th>
          <th scope="col">State</th>
          <th scope="col">Size</th>
          <th scope="col">Target volume</th>
        </tr>
      </thead>
      <tbody>
        {#each status.download_queue as item (item.id)}
          <tr>
            <th scope="row">{item.title}</th>
            <td>{item.state}</td>
            <td>{formatBytes(item.size_bytes)}</td>
            <td><code>{item.volume_key ?? 'unknown'}</code></td>
          </tr>
        {/each}
      </tbody>
    </table>
    <DisabledAction
      label="Manage download queue"
      reason="queue control is the Media Administrator's mutation (later task)"
    />
  </section>

  {#if status.last_throttling_plan}
    <section aria-labelledby="plan-heading">
      <h3 id="plan-heading">Last throttling plan (display only — plans are data, never executed here)</h3>
      <p>
        Outcome: <code>{status.last_throttling_plan.outcome}</code> ·
        reason codes:
        {#each status.last_throttling_plan.reason_codes as code, codeIndex (code + String(codeIndex))}
          <code>{code}</code>{#if codeIndex < status.last_throttling_plan.reason_codes.length - 1}{', '}{/if}
        {/each}
      </p>
      {#if live}
        <Notice tone="warning" title="Plan metadata deferred (live API)">
          The throttling plan carries <strong>no timestamp field</strong> in the
          published contract (<code>ThrottlingPlanView</code> mirrors
          <code>media/throttling.py ThrottlingPlan</code>: outcome, steps,
          alternative, retry_advisable, reason_codes — nothing else), and the
          persisted-plan surface is deferred (Q9/Q10, controlplane/README.md
          §4). When a plan store lands, its provenance (generated_at, policy
          profile) renders here. This display is the honest placeholder — no
          fabricated timestamp is shown.
        </Notice>
      {:else}
        <Notice tone="info" title="No plan timestamp in the contract">
          The plan is a computed artifact — <code>ThrottlingPlanView</code> has
          no generated_at field (LOW-C), and no plan store exists yet (Q10,
          deferred). A timestamp renders here only when the deferred
          media-status surface serves one; nothing is fabricated in the
          meantime.
        </Notice>
      {/if}
      <ol class="plan">
        {#each status.last_throttling_plan.steps as step, index (step.action + String(index))}
          <li>
            <code>{step.action}</code>
            {#if step.workload_class}
              <span class="muted">{step.workload_class} (§9.3 rank {step.priority_rank})</span>
            {/if}
            — {step.detail}
          </li>
        {/each}
      </ol>
      {#if status.last_throttling_plan.alternative}
        <p>
          Alternative offered to users:
          <code>{status.last_throttling_plan.alternative.kind}</code>
          {#if status.last_throttling_plan.alternative.max_bitrate_kbps !== null}
            (max {formatBitrate(status.last_throttling_plan.alternative.max_bitrate_kbps)})
          {/if}
          — never silently forced (media/README.md §6 B).
        </p>
      {/if}
    </section>
  {/if}
{/if}

<style>
  section {
    margin-bottom: 1.25rem;
  }
  table {
    width: 100%;
    border-collapse: collapse;
    font-size: 0.9rem;
    margin: 0.4rem 0;
  }
  th, td {
    text-align: left;
    border-bottom: 1px solid var(--line);
    padding: 0.3rem 0.45rem;
  }
  .plan {
    padding-left: 1.4rem;
    font-size: 0.9rem;
  }
  .muted {
    color: var(--muted);
    font-size: 0.85em;
  }
</style>
