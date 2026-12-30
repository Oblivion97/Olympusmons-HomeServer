<script lang="ts">
  import { onDestroy, untrack } from 'svelte';
  import type { OlympusAdminClient } from '../api/client';
  import { createDefaultAuthApi, createDefaultClient } from '../api/config';
  import type { AuthApi, AuthEndedEvent, SessionInfo } from '../api/auth';
  import { ApiProblem } from '../api/errors';
  import type { HealthPostureView } from '../api/types';
  import { formatTimestamp } from './lib/format';
  import ProblemNotice from './lib/components/ProblemNotice.svelte';
  import SignInView from './views/SignInView.svelte';
  import VolumesView from './views/VolumesView.svelte';
  import ExplorerView from './views/ExplorerView.svelte';
  import AuditView from './views/AuditView.svelte';
  import AdmissionView from './views/AdmissionView.svelte';
  import AlertsView from './views/AlertsView.svelte';
  import BackupView from './views/BackupView.svelte';
  import MediaView from './views/MediaView.svelte';
  import RolesView from './views/RolesView.svelte';

  type ViewId =
    | 'volumes'
    | 'explorer'
    | 'audit'
    | 'admission'
    | 'alerts'
    | 'backup'
    | 'media'
    | 'roles';

  const NAV: ReadonlyArray<{ id: ViewId; label: string }> = [
    { id: 'volumes', label: 'Volumes & drives' },
    { id: 'explorer', label: 'Storage Explorer' },
    { id: 'audit', label: 'Audit history' },
    { id: 'admission', label: 'Admission status' },
    { id: 'alerts', label: 'Alerts' },
    { id: 'backup', label: 'Backup status' },
    { id: 'media', label: 'Media status' },
    { id: 'roles', label: 'Roles & visibility' },
  ];

  /*
   * SPR2-A6-08 auth gating. `auth` is null in mock mode (auth not
   * applicable: no sign-in, views render immediately). In http mode the
   * shell first reads GET /api/v1/health:
   *   auth_enabled false → views + a persistent AUTH DISABLED posture banner;
   *   auth_enabled true  → sign-in screen until a session is established.
   * Session ends (401 session gate / 403 console role gate / sign-out) come
   * from the in-memory store's events and always return to sign-in.
   */
  let {
    client = createDefaultClient(import.meta.env),
    auth = createDefaultAuthApi(import.meta.env),
  }: { client?: OlympusAdminClient; auth?: AuthApi | null } = $props();

  type Phase = 'checking' | 'posture_error' | 'signin' | 'ready';
  type SignInNotice = { tone: 'info' | 'warning' | 'critical'; text: string };

  let phase: Phase = $state(untrack(() => (auth ? 'checking' : 'ready')));
  let posture: HealthPostureView | null = $state(null);
  let postureProblem: ApiProblem | null = $state(null);
  let session: SessionInfo | null = $state(null);
  let signInNotice: SignInNotice | null = $state(null);
  let signingOut = $state(false);

  let active: ViewId = $state('volumes');
  const source = $derived(client.source);

  const views: Record<ViewId, typeof VolumesView> = {
    volumes: VolumesView,
    explorer: ExplorerView,
    audit: AuditView,
    admission: AdmissionView,
    alerts: AlertsView,
    backup: BackupView,
    media: MediaView,
    roles: RolesView,
  };

  const ActiveView = $derived(views[active]);

  const REASON_TEXT: Readonly<Record<string, string>> = {
    expired: 'the session expired',
    revoked: 'the session was revoked',
    unknown_session: 'the server no longer recognises this session',
    missing_authorization: 'the request carried no session',
    malformed_authorization: 'the session header was malformed',
    unknown_scheme: 'the session header used an unknown scheme',
  };

  function onAuthEnded(event: AuthEndedEvent): void {
    session = null;
    switch (event.kind) {
      case 'signed_out':
        signInNotice = event.serverRevoked
          ? { tone: 'info', text: 'Signed out. The session was revoked on the server.' }
          : {
              tone: 'warning',
              text:
                'Signed out in this tab, but the server did not confirm the revocation' +
                (event.problem ? ` (${event.problem.code}: ${event.problem.message})` : '') +
                '. The session may stay valid on the server until it expires.',
            };
        phase = 'signin';
        break;
      case 'session_ended':
        signInNotice = {
          tone: 'warning',
          text:
            'Your session ended' +
            (event.reason ? ` — ${REASON_TEXT[event.reason] ?? event.reason}` : '') +
            '. Sign in again to continue.',
        };
        phase = 'signin';
        break;
      case 'not_permitted':
        // ADR-0008: console access is platform_administrator only. No
        // automatic re-login — the user decides whether to use another account.
        signInNotice = {
          tone: 'critical',
          text: 'This account is not permitted to use the admin console.',
        };
        phase = 'signin';
        break;
      case 'auth_required':
        // Only meaningful while views are shown; in-flight 401s that land
        // after the shell already left 'ready' are ignored (bounded).
        if (phase !== 'ready') break;
        signInNotice = {
          tone: 'warning',
          text: 'The control plane now requires sign-in.',
        };
        void checkPosture({ afterAuthRequired: true });
        break;
    }
  }

  /**
   * Read the health posture. `afterAuthRequired`: this re-check was caused by
   * a 401 sent WITHOUT a bearer. If the API STILL reports auth disabled, the
   * posture contradicts the gate (401-ing proxy, instance skew, pre-gateway
   * health) — fail closed instead of remounting the views, which would loop
   * health ↔ data forever (SPR2-A8-20 F-1). Only a manual Retry re-reads.
   */
  async function checkPosture(opts: { afterAuthRequired?: boolean } = {}): Promise<void> {
    if (!auth) return;
    phase = 'checking';
    postureProblem = null;
    try {
      const read = await auth.getHealthPosture();
      posture = read;
      if (!read.auth_enabled && opts.afterAuthRequired) {
        signInNotice = null;
        postureProblem = new ApiProblem(
          'unauthorized',
          'The API reports authentication disabled, yet it denied a request without a session ' +
            '(401). The posture and the gate contradict each other, so no data view is shown — ' +
            'check the deployment (proxy / instance), then Retry.',
        );
        phase = 'posture_error';
      } else if (!read.auth_enabled) {
        phase = 'ready';
      } else if (auth.store.session) {
        session = auth.store.session;
        phase = 'ready';
      } else {
        phase = 'signin';
      }
    } catch (error) {
      postureProblem =
        error instanceof ApiProblem
          ? error
          : new ApiProblem('internal', `Unexpected client error: ${String(error)}`);
      phase = 'posture_error';
    }
  }

  function onSignedIn(info: SessionInfo): void {
    session = info;
    signInNotice = null;
    phase = 'ready';
  }

  async function signOut(): Promise<void> {
    if (!auth || signingOut) return;
    signingOut = true;
    try {
      await auth.logout(); // ends the local session in every case
    } finally {
      signingOut = false;
    }
  }

  const unsubscribe = untrack(() => auth?.store.subscribe(onAuthEnded));
  onDestroy(() => unsubscribe?.());
  untrack(() => {
    if (auth) void checkPosture();
  });
