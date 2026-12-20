"""Pure recovery model for the Olympus Mons platform (SPR2-A5-01).

Owner: A5 Backup & Recovery Engineer. Source of truth: ARCHITECTURE §11.3
(recovery manager — the enumerated backed-up items), §11.4 (watchdog and
power — expected volumes validated before dependent services start),
§14 (security model — secrets), §15 (data and configuration ownership),
§10.3 (3-2-1 protection), §17 (acceptance: configuration and databases can
be restored on a replacement host; a restore test is performed and
recorded); DEVELOPMENT_PLAN §13 (Phase 10 recovery items); ADR-0001 (the
control plane runs on the host — recovery must cover it); the role rules in
agents/roles/A5-backup-recovery-engineer.md.

This module is a **pure model** exactly like :mod:`backup.policy`: no I/O,
no clock reads, no subprocesses, no network, no persistence, and — per the
brief — **no backup execution, no file copying and no encryption
implementation**. It defines WHAT must be backed up, in WHAT order it is
restored, and HOW each step is VERIFIED. Executing any of it (the backup
mover, the restore mover, the encryption step) is a separate, Pi-gated,
owner-approved task that does not exist in this repository; this model is
the manifest/plan contract that executor and the control-plane API consume.

Fail-closed invariants encoded here (brief SPR2-A5-01, ARCHITECTURE §11.3):

1. **Manifest completeness is enforced at construction.**
   :class:`RecoveryManifest` holds exactly one :class:`RecoveryItem` per
   §11.3 category (compose, config, identity, storage_registry,
   notification_db, database, proxy, monitoring, instructions) in the
   canonical §11.3 enumeration order. Any missing, unknown, duplicated or
   out-of-order category raises :class:`ManifestIncomplete` — there is no
   "partial success" manifest, because a recovery plan that silently omits
   a category is a plan that silently loses data.
2. **Secret locations demand encryption.** An item that records secret
   LOCATIONS (paths where credentials or credential material live) is
   marked ``contains_secrets=True`` and MUST carry
   ``encrypted_required=True`` (ARCHITECTURE §11.3: "Secrets must be backed
   up securely, encrypted and access-controlled"; §14). Conversely an item
   marked ``contains_secrets=True`` must enumerate at least one secret
   location — a secret flag without a location is unactionable and refused.
3. **No secret VALUES, ever.** Every free-form string field of every object
   in this module is scanned for secret-assignment shapes
   (``password=…``, ``api_key=…``); any non-placeholder value raises
   :class:`SecretValueRefused`. The model records locations and
   requirements only — secret values live exclusively in the encrypted
   secret store (ARCHITECTURE §14, §15). Placeholder conventions follow the
   repository's established shapes: ``<PLACEHOLDER>`` (committed docs) and
   ``__UPPER_SNAKE__`` (configuration templates).
4. **Restore ordering rules are plan invariants.** :class:`RestorePlan`
   refuses (a) a prerequisite that is not strictly earlier,
   (b) a service-starting step without an earlier restored ``database``
   category (databases before services that depend on them),
   (c) a data-restoring step without an earlier restored ``config``
   category (config before data), and (d) a service-starting step without
   an earlier step that validates the expected volumes (ARCHITECTURE
   §11.4: "On boot, validate expected volumes before starting dependent
   services").
5. **Same-drive copies are never disaster protection.** :class:
   `BackupSchedule` must carry an :class:`OffSitePointer` whose
   ``location_kind`` describes a genuinely isolated copy; a same-drive
   (or same-host second-disk) pointer is refused with the §10.3 normative
   statement (:class:`SameDriveOffSiteRefused`).
6. **Schedules point at retention; they never prune.** A
   :class:`BackupSchedule` requires an approved
   :class:`backup.policy.RetentionPolicy` — the approval-attributed object
   whose semantics the pruning gate (``backup.policy.plan_pruning``)
   enforces. The schedule records which retention policy governs its
   output; it performs no pruning and this package still ships no delete
   executor.

Every item name, path pattern and destination in this module follows the
repository placeholder conventions; deployment binds the real paths on the
Pi. All structures are frozen dataclasses — pure, deterministic, unit-
testable on any host (purity contract as in :mod:`backup.policy`).
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Mapping, Tuple

from .policy import RetentionPolicy

__all__ = [
    "BACKUP_CONFIG_ROOT_TOKEN",
    "CATEGORY_ARCHITECTURE_REFERENCE",
    "CATEGORY_COMPOSE",
    "CATEGORY_CONFIG",
    "CATEGORY_DATABASE",
    "CATEGORY_IDENTITY",
    "CATEGORY_INSTRUCTIONS",
    "CATEGORY_MONITORING",
    "CATEGORY_NOTIFICATION_DB",
    "CATEGORY_PROXY",
    "CATEGORY_STORAGE_REGISTRY",
    "CONFIG_CATEGORIES",
    "CONTROLPLANE_CONFIG_ROOT_TOKEN",
    "CONTROLPLANE_DB_TOKEN",
    "DATA_CATEGORIES",
    "FILE_INVENTORY_DB_TOKEN",
    "FREQUENCIES",
    "FREQUENCY_DAILY",
    "FREQUENCY_HOURLY",
    "FREQUENCY_MONTHLY",
    "FREQUENCY_WEEKLY",
    "MEDIA_CONFIG_ROOT_TOKEN",
    "MONITORING_CONFIG_ROOT_TOKEN",
    "NOTIFICATION_DB_TOKEN",
    "OFFSITE_KIND_ENCRYPTED_CLOUD",
    "OFFSITE_KIND_ENCRYPTED_EXTERNAL_DRIVE",
    "OFFSITE_KIND_OWNER_DEFINED",
    "OFFSITE_SECOND_DISK_SAME_HOST",
    "OFFSITE_SAME_DRIVE",
    "OLYMPUS_REPO_TOKEN",
    "PROXY_CONFIG_ROOT_TOKEN",
    "RECOVERY_CATEGORIES",
    "RECOVERY_MANIFEST_SCHEMA",
    "RESTORE_PLAN_SCHEMA",
    "RESTORE_PLAN_RECORD_TEST_STEP",
    "RECOVERY_RUNBOOK_TOKEN",
    "SAME_DRIVE_NOT_DISASTER_PROTECTION",
    "SAMBA_CONFIG_TOKEN",
    "SAMBA_PASSDB_TOKEN",
    "SECRET_STORE_TOKEN",
    "STEP_VERIFICATION_MANUAL_CHECK",
    "STORAGE_DEPENDENCY_DB_TOKEN",
    "STORAGE_REGISTRY_DB_TOKEN",
    "VERIFICATION_CHECKSUM",
    "VERIFICATION_METHODS",
    "VERIFICATION_RESTORE_TEST",
    "BackupSchedule",
    "ManifestIncomplete",
    "OffSitePointer",
    "PlanError",
    "RecoveryError",
    "RecoveryItem",
    "RecoveryManifest",
    "RestorePlan",
    "RestoreStep",
    "SameDriveOffSiteRefused",
    "ScheduleError",
    "SecretValueRefused",
    "default_recovery_items",
    "default_recovery_manifest",
]


# ---------------------------------------------------------------------------
# §11.3 categories — the canonical enumeration (brief SPR2-A5-01)
# ---------------------------------------------------------------------------

#: "Compose definitions and environment templates."
CATEGORY_COMPOSE = "compose"
#: "Application configuration."
CATEGORY_CONFIG = "config"
#: "User/role configuration."
CATEGORY_IDENTITY = "identity"
#: "Storage registry and allocation metadata."
CATEGORY_STORAGE_REGISTRY = "storage_registry"
#: The dedicated notification store (monitoring, ``notification-schema`` v1,
#: SPR2-A7-03) — a "Databases and metadata" member the brief splits out
#: explicitly because SPR2-A7-03 made it a dedicated database.
CATEGORY_NOTIFICATION_DB = "notification_db"
#: "Databases and metadata." (the remainder: control-plane operational
#: databases; the future auth store)
CATEGORY_DATABASE = "database"
#: "Reverse-proxy configuration."
CATEGORY_PROXY = "proxy"
#: "Monitoring and alert configuration."
CATEGORY_MONITORING = "monitoring"
#: "Recovery instructions."
CATEGORY_INSTRUCTIONS = "instructions"

#: The canonical §11.3 category enumeration, in the brief's order. The
#: manifest must present its items in exactly this order (fail closed).
RECOVERY_CATEGORIES: Tuple[str, ...] = (
    CATEGORY_COMPOSE,
    CATEGORY_CONFIG,
    CATEGORY_IDENTITY,
    CATEGORY_STORAGE_REGISTRY,
    CATEGORY_NOTIFICATION_DB,
    CATEGORY_DATABASE,
    CATEGORY_PROXY,
    CATEGORY_MONITORING,
    CATEGORY_INSTRUCTIONS,
)

#: Each category mapped to its ARCHITECTURE §11.3 bullet (or the explicit
#: split rationale for :data:`CATEGORY_NOTIFICATION_DB`).
CATEGORY_ARCHITECTURE_REFERENCE: Mapping[str, str] = {
    CATEGORY_COMPOSE: "Compose definitions and environment templates.",
    CATEGORY_CONFIG: "Application configuration.",
    CATEGORY_IDENTITY: "User/role configuration.",
    CATEGORY_STORAGE_REGISTRY: "Storage registry and allocation metadata.",
    CATEGORY_NOTIFICATION_DB: (
        "Databases and metadata (the dedicated notification store, "
        "notification-schema v1 — split out explicitly)."
    ),
    CATEGORY_DATABASE: "Databases and metadata.",
    CATEGORY_PROXY: "Reverse-proxy configuration.",
    CATEGORY_MONITORING: "Monitoring and alert configuration.",
    CATEGORY_INSTRUCTIONS: "Recovery instructions.",
}

#: Configuration-bearing categories: service definitions, application
#: configuration, user/role configuration. These are restored BEFORE data
#: (the ordering rule "config before data").
CONFIG_CATEGORIES = frozenset({CATEGORY_COMPOSE, CATEGORY_CONFIG, CATEGORY_IDENTITY})

#: State/data categories: platform metadata stores and databases. Restoring
#: any of these requires an earlier restored :data:`CATEGORY_CONFIG` (the
#: ordering rule "config before data") and they must exist before any
#: service that depends on them starts.
DATA_CATEGORIES = frozenset(
    {CATEGORY_STORAGE_REGISTRY, CATEGORY_NOTIFICATION_DB, CATEGORY_DATABASE}
)


# ---------------------------------------------------------------------------
# Verification methods (brief SPR2-A5-01: checksum / restore-test)
# ---------------------------------------------------------------------------

#: Byte-identity verification: the restored copy is compared against the
#: recorded checksum. Verifies integrity, not behaviour.
VERIFICATION_CHECKSUM = "checksum"
#: Behavioural verification: the restored artifact is exercised in a scratch
#: or live surface and its behaviour recorded (DEVELOPMENT_PLAN §13/§14;
#: ARCHITECTURE §17: "A restore test is performed and recorded").
VERIFICATION_RESTORE_TEST = "restore_test"

#: Verification methods for recovery items (exactly the brief's two).
VERIFICATION_METHODS = frozenset({VERIFICATION_CHECKSUM, VERIFICATION_RESTORE_TEST})

#: Steps may additionally gate on an explicit human/executor observation
#: (e.g. "the operator confirms the drive label") — a checklist gate, never
#: an automatic action.
STEP_VERIFICATION_MANUAL_CHECK = "manual_check"

#: Verification methods a :class:`RestoreStep` gate may use.
STEP_VERIFICATION_METHODS = VERIFICATION_METHODS | {STEP_VERIFICATION_MANUAL_CHECK}


# ---------------------------------------------------------------------------
# Errors (fail closed)
# ---------------------------------------------------------------------------


class RecoveryError(ValueError):
    """A recovery-model object was malformed or a contract rule was violated."""


class ManifestIncomplete(RecoveryError):
    """The §11.3 manifest is not complete, canonical and unambiguous.

    Fail closed: a manifest that misses any §11.3 category, carries an
    unknown category, duplicates one, or presents them out of the canonical
    enumeration order is refused — recovery planning never proceeds from an
    incomplete statement of what must be backed up.
    """


class PlanError(RecoveryError):
    """A restore plan violates an ordering or structure rule.

    Fail closed: plans are executed top-to-bottom by the Pi-gated executor;
    a plan whose ordering could restore data before its configuration, or
    start services before their databases and validated volumes, is refused
    rather than silently "fixed".
    """


class ScheduleError(RecoveryError):
    """A backup-schedule object is malformed or violates a §10.3/§14 rule."""


class SecretValueRefused(RecoveryError):
    """A string field appears to carry a secret VALUE.

    Fail closed: the recovery model records secret LOCATIONS and encryption
    requirements only. Secret values live exclusively in the encrypted
    secret store (ARCHITECTURE §14, §15) and are never accepted into any
    field of this module — not even into free-form prose.
    """


class SameDriveOffSiteRefused(ScheduleError):
    """An off-site pointer claims same-drive (or same-host) protection.

    Fail closed per ARCHITECTURE §10.3: a copy on the first connected drive
    is a storage destination, not disaster protection; a second physical
    disk in the same Pi is local redundancy, still vulnerable to theft,
    power events and site-level damage. Neither is an acceptable off-site
    kind, and this model refuses to represent either as one.
    """


# ---------------------------------------------------------------------------
# Placeholder tokens and shared validators (pure; no I/O)
# ---------------------------------------------------------------------------
#
# Each token below is an absolute POSIX path ANCHOR (leading "/") that the
# deployment binds on the Pi: the recovery executor replaces the
# ``/__TOKEN__`` prefix with the real absolute path before any pattern is
# interpreted. Composing ``f"{TOKEN}/sub/**"`` therefore yields an absolute
# pattern by construction, which is what the validators require.

#: The deployed repository checkout on the Pi (ADR-0001: the control plane
#: runs on the host from this checkout — its compose definitions and
#: recovery documentation are part of the recovery surface).
OLYMPUS_REPO_TOKEN = "/__OLYMPUS_REPO__"
#: The backup group's config root (backup/.env ``CONFIG_ROOT``).
BACKUP_CONFIG_ROOT_TOKEN = "/__BACKUP_CONFIG_ROOT__"
#: The media group's config root (media/.env ``CONFIG_ROOT``).
MEDIA_CONFIG_ROOT_TOKEN = "/__MEDIA_CONFIG_ROOT__"
#: The deployed host-Samba configuration file (R2 deployment artifact).
SAMBA_CONFIG_TOKEN = "/__SAMBA_CONFIG__"
#: The Samba passdb (smbpasswd entries — credential hashes).
SAMBA_PASSDB_TOKEN = "/__SAMBA_PASSDB__"
#: The storage registry database (storage/README §4).
STORAGE_REGISTRY_DB_TOKEN = "/__STORAGE_REGISTRY_DB__"
#: The dependency-registry database (storage/README §8).
STORAGE_DEPENDENCY_DB_TOKEN = "/__STORAGE_DEPENDENCY_DB__"
#: The file-inventory database (storage/README §11).
FILE_INVENTORY_DB_TOKEN = "/__FILE_INVENTORY_DB__"
#: The dedicated notification store (monitoring/alerts.py).
NOTIFICATION_DB_TOKEN = "/__NOTIFICATION_DB__"
#: The control plane's operational database (ADR-0001).
CONTROLPLANE_DB_TOKEN = "/__CONTROLPLANE_DB__"
#: The control plane's configuration root (user/role configuration lives
#: here once the Phase 5 auth service persists it).
CONTROLPLANE_CONFIG_ROOT_TOKEN = "/__CONTROLPLANE_CONFIG_ROOT__"
#: The deployed reverse-proxy configuration root.
PROXY_CONFIG_ROOT_TOKEN = "/__PROXY_CONFIG_ROOT__"
#: The monitoring/alert configuration root.
MONITORING_CONFIG_ROOT_TOKEN = "/__MONITORING_CONFIG_ROOT__"
#: The deployment-time secret store (ARCHITECTURE §15).
SECRET_STORE_TOKEN = "/__SECRET_STORE__"
#: The disaster-recovery runbook (DEVELOPMENT_PLAN §13 deliverable;
#: completed by the Pi-gated executor).
RECOVERY_RUNBOOK_TOKEN = "/__RECOVERY_RUNBOOK__"

_NAME_RE = re.compile(r"^[a-z][a-z0-9]*(?:-[a-z0-9]+)*$")
_TOKEN_RE = re.compile(r"^__[A-Z][A-Z0-9_]*__$")

#: Secret-assignment shapes. A match whose captured value is NOT a
#: placeholder (``<…>`` or ``__UPPER_SNAKE__``) is a secret value and is
#: refused everywhere (:class:`SecretValueRefused`). Placeholder
#: conventions follow the repository's established shapes (committed docs
#: use ``<PLACEHOLDER>``; configuration templates use ``__NAME__``).
_SECRET_ASSIGNMENT_RE = re.compile(
    r"(?i)\b(?:passwords?|passwd|passphrase|secrets?|tokens?|api[_-]?keys?"
    r"|apikeys?|access[_-]?keys?|private[_-]?keys?|credentials?|bearer)"
    r"\b\s*[:=]\s*(\S+)"
)

_MAX_NAME_LEN = 64


def _refuse_secret_value(field_name: str, value: object) -> None:
    """Refuse any string field that appears to carry a secret VALUE.

    Applied to every free-form string of every object in this module
    (model-level invariant, brief SPR2-A5-01). Placeholder-shaped values
    (``<REDACTED>``, ``__TOKEN__``) are allowed; anything else matching the
    secret-assignment shape raises :class:`SecretValueRefused`.
    """
    if not isinstance(value, str):
        return  # type errors are handled by the field's own validation
    for match in _SECRET_ASSIGNMENT_RE.finditer(value):
        candidate = match.group(1)
        if candidate.startswith("<") or _TOKEN_RE.match(candidate):
            continue  # a placeholder, not a value
        raise SecretValueRefused(
            f"{field_name} appears to carry a secret VALUE ({match.group(0)!r}); "
            "this model records secret LOCATIONS and encryption requirements "
            "only — secret values live exclusively in the encrypted secret "
            "store (ARCHITECTURE §11.3, §14, §15; brief SPR2-A5-01)"
        )


def _validate_name(
    name: object, field_name: str, error_cls: type = RecoveryError
) -> None:
    """A stable kebab-case label (the identity of an item or step).

    ``error_cls`` selects the domain error (``ScheduleError`` for schedule
    objects, the :class:`RecoveryError` base elsewhere) so callers catch the
    domain-consistent type.
    """
    if not isinstance(name, str) or not name:
        raise error_cls(f"{field_name} must be a non-empty string")
    if len(name) > _MAX_NAME_LEN:
        raise error_cls(f"{field_name} must be at most {_MAX_NAME_LEN} characters")
    if not _NAME_RE.match(name):
        raise error_cls(
            f"{field_name} {name!r} must be a kebab-case label "
            "(lowercase letters/digits joined by single hyphens)"
        )
    _refuse_secret_value(field_name, name)


def _validate_abs_pattern(value: object, field_name: str) -> None:
    """Validate one absolute POSIX source/secret-location path pattern.

    Patterns are DATA (the executor interprets them — this model implements
    no matching): absolute, POSIX-shaped, no traversal, fnmatch-style
    wildcards (``*`` / ``?`` / ``[seq]``) allowed; ``**`` is the documented
    "everything below" marker. ``__TOKEN__`` placeholder segments are
    allowed and are bound at deployment. Whitespace and backslashes are
    refused (platform paths are deployment-controlled and space-free).
    """
    if not isinstance(value, str) or not value:
        raise RecoveryError(f"{field_name} must be a non-empty string")
    if "\\" in value:
        raise RecoveryError(
            f"{field_name} {value!r} must be a POSIX path pattern (no backslashes)"
        )
    if not value.startswith("/"):
        raise RecoveryError(
            f"{field_name} {value!r} must be an absolute POSIX path pattern "
            "(leading '/')"
        )
    if "{" in value or "}" in value:
        raise RecoveryError(
            f"{field_name} {value!r} must not contain brace groups "
            "(patterns are fnmatch-style: '*' and '?' only)"
        )
    segments = value.split("/")
    if segments[0] != "":
        raise RecoveryError(  # pragma: no cover - implied by the leading-'/' check
            f"{field_name} {value!r} must be an absolute POSIX path pattern"
        )
    for segment in segments[1:]:
        if segment in ("", ".", ".."):
            raise RecoveryError(
                f"{field_name} {value!r} must not contain empty, '.' or '..' segments"
            )
        if segment != segment.strip() or any(ch.isspace() for ch in segment):
            raise RecoveryError(f"{field_name} {value!r} must not contain whitespace")
    _refuse_secret_value(field_name, value)


def _validate_dest_convention(value: object, category: str, field_name: str) -> None:
    """Validate the destination convention of one recovery item.

    The destination is a directory convention UNDER the recovery bundle
    root: relative, POSIX-shaped, no traversal, no wildcards (it is a
    convention, not a pattern), and its FIRST segment must equal the
    item's §11.3 category — the bundle layout is deterministic:
    ``<bundle>/<category>/…``.
    """
    if not isinstance(value, str) or not value:
        raise RecoveryError(f"{field_name} must be a non-empty string")
    if "\\" in value:
        raise RecoveryError(
            f"{field_name} {value!r} must be a POSIX path (no backslashes)"
        )
    if value.startswith("/"):
        raise RecoveryError(
            f"{field_name} {value!r} must be relative to the recovery bundle root"
        )
    if any(ch in value for ch in "*?[]"):
        raise RecoveryError(
            f"{field_name} {value!r} is a destination convention, not a pattern — "
            "wildcards are refused"
        )
    segments = value.split("/")
    for segment in segments:
        if segment in ("", ".", ".."):
            raise RecoveryError(
                f"{field_name} {value!r} must not contain empty, '.' or '..' segments"
            )
        if segment != segment.strip() or any(ch.isspace() for ch in segment):
            raise RecoveryError(f"{field_name} {value!r} must not contain whitespace")
    if segments[0] != category:
        raise RecoveryError(
            f"{field_name} {value!r} must start with the item's category "
            f"directory {category + '/'!r} (the bundle layout is "
            "<bundle>/<category>/…)"
        )
    _refuse_secret_value(field_name, value)


def _normalize_str_tuple(value: object, field_name: str) -> Tuple[str, ...]:
    """Normalize an iterable of strings to a tuple; refuse bare strings.

    A bare string would silently iterate into single characters — refused
    so a one-element set is always explicit.
    """
    if isinstance(value, str) or not isinstance(value, (tuple, list, frozenset)):
        raise RecoveryError(
            f"{field_name} must be a tuple of strings (wrap a single entry "
            "in a one-element tuple)"
        )
    return tuple(value)


# ---------------------------------------------------------------------------
# RecoveryItem — one backed-up item (§11.3)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class RecoveryItem:
    """One backed-up item of the §11.3 enumeration (pure data).

    Attributes:
        category: Exactly one of :data:`RECOVERY_CATEGORIES` — the §11.3
            category this item satisfies. The manifest holds exactly one
            item per category.
        name: Stable kebab-case label (the executor's identifier for this
            item within the bundle).
        source_patterns: Absolute POSIX path pattern(s) on the Pi host this
            item covers (``__TOKEN__`` placeholders bound at deployment;
            fnmatch-style wildcards; ``**`` = everything below). The brief's
            "source path pattern" is realized as the item's pattern set.
        dest_convention: Destination directory convention under the recovery
            bundle root; the FIRST segment must equal ``category`` (the
            deterministic bundle layout ``<bundle>/<category>/…``).
        verification: How this item's backup/restore is verified —
            :data:`VERIFICATION_CHECKSUM` (byte identity) or
            :data:`VERIFICATION_RESTORE_TEST` (behaviour recorded per
            ARCHITECTURE §17).
        contains_secrets: True when the item covers locations where
            credentials or credential material live. Must be True when
            ``secret_locations`` is non-empty, and must then enumerate at
            least one secret location (fail closed both ways).
        secret_locations: The secret-bearing LOCATIONS within this item
            (paths/patterns only — never values; §14, §15).
        encrypted_required: True when the recovery bundle MUST hold this
            item encrypted at rest (ARCHITECTURE §11.3: "Secrets must be
            backed up securely, encrypted and access-controlled"). Required
            True whenever ``contains_secrets`` is True; True without secret
            locations is allowed (defense in depth). The executor performs
            the encryption — this model only records the requirement.
        description: Human-readable prose for the runbook/manifest consumer.
    """

    category: str
    name: str
    source_patterns: Tuple[str, ...]
    dest_convention: str
    verification: str
    contains_secrets: bool = False
    secret_locations: Tuple[str, ...] = ()
    encrypted_required: bool = False
    description: str = ""

    def __post_init__(self) -> None:
        if self.category not in RECOVERY_CATEGORIES:
            raise RecoveryError(
                f"unknown category {self.category!r}; expected one of "
                f"{list(RECOVERY_CATEGORIES)} (ARCHITECTURE §11.3)"
            )
        _validate_name(self.name, "RecoveryItem.name")
        _refuse_secret_value("RecoveryItem.name", self.name)

        patterns = _normalize_str_tuple(self.source_patterns, "source_patterns")
        if not patterns:
            raise RecoveryError("source_patterns must not be empty")
        for pattern in patterns:
            _validate_abs_pattern(pattern, "RecoveryItem.source_patterns")
        object.__setattr__(self, "source_patterns", patterns)

        _validate_dest_convention(
            self.dest_convention, self.category, "RecoveryItem.dest_convention"
        )

        if self.verification not in VERIFICATION_METHODS:
            raise RecoveryError(
                f"unknown verification method {self.verification!r}; expected "
                f"one of {sorted(VERIFICATION_METHODS)} (brief SPR2-A5-01)"
            )

        if isinstance(self.contains_secrets, bool) is False:
            raise RecoveryError("contains_secrets must be a bool")
        if isinstance(self.encrypted_required, bool) is False:
            raise RecoveryError("encrypted_required must be a bool")

        locations = _normalize_str_tuple(self.secret_locations, "secret_locations")
        for location in locations:
            _validate_abs_pattern(location, "RecoveryItem.secret_locations")
        object.__setattr__(self, "secret_locations", locations)

        # --- Secret rules (fail closed both directions) ---
        if locations and not self.contains_secrets:
            raise RecoveryError(
                "secret_locations were recorded without contains_secrets=True "
                f"({self.category!r} {self.name!r}) — an item with secret "
                "locations IS secret-bearing (fail closed)"
            )
        if self.contains_secrets and not locations:
            raise RecoveryError(
                "contains_secrets=True requires at least one recorded secret "
                f"location ({self.category!r} {self.name!r}) — a secret flag "
                "without a location is unactionable (fail closed)"
            )
        if self.contains_secrets and not self.encrypted_required:
            raise RecoveryError(
                f"secret-bearing item {self.category!r} {self.name!r} requires "
                "encrypted_required=True (ARCHITECTURE §11.3: secrets must be "
                "backed up securely, encrypted and access-controlled)"
            )

        if self.description:
            _refuse_secret_value("RecoveryItem.description", self.description)

    @property
    def is_secret_bearing(self) -> bool:
        """True when this item covers secret-bearing locations."""
        return self.contains_secrets


# ---------------------------------------------------------------------------
# RecoveryManifest — the complete ordered §11.3 list (fail closed)
# ---------------------------------------------------------------------------

#: Version stamp of the published manifest contract (the recovery-executor
#: and the control-plane API consume this contract).
RECOVERY_MANIFEST_SCHEMA = "recovery-manifest/1"


@dataclass(frozen=True)
class RecoveryManifest:
    """The complete, ordered §11.3 backup manifest (pure data).

    THE completeness gate (brief SPR2-A5-01 acceptance criterion 2):
    construction refuses — with :class:`ManifestIncomplete` — unless the
    manifest holds EXACTLY one :class:`RecoveryItem` for EVERY
    :data:`RECOVERY_CATEGORIES` category, in the canonical §11.3
    enumeration order, with unique item names. A missing category is an
    error, never a partial success: a recovery plan that silently omits a
    category silently loses data.

    The manifest is a document, not an executor: it states WHAT must be
    backed up and HOW each item is verified. Producing the bundle, copying
    files and encrypting secret-bearing items are Pi-gated, owner-approved
    executor steps that do not exist in this repository.
    """

    items: Tuple[RecoveryItem, ...]

    def __post_init__(self) -> None:
        if not isinstance(self.items, (tuple, list, frozenset)) or isinstance(
            self.items, str
        ):
            raise RecoveryError("items must be a tuple of RecoveryItem instances")
        items = tuple(self.items)
        object.__setattr__(self, "items", items)
        if not items:
            raise ManifestIncomplete(
                "recovery manifest is empty — every §11.3 category must be "
                "present (fail closed)"
            )
        for item in items:
            if not isinstance(item, RecoveryItem):
                raise ManifestIncomplete(
                    "manifest items must be RecoveryItem instances — fail closed"
                )

        counts: dict = {}
        for item in items:
            counts[item.category] = counts.get(item.category, 0) + 1
        missing = [c for c in RECOVERY_CATEGORIES if counts.get(c, 0) == 0]
        unknown = [c for c in counts if c not in RECOVERY_CATEGORIES]
        duplicated = [c for c, n in counts.items() if n > 1]
        if missing:
            raise ManifestIncomplete(
                "recovery manifest is incomplete — missing §11.3 categories: "
                f"{missing} (ARCHITECTURE §11.3; every category must be present)"
            )
        if unknown:
            raise ManifestIncomplete(
                f"recovery manifest carries unknown categories: {unknown} "
                f"(expected exactly {list(RECOVERY_CATEGORIES)})"
            )
        if duplicated:
            raise ManifestIncomplete(
                "recovery manifest holds more than one item per category: "
                f"{duplicated} (exactly one item per §11.3 category)"
            )
        actual_order = [item.category for item in items]
        if actual_order != list(RECOVERY_CATEGORIES):
            raise ManifestIncomplete(
                "recovery manifest items must be presented in the canonical "
                f"§11.3 enumeration order {list(RECOVERY_CATEGORIES)}, got "
                f"{actual_order} (fail closed: the manifest is a contract "
                "document with a stable, verifiable order)"
            )
        names = [item.name for item in items]
        if len(set(names)) != len(names):
            raise ManifestIncomplete(
                f"recovery manifest item names must be unique: {names}"
            )

    @property
    def categories(self) -> Tuple[str, ...]:
        """The manifest's categories, in canonical §11.3 order."""
        return tuple(item.category for item in self.items)

    @property
    def secret_items(self) -> Tuple[RecoveryItem, ...]:
        """The items whose recovery-bundle storage MUST be encrypted."""
        return tuple(item for item in self.items if item.encrypted_required)

    @property
    def bundle_layout(self) -> Tuple[Tuple[str, str], ...]:
        """The deterministic bundle layout: ``(category, dest_convention)``."""
        return tuple((item.category, item.dest_convention) for item in self.items)

    def item(self, category: str) -> RecoveryItem:
        """The one item of ``category`` (raises :class:`RecoveryError`)."""
        for item in self.items:
            if item.category == category:
                return item
        raise RecoveryError(
            f"no recovery item for category {category!r} "
            f"(manifest categories: {list(self.categories)})"
        )


# ---------------------------------------------------------------------------
# RestoreStep + RestorePlan — ordered steps with prerequisites and gates
# ---------------------------------------------------------------------------

#: Version stamp of the published restore-plan contract.
RESTORE_PLAN_SCHEMA = "restore-plan/1"


@dataclass(frozen=True)
class RestoreStep:
    """One ordered step of a replacement-host restore plan (pure data).

    Attributes:
        name: Stable kebab-case label.
        prerequisites: Names of steps that MUST be completed (and their
            gates passed) strictly before this step. Empty only for a root
            step.
        restores: The §11.3 categories this step restores. Empty for pure
            verification/execution steps. A step that restores anything must
            not start services.
        starts_services: True for steps that bring services up. Such a step
            must restore nothing, must have an earlier restored
            ``database`` category in its prerequisite closure (databases
            before services that depend on them) and an earlier step that
            validates the expected volumes (§11.4).
        validates_volumes: True for steps that verify the expected volume
            identities before dependent services start (§11.4). Such a step
            must restore nothing; its verification gate records the checks.
        verification_methods: The gate's methods —
            :data:`VERIFICATION_CHECKSUM`, :data:`VERIFICATION_RESTORE_TEST`
            or :data:`STEP_VERIFICATION_MANUAL_CHECK`. Never empty.
        verification_gate: The gate's contract: what must be OBSERVED to
            pass before the next step proceeds (prose for the checklist;
            completed by the Pi-gated executor).
    """

    name: str
    prerequisites: Tuple[str, ...] = ()
    restores: Tuple[str, ...] = ()
    starts_services: bool = False
    validates_volumes: bool = False
    verification_methods: Tuple[str, ...] = ()
    verification_gate: str = ""

    def __post_init__(self) -> None:
        _validate_name(self.name, "RestoreStep.name")

        prerequisites = _normalize_str_tuple(self.prerequisites, "prerequisites")
        if len(set(prerequisites)) != len(prerequisites):
            raise PlanError(
                f"step {self.name!r} lists a duplicate prerequisite "
                f"{sorted(prerequisites)} — prerequisites are a set; duplicates "
                "are refused rather than silently deduplicated (fail closed)"
            )
        for prerequisite in prerequisites:
            _validate_name(prerequisite, "RestoreStep.prerequisite")
        object.__setattr__(self, "prerequisites", tuple(sorted(prerequisites)))

        restores = _normalize_str_tuple(self.restores, "restores")
        if len(set(restores)) != len(restores):
            raise PlanError(
                f"step {self.name!r} lists a duplicate restore category "
                f"{sorted(restores)} — restore sets are exact; duplicates are "
                "refused rather than silently deduplicated (fail closed)"
            )
        for category in restores:
            if category not in RECOVERY_CATEGORIES:
                raise RecoveryError(
                    f"unknown restore category {category!r}; expected one of "
                    f"{list(RECOVERY_CATEGORIES)}"
                )
        object.__setattr__(self, "restores", tuple(sorted(restores)))

        if self.starts_services and restores:
            raise PlanError(
                f"step {self.name!r} starts services and restores categories "
                f"{sorted(restores)} — a service-starting step must restore "
                "nothing: its inputs (configuration, databases, validated "
                "volumes) are restored and verified by earlier steps"
            )
        if self.validates_volumes and restores:
            raise PlanError(
                f"step {self.name!r} validates volumes and restores categories "
                f"{sorted(restores)} — a volume-validation step is a pure §11.4 "
                "check, never a restore step"
            )

        methods = _normalize_str_tuple(self.verification_methods, "verification_methods")
        if not methods:
            raise PlanError(
                f"step {self.name!r} has no verification gate — every step "
                "carries a gate (brief SPR2-A5-01: verification gate per step)"
            )
        if len(set(methods)) != len(methods):
            raise PlanError(
                f"step {self.name!r} lists a duplicate verification method "
                f"{sorted(methods)} — verification gates are exact; duplicates "
                "are refused rather than silently deduplicated (fail closed)"
            )
        for method in methods:
            if method not in STEP_VERIFICATION_METHODS:
                raise PlanError(
                    f"unknown verification method {method!r} in step "
                    f"{self.name!r}; expected one of "
                    f"{sorted(STEP_VERIFICATION_METHODS)}"
                )
        object.__setattr__(self, "verification_methods", tuple(sorted(methods)))

        if not isinstance(self.verification_gate, str) or not self.verification_gate.strip():
            raise PlanError(
                f"step {self.name!r} has an empty verification gate — the gate "
                "must state what must be observed to pass"
            )
        _refuse_secret_value("RestoreStep.verification_gate", self.verification_gate)


def _prerequisite_closure(
    steps: Tuple[RestoreStep, ...], index_of: Mapping[str, int]
) -> Mapping[str, frozenset]:
    """Transitive prerequisite names per step name (steps are strictly ordered)."""
    closure: dict = {}

    def visit(step: RestoreStep) -> frozenset:
        if step.name in closure:
            return closure[step.name]
        result: set = set()
        for prerequisite in step.prerequisites:
            result.add(prerequisite)
            result |= visit(steps[index_of[prerequisite]])
        closure[step.name] = frozenset(result)
        return closure[step.name]

    for step in steps:
        visit(step)
    return closure


@dataclass(frozen=True)
class RestorePlan:
    """An ordered replacement-host restore plan (pure data).

    Ordering rules (brief SPR2-A5-01; ARCHITECTURE §11.3, §11.4, §17) —
    all enforced at construction, all fail closed:

    1. Every prerequisite names an existing step at a strictly earlier
       position (the plan is executed top-to-bottom; out-of-order plans are
       refused, never silently reordered).
    2. **Databases before services that depend on them:** a step with
       ``starts_services=True`` must have a ``database``-restoring step in
       its transitive prerequisite closure.
    3. **Config before data:** a step restoring any
       :data:`DATA_CATEGORIES` category must have a ``config``-restoring
       step in its transitive prerequisite closure.
    4. **§11.4 volume validation:** a service-starting step must have a
       ``validates_volumes`` step in its transitive prerequisite closure —
       "On boot, validate expected volumes before starting dependent
       services."
    5. Each §11.3 category is restored by at most one step (unambiguous
       state).
    """

    steps: Tuple[RestoreStep, ...]

    def __post_init__(self) -> None:
        if not isinstance(self.steps, (tuple, list, frozenset)) or isinstance(
            self.steps, str
        ):
            raise PlanError("steps must be a tuple of RestoreStep instances")
        steps = tuple(self.steps)
        object.__setattr__(self, "steps", steps)
        if not steps:
            raise PlanError("restore plan is empty — at least one step is required")
        for step in steps:
            if not isinstance(step, RestoreStep):
                raise PlanError("plan steps must be RestoreStep instances — fail closed")

        names = [step.name for step in steps]
        if len(set(names)) != len(names):
            raise PlanError(f"restore-plan step names must be unique: {names}")
        index_of: dict = {name: position for position, name in enumerate(names)}

        restored_categories: dict = {}
        for step in steps:
            for category in step.restores:
                if category in restored_categories:
                    raise PlanError(
                        f"category {category!r} is restored by both "
                        f"{restored_categories[category]!r} and {step.name!r} — "
                        "each §11.3 category is restored by at most one step"
                    )
                restored_categories[category] = step.name

        for step in steps:
            for prerequisite in step.prerequisites:
                if prerequisite not in index_of:
                    raise PlanError(
                        f"step {step.name!r} requires unknown prerequisite "
                        f"{prerequisite!r}"
                    )
                if index_of[prerequisite] >= index_of[step.name]:
                    raise PlanError(
                        f"step {step.name!r} (position {index_of[step.name] + 1}) "
                        f"requires prerequisite {prerequisite!r} (position "
                        f"{index_of[prerequisite] + 1}) that is not strictly "
                        "earlier — restore plans are executed top-to-bottom and "
                        "out-of-order plans are refused, never reordered"
                    )

        closure = _prerequisite_closure(steps, index_of)

        for step in steps:
            if step.starts_services:
                closure_steps = [steps[index_of[name]] for name in closure[step.name]]
                if not any(CATEGORY_DATABASE in earlier.restores for earlier in closure_steps):
                    raise PlanError(
                        f"step {step.name!r} starts services but no earlier step "
                        f"restores the {CATEGORY_DATABASE!r} category — ordering "
                        "rule: databases before services that depend on them "
                        "(brief SPR2-A5-01; ARCHITECTURE §11.3)"
                    )
                if not any(earlier.validates_volumes for earlier in closure_steps):
                    raise PlanError(
                        f"step {step.name!r} starts services but no earlier step "
                        "validates the expected volumes — ARCHITECTURE §11.4: "
                        "validate expected volumes before starting dependent "
                        "services"
                    )
            for category in step.restores:
                if category in DATA_CATEGORIES:
                    closure_steps = [
                        steps[index_of[name]] for name in closure[step.name]
                    ]
                    if not any(
                        CATEGORY_CONFIG in earlier.restores for earlier in closure_steps
                    ):
                        raise PlanError(
                            f"step {step.name!r} restores the data category "
                            f"{category!r} but no earlier step restores the "
                            f"{CATEGORY_CONFIG!r} category — ordering rule: "
                            "config before data (brief SPR2-A5-01)"
                        )

    @property
    def ordered_steps(self) -> Tuple[RestoreStep, ...]:
        """The steps in execution order (the input order, already validated)."""
        return self.steps

    def step(self, name: str) -> RestoreStep:
        """The step named ``name`` (raises :class:`PlanError`)."""
        for step in self.steps:
            if step.name == name:
                return step
        raise PlanError(f"no restore step named {name!r}")

    @classmethod
    def replacement_host_plan(cls) -> "RestorePlan":
        """The canonical replacement-host restore plan (the checklist skeleton).

        This is the ARCHITECTURE §17 / DEVELOPMENT_PLAN §13 structure the
        Pi-gated recovery executor completes on the real host: ordered
        steps, prerequisites per step, a verification gate per step, with
        the ordering rules (databases before dependent services; config
        before data; expected volumes validated before dependent services
        start) already satisfied. The prose gates are the skeleton the
        executor fills in with observed facts at deployment.
        """
        return cls(
            steps=(
                RestoreStep(
                    name="verify-recovery-instructions",
                    prerequisites=(),
                    restores=(CATEGORY_INSTRUCTIONS,),
                    verification_methods=(
                        VERIFICATION_CHECKSUM,
                        STEP_VERIFICATION_MANUAL_CHECK,
                    ),
                    verification_gate=(
                        "The instructions bundle is present and its items match "
                        "the recorded checksums; the operator confirms the "
                        "recorded procedure is current before proceeding."
                    ),
                ),
                RestoreStep(
                    name="restore-platform-configuration",
                    prerequisites=("verify-recovery-instructions",),
                    restores=(CATEGORY_COMPOSE, CATEGORY_CONFIG),
                    verification_methods=(VERIFICATION_CHECKSUM,),
                    verification_gate=(
                        "Every restored definition/template matches its recorded "
                        "checksum; encrypted items are restored only into their "
                        "secret-store locations and never left in plaintext on "
                        "the replacement host."
                    ),
                ),
                RestoreStep(
                    name="restore-identity-and-access",
                    prerequisites=("restore-platform-configuration",),
                    restores=(CATEGORY_IDENTITY,),
                    verification_methods=(VERIFICATION_RESTORE_TEST,),
                    verification_gate=(
                        "Authorization decisions on the replacement host "
                        "reproduce the recorded role/capability matrix (the "
                        "identity contract); account credentials are restored "
                        "only from the encrypted secret store."
                    ),
                ),
                RestoreStep(
                    name="restore-reverse-proxy",
                    prerequisites=("restore-platform-configuration",),
                    restores=(CATEGORY_PROXY,),
                    verification_methods=(VERIFICATION_RESTORE_TEST,),
                    verification_gate=(
                        "The restored proxy configuration serves the recorded "
                        "LAN-only surface with no router port forwarding "
                        "(ARCHITECTURE §14); credentials came from the "
                        "encrypted secret store."
                    ),
                ),
                RestoreStep(
                    name="restore-monitoring",
                    prerequisites=("restore-platform-configuration",),
                    restores=(CATEGORY_MONITORING, CATEGORY_NOTIFICATION_DB),
                    verification_methods=(VERIFICATION_RESTORE_TEST,),
                    verification_gate=(
                        "The notification store reopens with its dedicated "
                        "notification-schema v1 stamp and only notification "
                        "tables; the recorded alert rules evaluate."
                    ),
                ),
                RestoreStep(
                    name="restore-storage-registry",
                    prerequisites=(
                        "restore-platform-configuration",
                        "restore-identity-and-access",
                    ),
                    restores=(CATEGORY_STORAGE_REGISTRY,),
                    verification_methods=(VERIFICATION_RESTORE_TEST,),
                    verification_gate=(
                        "The registry reopens at its recorded schema version and "
                        "lists the expected volumes and allocations without "
                        "modification; volume identities are revalidated before "
                        "any dependent service starts (§11.2, §11.4)."
                    ),
                ),
                RestoreStep(
                    name="restore-databases",
                    prerequisites=(
                        "restore-platform-configuration",
                        "restore-identity-and-access",
                    ),
                    restores=(CATEGORY_DATABASE,),
                    verification_methods=(VERIFICATION_RESTORE_TEST,),
                    verification_gate=(
                        "Databases open with their recorded schemas and the "
                        "recorded restore tests pass (ARCHITECTURE §17: a "
                        "restore test is performed and recorded)."
                    ),
                ),
                RestoreStep(
                    name="verify-expected-volumes",
                    prerequisites=("restore-storage-registry",),
                    validates_volumes=True,
                    verification_methods=(
                        VERIFICATION_RESTORE_TEST,
                        STEP_VERIFICATION_MANUAL_CHECK,
                    ),
                    verification_gate=(
                        "Every expected volume's recorded identity is verified "
                        "BEFORE any dependent service starts (ARCHITECTURE "
                        "§11.4); ambiguous or damaged volumes require "
                        "administrator intervention — automatic destructive "
                        "repair is never run."
                    ),
                ),
                RestoreStep(
                    name="start-services",
                    prerequisites=(
                        "restore-databases",
                        "verify-expected-volumes",
                        "restore-monitoring",
                        "restore-reverse-proxy",
                    ),
                    starts_services=True,
                    verification_methods=(VERIFICATION_RESTORE_TEST,),
                    verification_gate=(
                        "Services come up healthy in their isolation groups "
                        "(§11.1); the recovery center shows backup status and "
                        "the last restore test (§13)."
                    ),
                ),
                RestoreStep(
                    name="record-restore-test",
                    prerequisites=("start-services",),
                    verification_methods=(
                        VERIFICATION_RESTORE_TEST,
                        STEP_VERIFICATION_MANUAL_CHECK,
                    ),
                    verification_gate=(
                        "The replacement-host restore test is performed, its "
                        "result recorded in the recovery center (§13 item 11) "
                        "and the rehearsal outcome archived — the "
                        "DEVELOPMENT_PLAN §13 acceptance gate."
                    ),
                ),
            )
        )


#: The canonical plan's final step: the §17/§13 restore-test recording gate.
RESTORE_PLAN_RECORD_TEST_STEP = "record-restore-test"


# ---------------------------------------------------------------------------
# Off-site pointer (§10.3) + BackupSchedule
# ---------------------------------------------------------------------------

#: The §10.3 normative statement, kept as a constant so the refusal message
#: and the documentation cannot drift apart.
SAME_DRIVE_NOT_DISASTER_PROTECTION = (
    "Same-drive copies are never disaster protection (ARCHITECTURE §10.3)."
)

#: Acceptable off-site kinds: physically and/or administratively isolated
#: from the Pi's storage — able to survive theft, power events and
#: site-level damage that destroy the on-Pi copies.
OFFSITE_KIND_ENCRYPTED_EXTERNAL_DRIVE = "encrypted_external_drive_rotated_off_site"
OFFSITE_KIND_ENCRYPTED_CLOUD = "encrypted_cloud_target"
OFFSITE_KIND_OWNER_DEFINED = "owner_defined_off_site"

_OFFSITE_KINDS = frozenset(
    {
        OFFSITE_KIND_ENCRYPTED_EXTERNAL_DRIVE,
        OFFSITE_KIND_ENCRYPTED_CLOUD,
        OFFSITE_KIND_OWNER_DEFINED,
    }
)

#: Refused off-site kinds: local redundancy, never disaster protection
#: (§10.3). Represented as named constants so tests and tooling can cite
#: them precisely.
OFFSITE_SAME_DRIVE = "same_drive"
OFFSITE_SECOND_DISK_SAME_HOST = "second_disk_same_host"

_OFFSITE_NEVER_KINDS = frozenset({OFFSITE_SAME_DRIVE, OFFSITE_SECOND_DISK_SAME_HOST})


@dataclass(frozen=True)
class OffSitePointer:
    """The §10.3 off-site requirement of a backup schedule (pure data).

    The off-site copy is an owner decision at deployment (backup/README
    §11: the platform provides the local copy and honest guidance, not the
    off-site copy) — the pointer RECORDS the decision and its isolation
    argument; it performs no copying.

    Attributes:
        location_kind: One of the acceptable kinds above. Same-drive and
            same-host second-disk kinds are refused with
            :class:`SameDriveOffSiteRefused` and the §10.3 statement.
        description: What the isolated copy is and why it survives the
            same event as the on-Pi copies (prose for the runbook).
    """

    location_kind: str
    description: str

    def __post_init__(self) -> None:
        if self.location_kind in _OFFSITE_NEVER_KINDS:
            raise SameDriveOffSiteRefused(
                f"off-site kind {self.location_kind!r} is refused: "
                f"{SAME_DRIVE_NOT_DISASTER_PROTECTION} A copy on the first "
                "connected drive is a storage destination; a second physical "
                "disk in the same Pi is local redundancy, still vulnerable to "
                "theft, power events and site-level damage (ARCHITECTURE §10.3)"
            )
        if self.location_kind not in _OFFSITE_KINDS:
            raise ScheduleError(
                f"unknown off-site kind {self.location_kind!r}; expected one of "
                f"{sorted(_OFFSITE_KINDS)}"
            )
        if not isinstance(self.description, str) or not self.description.strip():
            raise ScheduleError(
                "OffSitePointer.description is required — the pointer must "
                "record what the isolated copy is (fail closed)"
            )
        _refuse_secret_value("OffSitePointer.description", self.description)


#: Schedule frequencies (deployment picks one; the executor consumes it).
FREQUENCY_HOURLY = "hourly"
FREQUENCY_DAILY = "daily"
FREQUENCY_WEEKLY = "weekly"
FREQUENCY_MONTHLY = "monthly"

FREQUENCIES = frozenset(
    {FREQUENCY_HOURLY, FREQUENCY_DAILY, FREQUENCY_WEEKLY, FREQUENCY_MONTHLY}
)


@dataclass(frozen=True)
class BackupSchedule:
    """The recovery backup schedule (pure data; brief SPR2-A5-01).

    Attributes:
        name: Stable kebab-case label.
        frequency: One of :data:`FREQUENCIES`.
        retention: An approved :class:`backup.policy.RetentionPolicy` — the
            POINTER to the existing retention semantics. The schedule does
            not redefine retention and never prunes: the only prune path
            remains ``backup.policy.plan_pruning(retention, …)``, which
            fails closed without the approved policy object this field
            references. A type-foreign value is refused.
        off_site: The §10.3 off-site pointer. REQUIRED — a schedule without
            an isolated-copy requirement is refused, because the manifest's
            configuration/databases ARE the irreplaceable state §10.3
            addresses, and same-drive copies are never disaster protection.
    """

    name: str
    frequency: str
    retention: RetentionPolicy
    off_site: OffSitePointer

    def __post_init__(self) -> None:
        _validate_name(self.name, "BackupSchedule.name", ScheduleError)
        if self.frequency not in FREQUENCIES:
            raise ScheduleError(
                f"unknown frequency {self.frequency!r}; expected one of "
                f"{sorted(FREQUENCIES)}"
            )
        if not isinstance(self.retention, RetentionPolicy):
            raise ScheduleError(
                "retention must be an approved backup.policy.RetentionPolicy "
                "instance — the schedule POINTS at the existing retention "
                "semantics (approval attribution travels with the policy); "
                "type-foreign values are refused (fail closed)"
            )
        if not isinstance(self.off_site, OffSitePointer):
            raise ScheduleError(
                "off_site must be an OffSitePointer — a schedule without an "
                "isolated-copy requirement is refused (ARCHITECTURE §10.3)"
            )


# ---------------------------------------------------------------------------
# Canonical default manifest (the published contract's concrete form)
# ---------------------------------------------------------------------------


def default_recovery_items() -> Tuple[RecoveryItem, ...]:
    """The nine §11.3 items in canonical order, with the deployment
    placeholders the Pi-gated recovery executor binds.

    Secret-bearing items are marked per the established contracts: the
    Syncthing config carries GUI credentials and the API key (backup/README
    §10), the Samba passdb carries credential hashes, the secret store is
    the credentials' home, the proxy config commonly embeds access
    credentials, and the platform databases may carry credential/session
    material — all fail-closed encrypted. Secret VALUES appear nowhere.
    """
    return (
        RecoveryItem(
            category=CATEGORY_COMPOSE,
            name="compose-definitions-and-templates",
            source_patterns=(
                f"{OLYMPUS_REPO_TOKEN}/backup/compose.yaml",
                f"{OLYMPUS_REPO_TOKEN}/backup/.env.example",
                f"{OLYMPUS_REPO_TOKEN}/media/compose.yaml",
                f"{OLYMPUS_REPO_TOKEN}/media/.env.example",
            ),
            dest_convention=CATEGORY_COMPOSE,
            verification=VERIFICATION_CHECKSUM,
            description=(
                "Compose definitions and environment templates of the "
                "platform service groups. The committed template files are "
                "placeholder-only; real environment values are deployment "
                "decisions on the Pi and are never swept into this item "
                "(they belong to the encrypted config/secret-store scope)."
            ),
        ),
        RecoveryItem(
            category=CATEGORY_CONFIG,
            name="application-config",
            source_patterns=(
                f"{BACKUP_CONFIG_ROOT_TOKEN}/config/**",
                f"{MEDIA_CONFIG_ROOT_TOKEN}/**",
                f"{SAMBA_CONFIG_TOKEN}/smb.conf",
                f"{SECRET_STORE_TOKEN}/**",
            ),
            dest_convention=CATEGORY_CONFIG,
            verification=VERIFICATION_RESTORE_TEST,
            contains_secrets=True,
            secret_locations=(
                f"{BACKUP_CONFIG_ROOT_TOKEN}/config/config.xml",
                SAMBA_PASSDB_TOKEN,
                f"{SECRET_STORE_TOKEN}/**",
            ),
            encrypted_required=True,
            description=(
                "Application configuration of the deployed service groups, "
                "the host Samba configuration and the platform secret store. "
                "Secret locations are recorded on this item; secret values "
                "are never recorded anywhere in this model — they live only "
                "in the encrypted secret store (ARCHITECTURE §14, §15)."
            ),
        ),
        RecoveryItem(
            category=CATEGORY_IDENTITY,
            name="user-role-configuration",
            source_patterns=(f"{CONTROLPLANE_CONFIG_ROOT_TOKEN}/identity/**",),
            dest_convention=CATEGORY_IDENTITY,
            verification=VERIFICATION_RESTORE_TEST,
            description=(
                "User and role configuration of the platform. Account "
                "credentials are not part of this item — they live only in "
                "the encrypted secret store (ARCHITECTURE §14, §15); the "
                "manifest records locations, never values."
            ),
        ),
        RecoveryItem(
            category=CATEGORY_STORAGE_REGISTRY,
            name="storage-registry-and-allocations",
            source_patterns=(
                STORAGE_REGISTRY_DB_TOKEN,
                STORAGE_DEPENDENCY_DB_TOKEN,
                FILE_INVENTORY_DB_TOKEN,
            ),
            dest_convention=CATEGORY_STORAGE_REGISTRY,
            verification=VERIFICATION_RESTORE_TEST,
            description=(
                "The storage registry database and its companion platform "
                "metadata databases (dependency registry, file inventory). "
                "Restoring the registry re-establishes volume identity and "
                "allocation state before any dependent service starts "
                "(ARCHITECTURE §11.2, §11.4)."
            ),
        ),
        RecoveryItem(
            category=CATEGORY_NOTIFICATION_DB,
            name="notification-store",
            source_patterns=(NOTIFICATION_DB_TOKEN,),
            dest_convention=CATEGORY_NOTIFICATION_DB,
            verification=VERIFICATION_RESTORE_TEST,
            description=(
                "The dedicated notification store (monitoring, "
                "notification-schema v1): acknowledged alert history and its "
                "audit events. A §11.3 databases-and-metadata member split "
                "out explicitly because it is a dedicated database "
                "(SPR2-A7-03)."
            ),
        ),
        RecoveryItem(
            category=CATEGORY_DATABASE,
            name="platform-databases",
            source_patterns=(CONTROLPLANE_DB_TOKEN,),
            dest_convention=CATEGORY_DATABASE,
            verification=VERIFICATION_RESTORE_TEST,
            contains_secrets=True,
            secret_locations=(CONTROLPLANE_DB_TOKEN,),
            encrypted_required=True,
            description=(
                "The remaining platform databases (control-plane operational "
                "state; the future auth store). Fail-closed posture: the "
                "deployed databases may carry credential or session material, "
                "so this item requires encryption at rest in the recovery "
                "bundle (ARCHITECTURE §14)."
            ),
        ),
        RecoveryItem(
            category=CATEGORY_PROXY,
            name="reverse-proxy-config",
            source_patterns=(f"{PROXY_CONFIG_ROOT_TOKEN}/**",),
            dest_convention=CATEGORY_PROXY,
            verification=VERIFICATION_RESTORE_TEST,
            contains_secrets=True,
            secret_locations=(f"{PROXY_CONFIG_ROOT_TOKEN}/**",),
            encrypted_required=True,
            description=(
                "Reverse-proxy configuration. Fail-closed posture: proxy "
                "configurations commonly embed access credentials, so this "
                "item requires encryption at rest (ARCHITECTURE §14); the "
                "exposed surface stays LAN-only with no router port "
                "forwarding."
            ),
        ),
        RecoveryItem(
            category=CATEGORY_MONITORING,
            name="monitoring-and-alert-config",
            source_patterns=(f"{MONITORING_CONFIG_ROOT_TOKEN}/**",),
            dest_convention=CATEGORY_MONITORING,
            verification=VERIFICATION_RESTORE_TEST,
            description=(
                "Monitoring and alert configuration: alert rules, thresholds "
                "and channel definitions. Channel credentials live only in "
                "the encrypted secret store; this item carries configuration "
                "only."
            ),
        ),
        RecoveryItem(
            category=CATEGORY_INSTRUCTIONS,
            name="recovery-instructions",
            source_patterns=(
                f"{OLYMPUS_REPO_TOKEN}/backup/README.md",
                RECOVERY_RUNBOOK_TOKEN,
            ),
            dest_convention=CATEGORY_INSTRUCTIONS,
            verification=VERIFICATION_RESTORE_TEST,
            description=(
                "The recovery instructions: the backup module operations "
                "contract and the disaster-recovery runbook. The "
                "replacement-host rehearsal is the verification gate "
                "(DEVELOPMENT_PLAN §13, §14)."
            ),
        ),
    )


def default_recovery_manifest() -> RecoveryManifest:
    """The canonical §11.3 manifest (complete, ordered, fail-closed-tested)."""
    return RecoveryManifest(items=default_recovery_items())
