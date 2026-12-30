"""Pydantic v2 mirrors of the PUBLISHED Olympus Mons contracts (SPR2-A0-01,
extended by SPR2-A0-05 and SPR2-A0-06).

Server-side version of the admin-UI drift-pinning philosophy (ADR-0003 §5):
every shape here mirrors a published contract, and
``tests/controlplane/test_contract_crosscheck.py`` compares these models —
field names, vocabularies and behavior matrices — against the live Python
packages (``storage``, ``identity``, ``monitoring``) cell by cell, so drift
fails the build.

Conventions (reconciled with ``admin-ui/api/CONTRACT.md``):

* C2 — field names are snake_case, exactly the published Python fields.
* C3 — byte counts are non-negative JSON integers (all fixtures « 2^53).
* C4/C5 — timestamps are ISO-8601 UTC strings; ``None`` serializes as JSON
  ``null``. Unknown is ``null``, never a fabricated default.
* Error envelope (CONTRACT.md §3): ``{"error": {"code", "message", "details"}}``.

Differences from the UI draft are reconciliation decisions, documented in
``controlplane/README.md`` (questions Q1–Q13) — nothing is invented silently.
"""

from __future__ import annotations

from typing import Annotated, Any, Dict, List, Literal, Optional, Union

from pydantic import BaseModel, ConfigDict, Field

API_VERSION = "v1"
API_PREFIX = "/api/v1"
SERVICE_NAME = "olympus-control-plane"
SOFTWARE_VERSION = "0.1.0"

# ---------------------------------------------------------------------------
# Mirrored vocabularies (each crosschecked against its published source)
# ---------------------------------------------------------------------------

#: storage.registry.VOLUME_STATES (schema v1 DDL CHECK).
VOLUME_STATES: tuple = (
    "unregistered",
    "pending",
    "registered",
    "unavailable",
    "eject_pending",
)

#: storage.registry.TRANSITIONS (the nine legal transitions).
VOLUME_TRANSITIONS: tuple = (
    {"from_state": "unregistered", "action": "request_registration", "to_state": "pending"},
    {"from_state": "pending", "action": "approve", "to_state": "registered"},
    {"from_state": "pending", "action": "reject", "to_state": "unregistered"},
    {"from_state": "registered", "action": "mark_unavailable", "to_state": "unavailable"},
    {"from_state": "unavailable", "action": "mark_reavailable", "to_state": "registered"},
    {"from_state": "registered", "action": "request_eject", "to_state": "eject_pending"},
    {"from_state": "eject_pending", "action": "cancel_eject", "to_state": "registered"},
    {"from_state": "eject_pending", "action": "mark_unavailable", "to_state": "unavailable"},
    {"from_state": "eject_pending", "action": "complete_eject_deregister", "to_state": "unregistered"},
)

#: storage.allocation DOMAINS.
ALLOCATION_DOMAINS: tuple = ("media", "backup")

#: storage.thresholds ThresholdLevel values.
THRESHOLD_LEVELS: tuple = ("ok", "notice", "warning", "critical", "protection", "emergency")

#: storage.thresholds ThresholdBehaviors field names (``as_dict()`` keys).
THRESHOLD_BEHAVIOR_FIELDS: tuple = (
    "show_capacity_trend",
    "notify_admins",
    "forecast_exhaustion",
    "require_reserve_check",
    "pause_new_downloads",
    "block_new_allocations",
    "stop_nonessential_writes",
    "protect_headroom",
    "allow_existing_streams",
)

#: storage.dependencies DEPENDENCY_CATEGORIES (§7.9, exactly).
DEPENDENCY_CATEGORIES: tuple = (
    "active_read",
    "active_write",
    "stored_content",
    "application_data",
    "service_reference",
    "system_reference",
)

#: storage.dependencies DEPENDENCY_STATUSES.
DEPENDENCY_STATUSES: tuple = ("ok", "stale", "unknown")

#: storage.eject Classification values.
EJECT_CLASSIFICATIONS: tuple = ("blocker", "resolvable", "unknown", "warn", "resolved")

#: monitoring.decision AdmissionOutcome (closed three-member set).
ADMISSION_OUTCOMES: tuple = ("allow", "allow_with_warning", "temporarily_reject")

#: monitoring.decision PROTECTION_ACTION_ORDER (§9.2 order).
PROTECTION_ACTION_ORDER: tuple = (
    "preserve_active_streams",
    "throttle_pause_background_downloads",
    "defer_library_and_maintenance",
    "throttle_non_critical_backup",
    "reject_new_streams",
    "notify_admin_sustained_pressure",
)

