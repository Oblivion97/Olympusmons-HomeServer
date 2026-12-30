"""Admission decision log + policy snapshot store (SPR2-A7-06).

ARCHITECTURE §9.1/§17: "Admission decisions are logged with the reason";
§18: the weekly review reads them alongside the policy in effect.  The
evaluate path stays a pure function (:func:`monitoring.evaluate_admission`);
this module is the **server-side substrate** the future controlplane routes
(``GET /admission/decisions``, ``GET /admission/policy``) will read — no
route, no live-policy mutation endpoint and no engine wiring ship here.

* :func:`snapshot_fingerprint` — a bounded SHA-256 digest of the §9.1
  inputs of a :class:`ResourceSnapshot`.  Stream/workload **labels are
  excluded** from the canonical form (stream titles are private, §12; a
  digest of a low-entropy title would be dictionary-linkable), stream and
  workload ordering is normalized, numbers are floats.  Same inputs → same
  digest; it is an equality token, not a secret.
* :class:`DecisionStore` — record/get/list-recent (outcome/profile/ack
  filters, capped)/ack, audited.  Only reason CODES are persisted (never
  ``Reason.detail`` text).
* :class:`PolicySnapshotStore` — append-only :class:`AdmissionPolicy`
  versions serialized with :func:`monitoring.policy.policy_to_json`
  (validated on the way in AND out, digest-checked), each with a
  ``policy_version`` stamp, ``changed_by`` and ``change_reason``.

Both stores share ONE dedicated SQLite database (``decision-schema`` v1)
with the established N1/N2/F-6 open contract of the notification store:
every refused open raises :class:`DecisionSchemaError` with zero writes.
"""

from __future__ import annotations

import hashlib
import json
import secrets
import sqlite3
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Iterator, List, Optional, Tuple

from .decision import ADMISSION_REASON_CODES, AdmissionOutcome, Decision
from .policy import (
    POLICY_JSON_FORMAT_VERSION,
    AdmissionPolicy,
    AdmissionPolicyError,
    policy_from_json,
    policy_to_json,
)
from .snapshot import ResourceSnapshot

__all__ = [
    "DECISION_LIST_DEFAULT_LIMIT",
    "DECISION_LIST_MAX_LIMIT",
    "DECISION_MAX_REASON_CODES",
    "DECISION_SCHEMA_NAME",
    "DECISION_SCHEMA_STATEMENTS",
    "DECISION_SCHEMA_VERSION",
    "DecisionAuditEvent",
    "DecisionNotFound",
    "DecisionPermissionError",
    "DecisionRecord",
    "DecisionSchemaError",
    "DecisionStore",
    "DecisionStoreError",
    "DecisionValidationError",
    "PolicySnapshot",
    "PolicySnapshotNotFound",
    "PolicySnapshotStore",
    "snapshot_fingerprint",
]

#: Dedicated-database schema identity (``decision-schema`` v1, frozen).
DECISION_SCHEMA_NAME = "decision-schema"
DECISION_SCHEMA_VERSION = 1

#: list_recent()/list() caps: default page and hard maximum (refused above).
DECISION_LIST_DEFAULT_LIMIT = 50
DECISION_LIST_MAX_LIMIT = 500

#: Reason-code bounds (SPR2-A8-21 F-3): at most this many codes per decision,
#: each a vocabulary token of at most _REASON_CODE_MAX_LEN characters.
DECISION_MAX_REASON_CODES = 64
_REASON_CODE_MAX_LEN = 64
_REASON_CODE_CHARS = frozenset("abcdefghijklmnopqrstuvwxyz0123456789_")

#: Fingerprint canonical-form version (bump = new digests, documented).
_FINGERPRINT_VERSION = 1
_DECISION_ID_PREFIX = "dec_"
_DECISION_ID_HEX = 32
_PROFILE_MAX_LEN = 64
_PROFILE_CHARS = frozenset("abcdefghijklmnopqrstuvwxyz0123456789_.-")
_CHANGE_REASON_MAX_LEN = 1000
_OUTCOME_VALUES = tuple(member.value for member in AdmissionOutcome)

