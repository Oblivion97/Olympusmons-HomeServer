"""Session lifecycle and revocation model for Olympus Mons (SPR2-A3-01).

ARCHITECTURE §6 (account security): *"Session/device inventory and
revocation"*, *"Unique user accounts"* and *"Login rate limiting and audit
events"*; §13.2 lists *"devices and sessions"* for the admin command center.
This module is the substrate the future gateway/auth service (R2) will use to
create, validate, inventory and revoke sessions.

**The hard boundary (brief SPR2-A3-01, hard constraint):** this module holds
**no credential, password or token-GENERATION logic, no password hashing and
no secret material**.  The gateway generates session tokens securely and
supplies only *opaque strings*; this store records and validates the
lifecycle and never creates, inspects, transforms or derives anything from
the token or id content.  ``session_id`` must therefore be an **opaque
reference** (e.g. a hash-derived surrogate the gateway chooses) — the store
stores it verbatim and treats it as an opaque key.  See
``identity/README.md`` §"Sessions" for the gateway boundary (credential
handling is R2 and Pi-gated) and the ADR-0005 connection.

**Session validity gates AUTHENTICATION only.**  A valid session answers
"is this caller logged in as this subject?" — it does NOT decide what the
subject may do.  Capability evaluation stays in ``identity.authorize``
(``is_allowed``) and the explicit grants in ``identity.grants``; neither is
touched by session state.  Revocation events reference the subject so the
auth service can correlate them; they never alter the capability model.

Store contract: a **dedicated SQLite database** (``session-schema`` v1 —
never the volume/dependency/notification/file-inventory DBs; dedicated-DB
rule) with the established N1/N2/F-6 zero-write refusal parity: every
refused open raises :class:`SessionSchemaError` with **zero writes** (the
database stays byte-identical and repeated opens stay stable).  Mutations
run inside ``BEGIN IMMEDIATE`` (F-1 style) and return records built from the
same transaction's committed state (F-6 style).  Refusals of *state* (an
unknown session id, a duplicate session id) are audited in their own
committed transaction (F-4 style) before the typed error is raised.
"""

from __future__ import annotations

import json
import math
import sqlite3
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Iterator, List, Optional, Tuple

__all__ = [
    "SESSION_SCHEMA_STAMP",
    "SESSION_SCHEMA_VERSION",
    "SESSION_SCHEMA_STATEMENTS",
    "MAX_SESSION_ID_LENGTH",
    "MAX_DEVICE_LABEL_LENGTH",
    "MAX_REVOCATION_REASON_LENGTH",
    "AuditEvent",
    "SessionRecord",
    "SessionStoreError",
    "SessionSchemaError",
    "SessionValidationError",
    "SessionExistsError",
    "SessionUnknownError",
    "SessionInvalidError",
    "SessionStore",
]


# ---------------------------------------------------------------------------
# Dedicated-database schema (``session-schema`` v1)
# ---------------------------------------------------------------------------

#: Dedicated-database schema stamp (SPR2-A3-01; ``session-schema`` v1).
SESSION_SCHEMA_STAMP = "session-schema"
SESSION_SCHEMA_VERSION = 1

_SCHEMA_VERSION_DDL = (
    "CREATE TABLE IF NOT EXISTS schema_version ("
    " version INTEGER NOT NULL PRIMARY KEY CHECK (version = 1),"
    " applied_at TEXT NOT NULL)"
)
_SESSIONS_DDL = (
    "CREATE TABLE IF NOT EXISTS sessions ("
    " id INTEGER PRIMARY KEY,"
    " session_id TEXT NOT NULL UNIQUE,"  # opaque caller-supplied reference
    " subject TEXT NOT NULL,"
    " device_label TEXT,"                # optional, display-only inventory text
    " created_at TEXT NOT NULL,"         # ISO-8601 UTC (aware), creation instant
    " expires_at TEXT NOT NULL,"         # ISO-8601 UTC (aware), expiry instant
    " revoked_at TEXT,"                  # ISO-8601 UTC (aware) when revoked
    # Revocation is all-or-nothing: the column-level CHECK (established DDL
    # style — every column-list fragment starts with a column name) forbids
    # one-sided revocation state.
    " revocation_reason TEXT CHECK ("
    "   (revoked_at IS NULL AND revocation_reason IS NULL)"
    " OR (revoked_at IS NOT NULL AND revocation_reason IS NOT NULL"
    "     AND revoked_at != '' AND revocation_reason != '')))"
)
_SESSIONS_SUBJECT_INDEX_DDL = (
    "CREATE INDEX IF NOT EXISTS idx_sessions_subject ON sessions(subject)"
)
_AUDIT_DDL = (
    "CREATE TABLE IF NOT EXISTS audit_events ("
    " id INTEGER PRIMARY KEY,"
    " occurred_at TEXT NOT NULL,"
    " actor TEXT NOT NULL,"
    " category TEXT NOT NULL,"           # sessions
    " session_id TEXT,"                  # NULL for refusals without a record (F-4 style)
    " event TEXT NOT NULL,"
    " details TEXT NOT NULL)"            # JSON
)

