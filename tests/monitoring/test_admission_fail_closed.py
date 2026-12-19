"""Unit tests for the fail-closed rule (brief acceptance criterion 6).

Degraded or unknown metrics force warn/reject — never a silent allow.  A
fully empty snapshot (every telemetry source absent) must degrade the
decision, and the policy chooses between warning and temporary rejection.
"""

from __future__ import annotations

import unittest

from monitoring import (
    AdmissionOutcome,
    AdmissionPolicy,
    FailClosedAction,
    Reading,
    ResourceSnapshot,
    Trend,
    evaluate_admission,
)


def healthy(**overrides):
    fields = dict(
        cpu_percent=Reading.ok(35.0),
        cpu_load_trend=Trend.STABLE,
        memory_percent=Reading.ok(45.0),
        temperature_c=Reading.ok(55.0),
        thermal_throttling=Reading.ok(False),
        network_available_kbps=Reading.ok(50_000.0),
        disk_read_latency_ms=Reading.ok(8.0),
        disk_queue_depth=Reading.ok(1.0),
        active_streams=(),
        requested_bitrate_kbps=8_000.0,
        requires_transcode=False,
        direct_play_possible=True,
        lower_bitrate_available=False,
        media_is_4k=False,
        background_workloads=(),
        backup_throttling_permitted=None,
        pressure_sustained=False,
    )
    fields.update(overrides)
    return ResourceSnapshot(**fields)


class UnknownInputTests(unittest.TestCase):
    def test_every_unknown_metric_forces_a_warning(self):
        unknownizers = {
            "cpu_percent": dict(cpu_percent=Reading.unknown()),
            "cpu_load_trend": dict(cpu_load_trend=Trend.UNKNOWN),
            "memory_percent": dict(memory_percent=Reading.unknown()),
            "temperature_c": dict(temperature_c=Reading.unknown()),
            "thermal_throttling": dict(thermal_throttling=Reading.unknown()),
            "network_available_kbps": dict(
                network_available_kbps=Reading.unknown()
            ),
            "disk_read_latency_ms": dict(
                disk_read_latency_ms=Reading.unknown()
            ),
            "disk_queue_depth": dict(disk_queue_depth=Reading.unknown()),
            "requested_bitrate_kbps": dict(requested_bitrate_kbps=None),
            "direct_play_possible": dict(direct_play_possible=None),
            "media_is_4k": dict(media_is_4k=None),
        }
        for name, overrides in unknownizers.items():
            with self.subTest(unknown=name):
                decision = evaluate_admission(healthy(**overrides))
                self.assertIs(
                    decision.outcome, AdmissionOutcome.ALLOW_WITH_WARNING
                )
                self.assertNotEqual(decision.outcome, AdmissionOutcome.ALLOW)
                self.assertIn("metric_unknown", decision.reason_codes)
                subjects = {
                    reason.subject
                    for reason in decision.reasons
                    if reason.code == "metric_unknown"
                }
                self.assertIn(name, subjects)

    def test_every_degraded_metric_forces_a_warning(self):
        degraders = {
            "cpu_percent": Reading.degraded(35.0),
            "memory_percent": Reading.degraded(45.0),
            "temperature_c": Reading.degraded(55.0),
            "thermal_throttling": Reading.degraded(False),
            "network_available_kbps": Reading.degraded(50_000.0),
            "disk_read_latency_ms": Reading.degraded(8.0),
            "disk_queue_depth": Reading.degraded(1.0),
        }
        for name, reading in degraders.items():
            with self.subTest(degraded=name):
                decision = evaluate_admission(healthy(**{name: reading}))
                self.assertIs(
                    decision.outcome, AdmissionOutcome.ALLOW_WITH_WARNING
                )
                self.assertIn("metric_degraded", decision.reason_codes)
                subjects = {
                    reason.subject
                    for reason in decision.reasons
                    if reason.code == "metric_degraded"
                }
                self.assertIn(name, subjects)

    def test_degraded_value_still_enforces_reject_thresholds(self):
        decision = evaluate_admission(
            healthy(cpu_percent=Reading.degraded(95.0))
        )
        self.assertIs(decision.outcome, AdmissionOutcome.TEMPORARILY_REJECT)
        self.assertIn("cpu_load_critical", decision.reason_codes)
        self.assertIn("metric_degraded", decision.reason_codes)

    def test_empty_snapshot_fails_closed_with_full_reason_trail(self):
        decision = evaluate_admission(ResourceSnapshot())
        self.assertIs(decision.outcome, AdmissionOutcome.ALLOW_WITH_WARNING)
        unknown_reasons = [
            reason for reason in decision.reasons
            if reason.code == "metric_unknown"
        ]
        # 7 scalar readings + trend + requested bitrate + direct-play
        # possibility + 4K flag = 11 incomplete inputs.
        self.assertEqual(len(unknown_reasons), 11)
        self.assertGreaterEqual(len(decision.reasons), 12)

    def test_policy_can_choose_rejection_for_unknown_inputs(self):
        policy = AdmissionPolicy(
            unknown_inputs_action=FailClosedAction.TEMPORARILY_REJECT
        )
        decision = evaluate_admission(ResourceSnapshot(), policy)
        self.assertIs(decision.outcome, AdmissionOutcome.TEMPORARILY_REJECT)
        self.assertIn("metric_unknown", decision.reason_codes)

    def test_unknown_inputs_never_yield_a_clean_allow(self):
        """The core fail-closed invariant, across both fail-closed actions."""
        policies = [
            AdmissionPolicy(),
            AdmissionPolicy(
                unknown_inputs_action=FailClosedAction.TEMPORARILY_REJECT
            ),
        ]
        snapshots = [
            ResourceSnapshot(),  # everything unknown
            healthy(cpu_percent=Reading.unknown()),
            healthy(temperature_c=Reading.degraded(55.0)),
            healthy(cpu_load_trend=Trend.UNKNOWN),
        ]
        for policy in policies:
            for snapshot in snapshots:
                with self.subTest(policy=policy.unknown_inputs_action.value):
                    decision = evaluate_admission(snapshot, policy)
                    self.assertIsNot(
                        decision.outcome, AdmissionOutcome.ALLOW
                    )

    def test_known_healthy_inputs_still_allow_cleanly(self):
        decision = evaluate_admission(healthy())
        self.assertIs(decision.outcome, AdmissionOutcome.ALLOW)
        self.assertNotIn("metric_unknown", decision.reason_codes)
        self.assertNotIn("metric_degraded", decision.reason_codes)


class InconsistentSnapshotTests(unittest.TestCase):
    def test_contradictory_direct_play_evidence_fails_closed(self):
        decision = evaluate_admission(
            healthy(requires_transcode=False, direct_play_possible=False)
        )
        self.assertIs(decision.outcome, AdmissionOutcome.ALLOW_WITH_WARNING)
        self.assertIn("snapshot_inconsistent_direct_play", decision.reason_codes)


if __name__ == "__main__":
    unittest.main()
