"""Route-safety test (SPR2-A0-01): the EXACT allowed route inventory.

Risk R1 machine check per the brief and ADR-0003 §2: the registered routes
must equal exactly the read-only inventory below — any new route (in
particular any MUTATING one) must update this test together with its own
R2/R3 brief and owner gate. The inventory is written out literally here so
adding a route in the app without touching this file fails the build.
"""

from __future__ import annotations

import os
import unittest

from controlplane.app import create_app

from _fixtures import ENV_DEPENDENCY_DB, ENV_VOLUME_DB, clear_env

#: The complete allowed route inventory (method, path). GET-only plus the one
#: pure-computation POST. ``GET /openapi.json`` is the ADR-0003 deliverable
#: (machine-readable schema for the UI client); interactive docs routes are
#: deliberately disabled to keep the surface minimal.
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

    def test_post_only_for_admission_evaluate(self):
        posts = {path for method, path in self._inventory() if method == "POST"}
        self.assertEqual(posts, {"/api/v1/admission/evaluate"})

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

    def test_openapi_schema_lists_only_the_readonly_inventory(self):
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