SESSION_SCHEMA_STATEMENTS: Tuple[str, ...] = (
    _SCHEMA_VERSION_DDL,
    _SESSIONS_DDL,
    _SESSIONS_SUBJECT_INDEX_DDL,
    _AUDIT_DDL,
)

_OWN_TABLES = frozenset({"schema_version", "sessions", "audit_events"})

#: Defensive storage bounds (store-level sanity limits, NOT credential
#: constraints — the gateway generates opaque ids securely; see README).
MAX_SESSION_ID_LENGTH = 8192
MAX_DEVICE_LABEL_LENGTH = 256
MAX_REVOCATION_REASON_LENGTH = 1024

_BUSY_TIMEOUT_MS = 5000

# Defensive input bounds for validated actor/reason strings.
_MAX_ACTOR_LENGTH = 256

# Audit event vocabulary (category ``sessions``, established store style).
EVENT_SESSION_CREATED = "session_created"
EVENT_SESSION_CREATE_REFUSED = "session_create_refused"
EVENT_SESSION_REVOKED = "session_revoked"
EVENT_SESSION_REVOKE_NOOP = "session_revoke_noop"
EVENT_SESSION_REVOKE_REFUSED = "session_revoke_refused"
EVENT_SESSION_REVOKE_ALL = "session_revoke_all"


# ---------------------------------------------------------------------------
# Errors
# ---------------------------------------------------------------------------


class SessionStoreError(Exception):
    """Base class for session-store failures."""


class SessionSchemaError(SessionStoreError):
    """The database cannot be adopted as a ``session-schema`` v1 store."""


class SessionValidationError(SessionStoreError, ValueError):
    """A caller-supplied value violates the store's input contract."""


class SessionExistsError(SessionStoreError):
    """A session with this opaque id already exists (duplicate refused)."""


class SessionUnknownError(SessionStoreError):
    """No session exists under this opaque id."""


class SessionInvalidError(SessionStoreError):
    """The session exists but is not valid (expired or revoked).

    ``reason`` is ``"expired"`` or ``"revoked"``; for revoked sessions
    ``detail`` carries the stored revocation reason.
    """

    def __init__(self, reason: str, detail: str = "") -> None:
        super().__init__(reason + (f": {detail}" if detail else ""))
        self.reason = reason
        self.detail = detail


# ---------------------------------------------------------------------------
# Time helpers (aware timestamps only — the store never guesses an offset)
# ---------------------------------------------------------------------------


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _parse_aware(value, field_name: str) -> datetime:
    """Parse a timezone-aware ISO-8601 timestamp (str or datetime)."""
    if isinstance(value, str):
        try:
            parsed = datetime.fromisoformat(value)
        except ValueError:
            raise SessionValidationError(
                f"{field_name} is not a parseable ISO-8601 timestamp: {value!r}"
            ) from None
    elif isinstance(value, datetime):
        parsed = value
    else:
        raise SessionValidationError(
            f"{field_name} must be an ISO-8601 string or datetime, "
            f"got {type(value).__name__}"
        )
    if parsed.tzinfo is None:
        raise SessionValidationError(
            f"{field_name} must be timezone-aware; the store never guesses an offset"
        )
    return parsed


def _iso(value: datetime) -> str:
    return value.astimezone(timezone.utc).isoformat()


