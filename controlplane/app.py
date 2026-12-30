"""FastAPI application factory for the Olympus Mons control plane (SPR2-A0-01,
extended by SPR2-A0-05 and SPR2-A0-06).

GET routes plus two POST groups (ADR-0003 §2, ADR-0005, storage/README §11):

* ``/api/v1/admission/evaluate`` — pure computation, no state.
* ``/api/v1/notifications/{id}/ack`` and ``/resolve`` — R2-FOR-RUNTIME
  mutations, fail-closed by default: they exist but return 503
  ``mutations_disabled`` unless ``OLYMPUS_NOTIFICATION_MUTATIONS_ENABLED``
  is set to exactly ``1``, and deployment enablement additionally requires
  authentication to exist (ADR-0005 proposal). The machine-checked
  ``tests/controlplane/test_route_safety.py`` pins the exact route
  inventory INCLUDING this gating.
* ``/api/v1/explorer/…`` (SPR2-A0-06, §7.6/§7.7 Storage Explorer): the
  read-only search/locate/list/reconciliation surfaces are always live
  against the integrated ``storage.inventory`` model; the ONE mutating
  surface, ``POST /api/v1/explorer/scan-ingest`` — the interface for the
  future Pi-gated walker's scan batches — is R2-FOR-RUNTIME and fails
  CLOSED by default (503 ``ingest_disabled`` unless
  ``OLYMPUS_INVENTORY_INGEST_ENABLED`` is exactly ``1``; the ADR-0005
  gating pattern, checked BEFORE any store access).

Data access (fail closed):

* The SQLite registries are opened from env-configured paths —
  ``OLYMPUS_VOLUME_DB`` (volume registry), ``OLYMPUS_DEPENDENCY_DB``
  (dependency registry), ``OLYMPUS_NOTIFICATION_DB`` (notification
  store, dedicated DB per monitoring/README.md §12) and
  ``OLYMPUS_INVENTORY_DB`` (file-to-drive inventory, dedicated
  ``file-inventory-schema`` v1 DB per storage/README.md §11).
* Missing configuration, missing/uninitialized/unreadable databases and
  foreign schemas produce structured 503-style errors — never stack traces.
* The API only ever calls the packages' published methods. The
  constructor-side effect is the packages' own documented idempotent
  schema-recovery on open; the API refuses zero-byte (uninitialized) files
  so it never creates or initializes a database.

Audience rule (ADR-0005, review SPR2-A8-08 R7-1): no capability-based
audience exists yet (the session gate authenticates only), so EVERY notification-bearing response
serves the ``Audience.GENERAL`` rendering — sensitive parameters render as
``[redacted]`` and raw parameter values never leave the store.

§7.6 identity rule: the explorer search NEVER infers physical location
from a pathname alone — ``FileInventory.locate()`` verifies the
registry-backed volume expectation (volume key + filesystem UUID) against
the scan-time identity evidence before answering, and same-path/
different-volume situations surface as explicit ``identity_mismatch``
results, never as a guessed drive.

No CORS middleware is installed (same-origin serving is a later task).
Authentication: the SPR2-A0-07 session gate (``controlplane/auth.py``) is
active when a session store is configured; the SPR2-A0-10 console role gate
(ADR-0008) then admits only ``platform_administrator`` subjects to every gated
route except logout (no capability decisions yet). No secrets are read or
stored.
"""

from __future__ import annotations

