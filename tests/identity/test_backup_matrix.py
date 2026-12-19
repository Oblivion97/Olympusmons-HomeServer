"""Backup capability matrix: every §6 "Backup permissions" cell, asserted.

Brief SPR1-A3-01 criteria 3/4.  Expected sets are written out literally.
The defining property of this domain: administrative access to another
user's private backup data is never role-derived (ARCHITECTURE §6
CROSS_USER_GRANT_RULE); it requires an explicit, auditable grant
(identity.grants), proven here for every role and every role combination.
"""

import itertools
import unittest

from identity import (
    BACKUP_CAPABILITIES,
    CROSS_USER_BACKUP_CAPABILITIES,
    Role,
    allowed_capabilities,
    is_allowed,
)

BACKUP_ADMIN = Role.BACKUP_ADMINISTRATOR
GENERAL_BACKUP = Role.GENERAL_BACKUP_USER

#: Capabilities held by the Backup Administrator = the §6 backup-admin
#: column, minus the two grant-gated cells ("Explicit audited permission",
#: "Restricted, audited") which no role holds.
BACKUP_ADMIN_EXPECTED = frozenset(
    {
        "view_own_files",
        "upload_sync_own_files",
        "restore_own_files",
        "manage_quotas_and_retention",
        "configure_backup_jobs",
        "view_physical_drive_inventory",
        "manage_shared_folders",
    }
)

#: Capabilities held by the General Backup User = the §6 general column:
#: three "Yes" own-data cells plus the two scoped cells ("Limited device
#: settings", "Only assigned shares") as distinct capabilities.
GENERAL_BACKUP_EXPECTED = frozenset(
    {
        "view_own_files",
        "upload_sync_own_files",
        "restore_own_files",
        "configure_own_device_backup_settings",
        "access_assigned_shared_folders",
    }
)

#: Backup-admin-column capabilities the general user is denied by §6.
GENERAL_BACKUP_DENIED = frozenset(
    {
        "manage_quotas_and_retention",
        "configure_backup_jobs",
        "view_physical_drive_inventory",
        "manage_shared_folders",
    }
)

#: Roles that hold nothing at all in the backup domain.
BACKUP_EMPTY_ROLES = (
    Role.PLATFORM_ADMINISTRATOR,
    Role.MEDIA_ADMINISTRATOR,
    Role.GENERAL_MEDIA_USER,
    Role.READ_ONLY_OPERATOR,
)


class TestBackupAdministrator(unittest.TestCase):
    def test_holds_exactly_the_admin_role_cells(self):
        self.assertEqual(
            allowed_capabilities(BACKUP_ADMIN, "backup"),
            BACKUP_ADMIN_EXPECTED,
        )

    def test_does_not_hold_cross_user_capabilities(self):
        for capability in CROSS_USER_BACKUP_CAPABILITIES:
            self.assertFalse(
                is_allowed(BACKUP_ADMIN, "backup", capability),
                f"role-implied cross-user access for {capability}",
            )

    def test_does_not_hold_general_only_scoped_capabilities(self):
        # No implicit subsumption: the general user's scoped cells are their
        # own capabilities (see README open question Q3).
        self.assertFalse(
            is_allowed(BACKUP_ADMIN, "backup", "configure_own_device_backup_settings")
        )
        self.assertFalse(
            is_allowed(BACKUP_ADMIN, "backup", "access_assigned_shared_folders")
        )

    def test_holds_nothing_in_media(self):
        self.assertEqual(
            allowed_capabilities(BACKUP_ADMIN, "media"), frozenset()
        )


class TestGeneralBackupUser(unittest.TestCase):
    def test_holds_exactly_the_general_column(self):
        self.assertEqual(
            allowed_capabilities(GENERAL_BACKUP, "backup"),
            GENERAL_BACKUP_EXPECTED,
        )

    def test_own_data_trio_granted(self):
        for capability in ("view_own_files", "upload_sync_own_files", "restore_own_files"):
            self.assertTrue(is_allowed(GENERAL_BACKUP, "backup", capability))

    def test_denied_every_admin_only_capability(self):
        for capability in GENERAL_BACKUP_DENIED:
            self.assertFalse(
                is_allowed(GENERAL_BACKUP, "backup", capability),
                f"general backup user unexpectedly allowed {capability}",
            )

    def test_denied_cross_user_capabilities(self):
        for capability in CROSS_USER_BACKUP_CAPABILITIES:
            self.assertFalse(is_allowed(GENERAL_BACKUP, "backup", capability))

    def test_holds_nothing_in_media(self):
        self.assertEqual(
            allowed_capabilities(GENERAL_BACKUP, "media"), frozenset()
        )


class TestNoRoleImpliesCrossUserAccess(unittest.TestCase):
    """Criterion 4: the grant-gated cells are in no role's set, ever."""

    def test_no_single_role_holds_cross_user_capabilities(self):
        for role in Role:
            for capability in CROSS_USER_BACKUP_CAPABILITIES:
                self.assertFalse(is_allowed(role, "backup", capability))

    def test_no_role_combination_holds_cross_user_capabilities(self):
        for size in range(len(Role) + 1):
            for subset in itertools.combinations(list(Role), size):
                for capability in CROSS_USER_BACKUP_CAPABILITIES:
                    self.assertFalse(
                        is_allowed(subset, "backup", capability),
                        f"{capability} leaked via roles {subset}",
                    )

    def test_empty_and_unknown_roles_deny_cross_user_capabilities(self):
        for capability in CROSS_USER_BACKUP_CAPABILITIES:
            self.assertFalse(is_allowed(None, "backup", capability))
            self.assertFalse(is_allowed(frozenset(), "backup", capability))
            self.assertFalse(is_allowed({"ghost"}, "backup", capability))


class TestOtherRolesInBackupDomain(unittest.TestCase):
    def test_non_backup_roles_hold_nothing(self):
        for role in BACKUP_EMPTY_ROLES:
            self.assertEqual(
                allowed_capabilities(role, "backup"),
                frozenset(),
                f"{role} unexpectedly holds backup capabilities",
            )

    def test_backup_capability_set_shape(self):
        # 11 distinct capabilities: 7 role-held + 2 general-only scoped
        # + 2 grant-gated cross-user.
        self.assertEqual(len(BACKUP_CAPABILITIES), 11)
        self.assertEqual(
            BACKUP_CAPABILITIES,
            BACKUP_ADMIN_EXPECTED
            | GENERAL_BACKUP_EXPECTED
            | CROSS_USER_BACKUP_CAPABILITIES,
        )
        # Own-data trio is shared by both backup roles; the sets otherwise
        # do not overlap except through it.
        self.assertEqual(
            BACKUP_ADMIN_EXPECTED & GENERAL_BACKUP_EXPECTED,
            frozenset(
                {"view_own_files", "upload_sync_own_files", "restore_own_files"}
            ),
        )


if __name__ == "__main__":
    unittest.main()
