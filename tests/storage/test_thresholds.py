"""Unit tests for the capacity threshold engine (ARCHITECTURE §7.4).

The engine is a pure function: boundaries 70/80/85/90/95 %, inode handling,
behavior accumulation, and the non-negotiable protections (existing streams
are never stopped by a threshold; no behavior ever deletes data).
"""

from __future__ import annotations

import unittest

from storage.thresholds import (
    DEFAULT_THRESHOLD_POLICY,
    ThresholdBehaviors,
    ThresholdConfigError,
    ThresholdDecision,
    ThresholdLevel,
    ThresholdPolicy,
    UsageSnapshot,
    evaluate_thresholds,
)


def snapshot(used, capacity=1000, inodes=None, total_inodes=None, read_only=False):
    return UsageSnapshot(
        used_bytes=used,
        capacity_bytes=capacity,
        used_inodes=inodes,
        total_inodes=total_inodes,
        read_only=read_only,
    )


class LevelBoundaryTests(unittest.TestCase):
    def test_below_notice_is_ok(self):
        decision = evaluate_thresholds(snapshot(699))
        self.assertEqual(decision.level, ThresholdLevel.OK)

    def test_notice_at_70_percent(self):
        decision = evaluate_thresholds(snapshot(700))
        self.assertEqual(decision.level, ThresholdLevel.NOTICE)
        self.assertEqual(decision.byte_usage_ratio, 0.7)

    def test_warning_at_80_percent(self):
        self.assertEqual(
            evaluate_thresholds(snapshot(800)).level, ThresholdLevel.WARNING
        )

    def test_critical_at_85_percent(self):
        self.assertEqual(
            evaluate_thresholds(snapshot(850)).level, ThresholdLevel.CRITICAL
        )

    def test_protection_at_90_percent(self):
        self.assertEqual(
            evaluate_thresholds(snapshot(900)).level, ThresholdLevel.PROTECTION
        )

    def test_emergency_at_95_percent(self):
        self.assertEqual(
            evaluate_thresholds(snapshot(950)).level, ThresholdLevel.EMERGENCY
        )

    def test_overfull_is_emergency(self):
        self.assertEqual(
            evaluate_thresholds(snapshot(1200)).level, ThresholdLevel.EMERGENCY
        )

    def test_levels_between_boundaries(self):
        self.assertEqual(evaluate_thresholds(snapshot(701)).level, ThresholdLevel.NOTICE)
        self.assertEqual(evaluate_thresholds(snapshot(799)).level, ThresholdLevel.NOTICE)
        self.assertEqual(evaluate_thresholds(snapshot(849)).level, ThresholdLevel.WARNING)
        self.assertEqual(evaluate_thresholds(snapshot(899)).level, ThresholdLevel.CRITICAL)
        self.assertEqual(evaluate_thresholds(snapshot(949)).level, ThresholdLevel.PROTECTION)


class BehaviorSemanticsTests(unittest.TestCase):
    def test_notice_shows_trend_only(self):
        behaviors = evaluate_thresholds(snapshot(700)).behaviors
        self.assertTrue(behaviors.show_capacity_trend)
        self.assertFalse(behaviors.notify_admins)
        self.assertFalse(behaviors.pause_new_downloads)

    def test_warning_notifies_and_forecasts(self):
        behaviors = evaluate_thresholds(snapshot(800)).behaviors
        self.assertTrue(behaviors.notify_admins)
        self.assertTrue(behaviors.forecast_exhaustion)
        self.assertTrue(behaviors.show_capacity_trend)
        self.assertFalse(behaviors.require_reserve_check)

    def test_critical_requires_reserve_check(self):
        behaviors = evaluate_thresholds(snapshot(850)).behaviors
        self.assertTrue(behaviors.require_reserve_check)
        self.assertFalse(behaviors.pause_new_downloads)
        self.assertFalse(behaviors.block_new_allocations)

    def test_protection_pauses_downloads_blocks_allocations(self):
        behaviors = evaluate_thresholds(snapshot(900)).behaviors
        self.assertTrue(behaviors.pause_new_downloads)
        self.assertTrue(behaviors.block_new_allocations)
        self.assertTrue(behaviors.require_reserve_check)
        self.assertFalse(behaviors.stop_nonessential_writes)

    def test_emergency_stops_nonessential_writes(self):
        behaviors = evaluate_thresholds(snapshot(950)).behaviors
        self.assertTrue(behaviors.stop_nonessential_writes)
        self.assertTrue(behaviors.protect_headroom)
        self.assertTrue(behaviors.pause_new_downloads)
        self.assertTrue(behaviors.block_new_allocations)

    def test_ok_level_has_no_blocking_behaviors(self):
        behaviors = evaluate_thresholds(snapshot(10)).behaviors
        self.assertFalse(behaviors.show_capacity_trend)
        self.assertFalse(behaviors.notify_admins)
        self.assertFalse(behaviors.stop_nonessential_writes)

    def test_existing_streams_never_stopped_by_threshold(self):
        """§7.4: never stop an existing read-only stream due to a threshold."""
        for ratio in (10, 700, 800, 850, 900, 950, 1000):
            behaviors = evaluate_thresholds(snapshot(ratio)).behaviors
            self.assertTrue(behaviors.allow_existing_streams, f"ratio={ratio}")

    def test_engine_never_proposes_data_deletion(self):
        """No threshold may suggest deleting data (media vs backup conflict)."""
        decision = evaluate_thresholds(snapshot(1000))
        serialized = repr(decision.behaviors.as_dict())
        for forbidden in ("delete", "prune", "remove"):
            self.assertNotIn(forbidden, serialized.lower())


