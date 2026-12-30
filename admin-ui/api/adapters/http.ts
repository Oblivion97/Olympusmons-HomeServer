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
 * Auth (SPR2-A6-08, against the integrated SPR2-A0-07 session gate): an
 * optional `session` (api/auth.ts `AuthSessionStore`) is READ AT REQUEST
 * TIME — sign-in/out takes effect without rebuilding the client. When it
 * holds a bearer, `Authorization: Bearer <token>` is attached; nothing is
 * stored here. A 401 (session gate) or 403 (ADR-0008 console role gate,
 * pending SPR2-A0-10) from a gated route is reported back to the session
 * (`handleDenied` with the status, the token that was SENT and the
 * envelope's `details.reason`) so the store can clear itself and signal the
 * app shell. The token never appears in a URL, an error message or a log.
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
  /** Optional in-memory session (api/auth.ts) — read per request; the
   *  transport never copies or stores the bearer. */
  session?: BearerSession;
  /** Request timeout in milliseconds (default 10 s). */
  timeoutMs?: number;
}

/** What the transport needs from the auth session (api/auth.ts implements
 *  it). Kept structural so this adapter does not import the auth module. */
export interface BearerSession {
  /** The current bearer, or null when signed out. Read at request time. */
  bearer(): string | null;
  /** A gated route answered 401 (session gate) or 403 (console role gate).
   *  `sentToken` is the bearer that request carried (null = none was sent);
   *  `reason` is the envelope's `details.reason`, `code` its `error.code`. */
  handleDenied(
    status: 401 | 403,
    sentToken: string | null,
    reason: string | null,
    code: string,
  ): void;
}

/** Resolve `path` (+ query) against a control-plane base URL. An empty base
 *  issues same-origin requests (resolved against the page origin). Shared
 *  with api/auth.ts so both modules build URLs identically. */
export function buildApiUrl(base: string, path: string, query: Record<string, string> = {}): string {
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

/** `details.reason` of an error envelope, when it is a string. */
export function denyReason(details: unknown): string | null {
  if (typeof details === 'object' && details !== null && !Array.isArray(details)) {
    const reason = (details as Record<string, unknown>)['reason'];
    if (typeof reason === 'string') return reason;
  }
  return null;
}

export function createHttpTransport(options: HttpTransportOptions): AdminTransport {
  const base = options.baseUrl.replace(/\/+$/, '');
  const doFetch = options.fetchImpl ?? globalThis.fetch.bind(globalThis);
  const timeoutMs = options.timeoutMs ?? 10_000;

  const source: TransportSource = {
    mode: 'http',
    note: base === '' ? 'live control-plane API (same-origin)' : `live control-plane API at ${base}`,
  };

  return {
    source,
    async request<T>(path: string, init?: { query?: Record<string, string> }): Promise<T> {
      const url = buildApiUrl(base, path, init?.query ?? {});
      const headers: Record<string, string> = { Accept: 'application/json' };
      // Read the session NOW (not at construction): sign-in/out applies to
      // the very next request. The token is only ever placed in this header.
      const sentToken = options.session?.bearer() ?? null;
      if (sentToken !== null) headers['Authorization'] = `Bearer ${sentToken}`;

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
        const problem = problemFromErrorBody(response.status, await response.text());
        if (response.status === 401 || response.status === 403) {
          // Gate deny: the session decides whether this ends the CURRENT
          // sign-in (expired / revoked / not permitted to use the console).
          options.session?.handleDenied(
            response.status,
            sentToken,
            denyReason(problem.details),
            problem.code,
          );
        }
        throw problem;
      }
      return (await response.json()) as T;
    },
  };
}
