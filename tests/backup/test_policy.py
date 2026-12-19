"""Unit tests for the pure backup policy model (SPR1-A5-01, ARCHITECTURE §10).

The binding invariant under test: **retention/pruning fails closed** — with no
approved retention policy object, no prune action is representable (brief
SPR1-A5-01 acceptance criterion 3; ARCHITECTURE §10.2; AGENT_SYSTEM §2 rule 3).
The model must also stay pure: no I/O, no clock reads, deterministic outputs.
"""

from __future__ import annotations

import unittest

from backup.policy import (
    BACKUP_USERS_DIRNAME,
    DEVICE_CLASS_PC,
    DEVICE_CLASS_PHONE,
    FOLDER_TYPE_RECEIVE_ONLY,
    FOLDER_TYPE_SEND_ONLY,
    FOLDER_TYPE_SEND_RECEIVE,
    RECOMMENDED_DEVICE_FOLDER_TYPE,
    RESERVED_USERNAMES,
    VERSIONING_NONE,
    VERSIONING_SIMPLE,
    VERSIONING_STAGGERED,
    VERSIONING_TRASHCAN,
    FolderPolicy,
    PolicyError,
    PruneAction,
    PruneCandidate,
    PruningNotAllowed,
    RetentionPolicy,
    UserBackupPolicy,
    VersioningStrategy,
    default_versioning_for,
    plan_pruning,
    user_folder_path,
    user_root,
)

APPROVED_AT = "2026-12-20T00:00:00+00:00"
NOW = "2027-01-19T00:00:00+00:00"  # 30 days after APPROVED_AT


def approved_policy(**overrides) -> RetentionPolicy:
    kwargs = dict(
        approved_by="backup-admin",
        approved_at=APPROVED_AT,
        reason="Approved in the retention review; bounds documented in the ops contract.",
        keep_last_versions=1,
        max_age_days=30,
    )
    kwargs.update(overrides)
    return RetentionPolicy(**kwargs)


def candidate(folder="phone-photos", rel_path="IMG_0001.jpg",
              archived_at="2026-12-21T00:00:00+00:00", size_bytes=1024) -> PruneCandidate:
    return PruneCandidate(
        folder=folder, rel_path=rel_path, archived_at=archived_at, size_bytes=size_bytes
    )


# ---------------------------------------------------------------------------
# The fail-closed gate: no policy ⇒ no prune actions representable
# ---------------------------------------------------------------------------

class FailClosedPruningTests(unittest.TestCase):
    def test_no_policy_object_refuses_to_plan(self):
        with self.assertRaises(PruningNotAllowed):
            plan_pruning(None, (candidate(),), now=NOW)

    def test_no_policy_refuses_even_with_no_candidates(self):
        # The absence of a policy is an error, never a silent empty success.
        with self.assertRaises(PruningNotAllowed):
            plan_pruning(None, (), now=NOW)

    def test_type_foreign_retention_refuses_to_plan(self):
        with self.assertRaises(PruningNotAllowed):
            plan_pruning({"approved_by": "forged"}, (candidate(),), now=NOW)

    def test_prune_action_cannot_be_constructed_directly(self):
        with self.assertRaises(PruningNotAllowed):
            PruneAction(
                authorization=object(),  # forged token
                candidate=candidate(),
                reason="forged",
                authorized_by="forged",
            )

    def test_prune_action_cannot_be_constructed_without_token(self):
        with self.assertRaises(TypeError):
            PruneAction(
                candidate=candidate(), reason="x", authorized_by="y"
            )

    def test_actions_are_only_minted_by_plan_pruning(self):
        # Two versions of one file: the newest is protected (keep_last_
        # versions=1), the older surplus version beyond the age bound is
        # planned — with the policy's audit attribution attached.
        newer = candidate(rel_path="IMG.jpg", archived_at="2026-12-01T00:00:00+00:00")
        older = candidate(rel_path="IMG.jpg", archived_at="2026-01-01T00:00:00+00:00")
        actions = plan_pruning(approved_policy(), (newer, older), now=NOW)
        self.assertEqual(len(actions), 1)
        action = actions[0]
        self.assertEqual(action.candidate, older)
        self.assertIn("max_age_days=30", action.reason)
        self.assertEqual(action.authorized_by, f"backup-admin@{APPROVED_AT}")

    def test_plan_is_deterministic_and_does_not_mutate_input(self):
        candidates = (candidate(), candidate(rel_path="IMG_0002.jpg"))
        first = plan_pruning(approved_policy(max_age_days=1), candidates, now=NOW)
        second = plan_pruning(approved_policy(max_age_days=1), candidates, now=NOW)
        self.assertEqual(first, second)
        self.assertEqual(len(candidates), 2)  # input untouched (purity)


