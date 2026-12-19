"""Pure policy model for the Olympus Mons backup service (SPR1-A5-01).

Owner: A5 Backup & Recovery Engineer. Source of truth: ARCHITECTURE §10
(backup features, safety, 3-2-1), §6 (backup permissions matrix), §11.1
(service isolation); role rules in agents/roles/A5-backup-recovery-engineer.md.

This module is a **pure model**: no I/O, no clock reads, no subprocesses, no
network, no persistence. It holds the per-user quota / retention policy DATA
and the fail-closed planning logic for version pruning, and nothing else.
Timestamps are opaque ISO-8601 strings supplied by the caller ("now" included)
so evaluation stays deterministic and unit-testable on any host — the same
purity contract as the identity core (identity/README.md §5 item 7).

Fail-closed invariants encoded here (brief SPR1-A5-01, ARCHITECTURE §10.2,
AGENT_SYSTEM §2 rule 3 — backup pruning is R3, owner-only):

1. **No retention policy object ⇒ no prune action is representable.**
   ``plan_pruning(None, ...)`` raises :class:`PruningNotAllowed`; a
   :class:`PruneAction` cannot be constructed outside
   :func:`plan_pruning` (module-private authorization token). This package
   contains **no delete executor at all** — the planner only *computes* an
   auditable action list; executing any of it is a separate, owner-gated R3
   step that does not exist in this repository.
2. **Retention policies must be explicitly approved at construction.**
   :class:`RetentionPolicy` cannot exist without ``approved_by``,
   ``approved_at`` (opaque ISO-8601) and a human-readable ``reason`` —
   mirroring the explicit-auditable-grant pattern of identity/grants.py.
3. **The last known-good versions are structurally unprunable.**
   ``keep_last_versions >= 1`` is enforced at validation; only archived
   (``.stversions``) copies are ever candidates — the live synced copy is
   never a prune candidate.
4. **Source deletions are never silently propagated.** A server-side
   receive-only folder (the backup destination, Syncthing docs "folder
   types": receive-only is for "backup destinations") MUST carry file
   versioning (:class:`VersioningStrategy`); a remote deletion then moves
   the previous copy into ``.stversions`` instead of destroying it
   (Syncthing docs "file versioning": "Versioning applies to changes
   received from other devices"). Bidirectional deletion (a policy where a
   source deletion is allowed to remove the protected copy too) is
   representable ONLY with an explicit ``bidirectional_deletion_opt_in``
   flag — ARCHITECTURE §10.2: "unless the user explicitly selects a
   bidirectional deletion policy".
5. **Fail-closed versioning defaults keep everything forever.** The default
   strategies use ``cleanoutDays = 0`` / ``maxAge = 0`` ("Zero means to
   keep forever" — Syncthing versioning docs) and disabled periodic
   cleanup. Automatic version cleanup starts only when an approved
   :class:`RetentionPolicy` is recorded by a Backup Administrator (§6
   capability ``manage_quotas_and_retention`` — a role capability, held by
   the Backup Administrator; not grantable to general users).

Quota semantics: a user without a :class:`UserBackupPolicy` is simply not
provisioned — no directory, no share, no sync folder, nothing to quota or
prune (fail closed by absence). ``quota_bytes`` is a required positive
integer; "unlimited" is deliberately not representable.

Cross-contract paths: per-user areas live at
``<BACKUP_ROOT>/users/<username>`` — :func:`user_root` is the single source
of that layout and is kept consistent with backup/compose.yaml (the
``users/`` bind) and backup/smb.conf.template (the ``[backup]`` share
``path = __BACKUP_ROOT__/users/%u``); the test suite asserts the agreement.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Dict, Mapping, Optional, Tuple

__all__ = [
    "BACKUP_USERS_DIRNAME",
    "DEVICE_CLASS_PC",
    "DEVICE_CLASS_PHONE",
    "FOLDER_TYPE_RECEIVE_ONLY",
    "FOLDER_TYPE_SEND_ONLY",
    "FOLDER_TYPE_SEND_RECEIVE",
    "RECOMMENDED_DEVICE_FOLDER_TYPE",
    "VERSIONING_EXTERNAL",
    "VERSIONING_NONE",
    "VERSIONING_SIMPLE",
    "VERSIONING_STAGGERED",
    "VERSIONING_TRASHCAN",
    "FolderPolicy",
    "PolicyError",
    "PruneCandidate",
    "PruneAction",
    "PruningNotAllowed",
    "RetentionPolicy",
    "UserBackupPolicy",
    "VersioningStrategy",
    "default_versioning_for",
    "plan_pruning",
    "user_root",
    "user_folder_path",
]

# ---------------------------------------------------------------------------
# Layout constants (single source of truth for the per-user backup tree)
# ---------------------------------------------------------------------------

#: Directory under BACKUP_ROOT holding one private area per user. Compose
#: binds ``${BACKUP_ROOT}/users`` into the Syncthing container and the Samba
#: template exposes ``__BACKUP_ROOT__/users/%u`` — all three must agree.
BACKUP_USERS_DIRNAME = "users"

_DEVICE_CLASS_RE = re.compile(r"^[a-z][a-z0-9_-]{0,31}$")
_USERNAME_RE = re.compile(r"^[a-z_][a-z0-9_-]{0,31}$")

#: Usernames that may never own a backup area. ``guest`` is reserved so a
#: guest account cannot exist even by accident (ARCHITECTURE §6/§14: no
#: guest access, no exceptions); platform service accounts do not sync.
RESERVED_USERNAMES = frozenset({"guest", "nobody", "root", "administrator"})


class PolicyError(ValueError):
    """A policy object was malformed or an operation was not authorized."""


class PruningNotAllowed(PolicyError):
    """Pruning was requested without an approved retention policy object.

    Fail-closed by design (ARCHITECTURE §10.2; AGENT_SYSTEM §2 rule 3):
    without an explicit, approved policy there is no authorized deletion,
    and this model refuses to represent one.
    """


# ---------------------------------------------------------------------------
# Versioning strategy (Syncthing file versioning, docs.syncthing.net)
# ---------------------------------------------------------------------------

#: versioning.type values per the Syncthing documentation ("File Versioning",
#: https://docs.syncthing.net/users/versioning.html): ``trashcan``, ``simple``,
#: ``staggered``, ``external``; empty = versioning disabled.
VERSIONING_TRASHCAN = "trashcan"
VERSIONING_SIMPLE = "simple"
VERSIONING_STAGGERED = "staggered"
VERSIONING_EXTERNAL = "external"
VERSIONING_NONE = ""

_VERSIONING_TYPES = frozenset(
    {VERSIONING_TRASHCAN, VERSIONING_SIMPLE, VERSIONING_STAGGERED,
     VERSIONING_EXTERNAL, VERSIONING_NONE}
)


@dataclass(frozen=True)
class VersioningStrategy:
    """A Syncthing per-folder file-versioning configuration (pure data).

    Attributes:
        versioning_type: One of the five documented strategies (constants
            above; ``""`` disables versioning — refused for backup folders
            by :class:`FolderPolicy`).
        cleanout_days: ``cleanoutDays`` — days a trashed/replaced version
            stays in the versions area. **0 keeps everything forever**
            (documented Syncthing semantics) — the fail-closed default.
            Applies to trashcan and simple.
        keep_versions: ``keep`` — number of old versions kept per file
            (simple only). ``None`` = no per-file limit (no version is
            deleted for being "too many") — the fail-closed default.
        max_age_days: ``maxAge`` (in days) — maximum age of a kept version
            (staggered only). **0 keeps versions forever** — the fail-closed
            default. NOTE: upstream Syncthing docs are ambiguous about the
            CONFIG-level unit (prose: days; config reference: seconds) — the
            Phase 8 config emitter must resolve it on the Pi before writing
            any non-zero value (backup/README.md §5.2).
        versions_path: ``fsPath`` — where versions are stored; empty means
            the default ``.stversions`` folder inside the synced folder,
            which keeps the restore surface visible through the user's own
            SMB share.
        cleanup_interval_s: ``cleanupIntervalS`` — period of the version
            cleanup sweep. **0 disables periodic cleaning** — the fail-closed
            default: no sweep runs unless an approved retention policy
            exists to justify one.
        external_command: command for the ``external`` strategy (required
            only for that strategy; treated as untrusted input by Syncthing).
    """

    versioning_type: str
    cleanout_days: int = 0
    keep_versions: Optional[int] = None
    max_age_days: int = 0
    versions_path: str = ""
    cleanup_interval_s: int = 0
    external_command: str = ""

    def __post_init__(self) -> None:
        if self.versioning_type not in _VERSIONING_TYPES:
            raise PolicyError(
                f"unknown versioning type {self.versioning_type!r}; expected "
                f"one of {sorted(t for t in _VERSIONING_TYPES if t)}"
                " (Syncthing file-versioning types)"
            )
        _require_non_negative_int("cleanout_days", self.cleanout_days)
        _require_non_negative_int("max_age_days", self.max_age_days)
        _require_non_negative_int("cleanup_interval_s", self.cleanup_interval_s)
        if self.keep_versions is not None:
            _require_positive_int("keep_versions", self.keep_versions)
        if self.versioning_type == VERSIONING_EXTERNAL and not self.external_command:
            raise PolicyError(
                "external versioning requires external_command (Syncthing "
                "runs it to archive the replaced version)"
            )
        if self.versioning_type != VERSIONING_EXTERNAL and self.external_command:
            raise PolicyError(
                "external_command is only valid for the 'external' strategy"
            )
        if self.versioning_type not in (VERSIONING_TRASHCAN, VERSIONING_SIMPLE):
            if self.cleanout_days != 0:
                raise PolicyError(
                    "cleanout_days applies to 'trashcan'/'simple' only"
                )
        if self.versioning_type != VERSIONING_SIMPLE and self.keep_versions is not None:
            raise PolicyError("keep_versions applies to 'simple' only")
        if self.versioning_type != VERSIONING_STAGGERED and self.max_age_days != 0:
            raise PolicyError("max_age_days applies to 'staggered' only")

    @property
    def keeps_everything_forever(self) -> bool:
        """True when no automatic version deletion is configured at all.

        This is the fail-closed posture: no expiry, no per-file cap, no
        periodic cleanup sweep. True unless an approved retention decision
        changed the parameters (see RetentionPolicy / plan_pruning).
        """
        if self.versioning_type == VERSIONING_NONE:
            return False  # no versioning: deletions are NOT archived at all
        if self.versioning_type == VERSIONING_EXTERNAL:
            return False  # an external command may delete; not provably safe
        if self.cleanout_days != 0 or self.cleanup_interval_s != 0:
            return False
        if self.versioning_type == VERSIONING_SIMPLE and self.keep_versions is not None:
            return False  # a per-file cap deletes surplus versions
        if self.versioning_type == VERSIONING_STAGGERED and self.max_age_days != 0:
            return False
        return True


def default_versioning_for(device_class: str) -> VersioningStrategy:
    """The fail-closed default versioning strategy for a device class.

    * Phone media folders (:data:`DEVICE_CLASS_PHONE`): ``trashcan`` — every
      photo/replace/delete arriving from the device moves the previous copy
      into ``.stversions`` and nothing is ever auto-cleaned.
    * PC folders (:data:`DEVICE_CLASS_PC`): ``staggered`` — a rich
      time-graduated version history (per Syncthing docs) with
      ``maxAge = 0`` ("keep forever").

    Both keep every archived version forever; an approved RetentionPolicy is
    the only way retention bounds may be introduced later.
    """
    if device_class == DEVICE_CLASS_PHONE:
        return VersioningStrategy(versioning_type=VERSIONING_TRASHCAN)
    if device_class == DEVICE_CLASS_PC:
        return VersioningStrategy(versioning_type=VERSIONING_STAGGERED)
    raise PolicyError(
        f"unknown device_class {device_class!r}; expected "
        f"'{DEVICE_CLASS_PHONE}' or '{DEVICE_CLASS_PC}'"
    )


# ---------------------------------------------------------------------------
# Folder and user policies
# ---------------------------------------------------------------------------

#: Device classes.
DEVICE_CLASS_PHONE = "phone"
DEVICE_CLASS_PC = "pc"

#: Syncthing server-side folder types (docs.syncthing.net "Folder Types").
#: The backup destination folder on the server defaults to ``receive_only``
#: ("useful for replication mirrors, backup destinations, or other cases
#: where no local modifications are expected or allowed").
FOLDER_TYPE_SEND_RECEIVE = "send_receive"
FOLDER_TYPE_SEND_ONLY = "send_only"
FOLDER_TYPE_RECEIVE_ONLY = "receive_only"

_FOLDER_TYPES = frozenset(
    {FOLDER_TYPE_SEND_RECEIVE, FOLDER_TYPE_SEND_ONLY, FOLDER_TYPE_RECEIVE_ONLY}
)

#: Recommended folder type on the DEVICE side (not the server): phones are
#: send-only so server-side changes never modify the device; PCs sync
#: bidirectionally so users' edits replicate, with the server receive-only +
#: versioned as the protection layer.
RECOMMENDED_DEVICE_FOLDER_TYPE: Mapping[str, str] = {
    DEVICE_CLASS_PHONE: FOLDER_TYPE_SEND_ONLY,
    DEVICE_CLASS_PC: FOLDER_TYPE_SEND_RECEIVE,
}

_REL_PATH_RE = re.compile(r"^[^/\\][^\\]*$")


def _validate_rel_path(rel_path: object, field_name: str) -> None:
    """Traversal guards shared by EVERY rel_path input in this module.

    One source of truth for the invariant FolderPolicy, PruneCandidate and
    the exported :func:`user_folder_path` helper all enforce (review
    SPR1-A8-09 finding L2): reject absolute paths, backslashes, and empty,
    blank, ``.`` or ``..`` components, so no caller can bypass validation
    through a different entry point. Non-blank components may contain
    spaces (legitimate folder names such as ``my photos`` still resolve).
    """
    if not isinstance(rel_path, str) or not rel_path:
        raise PolicyError(f"{field_name} must be a non-empty string")
    if not _REL_PATH_RE.match(rel_path):
        raise PolicyError(
            f"{field_name} {rel_path!r} is not a safe relative path "
            "(no leading slash, no backslashes, no '..' segments allowed)"
        )
    for part in rel_path.split("/"):
        if part == "" or not part.strip() or part.strip() in (".", ".."):
            raise PolicyError(
                f"{field_name} {rel_path!r} must not contain empty, blank, "
                "'.' or '..' segments"
            )


@dataclass(frozen=True)
class FolderPolicy:
    """Server-side policy for ONE synced folder of one user (pure data).

    Attributes:
        name: Stable folder label (e.g. ``"phone-photos"``).
        device_class: ``"phone"`` or ``"pc"`` — selects the documented
            versioning case and the recommended device-side folder type.
        rel_path: Folder path relative to the user's backup root
            (``<BACKUP_ROOT>/users/<user>/<rel_path>``); must not escape it
            (no ``..``, no absolute paths).
        server_folder_type: Syncthing folder type configured on the SERVER.
            Defaults to ``receive_only`` — the backup destination never
            pushes its own state to devices and flags local drift for
            review instead of distributing it.
        versioning: The per-folder file-versioning strategy. REQUIRED for
            receive-only backup folders: a device-side deletion then lands
            the previous copy in ``.stversions`` instead of destroying it
            (ARCHITECTURE §10.2 — no silent propagation of source
            deletions).
        bidirectional_deletion_opt_in: True only when the user EXPLICITLY
            selected a bidirectional deletion policy (§10.2). Such a folder
            must be send-receive (both directions apply, deletions
            included) and the opt-in is recorded as deliberate user choice.
    """

    name: str
    device_class: str
    rel_path: str
    server_folder_type: str = FOLDER_TYPE_RECEIVE_ONLY
    versioning: VersioningStrategy = field(
        default_factory=lambda: VersioningStrategy(versioning_type=VERSIONING_TRASHCAN)
    )
    bidirectional_deletion_opt_in: bool = False

    def __post_init__(self) -> None:
        if not isinstance(self.name, str) or not self.name.strip():
            raise PolicyError("FolderPolicy.name must be a non-empty string")
        if self.device_class not in (DEVICE_CLASS_PHONE, DEVICE_CLASS_PC):
            raise PolicyError(
                f"device_class must be '{DEVICE_CLASS_PHONE}' or "
                f"'{DEVICE_CLASS_PC}', got {self.device_class!r}"
            )
        _validate_rel_path(self.rel_path, "rel_path")
        if self.server_folder_type not in _FOLDER_TYPES:
            raise PolicyError(
                f"unknown server_folder_type {self.server_folder_type!r}"
            )
        if not isinstance(self.versioning, VersioningStrategy):
            raise PolicyError("versioning must be a VersioningStrategy")
        # --- Deletion-protection encoding (§10.2) ---
        if self.server_folder_type == FOLDER_TYPE_RECEIVE_ONLY:
            if self.versioning.versioning_type == VERSIONING_NONE:
                raise PolicyError(
                    "a receive-only backup folder MUST have file versioning "
                    "enabled: without it a device-side deletion would "
                    "destroy the only protected copy (ARCHITECTURE §10.2)"
                )
        if self.bidirectional_deletion_opt_in:
            if self.server_folder_type != FOLDER_TYPE_SEND_RECEIVE:
                raise PolicyError(
                    "bidirectional deletion opt-in requires the send_receive "
                    "folder type (both directions apply, deletions included)"
                )
            if self.versioning.versioning_type == VERSIONING_NONE:
                raise PolicyError(
                    "bidirectional deletion opt-in must still record a "
                    "versioning strategy (use keeps_everything_forever "
                    "strategies so deletions stay recoverable)"
                )

    @property
    def recommended_device_folder_type(self) -> str:
        """The folder type recommended on the DEVICE (phone/PC) side."""
        return RECOMMENDED_DEVICE_FOLDER_TYPE[self.device_class]


@dataclass(frozen=True)
class UserBackupPolicy:
    """Per-user backup policy: quota + folders (pure data).

    A user without a policy object is not provisioned — no backup area, no
    share, no sync folder exists (fail closed by absence). Constructing a
    policy is the record of a Backup Administrator decision (§6 capability
    ``manage_quotas_and_retention``); it carries no secrets.

    Attributes:
        username: Host/Samba account name the backup area belongs to
            (lowercase POSIX-shaped, <= 32 chars; reserved names such as
            ``guest`` are refused — guest access is impossible everywhere).
        quota_bytes: Hard per-user quota in bytes. REQUIRED, strictly
            positive; "unlimited" is deliberately not representable.
            Filesystem enforcement is a later storage task (storage/README
            §10); this object is the authoritative policy datum that
            enforcement and the Phase 5 UI will consume.
        folders: The user's synced folders (phone/PC cases), each with its
            deletion-protection posture.
    """

    username: str
    quota_bytes: int
    folders: Tuple[FolderPolicy, ...] = ()

    def __post_init__(self) -> None:
        _validate_username(self.username)
        _require_positive_int("quota_bytes", self.quota_bytes)
        folders = tuple(self.folders)
        object.__setattr__(self, "folders", folders)
        seen = set()
        for folder in folders:
            if not isinstance(folder, FolderPolicy):
                raise PolicyError("folders must contain FolderPolicy instances")
            if folder.name in seen:
                raise PolicyError(f"duplicate folder name {folder.name!r}")
            seen.add(folder.name)

    def root(self, backup_root: str) -> str:
        """Absolute host path of this user's private backup area."""
        return user_root(backup_root, self.username)

    def folder_path(self, backup_root: str, folder_name: str) -> str:
        """Absolute host path of one of this user's synced folders."""
        for folder in self.folders:
            if folder.name == folder_name:
                return user_folder_path(backup_root, self.username, folder.rel_path)
        raise PolicyError(f"unknown folder {folder_name!r} for user {self.username!r}")


