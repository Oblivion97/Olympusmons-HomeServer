"""Deny-by-default evaluation semantics of ``identity.is_allowed``.

Covers brief SPR1-A3-01 criteria 2 (pure, deny-by-default, unknown inputs),
5 (domain independence, proven exhaustively over every subset of the six
roles) and the multi-role union rule of ARCHITECTURE §6 ("A single person
may hold multiple roles").
"""

import itertools
import unittest

from identity import (
    ALL_CAPABILITIES,
    BACKUP_CAPABILITIES,
    Domain,
    MEDIA_CAPABILITIES,
    Role,
    allowed_capabilities,
    coerce_domain,
    is_allowed,
    split_roles,
)

ALL_ROLES = frozenset(Role)


class TestDenyByDefault(unittest.TestCase):
    """Unknown roles, domains and capabilities deny — they never raise."""

    def test_no_roles_denies_everything(self):
        for domain in (Domain.MEDIA, Domain.BACKUP):
            for capability in ALL_CAPABILITIES:
                self.assertFalse(is_allowed(None, domain, capability))
                self.assertFalse(is_allowed(frozenset(), domain, capability))

    def test_empty_and_blank_inputs_deny(self):
        self.assertFalse(is_allowed([], "media", "stream"))
        self.assertFalse(is_allowed((), "backup", "view_own_files"))
        self.assertFalse(is_allowed(set(), "media", "stream"))
        self.assertFalse(is_allowed("media_administrator", "media", ""))
        self.assertFalse(is_allowed("media_administrator", "", "stream"))
        self.assertFalse(is_allowed(None, None, None))

    def test_unknown_role_names_deny(self):
        self.assertFalse(is_allowed({"wizard"}, "media", "stream"))
        self.assertFalse(
            is_allowed(["Definitely Not A Role"], "backup", "view_own_files")
        )

    def test_wrong_case_role_names_deny(self):
        # Matching is exact and case-sensitive (documented semantics).
        self.assertFalse(is_allowed("media administrator", "media", "stream"))
        self.assertFalse(is_allowed("Media_Administrator", "media", "stream"))

    def test_unknown_domain_denies(self):
        self.assertFalse(is_allowed("media_administrator", "platform", "stream"))
        self.assertFalse(is_allowed("media_administrator", "host", "stream"))
        self.assertFalse(is_allowed("media_administrator", "Media", "stream"))
        self.assertFalse(is_allowed("media_administrator", "network", "stream"))
        self.assertFalse(
            is_allowed("backup_administrator", "Backup", "view_own_files")
        )

    def test_unknown_capability_denies(self):
        self.assertFalse(is_allowed("media_administrator", "media", "fly"))
        self.assertFalse(is_allowed("media_administrator", "media", "Stream"))
        self.assertFalse(
            is_allowed("backup_administrator", "backup", "view_own_file")
        )

    def test_wrong_types_deny(self):
        self.assertFalse(is_allowed("media_administrator", 1, "stream"))
        self.assertFalse(is_allowed("media_administrator", "media", 7))
        self.assertFalse(is_allowed("media_administrator", "media", None))
        self.assertFalse(is_allowed(42, "media", "stream"))
        self.assertFalse(is_allowed(3.14, "media", "stream"))

    def test_comma_joined_role_string_is_one_unknown_entry(self):
        # L-3 (review SPR1-A8-05): a comma-joined string is ONE role input,
        # not a list of roles — it matches no role and denies.  Callers must
        # pass a list/set/tuple of separate role values.
        joined = "media_administrator, backup_administrator"
        self.assertFalse(is_allowed(joined, "media", "stream"))
        known, unknown = split_roles(joined)
        self.assertEqual(known, frozenset())
        self.assertEqual(unknown, frozenset({joined}))

    def test_unknown_role_never_poisons_known_roles(self):
        # Unknown entries contribute nothing; known ones still evaluate.
        # (Configuration mistakes are surfaced via split_roles, not silence.)
        known, unknown = split_roles(["media_administrator", "wizzard"])
        self.assertEqual(known, frozenset({Role.MEDIA_ADMINISTRATOR}))
        self.assertEqual(unknown, frozenset({"wizzard"}))
        self.assertTrue(
            is_allowed(["media_administrator", "wizzard"], "media", "stream")
        )