_SCHEMA_VERSION_DDL = (
    "CREATE TABLE IF NOT EXISTS schema_version ("
    " schema TEXT NOT NULL CHECK (schema = 'decision-schema'),"
    " version INTEGER NOT NULL PRIMARY KEY CHECK (version = 1),"
    " applied_at TEXT NOT NULL)"
)
_POLICY_SNAPSHOTS_DDL = (
    "CREATE TABLE IF NOT EXISTS policy_snapshots ("
    " policy_version INTEGER PRIMARY KEY CHECK (policy_version >= 1),"
    " format_version INTEGER NOT NULL CHECK (format_version = 1),"
    " policy_json TEXT NOT NULL,"       # canonical policy-format-v1 JSON
    " policy_digest TEXT NOT NULL CHECK (length(policy_digest) = 64),"
    " changed_by TEXT NOT NULL,"
    " change_reason TEXT NOT NULL,"
    " created_at TEXT NOT NULL)"        # ISO-8601 UTC
)
_POLICY_NO_UPDATE_DDL = (
    "CREATE TRIGGER IF NOT EXISTS policy_snapshots_no_update"
    " BEFORE UPDATE ON policy_snapshots"
    " BEGIN SELECT RAISE(ABORT, 'policy_snapshots is append-only'); END"
)
_POLICY_NO_DELETE_DDL = (
    "CREATE TRIGGER IF NOT EXISTS policy_snapshots_no_delete"
    " BEFORE DELETE ON policy_snapshots"
    " BEGIN SELECT RAISE(ABORT, 'policy_snapshots is append-only'); END"
)
_POLICY_NO_REPLACE_DDL = (
    # SPR2-A8-21 F-1: REPLACE / INSERT OR REPLACE delete the conflicting row
    # WITHOUT firing DELETE triggers; refuse any insert of an existing version.
    "CREATE TRIGGER IF NOT EXISTS policy_snapshots_no_replace"
    " BEFORE INSERT ON policy_snapshots"
    " WHEN EXISTS (SELECT 1 FROM policy_snapshots"
    " WHERE policy_version = NEW.policy_version)"
    " BEGIN SELECT RAISE(ABORT, 'policy_snapshots is append-only'); END"
)
_DECISIONS_DDL = (
    "CREATE TABLE IF NOT EXISTS decisions ("
    " id INTEGER PRIMARY KEY,"
    " decision_id TEXT NOT NULL UNIQUE,"
    " outcome TEXT NOT NULL CHECK (outcome IN"
    " ('allow','allow_with_warning','temporarily_reject')),"
    " policy_profile TEXT NOT NULL,"
    " policy_version INTEGER REFERENCES policy_snapshots(policy_version),"
    " reason_codes TEXT NOT NULL,"      # JSON array of reason-code strings
    " snapshot_fingerprint TEXT NOT NULL CHECK (length(snapshot_fingerprint) = 64),"
    " created_at TEXT NOT NULL,"        # ISO-8601 UTC
    " acknowledged_by TEXT,"
    " acknowledged_at TEXT)"
)
_DECISIONS_INDEX_DDL = (
    "CREATE INDEX IF NOT EXISTS idx_decisions_outcome_profile"
    " ON decisions(outcome, policy_profile)"
)
_AUDIT_DDL = (
    "CREATE TABLE IF NOT EXISTS audit_events ("
    " id INTEGER PRIMARY KEY,"
    " occurred_at TEXT NOT NULL,"
    " actor TEXT NOT NULL,"
    " category TEXT NOT NULL,"          # decisions | acknowledgement | policy
    " subject TEXT,"                    # decision_id / 'policy:v<n>'; NULL for
                                        # refusals without a record (F-4 style)
    " event TEXT NOT NULL,"
    " details TEXT NOT NULL)"           # JSON object
)

DECISION_SCHEMA_STATEMENTS: Tuple[str, ...] = (
    _SCHEMA_VERSION_DDL,
    _POLICY_SNAPSHOTS_DDL,
    _POLICY_NO_UPDATE_DDL,
    _POLICY_NO_DELETE_DDL,
    _POLICY_NO_REPLACE_DDL,
    _DECISIONS_DDL,
    _DECISIONS_INDEX_DDL,
    _AUDIT_DDL,
)

#: Explicit v1 column sets (a test pins them against the live DDL).
_EXPECTED_COLUMNS = {
    "schema_version": frozenset({"schema", "version", "applied_at"}),
    "policy_snapshots": frozenset({
        "policy_version", "format_version", "policy_json", "policy_digest",
        "changed_by", "change_reason", "created_at",
    }),
    "decisions": frozenset({
        "id", "decision_id", "outcome", "policy_profile", "policy_version",
        "reason_codes", "snapshot_fingerprint", "created_at",
        "acknowledged_by", "acknowledged_at",
    }),
    "audit_events": frozenset({
        "id", "occurred_at", "actor", "category", "subject", "event", "details",
    }),
}
_OWN_OBJECTS = {
    "table": frozenset(_EXPECTED_COLUMNS),
    "trigger": frozenset({
        "policy_snapshots_no_update",
        "policy_snapshots_no_delete",
        "policy_snapshots_no_replace",
    }),
    "index": frozenset({"idx_decisions_outcome_profile"}),
    "view": frozenset(),
}




def _normalize_sql(sql: str) -> str:
    """Normalize DDL text for comparison with ``sqlite_master.sql``.

    SQLite stores the CREATE statement as written, minus ``IF NOT EXISTS``;
    normalization drops that clause and collapses whitespace — nothing else
    (case, quoting, constraint text are compared verbatim, so a stripped
    CHECK/UNIQUE or a gutted trigger body never matches).
    """
    text = " ".join(sql.split())
    for kind in ("TABLE", "TRIGGER", "INDEX"):
        text = text.replace(f"CREATE {kind} IF NOT EXISTS ", f"CREATE {kind} ", 1)
    return text


def _ddl_object_name(statement: str) -> str:
    words = _normalize_sql(statement).split(" ")
    return words[2]  # CREATE <KIND> <name> ...


def _expected_object_sql() -> dict:
    """``{object name: normalized DDL}`` for every shipped schema object."""
    return {_ddl_object_name(s): _normalize_sql(s) for s in DECISION_SCHEMA_STATEMENTS}


# ---------------------------------------------------------------------------
# Errors
# ---------------------------------------------------------------------------


class DecisionStoreError(Exception):
    """Base error of the decision/policy store."""


class DecisionSchemaError(DecisionStoreError):
    """The database is not (or cannot become) a ``decision-schema`` v1 DB."""


class DecisionValidationError(DecisionStoreError, ValueError):
    """Invalid input, or persisted data that fails validation (F-1)."""


