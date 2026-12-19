"""Unit tests for the safe-eject coordinator (SPR2-A2-01, ARCHITECTURE §7.8).

Covers: request/scan/classify/decide/authorize, blocking by every §7.9
dependency category, unknown-probe fail-closed blocking, the
resolvable → resolved → authorized happy path, the lsof open-file probe
parsing + degradation, and the data-only authorization token guard.
No test spawns a real process or touches a real device.
"""

from __future__ import annotations

import json
import sqlite3
import tempfile
import unittest
import uuid
from datetime import datetime, timezone
from pathlib import Path

from storage.adapter import CommandResult, LinuxCommandRunner
from storage.dependencies import (
    DEPENDENCY_CATEGORIES,
    DependencyRecord,
    DependencyRegistry,
    ValidationError,
)
from storage.discovery import DiscoveredVolume
from storage.eject import (
    Classification,
    EjectAuthorization,
    EjectCoordinator,
    EjectDecision,
    EjectError,
    EjectRefused,
    EjectReason,
    EjectScanReport,
    LinuxOpenFileProbe,
    OpenFileProbe,
    OpenFileProbeError,
    ProbeFailure,
    classify_dependency,
)
from storage.identity import VolumeIdentity
from storage.registry import StorageRegistry


def make_test_db_path(prefix):
    workspace_tmp = Path(__file__).resolve().parent.parent.parent / "tmp" / "spr2-a2-01-tests"
    token = uuid.uuid4().hex[:12]
    try:
        workspace_tmp.mkdir(parents=True, exist_ok=True)
        return workspace_tmp / f"{prefix}-{token}.sqlite3"
    except OSError:
        return Path(tempfile.gettempdir()) / f"olympus-{prefix}-{token}.sqlite3"


VOLUME_KEY = "fs:aaaa1111bbbb2222"  # stable_key of fs_uuid aaaa-1111-bbbb-2222
NOW = "2026-12-20T10:00:00+00:00"


def make_discovered_volume():
    return DiscoveredVolume(
        identity=VolumeIdentity(
            fs_uuid="aaaa-1111-bbbb-2222",
            partition_uuid="part-0001-01",
            serial="SER-TEST-0001",
            wwn="0x5000000000000001",
            fstype="ext4",
            label="media-drive",
            device_hint="/dev/sdb1",
        ),
        device_path="/dev/sdb1",
        size_bytes=2000398931968,
        fstype="ext4",
        label="media-drive",
        mount_points=(),
        mounts_root=False,
        mount_observed=True,
        source="lsblk",
    )


class FakeProbe(OpenFileProbe):
    """Scriptable probe: returns fixed findings or raises a fixed error."""

    name = "fake"

    def __init__(self, findings=(), error=None):
        self.findings = tuple(findings)
        self.error = error
        self.calls = []

    def probe(self, volume_key, mount_point):
        self.calls.append((volume_key, mount_point))
        if self.error is not None:
            raise self.error
        return self.findings


def make_dependency(category="active_write", **overrides):
    defaults = dict(
        category=category,
        owner=f"owner-{category}",
        volume_key=VOLUME_KEY,
        status="ok",
        last_seen=NOW,
        path=f"/srv/media/{category}.ext",
        resolution_action="stop" if category in ("active_read", "active_write") else "reconfigure",
    )
    defaults.update(overrides)
    return DependencyRecord(**defaults)