#: The 30-code stable reason vocabulary (monitoring/README.md, "Reason-code
#: vocabulary (stable)"). Crosschecked against codes the engine actually emits.
ADMISSION_REASON_CODES: tuple = (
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
)

#: monitoring.policy WorkloadClass values (§9.3).
WORKLOAD_CLASSES: tuple = (
    "host_storage_safety",
    "existing_playback",
    "critical_backup",
    "new_playback_admission",
    "normal_backup",
    "media_downloads",
    "seeding",
    "maintenance",
)

#: monitoring.policy DEFAULT_WORKLOAD_PRIORITY_ORDER (§9.3 exact order).
DEFAULT_WORKLOAD_PRIORITY_ORDER: tuple = (
    "host_storage_safety",
    "existing_playback",
    "critical_backup",
    "new_playback_admission",
    "normal_backup",
    "media_downloads",
    "seeding",
    "maintenance",
)

#: monitoring.readings MetricStatus values.
METRIC_STATUSES: tuple = ("ok", "degraded", "unknown")

#: monitoring.readings Trend values.
TREND_VALUES: tuple = ("falling", "stable", "rising", "unknown")

#: Error-code vocabulary (CONTRACT.md §3): the nine contract-mirrored codes
#: plus the transport-level codes this API emits. ``contract_violation`` is a
#: CLIENT-side guard code and is deliberately not emitted here.
API_ERROR_CODES: tuple = (
    "capacity_violation",
    "illegal_transition",
    "validation_error",
    "schema_error",
    "unknown_volume",
    "snapshot_error",
    "admission_policy_error",
    "policy_error",
    "pruning_not_allowed",
    "not_found",
    "bad_request",
    "unauthorized",
    "forbidden",
    "unavailable",
    "internal",
    # ADR-0005 (SPR2-A0-05): notification-mutation codes. ``mutations_disabled``
    # is the fail-closed gating code (default-off switch); ``unknown_notification``
    # mirrors the notification store's NotificationNotFound refusal.
    "mutations_disabled",
    "unknown_notification",
    # SPR2-A0-06 (storage/README.md §11): the R2-for-runtime scan-ingest gate
    # (default-off switch, checked BEFORE any inventory access) — the
    # file-inventory analogue of ``mutations_disabled``.
    "ingest_disabled",
    "unknown_file",
    # SPR2-A0-07 (identity/README.md §9; ADR-0006): the session gate emits
    # ``unauthorized`` (401; the machine-readable deny reason rides in
    # ``details.reason`` — identity README §9.3 AUTH_DENY_REASONS),
    # ``store_error`` (503; an unexpected session-store fault at the gate or
    # in login issuance) and ``rate_limited`` (429; login only, with
    # ``details.retry_after_seconds``), plus ``verifier_not_configured``
    # (503; the fail-closed default: a store is configured but no credential
    # verifier is — identity/README §9.1, ADR-0006 §3).
    "store_error",
    "rate_limited",
    "verifier_not_configured",
    # SPR2-A0-10 (ADR-0008): the console role gate. A subject without
    # platform_administrator gets ``forbidden`` (403, ``details.reason`` =
    # ``role_not_permitted``); a missing or faulty role source gets one of
    # these two 503 codes (fail closed — never an allow).
    "role_resolver_not_configured",
    "role_resolver_error",
)

#: Console role-gate deny reasons (SPR2-A0-10; ADR-0008), served in
#: ``details.reason``: ``role_not_permitted`` (403 ``forbidden``) and the two
#: 503 codes (which ride as both envelope code and reason). Pinned against
#: ``controlplane.auth.ROLE_GATE_DENY_REASONS`` by the auth-wiring crosscheck.
ROLE_GATE_DENY_REASONS: tuple = (
    "role_not_permitted",
    "role_resolver_not_configured",
    "role_resolver_error",
)

#: identity.gateway ``authenticate`` deny reasons (identity/README.md §9.3;
#: ADR-0006 §2) — mirrored vocabulary, pinned against the live module by
#: ``test_auth_wiring.CrosscheckTests``.
#: The gate serves these in ``details.reason`` of the 401/503 envelope.
AUTH_DENY_REASONS: tuple = (
    "missing_authorization",
    "malformed_authorization",
    "unknown_scheme",
    "unknown_session",
    "expired",
    "revoked",
    "store_error",
)

#: identity.gateway ``LoginService`` deny reasons (identity/README.md §9.4;
#: ADR-0006 §4) — mirrored vocabulary, pinned against the live module by
#: ``test_auth_wiring.CrosscheckTests``.
#: The login route serves ``rate_limited`` as a 429 envelope code and the
#: rest as ``details.reason`` of a 401/503 envelope.
LOGIN_DENY_REASONS: tuple = (
    "rate_limited",
    "invalid_credentials",
    "verifier_error",
    "session_create_failed",
    "store_error",
)

