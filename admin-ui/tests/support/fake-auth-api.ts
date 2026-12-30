/**
 * SPR2-A6-08 test support: an in-memory fake of the control-plane auth
 * surface. Every envelope below is copied from the LIVE probe of main
 * (FastAPI TestClient, SPR2-A0-07 af33cbc — see api/CONTRACT.md §2.10);
 * the 403 `role_not_permitted` shape is the ADR-0008 server role gate
 * (pending SPR2-A0-10, mocked only). Data routes are served by the
 * MockAdapter. No real network.
 */

import { MockAdapter } from '../../api/adapters/mock';

export const BASE = 'http://127.0.0.1:8080';
export const GOOD_SUBJECT = 'alice';
export const GOOD_CREDENTIAL = 'correct-horse-battery';
/** Distinctive so tests can grep for leaks of it anywhere. */
export const ISSUED_TOKEN = 'tok_SECRET_9f8e7d6c5b4a39281706f5e4d3c2b1a0Zz';

export const AUTH_ENABLED_NOTE =
  'AUTH ENABLED: session gate active (identity/README.md §9, ADR-0006). Public allowlist (path-based) is exactly /openapi.json, /api/v1/health and /api/v1/auth/login; every other path requires a valid Bearer session (401 unauthorized + reason; 503 store_error on store faults).';
export const AUTH_DISABLED_NOTE =
  'AUTH DISABLED: no session store is configured, so this instance serves the legacy UNAUTHENTICATED surface — every route is open to any caller. Configure OLYMPUS_SESSION_DB (or inject session_store) to activate the session gate per ADR-0006; until then run this service ONLY on the trusted loopback/Unix-socket path (ADR-0004).';

export function healthBody(authEnabled: boolean): Record<string, unknown> {
  return {
    service: 'olympus-control-plane',
    api_version: 'v1',
    status: 'ok',
    read_only: true,
    checks: { volume_registry: 'ok', dependency_registry: 'ok' },
    time: '2026-12-30T04:32:33+00:00',
    auth_enabled: authEnabled,
    auth_posture_note: authEnabled ? AUTH_ENABLED_NOTE : AUTH_DISABLED_NOTE,
  };
}

export function loginOkBody(token = ISSUED_TOKEN): Record<string, unknown> {
  return {
    generated_at: '2026-12-30T04:32:34+00:00',
    subject: GOOD_SUBJECT,
    access_token: token,
    token_type: 'Bearer',
    created_at: '2026-12-30T04:32:34.008971+00:00',
    expires_at: '2026-12-30T16:32:34.008971+00:00',
    device_label: null,
  };
}

export const LOGOUT_OK_BODY = {
  generated_at: '2026-12-30T04:32:34+00:00',
  logged_out: true,
  subject: GOOD_SUBJECT,
  revoked_at: '2026-12-30T04:32:34.085247+00:00',
};

export function envelope(code: string, message: string, details: Record<string, unknown> = {}) {
  return { error: { code, message, details } };
}

export const GATE_401_MESSAGE =
  'a valid Bearer session is required for this route (identity/README §9, ADR-0006)';

export function json(status: number, body: unknown, headers: Record<string, string> = {}): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json', ...headers },
  });
}

export interface RecordedRequest {
  method: string;
  path: string;
  url: string;
  authorization: string | null;
  body: string | null;
  credentials: RequestCredentials | undefined;
  cache: RequestCache | undefined;
}

export type LoginMode =
  | 'ok'
  | 'deny'
  | 'rate_limited'
  | 'rate_limited_no_header'
  | 'verifier_not_configured'
  | 'store_error'
  | 'validation_error'
  | 'network'
  | 'drift_token_type';

export interface FakeApiOptions {
  authEnabled?: boolean;
  login?: LoginMode;
  /** Health answers 503 (registry fault) instead of 200. */
  healthDown?: boolean;
  /** Logout behaviour. */
  logout?: 'ok' | 'network' | '503';
  /** Health reports this auth_enabled value regardless of the real gate
   *  (posture drift: a 401-ing proxy, instance skew — SPR2-A8-20 F-1). */
  healthAuthEnabled?: boolean | null;
  /** 403 body for the role gate (default: ADR-0008 role_not_permitted). */
  forbiddenReason?: string;
  /** Hard cap on requests — the fake fails every request after it, so a
   *  client loop can never hang the test runner. */
  maxRequests?: number;
}

/**
 * A fake control plane. `state.revoke(reason)` makes the live session deny
 * with that reason on the next data request; `state.forbidRole()` makes
 * every gated data route answer the ADR-0008 403.
 */