class DecisionPermissionError(DecisionStoreError):
    """The actor is not authorized for a human action (ack / policy append)."""


class DecisionNotFound(DecisionStoreError):
    """No decision with the requested id."""


class PolicySnapshotNotFound(DecisionStoreError):
    """No policy snapshot with the requested version."""


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(value: datetime) -> str:
    return value.astimezone(timezone.utc).isoformat()


def _parse_aware(value, field_name: str) -> datetime:
    """Timezone-aware ISO-8601 (str or datetime); naive is never guessed."""
    if isinstance(value, str):
        try:
            parsed = datetime.fromisoformat(value)
        except ValueError:
            raise DecisionValidationError(
                f"{field_name} is not a parseable ISO-8601 timestamp: {value!r}"
            ) from None
    elif isinstance(value, datetime):
        parsed = value
    else:
        raise DecisionValidationError(
            f"{field_name} must be an ISO-8601 string or datetime"
        )
    if parsed.tzinfo is None:
        raise DecisionValidationError(
            f"{field_name} must be timezone-aware; the store never guesses an offset"
        )
    return parsed


def _stamp(now) -> str:
    return _iso(_parse_aware(now, "now") if now is not None else _now())


def _require_text(value, field_name: str, max_len: Optional[int] = None) -> str:
    if not isinstance(value, str) or not value.strip():
        raise DecisionValidationError(f"{field_name} must be a non-empty string")
    if max_len is not None and len(value) > max_len:
        raise DecisionValidationError(f"{field_name} must be at most {max_len} characters")
    return value


def _validate_profile(value) -> str:
    if (
        not isinstance(value, str)
        or not 1 <= len(value) <= _PROFILE_MAX_LEN
        or not set(value) <= _PROFILE_CHARS
        or value[0] in "_.-"
    ):
        raise DecisionValidationError(
            "policy_profile must be a token of 1-64 chars [a-z0-9_.-] "
            "starting with a letter or digit"
        )
    return value


def _validate_reason_code(code) -> str:
    """F-3: one code must be a bounded token from the §9.1 vocabulary."""
    if (
        not isinstance(code, str)
        or not 1 <= len(code) <= _REASON_CODE_MAX_LEN
        or not set(code) <= _REASON_CODE_CHARS
    ):
        raise DecisionValidationError(
            "reason codes must be lowercase snake_case tokens of at most "
            f"{_REASON_CODE_MAX_LEN} characters (never free text)"
        )
    if code not in ADMISSION_REASON_CODES:
        raise DecisionValidationError(
            f"reason code {code!r} is not in the published §9.1 vocabulary"
        )
    return code


def _distinct_reason_codes(codes) -> Tuple[str, ...]:
    """N-1 (SPR2-A8-25): validate EVERY input code, then de-duplicate in
    first-seen order.  The engine repeats codes per stream/workload; counts
    are not stored (the snapshot fingerprint identifies the inputs), so the
    stored list is ≤ len(vocabulary) by construction."""
    return tuple(dict.fromkeys(_validate_reason_code(code) for code in codes))


def _validate_reason_codes(codes) -> Tuple[str, ...]:
    """The STORED list: non-empty, distinct, bounded (defensive), valid."""
    codes = tuple(codes)
    if not codes:
        raise DecisionValidationError("reason_codes must not be empty")
    if len(codes) > DECISION_MAX_REASON_CODES:
        raise DecisionValidationError(
            f"at most {DECISION_MAX_REASON_CODES} reason codes per decision"
        )
    for code in codes:
        _validate_reason_code(code)
    if len(set(codes)) != len(codes):
        raise DecisionValidationError("stored reason_codes must be distinct")
    return codes


def _is_hex64(value) -> bool:
    return (isinstance(value, str) and len(value) == 64
            and set(value) <= frozenset("0123456789abcdef"))


def _validate_policy_version(value) -> Optional[int]:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise DecisionValidationError("policy_version must be an int >= 1 or None")
    return value


def _validate_limit(limit) -> int:
    if (isinstance(limit, bool) or not isinstance(limit, int)
            or not 1 <= limit <= DECISION_LIST_MAX_LIMIT):
        raise DecisionValidationError(
            f"limit must be an int in 1..{DECISION_LIST_MAX_LIMIT}"
        )
    return limit


def _canonical_policy(policy: AdmissionPolicy) -> Tuple[str, str]:
    """(canonical JSON text, SHA-256 hex) of a policy-format-v1 document."""
    text = json.dumps(policy_to_json(policy), sort_keys=True, separators=(",", ":"))
    return text, hashlib.sha256(text.encode("utf-8")).hexdigest()


# ---------------------------------------------------------------------------
# Snapshot fingerprint
# ---------------------------------------------------------------------------


def _reading(reading) -> list:
    return [reading.status.value, reading.value]