class EjectTestBase(unittest.TestCase):
    def setUp(self):
        self.volume_db = make_test_db_path("eject-volumes")
        self.dep_db = make_test_db_path("eject-deps")
        self.paths = [self.volume_db, self.dep_db]
        self.registry = StorageRegistry(self.volume_db)
        self.dependencies = DependencyRegistry(self.dep_db)
        self.coordinator = EjectCoordinator(self.registry, self.dependencies)
        self._register_volume()

    def tearDown(self):
        for path in self.paths:
            for suffix in ("", "-journal", "-wal", "-shm"):
                candidate = Path(str(path) + suffix)
                if not candidate.exists():
                    continue
                last_error = None
                for _attempt in range(3):
                    try:
                        candidate.unlink()
                        last_error = None
                        break
                    except OSError as exc:
                        last_error = exc
                if last_error is not None:
                    self.fail(
                        f"cleanup failed for {candidate}: {last_error}"
                    )

    def _register_volume(self, state="registered", mount_point="/srv/media"):
        record, _ = self.registry.record_discovery(make_discovered_volume(), actor="scan")
        self.registry.transition(VOLUME_KEY, "request_registration", actor="admin")
        self.registry.transition(
            VOLUME_KEY,
            "approve",
            actor="admin",
            mount_point=mount_point,
            capacity_bytes=2_000_000_000_000,
        )
        if state == "eject_pending":
            self.registry.transition(VOLUME_KEY, "request_eject", actor="admin")
        return self.registry.get(VOLUME_KEY)

    def _add_dependency(self, **kwargs):
        record, _ = self.dependencies.add(make_dependency(**kwargs), actor="scanner")
        return record

    def _request(self):
        return self.coordinator.request_eject(VOLUME_KEY, actor="admin")


class ClassificationTests(unittest.TestCase):
    def test_resolved_dependency_never_blocks(self):
        record = make_dependency(resolved_at="2026-12-20T09:00:00+00:00")
        finding = classify_dependency(record)
        self.assertIs(finding.classification, Classification.RESOLVED)
        self.assertIsNone(finding.resolution_action)

    def test_unknown_status_classifies_unknown_fail_closed(self):
        finding = classify_dependency(make_dependency(status="unknown"))
        self.assertIs(finding.classification, Classification.UNKNOWN)
        self.assertIn("fail closed", finding.detail)

    def test_unknown_status_beats_resolution_stamp(self):
        """F-1 (SPR2-A8-01, Medium) classifier defense: a hostile record
        carrying BOTH status='unknown' and resolved_at must classify UNKNOWN
        (blocks eject), never RESOLVED.  Built via object.__setattr__ to
        bypass the construction guard, simulating a row written by a
        pre-fix caller or direct SQL."""
        hostile = make_dependency(status="unknown")
        object.__setattr__(hostile, "resolved_at", "2026-12-20T09:00:00+00:00")
        finding = classify_dependency(hostile)
        self.assertIs(finding.classification, Classification.UNKNOWN)
        self.assertIn("fail closed", finding.detail)

    def test_ok_with_action_is_resolvable(self):
        finding = classify_dependency(make_dependency(resolution_action="stop"))
        self.assertIs(finding.classification, Classification.RESOLVABLE)
        self.assertEqual(finding.resolution_action, "stop")

    def test_ok_without_action_is_blocker(self):
        finding = classify_dependency(make_dependency(resolution_action=None))
        self.assertIs(finding.classification, Classification.BLOCKER)
        self.assertIsNone(finding.resolution_action)

    def test_stale_activity_dependency_still_blocks(self):
        for category in ("active_read", "active_write"):
            finding = classify_dependency(
                make_dependency(category=category, status="stale")
            )
            self.assertIs(finding.classification, Classification.BLOCKER, category)
            self.assertIn("resolve or remove", finding.detail)

    def test_stale_passive_dependency_warns_only(self):
        for category in (
            "stored_content",
            "application_data",
            "service_reference",
            "system_reference",
        ):
            finding = classify_dependency(
                make_dependency(category=category, status="stale")
            )
            self.assertIs(finding.classification, Classification.WARN, category)