</script>

<a class="skip-link" href="#main-content">Skip to content</a>

<div class="shell">
  <header class="masthead">
    <h1>Olympus Mons — Admin Command Center</h1>
    <p class="scaffold-banner" role="note" data-testid="source-banner">
      {#if source.mode === 'http'}
        <strong>Read-only console — live control-plane data.</strong>
        {source.note}.
        {#if !auth}
          Auth posture not checked by this shell.
        {/if}
      {:else}
        <strong>Read-only console — mock fixture data.</strong>
        {source.note}; set <code>VITE_API_MODE=http</code> (+ base URL) to
        consume the live control-plane API (README §5).
      {/if}
      No mutation is offered anywhere; destructive workflows arrive only in a
      later task with impact preview + confirmation.
    </p>
    {#if posture && !posture.auth_enabled}
      <p class="posture-banner" role="note" data-testid="auth-posture-banner">
        <strong>Authentication is disabled on this control plane.</strong>
        {posture.auth_posture_note ??
          'The API reports no session gate (auth_enabled: false): every route is open to any caller.'}
      </p>
    {/if}
    {#if phase === 'ready' && session}
      <div class="session-bar" data-testid="session-bar">
        <span>
          Signed in as <strong data-testid="session-subject">{session.subject}</strong>
          · session expires {formatTimestamp(session.expiresAt)}
        </span>
        <button
          type="button"
          onclick={signOut}
          disabled={signingOut}
          data-testid="signout-button"
        >
          {signingOut ? 'Signing out…' : 'Sign out'}
        </button>
      </div>
    {/if}
  </header>

  {#if phase === 'checking'}
    <p class="checking" role="status" data-testid="posture-checking">
      Checking the control plane's authentication posture…
    </p>
  {:else if phase === 'posture_error' && postureProblem}
    <section data-testid="posture-error">
      <ProblemNotice problem={postureProblem} />
      <p role="status">
        {#if postureProblem.status === 503}
          <strong>API dependencies unavailable — sign-in disabled until health recovers.</strong>
          The health check failed, so the console cannot tell whether sign-in is
          required; it stays closed rather than guess (fail closed).
        {:else if postureProblem.code === 'unauthorized'}
          <strong>The API's auth posture and its gate contradict each other.</strong>
        {:else}
          The console cannot tell whether sign-in is required, so no data view is
          shown.
        {/if}
        <button type="button" onclick={() => void checkPosture()}>Retry</button>
      </p>
    </section>
  {:else if phase === 'signin' && auth}
    <SignInView {auth} notice={signInNotice} {onSignedIn} />
  {:else}
    <div class="columns">
      <nav aria-label="Admin sections">
        <ul>
          {#each NAV as item (item.id)}
            <li>
              <button
                type="button"
                class:active={active === item.id}
                aria-current={active === item.id ? 'page' : undefined}
                onclick={() => (active = item.id)}
              >
                {item.label}
              </button>
            </li>
          {/each}
        </ul>
      </nav>

      <main id="main-content">
        <ActiveView {client} />
      </main>
    </div>
  {/if}
</div>

<style>
  .shell {
    max-width: 1080px;
    margin: 0 auto;
    padding: 1rem;
  }
  .masthead h1 {
    font-size: 1.35rem;
  }
  .scaffold-banner {
    background: var(--warning-bg);
    color: var(--warning-ink);
    border-radius: var(--radius);
    padding: 0.5rem 0.75rem;
    font-size: 0.9rem;
  }
  .posture-banner {
    background: var(--critical-bg);
    color: var(--critical-ink);
    border-radius: var(--radius);
    padding: 0.5rem 0.75rem;
    font-size: 0.9rem;
  }
  .session-bar {
    display: flex;
    justify-content: space-between;
    align-items: center;
    gap: 0.75rem;
    margin-bottom: 0.75rem;
    font-size: 0.9rem;
  }
  .session-bar button {
    font: inherit;
    padding: 0.3rem 0.7rem;
    border-radius: var(--radius);
    border: 1px solid var(--line);
    background: var(--panel);
    cursor: pointer;
  }
  .checking {
    color: var(--muted);
  }
  .columns {
    display: grid;
    grid-template-columns: 15rem 1fr;
    gap: 1rem;
    align-items: start;
  }
  nav ul {
    list-style: none;
    margin: 0;
    padding: 0;
    display: grid;
    gap: 0.25rem;
    position: sticky;
    top: 1rem;
  }
  nav button {
    width: 100%;
    text-align: left;
    font: inherit;
    padding: 0.45rem 0.7rem;
    border-radius: var(--radius);
    border: 1px solid var(--line);
    background: var(--panel);
    cursor: pointer;
  }
  nav button.active {
    background: var(--accent);
    color: var(--accent-ink);
    border-color: var(--accent);
  }
  main {
    background: var(--panel);
    border: 1px solid var(--line);
    border-radius: var(--radius);
    padding: 1rem;
    box-shadow: var(--shadow);
    min-height: 60vh;
  }
  @media (max-width: 720px) {
    .columns {
      grid-template-columns: 1fr;
    }
    nav ul {
      position: static;
      grid-template-columns: repeat(auto-fit, minmax(10rem, 1fr));
    }
  }
</style>
