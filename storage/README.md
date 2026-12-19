# Olympus Mons — Storage Foundation (SPR1-A2-01)

Owner: **A2 Platform & Storage Engineer** · Milestone: **M2 storage foundation (software track)**
Brief: `agents/briefs/SPR1-A2-01.md` · Architecture: `docs/OLYMPUS_MONs_ARCHITECTURE.md` §7, §11.2, §20
Stack: Python ≥ 3.11 (API surface), standard library only (ADR-0001).

> **Status:** the logic and its contracts are implemented and unit-tested host-agnostically.
> Real-device behavior (mount, udev, USB disconnects, boot behavior) is **target validation,
> pending — Pi access required** (AGENT_SYSTEM §2 principle 5; DEVELOPMENT_PLAN Phase 3 gates).
> No test result on this dev host substitutes for target evidence.

---

## 1. What this package provides

| Module | Responsibility | Publishes |
|---|---|---|
| `adapter.py` | The only place OS commands are issued; read-only allowlist | `CommandRunner`, `LinuxCommandRunner`, `CommandResult` |
| `identity.py` | Stable volume identity | `VolumeIdentity`, `stable_key` |
| `discovery.py` | Drive discovery (`lsblk --json`, `blkid -o json` fallback) + classification | `discover_volumes`, `classify_scan`, `DiscoveredVolume` |
| `registry.py` | SQLite volume registry, schema v1, state machine, audit events | `StorageRegistry` |
| `allocation.py` | Media/Backup/Unallocated budget model (pure math) | `validate_allocation`, `build_summary` |
| `thresholds.py` | Capacity/inode threshold policy engine (pure function) | `evaluate_thresholds` |
| `mount_guard.py` | Mount-safety guard + write-guard | `verify_expected_volume`, `WriteGuard` |

**Safety invariants enforced by design:**

1. `/dev/sdX` is never an identity. Device names exist only as runtime hints
   (`device_hint`, `device_path`) for operator display.
2. No destructive helper exists in this package. `LinuxCommandRunner` enforces a
   read-only allowlist (`lsblk`, `blkid`, `findmnt`); anything else — including
   every mutating tool — is rejected before a process is spawned.
3. Every guard decision fails closed: absent mount, unknown identity, identity
   mismatch, or unusable probe ⇒ **refuse the write**. There is no fallback to
   the root filesystem, ever (ARCHITECTURE §11.2).
4. `sum(Media, Backup budgets) + reserve ≤ capacity` is enforced **atomically
   inside one write transaction** (`BEGIN IMMEDIATE`): concurrent writers
   serialize before they can observe state, so a violating combination can
   never be committed (review finding F1). Unknown capacity refuses all budget
   changes.
5. The registry refuses to record a volume without a stable identity
   (classification `unknown`), refuses the root filesystem (anything currently
   mounted at `/`), and refuses **any volume whose mount state could not be
   observed** (e.g. the `blkid` fallback — such a volume cannot be proven NOT
   to be the root filesystem; review finding F3).

---

## 2. Volume identity (criterion 1)

`VolumeIdentity(fs_uuid, partition_uuid, serial, wwn, fstype, label, device_hint)`

* `stable_key` priority: **filesystem UUID** (`fs:<normalized>`) → **partition UUID**
  (`part:<normalized>`) → **serial** (`hw:<normalized>`) → **WWN** (`hw:<normalized>`).
* Tokens are normalized (lowercase, separators dropped, known prefixes like
  `uuid=`/`wwn=`/`0x` stripped **iteratively** so `wwn=0x…` and bare `0x…` forms
  of the same WWN yield one canonical key — finding F7), so the same hardware
  always yields the same key across tools and boots.
* `fstype`, `label`, `device_hint` are descriptive/runtime-only; they never enter
  the key. A volume with no stable component yields `stable_key = None` and is
  classified `unknown` — it is never registered or guessed.
* `matches_observation(...)` compares a live `blkid` observation against the
  expected identity: if the expected identity carries a filesystem UUID, the
  observed filesystem UUID must match exactly (partition-UUID fallback applies
  only when the *expected* identity has no fs UUID).

---

## 3. Discovery (criterion 2)

