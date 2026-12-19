"""Unit tests for admission outcomes and thresholds (ARCHITECTURE §9.1).

Covers the outcome boundaries, the §9.4 stream caps and 4K rules, the
optional lower-bitrate/direct-play alternative, trend escalation, and the
multi-resource rule that the worst per-resource outcome wins.
"""

from __future__ import annotations

import dataclasses
import unittest

from monitoring import (
    ActiveStream,
    AdmissionOutcome,
    AdmissionPolicy,
    AlternativeKind,
    Decision,
    Reading,
    ResourceSnapshot,
    Trend,
    evaluate_admission,
)


def healthy(**overrides):
    """A fully-measured, comfortable snapshot with a 1080p direct-play request."""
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


def codes(decision):
    return set(decision.reason_codes)


class CleanAllowTests(unittest.TestCase):
    def test_healthy_snapshot_is_allowed(self):
        decision = evaluate_admission(healthy())
        self.assertIs(decision.outcome, AdmissionOutcome.ALLOW)
        self.assertTrue(decision.is_allowed)
        self.assertFalse(decision.retry_advisable)
        self.assertEqual(decision.recommended_actions, ())
        self.assertIsNone(decision.alternative)

    def test_allow_carries_reasons_and_benchmark_evidence_note(self):
        decision = evaluate_admission(healthy())
        self.assertIn("within_envelope", decision.reason_codes)
        self.assertIn("policy_defaults_require_benchmark_evidence",
                      decision.reason_codes)

    def test_evidence_note_disappears_once_evidence_is_attested(self):
        policy = AdmissionPolicy(requires_benchmark_evidence=False)
        decision = evaluate_admission(healthy(), policy)
        self.assertIs(decision.outcome, AdmissionOutcome.ALLOW)
        self.assertNotIn("policy_defaults_require_benchmark_evidence",
                         decision.reason_codes)

    def test_evaluation_is_pure_and_deterministic(self):
        snapshot = healthy()
        first = evaluate_admission(snapshot)
        second = evaluate_admission(snapshot)
        self.assertEqual(first, second)
        self.assertIsNot(first, second)

    def test_second_stream_within_cap_is_allowed(self):
        snapshot = healthy(
            active_streams=(ActiveStream(bitrate_kbps=8_000.0,
                                         is_direct_play=True),)
        )
        decision = evaluate_admission(snapshot)
        self.assertIs(decision.outcome, AdmissionOutcome.ALLOW)


class CpuThresholdTests(unittest.TestCase):
    def test_cpu_boundaries(self):
        cases = [
            (79.9, AdmissionOutcome.ALLOW),
            (80.0, AdmissionOutcome.ALLOW_WITH_WARNING),
            (89.9, AdmissionOutcome.ALLOW_WITH_WARNING),
            (90.0, AdmissionOutcome.TEMPORARILY_REJECT),
        ]
        for value, expected in cases:
            with self.subTest(cpu=value):
                decision = evaluate_admission(healthy(cpu_percent=Reading.ok(value)))
                self.assertIs(decision.outcome, expected)

    def test_cpu_warning_reason_code(self):
        decision = evaluate_admission(healthy(cpu_percent=Reading.ok(82.0)))
        self.assertIn("cpu_load_high", decision.reason_codes)

    def test_cpu_reject_reason_code(self):
        decision = evaluate_admission(healthy(cpu_percent=Reading.ok(95.0)))
        self.assertIn("cpu_load_critical", decision.reason_codes)

    def test_rising_trend_escalates_warning_to_reject_by_default(self):
        snapshot = healthy(cpu_percent=Reading.ok(85.0), cpu_load_trend=Trend.RISING)
        decision = evaluate_admission(snapshot)
        self.assertIs(decision.outcome, AdmissionOutcome.TEMPORARILY_REJECT)
        self.assertIn("cpu_trend_rising", decision.reason_codes)
        self.assertIn("cpu_load_high", decision.reason_codes)

    def test_rising_trend_stays_a_warning_when_escalation_disabled(self):
        policy = AdmissionPolicy(cpu_trend_rising_escalates_warning=False)
        decision = evaluate_admission(
            healthy(cpu_percent=Reading.ok(85.0), cpu_load_trend=Trend.RISING),
            policy,
        )
        self.assertIs(decision.outcome, AdmissionOutcome.ALLOW_WITH_WARNING)
        self.assertIn("cpu_trend_rising", decision.reason_codes)

    def test_falling_trend_does_not_escalate(self):
        decision = evaluate_admission(
            healthy(cpu_percent=Reading.ok(85.0), cpu_load_trend=Trend.FALLING)
        )
        self.assertIs(decision.outcome, AdmissionOutcome.ALLOW_WITH_WARNING)

    def test_rising_trend_below_warning_is_informational_only(self):
        snapshot = healthy(cpu_percent=Reading.ok(40.0), cpu_load_trend=Trend.RISING)
        decision = evaluate_admission(snapshot)
        self.assertIs(decision.outcome, AdmissionOutcome.ALLOW)
        self.assertIn("cpu_trend_rising", decision.reason_codes)


