"""Olympus Mons resource admission model (SPR1-A7-01).

Pure decision logic for multi-resource stream admission, existing-session
protection ordering and workload priority (ARCHITECTURE §9.1–§9.5).  The
package collects no telemetry and probes no OS: all evidence arrives in a
caller-provided :class:`ResourceSnapshot` (telemetry adapters are Pi-gated
later work).

Published contracts, consumed later by A4 (media throttling) and the
Phase 5 admin API, are documented in ``monitoring/README.md``:

* ``evaluate_admission(snapshot, policy) -> Decision`` — allow /
  allow_with_warning / temporarily_reject, every decision carrying
  machine-readable reasons; ``terminate_existing`` is not an expressible
  outcome (§9.2).
* :class:`AdmissionPolicy` — every threshold externalized, with §9.4
  conservative defaults locked behind ``requires_benchmark_evidence``.
* :class:`WorkloadPriorityPolicy` — the §9.3 priority order as data.
"""

from __future__ import annotations

from .admission import evaluate_admission
from .alerts import (
    SCHEMA_STATEMENTS,
    SCHEMA_VERSION,
    AlertContextError,
    AlertPolicy,
    AlertPolicyError,
    AlertRule,
    AlertSeverity,
    Audience,
    AuditEvent,
    DEFAULT_ALERT_POLICY,
    DEFAULT_ALERT_RULES,
    FiredAlert,
    MessageFormatError,
    NotificationNotFound,
    NotificationParam,
    NotificationPermissionError,
    NotificationRecord,
    NotificationSchemaError,
    NotificationState,
    NotificationStateError,
    NotificationStore,
    NotificationStoreError,
    NotificationValidationError,
    REDACTED_PLACEHOLDER,
    evaluate_alert_rules,
    render_message,
)
from .channels import (
    ChannelConfig,
    DeliveryResult,
    EmailChannel,
    InDashboardChannel,
    NotConfiguredError,
    NotificationChannel,
    TelegramChannel,
)
from .decision import (
    ADMISSION_REASON_CODES,
    AdmissionOutcome,
    AlternativeKind,
    AlternativeOption,
    Decision,
    PROTECTION_ACTION_ORDER,
    ProtectionAction,
    Reason,
    protection_index,
    protection_sequence,
)
from .decisions import (
    DECISION_LIST_DEFAULT_LIMIT,
    DECISION_LIST_MAX_LIMIT,
    DECISION_MAX_REASON_CODES,
    DECISION_SCHEMA_NAME,
    DECISION_SCHEMA_STATEMENTS,
    DECISION_SCHEMA_VERSION,
    DecisionAuditEvent,
    DecisionNotFound,
    DecisionPermissionError,
    DecisionRecord,
    DecisionSchemaError,
    DecisionStore,
    DecisionStoreError,
    DecisionValidationError,
    PolicySnapshot,
    PolicySnapshotNotFound,
    PolicySnapshotStore,
    snapshot_fingerprint,
)
from .emitters import (
    BACKUP_REFUSAL_KINDS,
    EmittedNotification,
    EmissionError,
    emit_admission_decision,
    emit_backup_refusal,
    emit_eject_outcome,
    emit_migration_outcome,
    emit_storage_thresholds,
)
from .policy import (
    CONSERVATIVE_MAX_DIRECT_PLAY_STREAMS,
    CONSERVATIVE_MAX_TOTAL_STREAMS,
    CONSERVATIVE_MAX_TRANSCODE_STREAMS,
    AdmissionPolicy,
    AdmissionPolicyError,
    DEFAULT_ADMISSION_POLICY,
    DEFAULT_WORKLOAD_PRIORITY_ORDER,
    FailClosedAction,
    POLICY_JSON_FORMAT,
    POLICY_JSON_FORMAT_VERSION,
    WorkloadClass,
    WorkloadPriorityPolicy,
    policy_from_json,
    policy_to_json,
)
from .readings import MetricStatus, Reading, Trend
from .snapshot import (
    ActiveStream,
    BackgroundWorkload,
    ResourceSnapshot,
    SnapshotError,
)

__version__ = "0.1.0"

__all__ = [
    "__version__",
    # admission
    "evaluate_admission",
    # decision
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
    # policy
    "CONSERVATIVE_MAX_DIRECT_PLAY_STREAMS",
    "CONSERVATIVE_MAX_TOTAL_STREAMS",
    "CONSERVATIVE_MAX_TRANSCODE_STREAMS",
    "AdmissionPolicy",
    "AdmissionPolicyError",
    "DEFAULT_ADMISSION_POLICY",
    "DEFAULT_WORKLOAD_PRIORITY_ORDER",
    "FailClosedAction",
    "POLICY_JSON_FORMAT",
    "POLICY_JSON_FORMAT_VERSION",
    "WorkloadClass",
    "WorkloadPriorityPolicy",
    "policy_from_json",
    "policy_to_json",
    # readings
    "MetricStatus",
    "Reading",
    "Trend",
    # snapshot
    "ActiveStream",
    "BackgroundWorkload",
    "ResourceSnapshot",
    "SnapshotError",
    # alerts (SPR2-A7-03, §12)
    "SCHEMA_STATEMENTS",
    "SCHEMA_VERSION",
    "AlertContextError",
    "AlertPolicy",
    "AlertPolicyError",
    "AlertRule",
    "AlertSeverity",
    "Audience",
    "AuditEvent",
    "DEFAULT_ALERT_POLICY",
    "DEFAULT_ALERT_RULES",
    "FiredAlert",
    "MessageFormatError",
    "NotificationNotFound",
    "NotificationParam",
    "NotificationPermissionError",
    "NotificationRecord",
    "NotificationSchemaError",
    "NotificationState",
    "NotificationStateError",
    "NotificationStore",
    "NotificationStoreError",
    "NotificationValidationError",
    "REDACTED_PLACEHOLDER",
    "evaluate_alert_rules",
    "render_message",
    # channels (SPR2-A7-03, §12 — interface-only)
    "ChannelConfig",
    "DeliveryResult",
    "EmailChannel",
    "InDashboardChannel",
    "NotConfiguredError",
    "NotificationChannel",
    "TelegramChannel",
    # decision log + policy snapshots (SPR2-A7-06, decision-schema v1)
    "DECISION_LIST_DEFAULT_LIMIT",
    "DECISION_LIST_MAX_LIMIT",
    "DECISION_MAX_REASON_CODES",
    "DECISION_SCHEMA_NAME",
    "DECISION_SCHEMA_STATEMENTS",
    "DECISION_SCHEMA_VERSION",
    "DecisionAuditEvent",
    "DecisionNotFound",
    "DecisionPermissionError",
    "DecisionRecord",
    "DecisionSchemaError",
    "DecisionStore",
    "DecisionStoreError",
    "DecisionValidationError",
    "PolicySnapshot",
    "PolicySnapshotNotFound",
    "PolicySnapshotStore",
    "snapshot_fingerprint",
    # emitters (SPR2-A7-04 — emission wiring)
    "BACKUP_REFUSAL_KINDS",
    "EmittedNotification",
    "EmissionError",
    "emit_admission_decision",
    "emit_backup_refusal",
    "emit_eject_outcome",
    "emit_migration_outcome",
    "emit_storage_thresholds",
]
