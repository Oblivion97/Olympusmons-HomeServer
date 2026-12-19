"""Dependency registry (ARCHITECTURE §7.9; brief SPR2-A2-01 deliverable 1).

Tracks *what depends on a volume* so the safe-eject coordinator (§7.8) can
block removal while dependencies are active or unknown.  Dependencies are
classified by the six §7.9 categories — exactly:

    active_read | active_write | stored_content | application_data |
    service_reference | system_reference

Each record carries an owner, the referenced ``volume_key``, a path on the
volume, a status (``ok`` / ``stale`` / ``unknown``), the time it was last
seen and a resolution action where applicable.

**Dedicated database (A0 decision, SPR2-A2-01).**  The dependency registry
uses its OWN SQLite database file with its own schema stamp
(``dependency-schema`` v1) and cross-references volumes by ``volume_key`` —
it NEVER touches the volume-registry database, whose v1 schema is frozen
(the dedicated-DB rule from SPR1-A2-01 finding N2; no volume-registry
migration ships in this task).  The open contract mirrors
``storage.registry``: foreign tables, foreign shapes, foreign versions and
unreadable files are refused with zero writes (fail closed).

``volume_key`` integrity across the two databases is enforced at the
coordinator boundary (``storage.eject.EjectCoordinator`` verifies the key
against the ``StorageRegistry`` before any scan); this registry deliberately
stays decoupled so the two databases keep independent lifecycles.

Deletion note: ``remove()`` deletes a *bookkeeping row* from this registry
(a dependency that no longer exists).  It is not a data-deletion capability —
no filesystem content is ever touched from this package.
"""

from __future__ import annotations

import json
import posixpath
import sqlite3
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Iterator, List, Optional, Tuple

__all__ = [
    "DEPENDENCIES_SCHEMA_VERSION",
    "DEPENDENCY_CATEGORIES",
    "DEPENDENCY_SCHEMA_STAMP",
    "DEPENDENCY_STATUSES",
    "DependencyError",
    "DependencyRecord",
    "DependencyRegistry",
    "DependencySchemaError",
    "UnknownDependency",
    "ValidationError",
]

#: How long a writer waits for a competing writer's lock (mirrors registry.py).
BUSY_TIMEOUT_MS = 5000

#: The dependency registry's own schema stamp and version (dedicated DB).
DEPENDENCY_SCHEMA_STAMP = "dependency-schema"
DEPENDENCIES_SCHEMA_VERSION = 1

#: The §7.9 dependency categories — exactly these six, in this order.
DEPENDENCY_CATEGORIES = (
    "active_read",
    "active_write",
    "stored_content",
    "application_data",
    "service_reference",
    "system_reference",
)

#: Dependency status values (brief SPR2-A2-01): ok / stale / unknown.
DEPENDENCY_STATUSES = ("ok", "stale", "unknown")

#: Tables owned by the dependency schema (foreign tables are refused — the
#: dedicated-database rule, mirroring registry.py finding N2).
_OWN_TABLES = frozenset({"dependencies", "audit_events", "schema_version"})

DEPENDENCIES_SCHEMA_DDL = """
CREATE TABLE IF NOT EXISTS schema_version (
    version    INTEGER NOT NULL PRIMARY KEY CHECK (version = 1),
    applied_at TEXT    NOT NULL
);

CREATE TABLE IF NOT EXISTS dependencies (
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

CREATE INDEX IF NOT EXISTS idx_dependencies_volume
    ON dependencies(volume_key);
CREATE UNIQUE INDEX IF NOT EXISTS idx_dependencies_natural
    ON dependencies(volume_key, category, owner, COALESCE(path, ''));

CREATE TABLE IF NOT EXISTS audit_events (
    id          INTEGER PRIMARY KEY,
    occurred_at TEXT NOT NULL,
    actor       TEXT NOT NULL,
    category    TEXT NOT NULL,
    volume_key  TEXT,
    event       TEXT NOT NULL,
    details     TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_dep_audit_volume
    ON audit_events(volume_key, occurred_at);
CREATE INDEX IF NOT EXISTS idx_dep_audit_category
    ON audit_events(category, occurred_at);
"""

