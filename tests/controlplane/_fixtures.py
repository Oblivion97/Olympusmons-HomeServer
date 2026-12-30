"""Fixture databases and app wiring for the control-plane test suite.

Fixture DBs only (gitignored ``tmp/``; ``*.sqlite3`` never committed) — no
real devices, no secrets. Seeding uses ONLY the published packages' public
write APIs (the same one an operator would use), so the API under test reads
realistic registry/store/inventory state.
"""

from __future__ import annotations

import os
import tempfile
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from fastapi import FastAPI
from fastapi.testclient import TestClient

from monitoring import (
    AlertSeverity,
    Audience,
    FiredAlert,
    NotificationParam,
    NotificationStore,
)
from storage.dependencies import DependencyRecord, DependencyRegistry
from storage.discovery import DiscoveredVolume
from storage.identity import VolumeIdentity
from storage.inventory import FileInventory, ScanBatch, ScanEntry
from storage.registry import StorageRegistry
from identity.sessions import SessionStore

ENV_VOLUME_DB = "OLYMPUS_VOLUME_DB"
ENV_DEPENDENCY_DB = "OLYMPUS_DEPENDENCY_DB"
ENV_NOTIFICATION_DB = "OLYMPUS_NOTIFICATION_DB"
ENV_NOTIFICATION_MUTATIONS_ENABLED = "OLYMPUS_NOTIFICATION_MUTATIONS_ENABLED"
ENV_NOTIFICATION_ACTORS = "OLYMPUS_NOTIFICATION_ACTORS"
ENV_INVENTORY_DB = "OLYMPUS_INVENTORY_DB"
ENV_INVENTORY_INGEST_ENABLED = "OLYMPUS_INVENTORY_INGEST_ENABLED"
# SPR2-A0-07 (identity/README §8.2/§9, ADR-0006): session-gate configuration.
ENV_SESSION_DB = "OLYMPUS_SESSION_DB"
ENV_SESSION_TTL_SECONDS = "OLYMPUS_SESSION_TTL_SECONDS"
ENV_LOGIN_MAX_ATTEMPTS = "OLYMPUS_LOGIN_MAX_ATTEMPTS"
ENV_LOGIN_WINDOW_SECONDS = "OLYMPUS_LOGIN_WINDOW_SECONDS"
ENV_LOGIN_GLOBAL_MAX_ATTEMPTS = "OLYMPUS_LOGIN_GLOBAL_MAX_ATTEMPTS"
ENV_LOGIN_GLOBAL_WINDOW_SECONDS = "OLYMPUS_LOGIN_GLOBAL_WINDOW_SECONDS"
ENV_LOGIN_LOCKOUT_SECONDS = "OLYMPUS_LOGIN_LOCKOUT_SECONDS"
# SPR2-A0-10 (ADR-0008): the console role-assignment file (default resolver).
ENV_ROLE_ASSIGNMENTS = "OLYMPUS_ROLE_ASSIGNMENTS"

AUTH_ENV_VARS = (
    ENV_SESSION_DB,
    ENV_SESSION_TTL_SECONDS,
    ENV_LOGIN_MAX_ATTEMPTS,
    ENV_LOGIN_WINDOW_SECONDS,
    ENV_LOGIN_GLOBAL_MAX_ATTEMPTS,
    ENV_LOGIN_GLOBAL_WINDOW_SECONDS,
    ENV_LOGIN_LOCKOUT_SECONDS,
    ENV_ROLE_ASSIGNMENTS,
)

#: Sentinel: "use the fixture role resolver" (build_world default).
FIXTURE_ROLE_RESOLVER_DEFAULT = object()

WORKSPACE_TMP = Path(__file__).resolve().parents[2] / "tmp" / "spr2-a0-01-tests"


def make_db_path(prefix: str) -> Path:
    """Unique fixture DB path: gitignored workspace ``tmp/`` first, OS temp as
    fallback (mirrors the storage suite's helper)."""
    token = uuid.uuid4().hex[:12]
    try:
        WORKSPACE_TMP.mkdir(parents=True, exist_ok=True)
        return WORKSPACE_TMP / f"{prefix}-{token}.sqlite3"
    except OSError:
        return Path(tempfile.gettempdir()) / f"olympus-{prefix}-{token}.sqlite3"


