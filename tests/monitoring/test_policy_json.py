"""Unit tests for the AdmissionPolicy JSON seam (SPR2-A7-06 deliverable 2).

``policy_to_json(policy) -> dict`` / ``policy_from_json(data) ->
AdmissionPolicy`` is the pure round-trip contract the future controlplane
policy routes (and the PolicySnapshotStore) serialize through.  Pinned:
round-trip on LIVE ``monitoring.policy.AdmissionPolicy`` instances in both
directions, the exact key set, strict fail-closed parsing (unknown/missing
keys, wrong types, wrong format version) and that every policy invariant
(including the §9.4 evidence gate) still applies on the way in.
"""

from __future__ import annotations

import dataclasses
import json
import unittest

from monitoring import (
    POLICY_JSON_FORMAT,
    POLICY_JSON_FORMAT_VERSION,
    AdmissionPolicy,
    AdmissionPolicyError,
    DEFAULT_ADMISSION_POLICY,
    FailClosedAction,
    WorkloadClass,
    WorkloadPriorityPolicy,
    policy_from_json,
    policy_to_json,
)


def _custom_policy():
    reordered = list(WorkloadClass)
    reordered[2], reordered[3] = reordered[3], reordered[2]
    return AdmissionPolicy(
        cpu_percent_warning=70,          # int on purpose: normalized to float
        cpu_percent_reject=85.5,
        cpu_trend_rising_escalates_warning=False,
        memory_percent_warning=60.0,
        memory_percent_reject=80.0,
        network_reserve_kbps=2500.0,
        unknown_inputs_action=FailClosedAction.TEMPORARILY_REJECT,
        workload_priority=WorkloadPriorityPolicy(order=tuple(reordered)),
    )


class RoundTripTests(unittest.TestCase):
    def test_default_policy_round_trips(self):
        data = policy_to_json(DEFAULT_ADMISSION_POLICY)
        self.assertEqual(policy_from_json(data), DEFAULT_ADMISSION_POLICY)

    def test_custom_policy_round_trips_both_directions(self):
        policy = _custom_policy()
        data = policy_to_json(policy)
        restored = policy_from_json(data)
        self.assertIsInstance(restored, AdmissionPolicy)
        self.assertEqual(restored, policy)
        # JSON -> policy -> JSON is the identity on the document too
        self.assertEqual(policy_to_json(restored), data)

    def test_round_trip_survives_real_json_text(self):
        policy = _custom_policy()
        text = json.dumps(policy_to_json(policy))
        self.assertEqual(policy_from_json(json.loads(text)), policy)

    def test_uncapped_benchmark_attested_policy_round_trips(self):
        policy = AdmissionPolicy(
            requires_benchmark_evidence=False,
            max_concurrent_direct_play_streams=3,
            max_total_streams=3,
        )
        self.assertEqual(policy_from_json(policy_to_json(policy)), policy)

    def test_document_shape_is_json_native_and_exact(self):
        data = policy_to_json(DEFAULT_ADMISSION_POLICY)
        self.assertEqual(data["format"], POLICY_JSON_FORMAT)
        self.assertEqual(data["format_version"], POLICY_JSON_FORMAT_VERSION)
        expected = {"format", "format_version"} | {
            field.name for field in dataclasses.fields(AdmissionPolicy)
        }
        self.assertEqual(set(data), expected)
        self.assertEqual(data["unknown_inputs_action"], "allow_with_warning")
        self.assertEqual(data["workload_priority"],
                         [member.value for member in WorkloadClass])
        self.assertIsNone(data["network_reserve_kbps"])
        self.assertIsInstance(data["cpu_percent_warning"], float)
        self.assertIsInstance(data["max_total_streams"], int)
        # json-native: dumps without a default= hook
        json.dumps(data)

    def test_numbers_are_normalized_so_equal_policies_serialize_equal(self):
        a = policy_to_json(AdmissionPolicy(cpu_percent_warning=70))
        b = policy_to_json(AdmissionPolicy(cpu_percent_warning=70.0))
        self.assertEqual(json.dumps(a, sort_keys=True), json.dumps(b, sort_keys=True))

    def test_to_json_refuses_non_policies(self):
        for bad in (None, {}, "policy", DEFAULT_ADMISSION_POLICY.workload_priority):
            with self.subTest(bad=bad):
                with self.assertRaises(TypeError):
                    policy_to_json(bad)


