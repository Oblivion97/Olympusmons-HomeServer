"""Alert rules, the notification record/store and the §12 redaction policy.

ARCHITECTURE §12 (Monitoring and notifications): every platform event class
must produce a notification the admin can see and acknowledge, delivered
through an in-dashboard notification center first (Telegram/email optional);
"Notifications must not expose private filenames to unauthorized users."

This module is the pure model plus the SQLite store; it performs **no
telemetry collection and no network I/O**:

* :class:`AlertRule` + :func:`evaluate_alert_rules` — a pure rule matrix over
  a caller-provided context dict.  Thresholds come from values the
  integrated modules already publish (storage §7.4 levels, backup §8
  staleness slack ×2, admission thresholds from this package's README) or
  are disabled (``None``) until evidence/config sets them — nothing is
  invented beyond published numbers.
* :class:`NotificationParam` / :class:`NotificationRecord` /
  :func:`render_message` — every param carries a ``sensitive`` flag;
  rendering for the general audience (non-admin) redacts sensitive params
  so private filenames and paths can never leak to unauthorized users.
* :class:`NotificationStore` — a **dedicated** SQLite database
  (``notification-schema`` v1) following the established N1/N2/F-6
  zero-write refusal parity of the storage registry: refused opens raise
  :class:`NotificationSchemaError` with zero writes (foreign tables,
  wrong version, foreign-named wrong-shape tables, unreadable files);
  recovery DDL runs atomically; mutations return the state just committed
  (F-6).  Emission coalesces repeats (same code+source **and identical
  params identity** within the rule's
  dedup window consolidate into the still-active record's count; a
  same-rule emission for a different target is a distinct record — M1,
  SPR2-A7-05).  Acknowledgement
  requires an authorized actor; every mutation is audited.

Channel adapters live in :mod:`monitoring.channels` (interface-only; no
network code ships in this package).
"""

from __future__ import annotations

import json
import sqlite3
import string
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from enum import Enum
from typing import Iterator, List, Optional, Tuple

__all__ = [
    "SCHEMA_VERSION",
    "SCHEMA_STATEMENTS",
    "AlertContextError",
    "AlertPolicy",
    "AlertRule",
    "AlertSeverity",
    "Audience",
    "AuditEvent",
    "DEFAULT_ALERT_RULES",
    "DEFAULT_ALERT_POLICY",
    "FiredAlert",
    "MessageFormatError",
    "NotificationNotFound",
    "NotificationParam",
    "NotificationPermissionError",
    "NotificationRecord",
    "NotificationSchemaError",
    "NotificationState",
    "NotificationStateError",
    "NotificationStore",
    "NotificationStoreError",
    "NotificationValidationError",
    "REDACTED_PLACEHOLDER",
    "evaluate_alert_rules",
    "render_message",
]

#: Dedicated-database schema stamp (SPR2-A7-03; ``notification-schema`` v1).
SCHEMA_VERSION = 1

_SCHEMA_VERSION_DDL = (
    "CREATE TABLE IF NOT EXISTS schema_version ("
    " version INTEGER NOT NULL PRIMARY KEY CHECK (version = 1),"
    " applied_at TEXT NOT NULL)"
)
_NOTIFICATIONS_DDL = (
    "CREATE TABLE IF NOT EXISTS notifications ("
    " id INTEGER PRIMARY KEY,"
    " severity TEXT NOT NULL CHECK (severity IN ('info','warning','critical')),"
    " source TEXT NOT NULL,"
    " code TEXT NOT NULL,"
    " template TEXT NOT NULL,"
    " params TEXT NOT NULL,"           # JSON: [{name, value, sensitive}, ...]
    " created_at TEXT NOT NULL,"       # ISO-8601 UTC, first occurrence
    " updated_at TEXT NOT NULL,"
    " state TEXT NOT NULL CHECK (state IN ('active','acknowledged','resolved')),"
    " ack_by TEXT,"
    " ack_at TEXT,"
    " count INTEGER NOT NULL CHECK (count >= 1))"
)
_NOTIFICATIONS_INDEX_DDL = (
    "CREATE INDEX IF NOT EXISTS idx_notifications_code_source"
    " ON notifications(code, source)"
)
_AUDIT_DDL = (
    "CREATE TABLE IF NOT EXISTS audit_events ("
    " id INTEGER PRIMARY KEY,"
    " occurred_at TEXT NOT NULL,"
    " actor TEXT NOT NULL,"
    " category TEXT NOT NULL,"         # notifications | acknowledgement
    " notification_id INTEGER,"        # NULL for refusals without a record (F-4 style)
    " event TEXT NOT NULL,"
    " details TEXT NOT NULL)"          # JSON
)

SCHEMA_STATEMENTS: Tuple[str, ...] = (
    _SCHEMA_VERSION_DDL,
    _NOTIFICATIONS_DDL,
    _NOTIFICATIONS_INDEX_DDL,
    _AUDIT_DDL,
)

_OWN_TABLES = frozenset({"schema_version", "notifications", "audit_events"})

REDACTED_PLACEHOLDER = "[redacted]"

#: Params that never participate in the coalesce identity (SPR2-A8-15 L-B):
#: ``detail`` is caller audit flavor the matrix path can never produce.
_IDENTITY_EXCLUDED_PARAMS = frozenset({"detail"})

_ALLOWED_LEVELS = ("ok", "notice", "warning", "critical", "protection", "emergency")
_KNOWN_ADMISSION_OUTCOMES = ("allow", "allow_with_warning", "temporarily_reject")


class AlertSeverity(str, Enum):
    """§12 notification severities."""

    INFO = "info"
    WARNING = "warning"
    CRITICAL = "critical"


class NotificationState(str, Enum):
    """Lifecycle states of a stored notification (§12: see and acknowledge)."""

    ACTIVE = "active"
    ACKNOWLEDGED = "acknowledged"
    RESOLVED = "resolved"


class Audience(str, Enum):
    """Who is looking at a rendered notification (§12 redaction policy).

    ``admin`` — authorized administrator: sees all parameter values.
    ``general`` — unauthorized/other users: sensitive parameters are
    redacted so private filenames and paths never leak.
    """

    ADMIN = "admin"
    GENERAL = "general"


class NotificationStoreError(Exception):
    """Base class for notification-store failures."""


class NotificationSchemaError(NotificationStoreError):
    """The store database is unusable or foreign (zero-write refusal)."""


class NotificationValidationError(NotificationStoreError, ValueError):
    """A caller argument is invalid (missing actor, malformed context, ...)."""


class NotificationPermissionError(NotificationStoreError):
    """The actor is not authorized for the requested operation."""


class NotificationNotFound(NotificationStoreError):
    """No notification with the requested id exists."""


class NotificationStateError(NotificationStoreError):
    """The requested transition is not valid from the notification's state."""


class MessageFormatError(NotificationStoreError, ValueError):
    """A message template is malformed or references unknown parameters."""


class AlertContextError(ValueError):
    """The rule-evaluation context is malformed for a rule that needs it."""


class AlertPolicyError(ValueError):
    """The alert policy configuration is invalid."""


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _parse_aware(value, field_name: str) -> datetime:
    """Parse a timezone-aware ISO-8601 timestamp (str or datetime).

    Naive timestamps are rejected — the store never guesses an offset.
    """
    if isinstance(value, str):
        try:
            parsed = datetime.fromisoformat(value)
        except ValueError:
            raise NotificationValidationError(
                f"{field_name} is not a parseable ISO-8601 timestamp: {value!r}"
            ) from None
    elif isinstance(value, datetime):
        parsed = value
    else:
        raise NotificationValidationError(
            f"{field_name} must be an ISO-8601 string or datetime, got {type(value).__name__}"
        )
    if parsed.tzinfo is None:
        raise NotificationValidationError(
            f"{field_name} must be timezone-aware; the store never guesses an offset"
        )
    return parsed


def _iso(value: datetime) -> str:
    return value.astimezone(timezone.utc).isoformat()


