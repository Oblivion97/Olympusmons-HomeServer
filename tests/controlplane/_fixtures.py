"""Fixture databases and app wiring for the control-plane test suite.

Fixture DBs only (gitignored ``tmp/``; ``*.sqlite3`` never committed) — no
real devices, no secrets. Seeding uses ONLY the published packages' public
write APIs (the same one an operator would use), so the API under test reads
realistic registry state.
"""

from __future__ import annotations

import os
import tempfile
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Dict, Optional

from fastapi import FastAPI
from fastapi.testclient import TestClient

from storage.dependencies import DependencyRecord, DependencyRegistry
from storage.discovery import DiscoveredVolume
from storage.identity import VolumeIdentity
from storage.registry import StorageRegistry

ENV_VOLUME_DB = "OLYMPUS_VOLUME_DB"
ENV_DEPENDENCY_DB = "OLYMPUS_DEPENDENCY_DB"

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
    """One seeded fixture world: both registries + the app under test."""

    volume_db: Path
    dependency_db: Path
    registry: StorageRegistry
    dependencies: DependencyRegistry
    app: FastAPI
    client: TestClient
    keys: Dict[str, str] = field(default_factory=dict)  # role name → volume_key
    ids: Dict[str, int] = field(default_factory=dict)   # role name → volume id

    def close(self) -> None:
        cleanup_db_files(self.volume_db)
        cleanup_db_files(self.dependency_db)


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


def build_world(
    volume_db: Optional[Path] = None,
    dependency_db: Path | None = None,
) -> World:
    """Seed both fixture registries and build the app + TestClient."""
    volume_db = volume_db or make_db_path("volume")
    dependency_db = dependency_db or make_db_path("dependency")
    registry, keys, ids = seed_volume_registry(volume_db)
    dependencies = seed_dependency_registry(dependency_db, keys)
    from controlplane.app import create_app

    app = create_app(volume_db=str(volume_db), dependency_db=str(dependency_db))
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
    )


def clear_env() -> None:
    """Remove the env configuration so factory defaults are deterministic."""
    os.environ.pop(ENV_VOLUME_DB, None)
    os.environ.pop(ENV_DEPENDENCY_DB, None)