class StrictParsingTests(unittest.TestCase):
    def setUp(self):
        self.data = policy_to_json(DEFAULT_ADMISSION_POLICY)

    def _mutated(self, **changes):
        data = dict(self.data)
        data.update(changes)
        return data

    def test_non_mapping_documents_are_refused(self):
        for bad in (None, [], "{}", 7):
            with self.subTest(bad=bad):
                with self.assertRaises(AdmissionPolicyError):
                    policy_from_json(bad)

    def test_unknown_keys_are_refused(self):
        with self.assertRaises(AdmissionPolicyError):
            policy_from_json(self._mutated(max_streams_override=9))

    def test_missing_keys_are_refused_never_defaulted(self):
        for key in list(self.data):
            with self.subTest(key=key):
                data = dict(self.data)
                del data[key]
                with self.assertRaises(AdmissionPolicyError):
                    policy_from_json(data)

    def test_wrong_format_or_version_is_refused(self):
        for changes in ({"format": "something-else"}, {"format_version": 2},
                        {"format_version": "1"}, {"format_version": True}):
            with self.subTest(changes=changes):
                with self.assertRaises(AdmissionPolicyError):
                    policy_from_json(self._mutated(**changes))

    def test_wrong_types_are_refused(self):
        cases = (
            {"max_total_streams": 2.0},
            {"max_total_streams": True},
            {"cpu_percent_warning": "80"},
            {"cpu_percent_warning": False},
            {"requires_benchmark_evidence": 1},
            {"cpu_trend_rising_escalates_warning": "yes"},
            {"unknown_inputs_action": "terminate_existing"},
            {"unknown_inputs_action": None},
            {"workload_priority": "host_storage_safety"},
            {"workload_priority": ["not_a_class"]},
            {"network_reserve_kbps": "fast"},
        )
        for changes in cases:
            with self.subTest(changes=changes):
                with self.assertRaises((AdmissionPolicyError, TypeError)):
                    policy_from_json(self._mutated(**changes))

    def test_huge_numbers_raise_the_contract_error_not_overflow(self):
        """SPR2-A8-21 F-4: a 400-digit integer must not escape as
        OverflowError — it is a refused document (AdmissionPolicyError)."""
        huge = 10 ** 400
        for name in ("cpu_percent_warning", "network_reserve_kbps",
                     "disk_queue_depth_reject"):
            with self.subTest(field=name):
                with self.assertRaises(AdmissionPolicyError):
                    policy_from_json(self._mutated(**{name: huge}))

    def test_policy_invariants_still_apply_on_the_way_in(self):
        """The §9.4 evidence gate and threshold ordering are enforced by the
        AdmissionPolicy constructor — a JSON document can never smuggle a
        third stream past them."""
        cases = (
            {"max_concurrent_direct_play_streams": 3, "max_total_streams": 3},
            {"cpu_percent_warning": 95.0},
            {"network_reserve_kbps": 0.0},
            {"workload_priority": [m.value for m in WorkloadClass][:-1]},
        )
        for changes in cases:
            with self.subTest(changes=changes):
                with self.assertRaises(AdmissionPolicyError):
                    policy_from_json(self._mutated(**changes))

    def test_parsing_does_not_mutate_the_input(self):
        before = json.dumps(self.data, sort_keys=True)
        policy_from_json(self.data)
        self.assertEqual(json.dumps(self.data, sort_keys=True), before)


if __name__ == "__main__":
    unittest.main()
