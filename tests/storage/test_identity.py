"""Unit tests for stable volume identity (SPR1-A2-01 criterion 1).

Invariants under test:
* stable key = filesystem UUID primary, then partition UUID, then serial/WWN;
* ``/dev/sdX`` names are never part of identity (the dataclass has no field
  for them beyond the explicitly non-identity ``device_hint``);
* the same hardware yields the same key regardless of device renaming,
  case, separators or ``0x``/``uuid=`` prefixes;
* identity-less volumes yield ``None`` (classification ``unknown``).
"""

from __future__ import annotations

import unittest

from storage.identity import VolumeIdentity, normalize_token


class NormalizeTokenTests(unittest.TestCase):
    def test_uuid_case_and_whitespace_normalized(self):
        self.assertEqual(
            normalize_token("ABCD-1234-ef56"),
            normalize_token("  abcd-1234-EF56  "),
        )

    def test_separators_and_prefixes_dropped(self):
        self.assertEqual(normalize_token("uuid=0123-AB"), "0123ab")
        self.assertEqual(normalize_token("partuuid=AB-CD-04"), "abcd04")
        self.assertEqual(normalize_token("0x50014EE2B0A"), "50014ee2b0a")

    def test_empty_and_none(self):
        self.assertIsNone(normalize_token(None))
        self.assertIsNone(normalize_token(""))
        self.assertIsNone(normalize_token("   "))

    def test_wwn_prefix_forms_normalize_to_one_token(self):
        """F7: 0x-prefixed, bare-hex, and wwn=0x-prefixed forms of the same
        WWN must collapse to ONE canonical token (prefix stripping is
        iterative, not first-match-only)."""
        self.assertEqual(
            normalize_token("0x50014ee2b0a1c2d3"),
            normalize_token("wwn=0x50014ee2b0a1c2d3"),
        )
        self.assertEqual(normalize_token("wwn=0x50014ee2b0a1c2d3"), "50014ee2b0a1c2d3")

    def test_wwn_prefix_forms_yield_one_stable_key(self):
        """F7: same hardware, two presentation forms → one stable key."""
        bare = VolumeIdentity(wwn="0x50014ee2b0a1c2d3")
        prefixed = VolumeIdentity(wwn="wwn=0x50014ee2b0a1c2d3")
        self.assertEqual(bare.stable_key, prefixed.stable_key)
        self.assertTrue(bare.describes_same_volume(prefixed))

    def test_repeated_prefix_chains_normalize(self):
        """F7: pathological repeated prefixes still collapse to the token."""
        self.assertEqual(normalize_token("uuid=uuid=ABCD"), normalize_token("ABCD"))
        self.assertEqual(normalize_token("partuuid=partuuid=1111"), "1111")


class StableKeyTests(unittest.TestCase):
    def test_fs_uuid_is_primary(self):
        ident = VolumeIdentity(
            fs_uuid="AAAA-BBBB",
            partition_uuid="1111-2222",
            serial="SER1",
            wwn="0x5000",
        )
        self.assertEqual(ident.stable_key, "fs:" + normalize_token("AAAA-BBBB"))

    def test_partition_uuid_is_second_priority(self):
        ident = VolumeIdentity(partition_uuid="1111-2222", serial="SER1", wwn="0x5000")
        self.assertEqual(ident.stable_key, "part:" + normalize_token("1111-2222"))

    def test_serial_before_wwn(self):
        ident = VolumeIdentity(serial="WD-WCC4N", wwn="0x50014ee")
        self.assertEqual(ident.stable_key, "hw:" + normalize_token("WD-WCC4N"))

    def test_wwn_when_no_serial(self):
        ident = VolumeIdentity(wwn="0x50014ee2b0a")
        self.assertEqual(ident.stable_key, "hw:" + normalize_token("0x50014ee2b0a"))

    def test_no_stable_identifier_gives_none(self):
        ident = VolumeIdentity(fstype="ext4", label="media", device_hint="/dev/sda1")
        self.assertIsNone(ident.stable_key)
        self.assertFalse(ident.has_stable_key)

    def test_device_name_never_in_key(self):
        """sda → sdb remap keeps the key identical (never /dev/sdX)."""
        on_sda = VolumeIdentity(
            fs_uuid="f0f3b5f2-1111-4000-8000-0f9e6f9c0d1e",
            device_hint="/dev/sda1",
        )
        on_sdb = VolumeIdentity(
            fs_uuid="F0F3B5F2-1111-4000-8000-0F9E6F9C0D1E",
            device_hint="/dev/sdb1",
        )
        self.assertEqual(on_sda.stable_key, on_sdb.stable_key)
        self.assertTrue(on_sda.describes_same_volume(on_sdb))

    def test_different_uuids_never_match(self):
        a = VolumeIdentity(fs_uuid="aaaa-bbbb")
        b = VolumeIdentity(fs_uuid="cccc-dddd")
        self.assertFalse(a.describes_same_volume(b))

    def test_unknown_identity_never_matches_anything(self):
        unknown = VolumeIdentity(fstype="ext4")
        known = VolumeIdentity(fs_uuid="aaaa-bbbb")
        self.assertFalse(unknown.describes_same_volume(known))
        self.assertFalse(known.describes_same_volume(unknown))


