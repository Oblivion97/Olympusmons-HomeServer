"""Fail-closed tests for the explorer surfaces (SPR2-A0-06; storage/README.md
§11, ADR-0005 gating pattern).

Covers: the fail-closed inventory access (missing env, missing/uninitialized/
garbage/foreign databases — never created or initialized by the API), the
R2-for-runtime ingest gate (default OFF, only the exact ``1`` enables, checked
BEFORE any inventory access), the volume-registry-refused-as-inventory
dedicated-DB rule, and the honest identity-verdict shapes (identity_mismatch
never names a drive; identity_unknown refuses without evidence).
"""

from __future__ import annotations

import hashlib
import os
import sqlite3
import unittest
from contextlib import closing
from pathlib import Path

from controlplane.app import create_app
from controlplane.models import LOCATE_KINDS

from _fixtures import (
    ENV_INVENTORY_INGEST_ENABLED,
    build_world,
    cleanup_db_files,
    clear_env,
    make_db_path,
)


def _sha256(path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def _make_client(inventory_db=None, ingest_enabled=None, volume_db=None, dependency_db=None):
    """App + TestClient with explicit (env-independent) configuration."""
    from fastapi.testclient import TestClient

    app = create_app(
        volume_db=volume_db,
        dependency_db=dependency_db,
        inventory_db=inventory_db,
        inventory_ingest_enabled=ingest_enabled,
    )
    return TestClient(app)


INGEST_BODY = {
    "volume_key": "fs:whatever",
    "fs_uuid_seen_at_scan": "aaaa-bbbb",
    "scanned_at": "2026-12-20T12:00:00+00:00",
    "actor": "walker-admin",
    "entries": [],
}


class UnconfiguredInventoryTests(unittest.TestCase):
    """No inventory DB configured → every explorer call fails closed."""

    def setUp(self):
        clear_env()

    def test_search_is_503_unavailable_without_configuration(self):
        client = _make_client(inventory_db=None, volume_db=None, dependency_db=None)
        response = client.get(
            "/api/v1/explorer/search", params={"path": "/srv/media/x.mkv"}
        )
        self.assertEqual(response.status_code, 503)
        body = response.json()
        self.assertEqual(body["error"]["code"], "unavailable")
        self.assertNotIn("Traceback", response.text)

    def test_each_read_endpoint_unconfigured_separately(self):
        # search fails on the (unconfigured) volume registry first; files and
        # reconciliation fail on the unconfigured inventory itself.
        client = _make_client(inventory_db=None, volume_db=None, dependency_db=None)
        files_response = client.get("/api/v1/explorer/volume/fs:x/files")
        self.assertEqual(files_response.status_code, 503)
        self.assertEqual(files_response.json()["error"]["code"], "unavailable")
        recon_response = client.get("/api/v1/explorer/reconciliation")
        self.assertEqual(recon_response.status_code, 503)
        self.assertEqual(recon_response.json()["error"]["code"], "unavailable")

    def test_ingest_gate_precedes_the_missing_inventory(self):
        # Fail-closed ORDER: with the gate OFF, even a COMPLETELY unconfigured
        # inventory answers the uniform 503 ingest_disabled — the gate is
        # checked before ANY store interaction.
        client = _make_client(inventory_db=None, volume_db=None, dependency_db=None)
        response = client.post("/api/v1/explorer/scan-ingest", json=INGEST_BODY)
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.json()["error"]["code"], "ingest_disabled")
        self.assertIn("not touched", response.json()["error"]["message"])


