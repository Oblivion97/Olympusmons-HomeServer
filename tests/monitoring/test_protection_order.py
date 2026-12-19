"""Unit tests for existing-session protection (ARCHITECTURE §9.2).

Under pressure, background work must be recommended to yield *before* new
streams are refused; terminating existing streams must not be expressible
as an outcome — enforced by the type system, not convention.  Non-critical
backup throttling is recommended only according to backup policy (§9.2 #4),
and sustained pressure notifies the administrator (§9.2 #6).
"""

from __future__ import annotations

import unittest

from monitoring import (
    PROTECTION_ACTION_ORDER,
    AdmissionOutcome,
    BackgroundWorkload,
    Decision,
    ProtectionAction,
    Reading,
    Reason,
    ResourceSnapshot,
    Trend,
    WorkloadClass,
    protection_index,
    protection_sequence,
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


class OutcomeTypeEnforcementTests(unittest.TestCase):
    def test_outcome_enum_contains_exactly_the_three_91_outcomes(self):
        self.assertEqual(
            {outcome.value for outcome in AdmissionOutcome},
            {"allow", "allow_with_warning", "temporarily_reject"},
        )

    def test_terminate_existing_is_not_a_member(self):
        with self.assertRaises(ValueError):
            AdmissionOutcome("terminate_existing")  # type: ignore[arg-type]
        self.assertNotIn(
            "terminate_existing", [outcome.value for outcome in AdmissionOutcome]
        )

    def test_decision_refuses_a_non_member_outcome_by_type(self):
        with self.assertRaises(TypeError):
            Decision(outcome="terminate_existing", reasons=(Reason("x"),))
        with self.assertRaises(TypeError):
            Decision(outcome="allow", reasons=(Reason("x"),))

    def test_engine_can_never_return_a_terminate_existing_outcome(self):
        decision = evaluate_admission(
            healthy(cpu_percent=Reading.ok(99.0))
        )
        self.assertIsInstance(decision.outcome, AdmissionOutcome)
        self.assertIs(decision.outcome, AdmissionOutcome.TEMPORARILY_REJECT)


class ProtectionSequenceHelperTests(unittest.TestCase):
    def test_order_matches_92_steps_exactly(self):
        self.assertEqual(
            PROTECTION_ACTION_ORDER,
            (
                ProtectionAction.PRESERVE_ACTIVE_STREAMS,
                ProtectionAction.THROTTLE_PAUSE_BACKGROUND_DOWNLOADS,
                ProtectionAction.DEFER_LIBRARY_AND_MAINTENANCE,
                ProtectionAction.THROTTLE_NON_CRITICAL_BACKUP,
                ProtectionAction.REJECT_NEW_STREAMS,
                ProtectionAction.NOTIFY_ADMIN_SUSTAINED_PRESSURE,
            ),
        )

    def test_full_reject_sequence(self):
        sequence = protection_sequence(
            reject=True, backup_throttling_permitted=True, sustained_pressure=False
        )
        self.assertEqual(
            sequence,
            (
                ProtectionAction.PRESERVE_ACTIVE_STREAMS,
                ProtectionAction.THROTTLE_PAUSE_BACKGROUND_DOWNLOADS,
                ProtectionAction.DEFER_LIBRARY_AND_MAINTENANCE,
                ProtectionAction.THROTTLE_NON_CRITICAL_BACKUP,
                ProtectionAction.REJECT_NEW_STREAMS,
            ),
        )

    def test_background_yields_come_before_rejecting_new_streams(self):
        sequence = protection_sequence(
            reject=True, backup_throttling_permitted=True, sustained_pressure=False
        )
        self.assertLess(
            protection_index(ProtectionAction.THROTTLE_PAUSE_BACKGROUND_DOWNLOADS),
            protection_index(ProtectionAction.REJECT_NEW_STREAMS),
        )

    def test_backup_step_only_when_policy_permits(self):
        without_backup = protection_sequence(
            reject=True, backup_throttling_permitted=False, sustained_pressure=False
        )
        self.assertNotIn(ProtectionAction.THROTTLE_NON_CRITICAL_BACKUP, without_backup)

    def test_sustained_pressure_appends_notification_last(self):
        sequence = protection_sequence(
            reject=True, backup_throttling_permitted=True, sustained_pressure=True
        )
        self.assertIs(sequence[-1], ProtectionAction.NOTIFY_ADMIN_SUSTAINED_PRESSURE)


class DecisionProtectionOrderingTests(unittest.TestCase):
    def test_reject_decision_recommends_yields_before_refusal(self):
        decision = evaluate_admission(healthy(cpu_percent=Reading.ok(95.0)))
        self.assertIs(decision.outcome, AdmissionOutcome.TEMPORARILY_REJECT)
        self.assertEqual(
            decision.recommended_actions,
            (
                ProtectionAction.PRESERVE_ACTIVE_STREAMS,
                ProtectionAction.THROTTLE_PAUSE_BACKGROUND_DOWNLOADS,
                ProtectionAction.DEFER_LIBRARY_AND_MAINTENANCE,
                ProtectionAction.REJECT_NEW_STREAMS,
            ),
        )
        self.assertLess(
            decision.recommended_actions.index(
                ProtectionAction.THROTTLE_PAUSE_BACKGROUND_DOWNLOADS
            ),
            decision.recommended_actions.index(ProtectionAction.REJECT_NEW_STREAMS),
        )

    def test_warning_decision_recommends_yields_but_no_refusal(self):
        decision = evaluate_admission(healthy(cpu_percent=Reading.ok(82.0)))
        self.assertIs(decision.outcome, AdmissionOutcome.ALLOW_WITH_WARNING)
        self.assertEqual(
            decision.recommended_actions,
            (
                ProtectionAction.PRESERVE_ACTIVE_STREAMS,
                ProtectionAction.THROTTLE_PAUSE_BACKGROUND_DOWNLOADS,
                ProtectionAction.DEFER_LIBRARY_AND_MAINTENANCE,
            ),
        )

    def test_backup_throttle_recommended_only_when_backup_policy_permits(self):
        snapshot = healthy(
            cpu_percent=Reading.ok(95.0),
            background_workloads=(
                BackgroundWorkload(kind=WorkloadClass.NORMAL_BACKUP,
                                   label="nightly sync"),
            ),
            backup_throttling_permitted=True,
        )
        decision = evaluate_admission(snapshot)
        actions = decision.recommended_actions
        self.assertIn(ProtectionAction.THROTTLE_NON_CRITICAL_BACKUP, actions)
        self.assertLess(
            actions.index(ProtectionAction.THROTTLE_NON_CRITICAL_BACKUP),
            actions.index(ProtectionAction.REJECT_NEW_STREAMS),
        )

    def test_backup_throttle_skipped_when_backup_policy_stays_silent(self):
        snapshot = healthy(
            cpu_percent=Reading.ok(95.0),
            background_workloads=(
                BackgroundWorkload(kind=WorkloadClass.NORMAL_BACKUP),
            ),
            backup_throttling_permitted=None,
        )
        decision = evaluate_admission(snapshot)
        self.assertNotIn(ProtectionAction.THROTTLE_NON_CRITICAL_BACKUP,
                         decision.recommended_actions)
        self.assertTrue(
            any(
                reason.subject == "backup_throttling_permitted"
                for reason in decision.reasons
                if reason.code == "metric_unknown"
            )
        )

    def test_backup_throttle_skipped_when_backup_policy_forbids(self):
        snapshot = healthy(
            cpu_percent=Reading.ok(95.0),
            background_workloads=(
                BackgroundWorkload(kind=WorkloadClass.NORMAL_BACKUP),
            ),
            backup_throttling_permitted=False,
        )
        decision = evaluate_admission(snapshot)
        self.assertNotIn(ProtectionAction.THROTTLE_NON_CRITICAL_BACKUP,
                         decision.recommended_actions)
        self.assertIn("backup_throttling_forbidden_by_policy", decision.reason_codes)

    def test_backup_step_omitted_when_no_backup_runs(self):
        decision = evaluate_admission(
            healthy(cpu_percent=Reading.ok(95.0), backup_throttling_permitted=True)
        )
        self.assertNotIn(ProtectionAction.THROTTLE_NON_CRITICAL_BACKUP,
                         decision.recommended_actions)

    def test_sustained_pressure_notifies_the_administrator(self):
        decision = evaluate_admission(
            healthy(cpu_percent=Reading.ok(95.0), pressure_sustained=True)
        )
        self.assertIs(
            decision.recommended_actions[-1],
            ProtectionAction.NOTIFY_ADMIN_SUSTAINED_PRESSURE,
        )
        self.assertIn("sustained_pressure_reported", decision.reason_codes)

    def test_allow_with_sustained_pressure_only_notifies(self):
        decision = evaluate_admission(healthy(pressure_sustained=True))
        self.assertIs(decision.outcome, AdmissionOutcome.ALLOW)
        self.assertEqual(
            decision.recommended_actions,
            (ProtectionAction.NOTIFY_ADMIN_SUSTAINED_PRESSURE,),
        )

    def test_allow_without_pressure_recommends_nothing(self):
        decision = evaluate_admission(healthy())
        self.assertEqual(decision.recommended_actions, ())


class DecisionValidationTests(unittest.TestCase):
    def test_reasons_must_be_present_on_every_decision(self):
        with self.assertRaises(ValueError):
            Decision(outcome=AdmissionOutcome.ALLOW, reasons=())

    def test_recommended_actions_must_follow_the_92_order(self):
        reasons = (Reason("cpu_load_critical"),)
        with self.assertRaises(ValueError):
            Decision(
                outcome=AdmissionOutcome.TEMPORARILY_REJECT,
                reasons=reasons,
                recommended_actions=(
                    ProtectionAction.REJECT_NEW_STREAMS,
                    ProtectionAction.PRESERVE_ACTIVE_STREAMS,
                ),
            )
        with self.assertRaises(ValueError):
            Decision(
                outcome=AdmissionOutcome.TEMPORARILY_REJECT,
                reasons=reasons,
                recommended_actions=(
                    ProtectionAction.THROTTLE_PAUSE_BACKGROUND_DOWNLOADS,
                    ProtectionAction.PRESERVE_ACTIVE_STREAMS,
                ),
            )
        valid = Decision(
            outcome=AdmissionOutcome.TEMPORARILY_REJECT,
            reasons=reasons,
            recommended_actions=(
                ProtectionAction.PRESERVE_ACTIVE_STREAMS,
                ProtectionAction.REJECT_NEW_STREAMS,
            ),
        )
        self.assertEqual(len(valid.recommended_actions), 2)


if __name__ == "__main__":
    unittest.main()
