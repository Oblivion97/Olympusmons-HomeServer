"""Route-safety test (SPR2-A0-01, extended by SPR2-A0-05, SPR2-A0-06 and
SPR2-A0-07): the EXACT allowed route inventory.

Risk R1 machine check per the briefs and ADR-0003 §2/ADR-0005: the registered
routes must equal exactly the inventory below — any new route must update
this test together with its own R2/R3 brief and owner gate. The inventory is
written out literally here so adding a route in the app without touching this
file fails the build.

SPR2-A0-05 addition: the two notification-mutation POST routes are the API's
first R2-FOR-RUNTIME surface (ADR-0005). They are fail-closed by default —
this test ALSO asserts the gating behavior (503 ``mutations_disabled`` and
zero state change with the default configuration).

SPR2-A0-06 addition: the four Storage Explorer routes (§7.6/§7.7). The three
reads are always live; the ONE mutation — ``POST /explorer/scan-ingest``
(the Pi-gated walker's interface) — is R2-FOR-RUNTIME and fail-closed by
default (503 ``ingest_disabled``), asserted in the same gating style.

SPR2-A0-07 addition: the two credential-LIFECYCLE auth routes (ADR-0006,
identity/README §9): ``POST /api/v1/auth/login`` + ``POST /api/v1/auth/
logout``. They are registered ALWAYS (the inventory is stable at 19 routes
in BOTH gate states — the zero-regression design; the gating matrix itself
lives in ``test_auth_wiring.py``), and this file pins the inventory, the
auth posture in OpenAPI, and that the full gating suite's allowlist matches
the reviewed constant (ADR-0006 §5 — a new public route is an R2 decision).
"""

from __future__ import annotations

import os
import unittest

from fastapi.testclient import TestClient
from monitoring import NotificationState

from controlplane.app import create_app

from _fixtures import (
    ENV_DEPENDENCY_DB,
    ENV_INVENTORY_INGEST_ENABLED,
    ENV_NOTIFICATION_MUTATIONS_ENABLED,
    ENV_VOLUME_DB,
    build_world,
    clear_env,
)

#: The complete allowed route inventory (method, path). GETs, the pure-
#: computation admission POST, the two R2-for-runtime notification mutation
#: POSTs, the SPR2-A0-06 explorer surface (three reads + the one R2-
#: for-runtime ingest POST, fail-closed by default — see the gating tests
#: below), and the SPR2-A0-07 auth pair (login is allowlisted-public only
#: when the gate is ENABLED and always rate-limited; logout is protected).
#: ``GET /openapi.json`` is the ADR-0003 deliverable (machine-readable
#: schema for the UI client); interactive docs routes are deliberately
#: disabled to keep the surface minimal.
ALLOWED_INVENTORY = {
    ("GET", "/openapi.json"),
    ("GET", "/api/v1/health"),
    ("GET", "/api/v1/volumes"),
    ("GET", "/api/v1/volumes/{volume_key}"),
    ("GET", "/api/v1/volumes/{volume_key}/dependencies"),
    ("GET", "/api/v1/volumes/{volume_key}/eject-preview"),
    ("GET", "/api/v1/audit"),
    ("POST", "/api/v1/admission/evaluate"),
    ("GET", "/api/v1/identity/roles"),
    ("GET", "/api/v1/identity/capabilities"),
    # SPR2-A0-05 (ADR-0005): R2-for-runtime, fail-closed by default.
    ("GET", "/api/v1/notifications"),
    ("POST", "/api/v1/notifications/{notification_id}/ack"),
    ("POST", "/api/v1/notifications/{notification_id}/resolve"),
    # SPR2-A0-06 (§7.6/§7.7): reads always live; ingest R2-for-runtime, OFF.
    ("GET", "/api/v1/explorer/search"),
    ("GET", "/api/v1/explorer/volume/{volume_key}/files"),
    ("GET", "/api/v1/explorer/reconciliation"),
    ("POST", "/api/v1/explorer/scan-ingest"),
    # SPR2-A0-07 (identity/README §9, ADR-0006): credential lifecycle.
    ("POST", "/api/v1/auth/login"),
    ("POST", "/api/v1/auth/logout"),
}

#: The session-gate allowlist (public without a bearer) when the gate is
#: ENABLED — pinned here because every widening is an R2 decision (ADR-0006
#: §5, identity/README §9.6 invariant 4). Crosschecked against the live
#: ``controlplane.auth.GATE_PUBLIC_ROUTES`` constant below.
GATE_ALLOWLIST = {"/openapi.json", "/api/v1/health", "/api/v1/auth/login"}

MUTATING_METHODS = {"PUT", "PATCH", "DELETE"}
API_PREFIX = "/api/v1"


