# Olympus Mons — Storage Foundation (SPR1-A2-01, extended by SPR2-A2-01, SPR2-A2-03)

Owner: **A2 Platform & Storage Engineer** · Milestones: **M2 storage foundation**,
**M4 safe storage operations — dependency registry + safe eject + migration preflight**
(DEVELOPMENT_PLAN §9, software track), **M3/M4 Storage Explorer groundwork — file-to-drive
inventory** (DEVELOPMENT_PLAN §8, software track)
Briefs: `agents/briefs/SPR1-A2-01.md`, `agents/briefs/SPR2-A2-01.md`, `agents/briefs/SPR2-A2-03.md` ·
Architecture: `docs/OLYMPUS_MONs_ARCHITECTURE.md` §7, §11.2, §20
Stack: Python ≥ 3.11 (API surface), standard library only (ADR-0001).

> **Status:** the logic and its contracts are implemented and unit-tested host-agnostically.
> Real-device behavior (mount, udev, USB disconnects, boot behavior, the actual unmount) is
> **target validation, pending — Pi access required** (AGENT_SYSTEM §2 principle 5;
> DEVELOPMENT_PLAN Phase 3/6 gates). No test result on this dev host substitutes for target
> evidence.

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
| `dependencies.py` *(SPR2-A2-01)* | Dependency registry (§7.9) on its OWN dedicated SQLite DB | `DependencyRegistry`, `DependencyRecord` |
| `eject.py` *(SPR2-A2-01)* | Safe-eject coordinator: request → scan → classify → decide → authorize | `EjectCoordinator`, `EjectAuthorization` |
| `migration.py` *(SPR2-A2-01)* | Migration preflight: capacity/identity/plan + approval-token source deletion | `MigrationPreflight`, `MigrationPlan`, `SourceDeletionAction` |
| `inventory.py` *(SPR2-A2-03)* | File-to-drive inventory (§7.6/§7.7) on its OWN dedicated SQLite DB + pure scan reconciliation | `FileInventory`, `FileRecord`, `reconcile_scan`, `LocateResult` |

**Safety invariants enforced by design:**

1. `/dev/sdX` is never an identity. Device names exist only as runtime hints
   (`device_hint`, `device_path`) for operator display.
2. No destructive helper exists in this package. `LinuxCommandRunner` enforces a
   read-only allowlist (`lsblk`, `blkid`, `findmnt`, `lsof`); anything else —
   including every mutating tool — is rejected before a process is spawned.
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
6. *(SPR2-A2-01)* The dependency registry uses its OWN dedicated SQLite file
   (own schema stamp `dependency-schema` v1) — the volume-registry DB's v1
   schema is never migrated (SPR1-A2-01 finding N2 dedicated-DB rule, set by
   A0).
7. *(SPR2-A2-01)* Eject fails closed: a dependency whose status is `unknown`
   BLOCKS eject, and an eject that cannot be fully verified (probe
   unavailable, unresolved dependency, wrong volume state) never authorizes.
8. *(SPR2-A2-01)* The coordinator and preflight are decision-only: the unmount
   authorization and the source-deletion action are DATA objects. No unmount,
   flush, copy or delete capability ships in this package — execution belongs
   to future, separately gated host services (R3 remains human-only).
9. *(SPR2-A2-03)* The file inventory never infers physical location from a
   pathname alone (§7.6): `locate()` answers the file-to-drive question only
   after the expected volume identity (volume_key + filesystem UUID) is
   verified against the identity evidence recorded at scan time, and a
   same-path/different-volume situation is reported as an explicit
   `identity_mismatch` — with the claiming identities — never a guess
   (DEVELOPMENT_PLAN §8 gate). Scan listings are consumed as DATA; no
   filesystem walking ships in this package (the walker is a Pi-gated host
   service, like the backup-policy pattern).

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
* **`allocation_summary()` with NULL persisted capacity raises
  `CapacityViolation`, never `TypeError` (SPR2-A2-03, SPR2-A8-01 backlog
  quirk):** pre-fix, a NULL persisted capacity surfaced as `TypeError`
  (`int(None)` inside the summary build) — flagged by SPR2-A8-01 and worked
  around in SPR2-A2-02. Post-fix the read fails closed with a label consistent
  with the `target_allocation_inconsistent` corruption semantics (F-5): a
  persisted allocation row behind a NULL capacity means "persisted allocations
  require known capacity" is violated — the stored data may be corrupt, the
  violation is surfaced loudly (the message names the volume, the row count
  and the invariant), and a corrective write that restores the invariant is
  accepted. A NULL capacity with zero allocation rows also refuses (an
  `AllocationSummary` cannot represent unknown capacity) with a plain
  "unknown capacity" message. Regression-tested red-first in
  `tests/storage/test_registry.py` (`BacklogQuirkRegressions`).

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

