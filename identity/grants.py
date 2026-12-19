"""Explicit, auditable grants for cross-user backup access (SPR1-A3-01).

ARCHITECTURE §6 ("Backup permissions" table and the normative sentence
beneath it):

> Administrative access to another user's private backup data must be
> explicit, logged and auditable.  Do not treat a generic administrator role
> as blanket consent to browse personal files.

Brief SPR1-A3-01 acceptance criterion 4 makes the encoding binding: neither
capability (``access_another_users_files``, ``delete_another_users_data``) is
derived from any role — not from Backup Administrator, not from Platform
Administrator, not from all roles combined.  They are reachable only through
an explicit :class:`BackupAccessGrant`, which is ordinary (non-secret) data:
a recorded, revocable decision by an administrator, carrying its own audit
attribution (``grant_id``, ``issued_by``, ``issued_at``, ``reason``).

This module stays pure like the rest of the package: it evaluates grants, it
does not store, serialize, authenticate or log them.  Writing the audit
trail, enforcing time windows and rendering grant records in the admin UI
are Phase 5 / auth-service responsibilities (open questions in
``identity/README.md``).

Evaluation here is **total**, exactly like :func:`identity.authorize.is_allowed`:
no input shape raises.  Type-foreign entries in the ``grants`` iterable are
ignored (deny-contributing) and a non-iterable ``grants`` argument denies
(review finding M-1, fixed in SPR1-A3-02).
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from typing import FrozenSet, Optional

from .authorize import RolesInput, coerce_domain, is_allowed
from .model import CROSS_USER_BACKUP_CAPABILITIES, Domain

__all__ = [
    "BackupAccessGrant",
    "grant_allows",
    "is_well_formed_grant",
    "is_allowed_with_explicit_grants",
]


@dataclass(frozen=True)
class BackupAccessGrant:
    """An explicit, revocable, auditable backup-access permission.

    Attributes:
        grant_id: Caller-supplied unique identifier (e.g. a UUID issued by
            the auth service).  The pure core never generates identifiers.
        subject_user: The user who may act under this grant.
        data_owner_user: The user whose private backup space is addressed.
        capabilities: Subset of
            :data:`identity.model.CROSS_USER_BACKUP_CAPABILITIES`.  Anything
            else listed here is inert: :func:`grant_allows` only ever
            matches cross-user backup capabilities.
        issued_by: Identity of the administrator who approved the grant
            (audit attribution; opaque to evaluation).
        issued_at: Creation timestamp as an opaque ISO-8601 string.  Kept as
            data only — the pure core performs no clock reads, so validity
            windows remain a caller concern (README open question Q4).
        reason: Human-readable justification recorded for the audit trail.
        revoked: Revocation flag.  A revoked grant allows nothing.  Revocation
            is record state, not malformedness (L-1, review SPR1-A8-05): a
            revoked grant remains well formed (``is_well_formed_grant``) but
            is inert — :func:`grant_allows` denies it.
    """

    grant_id: str
    subject_user: str
    data_owner_user: str
    capabilities: FrozenSet[str]
    issued_by: str
    issued_at: str
    reason: str
    revoked: bool = False


def grant_allows(
    grant: BackupAccessGrant,
    *,
    subject_user: str,
    data_owner_user: str,
    capability: str,
) -> bool:
    """Does this single grant authorize the exact cross-user request?

    True only when the grant is not revoked, addresses exactly this
    ``subject_user`` and ``data_owner_user``, explicitly lists ``capability``,
    and ``capability`` is one of
    :data:`identity.model.CROSS_USER_BACKUP_CAPABILITIES`.  A grant never
    applies to the owner's own data (own-data access is role territory) and
    never reaches outside the backup domain.

    Totality (M-1, review SPR1-A8-05): a type-foreign ``grant`` (anything
    that is not a :class:`BackupAccessGrant`, e.g. a deserialized JSON row)
    or a non-string ``capability`` denies — evaluation never raises.
    """
    if not isinstance(grant, BackupAccessGrant):
        return False
    if not isinstance(capability, str):
        return False
    if grant.revoked:
        return False
    if capability not in CROSS_USER_BACKUP_CAPABILITIES:
        return False
    if not isinstance(subject_user, str) or not isinstance(data_owner_user, str):
        return False
    if subject_user == data_owner_user:
        return False
    if grant.subject_user != subject_user:
        return False
    if grant.data_owner_user != data_owner_user:
        return False
    return capability in grant.capabilities


def is_well_formed_grant(grant: BackupAccessGrant) -> bool:
    """Structural check for persisted grant records (deny-by-default).

    A grant is well formed when every text field is a non-empty string, it
    lists at least one capability, every listed capability is a cross-user
    backup capability, and subject and data owner differ.  Revocation is
    legitimate record state, not malformedness (L-1, review SPR1-A8-05): a
    revoked grant is well formed but inert — :func:`grant_allows` denies it,
    so revocation updates remain storable records.

    A type-foreign ``grant`` (anything that is not a
    :class:`BackupAccessGrant`) is not well formed and never raises
    (M-1, review SPR1-A8-05).  Malformed grants fail closed in evaluation
    anyway; this check exists so the auth service can reject bad records at
    write time instead of silently storing a grant that can never match.
    """
    if not isinstance(grant, BackupAccessGrant):
        return False
    for text in (
        grant.grant_id,
        grant.subject_user,
        grant.data_owner_user,
        grant.issued_by,
        grant.issued_at,
        grant.reason,
    ):
        if not isinstance(text, str) or not text:
            return False
    if not grant.capabilities:
        return False
    if not grant.capabilities <= CROSS_USER_BACKUP_CAPABILITIES:
        return False
    return grant.subject_user != grant.data_owner_user


def is_allowed_with_explicit_grants(
    roles: RolesInput,
    grants: Optional[Iterable[BackupAccessGrant]],
    *,
    domain: object,
    capability: object,
    subject_user: Optional[str],
    data_owner_user: Optional[str],
) -> bool:
    """Combined decision: role-derived OR explicit-grant-derived access.

    The single evaluation entry point the auth service should use wherever
    cross-user backup access is in play.  ``True`` only if:

    * the role path allows it (:func:`identity.authorize.is_allowed`) — for
      the two cross-user capabilities this is impossible by construction; or
    * the grant path allows it: ``domain`` is the backup domain,
      ``capability`` is a cross-user backup capability, ``subject_user`` and
      ``data_owner_user`` are non-empty and different, and at least one
      non-revoked grant in ``grants`` matches exactly.

    Everything else — unknown inputs, wrong domain, own data addressed via a
    cross-user capability, revoked or non-matching grants — denies.

    Totality (M-1, review SPR1-A8-05): type-foreign entries inside the
    ``grants`` iterable are ignored for evaluation (deny-contributing, like
    unknown role entries), a non-iterable ``grants`` argument denies, and no
    input shape raises — the same never-raises contract as
    :func:`identity.authorize.is_allowed`.
    """
    if is_allowed(roles, domain, capability):
        return True

    if coerce_domain(domain) != Domain.BACKUP:
        return False
    if not isinstance(capability, str):
        return False
    if capability not in CROSS_USER_BACKUP_CAPABILITIES:
        return False
    if (
        not isinstance(subject_user, str)
        or not subject_user
        or not isinstance(data_owner_user, str)
        or not data_owner_user
        or subject_user == data_owner_user
    ):
        return False
    candidates = grants if isinstance(grants, Iterable) else ()
    for grant in candidates:
        if grant_allows(
            grant,
            subject_user=subject_user,
            data_owner_user=data_owner_user,
            capability=capability,
        ):
            return True
    return False