class TestRoleAcceptanceForms(unittest.TestCase):
    """Role coercion: enum, id string, verbatim display name, iterables."""

    def test_accepts_role_enum(self):
        self.assertTrue(is_allowed(Role.MEDIA_ADMINISTRATOR, "media", "stream"))

    def test_accepts_role_id_string(self):
        self.assertTrue(
            is_allowed("media_administrator", "media", "submit_movie_series_request")
        )

    def test_accepts_verbatim_display_name(self):
        self.assertTrue(is_allowed("Media Administrator", "media", "stream"))
        # These two roles hold no media capabilities at all (see
        # TestPlatformAdministratorAndReadOnlyOperator).
        self.assertFalse(is_allowed("Platform Administrator", "media", "stream"))
        self.assertFalse(is_allowed("Read-only Operator", "media", "stream"))

    def test_accepts_mixed_iterables_and_duplicates(self):
        roles = [
            Role.GENERAL_MEDIA_USER,
            "media_administrator",
            "General Media User",
            "media_administrator",
        ]
        self.assertTrue(is_allowed(roles, "media", "approve_requests"))
        self.assertTrue(is_allowed(tuple(roles), "media", "approve_requests"))
        self.assertTrue(is_allowed(set(roles), "media", "approve_requests"))

    def test_coerce_domain(self):
        self.assertEqual(coerce_domain("media"), Domain.MEDIA)
        self.assertEqual(coerce_domain("backup"), Domain.BACKUP)
        self.assertEqual(coerce_domain(Domain.MEDIA), Domain.MEDIA)
        self.assertIsNone(coerce_domain("Media"))
        self.assertIsNone(coerce_domain("platform"))
        self.assertIsNone(coerce_domain(None))
        self.assertIsNone(coerce_domain(3))


class TestMultiRoleUnion(unittest.TestCase):
    """§6: a single person may hold multiple roles; capabilities union."""

    def test_media_plus_backup_admin_holds_both_domains(self):
        roles = ["media_administrator", "backup_administrator"]
        self.assertTrue(is_allowed(roles, "media", "change_quality_profiles"))
        self.assertTrue(is_allowed(roles, "backup", "manage_quotas_and_retention"))
        # The union spans domains but never blurs them: media-admin
        # capabilities stay media-only, backup-admin capabilities stay
        # backup-only, and cross-user backup data stays grant-gated.
        self.assertTrue(is_allowed(roles, "media", "manage_media_users"))
        self.assertFalse(is_allowed(roles, "backup", "change_quality_profiles"))
        self.assertFalse(is_allowed(roles, "backup", "delete_another_users_data"))

    def test_general_user_plus_media_admin_union(self):
        roles = ["general_media_user", "media_administrator"]
        self.assertTrue(is_allowed(roles, "media", "view_limited_system_status"))
        self.assertTrue(is_allowed(roles, "media", "view_system_resource_details"))
        self.assertTrue(is_allowed(roles, "media", "approve_requests"))


class TestPlatformAdministratorAndReadOnlyOperator(unittest.TestCase):
    """Brief criterion 5: §6 gives these roles no cells in either table.

    Encoded as deny-by-default in both service domains; the ambiguity is
    flagged in identity/README.md (open questions Q1/Q2), not guessed.
    """

    def test_platform_administrator_denied_every_capability(self):
        for capability in MEDIA_CAPABILITIES:
            self.assertFalse(
                is_allowed(Role.PLATFORM_ADMINISTRATOR, "media", capability)
            )
        for capability in BACKUP_CAPABILITIES:
            self.assertFalse(
                is_allowed(Role.PLATFORM_ADMINISTRATOR, "backup", capability)
            )

    def test_read_only_operator_denied_every_capability(self):
        for capability in MEDIA_CAPABILITIES:
            self.assertFalse(
                is_allowed(Role.READ_ONLY_OPERATOR, "media", capability)
            )
        for capability in BACKUP_CAPABILITIES:
            self.assertFalse(
                is_allowed(Role.READ_ONLY_OPERATOR, "backup", capability)
            )

    def test_platform_admin_does_not_silently_gain_media_admin(self):
        self.assertEqual(
            allowed_capabilities(Role.PLATFORM_ADMINISTRATOR, "media"),
            frozenset(),
        )
        # Holding both roles is the §6-conformant way to combine powers:
        both = ["platform_administrator", "media_administrator"]
        self.assertEqual(
            allowed_capabilities(both, "media"),
            allowed_capabilities("media_administrator", "media"),
        )


