"""Unit tests for the NotificationStore (SPR2-A7-03, ``notification-schema`` v1).

Covers: the dedicated-database open contract with N1/N2 zero-write refusal
parity (byte-identical refusals, stable repeated opens, atomic recovery
DDL), emission with dedup/coalescing, the acknowledgement lifecycle with
actor authorization, resolution, filtered listing, the audit trail, and
redaction through the store path.
"""

from __future__ import annotations

import dataclasses
import hashlib
import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from uuid import uuid4

from monitoring import (
    SCHEMA_STATEMENTS,
    SCHEMA_VERSION,
    AlertSeverity,
    Audience,
    FiredAlert,
    NotificationNotFound,
    NotificationParam,
    NotificationPermissionError,
    NotificationRecord,
    NotificationSchemaError,
    NotificationState,
    NotificationStateError,
    NotificationStore,
    NotificationValidationError,
    alerts as alerts_module,
)


def make_test_db_path(prefix="notifications"):
    """Unique DB path in the gitignored workspace tmp/ dir (storage style)."""
    workspace_tmp = Path(__file__).resolve().parent.parent.parent / "tmp" / "spr2-a7-03-tests"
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


def stale_backup_alert(code="backup_stale", source="backup",
                       window=600, folder="family-photos"):
    return FiredAlert(
        code=code,
        severity=AlertSeverity.WARNING,
        source=source,
        template="Backup for '{folder}' is stale ({age_hours} h)",
        params=(
            NotificationParam(name="folder", value=folder, sensitive=True),
            NotificationParam(name="age_hours", value="96.5"),
        ),
        dedup_window_seconds=window,
        detail="stale backup",
    )


def with_detail_param(alert, detail):
    """The emitter-path shape of ``alert``: a sensitive ``detail`` param plus
    the `` detail={detail}`` template suffix (emitters._build_alert)."""
    return dataclasses.replace(
        alert,
        template=alert.template + " detail={detail}",
        params=alert.params + (
            NotificationParam(name="detail", value=detail, sensitive=True),
        ),
    )


T0 = "2026-12-20T12:00:00+00:00"
T1 = "2026-12-20T12:05:00+00:00"    # +5 min (within a 600 s window)
T2 = "2026-12-20T12:20:00+00:00"    # +20 min (outside a 600 s window)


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


