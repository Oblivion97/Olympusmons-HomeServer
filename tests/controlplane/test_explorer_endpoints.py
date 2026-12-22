"""Explorer endpoint behavior tests (SPR2-A0-06, §7.6/§7.7): TestClient +
fixture DBs seeded through the inventory model's PUBLIC ``apply_scan`` API.

Covers: the file-to-drive search (registry-backed expectation, verdicts
served honestly), list-by-volume, the reconciliation summary (audit-sourced),
and the R2-gated scan ingest (enabled flows; the gate itself is pinned in
``test_explorer_fail_closed.py`` and the route-safety test).
"""

from __future__ import annotations

import unittest

from controlplane import models

from _fixtures import build_world, clear_env


class ExplorerSearchEndpointTests(unittest.TestCase):
    """GET /api/v1/explorer/search — the §7.6 file-to-drive answer."""

    def setUp(self):
        clear_env()
        self.world = build_world(with_inventory=True)
        self.addCleanup(self.world.close)
        self.client = self.world.client
        self.key_a = self.world.keys["registered"]

    def test_ok_verdict_carries_registry_display_fields(self):
        response = self.client.get(
            "/api/v1/explorer/search", params={"path": "/srv/media/movies/movie-a.mkv"}
        )
        self.assertEqual(response.status_code, 200)
        payload = response.json()
        models.ExplorerSearchResponse.model_validate(payload)
        result = payload["result"]
        self.assertEqual(result["kind"], "ok")
        self.assertEqual(result["reason"], "identity_verified")
        self.assertEqual(result["volume_key"], self.key_a)
        self.assertEqual(result["expected_volume_key"], self.key_a)
        # §7.6 display fields come from the VOLUME REGISTRY via volume_key:
        self.assertEqual(result["volume"]["friendly_name"], "Media Drive Alpha")
        self.assertEqual(result["volume"]["mount_point"], "/srv/media")
        self.assertEqual(result["volume"]["fs_uuid"], "aaaa-1111-aaaa")
        self.assertEqual(result["volume"]["state"], "registered")
        # The record mirrors the inventory row (to_dict field set):
        models.FileRecordModel.model_validate(result["record"])
        self.assertEqual(result["record"]["path"], "/srv/media/movies/movie-a.mkv")
        self.assertEqual(result["record"]["category"], "media")
        self.assertNotIn("Traceback", response.text)

    def test_expectation_is_registry_backed_not_inventory_backed(self):
        # The API resolves the expected identity from the volume REGISTRY
        # (find_by_mount), then hands it to locate() — prove it by checking
        # that the answer equals the model's own locate() with the same
        # expectation (the contract boundary the brief mandates).
        from storage.inventory import VolumeExpectation

        record = self.world.registry.find_by_key(self.key_a)
        expectation = VolumeExpectation(
            volume_key=record.volume_key, fs_uuid=record.fs_uuid
        )
        expected = self.world.inventory.locate(
            "/srv/media/movies/movie-b.mkv", expectation
        )
        payload = self.client.get(
            "/api/v1/explorer/search", params={"path": "/srv/media/movies/movie-b.mkv"}
        ).json()["result"]
        self.assertEqual(payload["kind"], expected.kind.value)
        self.assertEqual(
            payload["contenders"],
            [claim.to_dict() for claim in expected.contenders],
        )
        self.assertEqual(payload["record"], expected.record.to_dict())

    def test_file_path_resolves_through_the_mount_point_prefix(self):
        # A file path is NOT itself a mount point: the API walks the parent
        # directories until the registry's expected mount point resolves.
        payload = self.client.get(
            "/api/v1/explorer/search", params={"path": "/srv/media/movies/movie-b.mkv"}
        ).json()["result"]
        self.assertEqual(payload["kind"], "ok")
        self.assertEqual(payload["volume"]["mount_point"], "/srv/media")

    def test_not_found_verdict_is_honest(self):
        payload = self.client.get(
            "/api/v1/explorer/search", params={"path": "/srv/media/missing.mkv"}
        ).json()["result"]
        self.assertEqual(payload["kind"], "not_found")
        self.assertEqual(payload["reason"], "no_inventory_row_for_path")
        self.assertIsNone(payload["record"])
        self.assertIsNone(payload["volume_key"])
        # The expected volume's display info is still attached (no drive is
        # NAMED as the answer, but the expectation is not hidden either).
        self.assertEqual(payload["volume"]["volume_key"], self.key_a)

    def test_identity_unknown_verdict_when_registry_has_no_fs_uuid(self):
        # identity_unknown requires a registry row whose fs_uuid is NULL AND
        # a resolvable mount point. Volume C's registry row carries an fs
        # UUID (discovery), so this test registers a PARTITION-UUID-ONLY
        # volume (no fs UUID — the registry's own priority model) via the
        # public record_discovery/transition APIs, seeds an inventory row
        # under its mount tree, and expects the fail-closed refusal.
        from storage.discovery import DiscoveredVolume
        from storage.identity import VolumeIdentity
        from storage.inventory import ScanBatch, ScanEntry

        discovered = DiscoveredVolume(
            identity=VolumeIdentity(
                fs_uuid=None,
                partition_uuid="part-nofsid-01",
                serial="SER-FIX-000G",
                wwn=None,
                fstype="ext4",
                label="No FsId Drive Golf",
                device_hint="/dev/sdg1",
            ),
            device_path="/dev/sdg1",
            size_bytes=1_000_000_000,
            fstype="ext4",
            label="No FsId Drive Golf",
            mount_points=(),
            mounts_root=False,
            mount_observed=True,
            source="lsblk",
        )
        record_g, _created = self.world.registry.record_discovery(
            discovered, actor="fixture-operator"
        )
        self.assertIsNone(record_g.fs_uuid, "fixture premise: no fs UUID")
        self.world.registry.transition(
            record_g.volume_key, "request_registration", actor="fixture-operator"
        )
        self.world.registry.transition(
            record_g.volume_key, "approve", actor="fixture-operator",
            friendly_name="No FsId Drive Golf", mount_point="/srv/golf",
            capacity_bytes=1_000_000_000,
        )
        self.world.inventory.apply_scan(
            ScanBatch(
                volume_key=record_g.volume_key,
                fs_uuid_seen_at_scan="part-nofsid-01",
                scanned_at="2026-12-20T12:00:00+00:00",
                entries=(ScanEntry(
                    path="/srv/golf/own-file.txt", size_bytes=10,
                    mtime="2026-12-20T12:00:00+00:00", category="system",
                    owner="golf-owner",
                ),),
            ),
            actor="fixture-walker",
        )
        payload = self.client.get(
            "/api/v1/explorer/search", params={"path": "/srv/golf/own-file.txt"}
        ).json()["result"]
        self.assertEqual(payload["kind"], "identity_unknown")
        self.assertEqual(payload["reason"], "expected_identity_has_no_fs_uuid")
        # No drive is NAMED as the answer (volume_key stays null — the scan
        # evidence could not be verified); the EXPECTED volume's display
        # info is attached for the reconciliation UI, honestly marked with
        # fs_uuid: null.
        self.assertIsNone(payload["volume_key"])
        self.assertIsNotNone(payload["volume"])
        self.assertIsNone(payload["volume"]["fs_uuid"])
        self.assertEqual(payload["volume"]["friendly_name"], "No FsId Drive Golf")
        self.assertEqual(payload["expected_volume_key"], record_g.volume_key)

    def test_identity_mismatch_when_a_different_volume_claims_the_path(self):
        # The §8 same-path/different-volume case: the stale inventory row
        # records volume A's identity at a path under volume F's mount tree
        # (simulating a disk swap at /srv/scratch) — the claiming volume
        # differs from the expected one → explicit mismatch, never a guessed
        # drive. The expected volume's info is attached; the WRONG drive is
        # never named as the answer.
        from storage.inventory import ScanBatch, ScanEntry

        key_f = self.world.keys["eject_clean"]
        self.world.inventory.apply_scan(
            ScanBatch(
                volume_key=self.key_a,
                fs_uuid_seen_at_scan="aaaa-1111-aaaa",
                scanned_at="2026-12-20T12:00:00+00:00",
                entries=(ScanEntry(
                    path="/srv/scratch/swap-target.bin", size_bytes=5,
                    mtime="2026-12-20T12:00:00+00:00", category="media",
                    owner="stale-claim",
                ),),
            ),
            actor="fixture-walker",
        )
        payload = self.client.get(
            "/api/v1/explorer/search", params={"path": "/srv/scratch/swap-target.bin"}
        ).json()["result"]
        self.assertEqual(payload["kind"], "identity_mismatch")
        self.assertEqual(payload["reason"], "path_belongs_to_different_volume")
        self.assertEqual(payload["expected_volume_key"], key_f)
        # The model does NOT name the claiming volume as the answer's
        # volume_key (contenders carry it) — the lookup never guesses.
        self.assertIsNone(payload["volume_key"])
        contenders = payload["contenders"]
        self.assertEqual(len(contenders), 1)
        self.assertEqual(contenders[0]["volume_key"], self.key_a)
        models.VolumeClaimModel.model_validate(contenders[0])
        # The EXPECTED volume's display info is attached (what should be
        # there) — never the claiming (wrong) drive as the answer.
        self.assertEqual(payload["volume"]["volume_key"], key_f)
        self.assertEqual(payload["volume"]["friendly_name"], "Scratch Drive Foxtrot")

    def test_malformed_paths_are_structured_400(self):
        cases = [
            ("", "empty path"),
            ("   ", "blank path"),
            ("srv/media/relative.mkv", "relative path"),
        ]
        for raw, label in cases:
            with self.subTest(case=label):
                response = self.client.get(
                    "/api/v1/explorer/search", params={"path": raw}
                )
                self.assertEqual(response.status_code, 400, label)
                body = response.json()
                self.assertEqual(body["error"]["code"], "validation_error", label)
                self.assertNotIn("Traceback", response.text)

    def test_path_outside_any_registered_mount_is_404_unknown_volume(self):
        response = self.client.get(
            "/api/v1/explorer/search", params={"path": "/nowhere/file.mkv"}
        )
        self.assertEqual(response.status_code, 404)
        body = response.json()
        self.assertEqual(body["error"]["code"], "unknown_volume")
        self.assertIn("expectation", body["error"]["message"])

    def test_missing_query_parameter_is_bad_request(self):
        response = self.client.get("/api/v1/explorer/search")
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json()["error"]["code"], "bad_request")

    def test_backslash_path_is_validation_error(self):
        response = self.client.get(
            "/api/v1/explorer/search", params={"path": r"\srv\media\x.mkv"}
        )
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json()["error"]["code"], "validation_error")


