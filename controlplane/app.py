"""FastAPI application factory for the Olympus Mons control plane (SPR2-A0-01).

READ-ONLY API (ADR-0003 §2): GET routes plus one pure-computation POST
(``/api/v1/admission/evaluate``). There is NO mutating endpoint — no eject
execution, no registration/approval, no pruning, no user management — and the
machine-checked ``tests/controlplane/test_route_safety.py`` pins the exact
route inventory. Any future mutating route requires its own brief, an R2/R3
risk classification and an owner gate.

Data access (fail closed):

* The two SQLite registries are opened from env-configured paths —
  ``OLYMPUS_VOLUME_DB`` (volume registry) and ``OLYMPUS_DEPENDENCY_DB``
  (dependency registry, dedicated DB per SPR2-A2-01).
* Missing configuration, missing/uninitialized/unreadable databases and
  foreign schemas produce structured 503-style errors — never stack traces.
* The API only ever calls READ methods of the published packages
  (``list_volumes``, ``find_by_key``, ``allocation_summary``, ``events``,
  ``list_by_volume``, ``EjectCoordinator.scan``/``decide``,
  ``evaluate_admission``, identity model constants). The one constructor-side
  effect is the registries' own documented idempotent schema-recovery on open;
  the API refuses zero-byte (uninitialized) files so it never creates schema.

No CORS middleware is installed (same-origin serving is a later task); no
authentication exists yet (reconciliation Q1: deferred to the Phase 5 gateway
task); no secrets are read or stored.
"""

from __future__ import annotations

import logging
import os
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from fastapi import FastAPI, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from storage.allocation import AllocationSummary, CapacityViolation
from storage.dependencies import (
    DependencyRegistry,
    DependencySchemaError,
    ValidationError as DependencyValidationError,
)
from storage.eject import EjectCoordinator
from storage.registry import (
    IllegalTransition,
    RegistryError,
    SchemaError,
    StorageRegistry,
    UnknownVolume,
    VOLUME_STATES,
)
from storage.registry import ValidationError as VolumeValidationError

from identity.model import (
    CAPABILITY_CELLS,
    CROSS_USER_BACKUP_CAPABILITIES,
    CROSS_USER_GRANT_RULE,
    Domain,
    Role,
    ROLE_CAPABILITIES,
    ROLE_DISPLAY_NAMES,
)
from monitoring import evaluate_admission
from monitoring.decision import Decision
from monitoring.policy import AdmissionPolicyError, DEFAULT_ADMISSION_POLICY
from monitoring.readings import MetricStatus, Reading, Trend
from monitoring.snapshot import (
    ActiveStream,
    BackgroundWorkload,
    ResourceSnapshot,
    SnapshotError,
)
from monitoring.policy import WorkloadClass

from controlplane.models import (
    API_PREFIX,
    API_VERSION,
    SERVICE_NAME,
    SOFTWARE_VERSION,
    AdmissionDecisionModel,
    AdmissionEvaluateRequest,
    AdmissionEvaluateResponse,
    AllocationSummaryModel,
    AlternativeOptionModel,
    AuditResponse,
    CapabilityCellModel,
    DependencyListResponse,
    DependencyRecordModel,
    EjectDecisionModel,
    EjectPreviewResponse,
    EjectReasonModel,
    EjectScanReportModel,
    ErrorResponse,
    HealthResponse,
    IdentityCapabilitiesResponse,
    IdentityRolesResponse,
    ReadingModel,
    ResourceSnapshotModel,
    RoleModel,
    VolumeDetailResponse,
    VolumeListResponse,
    VolumeRecordModel,
    ClassifiedDependencyModel,
    ProbeFailureModel,
    AdmissionReasonModel,
    ActiveStreamModel,
    BackgroundWorkloadModel,
    VolumeRegistryAuditEventModel,
    DependencyRegistryAuditEventModel,
)

logger = logging.getLogger("olympus.controlplane")

ENV_VOLUME_DB = "OLYMPUS_VOLUME_DB"
ENV_DEPENDENCY_DB = "OLYMPUS_DEPENDENCY_DB"

