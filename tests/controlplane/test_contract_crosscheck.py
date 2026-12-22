"""Contract crosscheck (SPR2-A0-01): API shapes vs the live Python contracts.

Server-side version of the admin-UI drift-pinning philosophy (ADR-0003 §5;
review SPR1-A8-02 INFO-2 recommendation): every mirrored vocabulary, field
set and behavior matrix is compared against the actual published packages —
``storage``, ``monitoring``, ``identity`` — so contract drift fails the build.
"""

from __future__ import annotations

import dataclasses
import json
import unittest

from controlplane import models

from monitoring import Audience, DEFAULT_ALERT_RULES, REDACTED_PLACEHOLDER, evaluate_admission
from monitoring.alerts import AlertSeverity, NotificationState, NotificationStore
from monitoring.decision import AdmissionOutcome, PROTECTION_ACTION_ORDER, Decision, Reason
from monitoring.policy import (
    CONSERVATIVE_MAX_DIRECT_PLAY_STREAMS,
    CONSERVATIVE_MAX_TOTAL_STREAMS,
    CONSERVATIVE_MAX_TRANSCODE_STREAMS,
    DEFAULT_ADMISSION_POLICY,
    DEFAULT_WORKLOAD_PRIORITY_ORDER,
    WorkloadClass,
)
from monitoring.readings import MetricStatus, Reading, Trend
from monitoring.snapshot import ActiveStream, BackgroundWorkload, ResourceSnapshot

from identity.authorize import is_allowed
from identity.model import (
    BACKUP_CAPABILITIES,
    CAPABILITY_CELLS,
    CROSS_USER_BACKUP_CAPABILITIES,
    CROSS_USER_GRANT_RULE,
    Domain,
    MEDIA_CAPABILITIES,
    Role,
    ROLE_CAPABILITIES,
    ROLE_DISPLAY_NAMES,
)

from storage.allocation import AllocationSummary
from storage.dependencies import DEPENDENCY_CATEGORIES, DEPENDENCY_STATUSES, DependencyRecord
from storage.inventory import (
    FILE_CATEGORIES,
    FileRecord,
    LocateKind,
    ScanEntry,
    ScanVerdictKind,
    VolumeClaim,
    VolumeExpectation,
)
from storage.registry import TRANSITIONS, VOLUME_STATES, VolumeRecord
from storage.thresholds import ThresholdBehaviors, ThresholdLevel, UsageSnapshot, evaluate_thresholds

# The nine published contract exception classes the error-code vocabulary
# mirrors (admin-ui/api/CONTRACT.md §3).
from storage.allocation import CapacityViolation
from storage.registry import IllegalTransition, SchemaError, UnknownVolume, ValidationError
from monitoring.snapshot import SnapshotError
from monitoring.policy import AdmissionPolicyError
from backup.policy import PolicyError, PruningNotAllowed

from _fixtures import build_world, clear_env

#: monitoring/README.md "Reason-code vocabulary (stable)" — transcribed here
#: so the API's vocabulary cannot drift from the documented one either.
README_REASON_CODES = (
    "within_envelope",
    "policy_defaults_require_benchmark_evidence",
    "stream_cap_reached",
    "total_stream_cap_reached",
    "transcode_not_permitted_by_policy",
    "transcode_cap_reached",
    "transcode_4k_not_planned",
    "software_transcode_discouraged",
    "direct_play_4k_conditional",
    "cpu_load_high",
    "cpu_load_critical",
    "cpu_trend_rising",
    "memory_pressure_high",
    "memory_pressure_critical",
    "temperature_high",
    "temperature_critical",
    "thermal_throttling_active",
    "network_bandwidth_insufficient",
    "network_reserve_below_floor",
    "disk_read_latency_high",
    "disk_read_latency_critical",
    "disk_queue_depth_high",
    "disk_queue_depth_critical",
    "metric_unknown",
    "metric_degraded",
    "snapshot_inconsistent_direct_play",
    "active_streams_reported",
    "background_workload_active",
    "backup_throttling_forbidden_by_policy",
    "sustained_pressure_reported",
)


