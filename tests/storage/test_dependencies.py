"""Unit tests for the dependency registry (SPR2-A2-01, ARCHITECTURE §7.9).

Covers: dedicated-database open contract (refusals with zero writes), CRUD
(add / resolve / expire / remove / list-by-volume), natural-key dedupe,
validation, audit events, and the fail-closed rule that unknown-status
dependencies can never be resolved.
"""

from __future__ import annotations

import hashlib
import sqlite3
import tempfile
import unittest
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

from storage.dependencies import (
    DEPENDENCIES_SCHEMA_VERSION,
    DEPENDENCY_CATEGORIES,
    DEPENDENCY_SCHEMA_STAMP,
    DEPENDENCY_STATUSES,
    DependencyError,
    DependencyRecord,
    DependencyRegistry,
    DependencySchemaError,
    UnknownDependency,
    ValidationError,
)


def make_test_db_path(prefix="dependencies"):
    """Unique DB path in a gitignored workspace tmp dir (or OS temp dir)."""
    workspace_tmp = Path(__file__).resolve().parent.parent.parent / "tmp" / "spr2-a2-01-tests"
    token = uuid.uuid4().hex[:12]
    try:
        workspace_tmp.mkdir(parents=True, exist_ok=True)
        return workspace_tmp / f"{prefix}-{token}.sqlite3"
    except OSError:
        return Path(tempfile.gettempdir()) / f"olympus-{prefix}-{token}.sqlite3"


NOW = "2026-12-20T10:00:00+00:00"


def make_record(
    volume_key="fs:test-volume-0001",
    category="active_write",
    owner="download-job-7",
    path="/srv/media/incomplete.iso",
    status="ok",
    last_seen=NOW,
    resolution_action="stop",
    **overrides,
):
    return DependencyRecord(
        category=category,
        owner=owner,
        volume_key=volume_key,
        status=status,
        last_seen=last_seen,
        path=path,
        resolution_action=resolution_action,
        **overrides,
    )


class DependencyRegistryTestBase(unittest.TestCase):
    def setUp(self):
        self.db_path = make_test_db_path()
        self.paths_to_clean = [self.db_path]
        self.registry = DependencyRegistry(self.db_path)

    def tearDown(self):
        for path in self.paths_to_clean:
            target = Path(str(path))
            for suffix in ("", "-journal", "-wal", "-shm"):
                candidate = Path(str(target) + suffix)
                if not candidate.exists():
                    continue
                last_error = None
                for _attempt in range(3):
                    try:
                        candidate.unlink()
                        last_error = None
                        break
                    except OSError as exc:
                        last_error = exc
                if last_error is not None:
                    self.fail(f"cleanup failed for {candidate}: {last_error}")

    def _register_default(self, **kwargs):
        record, created = self.registry.add(make_record(**kwargs), actor="test")
        return record, created