#: Loud posture note served by ``GET /api/v1/health`` while the session gate
#: is INACTIVE (no session store configured): the zero-regression legacy
#: surface, documented (SPR2-A0-07; identity/README.md §9.7).
AUTH_POSTURE_LEGACY_NOTE = (
    "AUTH DISABLED: no session store is configured, so this instance serves "
    "the legacy UNAUTHENTICATED surface — every route is open to any caller "
    "and console ROLES ARE NOT ENFORCED (the ADR-0008 Platform-Administrator "
    "gate needs the session gate). Configure OLYMPUS_SESSION_DB (or inject "
    "session_store) to activate the session gate per ADR-0006; until then "
    "run this service ONLY on the trusted loopback/Unix-socket path "
    "(ADR-0004)."
)

#: Posture note served by ``GET /api/v1/health`` while the session gate is
#: ACTIVE: every route except the reviewed public allowlist requires a valid
#: Bearer session.
AUTH_POSTURE_ENABLED_NOTE = (
    "AUTH ENABLED: session gate active (identity/README.md §9, ADR-0006). "
    "Public allowlist (path-based) is exactly /openapi.json, /api/v1/health "
    "and /api/v1/auth/login; every other path requires a valid Bearer "
    "session (401 unauthorized + reason; 503 store_error on store faults). "
    "Console role gate (ADR-0008): every gated path except "
    "/api/v1/auth/logout additionally requires the platform_administrator "
    "role (403 forbidden/role_not_permitted); roles come from "
    "OLYMPUS_ROLE_ASSIGNMENTS or an injected resolver — none configured or a "
    "faulty source denies with 503 role_resolver_not_configured / "
    "role_resolver_error."
)

#: storage.inventory FILE_CATEGORIES (§7.7 filters, exactly these three).
FILE_CATEGORIES: tuple = ("media", "backup", "system")

#: storage.inventory.LocateKind values — the §7.6 verdicts. Only ``ok`` names
#: a physical volume; the other three are explicit, honest refusals (never a
#: guessed answer) and are served as first-class results.
LOCATE_KINDS: tuple = ("ok", "not_found", "identity_mismatch", "identity_unknown")

#: storage.inventory.ScanVerdictKind values (the reconciliation matrix).
SCAN_VERDICT_KINDS: tuple = ("new", "changed", "unchanged", "missing")

# ---------------------------------------------------------------------------
# Base model
# ---------------------------------------------------------------------------


class _ApiModel(BaseModel):
    """Common config: unknown fields are refused (fail closed, both ways)."""

    model_config = ConfigDict(extra="forbid")


# ---------------------------------------------------------------------------
# Storage — volume registry (storage.registry VolumeRecord, schema v1 DDL)
# ---------------------------------------------------------------------------


class VolumeRecordModel(_ApiModel):
    """Mirror of ``storage.registry.VolumeRecord`` (17 fields, DDL v1)."""

    id: int
    volume_key: str
    fs_uuid: Optional[str] = None
    partition_uuid: Optional[str] = None
    serial: Optional[str] = None
    wwn: Optional[str] = None
    fstype: Optional[str] = None
    label: Optional[str] = None
    friendly_name: Optional[str] = None
    mount_point: Optional[str] = None
    capacity_bytes: Optional[int] = None
    reserved_bytes: int = 0
    state: Literal[
        "unregistered", "pending", "registered", "unavailable", "eject_pending"
    ]
    device_hint: Optional[str] = None
    created_at: str
    updated_at: str
    last_seen_at: Optional[str] = None


class AllocationSummaryModel(_ApiModel):
    """Mirror of ``storage.allocation.AllocationSummary`` (derived, immutable)."""

    capacity_bytes: int
    reserved_bytes: int
    media_budget: int
    backup_budget: int
    total_budget: int
    usable_bytes: int
    unallocated_bytes: int


class VolumeListResponse(_ApiModel):
    """CONTRACT.md C8: complete array + ``generated_at`` stamp (no pagination)."""

    volumes: List[VolumeRecordModel]
    generated_at: str
    count: int


class VolumeDetailResponse(_ApiModel):
    """One volume + its allocation summary.

    ``allocation`` is ``null`` for volumes with UNKNOWN capacity (the registry
    refuses budgets on unknown capacity — ``null`` is the honest encoding, C5).
    ``thresholds``/``guard`` are always ``null`` in this read-only task: the
    API has no telemetry or mount-probe path (reconciliation Q4).
    """

    volume: VolumeRecordModel
    allocation: Optional[AllocationSummaryModel] = None
    thresholds: None = None
    guard: None = None


