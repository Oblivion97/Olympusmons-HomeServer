"""Deny-by-default authorization evaluation (SPR1-A3-01).

Published contract consumed later by the auth service, the admin API and the
Phase 5 UI (brief SPR1-A3-01).  The core is :func:`is_allowed` — a pure
function over roles, domain and capability.  It contains no authentication,
no sessions, no credential or secret handling; it performs no I/O and reads
no clock, so identical inputs always produce identical outputs.

Evaluation semantics (normative, mirrored in ``identity/README.md``):

1.  **Deny by default, always.**  Unknown roles, unknown domains, unknown
    capabilities, empty inputs and wrong types are denied — never raise,
    never guess.
2.  **Domain coercion.**  ``domain`` is accepted as a
    :class:`identity.model.Domain` or its exact lowercase value
    (``"media"`` / ``"backup"``); anything else — including different casing
    or a host/platform domain, which ARCHITECTURE §6 defines no capability
    table for — denies.
3.  **Capability coercion.**  ``capability`` must be a :class:`str`;
    anything else denies.
4.  **Role coercion.**  ``roles`` accepts a single
    :class:`identity.model.Role`, a single role id string
    (``"media_administrator"``) or a single verbatim §6 display name string
    (``"Media Administrator"``, case-sensitive), or any iterable of these.
    Duplicates are harmless.  Entries that match nothing are **ignored for
    evaluation** (they contribute no capabilities) and are reported by
    :func:`split_roles` so a caller or the admin UI can surface the
    configuration mistake without weakening the deny-by-default default.
5.  **Multi-role union.**  A person may hold multiple roles (ARCHITECTURE
    §6); the allowed set is the union of the held roles' capability sets for
    the requested domain.  Roles never inherit from each other, and the two
    domains never bleed into each other.
6.  **No implicit anything.**  Holding a "full" capability does not imply its
    "limited" variant and vice versa (each §6 cell is its own capability);
    the cross-user backup capabilities are in no role's set at all — they
    require an explicit, auditable grant (``identity/grants.py``).
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import FrozenSet, Optional, Set, Tuple, Union

from .model import Domain, Role, ROLE_CAPABILITIES, ROLE_DISPLAY_NAMES

__all__ = ["is_allowed", "allowed_capabilities", "split_roles", "coerce_domain"]

#: Acceptable shapes of the ``roles`` argument of :func:`is_allowed`.
RolesInput = Union[Role, str, Iterable[Union[Role, str]], None]

_ROLE_ALIASES = {role.value: role for role in Role}
_ROLE_ALIASES.update(
    {display: role for role, display in ROLE_DISPLAY_NAMES.items()}
)


def split_roles(
    roles: RolesInput,
) -> Tuple[FrozenSet[Role], FrozenSet[str]]:
    """Split role input into known roles and unrecognized entries.

    Returns ``(known, unknown)``.  ``known`` is the set of resolved
    :class:`~identity.model.Role` values; ``unknown`` collects every entry
    that matched no role id or display name (as strings).  ``None`` and
    empty inputs yield two empty sets.  Unknown entries never grant
    anything; this helper exists so callers and the admin UI can detect
    typos in persisted role assignments.
    """
    if roles is None:
        return frozenset(), frozenset()
    if isinstance(roles, (Role, str)):
        candidates: Tuple[object, ...] = (roles,)
    elif isinstance(roles, Iterable):
        candidates = tuple(roles)
    else:
        candidates = (roles,)

    known: Set[Role] = set()
    unknown: Set[str] = set()
    for item in candidates:
        if isinstance(item, Role):
            known.add(item)
        elif isinstance(item, str):
            resolved = _ROLE_ALIASES.get(item)
            if resolved is None:
                unknown.add(item)
            else:
                known.add(resolved)
        else:
            unknown.add(str(item))
    return frozenset(known), frozenset(unknown)


def coerce_domain(domain: object) -> Optional[Domain]:
    """Resolve a domain input to :class:`~identity.model.Domain`.

    Accepts a :class:`~identity.model.Domain` or its exact lowercase value
    string (``"media"`` / ``"backup"``).  Returns ``None`` for every other
    input — different casing, empty strings, or a host/platform domain (§6
    defines no capability table for one).  Callers treat ``None`` as deny.
    """
    if isinstance(domain, Domain):
        return domain
    if isinstance(domain, str):
        for candidate in Domain:
            if candidate.value == domain:
                return candidate
    return None


def is_allowed(roles: RolesInput, domain: object, capability: object) -> bool:
    """May a holder of ``roles`` exercise ``capability`` in ``domain``?

    Pure, deny-by-default authorization decision per ARCHITECTURE §6.  See
    the module docstring for the exact evaluation semantics.  Unknown roles,
    domains or capabilities — and the two cross-user backup capabilities
    (:data:`identity.model.CROSS_USER_BACKUP_CAPABILITIES`) — always deny;
    the latter require an explicit, auditable grant via
    :func:`identity.grants.is_allowed_with_explicit_grants`.
    """
    resolved_domain = coerce_domain(domain)
    if resolved_domain is None:
        return False
    if not isinstance(capability, str):
        return False
    known, _ = split_roles(roles)
    matrix = ROLE_CAPABILITIES[resolved_domain]
    held: Set[str] = set()
    for role in known:
        held |= matrix[role]
    return capability in held


def allowed_capabilities(
    roles: RolesInput, domain: object
) -> FrozenSet[str]:
    """Capabilities ``roles`` hold in ``domain`` (empty when nothing).

    Introspection counterpart of :func:`is_allowed` for the admin UI: an
    empty result means the role set grants nothing in that domain.  Unknown
    domains yield the empty set.
    """
    resolved_domain = coerce_domain(domain)
    if resolved_domain is None:
        return frozenset()
    known, _ = split_roles(roles)
    matrix = ROLE_CAPABILITIES[resolved_domain]
    held: Set[str] = set()
    for role in known:
        held |= matrix[role]
    return frozenset(held)
