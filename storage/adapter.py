"""CommandRunner adapter: the ONLY place where OS-specific commands are issued.

Design rules (ADR-0001, AGENT_SYSTEM §3-A2, ARCHITECTURE §7):

* The core logic (discovery parsing, registry, thresholds, mount guard) never
  calls ``subprocess`` directly; it receives a :class:`CommandRunner`.
* The concrete :class:`LinuxCommandRunner` ships an **allowlist of read-only
  probing binaries only** (``lsblk``, ``blkid``, ``findmnt``).  There is no
  code path in this package that can execute a mutating tool — destructive
  helpers (format/partition/force-eject) do not exist by design (brief
  constraint; risk class R3 is human-only).
* Missing binaries/platforms surface as :class:`CommandUnavailable`; callers
  treat that as "cannot verify" and must fail closed.
"""

from __future__ import annotations

import os
import subprocess
from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Callable, Optional, Sequence

__all__ = [
    "CommandError",
    "CommandFailed",
    "CommandNotAllowed",
    "CommandResult",
    "CommandRunner",
    "CommandUnavailable",
    "LinuxCommandRunner",
]

DEFAULT_TIMEOUT_S = 10.0

#: The only executables this package may ever invoke.  Each of them is a
#: read-only probe on Debian 13 / util-linux (``lsof`` ships in its own
#: package and is likewise a read-only open-file probe; SPR2-A2-01 allowlist
#: extension — Linux-only, see ``storage/eject.py``).  Anything else — in
#: particular every mutating tool (mount, umount, eject, mkfs, dd, …) — is
#: rejected before any process is spawned.
READONLY_BINARIES = frozenset({"lsblk", "blkid", "findmnt", "lsof"})


class CommandError(Exception):
    """Base class for adapter failures."""


class CommandNotAllowed(CommandError):
    """The requested command is outside the read-only allowlist."""


class CommandUnavailable(CommandError):
    """The command binary is not present/executable on this platform."""


class CommandFailed(CommandError):
    """The command ran but failed (timeout or unexpected OS-level error)."""


@dataclass(frozen=True)
class CommandResult:
    """Result of one adapter command invocation."""

    argv: tuple
    exit_code: int
    stdout: str
    stderr: str

    @property
    def ok(self) -> bool:
        return self.exit_code == 0


Executor = Callable[[tuple, float], CommandResult]
"""Signature of the low-level executor (injectable for hermetic tests)."""


class CommandRunner(ABC):
    """Interface used by all storage logic to run OS commands.

    Implementations must be read-only: they may only probe the system.  The
    storage core never issues mutating commands, so no such command exists in
    any adapter implementation of this package.
    """

    @abstractmethod
    def run(self, argv: Sequence[str], *, timeout_s: float = DEFAULT_TIMEOUT_S) -> CommandResult:
        """Run ``argv`` and return its captured result.

        Raises :class:`CommandNotAllowed` for non-allowlisted commands and
        :class:`CommandUnavailable` when the binary cannot be executed.
        """


def _default_executor(argv: tuple, timeout_s: float) -> CommandResult:
    """Real subprocess executor (production path; injectable in tests)."""
    try:
        proc = subprocess.run(
            list(argv),
            capture_output=True,
            text=True,
            timeout=timeout_s,
            check=False,
        )
    except FileNotFoundError as exc:
        raise CommandUnavailable(f"command not found: {argv[0]} ({exc})") from exc
    except PermissionError as exc:
        raise CommandUnavailable(f"command not executable: {argv[0]} ({exc})") from exc
    except subprocess.TimeoutExpired as exc:
        raise CommandFailed(f"command timed out after {timeout_s}s: {argv[0]}") from exc
    except OSError as exc:
        raise CommandFailed(f"command failed to run: {argv[0]} ({exc})") from exc
    return CommandResult(
        argv=tuple(argv),
        exit_code=proc.returncode,
        stdout=proc.stdout or "",
        stderr=proc.stderr or "",
    )


class LinuxCommandRunner(CommandRunner):
    """Read-only command runner for the Debian 13 target (and probe-able hosts).

    Safety properties:

    1. Only :data:`READONLY_BINARIES` may be executed, by bare name only
       (absolute paths are rejected so ``/bin/mount`` can never slip through).
    2. A missing binary raises :class:`CommandUnavailable` — callers must fail
       closed rather than assume anything about the system.
    """

    def __init__(self, executor: Optional[Executor] = None) -> None:
        self._executor = _default_executor if executor is None else executor

    def run(self, argv: Sequence[str], *, timeout_s: float = DEFAULT_TIMEOUT_S) -> CommandResult:
        if not argv:
            raise CommandNotAllowed("empty command")
        argv_t = tuple(str(a) for a in argv)
        first = argv_t[0]
        if os.path.basename(first) not in READONLY_BINARIES:
            raise CommandNotAllowed(
                f"command not in read-only allowlist: {first!r} "
                f"(allowed: {sorted(READONLY_BINARIES)})"
            )
        if os.path.dirname(first):
            # Bare names only: forbid absolute paths such as /bin/mount or
            # ./blkid that could bypass the allowlist check above.
            raise CommandNotAllowed(
                f"command must be invoked by bare name, not a path: {first!r}"
            )
        for arg in argv_t[1:]:
            if not arg:
                raise CommandNotAllowed("empty command argument")
        try:
            return self._executor(argv_t, float(timeout_s))
        except CommandError:
            raise
        except FileNotFoundError as exc:
            # Applies to injected executors too: keep the contract uniform.
            raise CommandUnavailable(f"command not found: {first} ({exc})") from exc
        except PermissionError as exc:
            raise CommandUnavailable(f"command not executable: {first} ({exc})") from exc
        except subprocess.TimeoutExpired as exc:
            raise CommandFailed(f"command timed out after {timeout_s}s: {first}") from exc
        except OSError as exc:
            raise CommandFailed(f"command failed to run: {first} ({exc})") from exc