class SchemaTests(StoreTestBase):
    def test_fresh_database_gets_schema_v1(self):
        store = NotificationStore(self.path)
        self.assertEqual(store.SCHEMA_VERSION, SCHEMA_VERSION)
        self.assertEqual(store.authorized_actors, ("admin",))
        self.assertEqual(
            set(_tables(self.path)),
            {"schema_version", "notifications", "audit_events"},
        )
        with closing(sqlite3.connect(str(self.path))) as conn:
            version = conn.execute(
                "SELECT version FROM schema_version LIMIT 1"
            ).fetchone()[0]
        self.assertEqual(version, 1)

    def test_non_sqlite_file_is_refused_without_modification(self):
        Path(self.path).write_bytes(b"this is not a database at all")
        before_hash = _file_sha256(self.path)
        with self.assertRaises(NotificationSchemaError):
            NotificationStore(self.path)
        self.assertEqual(_file_sha256(self.path), before_hash)

    def test_foreign_database_is_refused_zero_write_and_stable(self):
        with closing(sqlite3.connect(str(self.path))) as conn:
            conn.execute("CREATE TABLE user_notes (id INTEGER PRIMARY KEY, note TEXT)")
            conn.execute("INSERT INTO user_notes VALUES (1, 'precious foreign data')")
            conn.commit()
        before_hash = _file_sha256(self.path)
        before_tables = _tables(self.path)
        with self.assertRaises(NotificationSchemaError):
            NotificationStore(self.path)
        self.assertEqual(_file_sha256(self.path), before_hash,
                         "refused open wrote to the DB")
        self.assertEqual(_tables(self.path), before_tables)
        for _ in range(2):  # N1(d): repeated refused opens stay stable
            with self.assertRaises(NotificationSchemaError):
                NotificationStore(self.path)
        self.assertEqual(_file_sha256(self.path), before_hash)
        with closing(sqlite3.connect(str(self.path))) as conn:
            self.assertEqual(
                conn.execute("SELECT note FROM user_notes WHERE id = 1").fetchone()[0],
                "precious foreign data",
            )

    def test_v1_stamped_store_with_foreign_table_is_refused(self):
        NotificationStore(self.path)
        with closing(sqlite3.connect(str(self.path))) as conn:
            conn.execute("CREATE TABLE user_notes (id INTEGER PRIMARY KEY, note TEXT)")
            conn.commit()
        before_hash = _file_sha256(self.path)
        with self.assertRaises(NotificationSchemaError):
            NotificationStore(self.path)
        self.assertEqual(_file_sha256(self.path), before_hash)

    def test_wrong_version_stamp_is_refused(self):
        NotificationStore(self.path)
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
        with self.assertRaises(NotificationSchemaError) as ctx:
            NotificationStore(self.path)
        self.assertIn("version is 2, expected 1", str(ctx.exception))
        self.assertEqual(_file_sha256(self.path), before_hash)

    def test_name_colliding_wrong_shape_table_is_refused(self):
        with closing(sqlite3.connect(str(self.path))) as conn:
            conn.execute("CREATE TABLE notifications (a INTEGER, b TEXT)")
            conn.execute("INSERT INTO notifications VALUES (1, 'foreign')")
            conn.commit()
        before_hash = _file_sha256(self.path)
        before_tables = _tables(self.path)
        with self.assertRaises(NotificationSchemaError) as ctx:
            NotificationStore(self.path)
        self.assertIn("non-notification shape", str(ctx.exception))
        self.assertEqual(_file_sha256(self.path), before_hash)
        self.assertEqual(_tables(self.path), before_tables)

    def test_interrupted_v1_init_is_recovered_idempotently(self):
        with closing(sqlite3.connect(str(self.path))) as conn:
            for statement in SCHEMA_STATEMENTS[:2]:  # schema_version + notifications
                conn.execute(statement)
            conn.commit()
        store = NotificationStore(self.path)  # must complete, not refuse
        self.assertEqual(
            set(_tables(self.path)),
            {"schema_version", "notifications", "audit_events"},
        )
        record, created = store.emit(stale_backup_alert(), actor="backup-monitor", now=T0)
        self.assertTrue(created)

    def test_failed_recovery_is_atomic_and_raises_schema_error(self):
        Path(self.path).write_bytes(b"")
        broken = [
            SCHEMA_STATEMENTS[0],
            "CREATE TABLE this_statement_is_broken (",  # fails mid-recovery
        ]
        original = alerts_module.SCHEMA_STATEMENTS
        alerts_module.SCHEMA_STATEMENTS = broken
        try:
            with self.assertRaises(NotificationSchemaError):
                NotificationStore(self.path)
        finally:
            alerts_module.SCHEMA_STATEMENTS = original
        self.assertEqual(_tables(self.path), [], "partial DDL survived the refusal")
        store = NotificationStore(self.path)  # healthy open afterwards
        self.assertEqual(store.SCHEMA_VERSION, SCHEMA_VERSION)


class ActorAuthorizationTests(StoreTestBase):
    def test_string_authorized_actors_is_refused(self):
        with self.assertRaises(NotificationValidationError):
            NotificationStore(self.path, authorized_actors="admin")

    def test_empty_authorized_actors_is_refused(self):
        with self.assertRaises(NotificationValidationError):
            NotificationStore(self.path, authorized_actors=())

    def test_non_string_entries_are_refused(self):
        with self.assertRaises(NotificationValidationError):
            NotificationStore(self.path, authorized_actors=("admin", 7))

    def test_duplicates_are_collapsed(self):
        store = NotificationStore(self.path, authorized_actors=("admin", "admin"))
        self.assertEqual(store.authorized_actors, ("admin",))