# ---------------------------------------------------------------------------
# Parameters and redaction (§12: no private filenames to unauthorized users)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class NotificationParam:
    """One message parameter with its §12 sensitivity flag.

    ``sensitive=True`` marks values that could expose private filenames,
    paths or user data; they are redacted for non-admin audiences.
    """

    name: str
    value: str
    sensitive: bool = False

    def __post_init__(self) -> None:
        if not isinstance(self.name, str) or not self.name:
            raise MessageFormatError("param name must be a non-empty string")
        if not isinstance(self.value, str):
            raise MessageFormatError("param value must be a string")
        if not isinstance(self.sensitive, bool):
            raise MessageFormatError("param sensitive must be a bool")

    def to_dict(self) -> dict:
        return {"name": self.name, "value": self.value, "sensitive": self.sensitive}


def _template_fields(template: str) -> set:
    """Placeholder names a template references (via ``string.Formatter``)."""
    fields = set()
    for _, field_name, _, _ in string.Formatter().parse(template):
        if field_name:
            fields.add(field_name)
    return fields


def _validated_params(template: str, params) -> Tuple[NotificationParam, ...]:
    """Normalize/validate params against the template (fail closed)."""
    converted = tuple(params) if params is not None else ()
    for param in converted:
        if not isinstance(param, NotificationParam):
            raise MessageFormatError(
                "params must be NotificationParam items"
            )
    names = [param.name for param in converted]
    if len(names) != len(set(names)):
        raise MessageFormatError("param names must be unique")
    missing = _template_fields(template) - set(names)
    if missing:
        raise MessageFormatError(
            f"template references unknown parameter(s): {sorted(missing)}"
        )
    return converted


def render_message(
    template: str,
    params,
    audience: Audience = Audience.ADMIN,
) -> str:
    """Render ``template`` with ``params`` for ``audience`` (§12 redaction).

    Sensitive parameters are replaced with :data:`REDACTED_PLACEHOLDER` for
    the general audience; admins see the real values.
    """
    if not isinstance(audience, Audience):
        raise TypeError("audience must be an Audience member")
    if not isinstance(template, str):
        raise MessageFormatError("template must be a string")
    visible = {}
    for param in _validated_params(template, params):
        if audience is Audience.GENERAL and param.sensitive:
            visible[param.name] = REDACTED_PLACEHOLDER
        else:
            visible[param.name] = param.value
    try:
        return template.format(**visible)
    except (KeyError, IndexError, ValueError) as exc:
        raise MessageFormatError(f"cannot render template {template!r}: {exc}") from exc


# ---------------------------------------------------------------------------
# Alert rules (pure) — §12 event classes
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class AlertRule:
    """One alert rule: a §12 event class mapped to severity and dedup window.

    ``trigger`` is a machine-readable condition family evaluated by
    :func:`evaluate_alert_rules`; ``requires`` lists the context keys that
    must be present for the rule to be evaluated at all.  ``dedup_window_seconds``
    defaults to 0 (coalesce only same-instant repeats) — windows are
    operational configuration, set deliberately per deployment, never invented.
    """

    code: str
    severity: AlertSeverity
    source: str
    trigger: str
    description: str
    template: str
    requires: Tuple[str, ...] = ()
    dedup_window_seconds: int = 0

    def __post_init__(self) -> None:
        for name in ("code", "source", "trigger", "description", "template"):
            value = getattr(self, name)
            if not isinstance(value, str) or not value:
                raise AlertPolicyError(f"AlertRule.{name} must be a non-empty string")
        if not isinstance(self.severity, AlertSeverity):
            raise AlertPolicyError("AlertRule.severity must be an AlertSeverity")
        requires = tuple(self.requires) if self.requires is not None else ()
        for key in requires:
            if not isinstance(key, str) or not key:
                raise AlertPolicyError("AlertRule.requires entries must be non-empty strings")
        object.__setattr__(self, "requires", requires)
        if isinstance(self.dedup_window_seconds, bool) or not isinstance(
            self.dedup_window_seconds, int
        ) or self.dedup_window_seconds < 0:
            raise AlertPolicyError(
                "AlertRule.dedup_window_seconds must be a non-negative int"
            )


@dataclass(frozen=True)
class AlertPolicy:
    """Configurable thresholds for the rule matrix.

    Defaults use ONLY numbers the integrated modules publish:

    * backup staleness slack ×2 — backup/README.md §8 ("interval × slack,
      default slack ×2"); the per-folder interval itself is caller context.
    * thermal thresholds 75/80 °C — published by this package's admission
      policy (monitoring/README.md policy table).

    Values that no integrated module has published yet are ``None``
    (disabled): the rule cannot fire until configuration or evidence sets
    them — no invented capacity or restart numbers.
    """

    #: backup/README.md §8 staleness slack (default ×2, published).
    backup_stale_slack_multiplier: float = 2.0
    #: admission temperature thresholds (published in monitoring/README.md).
    admission_temperature_warning_c: float = 75.0
    admission_temperature_reject_c: float = 80.0
    #: §12 "Container restart loop" — no published repeat count yet; the
    #: rule stays disabled until deployment config sets a threshold (>= 2).
    container_restart_loop_threshold: Optional[int] = None
    #: §12 "Host network issue" — no published bandwidth floor yet.
    network_issue_bandwidth_floor_kbps: Optional[float] = None

    def __post_init__(self) -> None:
        warn = self._number("admission_temperature_warning_c",
                            self.admission_temperature_warning_c)
        reject = self._number("admission_temperature_reject_c",
                              self.admission_temperature_reject_c)
        if not (warn < reject):
            raise AlertPolicyError(
                "temperature thresholds must satisfy warning < reject; "
                f"got {warn} and {reject}"
            )
        slack = self._number("backup_stale_slack_multiplier",
                             self.backup_stale_slack_multiplier)
        if slack <= 0:
            raise AlertPolicyError("backup_stale_slack_multiplier must be > 0")
        threshold = self.container_restart_loop_threshold
        if threshold is not None:
            if isinstance(threshold, bool) or not isinstance(threshold, int) or threshold < 2:
                raise AlertPolicyError(
                    "container_restart_loop_threshold must be an int >= 2 "
                    "when set (a loop is repeated restarts), or None (disabled)"
                )
        floor = self.network_issue_bandwidth_floor_kbps
        if floor is not None:
            floor = self._number("network_issue_bandwidth_floor_kbps", floor)
            if floor <= 0:
                raise AlertPolicyError(
                    "network_issue_bandwidth_floor_kbps must be > 0 or None (disabled)"
                )

    @staticmethod
    def _number(name: str, value) -> float:
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise AlertPolicyError(f"AlertPolicy.{name} must be a number")
        number = float(value)
        if number != number or number in (float("inf"), float("-inf")):
            raise AlertPolicyError(f"AlertPolicy.{name} must be finite")
        return number


@dataclass(frozen=True)
class FiredAlert:
    """One alert the rule matrix fired — the emission unit for the store."""

    code: str
    severity: AlertSeverity
    source: str
    template: str
    params: Tuple[NotificationParam, ...] = ()
    dedup_window_seconds: int = 0
    detail: str = ""

    def __post_init__(self) -> None:
        for name in ("code", "source", "template"):
            value = getattr(self, name)
            if not isinstance(value, str) or not value:
                raise AlertPolicyError(f"FiredAlert.{name} must be a non-empty string")
        if not isinstance(self.severity, AlertSeverity):
            raise AlertPolicyError("FiredAlert.severity must be an AlertSeverity")
        if not isinstance(self.detail, str):
            raise AlertPolicyError("FiredAlert.detail must be a string")
        object.__setattr__(self, "params", _validated_params(self.template, self.params))
        if isinstance(self.dedup_window_seconds, bool) or not isinstance(
            self.dedup_window_seconds, int
        ) or self.dedup_window_seconds < 0:
            raise AlertPolicyError(
                "FiredAlert.dedup_window_seconds must be a non-negative int"
            )

    def to_dict(self) -> dict:
        return {
            "code": self.code,
            "severity": self.severity.value,
            "source": self.source,
            "template": self.template,
            "params": [param.to_dict() for param in self.params],
            "dedup_window_seconds": self.dedup_window_seconds,
            "detail": self.detail,
        }


def _param(name: str, value, sensitive: bool = False) -> NotificationParam:
    return NotificationParam(name=name, value=_text(value), sensitive=sensitive)


def _text(value) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    return str(value)


def _optional_param(name: str, value, sensitive: bool = False):
    if value is None:
        return None
    return _param(name, value, sensitive=sensitive)