def _snapshot_canonical(snapshot: ResourceSnapshot) -> str:
    """Canonical JSON of the §9.1 inputs (labels EXCLUDED; order-normalized).

    Every :class:`ResourceSnapshot` field is represented (a test pins the
    coverage) except the free-text ``label`` of streams/workloads, which is
    not an admission input and may carry a private stream title.
    """
    streams = sorted(
        (
            [stream.bitrate_kbps is None,
             0.0 if stream.bitrate_kbps is None else float(stream.bitrate_kbps),
             bool(stream.is_direct_play)]
            for stream in snapshot.active_streams
        ),
    )
    workloads = sorted(item.kind.value for item in snapshot.background_workloads)
    requested = snapshot.requested_bitrate_kbps
    document = {
        "fingerprint_version": _FINGERPRINT_VERSION,
        "cpu_percent": _reading(snapshot.cpu_percent),
        "cpu_load_trend": snapshot.cpu_load_trend.value,
        "memory_percent": _reading(snapshot.memory_percent),
        "temperature_c": _reading(snapshot.temperature_c),
        "thermal_throttling": _reading(snapshot.thermal_throttling),
        "network_available_kbps": _reading(snapshot.network_available_kbps),
        "disk_read_latency_ms": _reading(snapshot.disk_read_latency_ms),
        "disk_queue_depth": _reading(snapshot.disk_queue_depth),
        # [unknown?, bitrate, direct_play] — no labels
        "active_streams": streams,
        "requested_bitrate_kbps": None if requested is None else float(requested),
        "requires_transcode": snapshot.requires_transcode,
        "direct_play_possible": snapshot.direct_play_possible,
        "lower_bitrate_available": snapshot.lower_bitrate_available,
        "media_is_4k": snapshot.media_is_4k,
        "background_workloads": workloads,   # kinds only — no labels
        "backup_throttling_permitted": snapshot.backup_throttling_permitted,
        "pressure_sustained": snapshot.pressure_sustained,
    }
    return json.dumps(document, sort_keys=True, separators=(",", ":"))


def snapshot_fingerprint(snapshot: ResourceSnapshot) -> str:
    """Bounded SHA-256 hex digest of a snapshot's §9.1 inputs (64 chars)."""
    if not isinstance(snapshot, ResourceSnapshot):
        raise TypeError("snapshot_fingerprint requires a ResourceSnapshot")
    return hashlib.sha256(_snapshot_canonical(snapshot).encode("utf-8")).hexdigest()


# ---------------------------------------------------------------------------
# Records
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class DecisionRecord:
    """One logged §9.1 admission decision (validated at construction, F-1)."""

    decision_id: str
    outcome: AdmissionOutcome
    policy_profile: str
    reason_codes: Tuple[str, ...]
    snapshot_fingerprint: str
    created_at: str
    policy_version: Optional[int] = None
    acknowledged_by: Optional[str] = None
    acknowledged_at: Optional[str] = None

    def __post_init__(self) -> None:
        if not (
            isinstance(self.decision_id, str)
            and self.decision_id.startswith(_DECISION_ID_PREFIX)
            and len(self.decision_id) == len(_DECISION_ID_PREFIX) + _DECISION_ID_HEX
            and set(self.decision_id[len(_DECISION_ID_PREFIX):])
            <= frozenset("0123456789abcdef")
        ):
            raise DecisionValidationError("decision_id is not an opaque dec_<32 hex> id")
        if not isinstance(self.outcome, AdmissionOutcome):
            raise DecisionValidationError("outcome must be an AdmissionOutcome")
        _validate_profile(self.policy_profile)
        object.__setattr__(self, "reason_codes",
                           _validate_reason_codes(self.reason_codes))
        if not _is_hex64(self.snapshot_fingerprint):
            raise DecisionValidationError("snapshot_fingerprint must be 64 lowercase hex")
        _parse_aware(self.created_at, "created_at")
        _validate_policy_version(self.policy_version)
        if (self.acknowledged_by is None) != (self.acknowledged_at is None):
            raise DecisionValidationError(
                "acknowledged_by and acknowledged_at are set together or not at all"
            )
        if self.acknowledged_by is not None:
            _require_text(self.acknowledged_by, "acknowledged_by")
            _parse_aware(self.acknowledged_at, "acknowledged_at")

    @property
    def acknowledged(self) -> bool:
        return self.acknowledged_at is not None

    def to_dict(self) -> dict:
        return {
            "decision_id": self.decision_id,
            "outcome": self.outcome.value,
            "policy_profile": self.policy_profile,
            "policy_version": self.policy_version,
            "reason_codes": list(self.reason_codes),
            "snapshot_fingerprint": self.snapshot_fingerprint,
            "created_at": self.created_at,
            "acknowledged": self.acknowledged,
            "acknowledged_by": self.acknowledged_by,
            "acknowledged_at": self.acknowledged_at,
        }


@dataclass(frozen=True)
class PolicySnapshot:
    """One append-only AdmissionPolicy version."""

    policy_version: int
    policy: AdmissionPolicy
    policy_digest: str
    changed_by: str
    change_reason: str
    created_at: str
    format_version: int = POLICY_JSON_FORMAT_VERSION

    def __post_init__(self) -> None:
        if _validate_policy_version(self.policy_version) is None:
            raise DecisionValidationError("policy_version must be an int >= 1")
        if not isinstance(self.policy, AdmissionPolicy):
            raise DecisionValidationError("policy must be an AdmissionPolicy")
        if _canonical_policy(self.policy)[1] != self.policy_digest:
            raise DecisionValidationError(
                "policy_digest does not match the policy (tampered or corrupt)"
            )
        _require_text(self.changed_by, "changed_by")
        _require_text(self.change_reason, "change_reason", _CHANGE_REASON_MAX_LEN)
        _parse_aware(self.created_at, "created_at")
        if self.format_version != POLICY_JSON_FORMAT_VERSION:
            raise DecisionValidationError("unsupported policy format_version")

    def to_dict(self) -> dict:
        return {
            "policy_version": self.policy_version,
            "format_version": self.format_version,
            "policy": policy_to_json(self.policy),
            "policy_digest": self.policy_digest,
            "changed_by": self.changed_by,
            "change_reason": self.change_reason,
            "created_at": self.created_at,
        }