class VolumeContractCrosscheck(unittest.TestCase):
    def test_volume_states_mirror_the_registry(self):
        self.assertEqual(models.VOLUME_STATES, tuple(VOLUME_STATES))

    def test_transitions_mirror_the_registry(self):
        expected = tuple(
            {"from_state": state, "action": action, "to_state": target}
            for (state, action), target in sorted(TRANSITIONS.items())
        )
        self.assertEqual(len(expected), 9)
        # Compare unordered: models preserves the state-machine order of the
        # README; TRANSITIONS is a dict (sorted() here is deterministic only).
        self.assertEqual(
            sorted(models.VOLUME_TRANSITIONS, key=lambda t: (t["from_state"], t["action"])),
            sorted(expected, key=lambda t: (t["from_state"], t["action"])),
        )

    def test_volume_record_fields_mirror_the_dataclass(self):
        self.assertEqual(
            list(models.VolumeRecordModel.model_fields),
            [f.name for f in dataclasses.fields(VolumeRecord)],
        )

    def test_allocation_summary_fields_mirror_the_dataclass(self):
        self.assertEqual(
            list(models.AllocationSummaryModel.model_fields),
            [f.name for f in dataclasses.fields(AllocationSummary)],
        )

    def test_live_volumes_endpoint_states_are_contract_states(self):
        clear_env()
        world = build_world()
        self.addCleanup(world.close)
        response = world.client.get("/api/v1/volumes")
        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertEqual(payload["count"], 6)
        for volume in payload["volumes"]:
            self.assertIn(volume["state"], VOLUME_STATES)
            models.VolumeRecordModel.model_validate(volume)


class ThresholdContractCrosscheck(unittest.TestCase):
    """The API's response carries ``thresholds: null`` in this task, but the
    mirrored threshold vocabulary is pinned here for the later telemetry task
    (storage/README.md §7 "Contract for Phase 5")."""

    def test_threshold_levels_mirror_the_engine(self):
        self.assertEqual(models.THRESHOLD_LEVELS, tuple(level.value for level in ThresholdLevel))

    def test_behavior_fields_mirror_as_dict(self):
        self.assertEqual(
            set(models.THRESHOLD_BEHAVIOR_FIELDS),
            set(ThresholdBehaviors().as_dict()),
        )

    def test_behavior_matrix_via_the_public_engine(self):
        capacity = 1_000_000_000_000
        for percent, level in ((50, "ok"), (70, "notice"), (80, "warning"),
                               (85, "critical"), (90, "protection"), (95, "emergency")):
            decision = evaluate_thresholds(UsageSnapshot(
                used_bytes=int(capacity * percent / 100),
                capacity_bytes=capacity,
                used_inodes=10_000,
                total_inodes=1_000_000,
                read_only=False,
            ))
            self.assertEqual(decision.level.value, level, f"byte usage {percent}%")
            behaviors = decision.behaviors.as_dict()
            self.assertEqual(set(behaviors), set(models.THRESHOLD_BEHAVIOR_FIELDS))
            self.assertTrue(behaviors["allow_existing_streams"],
                            "allow_existing_streams is always true (storage/README.md §6)")


