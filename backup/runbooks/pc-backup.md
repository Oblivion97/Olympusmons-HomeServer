# Runbook — restic PC backup enablement (Pi-gated)

SPR2-A5-03 · Owner: A5 Backup & Recovery Engineer · Binding: ADR-0007 decision 1.
References: ARCHITECTURE §10.1–10.3, §17, §18; DEVELOPMENT_PLAN §11 (Phase 8) and §18
(weekly/monthly checklists); `docs/research/decision-briefs.md` §2/§4 (restic facts, re-cited);
`backup/restic.py` (command builder); `backup/templates/` (sshd snippet, Windows client).

> **Nothing in this runbook has been executed.** Every step below runs on the Pi (or a user's
> PC) at deployment. Risk classes are marked per step. R2 steps need the owner's approval
> recorded before they start; R3 steps (prune, anything destructive) need explicit owner
> approval for that specific action. Results are recorded under `docs/evidence/` — a step
> without recorded evidence is not done.

## 0. Preconditions (all must hold — otherwise stop)

1. The backup volume is **registered** with a `backup` allocation in the storage registry and
   mounted at its `BACKUP_ROOT` (storage/README.md §5/§7). Never point a repo at the root
   filesystem (ARCHITECTURE §11.2).
2. The user exists as a per-user host account (identity/Samba contract) and is not a reserved
   name (`guest`, `nobody`, `root`, `administrator` — refused by `backup.policy`).
3. `restic` is installed on the Pi from Debian (`restic 0.18.0-1`, decision-briefs.md §4.1)
   — host package install is R2.
4. The deployment checks in §5 items 1–3 (version/format pin) are completed **before**
   any repository is created.

## 1. Layout (matches `ResticRepoSpec`)

```text
<BACKUP_ROOT>/restic/<user>          sshd chroot      root:root  0755
<BACKUP_ROOT>/restic/<user>/repo     restic repo      <user>:<user> 0700
<BACKUP_ROOT>/scratch/<user>         restore scratch  root-or-operator, 0700
```

* Builder spec (host-side jobs): `ResticRepoSpec(username=<user>, backup_root=<BACKUP_ROOT>)`
  — `rel_path` defaults to `"repo"` → `--repo <BACKUP_ROOT>/restic/<user>/repo`. The chroot
  directory itself is never accepted as a repo.
* Client spec (PC push): `transport="sftp", sftp_host=<host>` — `chroot_rel_path` defaults to
  `"repo"` and must equal `rel_path` → `sftp:<user>@<host>:repo` (in-chroot mapping [U] —
  §5 item 7).
* `restic/` is disjoint from the Syncthing `users/` tree, so the two layers never see each
  other's state; `scratch/` is outside `restic/`, so a restore can never land in a repo.

## 2. Create the repository per user (R2)

1. Create the chroot dir (root-owned, 0755) and the user-owned `repo` dir (0700).
2. Generate the repository password **into the secret store** (backup/README.md §10, §17);
   hand it to the user out-of-band for their `RESTIC_PASSWORD_FILE` (client template §3).
   Never in a file in this repository, a ticket, a chat or a shell history.
3. Initialise the repository **with the server binary**, password via
   `RESTIC_PASSWORD_FILE` only. `init` is deliberately **not** a builder in
   `backup/restic.py` — it is a one-time operator action recorded in evidence.
4. Record the repository format version actually created (§5 item 2) — never assume v1/v2.

## 3. sshd internal-sftp chroot (R2)

1. Fill `backup/templates/sshd-restic-snippet.conf` placeholders (`__RESTIC_BACKUP_GROUP__`,
   `__BACKUP_ROOT__`); add the user to the group; install the user's **public** key.
2. Install as `/etc/ssh/sshd_config.d/olympus-restic.conf`; run `sshd -t` — a failure stops
   here, nothing is reloaded.
3. Reload sshd; verify from the user's PC: SFTP works and lands in the chroot; an
   interactive shell, port forwarding and access to another user's directory all **fail**.
4. No port is opened or changed; sshd stays LAN-only (ARCHITECTURE §14). Any exposure change
   is a separate owner decision.

## 4. Schedule + wire into the cadence

