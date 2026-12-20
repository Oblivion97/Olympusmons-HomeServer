"""Unit tests for the session lifecycle store (SPR2-A3-01, ``session-schema`` v1).

Covers: the dedicated-database open contract with N1/N2/F-6 zero-write
refusal parity (byte-identical refusals, stable repeated opens, atomic
recovery DDL, views/triggers refused), the session lifecycle (create /
validate / expiry boundary), revocation (single, all-for-subject, audited
per session), duplicate opaque-id refusal, inventory listings, the audit
trail, input validation, and the documented boundary: session validity
gates AUTHENTICATION while the capability model is untouched.
"""

from __future__ import annotations

import hashlib
import sqlite3
import tempfile
import unittest
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import uuid4

from identity import (
    SESSION_SCHEMA_STATEMENTS,
    SESSION_SCHEMA_STAMP,
    SESSION_SCHEMA_VERSION,
    AuditEvent,
    SessionExistsError,
    SessionInvalidError,
    SessionRecord,
    SessionSchemaError,
    SessionStore,
    SessionValidationError,
    SessionUnknownError,
    is_allowed,
)
import identity.sessions as sessions_module


def make_test_db_path(prefix="sessions"):
    """Unique DB path in the gitignored workspace tmp/ dir (storage style)."""
    workspace_tmp = Path(__file__).resolve().parent.parent.parent / "tmp" / "spr2-a3-01-tests"
    token = uuid4().hex[:12]
    try:
        workspace_tmp.mkdir(parents=True, exist_ok=True)
        return workspace_tmp / f"{prefix}-{token}.sqlite3"
    except OSError:
        return Path(tempfile.gettempdir()) / f"olympus-{prefix}-{token}.sqlite3"


def _file_sha256(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def _tables(path):
    with closing(sqlite3.connect(str(path))) as conn:
        rows = conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
        ).fetchall()
        return sorted(row[0] for row in rows)


def _user_objects(path):
    with closing(sqlite3.connect(str(path))) as conn:
        rows = conn.execute(
            "SELECT name, type FROM sqlite_master "
            "WHERE type IN ('table','view','trigger')"
        ).fetchall()
        return {(row[0], row[1]) for row in rows if not row[0].startswith("sqlite_")}


T0 = datetime(2026, 12, 20, 12, 0, 0, tzinfo=timezone.utc)
T1 = T0 + timedelta(hours=1)                       # expires_at for ttl=3600
T_BEFORE = T0 + timedelta(seconds=3599)            # 1 s before expiry
T_AT = T0 + timedelta(seconds=3600)                # exactly at expiry (expired)
T_AFTER = T0 + timedelta(hours=2)


class StoreTestBase(unittest.TestCase):
    def setUp(self):
        self.path = make_test_db_path()
        self.addCleanup(self._cleanup_db_files, self.path)

    @staticmethod
    def _cleanup_db_files(path):
        for suffix in ("", "-wal", "-shm", "-journal"):
            candidate = Path(str(path) + suffix)
            if candidate.exists():
                candidate.unlink()

    def make_store(self) -> SessionStore:
        return SessionStore(self.path)