class DependencyContractCrosscheck(unittest.TestCase):
    def test_categories_and_statuses_mirror_the_registry(self):
        self.assertEqual(models.DEPENDENCY_CATEGORIES, tuple(DEPENDENCY_CATEGORIES))
        self.assertEqual(models.DEPENDENCY_STATUSES, tuple(DEPENDENCY_STATUSES))

    def test_record_model_fields_mirror_to_dict(self):
        record = DependencyRecord(
            category="active_read",
            owner="crosscheck",
            volume_key="fs:crosscheck",
            status="ok",
            last_seen="2026-12-20T00:00:00+00:00",
            resolution_action="wait_or_stop",
        )
        self.assertEqual(
            list(models.DependencyRecordModel.model_fields),
            list(record.to_dict().keys()),
        )

    def test_live_dependencies_endpoint_matches_the_package(self):
        clear_env()
        world = build_world()
        self.addCleanup(world.close)
        key = world.keys["eject_pending"]
        response = world.client.get(f"/api/v1/volumes/{key}/dependencies")
        self.assertEqual(response.status_code, 200)
        payload = response.json()
        expected = [record.to_dict() for record in world.dependencies.list_by_volume(key)]
        self.assertEqual(payload["dependencies"], expected)
        self.assertEqual(payload["count"], len(expected))


class AdmissionContractCrosscheck(unittest.TestCase):
    def test_outcomes_mirror_the_closed_enum(self):
        self.assertEqual(models.ADMISSION_OUTCOMES, tuple(o.value for o in AdmissionOutcome))
        self.assertEqual(len(AdmissionOutcome), 3)  # no terminate_existing anywhere

    def test_protection_action_order_mirrors_the_engine(self):
        self.assertEqual(
            models.PROTECTION_ACTION_ORDER,
            tuple(action.value for action in PROTECTION_ACTION_ORDER),
        )

    def test_reason_vocabulary_matches_the_documented_readme_list(self):
        self.assertEqual(models.ADMISSION_REASON_CODES, README_REASON_CODES)
        self.assertEqual(len(models.ADMISSION_REASON_CODES), 30)

    def test_workload_classes_and_priority_order_mirror_the_policy(self):
        self.assertEqual(models.WORKLOAD_CLASSES, tuple(c.value for c in WorkloadClass))
        self.assertEqual(
            models.DEFAULT_WORKLOAD_PRIORITY_ORDER,
            tuple(c.value for c in DEFAULT_WORKLOAD_PRIORITY_ORDER),
        )

    def test_metric_status_and_trend_mirror_the_readings(self):
        self.assertEqual(models.METRIC_STATUSES, tuple(s.value for s in MetricStatus))
        self.assertEqual(models.TREND_VALUES, tuple(t.value for t in Trend))

    def test_engine_runs_under_the_documented_conservative_baseline(self):
        # The evaluate endpoint always uses DEFAULT_ADMISSION_POLICY (no
        # policy store); the §9.4 baseline it enforces is pinned here.
        self.assertTrue(DEFAULT_ADMISSION_POLICY.requires_benchmark_evidence)
        self.assertEqual(
            DEFAULT_ADMISSION_POLICY.max_concurrent_direct_play_streams,
            CONSERVATIVE_MAX_DIRECT_PLAY_STREAMS,
        )
        self.assertEqual(
            DEFAULT_ADMISSION_POLICY.max_concurrent_transcode_streams,
            CONSERVATIVE_MAX_TRANSCODE_STREAMS,
        )
        self.assertEqual(
            DEFAULT_ADMISSION_POLICY.max_total_streams, CONSERVATIVE_MAX_TOTAL_STREAMS
        )

    def test_engine_emitted_reason_codes_stay_inside_the_vocabulary(self):
        readings = Reading
        snapshots = [
            ResourceSnapshot(),  # fully degraded: metric_unknown + policy defaults
            ResourceSnapshot(cpu_percent=readings.ok(85.0)),
            ResourceSnapshot(cpu_percent=readings.ok(95.0)),
            ResourceSnapshot(memory_percent=readings.ok(95.0)),
            ResourceSnapshot(cpu_percent=readings.degraded(50.0)),
            ResourceSnapshot(
                cpu_percent=readings.ok(50.0),
                temperature_c=readings.ok(82.0),
                thermal_throttling=readings.ok(True),
            ),
            ResourceSnapshot(
                cpu_percent=readings.ok(50.0),
                active_streams=(
                    ActiveStream(bitrate_kbps=4_000.0, is_direct_play=True),
                    ActiveStream(bitrate_kbps=4_000.0, is_direct_play=True),
                    ActiveStream(bitrate_kbps=4_000.0, is_direct_play=True),
                ),
                requested_bitrate_kbps=4_000.0,
            ),
            ResourceSnapshot(cpu_percent=readings.ok(50.0), requires_transcode=True),
            ResourceSnapshot(
                cpu_percent=readings.ok(50.0),
                requested_bitrate_kbps=20_000.0,
                network_available_kbps=readings.ok(5_000.0),
                lower_bitrate_available=True,
            ),
            ResourceSnapshot(
                cpu_percent=readings.ok(50.0),
                background_workloads=(BackgroundWorkload(kind=WorkloadClass.NORMAL_BACKUP),),
            ),
            ResourceSnapshot(
                cpu_percent=readings.ok(50.0),
                requires_transcode=False,
                direct_play_possible=False,
            ),
            ResourceSnapshot(cpu_percent=readings.ok(50.0), pressure_sustained=True),
        ]
        for snapshot in snapshots:
            decision = evaluate_admission(snapshot)
            self.assertTrue(decision.reasons)
            for code in decision.reason_codes:
                self.assertIn(
                    code, models.ADMISSION_REASON_CODES,
                    f"engine emitted {code!r} outside the pinned vocabulary",
                )
        bare = evaluate_admission(ResourceSnapshot())
        self.assertTrue(bare.has_reason("metric_unknown"))
        self.assertTrue(bare.has_reason("policy_defaults_require_benchmark_evidence"))

    def test_live_evaluate_response_matches_the_contract(self):
        clear_env()
        world = build_world()
        self.addCleanup(world.close)
        request_payload = {
            "snapshot": {
                "cpu_percent": {"status": "ok", "value": 62.0},
                "cpu_load_trend": "rising",
                "memory_percent": {"status": "ok", "value": 58.0},
                "active_streams": [
                    {"bitrate_kbps": 8000.0, "is_direct_play": True, "label": "living-room"}
                ],
                "requested_bitrate_kbps": 12000.0,
                "requires_transcode": False,
                "direct_play_possible": True,
                "lower_bitrate_available": True,
                "media_is_4k": False,
            }
        }
        response = world.client.post("/api/v1/admission/evaluate", json=request_payload)
        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertIn(payload["decision"]["outcome"], models.ADMISSION_OUTCOMES)
        self.assertTrue(payload["decision"]["reasons"])
        for reason in payload["decision"]["reasons"]:
            self.assertIn(reason["code"], models.ADMISSION_REASON_CODES)
        # The echo is the NORMALIZED snapshot (defaults filled, values as
        # floats) — compare against the model-normalized request.
        expected_snapshot = models.ResourceSnapshotModel.model_validate(
            request_payload["snapshot"]
        ).model_dump()
        self.assertEqual(payload["snapshot"], expected_snapshot)
        self.assertEqual(payload["policy_profile"], "default_conservative_9_4")


