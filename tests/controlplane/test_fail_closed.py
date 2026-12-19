"""Fail-closed tests (SPR2-A0-01): missing/unreadable/foreign databases and
unconfigured environments must produce structured 503-style errors — never
stack traces, and never a database created or initialized by the API.
"""

from __future__ import annotations

import sqlite3
import unittest
from contextlib import closing
from pathlib import Path

from _fixtures import build_world, cleanup_db_files, clear_env, make_db_path


class UnconfiguredEnvironmentTests(unittest.TestCase):
    """No env vars, no explicit paths → every data endpoint fails closed."""

    def setUp(self):
        clear_env()

    def _assert_unavailable(self, response):
        self.assertEqual(response.status_code, 503)
        body = response.json()
        self.assertEqual(body["error"]["code"], "unavailable")
        self.assertNotIn("Traceback", response.text)
        return body

    def test_health_reports_unavailable_registries(self):
        from controlplane.app import create_app

        app = create_app(volume_db=None, dependency_db=None)
        from fastapi.testclient import TestClient

        client = TestClient(app)
        response = client.get("/api/v1/health")
        body = self._assert_unavailable(response)
        self.assertIn("volume_registry", body["error"]["details"]["checks"])
        self.assertIn("dependency_registry", body["error"]["details"]["checks"])

    def test_volumes_endpoint_unconfigured(self):
        from controlplane.app import create_app
        from fastapi.testclient import TestClient

        client = TestClient(create_app(volume_db=None, dependency_db=None))
        self._assert_unavailable(client.get("/api/v1/volumes"))

    def test_env_paths_are_honored_by_the_factory(self):
        # Env-only configuration must produce a working app (production mode).
        volume_db = make_db_path("env-volume")
        dependency_db = make_db_path("env-dependency")
        from storage.dependencies import DependencyRegistry
        from storage.registry import StorageRegistry

        StorageRegistry(str(volume_db))          # the owning service seeds them
        DependencyRegistry(str(dependency_db))   # (the API never initializes)
        import os

        os.environ["OLYMPUS_VOLUME_DB"] = str(volume_db)
        os.environ["OLYMPUS_DEPENDENCY_DB"] = str(dependency_db)
        try:
            from controlplane.app import create_app
            from fastapi.testclient import TestClient

            client = TestClient(create_app())  # no explicit paths
            response = client.get("/api/v1/health")
            self.assertEqual(response.status_code, 200)
            self.assertEqual(
                response.json()["checks"],
                {"volume_registry": "ok", "dependency_registry": "ok"},
            )
        finally:
            clear_env()
            cleanup_db_files(volume_db)
            cleanup_db_files(dependency_db)


class MissingDatabaseTests(unittest.TestCase):
    def setUp(self):
        clear_env()

    def test_missing_file_is_unavailable(self):
        missing = Path("tmp") / "definitely-missing-registry.sqlite3"
        if missing.exists():  # pragma: no cover
            missing.unlink()
        from controlplane.app import create_app
        from fastapi.testclient import TestClient

        client = TestClient(create_app(volume_db=str(missing), dependency_db=str(missing)))
        response = client.get("/api/v1/volumes")
        self.assertEqual(response.status_code, 503)
        body = response.json()
        self.assertEqual(body["error"]["code"], "unavailable")
        self.assertIn(str(missing), body["error"]["message"])

    def test_directory_path_is_unavailable(self):
        from controlplane.app import create_app
        from fastapi.testclient import TestClient

        client = TestClient(create_app(volume_db="tmp", dependency_db="tmp"))
        response = client.get("/api/v1/volumes")
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.json()["error"]["code"], "unavailable")

    def test_zero_byte_file_is_refused_not_initialized(self):
        # The read-only API must never create or initialize a database.
        empty = make_db_path("empty")
        empty.write_bytes(b"")
        self.addCleanup(lambda: cleanup_db_files(empty))
        from controlplane.app import create_app
        from fastapi.testclient import TestClient

        client = TestClient(create_app(volume_db=str(empty), dependency_db=str(empty)))
        response = client.get("/api/v1/volumes")
        self.assertEqual(response.status_code, 503)
        body = response.json()
        self.assertEqual(body["error"]["code"], "unavailable")
        self.assertIn("uninitialized", body["error"]["message"])
        self.assertEqual(empty.stat().st_size, 0, "the file must remain untouched")

    def test_garbage_file_is_schema_error(self):
        garbage = make_db_path("garbage")
        garbage.write_bytes(b"this is not a sqlite database" * 100)
        self.addCleanup(lambda: cleanup_db_files(garbage))
        from controlplane.app import create_app
        from fastapi.testclient import TestClient

        client = TestClient(create_app(volume_db=str(garbage), dependency_db=str(garbage)))
        response = client.get("/api/v1/volumes")
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.json()["error"]["code"], "schema_error")


