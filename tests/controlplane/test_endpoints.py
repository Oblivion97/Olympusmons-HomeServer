"""Endpoint behavior tests (SPR2-A0-01, extended by SPR2-A0-05): TestClient +
fixture DBs.

Covers every endpoint of the inventory: health, volumes, volume detail,
dependencies, eject preview (scan+classify WITHOUT state change), merged
audit, pure admission evaluation, identity roles/capabilities, the
notification list (audience rule) and the gated ack/resolve mutations —
plus the structured error envelope on transport failures.
"""

from __future__ import annotations

import unittest

from controlplane import models
from monitoring import AlertSeverity, Audience, NotificationState

from _fixtures import build_world, clear_env


class HealthEndpointTests(unittest.TestCase):
    def setUp(self):
        clear_env()
        self.world = build_world()
        self.addCleanup(self.world.close)

    def test_health_ok_shape(self):
        response = self.world.client.get("/api/v1/health")
        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertEqual(payload["status"], "ok")
        self.assertTrue(payload["read_only"])
        self.assertEqual(payload["checks"], {"volume_registry": "ok", "dependency_registry": "ok"})
        models.HealthResponse.model_validate(payload)


class VolumesEndpointTests(unittest.TestCase):
    def setUp(self):
        clear_env()
        self.world = build_world()
        self.addCleanup(self.world.close)
        self.client = self.world.client

    def test_list_all_volumes(self):
        response = self.client.get("/api/v1/volumes")
        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertEqual(payload["count"], 6)
        self.assertEqual(len(payload["volumes"]), 6)
        states = sorted(volume["state"] for volume in payload["volumes"])
        self.assertEqual(states, sorted([
            "registered", "pending", "unregistered", "unavailable",
            "eject_pending", "eject_pending",
        ]))
        self.assertIn("generated_at", payload)

    def test_list_with_state_filter(self):
        response = self.client.get("/api/v1/volumes", params={"state": "registered"})
        payload = response.json()
        self.assertEqual(payload["count"], 1)
        self.assertEqual(payload["volumes"][0]["volume_key"], self.world.keys["registered"])

    def test_list_with_unknown_state_is_structured_400(self):
        response = self.client.get("/api/v1/volumes", params={"state": "detached"})
        self.assertEqual(response.status_code, 400)
        body = response.json()
        self.assertEqual(body["error"]["code"], "validation_error")
        self.assertNotIn("Traceback", response.text)

    def test_volume_detail_with_allocation(self):
        key = self.world.keys["registered"]
        response = self.client.get(f"/api/v1/volumes/{key}")
        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertEqual(payload["volume"]["volume_key"], key)
        self.assertEqual(payload["volume"]["state"], "registered")
        expected = self.world.registry.allocation_summary(key)
        self.assertEqual(payload["allocation"], {
            "capacity_bytes": expected.capacity_bytes,
            "reserved_bytes": expected.reserved_bytes,
            "media_budget": expected.media_budget,
            "backup_budget": expected.backup_budget,
            "total_budget": expected.total_budget,
            "usable_bytes": expected.usable_bytes,
            "unallocated_bytes": expected.unallocated_bytes,
        })

    def test_volume_detail_unknown_capacity_is_null_not_zero(self):
        key = self.world.keys["unregistered"]
        payload = self.client.get(f"/api/v1/volumes/{key}").json()
        self.assertIsNone(payload["volume"]["capacity_bytes"])
        self.assertIsNone(payload["allocation"])  # C5: unknown → null

    def test_volume_detail_unknown_key_is_structured_404(self):
        response = self.client.get("/api/v1/volumes/fs:does-not-exist")
        self.assertEqual(response.status_code, 404)
        self.assertEqual(response.json()["error"]["code"], "unknown_volume")


class DependenciesEndpointTests(unittest.TestCase):
    def setUp(self):
        clear_env()
        self.world = build_world()
        self.addCleanup(self.world.close)
        self.client = self.world.client

    def test_dependencies_match_the_package_records(self):
        key = self.world.keys["registered"]
        response = self.client.get(f"/api/v1/volumes/{key}/dependencies")
        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertEqual(payload["volume_key"], key)
        expected = [record.to_dict() for record in self.world.dependencies.list_by_volume(key)]
        self.assertEqual(payload["dependencies"], expected)
        self.assertEqual(payload["count"], 1)

    def test_dependencies_for_unknown_volume_refused(self):
        response = self.client.get("/api/v1/volumes/fs:nope/dependencies")
        self.assertEqual(response.status_code, 404)
        self.assertEqual(response.json()["error"]["code"], "unknown_volume")


