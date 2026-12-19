"""Unit tests for the migration preflight (SPR2-A2-01, ARCHITECTURE §7.10).

Covers: capacity preflight (allocation-math reuse, boundary, unknown
capacity), identity checks (registered + distinct keys), plan object and
verification policy, and the approval-token gate: source deletion is never
representable without an explicit approved action, and approval re-verifies
the plan against current registry state.  No filesystem I/O anywhere.
"""

from __future__ import annotations

import json
import tempfile
import unittest
import uuid
from pathlib import Path

from storage.discovery import DiscoveredVolume
from storage.identity import VolumeIdentity
from storage.migration import (
    MigrationItem,
    MigrationPlan,
    MigrationPreflight,
    MigrationPreflightError,
    SourceDeletionAction,
    SourceDeletionNotAllowed,
    VerificationPolicy,
)
from storage.registry import StorageRegistry


def make_test_db_path(prefix):
    workspace_tmp = Path(__file__).resolve().parent.parent.parent / "tmp" / "spr2-a2-01-tests"
    token = uuid.uuid4().hex[:12]
    try:
        workspace_tmp.mkdir(parents=True, exist_ok=True)
        return workspace_tmp / f"{prefix}-{token}.sqlite3"
    except OSError:
        return Path(tempfile.gettempdir()) / f"olympus-{prefix}-{token}.sqlite3"


SOURCE_KEY = "fs:aaaa1111bbbb2222"   # fs_uuid aaaa-1111-bbbb-2222
TARGET_KEY = "fs:cccc3333dddd4444"   # fs_uuid cccc-3333-dddd-4444
APPROVED_AT = "2026-12-20T12:00:00+00:00"


def make_discovered(fs_uuid, serial, device, label):
    return DiscoveredVolume(
        identity=VolumeIdentity(
            fs_uuid=fs_uuid,
            partition_uuid=f"part-{serial}",
            serial=serial,
            wwn=f"0x50000000000{serial[-4:]}",
            fstype="ext4",
            label=label,
            device_hint=device,
        ),
        device_path=device,
        size_bytes=2_000_000_000_000,
        fstype="ext4",
        label=label,
        mount_points=(),
        mounts_root=False,
        mount_observed=True,
        source="lsblk",
    )


def item(rel_path="movies/x.mkv", size_bytes=100, critical=False, checksum=None):
    return MigrationItem(
        rel_path=rel_path, size_bytes=size_bytes, critical=critical, checksum=checksum
    )


class MigrationTestBase(unittest.TestCase):
    def setUp(self):
        self.db_path = make_test_db_path("migration-registry")
        self.paths = [self.db_path]
        self.registry = StorageRegistry(self.db_path)
        self.preflight = MigrationPreflight(self.registry)
        self._register_volumes()

    def tearDown(self):
        for path in self.paths:
            for suffix in ("", "-journal", "-wal", "-shm"):
                candidate = Path(str(path) + suffix)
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

    def _register_volumes(self, target_capacity=1_000_000):
        for fs_uuid, serial, device, label, mount in (
            ("aaaa-1111-bbbb-2222", "SER-SRC", "/dev/sdb1", "source", "/srv/old"),
            ("cccc-3333-dddd-4444", "SER-DST", "/dev/sdc1", "target", "/srv/new"),
        ):
            key = f"fs:{fs_uuid.replace('-', '')}"
            self.registry.record_discovery(
                make_discovered(fs_uuid, serial, device, label), actor="scan"
            )
            self.registry.transition(key, "request_registration", actor="admin")
            updates = {"mount_point": mount}
            if target_capacity is not None and key == TARGET_KEY:
                updates["capacity_bytes"] = target_capacity
            self.registry.transition(key, "approve", actor="admin", **updates)

    def _plan(self, items=None, reserve_bytes=0, **kwargs):
        if items is None:
            items = (item(size_bytes=100), item("movies/y.mkv", size_bytes=200))
        return self.preflight.plan(
            source_key=SOURCE_KEY,
            target_key=TARGET_KEY,
            items=items,
            actor="admin",
            reserve_bytes=reserve_bytes,
            **kwargs,
        )

    def _approve(self, plan, **kwargs):
        return self.preflight.approve_source_deletion(
            plan,
            approved_by=kwargs.pop("approved_by", "owner"),
            approved_at=kwargs.pop("approved_at", APPROVED_AT),
            **kwargs,
        )