class RequestEjectTests(EjectTestBase):
    def test_request_marks_volume_eject_pending(self):
        record = self._request()
        self.assertEqual(record.state, "eject_pending")

    def test_request_is_idempotent_when_already_pending(self):
        self._request()
        again = self.coordinator.request_eject(VOLUME_KEY, actor="admin")
        self.assertEqual(again.state, "eject_pending")

    def test_request_refused_for_unregistered_volume_state(self):
        # Move to a state from which eject may not be requested.
        self.registry.transition(VOLUME_KEY, "mark_unavailable", actor="monitor")
        with self.assertRaises(EjectRefused) as ctx:
            self.coordinator.request_eject(VOLUME_KEY, actor="admin")
        codes = [r.code for r in ctx.exception.decision.reasons]
        self.assertIn("state_not_permitted", codes)
        refusal_events = self._events("eject_refused")
        self.assertEqual(len(refusal_events), 1)

    def test_request_refused_for_unknown_volume(self):
        with self.assertRaises(EjectRefused) as ctx:
            self.coordinator.request_eject("fs:does-not-exist", actor="admin")
        self.assertEqual(
            ctx.exception.decision.reasons[0].code, "volume_unknown"
        )

    def test_cancel_returns_volume_to_registered(self):
        self._request()
        record = self.coordinator.cancel_eject(VOLUME_KEY, actor="admin")
        self.assertEqual(record.state, "registered")

    def test_cancel_without_pending_state_refused(self):
        with self.assertRaises(EjectRefused):
            self.coordinator.cancel_eject(VOLUME_KEY, actor="admin")

    def _events(self, event):
        return [
            e for e in self.registry.events(category="eject") if e["event"] == event
        ]


