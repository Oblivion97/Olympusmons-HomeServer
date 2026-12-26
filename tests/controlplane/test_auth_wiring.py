"""SPR2-A0-07 session-gate wiring matrix (identity/README §9, ADR-0006).

The acceptance bar is two-sided:

1. **Zero regression** — with NO session store configured the surface is
   today's unauthenticated API (all pre-gateway tests pass UNCHANGED; this
   file re-proves the live behavior plus the loud health posture).
2. **Full gating** — once a store is configured, every route except the
   reviewed allowlist demands a valid Bearer session; the deny mapping is
   exactly 401 ``unauthorized`` + reason, 429 ``rate_limited`` +
   retry_after, 503 ``store_error``; logout revokes immediately; login
   without a configured verifier answers 503 ``verifier_not_configured``
   while EXISTING sessions keep authenticating; unknown paths and wrong
   methods fail closed at the framework layer (ADR-0006 decision 1).

Fixtures use a REAL ``identity.sessions.SessionStore`` on a dedicated temp
DB (the integrated substrate, not a stub) and a fixture credential verifier
(the real verifier is deployment-side, R2/Pi-gated — identity/README §9.1).
"""

from __future__ import annotations

import os
import unittest
from pathlib import Path

from fastapi.testclient import TestClient
from identity.gateway import GatewayPolicy, RateLimitPolicy
from identity.sessions import SessionStore

from controlplane.app import create_app
from controlplane.auth import (
    GATE_PUBLIC_ROUTES,
    MAX_SESSION_TTL_SECONDS,
    resolve_session_ttl_seconds,
    session_reference_for_bearer as ref,
)

from _fixtures import (
    ENV_SESSION_DB,
    ENV_SESSION_TTL_SECONDS,
    FIXTURE_CREDENTIAL,
    FIXTURE_SUBJECT,
    FIXTURE_WRONG_CREDENTIAL,
    bearer,
    build_world,
    cleanup_db_files,
    clear_env,
    fixture_verifier,
    login_token,
)

PROTECTED_SAMPLES = [
    ("GET", "/api/v1/volumes", {}),
    ("GET", "/api/v1/volumes/vk-1", {}),
    ("GET", "/api/v1/volumes/vk-1/dependencies", {}),
    ("GET", "/api/v1/volumes/vk-1/eject-preview", {}),
    ("GET", "/api/v1/audit", {}),
    ("POST", "/api/v1/admission/evaluate", {"json": {}}),
    ("GET", "/api/v1/identity/roles", {}),
    ("GET", "/api/v1/identity/capabilities", {}),
    ("GET", "/api/v1/notifications", {}),
    ("POST", "/api/v1/notifications/1/ack", {"json": {"actor": "admin"}}),
    ("POST", "/api/v1/notifications/1/resolve", {"json": {"actor": "admin"}}),
    ("GET", "/api/v1/explorer/search", {"params": {"path": "/srv/media/x"}}),
    ("GET", "/api/v1/explorer/volume/vk-1/files", {}),
    ("GET", "/api/v1/explorer/reconciliation", {}),
    ("POST", "/api/v1/explorer/scan-ingest", {"json": {}}),
    ("POST", "/api/v1/auth/logout", {}),
]


class _AuthWorldMixin:
    """Build one gated world (real store + fixture verifier) per test."""

    def make_gated_world(self, **overrides):
        kwargs = dict(
            with_notifications=True,
            with_inventory=True,
            with_sessions=True,
            credential_verifier=overrides.pop("credential_verifier",
                                             fixture_verifier),
            rate_limit_policy=overrides.pop(
                "rate_limit_policy",
                RateLimitPolicy(max_attempts=3, window_seconds=60.0,
                                global_max_attempts=1000,
                                global_window_seconds=60.0,
                                lockout_seconds=0.0),
            ),
        )
        kwargs.update(overrides)
        return build_world(**kwargs)