class ItemValidationTests(unittest.TestCase):
    def test_valid_item(self):
        parsed = item("movies/Big Movie (2024)/file.mkv", 5, True, "sha256:abc")
        self.assertEqual(parsed.rel_path, "movies/Big Movie (2024)/file.mkv")
        self.assertTrue(parsed.critical)

    def test_rejects_absolute_traversal_backslash_empty(self):
        for rel_path in ("/movies/x.mkv", "movies/../etc", "a\\b", "", "  ", "./x"):
            with self.assertRaises(MigrationPreflightError) as ctx:
                item(rel_path, 1)
            self.assertEqual(ctx.exception.reason, "invalid_item", rel_path)

    def test_rejects_bad_size_and_checksum_and_critical(self):
        with self.assertRaises(MigrationPreflightError):
            item(size_bytes=-1)
        with self.assertRaises(MigrationPreflightError):
            item(size_bytes=True)
        with self.assertRaises(MigrationPreflightError):
            item(checksum="   ")
        with self.assertRaises(MigrationPreflightError):
            MigrationItem(rel_path="a", size_bytes=1, critical="yes")

    def test_item_to_dict_json_safe(self):
        payload = json.dumps(item().to_dict())
        self.assertIn("movies/x.mkv", payload)


class PlanTests(MigrationTestBase):
    def test_plan_happy_path_records_policy_and_no_deletion(self):
        items = (
            item("a.mkv", 100),
            item("b.mkv", 200, critical=True, checksum="sha256:bb"),
        )
        plan = self._plan(items=items, reserve_bytes=50, note="move library")
        self.assertEqual(plan.source_key, SOURCE_KEY)
        self.assertEqual(plan.target_key, TARGET_KEY)
        self.assertEqual(plan.item_count, 2)
        self.assertEqual(plan.total_bytes, 300)
        self.assertEqual(
            plan.verification,
            VerificationPolicy(count_and_size=True, checksum_critical=True),
        )
        self.assertEqual(plan.reserve_bytes, 50)
        self.assertIsNone(plan.source_deletion)
        self.assertEqual(plan.created_by, "admin")
        self.assertEqual(plan.note, "move library")

    def test_plan_preserves_caller_item_order(self):
        plan = self._plan(items=(item("z.mkv", 1), item("a.mkv", 2), item("m.mkv", 3)))
        self.assertEqual(
            [i.rel_path for i in plan.items], ["z.mkv", "a.mkv", "m.mkv"]
        )

    def test_plan_audits_migration_plan_created(self):
        self._plan()
        events = self.registry.events(category="migration")
        self.assertEqual(events[0]["event"], "migration_plan_created")
        self.assertEqual(events[0]["details"]["plan"]["item_count"], 2)

    def test_rejects_empty_selection_and_duplicates(self):
        with self.assertRaises(MigrationPreflightError) as ctx:
            self._plan(items=())
        self.assertEqual(ctx.exception.reason, "empty_selection")
        with self.assertRaises(MigrationPreflightError) as ctx:
            self._plan(items=(item("a.mkv", 1), item("a.mkv", 2)))
        self.assertEqual(ctx.exception.reason, "duplicate_item")

    def test_rejects_non_item_and_bad_reserve(self):
        with self.assertRaises(MigrationPreflightError):
            self._plan(items=("a.mkv",))
        with self.assertRaises(MigrationPreflightError) as ctx:
            self._plan(reserve_bytes=-5)
        self.assertEqual(ctx.exception.reason, "invalid_reserve")

    def test_rejects_unknown_source_and_target(self):
        with self.assertRaises(MigrationPreflightError) as ctx:
            self.preflight.plan(
                source_key="fs:ghost", target_key=TARGET_KEY,
                items=(item(),), actor="admin",
            )
        self.assertEqual(ctx.exception.reason, "unknown_source_volume")
        with self.assertRaises(MigrationPreflightError) as ctx:
            self.preflight.plan(
                source_key=SOURCE_KEY, target_key="fs:ghost",
                items=(item(),), actor="admin",
            )
        self.assertEqual(ctx.exception.reason, "unknown_target_volume")

    def test_rejects_same_volume(self):
        with self.assertRaises(MigrationPreflightError) as ctx:
            self.preflight.plan(
                source_key=SOURCE_KEY, target_key=SOURCE_KEY,
                items=(item(),), actor="admin",
            )
        self.assertEqual(ctx.exception.reason, "same_volume")

    def test_rejects_unregistered_states(self):
        self.registry.transition(SOURCE_KEY, "mark_unavailable", actor="monitor")
        with self.assertRaises(MigrationPreflightError) as ctx:
            self._plan()
        self.assertEqual(ctx.exception.reason, "source_state_not_permitted")

    def test_rejects_target_state_not_registered(self):
        self.registry.transition(TARGET_KEY, "request_eject", actor="admin")
        with self.assertRaises(MigrationPreflightError) as ctx:
            self._plan()
        self.assertEqual(ctx.exception.reason, "target_state_not_permitted")


