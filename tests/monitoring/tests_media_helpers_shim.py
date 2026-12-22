"""Test-time helper: live monitoring Decisions for the emitter crosscheck.

Imports the integrated monitoring package at test time (read-only) and
builds genuine ``Decision`` objects from ``ResourceSnapshot`` fixtures — the
same duck-typed pattern media's crosscheck tests use.  Lives here (not in
the emitters) so monitoring source keeps zero package imports.
"""

from __future__ import annotations

import sys
import os
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from monitoring import (  # noqa: E402
    ActiveStream,
    Reading,
    ResourceSnapshot,
    Trend,
    evaluate_admission,
)


def reject_snapshot():
    """A live Decision: third stream under the conservative cap → reject."""
    return evaluate_admission(ResourceSnapshot(
        cpu_percent=Reading.ok(35.0),
        cpu_load_trend=Trend.STABLE,
        memory_percent=Reading.ok(45.0),
        temperature_c=Reading.ok(55.0),
        thermal_throttling=Reading.ok(False),
        network_available_kbps=Reading.ok(50_000.0),
        disk_read_latency_ms=Reading.ok(8.0),
        disk_queue_depth=Reading.ok(1.0),
        active_streams=(
            ActiveStream(bitrate_kbps=8_000.0, is_direct_play=True),
            ActiveStream(bitrate_kbps=8_000.0, is_direct_play=True),
        ),
        requested_bitrate_kbps=8_000.0,
        requires_transcode=False,
        direct_play_possible=True,
        lower_bitrate_available=False,
        media_is_4k=False,
    ))


def warn_snapshot():
    """A live Decision: warning-band memory pressure → allow_with_warning."""
    return evaluate_admission(ResourceSnapshot(
        cpu_percent=Reading.ok(35.0),
        cpu_load_trend=Trend.STABLE,
        memory_percent=Reading.ok(76.0),
        temperature_c=Reading.ok(55.0),
        thermal_throttling=Reading.ok(False),
        network_available_kbps=Reading.ok(50_000.0),
        disk_read_latency_ms=Reading.ok(8.0),
        disk_queue_depth=Reading.ok(1.0),
        requested_bitrate_kbps=8_000.0,
        requires_transcode=False,
        direct_play_possible=True,
    ))