class LegacySurfaceUnchangedTests(unittest.TestCase):
    """Core requirement 1: NO store configured → exactly today's surface."""

    def setUp(self):
        clear_env()
        self.world = build_world(with_notifications=True, with_inventory=True)
        self.addCleanup(self.world.close)
        self.client = self.world.client

    def _assert_envelope(self, response, code):
        self.assertEqual(response.json()["error"]["code"], code)

    def test_every_route_behaves_as_pre_gateway(self):
        # Representative live checks of the pre-gateway behavior — all
        # unauthenticated, all as integrated (the 188 unchanged tests are
        # the full acceptance bar; this pins the gate did NOT activate).
        self.assertEqual(self.client.get("/api/v1/volumes").status_code, 200)
        self.assertEqual(
            self.client.get("/api/v1/identity/roles").status_code, 200)
        self.assertEqual(
            self.client.get("/api/v1/notifications").status_code, 200)
        self.assertEqual(
            self.client.get("/api/v1/explorer/reconciliation").status_code,
            200,
        )
        ack = self.client.post("/api/v1/notifications/4/ack",
                               json={"actor": "admin"})
        self.assertEqual(ack.status_code, 503)  # R2 gate unchanged
        self._assert_envelope(ack, "mutations_disabled")
        ingest = self.client.post("/api/v1/explorer/scan-ingest", json={})
        self.assertEqual(ingest.status_code, 503)
        self._assert_envelope(ingest, "ingest_disabled")
        # Unknown route: still the enveloped 404, not a 401.
        unknown = self.client.get("/api/v1/definitely-not-a-route")
        self.assertEqual(unknown.status_code, 404)
        self._assert_envelope(unknown, "not_found")

    def test_login_logout_answer_503_unavailable_when_gate_inactive(self):
        # Routes are REGISTERED (stable 19-route inventory) but fail closed:
        # there is no session subsystem at all.
        login = self.client.post("/api/v1/auth/login",
                                 json={"subject": "x", "credential": "y"})
        self.assertEqual(login.status_code, 503)
        self._assert_envelope(login, "unavailable")
        logout = self.client.post("/api/v1/auth/logout")
        self.assertEqual(logout.status_code, 503)
        self._assert_envelope(logout, "unavailable")

    def test_health_carries_loud_legacy_posture(self):
        payload = self.client.get("/api/v1/health").json()
        self.assertEqual(payload["status"], "ok")
        self.assertFalse(payload["auth_enabled"],
                         "legacy surface must LOUDLY state auth is disabled")
        self.assertIn("AUTH DISABLED", payload["auth_posture_note"])
        self.assertIn("OLYMPUS_SESSION_DB", payload["auth_posture_note"])
        # read_only semantics untouched: the gate is credential lifecycle,
        # not a data mutation (the two R2 data gates stay as integrated).
        self.assertTrue(payload["read_only"])

    def test_health_503_also_carries_posture(self):
        # Loud posture on EVERY health output: unconfigured registries make
        # health 503 — the posture rides in the error details.
        clear_env()
        client = TestClient(create_app(volume_db=None, dependency_db=None))
        response = client.get("/api/v1/health")
        self.assertEqual(response.status_code, 503)
        details = response.json()["error"]["details"]
        self.assertIn("auth_enabled", details)
        self.assertFalse(details["auth_enabled"])
        self.assertIn("AUTH DISABLED", details["auth_posture_note"])


class GatedAllowlistTests(_AuthWorldMixin, unittest.TestCase):
    """Core requirement 2a: exactly the reviewed allowlist stays public."""

    def setUp(self):
        clear_env()
        self.world = self.make_gated_world()
        self.addCleanup(self.world.close)
        self.client = self.world.client

    def test_health_and_openapi_stay_public(self):
        self.assertEqual(self.client.get("/openapi.json").status_code, 200)
        health = self.client.get("/api/v1/health")
        self.assertEqual(health.status_code, 200)
        self.assertTrue(health.json()["auth_enabled"])
        self.assertIn("AUTH ENABLED", health.json()["auth_posture_note"])
        self.assertIn("/api/v1/auth/login",
                      health.json()["auth_posture_note"])

    def test_login_is_reachable_without_a_session(self):
        response = self.client.post(
            "/api/v1/auth/login",
            json={"subject": FIXTURE_SUBJECT,
                  "credential": FIXTURE_WRONG_CREDENTIAL},
        )
        # Rejected on credentials — NOT on the gate. A gate denial here
        # would make login unreachable, deadlocking the flow.
        self.assertEqual(response.status_code, 401)
        self.assertEqual(response.json()["error"]["details"]["reason"],
                         "invalid_credentials")

    def test_allowlist_is_exact_case_sensitive_and_unnormalized(self):
        # ADR-0006 §1: exact match, no trailing-slash tolerance, no
        # case folding — every normalization is an allowlist-widening risk.
        self.assertEqual(self.client.get("/api/v1/health/").status_code, 401)
        self.assertEqual(self.client.get("/API/v1/health").status_code, 401)
        self.assertEqual(self.client.get("/OpenAPI.json").status_code, 401)
        self.assertEqual(set(GATE_PUBLIC_ROUTES),
                         {"/openapi.json", "/api/v1/health",
                          "/api/v1/auth/login"})