class CapacityTests(MigrationTestBase):
    def test_capacity_fits_within_unallocated(self):
        # target capacity 1,000,000; no registry reserve, no budgets.
        plan = self._plan(items=(item("a", 600_000), item("b", 300_000)),
                          reserve_bytes=100_000)
        self.assertEqual(plan.total_bytes, 900_000)

    def test_capacity_boundary_is_inclusive(self):
        plan = self._plan(items=(item("a", 999_999),), reserve_bytes=1)
        self.assertEqual(plan.total_bytes, 999_999)
        with self.assertRaises(MigrationPreflightError) as ctx:
            self._plan(items=(item("a", 1_000_000),), reserve_bytes=1)
        self.assertEqual(ctx.exception.reason, "insufficient_capacity")

    def test_registry_reserve_and_budgets_count_against_capacity(self):
        # Allocation-math reuse: registry reserve and domain budgets shrink
        # the unallocated space the migration may claim.
        self.registry.set_reserve(TARGET_KEY, 100_000, actor="admin")
        self.registry.set_allocation(TARGET_KEY, "backup", 100_000, actor="admin")
        plan = self._plan(items=(item("a", 799_999),), reserve_bytes=1)
        self.assertEqual(plan.total_bytes, 799_999)
        with self.assertRaises(MigrationPreflightError) as ctx:
            self._plan(items=(item("a", 800_000),), reserve_bytes=1)
        self.assertEqual(ctx.exception.reason, "insufficient_capacity")

    def test_unknown_target_capacity_refused(self):
        db_path = make_test_db_path("migration-nocap")
        self.paths.append(db_path)
        registry = StorageRegistry(db_path)
        for fs_uuid, serial, device in (
            ("aaaa-1111-bbbb-2222", "SER-SRC", "/dev/sdb1"),
            ("eeee-5555-ffff-6666", "SER-NOCAP", "/dev/sdd1"),
        ):
            key = f"fs:{fs_uuid.replace('-', '')}"
            registry.record_discovery(
                make_discovered(fs_uuid, serial, device, "nocap-test"),
                actor="scan",
            )
            registry.transition(key, "request_registration", actor="admin")
            # Approve WITHOUT capacity_bytes → capacity stays unknown.
            registry.transition(key, "approve", actor="admin")
        preflight = MigrationPreflight(registry)
        with self.assertRaises(MigrationPreflightError) as ctx:
            preflight.plan(
                source_key="fs:aaaa1111bbbb2222",
                target_key="fs:eeee5555ffff6666",
                items=(item(),),
                actor="admin",
            )
        self.assertEqual(ctx.exception.reason, "unknown_target_capacity")

    def test_corrupted_target_summary_gets_precise_reason(self):
        """F-5 (SPR2-A8-01): a persisted CapacityViolation (registry
        corruption — invariant violated by the stored data) is NOT
        'unknown capacity'; it is refused with the precise
        target_allocation_inconsistent reason (still fail closed)."""
        import sqlite3

        conn = sqlite3.connect(str(self.db_path))
        try:
            conn.execute(
                "UPDATE volumes SET reserved_bytes = capacity_bytes + 1 "
                "WHERE volume_key = ?",
                (TARGET_KEY,),
            )
            conn.commit()
        finally:
            conn.close()
        with self.assertRaises(MigrationPreflightError) as ctx:
            self._plan()
        self.assertEqual(ctx.exception.reason, "target_allocation_inconsistent")

    def test_corrupted_target_summary_relabelled_on_approval_too(self):
        """F-5: the same precise label applies when re-verification on the
        approval path hits the corrupted summary (plan was clean when
        created; the registry was corrupted afterwards)."""
        import sqlite3

        plan = self._plan()
        conn = sqlite3.connect(str(self.db_path))
        try:
            conn.execute(
                "UPDATE volumes SET reserved_bytes = capacity_bytes + 1 "
                "WHERE volume_key = ?",
                (TARGET_KEY,),
            )
            conn.commit()
        finally:
            conn.close()
        with self.assertRaises(MigrationPreflightError) as ctx:
            self._approve(plan)
        self.assertEqual(ctx.exception.reason, "target_allocation_inconsistent")


