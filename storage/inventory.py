"""File-to-drive inventory (ARCHITECTURE §7.6, §7.7; brief SPR2-A2-03).

The Storage Explorer must answer: *"Which physical drive contains this movie
or file?"* — and it must **never infer physical location from a pathname
alone** (§7.6): a path may still exist after a different disk has been
mounted at the same mount point.  This module is the pure data model for
that answer:

* :class:`FileRecord` — one managed file, indexed by
  ``(volume_key, path)``.  Every row carries the identity evidence observed
  at scan time (``volume_key`` + ``fs_uuid_seen_at_scan``), the §7.6 display
  fields (path, size, mtime, optional content hash, category per the §7.7
  media/backup/system filters, owner) and ``last_verified``.
* :class:`FileInventory` — the SQLite store on its OWN dedicated database
  (``file-inventory-schema`` v1, mirroring the dedicated-DB rule of the
  dependency registry).  It upserts scan batches, lists by volume, removes
  rows, and answers ``locate(path)``.
* :func:`reconcile_scan` — the PURE scan-classification function: given the
  current inventory rows and a scan listing (both DATA — no filesystem is
  ever touched), it classifies every file as ``new`` / ``changed`` /
  ``unchanged`` / ``missing`` and returns a reconciliation report (counts +
  drift list) for §7.7's orphaned/missing and reconciliation views.
* :meth:`FileInventory.locate` — the §7.6/§7.7 file-to-drive ANSWER.  It
  verifies the expected volume identity (from the volume registry) against
  the identity evidence recorded at scan time before answering.  A
  same-path/different-volume situation (DEVELOPMENT_PLAN §8 gate) is
  reported as an explicit :data:`LocateKind.IDENTITY_MISMATCH` result — with
  the claiming identities — never a guess.

**No filesystem walking happens here.**  Scan listings are consumed as
DATA; the walker that produces them is a separate Pi-gated host service
(the same decision-only pattern as the eject coordinator and the migration
preflight).  This package contains no filesystem-read capability beyond
this dedicated SQLite database.

Deletion note: ``remove()`` / ``remove_volume()`` delete *inventory
bookkeeping rows* (a file or volume that no longer exists).  They are not a
data-deletion capability — no filesystem content is ever touched.
"""

from __future__ import annotations

import json
import posixpath
import sqlite3
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import Iterator, List, Optional, Sequence, Tuple

from .identity import normalize_token

__all__ = [
    "DRIFT_AUDIT_CAP",
    "FILE_CATEGORIES",
    "FILE_INVENTORY_SCHEMA_STAMP",
    "INVENTORY_SCHEMA_VERSION",
    "FileInventory",
    "FileRecord",
    "InventoryError",
    "InventorySchemaError",
    "LocateKind",
    "LocateResult",
    "ScanBatch",
    "ScanEntry",
    "ScanReconciliation",
    "ScanVerdict",
    "ScanVerdictKind",
    "UnknownFile",
    "ValidationError",
    "VolumeClaim",
    "VolumeExpectation",
    "reconcile_scan",
]

#: How long a writer waits for a competing writer's lock (mirrors the other
#: storage registries).
BUSY_TIMEOUT_MS = 5000

#: The inventory's own schema stamp and version (dedicated database).
FILE_INVENTORY_SCHEMA_STAMP = "file-inventory-schema"
INVENTORY_SCHEMA_VERSION = 1

#: The §7.7 filter categories — exactly these three, in this order.
FILE_CATEGORIES = ("media", "backup", "system")

#: Maximum number of drift entries embedded in one audit event's details.
#: The full drift list is always returned in the
#: :class:`ScanReconciliation`; the audit event truncates with a flag
#: (event-size hygiene, never a silent omission).
DRIFT_AUDIT_CAP = 100

#: Tables owned by the inventory schema (foreign objects are refused — the
#: dedicated-database rule, mirroring registry.py N2 and dependencies.py F-6).
_OWN_TABLES = frozenset({"files", "audit_events", "schema_version"})

INVENTORY_SCHEMA_DDL = """
CREATE TABLE IF NOT EXISTS schema_version (
    version    INTEGER NOT NULL PRIMARY KEY CHECK (version = 1),
    applied_at TEXT    NOT NULL
);

CREATE TABLE IF NOT EXISTS files (
    id                   INTEGER PRIMARY KEY,
    volume_key           TEXT    NOT NULL,
    fs_uuid_seen_at_scan TEXT    NOT NULL,
    path                 TEXT    NOT NULL,
    size_bytes           INTEGER NOT NULL CHECK (size_bytes >= 0),
    mtime                TEXT    NOT NULL,
    content_hash         TEXT,
    category             TEXT    NOT NULL CHECK (category IN (
                             'media','backup','system')),
    owner                TEXT    NOT NULL,
    last_verified        TEXT    NOT NULL,
    created_at           TEXT    NOT NULL,
    updated_at           TEXT    NOT NULL,
    UNIQUE (volume_key, path)
);

CREATE INDEX IF NOT EXISTS idx_files_volume ON files(volume_key);
CREATE INDEX IF NOT EXISTS idx_files_path   ON files(path);

CREATE TABLE IF NOT EXISTS audit_events (
    id          INTEGER PRIMARY KEY,
    occurred_at TEXT NOT NULL,
    actor       TEXT NOT NULL,
    category    TEXT NOT NULL,
    volume_key  TEXT,
    event       TEXT NOT NULL,
    details     TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_inv_audit_volume
    ON audit_events(volume_key, occurred_at);
CREATE INDEX IF NOT EXISTS idx_inv_audit_category
    ON audit_events(category, occurred_at);
"""

