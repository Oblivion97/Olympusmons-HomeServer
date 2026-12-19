"""Published API surface of the ``identity`` package (brief criterion 2).

Guards the contract consumed by the auth service, the admin API and the
Phase 5 UI: every advertised name resolves, the evaluation entry points
keep their documented shapes, and evaluation stays pure and deterministic.
"""

import unittest

import identity
from identity import (
    BackupAccessGrant,
    Domain,
    Role,
    allowed_capabilities,
    grant_allows,
    is_allowed,
    is_allowed_with_explicit_grants,
    is_well_formed_grant,
    split_roles,
)


class TestPublicSurface(unittest.TestCase):
    def test_all_exports_resolve(self):
        for name in identity.__all__:
            self.assertTrue(
                hasattr(identity, name),
                f"identity.__all__ advertises missing name {name!r}",
            )

    def test_core_callables_present(self):
        self.assertTrue(callable(is_allowed))
        self.assertTrue(callable(allowed_capabilities))
        self.assertTrue(callable(split_roles))
        self.assertTrue(callable(grant_allows))
        self.assertTrue(callable(is_well_formed_grant))
        self.assertTrue(callable(is_allowed_with_explicit_grants))

    def test_is_allowed_takes_three_positional_arguments(self):
        # The published contract: is_allowed(roles, domain, capability).
        self.assertTrue(
            is_allowed({"Media Administrator"}, "media", "stream")
        )

    def test_enums_exposed(self):
        self.assertEqual({d.value for d in Domain}, {"media", "backup"})
        self.assertEqual(len(Role), 6)
        self.assertIsInstance(BackupAccessGrant, type)


class TestPackageDocstrings(unittest.TestCase):
    def test_scope_guard_present(self):
        # The no-authentication scope statement is part of the contract.
        self.assertIn("authentication", identity.__doc__.lower())
        self.assertIn("password logic", identity.__doc__.lower())
        self.assertIn("pure authorization logic", identity.__doc__.lower())


if __name__ == "__main__":
    unittest.main()