class EmitTests(StoreTestBase):
    def test_emit_creates_an_active_record_with_count_one(self):
        store = NotificationStore(self.path)
        record, created = store.emit(stale_backup_alert(), actor="backup-monitor", now=T0)
        self.assertTrue(created)
        self.assertEqual(record.id, 1)
        self.assertIs(record.state, NotificationState.ACTIVE)
        self.assertEqual(record.count, 1)
        self.assertIsNone(record.ack_by)
        self.assertIsNone(record.ack_at)
        self.assertEqual(record.created_at, T0)
        self.assertEqual(record.updated_at, T0)
        self.assertEqual(store.get(1).to_dict(), record.to_dict())  # F-6 parity

    def test_emit_within_window_coalesces_count(self):
        store = NotificationStore(self.path)
        store.emit(stale_backup_alert(window=600), actor="backup-monitor", now=T0)
        second, created = store.emit(stale_backup_alert(window=600),
                                     actor="backup-monitor", now=T1)
        self.assertFalse(created)
        self.assertEqual(second.count, 2)
        self.assertEqual(second.created_at, T0)  # first occurrence preserved
        self.assertEqual(second.updated_at, T1)
        self.assertEqual(store.get(1).count, 2)

    def test_emit_coalescing_preserves_first_created_at_and_bumps_count(self):
        """Renamed (SPR2-A8-15 L-A): coalescing keeps the identity params
        (they ARE the record's identity, M1) — count/updated_at advance."""
        store = NotificationStore(self.path)
        store.emit(stale_backup_alert(window=600), actor="backup-monitor", now=T0)
        newer = stale_backup_alert(window=600, folder="family-photos")  # identical params
        second, created = store.emit(newer, actor="backup-monitor", now=T1)
        self.assertFalse(created)
        self.assertEqual(second.count, 2)
        self.assertEqual(second.updated_at, T1)

    def test_different_target_params_never_coalesce(self):
        """M1 (SPR2-A7-05): dedup discriminates on the persisted identity
        params — same code+source but a different target is a distinct
        record; one alert can never swallow another."""
        store = NotificationStore(self.path)
        first, created_a = store.emit(
            stale_backup_alert(window=0), actor="backup-monitor", now=T0)
        second, created_b = store.emit(
            stale_backup_alert(window=0, folder="pc-documents"),
            actor="backup-monitor", now=T0)
        self.assertTrue(created_a)
        self.assertTrue(created_b)
        self.assertNotEqual(first.id, second.id)
        self.assertEqual(len(store.list()), 2)
        # each record keeps its own target params (nothing overwritten)
        self.assertEqual(
            {p.name: p.value for p in store.get(first.id).params}["folder"],
            "family-photos")
        self.assertEqual(
            {p.name: p.value for p in store.get(second.id).params}["folder"],
            "pc-documents")

    def test_emit_outside_the_window_creates_a_new_record(self):
        store = NotificationStore(self.path)
        first, _ = store.emit(stale_backup_alert(window=600), actor="backup-monitor", now=T0)
        second, created = store.emit(stale_backup_alert(window=600),
                                     actor="backup-monitor", now=T2)
        self.assertTrue(created)
        self.assertNotEqual(second.id, first.id)
        self.assertEqual(second.count, 1)
        self.assertEqual(store.get(first.id).count, 1)  # old record untouched

    def test_same_instant_repeats_coalesce_with_window_zero(self):
        store = NotificationStore(self.path)
        store.emit(stale_backup_alert(window=0), actor="backup-monitor", now=T0)
        second, created = store.emit(stale_backup_alert(window=0),
                                     actor="backup-monitor", now=T0)
        self.assertFalse(created)
        self.assertEqual(second.count, 2)

    def test_detail_param_never_splits_the_coalesce_identity(self):
        """SPR2-A8-15 L-B (red-first): a ``detail`` param is audit flavor the
        matrix path can never produce — it must not split the coalesce.
        Same event through both paths at one instant ⇒ ONE record, and the
        detail survives a later detail-less (matrix-shaped) repeat."""
        store = NotificationStore(self.path)
        plain = stale_backup_alert(window=0)  # matrix-shaped: no detail param
        with_detail = with_detail_param(plain, "nightly sweep observed")
        first, created_a = store.emit(plain, actor="backup-monitor", now=T0)
        second, created_b = store.emit(with_detail, actor="backup-monitor", now=T0)
        self.assertTrue(created_a)
        self.assertFalse(created_b, "detail param must not split the identity (L-B)")
        self.assertEqual(second.id, first.id)
        self.assertEqual(second.count, 2)
        persisted = {p.name: p for p in store.get(first.id).params}
        self.assertEqual(persisted["detail"].value, "nightly sweep observed")
        self.assertTrue(persisted["detail"].sensitive)
        # the detail renders for admins (template follows the richer params)
        self.assertIn("nightly sweep observed", second.render(Audience.ADMIN))
        self.assertNotIn("nightly sweep observed", second.render(Audience.GENERAL))
        # reverse direction: a later detail-less repeat coalesces and the
        # record stays readable with its detail (never a corrupt row)
        third, created_c = store.emit(plain, actor="backup-monitor", now=T0)
        self.assertFalse(created_c)
        self.assertEqual(third.count, 3)
        self.assertEqual(len(store.list()), 1)
        self.assertEqual(
            {p.name: p.value for p in store.get(first.id).params}["detail"],
            "nightly sweep observed")

    def test_detail_first_then_detail_less_repeat_stays_readable(self):
        """L-B: emitter-shaped record first (its template references
        ``{detail}``), matrix-shaped repeat second — the coalesce must not
        persist params that no longer cover the stored template."""
        store = NotificationStore(self.path)
        plain = stale_backup_alert(window=0)
        with_detail = with_detail_param(plain, "first observation")
        first, created_a = store.emit(with_detail, actor="backup-monitor", now=T0)
        second, created_b = store.emit(plain, actor="backup-monitor", now=T0)
        self.assertTrue(created_a)
        self.assertFalse(created_b)
        self.assertEqual(second.id, first.id)
        self.assertEqual(second.count, 2)
        reread = store.get(first.id)  # raises if the row were corrupt
        self.assertIn("first observation", reread.render(Audience.ADMIN))

    def test_newest_detail_wins_when_both_carry_one(self):
        store = NotificationStore(self.path)
        plain = stale_backup_alert(window=0)
        store.emit(with_detail_param(plain, "old"), actor="backup-monitor", now=T0)
        record, created = store.emit(with_detail_param(plain, "new"),
                                     actor="backup-monitor", now=T0)
        self.assertFalse(created)
        self.assertEqual({p.name: p.value for p in record.params}["detail"], "new")

    def test_replaced_detail_is_kept_in_the_coalesce_audit_as_sensitive(self):
        """SPR2-A8-21 F-5: newest detail wins on the record, but the replaced
        detail is never lost — the coalesce audit row carries it, flagged
        sensitive (the same flag the param itself carries)."""
        store = NotificationStore(self.path)
        plain = stale_backup_alert(window=0)
        first, _ = store.emit(with_detail_param(plain, "ERR-A disk full"),
                              actor="backup-monitor", now=T0)
        store.emit(with_detail_param(plain, "ERR-B auth failed"),
                   actor="backup-monitor", now=T0)
        coalesced = [e for e in store.events(notification_id=first.id)
                     if e.event == "notification_coalesced"]
        self.assertEqual(len(coalesced), 1)
        self.assertEqual(coalesced[0].details["replaced_detail"],
                         {"name": "detail", "value": "ERR-A disk full",
                          "sensitive": True})
        self.assertEqual(
            {p.name: p.value for p in store.get(first.id).params}["detail"],
            "ERR-B auth failed")

    def test_coalesce_without_a_replaced_detail_adds_no_audit_copy(self):
        store = NotificationStore(self.path)
        plain = stale_backup_alert(window=0)
        first, _ = store.emit(with_detail_param(plain, "kept"),
                              actor="backup-monitor", now=T0)
        store.emit(plain, actor="backup-monitor", now=T0)                 # kept
        store.emit(with_detail_param(plain, "kept"),
                   actor="backup-monitor", now=T0)                        # same
        for event in store.events(notification_id=first.id):
            self.assertNotIn("replaced_detail", event.details)

    def test_target_params_still_split_the_identity_after_LB(self):
        """L-B excludes only 'detail' — target identity is untouched (M1)."""
        store = NotificationStore(self.path)
        first, _ = store.emit(stale_backup_alert(window=0),
                              actor="backup-monitor", now=T0)
        other_target = stale_backup_alert(window=0, folder="pc-documents")
        second, created = store.emit(other_target, actor="backup-monitor", now=T0)
        self.assertTrue(created)
        self.assertNotEqual(second.id, first.id)

    def test_acknowledged_records_are_not_coalesced(self):
        store = NotificationStore(self.path)
        first, _ = store.emit(stale_backup_alert(window=600), actor="backup-monitor", now=T0)
        store.ack(first.id, actor="admin", now=T1)
        second, created = store.emit(stale_backup_alert(window=600),
                                     actor="backup-monitor", now="2026-12-20T12:06:00+00:00")
        self.assertTrue(created)  # no active record within the window → new cycle
        self.assertNotEqual(second.id, first.id)

    def test_different_code_or_source_are_separate_records(self):
        store = NotificationStore(self.path)
        store.emit(stale_backup_alert(), actor="backup-monitor", now=T0)
        other_source, created = store.emit(
            stale_backup_alert(source="backup-second"), actor="backup-monitor", now=T1
        )
        self.assertTrue(created)
        other_code, created = store.emit(
            stale_backup_alert(code="backup_stale_two"), actor="backup-monitor", now=T1
        )
        self.assertTrue(created)

    def test_emit_requires_an_actor(self):
        store = NotificationStore(self.path)
        for bad in (None, "", "   "):
            with self.subTest(actor=bad):
                with self.assertRaises(NotificationValidationError):
                    store.emit(stale_backup_alert(), actor=bad, now=T0)

    def test_emit_requires_a_timezone_aware_now(self):
        store = NotificationStore(self.path)
        with self.assertRaises(NotificationValidationError):
            store.emit(stale_backup_alert(), actor="x", now="2026-12-20T12:00:00")
        with self.assertRaises(NotificationValidationError):
            store.emit(stale_backup_alert(), actor="x", now="not-a-time")

    def test_emit_audit_trail_has_no_sensitive_params(self):
        store = NotificationStore(self.path)
        store.emit(stale_backup_alert(folder="family-photos"),
                   actor="backup-monitor", now=T0)
        store.emit(stale_backup_alert(folder="family-photos"),
                   actor="backup-monitor", now=T1)
        events = store.events()
        self.assertEqual(
            [event.event for event in events],
            ["notification_coalesced", "notification_emitted"],
        )
        for event in events:
            encoded = json.dumps(event.details)
            self.assertNotIn("family-photos", encoded,
                             "audit details must not duplicate sensitive params")

    def test_emit_refuses_non_fired_alerts(self):
        store = NotificationStore(self.path)
        with self.assertRaises(TypeError):
            store.emit("not an alert", actor="x", now=T0)


