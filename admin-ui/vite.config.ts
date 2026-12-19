import { defineConfig } from 'vitest/config';
import { svelte } from '@sveltejs/vite-plugin-svelte';

// Vite (rolldown-vite) + Vitest configuration for the Olympus Mons admin UI
// scaffold.
//
// - resolve.conditions 'browser' under VITEST is the recipe recommended by
//   @sveltejs/vite-plugin-svelte so Svelte 5 resolves its client-side runtime
//   when components are imported from tests.
// - pool 'threads' (worker_threads) instead of the 'forks' default: the DSH
//   sandbox forbids Node→child-process pipes (spawn with stdio 'pipe' →
//   EPERM), while in-process worker threads are allowed. See
//   pnpm-workspace.yaml for the full sandbox note.
export default defineConfig({
  plugins: [svelte()],
  resolve: process.env.VITEST ? { conditions: ['browser'] } : undefined,
  test: {
    environment: 'jsdom',
    include: ['tests/**/*.test.ts'],
    pool: 'threads',
  },
});