# ---------------------------------------------------------------------------
# Layout resolution (shared with compose + Samba template)
# ---------------------------------------------------------------------------

def _validate_username(username: str) -> None:
    if not isinstance(username, str) or not username:
        raise PolicyError("username must be a non-empty string")
    if username in RESERVED_USERNAMES:
        raise PolicyError(
            f"username {username!r} is reserved (no guest or service login "
            "may own a backup area — ARCHITECTURE §6/§14)"
        )
    if not _USERNAME_RE.match(username):
        raise PolicyError(
            f"username {username!r} is not a valid backup-area name "
            "(lowercase POSIX account shape, <= 32 chars, no separators "
            "that could traverse paths)"
        )


def _validate_backup_root(backup_root: str) -> None:
    if not isinstance(backup_root, str) or not backup_root:
        raise PolicyError("backup_root must be a non-empty string")
    if not backup_root.startswith("/"):
        raise PolicyError(
            f"backup_root {backup_root!r} must be an absolute POSIX path "
            "(the managed mount point from the storage registry contract)"
        )
    segments = backup_root.rstrip("/").split("/")
    if any(segment in ("", ".", "..") for segment in segments[1:]):
        raise PolicyError(
            f"backup_root {backup_root!r} must not contain empty, '.' or '..' segments"
        )


