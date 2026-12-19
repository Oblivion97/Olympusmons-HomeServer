"""Documentation-contract and cross-package tests (SPR1-A5-01).

Two jobs:

1. **Doc-drift guard** — the statements the brief makes mandatory for
   ``backup/README.md`` (acceptance criterion 4) must stay present: the
   restore workflows incl. delegated recovery via the identity grant
   contract, the phone deletion-protection and PC versioning notes, the
   stale-backup plan, the 3-2-1 guidance, and the R2/Pi-gated deployment
   prerequisites. If a future edit removes a binding statement, the suite
   fails instead of the contract silently eroding.
2. **Identity-contract cross-check** — the capability names this package
   documents must actually exist in the identity model, and the cross-user
   backup capabilities must remain reachable ONLY through explicit grants
   (identity contract; never role-derived).
"""

from __future__ import annotations

import re
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
README_PATH = REPO_ROOT / "backup" / "README.md"
GITIGNORE_PATH = REPO_ROOT / ".gitignore"


class ReadmeContractTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.text = README_PATH.read_text(encoding="utf-8")

    def assert_section_present(self, needle: str, why: str):
        self.assertIn(needle, self.text, f"missing required statement: {why}")

    # --- SMB is a transport, never a backup (ARCHITECTURE §10.2) ---
    def test_smb_transport_statement(self):
        self.assert_section_present(
            "SMB is a transport, never a backup",
            "SMB is a transport/share, not a backup strategy (§10.2)",
        )

    # --- restore workflows (brief criterion 4) ---
    def test_own_file_restore_workflow(self):
        self.assert_section_present("Own-file restore", "own-file restore workflow")

    def test_previous_version_restore_workflow(self):
        self.assert_section_present(
            "Previous-version restore", "previous-version restore workflow"
        )
        self.assert_section_present(".stversions", "versioned restore surface")

    def test_delegated_recovery_requires_explicit_identity_grant(self):
        self.assert_section_present(
            "Delegated admin recovery", "delegated recovery section"
        )
        self.assert_section_present(
            "BackupAccessGrant", "identity grants model cited"
        )
        self.assert_section_present(
            "is_allowed_with_explicit_grants", "identity evaluation entry point cited"
        )
        self.assert_section_present(
            "never", "no role implies cross-user access"
        )
        self.assertIn("access_another_users_files", self.text)
        self.assertIn("delete_another_users_data", self.text)

    # --- device cases (brief criterion 4) ---
    def test_phone_deletion_protection_note(self):
        self.assert_section_present(
            "deletion protection note", "phone deletion-protection note"
        )
        self.assertIn("receive-only", self.text)
        self.assertIn("trash-can", self.text)

    def test_pc_versioning_note(self):
        self.assert_section_present("PC case", "PC versioning note")
        self.assertIn("staggered", self.text)

    # --- operations (brief criterion 4) ---
    def test_stale_backup_detection_plan(self):
        self.assert_section_present(
            "Stale-backup detection", "stale-backup detection plan"
        )

    def test_three_two_one_guidance(self):
        self.assert_section_present(
            "Same-drive copies are never disaster protection",
            "ARCHITECTURE §10.3 normative statement",
        )
        self.assertIn("3-2-1", self.text)
        self.assertIn("off-site", self.text)

    def test_deployment_prerequisites_are_pi_gated_and_r2_flagged(self):
        self.assert_section_present(
            "Deployment prerequisites", "deployment prereqs section"
        )
        self.assertIn("R2", self.text)
        self.assertIn("Phase 1/2", self.text)
        self.assertIn("Pi-gated", self.text)
        self.assertIn("2:4.22.11+dfsg-0+deb13u3", self.text)  # survey's host package

    # --- isolation + storage contract (§11.1; storage README) ---
    def test_isolation_layout_documented(self):
        self.assert_section_present("Isolation layout", "§11.1 isolation layout")
        self.assertIn("backup-sync", self.text)
        self.assertIn("CONFIG_ROOT", self.text)
        self.assertIn("BACKUP_ROOT", self.text)

    def test_storage_guard_contract_cited(self):
        self.assertIn("WriteGuard", self.text)
        self.assertIn("storage/README.md", self.text)

    # --- security statements ---
    def test_guest_access_impossible_statement(self):
        self.assertIn("Guest", self.text)
        self.assertIn("no exceptions", self.text)

    def test_image_pinning_evidence_cited_with_url(self):
        self.assertIn(
            "https://hub.docker.com/v2/repositories/syncthing/syncthing/tags",
            self.text,
        )
        self.assertIn(
            "sha256:49a99e4b6c1304ecd7b726a0fc04c6481a51aa47b5b1cecfb7b595f2ef4f9078",
            self.text,
        )
        self.assertIn(
            "sha256:3d09b72bc0452fa73560faff741e5443148cc31f8aa22c15ff965d796d7bb2d0",
            self.text,
        )

    def test_no_literal_secrets_in_docs(self):
        # Docs describe the secret store; they must not contain one.
        for match in re.findall(r"(?i)\bpassword\s*[:=]\s*(\S+)", self.text):
            self.assertIn("<", match, f"possible literal password in README: {match!r}")

    def test_fail_closed_retention_statement(self):
        self.assert_section_present(
            "no prune action is representable", "fail-closed retention rule"
        )
        self.assertIn("PruningNotAllowed", self.text)
        self.assertIn("no delete executor", self.text)

    def test_bidirectional_deletion_is_explicit_opt_in(self):
        self.assertIn("bidirectional_deletion_opt_in", self.text)
        self.assertIn("explicitly selects a bidirectional deletion policy", self.text)