class SchemaTests(StoreTestBase):
    def test_fresh_database_gets_schema_v1(self):
        store = self.make_store()
        self.assertEqual(store.SCHEMA_VERSION, SESSION_SCHEMA_VERSION)
        self.assertEqual(SESSION_SCHEMA_STAMP, "session-schema")
        self.assertEqual(
            set(_tables(self.path)),
            {"schema_version", "sessions", "audit_events"},
        )
        with closing(sqlite3.connect(str(self.path))) as conn:
            version = conn.execute(
                "SELECT version FROM schema_version LIMIT 1"
            ).fetchone()[0]
        self.assertEqual(version, 1)

    def test_non_sqlite_file_is_refused_without_modification(self):
        Path(self.path).write_bytes(b"this is not a database at all")
        before_hash = _file_sha256(self.path)
        with self.assertRaises(SessionSchemaError):
            self.make_store()
        self.assertEqual(_file_sha256(self.path), before_hash)

    def test_foreign_database_is_refused_zero_write_and_stable(self):
        with closing(sqlite3.connect(str(self.path))) as conn:
            conn.execute("CREATE TABLE user_notes (id INTEGER PRIMARY KEY, note TEXT)")
            conn.execute("INSERT INTO user_notes VALUES (1, 'precious foreign data')")
            conn.commit()
        before_hash = _file_sha256(self.path)
        before_objects = _user_objects(self.path)
        with self.assertRaises(SessionSchemaError):
            self.make_store()
        self.assertEqual(_file_sha256(self.path), before_hash,
                         "refused open wrote to the DB")
        self.assertEqual(_user_objects(self.path), before_objects)
        for _ in range(2):  # N1: repeated refused opens stay stable
            with self.assertRaises(SessionSchemaError):
                self.make_store()
        self.assertEqual(_file_sha256(self.path), before_hash)
        with closing(sqlite3.connect(str(self.path))) as conn:
            self.assertEqual(
                conn.execute("SELECT note FROM user_notes WHERE id = 1").fetchone()[0],
                "precious foreign data",
            )

    def test_v1_stamped_store_with_foreign_table_is_refused(self):
        self.make_store()
        with closing(sqlite3.connect(str(self.path))) as conn:
            conn.execute("CREATE TABLE user_notes (id INTEGER PRIMARY KEY, note TEXT)")
            conn.commit()
        before_hash = _file_sha256(self.path)
        with self.assertRaises(SessionSchemaError):
            self.make_store()
        self.assertEqual(_file_sha256(self.path), before_hash)

    def test_wrong_version_stamp_is_refused(self):
        self.make_store()
        # The CHECK constraint is part of the v1 DDL; rebuild the stamp table
        # without it to emulate a foreign/older schema (storage test style).
        with closing(sqlite3.connect(str(self.path))) as conn:
            conn.execute("DROP TABLE schema_version")
            conn.execute(
                "CREATE TABLE schema_version "
                "(version INTEGER PRIMARY KEY, applied_at TEXT NOT NULL)"
            )
            conn.execute("INSERT INTO schema_version VALUES (2, 'old')")
            conn.commit()
        before_hash = _file_sha256(self.path)
        with self.assertRaises(SessionSchemaError) as ctx:
            self.make_store()
        self.assertIn("version is 2, expected 1", str(ctx.exception))
        self.assertEqual(_file_sha256(self.path), before_hash)

    def test_name_colliding_wrong_shape_table_is_refused(self):
        with closing(sqlite3.connect(str(self.path))) as conn:
            conn.execute("CREATE TABLE sessions (a INTEGER, b TEXT)")
            conn.execute("INSERT INTO sessions VALUES (1, 'foreign')")
            conn.commit()
        before_hash = _file_sha256(self.path)
        before_objects = _user_objects(self.path)
        with self.assertRaises(SessionSchemaError) as ctx:
            self.make_store()
        self.assertIn("non-session shape", str(ctx.exception))
        self.assertEqual(_file_sha256(self.path), before_hash)
        self.assertEqual(_user_objects(self.path), before_objects)

    def test_own_named_view_is_refused_zero_write(self):
        # F-6 parity: the dedicated-database refusal covers views — an
        # own-named view is never adopted.
        with closing(sqlite3.connect(str(self.path))) as conn:
            conn.execute("CREATE VIEW sessions AS SELECT 1 AS x")
            conn.commit()
        before_hash = _file_sha256(self.path)
        with self.assertRaises(SessionSchemaError) as ctx:
            self.make_store()
        self.assertIn("views/triggers", str(ctx.exception))
        self.assertEqual(_file_sha256(self.path), before_hash)

    def test_foreign_view_and_trigger_are_refused_zero_write(self):
        with closing(sqlite3.connect(str(self.path))) as conn:
            conn.execute("CREATE TABLE host (id INTEGER PRIMARY KEY)")
            conn.execute("CREATE VIEW foreign_view AS SELECT * FROM host")
            conn.execute(
                "CREATE TRIGGER foreign_trigger AFTER INSERT ON host "
                "BEGIN SELECT 1; END"
            )
            conn.commit()
        before_hash = _file_sha256(self.path)
        with self.assertRaises(SessionSchemaError):
            self.make_store()
        self.assertEqual(_file_sha256(self.path), before_hash)
        self.assertIn(("foreign_view", "view"), _user_objects(self.path))
        self.assertIn(("foreign_trigger", "trigger"), _user_objects(self.path))

    def test_interrupted_v1_init_is_recovered_idempotently(self):
        with closing(sqlite3.connect(str(self.path))) as conn:
            for statement in SESSION_SCHEMA_STATEMENTS[:2]:  # stamp + sessions
                conn.execute(statement)
            conn.commit()
        store = self.make_store()  # must complete, not refuse
        record, created = store.create("alice", "ref-1", 3600, now=T0)
        self.assertTrue(created)
        self.assertEqual(record.subject, "alice")

    def test_failed_recovery_is_atomic_and_raises_schema_error(self):
        Path(self.path).write_bytes(b"")
        broken = [
            SESSION_SCHEMA_STATEMENTS[0],
            "CREATE TABLE this_statement_is_broken (",  # fails mid-recovery
        ]
        original = sessions_module.SESSION_SCHEMA_STATEMENTS
        sessions_module.SESSION_SCHEMA_STATEMENTS = broken
        try:
            with self.assertRaises(SessionSchemaError):
                self.make_store()
        finally:
            sessions_module.SESSION_SCHEMA_STATEMENTS = original
        self.assertEqual(_tables(self.path), [], "partial DDL survived the refusal")
        store = self.make_store()  # healthy open afterwards
        self.assertEqual(store.SCHEMA_VERSION, SESSION_SCHEMA_VERSION)


