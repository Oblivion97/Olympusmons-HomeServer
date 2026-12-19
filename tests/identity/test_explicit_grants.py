"""Explicit auditable backup-access grants (brief criterion 4).

ARCHITECTURE §6: "Administrative access to another user's private backup
data must be explicit, logged and auditable.  Do not treat a generic
administrator role as blanket consent to browse personal files."

These tests pin the grant semantics: match-exactly, revocable, never
role-implied, never applicable to one's own data, never effective outside
the backup domain.
"""

import unittest

from identity import (
    ACCESS_ANOTHER_USERS_FILES,
    BACKUP_CAPABILITIES,
    BackupAccessGrant,
    CROSS_USER_BACKUP_CAPABILITIES,
    DELETE_ANOTHER_USERS_DATA,
    Domain,
    Role,
    grant_allows,
    is_allowed,
    is_allowed_with_explicit_grants,
    is_well_formed_grant,
)

ADMIN, ALICE, BOB = "admin-user", "alice", "bob"


def make_grant(**overrides):
    """A well-formed view grant: BOB may access ALICE's files."""
    fields = dict(
        grant_id="G-0001",
        subject_user=BOB,
        data_owner_user=ALICE,
        capabilities=frozenset({ACCESS_ANOTHER_USERS_FILES}),
        issued_by=ADMIN,
        issued_at="2026-12-20T00:00:00+00:00",
        reason="Owner-approved recovery assistance",
    )
    fields.update(overrides)
    return BackupAccessGrant(**fields)


class TestGrantBasics(unittest.TestCase):
    def test_matching_grant_allows(self):
        grant = make_grant()
        self.assertTrue(
            grant_allows(
                grant,
                subject_user=BOB,
                data_owner_user=ALICE,
                capability=ACCESS_ANOTHER_USERS_FILES,
            )
        )
        self.assertTrue(
            is_allowed_with_explicit_grants(
                [], [grant],
                domain="backup",
                capability=ACCESS_ANOTHER_USERS_FILES,
                subject_user=BOB,
                data_owner_user=ALICE,
            )
        )

    def test_grant_is_not_role_implied(self):
        # The same request without a grant denies even for the Backup
        # Administrator — and for all six roles at once.
        for roles in ([Role.BACKUP_ADMINISTRATOR], list(Role), None):
            self.assertFalse(
                is_allowed_with_explicit_grants(
                    roles, [],
                    domain="backup",
                    capability=ACCESS_ANOTHER_USERS_FILES,
                    subject_user=BOB,
                    data_owner_user=ALICE,
                )
            )

    def test_revoked_grant_allows_nothing(self):
        grant = make_grant(revoked=True)
        self.assertFalse(
            grant_allows(
                grant,
                subject_user=BOB,
                data_owner_user=ALICE,
                capability=ACCESS_ANOTHER_USERS_FILES,
            )
        )

    def test_wrong_subject_denied(self):
        grant = make_grant()
        self.assertFalse(
            grant_allows(
                grant,
                subject_user=ALICE,
                data_owner_user=ALICE,
                capability=ACCESS_ANOTHER_USERS_FILES,
            )
        )
        self.assertFalse(
            grant_allows(
                grant,
                subject_user=ADMIN,
                data_owner_user=ALICE,
                capability=ACCESS_ANOTHER_USERS_FILES,
            )
        )

    def test_wrong_data_owner_denied(self):
        grant = make_grant()
        self.assertFalse(
            grant_allows(
                grant,
                subject_user=BOB,
                data_owner_user=BOB,
                capability=ACCESS_ANOTHER_USERS_FILES,
            )
        )
        self.assertFalse(
            grant_allows(
                grant,
                subject_user=BOB,
                data_owner_user=ADMIN,
                capability=ACCESS_ANOTHER_USERS_FILES,
            )
        )

    def test_grant_scope_does_not_bleed_between_capabilities(self):
        grant = make_grant()  # view-only
        self.assertFalse(
            grant_allows(
                grant,
                subject_user=BOB,
                data_owner_user=ALICE,
                capability=DELETE_ANOTHER_USERS_DATA,
            )
        )
        # The inverse: a delete grant does not confer view either.
        delete_grant = make_grant(
            grant_id="G-0002",
            capabilities=frozenset({DELETE_ANOTHER_USERS_DATA}),
        )
        self.assertFalse(
            grant_allows(
                delete_grant,
                subject_user=BOB,
                data_owner_user=ALICE,
                capability=ACCESS_ANOTHER_USERS_FILES,
            )
        )

    def test_grant_never_applies_to_own_data(self):
        # Cross-user capabilities are about *another* user's data; own-data
        # access is role territory (view_own_files etc.).  A grant with
        # subject == owner is a category error and allows nothing.
        self_grant = make_grant(subject_user=ALICE, data_owner_user=ALICE)
        self.assertFalse(
            grant_allows(
                self_grant,
                subject_user=ALICE,
                data_owner_user=ALICE,
                capability=ACCESS_ANOTHER_USERS_FILES,
            )
        )
        self.assertFalse(
            is_allowed_with_explicit_grants(
                [], [make_grant()],
                domain="backup",
                capability=ACCESS_ANOTHER_USERS_FILES,
                subject_user=ALICE,
                data_owner_user=ALICE,
            )
        )


