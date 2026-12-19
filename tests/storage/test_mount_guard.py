"""Unit tests for the mount-safety guard and write-guard.

Safety-critical invariants under test (ARCHITECTURE §7.6, §11.2):

* a missing mount is NEVER writable — the bare directory on the root
  filesystem must never silently receive writes (root-fallback prevention);
* the same mount path hosting a *different* device is refused;
* unknown observed identity is refused (fail closed);
* a probe that cannot run refuses too;
* every refusal carries an auditable reason; writes are never implied.
"""

from __future__ import annotations

import json
import unittest

from storage.adapter import CommandResult, CommandUnavailable
from storage.identity import VolumeIdentity
from storage.mount_guard import (
    IdentityMismatchError,
    IdentityUnknownError,
    LinuxMountProbe,
    MountAbsentError,
    MountObservation,
    MountSafetyDecision,
    MountSafetyGuard,
    ProbeUnavailableError,
    WriteGuard,
    decide_mount_safety,
    verify_expected_volume,
)

MEDIA_VOLUME = VolumeIdentity(
    fs_uuid="f0f3b5f2-8a3c-4d1e-9b21-0f9e6f9c0d1e",
    partition_uuid="b1a2c3d4-05",
    serial="X5G0A1BC",
    wwn="0x50014ee2b0a1c2d3",
    fstype="ext4",
    label="media",
)

ROOT_FS_VOLUME = VolumeIdentity(
    fs_uuid="e3b0c442-98fc-4c14-a8f1-000000000001",
    partition_uuid="cafe0001-02",
    fstype="ext4",
)

FINDMNT_MEDIA = json.dumps(
    {
        "filesystems": [
            {
                "source": "/dev/sda1",
                "target": "/srv/media",
                "fstype": "ext4",
                "options": "rw,relatime",
            }
        ]
    }
)

FINDMNT_ROOT_FALLBACK = json.dumps(
    {
        "filesystems": [
            {
                "source": "/dev/nvme0n1p2",
                "target": "/",
                "fstype": "ext4",
                "options": "rw,relatime",
            }
        ]
    }
)

FINDMNT_UUID_SOURCE = json.dumps(
    {
        "filesystems": [
            {
                "source": "UUID=f0f3b5f2-8a3c-4d1e-9b21-0f9e6f9c0d1e",
                "target": "/srv/media",
                "fstype": "ext4",
            }
        ]
    }
)

FINDMNT_BTRFS_SUBVOL = json.dumps(
    {
        "filesystems": [
            {
                "source": "/dev/sdb1[/@backups]",
                "target": "/srv/backup",
                "fstype": "btrfs",
            }
        ]
    }
)

FINDMNT_NESTED = json.dumps(
    {
        "filesystems": [
            {
                "source": "/dev/nvme0n1p2",
                "target": "/",
                "fstype": "ext4",
                "children": [
                    {
                        "source": "/dev/mapper/vault",
                        "target": "/srv/backup",
                        "fstype": "btrfs",
                    }
                ],
            }
        ]
    }
)

BLKID_SDA1 = json.dumps(
    {
        "blockdevices": [
            {
                "name": "/dev/sda1",
                "uuid": "f0f3b5f2-8a3c-4d1e-9b21-0f9e6f9c0d1e",
                "type": "ext4",
                "partuuid": "b1a2c3d4-05",
            }
        ]
    }
)

BLKID_ROOT = json.dumps(
    {
        "blockdevices": [
            {
                "name": "/dev/nvme0n1p2",
                "uuid": "e3b0c442-98fc-4c14-a8f1-000000000001",
                "type": "ext4",
                "partuuid": "cafe0001-02",
            }
        ]
    }
)

BLKID_SDB1_BTRFS = json.dumps(
    {
        "blockdevices": [
            {
                "name": "/dev/sdb1",
                "uuid": "LUKS-FS-UUID-7777",
                "type": "btrfs",
                "partuuid": "d1e2f3a4-01",
            }
        ]
    }
)


class _ScriptedRunner:
    """Returns scripted CommandResults and records every argv."""

    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    def run(self, argv, *, timeout_s=10.0):
        self.calls.append(list(argv))
        if not self.responses:
            raise AssertionError("unexpected command: %r" % (argv,))
        action = self.responses.pop(0)
        if isinstance(action, Exception):
            raise action
        return action


def make_probe(*responses):
    return LinuxMountProbe(_ScriptedRunner(list(responses)))


