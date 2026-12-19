"""Caller-provided snapshot of host and request state (ARCHITECTURE §9.1).

The admission model is pure: it never probes the OS, never reads ``/proc``
or ``/sys``, and never talks to a media server.  All evidence arrives in a
:class:`ResourceSnapshot` built by the caller (a telemetry adapter — Pi-gated
later work, not part of this task).  Absent evidence is expressed with
``Reading.unknown()``/``None`` and makes the decision fail closed (warn or
reject, never a silent allow).

Field groups follow §9.1's input list exactly:

* CPU load and recent trend, memory pressure, temperature/throttling,
  network, disk latency/queue — scalar inputs wrapped in
  :class:`monitoring.readings.Reading`.
* Active streams and their bitrates, Direct Play vs transcode counts —
  :class:`ActiveStream` items.
* The candidate stream being admitted — its bitrate, whether transcoding is
  required, whether the client/media could Direct Play instead, whether a
  lower-bitrate rendition exists, and whether the media is 4K.
* Background workloads (downloads, backups, scans) and the backup-policy
  gate that §9.2 requires before non-critical backup may be throttled.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Iterable, Optional, Tuple

from .policy import WorkloadClass
from .readings import Reading, Trend

__all__ = [
    "ActiveStream",
    "BackgroundWorkload",
    "ResourceSnapshot",
    "SnapshotError",
]


class SnapshotError(ValueError):
    """A ResourceSnapshot is malformed (bad value ranges or types)."""


@dataclass(frozen=True)
class ActiveStream:
    """One currently active playback stream (§9.1).

    ``bitrate_kbps`` is optional: when the caller cannot report it, the input
    is treated as unknown and the decision fails closed.  ``is_direct_play``
    feeds the §9.1 Direct Play vs transcode counts; a remux is conservatively
    counted as a transcode until benchmarks say otherwise (documented in
    ``monitoring/README.md``).
    """

    bitrate_kbps: Optional[float] = None
    is_direct_play: bool = True
    label: str = ""

    def __post_init__(self) -> None:
        if not isinstance(self.is_direct_play, bool):
            raise SnapshotError("ActiveStream.is_direct_play must be a bool")
        if not isinstance(self.label, str):
            raise SnapshotError("ActiveStream.label must be a str")
        if self.bitrate_kbps is not None:
            if isinstance(self.bitrate_kbps, bool) or not isinstance(
                self.bitrate_kbps, (int, float)
            ):
                raise SnapshotError(
                    "ActiveStream.bitrate_kbps must be a number or None"
                )
            value = float(self.bitrate_kbps)
            if not math.isfinite(value) or value < 0:
                raise SnapshotError(
                    "ActiveStream.bitrate_kbps must be finite and >= 0"
                )
            object.__setattr__(self, "bitrate_kbps", value)


@dataclass(frozen=True)
class BackgroundWorkload:
    """One active background workload (§9.1 input, §9.2 yield, §9.3 rank)."""

    kind: WorkloadClass
    label: str = ""

    def __post_init__(self) -> None:
        if not isinstance(self.kind, WorkloadClass):
            raise SnapshotError(
                "BackgroundWorkload.kind must be a WorkloadClass member"
            )
        if not isinstance(self.label, str):
            raise SnapshotError("BackgroundWorkload.label must be a str")


def _check_bool(name: str, value: object, allow_none: bool) -> None:
    if value is None and allow_none:
        return
    if not isinstance(value, bool):
        expected = "a bool or None" if allow_none else "a bool"
        raise SnapshotError(f"{name} must be {expected}")


def _check_reading(
    name: str,
    reading: Reading,
    minimum: Optional[float] = None,
    maximum: Optional[float] = None,
    binary: bool = False,
) -> None:
    if not isinstance(reading, Reading):
        raise SnapshotError(f"{name} must be a Reading")
    if reading.value is None:
        return
    value = reading.value
    if binary and value not in (0.0, 1.0):
        raise SnapshotError(f"{name} must carry 0/1 (False/True), got {value!r}")
    if minimum is not None and value < minimum:
        raise SnapshotError(f"{name} must be >= {minimum}, got {value!r}")
    if maximum is not None and value > maximum:
        raise SnapshotError(f"{name} must be <= {maximum}, got {value!r}")


@dataclass(frozen=True)
class ResourceSnapshot:
    """Everything §9.1 requires the admission decision to consider.

    Every field defaults to "unknown"; a bare ``ResourceSnapshot()`` is a
    valid, fully-degraded snapshot whose decision fails closed.  Sequence
    fields are strict: ``active_streams``/``background_workloads`` must be
    ordered sequences — ``None`` (or any non-iterable) is rejected with
    :class:`SnapshotError`, never coerced to an empty sequence.
    """

    # --- CPU (§9.1: current load and recent trend) ---
    cpu_percent: Reading = field(default_factory=Reading.unknown)
    cpu_load_trend: Trend = Trend.UNKNOWN
    # --- Memory (§9.1: available memory and memory pressure) ---
    memory_percent: Reading = field(default_factory=Reading.unknown)
    # --- Thermal (§9.1: CPU temperature and throttling) ---
    temperature_c: Reading = field(default_factory=Reading.unknown)
    thermal_throttling: Reading = field(default_factory=Reading.unknown)
    # --- Network (§9.1: throughput and available bandwidth) ---
    network_available_kbps: Reading = field(default_factory=Reading.unknown)
    # --- Disk (§9.1: read latency and queue depth where available) ---
    disk_read_latency_ms: Reading = field(default_factory=Reading.unknown)
    disk_queue_depth: Reading = field(default_factory=Reading.unknown)
    # --- Active streams and their bitrates (§9.1) ---
    active_streams: Tuple[ActiveStream, ...] = ()
    # --- The candidate stream being admitted (§9.1) ---
    requested_bitrate_kbps: Optional[float] = None
    requires_transcode: bool = False
    direct_play_possible: Optional[bool] = None
    lower_bitrate_available: bool = False
    media_is_4k: Optional[bool] = None
    # --- Background workloads (§9.1 inputs; §9.2/§9.3 ordering) ---
    background_workloads: Tuple[BackgroundWorkload, ...] = ()
    #: §9.2 #4: may non-critical backup activity be throttled at all?
    backup_throttling_permitted: Optional[bool] = None
    #: §9.2 #6: caller-side knowledge that pressure has been sustained.
    pressure_sustained: bool = False

    def __post_init__(self) -> None:
        _check_reading("cpu_percent", self.cpu_percent, 0.0, 100.0)
        _check_reading("memory_percent", self.memory_percent, 0.0, 100.0)
        _check_reading("temperature_c", self.temperature_c, -273.15)
        _check_reading("thermal_throttling", self.thermal_throttling, binary=True)
        _check_reading("network_available_kbps", self.network_available_kbps, 0.0)
        _check_reading("disk_read_latency_ms", self.disk_read_latency_ms, 0.0)
        _check_reading("disk_queue_depth", self.disk_queue_depth, 0.0)
        if not isinstance(self.cpu_load_trend, Trend):
            raise SnapshotError("cpu_load_trend must be a Trend member")

        _check_bool("requires_transcode", self.requires_transcode, allow_none=False)
        _check_bool("direct_play_possible", self.direct_play_possible, allow_none=True)
        _check_bool("lower_bitrate_available", self.lower_bitrate_available,
                    allow_none=False)
        _check_bool("media_is_4k", self.media_is_4k, allow_none=True)
        _check_bool("backup_throttling_permitted", self.backup_throttling_permitted,
                    allow_none=True)
        _check_bool("pressure_sustained", self.pressure_sustained, allow_none=False)

        if self.requested_bitrate_kbps is not None:
            if isinstance(self.requested_bitrate_kbps, bool) or not isinstance(
                self.requested_bitrate_kbps, (int, float)
            ):
                raise SnapshotError(
                    "requested_bitrate_kbps must be a number or None"
                )
            bitrate = float(self.requested_bitrate_kbps)
            if not math.isfinite(bitrate) or bitrate < 0:
                raise SnapshotError(
                    "requested_bitrate_kbps must be finite and >= 0"
                )
            object.__setattr__(self, "requested_bitrate_kbps", bitrate)

        streams = _as_tuple(self.active_streams, "active_streams", ActiveStream)
        object.__setattr__(self, "active_streams", streams)
        workloads = _as_tuple(
            self.background_workloads, "background_workloads", BackgroundWorkload
        )
        object.__setattr__(self, "background_workloads", workloads)


def _as_tuple(
    items: Iterable[object], name: str, item_type: type
) -> Tuple[object, ...]:
    """Normalize an ordered sequence field to a tuple.

    ``None`` is rejected, never coerced to an empty sequence: a telemetry
    adapter that fails to report its state must surface an error instead of
    silently reading as "nothing active" (SPR1-A8-06 LOW-2; the documented
    contract is that malformed snapshots are rejected, not coerced).
    """
    if items is None:
        raise SnapshotError(
            f"{name} must be a sequence of {item_type.__name__} items, "
            "not None; pass an empty tuple when nothing is active"
        )
    try:
        converted = tuple(items)
    except TypeError:
        raise SnapshotError(
            f"{name} must be a list or tuple of {item_type.__name__} items, "
            f"got {type(items).__name__}"
        ) from None
    for item in converted:
        if not isinstance(item, item_type):
            raise SnapshotError(f"{name} entries must be {item_type.__name__} items")
    return converted
