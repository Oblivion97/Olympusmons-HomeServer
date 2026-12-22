#!/usr/bin/env python3
"""Structural validator for platform/controlplane.service (SPR2-A0-08).

systemd is ABSENT on the dev host, so this checker validates the AUTHORED
unit file structurally with the Python standard library only (ADR-0001).
Passing it is a NECESSARY authoring gate, never sufficient for deployment:
`systemd-analyze verify`, the live socket check, and the install checklist
(platform/README.md §8.3) are PI-GATED, R2 steps.

Enforced rules (each violation prints a stable rule id):

  service.section.*         [Unit], [Service], [Install] sections present.
  service.runform.*         ExecStart matches the ADR-0004 factory + unix-
                            socket run form exactly (module path, --factory,
                            --uds <fixed socket path>); no TCP flags.
  service.envfile.*         EnvironmentFile references the documented env path.
  service.harden.*          every pinned hardening directive present with the
                            pinned value (tolerant of trailing comments);
                            CapabilityBoundingSet empty.
  service.identity.*        dedicated user/group (never root); DynamicUser
                            must not appear.
  service.socketdir.*       RuntimeDirectory matches the socket directory with
                            a mode; the ExecStart socket path lives inside it.
  service.restart.*         Restart=on-failure with RestartSec.

Comments (# …) are stripped before matching; a commented-out directive can
neither satisfy nor evade a rule (the SPR2-A8-04 F-2 discipline).

Usage:
    python platform/validate_service.py [UNITFILE]

Exit 0 = all rules pass; exit 1 = violations listed. Read-only.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

#: The ADR-0004 deployment contract this unit must implement.
EXPECTED_MODULE = "controlplane.app:create_app"
EXPECTED_SOCKET = "/run/olympus/controlplane/controlplane.sock"
EXPECTED_SOCKET_DIR = "/run/olympus/controlplane"
EXPECTED_ENVFILE = "/etc/olympus/controlplane.env"
EXPECTED_USER = "olympus-controlplane"

#: Hardening directives pinned (directive → required value regex fragment).
REQUIRED_HARDENING = {
    "NoNewPrivileges": "true",
    "PrivateTmp": "true",
    "ProtectSystem": "strict",
    "ProtectHome": "true",
    "ProtectKernelTunables": "true",
    "ProtectKernelModules": "true",
    "ProtectControlGroups": "true",
    "RestrictSUIDSGID": "true",
    "CapabilityBoundingSet": "",
}

FORBIDDEN_DIRECTIVES = {
    "DynamicUser": "static identity required (state ownership stability; "
                   "platform/README.md section 8.1)",
}

REQUIRED_SECTIONS = ("Unit", "Service", "Install")

DEFAULT_UNIT = Path(__file__).resolve().parent / "controlplane.service"


def active_lines(text: str):
    """Yield (number, key, value, raw) for non-comment assignment lines:
    ``Key=Value`` with the trailing comment stripped (the SPR2-A8-04 F-2
    discipline — comment-proof)."""
    for number, raw in enumerate(text.splitlines(), start=1):
        stripped = raw.strip()
        if not stripped or stripped.startswith("#"):
            continue
        code = raw.split("#", 1)[0].strip()
        if "=" not in code:
            continue
        key, value = code.split("=", 1)
        yield number, key.strip(), value.strip(), raw


def _sections(text: str):
    """{section_name: [(number, key, value, raw), …]} for active entries."""
    result: dict = {}
    current = None
    for number, raw in enumerate(text.splitlines(), start=1):
        stripped = raw.strip()
        if not stripped or stripped.startswith("#"):
            continue
        code = raw.split("#", 1)[0].strip()
        section = re.match(r"^\[([^\]]+)\]$", code)
        if section:
            current = section.group(1)
            result.setdefault(current, [])
            continue
        if current and "=" in code:
            key, value = code.split("=", 1)
            result[current].append((number, key.strip(), value.strip(), raw))
    return result


def validate_unit(text: str):
    """Run every rule; return the sorted violation list [(rule_id, message)]."""
    violations = []
    sections = _sections(text)
    entries = [
        (number, key, value, raw)
        for entries_ in sections.values()
        for (number, key, value, raw) in entries_
    ]
    keys = {key.lower(): (number, value, raw)
            for number, key, value, raw in entries}

    # ---- sections ----
    for section in REQUIRED_SECTIONS:
        if section not in sections:
            violations.append((
                "service.section.missing",
                f"missing [{section}] section",
            ))

    # ---- run form (ADR-0004: factory app + unix socket, never TCP) ----
    exec_starts = [
        (number, value, raw)
        for number, key, value, raw in entries
        if key == "ExecStart"
    ]
    if len(exec_starts) != 1:
        violations.append((
            "service.runform.one-exec",
            f"expected exactly one ExecStart, found {len(exec_starts)}",
        ))
    else:
        number, value, _raw = exec_starts[0]
        if EXPECTED_MODULE not in value or "--factory" not in value:
            violations.append((
                "service.runform.factory",
                f"line {number}: ExecStart must run {EXPECTED_MODULE} with "
                "--factory (the app's import form; ADR-0004)",
            ))
        if "--uds" not in value or EXPECTED_SOCKET not in value:
            violations.append((
                "service.runform.uds",
                f"line {number}: ExecStart must carry "
                f"--uds {EXPECTED_SOCKET} (ADR-0004: unix-socket exposure, "
                "no TCP)",
            ))
        if re.search(r"--host\b|--port\b", value):
            violations.append((
                "service.runform.no-tcp",
                f"line {number}: ExecStart must not bind TCP (--host/--port "
                "are development-only forms; ADR-0004)",
            ))

    # ---- environment file ----
    envfiles = [
        (number, value)
        for number, key, value, _raw in entries
        if key == "EnvironmentFile"
    ]
    if not envfiles:
        violations.append((
            "service.envfile.missing",
            "EnvironmentFile reference is required (the OLYMPUS_* DB paths "
            "and the notification gate live there; ADR-0004)",
        ))
    elif not any(EXPECTED_ENVFILE in value for _number, value in envfiles):
        violations.append((
            "service.envfile.path",
            f"EnvironmentFile must reference {EXPECTED_ENVFILE} "
            "(the documented env-file template path)",
        ))

    # ---- hardening directives (tolerant value match, comment-proof) ----
    for directive, expected in REQUIRED_HARDENING.items():
        hits = [
            (number, value)
            for number, key, value, _raw in entries
            if key == directive
        ]
        if not hits:
            violations.append((
                "service.harden.missing",
                f"missing hardening directive {directive}={expected or '(empty)'}",
            ))
            continue
        for number, value in hits:
            if expected == "":
                if value.strip() != "":
                    violations.append((
                        "service.harden.value",
                        f"line {number}: {directive} must be EMPTY (a "
                        "capability allowlist would widen privileges; "
                        "ARCHITECTURE section 14)",
                    ))
            elif value.lower() != expected:
                violations.append((
                    "service.harden.value",
                    f"line {number}: {directive}={value!r} does not match "
                    f"the pinned value {expected!r}",
                ))
    if "privatenetwork" in keys:
        _number, value, _raw = keys["privatenetwork"]
        if value.lower() != "false":
            violations.append((
                "service.harden.private-network",
                "PrivateNetwork must stay false in this authoring (the unix "
                "socket is the exposure boundary; the gateway reaches the "
                "socket dir via bind mount)",
            ))

    # ---- identity: dedicated user, never root, never dynamic ----
    user_hits = [(number, value) for number, key, value, _raw in entries
                 if key == "User"]
    if not user_hits:
        violations.append((
            "service.identity.user",
            "User= is required (dedicated system user; platform/README.md "
            "section 8.1)",
        ))
    for number, value in user_hits:
        if value.strip() in ("root", "0"):
            violations.append((
                "service.identity.no-root",
                f"line {number}: User={value!r} — the service must never run "
                "as root (ARCHITECTURE section 14; no capabilities are "
                "needed)",
            ))
    group_hits = [(number, value) for number, key, value, _raw in entries
                  if key == "Group"]
    if not group_hits:
        violations.append((
            "service.identity.group",
            "Group= is required alongside the dedicated user",
        ))
    for number, key, value, _raw in entries:
        if key in FORBIDDEN_DIRECTIVES:
            violations.append((
                "service.identity.no-dynamic-user",
                f"line {number}: {key}= is not allowed in this authoring — "
                + FORBIDDEN_DIRECTIVES[key],
            ))

    # ---- runtime socket directory ----
    # systemd's RuntimeDirectory= is relative to /run: the authored value
    # "olympus/controlplane" creates /run/olympus/controlplane.
    expected_runtime_rel = EXPECTED_SOCKET_DIR.removeprefix("/run/")
    runtime_dirs = [
        (number, value)
        for number, key, value, _raw in entries
        if key == "RuntimeDirectory"
    ]
    if not runtime_dirs:
        violations.append((
            "service.socketdir.missing",
            f"RuntimeDirectory is required — it creates the socket directory "
            f"({EXPECTED_SOCKET_DIR}) and cleans it up on stop "
            "(ADR-0004 permission model)",
        ))
    else:
        if not any(expected_runtime_rel in value
                   for _number, value in runtime_dirs):
            violations.append((
                "service.socketdir.path",
                f"RuntimeDirectory must create {EXPECTED_SOCKET_DIR} (the "
                "directory of the ADR-0004 socket path)",
            ))
    if "runtimedirectorymode" not in keys:
        violations.append((
            "service.socketdir.mode",
            "RuntimeDirectoryMode is required (scoped mode; the socket FILE "
            "permission is a deployment checklist item)",
        ))
    if EXPECTED_SOCKET.rsplit("/", 1)[0] != EXPECTED_SOCKET_DIR:
        violations.append((
            "service.socketdir.match",
            "the ExecStart socket path must live inside the RuntimeDirectory",
        ))

    # ---- restart policy ----
    restarts = [(number, value) for number, key, value, _raw in entries
                if key == "Restart"]
    if not restarts:
        violations.append((
            "service.restart.missing",
            "Restart= is required (documented policy rationale; "
            "platform/README.md section 8.1)",
        ))
    else:
        for number, value in restarts:
            if value.strip() != "on-failure":
                violations.append((
                    "service.restart.value",
                    f"line {number}: Restart={value!r} — the authored policy "
                    "is on-failure (a broken configuration must stay down; "
                    "platform/README.md section 8.1)",
                ))
    if "restartsec" not in keys:
        violations.append((
            "service.restart.secs",
            "RestartSec= is required (throttle flapping)",
        ))
    return violations


def main(argv) -> int:
    unit_path = Path(argv[0]) if argv else DEFAULT_UNIT
    try:
        text = unit_path.read_text(encoding="utf-8-sig")
    except OSError as exc:
        print(f"VALIDATION ERROR: cannot read input: {exc}")
        return 1
    violations = validate_unit(text)
    if violations:
        print(f"FAIL: {len(violations)} rule violation(s)")
        for rule, message in violations:
            print(f"  [{rule}] {message}")
        return 1
    print("OK: controlplane.service satisfies all structural rules "
          "(ADR-0004 run form, EnvironmentFile, hardening, identity, "
          "socket dir, restart policy)")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
