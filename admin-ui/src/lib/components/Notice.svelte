<script lang="ts">
  import type { Snippet } from 'svelte';

  /**
   * Inline notice for degraded / mock / pending states.
   * A6 role rule: never hide uncertainty or missing telemetry — so degraded
   * inputs get a visible, labelled callout, not a silent blank.
   */
  let {
    tone = 'info',
    title,
    children,
  }: {
    tone?: 'info' | 'warning' | 'critical';
    title: string;
    children?: Snippet;
  } = $props();
</script>

<p class={`notice ${tone}`} role="note">
  <strong>{title}</strong>
  {#if children}
    {@render children()}
  {/if}
</p>

<style>
  .notice {
    margin: 0.25rem 0 0.75rem;
    padding: 0.5rem 0.75rem;
    border-radius: var(--radius);
    border: 1px solid var(--line);
  }
  .info { background: var(--accentchip-bg); color: var(--accentchip-ink); }
  .warning { background: var(--warning-bg); color: var(--warning-ink); }
  .critical { background: var(--critical-bg); color: var(--critical-ink); }
</style>
