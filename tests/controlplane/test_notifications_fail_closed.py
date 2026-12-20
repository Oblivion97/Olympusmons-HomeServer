"""Fail-closed tests for the notification surfaces (SPR2-A0-05, ADR-0005).

Covers: the fail-closed store access (missing env, missing/uninitialized/
garbage/foreign databases — never created or initialized by the API), the
R2-for-runtime mutation gate (default OFF, only the exact ``1`` enables),
the actor model (required in the body, validated, never trusted blindly),
the R7-1 audience rule (raw sensitive parameters never appear in ANY response
body — download-path fixture), the store-level refusal mappings, and loud
surfacing of persisted corruption.
"""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import unittest
from contextlib import closing
from pathlib import Path

from monitoring import NotificationState

from controlplane.app import create_app

from _fixtures import (
    ENV_NOTIFICATION_ACTORS,
    ENV_NOTIFICATION_DB,
    ENV_NOTIFICATION_MUTATIONS_ENABLED,
    build_world,
    cleanup_db_files,
    clear_env,
    download_pause_alert,
    make_db_path,
)

SENSITIVE_DOWNLOAD_PATH = "/srv/media/inbox/alice-private"
SENSITIVE_BACKUP_FOLDER = "/srv/backup/family-photos"


def _sha256(path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def _make_client(
    notification_db=None,
    mutations_enabled=None,
    actors=None,
):
    """App + TestClient with explicit (env-independent) configuration."""
    from fastapi.testclient import TestClient

    app = create_app(
        volume_db=None,
        dependency_db=None,
        notification_db=notification_db,
        notification_mutations_enabled=mutations_enabled,
        notification_actors=actors,
    )
    return TestClient(app)


class UnconfiguredStoreTests(unittest.TestCase):
    """No notification DB configured → every notification call fails closed."""

    def setUp(self):
        clear_env()

    def test_list_is_503_unavailable_without_configuration(self):
        client = _make_client(notification_db=None)
        response = client.get("/api/v1/notifications")
        self.assertEqual(response.status_code, 503)
        body = response.json()
        self.assertEqual(body["error"]["code"], "unavailable")
        self.assertIn("OLYMPUS_NOTIFICATION_DB", body["error"]["message"])
        self.assertNotIn("Traceback", response.text)

    def test_enabled_mutations_without_a_store_stay_unavailable(self):
        # The R2 gate passes (explicitly enabled) but the store is missing:
        # the opener fails closed with the SAME envelope as the other DBs.
        client = _make_client(notification_db=None, mutations_enabled=True)
        for action in ("ack", "resolve"):
            response = client.post(f"/api/v1/notifications/1/{action}", json={"actor": "admin"})
            self.assertEqual(response.status_code, 503, action)
            self.assertEqual(response.json()["error"]["code"], "unavailable", action)

    def test_missing_file_path_is_unavailable(self):
        missing = Path("tmp") / "definitely-missing-notifications.sqlite3"
        if missing.exists():  # pragma: no cover
            missing.unlink()
        client = _make_client(notification_db=str(missing))
        response = client.get("/api/v1/notifications")
        self.assertEqual(response.status_code, 503)
        body = response.json()
        self.assertEqual(body["error"]["code"], "unavailable")
        self.assertIn(str(missing), body["error"]["message"])

    def test_directory_path_is_unavailable(self):
        client = _make_client(notification_db="tmp")
        response = client.get("/api/v1/notifications")
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.json()["error"]["code"], "unavailable")

    def test_zero_byte_file_is_refused_not_initialized(self):
        # The read-only API must never create or initialize a database; the
        # NotificationStore constructor WOULD create schema for an empty file.
        empty = make_db_path("notifications-empty")
        empty.write_bytes(b"")
        self.addCleanup(lambda: cleanup_db_files(empty))
        client = _make_client(notification_db=str(empty))
        response = client.get("/api/v1/notifications")
        self.assertEqual(response.status_code, 503)
        body = response.json()
        self.assertEqual(body["error"]["code"], "unavailable")
        self.assertIn("uninitialized", body["error"]["message"])
        self.assertEqual(empty.stat().st_size, 0, "the file must remain untouched")

    def test_garbage_file_is_schema_error(self):
        garbage = make_db_path("notifications-garbage")
        garbage.write_bytes(b"this is not a sqlite database" * 100)
        self.addCleanup(lambda: cleanup_db_files(garbage))
        client = _make_client(notification_db=str(garbage))
        response = client.get("/api/v1/notifications")
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.json()["error"]["code"], "schema_error")

    def test_foreign_table_database_is_refused_zero_write(self):
        foreign = make_db_path("notifications-foreign")
        with closing(sqlite3.connect(str(foreign))) as conn:
            conn.execute("CREATE TABLE user_notes (id INTEGER PRIMARY KEY, note TEXT)")
            conn.execute("INSERT INTO user_notes VALUES (1, 'precious foreign data')")
            conn.commit()
        self.addCleanup(lambda: cleanup_db_files(foreign))
        before_hash = _sha256(foreign)
        client = _make_client(notification_db=str(foreign))
        response = client.get("/api/v1/notifications")
        self.assertEqual(response.status_code, 503)
        body = response.json()
        self.assertEqual(body["error"]["code"], "schema_error")
        self.assertIn("non-notification tables", body["error"]["message"])
        self.assertEqual(_sha256(foreign), before_hash, "the refusal wrote to the DB")

    def test_volume_registry_database_never_opens_as_notification_store(self):
        # Dedicated-DB rule (monitoring/README.md §12, N1/N2 parity): the
        # volume registry's tables are foreign to the notification store.
        world = build_world()
        self.addCleanup(world.close)
        client = _make_client(notification_db=str(world.volume_db))
        response = client.get("/api/v1/notifications")
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.json()["error"]["code"], "schema_error")

    def test_health_flags_a_broken_notification_store(self):
        # Full registry world, broken notification store: the check list
        # carries all three dependencies and the notification one fails.
        world = build_world(with_notifications=True)
        self.addCleanup(world.close)
        empty = make_db_path("notifications-health")
        empty.write_bytes(b"")
        self.addCleanup(lambda: cleanup_db_files(empty))
        from fastapi.testclient import TestClient

        client = TestClient(create_app(
            volume_db=str(world.volume_db),
            dependency_db=str(world.dependency_db),
            notification_db=str(empty),
        ))
        response = client.get("/api/v1/health")
        self.assertEqual(response.status_code, 503)
        body = response.json()
        checks = body["error"]["details"]["checks"]
        self.assertIn("notification_store", checks)
        self.assertIn("unavailable", checks["notification_store"])
        self.assertEqual(checks["volume_registry"], "ok")
        self.assertEqual(checks["dependency_registry"], "ok")