def _context_get(context: dict, key: str, *, want: type, required: bool):
    """Read one context key with strict type validation (fail closed)."""
    value = context.get(key)
    if value is None:
        if required:
            raise AlertContextError(f"context key {key!r} is required for this rule")
        return None
    if isinstance(value, bool) and want is not bool:
        raise AlertContextError(f"context key {key!r} must be of type {want.__name__}")
    if not isinstance(value, want):
        raise AlertContextError(f"context key {key!r} must be of type {want.__name__}")
    return value


# --- trigger implementations: each returns None or a list of FiredAlerts ---


def _volume_alerts(rule: AlertRule, context: dict, policy: AlertPolicy):
    volumes = _context_get(context, "volumes", want=list, required=True)
    critical_only = rule.trigger == "volume_threshold_critical"
    warning_levels = {"warning"}
    critical_levels = {"critical", "protection", "emergency"}
    alerts = []
    for index, entry in enumerate(volumes):
        if not isinstance(entry, dict):
            raise AlertContextError(f"context volumes[{index}] must be a dict")
        level = entry.get("level")
        if level not in _ALLOWED_LEVELS:
            raise AlertContextError(
                f"context volumes[{index}].level must be one of {_ALLOWED_LEVELS}"
            )
        matched = critical_levels if critical_only else (warning_levels | critical_levels)
        if level not in matched:
            continue
        volume_key = entry.get("volume_key")
        if not isinstance(volume_key, str) or not volume_key:
            raise AlertContextError(
                f"context volumes[{index}].volume_key must be a non-empty string"
            )
        params = [_param("volume", volume_key), _param("level", level)]
        mount = _optional_param("mount", entry.get("mount_point"), sensitive=True)
        if mount is not None:
            params.append(mount)
        alerts.append(FiredAlert(
            code=rule.code, severity=rule.severity, source=rule.source,
            template=rule.template, params=tuple(params),
            dedup_window_seconds=rule.dedup_window_seconds,
            detail=rule.description,
        ))
    return alerts or None


def _admission_alerts(rule: AlertRule, context: dict, policy: AlertPolicy):
    admission = _context_get(context, "admission", want=dict, required=True)
    outcome = admission.get("outcome")
    if outcome not in _KNOWN_ADMISSION_OUTCOMES:
        raise AlertContextError(
            f"context admission.outcome must be one of {_KNOWN_ADMISSION_OUTCOMES}"
        )
    expected = ("temporarily_reject" if rule.trigger == "admission_outcome_rejected"
                else "allow_with_warning")
    if outcome != expected:
        return None
    reasons = admission.get("reasons")
    params = []
    if isinstance(reasons, (list, tuple)) and reasons:
        params.append(_param("reasons", "; ".join(str(item) for item in reasons)))
    return [FiredAlert(
        code=rule.code, severity=rule.severity, source=rule.source,
        template=rule.template, params=tuple(params),
        dedup_window_seconds=rule.dedup_window_seconds,
        detail=rule.description,
    )]


def _download_paused_alerts(rule: AlertRule, context: dict, policy: AlertPolicy):
    media = _context_get(context, "media", want=dict, required=True)
    paused = media.get("download_paused")
    if paused is None or paused is False:
        return None
    if not isinstance(paused, bool):
        raise AlertContextError("context media.download_paused must be a bool")
    return [FiredAlert(
        code=rule.code, severity=rule.severity, source=rule.source,
        template=rule.template,
        dedup_window_seconds=rule.dedup_window_seconds,
        detail=rule.description,
    )]


def _backup_failed_alerts(rule: AlertRule, context: dict, policy: AlertPolicy):
    backup = _context_get(context, "backup", want=dict, required=True)
    failed_jobs = backup.get("failed_jobs")
    if failed_jobs is None:
        return None
    if not isinstance(failed_jobs, (list, tuple)):
        raise AlertContextError("context backup.failed_jobs must be a list")
    alerts = []
    for index, entry in enumerate(failed_jobs):
        if not isinstance(entry, dict):
            raise AlertContextError(f"context backup.failed_jobs[{index}] must be a dict")
        job = entry.get("job")
        if not isinstance(job, str) or not job:
            raise AlertContextError(
                f"context backup.failed_jobs[{index}].job must be a non-empty string"
            )
        params = [_param("job", job, sensitive=True)]
        error = _optional_param("error", entry.get("error"), sensitive=True)
        if error is not None:
            params.append(error)
        alerts.append(FiredAlert(
            code=rule.code, severity=rule.severity, source=rule.source,
            template=rule.template, params=tuple(params),
            dedup_window_seconds=rule.dedup_window_seconds,
            detail=rule.description,
        ))
    return alerts or None


def _backup_stale_alerts(rule: AlertRule, context: dict, policy: AlertPolicy):
    backup = _context_get(context, "backup", want=dict, required=True)
    stale_folders = backup.get("stale_folders")
    if stale_folders is None:
        return None
    if not isinstance(stale_folders, (list, tuple)):
        raise AlertContextError("context backup.stale_folders must be a list")
    try:
        now = _parse_aware(_context_get(context, "now", want=str, required=True),
                           "now")
    except NotificationValidationError as exc:
        raise AlertContextError(str(exc)) from exc
    slack = policy.backup_stale_slack_multiplier
    alerts = []
    for index, entry in enumerate(stale_folders):
        if not isinstance(entry, dict):
            raise AlertContextError(f"context backup.stale_folders[{index}] must be a dict")
        folder = entry.get("folder")
        if not isinstance(folder, str) or not folder:
            raise AlertContextError(
                f"context backup.stale_folders[{index}].folder must be a non-empty string"
            )
        interval = entry.get("interval_seconds")
        if isinstance(interval, bool) or not isinstance(interval, (int, float)) or interval <= 0:
            raise AlertContextError(
                f"context backup.stale_folders[{index}].interval_seconds must be a positive number"
            )
        try:
            last_sync = _parse_aware(
                entry.get("last_successful_sync"),
                f"context backup.stale_folders[{index}].last_successful_sync",
            )
        except NotificationValidationError as exc:
            raise AlertContextError(str(exc)) from exc
        limit = timedelta(seconds=float(interval) * slack)
        age = now - last_sync
        if age <= limit:  # strict > per backup/README.md §8
            continue
        age_hours = age.total_seconds() / 3600.0
        params = [
            _param("folder", folder, sensitive=True),
            _param("age_hours", f"{age_hours:.1f}"),
            _param("limit_hours", f"{limit.total_seconds() / 3600.0:.1f}"),
        ]
        alerts.append(FiredAlert(
            code=rule.code, severity=rule.severity, source=rule.source,
            template=rule.template, params=tuple(params),
            dedup_window_seconds=rule.dedup_window_seconds,
            detail=rule.description,
        ))
    return alerts or None


def _storage_event_alerts(rule: AlertRule, context: dict, policy: AlertPolicy):
    events = _context_get(context, "storage_events", want=dict, required=True)
    entries = events.get(rule.trigger)
    if entries is None:
        return None
    if not isinstance(entries, (list, tuple)):
        raise AlertContextError(f"context storage_events.{rule.trigger} must be a list")
    alerts = []
    for index, entry in enumerate(entries):
        if not isinstance(entry, dict):
            raise AlertContextError(
                f"context storage_events.{rule.trigger}[{index}] must be a dict"
            )
        volume_key = entry.get("volume_key")
        if not isinstance(volume_key, str) or not volume_key:
            raise AlertContextError(
                f"context storage_events.{rule.trigger}[{index}].volume_key "
                "must be a non-empty string"
            )
        params = [_param("volume", volume_key)]
        mount = _optional_param("mount", entry.get("mount_point"), sensitive=True)
        if mount is not None:
            params.append(mount)
        reason = entry.get("reason")
        if isinstance(reason, (list, tuple)) and reason:
            params.append(_param("reasons", "; ".join(str(item) for item in reason)))
        elif isinstance(reason, str) and reason:
            params.append(_param("reasons", reason))
        alerts.append(FiredAlert(
            code=rule.code, severity=rule.severity, source=rule.source,
            template=rule.template, params=tuple(params),
            dedup_window_seconds=rule.dedup_window_seconds,
            detail=rule.description,
        ))
    return alerts or None


