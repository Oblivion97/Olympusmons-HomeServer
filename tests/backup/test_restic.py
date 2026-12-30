"""restic command-builder tests (SPR2-A5-03, ADR-0007 decision 1).

Covers brief deliverable 5 for ``backup/restic.py``:

* builder matrices — policy-derived keep flags, refusal without an approved
  policy, the prune token gate, traversal/layout rejection, password-env
  enforcement, restore-path validation, argv-injection guards;
* zero execution capability — an AST proof over every module in ``backup/``
  (imports allowlisted, no process/eval/exec call surface) plus a text grep;
* zero literal secrets in the module.

Stdlib only; fixtures only; nothing is executed and no restic binary is used.
"""

from __future__ import annotations

import ast
import dataclasses
import re
import unittest
from pathlib import Path

from backup import restic
from backup.policy import PolicyError, PruningNotAllowed, RetentionPolicy
from backup.restic import (
    PASSWORD_ENV_NAMES,
    PrunePlan,
    ResticError,
    ResticRepoSpec,
    authorize_prune,
    build_backup_command,
    build_check_command,
    build_dump_command,
    build_forget_command,
    build_prune_command,
    build_restore_command,
    build_snapshots_command,
    retention_flags,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
BACKUP_DIR = REPO_ROOT / "backup"
RESTIC_PATH = BACKUP_DIR / "restic.py"

ROOT = "/__BACKUP_ROOT__"
PW = "RESTIC_PASSWORD_FILE"
RETENTION_TOKENS = ("--keep-last", "--keep-within", "--prune")


def _policy(keep_last=3, max_age_days=None):
    return RetentionPolicy(
        approved_by="owner",
        approved_at="2026-12-30T00:00:00Z",
        reason="test fixture",
        keep_last_versions=keep_last,
        max_age_days=max_age_days,
    )


def _repo(**kw):
    kw.setdefault("username", "alice")
    kw.setdefault("backup_root", ROOT)
    return ResticRepoSpec(**kw)


def _sftp_repo(**kw):
    kw.setdefault("transport", restic.TRANSPORT_SFTP)
    kw.setdefault("sftp_host", "__PI_HOST__")
    kw.setdefault("chroot_rel_path", "repo")
    return _repo(**kw)


# ---------------------------------------------------------------------------
# ResticRepoSpec — layout invariant
# ---------------------------------------------------------------------------


class RepoSpecTests(unittest.TestCase):
    def test_local_layout(self):
        repo = _repo()
        self.assertEqual(repo.server_path(), f"{ROOT}/restic/alice/repo")
        self.assertEqual(repo.repo_uri(), f"{ROOT}/restic/alice/repo")
        self.assertEqual(repo.scratch_target(), f"{ROOT}/scratch/alice")

    def test_rel_path_and_trailing_slash(self):
        repo = _repo(backup_root="/mnt/backup/", rel_path="docs", chroot_rel_path="docs")
        self.assertEqual(repo.server_path(), "/mnt/backup/restic/alice/docs")

    def test_default_repo_dir_matches_runbook(self):
        # F-5 (SPR2-A8-19): the default spec names the user-owned repo dir
        # restic/<user>/repo, never the root-owned chroot restic/<user>.
        repo = _repo()
        self.assertEqual(repo.rel_path, "repo")
        self.assertEqual(repo.chroot_rel_path, "repo")
        self.assertEqual(_sftp_repo().repo_uri(), "sftp:alice@__PI_HOST__:repo")

    def test_empty_rel_path_refused(self):
        # The chroot itself is never a repository.
        with self.assertRaises(ValueError):
            _repo(rel_path="", chroot_rel_path="")

    def test_rel_path_and_chroot_path_must_name_same_repo(self):
        with self.assertRaises(ResticError):
            _sftp_repo(rel_path="other", chroot_rel_path="repo")
        with self.assertRaises(ResticError):
            _sftp_repo(rel_path="repo", chroot_rel_path="other")
        with self.assertRaises(ResticError):
            _repo(rel_path="repo", chroot_rel_path="other")
        spec = _sftp_repo(rel_path="docs", chroot_rel_path="docs")
        self.assertEqual(spec.server_path(), f"{ROOT}/restic/alice/docs")
        self.assertEqual(spec.repo_uri(), "sftp:alice@__PI_HOST__:docs")

    def test_control_characters_refused_in_repo_paths(self):
        # F-3 (SPR2-A8-19): C0 controls and DEL never reach argv.
        for bad in ("a\nb", "a\x1bb", "a\x7fb", "a\x00b", "a\tb", "a\rb"):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                _repo(rel_path=bad, chroot_rel_path=bad)
            with self.subTest(chroot=bad), self.assertRaises(ValueError):
                _sftp_repo(rel_path=bad, chroot_rel_path=bad)

    def test_module_level_scratch_target(self):
        self.assertEqual(restic.scratch_target(ROOT, "bob"), f"{ROOT}/scratch/bob")

    def test_reserved_and_malformed_usernames_refused(self):
        for name in ("guest", "nobody", "root", "administrator", "", "Alice",
                     "a/b", "../x", "-x", "a b", None):
            with self.subTest(name=name), self.assertRaises(ValueError):
                _repo(username=name)

    def test_rel_path_traversal_refused(self):
        for rel in ("../bob", "a/../../bob", "/abs", "a\\b", "a//b", ".", "a/./b", " ",
                    "a/ /b"):
            with self.subTest(rel=rel), self.assertRaises(ValueError):
                _repo(rel_path=rel)

    def test_rel_path_secret_shape_refused(self):
        with self.assertRaises(ResticError):
            _repo(rel_path="password=hunter2")

    def test_bad_backup_root_refused(self):
        for root in ("", "relative/path", "/a/../b", "/a//b", "/a/./b", None):
            with self.subTest(root=root), self.assertRaises(ValueError):
                _repo(backup_root=root)

    def test_unknown_transport_refused(self):
        with self.assertRaises(ResticError):
            _repo(transport="rest")

    def test_sftp_uri(self):
        self.assertEqual(_sftp_repo().repo_uri(), "sftp:alice@__PI_HOST__:repo")
        self.assertEqual(
            _sftp_repo(ssh_user="alice", sftp_host="pi.lan").repo_uri(),
            "sftp:alice@pi.lan:repo",
        )

    def test_sftp_requires_host_and_chroot_path(self):
        with self.assertRaises(ResticError):
            _sftp_repo(sftp_host="")
        with self.assertRaises(ResticError):
            _sftp_repo(chroot_rel_path="")

    def test_sftp_chroot_path_traversal_refused(self):
        for rel in ("../bob/repo", "/repo", "a\\b", "a//b"):
            with self.subTest(rel=rel), self.assertRaises(ValueError):
                _sftp_repo(chroot_rel_path=rel)

    def test_sftp_host_shape_refused(self):
        for host in ("-oProxyCommand=x", "user@pi", "pi:22", "sftp://pi", "pi lan",
                     "pi/x"):
            with self.subTest(host=host), self.assertRaises(ResticError):
                _sftp_repo(sftp_host=host)

    def test_local_refuses_sftp_fields(self):
        with self.assertRaises(ResticError):
            _repo(sftp_host="pi.lan")

    def test_cross_user_ssh_login_refused(self):
        with self.assertRaises(ResticError):
            _sftp_repo(ssh_user="bob")
        with self.assertRaises(ValueError):
            _sftp_repo(ssh_user="guest")

    def test_spec_is_frozen(self):
        repo = _repo()
        with self.assertRaises(dataclasses.FrozenInstanceError):
            repo.username = "bob"  # type: ignore[misc]

    def test_raw_string_repo_refused_by_every_builder(self):
        raw = f"{ROOT}/restic/alice"
        calls = (
            lambda: build_backup_command(raw, ("/data",), PW),
            lambda: build_check_command(raw, PW),
            lambda: build_restore_command(raw, PW, "latest", "a.txt", f"{ROOT}/scratch/alice"),
            lambda: build_dump_command(raw, PW, "latest", "a.txt"),
            lambda: build_snapshots_command(raw, PW),
            lambda: build_forget_command(raw, PW, _policy()),
            lambda: build_prune_command(raw, PW, authorize_prune(_repo(), _policy(), "owner OK")),
        )
        for call in calls:
            with self.assertRaises(ResticError):
                call()


# ---------------------------------------------------------------------------
# Password env enforcement
# ---------------------------------------------------------------------------


class PasswordEnvTests(unittest.TestCase):
    def test_only_password_file_reference_accepted(self):
        self.assertEqual(PASSWORD_ENV_NAMES, frozenset({"RESTIC_PASSWORD_FILE"}))
        build_snapshots_command(_repo(), PW)  # does not raise

    def test_refusals(self):
        for value in ("RESTIC_PASSWORD", "RESTIC_PASSWORD_COMMAND", "restic_password_file",
                      "/home/alice/.restic-pw", "hunter2", "", None, 42,
                      "RESTIC_REPOSITORY", "MY_PASSWORD_FILE"):
            with self.subTest(value=value), self.assertRaises(ResticError):
                build_snapshots_command(_repo(), value)

    def test_password_env_name_never_in_argv(self):
        argvs = _all_non_prune_argvs() + [
            build_prune_command(_repo(), PW, authorize_prune(_repo(), _policy(), "owner OK"))
        ]
        for argv in argvs:
            for element in argv:
                self.assertNotIn("RESTIC_PASSWORD", element)
                self.assertNotIn("password", element.lower())

    def test_password_refusal_precedes_any_output(self):
        # A bad password_env refuses even when everything else is valid.
        with self.assertRaises(ResticError):
            build_backup_command(_repo(), ("/data",), "RESTIC_PASSWORD")


# ---------------------------------------------------------------------------
# Retention derivation — policy-only
# ---------------------------------------------------------------------------


class RetentionFlagTests(unittest.TestCase):
    def test_policy_derived_matrix(self):
        cases = (
            ((1, None), ("--keep-last", "1")),
            ((3, None), ("--keep-last", "3")),
            ((5, 30), ("--keep-last", "5", "--keep-within", "30d")),
            ((1, 1), ("--keep-last", "1", "--keep-within", "1d")),
        )
        for (keep, age), expected in cases:
            with self.subTest(keep=keep, age=age):
                self.assertEqual(retention_flags(_policy(keep, age)), expected)

    def test_no_policy_refused(self):
        with self.assertRaises(PruningNotAllowed):
            retention_flags(None)

    def test_look_alike_policy_refused(self):
        class FakePolicy:
            keep_last_versions = 1
            max_age_days = None
            approved_by = "x"
            approved_at = "2026-12-30T00:00:00Z"

        for fake in (FakePolicy(), {"keep_last_versions": 1}, 3, "keep-last=3"):
            with self.subTest(fake=fake), self.assertRaises(PruningNotAllowed):
                retention_flags(fake)

    def test_tampered_policy_values_refused(self):
        policy = _policy()
        object.__setattr__(policy, "keep_last_versions", 0)
        with self.assertRaises(ResticError):
            retention_flags(policy)
        policy = _policy(2, 10)
        object.__setattr__(policy, "max_age_days", True)
        with self.assertRaises(ResticError):
            retention_flags(policy)

    def test_unapproved_policy_unconstructible(self):
        # The approval attribution is what makes the object exist at all.
        with self.assertRaises(PolicyError):
            RetentionPolicy(approved_by="", approved_at="2026-12-30T00:00:00Z", reason="r")


class BackupNeverPrunesTests(unittest.TestCase):
    def test_no_keep_flags_without_policy(self):
        argv = build_backup_command(_repo(), ("/data",), PW)
        for token in RETENTION_TOKENS + ("forget",):
            self.assertNotIn(token, argv)

    def test_no_keep_flags_even_with_policy(self):
        without = build_backup_command(_repo(), ("/data",), PW, ("pc",))
        with_policy = build_backup_command(
            _repo(), ("/data",), PW, ("pc",), _policy(5, 30)
        )
        self.assertEqual(without, with_policy)

    def test_look_alike_policy_refused_at_backup(self):
        with self.assertRaises(PruningNotAllowed):
            build_backup_command(_repo(), ("/data",), PW, (), {"keep_last_versions": 1})

    def test_no_non_retention_builder_emits_retention_tokens(self):
        for argv in _all_non_prune_argvs():
            if argv[1] == "forget":
                continue
            for token in RETENTION_TOKENS:
                self.assertNotIn(token, argv, argv)


class ForgetAndPruneTests(unittest.TestCase):
    def test_forget_flags_policy_derived_and_never_prune(self):
        argv = build_forget_command(_repo(), PW, _policy(4, 60), tags=("pc",))
        self.assertEqual(
            argv,
            ("restic", "forget", "--repo", f"{ROOT}/restic/alice/repo",
             "--keep-last", "4", "--keep-within", "60d", "--tag", "pc"),
        )
        self.assertNotIn("--prune", argv)

    def test_forget_without_policy_refused(self):
        for bad in (None, object(), {"keep_last_versions": 2}):
            with self.subTest(bad=bad), self.assertRaises(PruningNotAllowed):
                build_forget_command(_repo(), PW, bad)

    def test_prune_plan_direct_construction_refused(self):
        policy = _policy()
        with self.assertRaises(PruningNotAllowed):
            PrunePlan(
                authorization=object(),
                repo=_repo(),
                retention_policy=policy,
                keep_flags=retention_flags(policy),
                owner_approval="owner OK",
                authorized_by="owner@2026-12-30T00:00:00Z",
            )

    def test_authorize_prune_requires_policy_and_owner_approval(self):
        with self.assertRaises(PruningNotAllowed):
            authorize_prune(_repo(), None, "owner OK")
        for approval in ("", "   ", None):
            with self.subTest(approval=approval), self.assertRaises(PruningNotAllowed):
                authorize_prune(_repo(), _policy(), approval)

    def test_owner_approval_secret_shape_refused(self):
        with self.assertRaises(ResticError):
            authorize_prune(_repo(), _policy(), "approved, password=hunter2")

    def test_prune_argv(self):
        plan = authorize_prune(_repo(), _policy(2), "owner approved 2026-12-30 (R3)")
        self.assertEqual(plan.authorized_by, "owner@2026-12-30T00:00:00Z")
        argv = build_prune_command(_repo(), PW, plan)
        self.assertEqual(
            argv,
            ("restic", "forget", "--repo", f"{ROOT}/restic/alice/repo",
             "--keep-last", "2", "--prune"),
        )

    def test_prune_plan_bound_to_its_repo(self):
        # F-1 (SPR2-A8-19): one owner approval never prunes another repo.
        plan = authorize_prune(_repo(), _policy(3, 30), "owner approved prune of alice")
        self.assertEqual(plan.repo, _repo())
        for other in (_repo(username="bob"), _repo(rel_path="docs", chroot_rel_path="docs"),
                      _repo(backup_root="/mnt/other")):
            with self.subTest(other=other), self.assertRaises(PruningNotAllowed):
                build_prune_command(other, PW, plan)
        build_prune_command(_repo(), PW, plan)  # its own repo still composes

    def test_authorize_prune_requires_repo_spec(self):
        for bad in (None, f"{ROOT}/restic/alice/repo", _policy()):
            with self.subTest(bad=bad), self.assertRaises(PruningNotAllowed):
                authorize_prune(bad, _policy(), "owner OK")

    def test_replace_repo_on_plan_refused(self):
        # F-8 (SPR2-A8-22): the authorization grant pins the approved repo.
        plan = authorize_prune(_repo(), _policy(3, 30), "owner approved prune of alice")
        for other in (_repo(username="bob"), _repo(rel_path="docs", chroot_rel_path="docs")):
            with self.subTest(other=other), self.assertRaises(PruningNotAllowed):
                dataclasses.replace(plan, repo=other)

    def test_replace_policy_with_matching_attribution_refused(self):
        # F-8 (SPR2-A8-22): the grant pins the approved policy object.
        plan = authorize_prune(_repo(), _policy(3, 30), "owner OK")
        other = _policy(1)  # same approver/instant -> same attribution string
        with self.assertRaises(PruningNotAllowed):
            dataclasses.replace(
                plan, retention_policy=other, keep_flags=retention_flags(other)
            )

    def test_owner_approval_control_chars_refused(self):
        # F-9 (SPR2-A8-22): the R3 record carries no C0/DEL characters.
        for approval in ("owner OK\nrm", "owner\x00OK", "owner\x1b[2JOK", "owner\x7fOK",
                         "owner\tOK"):
            with self.subTest(approval=approval), self.assertRaises(ValueError):
                authorize_prune(_repo(), _policy(), approval)

    def test_forged_attribution_refused(self):
        # F-6 (SPR2-A8-19): authorized_by must be the policy's own attribution.
        plan = authorize_prune(_repo(), _policy(), "owner OK")
        with self.assertRaises(PruningNotAllowed):
            dataclasses.replace(plan, authorized_by="nobody")
        other = RetentionPolicy(approved_by="mallory", approved_at="2026-12-30T00:00:00Z",
                                reason="r", keep_last_versions=1)
        with self.assertRaises(PruningNotAllowed):
            dataclasses.replace(plan, retention_policy=other,
                                keep_flags=retention_flags(other))

    def test_prune_requires_plan(self):
        policy = _policy()
        for bad in (None, policy, retention_flags(policy), "plan"):
            with self.subTest(bad=bad), self.assertRaises(PruningNotAllowed):
                build_prune_command(_repo(), PW, bad)

    def test_forged_plan_flags_refused(self):
        plan = authorize_prune(_repo(), _policy(5), "owner OK")
        object.__setattr__(plan, "keep_flags", ("--keep-last", "1"))
        with self.assertRaises(PruningNotAllowed):
            build_prune_command(_repo(), PW, plan)

    def test_plan_policy_tampered_after_authorization_refused(self):
        plan = authorize_prune(_repo(), _policy(5), "owner OK")
        object.__setattr__(plan.retention_policy, "keep_last_versions", 1)
        with self.assertRaises(PruningNotAllowed):
            build_prune_command(_repo(), PW, plan)


# ---------------------------------------------------------------------------
# Backup / check / snapshots argv
# ---------------------------------------------------------------------------


class BackupCommandTests(unittest.TestCase):
    def test_shape(self):
        argv = build_backup_command(
            _sftp_repo(), ("C:\\Users\\alice\\My Documents", "D:\\Photos"), PW,
            ("pc", "daily"), exclude_caches=True, one_file_system=True,
        )
        self.assertEqual(
            argv,
            ("restic", "backup", "--repo", "sftp:alice@__PI_HOST__:repo",
             "--exclude-caches", "--one-file-system", "--tag", "pc", "--tag", "daily",
             "C:\\Users\\alice\\My Documents", "D:\\Photos"),
        )
        self.assertIsInstance(argv, tuple)

    def test_optional_flags_off_by_default(self):
        argv = build_backup_command(_repo(), ["/data"], PW)
        self.assertEqual(argv, ("restic", "backup", "--repo", f"{ROOT}/restic/alice/repo", "/data"))

    def test_source_refusals(self):
        for source in ("/data", None, (), [], ("../etc",), ("C:\\Users\\..\\bob",),
                       ("/a/./b",), ("--files-from=/etc/shadow",), ("-x",), ("",),
                       ("/data\n--prune",), (" /data",), (42,), {"/data"}):
            with self.subTest(source=source), self.assertRaises(ResticError):
                build_backup_command(_repo(), source, PW)

    def test_tag_refusals(self):
        for tags in ("pc", ("-pc",), ("a b",), ("pc", "pc"), ("x" * 65,), ("token:abc",),
                     ("",), (None,), ("a=b",)):
            with self.subTest(tags=tags), self.assertRaises(ResticError):
                build_backup_command(_repo(), ("/data",), PW, tags)

    def test_bool_flags_must_be_bool(self):
        with self.assertRaises(ResticError):
            build_backup_command(_repo(), ("/data",), PW, exclude_caches="yes")


class CheckCommandTests(unittest.TestCase):
    def test_structural_check(self):
        self.assertEqual(
            build_check_command(_repo(rel_path="repo"), PW),
            ("restic", "check", "--repo", f"{ROOT}/restic/alice/repo"),
        )

    def test_read_data_subset_values(self):
        for value in ("1%", "5%", "25%", "1/4", "1/50", "2/8", "3/12"):
            with self.subTest(value=value):
                argv = build_check_command(_repo(), PW, read_data_subset=value)
                self.assertEqual(argv[-1], f"--read-data-subset={value}")

    def test_read_data_subset_refusals(self):
        for value in ("0%", "26%", "50%", "100%", "101%", "all", "100", "0/5", "1/0",
                      "1/1000", "-5%", "5 %", "", "5%;rm", 5,
                      # F-2 (SPR2-A8-19): fractions must stay bounded too
                      "1/1", "2/1", "5/5", "3/4", "1/2", "1/3", "2/7"):
            with self.subTest(value=value), self.assertRaises(ResticError):
                build_check_command(_repo(), PW, read_data_subset=value)


class SnapshotsCommandTests(unittest.TestCase):
    def test_shape_and_tag_named_forget_is_not_a_false_refusal(self):
        argv = build_snapshots_command(_repo(), PW, tags=("forget", "pc"))
        self.assertEqual(
            argv,
            ("restic", "snapshots", "--repo", f"{ROOT}/restic/alice/repo",
             "--tag", "forget", "--tag", "pc"),
        )


# ---------------------------------------------------------------------------
# Restore / dump — single-file, target-path validation
# ---------------------------------------------------------------------------


class RestoreCommandTests(unittest.TestCase):
    SCRATCH = f"{ROOT}/scratch/alice"

    def test_shape(self):
        argv = build_restore_command(
            _repo(rel_path="repo"), PW, "latest", "C/Users/alice/My Docs/a.txt",
            self.SCRATCH + "/2026-12-30/",
        )
        self.assertEqual(
            argv,
            ("restic", "restore", "--repo", f"{ROOT}/restic/alice/repo", "latest",
             "--target", f"{self.SCRATCH}/2026-12-30",
             "--include", "C/Users/alice/My Docs/a.txt"),
        )

    def test_hex_snapshot_ids(self):
        for ref in ("abcd", "0123456789abcdef", "a" * 64):
            with self.subTest(ref=ref):
                argv = build_restore_command(_repo(), PW, ref, "a.txt", self.SCRATCH)
                self.assertEqual(argv[4], ref)

    def test_snapshot_ref_refusals(self):
        for ref in ("abc", "ABCD", "a" * 65, "latest:x", "--prune", "-1", "", None,
                    "lat est", "abcd/../x"):
            with self.subTest(ref=ref), self.assertRaises(ResticError):
                build_restore_command(_repo(), PW, ref, "a.txt", self.SCRATCH)

    def test_target_must_be_owner_scratch(self):
        for target in ("/", "/etc", "/home/alice", f"{ROOT}", f"{ROOT}/restic/alice",
                       f"{ROOT}/restic/alice/x", f"{ROOT}/scratch", f"{ROOT}/scratch/bob",
                       f"{ROOT}/scratch/alicex", f"{ROOT}/users/alice",
                       f"{ROOT}/scratch/alice/../bob", f"{ROOT}/scratch/alice/./x",
                       f"{ROOT}//scratch/alice", "scratch/alice", "C:\\scratch",
                       f"{ROOT}/scratch/alice/a b", "", None,
                       # F-3 (SPR2-A8-19): control characters
                       f"{ROOT}/scratch/alice/a\x1bb", f"{ROOT}/scratch/alice/a\x00b",
                       f"{ROOT}/scratch/alice/a\x7fb", f"{ROOT}/scratch/alice/a\nb"):
            with self.subTest(target=target), self.assertRaises(ResticError):
                build_restore_command(_repo(), PW, "latest", "a.txt", target)

    def test_target_scratch_and_subdir_accepted(self):
        for target in (self.SCRATCH, self.SCRATCH + "/", self.SCRATCH + "/run-1"):
            with self.subTest(target=target):
                argv = build_restore_command(_repo(), PW, "latest", "a.txt", target)
                self.assertTrue(argv[6].startswith(self.SCRATCH))

    def test_file_path_refusals(self):
        for path in ("/etc/passwd", "../x", "a/../../b", "a\\b", "a//b", "*", "docs/*.txt",
                     "a?.txt", "[ab].txt", "-x", "", None, " a.txt", "a\tb",
                     "password=hunter2", "a\x00b", "a\x1bb", "a\x7fb", "a\nb"):
            with self.subTest(path=path), self.assertRaises(ValueError):
                build_restore_command(_repo(), PW, "latest", path, self.SCRATCH)

    def test_no_retention_tokens(self):
        argv = build_restore_command(_repo(), PW, "latest", "a.txt", self.SCRATCH)
        for token in RETENTION_TOKENS + ("forget",):
            self.assertNotIn(token, argv)


class DumpCommandTests(unittest.TestCase):
    def test_shape(self):
        self.assertEqual(
            build_dump_command(_repo(), PW, "abcd1234", "docs/My File.txt"),
            ("restic", "dump", "--repo", f"{ROOT}/restic/alice/repo", "abcd1234",
             "docs/My File.txt"),
        )

    def test_refusals(self):
        for ref, path in (("bad!", "a.txt"), ("latest", "/abs"), ("latest", "../x"),
                          ("latest", "*.txt"), ("latest", "-x"), ("latest", "")):
            with self.subTest(ref=ref, path=path), self.assertRaises(ValueError):
                build_dump_command(_repo(), PW, ref, path)


# ---------------------------------------------------------------------------
# Version pins as data; deployment checks
# ---------------------------------------------------------------------------


class PinsAndChecksTests(unittest.TestCase):
    def test_version_pins_are_data(self):
        self.assertEqual(restic.SERVER_PACKAGE_VERSION, "0.18.0-1")
        self.assertEqual(restic.UPSTREAM_VERSION_WITH_RESTORE_FIXES, "0.20.0")
        self.assertIsInstance(restic.REPOSITORY_FORMAT_VERSION_PIN, int)
        self.assertIn("0.18", restic.CLIENT_PIN_RULE)

    def test_deployment_checks_are_unverified_items(self):
        self.assertGreaterEqual(len(restic.DEPLOYMENT_CHECKS), 12)
        for item in restic.DEPLOYMENT_CHECKS:
            self.assertIn("[U]", item)
        joined = " ".join(restic.DEPLOYMENT_CHECKS)
        for needle in ("0.18", "0.20", "format", "read-data-subset", "chroot", "--prune",
                       # SPR2-A8-19 F-4 / F-1 / F-2
                       "--include", "DIRECTORY", "RetentionPolicy scope", "n/t"):
            self.assertIn(needle, joined)

    def test_subset_ceiling_is_documented_data(self):
        self.assertEqual(restic.READ_DATA_SUBSET_MAX_PERCENT, 25)
        self.assertEqual(restic.DEFAULT_REPO_DIRNAME, "repo")

    def test_all_exports_exist(self):
        for name in restic.__all__:
            self.assertTrue(hasattr(restic, name), name)


# ---------------------------------------------------------------------------
# Zero execution capability (grep/AST proof) and zero literal secrets
# ---------------------------------------------------------------------------

#: Every module in backup/ may import only these (stdlib, pure).
_ALLOWED_IMPORTS = frozenset(
    {"__future__", "re", "dataclasses", "datetime", "typing", "policy"}
)
#: Call/attribute names that would give a module execution capability.
_FORBIDDEN_NAMES = frozenset(
    {"system", "popen", "Popen", "run", "call", "check_call", "check_output",
     "spawnl", "spawnv", "spawnve", "spawnlp", "execv", "execve", "execl", "execlp",
     "execvp", "startfile", "fork", "forkpty", "posix_spawn", "exec", "eval",
     "compile", "__import__", "import_module", "open", "create_subprocess_exec",
     "create_subprocess_shell"}
)
_EXEC_TEXT_RE = re.compile(
    r"\b(?:import\s+(?:subprocess|os|sys|shutil|pty|socket|multiprocessing|asyncio|"
    r"ctypes|importlib|runpy)|from\s+(?:subprocess|os|shutil|pty|socket|"
    r"multiprocessing|asyncio|ctypes|importlib|runpy)\s+import|os\.system|os\.popen|"
    r"subprocess\.|Popen\(|os\.exec|os\.spawn)"
)


class ZeroExecutionTests(unittest.TestCase):
    def _modules(self):
        modules = sorted(BACKUP_DIR.glob("*.py"))
        self.assertIn(RESTIC_PATH, modules)
        return modules

    def test_imports_are_allowlisted(self):
        for path in self._modules():
            tree = ast.parse(path.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    names = [alias.name.split(".")[0] for alias in node.names]
                elif isinstance(node, ast.ImportFrom):
                    names = [(node.module or "").split(".")[0]]
                else:
                    continue
                for name in names:
                    with self.subTest(module=path.name, name=name):
                        self.assertIn(name, _ALLOWED_IMPORTS)

    def test_no_execution_call_surface(self):
        for path in self._modules():
            tree = ast.parse(path.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                if isinstance(node, ast.Call):
                    func = node.func
                    name = (
                        func.id if isinstance(func, ast.Name)
                        else func.attr if isinstance(func, ast.Attribute) else ""
                    )
                    if (isinstance(func, ast.Attribute) and name == "compile"
                            and isinstance(func.value, ast.Name) and func.value.id == "re"):
                        continue  # re.compile builds a regex, it runs nothing
                    with self.subTest(module=path.name, call=name):
                        self.assertNotIn(name, _FORBIDDEN_NAMES)

    def test_text_grep_finds_no_execution_api(self):
        for path in self._modules():
            code_lines = [
                line for line in path.read_text(encoding="utf-8").splitlines()
                if not line.lstrip().startswith("#")
            ]
            hits = [line for line in code_lines if _EXEC_TEXT_RE.search(line)]
            self.assertEqual(hits, [], f"{path.name}: execution API reference")

    def test_restic_module_holds_no_literal_secret(self):
        text = RESTIC_PATH.read_text(encoding="utf-8")
        self.assertNotRegex(text, r"RESTIC_PASSWORD\s*=")
        for match in re.finditer(
            r"(?i)\b(?:password|passphrase|secret|token)\s*[:=]\s*['\"]([^'\"]+)['\"]", text
        ):
            self.fail(f"literal secret-shaped assignment in restic.py: {match.group(0)!r}")


def _all_non_prune_argvs():
    repo = _repo()
    scratch = repo.scratch_target()
    return [
        build_backup_command(repo, ("/data",), PW, ("pc",), _policy(3, 30)),
        build_check_command(repo, PW, read_data_subset="5%"),
        build_restore_command(repo, PW, "latest", "a.txt", scratch),
        build_dump_command(repo, PW, "latest", "a.txt"),
        build_snapshots_command(repo, PW, tags=("pc",)),
        build_forget_command(repo, PW, _policy(3, 30)),
    ]


if __name__ == "__main__":
    unittest.main()