# ---------------------------------------------------------------------------
# Retention policy: approval attribution is mandatory (explicit-auditable)
# ---------------------------------------------------------------------------

class RetentionPolicyTests(unittest.TestCase):
    def test_approved_policy_constructs(self):
        policy = approved_policy()
        self.assertEqual(policy.keep_last_versions, 1)
        self.assertEqual(policy.max_age_days, 30)

    def test_missing_approval_attribution_is_refused(self):
        # A dataclass-level refusal: the policy type cannot even be
        # constructed without every attribution field (TypeError), and a
        # blank field is refused by validation (PolicyError, tested below).
        for missing in ("approved_by", "approved_at", "reason"):
            kwargs = dict(
                approved_by="backup-admin",
                approved_at=APPROVED_AT,
                reason="retention review",
            )
            kwargs.pop(missing)
            with self.assertRaises(TypeError):
                RetentionPolicy(**kwargs)

    def test_blank_approval_fields_are_refused(self):
        for field in ("approved_by", "approved_at", "reason"):
            with self.assertRaises(PolicyError):
                approved_policy(**{field: "   "})

    def test_naive_timestamp_is_refused(self):
        with self.assertRaises(PolicyError):
            approved_policy(approved_at="2026-12-20T00:00:00")  # no offset

    def test_unparseable_timestamp_is_refused(self):
        with self.assertRaises(PolicyError):
            approved_policy(approved_at="not-a-timestamp")

    def test_keep_last_versions_must_be_positive(self):
        for bad in (0, -1, "1", 1.0, True):
            with self.assertRaises(PolicyError):
                approved_policy(keep_last_versions=bad)

    def test_max_age_days_optional_but_positive_when_set(self):
        self.assertIsNone(approved_policy(max_age_days=None).max_age_days)
        for bad in (0, -5, "30"):
            with self.assertRaises(PolicyError):
                approved_policy(max_age_days=bad)


# ---------------------------------------------------------------------------
# Planning semantics: bounds, protection of newest versions, determinism
# ---------------------------------------------------------------------------