def cleanup_db_files(path: Path) -> None:
    """Remove a DB and its SQLite side files; failures raise (finding F4)."""
    target = Path(str(path))
    for suffix in ("", "-journal", "-wal", "-shm"):
        candidate = Path(str(target) + suffix)
        if not candidate.exists():
            continue
        last_error = None
        for _attempt in range(3):  # tolerate transient Windows AV locks
            try:
                candidate.unlink()
                last_error = None
                break
            except OSError as exc:
                last_error = exc
                time.sleep(0.05)
        if last_error is not None:
            raise last_error


def discovered(
    fs_uuid: str,
    label: str,
    mount: str,
    serial: str,
) -> DiscoveredVolume:
    """One mountable volume candidate shaped like a parsed ``lsblk`` entry."""
    return DiscoveredVolume(
        identity=VolumeIdentity(
            fs_uuid=fs_uuid,
            partition_uuid=f"part-{fs_uuid[:4]}-01",
            serial=serial,
            wwn="0x50000000000000" + fs_uuid[:2],
            fstype="ext4",
            label=label,
            device_hint=f"/dev/sd{label[-1]}1",
        ),
        device_path=f"/dev/sd{label[-1]}1",
        size_bytes=2_000_398_931_968,
        fstype="ext4",
        label=label,
        mount_points=(),
        mounts_root=False,
        mount_observed=True,
        source="lsblk",
    )


@dataclass
class World:
    """One seeded fixture world: the registries + the app under test.

    ``store``/``notification_db`` exist only when the world was built with
    ``with_notifications=True``; ``inventory``/``inventory_db`` only with
    ``with_inventory=True``. The fixture inventory instance shares the same
    DB path the app's own opener uses.
    """

    volume_db: Path
    dependency_db: Path
    registry: StorageRegistry
    dependencies: DependencyRegistry
    app: FastAPI
    client: TestClient
    keys: Dict[str, str] = field(default_factory=dict)  # role name → volume_key
    ids: Dict[str, int] = field(default_factory=dict)   # role name → volume id
    notification_db: Optional[Path] = None
    store: Optional[NotificationStore] = None
    notification_actors: Tuple[str, ...] = ("admin", "oncall")
    inventory_db: Optional[Path] = None
    inventory: Optional[FileInventory] = None
    #: SPR2-A0-07: the dedicated session DB fixture (``session-schema`` v1)
    #: and its store instance — present only with ``with_sessions=True`` (or
    #: an explicit injected store).
    session_db: Optional[Path] = None
    sessions: Optional[SessionStore] = None

    def close(self) -> None:
        cleanup_db_files(self.volume_db)
        cleanup_db_files(self.dependency_db)
        if self.notification_db is not None:
            cleanup_db_files(self.notification_db)
        if self.inventory_db is not None:
            cleanup_db_files(self.inventory_db)
        if self.session_db is not None and self.session_db.exists():
            cleanup_db_files(self.session_db)


