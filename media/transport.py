"""Control-transport interface for the throttling executor (SPR1-A4-02).

The planner (:mod:`media.throttling`) produces pure plan data; THIS module
defines the boundary the future executor programs against and ships an
in-memory :class:`FakeTransport` so the mapping is unit-testable today.

**No real client is implemented here on purpose** (brief SPR1-A4-02: "no real
API clients shipped"): the qBittorrent WebUI / *arr API wiring — credentials,
endpoints, error handling — is Pi-gated deployment work that IMPLEMENTS
:class:`ControlTransport` and consumes :func:`apply_plan` unchanged
(``media/README.md`` §6).  Everything here is stdlib-only, in-memory, and
deterministic: identical plans under identical mappings always produce
identical call logs.

§9.2 mapping notes:

* ``preserve_active_streams`` (§9.2 #1) is a guarantee, not a control call —
  :func:`apply_plan` emits no transport call for it (the executor must never
  terminate an existing stream).
* ``throttle_non_critical_backup`` (§9.2 #4) is delegated: the media transport
  never controls backup services (A5 domain, separate service group);
  :class:`ControlTransport.delegate_backup_throttle` records the hand-off.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Sequence

from media.throttling import ThrottlingPlan

__all__ = [
    "ControlTransport",
    "TransportMapping",
    "TransportError",
    "Call",
    "FakeTransport",
    "apply_plan",
    "apply_release",
]

#: Conservative download throttle placeholder (kbps). Not a measured value:
#: deployment tunes it; §9.5 benchmarks replace it (A7/A9 ownership).
DEFAULT_DOWNLOAD_LIMIT_KBPS = 2048


class TransportError(ValueError):
    """An invalid transport mapping or release request."""


@dataclass(frozen=True)
class TransportMapping:
    """Deployment-tunable mapping policy from plan steps to transport calls.

    ``downloads_command``: ``"limit"`` (default — throttle via a rate limit)
    or ``"pause"`` (hard pause) for §9.2 #2 download steps.  The planner
    stays at §9.2 granularity; this dataclass is where the deployment
    chooses, and tests pin both paths.
    """

    downloads_command: str = "limit"
    download_limit_kbps: int = DEFAULT_DOWNLOAD_LIMIT_KBPS

    def __post_init__(self) -> None:
        if self.downloads_command not in ("limit", "pause"):
            raise TransportError(
                f"downloads_command must be 'limit' or 'pause', "
                f"got {self.downloads_command!r}"
            )
        if isinstance(self.download_limit_kbps, bool) or not isinstance(
            self.download_limit_kbps, int
        ) or self.download_limit_kbps <= 0:
            raise TransportError("download_limit_kbps must be a positive int")


@dataclass(frozen=True)
class Call:
    """One recorded transport call (method name + positional arguments)."""

    method: str
    args: tuple


class ControlTransport(ABC):
    """Abstract control-transport boundary for media services.

    Implementations wrap one real control surface (qBittorrent WebUI, *arr
    API, ...) and translate these calls.  All methods are commands; none read
    state — the admission engine owns observation.
    """

    @abstractmethod
    def pause_downloads(self, scope: str) -> None:
        """Pause transfers of one §9.3 workload class (e.g. 'seeding')."""

    @abstractmethod
    def resume_downloads(self, scope: str) -> None:
        """Resume transfers of one workload class; also clears any rate limit
        previously applied to it."""

    @abstractmethod
    def limit_downloads(self, kbps: int, scope: str) -> None:
        """Apply a download rate limit (kbps) to one workload class."""

    @abstractmethod
    def defer_library_maintenance(self) -> None:
        """Defer library scans and metadata refreshes (§9.2 #3)."""

    @abstractmethod
    def resume_library_maintenance(self) -> None:
        """Re-enable library scans and metadata refreshes."""

    @abstractmethod
    def delegate_backup_throttle(self) -> None:
        """Record the §9.2 #4 hand-off to the backup-domain policy layer.
        The media transport must NOT throttle backup services itself."""

    @abstractmethod
    def surface_rejection(self, detail: str) -> None:
        """Surface a new-stream admission refusal (§9.2 #5) to the user
        surface; retains the request when the Decision says retry_advisable."""

    @abstractmethod
    def notify_admin(self, message: str) -> None:
        """Deliver a sustained-pressure notification (§9.2 #6)."""


class FakeTransport(ControlTransport):
    """In-memory transport recording every call in order (test double)."""

    def __init__(self) -> None:
        self._calls: list[Call] = []
        self.paused_scopes: list[str] = []
        self.limits: dict[str, int] = {}
        self.maintenance_deferred: bool = False
        self.rejections: list[str] = []
        self.notifications: list[str] = []
        self.backup_delegated: bool = False

    # -- ControlTransport ---------------------------------------------------
    def pause_downloads(self, scope: str) -> None:
        self._record("pause_downloads", (scope,))
        if scope not in self.paused_scopes:
            self.paused_scopes.append(scope)

    def resume_downloads(self, scope: str) -> None:
        self._record("resume_downloads", (scope,))
        if scope in self.paused_scopes:
            self.paused_scopes.remove(scope)
        self.limits.pop(scope, None)

    def limit_downloads(self, kbps: int, scope: str) -> None:
        self._record("limit_downloads", (kbps, scope))
        self.limits[scope] = kbps

    def defer_library_maintenance(self) -> None:
        self._record("defer_library_maintenance", ())
        self.maintenance_deferred = True

    def resume_library_maintenance(self) -> None:
        self._record("resume_library_maintenance", ())
        self.maintenance_deferred = False

    def delegate_backup_throttle(self) -> None:
        self._record("delegate_backup_throttle", ())
        self.backup_delegated = True

    def surface_rejection(self, detail: str) -> None:
        self._record("surface_rejection", (detail,))
        self.rejections.append(detail)

    def notify_admin(self, message: str) -> None:
        self._record("notify_admin", (message,))
        self.notifications.append(message)

    # -- introspection ------------------------------------------------------
    def _record(self, method: str, args: tuple) -> None:
        self._calls.append(Call(method=method, args=args))

    def call_log(self) -> tuple[Call, ...]:
        """Snapshot of every call, in the exact order it was issued."""
        return tuple(self._calls)


def _plan_download_classes(plan: ThrottlingPlan) -> tuple[str, ...]:
    classes: list[str] = []
    for step in plan.steps:
        if step.action == "throttle_pause_background_downloads":
            if step.workload_class and step.workload_class not in classes:
                classes.append(step.workload_class)
    return tuple(classes)


def apply_plan(
    plan: ThrottlingPlan,
    transport: ControlTransport,
    mapping: TransportMapping | None = None,
) -> tuple[Call, ...]:
    """Apply a validated plan to a transport; return the call log.

    Steps are executed in plan order (the validated §9.2 order).  The
    optional ``mapping`` decides limit-vs-pause for download steps and the
    rate applied; identical (plan, mapping) pairs always produce identical
    logs.
    """
    if not isinstance(plan, ThrottlingPlan):
        raise TransportError("apply_plan requires a ThrottlingPlan")
    mapping = mapping if mapping is not None else TransportMapping()
    for step in plan.steps:
        if step.action == "preserve_active_streams":
            continue  # §9.2 #1: a guarantee, never a control call
        if step.action == "throttle_pause_background_downloads":
            scope = step.workload_class or ""
            if mapping.downloads_command == "pause":
                transport.pause_downloads(scope)
            else:
                transport.limit_downloads(mapping.download_limit_kbps, scope)
        elif step.action == "defer_library_and_maintenance":
            transport.defer_library_maintenance()
        elif step.action == "throttle_non_critical_backup":
            transport.delegate_backup_throttle()
        elif step.action == "reject_new_streams":
            transport.surface_rejection(
                f"stream admission refused ({plan.outcome}); retry_advisable="
                f"{str(plan.retry_advisable).lower()}"
            )
        elif step.action == "notify_admin_sustained_pressure":
            transport.notify_admin(step.detail or "sustained pressure")
    return transport.call_log()


def apply_release(
    previous_plan: ThrottlingPlan, transport: ControlTransport
) -> tuple[Call, ...]:
    """Release what a previous plan throttled (pressure has cleared).

    Resume calls mirror the previous plan's throttled scopes in the same
    deterministic order; maintenance is resumed iff it was deferred.  A
    release never touches rejection/notify/backup-delegation records.
    """
    if not isinstance(previous_plan, ThrottlingPlan):
        raise TransportError("apply_release requires a ThrottlingPlan")
    deferred = any(
        step.action == "defer_library_and_maintenance"
        for step in previous_plan.steps
    )
    for workload_class in _plan_download_classes(previous_plan):
        transport.resume_downloads(workload_class)
    if deferred:
        transport.resume_library_maintenance()
    return transport.call_log()
