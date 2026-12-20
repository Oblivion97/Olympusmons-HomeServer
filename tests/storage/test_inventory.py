"""Unit tests for the file-to-drive inventory (SPR2-A2-03, §7.6/§7.7).

Covers: dedicated-database open contract (``file-inventory-schema`` v1,
refusals with zero writes at N1/N2/F-6 parity), record/batch validation,
the PURE scan-classification matrix (new/changed/unchanged/missing incl.
size-vs-hash change detection), batch upsert semantics, the §7.6 identity
rule — locate() answers only after expected-identity verification, with the
DEVELOPMENT_PLAN §8 same-path/different-volume gate proven —, removal
semantics, and audit events.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
import tempfile
import unittest
import uuid
from pathlib import Path

from storage.dependencies import DependencyRegistry
from storage.identity import VolumeIdentity
from storage.inventory import (
    DRIFT_AUDIT_CAP,
    FILE_CATEGORIES,
    FILE_INVENTORY_SCHEMA_STAMP,
    INVENTORY_SCHEMA_VERSION,
    FileInventory,
    FileRecord,
    InventorySchemaError,
    LocateKind,
    ScanBatch,
    ScanEntry,
    ScanVerdictKind,
    UnknownFile,
    ValidationError,
    VolumeExpectation,
    reconcile_scan,
)
from storage.registry import SCHEMA_DDL as REGISTRY_SCHEMA_DDL

VOL_A = "fs:media-aaaa-0001"
VOL_B = "fs:media-bbbb-0002"
UUID_A = "aaaa-1111-aaaa-1111"
UUID_B = "bbbb-2222-bbbb-2222"
NOW = "2026-12-20T10:00:00+00:00"
LATER = "2026-12-20T11:30:00+00:00"


def make_test_db_path(prefix="inventory"):
    """Unique DB path in a gitignored workspace tmp dir (or OS temp dir)."""
    workspace_tmp = Path(__file__).resolve().parent.parent.parent / "tmp" / "spr2-a2-03-tests"
    token = uuid.uuid4().hex[:12]
    try:
        workspace_tmp.mkdir(parents=True, exist_ok=True)
        return workspace_tmp / f"{prefix}-{token}.sqlite3"
    except OSError:
        return Path(tempfile.gettempdir()) / f"olympus-{prefix}-{token}.sqlite3"


def make_record(
    volume_key=VOL_A,
    fs_uuid_seen_at_scan=UUID_A,
    path="/srv/media/movies/movie.mkv",
    size_bytes=1000,
    mtime=NOW,
    category="media",
    owner="media-library",
    last_verified=NOW,
    content_hash="sha256:" + "a" * 64,
    **overrides,
):
    return FileRecord(
        volume_key=volume_key,
        fs_uuid_seen_at_scan=fs_uuid_seen_at_scan,
        path=path,
        size_bytes=size_bytes,
        mtime=mtime,
        category=category,
        owner=owner,
        last_verified=last_verified,
        content_hash=content_hash,
        **overrides,
    )


def make_entry(
    path="/srv/media/movies/movie.mkv",
    size_bytes=1000,
    mtime=NOW,
    category="media",
    owner="media-library",
    content_hash="sha256:" + "a" * 64,
):
    return ScanEntry(
        path=path,
        size_bytes=size_bytes,
        mtime=mtime,
        category=category,
        owner=owner,
        content_hash=content_hash,
    )


def make_batch(
    volume_key=VOL_A,
    fs_uuid_seen_at_scan=UUID_A,
    scanned_at=NOW,
    entries=(),
):
    return ScanBatch(
        volume_key=volume_key,
        fs_uuid_seen_at_scan=fs_uuid_seen_at_scan,
        scanned_at=scanned_at,
        entries=tuple(entries),
    )


class InventoryTestBase(unittest.TestCase):
    def setUp(self):
        self.db_path = make_test_db_path()
        self.paths_to_clean = [self.db_path]
        self.inventory = FileInventory(self.db_path)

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

    def _sha256(self, path):
        return hashlib.sha256(Path(str(path)).read_bytes()).hexdigest()

    def _apply_default_batch(self, **kwargs):
        return self.inventory.apply_scan(make_batch(**kwargs), actor="scan-job")


class SchemaTests(InventoryTestBase):
    def test_fresh_database_stamps_file_inventory_schema_v1(self):
        conn = sqlite3.connect(str(self.db_path))
        try:
            version = conn.execute("SELECT version FROM schema_version").fetchone()
            self.assertEqual(version[0], INVENTORY_SCHEMA_VERSION)
            tables = {
                row[0]
                for row in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type = 'table'"
                )
            }
            self.assertEqual(
                tables, {"files", "audit_events", "schema_version"}
            )
        finally:
            conn.close()

    def test_fresh_database_records_initialization_audit_with_stamp(self):
        events = self.inventory.events()
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]["event"], "file_inventory_initialized")
        self.assertEqual(
            events[0]["details"]["schema_stamp"], FILE_INVENTORY_SCHEMA_STAMP
        )
        self.assertTrue(events[0]["details"]["dedicated_database"])

    def test_reopening_existing_database_does_not_reaudit_initialization(self):
        self._apply_default_batch()
        reopened = FileInventory(self.db_path)
        init_events = [
            e for e in reopened.events()
            if e["event"] == "file_inventory_initialized"
        ]
        self.assertEqual(len(init_events), 1)

    def test_foreign_table_refused_with_zero_writes(self):
        conn = sqlite3.connect(str(self.db_path))
        conn.execute("CREATE TABLE not_ours (x INTEGER)")
        conn.commit()
        conn.close()
        before = self._sha256(self.db_path)
        with self.assertRaises(InventorySchemaError):
            FileInventory(self.db_path)
        self.assertEqual(before, self._sha256(self.db_path))

    def test_wrong_version_stamp_refused_with_zero_writes(self):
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
        before = self._sha256(self.db_path)
        with self.assertRaises(InventorySchemaError):
            FileInventory(self.db_path)
        self.assertEqual(before, self._sha256(self.db_path))

    def test_foreign_shape_with_own_table_names_refused(self):
        conn = sqlite3.connect(str(self.db_path))
        conn.execute("DROP TABLE audit_events")
        conn.execute("CREATE TABLE audit_events (totally_different TEXT)")
        conn.commit()
        conn.close()
        with self.assertRaises(InventorySchemaError):
            FileInventory(self.db_path)

    def test_unreadable_file_refused(self):
        bogus = make_test_db_path(prefix="bogus")
        self.paths_to_clean.append(bogus)
        bogus.write_bytes(b"this is not a sqlite database at all, really")
        with self.assertRaises(InventorySchemaError):
            FileInventory(bogus)

    def test_volume_registry_database_is_never_adopted(self):
        """The dedicated-DB rule: a volume-registry file is a foreign DB here."""
        volume_db = make_test_db_path(prefix="volume-registry")
        self.paths_to_clean.append(volume_db)
        conn = sqlite3.connect(str(volume_db))
        conn.executescript(REGISTRY_SCHEMA_DDL)
        conn.commit()
        conn.close()
        with self.assertRaises(InventorySchemaError):
            FileInventory(volume_db)

    def test_dependency_registry_database_is_never_adopted(self):
        """Dedicated databases are mutually foreign — a dependency-registry
        file (dependency-schema v1) is refused here too."""
        dep_db = make_test_db_path(prefix="dependency-registry")
        self.paths_to_clean.append(dep_db)
        DependencyRegistry(dep_db)  # creates a legit dependency-schema v1 DB
        with self.assertRaises(InventorySchemaError):
            FileInventory(dep_db)

    def test_foreign_view_refused_with_zero_writes(self):
        """F-6 parity: any view is foreign and refused up front."""
        conn = sqlite3.connect(str(self.db_path))
        try:
            conn.execute("CREATE VIEW snooper AS SELECT 1 AS x")
            conn.commit()
        finally:
            conn.close()
        before = self._sha256(self.db_path)
        with self.assertRaises(InventorySchemaError) as ctx:
            FileInventory(self.db_path)
        self.assertIn("views/triggers", str(ctx.exception))
        self.assertEqual(before, self._sha256(self.db_path))

    def test_own_named_view_refused_up_front(self):
        """F-6 parity: a view that merely NAMES itself like an own table is
        refused up front."""
        conn = sqlite3.connect(str(self.db_path))
        try:
            conn.execute("DROP TABLE files")
            conn.execute("CREATE VIEW files AS SELECT 1 AS id")
            conn.commit()
        finally:
            conn.close()
        with self.assertRaises(InventorySchemaError) as ctx:
            FileInventory(self.db_path)
        self.assertIn("views/triggers", str(ctx.exception))

    def test_foreign_trigger_refused_with_zero_writes(self):
        """F-6 parity: any trigger is foreign and refused with zero writes."""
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
        before = self._sha256(self.db_path)
        with self.assertRaises(InventorySchemaError) as ctx:
            FileInventory(self.db_path)
        self.assertIn("views/triggers", str(ctx.exception))
        self.assertEqual(before, self._sha256(self.db_path))


class RecordValidationTests(unittest.TestCase):
    def test_categories_are_exactly_the_seven_seven_filters(self):
        for category in FILE_CATEGORIES:
            self.assertEqual(make_record(category=category).category, category)
        with self.assertRaises(ValidationError):
            make_record(category="photos")
        self.assertEqual(FILE_CATEGORIES, ("media", "backup", "system"))

    def test_timestamps_must_be_tz_aware_iso(self):
        with self.assertRaises(ValidationError):
            make_record(mtime="not-a-timestamp")
        with self.assertRaises(ValidationError):
            make_record(mtime="2026-12-20T10:00:00")  # no offset
        with self.assertRaises(ValidationError):
            make_record(last_verified="2026-12-20T10:00:00")
        self.assertEqual(make_record(mtime=NOW).mtime, NOW)

    def test_size_must_be_non_negative_integer(self):
        for bad in (-1, "5", True, 1.5, None):
            with self.assertRaises(ValidationError):
                make_record(size_bytes=bad)
        self.assertEqual(make_record(size_bytes=0).size_bytes, 0)

    def test_content_hash_optional_but_never_empty(self):
        self.assertIsNone(make_record(content_hash=None).content_hash)
        self.assertEqual(
            make_record(content_hash=" sha256:ab ").content_hash, "sha256:ab"
        )
        with self.assertRaises(ValidationError):
            make_record(content_hash="   ")

    def test_path_must_be_absolute_posix_without_traversal(self):
        with self.assertRaises(ValidationError):
            make_record(path="relative/path")
        with self.assertRaises(ValidationError):
            make_record(path="/srv/../etc/passwd")
        with self.assertRaises(ValidationError):
            make_record(path="C:\\srv\\media")
        with self.assertRaises(ValidationError):
            make_record(path="/")  # volume root is not a file entry
        self.assertEqual(
            make_record(path="/srv/media//").path, "/srv/media"
        )

    def test_volume_key_and_fs_uuid_seen_at_scan_required(self):
        with self.assertRaises(ValidationError):
            make_record(volume_key="  ")
        with self.assertRaises(ValidationError):
            make_record(fs_uuid_seen_at_scan="")

    def test_record_is_frozen_and_json_safe(self):
        record = make_record()
        with self.assertRaises(Exception):
            record.size_bytes = 5  # type: ignore[misc]
        payload = json.dumps(record.to_dict())
        self.assertIn("movie.mkv", payload)
        self.assertIn("sha256:", payload)

    def test_scan_batch_rejects_duplicate_paths(self):
        with self.assertRaises(ValidationError):
            make_batch(entries=[make_entry(), make_entry()])

    def test_scan_batch_rejects_non_entries_and_strings(self):
        with self.assertRaises(ValidationError):
            make_batch(entries=[{"path": "/x"}])
        with self.assertRaises(ValidationError):
            make_batch(entries="/srv/x")

    def test_scan_batch_allows_empty_listing_and_validates_stamps(self):
        batch = make_batch(entries=[])
        self.assertEqual(batch.entries, ())
        with self.assertRaises(ValidationError):
            make_batch(scanned_at="2026-12-20T10:00:00")  # no offset
        with self.assertRaises(ValidationError):
            make_batch(fs_uuid_seen_at_scan="  ")

    def test_scan_entry_validation_parity(self):
        with self.assertRaises(ValidationError):
            make_entry(category="photos")
        with self.assertRaises(ValidationError):
            make_entry(path="../escape")
        with self.assertRaises(ValidationError):
            make_entry(size_bytes=-3)
        self.assertIsNone(make_entry(content_hash=None).content_hash)


class ReconciliationTests(unittest.TestCase):
    """The PURE classification function — no DB, no I/O, no clock."""

    def _rows(self, *records):
        return list(records)

    def test_full_matrix_new_changed_unchanged_missing(self):
        rows = [
            make_record(path="/srv/media/changed.mkv", size_bytes=100),
            make_record(path="/srv/media/same.mkv", size_bytes=200),
            make_record(path="/srv/media/vanished.mkv", size_bytes=300),
        ]
        batch = make_batch(entries=[
            make_entry(path="/srv/media/changed.mkv", size_bytes=150),
            make_entry(path="/srv/media/same.mkv", size_bytes=200),
            make_entry(path="/srv/media/fresh.mkv", size_bytes=400),
        ])
        report = reconcile_scan(self._rows(*rows), batch)
        kinds = {v.path: v.kind for v in report.verdicts}
        self.assertIs(kinds["/srv/media/fresh.mkv"], ScanVerdictKind.NEW)
        self.assertIs(kinds["/srv/media/changed.mkv"], ScanVerdictKind.CHANGED)
        self.assertIs(kinds["/srv/media/same.mkv"], ScanVerdictKind.UNCHANGED)
        self.assertIs(kinds["/srv/media/vanished.mkv"], ScanVerdictKind.MISSING)
        self.assertEqual(
            report.counts,
            {"new": 1, "changed": 1, "unchanged": 1, "missing": 1},
        )
        self.assertEqual(
            [v.path for v in report.drift],
            ["/srv/media/changed.mkv", "/srv/media/vanished.mkv"],
        )
        self.assertEqual(report.scan_entry_count, 3)
        self.assertEqual(report.inventory_row_count, 3)

    def test_mtime_only_change_is_detected(self):
        rows = [make_record(path="/srv/x", mtime=NOW, size_bytes=100)]
        batch = make_batch(entries=[
            make_entry(path="/srv/x", mtime=LATER, size_bytes=100)
        ])
        report = reconcile_scan(self._rows(*rows), batch)
        self.assertEqual(report.counts["changed"], 1)
        self.assertEqual(report.drift[0].reason, "mtime_mismatch")

    def test_size_and_mtime_change_reason_names_both(self):
        rows = [make_record(path="/srv/x", mtime=NOW, size_bytes=100)]
        batch = make_batch(entries=[
            make_entry(path="/srv/x", mtime=LATER, size_bytes=999)
        ])
        report = reconcile_scan(self._rows(*rows), batch)
        self.assertEqual(report.drift[0].reason, "size_and_mtime_mismatch")

    def test_size_vs_hash_change_detection(self):
        """Same size and mtime but different content hash → CHANGED: hash
        catches what size/mtime cannot see (brief SPR2-A2-03 matrix)."""
        rows = [make_record(path="/srv/x", size_bytes=100, mtime=NOW,
                            content_hash="sha256:" + "a" * 64)]
        batch = make_batch(entries=[
            make_entry(path="/srv/x", size_bytes=100, mtime=NOW,
                       content_hash="sha256:" + "b" * 64)
        ])
        report = reconcile_scan(self._rows(*rows), batch)
        self.assertEqual(report.counts["changed"], 1)
        self.assertEqual(report.drift[0].reason, "content_hash_mismatch")
        self.assertEqual(report.hash_compared, 1)

    def test_identical_hashes_count_as_compared(self):
        rows = [make_record(path="/srv/x", content_hash="sha256:" + "a" * 64)]
        batch = make_batch(entries=[make_entry(path="/srv/x")])
        report = reconcile_scan(self._rows(*rows), batch)
        self.assertEqual(report.counts["unchanged"], 1)
        self.assertEqual(report.hash_compared, 1)
        self.assertEqual(report.hash_unverified, 0)

    def test_hash_unverified_when_either_side_lacks_hash(self):
        row_hashed_entry_not = reconcile_scan(
            [make_record(path="/srv/x", content_hash="sha256:" + "a" * 64)],
            make_batch(entries=[make_entry(path="/srv/x", content_hash=None)]),
        )
        self.assertEqual(row_hashed_entry_not.counts["unchanged"], 1)
        self.assertEqual(row_hashed_entry_not.hash_unverified, 1)
        row_plain_entry_hashed = reconcile_scan(
            [make_record(path="/srv/y", content_hash=None)],
            make_batch(entries=[make_entry(path="/srv/y")]),
        )
        self.assertEqual(row_plain_entry_hashed.counts["unchanged"], 1)
        self.assertEqual(row_plain_entry_hashed.hash_unverified, 1)

    def test_empty_scan_listing_marks_every_row_missing(self):
        rows = [
            make_record(path="/srv/a"),
            make_record(path="/srv/b"),
        ]
        report = reconcile_scan(self._rows(*rows), make_batch(entries=[]))
        self.assertEqual(report.counts["missing"], 2)
        self.assertEqual(report.counts["unchanged"], 0)

    def test_empty_inventory_marks_every_entry_new(self):
        batch = make_batch(entries=[make_entry(path="/srv/a")])
        report = reconcile_scan([], batch)
        self.assertEqual(report.counts["new"], 1)

    def test_mixing_volumes_refused(self):
        rows = [make_record(volume_key=VOL_B)]
        with self.assertRaises(ValidationError):
            reconcile_scan(self._rows(*rows), make_batch(volume_key=VOL_A))

    def test_contradictory_identity_evidence_refused(self):
        """Rows claiming a different fs UUID for the same volume_key are
        never silently reconciled — identity evidence comes first (§7.6)."""
        rows = [make_record(fs_uuid_seen_at_scan=UUID_B)]
        with self.assertRaises(ValidationError) as ctx:
            reconcile_scan(self._rows(*rows), make_batch(fs_uuid_seen_at_scan=UUID_A))
        self.assertIn("identity evidence", str(ctx.exception))

    def test_duplicate_inventory_rows_refused(self):
        rows = [make_record(), make_record()]
        with self.assertRaises(ValidationError):
            reconcile_scan(self._rows(*rows), make_batch())

    def test_verdicts_and_drift_are_deterministically_ordered(self):
        rows = [
            make_record(path=f"/srv/f{i:02d}", size_bytes=i)
            for i in range(9, -1, -1)
        ]
        batch = make_batch(entries=[
            make_entry(path=f"/srv/f{i:02d}", size_bytes=i + 1)
            for i in range(9, -1, -1)
        ])
        report = reconcile_scan(self._rows(*rows), batch)
        self.assertEqual(
            [v.path for v in report.verdicts],
            sorted(v.path for v in report.verdicts),
        )
        self.assertEqual(
            [v.path for v in report.drift],
            sorted(v.path for v in report.drift),
        )
        self.assertEqual(report.counts["changed"], 10)

    def test_report_to_dict_is_json_safe(self):
        rows = [make_record(path="/srv/x", size_bytes=1)]
        batch = make_batch(entries=[make_entry(path="/srv/x", size_bytes=2)])
        payload = json.dumps(reconcile_scan(self._rows(*rows), batch).to_dict())
        self.assertIn("changed", payload)
        self.assertIn("size_mismatch", payload)


class ApplyScanTests(InventoryTestBase):
    def test_apply_new_batch_creates_rows_and_audits(self):
        batch = make_batch(entries=[
            make_entry(path="/srv/media/a.mkv"),
            make_entry(path="/srv/media/b.mkv", size_bytes=7),
        ])
        report = self.inventory.apply_scan(batch, actor="scan-job")
        self.assertEqual(report.counts["new"], 2)
        rows = self.inventory.list_by_volume(VOL_A)
        self.assertEqual([r.path for r in rows],
                         ["/srv/media/a.mkv", "/srv/media/b.mkv"])
        self.assertEqual(rows[0].last_verified, NOW)
        self.assertEqual(rows[0].file_id, 1)
        self.assertEqual(rows[0].fs_uuid_seen_at_scan, UUID_A)
        events = self.inventory.events(volume_key=VOL_A)
        self.assertEqual(events[0]["event"], "inventory_scan_applied")
        self.assertEqual(events[0]["details"]["counts"]["new"], 2)
        self.assertEqual(events[0]["actor"], "scan-job")

    def test_reapply_unchanged_batch_refreshes_without_new_rows(self):
        self._apply_default_batch(entries=[make_entry(path="/srv/x")])
        again = self.inventory.apply_scan(
            make_batch(scanned_at=LATER, entries=[make_entry(path="/srv/x")]),
            actor="scan-job",
        )
        self.assertEqual(again.counts["unchanged"], 1)
        rows = self.inventory.list_by_volume(VOL_A)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0].last_verified, LATER)
        self.assertEqual(rows[0].created_at, rows[0].updated_at or rows[0].created_at)

    def test_reapply_changed_batch_updates_the_row(self):
        self._apply_default_batch(
            entries=[make_entry(path="/srv/x", size_bytes=10)]
        )
        report = self.inventory.apply_scan(
            make_batch(
                scanned_at=LATER,
                entries=[make_entry(path="/srv/x", size_bytes=20, mtime=LATER)],
            ),
            actor="scan-job",
        )
        self.assertEqual(report.counts["changed"], 1)
        row = self.inventory.find(VOL_A, "/srv/x")
        self.assertEqual(row.size_bytes, 20)
        self.assertEqual(row.mtime, LATER)
        self.assertEqual(row.last_verified, LATER)

    def test_missing_rows_are_never_deleted_by_a_scan(self):
        """A scan that no longer sees a file flags it missing but LEAVES the
        row — drift evidence stays visible for §7.7 until explicit removal."""
        self._apply_default_batch(
            entries=[make_entry(path="/srv/kept"), make_entry(path="/srv/gone")]
        )
        report = self.inventory.apply_scan(
            make_batch(scanned_at=LATER, entries=[make_entry(path="/srv/kept")]),
            actor="scan-job",
        )
        self.assertEqual(report.counts["missing"], 1)
        self.assertEqual(report.drift[0].path, "/srv/gone")
        self.assertIsNotNone(self.inventory.find(VOL_A, "/srv/gone"))
        # A later scan that sees the file again returns it to unchanged.
        report = self.inventory.apply_scan(
            make_batch(
                scanned_at=LATER,
                entries=[make_entry(path="/srv/kept"), make_entry(path="/srv/gone")],
            ),
            actor="scan-job",
        )
        self.assertEqual(report.counts["unchanged"], 2)
        self.assertEqual(report.counts["missing"], 0)

    def test_apply_empty_batch_is_allowed_and_flags_all_missing(self):
        self._apply_default_batch(entries=[make_entry(path="/srv/x")])
        report = self.inventory.apply_scan(
            make_batch(scanned_at=LATER, entries=[]), actor="scan-job"
        )
        self.assertEqual(report.counts["missing"], 1)

    def test_batch_with_contradictory_fs_uuid_is_refused_with_zero_writes(self):
        """Same volume_key, different observed fs UUID: identity evidence
        contradicts the stored rows — refused, nothing written."""
        self._apply_default_batch(entries=[make_entry(path="/srv/x")])
        before_count = len(self.inventory.list_by_volume(VOL_A))
        with self.assertRaises(ValidationError) as ctx:
            self.inventory.apply_scan(
                make_batch(
                    fs_uuid_seen_at_scan=UUID_B,
                    entries=[make_entry(path="/srv/x"), make_entry(path="/srv/y")],
                ),
                actor="scan-job",
            )
        self.assertIn("identity evidence", str(ctx.exception))
        self.assertEqual(len(self.inventory.list_by_volume(VOL_A)), before_count)
        self.assertIsNone(self.inventory.find(VOL_A, "/srv/y"))

    def test_apply_scan_rejects_non_batch(self):
        with self.assertRaises(ValidationError):
            self.inventory.apply_scan({"volume_key": VOL_A}, actor="scan-job")

    def test_drift_list_truncates_in_audit_event_with_flag(self):
        entries = [
            make_entry(path=f"/srv/f{i:03d}", size_bytes=i)
            for i in range(DRIFT_AUDIT_CAP + 5)
        ]
        self._apply_default_batch(entries=entries)
        self.inventory.apply_scan(
            make_batch(scanned_at=LATER, entries=[]), actor="scan-job"
        )
        events = self.inventory.events(volume_key=VOL_A)
        details = events[0]["details"]
        self.assertTrue(details["drift_truncated"])
        self.assertEqual(len(details["drift"]), DRIFT_AUDIT_CAP)
        self.assertEqual(details["drift_total"], DRIFT_AUDIT_CAP + 5)

    def test_same_path_on_two_volumes_coexists(self):
        """Natural key is (volume_key, path): the same path may be claimed by
        two volumes — that is exactly what locate() must detect."""
        self._apply_default_batch(entries=[make_entry(path="/srv/media/x")])
        self.inventory.apply_scan(
            make_batch(
                volume_key=VOL_B,
                fs_uuid_seen_at_scan=UUID_B,
                entries=[make_entry(path="/srv/media/x")],
            ),
            actor="scan-job",
        )
        self.assertEqual(len(self.inventory.list_by_volume(VOL_A)), 1)
        self.assertEqual(len(self.inventory.list_by_volume(VOL_B)), 1)


class LocateTests(InventoryTestBase):
    """§7.6 identity rule + the DEVELOPMENT_PLAN §8 gate."""

    def _index_a(self, path="/srv/media/movie.mkv"):
        self._apply_default_batch(entries=[make_entry(path=path)])
        return self.inventory.find(VOL_A, path)

    def test_locate_answers_after_identity_verification(self):
        record = self._index_a()
        result = self.inventory.locate(
            "/srv/media/movie.mkv",
            VolumeExpectation(volume_key=VOL_A, fs_uuid=UUID_A),
        )
        self.assertIs(result.kind, LocateKind.OK)
        self.assertEqual(result.volume_key, VOL_A)
        self.assertEqual(result.record.file_id, record.file_id)
        self.assertEqual(result.reason, "identity_verified")
        self.assertEqual(
            result.to_dict()["record"]["volume_key"], VOL_A
        )

    def test_locate_unknown_path_is_not_found(self):
        result = self.inventory.locate(
            "/srv/media/ghost.mkv",
            VolumeExpectation(volume_key=VOL_A, fs_uuid=UUID_A),
        )
        self.assertIs(result.kind, LocateKind.NOT_FOUND)
        self.assertIsNone(result.record)
        self.assertEqual(result.reason, "no_inventory_row_for_path")

    def test_same_path_different_volume_is_identity_mismatch(self):
        """THE §8 gate: the path is claimed by a different volume than the
        expected one — detected and named, never misreported as an answer."""
        self._index_a("/srv/media/movie.mkv")
        result = self.inventory.locate(
            "/srv/media/movie.mkv",
            VolumeExpectation(volume_key=VOL_B, fs_uuid=UUID_B),
        )
        self.assertIs(result.kind, LocateKind.IDENTITY_MISMATCH)
        self.assertEqual(result.reason, "path_belongs_to_different_volume")
        self.assertEqual(
            result.to_dict()["contenders"],
            [{"volume_key": VOL_A, "fs_uuid_seen_at_scan": UUID_A}],
        )
        self.assertEqual(result.expected_volume_key, VOL_B)

    def test_same_key_different_fs_uuid_is_identity_mismatch(self):
        """The volume's filesystem identity changed since the scan (disk
        swapped/recreated): the scan evidence no longer matches the
        expectation — refused."""
        self._index_a("/srv/media/movie.mkv")
        result = self.inventory.locate(
            "/srv/media/movie.mkv",
            VolumeExpectation(volume_key=VOL_A, fs_uuid=UUID_B),
        )
        self.assertIs(result.kind, LocateKind.IDENTITY_MISMATCH)
        self.assertEqual(result.reason, "fs_uuid_mismatch_vs_expected")

    def test_contested_path_is_never_answered_even_when_one_claimant_matches(self):
        """Volume A and volume B both claim the same path (the drive was
        swapped at the same mount point and both scans were ingested).
        locate() must DETECT the contest and refuse to guess — even when the
        expectation matches one of the claimants."""
        self._apply_default_batch(entries=[make_entry(path="/srv/media/x")])
        self.inventory.apply_scan(
            make_batch(
                volume_key=VOL_B,
                fs_uuid_seen_at_scan=UUID_B,
                entries=[make_entry(path="/srv/media/x")],
            ),
            actor="scan-job",
        )
        for expected_key, expected_uuid in ((VOL_A, UUID_A), (VOL_B, UUID_B)):
            result = self.inventory.locate(
                "/srv/media/x",
                VolumeExpectation(volume_key=expected_key, fs_uuid=expected_uuid),
            )
            self.assertIs(result.kind, LocateKind.IDENTITY_MISMATCH)
            self.assertEqual(result.reason, "path_claimed_by_multiple_volumes")
            contenders = result.to_dict()["contenders"]
            self.assertEqual(len(contenders), 2)
            self.assertEqual(
                {c["volume_key"] for c in contenders}, {VOL_A, VOL_B}
            )

    def test_removing_stale_claimant_restores_a_verifiable_answer(self):
        """The reconciliation flow: the stale volume's rows are removed
        explicitly, after which the remaining claimant answers again."""
        self._apply_default_batch(entries=[make_entry(path="/srv/media/x")])
        self.inventory.apply_scan(
            make_batch(
                volume_key=VOL_B,
                fs_uuid_seen_at_scan=UUID_B,
                entries=[make_entry(path="/srv/media/x")],
            ),
            actor="scan-job",
        )
        self.inventory.remove_volume(VOL_A, actor="admin")
        result = self.inventory.locate(
            "/srv/media/x",
            VolumeExpectation(volume_key=VOL_B, fs_uuid=UUID_B),
        )
        self.assertIs(result.kind, LocateKind.OK)
        self.assertEqual(result.volume_key, VOL_B)

    def test_expectation_without_fs_uuid_is_identity_unknown(self):
        """A lookup that cannot verify filesystem identity never guesses."""
        self._index_a("/srv/media/movie.mkv")
        result = self.inventory.locate(
            "/srv/media/movie.mkv",
            VolumeExpectation(volume_key=VOL_A, fs_uuid=None),
        )
        self.assertIs(result.kind, LocateKind.IDENTITY_UNKNOWN)
        self.assertEqual(result.reason, "expected_identity_has_no_fs_uuid")

    def test_locate_validates_inputs(self):
        with self.assertRaises(ValidationError):
            self.inventory.locate("relative/path",
                                  VolumeExpectation(volume_key=VOL_A, fs_uuid=UUID_A))
        with self.assertRaises(ValidationError):
            self.inventory.locate("/srv/x", {"volume_key": VOL_A})
        with self.assertRaises(ValidationError):
            VolumeExpectation(volume_key="  ", fs_uuid=UUID_A)

    def test_locate_fs_uuid_comparison_is_normalized(self):
        """UUID case variants of the same token verify as equal (same
        normalization as the volume identity module)."""
        self._index_a("/srv/media/movie.mkv")
        result = self.inventory.locate(
            "/srv/media/movie.mkv",
            VolumeExpectation(volume_key=VOL_A, fs_uuid=UUID_A.upper()),
        )
        self.assertIs(result.kind, LocateKind.OK)


class RemoveTests(InventoryTestBase):
    def test_remove_deletes_row_and_audits_snapshot(self):
        self._apply_default_batch(entries=[make_entry(path="/srv/x")])
        removed = self.inventory.remove(VOL_A, "/srv/x", actor="admin")
        self.assertEqual(removed.path, "/srv/x")
        self.assertIsNone(self.inventory.find(VOL_A, "/srv/x"))
        events = self.inventory.events()
        self.assertEqual(events[0]["event"], "file_removed")
        self.assertEqual(events[0]["details"]["removed"]["path"], "/srv/x")

    def test_remove_unknown_row_raises(self):
        with self.assertRaises(UnknownFile):
            self.inventory.remove(VOL_A, "/srv/nope", actor="admin")

    def test_remove_volume_is_bulk_and_audited_once(self):
        self._apply_default_batch(
            entries=[make_entry(path="/srv/a"), make_entry(path="/srv/b")]
        )
        count = self.inventory.remove_volume(VOL_A, actor="admin")
        self.assertEqual(count, 2)
        self.assertEqual(self.inventory.list_by_volume(VOL_A), [])
        events = [
            e for e in self.inventory.events()
            if e["event"] == "inventory_volume_removed"
        ]
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]["details"]["removed_rows"], 2)

    def test_remove_volume_on_empty_volume_is_a_noop_without_event(self):
        before = len(self.inventory.events())
        count = self.inventory.remove_volume("fs:never-indexed", actor="admin")
        self.assertEqual(count, 0)
        self.assertEqual(len(self.inventory.events()), before)


class ActorValidationTests(InventoryTestBase):
    def test_empty_actor_refused_on_every_mutation(self):
        batch = make_batch(entries=[make_entry(path="/srv/x")])
        with self.assertRaises(ValidationError):
            self.inventory.apply_scan(batch, actor="")
        self.inventory.apply_scan(batch, actor="scan")
        with self.assertRaises(ValidationError):
            self.inventory.remove(VOL_A, "/srv/x", actor="  ")
        with self.assertRaises(ValidationError):
            self.inventory.remove_volume(VOL_A, actor="")


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