def seed_volume_registry(db_path: Path) -> tuple:
    """Create the volume registry with six volumes across all five states.

    A registered(+allocations) · B pending · C unregistered (no capacity)
    D unavailable · E eject_pending(with dependencies) · F eject_pending(clean)
    Returns ``(registry, keys, ids)``.
    """
    registry = StorageRegistry(str(db_path))
    actor = "fixture-operator"
    keys: Dict[str, str] = {}
    ids: Dict[str, int] = {}

    def record(name: str, fs_uuid: str, label: str, mount: str, serial: str):
        discovered_volume = discovered(fs_uuid, label, mount, serial)
        record_obj, _created = registry.record_discovery(discovered_volume, actor=actor)
        keys[name] = record_obj.volume_key
        ids[name] = record_obj.id
        return record_obj

    # A — fully registered, capacity + reserve + both budgets.
    record("registered", "aaaa-1111-aaaa", "Media Drive Alpha", "/srv/media", "SER-FIX-000A")
    registry.transition(keys["registered"], "request_registration", actor=actor)
    registry.transition(
        keys["registered"], "approve", actor=actor,
        friendly_name="Media Drive Alpha", mount_point="/srv/media",
        capacity_bytes=2_000_000_000_000,
    )
    registry.set_reserve(keys["registered"], 20_000_000_000, actor=actor)
    registry.set_allocation(keys["registered"], "media", 800_000_000_000, actor=actor)
    registry.set_allocation(keys["registered"], "backup", 1_000_000_000_000, actor=actor)

    # B — pending approval.
    record("pending", "bbbb-1111-bbbb", "Media Drive Bravo", "/srv/media2", "SER-FIX-000B")
    registry.transition(keys["pending"], "request_registration", actor=actor)

    # C — unregistered, capacity unknown (detail must show allocation null).
    record("unregistered", "cccc-1111-cccc", "Spare Drive Charlie", "/srv/spare", "SER-FIX-000C")

    # D — unavailable (drive missing).
    record("unavailable", "dddd-1111-dddd", "Archive Drive Delta", "/srv/archive", "SER-FIX-000D")
    registry.transition(keys["unavailable"], "request_registration", actor=actor)
    registry.transition(
        keys["unavailable"], "approve", actor=actor,
        friendly_name="Archive Drive Delta", mount_point="/srv/archive",
        capacity_bytes=4_000_000_000_000,
    )
    registry.transition(keys["unavailable"], "mark_unavailable", actor=actor, note="drive not seen")

    # E — eject_pending with a full classification spread (seeded by A2's task).
    record("eject_pending", "eeee-1111-eeee", "Export Drive Echo", "/srv/export", "SER-FIX-000E")
    registry.transition(keys["eject_pending"], "request_registration", actor=actor)
    registry.transition(
        keys["eject_pending"], "approve", actor=actor,
        friendly_name="Export Drive Echo", mount_point="/srv/export",
        capacity_bytes=1_000_000_000_000,
    )
    registry.transition(keys["eject_pending"], "request_eject", actor=actor)

    # F — eject_pending with NO dependencies (preview would authorize).
    record("eject_clean", "ffff-1111-ffff", "Scratch Drive Foxtrot", "/srv/scratch", "SER-FIX-000F")
    registry.transition(keys["eject_clean"], "request_registration", actor=actor)
    registry.transition(
        keys["eject_clean"], "approve", actor=actor,
        friendly_name="Scratch Drive Foxtrot", mount_point="/srv/scratch",
        capacity_bytes=500_000_000_000,
    )
    registry.transition(keys["eject_clean"], "request_eject", actor=actor)

    return registry, keys, ids


def seed_dependency_registry(db_path: Path, keys: Dict[str, str]) -> DependencyRegistry:
    """Create the dependency registry with rows for the eject-pending volume E
    (one per classification) and one resolvable dependency for volume A."""
    dependencies = DependencyRegistry(str(db_path))
    actor = "fixture-scanner"
    eject_key = keys["eject_pending"]
    stamp = datetime.now(timezone.utc).isoformat(timespec="seconds")

    def add(volume_key, category, owner, status, resolution_action=None, path=None):
        dependencies.add(
            DependencyRecord(
                category=category,
                owner=owner,
                volume_key=volume_key,
                status=status,
                last_seen=stamp,
                path=path,
                resolution_action=resolution_action,
            ),
            actor=actor,
        )

    # E: resolved (never blocks).
    add(eject_key, "service_reference", "svc-legacy-export", "ok", resolution_action="stop")
    resolved = dependencies.find(eject_key, "service_reference", "svc-legacy-export")
    dependencies.resolve(resolved.dependency_id, actor="fixture-admin")

    # E: unknown — fail-closed BLOCK.
    add(eject_key, "application_data", "job-unverified-index", "unknown")

    # E: stale active_write — BLOCK (unaccounted activity).
    add(eject_key, "active_write", "downloader-1", "stale", path="/srv/export/inbox")

    # E: stale stored_content — advisory WARN only.
    add(eject_key, "stored_content", "media-mover", "stale")

    # E: ok with a recorded action — RESOLVABLE (blocks until resolved).
    add(eject_key, "active_read", "streamer-1", "ok", resolution_action="wait_or_stop")

    # A: one resolvable dependency (dependencies endpoint sample).
    add(keys["registered"], "active_read", "streamer-2", "ok", resolution_action="wait_or_stop")

    return dependencies


