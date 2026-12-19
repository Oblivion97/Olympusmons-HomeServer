"""Pure throttling planner for the media service group (SPR1-A4-02).

Bridges the admission Decision contract (``monitoring``, ARCHITECTURE §9.1)
to concrete, ordered service-level actions (§9.2/§9.3).  This module is PURE:
no I/O, no clocks, no imports from ``monitoring`` — it consumes the
DOCUMENTED Decision contract shapes (``monitoring/README.md`` §Decision
shape) duck-typed by attribute, so it stays stable while SPR1-A7-02 hardens
the ``monitoring`` package itself; it inherits those hardened behaviors
automatically once that task integrates (see ``media/README.md`` §6).

Contract (consumed, never recomputed):

* ``decision.outcome`` — ``allow`` | ``allow_with_warning`` |
  ``temporarily_reject`` (§9.1 closed outcome set).
* ``decision.recommended_actions`` — the §9.2 response, already ordered by
  the admission engine: preserve_active_streams →
  throttle_pause_background_downloads → defer_library_and_maintenance →
  throttle_non_critical_backup (only when backup policy permits AND a normal
  backup runs) → reject_new_streams (only when the outcome is a rejection) →
  notify_admin_sustained_pressure (only when sustained pressure is flagged).
* ``decision.alternative`` — optional ``direct_play`` / ``lower_bitrate``
  option (with ``max_bitrate_kbps``), surfaced to users, never forced.
* ``decision.retry_advisable`` — §9.1 "retain the request … suggest retry".
* workload priority — §9.3 as data (documented WorkloadPriorityPolicy shape:
  ``order`` is a SEQUENCE of the eight workload classes; A8-06 LOW-1: an
  unordered iterable such as a ``set`` is rejected, never coerced).

Output: a frozen, validated :class:`ThrottlingPlan` — data for the executor
(``media/transport.py`` maps plan steps onto transport calls; the real
qBittorrent/*arr wiring is Pi-gated deployment work).  Every plan is
validated: unknown actions, out-of-order actions, and order inputs that are
not sequences fail closed with :class:`ThrottlingError`.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Sequence

__all__ = [
    "CANONICAL_ACTION_ORDER",
    "PROTECTION_ACTIONS",
    "WORKLOAD_CLASSES",
    "ThrottlingError",
    "ThrottlingStep",
    "ThrottlingPlan",
    "validate_action_sequence",
    "normalize_priority_order",
    "build_throttling_plan",
]

#: §9.2 response steps in the section's exact order (documented in
#: monitoring/README.md §Decision shape; cross-checked against the live
#: ``monitoring`` package by tests/media/test_throttling_plan.py).
CANONICAL_ACTION_ORDER = (
    "preserve_active_streams",              # §9.2 #1
    "throttle_pause_background_downloads",  # §9.2 #2
    "defer_library_and_maintenance",        # §9.2 #3
    "throttle_non_critical_backup",         # §9.2 #4 (conditional)
    "reject_new_streams",                   # §9.2 #5 (rejection only)
    "notify_admin_sustained_pressure",      # §9.2 #6 (flagged only)
)

PROTECTION_ACTIONS = frozenset(CANONICAL_ACTION_ORDER)

#: §9.1 closed outcome set (AdmissionOutcome documented values).
VALID_OUTCOMES = ("allow", "allow_with_warning", "temporarily_reject")

#: §9.3 workload classes (documented WorkloadClass values, §9.3 order).
WORKLOAD_CLASSES = (
    "host_storage_safety",
    "existing_playback",
    "critical_backup",
    "new_playback_admission",
    "normal_backup",
    "media_downloads",
    "seeding",
    "maintenance",
)

#: Classes the §9.2 #2 step throttles/pauses, and the class deferred by §9.2 #3.
DOWNLOAD_CLASSES = ("media_downloads", "seeding")
MAINTENANCE_CLASS = "maintenance"
BACKUP_CLASS = "normal_backup"

# Workload class each §9.2 step addresses (for priority annotation).
_STEP_CLASS: dict[str, str | None] = {
    "preserve_active_streams": "existing_playback",
    "throttle_pause_background_downloads": None,  # expanded per download class
    "defer_library_and_maintenance": MAINTENANCE_CLASS,
    "throttle_non_critical_backup": BACKUP_CLASS,
    "reject_new_streams": "new_playback_admission",
    "notify_admin_sustained_pressure": None,
}


class ThrottlingError(ValueError):
    """A decision, action sequence or priority order violates the contract."""


def _value(item: object) -> str:
    """Normalize a documented str-enum member (or plain string) to its value."""
    return getattr(item, "value", item)  # type: ignore[return-value]


def _require_sequence(name: str, value: object) -> tuple:
    """Accept list/tuple only (A8-06 LOW-1: never coerce unordered iterables)."""
    if isinstance(value, tuple):
        return value
    if isinstance(value, list):
        return tuple(value)
    raise ThrottlingError(
        f"{name} must be a sequence (list/tuple); got {type(value).__name__} — "
        "unordered iterables such as sets are rejected, not coerced"
    )


@dataclass(frozen=True)
class ThrottlingStep:
    """One ordered plan step (§9.2 action scoped to a §9.3 workload class)."""

    action: str
    detail: str = ""
    workload_class: str | None = None
    priority_rank: int | None = None  # 1-based §9.3 rank (1 = most protected)


@dataclass(frozen=True)
class ThrottlingPlan:
    """Validated, ordered plan data for the throttling executor."""

    outcome: str
    steps: tuple[ThrottlingStep, ...] = ()
    alternative: object | None = None  # documented AlternativeOption or None
    retry_advisable: bool = False
    reason_codes: tuple[str, ...] = field(default=())

    def action_names(self) -> tuple[str, ...]:
        """The distinct §9.2 actions in plan order."""
        seen: list[str] = []
        for step in self.steps:
            if step.action not in seen:
                seen.append(step.action)
        return tuple(seen)

    def steps_for_class(self, workload_class: str) -> tuple[ThrottlingStep, ...]:
        return tuple(s for s in self.steps if s.workload_class == workload_class)


def validate_action_sequence(
    actions: Sequence[object], *, outcome: str
) -> tuple[str, ...]:
    """Validate §9.2 step ordering; return the normalized action values.

    The sequence must be a subsequence of :data:`CANONICAL_ACTION_ORDER`
    (steps may be legitimately absent, never reordered), may not repeat, and
    ``reject_new_streams`` is expressible only when the outcome is a
    rejection (§9.2 #5; monitoring's Decision already enforces this — the
    planner re-checks so a malformed duck-typed input cannot slip through).
    """
    normalized = tuple(_value(a) for a in _require_sequence("actions", actions))
    seen_rank = -1
    previous: str | None = None
    for action in normalized:
        if action not in PROTECTION_ACTIONS:
            raise ThrottlingError(
                f"unknown protection action {action!r}; valid actions: "
                + ", ".join(CANONICAL_ACTION_ORDER)
            )
        if action == previous:
            raise ThrottlingError(f"duplicated protection action {action!r}")
        rank = CANONICAL_ACTION_ORDER.index(action)
        if rank < seen_rank:
            raise ThrottlingError(
                f"out-of-order protection actions: {action!r} appears after "
                f"{previous!r}; the §9.2 order is "
                + " → ".join(CANONICAL_ACTION_ORDER)
            )
        seen_rank = rank
        previous = action
    if "reject_new_streams" in normalized and outcome != "temporarily_reject":
        raise ThrottlingError(
            "reject_new_streams is only expressible when the outcome is "
            f"temporarily_reject (outcome was {outcome!r})"
        )
    return normalized


def normalize_priority_order(policy: object) -> tuple[str, ...]:
    """Extract and validate the §9.3 priority order (most → least protected).

    Accepts a documented ``WorkloadPriorityPolicy``-like object (an ``order``
    sequence attribute) or a bare sequence of the eight workload classes.
    Sequences only — sets and other unordered iterables raise
    :class:`ThrottlingError` (A8-06 LOW-1).  The order must be a permutation
    of every §9.3 workload class exactly once.
    """
    raw = getattr(policy, "order", policy)
    entries = tuple(_value(item) for item in _require_sequence("priority order", raw))
    unknown = sorted(set(entries) - set(WORKLOAD_CLASSES))
    if unknown:
        raise ThrottlingError(
            "unknown workload classes in priority order: "
            + ", ".join(unknown)
            + "; valid classes: "
            + ", ".join(WORKLOAD_CLASSES)
        )
    if len(entries) != len(WORKLOAD_CLASSES) or set(entries) != set(WORKLOAD_CLASSES):
        raise ThrottlingError(
            "priority order must contain every §9.3 workload class exactly once"
        )
    return entries


def _expand_action(
    action: str, rank_of: dict[str, int], reason_codes: tuple[str, ...]
) -> tuple[ThrottlingStep, ...]:
    """Expand one §9.2 action into its ordered plan steps."""
    if action == "throttle_pause_background_downloads":
        # Deterministic yield order (§9.3): lowest priority first, so seeding
        # yields before media_downloads under the default policy.
        download_classes = sorted(
            DOWNLOAD_CLASSES, key=lambda wc: -rank_of[wc]
        )
        return tuple(
            ThrottlingStep(
                action=action,
                detail=f"yield {workload_class} under playback pressure (§9.2 #2, §9.3)",
                workload_class=workload_class,
                priority_rank=rank_of[workload_class],
            )
            for workload_class in download_classes
        )
    if action == "notify_admin_sustained_pressure":
        detail = "sustained pressure flagged by the caller (§9.2 #6)"
        if reason_codes:
            detail += f"; admission reasons: {', '.join(reason_codes)}"
        return (ThrottlingStep(action=action, detail=detail),)
    workload_class = _STEP_CLASS[action]
    detail = {
        "preserve_active_streams": "existing streams are never terminated (§9.2 #1)",
        "defer_library_and_maintenance": "postpone library scans/metadata jobs (§9.2 #3)",
        "throttle_non_critical_backup": (
            "delegate to the backup-domain policy layer (§9.2 #4; media "
            "transport never controls backup)"
        ),
        "reject_new_streams": "surface the admission refusal to the user (§9.2 #5)",
    }[action]
    rank = rank_of[workload_class] if workload_class in rank_of else None
    return (ThrottlingStep(action=action, detail=detail,
                           workload_class=workload_class, priority_rank=rank),)


def build_throttling_plan(
    decision: object, workload_priority: object | None = None
) -> ThrottlingPlan:
    """Build a validated :class:`ThrottlingPlan` from an admission Decision.

    ``decision`` must expose the documented Decision attributes (``outcome``,
    ``recommended_actions``, ``alternative``, ``retry_advisable``; ``reasons``
    optional).  ``workload_priority`` is optional; when given it must be the
    documented priority-policy shape (see :func:`normalize_priority_order`).
    Pure: identical inputs always produce an identical plan.
    """
    for attribute in ("outcome", "recommended_actions", "alternative",
                      "retry_advisable"):
        if not hasattr(decision, attribute):
            raise ThrottlingError(
                f"decision is missing the documented attribute {attribute!r} "
                "(monitoring/README.md §Decision shape)"
            )

    outcome = _value(decision.outcome)  # type: ignore[attr-defined]
    if outcome not in VALID_OUTCOMES:
        raise ThrottlingError(
            f"unknown admission outcome {outcome!r}; valid outcomes: "
            + ", ".join(VALID_OUTCOMES)
        )

    actions = validate_action_sequence(
        decision.recommended_actions,  # type: ignore[attr-defined]
        outcome=outcome,
    )

    order = normalize_priority_order(
        workload_priority if workload_priority is not None else WORKLOAD_CLASSES
    )
    rank_of = {workload_class: index + 1 for index, workload_class in enumerate(order)}

    reasons = getattr(decision, "reasons", ()) or ()
    reason_codes = tuple(
        getattr(r, "code", r) for r in _require_sequence("reasons", reasons)
    )

    steps: list[ThrottlingStep] = []
    for action in actions:
        steps.extend(_expand_action(action, rank_of, reason_codes))

    retry = decision.retry_advisable  # type: ignore[attr-defined]
    if not isinstance(retry, bool):
        raise ThrottlingError("retry_advisable must be a bool")

    return ThrottlingPlan(
        outcome=outcome,
        steps=tuple(steps),
        alternative=decision.alternative,  # type: ignore[attr-defined]
        retry_advisable=retry,
        reason_codes=reason_codes,
    )
