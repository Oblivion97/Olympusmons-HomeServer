# Olympus Mons — Backup & Recovery (SPR1-A5-01)

Owner: **A5 Backup & Recovery Engineer** · Milestone: **M6 backup beta (groundwork) — software track**
Brief: `agents/briefs/SPR1-A5-01.md` · Architecture: `docs/OLYMPUS_MONs_ARCHITECTURE.md` §6, §10, §11.1, §14 ·
Development plan: `docs/OLYMPUS_MONs_DEVELOPMENT_PLAN.md` §11 (Phase 8) · Survey: `docs/research/arm64-image-survey.md`

> **Status: AUTHORING ONLY (risk class R1).** Everything in `backup/` is authored, reviewed
> and unit-tested host-agnostically. **Nothing has been deployed, executed or applied** — no
> Pi, no Docker, no Samba. Deployment (including the host Samba package, an **R2** change
> scheduled with DEVELOPMENT_PLAN Phase 1/2) is a separate, Pi-gated, owner-approved task.
> Every runtime/behaviour claim in this README that is not measured on the Pi is marked
> **Pi-gated** (AGENT_SYSTEM §2 rule 5; `tests/README.md` rule zero).

---

## 1. What this package provides

| File | Responsibility |
|---|---|
| `backup/compose.yaml` | Syncthing Compose service (pinned image, isolated network, ports, health, limits, paths) |
| `backup/.env.example` | Environment template — copy to `backup/.env` at deployment (gitignored) |
| `backup/smb.conf.template` | Host-Samba configuration **template** (R2, deployment-only) with unit-tested invariants |
| `backup/policy.py` | Pure policy model: per-user quota + folder policies, fail-closed retention/pruning planner, versioning data |
| `tests/backup/` | Unit tests for all invariants above (stdlib `unittest`) |

Consumed contracts: **storage** — `BACKUP_ROOT` is the env-configured managed mount point of a
`registered` volume with a `backup` allocation, expected identity verified by the mount/write
guard before any backup write session (`storage/README.md` §5, §7); **identity** — backup
capabilities and explicit audited grants (`identity/README.md`, `identity/grants.py`).

---

## 2. Image pinning — re-verified at authoring (2026-12-20)

`syncthing/syncthing:2.2.0`, pinned in `compose.yaml` by tag **and** manifest-list digest
(`@sha256:…`); never `:latest` anywhere.

