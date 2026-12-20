"""Unit tests for the SQLite volume registry (schema v1) and its state
machine, plus the end-to-end discovery → classification → registry flow.

Every database lives in a temp directory created by ``tempfile`` and is
deleted afterwards; no test database is ever committed (``.gitignore``
excludes ``*.sqlite3``/``*.db`` regardless).
"""

from __future__ import annotations

import hashlib
import json
import posixpath
import sqlite3
import tempfile
import threading
import time
import unittest
import uuid
from contextlib import closing
from datetime import datetime, timedelta
from pathlib import Path

from storage import registry as registry_module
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


def make_media_volume(path="/dev/sdb1", fs_uuid="aaaa-1111-bbbb-2222", mount_observed=True):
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
        mount_observed=mount_observed,
        source="lsblk",
    )


class RegistryTestBase(unittest.TestCase):
    def setUp(self):
        self.db_path = make_test_db_path(prefix="registry")
        self.registry = StorageRegistry(self.db_path)

    def _cleanup_db_files(self, db_path=None):
        """Remove a DB and its SQLite side files.

        Fails loudly (raises) if a file cannot be removed — cleanup failures
        are never silently swallowed (finding F4).
        """
        target = Path(str(db_path if db_path is not None else self.db_path))
        for suffix in ("", "-journal", "-wal", "-shm"):
            path = Path(str(target) + suffix)
            if not path.exists():
                continue
            last_error = None
            for _attempt in range(3):  # tolerate transient Windows AV locks
                try:
                    path.unlink()
                    last_error = None
                    break
                except OSError as exc:
                    last_error = exc
                    time.sleep(0.05)
            if last_error is not None:
                raise last_error

    def tearDown(self):
        self._cleanup_db_files()

    def _tables(self, path):
        """Sorted user-visible table names of one database (helper)."""
        with closing(sqlite3.connect(str(path))) as conn:
            return sorted(
                row[0]
                for row in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type = 'table'"
                )
            )

    def register_media_volume(self, actor="test-admin"):
        record, created = self.registry.record_discovery(make_media_volume(), actor=actor)
        self.assertTrue(created)
        return record


class SchemaTests(RegistryTestBase):
    def test_schema_version_is_one(self):
        with closing(sqlite3.connect(str(self.db_path))) as conn:  # F4: explicit close
            row = conn.execute("SELECT version FROM schema_version").fetchone()
        self.assertEqual(row[0], SCHEMA_VERSION)

    def test_tables_and_constraints_exist(self):
        with closing(sqlite3.connect(str(self.db_path))) as conn:  # F4: explicit close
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
        with closing(sqlite3.connect(str(self.db_path))) as conn:  # F4: explicit close
            conn.execute("DROP TABLE schema_version")
            conn.execute(
                "CREATE TABLE schema_version "
                "(version INTEGER PRIMARY KEY, applied_at TEXT NOT NULL)"
            )
            conn.execute("INSERT INTO schema_version VALUES (2, 'old')")
            conn.commit()
        with self.assertRaises(SchemaError):
            StorageRegistry(self.db_path)
        # the DB must not have been modified by the failed open
        with closing(sqlite3.connect(str(self.db_path))) as conn:  # F4: explicit close
            row = conn.execute("SELECT version FROM schema_version").fetchone()
        self.assertEqual(row[0], 2)

    def test_state_check_constraint_enforced(self):
        with closing(sqlite3.connect(str(self.db_path))) as conn:  # F4: explicit close
            with self.assertRaises(sqlite3.IntegrityError):
                conn.execute(
                    "INSERT INTO volumes (volume_key, state, created_at, updated_at)"
                    " VALUES ('fs:x', 'active', 'now', 'now')"
                )

    def test_fs_uuid_is_unique_across_volumes(self):
        """Brief criterion 3: unique fs_uuid (DB-level backstop)."""
        record = self.register_media_volume()
        with closing(sqlite3.connect(str(self.db_path))) as conn:  # F4: explicit close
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
            mount_observed=True,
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
            mount_observed=True,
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