#: The v1 DDL split into individually executable statements (atomic recovery,
#: mirroring registry.py finding N1).
INVENTORY_SCHEMA_STATEMENTS = tuple(
    statement.strip()
    for statement in INVENTORY_SCHEMA_DDL.split(";")
    if statement.strip()
)


class InventoryError(Exception):
    """Base class for file-inventory failures."""


class InventorySchemaError(InventoryError):
    """The database is not a dedicated file-inventory-schema v1 database."""


class UnknownFile(InventoryError):
    """No inventory row exists for the given volume_key + path."""


class ValidationError(InventoryError):
    """Input validation failed (fail closed)."""


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _require_actor(actor) -> str:
    """Validate the audit actor up front (every mutating API requires one)."""
    if not actor or not str(actor).strip():
        raise ValidationError("actor is required for audit events")
    return str(actor)


def _parse_utc_timestamp(value, field_name: str) -> datetime:
    """Validate a timezone-aware ISO-8601 timestamp string; return it parsed."""
    if not isinstance(value, str) or not value.strip():
        raise ValidationError(
            f"{field_name} must be a non-empty ISO-8601 timestamp string"
        )
    try:
        parsed = datetime.fromisoformat(value.strip())
    except ValueError as exc:
        raise ValidationError(
            f"{field_name} is not a valid ISO-8601 timestamp: {value!r}"
        ) from exc
    if parsed.tzinfo is None:
        raise ValidationError(f"{field_name} must carry a timezone offset: {value!r}")
    return parsed


def _require_non_empty(value, field_name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValidationError(f"{field_name} must be a non-empty string")
    return value.strip()


def _require_non_negative_int(value, field_name: str) -> int:
    if not isinstance(value, int) or isinstance(value, bool):
        raise ValidationError(f"{field_name} must be an integer")
    if value < 0:
        raise ValidationError(f"{field_name} must be >= 0")
    return int(value)


def _normalize_file_path(path) -> str:
    """Normalize/validate a file path (absolute POSIX path on a volume).

    Same fail-closed rules as the dependency and migration path guards:
    backslashes, relative paths and ``..`` traversal are rejected; the root
    path ``/`` itself is not a file entry and is rejected too.
    """
    if not isinstance(path, str) or not path.strip():
        raise ValidationError("path must be a non-empty string")
    raw = path.strip()
    if "\\" in raw:
        raise ValidationError(
            f"file path must be a POSIX path (backslash found): {path!r}"
        )
    if not raw.startswith("/"):
        raise ValidationError(f"file path must be an absolute POSIX path: {path!r}")
    if ".." in raw.split("/"):
        # Fail closed: never silently collapse a traversal attempt.
        raise ValidationError(f"file path must not contain '..': {path!r}")
    normalized = posixpath.normpath(raw)
    if normalized == "/":
        raise ValidationError(
            "path '/' is the volume root; it is not a file entry"
        )
    return normalized


def _validate_hash(content_hash, field_name: str = "content_hash") -> Optional[str]:
    """Optional opaque checksum string (e.g. ``sha256:<hex>``), never empty."""
    if content_hash is None:
        return None
    if not isinstance(content_hash, str) or not content_hash.strip():
        raise ValidationError(f"{field_name} must be a non-empty string or None")
    return content_hash.strip()


@dataclass(frozen=True)
class FileRecord:
    """One managed file in the inventory (immutable; ARCHITECTURE §7.6).

    Attributes:
        volume_key: The stable volume key the file's scan was attributed to
            (the cross-reference into the volume registry; no device names).
        fs_uuid_seen_at_scan: The filesystem UUID OBSERVED at scan time —
            the identity evidence that lets ``locate()`` detect a
            same-path/different-volume swap (§7.6).  Required: a scan that
            could not observe the filesystem UUID carries no identity
            evidence and is refused (same philosophy as the discovery
            ``mount_observed`` rule).
        path: Absolute POSIX path of the file (as seen on the mounted volume).
        size_bytes: File size in bytes (integer ≥ 0; never NULL).
        mtime: Modification time OBSERVED at scan time (tz-aware ISO-8601).
        content_hash: Optional opaque checksum of the content (recommended
            form ``sha256:<hex>``) — enables size-invisible change detection.
        category: One of :data:`FILE_CATEGORIES` (§7.7 filters:
            ``media`` / ``backup`` / ``system``).
        owner: Application/library/user ownership (§7.6).
        last_verified: tz-aware ISO-8601 instant of the last scan that
            observed (verified) this exact row content.
        file_id: Registry-assigned id (None until stored).
        created_at / updated_at: Registry bookkeeping timestamps.
    """

    volume_key: str
    fs_uuid_seen_at_scan: str
    path: str
    size_bytes: int
    mtime: str
    category: str
    owner: str
    last_verified: str
    content_hash: Optional[str] = None
    file_id: Optional[int] = None
    created_at: Optional[str] = None
    updated_at: Optional[str] = None

    def __post_init__(self) -> None:
        object.__setattr__(
            self, "volume_key", _require_non_empty(self.volume_key, "volume_key")
        )
        object.__setattr__(
            self,
            "fs_uuid_seen_at_scan",
            _require_non_empty(self.fs_uuid_seen_at_scan, "fs_uuid_seen_at_scan"),
        )
        object.__setattr__(self, "path", _normalize_file_path(self.path))
        object.__setattr__(
            self, "size_bytes", _require_non_negative_int(self.size_bytes, "size_bytes")
        )
        _parse_utc_timestamp(self.mtime, "mtime")
        _parse_utc_timestamp(self.last_verified, "last_verified")
        if self.category not in FILE_CATEGORIES:
            raise ValidationError(
                f"category must be one of {list(FILE_CATEGORIES)}: {self.category!r}"
            )
        object.__setattr__(self, "owner", _require_non_empty(self.owner, "owner"))
        object.__setattr__(self, "content_hash", _validate_hash(self.content_hash))
        for field_name in ("created_at", "updated_at"):
            value = getattr(self, field_name)
            if value is not None:
                _parse_utc_timestamp(value, field_name)

    def to_dict(self) -> dict:
        """JSON-serializable form (control-plane API / §7.7 UI contract)."""
        return {
            "file_id": self.file_id,
            "volume_key": self.volume_key,
            "fs_uuid_seen_at_scan": self.fs_uuid_seen_at_scan,
            "path": self.path,
            "size_bytes": self.size_bytes,
            "mtime": self.mtime,
            "content_hash": self.content_hash,
            "category": self.category,
            "owner": self.owner,
            "last_verified": self.last_verified,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
        }


@dataclass(frozen=True)
class ScanEntry:
    """One file observation from a scan listing (DATA from the walker).

    A scan listing is produced by the future Pi-gated host-service walker;
    this model never touches the filesystem.  All fields are the §7.6
    observation values for one file at scan time.
    """

    path: str
    size_bytes: int
    mtime: str
    category: str
    owner: str
    content_hash: Optional[str] = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "path", _normalize_file_path(self.path))
        object.__setattr__(
            self, "size_bytes", _require_non_negative_int(self.size_bytes, "size_bytes")
        )
        _parse_utc_timestamp(self.mtime, "mtime")
        if self.category not in FILE_CATEGORIES:
            raise ValidationError(
                f"category must be one of {list(FILE_CATEGORIES)}: {self.category!r}"
            )
        object.__setattr__(self, "owner", _require_non_empty(self.owner, "owner"))
        object.__setattr__(self, "content_hash", _validate_hash(self.content_hash))

    def to_dict(self) -> dict:
        return {
            "path": self.path,
            "size_bytes": self.size_bytes,
            "mtime": self.mtime,
            "category": self.category,
            "owner": self.owner,
            "content_hash": self.content_hash,
        }