class EjectPreviewEndpointTests(unittest.TestCase):
    """Preview = scan + classify WITHOUT any state change."""

    def setUp(self):
        clear_env()
        self.world = build_world()
        self.addCleanup(self.world.close)
        self.client = self.world.client

    def _audit_count(self):
        return len(self.world.registry.events(limit=1000)) + len(
            self.world.dependencies.events(limit=1000)
        )

    def test_preview_classifies_all_fail_closed_cases(self):
        key = self.world.keys["eject_pending"]
        before_state = self.world.registry.get_state(key)
        before_audit = self._audit_count()
        response = self.client.get(f"/api/v1/volumes/{key}/eject-preview")
        self.assertEqual(response.status_code, 200)
        payload = response.json()
        # No state change, no audit write (scan/decide are read-only).
        self.assertEqual(self.world.registry.get_state(key), before_state)
        self.assertEqual(self._audit_count(), before_audit)
        self.assertTrue(payload["preview_only"])
        self.assertFalse(payload["probes_run"])
        self.assertEqual(payload["state"], "eject_pending")
        classifications = {f["classification"] for f in payload["scan"]["findings"]}
        self.assertEqual(
            classifications,
            {"resolved", "unknown", "blocker", "warn", "resolvable"},
        )
        codes = {reason["code"] for reason in payload["decision"]["reasons"]}
        self.assertEqual(
            codes,
            {"blocker_present", "resolvable_unresolved", "unknown_dependency"},
        )
        self.assertFalse(payload["decision"]["authorized"])
        self.assertEqual(
            {warning["code"] for warning in payload["decision"]["warnings"]},
            {"stale_dependency"},
        )
        self.assertEqual(payload["scan"]["probe_failures"], [])
        models.EjectPreviewResponse.model_validate(payload)

    def test_preview_clean_eject_pending_volume_would_authorize(self):
        key = self.world.keys["eject_clean"]
        payload = self.client.get(f"/api/v1/volumes/{key}/eject-preview").json()
        self.assertTrue(payload["decision"]["authorized"])
        self.assertEqual(payload["decision"]["reasons"], [])
        self.assertTrue(payload["preview_only"])
        # ...while the real eject flow stays owner-gated and untouched:
        self.assertEqual(self.world.registry.get_state(key), "eject_pending")

    def test_preview_on_registered_volume_reports_state_gate(self):
        # The pending volume B carries no dependencies, so the ONLY reason is
        # the eject-state gate (the registered volume A has a resolvable
        # dependency and would also report resolvable_unresolved).
        key = self.world.keys["pending"]
        payload = self.client.get(f"/api/v1/volumes/{key}/eject-preview").json()
        self.assertFalse(payload["decision"]["authorized"])
        codes = {reason["code"] for reason in payload["decision"]["reasons"]}
        self.assertEqual(codes, {"state_not_permitted"})

    def test_preview_unknown_volume_is_structured_404(self):
        response = self.client.get("/api/v1/volumes/fs:ghost/eject-preview")
        self.assertEqual(response.status_code, 404)
        self.assertEqual(response.json()["error"]["code"], "unknown_volume")


class AuditEndpointTests(unittest.TestCase):
    def setUp(self):
        clear_env()
        self.world = build_world()
        self.addCleanup(self.world.close)
        self.client = self.world.client

    def test_audit_merges_both_registries(self):
        payload = self.client.get("/api/v1/audit").json()
        sources = {event["source"] for event in payload["events"]}
        self.assertEqual(sources, {"volume_registry", "dependency_registry"})
        for event in payload["events"]:
            self.assertIsInstance(event["details"], dict)  # Q7: parsed JSON object
            self.assertIn("occurred_at", event)
            self.assertIn("actor", event)
            self.assertIn("event", event)

    def test_audit_volume_filter_hits_both_registries(self):
        key = self.world.keys["registered"]
        payload = self.client.get("/api/v1/audit", params={"volume_key": key}).json()
        for event in payload["events"]:
            if event["source"] == "volume_registry":
                self.assertEqual(event["volume_id"], self.world.ids["registered"])
            else:
                self.assertEqual(event["volume_key"], key)
        events_by_kind = {(e["source"], e["event"]) for e in payload["events"]}
        self.assertIn(("dependency_registry", "dependency_added"), events_by_kind)
        self.assertIn(("volume_registry", "approve"), events_by_kind)

    def test_audit_category_filter(self):
        payload = self.client.get("/api/v1/audit", params={"category": "lifecycle"}).json()
        self.assertTrue(payload["events"])
        for event in payload["events"]:
            self.assertEqual(event["category"], "lifecycle")

    def test_audit_limit_and_truncation_flag(self):
        payload = self.client.get("/api/v1/audit", params={"limit": 3}).json()
        self.assertEqual(payload["limit"], 3)
        self.assertLessEqual(payload["count"], 3)
        self.assertTrue(payload["truncated"])

    def test_audit_volume_filter_unknown_key_refused(self):
        response = self.client.get("/api/v1/audit", params={"volume_key": "fs:unknown"})
        self.assertEqual(response.status_code, 404)
        self.assertEqual(response.json()["error"]["code"], "unknown_volume")


