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
                           mode; no Docker socket mount; no host.docker.
                           internal/host-gateway path (dissolved by ADR-0004);
                           the control-plane UNIX socket DIRECTORY is
                           bind-mounted (ADR-0004: the upstream contract's
                           compose half — no TCP path exists) with YAML style
                           normalized (read_only/readOnly in any letter case,
                           quoted scalars, trailing slashes — L-3).
  compose.harden.*         restart policy, healthcheck, logging caps, memory/
                           CPU limits, no-new-privileges, cap_drop ALL;
                           cap_add/cap_drop entries are checked in BOTH YAML
                           styles (block lists and flow-style `[…]` brackets,
                           L-1).
  caddy.tls.*              auto_https off (TLS is a deployment-phase R3 lane);
                           any TLS/443/https artifact must carry the
                           "TLS-LANE (R3)" marker on the same or previous line.
  caddy.auth.*             no active basic_auth (deployment enables it from the
                           secret store, never from this repository).
  caddy.admin/bind.*       Caddy admin endpoint and any bind directive must be
                           loopback-only.
  caddy.route.*            the /api/v1 upstream is the ADR-0004 UNIX SOCKET
                           (`reverse_proxy unix/<socket>` — the control plane
                           has NO TCP port; host.docker.internal upstreams are
                           dissolved); the unix/TCP check is BLOCK-SCOPED and
                           multi-handle aware: every active handle block for a
                           controlplane route must carry the unix upstream and
                           no TCP upstream (L-2); Seerr keeps its standalone
                           port 5055 (standalone pattern present as a comment;
                           NO active /seerr subpath route); /openapi.json and
                           /healthz routed.
  caddy.sites.*            no wildcard site header (no `*`, no `*.domain`).

All hardening/routing/exposure presence checks run against ACTIVE lines only
(comments stripped) and block headers are matched tolerantly (F-2,
SPR2-A8-04): commenting a hardening or routing block out can neither satisfy
nor evade a rule. (One intentional raw-text check: `compose.pin.header-arm64`
requires the arm64 digest to be DOCUMENTED in the header — comment or
active — so documentation presence is judged on the raw text.)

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
    """Yield (number, raw) for the list entries of a `key:` block (simple
    two-space-indented YAML scan — the compose file is authored, small and
    regular; full YAML validation is a Pi-gated `docker compose config` step).
    Comment lines are skipped and the block header is matched against the
    COMMENT-STRIPPED line (F-2: `cap_add:  # note` must still count), so a
    commented-out header or entry can never satisfy a presence rule."""
    lines = text.splitlines()
    in_block = False
    base_indent = None
    for number, raw in enumerate(lines, start=1):
        stripped = raw.strip()
        indent = len(raw) - len(raw.lstrip(" "))
        if stripped.startswith("#") or not stripped:
            continue
        code = raw.split("#", 1)[0].strip()  # strip trailing comments (F-2)
        if in_block:
            if indent <= base_indent:
                in_block = False  # block ended (dedent)
            elif stripped.startswith("- "):
                yield number, raw
        if not in_block and code == f"{key}:":
            in_block = True
            base_indent = indent


