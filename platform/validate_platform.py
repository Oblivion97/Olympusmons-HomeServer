#!/usr/bin/env python3
"""Structural validator for the Olympus Mons platform group (SPR2-A0-02).

Caddy is ABSENT on the dev host, so this checker validates the AUTHORED
ARTIFACTS structurally — platform/compose.yaml and platform/Caddyfile.template
— with the Python standard library only (ADR-0001). Passing this checker is a
NECESSARY authoring gate, never sufficient for deployment: `caddy validate
--config`, `docker compose config`, and a live routing check are PI-GATED
deployment steps (platform/README.md).

Enforced rules (each violation prints a stable rule id):

  compose.pin.*            image pinned to library/caddy:2.11.9-alpine with the
                           re-verified manifest-list digest; no :latest; header
                           documents the arm64 per-arch digest.
  compose.expose.*         every published port defaults to the HOST LOOPBACK
                           (tunnel-only, ARCHITECTURE §14); no 0.0.0.0/empty
                           host bind; no network_mode: host; no privileged
                           mode; no Docker socket mount.
  compose.harden.*         restart policy, healthcheck, logging caps, memory/
                           CPU limits, no-new-privileges, cap_drop ALL.
  caddy.tls.*              auto_https off (TLS is a deployment-phase R3 lane);
                           any TLS/443/https artifact must carry the
                           "TLS-LANE (R3)" marker on the same or previous line.
  caddy.auth.*             no active basic_auth (deployment enables it from the
                           secret store, never from this repository).
  caddy.admin/bind.*       Caddy admin endpoint and any bind directive must be
                           loopback-only.
  caddy.route.*            Seerr keeps its standalone port 5055 (standalone
                           pattern present as a comment; NO active /seerr
                           subpath route); /api/v1/* and /healthz routed.
  caddy.sites.*            no wildcard site header (no `*`, no `*.domain`).

Usage:
    python platform/validate_platform.py               # validate authored files
    python platform/validate_platform.py FILE [FILE…]  # validate copies (tests)

Exit 0 = all rules pass; exit 1 = violations listed. Read-only.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

# --- re-verified at authoring, 2026-12-20 (Docker Hub registry API; see the
# compose header for the URL and the survey-correction note) -----------------
EXPECTED_IMAGE = "library/caddy:2.11.9-alpine"
EXPECTED_MANIFEST_DIGEST = (
    "003a97808e781aa9f7e75cc2f43d34d461099031faf5e20faefb9f61126836f0"
)
EXPECTED_ARM64_DIGEST = (
    "9ee998103a2bc0d4392bbe9738b4069da1562d6920b3cd8088cfd098a8270120"
)

#: Marker that must accompany any TLS/443/https artifact in the Caddyfile.
TLS_LANE_MARKER = "TLS-LANE (R3)"

#: Caps the authoring may grant (container binds :80 internally).
ALLOWED_CAPS = {"NET_BIND_SERVICE"}

SEERR_PORT = "5055"

_HEX64 = re.compile(r"^[0-9a-f]{64}$")

# ---------------------------------------------------------------------------
# Text helpers
# ---------------------------------------------------------------------------


def active_lines(text: str):
    """Yield (number, code, raw) for non-blank, non-comment lines with the
    trailing comment stripped from ``code`` (naive: '#' inside quotes is
    treated as a comment start — none of the authored values contain '#')."""
    for number, raw in enumerate(text.splitlines(), start=1):
        stripped = raw.strip()
        if not stripped or stripped.startswith("#"):
            continue
        code = raw.split("#", 1)[0].rstrip()
        if not code.strip():
            continue
        yield number, code, raw


def _block_lines(text: str, key: str):
    """Yield (number, raw) for the list entries of a top-level `key:` block
    inside the `services:` tree (simple two-space-indented YAML scan — the
    compose file is authored, small and regular; full YAML validation is a
    Pi-gated `docker compose config` step)."""
    lines = text.splitlines()
    in_block = False
    base_indent = None
    for number, raw in enumerate(lines, start=1):
        stripped = raw.strip()
        indent = len(raw) - len(raw.lstrip(" "))
        if stripped.startswith("#") or not stripped:
            continue
        if in_block:
            if indent <= base_indent:
                in_block = False  # block ended (dedent)
            elif stripped.startswith("- "):
                yield number, raw
        if not in_block and stripped == f"{key}:":
            in_block = True
            base_indent = indent


# ---------------------------------------------------------------------------
# compose.yaml checks
# ---------------------------------------------------------------------------


def check_compose_pin(text: str):
    """Rule ids: compose.pin.image, compose.pin.digest, compose.pin.no-latest,
    compose.pin.header-arm64."""
    violations = []
    image_lines = [
        (number, code.strip())
        for number, code, _raw in active_lines(text)
        if code.strip().startswith("image:")
    ]
    if len(image_lines) != 1:
        violations.append((
            "compose.pin.image",
            f"expected exactly one image: line, found {len(image_lines)}",
        ))
        return violations
    _number, image = image_lines[0]
    image_value = image.split("image:", 1)[1].strip()
    match = re.match(r"^(\S+)@sha256:([0-9a-f]{64})$", image_value)
    if match is None:
        violations.append((
            "compose.pin.digest",
            f"image is not tag+digest pinned: {image_value!r} "
            "(expected 'library/caddy:2.11.9-alpine@sha256:<64 hex>')",
        ))
        return violations
    repository_tag, digest = match.groups()
    if repository_tag != EXPECTED_IMAGE:
        violations.append((
            "compose.pin.image",
            f"unexpected image {repository_tag!r}; expected {EXPECTED_IMAGE!r}",
        ))
    if digest != EXPECTED_MANIFEST_DIGEST:
        violations.append((
            "compose.pin.digest",
            f"manifest digest {digest} does not match the re-verified pin "
            f"{EXPECTED_MANIFEST_DIGEST} (re-verify via the registry API "
            "before changing it)",
        ))
    latest_hits = [
        f"line {number}"
        for number, code, _raw in active_lines(text)
        if ":latest" in code
    ]
    if latest_hits:
        violations.append((
            "compose.pin.no-latest",
            "':latest' must never appear (survey section 3 pinning "
            f"discipline) — active lines: {', '.join(latest_hits)}",
        ))
    if EXPECTED_ARM64_DIGEST not in text:
        violations.append((
            "compose.pin.header-arm64",
            "header must document the linux/arm64 per-arch digest "
            f"{EXPECTED_ARM64_DIGEST}",
        ))
    return violations


def check_compose_loopback_ports(text: str):
    """Rule id: compose.expose.loopback-ports. Every published port must bind
    the HOST LOOPBACK by default: either a literal 127.0.0.1 host part or a
    ${VAR:-127.0.0.1} expansion default. No 0.0.0.0, no ::, no empty host
    part (which binds all interfaces)."""
    violations = []
    # Host part: a leading ${VAR:-default} expansion OR a literal address,
    # before the first port separator outside an expansion.
    host_pattern = re.compile(
        r"^(?P<host>\$\{[A-Za-z_][A-Za-z0-9_]*:-(?P<default>[^}]*)\}"
        r"|127\.0\.0\.1|\[::1\]):"
    )
    for number, raw in _block_lines(text, "ports"):
        entry = raw.strip()[2:].strip().strip('"').strip("'")
        if not entry:
            continue
        match = host_pattern.match(entry)
        if match is None:
            violations.append((
                "compose.expose.loopback-ports",
                f"line {number}: published port does not bind the host "
                f"loopback (entry {entry!r})",
            ))
            continue
        default = match.group("default")
        if default is not None and default != "127.0.0.1":
            violations.append((
                "compose.expose.loopback-ports",
                f"line {number}: published-port default {default!r} is not "
                "the host loopback (tunnel-only default, ARCHITECTURE "
                "section 14; widening is R3)",
            ))
    return violations


def check_compose_hardening(text: str):
    """Rule ids: compose.expose.no-host-network, compose.expose.no-privileged,
    compose.expose.no-docker-socket, compose.harden.restart, compose.harden.
    healthcheck, compose.harden.logging, compose.harden.limits,
    compose.harden.no-new-privileges, compose.harden.caps."""
    violations = []

    def require(rule, needle, label):
        if needle not in text:
            violations.append((rule, f"missing {label}"))

    require("compose.harden.restart", "restart: unless-stopped",
            "restart: unless-stopped")
    require("compose.harden.healthcheck", "healthcheck:", "healthcheck block")
    require("compose.harden.healthcheck", "/healthz", "healthcheck /healthz probe")
    require("compose.harden.logging", "max-size:", "log rotation max-size")
    require("compose.harden.logging", "max-file:", "log rotation max-file")
    require("compose.harden.limits", "mem_limit:", "mem_limit")
    require("compose.harden.limits", "cpus:", "cpus limit")
    require("compose.harden.no-new-privileges", "no-new-privileges:true",
            "security_opt no-new-privileges")
    require("compose.harden.caps", "cap_drop:", "cap_drop: [ALL]")
    if "- ALL" not in text:
        violations.append((
            "compose.harden.caps",
            "cap_drop must include ALL (least privilege, ARCHITECTURE section 14)",
        ))

    active_text = "\n".join(code for _n, code, _raw in active_lines(text))
    if re.search(r"^\s*network_mode:\s*host\s*$", active_text, re.MULTILINE):
        violations.append((
            "compose.expose.no-host-network",
            "network_mode: host is not allowed in this authoring (the "
            "loopback control is the host-side ports bind)",
        ))
    if re.search(r"^\s*privileged:\s*true\s*$", active_text, re.MULTILINE):
        violations.append((
            "compose.expose.no-privileged",
            "privileged: true is not allowed (ARCHITECTURE section 14)",
        ))
    for number, code, _raw in active_lines(text):
        if "docker.sock" in code:
            violations.append((
                "compose.expose.no-docker-socket",
                f"line {number}: Docker socket must never be mounted "
                "(ARCHITECTURE section 14)",
            ))
    # precise cap_add scan: entries between cap_add: and the next key at same indent
    in_caps = False
    caps_indent = None
    for raw in text.splitlines():
        stripped = raw.strip()
        indent = len(raw) - len(raw.lstrip(" "))
        if stripped.startswith("#") or not stripped:
            continue
        if in_caps:
            if indent <= caps_indent:
                in_caps = False
            elif stripped.startswith("- "):
                cap = stripped[2:].strip()
                if cap not in ALLOWED_CAPS:
                    violations.append((
                        "compose.harden.caps",
                        f"cap_add entry {cap!r} is not in the allowed set "
                        f"{sorted(ALLOWED_CAPS)} (widening is a reviewed change)",
                    ))
        if stripped == "cap_add:":
            in_caps = True
            caps_indent = indent
    return violations


# ---------------------------------------------------------------------------
# Caddyfile.template checks
# ---------------------------------------------------------------------------


def _prev_marker(text_lines, index, marker):
    """True when ``marker`` sits on line ``index`` (0-based) or the line above."""
    joined = text_lines[index]
    if index > 0:
        joined += "\n" + text_lines[index - 1]
    return marker in joined


def check_caddyfile_tls(text: str):
    """Rule ids: caddy.tls.auto_https-off, caddy.tls.tls-lane-marker."""
    violations = []
    if not re.search(r"^\s*auto_https\s+off\s*$", text, re.MULTILINE):
        violations.append((
            "caddy.tls.auto_https-off",
            "global 'auto_https off' is required in this authoring (TLS is a "
            "deployment-phase R3 lane; see platform/README.md)",
        ))
    lines = text.splitlines()
    for number, code, raw in active_lines(text):
        stripped = code.strip()
        is_tls_artifact = (
            re.match(r"^https://", stripped)
            or re.match(r"^[\w.\-{}$:]*:?443\s*\{?$", stripped)
            or re.match(r"^tls\b", stripped)
        )
        if is_tls_artifact and TLS_LANE_MARKER not in raw:
            if not _prev_marker(lines, number - 1, TLS_LANE_MARKER):
                violations.append((
                    "caddy.tls.tls-lane-marker",
                    f"line {number}: TLS artifact {stripped!r} without the "
                    f"{TLS_LANE_MARKER!r} marker (same or previous line)",
                ))
    return violations


def check_caddyfile_auth_and_admin(text: str):
    """Rule ids: caddy.auth.no-active-basic_auth, caddy.admin.loopback,
    caddy.bind.loopback."""
    violations = []
    for number, code, _raw in active_lines(text):
        stripped = code.strip()
        if re.match(r"^basic_auth\b", stripped):
            violations.append((
                "caddy.auth.no-active-basic_auth",
                f"line {number}: basic_auth must ship commented (the hash "
                "comes from the deployment secret store, never this repo)",
            ))
        admin = re.match(r"^admin\s+(\S+)", stripped)
        if admin:
            if "127.0.0.1" not in admin.group(1) and "[::1]" not in admin.group(1):
                violations.append((
                    "caddy.admin.loopback",
                    f"line {number}: Caddy admin endpoint must bind loopback, "
                    f"got {admin.group(1)!r}",
                ))
        bind = re.match(r"^bind\s+(.+)$", stripped)
        if bind:
            targets = bind.group(1).split()
            if any("0.0.0.0" in t or t == "*" for t in targets) or not any(
                "127.0.0.1" in t or "[::1]" in t for t in targets
            ):
                violations.append((
                    "caddy.bind.loopback",
                    f"line {number}: bind directives must be loopback-only "
                    f"(got {targets!r}); widening is R3",
                ))
    return violations


def check_caddyfile_routing(text: str):
    """Rule ids: caddy.route.seerr-standalone, caddy.route.no-seerr-subpath,
    caddy.route.api-upstream, caddy.route.openapi, caddy.route.healthz."""
    violations = []
    commented_text = "\n".join(
        raw for raw in text.splitlines() if raw.strip().startswith("#")
    )
    # Seerr standalone-port pattern must exist as the documented (commented)
    # pattern: standalone port 5055 + reverse_proxy, never a subpath route.
    if SEERR_PORT not in commented_text or "reverse_proxy" not in commented_text:
        violations.append((
            "caddy.route.seerr-standalone",
            f"commented Seerr standalone-port pattern (port {SEERR_PORT} + "
            "reverse_proxy) is missing (ARCHITECTURE §5; media/README §9)",
        ))
    for number, code, _raw in active_lines(text):
        if "/seerr" in code.lower():
            violations.append((
                "caddy.route.no-seerr-subpath",
                f"line {number}: active Seerr subpath routing is forbidden "
                "(subpath/BASE_URL support unverified; standalone port "
                f"{SEERR_PORT} per ARCHITECTURE §5)",
            ))
    for rule, needle, label in (
        ("caddy.route.api-upstream", "handle /api/v1/*", "/api/v1/* route"),
        ("caddy.route.api-upstream", "reverse_proxy {$CONTROLPLANE_UPSTREAM",
         "controlplane upstream"),
        ("caddy.route.openapi", "handle /openapi.json", "/openapi.json route"),
        ("caddy.route.healthz", "handle /healthz", "/healthz route"),
    ):
        if needle not in text:
            violations.append((rule, f"missing {label}"))
    return violations


def check_caddyfile_sites(text: str):
    """Rule id: caddy.sites.no-wildcard — no active site header may use a
    wildcard (`*` or `*.domain`). Site headers are non-indented, non-comment
    lines ending in '{' with content before the brace."""
    violations = []
    for number, raw in enumerate(text.splitlines(), start=1):
        if raw.startswith(("#", " ", "\t")) or not raw.strip():
            continue
        header = raw.split("#", 1)[0].strip()
        if not header.endswith("{") or header == "{":
            continue
        address = header[:-1].strip()
        if "*" in address:
            violations.append((
                "caddy.sites.no-wildcard",
                f"line {number}: wildcard site address {address!r} is not "
                "allowed (explicit hosts only; exposure widening is R3)",
            ))
    return violations


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

DEFAULT_COMPOSE = Path(__file__).resolve().parent / "compose.yaml"
DEFAULT_CADDYFILE = Path(__file__).resolve().parent / "Caddyfile.template"


def validate(compose_text: str, caddyfile_text: str):
    """Run every rule; return the sorted violation list [(rule_id, message)]."""
    violations = []
    violations += check_compose_pin(compose_text)
    violations += check_compose_loopback_ports(compose_text)
    violations += check_compose_hardening(compose_text)
    violations += check_caddyfile_tls(caddyfile_text)
    violations += check_caddyfile_auth_and_admin(caddyfile_text)
    violations += check_caddyfile_routing(caddyfile_text)
    violations += check_caddyfile_sites(caddyfile_text)
    return sorted(violations)


def main(argv) -> int:
    args = list(argv)
    compose_path = Path(args[0]) if args else DEFAULT_COMPOSE
    caddy_path = Path(args[1]) if len(args) > 1 else DEFAULT_CADDYFILE
    try:
        compose_text = compose_path.read_text(encoding="utf-8")
        caddy_text = caddy_path.read_text(encoding="utf-8")
    except OSError as exc:
        print(f"VALIDATION ERROR: cannot read inputs: {exc}")
        return 1
    violations = validate(compose_text, caddy_text)
    if violations:
        print(f"FAIL: {len(violations)} rule violation(s)")
        for rule, message in violations:
            print(f"  [{rule}] {message}")
        return 1
    print("OK: platform authoring satisfies all structural rules "
          "(compose pin/exposure/hardening; Caddyfile TLS/auth/routing)")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
