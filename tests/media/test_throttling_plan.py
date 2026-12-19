"""Tests for the pure throttling planner (media/throttling.py, SPR1-A4-02).

Two layers:

* **Contract cross-checks** — the planner is written against the DOCUMENTED
  Decision/priority shapes (monitoring/README.md) without importing
  ``monitoring``; these tests compare the planner's documented constants
  against the live package, so a shape drift (including anything SPR1-A7-02
  changes) fails loudly here.
* **Behavior** — real ``Decision`` objects from ``monitoring.evaluate_admission``
  plus duck-typed fakes for precise validation cases: §9.2 ordering,
  §9.3 priority-driven determinism, fail-closed rejection of invalid input.
"""

from __future__ import annotations

import dataclasses
import sys
import unittest
from dataclasses import dataclass, field
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from media.throttling import (  # noqa: E402
    CANONICAL_ACTION_ORDER,
    ThrottlingError,
    ThrottlingPlan,
    WORKLOAD_CLASSES,
    build_throttling_plan,
    normalize_priority_order,
    validate_action_sequence,
)

import monitoring  # noqa: E402  (read-only consumption of the integrated contract)
from monitoring import (  # noqa: E402
    ActiveStream,
    BackgroundWorkload,
    Reading,
    ResourceSnapshot,
    Trend,
    WorkloadClass,
    WorkloadPriorityPolicy,
    evaluate_admission,
)
from monitoring.decision import ProtectionAction  # noqa: E402


@dataclass(frozen=True)
class FakeReason:
    code: str = "cpu_load_critical"
    detail: str = "cpu 95 >= 90"
    subject: str = "cpu_percent"


@dataclass(frozen=True)
class FakeAlternative:
    kind: str = "lower_bitrate"
    detail: str = "a 4 Mbps rendition exists"
    max_bitrate_kbps: float | None = 4_000.0


@dataclass(frozen=True)
class FakeDecision:
    """Duck-typed Decision with exactly the documented attribute shape."""

    outcome: str = "temporarily_reject"
    recommended_actions: tuple = (
        "preserve_active_streams",
        "throttle_pause_background_downloads",
        "defer_library_and_maintenance",
        "reject_new_streams",
        "notify_admin_sustained_pressure",
    )
    alternative: object | None = None
    retry_advisable: bool = True
    reasons: tuple = (FakeReason(),)


def reject_snapshot(
    *,
    sustained: bool = True,
    with_backup: bool = False,
    backup_permitted: bool | None = None,
    network_kbps: float = 25_000.0,
    requires_transcode: bool = False,
) -> ResourceSnapshot:
    workloads: tuple = (BackgroundWorkload(kind=WorkloadClass.MEDIA_DOWNLOADS, label="qbittorrent"),)
    if with_backup:
        workloads = workloads + (
            BackgroundWorkload(kind=WorkloadClass.NORMAL_BACKUP, label="nightly"),
        )
    return ResourceSnapshot(
        cpu_percent=Reading.ok(95.0),
        cpu_load_trend=Trend.STABLE,
        memory_percent=Reading.ok(58.0),
        temperature_c=Reading.ok(68.0),
        thermal_throttling=Reading.ok(False),
        network_available_kbps=Reading.ok(network_kbps),
        disk_read_latency_ms=Reading.ok(11.0),
        disk_queue_depth=Reading.ok(2.0),
        active_streams=(ActiveStream(bitrate_kbps=8_000.0, is_direct_play=True),),
        requested_bitrate_kbps=12_000.0,
        requires_transcode=requires_transcode,
        direct_play_possible=True,
        lower_bitrate_available=True,
        media_is_4k=False,
        background_workloads=workloads,
        backup_throttling_permitted=backup_permitted,
        pressure_sustained=sustained,
    )


