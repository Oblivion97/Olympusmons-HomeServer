<script lang="ts">
  import { onMount } from 'svelte';
  import type { OlympusAdminClient } from '../../api/client';
  import type {
    AdmissionDecisionItem,
    AdmissionPolicyResponse,
    AdmissionDecisionListResponse,
    ResourceSnapshotView,
  } from '../../api/types';
  import { ApiProblem, isApiProblem } from '../../api/errors';
  import Notice from '../lib/components/Notice.svelte';
  import ProblemNotice from '../lib/components/ProblemNotice.svelte';
  import { formatBitrate, formatTimestamp } from '../lib/format';

  /**
   * Admission status (ARCHITECTURE §9.1/§9.2, monitoring contract).
   * Read-only display of decisions + policy; the scaffold never re-computes
   * admission (the executor consumes, never recomputes — media/README.md §6 B).
   * RECONCILED: no decision store and no policy store exist server-side
   * (controlplane/README.md §4 — amended/deferred), so these envelopes are
   * mock-only; the live API answers 404 and the degraded banner renders.
   * The pure-evaluation POST `/admission/evaluate` (Q5: snapshot echoed
   * beside the decision + `policy_profile`/`policy_note` provenance) is
   * never called by this read-only client.
   */
  let { client }: { client: OlympusAdminClient } = $props();

  let decisions: AdmissionDecisionItem[] | null = $state(null);
  let policy: AdmissionPolicyResponse['policy'] | null = $state(null);
  let problem: ApiProblem | null = $state(null);
  let loading = $state(true);
  const live = $derived(client.source.mode === 'http');

  onMount(async () => {
    try {
      const [decisionRes, policyRes]: [AdmissionDecisionListResponse, AdmissionPolicyResponse] =
        await Promise.all([client.listAdmissionDecisions(), client.getAdmissionPolicy()]);
      decisions = decisionRes.decisions;
      policy = policyRes.policy;
    } catch (cause) {
      problem = isApiProblem(cause) ? cause : new ApiProblem('unavailable', String(cause));
    } finally {
      loading = false;
    }
  });

  const outcomeTone: Record<string, 'ok' | 'warning' | 'critical'> = {
    allow: 'ok',
    allow_with_warning: 'warning',
    temporarily_reject: 'critical',
  };

  /** Fail-closed honesty: unknown/degraded §9.1 readings must be visible. */
  function hasIncompleteEvidence(snapshot: ResourceSnapshotView): boolean {
    const readings = [
      snapshot.cpu_percent,
      snapshot.memory_percent,
      snapshot.temperature_c,
      snapshot.thermal_throttling,
      snapshot.network_available_kbps,
      snapshot.disk_read_latency_ms,
      snapshot.disk_queue_depth,
    ];
    return readings.some((r) => r.status !== 'ok');
  }
</script>

<h2>Admission status</h2>