class ExplorerVolumeFilesEndpointTests(unittest.TestCase):
    """GET /api/v1/explorer/volume/{volume_key}/files — the §7.7 view."""

    def setUp(self):
        clear_env()
        self.world = build_world(with_inventory=True)
        self.addCleanup(self.world.close)
        self.client = self.world.client
        self.key_a = self.world.keys["registered"]

    def test_list_by_volume_with_registry_display_fields(self):
        response = self.client.get(f"/api/v1/explorer/volume/{self.key_a}/files")
        self.assertEqual(response.status_code, 200)
        payload = response.json()
        models.ExplorerFileListResponse.model_validate(payload)
        self.assertEqual(payload["count"], 5)
        self.assertEqual(payload["volume"]["volume_key"], self.key_a)
        self.assertEqual(payload["volume"]["friendly_name"], "Media Drive Alpha")
        paths = [record["path"] for record in payload["files"]]
        self.assertEqual(paths, sorted(paths), "list_by_volume contract: sorted by path")
        expected = [record.to_dict() for record in self.world.inventory.list_by_volume(self.key_a)]
        self.assertEqual(payload["files"], expected)

    def test_category_filter_vocabulary_is_served_verbatim(self):
        payload = self.client.get(f"/api/v1/explorer/volume/{self.key_a}/files").json()
        for record in payload["files"]:
            self.assertIn(record["category"], models.FILE_CATEGORIES)

    def test_unknown_volume_key_is_not_an_error_but_honestly_null(self):
        # §7.6 forbids guessing identity: an unlisted key serves volume null
        # with zero rows — the shape stays valid (C5).
        response = self.client.get("/api/v1/explorer/volume/fs:ghost/files")
        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertIsNone(payload["volume"])
        self.assertEqual(payload["count"], 0)
        self.assertEqual(payload["files"], [])
        models.ExplorerFileListResponse.model_validate(payload)

    def test_reads_are_not_audited(self):
        # storage/README.md §11: reads are not audited (polling stays out of
        # the audit trail).
        before = len(self.world.inventory.events(limit=1000))
        self.client.get(f"/api/v1/explorer/volume/{self.key_a}/files")
        self.client.get("/api/v1/explorer/reconciliation")
        self.client.get(
            "/api/v1/explorer/search", params={"path": "/srv/media/movies/movie-a.mkv"}
        )
        self.assertEqual(len(self.world.inventory.events(limit=1000)), before)


