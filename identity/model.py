"""Pure data model for Olympus Mons identity and permissions (SPR1-A3-01).

Source of truth: ``docs/OLYMPUS_MONs_ARCHITECTURE.md`` §6 (Identity, users and
permissions).  Every capability in this module mirrors exactly one verbatim
cell of the §6 media-permission or backup-permission table.  The
``CAPABILITY_CELLS`` tuple is a complete, ordered transcription of both tables
(20 media cells, 18 backup cells) so that the test suite can cross-check this
model against the architecture text cell by cell.

Scope guard (brief SPR1-A3-01, risk class R1): this package models
AUTHORIZATION ONLY — no authentication, no sessions, no credentials, no
password logic and no secret handling of any kind.  Evaluation semantics live
in :mod:`identity.authorize`; explicit auditable grants for cross-user backup
access live in :mod:`identity.grants`.

Encodings that reproduce qualified §6 table cells:

* ``View system resource details`` → admin column ``Yes`` becomes
  ``view_system_resource_details``; general column ``Limited status only``
  becomes the distinct capability ``view_limited_system_status`` (the general
  user never receives the full-detail capability).
* ``Configure backup jobs`` → admin column ``Yes`` becomes
  ``configure_backup_jobs``; general column ``Limited device settings``
  becomes ``configure_own_device_backup_settings``.
* ``Manage shared folders`` → admin column ``Yes`` becomes
  ``manage_shared_folders``; general column ``Only assigned shares`` becomes
  ``access_assigned_shared_folders`` (§6 role text: the General Backup User
  "accesses only their own backup space and explicitly shared folders" — the
  cell is an access scope, not share administration).
* ``Access another user's files`` and ``Delete another user's data`` are
  granted to **no role**.  §6: "Administrative access to another user's
  private backup data must be explicit, logged and auditable.  Do not treat a
  generic administrator role as blanket consent to browse personal files."
  They are reachable only through an explicit, auditable
  :class:`identity.grants.BackupAccessGrant`.

Roles that §6 defines but gives no cells in either permission table
(``Platform Administrator``, ``Read-only Operator``) hold an empty capability
set in both service domains — deny-by-default.  This encoding choice and the
underlying ambiguity are recorded in ``identity/README.md`` as open questions
for A6 / Phase 5; they are deliberately not guessed here.
"""

from __future__ import annotations

import enum
from dataclasses import dataclass, field
from typing import Dict, FrozenSet, Mapping, Optional, Set, Tuple


class Domain(enum.Enum):
    """The two independently operated service domains (ARCHITECTURE §1, §6)."""

    MEDIA = "media"
    BACKUP = "backup"


class Role(enum.Enum):
    """The six roles exactly as named in ARCHITECTURE §6 (Roles)."""

    PLATFORM_ADMINISTRATOR = "platform_administrator"
    MEDIA_ADMINISTRATOR = "media_administrator"
    BACKUP_ADMINISTRATOR = "backup_administrator"
    GENERAL_MEDIA_USER = "general_media_user"
    GENERAL_BACKUP_USER = "general_backup_user"
    READ_ONLY_OPERATOR = "read_only_operator"


#: §6 role names, verbatim.  §6 writes "Read-only Operator (optional)"; the
#: parenthetical marks the role as optional, it is not part of the name.
ROLE_DISPLAY_NAMES: Mapping[Role, str] = {
    Role.PLATFORM_ADMINISTRATOR: "Platform Administrator",
    Role.MEDIA_ADMINISTRATOR: "Media Administrator",
    Role.BACKUP_ADMINISTRATOR: "Backup Administrator",
    Role.GENERAL_MEDIA_USER: "General Media User",
    Role.GENERAL_BACKUP_USER: "General Backup User",
    Role.READ_ONLY_OPERATOR: "Read-only Operator",
}

# ---------------------------------------------------------------------------
# Capability names (stable string identifiers; one per encoded §6 table cell)
# ---------------------------------------------------------------------------

# Media domain — from the §6 "Media permissions" table.
BROWSE_PERMITTED_LIBRARY = "browse_permitted_library"
STREAM = "stream"
PERSONAL_WATCH_HISTORY_AND_CONTINUE_WATCHING = (
    "personal_watch_history_and_continue_watching"
)
SUBMIT_MOVIE_SERIES_REQUEST = "submit_movie_series_request"
APPROVE_REQUESTS = "approve_requests"
MANAGE_DOWNLOAD_QUEUE = "manage_download_queue"
CHANGE_QUALITY_PROFILES = "change_quality_profiles"
DELETE_OR_MOVE_LIBRARY_FILES = "delete_or_move_library_files"
MANAGE_MEDIA_USERS = "manage_media_users"
VIEW_SYSTEM_RESOURCE_DETAILS = "view_system_resource_details"
VIEW_LIMITED_SYSTEM_STATUS = "view_limited_system_status"