{#if live}
  <Notice tone="warning" title="Surface deferred (live API)">
    No decision store and no policy store exist server-side
    (controlplane/README.md §4): decisions are pure-computation results and
    the active policy is always the §9.4 conservative default, documented in
    every <code>/admission/evaluate</code> response. A live request answers
    <code>404 not_found</code> and the degraded banner below is the expected
    honest state. Seeing fixture data instead means the client is NOT in http
    mode.
  </Notice>
{:else}
  <Notice tone="info" title="Mock decisions (dev fixtures)">
    Shapes mirror monitoring/README.md — outcomes are the closed three-member
    enum; there is no “terminate existing stream” outcome anywhere. Decision
    and policy stores are deferred server-side (controlplane/README.md §4);
    the §9.4 conservative defaults + benchmark-evidence gate are the honest
    active state.
  </Notice>
{/if}

{#if loading}
  <p role="status">Loading admission data…</p>
{:else if problem}
  <ProblemNotice {problem} />
{:else}

  {#if policy}
    <section aria-labelledby="policy-heading">
      <h3 id="policy-heading">Active policy (§9.4 conservative defaults)</h3>
      <dl class="policy">
        <dt>Direct Play stream cap</dt>
        <dd>{policy.max_concurrent_direct_play_streams}</dd>
        <dt>Transcode stream cap</dt>
        <dd>{policy.max_concurrent_transcode_streams}</dd>
        <dt>Total stream cap</dt>
        <dd>{policy.max_total_streams}</dd>
        <dt>Benchmark evidence required</dt>
        <dd>
          {policy.requires_benchmark_evidence
            ? 'yes — caps above the conservative baseline are mechanically unavailable until §9.5 evidence exists'
            : 'no'}
        </dd>
        <dt>Unknown inputs action</dt>
        <dd><code>{policy.unknown_inputs_action}</code> (unknown telemetry can never produce a silent allow)</dd>
      </dl>
    </section>
  {/if}

  <section aria-labelledby="decisions-heading">
    <h3 id="decisions-heading">Recent decisions</h3>
    {#each decisions as item, index (item.evaluated_at)}
      <article class="decision" data-testid="admission-decision">
        <header>
          <h4>
            <span class={`chip ${outcomeTone[item.decision.outcome]}`}>{item.decision.outcome}</span>
            <span class="when">evaluated {formatTimestamp(item.evaluated_at)}</span>
          </h4>
          <p class="retry">
            Retry advisable: <strong>{item.decision.retry_advisable ? 'yes — request retained, retry may succeed' : 'no — retrying the same request cannot succeed'}</strong>
          </p>
        </header>

        <h5>Reasons</h5>
        <ul class="reasons">
          {#each item.decision.reasons as reason (reason.code + (reason.subject ?? ''))}
            <li>
              <code>{reason.code}</code>
              {#if reason.subject}<span class="muted">({reason.subject})</span>{/if}
              — {reason.detail}
            </li>
          {/each}
        </ul>

        <h5>Recommended actions (§9.2 order)</h5>
        <ol class="actions">
          {#each item.decision.recommended_actions as action (action)}
            <li><code>{action}</code></li>
          {/each}
        </ol>

        {#if item.decision.alternative}
          <p>
            Alternative offered:
            <code>{item.decision.alternative.kind}</code>
            {#if item.decision.alternative.max_bitrate_kbps !== null}
              (max {formatBitrate(item.decision.alternative.max_bitrate_kbps)})
            {/if}
            — {item.decision.alternative.detail}
          </p>
        {/if}

        <h5>Evidence quality</h5>
        {#if hasIncompleteEvidence(item.snapshot)}
          <p class="evidence warning" role="note">
            Snapshot is incomplete: unknown/degraded readings exist and the decision
            fails closed (at minimum a warning). Shown rather than hidden.
          </p>
        {:else}
          <p class="evidence ok">All §9.1 metric readings present and current.</p>
        {/if}
      </article>
    {/each}
  </section>
{/if}

<style>
  .policy {
    display: grid;
    grid-template-columns: max-content 1fr;
    gap: 0.15rem 1rem;
    font-size: 0.92rem;
    margin-bottom: 1rem;
  }
  .policy dt {
    color: var(--muted);
  }
  .policy dd {
    margin: 0;
  }
  .decision {
    border: 1px solid var(--line);
    border-radius: var(--radius);
    padding: 0.75rem 1rem;
    margin-bottom: 1rem;
  }
  .decision header h4 {
    margin: 0;
    display: flex;
    gap: 0.6rem;
    align-items: center;
    flex-wrap: wrap;
  }
  .when {
    color: var(--muted);
    font-size: 0.85rem;
    font-weight: 400;
  }
  .retry {
    margin: 0.3rem 0 0;
    font-size: 0.9rem;
  }
  .chip {
    display: inline-block;
    padding: 0.1rem 0.55rem;
    border-radius: 999px;
    font-size: 0.85rem;
    font-weight: 600;
  }
  .chip.ok { background: var(--ok-bg); color: var(--ok-ink); }
  .chip.warning { background: var(--warning-bg); color: var(--warning-ink); }
  .chip.critical { background: var(--critical-bg); color: var(--critical-ink); }
  h5 {
    margin: 0.6rem 0 0.2rem;
  }
  .reasons {
    margin: 0;
    padding-left: 1.1rem;
    font-size: 0.9rem;
  }
  .actions {
    margin: 0;
    padding-left: 1.4rem;
    font-size: 0.9rem;
  }
  .muted {
    color: var(--muted);
    font-size: 0.85em;
  }
  .evidence {
    border-radius: var(--radius);
    padding: 0.35rem 0.6rem;
    font-size: 0.88rem;
  }
  .evidence.warning { background: var(--warning-bg); color: var(--warning-ink); }
  .evidence.ok { background: var(--ok-bg); color: var(--ok-ink); }
</style>
