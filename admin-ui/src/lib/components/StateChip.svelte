<script lang="ts">
  import type { VolumeState } from '../../../api/types';
  import { VOLUME_STATES } from '../../../api/types';

  /**
   * Volume state chip. Only the five registry states may be rendered — an
   * unknown value fails loudly instead of displaying a fabricated state.
   */
  let { state }: { state: VolumeState } = $props();

  const labels: Record<VolumeState, string> = {
    unregistered: 'unregistered',
    pending: 'pending approval',
    registered: 'registered',
    unavailable: 'unavailable',
    eject_pending: 'eject pending',
  };

  const value = $derived(
    (VOLUME_STATES as readonly string[]).includes(state)
      ? { text: labels[state], tone: toneFor(state) }
      : { text: 'unknown state', tone: 'unknown' as const },
  );

  function toneFor(s: VolumeState): 'ok' | 'notice' | 'warning' | 'critical' | 'unknown' {
    switch (s) {
      case 'registered':
        return 'ok';
      case 'pending':
        return 'notice';
      case 'eject_pending':
        return 'warning';
      case 'unavailable':
        return 'critical';
      case 'unregistered':
        return 'unknown';
    }
  }
</script>

<span class="chip {value.tone}" data-testid="state-chip">{value.text}</span>

<style>
  .chip {
    display: inline-block;
    padding: 0.1rem 0.55rem;
    border-radius: 999px;
    font-size: 0.85rem;
    font-weight: 600;
    border: 1px solid transparent;
    white-space: nowrap;
  }
  .ok { background: var(--ok-bg); color: var(--ok-ink); }
  .notice { background: var(--notice-bg); color: var(--notice-ink); }
  .warning { background: var(--warning-bg); color: var(--warning-ink); }
  .critical { background: var(--critical-bg); color: var(--critical-ink); }
  .unknown { background: var(--unknown-bg); color: var(--unknown-ink); }
</style>