def download_pause_alert(path: str = "/srv/media/inbox/alice-private",
                         code: str = "download_paused",
                         source: str = "media") -> FiredAlert:
    """A download-path fixture alert (R7-1 redaction proof).

    Shaped like the §12 ``download_paused`` rule (info/media) but carrying a
    SENSITIVE path parameter — the real rule has no params, so this fixture
    exists precisely to prove that a sensitive download path never leaks
    through the API and renders as ``[redacted]``.
    """
    return FiredAlert(
        code=code,
        severity=AlertSeverity.INFO,
        source=source,
        template="Download paused for '{path}'",
        params=(NotificationParam(name="path", value=path, sensitive=True),),
        detail="storage pressure",
    )


def seed_notification_store(
    db_path: Path,
    actors: Tuple[str, ...] = ("admin", "oncall"),
) -> NotificationStore:
    """Create the notification store with a deterministic mixed set:

    id 1 storage_capacity_warning · resolved        (volume param, non-sensitive)
    id 2 backup_stale             · acknowledged    (folder param, SENSITIVE)
    id 3 download_paused          · active          (path param, SENSITIVE)
    id 4 backup_job_failed        · active          (job param, non-sensitive)
    id 5 storage_capacity_critical· active          (volume param, non-sensitive)
    id 6 playback_admission_rejected · active       (no params)

    Emission order is id order; ``list()`` is newest-first (id DESC).
    """
    store = NotificationStore(str(db_path), authorized_actors=actors)
    now = datetime.now(timezone.utc)

    def emit_record(alert: FiredAlert, *, ack: bool = False, resolve: bool = False):
        record, _created = store.emit(alert, actor="fixture-emitter", now=now)
        if ack:
            store.ack(record.id, actor="admin", now=now + timedelta(minutes=1))
        if resolve:
            store.resolve(record.id, actor="admin", now=now + timedelta(minutes=2))
        return record

    emit_record(FiredAlert(
        code="storage_capacity_warning",
        severity=AlertSeverity.WARNING,
        source="storage",
        template="Storage capacity warning on volume '{volume}' (level: {level})",
        params=(
            NotificationParam(name="volume", value="media-vol"),
            NotificationParam(name="level", value="warning"),
        ),
        detail="fixture",
    ), resolve=True)
    emit_record(FiredAlert(
        code="backup_stale",
        severity=AlertSeverity.WARNING,
        source="backup",
        template="Backup for '{folder}' is stale ({age_hours} h)",
        params=(
            NotificationParam(name="folder", value="/srv/backup/family-photos", sensitive=True),
            NotificationParam(name="age_hours", value="96.5"),
        ),
        detail="fixture",
    ), ack=True)
    emit_record(download_pause_alert())
    emit_record(FiredAlert(
        code="backup_job_failed",
        severity=AlertSeverity.CRITICAL,
        source="backup",
        template="Backup job failed: {job}",
        params=(NotificationParam(name="job", value="nightly-sync"),),
        detail="fixture",
    ))
    emit_record(FiredAlert(
        code="storage_capacity_critical",
        severity=AlertSeverity.CRITICAL,
        source="storage",
        template="Storage capacity critical on volume '{volume}' (level: {level})",
        params=(
            NotificationParam(name="volume", value="media-vol"),
            NotificationParam(name="level", value="critical"),
        ),
        detail="fixture",
    ))
    emit_record(FiredAlert(
        code="playback_admission_rejected",
        severity=AlertSeverity.WARNING,
        source="monitoring",
        template="Playback admission rejected for a new stream",
        detail="fixture",
    ))
    return store


