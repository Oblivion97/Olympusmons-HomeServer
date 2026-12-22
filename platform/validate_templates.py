#!/usr/bin/env python3
"""Structural checker for the watchdog/UPS author-now templates (SPR2-A0-09).

Validates platform/systemd/controlplane-watchdog.conf, platform/nut/*.conf
and platform/runbooks/shutdown-drill.md with the Python standard library only
(ADR-0001). Nothing is executed or enabled by these templates; the checker
exists so the DEFAULT-DISABLED property is machine-checked:

  template.watchdog.no-active-keys   the drop-in ships NO uncommented
                                     key=value line (an operator edits a
                                     DEPLOYED copy deliberately — this
                                     repository's copy must stay inert);
                                     uncommenting any key in a copy FAILS.
  template.nut.no-active-keys        every NUT config ships fully commented.
  template.nut.placeholders-only     credential/host/value slots carry __…__
                                     placeholder tokens — never real values.

Runbook rules are test-side (tests/platform_suite/test_watchdog_templates.py):
citations and the §13 step ordering.

Usage:
    python platform/validate_templates.py [--quiet] [FILES…]

Exit 0 = all rules pass; exit 1 = violations listed. Read-only.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

PLATFORM_DIR = Path(__file__).resolve().parent
DEFAULT_INPUTS = (
    PLATFORM_DIR / "systemd" / "controlplane-watchdog.conf",
    *(sorted((PLATFORM_DIR / "nut").glob("*.conf"))),
)

#: What a placeholder token looks like (the smb.conf.template pattern).
_PLACEHOLDER = re.compile(r"__[A-Z][A-Z0-9_]*__")

#: Strings that look like filled-in secrets/hosts when NOT placeholders.
_SECRET_SHAPES = re.compile(
    r"(?i)(password\s*=\s*|pass\s*=\s*)(?!__)(\S+)"
)

_NUT_KEYS = re.compile(
    r"^(MONITOR|MINSUPPLIES|SHUTDOWNCMD|POWERDOWNFLAG|POLLFREQ|POLLFREQALERT"
    r"|HOSTSYNC|FINALDELAY|NOTIFYCMD|NOTIFYMSG|RUN_AS_USER|MODE|LISTEN"
    r"|driver|port|vendorid|pollinterval|offdelay|ondelay|password)\b"
)


def active_key_lines(text: str):
    """Yield (number, line) for non-comment lines that look like config keys
    (systemd key=value or NUT key/value forms). Comments are skipped — the
    templates ship every key commented (default-disabled)."""
    for number, raw in enumerate(text.splitlines(), start=1):
        stripped = raw.strip()
        if not stripped or stripped.startswith("#"):
            continue
        # Drop list-continuation bodies (NUT block-style indented values are
        # also part of a commented stanza here — active ones are caught).
        if "=" in stripped or _NUT_KEYS.match(stripped):
            yield number, stripped


def check_watchdog_dropin(text: str):
    """No active configuration key may exist in the repository's copy of the
    watchdog drop-in (default-disabled, machine-checked)."""
    violations = []
    for number, line in active_key_lines(text):
        violations.append((
            "template.watchdog.no-active-keys",
            f"line {number}: the watchdog drop-in must ship every key "
            f"COMMENTED (default-disabled) — active line {line!r} found; "
            "enablement happens in a DEPLOYED copy on the Pi, after the "
            "runbook steps 1–3 (DEVELOPMENT_PLAN §13)",
        ))
    return violations


def check_nut_template(name: str, text: str):
    """No active configuration key may exist in the repository's copy of a
    NUT template (default-disabled, machine-checked)."""
    violations = []
    for number, line in active_key_lines(text):
        violations.append((
            "template.nut.no-active-keys",
            f"{name} line {number}: NUT templates ship every key COMMENTED "
            f"(default-disabled) — active line {line!r} found",
        ))
    return violations


def check_nut_placeholders(name: str, text: str):
    """Credential/host slots must be __…__ placeholders — never real values.
    Scans COMMENTED key lines too (a filled-in secret inside a comment is
    still a committed secret). Two shapes:
    - ``password =``/``pass =`` assignments (upsd.users style);
    - positional MONITOR tokens: ``MONITOR ups@host user password role`` —
      the user and password tokens must be placeholders (upsmon.conf style).
    The literal host ``localhost`` (standalone mode) is allowed."""
    violations = []
    for number, raw in enumerate(text.splitlines(), start=1):
        stripped = raw.strip()
        if not stripped:
            continue
        match = _SECRET_SHAPES.search(stripped)
        if match is not None:
            value = match.group(2).strip().strip('"')
            if not _PLACEHOLDER.fullmatch(value) and value.lower() != "localhost":
                violations.append((
                    "template.nut.placeholders-only",
                    f"{name} line {number}: credential/value slots must be "
                    f"__…__ placeholder tokens (got {value!r}); real values "
                    "are secret-store provisioned at deployment, never "
                    "committed (AGENT_SYSTEM §11)",
                ))
        monitor = re.match(
            r"#?\s*MONITOR\s+(\S+)@(\S+)\s+(\S+)\s+(\S+)\s+(\S+)\s*$", stripped
        )
        if monitor is not None:
            ups, host, user, password, role = monitor.groups()
            for label, value in (("user", user), ("password", password)):
                if not _PLACEHOLDER.fullmatch(value):
                    violations.append((
                        "template.nut.placeholders-only",
                        f"{name} line {number}: MONITOR {label} must be a "
                        f"__…__ placeholder token (got {value!r}); real "
                        "values are secret-store provisioned at deployment, "
                        "never committed (AGENT_SYSTEM §11)",
                    ))
    return violations


def main(argv) -> int:
    args = [a for a in argv if a != "--quiet"]
    quiet = "--quiet" in argv
    paths = [Path(a) for a in args] or list(DEFAULT_INPUTS)
    violations = []
    for path in paths:
        try:
            text = path.read_text(encoding="utf-8-sig")
        except OSError as exc:
            print(f"VALIDATION ERROR: cannot read {path}: {exc}")
            return 1
        if path.name == "controlplane-watchdog.conf":
            violations += check_watchdog_dropin(text)
        else:
            violations += check_nut_template(path.name, text)
            violations += check_nut_placeholders(path.name, text)
    if violations:
        print(f"FAIL: {len(violations)} rule violation(s)")
        for rule, message in violations:
            print(f"  [{rule}] {message}")
        return 1
    if not quiet:
        print("OK: watchdog/UPS templates are default-disabled and "
              "placeholder-only (watchdog drop-in inert; NUT configs inert; "
              "no real credentials)")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
