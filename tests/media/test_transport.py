"""Tests for the control-transport interface (media/transport.py, SPR1-A4-02).

The FakeTransport is the shipped test double: it records every call in exact
order and keeps observable state. These tests pin the plan→transport mapping
(§9.2 actions), the deployment-tunable limit-vs-pause mapping, the §9.2 #4
backup-domain delegation, and the deterministic release path. No real client
exists here — qBittorrent/*arr wiring is Pi-gated deployment work.
"""

from __future__ import annotations

import dataclasses
import sys
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from media.throttling import build_throttling_plan  # noqa: E402
from media.transport import (  # noqa: E402
    ControlTransport,
    DEFAULT_DOWNLOAD_LIMIT_KBPS,
    FakeTransport,
    TransportError,
    TransportMapping,
    apply_plan,
    apply_release,
)
from tests_media_helpers import full_pressure_plan, allow_plan  # noqa: E402


class ApplyPlanTests(unittest.TestCase):
    def test_limit_mapping_default(self) -> None:
        log = apply_plan(full_pressure_plan(), FakeTransport())
        self.assertEqual(
            [c.method for c in log],
            [
                "limit_downloads",   # seeding first (§9.3 yield order)
                "limit_downloads",   # then media_downloads
                "defer_library_maintenance",
                "surface_rejection",
                "notify_admin",
            ],
        )
        self.assertEqual(log[0].args, (DEFAULT_DOWNLOAD_LIMIT_KBPS, "seeding"))
        self.assertEqual(log[1].args, (DEFAULT_DOWNLOAD_LIMIT_KBPS, "media_downloads"))

    def test_pause_mapping(self) -> None:
        log = apply_plan(
            full_pressure_plan(),
            FakeTransport(),
            TransportMapping(downloads_command="pause"),
        )
        self.assertEqual(
            [c.method for c in log if c.method.startswith(("pause", "limit"))],
            ["pause_downloads", "pause_downloads"],
        )
        self.assertEqual(log[0].args, ("seeding",))

    def test_preserve_active_streams_is_not_a_call(self) -> None:
        transport = FakeTransport()
        apply_plan(full_pressure_plan(), transport)
        self.assertNotIn(
            "preserve_active_streams", [c.method for c in transport.call_log()]
        )

    def test_rejection_and_notification_carry_plan_context(self) -> None:
        transport = FakeTransport()
        apply_plan(full_pressure_plan(), transport)
        self.assertEqual(len(transport.rejections), 1)
        self.assertIn("temporarily_reject", transport.rejections[0])
        self.assertIn("retry_advisable=true", transport.rejections[0])
        self.assertEqual(len(transport.notifications), 1)
        self.assertIn("cpu_load_critical", transport.notifications[0])

    def test_backup_step_is_delegated_not_controlled(self) -> None:
        transport = FakeTransport()
        apply_plan(full_pressure_plan(with_backup=True), transport)
        self.assertTrue(transport.backup_delegated)
        # no backup service was touched by the media transport itself
        self.assertNotIn(
            "throttle_backup", [c.method for c in transport.call_log()]
        )

    def test_identical_plan_and_mapping_identical_log(self) -> None:
        mapping = TransportMapping(downloads_command="pause")
        self.assertEqual(
            apply_plan(full_pressure_plan(), FakeTransport(), mapping),
            apply_plan(full_pressure_plan(), FakeTransport(), mapping),
        )

    def test_non_plan_input_rejected(self) -> None:
        with self.assertRaises(TransportError):
            apply_plan(("preserve_active_streams",), FakeTransport())


class MappingValidationTests(unittest.TestCase):
    def test_unknown_command_rejected(self) -> None:
        with self.assertRaises(TransportError):
            TransportMapping(downloads_command="kill")

    def test_bad_limit_rejected(self) -> None:
        for bad in (0, -5, 1.5, True):
            with self.subTest(bad=bad):
                with self.assertRaises(TransportError):
                    TransportMapping(download_limit_kbps=bad)


class FakeStateTests(unittest.TestCase):
    def test_pause_and_resume_state(self) -> None:
        transport = FakeTransport()
        transport.pause_downloads("seeding")
        transport.resume_downloads("seeding")
        self.assertEqual(transport.paused_scopes, [])
        self.assertEqual(
            [c.method for c in transport.call_log()],
            ["pause_downloads", "resume_downloads"],
        )

    def test_limit_recorded_and_cleared_on_resume(self) -> None:
        transport = FakeTransport()
        transport.limit_downloads(1024, "media_downloads")
        self.assertEqual(transport.limits, {"media_downloads": 1024})
        transport.resume_downloads("media_downloads")
        self.assertEqual(transport.limits, {})

    def test_maintenance_flags(self) -> None:
        transport = FakeTransport()
        transport.defer_library_maintenance()
        self.assertTrue(transport.maintenance_deferred)
        transport.resume_library_maintenance()
        self.assertFalse(transport.maintenance_deferred)

    def test_control_transport_is_abstract(self) -> None:
        with self.assertRaises(TypeError):
            ControlTransportConcrete()  # type: ignore[abstract]


class ReleaseTests(unittest.TestCase):
    def test_release_resumes_throttled_scopes_and_maintenance(self) -> None:
        transport = FakeTransport()
        plan = full_pressure_plan()
        apply_plan(plan, transport)
        before = len(transport.call_log())
        log = apply_release(plan, transport)
        self.assertEqual(
            [c.method for c in log[before:]],
            ["resume_downloads", "resume_downloads", "resume_library_maintenance"],
        )
        self.assertEqual(transport.paused_scopes, [])
        self.assertFalse(transport.maintenance_deferred)

    def test_release_of_empty_plan_is_a_noop(self) -> None:
        transport = FakeTransport()
        log = apply_release(allow_plan(), transport)
        self.assertEqual(log, ())
        self.assertEqual(transport.call_log(), ())

    def test_release_never_touches_rejections_or_notifications(self) -> None:
        transport = FakeTransport()
        plan = full_pressure_plan()
        apply_plan(plan, transport)
        rejections = list(transport.rejections)
        notifications = list(transport.notifications)
        apply_release(plan, transport)
        self.assertEqual(transport.rejections, rejections)
        self.assertEqual(transport.notifications, notifications)

    def test_non_plan_release_rejected(self) -> None:
        with self.assertRaises(TransportError):
            apply_release(object(), FakeTransport())  # type: ignore[arg-type]

class ControlTransportConcrete(ControlTransport):
    """Subclass that implements nothing — proves the interface is abstract."""