@dataclass(frozen=True)
class DecisionAuditEvent:
    """One audit-trail entry of the decision database."""

    id: int
    occurred_at: str
    actor: str
    category: str
    subject: Optional[str]
    event: str
    details: dict

    def to_dict(self) -> dict:
        return {
            "id": self.id, "occurred_at": self.occurred_at, "actor": self.actor,
            "category": self.category, "subject": self.subject,
            "event": self.event, "details": self.details,
        }


# ---------------------------------------------------------------------------
# Shared database (open contract, connections, audit)
# ---------------------------------------------------------------------------


class _DecisionDatabase:
    """Open contract shared by both stores (N1/N2/F-6 parity).

    Every refused open raises :class:`DecisionSchemaError` with **zero
    writes** (byte-identical file, stable repeated opens):

    * a ``schema_version`` row naming another schema or another version;
    * any table, view, trigger or index that is not a ``decision-schema``
      object (dedicated databases — with or without a stamp, N2; a
      notification database is therefore refused, and vice versa);
    * a decision-named table whose columns differ from v1 (N1);
    * a file that is not a readable SQLite database.

    Only an empty database, or an interrupted v1 init whose existing
    objects all match, receives the recovery DDL — atomically.
    """

    SCHEMA_VERSION = DECISION_SCHEMA_VERSION

    def __init__(self, db_path, authorized_actors: Tuple[str, ...] = ("admin",)) -> None:
        self._db_path = str(db_path)
        if isinstance(authorized_actors, str):
            raise DecisionValidationError(
                "authorized_actors must be an iterable of actor names, not a string"
            )
        seen = []
        for actor in authorized_actors:
            if not isinstance(actor, str) or not actor.strip():
                raise DecisionValidationError(
                    "authorized_actors entries must be non-empty strings"
                )
            if actor not in seen:
                seen.append(actor)
        if not seen:
            raise DecisionValidationError("authorized_actors must contain at least one actor")
        self._authorized_actors = tuple(seen)
        self._initialize()

    @property
    def authorized_actors(self) -> Tuple[str, ...]:
        return self._authorized_actors

    # ------------------------------------------------------------ connections

    def _new_connection(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self._db_path, isolation_level=None)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        return conn

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        conn = self._new_connection()
        try:
            yield conn
        finally:
            conn.close()

    @contextmanager
    def _write_tx(self) -> Iterator[sqlite3.Connection]:
        conn = self._new_connection()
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

    # ------------------------------------------------------------ open contract

    def _initialize(self) -> None:
        try:
            conn = self._new_connection()
        except sqlite3.Error as exc:
            raise DecisionSchemaError(
                f"cannot open the decision database (refusing): {exc}"
            ) from exc
        try:
            try:
                objects = conn.execute(
                    "SELECT type, name FROM sqlite_master"
                    " WHERE name NOT LIKE 'sqlite_%'"
                ).fetchall()
            except sqlite3.DatabaseError as exc:
                raise DecisionSchemaError(
                    f"not a readable SQLite database (refusing to touch it): {exc}"
                ) from exc
            foreign = sorted(
                f"{row['type']} {row['name']}" for row in objects
                if row["name"] not in _OWN_OBJECTS.get(row["type"], frozenset())
            )
            if foreign:
                raise DecisionSchemaError(
                    f"database contains non-decision objects {foreign}; decision "
                    "databases are dedicated — refusing to touch it (it is not an "
                    "Olympus Mons decision store)"
                )
            tables = {row["name"] for row in objects if row["type"] == "table"}
            for table in sorted(tables):
                actual = frozenset(
                    row["name"] for row in conn.execute(f"PRAGMA table_info({table})")
                )
                if actual != _EXPECTED_COLUMNS[table]:
                    raise DecisionSchemaError(
                        f"table {table!r} exists with a non-decision shape (columns "
                        f"{sorted(actual)}); refusing to touch this database"
                    )
            # F-2 (SPR2-A8-21): names + columns are not identity — every own
            # object's stored DDL must equal the shipped DDL (constraints,
            # trigger bodies, index columns), else refuse with zero writes.
            expected_sql = _expected_object_sql()
            for row in conn.execute(
                "SELECT type, name, sql FROM sqlite_master"
                " WHERE name NOT LIKE 'sqlite_%'"
            ).fetchall():
                stored = row["sql"]
                if (stored is None or row["name"] not in expected_sql
                        or _normalize_sql(stored) != expected_sql[row["name"]]):
                    raise DecisionSchemaError(
                        f"{row['type']} {row['name']!r} exists with a definition "
                        "that differs from decision-schema v1; refusing to touch "
                        "this database"
                    )
            if "schema_version" in tables:
                rows = conn.execute(
                    "SELECT schema, version FROM schema_version"
                ).fetchall()
                for row in rows:
                    if row["schema"] != DECISION_SCHEMA_NAME:
                        raise DecisionSchemaError(
                            f"schema_version names {row['schema']!r}, expected "
                            f"{DECISION_SCHEMA_NAME!r}; refusing to touch this database"
                        )
                    if row["version"] != DECISION_SCHEMA_VERSION:
                        raise DecisionSchemaError(
                            f"decision schema version is {row['version']!r}, expected "
                            f"{DECISION_SCHEMA_VERSION}; refusing to touch this "
                            "database (migrations are a serialized surface)"
                        )
            self._run_recovery_ddl(conn)
        finally:
            conn.close()

    @staticmethod
    def _run_recovery_ddl(conn: sqlite3.Connection) -> None:
        try:
            conn.execute("BEGIN IMMEDIATE")
            try:
                for statement in DECISION_SCHEMA_STATEMENTS:
                    conn.execute(statement)
                conn.execute(
                    "INSERT OR IGNORE INTO schema_version (schema, version, applied_at)"
                    " VALUES (?, ?, ?)",
                    (DECISION_SCHEMA_NAME, DECISION_SCHEMA_VERSION, _iso(_now())),
                )
                conn.execute("COMMIT")
            except BaseException:
                try:
                    conn.execute("ROLLBACK")
                except sqlite3.Error:
                    pass
                raise DecisionSchemaError(
                    "schema initialization failed and was rolled back; the "
                    "database is unchanged"
                ) from None
        except sqlite3.Error as exc:
            raise DecisionSchemaError(
                f"cannot initialize the decision schema (refusing): {exc}"
            ) from exc

    # ------------------------------------------------------------ helpers

    @staticmethod
    def _require_actor(actor) -> str:
        if actor is None or not isinstance(actor, str) or not actor.strip():
            raise DecisionValidationError("actor is required for this operation")
        return actor

    def _is_authorized(self, actor: str) -> bool:
        return actor in self._authorized_actors

    @staticmethod
    def _record_event(conn, *, actor, category, event, subject, details) -> None:
        conn.execute(
            "INSERT INTO audit_events (occurred_at, actor, category, subject, event,"
            " details) VALUES (?, ?, ?, ?, ?, ?)",
            (_iso(_now()), str(actor), str(category), subject, str(event),
             json.dumps(details, sort_keys=True, default=str)),
        )

    def _audit_refusal(self, *, actor, category, event, details) -> None:
        """Refusal audits outlive the refused operation (own transaction)."""
        with self._write_tx() as conn:
            self._record_event(conn, actor=actor, category=category, event=event,
                               subject=None, details=details)

    def events(
        self,
        *,
        subject: Optional[str] = None,
        category: Optional[str] = None,
        limit: int = 100,
    ) -> List[DecisionAuditEvent]:
        """Audit events (newest first), optionally filtered."""
        if subject is not None:
            _require_text(subject, "subject")
        if category is not None:
            _require_text(category, "category")
        limit = _validate_limit(limit)
        clauses, values = [], []
        if subject is not None:
            clauses.append("subject = ?")
            values.append(subject)
        if category is not None:
            clauses.append("category = ?")
            values.append(category)
        sql = "SELECT * FROM audit_events"
        if clauses:
            sql += " WHERE " + " AND ".join(clauses)
        sql += " ORDER BY id DESC LIMIT ?"
        values.append(limit)
        with self._connect() as conn:
            rows = conn.execute(sql, tuple(values)).fetchall()
        result = []
        for row in rows:
            try:
                details = json.loads(row["details"])
                if not isinstance(details, dict):
                    raise ValueError("details must be a JSON object")
            except (ValueError, TypeError) as exc:
                raise DecisionValidationError(
                    f"persisted audit row is corrupt: {exc}"
                ) from exc
            result.append(DecisionAuditEvent(
                id=int(row["id"]), occurred_at=row["occurred_at"], actor=row["actor"],
                category=row["category"], subject=row["subject"], event=row["event"],
                details=details,
            ))
        return result