class IdentityContractCrosscheck(unittest.TestCase):
    """The endpoints serve identity.model directly; compare live responses
    against the package constants (the §6 cell-by-cell transcription)."""

    @classmethod
    def setUpClass(cls):
        clear_env()
        cls.world = build_world()
        cls.roles_payload = cls.world.client.get("/api/v1/identity/roles").json()
        cls.caps_payload = cls.world.client.get("/api/v1/identity/capabilities").json()

    @classmethod
    def tearDownClass(cls):
        cls.world.close()

    def test_six_roles_with_display_names_and_capability_sets(self):
        roles = {role["role_id"]: role for role in self.roles_payload["roles"]}
        self.assertEqual(set(roles), {role.value for role in Role})
        for role in Role:
            served = roles[role.value]
            self.assertEqual(served["display_name"], ROLE_DISPLAY_NAMES[role])
            self.assertEqual(
                served["media_capabilities"],
                sorted(ROLE_CAPABILITIES[Domain.MEDIA][role]),
            )
            self.assertEqual(
                served["backup_capabilities"],
                sorted(ROLE_CAPABILITIES[Domain.BACKUP][role]),
            )

    def test_cross_user_capabilities_and_grant_rule_served_verbatim(self):
        self.assertEqual(
            self.roles_payload["cross_user_grant_capabilities"],
            sorted(CROSS_USER_BACKUP_CAPABILITIES),
        )
        self.assertEqual(self.roles_payload["grant_rule"], CROSS_USER_GRANT_RULE)

    def test_capability_lists_match_the_package(self):
        self.assertEqual(self.caps_payload["media_capabilities"], sorted(MEDIA_CAPABILITIES))
        self.assertEqual(self.caps_payload["backup_capabilities"], sorted(BACKUP_CAPABILITIES))
        self.assertEqual(
            self.caps_payload["cross_user_grant_capabilities"],
            sorted(CROSS_USER_BACKUP_CAPABILITIES),
        )

    def test_capability_cells_transcribed_cell_by_cell(self):
        cells = self.caps_payload["cells"]
        self.assertEqual(len(cells), len(CAPABILITY_CELLS))
        for served, cell in zip(cells, CAPABILITY_CELLS):
            expected = {
                "domain": cell.domain.value,
                "row": cell.row,
                "column": cell.column,
                "cell": cell.cell,
                "capability": cell.capability,
                "granted_roles": sorted(role.value for role in cell.granted_roles),
                "requires_explicit_grant": cell.requires_explicit_grant,
                "note": cell.note,
            }
            self.assertEqual(served, expected, f"cell mismatch at row {cell.row!r}")

    def test_role_evaluation_agrees_with_the_served_sets(self):
        # Serve-time and evaluate-time must agree (identity.authorize vs the
        # ROLE_CAPABILITIES transcription) for every role × capability.
        roles = {role["role_id"]: role for role in self.roles_payload["roles"]}
        for role in Role:
            for domain, field_name in ((Domain.MEDIA, "media_capabilities"),
                                       (Domain.BACKUP, "backup_capabilities")):
                for capability in roles[role.value][field_name]:
                    self.assertTrue(
                        is_allowed([role], domain, capability),
                        f"{role.value}/{domain.value}/{capability} evaluates deny",
                    )