class TestGrantBoundaries(unittest.TestCase):
    def test_grants_never_reach_the_media_domain(self):
        grant = make_grant(
            capabilities=frozenset({"stream"})  # even a hostile record
        )
        self.assertFalse(
            is_allowed_with_explicit_grants(
                [], [grant],
                domain="media",
                capability="stream",
                subject_user=BOB,
                data_owner_user=ALICE,
            )
        )

    def test_grant_listing_non_cross_user_capability_is_inert(self):
        # A tampered or misconfigured grant may list a role capability; the
        # evaluator must never honor it — only cross-user backup
        # capabilities are grant-gated territory.
        grant = make_grant(
            capabilities=frozenset({"manage_quotas_and_retention"})
        )
        self.assertFalse(
            grant_allows(
                grant,
                subject_user=BOB,
                data_owner_user=ALICE,
                capability="manage_quotas_and_retention",
            )
        )
        self.assertFalse(
            is_allowed_with_explicit_grants(
                [], [grant],
                domain="backup",
                capability="manage_quotas_and_retention",
                subject_user=BOB,
                data_owner_user=ALICE,
            )
        )

    def test_grants_cannot_list_unknown_capabilities(self):
        grant = make_grant(capabilities=frozenset({"teleport"}))
        self.assertFalse(
            grant_allows(
                grant,
                subject_user=BOB,
                data_owner_user=ALICE,
                capability="teleport",
            )
        )

    def test_role_path_still_works_in_combined_evaluator(self):
        # The combined evaluator must not degrade ordinary role decisions.
        self.assertTrue(
            is_allowed_with_explicit_grants(
                [Role.GENERAL_BACKUP_USER], None,
                domain="backup",
                capability="view_own_files",
                subject_user=ALICE,
                data_owner_user=ALICE,
            )
        )
        self.assertTrue(
            is_allowed_with_explicit_grants(
                [Role.MEDIA_ADMINISTRATOR], [],
                domain="media",
                capability="stream",
                subject_user=None,
                data_owner_user=None,
            )
        )

    def test_combined_evaluator_denies_without_required_context(self):
        grant = make_grant()
        for subject, owner in ((None, ALICE), (BOB, None), ("", ALICE)):
            self.assertFalse(
                is_allowed_with_explicit_grants(
                    [], [grant],
                    domain="backup",
                    capability=ACCESS_ANOTHER_USERS_FILES,
                    subject_user=subject,
                    data_owner_user=owner,
                )
            )

    def test_only_a_matching_grant_in_a_set_counts(self):
        grants = [
            make_grant(grant_id="G-OTHER", subject_user=ADMIN),
            make_grant(revoked=True),
            make_grant(grant_id="G-MATCH"),
        ]
        self.assertTrue(
            is_allowed_with_explicit_grants(
                [], grants,
                domain=Domain.BACKUP,
                capability=ACCESS_ANOTHER_USERS_FILES,
                subject_user=BOB,
                data_owner_user=ALICE,
            )
        )

    def test_cross_user_set_exactly_two_capabilities(self):
        self.assertEqual(
            CROSS_USER_BACKUP_CAPABILITIES,
            frozenset({ACCESS_ANOTHER_USERS_FILES, DELETE_ANOTHER_USERS_DATA}),
        )
        for capability in CROSS_USER_BACKUP_CAPABILITIES:
            self.assertIn(capability, BACKUP_CAPABILITIES)
            self.assertNotIn(capability, Role.__members__)