@dataclass(frozen=True)
class ScanBatch:
    """One scan listing batch for ONE volume (DATA; brief SPR2-A2-03).

    Attributes:
        volume_key: The stable volume key the batch was attributed to.
        fs_uuid_seen_at_scan: The filesystem UUID observed for the volume
            during this scan (identity evidence for every entry).
        scanned_at: tz-aware ISO-8601 instant of the scan; becomes the
            ``last_verified`` stamp of the ingested rows.
        entries: The per-file observations (may be empty — an empty volume
            is a valid listing and marks every known row ``missing``).
    """

    volume_key: str
    fs_uuid_seen_at_scan: str
    scanned_at: str
    entries: Tuple[ScanEntry, ...] = ()

    def __post_init__(self) -> None:
        object.__setattr__(
            self, "volume_key", _require_non_empty(self.volume_key, "volume_key")
        )
        object.__setattr__(
            self,
            "fs_uuid_seen_at_scan",
            _require_non_empty(self.fs_uuid_seen_at_scan, "fs_uuid_seen_at_scan"),
        )
        _parse_utc_timestamp(self.scanned_at, "scanned_at")
        if isinstance(self.entries, (str, bytes)) or not isinstance(
            self.entries, Sequence
        ):
            raise ValidationError("entries must be a sequence of ScanEntry objects")
        entries = tuple(self.entries)
        seen_paths = set()
        for entry in entries:
            if not isinstance(entry, ScanEntry):
                raise ValidationError("entries must contain only ScanEntry objects")
            if entry.path in seen_paths:
                raise ValidationError(
                    f"scan listing contains duplicate path {entry.path!r}; "
                    "a scan listing that names a path twice cannot be trusted "
                    "(fail closed)"
                )
            seen_paths.add(entry.path)
        object.__setattr__(self, "entries", entries)


class ScanVerdictKind(str, Enum):
    """Per-file scan classification (brief SPR2-A2-03 matrix)."""

    NEW = "new"
    CHANGED = "changed"
    UNCHANGED = "unchanged"
    MISSING = "missing"


@dataclass(frozen=True)
class ScanVerdict:
    """One file's classification outcome."""

    path: str
    kind: ScanVerdictKind
    reason: Optional[str] = None

    def to_dict(self) -> dict:
        return {"path": self.path, "kind": self.kind.value, "reason": self.reason}