class CreateTests(StoreTestBase):
    def test_create_returns_record_with_computed_expiry(self):
        store = self.make_store()
        record, created = store.create(
            "alice", "gw-ref-1", 3600, device_label="alice-phone", now=T0
        )
        self.assertTrue(created)
        self.assertIsInstance(record, SessionRecord)
        self.assertEqual(record.session_id, "gw-ref-1")
        self.assertEqual(record.subject, "alice")
        self.assertEqual(record.device_label, "alice-phone")
        self.assertEqual(record.created_at, T0.isoformat())
        self.assertEqual(record.expires_at, T1.isoformat())
        self.assertIsNone(record.revoked_at)
        self.assertIsNone(record.revocation_reason)

    def test_created_event_is_audited_with_subject_as_actor(self):
        store = self.make_store()
        store.create("alice", "gw-ref-1", 60, now=T0)
        events = store.events()
        self.assertEqual(len(events), 1)
        event = events[0]
        self.assertEqual(event.event, "session_created")
        self.assertEqual(event.category, "sessions")
        self.assertEqual(event.actor, "alice")
        self.assertEqual(event.session_id, "gw-ref-1")
        self.assertEqual(event.details["subject"], "alice")
        self.assertEqual(event.details["expires_at"],
                         (T0 + timedelta(seconds=60)).isoformat())

    def test_duplicate_session_id_is_refused_and_audited(self):
        store = self.make_store()
        original, _ = store.create("alice", "dup-1", 3600, now=T0)
        with self.assertRaises(SessionExistsError):
            store.create("mallory", "dup-1", 60, now=T0 + timedelta(seconds=5))
        # The original record is untouched.
        raw = store.get("dup-1")
        self.assertEqual(raw.subject, "alice")
        self.assertEqual(raw.created_at, original.created_at)
        # The refusal is audited in its own transaction (F-4 style: the
        # audit row's session_id column is NULL, the id lives in details).
        refusals = [e for e in store.events() if e.event == "session_create_refused"]
        self.assertEqual(len(refusals), 1)
        refusal = refusals[0]
        self.assertIsNone(refusal.session_id)
        self.assertEqual(refusal.details["reason"], "duplicate_session_id")
        self.assertEqual(refusal.details["session_id"], "dup-1")
        self.assertEqual(refusal.details["existing_subject"], "alice")

    def test_session_id_is_opaque_and_content_is_not_inspected(self):
        # The store never interprets id content (the gateway generates ids
        # securely): any non-empty string within the bound is accepted.
        store = self.make_store()
        weird = "!#$%&()*+,-./:;<=>?@[]^_`{|}~"
        record, created = store.create("alice", weird, 60, now=T0)
        self.assertTrue(created)
        self.assertEqual(record.session_id, weird)
        self.assertEqual(store.get(weird).session_id, weird)

    def test_input_validation(self):
        store = self.make_store()
        bad_subjects = [None, "", "   ", 42]
        for subject in bad_subjects:
            with self.assertRaises(SessionValidationError):
                store.create(subject, "ref", 60)
        bad_ids = [None, "", "   ", 42]
        for session_id in bad_ids:
            with self.assertRaises(SessionValidationError):
                store.create("alice", session_id, 60)
        bad_ttls = [None, 0, -5, True, False, "3600", float("inf"), float("nan")]
        for ttl in bad_ttls:
            with self.assertRaises(SessionValidationError):
                store.create("alice", "ref", ttl)
        with self.assertRaises(SessionValidationError):
            store.create("alice", "ref", 60, device_label="")
        with self.assertRaises(SessionValidationError):
            store.create("alice", "ref", 60, device_label=7)
        # Naive timestamps are rejected — the store never guesses an offset.
        with self.assertRaises(SessionValidationError):
            store.create("alice", "ref", 60, now="2026-12-20T12:00:00")

    def test_defensive_length_bounds(self):
        store = self.make_store()
        with self.assertRaises(SessionValidationError):
            store.create("alice", "x" * (8192 + 1), 60)
        store.create("alice", "ref", 60, now=T0)  # accepted
        with self.assertRaises(SessionValidationError):
            store.create("alice", "ref-2", 60, device_label="y" * 257)
        with self.assertRaises(SessionValidationError):
            store.revoke("ref", actor="admin", reason="r" * 1025)


