"""Drive discovery: parse ``lsblk --json`` (with ``blkid`` fallback) and
classify discovered volumes against the registry.

Rules (ARCHITECTURE §7.2, §20; DEVELOPMENT_PLAN §6-3A):

* Discovery is **read-only**. It never mounts, formats, repairs or alters
  anything; all system interaction goes through the read-only
  :class:`~storage.adapter.CommandRunner`.
* Volumes are surfaced from any probed node that carries a filesystem
  (``fstype`` present): partitions, whole-disk filesystems and LUKS-mapped
  filesystems.  ``swap``/pseudo filesystems are not data volumes and are
  skipped.
* Stable identifiers are filesystem UUID (primary), partition UUID, and the
  disk serial/WWN where the kernel reports them.  Device names (``/dev/sdX``)
  are carried as runtime hints only — never as identity.
* Classification against the registry: ``new`` (not registered), ``known``
  (already registered), ``duplicate`` (the same stable key appears more than
  once in one scan — e.g. a cloned UUID), ``unknown`` (no stable identity
  derivable — never auto-registered, never guessed).
* A volume that currently mounts at ``/`` is flagged (``mounts_root``): the
  registry refuses to register it as a managed external volume (the root
  filesystem is system storage, not managed bulk storage).
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from enum import Enum
from typing import List, Optional, Sequence, Tuple

from .adapter import CommandRunner
from .identity import VolumeIdentity

__all__ = [
    "DiscoveredDevice",
    "DiscoveredPartition",
    "DiscoveredVolume",
    "DiscoveryError",
    "DiscoveryResult",
    "ScanClassification",
    "VolumeClass",
    "classify_scan",
    "discover_volumes",
    "parse_blkid_json",
    "parse_lsblk_json",
]

LSBLK_OUTPUT_COLUMNS = "NAME,PATH,TYPE,SIZE,UUID,PARTUUID,FSTYPE,LABEL,MOUNTPOINT,SERIAL,WWN,MODEL"

#: Node types that are not physical drives and are ignored at the top level.
_NON_DISK_TYPES = frozenset({"loop", "ram", "rom", "zram"})
#: Filesystem types that are not managed data volumes.
_NON_VOLUME_FSTYPES = frozenset({"swap", "squashfs", "proc", "sysfs", "tmpfs", "devtmpfs"})


class DiscoveryError(Exception):
    """Discovery could not produce a trustworthy result (fail closed)."""


class VolumeClass(str, Enum):
    """Registry-relative classification of a discovered volume."""

    NEW = "new"
    KNOWN = "known"
    DUPLICATE = "duplicate"
    UNKNOWN = "unknown"


# --------------------------------------------------------------------------
# Data model
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class DiscoveredPartition:
    """One partition as reported by the prober (runtime hints only)."""

    name: str
    path: str
    type: str = "part"
    size_bytes: Optional[int] = None
    fstype: Optional[str] = None
    fs_uuid: Optional[str] = None
    partuuid: Optional[str] = None
    label: Optional[str] = None
    mount_points: Tuple[str, ...] = ()


@dataclass(frozen=True)
class DiscoveredDevice:
    """One physical drive as reported by the prober (runtime hints only)."""

    name: str
    path: str
    size_bytes: Optional[int] = None
    model: Optional[str] = None
    serial: Optional[str] = None
    wwn: Optional[str] = None
    partitions: Tuple[DiscoveredPartition, ...] = ()


@dataclass(frozen=True)
class DiscoveredVolume:
    """A filesystem volume candidate surfaced by discovery.

    ``identity`` is the stable identity (never a device path); ``device_path``
    is the runtime ``/dev/...`` hint for operator display only.

    ``mount_observed`` (finding F3): ``True`` only when the prober could
    observe mount state (the ``lsblk`` path).  The ``blkid`` fallback cannot
    observe mounts, so ``mount_observed`` is ``False`` there and ``mounts_root``
    is meaningless — such a volume cannot be proven NOT to be the root
    filesystem and the registry refuses to record it.
    """

    identity: VolumeIdentity
    device_path: str
    size_bytes: Optional[int] = None
    fstype: Optional[str] = None
    label: Optional[str] = None
    mount_points: Tuple[str, ...] = ()
    mounts_root: bool = False
    mount_observed: bool = False
    source: str = "lsblk"

    @property
    def stable_key(self) -> Optional[str]:
        return self.identity.stable_key


@dataclass(frozen=True)
class DiscoveryResult:
    """Outcome of one discovery scan."""

    volumes: Tuple[DiscoveredVolume, ...] = ()
    devices: Tuple[DiscoveredDevice, ...] = ()
    source: str = "lsblk"
    warnings: Tuple[str, ...] = ()

    def __iter__(self):
        return iter(self.volumes)


@dataclass(frozen=True)
class ScanClassification:
    """Classification of one discovered volume against the registry."""

    volume: DiscoveredVolume
    kind: VolumeClass
    stable_key: Optional[str]
    existing_volume_id: Optional[int] = None
    duplicate_occurrences: int = 1
    note: str = ""


# --------------------------------------------------------------------------
# Parsing helpers
# --------------------------------------------------------------------------


def _parse_size(value) -> Optional[int]:
    """Parse an lsblk size value (bytes when ``-b`` is used)."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value if value >= 0 else None
    if isinstance(value, float):
        return int(value) if value >= 0 else None
    if isinstance(value, str):
        cleaned = value.strip()
        if cleaned.endswith("B") and cleaned[:-1].isdigit():
            cleaned = cleaned[:-1]
        if cleaned.isdigit():
            return int(cleaned)
    return None  # human-readable sizes are not machine-identifiable