class IdentityContractCrossCheckTests(unittest.TestCase):
    """Consume the identity contract read-only; keep the docs honest (A3)."""

    def test_cross_user_capabilities_are_grant_only(self):
        from identity.model import CROSS_USER_BACKUP_CAPABILITIES

        self.assertEqual(
            set(CROSS_USER_BACKUP_CAPABILITIES),
            {"access_another_users_files", "delete_another_users_data"},
        )

    def test_no_role_holds_the_cross_user_capabilities(self):
        from identity.model import ROLE_CAPABILITIES, Domain

        for domain_map in ROLE_CAPABILITIES.values():
            for _role, capabilities in domain_map.items():
                self.assertFalse(
                    capabilities & {"access_another_users_files",
                                    "delete_another_users_data"},
                    "a role holds a cross-user backup capability — violates §6",
                )
        _ = Domain.BACKUP  # referenced for completeness of the import contract

    def test_documented_general_user_capabilities_exist(self):
        from identity.model import ROLE_CAPABILITIES, Domain, Role

        held = ROLE_CAPABILITIES[Domain.BACKUP]
        general = held[Role.GENERAL_BACKUP_USER]
        admin = held[Role.BACKUP_ADMINISTRATOR]
        # Own-space capabilities both backup roles hold (§6 "Yes" in both
        # columns for view/upload-sync/restore own files).
        for capability in ("view_own_files", "upload_sync_own_files",
                           "restore_own_files"):
            self.assertIn(capability, general)
            self.assertIn(capability, admin)
        # The "Limited device settings" / "Only assigned shares" cells are
        # the GENERAL user's distinct capabilities (identity Q3: no implicit
        # subsumption — the admin holds the full variants instead).
        for capability in ("configure_own_device_backup_settings",
                           "access_assigned_shared_folders"):
            self.assertIn(capability, general)
            self.assertNotIn(capability, admin)
        self.assertIn("configure_backup_jobs", admin)
        self.assertIn("manage_shared_folders", admin)

    def test_retention_management_is_a_backup_administrator_capability(self):
        from identity.model import ROLE_CAPABILITIES, Domain, Role

        held = ROLE_CAPABILITIES[Domain.BACKUP]
        self.assertIn("manage_quotas_and_retention",
                      held[Role.BACKUP_ADMINISTRATOR])
        self.assertNotIn("manage_quotas_and_retention",
                         held[Role.GENERAL_BACKUP_USER])

    def test_roles_can_never_allow_cross_user_access(self):
        from itertools import combinations

        from identity.authorize import is_allowed
        from identity.model import Domain, Role

        roles = list(Role)
        for size in range(len(roles) + 1):
            for subset in combinations(roles, size):
                for capability in ("access_another_users_files",
                                   "delete_another_users_data"):
                    self.assertFalse(
                        is_allowed(list(subset), Domain.BACKUP, capability),
                        f"roles {subset} imply {capability}",
                    )

    def test_explicit_grant_is_the_only_allow_path(self):
        from identity.authorize import is_allowed
        from identity.grants import BackupAccessGrant, is_allowed_with_explicit_grants
        from identity.model import Domain, Role

        capability = "access_another_users_files"
        self.assertFalse(
            is_allowed([Role.BACKUP_ADMINISTRATOR], Domain.BACKUP, capability)
        )
        self.assertFalse(
            is_allowed([Role.PLATFORM_ADMINISTRATOR], Domain.BACKUP, capability)
        )
        grant = BackupAccessGrant(
            grant_id="G-001",
            subject_user="admin-bob",
            data_owner_user="alice",
            capabilities=frozenset({capability}),
            issued_by="backup-admin",
            issued_at="2026-12-20T00:00:00+00:00",
            reason="Delegated recovery for A5 restore-test drill",
        )
        self.assertTrue(
            is_allowed_with_explicit_grants(
                [Role.BACKUP_ADMINISTRATOR], [grant],
                domain=Domain.BACKUP, capability=capability,
                subject_user="admin-bob", data_owner_user="alice",
            )
        )
        revoked = BackupAccessGrant(
            grant_id="G-002",
            subject_user="admin-bob",
            data_owner_user="alice",
            capabilities=frozenset({capability}),
            issued_by="backup-admin",
            issued_at="2026-12-20T00:00:00+00:00",
            reason="revoked after use",
            revoked=True,
        )
        self.assertFalse(
            is_allowed_with_explicit_grants(
                [Role.BACKUP_ADMINISTRATOR], [revoked],
                domain=Domain.BACKUP, capability=capability,
                subject_user="admin-bob", data_owner_user="alice",
            )
        )


class SecretHygieneTests(unittest.TestCase):
    """The real .env is never committed (AGENT_SYSTEM §11; ARCHITECTURE §14)."""

    def test_gitignore_covers_env_files(self):
        patterns = GITIGNORE_PATH.read_text(encoding="utf-8").splitlines()
        self.assertIn(".env", patterns)
        self.assertTrue(any(p == ".env.*" for p in patterns))
        # backup/.env.example is force-added (git add -f) — the deliverable
        # must exist on disk next to the compose file.
        self.assertTrue((REPO_ROOT / "backup" / ".env.example").is_file())
        self.assertFalse((REPO_ROOT / "backup" / ".env").exists(),
                         "a real .env must never exist in the repo")


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