class MemoryThresholdTests(unittest.TestCase):
    def test_memory_boundaries(self):
        cases = [
            (74.9, AdmissionOutcome.ALLOW),
            (75.0, AdmissionOutcome.ALLOW_WITH_WARNING),
            (90.0, AdmissionOutcome.TEMPORARILY_REJECT),
        ]
        for value, expected in cases:
            with self.subTest(memory=value):
                decision = evaluate_admission(
                    healthy(memory_percent=Reading.ok(value))
                )
                self.assertIs(decision.outcome, expected)

    def test_memory_reason_codes(self):
        self.assertIn(
            "memory_pressure_high",
            codes(evaluate_admission(healthy(memory_percent=Reading.ok(76.0)))),
        )
        self.assertIn(
            "memory_pressure_critical",
            codes(evaluate_admission(healthy(memory_percent=Reading.ok(91.0)))),
        )


class ThermalTests(unittest.TestCase):
    def test_temperature_boundaries(self):
        cases = [
            (74.9, AdmissionOutcome.ALLOW),
            (75.0, AdmissionOutcome.ALLOW_WITH_WARNING),
            (80.0, AdmissionOutcome.TEMPORARILY_REJECT),
        ]
        for value, expected in cases:
            with self.subTest(temperature=value):
                decision = evaluate_admission(
                    healthy(temperature_c=Reading.ok(value))
                )
                self.assertIs(decision.outcome, expected)

    def test_thermal_throttling_forces_reject_even_when_cool(self):
        snapshot = healthy(
            temperature_c=Reading.ok(55.0),
            thermal_throttling=Reading.ok(True),
        )
        decision = evaluate_admission(snapshot)
        self.assertIs(decision.outcome, AdmissionOutcome.TEMPORARILY_REJECT)
        self.assertIn("thermal_throttling_active", decision.reason_codes)


class DiskTests(unittest.TestCase):
    def test_latency_boundaries(self):
        cases = [
            (19.9, AdmissionOutcome.ALLOW),
            (20.0, AdmissionOutcome.ALLOW_WITH_WARNING),
            (50.0, AdmissionOutcome.TEMPORARILY_REJECT),
        ]
        for value, expected in cases:
            with self.subTest(latency=value):
                decision = evaluate_admission(
                    healthy(disk_read_latency_ms=Reading.ok(value))
                )
                self.assertIs(decision.outcome, expected)

    def test_queue_depth_boundaries(self):
        cases = [
            (3.9, AdmissionOutcome.ALLOW),
            (4.0, AdmissionOutcome.ALLOW_WITH_WARNING),
            (8.0, AdmissionOutcome.TEMPORARILY_REJECT),
        ]
        for value, expected in cases:
            with self.subTest(queue=value):
                decision = evaluate_admission(
                    healthy(disk_queue_depth=Reading.ok(value))
                )
                self.assertIs(decision.outcome, expected)

    def test_disk_reason_codes(self):
        self.assertIn(
            "disk_read_latency_high",
            codes(evaluate_admission(healthy(disk_read_latency_ms=Reading.ok(25.0)))),
        )
        self.assertIn(
            "disk_read_latency_critical",
            codes(evaluate_admission(healthy(disk_read_latency_ms=Reading.ok(55.0)))),
        )
        self.assertIn(
            "disk_queue_depth_high",
            codes(evaluate_admission(healthy(disk_queue_depth=Reading.ok(5.0)))),
        )
        self.assertIn(
            "disk_queue_depth_critical",
            codes(evaluate_admission(healthy(disk_queue_depth=Reading.ok(9.0)))),
        )