class ValidateTests(StoreTestBase):
    def setUp(self):
        super().setUp()
        self.store = self.make_store()
        self.record, _ = self.store.create(
            "alice", "gw-ref-1", 3600, device_label="alice-phone", now=T0
        )

    def test_validate_returns_record_while_active(self):
        record = self.store.validate("gw-ref-1", now=T_BEFORE)
        self.assertEqual(record.session_id, "gw-ref-1")
        self.assertEqual(record.subject, "alice")

    def test_validate_at_the_expiry_instant_is_expired_fail_closed(self):
        with self.assertRaises(SessionInvalidError) as ctx:
            self.store.validate("gw-ref-1", now=T_AT)
        self.assertEqual(ctx.exception.reason, "expired")

    def test_validate_after_expiry_is_expired(self):
        with self.assertRaises(SessionInvalidError) as ctx:
            self.store.validate("gw-ref-1", now=T_AFTER)
        self.assertEqual(ctx.exception.reason, "expired")
        self.assertIn("expired_at", ctx.exception.detail)

    def test_validate_after_revocation_is_revoked_with_reason(self):
        self.store.revoke("gw-ref-1", actor="admin", reason="device lost", now=T_BEFORE)
        with self.assertRaises(SessionInvalidError) as ctx:
            self.store.validate("gw-ref-1", now=T_BEFORE + timedelta(seconds=1))
        self.assertEqual(ctx.exception.reason, "revoked")
        self.assertEqual(ctx.exception.detail, "device lost")

    def test_validate_unknown_id_raises_unknown(self):
        with self.assertRaises(SessionUnknownError):
            self.store.validate("missing-ref", now=T0)

    def test_is_active_at_boundary_semantics(self):
        self.assertTrue(self.record.is_active_at(T_BEFORE))
        self.assertFalse(self.record.is_active_at(T_AT))  # boundary: expired
        self.assertFalse(self.record.is_active_at(T_AFTER))
        with self.assertRaises(SessionValidationError):
            self.record.is_active_at("2026-12-20T12:00:00")  # naive

    def test_get_is_the_raw_view_and_does_not_judge_validity(self):
        expired = self.store.get("gw-ref-1")  # after T_AFTER it still exists
        self.assertEqual(expired.session_id, "gw-ref-1")


