/**
 * SPR2-A6-08 — auth module + bearer transport (no live network: the fake
 * control plane in tests/support serves the LIVE-PROBED envelopes).
 */

import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import {
  AuthSessionStore,
  createAuthApi,
  isConsoleRoleDeny,
  type AuthEndedEvent,
} from '../../api/auth';
import { createClient } from '../../api/client';
import { createHttpTransport } from '../../api/adapters/http';
import { createValidatingTransport } from '../../api/adapters/validate';
import { createDefaultAuthApi, createDefaultClient } from '../../api/config';
import { ApiProblem } from '../../api/errors';
import { parseHealthPosture, parseLoginResponse, parseLogoutResponse } from '../../api/guards';
import { API_ERROR_CODES } from '../../api/types';
import {
  BASE,
  GOOD_CREDENTIAL,
  GOOD_SUBJECT,
  ISSUED_TOKEN,
  LOGOUT_OK_BODY,
  createFakeApi,
  healthBody,
  loginOkBody,
  type FakeApiOptions,
} from '../support/fake-auth-api';

function setup(options: FakeApiOptions = {}) {
  const fake = createFakeApi(options);
  const store = new AuthSessionStore();
  const events: AuthEndedEvent[] = [];
  store.subscribe((e) => events.push(e));
  const auth = createAuthApi({ baseUrl: BASE, fetchImpl: fake.fetchImpl, store });
  const client = createClient(
    createValidatingTransport(
      createHttpTransport({ baseUrl: BASE, fetchImpl: fake.fetchImpl, session: store }),
    ),
  );
  return { fake, store, events, auth, client };
}

/** Persistence spies: every Storage write/read and cookie write. */
let storageSpies: Array<ReturnType<typeof vi.spyOn>> = [];
let consoleSpies: Array<ReturnType<typeof vi.spyOn>> = [];
beforeEach(() => {
  localStorage.clear();
  sessionStorage.clear();
  storageSpies = [
    vi.spyOn(Storage.prototype, 'setItem'),
    vi.spyOn(Storage.prototype, 'getItem'),
  ];
  consoleSpies = (['log', 'info', 'warn', 'error', 'debug'] as const).map((m) =>
    vi.spyOn(console, m).mockImplementation(() => {}),
  );
});
afterEach(() => {
  vi.restoreAllMocks();
});

function assertNothingPersistedOrLogged() {
  for (const spy of storageSpies) expect(spy).not.toHaveBeenCalled();
  expect(localStorage.length).toBe(0);
  expect(sessionStorage.length).toBe(0);
  expect(document.cookie).toBe('');
  for (const spy of consoleSpies) {
    for (const call of spy.mock.calls) {
      expect(JSON.stringify(call)).not.toContain(ISSUED_TOKEN);
      expect(JSON.stringify(call)).not.toContain(GOOD_CREDENTIAL);
    }
  }
}

describe('auth guards (drift pins, live-probed shapes)', () => {
  it('reads the live health posture for both gate states', () => {
    const on = parseHealthPosture(healthBody(true));
    expect(on.auth_enabled).toBe(true);
    expect(on.auth_posture_note).toContain('AUTH ENABLED');
    const off = parseHealthPosture(healthBody(false));
    expect(off.auth_enabled).toBe(false);
    expect(off.auth_posture_note).toContain('AUTH DISABLED');
  });

  it('reads a pre-gateway health payload (no posture fields) as auth disabled', () => {
    const legacy = healthBody(false);
    delete legacy['auth_enabled'];
    delete legacy['auth_posture_note'];
    const parsed = parseHealthPosture(legacy);
    expect(parsed.auth_enabled).toBe(false);
    expect(parsed.auth_posture_note).toBeNull();
  });

  it('fails closed on an ambiguous posture or a non-ok status', () => {
    expect(() => parseHealthPosture({ ...healthBody(true), auth_enabled: 'yes' })).toThrow(
      /auth_enabled/,
    );
    expect(() => parseHealthPosture({ ...healthBody(true), status: 'degraded' })).toThrow(/status/);
    expect(() => parseHealthPosture({ ...healthBody(true), auth_posture_note: 3 })).toThrow(
      /auth_posture_note/,
    );
  });

  it('pins the login response and never echoes the token in a drift message', () => {
    expect(parseLoginResponse(loginOkBody()).access_token).toBe(ISSUED_TOKEN);
    for (const drifted of [
      { ...loginOkBody(), token_type: 'bearer' },
      { ...loginOkBody(), access_token: '' },
      { ...loginOkBody(), access_token: 'has space' },
      { ...loginOkBody(), expires_at: 5 },
      ISSUED_TOKEN,
    ]) {
      let caught: unknown;
      try {
        parseLoginResponse(drifted);
      } catch (e) {
        caught = e;
      }
      expect(caught).toBeInstanceOf(ApiProblem);
      expect((caught as ApiProblem).code).toBe('contract_violation');
      expect((caught as ApiProblem).message).not.toContain(ISSUED_TOKEN);
    }
  });

  it('pins the logout response (logged_out literal true)', () => {
    expect(parseLogoutResponse(LOGOUT_OK_BODY).logged_out).toBe(true);
    expect(() => parseLogoutResponse({ ...LOGOUT_OK_BODY, logged_out: false })).toThrow(/logged_out/);
  });

  it('carries the SPR2-A0-07 error codes in the client vocabulary', () => {
    expect(API_ERROR_CODES).toEqual(
      expect.arrayContaining(['store_error', 'rate_limited', 'verifier_not_configured']),
    );
  });

  it('carries the SPR2-A0-10 role-gate 503 codes, which never count as a console role deny', () => {
    expect(API_ERROR_CODES).toEqual(
      expect.arrayContaining(['role_resolver_not_configured', 'role_resolver_error']),
    );
    expect(isConsoleRoleDeny('role_resolver_error', 'role_resolver_error')).toBe(false);
    expect(isConsoleRoleDeny('role_resolver_not_configured', 'role_resolver_not_configured')).toBe(false);
    expect(isConsoleRoleDeny('forbidden', 'role_not_permitted')).toBe(true);
  });
});