class ScanTests(EjectTestBase):
    def test_scan_of_unknown_volume_refused(self):
        with self.assertRaises(EjectRefused):
            self.coordinator.scan("fs:does-not-exist", actor="admin")

    def test_scan_without_dependencies_is_empty(self):
        report = self.coordinator.scan(VOLUME_KEY, actor="admin")
        self.assertEqual(report.findings, ())
        self.assertEqual(report.probe_failures, ())
        self.assertEqual(report.volume_key, VOLUME_KEY)
        self.assertEqual(report.mount_point, "/srv/media")

    def test_scan_classifies_registry_dependencies(self):
        self._add_dependency(category="active_write")
        self._add_dependency(category="stored_content", resolution_action="migrate")
        report = self.coordinator.scan(VOLUME_KEY, actor="admin")
        kinds = {f.dependency.category: f.classification for f in report.findings}
        self.assertEqual(kinds["active_write"], Classification.RESOLVABLE)
        self.assertEqual(kinds["stored_content"], Classification.RESOLVABLE)

    def test_corrupted_unknown_resolved_row_fails_loudly(self):
        """F-1 (SPR2-A8-01) end-to-end: a dependency row combining
        status='unknown' with resolved_at (possible only from a pre-fix
        writer or direct SQL) can never be read into a RESOLVED
        classification — reading it fails loudly (fail closed: no scan
        report, hence no authorization is even representable)."""
        conn = sqlite3.connect(str(self.dep_db))
        try:
            conn.execute(
                """
                INSERT INTO dependencies
                       (volume_key, category, owner, path, status, last_seen,
                        resolution_action, resolved_at, created_at, updated_at)
                VALUES (?, 'active_write', 'ghost-writer', NULL, 'unknown',
                        '2026-12-20T09:00:00+00:00', NULL,
                        '2026-12-20T09:30:00+00:00',
                        '2026-12-20T09:00:00+00:00',
                        '2026-12-20T09:30:00+00:00')
                """,
                (VOLUME_KEY,),
            )
            conn.commit()
        finally:
            conn.close()
        # Worst case setup: the eject workflow is otherwise clean and pending.
        self.coordinator.request_eject(VOLUME_KEY, actor="admin")
        # Pre-fix this scan returned a RESOLVED finding and authorize()
        # minted a false authorization; post-fix the corrupted row fails
        # loudly (fail closed — no scan report, no authorization).
        with self.assertRaises(ValidationError):
            self.coordinator.scan(VOLUME_KEY, actor="admin")
        with self.assertRaises(ValidationError):
            self.coordinator.authorize(VOLUME_KEY, actor="admin")

    def test_scan_includes_fresh_probe_findings(self):
        probe = FakeProbe(
            findings=[make_dependency(category="active_read", owner="pid:9:vlc")]
        )
        coordinator = EjectCoordinator(
            self.registry, self.dependencies, probes=[probe]
        )
        report = coordinator.scan(VOLUME_KEY, actor="admin")
        self.assertEqual(len(probe.calls), 1)
        owners = [f.dependency.owner for f in report.findings]
        self.assertIn("pid:9:vlc", owners)

    def test_probe_failure_degrades_to_unknown_blocking(self):
        probe = FakeProbe(error=OpenFileProbeError("lsof missing (off-Linux)"))
        coordinator = EjectCoordinator(
            self.registry, self.dependencies, probes=[probe]
        )
        report = coordinator.scan(VOLUME_KEY, actor="admin")
        self.assertEqual(len(report.probe_failures), 1)
        self._request()
        decision = coordinator.decide(VOLUME_KEY, report)
        self.assertFalse(decision.authorized)
        self.assertIn(
            "probe_unavailable", [r.code for r in decision.reasons]
        )

    def test_probes_without_mount_point_fail_closed(self):
        """A registered volume with no recorded mount point: probes cannot
        run, so open-file status stays unknown (fail closed)."""
        no_mount = DiscoveredVolume(
            identity=VolumeIdentity(
                fs_uuid="cccc-3333-dddd-4444",
                partition_uuid="part-0002-01",
                serial="SER-TEST-0002",
                wwn="0x5000000000000002",
                fstype="ext4",
                label="bare-drive",
                device_hint="/dev/sdc1",
            ),
            device_path="/dev/sdc1",
            size_bytes=1_000_000_000_000,
            fstype="ext4",
            label="bare-drive",
            mount_points=(),
            mounts_root=False,
            mount_observed=True,
            source="lsblk",
        )
        self.registry.record_discovery(no_mount, actor="scan")
        self.registry.transition("fs:cccc3333dddd4444", "request_registration", actor="admin")
        self.registry.transition("fs:cccc3333dddd4444", "approve", actor="admin")
        probe = FakeProbe()
        coordinator = EjectCoordinator(
            self.registry, self.dependencies, probes=[probe]
        )
        report = coordinator.scan("fs:cccc3333dddd4444", actor="admin")
        self.assertEqual(len(report.probe_failures), 1)
        self.assertEqual(probe.calls, [])
        self.registry.transition("fs:cccc3333dddd4444", "request_eject", actor="admin")
        decision = coordinator.decide("fs:cccc3333dddd4444", report)
        self.assertFalse(decision.authorized)
        self.assertIn(
            "probe_unavailable", [r.code for r in decision.reasons]
        )