@dataclass(frozen=True)
class ScanReconciliation:
    """Reconciliation report for one scan batch against the inventory.

    ``drift`` lists the files that changed or vanished outside the
    application (the §7.6 drift detection and the §7.7
    orphaned/missing views) — sorted by path, deterministic.
    ``hash_compared`` / ``hash_unverified`` count how many matched pairs
    could (both sides carried a hash) resp. could not be content-verified
    by hash.
    """

    volume_key: str
    verdicts: Tuple[ScanVerdict, ...]
    drift: Tuple[ScanVerdict, ...]
    counts: dict = field(default_factory=dict)
    scan_entry_count: int = 0
    inventory_row_count: int = 0
    hash_compared: int = 0
    hash_unverified: int = 0

    def to_dict(self) -> dict:
        return {
            "volume_key": self.volume_key,
            "counts": dict(self.counts),
            "scan_entry_count": self.scan_entry_count,
            "inventory_row_count": self.inventory_row_count,
            "hash_compared": self.hash_compared,
            "hash_unverified": self.hash_unverified,
            "verdicts": [v.to_dict() for v in self.verdicts],
            "drift": [v.to_dict() for v in self.drift],
        }


def _mtime_of(value: str) -> datetime:
    """Parse a validated ISO-8601 stamp (construction already validated it)."""
    return datetime.fromisoformat(value.strip())


def _classify_pair(
    row: FileRecord, entry: ScanEntry
) -> Tuple[ScanVerdictKind, Optional[str], bool]:
    """Compare one stored row against one scan entry.

    Returns ``(kind, reason, hash_compared)``.  Change detection: a size or
    mtime difference is drift; when size and mtime agree but BOTH sides
    carry a content hash, a hash difference proves content drift that size
    and mtime cannot see (size-vs-hash detection, brief SPR2-A2-03).
    """
    size_equal = row.size_bytes == entry.size_bytes
    mtime_equal = _mtime_of(row.mtime) == _mtime_of(entry.mtime)
    hash_compared = row.content_hash is not None and entry.content_hash is not None
    if not size_equal and not mtime_equal:
        return ScanVerdictKind.CHANGED, "size_and_mtime_mismatch", hash_compared
    if not size_equal:
        return ScanVerdictKind.CHANGED, "size_mismatch", hash_compared
    if not mtime_equal:
        return ScanVerdictKind.CHANGED, "mtime_mismatch", hash_compared
    if hash_compared and row.content_hash != entry.content_hash:
        return ScanVerdictKind.CHANGED, "content_hash_mismatch", True
    return ScanVerdictKind.UNCHANGED, None, hash_compared


def reconcile_scan(rows: Sequence[FileRecord], batch: ScanBatch) -> ScanReconciliation:
    """Classify a scan listing against inventory rows (PURE — no DB, no I/O).

    Given the current inventory ``rows`` for one volume and the fresh scan
    ``batch`` for the SAME volume, classifies every file:

    * ``new``       — in the scan listing, not in the inventory;
    * ``changed``   — in both, but size, mtime or (when comparable) content
      hash differ → drift (changed outside the application);
    * ``unchanged`` — in both, all comparable observations equal;
    * ``missing``   — in the inventory, not in the scan listing → drift
      (orphaned/missing, §7.7).

    Fail-closed rules:

    * ``rows`` and ``batch`` must name the SAME ``volume_key`` (mixing
      volumes is a caller bug, never silently reconciled);
    * every row's ``fs_uuid_seen_at_scan`` must match the batch's (same
      normalized filesystem UUID): identity evidence that contradicts the
      stored rows is never reconciled — resolve the volume identity first;
    * duplicate paths are refused (validated at :class:`ScanBatch`
      construction; duplicate ``(volume_key, path)`` rows likewise).
    """
    if not isinstance(batch, ScanBatch):
        raise ValidationError("reconcile_scan expects a ScanBatch")
    rows = tuple(rows)
    batch_fs = normalize_token(batch.fs_uuid_seen_at_scan)
    by_path = {}
    for row in rows:
        if not isinstance(row, FileRecord):
            raise ValidationError("reconcile_scan expects FileRecord rows")
        if row.volume_key != batch.volume_key:
            raise ValidationError(
                f"reconcile_scan refuses to mix volumes: row for "
                f"{row.path!r} belongs to {row.volume_key!r}, batch is for "
                f"{batch.volume_key!r}"
            )
        if normalize_token(row.fs_uuid_seen_at_scan) != batch_fs:
            raise ValidationError(
                f"volume identity evidence changed for volume "
                f"{batch.volume_key!r}: row {row.path!r} was seen as "
                f"fs_uuid {row.fs_uuid_seen_at_scan!r} but the batch reports "
                f"{batch.fs_uuid_seen_at_scan!r}; resolve the volume identity "
                "before ingesting (fail closed)"
            )
        if row.path in by_path:
            raise ValidationError(
                f"duplicate inventory row for {row.path!r} on "
                f"{batch.volume_key!r}"
            )
        by_path[row.path] = row

    verdicts: List[ScanVerdict] = []
    drift: List[ScanVerdict] = []
    counts = {"new": 0, "changed": 0, "unchanged": 0, "missing": 0}
    hash_compared = 0
    hash_unverified = 0
    scanned_paths = set()
    for entry in batch.entries:
        scanned_paths.add(entry.path)
        row = by_path.get(entry.path)
        if row is None:
            verdict = ScanVerdict(entry.path, ScanVerdictKind.NEW, "not_in_inventory")
        else:
            kind, reason, compared = _classify_pair(row, entry)
            if compared:
                hash_compared += 1
            else:
                hash_unverified += 1
            verdict = ScanVerdict(entry.path, kind, reason)
        counts[verdict.kind.value] += 1
        verdicts.append(verdict)
        if verdict.kind in (ScanVerdictKind.CHANGED, ScanVerdictKind.MISSING):
            drift.append(verdict)
    for row in sorted(by_path.values(), key=lambda r: r.path):
        if row.path in scanned_paths:
            continue
        verdict = ScanVerdict(row.path, ScanVerdictKind.MISSING, "not_seen_in_scan")
        counts[verdict.kind.value] += 1
        verdicts.append(verdict)
        drift.append(verdict)
    verdicts.sort(key=lambda v: v.path)
    drift.sort(key=lambda v: v.path)
    return ScanReconciliation(
        volume_key=batch.volume_key,
        verdicts=tuple(verdicts),
        drift=tuple(drift),
        counts=counts,
        scan_entry_count=len(batch.entries),
        inventory_row_count=len(rows),
        hash_compared=hash_compared,
        hash_unverified=hash_unverified,
    )


