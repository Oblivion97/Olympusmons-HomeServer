# Phase 11 — Backup and recovery test plan (A9)

**Status: PLAN.** The recovery MODEL is ALREADY-VERIFIED on the dev host
(backup/README.md §§14–17, tests/backup; review SPR2-A8-09); every EXECUTION —
restore, replacement-host rehearsal, reboot test — is PI-GATED. Legend:
[test-plan README.md §1](README.md#1-status-legend-used-by-every-case-and-the-traceability-matrix).

Sources: DEVELOPMENT_PLAN §14 "Recovery tests"; §13 (Phase 10 recovery gate);
§18 checklists; ARCHITECTURE §11.3 (recovery manager), §11.4 (watchdog/power),
§17 "Backup and recovery" + "Reliability and security"; backup/README.md §5
(deletion protection/versioning), §6 (restore workflows), §9 (integrity checks
& restore testing), §14 (recovery manifest), §15 (restore plan), §16
(replacement-host checklist skeleton), §17 (recovery secrets); monitoring/README.md
"Running the tests" + rule matrix.

Standing rules:

* A restore rehearsal NEVER runs against live user data without a verified
  copy; the §16 skeleton is executed on the replacement host or against a
  disposable clone of the recovery bundle.
* Secrets handling follows backup/README.md §17 verbatim: secret values only in
  the encrypted store; nothing plaintext enters docs, logs or evidence records.
* Every executed case produces an env record + verbatim log
  (tests/README.md §3) and completes its step's gate row in the §16 skeleton.

## 1. Cases

### P11-REC-01 — Container crash and restart

* Steps: kill a service container (media stack and backup stack, separately);
  observe restart policy bring it back (`restart: unless-stopped` —
  backup/compose.yaml restart block, with its ARCHITECTURE §11.1 rationale
  comment); verify data integrity after restart.
* Expected: service returns; a repeated crash LOOP alerts
  (`container_restart_loop` — disabled until `AlertPolicy.container_restart_loop_threshold`
  is configured ≥ 2; monitoring/README.md rule matrix — configuring it is part
  of execution prep); other service groups unaffected (§11.1 isolation;
  ARCHITECTURE §17 "Application failure does not unnecessarily stop the other
  server").
* Evidence so far: isolation-group authoring ALREADY-VERIFIED (reviews
  SPR1-A8-08/09: compose safety, no shared networks, no privileged surface).
  Runtime behavior is PI-GATED.
* Status: PI-GATED.

### P11-REC-02 — Database backup and restore (dev-host-verified logic)

* Steps: restore a recorded database backup via the RestorePlan
  (`restore-databases` step, backup/README.md §15/§16 row 7): databases open
  with their recorded schemas; integrity checks pass (§9).
* Evidence so far: the RestorePlan ordering rules (databases before dependent
  services; config before data) are ALREADY-VERIFIED by tests/backup
  (backup/README.md §15; review SPR2-A8-09 §5/§7). Execution is PI-GATED.
* Status: PI-GATED.

### P11-REC-03 — Host reboot

* Steps: reboot the Pi; on boot, walk ARCHITECTURE §11.4: expected volumes are
  validated BEFORE dependent services start; ambiguous/damaged volumes require
  administrator intervention — never automatic destructive repair.
* Expected: boot order matches §16 rows 8→9 (`verify-expected-volumes` precedes
  `start-services`); the storage registry reopens at its recorded schema
  (§16 row 6 gate); alerts surface anything missing (`drive_removed` /
  `telemetry_stale`).
* Status: PI-GATED.

### P11-REC-04 — Power interruption (controlled environment only)

* Steps: cut power during (a) idle, (b) an active download, (c) an active
  backup write; restore power; observe boot + journal + filesystem state.
* OWNER-DECISION: §14 restricts this to a controlled environment; cutting power
  to real hardware is an owner-approved physical action (R3-adjacent — risk of
  data loss is the point of the test). UPS availability decides feasibility
  (ARCHITECTURE §11.4).
* Expected: no silent corruption accepted into the registry (registry open-path
  refusals are zero-write — ALREADY-VERIFIED, tests/storage; SPR1-A8-03);
  degraded states surface, never auto-repair destructively (§11.4).
* Status: OWNER-DECISION + PI-GATED.

### P11-REC-05 — File migration interruption

* Steps: during a §10 migration copy/verify (storage/README.md §10), interrupt
  it (kill the executor / disconnect mid-copy on a DISPOSABLE volume pair).
* Expected: preflight refuses unsafe re-runs; source deletion NEVER happens
  (token-gated — §10); copied data re-verifies before anything is removed;
  `migration_failed` alert fires (monitoring/README.md rule matrix).
* Evidence so far: preflight/plan/token logic ALREADY-VERIFIED in tests/storage
  §10 (SPR2-A8-01). Physical interruption is PI-GATED; if the execution needs a
  real source-deletion, OWNER-DECISION applies (same token as P11-STOR-12).
* Status: PI-GATED (+ OWNER-DECISION if deletion is exercised).

### P11-REC-06 — Backup restore (file-level, §17 item "A file can be backed up and restored")

* Steps: as a general user, back up a file set (Syncthing per-user area,
  backup/README.md §5 versioning ON); delete/modify a file; restore via
  §6.1 (own-file restore) and §6.2 (.stversions previous-version restore).
* Expected: restored content byte-identical; version history works (§17
  "Version history works"); receive-only protections make the client side
  unable to destroy the server copy (A8-09 §5 evidence).
* Dev-host analogue: versioning + receive-only semantics ALREADY-VERIFIED in
  tests/backup (policy model; A8-09 §5 mutation probes). The live Syncthing run
  is PI-GATED.
* Status: PI-GATED.

### P11-REC-07 — Replacement-host recovery rehearsal

* Steps: execute the §16 checklist skeleton (10 rows) on a replacement host
  (or a full clone): instructions → platform config → identity → proxy →
  monitoring → storage registry → databases → volume verification → service
  start → restore-test record. Each row's gate is OBSERVED and recorded.
* Expected: every gate passes with recorded observations; the completed
  skeleton becomes the disaster-recovery runbook (DEVELOPMENT_PLAN §13
  deliverable) and closes §17 "Configuration and databases can be restored on
  a replacement host".
* Secrets: only from the encrypted store (backup/README.md §17).
* Status: PI-GATED (+ OWNER-DECISION for procuring the replacement host/medium).

### P11-REC-08 — A restore test is performed and recorded (§17, closing the loop)

* Steps: the §16 row 10 step: perform the restore test, record it in the
  Recovery center and archive the rehearsal outcome.
* Expected: the Recovery center shows backup status + last restore test
  (§16 row 9 gate; ARCHITECTURE §13 item 11); the record is dated, attributable
  and stored under docs/evidence/.
* Monthly recurrence: DEVELOPMENT_PLAN §18 "Monthly operations — Verify a
  sample restore" makes this a recurring check, not a one-off.
* Status: PI-GATED.

### P11-REC-09 — Missing drive produces a clear degraded state (§17)

* Steps: with a registered backup target volume absent, verify: backup jobs
  pause (not delete); staleness alerts fire on schedule
  (`backup_stale`, monitoring/README.md rule matrix); the Recovery center shows
  the degraded state; media shows unavailable (STOR-03 side).
* Status: PI-GATED.

### P11-REC-10 — No public administrative endpoint (§17 Reliability/security)

* Steps: from OUTSIDE the LAN, probe every admin surface (admin UI, Jellyfin
  admin, qBittorrent WebUI, Samba); verify nothing answers that should not
  (ARCHITECTURE §14; backup/README.md §4 LAN-only; §17 "No public
  administrative endpoint is exposed").
* Evidence so far: the authoring-time guarantees are ALREADY-VERIFIED by
  reviews (SPR1-A8-08/09: loopback-only GUIs, LAN-only binds, guest-impossible
  mutation probes; SPR2-A8 reviews for the admin UI/API surface). The
  live network posture is PI-GATED.
* Status: PI-GATED.

### P11-REC-11 — Secrets are not committed to source control (§17)

* Steps: repo-wide grep for secret-shaped assignments (method per
  SPR1-A8-09 §1); verify `.env` handling (gitignored, generated from
  `.env.example` — media/README.md §11; backup/README.md §10).
* Evidence so far: ALREADY-VERIFIED — the reviews above ran exactly this check
  per task; SecretHygieneTests assert it continuously in tests/backup.
  Re-running it at Phase 11 is a cheap re-confirmation gate.
* Status: ALREADY-VERIFIED (evidence: docs/reviews/SPR1-A8-08.md §1,
  docs/reviews/SPR1-A8-09.md §1 + SecretHygieneTests) — re-run before go-live
  as a checklist item (DEVELOPMENT_PLAN §15 "Remove temporary credentials");
  see traceability.md row R4 for the combined status wording.

### P11-REC-12 — Health alerts are delivered and visible (§17 Reliability/security item 5)

* Steps: fire a representative alert from each §12 class via the normal
  pipeline (a storage threshold warning, a failed backup job, an admission
  refusal — the emitters are ALREADY-VERIFIED in tests/monitoring); then
  verify on the administrator's surface: the notification feed shows the
  fired alert, it is visible without SSH/console access, and it can be
  acknowledged (monitoring/README.md "Notification contract" + store
  contract; ARCHITECTURE §12 Notifications, §13 admin command center).
* Expected: the alert appears in the feed with its non-sensitive params
  (redaction rules per monitoring/README.md "Sensitive-parameter policy");
  acknowledgement is recorded in the notification DB; persistence: an alert
  fired before a service restart is still visible after (store-backed, not
  in-memory only).
* Honest channel note (§12 channels): Telegram/email adapters are
  interface-only in the codebase — the §17 criterion requires DELIVERY AND
  VISIBILITY, which the in-dashboard center satisfies; out-of-band channels
  are an owner-configuration choice, not a plan gate.
* Evidence so far: rule matrix + store + emitters + redaction
  ALREADY-VERIFIED (tests/monitoring; SPR2-A8 reviews of the monitoring
  tasks). The live delivery/visibility run is PI-GATED. The §16 replacement
  host's row-5 gate (notification store reopens, recorded rules evaluate) is
  the natural anchor for the persistence check.
* Status: PI-GATED.

## 2. §16 checklist execution recording

When the §16 skeleton is executed (P11-REC-07), each row's gate result is
recorded as: `| row | step | gate | OBSERVED result | evidence path | date |`.
Rows that fail are recorded as failures with logs — the skeleton's own rule:
"nothing here has been executed; every gate below is a verification the
executor OBSERVES and records" (backup/README.md §16). The completed table +
evidence paths constitute the DEVELOPMENT_PLAN §13 acceptance gate
"Replacement-host recovery procedure is demonstrated or rehearsed".