class ExplorerReconciliationEndpointTests(unittest.TestCase):
    """GET /api/v1/explorer/reconciliation — the §7.7 summary."""

    def setUp(self):
        clear_env()
        self.world = build_world(with_inventory=True)
        self.addCleanup(self.world.close)
        self.client = self.world.client
        self.key_a = self.world.keys["registered"]

    def test_latest_scan_summary_serves_counts_and_drift(self):
        response = self.client.get("/api/v1/explorer/reconciliation")
        self.assertEqual(response.status_code, 200)
        payload = response.json()
        models.ExplorerReconciliationResponse.model_validate(payload)
        report = payload["report"]
        self.assertIsNotNone(report)
        self.assertEqual(payload["source"], "inventory_scan_applied audit event")
        self.assertEqual(report["volume_key"], self.key_a)
        self.assertEqual(report["counts"], {"new": 1, "changed": 0, "unchanged": 4, "missing": 0})
        self.assertEqual(report["scan_entry_count"], 5)
        self.assertEqual(report["inventory_row_count"], 4)
        self.assertEqual(report["scanned_at"], "2026-12-20T13:00:00+00:00")
        self.assertEqual(report["note"], "fixture second scan")
        for verdict in report["drift"]:
            models.ScanVerdictModel.model_validate(verdict)

    def test_no_scan_ever_applied_is_report_null(self):
        # A fresh inventory (schema created, zero ingests): honest unknown,
        # not a fabricated zero report (C5).
        from controlplane.app import create_app
        from fastapi.testclient import TestClient

        from _fixtures import cleanup_db_files, make_db_path

        empty_db = make_db_path("inventory-empty")
        self.addCleanup(lambda: cleanup_db_files(empty_db))
        from storage.inventory import FileInventory

        FileInventory(str(empty_db))  # the owning service creates the schema
        client = TestClient(create_app(
            volume_db=str(self.world.volume_db),
            dependency_db=str(self.world.dependency_db),
            inventory_db=str(empty_db),
        ))
        response = client.get("/api/v1/explorer/reconciliation")
        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertIsNone(payload["report"])
        self.assertIsNone(payload["source"])
        models.ExplorerReconciliationResponse.model_validate(payload)


