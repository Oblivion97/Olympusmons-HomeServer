/**
 * HTTP adapter — REAL FETCH TRANSPORT against the integrated control-plane
 * API (SPR2-A6-02; the API shipped in SPR2-A0-01).
 *
 * Opt-in via `VITE_API_MODE=http` + `VITE_API_BASE_URL` (see api/config.ts —
 * the mock adapter remains the default). Behavior per the reconciled contract
 * (controlplane/README.md §2):
 * - GET only; `baseUrl` is configurable (empty base = same-origin requests,
 *   the planned Pi deployment shape); endpoint paths from `ENDPOINTS` are
 *   appended.
 * - `fetchImpl` is injectable (tests stub it; no real network in unit tests).
 * - Non-2xx responses are parsed into `ApiProblem` via the adopted error
 *   envelope `{ error: { code, message, details } }` — 503 `unavailable` /
 *   `schema_error` surface as typed degraded-state problems the views render
 *   as visible banners (never fabricated data, never a silent empty result).
 * - Transport-level failures (DNS, abort, offline) become `unavailable`.
 * - Responses are additionally validated per route by the wrapping
 *   validating transport (api/adapters/validate.ts) — shape drift fails
 *   closed as `contract_violation`.
 *
 * No authentication yet (reconciliation Q1, deferred): an optional bearer
 * token may be supplied as a RUNTIME constructor argument for the later
 * gateway task; nothing is stored here and the loopback caveat applies.
 */

import type { AdminTransport, TransportSource } from '../client';
import { ApiProblem, problemFromErrorBody } from '../errors';

export interface HttpTransportOptions {
  /**
   * Base URL of the control-plane API, e.g. `http://127.0.0.1:8080`.
   * An empty string issues same-origin requests (browser: resolved against
   * the page origin) — the planned same-origin Pi deployment shape.
   */
  baseUrl: string;
  /** Injectable fetch (defaults to globalThis.fetch). */
  fetchImpl?: typeof fetch;
  /** Optional bearer token — the caller supplies it; it is never stored here. */
  authToken?: string;
  /** Request timeout in milliseconds (default 10 s). */
  timeoutMs?: number;
}

export function createHttpTransport(options: HttpTransportOptions): AdminTransport {
  const base = options.baseUrl.replace(/\/+$/, '');
  const doFetch = options.fetchImpl ?? globalThis.fetch.bind(globalThis);
  const timeoutMs = options.timeoutMs ?? 10_000;

  const source: TransportSource = {
    mode: 'http',
    note: base === '' ? 'live control-plane API (same-origin)' : `live control-plane API at ${base}`,
  };

  function toUrl(path: string, query: Record<string, string>): string {
    const params = new URLSearchParams(query);
    const search = params.toString();
    const suffix = search ? `${path}?${search}` : path;
    if (base === '') {
      const origin =
        typeof globalThis.location !== 'undefined' && globalThis.location?.origin
          ? globalThis.location.origin
          : '';
      return `${origin}${suffix}`;
    }
    return new URL(`${base}${suffix}`).toString();
  }

  return {
    source,
    async request<T>(path: string, init?: { query?: Record<string, string> }): Promise<T> {
      const url = toUrl(path, init?.query ?? {});
      const headers: Record<string, string> = { Accept: 'application/json' };
      if (options.authToken !== undefined) headers['Authorization'] = `Bearer ${options.authToken}`;

      const controller = new AbortController();
      const timer = setTimeout(() => controller.abort(), timeoutMs);
      let response: Response;
      try {
        response = await doFetch(url, {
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