```python
from storage.adapter import LinuxCommandRunner
from storage.discovery import discover_volumes, classify_scan

result = discover_volumes(LinuxCommandRunner())          # read-only scan
# result.volumes  -> tuple[DiscoveredVolume, ...]
# result.devices  -> tuple[DiscoveredDevice, ...]   (partitions included)
# result.source   -> "lsblk" | "blkid"
# result.warnings -> tuple[str, ...]

scan = classify_scan(result.volumes, registry)           # vs StorageRegistry
# scan[i].kind in {NEW, KNOWN, DUPLICATE, UNKNOWN}
```

* Primary prober: `lsblk -b --json --output NAME,PATH,TYPE,SIZE,UUID,PARTUUID,FSTYPE,LABEL,MOUNTPOINT,SERIAL,WWN,MODEL`.
* Fallback prober: `blkid -o json` (no sizes/mounts/serials — documented limitation).
  If both probes fail or return unparseable output, `DiscoveryError` is raised — a scan
  that cannot be trusted must fail closed.
* Volume candidates are nodes carrying a filesystem (`fstype` present): partitions,
  whole-disk filesystems, and LUKS-mapped filesystems (`crypt` children inherit the
  underlying partition UUID as fallback identity). `swap`/pseudo filesystems are
  skipped. Unformatted partitions stay visible in the device inventory but are not
  volume candidates (no stable fs identity; registration requires owner action and is
  out of scope — formatting is R3, human-only).
* Classification semantics:

| Kind | Meaning | Action expected from caller |
|---|---|---|
| `new` | stable key, not in registry | record as `unregistered`; admin approval required before `registered` |
| `known` | stable key already in registry | update `last_seen_at`; no new row |
| `duplicate` | the **same** stable key appears on 2+ nodes in one scan (clone/copy) | do **not** register silently; owner review |
| `unknown` | no stable identity derivable | never record; never guess |

* A volume mounting at `/` is flagged (`mounts_root`); `record_discovery` refuses it:
  the root filesystem is system storage, not managed bulk storage.
* **Mount observability (`mount_observed`, finding F3):** `True` only for the
  `lsblk` path (mount state observable). The `blkid` fallback sets `False` — it
  cannot observe mounts, so such a volume cannot be proven NOT to be the root
  filesystem. `record_discovery` refuses any volume with `mount_observed=False`:
  degraded scans stay discovery-only (visible for classification), and
  registration requires a proper `lsblk` scan.

---

## 4. Registry — SQLite schema v1 (criterion 3)

Default store: one SQLite database file (path chosen by the deployer; local DBs are
gitignored). Schema version is stamped in `schema_version` and checked on every
open: a mismatch raises `SchemaError` (migrations are a serialized surface — one A2
task at a time; no silent migration).

**Registry-open contract (findings N1/N2, SPR1-A2-03).** Every refused open raises
`SchemaError` (a `RegistryError`) with **zero writes** — the database is left
byte-identical and repeated opens stay stable:

* a database stamped with a different version;
* a database containing **any non-registry table — registry databases are
  dedicated, with or without a v1 stamp** (finding N2);
* a database whose registry-named tables do not match the v1 column sets: a
  foreign table that merely *names* itself `volumes`/`allocations`/`audit_events`/
  `schema_version` is never adopted — the column set is verified against the DDL
  before any recovery DDL runs (finding N1);
* a file that is not a readable SQLite database.

Only an empty database, or an interrupted v1 init whose existing tables all match
the v1 shapes, receives the recovery DDL — which runs atomically inside one
transaction: any `sqlite3.Error` during recovery becomes `SchemaError` and the
transaction is rolled back, so partial schema state can never persist and refused
opens can never loop (finding N1).

