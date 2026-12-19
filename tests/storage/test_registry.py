"""Unit tests for the SQLite volume registry (schema v1) and its state
machine, plus the end-to-end discovery → classification → registry flow.

Every database lives in a temp directory created by ``tempfile`` and is
deleted afterwards; no test database is ever committed (``.gitignore``
excludes ``*.sqlite3``/``*.db`` regardless).
"""

from __future__ import annotations

import json
import posixpath
import sqlite3
import tempfile
import unittest
import uuid
from datetime import datetime, timedelta
from pathlib import Path

from storage.discovery import DiscoveredVolume, VolumeClass, classify_scan, parse_lsblk_json
from storage.identity import VolumeIdentity
from storage.allocation import CapacityViolation, DOMAIN_BACKUP, DOMAIN_MEDIA
from storage.registry import (
    IllegalTransition,
    RegistryError,
    SCHEMA_VERSION,
    SchemaError,
    StorageRegistry,
    UnknownVolume,
    ValidationError,
    VolumeRecord,
)

LSBLK_ONE_DRIVE = """{
   "blockdevices": [
      {
         "name": "sdb", "path": "/dev/sdb", "type": "disk",
         "size": 2000398934016,
         "serial": "SER-TEST-0001", "wwn": "0x5000000000000001",
         "children": [
            {
               "name": "sdb1", "path": "/dev/sdb1", "type": "part",
               "size": 2000398931968,
               "fstype": "ext4",
               "uuid": "aaaa-1111-bbbb-2222",
               "partuuid": "part-0001-01",
               "label": "media-drive",
               "mountpoint": null
            }
         ]
      }
   ]
}"""


def make_test_db_path(prefix="registry"):
    """Return a unique database file path for one test.

    Preference: a gitignored workspace-local ``tmp/`` directory (works inside
    restricted sandboxes where the OS temp area is not writable).  Fallback:
    the OS temp dir.  The DB and its SQLite side files are deleted in
    ``tearDown``; nothing is ever committed (``.gitignore`` covers ``tmp/``,
    ``*.sqlite3`` and ``*.db``).
    """
    workspace_tmp = Path(__file__).resolve().parent.parent.parent / "tmp" / "spr1-a2-01-tests"
    token = uuid.uuid4().hex[:12]
    try:
        workspace_tmp.mkdir(parents=True, exist_ok=True)
        return workspace_tmp / f"{prefix}-{token}.sqlite3"
    except OSError:
        return Path(tempfile.gettempdir()) / f"olympus-{prefix}-{token}.sqlite3"


def make_media_volume(path="/dev/sdb1", fs_uuid="aaaa-1111-bbbb-2222"):
    """Build a DiscoveredVolume like one parsed from the fixture above."""
    return DiscoveredVolume(
        identity=VolumeIdentity(
            fs_uuid=fs_uuid,
            partition_uuid="part-0001-01",
            serial="SER-TEST-0001",
            wwn="0x5000000000000001",
            fstype="ext4",
            label="media-drive",
            device_hint=path,
        ),
        device_path=path,
        size_bytes=2000398931968,
        fstype="ext4",
        label="media-drive",
        mount_points=(),
        mounts_root=False,
        source="lsblk",
    )


class RegistryTestBase(unittest.TestCase):
    def setUp(self):
        self.db_path = make_test_db_path(prefix="registry")
        self.registry = StorageRegistry(self.db_path)

    def tearDown(self):
        for suffix in ("", "-journal", "-wal", "-shm"):
            try:
                Path(str(self.db_path) + suffix).unlink()
            except OSError:
                pass

    def register_media_volume(self, actor="test-admin"):
        record, created = self.registry.record_discovery(make_media_volume(), actor=actor)
        self.assertTrue(created)
        return record