class PlanPruningSemanticsTests(unittest.TestCase):
    def test_fresh_versions_are_never_planned(self):
        # Surplus version aged 29 days, max_age_days=30 → below the bound,
        # kept; the newest (28 days) is protected anyway.
        versions = (
            candidate(rel_path="IMG.jpg", archived_at="2026-12-22T00:00:00+00:00"),
            candidate(rel_path="IMG.jpg", archived_at="2026-12-21T00:00:00+00:00"),
        )
        actions = plan_pruning(
            approved_policy(max_age_days=30), versions, now=NOW
        )
        self.assertEqual(actions, ())

    def test_age_bound_is_inclusive_at_max_age(self):
        # Three versions, ages 28/29/30 days, keep_last_versions=1. The
        # 30-day-old surplus version has REACHED max_age_days → prunable;
        # the 29-day-old surplus version stays (only ">= bound" prunes).
        versions = (
            candidate(rel_path="IMG.jpg", archived_at="2026-12-22T00:00:00+00:00"),
            candidate(rel_path="IMG.jpg", archived_at="2026-12-21T00:00:00+00:00"),
            candidate(rel_path="IMG.jpg", archived_at="2026-12-20T00:00:00+00:00"),
        )
        actions = plan_pruning(
            approved_policy(max_age_days=30), versions, now=NOW
        )
        self.assertEqual(
            [action.candidate.archived_at for action in actions],
            ["2026-12-20T00:00:00+00:00"],
        )

    def test_newest_versions_are_structurally_protected(self):
        # Two versions of one file, both older than the age bound;
        # keep_last_versions=2 protects the newest one.
        old = candidate(rel_path="IMG.jpg", archived_at="2026-06-01T00:00:00+00:00")
        older = candidate(rel_path="IMG.jpg", archived_at="2026-05-01T00:00:00+00:00")
        actions = plan_pruning(
            approved_policy(keep_last_versions=2, max_age_days=1), (old, older), now=NOW
        )
        self.assertEqual(actions, ())

    def test_only_surplus_beyond_keep_last_versions_is_prunable(self):
        versions = (
            candidate(rel_path="IMG.jpg", archived_at="2026-06-01T00:00:00+00:00"),
            candidate(rel_path="IMG.jpg", archived_at="2026-05-01T00:00:00+00:00"),
            candidate(rel_path="IMG.jpg", archived_at="2026-04-01T00:00:00+00:00"),
        )
        actions = plan_pruning(
            approved_policy(keep_last_versions=2, max_age_days=1), versions, now=NOW
        )
        self.assertEqual(
            [action.candidate.archived_at for action in actions],
            ["2026-04-01T00:00:00+00:00"],  # only the oldest (surplus) one
        )

    def test_no_age_bound_means_surplus_pruning_by_count_only(self):
        versions = (
            candidate(rel_path="IMG.jpg", archived_at="2026-06-01T00:00:00+00:00"),
            candidate(rel_path="IMG.jpg", archived_at="2026-05-01T00:00:00+00:00"),
        )
        actions = plan_pruning(
            approved_policy(keep_last_versions=1, max_age_days=None), versions, now=NOW
        )
        self.assertEqual(
            [action.candidate.archived_at for action in actions],
            ["2026-05-01T00:00:00+00:00"],
        )
        self.assertIn("no age bound authorized", actions[0].reason)

    def test_groups_are_independent_per_file_and_folder(self):
        # Three (folder, file) groups, two versions each, keep_last_versions=1:
        # the newest per group is protected, the older one per group is
        # planned — group boundaries never leak versions across files.
        candidates = ()
        for folder, rel in (("phone-photos", "IMG.jpg"), ("pc-docs", "IMG.jpg"),
                            ("phone-photos", "other.jpg")):
            candidates += (
                candidate(folder=folder, rel_path=rel,
                          archived_at="2026-01-01T00:00:00+00:00"),  # surplus
                candidate(folder=folder, rel_path=rel,
                          archived_at="2026-06-01T00:00:00+00:00"),  # newest
            )
        actions = plan_pruning(approved_policy(max_age_days=1), candidates, now=NOW)
        self.assertEqual(len(actions), 3)
        self.assertEqual(
            {(action.candidate.folder, action.candidate.rel_path)
             for action in actions},
            {("phone-photos", "IMG.jpg"), ("pc-docs", "IMG.jpg"),
             ("phone-photos", "other.jpg")},
        )
        self.assertTrue(
            all(action.candidate.archived_at == "2026-01-01T00:00:00+00:00"
                for action in actions)
        )

    def test_mixed_timezone_offsets_sort_by_instant(self):
        # Same instant expressed with two offsets; keep_last_versions=1 keeps
        # the newest, prunes the older one regardless of textual form.
        newest = candidate(rel_path="IMG.jpg", archived_at="2026-06-01T12:00:00+02:00")
        older = candidate(rel_path="IMG.jpg", archived_at="2026-06-01T09:00:00+00:00")
        actions = plan_pruning(
            approved_policy(keep_last_versions=1, max_age_days=1),
            (older, newest),  # deliberately unsorted input
            now=NOW,
        )
        self.assertEqual([a.candidate for a in actions], [older])

    def test_future_archived_versions_are_never_planned(self):
        # Two versions stamped in the future relative to "now": the older of
        # them is surplus beyond keep_last_versions, but it has not aged
        # (age clamps at 0) — never planned.
        versions = (
            candidate(rel_path="IMG.jpg", archived_at="2030-01-01T00:00:00+00:00"),
            candidate(rel_path="IMG.jpg", archived_at="2030-06-01T00:00:00+00:00"),
        )
        actions = plan_pruning(
            approved_policy(max_age_days=1), versions, now=NOW
        )
        self.assertEqual(actions, ())

    def test_no_candidates_yields_no_actions_under_an_approved_policy(self):
        self.assertEqual(plan_pruning(approved_policy(), (), now=NOW), ())

    def test_type_foreign_candidates_refuse_to_plan(self):
        with self.assertRaises(PruningNotAllowed):
            plan_pruning(approved_policy(), ({"folder": "x"},), now=NOW)