## 8. Dependency registry (SPR2-A2-01, ARCHITECTURE §7.9)

`storage/dependencies.py` tracks **what depends on a volume** so safe eject can
block removal while dependencies are active or unverifiable.

### Dedicated database (A0 decision)

The dependency registry uses its **own SQLite database file** with its own
schema stamp (`dependency-schema` v1, table `schema_version` + initialization
audit event) and cross-references volumes by `volume_key`. It NEVER opens or
migrates the volume-registry database (v1 schema frozen; SPR1-A2-01 finding N2
dedicated-DB rule). Rationale: the two stores have independent lifecycles, and
the frozen volume-registry v1 schema must not grow dependency rows. The
`volume_key` cross-reference has no SQL foreign key (cross-database), so
integrity is enforced at the coordinator boundary — `EjectCoordinator` verifies
the key against the `StorageRegistry` before any scan.

The open contract mirrors the volume registry: foreign tables, foreign shapes,
foreign versions and unreadable files are refused with **zero writes**
(`DependencySchemaError`; recovery DDL is atomic inside one transaction).

```sql
CREATE TABLE schema_version (
    version    INTEGER NOT NULL PRIMARY KEY CHECK (version = 1),
    applied_at TEXT    NOT NULL
);

CREATE TABLE dependencies (
    id               INTEGER PRIMARY KEY,
    volume_key       TEXT    NOT NULL,
    category         TEXT    NOT NULL CHECK (category IN (
                         'active_read','active_write','stored_content',
                         'application_data','service_reference',
                         'system_reference')),
    owner            TEXT    NOT NULL,
    path             TEXT,
    status           TEXT    NOT NULL CHECK (status IN ('ok','stale','unknown')),
    last_seen        TEXT    NOT NULL,
    resolution_action TEXT,
    resolved_at      TEXT,
    created_at       TEXT    NOT NULL,
    updated_at       TEXT    NOT NULL
);
-- natural key (NULL path deduped via COALESCE):
CREATE UNIQUE INDEX idx_dependencies_natural
    ON dependencies(volume_key, category, owner, COALESCE(path, ''));

CREATE TABLE audit_events (   -- same style as the volume registry
    id INTEGER PRIMARY KEY, occurred_at TEXT NOT NULL, actor TEXT NOT NULL,
    category TEXT NOT NULL, volume_key TEXT, event TEXT NOT NULL,
    details TEXT NOT NULL   -- JSON
);
```

### `DependencyRecord` (immutable, JSON-serializable via `to_dict()`)

Exactly the §7.9 fields: `category` (the six categories — and nothing else:
`active_read`, `active_write`, `stored_content`, `application_data`,
`service_reference`, `system_reference`), `owner` (user/service/job/container),
`volume_key`, `path` (absolute POSIX path on the volume, or None for
whole-volume; `..` rejected, fail closed), `status` (`ok` / `stale` /
`unknown`), `last_seen` (tz-aware ISO-8601), `resolution_action` (machine-
readable token, e.g. `stop`, `migrate`, `reconfigure`, or None), plus
`resolved_at` and registry bookkeeping (`dependency_id`, `created_at`,
`updated_at`).

**Data-layer invariant (F-1, SPR2-A8-01):** a record with `status="unknown"`
must NEVER carry `resolved_at` — construction is refused, so no such row can
be stored and later misread as resolved. The classifier additionally checks
`unknown` before any resolution stamp (defense in depth): "unknown blocks"
holds at the data layer, not just at classification time.

### API and semantics

```python
from storage.dependencies import DependencyRegistry, DependencyRecord

deps = DependencyRegistry("path/to/dependencies.sqlite3")   # dedicated DB

record, created = deps.add(record, actor="scanner")   # upsert on natural key
deps.resolve(record.dependency_id, actor="admin")     # admin did the action
deps.expire(volume_key, cutoff_iso, actor="scanner")  # ok → stale before cutoff
deps.remove(record.dependency_id, actor="admin")      # bookkeeping row only
deps.list_by_volume(volume_key, include_resolved=True)
deps.find(volume_key, category, owner, path=None)
deps.events(volume_key=None, category=None, limit=100)
```