describe('login()', () => {
  it('stores the bearer in memory only and returns metadata without the token', async () => {
    const { auth, store, fake } = setup();
    const outcome = await auth.login(GOOD_SUBJECT, GOOD_CREDENTIAL);
    expect(outcome.kind).toBe('signed_in');
    expect(JSON.stringify(outcome)).not.toContain(ISSUED_TOKEN);
    expect(store.bearer()).toBe(ISSUED_TOKEN);
    expect(store.session?.subject).toBe(GOOD_SUBJECT);
    expect(JSON.stringify(store)).not.toContain(ISSUED_TOKEN);
    expect(Object.keys(store)).toEqual([]);

    const req = fake.loginRequests()[0]!;
    expect(req.method).toBe('POST');
    expect(req.authorization).toBeNull(); // login never carries a bearer
    expect(req.credentials).toBe('omit');
    expect(req.cache).toBe('no-store');
    expect(JSON.parse(req.body ?? '{}')).toEqual({ subject: GOOD_SUBJECT, credential: GOOD_CREDENTIAL });
    expect(req.url).not.toContain(GOOD_CREDENTIAL);
    assertNothingPersistedOrLogged();
  });

  it('maps 401 invalid_credentials to a typed deny; nothing stored', async () => {
    const { auth, store } = setup();
    const outcome = await auth.login(GOOD_SUBJECT, 'wrong-horse');
    expect(outcome).toMatchObject({ kind: 'denied', reason: 'invalid_credentials' });
    expect(store.bearer()).toBeNull();
  });

  it('maps 429 with Retry-After (header first, details fallback, ceil)', async () => {
    const a = await setup({ login: 'rate_limited' }).auth.login('carol', 'bad');
    // F-6: header 45 vs details 12.2 → the HEADER wins.
    expect(a).toMatchObject({ kind: 'rate_limited', retryAfterSeconds: 45 });
    const b = await setup({ login: 'rate_limited_no_header' }).auth.login('carol', 'bad');
    expect(b).toMatchObject({ kind: 'rate_limited', retryAfterSeconds: 13 });
  });

  it('maps 503 verifier_not_configured / store_error and network failure to unavailable', async () => {
    const v = await setup({ login: 'verifier_not_configured' }).auth.login('a', 'b');
    expect(v.kind).toBe('unavailable');
    if (v.kind === 'unavailable') expect(v.problem.code).toBe('verifier_not_configured');
    const s = await setup({ login: 'store_error' }).auth.login('a', 'b');
    expect(s.kind === 'unavailable' && s.problem.code).toBe('store_error');
    const n = await setup({ login: 'network' }).auth.login(GOOD_SUBJECT, GOOD_CREDENTIAL);
    expect(n.kind === 'unavailable' && n.problem.code).toBe('unavailable');
    if (n.kind === 'unavailable') expect(n.problem.message).not.toContain(GOOD_CREDENTIAL);
  });

  it('F-7: an unreadable error body is a typed generic failure, never a rejection', async () => {
    const store = new AuthSessionStore();
    const broken = {
      ok: false,
      status: 500,
      headers: new Headers(),
      text: () => Promise.reject(new TypeError('body stream already read')),
      json: () => Promise.reject(new TypeError('body stream already read')),
    } as unknown as Response;
    const auth = createAuthApi({ baseUrl: BASE, store, fetchImpl: (async () => broken) as typeof fetch });
    const outcome = await auth.login(GOOD_SUBJECT, GOOD_CREDENTIAL);
    expect(outcome.kind).toBe('error');
    if (outcome.kind === 'error') expect(outcome.problem.message).not.toContain(GOOD_CREDENTIAL);
    expect(store.bearer()).toBeNull();
  });

  it('maps 400 validation_error to rejected and contract drift to error (store stays empty)', async () => {
    const r = await setup({ login: 'validation_error' }).auth.login('x'.repeat(300), 'b');
    expect(r.kind === 'rejected' && r.problem.code).toBe('validation_error');
    const { auth, store } = setup({ login: 'drift_token_type' });
    const d = await auth.login(GOOD_SUBJECT, GOOD_CREDENTIAL);
    expect(d.kind === 'error' && d.problem.code).toBe('contract_violation');
    expect(store.bearer()).toBeNull();
  });
});