# ---------------------------------------------------------------------------
# Candidate validation
# ---------------------------------------------------------------------------

class PruneCandidateTests(unittest.TestCase):
    def test_valid_candidate_constructs(self):
        self.assertEqual(candidate().folder, "phone-photos")

    def test_relative_path_safety(self):
        for bad in ("/abs/IMG.jpg", "../IMG.jpg", "a/../../IMG.jpg", "C:\\IMG.jpg", ""):
            with self.assertRaises(PolicyError):
                candidate(rel_path=bad)

    def test_dot_segments_are_refused(self):
        for bad in ("./IMG.jpg", "a/./IMG.jpg", "a/../IMG.jpg"):
            with self.assertRaises(PolicyError):
                candidate(rel_path=bad)

    def test_archived_at_must_be_aware_iso(self):
        with self.assertRaises(PolicyError):
            candidate(archived_at="2026-12-21T00:00:00")
        with self.assertRaises(PolicyError):
            candidate(archived_at="yesterday")

    def test_size_must_be_non_negative_int(self):
        for bad in (-1, "1024", True):
            with self.assertRaises(PolicyError):
                candidate(size_bytes=bad)


# ---------------------------------------------------------------------------
# Versioning strategy: fail-closed defaults keep everything forever
# ---------------------------------------------------------------------------

