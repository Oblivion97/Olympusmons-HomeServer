"""Unit tests for drive discovery parsing and classification.

Every test uses string fixtures shaped like real ``lsblk --json`` /
``blkid -o json`` output — no real devices are ever touched.  The probe
commands are asserted to be exactly the read-only allowlisted ones.
"""

from __future__ import annotations

import unittest

from storage.adapter import CommandResult, CommandUnavailable
from storage.discovery import (
    DiscoveredVolume,
    DiscoveryError,
    VolumeClass,
    classify_scan,
    discover_volumes,
    parse_blkid_json,
    parse_lsblk_json,
)
from storage.identity import VolumeIdentity

LSBLK_TWO_DISKS = """{
   "blockdevices": [
      {
         "name": "sda", "path": "/dev/sda", "type": "disk",
         "size": 4000787030016,
         "model": "TOSHIBA MG08ACA16TE",
         "serial": "X5G0A1BC", "wwn": "0x50014ee2b0a1c2d3",
         "children": [
            {
               "name": "sda1", "path": "/dev/sda1", "type": "part",
               "size": 4000786639872,
               "fstype": "ext4",
               "uuid": "f0f3b5f2-8a3c-4d1e-9b21-0f9e6f9c0d1e",
               "partuuid": "b1a2c3d4-05",
               "label": "media",
               "mountpoint": "/srv/media"
            },
            {
               "name": "sda2", "path": "/dev/sda2", "type": "part",
               "size": 209715200,
               "fstype": "vfat",
               "uuid": "7C4A-91F2",
               "partuuid": "b1a2c3d4-06",
               "label": "EFI",
               "mountpoint": null
            }
         ]
      },
      {
         "name": "nvme0n1", "path": "/dev/nvme0n1", "type": "disk",
         "size": 124823142912,
         "children": [
            {
               "name": "nvme0n1p2", "path": "/dev/nvme0n1p2", "type": "part",
               "size": 124520939520,
               "fstype": "ext4",
               "uuid": "e3b0c442-98fc-4c14-a8f1-000000000001",
               "partuuid": "cafe0001-02",
               "mountpoint": "/"
            }
         ]
      }
   ]
}"""

LSBLK_LUKS_MOUNTPOINT_LIST = """{
   "blockdevices": [
      {
         "name": "sdb", "path": "/dev/sdb", "type": "disk",
         "size": 500107862016,
         "serial": "WD-WX31A2", "wwn": null,
         "children": [
            {
               "name": "sdb1", "path": "/dev/sdb1", "type": "part",
               "size": 500107859968,
               "partuuid": "d1e2f3a4-01",
               "children": [
                  {
                     "name": "vault", "path": "/dev/mapper/vault", "type": "crypt",
                     "size": 500105781248,
                     "fstype": "btrfs",
                     "uuid": "LUKS-FS-UUID-7777",
                     "mountpoints": ["/srv/backup", "/srv/backup/subvol"]
                  }
               ]
            }
         ]
      }
   ]
}"""

LSBLK_WHOLE_DISK_FS = """{
   "blockdevices": [
      {
         "name": "sdc", "path": "/dev/sdc", "type": "disk",
         "size": 77309411328,
         "serial": "SDC-SER-1",
         "fstype": "exfat",
         "uuid": "3C4E-9012",
         "label": "STICK",
         "mountpoint": null
      }
   ]
}"""

LSBLK_UNFORMATTED = """{
   "blockdevices": [
      {
         "name": "sdd", "path": "/dev/sdd", "type": "disk",
         "size": 1000204886016,
         "children": [
            {
               "name": "sdd1", "path": "/dev/sdd1", "type": "part",
               "size": 1000204884480,
               "partuuid": "ffff1111-01",
               "fstype": null,
               "mountpoint": null
            }
         ]
      }
   ]
}"""

BLKID_OUTPUT = """{
   "blockdevices": [
      {
         "name": "/dev/sdb1",
         "label": "photos",
         "uuid": "7C4A-91F2",
         "type": "vfat",
         "partuuid": "b0c1d2e3-01",
         "pttype": "gpt",
         "ptuuid": "b0c1d2e3"
      },
      {
         "name": "/dev/sdb2",
         "label": null,
         "uuid": "c2a4f6e8-1111-2222-3333-444444444444",
         "type": "swap",
         "partuuid": "b0c1d2e3-02",
         "pttype": "gpt",
         "ptuuid": "b0c1d2e3"
      }
   ]
}"""


class _FakeRunner:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    def run(self, argv, *, timeout_s=10.0):
        self.calls.append(list(argv))
        if not self.responses:
            raise AssertionError("unexpected extra command: %r" % (argv,))
        action = self.responses.pop(0)
        if isinstance(action, Exception):
            raise action
        return action