class AdmissionEvaluateEndpointTests(unittest.TestCase):
    def setUp(self):
        clear_env()
        self.world = build_world()
        self.addCleanup(self.world.close)
        self.client = self.world.client

    def test_pure_evaluation_with_warning_snapshot(self):
        payload_body = {"snapshot": {
            "cpu_percent": {"status": "ok", "value": 62.0},
            "cpu_load_trend": "rising",
            "memory_percent": {"status": "ok", "value": 58.0},
            "temperature_c": {"status": "ok", "value": 68.0},
            "thermal_throttling": {"status": "ok", "value": 0},
            "network_available_kbps": {"status": "ok", "value": 25000.0},
            "disk_read_latency_ms": {"status": "ok", "value": 11.0},
            "disk_queue_depth": {"status": "ok", "value": 2.0},
            "active_streams": [
                {"bitrate_kbps": 8000.0, "is_direct_play": True, "label": "living-room"}
            ],
            "requested_bitrate_kbps": 12000.0,
            "requires_transcode": False,
            "direct_play_possible": True,
            "lower_bitrate_available": True,
            "media_is_4k": False,
        }}
        response = self.client.post("/api/v1/admission/evaluate", json=payload_body)
        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertIn(payload["decision"]["outcome"], models.ADMISSION_OUTCOMES)
        codes = [reason["code"] for reason in payload["decision"]["reasons"]]
        self.assertIn("cpu_trend_rising", codes)  # rising trend escalates (§9.2)
        self.assertIn("policy_defaults_require_benchmark_evidence", codes)
        expected_snapshot = models.ResourceSnapshotModel.model_validate(
            payload_body["snapshot"]
        ).model_dump()
        self.assertEqual(payload["snapshot"], expected_snapshot)
        self.assertEqual(payload["policy_profile"], "default_conservative_9_4")

    def test_rejection_is_temporary_and_retry_advisable(self):
        payload_body = {"snapshot": {
            "cpu_percent": {"status": "ok", "value": 95.0},
        }}
        payload = self.client.post("/api/v1/admission/evaluate", json=payload_body).json()
        self.assertEqual(payload["decision"]["outcome"], "temporarily_reject")
        self.assertTrue(payload["decision"]["retry_advisable"])
        actions = payload["decision"]["recommended_actions"]
        order = models.PROTECTION_ACTION_ORDER
        indices = [order.index(action) for action in actions]
        self.assertEqual(indices, sorted(indices), "§9.2 order must hold")

    def test_bare_snapshot_fails_closed_not_silent_allow(self):
        payload = self.client.post(
            "/api/v1/admission/evaluate", json={"snapshot": {}}
        ).json()
        codes = {reason["code"] for reason in payload["decision"]["reasons"]}
        self.assertIn("metric_unknown", codes)
        self.assertNotEqual(payload["decision"]["outcome"], "allow")

    def test_unknown_reading_may_not_carry_a_value(self):
        response = self.client.post("/api/v1/admission/evaluate", json={"snapshot": {
            "cpu_percent": {"status": "unknown", "value": 10.0},
        }})
        self.assertEqual(response.status_code, 422)
        self.assertEqual(response.json()["error"]["code"], "snapshot_error")

    def test_out_of_range_value_is_snapshot_error(self):
        response = self.client.post("/api/v1/admission/evaluate", json={"snapshot": {
            "cpu_percent": {"status": "ok", "value": 150.0},
        }})
        self.assertEqual(response.status_code, 422)
        self.assertEqual(response.json()["error"]["code"], "snapshot_error")

    def test_unknown_workload_class_is_snapshot_error(self):
        response = self.client.post("/api/v1/admission/evaluate", json={"snapshot": {
            "background_workloads": [{"kind": "crypto_mining", "label": "x"}],
        }})
        self.assertEqual(response.status_code, 422)
        self.assertEqual(response.json()["error"]["code"], "snapshot_error")

    def test_structural_malformations_are_bad_request(self):
        cases = [
            ({"snapshot": {"cpu_percent": "high"}}, "wrong type"),
            ({"snapshot": None}, "null snapshot"),
            ({"snapshot": {"undefined_field": 1}}, "unknown field (extra=forbid)"),
            ({"no_snapshot": {}}, "missing snapshot"),
        ]
        for body, label in cases:
            with self.subTest(case=label):
                response = self.client.post("/api/v1/admission/evaluate", json=body)
                self.assertEqual(response.status_code, 400, label)
                self.assertEqual(response.json()["error"]["code"], "bad_request", label)
                self.assertNotIn("Traceback", response.text)

    def test_junk_body_is_bad_request(self):
        response = self.client.post(
            "/api/v1/admission/evaluate",
            content=b"not-an-object",
            headers={"content-type": "application/json"},
        )
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json()["error"]["code"], "bad_request")


