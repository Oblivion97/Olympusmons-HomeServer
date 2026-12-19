"""Unit tests for the §9.3 workload priority model as data.

Default order must equal ARCHITECTURE §9.3 exactly; the ordering is
policy-based (administrators may reorder), validated as a permutation; the
yield order under pressure is the deterministic reverse.
"""

from __future__ import annotations

import unittest

from monitoring import (
    DEFAULT_WORKLOAD_PRIORITY_ORDER,
    AdmissionPolicyError,
    BackgroundWorkload,
    WorkloadClass,
    WorkloadPriorityPolicy,
)


def workload(kind, label=""):
    return BackgroundWorkload(kind=kind, label=label)


class DefaultPriorityTests(unittest.TestCase):
    def test_default_order_matches_section_93_exactly(self):
        self.assertEqual(
            DEFAULT_WORKLOAD_PRIORITY_ORDER,
            (
                WorkloadClass.HOST_STORAGE_SAFETY,
                WorkloadClass.EXISTING_PLAYBACK,
                WorkloadClass.CRITICAL_BACKUP,
                WorkloadClass.NEW_PLAYBACK_ADMISSION,
                WorkloadClass.NORMAL_BACKUP,
                WorkloadClass.MEDIA_DOWNLOADS,
                WorkloadClass.SEEDING,
                WorkloadClass.MAINTENANCE,
            ),
        )

    def test_workload_class_members(self):
        self.assertEqual(len(list(WorkloadClass)), 8)

    def test_existing_playback_outranks_new_playback(self):
        policy = WorkloadPriorityPolicy()
        self.assertLess(
            policy.rank(WorkloadClass.EXISTING_PLAYBACK),
            policy.rank(WorkloadClass.NEW_PLAYBACK_ADMISSION),
        )

    def test_host_storage_safety_is_most_protected(self):
        policy = WorkloadPriorityPolicy()
        self.assertEqual(policy.rank(WorkloadClass.HOST_STORAGE_SAFETY), 1)

    def test_ranks_are_one_based_and_dense(self):
        policy = WorkloadPriorityPolicy()
        ranks = sorted(policy.rank(w) for w in WorkloadClass)
        self.assertEqual(ranks, [1, 2, 3, 4, 5, 6, 7, 8])

    def test_yield_order_is_the_deterministic_reverse(self):
        policy = WorkloadPriorityPolicy()
        self.assertEqual(policy.yield_order(), tuple(reversed(policy.order)))
        self.assertIs(policy.yield_order()[0], WorkloadClass.MAINTENANCE)
        self.assertIs(policy.yield_order()[-1], WorkloadClass.HOST_STORAGE_SAFETY)


class PolicyBasedOrderingTests(unittest.TestCase):
    def test_administrator_may_reorder_backup_and_download_priority(self):
        reordered = (
            WorkloadClass.HOST_STORAGE_SAFETY,
            WorkloadClass.EXISTING_PLAYBACK,
            WorkloadClass.CRITICAL_BACKUP,
            WorkloadClass.NEW_PLAYBACK_ADMISSION,
            WorkloadClass.MEDIA_DOWNLOADS,
            WorkloadClass.NORMAL_BACKUP,
            WorkloadClass.SEEDING,
            WorkloadClass.MAINTENANCE,
        )
        policy = WorkloadPriorityPolicy(order=reordered)
        self.assertLess(
            policy.rank(WorkloadClass.MEDIA_DOWNLOADS),
            policy.rank(WorkloadClass.NORMAL_BACKUP),
        )
        # The policy attaches to the admission policy unchanged.
        self.assertEqual(policy.order, reordered)

    def test_order_accepts_lists_and_normalizes_to_tuple(self):
        policy = WorkloadPriorityPolicy(order=list(DEFAULT_WORKLOAD_PRIORITY_ORDER))
        self.assertEqual(policy.order, DEFAULT_WORKLOAD_PRIORITY_ORDER)
        self.assertIsInstance(policy.order, tuple)

    def test_duplicates_are_refused(self):
        bad = list(DEFAULT_WORKLOAD_PRIORITY_ORDER)
        bad[0] = WorkloadClass.MAINTENANCE
        with self.assertRaises(AdmissionPolicyError):
            WorkloadPriorityPolicy(order=tuple(bad))

    def test_missing_members_are_refused(self):
        bad = tuple(w for w in DEFAULT_WORKLOAD_PRIORITY_ORDER
                    if w is not WorkloadClass.SEEDING)
        with self.assertRaises(AdmissionPolicyError):
            WorkloadPriorityPolicy(order=bad)

    def test_non_members_are_refused(self):
        with self.assertRaises(AdmissionPolicyError):
            WorkloadPriorityPolicy(order=("host_storage_safety",) * 8)

    def test_rank_requires_a_workload_class(self):
        with self.assertRaises(TypeError):
            WorkloadPriorityPolicy().rank("maintenance")