#: The v1 DDL split into individually executable statements (atomic recovery,
#: mirroring registry.py finding N1).
DEPENDENCIES_SCHEMA_STATEMENTS = tuple(
    statement.strip()
    for statement in DEPENDENCIES_SCHEMA_DDL.split(";")
    if statement.strip()
)


class DependencyError(Exception):
    """Base class for dependency-registry failures."""


class DependencySchemaError(DependencyError):
    """The database is not a dedicated dependency-schema v1 database."""


class UnknownDependency(DependencyError):
    """No dependency with the given id exists."""


class ValidationError(DependencyError):
    """Input validation failed (fail closed)."""


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _require_actor(actor) -> str:
    """Validate the audit actor up front (every mutating API requires one)."""
    if not actor or not str(actor).strip():
        raise ValidationError("actor is required for audit events")
    return str(actor)


def _parse_utc_timestamp(value, field: str) -> datetime:
    """Validate a timezone-aware ISO-8601 timestamp string; return it parsed."""
    if not isinstance(value, str) or not value.strip():
        raise ValidationError(
            f"{field} must be a non-empty ISO-8601 timestamp string"
        )
    try:
        parsed = datetime.fromisoformat(value.strip())
    except ValueError as exc:
        raise ValidationError(
            f"{field} is not a valid ISO-8601 timestamp: {value!r}"
        ) from exc
    if parsed.tzinfo is None:
        raise ValidationError(f"{field} must carry a timezone offset: {value!r}")
    return parsed


def _normalize_dependency_path(path: Optional[str]) -> Optional[str]:
    """Normalize/validate a dependency path (absolute POSIX path on a volume)."""
    if path is None:
        return None
    if not isinstance(path, str) or not path.strip():
        raise ValidationError("path must be a non-empty string or None")
    raw = path.strip()
    if "\\" in raw:
        raise ValidationError(
            f"dependency path must be a POSIX path (backslash found): {path!r}"
        )
    if not raw.startswith("/"):
        raise ValidationError(
            f"dependency path must be an absolute POSIX path: {path!r}"
        )
    if ".." in raw.split("/"):
        # Fail closed: never silently collapse a traversal attempt.
        raise ValidationError(f"dependency path must not contain '..': {path!r}")
    return posixpath.normpath(raw)