class VersioningStrategyTests(unittest.TestCase):
    def test_fail_closed_defaults_keep_everything_forever(self):
        for strategy in (
            default_versioning_for(DEVICE_CLASS_PHONE),
            default_versioning_for(DEVICE_CLASS_PC),
        ):
            self.assertTrue(strategy.keeps_everything_forever)

    def test_phone_case_is_trashcan_with_zero_expiry(self):
        strategy = default_versioning_for(DEVICE_CLASS_PHONE)
        self.assertEqual(strategy.versioning_type, VERSIONING_TRASHCAN)
        self.assertEqual(strategy.cleanout_days, 0)  # 0 = keep forever (docs)
        self.assertEqual(strategy.cleanup_interval_s, 0)  # no sweep runs

    def test_pc_case_is_staggered_with_zero_expiry(self):
        strategy = default_versioning_for(DEVICE_CLASS_PC)
        self.assertEqual(strategy.versioning_type, VERSIONING_STAGGERED)
        self.assertEqual(strategy.max_age_days, 0)  # 0 = keep forever (docs)

    def test_unknown_device_class_refuses(self):
        with self.assertRaises(PolicyError):
            default_versioning_for("tablet")

    def test_unknown_versioning_type_refuses(self):
        with self.assertRaises(PolicyError):
            VersioningStrategy(versioning_type="trash_can")  # not a Syncthing type

    def test_simple_keep_versions_is_optional_unlimited(self):
        strategy = VersioningStrategy(versioning_type=VERSIONING_SIMPLE)
        self.assertIsNone(strategy.keep_versions)
        self.assertTrue(strategy.keeps_everything_forever)

    def test_params_belong_to_their_strategy(self):
        with self.assertRaises(PolicyError):
            VersioningStrategy(versioning_type=VERSIONING_STAGGERED, cleanout_days=5)
        with self.assertRaises(PolicyError):
            VersioningStrategy(versioning_type=VERSIONING_TRASHCAN, max_age_days=5)
        with self.assertRaises(PolicyError):
            VersioningStrategy(versioning_type=VERSIONING_STAGGERED, keep_versions=3)
        with self.assertRaises(PolicyError):
            VersioningStrategy(versioning_type=VERSIONING_SIMPLE, external_command="x")
        with self.assertRaises(PolicyError):
            VersioningStrategy(versioning_type="external")

    def test_external_may_delete_is_not_keeps_forever(self):
        strategy = VersioningStrategy(
            versioning_type="external", external_command="/usr/local/bin/archive.sh"
        )
        self.assertFalse(strategy.keeps_everything_forever)

    def test_no_versioning_is_not_keeps_forever(self):
        self.assertFalse(
            VersioningStrategy(versioning_type=VERSIONING_NONE).keeps_everything_forever
        )

    def test_non_negative_int_validation(self):
        with self.assertRaises(PolicyError):
            VersioningStrategy(versioning_type=VERSIONING_TRASHCAN, cleanout_days=-1)
        with self.assertRaises(PolicyError):
            VersioningStrategy(versioning_type=VERSIONING_TRASHCAN, cleanup_interval_s=-1)
        with self.assertRaises(PolicyError):
            VersioningStrategy(versioning_type=VERSIONING_SIMPLE, keep_versions=0)


# ---------------------------------------------------------------------------
# Folder policy: deletion protection encoded (§10.2)
# ---------------------------------------------------------------------------

class FolderPolicyTests(unittest.TestCase):
    def test_default_server_folder_type_is_receive_only(self):
        folder = FolderPolicy(
            name="phone-photos", device_class=DEVICE_CLASS_PHONE, rel_path="phone-photos"
        )
        self.assertEqual(folder.server_folder_type, FOLDER_TYPE_RECEIVE_ONLY)
        self.assertEqual(
            folder.versioning.versioning_type, VERSIONING_TRASHCAN
        )

    def test_receive_only_without_versioning_is_refused(self):
        # Without versioning, a device-side deletion would destroy the only
        # protected copy — not representable (§10.2).
        with self.assertRaises(PolicyError):
            FolderPolicy(
                name="phone-photos", device_class=DEVICE_CLASS_PHONE,
                rel_path="phone-photos",
                versioning=VersioningStrategy(versioning_type=VERSIONING_NONE),
            )

    def test_receive_only_with_keep_forever_versioning_is_safe(self):
        folder = FolderPolicy(
            name="phone-photos", device_class=DEVICE_CLASS_PHONE,
            rel_path="phone-photos",
            versioning=default_versioning_for(DEVICE_CLASS_PHONE),
        )
        self.assertTrue(folder.versioning.keeps_everything_forever)

    def test_bidirectional_deletion_requires_explicit_opt_in_shape(self):
        # Opt-in is only representable with send-receive + a versioning
        # strategy that keeps deletions recoverable.
        with self.assertRaises(PolicyError):
            FolderPolicy(
                name="pc-docs", device_class=DEVICE_CLASS_PC, rel_path="pc-docs",
                server_folder_type=FOLDER_TYPE_RECEIVE_ONLY,
                bidirectional_deletion_opt_in=True,
            )
        with self.assertRaises(PolicyError):
            FolderPolicy(
                name="pc-docs", device_class=DEVICE_CLASS_PC, rel_path="pc-docs",
                server_folder_type=FOLDER_TYPE_SEND_RECEIVE,
                versioning=VersioningStrategy(versioning_type=VERSIONING_NONE),
                bidirectional_deletion_opt_in=True,
            )
        folder = FolderPolicy(
            name="pc-docs", device_class=DEVICE_CLASS_PC, rel_path="pc-docs",
            server_folder_type=FOLDER_TYPE_SEND_RECEIVE,
            versioning=default_versioning_for(DEVICE_CLASS_PC),
            bidirectional_deletion_opt_in=True,
        )
        self.assertEqual(folder.server_folder_type, FOLDER_TYPE_SEND_RECEIVE)

    def test_recommended_device_folder_type(self):
        self.assertEqual(
            FolderPolicy(name="p", device_class=DEVICE_CLASS_PHONE, rel_path="p")
            .recommended_device_folder_type,
            FOLDER_TYPE_SEND_ONLY,
        )
        self.assertEqual(
            FolderPolicy(name="d", device_class=DEVICE_CLASS_PC, rel_path="d")
            .recommended_device_folder_type,
            FOLDER_TYPE_SEND_RECEIVE,
        )
        self.assertEqual(
            RECOMMENDED_DEVICE_FOLDER_TYPE[DEVICE_CLASS_PHONE], FOLDER_TYPE_SEND_ONLY
        )

    def test_unknown_folder_type_or_device_class_refuses(self):
        with self.assertRaises(PolicyError):
            FolderPolicy(name="x", device_class=DEVICE_CLASS_PC, rel_path="x",
                         server_folder_type="read_only")
        with self.assertRaises(PolicyError):
            FolderPolicy(name="x", device_class="tablet", rel_path="x")

    def test_rel_path_safety(self):
        for bad in ("/phone", "../phone", "phone/../photos", "phone\\photos", ""):
            with self.assertRaises(PolicyError):
                FolderPolicy(name="x", device_class=DEVICE_CLASS_PC, rel_path=bad)