class ProtectedRouteDenyTests(_AuthWorldMixin, unittest.TestCase):
    """Every non-allowlist route demands a valid Bearer session; the deny
    mapping is 401 unauthorized + machine-readable reason (§9 mapping)."""

    def setUp(self):
        clear_env()
        self.world = self.make_gated_world()
        self.addCleanup(self.world.close)
        self.client = self.world.client

    def _deny_reason(self, response):
        self.assertEqual(response.status_code, 401, response.text)
        body = response.json()
        self.assertEqual(body["error"]["code"], "unauthorized")
        self.assertIn("reason", body["error"]["details"])
        # Envelope shape (CONTRACT.md §3) + the §9.3 WWW-Authenticate hint.
        self.assertEqual(
            set(body["error"]), {"code", "message", "details"})
        self.assertEqual(response.headers.get("www-authenticate"), "Bearer")
        return body["error"]["details"]["reason"]

    def test_all_protected_routes_401_without_header(self):
        for method, path, extra in PROTECTED_SAMPLES:
            with self.subTest(method=method, path=path):
                reason = self._deny_reason(
                    self.client.request(method, path, **extra))
                self.assertEqual(reason, "missing_authorization")

    def test_deny_reasons_matrix(self):
        cases = [
            ({}, "missing_authorization"),
            # Scheme-only presentations: RFC 7235 name is not "bearer".
            ({"Authorization": "NotABearerToken"}, "unknown_scheme"),
            # Bearer scheme with no credential segment: malformed (core
            # pins: scheme-only bearer → malformed_authorization).
            ({"Authorization": "Bearer"}, "malformed_authorization"),
            ({"Authorization": "Bearer one two"}, "malformed_authorization"),
            ({"Authorization": "Basic dXNlcjpwYXNz"}, "unknown_scheme"),
            ({"Authorization": "bearer never-heard-of-it"}, "unknown_session"),
        ]
        for headers, expected in cases:
            with self.subTest(expected=expected):
                response = self.client.get("/api/v1/volumes",
                                           headers=headers)
                self.assertEqual(self._deny_reason(response), expected)

    def test_expired_and_revoked_sessions_deny(self):
        from datetime import datetime, timedelta, timezone

        # Expired: created in the past with a short TTL — the gate compares
        # against the real clock, so the session is expired now (§8.2: the
        # expiry instant itself is expired — fail closed).
        past = datetime.now(timezone.utc) - timedelta(hours=2)
        expired = SessionStore(str(self.world.session_db))
        expired_record, _ = expired.create(
            FIXTURE_SUBJECT, ref("opaque-expired-id"), 60, now=past)
        response = self.client.get(
            "/api/v1/volumes", headers=bearer("opaque-expired-id"))
        self.assertEqual(self._deny_reason(response), "expired")
        self.assertIsNotNone(expired_record)  # sanity: it WAS created

        # Revoked: a live session revoked out-of-band → revoked reason.
        self.world.sessions.create(FIXTURE_SUBJECT, ref("opaque-revoked-id"),
                                   600, now=datetime.now(timezone.utc))
        self.world.sessions.revoke(ref("opaque-revoked-id"), actor="admin",
                                   reason="matrix")
        response = self.client.get(
            "/api/v1/volumes", headers=bearer("opaque-revoked-id"))
        self.assertEqual(self._deny_reason(response), "revoked")

    def test_deny_never_echoes_the_presentation(self):
        # §9.1/§9.6: bearer material is consumed, never reflected.
        probe = "opaque-secret-probe-value"
        response = self.client.get("/api/v1/volumes", headers=bearer(probe))
        self.assertEqual(response.status_code, 401)
        self.assertNotIn(probe, response.text)

    def test_unmatched_paths_and_wrong_methods_fail_closed_before_routing(self):
        # ADR-0006 §1: the gate runs BEFORE routing — unknown paths and
        # wrong methods on known paths DENY 401, never 404/405-with-data.
        self.assertEqual(
            self._deny_reason(
                self.client.get("/api/v1/definitely-not-a-route")),
            "missing_authorization")
        wrong_method = self.client.post("/api/v1/volumes")
        self.assertEqual(self._deny_reason(wrong_method),
                         "missing_authorization")
        # An UNKNOWN HTTP method on a protected path: gate-checked first.
        weird = self.client.request("TRACE", "/api/v1/audit")
        self.assertEqual(self._deny_reason(weird), "missing_authorization")


class GatedAcceptTests(_AuthWorldMixin, unittest.TestCase):
    """A valid session serves the protected surface; the R2 data-mutation
    gates stay EXACTLY as integrated (this task enables neither)."""

    def setUp(self):
        clear_env()
        self.world = self.make_gated_world()
        self.addCleanup(self.world.close)
        self.client = self.world.client
        self.token = login_token(self.world)

    def test_get_surface_serves_200_with_valid_session(self):
        for path in ("/api/v1/volumes", "/api/v1/identity/roles",
                     "/api/v1/identity/capabilities", "/api/v1/audit",
                     "/api/v1/notifications",
                     "/api/v1/explorer/reconciliation",
                     f"/api/v1/explorer/volume/{self.world.keys['registered']}/files"):
            with self.subTest(path=path):
                response = self.client.get(path, headers=bearer(self.token))
                self.assertEqual(response.status_code, 200, response.text)

    def test_post_admission_serves_200_with_valid_session(self):
        response = self.client.post(
            "/api/v1/admission/evaluate",
            json={"snapshot": {"cpu_percent": {"status": "ok",
                                               "value": 95.0}}},
            headers=bearer(self.token),
        )
        self.assertEqual(response.status_code, 200, response.text)

    def test_r2_gates_are_orthogonal_to_the_session_gate(self):
        # Authenticated does NOT mean enabled: with the flags unset the
        # mutation routes keep answering their documented 503 gating —
        # unchanged from SPR2-A0-05/06 (brief constraint: this task does
        # NOT enable them).
        ack = self.client.post("/api/v1/notifications/4/ack",
                               json={"actor": "admin"},
                               headers=bearer(self.token))
        self.assertEqual(ack.status_code, 503)
        self.assertEqual(ack.json()["error"]["code"], "mutations_disabled")
        self.assertEqual(self.world.store.get(4).state.value, "active")
        ingest = self.client.post("/api/v1/explorer/scan-ingest",
                                  json={}, headers=bearer(self.token))
        self.assertEqual(ingest.status_code, 503)
        self.assertEqual(ingest.json()["error"]["code"], "ingest_disabled")

    def test_login_response_is_the_bearer_credential(self):
        payload = self.client.post(
            "/api/v1/auth/login",
            json={"subject": FIXTURE_SUBJECT,
                  "credential": FIXTURE_CREDENTIAL,
                  "device_label": "test-phone"},
        ).json()
        self.assertEqual(payload["token_type"], "Bearer")
        self.assertEqual(payload["subject"], FIXTURE_SUBJECT)
        self.assertEqual(payload["device_label"], "test-phone")
        self.assertNotIn("credential", payload)
        self.assertNotIn(FIXTURE_CREDENTIAL,
                         self.client.post("/api/v1/auth/login", json={
                             "subject": FIXTURE_SUBJECT,
                             "credential": FIXTURE_CREDENTIAL,
                         }).text)
        # The store holds the token's hash reference, never the token.
        record = self.world.sessions.get(ref(payload["access_token"]))
        self.assertEqual(record.subject, FIXTURE_SUBJECT)

    def test_case_insensitive_scheme_and_header(self):
        # RFC 7235: the scheme token is case-insensitive; HTTP header names
        # are case-insensitive (the core parses; the gate forwards raw).
        response = self.client.get(
            "/api/v1/volumes",
            headers={"authorization": "bearer " + self.token},
        )
        self.assertEqual(response.status_code, 200, response.text)


