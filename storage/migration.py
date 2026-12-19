"""Migration preflight (ARCHITECTURE §7.10; brief SPR2-A2-01 deliverable 3).

Pure preflight for copying data between two registered volumes.  The
preflight NEVER touches the filesystem: the item manifest is caller-supplied
data (from a future §7.7 file-inventory task or an admin selection), the
capacity check reuses the allocation model's math (``usable = capacity −
reserve``, sums of integers, no floats), and the output is a frozen plan
object.

Workflow contract (§7.10, transactional from the user's perspective):

1. :meth:`MigrationPreflight.plan` — preflight capacity + identity and
   return an ordered copy plan with its verification policy (file count +
   size ALWAYS; checksums for critical items when the flag requires them).
2. The actual copy/verify is executed by a future, separately reviewed
   migration service consuming this plan.
3. :meth:`MigrationPreflight.approve_source_deletion` — ONLY after a plan
   exists, ONLY with explicit approval attribution, and only when the plan
   demands checksum verification for critical items, may the plan grow a
   :class:`SourceDeletionAction`.

**Source deletion is never representable without an explicit approval token.**
:class:`SourceDeletionAction` is guarded by a module-private token (mirroring
the backup package's ``PruneAction`` pattern): any direct construction raises
:class:`SourceDeletionNotAllowed`.  The action is DATA ONLY — no deletion
executor exists in this package, and turning it into filesystem changes is a
separate, owner-gated R3 step (AGENT_SYSTEM §2 rule 3).  §7.10 step 8 ("delete
source only after explicit approval and successful verification") is why
approval additionally RE-VERIFIES the plan against the CURRENT registry state
before it is granted.
"""

from __future__ import annotations

import posixpath
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from typing import Optional, Sequence, Tuple

from .allocation import CapacityViolation
from .registry import StorageRegistry

__all__ = [
    "MigrationItem",
    "MigrationPlan",
    "MigrationPreflight",
    "MigrationPreflightError",
    "SourceDeletionAction",
    "SourceDeletionNotAllowed",
    "VerificationPolicy",
]


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _parse_utc_timestamp(value, field: str, reason: str = "invalid_approval") -> datetime:
    if not isinstance(value, str) or not value.strip():
        raise MigrationPreflightError(
            reason, f"{field} must be a non-empty ISO-8601 timestamp string"
        )
    try:
        parsed = datetime.fromisoformat(value.strip())
    except ValueError as exc:
        raise MigrationPreflightError(
            reason, f"{field} is not a valid ISO-8601 timestamp: {value!r}"
        ) from exc
    if parsed.tzinfo is None:
        raise MigrationPreflightError(
            reason, f"{field} must carry a timezone offset: {value!r}"
        )
    return parsed


def _validate_rel_path(rel_path, field: str = "rel_path") -> str:
    """Canonical relative POSIX path (mirrors the backup rel-path guard)."""
    if not isinstance(rel_path, str) or not rel_path.strip():
        raise MigrationPreflightError("invalid_item", f"{field} must be a non-empty string")
    raw = rel_path.strip()
    if "\\" in raw:
        raise MigrationPreflightError(
            "invalid_item", f"{field} must be a POSIX path (backslash found): {raw!r}"
        )
    if raw.startswith("/"):
        raise MigrationPreflightError(
            "invalid_item", f"{field} must be relative to the volume root: {raw!r}"
        )
    if ".." in raw.split("/"):
        raise MigrationPreflightError(
            "invalid_item", f"{field} must not contain '..': {raw!r}"
        )
    if posixpath.normpath(raw) != raw or raw == ".":
        raise MigrationPreflightError(
            "invalid_item",
            f"{field} must be a normalized relative path (no '.', no trailing "
            f"slash, no empty segments): {raw!r}",
        )
    return raw