class SchemaTests(DependencyRegistryTestBase):
    def test_fresh_database_stamps_dependency_schema_v1(self):
        conn = sqlite3.connect(str(self.db_path))
        try:
            version = conn.execute("SELECT version FROM schema_version").fetchone()
            self.assertEqual(version[0], DEPENDENCIES_SCHEMA_VERSION)
            tables = {
                row[0]
                for row in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type = 'table'"
                )
            }
            self.assertIn("dependencies", tables)
            self.assertIn("audit_events", tables)
            self.assertEqual(
                tables - {"dependencies", "audit_events", "schema_version"},
                set(),
            )
        finally:
            conn.close()

    def test_fresh_database_records_initialization_audit_with_stamp(self):
        events = self.registry.events()
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]["event"], "dependency_registry_initialized")
        self.assertEqual(
            events[0]["details"]["schema_stamp"], DEPENDENCY_SCHEMA_STAMP
        )
        self.assertTrue(events[0]["details"]["dedicated_database"])

    def test_reopening_existing_database_does_not_reaudit_initialization(self):
        self._register_default()
        reopened = DependencyRegistry(self.db_path)
        init_events = [
            e for e in reopened.events() if e["event"] == "dependency_registry_initialized"
        ]
        self.assertEqual(len(init_events), 1)

    def test_foreign_table_refused_with_zero_writes(self):
        conn = sqlite3.connect(str(self.db_path))
        conn.execute("CREATE TABLE not_ours (x INTEGER)")
        conn.commit()
        conn.close()
        before = hashlib.sha256(self.db_path.read_bytes()).hexdigest()
        with self.assertRaises(DependencySchemaError):
            DependencyRegistry(self.db_path)
        after = hashlib.sha256(self.db_path.read_bytes()).hexdigest()
        self.assertEqual(before, after)

    def test_wrong_version_stamp_refused(self):
        # The v1 table's CHECK pins version=1, so simulate a foreign stamp by
        # replacing the table with a foreign-shaped schema_version holding 2.
        conn = sqlite3.connect(str(self.db_path))
        try:
            conn.executescript(
                """
                DROP TABLE schema_version;
                CREATE TABLE schema_version (
                    version    INTEGER NOT NULL PRIMARY KEY,
                    applied_at TEXT    NOT NULL
                );
                INSERT INTO schema_version (version, applied_at) VALUES (2, 'x');
                """
            )
            conn.commit()
        finally:
            conn.close()
        before = hashlib.sha256(self.db_path.read_bytes()).hexdigest()
        with self.assertRaises(DependencySchemaError):
            DependencyRegistry(self.db_path)
        after = hashlib.sha256(self.db_path.read_bytes()).hexdigest()
        self.assertEqual(before, after)

    def test_foreign_shape_with_own_table_names_refused(self):
        conn = sqlite3.connect(str(self.db_path))
        conn.execute("DROP TABLE audit_events")
        conn.execute("CREATE TABLE audit_events (totally_different TEXT)")
        conn.commit()
        conn.close()
        with self.assertRaises(DependencySchemaError):
            DependencyRegistry(self.db_path)

    def test_unreadable_file_refused(self):
        bogus = make_test_db_path(prefix="bogus")
        self.paths_to_clean.append(bogus)
        bogus.write_bytes(b"this is not a sqlite database at all, really")
        with self.assertRaises(DependencySchemaError):
            DependencyRegistry(bogus)

    def test_volume_registry_database_is_never_adopted(self):
        """The dedicated-DB rule: a volume-registry file is a foreign DB here."""
        from storage.registry import SCHEMA_DDL

        volume_db = make_test_db_path(prefix="volume-registry")
        self.paths_to_clean.append(volume_db)
        conn = sqlite3.connect(str(volume_db))
        conn.executescript(SCHEMA_DDL)
        conn.commit()
        conn.close()
        with self.assertRaises(DependencySchemaError):
            DependencyRegistry(volume_db)

    def test_foreign_view_refused_with_zero_writes(self):
        """F-6 (SPR2-A8-01): the dedicated-DB refusal covers views — any
        view is foreign and is refused up front with zero writes."""
        conn = sqlite3.connect(str(self.db_path))
        try:
            conn.execute("CREATE VIEW snooper AS SELECT 1 AS x")
            conn.commit()
        finally:
            conn.close()
        before = hashlib.sha256(self.db_path.read_bytes()).hexdigest()
        with self.assertRaises(DependencySchemaError) as ctx:
            DependencyRegistry(self.db_path)
        self.assertIn("views/triggers", str(ctx.exception))
        after = hashlib.sha256(self.db_path.read_bytes()).hexdigest()
        self.assertEqual(before, after)

    def test_own_named_view_refused_up_front(self):
        """F-6: even a view that merely NAMES itself like an own table is
        refused up front (previously this only surfaced later, less
        precisely, from the recovery DDL)."""
        conn = sqlite3.connect(str(self.db_path))
        try:
            conn.execute("DROP TABLE dependencies")
            conn.execute(
                "CREATE VIEW dependencies AS SELECT 1 AS id"
            )
            conn.commit()
        finally:
            conn.close()
        with self.assertRaises(DependencySchemaError) as ctx:
            DependencyRegistry(self.db_path)
        self.assertIn("views/triggers", str(ctx.exception))

    def test_foreign_trigger_refused_with_zero_writes(self):
        """F-6: the dedicated-DB refusal covers triggers — any trigger is
        foreign and is refused with zero writes."""
        conn = sqlite3.connect(str(self.db_path))
        try:
            conn.execute("CREATE TABLE base_t (x INTEGER)")
            conn.execute(
                "CREATE TRIGGER foreign_trigger AFTER INSERT ON base_t "
                "BEGIN SELECT 1; END"
            )
            conn.commit()
        finally:
            conn.close()
        before = hashlib.sha256(self.db_path.read_bytes()).hexdigest()
        with self.assertRaises(DependencySchemaError) as ctx:
            DependencyRegistry(self.db_path)
        self.assertIn("views/triggers", str(ctx.exception))
        after = hashlib.sha256(self.db_path.read_bytes()).hexdigest()
        self.assertEqual(before, after)