class LogoutRevocationTests(_AuthWorldMixin, unittest.TestCase):
    """Logout revokes IMMEDIATELY: the next request with the same bearer
    denies `revoked` (identity/README §8.2/§8.3 — audited by the store)."""

    def setUp(self):
        clear_env()
        self.world = self.make_gated_world()
        self.addCleanup(self.world.close)
        self.client = self.world.client

    def test_logout_requires_a_session(self):
        response = self.client.post("/api/v1/auth/logout")
        self.assertEqual(response.status_code, 401)
        self.assertEqual(response.json()["error"]["details"]["reason"],
                         "missing_authorization")

    def test_logout_revokes_and_next_request_denies(self):
        token = login_token(self.world, device_label="laptop")
        self.assertEqual(
            self.client.get("/api/v1/volumes", headers=bearer(token))
            .status_code, 200)
        response = self.client.post("/api/v1/auth/logout",
                                    headers=bearer(token))
        self.assertEqual(response.status_code, 200, response.text)
        payload = response.json()
        self.assertTrue(payload["logged_out"])
        self.assertEqual(payload["subject"], FIXTURE_SUBJECT)
        self.assertIsNotNone(payload["revoked_at"])
        # Immediate: the very next request with the same bearer denies.
        again = self.client.get("/api/v1/volumes", headers=bearer(token))
        self.assertEqual(again.status_code, 401)
        self.assertEqual(again.json()["error"]["details"]["reason"], "revoked")
        # The store audited the revocation (attribution: the authenticated
        # subject — self-logout; no client-asserted actor).
        events = [event.event for event in
                  self.world.sessions.events(limit=10)]
        self.assertIn("session_revoked", events)
        revoke_events = [event for event in
                         self.world.sessions.events(limit=10)
                         if event.event == "session_revoked"]
        self.assertEqual(revoke_events[-1].actor, FIXTURE_SUBJECT)
        # A SECOND logout with the dead bearer is a 401 revoked (the gate
        # denies before the route ever runs).
        second = self.client.post("/api/v1/auth/logout", headers=bearer(token))
        self.assertEqual(second.status_code, 401)
        # Sessions of OTHER bearers are unaffected.
        other = login_token(self.world)
        self.assertEqual(
            self.client.get("/api/v1/volumes", headers=bearer(other))
            .status_code, 200)

    def test_logout_never_leaks_the_bearer(self):
        token = login_token(self.world)
        response = self.client.post("/api/v1/auth/logout",
                                    headers=bearer(token))
        self.assertEqual(response.status_code, 200)
        self.assertNotIn(token, response.text)