#: The actor string recorded by read-only flows that accept one (none of the
#: API's calls audit anything; kept for explicitness in the coordinator API).
READ_ONLY_ACTOR = "control-plane-api (read-only)"

EJECT_PREVIEW_NOTE = (
    "Read-only PREVIEW: dependency scan + fail-closed classification WITHOUT "
    "state change (no eject request, no audit write, no OS probe is run — "
    "probes_run is always false). The real eject flow — request_eject, "
    "probe-backed scan, authorize, and the host unmount steps — is a later, "
    "owner-gated task (R3 remains human-only)."
)

POLICY_NOTE = (
    "Evaluated with monitoring.policy.DEFAULT_ADMISSION_POLICY (the §9.4 "
    "conservative profile; requires_benchmark_evidence=true locks the stream "
    "caps to 2 Direct Play / 0 transcode / 2 total). No policy store exists "
    "yet; measured §9.5 evidence replaces these defaults in a later task."
)

DEFAULT_AUDIT_LIMIT = 50
MAX_AUDIT_LIMIT = 500

# ---------------------------------------------------------------------------
# Settings
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ControlPlaneSettings:
    """Runtime configuration. Explicit arguments (tests) override the env."""

    volume_db: Optional[str]
    dependency_db: Optional[str]

    @classmethod
    def load(
        cls,
        volume_db: Optional[str] = None,
        dependency_db: Optional[str] = None,
    ) -> "ControlPlaneSettings":
        return cls(
            volume_db=volume_db if volume_db is not None else os.environ.get(ENV_VOLUME_DB),
            dependency_db=(
                dependency_db
                if dependency_db is not None
                else os.environ.get(ENV_DEPENDENCY_DB)
            ),
        )


# ---------------------------------------------------------------------------
# Structured errors (CONTRACT.md §3 envelope; adopted as the API's model)
# ---------------------------------------------------------------------------


