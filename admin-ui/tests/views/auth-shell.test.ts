/**
 * SPR2-A6-08 — app-shell auth gating, sign-in view, sign-out, session-end
 * handling. Mounted with Svelte 5 `mount` + jsdom; the control plane is the
 * fake in tests/support (live-probed envelopes, no real network).
 */

import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { flushSync, mount, unmount } from 'svelte';
import App from '../../src/App.svelte';
import { AuthSessionStore, createAuthApi } from '../../api/auth';
import { createClient } from '../../api/client';
import { MockAdapter } from '../../api/adapters/mock';
import { createHttpTransport } from '../../api/adapters/http';
import { createValidatingTransport } from '../../api/adapters/validate';
import {
  AUTH_DISABLED_NOTE,
  BASE,
  GOOD_CREDENTIAL,
  GOOD_SUBJECT,
  ISSUED_TOKEN,
  createFakeApi,
  type FakeApiOptions,
} from '../support/fake-auth-api';

const mounted: Array<ReturnType<typeof mount>> = [];
let setItemSpy: ReturnType<typeof vi.spyOn>;

beforeEach(() => {
  localStorage.clear();
  sessionStorage.clear();
  setItemSpy = vi.spyOn(Storage.prototype, 'setItem');
});

afterEach(() => {
  while (mounted.length > 0) {
    const instance = mounted.pop();
    if (instance) unmount(instance);
  }
  document.body.innerHTML = '';
  vi.restoreAllMocks();
});

function renderHttpApp(options: FakeApiOptions = {}) {
  const fake = createFakeApi(options);
  const store = new AuthSessionStore();
  const auth = createAuthApi({ baseUrl: BASE, fetchImpl: fake.fetchImpl, store });
  const client = createClient(
    createValidatingTransport(
      createHttpTransport({ baseUrl: BASE, fetchImpl: fake.fetchImpl, session: store }),
    ),
  );
  const target = document.createElement('div');
  document.body.append(target);
  mounted.push(mount(App, { target, props: { client, auth } }));
  flushSync();
  return { target, fake, store, auth };
}

const q = (root: ParentNode, id: string) => root.querySelector(`[data-testid="${id}"]`);

function type(input: HTMLInputElement, value: string) {
  input.value = value;
  input.dispatchEvent(new Event('input', { bubbles: true }));
  flushSync();
}

function fillAndSubmit(target: HTMLElement, subject: string, credential: string) {
  type(target.querySelector<HTMLInputElement>('#signin-subject')!, subject);
  type(target.querySelector<HTMLInputElement>('#signin-credential')!, credential);
  target.querySelector('form')!.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
  flushSync();
}

async function signIn(target: HTMLElement) {
  await vi.waitFor(() => expect(q(target, 'signin-view')).not.toBeNull());
  fillAndSubmit(target, GOOD_SUBJECT, GOOD_CREDENTIAL);
  await vi.waitFor(() => expect(q(target, 'volume-card')).not.toBeNull());
}

function assertNoTokenAnywhere(target: HTMLElement) {
  expect(target.innerHTML).not.toContain(ISSUED_TOKEN);
  expect(document.documentElement.outerHTML).not.toContain(ISSUED_TOKEN);
  expect(setItemSpy).not.toHaveBeenCalled();
  expect(localStorage.length).toBe(0);
  expect(sessionStorage.length).toBe(0);
  expect(document.cookie).toBe('');
}

describe('mock mode — auth not applicable', () => {
  it('never shows sign-in and never reads a health posture', async () => {
    const target = document.createElement('div');
    document.body.append(target);
    const client = createClient(createValidatingTransport(new MockAdapter()));
    mounted.push(mount(App, { target, props: { client } })); // auth defaults to null in mock mode
    flushSync();
    expect(q(target, 'signin-view')).toBeNull();
    expect(q(target, 'posture-checking')).toBeNull();
    expect(q(target, 'auth-posture-banner')).toBeNull();
    expect(q(target, 'signout-button')).toBeNull();
    expect(q(target, 'source-banner')?.textContent).toContain('mock fixture data');
    await vi.waitFor(() => expect(q(target, 'volume-card')).not.toBeNull());
  });
});