def user_root(backup_root: str, username: str) -> str:
    """``<BACKUP_ROOT>/users/<username>`` — the per-user private area.

    The one canonical layout rule shared by backup/compose.yaml (the
    ``users/`` bind mount) and backup/smb.conf.template (the ``[backup]``
    share ``path``). Refuses traversal-shaped inputs (fail closed); a
    trailing slash on the mount point is normalized away.
    """
    _validate_backup_root(backup_root)
    _validate_username(username)
    return f"{backup_root.rstrip('/')}/{BACKUP_USERS_DIRNAME}/{username}"


def user_folder_path(backup_root: str, username: str, rel_path: str) -> str:
    """``<BACKUP_ROOT>/users/<username>/<rel_path>`` for one synced folder.

    Applies the same rel_path traversal guards as :class:`FolderPolicy`
    (review SPR1-A8-09 finding L2, defense-in-depth): absolute paths,
    backslashes and empty, blank, ``.`` or ``..`` components are refused,
    so the exported helper can never be used to bypass the validation the
    policy objects perform.
    """
    _validate_rel_path(rel_path, "rel_path")
    return f"{user_root(backup_root, username)}/{rel_path}"


# ---------------------------------------------------------------------------
# Retention / pruning — fail closed, explicit-approval, no executor
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class RetentionPolicy:
    """An EXPLICIT, approved retention policy for archived versions.

    Mirrors the explicit-auditable-grant pattern of identity/grants.py: the
    policy cannot exist without its approval attribution, so "an approved
    policy object" and "a policy object" are the same thing — there is no
    unapproved-but-constructible state. Creating one is a Backup
    Administrator action (§6 capability ``manage_quotas_and_retention``);
    executing the planned actions remains an owner-gated R3 step (this
    package ships no executor).

    Attributes:
        approved_by: Identity of the approver (audit attribution).
        approved_at: Opaque ISO-8601 instant of approval (data only; the
            pure core reads no clock).
        reason: Human-readable justification recorded for the audit trail.
        keep_last_versions: Number of newest archived versions per file
            that may never be pruned (>= 1 — the last known-good version is
            structurally protected; role rule).
        max_age_days: Optional age bound: archived versions reaching this
            age become prunable. ``None`` = no time-based pruning is
            authorized (only the per-file surplus beyond
            ``keep_last_versions`` may be planned). Must be >= 1 when set.
    """

    approved_by: str
    approved_at: str
    reason: str
    keep_last_versions: int = 1
    max_age_days: Optional[int] = None

    def __post_init__(self) -> None:
        for field_name in ("approved_by", "reason"):
            value = getattr(self, field_name)
            if not isinstance(value, str) or not value.strip():
                raise PolicyError(
                    f"RetentionPolicy.{field_name} is required (an approved, "
                    "auditable retention decision — fail closed)"
                )
        _parse_utc_timestamp(self.approved_at, "approved_at")
        _require_positive_int("keep_last_versions", self.keep_last_versions)
        if self.max_age_days is not None:
            _require_positive_int("max_age_days", self.max_age_days)