def _container_alerts(rule: AlertRule, context: dict, policy: AlertPolicy):
    host = _context_get(context, "host", want=dict, required=True)
    threshold = policy.container_restart_loop_threshold
    if threshold is None:
        return None  # disabled until deployment config sets a published count
    restarts = host.get("container_restarts")
    if restarts is None:
        return None
    if isinstance(restarts, bool) or not isinstance(restarts, int) or restarts < 0:
        raise AlertContextError("context host.container_restarts must be a non-negative int")
    if restarts < threshold:
        return None
    return [FiredAlert(
        code=rule.code, severity=rule.severity, source=rule.source,
        template=rule.template,
        params=(_param("restarts", restarts),),
        dedup_window_seconds=rule.dedup_window_seconds,
        detail=rule.description,
    )]


def _thermal_alerts(rule: AlertRule, context: dict, policy: AlertPolicy):
    host = _context_get(context, "host", want=dict, required=True)
    if rule.trigger == "host_thermal_throttling":
        throttling = host.get("thermal_throttling")
        if throttling is None or throttling is False:
            return None
        if not isinstance(throttling, bool):
            raise AlertContextError("context host.thermal_throttling must be a bool")
        return [FiredAlert(
            code=rule.code, severity=rule.severity, source=rule.source,
            template=rule.template,
            dedup_window_seconds=rule.dedup_window_seconds,
            detail=rule.description,
        )]
    temperature = host.get("temperature_c")
    if temperature is None:
        return None
    if isinstance(temperature, bool) or not isinstance(temperature, (int, float)):
        raise AlertContextError("context host.temperature_c must be a number")
    temperature = float(temperature)
    if temperature != temperature or temperature in (float("inf"), float("-inf")):
        raise AlertContextError("context host.temperature_c must be finite")
    limit = (policy.admission_temperature_reject_c
             if rule.trigger == "host_thermal_overheat"
             else policy.admission_temperature_warning_c)
    if temperature < limit:
        return None
    return [FiredAlert(
        code=rule.code, severity=rule.severity, source=rule.source,
        template=rule.template,
        params=(_param("temperature_c", f"{temperature:g}"),
                _param("limit_c", f"{limit:g}")),
        dedup_window_seconds=rule.dedup_window_seconds,
        detail=rule.description,
    )]


def _network_alerts(rule: AlertRule, context: dict, policy: AlertPolicy):
    floor = policy.network_issue_bandwidth_floor_kbps
    if floor is None:
        return None  # disabled until evidence/config sets a published floor
    host = _context_get(context, "host", want=dict, required=True)
    bandwidth = host.get("available_bandwidth_kbps")
    if bandwidth is None:
        return None
    if isinstance(bandwidth, bool) or not isinstance(bandwidth, (int, float)) or bandwidth < 0:
        raise AlertContextError(
            "context host.available_bandwidth_kbps must be a non-negative number"
        )
    if float(bandwidth) >= floor:
        return None
    return [FiredAlert(
        code=rule.code, severity=rule.severity, source=rule.source,
        template=rule.template,
        params=(_param("bandwidth_kbps", f"{float(bandwidth):g}"),
                _param("floor_kbps", f"{floor:g}")),
        dedup_window_seconds=rule.dedup_window_seconds,
        detail=rule.description,
    )]


def _telemetry_alerts(rule: AlertRule, context: dict, policy: AlertPolicy):
    telemetry = _context_get(context, "telemetry", want=dict, required=True)
    stale_sources = telemetry.get("stale_sources")
    if stale_sources is None:
        return None
    if not isinstance(stale_sources, (list, tuple)):
        raise AlertContextError("context telemetry.stale_sources must be a list")
    if not stale_sources:
        return None
    return [FiredAlert(
        code=rule.code, severity=rule.severity, source=rule.source,
        template=rule.template,
        params=(_param("sources", "; ".join(str(item) for item in stale_sources)),),
        dedup_window_seconds=rule.dedup_window_seconds,
        detail=rule.description,
    )]


_TRIGGER_EVALUATORS = {
    "volume_threshold_warning": _volume_alerts,
    "volume_threshold_critical": _volume_alerts,
    "admission_outcome_rejected": _admission_alerts,
    "admission_outcome_warned": _admission_alerts,
    "download_paused": _download_paused_alerts,
    "backup_job_failed": _backup_failed_alerts,
    "backup_stale": _backup_stale_alerts,
    "drive_event_attached": _storage_event_alerts,
    "drive_event_removed": _storage_event_alerts,
    "drive_event_unexpected_disconnect": _storage_event_alerts,
    "eject_event_blocked": _storage_event_alerts,
    "eject_event_completed": _storage_event_alerts,
    "migration_event_completed": _storage_event_alerts,
    "migration_event_failed": _storage_event_alerts,
    "container_restart_loop": _container_alerts,
    "host_thermal_warning": _thermal_alerts,
    "host_thermal_overheat": _thermal_alerts,
    "host_thermal_throttling": _thermal_alerts,
    "host_network_issue": _network_alerts,
    "telemetry_stale": _telemetry_alerts,
}


#: The §12 event classes, each mapped to a rule (severity choices are A7
#: design decisions documented in monitoring/README.md; thresholds come only
#: from published module values or stay disabled).
DEFAULT_ALERT_RULES: Tuple[AlertRule, ...] = (
    AlertRule(code="storage_capacity_warning", severity=AlertSeverity.WARNING,
              source="storage", trigger="volume_threshold_warning",
              description="Drive health or capacity warning (storage §7.4 warning level)",
              template="Storage capacity warning on volume '{volume}' (level: {level})",
              requires=("volumes",), dedup_window_seconds=0),
    AlertRule(code="storage_capacity_critical", severity=AlertSeverity.CRITICAL,
              source="storage", trigger="volume_threshold_critical",
              description="Storage at/above §7.4 critical level (85 %) or beyond",
              template="Storage capacity critical on volume '{volume}' (level: {level})",
              requires=("volumes",), dedup_window_seconds=0),
    AlertRule(code="playback_admission_rejected", severity=AlertSeverity.WARNING,
              source="monitoring", trigger="admission_outcome_rejected",
              description="Playback admission rejected (§12: admission decisions)",
              template="Playback admission rejected for a new stream",
              requires=("admission",), dedup_window_seconds=0),
    AlertRule(code="playback_admission_warned", severity=AlertSeverity.INFO,
              source="monitoring", trigger="admission_outcome_warned",
              description="Playback admitted with warning (§12: admission decisions)",
              template="Playback admission warning for a new stream",
              requires=("admission",), dedup_window_seconds=0),
    AlertRule(code="download_paused", severity=AlertSeverity.INFO,
              source="media", trigger="download_paused",
              description="Download paused due to storage/resource pressure (§9.2)",
              template="Download paused due to storage/resource pressure",
              requires=("media",), dedup_window_seconds=0),
    AlertRule(code="backup_job_failed", severity=AlertSeverity.CRITICAL,
              source="backup", trigger="backup_job_failed",
              description="Backup job failure (§12); job identifiers are sensitive",
              template="Backup job failed: {job}",
              requires=("backup",), dedup_window_seconds=0),
    AlertRule(code="backup_stale", severity=AlertSeverity.WARNING,
              source="backup", trigger="backup_stale",
              description="Stale backup (older than interval × slack; backup/README §8)",
              template="Backup for '{folder}' is stale ({age_hours} h since last sync, "
                       "limit {limit_hours} h)",
              requires=("backup", "now"), dedup_window_seconds=0),
    AlertRule(code="drive_attached", severity=AlertSeverity.INFO,
              source="storage", trigger="drive_event_attached",
              description="Drive attached (§12)",
              template="Drive attached: '{volume}'",
              requires=("storage_events",), dedup_window_seconds=0),
    AlertRule(code="drive_removed", severity=AlertSeverity.WARNING,
              source="storage", trigger="drive_event_removed",
              description="Drive removed (§12; §11.2 notify administrators)",
              template="Drive removed: '{volume}'",
              requires=("storage_events",), dedup_window_seconds=0),
    AlertRule(code="drive_unexpected_disconnect", severity=AlertSeverity.CRITICAL,
              source="storage", trigger="drive_event_unexpected_disconnect",
              description="Drive unexpectedly disconnected (§12; §11.2)",
              template="Drive unexpectedly disconnected: '{volume}'",
              requires=("storage_events",), dedup_window_seconds=0),
    AlertRule(code="ejection_blocked", severity=AlertSeverity.WARNING,
              source="storage", trigger="eject_event_blocked",
              description="Ejection blocked (§12; storage eject refusals)",
              template="Ejection blocked for volume '{volume}'",
              requires=("storage_events",), dedup_window_seconds=0),
    AlertRule(code="ejection_completed", severity=AlertSeverity.INFO,
              source="storage", trigger="eject_event_completed",
              description="Ejection completed (§12)",
              template="Ejection completed for volume '{volume}'",
              requires=("storage_events",), dedup_window_seconds=0),
    AlertRule(code="migration_completed", severity=AlertSeverity.INFO,
              source="storage", trigger="migration_event_completed",
              description="Migration completed (§12)",
              template="Migration completed for volume '{volume}'",
              requires=("storage_events",), dedup_window_seconds=0),
    AlertRule(code="migration_failed", severity=AlertSeverity.CRITICAL,
              source="storage", trigger="migration_event_failed",
              description="Migration failed (§12)",
              template="Migration failed for volume '{volume}'",
              requires=("storage_events",), dedup_window_seconds=0),
    AlertRule(code="container_restart_loop", severity=AlertSeverity.CRITICAL,
              source="host", trigger="container_restart_loop",
              description="Container restart loop (§12; disabled until a repeat "
                          "threshold is configured)",
              template="Container restart loop detected ({restarts} restarts)",
              requires=("host",), dedup_window_seconds=0),
    AlertRule(code="host_thermal_issue", severity=AlertSeverity.WARNING,
              source="host", trigger="host_thermal_warning",
              description="Host thermal issue (§12; admission warning threshold)",
              template="Host temperature high: {temperature_c} °C (limit {limit_c} °C)",
              requires=("host",), dedup_window_seconds=0),
    AlertRule(code="host_thermal_overheat", severity=AlertSeverity.CRITICAL,
              source="host", trigger="host_thermal_overheat",
              description="Host overheat-level temperature (admission reject threshold)",
              template="Host temperature critical: {temperature_c} °C (limit {limit_c} °C)",
              requires=("host",), dedup_window_seconds=0),
    AlertRule(code="host_thermal_throttling", severity=AlertSeverity.CRITICAL,
              source="host", trigger="host_thermal_throttling",
              description="CPU thermally throttled (§12; §9.1 throttling signal)",
              template="Host CPU is thermally throttled",
              requires=("host",), dedup_window_seconds=0),
    AlertRule(code="host_network_issue", severity=AlertSeverity.WARNING,
              source="host", trigger="host_network_issue",
              description="Host network issue (§12; disabled until a bandwidth "
                          "floor is configured)",
              template="Host network bandwidth low: {bandwidth_kbps} kbps "
                       "(floor {floor_kbps} kbps)",
              requires=("host",), dedup_window_seconds=0),
    AlertRule(code="telemetry_stale", severity=AlertSeverity.WARNING,
              source="monitoring", trigger="telemetry_stale",
              description="Telemetry sources stale (fail-closed visibility; "
                          "Phase 10 gate: failures are detected, never hidden)",
              template="Telemetry sources stale: {sources}",
              requires=("telemetry",), dedup_window_seconds=0),
)