class PureDecisionTests(unittest.TestCase):
    def test_matching_identity_allows(self):
        observation = MountObservation(
            requested_path="/srv/media",
            mount_point="/srv/media",
            source="/dev/sda1",
            fstype="ext4",
            fs_uuid="f0f3b5f2-8a3c-4d1e-9b21-0f9e6f9c0d1e",
            partuuid="b1a2c3d4-05",
        )
        decision = decide_mount_safety(observation, MEDIA_VOLUME)
        self.assertTrue(decision.allowed)
        self.assertEqual(decision.reason, "ok")

    def test_uuid_case_normalization(self):
        observation = MountObservation(
            requested_path="/srv/media",
            fs_uuid="F0F3B5F2-8A3C-4D1E-9B21-0F9E6F9C0D1E",
            partuuid="b1a2c3d4-05",
        )
        self.assertTrue(decide_mount_safety(observation, MEDIA_VOLUME).allowed)

    def test_absent_mount_refused(self):
        observation = MountObservation(requested_path="/srv/media", observed=False)
        decision = decide_mount_safety(observation, MEDIA_VOLUME)
        self.assertFalse(decision.allowed)
        self.assertEqual(decision.reason, "mount_absent")

    def test_same_path_different_device_refused(self):
        """§7.6: a different disk mounted at the same path is a mismatch."""
        other_disk = MountObservation(
            requested_path="/srv/media",
            mount_point="/srv/media",
            source="/dev/sdf1",
            fstype="ext4",
            fs_uuid="aaaaaaaa-1111-2222-3333-444444444444",
            partuuid="dddd9999-01",
        )
        decision = decide_mount_safety(other_disk, MEDIA_VOLUME)
        self.assertFalse(decision.allowed)
        self.assertEqual(decision.reason, "identity_mismatch")

    def test_root_fallback_scenario_refused(self):
        """§11.2: drive gone; the bare directory resolves to the root fs."""
        observation = MountObservation(
            requested_path="/srv/media",
            mount_point="/",
            source="/dev/nvme0n1p2",
            fstype="ext4",
            fs_uuid="e3b0c442-98fc-4c14-a8f1-000000000001",
            partuuid="cafe0001-02",
        )
        decision = decide_mount_safety(observation, MEDIA_VOLUME)
        self.assertFalse(decision.allowed)
        self.assertEqual(decision.reason, "identity_mismatch")
        self.assertIn("root", decision.detail.lower())
        self.assertIn("never fall back", decision.detail.lower())

    def test_unknown_observed_identity_refused(self):
        observation = MountObservation(
            requested_path="/srv/media",
            mount_point="/srv/media",
            source="/dev/sda1",
            fstype="ext4",
            fs_uuid=None,
            partuuid=None,
        )
        decision = decide_mount_safety(observation, MEDIA_VOLUME)
        self.assertFalse(decision.allowed)
        self.assertEqual(decision.reason, "identity_unknown")

    def test_partuuid_only_expected_volume(self):
        expected = VolumeIdentity(partition_uuid="b1a2c3d4-05")
        matching = MountObservation(
            requested_path="/srv/media", fs_uuid=None, partuuid="b1a2c3d4-05"
        )
        self.assertTrue(decide_mount_safety(matching, expected).allowed)
        wrong = MountObservation(
            requested_path="/srv/media", fs_uuid=None, partuuid="zzzz-9999"
        )
        self.assertFalse(decide_mount_safety(wrong, expected).allowed)
        empty = MountObservation(requested_path="/srv/media", fs_uuid=None, partuuid=None)
        self.assertFalse(decide_mount_safety(empty, expected).allowed)

    def test_decision_is_frozen(self):
        observation = MountObservation(requested_path="/srv/media", observed=False)
        decision = decide_mount_safety(observation, MEDIA_VOLUME)
        with self.assertRaises(AttributeError):
            decision.allowed = True  # type: ignore[misc]


