"""Interface-only notification channel adapters (ARCHITECTURE §12).

§12: "Use an in-dashboard notification center first. Telegram/email
integrations can be optional."  This module ships the channel *interfaces*:

* :class:`InDashboardChannel` — always available; the notification store is
  the dashboard backend, so delivery here is a local, network-free
  pass-through that renders the record for the requested audience.
* :class:`TelegramChannel` / :class:`EmailChannel` — interface-only.  Their
  ``send()`` raises :class:`NotConfiguredError` without configuration and
  :class:`NotImplementedError` with configuration: **no network code ships
  in this package**; real delivery is Pi-gated later work.

No channel adapter ever sends anything anywhere — the redaction policy
(:func:`monitoring.alerts.render_message`) is applied at render time for
whichever audience the caller requests.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, Mapping, Optional

from .alerts import Audience, NotificationRecord, render_message

__all__ = [
    "ChannelConfig",
    "DeliveryResult",
    "EmailChannel",
    "InDashboardChannel",
    "NotConfiguredError",
    "NotificationChannel",
    "TelegramChannel",
]


class NotConfiguredError(Exception):
    """The channel has no configuration; delivery cannot proceed."""


@dataclass(frozen=True)
class ChannelConfig:
    """Opaque deployer-supplied configuration for one optional channel.

    Settings may hold credentials at runtime (never in source control per
    AGENT_SYSTEM §11); this package only carries the object — it never
    connects anywhere and never logs the settings.
    """

    channel: str
    settings: Mapping[str, str]

    def __post_init__(self) -> None:
        if not isinstance(self.channel, str) or not self.channel:
            raise ValueError("ChannelConfig.channel must be a non-empty string")
        if not isinstance(self.settings, Mapping):
            raise ValueError("ChannelConfig.settings must be a mapping")
        for key, value in self.settings.items():
            if not isinstance(key, str) or not key:
                raise ValueError("ChannelConfig.settings keys must be non-empty strings")
            if not isinstance(value, str):
                raise ValueError("ChannelConfig.settings values must be strings")


@dataclass(frozen=True)
class DeliveryResult:
    """Outcome of a channel ``send()`` (in-dashboard: always ok)."""

    channel: str
    ok: bool
    rendered: str = ""
    detail: str = ""

    def __post_init__(self) -> None:
        if not isinstance(self.channel, str) or not self.channel:
            raise ValueError("DeliveryResult.channel must be a non-empty string")
        if not isinstance(self.ok, bool):
            raise ValueError("DeliveryResult.ok must be a bool")
        if not isinstance(self.rendered, str) or not isinstance(self.detail, str):
            raise ValueError("DeliveryResult.rendered/detail must be strings")


class NotificationChannel:
    """Base interface for §12 channels (interface-only)."""

    #: Channel name (``in_dashboard``, ``telegram``, ``email``).
    name = "abstract"

    def send(
        self,
        record: NotificationRecord,
        audience: Audience = Audience.ADMIN,
    ) -> DeliveryResult:
        raise NotImplementedError("channel adapters must implement send()")


class InDashboardChannel(NotificationChannel):
    """The §12 in-dashboard notification center — always available.

    Delivery is local: the record already lives in the notification store,
    so ``send()`` renders it for the requested audience and returns the
    rendered text (the control-plane API will list records itself; this
    adapter exists so emitters have one uniform delivery surface).
    """

    name = "in_dashboard"

    def send(
        self,
        record: NotificationRecord,
        audience: Audience = Audience.ADMIN,
    ) -> DeliveryResult:
        if not isinstance(record, NotificationRecord):
            raise TypeError("send requires a NotificationRecord")
        if not isinstance(audience, Audience):
            raise TypeError("audience must be an Audience member")
        rendered = record.render(audience)
        return DeliveryResult(
            channel=self.name,
            ok=True,
            rendered=rendered,
            detail="in-dashboard delivery is local; no network involved",
        )


class _RemoteChannel(NotificationChannel):
    """Shared interface-only behavior for Telegram/email (no network code)."""

    def __init__(self, config: Optional[ChannelConfig] = None) -> None:
        if config is not None and not isinstance(config, ChannelConfig):
            raise TypeError("config must be a ChannelConfig or None")
        self._config = config

    @property
    def configured(self) -> bool:
        return self._config is not None

    def send(
        self,
        record: NotificationRecord,
        audience: Audience = Audience.ADMIN,
    ) -> DeliveryResult:
        if not isinstance(record, NotificationRecord):
            raise TypeError("send requires a NotificationRecord")
        if not isinstance(audience, Audience):
            raise TypeError("audience must be an Audience member")
        if self._config is None:
            raise NotConfiguredError(
                f"{self.name} channel has no configuration; supply a "
                "ChannelConfig to mark it configured (delivery itself remains "
                "Pi-gated later work)"
            )
        raise NotImplementedError(
            f"{self.name} delivery is interface-only per ARCHITECTURE §12 — "
            "no network code ships in this package; real delivery is Pi-gated "
            "later work"
        )


class TelegramChannel(_RemoteChannel):
    """§12 optional Telegram channel — interface-only."""

    name = "telegram"


class EmailChannel(_RemoteChannel):
    """§12 optional email channel — interface-only."""

    name = "email"
