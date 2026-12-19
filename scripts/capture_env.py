#!/usr/bin/env python3
"""Capture a machine-generated environment evidence record (SPR1-A9-01).

Emits exactly one JSON record on stdout describing the environment a test run
executed in, so completion reports and release notes can cite machine-generated
facts instead of hand-typed claims (AGENT_SYSTEM §10; A9 role: "Records the
environment for every run: dev host vs Raspberry Pi target").

Contract (normative; mirrored in tests/README.md):

* Schema id: ``olympus-mons/evidence-env/1``.
* Standard library only; no network operations; read-only probing only.
* Cross-platform: runs unchanged on the Windows dev host and on the Pi (Linux).
* Nothing is ever guessed. Any field that cannot actually be observed is emitted
  as ``{"unverified": true, "reason": "<why>"}`` and its dotted path is appended
  to the top-level ``unverified_fields`` array. Consumers must treat such fields
  as absent.
* The Raspberry Pi target is NEVER probed (no network, no hardware discovery):
  the whole ``target_pi`` section is unverified by design. Target facts are
  recorded only by running this script ON the Pi.
* ``runtime`` is the exact interpreter executing this script; ``tools.python`` /
  ``tools.python3`` are what PATH resolves. They may legitimately differ (e.g.
  running the DSH-bundled 3.12.14 while PATH resolves ``python`` to 3.14.6) —
  always cite ``runtime`` for the run itself.
* Git state is read from the repository that contains this script (works inside
  linked worktrees; on a detached HEAD ``branch`` is the literal ``"HEAD"``).

Exit code 0 means a complete record was emitted; unusable fields degrade to the
unverified convention instead of crashing.
"""

from __future__ import annotations

import json
import platform
import shutil
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

SCHEMA = "olympus-mons/evidence-env/1"
TOOL_TIMEOUT_S = 15
REPO_ROOT = Path(__file__).resolve().parents[1]


class Unverified:
    """Collects the dotted paths of fields that could not be observed."""

    def __init__(self) -> None:
        self.paths: list[str] = []

    def mark(self, obj: dict, path: str, reason: str) -> dict:
        obj["unverified"] = True
        obj["reason"] = reason
        self.paths.append(path)
        return obj


def _first_line(*streams: str | None) -> str:
    """First non-empty line across the given streams, stripped; '' if none."""
    for stream in streams:
        for line in (stream or "").splitlines():
            line = line.strip()
            if line:
                return line
    return ""


def _probe_tool(rec: Unverified, path: str, name: str) -> dict:
    """Resolve *name* on PATH and read its ``--version`` line.

    A valid observation requires the binary to exist on PATH, execute, exit 0
    and print something. Any other outcome is recorded via the unverified
    convention, keeping whatever was partially observed (e.g. ``path``).
    """
    entry: dict = {}
    exe = shutil.which(name)
    if exe is None:
        return rec.mark(entry, path, f"'{name}' not found on PATH")
    entry["path"] = exe
    try:
        proc = subprocess.run(
            [exe, "--version"],
            capture_output=True,
            text=True,
            errors="replace",
            timeout=TOOL_TIMEOUT_S,
        )
    except subprocess.TimeoutExpired:
        return rec.mark(entry, path, f"'{name} --version' timed out after {TOOL_TIMEOUT_S}s")
    except OSError as exc:
        return rec.mark(entry, path, f"'{name} --version' could not be executed: {exc}")
    line = _first_line(proc.stdout, proc.stderr)
    if proc.returncode != 0:
        return rec.mark(
            entry, path,
            f"'{name} --version' exited with code {proc.returncode}; first output line: {line!r}",
        )
    if not line:
        return rec.mark(entry, path, f"'{name} --version' produced no output")
    entry["version"] = line
    return entry


def _host_section(rec: Unverified) -> dict:
    """Platform identity and OS version of the machine running the script."""
    host: dict = {}

    hostname = platform.node()
    if hostname:
        host["hostname"] = hostname
    else:
        rec.mark(host, "host.hostname", "platform.node() returned an empty string")

    host["system"] = platform.system()
    host["release"] = platform.release()
    host["version"] = platform.version()
    host["machine"] = platform.machine()

    processor = platform.processor()
    if processor:
        host["processor"] = processor
    else:
        rec.mark(host, "host.processor", "platform.processor() returned an empty string on this platform")

    host["platform_summary"] = platform.platform()

    # Distro name: /etc/os-release PRETTY_NAME on Linux (Pi: Debian 13),
    # Windows product release string on win32. Never guessed elsewhere.
    distro: dict = {}
    if sys.platform.startswith("linux"):
        try:
            os_release = platform.freedesktop_os_release()
            name = os_release.get("PRETTY_NAME") or os_release.get("NAME")
        except (OSError, AttributeError):
            name = None
        if name:
            distro["value"] = name
        else:
            rec.mark(distro, "host.distro_name", "could not read PRETTY_NAME/NAME from freedesktop_os_release()")
    elif sys.platform == "win32":
        release = platform.win32_ver()[0]
        if release:
            distro["value"] = release
        else:
            rec.mark(distro, "host.distro_name", "platform.win32_ver() returned an empty release string")
    else:
        rec.mark(distro, "host.distro_name", f"no distro-name source implemented for sys.platform {sys.platform!r}")
    host["distro_name"] = distro

    return host