def _clean_str(value) -> Optional[str]:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _mount_points(node: dict) -> Tuple[str, ...]:
    points: List[str] = []
    raw = node.get("mountpoint")
    if isinstance(raw, str) and raw.strip() not in ("", "[SWAP]"):
        points.append(raw.strip())
    raw_list = node.get("mountpoints")
    if isinstance(raw_list, list):
        for item in raw_list:
            if isinstance(item, str) and item.strip() not in ("", "[SWAP]"):
                points.append(item.strip())
    seen = set()
    ordered = []
    for point in points:
        if point not in seen:
            seen.add(point)
            ordered.append(point)
    return tuple(ordered)


def _device_path(node: dict) -> str:
    path = _clean_str(node.get("path"))
    if path:
        return path
    name = _clean_str(node.get("name")) or "unknown"
    return name if name.startswith("/dev/") else "/dev/" + name


def _build_volume(node: dict, *, device_path: str, partuuid: Optional[str],
                  serial: Optional[str], wwn: Optional[str]) -> DiscoveredVolume:
    fstype = _clean_str(node.get("fstype"))
    identity = VolumeIdentity(
        fs_uuid=_clean_str(node.get("uuid")),
        partition_uuid=partuuid,
        serial=serial,
        wwn=wwn,
        fstype=fstype,
        label=_clean_str(node.get("label")),
        device_hint=device_path,
    )
    mounts = _mount_points(node)
    return DiscoveredVolume(
        identity=identity,
        device_path=device_path,
        size_bytes=_parse_size(node.get("size")),
        fstype=fstype,
        label=_clean_str(node.get("label")),
        mount_points=mounts,
        mounts_root="/" in mounts,
        mount_observed=True,  # lsblk observes mount state (finding F3)
        source="lsblk",
    )


@dataclass
class _WalkState:
    """Mutable state threaded through the lsblk tree walk."""

    serial: Optional[str] = None
    wwn: Optional[str] = None
    nearest_partuuid: Optional[str] = None


