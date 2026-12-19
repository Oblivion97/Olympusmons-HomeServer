"""Unit tests for the measurement input wrappers (monitoring.readings).

The Reading wrapper is the fail-closed backbone: ok / degraded / unknown
statuses, value normalization and the invariant that an unknown reading
never carries a value.
"""

from __future__ import annotations

import unittest

from monitoring import MetricStatus, Reading, Trend


class ReadingConstructionTests(unittest.TestCase):
    def test_ok_reading_keeps_value(self):
        reading = Reading.ok(35.5)
        self.assertIs(reading.status, MetricStatus.OK)
        self.assertEqual(reading.value, 35.5)

    def test_ok_reading_normalizes_int_to_float(self):
        self.assertEqual(Reading.ok(2).value, 2.0)

    def test_ok_reading_normalizes_true_to_one(self):
        reading = Reading.ok(True)
        self.assertIs(reading.status, MetricStatus.OK)
        self.assertEqual(reading.value, 1.0)

    def test_ok_reading_normalizes_false_to_zero(self):
        reading = Reading.ok(False)
        self.assertEqual(reading.value, 0.0)

    def test_degraded_reading_keeps_value_and_flags_degraded(self):
        reading = Reading.degraded(41.0)
        self.assertIs(reading.status, MetricStatus.DEGRADED)
        self.assertEqual(reading.value, 41.0)

    def test_unknown_reading_has_no_value(self):
        reading = Reading.unknown()
        self.assertIs(reading.status, MetricStatus.UNKNOWN)
        self.assertIsNone(reading.value)

    def test_unknown_reading_must_not_carry_a_value(self):
        with self.assertRaises(ValueError):
            Reading(status=MetricStatus.UNKNOWN, value=10.0)

    def test_ok_reading_requires_a_value(self):
        with self.assertRaises(ValueError):
            Reading(status=MetricStatus.OK, value=None)

    def test_degraded_reading_requires_a_value(self):
        with self.assertRaises(ValueError):
            Reading(status=MetricStatus.DEGRADED, value=None)

    def test_value_must_be_numeric_or_bool(self):
        with self.assertRaises(TypeError):
            Reading.ok("35")  # type: ignore[arg-type]

    def test_value_must_be_finite(self):
        with self.assertRaises(ValueError):
            Reading.ok(float("nan"))
        with self.assertRaises(ValueError):
            Reading.ok(float("inf"))
        with self.assertRaises(ValueError):
            Reading.ok(float("-inf"))

    def test_status_must_be_a_metric_status(self):
        with self.assertRaises(TypeError):
            Reading(status="ok", value=1.0)  # type: ignore[arg-type]

    def test_is_known_distinguishes_absent_from_present(self):
        self.assertFalse(Reading.unknown().is_known())
        self.assertTrue(Reading.ok(1.0).is_known())
        self.assertTrue(Reading.degraded(1.0).is_known())


class TrendTests(unittest.TestCase):
    def test_trend_members(self):
        self.assertEqual(
            {member.value for member in Trend},
            {"falling", "stable", "rising", "unknown"},
        )


if __name__ == "__main__":
    unittest.main()
