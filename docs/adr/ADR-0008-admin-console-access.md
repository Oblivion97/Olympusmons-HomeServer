# ADR-0008 — Admin console access: Platform Administrator only

- **Status:** ACCEPTED — owner decision recorded 2026-12-30 (answer: "Platform Admin only")
- **Deciders:** Owner (explicit); recorded by A0
- **Resolves:** ADR-0006 open item "which capability gates the UI shell"; identity/README.md Q2
  (as far as the console is concerned)

## Context

SPR2-A0-07 wired the session gate: every non-public controlplane route requires a valid bearer.
It does not check roles: any authenticated subject can read every admin surface. ARCHITECTURE §6
defines roles but assigns console access to none of them. The optional Read-only Operator holds
no capabilities (identity README Q2).

## Decision

1. **Only `platform_administrator` may use the admin console API.** Every gated controlplane route
   (everything outside the ADR-0006 public allowlist) requires that the authenticated subject
   holds the `platform_administrator` role. Otherwise → **403 `forbidden`** (reason
   `role_not_permitted`). No other role, alone or in combination, grants console access.
2. **Exception — logout:** `POST /api/v1/auth/logout` stays available to any authenticated
   session, so a subject can always revoke its own session.
3. **Read-only Operator stays unused** for the console. Q2 remains open only for future non-console
   surfaces. Media and Backup Administrators use their own applications (Jellyfin/Seerr, restic
   tooling), not this console.
4. **Role source is injected and fails closed.** Sessions carry only the subject. Roles come from a
   role resolver supplied by the deployment (same pattern as the credential verifier). If no
   resolver is configured, or the resolver errors or returns anything unusable, gated routes
   deny. A failed lookup never falls back to "allow".
5. **No change** to ARCHITECTURE §6 capability matrices, `identity.authorize.is_allowed` semantics,
   the session schema, or the public allowlist.

## Consequences

- The controlplane gains a role check after authentication (new task SPR2-A0-10).
- The admin UI must render 403 `role_not_permitted` as "this account may not use the console",
  then sign out.
- Deployment needs one more configured item: the role assignment for the owner's account.
- Domain-scoped admin consoles, if ever wanted, require a new decision.