class ContractCrosscheckTests(unittest.TestCase):
    """The documented shapes the planner codes against must equal the live
    monitoring package (catches drift, including SPR1-A7-02 changes)."""

    def test_canonical_action_order_matches_monitoring(self) -> None:
        live = tuple(a.value for a in monitoring.decision.PROTECTION_ACTION_ORDER)
        self.assertEqual(CANONICAL_ACTION_ORDER, live)

    def test_workload_classes_match_monitoring(self) -> None:
        self.assertEqual(
            set(WORKLOAD_CLASSES), {w.value for w in WorkloadClass}
        )
        self.assertEqual(len(WORKLOAD_CLASSES), len(WorkloadClass))

    def test_default_priority_order_matches_monitoring(self) -> None:
        live_default = tuple(w.value for w in WorkloadPriorityPolicy().order)
        self.assertEqual(
            tuple(normalize_priority_order(live_default)),
            tuple(normalize_priority_order(WorkloadPriorityPolicy())),
        )


class RealDecisionPlanTests(unittest.TestCase):
    """Planner against genuine Decision objects from evaluate_admission."""

    def test_full_pressure_plan_follows_92_order(self) -> None:
        decision = evaluate_admission(reject_snapshot())
        plan = build_throttling_plan(decision, WorkloadPriorityPolicy())
        self.assertEqual(
            plan.action_names(),
            (
                "preserve_active_streams",
                "throttle_pause_background_downloads",
                "defer_library_and_maintenance",
                "reject_new_streams",
                "notify_admin_sustained_pressure",
            ),
        )

    def test_download_steps_yield_seeding_before_media_downloads(self) -> None:
        decision = evaluate_admission(reject_snapshot())
        plan = build_throttling_plan(decision, WorkloadPriorityPolicy())
        downloads = [s for s in plan.steps
                     if s.action == "throttle_pause_background_downloads"]
        self.assertEqual(
            [(s.workload_class, s.priority_rank) for s in downloads],
            [("seeding", 7), ("media_downloads", 6)],
        )

    def test_step_classes_and_ranks_annotated(self) -> None:
        decision = evaluate_admission(reject_snapshot())
        plan = build_throttling_plan(decision, WorkloadPriorityPolicy())
        by_action = {s.action: s for s in plan.steps if s.action in {
            "preserve_active_streams", "defer_library_and_maintenance",
            "reject_new_streams",
        }}
        self.assertEqual(by_action["preserve_active_streams"].workload_class, "existing_playback")
        self.assertEqual(by_action["preserve_active_streams"].priority_rank, 2)
        self.assertEqual(by_action["defer_library_and_maintenance"].workload_class, "maintenance")
        self.assertEqual(by_action["defer_library_and_maintenance"].priority_rank, 8)
        self.assertEqual(by_action["reject_new_streams"].workload_class, "new_playback_admission")
        self.assertEqual(by_action["reject_new_streams"].priority_rank, 4)

    def test_backup_step_only_when_permitted_and_running(self) -> None:
        with_backup = evaluate_admission(
            reject_snapshot(with_backup=True, backup_permitted=True)
        )
        plan = build_throttling_plan(with_backup, WorkloadPriorityPolicy())
        self.assertIn("throttle_non_critical_backup", plan.action_names())
        backup_step = plan.steps_for_class("normal_backup")[0]
        self.assertEqual(backup_step.priority_rank, 5)

        without_backup = evaluate_admission(reject_snapshot())
        plan = build_throttling_plan(without_backup, WorkloadPriorityPolicy())
        self.assertNotIn("throttle_non_critical_backup", plan.action_names())

    def test_notify_step_carries_reason_codes(self) -> None:
        decision = evaluate_admission(reject_snapshot())
        plan = build_throttling_plan(decision, WorkloadPriorityPolicy())
        notify = [s for s in plan.steps
                  if s.action == "notify_admin_sustained_pressure"][0]
        self.assertIn("cpu_load_critical", notify.detail)

    def test_allow_outcome_yields_empty_plan(self) -> None:
        decision = evaluate_admission(ResourceSnapshot(
            cpu_percent=Reading.ok(20.0),
            cpu_load_trend=Trend.STABLE,
            memory_percent=Reading.ok(30.0),
            temperature_c=Reading.ok(45.0),
            thermal_throttling=Reading.ok(False),
            network_available_kbps=Reading.ok(90_000.0),
            disk_read_latency_ms=Reading.ok(2.0),
            disk_queue_depth=Reading.ok(1.0),
            active_streams=(),
            requested_bitrate_kbps=6_000.0,
            requires_transcode=False,
            direct_play_possible=True,
            lower_bitrate_available=False,
            media_is_4k=False,
        ))
        plan = build_throttling_plan(decision, WorkloadPriorityPolicy())
        self.assertEqual(plan.outcome, "allow")
        self.assertEqual(plan.steps, ())

    def test_alternative_and_retry_passthrough(self) -> None:
        # A transcode candidate that could Direct Play instead gets the
        # §9.1 alternative option offered on the Decision (network-driven
        # rejection with direct_play possible); the plan surfaces it as data.
        decision = evaluate_admission(
            reject_snapshot(network_kbps=2_000.0, requires_transcode=True)
        )
        plan = build_throttling_plan(decision, WorkloadPriorityPolicy())
        self.assertIsNotNone(plan.alternative)
        self.assertEqual(plan.alternative.kind, "direct_play")
        self.assertIsInstance(plan.retry_advisable, bool)

    def test_warn_outcome_recommends_background_steps_but_not_rejection(self) -> None:
        decision = evaluate_admission(ResourceSnapshot())  # everything unknown
        self.assertEqual(
            decision.outcome, monitoring.decision.AdmissionOutcome.ALLOW_WITH_WARNING
        )
        plan = build_throttling_plan(decision, WorkloadPriorityPolicy())
        self.assertNotIn("reject_new_streams", plan.action_names())
        self.assertIn("preserve_active_streams", plan.action_names())