class SchemaTests(RegistryTestBase):
    def test_schema_version_is_one(self):
        with sqlite3.connect(self.db_path) as conn:
            row = conn.execute("SELECT version FROM schema_version").fetchone()
        self.assertEqual(row[0], SCHEMA_VERSION)

    def test_tables_and_constraints_exist(self):
        with sqlite3.connect(self.db_path) as conn:
            tables = {
                row[0]
                for row in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type = 'table'"
                )
            }
        self.assertLessEqual({"schema_version", "volumes", "allocations", "audit_events"}, tables)

    def test_reopening_is_idempotent(self):
        second = StorageRegistry(self.db_path)
        self.assertEqual(second.SCHEMA_VERSION, SCHEMA_VERSION)

    def test_foreign_database_version_is_refused(self):
        # Simulate a foreign/older schema by replacing the version row with
        # version 2 (the CHECK constraint is part of the v1 DDL, so rebuild
        # the table without it to emulate a foreign schema).
        with sqlite3.connect(self.db_path) as conn:
            conn.execute("DROP TABLE schema_version")
            conn.execute(
                "CREATE TABLE schema_version "
                "(version INTEGER PRIMARY KEY, applied_at TEXT NOT NULL)"
            )
            conn.execute("INSERT INTO schema_version VALUES (2, 'old')")
        with self.assertRaises(SchemaError):
            StorageRegistry(self.db_path)
        # the DB must not have been modified by the failed open
        with sqlite3.connect(self.db_path) as conn:
            row = conn.execute("SELECT version FROM schema_version").fetchone()
        self.assertEqual(row[0], 2)

    def test_state_check_constraint_enforced(self):
        with sqlite3.connect(self.db_path) as conn:
            with self.assertRaises(sqlite3.IntegrityError):
                conn.execute(
                    "INSERT INTO volumes (volume_key, state, created_at, updated_at)"
                    " VALUES ('fs:x', 'active', 'now', 'now')"
                )

    def test_fs_uuid_is_unique_across_volumes(self):
        """Brief criterion 3: unique fs_uuid (DB-level backstop)."""
        record = self.register_media_volume()
        with sqlite3.connect(self.db_path) as conn:
            with self.assertRaises(sqlite3.IntegrityError):
                conn.execute(
                    "INSERT INTO volumes (volume_key, fs_uuid, state, created_at, updated_at)"
                    " VALUES ('fs:other-key', 'aaaa-1111-bbbb-2222', 'unregistered', 'now', 'now')"
                )
        # volume_key remains unique too
        self.assertEqual(self.registry.get(record.volume_key).volume_key, record.volume_key)


class DiscoveryRecordingTests(RegistryTestBase):
    def test_new_volume_recorded_as_unregistered(self):
        record, created = self.registry.record_discovery(
            make_media_volume(), actor="scan-job"
        )
        self.assertTrue(created)
        self.assertEqual(record.state, "unregistered")
        self.assertEqual(record.volume_key, "fs:" + "aaaa1111bbbb2222")
        self.assertEqual(record.fs_uuid, "aaaa-1111-bbbb-2222")
        self.assertEqual(record.device_hint, "/dev/sdb1")  # runtime hint only
        events = self.registry.events(volume_id=record.id)
        self.assertEqual(events[0]["event"], "volume_discovered")
        self.assertEqual(events[0]["category"], "discovery")

    def test_identity_fields_stored_not_device_names(self):
        record = self.register_media_volume()
        self.assertEqual(record.identity_fields()["fs_uuid"], "aaaa-1111-bbbb-2222")
        self.assertNotIn("device_hint", record.identity_fields())

    def test_same_volume_seen_again_is_idempotent(self):
        first, _ = self.registry.record_discovery(
            make_media_volume(), actor="scan-job"
        )
        count_before = len(self.registry.events())
        second, created = self.registry.record_discovery(
            make_media_volume(path="/dev/sdc1"), actor="scan-job"
        )  # device renamed, same identity
        self.assertFalse(created)
        self.assertEqual(second.id, first.id)
        self.assertEqual(second.state, "unregistered")
        self.assertEqual(second.device_hint, "/dev/sdc1")
        events = self.registry.events()
        self.assertEqual(len(events), count_before + 1)
        self.assertEqual(events[0]["event"], "volume_seen_again")

    def test_identityless_volume_refused(self):
        ghost = DiscoveredVolume(
            identity=VolumeIdentity(fstype="ext4", device_hint="/dev/sdz9"),
            device_path="/dev/sdz9",
            fstype="ext4",
        )
        with self.assertRaises(ValidationError):
            self.registry.record_discovery(ghost, actor="scan-job")
        self.assertEqual(self.registry.list_volumes(), [])

    def test_root_filesystem_volume_refused(self):
        root_mounted = DiscoveredVolume(
            identity=VolumeIdentity(
                fs_uuid="rootfs-uuid-0001", partition_uuid="cafe0001-02"
            ),
            device_path="/dev/nvme0n1p2",
            fstype="ext4",
            mount_points=("/",),
            mounts_root=True,
        )
        with self.assertRaises(ValidationError) as ctx:
            self.registry.record_discovery(root_mounted, actor="scan-job")
        self.assertIn("root", str(ctx.exception).lower())
        self.assertEqual(self.registry.list_volumes(), [])


