"""Media capability matrix: every §6 "Media permissions" cell, asserted.

Brief SPR1-A3-01 criterion 3.  Expected sets are written out literally so a
matrix change cannot pass by silently redefining both sides.
"""

import unittest

from identity import (
    MEDIA_CAPABILITIES,
    Role,
    allowed_capabilities,
    is_allowed,
)

MEDIA_ADMIN = Role.MEDIA_ADMINISTRATOR
GENERAL_MEDIA = Role.GENERAL_MEDIA_USER

#: Capabilities held by the Media Administrator = every "Yes" in the §6
#: admin column (10 of 10 media rows).
MEDIA_ADMIN_EXPECTED = frozenset(
    {
        "browse_permitted_library",
        "stream",
        "personal_watch_history_and_continue_watching",
        "submit_movie_series_request",
        "approve_requests",
        "manage_download_queue",
        "change_quality_profiles",
        "delete_or_move_library_files",
        "manage_media_users",
        "view_system_resource_details",
    }
)

#: Capabilities held by the General Media User = the §6 general column:
#: four "Yes" cells plus "Limited status only" (its own capability).
GENERAL_MEDIA_EXPECTED = frozenset(
    {
        "browse_permitted_library",
        "stream",
        "personal_watch_history_and_continue_watching",
        "submit_movie_series_request",
        "view_limited_system_status",
    }
)

#: Admin-column capabilities the general user is denied by §6.
GENERAL_MEDIA_DENIED = frozenset(
    {
        "approve_requests",
        "manage_download_queue",
        "change_quality_profiles",
        "delete_or_move_library_files",
        "manage_media_users",
        "view_system_resource_details",
    }
)

#: Roles that hold nothing at all in the media domain.
MEDIA_EMPTY_ROLES = (
    Role.PLATFORM_ADMINISTRATOR,
    Role.BACKUP_ADMINISTRATOR,
    Role.GENERAL_BACKUP_USER,
    Role.READ_ONLY_OPERATOR,
)


class TestMediaAdministrator(unittest.TestCase):
    def test_holds_exactly_the_admin_column(self):
        self.assertEqual(
            allowed_capabilities(MEDIA_ADMIN, "media"), MEDIA_ADMIN_EXPECTED
        )

    def test_holds_every_media_capability_declared(self):
        # The admin column answers "Yes" on all ten §6 media rows, so the
        # media domain defines no capability the admin lacks.
        self.assertEqual(MEDIA_ADMIN_EXPECTED, MEDIA_CAPABILITIES -
                         {"view_limited_system_status"})

    def test_general_only_capability_not_granted(self):
        # No implicit subsumption: "Limited status only" is the general
        # user's cell; the admin's "Yes" is the full-detail capability.
        self.assertFalse(
            is_allowed(MEDIA_ADMIN, "media", "view_limited_system_status")
        )

    def test_holds_nothing_in_backup(self):
        self.assertEqual(
            allowed_capabilities(MEDIA_ADMIN, "backup"), frozenset()
        )


class TestGeneralMediaUser(unittest.TestCase):
    def test_holds_exactly_the_general_column(self):
        self.assertEqual(
            allowed_capabilities(GENERAL_MEDIA, "media"),
            GENERAL_MEDIA_EXPECTED,
        )

    def test_denied_every_admin_only_capability(self):
        for capability in GENERAL_MEDIA_DENIED:
            self.assertFalse(
                is_allowed(GENERAL_MEDIA, "media", capability),
                f"general user unexpectedly allowed {capability}",
            )

    def test_limited_status_is_not_full_details(self):
        self.assertTrue(
            is_allowed(GENERAL_MEDIA, "media", "view_limited_system_status")
        )
        self.assertFalse(
            is_allowed(GENERAL_MEDIA, "media", "view_system_resource_details")
        )

    def test_holds_nothing_in_backup(self):
        self.assertEqual(
            allowed_capabilities(GENERAL_MEDIA, "backup"), frozenset()
        )


class TestOtherRolesInMediaDomain(unittest.TestCase):
    def test_non_media_roles_hold_nothing(self):
        for role in MEDIA_EMPTY_ROLES:
            self.assertEqual(
                allowed_capabilities(role, "media"),
                frozenset(),
                f"{role} unexpectedly holds media capabilities",
            )
            for capability in MEDIA_CAPABILITIES:
                self.assertFalse(is_allowed(role, "media", capability))


class TestMediaCapabilitySetShape(unittest.TestCase):
    """The media domain defines exactly the 11 capabilities §6 encodes."""

    def test_eleven_distinct_capabilities(self):
        self.assertEqual(len(MEDIA_CAPABILITIES), 11)
        self.assertIn("view_system_resource_details", MEDIA_CAPABILITIES)
        self.assertIn("view_limited_system_status", MEDIA_CAPABILITIES)

    def test_limited_and_full_are_distinct_capabilities(self):
        self.assertNotIn(
            "view_limited_system_status", GENERAL_MEDIA_DENIED
        )
        self.assertIn("view_system_resource_details", GENERAL_MEDIA_DENIED)


if __name__ == "__main__":
    unittest.main()
