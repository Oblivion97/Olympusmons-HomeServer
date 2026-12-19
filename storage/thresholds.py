"""Capacity threshold engine (ARCHITECTURE §7.4) — pure, unit-tested.

Given used/capacity bytes (and optionally inode usage), returns the threshold
level and the required behaviors per §7.4:

============= ========= =====================================================
Threshold (%) Level     Required behavior
============= ========= =====================================================
70            Notice    Show capacity trend in the admin dashboard
80            Warning   Notify administrators; forecast exhaustion
85            Critical  Reject non-essential large writes and new downloads
                        if they risk reserve
90            Protection Pause new downloads to the volume; block new
                        allocations
95            Emergency Stop non-essential writes and protect
                        filesystem/database headroom
============= ========= =====================================================

Non-negotiable semantics carried in the returned behaviors:

* an existing read-only stream is NEVER stopped because a volume crossed a
  warning threshold (``allow_existing_streams`` is always ``True``);
* backup data is never deleted to make room for media — the engine never
  emits any "free space by deleting X" behavior at all;
* thresholds do not replace per-write free-bytes checks: at/above Critical the
  engine requires an explicit reserve check before large writes.

The function is pure: no clock, no I/O, no adapter.  Inode usage is evaluated
with the same levels and the final level is the higher (more severe) of the
byte and inode levels.  Threshold configuration must be strictly increasing;
misordered or out-of-range configuration raises :class:`ThresholdConfigError`.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Optional, Tuple

__all__ = [
    "DEFAULT_THRESHOLD_POLICY",
    "ThresholdBehaviors",
    "ThresholdConfigError",
    "ThresholdDecision",
    "ThresholdLevel",
    "ThresholdPolicy",
    "UsageSnapshot",
    "evaluate_thresholds",
]


class ThresholdLevel(str, Enum):
    """Severity levels of the §7.4 policy, ordered from OK to EMERGENCY."""

    OK = "ok"
    NOTICE = "notice"
    WARNING = "warning"
    CRITICAL = "critical"
    PROTECTION = "protection"
    EMERGENCY = "emergency"

    @property
    def severity(self) -> int:
        return _LEVEL_ORDER.index(self)


_LEVEL_ORDER: Tuple[ThresholdLevel, ...] = (
    ThresholdLevel.OK,
    ThresholdLevel.NOTICE,
    ThresholdLevel.WARNING,
    ThresholdLevel.CRITICAL,
    ThresholdLevel.PROTECTION,
    ThresholdLevel.EMERGENCY,
)


class ThresholdConfigError(ValueError):
    """Threshold configuration is invalid (misordered or out of range)."""


@dataclass(frozen=True)
class ThresholdPolicy:
    """Configurable per-volume thresholds, in percent (0–100)."""

    notice: float = 70.0
    warning: float = 80.0
    critical: float = 85.0
    protection: float = 90.0
    emergency: float = 95.0

    def __post_init__(self) -> None:
        values = (self.notice, self.warning, self.critical, self.protection, self.emergency)
        names = ("notice", "warning", "critical", "protection", "emergency")
        for name, value in zip(names, values):
            if not isinstance(value, (int, float)) or isinstance(value, bool):
                raise ThresholdConfigError(f"threshold {name!r} must be a number")
            if not (0 < float(value) <= 100.0):
                raise ThresholdConfigError(
                    f"threshold {name!r} must be in (0, 100]; got {value!r}"
                )
        for name_lo, name_hi, v_lo, v_hi in zip(names, names[1:], values, values[1:]):
            if not (v_lo < v_hi):
                raise ThresholdConfigError(
                    f"thresholds must be strictly increasing: {name_lo!r} < {name_hi!r} "
                    f"required ({v_lo!r} >= {v_hi!r})"
                )

    def level_for_ratio(self, ratio: float) -> ThresholdLevel:
        """Map a usage ratio (0.0–1.0+) onto the §7.4 levels (>= boundary)."""
        if ratio >= self.emergency / 100.0:
            return ThresholdLevel.EMERGENCY
        if ratio >= self.protection / 100.0:
            return ThresholdLevel.PROTECTION
        if ratio >= self.critical / 100.0:
            return ThresholdLevel.CRITICAL
        if ratio >= self.warning / 100.0:
            return ThresholdLevel.WARNING
        if ratio >= self.notice / 100.0:
            return ThresholdLevel.NOTICE
        return ThresholdLevel.OK


DEFAULT_THRESHOLD_POLICY = ThresholdPolicy()


@dataclass(frozen=True)
class UsageSnapshot:
    """A point-in-time usage observation (inputs come from the caller's
    usage probe; the engine itself performs no I/O)."""

    used_bytes: int
    capacity_bytes: int
    used_inodes: Optional[int] = None
    total_inodes: Optional[int] = None
    read_only: bool = False

    def __post_init__(self) -> None:
        for name in ("used_bytes", "capacity_bytes", "used_inodes", "total_inodes"):
            value = getattr(self, name)
            if value is not None and (not isinstance(value, int) or isinstance(value, bool)):
                raise ValueError(f"{name} must be an integer")
        if self.used_bytes < 0:
            raise ValueError("used_bytes must be >= 0")
        if self.used_inodes is not None and self.used_inodes < 0:
            raise ValueError("used_inodes must be >= 0")

    @property
    def byte_usage_ratio(self) -> float:
        return self.used_bytes / self.capacity_bytes

    @property
    def inode_usage_ratio(self) -> Optional[float]:
        if self.total_inodes is None:
            return None
        return self.used_inodes / self.total_inodes


@dataclass(frozen=True)
class ThresholdBehaviors:
    """Required behaviors for a level (cumulative from lower levels).

    Semantics per ARCHITECTURE §7.4:

    * ``show_capacity_trend`` — display the capacity trend in the admin
      dashboard (Notice and above).
    * ``notify_admins`` + ``forecast_exhaustion`` — notify and forecast
      (Warning and above).
    * ``require_reserve_check`` — reject non-essential large writes and new
      downloads unless a preflight proves they stay inside the reserve
      (Critical and above).  This supplements, never replaces, per-write
      free-bytes checks.
    * ``pause_new_downloads`` + ``block_new_allocations`` (Protection and
      above).
    * ``stop_nonessential_writes`` + ``protect_headroom`` (Emergency).
    * ``allow_existing_streams`` is **always True**: an existing read-only
      stream is never stopped merely because a threshold was crossed, and
      backup data is never sacrificed for media.
    """

    show_capacity_trend: bool = False
    notify_admins: bool = False
    forecast_exhaustion: bool = False
    require_reserve_check: bool = False
    pause_new_downloads: bool = False
    block_new_allocations: bool = False
    stop_nonessential_writes: bool = False
    protect_headroom: bool = False
    allow_existing_streams: bool = True

    def as_dict(self) -> dict:
        """Flat dict of the behaviors (for audit entries and API consumers)."""
        return {
            "show_capacity_trend": self.show_capacity_trend,
            "notify_admins": self.notify_admins,
            "forecast_exhaustion": self.forecast_exhaustion,
            "require_reserve_check": self.require_reserve_check,
            "pause_new_downloads": self.pause_new_downloads,
            "block_new_allocations": self.block_new_allocations,
            "stop_nonessential_writes": self.stop_nonessential_writes,
            "protect_headroom": self.protect_headroom,
            "allow_existing_streams": self.allow_existing_streams,
        }


_BEHAVIORS_BY_LEVEL = {
    ThresholdLevel.OK: ThresholdBehaviors(),
    ThresholdLevel.NOTICE: ThresholdBehaviors(show_capacity_trend=True),
    ThresholdLevel.WARNING: ThresholdBehaviors(
        show_capacity_trend=True,
        notify_admins=True,
        forecast_exhaustion=True,
    ),
    ThresholdLevel.CRITICAL: ThresholdBehaviors(
        show_capacity_trend=True,
        notify_admins=True,
        forecast_exhaustion=True,
        require_reserve_check=True,
    ),
    ThresholdLevel.PROTECTION: ThresholdBehaviors(
        show_capacity_trend=True,
        notify_admins=True,
        forecast_exhaustion=True,
        require_reserve_check=True,
        pause_new_downloads=True,
        block_new_allocations=True,
    ),
    ThresholdLevel.EMERGENCY: ThresholdBehaviors(
        show_capacity_trend=True,
        notify_admins=True,
        forecast_exhaustion=True,
        require_reserve_check=True,
        pause_new_downloads=True,
        block_new_allocations=True,
        stop_nonessential_writes=True,
        protect_headroom=True,
    ),
}


@dataclass(frozen=True)
class ThresholdDecision:
    """Result of one threshold evaluation."""

    level: ThresholdLevel
    byte_level: ThresholdLevel
    inode_level: Optional[ThresholdLevel]
    byte_usage_ratio: float
    inode_usage_ratio: Optional[float]
    behaviors: ThresholdBehaviors
    read_only: bool
    note: str = ""


def evaluate_thresholds(
    usage: UsageSnapshot,
    policy: ThresholdPolicy = DEFAULT_THRESHOLD_POLICY,
) -> ThresholdDecision:
    """Evaluate one :class:`UsageSnapshot` against a :class:`ThresholdPolicy`.

    Raises:
        ValueError: for non-positive capacity, inconsistent inode inputs, or
            negative used values (validated by :class:`UsageSnapshot`).
    """
    if not isinstance(usage, UsageSnapshot):
        raise TypeError("usage must be a UsageSnapshot")
    if not isinstance(policy, ThresholdPolicy):
        raise TypeError("policy must be a ThresholdPolicy")
    if usage.capacity_bytes is None or usage.capacity_bytes <= 0:
        raise ValueError("capacity_bytes must be a positive integer")
    if (usage.used_inodes is None) != (usage.total_inodes is None):
        raise ValueError(
            "inode inputs are inconsistent: provide used_inodes and total_inodes together"
        )
    if usage.total_inodes is not None and usage.total_inodes <= 0:
        raise ValueError("total_inodes must be a positive integer")

    byte_level = policy.level_for_ratio(usage.byte_usage_ratio)
    inode_level = None
    inode_ratio = None
    if usage.inode_usage_ratio is not None:
        inode_ratio = usage.inode_usage_ratio
        inode_level = policy.level_for_ratio(inode_ratio)

    level = byte_level if inode_level is None else max(byte_level, inode_level, key=_severity)
    note = ""
    if usage.read_only:
        note = (
            "filesystem reports read-only state; writes are impossible — "
            "surface to administrators independently of the threshold level"
        )
    return ThresholdDecision(
        level=level,
        byte_level=byte_level,
        inode_level=inode_level,
        byte_usage_ratio=usage.byte_usage_ratio,
        inode_usage_ratio=inode_ratio,
        behaviors=_BEHAVIORS_BY_LEVEL[level],
        read_only=usage.read_only,
        note=note,
    )


def _severity(level: ThresholdLevel) -> int:
    return level.severity
