"""Cross-check of the identity model against ARCHITECTURE §6, verbatim.

The expected tables below are an independent transcription of the §6
"Media permissions" and "Backup permissions" tables (rows and column
headers in table order, cell texts verbatim), plus the six verbatim role
names.  They are compared cell-by-cell against
``identity.model.CAPABILITY_CELLS`` so any drift between the model and the
architecture baseline fails loudly instead of silently redefining policy.
"""

import unittest

from identity import (
    BACKUP_CELLS,
    CAPABILITY_CELLS,
    CROSS_USER_BACKUP_CAPABILITIES,
    CROSS_USER_GRANT_RULE,
    MEDIA_CELLS,
    MEDIA_CAPABILITIES,
    BACKUP_CAPABILITIES,
    ROLE_CAPABILITIES,
    ROLE_DISPLAY_NAMES,
    Domain,
    Role,
)


class TestRolesVerbatim(unittest.TestCase):
    """Brief criterion 1: six roles exactly as named in ARCHITECTURE §6."""

    EXPECTED_ROLE_NAMES = (
        "Platform Administrator",
        "Media Administrator",
        "Backup Administrator",
        "General Media User",
        "General Backup User",
        "Read-only Operator",
    )

    def test_exactly_six_roles(self):
        self.assertEqual(len(Role), 6)

    def test_role_display_names_are_verbatim(self):
        self.assertEqual(
            tuple(ROLE_DISPLAY_NAMES[role] for role in Role),
            self.EXPECTED_ROLE_NAMES,
        )

    def test_role_ids_stable(self):
        self.assertEqual(
            [role.value for role in Role],
            [
                "platform_administrator",
                "media_administrator",
                "backup_administrator",
                "general_media_user",
                "general_backup_user",
                "read_only_operator",
            ],
        )


class TestMediaTableVerbatim(unittest.TestCase):
    """§6 "Media permissions" table, transcribed cell by cell."""

    EXPECTED_CELLS = (
        ("Browse permitted library", "Admin", "Yes"),
        ("Browse permitted library", "General user", "Yes"),
        ("Stream", "Admin", "Yes"),
        ("Stream", "General user", "Yes"),
        ("Personal watch history and continue watching", "Admin", "Yes"),
        ("Personal watch history and continue watching", "General user", "Yes"),
        ("Submit movie/series request", "Admin", "Yes"),
        ("Submit movie/series request", "General user", "Yes"),
        ("Approve requests", "Admin", "Yes"),
        ("Approve requests", "General user", "No"),
        ("Manage download queue", "Admin", "Yes"),
        ("Manage download queue", "General user", "No"),
        ("Change quality profiles", "Admin", "Yes"),
        ("Change quality profiles", "General user", "No"),
        ("Delete or move library files", "Admin", "Yes"),
        ("Delete or move library files", "General user", "No"),
        ("Manage media users", "Admin", "Yes"),
        ("Manage media users", "General user", "No"),
        ("View system resource details", "Admin", "Yes"),
        ("View system resource details", "General user", "Limited status only"),
    )

    def test_twenty_cells_in_table_order(self):
        observed = tuple(
            (cell.row, cell.column, cell.cell) for cell in MEDIA_CELLS
        )
        self.assertEqual(observed, self.EXPECTED_CELLS)

    def test_media_cells_reference_media_domain(self):
        for cell in MEDIA_CELLS:
            self.assertEqual(cell.domain, Domain.MEDIA)


class TestBackupTableVerbatim(unittest.TestCase):
    """§6 "Backup permissions" table, transcribed cell by cell."""

    EXPECTED_CELLS = (
        ("View own files", "Backup admin", "Yes"),
        ("View own files", "General user", "Yes"),
        ("Upload/synchronize own files", "Backup admin", "Yes"),
        ("Upload/synchronize own files", "General user", "Yes"),
        ("Restore own files", "Backup admin", "Yes"),
        ("Restore own files", "General user", "Yes"),
        ("Access another user's files", "Backup admin",
         "Explicit audited permission"),
        ("Access another user's files", "General user", "No"),
        ("Manage quotas and retention", "Backup admin", "Yes"),
        ("Manage quotas and retention", "General user", "No"),
        ("Configure backup jobs", "Backup admin", "Yes"),
        ("Configure backup jobs", "General user", "Limited device settings"),
        ("Delete another user's data", "Backup admin", "Restricted, audited"),
        ("Delete another user's data", "General user", "No"),
        ("View physical drive inventory", "Backup admin", "Yes"),
        ("View physical drive inventory", "General user", "No"),
        ("Manage shared folders", "Backup admin", "Yes"),
        ("Manage shared folders", "General user", "Only assigned shares"),
    )

    def test_eighteen_cells_in_table_order(self):
        observed = tuple(
            (cell.row, cell.column, cell.cell) for cell in BACKUP_CELLS
        )
        self.assertEqual(observed, self.EXPECTED_CELLS)

    def test_backup_cells_reference_backup_domain(self):
        for cell in BACKUP_CELLS:
            self.assertEqual(cell.domain, Domain.BACKUP)