class ChecksumPolicyTests(MigrationTestBase):
    def test_critical_without_checksum_refused_when_required(self):
        with self.assertRaises(MigrationPreflightError) as ctx:
            self._plan(items=(item("a.mkv", 10, critical=True),))
        self.assertEqual(ctx.exception.reason, "missing_checksum")
        self.assertIn("a.mkv", ctx.exception.detail)

    def test_critical_with_checksum_passes_when_required(self):
        plan = self._plan(
            items=(item("a.mkv", 10, critical=True, checksum="sha256:aa"),)
        )
        self.assertTrue(plan.verification.checksum_critical)

    def test_checksum_flag_can_be_relaxed_but_is_recorded(self):
        plan = self._plan(
            items=(item("a.mkv", 10, critical=True),),
            require_checksums_for_critical=False,
        )
        self.assertEqual(
            plan.verification,
            VerificationPolicy(count_and_size=True, checksum_critical=False),
        )

    def test_count_and_size_can_never_be_disabled(self):
        with self.assertRaises(MigrationPreflightError):
            VerificationPolicy(count_and_size=False)


class ApprovalTokenTests(MigrationTestBase):
    def test_plan_always_starts_without_source_deletion(self):
        plan = self._plan()
        self.assertIsNone(plan.source_deletion)

    def test_approval_attaches_action_with_attribution(self):
        plan = self._plan(items=(item("a.mkv", 10, critical=True,
                                       checksum="sha256:aa"),))
        approved = self._approve(plan, reason="verified copies, reclaim drive")
        self.assertIsNotNone(approved.source_deletion)
        action = approved.source_deletion
        self.assertEqual(action.source_key, SOURCE_KEY)
        self.assertEqual(action.target_key, TARGET_KEY)
        self.assertEqual(action.item_count, 1)
        self.assertEqual(action.total_bytes, 10)
        self.assertEqual(action.approved_by, "owner")
        self.assertEqual(action.approved_at, APPROVED_AT)
        self.assertEqual(action.reason, "verified copies, reclaim drive")
        self.assertEqual(action.plan_created_by, "admin")
        # The original plan stays untouched (frozen immutability).
        self.assertIsNone(plan.source_deletion)

    def test_approval_audits_event(self):
        plan = self._plan(items=(item("a.mkv", 10, critical=True,
                                       checksum="sha256:aa"),))
        self._approve(plan)
        events = self.registry.events(category="migration")
        self.assertEqual(events[0]["event"], "migration_source_deletion_approved")
        self.assertEqual(events[0]["details"]["action"]["approved_by"], "owner")

    def test_approval_requires_checksum_verification_policy(self):
        plan = self._plan(
            items=(item("a.mkv", 10, critical=True),),
            require_checksums_for_critical=False,
        )
        with self.assertRaises(MigrationPreflightError) as ctx:
            self._approve(plan)
        self.assertEqual(ctx.exception.reason, "checksum_verification_required")

    def test_approval_requires_attribution(self):
        plan = self._plan()
        with self.assertRaises(MigrationPreflightError) as ctx:
            self.preflight.approve_source_deletion(
                plan, approved_by="  ", approved_at=APPROVED_AT
            )
        self.assertEqual(ctx.exception.reason, "invalid_approval")
        with self.assertRaises(MigrationPreflightError):
            self.preflight.approve_source_deletion(
                plan, approved_by="owner", approved_at="last tuesday"
            )
        with self.assertRaises(MigrationPreflightError):
            self.preflight.approve_source_deletion(
                plan, approved_by="owner", approved_at="2026-12-20T12:00:00"
            )  # no offset

    def test_double_approval_refused(self):
        plan = self._plan()
        approved = self._approve(plan)
        with self.assertRaises(MigrationPreflightError) as ctx:
            self._approve(approved)
        self.assertEqual(ctx.exception.reason, "already_approved")

    def test_approval_reverifies_against_current_registry_state(self):
        plan = self._plan()
        # Target shrinks after the plan was made → stale plan must not earn
        # a deletion approval.
        self.registry.set_capacity(TARGET_KEY, 150, actor="admin")
        with self.assertRaises(MigrationPreflightError) as ctx:
            self._approve(plan)
        self.assertEqual(ctx.exception.reason, "insufficient_capacity")

    def test_approval_refused_when_target_leaves_registered_state(self):
        plan = self._plan()
        self.registry.transition(TARGET_KEY, "mark_unavailable", actor="monitor")
        with self.assertRaises(MigrationPreflightError) as ctx:
            self._approve(plan)
        self.assertEqual(ctx.exception.reason, "target_state_not_permitted")

    def test_source_deletion_action_is_not_representable_without_token(self):
        with self.assertRaises(SourceDeletionNotAllowed):
            SourceDeletionAction(
                authorization=object(),  # forged token
                source_key=SOURCE_KEY,
                target_key=TARGET_KEY,
                item_count=1,
                total_bytes=10,
                plan_created_by="admin",
                plan_created_at=APPROVED_AT,
                approved_by="owner",
                approved_at=APPROVED_AT,
                reason="forged",
            )

    def test_action_to_dict_excludes_token_and_is_json_safe(self):
        plan = self._plan()
        approved = self._approve(plan)
        payload = approved.source_deletion.to_dict()
        self.assertNotIn("authorization", payload)
        self.assertIn("approved_by", json.dumps(payload))

    def test_plan_to_dict_is_json_safe_with_and_without_deletion(self):
        plain = json.dumps(self._plan().to_dict())
        self.assertIn('"source_deletion": null', plain)
        approved = self._approve(self._plan())
        payload = json.dumps(approved.to_dict())
        self.assertIn("approved_by", payload)