class LoginDenyMappingTests(_AuthWorldMixin, unittest.TestCase):
    """Login's machine-readable mapping: 401 + reason, 429 rate_limited +
    retry_after, 503 store_error / verifier_not_configured."""

    def setUp(self):
        clear_env()
        self.world = self.make_gated_world()
        self.addCleanup(self.world.close)
        self.client = self.world.client

    def test_verifier_denial_is_401_counted_invalid_credentials(self):
        response = self.client.post(
            "/api/v1/auth/login",
            json={"subject": FIXTURE_SUBJECT,
                  "credential": FIXTURE_WRONG_CREDENTIAL},
        )
        self.assertEqual(response.status_code, 401)
        self.assertEqual(response.json()["error"]["code"], "unauthorized")
        self.assertEqual(response.json()["error"]["details"]["reason"],
                         "invalid_credentials")
        self.assertNotIn(FIXTURE_WRONG_CREDENTIAL, response.text)

    def test_verifier_error_denies_closed(self):
        def broken_verifier(subject, credential):
            raise RuntimeError("secret store exploded")

        world = self.make_gated_world(credential_verifier=broken_verifier)
        self.addCleanup(world.close)
        response = world.client.post(
            "/api/v1/auth/login",
            json={"subject": FIXTURE_SUBJECT, "credential": "whatever"},
        )
        self.assertEqual(response.status_code, 401)
        self.assertEqual(response.json()["error"]["details"]["reason"],
                         "verifier_error")
        self.assertNotIn("secret store exploded", response.text)

    def test_rate_limit_denies_429_with_retry_after(self):
        # Injected policy: 3 attempts / 60 s, no lockout (documented
        # defaults are policy, not guarantees — §9.5).
        for index in range(3):
            response = self.client.post(
                "/api/v1/auth/login",
                json={"subject": "mallory", "credential": "nope"},
            )
            self.assertEqual(response.status_code, 401, index)
        locked = self.client.post(
            "/api/v1/auth/login",
            json={"subject": "mallory", "credential": "nope"},
        )
        self.assertEqual(locked.status_code, 429)
        body = locked.json()
        self.assertEqual(body["error"]["code"], "rate_limited")
        details = body["error"]["details"]
        self.assertEqual(details["reason"], "subject_window")
        self.assertIsInstance(details["retry_after_seconds"], float)
        self.assertLessEqual(details["retry_after_seconds"], 60.0)
        self.assertGreaterEqual(int(locked.headers["retry-after"]), 1)
        # Limiter-denied attempts do NOT reach the verifier and consume no
        # extra budget (§9.5) — a correct login for another subject still
        # works while mallory is windowed.
        ok = self.client.post(
            "/api/v1/auth/login",
            json={"subject": FIXTURE_SUBJECT,
                  "credential": FIXTURE_CREDENTIAL},
        )
        self.assertEqual(ok.status_code, 200)

    def test_login_never_serves_unthrottled_even_bad_shapes(self):
        # Non-string subject (Any-typed body): handled by the CORE as a
        # counted credential-stage failure — the limiter still fills.
        for _ in range(3):
            response = self.client.post(
                "/api/v1/auth/login",
                json={"subject": {"nested": "object"}, "credential": "x"},
            )
            self.assertEqual(response.status_code, 401)
        final = self.client.post("/api/v1/auth/login", json={})
        self.assertEqual(final.status_code, 429)

    def test_store_bounds_prechecked_before_verifier(self):
        # A verifier-ACCEPTED oversized subject would otherwise reach the
        # store AFTER the verifier and deny UNCOUNTED as
        # session_create_failed — a credential-correctness oracle. The
        # wiring refuses the bound uniformly (400) with NO verifier
        # contact: neither yes nor no leaks.
        calls = []

        def counting_verifier(subject, credential):
            calls.append(subject)
            return True

        world = self.make_gated_world(credential_verifier=counting_verifier)
        self.addCleanup(world.close)
        response = world.client.post(
            "/api/v1/auth/login",
            json={"subject": "s" * 300, "credential": FIXTURE_CREDENTIAL},
        )
        self.assertEqual(response.status_code, 400)
        self.assertEqual(calls, [], "verifier must NOT run for a bound-void "
                                    "subject — no oracle, no session")
        label = world.client.post(
            "/api/v1/auth/login",
            json={"subject": FIXTURE_SUBJECT,
                  "credential": FIXTURE_CREDENTIAL,
                  "device_label": " "},
        )
        self.assertEqual(label.status_code, 400)
        self.assertEqual(len(calls), 0, "malformed label never reaches the "
                                        "verifier either")


class VerifierNotConfiguredTests(unittest.TestCase):
    """Brief requirement: store configured + NO verifier → login answers
    503 verifier_not_configured, while EXISTING sessions authenticate."""

    def setUp(self):
        clear_env()
        self.world = build_world(with_sessions=True)  # no verifier injected
        self.addCleanup(self.world.close)
        self.client = self.world.client

    def test_login_503_verifier_not_configured(self):
        response = self.client.post(
            "/api/v1/auth/login",
            json={"subject": FIXTURE_SUBJECT, "credential": "anything"},
        )
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.json()["error"]["code"],
                         "verifier_not_configured")

    def test_existing_sessions_still_authenticate(self):
        from datetime import datetime, timezone

        self.world.sessions.create(
            FIXTURE_SUBJECT, ref("pre-issued-opaque-id"), 600,
            now=datetime.now(timezone.utc))
        response = self.client.get(
            "/api/v1/volumes", headers=bearer("pre-issued-opaque-id"))
        self.assertEqual(response.status_code, 200, response.text)
        # The gate itself keeps its full deny mapping too.
        anon = self.client.get("/api/v1/volumes")
        self.assertEqual(anon.status_code, 401)
        # Health posture still loud and true.
        self.assertTrue(self.client.get("/api/v1/health").json()["auth_enabled"])