# Backup domain — from the §6 "Backup permissions" table.
VIEW_OWN_FILES = "view_own_files"
UPLOAD_SYNC_OWN_FILES = "upload_sync_own_files"
RESTORE_OWN_FILES = "restore_own_files"
ACCESS_ANOTHER_USERS_FILES = "access_another_users_files"
MANAGE_QUOTAS_AND_RETENTION = "manage_quotas_and_retention"
CONFIGURE_BACKUP_JOBS = "configure_backup_jobs"
CONFIGURE_OWN_DEVICE_BACKUP_SETTINGS = "configure_own_device_backup_settings"
DELETE_ANOTHER_USERS_DATA = "delete_another_users_data"
VIEW_PHYSICAL_DRIVE_INVENTORY = "view_physical_drive_inventory"
MANAGE_SHARED_FOLDERS = "manage_shared_folders"
ACCESS_ASSIGNED_SHARED_FOLDERS = "access_assigned_shared_folders"


# ---------------------------------------------------------------------------
# Verbatim transcription of the §6 permission tables
# ---------------------------------------------------------------------------

#: ARCHITECTURE §6 normative sentence governing cross-user backup access.
CROSS_USER_GRANT_RULE = (
    "Administrative access to another user's private backup data must be "
    "explicit, logged and auditable. Do not treat a generic administrator "
    "role as blanket consent to browse personal files."
)


@dataclass(frozen=True)
class MatrixCell:
    """One verbatim cell of a §6 permission table and its encoding.

    ``row``, ``column`` and ``cell`` are transcribed verbatim from
    ARCHITECTURE §6.  ``column`` uses the table's own header text ("Admin"
    for the media table, "Backup admin" for the backup table, "General user"
    for both).  ``capability`` is the capability identifier that encodes this
    cell, or ``None`` when the cell is a plain "No" (nothing to grant).
    ``granted_roles`` lists the roles that hold ``capability`` **by role
    membership alone**.  ``requires_explicit_grant`` marks cells whose §6
    text ("Explicit audited permission", "Restricted, audited") makes the
    capability grant-gated rather than role-derived.
    """

    domain: Domain
    row: str
    column: str
    cell: str
    capability: Optional[str] = None
    granted_roles: FrozenSet[Role] = field(default_factory=frozenset)
    requires_explicit_grant: bool = False
    note: Optional[str] = None


