/**
 * Admin-UI auth module (SPR2-A6-08) — sign-in / sign-out against the
 * INTEGRATED session gate (SPR2-A0-07, ADR-0006) and the console role gate
 * (ADR-0008, server side pending SPR2-A0-10).
 *
 * Security binding (brief SPR2-A6-08):
 * - The bearer lives ONLY in memory, inside `AuthSessionStore` (a JS private
 *   field — not enumerable, not serialized by JSON.stringify). It is never
 *   written to localStorage, sessionStorage, cookies or a URL, never logged,
 *   never rendered, and never handed to a component: `login()` moves it
 *   straight from the response into the store and returns only the session
 *   METADATA (subject + timestamps). A page reload therefore requires signing
 *   in again — by design.
 * - Login/logout are the ONLY POSTs the UI issues. They live here, not on
 *   `OlympusAdminClient` (which stays GET-only, no mutation).
 * - Auth calls send `credentials: 'omit'` (no cookies) and `cache: 'no-store'`.
 *
 * Every envelope handled here was live-probed against main (FastAPI
 * TestClient, in-process) — see api/CONTRACT.md §2.10.
 */

import { ApiProblem, problemFromErrorBody } from './errors';
import { parseHealthPosture, parseLoginResponse, parseLogoutResponse } from './guards';
import type { HealthPostureView } from './types';
import { buildApiUrl, denyReason, type BearerSession } from './adapters/http';

export const AUTH_ENDPOINTS = {
  health: '/api/v1/health',
  login: '/api/v1/auth/login',
  logout: '/api/v1/auth/logout',
} as const;

/** Session METADATA — safe to render. Never contains the bearer. */
export interface SessionInfo {
  subject: string;
  createdAt: string;
  expiresAt: string;
}

/** Why the current sign-in ended (observed by the app shell). */
export type AuthEndedEvent =
  /** The user signed out. `serverRevoked: false` = the server could not
   *  confirm the revocation (local state is cleared regardless). */
  | { kind: 'signed_out'; serverRevoked: boolean; problem: ApiProblem | null }
  /** A gated route answered 401 for the CURRENT bearer (expired / revoked /
   *  unknown session). */
  | { kind: 'session_ended'; reason: string | null }
  /** A gated route answered 403 for the CURRENT bearer — the account is
   *  authenticated but not permitted to use the console (ADR-0008). */
  | { kind: 'not_permitted'; reason: string | null }
  /** A gated route answered 401 while NO bearer was held — the API now
   *  requires sign-in (posture changed since it was read). */
  | { kind: 'auth_required'; reason: string | null };

type Listener = (event: AuthEndedEvent) => void;

/**
 * The in-memory token store. One module-level instance (`authStore`) is the
 * app default; tests build their own.
 */
export class AuthSessionStore implements BearerSession {
  #token: string | null = null;
  #info: SessionInfo | null = null;
  readonly #listeners = new Set<Listener>();

  /** The current bearer (transport use only). */
  bearer(): string | null {
    return this.#token;
  }

  /** Current session metadata, or null when signed out. */
  get session(): SessionInfo | null {
    return this.#info;
  }

  /** Install a freshly issued session (called by `login()` only). */
  establish(token: string, info: SessionInfo): void {
    this.#token = token;
    this.#info = { ...info };
  }