@dataclass(frozen=True)
class VolumeExpectation:
    """The volume identity EXPECTED at a path's location (from the registry).

    ``volume_key`` is required.  ``fs_uuid`` is the filesystem identity the
    registry currently expects for that volume; when it is None the
    inventory refuses to answer (see :meth:`FileInventory.locate`) — a
    lookup that cannot verify filesystem identity never guesses.
    """

    volume_key: str
    fs_uuid: Optional[str] = None

    def __post_init__(self) -> None:
        object.__setattr__(
            self, "volume_key", _require_non_empty(self.volume_key, "volume_key")
        )
        if self.fs_uuid is not None:
            if not isinstance(self.fs_uuid, str) or not self.fs_uuid.strip():
                raise ValidationError("fs_uuid must be a non-empty string or None")
            object.__setattr__(self, "fs_uuid", self.fs_uuid.strip())

    def to_dict(self) -> dict:
        return {"volume_key": self.volume_key, "fs_uuid": self.fs_uuid}


@dataclass(frozen=True)
class VolumeClaim:
    """One volume identity claiming a path (for mismatch diagnostics)."""

    volume_key: str
    fs_uuid_seen_at_scan: str

    def to_dict(self) -> dict:
        return {
            "volume_key": self.volume_key,
            "fs_uuid_seen_at_scan": self.fs_uuid_seen_at_scan,
        }


class LocateKind(str, Enum):
    """``locate()`` outcome kinds (§7.6 identity rule).

    Only :attr:`OK` answers the file-to-drive question.  Every other kind is
    an explicit refusal that names why — a lookup never guesses.
    """

    OK = "ok"
    NOT_FOUND = "not_found"
    IDENTITY_MISMATCH = "identity_mismatch"
    IDENTITY_UNKNOWN = "identity_unknown"


@dataclass(frozen=True)
class LocateResult:
    """The structured answer of :meth:`FileInventory.locate`.

    ``kind == OK`` carries ``record`` and ``volume_key`` — the verified
    file-to-drive answer.  ``IDENTITY_MISMATCH`` carries ``contenders`` (the
    identities claiming the path) and echoes the expectation; this is the
    DEVELOPMENT_PLAN §8 same-path/different-volume detection.  All kinds
    carry a stable machine-readable ``reason``.
    """

    kind: LocateKind
    path: str
    reason: Optional[str] = None
    record: Optional[FileRecord] = None
    volume_key: Optional[str] = None
    expected_volume_key: Optional[str] = None
    contenders: Tuple[VolumeClaim, ...] = ()

    def to_dict(self) -> dict:
        return {
            "kind": self.kind.value,
            "path": self.path,
            "reason": self.reason,
            "record": self.record.to_dict() if self.record is not None else None,
            "volume_key": self.volume_key,
            "expected_volume_key": self.expected_volume_key,
            "contenders": [c.to_dict() for c in self.contenders],
        }


def _table_columns(conn: sqlite3.Connection, table: str) -> frozenset:
    return frozenset(
        str(row[1]) for row in conn.execute(f"PRAGMA table_info({table})")
    )


def _expected_table_shapes() -> dict:
    """Authoritative column sets, derived from the DDL itself (finding N1)."""
    conn = sqlite3.connect(":memory:")
    try:
        conn.executescript(INVENTORY_SCHEMA_DDL)
        return {
            table: _table_columns(conn, table) for table in sorted(_OWN_TABLES)
        }
    finally:
        conn.close()