describe('http transport bearer handling', () => {
  it('sends no Authorization when signed out, and the bearer once signed in — read at request time', async () => {
    const { auth, client, fake } = setup({ authEnabled: false });
    await client.listVolumes();
    expect(fake.dataRequests().at(-1)?.authorization).toBeNull();

    fake.state.authEnabled = true;
    await auth.login(GOOD_SUBJECT, GOOD_CREDENTIAL); // SAME client instance
    await client.listVolumes();
    expect(fake.dataRequests().at(-1)?.authorization).toBe(`Bearer ${ISSUED_TOKEN}`);
    expect(fake.dataRequests().at(-1)?.url).not.toContain(ISSUED_TOKEN);
    assertNothingPersistedOrLogged();
  });

  it('401 for the current bearer clears the token and emits session_ended with the reason', async () => {
    const { auth, client, fake, store, events } = setup();
    await auth.login(GOOD_SUBJECT, GOOD_CREDENTIAL);
    fake.revoke('expired');
    await expect(client.listVolumes()).rejects.toMatchObject({ code: 'unauthorized', status: 401 });
    expect(store.bearer()).toBeNull();
    expect(events).toEqual([{ kind: 'session_ended', reason: 'expired' }]);
    // The next request goes out WITHOUT a bearer.
    await expect(client.listVolumes()).rejects.toMatchObject({ code: 'unauthorized' });
    expect(fake.dataRequests().at(-1)?.authorization).toBeNull();
  });

  it('ignores a late 401 from a request issued under an older session', () => {
    const store = new AuthSessionStore();
    const events: AuthEndedEvent[] = [];
    store.subscribe((e) => events.push(e));
    store.establish('new-token', { subject: 'alice', createdAt: 'c', expiresAt: 'e' });
    store.handleDenied(401, 'old-token', 'revoked', 'unauthorized');
    expect(store.bearer()).toBe('new-token');
    expect(events).toEqual([]);
  });

  it('401 with no bearer while signed out signals auth_required (posture changed)', async () => {
    const { client, events } = setup({ authEnabled: true });
    await expect(client.listVolumes()).rejects.toMatchObject({ status: 401 });
    expect(events).toEqual([{ kind: 'auth_required', reason: 'missing_authorization' }]);
  });

  it('403 role_not_permitted (ADR-0008, pending SPR2-A0-10) clears the token and emits not_permitted', async () => {
    const { auth, client, fake, store, events } = setup();
    await auth.login(GOOD_SUBJECT, GOOD_CREDENTIAL);
    fake.forbidRole();
    await expect(client.listVolumes()).rejects.toMatchObject({ code: 'forbidden', status: 403 });
    expect(store.bearer()).toBeNull();
    expect(events).toEqual([{ kind: 'not_permitted', reason: 'role_not_permitted' }]);
    expect(fake.loginRequests()).toHaveLength(1); // no automatic re-login
  });

  it('F-2: on not_permitted fires exactly ONE best-effort logout with the saved token, outcome ignored', async () => {
    const { auth, client, fake, store, events } = setup({ logout: '503' });
    await auth.login(GOOD_SUBJECT, GOOD_CREDENTIAL);
    fake.forbidRole();
    await expect(client.listVolumes()).rejects.toMatchObject({ status: 403 });
    await vi.waitFor(() => expect(fake.logoutRequests()).toHaveLength(1));
    expect(fake.logoutRequests()[0]?.authorization).toBe(`Bearer ${ISSUED_TOKEN}`);
    await new Promise((r) => setTimeout(r, 10));
    // The failed revocation neither re-enters handleDenied/store.end nor adds events.
    expect(events).toEqual([{ kind: 'not_permitted', reason: 'role_not_permitted' }]);
    expect(fake.logoutRequests()).toHaveLength(1);
    expect(fake.loginRequests()).toHaveLength(1);
    expect(store.bearer()).toBeNull();
  });

  it('F-3: a 403 with any other reason is a per-view refusal — the session is kept', async () => {
    const { auth, client, fake, store, events } = setup({ forbiddenReason: 'not_an_authorized_actor' });
    await auth.login(GOOD_SUBJECT, GOOD_CREDENTIAL);
    fake.forbidRole();
    await expect(client.listVolumes()).rejects.toMatchObject({ code: 'forbidden', status: 403 });
    expect(store.bearer()).toBe(ISSUED_TOKEN);
    expect(events).toEqual([]);
    expect(fake.logoutRequests()).toHaveLength(0);
  });

  it('F-3: role_not_permitted under a code other than forbidden is not a console deny', () => {
    const store = new AuthSessionStore();
    const events: AuthEndedEvent[] = [];
    store.subscribe((e) => events.push(e));
    store.establish('t', { subject: 'alice', createdAt: 'c', expiresAt: 'e' });
    store.handleDenied(403, 't', 'role_not_permitted', 'internal');
    expect(store.bearer()).toBe('t');
    expect(events).toEqual([]);
  });

  it('a 403 without a bearer is a plain refusal — no session event', async () => {
    const { client, fake, events } = setup({ authEnabled: false });
    fake.forbidRole();
    await expect(client.listVolumes()).rejects.toMatchObject({ status: 403 });
    expect(events).toEqual([]);
  });

  it('503 store_error from the gate is a degraded problem, not a sign-out', async () => {
    const store = new AuthSessionStore();
    const events: AuthEndedEvent[] = [];
    store.subscribe((e) => events.push(e));
    store.establish('t', { subject: 'alice', createdAt: 'c', expiresAt: 'e' });
    const transport = createHttpTransport({
      baseUrl: BASE,
      session: store,
      fetchImpl: (async () =>
        new Response(
          JSON.stringify({ error: { code: 'store_error', message: 'session store unavailable', details: { reason: 'store_error' } } }),
          { status: 503 },
        )) as typeof fetch,
    });
    await expect(transport.request('/api/v1/volumes')).rejects.toMatchObject({ code: 'store_error', status: 503 });
    expect(store.bearer()).toBe('t');
    expect(events).toEqual([]);
  });
});

