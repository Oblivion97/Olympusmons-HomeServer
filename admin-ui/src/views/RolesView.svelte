<script lang="ts">
  import { onMount } from 'svelte';
  import type { OlympusAdminClient } from '../../api/client';
  import type { IdentityOverviewResponse } from '../../api/types';
  import { ApiProblem, isApiProblem } from '../../api/errors';
  import Notice from '../lib/components/Notice.svelte';
  import { formatTimestamp } from '../lib/format';

  /**
   * Roles & visibility notes (ARCHITECTURE §6) — placeholder form.
   * Shows the encoded role/capability model (identity contract), the
   * grant-gated cross-user capabilities, and per-surface capability checks
   * each future view must perform (identity/README.md §8 Q1–Q3 flagged).
   */
  let { client }: { client: OlympusAdminClient } = $props();

  let identity: IdentityOverviewResponse | null = $state(null);
  let problem: ApiProblem | null = $state(null);
  let loading = $state(true);

  onMount(async () => {
    try {
      identity = await client.getIdentityOverview();
    } catch (cause) {
      problem = isApiProblem(cause) ? cause : new ApiProblem('unavailable', String(cause));
    } finally {
      loading = false;
    }
  });

  /**
   * Placeholder mapping: which capability each admin surface must check before
   * it can be enabled for a role (identity/README.md §8 Q3 — check the exact
   * capability; there is no subsumption). Statuses are open questions, not
   * decisions — Phase 5 must confirm with A3/A0.
   */
  const SURFACE_NOTES: ReadonlyArray<{ surface: string; capability: string; status: string }> = [
    {
      surface: 'Volumes & drives overview',
      capability: 'TBD — platform-tier view (no §6 media/backup cell exists)',
      status: 'open (identity Q1/Q2): which roles may see storage inventory at all?',
    },
    {
      surface: 'Storage Explorer — file→drive lookup',
      capability: 'view_physical_drive_inventory (backup admin) vs platform-tier view',
      status: 'open (identity Q2): drive inventory for non-backup-admins is undefined in §6',
    },
    {
      surface: 'Storage Explorer — private backup file entries',
      capability: 'view_own_files — the OWNER only; any other viewer needs an explicit grant',
      status: 'enforced (§6): private filenames are never exposed to unauthorized users',
    },
    {
      surface: 'Admission / resource details',
      capability: 'view_system_resource_details (full) vs view_limited_system_status (limited)',
      status: 'encoded; no subsumption between full and limited (identity Q3)',
    },
    {
      surface: 'Backup status (quotas, retention)',
      capability: 'manage_quotas_and_retention (edit) / view_own_files (own data only)',
      status: 'encoded; edit actions stay disabled in this scaffold',
    },
    {
      surface: 'Cross-user backup recovery',
      capability: 'access_another_users_files / delete_another_users_data',
      status: 'grant-only: held by NO role, explicit audited grant required (§6, test-proven)',
    },
  ];
</script>

<h2>Roles &amp; visibility (§6 — placeholder)</h2>

{#if loading}
  <p role="status">Loading identity overview…</p>
{:else if problem}
  <Notice tone="critical" title={`Data unavailable (${problem.code})`}>{problem.message}</Notice>
{:else if identity}
  <Notice tone="info" title="Placeholder notes (scaffold)">
    The tables below transcribe the published identity contract
    (identity/README.md §3–§4). The per-surface mapping at the end is a
    placeholder for the Phase 5 API task — it lists what each view must check,
    not what is enforced today (this scaffold has no auth at all).
  </Notice>

  <section aria-labelledby="roles-heading">
    <h3 id="roles-heading">Roles and capabilities (§6 transcription)</h3>
    <table data-testid="roles-table">
      <thead>
        <tr>
          <th scope="col">Role</th>
          <th scope="col">Media capabilities</th>
          <th scope="col">Backup capabilities</th>
        </tr>
      </thead>
      <tbody>
        {#each identity.roles as role (role.role)}
          <tr>
            <th scope="row">{role.display_name}</th>
            <td>
              {#if role.media_capabilities.length === 0}
                <span class="muted">none (deny-by-default)</span>
              {:else}
                {role.media_capabilities.length} — {role.media_capabilities.join(', ')}
              {/if}
            </td>
            <td>
              {#if role.backup_capabilities.length === 0}
                <span class="muted">none (deny-by-default)</span>
              {:else}
                {role.backup_capabilities.length} — {role.backup_capabilities.join(', ')}
              {/if}
            </td>
          </tr>
        {/each}
      </tbody>
    </table>
    <p class="muted">
      Platform Administrator and Read-only Operator hold no media/backup cells in
      §6 (identity Q1/Q2) — encoded as deny-by-default, never silently extended.
    </p>
  </section>

  <section aria-labelledby="grants-heading">
    <h3 id="grants-heading">Cross-user access: explicit audited grants only</h3>
    <p>
      Capabilities <code>{identity.grant_gated_capabilities.join('</code>, <code>')}</code>
      are held by <strong>no role</strong> — not even Platform Administrator.
      The only path is an explicit <code>BackupAccessGrant</code> (revocable,
      audit-attributed). Revoked grants allow nothing.
    </p>
    <ul class="grants">
      {#each identity.grants as grant (grant.grant_id)}
        <li data-testid="grant-row">
          <strong>{grant.grant_id}</strong> — {grant.subject_user} → {grant.data_owner_user}
          ({grant.capabilities.join(', ')})
          {#if grant.revoked}
            <span class="chip warning">revoked — inert</span>
          {:else}
            <span class="chip ok">active</span>
          {/if}
          <br />
          <span class="muted">
            issued by {grant.issued_by} at {formatTimestamp(grant.issued_at)} — {grant.reason}
          </span>
        </li>
      {/each}
    </ul>
  </section>

  <section aria-labelledby="surfaces-heading">
    <h3 id="surfaces-heading">Per-surface visibility checks (placeholder)</h3>
    <table>
      <thead>
        <tr>
          <th scope="col">Admin surface</th>
          <th scope="col">Capability the Phase 5 API must check</th>
          <th scope="col">Status</th>
        </tr>
      </thead>
      <tbody>
        {#each SURFACE_NOTES as note (note.surface)}
          <tr>
            <th scope="row">{note.surface}</th>
            <td><code>{note.capability}</code></td>
            <td>{note.status}</td>
          </tr>
        {/each}
      </tbody>
    </table>
  </section>
{/if}

<style>
  section {
    margin-bottom: 1.25rem;
  }
  table {
    width: 100%;
    border-collapse: collapse;
    font-size: 0.88rem;
    margin: 0.4rem 0;
  }
  th, td {
    text-align: left;
    border-bottom: 1px solid var(--line);
    padding: 0.35rem 0.45rem;
    vertical-align: top;
  }
  .muted {
    color: var(--muted);
    font-size: 0.88em;
  }
  .grants {
    padding-left: 1.1rem;
    font-size: 0.9rem;
  }
  .chip {
    display: inline-block;
    padding: 0.05rem 0.5rem;
    border-radius: 999px;
    font-size: 0.78rem;
    font-weight: 600;
  }
  .chip.ok { background: var(--ok-bg); color: var(--ok-ink); }
  .chip.warning { background: var(--warning-bg); color: var(--warning-ink); }
</style>