class RouteSafetyTests(unittest.TestCase):
    """Every route the app registers, checked against the pinned inventory."""

    @classmethod
    def setUpClass(cls):
        clear_env()
        cls.app = create_app(volume_db=None, dependency_db=None)

    def _inventory(self):
        """(method, path) for every registered route, HEAD normalized away."""
        inventory = set()
        for route in self.app.routes:
            methods = getattr(route, "methods", None) or set()
            for method in methods - {"HEAD"}:
                inventory.add((method, route.path))
        return inventory

    def test_exact_route_inventory(self):
        self.assertEqual(
            self._inventory(),
            ALLOWED_INVENTORY,
            "route inventory drifted: any new route needs its own brief and an "
            "updated R1 route-safety test (ADR-0003 §2)",
        )

    def test_no_mutating_methods_anywhere(self):
        for method, path in self._inventory():
            self.assertNotIn(
                method, MUTATING_METHODS, f"mutating method {method} on {path}"
            )

    def test_post_routes_are_exactly_the_pinned_six(self):
        posts = {path for method, path in self._inventory() if method == "POST"}
        self.assertEqual(
            posts,
            {
                "/api/v1/admission/evaluate",  # pure computation, no state
                "/api/v1/notifications/{notification_id}/ack",  # R2, gated
                "/api/v1/notifications/{notification_id}/resolve",  # R2, gated
                "/api/v1/explorer/scan-ingest",  # R2 (SPR2-A0-06), gated
                # SPR2-A0-07 (identity/README §9, ADR-0006): credential
                # lifecycle, not data mutation — login is the only route
                # reachable without a bearer (when gated) and is throttled
                # by LoginService; logout revokes the caller's own session.
                "/api/v1/auth/login",
                "/api/v1/auth/logout",
            },
        )

    def test_auth_routes_registered_always_in_both_gate_states(self):
        # Zero-regression design: the route inventory is STABLE whether or
        # not the gate is enabled (the gate wraps the middleware stack, it
        # never adds/removes routes). Without this, a store-less deploy
        # would 404 the auth surface instead of answering 503 unavailable.
        # (Fixture DB under the gitignored workspace tmp/ — the session
        # store's own temporary files stay workspace-local like every other
        # store in this suite; sandbox-safe.)
        from identity.sessions import SessionStore

        from _fixtures import cleanup_db_files, make_db_path

        session_db = make_db_path("sessions-a007")
        try:
            store = SessionStore(str(session_db))
            gated = create_app(
                volume_db=None, dependency_db=None, session_store=store,
            )
            self.assertEqual(
                self._inventory_for(gated), ALLOWED_INVENTORY,
                "gated app drifted the pinned route inventory",
            )
            del store
        finally:
            cleanup_db_files(session_db)

    @staticmethod
    def _inventory_for(app):
        inventory = set()
        for route in app.routes:
            methods = getattr(route, "methods", None) or set()
            for method in methods - {"HEAD"}:
                inventory.add((method, route.path))
        return inventory

    def test_gate_allowlist_matches_the_reviewed_constant(self):
        # ADR-0006 §5 / identity/README §9.6 invariant 4: the public
        # allowlist is EXACTLY the reviewed set — any widening here must
        # carry its own R2 brief. Crosschecked against the live constant.
        from controlplane.auth import GATE_PUBLIC_ROUTES

        self.assertEqual(set(GATE_PUBLIC_ROUTES), GATE_ALLOWLIST)
        self.assertEqual(
            GATE_PUBLIC_ROUTES,
            ("/openapi.json", "/api/v1/health", "/api/v1/auth/login"),
            "allowlist ORDER/content pinned — exact-match matching (no "
            "normalization) makes the verbatim tuple the contract",
        )

    def test_auth_surface_documented_in_openapi(self):
        # The auth posture must be discoverable from the machine-readable
        # schema without executing anything (ADR-0006 Consequences).
        schema = self.app.openapi()
        self.assertIn("/api/v1/auth/login", schema["paths"])
        self.assertIn("/api/v1/auth/logout", schema["paths"])
        descriptions = " ".join(
            operation.get("description", "")
            for path in schema["paths"].values()
            for operation in path.values()
        )
        self.assertIn("Bearer", descriptions)
        self.assertIn("verifier_not_configured", descriptions)
        self.assertIn("rate_limited", descriptions)

    def test_mutation_routes_carry_the_adr_0005_r2_note(self):
        # The R2-for-runtime classification must be discoverable: the app's
        # OpenAPI description states the fail-closed gating and ADR-0005.
        schema = self.app.openapi()
        self.assertIn("R2-for-runtime", schema["info"]["description"])
        self.assertIn("fail CLOSED", schema["info"]["description"])

    def test_all_api_routes_under_versioned_prefix(self):
        api_routes = {path for _, path in self._inventory() if path.startswith("/api")}
        self.assertEqual(api_routes, {path for _, path in ALLOWED_INVENTORY if path.startswith("/api")})
        for path in api_routes:
            self.assertTrue(
                path.startswith(API_PREFIX + "/"),
                f"API route outside the versioned prefix: {path}",
            )

    def test_interactive_docs_disabled_openapi_read_only(self):
        self.assertIsNone(self.app.docs_url, "interactive docs add unpinned routes")
        self.assertIsNone(self.app.redoc_url, "redoc adds an unpinned route")
        self.assertIn(("GET", "/openapi.json"), self._inventory())

    def test_no_cors_middleware_installed(self):
        # CORS: none in this task (same-origin serving is a later task) —
        # the middleware stack must carry no user-installed middleware.
        user_middleware = [getattr(entry, "cls", entry) for entry in self.app.user_middleware]
        self.assertEqual(user_middleware, [], "no middleware (incl. CORS) may be installed")

    def test_openapi_schema_lists_only_the_pinned_inventory(self):
        schema = self.app.openapi()
        paths = schema["paths"]
        # The schema documents the API routes only (the /openapi.json route
        # itself is excluded from its own schema by FastAPI).
        expected = {path for _, path in ALLOWED_INVENTORY if path.startswith("/api")}
        self.assertEqual(set(paths), expected)
        for path, methods in paths.items():
            allowed_methods = {m for m, p in ALLOWED_INVENTORY if p == path}
            # OpenAPI documents methods in lowercase; normalize before compare.
            self.assertEqual({m.upper() for m in methods}, allowed_methods, path)

    def test_mutation_gate_is_documented_in_openapi(self):
        # The gated routes must be describable without executing them: the
        # OpenAPI schema carries the ADR-0005 note in their descriptions.
        schema = self.app.openapi()
        descriptions = " ".join(
            operation.get("description", "")
            for path in schema["paths"].values()
            for operation in path.values()
        )
        self.assertIn("mutations_disabled", descriptions)