| Cadence | Job | Builder | Feeds |
|---|---|---|---|
| **Daily** (PC) | `backup` | `build_backup_command` (client template §5) | backup status / stale-backup rule (README §8) |
| **Weekly** (Pi) | `check --read-data-subset=<N%>` | `build_check_command(read_data_subset=...)` | DEVELOPMENT_PLAN §18 weekly "Perform scheduled integrity checks" |
| **Monthly** (Pi) | single-file restore test | `build_restore_command` (or `build_dump_command`) into `scratch/<user>` | DEVELOPMENT_PLAN §18 monthly "Verify a sample restore"; ARCHITECTURE §17 |

* **Weekly check:** subset size is set **after** measuring cost on the Pi (§5 item 4) so the
  run stays inside the resource envelope. The builder caps it at 25 % per run
  (`READ_DATA_SUBSET_MAX_PERCENT`; fractions must satisfy `4*n <= t`), so a full-data read is
  not representable.
* **Monthly restore test** (one file per user): the builder enforces one exact, glob-free path;
  whether restic's `--include` would match a directory subtree is [U] (§5 item 11), so pick a
  file, not a folder. Pick it from the latest snapshot
  (`build_snapshots_command`), restore it into `<BACKUP_ROOT>/scratch/<user>/<date>`,
  compare its checksum against the source on the PC, record result + date + operator in
  `docs/evidence/`, then clear the scratch copy. This is the restic instance of the
  recovery manifest's existing `restore_test` verification method (`backup/recovery.py`
  `VERIFICATION_RESTORE_TEST`) — no schema change.
* A failed check or restore test is an alert, never an automatic repair of user data.

## 5. Deployment checks (inherited [U] — `restic.DEPLOYMENT_CHECKS`)

Run each on the Pi, record the result, and correct `backup/restic.py` (with review) if a check
disproves an assumption:

1. Client/server version pair and repo-format defaults (0.18.0-1 vs 0.20.0).
2. Created repository's actual format version.
3. Windows `restic.exe` channel + checksum.
4. `check --read-data-subset` CPU/RAM/IO cost on the Pi 5 8 GB → choose the subset size.
5. Every flag name/placement the builder emits, against the pinned binary's `--help`.
6. `--keep-within` duration syntax and its interaction with `--keep-last`.
7. sshd chroot ownership/mode rules and the in-chroot repo path mapping.
8. Whether `forget` without `--prune` only plans; until proven, treat it as read-only and every
   prune as R3.
9. Whether 0.18.x `check` supports tag filtering (no filter is offered until proven).
10. `--read-data-subset` value grammar (`n/t` = ratio or "part n of t"); the builder bounds both
    readings (≤ 25 %, `4*n <= t`) — relax only by reviewed change.
11. `restore --include` pattern semantics: relative pattern vs absolute snapshot paths
    (Windows sources included), and whether a directory path restores a whole subtree. Prove a
    one-file restore before the first monthly test.
12. RetentionPolicy scope: the policy object has no target, so a policy approved for Syncthing
    per-file versions would be accepted for restic snapshots. At each R3 prune approval the
    owner confirms the policy was approved **for restic snapshots of that repository**.

## 6. Retention and pruning — fail closed (R3)

* Keep flags derive **only** from an approved `backup.policy.RetentionPolicy`
  (`retention_flags`); no policy → `PruningNotAllowed`, no flags. `build_backup_command`
  never emits keep/prune tokens.
* `--prune` argv exists only via `authorize_prune(repo, policy, owner_approval)` →
  `build_prune_command`. The plan is bound to that ONE repository; any other repo is refused.
  The owner confirms the policy's scope (§5 item 12). Running it is an owner-approved R3 step
  per occurrence; nothing
  auto-prunes, and `plan_pruning` remains the only prune path (ADR-0007; ARCHITECTURE §10.2
  "do not automatically prune the only copy of a file").

## 7. 3-2-1 — this is not the off-site copy (ARCHITECTURE §10.3)

The restic repository on the Pi's backup volume is one copy on one site. For irreplaceable
data the target remains three copies, two media/failure domains, **one off-site or otherwise
isolated copy** — e.g. a periodic copy of the repository to a rotated external disk kept
elsewhere. That off-site leg is a separate, owner-decided task (backup/README.md §11); this
runbook does not provide it.

## 8. Rollback

Remove the sshd snippet and reload (R2); remove the user from the group. Repositories are
**not** deleted as part of rollback — deleting a repository is R3 and needs explicit owner
approval.