```sql
CREATE TABLE schema_version (
    version    INTEGER NOT NULL PRIMARY KEY CHECK (version = 1),
    applied_at TEXT    NOT NULL
);

CREATE TABLE volumes (
    id             INTEGER PRIMARY KEY,
    volume_key     TEXT    NOT NULL UNIQUE,      -- stable identity key
    fs_uuid        TEXT    UNIQUE,               -- primary identity component (NULL allowed)
    partition_uuid TEXT,
    serial         TEXT,
    wwn            TEXT,
    fstype         TEXT,
    label          TEXT,
    friendly_name  TEXT,
    mount_point    TEXT,                          -- expected mount (POSIX abs path)
    capacity_bytes INTEGER,                       -- NULL = unknown (refuses budgets)
    reserved_bytes INTEGER NOT NULL DEFAULT 0,    -- operational headroom
    state          TEXT NOT NULL CHECK (state IN (
                       'unregistered','pending','registered',
                       'unavailable','eject_pending')),
    device_hint    TEXT,                          -- runtime /dev name, NOT identity
    created_at     TEXT NOT NULL,                 -- ISO-8601 UTC
    updated_at     TEXT NOT NULL,
    last_seen_at   TEXT
);

CREATE TABLE allocations (
    id           INTEGER PRIMARY KEY,
    volume_id    INTEGER NOT NULL REFERENCES volumes(id) ON DELETE CASCADE,
    domain       TEXT    NOT NULL CHECK (domain IN ('media','backup')),
    budget_bytes INTEGER NOT NULL CHECK (budget_bytes >= 0),
    created_at   TEXT    NOT NULL,
    updated_at   TEXT    NOT NULL,
    UNIQUE (volume_id, domain)
);

CREATE TABLE audit_events (
    id          INTEGER PRIMARY KEY,
    occurred_at TEXT NOT NULL,
    actor       TEXT NOT NULL,
    category    TEXT NOT NULL,        -- discovery | lifecycle | allocation | custom
    volume_id   INTEGER REFERENCES volumes(id) ON DELETE SET NULL,
    event       TEXT NOT NULL,
    details     TEXT NOT NULL        -- JSON
);
```

### Volume state machine