class NotificationMutationGatingTests(unittest.TestCase):
    """SPR2-A0-05: the gating behavior is part of the route-safety contract.

    With the default configuration the two mutation routes return 503
    ``mutations_disabled`` and NOTHING changes in the store (fail closed).
    """

    def setUp(self):
        clear_env()
        self.world = build_world(with_notifications=True)  # flag unset → OFF
        self.addCleanup(self.world.close)

    def test_mutations_are_disabled_by_default_with_unchanged_state(self):
        # Target an ACTIVE record (id 4) and assert on the audit-trail DELTA:
        # the fixture seed legitimately wrote ack/resolve events for records
        # 1–2, so the fail-closed proof is that the request adds NOTHING.
        store = self.world.store
        before_ids = [event.id for event in store.events(limit=1000)]
        before_state = store.get(4).state
        self.assertEqual(before_state, NotificationState.ACTIVE)
        for action in ("ack", "resolve"):
            with self.subTest(action=action):
                response = self.world.client.post(
                    f"/api/v1/notifications/4/{action}",
                    json={"actor": "admin"},
                )
                self.assertEqual(response.status_code, 503, action)
                body = response.json()
                self.assertEqual(body["error"]["code"], "mutations_disabled", action)
                self.assertIn(
                    "No notification state was changed",
                    body["error"]["message"], action,
                )
                # Fail-closed: the record is untouched and the audit trail
                # gained no event (the store was never opened for this call).
                self.assertEqual(store.get(4).state, before_state, action)
                after_ids = [event.id for event in store.events(limit=1000)]
                self.assertEqual(after_ids, before_ids, action)

    def test_unknown_route_still_enveloped_not_found(self):
        response = self.world.client.get("/api/v1/notifications/999")
        self.assertEqual(response.status_code, 404)
        self.assertEqual(response.json()["error"]["code"], "not_found")

    def test_env_flag_variants_other_than_exact_one_stay_disabled(self):
        # Fail-closed parsing: ONLY the exact string "1" enables mutations.
        # Everything else — "true", "yes", padded "1", empty — stays OFF.
        import os as os_module

        from fastapi.testclient import TestClient as TC

        from controlplane.app import create_app as ca

        for raw in ("true", "TRUE", "yes", "on", "0", "1 ", " 1", "enabled", ""):
            with self.subTest(value=raw):
                os_module.environ[ENV_NOTIFICATION_MUTATIONS_ENABLED] = raw
                try:
                    client = TC(ca(
                        volume_db=str(self.world.volume_db),
                        dependency_db=str(self.world.dependency_db),
                        notification_db=str(self.world.notification_db),
                    ))
                    response = client.post(
                        "/api/v1/notifications/2/ack", json={"actor": "admin"}
                    )
                    self.assertEqual(response.status_code, 503, repr(raw))
                    self.assertEqual(
                        response.json()["error"]["code"], "mutations_disabled", repr(raw)
                    )
                finally:
                    os_module.environ.pop(ENV_NOTIFICATION_MUTATIONS_ENABLED, None)