class DecideTests(EjectTestBase):
    def _pending_decision(self):
        self._request()
        report = self.coordinator.scan(VOLUME_KEY, actor="admin")
        return self.coordinator.decide(VOLUME_KEY, report)

    def test_authorized_when_pending_and_nothing_blocks(self):
        decision = self._pending_decision()
        self.assertTrue(decision.authorized)
        self.assertEqual(decision.reasons, ())
        self.assertEqual(decision.state, "eject_pending")

    def test_not_authorized_when_volume_not_pending(self):
        report = self.coordinator.scan(VOLUME_KEY, actor="admin")
        decision = self.coordinator.decide(VOLUME_KEY, report)
        self.assertFalse(decision.authorized)
        self.assertEqual(decision.reasons[0].code, "state_not_permitted")

    def test_blocker_blocks_with_machine_readable_reason(self):
        self._add_dependency(resolution_action=None)
        self._request()
        report = self.coordinator.scan(VOLUME_KEY, actor="admin")
        decision = self.coordinator.decide(VOLUME_KEY, report)
        self.assertFalse(decision.authorized)
        reason = decision.reasons[0]
        self.assertEqual(reason.code, "blocker_present")
        self.assertEqual(reason.category, "active_write")
        self.assertEqual(reason.owner, "owner-active_write")

    def test_unresolved_resolvable_blocks(self):
        self._add_dependency(resolution_action="stop")
        self._request()
        report = self.coordinator.scan(VOLUME_KEY, actor="admin")
        decision = self.coordinator.decide(VOLUME_KEY, report)
        self.assertFalse(decision.authorized)
        self.assertEqual(decision.reasons[0].code, "resolvable_unresolved")

    def test_unknown_dependency_blocks(self):
        self._add_dependency(status="unknown")
        self._request()
        report = self.coordinator.scan(VOLUME_KEY, actor="admin")
        decision = self.coordinator.decide(VOLUME_KEY, report)
        self.assertFalse(decision.authorized)
        self.assertEqual(decision.reasons[0].code, "unknown_dependency")

    def test_stale_passive_dependency_warns_but_does_not_block(self):
        self._add_dependency(category="stored_content", status="stale")
        decision = self._pending_decision()
        self.assertTrue(decision.authorized)
        self.assertEqual(len(decision.warnings), 1)
        self.assertEqual(decision.warnings[0].code, "stale_dependency")

    def test_decision_is_json_serializable(self):
        self._add_dependency(status="unknown")
        self._request()
        report = self.coordinator.scan(VOLUME_KEY, actor="admin")
        decision = self.coordinator.decide(VOLUME_KEY, report)
        payload = json.dumps(decision.to_dict())
        self.assertIn("unknown_dependency", payload)

    def test_decide_unknown_volume(self):
        report = EjectScanReport(volume_key="fs:ghost", mount_point=None)
        decision = self.coordinator.decide("fs:ghost", report)
        self.assertFalse(decision.authorized)
        self.assertEqual(decision.reasons[0].code, "volume_unknown")

    def test_decide_refuses_mismatched_scan_report(self):
        """F-3 (SPR2-A8-01): decide() cross-checks scan.volume_key against
        the eject target; a report from another volume never decides an
        eject (fail closed, machine-readable reason)."""
        self._request()
        foreign_scan = EjectScanReport(
            volume_key="fs:some-other-volume", mount_point="/elsewhere"
        )
        decision = self.coordinator.decide(VOLUME_KEY, foreign_scan)
        self.assertFalse(decision.authorized)
        self.assertIn(
            "scan_target_mismatch", [r.code for r in decision.reasons]
        )
        # a matching report still decides normally
        own_scan = self.coordinator.scan(VOLUME_KEY, actor="admin")
        self.assertTrue(self.coordinator.decide(VOLUME_KEY, own_scan).authorized)

    def test_volume_unknown_refusals_are_audited(self):
        """F-4 (SPR2-A8-01): volume_unknown refusals leave an eject_refused
        audit event, consistent with all other refusals (no volume row
        exists, so volume_id is None and the key travels in details)."""
        for step in (
            self.coordinator.request_eject,
            self.coordinator.cancel_eject,
            self.coordinator.scan,
            self.coordinator.authorize,
        ):
            with self.assertRaises(EjectRefused):
                step("fs:does-not-exist", actor="admin")
        events = self.registry.events(category="eject")
        refusals = [e for e in events if e["event"] == "eject_refused"]
        self.assertEqual(len(refusals), 4)
        for event in refusals:
            self.assertIsNone(event["volume_id"])
            self.assertEqual(event["details"]["volume_key"], "fs:does-not-exist")
            self.assertEqual(
                event["details"]["decision"]["reasons"][0]["code"],
                "volume_unknown",
            )


