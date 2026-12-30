"""restic template + doc scans (SPR2-A5-03), mirroring the smb.conf checker.

* ``backup/templates/sshd-restic-snippet.conf`` — parsed with the stdlib:
  exactly one ``Match Group`` block on a named placeholder group (never
  ``Match All``/wildcards/reserved accounts), Chroot per user under
  ``__BACKUP_ROOT__/restic/%u``, ``ForceCommand internal-sftp``, guest-off
  analogs (no password/empty-password auth, public key only), no TTY or
  forwarding, no port/listen/subsystem change, placeholders intact, no key or
  credential material.
* ``backup/templates/restic-client.md`` — ``RESTIC_PASSWORD_FILE`` only, no
  literal secrets, version-match rule ``[U]``-flagged.
* ``backup/runbooks/pc-backup.md`` and ``backup/README.md`` §18 — binding
  statements present (doc-drift guard).
"""

from __future__ import annotations

import re
import unittest
from pathlib import Path
from typing import List, Tuple

from backup.policy import RESERVED_USERNAMES

REPO_ROOT = Path(__file__).resolve().parents[2]
SSHD_PATH = REPO_ROOT / "backup" / "templates" / "sshd-restic-snippet.conf"
CLIENT_PATH = REPO_ROOT / "backup" / "templates" / "restic-client.md"
RUNBOOK_PATH = REPO_ROOT / "backup" / "runbooks" / "pc-backup.md"
README_PATH = REPO_ROOT / "backup" / "README.md"

_SECRET_ASSIGNMENT_RE = re.compile(
    r"(?i)\b(?:passwords?|passwd|passphrase|secrets?|tokens?|api[_-]?keys?|"
    r"private[_-]?keys?|credentials?)\s*[:=]\s*(\S+)"
)
_KEY_MATERIAL_RE = re.compile(
    r"BEGIN [A-Z ]*PRIVATE KEY|ssh-(?:ed25519|rsa|dss) AAAA|ecdsa-sha2-\S+ AAAA"
)


def parse_sshd(text: str) -> Tuple[List[Tuple[str, str]], List[Tuple[str, List[Tuple[str, str]]]]]:
    """Minimal sshd_config parser → (global directives, [(match criteria, directives)])."""
    global_directives: List[Tuple[str, str]] = []
    blocks: List[Tuple[str, List[Tuple[str, str]]]] = []
    current = global_directives
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        key, _, value = line.partition(" ")
        key, value = key.strip(), value.strip()
        if key.lower() == "match":
            current = []
            blocks.append((value, current))
            continue
        current.append((key.lower(), value))
    return global_directives, blocks


def _assert_no_literal_secrets(test: unittest.TestCase, text: str, label: str) -> None:
    for match in _SECRET_ASSIGNMENT_RE.finditer(text):
        value = match.group(1).strip("`*\"'")
        test.assertTrue(
            value == "" or value.startswith("<") or re.match(r"^__[A-Z0-9_]+__$", value),
            f"{label}: possible literal secret {match.group(0)!r}",
        )
    test.assertIsNone(_KEY_MATERIAL_RE.search(text), f"{label}: key material present")


class SshdSnippetTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.text = SSHD_PATH.read_text(encoding="utf-8")
        cls.global_directives, cls.blocks = parse_sshd(cls.text)

    def _block(self):
        self.assertEqual(len(self.blocks), 1, "exactly one Match block expected")
        return self.blocks[0]

    def _get(self, directives, key):
        values = [v for k, v in directives if k == key.lower()]
        self.assertEqual(len(values), 1, f"{key} must appear exactly once")
        return values[0]

    def test_no_global_directives(self):
        # Host-wide sshd policy (Port, ListenAddress, Subsystem, AllowUsers…) is
        # outside this snippet: everything lives inside the Match block.
        self.assertEqual(self.global_directives, [])

    def test_match_group_on_named_placeholder_group(self):
        criteria, _ = self._block()
        self.assertEqual(criteria, "Group __RESTIC_BACKUP_GROUP__")
        lowered = criteria.lower()
        self.assertNotIn("all", lowered.split())
        self.assertNotIn("*", criteria)
        self.assertNotIn("!", criteria)
        for reserved in RESERVED_USERNAMES:
            self.assertNotIn(reserved, lowered.split())

    def test_chroot_per_user_under_restic_layout(self):
        _, directives = self._block()
        self.assertEqual(self._get(directives, "ChrootDirectory"), "__BACKUP_ROOT__/restic/%u")

    def test_sftp_only(self):
        _, directives = self._block()
        self.assertEqual(self._get(directives, "ForceCommand"), "internal-sftp")

    def test_guest_off_analogs(self):
        _, directives = self._block()
        self.assertEqual(self._get(directives, "PasswordAuthentication").lower(), "no")
        self.assertEqual(self._get(directives, "PermitEmptyPasswords").lower(), "no")
        self.assertEqual(self._get(directives, "PubkeyAuthentication").lower(), "yes")
        self.assertEqual(self._get(directives, "AuthenticationMethods"), "publickey")

    def test_no_tty_or_forwarding(self):
        _, directives = self._block()
        for key in ("PermitTTY", "X11Forwarding", "AllowTcpForwarding",
                    "AllowAgentForwarding", "AllowStreamLocalForwarding", "PermitTunnel",
                    "PermitUserRC"):
            with self.subTest(key=key):
                self.assertEqual(self._get(directives, key).lower(), "no")

    def test_nothing_widens_exposure(self):
        all_keys = {k for k, _ in self.global_directives}
        for _, directives in self.blocks:
            all_keys |= {k for k, _ in directives}
        for forbidden in ("port", "listenaddress", "subsystem", "permitrootlogin",
                          "gatewayports", "permitopen", "permitlisten", "acceptenv",
                          "permituserenvironment"):
            self.assertNotIn(forbidden, all_keys)

    def test_placeholders_intact(self):
        for placeholder in ("__RESTIC_BACKUP_GROUP__", "__BACKUP_ROOT__"):
            self.assertIn(placeholder, self.text)

    def test_r2_note_present(self):
        self.assertIn("R2", self.text)
        self.assertIn("DO NOT APPLY", self.text)
        self.assertIn("sshd -t", self.text)

    def test_no_literal_secrets_or_keys(self):
        _assert_no_literal_secrets(self, self.text, "sshd snippet")


class ClientTemplateTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.text = CLIENT_PATH.read_text(encoding="utf-8")

    def test_password_file_reference_only(self):
        self.assertIn("RESTIC_PASSWORD_FILE", self.text)
        # RESTIC_PASSWORD / RESTIC_PASSWORD_COMMAND appear only as refusals,
        # never as an assignment.
        self.assertNotRegex(self.text, r"RESTIC_PASSWORD(?:_COMMAND)?\s*=")
        self.assertNotRegex(self.text, r"RESTIC_PASSWORD_FILE\s*=\s*[^<\s]")

    def test_version_match_rule_flagged_unverified(self):
        self.assertIn("0.18", self.text)
        self.assertIn("0.20", self.text)
        self.assertIn("[U]", self.text)
        self.assertIn("version line as the server", self.text)

    def test_client_never_prunes(self):
        self.assertIn("never** runs `forget` or `prune`", self.text)

    def test_no_literal_secrets_or_keys(self):
        _assert_no_literal_secrets(self, self.text, "restic-client.md")


class RunbookTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.text = RUNBOOK_PATH.read_text(encoding="utf-8")

    def test_enablement_sequence(self):
        for needle in (
            "Create the repository per user (R2)",
            "sshd internal-sftp chroot (R2)",
            "check --read-data-subset",
            "**Monthly** (Pi)",
            "**Weekly** (Pi)",
            "**Daily** (PC)",
            "DEVELOPMENT_PLAN §18",
            "VERIFICATION_RESTORE_TEST",
            "sshd -t",
        ):
            with self.subTest(needle=needle):
                self.assertIn(needle, self.text)

    def test_order_repo_then_sshd_then_schedule(self):
        positions = [
            self.text.index("## 2. Create the repository"),
            self.text.index("## 3. sshd"),
            self.text.index("## 4. Schedule"),
        ]
        self.assertEqual(positions, sorted(positions))

    def test_fail_closed_retention_and_r3(self):
        self.assertIn("RetentionPolicy", self.text)
        self.assertIn("PruningNotAllowed", self.text)
        self.assertIn("R3", self.text)
        self.assertRegex(self.text, r"nothing\s+auto-prunes")

    def test_three_two_one_offsite_note(self):
        self.assertIn("3-2-1", self.text)
        self.assertIn("off-site", self.text)
        self.assertIn("§10.3", self.text)

    def test_deployment_checks_listed(self):
        from backup.restic import DEPLOYMENT_CHECKS

        section = self.text[self.text.index("## 5. Deployment checks"):
                            self.text.index("## 6.")]
        for number in range(1, len(DEPLOYMENT_CHECKS) + 1):
            self.assertIn(f"\n{number}. ", section)

    def test_nothing_executed_statement(self):
        self.assertIn("Nothing in this runbook has been executed", self.text)

    def test_no_literal_secrets(self):
        _assert_no_literal_secrets(self, self.text, "pc-backup.md")


class ReadmeResticSectionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.text = README_PATH.read_text(encoding="utf-8")

    def test_section_present(self):
        for needle in (
            "## 18. restic PC backup",
            "composition layer",
            "Enablement is R2 and Pi-gated",
            "Recovery-manifest verification note",
            "VERIFICATION_RESTORE_TEST",
            "backup/runbooks/pc-backup.md",
            "backup/templates/sshd-restic-snippet.conf",
        ):
            with self.subTest(needle=needle):
                self.assertIn(needle, self.text)

    def test_every_builder_documented(self):
        from backup import restic

        for name in restic.__all__:
            if name.startswith("build_"):
                with self.subTest(name=name):
                    self.assertIn(name, self.text)


if __name__ == "__main__":
    unittest.main()