class IdentityEndpointTests(unittest.TestCase):
    def setUp(self):
        clear_env()
        self.world = build_world()
        self.addCleanup(self.world.close)
        self.client = self.world.client

    def test_roles_overview(self):
        payload = self.client.get("/api/v1/identity/roles").json()
        self.assertEqual(len(payload["roles"]), 6)
        by_id = {role["role_id"]: role for role in payload["roles"]}
        self.assertEqual(by_id["platform_administrator"]["media_capabilities"], [])
        self.assertEqual(by_id["platform_administrator"]["backup_capabilities"], [])
        self.assertEqual(len(by_id["media_administrator"]["media_capabilities"]), 10)
        self.assertEqual(len(by_id["backup_administrator"]["backup_capabilities"]), 7)
        # Grant-gated capabilities are in NO role's set.
        gated = set(payload["cross_user_grant_capabilities"])
        for role in payload["roles"]:
            self.assertFalse(gated & set(role["media_capabilities"]))
            self.assertFalse(gated & set(role["backup_capabilities"]))

    def test_capabilities_inventory(self):
        payload = self.client.get("/api/v1/identity/capabilities").json()
        self.assertEqual(len(payload["media_capabilities"]), 11)
        self.assertEqual(len(payload["backup_capabilities"]), 11)
        self.assertEqual(len(payload["cells"]), 38)  # 20 media + 18 backup cells
        grant_cells = [c for c in payload["cells"] if c["requires_explicit_grant"]]
        self.assertEqual(
            {c["capability"] for c in grant_cells},
            set(payload["cross_user_grant_capabilities"]),
        )