describe('logout()', () => {
  it('revokes server-side with the bearer, then clears local state', async () => {
    const { auth, store, fake, events } = setup();
    await auth.login(GOOD_SUBJECT, GOOD_CREDENTIAL);
    const outcome = await auth.logout();
    expect(outcome).toEqual({ kind: 'revoked', revokedAt: LOGOUT_OK_BODY.revoked_at });
    const req = fake.requests.find((r) => r.path === '/api/v1/auth/logout');
    expect(req?.method).toBe('POST');
    expect(req?.authorization).toBe(`Bearer ${ISSUED_TOKEN}`);
    expect(store.bearer()).toBeNull();
    expect(events).toEqual([{ kind: 'signed_out', serverRevoked: true, problem: null }]);
    assertNothingPersistedOrLogged();
  });

  it('clears local state even when the logout call fails (network / 503)', async () => {
    for (const mode of ['network', '503'] as const) {
      const { auth, store, events } = setup({ logout: mode });
      await auth.login(GOOD_SUBJECT, GOOD_CREDENTIAL);
      const outcome = await auth.logout();
      expect(outcome.kind).toBe('local_only');
      expect(store.bearer()).toBeNull();
      expect(store.session).toBeNull();
      expect(events).toHaveLength(1);
      expect(events[0]).toMatchObject({ kind: 'signed_out', serverRevoked: false });
    }
  });
});

describe('mode wiring (config.ts)', () => {
  it('mock mode has no auth API (sign-in never applicable)', () => {
    expect(createDefaultAuthApi({})).toBeNull();
    expect(createDefaultAuthApi({ VITE_API_MODE: 'mock' })).toBeNull();
    expect(createDefaultClient({}).source.mode).toBe('mock');
  });

  it('http mode without a base URL fails closed for posture and login', async () => {
    const auth = createDefaultAuthApi({ VITE_API_MODE: 'http' }, new AuthSessionStore());
    expect(auth).not.toBeNull();
    await expect(auth!.getHealthPosture()).rejects.toMatchObject({ code: 'unavailable' });
    expect((await auth!.login('a', 'b')).kind).toBe('unavailable');
  });

  it('http mode builds a live auth API over the given store', () => {
    const store = new AuthSessionStore();
    const auth = createDefaultAuthApi({ VITE_API_MODE: 'http', VITE_API_BASE_URL: BASE }, store);
    expect(auth?.store).toBe(store);
  });
});