#: Default policy instance (published defaults; disabled rules stay off).
DEFAULT_ALERT_POLICY = AlertPolicy()


def evaluate_alert_rules(
    context: dict,
    policy: Optional[AlertPolicy] = None,
    rules: Tuple[AlertRule, ...] = DEFAULT_ALERT_RULES,
) -> List[FiredAlert]:
    """Evaluate the §12 rule matrix over a caller-provided context dict.

    Pure function: no clock (``now`` for staleness comes from the context),
    no I/O, no telemetry.  Deterministic: rules are evaluated in
    :data:`DEFAULT_ALERT_RULES` order and each rule yields its alerts in
    context order.  Rules whose required context keys are absent are
    skipped; malformed values for present keys raise
    :class:`AlertContextError` (fail closed — nothing is silently hidden).
    """
    if policy is None:
        policy = DEFAULT_ALERT_POLICY
    if not isinstance(context, dict):
        raise TypeError("context must be a dict")
    if not isinstance(policy, AlertPolicy):
        raise TypeError("policy must be an AlertPolicy")
    if not isinstance(rules, tuple) or not all(isinstance(rule, AlertRule) for rule in rules):
        raise TypeError("rules must be a tuple of AlertRule items")
    fired: List[FiredAlert] = []
    for rule in rules:
        evaluator = _TRIGGER_EVALUATORS[rule.trigger]
        if any(key not in context for key in rule.requires):
            continue
        produced = evaluator(rule, context, policy)
        if produced:
            fired.extend(produced)
    return fired


# ---------------------------------------------------------------------------
# Notification record + store (dedicated SQLite, notification-schema v1)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class NotificationRecord:
    """One stored notification (§12: visible, acknowledgeable).

    Data-layer invariants: an ``acknowledged`` record always carries
    ``ack_by`` and ``ack_at``; an ``active`` record never does (F-1 style:
    inconsistent persisted data is refused at construction and surfaced
    loudly, never silently accepted).
    """

    id: int
    severity: AlertSeverity
    source: str
    code: str
    template: str
    params: Tuple[NotificationParam, ...]
    created_at: str
    updated_at: str
    state: NotificationState
    ack_by: Optional[str] = None
    ack_at: Optional[str] = None
    count: int = 1

    def __post_init__(self) -> None:
        if isinstance(self.id, bool) or not isinstance(self.id, int) or self.id < 0:
            raise NotificationValidationError(
                "NotificationRecord.id must be a non-negative int (0 = not persisted)"
            )
        if not isinstance(self.severity, AlertSeverity):
            raise NotificationValidationError("severity must be an AlertSeverity")
        if not isinstance(self.state, NotificationState):
            raise NotificationValidationError("state must be a NotificationState")
        for name in ("source", "code", "template", "created_at", "updated_at"):
            value = getattr(self, name)
            if not isinstance(value, str) or not value:
                raise NotificationValidationError(f"{name} must be a non-empty string")
        for stamp in (self.created_at, self.updated_at):
            _parse_aware(stamp, "record timestamp")
        if self.ack_at is not None:
            _parse_aware(self.ack_at, "ack_at")
        if self.ack_by is not None and (not isinstance(self.ack_by, str) or not self.ack_by):
            raise NotificationValidationError("ack_by must be a non-empty str or None")
        object.__setattr__(self, "params", _validated_params(self.template, self.params))
        if isinstance(self.count, bool) or not isinstance(self.count, int) or self.count < 1:
            raise NotificationValidationError("count must be an int >= 1")
        if self.state is NotificationState.ACKNOWLEDGED and (
            self.ack_by is None or self.ack_at is None
        ):
            raise NotificationValidationError(
                "an acknowledged record must carry ack_by and ack_at"
            )
        if self.state is NotificationState.ACTIVE and (
            self.ack_by is not None or self.ack_at is not None
        ):
            raise NotificationValidationError(
                "an active record must not carry acknowledgement stamps"
            )

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "severity": self.severity.value,
            "source": self.source,
            "code": self.code,
            "template": self.template,
            "params": [param.to_dict() for param in self.params],
            "created_at": self.created_at,
            "updated_at": self.updated_at,
            "state": self.state.value,
            "ack_by": self.ack_by,
            "ack_at": self.ack_at,
            "count": self.count,
        }

    def render(self, audience: Audience = Audience.ADMIN) -> str:
        """Render the message for ``audience`` (§12 redaction policy)."""
        return render_message(self.template, self.params, audience)


@dataclass(frozen=True)
class AuditEvent:
    """One audit-trail entry (established storage style)."""

    id: int
    occurred_at: str
    actor: str
    category: str
    notification_id: Optional[int]
    event: str
    details: dict

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "occurred_at": self.occurred_at,
            "actor": self.actor,
            "category": self.category,
            "notification_id": self.notification_id,
            "event": self.event,
            "details": self.details,
        }


def _table_columns(conn: sqlite3.Connection, table: str) -> frozenset:
    rows = conn.execute(f"PRAGMA table_info({table})").fetchall()
    return frozenset(row["name"] for row in rows)


