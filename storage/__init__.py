"""Olympus Mons storage foundation (SPR1-A2-01; extended by SPR2-A2-01).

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
* The dependency registry (§7.9) runs on its OWN dedicated SQLite database
  (``dependency-schema`` v1); the volume-registry v1 schema is never migrated.
* Safe eject (§7.8) and migration preflight (§7.10) are decision-only and fail
  closed: unknown dependency status BLOCKS eject, and the unmount authorization
  / source-deletion action are DATA objects (token-guarded) that future
  Pi-gated host services execute — no unmount, copy or delete capability ships
  in this package.
* The file-to-drive inventory (§7.6) runs on its OWN dedicated SQLite database
  (``file-inventory-schema`` v1) and never answers "which drive contains this
  path?" without verified volume identity: scan listings are consumed as DATA
  (no filesystem walking here), and a same-path/different-volume situation is
  reported as an explicit identity_mismatch, never guessed.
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
from .dependencies import (
    DEPENDENCIES_SCHEMA_VERSION,
    DEPENDENCY_CATEGORIES,
    DEPENDENCY_SCHEMA_STAMP,
    DEPENDENCY_STATUSES,
    DependencyError,
    DependencyRecord,
    DependencyRegistry,
    DependencySchemaError,
    UnknownDependency,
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
from .eject import (
    Classification,
    ClassifiedDependency,
    EjectAuthorization,
    EjectCoordinator,
    EjectDecision,
    EjectError,
    EjectRefused,
    EjectReason,
    EjectScanReport,
    LinuxOpenFileProbe,
    OpenFileProbe,
    OpenFileProbeError,
    ProbeFailure,
    classify_dependency,
)
from .identity import VolumeIdentity
from .inventory import (
    DRIFT_AUDIT_CAP,
    FILE_CATEGORIES,
    FILE_INVENTORY_SCHEMA_STAMP,
    INVENTORY_SCHEMA_VERSION,
    FileInventory,
    FileRecord,
    InventoryError,
    InventorySchemaError,
    LocateKind,
    LocateResult,
    ScanBatch,
    ScanEntry,
    ScanReconciliation,
    ScanVerdict,
    ScanVerdictKind,
    UnknownFile,
    VolumeClaim,
    VolumeExpectation,
    reconcile_scan,
)
from .migration import (
    MigrationItem,
    MigrationPlan,
    MigrationPreflight,
    MigrationPreflightError,
    SourceDeletionAction,
    SourceDeletionNotAllowed,
    VerificationPolicy,
)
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

__version__ = "0.2.0"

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
    # dependencies (SPR2-A2-01)
    "DEPENDENCIES_SCHEMA_VERSION",
    "DEPENDENCY_CATEGORIES",
    "DEPENDENCY_SCHEMA_STAMP",
    "DEPENDENCY_STATUSES",
    "DependencyError",
    "DependencyRecord",
    "DependencyRegistry",
    "DependencySchemaError",
    "UnknownDependency",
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
    # eject (SPR2-A2-01)
    "Classification",
    "ClassifiedDependency",
    "EjectAuthorization",
    "EjectCoordinator",
    "EjectDecision",
    "EjectError",
    "EjectRefused",
    "EjectReason",
    "EjectScanReport",
    "LinuxOpenFileProbe",
    "OpenFileProbe",
    "OpenFileProbeError",
    "ProbeFailure",
    "classify_dependency",
    # identity
    "VolumeIdentity",
    # inventory (SPR2-A2-03)
    "DRIFT_AUDIT_CAP",
    "FILE_CATEGORIES",
    "FILE_INVENTORY_SCHEMA_STAMP",
    "INVENTORY_SCHEMA_VERSION",
    "FileInventory",
    "FileRecord",
    "InventoryError",
    "InventorySchemaError",
    "LocateKind",
    "LocateResult",
    "ScanBatch",
    "ScanEntry",
    "ScanReconciliation",
    "ScanVerdict",
    "ScanVerdictKind",
    "UnknownFile",
    "VolumeClaim",
    "VolumeExpectation",
    "reconcile_scan",
    # migration (SPR2-A2-01)
    "MigrationItem",
    "MigrationPlan",
    "MigrationPreflight",
    "MigrationPreflightError",
    "SourceDeletionAction",
    "SourceDeletionNotAllowed",
    "VerificationPolicy",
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