class AckLifecycleTests(StoreTestBase):
    def setUp(self):
        super().setUp()
        self.store = NotificationStore(self.path, authorized_actors=("admin", "oncall"))
        self.record, _ = self.store.emit(stale_backup_alert(), actor="backup-monitor",
                                         now=T0)

    def test_ack_by_authorized_actor(self):
        acked = self.store.ack(self.record.id, actor="admin", now=T1)
        self.assertIs(acked.state, NotificationState.ACKNOWLEDGED)
        self.assertEqual(acked.ack_by, "admin")
        self.assertEqual(acked.ack_at, T1)
        self.assertEqual(self.store.get(self.record.id).state,
                         NotificationState.ACKNOWLEDGED)

    def test_ack_by_second_authorized_actor(self):
        acked = self.store.ack(self.record.id, actor="oncall", now=T1)
        self.assertEqual(acked.ack_by, "oncall")

    def test_ack_requires_an_actor(self):
        for bad in (None, "", "   "):
            with self.subTest(actor=bad):
                with self.assertRaises(NotificationValidationError):
                    self.store.ack(self.record.id, actor=bad)

    def test_ack_by_unauthorized_actor_is_refused_and_audited(self):
        with self.assertRaises(NotificationPermissionError):
            self.store.ack(self.record.id, actor="random-user", now=T1)
        events = self.store.events()
        self.assertEqual(events[0].event, "notification_ack_refused")
        self.assertEqual(events[0].actor, "random-user")
        self.assertEqual(events[0].details["reason"], "actor_not_authorized")
        self.assertIsNone(events[0].notification_id)
        self.assertEqual(
            self.store.get(self.record.id).state, NotificationState.ACTIVE
        )

    def test_ack_unknown_notification_is_refused_and_audited(self):
        with self.assertRaises(NotificationNotFound):
            self.store.ack(999, actor="admin", now=T1)
        events = self.store.events()
        self.assertEqual(events[0].event, "notification_ack_refused")
        self.assertEqual(events[0].details["reason"], "notification_not_found")
        self.assertEqual(events[0].details["notification_id"], 999)

    def test_repeated_ack_is_a_no_op_and_audited(self):
        self.store.ack(self.record.id, actor="admin", now=T1)
        again = self.store.ack(self.record.id, actor="admin", now=T2)
        self.assertEqual(again.ack_at, T1)  # unchanged
        self.assertEqual(
            self.store.events()[0].event, "notification_ack_noop"
        )

    def test_ack_on_resolved_record_is_refused(self):
        self.store.resolve(self.record.id, actor="admin", now=T1)
        with self.assertRaises(NotificationStateError):
            self.store.ack(self.record.id, actor="admin", now=T2)