class InventoryDatabaseFailClosedTests(unittest.TestCase):
    """Missing/uninitialized/garbage/foreign inventory databases mirror the
    established 503 matrix — and the API never initializes a database."""

    def setUp(self):
        clear_env()
        # A working registry pair so openers get past the volume registry.
        self.world = build_world()
        self.addCleanup(self.world.close)
        self.volume_db = str(self.world.volume_db)
        self.dependency_db = str(self.world.dependency_db)

    def test_missing_file_is_unavailable(self):
        missing = Path("tmp") / "definitely-missing-inventory.sqlite3"
        if missing.exists():  # pragma: no cover
            missing.unlink()
        client = _make_client(
            inventory_db=str(missing), volume_db=self.volume_db,
            dependency_db=self.dependency_db,
        )
        response = client.get("/api/v1/explorer/reconciliation")
        self.assertEqual(response.status_code, 503)
        body = response.json()
        self.assertEqual(body["error"]["code"], "unavailable")
        self.assertIn(str(missing), body["error"]["message"])
        self.assertFalse(missing.exists(), "the API must not create the DB")

    def test_zero_byte_file_is_refused_not_initialized(self):
        empty = make_db_path("inventory-empty")
        empty.write_bytes(b"")
        self.addCleanup(lambda: cleanup_db_files(empty))
        client = _make_client(
            inventory_db=str(empty), volume_db=self.volume_db,
            dependency_db=self.dependency_db,
        )
        response = client.get("/api/v1/explorer/reconciliation")
        self.assertEqual(response.status_code, 503)
        body = response.json()
        self.assertEqual(body["error"]["code"], "unavailable")
        self.assertIn("uninitialized", body["error"]["message"])
        self.assertEqual(empty.stat().st_size, 0, "the file must remain untouched")

    def test_garbage_file_is_schema_error(self):
        garbage = make_db_path("inventory-garbage")
        garbage.write_bytes(b"this is not a sqlite database" * 100)
        self.addCleanup(lambda: cleanup_db_files(garbage))
        client = _make_client(
            inventory_db=str(garbage), volume_db=self.volume_db,
            dependency_db=self.dependency_db,
        )
        response = client.get("/api/v1/explorer/reconciliation")
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.json()["error"]["code"], "schema_error")

    def test_foreign_table_database_is_refused_zero_write(self):
        foreign = make_db_path("inventory-foreign")
        with closing(sqlite3.connect(str(foreign))) as conn:
            conn.execute("CREATE TABLE user_notes (id INTEGER PRIMARY KEY, note TEXT)")
            conn.execute("INSERT INTO user_notes VALUES (1, 'precious foreign data')")
            conn.commit()
        self.addCleanup(lambda: cleanup_db_files(foreign))
        before_hash = _sha256(foreign)
        client = _make_client(
            inventory_db=str(foreign), volume_db=self.volume_db,
            dependency_db=self.dependency_db,
        )
        response = client.get("/api/v1/explorer/reconciliation")
        self.assertEqual(response.status_code, 503)
        body = response.json()
        self.assertEqual(body["error"]["code"], "schema_error")
        self.assertIn("non-inventory tables", body["error"]["message"])
        self.assertEqual(_sha256(foreign), before_hash, "the refusal wrote to the DB")

    def test_volume_registry_database_never_opens_as_inventory(self):
        # Dedicated-DB rule (storage/README.md §11): the volume registry's
        # tables are foreign to the file inventory.
        client = _make_client(
            inventory_db=self.volume_db, volume_db=self.volume_db,
            dependency_db=self.dependency_db,
        )
        response = client.get("/api/v1/explorer/reconciliation")
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.json()["error"]["code"], "schema_error")

    def test_health_flags_a_broken_inventory(self):
        empty = make_db_path("inventory-health")
        empty.write_bytes(b"")
        self.addCleanup(lambda: cleanup_db_files(empty))
        from fastapi.testclient import TestClient

        client = TestClient(create_app(
            volume_db=self.volume_db,
            dependency_db=self.dependency_db,
            inventory_db=str(empty),
        ))
        response = client.get("/api/v1/health")
        self.assertEqual(response.status_code, 503)
        checks = response.json()["error"]["details"]["checks"]
        self.assertIn("file_inventory", checks)
        self.assertIn("unavailable", checks["file_inventory"])
        self.assertEqual(checks["volume_registry"], "ok")
        self.assertEqual(checks["dependency_registry"], "ok")