# ---------------------------------------------------------------------------
# User policy: quotas and usernames (fail closed by absence)
# ---------------------------------------------------------------------------

class UserBackupPolicyTests(unittest.TestCase):
    def test_quota_is_required_positive(self):
        for bad in (0, -1, None, "100", 1.5, True):
            with self.assertRaises(PolicyError):
                UserBackupPolicy(username="alice", quota_bytes=bad)

    def test_policy_holds_folders(self):
        folder = FolderPolicy(name="phone-photos", device_class=DEVICE_CLASS_PHONE,
                              rel_path="phone-photos")
        policy = UserBackupPolicy(username="alice", quota_bytes=10_000_000_000,
                                  folders=(folder,))
        self.assertEqual(policy.folders, (folder,))

    def test_duplicate_folder_names_refuse(self):
        folder = FolderPolicy(name="dup", device_class=DEVICE_CLASS_PC, rel_path="a")
        other = FolderPolicy(name="dup", device_class=DEVICE_CLASS_PC, rel_path="b")
        with self.assertRaises(PolicyError):
            UserBackupPolicy(username="alice", quota_bytes=1, folders=(folder, other))

    def test_reserved_usernames_refuse(self):
        self.assertIn("guest", RESERVED_USERNAMES)
        for name in ("guest", "root", "nobody", "administrator"):
            with self.assertRaises(PolicyError):
                UserBackupPolicy(username=name, quota_bytes=1)

    def test_username_shape_refuses_traversal_and_fancy_names(self):
        for bad in ("", "../alice", "Alice", "ali ce", "alice;rm", "a" * 33, "alice/x"):
            with self.assertRaises(PolicyError):
                UserBackupPolicy(username=bad, quota_bytes=1)

    def test_paths_follow_the_shared_layout(self):
        policy = UserBackupPolicy(username="alice", quota_bytes=1)
        self.assertEqual(policy.root("/srv/backup"), "/srv/backup/users/alice")

    def test_folder_path_resolves_rel_path(self):
        folder = FolderPolicy(name="phone-photos", device_class=DEVICE_CLASS_PHONE,
                              rel_path="phone-photos")
        policy = UserBackupPolicy(username="alice", quota_bytes=1, folders=(folder,))
        self.assertEqual(
            policy.folder_path("/srv/backup", "phone-photos"),
            "/srv/backup/users/alice/phone-photos",
        )
        with self.assertRaises(PolicyError):
            policy.folder_path("/srv/backup", "nope")


