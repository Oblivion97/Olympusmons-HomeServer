"""SQLite volume registry, schema v1 (ARCHITECTURE §7.2–7.4, §7.9; brief
SPR1-A2-01 criterion 3).

Schema v1 (see ``storage/README.md`` for the documented contract):

* ``volumes``      — one row per stable volume identity; ``volume_key`` is the
  stable key (filesystem UUID primary, then partition UUID, then serial/WWN).
  ``device_hint`` is a runtime ``/dev/...`` name kept for operator display
  ONLY — it is never an identity and may be stale by design.
* ``allocations``  — Media/Backup budget rows per volume (bytes, integers).
  The sum-of-budgets invariant ``sum(budgets) + reserve <= capacity`` is
  enforced by this module before every write (fail closed).
* ``audit_events`` — one row per state change, allocation change, discovery
  sighting and explicit event; JSON details, UTC timestamps.
* ``schema_version`` — exactly one row; v1.

Volume state machine (states: unregistered → pending → registered →
unavailable → eject_pending)::

    unregistered --request_registration--> pending
    pending      --approve--> registered
    pending      --reject--> unregistered
    registered   --mark_unavailable--> unavailable        (drive missing/mismatched)
    unavailable  --mark_reavailable--> registered         (identity re-verified)
    registered   --request_eject--> eject_pending         (Phase 6 workflow)
    eject_pending--cancel_eject--> registered
    eject_pending--mark_unavailable--> unavailable        (removed after eject request)
    eject_pending--complete_eject_deregister--> unregistered (clean unmount done)

Any other combination raises :class:`IllegalTransition` (fail closed).
Registration of the root filesystem (a volume currently mounted at ``/``) is
refused: the root filesystem is system storage, never managed bulk storage.
"""

from __future__ import annotations

import functools
import json
import posixpath
import sqlite3
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Iterator, List, Optional

from .allocation import (
    AllocationSummary,
    CapacityViolation,
    build_summary,
    validate_allocation,
)
from .discovery import DiscoveredVolume
from .identity import VolumeIdentity

__all__ = [
    "IllegalTransition",
    "RegistryError",
    "SCHEMA_VERSION",
    "SchemaError",
    "StorageRegistry",
    "UnknownVolume",
    "ValidationError",
    "VOLUME_STATES",
    "VolumeRecord",
]

SCHEMA_VERSION = 1

#: How long a writer waits for a competing writer's lock before failing
#: (milliseconds).  Part of the F1 fix: concurrent writers serialize on the
#: write lock instead of failing immediately.
BUSY_TIMEOUT_MS = 5000

VOLUME_STATES = ("unregistered", "pending", "registered", "unavailable", "eject_pending")

#: Tables owned by the registry schema (used to detect foreign databases
#: without touching them — finding F2).
_OWN_TABLES = frozenset({"volumes", "allocations", "audit_events", "schema_version"})

TRANSITIONS = {
    ("unregistered", "request_registration"): "pending",
    ("pending", "approve"): "registered",
    ("pending", "reject"): "unregistered",
    ("registered", "mark_unavailable"): "unavailable",
    ("unavailable", "mark_reavailable"): "registered",
    ("registered", "request_eject"): "eject_pending",
    ("eject_pending", "cancel_eject"): "registered",
    ("eject_pending", "mark_unavailable"): "unavailable",
    ("eject_pending", "complete_eject_deregister"): "unregistered",
}

