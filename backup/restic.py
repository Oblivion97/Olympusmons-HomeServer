"""Pure restic command-BUILDER model for PC backup (SPR2-A5-03, ADR-0007).

Owner: A5 Backup & Recovery Engineer. Binding decision:
``docs/adr/ADR-0007-owner-decisions-restic-ups-license.md`` decision 1 —
restic selected; per-user repositories under ``BACKUP_ROOT/restic/<user>``
reached over SFTP (host sshd ``internal-sftp``, Chroot per user, R2
deployment); integrity schedule ``check --read-data-subset`` weekly +
MONTHLY single-file restore test; **"Retention stays fail-closed"**: keep-*
flags derive ONLY from an approved ``backup.policy.RetentionPolicy``, prune
composition requires the existing token pattern, ``plan_pruning`` remains the
only prune path, nothing auto-prunes.

Restic facts are **re-cited** from ``docs/research/decision-briefs.md`` §2/§4
(not re-researched here); every ``[U]`` there is inherited honestly and
re-listed in :data:`DEPLOYMENT_CHECKS`. Architecture references: §10.1
(features, incl. "Integrity checks and restore tests"), §10.2 (backup safety:
versioned PC backup, "SMB is a transport", "do not automatically prune the
only copy"), §10.3 (3-2-1), §17 ("a restore test is performed and recorded"),
§18 (risks and mitigations); DEVELOPMENT_PLAN §18 (weekly "Perform
scheduled integrity checks" / monthly "Verify a sample restore" operational
checklists) and §11 Phase 8
("Configure PC backup and version history", "Add integrity verification").

**THIS MODULE RUNS NOTHING.** Like :mod:`backup.policy` and
:mod:`backup.recovery` it is a pure model: no I/O, no clock reads, no
network, no persistence, and **no process spawning of any kind** — the
command BUILDER returns validated argv LISTS only, and no restic binary is
used on the dev host (brief SPR2-A5-03 §3; AGENT_SYSTEM §2 rule 4). That
property is grep-proven across the whole ``backup/`` package by
``tests/backup/test_restic.py``. The future host service (this task's
published contract) is the only consumer that may compose and run the lists,
and only after the R2 enablement steps in ``backup/runbooks/pc-backup.md``.

Fail-closed invariants encoded here
-----------------------------------
1. **Repository addressing is layout-bound.** :class:`ResticRepoSpec` places
   every repo at ``<BACKUP_ROOT>/restic/<username>`` (ADR-0007 decision 1).
   The username goes through ``policy._validate_username`` (reserved names
   such as ``guest`` are impossible — §6/§14, no exceptions); every relative
   segment goes through the shared ``policy._validate_rel_path`` traversal
   guards (no absolute paths, no backslashes, no empty/``.``/``..``
   segments). A raw path/URL string is refused wherever a repo is expected.
2. **The password is an env-reference NAME, never a value.**
   :data:`PASSWORD_ENV_NAMES` = ``RESTIC_PASSWORD_FILE`` only.
   ``RESTIC_PASSWORD`` is REFUSED: that variable's content *is* a literal
   passphrase, and routing literal secrets is forbidden here (§14, §15;
   backup/README.md §10). ``RESTIC_PASSWORD_COMMAND`` is REFUSED too: it
   would make restic spawn a caller-chosen program, an execution surface
   this contract does not publish (fail closed; brief §3 names the file
   reference). No builder puts the
   name's VALUE, or the name itself, into argv — restic reads the reference
   from its own environment — so no argv element of any builder can carry a
   secret.
3. **Retention flags are policy-derived, or absent.** No builder emits any
   ``--keep-*`` token except the forget/prune path, which accepts only an
   approved :class:`backup.policy.RetentionPolicy` (the same identity-pointer
   rule ``recovery.BackupSchedule.retention`` applies — ``isinstance`` on the
   approval-attributed class, so "an approved policy" and "a policy" are one
   and the same thing). ``None`` raises
   :class:`backup.policy.PruningNotAllowed`: the answer to a retention
   request without a policy is an EXCEPTION, never an empty success.
   backup / check / restore / snapshots argv can contain no prune or keep
   token at all — "never prune by accident" (brief §3).
4. **``--prune`` is token-gated.** Mirroring ``policy.PruneAction`` /
   ``policy._PRUNE_AUTHORIZATION_TOKEN``: the ``PrunePlan`` datum that the
   prune builder requires is constructible ONLY by :func:`authorize_prune`,
   the module-private token's sole holder, which stores a private grant
   pinning the approved repo and policy object, and only after it has verified an
   approved policy AND a non-empty ``owner_approval`` attribution (the R3
   record AGENT_SYSTEM §2 rule 3 demands at execution time — this module
   still runs nothing, and ``plan_pruning`` remains the only prune *path*).
5. **argv values are injection-checked.** Every caller-supplied string
   landing in argv must be a non-empty str, must not start with ``-`` (option
   injection) and must carry no control characters; snapshot refs, tags and
   subset values each get their own explicit charset.
6. **Version/format pins are DATA, never assumptions.** trixie ships restic
   ``0.18.0-1`` [D] while upstream ``0.20.0`` (2026-11-19) [D] carries the
   restore-path security fixes (symlink write-through #22180); repo-format
   v1/v2 behaviour across 0.18 ↔ 0.20 clients is **[U]**
   (decision-briefs.md §6 item 2). The pins live as constants
   (:data:`SERVER_PACKAGE_VERSION`,
   :data:`UPSTREAM_VERSION_WITH_RESTORE_FIXES`,
   :data:`REPOSITORY_FORMAT_VERSION_PIN`, :data:`CLIENT_PIN_RULE`) and every
   unresolved behaviour question is routed to :data:`DEPLOYMENT_CHECKS` — an
   enumerable Pi-time checklist (runbook §5), not a silent assumption.

Design notes
------------
* **Layout divergence, recorded:** ``decision-briefs.md`` §4.1 suggested
  ``BACKUP_ROOT/users/<user>/pc-backup/repo/``; ADR-0007 decision 1 (owner-
  accepted, binding) says ``BACKUP_ROOT/restic/<user>``. The ADR wins — and
  keeping the restic subtree OUTSIDE ``users/`` also satisfies the brief's own
  requirement that restic and Syncthing "use separate subdirectories to avoid
  double-visibility".
* **Flag spelling/placement is [U], not invented:** the decision brief lists
  "restic manual pages per command (restore/check/dump flags)" under
  *Unfetched / deferred*. This module therefore uses only the command shapes
  the brief cites (``backup``, ``check --read-data-subset``, ``restore
  <snapshot> --target``, ``forget --keep-*``, ``snapshots``, ``dump``) and
  marks each choice ``[U]`` inline plus in :data:`DEPLOYMENT_CHECKS`.
* **Whitespace in source paths:** allowed (Windows user folders legitimately
  contain spaces, e.g. ``C:\\Users\\me\\My Documents``) because the published
  contract is an argv LIST handed to a non-shell invocation — a space is one
  argument, never two. Control characters and a leading ``-`` remain refused.
  Every OTHER argv value (tags, refs, subset, targets) stays space-free.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Optional, Sequence, Tuple

from .policy import (
    PruningNotAllowed,
    RetentionPolicy,
    _validate_backup_root,
    _validate_rel_path,
    _validate_username,
)

__all__ = [
    "BACKUP_ROOT_TOKEN",
    "CLIENT_PIN_RULE",
    "DEFAULT_REPO_DIRNAME",
    "READ_DATA_SUBSET_MAX_PERCENT",
    "DEPLOYMENT_CHECKS",
    "PASSWORD_COMMAND_ENV_NAME",
    "PASSWORD_ENV_NAMES",
    "PASSWORD_VALUE_ENV_NAME",
    "RESTIC_BINARY",
    "RESTIC_REPOS_DIRNAME",
    "REPO_TOKEN_FLAG",
    "REPOSITORY_FORMAT_VERSION_PIN",
    "ResticError",
    "ResticRepoSpec",
    "SERVER_PACKAGE_VERSION",
    "SUBCOMMANDS",
    "TRANSPORT_LOCAL",
    "TRANSPORT_SFTP",
    "UPSTREAM_VERSION_WITH_RESTORE_FIXES",
    "authorize_prune",
    "build_backup_command",
    "build_check_command",
    "build_dump_command",
    "build_forget_command",
    "build_prune_command",
    "build_restore_command",
    "build_snapshots_command",
    "retention_flags",
    "scratch_target",
    "PrunePlan",
]

# ---------------------------------------------------------------------------
# Binary + version-pin DATA (ADR-0007; decision-briefs.md §2.0/§2.1/§4.1)
# ---------------------------------------------------------------------------

#: argv[0] — the binary NAME. The host service resolves it to the pinned
#: executable at execution time; this module composes lists only.
RESTIC_BINARY = "restic"

#: Debian 13 (trixie) server package: ``restic`` 0.18.0-1(+b4), arm64
#: [D] https://packages.debian.org/trixie/restic (decision-briefs.md §2.0 row
#: 1; §4.1 "apt install restic — trixie 0.18.0-1, arm64 [D]").
SERVER_PACKAGE_VERSION = "0.18.0-1"

#: Upstream release carrying the **restore-path** security fixes plus repo-v2
#: hardening [D] https://github.com/restic/restic/releases (brief §2.1
#: "restic", §4.1 "Known caveat (version currency)"). These fixes are NOT in
#: the trixie package; Debian backport status is **[U]** (brief §6 item 2 —
#: tracker.debian.org not fetched).
UPSTREAM_VERSION_WITH_RESTORE_FIXES = "0.20.0"

#: Repository format pinned for this deployment. Format v1 is the v1.4-era
#: default, v2 is opt-in since 0.17 **[U]** (brief §2.1: "repo v1 default,
#: v2 opt-in since 0.17 [U — CHANGELOG]"; §6 item 2: exact 0.18 ↔ 0.20 init
#: defaults unverified). Expressed as DATA per the brief: the operator
#: CONFIRMS the created repo's actual format at deployment
#: (DEPLOYMENT_CHECKS item 2) instead of this module asserting it.
REPOSITORY_FORMAT_VERSION_PIN = 1

#: Client pinning rule (ADR-0007 decision 1; brief §4.1 "pinned to the same
#: version line as the server (0.18.x)"). The exposed-path risk if a newer
#: client writes repo-v2 data that the older server restores is the brief's
#: §2.1 gap note — hence "verify, never assume".
CLIENT_PIN_RULE = (
    f"Windows client restic.exe pinned to the server line (server package "
    f"{SERVER_PACKAGE_VERSION} -> 0.18.x); upstream "
    f"{UPSTREAM_VERSION_WITH_RESTORE_FIXES} is NOT assumed. Verify both "
    "binaries and the repository format on the Pi before scheduling anything "
    "(DEPLOYMENT_CHECKS items 1-3)."
)

#: Per-user restic repository subtree under ``BACKUP_ROOT`` —
#: ``<BACKUP_ROOT>/restic/<username>`` (ADR-0007 decision 1), disjoint from
#: the Syncthing ``users/`` area so the two backup layers never see each
#: other's state.
RESTIC_REPOS_DIRNAME = "restic"

#: The repository directory inside ``<BACKUP_ROOT>/restic/<user>`` (the
#: root-owned sshd chroot). Default for both ``rel_path`` and
#: ``chroot_rel_path`` — runbook §1 layout (SPR2-A8-19 F-5).
DEFAULT_REPO_DIRNAME = "repo"

#: Scratch convention for the MONTHLY restore test (brief §4.1:
#: ``restic restore <snapshot> --target /scratch/<user>`` + checksum compare).
#: Bound at deployment to the managed volume, never the root filesystem
#: (ARCHITECTURE §11.2: no fallback writes to root storage).
SCRATCH_DIRNAME = "scratch"

#: Pre-deployment placeholder usable as ``backup_root`` before the storage
#: registry has bound a real mount point (the ``recovery.py`` token
#: convention), so specs and argv can be authored and tested now.
BACKUP_ROOT_TOKEN = "/__BACKUP_ROOT__"

#: The repo-addressing flag. restic also offers the ``RESTIC_REPOSITORY``
#: environment variable; the flag is used so the composition layer states the
#: target explicitly in every argv **[U]** (DEPLOYMENT_CHECKS item 5).
REPO_TOKEN_FLAG = "--repo"

#: Subcommands this module composes (the host service's dispatch surface).
SUBCOMMANDS: Tuple[str, ...] = (
    "backup",
    "check",
    "restore",
    "snapshots",
    "forget",
    "dump",
)

TRANSPORT_LOCAL = "local"
TRANSPORT_SFTP = "sftp"

# ---------------------------------------------------------------------------
# Password env references (brief §3 hard rule: env-reference NAMES only)
# ---------------------------------------------------------------------------

#: The ONLY accepted password mechanism: a variable whose content names a
#: **file** holding the passphrase (brief SPR2-A5-03 deliverable 3:
#: "password handling = ``RESTIC_PASSWORD_FILE``"). It keeps the secret out
#: of argv, out of Git and out of this repository. The model validates the
#: NAME only — it never reads the referenced file.
PASSWORD_ENV_NAMES = frozenset({"RESTIC_PASSWORD_FILE"})

#: Explicitly refused: ``RESTIC_PASSWORD_COMMAND`` makes restic spawn a
#: caller-chosen program to obtain the passphrase — an execution indirection
#: this pure contract does not publish (fail closed).
PASSWORD_COMMAND_ENV_NAME = "RESTIC_PASSWORD_COMMAND"

#: Explicitly refused: ``RESTIC_PASSWORD`` holds the passphrase VALUE itself.
#: "password = env-reference NAMES only … never literal values" (brief §3) —
#: routing an env *value* is a literal-secret posture, not an indirection.
PASSWORD_VALUE_ENV_NAME = "RESTIC_PASSWORD"

# ---------------------------------------------------------------------------
# Validation charsets (module-private)
# ---------------------------------------------------------------------------

_ENV_NAME_RE = re.compile(r"^[A-Z][A-Z0-9_]*$")
#: Host label or ``__TOKEN__`` placeholder. No scheme, no port, no options, no
#: leading '-'.
_HOST_RE = re.compile(
    r"^(?:__[A-Z][A-Z0-9_]*__|[A-Za-z0-9](?:[A-Za-z0-9._-]{0,251}[A-Za-z0-9])?)$"
)
#: Snapshot reference: a hex commit id (4-64) or restic's ``latest`` alias
#: **[U]** (per-command manual pages unfetched; §4.1 cites ``<snapshot>``).
_SNAPSHOT_REF_RE = re.compile(r"^(?:latest|[0-9a-f]{4,64})$")
#: Tag label: conservative charset, no leading '-'.
_TAG_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/-]{0,63}$")
#: ``--read-data-subset`` accepted shapes: percentage ``N%`` or fraction
#: ``n/t`` **[U]** (the brief cites the flag, not its value grammar).
_SUBSET_PERCENT_RE = re.compile(r"^([1-9][0-9]?|100)%$")
_SUBSET_FRACTION_RE = re.compile(r"^([1-9][0-9]*)/([1-9][0-9]{0,2})$")

#: Upper bound on one weekly ``check --read-data-subset`` run, in percent of
#: the repository's data (SPR2-A8-19 F-2). Justification: the weekly check
#: (ADR-0007) must stay inside the Pi 5's resource envelope (ARCHITECTURE
#: §18; real cost unmeasured, DEPLOYMENT_CHECKS item 4), and a full-data read
#: is exactly the unbounded run the brief marks [U]. Coverage, stated
#: honestly (SPR2-A8-22 F-10): if restic picks a percentage subset at random
#: per run [U], four weekly 25 % runs read an expected ~68 % of the data
#: (1 - 0.75^4), NOT all of it — full coverage is probabilistic, not
#: guaranteed per month. Under the "part n of t" reading of fractions, the
#: ``4*n <= t`` bound keeps every allowed part within the first quarter of
#: the parts, so fraction runs never rotate through the whole repository.
#: The cap trades coverage for a bounded per-run cost; the monthly restore
#: test is a separate check. The operator chooses a LOWER value after
#: measurement; raising the ceiling is a reviewed code change, never a
#: runtime option.
READ_DATA_SUBSET_MAX_PERCENT = 25
#: Glob characters — a single-path restore must not smuggle a whole-tree pull.
_GLOB_CHARS = "*?[]"

# ---------------------------------------------------------------------------
# Deployment checks — the inherited [U] list (never assumed here)
# ---------------------------------------------------------------------------

#: Every restic behaviour this module deliberately does NOT assert. Each item
#: is verified on the Pi during enablement (runbook
#: ``backup/runbooks/pc-backup.md`` §5) and cited back into this file.
#: Inherited from ``docs/research/decision-briefs.md`` §6 (items 1-3) and the
#: §2 "Unfetched / deferred" note (per-command manual pages).
DEPLOYMENT_CHECKS: Tuple[str, ...] = (
    "1. [U] trixie restic 0.18.0-1 vs upstream 0.20.0: exact repo-format "
    "v1/v2 init defaults per client version, and the backport status of the "
    "0.20 restore-path fixes (decision-briefs.md §6 item 2 - unfetched). Pin "
    "the matched client/server pair per CLIENT_PIN_RULE.",
    "2. [U] Confirm the created repository's actual format version before "
    "scheduling check/restore with the server binary (config inspection - "
    "itself [U], manual pages deferred). Never assume v1 or v2.",
    "3. [U] Windows restic.exe channel (choco/winget/manual download): the "
    "brief lists the binaries as not re-fetched (§6 item 1).",
    "4. [U] `restic check --read-data-subset` real CPU/RAM/IO cost on the "
    "Pi 5 8 GB against a realistic repo (brief §6 item 3): MEASURE at Phase 8, "
    "then size the subset so the weekly run stays inside the resource "
    "envelope (ARCHITECTURE §18).",
    "5. [U] Exact flag names and placement used here (per-command manual "
    "pages were unfetched): verify against the PINNED binary's `--help` "
    "before the first scheduled run - `backup --repo/--tag/--exclude-caches/"
    "--one-file-system`, `check --read-data-subset`, `restore "
    "--target/--include`, `snapshots --tag`, `forget --keep-last/--keep-within/"
    "--prune`, `dump`.",
    "6. [U] `--keep-within` duration syntax (the `d` suffix) and its "
    "interaction with `--keep-last`: confirm the derived flags mean what the "
    "approved RetentionPolicy says (keep_last_versions / max_age_days) before "
    "any forget/prune run.",
    "7. [U] sshd `internal-sftp` chroot ownership/mode requirements and the "
    "in-chroot repo path mapping: apply backup/templates/"
    "sshd-restic-snippet.conf behind R2 approval, validate with `sshd -t`, "
    "then a single-user SFTP round-trip.",
    "8. [U] Whether `forget` WITHOUT `--prune` only lists/plans (brief §4.1 "
    "marks the semantics [U]): until verified, treat forget output as "
    "read-only and every prune as R3 owner-gated.",
    "9. [U] Whether 0.18.x `check` supports `--tag` filtering (0.20.0 adds "
    "filter-scoped check [D] PR #3326): `build_check_command` therefore "
    "offers no tag filter until the pinned binary proves it.",
    "10. [U] `--read-data-subset` value grammar: whether `n/t` means a ratio "
    "or 'part n of t parts'. The builder bounds both readings (4*n <= t, "
    "percent <= READ_DATA_SUBSET_MAX_PERCENT); confirm against the pinned "
    "binary before relaxing anything (SPR2-A8-19 F-2).",
    "11. [U] `restore --include` pattern semantics: whether a relative "
    "pattern matches the absolute paths stored in a snapshot (Windows "
    "sources included) and whether a path naming a DIRECTORY restores its "
    "whole subtree. The builder enforces one exact, glob-free path but cannot "
    "know whether it names a file; prove one-file restore on the Pi before "
    "the first monthly test (SPR2-A8-19 F-4).",
    "12. [U] RetentionPolicy scope: backup.policy.RetentionPolicy has no "
    "target field, so a policy approved for Syncthing `.stversions` "
    "(per-FILE versions) is structurally accepted for restic (whole "
    "SNAPSHOTS) - `keep_last_versions=1` becomes `--keep-last 1`. Until a "
    "scoped policy exists (follow-up for A0; policy.py semantics unchanged "
    "here), the owner confirms at each R3 prune approval that the policy was "
    "approved FOR restic snapshots of that repository (SPR2-A8-19 F-1).",
)

# ---------------------------------------------------------------------------
# Errors
# ---------------------------------------------------------------------------


class ResticError(ValueError):
    """A restic command request was malformed or unauthorized (fail closed).

    A :class:`ValueError` subclass, like :class:`backup.policy.PolicyError`,
    so callers handling the policy model keep working; the distinct type lets
    the host service separate "bad command input" from "policy refusal"
    (:class:`backup.policy.PruningNotAllowed`).
    """


# ---------------------------------------------------------------------------
# Secret-VALUE scan (same discipline as recovery.py, kept local & minimal)
# ---------------------------------------------------------------------------

#: Secret-assignment shapes; placeholder values (``<…>`` / ``__TOKEN__``) are
#: allowed, anything else is refused (ARCHITECTURE §14, §15).
_SECRET_ASSIGNMENT_RE = re.compile(
    r"(?i)\b(?:passwords?|passwd|passphrase|secrets?|tokens?|api[_-]?keys?"
    r"|access[_-]?keys?|private[_-]?keys?|credentials?)"
    r"\b\s*[:=]\s*(\S+)"
)
_TOKEN_SHAPE_RE = re.compile(r"^__[A-Z][A-Z0-9_]*__$")


def _refuse_secret_value(field_name: str, value: str) -> None:
    if not isinstance(value, str):
        return
    for match in _SECRET_ASSIGNMENT_RE.finditer(value):
        candidate = match.group(1)
        if candidate.startswith("<") or _TOKEN_SHAPE_RE.match(candidate):
            continue
        raise ResticError(
            f"{field_name} appears to carry a secret VALUE ({match.group(0)!r}): "
            "this model records locations and references only — secret values "
            "live exclusively in the encrypted secret store (ARCHITECTURE §14, "
            "§15; backup/README.md §10)"
        )


# ---------------------------------------------------------------------------
# Validation helpers (pure — no I/O, no clock)
# ---------------------------------------------------------------------------


def _validate_password_env(password_env: object) -> str:
    """Refuse anything that is not an approved env-reference NAME."""
    if not isinstance(password_env, str) or not password_env:
        raise ResticError(
            "password_env must be a non-empty environment-variable NAME (one "
            f"of {sorted(PASSWORD_ENV_NAMES)}) — fail closed"
        )
    if password_env == PASSWORD_VALUE_ENV_NAME:
        raise ResticError(
            "RESTIC_PASSWORD is refused: that variable's content IS a literal "
            "passphrase value, and this model never routes literal secrets — "
            "use RESTIC_PASSWORD_FILE (brief "
            "SPR2-A5-03 §3; ARCHITECTURE §14, §15)"
        )
    if password_env == PASSWORD_COMMAND_ENV_NAME:
        raise ResticError(
            "RESTIC_PASSWORD_COMMAND is refused: it would make restic spawn a "
            "caller-chosen program — this contract publishes no execution "
            "surface; use RESTIC_PASSWORD_FILE (fail closed)"
        )
    if not _ENV_NAME_RE.match(password_env):
        raise ResticError(
            f"password_env {password_env!r} is not an environment-variable "
            "NAME (uppercase letters/digits/underscores; a NAME, never a path "
            "or a value)"
        )
    if password_env not in PASSWORD_ENV_NAMES:
        raise ResticError(
            f"password_env {password_env!r} is not an approved indirection "
            f"({sorted(PASSWORD_ENV_NAMES)}) — the passphrase reaches restic "
            "through a file reference only (fail closed)"
        )
    return password_env


def _argv_value(value: object, field_name: str, *, allow_spaces: bool = False) -> str:
    """Common argv-injection guards for every caller-supplied string."""
    if not isinstance(value, str) or not value:
        raise ResticError(f"{field_name} must be a non-empty string")
    if value.startswith("-"):
        raise ResticError(
            f"{field_name} {value!r} starts with '-': it would be parsed as an "
            "option, not a value (fail closed)"
        )
    if value != value.strip():
        raise ResticError(f"{field_name} {value!r} has leading/trailing whitespace")
    for ch in value:
        if ord(ch) < 0x20 or ord(ch) == 0x7F:
            raise ResticError(
                f"{field_name} {value!r} contains a control character "
                "(argv-injection guard)"
            )
        if ch.isspace() and not allow_spaces:
            raise ResticError(
                f"{field_name} {value!r} must not contain whitespace "
                "(space-free deployment paths; only backup source paths may "
                "carry spaces, as a single argv element)"
            )
    return value


def _validate_tags(tags: object) -> Tuple[str, ...]:
    if tags is None:
        return ()
    if isinstance(tags, str) or not isinstance(tags, (tuple, list, frozenset)):
        raise ResticError(
            "tags must be a tuple/list of tag strings (wrap a single tag in a "
            "one-element tuple) — a bare string would iterate into characters"
        )
    validated: Tuple[str, ...] = ()
    seen = set()
    for tag in tags:
        tag = _argv_value(tag, "tag")
        if not _TAG_RE.match(tag):
            raise ResticError(
                f"tag {tag!r} must match the tag charset {_TAG_RE.pattern} "
                "(label shape, no leading '-', <= 64 chars)"
            )
        _refuse_secret_value("tag", tag)
        if tag in seen:
            raise ResticError(f"duplicate tag {tag!r} — tags are a set (fail closed)")
        seen.add(tag)
        validated = validated + (tag,)
    return validated


def _refuse_control_chars(value: str, field_name: str) -> None:
    """C0 controls (incl. NUL, tab, newline, ESC) and DEL never reach argv."""
    for ch in value:
        if ord(ch) < 0x20 or ord(ch) == 0x7F:
            raise ResticError(
                f"{field_name} {value!r} contains a control character "
                "(argv-injection guard, fail closed)"
            )


def _validate_abs_posix_path(value: object, field_name: str) -> str:
    """Absolute POSIX path: no backslashes, no traversal, no blank segments."""
    if not isinstance(value, str) or not value:
        raise ResticError(f"{field_name} must be a non-empty string")
    _refuse_control_chars(value, field_name)
    if "\\" in value:
        raise ResticError(
            f"{field_name} {value!r} must be a POSIX path (no backslashes)"
        )
    if not value.startswith("/"):
        raise ResticError(
            f"{field_name} {value!r} must be an absolute POSIX path (leading '/')"
        )
    if any(ch.isspace() for ch in value):
        raise ResticError(f"{field_name} {value!r} must not contain whitespace")
    for segment in value.rstrip("/").split("/")[1:]:
        if segment in ("", ".", ".."):
            raise ResticError(
                f"{field_name} {value!r} must not contain empty, '.' or '..' "
                "segments"
            )
    return value


def _normalize_sources(source: object) -> Tuple[str, ...]:
    """One-or-more backup source paths (spaces allowed; traversal refused)."""
    if source is None or isinstance(source, str):
        raise ResticError(
            "source must be a non-empty tuple/list of paths (wrap a single "
            "path in a one-element tuple) — a bare string would iterate into "
            "characters (fail closed)"
        )
    if not isinstance(source, (tuple, list)):
        raise ResticError("source must be a tuple/list of paths")
    paths: Tuple[str, ...] = ()
    for item in source:
        item = _argv_value(item, "source path", allow_spaces=True)
        # Backslashes are legitimate on the Windows client (C:\Users\…); the
        # traversal check normalizes separators first.
        normalized = item.replace("\\", "/")
        if any(segment in (".", "..") for segment in normalized.split("/")):
            raise ResticError(
                f"source path {item!r} must not contain '.' or '..' segments "
                "(explicit paths only — no traversal-composed backup source)"
            )
        paths = paths + (item,)
    if not paths:
        raise ResticError("source must contain at least one path")
    return paths


def _validate_read_data_subset(value: str) -> None:
    """Bounded subset only (SPR2-A8-19 F-2) — a full-data read is refused.

    * Percentage ``N%``: 1 <= N <= :data:`READ_DATA_SUBSET_MAX_PERCENT`.
    * Fraction ``n/t``: restic's reading of ``n/t`` (a ratio, or "part n of
      t parts") is **[U]** (DEPLOYMENT_CHECKS item 10). The bound therefore
      holds under BOTH readings: ``4*n <= t`` caps the ratio at 25 % and
      forces ``t >= 4`` (each part <= 25 %). ``1/1``, ``2/1``, ``1/2``,
      ``3/4`` are refused. Rotating through all parts, if the part reading
      is confirmed, needs a reviewed relaxation — never a silent one.
    """
    percent = _SUBSET_PERCENT_RE.match(value)
    if percent:
        if int(percent.group(1)) <= READ_DATA_SUBSET_MAX_PERCENT:
            return
        raise ResticError(
            f"read_data_subset {value!r} exceeds the {READ_DATA_SUBSET_MAX_PERCENT}% "
            "ceiling: a weekly check reads a bounded subset, never (near) all "
            "data (Pi resource envelope — DEPLOYMENT_CHECKS item 4)"
        )
    fraction = _SUBSET_FRACTION_RE.match(value)
    if fraction:
        n, total = int(fraction.group(1)), int(fraction.group(2))
        if n * 100 <= total * READ_DATA_SUBSET_MAX_PERCENT:
            return
        raise ResticError(
            f"read_data_subset {value!r} is not bounded to "
            f"{READ_DATA_SUBSET_MAX_PERCENT}% under both readings of n/t "
            "(ratio or part n of t): require 4*n <= t (fail closed)"
        )
    raise ResticError(
        f"read_data_subset {value!r} must be a percentage ('2%') or a "
        "fraction ('1/50'): unbounded full-data reads are refused "
        "(Pi resource envelope — DEPLOYMENT_CHECKS items 4-5)"
    )


def _require_positive(name: str, value: object) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise ResticError(
            f"RetentionPolicy.{name} must be a strictly positive integer, "
            f"got {value!r} (fail closed — no flag is emitted from junk)"
        )
    return value


# ---------------------------------------------------------------------------
# ResticRepoSpec — the layout-bound repository datum (deliverable 1)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ResticRepoSpec:
    """One per-user restic repository, validated against the layout invariant.

    Layout (ADR-0007 decision 1, binding): ``<BACKUP_ROOT>/restic/<username>``
    — outside the Syncthing ``users/`` subtree so the versioned backup and the
    live-sync layer never double-see each other (decision-briefs.md §4.1
    "Deployment implications").

    Attributes:
        username: Host account owning the repo — through
            ``policy._validate_username``: POSIX-lowercase shape, <= 32 chars,
            reserved names (``guest``, ``nobody``, ``root``,
            ``administrator``) refused. A guest-owned backup repo is
            impossible (§6/§14, no exceptions).
        backup_root: Absolute POSIX mount point of the registered backup
            volume (``policy._validate_backup_root``; the storage contract's
            ``BACKUP_ROOT`` of a ``registered`` volume with a ``backup``
            allocation — storage/README.md §5/§7). The ``/__BACKUP_ROOT__``
            placeholder token is accepted pre-deployment so specs and argv can
            be authored now (R1) and bound on the Pi later (R2). A trailing
            slash is normalized away.
        rel_path: The repository directory UNDER ``restic/<username>``
            (default :data:`DEFAULT_REPO_DIRNAME` = ``"repo"``, runbook §1;
            e.g. ``"documents"`` for a second repo of one user). Required —
            the root-owned chroot directory itself is never a repo. Validated
            by the shared ``policy._validate_rel_path`` guards plus a
            control-character refusal, so no caller can escape the per-user
            layout through this field.
        transport: :data:`TRANSPORT_LOCAL` (restic run on the Pi — the weekly
            check and the monthly restore test) or :data:`TRANSPORT_SFTP`
            (client-initiated push over the existing sshd, ADR-0007: "reached
            over SFTP (host sshd internal-sftp, Chroot per user)").
        sftp_host: Host label or ``__TOKEN__`` placeholder; required for
            :data:`TRANSPORT_SFTP`, refused for local.
        ssh_user: SSH account for the SFTP transport; defaults to
            :attr:`username`. If given it must EQUAL :attr:`username` — the
            per-user host accounts of the identity/Samba contract, never a
            shared or cross-user backup login.
        chroot_rel_path: Repository path **inside** the sshd chroot (default
            ``"repo"``; same guards). The chroot root is
            ``<BACKUP_ROOT>/restic/<username>``, so this MUST equal
            :attr:`rel_path` — the SFTP URI and the server path always name
            the same repository (SPR2-A8-19 F-5). The exact in-chroot mapping
            is **[U]** (DEPLOYMENT_CHECKS item 7).
    """

    username: str
    backup_root: str
    rel_path: str = DEFAULT_REPO_DIRNAME
    transport: str = TRANSPORT_LOCAL
    sftp_host: str = ""
    ssh_user: str = ""
    chroot_rel_path: str = DEFAULT_REPO_DIRNAME

    def __post_init__(self) -> None:
        _validate_username(self.username)
        if not isinstance(self.backup_root, str):
            raise ResticError("backup_root must be a string")
        _validate_backup_root(self.backup_root)
        _refuse_control_chars(self.backup_root, "backup_root")
        if not isinstance(self.rel_path, str) or not self.rel_path:
            raise ResticError(
                "rel_path must name the repository directory under "
                "restic/<user> (default 'repo'): the root-owned chroot "
                "directory itself is never a repository (fail closed)"
            )
        _validate_rel_path(self.rel_path, "rel_path")
        _refuse_control_chars(self.rel_path, "rel_path")
        _refuse_secret_value("rel_path", self.rel_path)
        if not isinstance(self.chroot_rel_path, str) or not self.chroot_rel_path:
            raise ResticError(
                "chroot_rel_path must name the repository inside the per-user "
                "chroot (default 'repo') — fail closed"
            )
        _validate_rel_path(self.chroot_rel_path, "chroot_rel_path")
        _refuse_control_chars(self.chroot_rel_path, "chroot_rel_path")
        if self.chroot_rel_path != self.rel_path:
            raise ResticError(
                f"chroot_rel_path {self.chroot_rel_path!r} and rel_path "
                f"{self.rel_path!r} must name the SAME repository: the chroot "
                "root is <BACKUP_ROOT>/restic/<user>, so the in-chroot path "
                "equals the path under it (SPR2-A8-19 F-5; fail closed)"
            )
        if self.transport not in (TRANSPORT_LOCAL, TRANSPORT_SFTP):
            raise ResticError(
                f"unknown transport {self.transport!r}; expected "
                f"{TRANSPORT_LOCAL!r} or {TRANSPORT_SFTP!r} (fail closed)"
            )
        if self.transport == TRANSPORT_SFTP:
            if not isinstance(self.sftp_host, str) or not self.sftp_host:
                raise ResticError(
                    "sftp transport requires sftp_host (a host label or a "
                    "__TOKEN__ placeholder) — fail closed"
                )
            if not _HOST_RE.match(self.sftp_host):
                raise ResticError(
                    f"sftp_host {self.sftp_host!r} is not a bare host label or "
                    "__TOKEN__ placeholder (no scheme, no port, no options, no "
                    "leading '-')"
                )
        elif self.sftp_host:
            raise ResticError(
                "local transport must not carry sftp_host (a local repo is "
                "addressed by its server path only)"
            )
        if self.ssh_user:
            _validate_username(self.ssh_user)
            if self.ssh_user != self.username:
                raise ResticError(
                    f"ssh_user {self.ssh_user!r} differs from the repo owner "
                    f"{self.username!r}: per-user isolation means each user "
                    "pushes ONLY to their own chrooted repo with their own "
                    "account — no shared or cross-user backup login (fail "
                    "closed)"
                )
        # Belt and braces: the resolved path must sit in the layout.
        resolved = self.server_path()
        expected_base = (
            f"{self.backup_root.rstrip('/')}/{RESTIC_REPOS_DIRNAME}/{self.username}"
        )
        if resolved != expected_base and not resolved.startswith(
            expected_base + "/"
        ):  # pragma: no cover - implied by construction
            raise ResticError(
                f"resolved repo path {resolved!r} escapes the per-user restic "
                "layout (fail closed)"
            )

    # -- layout resolution ---------------------------------------------------

    def server_path(self) -> str:
        """Absolute host path of this repo under the managed backup volume."""
        base = (
            f"{self.backup_root.rstrip('/')}/{RESTIC_REPOS_DIRNAME}/{self.username}"
        )
        return f"{base}/{self.rel_path}" if self.rel_path else base

    def repo_uri(self) -> str:
        """The ``--repo`` value for this spec.

        * local → the absolute POSIX server path.
        * sftp  → ``sftp:<ssh_user>@<host>:<in-chroot path>`` — the
          client-push transport of ADR-0007 (a relative in-chroot path is the
          SFTP server's view inside the chroot **[U]**, DEPLOYMENT_CHECKS 7).
        """
        if self.transport == TRANSPORT_LOCAL:
            return self.server_path()
        return (
            f"sftp:{self.ssh_user or self.username}@{self.sftp_host}:"
            f"{self.chroot_rel_path}"
        )

    def scratch_target(self) -> str:
        """This user's restore-scratch directory (the monthly test's target).

        ``<BACKUP_ROOT>/scratch/<username>`` — deliberately OUTSIDE
        ``restic/``, so a restore can never land inside a repository.
        """
        return f"{self.backup_root.rstrip('/')}/{SCRATCH_DIRNAME}/{self.username}"


def scratch_target(backup_root: str, username: str) -> str:
    """Module-level form of :meth:`ResticRepoSpec.scratch_target`."""
    return ResticRepoSpec(username=username, backup_root=backup_root).scratch_target()


# ---------------------------------------------------------------------------
# Retention derivation — policy-only (brief §3 hard rule)
# ---------------------------------------------------------------------------

#: Keep-flag shapes used by :func:`retention_flags` **[U]** —
#: DEPLOYMENT_CHECKS items 5-6. Module-private constants so a deployment-time
#: correction is a single, test-visible change.
KEEP_LAST_FLAG = "--keep-last"
KEEP_WITHIN_FLAG = "--keep-within"
KEEP_WITHIN_DAYS_SUFFIX = "d"

#: Tokens no non-retention builder may ever emit (asserted by
#: :func:`_assert_no_retention_leak` and by the test matrix).
_RETENTION_FLAGS = frozenset({KEEP_LAST_FLAG, KEEP_WITHIN_FLAG, "--prune"})


def retention_flags(retention_policy: Optional[RetentionPolicy]) -> Tuple[str, ...]:
    """Derive the ``--keep-*`` argv tokens from an approved RetentionPolicy.

    THE fail-closed gate (ADR-0007 "Retention stays fail-closed"; brief §3):

    * ``retention_policy is None``, or any value that is not a
      :class:`backup.policy.RetentionPolicy`, raises
      :class:`backup.policy.PruningNotAllowed` — the same identity-pointer rule
      ``recovery.BackupSchedule.retention`` enforces, and the same "absence of
      a policy is an error, not a zero" discipline as ``policy.plan_pruning``.
      **No policy → no keep flags is therefore structurally guaranteed.**
    * With an approved policy, each flag is a 1:1 mapping of a policy FIELD:
      ``keep_last_versions`` → ``--keep-last N``;
      ``max_age_days`` → ``--keep-within <N>d``. Numbers cannot be supplied
      from anywhere else — the flag list derives from the approval-attributed
      object, so the approval travels with the argv.

    Flag names and the ``d`` duration suffix are **[U]**: see
    :data:`DEPLOYMENT_CHECKS` items 5-6.
    """
    if retention_policy is None:
        raise PruningNotAllowed(
            "no retention policy object exists — fail closed: restic keep-* "
            "flags derive ONLY from an approved backup.policy.RetentionPolicy "
            "(ADR-0007 decision 1; ARCHITECTURE §10.2; brief SPR2-A5-03 §3)"
        )
    if not isinstance(retention_policy, RetentionPolicy):
        raise PruningNotAllowed(
            "retention_policy must be an approved RetentionPolicy instance "
            "(approval attribution travels with the object); type-foreign "
            "values are refused and no keep-* flag is emitted from unapproved "
            "input"
        )
    flags: Tuple[str, ...] = (
        KEEP_LAST_FLAG,
        str(_require_positive("keep_last_versions", retention_policy.keep_last_versions)),
    )
    if retention_policy.max_age_days is not None:
        flags = flags + (
            KEEP_WITHIN_FLAG,
            f"{_require_positive('max_age_days', retention_policy.max_age_days)}"
            f"{KEEP_WITHIN_DAYS_SUFFIX}",
        )
    return flags


#: Module-private authorization token, exactly like
#: ``policy._PRUNE_AUTHORIZATION_TOKEN``: only :func:`authorize_prune` — the
#: one function that has verified an approved policy AND an owner-approval
#: record — can reference it, so a :class:`PrunePlan` (and therefore a
#: ``--prune`` argv) is not representable without them.
_PRUNE_AUTHORIZATION_TOKEN = object()


class _PruneGrant:
    """Module-private authorization grant (SPR2-A8-22 F-8).

    Created ONLY by :func:`authorize_prune` (constructor requires the
    module-private token) and stored as :attr:`PrunePlan.authorization`. It
    pins the exact repository and the exact policy OBJECT the owner approved,
    so ``dataclasses.replace(plan, repo=...)`` or a policy swap with a
    matching attribution string fails :meth:`PrunePlan.__post_init__`.
    Immutable: attributes cannot be reassigned after construction.
    """

    __slots__ = ("repo", "policy")

    def __init__(self, token: object, repo: "ResticRepoSpec", policy: RetentionPolicy):
        if token is not _PRUNE_AUTHORIZATION_TOKEN:
            raise PruningNotAllowed(
                "prune grants are created only by authorize_prune() (fail closed)"
            )
        object.__setattr__(self, "repo", repo)
        object.__setattr__(self, "policy", policy)

    def __setattr__(self, name: str, value: object) -> None:
        raise PruningNotAllowed("a prune grant is immutable (fail closed)")

    def __delattr__(self, name: str) -> None:
        raise PruningNotAllowed("a prune grant is immutable (fail closed)")


@dataclass(frozen=True)
class PrunePlan:
    """An authorized prune intent (pure output data; nothing runs).

    Construction is guarded by the module-private token: any direct attempt,
    including with a real :class:`RetentionPolicy`, raises
    :class:`PruningNotAllowed` — the ``PruneAction`` discipline of
    :mod:`backup.policy` applied to command composition (ADR-0007: "prune
    command composition requires the existing token pattern").

    Attributes:
        authorization: Internal token; not meaningful payload.
        repo: The ONE repository this approval covers (SPR2-A8-19 F-1):
            :func:`build_prune_command` refuses every other repo, so one R3
            approval is never reusable across users or repositories.
        retention_policy: The approved policy the keep flags came from.
        keep_flags: The derived ``--keep-*`` argv tokens.
        owner_approval: The R3 approval record (who/what authorized the prune,
            non-secret prose — never a secret value).
        authorized_by: ``"<approved_by>@<approved_at>"`` of the policy, so the
            audit attribution travels with the composed command. Re-checked
            on every construction (incl. ``dataclasses.replace``): a forged
            attribution is refused (SPR2-A8-19 F-6).

    Python cannot hide the token (``plan.authorization`` is readable, exactly
    as for ``policy.PruneAction``); the guard is a discipline boundary
    against accidental composition, not a security boundary against
    deliberate in-process forgery — the R3 owner approval at execution time
    remains the real gate.
    """

    authorization: object
    repo: "ResticRepoSpec"
    retention_policy: RetentionPolicy
    keep_flags: Tuple[str, ...]
    owner_approval: str
    authorized_by: str

    def __post_init__(self) -> None:
        if not isinstance(self.authorization, _PruneGrant):
            raise PruningNotAllowed(
                "PrunePlan instances can only be created by authorize_prune() "
                "with an approved RetentionPolicy and an owner-approval record "
                "(fail closed: without them, no prune argv is representable — "
                "ADR-0007 token pattern; AGENT_SYSTEM §2 rule 3)"
            )
        if not isinstance(self.repo, ResticRepoSpec):
            raise PruningNotAllowed(
                "PrunePlan.repo must be the ResticRepoSpec the owner approved "
                "the prune for (fail closed)"
            )
        if not isinstance(self.retention_policy, RetentionPolicy):
            raise ResticError("retention_policy must be a RetentionPolicy")
        if self.authorization.repo != self.repo:
            raise PruningNotAllowed(
                "PrunePlan.repo differs from the repository the owner approved "
                "(grant mismatch — a plan is never re-targeted; SPR2-A8-22 F-8)"
            )
        if self.authorization.policy is not self.retention_policy:
            raise PruningNotAllowed(
                "PrunePlan.retention_policy is not the policy object the owner "
                "approved (grant mismatch — no policy swap, even with a matching "
                "attribution; SPR2-A8-22 F-8)"
            )
        flags = tuple(self.keep_flags)
        if not flags or flags[0] != KEEP_LAST_FLAG:
            raise ResticError(
                "keep_flags must be the policy-derived tokens from "
                "retention_flags() — fabricated flag lists are refused "
                "(fail closed)"
            )
        if flags != retention_flags(self.retention_policy):
            raise ResticError(
                "keep_flags must equal retention_flags(retention_policy): "
                "retention derives ONLY from the approved policy"
            )
        expected_attribution = (
            f"{self.retention_policy.approved_by}@{self.retention_policy.approved_at}"
        )
        if self.authorized_by != expected_attribution:
            raise PruningNotAllowed(
                f"PrunePlan.authorized_by {self.authorized_by!r} is not the "
                f"policy's own attribution {expected_attribution!r}: forged "
                "audit attribution is refused (fail closed)"
            )
        if not isinstance(self.owner_approval, str) or not self.owner_approval.strip():
            raise PruningNotAllowed("PrunePlan.owner_approval is required")
        _refuse_control_chars(self.owner_approval, "PrunePlan.owner_approval")
        _refuse_secret_value("PrunePlan.owner_approval", self.owner_approval)


def authorize_prune(
    repo: ResticRepoSpec,
    retention_policy: RetentionPolicy,
    owner_approval: str,
) -> PrunePlan:
    """The ONLY producer of :class:`PrunePlan` (token-gated, fail closed).

    Args:
        repo: The ONE :class:`ResticRepoSpec` the owner's R3 approval covers.
            The plan is bound to it; :func:`build_prune_command` refuses any
            other repo (SPR2-A8-19 F-1). A raw string → :class:`PruningNotAllowed`.
        retention_policy: An approved :class:`backup.policy.RetentionPolicy`.
            ``None`` / type-foreign → :class:`PruningNotAllowed`.
        owner_approval: Non-empty, non-secret attribution of the owner's R3
            approval (AGENT_SYSTEM §2 rule 3 — backup pruning is owner-only;
            "a general instruction to build the system never implies R3
            approval"). Missing/blank → :class:`PruningNotAllowed`.

    Scope gap (recorded, not solved here): ``RetentionPolicy`` carries no
    target, so a policy approved for Syncthing per-FILE versions is accepted
    for restic per-SNAPSHOT retention. The owner confirms the policy's scope
    at approval time (DEPLOYMENT_CHECKS item 12; follow-up for A0).

    Returns:
        A :class:`PrunePlan` carrying the policy-derived keep flags and the
        audit attribution, for :func:`build_prune_command` to compose.

    This function computes DATA. It prunes nothing: there is no executor in
    this repository, ``plan_pruning`` remains the only prune *path*, and
    nothing auto-prunes (ADR-0007 decision 1).
    """
    if not isinstance(repo, ResticRepoSpec):
        raise PruningNotAllowed(
            "authorize_prune requires the ResticRepoSpec the approval covers — "
            "an approval is bound to ONE repository (fail closed)"
        )
    flags = retention_flags(retention_policy)
    if not isinstance(owner_approval, str) or not owner_approval.strip():
        raise PruningNotAllowed(
            "prune composition requires a non-empty owner_approval attribution "
            "(the R3 approval record — AGENT_SYSTEM §2 rule 3; ARCHITECTURE "
            "§10.2 'do not automatically prune the only copy of a file'). "
            "Without it, no --prune argv is representable (fail closed)"
        )
    _refuse_control_chars(owner_approval, "owner_approval")
    _refuse_secret_value("owner_approval", owner_approval)
    return PrunePlan(
        authorization=_PruneGrant(_PRUNE_AUTHORIZATION_TOKEN, repo, retention_policy),
        repo=repo,
        retention_policy=retention_policy,
        keep_flags=flags,
        owner_approval=owner_approval.strip(),
        authorized_by=f"{retention_policy.approved_by}@{retention_policy.approved_at}",
    )


# ---------------------------------------------------------------------------
# Builders — each returns a validated argv tuple; NOTHING is executed
# ---------------------------------------------------------------------------


def _base_argv(subcommand: str, repo: object, password_env: str) -> list:
    """``restic <subcommand> --repo <uri>`` prefix.

    ``password_env`` is validated purely to prove the caller holds an approved
    indirection; the NAME is not placed in argv (restic reads it from its own
    environment **[U]** — DEPLOYMENT_CHECKS item 5), so no argv element of any
    builder can carry a secret value.
    """
    if not isinstance(repo, ResticRepoSpec):
        raise ResticError(
            "repo must be a ResticRepoSpec — a raw path or URL string is "
            "refused: repository addressing goes through the layout invariant "
            "only (fail closed)"
        )
    _validate_password_env(password_env)
    if subcommand not in SUBCOMMANDS:  # pragma: no cover - internal dispatch
        raise ResticError(f"unknown restic subcommand {subcommand!r}")
    return [RESTIC_BINARY, subcommand, REPO_TOKEN_FLAG, repo.repo_uri()]


def _assert_no_retention_leak(argv: Sequence[str], builder: str) -> None:
    """Defense in depth: non-retention builders emit no keep/prune token.

    Flags are checked at every position (no caller value can begin with
    ``-``, so a hit is always a real flag); the ``forget`` subcommand is
    checked at the subcommand position only, so a harmless tag or file
    named ``forget`` is not a false refusal.
    """
    leaked = [element for element in argv if element in _RETENTION_FLAGS]
    if len(argv) > 1 and argv[1] == "forget":
        leaked.insert(0, "forget")
    if leaked:
        raise ResticError(  # pragma: no cover - guards a future edit
            f"{builder} produced a retention/prune token {leaked[0]!r}: "
            "keep-*/prune argv derives ONLY from the forget/prune builders "
            "with an approved RetentionPolicy (brief §3)"
        )


def build_backup_command(
    repo: ResticRepoSpec,
    source: object,
    password_env: str,
    tags: object = (),
    retention_policy: Optional[RetentionPolicy] = None,
    *,
    exclude_caches: bool = False,
    one_file_system: bool = False,
) -> Tuple[str, ...]:
    """Compose ``restic backup`` argv for one per-user repository (no execution).

    Args:
        repo: Validated :class:`ResticRepoSpec` (user + layout bound).
        source: One-or-more paths (tuple/list; a bare string is refused). Each
            is argv-injection checked and must contain no ``.``/``..`` segment.
        password_env: Approved env-reference NAME (:data:`PASSWORD_ENV_NAMES`).
        tags: Snapshot tags, each emitted as its own ``--tag`` pair **[U]**.
        retention_policy: Optional **pointer for the caller's bookkeeping**.
            ``restic backup`` creates an immutable snapshot (brief §4.1 "each
            run is a snapshot") and, per the cited material, carries NO
            retention flags — so none are emitted, and supplying a policy
            changes nothing in the argv. Retention belongs to
            :func:`build_forget_command` / :func:`build_prune_command`. A
            type-foreign value IS refused, so a backup call site can never
            quietly hold a bogus "policy". This keeps the brief's signature
            while making "no policy → no keep flags" unconditional.
        exclude_caches: Emit ``--exclude-caches`` (brief §4.1 cites it, flagged
            **[U — flag names verified against docs at implementation]**).
        one_file_system: Emit ``--one-file-system`` (same **[U]** status).
            Default OFF for both: nothing is applied the brief did not cite.

    Returns:
        A frozen tuple of argv strings. **Nothing is executed** — the host
        service composes, schedules and runs it on the Pi after the R2
        enablement in ``backup/runbooks/pc-backup.md``.
    """
    if retention_policy is not None and not isinstance(
        retention_policy, RetentionPolicy
    ):
        raise PruningNotAllowed(
            "retention_policy must be an approved RetentionPolicy instance (or "
            "None) — a look-alike object is refused; no backup argv carries "
            "retention flags anyway (fail closed)"
        )
    argv = _base_argv("backup", repo, password_env)
    if not isinstance(exclude_caches, bool) or not isinstance(one_file_system, bool):
        raise ResticError("exclude_caches/one_file_system must be bools")
    if exclude_caches:
        argv.append("--exclude-caches")
    if one_file_system:
        argv.append("--one-file-system")
    for tag in _validate_tags(tags):
        argv.extend(("--tag", tag))
    argv.extend(_normalize_sources(source))
    result = tuple(argv)
    _assert_no_retention_leak(result, "build_backup_command")
    return result


def build_check_command(
    repo: ResticRepoSpec,
    password_env: str,
    *,
    read_data_subset: Optional[str] = None,
) -> Tuple[str, ...]:
    """Compose ``restic check`` argv — the integrity verification job.

    The ADR-mandated weekly form is ``check --read-data-subset`` (ADR-0007
    decision 1; brief §2.0 "``restic check`` (+ ``--read-data-subset``)" [D]
    and §4.1's weekly cadence feeding the §18 checklist). The subset value is
    a percentage (``"2%"``) or a fraction (``"1/50"``); that grammar is
    **[U]** (DEPLOYMENT_CHECKS item 5).

    ``read_data_subset=None`` yields the structural check only (no data reads)
    — cheap and safe. Subsets are capped at
    :data:`READ_DATA_SUBSET_MAX_PERCENT` (see :func:`_validate_read_data_subset`),
    so a full or near-full read is not representable: an
    unbounded read on an 8 GB Pi is exactly the cost the brief marks **[U]**
    (§6 item 3, "measure at Phase 8"), and the resource risk of §18.

    0.20.0 adds filter-scoped ``check`` [D — PR #3326]; since the server line
    is pinned to 0.18.x (:data:`CLIENT_PIN_RULE`), no tag filter is offered
    here until the pinned binary proves it **[U]** (DEPLOYMENT_CHECKS 9).
    """
    argv = _base_argv("check", repo, password_env)
    if read_data_subset is not None:
        value = _argv_value(read_data_subset, "read_data_subset")
        _validate_read_data_subset(value)
        argv.append(f"--read-data-subset={value}")
    result = tuple(argv)
    _assert_no_retention_leak(result, "build_check_command")
    return result


def build_restore_command(
    repo: ResticRepoSpec,
    password_env: str,
    snapshot_ref: str,
    file_path: str,
    target_dir: str,
) -> Tuple[str, ...]:
    """Compose a single-PATH restore argv (the MONTHLY restore test).

    Shape: ``restic restore <snapshot> --target <dir> --include <file>`` —
    from the brief's §4.1 monthly test (``restic restore <snapshot> --target
    /scratch/<user>``) plus its §2.0 single-file row (``restore -i <regex>``;
    "per-file restore is core UX **[U]**"). The filter flag spelling is
    **[U]** (DEPLOYMENT_CHECKS item 5).

    Validation, all fail closed:
      * ``snapshot_ref``: hex id (4-64 chars) or ``latest``.
      * ``file_path``: exactly ONE path inside the snapshot, relative,
        through the shared ``policy._validate_rel_path`` guards (no absolute
        path, no backslash, no empty/``.``/``..`` segment) and no glob
        characters — a wildcard cannot smuggle a whole-tree restore
        (ARCHITECTURE §10.1 file restore, §17 restore test). Honest limit
        (SPR2-A8-19 F-4): the builder cannot know whether the path names a
        file or a directory, and restic ``--include`` is a pattern — whether
        a directory path restores its subtree, and how a relative pattern
        matches absolute snapshot paths, is **[U]** (DEPLOYMENT_CHECKS
        item 11). The operator picks a FILE for the restore test.
      * ``target_dir``: absolute POSIX, no traversal, and the repo owner's
        scratch directory ``repo.scratch_target()`` (= ``<BACKUP_ROOT>/
        scratch/<user>``) or a sub-directory of it. Anything else — ``/``,
        the root filesystem, another user's scratch, the repository itself —
        is refused: a restore never writes into the repo it restores from,
        never onto root storage (ARCHITECTURE §11.2) and never across users.
        Getting the file back to the user's PC is a separate, user-driven
        copy from scratch, not a builder concern.
      * ``file_path`` may contain interior spaces (Windows folder names): the
        contract is an argv LIST, so a space never splits an argument.
    """
    argv = _base_argv("restore", repo, password_env)
    ref = _argv_value(snapshot_ref, "snapshot_ref")
    if not _SNAPSHOT_REF_RE.match(ref):
        raise ResticError(
            f"snapshot_ref {snapshot_ref!r} must be a hex snapshot id "
            "(4-64 chars) or 'latest' — refs with separators or options are "
            "refused (fail closed)"
        )
    argv.append(ref)
    target = _validate_abs_posix_path(target_dir, "target_dir")
    target = target.rstrip("/")
    repo_path = repo.server_path()
    if target == repo_path or target.startswith(repo_path + "/"):
        raise ResticError(  # pragma: no cover - implied by the scratch rule
            f"target_dir {target!r} is the repository {repo_path!r} or inside "
            "it: a restore must never write into the repository it restores "
            "from (use the scratch convention, repo.scratch_target())"
        )
    scratch = repo.scratch_target()
    if target != scratch and not target.startswith(scratch + "/"):
        raise ResticError(
            f"target_dir {target_dir!r} is outside the repo owner's scratch "
            f"directory {scratch!r}: restores land ONLY in "
            "<BACKUP_ROOT>/scratch/<user> (no root-filesystem, cross-user or "
            "in-repository writes — fail closed)"
        )
    if not isinstance(file_path, str) or not file_path:
        raise ResticError(
            "file_path must be the non-empty path of ONE exact path inside the snapshot"
        )
    _validate_rel_path(file_path, "file_path")
    file_path = _argv_value(file_path, "file_path", allow_spaces=True)
    if any(ch in file_path for ch in _GLOB_CHARS):
        raise ResticError(
            f"file_path {file_path!r} contains glob characters: this builder "
            "composes exactly ONE exact-path restore (ARCHITECTURE §10.1 file "
            "restore / §17 restore test); tree and glob restores are refused"
        )
    _refuse_secret_value("file_path", file_path)
    argv.extend(("--target", target))
    argv.extend(("--include", file_path))
    result = tuple(argv)
    _assert_no_retention_leak(result, "build_restore_command")
    return result


def build_dump_command(
    repo: ResticRepoSpec,
    password_env: str,
    snapshot_ref: str,
    file_path: str,
) -> Tuple[str, ...]:
    """Compose ``restic dump <snapshot> <file>`` argv (one exact path to stdout).

    The brief's §4.1 alternative for the single-path restore test ("or
    ``restic dump`` for one file") — the executor redirects stdout to the
    scratch area and checksums it. Exact semantics of ``dump`` are **[U]**
    (manual pages deferred); the file path goes through the same single-path
    guards as :func:`build_restore_command`.
    """
    argv = _base_argv("dump", repo, password_env)
    ref = _argv_value(snapshot_ref, "snapshot_ref")
    if not _SNAPSHOT_REF_RE.match(ref):
        raise ResticError(
            f"snapshot_ref {snapshot_ref!r} must be a hex snapshot id "
            "(4-64 chars) or 'latest' (fail closed)"
        )
    argv.append(ref)
    if not isinstance(file_path, str) or not file_path:
        raise ResticError("file_path must be ONE non-empty exact path (single-path dump)")
    _validate_rel_path(file_path, "file_path")
    file_path = _argv_value(file_path, "file_path", allow_spaces=True)
    if any(ch in file_path for ch in _GLOB_CHARS):
        raise ResticError(
            f"file_path {file_path!r} must be one exact path (no glob "
            "characters) — single-path dump only (fail closed)"
        )
    argv.append(file_path)
    result = tuple(argv)
    _assert_no_retention_leak(result, "build_dump_command")
    return result


def build_snapshots_command(
    repo: ResticRepoSpec,
    password_env: str,
    *,
    tags: object = (),
) -> Tuple[str, ...]:
    """Compose ``restic snapshots`` argv — read-only listing (no mutation).

    Consumed by the status surface (§10.1 "backup status, last successful
    run") and by restore tooling picking a snapshot. Optional tag filtering
    **[U]** (repeated ``--tag``).
    """
    argv = _base_argv("snapshots", repo, password_env)
    for tag in _validate_tags(tags):
        argv.extend(("--tag", tag))
    result = tuple(argv)
    _assert_no_retention_leak(result, "build_snapshots_command")
    return result


def build_forget_command(
    repo: ResticRepoSpec,
    password_env: str,
    retention_policy: RetentionPolicy,
    *,
    tags: object = (),
) -> Tuple[str, ...]:
    """Compose ``restic forget`` argv with keep-* flags POLICY-DERIVED ONLY.

    * ``retention_policy`` must be an approved
      :class:`backup.policy.RetentionPolicy`; ``None`` or any type-foreign
      value raises :class:`backup.policy.PruningNotAllowed` — the no-policy
      refusal of brief §3, mirroring ``policy.plan_pruning``.
    * The keep flags come from :func:`retention_flags` — never from a
      caller-supplied number, so the policy's approval attribution is the
      single source of retention bounds.
    * ``--prune`` is NEVER emitted here. Whether ``forget`` without ``--prune``
      only lists is **[U]** (brief §4.1, DEPLOYMENT_CHECKS item 8) — until
      that is verified on the pinned binary, treat this output as read-only
      and use :func:`build_prune_command` (token-gated) for a real prune.
    """
    argv = _base_argv("forget", repo, password_env)
    argv.extend(retention_flags(retention_policy))
    for tag in _validate_tags(tags):
        argv.extend(("--tag", tag))
    result = tuple(argv)
    if "--prune" in result:  # pragma: no cover - discipline assertion
        raise PruningNotAllowed("build_forget_command must never emit --prune")
    return result


def build_prune_command(
    repo: ResticRepoSpec,
    password_env: str,
    prune_plan: PrunePlan,
    *,
    tags: object = (),
) -> Tuple[str, ...]:
    """Compose ``restic forget <keep-flags> --prune`` argv from a PrunePlan.

    ``prune_plan`` must be the :class:`PrunePlan` produced by
    :func:`authorize_prune` — that is the only way keep flags and ``--prune``
    become representable at all (ADR-0007's token-pattern requirement,
    modelled on ``policy.PruneAction``). The builder re-derives the flags from
    the plan's own policy and refuses any mismatch, so a hand-edited plan is
    useless: the keep bounds cannot be forged. ``repo`` must EQUAL the
    repository the plan was authorized for (:attr:`PrunePlan.repo`).

    Reminder, because it is the point of the design: this module runs nothing.
    Executing a prune is an owner-approved R3 step (AGENT_SYSTEM §2 rule 3),
    and ``policy.plan_pruning`` remains the only prune path with user-visible
    reporting (§10.2).
    """
    if not isinstance(prune_plan, PrunePlan):
        raise PruningNotAllowed(
            "build_prune_command requires a PrunePlan from authorize_prune() "
            "— a prune argv is not representable from raw arguments (fail "
            "closed: token discipline per ADR-0007 decision 1)"
        )
    expected = retention_flags(prune_plan.retention_policy)
    if tuple(prune_plan.keep_flags) != expected:
        raise PruningNotAllowed(
            "PrunePlan.keep_flags do not match retention_flags(the plan's "
            "approved policy): retention derives ONLY from the approved "
            "RetentionPolicy — edited plans are refused (fail closed)"
        )
    argv = _base_argv("forget", repo, password_env)
    if repo != prune_plan.repo:
        raise PruningNotAllowed(
            f"PrunePlan was approved for {prune_plan.repo.server_path()!r}, not "
            f"{repo.server_path()!r}: one R3 owner approval covers ONE "
            "repository and is never reused across users or repos "
            "(SPR2-A8-19 F-1; fail closed)"
        )
    argv.extend(expected)
    for tag in _validate_tags(tags):
        argv.extend(("--tag", tag))
    argv.append("--prune")
    return tuple(argv)
