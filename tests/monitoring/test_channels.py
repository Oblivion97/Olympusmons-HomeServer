"""Unit tests for the interface-only §12 channel adapters (SPR2-A7-03).

The in-dashboard channel is always available and network-free; Telegram and
email are interfaces whose send() raises NotConfiguredError without
configuration and NotImplementedError with it — no network code ships.
"""

from __future__ import annotations

import unittest

from monitoring import (
    Audience,
    ChannelConfig,
    DeliveryResult,
    EmailChannel,
    InDashboardChannel,
    NotConfiguredError,
    NotificationParam,
    NotificationRecord,
    NotificationState,
    AlertSeverity,
    TelegramChannel,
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
    )
    fields.update(overrides)
    return NotificationRecord(**fields)


class InDashboardChannelTests(unittest.TestCase):
    def test_in_dashboard_is_always_available_without_configuration(self):
        channel = InDashboardChannel()
        result = channel.send(record())
        self.assertIsInstance(result, DeliveryResult)
        self.assertTrue(result.ok)
        self.assertEqual(result.channel, "in_dashboard")

    def test_rendering_follows_the_requested_audience(self):
        channel = InDashboardChannel()
        admin = channel.send(record(), Audience.ADMIN).rendered
        general = channel.send(record(), Audience.GENERAL).rendered
        self.assertIn("private-trip-2025.mp4", admin)
        self.assertNotIn("private-trip-2025.mp4", general)
        self.assertIn("[redacted]", general)

    def test_send_refuses_wrong_types(self):
        channel = InDashboardChannel()
        with self.assertRaises(TypeError):
            channel.send("not a record")
        with self.assertRaises(TypeError):
            channel.send(record(), "general")


class RemoteChannelTests(unittest.TestCase):
    def test_without_configuration_send_raises_not_configured(self):
        for channel in (TelegramChannel(), EmailChannel()):
            with self.subTest(channel=channel.name):
                with self.assertRaises(NotConfiguredError):
                    channel.send(record())

    def test_with_configuration_send_still_implements_nothing(self):
        config = ChannelConfig(channel="telegram",
                               settings={"token": "placeholder-token",
                                         "chat_id": "placeholder-chat"})
        channel = TelegramChannel(config)
        self.assertTrue(channel.configured)
        with self.assertRaises(NotImplementedError):
            channel.send(record(), Audience.ADMIN)

    def test_email_channel_same_contract(self):
        channel = EmailChannel()
        self.assertFalse(channel.configured)
        with self.assertRaises(NotConfiguredError):
            channel.send(record())
        configured = EmailChannel(ChannelConfig(
            channel="email", settings={"smtp_host": "placeholder"}))
        with self.assertRaises(NotImplementedError):
            configured.send(record())

    def test_config_must_be_a_channel_config(self):
        with self.assertRaises(TypeError):
            TelegramChannel(config={"token": "x"})

    def test_channel_names(self):
        self.assertEqual(TelegramChannel().name, "telegram")
        self.assertEqual(EmailChannel().name, "email")
        self.assertEqual(InDashboardChannel().name, "in_dashboard")


class ChannelConfigTests(unittest.TestCase):
    def test_settings_must_be_string_mappings(self):
        with self.assertRaises(ValueError):
            ChannelConfig(channel="telegram", settings={"token": 7})
        with self.assertRaises(ValueError):
            ChannelConfig(channel="telegram", settings="token")
        config = ChannelConfig(channel="telegram", settings={"token": "placeholder"})
        self.assertEqual(config.settings["token"], "placeholder")

    def test_delivery_result_validation(self):
        with self.assertRaises(ValueError):
            DeliveryResult(channel="", ok=True)
        with self.assertRaises(ValueError):
            DeliveryResult(channel="x", ok="yes")


if __name__ == "__main__":
    unittest.main()
