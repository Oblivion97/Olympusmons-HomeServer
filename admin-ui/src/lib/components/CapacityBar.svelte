<script lang="ts">
  import type { ThresholdLevel } from '../../../api/types';
  import { formatBytes, formatRatio } from '../format';

  /**
   * Capacity bar with threshold state (ARCHITECTURE §7.3/§7.4).
   * Unknown capacity renders an explicit unknown state — never a zero-filled
   * bar that could read as "empty drive" (A6 role rule: hide nothing).
   */
  let {
    usedBytes,
    capacityBytes,
    level = null,
    label,
  }: {
    usedBytes: number | null;
    capacityBytes: number | null;
    level?: ThresholdLevel | null;
    label: string;
  } = $props();

  const percent = $derived(
    usedBytes !== null && capacityBytes !== null && capacityBytes > 0
      ? Math.min(100, (usedBytes / capacityBytes) * 100)
      : null,
  );
</script>

<div class="wrap" data-testid="capacity-bar">
  <div class="labels">
    <span class="label">{label}</span>
    <span class="value">
      {#if percent !== null}
        {formatBytes(usedBytes)} of {formatBytes(capacityBytes)} used ({formatRatio(usedBytes !== null && capacityBytes !== null ? usedBytes / capacityBytes : null)})
      {:else}
        capacity or usage unknown
      {/if}
    </span>
  </div>
  {#if percent !== null}
    <div
      class="bar"
      role="progressbar"
      aria-label={label}
      aria-valuemin={0}
      aria-valuemax={100}
      aria-valuenow={Math.round(percent)}
      aria-valuetext={`${formatRatio(usedBytes !== null && capacityBytes !== null ? usedBytes / capacityBytes : null)} used`}
    >
      <div class="fill level-{level ?? 'ok'}" style={`width:${percent}%`}></div>
    </div>
  {:else}
    <div class="bar unknown">unknown</div>
  {/if}
</div>

<style>
  .wrap {
    display: grid;
    gap: 0.25rem;
  }
  .labels {
    display: flex;
    justify-content: space-between;
    gap: 0.75rem;
    flex-wrap: wrap;
  }
  .label {
    font-weight: 600;
  }
  .value {
    color: var(--muted);
    font-size: 0.9rem;
  }
  .bar {
    height: 0.75rem;
    border-radius: 999px;
    background: var(--unknown-bg);
    overflow: hidden;
  }
  .fill {
    height: 100%;
    border-radius: 999px;
  }
  .bar.unknown {
    display: flex;
    align-items: center;
    justify-content: center;
    color: var(--unknown-ink);
    font-size: 0.8rem;
  }
  .level-ok { background: #2e7d43; }
  .level-notice { background: #4d68a8; }
  .level-warning { background: #b57e10; }
  .level-critical { background: #c0392b; }
  .level-protection { background: #a02b20; }
  .level-emergency { background: #7c1d14; }
</style>