class TestDomainIndependence(unittest.TestCase):
    """Brief criterion 5, proven exhaustively over all 64 role subsets.

    Any combination of Media roles grants nothing in Backup and vice versa;
    media and backup capability namespaces are disjoint.
    """

    def test_capability_namespaces_are_disjoint(self):
        self.assertEqual(MEDIA_CAPABILITIES & BACKUP_CAPABILITIES, frozenset())
        self.assertEqual(
            MEDIA_CAPABILITIES | BACKUP_CAPABILITIES, ALL_CAPABILITIES
        )

    def test_non_domain_roles_contribute_nothing_in_that_domain(self):
        media_roles = frozenset(
            {Role.MEDIA_ADMINISTRATOR, Role.GENERAL_MEDIA_USER}
        )
        backup_roles = frozenset(
            {Role.BACKUP_ADMINISTRATOR, Role.GENERAL_BACKUP_USER}
        )
        for size in range(len(ALL_ROLES) + 1):
            for subset in itertools.combinations(list(Role), size):
                subset = frozenset(subset)
                self.assertEqual(
                    allowed_capabilities(subset, "media"),
                    allowed_capabilities(subset & media_roles, "media"),
                    f"media leak in subset {subset}",
                )
                self.assertEqual(
                    allowed_capabilities(subset, "backup"),
                    allowed_capabilities(subset & backup_roles, "backup"),
                    f"backup leak in subset {subset}",
                )

    def test_no_capability_crosses_domains_for_any_subset(self):
        for size in range(len(ALL_ROLES) + 1):
            for subset in itertools.combinations(list(Role), size):
                for capability in MEDIA_CAPABILITIES:
                    self.assertFalse(
                        is_allowed(subset, "backup", capability),
                        f"media capability {capability} leaked into backup "
                        f"for subset {subset}",
                    )
                for capability in BACKUP_CAPABILITIES:
                    self.assertFalse(
                        is_allowed(subset, "media", capability),
                        f"backup capability {capability} leaked into media "
                        f"for subset {subset}",
                    )

    def test_cross_user_capabilities_denied_for_every_subset(self):
        for size in range(len(ALL_ROLES) + 1):
            for subset in itertools.combinations(list(Role), size):
                self.assertFalse(is_allowed(subset, "backup", "access_another_users_files"))
                self.assertFalse(is_allowed(subset, "backup", "delete_another_users_data"))
        self.assertFalse(
            is_allowed(ALL_ROLES, "backup", "access_another_users_files")
        )
        self.assertFalse(
            is_allowed(ALL_ROLES, "backup", "delete_another_users_data")
        )


class TestIntrospectionAndPurity(unittest.TestCase):
    """allowed_capabilities mirrors is_allowed; evaluation is pure."""

    def test_allowed_capabilities_matches_is_allowed(self):
        roles_variants = [
            None,
            frozenset(),
            Role.MEDIA_ADMINISTRATOR,
            ["media_administrator", "backup_administrator"],
            ALL_ROLES,
        ]
        for roles in roles_variants:
            for domain in ("media", "backup"):
                caps = allowed_capabilities(roles, domain)
                for capability in ALL_CAPABILITIES:
                    self.assertEqual(
                        capability in caps,
                        is_allowed(roles, domain, capability),
                    )

    def test_unknown_domain_yields_empty_capability_set(self):
        self.assertEqual(allowed_capabilities(ALL_ROLES, "platform"), frozenset())

    def test_evaluation_is_pure_and_deterministic(self):
        roles = ["media_administrator", "General Media User"]
        inputs = (list(roles), "media", "stream")
        expected = is_allowed(*inputs)
        for _ in range(10):
            self.assertEqual(is_allowed(*inputs), expected)
        # Input collections are not mutated by evaluation.
        self.assertEqual(roles, ["media_administrator", "General Media User"])
        # Enum and string inputs evaluate identically.
        self.assertEqual(
            is_allowed({Role.MEDIA_ADMINISTRATOR}, Domain.MEDIA, "stream"),
            is_allowed({"media_administrator"}, "media", "stream"),
        )


if __name__ == "__main__":
    unittest.main()