class MutationGateTests(unittest.TestCase):
    """The R2-for-runtime gate: default OFF; only exact '1' enables; the
    disabled answer is a 503 ``mutations_disabled`` envelope with UNCHANGED
    store state (asserted on the body AND the store, not just the status)."""

    def setUp(self):
        clear_env()

    def test_default_world_gating_off_with_state_asserted(self):
        world = build_world(with_notifications=True)  # flag unset → OFF
        self.addCleanup(world.close)
        store = world.store
        before_audit = [event.id for event in store.events(limit=1000)]
        for action in ("ack", "resolve"):
            response = world.client.post(
                f"/api/v1/notifications/3/{action}", json={"actor": "admin"}
            )
            self.assertEqual(response.status_code, 503, action)
            body = response.json()
            self.assertEqual(body["error"]["code"], "mutations_disabled", action)
            self.assertIn("No notification state was changed", body["error"]["message"])
            # Body state: the record is still ACTIVE; nothing was audited.
            self.assertEqual(store.get(3).state, NotificationState.ACTIVE, action)
            self.assertIsNone(store.get(3).ack_by, action)
            self.assertEqual(
                [event.id for event in store.events(limit=1000)],
                before_audit, action,
            )

    def test_env_flag_value_one_enables_via_env(self):
        world = build_world(with_notifications=True)
        self.addCleanup(world.close)
        os.environ[ENV_NOTIFICATION_MUTATIONS_ENABLED] = "1"
        try:
            client = _make_client(
                notification_db=str(world.notification_db),
                actors=world.notification_actors,
            )
            response = client.post("/api/v1/notifications/4/ack", json={"actor": "admin"})
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.json()["notification"]["state"], "acknowledged")
        finally:
            clear_env()

    def test_explicit_true_argument_enables(self):
        world = build_world(with_notifications=True, notification_mutations_enabled=True)
        self.addCleanup(world.close)
        response = world.client.post("/api/v1/notifications/4/ack", json={"actor": "admin"})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["notification"]["state"], "acknowledged")

    def test_gating_precedes_actor_and_store_checks(self):
        # Fail-closed ordering: with the gate OFF, a BAD actor cannot turn the
        # failure into anything else — the gate answers first, uniformly.
        world = build_world(with_notifications=True)
        self.addCleanup(world.close)
        for body in ({"actor": "nobody"}, {}, {"actor": ""}):
            with self.subTest(body=body):
                response = world.client.post("/api/v1/notifications/3/ack", json=body)
                self.assertEqual(response.status_code, 503, body)
                self.assertEqual(
                    response.json()["error"]["code"], "mutations_disabled", body
                )


