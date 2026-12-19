"""Unit tests for the admission policy and §9.4 evidence gate.

The §9.4 conservative baseline (two concurrent 1080p Direct Play streams, a
third only after measured evidence) must be mechanically enforced: while
``requires_benchmark_evidence`` is True, no policy configuration may raise
the caps above the baseline.
"""

from __future__ import annotations

import unittest

from monitoring import (
    CONSERVATIVE_MAX_DIRECT_PLAY_STREAMS,
    CONSERVATIVE_MAX_TOTAL_STREAMS,
    CONSERVATIVE_MAX_TRANSCODE_STREAMS,
    DEFAULT_ADMISSION_POLICY,
    DEFAULT_WORKLOAD_PRIORITY_ORDER,
    AdmissionPolicy,
    AdmissionPolicyError,
    FailClosedAction,
    WorkloadClass,
    WorkloadPriorityPolicy,
)


class DefaultPolicyTests(unittest.TestCase):
    def test_defaults_are_the_94_conservative_baseline(self):
        policy = DEFAULT_ADMISSION_POLICY
        self.assertEqual(policy.max_concurrent_direct_play_streams, 2)
        self.assertEqual(policy.max_concurrent_transcode_streams, 0)
        self.assertEqual(policy.max_total_streams, 2)
        self.assertTrue(policy.requires_benchmark_evidence)

    def test_baseline_constants_match_section_94(self):
        self.assertEqual(CONSERVATIVE_MAX_DIRECT_PLAY_STREAMS, 2)
        self.assertEqual(CONSERVATIVE_MAX_TRANSCODE_STREAMS, 0)
        self.assertEqual(CONSERVATIVE_MAX_TOTAL_STREAMS, 2)

    def test_default_resource_thresholds_are_configured(self):
        policy = DEFAULT_ADMISSION_POLICY
        self.assertEqual(policy.cpu_percent_warning, 80.0)
        self.assertEqual(policy.cpu_percent_reject, 90.0)
        self.assertEqual(policy.memory_percent_warning, 75.0)
        self.assertEqual(policy.memory_percent_reject, 90.0)
        self.assertEqual(policy.max_temperature_c_warning, 75.0)
        self.assertEqual(policy.max_temperature_c_reject, 80.0)
        self.assertEqual(policy.disk_read_latency_ms_warning, 20.0)
        self.assertEqual(policy.disk_read_latency_ms_reject, 50.0)
        self.assertEqual(policy.disk_queue_depth_warning, 4.0)
        self.assertEqual(policy.disk_queue_depth_reject, 8.0)
        self.assertIsNone(policy.network_reserve_kbps)
        self.assertIs(policy.unknown_inputs_action, FailClosedAction.ALLOW_WITH_WARNING)
        self.assertTrue(policy.cpu_trend_rising_escalates_warning)

    def test_default_policy_is_a_plain_construction(self):
        self.assertEqual(DEFAULT_ADMISSION_POLICY, AdmissionPolicy())

    def test_default_workload_priority_is_attached(self):
        self.assertEqual(
            DEFAULT_ADMISSION_POLICY.workload_priority.order,
            DEFAULT_WORKLOAD_PRIORITY_ORDER,
        )


class EvidenceGateTests(unittest.TestCase):
    """§9.4: a third stream only after measured evidence (§9.5)."""

    def test_raising_direct_play_cap_is_refused_while_evidence_required(self):
        with self.assertRaises(AdmissionPolicyError) as ctx:
            AdmissionPolicy(
                max_concurrent_direct_play_streams=3, max_total_streams=3
            )
        self.assertIn("requires_benchmark_evidence", str(ctx.exception))

    def test_raising_transcode_cap_is_refused_while_evidence_required(self):
        with self.assertRaises(AdmissionPolicyError):
            AdmissionPolicy(
                max_concurrent_transcode_streams=1, max_total_streams=3
            )

    def test_raising_total_cap_is_refused_while_evidence_required(self):
        with self.assertRaises(AdmissionPolicyError):
            AdmissionPolicy(max_total_streams=3)

    def test_caps_are_settable_once_evidence_is_attested(self):
        policy = AdmissionPolicy(
            requires_benchmark_evidence=False,
            max_concurrent_direct_play_streams=3,
            max_concurrent_transcode_streams=1,
            max_total_streams=4,
        )
        self.assertEqual(policy.max_concurrent_direct_play_streams, 3)
        self.assertEqual(policy.max_concurrent_transcode_streams, 1)
        self.assertEqual(policy.max_total_streams, 4)

    def test_lowering_below_baseline_is_allowed_even_while_evidence_required(self):
        policy = AdmissionPolicy(
            max_concurrent_direct_play_streams=1, max_total_streams=1
        )
        self.assertEqual(policy.max_concurrent_direct_play_streams, 1)