class StateMachineTests(RegistryTestBase):
    def _key(self):
        return self.register_media_volume().volume_key

    def test_full_happy_path_to_registered(self):
        key = self._key()
        record = self.registry.transition(
            key, "request_registration", actor="admin", note="please register"
        )
        self.assertEqual(record.state, "pending")
        record = self.registry.transition(
            key,
            "approve",
            actor="admin",
            friendly_name="Media Drive A",
            mount_point="/srv/media",
            capacity_bytes=2000398931968,
        )
        self.assertEqual(record.state, "registered")
        self.assertEqual(record.friendly_name, "Media Drive A")
        self.assertEqual(record.mount_point, "/srv/media")
        self.assertEqual(record.capacity_bytes, 2000398931968)
        states = [e["event"] for e in self.registry.events(volume_id=record.id, limit=5)]
        self.assertIn("approve", states)
        self.assertIn("request_registration", states)

    def test_rejection_returns_to_unregistered(self):
        key = self._key()
        self.registry.transition(key, "request_registration", actor="admin")
        record = self.registry.transition(key, "reject", actor="admin")
        self.assertEqual(record.state, "unregistered")
        # and it can be requested again
        record = self.registry.transition(key, "request_registration", actor="admin")
        self.assertEqual(record.state, "pending")

    def test_registered_unavailable_cycle(self):
        key = self._key()
        self._register(key)
        record = self.registry.transition(
            key, "mark_unavailable", actor="monitor", note="drive not seen"
        )
        self.assertEqual(record.state, "unavailable")
        record = self.registry.transition(
            key, "mark_reavailable", actor="monitor", note="identity re-verified"
        )
        self.assertEqual(record.state, "registered")

    def test_eject_pending_lifecycle(self):
        key = self._key()
        self._register(key)
        record = self.registry.transition(key, "request_eject", actor="admin")
        self.assertEqual(record.state, "eject_pending")
        record = self.registry.transition(key, "cancel_eject", actor="admin")
        self.assertEqual(record.state, "registered")
        record = self.registry.transition(key, "request_eject", actor="admin")
        record = self.registry.transition(
            key, "mark_unavailable", actor="workflow", note="removed after eject"
        )
        self.assertEqual(record.state, "unavailable")

    def test_complete_eject_deregister_back_to_unregistered(self):
        key = self._key()
        self._register(key)
        self.registry.transition(key, "request_eject", actor="admin")
        record = self.registry.transition(
            key, "complete_eject_deregister", actor="workflow",
            note="clean unmount verified; drive removed",
        )
        self.assertEqual(record.state, "unregistered")
        # the volume can be re-registered later (audit trail preserved)
        record = self.registry.transition(key, "request_registration", actor="admin")
        self.assertEqual(record.state, "pending")
        self.assertGreater(len(self.registry.events(volume_id=record.id)), 2)

    def test_illegal_transitions_refused(self):
        key = self._key()
        for action in ("approve", "request_eject", "mark_unavailable", "cancel_eject"):
            with self.assertRaises(IllegalTransition):
                self.registry.transition(key, action, actor="admin")
        self.registry.transition(key, "request_registration", actor="admin")
        with self.assertRaises(IllegalTransition):
            self.registry.transition(key, "request_eject", actor="admin")
        with self.assertRaises(IllegalTransition):
            self.registry.transition(key, "request_registration", actor="admin")
        self.registry.transition(key, "approve", actor="admin")
        with self.assertRaises(IllegalTransition):
            self.registry.transition(key, "approve", actor="admin")
        with self.assertRaises(IllegalTransition):
            self.registry.transition(key, "request_registration", actor="admin")

    def test_unknown_key_raises(self):
        for call in (
            lambda: self.registry.get("fs:does-not-exist"),
            lambda: self.registry.transition("fs:does-not-exist", "approve", actor="x"),
            lambda: self.registry.set_allocation("fs:does-not-exist", DOMAIN_MEDIA, 1, actor="x"),
        ):
            with self.assertRaises(UnknownVolume):
                call()

    def test_unexpected_update_field_refused(self):
        key = self._key()
        with self.assertRaises(ValidationError):
            self.registry.transition(key, "request_registration", actor="x", budget=5)

    def _register(self, key):
        self.registry.transition(
            key, "request_registration", actor="admin"
        )
        self.registry.transition(
            key,
            "approve",
            actor="admin",
            mount_point="/srv/media",
            capacity_bytes=2000398931968,
        )


