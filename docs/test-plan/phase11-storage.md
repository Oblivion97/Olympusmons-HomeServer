# Phase 11 — Storage failure-scenario test plan (A9)

**Status: PLAN.** Each case's status is marked individually: the LOGIC behind
most cases is ALREADY-VERIFIED by the dev-host suite (tests/storage — see
storage/README.md "Tests" section; 377 tests as of SPR2-A2-02, count drifts),
but the PHYSICAL event (pulling a cable, a real unmount, real inodes) is
Pi-gated. Legend: [test-plan README.md §1](README.md#1-status-legend-used-by-every-case-and-the-traceability-matrix).

Sources: DEVELOPMENT_PLAN §14 "Storage tests"; ARCHITECTURE §7.2 (discovery),
§7.4 (thresholds), §7.8 (safe eject), §11.2 (missing drive), §11.4 (boot
validation), §17 Storage criteria; storage/README.md §§2–5 (identity,
discovery, registry, allocation), §6 (thresholds), §7 (mount/write guard),
§9 (eject coordinator), §10 (migration preflight), §11 (inventory),
§12 (adapter allowlist); DEVELOPMENT_PLAN §18 checklists ("Before adding a
drive", "Before ejecting a drive").

Safety rails for the whole file (non-negotiable, from the sources above):

* No format/partition/erase ever happens in a test (ARCHITECTURE §7.1; the
  adapter allowlist rejects mutating tools — storage/README.md §12).
* A test that destroys data or needs destructive repair is R3 → OWNER-DECISION
  gate before execution; "inode exhaustion simulation **where safe**" (§14) is
  read exactly that way.
* Every physical case runs with a paired env record (tests/README.md §3) and a
  verbatim log; the §7.2 identity keys (fs-uuid primary, partuuid fallback,
  serial, wwn — storage/README.md §2) are the reused oracle everywhere.

## 1. Cases

### P11-STOR-01 — Drive connected at boot

* Steps: with the drive attached, boot (or reboot) the Pi; walk
  DEVELOPMENT_PLAN §18 "Before adding a drive" checklist items 1–6 as the
  observation script.
* Expected (traced): discovery classifies the volume; registry records
  identity fields, never device names (storage/README.md §3, §4); mount-guard
  validates expected identity before dependent services start (§7; §11.4).
* Evidence so far: discovery/classification/boot-ordering logic is
  ALREADY-VERIFIED in tests/storage (lsblk/blkid fixture parsing, identity
  matching — storage/README.md "Tests"); the boot itself is PI-GATED.
* Status: PI-GATED.

### P11-STOR-02 — Drive connected after boot (hot attach)

* Steps: boot without the drive; attach it later via USB; observe discovery
  event → registry → mount validation → service resumption path
  (ARCHITECTURE §11.2 "Resume only after integrity and path checks").
* Alerts: `drive_attached` fires (monitoring/README.md rule matrix).
* Status: PI-GATED.

### P11-STOR-03 — Drive absent at boot

* Steps: boot with the registered drive absent; verify: volume marked
  unavailable; no writes to its mount path; NO root-filesystem fallback
  (ARCHITECTURE §11.2; §17 "An unexpectedly removed drive does not cause
  writes to fall back to root storage"); media shown unavailable, not deleted;
  admin notified.
* Evidence so far: the refusal logic is ALREADY-VERIFIED — the write-guard's
  root-fallback refusal and absent-mount refusal are unit-tested
  (tests/storage; storage/README.md §7) and reviewed (SPR1-A8-01/02/03 gates).
  The physical boot is PI-GATED.
* Status: PI-GATED.

### P11-STOR-04 — Unexpected disconnect during idle

* Steps: with no active I/O beyond monitoring, disconnect the drive's power/
  USB (enclosure switch or cable pull — owner-approved physical action).
* Expected: same §11.2 degradation set as STOR-03 plus
  `drive_unexpected_disconnect` alert (monitoring/README.md rule matrix);
  inventory rows preserved (storage/README.md §11).
* Status: PI-GATED.

### P11-STOR-05 — Unexpected disconnect during download

* Steps: repeat STOR-04 with an active qBittorrent download targeting the
  volume.
* Expected: download pauses/fails safe (media/README.md §5 storage-contract
  consumption rules); no partial-file corruption beyond the download's own
  resume semantics; no root-fs fallback; alert fires; recovery resumes the
  download only after identity revalidation (§11.2).
* Status: PI-GATED.

### P11-STOR-06 — Attempt eject during playback

* Steps: start a stream reading from the volume; issue the eject request
  through the coordinator (`request_eject` → `scan` → `decide`).
* Expected: refusal with machine-readable reason (active read = BLOCKER —
  storage/README.md §9 classification table; open-file probe via the `lsof`
  allowlist entry, §12); `ejection_blocked` alert; playback continues
  undisturbed; refusal audited (`eject_refused`, §9).
* Evidence so far: coordinator classification and refusal paths are
  ALREADY-VERIFIED in tests/storage (§9 "Safe eject coordinator", incl. F-1
  unknown-first, F-7 concurrency; review SPR2-A8-01/02). The live-probe
  behavior is PI-GATED.
* Status: PI-GATED.

### P11-STOR-07 — Attempt eject during backup write

* Steps: trigger a backup job writing to the volume; attempt eject.
* Expected: BLOCKER via active-write detection; refusal; backup job untouched;
  audit + alert as STOR-06. DEVELOPMENT_PLAN §18 "Before ejecting a drive"
  checklist (9 items: Eject Pending → safe-to-remove confirmation) is the
  step script for the SUCCESSFUL variant of this case (empty volume).
* Status: PI-GATED.

### P11-STOR-08 — Drive nearly full

* Steps: fill the volume to the configured thresholds (synthetic writes by
  the test operator — never by deleting user data); cross the warning,
  critical, and (if reachable) protection levels.
* Expected: threshold engine emits `notice`/`warning`/`critical`/
  `protection` behaviors exactly per storage/README.md §6 and the level
  boundaries; alerts `storage_capacity_warning`/`_critical` fire
  (monitoring/README.md rule matrix); downloads pause at `protection`
  (ARCHITECTURE §17 "Downloads pause when storage reserve is threatened").
* Evidence so far: level boundaries and behavior semantics ALREADY-VERIFIED in
  tests/storage threshold suite (§6). Real-fill behavior is PI-GATED.
* Status: PI-GATED.

### P11-STOR-09 — Inode exhaustion simulation (where safe)

* Steps: ONLY on a dedicated disposable test volume (never a user-data
  volume): create small files until inode exhaustion; observe threshold
  behavior and reporting; then delete the test files.
* Owner gate: §14 says "where safe"; consuming the last inodes of a real
  volume is R3-adjacent → OWNER-DECISION before execution (which volume, when,
  rollback = file deletion).
* Evidence so far: inode-level logic ALREADY-VERIFIED in tests/storage
  (inode-exhaustion drives level; missing inode monitoring is explicit).
* Status: OWNER-DECISION + PI-GATED.

### P11-STOR-10 — Filesystem read-only / error state simulation

* Steps: force the filesystem into read-only error state using the kernel's
  remount or an injected device fault on a DISPOSABLE volume (method chosen at
  execution time; no data-volume exposure).
* Expected: writes refused; the guard reports the state instead of retrying
  (storage/README.md §7 fail-closed contract); admin notified; recovery =
  clear remount/reboot procedure.
* Status: PI-GATED (method choice may add OWNER-DECISION).

### P11-STOR-11 — Same mount path, different device identity

* Steps: swap the physical drive (or its partition) so the SAME mount path
  carries a DIFFERENT volume identity; present it to the stack.
* Expected: mount guard refuses (`same_path_different_device` —
  storage/README.md §7; ARCHITECTURE §11.2 "Revalidate filesystem identity
  before remounting"); no service starts against the impostor; alert fires;
  identity rules of §2 are the oracle (fs-uuid primary, partuuid fallback).
* Evidence so far: this exact scenario is ALREADY-VERIFIED as a unit test
  (`test_same_path_different_device_refused`, tests/storage) — the physical
  swap is PI-GATED.
* Status: PI-GATED.

### P11-STOR-12 — Migration verify-before-delete (§17 Storage item 8)

* Steps: with a disposable second volume, run the migration preflight +
  plan (storage/README.md §10), copy, verify checksums, and exercise the
  source-deletion authorization token path.
* Expected: deletion is impossible without the explicit approval token
  (storage/README.md §10 "Source deletion — never without an explicit approval
  token"); verify-before-delete ordering enforced; `migration_completed` alert
  on success path only.
* The deletion step itself is R3 → OWNER-DECISION; the preflight/plan/copy/
  verify portions are PI-GATED.
* Evidence so far: preflight plan logic ALREADY-VERIFIED in tests/storage (§10).
* Status: PI-GATED + OWNER-DECISION (deletion step only).

### P11-STOR-13 — Discovery is non-destructive (§17 Storage items 1–2)

* Steps: attach a drive carrying existing data (the current dev-host external
  drive is the real fixture per DEVELOPMENT_PLAN §3); run discovery +
  registration; checksum a sample of pre-existing files before/after.
* Expected: zero modification (ARCHITECTURE §17 "Existing data is not modified
  during discovery"; no automatic formatting — §7.1).
* Evidence so far: zero-write contracts are ALREADY-VERIFIED in tests/storage
  (registry open-path refusals, F2 non-DB-file byte-identity; SPR1-A8-03,
  SPR2-A8-01 gates). The physical run is PI-GATED.
* Status: PI-GATED.

### P11-STOR-14 — Allocation and reserve semantics on real hardware

* Steps: allocate Media/Backup/Unallocated capacities on the real volume per
  ARCHITECTURE §7.3; verify enforcement against the sum-of-budgets invariant
  and reserve rules (storage/README.md §5).
* Evidence so far: allocation invariant ALREADY-VERIFIED in tests/storage
  (§5, incl. F1 concurrency regression). The real-volume run is PI-GATED.
* Status: PI-GATED.

## 2. Result recording

Per case: env record (`capture_env.py --out …`), verbatim command/log capture,
before/after identity snapshots (`lsblk -o …`, registry state), and the §18
checklist printout where the case walks one. Failures are recorded as facts
with logs, never smoothed into passes; a failed case blocks dependent cases
and the Phase 11 report notes it as a known limitation candidate
(DEVELOPMENT_PLAN §14 deliverables).