class ActorValidationTests(unittest.TestCase):
    """The actor is required in the body (until auth exists), validated by
    the API, and authorized ONLY by the store's authorized_actors."""

    def setUp(self):
        clear_env()
        self.world = build_world(
            with_notifications=True,
            notification_mutations_enabled=True,
        )
        self.addCleanup(self.world.close)
        self.client = self.world.client

    def test_missing_or_blank_actor_is_structured_400(self):
        cases = [
            ({}, "missing actor"),
            ({"actor": ""}, "empty actor"),
            ({"actor": "   "}, "whitespace actor"),
            ({"actor": None}, "null actor"),
        ]
        for body, label in cases:
            with self.subTest(case=label):
                response = self.client.post("/api/v1/notifications/4/ack", json=body)
                self.assertEqual(response.status_code, 400, label)
                body_out = response.json()
                self.assertEqual(body_out["error"]["code"], "validation_error", label)
                self.assertIn("actor", body_out["error"]["message"].lower())
                self.assertNotIn("Traceback", response.text)

    def test_non_string_actor_is_bad_request(self):
        response = self.client.post(
            "/api/v1/notifications/4/ack", content=b'{"actor": 42}',
            headers={"content-type": "application/json"},
        )
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json()["error"]["code"], "bad_request")

    def test_unknown_field_in_body_is_refused(self):
        response = self.client.post(
            "/api/v1/notifications/4/ack",
            json={"actor": "admin", "admin": True},
        )
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json()["error"]["code"], "bad_request")

    def test_unauthorized_actor_is_403_and_audited_by_the_store(self):
        response = self.client.post(
            "/api/v1/notifications/4/ack", json={"actor": "random-user"}
        )
        self.assertEqual(response.status_code, 403)
        body = response.json()
        self.assertEqual(body["error"]["code"], "forbidden")
        self.assertIn("random-user", body["error"]["message"])
        self.assertNotIn("Traceback", response.text)
        # The store itself recorded the refusal — the API passed the claimed
        # actor through (never trusted, always audited).
        events = self.world.store.events(limit=1)
        self.assertEqual(events[0].event, "notification_ack_refused")
        self.assertEqual(events[0].actor, "random-user")
        self.assertEqual(events[0].details["reason"], "actor_not_authorized")
        self.assertIsNone(events[0].notification_id)
        self.assertEqual(self.world.store.get(4).state, NotificationState.ACTIVE)

    def test_actors_env_parses_comma_separated_list(self):
        world = build_world(with_notifications=True)
        self.addCleanup(world.close)
        os.environ[ENV_NOTIFICATION_ACTORS] = " oncall , duty-admin ,"
        try:
            client = _make_client(
                notification_db=str(world.notification_db),
                mutations_enabled=True,
                actors=None,  # env-driven
            )
            ok = client.post("/api/v1/notifications/4/ack", json={"actor": "oncall"})
            self.assertEqual(ok.status_code, 200, "oncall from env is authorized")
            refused = client.post(
                "/api/v1/notifications/5/ack", json={"actor": "duty-admin2"}
            )
            self.assertEqual(refused.status_code, 403)
            self.assertEqual(
                self.world.store.get(5).state, NotificationState.ACTIVE
            )
        finally:
            clear_env()

    def test_empty_actors_env_is_refused_fail_closed(self):
        world = build_world(with_notifications=True)
        self.addCleanup(world.close)
        os.environ[ENV_NOTIFICATION_ACTORS] = " , , "
        try:
            client = _make_client(
                notification_db=str(world.notification_db),
                mutations_enabled=True,
                actors=None,
            )
            response = client.post("/api/v1/notifications/4/ack", json={"actor": "admin"})
            self.assertEqual(response.status_code, 503)
            body = response.json()
            self.assertEqual(body["error"]["code"], "unavailable")
            self.assertIn(
                ENV_NOTIFICATION_ACTORS, body["error"]["message"]
            )
        finally:
            clear_env()

    def test_resolved_record_cannot_be_acked_but_resolves_idempotently(self):
        self.world.store.resolve(4, actor="admin")
        acked = self.client.post("/api/v1/notifications/4/ack", json={"actor": "admin"})
        self.assertEqual(acked.status_code, 409)
        self.assertEqual(acked.json()["error"]["code"], "illegal_transition")
        again = self.client.post("/api/v1/notifications/4/resolve", json={"actor": "admin"})
        self.assertEqual(again.status_code, 200)  # store-side noop, audited
        self.assertEqual(again.json()["notification"]["state"], "resolved")


