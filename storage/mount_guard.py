"""Mount-safety guard and write-guard (ARCHITECTURE §7.6, §11.2; brief
SPR1-A2-01 criterion 5).

Core contract (published for A4/A5/Phase 5 — see ``storage/README.md``)::

    verify_expected_volume(mount_point, expected) -> MountSafetyDecision

The guard answers one question: **is the filesystem reachable at
``mount_point`` exactly the volume we expect?**  It must be consulted before
every write (and before dependent services start).  It fails closed:

* mount absent (probe found no mount for the path) → refuse;
* observed identity unknown (the filesystem exposes no usable UUID) → refuse;
* observed identity mismatches the expected volume — including the classic
  §7.6 scenario *same mount path, different device* and the §11.2 scenario
  *bare directory on the root filesystem after a drive disappeared* → refuse;
* the probe itself is unavailable (wrong OS, missing binary) → refuse.

**There is no fallback to the root filesystem — ever.**  A bare directory is
never treated as its volume: when a drive is gone, ``findmnt`` resolves the
path to the root filesystem, whose identity mismatches the expected volume,
and the write is refused.
"""

from __future__ import annotations

import json
import posixpath
from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import List, Optional, Tuple

from .adapter import CommandRunner, CommandUnavailable
from .identity import VolumeIdentity

__all__ = [
    "IdentityMismatchError",
    "IdentityUnknownError",
    "LinuxMountProbe",
    "MountAbsentError",
    "MountObservation",
    "MountProbe",
    "MountSafetyDecision",
    "MountSafetyError",
    "MountSafetyGuard",
    "ProbeUnavailableError",
    "WriteGuard",
    "decide_mount_safety",
    "verify_expected_volume",
]


class MountSafetyError(Exception):
    """Base class for refused write attempts (each carries its decision)."""

    def __init__(
        self,
        message: str,
        decision: Optional["MountSafetyDecision"] = None,
    ) -> None:
        super().__init__(message)
        self.decision = decision


class MountAbsentError(MountSafetyError):
    """The expected mount is absent — never write to the bare directory."""


class IdentityMismatchError(MountSafetyError):
    """A different filesystem (or the root fs) is live at the mount point."""


class IdentityUnknownError(MountSafetyError):
    """The live filesystem could not be identified — refuse (fail closed)."""


class ProbeUnavailableError(MountSafetyError):
    """The mount/identity probe could not run — refuse (fail closed)."""


@dataclass(frozen=True)
class MountObservation:
    """What the prober observed for one path (or that nothing was found)."""

    requested_path: str
    mount_point: Optional[str] = None
    source: Optional[str] = None
    fstype: Optional[str] = None
    fs_uuid: Optional[str] = None
    partuuid: Optional[str] = None
    observed: bool = True


@dataclass(frozen=True)
class MountSafetyDecision:
    """Outcome of one guard evaluation (immutable, auditable)."""

    allowed: bool
    reason: str  # ok | mount_absent | identity_mismatch | identity_unknown | probe_unavailable
    detail: str
    expected_key: Optional[str] = None
    observed_fs_uuid: Optional[str] = None
    observed_partuuid: Optional[str] = None


def _clean(value) -> Optional[str]:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


# --------------------------------------------------------------------------
# Pure decision logic
# --------------------------------------------------------------------------


