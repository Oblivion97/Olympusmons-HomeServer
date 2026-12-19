"""The §9.1 admission decision engine — pure, host-agnostic, stdlib only.

``evaluate_admission(snapshot, policy) -> Decision`` weighs every §9.1 input
the snapshot carries and returns the §9.1 outcome with machine-readable
reasons.  Design rules encoded here, exactly as the ARCHITECTURE states:

* **Multi-resource, never a single CPU percentage** (§9.1): CPU load *and
  trend*, memory, temperature/throttling, network, disk latency/queue,
  active streams + bitrates, Direct Play vs transcode counts and background
  workloads are all evaluated; the worst per-resource outcome wins.
* **Fail closed** (§9.1, brief): unknown or degraded inputs can force
  warn/reject per policy — they can never yield a silent allow.
* **Existing-session protection ordering** (§9.2): recommended responses
  list background-work yields *before* "reject new streams", and the
  outcome type offers no way to terminate an existing stream.
* **Conservative capacity** (§9.4): the stream caps come from policy;
  while ``requires_benchmark_evidence`` is True those caps are locked to
  the §9.4 baseline, so a third stream is mechanically unavailable until
  §9.5 benchmark evidence replaces the defaults.
"""

from __future__ import annotations

from typing import List, Optional, Tuple

from .decision import (
    AdmissionOutcome,
    AlternativeKind,
    AlternativeOption,
    Decision,
    ProtectionAction,
    Reason,
    protection_sequence,
)
from .policy import (
    DEFAULT_ADMISSION_POLICY,
    AdmissionPolicy,
    FailClosedAction,
    WorkloadClass,
)
from .readings import MetricStatus, Reading, Trend
from .snapshot import ResourceSnapshot

__all__ = ["evaluate_admission"]

#: (field name on the snapshot, human label) for every scalar §9.1 input.
_SCALAR_INPUTS: Tuple[Tuple[str, str], ...] = (
    ("cpu_percent", "CPU load"),
    ("memory_percent", "memory pressure"),
    ("temperature_c", "CPU temperature"),
    ("thermal_throttling", "thermal throttling"),
    ("network_available_kbps", "available network bandwidth"),
    ("disk_read_latency_ms", "disk read latency"),
    ("disk_queue_depth", "disk queue depth"),
)

_TRANSCODE_REJECT_CODES = (
    "transcode_not_permitted_by_policy",
    "transcode_cap_reached",
    "transcode_4k_not_planned",
)


def _threshold_reasons(
    reading: Reading,
    warn_at: float,
    reject_at: float,
    warn_code: str,
    reject_code: str,
    subject: str,
    unit: str,
) -> Tuple[List[Reason], List[Reason]]:
    """Apply one resource's warn/reject thresholds to a valued Reading.

    Thresholds are inclusive lower bounds.  A Reading without a value
    (unknown) contributes nothing here; the fail-closed collection handles it.
    """
    rejects: List[Reason] = []
    warnings: List[Reason] = []
    if reading.value is None:
        return rejects, warnings
    value = reading.value
    if value >= reject_at:
        rejects.append(
            Reason(
                reject_code,
                subject=subject,
                detail=(
                    f"{subject}={value:g}{unit} reaches the reject threshold "
                    f"{reject_at:g}{unit} (§9.1)"
                ),
            )
        )
    elif value >= warn_at:
        warnings.append(
            Reason(
                warn_code,
                subject=subject,
                detail=(
                    f"{subject}={value:g}{unit} reaches the warning threshold "
                    f"{warn_at:g}{unit} (§9.1)"
                ),
            )
        )
    return rejects, warnings