  /** Drop the bearer + metadata and notify observers. */
  end(event: AuthEndedEvent): void {
    this.#token = null;
    this.#info = null;
    for (const listener of [...this.#listeners]) listener(event);
  }

  /**
   * A gated data route denied a request. Only a deny for the token that is
   * STILL current ends the session: a late 401/403 from a request issued
   * under an older (already ended) session is ignored, so it can never kill
   * a newer sign-in or overwrite the sign-out message.
   */
  handleDenied(status: 401 | 403, sentToken: string | null, reason: string | null): void {
    if (sentToken !== null) {
      if (sentToken !== this.#token) return; // stale response
      this.end(
        status === 403 ? { kind: 'not_permitted', reason } : { kind: 'session_ended', reason },
      );
      return;
    }
    // No bearer was sent. A 401 while signed out means the API requires
    // sign-in; a 403 without a bearer is a plain refusal (rendered by the
    // view as a problem) — never a reason to loop the user through sign-in.
    if (status === 401 && this.#token === null) {
      for (const listener of [...this.#listeners]) listener({ kind: 'auth_required', reason });
    }
  }

  subscribe(listener: Listener): () => void {
    this.#listeners.add(listener);
    return () => {
      this.#listeners.delete(listener);
    };
  }

  /** Defensive: serializing the store never exposes the bearer. */
  toJSON(): { signedIn: boolean } {
    return { signedIn: this.#token !== null };
  }
}

/** The app-wide in-memory store (module level; gone on reload). */
export const authStore = new AuthSessionStore();

/** Typed login outcomes (live-probed status/code mapping). */
export type LoginOutcome =
  | { kind: 'signed_in'; session: SessionInfo }
  /** 401 `unauthorized` — `reason` is details.reason (invalid_credentials,
   *  verifier_error, session_create_failed). */
  | { kind: 'denied'; reason: string | null; problem: ApiProblem }
  /** 400 `validation_error` / `bad_request` (e.g. subject over 256 chars). */
  | { kind: 'rejected'; problem: ApiProblem }
  /** 429 `rate_limited` — Retry-After header, else details.retry_after_seconds. */
  | { kind: 'rate_limited'; retryAfterSeconds: number | null; problem: ApiProblem }
  /** 503 (verifier_not_configured / store_error / unavailable) or the API is
   *  unreachable — sign-in is unavailable, never a fake success. */
  | { kind: 'unavailable'; problem: ApiProblem }
  /** Anything else (500, contract drift, unexpected status). */
  | { kind: 'error'; problem: ApiProblem };

export type LogoutOutcome =
  | { kind: 'revoked'; revokedAt: string | null }
  /** Local state cleared, but the server did not confirm the revocation. */
  | { kind: 'local_only'; problem: ApiProblem };

export interface AuthApi {
  readonly store: AuthSessionStore;
  /** `GET /api/v1/health` posture (public route). Throws `ApiProblem`. */
  getHealthPosture(): Promise<HealthPostureView>;
  login(subject: string, credential: string): Promise<LoginOutcome>;
  /** Always ends the local session, even when the request fails. */
  logout(): Promise<LogoutOutcome>;
}

export interface AuthApiOptions {
  baseUrl: string;
  fetchImpl?: typeof fetch;
  store?: AuthSessionStore;
  timeoutMs?: number;
}

function retryAfterSeconds(response: Response, problem: ApiProblem): number | null {
  const header = response.headers.get('Retry-After');
  if (header !== null && /^\d+$/.test(header.trim())) return Number(header.trim());
  const details = problem.details;
  if (typeof details === 'object' && details !== null) {
    const value = (details as Record<string, unknown>)['retry_after_seconds'];
    if (typeof value === 'number' && Number.isFinite(value) && value >= 0) return Math.ceil(value);
  }
  return null;
}

function asProblem(error: unknown): ApiProblem {
  return error instanceof ApiProblem
    ? error
    : new ApiProblem('internal', `Unexpected client error: ${String(error)}`);
}

export function createAuthApi(options: AuthApiOptions): AuthApi {
  const base = options.baseUrl.replace(/\/+$/, '');
  const doFetch = options.fetchImpl ?? globalThis.fetch.bind(globalThis);
  const store = options.store ?? authStore;
  const timeoutMs = options.timeoutMs ?? 10_000;

  async function send(path: string, init: RequestInit): Promise<Response> {
    const url = buildApiUrl(base, path);
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), timeoutMs);
    try {
      return await doFetch(url, {
        ...init,
        credentials: 'omit',
        cache: 'no-store',
        signal: controller.signal,
      });
    } catch (cause) {
      // The message names the URL and the transport error only — never the
      // request body (credential) or headers (bearer).
      throw new ApiProblem('unavailable', `Control-plane API unreachable at ${url}: ${String(cause)}`);
    } finally {
      clearTimeout(timer);
    }
  }

  return {
    store,

    async getHealthPosture() {
      const response = await send(AUTH_ENDPOINTS.health, {
        method: 'GET',
        headers: { Accept: 'application/json' },
      });
      if (!response.ok) throw problemFromErrorBody(response.status, await response.text());
      let raw: unknown;
      try {
        raw = await response.json();
      } catch {
        throw new ApiProblem('contract_violation', 'Health response is not JSON');
      }
      return parseHealthPosture(raw);
    },

    async login(subject, credential) {
      let response: Response;
      try {
        response = await send(AUTH_ENDPOINTS.login, {
          method: 'POST',
          headers: { Accept: 'application/json', 'Content-Type': 'application/json' },
          body: JSON.stringify({ subject, credential }),
        });
      } catch (error) {
        return { kind: 'unavailable', problem: asProblem(error) };
      }
      if (response.ok) {
        try {
          const parsed = parseLoginResponse(await response.json());
          const session: SessionInfo = {
            subject: parsed.subject,
            createdAt: parsed.created_at,
            expiresAt: parsed.expires_at,
          };
          store.establish(parsed.access_token, session);
          return { kind: 'signed_in', session: { ...session } };
        } catch (error) {
          return { kind: 'error', problem: asProblem(error) };
        }
      }
      const problem = problemFromErrorBody(response.status, await response.text());
      switch (response.status) {
        case 400:
          return { kind: 'rejected', problem };
        case 401:
          return { kind: 'denied', reason: denyReason(problem.details), problem };
        case 429:
          return { kind: 'rate_limited', retryAfterSeconds: retryAfterSeconds(response, problem), problem };
        case 503:
          return { kind: 'unavailable', problem };
        default:
          return { kind: 'error', problem };
      }
    },

    async logout() {
      const token = store.bearer();
      if (token === null) {
        const problem = new ApiProblem('unauthorized', 'No session is held in this tab — nothing to revoke.');
        store.end({ kind: 'signed_out', serverRevoked: false, problem });
        return { kind: 'local_only', problem };
      }
      let outcome: LogoutOutcome;
      try {
        const response = await send(AUTH_ENDPOINTS.logout, {
          method: 'POST',
          headers: { Accept: 'application/json', Authorization: `Bearer ${token}` },
        });
        if (response.ok) {
          const parsed = parseLogoutResponse(await response.json());
          outcome = { kind: 'revoked', revokedAt: parsed.revoked_at };
        } else {
          outcome = {
            kind: 'local_only',
            problem: problemFromErrorBody(response.status, await response.text()),
          };
        }
      } catch (error) {
        outcome = { kind: 'local_only', problem: asProblem(error) };
      }
      // Clear local state no matter how the request settled.
      store.end({
        kind: 'signed_out',
        serverRevoked: outcome.kind === 'revoked',
        problem: outcome.kind === 'local_only' ? outcome.problem : null,
      });
      return outcome;
    },
  };
}

/** `VITE_API_MODE=http` without a base URL: every auth call fails closed
 *  with the same `unavailable` problem the data transport uses. */
export function createUnconfiguredAuthApi(store: AuthSessionStore = authStore): AuthApi {
  const problem = () =>
    new ApiProblem(
      'unavailable',
      'API mode is http but VITE_API_BASE_URL is not configured — sign-in is unavailable.',
    );
  return {
    store,
    async getHealthPosture() {
      throw problem();
    },
    async login() {
      return { kind: 'unavailable', problem: problem() };
    },
    async logout() {
      const p = problem();
      store.end({ kind: 'signed_out', serverRevoked: false, problem: p });
      return { kind: 'local_only', problem: p };
    },
  };
}
