"""Decision shape, machine-readable reasons and §9.2 protection actions.

The outcome type carries only the three §9.1 admission outcomes.  There is
no ``terminate_existing`` member anywhere in the type system (§9.2: "Never
abruptly terminate an existing stream solely because a new user requests
playback"): rejecting a new stream is the only refusal shape the engine can
express, by construction, not by convention.  :class:`Decision` additionally
refuses any ``outcome`` that is not an :class:`AdmissionOutcome` member.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Optional, Tuple

__all__ = [
    "ADMISSION_REASON_CODES",
    "AdmissionOutcome",
    "AlternativeKind",
    "AlternativeOption",
    "Decision",
    "PROTECTION_ACTION_ORDER",
    "ProtectionAction",
    "Reason",
    "protection_index",
    "protection_sequence",
]


#: The stable §9.1 reason-code vocabulary (monitoring/README.md "Reason-code
#: vocabulary").  The engine emits only these; the decision store persists
#: only these (SPR2-A8-21 F-3).  Tests pin parity with the README and with
#: the codes the live engine emits.
ADMISSION_REASON_CODES = frozenset({
    "within_envelope",
    "policy_defaults_require_benchmark_evidence",
    "stream_cap_reached",
    "total_stream_cap_reached",
    "transcode_not_permitted_by_policy",
    "transcode_cap_reached",
    "transcode_4k_not_planned",
    "software_transcode_discouraged",
    "direct_play_4k_conditional",
    "cpu_load_high",
    "cpu_load_critical",
    "cpu_trend_rising",
    "memory_pressure_high",
    "memory_pressure_critical",
    "temperature_high",
    "temperature_critical",
    "thermal_throttling_active",
    "network_bandwidth_insufficient",
    "network_reserve_below_floor",
    "disk_read_latency_high",
    "disk_read_latency_critical",
    "disk_queue_depth_high",
    "disk_queue_depth_critical",
    "metric_unknown",
    "metric_degraded",
    "snapshot_inconsistent_direct_play",
    "active_streams_reported",
    "background_workload_active",
    "backup_throttling_forbidden_by_policy",
    "sustained_pressure_reported",
})


class AdmissionOutcome(str, Enum):
    """§9.1 admission outcomes — the complete set, deliberately closed."""

    ALLOW = "allow"
    ALLOW_WITH_WARNING = "allow_with_warning"
    TEMPORARILY_REJECT = "temporarily_reject"


@dataclass(frozen=True)
class Reason:
    """One machine-readable decision reason.

    ``code`` values are a stable vocabulary (see ``monitoring/README.md``),
    ``subject`` names the metric/policy field concerned, and ``detail`` is a
    human explanation citing the governing ARCHITECTURE section.
    """

    code: str
    detail: str = ""
    subject: Optional[str] = None

    def __post_init__(self) -> None:
        if not isinstance(self.code, str) or not self.code:
            raise ValueError("Reason.code must be a non-empty string")
        if not isinstance(self.detail, str):
            raise ValueError("Reason.detail must be a str")
        if self.subject is not None and (
            not isinstance(self.subject, str) or not self.subject
        ):
            raise ValueError("Reason.subject must be a non-empty str or None")


class AlternativeKind(str, Enum):
    """§9.1: offer a lower-bitrate or Direct Play option — only when the
    client and media support it (the snapshot attests support)."""

    DIRECT_PLAY = "direct_play"
    LOWER_BITRATE = "lower_bitrate"


@dataclass(frozen=True)
class AlternativeOption:
    """An alternative the requester may switch to instead of the rejected
    request (§9.1 "Offer lower-bitrate/direct-play option")."""

    kind: AlternativeKind
    detail: str = ""
    #: Only for LOWER_BITRATE: the ceiling (kbps) the alternative may use.
    max_bitrate_kbps: Optional[float] = None

    def __post_init__(self) -> None:
        if not isinstance(self.kind, AlternativeKind):
            raise TypeError("AlternativeOption.kind must be an AlternativeKind")
        if not isinstance(self.detail, str):
            raise ValueError("AlternativeOption.detail must be a str")
        if self.kind is AlternativeKind.LOWER_BITRATE:
            if self.max_bitrate_kbps is None:
                raise ValueError(
                    "a LOWER_BITRATE alternative must state max_bitrate_kbps"
                )
            if (
                isinstance(self.max_bitrate_kbps, bool)
                or not isinstance(self.max_bitrate_kbps, (int, float))
                or self.max_bitrate_kbps <= 0
            ):
                raise ValueError("max_bitrate_kbps must be a positive number")
        elif self.max_bitrate_kbps is not None:
            raise ValueError("max_bitrate_kbps applies only to LOWER_BITRATE")


class ProtectionAction(str, Enum):
    """§9.2 response steps under pressure, in the section's exact order.

    Step 5 (reject new streams) comes *after* the background-work steps, and
    nothing in this list terminates an existing stream — §9.2 step 1 is to
    preserve active streams.
    """

    PRESERVE_ACTIVE_STREAMS = "preserve_active_streams"                    # §9.2 #1
    THROTTLE_PAUSE_BACKGROUND_DOWNLOADS = (
        "throttle_pause_background_downloads"                              # §9.2 #2
    )
    DEFER_LIBRARY_AND_MAINTENANCE = (
        "defer_library_and_maintenance"                                    # §9.2 #3
    )
    THROTTLE_NON_CRITICAL_BACKUP = "throttle_non_critical_backup"          # §9.2 #4
    REJECT_NEW_STREAMS = "reject_new_streams"                              # §9.2 #5
    NOTIFY_ADMIN_SUSTAINED_PRESSURE = "notify_admin_sustained_pressure"    # §9.2 #6


#: §9.2 steps in the section's exact order.
PROTECTION_ACTION_ORDER: Tuple[ProtectionAction, ...] = (
    ProtectionAction.PRESERVE_ACTIVE_STREAMS,
    ProtectionAction.THROTTLE_PAUSE_BACKGROUND_DOWNLOADS,
    ProtectionAction.DEFER_LIBRARY_AND_MAINTENANCE,
    ProtectionAction.THROTTLE_NON_CRITICAL_BACKUP,
    ProtectionAction.REJECT_NEW_STREAMS,
    ProtectionAction.NOTIFY_ADMIN_SUSTAINED_PRESSURE,
)


def protection_index(action: ProtectionAction) -> int:
    """Position of a protection action within the §9.2 ordering."""
    if not isinstance(action, ProtectionAction):
        raise TypeError("protection_index requires a ProtectionAction member")
    return PROTECTION_ACTION_ORDER.index(action)


def protection_sequence(
    *,
    reject: bool,
    backup_throttling_permitted: bool,
    sustained_pressure: bool,
) -> Tuple[ProtectionAction, ...]:
    """Build the ordered §9.2 response for a pressured decision.

    Background work always yields before new streams are refused:
    steps 1–3 unconditionally, step 4 only when backup policy permits
    throttling non-critical backup, step 5 only when the decision rejects,
    step 6 (§9.2 "notify the administrator of sustained pressure") when the
    caller reports sustained pressure.
    """
    sequence = [
        ProtectionAction.PRESERVE_ACTIVE_STREAMS,
        ProtectionAction.THROTTLE_PAUSE_BACKGROUND_DOWNLOADS,
        ProtectionAction.DEFER_LIBRARY_AND_MAINTENANCE,
    ]
    if backup_throttling_permitted:
        sequence.append(ProtectionAction.THROTTLE_NON_CRITICAL_BACKUP)
    if reject:
        sequence.append(ProtectionAction.REJECT_NEW_STREAMS)
    if sustained_pressure:
        sequence.append(ProtectionAction.NOTIFY_ADMIN_SUSTAINED_PRESSURE)
    return tuple(sequence)


@dataclass(frozen=True)
class Decision:
    """§9.1 admission decision.

    ``outcome`` is type-enforced to the closed three-member
    :class:`AdmissionOutcome` set (no terminate-existing outcome can be
    expressed), ``reasons`` is always non-empty and machine-readable, and
    ``recommended_actions`` must follow the §9.2 protection order.
    """

    outcome: AdmissionOutcome
    reasons: Tuple[Reason, ...]
    recommended_actions: Tuple[ProtectionAction, ...] = ()
    alternative: Optional[AlternativeOption] = None
    retry_advisable: bool = False

    def __post_init__(self) -> None:
        if not isinstance(self.outcome, AdmissionOutcome):
            raise TypeError(
                "Decision.outcome must be an AdmissionOutcome; there is no "
                "terminate-existing outcome (ARCHITECTURE §9.2)"
            )
        reasons = tuple(self.reasons)
        if not reasons or not all(isinstance(item, Reason) for item in reasons):
            raise ValueError(
                "Decision.reasons must be a non-empty tuple of Reason items"
            )
        actions = tuple(self.recommended_actions)
        previous = -1
        for action in actions:
            if not isinstance(action, ProtectionAction):
                raise TypeError(
                    "recommended_actions must contain ProtectionAction members"
                )
            index = protection_index(action)
            if index <= previous:
                raise ValueError(
                    "recommended_actions must follow the §9.2 protection order"
                )
            previous = index
        if self.alternative is not None and not isinstance(
            self.alternative, AlternativeOption
        ):
            raise TypeError(
                "Decision.alternative must be an AlternativeOption or None"
            )
        if not isinstance(self.retry_advisable, bool):
            raise ValueError("Decision.retry_advisable must be a bool")
        object.__setattr__(self, "reasons", reasons)
        object.__setattr__(self, "recommended_actions", actions)

    @property
    def is_allowed(self) -> bool:
        """True when the request may start (allow or allow-with-warning)."""
        return self.outcome is not AdmissionOutcome.TEMPORARILY_REJECT

    @property
    def reason_codes(self) -> Tuple[str, ...]:
        """The machine-readable codes of every reason, in order."""
        return tuple(item.code for item in self.reasons)

    def has_reason(self, code: str) -> bool:
        """True when a reason with this code is present."""
        return any(item.code == code for item in self.reasons)