class RevokeTests(StoreTestBase):
    def setUp(self):
        super().setUp()
        self.store = self.make_store()
        self.record, _ = self.store.create("alice", "gw-ref-1", 3600, now=T0)

    def test_revoke_is_immediate_and_audited(self):
        revoked = self.store.revoke(
            "gw-ref-1", actor="admin", reason="user logout", now=T_BEFORE
        )
        self.assertEqual(revoked.revoked_at, T_BEFORE.isoformat())
        self.assertEqual(revoked.revocation_reason, "user logout")
        self.assertFalse(revoked.is_active_at(T_BEFORE + timedelta(microseconds=1)))
        events = [e for e in self.store.events() if e.event == "session_revoked"]
        self.assertEqual(len(events), 1)
        event = events[0]
        self.assertEqual(event.actor, "admin")
        self.assertEqual(event.session_id, "gw-ref-1")
        self.assertEqual(event.details["subject"], "alice")
        self.assertEqual(event.details["revocation_reason"], "user logout")

    def test_revoke_unknown_id_is_refused_and_audited(self):
        with self.assertRaises(SessionUnknownError):
            self.store.revoke("missing-ref", actor="admin", reason="cleanup", now=T0)
        refusals = [e for e in self.store.events()
                    if e.event == "session_revoke_refused"]
        self.assertEqual(len(refusals), 1)
        refusal = refusals[0]
        self.assertIsNone(refusal.session_id)  # F-4 style: id in details
        self.assertEqual(refusal.details["reason"], "session_not_found")
        self.assertEqual(refusal.details["session_id"], "missing-ref")

    def test_re_revoke_is_an_audited_noop_and_first_revocation_wins(self):
        first = self.store.revoke(
            "gw-ref-1", actor="admin", reason="first reason", now=T_BEFORE
        )
        again = self.store.revoke(
            "gw-ref-1", actor="admin", reason="second reason",
            now=T_BEFORE + timedelta(seconds=10),
        )
        self.assertEqual(again.revoked_at, first.revoked_at)
        self.assertEqual(again.revocation_reason, "first reason")
        noops = [e for e in self.store.events()
                 if e.event == "session_revoke_noop"]
        self.assertEqual(len(noops), 1)
        self.assertEqual(noops[0].details["reason"], "already_revoked")
        revocations = [e for e in self.store.events()
                       if e.event == "session_revoked"]
        self.assertEqual(len(revocations), 1)  # only the first one

    def test_revocation_requires_actor_and_reason(self):
        with self.assertRaises(SessionValidationError):
            self.store.revoke("gw-ref-1", actor="", reason="x", now=T0)
        with self.assertRaises(SessionValidationError):
            self.store.revoke("gw-ref-1", actor=None, reason="x", now=T0)
        with self.assertRaises(SessionValidationError):
            self.store.revoke("gw-ref-1", actor="admin", reason="", now=T0)
        with self.assertRaises(SessionValidationError):
            self.store.revoke("gw-ref-1", actor="admin", reason=None, now=T0)
        with self.assertRaises(SessionValidationError):
            self.store.revoke("gw-ref-1", actor="admin", reason="   ", now=T0)
        # Nothing was revoked and no revocation was audited: input
        # validation happens before any transaction (established store
        # style); the session stays active.
        self.assertTrue(self.store.get("gw-ref-1").is_active_at(T_BEFORE))
        revocation_events = [
            e for e in self.store.events()
            if e.event.startswith("session_revoke")
        ]
        self.assertEqual(revocation_events, [])