class StoreErrorFailClosedTests(unittest.TestCase):
    """A broken/unopenable CONFIGURED store never serves a protected route:
    the gate answers 503 store_error (identity/README §9, ADR-0006)."""

    def setUp(self):
        clear_env()
        self.tmp = os.path.join(
            os.path.dirname(os.path.dirname(os.path.dirname(
                os.path.abspath(__file__)))), "tmp", "spr2-a0-01-tests")
        os.makedirs(self.tmp, exist_ok=True)

    def test_zero_byte_configured_store_denies_503_store_error(self):
        path = os.path.join(self.tmp, "a007-empty-session.sqlite3")
        with open(path, "wb"):
            pass  # uninitialized: the API never creates/initializes a DB
        self.addCleanup(lambda: os.path.exists(path) and os.remove(path))
        app = create_app(volume_db=None, dependency_db=None,
                         session_db=path,
                         credential_verifier=fixture_verifier)
        client = TestClient(app)
        response = client.get("/api/v1/volumes")
        self.assertEqual(response.status_code, 503)
        body = response.json()
        self.assertEqual(body["error"]["code"], "store_error")
        self.assertEqual(body["error"]["details"]["reason"], "store_error")
        # The allowlist stays served (health probe must keep working — it
        # reports the gate as enabled; the store posture is per-route).
        health = client.get("/api/v1/health")
        self.assertIn(health.status_code, (200, 503))
        payload = (health.json().get("auth_enabled")
                   if health.status_code == 200
                   else health.json()["error"]["details"]["auth_enabled"])
        self.assertTrue(payload, "a CONFIGURED store is an enabled gate even "
                                 "when the file cannot be opened")
        login = client.post("/api/v1/auth/login",
                            json={"subject": "x", "credential": "y"})
        self.assertEqual(login.status_code, 503)
        self.assertEqual(login.json()["error"]["code"], "store_error")

    def test_missing_configured_store_denies_and_is_not_created(self):
        # Review SPR2-A8-17 F-8: a configured path with NO file is a 503
        # store_error (never the legacy surface) and the API never creates it.
        path = os.path.join(self.tmp, "a007-missing-session.sqlite3")
        if os.path.exists(path):
            os.remove(path)
        app = create_app(volume_db=None, dependency_db=None,
                         session_db=path,
                         credential_verifier=fixture_verifier)
        client = TestClient(app)
        response = client.get("/api/v1/volumes")
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.json()["error"]["code"], "store_error")
        login = client.post("/api/v1/auth/login",
                            json={"subject": "x", "credential": "y"})
        self.assertEqual(login.status_code, 503)
        self.assertFalse(os.path.exists(path),
                         "the API must never create the session DB")

    def test_unexpected_gate_faults_deny_503(self):
        # Review SPR2-A8-17 F-8: any exception inside the gate denies the
        # protected route (never catch-and-allow, never a stack trace).
        from identity.gateway import GatewayError

        for exc in (GatewayError("contract"), RuntimeError("boom")):
            class RaisingPolicy(GatewayPolicy):
                def route_class(self, path, _exc=exc):
                    raise _exc

            with self.subTest(exc=type(exc).__name__):
                db = os.path.join(
                    self.tmp, f"a007-gate-fault-{type(exc).__name__}.sqlite3")
                self.addCleanup(cleanup_db_files, Path(db))
                store = SessionStore(db)
                app = create_app(volume_db=None, dependency_db=None,
                                 session_store=store,
                                 gateway_policy=RaisingPolicy(GATE_PUBLIC_ROUTES),
                                 credential_verifier=fixture_verifier)
                client = TestClient(app, raise_server_exceptions=False)
                for path in ("/api/v1/volumes", "/api/v1/health"):
                    response = client.get(path)
                    self.assertEqual(response.status_code, 503, path)
                    self.assertEqual(response.json()["error"]["code"],
                                     "store_error")
                    self.assertNotIn("Traceback", response.text)

    def test_foreign_schema_store_denies_and_refuses_to_initialize(self):
        # A volume-registry DB handed to the session store: the store's own
        # refused-open contract (dedicated-DB rule) surfaces as 503 — never
        # adopted, never written.
        from storage.registry import StorageRegistry

        path = os.path.join(self.tmp, "a007-foreign-session.sqlite3")
        self.addCleanup(lambda: os.path.exists(path) and os.remove(path))
        registry = StorageRegistry(path)
        with open(path, "rb") as handle:
            before = handle.read()
        app = create_app(volume_db=None, dependency_db=None, session_db=path)
        client = TestClient(app)
        response = client.get("/api/v1/volumes")
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.json()["error"]["code"], "store_error")
        with open(path, "rb") as handle:
            self.assertEqual(handle.read(), before,
                             "refused opens are zero-write")
        del registry

    def test_store_raising_mid_validate_maps_to_503(self):
        class ExplodingStore:
            def validate(self, session_id, *, now=None):
                raise RuntimeError("disk on fire")

            def revoke(self, session_id, *, actor, reason, now=None):
                raise RuntimeError("disk on fire")

        world = build_world(session_store=ExplodingStore())
        self.addCleanup(world.close)
        response = world.client.get("/api/v1/volumes",
                                    headers=bearer("whatever"))
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.json()["error"]["code"], "store_error")


class AuditPersistenceTests(_AuthWorldMixin, unittest.TestCase):
    """§9.6 invariant 7: every LoginOutcome.audit record is persisted
    verbatim through the injected sink — and carries no secret material."""

    def setUp(self):
        clear_env()
        self.records = []
        self.world = self.make_gated_world(
            login_audit_sink=self.records.append)
        self.addCleanup(self.world.close)
        self.client = self.world.client

    def test_success_and_deny_records_are_persisted(self):
        self.client.post("/api/v1/auth/login",
                         json={"subject": FIXTURE_SUBJECT,
                               "credential": FIXTURE_WRONG_CREDENTIAL})
        self.client.post("/api/v1/auth/login",
                         json={"subject": FIXTURE_SUBJECT,
                               "credential": FIXTURE_CREDENTIAL})
        events = [record["event"] for record in self.records]
        self.assertEqual(events, ["login_failed", "login_succeeded"])
        failed = self.records[0]
        self.assertEqual(failed["reason"], "invalid_credentials")
        self.assertEqual(failed["detail"], "verifier_denied")
        succeeded = self.records[1]
        self.assertEqual(succeeded["subject"], FIXTURE_SUBJECT)
        self.assertIn("session_id", succeeded)
        self.assertEqual(len(succeeded["session_id"]), 64)  # hash reference
        # Invariant 1: the credential is nowhere in any persisted record.
        for record in self.records:
            self.assertNotIn(FIXTURE_CREDENTIAL, repr(record))
            self.assertNotIn(FIXTURE_WRONG_CREDENTIAL, repr(record))

    def test_rate_limited_record_persists(self):
        for _ in range(3):
            self.client.post("/api/v1/auth/login",
                             json={"subject": "mallory",
                                   "credential": "nope"})
        self.client.post("/api/v1/auth/login",
                         json={"subject": "mallory", "credential": "nope"})
        events = [record["event"] for record in self.records]
        self.assertIn("login_rate_limited", events)
        limited = [r for r in self.records
                   if r["event"] == "login_rate_limited"][0]
        self.assertEqual(limited["reason"], "rate_limited")
        self.assertEqual(limited["detail"], "subject_window")

    def test_sink_failure_never_opens_a_route(self):
        def hostile_sink(record):
            raise RuntimeError("sink broken")

        world = self.make_gated_world(login_audit_sink=hostile_sink)
        self.addCleanup(world.close)
        response = world.client.post(
            "/api/v1/auth/login",
            json={"subject": FIXTURE_SUBJECT, "credential": "no"},
        )
        # The deny still stands (fail closed); the sink fault is swallowed.
        self.assertEqual(response.status_code, 401)