SCHEMA_DDL = """
CREATE TABLE IF NOT EXISTS schema_version (
    version    INTEGER NOT NULL PRIMARY KEY CHECK (version = 1),
    applied_at TEXT    NOT NULL
);

CREATE TABLE IF NOT EXISTS volumes (
    id             INTEGER PRIMARY KEY,
    volume_key     TEXT    NOT NULL UNIQUE,
    fs_uuid        TEXT    UNIQUE,
    partition_uuid TEXT,
    serial         TEXT,
    wwn            TEXT,
    fstype         TEXT,
    label          TEXT,
    friendly_name  TEXT,
    mount_point    TEXT,
    capacity_bytes INTEGER,
    reserved_bytes INTEGER NOT NULL DEFAULT 0,
    state          TEXT    NOT NULL
                   CHECK (state IN ('unregistered','pending','registered',
                                    'unavailable','eject_pending')),
    device_hint    TEXT,
    created_at     TEXT    NOT NULL,
    updated_at     TEXT    NOT NULL,
    last_seen_at   TEXT
);

CREATE INDEX IF NOT EXISTS idx_volumes_mount_point ON volumes(mount_point);
CREATE INDEX IF NOT EXISTS idx_volumes_fs_uuid     ON volumes(fs_uuid);

CREATE TABLE IF NOT EXISTS allocations (
    id          INTEGER PRIMARY KEY,
    volume_id   INTEGER NOT NULL REFERENCES volumes(id) ON DELETE CASCADE,
    domain      TEXT    NOT NULL CHECK (domain IN ('media','backup')),
    budget_bytes INTEGER NOT NULL CHECK (budget_bytes >= 0),
    created_at  TEXT    NOT NULL,
    updated_at  TEXT    NOT NULL,
    UNIQUE (volume_id, domain)
);

CREATE INDEX IF NOT EXISTS idx_allocations_volume ON allocations(volume_id);

CREATE TABLE IF NOT EXISTS audit_events (
    id         INTEGER PRIMARY KEY,
    occurred_at TEXT   NOT NULL,
    actor      TEXT    NOT NULL,
    category   TEXT    NOT NULL,
    volume_id  INTEGER REFERENCES volumes(id) ON DELETE SET NULL,
    event      TEXT    NOT NULL,
    details    TEXT    NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_audit_volume  ON audit_events(volume_id, occurred_at);
CREATE INDEX IF NOT EXISTS idx_audit_category ON audit_events(category, occurred_at);
"""


class RegistryError(Exception):
    """Base class for registry failures."""


class SchemaError(RegistryError):
    """The database schema version is unexpected (refuse to touch it)."""


class UnknownVolume(RegistryError):
    """No volume with the given key is registered."""


class IllegalTransition(RegistryError):
    """The requested state transition is not allowed (fail closed)."""


class ValidationError(RegistryError):
    """Input validation failed (fail closed)."""


@dataclass(frozen=True)
class VolumeRecord:
    """Immutable snapshot of one registry volume row."""

    id: int
    volume_key: str
    fs_uuid: Optional[str]
    partition_uuid: Optional[str]
    serial: Optional[str]
    wwn: Optional[str]
    fstype: Optional[str]
    label: Optional[str]
    friendly_name: Optional[str]
    mount_point: Optional[str]
    capacity_bytes: Optional[int]
    reserved_bytes: int
    state: str
    device_hint: Optional[str]
    created_at: str
    updated_at: str
    last_seen_at: Optional[str]

    def identity_fields(self) -> dict:
        """The identity-relevant columns (never the device hint)."""
        return {
            "fs_uuid": self.fs_uuid,
            "partition_uuid": self.partition_uuid,
            "serial": self.serial,
            "wwn": self.wwn,
        }


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _normalize_mount_point(mount_point: Optional[str]) -> Optional[str]:
    if mount_point is None:
        return None
    if not isinstance(mount_point, str) or not mount_point.strip():
        raise ValidationError("mount_point must be a non-empty string")
    normalized = posixpath.normpath(mount_point.strip())
    if not normalized.startswith("/"):
        raise ValidationError(f"mount_point must be an absolute POSIX path: {mount_point!r}")
    if normalized == "/":
        raise ValidationError("mount_point '/' is the root filesystem; it is not registrable")
    return normalized


#: The v1 DDL split into individually executable statements.  Recovery runs
#: these one by one inside a single transaction (finding N1: DDL recovery must
#: be atomic and any ``sqlite3.Error`` must surface as :class:`SchemaError`).
SCHEMA_STATEMENTS = tuple(
    statement.strip() for statement in SCHEMA_DDL.split(";") if statement.strip()
)


def _table_columns(conn: sqlite3.Connection, table: str) -> frozenset:
    """Column-name set of one table (``table`` comes from internal constants)."""
    return frozenset(
        str(row[1]) for row in conn.execute(f"PRAGMA table_info({table})")
    )


@functools.lru_cache(maxsize=1)
def _expected_registry_shapes() -> dict:
    """Authoritative column sets for the registry's own tables.

    Derived by applying the v1 DDL to an in-memory database, so the shape
    expectations can never drift from the DDL itself (finding N1(a): a table
    whose NAME collides with a registry table must be shape-verified before
    any recovery DDL runs).
    """
    conn = sqlite3.connect(":memory:")
    try:
        conn.executescript(SCHEMA_DDL)
        return {
            table: _table_columns(conn, table) for table in sorted(_OWN_TABLES)
        }
    finally:
        conn.close()