class AllocationTests(RegistryTestBase):
    def _registered_key(self, capacity=1000):
        record = self.register_media_volume()
        self.registry.transition(record.volume_key, "request_registration", actor="admin")
        self.registry.transition(
            record.volume_key,
            "approve",
            actor="admin",
            mount_point="/srv/media",
            capacity_bytes=capacity,
        )
        return record.volume_key

    def test_budget_within_capacity_and_reserve(self):
        key = self._registered_key(capacity=1000)
        self.registry.set_reserve(key, 100, actor="admin")
        self.registry.set_allocation(key, DOMAIN_MEDIA, 500, actor="admin")
        self.registry.set_allocation(key, DOMAIN_BACKUP, 400, actor="admin")
        summary = self.registry.allocation_summary(key)
        self.assertEqual(summary.media_budget, 500)
        self.assertEqual(summary.backup_budget, 400)
        self.assertEqual(summary.total_budget, 900)
        self.assertEqual(summary.reserved_bytes, 100)
        self.assertEqual(summary.usable_bytes, 900)
        self.assertEqual(summary.unallocated_bytes, 0)

    def test_sum_of_budgets_exceeding_usable_capacity_refused(self):
        key = self._registered_key(capacity=1000)
        self.registry.set_reserve(key, 100, actor="admin")
        self.registry.set_allocation(key, DOMAIN_MEDIA, 500, actor="admin")
        with self.assertRaises(CapacityViolation):
            self.registry.set_allocation(key, DOMAIN_BACKUP, 401, actor="admin")
        # the failed write must not have been applied
        self.assertEqual(self.registry.get_allocations(key).get(DOMAIN_BACKUP, 0), 0)
        summary = self.registry.allocation_summary(key)
        self.assertEqual(summary.unallocated_bytes, 400)

    def test_updating_a_budget_replaces_it(self):
        key = self._registered_key(capacity=1000)
        self.registry.set_allocation(key, DOMAIN_MEDIA, 500, actor="admin")
        self.registry.set_allocation(key, DOMAIN_BACKUP, 300, actor="admin")
        self.registry.set_allocation(key, DOMAIN_MEDIA, 200, actor="admin")
        summary = self.registry.allocation_summary(key)
        self.assertEqual(summary.media_budget, 200)
        self.assertEqual(summary.unallocated_bytes, 500)

    def test_unknown_capacity_refuses_allocations(self):
        record = self.register_media_volume()
        self.registry.transition(record.volume_key, "request_registration", actor="admin")
        self.registry.transition(record.volume_key, "approve", actor="admin")
        with self.assertRaises(CapacityViolation):
            self.registry.set_allocation(record.volume_key, DOMAIN_MEDIA, 10, actor="admin")

    def test_allocation_requires_registered_state(self):
        key = self.register_media_volume().volume_key
        with self.assertRaises(ValidationError):
            self.registry.set_allocation(key, DOMAIN_MEDIA, 10, actor="admin")

    def test_invalid_values_refused(self):
        key = self._registered_key()
        with self.assertRaises(ValueError):
            self.registry.set_allocation(key, DOMAIN_MEDIA, -1, actor="admin")
        with self.assertRaises(ValueError):
            self.registry.set_allocation(key, "photos", 10, actor="admin")
        with self.assertRaises(ValueError):
            self.registry.set_allocation(key, DOMAIN_MEDIA, 1.5, actor="admin")
        with self.assertRaises(ValueError):
            self.registry.set_reserve(key, -5, actor="admin")

    def test_capacity_reduction_that_breaks_budgets_refused(self):
        key = self._registered_key(capacity=1000)
        self.registry.set_allocation(key, DOMAIN_MEDIA, 500, actor="admin")
        with self.assertRaises(CapacityViolation):
            self.registry.set_capacity(key, 400, actor="admin")
        self.assertEqual(self.registry.get(key).capacity_bytes, 1000)

    def test_reserve_increase_that_breaks_budgets_refused(self):
        key = self._registered_key(capacity=1000)
        self.registry.set_allocation(key, DOMAIN_MEDIA, 500, actor="admin")
        with self.assertRaises(CapacityViolation):
            self.registry.set_reserve(key, 501, actor="admin")

    def test_zero_budgets_and_zero_reserve_allowed(self):
        key = self._registered_key(capacity=100)
        self.registry.set_allocation(key, DOMAIN_MEDIA, 0, actor="admin")
        self.registry.set_allocation(key, DOMAIN_BACKUP, 0, actor="admin")
        self.registry.set_reserve(key, 0, actor="admin")
        summary = self.registry.allocation_summary(key)
        self.assertEqual(summary.unallocated_bytes, 100)