def _walk_lsblk(
    node: dict,
    state: _WalkState,
    devices: List[DiscoveredDevice],
    pending_partitions: List[List[DiscoveredPartition]],
    volumes: List[DiscoveredVolume],
    warnings: List[str],
) -> None:
    if not isinstance(node, dict):
        warnings.append("lsblk: non-object node ignored")
        return
    node_type = _clean_str(node.get("type")) or "unknown"
    node_name = _clean_str(node.get("name")) or "unknown"
    node_path = _device_path(node)
    node_partuuid = _clean_str(node.get("partuuid"))

    if node_type in _NON_DISK_TYPES:
        return  # loop/ram devices are never managed drives

    is_disk = node_type == "disk"
    if is_disk:
        devices.append(
            DiscoveredDevice(
                name=node_name,
                path=node_path,
                size_bytes=_parse_size(node.get("size")),
                model=_clean_str(node.get("model")),
                serial=_clean_str(node.get("serial")),
                wwn=_clean_str(node.get("wwn")),
            )
        )
        pending_partitions.append([])
        state = _WalkState(
            serial=_clean_str(node.get("serial")),
            wwn=_clean_str(node.get("wwn")),
        )
    elif node_type in ("part", "crypt", "lvm", "dm"):
        if node_type == "part":
            if devices:
                pending_partitions[-1].append(
                    DiscoveredPartition(
                        name=node_name,
                        path=node_path,
                        type=node_type,
                        size_bytes=_parse_size(node.get("size")),
                        fstype=_clean_str(node.get("fstype")),
                        fs_uuid=_clean_str(node.get("uuid")),
                        partuuid=node_partuuid,
                        label=_clean_str(node.get("label")),
                        mount_points=_mount_points(node),
                    )
                )
            else:
                warnings.append(f"partition {node_name!r} seen before its parent disk")
        # remember the nearest partition UUID for children of this node
        if node_partuuid:
            state = _WalkState(
                serial=state.serial,
                wwn=state.wwn,
                nearest_partuuid=node_partuuid,
            )

    if _clean_str(node.get("fstype")) is not None:
        fstype = _clean_str(node.get("fstype"))
        if fstype.lower() in _NON_VOLUME_FSTYPES:
            pass  # swap/pseudo filesystems are not managed volumes
        else:
            volumes.append(
                _build_volume(
                    node,
                    device_path=node_path,
                    partuuid=node_partuuid or state.nearest_partuuid,
                    serial=state.serial,
                    wwn=state.wwn,
                )
            )

    children = node.get("children")
    if isinstance(children, list):
        for child in children:
            _walk_lsblk(child, state, devices, pending_partitions, volumes, warnings)
        # restore partition-UUID scope after leaving this node's subtree
        if node_type in ("part", "crypt", "lvm", "dm") and node_partuuid:
            state.nearest_partuuid = None


def parse_lsblk_json(text: str) -> Tuple[List[DiscoveredDevice], List[DiscoveredVolume], List[str]]:
    """Parse ``lsblk --json`` output into devices and volume candidates."""
    warnings: List[str] = []
    devices: List[DiscoveredDevice] = []
    volumes: List[DiscoveredVolume] = []
    try:
        payload = json.loads(text)
    except (json.JSONDecodeError, ValueError) as exc:
        raise DiscoveryError(f"lsblk output is not valid JSON: {exc}") from exc
    if not isinstance(payload, dict) or not isinstance(payload.get("blockdevices"), list):
        raise DiscoveryError("lsblk JSON is missing the 'blockdevices' array")
    pending_partitions: List[List[DiscoveredPartition]] = []
    for node in payload["blockdevices"]:
        if not isinstance(node, dict):
            warnings.append("lsblk: non-object blockdevice entry ignored")
            continue
        state = _WalkState()
        _walk_lsblk(node, state, devices, pending_partitions, volumes, warnings)
    finalized = [
        DiscoveredDevice(
            name=dev.name,
            path=dev.path,
            size_bytes=dev.size_bytes,
            model=dev.model,
            serial=dev.serial,
            wwn=dev.wwn,
            partitions=tuple(pending_partitions[idx]),
        )
        for idx, dev in enumerate(devices)
    ]
    return finalized, volumes, warnings


def parse_blkid_json(text: str) -> Tuple[List[DiscoveredVolume], List[str]]:
    """Parse ``blkid -o json`` output (fallback prober).

    blkid does not report serial/WWN or sizes; identities fall back to the
    filesystem/partition UUIDs it does report.  Mount state is not observable
    via blkid (documented limitation of the fallback path).
    """
    warnings: List[str] = []
    volumes: List[DiscoveredVolume] = []
    try:
        payload = json.loads(text)
    except (json.JSONDecodeError, ValueError) as exc:
        raise DiscoveryError(f"blkid output is not valid JSON: {exc}") from exc
    if not isinstance(payload, dict) or not isinstance(payload.get("blockdevices"), list):
        raise DiscoveryError("blkid JSON is missing the 'blockdevices' array")
    for entry in payload["blockdevices"]:
        if not isinstance(entry, dict):
            warnings.append("blkid: non-object entry ignored")
            continue
        fstype = _clean_str(entry.get("type"))
        if fstype is not None and fstype.lower() in _NON_VOLUME_FSTYPES:
            continue
        fs_uuid = _clean_str(entry.get("uuid"))
        partuuid = _clean_str(entry.get("partuuid"))
        if fs_uuid is None and partuuid is None:
            warnings.append(
                f"blkid: entry {_clean_str(entry.get('name'))!r} has no UUID; "
                "not a stable volume candidate"
            )
            continue
        path = _clean_str(entry.get("name")) or "unknown"
        volumes.append(
            DiscoveredVolume(
                identity=VolumeIdentity(
                    fs_uuid=fs_uuid,
                    partition_uuid=partuuid,
                    fstype=fstype,
                    label=_clean_str(entry.get("label")),
                    device_hint=path,
                ),
                device_path=path,
                size_bytes=None,
                fstype=fstype,
                label=_clean_str(entry.get("label")),
                mount_points=(),
                mounts_root=False,
                source="blkid",
            )
        )
    return volumes, warnings