def _user_tables(conn: sqlite3.Connection) -> set:
    """User-visible table names (engine-internal ``sqlite_*`` excluded)."""
    return {
        str(row[0])
        for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
        if not str(row[0]).startswith("sqlite_")
    }


class StorageRegistry:
    """SQLite-backed volume registry (schema v1).

    Concurrency: one short-lived connection per operation (safe for later use
    from a host service); SQLite file locking serializes writers.  All SQL is
    parameterized.  The schema is created on first use and version-checked on
    every construction — an unexpected version raises :class:`SchemaError`
    instead of silently migrating (schema migrations are a serialized shared
    surface per AGENT_SYSTEM §8).
    """

    SCHEMA_VERSION = SCHEMA_VERSION

    def __init__(self, db_path) -> None:
        self._db_path = str(db_path)
        self._initialize()

    # ------------------------------------------------------------------ core

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        """Short-lived autocommit connection for single-statement reads."""
        conn = sqlite3.connect(self._db_path, isolation_level=None)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute(f"PRAGMA busy_timeout = {BUSY_TIMEOUT_MS}")
        try:
            yield conn
        finally:
            conn.close()

    @contextmanager
    def _write_tx(self) -> Iterator[sqlite3.Connection]:
        """One serialized write transaction (``BEGIN IMMEDIATE`` → work →
        ``COMMIT``; rollback on any error).

        Finding F1: every mutation validates its invariant with reads taken
        *inside* this transaction.  ``BEGIN IMMEDIATE`` takes the write lock
        up front, so concurrent writers serialize before they can observe
        state — a sum-of-budgets violation can never be committed, and the
        summary returned to the caller is built from the same transaction's
        post-write state (finding F6).
        """
        conn = sqlite3.connect(self._db_path, isolation_level=None)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute(f"PRAGMA busy_timeout = {BUSY_TIMEOUT_MS}")
        conn.execute("BEGIN IMMEDIATE")
        try:
            yield conn
            conn.execute("COMMIT")
        except BaseException:
            try:
                conn.execute("ROLLBACK")
            except sqlite3.Error:
                pass
            raise
        finally:
            conn.close()

    @contextmanager
    def _read_tx(self) -> Iterator[sqlite3.Connection]:
        """Consistent-snapshot read transaction (``BEGIN DEFERRED``) for
        multi-statement reads so torn reads across commits are impossible."""
        conn = sqlite3.connect(self._db_path, isolation_level=None)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute(f"PRAGMA busy_timeout = {BUSY_TIMEOUT_MS}")
        conn.execute("BEGIN DEFERRED")
        try:
            yield conn
            conn.execute("COMMIT")
        except BaseException:
            try:
                conn.execute("ROLLBACK")
            except sqlite3.Error:
                pass
            raise
        finally:
            conn.close()

    def _initialize(self) -> None:
        """Create/stamp schema v1, refusing to touch foreign databases.

        Registry-open contract (findings F2/N1/N2): every refusal raises
        :class:`SchemaError` (a :class:`RegistryError`) with **zero writes** —
        the database is left byte-identical and repeated opens stay stable:

        * a database stamped with a different version;
        * a database containing non-registry tables (registry databases are
          dedicated — checked with or without a v1 stamp, finding N2);
        * a database whose registry-named tables do not match the v1 column
          sets (a name collision with foreign data is never adopted — the
          shape is verified before any DDL, finding N1(a));
        * a file that is not a readable SQLite database.

        Only an empty database — or an interrupted v1 init whose existing
        tables all match the v1 shapes — receives the recovery DDL, which runs
        atomically inside one transaction (finding N1(b)/(c): any
        ``sqlite3.Error`` during recovery becomes :class:`SchemaError` and the
        transaction is rolled back, so no repeat-write loop can persist
        partial schema state, finding N1(d)).
        """
        conn = sqlite3.connect(self._db_path, isolation_level=None)
        try:
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA foreign_keys = ON")
            conn.execute(f"PRAGMA busy_timeout = {BUSY_TIMEOUT_MS}")
            try:
                row = conn.execute(
                    "SELECT version, applied_at FROM schema_version LIMIT 1"
                ).fetchone()
            except sqlite3.OperationalError as exc:
                if "no such table" in str(exc).lower():
                    row = None  # no schema_version table: probe the file below
                else:
                    raise SchemaError(
                        f"cannot read schema_version (refusing to touch this database): {exc}"
                    ) from exc
            except sqlite3.DatabaseError as exc:
                raise SchemaError(
                    f"not a readable SQLite database (refusing to touch it): {exc}"
                ) from exc
            tables = _user_tables(conn)
            foreign = tables - _OWN_TABLES
            if foreign:
                raise SchemaError(
                    f"database contains non-registry tables {sorted(foreign)}; registry "
                    "databases are dedicated — refusing to touch it (it is not an "
                    "Olympus Mons registry)"
                )
            expected_shapes = _expected_registry_shapes()
            for table in sorted(tables & _OWN_TABLES):
                actual = _table_columns(conn, table)
                if actual != expected_shapes[table]:
                    raise SchemaError(
                        f"table {table!r} exists with a non-registry shape "
                        f"(columns {sorted(actual)}); refusing to touch this database "
                        "(it is not an Olympus Mons registry)"
                    )
            if row is not None:
                version = int(row["version"])
                if version != SCHEMA_VERSION:
                    raise SchemaError(
                        f"registry schema version is {version}, expected {SCHEMA_VERSION}; "
                        "refusing to touch this database (migrations are a serialized "
                        "surface)"
                    )
            # Fresh database, interrupted v1 init, or complete v1 schema:
            # complete the init idempotently (atomic; no-op when complete).
            self._run_recovery_ddl(conn)
        finally:
            conn.close()

    def _run_recovery_ddl(self, conn: sqlite3.Connection) -> None:
        """Run the idempotent v1 DDL atomically inside one transaction.

        Findings N1(b)/(c)/(d): the statements execute inside
        ``BEGIN IMMEDIATE`` … ``COMMIT`` with rollback on any failure, so a
        failed recovery leaves the database byte-identical (no empty
        ``schema_version`` table, no partial schema — hence no repeat-write
        loop on subsequent opens), and any ``sqlite3.Error`` is re-raised as
        :class:`SchemaError`, the documented refusal type.
        """
        try:
            conn.execute("BEGIN IMMEDIATE")
            try:
                for statement in SCHEMA_STATEMENTS:
                    conn.execute(statement)
                conn.execute(
                    "INSERT OR IGNORE INTO schema_version (version, applied_at) "
                    "VALUES (?, ?)",
                    (SCHEMA_VERSION, _now_iso()),
                )
                conn.execute("COMMIT")
            except BaseException:
                try:
                    conn.execute("ROLLBACK")
                except sqlite3.Error:
                    pass
                raise
        except sqlite3.Error as exc:
            raise SchemaError(
                f"registry schema v1 recovery failed; database left unchanged: {exc}"
            ) from exc

    # ------------------------------------------------------------- recording

    def record_discovery(
        self,
        discovered: DiscoveredVolume,
        actor: str,
        note: Optional[str] = None,
    ) -> tuple:
        """Record one discovered volume candidate.

        * stable key present and unseen → insert ``unregistered`` row
          (classification ``new``); audit event ``volume_discovered``.
        * stable key already present → update ``last_seen_at``/runtime hint,
          audit ``volume_seen_again``; no new row (idempotent).
        * no stable identity (``unknown``), mounts at ``/``, or mount state
          unobservable (finding F3: e.g. the ``blkid`` fallback cannot observe
          mounts, so the volume cannot be proven NOT to be the root
          filesystem) → refuse.

        Returns ``(VolumeRecord, created_bool)``.
        """
        if not isinstance(discovered, DiscoveredVolume):
            raise ValidationError("record_discovery expects a DiscoveredVolume")
        key = discovered.stable_key
        if key is None:
            raise ValidationError(
                "volume has no stable identity (classification 'unknown'); "
                "it cannot be recorded — stable identifier required"
            )
        if discovered.mounts_root:
            raise ValidationError(
                "volume currently mounts at '/'; the root filesystem is system storage "
                "and is not registrable as a managed volume"
            )
        if not discovered.mount_observed:
            raise ValidationError(
                "mount state is unobservable for this volume (e.g. blkid fallback scan); "
                "it cannot be proven NOT to be the root filesystem, so it must not be "
                "recorded or registered (finding F3; re-scan with lsblk to register)"
            )
        now = _now_iso()
        ident = discovered.identity
        with self._write_tx() as conn:
            row = conn.execute(
                "SELECT id, created_at FROM volumes WHERE volume_key = ?", (key,)
            ).fetchone()
            if row is not None:
                conn.execute(
                    """
                    UPDATE volumes
                       SET last_seen_at = ?, updated_at = ?, device_hint = ?,
                           fstype = COALESCE(?, fstype),
                           label  = COALESCE(?, label)
                     WHERE id = ?
                    """,
                    (now, now, discovered.device_path, discovered.fstype,
                     discovered.label, row["id"]),
                )
                self._record_event(
                    conn,
                    actor=actor,
                    category="discovery",
                    event="volume_seen_again",
                    volume_id=int(row["id"]),
                    details={"volume_key": key, "note": note or "", "source": discovered.source},
                )
                record = self._get_by_id(conn, int(row["id"]))
                return record, False
            if ident.fs_uuid:
                clash = conn.execute(
                    "SELECT id FROM volumes WHERE fs_uuid = ?", (ident.fs_uuid,)
                ).fetchone()
                if clash is not None:
                    raise ValidationError(
                        f"filesystem UUID {ident.fs_uuid!r} is already registered to a "
                        f"different volume (id {clash['id']}); duplicate — owner review "
                        "required before recording"
                    )
            cur = conn.execute(
                """
                INSERT INTO volumes
                       (volume_key, fs_uuid, partition_uuid, serial, wwn, fstype, label,
                        capacity_bytes, reserved_bytes, state, device_hint,
                        created_at, updated_at, last_seen_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, NULL, 0, 'unregistered', ?, ?, ?, ?)
                """,
                (
                    key,
                    ident.fs_uuid,
                    ident.partition_uuid,
                    ident.serial,
                    ident.wwn,
                    discovered.fstype,
                    discovered.label,
                    discovered.device_path,
                    now,
                    now,
                    now,
                ),
            )
            volume_id = int(cur.lastrowid)
            self._record_event(
                conn,
                actor=actor,
                category="discovery",
                event="volume_discovered",
                volume_id=volume_id,
                details={
                    "volume_key": key,
                    "identity": ident.key_fields(),
                    "device_hint": discovered.device_path,
                    "source": discovered.source,
                    "note": note or "",
                },
            )
            return self._get_by_id(conn, volume_id), True

    # -------------------------------------------------------- state machine

    def transition(
        self,
        volume_key: str,
        action: str,
        actor: str,
        note: Optional[str] = None,
        **updates,
    ) -> VolumeRecord:
        """Apply one state-machine action; raise :class:`IllegalTransition`
        for combinations outside :data:`TRANSITIONS` (fail closed)."""
        allowed_updates = {
            "friendly_name", "mount_point", "capacity_bytes", "reason",
        }
        for field_name in updates:
            if field_name not in allowed_updates:
                raise ValidationError(f"unexpected update field: {field_name!r}")
        with self._write_tx() as conn:
            row = self._require_row(conn, volume_key)
            current = row["state"]
            target = TRANSITIONS.get((current, action))
            if target is None:
                raise IllegalTransition(
                    f"illegal transition: {action!r} from state {current!r} "
                    f"(volume {volume_key!r})"
                )
            if action == "request_eject" and note is None:
                note = "eject requested (dependency scan handled by Phase 6 workflow)"
            now = _now_iso()
            sets = ["state = ?", "updated_at = ?"]
            params: List[object] = [target, now]
            if "friendly_name" in updates and updates["friendly_name"] is not None:
                sets.append("friendly_name = ?")
                params.append(str(updates["friendly_name"]))
            if "mount_point" in updates and updates["mount_point"] is not None:
                normalized = _normalize_mount_point(updates["mount_point"])
                sets.append("mount_point = ?")
                params.append(normalized)
            if "capacity_bytes" in updates and updates["capacity_bytes"] is not None:
                capacity = self._checked_capacity(updates["capacity_bytes"])
                budgets = self._budgets_for(conn, int(row["id"]))
                validate_allocation(capacity, int(row["reserved_bytes"]), budgets)
                sets.append("capacity_bytes = ?")
                params.append(capacity)
            params.append(int(row["id"]))
            conn.execute(f"UPDATE volumes SET {', '.join(sets)} WHERE id = ?", params)
            self._record_event(
                conn,
                actor=actor,
                category="lifecycle",
                event=f"{action}",
                volume_id=int(row["id"]),
                details={
                    "volume_key": volume_key,
                    "from_state": current,
                    "to_state": target,
                    "note": note or "",
                    "updates": {k: v for k, v in updates.items() if v is not None},
                },
            )
            return self._get_by_id(conn, int(row["id"]))

    def get_state(self, volume_key: str) -> str:
        return self.get(volume_key).state

    # ------------------------------------------------------------ allocation

    def set_allocation(
        self,
        volume_key: str,
        domain: str,
        budget_bytes: int,
        actor: str,
        note: Optional[str] = None,
    ) -> AllocationSummary:
        """Set one domain budget enforcing sum-of-budgets ≤ usable − reserve.

        Allowed only for volumes in state ``registered`` with known capacity.

        Returns the **post-commit** :class:`AllocationSummary` built from the
        same write transaction (finding F6): it reflects exactly the state
        persisted by this call and equals a fresh authoritative read.  If the
        write is refused, nothing is persisted and no summary is returned.
        """
        with self._write_tx() as conn:
            row = self._require_row(conn, volume_key)
            if row["state"] != "registered":
                raise ValidationError(
                    f"allocations can only be changed on registered volumes "
                    f"(state is {row['state']!r})"
                )
            volume_id = int(row["id"])
            budgets = self._budgets_for(conn, volume_id)
            budgets[domain] = budget_bytes
            validate_allocation(row["capacity_bytes"], int(row["reserved_bytes"]), budgets)
            now = _now_iso()
            conn.execute(
                """
                INSERT INTO allocations (volume_id, domain, budget_bytes, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(volume_id, domain)
                DO UPDATE SET budget_bytes = excluded.budget_bytes,
                              updated_at = excluded.updated_at
                """,
                (volume_id, domain, int(budget_bytes), now, now),
            )
            self._record_event(
                conn,
                actor=actor,
                category="allocation",
                event="allocation_set",
                volume_id=volume_id,
                details={
                    "volume_key": volume_key,
                    "domain": domain,
                    "budget_bytes": int(budget_bytes),
                    "note": note or "",
                },
            )
            return self._summary_from_conn(conn, volume_id)

    def set_reserve(
        self,
        volume_key: str,
        reserved_bytes: int,
        actor: str,
        note: Optional[str] = None,
    ) -> AllocationSummary:
        """Set the reserved operational headroom (counts against the budget ceiling).

        Returns the post-commit :class:`AllocationSummary` (finding F6)."""
        with self._write_tx() as conn:
            row = self._require_row(conn, volume_key)
            if row["state"] != "registered":
                raise ValidationError(
                    f"reserve can only be changed on registered volumes "
                    f"(state is {row['state']!r})"
                )
            volume_id = int(row["id"])
            budgets = self._budgets_for(conn, volume_id)
            validate_allocation(row["capacity_bytes"], int(reserved_bytes), budgets)
            now = _now_iso()
            conn.execute(
                "UPDATE volumes SET reserved_bytes = ?, updated_at = ? WHERE id = ?",
                (int(reserved_bytes), now, volume_id),
            )
            self._record_event(
                conn,
                actor=actor,
                category="allocation",
                event="reserve_set",
                volume_id=volume_id,
                details={
                    "volume_key": volume_key,
                    "reserved_bytes": int(reserved_bytes),
                    "note": note or "",
                },
            )
            return self._summary_from_conn(conn, volume_id)

    def set_capacity(
        self,
        volume_key: str,
        capacity_bytes: int,
        actor: str,
        note: Optional[str] = None,
    ) -> VolumeRecord:
        """Record a corrected capacity; refuses values that would violate the
        existing budgets + reserve (reduce budgets first)."""
        with self._write_tx() as conn:
            row = self._require_row(conn, volume_key)
            volume_id = int(row["id"])
            capacity = self._checked_capacity(capacity_bytes)
            budgets = self._budgets_for(conn, volume_id)
            validate_allocation(capacity, int(row["reserved_bytes"]), budgets)
            now = _now_iso()
            conn.execute(
                "UPDATE volumes SET capacity_bytes = ?, updated_at = ? WHERE id = ?",
                (capacity, now, volume_id),
            )
            self._record_event(
                conn,
                actor=actor,
                category="allocation",
                event="capacity_recorded",
                volume_id=volume_id,
                details={"volume_key": volume_key, "capacity_bytes": capacity,
                         "note": note or ""},
            )
            return self._get_by_id(conn, volume_id)

    def get_allocations(self, volume_key: str) -> dict:
        with self._connect() as conn:
            row = self._require_row(conn, volume_key)
            return self._budgets_for(conn, int(row["id"]))

    def allocation_summary(self, volume_key: str) -> AllocationSummary:
        """Authoritative allocation snapshot for one volume.

        Read inside a deferred transaction so a concurrent write cannot produce
        a torn (capacity/budget) combination.  Raises :class:`CapacityViolation`
        if the *persisted* data itself violates the invariant — which can only
        happen for databases written outside the API (legacy/direct SQL).  In
        that case the corruption is surfaced loudly, never hidden, and a
        corrective write that restores the invariant is accepted (findings
        F1/F6).

        Quirk fix (SPR2-A2-03, SPR2-A8-01 backlog): a NULL persisted capacity
        used to surface as ``TypeError`` (``int(None)`` inside the summary
        build).  It now raises :class:`CapacityViolation` — never
        ``TypeError`` — with a label consistent with the
        ``target_allocation_inconsistent`` corruption semantics (F-5,
        SPR2-A8-01): persisted allocations require known capacity, so a NULL
        persisted capacity cannot back allocation state."""
        with self._read_tx() as conn:
            row = self._require_row(conn, volume_key)
            budgets = self._budgets_for(conn, int(row["id"]))
            capacity = row["capacity_bytes"]
            if capacity is None:
                if budgets:
                    raise CapacityViolation(
                        f"volume {volume_key!r} has {len(budgets)} persisted "
                        "allocation row(s) with NULL persisted capacity: "
                        "persisted allocations require known capacity, so the "
                        "stored data violates the registry invariant (possible "
                        "corruption; refusing, fail closed — same semantics as "
                        "the target_allocation_inconsistent label)"
                    )
                raise CapacityViolation(
                    f"volume {volume_key!r} has NULL persisted capacity "
                    "(unknown); an allocation summary requires known capacity "
                    "— refusing, fail closed"
                )
            return build_summary(
                int(capacity),
                int(row["reserved_bytes"]),
                budgets,
            )

    # ------------------------------------------------------------ lookup/API

    def get(self, volume_key: str) -> VolumeRecord:
        with self._connect() as conn:
            return self._get_by_key(conn, volume_key)

    def find_by_key(self, volume_key: str) -> Optional[VolumeRecord]:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM volumes WHERE volume_key = ?", (volume_key,)
            ).fetchone()
            return self._to_record(row) if row is not None else None

    def find_by_mount(self, mount_point: str) -> Optional[VolumeRecord]:
        """Registered volume whose expected mount point equals ``mount_point``."""
        normalized = _normalize_mount_point(mount_point)
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM volumes WHERE mount_point = ?", (normalized,)
            ).fetchone()
            return self._to_record(row) if row is not None else None

    def expected_identity_for(self, mount_point: str) -> VolumeIdentity:
        """The identity expected at ``mount_point`` (consumed by the mount guard)."""
        record = self.find_by_mount(mount_point)
        if record is None:
            raise UnknownVolume(f"no registered volume expects mount point {mount_point!r}")
        return VolumeIdentity(
            fs_uuid=record.fs_uuid,
            partition_uuid=record.partition_uuid,
            serial=record.serial,
            wwn=record.wwn,
            fstype=record.fstype,
            label=record.label,
        )

    def list_volumes(self, state: Optional[str] = None) -> List[VolumeRecord]:
        if state is not None and state not in VOLUME_STATES:
            raise ValidationError(f"unknown volume state: {state!r}")
        with self._connect() as conn:
            if state is None:
                rows = conn.execute("SELECT * FROM volumes ORDER BY id").fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM volumes WHERE state = ? ORDER BY id", (state,)
                ).fetchall()
            return [self._to_record(row) for row in rows]

    # ------------------------------------------------------------------ audit

    def record_event(
        self,
        actor: str,
        category: str,
        event: str,
        volume_id: Optional[int] = None,
        details: Optional[dict] = None,
    ) -> int:
        with self._write_tx() as conn:
            return self._record_event(
                conn,
                actor=actor,
                category=category,
                event=event,
                volume_id=volume_id,
                details=details or {},
            )

    def events(
        self,
        volume_id: Optional[int] = None,
        category: Optional[str] = None,
        limit: int = 100,
    ) -> List[dict]:
        if limit < 1:
            raise ValidationError("limit must be >= 1")
        query = "SELECT * FROM audit_events"
        clauses: List[str] = []
        params: List[object] = []
        if volume_id is not None:
            clauses.append("volume_id = ?")
            params.append(int(volume_id))
        if category is not None:
            clauses.append("category = ?")
            params.append(category)
        if clauses:
            query += " WHERE " + " AND ".join(clauses)
        query += " ORDER BY id DESC LIMIT ?"
        params.append(int(limit))
        with self._connect() as conn:
            rows = conn.execute(query, params).fetchall()
            return [
                {
                    "id": int(row["id"]),
                    "occurred_at": row["occurred_at"],
                    "actor": row["actor"],
                    "category": row["category"],
                    "volume_id": row["volume_id"],
                    "event": row["event"],
                    "details": json.loads(row["details"]),
                }
                for row in rows
            ]

    # ------------------------------------------------------------- internals

    @staticmethod
    def _checked_capacity(capacity_bytes) -> int:
        if not isinstance(capacity_bytes, int) or isinstance(capacity_bytes, bool):
            raise ValidationError("capacity_bytes must be an integer")
        if capacity_bytes <= 0:
            raise ValidationError("capacity_bytes must be positive")
        return capacity_bytes

    def _require_row(self, conn: sqlite3.Connection, volume_key: str) -> sqlite3.Row:
        row = conn.execute(
            "SELECT * FROM volumes WHERE volume_key = ?", (volume_key,)
        ).fetchone()
        if row is None:
            raise UnknownVolume(f"no volume with key {volume_key!r}")
        return row

    def _get_by_key(self, conn: sqlite3.Connection, volume_key: str) -> VolumeRecord:
        return self._to_record(self._require_row(conn, volume_key))

    def _get_by_id(self, conn: sqlite3.Connection, volume_id: int) -> VolumeRecord:
        row = conn.execute("SELECT * FROM volumes WHERE id = ?", (volume_id,)).fetchone()
        if row is None:
            raise UnknownVolume(f"no volume with id {volume_id}")
        return self._to_record(row)

    def _budgets_for(self, conn: sqlite3.Connection, volume_id: int) -> dict:
        rows = conn.execute(
            "SELECT domain, budget_bytes FROM allocations WHERE volume_id = ?",
            (volume_id,),
        ).fetchall()
        return {row["domain"]: int(row["budget_bytes"]) for row in rows}

    def _summary_from_conn(
        self, conn: sqlite3.Connection, volume_id: int
    ) -> AllocationSummary:
        """Build the allocation summary from one connection's state.

        Used by the write transactions (findings F1/F6): the returned summary
        reflects exactly the state this transaction just wrote and committed —
        never a stale pre-commit snapshot from a second connection.
        """
        row = conn.execute(
            "SELECT capacity_bytes, reserved_bytes FROM volumes WHERE id = ?",
            (volume_id,),
        ).fetchone()
        if row is None:
            raise UnknownVolume(f"no volume with id {volume_id}")
        budgets = self._budgets_for(conn, volume_id)
        return build_summary(
            int(row["capacity_bytes"]),
            int(row["reserved_bytes"]),
            budgets,
        )

    @staticmethod
    def _record_event(
        conn: sqlite3.Connection,
        *,
        actor: str,
        category: str,
        event: str,
        volume_id: Optional[int],
        details: dict,
    ) -> int:
        if not actor or not str(actor).strip():
            raise ValidationError("actor is required for audit events")
        if not category or not str(category).strip():
            raise ValidationError("category is required for audit events")
        if not event or not str(event).strip():
            raise ValidationError("event is required for audit events")
        cur = conn.execute(
            """
            INSERT INTO audit_events (occurred_at, actor, category, volume_id, event, details)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                _now_iso(),
                str(actor),
                str(category),
                volume_id,
                str(event),
                json.dumps(details, sort_keys=True, default=str),
            ),
        )
        return int(cur.lastrowid)

    @staticmethod
    def _to_record(row: sqlite3.Row) -> VolumeRecord:
        return VolumeRecord(
            id=int(row["id"]),
            volume_key=row["volume_key"],
            fs_uuid=row["fs_uuid"],
            partition_uuid=row["partition_uuid"],
            serial=row["serial"],
            wwn=row["wwn"],
            fstype=row["fstype"],
            label=row["label"],
            friendly_name=row["friendly_name"],
            mount_point=row["mount_point"],
            capacity_bytes=row["capacity_bytes"],
            reserved_bytes=int(row["reserved_bytes"]),
            state=row["state"],
            device_hint=row["device_hint"],
            created_at=row["created_at"],
            updated_at=row["updated_at"],
            last_seen_at=row["last_seen_at"],
        )