class PolicyValidationTests(unittest.TestCase):
    def test_total_cap_must_cover_the_kind_caps(self):
        with self.assertRaises(AdmissionPolicyError):
            AdmissionPolicy(max_total_streams=1)

    def test_negative_caps_are_refused(self):
        with self.assertRaises(AdmissionPolicyError):
            AdmissionPolicy(max_concurrent_direct_play_streams=-1)

    def test_non_integer_caps_are_refused(self):
        with self.assertRaises(AdmissionPolicyError):
            AdmissionPolicy(max_concurrent_direct_play_streams=2.5)
        with self.assertRaises(AdmissionPolicyError):
            AdmissionPolicy(max_total_streams=True)

    def test_warning_must_be_below_reject(self):
        with self.assertRaises(AdmissionPolicyError):
            AdmissionPolicy(cpu_percent_warning=90.0, cpu_percent_reject=80.0)
        with self.assertRaises(AdmissionPolicyError):
            AdmissionPolicy(cpu_percent_warning=90.0, cpu_percent_reject=90.0)
        with self.assertRaises(AdmissionPolicyError):
            AdmissionPolicy(memory_percent_warning=95.0)
        with self.assertRaises(AdmissionPolicyError):
            AdmissionPolicy(disk_queue_depth_warning=8.0, disk_queue_depth_reject=4.0)

    def test_percent_thresholds_must_stay_in_range(self):
        with self.assertRaises(AdmissionPolicyError):
            AdmissionPolicy(cpu_percent_warning=0.0)
        with self.assertRaises(AdmissionPolicyError):
            AdmissionPolicy(cpu_percent_reject=100.5)

    def test_non_numeric_thresholds_are_refused(self):
        with self.assertRaises(AdmissionPolicyError):
            AdmissionPolicy(cpu_percent_warning="80")  # type: ignore[arg-type]
        with self.assertRaises(AdmissionPolicyError):
            AdmissionPolicy(max_temperature_c_reject=float("nan"))

    def test_network_reserve_must_be_positive_or_none(self):
        with self.assertRaises(AdmissionPolicyError):
            AdmissionPolicy(network_reserve_kbps=-1.0)
        with self.assertRaises(AdmissionPolicyError):
            AdmissionPolicy(network_reserve_kbps=0.0)
        self.assertEqual(
            AdmissionPolicy(network_reserve_kbps=20_000.0).network_reserve_kbps,
            20_000.0,
        )

    def test_unknown_inputs_action_must_be_a_fail_closed_action(self):
        with self.assertRaises(TypeError):
            AdmissionPolicy(unknown_inputs_action="reject")  # type: ignore[arg-type]

    def test_workload_priority_must_be_the_policy_type(self):
        with self.assertRaises(TypeError):
            AdmissionPolicy(workload_priority=DEFAULT_WORKLOAD_PRIORITY_ORDER)

    def test_flag_and_bool_fields_must_be_bools(self):
        with self.assertRaises(AdmissionPolicyError):
            AdmissionPolicy(requires_benchmark_evidence=1)  # type: ignore[arg-type]
        with self.assertRaises(AdmissionPolicyError):
            AdmissionPolicy(cpu_trend_rising_escalates_warning="yes")  # type: ignore[arg-type]


class FailClosedActionTests(unittest.TestCase):
    def test_both_actions_are_closed_outcomes(self):
        self.assertEqual(
            {action.value for action in FailClosedAction},
            {"allow_with_warning", "temporarily_reject"},
        )


if __name__ == "__main__":
    unittest.main()