class NotificationsEndpointTests(unittest.TestCase):
    """SPR2-A0-05: the notification list (audience rule) + gated mutations.

    The mutation tests run with the R2 gate ENABLED (explicit argument) to
    exercise the store-backed flows; the gating itself is pinned in
    ``test_route_safety.py`` and ``test_notifications_fail_closed.py``.
    """

    def setUp(self):
        clear_env()
        self.world = build_world(
            with_notifications=True,
            notification_mutations_enabled=True,
        )
        self.addCleanup(self.world.close)
        self.client = self.world.client

    # ------------------------------------------------------------ the list

    def test_list_shape_and_newest_first_order(self):
        response = self.client.get("/api/v1/notifications")
        self.assertEqual(response.status_code, 200)
        payload = response.json()
        models.NotificationListResponse.model_validate(payload)
        self.assertEqual(payload["count"], 6)
        self.assertEqual(payload["total"], 6)
        self.assertEqual(payload["limit"], 50)  # documented default
        self.assertEqual(payload["offset"], 0)
        self.assertEqual([item["id"] for item in payload["notifications"]], [6, 5, 4, 3, 2, 1])

    def test_list_items_carry_no_raw_params_or_template(self):
        payload = self.client.get("/api/v1/notifications").json()
        for item in payload["notifications"]:
            self.assertNotIn("params", item)
            self.assertNotIn("template", item)
            self.assertIn("message", item)
            models.NotificationModel.model_validate(item)

    def test_list_filter_severity(self):
        payload = self.client.get(
            "/api/v1/notifications", params={"severity": "critical"}
        ).json()
        self.assertEqual(payload["total"], 2)
        self.assertEqual(
            {item["code"] for item in payload["notifications"]},
            {"backup_job_failed", "storage_capacity_critical"},
        )

    def test_list_filter_source(self):
        payload = self.client.get(
            "/api/v1/notifications", params={"source": "backup"}
        ).json()
        self.assertEqual(payload["total"], 2)
        self.assertEqual(
            {item["code"] for item in payload["notifications"]},
            {"backup_job_failed", "backup_stale"},
        )

    def test_list_filter_state(self):
        payload = self.client.get(
            "/api/v1/notifications", params={"state": "acknowledged"}
        ).json()
        self.assertEqual(payload["total"], 1)
        self.assertEqual(payload["notifications"][0]["code"], "backup_stale")
        self.assertEqual(payload["notifications"][0]["ack_by"], "admin")
        self.assertIsNotNone(payload["notifications"][0]["ack_at"])

    def test_list_filters_combine_like_the_store(self):
        response = self.client.get(
            "/api/v1/notifications",
            params={"severity": "warning", "source": "backup", "state": "active"},
        )
        self.assertEqual(response.status_code, 200)
        payload = response.json()
        expected = self.world.store.list(
            severity=AlertSeverity.WARNING,
            source="backup",
            state=NotificationState.ACTIVE,
        )
        self.assertEqual([item["id"] for item in payload["notifications"]],
                         [record.id for record in expected])

    def test_list_invalid_filters_are_structured_400(self):
        for params in (
            {"severity": "notice"},
            {"state": "archived"},
            {"source": "   "},
        ):
            with self.subTest(params=params):
                response = self.client.get("/api/v1/notifications", params=params)
                self.assertEqual(response.status_code, 400, params)
                body = response.json()
                self.assertEqual(body["error"]["code"], "validation_error", params)
                self.assertNotIn("Traceback", response.text)

    def test_list_paging_limit_offset(self):
        payload = self.client.get(
            "/api/v1/notifications", params={"limit": 2, "offset": 2}
        ).json()
        self.assertEqual(payload["limit"], 2)
        self.assertEqual(payload["offset"], 2)
        self.assertEqual(payload["total"], 6)
        self.assertEqual(payload["count"], 2)
        self.assertEqual([item["id"] for item in payload["notifications"]], [4, 3])
        # offset beyond the total → honest empty page, total unchanged
        tail = self.client.get(
            "/api/v1/notifications", params={"limit": 2, "offset": 6}
        ).json()
        self.assertEqual(tail["count"], 0)
        self.assertEqual(tail["notifications"], [])
        self.assertEqual(tail["total"], 6)

    def test_list_limit_constraints(self):
        for params in ({"limit": 0}, {"limit": 501}, {"offset": -1}):
            with self.subTest(params=params):
                response = self.client.get("/api/v1/notifications", params=params)
                self.assertEqual(response.status_code, 400, params)
                self.assertEqual(response.json()["error"]["code"], "bad_request", params)

    # ------------------------------------------------------------- mutations

    def test_ack_by_authorized_actor_serves_the_general_rendering(self):
        response = self.client.post("/api/v1/notifications/4/ack", json={"actor": "admin"})
        self.assertEqual(response.status_code, 200)
        payload = response.json()
        models.NotificationMutationResponse.model_validate(payload)
        self.assertEqual(payload["action"], "ack")
        self.assertEqual(payload["notification"]["state"], "acknowledged")
        self.assertEqual(payload["notification"]["ack_by"], "admin")
        self.assertIsNotNone(payload["notification"]["ack_at"])
        self.assertNotIn("params", payload["notification"])
        self.assertEqual(
            payload["notification"]["message"],
            self.world.store.get(4).render(Audience.GENERAL),
        )

    def test_repeated_ack_is_a_noop_with_unchanged_stamps(self):
        first = self.client.post("/api/v1/notifications/4/ack", json={"actor": "admin"}).json()
        second = self.client.post("/api/v1/notifications/4/ack", json={"actor": "oncall"}).json()
        self.assertEqual(second["notification"]["ack_by"], "admin")  # unchanged
        self.assertEqual(
            second["notification"]["ack_at"], first["notification"]["ack_at"]
        )
        self.assertEqual(
            [event.event for event in self.world.store.events(limit=5)][0],
            "notification_ack_noop",
        )

    def test_resolve_from_active_and_from_acknowledged(self):
        resolved = self.client.post(
            "/api/v1/notifications/4/resolve", json={"actor": "admin"}
        ).json()
        self.assertEqual(resolved["notification"]["state"], "resolved")
        self.assertIsNone(resolved["notification"]["ack_by"])  # never acked
        self.client.post("/api/v1/notifications/3/ack", json={"actor": "oncall"})
        resolved_after_ack = self.client.post(
            "/api/v1/notifications/3/resolve", json={"actor": "admin"}
        ).json()
        self.assertEqual(resolved_after_ack["notification"]["state"], "resolved")
        self.assertEqual(resolved_after_ack["notification"]["ack_by"], "oncall")  # preserved

    def test_ack_on_resolved_is_409_illegal_transition(self):
        self.client.post("/api/v1/notifications/4/resolve", json={"actor": "admin"})
        response = self.client.post("/api/v1/notifications/4/ack", json={"actor": "admin"})
        self.assertEqual(response.status_code, 409)
        body = response.json()
        self.assertEqual(body["error"]["code"], "illegal_transition")
        self.assertNotIn("Traceback", response.text)

    def test_unknown_notification_is_404_envelope_and_state_unchanged(self):
        response = self.client.post("/api/v1/notifications/999/ack", json={"actor": "admin"})
        self.assertEqual(response.status_code, 404)
        self.assertEqual(response.json()["error"]["code"], "unknown_notification")
        response = self.client.post("/api/v1/notifications/999/resolve", json={"actor": "admin"})
        self.assertEqual(response.status_code, 404)
        self.assertEqual(response.json()["error"]["code"], "unknown_notification")
        events = [event.event for event in self.world.store.events(limit=2)]
        self.assertIn("notification_ack_refused", events)
        self.assertIn("notification_resolve_refused", events)

    def test_health_includes_notification_store_when_configured(self):
        payload = self.client.get("/api/v1/health").json()
        self.assertEqual(
            payload["checks"],
            {"volume_registry": "ok", "dependency_registry": "ok",
             "notification_store": "ok"},
        )
        # The R2 gate is OFF by default; this world enabled it explicitly.
        self.assertFalse(payload["read_only"])