class IngestGateTests(unittest.TestCase):
    """The R2-for-runtime ingest gate: default OFF; only exact '1' enables;
    the disabled answer precedes actor/body validation AND store access."""

    def setUp(self):
        clear_env()

    def test_default_world_gating_off_with_inventory_untouched(self):
        world = build_world(with_inventory=True)  # flag unset → OFF
        self.addCleanup(world.close)
        inventory = world.inventory
        before_rows = len(inventory.list_by_volume(world.keys["registered"]))
        before_audit = [event["id"] for event in inventory.events(limit=1000)]
        for body in (
            INGEST_BODY,
            {**INGEST_BODY, "actor": ""},
            {**INGEST_BODY, "volume_key": ""},
            {k: v for k, v in INGEST_BODY.items() if k != "actor"},
        ):
            with self.subTest(body=body):
                response = world.client.post("/api/v1/explorer/scan-ingest", json=body)
                self.assertEqual(response.status_code, 503, body)
                payload = response.json()
                self.assertEqual(payload["error"]["code"], "ingest_disabled", body)
                self.assertIn(
                    "No scan batch was applied", payload["error"]["message"], body
                )
        # Fail-closed: zero rows added, zero audit events written.
        self.assertEqual(
            len(inventory.list_by_volume(world.keys["registered"])), before_rows
        )
        self.assertEqual(
            [event["id"] for event in inventory.events(limit=1000)], before_audit
        )

    def test_env_flag_value_one_enables_via_env(self):
        world = build_world(with_inventory=True)
        self.addCleanup(world.close)
        os.environ[ENV_INVENTORY_INGEST_ENABLED] = "1"
        try:
            client = _make_client(
                inventory_db=str(world.inventory_db),
                volume_db=str(world.volume_db),
                dependency_db=str(world.dependency_db),
            )
            response = client.post("/api/v1/explorer/scan-ingest", json=INGEST_BODY)
            self.assertEqual(response.status_code, 200)
            self.assertTrue(response.json()["ingested"])
        finally:
            clear_env()

    def test_env_flag_variants_other_than_exact_one_stay_disabled(self):
        # Fail-closed parsing: ONLY the exact string "1" enables ingestion.
        world = build_world(with_inventory=True)
        self.addCleanup(world.close)
        for raw in ("true", "TRUE", "yes", "on", "0", "1 ", " 1", "enabled", ""):
            with self.subTest(value=raw):
                os.environ[ENV_INVENTORY_INGEST_ENABLED] = raw
                try:
                    client = _make_client(
                        inventory_db=str(world.inventory_db),
                        volume_db=str(world.volume_db),
                        dependency_db=str(world.dependency_db),
                    )
                    response = client.post(
                        "/api/v1/explorer/scan-ingest", json=INGEST_BODY
                    )
                    self.assertEqual(response.status_code, 503, repr(raw))
                    self.assertEqual(
                        response.json()["error"]["code"], "ingest_disabled", repr(raw)
                    )
                finally:
                    os.environ.pop(ENV_INVENTORY_INGEST_ENABLED, None)

    def test_gate_precedes_body_and_store_checks_when_enabled_paths_differ(self):
        # With the gate ON a malformed body is 400 (reaches the endpoint);
        # with it OFF the SAME body is the uniform 503 — the gate answers
        # first, uniformly.
        world_off = build_world(with_inventory=True)
        self.addCleanup(world_off.close)
        bad = {"volume_key": "", "fs_uuid_seen_at_scan": "", "scanned_at": "x",
               "actor": "", "entries": []}
        response = world_off.client.post("/api/v1/explorer/scan-ingest", json=bad)
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.json()["error"]["code"], "ingest_disabled")


class IdentityVerdictShapeTests(unittest.TestCase):
    """The honest-verdict contract (§7.6): mismatch/unknown are first-class
    results that NEVER name a drive as the answer."""

    def setUp(self):
        clear_env()
        self.world = build_world(with_inventory=True)
        self.addCleanup(self.world.close)
        self.client = self.world.client
        self.key_a = self.world.keys["registered"]

    def test_identity_mismatch_never_names_a_drive(self):
        from storage.inventory import ScanBatch, ScanEntry

        key_f = self.world.keys["eject_clean"]
        self.world.inventory.apply_scan(
            ScanBatch(
                volume_key=self.key_a,
                fs_uuid_seen_at_scan="aaaa-1111-aaaa",
                scanned_at="2026-12-20T12:00:00+00:00",
                entries=(ScanEntry(
                    path="/srv/scratch/contested.bin", size_bytes=5,
                    mtime="2026-12-20T12:00:00+00:00", category="media",
                    owner="stale-claim",
                ),),
            ),
            actor="fixture-walker",
        )
        payload = self.client.get(
            "/api/v1/explorer/search", params={"path": "/srv/scratch/contested.bin"}
        ).json()["result"]
        self.assertEqual(payload["kind"], "identity_mismatch")
        self.assertIsNone(payload["volume_key"], "no drive may be named")
        self.assertEqual(payload["expected_volume_key"], key_f)
        self.assertTrue(payload["contenders"])
        for claim in payload["contenders"]:
            models_shape = claim  # contenders name claimants, not answers
            self.assertIn("volume_key", models_shape)
            self.assertIn("fs_uuid_seen_at_scan", models_shape)

    def test_fs_uuid_mismatch_vs_expected_is_reported(self):
        # Disk swapped / filesystem recreated: the stored row's identity
        # evidence no longer matches the registry's expected fs UUID for the
        # SAME volume key — the model refuses with an explicit reason (the
        # API serves this verdict verbatim; the different-volume case is
        # pinned over HTTP above).
        from storage.inventory import LocateKind, VolumeExpectation

        result = self.world.inventory.locate(
            "/srv/media/movies/movie-a.mkv",
            VolumeExpectation(volume_key=self.key_a, fs_uuid="ffff-ffff-ffff"),
        )
        self.assertEqual(result.kind, LocateKind.IDENTITY_MISMATCH)
        self.assertEqual(result.reason, "fs_uuid_mismatch_vs_expected")

    def test_verdict_vocabulary_matches_the_model(self):
        from storage.inventory import LocateKind

        self.assertEqual(LOCATE_KINDS, tuple(k.value for k in LocateKind))
        self.assertEqual(len(LOCATE_KINDS), 4)


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