def evaluate_admission(
    snapshot: ResourceSnapshot,
    policy: Optional[AdmissionPolicy] = None,
) -> Decision:
    """Decide whether a new stream may start (ARCHITECTURE §9.1–§9.4).

    Pure function: same snapshot and policy in, same Decision out; no clock,
    no I/O, no OS probing.  Raises TypeError on wrong argument types.
    """
    if policy is None:
        policy = DEFAULT_ADMISSION_POLICY
    if not isinstance(snapshot, ResourceSnapshot):
        raise TypeError("snapshot must be a ResourceSnapshot")
    if not isinstance(policy, AdmissionPolicy):
        raise TypeError("policy must be an AdmissionPolicy")

    rejects: List[Reason] = []
    warnings: List[Reason] = []
    unknowns: List[Reason] = []
    infos: List[Reason] = []

    # ------------------------------------------------------------------
    # Active streams: counts and bitrates (§9.1, §9.4 caps).
    # ------------------------------------------------------------------
    direct_play_active = sum(
        1 for stream in snapshot.active_streams if stream.is_direct_play
    )
    transcode_active = len(snapshot.active_streams) - direct_play_active
    for index, stream in enumerate(snapshot.active_streams):
        if stream.bitrate_kbps is None:
            unknowns.append(
                Reason(
                    "metric_unknown",
                    subject=f"active_streams[{index}].bitrate_kbps",
                    detail=(
                        "active stream bitrate not reported; the network "
                        "picture is incomplete and the decision fails closed"
                    ),
                )
            )
    if snapshot.active_streams:
        infos.append(
            Reason(
                "active_streams_reported",
                subject="active_streams",
                detail=(
                    f"{direct_play_active} Direct Play and {transcode_active} "
                    "transcode stream(s) already active"
                ),
            )
        )

    # ------------------------------------------------------------------
    # §9.4 media-shape rules: 4K and transcode/direct-play caps.
    # ------------------------------------------------------------------
    if snapshot.media_is_4k is True:
        if snapshot.requires_transcode:
            rejects.append(
                Reason(
                    "transcode_4k_not_planned",
                    subject="media_is_4k",
                    detail="§9.4: do not plan for 4K transcoding",
                )
            )
        else:
            warnings.append(
                Reason(
                    "direct_play_4k_conditional",
                    subject="media_is_4k",
                    detail=(
                        "§9.4: 4K Direct Play is conditional on client "
                        "compatibility and bitrate/network capacity"
                    ),
                )
            )

    candidate_transcode = snapshot.requires_transcode
    if candidate_transcode:
        if policy.max_concurrent_transcode_streams == 0:
            rejects.append(
                Reason(
                    "transcode_not_permitted_by_policy",
                    subject="max_concurrent_transcode_streams",
                    detail=(
                        "§9.4: prefer Direct Play; avoid software transcoding "
                        "on the Pi — the transcode cap is 0"
                    ),
                )
            )
        elif transcode_active + 1 > policy.max_concurrent_transcode_streams:
            rejects.append(
                Reason(
                    "transcode_cap_reached",
                    subject="max_concurrent_transcode_streams",
                    detail=(
                        f"{transcode_active} transcode stream(s) active; policy "
                        f"cap is {policy.max_concurrent_transcode_streams} (§9.4)"
                    ),
                )
            )
        else:
            warnings.append(
                Reason(
                    "software_transcode_discouraged",
                    subject="requires_transcode",
                    detail=(
                        "§9.4: avoid software transcoding on the Pi; playback "
                        "may degrade"
                    ),
                )
            )
    else:
        if direct_play_active + 1 > policy.max_concurrent_direct_play_streams:
            rejects.append(
                Reason(
                    "stream_cap_reached",
                    subject="max_concurrent_direct_play_streams",
                    detail=(
                        f"{direct_play_active} Direct Play stream(s) active; the "
                        f"§9.4 conservative cap is "
                        f"{policy.max_concurrent_direct_play_streams} — a further "
                        "stream requires measured benchmark evidence (§9.5)"
                    ),
                )
            )

    if len(snapshot.active_streams) + 1 > policy.max_total_streams:
        rejects.append(
            Reason(
                "total_stream_cap_reached",
                subject="max_total_streams",
                detail=(
                    f"{len(snapshot.active_streams)} stream(s) active; policy "
                    f"total cap is {policy.max_total_streams} (§9.4) — every "
                    "client still consumes bandwidth and connection resources, "
                    "including same-file playback"
                ),
            )
        )

    # ------------------------------------------------------------------
    # CPU: load plus recent trend (§9.1). Never the only signal — one of many.
    # ------------------------------------------------------------------
    cpu_rejects, cpu_warnings = _threshold_reasons(
        snapshot.cpu_percent,
        policy.cpu_percent_warning,
        policy.cpu_percent_reject,
        "cpu_load_high",
        "cpu_load_critical",
        "cpu_percent",
        "%",
    )
    rejects.extend(cpu_rejects)
    warnings.extend(cpu_warnings)
    cpu_value = snapshot.cpu_percent.value
    if (
        cpu_value is not None
        and policy.cpu_percent_warning <= cpu_value < policy.cpu_percent_reject
        and snapshot.cpu_load_trend is Trend.RISING
    ):
        if policy.cpu_trend_rising_escalates_warning:
            rejects.append(
                Reason(
                    "cpu_trend_rising",
                    subject="cpu_load_trend",
                    detail=(
                        "warning-level CPU load with a rising trend is escalated "
                        "to reject per policy to protect existing sessions "
                        "(§9.1 trend input, §9.2)"
                    ),
                )
            )
        else:
            warnings.append(
                Reason(
                    "cpu_trend_rising",
                    subject="cpu_load_trend",
                    detail="rising CPU load trend noted (§9.1)",
                )
            )
    elif cpu_value is not None and snapshot.cpu_load_trend is Trend.RISING:
        infos.append(
            Reason(
                "cpu_trend_rising",
                subject="cpu_load_trend",
                detail="CPU load trend rising while below warning threshold (§9.1)",
            )
        )

    # ------------------------------------------------------------------
    # Memory, thermal, disk (§9.1) — each can force warn/reject alone.
    # ------------------------------------------------------------------
    mem_rejects, mem_warnings = _threshold_reasons(
        snapshot.memory_percent,
        policy.memory_percent_warning,
        policy.memory_percent_reject,
        "memory_pressure_high",
        "memory_pressure_critical",
        "memory_percent",
        "%",
    )
    rejects.extend(mem_rejects)
    warnings.extend(mem_warnings)

    temp_rejects, temp_warnings = _threshold_reasons(
        snapshot.temperature_c,
        policy.max_temperature_c_warning,
        policy.max_temperature_c_reject,
        "temperature_high",
        "temperature_critical",
        "temperature_c",
        "°C",
    )
    rejects.extend(temp_rejects)
    warnings.extend(temp_warnings)

    if (
        snapshot.thermal_throttling.value is not None
        and snapshot.thermal_throttling.value >= 0.5
    ):
        rejects.append(
            Reason(
                "thermal_throttling_active",
                subject="thermal_throttling",
                detail=(
                    "the CPU is already thermally throttled; adding load risks "
                    "destabilizing existing sessions (§9.1, §9.2)"
                ),
            )
        )

    latency_rejects, latency_warnings = _threshold_reasons(
        snapshot.disk_read_latency_ms,
        policy.disk_read_latency_ms_warning,
        policy.disk_read_latency_ms_reject,
        "disk_read_latency_high",
        "disk_read_latency_critical",
        "disk_read_latency_ms",
        " ms",
    )
    rejects.extend(latency_rejects)
    warnings.extend(latency_warnings)

    queue_rejects, queue_warnings = _threshold_reasons(
        snapshot.disk_queue_depth,
        policy.disk_queue_depth_warning,
        policy.disk_queue_depth_reject,
        "disk_queue_depth_high",
        "disk_queue_depth_critical",
        "disk_queue_depth",
        "",
    )
    rejects.extend(queue_rejects)
    warnings.extend(queue_warnings)

    # ------------------------------------------------------------------
    # Network: requested bitrate vs available bandwidth (§9.1).
    # ------------------------------------------------------------------
    available_kbps = snapshot.network_available_kbps.value
    requested_kbps = snapshot.requested_bitrate_kbps
    network_rejected = False
    if (
        available_kbps is not None
        and requested_kbps is not None
        and requested_kbps > available_kbps
    ):
        network_rejected = True
        rejects.append(
            Reason(
                "network_bandwidth_insufficient",
                subject="network_available_kbps",
                detail=(
                    f"requested {requested_kbps:g} kbps exceeds the available "
                    f"{available_kbps:g} kbps (§9.1)"
                ),
            )
        )
    if (
        not network_rejected
        and available_kbps is not None
        and policy.network_reserve_kbps is not None
        and available_kbps < policy.network_reserve_kbps
    ):
        warnings.append(
            Reason(
                "network_reserve_below_floor",
                subject="network_available_kbps",
                detail=(
                    f"available bandwidth {available_kbps:g} kbps is below the "
                    f"policy reserve floor {policy.network_reserve_kbps:g} kbps"
                ),
            )
        )

    # ------------------------------------------------------------------
    # Fail-closed collection: unknown / degraded §9.1 inputs.
    # ------------------------------------------------------------------
    for field_name, label in _SCALAR_INPUTS:
        reading = getattr(snapshot, field_name)
        if reading.status is MetricStatus.UNKNOWN:
            unknowns.append(
                Reason(
                    "metric_unknown",
                    subject=field_name,
                    detail=(
                        f"no {label} telemetry; the multi-resource picture is "
                        "incomplete and the decision fails closed (§9.1)"
                    ),
                )
            )
        elif reading.status is MetricStatus.DEGRADED:
            unknowns.append(
                Reason(
                    "metric_degraded",
                    subject=field_name,
                    detail=(
                        f"{label} telemetry is flagged degraded/stale by the "
                        "caller; the decision fails closed (§9.1)"
                    ),
                )
            )
    if snapshot.cpu_load_trend is Trend.UNKNOWN:
        unknowns.append(
            Reason(
                "metric_unknown",
                subject="cpu_load_trend",
                detail="no CPU load trend available; the decision fails closed (§9.1)",
            )
        )
    if requested_kbps is None:
        unknowns.append(
            Reason(
                "metric_unknown",
                subject="requested_bitrate_kbps",
                detail="requested bitrate unknown; network fit cannot be verified (§9.1)",
            )
        )
    if snapshot.direct_play_possible is None:
        unknowns.append(
            Reason(
                "metric_unknown",
                subject="direct_play_possible",
                detail="unknown whether the client can Direct Play (§9.1)",
            )
        )
    if snapshot.media_is_4k is None:
        unknowns.append(
            Reason(
                "metric_unknown",
                subject="media_is_4k",
                detail="unknown whether the media is 4K (§9.4 conditional rules)",
            )
        )
    if not snapshot.requires_transcode and snapshot.direct_play_possible is False:
        warnings.append(
            Reason(
                "snapshot_inconsistent_direct_play",
                subject="direct_play_possible",
                detail=(
                    "snapshot reports no transcoding required but the client "
                    "cannot Direct Play; request evidence treated as degraded"
                ),
            )
        )

    # ------------------------------------------------------------------
    # Background workloads (§9.1 input; §9.2 yield steps; §9.3 priority).
    # ------------------------------------------------------------------
    normal_backup_active = any(
        workload.kind is WorkloadClass.NORMAL_BACKUP
        for workload in snapshot.background_workloads
    )
    for workload in snapshot.background_workloads:
        infos.append(
            Reason(
                "background_workload_active",
                subject=workload.kind.value,
                detail=workload.label or workload.kind.value,
            )
        )
    if normal_backup_active and snapshot.backup_throttling_permitted is None:
        unknowns.append(
            Reason(
                "metric_unknown",
                subject="backup_throttling_permitted",
                detail=(
                    "a normal backup is active but the backup policy does not "
                    "state whether throttling is permitted (§9.2 #4)"
                ),
            )
        )
    elif normal_backup_active and snapshot.backup_throttling_permitted is False:
        infos.append(
            Reason(
                "backup_throttling_forbidden_by_policy",
                subject="backup_throttling_permitted",
                detail=(
                    "backup policy does not permit throttling; §9.2 step 4 is "
                    "skipped"
                ),
            )
        )
    if snapshot.pressure_sustained:
        infos.append(
            Reason(
                "sustained_pressure_reported",
                subject="pressure_sustained",
                detail="caller reports sustained pressure (§9.2 #6)",
            )
        )

    # ------------------------------------------------------------------
    # Outcome assembly.  Precedence: violations > fail-closed inputs >
    # warnings > clean allow.  Unknown/degraded inputs can therefore never
    # produce a silent allow.
    # ------------------------------------------------------------------
    if rejects:
        outcome = AdmissionOutcome.TEMPORARILY_REJECT
    elif unknowns and policy.unknown_inputs_action is FailClosedAction.TEMPORARILY_REJECT:
        outcome = AdmissionOutcome.TEMPORARILY_REJECT
    elif unknowns or warnings:
        outcome = AdmissionOutcome.ALLOW_WITH_WARNING
    else:
        outcome = AdmissionOutcome.ALLOW
        infos.insert(
            0,
            Reason(
                "within_envelope",
                detail=(
                    "all measured resources are within the configured safe "
                    "operating envelope (§9.1)"
                ),
            ),
        )

    # ------------------------------------------------------------------
    # §9.1 optional lower-bitrate / direct-play alternative — only when the
    # snapshot attests the client and media support it.
    # ------------------------------------------------------------------
    alternative: Optional[AlternativeOption] = None
    if candidate_transcode and snapshot.direct_play_possible is True and any(
        reason.code in _TRANSCODE_REJECT_CODES for reason in rejects
    ):
        alternative = AlternativeOption(
            kind=AlternativeKind.DIRECT_PLAY,
            detail=(
                "client and media support Direct Play; retry as a direct-play "
                "stream (§9.4: prefer Direct Play)"
            ),
        )
    elif (
        network_rejected
        and snapshot.lower_bitrate_available
        and available_kbps is not None
    ):
        alternative = AlternativeOption(
            kind=AlternativeKind.LOWER_BITRATE,
            max_bitrate_kbps=available_kbps,
            detail=(
                "offer a lower-bitrate rendition at or below the measured "
                "available bandwidth (§9.1)"
            ),
        )

    # §9.1 "retain the user's request where appropriate and suggest retry":
    # refusal is temporary except when retrying the same request can never
    # succeed (4K transcoding; transcode refusal where Direct Play is
    # impossible).
    if outcome is not AdmissionOutcome.TEMPORARILY_REJECT:
        retry_advisable = False
    else:
        permanent = any(
            reason.code == "transcode_4k_not_planned" for reason in rejects
        ) or (
            any(
                reason.code == "transcode_not_permitted_by_policy"
                for reason in rejects
            )
            and snapshot.direct_play_possible is False
        )
        retry_advisable = not permanent

    # ------------------------------------------------------------------
    # §9.2 protection ordering.  On any non-allow outcome, background work
    # yields before new streams are refused; on an allow the administrator
    # is only notified if pressure is sustained.
    # ------------------------------------------------------------------
    if outcome is AdmissionOutcome.ALLOW:
        recommended_actions: Tuple[ProtectionAction, ...] = (
            (ProtectionAction.NOTIFY_ADMIN_SUSTAINED_PRESSURE,)
            if snapshot.pressure_sustained
            else ()
        )
    else:
        recommended_actions = protection_sequence(
            reject=(outcome is AdmissionOutcome.TEMPORARILY_REJECT),
            backup_throttling_permitted=bool(
                snapshot.backup_throttling_permitted and normal_backup_active
            ),
            sustained_pressure=snapshot.pressure_sustained,
        )

    if policy.requires_benchmark_evidence:
        infos.append(
            Reason(
                "policy_defaults_require_benchmark_evidence",
                subject="requires_benchmark_evidence",
                detail=(
                    "decision made under §9.4 conservative defaults; measured "
                    "§9.5 benchmark results have not yet replaced them"
                ),
            )
        )

    reasons: Tuple[Reason, ...] = tuple(rejects + warnings + unknowns + infos)
    return Decision(
        outcome=outcome,
        reasons=reasons,
        recommended_actions=recommended_actions,
        alternative=alternative,
        retry_advisable=retry_advisable,
    )