@dataclass(frozen=True)
class DependencyRecord:
    """One dependency of one volume (immutable; ARCHITECTURE §7.9).

    Attributes:
        category: One of :data:`DEPENDENCY_CATEGORIES` (§7.9, exactly).
        owner:    Who/what owns the dependency — a user, service, job or
                  container (non-empty; the §7.8 UI shows it to the admin).
        volume_key: The stable volume key this dependency references (the
                  cross-reference into the volume registry; no device names).
        status:   ``ok`` (live/verified), ``stale`` (not seen again within the
                  freshness window) or ``unknown`` (cannot be verified —
                  fail-closed BLOCKS eject).
        last_seen: ISO-8601 UTC instant the dependency was last observed.
        path:     Absolute POSIX path on the volume, or None (whole-volume).
        resolution_action: Machine-readable action token (e.g. ``stop``,
                  ``migrate``, ``reconfigure``) the admin can perform, or None.
        resolved_at: ISO-8601 UTC instant the dependency was resolved, or None.
        dependency_id: Registry-assigned id (None until added).
        created_at / updated_at: Registry bookkeeping timestamps.
    """

    category: str
    owner: str
    volume_key: str
    status: str
    last_seen: str
    path: Optional[str] = None
    resolution_action: Optional[str] = None
    resolved_at: Optional[str] = None
    dependency_id: Optional[int] = None
    created_at: Optional[str] = None
    updated_at: Optional[str] = None

    def __post_init__(self) -> None:
        if self.category not in DEPENDENCY_CATEGORIES:
            raise ValidationError(
                f"category must be one of {list(DEPENDENCY_CATEGORIES)}: "
                f"{self.category!r}"
            )
        if not isinstance(self.owner, str) or not self.owner.strip():
            raise ValidationError("owner must be a non-empty string")
        if not isinstance(self.volume_key, str) or not self.volume_key.strip():
            raise ValidationError("volume_key must be a non-empty string")
        if self.status not in DEPENDENCY_STATUSES:
            raise ValidationError(
                f"status must be one of {list(DEPENDENCY_STATUSES)}: {self.status!r}"
            )
        _parse_utc_timestamp(self.last_seen, "last_seen")
        if self.resolved_at is not None:
            _parse_utc_timestamp(self.resolved_at, "resolved_at")
            if self.status == "unknown":
                # F-1 (SPR2-A8-01): the data layer of the fail-closed
                # "unknown blocks" invariant — a dependency whose status is
                # unknown must NEVER carry a resolution stamp, so no such
                # row can be stored (and later misread as RESOLVED).
                raise ValidationError(
                    "a dependency with status 'unknown' must never carry "
                    "resolved_at (unknown never carries a resolution stamp — "
                    "fail closed, SPR2-A8-01 finding F-1)"
                )
        for field in ("created_at", "updated_at"):
            value = getattr(self, field)
            if value is not None:
                _parse_utc_timestamp(value, field)
        if self.resolution_action is not None and (
            not isinstance(self.resolution_action, str)
            or not self.resolution_action.strip()
        ):
            raise ValidationError(
                "resolution_action must be a non-empty string or None"
            )
        object.__setattr__(self, "owner", self.owner.strip())
        object.__setattr__(self, "volume_key", self.volume_key.strip())
        object.__setattr__(self, "path", _normalize_dependency_path(self.path))
        if self.resolution_action is not None:
            object.__setattr__(
                self, "resolution_action", self.resolution_action.strip()
            )

    def to_dict(self) -> dict:
        """JSON-serializable form (Phase 5 / A6 contract)."""
        return {
            "dependency_id": self.dependency_id,
            "volume_key": self.volume_key,
            "category": self.category,
            "owner": self.owner,
            "path": self.path,
            "status": self.status,
            "last_seen": self.last_seen,
            "resolution_action": self.resolution_action,
            "resolved_at": self.resolved_at,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
        }


def _table_columns(conn: sqlite3.Connection, table: str) -> frozenset:
    return frozenset(
        str(row[1]) for row in conn.execute(f"PRAGMA table_info({table})")
    )


def _expected_table_shapes() -> dict:
    """Authoritative column sets, derived from the DDL itself (finding N1)."""
    conn = sqlite3.connect(":memory:")
    try:
        conn.executescript(DEPENDENCIES_SCHEMA_DDL)
        return {
            table: _table_columns(conn, table) for table in sorted(_OWN_TABLES)
        }
    finally:
        conn.close()


def _user_objects(conn: sqlite3.Connection) -> tuple:
    """User-visible tables, views and triggers (engine-internal ``sqlite_*``
    excluded), as ``(tables, views, triggers)`` sets.

    F-6 (SPR2-A8-01): the dedicated-database refusal covers ALL persistent
    object kinds, not only tables — a dependency database contains no views
    and no triggers, so any of them is foreign and is refused up front with
    zero writes (previously a conflicting view only failed later, less
    precisely, inside the recovery DDL).
    """
    tables, views, triggers = set(), set(), set()
    buckets = {"table": tables, "view": views, "trigger": triggers}
    for row in conn.execute(
        "SELECT name, type FROM sqlite_master "
        "WHERE type IN ('table', 'view', 'trigger')"
    ):
        name = str(row["name"])
        if name.startswith("sqlite_"):
            continue
        buckets[str(row["type"])].add(name)
    return tables, views, triggers