* `add()` is "observed now": a re-observation refreshes status/`last_seen`
  (keeping the recorded resolution action when the new record carries none)
  and **voids any prior resolution** — if a dependency is seen again, it is
  back. Audit: `dependency_added` / `dependency_seen_again`.
* `resolve()` sets `resolved_at` and is audited. Fail-closed rule: a
  dependency with status `unknown` can NOT be resolved — the eject gate stays
  blocked until a capable probe verifies it or the entry is removed
  explicitly. Resolving an already-resolved dependency is a no-op.
* `expire()` transitions unresolved `ok` rows last seen strictly before the
  cutoff to `stale` (one bulk audit event). It NEVER downgrades `unknown`
  rows (staleness never washes out "cannot verify") and skips unparseable
  stamps rather than guessing.
* `remove()` deletes a bookkeeping row and audits a full snapshot — it is
  registry housekeeping for a dependency that no longer exists, never a
  data-deletion capability.
* `actor` is required and validated for every mutating call (audit
  attribution).

---

## 9. Safe eject coordinator (SPR2-A2-01, ARCHITECTURE §7.8)

`storage/eject.py` drives the eject state machine **up to the authorization
boundary**. It is decision-only: besides injected read-only probes it issues
no commands and performs no filesystem operations — the unmount itself stays
with a future Pi-gated host service.

### State machine mapping

| §7.8 step | Coordinator method | Effect |
|---|---|---|
| 1-2 request + Eject Pending | `request_eject(volume_key, actor)` | Volume → `eject_pending` via the registry transition (idempotent); new jobs must refuse `eject_pending` targets. Audited via the registry lifecycle event. |
| 3-4 dependency scan + report | `scan(volume_key, actor)` → `EjectScanReport` | Reads the DependencyRegistry + runs injected probes; classifies every dependency. |
| 5 admin resolves | caller acts, then `DependencyRegistry.resolve(...)` | Resolution actions are listed on each finding. |
| 6 final scan + decision | `decide(volume_key, scan)` → `EjectDecision`; `authorize(volume_key, actor)` | Final scan inside `authorize`. |
| 7-10 flush/sync/unmount/confirm | **not here** | `EjectAuthorization.required_host_steps` tells the executing service what to do. |

Other paths: `cancel_eject()` (`eject_pending` → `registered`). Refusals raise
`EjectRefused` carrying an `EjectDecision` whose `reasons` are machine-readable
`EjectReason` objects (`code` ∈ `volume_unknown`, `state_not_permitted`,
`scan_target_mismatch`, `blocker_present`, `resolvable_unresolved`,
`unknown_dependency`, `probe_unavailable`); non-blocking advisories are
`warnings` (code `stale_dependency`). Refusals — including `volume_unknown`,
audited with `volume_id=NULL` and the key in the event details (F-4,
SPR2-A8-01) — and authorizations are audited in the volume registry
(`audit_events` category `eject`: `eject_authorized`, `eject_refused`);
per-scan polling is deliberately not audited.

**Concurrency note (F-7, SPR2-A8-01):** `request_eject`/`cancel_eject` read the
volume state and then transition it atomically inside the registry's
`BEGIN IMMEDIATE` write transaction. If a concurrent actor changes the state
between the coordinator's check and the transition, the registry raises its
own `IllegalTransition` exception (fail closed) instead of an `EjectDecision`.
`authorize()` performs no transition, so `IllegalTransition` cannot fire
there; its residual race window is closed only by the serialized
single-admin workflow (L-1 wording correction, SPR2-A8-02). Callers must
treat any registry exception as a refusal: no authorization exists unless
`authorize()` returns normally.

### Classification (fail closed)

`status == "unknown"` is evaluated FIRST (F-1 defense, SPR2-A8-01): a record
that somehow carries both `unknown` and a resolution stamp classifies UNKNOWN
and blocks — never RESOLVED.

| Dependency state | Classification | Blocks? |
|---|---|---|
| `status == "unknown"` (checked first) | `UNKNOWN` | **yes** (fail closed) |
| `resolved_at` set | `RESOLVED` | no |
| `status == "ok"`, resolution action recorded | `RESOLVABLE(action)` | yes (until resolved) |
| `status == "ok"`, no action recorded | `BLOCKER` | yes |
| `status == "stale"`, `active_read`/`active_write` | `BLOCKER` | **yes** — activity that went quiet without resolution/removal is unaccounted |
| `status == "stale"`, other categories | `WARN` | no (advisory) |