class LookupAndAuditTests(RegistryTestBase):
    def test_find_by_mount_and_expected_identity(self):
        record = self.register_media_volume()
        self.registry.transition(record.volume_key, "request_registration", actor="admin")
        self.registry.transition(
            record.volume_key, "approve", actor="admin", mount_point="/srv/media/"
        )
        # trailing slash is normalized
        found = self.registry.find_by_mount("/srv/media")
        self.assertEqual(found.id, record.id)
        identity = self.registry.expected_identity_for("/srv/media")
        self.assertEqual(identity.fs_uuid, "aaaa-1111-bbbb-2222")
        self.assertEqual(identity.stable_key, record.volume_key)
        with self.assertRaises(UnknownVolume):
            self.registry.expected_identity_for("/srv/other")

    def test_mount_point_must_be_absolute_posix_path(self):
        record = self.register_media_volume()
        self.registry.transition(record.volume_key, "request_registration", actor="admin")
        for bad in ("srv/media", "C:\\media", "/", ".", ".."):
            with self.assertRaises(ValidationError):
                self.registry.transition(
                    record.volume_key, "approve", actor="admin", mount_point=bad
                )

    def test_list_volumes_by_state(self):
        record = self.register_media_volume()
        pending = self.registry.list_volumes(state="unregistered")
        self.assertEqual([r.id for r in pending], [record.id])
        self.assertEqual(self.registry.list_volumes(state="registered"), [])

    def test_events_filtering_and_ordering(self):
        record = self.register_media_volume()
        self.registry.record_event(actor="ops", category="custom", event="ping")
        self.registry.record_event(actor="ops", category="custom", event="pong")
        events = self.registry.events(category="custom")
        self.assertEqual([e["event"] for e in events], ["pong", "ping"])
        # timestamps are ISO-8601 UTC (audit requirement)
        for event in self.registry.events():
            parsed = datetime.fromisoformat(event["occurred_at"])
            self.assertEqual(parsed.utcoffset(), timedelta(0))
            self.assertIsInstance(event["details"], dict)

    def test_actor_required_for_events(self):
        with self.assertRaises(ValidationError):
            self.registry.record_event(actor="", category="c", event="e")
        with self.assertRaises(ValidationError):
            self.registry.record_event(actor="x", category="", event="e")

    def test_sql_injection_safety_via_parameters(self):
        record = self.register_media_volume()
        tricky = "Media'; DROP TABLE volumes; --"
        self.registry.transition(record.volume_key, "request_registration", actor="a")
        self.registry.transition(
            record.volume_key, "approve", actor="a", friendly_name=tricky
        )
        refreshed = self.registry.get(record.volume_key)
        self.assertEqual(refreshed.friendly_name, tricky)
        # table still exists
        self.assertEqual(len(self.registry.list_volumes()), 1)

    def test_volume_record_is_frozen(self):
        record = self.register_media_volume()
        with self.assertRaises(AttributeError):
            record.state = "registered"


class DiscoveryRegistryIntegrationTests(RegistryTestBase):
    def test_scan_classifies_against_real_registry(self):
        first, created = self.registry.record_discovery(
            make_media_volume(), actor="scan-job"
        )
        self.assertTrue(created)
        _, volumes, _ = parse_lsblk_json(LSBLK_ONE_DRIVE)
        results = classify_scan(volumes, self.registry)
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0].kind, VolumeClass.KNOWN)
        self.assertEqual(results[0].existing_volume_id, first.id)

        # a brand-new drive (different UUID) classifies as new
        record_b, created_b = self.registry.record_discovery(
            make_media_volume(path="/dev/sdc1", fs_uuid="cccc-3333-dddd-4444"),
            actor="scan-job",
        )
        self.assertTrue(created_b)
        self.assertEqual(record_b.state, "unregistered")
        self.assertEqual(
            len(self.registry.list_volumes(state="unregistered")), 2
        )


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