class IngestGateRouteSafetyTests(unittest.TestCase):
    """SPR2-A0-06: the scan-ingest gating is part of the route-safety
    contract (ADR-0005 pattern). With the default configuration the ingest
    route returns 503 ``ingest_disabled`` and NOTHING changes in the
    inventory (fail closed); the three explorer reads are NOT gated.
    """

    def setUp(self):
        clear_env()
        self.world = build_world(with_inventory=True)  # flag unset → OFF
        self.addCleanup(self.world.close)

    def _inventory_state(self):
        return (
            len(self.world.inventory.list_by_volume(self.world.keys["registered"])),
            [event["id"] for event in self.world.inventory.events(limit=1000)],
        )

    def test_ingest_is_disabled_by_default_with_unchanged_inventory(self):
        before = self._inventory_state()
        response = self.world.client.post(
            "/api/v1/explorer/scan-ingest",
            json={
                "volume_key": self.world.keys["registered"],
                "fs_uuid_seen_at_scan": "aaaa-1111-aaaa",
                "scanned_at": "2026-12-20T12:00:00+00:00",
                "actor": "admin",
                "entries": [],
            },
        )
        self.assertEqual(response.status_code, 503)
        body = response.json()
        self.assertEqual(body["error"]["code"], "ingest_disabled")
        self.assertIn("No scan batch was applied", body["error"]["message"])
        self.assertEqual(self._inventory_state(), before, "inventory must be untouched")

    def test_env_flag_variants_other_than_exact_one_stay_disabled(self):
        # Fail-closed parsing: ONLY the exact string "1" enables ingestion.
        import os as os_module

        from fastapi.testclient import TestClient as TC

        from controlplane.app import create_app as ca

        for raw in ("true", "TRUE", "yes", "on", "0", "1 ", " 1", "enabled", ""):
            with self.subTest(value=raw):
                os.environ[ENV_INVENTORY_INGEST_ENABLED] = raw
                try:
                    client = TC(ca(
                        volume_db=str(self.world.volume_db),
                        dependency_db=str(self.world.dependency_db),
                        inventory_db=str(self.world.inventory_db),
                    ))
                    response = client.post(
                        "/api/v1/explorer/scan-ingest",
                        json={
                            "volume_key": "fs:x",
                            "fs_uuid_seen_at_scan": "aaaa-bbbb",
                            "scanned_at": "2026-12-20T12:00:00+00:00",
                            "actor": "admin",
                            "entries": [],
                        },
                    )
                    self.assertEqual(response.status_code, 503, repr(raw))
                    self.assertEqual(
                        response.json()["error"]["code"], "ingest_disabled", repr(raw)
                    )
                finally:
                    os.environ.pop(ENV_INVENTORY_INGEST_ENABLED, None)

    def test_explorer_reads_are_not_gated(self):
        # The read-only explorer surfaces are always live (their own
        # fail-closed DB posture is pinned in test_explorer_fail_closed.py):
        # against healthy fixture DBs they answer 200 with the gate OFF.
        search = self.world.client.get(
            "/api/v1/explorer/search",
            params={"path": "/srv/media/movies/movie-a.mkv"},
        )
        self.assertEqual(search.status_code, 200)
        files = self.world.client.get(
            f"/api/v1/explorer/volume/{self.world.keys['registered']}/files"
        )
        self.assertEqual(files.status_code, 200)
        recon = self.world.client.get("/api/v1/explorer/reconciliation")
        self.assertEqual(recon.status_code, 200)


class HeadImpliedByGetTests(unittest.TestCase):
    """Starlette implies HEAD for GET routes; HEAD must never appear as an
    independently registered mutating method."""

    @classmethod
    def setUpClass(cls):
        clear_env()
        cls.app = create_app(volume_db=None, dependency_db=None)

    def test_head_never_expands_the_inventory(self):
        for route in self.app.routes:
            methods = getattr(route, "methods", None) or set()
            if "HEAD" in methods:
                self.assertIn("GET", methods, route.path)
            if "GET" in methods:
                self.assertNotIn("POST", methods, route.path)
            self.assertNotIn("PUT", methods, route.path)
            self.assertNotIn("DELETE", methods, route.path)
            self.assertNotIn("PATCH", methods, route.path)


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