class LinuxMountProbeTests(unittest.TestCase):
    def test_findmnt_then_blkid_sequence(self):
        probe = make_probe(
            CommandResult(argv=(), exit_code=0, stdout=FINDMNT_MEDIA, stderr=""),
            CommandResult(argv=(), exit_code=0, stdout=BLKID_SDA1, stderr=""),
        )
        observation = probe.probe("/srv/media")
        self.assertTrue(observation.observed)
        self.assertEqual(observation.mount_point, "/srv/media")
        self.assertEqual(observation.fs_uuid, "f0f3b5f2-8a3c-4d1e-9b21-0f9e6f9c0d1e")
        self.assertEqual(observation.partuuid, "b1a2c3d4-05")
        self.assertEqual(observation.fstype, "ext4")
        runner = probe._runner
        self.assertEqual(runner.calls[0][0], "findmnt")
        self.assertEqual(runner.calls[1][0], "blkid")

    def test_uuid_prefixed_source_skips_blkid(self):
        probe = make_probe(
            CommandResult(argv=(), exit_code=0, stdout=FINDMNT_UUID_SOURCE, stderr=""),
        )
        observation = probe.probe("/srv/media")
        self.assertEqual(observation.fs_uuid, "f0f3b5f2-8a3c-4d1e-9b21-0f9e6f9c0d1e")
        self.assertEqual(len(probe._runner.calls), 1)  # blkid not needed

    def test_btrfs_subvolume_source_stripped_for_blkid(self):
        probe = make_probe(
            CommandResult(argv=(), exit_code=0, stdout=FINDMNT_BTRFS_SUBVOL, stderr=""),
            CommandResult(argv=(), exit_code=0, stdout=BLKID_SDB1_BTRFS, stderr=""),
        )
        observation = probe.probe("/srv/backup")
        self.assertEqual(observation.fs_uuid, "LUKS-FS-UUID-7777")
        self.assertEqual(observation.partuuid, "d1e2f3a4-01")
        self.assertEqual(probe._runner.calls[1][1:], ["-o", "json", "/dev/sdb1"])

    def test_path_not_mounted_reports_unobserved(self):
        probe = make_probe(
            CommandResult(argv=(), exit_code=1, stdout="", stderr="not a mountpoint")
        )
        observation = probe.probe("/srv/media")
        self.assertFalse(observation.observed)
        self.assertIsNone(observation.fs_uuid)

    def test_findmnt_garbage_json_raises_probe_unavailable(self):
        probe = make_probe(
            CommandResult(argv=(), exit_code=0, stdout="<not json>", stderr="")
        )
        with self.assertRaises(ProbeUnavailableError):
            probe.probe("/srv/media")

    def test_command_unavailable_raises_probe_unavailable(self):
        probe = make_probe(CommandUnavailable("findmnt not found"))
        with self.assertRaises(ProbeUnavailableError):
            probe.probe("/srv/media")

    def test_nested_children_resolved(self):
        probe = make_probe(
            CommandResult(argv=(), exit_code=0, stdout=FINDMNT_NESTED, stderr=""),
            CommandResult(argv=(), exit_code=0, stdout=BLKID_ROOT, stderr=""),
        )
        observation = probe.probe("/srv/backup")
        self.assertTrue(observation.observed)
        self.assertEqual(observation.mount_point, "/srv/backup")
        self.assertEqual(observation.fs_uuid, "e3b0c442-98fc-4c14-a8f1-000000000001")


class MountSafetyGuardTests(unittest.TestCase):
    def _registered_guard(self):
        return MountSafetyGuard(
            make_probe(
                CommandResult(argv=(), exit_code=0, stdout=FINDMNT_MEDIA, stderr=""),
                CommandResult(argv=(), exit_code=0, stdout=BLKID_SDA1, stderr=""),
            )
        )

    def test_verify_expected_volume_allows_match(self):
        guard = self._registered_guard()
        decision = guard.verify_expected_volume("/srv/media", MEDIA_VOLUME)
        self.assertTrue(decision.allowed)
        self.assertEqual(decision.reason, "ok")

    def test_verify_expected_volume_trailing_slash_normalized(self):
        guard = self._registered_guard()
        decision = guard.verify_expected_volume("/srv/media/", MEDIA_VOLUME)
        self.assertTrue(decision.allowed)

    def test_root_fallback_refused_by_full_guard(self):
        guard = MountSafetyGuard(
            make_probe(
                CommandResult(argv=(), exit_code=0, stdout=FINDMNT_ROOT_FALLBACK, stderr=""),
                CommandResult(argv=(), exit_code=0, stdout=BLKID_ROOT, stderr=""),
            )
        )
        decision = guard.verify_expected_volume("/srv/media", MEDIA_VOLUME)
        self.assertFalse(decision.allowed)
        self.assertEqual(decision.reason, "identity_mismatch")
        self.assertIn("root filesystem", decision.detail)

    def test_probe_unavailable_refused_fail_closed(self):
        guard = MountSafetyGuard(make_probe(CommandUnavailable("no findmnt")))
        decision = guard.verify_expected_volume("/srv/media", MEDIA_VOLUME)
        self.assertFalse(decision.allowed)
        self.assertEqual(decision.reason, "probe_unavailable")

    def test_relative_path_refused(self):
        guard = self._registered_guard()
        decision = guard.verify_expected_volume("media", MEDIA_VOLUME)
        self.assertFalse(decision.allowed)
        self.assertEqual(decision.reason, "identity_unknown")
        self.assertEqual(guard._probe._runner.calls, [])  # nothing probed

    def test_non_identity_argument_refused(self):
        guard = self._registered_guard()
        with self.assertRaises(TypeError):
            guard.verify_expected_volume("/srv/media", "fs:abc")

    def test_module_level_convenience(self):
        decision = verify_expected_volume(
            "/srv/media",
            MEDIA_VOLUME,
            probe=self._registered_guard()._probe,
        )
        self.assertTrue(decision.allowed)