Authorization requires **zero blockers AND zero unknowns AND zero unresolved
resolvables AND no probe failures AND volume state `eject_pending`** — all
conditions, not merely some ("only if" in the brief is read as the necessary
set; the resolvable→resolved→authorized happy path requires unresolved
resolvables to block).

**Corrupted-row trade (L-3, SPR2-A8-02):** a row violating the
unknown/resolution invariant is unrepresentable via construction (F-1) but
remains reachable through direct-SQL tampering. Every record-materializing
dependency API (`get`/`find`/`list`/`resolve`/`remove`) then raises rather
than guesses, and the scan path refuses — so the volume cannot be ejected
until the row is removed out-of-band (owner-run direct SQL). The refusal is
currently not audited, and `list(include_resolved=False)` hides the row while
the scan still refuses — fail closed by design.

### `EjectAuthorization` — data only, token-guarded

`authorize()` performs the final scan and, only on success, mints an
`EjectAuthorization` — a frozen dataclass carrying the volume key, actor,
timestamp, the authorizing decision, the final scan, `note`, and
`required_host_steps = (flush_pending_writes, sync_filesystem,
verify_no_open_files, unmount, confirm_safe_to_remove)`. Construction is
guarded by a module-private token (mirroring the backup package's
`PruneAction` pattern): a forged token raises `EjectError`. The object is the
ONLY artifact a future host service may hand to the actual unmount; `to_dict()`
never includes the token. **This package contains no unmount capability.**

### Open-file probes (allowlist extension)

```python
from storage.adapter import LinuxCommandRunner
from storage.eject import EjectCoordinator, LinuxOpenFileProbe

coordinator = EjectCoordinator(
    StorageRegistry("volumes.sqlite3"),
    DependencyRegistry("dependencies.sqlite3"),
    probes=[LinuxOpenFileProbe(LinuxCommandRunner())],   # Linux only
)
```

* `lsof` was added to the adapter allowlist (§12) as a **read-only probe** —
  the only allowlist change in this task. No mutating tool was added.
* **Linux-only, documented degradation:** off-Linux (or missing binary), the
  runner raises `CommandUnavailable`; `LinuxOpenFileProbe` wraps it as
  `OpenFileProbeError`; the coordinator records a `ProbeFailure` (unknown
  open-file status) which **fail-closed BLOCKS eject**. The same degradation
  applies to unexpected `lsof` exit codes (only 0 and 1 — its normal
  "no open files" status — are accepted) and unparseable output.
