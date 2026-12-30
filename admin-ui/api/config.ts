/**
 * Runtime client factory (SPR2-A6-02) — selects the transport from the
 * Vite environment (`VITE_API_MODE`), fail-closed.
 *
 * Modes:
 * - `mock` (DEFAULT): contract-shaped synthetic fixtures — the dev/test
 *   default. No network calls are ever made.
 * - `http`: the real fetch transport against the integrated control-plane
 *   API (SPR2-A0-01). Requires `VITE_API_BASE_URL`; an empty base URL issues
 *   same-origin requests (the planned Pi deployment shape). If the mode is
 *   `http` but no base URL is configured, the factory returns a transport
 *   that ALWAYS fails closed with a typed `unavailable` problem — every view
 *   renders its visible degraded-state banner instead of silently falling
 *   back to fixtures (presenting mock data as live data is fabrication, the
 *   one thing this UI must never do).
 *
 * In both cases the client is wrapped in the validating transport layer
 * (api/adapters/validate.ts): responses are guard-checked per route before
 * any view sees them.
 *
 * Auth (SPR2-A6-08): in http mode the data transport reads the bearer from
 * the in-memory `authStore` (api/auth.ts) per request, and
 * `createDefaultAuthApi` builds the sign-in/out + health-posture API over
 * the SAME store. Mock mode has no auth (`createDefaultAuthApi` → null).
 */

import type { AdminTransport, OlympusAdminClient } from './client';
import { createClient } from './client';
import { ApiProblem } from './errors';
import { MockAdapter } from './adapters/mock';
import { createHttpTransport } from './adapters/http';
import { createValidatingTransport } from './adapters/validate';
import {
  authStore,
  createAuthApi,
  createUnconfiguredAuthApi,
  type AuthApi,
  type AuthSessionStore,
} from './auth';

export type ApiMode = 'mock' | 'http';

/** The subset of the Vite `import.meta.env` this factory reads (kept as a
 *  named type for tests; the factory itself accepts the raw env object). */
export interface AdminRuntimeEnv {
  VITE_API_MODE?: string;
  VITE_API_BASE_URL?: string;
}

function readEnv(env: unknown, key: string): string | undefined {
  const value = (env as Record<string, unknown> | null | undefined)?.[key];
  return typeof value === 'string' ? value : undefined;
}

/** Only the exact string `http` opts into the live API; anything else (empty,
 *  unset, or a typo) stays on the mock default. The resolved mode is rendered
 *  in the app banner so the data source is always visible. */
export function resolveApiMode(env: unknown): ApiMode {
  return readEnv(env, 'VITE_API_MODE') === 'http' ? 'http' : 'mock';
}

/**
 * A fail-closed placeholder transport for `VITE_API_MODE=http` without a
 * configured base URL: every request rejects with the typed `unavailable`
 * problem views already render as a degraded-state banner.
 */
export class UnconfiguredApiTransport implements AdminTransport {
  readonly source = {
    mode: 'http' as const,
    note: 'live control-plane API — NOT CONFIGURED (set VITE_API_BASE_URL)',
  };

  async request<T>(): Promise<T> {
    throw new ApiProblem(
      'unavailable',
      'API mode is http but VITE_API_BASE_URL is not configured — refusing to render anything ' +
        'rather than falling back to mock fixtures.',
    );
  }
}

export function createDefaultClient(
  env: unknown,
  store: AuthSessionStore = authStore,
): OlympusAdminClient {
  if (resolveApiMode(env) === 'http') {
    const baseUrl = readEnv(env, 'VITE_API_BASE_URL')?.trim() ?? '';
    const transport: AdminTransport =
      baseUrl === ''
        ? new UnconfiguredApiTransport()
        : createValidatingTransport(createHttpTransport({ baseUrl, session: store }));
    return createClient(transport);
  }
  return createClient(createValidatingTransport(new MockAdapter()));
}

/** The auth API for the resolved mode: `null` in mock mode (auth is not
 *  applicable — the app shell never shows sign-in), the live auth API in
 *  http mode, or a fail-closed stub when the base URL is missing. */
export function createDefaultAuthApi(
  env: unknown,
  store: AuthSessionStore = authStore,
): AuthApi | null {
  if (resolveApiMode(env) !== 'http') return null;
  const baseUrl = readEnv(env, 'VITE_API_BASE_URL')?.trim() ?? '';
  return baseUrl === '' ? createUnconfiguredAuthApi(store) : createAuthApi({ baseUrl, store });
}