class ResolveLifecycleTests(StoreTestBase):
    def setUp(self):
        super().setUp()
        self.store = NotificationStore(self.path, authorized_actors=("admin",))
        self.record, _ = self.store.emit(stale_backup_alert(), actor="backup-monitor",
                                         now=T0)

    def test_resolve_from_active(self):
        resolved = self.store.resolve(self.record.id, actor="admin", now=T1)
        self.assertIs(resolved.state, NotificationState.RESOLVED)
        self.assertIsNone(resolved.ack_by)  # direct resolution, never acked

    def test_resolve_from_acknowledged(self):
        self.store.ack(self.record.id, actor="admin", now=T1)
        resolved = self.store.resolve(self.record.id, actor="admin", now=T2)
        self.assertIs(resolved.state, NotificationState.RESOLVED)
        self.assertEqual(resolved.ack_by, "admin")  # ack stamps preserved

    def test_resolve_requires_authorized_actor(self):
        with self.assertRaises(NotificationPermissionError):
            self.store.resolve(self.record.id, actor="nobody", now=T1)
        events = self.store.events()
        self.assertEqual(events[0].event, "notification_resolve_refused")

    def test_resolve_unknown_notification_is_refused(self):
        with self.assertRaises(NotificationNotFound):
            self.store.resolve(999, actor="admin", now=T1)

    def test_repeated_resolve_is_a_no_op_and_audited(self):
        self.store.resolve(self.record.id, actor="admin", now=T1)
        again = self.store.resolve(self.record.id, actor="admin", now=T2)
        self.assertIs(again.state, NotificationState.RESOLVED)
        self.assertEqual(
            self.store.events()[0].event, "notification_resolve_noop"
        )