import logging
import math
import os
import posixpath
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
from storage.inventory import (
    FileInventory,
    InventorySchemaError,
    LocateKind,
    ScanBatch,
    ScanEntry,
    UnknownFile,
    ValidationError as InventoryValidationError,
    VolumeExpectation,
)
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
from identity.gateway import (
    LOGIN_RATE_LIMITED,
    LOGIN_STORE_ERROR,
    GatewayError,
)
from identity.sessions import SessionUnknownError, SessionValidationError
from controlplane.auth import (
    AUTH_SCOPE_KEY,
    CODE_RATE_LIMITED,
    CODE_STORE_ERROR,
    CODE_UNAUTHORIZED,
    CODE_VERIFIER_NOT_CONFIGURED,
    ENV_SESSION_DB,
    LOGIN_PATH,
    LOGOUT_PATH,
    MAX_DEVICE_LABEL_LENGTH,
    MAX_SUBJECT_LENGTH,
    AuthMiddleware,
    SessionRuntime,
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
    AUTH_POSTURE_ENABLED_NOTE,
    AUTH_POSTURE_LEGACY_NOTE,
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
    ExplorerFileListResponse,
    ExplorerReconciliationResponse,
    ExplorerSearchResponse,
    FileRecordModel,
    HealthResponse,
    IdentityCapabilitiesResponse,
    IdentityRolesResponse,
    LocateResultModel,
    LoginRequest,
    LoginResponse,
    LogoutResponse,
    NOTIFICATION_STATES,
    NOTIFICATION_SEVERITIES,
    NotificationActionRequest,
    NotificationListResponse,
    NotificationModel,
    NotificationMutationResponse,
    ReadingModel,
    ReconciliationReportModel,
    ReconciliationSummaryModel,
    ResourceSnapshotModel,
    RoleModel,
    ScanBatchRequest,
    ScanIngestResponse,
    ScanVerdictModel,
    VolumeClaimModel,
    VolumeDetailResponse,
    VolumeInfoModel,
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
ENV_INVENTORY_DB = "OLYMPUS_INVENTORY_DB"
ENV_INVENTORY_INGEST_ENABLED = "OLYMPUS_INVENTORY_INGEST_ENABLED"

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

#: R2-FOR-RUNTIME (ADR-0005 pattern; storage/README.md §11): the scan-ingest
#: endpoint is the API's second mutating surface — the interface through which
#: the future Pi-gated walker's scan batches enter the file inventory. It
#: fails CLOSED: disabled unless the environment enables it EXPLICITLY, and
#: the gate is checked BEFORE any store interaction, so a disabled deployment
#: never even opens the inventory for an ingest. (The read-only explorer
#: surfaces — search/list/reconciliation — are NOT gated by this; only the
#: ingest is R2-for-runtime.)
INGEST_DISABLED_NOTE = (
    "Scan ingestion is disabled by default (R2-for-runtime, ADR-0005 gating "
    "pattern): set OLYMPUS_INVENTORY_INGEST_ENABLED to exactly 1 to enable it "
    "in this process. No scan batch was applied and the file inventory was "
    "not touched."
)

# ---------------------------------------------------------------------------
# Settings
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ControlPlaneSettings:
    """Runtime configuration. Explicit arguments (tests) override the env.

    ``notification_mutations_enabled`` and ``inventory_ingest_enabled`` are
    parsed FAIL-CLOSED: only the exact string ``"1"`` enables the respective
    surface (unset, ``"true"``, ``"yes"``, ``"0"``, ``"1 "`` — anything
    else — keeps it disabled).
    ``notification_actors`` is ``None`` (store default ``("admin",)``) or an
    explicit non-empty tuple parsed from ``OLYMPUS_NOTIFICATION_ACTORS``;
    an env value that parses to no actors stays ``()`` and is refused at
    store-open time (503, fail closed) rather than silently widened.
    """

    volume_db: Optional[str]
    dependency_db: Optional[str]
    notification_db: Optional[str]
    inventory_db: Optional[str] = None
    notification_mutations_enabled: bool = False
    notification_actors: Optional[Tuple[str, ...]] = None
    inventory_ingest_enabled: bool = False
    #: SPR2-A0-07 (identity/README §8.2/§9.7, ADR-0006): the dedicated
    #: ``session-schema`` v1 DB path. Unset + no injected store → the session
    #: gate stays INACTIVE (legacy unauthenticated surface, loud health
    #: posture); set → every route except the reviewed allowlist demands a
    #: valid Bearer session.
    session_db: Optional[str] = None

    @classmethod
    def load(
        cls,
        volume_db: Optional[str] = None,
        dependency_db: Optional[str] = None,
        notification_db: Optional[str] = None,
        notification_mutations_enabled: Optional[bool] = None,
        notification_actors: Optional[Tuple[str, ...]] = None,
        inventory_db: Optional[str] = None,
        inventory_ingest_enabled: Optional[bool] = None,
        session_db: Optional[str] = None,
    ) -> "ControlPlaneSettings":
        if notification_mutations_enabled is None:
            notification_mutations_enabled = (
                os.environ.get(ENV_NOTIFICATION_MUTATIONS_ENABLED) == "1"
            )
        if inventory_ingest_enabled is None:
            inventory_ingest_enabled = (
                os.environ.get(ENV_INVENTORY_INGEST_ENABLED) == "1"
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
            inventory_db=(
                inventory_db if inventory_db is not None else os.environ.get(ENV_INVENTORY_DB)
            ),
            session_db=(
                session_db if session_db is not None
                else os.environ.get(ENV_SESSION_DB)
            ),
            notification_mutations_enabled=notification_mutations_enabled,
            notification_actors=parsed_actors,
            inventory_ingest_enabled=inventory_ingest_enabled,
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
    @app.exception_handler(InventorySchemaError)
    async def handle_schema_error(request: Request, exc: Exception) -> JSONResponse:
        # Refused opens (foreign tables/shapes/versions, unreadable files):
        # the documented contract is a zero-write SchemaError refusal.
        return respond(503, "schema_error", str(exc))

    @app.exception_handler(UnknownVolume)
    async def handle_unknown_volume(request: Request, exc: UnknownVolume) -> JSONResponse:
        return respond(404, "unknown_volume", str(exc))

    @app.exception_handler(UnknownFile)
    async def handle_unknown_file(request: Request, exc: UnknownFile) -> JSONResponse:
        return respond(404, "unknown_file", str(exc))

    @app.exception_handler(VolumeValidationError)
    @app.exception_handler(DependencyValidationError)
    @app.exception_handler(InventoryValidationError)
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


def _open_file_inventory(settings: ControlPlaneSettings) -> FileInventory:
    """Open the §7.6 file-to-drive inventory with the same fail-closed
    posture as the other stores: never configured-implicitly, never
    initialized by the API (dedicated ``file-inventory-schema`` v1 DB)."""
    db_path = _open_sqlite_db("File inventory", settings.inventory_db, ENV_INVENTORY_DB)
    try:
        return FileInventory(str(db_path))
    except sqlite3.Error as exc:
        raise _fail_unavailable(
            f"file inventory database cannot be opened: {exc}"
        ) from exc
    except InventorySchemaError as exc:  # pragma: no cover — also handled by the handler
        raise ApiError(503, "schema_error", str(exc)) from exc


def _require_ingest_enabled(settings: ControlPlaneSettings) -> None:
    """R2-FOR-RUNTIME gate (storage/README.md §11): scan ingestion is
    fail-closed by default.

    Checked BEFORE any store interaction — a disabled deployment never even
    opens the inventory for an ingest.
    """
    if not settings.inventory_ingest_enabled:
        raise ApiError(503, "ingest_disabled", INGEST_DISABLED_NOTE)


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

    ``message`` is ALWAYS rendered for ``Audience.GENERAL``: no
    capability-based audience exists yet (authentication only), so sensitive parameters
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


def file_record_model(record) -> FileRecordModel:
    """Mirror of ``storage.inventory.FileRecord.to_dict()`` (crosschecked)."""
    return FileRecordModel(**record.to_dict())


def volume_info_model(registry: StorageRegistry, volume_key: Optional[str]) -> Optional[VolumeInfoModel]:
    """The §7.6 physical-drive display fields for ``volume_key`` (§11: names
    live ONLY in the volume registry — the inventory stores no identity
    state). ``None`` when the key is None OR unknown to the registry —
    served honestly as ``null`` (C5), never fabricated."""
    if volume_key is None:
        return None
    record = registry.find_by_key(volume_key)
    if record is None:
        return None
    return VolumeInfoModel(
        volume_key=record.volume_key,
        friendly_name=record.friendly_name,
        mount_point=record.mount_point,
        fs_uuid=record.fs_uuid,
        state=record.state,
    )


def locate_result_model(
    result, registry: StorageRegistry
) -> LocateResultModel:
    """``LocateResult.to_dict()`` → API mirror + registry-resolved display
    info (§7.6 display fields). The kind is served VERBATIM: only ``ok``
    carries ``volume`` for the verified volume; every other kind is an
    explicit, honest refusal — the expected key's info is attached (so the
    UI can show what SHOULD have been there) but no drive is ever named as
    the answer when identity did not verify."""
    data = result.to_dict()
    volume = None
    if result.kind is LocateKind.OK and result.volume_key is not None:
        volume = volume_info_model(registry, result.volume_key)
    elif result.expected_volume_key is not None:
        volume = volume_info_model(registry, result.expected_volume_key)
    return LocateResultModel(
        kind=data["kind"],
        path=data["path"],
        reason=data["reason"],
        record=(
            FileRecordModel(**data["record"]) if data["record"] is not None else None
        ),
        volume_key=data["volume_key"],
        expected_volume_key=data["expected_volume_key"],
        contenders=[VolumeClaimModel(**c) for c in data["contenders"]],
        volume=volume,
    )


def reconciliation_report_model(report) -> ReconciliationReportModel:
    """``ScanReconciliation.to_dict()`` → API mirror (full verdicts)."""
    data = report.to_dict()
    return ReconciliationReportModel(
        volume_key=data["volume_key"],
        counts=data["counts"],
        scan_entry_count=data["scan_entry_count"],
        inventory_row_count=data["inventory_row_count"],
        hash_compared=data["hash_compared"],
        hash_unverified=data["hash_unverified"],
        verdicts=[ScanVerdictModel(**v) for v in data["verdicts"]],
        drift=[ScanVerdictModel(**v) for v in data["drift"]],
    )


def scan_batch_from_request(body) -> ScanBatch:
    """Validated request body → the model's ``ScanBatch`` (the ingest contract;
    validation inside ScanBatch/ScanEntry is the fail-closed layer)."""
    return ScanBatch(
        volume_key=body.volume_key.strip(),
        fs_uuid_seen_at_scan=body.fs_uuid_seen_at_scan.strip(),
        scanned_at=body.scanned_at.strip(),
        entries=tuple(
            ScanEntry(
                path=entry.path,
                size_bytes=entry.size_bytes,
                mtime=entry.mtime,
                category=entry.category,
                owner=entry.owner,
                content_hash=entry.content_hash,
            )
            for entry in body.entries
        ),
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
    "Olympus Mons control-plane HTTP API — ADR-0003 read surfaces, the "
    "SPR2-A0-05 notification surfaces (ADR-0005), and the SPR2-A0-06 Storage "
    "Explorer (§7.6/§7.7): GET routes, the pure-computation admission POST, "
    "the R2-for-runtime notification ack/resolve mutations (fail CLOSED by "
    "default — 503 mutations_disabled unless "
    "OLYMPUS_NOTIFICATION_MUTATIONS_ENABLED is exactly 1), and the explorer "
    "file-to-drive inventory surface whose ONE mutating endpoint — "
    "POST /explorer/scan-ingest, the Pi-gated walker's interface — is "
    "R2-for-runtime and fails CLOSED by default (503 ingest_disabled unless "
    "OLYMPUS_INVENTORY_INGEST_ENABLED is exactly 1; the search/locate/list/"
    "reconciliation reads are always live). Locate never infers physical "
    "location from a pathname alone: the registry-backed volume expectation "
    "is verified (§7.6) and identity mismatches surface as explicit results, "
    "never as a guessed drive. Every notification-bearing response serves "
    "the Audience.GENERAL rendering — raw sensitive parameters never leave "
    "the store. The route inventory is machine-checked "
    "(tests/controlplane/test_route_safety.py). Consumes the published "
    "module contracts: storage registry + dependencies + eject preview + "
    "file inventory, monitoring admission evaluation + notification store, "
    "identity roles/capabilities, and the audit trails of the registries. "
    "Reconciles admin-ui/api/CONTRACT.md — see controlplane/README.md."
)


def create_app(
    volume_db: Optional[str] = None,
    dependency_db: Optional[str] = None,
    notification_db: Optional[str] = None,
    notification_mutations_enabled: Optional[bool] = None,
    notification_actors: Optional[Tuple[str, ...]] = None,
    inventory_db: Optional[str] = None,
    inventory_ingest_enabled: Optional[bool] = None,
    session_store=None,
    session_db: Optional[str] = None,
    gateway_policy=None,
    rate_limit_policy=None,
    credential_verifier=None,
    login_audit_sink=None,
    role_resolver=None,
) -> FastAPI:
    """Build the control-plane app.

    ``volume_db``/``dependency_db``/``notification_db``/``inventory_db``
    override the environment for tests; production configures
    ``OLYMPUS_VOLUME_DB`` / ``OLYMPUS_DEPENDENCY_DB`` /
    ``OLYMPUS_NOTIFICATION_DB`` / ``OLYMPUS_INVENTORY_DB``.
    ``notification_mutations_enabled``/``notification_actors``/
    ``inventory_ingest_enabled`` likewise override
    ``OLYMPUS_NOTIFICATION_MUTATIONS_ENABLED`` (only the exact string ``1``
    enables it), ``OLYMPUS_NOTIFICATION_ACTORS`` and
    ``OLYMPUS_INVENTORY_INGEST_ENABLED`` (only the exact string ``1``
    enables scan ingestion).

    SPR2-A0-07 auth wiring (identity/README §9, ADR-0006) — ALL optional:

    * ``session_store`` — a ``SessionStore``-contract instance (tests,
      in-process embedding); production instead configures
      ``OLYMPUS_SESSION_DB`` (dedicated ``session-schema`` v1 DB). **When
      NEITHER is set, the session gate stays inactive and the surface is
      EXACTLY the pre-gateway unauthenticated API** (zero regression,
      test-pinned), with the loud ``auth_enabled: false`` posture in health.
      Once a store IS configured, every route except the reviewed allowlist
      demands a valid Bearer session (401/503 deny envelopes).
    * ``gateway_policy`` — a ``GatewayPolicy`` override (default
      ``controlplane.auth.GATE_PUBLIC_ROUTES`` — the allowlist is
      explicit-configuration-only, §9.6 invariant 4).
    * ``rate_limit_policy`` — a ``RateLimitPolicy`` override (default:
      env knobs over the documented core defaults).
    * ``credential_verifier`` — the deployment-side ``verify(subject,
      credential) -> bool`` (R2, Pi-gated; identity/README §9.1). Unset →
      login answers 503 ``verifier_not_configured`` (fail closed) while
      ``authenticate`` keeps serving EXISTING sessions.
    * ``login_audit_sink`` — a callable persisting each structured
      ``LoginOutcome.audit`` record verbatim (§9.6 invariant 7); the
      default sink logs it loudly. Console role-gate denials
      (``console_access_denied``) go through the same sink.
    * ``role_resolver`` — SPR2-A0-10 / ADR-0008: ``resolve(subject) ->
      iterable of role ids`` (mirrors ``credential_verifier``). Unset →
      ``OLYMPUS_ROLE_ASSIGNMENTS`` (``controlplane.auth.FileRoleResolver``)
      when set, else NOT configured: with the gate active, every gated route
      except logout then answers 503 ``role_resolver_not_configured``. Only
      a subject holding ``platform_administrator`` passes (403
      ``forbidden``/``role_not_permitted`` otherwise; 503
      ``role_resolver_error`` on any resolver fault). Ignored while the
      session gate is inactive (legacy surface: roles are not enforced).
    """
    settings = ControlPlaneSettings.load(
        volume_db=volume_db,
        dependency_db=dependency_db,
        notification_db=notification_db,
        notification_mutations_enabled=notification_mutations_enabled,
        notification_actors=notification_actors,
        inventory_db=inventory_db,
        inventory_ingest_enabled=inventory_ingest_enabled,
        session_db=session_db,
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

    # ---------------------------------------------------------------------
    # SPR2-A0-07 session-gate runtime (identity/README §9, ADR-0006).
    # ZERO REGRESSION: with no store configured (injected or env) the gate
    # is NOT installed at all — the ASGI surface stays byte-comparable with
    # the pre-gateway app, and the legacy posture is stated LOUDLY in the
    # health payload. Once a store IS configured the gate wraps the full
    # middleware stack OUTERMOST (before routing: unmatched paths and wrong
    # methods are gate-checked as protected too — ADR-0006 decision 1's
    # framework-layer fail-closed requirement). Wrapping
    # ``build_middleware_stack`` (a factory closure) keeps
    # ``app.user_middleware`` empty — the pinned middleware-inventory
    # contract (no CORS) stays true and the route inventory stays 19.
    # ---------------------------------------------------------------------
    auth_runtime = SessionRuntime(
        store_path=settings.session_db,
        injected_store=session_store,
        policy=gateway_policy,
        rate_limit_policy=rate_limit_policy,
        verifier=credential_verifier,
        login_audit_sink=login_audit_sink,
        role_resolver=role_resolver,
    )
    if auth_runtime.enabled:
        _inner_build_middleware_stack = app.build_middleware_stack

        def _build_middleware_stack_with_gate():
            return AuthMiddleware(_inner_build_middleware_stack(), auth_runtime)

        app.build_middleware_stack = _build_middleware_stack_with_gate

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
        # The §7.6 file inventory is a FOURTH dependency (SPR2-A0-06) —
        # checked only when it is configured; the explorer endpoints surface
        # 503 `unavailable` when it is not (fail closed).
        if settings.inventory_db is not None:
            checks_to_run.append(("file_inventory", _open_file_inventory))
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
                details={
                    "checks": checks,
                    # SPR2-A0-07: the auth posture is LOUD on EVERY health
                    # output, not only the 200 (the deployment probe is the
                    # operator's view of what this instance enforces).
                    "auth_enabled": auth_runtime.enabled,
                    "auth_posture_note": (
                        AUTH_POSTURE_ENABLED_NOTE if auth_runtime.enabled
                        else AUTH_POSTURE_LEGACY_NOTE
                    ),
                },
            )
        return HealthResponse(
            service=SERVICE_NAME,
            api_version=API_VERSION,
            status="ok",
            # The service is read-only only when BOTH R2-for-runtime gates
            # (notification mutations AND scan-ingest) are off — the honest
            # posture statement (SPR2-A0-06).
            read_only=not (
                settings.notification_mutations_enabled
                or settings.inventory_ingest_enabled
            ),
            checks=checks,
            time=_now_iso(),
            # SPR2-A0-07 loud posture (identity/README §9.7): the auth gate
            # state is machine-readable and explicit on the PUBLIC health
            # probe — the legacy surface states AUTH DISABLED, a configured
            # store states AUTH ENABLED. The gate never changes read_only:
            # login/logout are credential-LIFECYCLE operations, not data
            # mutations (the two R2 data-mutation gates stay as integrated).
            auth_enabled=auth_runtime.enabled,
            auth_posture_note=(
                AUTH_POSTURE_ENABLED_NOTE if auth_runtime.enabled
                else AUTH_POSTURE_LEGACY_NOTE
            ),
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

    # ------------------------------------------------------------- explorer
    # SPR2-A0-06 (ARCHITECTURE §7.6/§7.7; storage/README.md §11): the Storage
    # Explorer surface over the integrated `storage.inventory` model. The
    # reads are always live and read-only; `locate()` answers the
    # file-to-drive question ONLY after the registry-backed identity
    # expectation verifies (§7.6 — never infer location from a pathname
    # alone). The ONE mutation — scan-ingest — is R2-FOR-RUNTIME, the
    # Pi-gated walker's interface, fail-closed by default (ADR-0005 gating
    # pattern, checked BEFORE any store access).

    @app.get(
        API_PREFIX + "/explorer/search",
        response_model=ExplorerSearchResponse,
        tags=["explorer"],
    )
    def explorer_search(path: str = Query(description="absolute POSIX file path")) -> ExplorerSearchResponse:
        """The §7.6 file-to-drive answer: which physical drive holds `path`?

        The API resolves the expected volume identity FROM THE VOLUME
        REGISTRY (mount point → registered volume → expected fs UUID) and
        hands it to ``FileInventory.locate`` — identity verification is the
        model's job. Verdicts are served verbatim and honestly:
        ``ok`` names the verified volume (+ registry display fields);
        ``not_found`` / ``identity_mismatch`` (incl. the DEVELOPMENT_PLAN §8
        same-path/different-volume case, with every contender) /
        ``identity_unknown`` never name a drive as the answer.

        Resolution rules (fail closed, structured envelopes): an empty/
        blank path → 400; a path with no registered mount point → 404
        ``unknown_volume``; an unconfigured/missing/foreign inventory or
        volume registry → 503.
        """
        if not path or not path.strip():
            raise ApiError(
                400,
                "validation_error",
                "path query parameter is required (absolute POSIX path)",
            )
        volume_registry = _open_volume_registry(settings)
        inventory = _open_file_inventory(settings)
        # §7.6 boundary: the expectation comes from the REGISTRY. The
        # registry's own mount-point normalization applies, so a query path
        # under a registered mount point resolves to that volume (a file
        # lives inside a volume's tree); its fs UUID is the identity the
        # registry expects to see at that mount point.
        normalized = path.strip()
        if not normalized.startswith("/"):
            raise ApiError(
                400,
                "validation_error",
                f"path must be an absolute POSIX path: {path!r}",
            )
        mount_candidates = [normalized]
        while True:
            parent = posixpath.dirname(mount_candidates[-1])
            # Stop BEFORE "/": mount points are never the root filesystem
            # (the registry refuses "/" as not registrable), so a path whose
            # ancestors reach "/" without hitting a registered mount is
            # simply outside the managed set (→ 404 below), never a
            # registry-validation error.
            if parent == "/" or parent == mount_candidates[-1]:
                break
            mount_candidates.append(parent)
        expected_volume = None
        for candidate in mount_candidates:
            record = volume_registry.find_by_mount(candidate)
            if record is not None:
                expected_volume = record
                break
        if expected_volume is None:
            raise ApiError(
                404,
                "unknown_volume",
                f"no registered volume expects a mount point at or above "
                f"{normalized!r} — the §7.6 expectation cannot be resolved "
                "from the registry",
            )
        expectation = VolumeExpectation(
            volume_key=expected_volume.volume_key,
            fs_uuid=expected_volume.fs_uuid,
        )
        result = inventory.locate(normalized, expectation)
        return ExplorerSearchResponse(
            generated_at=_now_iso(),
            query_path=normalized,
            result=locate_result_model(result, volume_registry),
        )

    @app.get(
        API_PREFIX + "/explorer/volume/{volume_key}/files",
        response_model=ExplorerFileListResponse,
        tags=["explorer"],
    )
    def explorer_volume_files(volume_key: str) -> ExplorerFileListResponse:
        """The §7.7 per-volume file view: every inventory row recorded for
        one volume (sorted by path), plus the registry-resolved display
        fields. Read-only; an unknown volume key is NOT an error here — the
        volume is served with ``volume: null`` and an empty list (the
        inventory may legitimately hold rows for a key the registry no
        longer lists, and §7.6 forbids guessing identity either way)."""
        volume_registry = _open_volume_registry(settings)
        inventory = _open_file_inventory(settings)
        records = inventory.list_by_volume(volume_key)
        return ExplorerFileListResponse(
            generated_at=_now_iso(),
            volume=volume_info_model(volume_registry, volume_key),
            files=[file_record_model(record) for record in records],
            count=len(records),
        )

    @app.get(
        API_PREFIX + "/explorer/reconciliation",
        response_model=ExplorerReconciliationResponse,
        tags=["explorer"],
    )
    def explorer_reconciliation() -> ExplorerReconciliationResponse:
        """The §7.7 latest reconciliation summary: counts + drift of the most
        recent applied scan, read from the inventory's own persisted
        ``inventory_scan_applied`` audit events (storage/README.md §11
        contract: persist the report, or read the last audit event).
        ``report: null`` when no scan has ever been applied (honest
        unknown). Read-only."""
        inventory = _open_file_inventory(settings)
        events = inventory.events(category="inventory", limit=MAX_AUDIT_LIMIT)
        latest = next(
            (event for event in events if event["event"] == "inventory_scan_applied"),
            None,
        )
        if latest is None:
            return ExplorerReconciliationResponse(
                generated_at=_now_iso(),
                report=None,
                source=None,
            )
        details = latest["details"]
        drift = details.get("drift", [])
        if not isinstance(drift, list):  # corrupted details — fail loudly
            raise ApiError(
                500,
                "internal",
                "file inventory audit event carries a malformed drift list",
            )
        drift_total = int(details.get("drift_total", len(drift)))
        return ExplorerReconciliationResponse(
            generated_at=_now_iso(),
            report=ReconciliationSummaryModel(
                volume_key=details.get("volume_key", latest["volume_key"] or ""),
                occurred_at=latest["occurred_at"],
                scanned_at=str(details.get("scanned_at", "")),
                counts=dict(details.get("counts", {})),
                scan_entry_count=int(details.get("scan_entry_count", 0)),
                inventory_row_count=int(details.get("inventory_row_count", 0)),
                hash_compared=int(details.get("hash_compared", 0)),
                hash_unverified=int(details.get("hash_unverified", 0)),
                drift=[ScanVerdictModel(**item) for item in drift],
                drift_truncated=bool(details.get("drift_truncated", False)),
                drift_total=drift_total,
                note=str(details.get("note", "")),
            ),
            source="inventory_scan_applied audit event",
        )

    @app.post(
        API_PREFIX + "/explorer/scan-ingest",
        response_model=ScanIngestResponse,
        tags=["explorer"],
    )
    def explorer_scan_ingest(body: ScanBatchRequest) -> ScanIngestResponse:
        """Ingest one scan batch (the Pi-gated walker's interface) —
        R2-FOR-RUNTIME, fail-closed by default (ADR-0005 gating pattern).

        503 ``ingest_disabled`` unless ``OLYMPUS_INVENTORY_INGEST_ENABLED``
        is exactly ``1`` — checked BEFORE any inventory access, so a
        disabled deployment never touches the store. The batch is consumed
        as DATA (validated against the model's ``ScanBatch``/``ScanEntry``
        upsert contract: duplicate paths, invalid paths, missing identity
        evidence are refused 400). The inventory classifies + applies inside
        one transaction: new → insert, changed → update, unchanged →
        refresh ``last_verified``, missing → row left in place (a scan never
        deletes). Returns the reconciliation report the model computed.
        """
        _require_ingest_enabled(settings)  # R2 gate BEFORE any store access
        # Post-gate validation (ADR-0005 layering, mirroring the notification
        # actor model): required fields are validated AFTER the gate so a
        # disabled deployment answers the uniform 503 regardless of body.
        actor = _validated_actor(body.actor)
        if not body.volume_key or not body.volume_key.strip():
            raise ApiError(
                400, "validation_error", "volume_key must be a non-empty string"
            )
        if not body.fs_uuid_seen_at_scan or not body.fs_uuid_seen_at_scan.strip():
            raise ApiError(
                400,
                "validation_error",
                "fs_uuid_seen_at_scan is required: a scan that could not "
                "observe the filesystem UUID carries no identity evidence "
                "(storage/README.md §11)",
            )
        if not body.scanned_at or not body.scanned_at.strip():
            raise ApiError(400, "validation_error", "scanned_at is required")
        inventory = _open_file_inventory(settings)
        try:
            batch = scan_batch_from_request(body)
            reconciliation = inventory.apply_scan(
                batch, actor=actor, note=body.note
            )
        except InventoryValidationError as exc:
            # Batch-contract refusals (duplicate paths, bad path shapes,
            # identity-evidence changes vs stored rows) — the model's
            # fail-closed validation, mapped to the documented 400.
            raise ApiError(400, "validation_error", str(exc)) from exc
        return ScanIngestResponse(
            generated_at=_now_iso(),
            volume_key=batch.volume_key,
            scanned_at=batch.scanned_at,
            reconciliation=reconciliation_report_model(reconciliation),
        )

    # ------------------------------------------------------------------ auth
    # SPR2-A0-07 (identity/README §9, ADR-0006): login/logout — the two
    # credential-LIFECYCLE routes. They are registered ALWAYS (route
    # inventory stable at 19 regardless of gate state) and fail CLOSED when
    # their dependency is missing: no session store → 503 `unavailable`
    # (gate inactive, legacy surface); store configured but no credential
    # verifier injected → 503 `verifier_not_configured` (brief: existing
    # sessions still authenticate — the gate never consults the verifier).
    # Login is the only allowlisted write path: it is throttled by the
    # `RateLimitPolicy` THROUGH `LoginService` (invariant 8 — the wiring
    # never calls the store's create directly), and every outcome's
    # structured audit record is persisted verbatim (invariant 7).

    @app.post(LOGIN_PATH, response_model=LoginResponse, tags=["auth"])
    def auth_login(body: LoginRequest):
        """Exchange subject+credential for a Bearer session (ADR-0006 §4/§7).

        THIS PROCESS draws a random bearer token and stores only its
        SHA-256 hash as the opaque session id (identity/README §8.1:
        the id is a hash-derived surrogate, never the raw bearer; review
        SPR2-A8-17 F-1). The token is returned once as ``access_token`` and
        is never stored, logged or audited. The TTL
        comes from deployment configuration (`OLYMPUS_SESSION_TTL_SECONDS`,
        fail-closed over a documented default). The credential is passed
        ONLY to the injected verifier (invariant 1) and never echoed:
        denies carry machine-readable reasons only.

        Responses: 200 `LoginResponse` (access_token + expiry);
        401 `unauthorized` (invalid_credentials / verifier_error /
        session_create_failed — reason in `details.reason`);
        429 `rate_limited` (Retry-After header + `details.retry_after_seconds`);
        503 `store_error` / `verifier_not_configured` / `unavailable`.
        """
        if not auth_runtime.enabled:
            raise ApiError(
                503, "unavailable",
                "login is unavailable: no session store is configured "
                f"(set {ENV_SESSION_DB} or inject session_store) — the "
                "session gate is inactive on this instance",
            )
        if auth_runtime.verifier is None:
            raise ApiError(
                503, CODE_VERIFIER_NOT_CONFIGURED,
                "login is unavailable: no credential verifier is configured "
                "(the deployment-side verifier is R2/Pi-gated — "
                "identity/README §9.1, ADR-0006 §3); existing sessions still "
                "authenticate — the gate does not consult the verifier",
            )
        if auth_runtime.login_service() is None:
            raise ApiError(
                503, CODE_STORE_ERROR,
                "login is unavailable: the configured session store cannot "
                "be opened (fail closed — see the operational log)",
            )
        # Bounds pre-checks for the two values the STORE refuses AFTER the
        # verifier (oversized subject, malformed/oversized device_label —
        # identity/README §8.1 defensive bounds). Without them a verifier-
        # ACCEPTED out-of-bound value would surface as an UNCOUNTED
        # ``session_create_failed`` — a credential-correctness oracle and a
        # rate-limit-budget gap. Uniform 400 here: no verifier contact, no
        # credential information, no budget effect. Every OTHER shape
        # pathology (missing/non-string/blank subject or credential) flows
        # through LoginService and is counted as invalid_credentials —
        # invariant 8: the credential stage is never served unthrottled.
        if isinstance(body.subject, str) and len(body.subject) > MAX_SUBJECT_LENGTH:
            raise ApiError(
                400, "validation_error",
                f"subject exceeds the {MAX_SUBJECT_LENGTH}-character store "
                "bound (identity/README §8.1)",
            )
        if body.device_label is not None and (
            not isinstance(body.device_label, str)
            or not body.device_label.strip()
            or len(body.device_label) > MAX_DEVICE_LABEL_LENGTH
        ):
            raise ApiError(
                400, "validation_error",
                "device_label, when present, must be a non-blank string "
                f"<= {MAX_DEVICE_LABEL_LENGTH} characters (store contract)",
            )
        attempt = auth_runtime.attempt_login(
            body.subject, body.credential, body.device_label
        )
        if attempt is None:  # defensive: service vanished after the check
            raise ApiError(
                503, CODE_STORE_ERROR,
                "login unavailable: session service not initialized",
            )
        outcome, token = attempt
        if outcome.allowed:
            record = outcome.session
            return LoginResponse(
                generated_at=_now_iso(),
                subject=outcome.subject,
                # The bearer token, NOT outcome.session_id (its hash
                # reference) — see controlplane.auth.issue_bearer_token.
                access_token=token,
                created_at=record.created_at,
                expires_at=record.expires_at,
                device_label=record.device_label,
            )
        reason = outcome.reason or "unauthorized"
        if reason == LOGIN_RATE_LIMITED:
            retry_after = outcome.retry_after_seconds
            limiter_reason = outcome.audit.get("detail") or "rate_limited"
            return JSONResponse(
                status_code=429,
                content=_error_payload(
                    CODE_RATE_LIMITED,
                    "too many failed login attempts for this subject — wait "
                    "and retry (identity/README §9.5; the policy is "
                    "deployment-configured, not a guarantee)",
                    {"reason": limiter_reason,
                     "retry_after_seconds": retry_after},
                ),
                headers={
                    "Retry-After": str(max(1, math.ceil(retry_after or 1.0))),
                },
            )
        if reason == LOGIN_STORE_ERROR:
            raise ApiError(
                503, CODE_STORE_ERROR,
                "login failed: session store fault (fail closed — audited; "
                "no rate-limit budget consumed)",
                {"reason": reason},
            )
        raise ApiError(
            401, CODE_UNAUTHORIZED,
            "login denied (reason is machine-readable in details.reason; "
            "the credential is never echoed)",
            {"reason": reason},
        )

    @app.post(LOGOUT_PATH, response_model=LogoutResponse, tags=["auth"])
    def auth_logout(request: Request) -> LogoutResponse:
        """Revoke the CALLER'S OWN session immediately (identity/README
        §8.2: revocation is immediate and audited by the store — the next
        request with the same bearer denies `revoked`).

        The PROTECTED gate already authenticated the bearer (this route is
        NOT in the allowlist), so logout needs no body and accepts no
        actor argument: the actor attribution is the authenticated subject
        (self-logout). Admin-side revocation of OTHER users' sessions is
        capability-gated future work (the §8.3 boundary — authorization
        decisions belong to `is_allowed`, not this route).

        401 `unauthorized` (gate deny, incl. a scope without a principal —
        defensive); 503 `store_error` (unopenable store, vanished session,
        or malformed opaque reference); 500 `internal` (any other
        unexpected store fault — never a 200); 503 `unavailable` (gate
        inactive — no store configured, nothing to revoke)."""
        if not auth_runtime.enabled:
            raise ApiError(
                503, "unavailable",
                "logout is unavailable: no session store is configured — "
                "the session gate is inactive on this instance",
            )
        principal = request.scope.get(AUTH_SCOPE_KEY)
        if (
            not isinstance(principal, dict)
            or not principal.get("session_id")
            or not principal.get("subject")
        ):
            # Defensive (invariant 5): the gate sets the principal on every
            # allowed protected request; a logout without one is a wiring
            # fault — deny, never assume.
            raise ApiError(
                401, CODE_UNAUTHORIZED,
                "logout requires an authenticated session",
                {"reason": "missing_authorization"},
            )
        try:
            record = auth_runtime.revoke(
                principal["session_id"],
                actor=principal["subject"],
                reason="logout requested by session owner",
            )
        except (SessionUnknownError, SessionValidationError, GatewayError) as exc:
            raise ApiError(
                503, CODE_STORE_ERROR,
                f"logout failed: session store refused the revocation "
                f"(fail closed) — {exc}",
                {"reason": "store_error"},
            ) from exc
        return LogoutResponse(
            generated_at=_now_iso(),
            subject=record.subject,
            revoked_at=record.revoked_at,
        )

    return app