# ---------------------------------------------------------------------------
# Decision log
# ---------------------------------------------------------------------------


class DecisionStore(_DecisionDatabase):
    """The §9.1 decision log (``decisions`` table of ``decision-schema`` v1).

    ``record`` is a service action (non-empty actor for attribution);
    ``ack`` is a human action gated by ``authorized_actors``.  Mutations
    run inside ``BEGIN IMMEDIATE`` and return the record built from the same
    transaction (F-6); refused mutations write nothing but their audit.
    """

    def record(
        self,
        decision: Decision,
        *,
        snapshot: ResourceSnapshot,
        policy_profile: str,
        actor: str,
        now=None,
        policy_version: Optional[int] = None,
    ) -> DecisionRecord:
        """Log one evaluated decision with its reason codes and fingerprint."""
        if not isinstance(decision, Decision):
            raise TypeError("record requires a monitoring Decision")
        if not isinstance(snapshot, ResourceSnapshot):
            raise TypeError("record requires the ResourceSnapshot that was evaluated")
        _validate_profile(policy_profile)
        actor = self._require_actor(actor)
        stamp = _stamp(now)
        version = _validate_policy_version(policy_version)
        codes = list(_distinct_reason_codes(decision.reason_codes))
        fingerprint = snapshot_fingerprint(snapshot)
        decision_id = _DECISION_ID_PREFIX + secrets.token_hex(_DECISION_ID_HEX // 2)
        # Validate the full record BEFORE any write (fail closed).
        DecisionRecord(
            decision_id=decision_id, outcome=decision.outcome,
            policy_profile=policy_profile, reason_codes=tuple(codes),
            snapshot_fingerprint=fingerprint, created_at=stamp,
            policy_version=version,
        )
        with self._write_tx() as conn:
            if version is not None and conn.execute(
                "SELECT 1 FROM policy_snapshots WHERE policy_version = ?", (version,)
            ).fetchone() is None:
                raise DecisionValidationError(
                    f"policy_version {version} does not exist in this decision database"
                )
            conn.execute(
                "INSERT INTO decisions (decision_id, outcome, policy_profile,"
                " policy_version, reason_codes, snapshot_fingerprint, created_at,"
                " acknowledged_by, acknowledged_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, NULL, NULL)",
                (decision_id, decision.outcome.value, policy_profile, version,
                 json.dumps(codes), fingerprint, stamp),
            )
            self._record_event(
                conn, actor=actor, category="decisions", event="decision_recorded",
                subject=decision_id,
                details={"outcome": decision.outcome.value,
                         "policy_profile": policy_profile,
                         "policy_version": version,
                         "reason_count": len(codes)},
            )
            return self._fetch_in_tx(conn, decision_id)

    def ack(self, decision_id: str, *, actor: str, now=None) -> DecisionRecord:
        """Acknowledge (reviewed, §18) a decision; requires an authorized actor."""
        actor = self._require_actor(actor)
        stamp = _stamp(now)
        if not isinstance(decision_id, str):
            raise DecisionValidationError("decision_id must be a string")
        if not self._is_authorized(actor):
            self._audit_refusal(
                actor=actor, category="acknowledgement", event="decision_ack_refused",
                details={"reason": "actor_not_authorized", "decision_id": decision_id},
            )
            raise DecisionPermissionError(
                f"actor {actor!r} is not authorized to acknowledge decisions"
            )
        with self._write_tx() as conn:
            row = self._row_in_tx(conn, decision_id)
            if row is not None:
                if row["acknowledged_at"] is not None:
                    self._record_event(
                        conn, actor=actor, category="acknowledgement",
                        event="decision_ack_noop", subject=decision_id,
                        details={"reason": "already_acknowledged"},
                    )
                else:
                    conn.execute(
                        "UPDATE decisions SET acknowledged_by = ?, acknowledged_at = ?"
                        " WHERE decision_id = ?",
                        (actor, stamp, decision_id),
                    )
                    self._record_event(
                        conn, actor=actor, category="acknowledgement",
                        event="decision_acked", subject=decision_id, details={},
                    )
                return self._fetch_in_tx(conn, decision_id)
        self._audit_refusal(
            actor=actor, category="acknowledgement", event="decision_ack_refused",
            details={"reason": "decision_not_found", "decision_id": decision_id},
        )
        raise DecisionNotFound(f"no decision with id {decision_id!r}")

    def get(self, decision_id: str) -> DecisionRecord:
        """Read one decision (raises :class:`DecisionNotFound`)."""
        if not isinstance(decision_id, str):
            raise DecisionValidationError("decision_id must be a string")
        with self._connect() as conn:
            row = self._row_in_tx(conn, decision_id)
        if row is None:
            raise DecisionNotFound(f"no decision with id {decision_id!r}")
        return self._to_record(row)

    def list_recent(
        self,
        *,
        outcome: Optional[AdmissionOutcome] = None,
        policy_profile: Optional[str] = None,
        acknowledged: Optional[bool] = None,
        limit: int = DECISION_LIST_DEFAULT_LIMIT,
    ) -> List[DecisionRecord]:
        """Most recently recorded decisions first; filters AND-combined."""
        if outcome is not None and not isinstance(outcome, AdmissionOutcome):
            raise DecisionValidationError("outcome must be an AdmissionOutcome or None")
        if policy_profile is not None:
            _validate_profile(policy_profile)
        if acknowledged is not None and not isinstance(acknowledged, bool):
            raise DecisionValidationError("acknowledged must be a bool or None")
        limit = _validate_limit(limit)
        clauses, values = [], []
        if outcome is not None:
            clauses.append("outcome = ?")
            values.append(outcome.value)
        if policy_profile is not None:
            clauses.append("policy_profile = ?")
            values.append(policy_profile)
        if acknowledged is not None:
            clauses.append("acknowledged_at IS NOT NULL" if acknowledged
                           else "acknowledged_at IS NULL")
        sql = "SELECT * FROM decisions"
        if clauses:
            sql += " WHERE " + " AND ".join(clauses)
        sql += " ORDER BY id DESC LIMIT ?"
        values.append(limit)
        with self._connect() as conn:
            rows = conn.execute(sql, tuple(values)).fetchall()
        return [self._to_record(row) for row in rows]

    # ------------------------------------------------------------ row helpers

    @staticmethod
    def _row_in_tx(conn, decision_id: str):
        return conn.execute(
            "SELECT * FROM decisions WHERE decision_id = ?", (decision_id,)
        ).fetchone()

    @classmethod
    def _fetch_in_tx(cls, conn, decision_id: str) -> DecisionRecord:
        row = cls._row_in_tx(conn, decision_id)
        if row is None:  # pragma: no cover - impossible inside the same tx
            raise DecisionNotFound(f"decision {decision_id} vanished inside its own tx")
        return cls._to_record(row)

    @staticmethod
    def _to_record(row) -> DecisionRecord:
        try:
            codes = json.loads(row["reason_codes"])
            if not isinstance(codes, list):
                raise ValueError("reason_codes must be a JSON array")
            return DecisionRecord(
                decision_id=row["decision_id"],
                outcome=AdmissionOutcome(row["outcome"]),
                policy_profile=row["policy_profile"],
                reason_codes=tuple(codes),
                snapshot_fingerprint=row["snapshot_fingerprint"],
                created_at=row["created_at"],
                policy_version=row["policy_version"],
                acknowledged_by=row["acknowledged_by"],
                acknowledged_at=row["acknowledged_at"],
            )
        except (KeyError, TypeError, ValueError) as exc:  # incl. validation
            raise DecisionValidationError(
                f"persisted decision row is corrupt: {exc}"
            ) from exc


# ---------------------------------------------------------------------------
# Policy snapshots (append-only)
# ---------------------------------------------------------------------------


class PolicySnapshotStore(_DecisionDatabase):
    """Append-only AdmissionPolicy versions (``policy_snapshots`` table).

    There is deliberately NO update/delete/activate API (and the table
    carries append-only triggers): this store records what policy was in
    effect for the §18 review and future API reads; switching the live
    policy is a separate, owner-approved surface.
    """

    def append(
        self,
        policy: AdmissionPolicy,
        *,
        changed_by: str,
        change_reason: str,
        now=None,
    ) -> Tuple[PolicySnapshot, bool]:
        """Append ``policy`` as the next version; ``(snapshot, created)``.

        An append identical (by digest) to the LATEST version is an audited
        no-op returning that version with ``created=False``; reverting to an
        older policy appends a new version.
        """
        if not isinstance(policy, AdmissionPolicy):
            raise TypeError("append requires an AdmissionPolicy")
        changed_by = self._require_actor(changed_by)
        _require_text(change_reason, "change_reason", _CHANGE_REASON_MAX_LEN)
        stamp = _stamp(now)
        text, digest = _canonical_policy(policy)
        try:  # the stored document must parse back to the same policy
            if policy_from_json(json.loads(text)) != policy:
                raise DecisionValidationError("policy does not round-trip")
        except AdmissionPolicyError as exc:  # pragma: no cover - defensive
            raise DecisionValidationError(f"policy does not round-trip: {exc}") from exc
        if not self._is_authorized(changed_by):
            self._audit_refusal(
                actor=changed_by, category="policy", event="policy_snapshot_refused",
                details={"reason": "actor_not_authorized"},
            )
            raise DecisionPermissionError(
                f"actor {changed_by!r} is not authorized to record policy versions"
            )
        with self._write_tx() as conn:
            latest = conn.execute(
                "SELECT * FROM policy_snapshots ORDER BY policy_version DESC LIMIT 1"
            ).fetchone()
            if latest is not None and latest["policy_digest"] == digest:
                current = self._to_snapshot(latest)
                self._record_event(
                    conn, actor=changed_by, category="policy",
                    event="policy_snapshot_unchanged",
                    subject=f"policy:v{current.policy_version}",
                    details={"policy_digest": digest},
                )
                return current, False
            version = 1 if latest is None else int(latest["policy_version"]) + 1
            conn.execute(
                "INSERT INTO policy_snapshots (policy_version, format_version,"
                " policy_json, policy_digest, changed_by, change_reason, created_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?)",
                (version, POLICY_JSON_FORMAT_VERSION, text, digest, changed_by,
                 change_reason, stamp),
            )
            self._record_event(
                conn, actor=changed_by, category="policy",
                event="policy_snapshot_appended", subject=f"policy:v{version}",
                details={"policy_digest": digest, "policy_version": version},
            )
            row = conn.execute(
                "SELECT * FROM policy_snapshots WHERE policy_version = ?", (version,)
            ).fetchone()
            return self._to_snapshot(row), True

    def get(self, policy_version: int) -> PolicySnapshot:
        """One version (raises :class:`PolicySnapshotNotFound`)."""
        if _validate_policy_version(policy_version) is None:
            raise DecisionValidationError("policy_version must be an int >= 1")
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM policy_snapshots WHERE policy_version = ?",
                (policy_version,),
            ).fetchone()
        if row is None:
            raise PolicySnapshotNotFound(f"no policy snapshot v{policy_version}")
        return self._to_snapshot(row)

    def latest(self) -> Optional[PolicySnapshot]:
        """The newest version, or ``None`` when nothing was recorded yet."""
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM policy_snapshots ORDER BY policy_version DESC LIMIT 1"
            ).fetchone()
        return None if row is None else self._to_snapshot(row)

    def list(self, *, limit: int = DECISION_LIST_DEFAULT_LIMIT) -> List[PolicySnapshot]:
        """Newest version first, capped."""
        limit = _validate_limit(limit)
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM policy_snapshots ORDER BY policy_version DESC LIMIT ?",
                (limit,),
            ).fetchall()
        return [self._to_snapshot(row) for row in rows]

    @staticmethod
    def _to_snapshot(row) -> PolicySnapshot:
        try:
            if row["format_version"] != POLICY_JSON_FORMAT_VERSION:
                raise ValueError("unsupported policy format_version")
            policy = policy_from_json(json.loads(row["policy_json"]))
            return PolicySnapshot(
                policy_version=row["policy_version"],
                policy=policy,
                policy_digest=row["policy_digest"],
                changed_by=row["changed_by"],
                change_reason=row["change_reason"],
                created_at=row["created_at"],
                format_version=row["format_version"],
            )
        except (DecisionValidationError, AdmissionPolicyError, KeyError,
                TypeError, ValueError) as exc:
            raise DecisionValidationError(
                f"persisted policy snapshot is corrupt: {exc}"
            ) from exc
