# Olympus Mons — Backup & Recovery (SPR1-A5-01, extended by SPR2-A5-01)

Owner: **A5 Backup & Recovery Engineer** · Milestone: **M6 backup beta (groundwork) — software track**, extended by **M8 groundwork — Phase 10 recovery model**
Brief: `agents/briefs/SPR1-A5-01.md` + `agents/briefs/SPR2-A5-01.md` · Architecture: `docs/OLYMPUS_MONs_ARCHITECTURE.md` §6, §10, §11.1–§11.4, §14 ·
Development plan: `docs/OLYMPUS_MONs_DEVELOPMENT_PLAN.md` §11 (Phase 8), §13 (Phase 10 recovery) · Survey: `docs/research/arm64-image-survey.md`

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
| `backup/recovery.py` | **Pure recovery model (SPR2-A5-01):** §11.3 recovery manifest (fail-closed completeness), ordered restore plan with verification gates, backup schedule with §10.3 off-site pointer |
| `backup/restic.py` | **Pure restic command BUILDER (SPR2-A5-03, ADR-0007):** per-user `ResticRepoSpec`, validated argv lists for backup/check/restore/dump/snapshots/forget/prune — executes nothing (§18) |
| `backup/templates/` | `sshd-restic-snippet.conf` (internal-sftp chroot per user, R2) and `restic-client.md` (Windows pinned client) |
| `backup/runbooks/pc-backup.md` | restic PC-backup enablement runbook (Pi-gated, R2/R3 steps marked) |
| `tests/backup/` | Unit tests for all invariants above (stdlib `unittest`) |

Consumed contracts: **storage** — `BACKUP_ROOT` is the env-configured managed mount point of a
`registered` volume with a `backup` allocation, expected identity verified by the mount/write
guard before any backup write session (`storage/README.md` §5, §7); **identity** — backup
capabilities and explicit audited grants (`identity/README.md`, `identity/grants.py`);
**monitoring** — the dedicated notification store (`notification-schema` v1, SPR2-A7-03) whose
database is one of the backed-up §11.3 items.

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
  evidence (rule zero). Evidence file names follow `YYYYMMDD-<TASK-ID>-<runtime>-env.json`
  and `-suite.log`.
* Suite covers: compose contract (pin/digest, ports, health, limits, paths, no `:latest`),
  Samba template invariants (guest impossible, restrictions present, no wide-open shares,
  placeholders intact), policy model (fail-closed pruning, approval attribution, quota
  validation, layout/traversal guards, versioning cases), doc-drift guards, the
  identity-contract cross-check (cross-user capabilities exist and are grant-only), and —
  since SPR2-A5-01 — the recovery model (`test_recovery.py`): §11.3 manifest completeness
  (missing category → refuse), restore-plan ordering (out-of-order → refuse), secret-item
  rules (encryption required for secret locations; no secret values accepted anywhere),
  schedule model (retention pointer, §10.3 off-site pointer), and the recovery doc-contract
  guards for §14–§17 below; since SPR2-A5-03 the restic builder (`test_restic.py`):
  policy-derived keep flags and the no-policy refusal, prune token gate, traversal/layout
  guards, password-env enforcement, restore-target validation, the grep-proof of zero
  execution capability across `backup/`, and the sshd/client template scans.

---

## 14. Recovery manifest (SPR2-A5-01, ARCHITECTURE §11.3) — the manifest contract

`backup/recovery.py` defines the pure recovery model. It contains **no execution**: no backup
runs, no file copies, no encryption. It is the WHAT and HOW-VERIFIED contract that the future
recovery executor (Pi-gated, owner-approved) and the control-plane Recovery center (§13 item 11)
consume. Schema stamp: `recovery-manifest/1` (`RECOVERY_MANIFEST_SCHEMA`).

### 14.1 The §11.3 categories

ARCHITECTURE §11.3 enumerates what must be backed up. The manifest holds **exactly one
`RecoveryItem` per category, in the canonical enumeration order**:

| # | Category | §11.3 bullet | Default source patterns (placeholders) | Secret-bearing |
|---|---|---|---|---|
| 1 | `compose` | "Compose definitions and environment templates." | `/<repo>/backup/compose.yaml`, `/<repo>/backup/.env.example`, `/<repo>/media/compose.yaml`, `/<repo>/media/.env.example` | no (templates are placeholder-only) |
| 2 | `config` | "Application configuration." | `/<backup CONFIG_ROOT>/config/**`, `/<media CONFIG_ROOT>/**`, `/<SAMBA_CONFIG>/smb.conf`, `/<SECRET_STORE>/**` | **yes** |
| 3 | `identity` | "User/role configuration." | `/<controlplane config root>/identity/**` | no (credentials live only in the secret store) |
| 4 | `storage_registry` | "Storage registry and allocation metadata." | registry DB, dependency-registry DB, file-inventory DB (storage/README §4, §8, §11) | no |
| 5 | `notification_db` | "Databases and metadata." — split out explicitly: the dedicated notification store (`notification-schema` v1, SPR2-A7-03) | `/<NOTIFICATION_DB>` | no |
| 6 | `database` | "Databases and metadata." (remainder — control-plane operational state, future auth store) | `/<CONTROLPLANE_DB>` | **yes** (fail-closed: may carry credential/session material) |
| 7 | `proxy` | "Reverse-proxy configuration." | `/<PROXY_CONFIG_ROOT>/**` | **yes** (fail-closed: proxy configs commonly embed access credentials) |
| 8 | `monitoring` | "Monitoring and alert configuration." | `/<MONITORING_CONFIG_ROOT>/**` | no (channel credentials live in the secret store) |
| 9 | `instructions` | "Recovery instructions." | `/<repo>/backup/README.md`, `/<RECOVERY_RUNBOOK>` | no |

### 14.2 Item fields and fail-closed rules

Each `RecoveryItem` carries: `category` (exactly one of the nine), `name` (stable kebab label),
`source_patterns` (absolute POSIX path pattern(s) on the Pi; `__TOKEN__` placeholders bound at
deployment; fnmatch-style wildcards; `**` = everything below), `dest_convention` (destination
directory under the bundle root — its FIRST segment must equal the category, so the bundle
layout is deterministic `<bundle>/<category>/…`), `verification` (`checksum` or
`restore_test`), `contains_secrets`, `secret_locations` (paths/patterns where credential
material lives — **never values**), `encrypted_required`, and `description`.

Fail-closed rules, all enforced at construction and test-proven:

1. **Manifest completeness:** `RecoveryManifest(items=…)` refuses — `ManifestIncomplete` —
   unless every §11.3 category is present, no category is unknown or duplicated, item names
   are unique, and the items arrive in the canonical order. A missing category is an error,
   never a partial success: a recovery statement that silently omits a category silently
   loses data.