# ---------------------------------------------------------------------------
# Storage — dependency registry (storage.dependencies DependencyRecord, §7.9)
# ---------------------------------------------------------------------------


class DependencyRecordModel(_ApiModel):
    """Mirror of ``storage.dependencies.DependencyRecord.to_dict()``."""

    dependency_id: Optional[int] = None
    volume_key: str
    category: Literal[
        "active_read",
        "active_write",
        "stored_content",
        "application_data",
        "service_reference",
        "system_reference",
    ]
    owner: str
    path: Optional[str] = None
    status: Literal["ok", "stale", "unknown"]
    last_seen: str
    resolution_action: Optional[str] = None
    resolved_at: Optional[str] = None
    created_at: Optional[str] = None
    updated_at: Optional[str] = None


class DependencyListResponse(_ApiModel):
    """All dependencies recorded for one volume (resolved entries included)."""

    volume_key: str
    dependencies: List[DependencyRecordModel]
    count: int
    generated_at: str


# ---------------------------------------------------------------------------
# Storage — eject preview (storage.eject scan + decide; NO state change)
# ---------------------------------------------------------------------------


class ClassifiedDependencyModel(_ApiModel):
    """Mirror of ``storage.eject.ClassifiedDependency.to_dict()``."""

    classification: Literal["blocker", "resolvable", "unknown", "warn", "resolved"]
    dependency: DependencyRecordModel
    resolution_action: Optional[str] = None
    detail: str


class ProbeFailureModel(_ApiModel):
    """Mirror of ``storage.eject.ProbeFailure.to_dict()`` (always empty here:
    the preview runs no OS probes)."""

    probe: str
    detail: str


class EjectScanReportModel(_ApiModel):
    """Mirror of ``storage.eject.EjectScanReport.to_dict()``."""

    volume_key: str
    mount_point: Optional[str] = None
    findings: List[ClassifiedDependencyModel] = Field(default_factory=list)
    probe_failures: List[ProbeFailureModel] = Field(default_factory=list)


class EjectReasonModel(_ApiModel):
    """Mirror of ``storage.eject.EjectReason.to_dict()``."""

    code: str
    detail: str
    category: Optional[str] = None
    owner: Optional[str] = None
    path: Optional[str] = None


class EjectDecisionModel(_ApiModel):
    """Mirror of ``storage.eject.EjectDecision.to_dict()``."""

    authorized: bool
    volume_key: str
    state: Optional[str] = None
    reasons: List[EjectReasonModel] = Field(default_factory=list)
    warnings: List[EjectReasonModel] = Field(default_factory=list)


class EjectPreviewResponse(_ApiModel):
    """Eject PREVIEW: scan + classify without any state change.

    ``preview_only`` is always ``true`` and ``probes_run`` always ``false``
    (the API issues no OS commands); the real eject flow (request → probe-
    backed scan → authorize → host unmount steps) is a later owner-gated task.
    """

    generated_at: str
    volume_key: str
    state: Optional[str] = None
    preview_only: bool = True
    probes_run: bool = False
    note: str
    scan: EjectScanReportModel
    decision: EjectDecisionModel


# ---------------------------------------------------------------------------
# Audit (both registries, capped; CONTRACT.md §2.3 + §4.3, amended)
# ---------------------------------------------------------------------------


class VolumeRegistryAuditEventModel(_ApiModel):
    """Audit event from the volume registry (``audit_events`` DDL v1)."""

    source: Literal["volume_registry"] = "volume_registry"
    id: int
    occurred_at: str
    actor: str
    category: str
    volume_id: Optional[int] = None
    event: str
    details: Dict[str, Any]


class DependencyRegistryAuditEventModel(_ApiModel):
    """Audit event from the dependency registry (dedicated DB, same style)."""

    source: Literal["dependency_registry"] = "dependency_registry"
    id: int
    occurred_at: str
    actor: str
    category: str
    volume_key: Optional[str] = None
    event: str
    details: Dict[str, Any]


AuditEventModel = Annotated[
    Union[VolumeRegistryAuditEventModel, DependencyRegistryAuditEventModel],
    Field(discriminator="source"),
]


class AuditResponse(_ApiModel):
    """Recent events from BOTH registries, merged newest-first, capped.

    ``truncated`` is true when the merged result was cut to ``limit``.
    ``details`` is a parsed JSON object (reconciliation Q7) — the registries
    already parse the TEXT column via ``json.loads``.
    """

    generated_at: str
    count: int
    limit: int
    truncated: bool
    events: List[AuditEventModel]