def decide_mount_safety(
    observation: MountObservation,
    expected: VolumeIdentity,
) -> MountSafetyDecision:
    """Pure mount-safety decision (unit-tested; the prober is pluggable)."""
    expected_key = expected.stable_key
    if not observation.observed:
        return MountSafetyDecision(
            allowed=False,
            reason="mount_absent",
            detail=(
                f"no mount found for {observation.requested_path!r}; refusing write — "
                "the expected volume is absent and writing would fall back to the "
                "root filesystem (ARCHITECTURE §11.2)"
            ),
            expected_key=expected_key,
        )
    observed_fs_uuid = observation.fs_uuid
    observed_partuuid = observation.partuuid
    if observed_fs_uuid is None and observed_partuuid is None:
        return MountSafetyDecision(
            allowed=False,
            reason="identity_unknown",
            detail=(
                f"filesystem at {observation.requested_path!r} exposes no usable "
                "identifier (no fs/partition UUID); refusing write (fail closed)"
            ),
            expected_key=expected_key,
        )
    if expected.matches_observation(
        observed_fs_uuid=observed_fs_uuid,
        observed_partuuid=observed_partuuid,
    ):
        return MountSafetyDecision(
            allowed=True,
            reason="ok",
            detail=(
                f"identity verified at {observation.requested_path!r}: "
                f"fs_uuid={observed_fs_uuid!r}"
            ),
            expected_key=expected_key,
            observed_fs_uuid=observed_fs_uuid,
            observed_partuuid=observed_partuuid,
        )
    context = ""
    if observation.mount_point == "/" or observation.source in (None, "/"):
        context = (
            " the observed filesystem is the ROOT filesystem — this is the "
            "missing-mount fallback the guard exists to prevent"
        )
    return MountSafetyDecision(
        allowed=False,
        reason="identity_mismatch",
        detail=(
            f"identity mismatch at {observation.requested_path!r}: expected "
            f"{expected_key!r}, observed fs_uuid={observed_fs_uuid!r} "
            f"partuuid={observed_partuuid!r}; refusing write — never fall back "
            f"to the root filesystem (ARCHITECTURE §7.6, §11.2).{context}"
        ),
        expected_key=expected_key,
        observed_fs_uuid=observed_fs_uuid,
        observed_partuuid=observed_partuuid,
    )


# --------------------------------------------------------------------------
# Prober
# --------------------------------------------------------------------------


class MountProbe(ABC):
    """Adapter interface for observing the live mount state of a path."""

    @abstractmethod
    def probe(self, path: str) -> MountObservation:
        """Return the observation for ``path`` (observed=False when absent).

        Raises :class:`ProbeUnavailableError` when the probe cannot run at
        all (missing binary/platform) so callers fail closed.
        """


def _split_source(source: str) -> Tuple[Optional[str], Optional[str], Optional[str]]:
    """Split a findmnt SOURCE into (device, fs_uuid, partuuid).

    Handles canonical forms such as ``UUID=…``, ``PARTUUID=…`` and btrfs
    ``/dev/sda1[/subvol]`` notation.
    """
    upper = source.upper()
    if upper.startswith("UUID="):
        return None, source[5:].split("[", 1)[0] or None, None
    if upper.startswith("PARTUUID="):
        return None, None, source[9:].split("[", 1)[0] or None
    device = source.split("[", 1)[0].strip() or None
    return device, None, None


class LinuxMountProbe(MountProbe):
    """Linux realization of :class:`MountProbe` via the read-only runner.

    Uses ``findmnt --json -T <path>`` to resolve the filesystem that contains
    the path, then ``blkid -o json <source>`` to obtain its filesystem UUID
    (primary) and partition UUID (fallback).  When ``findmnt`` itself reports
    a canonical ``UUID=…`` source, blkid is skipped.
    """

    def __init__(self, runner: CommandRunner) -> None:
        self._runner = runner

    def probe(self, path: str) -> MountObservation:
        requested = posixpath.normpath(str(path))
        try:
            findmnt = self._runner.run(["findmnt", "--json", "-T", requested], timeout_s=10.0)
        except CommandUnavailable as exc:
            raise ProbeUnavailableError(f"mount probe unavailable: {exc}", decision=None) from exc
        except Exception as exc:  # CommandNotAllowed or unexpected
            raise ProbeUnavailableError(f"mount probe failed: {exc}", decision=None) from exc
        if not findmnt.ok:
            # No mount contains this path (e.g. the path does not exist).
            return MountObservation(requested_path=requested, observed=False)
        try:
            payload = json.loads(findmnt.stdout)
        except (json.JSONDecodeError, ValueError) as exc:
            raise ProbeUnavailableError(
                f"findmnt output not parseable: {exc}", decision=None
            ) from exc
        entry = self._select_entry(payload, requested)
        if entry is None:
            return MountObservation(requested_path=requested, observed=False)
        mount_point = _clean(entry.get("target"))
        source = _clean(entry.get("source"))
        fstype = _clean(entry.get("fstype"))
        device, fs_uuid, partuuid = (
            _split_source(source) if source else (None, None, None)
        )
        if device is not None and fs_uuid is None:
            blkid_obs = self._blkid(device)
            if blkid_obs is not None:
                fs_uuid, partuuid = blkid_obs
        return MountObservation(
            requested_path=requested,
            mount_point=mount_point,
            source=source,
            fstype=fstype,
            fs_uuid=fs_uuid,
            partuuid=partuuid,
            observed=True,
        )

    def _blkid(self, device: str) -> Tuple[Optional[str], Optional[str]]:
        """Probe one device with ``blkid``; unknown identity on any failure."""
        try:
            result = self._runner.run(["blkid", "-o", "json", device], timeout_s=10.0)
        except Exception:
            return None, None
        if not result.ok:
            return None, None
        try:
            payload = json.loads(result.stdout)
        except (json.JSONDecodeError, ValueError):
            return None, None
        entries = payload.get("blockdevices") if isinstance(payload, dict) else None
        if not isinstance(entries, list) or not entries:
            return None, None
        entry = entries[0]
        if not isinstance(entry, dict):
            return None, None
        return _clean(entry.get("uuid")), _clean(entry.get("partuuid"))

    @staticmethod
    def _select_entry(payload: dict, requested: str) -> Optional[dict]:
        filesystems = payload.get("filesystems") if isinstance(payload, dict) else None
        if not isinstance(filesystems, list) or not filesystems:
            return None

        def matches(entry: dict, target: str) -> Optional[dict]:
            if _clean(entry.get("target")) == target:
                return entry
            for child in entry.get("children") or []:
                if isinstance(child, dict):
                    found = matches(child, target)
                    if found is not None:
                        return found
            return None

        for entry in filesystems:
            if not isinstance(entry, dict):
                continue
            exact = matches(entry, requested)
            if exact is not None:
                return exact
        # The first entry is the containing mount (findmnt -T semantics).
        first = filesystems[0]
        return first if isinstance(first, dict) else None


