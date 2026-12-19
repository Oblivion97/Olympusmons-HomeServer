/**
 * Display formatting helpers (SPR1-A6-01).
 * Byte values come from the contracts as exact integers; display units are
 * IEC (GiB/TiB) to match what filesystem tools show the owner.
 */

export function formatBytes(bytes: number | null, digits = 1): string {
  if (bytes === null) return 'unknown';
  const negative = bytes < 0;
  const value = Math.abs(bytes);
  const units = ['B', 'KiB', 'MiB', 'GiB', 'TiB', 'PiB'];
  let unitIndex = 0;
  let scaled = value;
  while (scaled >= 1024 && unitIndex < units.length - 1) {
    scaled /= 1024;
    unitIndex += 1;
  }
  const text = unitIndex === 0 ? String(scaled) : scaled.toFixed(digits);
  return `${negative ? '−' : ''}${text} ${units[unitIndex]}`;
}

export function formatRatio(ratio: number | null): string {
  if (ratio === null) return 'unknown';
  return `${(ratio * 100).toFixed(1)}%`;
}

export function formatTimestamp(iso: string | null): string {
  if (iso === null) return 'never';
  // Displayed verbatim in UTC (contracts store ISO-8601 UTC strings).
  return `${iso.replace('T', ' ').replace(/Z$/, ' UTC')} `;
}

export function formatBitrate(kbps: number | null): string {
  if (kbps === null) return 'unknown';
  return `${(kbps / 1000).toFixed(kbps % 1000 === 0 ? 0 : 1)} Mbps`;
}