class RecordValidationTests(unittest.TestCase):
    def test_all_six_categories_accepted(self):
        for category in DEPENDENCY_CATEGORIES:
            record = make_record(category=category)
            self.assertEqual(record.category, category)

    def test_foreign_category_rejected(self):
        with self.assertRaises(ValidationError):
            make_record(category="active_watch")

    def test_status_whitelist(self):
        for status in DEPENDENCY_STATUSES:
            self.assertEqual(make_record(status=status).status, status)
        with self.assertRaises(ValidationError):
            make_record(status="fine")

    def test_owner_and_volume_key_required(self):
        with self.assertRaises(ValidationError):
            make_record(owner="  ")
        with self.assertRaises(ValidationError):
            make_record(volume_key="")

    def test_last_seen_must_be_tz_aware_iso(self):
        with self.assertRaises(ValidationError):
            make_record(last_seen="not-a-timestamp")
        with self.assertRaises(ValidationError):
            make_record(last_seen="2026-12-20T10:00:00")  # no offset
        self.assertEqual(make_record(last_seen=NOW).last_seen, NOW)

    def test_resolved_at_validated_when_present(self):
        with self.assertRaises(ValidationError):
            make_record(resolved_at="yesterday")

    def test_unknown_status_never_carries_resolution_stamp(self):
        """F-1 (SPR2-A8-01, Medium): status 'unknown' with resolved_at set
        must be refused at construction — the DATA layer of the fail-closed
        'unknown blocks' invariant.  Pre-fix this record was representable
        and stored by add()'s INSERT path."""
        with self.assertRaises(ValidationError):
            make_record(status="unknown", resolved_at="2026-12-20T09:00:00+00:00")

    def test_path_must_be_absolute_posix_without_traversal(self):
        with self.assertRaises(ValidationError):
            make_record(path="relative/path")
        with self.assertRaises(ValidationError):
            make_record(path="/srv/../etc/passwd")
        with self.assertRaises(ValidationError):
            make_record(path="C:\\srv\\media")
        self.assertEqual(
            make_record(path="/srv/media//").path, "/srv/media"
        )
        self.assertIsNone(make_record(path=None).path)

    def test_resolution_action_validated(self):
        with self.assertRaises(ValidationError):
            make_record(resolution_action="   ")
        self.assertEqual(
            make_record(resolution_action=" stop ").resolution_action, "stop"
        )

    def test_record_is_frozen(self):
        record = make_record()
        with self.assertRaises(Exception):
            record.status = "stale"  # type: ignore[misc]

    def test_to_dict_is_json_safe(self):
        import json

        payload = json.dumps(make_record().to_dict())
        self.assertIn("active_write", payload)