class DependencyRegistry:
    """SQLite-backed dependency registry (``dependency-schema`` v1).

    Uses a DEDICATED database file — never the volume-registry database
    (A0 decision; SPR1-A2-01 N2 dedicated-DB rule).  Concurrency and the
    open contract mirror :class:`storage.registry.StorageRegistry`: one
    short-lived connection per operation, ``BEGIN IMMEDIATE`` write
    transactions with a 5 s busy timeout, and refusals of foreign databases
    with zero writes (fail closed).
    """

    SCHEMA_STAMP = DEPENDENCY_SCHEMA_STAMP
    SCHEMA_VERSION = DEPENDENCIES_SCHEMA_VERSION

    def __init__(self, db_path) -> None:
        self._db_path = str(db_path)
        self._initialize()

    # ------------------------------------------------------------ plumbing

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(self._db_path, isolation_level=None)
        conn.row_factory = sqlite3.Row
        conn.execute(f"PRAGMA busy_timeout = {BUSY_TIMEOUT_MS}")
        try:
            yield conn
        finally:
            conn.close()

    @contextmanager
    def _write_tx(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(self._db_path, isolation_level=None)
        conn.row_factory = sqlite3.Row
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

    def _initialize(self) -> None:
        """Create/stamp the dedicated schema; refuse foreign databases.

        Mirrors the registry open contract (findings F2/N1/N2, adapted):
        every refusal raises :class:`DependencySchemaError` with zero
        writes — a foreign-stamp database, a database containing any
        non-dependency table, view or trigger (dedicated databases only;
        views/triggers refused up front since F-6, SPR2-A8-01), a
        registry-named table with a foreign shape, or an unreadable file
        is never touched.
        """
        conn = sqlite3.connect(self._db_path, isolation_level=None)
        try:
            conn.row_factory = sqlite3.Row
            conn.execute(f"PRAGMA busy_timeout = {BUSY_TIMEOUT_MS}")
            try:
                row = conn.execute(
                    "SELECT version FROM schema_version LIMIT 1"
                ).fetchone()
            except sqlite3.OperationalError as exc:
                if "no such table" in str(exc).lower():
                    row = None
                else:
                    raise DependencySchemaError(
                        "cannot read schema_version (refusing to touch this "
                        f"database): {exc}"
                    ) from exc
            except sqlite3.DatabaseError as exc:
                raise DependencySchemaError(
                    f"not a readable SQLite database (refusing to touch it): {exc}"
                ) from exc
            tables, views, triggers = _user_objects(conn)
            foreign = tables - _OWN_TABLES
            if views or triggers:
                # F-6 (SPR2-A8-01): dedicated dependency databases carry no
                # views or triggers — any of them is foreign, refused with
                # zero writes (also covers own-table-named views up front).
                raise DependencySchemaError(
                    f"database contains non-dependency views/triggers "
                    f"{sorted(views | triggers)}; dependency databases are "
                    "dedicated (dependency-schema v1, no views or triggers) "
                    "— refusing to touch it"
                )
            if foreign:
                raise DependencySchemaError(
                    f"database contains non-dependency tables {sorted(foreign)}; "
                    "dependency databases are dedicated (dependency-schema v1) "
                    "— refusing to touch it"
                )
            expected_shapes = _expected_table_shapes()
            for table in sorted(tables & _OWN_TABLES):
                actual = _table_columns(conn, table)
                if actual != expected_shapes[table]:
                    raise DependencySchemaError(
                        f"table {table!r} exists with a foreign shape (columns "
                        f"{sorted(actual)}); refusing to touch this database"
                    )
            if row is not None:
                version = int(row["version"])
                if version != DEPENDENCIES_SCHEMA_VERSION:
                    raise DependencySchemaError(
                        f"dependency schema version is {version}, expected "
                        f"{DEPENDENCIES_SCHEMA_VERSION}; refusing to touch this "
                        "database (migrations are a serialized surface)"
                    )
            self._run_recovery_ddl(conn)
        finally:
            conn.close()

    def _run_recovery_ddl(self, conn: sqlite3.Connection) -> None:
        """Idempotent v1 DDL, atomic; stamps and audits a fresh database."""
        pre_version_rows = 0
        try:
            row = conn.execute(
                "SELECT COUNT(*) AS n FROM schema_version"
            ).fetchone()
            pre_version_rows = int(row["n"])
        except sqlite3.OperationalError:
            pre_version_rows = 0  # table does not exist yet
        try:
            conn.execute("BEGIN IMMEDIATE")
            try:
                for statement in DEPENDENCIES_SCHEMA_STATEMENTS:
                    conn.execute(statement)
                if pre_version_rows == 0:
                    conn.execute(
                        "INSERT INTO schema_version (version, applied_at) "
                        "VALUES (?, ?)",
                        (DEPENDENCIES_SCHEMA_VERSION, _now_iso()),
                    )
                conn.execute("COMMIT")
            except BaseException:
                try:
                    conn.execute("ROLLBACK")
                except sqlite3.Error:
                    pass
                raise
        except sqlite3.Error as exc:
            raise DependencySchemaError(
                f"dependency schema v1 recovery failed; database left "
                f"unchanged: {exc}"
            ) from exc
        if pre_version_rows == 0:
            self._record_event(
                conn,
                actor="dependency-registry",
                category="dependency",
                event="dependency_registry_initialized",
                volume_key=None,
                details={
                    "schema_stamp": DEPENDENCY_SCHEMA_STAMP,
                    "schema_version": DEPENDENCIES_SCHEMA_VERSION,
                    "dedicated_database": True,
                },
            )

    # ------------------------------------------------------------- helpers

    @staticmethod
    def _record_event(
        conn: sqlite3.Connection,
        *,
        actor: str,
        category: str,
        event: str,
        volume_key: Optional[str],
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
            INSERT INTO audit_events
                   (occurred_at, actor, category, volume_key, event, details)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                _now_iso(),
                str(actor),
                str(category),
                volume_key,
                str(event),
                json.dumps(details, sort_keys=True, default=str),
            ),
        )
        return int(cur.lastrowid)

    @staticmethod
    def _to_record(row: sqlite3.Row) -> DependencyRecord:
        return DependencyRecord(
            category=row["category"],
            owner=row["owner"],
            volume_key=row["volume_key"],
            status=row["status"],
            last_seen=row["last_seen"],
            path=row["path"],
            resolution_action=row["resolution_action"],
            resolved_at=row["resolved_at"],
            dependency_id=int(row["id"]),
            created_at=row["created_at"],
            updated_at=row["updated_at"],
        )

    def _require_row(self, conn: sqlite3.Connection, dependency_id: int) -> sqlite3.Row:
        row = conn.execute(
            "SELECT * FROM dependencies WHERE id = ?", (int(dependency_id),)
        ).fetchone()
        if row is None:
            raise UnknownDependency(f"no dependency with id {dependency_id!r}")
        return row

    # ----------------------------------------------------------------- API

    def add(
        self,
        record: DependencyRecord,
        actor: str,
        note: Optional[str] = None,
    ) -> Tuple[DependencyRecord, bool]:
        """Record (or re-observe) one dependency; returns ``(record, created)``.

        * Natural key: ``(volume_key, category, owner, path)``.
        * Unseen key → insert row, audit ``dependency_added``.
        * Known key → refresh status/``last_seen`` (and the resolution action
          when the new record carries one), CLEAR ``resolved_at`` (a fresh
          observation voids any prior resolution), audit
          ``dependency_seen_again``; no new row.
        """
        if not isinstance(record, DependencyRecord):
            raise ValidationError("add() expects a DependencyRecord")
        actor = _require_actor(actor)
        now = _now_iso()
        with self._write_tx() as conn:
            existing = conn.execute(
                """
                SELECT * FROM dependencies
                 WHERE volume_key = ? AND category = ? AND owner = ?
                   AND COALESCE(path, '') = COALESCE(?, '')
                """,
                (record.volume_key, record.category, record.owner, record.path),
            ).fetchone()
            if existing is not None:
                new_action = (
                    record.resolution_action
                    if record.resolution_action is not None
                    else existing["resolution_action"]
                )
                conn.execute(
                    """
                    UPDATE dependencies
                       SET status = ?, last_seen = ?, resolution_action = ?,
                           resolved_at = NULL, updated_at = ?
                     WHERE id = ?
                    """,
                    (
                        record.status,
                        record.last_seen,
                        new_action,
                        now,
                        int(existing["id"]),
                    ),
                )
                self._record_event(
                    conn,
                    actor=actor,
                    category="dependency",
                    event="dependency_seen_again",
                    volume_key=record.volume_key,
                    details={
                        "dependency_id": int(existing["id"]),
                        "category": record.category,
                        "owner": record.owner,
                        "path": record.path,
                        "status": record.status,
                        "resolution_voided": existing["resolved_at"] is not None,
                        "note": note or "",
                    },
                )
                updated = self._require_row(conn, int(existing["id"]))
                return self._to_record(updated), False
            cur = conn.execute(
                """
                INSERT INTO dependencies
                       (volume_key, category, owner, path, status, last_seen,
                        resolution_action, resolved_at, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    record.volume_key,
                    record.category,
                    record.owner,
                    record.path,
                    record.status,
                    record.last_seen,
                    record.resolution_action,
                    record.resolved_at,
                    now,
                    now,
                ),
            )
            dependency_id = int(cur.lastrowid)
            self._record_event(
                conn,
                actor=actor,
                category="dependency",
                event="dependency_added",
                volume_key=record.volume_key,
                details={
                    "dependency_id": dependency_id,
                    "category": record.category,
                    "owner": record.owner,
                    "path": record.path,
                    "status": record.status,
                    "resolution_action": record.resolution_action,
                    "note": note or "",
                },
            )
            return self._to_record(self._require_row(conn, dependency_id)), True

    def resolve(
        self,
        dependency_id: int,
        actor: str,
        note: Optional[str] = None,
    ) -> DependencyRecord:
        """Mark one dependency resolved (the admin performed the action).

        Fail-closed rules:

        * a dependency whose status is ``unknown`` can NOT be resolved — the
          eject gate must stay blocked until a capable probe verifies it or
          the entry is removed explicitly;
        * resolving an already-resolved dependency is a no-op (no event).
        """
        actor = _require_actor(actor)
        now = _now_iso()
        with self._write_tx() as conn:
            row = self._require_row(conn, dependency_id)
            record = self._to_record(row)
            if record.status == "unknown":
                raise ValidationError(
                    f"dependency {dependency_id} has status 'unknown'; it cannot "
                    "be resolved (fail closed) — re-verify with a capable probe "
                    "or remove the entry explicitly"
                )
            if record.resolved_at is not None:
                return record
            conn.execute(
                "UPDATE dependencies SET resolved_at = ?, updated_at = ? "
                "WHERE id = ?",
                (now, now, int(dependency_id)),
            )
            self._record_event(
                conn,
                actor=actor,
                category="dependency",
                event="dependency_resolved",
                volume_key=record.volume_key,
                details={
                    "dependency_id": int(dependency_id),
                    "category": record.category,
                    "owner": record.owner,
                    "path": record.path,
                    "note": note or "",
                },
            )
            return self._to_record(self._require_row(conn, dependency_id))

    def expire(
        self,
        volume_key: str,
        cutoff: str,
        actor: str,
        note: Optional[str] = None,
    ) -> int:
        """Mark unresolved ``ok`` dependencies last seen before ``cutoff``
        (ISO-8601) as ``stale``; returns the number of rows transitioned.

        Fail-closed rules: rows with status ``unknown`` are NEVER downgraded
        (staleness never washes out "cannot verify"), already-stale rows stay
        stale, resolved rows are untouched, and rows whose ``last_seen``
        cannot be parsed are skipped rather than guessed.
        """
        if not isinstance(volume_key, str) or not volume_key.strip():
            raise ValidationError("volume_key must be a non-empty string")
        actor = _require_actor(actor)
        cutoff_dt = _parse_utc_timestamp(cutoff, "cutoff")
        now = _now_iso()
        expired: List[int] = []
        with self._write_tx() as conn:
            rows = conn.execute(
                "SELECT id, last_seen FROM dependencies "
                "WHERE volume_key = ? AND status = 'ok' AND resolved_at IS NULL",
                (volume_key,),
            ).fetchall()
            for row in rows:
                try:
                    seen = datetime.fromisoformat(str(row["last_seen"]))
                    if seen.tzinfo is None:
                        continue
                except (ValueError, TypeError):
                    continue  # defensive: never guess on unparseable stamps
                if seen < cutoff_dt:
                    expired.append(int(row["id"]))
            for dependency_id in expired:
                conn.execute(
                    "UPDATE dependencies SET status = 'stale', updated_at = ? "
                    "WHERE id = ?",
                    (now, dependency_id),
                )
            if expired:
                self._record_event(
                    conn,
                    actor=actor,
                    category="dependency",
                    event="dependency_expired",
                    volume_key=volume_key,
                    details={
                        "dependency_ids": expired,
                        "count": len(expired),
                        "cutoff": cutoff,
                        "note": note or "",
                    },
                )
        return len(expired)

    def remove(
        self,
        dependency_id: int,
        actor: str,
        note: Optional[str] = None,
    ) -> DependencyRecord:
        """Remove one bookkeeping row (the dependency no longer exists).

        Returns the removed record snapshot; audits ``dependency_removed``.
        This deletes REGISTRY BOOKKEEPING only — never filesystem content.
        """
        actor = _require_actor(actor)
        with self._write_tx() as conn:
            row = self._require_row(conn, dependency_id)
            record = self._to_record(row)
            conn.execute(
                "DELETE FROM dependencies WHERE id = ?", (int(dependency_id),)
            )
            self._record_event(
                conn,
                actor=actor,
                category="dependency",
                event="dependency_removed",
                volume_key=record.volume_key,
                details={
                    "removed": record.to_dict(),
                    "note": note or "",
                },
            )
            return record

    def get(self, dependency_id: int) -> DependencyRecord:
        with self._connect() as conn:
            return self._to_record(self._require_row(conn, dependency_id))

    def find(
        self,
        volume_key: str,
        category: str,
        owner: str,
        path: Optional[str] = None,
    ) -> Optional[DependencyRecord]:
        """The dependency at the natural key, or None."""
        if category not in DEPENDENCY_CATEGORIES:
            raise ValidationError(f"unknown category: {category!r}")
        with self._connect() as conn:
            row = conn.execute(
                """
                SELECT * FROM dependencies
                 WHERE volume_key = ? AND category = ? AND owner = ?
                   AND COALESCE(path, '') = COALESCE(?, '')
                """,
                (volume_key, category, owner, _normalize_dependency_path(path)),
            ).fetchone()
            return self._to_record(row) if row is not None else None

    def list_by_volume(
        self,
        volume_key: str,
        include_resolved: bool = True,
    ) -> List[DependencyRecord]:
        """All dependencies recorded for ``volume_key`` (oldest id first)."""
        if not isinstance(volume_key, str) or not volume_key.strip():
            raise ValidationError("volume_key must be a non-empty string")
        with self._connect() as conn:
            if include_resolved:
                rows = conn.execute(
                    "SELECT * FROM dependencies WHERE volume_key = ? ORDER BY id",
                    (volume_key,),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM dependencies WHERE volume_key = ? "
                    "AND resolved_at IS NULL ORDER BY id",
                    (volume_key,),
                ).fetchall()
            return [self._to_record(row) for row in rows]

    def events(
        self,
        volume_key: Optional[str] = None,
        category: Optional[str] = None,
        limit: int = 100,
    ) -> List[dict]:
        """Audit events (newest first), mirroring the volume-registry style."""
        if limit < 1:
            raise ValidationError("limit must be >= 1")
        query = "SELECT * FROM audit_events"
        clauses: List[str] = []
        params: List[object] = []
        if volume_key is not None:
            clauses.append("volume_key = ?")
            params.append(volume_key)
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
                    "volume_key": row["volume_key"],
                    "event": row["event"],
                    "details": json.loads(row["details"]),
                }
                for row in rows
            ]