MEDIA_CELLS: Tuple[MatrixCell, ...] = (
    # §6 "Media permissions" table, in table order.  Column headers verbatim.
    MatrixCell(Domain.MEDIA, "Browse permitted library", "Admin", "Yes",
               BROWSE_PERMITTED_LIBRARY, frozenset({Role.MEDIA_ADMINISTRATOR})),
    MatrixCell(Domain.MEDIA, "Browse permitted library", "General user", "Yes",
               BROWSE_PERMITTED_LIBRARY, frozenset({Role.GENERAL_MEDIA_USER})),
    MatrixCell(Domain.MEDIA, "Stream", "Admin", "Yes",
               STREAM, frozenset({Role.MEDIA_ADMINISTRATOR})),
    MatrixCell(Domain.MEDIA, "Stream", "General user", "Yes",
               STREAM, frozenset({Role.GENERAL_MEDIA_USER})),
    MatrixCell(Domain.MEDIA, "Personal watch history and continue watching",
               "Admin", "Yes",
               PERSONAL_WATCH_HISTORY_AND_CONTINUE_WATCHING,
               frozenset({Role.MEDIA_ADMINISTRATOR})),
    MatrixCell(Domain.MEDIA, "Personal watch history and continue watching",
               "General user", "Yes",
               PERSONAL_WATCH_HISTORY_AND_CONTINUE_WATCHING,
               frozenset({Role.GENERAL_MEDIA_USER})),
    MatrixCell(Domain.MEDIA, "Submit movie/series request", "Admin", "Yes",
               SUBMIT_MOVIE_SERIES_REQUEST,
               frozenset({Role.MEDIA_ADMINISTRATOR})),
    MatrixCell(Domain.MEDIA, "Submit movie/series request", "General user",
               "Yes", SUBMIT_MOVIE_SERIES_REQUEST,
               frozenset({Role.GENERAL_MEDIA_USER})),
    MatrixCell(Domain.MEDIA, "Approve requests", "Admin", "Yes",
               APPROVE_REQUESTS, frozenset({Role.MEDIA_ADMINISTRATOR})),
    MatrixCell(Domain.MEDIA, "Approve requests", "General user", "No"),
    MatrixCell(Domain.MEDIA, "Manage download queue", "Admin", "Yes",
               MANAGE_DOWNLOAD_QUEUE, frozenset({Role.MEDIA_ADMINISTRATOR})),
    MatrixCell(Domain.MEDIA, "Manage download queue", "General user", "No"),
    MatrixCell(Domain.MEDIA, "Change quality profiles", "Admin", "Yes",
               CHANGE_QUALITY_PROFILES,
               frozenset({Role.MEDIA_ADMINISTRATOR})),
    MatrixCell(Domain.MEDIA, "Change quality profiles", "General user", "No"),
    MatrixCell(Domain.MEDIA, "Delete or move library files", "Admin", "Yes",
               DELETE_OR_MOVE_LIBRARY_FILES,
               frozenset({Role.MEDIA_ADMINISTRATOR})),
    MatrixCell(Domain.MEDIA, "Delete or move library files", "General user",
               "No"),
    MatrixCell(Domain.MEDIA, "Manage media users", "Admin", "Yes",
               MANAGE_MEDIA_USERS, frozenset({Role.MEDIA_ADMINISTRATOR})),
    MatrixCell(Domain.MEDIA, "Manage media users", "General user", "No"),
    MatrixCell(Domain.MEDIA, "View system resource details", "Admin", "Yes",
               VIEW_SYSTEM_RESOURCE_DETAILS,
               frozenset({Role.MEDIA_ADMINISTRATOR})),
    MatrixCell(Domain.MEDIA, "View system resource details", "General user",
               "Limited status only", VIEW_LIMITED_SYSTEM_STATUS,
               frozenset({Role.GENERAL_MEDIA_USER}),
               note=("§6 general cell is 'Limited status only': a lesser view "
                     "than the admin's full details, encoded as a distinct "
                     "capability.  No implicit subsumption — see README "
                     "open question Q3.")),
)

BACKUP_CELLS: Tuple[MatrixCell, ...] = (
    # §6 "Backup permissions" table, in table order.  Column headers verbatim.
    MatrixCell(Domain.BACKUP, "View own files", "Backup admin", "Yes",
               VIEW_OWN_FILES, frozenset({Role.BACKUP_ADMINISTRATOR})),
    MatrixCell(Domain.BACKUP, "View own files", "General user", "Yes",
               VIEW_OWN_FILES, frozenset({Role.GENERAL_BACKUP_USER})),
    MatrixCell(Domain.BACKUP, "Upload/synchronize own files", "Backup admin",
               "Yes", UPLOAD_SYNC_OWN_FILES,
               frozenset({Role.BACKUP_ADMINISTRATOR})),
    MatrixCell(Domain.BACKUP, "Upload/synchronize own files", "General user",
               "Yes", UPLOAD_SYNC_OWN_FILES,
               frozenset({Role.GENERAL_BACKUP_USER})),
    MatrixCell(Domain.BACKUP, "Restore own files", "Backup admin", "Yes",
               RESTORE_OWN_FILES, frozenset({Role.BACKUP_ADMINISTRATOR})),
    MatrixCell(Domain.BACKUP, "Restore own files", "General user", "Yes",
               RESTORE_OWN_FILES, frozenset({Role.GENERAL_BACKUP_USER})),
    MatrixCell(Domain.BACKUP, "Access another user's files", "Backup admin",
               "Explicit audited permission", ACCESS_ANOTHER_USERS_FILES,
               frozenset(), requires_explicit_grant=True,
               note=("Never role-derived (brief SPR1-A3-01 criterion 4 and "
                     "§6 CROSS_USER_GRANT_RULE).  Reachable only via an "
                     "explicit, auditable BackupAccessGrant.")),
    MatrixCell(Domain.BACKUP, "Access another user's files", "General user",
               "No"),
    MatrixCell(Domain.BACKUP, "Manage quotas and retention", "Backup admin",
               "Yes", MANAGE_QUOTAS_AND_RETENTION,
               frozenset({Role.BACKUP_ADMINISTRATOR})),
    MatrixCell(Domain.BACKUP, "Manage quotas and retention", "General user",
               "No"),
    MatrixCell(Domain.BACKUP, "Configure backup jobs", "Backup admin", "Yes",
               CONFIGURE_BACKUP_JOBS,
               frozenset({Role.BACKUP_ADMINISTRATOR})),
    MatrixCell(Domain.BACKUP, "Configure backup jobs", "General user",
               "Limited device settings",
               CONFIGURE_OWN_DEVICE_BACKUP_SETTINGS,
               frozenset({Role.GENERAL_BACKUP_USER}),
               note=("§6 general cell is 'Limited device settings': the user "
                     "configures backup settings for their own devices only "
                     "(§6 role text: 'accesses only their own backup space').")),
    MatrixCell(Domain.BACKUP, "Delete another user's data", "Backup admin",
               "Restricted, audited", DELETE_ANOTHER_USERS_DATA,
               frozenset(), requires_explicit_grant=True,
               note=("Never role-derived.  'Restricted, audited' is not a "
                     "role grant: §6 CROSS_USER_GRANT_RULE applies to all "
                     "administrative access to another user's private backup "
                     "data, deletion included.")),
    MatrixCell(Domain.BACKUP, "Delete another user's data", "General user",
               "No"),
    MatrixCell(Domain.BACKUP, "View physical drive inventory", "Backup admin",
               "Yes", VIEW_PHYSICAL_DRIVE_INVENTORY,
               frozenset({Role.BACKUP_ADMINISTRATOR})),
    MatrixCell(Domain.BACKUP, "View physical drive inventory", "General user",
               "No"),
    MatrixCell(Domain.BACKUP, "Manage shared folders", "Backup admin", "Yes",
               MANAGE_SHARED_FOLDERS, frozenset({Role.BACKUP_ADMINISTRATOR})),
    MatrixCell(Domain.BACKUP, "Manage shared folders", "General user",
               "Only assigned shares", ACCESS_ASSIGNED_SHARED_FOLDERS,
               frozenset({Role.GENERAL_BACKUP_USER}),
               note=("§6 general cell is 'Only assigned shares'; the §6 role "
                     "text says the General Backup User 'accesses ... "
                     "explicitly shared folders' — encoded as an access "
                     "scope, not share administration.")),
)