@dataclass(frozen=True)
class PruneCandidate:
    """One archived (``.stversions``) copy a retention policy may address.

    Pure input data assembled by a future, separately reviewed inventory
    task; this package never scans the filesystem.

    Attributes:
        folder: ``FolderPolicy.name`` of the folder the version belongs to.
        rel_path: Versioned item path relative to the folder's versions
            area (no leading slash; no ``..``).
        archived_at: Opaque ISO-8601 instant the version was archived.
        size_bytes: Archived size in bytes (>= 0).
    """

    folder: str
    rel_path: str
    archived_at: str
    size_bytes: int

    def __post_init__(self) -> None:
        if not isinstance(self.folder, str) or not self.folder.strip():
            raise PolicyError("PruneCandidate.folder must be a non-empty string")
        _validate_rel_path(self.rel_path, "PruneCandidate.rel_path")
        _parse_utc_timestamp(self.archived_at, "archived_at")
        _require_non_negative_int("size_bytes", self.size_bytes)


#: Module-private authorization token. Only :func:`plan_pruning` — the one
#: function that has verified an approved :class:`RetentionPolicy` — can
#: reference it, so a :class:`PruneAction` is literally not representable
#: without an approved policy object (brief acceptance criterion 3).
_PRUNE_AUTHORIZATION_TOKEN = object()