def _registered_key(registry, capacity):
    """Record → request → approve one volume and return its stable key."""
    record, _ = registry.record_discovery(make_media_volume(), actor="test-admin")
    registry.transition(record.volume_key, "request_registration", actor="admin")
    registry.transition(
        record.volume_key,
        "approve",
        actor="admin",
        mount_point="/srv/media",
        capacity_bytes=capacity,
    )
    return record.volume_key


class RemediationRegressions(RegistryTestBase):
    """Regression tests for review findings F1–F6 (SPR1-A8-01 §6).

    Each test is written so it FAILS (error or assertion) against the
    pre-fix code on ``develop`` (merge dfc135a) and passes after the fix.
    """

    # ------------------------------------------------------------------ F1

    def test_f1_concurrent_writers_cannot_persist_violating_budgets(self):
        """F1: two racing writers must serialize; sum-of-budgets never persists
        violated.  The patched ``_budgets_for`` forces maximal interleaving on
        pre-fix code (validation runs outside the write transaction there,
        ``conn.in_transaction`` is False), reproducing the review's probe P4.
        """
        key = _registered_key(self.registry, capacity=1000)
        barrier = threading.Barrier(2)
        outcomes = {}
        original = StorageRegistry._budgets_for
        race_active = {"on": False}
        engaged = threading.local()

        def patched(registry_self, conn, volume_id):
            # Engage at most once per thread: pre-fix code calls _budgets_for
            # both for validation (outside any transaction) and again inside
            # the stale-summary second connection.
            if race_active["on"] and not conn.in_transaction:
                if not getattr(engaged, "armed", False):
                    engaged.armed = True
                    barrier.wait(timeout=10)
            return original(registry_self, conn, volume_id)

        def writer(domain):
            try:
                self.registry.set_allocation(key, domain, 600, actor="writer")
                outcomes[domain] = "accepted"
            except CapacityViolation:
                outcomes[domain] = "refused"
            except sqlite3.OperationalError as exc:  # pre-fix signature: lock clash
                outcomes[domain] = f"locked: {exc}"

        StorageRegistry._budgets_for = patched
        threads = [
            threading.Thread(target=writer, args=(domain,))
            for domain in (DOMAIN_MEDIA, DOMAIN_BACKUP)
        ]
        try:
            race_active["on"] = True
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join(timeout=15)
        finally:
            StorageRegistry._budgets_for = original
            race_active["on"] = False

        self.assertFalse(any(t.is_alive() for t in threads), "writer threads hung")
        # Post-fix invariant: exactly one writer accepted; the other was
        # refused with CapacityViolation. Pre-fix outcomes fail this assertion
        # (either both accepted, or one died with a lock error).
        statuses = sorted(outcomes.values())
        self.assertEqual(statuses, ["accepted", "refused"], outcomes)
        # The persisted state must satisfy the invariant.
        budgets = self.registry.get_allocations(key)
        self.assertLessEqual(sum(budgets.values()), 1000)
        # Reads must never raise on persisted data.
        summary = self.registry.allocation_summary(key)
        self.assertEqual(summary.total_budget, sum(budgets.values()))

    def test_f1_corrective_write_restores_invariant_after_simulated_legacy_state(self):
        """F1 supporting: after a (simulated, pre-fix-era) violating persisted
        state, a corrective write that restores the invariant must succeed and
        return a valid summary."""
        key = _registered_key(self.registry, capacity=1000)
        volume_id = self.registry.find_by_key(key).id
        with closing(sqlite3.connect(str(self.db_path))) as conn:
            conn.execute(
                "INSERT INTO allocations (volume_id, domain, budget_bytes, created_at,"
                " updated_at) VALUES (?, 'media', 600, 'x', 'x')",
                (volume_id,),
            )
            conn.execute(
                "INSERT INTO allocations (volume_id, domain, budget_bytes, created_at,"
                " updated_at) VALUES (?, 'backup', 600, 'x', 'x')",
                (volume_id,),
            )
            conn.commit()
        # The corrupt state is surfaced loudly, never hidden.
        with self.assertRaises(CapacityViolation):
            self.registry.allocation_summary(key)
        # A corrective write that restores the invariant commits.
        summary = self.registry.set_allocation(key, DOMAIN_MEDIA, 400, actor="admin")
        self.assertEqual(summary.total_budget, 1000)
        fresh = self.registry.allocation_summary(key)
        self.assertEqual(fresh.total_budget, 1000)

    # ------------------------------------------------------------------ F2

    def test_f2_refused_foreign_db_is_never_modified(self):
        """F2: a truly foreign DB (unrelated table, no version stamp) must be
        refused WITHOUT the v1 DDL touching it."""
        path = make_test_db_path(prefix="foreign")
        self.addCleanup(self._cleanup_db_files, path)  # F4: clean auxiliary DB too
        with closing(sqlite3.connect(str(path))) as conn:
            conn.execute("CREATE TABLE user_notes (id INTEGER PRIMARY KEY, note TEXT)")
            conn.execute("INSERT INTO user_notes VALUES (1, 'keep me')")
            conn.commit()
        before = self._tables(path)
        self.assertEqual(before, ["user_notes"])
        with self.assertRaises(SchemaError):
            StorageRegistry(path)
        self.assertEqual(self._tables(path), before)
        with closing(sqlite3.connect(str(path))) as conn:
            self.assertEqual(
                conn.execute("SELECT note FROM user_notes WHERE id = 1").fetchone()[0],
                "keep me",
            )

    def test_f2_refused_wrong_version_db_is_never_modified(self):
        """F2: a DB stamped with a foreign version must not gain empty v1
        tables from a refused open."""
        path = make_test_db_path(prefix="wrongver")
        self.addCleanup(self._cleanup_db_files, path)  # F4: clean auxiliary DB too
        with closing(sqlite3.connect(str(path))) as conn:
            conn.execute(
                "CREATE TABLE schema_version "
                "(version INTEGER PRIMARY KEY, applied_at TEXT NOT NULL)"
            )
            conn.execute("INSERT INTO schema_version VALUES (2, 'old')")
            conn.commit()
        before = self._tables(path)
        self.assertEqual(before, ["schema_version"])
        with self.assertRaises(SchemaError):
            StorageRegistry(path)
        self.assertEqual(self._tables(path), before)

    def test_f2_non_database_file_refused_without_modification(self):
        """F2: a non-SQLite file must raise SchemaError and stay byte-identical."""
        path = make_test_db_path(prefix="notdb")
        self.addCleanup(self._cleanup_db_files, path)  # F4: clean auxiliary file too
        path.write_text("this is not a sqlite database", encoding="utf-8")
        before = path.read_text(encoding="utf-8")
        with self.assertRaises(SchemaError):
            StorageRegistry(path)
        self.assertEqual(path.read_text(encoding="utf-8"), before)

    # ------------------------------------------------------------------ F3

    def test_f3_blkid_fallback_root_partition_cannot_be_recorded(self):
        """F3: when mount state is unobservable (blkid fallback), the volume
        cannot be proven NOT to be the root filesystem — recording, and hence
        registration/approval, is refused."""
        root_via_fallback = DiscoveredVolume(
            identity=VolumeIdentity(
                fs_uuid="rootfs-uuid-0001",
                partition_uuid="cafe0001-02",
                serial="ROOTSERIAL",
                wwn=None,
                fstype="ext4",
                device_hint="/dev/nvme0n1p2",
            ),
            device_path="/dev/nvme0n1p2",
            size_bytes=124520939520,
            fstype="ext4",
            mount_points=(),
            mounts_root=False,  # meaningless on the fallback path
            mount_observed=False,
            source="blkid",
        )
        with self.assertRaises(ValidationError) as ctx:
            self.registry.record_discovery(root_via_fallback, actor="scan-job")
        message = str(ctx.exception).lower()
        self.assertIn("unobservable", message)
        self.assertIn("root", message)
        # Nothing recorded → nothing can ever be approved.
        self.assertEqual(self.registry.list_volumes(), [])

    def test_f3_any_volume_with_unobservable_mount_state_is_refused(self):
        """F3: the refusal is about observability, not just the root device."""
        vol = make_media_volume(mount_observed=False)
        with self.assertRaises(ValidationError) as ctx:
            self.registry.record_discovery(vol, actor="scan-job")
        self.assertIn("unobservable", str(ctx.exception).lower())
        self.assertEqual(self.registry.list_volumes(), [])

    # ------------------------------------------------------------------ F4

    def test_f4_no_db_files_left_behind_after_cleanup(self):
        """F4: DB and side files are actually removed by cleanup (loud on
        failure); the README's 'deleted in tearDown' claim becomes true on
        Windows."""
        record = self.register_media_volume()
        self.registry.transition(record.volume_key, "request_registration", actor="admin")
        self.registry.transition(
            record.volume_key, "approve", actor="admin", mount_point="/srv/media",
            capacity_bytes=1000,
        )
        self._cleanup_db_files()
        for suffix in ("", "-journal", "-wal", "-shm"):
            self.assertFalse(
                Path(str(self.db_path) + suffix).exists(),
                f"leftover file: {self.db_path}{suffix}",
            )

    # ------------------------------------------------------------------ F6

    def test_f6_set_allocation_returns_post_commit_summary(self):
        """F6: the returned summary reflects the write just committed, and
        equals a fresh authoritative read."""
        key = _registered_key(self.registry, capacity=1000)
        first = self.registry.set_allocation(key, DOMAIN_MEDIA, 500, actor="admin")
        self.assertEqual(first.media_budget, 500)
        second = self.registry.set_allocation(key, DOMAIN_MEDIA, 200, actor="admin")
        self.assertEqual(second.media_budget, 200)  # pre-fix: stale 500
        self.assertEqual(second.total_budget, 200)
        fresh = self.registry.allocation_summary(key)
        self.assertEqual(second, fresh)

    def test_f6_set_reserve_returns_post_commit_summary(self):
        key = _registered_key(self.registry, capacity=1000)
        summary = self.registry.set_reserve(key, 100, actor="admin")
        self.assertEqual(summary.reserved_bytes, 100)
        self.assertEqual(summary.usable_bytes, 900)
        self.assertEqual(summary, self.registry.allocation_summary(key))