class ForeignDatabaseTests(unittest.TestCase):
    """Registry-open contract (findings F2/N1/N2): foreign tables/shapes are
    refused with zero writes; the API surfaces SchemaError as 503."""

    def setUp(self):
        clear_env()

    def test_foreign_table_database_refused(self):
        foreign = make_db_path("foreign")
        with closing(sqlite3.connect(str(foreign))) as conn:
            conn.execute("CREATE TABLE user_notes (id INTEGER PRIMARY KEY, note TEXT)")
            conn.commit()
        self.addCleanup(lambda: cleanup_db_files(foreign))
        from controlplane.app import create_app
        from fastapi.testclient import TestClient

        client = TestClient(create_app(volume_db=str(foreign), dependency_db=str(foreign)))
        response = client.get("/api/v1/volumes")
        self.assertEqual(response.status_code, 503)
        body = response.json()
        self.assertEqual(body["error"]["code"], "schema_error")
        self.assertIn("non-registry tables", body["error"]["message"])

    def test_volume_registry_database_never_opens_as_dependency_registry(self):
        world = build_world()
        self.addCleanup(world.close)
        from controlplane.app import create_app
        from fastapi.testclient import TestClient

        # The dedicated-DB rule (SPR2-A2-01): the dependency registry refuses
        # the volume-registry database (foreign tables volumes/allocations).
        # Use a KNOWN volume key so the handler reaches the dependency open.
        client = TestClient(create_app(
            volume_db=str(world.volume_db),
            dependency_db=str(world.volume_db),  # deliberately wrong
        ))
        response = client.get(
            f"/api/v1/volumes/{world.keys['registered']}/dependencies"
        )
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.json()["error"]["code"], "schema_error")


class UnknownVolumeTests(unittest.TestCase):
    def setUp(self):
        clear_env()
        self.world = build_world()
        self.addCleanup(self.world.close)
        self.client = self.world.client

    def test_detail_unknown_volume(self):
        response = self.client.get("/api/v1/volumes/fs:missing")
        self.assertEqual(response.status_code, 404)
        self.assertEqual(response.json()["error"]["code"], "unknown_volume")

    def test_dependencies_unknown_volume(self):
        response = self.client.get("/api/v1/volumes/fs:missing/dependencies")
        self.assertEqual(response.status_code, 404)
        self.assertEqual(response.json()["error"]["code"], "unknown_volume")

    def test_preview_unknown_volume(self):
        response = self.client.get("/api/v1/volumes/fs:missing/eject-preview")
        self.assertEqual(response.status_code, 404)
        self.assertEqual(response.json()["error"]["code"], "unknown_volume")

    def test_audit_filter_unknown_volume(self):
        response = self.client.get("/api/v1/audit", params={"volume_key": "fs:missing"})
        self.assertEqual(response.status_code, 404)
        self.assertEqual(response.json()["error"]["code"], "unknown_volume")

    def test_error_envelope_shape_everywhere(self):
        for response in (
            self.client.get("/api/v1/volumes/fs:missing"),
            self.client.get("/api/v1/volumes", params={"state": "bogus"}),
            self.client.post("/api/v1/admission/evaluate", json={"snapshot": {
                "cpu_percent": {"status": "unknown", "value": 1.0},
            }}),
        ):
            body = response.json()
            self.assertIn("error", body)
            self.assertIn("code", body["error"])
            self.assertIn("message", body["error"])
            self.assertIn("details", body["error"])


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
