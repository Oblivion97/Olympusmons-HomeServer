/**
 * HTTP adapter (SPR1-A6-01) — REAL FETCH TRANSPORT, INTERFACE-ONLY.
 *
 * ⚠️ NOT wired into the UI in this scaffold: the app talks to the MockAdapter
 * exclusively (brief constraint: no live network calls). This module exists so
 * the Phase 5 API task can adopt the transport boundary (`AdminTransport`,
 * `api/client.ts`) and only has to supply a base URL + the published API.
 *
 * Behavior:
 * - `baseUrl` is configurable; endpoint paths from `ENDPOINTS` are appended.
 * - `fetchImpl` is injectable (tests stub it; no real network in tests).
 * - Non-2xx responses are parsed into `ApiProblem` via the
 *   `{ error: { code, message, details } }` body (CONTRACT.md §3);
 *   transport-level failures become `unavailable` — never silently swallowed.
 */

import type { AdminTransport } from '../client';
import { ApiProblem, problemFromErrorBody } from '../errors';

export interface HttpTransportOptions {
  /** Base URL of the control-plane API, e.g. `https://olympus.local/api`. */
  baseUrl: string;
  /** Injectable fetch (defaults to globalThis.fetch). */
  fetchImpl?: typeof fetch;
  /** Optional bearer token — the caller supplies it; it is never stored here. */
  authToken?: string;
  /** Request timeout in milliseconds (default 10 s, mirrors CommandRunner). */
  timeoutMs?: number;
}

export function createHttpTransport(options: HttpTransportOptions): AdminTransport {
  const base = options.baseUrl.replace(/\/+$/, '');
  const doFetch = options.fetchImpl ?? globalThis.fetch.bind(globalThis);
  const timeoutMs = options.timeoutMs ?? 10_000;

  return {
    async request<T>(path: string, init?: { query?: Record<string, string> }): Promise<T> {
      const url = new URL(`${base}${path}`);
      for (const [key, value] of Object.entries(init?.query ?? {})) {
        url.searchParams.set(key, value);
      }
      const headers: Record<string, string> = { Accept: 'application/json' };
      if (options.authToken !== undefined) headers['Authorization'] = `Bearer ${options.authToken}`;

      const controller = new AbortController();
      const timer = setTimeout(() => controller.abort(), timeoutMs);
      let response: Response;
      try {
        response = await doFetch(url.toString(), {
          method: 'GET',
          headers,
          signal: controller.signal,
        });
      } catch (cause) {
        // Network/DNS/abort — transport unavailable, never a fake empty result.
        throw new ApiProblem('unavailable', `Control-plane API unreachable at ${url}: ${String(cause)}`);
      } finally {
        clearTimeout(timer);
      }

      if (!response.ok) {
        throw problemFromErrorBody(response.status, await response.text());
      }
      return (await response.json()) as T;
    },
  };
}