class CategoryBlockingTests(EjectTestBase):
    def test_every_category_blocks_eject_then_resolves_to_authorized(self):
        """§7.9: each of the six categories must block while active and
        clear the gate once resolved (resolvable→resolved→authorized)."""
        for category in DEPENDENCY_CATEGORIES:
            with self.subTest(category=category):
                dep_db = make_test_db_path("eject-deps-cat")
                self.paths.append(dep_db)
                deps = DependencyRegistry(dep_db)
                coordinator = EjectCoordinator(self.registry, deps)
                record, _ = deps.add(
                    make_dependency(category=category), actor="scanner"
                )
                self.coordinator.request_eject(VOLUME_KEY, actor="admin")
                report = coordinator.scan(VOLUME_KEY, actor="admin")
                decision = coordinator.decide(VOLUME_KEY, report)
                self.assertFalse(
                    decision.authorized,
                    f"category {category} did not block eject",
                )
                expected_code = (
                    "resolvable_unresolved"
                    if record.resolution_action
                    else "blocker_present"
                )
                self.assertEqual(decision.reasons[0].code, expected_code)
                # Admin resolves the dependency → final scan authorizes.
                deps.resolve(record.dependency_id, actor="admin")
                report = coordinator.scan(VOLUME_KEY, actor="admin")
                decision = coordinator.decide(VOLUME_KEY, report)
                self.assertTrue(decision.authorized, category)
                # (volume state stays eject_pending — no unmount happened)
                self.assertEqual(self.registry.get(VOLUME_KEY).state, "eject_pending")


class AuthorizeTests(EjectTestBase):
    def test_happy_path_resolvable_resolved_authorized(self):
        record = self._add_dependency(resolution_action="stop")
        self._request()
        with self.assertRaises(EjectRefused):
            self.coordinator.authorize(VOLUME_KEY, actor="admin")
        self.dependencies.resolve(record.dependency_id, actor="admin")
        authorization = self.coordinator.authorize(
            VOLUME_KEY, actor="admin", note="job stopped"
        )
        self.assertIsInstance(authorization, EjectAuthorization)
        self.assertTrue(authorization.decision.authorized)
        self.assertEqual(
            authorization.required_host_steps,
            (
                "flush_pending_writes",
                "sync_filesystem",
                "verify_no_open_files",
                "unmount",
                "confirm_safe_to_remove",
            ),
        )
        # The authorization is DATA ONLY: the volume is still eject_pending
        # and nothing in this package could have unmounted it.
        self.assertEqual(self.registry.get(VOLUME_KEY).state, "eject_pending")
        events = self.registry.events(category="eject")
        self.assertEqual(events[0]["event"], "eject_authorized")

    def test_authorize_requires_pending_state(self):
        with self.assertRaises(EjectRefused) as ctx:
            self.coordinator.authorize(VOLUME_KEY, actor="admin")
        self.assertEqual(
            ctx.exception.decision.reasons[0].code, "state_not_permitted"
        )

    def test_final_scan_blocks_authorization_and_audits_refusal(self):
        self._add_dependency(status="unknown")
        self._request()
        with self.assertRaises(EjectRefused) as ctx:
            self.coordinator.authorize(VOLUME_KEY, actor="admin")
        self.assertIn(
            "unknown_dependency",
            [r.code for r in ctx.exception.decision.reasons],
        )
        events = self.registry.events(category="eject")
        self.assertEqual(events[0]["event"], "eject_refused")
        self.assertFalse(events[0]["details"]["decision"]["authorized"])

    def test_off_linux_probe_degrades_to_fail_closed_block(self):
        """Documented degradation: lsof missing (off-Linux) → probe failure →
        unknown open-file status → eject BLOCKED, even with a clean registry."""
        class OffLinuxRunner:
            def run(self, argv, *, timeout_s=10.0):
                raise FileNotFoundError(2, "No such file or directory", argv[0])

        probe = LinuxOpenFileProbe(OffLinuxRunner())
        coordinator = EjectCoordinator(
            self.registry, self.dependencies, probes=[probe]
        )
        coordinator.request_eject(VOLUME_KEY, actor="admin")
        with self.assertRaises(EjectRefused) as ctx:
            coordinator.authorize(VOLUME_KEY, actor="admin")
        self.assertIn(
            "probe_unavailable",
            [r.code for r in ctx.exception.decision.reasons],
        )

    def test_authorization_is_not_representable_outside_the_coordinator(self):
        decision = EjectDecision(
            authorized=True, volume_key=VOLUME_KEY, state="eject_pending"
        )
        report = EjectScanReport(volume_key=VOLUME_KEY, mount_point="/srv/media")
        with self.assertRaises(EjectError):
            EjectAuthorization(
                authorization=object(),  # forged token
                volume_key=VOLUME_KEY,
                actor="attacker",
                created_at=NOW,
                decision=decision,
                scan=report,
            )

    def test_authorization_to_dict_excludes_token_and_is_json_safe(self):
        authorization = self._authorized()
        payload = json.dumps(authorization.to_dict())
        self.assertNotIn("authorization", json.loads(payload))
        self.assertIn("required_host_steps", json.loads(payload))

    def _authorized(self):
        self._request()
        return self.coordinator.authorize(VOLUME_KEY, actor="admin")


