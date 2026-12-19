"""Unit tests for the read-only CommandRunner adapter.

Safety properties under test:
* only the read-only probing binaries (lsblk, blkid, findmnt, lsof) are
  allowed — ``lsof`` is the SPR2-A2-01 allowlist extension (read-only
  open-file probe, Linux-only; off-Linux it degrades to unknown status and
  fail-closed BLOCKS eject — tested in ``test_eject.py``);
* mutating tools are rejected BEFORE any process is spawned;
* paths (absolute/relative) cannot bypass the bare-name allowlist;
* missing binaries raise CommandUnavailable (fail closed for callers).
"""

from __future__ import annotations

import unittest

from storage.adapter import (
    CommandNotAllowed,
    CommandResult,
    CommandUnavailable,
    LinuxCommandRunner,
)


class FakeExecutor:
    """Records argv; simulates a binary being present."""

    def __init__(self):
        self.calls = []

    def __call__(self, argv, timeout_s):
        self.calls.append((argv, timeout_s))
        return CommandResult(argv=argv, exit_code=0, stdout="{}", stderr="")


class AllowlistTests(unittest.TestCase):
    def setUp(self):
        self.executor = FakeExecutor()
        self.runner = LinuxCommandRunner(executor=self.executor)

    def test_readonly_probe_commands_allowed(self):
        for argv in (
            ["lsblk", "-b", "--json", "--output", "NAME,TYPE"],
            ["blkid", "-o", "json"],
            ["findmnt", "--json", "-T", "/srv/media"],
            # SPR2-A2-01 allowlist extension: read-only open-file probe.
            ["lsof", "-F", "pcnf0", "/srv/media"],
        ):
            result = self.runner.run(argv)
            self.assertTrue(result.ok)
        self.assertEqual(len(self.executor.calls), 4)

    def test_mutating_tools_rejected(self):
        """format/partition/mount/erase/force-eject tools never run (R3)."""
        for argv in (
            ["mkfs.ext4", "/dev/sdb1"],
            ["mkfs", "-t", "ext4", "/dev/sdb1"],
            ["fdisk", "/dev/sdb"],
            ["parted", "/dev/sdb", "mklabel", "gpt"],
            ["sgdisk", "--zap-all", "/dev/sdb"],
            ["dd", "if=/dev/zero", "of=/dev/sdb"],
            ["mount", "/dev/sdb1", "/srv/media"],
            ["umount", "/srv/media"],
            ["eject", "-f", "/dev/sdb"],
            ["wipefs", "-a", "/dev/sdb1"],
            ["blkdiscard", "/dev/sdb"],
            ["hdparm", "--yes-i-know-what-i-am-doing", "/dev/sdb"],
            ["rm", "-rf", "/srv/media"],
            ["sh", "-c", "rm -rf /"],
        ):
            with self.assertRaises(CommandNotAllowed):
                self.runner.run(argv)
        self.assertEqual(self.executor.calls, [])

    def test_lsof_allowlist_extension_is_probe_only(self):
        """SPR2-A2-01: lsof (read-only open-file probe) is allowlisted.

        The extension must not widen the allowlist to anything mutating: the
        eject binary itself stays forbidden (eject execution belongs to the
        future Pi-gated host service, never to this package).
        """
        from storage.adapter import READONLY_BINARIES

        self.assertIn("lsof", READONLY_BINARIES)
        # The probe invocation used by storage/eject.py runs without refusal...
        result = self.runner.run(["lsof", "-F", "pcnf0", "/srv/media"])
        self.assertTrue(result.ok)
        self.assertEqual(len(self.executor.calls), 1)
        # ...but no mutating tool gained access through the extension.
        for argv in (
            ["umount", "/srv/media"],
            ["eject", "/dev/sdb"],
        ):
            with self.assertRaises(CommandNotAllowed):
                self.runner.run(argv)
        self.assertEqual(len(self.executor.calls), 1)

    def test_absolute_path_cannot_bypass_allowlist(self):
        for argv in (
            ["/bin/mount", "/dev/sdb1", "/mnt"],
            ["/sbin/mkfs.ext4", "/dev/sdb1"],
            ["./blkid", "-o", "json"],
            ["../lsblk", "--json"],
        ):
            with self.assertRaises(CommandNotAllowed):
                self.runner.run(argv)
        self.assertEqual(self.executor.calls, [])

    def test_case_tweak_cannot_bypass(self):
        with self.assertRaises(CommandNotAllowed):
            self.runner.run(["LSBLK", "--json"])
        self.assertEqual(self.executor.calls, [])

    def test_empty_command_rejected(self):
        with self.assertRaises(CommandNotAllowed):
            self.runner.run([])
        with self.assertRaises(CommandNotAllowed):
            self.runner.run(["findmnt", ""])
        self.assertEqual(self.executor.calls, [])

    def test_non_string_args_are_stringified(self):
        result = self.runner.run(["findmnt", "--timeout", 10])
        self.assertEqual(result.argv, ("findmnt", "--timeout", "10"))

    def test_nonexistent_binary_raises_command_unavailable(self):
        def missing_exec(argv, timeout_s):
            raise FileNotFoundError(2, "No such file or directory", argv[0])

        runner = LinuxCommandRunner(executor=missing_exec)
        with self.assertRaises(CommandUnavailable):
            runner.run(["findmnt", "--json", "-T", "/srv/media"])

    def test_allowlist_contents_documented(self):
        from storage.adapter import READONLY_BINARIES

        # SPR2-A2-01: + lsof (read-only open-file probe; Linux-only).
        self.assertEqual(
            READONLY_BINARIES, frozenset({"lsblk", "blkid", "findmnt", "lsof"})
        )

    def test_default_timeout_is_finite(self):
        from storage.adapter import DEFAULT_TIMEOUT_S

        self.assertGreater(DEFAULT_TIMEOUT_S, 0)


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