@dataclass(frozen=True)
class PruneAction:
    """A single authorized prune of one archived version (pure output).

    Construction is guarded: ``authorization`` must be the module-private
    token held only by :func:`plan_pruning`. Any direct construction
    attempt (including with fabricated objects) raises
    :class:`PruningNotAllowed`.

    Attributes:
        authorization: Internal token; not part of the meaningful payload.
        candidate: The archived version this action would remove.
        reason: Machine-readable justification bound to the policy bounds.
        authorized_by: ``"<approved_by>@<approved_at>"`` of the approving
            policy (audit attribution travels with the action).
    """

    authorization: object
    candidate: PruneCandidate
    reason: str
    authorized_by: str

    def __post_init__(self) -> None:
        if self.authorization is not _PRUNE_AUTHORIZATION_TOKEN:
            raise PruningNotAllowed(
                "PruneAction instances can only be created by plan_pruning() "
                "with an approved RetentionPolicy object (fail closed: "
                "without a policy, no prune action is representable)"
            )
        if not isinstance(self.candidate, PruneCandidate):
            raise PolicyError("candidate must be a PruneCandidate")
        if not isinstance(self.reason, str) or not self.reason:
            raise PolicyError("reason must be a non-empty string")
        if not isinstance(self.authorized_by, str) or not self.authorized_by:
            raise PolicyError("authorized_by must be a non-empty string")