class NetworkTests(unittest.TestCase):
    def test_requested_fitting_available_is_allowed(self):
        decision = evaluate_admission(
            healthy(
                requested_bitrate_kbps=50_000.0,
                network_available_kbps=Reading.ok(50_000.0),
            )
        )
        self.assertIs(decision.outcome, AdmissionOutcome.ALLOW)

    def test_requested_exceeding_available_rejects_with_lower_bitrate_alternative(self):
        decision = evaluate_admission(
            healthy(
                requested_bitrate_kbps=60_000.0,
                network_available_kbps=Reading.ok(50_000.0),
                lower_bitrate_available=True,
            )
        )
        self.assertIs(decision.outcome, AdmissionOutcome.TEMPORARILY_REJECT)
        self.assertIn("network_bandwidth_insufficient", decision.reason_codes)
        self.assertIsNotNone(decision.alternative)
        self.assertIs(decision.alternative.kind, AlternativeKind.LOWER_BITRATE)
        self.assertEqual(decision.alternative.max_bitrate_kbps, 50_000.0)
        self.assertTrue(decision.retry_advisable)

    def test_lower_bitrate_alternative_only_when_supported(self):
        decision = evaluate_admission(
            healthy(
                requested_bitrate_kbps=60_000.0,
                network_available_kbps=Reading.ok(50_000.0),
                lower_bitrate_available=False,
            )
        )
        self.assertIs(decision.outcome, AdmissionOutcome.TEMPORARILY_REJECT)
        self.assertIsNone(decision.alternative)

    def test_network_reserve_floor_warns_when_configured(self):
        policy = AdmissionPolicy(network_reserve_kbps=20_000.0)
        decision = evaluate_admission(
            healthy(network_available_kbps=Reading.ok(15_000.0)), policy
        )
        self.assertIs(decision.outcome, AdmissionOutcome.ALLOW_WITH_WARNING)
        self.assertIn("network_reserve_below_floor", decision.reason_codes)


class StreamCapTests(unittest.TestCase):
    def test_third_direct_play_stream_is_rejected_under_conservative_cap(self):
        snapshot = healthy(
            active_streams=(
                ActiveStream(bitrate_kbps=8_000.0, is_direct_play=True),
                ActiveStream(bitrate_kbps=8_000.0, is_direct_play=True),
            )
        )
        decision = evaluate_admission(snapshot)
        self.assertIs(decision.outcome, AdmissionOutcome.TEMPORARILY_REJECT)
        self.assertIn("stream_cap_reached", decision.reason_codes)
        self.assertIn("total_stream_cap_reached", decision.reason_codes)
        self.assertIsNone(decision.alternative)
        self.assertTrue(decision.retry_advisable)

    def test_second_direct_play_stream_is_allowed(self):
        snapshot = healthy(
            active_streams=(ActiveStream(bitrate_kbps=8_000.0,
                                         is_direct_play=True),)
        )
        decision = evaluate_admission(snapshot)
        self.assertIs(decision.outcome, AdmissionOutcome.ALLOW)
        self.assertIn("active_streams_reported", decision.reason_codes)

    def test_cap_can_be_raised_only_after_evidence_is_attested(self):
        policy = AdmissionPolicy(
            requires_benchmark_evidence=False,
            max_concurrent_direct_play_streams=3,
            max_total_streams=3,
        )
        snapshot = healthy(
            active_streams=(
                ActiveStream(bitrate_kbps=8_000.0, is_direct_play=True),
                ActiveStream(bitrate_kbps=8_000.0, is_direct_play=True),
            )
        )
        decision = evaluate_admission(snapshot, policy)
        self.assertIs(decision.outcome, AdmissionOutcome.ALLOW)

    def test_unknown_stream_bitrate_fails_closed(self):
        snapshot = healthy(
            active_streams=(ActiveStream(bitrate_kbps=None, is_direct_play=True),)
        )
        decision = evaluate_admission(snapshot)
        self.assertIs(decision.outcome, AdmissionOutcome.ALLOW_WITH_WARNING)
        self.assertIn("metric_unknown", decision.reason_codes)
        self.assertTrue(
            any(
                reason.subject == "active_streams[0].bitrate_kbps"
                for reason in decision.reasons
            )
        )


