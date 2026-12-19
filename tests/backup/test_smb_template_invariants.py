"""Samba template invariant checker (SPR1-A5-01, ARCHITECTURE §6/§14).

Parses ``backup/smb.conf.template`` with the standard library only and asserts
the binding invariants of the brief (acceptance criterion 2):

* guest-ok is ABSENT in its permissive form — no ``guest ok = yes`` /
  ``guest only = yes`` / ``public = yes`` anywhere, and ``map to guest =
  Never`` is pinned in ``[global]`` (guest SMB access impossible, no
  exceptions);
* access restrictions are OBEYED everywhere — deny-by-default global host
  allowlist, ``valid users`` on every share, SMB2 minimum protocol;
* NO wide-open shares exist — every share is bound to the per-user layout or
  an explicit named user list, and nothing widens the allowlist.

The template is a TEMPLATE: its placeholders (``__HOST_ALLOWLIST__``,
``__BACKUP_ROOT__``) are deliberately invalid values so the file cannot be
applied unedited (smbd refuses a config it cannot parse — fail closed). The
checker asserts the placeholders are still intact.
"""

from __future__ import annotations

import re
import unittest
from pathlib import Path
from typing import Dict, List, Tuple

REPO_ROOT = Path(__file__).resolve().parents[2]
TEMPLATE_PATH = REPO_ROOT / "backup" / "smb.conf.template"

_PERMISSIVE_GUEST_RE = re.compile(
    r"^\s*(guest\s+ok|guest\s+only|public)\s*=\s*yes\b", re.IGNORECASE
)
_MAP_TO_GUEST_RE = re.compile(r"^\s*map to guest\s*=\s*(\S+)", re.IGNORECASE | re.MULTILINE)
_STANZA_RE = re.compile(r"^\s*\[([^\]]+)\]\s*$")


def parse_smb_stanzas(text: str) -> Dict[str, List[Tuple[str, str]]]:
    """Minimal stdlib smb.conf parser: stanza name → [(lowercased key, value)]."""
    stanzas: Dict[str, List[Tuple[str, str]]] = {}
    current: List[Tuple[str, str]] = []
    name = ""
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith(("#", ";")):
            continue
        match = _STANZA_RE.match(line)
        if match:
            name = match.group(1)
            current = stanzas.setdefault(name, [])
            continue
        if "=" in line and name:
            key, _, value = line.partition("=")
            current.append((key.strip().lower(), value.strip()))
    return stanzas


def share_stanzas(stanzas: Dict[str, List[Tuple[str, str]]]) -> Dict[str, List[Tuple[str, str]]]:
    """All stanzas except [global] — the file's shares."""
    return {name: params for name, params in stanzas.items() if name.lower() != "global"}


def get_param(params: List[Tuple[str, str]], key: str) -> str:
    """First value for *key* (case-insensitive); '' when absent."""
    for candidate_key, value in params:
        if candidate_key == key.lower():
            return value
    return ""


def has_param(params: List[Tuple[str, str]], key: str) -> bool:
    return any(candidate_key == key.lower() for candidate_key, _ in params)


class GlobalSectionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.text = TEMPLATE_PATH.read_text(encoding="utf-8")
        cls.stanzas = parse_smb_stanzas(cls.text)
        cls.global_params = cls.stanzas.get("global", [])

    def test_global_section_exists(self):
        self.assertTrue(self.global_params, "[global] stanza missing")

    def test_map_to_guest_is_never(self):
        self.assertEqual(get_param(self.global_params, "map to guest").lower(), "never")

    def test_global_guest_ok_is_explicitly_no(self):
        self.assertEqual(get_param(self.global_params, "guest ok").lower(), "no")

    def test_standalone_user_security(self):
        self.assertEqual(get_param(self.global_params, "server role").lower(),
                         "standalone server")
        self.assertEqual(get_param(self.global_params, "security").lower(), "user")

    def test_global_host_allowlist_placeholder_present(self):
        # Deny-by-default reachability: only the placeholder sits between the
        # template and a real allowlist; the deployment replaces it.
        self.assertEqual(get_param(self.global_params, "hosts allow"),
                         "__HOST_ALLOWLIST__")

    def test_smb2_minimum_protocol(self):
        self.assertGreaterEqual(
            get_param(self.global_params, "server min protocol").upper(), "SMB2"
        )
        self.assertGreaterEqual(
            get_param(self.global_params, "client min protocol").upper(), "SMB2"
        )

    def test_no_printer_services(self):
        self.assertEqual(get_param(self.global_params, "load printers").lower(), "no")
        self.assertEqual(get_param(self.global_params, "disable spoolss").lower(), "yes")

    def test_r2_deployment_note_present(self):
        self.assertIn("R2 DEPLOYMENT NOTE", self.text)
        self.assertIn("Phase 1/2", self.text)

    def test_smb_is_a_transport_note_present(self):
        self.assertIn("SMB IS A TRANSPORT, NOT A BACKUP", self.text)


