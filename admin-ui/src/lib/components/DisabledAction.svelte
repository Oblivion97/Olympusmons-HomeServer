<script lang="ts">
  /**
   * A visible, disabled action stub (SPR1-A6-01 constraint: mutations are
   * stubbed/disabled with a visible "not available in scaffold" state).
   * The reason is rendered as text, not just a tooltip, so keyboard and
   * screen-reader users get the same information.
   */
  let {
    label,
    reason = 'Not available in scaffold',
    testId,
  }: {
    label: string;
    reason?: string;
    testId?: string;
  } = $props();
</script>

<span class="stub" data-testid={testId}>
  <button type="button" disabled aria-disabled="true">{label}</button>
  <span class="reason">Not available in scaffold — {reason}</span>
</span>

<style>
  .stub {
    display: inline-flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 0.35rem;
  }
  button {
    font: inherit;
    padding: 0.3rem 0.8rem;
    border-radius: var(--radius);
    border: 1px solid var(--line);
    background: var(--bg);
    color: var(--muted);
    cursor: not-allowed;
  }
  .reason {
    font-size: 0.82rem;
    color: var(--muted);
  }
</style>