class TranscodeTests(unittest.TestCase):
    def test_transcode_rejected_by_conservative_default_with_direct_play_alternative(self):
        decision = evaluate_admission(
            healthy(requires_transcode=True, direct_play_possible=True)
        )
        self.assertIs(decision.outcome, AdmissionOutcome.TEMPORARILY_REJECT)
        self.assertIn("transcode_not_permitted_by_policy", decision.reason_codes)
        self.assertIsNotNone(decision.alternative)
        self.assertIs(decision.alternative.kind, AlternativeKind.DIRECT_PLAY)
        self.assertTrue(decision.retry_advisable)

    def test_transcode_rejected_without_alternative_when_direct_play_impossible(self):
        decision = evaluate_admission(
            healthy(requires_transcode=True, direct_play_possible=False)
        )
        self.assertIs(decision.outcome, AdmissionOutcome.TEMPORARILY_REJECT)
        self.assertIsNone(decision.alternative)
        self.assertFalse(decision.retry_advisable)

    def test_transcode_cap_admits_with_warning_once_evidence_is_attested(self):
        policy = AdmissionPolicy(
            requires_benchmark_evidence=False, max_concurrent_transcode_streams=1
        )
        decision = evaluate_admission(healthy(requires_transcode=True), policy)
        self.assertIs(decision.outcome, AdmissionOutcome.ALLOW_WITH_WARNING)
        self.assertIn("software_transcode_discouraged", decision.reason_codes)

    def test_transcode_cap_rejects_when_full(self):
        policy = AdmissionPolicy(
            requires_benchmark_evidence=False, max_concurrent_transcode_streams=1
        )
        decision = evaluate_admission(
            healthy(
                requires_transcode=True,
                active_streams=(ActiveStream(bitrate_kbps=4_000.0,
                                             is_direct_play=False),),
            ),
            policy,
        )
        self.assertIs(decision.outcome, AdmissionOutcome.TEMPORARILY_REJECT)
        self.assertIn("transcode_cap_reached", decision.reason_codes)


class FourKTests(unittest.TestCase):
    def test_4k_transcode_is_never_planned(self):
        decision = evaluate_admission(
            healthy(
                requires_transcode=True,
                direct_play_possible=True,
                media_is_4k=True,
            )
        )
        self.assertIs(decision.outcome, AdmissionOutcome.TEMPORARILY_REJECT)
        self.assertIn("transcode_4k_not_planned", decision.reason_codes)
        self.assertFalse(decision.retry_advisable)

    def test_4k_transcode_rejected_even_with_raised_transcode_cap(self):
        policy = AdmissionPolicy(
            requires_benchmark_evidence=False, max_concurrent_transcode_streams=2,
            max_total_streams=3,
        )
        decision = evaluate_admission(
            healthy(requires_transcode=True, direct_play_possible=False,
                    media_is_4k=True),
            policy,
        )
        self.assertIs(decision.outcome, AdmissionOutcome.TEMPORARILY_REJECT)
        self.assertIn("transcode_4k_not_planned", decision.reason_codes)

    def test_4k_direct_play_warns_as_conditional(self):
        decision = evaluate_admission(
            healthy(
                requested_bitrate_kbps=40_000.0,
                network_available_kbps=Reading.ok(50_000.0),
                media_is_4k=True,
            )
        )
        self.assertIs(decision.outcome, AdmissionOutcome.ALLOW_WITH_WARNING)
        self.assertIn("direct_play_4k_conditional", decision.reason_codes)


