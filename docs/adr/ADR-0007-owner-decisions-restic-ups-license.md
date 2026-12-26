# ADR-0007 — Owner decisions: restic (PC backup), USB UPS + NUT (power), MIT (license)

- **Status:** ACCEPTED — owner decisions recorded 2026-12-23 ("restic OK, USB UPS OK, MIT"),
  based on docs/research/decision-briefs.md (primary-source research; the brief's [U] items
  remain Pi-gated)
- **Deciders:** Owner (explicit); recorded by A0

## Decision 1 — Versioned PC backup: **restic**

- Per-user repositories under `BACKUP_ROOT/restic/<user>` reached over SFTP
  (host sshd `internal-sftp`, Chroot per user — deployment R2 template); optional
  `restic-rest-server` append-only mode is a later R2 option, not enabled by this decision.
- Windows PC runs pinned `restic.exe` (client line matched to the server line — restic's
  documented repository-format compatibility caveat; trixie ships 0.18, upstream 0.20 —
  pin per deployment-time verification, cited in the brief).
- Integrity schedule: `check --read-data-subset` weekly; single-file restore test monthly —
  wired into the §18 weekly/monthly cadence and `backup/recovery.py` verification gates.
- **Retention stays fail-closed:** restic `keep-*` flags derive ONLY from an approved
  `backup.policy.RetentionPolicy`; prune command composition requires the existing token
  pattern; `plan_pruning` remains the only prune path; nothing auto-prunes.
- Fallback (if deployment reveals blockers, e.g. repo-v1/v2 interplay from the brief's [U]
  list): borg 1.4 matched-pair — its own new brief; no silent swap.

## Decision 2 — Power resilience: **USB line-interactive UPS + NUT (`usbhid-ups`)**

- No Pi 5 UPS-HAT: none was primary-source confirmable this session (brief §6 negative
  finding) — HAT option is rejected as the default path; revisitable only with a verified
  datasheet.
- NUT `nut-server` (2.8.x in trixie) + `usbhid-ups`; `SHUTDOWNCMD`/`POWERDOWNFLAG` per
  `upsmon(8)`; the **`upsmon -c fsd` plug-free drill is the verification gate**.
- Watchdog stays DISABLED until steps 1–3 of the shutdown drill pass on the Pi
  (DEVELOPMENT_PLAN §13). `SPR2-A0-09` (running) authors exactly these default-disabled
  templates — this decision ratifies its direction, enables nothing.

## Decision 3 — License: **MIT**

- `LICENSE` committed (copyright line: `Oblivion97`; a one-line amendment if the owner
  prefers a full legal name).
- Consequence for §11.3/recovery: no proprietary licensing constraints on the compose/image
  set; pinned images remain subject to their own licenses (deployment checklist item).

## Consequences

- ARCHITECTURE §10.2 "versioned backup tool" selection is RESOLVED; §5's optional row can
  reference restic at the next doc pass; the media/backup compose groups need no service
  container for backup (client-side + host SFTP) — the one host change (sshd config) is
  R2/Pi-gated.
- Follow-on authoring dispatched: SPR2-A5-02 (restic integration model/runbooks/templates,
  author-now only).