class LsblkParsingTests(unittest.TestCase):
    def test_devices_partitions_and_volumes(self):
        devices, volumes, warnings = parse_lsblk_json(LSBLK_TWO_DISKS)
        self.assertEqual(warnings, [])
        self.assertEqual(len(devices), 2)
        sda = devices[0]
        self.assertEqual(sda.name, "sda")
        self.assertEqual(sda.path, "/dev/sda")
        self.assertEqual(sda.serial, "X5G0A1BC")
        self.assertEqual(len(sda.partitions), 2)
        # three volumes: ext4 media partition + EFI vfat + root filesystem
        self.assertEqual(len(volumes), 3)
        media = volumes[0]
        self.assertEqual(media.device_path, "/dev/sda1")
        self.assertEqual(media.fstype, "ext4")
        self.assertEqual(media.label, "media")
        self.assertEqual(media.mount_points, ("/srv/media",))
        self.assertFalse(media.mounts_root)
        # identity comes from UUIDs, with disk serial/WWN propagated
        self.assertEqual(
            media.identity,
            VolumeIdentity(
                fs_uuid="f0f3b5f2-8a3c-4d1e-9b21-0f9e6f9c0d1e",
                partition_uuid="b1a2c3d4-05",
                serial="X5G0A1BC",
                wwn="0x50014ee2b0a1c2d3",
                fstype="ext4",
                label="media",
                device_hint="/dev/sda1",
            ),
        )
        efi = volumes[1]
        self.assertEqual(efi.device_path, "/dev/sda2")
        self.assertEqual(efi.fstype, "vfat")
        self.assertFalse(efi.mounts_root)
        root = volumes[2]
        self.assertEqual(root.device_path, "/dev/nvme0n1p2")
        self.assertTrue(root.mounts_root)

    def test_device_renaming_preserves_identity(self):
        """sda → sdb remap must not change any identity key (§7.2)."""
        renamed = LSBLK_TWO_DISKS.replace('"sda"', '"sdb"').replace("/dev/sda", "/dev/sdb")
        _, volumes_a, _ = parse_lsblk_json(LSBLK_TWO_DISKS)
        _, volumes_b, _ = parse_lsblk_json(renamed)
        keys_a = [v.stable_key for v in volumes_a]
        keys_b = [v.stable_key for v in volumes_b]
        self.assertEqual(keys_a, keys_b)

    def test_luks_crypt_child_with_mountpoint_list(self):
        devices, volumes, warnings = parse_lsblk_json(LSBLK_LUKS_MOUNTPOINT_LIST)
        self.assertEqual(warnings, [])
        self.assertEqual(len(devices), 1)
        self.assertEqual(len(devices[0].partitions), 1)
        self.assertEqual(len(volumes), 1)
        volume = volumes[0]
        # the crypt-mapped btrfs filesystem carries its own fs UUID; the
        # underlying partition UUID is inherited as fallback identity
        self.assertEqual(volume.identity.fs_uuid, "LUKS-FS-UUID-7777")
        self.assertEqual(volume.identity.partition_uuid, "d1e2f3a4-01")
        self.assertEqual(volume.identity.serial, "WD-WX31A2")
        self.assertEqual(volume.device_path, "/dev/mapper/vault")
        self.assertEqual(volume.mount_points, ("/srv/backup", "/srv/backup/subvol"))

    def test_whole_disk_filesystem_is_a_volume(self):
        devices, volumes, _ = parse_lsblk_json(LSBLK_WHOLE_DISK_FS)
        self.assertEqual(len(devices), 1)
        self.assertEqual(len(volumes), 1)
        volume = volumes[0]
        self.assertEqual(volume.device_path, "/dev/sdc")
        self.assertEqual(volume.identity.fs_uuid, "3C4E-9012")
        self.assertIsNone(volume.identity.partition_uuid)
        self.assertEqual(volume.identity.serial, "SDC-SER-1")
        self.assertFalse(volume.mounts_root)

    def test_unformatted_partition_is_not_a_volume(self):
        devices, volumes, _ = parse_lsblk_json(LSBLK_UNFORMATTED)
        self.assertEqual(len(devices), 1)
        self.assertEqual(len(volumes), 0)
        # but the partition remains visible in the device inventory
        self.assertEqual(len(devices[0].partitions), 1)
        self.assertIsNone(devices[0].partitions[0].fstype)

    def test_invalid_json_raises_discovery_error(self):
        with self.assertRaises(DiscoveryError):
            parse_lsblk_json("{not json")

    def test_missing_blockdevices_array_raises(self):
        with self.assertRaises(DiscoveryError):
            parse_lsblk_json('{"foo": []}')

    def test_mountpoint_fallback_when_path_missing(self):
        payload = '{"blockdevices": [{"name": "sde", "type": "disk", "fstype": "ext4", "uuid": "aa-11"}]}'
        devices, volumes, _ = parse_lsblk_json(payload)
        self.assertEqual(volumes[0].device_path, "/dev/sde")
        self.assertEqual(volumes[0].identity.fs_uuid, "aa-11")

    def test_human_size_not_mistaken_for_bytes(self):
        payload = (
            '{"blockdevices": [{"name": "sde", "path": "/dev/sde", "type": "disk",'
            ' "size": "3.7T", "fstype": "ext4", "uuid": "aa-11"}]}'
        )
        _, volumes, _ = parse_lsblk_json(payload)
        self.assertIsNone(volumes[0].size_bytes)