class MultiResourceTests(unittest.TestCase):
    def test_single_resource_exhaustion_forces_reject_alone(self):
        scenarios = [
            ("cpu", dict(cpu_percent=Reading.ok(95.0)), "cpu_load_critical"),
            ("memory", dict(memory_percent=Reading.ok(91.0)),
             "memory_pressure_critical"),
            ("thermal", dict(temperature_c=Reading.ok(85.0)),
             "temperature_critical"),
            ("throttling", dict(thermal_throttling=Reading.ok(True)),
             "thermal_throttling_active"),
            ("network", dict(requested_bitrate_kbps=60_000.0,
                             network_available_kbps=Reading.ok(50_000.0)),
             "network_bandwidth_insufficient"),
            ("disk latency", dict(disk_read_latency_ms=Reading.ok(60.0)),
             "disk_read_latency_critical"),
            ("disk queue", dict(disk_queue_depth=Reading.ok(10.0)),
             "disk_queue_depth_critical"),
        ]
        for name, overrides, expected_code in scenarios:
            with self.subTest(resource=name):
                decision = evaluate_admission(healthy(**overrides))
                self.assertIs(decision.outcome, AdmissionOutcome.TEMPORARILY_REJECT)
                self.assertIn(expected_code, decision.reason_codes)

    def test_single_resource_degradation_can_force_warning_alone(self):
        decision = evaluate_admission(healthy(memory_percent=Reading.ok(76.0)))
        self.assertIs(decision.outcome, AdmissionOutcome.ALLOW_WITH_WARNING)

    def test_worst_outcome_wins_across_resources(self):
        decision = evaluate_admission(
            healthy(
                cpu_percent=Reading.ok(82.0),
                memory_percent=Reading.ok(91.0),
                temperature_c=Reading.ok(76.0),
            )
        )
        self.assertIs(decision.outcome, AdmissionOutcome.TEMPORARILY_REJECT)
        self.assertIn("memory_pressure_critical", decision.reason_codes)
        self.assertIn("cpu_load_high", decision.reason_codes)
        self.assertIn("temperature_high", decision.reason_codes)

    def test_multiple_warnings_accumulate_without_reject(self):
        decision = evaluate_admission(
            healthy(
                cpu_percent=Reading.ok(82.0),
                disk_read_latency_ms=Reading.ok(25.0),
            )
        )
        self.assertIs(decision.outcome, AdmissionOutcome.ALLOW_WITH_WARNING)
        self.assertIn("cpu_load_high", decision.reason_codes)
        self.assertIn("disk_read_latency_high", decision.reason_codes)


class ArgumentTests(unittest.TestCase):
    def test_policy_defaults_to_the_conservative_policy(self):
        self.assertEqual(
            evaluate_admission(healthy()),
            evaluate_admission(healthy(), AdmissionPolicy()),
        )

    def test_wrong_argument_types_are_refused(self):
        with self.assertRaises(TypeError):
            evaluate_admission("not a snapshot")
        with self.assertRaises(TypeError):
            evaluate_admission(healthy(), "not a policy")  # type: ignore[arg-type]

    def test_decision_is_frozen(self):
        decision = evaluate_admission(healthy())
        with self.assertRaises(dataclasses.FrozenInstanceError):
            decision.outcome = AdmissionOutcome.TEMPORARILY_REJECT  # type: ignore[misc]

    def test_decision_helper_properties(self):
        decision = evaluate_admission(healthy(cpu_percent=Reading.ok(95.0)))
        self.assertFalse(decision.is_allowed)
        self.assertIn("cpu_load_critical", decision.reason_codes)
        self.assertTrue(decision.has_reason("cpu_load_critical"))
        self.assertFalse(decision.has_reason("within_envelope"))


if __name__ == "__main__":
    unittest.main()