class ValidationTests(unittest.TestCase):
    """Fail-closed behavior on malformed documented-shape inputs."""

    def test_unknown_action_rejected(self) -> None:
        with self.assertRaises(ThrottlingError):
            validate_action_sequence(("terminate_existing",), outcome="temporarily_reject")

    def test_out_of_order_rejected(self) -> None:
        with self.assertRaises(ThrottlingError):
            validate_action_sequence(
                ("defer_library_and_maintenance", "preserve_active_streams"),
                outcome="temporarily_reject",
            )

    def test_duplicated_action_rejected(self) -> None:
        with self.assertRaises(ThrottlingError):
            validate_action_sequence(
                ("preserve_active_streams", "preserve_active_streams"),
                outcome="allow_with_warning",
            )

    def test_reject_new_streams_requires_rejection_outcome(self) -> None:
        with self.assertRaises(ThrottlingError):
            validate_action_sequence(
                ("preserve_active_streams", "reject_new_streams"),
                outcome="allow",
            )

    def test_missing_decision_attribute_rejected(self) -> None:
        @dataclass(frozen=True)
        class Incomplete:
            outcome: str = "allow"
            recommended_actions: tuple = ()
            alternative: object | None = None  # retry_advisable missing

        with self.assertRaises(ThrottlingError):
            build_throttling_plan(Incomplete())

    def test_unknown_outcome_rejected(self) -> None:
        with self.assertRaises(ThrottlingError):
            build_throttling_plan(
                dataclasses.replace(FakeDecision(), outcome="terminate_existing")
            )

    def test_non_bool_retry_advisable_rejected(self) -> None:
        with self.assertRaises(ThrottlingError):
            build_throttling_plan(
                dataclasses.replace(FakeDecision(), retry_advisable="yes")
            )

    def test_monitoring_enum_members_accepted(self) -> None:
        actions = (
            ProtectionAction.PRESERVE_ACTIVE_STREAMS,
            ProtectionAction.NOTIFY_ADMIN_SUSTAINED_PRESSURE,
        )
        normalized = validate_action_sequence(
            actions, outcome="allow_with_warning"
        )
        self.assertEqual(normalized, ("preserve_active_streams", "notify_admin_sustained_pressure"))


