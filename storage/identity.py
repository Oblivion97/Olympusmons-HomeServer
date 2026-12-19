"""Stable volume identity (ARCHITECTURE §7.2, §20).

Identity priority (brief SPR1-A2-01, criterion 1):

1. **Filesystem UUID** — primary key (changes only when the filesystem is
   recreated, which is a human R3 action).
2. **Partition UUID** — stable across filesystem recreation on the same
   partition (GPT ``PARTUUID``).
3. **Device serial** — stable hardware identity of the drive.
4. **WWN** — world-wide name, where the kernel exposes it.

``/dev/sdX``-style device names are runtime-only hints.  They are remapped by
the kernel on every boot and are **never** part of a volume identity: a
:class:`VolumeIdentity` has no field derived from a device path, and the
stable key is invariant under device renaming (e.g. ``sda`` → ``sdb``).
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Optional

__all__ = ["VolumeIdentity", "normalize_token"]

_UUID_CHARS = re.compile(r"[^0-9a-z]")
_PREFIXES = ("uuid=", "partuuid=", "wwn=", "0x")


def normalize_token(value: Optional[str]) -> Optional[str]:
    """Normalize an identifier token for stable comparison.

    UUIDs, WWNs and serials are case-insensitive and may carry separators or
    prefixes depending on the emitting tool.  Normalization lowercases, drops
    separators and strips known prefixes *iteratively* (finding F7: the
    ``wwn=0x…`` form and the bare ``0x…`` form of the same WWN must yield one
    canonical token), so that the same hardware always yields the same token.
    Returns ``None`` for empty/None input.
    """
    if value is None:
        return None
    cleaned = str(value).strip().lower()
    if not cleaned:
        return None
    changed = True
    while changed:
        changed = False
        for prefix in _PREFIXES:
            if cleaned.startswith(prefix):
                cleaned = cleaned[len(prefix):]
                changed = True
                break
    cleaned = _UUID_CHARS.sub("", cleaned)
    return cleaned or None


@dataclass(frozen=True)
class VolumeIdentity:
    """Immutable stable identity of a filesystem volume.

    Descriptive attributes (``fstype``, ``label``) and runtime hints
    (``device_hint``) are carried for operator display only; they are excluded
    from the stable key and from equality of identity *keys*.  ``device_hint``
    may contain a ``/dev/sdX``-style name — it is never used to identify the
    volume and never persisted as identity (registry column is documentation
    only, see registry schema v1).
    """

    fs_uuid: Optional[str] = None
    partition_uuid: Optional[str] = None
    serial: Optional[str] = None
    wwn: Optional[str] = None
    fstype: Optional[str] = None
    label: Optional[str] = None
    device_hint: Optional[str] = field(
        default=None,
        metadata={"doc": "runtime-only; never part of identity or stable key"},
    )

    def __post_init__(self) -> None:
        for attr in ("fs_uuid", "partition_uuid", "serial", "wwn"):
            value = getattr(self, attr)
            if value is not None and not str(value).strip():
                object.__setattr__(self, attr, None)

    # -- stable key ---------------------------------------------------------

    @property
    def stable_key(self) -> Optional[str]:
        """The stable identity key, or ``None`` when nothing stable is known.

        Priority: filesystem UUID → partition UUID → serial → WWN.  A volume
        without any stable identifier yields ``None`` and must be classified
        ``unknown`` (never auto-registered, never guessed).
        """
        if self.fs_uuid:
            return "fs:" + normalize_token(self.fs_uuid)
        if self.partition_uuid:
            return "part:" + normalize_token(self.partition_uuid)
        if self.serial:
            return "hw:" + normalize_token(self.serial)
        if self.wwn:
            return "hw:" + normalize_token(self.wwn)
        return None

    @property
    def has_stable_key(self) -> bool:
        return self.stable_key is not None

    # -- comparison ---------------------------------------------------------

    def describes_same_volume(self, other: "VolumeIdentity") -> bool:
        """True when both identities refer to the same physical volume."""
        if not isinstance(other, VolumeIdentity):
            return False
        a, b = self.stable_key, other.stable_key
        if a is None or b is None:
            return False
        return a == b

    def matches_observation(
        self,
        *,
        observed_fs_uuid: Optional[str],
        observed_partuuid: Optional[str] = None,
    ) -> bool:
        """Compare a live observation (e.g. from ``blkid``) with this identity.

        Priority-based, fail-closed rules used by the mount guard:

        * if the expected identity carries a filesystem UUID, the observed
          filesystem UUID must match exactly (an unreadable or different UUID
          means "cannot verify" or "different filesystem" — either way the
          answer is ``False``).  A changed filesystem UUID means the
          filesystem was recreated and is treated as a different volume even
          when the partition UUID matches;
        * if the expected identity has no filesystem UUID (it was registered
          by partition UUID only), the observed partition UUID must match;
        * anything else (both sides missing a comparable token) is ``False``.
        """
        exp_fs = normalize_token(self.fs_uuid)
        obs_fs = normalize_token(observed_fs_uuid)
        if exp_fs is not None:
            return obs_fs is not None and exp_fs == obs_fs
        exp_part = normalize_token(self.partition_uuid)
        obs_part = normalize_token(observed_partuuid)
        return bool(exp_part) and obs_part is not None and obs_part == exp_part

    # -- helpers ------------------------------------------------------------

    def key_fields(self) -> dict:
        """The identity-relevant fields (for serialization/audit)."""
        return {
            "fs_uuid": self.fs_uuid,
            "partition_uuid": self.partition_uuid,
            "serial": self.serial,
            "wwn": self.wwn,
        }

    def __str__(self) -> str:  # pragma: no cover - display convenience
        key = self.stable_key or "unknown"
        return f"VolumeIdentity({key}, fstype={self.fstype!r}, label={self.label!r})"