class CrudTests(DependencyRegistryTestBase):
    def test_add_returns_created_record_with_id_and_audits(self):
        record, created = self._register_default()
        self.assertTrue(created)
        self.assertEqual(record.dependency_id, 1)
        self.assertIsNotNone(record.created_at)
        events = self.registry.events(volume_key=record.volume_key)
        self.assertEqual(events[0]["event"], "dependency_added")
        self.assertEqual(events[0]["details"]["category"], "active_write")

    def test_readd_same_natural_key_refreshes_without_new_row(self):
        first, _ = self._register_default()
        second, created = self.registry.add(
            make_record(status="ok", last_seen="2026-12-20T11:30:00+00:00"),
            actor="scan",
        )
        self.assertFalse(created)
        self.assertEqual(second.dependency_id, first.dependency_id)
        self.assertEqual(second.last_seen, "2026-12-20T11:30:00+00:00")
        self.assertEqual(len(self.registry.list_by_volume(first.volume_key)), 1)
        events = self.registry.events()
        self.assertEqual(events[0]["event"], "dependency_seen_again")

    def test_readd_after_resolution_voids_the_resolution(self):
        record, _ = self._register_default()
        self.registry.resolve(record.dependency_id, actor="admin")
        self.assertIsNotNone(self.registry.get(record.dependency_id).resolved_at)
        self.registry.add(
            make_record(last_seen="2026-12-20T12:00:00+00:00"), actor="scan"
        )
        refreshed = self.registry.get(record.dependency_id)
        self.assertIsNone(refreshed.resolved_at)

    def test_readd_keeps_resolution_action_when_new_record_has_none(self):
        record, _ = self._register_default(resolution_action="stop")
        self.registry.add(
            make_record(last_seen="2026-12-20T12:00:00+00:00", resolution_action=None),
            actor="scan",
        )
        self.assertEqual(
            self.registry.get(record.dependency_id).resolution_action, "stop"
        )

    def test_same_owner_different_path_is_a_different_dependency(self):
        self._register_default()
        other, created = self.registry.add(
            make_record(path="/srv/media/other.iso"), actor="test"
        )
        self.assertTrue(created)
        self.assertEqual(len(self.registry.list_by_volume(other.volume_key)), 2)

    def test_none_path_and_explicit_paths_are_distinct(self):
        self._register_default(path=None)
        _, created = self.registry.add(make_record(path="/srv/x"), actor="t")
        self.assertTrue(created)
        _, created2 = self.registry.add(make_record(path=None), actor="t")
        self.assertFalse(created2)  # natural key with NULL path dedupes

    def test_add_rejects_non_record(self):
        with self.assertRaises(ValidationError):
            self.registry.add({"category": "active_write"}, actor="t")

    def test_resolve_sets_resolved_at_and_audits(self):
        record, _ = self._register_default()
        resolved = self.registry.resolve(record.dependency_id, actor="admin",
                                        note="job stopped")
        self.assertIsNotNone(resolved.resolved_at)
        self.assertEqual(resolved.status, "ok")  # status history preserved
        events = self.registry.events()
        self.assertEqual(events[0]["event"], "dependency_resolved")
        self.assertEqual(events[0]["details"]["note"], "job stopped")

    def test_resolve_unknown_id_raises(self):
        with self.assertRaises(UnknownDependency):
            self.registry.resolve(999, actor="admin")

    def test_resolve_unknown_status_is_refused_fail_closed(self):
        record, _ = self._register_default(status="unknown")
        with self.assertRaises(ValidationError):
            self.registry.resolve(record.dependency_id, actor="admin")
        self.assertIsNone(self.registry.get(record.dependency_id).resolved_at)

    def test_resolve_is_idempotent_without_duplicate_audit(self):
        record, _ = self._register_default()
        first = self.registry.resolve(record.dependency_id, actor="admin")
        again = self.registry.resolve(record.dependency_id, actor="admin")
        self.assertEqual(first.resolved_at, again.resolved_at)
        resolved_events = [
            e for e in self.registry.events() if e["event"] == "dependency_resolved"
        ]
        self.assertEqual(len(resolved_events), 1)

    def test_expire_marks_stale_ok_rows_before_cutoff(self):
        old, _ = self._register_default(last_seen="2026-12-19T00:00:00+00:00")
        # Seen exactly AT the cutoff counts as fresh (strictly-before expires).
        fresh, _ = self.registry.add(
            make_record(owner="download-job-8",
                        last_seen="2026-12-20T10:00:00+00:00"),
            actor="t",
        )
        unknown, _ = self.registry.add(
            make_record(owner="probe-x", status="unknown",
                        last_seen="2026-12-01T00:00:00+00:00"),
            actor="t",
        )
        resolved_old, _ = self.registry.add(
            make_record(owner="job-old-resolved",
                        last_seen="2026-12-01T00:00:00+00:00"),
            actor="t",
        )
        self.registry.resolve(resolved_old.dependency_id, actor="admin")
        count = self.registry.expire(
            old.volume_key, "2026-12-20T10:00:00+00:00", actor="scan"
        )
        self.assertEqual(count, 1)
        self.assertEqual(self.registry.get(old.dependency_id).status, "stale")
        self.assertEqual(self.registry.get(fresh.dependency_id).status, "ok")
        # unknown is NEVER downgraded (fail closed); resolved stays resolved.
        self.assertEqual(self.registry.get(unknown.dependency_id).status, "unknown")
        self.assertEqual(
            self.registry.get(resolved_old.dependency_id).status, "ok"
        )
        expire_events = [
            e for e in self.registry.events() if e["event"] == "dependency_expired"
        ]
        self.assertEqual(len(expire_events), 1)
        self.assertEqual(expire_events[0]["details"]["count"], 1)

    def test_expire_rejects_bad_cutoff(self):
        with self.assertRaises(ValidationError):
            self.registry.expire("fs:x", "not-a-time", actor="t")

    def test_remove_deletes_row_and_audits_snapshot(self):
        record, _ = self._register_default()
        removed = self.registry.remove(record.dependency_id, actor="admin")
        self.assertEqual(removed.dependency_id, record.dependency_id)
        self.assertEqual(self.registry.list_by_volume(record.volume_key), [])
        with self.assertRaises(UnknownDependency):
            self.registry.get(record.dependency_id)
        events = self.registry.events()
        self.assertEqual(events[0]["event"], "dependency_removed")
        self.assertEqual(events[0]["details"]["removed"]["owner"], record.owner)

    def test_remove_unknown_id_raises(self):
        with self.assertRaises(UnknownDependency):
            self.registry.remove(4242, actor="admin")

    def test_get_unknown_id_raises(self):
        with self.assertRaises(UnknownDependency):
            self.registry.get(7)

    def test_find_by_natural_key(self):
        record, _ = self._register_default()
        found = self.registry.find(
            record.volume_key, "active_write", "download-job-7",
            "/srv/media/incomplete.iso",
        )
        self.assertEqual(found.dependency_id, record.dependency_id)
        self.assertIsNone(
            self.registry.find(record.volume_key, "active_write", "nobody")
        )
        with self.assertRaises(ValidationError):
            self.registry.find(record.volume_key, "bogus", "x")

    def test_list_by_volume_exclude_resolved(self):
        a, _ = self._register_default(owner="job-a")
        self._register_default(owner="job-b")
        self.registry.resolve(a.dependency_id, actor="admin")
        everything = self.registry.list_by_volume(a.volume_key)
        unresolved = self.registry.list_by_volume(a.volume_key, include_resolved=False)
        self.assertEqual(len(everything), 2)
        self.assertEqual([r.owner for r in unresolved], ["job-b"])

    def test_list_by_volume_validates_key(self):
        with self.assertRaises(ValidationError):
            self.registry.list_by_volume("  ")

    def test_dependencies_of_other_volumes_are_isolated(self):
        self._register_default(volume_key="fs:vol-a")
        self._register_default(volume_key="fs:vol-b")
        self.assertEqual(len(self.registry.list_by_volume("fs:vol-a")), 1)
        self.assertEqual(len(self.registry.list_by_volume("fs:vol-b")), 1)

    def test_events_filter_and_limit(self):
        self._register_default(volume_key="fs:vol-a")
        self._register_default(volume_key="fs:vol-b")
        a_events = self.registry.events(volume_key="fs:vol-a")
        self.assertEqual(len(a_events), 1)
        limited = self.registry.events(limit=1)
        self.assertEqual(len(limited), 1)
        with self.assertRaises(ValidationError):
            self.registry.events(limit=0)


class ActorValidationTests(DependencyRegistryTestBase):
    def test_empty_actor_refused(self):
        with self.assertRaises(ValidationError):
            self.registry.add(make_record(), actor="")
        record, _ = self._register_default()
        with self.assertRaises(ValidationError):
            self.registry.resolve(record.dependency_id, actor="  ")
        with self.assertRaises(ValidationError):
            self.registry.expire(record.volume_key, NOW, actor="")


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