class TestCrossUserGrantRule(unittest.TestCase):
    """Brief criterion 4: cross-user backup access is never role-derived."""

    def test_normative_sentence_transcribed_verbatim(self):
        # L-2 (review SPR1-A8-05): full verbatim equality against an
        # independent transcription of the §6 sentence — no unchecked
        # remainder, unlike the previous two-fragment check.
        self.assertEqual(
            CROSS_USER_GRANT_RULE,
            "Administrative access to another user's private backup data "
            "must be explicit, logged and auditable. Do not treat a generic "
            "administrator role as blanket consent to browse personal files.",
        )

    def test_exactly_two_grant_gated_capabilities(self):
        self.assertEqual(
            CROSS_USER_BACKUP_CAPABILITIES,
            frozenset(
                {"access_another_users_files", "delete_another_users_data"}
            ),
        )

    def test_grant_gated_cells_carry_no_roles(self):
        gated = [
            cell
            for cell in CAPABILITY_CELLS
            if cell.capability in CROSS_USER_BACKUP_CAPABILITIES
        ]
        self.assertEqual(len(gated), 2)
        for cell in gated:
            self.assertEqual(cell.granted_roles, frozenset())
            self.assertTrue(cell.requires_explicit_grant)


class TestColumnRoleMapping(unittest.TestCase):
    """Each table column maps to exactly one role; cells grant only that role."""

    def test_media_admin_column_maps_to_media_administrator(self):
        for cell in MEDIA_CELLS:
            if cell.column == "Admin" and cell.capability is not None:
                self.assertEqual(
                    cell.granted_roles, frozenset({Role.MEDIA_ADMINISTRATOR})
                )

    def test_media_general_column_maps_to_general_media_user(self):
        for cell in MEDIA_CELLS:
            if cell.column == "General user" and cell.capability is not None:
                self.assertEqual(
                    cell.granted_roles, frozenset({Role.GENERAL_MEDIA_USER})
                )

    def test_backup_admin_column_maps_to_backup_administrator(self):
        for cell in BACKUP_CELLS:
            if cell.column == "Backup admin" and cell.capability is not None:
                if cell.requires_explicit_grant:
                    # "Explicit audited permission" / "Restricted, audited":
                    # even the backup-admin column grants nothing by role.
                    self.assertEqual(cell.granted_roles, frozenset())
                else:
                    self.assertEqual(
                        cell.granted_roles,
                        frozenset({Role.BACKUP_ADMINISTRATOR}),
                    )

    def test_backup_general_column_maps_to_general_backup_user(self):
        for cell in BACKUP_CELLS:
            if cell.column == "General user" and cell.capability is not None:
                self.assertEqual(
                    cell.granted_roles, frozenset({Role.GENERAL_BACKUP_USER})
                )


class TestDerivedMatricesConsistent(unittest.TestCase):
    """ROLE_CAPABILITIES must be exactly the union of granting cells."""

    def test_every_capability_is_some_cells_encoding(self):
        encoded = {
            cell.capability for cell in CAPABILITY_CELLS if cell.capability
        }
        self.assertEqual(encoded, MEDIA_CAPABILITIES | BACKUP_CAPABILITIES)

    def test_role_sets_equal_cell_union(self):
        for domain, cells in (
            (Domain.MEDIA, MEDIA_CELLS),
            (Domain.BACKUP, BACKUP_CELLS),
        ):
            matrix = ROLE_CAPABILITIES[domain]
            for role in Role:
                expected = frozenset(
                    cell.capability
                    for cell in cells
                    if cell.capability is not None and role in cell.granted_roles
                )
                self.assertEqual(matrix[role], expected)


if __name__ == "__main__":
    unittest.main()