def _user_objects(conn: sqlite3.Connection) -> tuple:
    """User-visible tables, views and triggers (engine-internal ``sqlite_*``
    excluded), as ``(tables, views, triggers)`` sets.

    F-6 parity (SPR2-A8-01): the dedicated-database refusal covers ALL
    persistent object kinds — an inventory database contains no views and
    no triggers, so any of them is foreign and is refused up front with
    zero writes.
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


class FileInventory:
    """SQLite-backed file-to-drive inventory (``file-inventory-schema`` v1).

    Uses a DEDICATED database file — never the volume-registry database and
    never the dependency-registry database (dedicated-DB rule).  Concurrency
    and the open contract mirror :class:`storage.registry.StorageRegistry`
    and :class:`storage.dependencies.DependencyRegistry`: one short-lived
    connection per operation, ``BEGIN IMMEDIATE`` write transactions with a
    5 s busy timeout, and refusals of foreign databases with zero writes
    (fail closed).

    This class performs NO filesystem access: scan listings arrive as
    :class:`ScanBatch` data objects produced by a future Pi-gated host
    service.
    """

    SCHEMA_STAMP = FILE_INVENTORY_SCHEMA_STAMP
    SCHEMA_VERSION = INVENTORY_SCHEMA_VERSION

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

        Mirrors the registry/dependency open contract (findings F2/N1/N2 and
        F-6, adapted): every refusal raises :class:`InventorySchemaError`
        with zero writes — a foreign-stamp database, a database containing
        any non-inventory table, view or trigger, an inventory-named table
        with a foreign shape, or an unreadable file is never touched.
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
                    raise InventorySchemaError(
                        "cannot read schema_version (refusing to touch this "
                        f"database): {exc}"
                    ) from exc
            except sqlite3.DatabaseError as exc:
                raise InventorySchemaError(
                    f"not a readable SQLite database (refusing to touch it): {exc}"
                ) from exc
            tables, views, triggers = _user_objects(conn)
            foreign = tables - _OWN_TABLES
            if views or triggers:
                raise InventorySchemaError(
                    f"database contains non-inventory views/triggers "
                    f"{sorted(views | triggers)}; file-inventory databases "
                    "are dedicated (file-inventory-schema v1, no views or "
                    "triggers) — refusing to touch it"
                )
            if foreign:
                raise InventorySchemaError(
                    f"database contains non-inventory tables {sorted(foreign)}; "
                    "file-inventory databases are dedicated "
                    "(file-inventory-schema v1) — refusing to touch it"
                )
            expected_shapes = _expected_table_shapes()
            for table in sorted(tables & _OWN_TABLES):
                actual = _table_columns(conn, table)
                if actual != expected_shapes[table]:
                    raise InventorySchemaError(
                        f"table {table!r} exists with a foreign shape (columns "
                        f"{sorted(actual)}); refusing to touch this database"
                    )
            if row is not None:
                version = int(row["version"])
                if version != INVENTORY_SCHEMA_VERSION:
                    raise InventorySchemaError(
                        f"file-inventory schema version is {version}, expected "
                        f"{INVENTORY_SCHEMA_VERSION}; refusing to touch this "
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
                for statement in INVENTORY_SCHEMA_STATEMENTS:
                    conn.execute(statement)
                if pre_version_rows == 0:
                    conn.execute(
                        "INSERT INTO schema_version (version, applied_at) "
                        "VALUES (?, ?)",
                        (INVENTORY_SCHEMA_VERSION, _now_iso()),
                    )
                conn.execute("COMMIT")
            except BaseException:
                try:
                    conn.execute("ROLLBACK")
                except sqlite3.Error:
                    pass
                raise
        except sqlite3.Error as exc:
            raise InventorySchemaError(
                f"file-inventory schema v1 recovery failed; database left "
                f"unchanged: {exc}"
            ) from exc
        if pre_version_rows == 0:
            self._record_event(
                conn,
                actor="file-inventory",
                category="inventory",
                event="file_inventory_initialized",
                volume_key=None,
                details={
                    "schema_stamp": FILE_INVENTORY_SCHEMA_STAMP,
                    "schema_version": INVENTORY_SCHEMA_VERSION,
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
    def _to_record(row: sqlite3.Row) -> FileRecord:
        return FileRecord(
            volume_key=row["volume_key"],
            fs_uuid_seen_at_scan=row["fs_uuid_seen_at_scan"],
            path=row["path"],
            size_bytes=int(row["size_bytes"]),
            mtime=row["mtime"],
            content_hash=row["content_hash"],
            category=row["category"],
            owner=row["owner"],
            last_verified=row["last_verified"],
            file_id=int(row["id"]),
            created_at=row["created_at"],
            updated_at=row["updated_at"],
        )

    def _require_row(
        self, conn: sqlite3.Connection, volume_key: str, path: str
    ) -> sqlite3.Row:
        row = conn.execute(
            "SELECT * FROM files WHERE volume_key = ? AND path = ?",
            (volume_key, path),
        ).fetchone()
        if row is None:
            raise UnknownFile(
                f"no inventory row for path {path!r} on volume {volume_key!r}"
            )
        return row

    # ----------------------------------------------------------------- API

    def apply_scan(
        self,
        batch: ScanBatch,
        actor: str,
        note: Optional[str] = None,
    ) -> ScanReconciliation:
        """Upsert one scan batch (DATA) and return its reconciliation report.

        The classification is computed with the pure :func:`reconcile_scan`
        against the rows read INSIDE the write transaction, then applied:

        * ``new``       → row inserted;
        * ``changed``   → row updated (size, mtime, hash, owner, category,
          ``last_verified``);
        * ``unchanged`` → only ``last_verified``/``updated_at`` refreshed
          (the scan re-verified the row);
        * ``missing``   → row LEFT IN PLACE — a scan never deletes; the
          drift entry stays visible for §7.7 until an explicit
          ``remove()``/``remove_volume()``.

        One bulk audit event ``inventory_scan_applied`` records the batch
        (counts + drift paths up to :data:`DRIFT_AUDIT_CAP`, with a
        truncation flag).

        Fail closed: a batch whose volume identity evidence contradicts the
        stored rows (different filesystem UUID for the same volume_key, or
        rows of a different volume_key) is refused with zero writes.
        """
        actor = _require_actor(actor)
        if not isinstance(batch, ScanBatch):
            raise ValidationError("apply_scan expects a ScanBatch")
        now = _now_iso()
        with self._write_tx() as conn:
            stored = [
                self._to_record(row)
                for row in conn.execute(
                    "SELECT * FROM files WHERE volume_key = ? ORDER BY path",
                    (batch.volume_key,),
                ).fetchall()
            ]
            reconciliation = reconcile_scan(stored, batch)
            entry_by_path = {entry.path: entry for entry in batch.entries}
            for verdict in reconciliation.verdicts:
                if verdict.kind is ScanVerdictKind.MISSING:
                    # MISSING: never deleted by a scan — drift stays visible.
                    continue
                entry = entry_by_path[verdict.path]
                if verdict.kind is ScanVerdictKind.NEW:
                    conn.execute(
                        """
                        INSERT INTO files
                               (volume_key, fs_uuid_seen_at_scan, path,
                                size_bytes, mtime, content_hash, category,
                                owner, last_verified, created_at, updated_at)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            batch.volume_key,
                            batch.fs_uuid_seen_at_scan,
                            entry.path,
                            entry.size_bytes,
                            entry.mtime,
                            entry.content_hash,
                            entry.category,
                            entry.owner,
                            batch.scanned_at,
                            now,
                            now,
                        ),
                    )
                elif verdict.kind is ScanVerdictKind.CHANGED:
                    conn.execute(
                        """
                        UPDATE files
                           SET size_bytes = ?, mtime = ?, content_hash = ?,
                               category = ?, owner = ?, last_verified = ?,
                               updated_at = ?
                         WHERE volume_key = ? AND path = ?
                        """,
                        (
                            entry.size_bytes,
                            entry.mtime,
                            entry.content_hash,
                            entry.category,
                            entry.owner,
                            batch.scanned_at,
                            now,
                            batch.volume_key,
                            entry.path,
                        ),
                    )
                elif verdict.kind is ScanVerdictKind.UNCHANGED:
                    conn.execute(
                        """
                        UPDATE files
                           SET last_verified = ?, updated_at = ?
                         WHERE volume_key = ? AND path = ?
                        """,
                        (batch.scanned_at, now, batch.volume_key, entry.path),
                    )
                else:  # defensive: reconcile_scan only emits the four kinds
                    raise ValidationError(
                        f"unexpected scan verdict kind: {verdict.kind!r}"
                    )
            drift_items = [v.to_dict() for v in reconciliation.drift]
            details = {
                "volume_key": batch.volume_key,
                "fs_uuid_seen_at_scan": batch.fs_uuid_seen_at_scan,
                "scanned_at": batch.scanned_at,
                "scan_entry_count": reconciliation.scan_entry_count,
                "inventory_row_count": reconciliation.inventory_row_count,
                "counts": dict(reconciliation.counts),
                "hash_compared": reconciliation.hash_compared,
                "hash_unverified": reconciliation.hash_unverified,
                "drift": drift_items[:DRIFT_AUDIT_CAP],
                "drift_truncated": len(drift_items) > DRIFT_AUDIT_CAP,
                "drift_total": len(drift_items),
                "note": note or "",
            }
            self._record_event(
                conn,
                actor=actor,
                category="inventory",
                event="inventory_scan_applied",
                volume_key=batch.volume_key,
                details=details,
            )
            return reconciliation

    def find(self, volume_key: str, path: str) -> Optional[FileRecord]:
        """The raw stored row for ``(volume_key, path)``, or None.

        This is inventory BROWSING (a stored scan observation, no identity
        check).  The file-to-drive ANSWER contract is
        :meth:`locate` — the control-plane must use ``locate()`` whenever
        the answer names a physical volume (§7.6).
        """
        volume_key = _require_non_empty(volume_key, "volume_key")
        path = _normalize_file_path(path)
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM files WHERE volume_key = ? AND path = ?",
                (volume_key, path),
            ).fetchone()
            return self._to_record(row) if row is not None else None

    def list_by_volume(self, volume_key: str) -> List[FileRecord]:
        """All inventory rows recorded for ``volume_key`` (sorted by path)."""
        volume_key = _require_non_empty(volume_key, "volume_key")
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM files WHERE volume_key = ? ORDER BY path",
                (volume_key,),
            ).fetchall()
            return [self._to_record(row) for row in rows]

    def locate(self, path, expectation: VolumeExpectation) -> LocateResult:
        """Answer *"which physical volume contains this path?"* — §7.6/§7.7.

        The answer is given ONLY after the expected-identity verification
        passes: the claiming row's ``volume_key`` must equal the expected
        volume key AND its ``fs_uuid_seen_at_scan`` must match the expected
        filesystem UUID (normalized comparison).  Outcomes:

        * :attr:`LocateKind.OK` — single claimant, identity verified;
          ``record`` + ``volume_key`` are the answer.
        * :attr:`LocateKind.NOT_FOUND` — no inventory row for the path.
        * :attr:`LocateKind.IDENTITY_MISMATCH` — the path is claimed by a
          different volume than expected, the observed filesystem UUID does
          not match the expected one, or the path is CONTESTED (claimed by
          2+ distinct volume identities — the DEVELOPMENT_PLAN §8
          same-path/different-volume case).  ``contenders`` names every
          claimant; the lookup never guesses which one is real.
        * :attr:`LocateKind.IDENTITY_UNKNOWN` — the expectation carries no
          filesystem UUID, so the scan evidence cannot be verified;
          refused (fail closed).

        Read-only: lookups are not audited (polling stays out of the audit
        trail, mirroring the eject coordinator).
        """
        path = _normalize_file_path(path)
        if not isinstance(expectation, VolumeExpectation):
            raise ValidationError("locate expects a VolumeExpectation")
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM files WHERE path = ? ORDER BY volume_key, id",
                (path,),
            ).fetchall()
        records = [self._to_record(row) for row in rows]
        if not records:
            return LocateResult(
                kind=LocateKind.NOT_FOUND,
                path=path,
                reason="no_inventory_row_for_path",
                expected_volume_key=expectation.volume_key,
            )
        contenders = tuple(
            VolumeClaim(
                volume_key=record.volume_key,
                fs_uuid_seen_at_scan=record.fs_uuid_seen_at_scan,
            )
            for record in records
        )
        distinct = {
            (claim.volume_key, normalize_token(claim.fs_uuid_seen_at_scan))
            for claim in contenders
        }
        if len(distinct) > 1:
            # DEVELOPMENT_PLAN §8 gate: a same-path/different-volume
            # situation is DETECTED and reported, never misreported.
            return LocateResult(
                kind=LocateKind.IDENTITY_MISMATCH,
                path=path,
                reason="path_claimed_by_multiple_volumes",
                expected_volume_key=expectation.volume_key,
                contenders=contenders,
            )
        claim = contenders[0]
        record = records[0]
        if expectation.fs_uuid is None:
            return LocateResult(
                kind=LocateKind.IDENTITY_UNKNOWN,
                path=path,
                reason="expected_identity_has_no_fs_uuid",
                record=record,
                expected_volume_key=expectation.volume_key,
                contenders=contenders,
            )
        if claim.volume_key != expectation.volume_key:
            return LocateResult(
                kind=LocateKind.IDENTITY_MISMATCH,
                path=path,
                reason="path_belongs_to_different_volume",
                record=record,
                expected_volume_key=expectation.volume_key,
                contenders=contenders,
            )
        if (
            normalize_token(claim.fs_uuid_seen_at_scan)
            != normalize_token(expectation.fs_uuid)
        ):
            return LocateResult(
                kind=LocateKind.IDENTITY_MISMATCH,
                path=path,
                reason="fs_uuid_mismatch_vs_expected",
                record=record,
                expected_volume_key=expectation.volume_key,
                contenders=contenders,
            )
        return LocateResult(
            kind=LocateKind.OK,
            path=path,
            reason="identity_verified",
            record=record,
            volume_key=record.volume_key,
            expected_volume_key=expectation.volume_key,
            contenders=contenders,
        )

    def remove(
        self,
        volume_key: str,
        path: str,
        actor: str,
        note: Optional[str] = None,
    ) -> FileRecord:
        """Remove one bookkeeping row; returns the removed snapshot.

        This deletes INVENTORY BOOKKEEPING only (a file that no longer
        exists, or an obsolete claim after reconciliation) — never
        filesystem content.
        """
        actor = _require_actor(actor)
        volume_key = _require_non_empty(volume_key, "volume_key")
        path = _normalize_file_path(path)
        with self._write_tx() as conn:
            row = self._require_row(conn, volume_key, path)
            record = self._to_record(row)
            conn.execute(
                "DELETE FROM files WHERE id = ?", (int(row["id"]),)
            )
            self._record_event(
                conn,
                actor=actor,
                category="inventory",
                event="file_removed",
                volume_key=record.volume_key,
                details={"removed": record.to_dict(), "note": note or ""},
            )
            return record

    def remove_volume(
        self,
        volume_key: str,
        actor: str,
        note: Optional[str] = None,
    ) -> int:
        """Remove ALL rows for ``volume_key`` (bulk housekeeping).

        Used when a volume leaves the managed set (e.g. after a verified
        eject/deregistration): its stale claims must not poison later
        lookups with contested-path mismatches.  Returns the number of rows
        removed; a single bulk audit event records the removal (only when
        rows existed, mirroring the dependency ``expire`` style).
        """
        actor = _require_actor(actor)
        volume_key = _require_non_empty(volume_key, "volume_key")
        with self._write_tx() as conn:
            count = int(
                conn.execute(
                    "SELECT COUNT(*) AS n FROM files WHERE volume_key = ?",
                    (volume_key,),
                ).fetchone()["n"]
            )
            if count:
                conn.execute(
                    "DELETE FROM files WHERE volume_key = ?", (volume_key,)
                )
                self._record_event(
                    conn,
                    actor=actor,
                    category="inventory",
                    event="inventory_volume_removed",
                    volume_key=volume_key,
                    details={"removed_rows": count, "note": note or ""},
                )
            return count

    def events(
        self,
        volume_key: Optional[str] = None,
        category: Optional[str] = None,
        limit: int = 100,
    ) -> List[dict]:
        """Audit events (newest first), mirroring the other registries."""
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
