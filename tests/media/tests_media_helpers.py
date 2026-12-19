"""Shared decision builders for the media throttling/transport tests.

Builds REAL admission Decisions through ``monitoring.evaluate_admission`` so
the planner and transport are always exercised against the documented
contract shapes (monitoring/README.md §Decision shape) — not hand-waved
stand-ins. Not collected by unittest (module name does not start with
``test_``).
"""

from __future__ import annotations

import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from media.throttling import build_throttling_plan  # noqa: E402

from monitoring import (  # noqa: E402
    ActiveStream,
    BackgroundWorkload,
    Reading,
    ResourceSnapshot,
    Trend,
    WorkloadClass,
    WorkloadPriorityPolicy,
    evaluate_admission,
)

DEFAULT_POLICY = WorkloadPriorityPolicy()


def pressure_snapshot(
    *,
    sustained: bool = True,
    with_backup: bool = False,
    backup_permitted: bool | None = None,
) -> ResourceSnapshot:
    """CPU-critical snapshot with a running download workload."""
    workloads: tuple = (
        BackgroundWorkload(kind=WorkloadClass.MEDIA_DOWNLOADS, label="qbittorrent"),
    )
    if with_backup:
        workloads = workloads + (
            BackgroundWorkload(kind=WorkloadClass.NORMAL_BACKUP, label="nightly"),
        )
    return ResourceSnapshot(
        cpu_percent=Reading.ok(95.0),
        cpu_load_trend=Trend.STABLE,
        memory_percent=Reading.ok(58.0),
        temperature_c=Reading.ok(68.0),
        thermal_throttling=Reading.ok(False),
        network_available_kbps=Reading.ok(25_000.0),
        disk_read_latency_ms=Reading.ok(11.0),
        disk_queue_depth=Reading.ok(2.0),
        active_streams=(ActiveStream(bitrate_kbps=8_000.0, is_direct_play=True),),
        requested_bitrate_kbps=12_000.0,
        requires_transcode=False,
        direct_play_possible=True,
        lower_bitrate_available=True,
        media_is_4k=False,
        background_workloads=workloads,
        backup_throttling_permitted=backup_permitted,
        pressure_sustained=sustained,
    )


def full_pressure_plan(with_backup: bool = False):
    """Real reject-outcome plan: preserve → downloads → defer → reject → notify."""
    decision = evaluate_admission(
        pressure_snapshot(with_backup=with_backup, backup_permitted=True)
    )
    return build_throttling_plan(decision, DEFAULT_POLICY)


def allow_plan():
    """Real allow-outcome plan: no steps (resources within envelope)."""
    decision = evaluate_admission(ResourceSnapshot(
        cpu_percent=Reading.ok(20.0),
        cpu_load_trend=Trend.STABLE,
        memory_percent=Reading.ok(30.0),
        temperature_c=Reading.ok(45.0),
        thermal_throttling=Reading.ok(False),
        network_available_kbps=Reading.ok(90_000.0),
        disk_read_latency_ms=Reading.ok(2.0),
        disk_queue_depth=Reading.ok(1.0),
        active_streams=(),
        requested_bitrate_kbps=6_000.0,
        requires_transcode=False,
        direct_play_possible=True,
        lower_bitrate_available=False,
        media_is_4k=False,
    ))
    return build_throttling_plan(decision, DEFAULT_POLICY)