# ---------------------------------------------------------------------------
# Monitoring — admission (pure evaluation; CONTRACT.md §2.5)
# ---------------------------------------------------------------------------


class ReadingModel(_ApiModel):
    """Mirror of ``monitoring.readings.Reading``: an unknown reading never
    carries a value (guard-enforced; the value invariant is re-checked by the
    engine at conversion time)."""

    status: Literal["ok", "degraded", "unknown"] = "unknown"
    value: Optional[float] = None


class ActiveStreamModel(_ApiModel):
    """Mirror of ``monitoring.snapshot.ActiveStream``."""

    bitrate_kbps: Optional[float] = None
    is_direct_play: bool = True
    label: str = ""


class BackgroundWorkloadModel(_ApiModel):
    """Mirror of ``monitoring.snapshot.BackgroundWorkload`` (§9.3 class)."""

    kind: str
    label: str = ""


class ResourceSnapshotModel(_ApiModel):
    """Mirror of ``monitoring.snapshot.ResourceSnapshot`` (all §9.1 inputs).

    Every field defaults to unknown: a bare snapshot is a valid, fully
    degraded input whose decision fails closed. Sequence fields are strict
    lists — ``null`` is rejected (SPR1-A8-06 LOW-2 semantics).
    """

    cpu_percent: ReadingModel = Field(default_factory=ReadingModel)
    cpu_load_trend: Literal["falling", "stable", "rising", "unknown"] = "unknown"
    memory_percent: ReadingModel = Field(default_factory=ReadingModel)
    temperature_c: ReadingModel = Field(default_factory=ReadingModel)
    thermal_throttling: ReadingModel = Field(default_factory=ReadingModel)
    network_available_kbps: ReadingModel = Field(default_factory=ReadingModel)
    disk_read_latency_ms: ReadingModel = Field(default_factory=ReadingModel)
    disk_queue_depth: ReadingModel = Field(default_factory=ReadingModel)
    active_streams: List[ActiveStreamModel] = Field(default_factory=list)
    requested_bitrate_kbps: Optional[float] = None
    requires_transcode: bool = False
    direct_play_possible: Optional[bool] = None
    lower_bitrate_available: bool = False
    media_is_4k: Optional[bool] = None
    background_workloads: List[BackgroundWorkloadModel] = Field(default_factory=list)
    backup_throttling_permitted: Optional[bool] = None
    pressure_sustained: bool = False


class AdmissionEvaluateRequest(_ApiModel):
    """Body of the one POST endpoint: a snapshot to evaluate (pure computation,
    no state)."""

    snapshot: ResourceSnapshotModel


class AdmissionReasonModel(_ApiModel):
    """Mirror of ``monitoring.decision.Reason``."""

    code: str
    detail: str = ""
    subject: Optional[str] = None


class AlternativeOptionModel(_ApiModel):
    """Mirror of ``monitoring.decision.AlternativeOption`` (§9.4: Direct Play
    alternatives carry ``max_bitrate_kbps: null``; lower-bitrate ones a
    positive ceiling — invariant enforced by the engine)."""

    kind: Literal["direct_play", "lower_bitrate"]
    detail: str = ""
    max_bitrate_kbps: Optional[float] = None


class AdmissionDecisionModel(_ApiModel):
    """Mirror of ``monitoring.decision.Decision``: closed three-member outcome,
    non-empty machine-readable reasons, §9.2-ordered recommended actions."""

    outcome: Literal["allow", "allow_with_warning", "temporarily_reject"]
    reasons: List[AdmissionReasonModel]
    recommended_actions: List[str] = Field(default_factory=list)
    alternative: Optional[AlternativeOptionModel] = None
    retry_advisable: bool = False


class AdmissionEvaluateResponse(_ApiModel):
    """Decision + the snapshot it was evaluated from (reconciliation Q5:
    snapshot carried beside the decision for evidence transparency) + the
    policy provenance (no policy store exists; the §9.4 conservative default
    profile is used)."""

    generated_at: str
    decision: AdmissionDecisionModel
    snapshot: ResourceSnapshotModel
    policy_profile: Literal["default_conservative_9_4"]
    policy_note: str


# ---------------------------------------------------------------------------
# Identity (identity.model; CONTRACT.md §2.4)
# ---------------------------------------------------------------------------


class RoleModel(_ApiModel):
    """One role: id, verbatim §6 display name, per-domain capability sets."""

    role_id: str
    display_name: str
    media_capabilities: List[str]
    backup_capabilities: List[str]


class IdentityRolesResponse(_ApiModel):
    """Six §6 roles + the grant-gated capabilities + the §6 normative rule."""

    generated_at: str
    roles: List[RoleModel]
    cross_user_grant_capabilities: List[str]
    grant_rule: str


