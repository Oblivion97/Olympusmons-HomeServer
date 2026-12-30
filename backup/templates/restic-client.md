# restic Windows client — pinned-client instructions (TEMPLATE)

SPR2-A5-03 · Owner: A5 Backup & Recovery Engineer · Binding: ADR-0007 decision 1.
Restic facts are re-cited from `docs/research/decision-briefs.md` §2/§4 — not re-researched.
Every `[U]` below is inherited from that brief and listed in `backup/restic.py`
`DEPLOYMENT_CHECKS`; none is assumed.

> **Status: template.** Nothing here has been run. The Pi side (repo creation, sshd snippet)
> is R2 and Pi-gated — see `backup/runbooks/pc-backup.md`. Follow these steps on a user's
> Windows PC only after the runbook's server steps are done and verified.

Placeholders (replace on the PC; never commit real values):
`__PI_HOST__` (LAN hostname of the Pi), `<user>` (the user's own host account, the same
name as their backup area), `__RESTIC_VERSION__` (the pinned version, see §1).

## 1. Version pin — the version-match rule [U]

* The server package on Debian 13 (trixie) is **restic 0.18.0-1** [D]
  (decision-briefs.md §2.0/§4.1). Upstream **0.20.0** (2026-11-19) [D] carries restore-path
  security fixes that are not in the trixie package; Debian backport status is **[U]**.
* **Rule:** the Windows `restic.exe` is pinned to the **same version line as the server
  (0.18.x)** (ADR-0007; brief §4.1) — set `__RESTIC_VERSION__` accordingly.
* **[U] — verify, never assume:** which repository format (v1/v2) each client version
  creates and reads across the 0.18 ↔ 0.20 boundary is unverified (decision-briefs.md §6
  item 2). Before the first scheduled run, confirm on the Pi that the repository format and
  both binaries work together (runbook §5, DEPLOYMENT_CHECKS 1–2). A client upgrade is a
  new deployment check, not a routine update.
* **[U]** Download channel (official GitHub release vs. a package manager): the brief did not
  re-fetch the binaries (§6 item 1). Use the official release, verify its published
  checksum, and record version + checksum in the deployment evidence.
* Check the installed version: `restic.exe version` must print `__RESTIC_VERSION__`.

## 2. SSH key (per user, never shared)

* Each user creates their **own** key pair on their own PC (`ssh-keygen` from Windows
  OpenSSH). Only the **public** key goes to the Pi (installed by the operator in runbook §3,
  R2). The private key never leaves the PC and is never copied into this repository, a
  ticket or a chat.
* The Pi accepts this user **only** by public key, **only** for SFTP, **only** inside
  `<BACKUP_ROOT>/restic/<user>` (`backup/templates/sshd-restic-snippet.conf`). There is no
  guest, anonymous or shared backup login.

## 3. Repository password — `RESTIC_PASSWORD_FILE` only

* The repository password is a secret. It lives in **one** place on the PC: a file readable
  only by the user (e.g. under the user's profile, with inheritance removed so only that
  user has access), and the user keeps a copy in their password manager — losing it means
  losing the backup (restic repositories are encrypted).
* restic is pointed at it through the **environment variable `RESTIC_PASSWORD_FILE`**, whose
  value is the file's **path** — never the password itself.
* **Never** put the password in `RESTIC_PASSWORD`, on a command line, in a script, in a
  scheduled-task definition, or in this repository. `backup/restic.py` refuses
  `RESTIC_PASSWORD` (literal value) and `RESTIC_PASSWORD_COMMAND` (spawns a program) as
  password sources — the same rule applies on the client.

## 4. Commands (shapes match `backup/restic.py`; flag spellings [U])

The host-side builder composes the same shapes the client uses. Flag names/placement are
`[U]` until checked against the pinned binary's `--help` (DEPLOYMENT_CHECKS 5).

```text
set RESTIC_PASSWORD_FILE=<path to the user's password file>

restic.exe snapshots --repo sftp:<user>@__PI_HOST__:repo
restic.exe backup    --repo sftp:<user>@__PI_HOST__:repo --tag pc C:\Users\<user>\Documents
```

* `--exclude-caches` / `--one-file-system` analogs are optional and `[U]`
  (decision-briefs.md §4.1).
* The client **never** runs `forget` or `prune`. Retention is derived ONLY from an approved
  `RetentionPolicy` on the server side, and any prune is an owner-approved R3 step
  (ADR-0007: "Retention stays fail-closed"; ARCHITECTURE §10.2).
* `repo` init happens once, by the operator, per runbook §2 — not ad hoc from a PC.

## 5. Scheduling (daily)

* Windows Task Scheduler, one task per user, running **as that user**, daily, with
  "run only when the user is logged on" or a stored Windows credential managed by Windows —
  never a password written into the task's command line.
* The action runs `restic.exe backup ...` exactly as in §4. `RESTIC_PASSWORD_FILE` is set in
  the user's environment (user-scope variable), not inline.
* A failed or missed run must surface on the Pi's backup-status view (stale-backup rule,
  `backup/README.md` §8) — the client is not trusted to report its own success.

## 6. What this client is not

* SMB is a transport, never a backup (ARCHITECTURE §10.2): copying files to the `[backup]`
  share is not a restic snapshot.
* This PC backup is one copy. 3-2-1 (ARCHITECTURE §10.3) still needs an off-site or
  isolated copy — see `backup/README.md` §11 and runbook §7.