# ---------------------------------------------------------------------------
# Records
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class SessionRecord:
    """One session in the §6 session/device inventory.

    Attributes:
        session_id: The opaque caller-supplied reference (the gateway's
            securely generated token reference; the store treats it as an
            opaque key and never inspects its content).
        subject: The account the session belongs to (unique user accounts, §6).
        device_label: Optional display-only device label for the inventory.
        created_at: ISO-8601 UTC creation instant (aware string).
        expires_at: ISO-8601 UTC expiry instant (aware string).
        revoked_at: ISO-8601 UTC revocation instant, or ``None`` while active.
        revocation_reason: Non-empty reason when revoked, else ``None``.
    """

    session_id: str
    subject: str
    device_label: Optional[str]
    created_at: str
    expires_at: str
    revoked_at: Optional[str]
    revocation_reason: Optional[str]

    def is_active_at(self, now) -> bool:
        """Is this session valid at ``now`` (aware str or datetime)?

        Validity is exactly: not revoked **and** ``now`` is strictly before
        ``expires_at``.  The expiry instant itself is already expired — the
        boundary fails closed.  This predicate is the boundary documentation
        in executable form: it gates AUTHENTICATION, not capabilities.
        """
        if self.revoked_at is not None:
            return False
        return _parse_aware(now, "now") < _parse_aware(
            self.expires_at, "expires_at"
        )

    def to_dict(self) -> dict:
        return {
            "session_id": self.session_id,
            "subject": self.subject,
            "device_label": self.device_label,
            "created_at": self.created_at,
            "expires_at": self.expires_at,
            "revoked_at": self.revoked_at,
            "revocation_reason": self.revocation_reason,
        }


@dataclass(frozen=True)
class AuditEvent:
    """One audit-trail entry (established storage style)."""

    id: int
    occurred_at: str
    actor: str
    category: str
    session_id: Optional[str]
    event: str
    details: dict

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "occurred_at": self.occurred_at,
            "actor": self.actor,
            "category": self.category,
            "session_id": self.session_id,
            "event": self.event,
            "details": self.details,
        }


# ---------------------------------------------------------------------------
# Open-contract plumbing (N1/N2/F-6 zero-write refusal parity)
# ---------------------------------------------------------------------------


def _table_columns(conn: sqlite3.Connection, table: str) -> frozenset:
    rows = conn.execute(f"PRAGMA table_info({table})").fetchall()
    return frozenset(row["name"] for row in rows)


def _expected_table_shapes() -> dict:
    """Parse the v1 DDL into ``table → column-name set`` (storage style)."""
    shapes = {}
    for statement in SESSION_SCHEMA_STATEMENTS:
        marker = "CREATE TABLE IF NOT EXISTS "
        if not statement.startswith(marker):
            continue  # indexes and other DDL carry no column shapes
        start = len(marker)
        table = statement[start:statement.index(" (", start)].strip()
        column_block = statement[statement.index("(", start) + 1:statement.rindex(")")]
        columns = set()
        depth = 0
        current = []
        for char in column_block:
            if char == "(":
                depth += 1
            elif char == ")":
                depth -= 1
            if char == "," and depth == 0:
                columns.add("".join(current).strip().split()[0])
                current = []
            else:
                current.append(char)
        tail = "".join(current).strip()
        if tail:
            columns.add(tail.split()[0])
        shapes[table] = frozenset(columns)
    return shapes