class LayoutContractTests(unittest.TestCase):
    def test_users_dirname_constant(self):
        self.assertEqual(BACKUP_USERS_DIRNAME, "users")

    def test_user_root_layout(self):
        self.assertEqual(user_root("/srv/backup", "alice"), "/srv/backup/users/alice")

    def test_user_root_refuses_traversal(self):
        with self.assertRaises(PolicyError):
            user_root("/srv/backup", "../../etc")
        with self.assertRaises(PolicyError):
            user_root("../escape", "alice")
        with self.assertRaises(PolicyError):
            user_root("srv/backup", "alice")  # must be absolute POSIX

    def test_user_folder_path_layout(self):
        self.assertEqual(
            user_folder_path("/srv/backup", "bob", "pc-docs"),
            "/srv/backup/users/bob/pc-docs",
        )

    def test_trailing_slash_in_root_is_normalized(self):
        self.assertEqual(user_root("/srv/backup/", "alice"), "/srv/backup/users/alice")


class UserFolderPathGuardRegressionTests(unittest.TestCase):
    """SPR1-A8-09 finding L2 (defense-in-depth): the EXPORTED helper
    ``user_folder_path()`` must apply the same rel_path traversal guards as
    ``FolderPolicy`` — no caller may bypass validation via the helper.

    Rejected shapes: absolute paths, backslashes, ``..``/``.`` segments,
    empty and blank components. Legitimate nested/spaced names keep working.
    """

    REJECTED_SHAPES = (
        "/abs/photos",        # absolute path
        "../bob",             # first-segment traversal (escapes the user area)
        "photos/../../bob",   # embedded traversal (escapes two levels)
        "a/../b",             # dot-dot inside the tree
        "./photos",           # dot segment
        "photos//x",          # empty component (double slash)
        "photos/   /x",       # blank (whitespace-only) component
        "photos\\win",        # backslash (Windows-shaped escape)
        "   ",                # blank-only rel_path
    )

    def test_rejected_shapes_raise_policy_error(self):
        for bad in self.REJECTED_SHAPES:
            with self.assertRaises(PolicyError, msg=f"rel_path {bad!r} must be refused"):
                user_folder_path("/srv/backup", "alice", bad)

    def test_each_rejected_shape_is_refused_individually(self):
        # One assertion per shape so a red run names the exact offender.
        cases = {
            "absolute": "/abs/photos",
            "first_segment_traversal": "../bob",
            "embedded_traversal": "photos/../../bob",
            "dot_dot_segment": "a/../b",
            "dot_segment": "./photos",
            "empty_component": "photos//x",
            "blank_component": "photos/   /x",
            "backslash": "photos\\win",
            "blank_only": "   ",
        }
        for shape, bad in cases.items():
            with self.subTest(shape=shape):
                with self.assertRaises(PolicyError):
                    user_folder_path("/srv/backup", "alice", bad)

    def test_legitimate_paths_still_resolve(self):
        self.assertEqual(
            user_folder_path("/srv/backup", "alice", "phone-photos"),
            "/srv/backup/users/alice/phone-photos",
        )
        self.assertEqual(
            user_folder_path("/srv/backup", "bob", "docs/2026"),
            "/srv/backup/users/bob/docs/2026",
        )
        self.assertEqual(
            user_folder_path("/srv/backup", "carol", "my photos"),
            "/srv/backup/users/carol/my photos",
        )

    def test_non_string_rel_path_still_refused(self):
        for bad in (None, 123, b"photos"):
            with self.assertRaises(PolicyError):
                user_folder_path("/srv/backup", "alice", bad)

    def test_trailing_slash_component_is_refused(self):
        # "photos/" splits into a trailing empty component.
        with self.assertRaises(PolicyError):
            user_folder_path("/srv/backup", "alice", "photos/")


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