class TestWellFormedGrants(unittest.TestCase):
    def test_well_formed_grant_passes(self):
        self.assertTrue(is_well_formed_grant(make_grant()))

    def test_blank_fields_rejected(self):
        for field in ("grant_id", "subject_user", "data_owner_user",
                      "issued_by", "issued_at", "reason"):
            self.assertFalse(is_well_formed_grant(make_grant(**{field: ""})))

    def test_empty_capabilities_rejected(self):
        self.assertFalse(is_well_formed_grant(make_grant(capabilities=frozenset())))

    def test_role_capability_inside_grant_rejected(self):
        self.assertFalse(
            is_well_formed_grant(
                make_grant(capabilities=frozenset({"view_own_files"}))
            )
        )

    def test_subject_equals_owner_rejected(self):
        self.assertFalse(
            is_well_formed_grant(
                make_grant(subject_user=ALICE, data_owner_user=ALICE)
            )
        )

    def test_revoked_grant_is_well_formed_but_inert(self):
        # L-1 (SPR1-A8-05): revocation is legitimate record state, not
        # malformedness — a revoked grant stays well formed (so the auth
        # service can persist the revocation update) but allows nothing.
        grant = make_grant(revoked=True)
        self.assertTrue(is_well_formed_grant(grant))
        self.assertFalse(
            grant_allows(
                grant,
                subject_user=BOB,
                data_owner_user=ALICE,
                capability=ACCESS_ANOTHER_USERS_FILES,
            )
        )
        self.assertFalse(
            is_allowed_with_explicit_grants(
                [], [grant],
                domain="backup",
                capability=ACCESS_ANOTHER_USERS_FILES,
                subject_user=BOB,
                data_owner_user=ALICE,
            )
        )

    def test_grants_are_immutable(self):
        grant = make_grant()
        with self.assertRaises(Exception):
            grant.revoked = True  # frozen dataclass


class TestGrantIterableTotality(unittest.TestCase):
    """M-1 regression (review SPR1-A8-05): the grants path never raises.

    Type-foreign entries in the ``grants`` iterable (``None``, dict, str,
    int, …) are ignored for evaluation — deny-contributing, exactly like
    unknown role entries.  A non-iterable ``grants`` argument denies.  No
    input shape may raise (brief SPR1-A3-02: evaluation is total).
    """

    def test_mixed_hostile_and_legitimate_entries(self):
        # Pre-fix this raised AttributeError on the first hostile entry
        # (``None.revoked``); post-fix hostile entries are skipped and the
        # legitimate grant still decides the outcome.
        good = make_grant()
        hostile = [
            None,
            {  # e.g. a deserialized JSON row instead of the dataclass
                "subject_user": BOB,
                "data_owner_user": ALICE,
                "capabilities": [ACCESS_ANOTHER_USERS_FILES],
            },
            "G-0001",
            42,
            good,
        ]
        self.assertTrue(
            is_allowed_with_explicit_grants(
                [], hostile,
                domain="backup",
                capability=ACCESS_ANOTHER_USERS_FILES,
                subject_user=BOB,
                data_owner_user=ALICE,
            )
        )

    def test_hostile_only_iterable_denies(self):
        for grants in (
            [None],
            [{"revoked": False}],
            ["G-0001"],
            [42],
            (None, 3.14),
        ):
            self.assertFalse(
                is_allowed_with_explicit_grants(
                    [], grants,
                    domain="backup",
                    capability=ACCESS_ANOTHER_USERS_FILES,
                    subject_user=BOB,
                    data_owner_user=ALICE,
                )
            )

    def test_grant_allows_type_foreign_grant_denies(self):
        for grant in (None, {"subject_user": BOB}, "G-0001", 42):
            self.assertFalse(
                grant_allows(
                    grant,
                    subject_user=BOB,
                    data_owner_user=ALICE,
                    capability=ACCESS_ANOTHER_USERS_FILES,
                )
            )

    def test_non_iterable_grants_argument_denies(self):
        for grants in (42, 3.14, object()):
            self.assertFalse(
                is_allowed_with_explicit_grants(
                    [], grants,
                    domain="backup",
                    capability=ACCESS_ANOTHER_USERS_FILES,
                    subject_user=BOB,
                    data_owner_user=ALICE,
                )
            )

    def test_unhashable_capability_denies_without_raising(self):
        # Same totality class as M-1: an unhashable capability must deny,
        # not raise TypeError on the frozenset membership test.
        good = make_grant()
        for capability in (["access_another_users_files"], {"cap": 1}):
            self.assertFalse(
                grant_allows(
                    good,
                    subject_user=BOB,
                    data_owner_user=ALICE,
                    capability=capability,
                )
            )
            self.assertFalse(
                is_allowed_with_explicit_grants(
                    [], [good],
                    domain="backup",
                    capability=capability,
                    subject_user=BOB,
                    data_owner_user=ALICE,
                )
            )

    def test_is_well_formed_grant_type_foreign_denies(self):
        for grant in (None, {"grant_id": "G-0001"}, "G-0001", 42):
            self.assertFalse(is_well_formed_grant(grant))


if __name__ == "__main__":
    unittest.main()