#: Complete, ordered transcription of both §6 permission tables
#: (20 media cells + 18 backup cells).
CAPABILITY_CELLS: Tuple[MatrixCell, ...] = MEDIA_CELLS + BACKUP_CELLS


# ---------------------------------------------------------------------------
# Derived matrices (the cells above are the single source of truth)
# ---------------------------------------------------------------------------

def _role_capabilities(
    cells: Tuple[MatrixCell, ...],
) -> Mapping[Role, FrozenSet[str]]:
    matrix: Dict[Role, Set[str]] = {role: set() for role in Role}
    for cell in cells:
        if cell.capability is None:
            continue
        for role in cell.granted_roles:
            matrix[role].add(cell.capability)
    return {role: frozenset(caps) for role, caps in matrix.items()}


#: Capabilities each role holds in the media domain, by role membership only.
ROLE_MEDIA_CAPABILITIES = _role_capabilities(MEDIA_CELLS)

#: Capabilities each role holds in the backup domain, by role membership only.
ROLE_BACKUP_CAPABILITIES = _role_capabilities(BACKUP_CELLS)

#: Domain → role → capability set.  The two domains share no capabilities.
ROLE_CAPABILITIES: Mapping[Domain, Mapping[Role, FrozenSet[str]]] = {
    Domain.MEDIA: ROLE_MEDIA_CAPABILITIES,
    Domain.BACKUP: ROLE_BACKUP_CAPABILITIES,
}


def _domain_capabilities(cells: Tuple[MatrixCell, ...]) -> FrozenSet[str]:
    return frozenset(
        cell.capability for cell in cells if cell.capability is not None
    )


#: Every capability identifier defined for the media domain.
MEDIA_CAPABILITIES = _domain_capabilities(MEDIA_CELLS)

#: Every capability identifier defined for the backup domain.
BACKUP_CAPABILITIES = _domain_capabilities(BACKUP_CELLS)

#: All capability identifiers across both domains (the sets are disjoint).
ALL_CAPABILITIES = MEDIA_CAPABILITIES | BACKUP_CAPABILITIES

#: Backup capabilities that no role ever holds.  §6 CROSS_USER_GRANT_RULE:
#: access to another user's private backup data requires an explicit,
#: logged, auditable grant (identity/grants.py) — never role membership.
CROSS_USER_BACKUP_CAPABILITIES = frozenset(
    cell.capability
    for cell in BACKUP_CELLS
    if cell.capability is not None and cell.requires_explicit_grant
)