class CapabilityCellModel(_ApiModel):
    """One verbatim §6 permission-table cell (identity.model.MatrixCell)."""

    domain: Literal["media", "backup"]
    row: str
    column: str
    cell: str
    capability: Optional[str] = None
    granted_roles: List[str] = Field(default_factory=list)
    requires_explicit_grant: bool = False
    note: Optional[str] = None


class IdentityCapabilitiesResponse(_ApiModel):
    """Capability ids per domain + the full cell-by-cell §6 transcription
    (``identity.model.CAPABILITY_CELLS``, table order preserved)."""

    generated_at: str
    media_capabilities: List[str]
    backup_capabilities: List[str]
    cross_user_grant_capabilities: List[str]
    cells: List[CapabilityCellModel]


# ---------------------------------------------------------------------------
# Monitoring — notification store (SPR2-A0-05; ADR-0005 audience rule)
# ---------------------------------------------------------------------------

#: monitoring.alerts.AlertSeverity values (crosschecked against the live enum).
NOTIFICATION_SEVERITIES: tuple = ("info", "warning", "critical")

#: monitoring.alerts.NotificationState values (crosschecked against the enum).
NOTIFICATION_STATES: tuple = ("active", "acknowledged", "resolved")

#: The distinct sources of the published rule matrix (monitoring/README.md §12,
#: ``DEFAULT_ALERT_RULES``; crosschecked against the live package). The API's
#: ``source`` filter is an EQUALITY filter on any non-empty string (the store
#: contract) — this tuple documents the known set, it does not gate the filter.
NOTIFICATION_RULE_SOURCES: tuple = ("backup", "host", "media", "monitoring", "storage")


class NotificationModel(_ApiModel):
    """One stored notification, served WITHOUT raw parameters (R7-1).

    The audience rule (ADR-0005): no capability-based audience exists
    yet (the session gate authenticates only), so ``message`` is ALWAYS the ``Audience.GENERAL``
    rendering — sensitive parameters render as ``[redacted]``. The store
    record's raw ``template`` and ``params`` are deliberately NOT served:
    raw sensitive parameter values must never leave the store through this
    API (pinned by tests; review SPR2-A8-08 R7-1).
    """

    id: int
    severity: Literal["info", "warning", "critical"]
    source: str
    code: str
    state: Literal["active", "acknowledged", "resolved"]
    count: int
    created_at: str
    updated_at: str
    ack_by: Optional[str] = None
    ack_at: Optional[str] = None
    message: str


class NotificationListResponse(_ApiModel):
    """Notification list page (newest-first) with explicit paging fields.

    ``total`` is the exact number of records matching the filters: the store
    contract has no count operation, so the API fetches the filtered set once
    and slices the page (admin-scale by design — dedup coalescing bounds
    per-rule record growth; the cost is documented in ADR-0005/README).
    """

    generated_at: str
    notifications: List[NotificationModel]
    count: int  # items on THIS page
    total: int  # records matching the filters across all pages
    limit: int
    offset: int


class NotificationActionRequest(_ApiModel):
    """Body of the gated ack/resolve POSTs (ADR-0005 actor model).

    Until authentication exists the caller SUPPLIES the actor; the API only
    validates it is a non-empty string (after stripping) and passes it to the
    store, whose ``authorized_actors`` membership check authorizes it — the
    actor is never trusted blindly.
    """

    actor: Optional[str] = None


class NotificationMutationResponse(_ApiModel):
    """Result of a gated ack/resolve: the updated notification. The audience
    rule applies to mutations too — ``message`` is the GENERAL rendering."""

    generated_at: str
    action: Literal["ack", "resolve"]
    notification: NotificationModel


# ---------------------------------------------------------------------------
# Storage — file-to-drive inventory / Storage Explorer (SPR2-A0-06; §7.6/§7.7)
# ---------------------------------------------------------------------------
# Mirrors of storage.inventory (SPR2-A2-03): FileRecord, LocateResult,
# ScanReconciliation, ScanVerdict. The crosscheck test pins the field sets
# against the live dataclasses / to_dict() implementations.


class FileRecordModel(_ApiModel):
    """Mirror of ``storage.inventory.FileRecord.to_dict()`` (§7.6 fields +
    identity evidence)."""

    file_id: Optional[int] = None
    volume_key: str
    fs_uuid_seen_at_scan: str
    path: str
    size_bytes: int
    mtime: str
    content_hash: Optional[str] = None
    category: Literal["media", "backup", "system"]
    owner: str
    last_verified: str
    created_at: Optional[str] = None
    updated_at: Optional[str] = None