class ListAndReadTests(StoreTestBase):
    def _seed(self):
        store = NotificationStore(self.path, authorized_actors=("admin",))
        records = []
        for index, (severity, source, code) in enumerate([
            (AlertSeverity.INFO, "storage", "drive_attached"),
            (AlertSeverity.WARNING, "backup", "backup_stale"),
            (AlertSeverity.CRITICAL, "storage", "storage_capacity_critical"),
            (AlertSeverity.WARNING, "media", "download_paused"),
        ]):
            alert = FiredAlert(
                code=code, severity=severity, source=source,
                template=f"event {index}",
            )
            record, _ = store.emit(alert, actor=f"emitter-{index}", now=T0)
            records.append(record)
        return store, records

    def test_list_without_filters_is_newest_first(self):
        store, records = self._seed()
        listed = store.list()
        self.assertEqual([item.id for item in listed], [4, 3, 2, 1])

    def test_list_filters_by_severity_source_and_state(self):
        store, records = self._seed()
        self.assertEqual(
            [item.code for item in store.list(severity=AlertSeverity.WARNING)],
            ["download_paused", "backup_stale"],
        )
        self.assertEqual(
            [item.code for item in store.list(source="storage")],
            ["storage_capacity_critical", "drive_attached"],
        )
        self.assertEqual(
            [item.code for item in store.list(state=NotificationState.ACTIVE)],
            ["download_paused", "storage_capacity_critical", "backup_stale",
             "drive_attached"],
        )
        store.ack(records[0].id, actor="admin", now=T1)
        self.assertEqual(
            [item.id for item in store.list(state=NotificationState.ACKNOWLEDGED)],
            [records[0].id],
        )
        combined = store.list(severity=AlertSeverity.WARNING, source="backup",
                              state=NotificationState.ACTIVE)
        self.assertEqual([item.code for item in combined], ["backup_stale"])

    def test_list_limit(self):
        store, records = self._seed()
        self.assertEqual(len(store.list(limit=2)), 2)
        with self.assertRaises(NotificationValidationError):
            store.list(limit=0)

    def test_list_refuses_invalid_filters(self):
        store, records = self._seed()
        with self.assertRaises(NotificationValidationError):
            store.list(severity="warning")
        with self.assertRaises(NotificationValidationError):
            store.list(state="active")

    def test_get_unknown_id_raises_not_found(self):
        store, _ = self._seed()
        with self.assertRaises(NotificationNotFound):
            store.get(999)

    def test_events_filtering(self):
        store, records = self._seed()
        by_record = store.events(notification_id=records[0].id)
        self.assertEqual(
            [event.event for event in by_record], ["notification_emitted"]
        )
        self.assertEqual(
            [event.event for event in store.events(category="notifications")],
            ["notification_emitted"] * 4,
        )