class WorkloadSequenceStrictnessTests(unittest.TestCase):
    """SPR1-A8-06 LOW-1: ``order`` must be an ordered list/tuple.

    A set (or any unordered iterable) would silently impose a
    process-dependent priority order — hash randomization reorders str-based
    enum members between processes, so priorities could change across service
    restarts.  Unordered inputs are rejected with a clear error instead.
    """

    def test_set_order_is_rejected(self):
        with self.assertRaises(AdmissionPolicyError) as ctx:
            WorkloadPriorityPolicy(order=set(DEFAULT_WORKLOAD_PRIORITY_ORDER))
        self.assertIn("list or tuple", str(ctx.exception))

    def test_other_unordered_iterables_are_rejected(self):
        bad_inputs = [
            ("frozenset", frozenset(WorkloadClass)),
            ("dict", dict.fromkeys(WorkloadClass)),
            ("generator", (workload_class for workload_class in WorkloadClass)),
        ]
        for name, bad in bad_inputs:
            with self.subTest(input=name):
                with self.assertRaises(AdmissionPolicyError) as ctx:
                    WorkloadPriorityPolicy(order=bad)
                self.assertIn("list or tuple", str(ctx.exception))

    def test_list_order_round_trips_to_tuple(self):
        source_list = list(DEFAULT_WORKLOAD_PRIORITY_ORDER)
        policy = WorkloadPriorityPolicy(order=source_list)
        self.assertEqual(policy.order, DEFAULT_WORKLOAD_PRIORITY_ORDER)
        self.assertIsInstance(policy.order, tuple)

    def test_tuple_order_round_trips_identically(self):
        policy = WorkloadPriorityPolicy(order=DEFAULT_WORKLOAD_PRIORITY_ORDER)
        self.assertIs(policy.order, DEFAULT_WORKLOAD_PRIORITY_ORDER)

    def test_repeated_construction_from_a_list_is_deterministic(self):
        first = WorkloadPriorityPolicy(order=list(DEFAULT_WORKLOAD_PRIORITY_ORDER))
        second = WorkloadPriorityPolicy(order=list(DEFAULT_WORKLOAD_PRIORITY_ORDER))
        self.assertEqual(first.order, second.order)


class SortWorkloadsTests(unittest.TestCase):
    def test_sort_workloads_orders_highest_priority_first(self):
        policy = WorkloadPriorityPolicy()
        items = [
            workload(WorkloadClass.MAINTENANCE, "library scan"),
            workload(WorkloadClass.EXISTING_PLAYBACK, "living room"),
            workload(WorkloadClass.MEDIA_DOWNLOADS, "episode fetch"),
        ]
        sorted_items = policy.sort_workloads(items)
        self.assertEqual(
            [item.kind for item in sorted_items],
            [
                WorkloadClass.EXISTING_PLAYBACK,
                WorkloadClass.MEDIA_DOWNLOADS,
                WorkloadClass.MAINTENANCE,
            ],
        )

    def test_sort_workloads_is_stable_for_equal_priority(self):
        policy = WorkloadPriorityPolicy()
        first = workload(WorkloadClass.EXISTING_PLAYBACK, "first")
        second = workload(WorkloadClass.EXISTING_PLAYBACK, "second")
        sorted_items = policy.sort_workloads([first, second])
        self.assertEqual([item.label for item in sorted_items], ["first", "second"])

    def test_sort_workloads_does_not_mutate_the_input(self):
        policy = WorkloadPriorityPolicy()
        items = [
            workload(WorkloadClass.MAINTENANCE),
            workload(WorkloadClass.EXISTING_PLAYBACK),
        ]
        policy.sort_workloads(items)
        self.assertEqual(
            [item.kind for item in items],
            [WorkloadClass.MAINTENANCE, WorkloadClass.EXISTING_PLAYBACK],
        )


if __name__ == "__main__":
    unittest.main()
