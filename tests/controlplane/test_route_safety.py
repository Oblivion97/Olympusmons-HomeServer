"""Route-safety test (SPR2-A0-01, extended by SPR2-A0-05): the EXACT allowed
route inventory.

Risk R1 machine check per the briefs and ADR-0003 §2/ADR-0005: the registered
routes must equal exactly the inventory below — any new route must update
this test together with its own R2/R3 brief and owner gate. The inventory is
written out literally here so adding a route in the app without touching this
file fails the build.

SPR2-A0-05 addition: the two notification-mutation POST routes are the API's
first R2-FOR-RUNTIME surface (ADR-0005). They are fail-closed by default —
this test ALSO asserts the gating behavior (503 ``mutations_disabled`` and
zero state change with the default configuration).
"""

from __future__ import annotations

import os
import unittest

from fastapi.testclient import TestClient
from monitoring import NotificationState

from controlplane.app import create_app

from _fixtures import (
    ENV_DEPENDENCY_DB,
    ENV_NOTIFICATION_MUTATIONS_ENABLED,
    ENV_VOLUME_DB,
    build_world,
    clear_env,
)

#: The complete allowed route inventory (method, path). GETs, the pure-
#: computation admission POST, and the two R2-for-runtime notification
#: mutation POSTs (fail-closed by default — see the gating tests below).
#: ``GET /openapi.json`` is the ADR-0003 deliverable (machine-readable schema
#: for the UI client); interactive docs routes are deliberately disabled to
#: keep the surface minimal.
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
}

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

    def test_post_routes_are_exactly_the_pinned_three(self):
        posts = {path for method, path in self._inventory() if method == "POST"}
        self.assertEqual(
            posts,
            {
                "/api/v1/admission/evaluate",  # pure computation, no state
                "/api/v1/notifications/{notification_id}/ack",  # R2, gated
                "/api/v1/notifications/{notification_id}/resolve",  # R2, gated
            },
        )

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