class RawParamsNeverLeakTests(unittest.TestCase):
    """R7-1 (review SPR2-A8-08): raw sensitive parameter values must NEVER
    appear in any response body — download-path fixture, every surface."""

    def setUp(self):
        clear_env()
        self.world = build_world(
            with_notifications=True,
            notification_mutations_enabled=True,
        )
        self.addCleanup(self.world.close)
        self.client = self.world.client
        # Ground the test: the fixture records really carry the raw values
        # with sensitive=True inside the store.
        download_record = self.world.store.get(3)
        params = {p.name: (p.value, p.sensitive) for p in download_record.params}
        self.assertEqual(params["path"], (SENSITIVE_DOWNLOAD_PATH, True))
        backup_record = self.world.store.get(2)
        params = {p.name: (p.value, p.sensitive) for p in backup_record.params}
        self.assertEqual(params["folder"], (SENSITIVE_BACKUP_FOLDER, True))

    def _assert_no_leak(self, response, redacted_expected=True):
        text = response.text
        self.assertNotIn(SENSITIVE_DOWNLOAD_PATH, text, response.request.url)
        self.assertNotIn(SENSITIVE_BACKUP_FOLDER, text, response.request.url)
        self.assertNotIn("Traceback", text)
        if redacted_expected:
            self.assertIn("[redacted]", text, response.request.url)
        return response

    def test_list_never_carries_raw_params(self):
        response = self.client.get("/api/v1/notifications", params={"limit": 500})
        self.assertEqual(response.status_code, 200)
        self._assert_no_leak(response)
        payload = response.json()
        self.assertEqual(payload["count"], 6)
        self.assertEqual(payload["total"], 6)
        for item in payload["notifications"]:
            self.assertNotIn("params", item)
            self.assertNotIn("template", item)
        rendered = {item["code"]: item["message"] for item in payload["notifications"]}
        self.assertEqual(rendered["download_paused"], "Download paused for '[redacted]'")
        self.assertIn("[redacted]", rendered["backup_stale"])
        self.assertNotIn("[redacted]", rendered["backup_job_failed"])  # non-sensitive

    def test_filtered_list_is_also_redacted(self):
        response = self.client.get(
            "/api/v1/notifications", params={"source": "media", "limit": 10}
        )
        self._assert_no_leak(response)
        # Severity/state filters touch the same records → same redaction.
        self._assert_no_leak(self.client.get(
            "/api/v1/notifications", params={"severity": "warning"}
        ))
        self._assert_no_leak(self.client.get(
            "/api/v1/notifications", params={"state": "acknowledged"}
        ))

    def test_mutation_responses_are_redacted(self):
        acked = self.client.post("/api/v1/notifications/3/ack", json={"actor": "admin"})
        self.assertEqual(acked.status_code, 200)
        self._assert_no_leak(acked)
        resolved = self.client.post("/api/v1/notifications/3/resolve", json={"actor": "oncall"})
        self.assertEqual(resolved.status_code, 200)
        self._assert_no_leak(resolved)

    def test_error_envelopes_never_carry_raw_params(self):
        # unknown id → 404 envelope
        self._assert_no_leak(self.client.post(
            "/api/v1/notifications/999/ack", json={"actor": "admin"}
        ), redacted_expected=False)
        # unauthorized actor → 403 envelope
        self._assert_no_leak(self.client.post(
            "/api/v1/notifications/3/ack", json={"actor": "random-user"}
        ), redacted_expected=False)
        # illegal transition → 409 envelope (resolve 4 first)
        self.client.post("/api/v1/notifications/4/resolve", json={"actor": "admin"})
        self._assert_no_leak(self.client.post(
            "/api/v1/notifications/4/ack", json={"actor": "admin"}
        ), redacted_expected=False)

    def test_gated_disabled_envelope_never_carries_raw_params(self):
        world = build_world(with_notifications=True)  # gate OFF
        self.addCleanup(world.close)
        self._assert_no_leak(world.client.post(
            "/api/v1/notifications/3/ack", json={"actor": "admin"}
        ), redacted_expected=False)

    def test_audit_event_details_of_the_store_stay_out_of_the_api(self):
        # The API exposes no notification-audit route; the store's own
        # refusal/ack audits must not embed sensitive params (package rule)
        # — and nothing here leaks them either way.
        self.client.post("/api/v1/notifications/4/ack", json={"actor": "admin"})
        for event in self.world.store.events(limit=100):
            encoded = json.dumps(event.details)
            self.assertNotIn(SENSITIVE_DOWNLOAD_PATH, encoded)
            self.assertNotIn(SENSITIVE_BACKUP_FOLDER, encoded)


class CorruptRowSurfacingTests(unittest.TestCase):
    """Persisted corruption is surfaced loudly (F-1 style) — as the generic
    internal envelope, never a stack trace, never silently hidden."""

    def test_corrupt_params_row_is_500_internal_envelope(self):
        world = build_world(with_notifications=True)
        self.addCleanup(world.close)
        with closing(sqlite3.connect(str(world.notification_db))) as conn:
            conn.execute("UPDATE notifications SET params = 'not-json' WHERE id = 3")
            conn.commit()
        response = world.client.get("/api/v1/notifications")
        self.assertEqual(response.status_code, 500)
        body = response.json()
        self.assertEqual(body["error"]["code"], "internal")
        self.assertIn("notification store error", body["error"]["message"])
        self.assertNotIn("Traceback", response.text)


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