def _expected_shapes() -> dict:
    shapes = {}
    for statement in SCHEMA_STATEMENTS:
        marker = "CREATE TABLE IF NOT EXISTS "
        if not statement.startswith(marker):
            continue  # indexes and other DDL carry no column shapes
        start = len(marker)
        table = statement[start:statement.index(" (", start)].strip()
        column_block = statement[statement.index("(", start) + 1:statement.rindex(")")]
        columns = set()
        depth = 0
        current = []
        for char in column_block:
            if char == "(":
                depth += 1
            elif char == ")":
                depth -= 1
            if char == "," and depth == 0:
                columns.add("".join(current).strip().split()[0])
                current = []
            else:
                current.append(char)
        tail = "".join(current).strip()
        if tail:
            columns.add(tail.split()[0])
        shapes[table] = frozenset(columns)
    return shapes


def _user_tables(conn: sqlite3.Connection) -> set:
    rows = conn.execute(
        "SELECT name FROM sqlite_master WHERE type = 'table'"
        " AND name NOT LIKE 'sqlite_%'"
    ).fetchall()
    return {row["name"] for row in rows}


class NotificationStore:
    """SQLite-backed notification store — dedicated DB, ``notification-schema`` v1.

    Open contract (N1/N2 parity with the storage registry): every refused
    open raises :class:`NotificationSchemaError` with **zero writes** — the
    database is left byte-identical and repeated opens stay stable:

    * a database stamped with a different ``notification-schema`` version;
    * a database containing any non-notification table (dedicated databases
      — checked with or without a v1 stamp, finding N2);
    * a database whose notification-named tables do not match the v1 column
      sets (a name collision with foreign data is never adopted, finding N1);
    * a file that is not a readable SQLite database.

    Only an empty database, or an interrupted v1 init whose existing tables
    all match the v1 shapes, receives the recovery DDL — atomic inside one
    transaction.  Mutations run inside ``BEGIN IMMEDIATE`` (F-1 style) and
    return the record built from the same transaction's committed state
    (F-6 style).  ``authorized_actors`` gates ack/resolve (human actions);
    emission only requires a non-empty actor for audit attribution.
    """

    SCHEMA_VERSION = SCHEMA_VERSION

    def __init__(self, db_path, authorized_actors: Tuple[str, ...] = ("admin",)) -> None:
        self._db_path = str(db_path)
        if isinstance(authorized_actors, str):
            raise NotificationValidationError(
                "authorized_actors must be an iterable of actor names, not a string"
            )
        seen = []
        for actor in authorized_actors:
            if not isinstance(actor, str) or not actor.strip():
                raise NotificationValidationError(
                    "authorized_actors entries must be non-empty strings"
                )
            if actor not in seen:
                seen.append(actor)
        if not seen:
            raise NotificationValidationError(
                "authorized_actors must contain at least one actor"
            )
        self._authorized_actors = tuple(seen)
        self._initialize()

    @property
    def authorized_actors(self) -> Tuple[str, ...]:
        return self._authorized_actors

    # ------------------------------------------------------------ connections

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(self._db_path, isolation_level=None)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        try:
            yield conn
        finally:
            conn.close()

    @contextmanager
    def _write_tx(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(self._db_path, isolation_level=None)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute("BEGIN IMMEDIATE")
        try:
            yield conn
            conn.execute("COMMIT")
        except BaseException:
            try:
                conn.execute("ROLLBACK")
            except sqlite3.Error:
                pass
            raise
        finally:
            conn.close()

    # ------------------------------------------------------------ open contract

    def _initialize(self) -> None:
        """Create/stamp ``notification-schema`` v1 (N1/N2 zero-write parity)."""
        conn = sqlite3.connect(self._db_path, isolation_level=None)
        try:
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA foreign_keys = ON")
            try:
                row = conn.execute(
                    "SELECT version, applied_at FROM schema_version LIMIT 1"
                ).fetchone()
            except sqlite3.OperationalError as exc:
                if "no such table" in str(exc).lower():
                    row = None
                else:
                    raise NotificationSchemaError(
                        f"cannot read schema_version (refusing to touch this "
                        f"database): {exc}"
                    ) from exc
            except sqlite3.DatabaseError as exc:
                raise NotificationSchemaError(
                    f"not a readable SQLite database (refusing to touch it): {exc}"
                ) from exc
            tables = _user_tables(conn)
            foreign = tables - _OWN_TABLES
            if foreign:
                raise NotificationSchemaError(
                    f"database contains non-notification tables {sorted(foreign)}; "
                    "notification databases are dedicated — refusing to touch it "
                    "(it is not an Olympus Mons notification store)"
                )
            expected_shapes = _expected_shapes()
            for table in sorted(tables & _OWN_TABLES):
                actual = _table_columns(conn, table)
                if actual != expected_shapes[table]:
                    raise NotificationSchemaError(
                        f"table {table!r} exists with a non-notification shape "
                        f"(columns {sorted(actual)}); refusing to touch this "
                        "database (it is not an Olympus Mons notification store)"
                    )
            if row is not None:
                version = int(row["version"])
                if version != SCHEMA_VERSION:
                    raise NotificationSchemaError(
                        f"notification schema version is {version}, expected "
                        f"{SCHEMA_VERSION}; refusing to touch this database "
                        "(migrations are a serialized surface)"
                    )
            self._run_recovery_ddl(conn)
        finally:
            conn.close()

    def _run_recovery_ddl(self, conn: sqlite3.Connection) -> None:
        try:
            conn.execute("BEGIN IMMEDIATE")
            try:
                for statement in SCHEMA_STATEMENTS:
                    conn.execute(statement)
                conn.execute(
                    "INSERT OR IGNORE INTO schema_version (version, applied_at) "
                    "VALUES (?, ?)",
                    (SCHEMA_VERSION, _now_iso()),
                )
                conn.execute("COMMIT")
            except BaseException:
                try:
                    conn.execute("ROLLBACK")
                except sqlite3.Error:
                    pass
                raise NotificationSchemaError(
                    "schema initialization failed and was rolled back; the "
                    "database is unchanged"
                ) from None
        except sqlite3.Error as exc:
            raise NotificationSchemaError(
                f"cannot initialize the notification schema (refusing): {exc}"
            ) from exc

    # ------------------------------------------------------------ helpers

    def _require_actor(self, actor) -> str:
        if actor is None or not isinstance(actor, str) or not actor.strip():
            raise NotificationValidationError("actor is required for this operation")
        return actor

    def _authorize(self, actor: str) -> None:
        if actor not in self._authorized_actors:
            raise NotificationPermissionError(
                f"actor {actor!r} is not authorized for this operation"
            )

    def _record_event(
        self,
        conn: sqlite3.Connection,
        *,
        actor: str,
        category: str,
        event: str,
        notification_id: Optional[int],
        details: dict,
    ) -> int:
        cur = conn.execute(
            "INSERT INTO audit_events (occurred_at, actor, category, notification_id,"
            " event, details) VALUES (?, ?, ?, ?, ?, ?)",
            (
                _now_iso(),
                str(actor),
                str(category),
                notification_id,
                str(event),
                json.dumps(details, sort_keys=True, default=str),
            ),
        )
        return int(cur.lastrowid)

    @staticmethod
    def _to_record(row: sqlite3.Row) -> NotificationRecord:
        try:
            params_data = json.loads(row["params"])
            if not isinstance(params_data, list):
                raise ValueError("params must be a JSON list")
            params = tuple(
                NotificationParam(
                    name=entry["name"],
                    value=entry["value"],
                    sensitive=bool(entry["sensitive"]),
                )
                for entry in params_data
            )
            record = NotificationRecord(
                id=int(row["id"]),
                severity=AlertSeverity(row["severity"]),
                source=row["source"],
                code=row["code"],
                template=row["template"],
                params=params,
                created_at=row["created_at"],
                updated_at=row["updated_at"],
                state=NotificationState(row["state"]),
                ack_by=row["ack_by"],
                ack_at=row["ack_at"],
                count=int(row["count"]),
            )
        except (KeyError, TypeError, ValueError, MessageFormatError) as exc:
            raise NotificationValidationError(
                f"persisted notification row is corrupt: {exc}"
            ) from exc
        return record

    # ------------------------------------------------------------ emit

    @staticmethod
    def _params_identity(params) -> str:
        """Order-insensitive identity of an alert's persisted params.

        Accepts ``NotificationParam`` items (write side) and the decoded
        JSON dicts (read side) — both normalize to the same canonical
        string.  The params JSON IS the record's target identity (volume
        keys, folder names, level values): two emissions of the same rule
        against DIFFERENT targets carry different identities and must never
        coalesce (SPR2-A7-05 M1 — one alert swallowing another was the
        defect).

        ``detail`` params are EXCLUDED from the identity (SPR2-A8-15 L-B):
        they carry human audit flavor an emitter call may add on top of the
        same underlying event, and the matrix path can never produce them —
        including them would split the M3 cross-path coalesce (the same
        event arriving through both paths at one instant must be ONE
        record).  Target-bearing params (volume/folder keys, levels,
        measurements) always participate.
        """
        entries = []
        for param in params:
            if isinstance(param, NotificationParam):
                entry = param.to_dict()
            elif isinstance(param, dict):
                entry = {
                    "name": param.get("name"),
                    "value": param.get("value"),
                    "sensitive": bool(param.get("sensitive", False)),
                }
            else:
                raise ValueError(f"params entry is not a param: {param!r}")
            if entry.get("name") in _IDENTITY_EXCLUDED_PARAMS:
                continue  # L-B: audit flavor, never part of the identity
            entries.append(entry)
        return json.dumps(
            sorted(entries, key=lambda entry: str(entry["name"])),
            sort_keys=True, default=str,
        )

    @staticmethod
    def _coalesced_shape(alert: FiredAlert, row: sqlite3.Row):
        """The ``(template, params)`` a coalesce persists (L-B, SPR2-A7-06).

        Identity-bearing params are equal by construction; only the
        identity-excluded ``detail`` can differ.  Rules: the newest detail
        wins; a detail-less repeat (the matrix path) KEEPS the stored detail
        and the stored template that renders it — otherwise an emitter-first
        record (template ``… detail={detail}``) would be rewritten with
        params that no longer cover its template (a corrupt, unreadable
        row).  Returns ``None`` when no consistent shape exists — the caller
        then creates a new record (a duplicate, never a lost alert).

        The third element lists stored ``detail`` entries the newest detail
        REPLACES (SPR2-A8-21 F-5): the caller copies them into the coalesce
        audit row, flagged sensitive, so a superseded detail is never lost.
        """
        incoming = [param.to_dict() for param in alert.params]
        incoming_names = {entry["name"] for entry in incoming}
        try:
            stored = json.loads(row["params"])
            replaced = [
                {"name": entry["name"], "value": entry["value"],
                 "sensitive": True}   # audit copy: always treated as sensitive
                for entry in stored
                if isinstance(entry, dict)
                and entry.get("name") in _IDENTITY_EXCLUDED_PARAMS
                and entry.get("name") in incoming_names
                and not any(new["name"] == entry.get("name")
                            and new["value"] == entry.get("value")
                            for new in incoming)
            ]
            stored_extra = [
                {"name": entry["name"], "value": entry["value"],
                 "sensitive": bool(entry.get("sensitive", False))}
                for entry in stored
                if isinstance(entry, dict)
                and entry.get("name") in _IDENTITY_EXCLUDED_PARAMS
                and entry.get("name") not in incoming_names
            ]
        except (ValueError, TypeError, KeyError):
            return None
        if stored_extra:
            template = row["template"]   # it may render the kept detail
            params = incoming + stored_extra
        else:
            template = alert.template    # newest shape (and newest detail)
            params = incoming
        names = {entry["name"] for entry in params}
        if not isinstance(template, str) or _template_fields(template) - names:
            return None
        return template, params, replaced

    def emit(
        self,
        alert: FiredAlert,
        *,
        actor: str,
        now=None,
    ) -> Tuple[NotificationRecord, bool]:
        """Emit one fired alert; coalesce repeats into the active record.

        Same ``(code, source, params-identity)`` with an **active** record
        whose ``created_at`` is within the alert's dedup window updates that
        record's ``count`` instead of creating a duplicate (identical params
        by construction; M1: a same-rule emission for a DIFFERENT target —
        e.g. two volumes at one sweep instant — is a distinct record and is
        never swallowed).  Otherwise a new active record is created.
        A ``detail`` param is excluded from the identity (L-B): the same
        event through the matrix and emitter paths at one instant is ONE
        record; on coalesce the newest detail wins and a detail-less repeat
        keeps the stored detail (see :meth:`_coalesced_shape`).
        Returns ``(record, created)`` built from the same write transaction
        (F-6).
        """
        if not isinstance(alert, FiredAlert):
            raise TypeError("emit requires a FiredAlert")
        actor = self._require_actor(actor)
        when = _parse_aware(now, "now") if now is not None else datetime.now(timezone.utc)
        stamp = _iso(when)
        window = timedelta(seconds=alert.dedup_window_seconds)
        identity = self._params_identity(alert.params)
        with self._write_tx() as conn:
            # Newest ACTIVE records for this rule; the scan is bounded — if a
            # legit coalesce partner sat deeper than the bound, the emission
            # creates a NEW record (a duplicate, never a lost alert).
            rows = conn.execute(
                "SELECT * FROM notifications WHERE code = ? AND source = ? "
                "AND state = 'active' ORDER BY id DESC LIMIT 100",
                (alert.code, alert.source),
            ).fetchall()
            for row in rows:
                try:
                    created_at = _parse_aware(row["created_at"], "created_at")
                except NotificationValidationError:
                    continue  # corrupt stamp: never coalesce (fail safe)
                if when - created_at > window:
                    continue  # outside the window (rows are id-DESC; window
                              # checks are per-row, not a scan cutoff)
                try:
                    stored_identity = self._params_identity(
                        json.loads(row["params"]))
                except (ValueError, TypeError, KeyError):
                    continue  # corrupt params JSON: never coalesce into it
                if stored_identity != identity:
                    continue  # different target: distinct record (M1)
                merged = self._coalesced_shape(alert, row)
                if merged is None:
                    continue  # cannot merge safely: new record (fail safe)
                merged_template, merged_params, replaced = merged
                new_count = int(row["count"]) + 1
                conn.execute(
                    "UPDATE notifications SET template = ?, params = ?, "
                    "updated_at = ?, count = ? WHERE id = ?",
                    (
                        merged_template,
                        json.dumps(merged_params, sort_keys=True, default=str),
                        stamp,
                        new_count,
                        int(row["id"]),
                    ),
                )
                self._record_event(
                    conn, actor=actor, category="notifications",
                    event="notification_coalesced", notification_id=int(row["id"]),
                    details=dict(
                        {
                            "code": alert.code, "source": alert.source,
                            "previous_count": int(row["count"]),
                            "count": new_count,
                            "window_seconds": alert.dedup_window_seconds,
                        },
                        # F-5: the superseded detail survives in the audit,
                        # flagged sensitive (render/serve it as such).
                        **({"replaced_detail": replaced[0]} if replaced else {}),
                    ),
                )
                updated = self._fetch_in_tx(conn, int(row["id"]))
                return updated, False
            cur = conn.execute(
                "INSERT INTO notifications (severity, source, code, template, params,"
                " created_at, updated_at, state, ack_by, ack_at, count)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, 'active', NULL, NULL, 1)",
                (
                    alert.severity.value,
                    alert.source,
                    alert.code,
                    alert.template,
                    json.dumps(
                        [param.to_dict() for param in alert.params],
                        sort_keys=True, default=str,
                    ),
                    stamp,
                    stamp,
                ),
            )
            notification_id = int(cur.lastrowid)
            self._record_event(
                conn, actor=actor, category="notifications",
                event="notification_emitted", notification_id=notification_id,
                details={"code": alert.code, "source": alert.source,
                         "severity": alert.severity.value, "count": 1},
            )
            record = self._fetch_in_tx(conn, notification_id)
            return record, True

    # ------------------------------------------------------------ ack/resolve

    def _audit_refusal(
        self,
        *,
        event: str,
        actor: str,
        notification_id: Optional[int],
        details: dict,
    ) -> None:
        """Record a refusal audit event in its own committed transaction.

        Refusal audits must outlive the refused operation: they are written
        in a separate transaction (the refused mutation itself wrote nothing).
        """
        with self._write_tx() as conn:
            self._record_event(
                conn, actor=actor, category="acknowledgement",
                event=event, notification_id=notification_id,
                details=details,
            )

    def ack(self, notification_id: int, *, actor: str, now=None) -> NotificationRecord:
        """Acknowledge a notification (§12); requires an authorized actor."""
        actor = self._require_actor(actor)
        when = _parse_aware(now, "now") if now is not None else datetime.now(timezone.utc)
        stamp = _iso(when)
        try:
            self._authorize(actor)
        except NotificationPermissionError:
            self._audit_refusal(
                event="notification_ack_refused", actor=actor,
                notification_id=None,
                details={"reason": "actor_not_authorized",
                         "notification_id": int(notification_id)},
            )
            raise
        with self._write_tx() as conn:
            row = self._row_in_tx(conn, notification_id)
            refusal_reason = None
            if row is None:
                refusal_reason = "notification_not_found"
            else:
                record_id = int(row["id"])
                state = row["state"]
                if state == NotificationState.RESOLVED.value:
                    refusal_reason = "resolved_record_is_terminal"
                elif state == NotificationState.ACKNOWLEDGED.value:
                    self._record_event(
                        conn, actor=actor, category="acknowledgement",
                        event="notification_ack_noop", notification_id=record_id,
                        details={"reason": "already_acknowledged"},
                    )
                    return self._to_record(self._row_in_tx(conn, record_id))
                else:
                    conn.execute(
                        "UPDATE notifications SET state = 'acknowledged', ack_by = ?, "
                        "ack_at = ?, updated_at = ? WHERE id = ?",
                        (actor, stamp, stamp, record_id),
                    )
                    self._record_event(
                        conn, actor=actor, category="acknowledgement",
                        event="notification_acked", notification_id=record_id,
                        details={"previous_state": state},
                    )
                    return self._to_record(self._row_in_tx(conn, record_id))
        # Refusals (nothing written inside the transaction): audit, then raise.
        if refusal_reason == "notification_not_found":
            self._audit_refusal(
                event="notification_ack_refused", actor=actor, notification_id=None,
                details={"reason": refusal_reason,
                         "notification_id": int(notification_id)},
            )
            raise NotificationNotFound(
                f"no notification with id {notification_id!r}"
            )
        self._audit_refusal(
            event="notification_ack_refused", actor=actor,
            notification_id=int(notification_id),
            details={"reason": refusal_reason,
                     "notification_id": int(notification_id)},
        )
        raise NotificationStateError(
            "cannot acknowledge a resolved notification"
        )

    def resolve(self, notification_id: int, *, actor: str, now=None) -> NotificationRecord:
        """Resolve a notification; requires an authorized actor."""
        actor = self._require_actor(actor)
        when = _parse_aware(now, "now") if now is not None else datetime.now(timezone.utc)
        stamp = _iso(when)
        try:
            self._authorize(actor)
        except NotificationPermissionError:
            self._audit_refusal(
                event="notification_resolve_refused", actor=actor,
                notification_id=None,
                details={"reason": "actor_not_authorized",
                         "notification_id": int(notification_id)},
            )
            raise
        with self._write_tx() as conn:
            row = self._row_in_tx(conn, notification_id)
            refusal_reason = None
            if row is None:
                refusal_reason = "notification_not_found"
            else:
                record_id = int(row["id"])
                state = row["state"]
                if state == NotificationState.RESOLVED.value:
                    self._record_event(
                        conn, actor=actor, category="acknowledgement",
                        event="notification_resolve_noop", notification_id=record_id,
                        details={"reason": "already_resolved"},
                    )
                    return self._to_record(self._row_in_tx(conn, record_id))
                conn.execute(
                    "UPDATE notifications SET state = 'resolved', updated_at = ? "
                    "WHERE id = ?",
                    (stamp, record_id),
                )
                self._record_event(
                    conn, actor=actor, category="acknowledgement",
                    event="notification_resolved", notification_id=record_id,
                    details={"previous_state": state},
                )
                return self._to_record(self._row_in_tx(conn, record_id))
        if refusal_reason == "notification_not_found":
            self._audit_refusal(
                event="notification_resolve_refused", actor=actor,
                notification_id=None,
                details={"reason": refusal_reason,
                         "notification_id": int(notification_id)},
            )
            raise NotificationNotFound(
                f"no notification with id {notification_id!r}"
            )
        # resolve has no terminal-state refusal (resolved → resolved is a no-op),
        # so this point is unreachable; kept for defense in depth.
        raise NotificationStateError(  # pragma: no cover
            f"cannot resolve notification from state {refusal_reason!r}"
        )

    # ------------------------------------------------------------ reads

    def get(self, notification_id: int) -> NotificationRecord:
        """Read one notification by id (raises NotificationNotFound)."""
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM notifications WHERE id = ?", (int(notification_id),)
            ).fetchone()
        if row is None:
            raise NotificationNotFound(f"no notification with id {notification_id!r}")
        return self._to_record(row)

    def list(
        self,
        *,
        severity: Optional[AlertSeverity] = None,
        source: Optional[str] = None,
        state: Optional[NotificationState] = None,
        limit: Optional[int] = None,
    ) -> List[NotificationRecord]:
        """List notifications with severity/source/state filters (newest first)."""
        if severity is not None and not isinstance(severity, AlertSeverity):
            raise NotificationValidationError("severity must be an AlertSeverity or None")
        if state is not None and not isinstance(state, NotificationState):
            raise NotificationValidationError("state must be a NotificationState or None")
        if source is not None and (not isinstance(source, str) or not source):
            raise NotificationValidationError("source must be a non-empty str or None")
        if limit is not None:
            if isinstance(limit, bool) or not isinstance(limit, int) or limit <= 0:
                raise NotificationValidationError("limit must be a positive int or None")
        clauses, values = [], []
        if severity is not None:
            clauses.append("severity = ?")
            values.append(severity.value)
        if source is not None:
            clauses.append("source = ?")
            values.append(source)
        if state is not None:
            clauses.append("state = ?")
            values.append(state.value)
        sql = "SELECT * FROM notifications"
        if clauses:
            sql += " WHERE " + " AND ".join(clauses)
        sql += " ORDER BY id DESC"
        if limit is not None:
            sql += " LIMIT ?"
            values.append(limit)
        with self._connect() as conn:
            rows = conn.execute(sql, tuple(values)).fetchall()
        return [self._to_record(row) for row in rows]

    def events(
        self,
        *,
        notification_id: Optional[int] = None,
        category: Optional[str] = None,
        limit: int = 100,
    ) -> List[AuditEvent]:
        """List audit events (newest first), optionally filtered."""
        if notification_id is not None:
            if isinstance(notification_id, bool) or not isinstance(notification_id, int):
                raise NotificationValidationError(
                    "notification_id must be an int or None"
                )
        if category is not None and (not isinstance(category, str) or not category):
            raise NotificationValidationError("category must be a non-empty str or None")
        if isinstance(limit, bool) or not isinstance(limit, int) or limit <= 0:
            raise NotificationValidationError("limit must be a positive int")
        clauses, values = [], []
        if notification_id is not None:
            clauses.append("notification_id = ?")
            values.append(notification_id)
        if category is not None:
            clauses.append("category = ?")
            values.append(category)
        sql = "SELECT * FROM audit_events"
        if clauses:
            sql += " WHERE " + " AND ".join(clauses)
        sql += " ORDER BY id DESC LIMIT ?"
        values.append(limit)
        with self._connect() as conn:
            rows = conn.execute(sql, tuple(values)).fetchall()
        events = []
        for row in rows:
            try:
                details = json.loads(row["details"])
                if not isinstance(details, dict):
                    raise ValueError("details must be a JSON object")
            except (ValueError, TypeError) as exc:
                raise NotificationValidationError(
                    f"persisted audit row is corrupt: {exc}"
                ) from exc
            events.append(AuditEvent(
                id=int(row["id"]),
                occurred_at=row["occurred_at"],
                actor=row["actor"],
                category=row["category"],
                notification_id=row["notification_id"],
                event=row["event"],
                details=details,
            ))
        return events

    # ------------------------------------------------------------ tx helpers

    @staticmethod
    def _row_in_tx(conn: sqlite3.Connection, notification_id: int):
        return conn.execute(
            "SELECT * FROM notifications WHERE id = ?", (int(notification_id),)
        ).fetchone()

    @classmethod
    def _fetch_in_tx(cls, conn: sqlite3.Connection, notification_id: int) -> NotificationRecord:
        row = cls._row_in_tx(conn, notification_id)
        if row is None:  # pragma: no cover - impossible inside the same tx
            raise NotificationNotFound(
                f"notification {notification_id} vanished inside its own transaction"
            )
        return cls._to_record(row)