def seed_file_inventory(
    db_path: Path,
    keys: Dict[str, str],
) -> FileInventory:
    """Create the §7.6 file inventory with scan batches ingested through the
    model's PUBLIC ``apply_scan`` API (the same one the API's ingest endpoint
    calls), so the explorer reads realistic inventory state:

    * volume A (registered, ``/srv/media``): 3 media files + 1 backup file —
      identity evidence fs_uuid ``aaaa-1111-aaaa`` (matches the registry).
    * volume D (unavailable, ``/srv/archive``): 1 backup file — same-path/
      different-volume probe material (its ``/srv/backup/…`` path never
      collides, but a fresh scan under A's identity evidence would refuse).
    * volume E (eject_pending, ``/srv/export``): 1 system file.
    * volume F (eject_clean, ``/srv/scratch``): 1 media file.

    A second ``apply_scan`` for volume A re-verifies one file (unchanged)
    and adds one new file, so a persisted reconciliation audit event with
    mixed counts exists for the reconciliation endpoint.
    """
    inventory = FileInventory(str(db_path))
    actor = "fixture-walker"
    stamp = "2026-12-20T12:00:00+00:00"

    inventory.apply_scan(
        ScanBatch(
            volume_key=keys["registered"],
            fs_uuid_seen_at_scan="aaaa-1111-aaaa",
            scanned_at=stamp,
            entries=(
                ScanEntry(path="/srv/media/movies/movie-a.mkv", size_bytes=4_000_000_000,
                          mtime=stamp, category="media", owner="media-library"),
                ScanEntry(path="/srv/media/movies/movie-b.mkv", size_bytes=2_500_000_000,
                          mtime=stamp, category="media", owner="media-library",
                          content_hash="sha256:" + "ab" * 32),
                ScanEntry(path="/srv/media/inbox/notes.txt", size_bytes=1200,
                          mtime=stamp, category="media", owner="downloader"),
                ScanEntry(path="/srv/media/backup/family-photos.zip", size_bytes=800_000_000,
                          mtime=stamp, category="backup", owner="backup-job"),
            ),
        ),
        actor=actor,
    )
    inventory.apply_scan(
        ScanBatch(
            volume_key=keys["unavailable"],
            fs_uuid_seen_at_scan="dddd-1111-dddd",
            scanned_at=stamp,
            entries=(
                ScanEntry(path="/srv/archive/backup/archive-2025.tar", size_bytes=10_000_000_000,
                          mtime=stamp, category="backup", owner="backup-job"),
            ),
        ),
        actor=actor,
    )
    inventory.apply_scan(
        ScanBatch(
            volume_key=keys["eject_pending"],
            fs_uuid_seen_at_scan="eeee-1111-eeee",
            scanned_at=stamp,
            entries=(
                ScanEntry(path="/srv/export/index.db", size_bytes=50_000,
                          mtime=stamp, category="system", owner="export-service"),
            ),
        ),
        actor=actor,
    )
    inventory.apply_scan(
        ScanBatch(
            volume_key=keys["eject_clean"],
            fs_uuid_seen_at_scan="ffff-1111-ffff",
            scanned_at=stamp,
            entries=(
                ScanEntry(path="/srv/scratch/scratch-file.bin", size_bytes=1,
                          mtime=stamp, category="media", owner="scratch"),
            ),
        ),
        actor=actor,
    )
    # Second scan over volume A: one file re-verified (unchanged), one new
    # file → the persisted reconciliation counts are non-trivial.
    inventory.apply_scan(
        ScanBatch(
            volume_key=keys["registered"],
            fs_uuid_seen_at_scan="aaaa-1111-aaaa",
            scanned_at="2026-12-20T13:00:00+00:00",
            entries=(
                ScanEntry(path="/srv/media/movies/movie-a.mkv", size_bytes=4_000_000_000,
                          mtime=stamp, category="media", owner="media-library"),
                ScanEntry(path="/srv/media/movies/movie-b.mkv", size_bytes=2_500_000_000,
                          mtime=stamp, category="media", owner="media-library",
                          content_hash="sha256:" + "ab" * 32),
                ScanEntry(path="/srv/media/inbox/notes.txt", size_bytes=1200,
                          mtime=stamp, category="media", owner="downloader"),
                ScanEntry(path="/srv/media/backup/family-photos.zip", size_bytes=800_000_000,
                          mtime=stamp, category="backup", owner="backup-job"),
                ScanEntry(path="/srv/media/movies/movie-c.mkv", size_bytes=3_000_000_000,
                          mtime="2026-12-20T12:30:00+00:00", category="media",
                          owner="media-library"),
            ),
        ),
        actor=actor,
        note="fixture second scan",
    )
    return inventory


