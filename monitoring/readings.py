"""Measurement input wrappers for the admission model (ARCHITECTURE §9.1).

The admission model is a set of pure functions: it collects no telemetry and
probes no OS.  Every measured value arrives inside a
:class:`monitoring.snapshot.ResourceSnapshot`, wrapped in a :class:`Reading`
that states the evidence status supplied by the caller:

* ``ok``       — the value was measured by the caller and is current.
* ``degraded`` — a value is present, but the caller flagged it as stale or
  unreliable.  The value still participates in threshold checks, but the
  decision fails closed (never a silent allow).
* ``unknown``  — the value is not available (telemetry absent).  The
  decision fails closed.

This wrapper is the fail-closed backbone required by the SPR1-A7-01 brief:
degraded or unknown inputs force warn/reject, never a silent allow.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from enum import Enum
from typing import Optional, Union

__all__ = [
    "MetricStatus",
    "Reading",
    "Trend",
]

NumericValue = Union[int, float, bool]


class MetricStatus(str, Enum):
    """Evidence status of one measured input."""

    OK = "ok"
    DEGRADED = "degraded"
    UNKNOWN = "unknown"


class Trend(str, Enum):
    """Recent CPU load trend (§9.1: "Current CPU load and recent trend")."""

    FALLING = "falling"
    STABLE = "stable"
    RISING = "rising"
    UNKNOWN = "unknown"


@dataclass(frozen=True)
class Reading:
    """One measured input plus its evidence status.

    ``value`` carries the measured number; booleans are normalized to
    ``1.0``/``0.0`` and every value is stored as ``float``.  ``value`` is
    ``None`` if and only if ``status`` is :attr:`MetricStatus.UNKNOWN`; a
    ``degraded`` reading still carries the (untrusted) value so that it can
    participate in threshold checks while degrading the decision.
    """

    status: MetricStatus = MetricStatus.UNKNOWN
    value: Optional[float] = None

    def __post_init__(self) -> None:
        if not isinstance(self.status, MetricStatus):
            raise TypeError(
                f"Reading.status must be a MetricStatus, got {self.status!r}"
            )
        if self.status is MetricStatus.UNKNOWN:
            if self.value is not None:
                raise ValueError("an unknown Reading must not carry a value")
            return
        if self.value is None:
            raise ValueError(
                "an ok or degraded Reading requires a value; use Reading.unknown()"
            )
        if isinstance(self.value, bool):
            number = 1.0 if self.value else 0.0
        elif isinstance(self.value, (int, float)):
            number = float(self.value)
        else:
            raise TypeError(
                f"Reading.value must be a number or bool, got {type(self.value)!r}"
            )
        if not math.isfinite(number):
            raise ValueError(f"Reading.value must be finite, got {self.value!r}")
        object.__setattr__(self, "value", number)

    @classmethod
    def ok(cls, value: NumericValue) -> "Reading":
        """A measured, current value."""
        return cls(status=MetricStatus.OK, value=value)

    @classmethod
    def degraded(cls, value: NumericValue) -> "Reading":
        """A present but stale/unreliable value; the decision fails closed."""
        return cls(status=MetricStatus.DEGRADED, value=value)

    @classmethod
    def unknown(cls) -> "Reading":
        """No telemetry available; the decision fails closed."""
        return cls(status=MetricStatus.UNKNOWN, value=None)

    def is_known(self) -> bool:
        """True when the caller supplied a value (ok or degraded)."""
        return self.status is not MetricStatus.UNKNOWN