def plan_pruning(
    retention: Optional[RetentionPolicy],
    candidates: Tuple[PruneCandidate, ...],
    *,
    now: str,
) -> Tuple[PruneAction, ...]:
    """Plan prune actions for archived versions under an approved policy.

    THE fail-closed gate (ARCHITECTURE §10.2; brief criterion 3):

    * ``retention is None`` — or anything that is not an approved
      :class:`RetentionPolicy` — raises :class:`PruningNotAllowed`. With no
      policy object, **no prune action is representable**: the returned
      "do nothing" is an exception, never an empty success.
    * With an approved policy, the plan is computed deterministically:

      1. candidates are grouped per (folder, rel_path);
      2. within each group the newest ``keep_last_versions`` archived
         versions are always kept (the last known-good versions are
         structurally unprunable);
      3. of the remaining surplus, a version becomes prunable when it has
         reached the policy's ``max_age_days`` (age >= max_age_days;
         ``max_age_days is None`` authorizes surplus pruning by count only);
      4. every action carries its reason and the policy's approval
         attribution for the audit trail.

    ``now`` is a caller-supplied ISO-8601 instant — this function performs
    no clock reads (purity contract, module docstring).

    The return value is DATA ONLY. Nothing is deleted here; no deletion
    executor exists in this package. Turning a plan into filesystem changes
    is a separate, owner-gated R3 step (AGENT_SYSTEM §2 rule 3) that must
    additionally respect user-visible reporting (§10.2).
    """
    if retention is None:
        raise PruningNotAllowed(
            "no retention policy object exists — fail closed: without an "
            "explicitly approved RetentionPolicy, no prune action is "
            "representable (ARCHITECTURE §10.2, brief SPR1-A5-01)"
        )
    if not isinstance(retention, RetentionPolicy):
        raise PruningNotAllowed(
            "retention must be a RetentionPolicy instance approved via its "
            "required attribution fields — fail closed"
        )
    now_dt = _parse_utc_timestamp(now, "now")
    candidates = tuple(candidates)  # reject non-iterable / snapshot input
    for candidate in candidates:
        if not isinstance(candidate, PruneCandidate):
            raise PruningNotAllowed(
                "candidates must be PruneCandidate instances — fail closed"
            )

    authorized_by = f"{retention.approved_by}@{retention.approved_at}"
    groups: Dict[Tuple[str, str], Tuple[PruneCandidate, ...]] = {}
    for candidate in candidates:
        key = (candidate.folder, candidate.rel_path)
        groups[key] = groups.get(key, ()) + (candidate,)

    actions: Tuple[PruneAction, ...] = ()
    for (folder, rel_path), versions in groups.items():
        # Sort by parsed instant (UTC), never by raw string: ISO-8601 text
        # with mixed timezone offsets does not sort lexicographically.
        ordered = sorted(
            versions,
            key=lambda c: _parse_utc_timestamp(c.archived_at, "archived_at"),
            reverse=True,
        )
        surplus = ordered[retention.keep_last_versions:]
        if not surplus:
            continue
        if retention.max_age_days is None:
            prunable = surplus
            reason = (
                "surplus beyond keep_last_versions="
                f"{retention.keep_last_versions} (no age bound authorized)"
            )
        else:
            cutoff = retention.max_age_days
            prunable = [
                candidate for candidate in surplus
                if _age_days(now_dt, candidate.archived_at) >= cutoff
            ]
            reason = (
                f"age >= max_age_days={retention.max_age_days} and beyond "
                f"keep_last_versions={retention.keep_last_versions}"
            )
        for candidate in prunable:
            actions = actions + (
                PruneAction(
                    authorization=_PRUNE_AUTHORIZATION_TOKEN,
                    candidate=candidate,
                    reason=reason,
                    authorized_by=authorized_by,
                ),
            )
    return actions