class NotificationContractCrosscheck(unittest.TestCase):
    """SPR2-A0-05: the notification surface vs the monitoring store contract.

    Crosschecks the mirrored vocabularies against the LIVE enums, the served
    field set against the R7-1 serialization rule (rendered-not-raw), and the
    live responses against ``NotificationRecord.render(Audience.GENERAL)``.
    """

    @classmethod
    def setUpClass(cls):
        clear_env()
        cls.world = build_world(with_notifications=True)
        cls.payload = cls.world.client.get("/api/v1/notifications").json()

    @classmethod
    def tearDownClass(cls):
        cls.world.close()

    def test_severities_and_states_mirror_the_live_enums(self):
        self.assertEqual(
            models.NOTIFICATION_SEVERITIES, tuple(s.value for s in AlertSeverity)
        )
        self.assertEqual(
            models.NOTIFICATION_STATES, tuple(s.value for s in NotificationState)
        )
        self.assertEqual(len(AlertSeverity), 3)
        self.assertEqual(len(NotificationState), 3)

    def test_rule_matrix_sources_match_the_documented_set(self):
        # The API does not gate the source filter on this set (the store's
        # source filter is an equality filter on any non-empty string); the
        # constant exists so the UI knows the known source vocabulary.
        self.assertEqual(
            models.NOTIFICATION_RULE_SOURCES,
            tuple(sorted({rule.source for rule in DEFAULT_ALERT_RULES})),
        )

    def test_served_field_set_is_the_r7_1_general_audience_subset(self):
        # R7-1 (review SPR2-A8-08): non-admin responses carry the RENDERED
        # message, never the raw to_dict() params. The API therefore serves
        # exactly this subset + message — template/params are ABSENT.
        served = set(models.NotificationModel.model_fields)
        self.assertEqual(
            served,
            {"id", "severity", "source", "code", "state", "count",
             "created_at", "updated_at", "ack_by", "ack_at", "message"},
        )
        self.assertNotIn("template", served)
        self.assertNotIn("params", served)

    def test_redaction_placeholder_is_the_package_constant(self):
        self.assertEqual(REDACTED_PLACEHOLDER, "[redacted]")

    def test_live_messages_match_the_package_general_rendering(self):
        # Every served message equals the package's own GENERAL rendering of
        # the same record — the API renders through the package, it never
        # re-implements redaction.
        records = {record.id: record for record in self.world.store.list()}
        for item in self.payload["notifications"]:
            record = records[item["id"]]
            self.assertEqual(item["message"], record.render(Audience.GENERAL))
            self.assertIn(item["state"], models.NOTIFICATION_STATES)
            self.assertIn(item["severity"], models.NOTIFICATION_SEVERITIES)
            models.NotificationModel.model_validate(item)

    def test_sensitive_params_survive_nothing_raw_in_the_response(self):
        # The fixture records carry sensitive params (folder, download path).
        # Neither the raw values nor a params/template key may appear in the
        # response body at all.
        raw = json.dumps(self.payload)
        self.assertNotIn("family-photos", raw)
        self.assertNotIn("alice-private", raw)
        for item in self.payload["notifications"]:
            self.assertNotIn("params", item)
            self.assertNotIn("template", item)
        redacted_items = [item for item in self.payload["notifications"]
                          if item["code"] in ("backup_stale", "download_paused")]
        self.assertTrue(redacted_items)
        for item in redacted_items:
            self.assertIn("[redacted]", item["message"])

    def test_error_codes_vocabulary_carries_the_new_codes(self):
        self.assertIn("mutations_disabled", models.API_ERROR_CODES)
        self.assertIn("unknown_notification", models.API_ERROR_CODES)

    def test_store_open_contract_constants_are_the_published_ones(self):
        # The API constructs the store with the package defaults documented
        # in monitoring/README.md §12 (schema v1, default authorized actor).
        self.assertEqual(NotificationStore.SCHEMA_VERSION, 1)