class VolumeClaimModel(_ApiModel):
    """Mirror of ``storage.inventory.VolumeClaim.to_dict()`` — one volume
    identity claiming a path (identity_mismatch diagnostics)."""

    volume_key: str
    fs_uuid_seen_at_scan: str


class VolumeInfoModel(_ApiModel):
    """The §7.6 physical-drive display fields, resolved from the volume
    registry by ``volume_key`` (single source of truth — the inventory stores
    no names). Every field is ``null`` when the registry does not know it; an
    unknown volume key serves ``volume: null`` honestly (C5)."""

    volume_key: str
    friendly_name: Optional[str] = None
    mount_point: Optional[str] = None
    fs_uuid: Optional[str] = None
    state: Optional[str] = None


class LocateResultModel(_ApiModel):
    """Mirror of ``storage.inventory.LocateResult.to_dict()`` (§7.6).

    ``kind`` is served VERBATIM — including ``identity_mismatch`` (the
    DEVELOPMENT_PLAN §8 same-path/different-volume detection, ``contenders``
    names every claimant) and ``identity_unknown`` (expectation without an
    fs UUID — refused, never guessed). ``volume`` is the registry-resolved
    display info for the verified ``volume_key`` (``ok``) or for the
    expected key; ``null`` when nothing can be named without guessing.
    """

    kind: Literal["ok", "not_found", "identity_mismatch", "identity_unknown"]
    path: str
    reason: Optional[str] = None
    record: Optional[FileRecordModel] = None
    volume_key: Optional[str] = None
    expected_volume_key: Optional[str] = None
    contenders: List[VolumeClaimModel] = Field(default_factory=list)
    volume: Optional[VolumeInfoModel] = None


class ExplorerSearchResponse(_ApiModel):
    """The file-to-drive answer envelope (§7.6): one locate result +
    generated_at (C8 convention)."""

    generated_at: str
    query_path: str
    result: LocateResultModel


class ExplorerFileListResponse(_ApiModel):
    """All inventory rows for one volume (§7.7 per-volume view), with the
    registry-resolved display fields of that volume. ``volume`` is ``null``
    when the key is unknown to the registry (honest C5 null, never a
    fabricated identity)."""

    generated_at: str
    volume: Optional[VolumeInfoModel] = None
    files: List[FileRecordModel]
    count: int


class ScanVerdictModel(_ApiModel):
    """Mirror of ``storage.inventory.ScanVerdict.to_dict()``."""

    path: str
    kind: Literal["new", "changed", "unchanged", "missing"]
    reason: Optional[str] = None


class ReconciliationReportModel(_ApiModel):
    """Mirror of ``storage.inventory.ScanReconciliation.to_dict()`` — the
    full classification (counts + per-file verdicts + drift) an applied scan
    produced."""

    volume_key: str
    counts: Dict[str, int]
    scan_entry_count: int
    inventory_row_count: int
    hash_compared: int
    hash_unverified: int
    verdicts: List[ScanVerdictModel]
    drift: List[ScanVerdictModel]


class ReconciliationSummaryModel(_ApiModel):
    """The LATEST persisted reconciliation summary (§7.7 reconciliation
    view), read from the inventory's own ``inventory_scan_applied`` audit
    event (storage/README.md §11: persist the report or read the last audit
    event). The verdict list is not persisted — ``drift`` (changed+missing)
    is, capped at the package's ``DRIFT_AUDIT_CAP`` with an explicit
    ``drift_truncated`` flag and the true ``drift_total`` (event-size
    hygiene, never a silent omission)."""

    volume_key: str
    occurred_at: str
    scanned_at: str
    counts: Dict[str, int]
    scan_entry_count: int
    inventory_row_count: int
    hash_compared: int
    hash_unverified: int
    drift: List[ScanVerdictModel]
    drift_truncated: bool
    drift_total: int
    note: str


class ExplorerReconciliationResponse(_ApiModel):
    """The latest reconciliation summary across the inventory.

    ``report`` is ``null`` (honest unknown, C5) when no scan has ever been
    applied; ``source`` names where the summary came from."""

    generated_at: str
    report: Optional[ReconciliationSummaryModel] = None
    source: Optional[str] = None


class ScanEntryModel(_ApiModel):
    """One file observation in a posted scan batch — mirror of the fields
    ``storage.inventory.ScanEntry`` validates."""

    path: str
    size_bytes: int
    mtime: str
    category: Literal["media", "backup", "system"]
    owner: str
    content_hash: Optional[str] = None