class RevokeAllTests(StoreTestBase):
    def setUp(self):
        super().setUp()
        self.store = self.make_store()
        self.store.create("alice", "ref-a", 3600, now=T0)
        self.store.create("alice", "ref-b", 7200, now=T0)
        self.store.create("alice", "ref-c", 1800, device_label="old-phone", now=T0)
        self.store.create("bob", "ref-d", 3600, now=T0)

    def test_revoke_all_revokes_only_active_sessions_per_session(self):
        self.store.revoke("ref-c", actor="admin", reason="already gone", now=T0)
        revoked = self.store.revoke_all_for_subject(
            "alice", actor="admin", reason="account lock", now=T_BEFORE
        )
        self.assertEqual([r.session_id for r in revoked], ["ref-a", "ref-b"])
        for record in revoked:
            self.assertEqual(record.revocation_reason, "account lock")
            self.assertEqual(record.revoked_at, T_BEFORE.isoformat())
        # bob's session and the pre-revoked session are untouched.
        self.assertIsNone(self.store.get("ref-d").revoked_at)
        self.assertEqual(
            self.store.get("ref-c").revocation_reason, "already gone"
        )

    def test_revoke_all_is_audited_per_session_with_a_summary(self):
        self.store.revoke_all_for_subject(
            "alice", actor="admin", reason="account lock", now=T_BEFORE
        )
        events = list(self.store.events(limit=100))
        revoked_events = [e for e in events if e.event == "session_revoked"]
        self.assertEqual(len(revoked_events), 3)
        self.assertEqual(
            sorted(e.session_id for e in revoked_events),
            ["ref-a", "ref-b", "ref-c"],
        )
        for event in revoked_events:
            self.assertEqual(event.actor, "admin")
            self.assertEqual(event.details["bulk"], True)
            self.assertEqual(event.details["revocation_reason"], "account lock")
        summaries = [e for e in events if e.event == "session_revoke_all"]
        self.assertEqual(len(summaries), 1)
        self.assertEqual(summaries[0].details["subject"], "alice")
        self.assertEqual(summaries[0].details["revoked_count"], 3)

    def test_revoke_all_with_no_active_sessions_is_audited(self):
        self.store.revoke_all_for_subject(
            "alice", actor="admin", reason="lock", now=T0
        )
        before = len([e for e in self.store.events()
                      if e.event == "session_revoke_all"])
        revoked = self.store.revoke_all_for_subject(
            "alice", actor="admin", reason="lock again", now=T_BEFORE
        )
        self.assertEqual(revoked, ())
        after = [e for e in self.store.events()
                 if e.event == "session_revoke_all"]
        self.assertEqual(len(after), before + 1)
        self.assertEqual(after[0].details["revoked_count"], 0)

    def test_revoke_all_for_unknown_subject_is_audited_summary_only(self):
        revoked = self.store.revoke_all_for_subject(
            "nobody", actor="admin", reason="lock", now=T0
        )
        self.assertEqual(revoked, ())
        summaries = [e for e in self.store.events()
                     if e.event == "session_revoke_all"]
        self.assertEqual(len(summaries), 1)
        self.assertEqual(summaries[0].details["revoked_count"], 0)


