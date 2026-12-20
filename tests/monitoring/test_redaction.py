"""Unit tests for the §12 redaction policy (SPR2-A7-03).

ARCHITECTURE §12: "Notifications must not expose private filenames to
unauthorized users."  Every notification parameter carries a sensitive flag;
rendering for the general audience redacts sensitive params — proven here
with a download-path param.
"""

from __future__ import annotations

import json
import unittest

from monitoring import (
    REDACTED_PLACEHOLDER,
    AlertSeverity,
    Audience,
    MessageFormatError,
    NotificationParam,
    NotificationRecord,
    NotificationState,
    render_message,
)


def record(**overrides):
    fields = dict(
        id=1,
        severity=AlertSeverity.WARNING,
        source="media",
        code="download_paused",
        template="Download paused for {path} ({size_mb} MB)",
        params=(
            NotificationParam(name="path",
                              value="/mnt/media/family/private-trip-2025.mp4",
                              sensitive=True),
            NotificationParam(name="size_mb", value="4321.0"),
        ),
        created_at="2026-12-20T12:00:00+00:00",
        updated_at="2026-12-20T12:00:00+00:00",
        state=NotificationState.ACTIVE,
        count=2,
    )
    fields.update(overrides)
    return NotificationRecord(**fields)


class RedactionTests(unittest.TestCase):
    def test_sensitive_download_path_never_renders_for_general_audience(self):
        message = record().render(Audience.GENERAL)
        self.assertNotIn("private-trip-2025.mp4", message)
        self.assertNotIn("/mnt/media", message)
        self.assertIn(REDACTED_PLACEHOLDER, message)
        self.assertEqual(
            message,
            "Download paused for [redacted] (4321.0 MB)",
        )

    def test_admin_sees_the_real_values(self):
        message = record().render(Audience.ADMIN)
        self.assertIn("/mnt/media/family/private-trip-2025.mp4", message)
        self.assertIn("4321.0 MB", message)

    def test_non_sensitive_params_render_for_both_audiences(self):
        params = (NotificationParam(name="size_mb", value="4321.0"),)
        template = "{size_mb} MB"
        self.assertEqual(render_message(template, params, Audience.ADMIN),
                         "4321.0 MB")
        self.assertEqual(render_message(template, params, Audience.GENERAL),
                         "4321.0 MB")

    def test_placeholder_constant_is_the_documented_marker(self):
        self.assertEqual(REDACTED_PLACEHOLDER, "[redacted]")

    def test_module_function_matches_the_record_method(self):
        for audience in (Audience.ADMIN, Audience.GENERAL):
            self.assertEqual(
                render_message(record().template, record().params, audience),
                record().render(audience),
            )

    def test_admin_is_the_default_audience(self):
        self.assertEqual(record().render(), record().render(Audience.ADMIN))

    def test_invalid_audience_is_refused(self):
        with self.assertRaises(TypeError):
            record().render("admin")

    def test_sensitive_flag_survives_serialization(self):
        payload = record().to_dict()
        encoded = json.dumps(payload)
        decoded = json.loads(encoded)
        params = {param["name"]: param for param in decoded["params"]}
        self.assertTrue(params["path"]["sensitive"])
        self.assertFalse(params["size_mb"]["sensitive"])
        self.assertEqual(decoded["severity"], "warning")
        self.assertEqual(decoded["state"], "active")
        self.assertEqual(decoded["count"], 2)


class TemplateValidationTests(unittest.TestCase):
    def test_unknown_placeholder_is_refused_at_construction(self):
        with self.assertRaises(MessageFormatError):
            record(template="missing {unknown} value")

    def test_duplicate_param_names_are_refused(self):
        with self.assertRaises(MessageFormatError):
            record(params=(
                NotificationParam(name="path", value="a"),
                NotificationParam(name="path", value="b"),
            ))

    def test_non_param_items_are_refused(self):
        with self.assertRaises(MessageFormatError):
            record(params=(("path", "value"),))

    def test_positional_placeholders_are_refused(self):
        with self.assertRaises(MessageFormatError):
            record(template="value {0}")

    def test_template_without_placeholders_needs_no_params(self):
        plain = record(template="Download paused", params=())
        self.assertEqual(plain.render(Audience.ADMIN), "Download paused")
        self.assertEqual(plain.render(Audience.GENERAL), "Download paused")

    def test_fired_alert_enforces_the_same_validation(self):
        from monitoring import FiredAlert
        with self.assertRaises(Exception):
            FiredAlert(code="c", severity=AlertSeverity.INFO, source="x",
                       template="missing {unknown}")
        with self.assertRaises(Exception):
            render_message("{a}", (NotificationParam(name="b", value="v"),))


if __name__ == "__main__":
    unittest.main()
