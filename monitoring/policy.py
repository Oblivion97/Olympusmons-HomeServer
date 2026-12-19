"""Admission policy and workload priority model (ARCHITECTURE §9.3–§9.4).

The policy externalizes every threshold the admission engine compares
against, so measured benchmark results (§9.5) only ever change numbers here,
never engine logic.

**No invented capacity claims.**  The only stream-capacity numbers
ARCHITECTURE fixes are the §9.4 conservative defaults: two concurrent 1080p
Direct Play streams, and a third only after sustained load tests show
acceptable CPU, memory, network and disk headroom.  While
``requires_benchmark_evidence`` is True, this module mechanically refuses any
policy that raises those caps above the §9.4 baseline — so "the third
stream" is unavailable by construction until §9.5 benchmark evidence has
been recorded and the flag is cleared deliberately.  Clearing the flag is an
attestation that measured evidence exists; the engine cannot verify it (pure
function, no I/O) and the benchmark report remains the record of proof.

The remaining resource thresholds (CPU, memory, thermal, disk, network
reserve) have no measured Raspberry Pi values yet.  They are deliberately
conservative engineering placeholders, flagged by
``requires_benchmark_evidence``, and must never be published as guarantees.

Workload priority (§9.3) is data with a policy-based ordering, not an
unconditional claim: administrators may reorder it (backup windows, critical
jobs); the only validation is that it stays a permutation of all workload
classes.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from enum import Enum
from typing import Iterable, Optional, Tuple, TYPE_CHECKING

if TYPE_CHECKING:  # pragma: no cover - type-checking only, avoids import cycle
    from .snapshot import BackgroundWorkload

__all__ = [
    "CONSERVATIVE_MAX_DIRECT_PLAY_STREAMS",
    "CONSERVATIVE_MAX_TOTAL_STREAMS",
    "CONSERVATIVE_MAX_TRANSCODE_STREAMS",
    "AdmissionPolicy",
    "AdmissionPolicyError",
    "DEFAULT_ADMISSION_POLICY",
    "DEFAULT_WORKLOAD_PRIORITY_ORDER",
    "FailClosedAction",
    "WorkloadClass",
    "WorkloadPriorityPolicy",
]

#: §9.4 conservative baseline: two concurrent 1080p Direct Play streams.
CONSERVATIVE_MAX_DIRECT_PLAY_STREAMS = 2
#: §9.4: avoid software transcoding on the Pi — no transcode slot by default.
CONSERVATIVE_MAX_TRANSCODE_STREAMS = 0
#: §9.4: a third stream only after sustained load tests show headroom.
CONSERVATIVE_MAX_TOTAL_STREAMS = 2


class AdmissionPolicyError(ValueError):
    """Admission policy configuration is invalid or violates §9.4 limits."""


class WorkloadClass(str, Enum):
    """Workload classes in §9.3 order (attribute comments = §9.3 rank)."""

    HOST_STORAGE_SAFETY = "host_storage_safety"        # §9.3 #1
    EXISTING_PLAYBACK = "existing_playback"            # §9.3 #2
    CRITICAL_BACKUP = "critical_backup"                # §9.3 #3
    NEW_PLAYBACK_ADMISSION = "new_playback_admission"  # §9.3 #4
    NORMAL_BACKUP = "normal_backup"                    # §9.3 #5
    MEDIA_DOWNLOADS = "media_downloads"                # §9.3 #6
    SEEDING = "seeding"                                # §9.3 #7
    MAINTENANCE = "maintenance"                        # §9.3 #8


#: §9.3 default priority order (1 = most protected).  Policy-based: admins
#: may reorder it; validation only requires a permutation of all classes.
DEFAULT_WORKLOAD_PRIORITY_ORDER: Tuple[WorkloadClass, ...] = (
    WorkloadClass.HOST_STORAGE_SAFETY,
    WorkloadClass.EXISTING_PLAYBACK,
    WorkloadClass.CRITICAL_BACKUP,
    WorkloadClass.NEW_PLAYBACK_ADMISSION,
    WorkloadClass.NORMAL_BACKUP,
    WorkloadClass.MEDIA_DOWNLOADS,
    WorkloadClass.SEEDING,
    WorkloadClass.MAINTENANCE,
)


@dataclass(frozen=True)
class WorkloadPriorityPolicy:
    """§9.3 workload priority as data, with policy-based ordering.

    ``order`` lists workload classes from most to least protected.  It must
    be an **ordered sequence (list or tuple)**: sets and other unordered
    iterables are rejected because their iteration order can differ between
    processes (hash randomization), which would silently reorder priorities
    across service restarts.  The yield order under pressure is the reverse
    of ``order``: the lowest-priority class yields first.
    """

    order: Tuple[WorkloadClass, ...] = DEFAULT_WORKLOAD_PRIORITY_ORDER

    def __post_init__(self) -> None:
        if not isinstance(self.order, (list, tuple)):
            raise AdmissionPolicyError(
                "workload priority order must be a list or tuple of "
                "WorkloadClass members; unordered iterables (set, frozenset, "
                "dict, generator, ...) are rejected because their iteration "
                "order can differ between processes"
            )
        order = tuple(self.order)
        object.__setattr__(self, "order", order)
        if not all(isinstance(w, WorkloadClass) for w in order):
            raise AdmissionPolicyError(
                "workload priority order entries must be WorkloadClass members"
            )
        if len(order) != len(WorkloadClass) or set(order) != set(WorkloadClass):
            raise AdmissionPolicyError(
                "workload priority order must be a permutation of all "
                "WorkloadClass values exactly once"
            )

    def rank(self, workload: WorkloadClass) -> int:
        """1-based priority rank (1 = most protected)."""
        if not isinstance(workload, WorkloadClass):
            raise TypeError("rank() requires a WorkloadClass member")
        return self.order.index(workload) + 1

    def yield_order(self) -> Tuple[WorkloadClass, ...]:
        """Deterministic yield order under pressure: lowest priority first."""
        return tuple(reversed(self.order))

    def sort_workloads(
        self, workloads: Iterable["BackgroundWorkload"]
    ) -> Tuple["BackgroundWorkload", ...]:
        """Stable sort of workload items, highest priority first."""
        return tuple(sorted(workloads, key=lambda item: self.rank(item.kind)))


class FailClosedAction(str, Enum):
    """Engine behavior when required inputs are unknown or degraded.

    Both actions fail closed (the decision is never a silent allow); the
    choice only decides between warning and temporary rejection.
    """

    ALLOW_WITH_WARNING = "allow_with_warning"
    TEMPORARILY_REJECT = "temporarily_reject"


def _require_number(name: str, value: float) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise AdmissionPolicyError(f"policy field {name!r} must be a number")
    number = float(value)
    if not math.isfinite(number):
        raise AdmissionPolicyError(f"policy field {name!r} must be finite")
    return number


def _require_ordered_pair(
    name_warn: str, warn: float, name_reject: str, reject: float,
    lower_bound: float, upper_bound: Optional[float] = None,
) -> None:
    """warn/reject threshold pairs must be increasing and inside range."""
    warn_n = _require_number(name_warn, warn)
    reject_n = _require_number(name_reject, reject)
    if warn_n <= lower_bound or reject_n <= warn_n:
        raise AdmissionPolicyError(
            f"policy thresholds must satisfy {lower_bound} < {name_warn} "
            f"< {name_reject}; got {warn!r} and {reject!r}"
        )
    if upper_bound is not None and reject_n > upper_bound:
        raise AdmissionPolicyError(
            f"policy threshold {name_reject!r} must be <= {upper_bound}; got {reject!r}"
        )


@dataclass(frozen=True)
class AdmissionPolicy:
    """Configurable admission policy with §9.4 conservative defaults.

    All numeric defaults are conservative placeholders pending measured
    §9.5 benchmark results on the actual Pi.  While
    ``requires_benchmark_evidence`` is True the stream caps are locked to
    the §9.4 baseline and cannot be raised.
    """

    # --- §9.4 conservative capacity defaults (benchmark-gated) ---
    max_concurrent_direct_play_streams: int = CONSERVATIVE_MAX_DIRECT_PLAY_STREAMS
    max_concurrent_transcode_streams: int = CONSERVATIVE_MAX_TRANSCODE_STREAMS
    max_total_streams: int = CONSERVATIVE_MAX_TOTAL_STREAMS
    requires_benchmark_evidence: bool = True
    # --- CPU (§9.1; placeholder pending §9.5 measurements) ---
    cpu_percent_warning: float = 80.0
    cpu_percent_reject: float = 90.0
    cpu_trend_rising_escalates_warning: bool = True
    # --- Memory (§9.1; placeholder pending §9.5 measurements) ---
    memory_percent_warning: float = 75.0
    memory_percent_reject: float = 90.0
    # --- Thermal (§9.1; placeholder pending §9.5 measurements) ---
    max_temperature_c_warning: float = 75.0
    max_temperature_c_reject: float = 80.0
    # --- Disk (§9.1; placeholder pending §9.5 measurements) ---
    disk_read_latency_ms_warning: float = 20.0
    disk_read_latency_ms_reject: float = 50.0
    disk_queue_depth_warning: float = 4.0
    disk_queue_depth_reject: float = 8.0
    # --- Network (§9.1; headroom floor disabled until evidence sets it) ---
    network_reserve_kbps: Optional[float] = None
    # --- Fail-closed behavior for unknown/degraded inputs ---
    unknown_inputs_action: FailClosedAction = FailClosedAction.ALLOW_WITH_WARNING
    # --- §9.3 workload priority (policy-based ordering) ---
    workload_priority: WorkloadPriorityPolicy = field(
        default_factory=WorkloadPriorityPolicy
    )

    def __post_init__(self) -> None:
        if not isinstance(self.requires_benchmark_evidence, bool):
            raise AdmissionPolicyError(
                "requires_benchmark_evidence must be a bool"
            )
        if not isinstance(self.cpu_trend_rising_escalates_warning, bool):
            raise AdmissionPolicyError(
                "cpu_trend_rising_escalates_warning must be a bool"
            )
        if not isinstance(self.unknown_inputs_action, FailClosedAction):
            raise TypeError("unknown_inputs_action must be a FailClosedAction")
        if not isinstance(self.workload_priority, WorkloadPriorityPolicy):
            raise TypeError("workload_priority must be a WorkloadPriorityPolicy")

        # Stream caps: non-negative integers (§9.4).
        caps = (
            ("max_concurrent_direct_play_streams",
             self.max_concurrent_direct_play_streams),
            ("max_concurrent_transcode_streams",
             self.max_concurrent_transcode_streams),
            ("max_total_streams", self.max_total_streams),
        )
        for name, value in caps:
            if isinstance(value, bool) or not isinstance(value, int):
                raise AdmissionPolicyError(f"policy field {name!r} must be an int")
            if value < 0:
                raise AdmissionPolicyError(f"policy field {name!r} must be >= 0")
        if self.max_total_streams < max(
            self.max_concurrent_direct_play_streams,
            self.max_concurrent_transcode_streams,
        ):
            raise AdmissionPolicyError(
                "max_total_streams must be >= max(direct-play cap, transcode cap)"
            )

        # §9.4/§9.5 evidence gate: caps locked to the conservative baseline
        # until benchmark evidence is attested by clearing the flag.
        if self.requires_benchmark_evidence:
            baseline = (
                ("max_concurrent_direct_play_streams",
                 self.max_concurrent_direct_play_streams,
                 CONSERVATIVE_MAX_DIRECT_PLAY_STREAMS),
                ("max_concurrent_transcode_streams",
                 self.max_concurrent_transcode_streams,
                 CONSERVATIVE_MAX_TRANSCODE_STREAMS),
                ("max_total_streams", self.max_total_streams,
                 CONSERVATIVE_MAX_TOTAL_STREAMS),
            )
            for name, value, limit in baseline:
                if value > limit:
                    raise AdmissionPolicyError(
                        f"{name}={value} exceeds the §9.4 conservative baseline "
                        f"({limit}); raising it requires recorded benchmark "
                        f"evidence (§9.5) and requires_benchmark_evidence=False"
                    )

        # Threshold pairs must be strictly ordered.
        _require_ordered_pair(
            "cpu_percent_warning", self.cpu_percent_warning,
            "cpu_percent_reject", self.cpu_percent_reject,
            lower_bound=0.0, upper_bound=100.0,
        )
        _require_ordered_pair(
            "memory_percent_warning", self.memory_percent_warning,
            "memory_percent_reject", self.memory_percent_reject,
            lower_bound=0.0, upper_bound=100.0,
        )
        _require_ordered_pair(
            "max_temperature_c_warning", self.max_temperature_c_warning,
            "max_temperature_c_reject", self.max_temperature_c_reject,
            lower_bound=-273.15,
        )
        _require_ordered_pair(
            "disk_read_latency_ms_warning", self.disk_read_latency_ms_warning,
            "disk_read_latency_ms_reject", self.disk_read_latency_ms_reject,
            lower_bound=0.0,
        )
        _require_ordered_pair(
            "disk_queue_depth_warning", self.disk_queue_depth_warning,
            "disk_queue_depth_reject", self.disk_queue_depth_reject,
            lower_bound=0.0,
        )

        # Network reserve: disabled (None) or a positive number.
        if self.network_reserve_kbps is not None:
            reserve = _require_number("network_reserve_kbps",
                                      self.network_reserve_kbps)
            if reserve <= 0:
                raise AdmissionPolicyError(
                    "network_reserve_kbps must be > 0 or None (disabled)"
                )


#: §9.4 conservative default policy instance.
DEFAULT_ADMISSION_POLICY = AdmissionPolicy()