def _user_objects(conn: sqlite3.Connection) -> tuple:
    """User-visible tables, views and triggers (engine-internal ``sqlite_*``
    excluded), as ``(tables, views, triggers)`` sets.

    F-6 parity (SPR2-A8-01/02): the dedicated-database refusal covers ALL
    persistent object kinds — a session database contains no views and no
    triggers, so any of them is foreign and is refused up front with zero
    writes.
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


# ---------------------------------------------------------------------------
# The store
# ---------------------------------------------------------------------------


class SessionStore:
    """SQLite-backed session store — dedicated DB, ``session-schema`` v1.

    Open contract (N1/N2/F-6 parity with the storage registry and the
    notification store): every refused open raises
    :class:`SessionSchemaError` with **zero writes** — the database is left
    byte-identical and repeated opens stay stable:

    * a database stamped with a different ``session-schema`` version;
    * a database containing any non-session table, view or trigger
      (dedicated databases — checked with or without a v1 stamp, N2/F-6);
    * a database whose session-named tables do not match the v1 column sets
      (a name collision with foreign data is never adopted, N1);
    * a file that is not a readable SQLite database.

    Only an empty database, or an interrupted v1 init whose existing tables
    all match the v1 shapes, receives the recovery DDL — atomic inside one
    transaction.  Mutations run inside ``BEGIN IMMEDIATE`` (F-1 style) and
    return records built from the same transaction's committed state
    (F-6 style).  The store performs no credential logic of any kind: the
    gateway generates session ids/tokens securely and supplies opaque
    references (hard constraint, brief SPR2-A3-01).
    """

    SCHEMA_VERSION = SESSION_SCHEMA_VERSION

    def __init__(self, db_path) -> None:
        self._db_path = str(db_path)
        self._initialize()

    # ------------------------------------------------------------ plumbing

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(self._db_path, isolation_level=None)
        conn.row_factory = sqlite3.Row
        conn.execute(f"PRAGMA busy_timeout = {_BUSY_TIMEOUT_MS}")
        try:
            yield conn
        finally:
            conn.close()

    @contextmanager
    def _write_tx(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(self._db_path, isolation_level=None)
        conn.row_factory = sqlite3.Row
        conn.execute(f"PRAGMA busy_timeout = {_BUSY_TIMEOUT_MS}")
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
        """Create/stamp ``session-schema`` v1 (N1/N2/F-6 zero-write parity)."""
        conn = sqlite3.connect(self._db_path, isolation_level=None)
        try:
            conn.row_factory = sqlite3.Row
            conn.execute(f"PRAGMA busy_timeout = {_BUSY_TIMEOUT_MS}")
            try:
                row = conn.execute(
                    "SELECT version, applied_at FROM schema_version LIMIT 1"
                ).fetchone()
            except sqlite3.OperationalError as exc:
                if "no such table" in str(exc).lower():
                    row = None
                else:
                    raise SessionSchemaError(
                        f"cannot read schema_version (refusing to touch this "
                        f"database): {exc}"
                    ) from exc
            except sqlite3.DatabaseError as exc:
                raise SessionSchemaError(
                    f"not a readable SQLite database (refusing to touch it): {exc}"
                ) from exc
            tables, views, triggers = _user_objects(conn)
            if views or triggers:
                raise SessionSchemaError(
                    f"database contains non-session views/triggers "
                    f"{sorted(views | triggers)}; session databases are "
                    "dedicated (session-schema v1, no views or triggers) — "
                    "refusing to touch it"
                )
            foreign = tables - _OWN_TABLES
            if foreign:
                raise SessionSchemaError(
                    f"database contains non-session tables {sorted(foreign)}; "
                    "session databases are dedicated (session-schema v1) — "
                    "refusing to touch it (it is not an Olympus Mons "
                    "session store)"
                )
            expected_shapes = _expected_table_shapes()
            for table in sorted(tables & _OWN_TABLES):
                actual = _table_columns(conn, table)
                if actual != expected_shapes[table]:
                    raise SessionSchemaError(
                        f"table {table!r} exists with a non-session shape "
                        f"(columns {sorted(actual)}); refusing to touch this "
                        "database (it is not an Olympus Mons session store)"
                    )
            if row is not None:
                version = int(row["version"])
                if version != SESSION_SCHEMA_VERSION:
                    raise SessionSchemaError(
                        f"session schema version is {version}, expected "
                        f"{SESSION_SCHEMA_VERSION}; refusing to touch this "
                        "database (migrations are a serialized surface)"
                    )
            self._run_recovery_ddl(conn)
        finally:
            conn.close()

    def _run_recovery_ddl(self, conn: sqlite3.Connection) -> None:
        try:
            conn.execute("BEGIN IMMEDIATE")
            try:
                for statement in SESSION_SCHEMA_STATEMENTS:
                    conn.execute(statement)
                conn.execute(
                    "INSERT OR IGNORE INTO schema_version (version, applied_at) "
                    "VALUES (?, ?)",
                    (SESSION_SCHEMA_VERSION, _now_iso()),
                )
                conn.execute("COMMIT")
            except BaseException:
                try:
                    conn.execute("ROLLBACK")
                except sqlite3.Error:
                    pass
                raise SessionSchemaError(
                    "schema initialization failed and was rolled back; the "
                    "database is unchanged"
                ) from None
        except sqlite3.Error as exc:
            raise SessionSchemaError(
                f"cannot initialize the session schema (refusing): {exc}"
            ) from exc

    # ------------------------------------------------------------ validation

    def _require_actor(self, actor) -> str:
        if actor is None or not isinstance(actor, str) or not actor.strip():
            raise SessionValidationError("actor is required for this operation")
        if len(actor) > _MAX_ACTOR_LENGTH:
            raise SessionValidationError(
                f"actor exceeds the {_MAX_ACTOR_LENGTH}-character bound"
            )
        return actor

    def _require_reason(self, reason) -> str:
        if reason is None or not isinstance(reason, str) or not reason.strip():
            raise SessionValidationError(
                "a non-empty revocation reason is required (audit quality)"
            )
        if len(reason) > MAX_REVOCATION_REASON_LENGTH:
            raise SessionValidationError(
                f"revocation reason exceeds the "
                f"{MAX_REVOCATION_REASON_LENGTH}-character bound"
            )
        return reason

    def _require_subject(self, subject) -> str:
        if subject is None or not isinstance(subject, str) or not subject.strip():
            raise SessionValidationError("subject is required and must be a non-empty string")
        if len(subject) > _MAX_ACTOR_LENGTH:
            raise SessionValidationError(
                f"subject exceeds the {_MAX_ACTOR_LENGTH}-character bound"
            )
        return subject

    def _require_session_id(self, session_id) -> str:
        if session_id is None or not isinstance(session_id, str) or not session_id.strip():
            raise SessionValidationError(
                "session_id is required and must be a non-empty opaque string"
            )
        if len(session_id) > MAX_SESSION_ID_LENGTH:
            raise SessionValidationError(
                f"session_id exceeds the {MAX_SESSION_ID_LENGTH}-character bound"
            )
        return session_id

    def _require_device_label(self, device_label) -> Optional[str]:
        if device_label is None:
            return None
        if not isinstance(device_label, str) or not device_label.strip():
            raise SessionValidationError(
                "device_label must be None or a non-empty string"
            )
        if len(device_label) > MAX_DEVICE_LABEL_LENGTH:
            raise SessionValidationError(
                f"device_label exceeds the {MAX_DEVICE_LABEL_LENGTH}-character bound"
            )
        return device_label

    def _require_ttl(self, ttl_seconds) -> float:
        if isinstance(ttl_seconds, bool) or not isinstance(ttl_seconds, (int, float)):
            raise SessionValidationError(
                "ttl_seconds must be a positive number (seconds), not a bool"
            )
        if not math.isfinite(ttl_seconds):
            raise SessionValidationError("ttl_seconds must be finite")
        if ttl_seconds <= 0:
            raise SessionValidationError("ttl_seconds must be positive")
        return float(ttl_seconds)

    # ------------------------------------------------------------ audit trail

    def _record_event(
        self,
        conn: sqlite3.Connection,
        *,
        actor: str,
        event: str,
        session_id: Optional[str],
        details: dict,
    ) -> int:
        cur = conn.execute(
            "INSERT INTO audit_events (occurred_at, actor, category,"
            " session_id, event, details) VALUES (?, ?, 'sessions', ?, ?, ?)",
            (
                _now_iso(),
                str(actor),
                session_id,
                str(event),
                json.dumps(details, sort_keys=True, default=str),
            ),
        )
        return int(cur.lastrowid)

    def _audit_refusal(
        self,
        *,
        event: str,
        actor: str,
        details: dict,
    ) -> None:
        """Record a refusal audit event in its own committed transaction.

        Refusal audits must outlive the refused operation: they are written
        in a separate transaction (the refused mutation itself wrote
        nothing) with ``session_id = NULL`` and the attempted id in the
        details (F-4 style).
        """
        with self._write_tx() as conn:
            self._record_event(
                conn, actor=actor, event=event, session_id=None,
                details=details,
            )

    # ------------------------------------------------------------ create

    def create(
        self,
        subject,
        session_id,
        ttl_seconds,
        device_label=None,
        *,
        now=None,
    ) -> Tuple[SessionRecord, bool]:
        """Create one session (gateway at login; never credential logic).

        ``session_id`` is the caller-supplied opaque reference (the gateway
        generates it securely — documented boundary).  A duplicate id is
        refused (audited ``session_create_refused`` in its own transaction,
        then :class:`SessionExistsError`) — the existing record is left
        untouched.  Returns ``(record, created)`` built from the same write
        transaction (F-6 style).
        """
        subject = self._require_subject(subject)
        session_id = self._require_session_id(session_id)
        ttl = self._require_ttl(ttl_seconds)
        device_label = self._require_device_label(device_label)
        when = _parse_aware(now, "now") if now is not None else datetime.now(timezone.utc)
        created_stamp = _iso(when)
        expires_stamp = _iso(when + timedelta(seconds=ttl))
        refusal_subject = None
        with self._write_tx() as conn:
            existing = conn.execute(
                "SELECT * FROM sessions WHERE session_id = ?", (session_id,)
            ).fetchone()
            if existing is not None:
                # Refusal: nothing is written inside this transaction; the
                # audit event is written in its own committed transaction
                # below (F-4 style), then the typed error is raised.
                refusal_subject = str(existing["subject"])
            else:
                cur = conn.execute(
                    "INSERT INTO sessions (session_id, subject, device_label,"
                    " created_at, expires_at, revoked_at, revocation_reason)"
                    " VALUES (?, ?, ?, ?, ?, NULL, NULL)",
                    (session_id, subject, device_label, created_stamp, expires_stamp),
                )
                self._record_event(
                    conn,
                    actor=subject,
                    event=EVENT_SESSION_CREATED,
                    session_id=session_id,
                    details={
                        "subject": subject,
                        "device_label": device_label,
                        "created_at": created_stamp,
                        "expires_at": expires_stamp,
                    },
                )
                row = conn.execute(
                    "SELECT * FROM sessions WHERE id = ?", (int(cur.lastrowid),)
                ).fetchone()
                return self._to_record(row), True
        # Outside the write transaction: audit the refusal, then raise.
        self._audit_refusal(
            event=EVENT_SESSION_CREATE_REFUSED,
            actor=subject,
            details={
                "reason": "duplicate_session_id",
                "session_id": session_id,
                "existing_subject": refusal_subject,
            },
        )
        raise SessionExistsError(
            f"a session with this opaque id already exists "
            f"(subject {refusal_subject!r})"
        )

    # ------------------------------------------------------------ reads

    def get(self, session_id) -> SessionRecord:
        """Read one session by opaque id (raw view; raises
        :class:`SessionUnknownError`).  Expiry/revocation are NOT judged
        here — use :meth:`validate` for the authentication decision."""
        session_id = self._require_session_id(session_id)
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM sessions WHERE session_id = ?", (session_id,)
            ).fetchone()
        if row is None:
            raise SessionUnknownError("no session with this opaque id")
        return self._to_record(row)

    def validate(self, session_id, *, now=None) -> SessionRecord:
        """Return the session when it is valid for AUTHENTICATION at ``now``.

        Valid = not revoked **and** ``now`` strictly before ``expires_at``
        (the expiry instant itself is expired — fail closed).  Invalid
        raises :class:`SessionInvalidError` (``.reason`` is ``"expired"``
        or ``"revoked"``); unknown ids raise :class:`SessionUnknownError`.

        This answers ONLY "is this session usable for authentication?" —
        capability decisions stay in ``identity.authorize.is_allowed`` and
        ``identity.grants`` (documented boundary; §6 account security).
        """
        session_id = self._require_session_id(session_id)
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM sessions WHERE session_id = ?", (session_id,)
            ).fetchone()
        if row is None:
            raise SessionUnknownError("no session with this opaque id")
        record = self._to_record(row)
        if record.revoked_at is not None:
            raise SessionInvalidError(
                "revoked", detail=record.revocation_reason or ""
            )
        moment = now if now is not None else datetime.now(timezone.utc)
        if not record.is_active_at(moment):
            raise SessionInvalidError(
                "expired", detail=f"expired_at {record.expires_at}"
            )
        return record

    def list_by_subject(self, subject) -> Tuple[SessionRecord, ...]:
        """All sessions (active and revoked) of one subject, newest first.

        The §6 session/device inventory view per user.
        """
        subject = self._require_subject(subject)
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM sessions WHERE subject = ? ORDER BY id DESC",
                (subject,),
            ).fetchall()
        return tuple(self._to_record(row) for row in rows)

    def list_active(self, *, now=None) -> Tuple[SessionRecord, ...]:
        """All currently valid sessions platform-wide, newest first.

        Admin inventory view (§13.2).  Validity is evaluated in Python on
        parsed timestamps (no string-order shortcuts): not revoked and
        ``now`` strictly before ``expires_at``.
        """
        when = _parse_aware(now, "now") if now is not None else datetime.now(timezone.utc)
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM sessions WHERE revoked_at IS NULL ORDER BY id DESC"
            ).fetchall()
        active = []
        for row in rows:
            record = self._to_record(row)
            if _parse_aware(record.expires_at, "expires_at") > when:
                active.append(record)
        return tuple(active)

    # ------------------------------------------------------------ revocation

    def revoke(
        self,
        session_id,
        *,
        actor,
        reason,
        now=None,
    ) -> SessionRecord:
        """Revoke one session by opaque id (§6: immediate and audited).

        Requires a non-empty ``actor`` (audit attribution) and a non-empty
        ``reason`` (audit quality).  Revocation is immediate: the next
        :meth:`validate` denies.  Already-revoked sessions are a documented
        no-op (audited ``session_revoke_noop``; the first revocation wins —
        the original ``revoked_at``/reason are preserved).  Unknown ids are
        audited refusals (``session_revoke_refused``, F-4 style) and raise
        :class:`SessionUnknownError`.

        The store does not decide WHO may revoke: the admin API/gateway
        authorizes the actor (with the identity model) before calling —
        the store records the action and its attribution.  The reason is
        audited verbatim; it must never contain secret material.
        """
        session_id = self._require_session_id(session_id)
        actor = self._require_actor(actor)
        reason = self._require_reason(reason)
        when = _parse_aware(now, "now") if now is not None else datetime.now(timezone.utc)
        stamp = _iso(when)
        not_found = False
        with self._write_tx() as conn:
            row = conn.execute(
                "SELECT * FROM sessions WHERE session_id = ?", (session_id,)
            ).fetchone()
            if row is None:
                not_found = True  # refusal audited below, after the tx closes
            elif row["revoked_at"] is not None:
                self._record_event(
                    conn,
                    actor=actor,
                    event=EVENT_SESSION_REVOKE_NOOP,
                    session_id=session_id,
                    details={
                        "reason": "already_revoked",
                        "subject": row["subject"],
                        "revocation_reason": reason,
                    },
                )
                return self._to_record(row)
            else:
                conn.execute(
                    "UPDATE sessions SET revoked_at = ?, revocation_reason = ? "
                    "WHERE id = ?",
                    (stamp, reason, int(row["id"])),
                )
                self._record_event(
                    conn,
                    actor=actor,
                    event=EVENT_SESSION_REVOKED,
                    session_id=session_id,
                    details={
                        "subject": row["subject"],
                        "device_label": row["device_label"],
                        "revocation_reason": reason,
                        "revoked_at": stamp,
                    },
                )
                updated = conn.execute(
                    "SELECT * FROM sessions WHERE id = ?", (int(row["id"]),)
                ).fetchone()
                return self._to_record(updated)
        # Outside the write transaction: audit the refusal, then raise.
        self._audit_refusal(
            event=EVENT_SESSION_REVOKE_REFUSED,
            actor=actor,
            details={
                "reason": "session_not_found",
                "session_id": session_id,
            },
        )
        raise SessionUnknownError("no session with this opaque id")

    def revoke_all_for_subject(
        self,
        subject,
        *,
        actor,
        reason,
        now=None,
    ) -> Tuple[SessionRecord, ...]:
        """Revoke every ACTIVE session of one subject (audited per session).

        One ``session_revoked`` audit event per session actually revoked in
        this call, plus one ``session_revoke_all`` summary event (recorded
        even when zero sessions were active, so the administrative action
        is always traceable).  Already-revoked sessions are left untouched
        — their original revocation event stands.  Returns the revoked
        records in id order (oldest first).
        """
        subject = self._require_subject(subject)
        actor = self._require_actor(actor)
        reason = self._require_reason(reason)
        when = _parse_aware(now, "now") if now is not None else datetime.now(timezone.utc)
        stamp = _iso(when)
        with self._write_tx() as conn:
            rows = conn.execute(
                "SELECT * FROM sessions WHERE subject = ? AND revoked_at IS NULL "
                "ORDER BY id ASC",
                (subject,),
            ).fetchall()
            revoked = []
            for row in rows:
                conn.execute(
                    "UPDATE sessions SET revoked_at = ?, revocation_reason = ? "
                    "WHERE id = ?",
                    (stamp, reason, int(row["id"])),
                )
                self._record_event(
                    conn,
                    actor=actor,
                    event=EVENT_SESSION_REVOKED,
                    session_id=row["session_id"],
                    details={
                        "subject": subject,
                        "device_label": row["device_label"],
                        "revocation_reason": reason,
                        "revoked_at": stamp,
                        "bulk": True,
                    },
                )
                updated = conn.execute(
                    "SELECT * FROM sessions WHERE id = ?", (int(row["id"]),)
                ).fetchone()
                revoked.append(self._to_record(updated))
            self._record_event(
                conn,
                actor=actor,
                event=EVENT_SESSION_REVOKE_ALL,
                session_id=None,
                details={
                    "subject": subject,
                    "revocation_reason": reason,
                    "revoked_count": len(revoked),
                },
            )
            return tuple(revoked)

    # ------------------------------------------------------------ audit reads

    def events(
        self,
        *,
        session_id: Optional[str] = None,
        category: Optional[str] = None,
        limit: int = 100,
    ) -> List[AuditEvent]:
        """List audit events (newest first), optionally filtered."""
        if session_id is not None:
            if not isinstance(session_id, str) or not session_id:
                raise SessionValidationError("session_id must be a non-empty str or None")
        if category is not None and (not isinstance(category, str) or not category):
            raise SessionValidationError("category must be a non-empty str or None")
        if isinstance(limit, bool) or not isinstance(limit, int) or limit <= 0:
            raise SessionValidationError("limit must be a positive int")
        clauses, values = [], []
        if session_id is not None:
            clauses.append("session_id = ?")
            values.append(session_id)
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
        events = []
        for row in rows:
            try:
                details = json.loads(row["details"])
                if not isinstance(details, dict):
                    raise ValueError("details must be a JSON object")
            except (ValueError, TypeError) as exc:
                raise SessionValidationError(
                    f"persisted audit row is corrupt: {exc}"
                ) from exc
            events.append(AuditEvent(
                id=int(row["id"]),
                occurred_at=row["occurred_at"],
                actor=row["actor"],
                category=row["category"],
                session_id=row["session_id"],
                event=row["event"],
                details=details,
            ))
        return events

    # ------------------------------------------------------------ helpers

    def _to_record(self, row: sqlite3.Row) -> SessionRecord:
        """Build a record from a row, refusing persisted corruption loudly.

        The ``sessions`` CHECK constraint already forbids one-sided
        revocation state; this read-side check is defense in depth (F-1
        style: impossible state is surfaced, never silently adopted).
        """
        try:
            created = _parse_aware(row["created_at"], "created_at")
            expires = _parse_aware(row["expires_at"], "expires_at")
        except SessionValidationError as exc:
            raise SessionValidationError(
                f"persisted session row is corrupt: {exc}"
            ) from exc
        if expires <= created:
            raise SessionValidationError(
                "persisted session row is corrupt: expires_at is not after created_at"
            )
        revoked_at = row["revoked_at"]
        revocation_reason = row["revocation_reason"]
        if (revoked_at is None) != (revocation_reason is None):
            raise SessionValidationError(
                "persisted session row is corrupt: revocation state is one-sided"
            )
        if not row["session_id"] or not row["subject"]:
            raise SessionValidationError(
                "persisted session row is corrupt: empty session_id or subject"
            )
        return SessionRecord(
            session_id=str(row["session_id"]),
            subject=str(row["subject"]),
            device_label=row["device_label"],
            created_at=_iso(created),
            expires_at=_iso(expires),
            revoked_at=revoked_at,
            revocation_reason=revocation_reason,
        )