@dataclass(frozen=True)
class MigrationItem:
    """One file to copy (pure caller-supplied input — never scanned here).

    Attributes:
        rel_path: File path relative to the volume root (canonical: no
            leading ``/``, no ``..``, no ``.`` segments, POSIX separators).
        size_bytes: File size in bytes (``>= 0``).
        critical: Critical data flag (drives the checksum verification
            policy).
        checksum: Declared checksum of the source file (opaque string, e.g.
            ``"sha256:..."``) — required for critical items when the
            preflight's ``require_checksums_for_critical`` flag is set.
    """

    rel_path: str
    size_bytes: int
    critical: bool = False
    checksum: Optional[str] = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "rel_path", _validate_rel_path(self.rel_path))
        if not isinstance(self.size_bytes, int) or isinstance(self.size_bytes, bool):
            raise MigrationPreflightError(
                "invalid_item", "size_bytes must be an integer"
            )
        if self.size_bytes < 0:
            raise MigrationPreflightError(
                "invalid_item", "size_bytes must be >= 0"
            )
        if not isinstance(self.critical, bool):
            raise MigrationPreflightError("invalid_item", "critical must be a bool")
        if self.checksum is not None and (
            not isinstance(self.checksum, str) or not self.checksum.strip()
        ):
            raise MigrationPreflightError(
                "invalid_item", "checksum must be a non-empty string or None"
            )

    def to_dict(self) -> dict:
        return {
            "rel_path": self.rel_path,
            "size_bytes": self.size_bytes,
            "critical": self.critical,
            "checksum": self.checksum,
        }


@dataclass(frozen=True)
class VerificationPolicy:
    """What the executing migration service MUST verify after copying.

    ``count_and_size`` is structurally always ``True`` (§7.10 step 4: file
    count and size are the non-negotiable minimum).  ``checksum_critical``
    records whether critical items require checksum verification.
    """

    count_and_size: bool = True
    checksum_critical: bool = True

    def __post_init__(self) -> None:
        if self.count_and_size is not True:
            raise MigrationPreflightError(
                "invalid_verification",
                "count_and_size verification cannot be disabled (§7.10)",
            )
        if not isinstance(self.checksum_critical, bool):
            raise MigrationPreflightError(
                "invalid_verification", "checksum_critical must be a bool"
            )

    def to_dict(self) -> dict:
        return {
            "count_and_size": self.count_and_size,
            "checksum_critical": self.checksum_critical,
        }


#: Module-private authorization token: a SourceDeletionAction is literally
#: not representable outside MigrationPreflight.approve_source_deletion()
#: (mirrors the backup package's PruneAction token pattern).
_SOURCE_DELETION_TOKEN = object()


@dataclass(frozen=True)
class SourceDeletionAction:
    """An approved representation of source deletion — DATA ONLY.

    Construction is guarded: ``authorization`` must be the module-private
    token held only by :meth:`MigrationPreflight.approve_source_deletion`.
    No deletion executor exists in this package; executing this action is a
    separate, owner-gated R3 step for a future migration service (§7.10
    step 8 — only after successful verification).
    """

    authorization: object
    source_key: str
    target_key: str
    item_count: int
    total_bytes: int
    plan_created_by: str
    plan_created_at: str
    approved_by: str
    approved_at: str
    reason: str

    def __post_init__(self) -> None:
        if self.authorization is not _SOURCE_DELETION_TOKEN:
            raise SourceDeletionNotAllowed(
                "SourceDeletionAction instances can only be created by "
                "MigrationPreflight.approve_source_deletion() with explicit "
                "approval attribution (fail closed: without an approval-token "
                "object, source deletion is not representable — §7.10)"
            )

    def to_dict(self) -> dict:
        """JSON-serializable form; never includes the private token."""
        return {
            "source_key": self.source_key,
            "target_key": self.target_key,
            "item_count": self.item_count,
            "total_bytes": self.total_bytes,
            "plan_created_by": self.plan_created_by,
            "plan_created_at": self.plan_created_at,
            "approved_by": self.approved_by,
            "approved_at": self.approved_at,
            "reason": self.reason,
        }