2. **Secret locations demand encryption:** `secret_locations` non-empty ⇒ `contains_secrets`
   must be True ⇒ `encrypted_required` must be True (§11.3: "Secrets must be backed up
   securely, encrypted and access-controlled"). An item may set `encrypted_required` without
   secret locations (defense in depth). A secret flag without a location is refused
   (unactionable).
3. **No secret VALUES anywhere:** every free-form string field of every object in the module
   (item names, patterns, destinations, descriptions, step gates, schedule/off-site prose) is
   scanned for secret-assignment shapes (`password=<value>`-style, `api_key=<value>`-style);
   any non-placeholder value raises `SecretValueRefused`. Placeholders follow the repository conventions: `<PLACEHOLDER>`
   (committed docs) and `__UPPER_SNAKE__` (configuration templates). Secret VALUES live only
   in the encrypted secret store (§14, §15).
4. **Pattern/destination validation:** absolute POSIX shapes only — no backslashes, no
   traversal (`..`), no whitespace, no brace groups; destinations are relative to the bundle
   root and carry no wildcards.

### 14.3 Verification methods (brief SPR2-A5-01)

* `checksum` — byte identity against the recorded checksum. Proves integrity, not behaviour.
* `restore_test` — the restored artifact is exercised and its behaviour recorded
  (DEVELOPMENT_PLAN §13/§14; §17: "A restore test is performed and recorded").

The default manifest uses `restore_test` for every state-bearing item (config, identity,
storage_registry, notification_db, database, proxy, monitoring, instructions) and `checksum`
for the compose definitions/templates.

## 15. Restore plan (SPR2-A5-01) — ordered steps, prerequisites, verification gates

Schema stamp: `restore-plan/1` (`RESTORE_PLAN_SCHEMA`). A `RestorePlan` is an ordered list of
`RestoreStep` objects; each step carries `prerequisites` (step names that must complete — with
their gates passed — strictly earlier), `restores` (the §11.3 categories it restores),
`starts_services` / `validates_volumes` flags, and a **verification gate** (`verification_methods`
+ `verification_gate` prose — what must be OBSERVED to pass). Every step must carry a gate;
`manual_check` gates record operator/executor observations, never automatic actions.

Ordering rules — enforced at construction, refusing (`PlanError`) instead of silently
reordering:

1. Prerequisites must reference existing steps at strictly earlier positions (plans are
   executed top-to-bottom; out-of-order plans are refused).
2. **Databases before services that depend on them:** a service-starting step must have a
   `database`-restoring step in its transitive prerequisite closure.
3. **Config before data:** a step restoring a data category (`storage_registry`,
   `notification_db`, `database`) must have a `config`-restoring step in its closure.
4. **§11.4 volume validation:** a service-starting step must have a `validates_volumes` step in
   its closure — "On boot, validate expected volumes before starting dependent services";
   ambiguous or damaged volumes require administrator intervention, never automatic repair.
5. A service-starting step restores nothing (its inputs are restored and verified earlier);
   a volume-validation step restores nothing (a pure §11.4 check).
6. Each category is restored by at most one step.

`RestorePlan.replacement_host_plan()` returns the canonical plan (see §16). It is the structure
the Pi-gated executor completes; the prose gates are the skeleton.

## 16. Replacement-host checklist skeleton — completed by the Pi-gated executor

> **Status: SKELETON (prose).** Every gate below is a verification the executor OBSERVES and
> records on the replacement host. Nothing here has been executed; §17's acceptance criteria
> ("Configuration and databases can be restored on a replacement host", "A restore test is
> performed and recorded") remain **Pi-gated, pending** until the executor records the facts.

| # | Step | Restores | Prerequisites | Gate (skeleton) |
|---|---|---|---|---|
| 1 | `verify-recovery-instructions` | `instructions` | — | Instructions bundle present; checksums match the manifest; operator confirms the recorded procedure is current. |
| 2 | `restore-platform-configuration` | `compose`, `config` | 1 | Every restored definition/template matches its recorded checksum; encrypted items restored only into their secret-store locations, never left in plaintext. |
| 3 | `restore-identity-and-access` | `identity` | 2 | Authorization decisions reproduce the recorded role/capability matrix (identity contract); credentials restored only from the encrypted secret store. |
| 4 | `restore-reverse-proxy` | `proxy` | 2 | The restored configuration serves the recorded LAN-only surface; no router port forwarding (§14); credentials from the encrypted secret store. |
| 5 | `restore-monitoring` | `monitoring`, `notification_db` | 2 | The notification store reopens with the `notification-schema` v1 stamp and only notification tables; recorded alert rules evaluate. |
| 6 | `restore-storage-registry` | `storage_registry` | 2, 3 | The registry reopens at its recorded schema version and lists the expected volumes/allocations without modification; identities revalidated before any dependent service starts (§11.2, §11.4). |
| 7 | `restore-databases` | `database` | 2, 3 | Databases open with their recorded schemas; recorded restore tests pass (§17). |
| 8 | `verify-expected-volumes` | — (pure §11.4 check) | 6 | Every expected volume's recorded identity verified BEFORE any dependent service starts; ambiguous/damaged volumes require administrator intervention — automatic destructive repair is never run. |
| 9 | `start-services` | — (starts services) | 4, 5, 7, 8 | Services come up healthy in their isolation groups (§11.1); the Recovery center shows backup status and the last restore test (§13 item 11). |
| 10 | `record-restore-test` | — | 9 | The replacement-host restore test is performed, its result recorded in the Recovery center and the rehearsal outcome archived — the DEVELOPMENT_PLAN §13 acceptance gate. |

The plan satisfies the ordering rules by construction: config (2) precedes every data
restoration (5, 6, 7); the database restoration (7) and volume validation (8) precede the
service start (9); the rehearsal record (10) closes the §13/§17 gate. The executor binds the
`__TOKEN__` paths, performs the copies and the encryption, executes each step, and RECORDS each
gate's observed result — completing this skeleton into the disaster-recovery runbook
(DEVELOPMENT_PLAN §13 deliverable).

## 17. Recovery secrets handling (ARCHITECTURE §11.3, §14, §15) — binding rules

1. **Secrets live only in the encrypted secret store.** The recovery model never stores,
   accepts or represents a secret value. Secret VALUES live exclusively in the deployment-time
   secret store (§15: "Secrets: dedicated secure secret store or protected environment/config
   files"); the manifest records secret LOCATIONS and their encryption requirements only.
2. **Secret-bearing items are encrypted at rest in the recovery bundle.** The default manifest
   marks `config`, `database` and `proxy` as `encrypted_required` (config carries the Syncthing
   GUI credentials/API key per §10 above and the Samba passdb; the database may carry
   credential/session material; proxy configurations commonly embed access credentials).
   Encryption is IMPLEMENTED by the executor (Pi-gated) — this model only records the
   requirement.
3. **No plaintext credentials in documentation or source control** (§11.3). This README
   describes the secret store; it contains no credentials — the doc-contract test suite asserts
   the placeholder convention (`password=<…>` shapes must be placeholders).
4. **Access control travels with the bundle contract.** §11.3 requires access-controlled
   secret backups; the recovery bundle is therefore not a world-readable share — the executor
   records the access-control decision at deployment (R2/R3 owner-gated), and delegated access
   to another user's backup data remains grant-only (`identity/grants.py`, §6.3 above).
5. **The real `.env` files are never swept into the `compose` item.** The committed
   `.env.example` files are placeholder-only (proven by the secret-hygiene tests); real
   environment values are deployment decisions that belong to the encrypted
   config/secret-store scope.
6. **Cross-checking is part of the contract:** the recovery test suite re-asserts the
   monitoring notification schema stamp (dedicated DB, `notification-schema` v1) so the
   `notification_db` item cannot silently drift from the store it names.

---

## 18. restic PC backup (SPR2-A5-03, ADR-0007 decision 1) — builder contract

**Decision:** versioned PC backup uses restic, one repository per user at
`<BACKUP_ROOT>/restic/<user>`, pushed by the user's Windows PC over SFTP into a per-user sshd
`internal-sftp` chroot. Restic facts are re-cited from `docs/research/decision-briefs.md` §2/§4;
every `[U]` is listed in `restic.DEPLOYMENT_CHECKS` and checked on the Pi, never assumed.

### 18.1 The builder API is the host service's composition layer

`backup/restic.py` publishes the contract the future host service composes. Every builder
returns a **tuple of argv strings** and executes nothing — the module imports no process,
network or file API (grep-proven by `tests/backup/test_restic.py`); no restic binary is used
on the dev host.

| Function | Produces | Fail-closed rules |
|---|---|---|
| `ResticRepoSpec(username, backup_root, rel_path="repo", transport="local"\|"sftp", sftp_host, ssh_user, chroot_rel_path="repo")` | repo addressing (`server_path()`, `repo_uri()`, `scratch_target()`) | username via `policy._validate_username` (reserved names refused); every relative path via the shared `policy._validate_rel_path` traversal guards plus a control-character refusal; `rel_path` required (the chroot dir is never a repo) and `chroot_rel_path == rel_path`; `ssh_user` must equal the owner; raw path/URL strings refused wherever a repo is expected |
| `build_backup_command(repo, source, password_env, tags, retention_policy)` | `restic backup --repo … [--tag …] <sources>` | **never** emits keep/prune tokens — with or without a policy; a look-alike policy is refused |
| `build_check_command(repo, password_env, read_data_subset=None)` | `restic check [--read-data-subset=N%\|n/t]` | bounded subset only: N ≤ `READ_DATA_SUBSET_MAX_PERCENT` (25 %), fractions `4*n <= t` (bounded under both readings of `n/t`, [U]) — a full-data read is not representable; no tag filter (0.18.x support [U]) |
| `build_restore_command(repo, password_env, snapshot_ref, file_path, target_dir)` | single-path `restic restore <snap> --target … --include …` | snapshot = hex id or `latest`; one exact relative path, no globs, no control characters — whether `--include` on a directory path restores a subtree is [U] (DEPLOYMENT_CHECKS 11); target **only** under `<BACKUP_ROOT>/scratch/<owner>` (never `/`, another user, or the repo) |
| `build_dump_command(repo, password_env, snapshot_ref, file_path)` | `restic dump <snap> <file>` | same single-file guards |
| `build_snapshots_command(repo, password_env, tags=())` | read-only listing | tag charset |
| `retention_flags(policy)` / `build_forget_command(…, retention_policy)` | `--keep-last N [--keep-within Nd]` | **only** from an approved `RetentionPolicy`; `None`/foreign → `PruningNotAllowed`; never `--prune` |
| `authorize_prune(repo, policy, owner_approval)` → `PrunePlan` → `build_prune_command` | `restic forget <keep> --prune` | module-private token (the `PruneAction` pattern); requires an owner-approval record; the plan is bound to ONE repo (any other refused); `authorized_by` must be the policy's own attribution; edited plans refused |

* **Password handling** — `password_env` must be the NAME `RESTIC_PASSWORD_FILE`. `RESTIC_PASSWORD`
  (a literal value) and `RESTIC_PASSWORD_COMMAND` (spawns a program) are refused. The name is
  validated, never placed in argv; the host service sets the variable to a secret-store file
  path at run time (§10, §17).
* **RetentionPolicy scope gap (recorded, follow-up for A0):** `backup.policy.RetentionPolicy`
  has no target field, so a policy approved for Syncthing `.stversions` (per-**file** versions)
  is structurally accepted for restic (whole **snapshots**; `keep_last_versions=1` →
  `--keep-last 1`). `policy.py` semantics are unchanged here; until a scoped policy exists the
  owner confirms the scope at each R3 prune approval (`DEPLOYMENT_CHECKS` item 12).
* **Version pins are data** — `SERVER_PACKAGE_VERSION` (0.18.0-1), `UPSTREAM_VERSION_WITH_RESTORE_FIXES`
  (0.20.0), `REPOSITORY_FORMAT_VERSION_PIN`, `CLIENT_PIN_RULE`; the 0.18 ↔ 0.20 format
  interplay is `[U]` and a deployment check.

### 18.2 Enablement is R2 and Pi-gated

Repository creation, the sshd snippet (`backup/templates/sshd-restic-snippet.conf`), the
Windows client (`backup/templates/restic-client.md`) and the daily / weekly `check
--read-data-subset` / monthly single-file restore-test schedule are enabled **only** via
`backup/runbooks/pc-backup.md` on the Pi. Nothing in this repository applies them. Any prune is
R3 (owner-approved per occurrence); nothing auto-prunes; `plan_pruning` remains the only prune
path (§7).

### 18.3 Recovery-manifest verification note

The monthly restic single-file restore test maps onto the recovery manifest's **existing**
`restore_test` verification method (`recovery.VERIFICATION_RESTORE_TEST`) and its checksum
compare onto `checksum` — no schema or semantics change, so `backup/recovery.py` is unchanged.
A dedicated restic manifest item (e.g. "PC backup repositories") is a possible follow-up for a
future recovery-model task; it is not added here.

### 18.4 3-2-1

The restic repository on the Pi is one on-site copy. The §11 / ARCHITECTURE §10.3 off-site or
isolated copy is still required for irreplaceable data and is a separate owner decision.