class ScanBatchRequest(_ApiModel):
    """Body of the R2-gated ``POST /explorer/scan-ingest`` — one scan listing
    batch for ONE volume (the Pi-gated walker's interface; consumed as DATA,
    never a filesystem walk). ``entries`` may be empty (an empty volume is a
    valid listing that marks every known row ``missing``). ``actor`` is
    OPTIONAL IN THE SCHEMA deliberately (ADR-0005 layering, mirroring
    ``NotificationActionRequest``): the R2 gate must answer BEFORE actor
    validation, so the API validates the actor after the gate (a missing
    actor with the gate off is the uniform 503, never a 400)."""

    volume_key: Optional[str] = None
    fs_uuid_seen_at_scan: Optional[str] = None
    scanned_at: Optional[str] = None
    actor: Optional[str] = None
    note: Optional[str] = None
    entries: List[ScanEntryModel] = Field(default_factory=list)


class ScanIngestResponse(_ApiModel):
    """Result of an accepted scan ingest: the reconciliation report the
    inventory computed and applied (upsert semantics per storage/README.md
    §11 — ``missing`` rows are left in place, never deleted by a scan)."""

    generated_at: str
    ingested: Literal[True] = True
    volume_key: str
    scanned_at: str
    reconciliation: ReconciliationReportModel


# ---------------------------------------------------------------------------
# Health + errors
# ---------------------------------------------------------------------------


class HealthResponse(_ApiModel):
    """Service health: registry dependencies are opened read-only to verify
    configuration; any failure is a structured 503 (fail closed).

    SPR2-A0-07 auth posture (identity/README.md §9.7): ``auth_enabled`` is
    the loud, machine-readable statement of whether the session gate is
    active in this process; ``auth_posture_note`` carries the human-readable
    posture text (the legacy ``AUTH DISABLED`` warning when no session store
    is configured, the ``AUTH ENABLED`` allowlist statement when it is).
    Both have legacy-safe defaults so a pre-gateway consumer's validation of
    today's payload shape is unaffected."""

    service: str
    api_version: str
    status: Literal["ok"]
    read_only: bool = True
    checks: Dict[str, str]
    time: str
    auth_enabled: bool = False
    auth_posture_note: Optional[str] = None


class LoginRequest(_ApiModel):
    """Body of ``POST /api/v1/auth/login`` (SPR2-A0-07; ADR-0006 decision 4,
    Q13: subject+credential body — the RESPONSE carries the session bearer;
    the opaque id and TTL are generated/configured by the wiring process,
    never supplied by the caller and never by the gateway core).

    ``subject``/``credential``/``device_label`` are ANY-typed deliberately:
    the ROUTE owns the shape policy so that every attempt that could reach
    the verifier is bounded — an over-long subject or a malformed/
    over-long device label is refused with a uniform 400 BEFORE verifier
    contact (no credential information, no rate-limit effect), while
    non-string, missing, blank or wrong subject/credential values flow
    through ``LoginService`` as COUNTED ``invalid_credentials`` (the core
    refuses non-string shapes itself; invariant 8: the
    credential stage is never served unthrottled). The pre-check closes the
    password-correctness oracle a post-verifier store refusal would open
    (an UNCOUNTED ``session_create_failed`` would leak "verifier said
    yes"); see ``controlplane/app.py`` and README §auth.
    """

    subject: Optional[Any] = None
    credential: Optional[Any] = None
    device_label: Optional[Any] = None


class LoginResponse(_ApiModel):
    """Session bearer response (ADR-0006 Q13): ``access_token`` is a random
    bearer token (256-bit CSPRNG), returned once and presented as
    ``Authorization: Bearer <token>``. Only its SHA-256 hash is stored as the
    opaque session id (identity/README §8.1); the token itself is never
    stored, logged or audited.
    The credential is NEVER part of this response (boundary, §9.1;
    test-pinned)."""

    generated_at: str
    subject: str
    access_token: str
    token_type: Literal["Bearer"] = "Bearer"
    created_at: str
    expires_at: str
    device_label: Optional[str] = None


class LogoutResponse(_ApiModel):
    """Result of ``POST /api/v1/auth/logout`` (SPR2-A0-07): the CALLER's own
    session (the authenticated bearer reference) is revoked immediately and
    audited by the store (identity/README §8.2). The next request with the
    same bearer denies ``revoked``."""

    generated_at: str
    logged_out: Literal[True] = True
    subject: str
    revoked_at: Optional[str] = None


class ErrorBody(_ApiModel):
    """CONTRACT.md §3 error body (ASSUMPTION adopted)."""

    code: str
    message: str
    details: Dict[str, Any] = Field(default_factory=dict)


class ErrorResponse(_ApiModel):
    """Every error response: ``{"error": {"code", "message", "details"}}`` —
    never a stack trace."""

    error: ErrorBody