class EnvConfigurationTests(unittest.TestCase):
    """Deployment posture: OLYMPUS_SESSION_DB enables the gate;
    OLYMPUS_SESSION_TTL_SECONDS configures the login TTL (fail-closed)."""

    def setUp(self):
        clear_env()

    def tearDown(self):
        clear_env()

    def test_env_session_db_activates_the_gate(self):
        from identity.sessions import SessionStore

        world = build_world()  # seeded registries, no injected store
        self.addCleanup(world.close)
        path = str(os.path.join(
            os.path.dirname(str(world.volume_db)),
            "env-a007-sessions.sqlite3"))
        SessionStore(path)  # production-style pre-initialization
        self.addCleanup(lambda: os.path.exists(path) and os.remove(path))
        os.environ[ENV_SESSION_DB] = path
        try:
            client = TestClient(create_app(
                volume_db=str(world.volume_db),
                dependency_db=str(world.dependency_db)))
            self.assertEqual(client.get("/api/v1/volumes").status_code, 401)
            health = client.get("/api/v1/health").json()
            self.assertTrue(health["auth_enabled"])
        finally:
            os.environ.pop(ENV_SESSION_DB, None)

    def test_ttl_env_over_default_and_fail_closed_parsing(self):
        self.assertEqual(resolve_session_ttl_seconds(), 43200.0)
        os.environ[ENV_SESSION_TTL_SECONDS] = "120"
        try:
            self.assertEqual(resolve_session_ttl_seconds(), 120.0)
        finally:
            os.environ.pop(ENV_SESSION_TTL_SECONDS, None)
        for raw in ("0", "-5", "abc", "1e999", ""):
            os.environ[ENV_SESSION_TTL_SECONDS] = raw
            with self.subTest(raw=raw):
                # invalid → documented default (never unbounded, never 0)
                self.assertEqual(resolve_session_ttl_seconds(), 43200.0)
            os.environ.pop(ENV_SESSION_TTL_SECONDS, None)
        os.environ[ENV_SESSION_TTL_SECONDS] = "99999999999999"
        try:
            self.assertEqual(resolve_session_ttl_seconds(),
                             MAX_SESSION_TTL_SECONDS)
        finally:
            os.environ.pop(ENV_SESSION_TTL_SECONDS, None)

    def test_login_respects_env_ttl(self):
        world = build_world(with_sessions=True,
                            credential_verifier=fixture_verifier)
        self.addCleanup(world.close)
        os.environ[ENV_SESSION_TTL_SECONDS] = "120"
        try:
            token = login_token(world)
            record = world.sessions.get(ref(token))
            from datetime import datetime, timezone
            delta = (datetime.fromisoformat(record.expires_at)
                     - datetime.fromisoformat(record.created_at))
            self.assertEqual(delta.total_seconds(), 120.0)
        finally:
            os.environ.pop(ENV_SESSION_TTL_SECONDS, None)


class PolicyInjectionTests(unittest.TestCase):
    """The gateway_policy injection point (§9.6 invariant 4): explicit
    configuration only — empty allowlist = deny everything (maintenance
    mode), and the injected policy replaces the default verbatim."""

    def setUp(self):
        clear_env()

    def test_empty_allowlist_denies_every_route(self):
        world = build_world(with_sessions=True,
                            credential_verifier=fixture_verifier,
                            gateway_policy=GatewayPolicy(public_routes=()))
        self.addCleanup(world.close)
        for path in ("/openapi.json", "/api/v1/health", "/api/v1/volumes"):
            with self.subTest(path=path):
                response = world.client.get(path)
                self.assertEqual(response.status_code, 401)
        login = world.client.post("/api/v1/auth/login",
                                  json={"subject": FIXTURE_SUBJECT,
                                        "credential": FIXTURE_CREDENTIAL})
        self.assertEqual(login.status_code, 401,
                         "even login is gated in maintenance mode")

    def test_default_policy_used_when_not_injected(self):
        from controlplane.auth import SessionRuntime

        runtime = SessionRuntime(store_path=None)
        self.assertFalse(runtime.enabled)
        self.assertEqual(set(runtime.policy.public_routes),
                         set(GATE_PUBLIC_ROUTES))