# --------------------------------------------------------------------------
# Guard
# --------------------------------------------------------------------------


class MountSafetyGuard:
    """Verify the live mount state against an expected volume identity."""

    def __init__(self, probe: MountProbe) -> None:
        self._probe = probe

    def verify_expected_volume(
        self, mount_point: str, expected: VolumeIdentity
    ) -> MountSafetyDecision:
        """Guard contract: verify the volume at ``mount_point`` is ``expected``."""
        if not isinstance(expected, VolumeIdentity):
            raise TypeError("expected must be a VolumeIdentity")
        requested = posixpath.normpath(str(mount_point))
        if not requested.startswith("/"):
            return MountSafetyDecision(
                allowed=False,
                reason="identity_unknown",
                detail=f"mount_point must be an absolute POSIX path: {mount_point!r}",
                expected_key=expected.stable_key,
            )
        try:
            observation = self._probe.probe(requested)
        except ProbeUnavailableError as exc:
            decision = MountSafetyDecision(
                allowed=False,
                reason="probe_unavailable",
                detail=(
                    f"mount probe unavailable for {requested!r}: {exc.args[0] if exc.args else exc}; "
                    "refusing write (fail closed)"
                ),
                expected_key=expected.stable_key,
            )
            return decision
        return decide_mount_safety(observation, expected)

    def check_write(self, mount_point: str, expected: VolumeIdentity) -> MountSafetyDecision:
        """Alias of :meth:`verify_expected_volume` for write paths."""
        return self.verify_expected_volume(mount_point, expected)


def verify_expected_volume(
    mount_point: str,
    expected: VolumeIdentity,
    *,
    probe: MountProbe,
) -> MountSafetyDecision:
    """Module-level convenience: guard a mount point in one call."""
    return MountSafetyGuard(probe).verify_expected_volume(mount_point, expected)


class WriteGuard:
    """Raising variant of the guard for pre-write enforcement (A4/A5 usage)."""

    def __init__(self, guard: MountSafetyGuard) -> None:
        self._guard = guard

    def assert_write_allowed(
        self,
        mount_point: str,
        expected: VolumeIdentity,
        *,
        purpose: str = "write",
    ) -> MountSafetyDecision:
        """Raise the matching :class:`MountSafetyError` unless the write is safe."""
        decision = self._guard.check_write(mount_point, expected)
        if decision.allowed:
            return decision
        message = f"refused {purpose} at {mount_point!r}: {decision.reason} — {decision.detail}"
        if decision.reason == "mount_absent":
            raise MountAbsentError(message, decision)
        if decision.reason == "identity_mismatch":
            raise IdentityMismatchError(message, decision)
        if decision.reason == "probe_unavailable":
            raise ProbeUnavailableError(message, decision)
        raise IdentityUnknownError(message, decision)