# --------------------------------------------------------------------------
# Scan
# --------------------------------------------------------------------------


def discover_volumes(runner: CommandRunner) -> DiscoveryResult:
    """Run one read-only discovery scan.

    Primary prober: ``lsblk -b --json``.  If it is unavailable or fails, the
    fallback prober ``blkid -o json`` is used (no sizes/mounts/serials there —
    documented limitation).  If both fail, :class:`DiscoveryError` is raised:
    a scan that cannot be trusted must fail closed, never guess.
    """
    warnings: List[str] = []
    result = None
    try:
        result = runner.run(
            ["lsblk", "-b", "--json", "--output", LSBLK_OUTPUT_COLUMNS],
            timeout_s=15.0,
        )
    except Exception as exc:  # CommandNotAllowed/Unavailable/Failed
        warnings.append(f"lsblk unavailable: {exc}")
    if result is not None and result.ok:
        try:
            devices, volumes, lsblk_warnings = parse_lsblk_json(result.stdout)
            warnings.extend(lsblk_warnings)
            return DiscoveryResult(
                volumes=tuple(volumes),
                devices=tuple(devices),
                source="lsblk",
                warnings=tuple(warnings),
            )
        except DiscoveryError as exc:
            warnings.append(f"lsblk parse failed: {exc}")
    elif result is not None:
        warnings.append(f"lsblk failed (exit {result.exit_code}): {result.stderr.strip()}")

    # Fallback prober
    try:
        blkid_result = runner.run(["blkid", "-o", "json"], timeout_s=15.0)
    except Exception as exc:
        raise DiscoveryError(f"both lsblk and blkid probes failed: {exc}") from exc
    if not blkid_result.ok:
        raise DiscoveryError(
            f"both lsblk and blkid probes failed (blkid exit {blkid_result.exit_code}: "
            f"{blkid_result.stderr.strip()})"
        )
    volumes, blkid_warnings = parse_blkid_json(blkid_result.stdout)
    warnings.extend(blkid_warnings)
    return DiscoveryResult(
        volumes=tuple(volumes),
        devices=(),
        source="blkid",
        warnings=tuple(warnings),
    )


def classify_scan(
    discovered: Sequence[DiscoveredVolume],
    registry,
) -> Tuple[ScanClassification, ...]:
    """Classify each discovered volume: new / known / duplicate / unknown.

    ``registry`` must provide ``find_by_key(stable_key)`` returning a record
    with ``id`` or ``None``.  Within one scan, the same stable key appearing
    on more than one probed node is classified ``duplicate`` (a clone or
    corrupted filesystem) — the caller must not register duplicates silently.
    """
    key_counts: dict = {}
    for vol in discovered:
        key = vol.stable_key
        if key is not None:
            key_counts[key] = key_counts.get(key, 0) + 1

    results: List[ScanClassification] = []
    for vol in discovered:
        key = vol.stable_key
        if key is None:
            results.append(
                ScanClassification(
                    volume=vol,
                    kind=VolumeClass.UNKNOWN,
                    stable_key=None,
                    note="no stable identity (no fs/partition UUID, no serial/WWN)",
                )
            )
            continue
        occurrences = key_counts.get(key, 1)
        existing = registry.find_by_key(key) if registry is not None else None
        existing_id = getattr(existing, "id", None) if existing is not None else None
        if occurrences > 1:
            results.append(
                ScanClassification(
                    volume=vol,
                    kind=VolumeClass.DUPLICATE,
                    stable_key=key,
                    existing_volume_id=existing_id,
                    duplicate_occurrences=occurrences,
                    note=(
                        f"same stable identity appears {occurrences} times in this scan; "
                        "possible clone/copy — do not register without owner review"
                    ),
                )
            )
            continue
        if existing is not None:
            results.append(
                ScanClassification(
                    volume=vol,
                    kind=VolumeClass.KNOWN,
                    stable_key=key,
                    existing_volume_id=existing_id,
                    note="already registered",
                )
            )
        else:
            results.append(
                ScanClassification(
                    volume=vol,
                    kind=VolumeClass.NEW,
                    stable_key=key,
                    note="not registered yet",
                )
            )
    return tuple(results)