class PlanIntegrityTests(unittest.TestCase):
    def test_tampered_plan_totals_refused(self):
        items = (item("a", 100),)
        with self.assertRaises(MigrationPreflightError) as ctx:
            MigrationPlan(
                source_key=SOURCE_KEY,
                target_key=TARGET_KEY,
                items=items,
                item_count=2,  # inconsistent with items
                total_bytes=100,
                verification=VerificationPolicy(),
                reserve_bytes=0,
                created_by="admin",
                created_at=APPROVED_AT,
            )
        self.assertEqual(ctx.exception.reason, "invalid_plan")
        with self.assertRaises(MigrationPreflightError):
            MigrationPlan(
                source_key=SOURCE_KEY,
                target_key=TARGET_KEY,
                items=items,
                item_count=1,
                total_bytes=999,  # inconsistent with items
                verification=VerificationPolicy(),
                reserve_bytes=0,
                created_by="admin",
                created_at=APPROVED_AT,
            )

    def test_plan_rejects_foreign_source_deletion_object(self):
        with self.assertRaises(MigrationPreflightError):
            MigrationPlan(
                source_key=SOURCE_KEY,
                target_key=TARGET_KEY,
                items=(item(),),
                item_count=1,
                total_bytes=100,
                verification=VerificationPolicy(),
                reserve_bytes=0,
                created_by="admin",
                created_at=APPROVED_AT,
                source_deletion={"approved_by": "owner"},  # not the real type
            )

    def test_preflight_rejects_foreign_registry(self):
        with self.assertRaises(TypeError):
            MigrationPreflight(object())


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
