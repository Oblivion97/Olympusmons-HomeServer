"""Olympus Mons identity and permission model (SPR1-A3-01).

Published contract for the role/capability model and the deny-by-default
``is_allowed`` evaluation, consumed later by the auth service, the admin API
and the Phase 5 UI (A6).  Contracts are documented in ``identity/README.md``.

Scope (brief SPR1-A3-01, risk class R1): pure authorization logic and data
model only — **no** authentication, sessions, credentials, secrets or
password logic.  Standard library only; Python API surface ≤ 3.11; the
shared authorization core is serialized (AGENT_SYSTEM §6: one A3 task at a
time).

* ``model``     — the six roles (ARCHITECTURE §6), the two service domains,
                  and both §6 permission tables transcribed cell by cell.
* ``authorize`` — :func:`is_allowed` and introspection helpers, deny-by-default.
* ``grants``    — explicit, auditable, revocable grants for the two cross-user
                  backup capabilities; never implied by any role.
* ``sessions``  — the §6 session/device inventory and revocation substrate
                  (SPR2-A3-01): :class:`SessionRecord` + :class:`SessionStore`
                  on a dedicated ``session-schema`` v1 SQLite DB.  Session
                  validity gates AUTHENTICATION only; capability evaluation is
                  untouched.  No credential logic: the gateway supplies opaque
                  ids (see ``identity/README.md``, sessions section).
"""

from __future__ import annotations

from .authorize import (
    allowed_capabilities,
    coerce_domain,
    is_allowed,
    split_roles,
)
from .grants import (
    BackupAccessGrant,
    grant_allows,
    is_allowed_with_explicit_grants,
    is_well_formed_grant,
)
from .sessions import (
    AuditEvent,
    SESSION_SCHEMA_STATEMENTS,
    SESSION_SCHEMA_STAMP,
    SESSION_SCHEMA_VERSION,
    SessionExistsError,
    SessionInvalidError,
    SessionRecord,
    SessionSchemaError,
    SessionStore,
    SessionStoreError,
    SessionUnknownError,
    SessionValidationError,
)
from .model import (
    ACCESS_ANOTHER_USERS_FILES,
    ACCESS_ASSIGNED_SHARED_FOLDERS,
    ALL_CAPABILITIES,
    APPROVE_REQUESTS,
    BACKUP_CAPABILITIES,
    BACKUP_CELLS,
    BROWSE_PERMITTED_LIBRARY,
    CAPABILITY_CELLS,
    CHANGE_QUALITY_PROFILES,
    CONFIGURE_BACKUP_JOBS,
    CONFIGURE_OWN_DEVICE_BACKUP_SETTINGS,
    CROSS_USER_BACKUP_CAPABILITIES,
    CROSS_USER_GRANT_RULE,
    DELETE_ANOTHER_USERS_DATA,
    DELETE_OR_MOVE_LIBRARY_FILES,
    Domain,
    MANAGE_DOWNLOAD_QUEUE,
    MANAGE_MEDIA_USERS,
    MANAGE_QUOTAS_AND_RETENTION,
    MANAGE_SHARED_FOLDERS,
    MEDIA_CAPABILITIES,
    MEDIA_CELLS,
    PERSONAL_WATCH_HISTORY_AND_CONTINUE_WATCHING,
    RESTORE_OWN_FILES,
    ROLE_BACKUP_CAPABILITIES,
    ROLE_CAPABILITIES,
    ROLE_DISPLAY_NAMES,
    ROLE_MEDIA_CAPABILITIES,
    Role,
    STREAM,
    SUBMIT_MOVIE_SERIES_REQUEST,
    UPLOAD_SYNC_OWN_FILES,
    VIEW_LIMITED_SYSTEM_STATUS,
    VIEW_OWN_FILES,
    VIEW_PHYSICAL_DRIVE_INVENTORY,
    VIEW_SYSTEM_RESOURCE_DETAILS,
    MatrixCell,
)

__version__ = "0.1.0"

__all__ = [
    "__version__",
    # authorize
    "allowed_capabilities",
    "coerce_domain",
    "is_allowed",
    "split_roles",
    # grants
    "BackupAccessGrant",
    "grant_allows",
    "is_allowed_with_explicit_grants",
    "is_well_formed_grant",
    # sessions (SPR2-A3-01)
    "AuditEvent",
    "SESSION_SCHEMA_STATEMENTS",
    "SESSION_SCHEMA_STAMP",
    "SESSION_SCHEMA_VERSION",
    "SessionExistsError",
    "SessionInvalidError",
    "SessionRecord",
    "SessionSchemaError",
    "SessionStore",
    "SessionStoreError",
    "SessionUnknownError",
    "SessionValidationError",
    # model — enums
    "Domain",
    "Role",
    "MatrixCell",
    # model — capability constants (media)
    "BROWSE_PERMITTED_LIBRARY",
    "STREAM",
    "PERSONAL_WATCH_HISTORY_AND_CONTINUE_WATCHING",
    "SUBMIT_MOVIE_SERIES_REQUEST",
    "APPROVE_REQUESTS",
    "MANAGE_DOWNLOAD_QUEUE",
    "CHANGE_QUALITY_PROFILES",
    "DELETE_OR_MOVE_LIBRARY_FILES",
    "MANAGE_MEDIA_USERS",
    "VIEW_SYSTEM_RESOURCE_DETAILS",
    "VIEW_LIMITED_SYSTEM_STATUS",
    # model — capability constants (backup)
    "VIEW_OWN_FILES",
    "UPLOAD_SYNC_OWN_FILES",
    "RESTORE_OWN_FILES",
    "ACCESS_ANOTHER_USERS_FILES",
    "MANAGE_QUOTAS_AND_RETENTION",
    "CONFIGURE_BACKUP_JOBS",
    "CONFIGURE_OWN_DEVICE_BACKUP_SETTINGS",
    "DELETE_ANOTHER_USERS_DATA",
    "VIEW_PHYSICAL_DRIVE_INVENTORY",
    "MANAGE_SHARED_FOLDERS",
    "ACCESS_ASSIGNED_SHARED_FOLDERS",
    # model — matrices and cell transcription
    "ALL_CAPABILITIES",
    "BACKUP_CAPABILITIES",
    "BACKUP_CELLS",
    "CAPABILITY_CELLS",
    "CROSS_USER_BACKUP_CAPABILITIES",
    "CROSS_USER_GRANT_RULE",
    "MEDIA_CAPABILITIES",
    "MEDIA_CELLS",
    "ROLE_BACKUP_CAPABILITIES",
    "ROLE_CAPABILITIES",
    "ROLE_DISPLAY_NAMES",
    "ROLE_MEDIA_CAPABILITIES",
]