class InodeTests(unittest.TestCase):
    def test_inode_exhaustion_drives_level(self):
        decision = evaluate_thresholds(
            snapshot(used=100, inodes=90, total_inodes=100)
        )
        self.assertEqual(decision.byte_level, ThresholdLevel.OK)
        self.assertEqual(decision.inode_level, ThresholdLevel.PROTECTION)
        self.assertEqual(decision.level, ThresholdLevel.PROTECTION)
        self.assertEqual(decision.inode_usage_ratio, 0.9)

    def test_severe_dimension_wins(self):
        decision = evaluate_thresholds(
            snapshot(used=960, inodes=10, total_inodes=100)
        )
        self.assertEqual(decision.level, ThresholdLevel.EMERGENCY)
        decision = evaluate_thresholds(
            snapshot(used=50, inodes=100, total_inodes=100)
        )
        self.assertEqual(decision.level, ThresholdLevel.EMERGENCY)

    def test_inode_monitoring_absent_is_explicit(self):
        decision = evaluate_thresholds(snapshot(100))
        self.assertIsNone(decision.inode_level)
        self.assertIsNone(decision.inode_usage_ratio)

    def test_inconsistent_inode_inputs_refused(self):
        with self.assertRaises(ValueError):
            evaluate_thresholds(snapshot(100, inodes=5, total_inodes=None))
        with self.assertRaises(ValueError):
            evaluate_thresholds(snapshot(100, inodes=None, total_inodes=100))

    def test_zero_total_inodes_refused(self):
        with self.assertRaises(ValueError):
            evaluate_thresholds(snapshot(100, inodes=0, total_inodes=0))


class ReadOnlyAndInputValidationTests(unittest.TestCase):
    def test_read_only_is_surfaced_not_silently_ignored(self):
        decision = evaluate_thresholds(snapshot(100, read_only=True))
        self.assertTrue(decision.read_only)
        self.assertTrue(decision.note)
        self.assertIn("read-only", decision.note)

    def test_zero_or_negative_capacity_refused(self):
        for bad in (0, -5):
            with self.assertRaises(ValueError):
                evaluate_thresholds(snapshot(used=1, capacity=bad))

    def test_negative_used_refused(self):
        with self.assertRaises(ValueError):
            evaluate_thresholds(snapshot(used=-1))

    def test_non_snapshot_input_refused(self):
        with self.assertRaises(TypeError):
            evaluate_thresholds({"used_bytes": 1, "capacity_bytes": 10})


class PolicyConfigurationTests(unittest.TestCase):
    def test_default_policy_values(self):
        policy = DEFAULT_THRESHOLD_POLICY
        self.assertEqual(
            (policy.notice, policy.warning, policy.critical,
             policy.protection, policy.emergency),
            (70.0, 80.0, 85.0, 90.0, 95.0),
        )

    def test_custom_policy_respected(self):
        policy = ThresholdPolicy(notice=50, warning=60, critical=70, protection=80, emergency=90)
        decision = evaluate_thresholds(snapshot(820), policy)
        self.assertEqual(decision.level, ThresholdLevel.PROTECTION)
        self.assertEqual(evaluate_thresholds(snapshot(550), policy).level, ThresholdLevel.NOTICE)

    def test_misordered_policy_refused(self):
        with self.assertRaises(ThresholdConfigError):
            ThresholdPolicy(notice=80, warning=70, critical=85, protection=90, emergency=95)
        with self.assertRaises(ThresholdConfigError):
            ThresholdPolicy(notice=70, warning=80, critical=80, protection=90, emergency=95)

    def test_out_of_range_policy_refused(self):
        with self.assertRaises(ThresholdConfigError):
            ThresholdPolicy(notice=0, warning=80, critical=85, protection=90, emergency=95)
        with self.assertRaises(ThresholdConfigError):
            ThresholdPolicy(notice=70, warning=80, critical=85, protection=90, emergency=101)

    def test_non_numeric_policy_refused(self):
        with self.assertRaises(ThresholdConfigError):
            ThresholdPolicy(notice="70", warning=80, critical=85, protection=90, emergency=95)


class PurityTests(unittest.TestCase):
    def test_same_inputs_same_outputs(self):
        usage = snapshot(875)
        first = evaluate_thresholds(usage)
        second = evaluate_thresholds(usage)
        self.assertEqual(first, second)

    def test_decision_and_snapshot_are_frozen(self):
        usage = snapshot(10)
        decision = evaluate_thresholds(usage)
        with self.assertRaises(AttributeError):
            decision.level = ThresholdLevel.OK  # type: ignore[misc]
        with self.assertRaises(AttributeError):
            usage.used_bytes = 5  # type: ignore[misc]


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