class BlkidParsingTests(unittest.TestCase):
    def test_parse_and_skip_swap(self):
        volumes, warnings = parse_blkid_json(BLKID_OUTPUT)
        self.assertEqual(warnings, [])
        self.assertEqual(len(volumes), 1)  # swap skipped
        volume = volumes[0]
        self.assertEqual(volume.device_path, "/dev/sdb1")
        self.assertEqual(volume.fstype, "vfat")
        self.assertEqual(volume.identity.fs_uuid, "7C4A-91F2")
        self.assertEqual(volume.identity.partition_uuid, "b0c1d2e3-01")
        self.assertEqual(volume.source, "blkid")
        self.assertEqual(volume.mount_points, ())
        self.assertIsNone(volume.size_bytes)

    def test_invalid_json_raises(self):
        with self.assertRaises(DiscoveryError):
            parse_blkid_json("[nope")

    def test_missing_array_raises(self):
        with self.assertRaises(DiscoveryError):
            parse_blkid_json('{"devices": []}')

    def test_entry_without_uuid_is_flagged_not_crash(self):
        volumes, warnings = parse_blkid_json(
            '{"blockdevices": [{"name": "/dev/sdz9", "type": null, "uuid": null}]}'
        )
        self.assertEqual(volumes, [])
        self.assertEqual(len(warnings), 1)


    def test_lsblk_scan_observes_mount_state(self):
        """F3: the lsblk path observes mount state (root registration can be
        disproven)."""
        _, volumes, _ = parse_lsblk_json(LSBLK_TWO_DISKS)
        self.assertEqual(len(volumes), 3)
        self.assertTrue(all(v.mount_observed for v in volumes))

    def test_blkid_fallback_cannot_observe_mount_state(self):
        """F3: blkid fallback carries no mount information — mount state is
        unobservable and the volume cannot be proven not to be the root fs."""
        volumes, _ = parse_blkid_json(BLKID_OUTPUT)
        self.assertEqual(len(volumes), 1)
        self.assertFalse(all(v.mount_observed for v in volumes))
        self.assertEqual(volumes[0].mount_points, ())


class DiscoverScanTests(unittest.TestCase):
    def test_primary_lsblk_scan(self):
        runner = _FakeRunner(
            [
                CommandResult(
                    argv=("lsblk",),
                    exit_code=0,
                    stdout=LSBLK_TWO_DISKS,
                    stderr="",
                )
            ]
        )
        result = discover_volumes(runner)
        self.assertEqual(result.source, "lsblk")
        self.assertEqual(len(result.volumes), 3)
        self.assertEqual(len(result.devices), 2)
        self.assertEqual(len(runner.calls), 1)
        self.assertEqual(runner.calls[0][0], "lsblk")  # allowlisted binary only

    def test_fallback_to_blkid_when_lsblk_fails(self):
        runner = _FakeRunner(
            [
                CommandResult(argv=("lsblk",), exit_code=1, stdout="", stderr="boom"),
                CommandResult(
                    argv=("blkid",), exit_code=0, stdout=BLKID_OUTPUT, stderr=""
                ),
            ]
        )
        result = discover_volumes(runner)
        self.assertEqual(result.source, "blkid")
        self.assertEqual(len(result.volumes), 1)
        self.assertTrue(any("lsblk failed" in w for w in result.warnings))

    def test_fallback_when_lsblk_binary_missing(self):
        runner = _FakeRunner(
            [
                CommandUnavailable("lsblk missing"),
                CommandResult(
                    argv=("blkid",), exit_code=0, stdout=BLKID_OUTPUT, stderr=""
                ),
            ]
        )
        result = discover_volumes(runner)
        self.assertEqual(result.source, "blkid")
        self.assertEqual(len(result.volumes), 1)

    def test_fallback_when_lsblk_output_is_garbage(self):
        runner = _FakeRunner(
            [
                CommandResult(argv=("lsblk",), exit_code=0, stdout="<not json>", stderr=""),
                CommandResult(
                    argv=("blkid",), exit_code=0, stdout=BLKID_OUTPUT, stderr=""
                ),
            ]
        )
        result = discover_volumes(runner)
        self.assertEqual(result.source, "blkid")

    def test_both_probes_missing_fails_closed(self):
        runner = _FakeRunner(
            [CommandUnavailable("lsblk missing"), CommandUnavailable("blkid missing")]
        )
        with self.assertRaises(DiscoveryError):
            discover_volumes(runner)

    def test_both_probes_error_fails_closed(self):
        runner = _FakeRunner(
            [
                CommandResult(argv=("lsblk",), exit_code=1, stdout="", stderr="x"),
                CommandResult(argv=("blkid",), exit_code=2, stdout="", stderr="y"),
            ]
        )
        with self.assertRaises(DiscoveryError):
            discover_volumes(runner)

    def test_commands_are_allowlisted_probe_commands(self):
        runner = _FakeRunner(
            [
                CommandResult(argv=("lsblk",), exit_code=0, stdout=LSBLK_WHOLE_DISK_FS, stderr=""),
            ]
        )
        discover_volumes(runner)
        for call in runner.calls:
            self.assertIn(call[0], {"lsblk", "blkid", "findmnt"})