* **Probe run prerequisites (F-2, SPR2-A8-01) — for the Phase 6 host
  service:** a 0/1 exit is trusted **only with empty stderr**. Any stderr
  diagnostic (per-file stat errors, e.g. a vanished mount point; or
  privilege-visibility limits) fails the probe → unknown → BLOCK. The probe
  must run with **sufficient privileges** (root/sudo on the Pi; `hidepid`
  mount options hide other users' open files) and against an existing mount
  point. **"lsof privilege behavior" is a Pi target-validation checklist
  item** (§13): verify on Debian 13 that root-run `lsof -F pcnf0 <mount>`
  yields empty stderr on a healthy system and that non-root runs visibly
  degrade — the empirical behavior could not be observed on the dev host.
* FD-mode mapping (conservative): `w`/`u` → `active_write`; `r` →
  `active_read`; unknown mode, plain numbers and special handles (`cwd`,
  `txt`, `mem`) → `active_write` (an open handle that cannot be proven
  read-only is treated as a potential writer).
* Probe findings are ephemeral scan input (`dependency_id=None`), never
  written as registry rows — the registry holds durable, known dependencies
  (services, jobs, libraries); probes catch live activity.

---

## 10. Migration preflight (SPR2-A2-01, ARCHITECTURE §7.10)

`storage/migration.py` proves capacity and identity BEFORE any byte moves. It
performs **no filesystem I/O**: the item manifest is caller-supplied data
(from the future §7.7 file-inventory task or an admin selection), like the
backup package's `PruneCandidate`.

### Preflight + plan

```python
from storage.migration import MigrationPreflight, MigrationItem

preflight = MigrationPreflight(registry)   # the StorageRegistry
plan = preflight.plan(
    source_key="fs:...", target_key="fs:...",
    items=(MigrationItem(rel_path="movies/x.mkv", size_bytes=12_345,
                         critical=True, checksum="sha256:..."),),
    actor="admin", reserve_bytes=1_000_000_000,
    require_checksums_for_critical=True,   # default (fail closed)
)
```

* **Identity checks:** both volumes registered, stable keys distinct
  (`same_volume` otherwise), both in state `registered`
  (`source_state_not_permitted` / `target_state_not_permitted` otherwise).
* **Capacity check (allocation-math reuse):** the target's authoritative
  `AllocationSummary` provides `unallocated = capacity − registry reserve −
  budgets`; the plan must satisfy `Σ item sizes + reserve_bytes ≤
  unallocated` (inclusive at the boundary). Unknown target capacity refuses
  (`unknown_target_capacity`). The plan's own extra `reserve_bytes` is
  operational headroom on top.
* **Plan object:** frozen `MigrationPlan` — ordered copy list (caller order
  preserved), verified `item_count`/`total_bytes`, `VerificationPolicy`
  (count+size structurally always on; `checksum_critical` per flag),
  attribution, `source_deletion=None`. Rejections raise
  `MigrationPreflightError` with machine-readable `reason` codes:
  `empty_selection`, `duplicate_item`, `invalid_item`, `invalid_reserve`,
  `invalid_source`/`invalid_target`, `unknown_source_volume`,
  `unknown_target_volume`, `same_volume`, `source_state_not_permitted`,
  `target_state_not_permitted`, `unknown_target_capacity`,
  `target_allocation_inconsistent` (F-5, SPR2-A8-01: a persisted
  `CapacityViolation` on read means the stored data violates the registry
  invariant — possible corruption; not "unknown capacity", still fail
  closed), `insufficient_capacity`, `missing_checksum`, `invalid_verification`,
  `invalid_plan`. Plan creation is audited (`migration_plan_created`).
* Duplicate `rel_path`s are refused; paths must be canonical relative POSIX
  paths (no leading `/`, no `..`, no backslash — same rules as the backup
  rel-path guard).

### Source deletion — never without an explicit approval token

§7.10 step 8 (delete source only after explicit approval AND successful
verification) is encoded structurally:

* `plan()` NEVER produces a deletion; `source_deletion` starts `None`.
* `approve_source_deletion(plan, approved_by=..., approved_at=..., reason=...)`
  is the ONLY way a `SourceDeletionAction` can exist. It demands approval
  attribution (non-empty `approved_by`, tz-aware `approved_at`), refuses
  unless the plan's verification policy includes checksum verification for
  critical items (`checksum_verification_required`), **re-verifies the plan
  against the CURRENT registry state** (volumes still registered/distinct/
  `registered`, capacity still sufficient — a stale plan never earns
  approval), and allows one approval per plan (`already_approved`). Audited:
  `migration_source_deletion_approved`.
* `SourceDeletionAction` is guarded by a module-private token (mirror of the
  backup `PruneAction` pattern): direct construction with a forged token
  raises `SourceDeletionNotAllowed`. The action is DATA ONLY —
  `to_dict()` carries attribution and plan identity, never the token.
  **No deletion executor exists in this package**; executing the action
  remains an owner-gated R3 step (AGENT_SYSTEM §2 rule 3) for a future
  migration service, after its own successful verification.

---

## 11. File-to-drive inventory (SPR2-A2-03, ARCHITECTURE §7.6/§7.7)

`storage/inventory.py` is the data model behind the Storage Explorer's
*"which physical drive contains this file?"* answer and its
reconciliation/orphan views. It is a **pure model**: scan listings are
consumed as DATA (`ScanBatch` objects produced by a future Pi-gated
host-service walker — the same decision-only pattern as the eject
coordinator and the migration preflight); **no filesystem walking ships in
this package**.

### Dedicated database (file-inventory-schema v1)

The inventory uses its **own SQLite database file** with its own schema
stamp (`file-inventory-schema` v1, table `schema_version` + initialization
audit event). It NEVER opens the volume-registry DB or the
dependency-registry DB (dedicated-DB rule; the three stores have
independent lifecycles and the frozen v1 schemas never grow foreign rows —
mutual-refusal tested both ways). `volume_key` cross-references the volume
registry with no SQL foreign key (cross-database); integrity is enforced by
the identity rule below and at the API boundary.

The open contract mirrors the volume and dependency registries: foreign
tables, **views/triggers (F-6 parity)**, foreign versions, foreign-shaped
own-named tables and unreadable files are refused with **zero writes**
(`InventorySchemaError`; recovery DDL is atomic inside one transaction;
byte-identical refusal tested via SHA-256).

```sql
CREATE TABLE schema_version (
    version    INTEGER NOT NULL PRIMARY KEY CHECK (version = 1),
    applied_at TEXT    NOT NULL
);

CREATE TABLE files (
    id                   INTEGER PRIMARY KEY,
    volume_key           TEXT    NOT NULL,   -- stable key (registry cross-ref)
    fs_uuid_seen_at_scan TEXT    NOT NULL,   -- identity evidence at scan time
    path                 TEXT    NOT NULL,   -- absolute POSIX path
    size_bytes           INTEGER NOT NULL CHECK (size_bytes >= 0),
    mtime                TEXT    NOT NULL,   -- tz-aware ISO-8601 observation
    content_hash         TEXT,               -- optional, e.g. 'sha256:<hex>'
    category             TEXT    NOT NULL CHECK (category IN (
                             'media','backup','system')),   -- §7.7 filters
    owner                TEXT    NOT NULL,   -- application/library ownership
    last_verified        TEXT    NOT NULL,   -- last scan that verified the row
    created_at           TEXT    NOT NULL,
    updated_at           TEXT    NOT NULL,
    UNIQUE (volume_key, path)
);

CREATE TABLE audit_events (   -- same style as the other storage registries
    id INTEGER PRIMARY KEY, occurred_at TEXT NOT NULL, actor TEXT NOT NULL,
    category TEXT NOT NULL, volume_key TEXT, event TEXT NOT NULL,
    details TEXT NOT NULL   -- JSON
);
```

Drive names, friendly names, mount points and partition identity are NOT
stored here — the control-plane resolves them by `volume_key` through the
volume registry at read time (single source of truth; no duplicated
identity state).

### `FileRecord` (immutable, JSON-serializable via `to_dict()`)

Exactly the §7.6 display fields plus identity evidence: `volume_key`,
`fs_uuid_seen_at_scan` (REQUIRED — a scan that could not observe the
filesystem UUID carries no identity evidence and is refused, same
philosophy as the discovery `mount_observed` rule), `path` (absolute POSIX;
backslash, relative and `..` refused, fail closed), `size_bytes` (int ≥ 0),
`mtime` (tz-aware ISO-8601), `content_hash` (optional opaque checksum,
recommended `sha256:<hex>`), `category` (`media`/`backup`/`system` — the
§7.7 filters and nothing else), `owner`, `last_verified`, plus registry
bookkeeping (`file_id`, `created_at`, `updated_at`).

### Scan classification (pure function)

```python
from storage.inventory import reconcile_scan, ScanBatch, ScanEntry

report = reconcile_scan(inventory_rows, batch)   # pure: no DB, no I/O, no clock
report.counts        # {"new": n, "changed": n, "unchanged": n, "missing": n}
report.drift         # changed + missing, sorted by path (§7.6 drift list)
report.verdicts      # per-file verdicts, sorted by path
report.hash_compared / report.hash_unverified
```

Given the current inventory rows for one volume and the fresh scan batch
for the SAME volume, every file is classified:

| Verdict | Meaning | Drift? |
|---|---|---|
| `new` | in the scan listing, not in the inventory | no |
| `changed` | size, mtime or (when both sides carry one) content hash differ | **yes** (changed outside the application) |
| `unchanged` | all comparable observations equal | no |
| `missing` | in the inventory, not in the scan listing | **yes** (orphaned/missing, §7.7) |

Change detection is size-vs-hash aware: a size/mtime-equal file with a
different content hash is `changed` (`content_hash_mismatch`) — hash
catches what size and mtime cannot see. When either side lacks a hash, the
size+mtime verdict stands and the pair is counted in `hash_unverified`
(transparent, never guessed).

Fail-closed rules: rows and batch must name the same `volume_key`; every
row's `fs_uuid_seen_at_scan` must match the batch's (normalized comparison
via the identity module) — contradictory identity evidence is never
silently reconciled; duplicate paths (in the listing or the rows) are
refused.

### `FileInventory` — upsert, lookup, removal, audit

```python
from storage.inventory import FileInventory

inventory = FileInventory("path/to/file-inventory.sqlite3")   # dedicated DB

report = inventory.apply_scan(batch, actor="scan-job")  # upsert + reconcile
inventory.locate("/srv/media/x.mkv", expectation)       # §7.6 verified answer
inventory.find(volume_key, path)                        # raw row (browsing)
inventory.list_by_volume(volume_key)                    # §7.7 per-volume view
inventory.remove(volume_key, path, actor="admin")       # one bookkeeping row
inventory.remove_volume(volume_key, actor="admin")      # bulk housekeeping
inventory.events(volume_key=..., category="inventory")  # audit trail
```

* `apply_scan()` classifies inside one `BEGIN IMMEDIATE` transaction and
  applies the verdicts: `new` → insert; `changed` → update;
  `unchanged` → refresh `last_verified` only; `missing` → **row left in
  place** (a scan never deletes — drift evidence stays visible for §7.7
  until an explicit removal). Returns the `ScanReconciliation`. One bulk
  audit event `inventory_scan_applied` records counts and the drift list
  (capped at `DRIFT_AUDIT_CAP` = 100 entries with an explicit
  `drift_truncated` flag — event-size hygiene, never a silent omission).
* `remove()`/`remove_volume()` delete INVENTORY BOOKKEEPING only (a file
  or volume that no longer exists, or a stale claim after reconciliation)
  — audited with snapshots (`file_removed`, `inventory_volume_removed`).
  They are not a data-deletion capability.
* `actor` is required and validated for every mutating call; reads are not
  audited (polling stays out of the audit trail).

### `locate()` — the §7.6 identity rule and the §8 gate

```python
expectation = VolumeExpectation(volume_key, fs_uuid)  # from the registry
result = inventory.locate(path, expectation)
result.kind        # ok | not_found | identity_mismatch | identity_unknown
result.record      # the FileRecord (kind == ok)
result.contenders  # claiming identities (mismatch diagnostics)
result.to_dict()   # JSON-serializable (API/UI contract)
```

`locate()` answers the file-to-drive question ONLY after the
expected-identity verification passes: the claiming row's `volume_key`
must equal the expected key AND its `fs_uuid_seen_at_scan` must match the
expected filesystem UUID (normalized — case/separator variants of one
token verify equal). Outcomes:

| Kind | Meaning |
|---|---|
| `ok` | single claimant, identity verified → `record` + `volume_key` |
| `not_found` | no inventory row for the path |
| `identity_mismatch` | path claimed by a different volume than expected; or the observed fs UUID differs from the expected one (disk swapped/recreated); or the path is **contested** (claimed by 2+ distinct volume identities — the DEVELOPMENT_PLAN §8 same-path/different-volume case). `contenders` names every claimant; the lookup NEVER guesses |
| `identity_unknown` | the expectation carries no fs UUID, so the scan evidence cannot be verified — refused (fail closed) |

A contested path stays mismatched until the stale claimant's rows are
removed explicitly (`remove_volume`) — the detection is sticky, the
remediation is explicit. The API layer obtains the expectation from the
volume registry (`expected_identity_for()` + state) so the inventory never
decides alone what "should" be mounted.

### Contract for the control-plane API/UI (deferred §7.7 explorer endpoints)

1. **File-to-drive lookup:** resolve the path's expected volume from the
   registry, then `locate(path, expectation)`; serve `result.to_dict()`.
   Only `kind == "ok"` names a physical volume; every other kind maps to
   the §7.7 "reconciliation status"/conflict UI — never to a guessed
   answer. The physical-drive display fields (friendly name, mount point,
   fs UUID) come from the volume registry via `volume_key`.
2. **Folder tree / search / filters:** browse with
   `list_by_volume(volume_key)` (+ `find()` for one row); filter by
   `category` (`media`/`backup`/`system`), owner and path prefix
   (client-side or SQL at the API layer — the model keeps one sorted
   accessor by design).
3. **Reconciliation status / orphaned files:** persist the
   `ScanReconciliation` returned by each `apply_scan()` (or read the last
   `inventory_scan_applied` audit event) and render `counts` + `drift`;
   `missing` entries are the §7.7 orphaned/missing view. `last_verified`
   staleness per row comes from `list_by_volume()`.
4. **Ingestion:** the API accepts scan batches as DATA (validated
   `ScanBatch`), never walks the filesystem; the walker that produces
   batches is a separate Pi-gated host service (R1 boundary; identity
   evidence `fs_uuid_seen_at_scan` is mandatory per batch).
5. **Audit:** render `inventory` audit events (initialization, scans,
   removals) with the same filter UI as the other registries'
   (`category`, `volume_key`, limit).

---

## 12. Adapter contract

```python
class CommandRunner(ABC):
    def run(self, argv: Sequence[str], *, timeout_s: float = 10.0) -> CommandResult: ...
```

* `LinuxCommandRunner` allowlist: `lsblk`, `blkid`, `findmnt`, `lsof` — bare
  names only (absolute paths rejected). All other binaries (including every
  mutating tool) raise `CommandNotAllowed` before any process is spawned.
* **SPR2-A2-01 allowlist extension (security-relevant, tested):** `lsof` was
  added as the one read-only open-file probe needed by the eject dependency
  scan (§9). `lsof` is Linux-only; off-Linux or a missing binary surfaces as
  `CommandUnavailable`, which degrades the probe to unknown status and
  fail-closed BLOCKS eject (§9) — it can never widen what the package may
  change. No mutating tool was added; `umount`, `eject`, `mkfs`, `dd`, …
  remain rejected (allowlist tests pin the exact set).
* Missing binaries/platforms raise `CommandUnavailable`; timeouts raise
  `CommandFailed`. Callers treat every non-`CommandResult` outcome as
  "cannot verify" and fail closed.
* Tests inject a fake executor (`LinuxCommandRunner(executor=...)`); no unit test
  spawns a real process or touches a real device.

---

## 13. Tests

```bash
# from the repository root
python -m unittest discover -s tests/storage -v
```

* 377 unit tests, fixtures only (string fixtures shaped like real `lsblk`/`blkid`/
  `findmnt`/`lsof` output; no real devices, no real disks). Includes the SPR1-A2-02
  regression tests for review findings F1–F7 (class `RemediationRegressions` and
  the F7/F3 parser tests), the SPR1-A2-03 regression tests for re-review
  findings N1/N2 (class `ReReviewRegressions`), the SPR2-A2-01 suites
  (`test_dependencies.py`, `test_eject.py`, `test_migration.py`, plus the lsof
  allowlist tests in `test_adapter.py`), the SPR2-A2-03 backlog-quirk
  regressions (`BacklogQuirkRegressions`, red-first) and the SPR2-A2-03
  inventory suite (`test_inventory.py`).
* Test databases (volume registry + dependency registry + file inventory) are
  created under `tmp/spr1-a2-01-tests/`, `tmp/spr2-a2-01-tests/` and
  `tmp/spr2-a2-03-tests/` (gitignored, `*.sqlite3`/`*.db` excluded) or the OS
  temp dir, and are deleted in `tearDown`
  (explicitly closed connections; a cleanup failure raises rather than being
  silently swallowed — finding F4).
* Suite must pass under **both** dev runtimes (system Python 3.14.6 and the DSH
  bundled Python 3.12.14). API surface is ≤ 3.11 per ADR-0001 (the Pi's expected
  3.13 interpreter is unverified — SPR0 finding §8.3).
* Real-device behavior (mount, USB disconnect, boot with/without drive, the
  actual unmount) is **target validation, pending** — Pi-gated, never
  substituted by dev-host results. Pi target-validation checklist items from
  this task: **lsof privilege behavior** (root vs `hidepid` visibility;
  empty-stderr expectation on healthy systems — F-2) and lsof's real
  exit-code/stderr semantics on Debian 13.

## 14. Out of scope for this task (explicitly)

* No format/partition/erase helpers; **no umount/eject execution, no flush, no
  copy, no source deletion** — the coordinator and preflight return DATA
  objects (`EjectAuthorization`, `SourceDeletionAction`) that future, separately
  gated host services execute (R3 remains human-only; none implemented here).
* No HTTP API, no UI, no mount orchestration (Phase 5/6 tasks consume these contracts).
* No filesystem-level quota enforcement; no filesystem-walking indexer and
  no live migration/copy engine (§7.6/§7.7/§7.10 execution — later tasks). The
  inventory MODEL ships (SPR2-A2-03: schema, scan-batch upsert, reconciliation,
  verified `locate()`), but the walker that produces scan listings and the
  indexer service that schedules scans are Pi-gated host-service pieces; the
  preflight plan and the manifest contract here are their inputs.
* No volume-registry schema change: the dependency registry lives in its own
  dedicated database (`dependency-schema` v1), and the volume-registry v1
  schema stays frozen (SPR1-A2-01 N2 rule).
