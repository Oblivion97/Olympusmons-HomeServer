"""FastAPI application factory for the Olympus Mons control plane (SPR2-A0-01,
extended by SPR2-A0-05).

GET routes plus two POST groups (ADR-0003 §2, ADR-0005):

* ``/api/v1/admission/evaluate`` — pure computation, no state.
* ``/api/v1/notifications/{id}/ack`` and ``/resolve`` — R2-FOR-RUNTIME
  mutations, fail-closed by default: they exist but return 503
  ``mutations_disabled`` unless ``OLYMPUS_NOTIFICATION_MUTATIONS_ENABLED``
  is set to exactly ``1``, and deployment enablement additionally requires
  authentication to exist (ADR-0005 proposal). The machine-checked
  ``tests/controlplane/test_route_safety.py`` pins the exact route
  inventory INCLUDING this gating.

Data access (fail closed):

* The SQLite registries are opened from env-configured paths —
  ``OLYMPUS_VOLUME_DB`` (volume registry), ``OLYMPUS_DEPENDENCY_DB``
  (dependency registry) and ``OLYMPUS_NOTIFICATION_DB`` (notification
  store, dedicated DB per monitoring/README.md §12).
* Missing configuration, missing/uninitialized/unreadable databases and
  foreign schemas produce structured 503-style errors — never stack traces.
* The API only ever calls the packages' published methods. The
  constructor-side effect is the packages' own documented idempotent
  schema-recovery on open; the API refuses zero-byte (uninitialized) files
  so it never creates or initializes a database.

Audience rule (ADR-0005, review SPR2-A8-08 R7-1): without authentication
every caller is unauthenticated, so EVERY notification-bearing response
serves the ``Audience.GENERAL`` rendering — sensitive parameters render as
``[redacted]`` and raw parameter values never leave the store.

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
from monitoring.alerts import (
    AlertSeverity,
    Audience,
    NotificationNotFound,
    NotificationPermissionError,
    NotificationSchemaError,
    NotificationState,
    NotificationStateError,
    NotificationStore,
    NotificationStoreError,
)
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
    NOTIFICATION_STATES,
    NOTIFICATION_SEVERITIES,
    NotificationActionRequest,
    NotificationListResponse,
    NotificationModel,
    NotificationMutationResponse,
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
ENV_NOTIFICATION_DB = "OLYMPUS_NOTIFICATION_DB"
ENV_NOTIFICATION_MUTATIONS_ENABLED = "OLYMPUS_NOTIFICATION_MUTATIONS_ENABLED"
ENV_NOTIFICATION_ACTORS = "OLYMPUS_NOTIFICATION_ACTORS"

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

DEFAULT_NOTIFICATION_LIMIT = 50
MAX_NOTIFICATION_LIMIT = 500

#: R2-FOR-RUNTIME (ADR-0005): the ack/resolve endpoints are the API's first
#: mutating surface. They fail CLOSED: disabled unless the environment enables
#: them EXPLICITLY, and — per the ADR-0005 proposal — deployment enablement
#: additionally requires authentication to exist. The gate is checked BEFORE
#: any store interaction, so a disabled deployment never even opens the store
#: for a mutation.
MUTATIONS_DISABLED_NOTE = (
    "Notification mutations (ack/resolve) are disabled by default (ADR-0005, "
    "R2-for-runtime): set OLYMPUS_NOTIFICATION_MUTATIONS_ENABLED to exactly 1 "
    "to enable them in this process, and note that deployment enablement "
    "additionally requires authentication to exist (the Phase 5 gateway "
    "task). No notification state was changed."
)

# ---------------------------------------------------------------------------
# Settings
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ControlPlaneSettings:
    """Runtime configuration. Explicit arguments (tests) override the env.

    ``notification_mutations_enabled`` is parsed FAIL-CLOSED: only the exact
    string ``"1"`` enables the mutations (unset, ``"true"``, ``"yes"``,
    ``"0"``, ``"1 "`` — anything else — keeps them disabled).
    ``notification_actors`` is ``None`` (store default ``("admin",)``) or an
    explicit non-empty tuple parsed from ``OLYMPUS_NOTIFICATION_ACTORS``;
    an env value that parses to no actors stays ``()`` and is refused at
    store-open time (503, fail closed) rather than silently widened.
    """

    volume_db: Optional[str]
    dependency_db: Optional[str]
    notification_db: Optional[str]
    notification_mutations_enabled: bool = False
    notification_actors: Optional[Tuple[str, ...]] = None

    @classmethod
    def load(
        cls,
        volume_db: Optional[str] = None,
        dependency_db: Optional[str] = None,
        notification_db: Optional[str] = None,
        notification_mutations_enabled: Optional[bool] = None,
        notification_actors: Optional[Tuple[str, ...]] = None,
    ) -> "ControlPlaneSettings":
        if notification_mutations_enabled is None:
            notification_mutations_enabled = (
                os.environ.get(ENV_NOTIFICATION_MUTATIONS_ENABLED) == "1"
            )
        parsed_actors = notification_actors
        if parsed_actors is None:
            raw_actors = os.environ.get(ENV_NOTIFICATION_ACTORS)
            if raw_actors is not None:
                parsed_actors = tuple(
                    actor.strip() for actor in raw_actors.split(",") if actor.strip()
                )
        return cls(
            volume_db=volume_db if volume_db is not None else os.environ.get(ENV_VOLUME_DB),
            dependency_db=(
                dependency_db
                if dependency_db is not None
                else os.environ.get(ENV_DEPENDENCY_DB)
            ),
            notification_db=(
                notification_db
                if notification_db is not None
                else os.environ.get(ENV_NOTIFICATION_DB)
            ),
            notification_mutations_enabled=notification_mutations_enabled,
            notification_actors=parsed_actors,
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
    405: ("bad_request", "method not allowed on this route"),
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
    @app.exception_handler(NotificationSchemaError)
    async def handle_schema_error(request: Request, exc: Exception) -> JSONResponse:
        # Refused opens (foreign tables/shapes/versions, unreadable files):
        # the documented contract is a zero-write SchemaError refusal.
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

    @app.exception_handler(NotificationNotFound)
    async def handle_notification_not_found(
        request: Request, exc: NotificationNotFound
    ) -> JSONResponse:
        return respond(404, "unknown_notification", str(exc))

    @app.exception_handler(NotificationPermissionError)
    async def handle_notification_permission(
        request: Request, exc: NotificationPermissionError
    ) -> JSONResponse:
        # The store refused the caller-supplied actor (not in
        # authorized_actors). Until authentication exists (ADR-0005) the
        # body's actor is a claim, not a proof — the refusal is the
        # fail-closed answer, and the store recorded the refusal audit event.
        return respond(403, "forbidden", str(exc))

    @app.exception_handler(NotificationStateError)
    async def handle_notification_state(
        request: Request, exc: NotificationStateError
    ) -> JSONResponse:
        return respond(409, "illegal_transition", str(exc))

    @app.exception_handler(NotificationStoreError)
    async def handle_notification_store_error(
        request: Request, exc: NotificationStoreError
    ) -> JSONResponse:
        # Base catch-all for unexpected notification-store failures —
        # persisted corruption is surfaced loudly (F-1 style), never hidden
        # and never a stack trace.
        return respond(500, "internal", f"notification store error: {exc}")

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


def _open_notification_store(settings: ControlPlaneSettings) -> NotificationStore:
    """Open the notification store with the same fail-closed posture as the
    registries: never configured-implicitly, never initialized by the API."""
    db_path = _open_sqlite_db("Notification store", settings.notification_db, ENV_NOTIFICATION_DB)
    actors = settings.notification_actors
    if actors is not None and not actors:
        raise _fail_unavailable(
            f"notification store actor configuration is empty "
            f"({ENV_NOTIFICATION_ACTORS} is set but names no actor)"
        )
    try:
        if actors is None:
            return NotificationStore(str(db_path))
        return NotificationStore(str(db_path), authorized_actors=actors)
    except sqlite3.Error as exc:
        raise _fail_unavailable(
            f"notification store database cannot be opened: {exc}"
        ) from exc
    except NotificationSchemaError as exc:  # pragma: no cover — also handled by the handler
        raise ApiError(503, "schema_error", str(exc)) from exc


def _require_mutations_enabled(settings: ControlPlaneSettings) -> None:
    """R2-FOR-RUNTIME gate (ADR-0005): mutations are fail-closed by default.

    Checked BEFORE any store interaction — a disabled deployment never even
    opens the notification store for a mutation.
    """
    if not settings.notification_mutations_enabled:
        raise ApiError(503, "mutations_disabled", MUTATIONS_DISABLED_NOTE)


def _validated_actor(raw: object) -> str:
    """Validate the request-body actor (ADR-0005 actor model): required,
    non-empty after stripping; the stripped value is what the store sees
    (clean audit attribution). Membership is the STORE's decision, not ours.
    """
    if not isinstance(raw, str) or not raw.strip():
        raise ApiError(
            400,
            "validation_error",
            "actor is required for notification mutations: a non-empty actor "
            "name in the request body (until authentication exists it is "
            "validated, never trusted blindly — ADR-0005)",
        )
    return raw.strip()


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


def notification_model(record) -> NotificationModel:
    """Store record → API mirror WITHOUT raw parameters (R7-1, ADR-0005).

    ``message`` is ALWAYS rendered for ``Audience.GENERAL``: without
    authentication every caller is unauthenticated, so sensitive parameters
    are replaced by the package's redaction placeholder. The raw
    ``template``/``params`` are deliberately not mirrored — nothing raw
    leaves the store through this API.
    """
    return NotificationModel(
        id=record.id,
        severity=record.severity.value,
        source=record.source,
        code=record.code,
        state=record.state.value,
        count=record.count,
        created_at=record.created_at,
        updated_at=record.updated_at,
        ack_by=record.ack_by,
        ack_at=record.ack_at,
        message=record.render(Audience.GENERAL),
    )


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
    "Olympus Mons control-plane HTTP API — ADR-0003 read surfaces plus the "
    "SPR2-A0-05 notification surfaces (ADR-0005): GET routes, the pure-"
    "computation admission POST, and the R2-for-runtime notification ack/"
    "resolve mutations which fail CLOSED by default (503 mutations_disabled "
    "unless OLYMPUS_NOTIFICATION_MUTATIONS_ENABLED is exactly 1; deployment "
    "enablement additionally requires authentication to exist). Every "
    "notification-bearing response serves the Audience.GENERAL rendering — "
    "raw sensitive parameters never leave the store. The route inventory is "
    "machine-checked (tests/controlplane/test_route_safety.py). Consumes the "
    "published module contracts: storage registry + dependencies + eject "
    "preview, monitoring admission evaluation + notification store, identity "
    "roles/capabilities, and the audit trails of the registries. Reconciles "
    "admin-ui/api/CONTRACT.md — see controlplane/README.md."
)


def create_app(
    volume_db: Optional[str] = None,
    dependency_db: Optional[str] = None,
    notification_db: Optional[str] = None,
    notification_mutations_enabled: Optional[bool] = None,
    notification_actors: Optional[Tuple[str, ...]] = None,
) -> FastAPI:
    """Build the control-plane app.

    ``volume_db``/``dependency_db``/``notification_db`` override the
    environment for tests; production configures ``OLYMPUS_VOLUME_DB`` /
    ``OLYMPUS_DEPENDENCY_DB`` / ``OLYMPUS_NOTIFICATION_DB``.
    ``notification_mutations_enabled``/``notification_actors`` likewise
    override ``OLYMPUS_NOTIFICATION_MUTATIONS_ENABLED`` (only the exact
    string ``1`` enables it) and ``OLYMPUS_NOTIFICATION_ACTORS``.
    """
    settings = ControlPlaneSettings.load(
        volume_db=volume_db,
        dependency_db=dependency_db,
        notification_db=notification_db,
        notification_mutations_enabled=notification_mutations_enabled,
        notification_actors=notification_actors,
    )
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
        checks_to_run = [
            ("volume_registry", _open_volume_registry),
            ("dependency_registry", _open_dependency_registry),
        ]
        # The notification store is a THIRD dependency (SPR2-A0-05) — checked
        # only when it is configured; unconfigured surfaces 503 `unavailable`
        # on the notification endpoints themselves (fail closed).
        if settings.notification_db is not None:
            checks_to_run.append(("notification_store", _open_notification_store))
        for name, opener in checks_to_run:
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
            read_only=not settings.notification_mutations_enabled,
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

    # -------------------------------------------------------- notifications
    # SPR2-A0-05 (ADR-0005): list is read-only; ack/resolve are R2-FOR-RUNTIME
    # and fail CLOSED by default. Every response serves Audience.GENERAL.

    @app.get(
        API_PREFIX + "/notifications",
        response_model=NotificationListResponse,
        tags=["notifications"],
    )
    def list_notifications(
        severity: Optional[str] = Query(default=None, description="filter by severity"),
        source: Optional[str] = Query(default=None, description="filter by source (equality)"),
        state: Optional[str] = Query(default=None, description="filter by lifecycle state"),
        limit: int = Query(
            default=DEFAULT_NOTIFICATION_LIMIT,
            ge=1,
            le=MAX_NOTIFICATION_LIMIT,
            description="maximum items returned per page",
        ),
        offset: int = Query(default=0, ge=0, description="number of items to skip"),
    ) -> NotificationListResponse:
        """List notifications (read-only, newest-first) with explicit paging.

        EVERY item is rendered for ``Audience.GENERAL`` (ADR-0005 audience
        rule): sensitive parameters render as ``[redacted]`` and raw
        ``template``/``params`` are never served. Filters mirror the store
        contract (severity/source/state equality); ``total`` is the exact
        count of matching records (the store has no count operation, so the
        API fetches the filtered set once and slices the page).
        """
        if severity is not None and severity not in NOTIFICATION_SEVERITIES:
            raise ApiError(
                400,
                "validation_error",
                f"unknown notification severity {severity!r}; expected one of "
                f"{list(NOTIFICATION_SEVERITIES)}",
            )
        if state is not None and state not in NOTIFICATION_STATES:
            raise ApiError(
                400,
                "validation_error",
                f"unknown notification state {state!r}; expected one of "
                f"{list(NOTIFICATION_STATES)}",
            )
        if source is not None and not source.strip():
            raise ApiError(
                400,
                "validation_error",
                "source filter must be a non-empty string (store contract: "
                "equality filter)",
            )
        store = _open_notification_store(settings)
        records = store.list(
            severity=AlertSeverity(severity) if severity is not None else None,
            source=source,
            state=NotificationState(state) if state is not None else None,
        )
        total = len(records)
        page = records[offset : offset + limit]
        return NotificationListResponse(
            generated_at=_now_iso(),
            notifications=[notification_model(record) for record in page],
            count=len(page),
            total=total,
            limit=limit,
            offset=offset,
        )

    @app.post(
        API_PREFIX + "/notifications/{notification_id}/ack",
        response_model=NotificationMutationResponse,
        tags=["notifications"],
    )
    def notification_ack(
        notification_id: int,
        body: NotificationActionRequest,
    ) -> NotificationMutationResponse:
        """Acknowledge a notification (ADR-0005, R2-for-runtime).

        Fail-closed by default: 503 ``mutations_disabled`` unless
        OLYMPUS_NOTIFICATION_MUTATIONS_ENABLED is exactly 1. The body must
        carry a non-empty ``actor`` (validated, never trusted blindly — the
        store's authorized_actors check authorizes it). Unknown id → 404
        ``unknown_notification``; unauthorized actor → 403; refused state
        → 409 ``illegal_transition``. Store refusals are audited by the
        store itself.
        """
        _require_mutations_enabled(settings)  # R2 gate BEFORE any store access
        actor = _validated_actor(body.actor)
        store = _open_notification_store(settings)
        record = store.ack(notification_id, actor=actor)
        return NotificationMutationResponse(
            generated_at=_now_iso(),
            action="ack",
            notification=notification_model(record),
        )

    @app.post(
        API_PREFIX + "/notifications/{notification_id}/resolve",
        response_model=NotificationMutationResponse,
        tags=["notifications"],
    )
    def notification_resolve(
        notification_id: int,
        body: NotificationActionRequest,
    ) -> NotificationMutationResponse:
        """Resolve a notification (ADR-0005, R2-for-runtime).

        Fail-closed by default: 503 ``mutations_disabled`` unless
        OLYMPUS_NOTIFICATION_MUTATIONS_ENABLED is exactly 1. The body must
        carry a non-empty ``actor`` (validated, never trusted blindly — the
        store's authorized_actors check authorizes it). Unknown id → 404
        ``unknown_notification``; unauthorized actor → 403; repeated
        resolves are store-side no-ops (audited). Ack stamps are preserved
        when resolving an acknowledged record.
        """
        _require_mutations_enabled(settings)  # R2 gate BEFORE any store access
        actor = _validated_actor(body.actor)
        store = _open_notification_store(settings)
        record = store.resolve(notification_id, actor=actor)
        return NotificationMutationResponse(
            generated_at=_now_iso(),
            action="resolve",
            notification=notification_model(record),
        )

    return app