def build_world(
    volume_db: Optional[Path] = None,
    dependency_db: Path | None = None,
    with_notifications: bool = False,
    notification_db: Path | None = None,
    notification_mutations_enabled: Optional[bool] = None,
    notification_actors: Tuple[str, ...] = ("admin", "oncall"),
    with_inventory: bool = False,
    inventory_db: Path | None = None,
    inventory_ingest_enabled: Optional[bool] = None,
    with_sessions: bool = False,
    session_db: Path | None = None,
    credential_verifier=None,
    session_store=None,
    gateway_policy=None,
    rate_limit_policy=None,
    login_audit_sink=None,
    role_resolver=FIXTURE_ROLE_RESOLVER_DEFAULT,
) -> World:
    """Seed the fixture registries and build the app + TestClient.

    ``with_notifications=True`` adds a notification-store fixture: the store
    is created with ``notification_actors`` (the app receives the SAME tuple
    so seeding and the app's authorization view agree) and six seeded
    records (see :func:`seed_notification_store`).
    ``with_inventory=True`` adds the §7.6 file-inventory fixture (dedicated
    DB; seeded via the model's public ``apply_scan`` — see
    :func:`seed_file_inventory`).
    ``with_sessions=True`` (SPR2-A0-07) activates the session gate: a
    dedicated ``session-schema`` v1 fixture DB is injected as
    ``session_store`` (real :class:`identity.sessions.SessionStore` — the
    gate mounts the INTEGRATED core, not a stub). The credential verifier
    defaults to the fixture ``allow_alice_wombat`` unless overridden — an
    explicit ``credential_verifier=None`` configures NO verifier (the
    fail-closed 503 posture). Passing ``session_store``/``session_db``
    explicitly overrides the fixture path; ``login_audit_sink`` captures the
    structured audit records (§9.6 invariant 7).
    ``role_resolver`` (SPR2-A0-10, ADR-0008) defaults, for gated worlds, to
    :func:`fixture_role_resolver` (``alice`` holds platform_administrator),
    so the pre-role-gate tests keep exercising an AUTHORIZED console
    subject; pass an explicit resolver to test the role gate, or ``None``
    to configure NO resolver (the fail-closed 503 posture).
    """
    volume_db = volume_db or make_db_path("volume")
    dependency_db = dependency_db or make_db_path("dependency")
    registry, keys, ids = seed_volume_registry(volume_db)
    dependencies = seed_dependency_registry(dependency_db, keys)
    store: Optional[NotificationStore] = None
    if with_notifications:
        notification_db = notification_db or make_db_path("notifications")
        store = seed_notification_store(notification_db, actors=notification_actors)
    inventory: Optional[FileInventory] = None
    if with_inventory:
        inventory_db = inventory_db or make_db_path("inventory")
        inventory = seed_file_inventory(inventory_db, keys)
    from controlplane.app import create_app

    sessions: Optional[SessionStore] = None
    if session_store is not None:
        sessions = session_store
    elif with_sessions:
        session_db = Path(session_db) if session_db is not None else None
        session_db = session_db or make_db_path("sessions")
        sessions = SessionStore(str(session_db))
    elif session_db is not None:
        session_db = Path(session_db)

    auth_kwargs: Dict[str, object] = {}
    if with_sessions or session_store is not None or session_db is not None:
        auth_kwargs["session_store"] = sessions
        if credential_verifier is not None:
            auth_kwargs["credential_verifier"] = credential_verifier
        if gateway_policy is not None:
            auth_kwargs["gateway_policy"] = gateway_policy
        if rate_limit_policy is not None:
            auth_kwargs["rate_limit_policy"] = rate_limit_policy
        if login_audit_sink is not None:
            auth_kwargs["login_audit_sink"] = login_audit_sink
        if role_resolver is FIXTURE_ROLE_RESOLVER_DEFAULT:
            auth_kwargs["role_resolver"] = fixture_role_resolver
        elif role_resolver is not None:
            auth_kwargs["role_resolver"] = role_resolver

    app = create_app(
        volume_db=str(volume_db),
        dependency_db=str(dependency_db),
        notification_db=str(notification_db) if notification_db is not None else None,
        notification_mutations_enabled=notification_mutations_enabled,
        notification_actors=notification_actors if with_notifications else None,
        inventory_db=str(inventory_db) if inventory_db is not None else None,
        inventory_ingest_enabled=inventory_ingest_enabled,
        **auth_kwargs,
    )
    client = TestClient(app)
    return World(
        volume_db=volume_db,
        dependency_db=dependency_db,
        registry=registry,
        dependencies=dependencies,
        app=app,
        client=client,
        keys=keys,
        ids=ids,
        notification_db=notification_db,
        store=store,
        notification_actors=notification_actors,
        inventory_db=inventory_db,
        inventory=inventory,
        session_db=session_db,
        sessions=sessions,
    )