def _file_sha256(path):
    """sha256 of one file's bytes (byte-identity checks, findings N1)."""
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


class ReReviewRegressions(RegistryTestBase):
    """Regression tests for re-review findings N1/N2 (SPR1-A8-02 §5).

    Written so each test FAILS (error or assertion) against the pre-fix code
    (SPR1-A2-02 tip, integrated into main as a3984a6) and passes after the fix.
    """

    # ------------------------------------------------------------------ N1

    def test_n1_name_colliding_wrong_shape_tables_refused_byte_identical_stable(self):
        """N1: a foreign DB whose table merely NAMES itself ``volumes`` with an
        incompatible shape must be refused with ``SchemaError`` (never a raw
        ``OperationalError``), leaving the DB byte-identical, and repeated
        opens must stay stable (no repeat-write loop)."""
        path = make_test_db_path(prefix="collide")
        self.addCleanup(self._cleanup_db_files, path)
        with closing(sqlite3.connect(str(path))) as conn:
            conn.execute("CREATE TABLE volumes (id INTEGER PRIMARY KEY, note TEXT)")
            conn.execute("INSERT INTO volumes VALUES (1, 'precious foreign data')")
            conn.commit()
        before_hash = _file_sha256(path)
        before_tables = self._tables(path)
        self.assertEqual(before_tables, ["volumes"])

        with self.assertRaises(SchemaError):
            StorageRegistry(path)
        self.assertEqual(_file_sha256(path), before_hash, "refused open wrote to the DB")
        self.assertEqual(self._tables(path), before_tables, "refused open added tables")

        # N1(d): repeated opens after the refusal are stable — same refusal,
        # still zero writes.
        for _ in range(2):
            with self.assertRaises(SchemaError):
                StorageRegistry(path)
        self.assertEqual(_file_sha256(path), before_hash)
        self.assertEqual(self._tables(path), before_tables)

        # The foreign data itself must be intact.
        with closing(sqlite3.connect(str(path))) as conn:
            self.assertEqual(
                conn.execute("SELECT note FROM volumes WHERE id = 1").fetchone()[0],
                "precious foreign data",
            )

    def test_n1_failed_recovery_is_atomic_and_raises_schema_error(self):
        """N1(b)+(c): a sqlite3.Error during recovery DDL becomes SchemaError
        and the transaction rolls back — no partial schema persists."""
        path = make_test_db_path(prefix="recoveryfail")
        self.addCleanup(self._cleanup_db_files, path)
        # A brand-new (empty) file so the recovery path runs on open.
        Path(path).write_bytes(b"")

        broken = [
            "CREATE TABLE IF NOT EXISTS schema_version ("
            " version INTEGER NOT NULL PRIMARY KEY CHECK (version = 1),"
            " applied_at TEXT NOT NULL)",
            "CREATE TABLE this_statement_is_broken (",  # fails mid-recovery
        ]
        original = registry_module.SCHEMA_STATEMENTS
        registry_module.SCHEMA_STATEMENTS = broken
        try:
            with self.assertRaises(SchemaError):
                StorageRegistry(path)
        finally:
            registry_module.SCHEMA_STATEMENTS = original

        # Rollback: no partial schema state was persisted.
        self.assertEqual(self._tables(path), [], "partial DDL survived the refusal")
        # And a healthy open afterwards succeeds (state is still fresh).
        registry = StorageRegistry(path)
        self.assertEqual(registry.SCHEMA_VERSION, SCHEMA_VERSION)

    def test_n1_interrupted_v1_init_recovery_still_completes(self):
        """N1 positive control: a legit interrupted v1 init (correct-shaped
        partial tables, no stamp) is still recovered idempotently."""
        path = make_test_db_path(prefix="interrupted")
        self.addCleanup(self._cleanup_db_files, path)
        with closing(sqlite3.connect(str(path))) as conn:
            for statement in registry_module.SCHEMA_STATEMENTS[:2]:
                conn.execute(statement)  # schema_version + volumes, then "crash"
            conn.commit()
        self.assertEqual(self._tables(path), ["schema_version", "volumes"])

        registry = StorageRegistry(path)  # must complete the init, not refuse
        self.assertEqual(
            set(self._tables(path)),
            {"schema_version", "volumes", "allocations", "audit_events"},
        )
        # The recovered registry is fully usable.
        record, created = registry.record_discovery(make_media_volume(), actor="scan-job")
        self.assertTrue(created)
        self.assertEqual(record.state, "unregistered")

    # ------------------------------------------------------------------ N2

    def test_n2_v1_stamped_db_with_foreign_tables_refused(self):
        """N2: registry databases are dedicated — a v1 stamp plus foreign
        tables is refused (zero writes), foreign data intact."""
        path = make_test_db_path(prefix="stampforeign")
        self.addCleanup(self._cleanup_db_files, path)
        StorageRegistry(path)  # create a legit v1 registry first
        with closing(sqlite3.connect(str(path))) as conn:
            conn.execute("CREATE TABLE user_notes (id INTEGER PRIMARY KEY, note TEXT)")
            conn.execute("INSERT INTO user_notes VALUES (1, 'hello')")
            conn.commit()
        before_tables = self._tables(path)

        with self.assertRaises(SchemaError):
            StorageRegistry(path)  # pre-fix: adopted the DB (no refusal)

        # Nothing was modified by the refused open.
        self.assertEqual(self._tables(path), before_tables)
        with closing(sqlite3.connect(str(path))) as conn:
            self.assertEqual(
                conn.execute("SELECT note FROM user_notes WHERE id = 1").fetchone()[0],
                "hello",
            )