class PriorityOrderTests(unittest.TestCase):
    """§9.3 priority is a policy-driven SEQUENCE (A8-06 LOW-1 honored here)."""

    def test_set_order_rejected(self) -> None:
        with self.assertRaises(ThrottlingError):
            normalize_priority_order(set(WORKLOAD_CLASSES))

    def test_string_and_dict_orders_rejected(self) -> None:
        for bad in ("media_downloads", {"media_downloads": 1}):
            with self.subTest(bad=bad):
                with self.assertRaises(ThrottlingError):
                    normalize_priority_order(bad)

    def test_incomplete_permutation_rejected(self) -> None:
        with self.assertRaises(ThrottlingError):
            normalize_priority_order(("media_downloads", "seeding"))

    def test_unknown_class_rejected(self) -> None:
        bad = WORKLOAD_CLASSES + ("database_maintenance",)
        with self.assertRaises(ThrottlingError):
            normalize_priority_order(bad)

    def test_real_policy_object_accepted(self) -> None:
        self.assertEqual(
            normalize_priority_order(WorkloadPriorityPolicy()),
            tuple(w.value for w in WorkloadPriorityPolicy().order),
        )

    def test_custom_order_changes_download_yield_order(self) -> None:
        # Swap media_downloads and seeding in the default order: seeding is
        # now MORE protected, so media_downloads must yield first.
        custom = WorkloadPriorityPolicy(order=tuple(
            WorkloadClass(w) for w in (
                "host_storage_safety", "existing_playback", "critical_backup",
                "new_playback_admission", "normal_backup",
                "seeding", "media_downloads", "maintenance",
            )
        ))
        decision = evaluate_admission(reject_snapshot())
        plan = build_throttling_plan(decision, custom)
        downloads = [s for s in plan.steps
                     if s.action == "throttle_pause_background_downloads"]
        self.assertEqual(
            [(s.workload_class, s.priority_rank) for s in downloads],
            [("media_downloads", 7), ("seeding", 6)],
        )

    def test_set_priority_rejected_in_plan_build(self) -> None:
        decision = evaluate_admission(reject_snapshot())
        with self.assertRaises(ThrottlingError):
            build_throttling_plan(decision, set(WORKLOAD_CLASSES))


class DeterminismTests(unittest.TestCase):
    def test_equal_inputs_produce_equal_plans(self) -> None:
        decision = evaluate_admission(reject_snapshot())
        self.assertEqual(
            build_throttling_plan(decision, WorkloadPriorityPolicy()),
            build_throttling_plan(decision, WorkloadPriorityPolicy()),
        )

    def test_plan_is_frozen_data(self) -> None:
        plan = build_throttling_plan(
            dataclasses.replace(
                FakeDecision(), recommended_actions=("preserve_active_streams",)
            ),
            WorkloadPriorityPolicy(),
        )
        with self.assertRaises(dataclasses.FrozenInstanceError):
            plan.outcome = "allow"  # type: ignore[misc]

    def test_action_names_deduplicated(self) -> None:
        plan = build_throttling_plan(
            dataclasses.replace(FakeDecision()), WorkloadPriorityPolicy()
        )
        names = plan.action_names()
        self.assertEqual(len(names), len(set(names)))

    def test_steps_for_class_filter(self) -> None:
        plan = build_throttling_plan(
            dataclasses.replace(FakeDecision()), WorkloadPriorityPolicy()
        )
        downloads = plan.steps_for_class("media_downloads")
        self.assertEqual(len(downloads), 1)
        self.assertEqual(downloads[0].priority_rank, 6)


if __name__ == "__main__":
    unittest.main()
