<script lang="ts">
  import { onMount } from 'svelte';
  import type { OlympusAdminClient } from '../../api/client';
  import type { IdentityCapabilitiesResponse, IdentityRolesResponse } from '../../api/types';
  import { ApiProblem, isApiProblem } from '../../api/errors';
  import Notice from '../lib/components/Notice.svelte';
  import ProblemNotice from '../lib/components/ProblemNotice.svelte';
  import { formatTimestamp } from '../lib/format';

  /**
   * Roles & visibility (ARCHITECTURE §6) — reconciled shape.
   * Renders the served role/capability model (`GET /identity/roles`:
   * `role_id` + sorted per-domain capability sets + the §6 grant rule) and
   * the cell-by-cell §6 transcription (`GET /identity/capabilities`, 38
   * cells — reconciliation Q13 "answered (data served)").
   * RECONCILED: grant RECORDS are not served (listing grants is auth-service
   * scope, identity/README.md §6 — deferred); the grants section of the old
   * draft is therefore a deferred-surface note, not rendered data.
   */
  let { client }: { client: OlympusAdminClient } = $props();

  let identity: IdentityRolesResponse | null = $state(null);
  let capabilities: IdentityCapabilitiesResponse | null = $state(null);
  let problem: ApiProblem | null = $state(null);
  let loading = $state(true);
  const live = $derived(client.source.mode === 'http');

  onMount(async () => {
    try {
      const [rolesRes, capsRes] = await Promise.all([
        client.getIdentityRoles(),
        client.getIdentityCapabilities(),
      ]);
      identity = rolesRes;
      capabilities = capsRes;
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
   * decisions — the gateway task must confirm with A3/A0.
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

<h2>Roles &amp; visibility (§6)</h2>

{#if loading}
  <p role="status">Loading identity overview…</p>
{:else if problem}
  <ProblemNotice {problem} />
{:else if identity}
  {#if live}
    <Notice tone="info" title="Live identity data">
      Rendered from <code>/identity/roles</code> + <code>/identity/capabilities</code>
      (the full cell-by-cell §6 transcription, 38 cells — reconciliation Q13).
    </Notice>
  {:else}
    <Notice tone="info" title="Mock identity data (dev fixtures)">
      The tables below transcribe the published identity contract
      (identity/README.md §3–§4) exactly as the API serves them. The
      per-surface mapping at the end lists what each view must check —
      not what is enforced today (this UI has no auth at all yet).
    </Notice>
  {/if}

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
        {#each identity.roles as role (role.role_id)}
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
      Platform Administrator and Read-only Operator hold no media/backup cells
      in §6 (identity Q1/Q2) — encoded as deny-by-default, never silently
      extended.
    </p>
  </section>

  <section aria-labelledby="grants-heading">
    <h3 id="grants-heading">Cross-user access: explicit audited grants only</h3>
    <p>
      Capabilities
      <code>{identity.cross_user_grant_capabilities.join('</code>, <code>')}</code>
      are held by <strong>no role</strong> — not even Platform Administrator.
      The only path is an explicit <code>BackupAccessGrant</code> (revocable,
      audit-attributed). Revoked grants allow nothing.
    </p>
    <blockquote class="grant-rule" data-testid="grant-rule">
      “{identity.grant_rule}” <span class="muted">— ARCHITECTURE §6 grant rule (served verbatim)</span>
    </blockquote>
    <p class="muted" role="note">
      Grant <strong>records</strong> are not served by the read-only API yet
      (listing/issuing grants is auth-service scope, identity/README.md §6 —
      deferred). The former example-grants fixtures were removed with the
      reconciled response shape; grant rendering returns with the gateway
      task that actually serves them.
    </p>
  </section>

  {#if capabilities}
    <section aria-labelledby="cells-heading">
      <h3 id="cells-heading">
        §6 permission tables, cell by cell ({capabilities.cells.length} cells)
      </h3>
      <p class="muted">
        Exact transcription served by <code>/identity/capabilities</code>
        (20 media + 18 backup cells, table order preserved) — the data each
        surface gate must consult (Q13).
      </p>
      <table data-testid="capability-cells">
        <thead>
          <tr>
            <th scope="col">Domain</th>
            <th scope="col">Row (§6)</th>
            <th scope="col">Column</th>
            <th scope="col">Cell</th>
            <th scope="col">Capability id</th>
            <th scope="col">Granted roles</th>
            <th scope="col">Grant-gated</th>
          </tr>
        </thead>
        <tbody>
          {#each capabilities.cells as cell, index (cell.domain + ':' + cell.row + ':' + cell.column + ':' + index)}
            <tr>
              <td>{cell.domain}</td>
              <td>{cell.row}</td>
              <td>{cell.column}</td>
              <td>{cell.cell}</td>
              <td>{#if cell.capability}<code>{cell.capability}</code>{:else}<span class="muted">—</span>{/if}</td>
              <td>{cell.granted_roles.length > 0 ? cell.granted_roles.join(', ') : 'none'}</td>
              <td>{cell.requires_explicit_grant ? 'yes — explicit audited grant' : 'no'}</td>
            </tr>
          {/each}
        </tbody>
      </table>
    </section>
  {/if}

  <section aria-labelledby="surfaces-heading">
    <h3 id="surfaces-heading">Per-surface visibility checks (placeholder)</h3>
    <table>
      <thead>
        <tr>
          <th scope="col">Admin surface</th>
          <th scope="col">Capability the gateway must check</th>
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
  .grant-rule {
    margin: 0.5rem 0;
    padding: 0.5rem 0.75rem;
    border-left: 4px solid var(--accent);
    background: var(--notice-bg);
    color: var(--notice-ink);
    border-radius: var(--radius);
    font-size: 0.92rem;
  }
</style>
