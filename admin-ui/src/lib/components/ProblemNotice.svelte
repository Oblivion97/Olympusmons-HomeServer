<script lang="ts">
  import { ApiProblem } from '../../../api/errors';

  /**
   * Shared degraded-state banner (SPR2-A6-02): every failed fetch renders
   * here — code + message verbatim, and for service-level failures
   * (503 `unavailable` / `schema_error` / `internal`) an explicit
   * no-fabrication line. A6 role rule: uncertainty is never hidden, and no
   * substitute state is ever invented while the backend is degraded.
   */
  let { problem }: { problem: ApiProblem } = $props();

  const SERVICE_DEGRADED_CODES: ReadonlySet<string> = new Set([
    'unavailable',
    'schema_error',
    'internal',
  ]);

  const serviceDegraded = $derived(SERVICE_DEGRADED_CODES.has(problem.code));
</script>

<p class="notice critical" role="note" data-testid="problem-banner">
  <strong>Degraded — data unavailable ({problem.code}).</strong>
  {problem.message}
  {#if serviceDegraded}
    <span class="honest">
      No substitute state is shown: this UI never fabricates data while the
      control-plane API is degraded (honest-nulls rule, CONTRACT.md §0 C5).
    </span>
  {/if}
</p>

<style>
  .notice {
    margin: 0.25rem 0 0.75rem;
    padding: 0.5rem 0.75rem;
    border-radius: var(--radius);
    border: 1px solid var(--line);
    background: var(--critical-bg);
    color: var(--critical-ink);
  }
  .honest {
    display: block;
    margin-top: 0.25rem;
    font-size: 0.88rem;
  }
</style>