class BacklogQuirkRegressions(RegistryTestBase):
    """SPR2-A2-03 (SPR2-A8-01 backlog quirk): ``allocation_summary()`` on a
    volume whose PERSISTED capacity is NULL used to raise ``TypeError``
    (``int(None)`` inside the summary build) instead of failing closed.

    Post-fix contract: it raises :class:`CapacityViolation` — never
    ``TypeError`` — with a label consistent with the
    ``target_allocation_inconsistent`` corruption semantics (F-5,
    SPR2-A8-01): persisted allocations require known capacity, so a NULL
    persisted capacity behind allocation state is a violation of the
    registry invariant surfaced loudly, never a crash.
    """

    def _registered_null_capacity_key(self):
        """A registered volume that never received a capacity (NULL)."""
        record = self.register_media_volume()
        self.registry.transition(record.volume_key, "request_registration", actor="admin")
        self.registry.transition(
            record.volume_key, "approve", actor="admin", mount_point="/srv/media"
        )
        self.assertIsNone(self.registry.get(record.volume_key).capacity_bytes)
        return record.volume_key

    def _insert_allocation_row(self, volume_key, domain=DOMAIN_MEDIA, budget=500):
        """Direct-SQL persisted allocation row (bypasses the API, like a
        legacy/direct-write database; mirrors the F1 legacy-state test)."""
        volume_id = self.registry.find_by_key(volume_key).id
        with closing(sqlite3.connect(str(self.db_path))) as conn:
            conn.execute(
                "INSERT INTO allocations (volume_id, domain, budget_bytes, "
                "created_at, updated_at) VALUES (?, ?, ?, 'x', 'x')",
                (volume_id, domain, budget),
            )
            conn.commit()

    def test_null_capacity_with_persisted_allocations_raises_capacity_violation(self):
        """The corruption shape: allocation rows persisted under a NULL
        capacity. Pre-fix this raised TypeError; post-fix it must raise
        CapacityViolation (fail closed, never a crash)."""
        key = self._registered_null_capacity_key()
        self._insert_allocation_row(key, domain=DOMAIN_MEDIA, budget=500)
        with self.assertRaises(CapacityViolation):
            self.registry.allocation_summary(key)

    def test_null_capacity_without_allocations_raises_capacity_violation(self):
        """Even with zero allocation rows, a summary cannot be built from an
        unknown capacity: CapacityViolation, never TypeError."""
        key = self._registered_null_capacity_key()
        self.assertEqual(self.registry.get_allocations(key), {})
        with self.assertRaises(CapacityViolation):
            self.registry.allocation_summary(key)

    def test_null_capacity_violation_message_names_the_persisted_state_invariant(self):
        """The corruption label must be consistent with the
        ``target_allocation_inconsistent`` semantics: persisted allocations
        require known capacity (possible corruption), not a Python error."""
        key = self._registered_null_capacity_key()
        self._insert_allocation_row(key, domain=DOMAIN_BACKUP, budget=100)
        with self.assertRaises(CapacityViolation) as ctx:
            self.registry.allocation_summary(key)
        message = str(ctx.exception)
        self.assertIn("persisted allocations require known capacity", message)
        self.assertIn("target_allocation_inconsistent", message)
        self.assertIn(key, message)


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