export function createFakeApi(options: FakeApiOptions = {}) {
  const server = new MockAdapter();
  const requests: RecordedRequest[] = [];
  const state = {
    authEnabled: options.authEnabled ?? true,
    login: options.login ?? ('ok' as LoginMode),
    logout: options.logout ?? ('ok' as 'ok' | 'network' | '503'),
    healthDown: options.healthDown ?? false,
    healthAuthEnabled: options.healthAuthEnabled ?? (null as boolean | null),
    forbiddenReason: options.forbiddenReason ?? 'role_not_permitted',
    liveToken: null as string | null,
    denyReason: null as string | null,
    roleForbidden: false,
    /** When set, login waits for this promise before answering. */
    loginGate: null as Promise<void> | null,
  };

  const fetchImpl = (async (input: string | URL | Request, init?: RequestInit) => {
    const url = new URL(String(input));
    const headers = new Headers(init?.headers);
    const method = init?.method ?? 'GET';
    const authorization = headers.get('Authorization');
    if (requests.length >= (options.maxRequests ?? 500)) {
      throw new TypeError('fake API request cap reached (client loop?)');
    }
    requests.push({
      method,
      path: url.pathname,
      url: String(input),
      authorization,
      body: typeof init?.body === 'string' ? init.body : null,
      credentials: init?.credentials,
      cache: init?.cache,
    });

    if (url.pathname === '/api/v1/health') {
      if (state.healthDown) {
        return json(503, envelope('unavailable', 'volume registry unavailable: database is locked'));
      }
      return json(200, healthBody(state.healthAuthEnabled ?? state.authEnabled));
    }

    if (url.pathname === '/api/v1/auth/login' && method === 'POST') {
      if (state.loginGate) await state.loginGate;
      if (!state.authEnabled) {
        return json(503, envelope('unavailable', 'login is unavailable: no session store is configured'));
      }
      const body = JSON.parse(String(init?.body ?? '{}')) as { subject?: string; credential?: string };
      switch (state.login) {
        case 'network':
          throw new TypeError('Failed to fetch');
        case 'rate_limited':
          return json(
            429,
            envelope('rate_limited', 'too many failed login attempts for this subject — wait and retry', {
              reason: 'subject_window',
              retry_after_seconds: 12.2,
            }),
            // F-6 (SPR2-A8-20): header deliberately differs from
            // ceil(details) so "header first" is pinned.
            { 'Retry-After': '45' },
          );
        case 'rate_limited_no_header':
          return json(
            429,
            envelope('rate_limited', 'too many failed login attempts for this subject — wait and retry', {
              reason: 'subject_window',
              retry_after_seconds: 12.2,
            }),
          );
        case 'verifier_not_configured':
          return json(
            503,
            envelope(
              'verifier_not_configured',
              'login is unavailable: no credential verifier is configured (the deployment-side verifier is R2/Pi-gated — identity/README §9.1, ADR-0006 §3); existing sessions still authenticate — the gate does not consult the verifier',
            ),
          );
        case 'store_error':
          return json(503, envelope('store_error', 'login failed: session store fault', { reason: 'store_error' }));
        case 'validation_error':
          return json(400, envelope('validation_error', 'subject exceeds the 256-character store bound (identity/README §8.1)'));
        case 'drift_token_type':
          return json(200, { ...loginOkBody(), token_type: 'bearer' });
        case 'deny':
          break;
        case 'ok':
          if (body.subject === GOOD_SUBJECT && body.credential === GOOD_CREDENTIAL) {
            state.liveToken = ISSUED_TOKEN;
            state.denyReason = null;
            return json(200, loginOkBody());
          }
          break;
      }
      return json(
        401,
        envelope(
          'unauthorized',
          'login denied (reason is machine-readable in details.reason; the credential is never echoed)',
          { reason: 'invalid_credentials' },
        ),
      );
    }

    // Everything else is gated when auth is enabled.
    if (state.authEnabled) {
      const deny = gate(authorization);
      if (deny) return deny;
    }

    if (url.pathname === '/api/v1/auth/logout' && method === 'POST') {
      if (state.logout === 'network') throw new TypeError('Failed to fetch');
      if (state.logout === '503') {
        return json(503, envelope('store_error', 'logout failed: session store refused the revocation', { reason: 'store_error' }));
      }
      state.liveToken = null;
      state.denyReason = 'revoked';
      return json(200, LOGOUT_OK_BODY);
    }

    if (state.roleForbidden) {
      // ADR-0008 console role gate — pending SPR2-A0-10 (mocked only).
      return json(
        403,
        envelope('forbidden', 'this account is not permitted to use the admin console', {
          reason: state.forbiddenReason,
        }),
      );
    }

    const payload = await server.request(url.pathname, {
      query: Object.fromEntries(url.searchParams.entries()),
    });
    return json(200, payload);
  }) as typeof fetch;

  function gate(authorization: string | null): Response | null {
    const unauthorized = (reason: string) =>
      json(401, envelope('unauthorized', GATE_401_MESSAGE, { reason }), { 'WWW-Authenticate': 'Bearer' });
    if (authorization === null) return unauthorized('missing_authorization');
    if (!authorization.startsWith('Bearer ')) return unauthorized('unknown_scheme');
    const token = authorization.slice('Bearer '.length);
    if (state.liveToken === null || token !== state.liveToken) {
      return unauthorized(token === ISSUED_TOKEN && state.denyReason ? state.denyReason : 'unknown_session');
    }
    if (state.denyReason) return unauthorized(state.denyReason);
    return null;
  }

  return {
    fetchImpl,
    requests,
    state,
    /** End the live session server-side with the given gate reason. */
    revoke(reason: 'expired' | 'revoked' | 'unknown_session') {
      state.denyReason = reason;
    },
    forbidRole() {
      state.roleForbidden = true;
    },
    dataRequests() {
      return requests.filter((r) => !r.path.startsWith('/api/v1/auth/') && r.path !== '/api/v1/health');
    },
    logoutRequests() {
      return requests.filter((r) => r.path === '/api/v1/auth/logout');
    },
    healthRequests() {
      return requests.filter((r) => r.path === '/api/v1/health');
    },
    loginRequests() {
      return requests.filter((r) => r.path === '/api/v1/auth/login');
    },
  };
}