class GuestImpossibleTests(unittest.TestCase):
    """ARCHITECTURE §6/§14: no guest SMB access — no exceptions."""

    @classmethod
    def setUpClass(cls):
        cls.text = TEMPLATE_PATH.read_text(encoding="utf-8")
        cls.stanzas = parse_smb_stanzas(cls.text)

    def test_no_permissive_guest_option_anywhere(self):
        for raw_line in self.text.splitlines():
            self.assertIsNone(
                _PERMISSIVE_GUEST_RE.match(raw_line),
                f"permissive guest option found: {raw_line!r}",
            )

    def test_map_to_guest_is_never_everywhere_it_appears(self):
        occurrences = _MAP_TO_GUEST_RE.findall(self.text)
        self.assertTrue(occurrences, "map to guest must be pinned")
        for value in occurrences:
            self.assertEqual(value.lower(), "never")

    def test_commented_example_shares_stay_guest_free(self):
        # Even the OPTIONAL commented example must not suggest guest access.
        self.assertNotIn("guest ok = yes", self.text.lower())
        self.assertNotIn("guest only = yes", self.text.lower())
        self.assertNotIn("guest account", self.text.lower())


class ObeyRestrictionsTests(unittest.TestCase):
    """Every share obeys the access restrictions (brief: 'obey restrictions present')."""

    @classmethod
    def setUpClass(cls):
        cls.text = TEMPLATE_PATH.read_text(encoding="utf-8")
        cls.stanzas = parse_smb_stanzas(cls.text)
        cls.shares = share_stanzas(cls.stanzas)

    def test_at_least_one_share_is_defined(self):
        self.assertIn("backup", {name.lower() for name in self.shares})

    def test_every_share_has_valid_users(self):
        for name, params in self.shares.items():
            value = get_param(params, "valid users")
            self.assertTrue(
                value, f"share [{name}] has no valid users restriction"
            )

    def test_no_share_widens_the_host_allowlist(self):
        for name, params in self.shares.items():
            if has_param(params, "hosts allow"):
                value = get_param(params, "hosts allow")
                self.assertNotIn(
                    "0.0.0.0/0", value,
                    f"share [{name}] widens the host allowlist to the world",
                )

    def test_personal_share_binds_valid_users_to_the_path_owner(self):
        backup = self.stanzas.get("backup", [])
        self.assertEqual(get_param(backup, "path"), "__BACKUP_ROOT__/users/%u")
        self.assertEqual(get_param(backup, "valid users"), "%u")

    def test_personal_share_is_read_write_but_not_browseable(self):
        backup = self.stanzas.get("backup", [])
        self.assertEqual(get_param(backup, "read only").lower(), "no")
        self.assertEqual(get_param(backup, "browseable").lower(), "no")

    def test_previous_version_store_stays_visible(self):
        # `.stversions` is the restore surface (§10.1); Samba's default
        # hiding of dot files must be explicitly disabled here.
        backup = self.stanzas.get("backup", [])
        self.assertEqual(get_param(backup, "hide dot files").lower(), "no")

    def test_symlink_escape_protection_pinned(self):
        backup = self.stanzas.get("backup", [])
        self.assertEqual(get_param(backup, "wide links").lower(), "no")

    def test_restrictive_creation_masks(self):
        backup = self.stanzas.get("backup", [])
        self.assertEqual(get_param(backup, "create mask"), "0640")
        self.assertEqual(get_param(backup, "directory mask"), "0750")


class NoWideOpenSharesTests(unittest.TestCase):
    """No share may exist without an explicit restriction chain."""

    @classmethod
    def setUpClass(cls):
        cls.text = TEMPLATE_PATH.read_text(encoding="utf-8")
        cls.stanzas = parse_smb_stanzas(cls.text)
        cls.shares = share_stanzas(cls.stanzas)

    def test_every_share_is_restricted_by_valid_users_and_global_allowlist(self):
        # The global hosts allowlist covers all shares (deny-by-default);
        # each share must additionally carry `valid users`. A share missing
        # either link would be wide-open — none may exist.
        self.assertTrue(has_param(self.stanzas.get("global", []), "hosts allow"))
        for name, params in self.shares.items():
            self.assertTrue(
                has_param(params, "valid users"),
                f"wide-open share detected: [{name}] lacks valid users",
            )

    def test_optional_shared_example_uses_an_explicit_user_list(self):
        # The commented [family-shared] example must model the correct shape:
        # an explicit named list, never %u, never guest.
        self.assertIn("__SHARED_FOLDER_USERS__", self.text)

    def test_placeholders_are_still_intact(self):
        # The template must remain inapplicable-as-is (fail closed): the
        # placeholders are deliberately invalid values.
        self.assertIn("__HOST_ALLOWLIST__", self.text)
        self.assertIn("__BACKUP_ROOT__", self.text)


class LayoutConsistencyTests(unittest.TestCase):
    """The SMB share, the compose bind and the policy model agree on one layout."""

    def test_smb_path_matches_policy_layout(self):
        from backup.policy import BACKUP_USERS_DIRNAME, user_root

        self.assertEqual(BACKUP_USERS_DIRNAME, "users")
        # user_root() places the username exactly where the share's %u
        # expands: <root>/users/<user> — the template's placeholder stands
        # in for <root>, %u for <user>.
        self.assertEqual(
            user_root("/srv/backup", "alice"), "/srv/backup/users/alice"
        )
        self.assertIn(
            "__BACKUP_ROOT__/users/%u", TEMPLATE_PATH.read_text(encoding="utf-8")
        )

    def test_compose_binds_the_same_users_subtree(self):
        compose_text = (REPO_ROOT / "backup" / "compose.yaml").read_text(encoding="utf-8")
        self.assertIn("${BACKUP_ROOT:", compose_text)
        self.assertIn("/users", compose_text)


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