class ApiError(Exception):
    """A structured, fail-closed API error — never a stack trace."""

    def __init__(
        self,
        status_code: int,
        code: str,
        message: str,
        details: Optional[Dict[str, object]] = None,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message
        self.details = details or {}


def _error_payload(
    code: str, message: str, details: Optional[Dict[str, object]] = None
) -> Dict[str, object]:
    return {"error": {"code": code, "message": message, "details": details or {}}}


def _now_iso() -> str:
    """ISO-8601 UTC stamp, same format the registries use."""
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


#: HTTP status → CONTRACT.md §3 transport code (the vocabulary has no
#: method_not_allowed/unsupported-media-type codes; those map to bad_request
#: with an explicit message — reconciliation note in controlplane/README.md).
_HTTP_CODE_MAP: Dict[int, Tuple[str, Optional[str]]] = {
    400: ("bad_request", None),
    401: ("unauthorized", None),
    403: ("forbidden", None),
    404: ("not_found", None),
    405: ("bad_request", "method not allowed: this API is read-only"),
    406: ("bad_request", None),
    413: ("bad_request", None),
    414: ("bad_request", None),
    415: ("bad_request", None),
    422: ("bad_request", None),
    431: ("bad_request", None),
    500: ("internal", None),
    503: ("unavailable", None),
}


def _install_error_handlers(app: FastAPI) -> None:
    """Map every failure onto the CONTRACT.md §3 envelope, fail closed."""

    def respond(status: int, code: str, message: str, details=None) -> JSONResponse:
        return JSONResponse(
            status_code=status,
            content=_error_payload(code, message, details),
        )

    @app.exception_handler(ApiError)
    async def handle_api_error(request: Request, exc: ApiError) -> JSONResponse:
        return respond(exc.status_code, exc.code, exc.message, exc.details)

    @app.exception_handler(SchemaError)
    @app.exception_handler(DependencySchemaError)
    async def handle_schema_error(request: Request, exc: Exception) -> JSONResponse:
        # Refused opens (foreign tables/shapes/versions, unreadable files):
        # the documented contract is SchemaError with zero writes.
        return respond(503, "schema_error", str(exc))

    @app.exception_handler(UnknownVolume)
    async def handle_unknown_volume(request: Request, exc: UnknownVolume) -> JSONResponse:
        return respond(404, "unknown_volume", str(exc))

    @app.exception_handler(VolumeValidationError)
    @app.exception_handler(DependencyValidationError)
    async def handle_validation_error(request: Request, exc: Exception) -> JSONResponse:
        return respond(400, "validation_error", str(exc))

    @app.exception_handler(CapacityViolation)
    async def handle_capacity_violation(request: Request, exc: CapacityViolation) -> JSONResponse:
        # Only reachable from persisted data written outside the registry API
        # (findings F1/F6); surfaced loudly, never hidden.
        return respond(409, "capacity_violation", str(exc))

    @app.exception_handler(IllegalTransition)
    async def handle_illegal_transition(request: Request, exc: IllegalTransition) -> JSONResponse:
        return respond(409, "illegal_transition", str(exc))

    @app.exception_handler(SnapshotError)
    async def handle_snapshot_error(request: Request, exc: SnapshotError) -> JSONResponse:
        return respond(422, "snapshot_error", str(exc))

    @app.exception_handler(AdmissionPolicyError)
    async def handle_policy_error(request: Request, exc: AdmissionPolicyError) -> JSONResponse:
        return respond(422, "admission_policy_error", str(exc))

    @app.exception_handler(RegistryError)
    async def handle_registry_error(request: Request, exc: RegistryError) -> JSONResponse:
        # A registry failure outside the documented subclasses: fail closed.
        return respond(500, "internal", f"registry error: {exc}")

    @app.exception_handler(RequestValidationError)
    async def handle_request_validation(request: Request, exc: RequestValidationError) -> JSONResponse:
        details = [
            {"loc": [str(part) for part in err.get("loc", [])],
             "msg": err.get("msg", ""),
             "type": err.get("type", "")}
            for err in exc.errors()
        ]
        return respond(400, "bad_request", "request does not match the API contract", details)

    @app.exception_handler(StarletteHTTPException)
    async def handle_http_exception(request: Request, exc: StarletteHTTPException) -> JSONResponse:
        code, override = _HTTP_CODE_MAP.get(exc.status_code, ("internal", None))
        message = override or str(exc.detail)
        return respond(exc.status_code, code, message)

    @app.exception_handler(Exception)
    async def handle_unexpected(request: Request, exc: Exception) -> JSONResponse:
        logger.exception("unhandled error (returned as internal, no stack trace)")
        return respond(500, "internal", "internal server error")


# ---------------------------------------------------------------------------
# Fail-closed registry access (read-only)
# ---------------------------------------------------------------------------


def _fail_unavailable(message: str, code: str = "unavailable") -> ApiError:
    return ApiError(503, code, message)


def _open_sqlite_db(kind: str, path: Optional[str], env_var: str) -> Path:
    """Shared fail-closed checks BEFORE the registry constructor runs, so the
    read-only service never creates or initializes a database itself."""
    if not path:
        raise _fail_unavailable(f"{kind} database is not configured (set {env_var})")
    db_path = Path(path)
    if not db_path.is_file():
        raise _fail_unavailable(f"{kind} database not found at configured path: {path}")
    if db_path.stat().st_size == 0:
        raise _fail_unavailable(
            f"{kind} database file is empty (uninitialized): {path} — the read-only "
            "API never creates or initializes a database"
        )
    return db_path


def _open_volume_registry(settings: ControlPlaneSettings) -> StorageRegistry:
    db_path = _open_sqlite_db("Volume registry", settings.volume_db, ENV_VOLUME_DB)
    try:
        return StorageRegistry(str(db_path))
    except sqlite3.Error as exc:
        raise _fail_unavailable(
            f"volume registry database cannot be opened: {exc}"
        ) from exc
    except SchemaError as exc:  # pragma: no cover — also handled by the handler
        raise ApiError(503, "schema_error", str(exc)) from exc


def _open_dependency_registry(settings: ControlPlaneSettings) -> DependencyRegistry:
    db_path = _open_sqlite_db("Dependency registry", settings.dependency_db, ENV_DEPENDENCY_DB)
    try:
        return DependencyRegistry(str(db_path))
    except sqlite3.Error as exc:
        raise _fail_unavailable(
            f"dependency registry database cannot be opened: {exc}"
        ) from exc
    except DependencySchemaError as exc:  # pragma: no cover — also handled by the handler
        raise ApiError(503, "schema_error", str(exc)) from exc


def _require_volume(registry: StorageRegistry, volume_key: str):
    """Resolve a volume or raise the documented 404 (unknown_volume)."""
    record = registry.find_by_key(volume_key)
    if record is None:
        raise ApiError(
            404,
            "unknown_volume",
            f"no volume with key {volume_key!r} in the volume registry",
        )
    return record


# ---------------------------------------------------------------------------
# Serializers (package objects → pydantic mirrors)
# ---------------------------------------------------------------------------


def _model_kwargs(obj, model_cls) -> dict:
    """Map a published frozen dataclass onto its mirror by field name (the
    crosscheck test proves the field sets are identical)."""
    return {name: getattr(obj, name) for name in model_cls.model_fields}


def volume_model(record) -> VolumeRecordModel:
    return VolumeRecordModel(**_model_kwargs(record, VolumeRecordModel))


def allocation_model(summary: AllocationSummary) -> AllocationSummaryModel:
    return AllocationSummaryModel(**_model_kwargs(summary, AllocationSummaryModel))


def dependency_model(record) -> DependencyRecordModel:
    return DependencyRecordModel(**record.to_dict())


def scan_report_model(report) -> EjectScanReportModel:
    findings = [
        ClassifiedDependencyModel(
            classification=f.classification.value,
            dependency=dependency_model(f.dependency),
            resolution_action=f.resolution_action,
            detail=f.detail,
        )
        for f in report.findings
    ]
    failures = [
        ProbeFailureModel(probe=p.probe, detail=p.detail) for p in report.probe_failures
    ]
    return EjectScanReportModel(
        volume_key=report.volume_key,
        mount_point=report.mount_point,
        findings=findings,
        probe_failures=failures,
    )


def decision_model(decision: Decision) -> EjectDecisionModel:
    return EjectDecisionModel(
        authorized=decision.authorized,
        volume_key=decision.volume_key,
        state=decision.state,
        reasons=[EjectReasonModel(**r.to_dict()) for r in decision.reasons],
        warnings=[EjectReasonModel(**w.to_dict()) for w in decision.warnings],
    )


def reading_model(model: ReadingModel) -> Reading:
    """API mirror → monitoring ``Reading`` (the engine re-validates ranges)."""
    if model.status == MetricStatus.UNKNOWN.value:
        if model.value is not None:
            raise ApiError(
                422,
                "snapshot_error",
                "an unknown reading must not carry a value (monitoring contract)",
            )
        return Reading.unknown()
    if model.value is None:
        raise ApiError(
            422,
            "snapshot_error",
            f"a reading with status {model.status!r} requires a value",
        )
    return Reading(status=MetricStatus(model.status), value=model.value)


def snapshot_to_engine(model: ResourceSnapshotModel) -> ResourceSnapshot:
    """API mirror → monitoring ``ResourceSnapshot``. Semantic violations of
    the monitoring contract surface as structured 422 snapshot_error."""
    try:
        streams = [
            ActiveStream(
                bitrate_kbps=s.bitrate_kbps,
                is_direct_play=s.is_direct_play,
                label=s.label,
            )
            for s in model.active_streams
        ]
        workloads = [
            BackgroundWorkload(kind=WorkloadClass(w.kind), label=w.label)
            for w in model.background_workloads
        ]
        return ResourceSnapshot(
            cpu_percent=reading_model(model.cpu_percent),
            cpu_load_trend=Trend(model.cpu_load_trend),
            memory_percent=reading_model(model.memory_percent),
            temperature_c=reading_model(model.temperature_c),
            thermal_throttling=reading_model(model.thermal_throttling),
            network_available_kbps=reading_model(model.network_available_kbps),
            disk_read_latency_ms=reading_model(model.disk_read_latency_ms),
            disk_queue_depth=reading_model(model.disk_queue_depth),
            active_streams=streams,
            requested_bitrate_kbps=model.requested_bitrate_kbps,
            requires_transcode=model.requires_transcode,
            direct_play_possible=model.direct_play_possible,
            lower_bitrate_available=model.lower_bitrate_available,
            media_is_4k=model.media_is_4k,
            background_workloads=workloads,
            backup_throttling_permitted=model.backup_throttling_permitted,
            pressure_sustained=model.pressure_sustained,
        )
    except (SnapshotError, ValueError) as exc:
        raise ApiError(422, "snapshot_error", str(exc)) from exc


def admission_decision_model(decision: Decision) -> AdmissionDecisionModel:
    alternative = None
    if decision.alternative is not None:
        alternative = AlternativeOptionModel(
            kind=decision.alternative.kind.value,
            detail=decision.alternative.detail,
            max_bitrate_kbps=decision.alternative.max_bitrate_kbps,
        )
    return AdmissionDecisionModel(
        outcome=decision.outcome.value,
        reasons=[
            AdmissionReasonModel(code=r.code, detail=r.detail, subject=r.subject)
            for r in decision.reasons
        ],
        recommended_actions=[a.value for a in decision.recommended_actions],
        alternative=alternative,
        retry_advisable=decision.retry_advisable,
    )


# ---------------------------------------------------------------------------
# Application factory
# ---------------------------------------------------------------------------

DESCRIPTION = (
    "Olympus Mons control-plane HTTP API — READ-ONLY (ADR-0003): GET routes "
    "plus one pure-computation POST (/api/v1/admission/evaluate). No mutating "
    "endpoint exists; the route inventory is machine-checked "
    "(tests/controlplane/test_route_safety.py). Consumes the published module "
    "contracts: storage registry + dependencies + eject preview, monitoring "
    "admission evaluation, identity roles/capabilities, and the audit trails "
    "of both registries. Reconciles admin-ui/api/CONTRACT.md (Q1–Q13) — see "
    "controlplane/README.md."
)


def create_app(
    volume_db: Optional[str] = None,
    dependency_db: Optional[str] = None,
) -> FastAPI:
    """Build the read-only control-plane app.

    ``volume_db``/``dependency_db`` override the environment for tests;
    production configures ``OLYMPUS_VOLUME_DB`` / ``OLYMPUS_DEPENDENCY_DB``.
    """
    settings = ControlPlaneSettings.load(volume_db=volume_db, dependency_db=dependency_db)
    app = FastAPI(
        title="Olympus Mons Control Plane API",
        version=SOFTWARE_VERSION,
        description=DESCRIPTION,
        # Machine-readable OpenAPI schema only (ADR-0003: the UI client is
        # generated/validated against it). Interactive docs routes are
        # disabled to keep the route inventory minimal — the route-safety
        # test pins the exact set.
        docs_url=None,
        redoc_url=None,
        openapi_url="/openapi.json",
    )
    _install_error_handlers(app)

    # -------------------------------------------------------------- health

    @app.get(API_PREFIX + "/health", response_model=HealthResponse, tags=["health"])
    def health() -> HealthResponse:
        checks: Dict[str, str] = {}
        for name, opener in (
            ("volume_registry", _open_volume_registry),
            ("dependency_registry", _open_dependency_registry),
        ):
            try:
                opener(settings)
                checks[name] = "ok"
            except ApiError as exc:
                checks[name] = f"unavailable ({exc.code})"
        failed = [name for name, status in checks.items() if status != "ok"]
        if failed:
            raise ApiError(
                503,
                "unavailable",
                f"registry dependencies unavailable: {', '.join(failed)}",
                details={"checks": checks},
            )
        return HealthResponse(
            service=SERVICE_NAME,
            api_version=API_VERSION,
            status="ok",
            read_only=True,
            checks=checks,
            time=_now_iso(),
        )

    # ------------------------------------------------------------- volumes

    @app.get(API_PREFIX + "/volumes", response_model=VolumeListResponse, tags=["storage"])
    def list_volumes(
        state: Optional[str] = Query(default=None, description="filter by registry state"),
    ) -> VolumeListResponse:
        if state is not None and state not in VOLUME_STATES:
            raise ApiError(
                400,
                "validation_error",
                f"unknown volume state {state!r}; expected one of {list(VOLUME_STATES)}",
            )
        registry = _open_volume_registry(settings)
        records = registry.list_volumes(state)
        return VolumeListResponse(
            volumes=[volume_model(record) for record in records],
            generated_at=_now_iso(),
            count=len(records),
        )

    @app.get(
        API_PREFIX + "/volumes/{volume_key}",
        response_model=VolumeDetailResponse,
        tags=["storage"],
    )
    def volume_detail(volume_key: str) -> VolumeDetailResponse:
        registry = _open_volume_registry(settings)
        record = _require_volume(registry, volume_key)
        allocation: Optional[AllocationSummaryModel] = None
        if record.capacity_bytes is not None:
            try:
                allocation = allocation_model(registry.allocation_summary(volume_key))
            except CapacityViolation as exc:
                # Persisted invariant violation (data written outside the
                # registry API): surfaced loudly per storage/README.md §4.
                raise ApiError(409, "capacity_violation", str(exc)) from exc
        return VolumeDetailResponse(
            volume=volume_model(record),
            allocation=allocation,
            thresholds=None,
            guard=None,
        )

    @app.get(
        API_PREFIX + "/volumes/{volume_key}/dependencies",
        response_model=DependencyListResponse,
        tags=["storage"],
    )
    def volume_dependencies(volume_key: str) -> DependencyListResponse:
        volume_registry = _open_volume_registry(settings)
        # Cross-reference integrity at the boundary (mirrors EjectCoordinator):
        # a dependency list for an unknown volume key is refused.
        _require_volume(volume_registry, volume_key)
        dependencies = _open_dependency_registry(settings)
        records = dependencies.list_by_volume(volume_key, include_resolved=True)
        return DependencyListResponse(
            volume_key=volume_key,
            dependencies=[dependency_model(record) for record in records],
            count=len(records),
            generated_at=_now_iso(),
        )

    @app.get(
        API_PREFIX + "/volumes/{volume_key}/eject-preview",
        response_model=EjectPreviewResponse,
        tags=["storage"],
    )
    def eject_preview(volume_key: str) -> EjectPreviewResponse:
        volume_registry = _open_volume_registry(settings)
        record = _require_volume(volume_registry, volume_key)
        dependencies = _open_dependency_registry(settings)
        # scan + decide are READ-ONLY (no registry write, no audit event, no
        # OS command — the coordinator runs with zero probes here).
        coordinator = EjectCoordinator(volume_registry, dependencies, probes=())
        scan = coordinator.scan(volume_key, actor=READ_ONLY_ACTOR)
        decision = coordinator.decide(volume_key, scan)
        return EjectPreviewResponse(
            generated_at=_now_iso(),
            volume_key=volume_key,
            state=record.state,
            preview_only=True,
            probes_run=False,
            note=EJECT_PREVIEW_NOTE,
            scan=scan_report_model(scan),
            decision=decision_model(decision),
        )

    # --------------------------------------------------------------- audit

    @app.get(API_PREFIX + "/audit", response_model=AuditResponse, tags=["audit"])
    def audit(
        volume_key: Optional[str] = Query(default=None, description="filter by volume"),
        category: Optional[str] = Query(default=None, description="filter by category"),
        limit: int = Query(
            default=DEFAULT_AUDIT_LIMIT, ge=1, le=MAX_AUDIT_LIMIT,
            description="maximum events returned (merged across registries)",
        ),
    ) -> AuditResponse:
        volume_registry = _open_volume_registry(settings)
        dependencies = _open_dependency_registry(settings)
        volume_id: Optional[int] = None
        if volume_key is not None:
            record = _require_volume(volume_registry, volume_key)
            volume_id = record.id
        volume_events = volume_registry.events(
            volume_id=volume_id, category=category, limit=limit
        )
        dependency_events = dependencies.events(
            volume_key=volume_key, category=category, limit=limit
        )
        merged: List[dict] = [
            {**event, "source": "volume_registry"} for event in volume_events
        ] + [
            {**event, "source": "dependency_registry"} for event in dependency_events
        ]
        # Both registries stamp ISO-8601 UTC at second precision, so
        # lexicographic order is chronological; stable sort keeps each
        # source's newest-first order inside equal timestamps.
        merged.sort(key=lambda event: event["occurred_at"], reverse=True)
        truncated = len(merged) > limit
        merged = merged[:limit]
        events = [
            (
                VolumeRegistryAuditEventModel(**event)
                if event["source"] == "volume_registry"
                else DependencyRegistryAuditEventModel(**event)
            )
            for event in merged
        ]
        return AuditResponse(
            generated_at=_now_iso(),
            count=len(events),
            limit=limit,
            truncated=truncated,
            events=events,
        )

    # ----------------------------------------------------------- admission

    @app.post(
        API_PREFIX + "/admission/evaluate",
        response_model=AdmissionEvaluateResponse,
        tags=["admission"],
    )
    def admission_evaluate(request_body: AdmissionEvaluateRequest) -> AdmissionEvaluateResponse:
        """Pure §9.1 admission evaluation — computation only, no state."""
        snapshot = snapshot_to_engine(request_body.snapshot)
        decision = evaluate_admission(snapshot, DEFAULT_ADMISSION_POLICY)
        return AdmissionEvaluateResponse(
            generated_at=_now_iso(),
            decision=admission_decision_model(decision),
            snapshot=request_body.snapshot,
            policy_profile="default_conservative_9_4",
            policy_note=POLICY_NOTE,
        )

    # ------------------------------------------------------------ identity

    @app.get(API_PREFIX + "/identity/roles", response_model=IdentityRolesResponse, tags=["identity"])
    def identity_roles() -> IdentityRolesResponse:
        roles = []
        for role in Role:
            media = ROLE_CAPABILITIES[Domain.MEDIA][role]
            backup = ROLE_CAPABILITIES[Domain.BACKUP][role]
            roles.append(
                RoleModel(
                    role_id=role.value,
                    display_name=ROLE_DISPLAY_NAMES[role],
                    media_capabilities=sorted(media),
                    backup_capabilities=sorted(backup),
                )
            )
        return IdentityRolesResponse(
            generated_at=_now_iso(),
            roles=roles,
            cross_user_grant_capabilities=sorted(CROSS_USER_BACKUP_CAPABILITIES),
            grant_rule=CROSS_USER_GRANT_RULE,
        )

    @app.get(
        API_PREFIX + "/identity/capabilities",
        response_model=IdentityCapabilitiesResponse,
        tags=["identity"],
    )
    def identity_capabilities() -> IdentityCapabilitiesResponse:
        from identity.model import (
            BACKUP_CAPABILITIES,
            MEDIA_CAPABILITIES,
        )

        cells = [
            CapabilityCellModel(
                domain=cell.domain.value,
                row=cell.row,
                column=cell.column,
                cell=cell.cell,
                capability=cell.capability,
                granted_roles=sorted(role.value for role in cell.granted_roles),
                requires_explicit_grant=cell.requires_explicit_grant,
                note=cell.note,
            )
            for cell in CAPABILITY_CELLS
        ]
        return IdentityCapabilitiesResponse(
            generated_at=_now_iso(),
            media_capabilities=sorted(MEDIA_CAPABILITIES),
            backup_capabilities=sorted(BACKUP_CAPABILITIES),
            cross_user_grant_capabilities=sorted(CROSS_USER_BACKUP_CAPABILITIES),
            cells=cells,
        )

    return app