@dataclass(frozen=True)
class MigrationPlan:
    """An ordered copy plan (frozen; consumed by a future migration service).

    Attributes:
        source_key / target_key: Stable volume keys (distinct, registered).
        items: Ordered copy list — order is caller-controlled and preserved.
        item_count / total_bytes: Verified against ``items`` at construction.
        verification: The verification policy the executor must apply.
        reserve_bytes: Operational headroom the plan keeps free on the target.
        created_by / created_at: Preflight attribution (audit).
        source_deletion: ``None`` unless
            :meth:`MigrationPreflight.approve_source_deletion` explicitly
            attached an approved :class:`SourceDeletionAction`.
        note: Free-text note (audited).
    """

    source_key: str
    target_key: str
    items: Tuple[MigrationItem, ...]
    item_count: int
    total_bytes: int
    verification: VerificationPolicy
    reserve_bytes: int
    created_by: str
    created_at: str
    source_deletion: Optional[SourceDeletionAction] = None
    note: str = ""

    def __post_init__(self) -> None:
        if not isinstance(self.items, tuple) or not all(
            isinstance(item, MigrationItem) for item in self.items
        ):
            raise MigrationPreflightError(
                "invalid_plan", "items must be a tuple of MigrationItem"
            )
        if self.item_count != len(self.items):
            raise MigrationPreflightError(
                "invalid_plan", "item_count does not match the item list"
            )
        if self.total_bytes != sum(item.size_bytes for item in self.items):
            raise MigrationPreflightError(
                "invalid_plan", "total_bytes does not match the item list"
            )
        if not isinstance(self.verification, VerificationPolicy):
            raise MigrationPreflightError(
                "invalid_plan", "verification must be a VerificationPolicy"
            )
        if not isinstance(self.reserve_bytes, int) or isinstance(
            self.reserve_bytes, bool
        ) or self.reserve_bytes < 0:
            raise MigrationPreflightError(
                "invalid_plan", "reserve_bytes must be a non-negative integer"
            )
        if not isinstance(self.created_by, str) or not self.created_by.strip():
            raise MigrationPreflightError("invalid_plan", "created_by is required")
        _parse_utc_timestamp(self.created_at, "created_at", reason="invalid_plan")
        if self.source_deletion is not None and not isinstance(
            self.source_deletion, SourceDeletionAction
        ):
            raise MigrationPreflightError(
                "invalid_plan",
                "source_deletion must be a SourceDeletionAction or None",
            )

    def to_dict(self) -> dict:
        return {
            "source_key": self.source_key,
            "target_key": self.target_key,
            "items": [item.to_dict() for item in self.items],
            "item_count": self.item_count,
            "total_bytes": self.total_bytes,
            "verification": self.verification.to_dict(),
            "reserve_bytes": self.reserve_bytes,
            "created_by": self.created_by,
            "created_at": self.created_at,
            "source_deletion": (
                self.source_deletion.to_dict() if self.source_deletion else None
            ),
            "note": self.note,
        }


class MigrationPreflightError(Exception):
    """A preflight (or approval) rejection — fail closed, with a
    machine-readable ``reason`` code and a human-readable detail."""

    def __init__(self, reason: str, detail: str) -> None:
        super().__init__(f"{reason}: {detail}")
        self.reason = reason
        self.detail = detail


class SourceDeletionNotAllowed(MigrationPreflightError):
    """Source deletion was represented without the explicit approval token."""

    def __init__(self, detail: str) -> None:
        super().__init__("source_deletion_not_allowed", detail)