def clear_env() -> None:
    """Remove the env configuration so factory defaults are deterministic."""
    os.environ.pop(ENV_VOLUME_DB, None)
    os.environ.pop(ENV_DEPENDENCY_DB, None)
    os.environ.pop(ENV_NOTIFICATION_DB, None)
    os.environ.pop(ENV_NOTIFICATION_MUTATIONS_ENABLED, None)
    os.environ.pop(ENV_NOTIFICATION_ACTORS, None)
    os.environ.pop(ENV_INVENTORY_DB, None)
    os.environ.pop(ENV_INVENTORY_INGEST_ENABLED, None)
    # SPR2-A0-07: the session gate must be env-inactive for the legacy
    # (zero-regression) surface and for every test that configures the gate
    # explicitly — a leaked OLYMPUS_SESSION_DB would silently gate others.
    for name in AUTH_ENV_VARS:
        os.environ.pop(name, None)


# ---------------------------------------------------------------------------
# SPR2-A0-07 auth fixtures (fixture verifier ONLY — the real credential
# verifier is deployment-side, R2/Pi-gated; identity/README §9.1, ADR-0006 §3)
# ---------------------------------------------------------------------------

FIXTURE_SUBJECT = "alice"
FIXTURE_CREDENTIAL = "correct-horse-battery"
#: Credential deliberately distinct from FIXTURE_CREDENTIAL for denies.
FIXTURE_WRONG_CREDENTIAL = "wrong-horse-battery"


def fixture_verifier(subject, credential) -> bool:
    """The development/testing credential verifier (a fixture, never
    trusted as the deployment verifier): ``alice`` + the fixed fixture
    credential only, returning a real ``bool`` (the core's contract)."""
    return subject == FIXTURE_SUBJECT and credential == FIXTURE_CREDENTIAL


def login_token(world: World, subject: str = FIXTURE_SUBJECT,
                credential: str = FIXTURE_CREDENTIAL,
                device_label: Optional[str] = None) -> str:
    """Log in through the REAL route and return the bearer token (opaque
    session id). Fails loudly if the login is not 200."""
    body = {"subject": subject, "credential": credential}
    if device_label is not None:
        body["device_label"] = device_label
    response = world.client.post("/api/v1/auth/login", json=body)
    if response.status_code != 200:
        raise AssertionError(f"fixture login failed: {response.status_code} "
                             f"{response.json()}")
    return response.json()["access_token"]


def bearer(token: str) -> Dict[str, str]:
    """Authorization-header shorthand for the Bearer presentation."""
    return {"Authorization": f"Bearer {token}"}


#: SPR2-A0-10 (ADR-0008): the fixture console role assignment — the fixture
#: subject is the Platform Administrator; everyone else holds no role.
FIXTURE_ROLE_ASSIGNMENTS = {FIXTURE_SUBJECT: ("platform_administrator",)}


def fixture_role_resolver(subject):
    """The development/testing role resolver (a fixture — the deployment
    configures ``OLYMPUS_ROLE_ASSIGNMENTS`` or injects its own)."""
    return FIXTURE_ROLE_ASSIGNMENTS.get(subject, ())