class TransportErrorTests(unittest.TestCase):
    """Transport-level failures also use the CONTRACT.md §3 envelope."""

    def setUp(self):
        clear_env()
        self.world = build_world()
        self.addCleanup(self.world.close)
        self.client = self.world.client

    def test_unknown_route_is_enveloped_not_found(self):
        response = self.client.get("/api/v1/definitely-not-a-route")
        self.assertEqual(response.status_code, 404)
        self.assertEqual(response.json()["error"]["code"], "not_found")

    def test_mutating_method_on_readonly_route_is_405_envelope(self):
        response = self.client.post("/api/v1/volumes")
        self.assertEqual(response.status_code, 405)
        body = response.json()
        self.assertIn(body["error"]["code"], {"bad_request", "not_found"})
        self.assertNotIn("Traceback", response.text)

    def test_delete_is_never_accepted(self):
        response = self.client.delete("/api/v1/volumes")
        self.assertIn(response.status_code, {405, 400, 404})

    def test_query_constraint_violation_is_bad_request(self):
        response = self.client.get("/api/v1/audit", params={"limit": 0})
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json()["error"]["code"], "bad_request")

    def test_unexpected_handler_never_leaks_a_stack_trace(self):
        # Direct handler invocation: any unexpected exception must serialize
        # as the generic internal envelope (the traceback goes to the server
        # log, never the response body).
        from starlette.requests import Request

        handler = self.world.app.exception_handlers[Exception]
        scope = {
            "type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1",
            "method": "GET", "path": "/", "raw_path": b"/", "root_path": "",
            "scheme": "http", "query_string": b"", "headers": [],
            "server": ("testserver", 80), "client": ("testclient", 50000),
        }
        request = Request(scope)
        import asyncio

        response = asyncio.run(handler(request, RuntimeError("synthetic failure")))
        self.assertEqual(response.status_code, 500)
        import json

        self.assertEqual(json.loads(response.body)["error"]["code"], "internal")
        self.assertNotIn("synthetic failure", response.body.decode())


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
