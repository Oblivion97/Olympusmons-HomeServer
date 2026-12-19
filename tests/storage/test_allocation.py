"""Unit tests for the logical allocation model (ARCHITECTURE §7.3).

Invariant under test: sum(Media, Backup budgets) ≤ usable capacity − reserve,
i.e. sum(budgets) + reserve ≤ capacity.  Pure integer math, fail closed.
"""

from __future__ import annotations

import unittest

from storage.allocation import (
    AllocationSummary,
    CapacityViolation,
    DOMAIN_BACKUP,
    DOMAIN_MEDIA,
    build_summary,
    compute_unallocated,
    validate_allocation,
)


class ValidateAllocationTests(unittest.TestCase):
    def test_within_capacity(self):
        validate_allocation(1000, 100, {DOMAIN_MEDIA: 400, DOMAIN_BACKUP: 500})
        # 400 + 500 = 900 <= 1000 - 100 = 900 (exactly at the boundary)

    def test_violation_refused(self):
        with self.assertRaises(CapacityViolation):
            validate_allocation(1000, 100, {DOMAIN_MEDIA: 401, DOMAIN_BACKUP: 500})

    def test_unknown_capacity_refuses_everything(self):
        with self.assertRaises(CapacityViolation):
            validate_allocation(None, 0, {DOMAIN_MEDIA: 0})

    def test_invalid_capacity_values(self):
        for bad in (0, -1, 1.5, "1000", True):
            with self.assertRaises((ValueError, CapacityViolation)):
                validate_allocation(bad, 0, {})

    def test_invalid_reserve_values(self):
        for bad in (-1, 1.5, "0", True):
            with self.assertRaises(ValueError):
                validate_allocation(1000, bad, {})

    def test_invalid_budget_values(self):
        with self.assertRaises(ValueError):
            validate_allocation(1000, 0, {DOMAIN_MEDIA: -1})
        with self.assertRaises(ValueError):
            validate_allocation(1000, 0, {"photos": 10})  # unknown domain
        with self.assertRaises(ValueError):
            validate_allocation(1000, 0, {DOMAIN_MEDIA: 10.5})
        with self.assertRaises(ValueError):
            validate_allocation(1000, 0, {DOMAIN_BACKUP: True})

    def test_budget_exactly_equal_to_usable_is_allowed(self):
        validate_allocation(1000, 100, {DOMAIN_MEDIA: 900})  # 900 == 1000 − 100

    def test_empty_budgets_always_valid(self):
        validate_allocation(1000, 100, {})


class ComputeUnallocatedTests(unittest.TestCase):
    def test_simple_arithmetic(self):
        self.assertEqual(
            compute_unallocated(1000, 100, {DOMAIN_MEDIA: 500, DOMAIN_BACKUP: 300}),
            100,
        )

    def test_unallocated_can_be_zero(self):
        self.assertEqual(
            compute_unallocated(1000, 100, {DOMAIN_MEDIA: 900}), 0
        )

    def test_violation_propagates(self):
        with self.assertRaises(CapacityViolation):
            compute_unallocated(100, 0, {DOMAIN_MEDIA: 101})


class BuildSummaryTests(unittest.TestCase):
    def test_summary_fields(self):
        summary = build_summary(1000, 100, {DOMAIN_MEDIA: 500, DOMAIN_BACKUP: 300})
        self.assertIsInstance(summary, AllocationSummary)
        self.assertEqual(summary.capacity_bytes, 1000)
        self.assertEqual(summary.reserved_bytes, 100)
        self.assertEqual(summary.media_budget, 500)
        self.assertEqual(summary.backup_budget, 300)
        self.assertEqual(summary.total_budget, 800)
        self.assertEqual(summary.usable_bytes, 900)
        self.assertEqual(summary.unallocated_bytes, 100)

    def test_budget_for_accessor(self):
        summary = build_summary(1000, 0, {DOMAIN_MEDIA: 100})
        self.assertEqual(summary.budget_for(DOMAIN_MEDIA), 100)
        self.assertEqual(summary.budget_for(DOMAIN_BACKUP), 0)
        with self.assertRaises(ValueError):
            summary.budget_for("photos")

    def test_summary_is_frozen(self):
        summary = build_summary(1000, 0, {})
        with self.assertRaises(AttributeError):
            summary.media_budget = 5  # type: ignore[misc]

    def test_summary_refuses_violating_input(self):
        with self.assertRaises(CapacityViolation):
            build_summary(100, 0, {DOMAIN_MEDIA: 200})


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