class WriteGuardTests(unittest.TestCase):
    def _guard(self, *responses):
        return WriteGuard(
            MountSafetyGuard(
                make_probe(
                    CommandResult(argv=(), exit_code=0, stdout=FINDMNT_MEDIA, stderr=""),
                    CommandResult(argv=(), exit_code=0, stdout=BLKID_SDA1, stderr=""),
                )
            )
        )

    def test_allowed_write_returns_decision(self):
        guard = self._guard()
        decision = guard.assert_write_allowed(
            "/srv/media", MEDIA_VOLUME, purpose="download"
        )
        self.assertTrue(decision.allowed)

    def test_mount_absent_raises_mount_absent_error(self):
        guard = WriteGuard(
            MountSafetyGuard(
                make_probe(
                    CommandResult(argv=(), exit_code=1, stdout="", stderr="not found")
                )
            )
        )
        with self.assertRaises(MountAbsentError) as ctx:
            guard.assert_write_allowed("/srv/media", MEDIA_VOLUME)
        self.assertEqual(ctx.exception.decision.reason, "mount_absent")

    def test_identity_mismatch_raises(self):
        guard = WriteGuard(
            MountSafetyGuard(
                make_probe(
                    CommandResult(argv=(), exit_code=0, stdout=FINDMNT_ROOT_FALLBACK, stderr=""),
                    CommandResult(argv=(), exit_code=0, stdout=BLKID_ROOT, stderr=""),
                )
            )
        )
        with self.assertRaises(IdentityMismatchError):
            guard.assert_write_allowed("/srv/media", MEDIA_VOLUME)

    def test_unknown_identity_raises(self):
        observation_guard = MountSafetyGuard(make_probe(
            CommandResult(argv=(), exit_code=0, stdout=FINDMNT_MEDIA, stderr=""),
            CommandResult(argv=(), exit_code=0, stdout='{"blockdevices": [{"name": "/dev/sda1", "uuid": null}]}', stderr=""),
        ))
        with self.assertRaises(IdentityUnknownError):
            WriteGuard(observation_guard).assert_write_allowed(
                "/srv/media", MEDIA_VOLUME
            )

    def test_probe_unavailable_raises(self):
        guard = WriteGuard(MountSafetyGuard(make_probe(CommandUnavailable("no probe"))))
        with self.assertRaises(ProbeUnavailableError):
            guard.assert_write_allowed("/srv/media", MEDIA_VOLUME)

    def test_no_silent_fallback_documented_in_decisions(self):
        """Every refusal text must state the no-fallback rule."""
        guard = WriteGuard(
            MountSafetyGuard(
                make_probe(
                    CommandResult(argv=(), exit_code=0, stdout=FINDMNT_ROOT_FALLBACK, stderr=""),
                    CommandResult(argv=(), exit_code=0, stdout=BLKID_ROOT, stderr=""),
                )
            )
        )
        try:
            guard.assert_write_allowed("/srv/media", MEDIA_VOLUME)
            self.fail("write must be refused when identity mismatches")
        except IdentityMismatchError as exc:
            self.assertIn("fall back", str(exc).lower())
            self.assertFalse(exc.decision.allowed)
            self.assertEqual(exc.decision.reason, "identity_mismatch")


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