# ---------------------------------------------------------------------------
# Internals (pure validation helpers — nothing below does I/O)
# ---------------------------------------------------------------------------

def _require_positive_int(name: str, value: object) -> None:
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise PolicyError(f"{name} must be a strictly positive integer, got {value!r}")


def _require_non_negative_int(name: str, value: object) -> None:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise PolicyError(f"{name} must be a non-negative integer, got {value!r}")


def _parse_utc_timestamp(value: object, field_name: str) -> datetime:
    """Parse an ISO-8601 timestamp string into an aware UTC datetime.

    Timestamps are opaque data supplied by callers; parsing is validation,
    not clock-reading. Naive timestamps (no offset) are refused — an
    instant without a timezone is ambiguous and this model does not guess.
    """
    if isinstance(value, bool) or not isinstance(value, str) or not value:
        raise PolicyError(f"{field_name} must be a non-empty ISO-8601 string")
    text = value.strip()
    if text.endswith(("Z", "z")):
        text = text[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError as error:
        raise PolicyError(
            f"{field_name} {value!r} is not a valid ISO-8601 timestamp"
        ) from error
    if parsed.tzinfo is None:
        raise PolicyError(
            f"{field_name} {value!r} must carry a timezone offset "
            "(naive timestamps are ambiguous and never guessed)"
        )
    return parsed.astimezone(timezone.utc)


def _age_days(now: datetime, archived_at: str) -> int:
    """Whole days between ``now`` and an archived-at instant (>= 0)."""
    archived = _parse_utc_timestamp(archived_at, "archived_at")
    delta = now - archived
    total_days = delta.days
    if delta.total_seconds() < 0:
        return 0  # archived in the future relative to "now": not yet aged
    return max(total_days, 0)