class InventoryTests(StoreTestBase):
    def setUp(self):
        super().setUp()
        self.store = self.make_store()
        self.store.create("alice", "ref-1", 3600, device_label="phone", now=T0)
        self.store.create("alice", "ref-2", 60, now=T0)                       # expires first
        self.store.create("bob", "ref-3", 3600, now=T0)
        self.store.create("alice", "ref-4", 7200, now=T0)
        self.store.revoke("ref-4", actor="admin", reason="cleanup", now=T_BEFORE)

    def test_list_by_subject_returns_active_and_revoked_newest_first(self):
        records = self.store.list_by_subject("alice")
        self.assertEqual([r.session_id for r in records], ["ref-4", "ref-2", "ref-1"])
        self.assertEqual(records[0].revocation_reason, "cleanup")

    def test_list_active_excludes_revoked_and_expired(self):
        active = self.store.list_active(now=T_BEFORE)
        self.assertEqual(
            {r.session_id for r in active}, {"ref-1", "ref-3"}
        )
        # At/after ref-2's expiry only ref-1 and ref-3 remain — and after
        # ref-1/ref-3 expire, nothing is active.
        self.assertEqual(self.store.list_active(now=T_AFTER), ())

    def test_events_filtering(self):
        events = self.store.events(session_id="ref-1")
        self.assertTrue(all(e.session_id == "ref-1" for e in events))
        self.assertEqual(
            [e.event for e in events], ["session_created"]
        )
        with self.assertRaises(SessionValidationError):
            self.store.events(limit=0)
        with self.assertRaises(SessionValidationError):
            self.store.events(limit=True)


class BoundaryTests(StoreTestBase):
    """Session validity gates AUTHENTICATION; capabilities are untouched."""

    def test_capability_model_is_orthogonal_to_session_state(self):
        store = self.make_store()
        store.create("media-admin", "ref-1", 3600, now=T0)
        self.assertTrue(is_allowed({"media_administrator"}, "media", "stream"))
        store.revoke_all_for_subject(
            "media-admin", actor="admin", reason="lock", now=T_BEFORE
        )
        # Revoking every session does not change what the ROLE may do:
        self.assertTrue(is_allowed({"media_administrator"}, "media", "stream"))
        self.assertFalse(
            is_allowed({"media_administrator"}, "backup", "view_own_files")
        )
        # And an expired session likewise changes nothing in the model.
        self.assertFalse(
            is_allowed(["general_backup_user"], "backup", "access_another_users_files")
        )

    def test_session_state_never_grants_anything(self):
        # A valid session is not a capability: the model is unchanged by
        # creation, expiry, or revocation.
        store = self.make_store()
        before = is_allowed(["general_media_user"], "media", "approve_requests")
        store.create("gm-user", "ref-1", 3600, now=T0)
        after_create = is_allowed(["general_media_user"], "media", "approve_requests")
        store.revoke("ref-1", actor="admin", reason="logout", now=T_BEFORE)
        after_revoke = is_allowed(["general_media_user"], "media", "approve_requests")
        self.assertFalse(before)
        self.assertFalse(after_create)
        self.assertFalse(after_revoke)


class RecordTests(unittest.TestCase):
    def test_to_dict_shape(self):
        record = SessionRecord(
            session_id="ref",
            subject="alice",
            device_label=None,
            created_at=T0.isoformat(),
            expires_at=T1.isoformat(),
            revoked_at=None,
            revocation_reason=None,
        )
        self.assertEqual(
            record.to_dict(),
            {
                "session_id": "ref",
                "subject": "alice",
                "device_label": None,
                "created_at": T0.isoformat(),
                "expires_at": T1.isoformat(),
                "revoked_at": None,
                "revocation_reason": None,
            },
        )

    def test_records_are_immutable(self):
        record = SessionRecord(
            session_id="ref", subject="a", device_label=None,
            created_at=T0.isoformat(), expires_at=T1.isoformat(),
            revoked_at=None, revocation_reason=None,
        )
        with self.assertRaises(Exception):
            record.subject = "b"


class PublicSurfaceTests(unittest.TestCase):
    def test_sessions_exports_resolve(self):
        import identity
        for name in identity.__all__:
            self.assertTrue(
                hasattr(identity, name),
                f"identity.__all__ advertises missing name {name!r}",
            )
        self.assertIn("SessionStore", identity.__all__)
        self.assertIn("SessionRecord", identity.__all__)
        self.assertIn("SessionInvalidError", identity.__all__)


if __name__ == "__main__":
    unittest.main()