describe('http mode — auth disabled (legacy surface)', () => {
  it('shows no sign-in, a persistent AUTH DISABLED banner, and loads the views without a bearer', async () => {
    const { target, fake } = renderHttpApp({ authEnabled: false });
    await vi.waitFor(() => expect(q(target, 'volume-card')).not.toBeNull());
    expect(q(target, 'signin-view')).toBeNull();
    const banner = q(target, 'auth-posture-banner')?.textContent ?? '';
    expect(banner).toContain('Authentication is disabled');
    expect(banner).toContain(AUTH_DISABLED_NOTE);
    expect(fake.dataRequests().every((r) => r.authorization === null)).toBe(true);
    // Persistent: still there after switching section.
    [...target.querySelectorAll<HTMLElement>('nav button')].find((b) => b.textContent?.includes('Alerts'))?.click();
    flushSync();
    expect(q(target, 'auth-posture-banner')).not.toBeNull();
  });
});

describe('http mode — auth enabled', () => {
  it('shows the sign-in screen before any view and issues no data request', async () => {
    const { target, fake } = renderHttpApp();
    await vi.waitFor(() => expect(q(target, 'signin-view')).not.toBeNull());
    expect(target.querySelector('nav')).toBeNull();
    expect(fake.dataRequests()).toHaveLength(0);
    // Accessible form: labelled inputs, live error region.
    expect(target.querySelector('label[for="signin-subject"]')).not.toBeNull();
    expect(target.querySelector('label[for="signin-credential"]')).not.toBeNull();
    expect(target.querySelector<HTMLInputElement>('#signin-credential')?.type).toBe('password');
    expect(q(target, 'signin-status')?.getAttribute('aria-live')).toBe('polite');
  });

  it('signs in, loads views with the bearer attached, and clears the credential field', async () => {
    const { target, fake, store } = renderHttpApp();
    await signIn(target);
    expect(target.querySelector<HTMLInputElement>('#signin-credential')).toBeNull();
    expect(q(target, 'session-subject')?.textContent).toBe(GOOD_SUBJECT);
    expect(fake.dataRequests().length).toBeGreaterThan(0);
    for (const r of fake.dataRequests()) expect(r.authorization).toBe(`Bearer ${ISSUED_TOKEN}`);
    expect(store.bearer()).toBe(ISSUED_TOKEN);
    assertNoTokenAnywhere(target);
  });

  it('clears the credential after a FAILED attempt and shows the deny in the live region', async () => {
    const { target } = renderHttpApp();
    await vi.waitFor(() => expect(q(target, 'signin-view')).not.toBeNull());
    fillAndSubmit(target, GOOD_SUBJECT, 'wrong-horse-battery');
    await vi.waitFor(() => expect(q(target, 'signin-error')).not.toBeNull());
    expect(q(target, 'signin-error')?.textContent).toContain('not accepted');
    expect(q(target, 'signin-error')?.textContent).toContain('invalid_credentials');
    expect(target.querySelector<HTMLInputElement>('#signin-credential')?.value).toBe('');
    expect(target.querySelector<HTMLInputElement>('#signin-subject')?.value).toBe(GOOD_SUBJECT);
    expect(target.querySelector('nav')).toBeNull(); // never a fake success
  });

  it('disables submit while the login request is pending', async () => {
    let release!: () => void;
    const { target, fake } = renderHttpApp();
    fake.state.loginGate = new Promise<void>((r) => (release = r));
    await vi.waitFor(() => expect(q(target, 'signin-view')).not.toBeNull());
    fillAndSubmit(target, GOOD_SUBJECT, GOOD_CREDENTIAL);
    const button = q(target, 'signin-submit') as HTMLButtonElement;
    expect(button.disabled).toBe(true);
    expect(button.textContent).toContain('Signing in');
    // A second submit while pending sends nothing.
    target.querySelector('form')!.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    release();
    await vi.waitFor(() => expect(q(target, 'volume-card')).not.toBeNull());
    expect(fake.loginRequests()).toHaveLength(1);
  });

  it('renders 429 with the Retry-After seconds', async () => {
    const { target } = renderHttpApp({ login: 'rate_limited' });
    await vi.waitFor(() => expect(q(target, 'signin-view')).not.toBeNull());
    fillAndSubmit(target, 'carol', 'bad');
    await vi.waitFor(() => expect(q(target, 'signin-error')).not.toBeNull());
    const text = q(target, 'signin-error')?.textContent ?? '';
    expect(text).toContain('Too many failed sign-in attempts');
    expect(text).toContain('Wait 45 seconds'); // F-6: Retry-After header, not details
  });

  it('renders 503 verifier_not_configured as "sign-in unavailable", never a success', async () => {
    const { target } = renderHttpApp({ login: 'verifier_not_configured' });
    await vi.waitFor(() => expect(q(target, 'signin-view')).not.toBeNull());
    fillAndSubmit(target, GOOD_SUBJECT, GOOD_CREDENTIAL);
    await vi.waitFor(() => expect(q(target, 'signin-error')).not.toBeNull());
    const text = q(target, 'signin-error')?.textContent ?? '';
    expect(text).toContain('Sign-in unavailable');
    expect(text).toContain('verifier_not_configured');
    expect(target.querySelector('nav')).toBeNull();
  });

  it('renders a store fault (503 store_error) as sign-in unavailable', async () => {
    const { target } = renderHttpApp({ login: 'store_error' });
    await vi.waitFor(() => expect(q(target, 'signin-view')).not.toBeNull());
    fillAndSubmit(target, GOOD_SUBJECT, GOOD_CREDENTIAL);
    await vi.waitFor(() => expect(q(target, 'signin-error')?.textContent).toContain('Sign-in unavailable'));
    expect(q(target, 'signin-error')?.textContent).toContain('store_error');
  });

  it('a 401 on a gated route returns to sign-in with a "session ended" message', async () => {
    const { target, fake, store } = renderHttpApp();
    await signIn(target);
    fake.revoke('expired');
    [...target.querySelectorAll<HTMLElement>('nav button')].find((b) => b.textContent?.includes('Alerts'))?.click();
    flushSync();
    await vi.waitFor(() => expect(q(target, 'signin-view')).not.toBeNull());
    expect(q(target, 'signin-notice')?.textContent).toContain('Your session ended');
    expect(q(target, 'signin-notice')?.textContent).toContain('expired');
    expect(store.bearer()).toBeNull();
    expect(target.querySelector('nav')).toBeNull();
  });

  it('a 403 (ADR-0008 role gate, pending SPR2-A0-10) returns to sign-in — not permitted, no re-login loop', async () => {
    const { target, fake, store } = renderHttpApp();
    await vi.waitFor(() => expect(q(target, 'signin-view')).not.toBeNull());
    fake.forbidRole();
    fillAndSubmit(target, GOOD_SUBJECT, GOOD_CREDENTIAL);
    await vi.waitFor(() =>
      expect(q(target, 'signin-notice')?.textContent).toContain(
        'This account is not permitted to use the admin console.',
      ),
    );
    expect(store.bearer()).toBeNull();
    // Give any stray loop a chance, then prove there was exactly one login.
    await new Promise((r) => setTimeout(r, 20));
    expect(fake.loginRequests()).toHaveLength(1);
    expect(q(target, 'signin-view')).not.toBeNull();
  });

  it('F-2: 403 not_permitted sends ONE best-effort logout; the notice stays and nothing loops', async () => {
    const { target, fake } = renderHttpApp({ logout: 'network' });
    await vi.waitFor(() => expect(q(target, 'signin-view')).not.toBeNull());
    fake.forbidRole();
    fillAndSubmit(target, GOOD_SUBJECT, GOOD_CREDENTIAL);
    await vi.waitFor(() => expect(fake.logoutRequests()).toHaveLength(1));
    await new Promise((r) => setTimeout(r, 20));
    expect(fake.logoutRequests()).toHaveLength(1);
    expect(fake.loginRequests()).toHaveLength(1);
    expect(q(target, 'signin-notice')?.textContent).toBe(
      'This account is not permitted to use the admin console.',
    );
  });

  it('F-3: a 403 with another reason stays a per-view refusal — still signed in', async () => {
    const { target, fake, store } = renderHttpApp({ forbiddenReason: 'not_an_authorized_actor' });
    await signIn(target);
    fake.forbidRole();
    [...target.querySelectorAll<HTMLElement>('nav button')].find((b) => b.textContent?.includes('Alerts'))?.click();
    flushSync();
    await vi.waitFor(() => expect(q(target, 'problem-banner')?.textContent).toContain('forbidden'));
    expect(q(target, 'signin-view')).toBeNull();
    expect(q(target, 'session-bar')).not.toBeNull();
    expect(store.bearer()).toBe(ISSUED_TOKEN);
  });

  it('F-4: session-end notices are announced (live region role)', async () => {
    const { target, fake } = renderHttpApp();
    await signIn(target);
    fake.revoke('revoked');
    [...target.querySelectorAll<HTMLElement>('nav button')].find((b) => b.textContent?.includes('Alerts'))?.click();
    flushSync();
    await vi.waitFor(() => expect(q(target, 'signin-notice')).not.toBeNull());
    expect(['status', 'alert']).toContain(q(target, 'signin-notice')?.getAttribute('role'));
  });

  it('F-1: posture says auth disabled but data routes 401 → ONE re-check, then fail closed (bounded)', async () => {
    const { target, fake } = renderHttpApp({ authEnabled: true, healthAuthEnabled: false, maxRequests: 60 });
    await vi.waitFor(() => expect(q(target, 'posture-error')).not.toBeNull());
    await new Promise((r) => setTimeout(r, 50));
    expect(fake.healthRequests()).toHaveLength(2); // initial read + exactly one re-check
    expect(q(target, 'posture-error')?.textContent).toContain('contradict');
    expect(target.querySelector('nav')).toBeNull();
    expect(q(target, 'signin-view')).toBeNull();
    expect(fake.requests.length).toBeLessThan(60);
  });

  it('F-7: a rejected login call renders a generic error (no unhandled rejection)', async () => {
    const { target, auth } = renderHttpApp();
    await vi.waitFor(() => expect(q(target, 'signin-view')).not.toBeNull());
    vi.spyOn(auth, 'login').mockRejectedValue(new Error('boom'));
    fillAndSubmit(target, GOOD_SUBJECT, GOOD_CREDENTIAL);
    await vi.waitFor(() => expect(q(target, 'signin-error')).not.toBeNull());
    expect(q(target, 'signin-error')?.textContent).toContain('Sign-in failed');
    expect(target.querySelector<HTMLInputElement>('#signin-credential')?.value).toBe('');
  });

  it('sign-out revokes on the server and returns to sign-in', async () => {
    const { target, fake, store } = renderHttpApp();
    await signIn(target);
    (q(target, 'signout-button') as HTMLButtonElement).click();
    await vi.waitFor(() => expect(q(target, 'signin-view')).not.toBeNull());
    expect(q(target, 'signin-notice')?.textContent).toContain('Signed out');
    const logout = fake.requests.find((r) => r.path === '/api/v1/auth/logout');
    expect(logout?.authorization).toBe(`Bearer ${ISSUED_TOKEN}`);
    expect(store.bearer()).toBeNull();
    assertNoTokenAnywhere(target);
  });

  it('sign-out clears local state even when the logout call fails, and says so', async () => {
    const { target, store } = renderHttpApp({ logout: 'network' });
    await signIn(target);
    (q(target, 'signout-button') as HTMLButtonElement).click();
    await vi.waitFor(() => expect(q(target, 'signin-view')).not.toBeNull());
    const notice = q(target, 'signin-notice')?.textContent ?? '';
    expect(notice).toContain('server did not confirm the revocation');
    expect(store.bearer()).toBeNull();
  });

  it('a failed health read shows a degraded posture error, no views, no sign-in', async () => {
    const { target, fake } = renderHttpApp({ healthDown: true });
    await vi.waitFor(() => expect(q(target, 'posture-error')).not.toBeNull());
    expect(q(target, 'problem-banner')?.textContent).toContain('unavailable');
    // F-5: fail closed, but say why and that Retry recovers.
    expect(q(target, 'posture-error')?.textContent).toContain(
      'API dependencies unavailable — sign-in disabled until health recovers',
    );
    expect(target.querySelector('nav')).toBeNull();
    expect(q(target, 'signin-view')).toBeNull();
    // Retry once the API recovers.
    fake.state.healthDown = false;
    fake.state.authEnabled = false;
    [...target.querySelectorAll<HTMLButtonElement>('button')].find((b) => b.textContent === 'Retry')?.click();
    await vi.waitFor(() => expect(q(target, 'volume-card')).not.toBeNull());
  });
});
