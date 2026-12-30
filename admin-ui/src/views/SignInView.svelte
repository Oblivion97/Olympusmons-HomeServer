<script lang="ts">
  import type { AuthApi, LoginOutcome, SessionInfo } from '../../api/auth';
  import { ApiProblem } from '../../api/errors';

  /**
   * Sign-in screen (SPR2-A6-08). Shown in http mode when the API reports
   * `auth_enabled: true` and no session is held.
   *
   * - The credential lives in component state only while typed; it is
   *   cleared as soon as the login request settles (success OR failure).
   * - The bearer never reaches this component: `auth.login()` stores it in
   *   the in-memory store and returns only session metadata.
   * - Errors render in an aria-live region; the submit button is disabled
   *   while the request is pending. No success is shown before the backend
   *   confirms it.
   */
  let {
    auth,
    notice = null,
    onSignedIn,
  }: {
    auth: AuthApi;
    /** Why the user is here (session ended, signed out, not permitted…). */
    notice?: { tone: 'info' | 'warning' | 'critical'; text: string } | null;
    onSignedIn: (session: SessionInfo) => void;
  } = $props();

  let subject = $state('');
  let credential = $state('');
  let pending = $state(false);
  let failure: { title: string; text: string; code: string | null } | null = $state(null);

  function describe(outcome: Exclude<LoginOutcome, { kind: 'signed_in' }>) {
    switch (outcome.kind) {
      case 'denied':
        return {
          title: 'Sign-in failed.',
          text: 'The subject or credential was not accepted.',
          code: outcome.reason ?? outcome.problem.code,
        };
      case 'rejected':
        return { title: 'Sign-in request rejected.', text: outcome.problem.message, code: outcome.problem.code };
      case 'rate_limited':
        return {
          title: 'Too many failed sign-in attempts.',
          text:
            outcome.retryAfterSeconds !== null
              ? `Wait ${outcome.retryAfterSeconds} seconds before trying again.`
              : 'Wait before trying again (the server gave no retry time).',
          code: outcome.problem.code,
        };
      case 'unavailable':
        return {
          title: 'Sign-in unavailable.',
          text:
            outcome.problem.code === 'verifier_not_configured'
              ? 'No credential verifier is configured on this control plane, so new sign-ins are refused. ' +
                outcome.problem.message
              : outcome.problem.message,
          code: outcome.problem.code,
        };
      case 'error':
        return { title: 'Sign-in failed.', text: outcome.problem.message, code: outcome.problem.code };
    }
  }

  async function submit(event: SubmitEvent) {
    event.preventDefault();
    if (pending) return;
    pending = true;
    failure = null;
    let outcome: LoginOutcome;
    try {
      outcome = await auth.login(subject.trim(), credential);
    } catch (error) {
      // login() is designed never to reject; if it does anyway, show a
      // generic failure instead of an unhandled rejection (SPR2-A8-20 F-7).
      outcome = {
        kind: 'error',
        problem: new ApiProblem('internal', `Unexpected sign-in failure: ${String(error)}`),
      };
    } finally {
      // Binding: the credential leaves state as soon as the request settles.
      credential = '';
      pending = false;
    }
    if (outcome.kind === 'signed_in') {
      onSignedIn(outcome.session);
    } else {
      failure = describe(outcome);
    }
  }
</script>

<section class="signin" aria-labelledby="signin-heading" data-testid="signin-view">
  <h2 id="signin-heading">Sign in</h2>
  <p class="lede">
    This control plane requires a session. Only accounts permitted to use the
    admin console can continue.
  </p>

  {#if notice}
    <!-- F-4 (SPR2-A8-20): a live region, so screen readers announce why the
         views were replaced by this screen. -->
    <p
      class={`notice ${notice.tone}`}
      role={notice.tone === 'critical' ? 'alert' : 'status'}
      data-testid="signin-notice"
    >
      {notice.text}
    </p>
  {/if}

  <form onsubmit={submit}>
    <label for="signin-subject">Subject (user name)</label>
    <input
      id="signin-subject"
      name="subject"
      type="text"
      autocomplete="username"
      maxlength="256"
      required
      bind:value={subject}
      disabled={pending}
    />

    <label for="signin-credential">Credential</label>
    <input
      id="signin-credential"
      name="credential"
      type="password"
      autocomplete="current-password"
      required
      bind:value={credential}
      disabled={pending}
    />

    <button type="submit" disabled={pending} aria-disabled={pending} data-testid="signin-submit">
      {pending ? 'Signing in…' : 'Sign in'}
    </button>
  </form>

  <div class="status" aria-live="polite" data-testid="signin-status">
    {#if pending}
      <p>Checking with the control plane…</p>
    {:else if failure}
      <p class="notice critical" role="alert" data-testid="signin-error">
        <strong>{failure.title}</strong>
        {failure.text}
        {#if failure.code}<span class="code">({failure.code})</span>{/if}
      </p>
    {/if}
  </div>

  <p class="fine">
    The session token is kept in this tab's memory only — reloading or closing
    the page signs you out of this console.
  </p>
</section>

<style>
  .signin {
    max-width: 26rem;
    margin: 2rem auto;
    background: var(--panel);
    border: 1px solid var(--line);
    border-radius: var(--radius);
    padding: 1.25rem;
    box-shadow: var(--shadow);
  }
  form {
    display: grid;
    gap: 0.35rem;
  }
  label {
    font-weight: 600;
    margin-top: 0.4rem;
  }
  input {
    font: inherit;
    padding: 0.4rem 0.5rem;
    border: 1px solid var(--line);
    border-radius: var(--radius);
  }
  button {
    margin-top: 0.75rem;
    font: inherit;
    padding: 0.45rem 0.7rem;
    border-radius: var(--radius);
    border: 1px solid var(--accent);
    background: var(--accent);
    color: var(--accent-ink);
    cursor: pointer;
  }
  button:disabled {
    opacity: 0.6;
    cursor: progress;
  }
  .notice {
    padding: 0.5rem 0.75rem;
    border-radius: var(--radius);
    border: 1px solid var(--line);
  }
  .info { background: var(--accentchip-bg); color: var(--accentchip-ink); }
  .warning { background: var(--warning-bg); color: var(--warning-ink); }
  .critical { background: var(--critical-bg); color: var(--critical-ink); }
  .code {
    font-family: ui-monospace, monospace;
    font-size: 0.85rem;
  }
  .lede,
  .fine {
    color: var(--muted);
    font-size: 0.9rem;
  }
</style>