`fs_uuid` carries a UNIQUE constraint (brief criterion 3): the registry refuses to
record a second volume with the same filesystem UUID (`ValidationError`, "duplicate —
owner review required"). Scan-level duplicates (same stable key twice in one scan)
are flagged by `classify_scan` before any write reaches the registry.

```
unregistered ──request_registration──▶ pending
pending      ──approve──▶ registered
pending      ──reject──▶ unregistered
registered   ──mark_unavailable──▶ unavailable          (drive missing / identity mismatch)
unavailable  ──mark_reavailable──▶ registered           (identity re-verified before resume)
registered   ──request_eject──▶ eject_pending           (Phase 6 workflow entry)
eject_pending──cancel_eject──▶ registered
eject_pending──mark_unavailable──▶ unavailable           (removed after eject request)
eject_pending──complete_eject_deregister──▶ unregistered (clean unmount verified; may re-register later)
```

Any other combination raises `IllegalTransition` (fail closed). Every transition,
allocation change and discovery sighting is written to `audit_events` with actor,
category, UTC timestamp and JSON details.

Core API (also the contract for A4/A5/Phase 5):

```python
registry = StorageRegistry("path/to/registry.sqlite3")

record, created = registry.record_discovery(volume, actor="scan-job")
registry.transition(key, "request_registration", actor="admin")
registry.transition(key, "approve", actor="admin", friendly_name="Media A",
                    mount_point="/srv/media", capacity_bytes=2_000_398_931_968)
registry.transition(key, "mark_unavailable", actor="monitor", note="drive not seen")

registry.set_reserve(key, 20_000_000_000, actor="admin")
registry.set_allocation(key, "media", 800_000_000_000, actor="admin")
registry.set_allocation(key, "backup", 1_200_000_000_000, actor="admin")
# → CapacityViolation: 800 GB + 1200 GB = 2000 GB > usable 1980.4 GB (F5-corrected example)
summary = registry.allocation_summary(key)          # AllocationSummary (immutable)

registry.expected_identity_for("/srv/media")        # VolumeIdentity for the mount guard
registry.find_by_key(key) / registry.find_by_mount("/srv/media") / registry.list_volumes()
registry.events(volume_id=record.id, category="lifecycle")
```

### Contract notes (findings F1/F6 — SPR1-A2-02)

* **Atomic invariant (F1):** every mutation (`record_discovery`, `transition`,
  `set_allocation`, `set_reserve`, `set_capacity`, `record_event`) runs inside
  one `BEGIN IMMEDIATE` transaction with a 5 s `busy_timeout`; the
  sum-of-budgets check and the write are serialized on the write lock. Two
  concurrent writers therefore cannot both commit: the second validates against
  the first writer's committed state and is refused (`CapacityViolation`). A
  violating state can never be persisted through the API.
* **`allocation_summary()` never raises on API-persisted data (F1):** it reads
  inside a deferred (snapshot) transaction. It raises `CapacityViolation` only
  if the *persisted* data itself violates the invariant — which can only happen
  for databases written outside the API (legacy/direct SQL). In that case the
  corruption is surfaced loudly, never hidden, and a corrective write that
  restores the invariant is accepted.
* **Post-commit return values (F6):** `set_allocation()` and `set_reserve()`
  return the `AllocationSummary` built from the same write transaction, i.e.
  the state **just committed**. It always equals a fresh authoritative
  `allocation_summary()` read. Callers may rely on the returned summary without
  re-reading. If the write is refused, nothing is persisted and no summary is
  returned.

---

## 5. Allocation model (criterion 3, ARCHITECTURE §7.3)

* Domains: `media`, `backup` (v1). **Unallocated is derived, never stored:**
  `unallocated = capacity − reserve − Σ budgets`.
* Invariant: `Σ budgets + reserve ≤ capacity` — enforced in
  `validate_allocation` and again inside every registry write that touches
  capacity, reserve or budgets. Violations raise `CapacityViolation`; the failed
  write is not applied.
* Allocation changes require state `registered` and known capacity (unknown
  capacity refuses all budget writes — fail closed). Existing files are never
  moved or deleted because an allocation value changes (§7.3); enforcement of
  budgets at the filesystem level (quotas/directories) is a later task consuming
  this contract.

---

## 6. Threshold engine (criterion 4, ARCHITECTURE §7.4)

Pure function — no clock, no I/O:

```python
from storage.thresholds import UsageSnapshot, evaluate_thresholds

decision = evaluate_thresholds(UsageSnapshot(
    used_bytes=1_600_000_000_000,
    capacity_bytes=2_000_000_000_000,
    used_inodes=900_000, total_inodes=1_000_000,
    read_only=False,
))
decision.level        # ThresholdLevel (ok|notice|warning|critical|protection|emergency)
decision.behaviors    # ThresholdBehaviors — the required §7.4 actions
```

| Threshold (used/capacity, per volume, configurable) | Level | Required behavior |
|---|---|---|
| ≥ 70 % | `notice` | show capacity trend in admin dashboard |
| ≥ 80 % | `warning` | notify administrators; forecast exhaustion |
| ≥ 85 % | `critical` | reject non-essential large writes and new downloads if they risk reserve (`require_reserve_check`) |
| ≥ 90 % | `protection` | pause new downloads to the volume; block new allocations |
| ≥ 95 % | `emergency` | stop non-essential writes; protect filesystem/database headroom |

* Byte and inode levels are computed separately; the final level is the more
  severe of the two. Thresholds must be strictly increasing (`ThresholdConfigError`
  otherwise). Boundaries are inclusive (`≥`).
* Non-negotiable semantics encoded in `ThresholdBehaviors`:
  `allow_existing_streams` is always `True` — an existing read-only stream is never
  stopped because a threshold was crossed; no behavior ever deletes backup data.
* Thresholds do not replace per-write free-bytes checks; at/above `critical` the
  engine requires an explicit reserve check (`require_reserve_check`).
* `read_only` is surfaced as an advisory field (writes are impossible — consumers
  must stop writes independently of the threshold level).

---

## 7. Mount-safety guard + write-guard (criterion 5, ARCHITECTURE §7.6, §11.2)

```python
from storage.adapter import LinuxCommandRunner
from storage.mount_guard import LinuxMountProbe, MountSafetyGuard, WriteGuard

guard = MountSafetyGuard(LinuxMountProbe(LinuxCommandRunner()))

decision = guard.verify_expected_volume("/srv/media", registry.expected_identity_for("/srv/media"))
if not decision.allowed:
    ...   # NEVER write; surface decision.reason/detail to the admin

wg = WriteGuard(guard)
wg.assert_write_allowed("/srv/media", expected, purpose="backup job")   # raises unless safe
```

Decision outcomes (`MountSafetyDecision.reason`): `ok` | `mount_absent` |
`identity_mismatch` | `identity_unknown` | `probe_unavailable` — only `ok` allows
a write.

Guarantees:

* **No root-fallback writes.** When a drive disappears, `findmnt -T <path>`
  resolves the bare directory to the root filesystem; the root fs UUID mismatches
  the expected volume identity and the write is refused with an explicit
  "never fall back" message. The same guard catches *same mount path, different
  device* (§7.6).
* **Fail closed on uncertainty.** Unreadable observed UUID (`identity_unknown`),
  non-POSIX path, or an unavailable probe (`probe_unavailable` — e.g. wrong OS or
  missing binary) all refuse. The dev host (Windows) therefore refuses too — by
  design; Linux realization is target-validated on the Pi.
* The probe uses only allowlisted read-only commands: `findmnt --json -T <path>`
  then `blkid -o json <device>` (canonical `UUID=…` sources skip blkid; btrfs
  `/dev/sda1[/subvol]` notation is stripped before probing).

### Contract for A4 (media) and A5 (backup)

1. Obtain the expected identity from the registry:
   `expected = registry.expected_identity_for(mount_point)` (raises `UnknownVolume`
   if nothing is registered at that path — then refuse).
2. Before **every** write session (download, import, backup job) call
   `WriteGuard.assert_write_allowed(mount_point, expected, purpose=...)`; on
   `MountAbsentError` / `IdentityMismatchError` / `IdentityUnknownError` /
   `ProbeUnavailableError` stop the job and surface the decision — never retry into
   a bare directory.
3. Consult `evaluate_thresholds(...).behaviors` before scheduling new downloads
   (pause at `protection`, stop non-essential writes at `emergency`, reserve check
   at/above `critical`). Existing streams are never interrupted by thresholds.
4. Mark volumes `unavailable` via the registry when the guard reports an
   absent mount for a registered path; resume (`mark_reavailable`) only after
   `verify_expected_volume` succeeds — never before identity re-verification.

### Contract for Phase 5 (admin API / Storage Explorer)

* The API surface should expose: registry records + states + allocation summaries
  (`AllocationSummary`), discovery scan results with classifications, threshold
  decisions (`ThresholdDecision`, `behaviors.as_dict()`), and guard decisions
  (`MountSafetyDecision`) — all are JSON-serializable frozen dataclasses/enums.
* Audit trail: every mutation flows through `audit_events`; the admin UI must
  render them (category filters: `discovery`, `lifecycle`, `allocation`).

---

## 8. Adapter contract

```python
class CommandRunner(ABC):
    def run(self, argv: Sequence[str], *, timeout_s: float = 10.0) -> CommandResult: ...
```

* `LinuxCommandRunner` allowlist: `lsblk`, `blkid`, `findmnt` — bare names only
  (absolute paths rejected). All other binaries (including every mutating tool)
  raise `CommandNotAllowed` before any process is spawned.
* Missing binaries/platforms raise `CommandUnavailable`; timeouts raise
  `CommandFailed`. Callers treat every non-`CommandResult` outcome as
  "cannot verify" and fail closed.
* Tests inject a fake executor (`LinuxCommandRunner(executor=...)`); no unit test
  spawns a real process or touches a real device.

---

## 9. Tests

```bash
# from the repository root
python -m unittest discover -s tests/storage -v
```

* 183 unit tests, fixtures only (string fixtures shaped like real `lsblk`/`blkid`/
  `findmnt` output; no real devices, no real disks). Includes the SPR1-A2-02
  regression tests for review findings F1–F7 (class `RemediationRegressions` and
  the F7/F3 parser tests) and the SPR1-A2-03 regression tests for re-review
  findings N1/N2 (class `ReReviewRegressions`).
* Registry test databases are created under `tmp/spr1-a2-01-tests/` (gitignored,
  `*.sqlite3`/`*.db` excluded) or the OS temp dir, and are deleted in `tearDown`
  (explicitly closed connections; a cleanup failure raises rather than being
  silently swallowed — finding F4).
* Suite must pass under **both** dev runtimes (system Python 3.14.6 and the DSH
  bundled Python 3.12.14). API surface is ≤ 3.11 per ADR-0001 (the Pi's expected
  3.13 interpreter is unverified — SPR0 finding §8.3).
* Real-device behavior (mount, USB disconnect, boot with/without drive) is
  **target validation, pending** — Pi-gated, never substituted by dev-host results.

## 10. Out of scope for this task (explicitly)

* No format/partition/erase/force-eject helpers (R3 is human-only; none implemented).
* No HTTP API, no UI, no mount orchestration (Phase 5/6 tasks consume these contracts).
* No filesystem-level quota enforcement; no file-to-drive inventory indexer
  (§7.6/§7.7 — later tasks; the registry and identity contracts here are their inputs).
* No dependency registry entries (§7.9 schema is a later serialized task; the audit
  event store here already records lifecycle/allocation history).
