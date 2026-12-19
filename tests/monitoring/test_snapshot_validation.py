"""Unit tests for ResourceSnapshot sequence-field strictness (SPR1-A8-06 LOW-2).

The documented contract is that malformed snapshots are rejected, not
coerced.  A telemetry adapter that passes ``None`` instead of the real
stream list must fail loudly: ``None`` silently reads as "no streams
active" and can turn a cap-limited rejection into an allow.
"""

from __future__ import annotations

import unittest

from monitoring import (
    ActiveStream,
    BackgroundWorkload,
    Reading,
    ResourceSnapshot,
    SnapshotError,
    Trend,
    WorkloadClass,
)


class SequenceFieldStrictnessTests(unittest.TestCase):
    def test_none_active_streams_is_rejected(self):
        with self.assertRaises(SnapshotError) as ctx:
            ResourceSnapshot(active_streams=None)
        self.assertIn("active_streams", str(ctx.exception))
        self.assertIn("None", str(ctx.exception))

    def test_none_background_workloads_is_rejected(self):
        with self.assertRaises(SnapshotError) as ctx:
            ResourceSnapshot(background_workloads=None)
        self.assertIn("background_workloads", str(ctx.exception))

    def test_non_iterable_sequence_fields_raise_snapshot_error(self):
        cases = [
            ("active_streams", 7),
            ("active_streams", True),
            ("background_workloads", 3.5),
        ]
        for name, value in cases:
            with self.subTest(field=name, value=value):
                with self.assertRaises(SnapshotError):
                    ResourceSnapshot(**{name: value})

    def test_entry_type_mismatches_still_raise_snapshot_error(self):
        with self.assertRaises(SnapshotError):
            ResourceSnapshot(active_streams=("not-a-stream",))
        with self.assertRaises(SnapshotError):
            ResourceSnapshot(background_workloads=("not-a-workload",))

    def test_empty_tuple_still_valid_and_means_nothing_active(self):
        snapshot = ResourceSnapshot(active_streams=(), background_workloads=())
        self.assertEqual(snapshot.active_streams, ())
        self.assertEqual(snapshot.background_workloads, ())

    def test_lists_are_still_normalized_to_tuples(self):
        snapshot = ResourceSnapshot(
            active_streams=[ActiveStream(bitrate_kbps=8_000.0, is_direct_play=True)],
            background_workloads=[
                BackgroundWorkload(kind=WorkloadClass.MAINTENANCE)
            ],
        )
        self.assertIsInstance(snapshot.active_streams, tuple)
        self.assertIsInstance(snapshot.background_workloads, tuple)
        self.assertEqual(len(snapshot.active_streams), 1)
        self.assertEqual(len(snapshot.background_workloads), 1)

    def test_legitimate_snapshots_are_unaffected(self):
        # The documented all-unknown default snapshot still constructs.
        self.assertIsInstance(ResourceSnapshot(), ResourceSnapshot)
        # A fully-populated snapshot still constructs.
        snapshot = ResourceSnapshot(
            cpu_percent=Reading.ok(35.0),
            cpu_load_trend=Trend.STABLE,
            memory_percent=Reading.ok(45.0),
            temperature_c=Reading.ok(55.0),
            thermal_throttling=Reading.ok(False),
            network_available_kbps=Reading.ok(50_000.0),
            disk_read_latency_ms=Reading.ok(8.0),
            disk_queue_depth=Reading.ok(1.0),
            active_streams=(ActiveStream(bitrate_kbps=8_000.0, is_direct_play=True),),
            requested_bitrate_kbps=8_000.0,
            requires_transcode=False,
            direct_play_possible=True,
            lower_bitrate_available=False,
            media_is_4k=False,
            background_workloads=(
                BackgroundWorkload(kind=WorkloadClass.MEDIA_DOWNLOADS),
            ),
            backup_throttling_permitted=False,
            pressure_sustained=False,
        )
        self.assertEqual(len(snapshot.active_streams), 1)
        self.assertEqual(len(snapshot.background_workloads), 1)


if __name__ == "__main__":
    unittest.main()
