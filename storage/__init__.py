"""Olympus Mons storage foundation (SPR1-A2-01).

Public contracts published here and consumed later by A4 (media), A5 (backup)
and the Phase 5 admin API are documented in ``storage/README.md``.

Safety invariants enforced by this package (ARCHITECTURE §7, §11.2, §20):

* Stable volume identity is derived from filesystem UUID (primary), partition
  UUID, and device serial/WWN where available.  ``/dev/sdX`` style names are
  runtime-only hints and are NEVER part of a volume identity.
* All OS-specific probing happens behind a read-only ``CommandRunner`` adapter;
  no destructive disk operation is implemented anywhere in this package.
* The mount-safety guard and write-guard fail closed: when the expected volume
  is absent, the observed identity is unknown, or the identity mismatches,
  writes are refused — the code never silently falls back to the root
  filesystem.
"""

from __future__ import annotations

from .adapter import (
    CommandError,
    CommandFailed,
    CommandNotAllowed,
    CommandResult,
    CommandRunner,
    CommandUnavailable,
    LinuxCommandRunner,
)
from .allocation import (
    AllocationSummary,
    CapacityViolation,
    DOMAIN_BACKUP,
    DOMAIN_MEDIA,
    compute_unallocated,
    validate_allocation,
)
from .discovery import (
    DiscoveredDevice,
    DiscoveredPartition,
    DiscoveredVolume,
    DiscoveryError,
    DiscoveryResult,
    ScanClassification,
    VolumeClass,
    classify_scan,
    discover_volumes,
)
from .identity import VolumeIdentity
from .mount_guard import (
    IdentityMismatchError,
    IdentityUnknownError,
    LinuxMountProbe,
    MountAbsentError,
    MountObservation,
    MountProbe,
    MountSafetyDecision,
    MountSafetyError,
    MountSafetyGuard,
    ProbeUnavailableError,
    WriteGuard,
    verify_expected_volume,
)
from .registry import (
    RegistryError,
    StorageRegistry,
    UnknownVolume,
    VolumeRecord,
)
from .thresholds import (
    DEFAULT_THRESHOLD_POLICY,
    ThresholdBehaviors,
    ThresholdConfigError,
    ThresholdDecision,
    ThresholdLevel,
    ThresholdPolicy,
    UsageSnapshot,
    evaluate_thresholds,
)

__version__ = "0.1.0"

__all__ = [
    "__version__",
    # adapter
    "CommandError",
    "CommandFailed",
    "CommandNotAllowed",
    "CommandResult",
    "CommandRunner",
    "CommandUnavailable",
    "LinuxCommandRunner",
    # allocation
    "AllocationSummary",
    "CapacityViolation",
    "DOMAIN_BACKUP",
    "DOMAIN_MEDIA",
    "compute_unallocated",
    "validate_allocation",
    # discovery
    "DiscoveredDevice",
    "DiscoveredPartition",
    "DiscoveredVolume",
    "DiscoveryError",
    "DiscoveryResult",
    "ScanClassification",
    "VolumeClass",
    "classify_scan",
    "discover_volumes",
    # identity
    "VolumeIdentity",
    # mount guard
    "IdentityMismatchError",
    "IdentityUnknownError",
    "LinuxMountProbe",
    "MountAbsentError",
    "MountObservation",
    "MountProbe",
    "MountSafetyDecision",
    "MountSafetyError",
    "MountSafetyGuard",
    "ProbeUnavailableError",
    "WriteGuard",
    "verify_expected_volume",
    # registry
    "RegistryError",
    "StorageRegistry",
    "UnknownVolume",
    "VolumeRecord",
    # thresholds
    "DEFAULT_THRESHOLD_POLICY",
    "ThresholdBehaviors",
    "ThresholdConfigError",
    "ThresholdDecision",
    "ThresholdLevel",
    "ThresholdPolicy",
    "UsageSnapshot",
    "evaluate_thresholds",
]