class ExplorerScanIngestEndpointTests(unittest.TestCase):
    """POST /api/v1/explorer/scan-ingest with the R2 gate ENABLED (the gate
    itself is pinned in test_explorer_fail_closed.py)."""

    def setUp(self):
        clear_env()
        self.world = build_world(
            with_inventory=True, inventory_ingest_enabled=True
        )
        self.addCleanup(self.world.close)
        self.client = self.world.client
        self.key_a = self.world.keys["registered"]

    def _batch(self, entries, **overrides):
        body = {
            "volume_key": self.key_a,
            "fs_uuid_seen_at_scan": "aaaa-1111-aaaa",
            "scanned_at": "2026-12-20T14:00:00+00:00",
            "actor": "walker-admin",
            "entries": entries,
        }
        body.update(overrides)
        return body

    def test_ingest_applies_the_batch_and_returns_the_reconciliation(self):
        entries = [
            {"path": "/srv/media/movies/movie-a.mkv", "size_bytes": 4_000_000_000,
             "mtime": "2026-12-20T12:00:00+00:00", "category": "media",
             "owner": "media-library"},
            {"path": "/srv/media/movies/brand-new.mkv", "size_bytes": 99,
             "mtime": "2026-12-20T14:00:00+00:00", "category": "media",
             "owner": "media-library"},
        ]
        response = self.client.post("/api/v1/explorer/scan-ingest", json=self._batch(entries))
        self.assertEqual(response.status_code, 200)
        payload = response.json()
        models.ScanIngestResponse.model_validate(payload)
        self.assertTrue(payload["ingested"])
        self.assertEqual(payload["volume_key"], self.key_a)
        reconciliation = payload["reconciliation"]
        self.assertEqual(reconciliation["counts"], {"new": 1, "changed": 0, "unchanged": 1, "missing": 4})
        self.assertEqual(reconciliation["volume_key"], self.key_a)
        # The scan NEVER deletes: missing rows stay in the inventory.
        paths = [r.path for r in self.world.inventory.list_by_volume(self.key_a)]
        self.assertIn("/srv/media/movies/brand-new.mkv", paths)
        self.assertEqual(len(paths), 6)  # 5 seeded + 1 new (missing kept)
        # An audit event was written by the model:
        events = self.world.inventory.events(category="inventory", limit=1)
        self.assertEqual(events[0]["event"], "inventory_scan_applied")

    def test_empty_batch_is_a_valid_listing_marks_all_missing(self):
        response = self.client.post("/api/v1/explorer/scan-ingest", json=self._batch([]))
        self.assertEqual(response.status_code, 200)
        counts = response.json()["reconciliation"]["counts"]
        self.assertEqual(counts["missing"], 5)
        self.assertEqual(counts["new"], 0)
        # ...and the rows are still there (never deleted by a scan):
        self.assertEqual(len(self.world.inventory.list_by_volume(self.key_a)), 5)

    def test_duplicate_paths_in_batch_refused_400(self):
        entry = {"path": "/srv/media/dup.mkv", "size_bytes": 1,
                 "mtime": "2026-12-20T14:00:00+00:00", "category": "media",
                 "owner": "x"}
        response = self.client.post(
            "/api/v1/explorer/scan-ingest",
            json=self._batch([entry, dict(entry, size_bytes=2)]),
        )
        self.assertEqual(response.status_code, 400)
        body = response.json()
        self.assertEqual(body["error"]["code"], "validation_error")
        self.assertIn("duplicate", body["error"]["message"].lower())
        self.assertNotIn("Traceback", response.text)

    def test_identity_evidence_change_vs_stored_rows_refused_400(self):
        # Fail-closed: a batch claiming a DIFFERENT fs UUID for the same
        # volume key contradicts the stored rows — refused with zero writes.
        before = [e["id"] for e in self.world.inventory.events(limit=1000)]
        response = self.client.post(
            "/api/v1/explorer/scan-ingest",
            json=self._batch([], fs_uuid_seen_at_scan="dead-beef-dead"),
        )
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json()["error"]["code"], "validation_error")
        self.assertIn("identity", response.json()["error"]["message"].lower())
        self.assertEqual(
            [e["id"] for e in self.world.inventory.events(limit=1000)], before,
            "the refusal must be zero-write",
        )

    def test_unknown_volume_key_batch_is_accepted_as_data(self):
        # The inventory is decoupled from the registry (dedicated DBs); the
        # batch contract validates DATA only. The registry cross-reference
        # is the read-side identity rule (locate), not an ingest gate.
        response = self.client.post(
            "/api/v1/explorer/scan-ingest",
            json=self._batch([], volume_key="fs:never-registered"),
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.json()["reconciliation"]["volume_key"], "fs:never-registered"
        )

    def test_batch_contract_violations_are_400(self):
        cases = [
            (self._batch([{
                "path": "relative/nope.mkv", "size_bytes": 1,
                "mtime": "2026-12-20T14:00:00+00:00", "category": "media",
                "owner": "x"}]), "relative path"),
            (self._batch([{
                "path": "/srv/media/../etc/passwd", "size_bytes": 1,
                "mtime": "2026-12-20T14:00:00+00:00", "category": "media",
                "owner": "x"}]), "traversal path"),
            (self._batch([{
                "path": "/srv/media/x.mkv", "size_bytes": 1,
                "mtime": "2026-12-20T14:00:00+00:00", "category": "other",
                "owner": "x"}]), "bad category"),
            (self._batch([{
                "path": "/srv/media/x.mkv", "size_bytes": -5,
                "mtime": "2026-12-20T14:00:00+00:00", "category": "media",
                "owner": "x"}]), "negative size"),
            (self._batch([], scanned_at="not-a-timestamp"), "bad timestamp"),
            (self._batch([], actor=""), "blank actor"),
            (self._batch([], fs_uuid_seen_at_scan=""), "blank fs uuid"),
        ]
        for body, label in cases:
            with self.subTest(case=label):
                response = self.client.post("/api/v1/explorer/scan-ingest", json=body)
                self.assertIn(response.status_code, {400}, label)
                self.assertIn(
                    response.json()["error"]["code"],
                    {"validation_error", "bad_request"}, label,
                )
                self.assertNotIn("Traceback", response.text)

    def test_unknown_field_in_body_is_bad_request(self):
        response = self.client.post(
            "/api/v1/explorer/scan-ingest",
            json=self._batch([], unexpected_field=True),
        )
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json()["error"]["code"], "bad_request")

    def test_junk_body_is_bad_request(self):
        response = self.client.post(
            "/api/v1/explorer/scan-ingest",
            content=b"not-an-object",
            headers={"content-type": "application/json"},
        )
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json()["error"]["code"], "bad_request")


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