class MigrationPreflight:
    """Preflight engine over the volume registry (read-only + audit writes).

    The preflight performs NO filesystem I/O.  Its only side effects are
    ``migration`` audit events in the volume registry.
    """

    def __init__(self, registry: StorageRegistry) -> None:
        if not isinstance(registry, StorageRegistry):
            raise TypeError("registry must be a StorageRegistry")
        self._registry = registry

    # ---------------------------------------------------------------- plan

    def plan(
        self,
        *,
        source_key: str,
        target_key: str,
        items: Sequence[MigrationItem],
        actor: str,
        reserve_bytes: int = 0,
        require_checksums_for_critical: bool = True,
        note: str = "",
    ) -> MigrationPlan:
        """Preflight and return an ordered copy plan (never with deletion).

        Identity checks (§7.10 step 1-2): both volumes registered, distinct
        stable keys, both in state ``registered``.  Capacity check: target
        usable (allocation model: capacity − registry reserve) must cover
        Σ item sizes + ``reserve_bytes`` — inclusive at the boundary.  When
        ``require_checksums_for_critical`` is set (default), every critical
        item must declare a checksum or the preflight refuses.
        """
        items = tuple(items)
        if not items:
            raise MigrationPreflightError(
                "empty_selection", "migration needs at least one item"
            )
        seen = set()
        for item in items:
            if not isinstance(item, MigrationItem):
                raise MigrationPreflightError(
                    "invalid_item", "items must contain only MigrationItem values"
                )
            if item.rel_path in seen:
                raise MigrationPreflightError(
                    "duplicate_item", f"item {item.rel_path!r} appears twice"
                )
            seen.add(item.rel_path)
        if not isinstance(reserve_bytes, int) or isinstance(reserve_bytes, bool) \
                or reserve_bytes < 0:
            raise MigrationPreflightError(
                "invalid_reserve", "reserve_bytes must be a non-negative integer"
            )
        if not isinstance(source_key, str) or not source_key.strip():
            raise MigrationPreflightError("invalid_source", "source_key is required")
        if not isinstance(target_key, str) or not target_key.strip():
            raise MigrationPreflightError("invalid_target", "target_key is required")
        source = self._registry.find_by_key(source_key)
        if source is None:
            raise MigrationPreflightError(
                "unknown_source_volume",
                f"no volume with key {source_key!r} is registered",
            )
        target = self._registry.find_by_key(target_key)
        if target is None:
            raise MigrationPreflightError(
                "unknown_target_volume",
                f"no volume with key {target_key!r} is registered",
            )
        if source_key == target_key:
            raise MigrationPreflightError(
                "same_volume",
                "source and target are the same volume; migration between "
                "drives requires two distinct volumes",
            )
        if source.state != "registered":
            raise MigrationPreflightError(
                "source_state_not_permitted",
                f"source volume state is {source.state!r}; migration requires "
                "state 'registered'",
            )
        if target.state != "registered":
            raise MigrationPreflightError(
                "target_state_not_permitted",
                f"target volume state is {target.state!r}; migration requires "
                "state 'registered'",
            )
        # Capacity: reuse the allocation model's math via the registry's
        # authoritative summary (usable = capacity − reserved; unknown
        # capacity raises → fail closed).  A NULL persisted capacity is
        # refused up front (the registry read cannot even summarize it).
        if target.capacity_bytes is None:
            raise MigrationPreflightError(
                "unknown_target_capacity",
                "target usable capacity is unknown; refusing migration "
                "preflight (fail closed)",
            )
        try:
            summary = self._registry.allocation_summary(target_key)
        except CapacityViolation as exc:
            # F-5 (SPR2-A8-01): a CapacityViolation on a READ means the
            # persisted data itself violates the sum-of-budgets invariant
            # (registry corruption) — that is not "unknown capacity"; label
            # it precisely (still fail closed).
            raise MigrationPreflightError(
                "target_allocation_inconsistent",
                f"target allocation summary violates the registry invariant "
                f"(persisted data may be corrupt — refusing, fail closed): {exc}",
            ) from exc
        except TypeError as exc:
            # Defensive: the summary could not be built from the persisted
            # row at all (e.g. unreadable capacity) — treat as unknown.
            raise MigrationPreflightError(
                "unknown_target_capacity",
                f"target usable capacity is unknown; refusing migration "
                f"preflight ({exc})",
            ) from exc
        total_bytes = sum(item.size_bytes for item in items)
        required = total_bytes + reserve_bytes
        if required > summary.unallocated_bytes:
            raise MigrationPreflightError(
                "insufficient_capacity",
                f"target needs {required} B (Σ sizes {total_bytes} B + reserve "
                f"{reserve_bytes} B) but only {summary.unallocated_bytes} B are "
                f"unallocated (capacity {summary.capacity_bytes} B − registry "
                f"reserve {summary.reserved_bytes} B − budgets "
                f"{summary.total_budget} B)",
            )
        verification = VerificationPolicy(
            count_and_size=True,
            checksum_critical=bool(require_checksums_for_critical),
        )
        if require_checksums_for_critical:
            missing = [
                item.rel_path
                for item in items
                if item.critical and not item.checksum
            ]
            if missing:
                raise MigrationPreflightError(
                    "missing_checksum",
                    "critical items without a declared checksum: "
                    f"{missing} (checksum verification required)",
                )
        plan = MigrationPlan(
            source_key=source_key,
            target_key=target_key,
            items=items,
            item_count=len(items),
            total_bytes=total_bytes,
            verification=verification,
            reserve_bytes=reserve_bytes,
            created_by=actor,
            created_at=_now_iso(),
            source_deletion=None,
            note=note or "",
        )
        self._registry.record_event(
            actor=actor,
            category="migration",
            event="migration_plan_created",
            volume_id=source.id,
            details={"plan": plan.to_dict()},
        )
        return plan

    # ---------------------------------------------------- source deletion

    def approve_source_deletion(
        self,
        plan: MigrationPlan,
        *,
        approved_by: str,
        approved_at: str,
        reason: str = "",
        actor: Optional[str] = None,
    ) -> MigrationPlan:
        """Attach an approved :class:`SourceDeletionAction` to a plan.

        Fail-closed gates (§7.10 step 8 — deletion only after explicit
        approval AND successful verification):

        * the plan's verification policy must demand checksum verification
          for critical items (count+size alone is never enough to approve
          deleting source data);
        * approval attribution is mandatory (``approved_by``, tz-aware
          ``approved_at``);
        * the plan is RE-VERIFIED against the CURRENT registry state (both
          volumes still registered, still distinct, still ``registered``,
          capacity still sufficient) — a stale plan must never earn a
          deletion approval;
        * a plan can be approved once (immutability: a new frozen plan is
          returned; the original is unchanged).

        The returned action is DATA ONLY: this package ships no deletion
        executor, and executing it remains an owner-gated R3 step.
        """
        if not isinstance(plan, MigrationPlan):
            raise MigrationPreflightError(
                "invalid_plan", "approve_source_deletion expects a MigrationPlan"
            )
        if plan.source_deletion is not None:
            raise MigrationPreflightError(
                "already_approved",
                f"plan created {plan.created_at} already carries a source "
                "deletion approval; plan a fresh migration to change it",
            )
        if not plan.verification.checksum_critical:
            raise MigrationPreflightError(
                "checksum_verification_required",
                "source deletion approval requires the plan to verify "
                "checksums for critical items (§7.10: delete only after "
                "successful verification); re-plan with "
                "require_checksums_for_critical=True",
            )
        if not isinstance(approved_by, str) or not approved_by.strip():
            raise MigrationPreflightError(
                "invalid_approval", "approved_by is required (explicit approval)"
            )
        _parse_utc_timestamp(approved_at, "approved_at")
        self._reverify_plan(plan)
        action = SourceDeletionAction(
            authorization=_SOURCE_DELETION_TOKEN,
            source_key=plan.source_key,
            target_key=plan.target_key,
            item_count=plan.item_count,
            total_bytes=plan.total_bytes,
            plan_created_by=plan.created_by,
            plan_created_at=plan.created_at,
            approved_by=approved_by.strip(),
            approved_at=approved_at,
            reason=reason or "",
        )
        approved_plan = replace(plan, source_deletion=action)
        source = self._registry.find_by_key(plan.source_key)
        self._registry.record_event(
            actor=actor or approved_by,
            category="migration",
            event="migration_source_deletion_approved",
            volume_id=source.id if source else None,
            details={
                "action": action.to_dict(),
                "plan_created_at": plan.created_at,
            },
        )
        return approved_plan

    # ----------------------------------------------------------- internals

    def _reverify_plan(self, plan: MigrationPlan) -> None:
        """Re-run identity + capacity preflight for a plan being approved."""
        source = self._registry.find_by_key(plan.source_key)
        if source is None:
            raise MigrationPreflightError(
                "unknown_source_volume",
                "source volume is no longer registered; refusing approval",
            )
        target = self._registry.find_by_key(plan.target_key)
        if target is None:
            raise MigrationPreflightError(
                "unknown_target_volume",
                "target volume is no longer registered; refusing approval",
            )
        if plan.source_key == plan.target_key:
            raise MigrationPreflightError(
                "same_volume", "source and target must be distinct volumes"
            )
        if source.state != "registered":
            raise MigrationPreflightError(
                "source_state_not_permitted",
                f"source volume state is {source.state!r}; refusing approval",
            )
        if target.state != "registered":
            raise MigrationPreflightError(
                "target_state_not_permitted",
                f"target volume state is {target.state!r}; refusing approval",
            )
        if target.capacity_bytes is None:
            raise MigrationPreflightError(
                "unknown_target_capacity",
                "target usable capacity is unknown; refusing approval "
                "(fail closed)",
            )
        try:
            summary = self._registry.allocation_summary(plan.target_key)
        except CapacityViolation as exc:
            # F-5 (SPR2-A8-01): persisted invariant violation (possible
            # corruption) is not "unknown capacity" — precise label, still
            # fail closed.
            raise MigrationPreflightError(
                "target_allocation_inconsistent",
                f"target allocation summary violates the registry invariant "
                f"(persisted data may be corrupt — refusing approval, fail "
                f"closed): {exc}",
            ) from exc
        except TypeError as exc:
            raise MigrationPreflightError(
                "unknown_target_capacity",
                f"target usable capacity is unknown; refusing approval ({exc})",
            ) from exc
        required = plan.total_bytes + plan.reserve_bytes
        if required > summary.unallocated_bytes:
            raise MigrationPreflightError(
                "insufficient_capacity",
                f"target now offers {summary.unallocated_bytes} B unallocated "
                f"but the plan needs {required} B; refusing approval of the "
                "stale plan",
            )