def _volume_entry_groups(text: str):
    """Yield the joined comment-stripped text of each `- ` entry group inside
    the `volumes:` blocks (long-form mounts span several lines). A group starts
    at a `- ` entry and ends at the next `- ` entry or when the block dedents.
    Comment lines are skipped and every line is comment-stripped (F-2)."""
    groups = []
    in_block = False
    base_indent = None
    current = None
    for raw in text.splitlines():
        stripped = raw.strip()
        if not stripped or stripped.startswith("#"):
            continue
        indent = len(raw) - len(raw.lstrip(" "))
        code = raw.split("#", 1)[0].rstrip()
        cs = code.strip()
        if in_block:
            if cs.startswith("- "):
                if current is not None:
                    groups.append(current)
                current = cs
            elif indent <= base_indent:
                in_block = False
                if current is not None:
                    groups.append(current)
                    current = None
            elif current is not None:
                current += "\n" + cs
        if not in_block and cs == "volumes:":
            in_block = True
            base_indent = indent
            current = None
    if current is not None:
        groups.append(current)
    return groups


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
    compose.expose.no-docker-socket, compose.expose.no-host-gateway,
    compose.harden.restart, compose.harden.healthcheck, compose.harden.logging,
    compose.harden.limits, compose.harden.no-new-privileges,
    compose.harden.caps.

    F-2 (SPR2-A8-04): every presence check runs against ACTIVE lines only
    (full comment lines skipped, trailing comments stripped), and block
    headers are matched tolerantly (key present, any inline comment) — a
    commented-out hardening block can no longer satisfy (or evade) a rule."""
    violations = []
    # Comment-stripped active text: the ONLY substrate for presence checks.
    active_pairs = list(active_lines(text))
    active_text = "\n".join(code for _n, code, _raw in active_pairs)

    def require_active(rule, pattern, label):
        if not re.search(pattern, active_text, re.MULTILINE):
            violations.append((rule, f"missing {label}"))

    def require_key(rule, key, label):
        # Tolerant header match (F-2): the key must be ACTIVE — any value or
        # inline comment allowed, exact string not required.
        if not re.search(rf"^\s*{key}:", active_text, re.MULTILINE):
            violations.append((rule, f"missing {label} (key '{key}' not active)"))

    require_active(
        "compose.harden.restart", r"^\s*restart:\s*unless-stopped\s*(#.*)?$",
        "restart: unless-stopped (policy value is pinned)",
    )
    require_key("compose.harden.healthcheck", "healthcheck", "healthcheck block")
    require_active(
        "compose.harden.healthcheck", r"/healthz", "healthcheck /healthz probe",
    )
    require_active(
        "compose.harden.healthcheck", r"wget", "healthcheck probe command",
    )
    require_key("compose.harden.logging", "logging", "logging block")
    require_active(
        "compose.harden.logging", r"^\s*max-size:\s*\S", "log rotation max-size",
    )
    require_active(
        "compose.harden.logging", r"^\s*max-file:\s*\S", "log rotation max-file",
    )
    require_active(
        "compose.harden.limits", r"^\s*mem_limit:\s*\S", "mem_limit",
    )
    require_active(
        "compose.harden.limits", r"^\s*cpus:\s*\S", "cpus limit",
    )
    require_active(
        "compose.harden.no-new-privileges",
        r"^\s*-\s*no-new-privileges:true\s*(#.*)?$",
        "security_opt no-new-privileges",
    )
    require_key("compose.harden.caps", "cap_drop", "cap_drop block")
    require_key("compose.harden.caps", "cap_add", "cap_add block")

    # cap_drop entries (comment-stripped, BOTH YAML styles — L-1): ALL is
    # required. Flow style (`cap_drop: [ALL]`) is checked identically.
    drop_entries = _cap_entries(text, "cap_drop")
    if "ALL" not in drop_entries:
        violations.append((
            "compose.harden.caps",
            "cap_drop must include ALL (least privilege, ARCHITECTURE section 14)",
        ))

    # cap_add entries (comment-stripped, BOTH YAML styles — L-1): whitelist; a
    # trailing comment on the header or an entry, or a flow-style bracket,
    # cannot smuggle a capability past the scan (F-2 + L-1).
    add_entries = _cap_entries(text, "cap_add")
    for cap in add_entries:
        if cap not in ALLOWED_CAPS:
            violations.append((
                "compose.harden.caps",
                f"cap_add entry {cap!r} is not in the allowed set "
                f"{sorted(ALLOWED_CAPS)} (widening is a reviewed change)",
            ))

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
    for number, code, _raw in active_pairs:
        if "docker.sock" in code:
            violations.append((
                "compose.expose.no-docker-socket",
                f"line {number}: Docker socket must never be mounted "
                "(ARCHITECTURE section 14)",
            ))
        if "host.docker.internal" in code:
            # ADR-0004: the control plane is reached over its unix socket; the
            # host-gateway mechanism is dissolved (SPR2-A8-04 F-1).
            violations.append((
                "compose.expose.no-host-gateway",
                f"line {number}: host.docker.internal/host-gateway is "
                "dissolved by ADR-0004 (unix-socket upstream; no TCP path)",
            ))
    return violations


def _cap_entries(text: str, key: str):
    """All capability entries of a ``cap_add``/``cap_drop`` key, in BOTH YAML
    styles (L-1, SPR2-A8-07): block-style list entries (``- CAP``) and
    flow-style inline sequences (``cap_add: [SYS_ADMIN, NET_BIND_SERVICE]``,
    including a bracket followed by an inline comment). Entries are
    comment-stripped; flow-style with an empty bracket contributes nothing.
    """
    entries = []
    for _number, raw in _block_lines(text, key):
        entry = raw.split("#", 1)[0].strip()[2:].strip()
        if entry:
            entries.append(entry)
    for number, code, _raw in active_lines(text):
        match = re.match(rf"^\s*{re.escape(key)}\s*:\s*\[([^\]]*)\]", code)
        if match is None:
            continue
        content = match.group(1).split("#", 1)[0]
        for item in content.split(","):
            item = item.strip().strip('"').strip("'")
            if item:
                entries.append(item)
    return entries


def check_compose_controlplane_socket(text: str):
    """Rule id: compose.expose.controlplane-socket. The compose half of the
    ADR-0004 upstream contract: the control-plane UNIX socket DIRECTORY must
    be bind-mounted into the gateway container, at the directory holding the
    Caddyfile's socket path, with the source in the REQUIRED form (an unset
    value must fail the deployment — fail closed) and NOT read-only
    (connecting to a unix socket requires WRITE permission on the socket
    file). A missing mount would leave /api/v1 pointing at a socket that does
    not exist inside the container — a silent 502 the healthcheck cannot see
    (it only probes /healthz).

    L-3 (SPR2-A8-07): YAML style is NORMALIZED so it cannot evade the rule —
    the read-only key may be spelled ``read_only`` or ``readOnly`` in any
    letter case, the value may be quoted, and the target comparison strips
    quotes and trailing slashes."""
    violations = []
    socket_groups = [
        group for group in _volume_entry_groups(text)
        if "CONTROLPLANE_SOCKET_DIR" in group
    ]
    if not socket_groups:
        violations.append((
            "compose.expose.controlplane-socket",
            "the control-plane UNIX socket DIRECTORY must be bind-mounted "
            "(ADR-0004: reverse_proxy unix/<socket> needs the socket inside "
            "the container); declare a volumes: entry with source "
            "${CONTROLPLANE_SOCKET_DIR:?…}",
        ))
        return violations

    def normalized_target(group):
        """The group's target: value with the key case/spacing normalized and
        the scalar de-quoted and de-slashed (L-3)."""
        match = re.search(r"(?im)^\s*target\s*:\s*['\"]?([^'\"]+?)['\"]?\s*$",
                          group)
        if match is None:
            return None
        return match.group(1).strip().rstrip("/")

    if not any(
        normalized_target(group) == "/run/olympus/controlplane"
        for group in socket_groups
    ):
        violations.append((
            "compose.expose.controlplane-socket",
            "the socket directory must be mounted at /run/olympus/"
            "controlplane — the directory of the Caddyfile's "
            "CONTROLPLANE_SOCKET_PATH default (ADR-0004)",
        ))
    if not any("${CONTROLPLANE_SOCKET_DIR:?" in group
               for group in socket_groups):
        violations.append((
            "compose.expose.controlplane-socket",
            "CONTROLPLANE_SOCKET_DIR must use the required form "
            "${CONTROLPLANE_SOCKET_DIR:?…} (an unset value must fail the "
            "deployment instead of silently mounting nothing)",
        ))
    for group in socket_groups:
        # Any truthy read-only flag defeats the contract — in every spelling
        # and quoting style (L-3): read_only/readOnly, any letter case, bare
        # or quoted scalar. A falsy value (false/0/no) is compliant.
        for match in re.finditer(r"(?im)^\s*read_?only\s*:\s*(.+)$", group):
            value = match.group(1).split("#", 1)[0].strip().strip('"').strip("'")
            if value.lower() in ("true", "1", "yes", "y", "on"):
                violations.append((
                    "compose.expose.controlplane-socket",
                    "the socket-directory mount must NOT be read_only "
                    f"(found read-only flag {match.group(1).strip()!r}; "
                    "connecting to a unix socket requires WRITE permission "
                    "on the socket file; ADR-0004)",
                ))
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


#: The route matchers that MUST map to the ADR-0004 unix-socket upstream.
CONTROLPLANE_ROUTE_MATCHERS = ("/api/v1/*", "/openapi.json")


def _handle_blocks(text: str):
    """Yield (start_line, matcher, codes) for every ACTIVE Caddy ``handle``
    block (L-2, SPR2-A8-07): the block opens at a line matching
    ``handle <matcher> {`` and closes at the ``}`` at the SAME indent as the
    opener (the authored Caddyfile uses tabs; handle bodies are one level
    deeper). Comments and blank lines are skipped; every collected line is
    comment-stripped. Named matchers (``handle @name``) are out of scope —
    the required route form is pinned by the presence checks."""
    blocks = []
    lines = text.splitlines()
    open_stack = []  # (start_line, matcher, indent, codes)
    for number, raw in enumerate(lines, start=1):
        stripped = raw.strip()
        if not stripped or stripped.startswith("#"):
            continue
        code = raw.split("#", 1)[0].rstrip()
        cs = code.strip()
        indent = len(code) - len(code.lstrip())
        opener = re.match(r"^handle\s+(\S+)\s*\{$", cs)
        if opener:
            open_stack.append((number, opener.group(1), indent, []))
            continue
        if open_stack:
            if cs == "}" and indent == open_stack[-1][2]:
                start, matcher, _indent, codes = open_stack.pop()
                blocks.append((start, matcher, codes))
                continue
            open_stack[-1][3].append(cs)
    return blocks


def check_caddyfile_routing(text: str):
    """Rule ids: caddy.route.seerr-standalone, caddy.route.no-seerr-subpath,
    caddy.route.api-upstream, caddy.route.unix-socket, caddy.route.no-tcp-
    controlplane, caddy.route.openapi, caddy.route.healthz.

    F-2 (SPR2-A8-04): route presence is judged on ACTIVE lines only — a
    commented-out route block can no longer satisfy a presence rule.
    L-2 (SPR2-A8-07): the ADR-0004 unix check is BLOCK-SCOPED and
    multi-handle aware — EVERY active handle block matching a controlplane
    route matcher (``/api/v1/*``, ``/openapi.json``) must itself contain a
    ``reverse_proxy unix/<socket>`` upstream and must contain NO TCP upstream
    (any ``reverse_proxy`` that is not ``unix/`` inside such a block is a
    violation). A single-handle TCP swap can no longer hide behind the other
    handle's unix proxy."""
    violations = []
    active_pairs = list(active_lines(text))
    active_text = "\n".join(code for _n, code, _raw in active_pairs)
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
    for number, code, _raw in active_pairs:
        if "/seerr" in code.lower():
            violations.append((
                "caddy.route.no-seerr-subpath",
                f"line {number}: active Seerr subpath routing is forbidden "
                "(subpath/BASE_URL support unverified; standalone port "
                f"{SEERR_PORT} per ARCHITECTURE §5)",
            ))
    for rule, needle, label in (
        ("caddy.route.api-upstream", "handle /api/v1/*", "/api/v1/* route"),
        ("caddy.route.openapi", "handle /openapi.json", "/openapi.json route"),
        ("caddy.route.healthz", "handle /healthz", "/healthz route"),
    ):
        if needle not in active_text:
            violations.append((rule, f"missing {label} (active)"))
    # L-2: block-scoped, multi-handle-aware unix/TCP check per controlplane
    # route block (ADR-0004: the control plane has NO TCP port).
    blocks = _handle_blocks(text)
    controlplane_blocks = [
        (start, matcher, codes)
        for start, matcher, codes in blocks
        if matcher in CONTROLPLANE_ROUTE_MATCHERS
    ]
    for start, matcher, codes in controlplane_blocks:
        if not any(code.startswith("reverse_proxy unix/") for code in codes):
            violations.append((
                "caddy.route.unix-socket",
                f"handle {matcher} (line {start}) has no 'reverse_proxy "
                "unix/<socket>' upstream — the controlplane route MUST map "
                "to the ADR-0004 unix socket (no TCP port exists)",
            ))
        for offset, code in enumerate(codes):
            if code.startswith("reverse_proxy") and not code.startswith(
                "reverse_proxy unix/"
            ):
                violations.append((
                    "caddy.route.no-tcp-controlplane",
                    f"handle {matcher} (line {start + 1 + offset}) serves a "
                    f"controlplane route over TCP: {code!r} — dissolved by "
                    "ADR-0004 (unix-socket upstream only)",
                ))
    for number, code, _raw in active_pairs:
        if "host.docker.internal" in code:
            violations.append((
                "caddy.route.no-tcp-controlplane",
                f"line {number}: host.docker.internal upstreams are dissolved "
                "by ADR-0004 (unix-socket upstream; no TCP path to the "
                "control plane)",
            ))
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
    violations += check_compose_controlplane_socket(compose_text)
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