* Registry evidence (Docker Hub v2 API, fetched 2026-12-20, same primary-source method as the survey):
  **[tags?page_size=5&name=2.2](https://hub.docker.com/v2/repositories/syncthing/syncthing/tags?page_size=5&name=2.2)**
* Tag `2.2.0` (pushed 2026-12-08 by upstream maintainer `calmh`) is an OCI manifest list
  (amd64 + **arm64** + arm/v7):
  * manifest-list digest pinned in compose: `sha256:49a99e4b6c1304ecd7b726a0fc04c6481a51aa47b5b1cecfb7b595f2ef4f9078`
  * linux/**arm64** per-arch digest: `sha256:3d09b72bc0452fa73560faff741e5443148cc31f8aa22c15ff965d796d7bb2d0`
    (20,547,119 bytes compressed; last pushed 2026-12-08T10:10:28Z)
* Matches the survey row exactly (`arm64-image-survey.md` §2.8/§4).
* Image behaviour verified from the official Dockerfile at tag `v2.2.0`
  ([Dockerfile](https://raw.githubusercontent.com/syncthing/syncthing/v2.2.0/Dockerfile)):
  `EXPOSE 8384 22000/tcp 22000/udp 21027/udp`; `curl` present (healthcheck); PUID/PGID
  privilege drop via su-exec; binary built `-no-upgrade` (no in-container self-upgrade —
  updates flow through reviewed `docker compose pull`, ARCHITECTURE §16).

A digest-pinned pull on the Pi must be **re-verified at deployment** (registry evidence ≠
local artifact; survey §3). Runtime behaviour (pull, start, sync, resource use) is **Pi-gated, pending**.

## 3. Isolation layout (ARCHITECTURE §11.1)

```
Pi system storage (SSD/root)              Managed backup volume (BACKUP_ROOT)
└─ CONFIG_ROOT/                           └─ users/
   └─ config/        Syncthing config        ├─ alice/        private area (one per user)
                     + index DBs             │  ├─ phone-photos/   sync folder (.stfolder)
                                             │  │  └─ .stversions/ previous versions (restore surface)
                                             │  └─ pc-docs/        sync folder (.stversions)
                                             └─ bob/          ...never readable by alice
```

* **Separate compose project** `olympus-backup`, on a **dedicated bridge network
  `backup-sync`** — no shared network, no shared writable directory with the media or
  platform groups; a media crash cannot stop backups (§11.1).
* **Config on system storage** (`CONFIG_ROOT`), **user data on the managed volume**
  (`BACKUP_ROOT/users`): losing or replacing the backup drive does not lose configuration
  (§11.1 "keep databases and application configs on reliable system storage").
* The container binds **only** `BACKUP_ROOT/users` — the narrow subtree it needs; the rest
  of the volume stays invisible to it (least privilege).
* **Separate service account**: the container drops to `PUID:PGID` (a dedicated backup
  account; values are deployment decisions in `backup/.env`, not the image default 1000).
  Samba accounts are per-user host accounts with **credentials separate from application
  logins** (§6 Account security). Final file-ownership model (service account + Samba
  `force user` vs per-user groups) is a deployment-time decision recorded with A3 — the
  template's `create mask`/`directory mask` (0640/0750) already deny world access.
* **Volume-loss discipline (§11.2):** the backup group must start only after the storage
  manager verifies the expected volume identity at `BACKUP_ROOT`
  (`WriteGuard.assert_write_allowed`, storage/README §7); on drive loss, backup jobs pause —
  a bind-mounted path whose drive vanished must **never** fall back to root-filesystem writes.

## 4. Network exposure — LAN-only (§14)

| Port | Protocol | Binding | Purpose |
|---|---|---|---|
| 22000 | TCP | published on LAN interfaces | sync protocol (TCP) |
| 22000 | UDP (QUIC) | published on LAN interfaces | sync protocol (QUIC) |
| 21027 | UDP | published on LAN interfaces | local discovery broadcast |
| 8384 | TCP | **`127.0.0.1` on the Pi host only** | web GUI — administration |

* Firewall allowlisting (LAN/Tailscale interfaces only) and every published port are **R3/R2
  owner-gated changes at deployment** — this compose file exposes the config but exposes
  **nothing** on any network (authoring only). No router forwarding, ever (§14).
* **Discovery caveat (Pi-gated):** Docker's NAT does not forward subnet broadcasts; LAN
  devices may not auto-discover the container via 21027. Deployment should pair devices by
  **explicit device ID** (recommended) and verify discovery on target.
* **GUI:** loopback-only. Administration reaches it over SSH/Tailscale tunnel (§14 remote
  access); serving it through the platform reverse proxy is a later, separately reviewed R2
  change. General users never need the GUI — they use their SMB share (and later the Phase 5
  UI) for their own files.

## 5. Deletion protection & versioning (§10.2) — the core safety design

Syncthing semantics used (official docs, fetched 2026-12-20:
[file versioning](https://docs.syncthing.net/users/versioning.html),
[folder types](https://docs.syncthing.net/users/foldertypes.html)):

* **"Versioning applies to changes received from other devices"** — when a remote device
  deletes or replaces a file, the receiving side archives the previous copy into
  `.stversions` instead of destroying it.
* **Receive-only folder** — "all changes from the cluster are applied … local changes are
  however not distributed"; documented for "backup destinations".
* Versioning types: `trashcan`, `simple`, `staggered`, `external` (or disabled);
  `cleanoutDays = 0` / `maxAge = 0` mean **"keep forever"**.

### 5.1 Phone case — deletion protection note

Phone folders sync **to** the server; the server-side folder is **receive-only** with
**trash-can versioning, `cleanoutDays = 0`** (keep forever). When a photo is deleted on the
phone, the deletion is *applied* to the server folder (receive-only receives cluster
changes) **but the photo itself is preserved in `.stversions`** — a phone-side deletion
never silently destroys the protected copy; it archives it. Recommended device-side folder
type: **send-only** (server state never rewrites the device). Restores come back through the
user's own share (§6), not by server-side rewrites of the phone.

### 5.2 PC case — versioning note

PC folders use **staggered versioning, `maxAge = 0`** (keep forever) on the receive-only
server folder: every replaced/deleted version lands in `.stversions` on a time-graduated
schedule, giving real version history (§10.1 "PC folder backup and version history").
Recommended device-side folder type: send-receive, so users' edits replicate — the
protection layer is the server's receive-only + versioned copy.

> **`maxAge` unit ambiguity (upstream docs) — resolution owned by the Phase 8 config
> emitter:** the Syncthing documentation is internally inconsistent — the versioning prose
> states the staggered maximum age "in days" ("to keep … for an entire year, use 365")
> while the config parameter reference on the same page states `versioning.params.maxAge`
> is "in seconds" — so before this package's day-based `VersioningStrategy.max_age_days`
> is ever converted into a written folder config, the Phase 8 config emitter must resolve
> the true unit **against the pinned image's actual behavior on the Pi** (2.2.0 at authoring
> time; Pi-gated) and only then emit a value (the fail-closed default `0` = "keep forever"
> is unit-independent and unaffected).

> **Bidirectional deletion is an explicit user choice.** A configuration where a source
> deletion also removes the server copy is representable in `backup/policy.py` **only** with
> `bidirectional_deletion_opt_in=True` (and a still-versioned send-receive folder) — §10.2:
> "unless the user explicitly selects a bidirectional deletion policy". The default model
> never encodes it.

### 5.3 SMB is a transport, never a backup

**SMB is a transport/share, not a backup strategy** (§10.2, normative). The backup is the
versioned receive-only sync copy Syncthing maintains under `BACKUP_ROOT/users`; SMB merely
exposes that copy for reading and restore. Copying a file onto a share creates no versioning,
no deletion protection and no integrity story. Nothing in this package presents SMB access
as a backup.

## 6. Restore workflows

### 6.1 Own-file restore (General Backup User; capability `restore_own_files`)

1. Connect the user's own SMB share (`[backup]`, authenticated as themselves — no guest, §14).
2. Copy the missing file from `<share>/.stversions/…` (previous version) — or from the
   current folder tree — back into place, or to any preferred location.
3. Integrity expectation: the restored copy is byte-identical to the archived version;
   periodic restore tests (§9) verify this in practice (**Pi-gated**).

### 6.2 Previous-version restore (same capability; §10.1)

Versions live in the **same share**, under the folder's `.stversions/` directory (visible by
design — the template sets `hide dot files = no`). The user picks the time-stamped version
they need and copies it out. No admin and no grant is needed for a user to restore their OWN
previous versions — this is `restore_own_files` territory, §6 general-user column "Yes".

Receive-only nuance (documented so nobody is surprised): copying a file back INTO the live
sync folder is a **local change on a receive-only folder** — Syncthing keeps it (it is not
pushed to devices) and flags the folder for "Revert Local Changes". **Do not press Revert
after restoring** — reverting deletes locally-added files. Restoring to any path *outside*
the live folder (or letting the user keep the copy) avoids the state entirely.

### 6.3 Delegated admin recovery — explicit audited grant ONLY

Administrative access to another user's private backup data is **never** implied by any role
(ARCHITECTURE §6: *"Administrative access to another user's private backup data must be
explicit, logged and auditable. Do not treat a generic administrator role as blanket consent
to browse personal files."*) — encoded in the identity contract (`identity/README.md` §4.2,
§6; `identity/grants.py`):

* The cross-user capabilities `access_another_users_files` and `delete_another_users_data`
  are held by **no role** — not Backup Administrator, not Platform Administrator, not any
  combination of roles (test-proven over all 64 role subsets in `tests/identity/`).
* The ONLY path is an explicit **`BackupAccessGrant`** (ordinary, non-secret, revocable
  record): `grant_id`, `subject_user`, `data_owner_user` (must differ), `capabilities`
  (subset of the two cross-user capabilities), `issued_by`, `issued_at`, `reason`,
  `revoked`. Evaluation entry point:
  `identity.grants.is_allowed_with_explicit_grants(...)`.
* Workflow: (1) owner/operator need identified → (2) Backup/Platform admin issues the
  narrowly-scoped grant (one subject, one owner, one capability, written reason) → (3) the
  auth service (Phase 5) writes the audit records §6 requires and enforces any validity
  window (Q4) → (4) the delegated admin performs the recovery **within the grant's scope** →
  (5) the grant is **revoked** immediately after use. Revoked grants allow nothing
  (identity/grants.py: revocation is record state; inert).
* The Samba template mirrors this: `[backup]` binds `%u` to their own directory only; there
  is no "admin share", no guest path, and no wide-open fallback anywhere.

## 7. Retention & pruning — fail closed (§10.2, brief criterion 3)

`backup/policy.py` encodes the rule mechanically (unit-tested):

* **No retention policy object ⇒ no prune action is representable.** `plan_pruning(None, …)`
  raises `PruningNotAllowed`; a `PruneAction` cannot be constructed outside
  `plan_pruning` (module-private authorization token). There is no "empty success" without
  a policy — the absence of a policy is an error, not a zero.
* A `RetentionPolicy` **cannot exist without approval attribution** (`approved_by`,
  `approved_at`, `reason`) — the explicit-auditable pattern from `identity/grants.py`.
  Managing quotas and retention is the §6 Backup Administrator capability
  `manage_quotas_and_retention`.
* The planner only ever addresses **archived** (`.stversions`) copies; the newest
  `keep_last_versions` (≥ 1) are structurally unprunable; the live synced copy is never a
  candidate.
* **This package contains no delete executor.** The planner returns data (action + reason +
  audit attribution). Executing any action is a separate, owner-gated R3 step
  (AGENT_SYSTEM §2 rule 3) with user-visible reporting (§10.2).
* Fail-closed versioning defaults (`backup/policy.py: default_versioning_for`) keep every
  archived version **forever** (`cleanoutDays = 0` / `maxAge = 0`, periodic cleanup
  disabled) until an approved retention policy justifies otherwise.
* Per-user quotas are required positive integers (`quota_bytes`); a user without a
  `UserBackupPolicy` is simply not provisioned — no area, no share, nothing to prune.
  Filesystem quota *enforcement* is a later storage task (storage/README §10); this model is
  the authoritative policy datum that enforcement and the Phase 5 UI will consume.

## 8. Stale-backup detection — plan (§10.1 "backup status, last successful run")

Not implemented in this task (no deployment, no service execution). The deployment plan,
for the Phase 8 implementation task to consume:

1. **Per-folder status source:** Syncthing exposes per-folder/per-device state via its REST
   API (`/rest/db/status`, `/rest/system/connections`) and Prometheus-style metrics — the
   connection/sync state and last-seen times of each device are already data Syncthing
   holds. Capture per (user, folder): `state`, `lastScanAt`, device last-seen.
2. **"Last successful run" definition:** a folder is *fresh* when its device completed a
   scan+sync cycle within its expected interval (per folder policy; e.g. daily for phones).
3. **Staleness rule:** `now - last_successful_sync > interval × slack` (default slack ×2)
   ⇒ stale. The check is a pure comparison — implemented in the control plane (A7/A9
   territory), reading the same policy objects from `backup/policy.py`.
4. **Surfacing:** per-user backup status + quota in the general dashboard (§13 "Personal
   backup status and quota"); stale/stopped folders alert administrators (§12
   notifications). Stale never triggers automatic action on data — alerts only.
5. **Device inventory:** registered devices per user from Syncthing config; drift (new/removed
   device IDs) is an admin-visible audit event (§14 audit logs).

## 9. Integrity checks & restore testing (§10.1, Phase 8 gate)

* Periodic **restore test**: pick a sample file per user, restore from `.stversions` to a
  scratch area, compare (checksum); record the result (DEVELOPMENT_PLAN §11 gate: "A restore
  test is recorded").
* Periodic **integrity check**: Syncthing folder rescans plus (deployment option) filesystem
  scrub of the backup volume; database (`CONFIG_ROOT`) integrity via Syncthing's own
  `syncthing` maintenance tooling — **Pi-gated**, to be selected at deployment.
* Results feed the same status surface as §8. No automatic remediation touches user data.

## 10. Secrets handling (deployment-time secret store; ARCHITECTURE §11.3, §14)

* **No secrets in this repository** (AGENT_SYSTEM §11). `backup/.env` (real paths/UIDs) is
  gitignored; only `.env.example` is committed and contains only placeholder paths.
* **Samba credentials:** per-user entries created at deployment with `smbpasswd` — stored in
  Samba's `passdb` (tdbsam) on the Pi. Never in files, repos, or documentation; the
  `smbpasswd` operations themselves are part of the R2 deployment task.
* **Syncthing GUI/API credentials:** admin user + password and the API key live in
  Syncthing's config under `CONFIG_ROOT` on the Pi, protected by filesystem permissions
  (§11.3: secrets backed up securely, encrypted, access-controlled — the config backup of
  §12 Phase 10 must include it under those protections).
* Backup of the secrets store itself (disaster recovery) is a Phase 10 task — encrypted,
  access-controlled, never in ordinary documentation or source control (§11.3).

## 11. 3-2-1 guidance (ARCHITECTURE §10.3 — normative language)

> **Same-drive copies are never disaster protection.** The first connected drive is a
> storage destination, not a complete disaster-recovery strategy; a second physical disk in
> the same Pi is useful for local redundancy but is still vulnerable to theft, power events
> and site-level damage.

For **irreplaceable** data (personal photos, documents, configuration):

1. **Three copies** — original + server backup + one more.
2. **Two different storage media or failure domains** — e.g. the backup drive and a second
   drive/ejection-safe copy, not two partitions of one disk.
3. **One off-site or otherwise isolated copy** — e.g. an encrypted external drive rotated
   out of the house, or an isolated cloud target; isolated means the off-site copy cannot be
   destroyed by the same event (ransomware, theft, power, fire) as the others.

At minimum: maintain a separate backup of critical personal data and configuration **outside
the primary media drive**, and **verify restores periodically** (§9). The off-site strategy
is an owner decision at deployment — this platform provides the local copy and honest
guidance, not the off-site copy.

## 12. Deployment prerequisites (Pi-gated; R2/R3 items listed, none executed)

1. **Container platform** (DEVELOPMENT_PLAN Phase 2): Docker + Compose on the Pi, service
   accounts and UID/GID inventory, secrets handling established.
2. **Storage readiness** (storage contract): a `registered` volume with a `backup`
   allocation; `BACKUP_ROOT` = its mount point; expected identity verified by the
   mount/write guard **before** the backup group starts (§3 above; §11.2 discipline).
3. **Image re-verification on target:** `docker pull` the digest pin and confirm the
   running image matches the arm64 digest of §2 (survey §3 rule).
4. **Provisioning:** create `CONFIG_ROOT`; per user: create `BACKUP_ROOT/users/<user>`
   (ownership per the A3/A2 ownership model), create the host account + `smbpasswd` entry,
   issue a `UserBackupPolicy` (quota + folders from `backup/policy.py`), add the folder in
   Syncthing (receive-only + versioning per §5), pair the device by device ID.
5. **Samba (R2, Phase 1/2):** install the Debian 13 host package
   (`samba` 2:4.22.11+dfsg-0+deb13u3 — survey §2.9), instantiate
   `backup/smb.conf.template` by replacing `__HOST_ALLOWLIST__`/`__BACKUP_ROOT__`, verify
   with `testparm`, enable `smbd` behind the firewall allowlist. **Guest access stays
   impossible — no exceptions.**
6. **Network exposure (R3, owner-gated):** firewall rules for 22000/tcp+quic and 21027/udp
   on LAN interfaces only; GUI stays loopback (+ optional reviewed reverse-proxy route).
7. **Retention (R3, owner-gated):** only after §10.2's user-visible reporting exists, an
   approved `RetentionPolicy` may be recorded; its planned actions are executed by a
   separately reviewed R3 step — never automatically at deployment.
8. **Target validation gates:** sync round-trip (phone test file), PC versioned backup,
   own-file restore, cross-user isolation (a user cannot browse another user's area),
   source-deletion protection (delete on phone → file survives in `.stversions`), restore
   test recorded (DEVELOPMENT_PLAN §11 acceptance gate).

## 13. Tests & evidence

```bash
# from the repository root — system runtime (3.14.6)
python -m unittest discover -s tests/backup -v
# DSH-bundled runtime (3.12.14)
& "C:\Users\mahmudu.hasan\.dsh\dsh-runtimes\dsh-primary-runtime\dependencies\python\python.exe" -m unittest discover -s tests/backup -v
```

* Stdlib-only, fixtures only; **one `capture_env` evidence record per suite run** under
  `docs/evidence/` (convention: `tests/README.md` §3); dev-host results are never Pi
  evidence (rule zero).
* Suite covers: compose contract (pin/digest, ports, health, limits, paths, no `:latest`),
  Samba template invariants (guest impossible, restrictions present, no wide-open shares,
  placeholders intact), policy model (fail-closed pruning, approval attribution, quota
  validation, layout/traversal guards, versioning cases), doc-drift guards, and the
  identity-contract cross-check (cross-user capabilities exist and are grant-only).
