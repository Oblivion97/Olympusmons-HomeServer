"""Logical allocation model (ARCHITECTURE §7.3, §20).

Each registered volume carries three logical budgets:

* **Media** budget,
* **Backup** budget,
* **Unallocated** capacity (derived, never stored: ``capacity − reserve − sum(budgets)``).

Invariant (hard, enforced by :func:`validate_allocation` and by the registry):

    sum(Media, Backup budgets) <= usable capacity − reserve
    i.e. sum(budgets) + reserve <= capacity_bytes

All amounts are integers in bytes.  No floats.  Unknown capacity refuses all
budget changes (fail closed).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Mapping

__all__ = [
    "DOMAIN_BACKUP",
    "DOMAIN_MEDIA",
    "AllocationSummary",
    "CapacityViolation",
    "build_summary",
    "compute_unallocated",
    "validate_allocation",
]

DOMAIN_MEDIA = "media"
DOMAIN_BACKUP = "backup"
DOMAINS = (DOMAIN_MEDIA, DOMAIN_BACKUP)


class CapacityViolation(Exception):
    """An allocation would violate the sum-of-budgets invariant."""


@dataclass(frozen=True)
class AllocationSummary:
    """Immutable snapshot of one volume's logical allocation state."""

    capacity_bytes: int
    reserved_bytes: int
    media_budget: int
    backup_budget: int
    total_budget: int
    usable_bytes: int
    unallocated_bytes: int

    def budget_for(self, domain: str) -> int:
        if domain == DOMAIN_MEDIA:
            return self.media_budget
        if domain == DOMAIN_BACKUP:
            return self.backup_budget
        raise ValueError(f"unknown allocation domain: {domain!r}")


def validate_allocation(
    capacity_bytes,
    reserved_bytes,
    budgets: Mapping[str, int],
) -> None:
    """Validate the sum-of-budgets invariant; raise on violation.

    ``budgets`` maps domain → budget bytes.  Unknown domains are rejected
    (fail closed).  ``capacity_bytes`` must be a positive integer; ``None``
    capacity (unknown) raises :class:`CapacityViolation`.
    """
    if capacity_bytes is None:
        raise CapacityViolation("usable capacity is unknown; refusing all budget changes")
    if not isinstance(capacity_bytes, int) or isinstance(capacity_bytes, bool):
        raise ValueError("capacity_bytes must be an integer")
    if capacity_bytes <= 0:
        raise ValueError("capacity_bytes must be positive")
    if not isinstance(reserved_bytes, int) or isinstance(reserved_bytes, bool):
        raise ValueError("reserved_bytes must be an integer")
    if reserved_bytes < 0:
        raise ValueError("reserved_bytes must be >= 0")
    total_budget = 0
    for domain, amount in budgets.items():
        if domain not in DOMAINS:
            raise ValueError(f"unknown allocation domain: {domain!r}")
        if not isinstance(amount, int) or isinstance(amount, bool):
            raise ValueError(f"budget for {domain!r} must be an integer")
        if amount < 0:
            raise ValueError(f"budget for {domain!r} must be >= 0")
        total_budget += amount
    usable = capacity_bytes - reserved_bytes
    if total_budget > usable:
        raise CapacityViolation(
            f"sum of budgets ({total_budget} B) exceeds usable capacity "
            f"({usable} B = {capacity_bytes} B capacity − {reserved_bytes} B reserve)"
        )


def compute_unallocated(
    capacity_bytes,
    reserved_bytes,
    budgets: Mapping[str, int],
) -> int:
    """Unallocated capacity = capacity − reserve − sum(budgets)."""
    validate_allocation(capacity_bytes, reserved_bytes, budgets)
    total_budget = sum(int(amount) for amount in budgets.values())
    return capacity_bytes - reserved_bytes - total_budget


def build_summary(
    capacity_bytes,
    reserved_bytes,
    budgets: Mapping[str, int],
) -> AllocationSummary:
    """Build an :class:`AllocationSummary` after validating the invariant."""
    validate_allocation(capacity_bytes, reserved_bytes, budgets)
    media = int(budgets.get(DOMAIN_MEDIA, 0))
    backup = int(budgets.get(DOMAIN_BACKUP, 0))
    return AllocationSummary(
        capacity_bytes=capacity_bytes,
        reserved_bytes=reserved_bytes,
        media_budget=media,
        backup_budget=backup,
        total_budget=media + backup,
        usable_bytes=capacity_bytes - reserved_bytes,
        unallocated_bytes=capacity_bytes - reserved_bytes - (media + backup),
    )