class DescriptiveFieldsExcludedFromKeyTests(unittest.TestCase):
    def test_fstype_label_hint_do_not_change_key(self):
        base = VolumeIdentity(fs_uuid="aaaa-bbbb")
        decorated = VolumeIdentity(
            fs_uuid="AAAA-BBBB",
            fstype="ext4",
            label="photos",
            device_hint="/dev/sdb1",
        )
        self.assertEqual(base.stable_key, decorated.stable_key)
        self.assertEqual(decorated.fstype, "ext4")
        self.assertEqual(decorated.label, "photos")

    def test_key_fields_exclude_device_hint(self):
        ident = VolumeIdentity(
            fs_uuid="aaaa-bbbb",
            partition_uuid="1111-2222",
            serial="SER",
            wwn="0x5",
            device_hint="/dev/sda1",
        )
        fields = ident.key_fields()
        self.assertNotIn("device_hint", fields)
        self.assertNotIn("fstype", fields)
        self.assertNotIn("label", fields)
        self.assertEqual(
            set(fields),
            {"fs_uuid", "partition_uuid", "serial", "wwn"},
        )

    def test_device_hint_is_documented_nonidentity(self):
        """device_hint metadata marks it as runtime-only."""
        hint_field = VolumeIdentity.__dataclass_fields__["device_hint"]
        self.assertIn("never", str(hint_field.metadata.get("doc", "")).lower())


class MatchesObservationTests(unittest.TestCase):
    def test_matching_fs_uuid(self):
        expected = VolumeIdentity(fs_uuid="AAAA-BBBB")
        self.assertTrue(
            expected.matches_observation(observed_fs_uuid="aaaa-bbbb")
        )

    def test_mismatched_fs_uuid_fails_even_if_partition_matches(self):
        """A recreated filesystem on the same partition is a different volume."""
        expected = VolumeIdentity(fs_uuid="AAAA-BBBB", partition_uuid="1111-2222")
        self.assertFalse(
            expected.matches_observation(
                observed_fs_uuid="cccc-dddd", observed_partuuid="1111-2222"
            )
        )

    def test_unknown_observed_identity_fails(self):
        expected = VolumeIdentity(fs_uuid="AAAA-BBBB")
        self.assertFalse(expected.matches_observation(observed_fs_uuid=None))

    def test_partition_uuid_fallback_when_expected_has_no_fs_uuid(self):
        expected = VolumeIdentity(partition_uuid="1111-2222")
        self.assertTrue(
            expected.matches_observation(
                observed_fs_uuid=None, observed_partuuid="1111-2222"
            )
        )

    def test_partition_uuid_fallback_refuses_wrong_partition(self):
        expected = VolumeIdentity(partition_uuid="1111-2222")
        self.assertFalse(
            expected.matches_observation(
                observed_fs_uuid=None, observed_partuuid="9999-8888"
            )
        )

    def test_expected_without_any_uuid_cannot_be_verified(self):
        expected = VolumeIdentity(serial="SER1")
        self.assertFalse(
            expected.matches_observation(observed_fs_uuid="aaaa-bbbb")
        )


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