class CorruptDataTests(StoreTestBase):
    """Persisted corruption is surfaced loudly, never silently accepted (F-1)."""

    def test_corrupt_params_json_is_refused_on_read(self):
        store = NotificationStore(self.path)
        store.emit(stale_backup_alert(), actor="backup-monitor", now=T0)
        with closing(sqlite3.connect(str(self.path))) as conn:
            conn.execute("UPDATE notifications SET params = 'not-json' WHERE id = 1")
            conn.commit()
        with self.assertRaises(NotificationValidationError):
            store.get(1)
        with self.assertRaises(NotificationValidationError):
            store.list()

    def test_state_invariants_are_enforced_on_read(self):
        store = NotificationStore(self.path)
        store.emit(stale_backup_alert(), actor="backup-monitor", now=T0)
        with closing(sqlite3.connect(str(self.path))) as conn:
            # acknowledged without stamps — impossible through the API
            conn.execute(
                "UPDATE notifications SET state = 'acknowledged', ack_by = NULL,"
                " ack_at = NULL WHERE id = 1"
            )
            conn.commit()
        with self.assertRaises(NotificationValidationError):
            store.get(1)

    def test_corrupt_timestamp_is_refused_on_read(self):
        store = NotificationStore(self.path)
        store.emit(stale_backup_alert(), actor="backup-monitor", now=T0)
        with closing(sqlite3.connect(str(self.path))) as conn:
            conn.execute("UPDATE notifications SET created_at = 'garbage' WHERE id = 1")
            conn.commit()
        with self.assertRaises(NotificationValidationError):
            store.get(1)


class RedactionThroughStoreTests(StoreTestBase):
    def test_sensitive_params_survive_the_store_and_render_redacted(self):
        store = NotificationStore(self.path)
        record, _ = store.emit(
            stale_backup_alert(folder="/mnt/backup/alice-photos"),
            actor="backup-monitor", now=T0,
        )
        fetched = store.get(record.id)
        self.assertEqual(fetched.render(Audience.ADMIN),
                         "Backup for '/mnt/backup/alice-photos' is stale (96.5 h)")
        rendered = fetched.render(Audience.GENERAL)
        self.assertNotIn("alice-photos", rendered)
        self.assertIn("[redacted]", rendered)
        self.assertEqual(
            rendered, "Backup for '[redacted]' is stale (96.5 h)"
        )


if __name__ == "__main__":
    unittest.main()