class BearerTokenSeparationTests(_AuthWorldMixin, unittest.TestCase):
    """Review SPR2-A8-17 F-1: the bearer handed to the client is never the
    stored session id; only its SHA-256 reference is persisted or logged
    (identity/README §8.1, §9.6 invariant 7)."""

    def setUp(self):
        clear_env()
        self.records = []
        self.world = self.make_gated_world(
            login_audit_sink=self.records.append)
        self.addCleanup(self.world.close)
        self.client = self.world.client

    def test_token_never_persisted_or_audited(self):
        token = login_token(self.world)
        self.assertNotEqual(token, ref(token))
        # Login-audit record carries the reference only.
        self.assertEqual(self.records[-1]["session_id"], ref(token))
        self.assertNotIn(token, repr(self.records))
        # The session DB (rows + store audit events) never holds the token.
        db = self.world.session_db
        raw = b"".join(
            candidate.read_bytes()
            for candidate in (db, db.with_name(db.name + "-wal"),
                              db.with_name(db.name + "-journal"))
            if candidate.exists())
        self.assertNotIn(token.encode("ascii"), raw)
        self.assertIn(ref(token).encode("ascii"), raw)

    def test_default_sink_log_never_carries_the_token(self):
        world = self.make_gated_world()  # default (logging) audit sink
        self.addCleanup(world.close)
        with self.assertLogs("olympus.controlplane.auth", level="INFO") as logs:
            token = login_token(world)
        self.assertNotIn(token, "\n".join(logs.output))

    def test_stored_reference_is_not_a_bearer(self):
        token = login_token(self.world)
        response = self.client.get("/api/v1/volumes", headers=bearer(ref(token)))
        self.assertEqual(response.status_code, 401)
        self.assertEqual(response.json()["error"]["details"]["reason"],
                         "unknown_session")
        ok = self.client.get("/api/v1/volumes", headers=bearer(token))
        self.assertEqual(ok.status_code, 200, ok.text)


class DuplicateAuthorizationHeaderTests(_AuthWorldMixin, unittest.TestCase):
    """Review SPR2-A8-17 F-2: more than one Authorization header is
    ambiguous (RFC 9110 singleton field) and is denied, whatever the order."""

    def setUp(self):
        clear_env()
        self.world = self.make_gated_world()
        self.addCleanup(self.world.close)
        self.token = login_token(self.world)

    def test_duplicates_deny_malformed_in_any_order(self):
        valid = f"Bearer {self.token}"
        for pair in ((valid, "Bearer bogus"), ("Bearer bogus", valid),
                     ("Basic xyz", valid), (valid, valid)):
            with self.subTest(pair=pair):
                response = self.world.client.get(
                    "/api/v1/volumes",
                    headers=[("Authorization", pair[0]),
                             ("Authorization", pair[1])])
                self.assertEqual(response.status_code, 401, response.text)
                self.assertEqual(
                    response.json()["error"]["details"]["reason"],
                    "malformed_authorization")


class CrosscheckTests(unittest.TestCase):
    """Review SPR2-A8-17 F-4: every mirrored constant is pinned against the
    live identity modules (no silent drift)."""

    def test_deny_and_audit_vocabularies_match_the_core(self):
        import identity.gateway as gw
        from controlplane.auth import LOGIN_AUDIT_EVENTS
        from controlplane.models import AUTH_DENY_REASONS, LOGIN_DENY_REASONS

        core_deny = {v for k, v in vars(gw).items() if k.startswith("DENY_")}
        core_login = {v for k, v in vars(gw).items() if k.startswith("LOGIN_")
                      and isinstance(v, str)}
        core_audit = {v for k, v in vars(gw).items()
                      if k.startswith("AUDIT_LOGIN_")}
        self.assertEqual(set(AUTH_DENY_REASONS), core_deny)
        self.assertEqual(set(LOGIN_DENY_REASONS), core_login)
        self.assertEqual(set(LOGIN_AUDIT_EVENTS), core_audit)

    def test_prechecked_bounds_match_the_store(self):
        import tempfile
        from datetime import datetime, timezone
        from pathlib import Path

        import identity.sessions as sessions
        from controlplane.auth import MAX_DEVICE_LABEL_LENGTH, MAX_SUBJECT_LENGTH

        self.assertEqual(MAX_DEVICE_LABEL_LENGTH, sessions.MAX_DEVICE_LABEL_LENGTH)
        now = datetime.now(timezone.utc)
        with tempfile.TemporaryDirectory() as tmp:
            store = SessionStore(str(Path(tmp) / "s.sqlite3"))
            try:
                store.create("a" * MAX_SUBJECT_LENGTH, "id-ok", 60, now=now)
                with self.assertRaises(sessions.SessionValidationError):
                    store.create("a" * (MAX_SUBJECT_LENGTH + 1), "id-long",
                                 60, now=now)
            finally:
                del store

    def test_gate_envelope_matches_the_app_envelope(self):
        clear_env()
        world = build_world(with_sessions=True,
                            credential_verifier=fixture_verifier)
        self.addCleanup(world.close)
        gate = world.client.get("/api/v1/volumes").json()       # gate 401
        app = world.client.post("/api/v1/auth/login",
                                json={"subject": "x" * 300,
                                      "credential": "c"}).json()  # app 400
        self.assertEqual(set(gate), set(app))
        self.assertEqual(set(gate["error"]), set(app["error"]))


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