class _FakeRegistry:
    def __init__(self, keys):
        self.keys = list(keys)

    def find_by_key(self, key):
        if key in self.keys:
            class _Row:
                id = 42
            return _Row()
        return None


class ClassificationTests(unittest.TestCase):
    def _volumes(self):
        _, volumes, _ = parse_lsblk_json(LSBLK_TWO_DISKS)
        return volumes

    def test_new_and_known_against_registry(self):
        registry = _FakeRegistry(keys=["fs:" + "f0f3b5f28a3c4d1e9b210f9e6f9c0d1e"])
        results = classify_scan(self._volumes(), registry)
        kinds = {r.volume.device_path: r.kind for r in results}
        self.assertEqual(kinds["/dev/sda1"], VolumeClass.KNOWN)
        self.assertEqual(kinds["/dev/nvme0n1p2"], VolumeClass.NEW)
        known = [r for r in results if r.kind is VolumeClass.KNOWN][0]
        self.assertEqual(known.existing_volume_id, 42)
        self.assertEqual(known.stable_key, registry.keys[0])

    def test_unknown_when_no_stable_identity(self):
        volume = DiscoveredVolumeStub()
        results = classify_scan([volume], _FakeRegistry([]))
        self.assertEqual(results[0].kind, VolumeClass.UNKNOWN)
        self.assertIsNone(results[0].stable_key)

    def test_duplicate_keys_within_one_scan(self):
        """Two probed nodes with the same fs UUID (clone) → duplicate."""
        _, volumes, _ = parse_lsblk_json(LSBLK_TWO_DISKS)
        media = volumes[0]
        clone = clone_of(media, path="/dev/sdf1")
        results = classify_scan([media, clone, volumes[2]], _FakeRegistry([]))
        kinds = {r.volume.device_path: r.kind for r in results}
        self.assertEqual(kinds["/dev/sda1"], VolumeClass.DUPLICATE)
        self.assertEqual(kinds["/dev/sdf1"], VolumeClass.DUPLICATE)
        self.assertEqual(kinds["/dev/nvme0n1p2"], VolumeClass.NEW)
        dup = [r for r in results if r.kind is VolumeClass.DUPLICATE][0]
        self.assertEqual(dup.duplicate_occurrences, 2)
        self.assertIn("owner review", dup.note)

    def test_duplicate_takes_precedence_over_known(self):
        _, volumes, _ = parse_lsblk_json(LSBLK_TWO_DISKS)
        media = volumes[0]
        clone = clone_of(media, path="/dev/sdf1")
        registry = _FakeRegistry(keys=[media.stable_key])
        results = classify_scan([media, clone], registry)
        for result in results:
            self.assertEqual(result.kind, VolumeClass.DUPLICATE)
            self.assertEqual(result.existing_volume_id, 42)


class DiscoveredVolumeStub:
    """A volume whose identity has no stable component (classification unknown)."""

    def __init__(self):
        self.identity = VolumeIdentity(fstype="ext4", device_hint="/dev/sdz9")
        self.device_path = "/dev/sdz9"

    @property
    def stable_key(self):
        return self.identity.stable_key


def clone_of(volume, *, path):
    """Same stable identity under a different device path (clone scenario)."""
    return DiscoveredVolume(
        identity=volume.identity,
        device_path=path,
        size_bytes=volume.size_bytes,
        fstype=volume.fstype,
        label=volume.label,
        mount_points=(),
        mounts_root=False,
        source="lsblk",
    )


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