class InventoryContractCrosscheck(unittest.TestCase):
    """SPR2-A0-06: the explorer surface vs the live storage.inventory
    contract (storage/README.md §11 — FileInventory/LocateResult)."""

    def test_file_categories_mirror_the_model(self):
        self.assertEqual(models.FILE_CATEGORIES, tuple(FILE_CATEGORIES))
        self.assertEqual(len(models.FILE_CATEGORIES), 3)

    def test_locate_kinds_mirror_the_model_enum(self):
        self.assertEqual(
            models.LOCATE_KINDS, tuple(kind.value for kind in LocateKind)
        )
        self.assertEqual(len(LocateKind), 4)

    def test_scan_verdict_kinds_mirror_the_model_enum(self):
        self.assertEqual(
            models.SCAN_VERDICT_KINDS,
            tuple(kind.value for kind in ScanVerdictKind),
        )
        self.assertEqual(len(ScanVerdictKind), 4)

    def test_file_record_model_fields_mirror_to_dict(self):
        record = FileRecord(
            volume_key="fs:crosscheck",
            fs_uuid_seen_at_scan="aaaa-bbbb",
            path="/srv/media/crosscheck.mkv",
            size_bytes=1,
            mtime="2026-12-20T00:00:00+00:00",
            category="media",
            owner="crosscheck",
            last_verified="2026-12-20T00:00:00+00:00",
        )
        self.assertEqual(
            list(models.FileRecordModel.model_fields),
            list(record.to_dict().keys()),
        )

    def test_locate_result_model_fields_mirror_to_dict(self):
        # LocateResult is produced by the inventory; a not_found result (no
        # DB access needed) carries the full public shape.
        from storage.inventory import LocateKind, LocateResult

        result = LocateResult(
            kind=LocateKind.NOT_FOUND,
            path="/srv/media/missing.mkv",
            reason="no_inventory_row_for_path",
        )
        self.assertEqual(
            list(models.LocateResultModel.model_fields),
            list(result.to_dict().keys()) + ["volume"],
            "the API adds exactly the registry-resolved `volume` enrichment",
        )

    def test_volume_expectation_contenders_shapes(self):
        expectation = VolumeExpectation(volume_key="fs:x", fs_uuid="aaaa-bbbb")
        self.assertEqual(expectation.to_dict(), {"volume_key": "fs:x", "fs_uuid": "aaaa-bbbb"})
        claim = VolumeClaim(volume_key="fs:x", fs_uuid_seen_at_scan="aaaa-bbbb")
        self.assertEqual(
            list(models.VolumeClaimModel.model_fields),
            list(claim.to_dict().keys()),
        )

    def test_scan_entry_model_fields_mirror_the_dataclass(self):
        entry = ScanEntry(
            path="/srv/media/x.mkv",
            size_bytes=1,
            mtime="2026-12-20T00:00:00+00:00",
            category="media",
            owner="x",
        )
        self.assertEqual(
            list(models.ScanEntryModel.model_fields),
            list(entry.to_dict().keys()),
        )

    def test_served_locate_result_matches_the_package_to_dict(self):
        # The API mirrors LocateResult.to_dict() plus the registry-resolved
        # `volume` display info; against the fixture world the served shape
        # must equal the model's own serialization.
        clear_env()
        world = build_world(with_inventory=True)
        self.addCleanup(world.close)
        from storage.inventory import VolumeExpectation

        record = world.registry.find_by_key(world.keys["registered"])
        expectation = VolumeExpectation(
            volume_key=record.volume_key, fs_uuid=record.fs_uuid
        )
        expected = world.inventory.locate(
            "/srv/media/movies/movie-a.mkv", expectation
        )
        payload = world.client.get(
            "/api/v1/explorer/search",
            params={"path": "/srv/media/movies/movie-a.mkv"},
        ).json()["result"]
        # Every LocateResult.to_dict() key is served; `volume` is the
        # API-only registry enrichment.
        served_locate_keys = {
            k for k in payload if k != "volume"
        }
        self.assertEqual(served_locate_keys, set(expected.to_dict().keys()))
        self.assertEqual(payload["record"], expected.record.to_dict())
        self.assertEqual(
            payload["contenders"],
            [claim.to_dict() for claim in expected.contenders],
        )
        self.assertEqual(payload["kind"], expected.kind.value)
        self.assertEqual(payload["reason"], expected.reason)

    def test_error_codes_vocabulary_carries_the_ingest_code(self):
        self.assertIn("ingest_disabled", models.API_ERROR_CODES)
        self.assertIn("unknown_file", models.API_ERROR_CODES)


class ErrorContractCrosscheck(unittest.TestCase):
    def test_all_nine_published_exception_classes_exist(self):
        # Import-time proof that the CONTRACT.md §3 mirror table is real.
        for exception_class in (
            CapacityViolation, IllegalTransition, ValidationError, SchemaError,
            UnknownVolume, SnapshotError, AdmissionPolicyError, PolicyError,
            PruningNotAllowed,
        ):
            self.assertTrue(issubclass(exception_class, Exception))

    def test_transport_code_map_stays_inside_the_vocabulary(self):
        from controlplane.app import _HTTP_CODE_MAP

        for code, _override in _HTTP_CODE_MAP.values():
            self.assertIn(code, models.API_ERROR_CODES)


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
