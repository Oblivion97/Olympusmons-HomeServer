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
* ``--out PATH`` writes the same record directly to PATH as UTF-8 **without
  BOM** (parent directories are created; the payload is written once and moved
  into place with ``os.replace``). This is the preferred capture form on
  Windows: PowerShell 5.1 ``>`` redirection re-encodes native-command stdout as
  UTF-16LE (review finding A8-09 Low-1). When ``--out`` is omitted, the record
  is written to stdout exactly as before.

Exit code 0 means a complete record was emitted (to stdout or ``--out``);
unusable fields degrade to the unverified convention instead of crashing. A
``--out`` write failure exits 1 with a message on stderr.
"""

from __future__ import annotations

import argparse
import json
import os
import platform
import shutil
import subprocess
import sys
import tempfile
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


def _render(record: dict) -> str:
    """Serialize the record exactly as stdout always carried it."""
    # ensure_ascii (the json default): the record stays pure-ASCII so it pipes
    # and redirects safely under any Windows console codepage (cp437/cp1252)
    # and any Linux locale; JSON parsers recover the Unicode on load.
    return json.dumps(record, indent=2, ensure_ascii=True) + "\n"


def _write_out(path: Path, text: str) -> None:
    """Write *text* to *path* as UTF-8 (no BOM), creating parent directories.

    The payload is written once to a temporary sibling and moved into place with
    ``os.replace``, so a crash mid-write can never leave a truncated evidence
    record (atomic on POSIX and Windows for the same volume). ``utf-8`` never
    emits a BOM; ``newline="\n"`` keeps line endings byte-deterministic.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(dir=str(path.parent), prefix=path.name + ".", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(text)
        os.replace(temp_name, path)
    except BaseException:
        try:
            os.unlink(temp_name)
        except OSError:
            pass
        raise


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="capture_env.py",
        description="Emit one olympus-mons/evidence-env/1 environment evidence record (JSON).",
    )
    parser.add_argument(
        "--out",
        type=Path,
        default=None,
        metavar="PATH",
        help="write the JSON record to PATH as UTF-8 without BOM (parent directories are "
        "created). Preferred over shell redirection: PowerShell 5.1 '>' re-encodes stdout "
        "as UTF-16LE (A8-09 Low-1). When omitted, the record goes to stdout as before.",
    )
    args = parser.parse_args(argv)
    text = _render(build_record())
    if args.out is None:
        sys.stdout.write(text)
        return 0
    try:
        _write_out(args.out, text)
    except OSError as exc:
        print(f"capture_env: cannot write {args.out}: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