class CoordinatorConstructionTests(EjectTestBase):
    def test_rejects_wrong_registry_types(self):
        with self.assertRaises(TypeError):
            EjectCoordinator(self.dependencies, self.dependencies)
        with self.assertRaises(TypeError):
            EjectCoordinator(self.registry, self.registry)

    def test_rejects_non_probe_objects(self):
        with self.assertRaises(TypeError):
            EjectCoordinator(
                self.registry, self.dependencies, probes=[object()]
            )


LSOF_OUTPUT = (
    "p123\0cqbittorrent\0f3u\0n/srv/media/incomplete.iso\0"
    "p124\0cffmpeg\0f5r\0n/srv/media/movie.mkv\0"
    "p125\0cbash\0fcwd\0n/srv/media\0"
)


def fake_lsof_executor(argv, timeout_s):
    return CommandResult(argv=argv, exit_code=0, stdout=LSOF_OUTPUT, stderr="")


def failing_lsof_executor(argv, timeout_s):
    raise FileNotFoundError(2, "No such file or directory", argv[0])


class LsofProbeTests(unittest.TestCase):
    def setUp(self):
        self.probe = LinuxOpenFileProbe(
            LinuxCommandRunner(executor=fake_lsof_executor)
        )

    def test_probe_parses_lsof_fixture_into_findings(self):
        findings = self.probe.probe(VOLUME_KEY, "/srv/media")
        self.assertEqual(len(findings), 3)
        writer = findings[0]
        self.assertEqual(writer.category, "active_write")
        self.assertEqual(writer.owner, "pid:123:qbittorrent")
        self.assertEqual(writer.path, "/srv/media/incomplete.iso")
        self.assertEqual(writer.status, "ok")
        self.assertEqual(writer.volume_key, VOLUME_KEY)
        self.assertEqual(findings[1].category, "active_read")
        self.assertEqual(findings[1].resolution_action, "wait_or_stop")

    def test_special_handles_fail_closed_as_writers(self):
        findings = self.probe.probe(VOLUME_KEY, "/srv/media")
        cwd_finding = findings[2]
        self.assertEqual(cwd_finding.owner, "pid:125:bash")
        self.assertEqual(cwd_finding.category, "active_write")

    def test_missing_binary_degrades_to_probe_error(self):
        probe = LinuxOpenFileProbe(LinuxCommandRunner(executor=failing_lsof_executor))
        with self.assertRaises(OpenFileProbeError):
            probe.probe(VOLUME_KEY, "/srv/media")

    def test_off_linux_runner_wraps_command_unavailable(self):
        class OffLinuxRunner:
            def run(self, argv, *, timeout_s=10.0):
                raise RuntimeError("not a POSIX host")

        probe = LinuxOpenFileProbe(OffLinuxRunner())
        with self.assertRaises(OpenFileProbeError):
            probe.probe(VOLUME_KEY, "/srv/media")

    def test_non_zero_unexpected_exit_fails_the_probe(self):
        def executor(argv, timeout_s):
            return CommandResult(argv=argv, exit_code=2, stdout="", stderr="boom")

        probe = LinuxOpenFileProbe(LinuxCommandRunner(executor=executor))
        with self.assertRaises(OpenFileProbeError):
            probe.probe(VOLUME_KEY, "/srv/media")

    def test_exit_one_with_empty_output_means_no_open_files(self):
        def executor(argv, timeout_s):
            return CommandResult(argv=argv, exit_code=1, stdout="", stderr="")

        probe = LinuxOpenFileProbe(LinuxCommandRunner(executor=executor))
        self.assertEqual(probe.probe(VOLUME_KEY, "/srv/media"), ())

    def test_stderr_diagnostics_fail_the_probe_on_clean_exit(self):
        """F-2 (SPR2-A8-01, Medium): exit 0 with NON-EMPTY stderr is NOT a
        clean run — per-file stat errors and privilege-visibility limits
        (e.g. non-root vs hidepid) can coexist with exit 0/1 and empty
        stdout.  The probe must degrade to unknown (fail closed), never
        let this masquerade as 'no open files'."""
        def executor(argv, timeout_s):
            return CommandResult(
                argv=argv,
                exit_code=0,
                stdout="",
                stderr="lsof: warning: stat(/srv/media/x): No such file or directory",
            )

        probe = LinuxOpenFileProbe(LinuxCommandRunner(executor=executor))
        with self.assertRaises(OpenFileProbeError):
            probe.probe(VOLUME_KEY, "/srv/media")

    def test_stderr_diagnostics_fail_the_probe_on_exit_one(self):
        """F-2: exit 1 (lsof's 'none found') with stderr diagnostics is
        equally untrustworthy — probe failure, unknown, BLOCK."""
        def executor(argv, timeout_s):
            return CommandResult(
                argv=argv,
                exit_code=1,
                stdout="",
                stderr="lsof: can't open /srv/media: Permission denied",
            )

        probe = LinuxOpenFileProbe(LinuxCommandRunner(executor=executor))
        with self.assertRaises(OpenFileProbeError):
            probe.probe(VOLUME_KEY, "/srv/media")

    def test_empty_stderr_still_means_clean_run(self):
        """The F-2 rule must not over-block: genuinely clean runs (empty
        stderr) with exit 0/1 keep working."""
        def executor(argv, timeout_s):
            return CommandResult(
                argv=argv, exit_code=0, stdout="p1\0cvim\0f4r\0n/srv/media/a.mkv\0",
                stderr="   ",
            )

        probe = LinuxOpenFileProbe(LinuxCommandRunner(executor=executor))
        findings = probe.probe(VOLUME_KEY, "/srv/media")
        self.assertEqual(len(findings), 1)
        self.assertEqual(findings[0].category, "active_read")

    def test_malformed_output_fails_the_probe(self):
        def executor(argv, timeout_s):
            # an 'n' record without a preceding 'p' record
            return CommandResult(
                argv=argv, exit_code=0, stdout="n/srv/media/x\0", stderr=""
            )

        probe = LinuxOpenFileProbe(LinuxCommandRunner(executor=executor))
        with self.assertRaises(OpenFileProbeError):
            probe.probe(VOLUME_KEY, "/srv/media")

    def test_relative_mount_point_rejected(self):
        with self.assertRaises(OpenFileProbeError):
            self.probe.probe(VOLUME_KEY, "srv/media")


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