def _runtime_section(rec: Unverified) -> dict:
    """The exact interpreter executing this script (not a PATH lookup)."""
    runtime: dict = {}

    if sys.executable:
        runtime["executable"] = sys.executable
    else:
        rec.mark(runtime, "runtime.executable", "sys.executable is empty (embedded/frozen interpreter?)")

    runtime["version"] = platform.python_version()
    runtime["implementation"] = platform.python_implementation()
    runtime["full_version"] = sys.version.replace("\n", " ")
    runtime["sys_platform"] = sys.platform
    return runtime


def _git_query(git_exe: str, args: list[str]) -> tuple[str, str]:
    """Run a read-only git query in the repo; return (ok_output, error_reason)."""
    try:
        proc = subprocess.run(
            [git_exe, "-C", str(REPO_ROOT)] + args,
            capture_output=True,
            text=True,
            errors="replace",
            timeout=TOOL_TIMEOUT_S,
        )
    except subprocess.TimeoutExpired:
        return "", f"'git {' '.join(args)}' timed out after {TOOL_TIMEOUT_S}s"
    except OSError as exc:
        return "", f"'git {' '.join(args)}' could not be executed: {exc}"
    if proc.returncode != 0:
        return "", f"'git {' '.join(args)}' exited with code {proc.returncode}: {_first_line(proc.stderr) or _first_line(proc.stdout)}"
    return proc.stdout.strip(), ""


def _git_section(rec: Unverified) -> dict:
    """Repository git state: branch, HEAD, dirty flag, worktree detection."""
    section: dict = {}
    git_exe = shutil.which("git")
    if git_exe is None:
        for field in ("root", "branch", "head", "dirty", "dirty_entries", "linked_worktree"):
            rec.mark(section, f"git_repo.{field}", "'git' not found on PATH; repository state unobservable")
        return section

    root, err = _git_query(git_exe, ["rev-parse", "--show-toplevel"])
    if not root:
        reason = err or "git could not resolve a working tree (not a repository?)"
        for field in ("root", "branch", "head", "dirty", "dirty_entries", "linked_worktree"):
            rec.mark(section, f"git_repo.{field}", reason)
        return section
    section["root"] = root

    branch, err = _git_query(git_exe, ["rev-parse", "--abbrev-ref", "HEAD"])
    if branch:
        section["branch"] = branch
    else:
        rec.mark(section, "git_repo.branch", err or "could not resolve branch")

    head, err = _git_query(git_exe, ["rev-parse", "HEAD"])
    if head:
        section["head"] = head
    else:
        rec.mark(section, "git_repo.head", err or "could not resolve HEAD commit")

    status, err = _git_query(git_exe, ["status", "--porcelain"])
    if err:
        rec.mark(section, "git_repo.dirty", err)
    else:
        entries = [line for line in status.splitlines() if line.strip()]
        section["dirty"] = bool(entries)
        section["dirty_entries"] = len(entries)

    # A linked worktree has a per-worktree git dir distinct from the common dir.
    git_dir, err1 = _git_query(git_exe, ["rev-parse", "--absolute-git-dir"])
    common_dir, err2 = _git_query(git_exe, ["rev-parse", "--git-common-dir"])
    if git_dir and common_dir:
        common = Path(common_dir)
        if not common.is_absolute():
            common = Path(root) / common
        section["linked_worktree"] = Path(git_dir).resolve() != common.resolve()
    else:
        rec.mark(section, "git_repo.linked_worktree", err1 or err2 or "could not compare git dirs")

    return section


def _target_pi_section(rec: Unverified) -> dict:
    """The Raspberry Pi 5 target is deliberately never probed."""
    return rec.mark(
        {},
        "target_pi",
        "The Raspberry Pi 5 target is not observable from this host (no network path to the Pi; "
        "SPR0). Target facts are never probed or guessed — they are recorded only by a run ON the "
        "Pi. Dev-host records must never be presented as Pi evidence (AGENT_SYSTEM §2 rule 5).",
    )


def build_record() -> dict:
    """Assemble the full evidence record (also importable by later tasks)."""
    rec = Unverified()
    record: dict = {
        "schema": SCHEMA,
        "generated_at_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "host": _host_section(rec),
        "runtime": _runtime_section(rec),
        "tools": {
            "git": _probe_tool(rec, "tools.git", "git"),
            "node": _probe_tool(rec, "tools.node", "node"),
            "python": _probe_tool(rec, "tools.python", "python"),
            # On Debian/Pi the interpreter is often only 'python3'; probing it is
            # a cross-platform addition to the brief's git/node/python minimum.
            "python3": _probe_tool(rec, "tools.python3", "python3"),
        },
        "git_repo": _git_section(rec),
        "target_pi": _target_pi_section(rec),
        "unverified_fields": rec.paths,
    }
    return record


def main() -> int:
    record = build_record()
    # ensure_ascii (the json default): the record stays pure-ASCII so it pipes
    # and redirects safely under any Windows console codepage (cp437/cp1252)
    # and any Linux locale; JSON parsers recover the Unicode on load.
    json.dump(record, sys.stdout, indent=2, ensure_ascii=True)
    sys.stdout.write("\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
