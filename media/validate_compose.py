#!/usr/bin/env python3
"""Static validator for the Olympus Mons media Compose project (SPR1-A4-01).

Asserts the invariants mandated by the task brief on ``media/compose.yaml``
and ``media/.env.example`` WITHOUT executing anything (no Docker, authoring
only — the dev host has no Docker; execution is Pi-gated):

* exact survey-pinned image references: ``repo:tag@sha256:<64 hex>`` — an
  explicit version tag plus the re-verified manifest-list digest; the tag
  ``latest`` is rejected anywhere;
* the pin recorded in ``.env.example`` and the one used in ``compose.yaml``
  must be identical per service (drift check) and every variable interpolated
  by the compose file must be defined in the env template;
* every service: healthcheck (CMD/CMD-SHELL), restart policy
  ``unless-stopped``, bounded json-file logging, resource limits
  (memory + cpus), ``no-new-privileges`` hardening;
* forbidden runtime shapes: privileged containers, Docker socket mounts,
  host networking / host PID namespace, device passthrough, ``cap_add``;
* volume host paths must be env-rooted managed paths (``${CONFIG_ROOT}`` /
  ``${MEDIA_ROOT}`` — the A2 storage registry contract); raw device paths and
  hard-coded absolute host paths are rejected;
* published ports must bind the configurable interface (``${BIND_ADDRESS}``),
  never ``0.0.0.0`` or an unbound default;
* the env template must stay secret-free (secret-shaped keys must hold only
  placeholder values).

Standard library only (ADR-0001; Python API surface ≤ 3.11, unittest).  The
compose file is parsed with a deliberately small YAML subset parser
(indentation-based block mappings/sequences, quoted or plain scalars,
comments).  The authored project uses exactly that subset; flow collections
(``{}``/``[]``), anchors, aliases, tabs and multi-line block scalars are
rejected rather than mis-parsed.

Usage (from the repository root):

    python media/validate_compose.py            # validate media/ defaults
    python media/validate_compose.py --compose PATH --env PATH

Exit code 0 = no error-severity findings; 1 = at least one error.
"""

from __future__ import annotations

import argparse
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Sequence

EXPECTED_SERVICES = (
    "jellyfin",
    "seerr",
    "radarr",
    "sonarr",
    "prowlarr",
    "bazarr",
    "qbittorrent",
)

# repo:tag@sha256:<64 hex> — tag required (never bare, never :latest),
# manifest-list digest required (survey pinning strategy).
IMAGE_REF_RE = re.compile(
    r"^[a-z0-9][a-z0-9._/-]*:[A-Za-z0-9][A-Za-z0-9._-]*@sha256:[0-9a-f]{64}$"
)

INTERP_RE = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)(?::[^}]*)?\}")

ENV_ROOTED_VOLUME_RE = re.compile(
    r"^\$\{(CONFIG_ROOT|MEDIA_ROOT)(?::[^}]*)?\}/[^:]+:[^:]+(?::[a-zA-Z,]+)?$"
)
BIND_ADDRESS_PORT_RE = re.compile(
    r"^\$\{BIND_ADDRESS(?::[^}]*)?\}:"
    r"(?:\$\{[A-Za-z_][A-Za-z0-9_]*(?::[^}]*)?\}|\d+):"
    r"(?:\$\{[A-Za-z_][A-Za-z0-9_]*(?::[^}]*)?\}|\d+)"
    r"(?:/(?:tcp|udp))?$"
)

# image: "${<NAME>_IMAGE:?...}" — the pin itself lives in the env template.
IMAGE_INTERP_RE = re.compile(r"^\$\{([A-Za-z_][A-Za-z0-9_]*)(?::[^}]*)?\}$")

SECRET_KEY_RE = re.compile(
    r"(PASSWORD|PASSWD|PASSPHRASE|TOKEN|SECRET|API_?KEY|CREDENTIAL)", re.IGNORECASE
)

RESTART_POLICY_REQUIRED = "unless-stopped"


# ---------------------------------------------------------------------------
# Findings
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Finding:
    """One validation result. ``severity`` is ``error`` or ``warning``."""

    rule: str
    severity: str  # "error" | "warning"
    message: str
    service: str = "-"

    def render(self) -> str:
        where = f"[{self.service}]" if self.service != "-" else ""
        return f"{self.severity.upper():7} {self.rule:24} {where} {self.message}"


class _Errors:
    """Tiny collector so rules read fluently."""

    def __init__(self) -> None:
        self.findings: list[Finding] = []

    def error(self, rule: str, message: str, service: str = "-") -> None:
        self.findings.append(Finding(rule, "error", message, service))

    def warning(self, rule: str, message: str, service: str = "-") -> None:
        self.findings.append(Finding(rule, "warning", message, service))

    @property
    def errors(self) -> list[Finding]:
        return [f for f in self.findings if f.severity == "error"]


# ---------------------------------------------------------------------------
# .env template parsing
# ---------------------------------------------------------------------------


def parse_env_file(text: str) -> dict[str, str]:
    """Parse a ``KEY=VALUE`` env template.

    Full-line comments (``#``) and blank lines are skipped.  Values are kept
    verbatim except for one optional pair of surrounding double or single
    quotes.  A line without ``=`` or with an empty key is a parse error
    (``ValueError``) — malformed templates must not validate silently.
    """
    env: dict[str, str] = {}
    for lineno, raw in enumerate(text.splitlines(), start=1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if "=" not in line:
            raise ValueError(f"env line {lineno}: expected KEY=VALUE, got {line!r}")
        key, _, value = line.partition("=")
        key = key.strip()
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", key):
            raise ValueError(f"env line {lineno}: invalid key {key!r}")
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in ('"', "'"):
            value = value[1:-1]
        env[key] = value
    return env


def extract_interpolation_vars(text: str) -> set[str]:
    """Every ``${VAR...}`` name interpolated by the compose file."""
    return set(INTERP_RE.findall(text))


# ---------------------------------------------------------------------------
# Minimal YAML subset parser (see module docstring for the supported subset)
# ---------------------------------------------------------------------------


class YamlSubsetError(ValueError):
    """The document uses syntax outside the deliberately small subset."""


def _strip_comment(line: str) -> str:
    """Remove a trailing comment that starts with `` #`` outside quotes."""
    in_double = False
    in_single = False
    for idx, ch in enumerate(line):
        if ch == '"' and not in_single:
            in_double = not in_double
        elif ch == "'" and not in_double:
            in_single = not in_single
        elif ch == "#" and not in_double and not in_single:
            if idx == 0 or line[idx - 1] in (" ", "\t"):
                return line[:idx].rstrip()
    return line.rstrip()


def _parse_scalar(raw: str) -> str:
    raw = raw.strip()
    if len(raw) >= 2 and raw[0] == raw[-1] and raw[0] in ('"', "'"):
        inner = raw[1:-1]
        if raw[0] == '"':
            inner = inner.replace('\\"', '"').replace("\\\\", "\\")
        return inner
    if raw[:1] in ("{", "["):
        raise YamlSubsetError(
            f"flow collection {raw[:20]!r}... is outside the supported YAML subset"
        )
    if raw in ("|", ">", "|-", ">-", "|+", ">+") or raw[:2] in ("|-", ">-", "|+", ">+"):
        raise YamlSubsetError("block scalars are outside the supported YAML subset")
    if "*" in raw[:1] or "&" in raw[:1]:
        raise YamlSubsetError("anchors/aliases are outside the supported YAML subset")
    return raw


def _tokenize(text: str) -> list[tuple[int, str]]:
    lines: list[tuple[int, str]] = []
    for lineno, raw in enumerate(text.splitlines(), start=1):
        stripped = _strip_comment(raw)
        if not stripped.strip():
            continue
        lead = stripped[: len(stripped) - len(stripped.lstrip())]
        if "\t" in lead:
            raise YamlSubsetError(f"line {lineno}: tab indentation is not supported")
        indent = len(lead)
        content = stripped.strip()
        lines.append((indent, content))
    return lines


def parse_yaml_subset(text: str) -> dict:
    """Parse the supported YAML subset into nested dicts/lists of strings."""
    lines = _tokenize(text)
    if not lines:
        return {}
    value, next_index = _parse_block(lines, 0, lines[0][0])
    if next_index != len(lines):
        raise YamlSubsetError(
            f"line content at index {next_index} is not part of the document tree: "
            f"{lines[next_index][1]!r}"
        )
    return value  # type: ignore[return-value]


def _parse_block(
    lines: Sequence[tuple[int, str]], start: int, indent: int
) -> tuple[object, int]:
    first_indent, first_content = lines[start]
    if first_content.startswith("- ") or first_content == "-":
        return _parse_sequence(lines, start, first_indent)
    return _parse_mapping(lines, start, indent)


def _parse_mapping(
    lines: Sequence[tuple[int, str]], start: int, indent: int
) -> tuple[dict, int]:
    result: dict = {}
    i = start
    while i < len(lines):
        cur_indent, content = lines[i]
        if cur_indent < indent:
            break
        if cur_indent > indent:
            raise YamlSubsetError(f"unexpected deeper indentation at {content!r}")
        if content.startswith("- "):
            break  # a sequence at the same indent ends this mapping
        key, sep, rest = _split_key(content)
        if not sep:
            raise YamlSubsetError(f"expected 'key:' line, got {content!r}")
        rest = rest.strip()
        if rest:
            result[key] = _parse_scalar(rest)
            i += 1
        else:
            i += 1
            if i < len(lines) and lines[i][0] > indent:
                value, i = _parse_block(lines, i, lines[i][0])
            elif (
                i < len(lines)
                and lines[i][0] == indent
                and (lines[i][1].startswith("- ") or lines[i][1] == "-")
            ):
                # sequences are allowed at the same indent as their key
                value, i = _parse_sequence(lines, i, indent)
            else:
                value = None
            result[key] = value
    return result, i


def _parse_sequence(
    lines: Sequence[tuple[int, str]], start: int, indent: int
) -> tuple[list, int]:
    result: list = []
    i = start
    while i < len(lines):
        cur_indent, content = lines[i]
        if cur_indent != indent or not (content.startswith("- ") or content == "-"):
            break
        item = content[2:].strip() if content.startswith("- ") else ""
        if not item:
            raise YamlSubsetError("empty sequence items are outside the subset")
        # "- key: value" starts a nested mapping item; deeper lines belong to it.
        if _split_key(item)[1]:
            nested: dict = {}
            key, _, rest = _split_key(item)
            rest = rest.strip()
            if rest:
                nested[key] = _parse_scalar(rest)
                i += 1
            else:
                i += 1
                if i < len(lines) and lines[i][0] > indent:
                    value, i = _parse_block(lines, i, lines[i][0])
                else:
                    value = None
                nested[key] = value
            item_indent = indent + 2
            while i < len(lines) and lines[i][0] >= item_indent and not lines[i][
                1
            ].startswith("- "):
                more, i = _parse_mapping(lines, i, lines[i][0])
                nested.update(more)
            result.append(nested)
        else:
            result.append(_parse_scalar(item))
            i += 1
    return result, i


def _split_key(content: str) -> tuple[str, bool, str]:
    """Split ``key: rest`` respecting quotes; return (key, had_colon, rest)."""
    in_double = False
    in_single = False
    for idx, ch in enumerate(content):
        if ch == '"' and not in_single:
            in_double = not in_double
        elif ch == "'" and not in_double:
            in_single = not in_single
        elif ch == ":" and not in_double and not in_single:
            after = content[idx + 1 :]
            if after == "" or after.startswith(" "):
                return content[:idx], True, after
    return content, False, ""


# ---------------------------------------------------------------------------
# Validation
# ---------------------------------------------------------------------------


def validate_compose(
    compose_text: str,
    env_text: str,
    expected_services: Sequence[str] = EXPECTED_SERVICES,
) -> list[Finding]:
    """Run every invariant. Returns findings; [] means fully valid.

    ``expected_services`` defaults to the full media group (the CLI never
    narrows it); tests may pass a subset to exercise single-service fixtures.
    """
    errs = _Errors()

    # --- parse inputs -----------------------------------------------------
    try:
        doc = parse_yaml_subset(compose_text)
    except YamlSubsetError as exc:
        errs.error("yaml-subset", f"compose.yaml uses unsupported syntax: {exc}")
        return errs.findings
    try:
        env = parse_env_file(env_text)
    except ValueError as exc:
        errs.error("env-template", f".env.example is malformed: {exc}")
        return errs.findings

    if not isinstance(doc, dict):
        errs.error("yaml-subset", "compose.yaml must be a mapping at top level")
        return errs.findings

    services = doc.get("services")
    if not isinstance(services, dict) or not services:
        errs.error("structure", "compose.yaml has no services mapping")
        return errs.findings

    unexpected_top = sorted(set(doc) - {"services", "networks"})
    for key in unexpected_top:
        errs.warning("structure", f"unexpected top-level key {key!r}")

    # --- service set -------------------------------------------------------
    present = set(services)
    for name in expected_services:
        if name not in present:
            errs.error("service-set", f"required service {name!r} is missing")
    for name in sorted(present - set(expected_services)):
        errs.error("service-set", f"unexpected service {name!r} (scope discipline)")

    # --- per-service checks -------------------------------------------------
    for name in sorted(present & set(expected_services)):
        svc = services[name]
        if not isinstance(svc, dict):
            errs.error("structure", "service entry must be a mapping", name)
            continue
        _check_image(errs, env, name, svc)
        _check_healthcheck(errs, name, svc)
        _check_restart(errs, name, svc)
        _check_logging(errs, name, svc)
        _check_security(errs, name, svc)
        _check_network(errs, doc, name, svc)
        _check_ports(errs, name, svc)
        _check_volumes(errs, name, svc)
        _check_resources(errs, name, svc)

    # --- env contract --------------------------------------------------------
    _check_env_contract(errs, compose_text, env)

    return errs.findings


def _check_image(errs: _Errors, env: dict[str, str], name: str, svc: dict) -> None:
    """Validate one service's image pin.

    The compose file references the pin via ``${<NAME>_IMAGE:?...}``; the
    single source of truth is ``.env.example``, which must hold
    ``repo:tag@sha256:<64-hex>``.  A literal reference in compose.yaml is also
    accepted, but must then agree with the env template byte for byte.
    """
    image = svc.get("image")
    if not isinstance(image, str) or not image:
        errs.error("image-pin", "missing image reference", name)
        return

    interpolated = IMAGE_INTERP_RE.fullmatch(image)
    expected_var = f"{name.upper()}_IMAGE"
    if interpolated is not None:
        var = interpolated.group(1)
        if var != expected_var:
            errs.error(
                "image-pin",
                f"image must interpolate ${{{expected_var}}}, got ${{{var}}}",
                name,
            )
            return
        pinned = env.get(var)
        if pinned is None:
            errs.error("env-contract", f".env.example does not define {var}", name)
            return
        source = f".env.example {var}"
    else:
        pinned = image
        source = "compose.yaml image"
        recorded = env.get(expected_var)
        if recorded is None:
            errs.error(
                "env-contract",
                f".env.example does not define the pin variable {expected_var}",
                name,
            )
        elif recorded != image:
            errs.error(
                "pin-drift",
                f".env.example pin {recorded!r} differs from the compose image "
                f"{image!r} - keep the two in sync (single source of truth: "
                "media/.env.example)",
                name,
            )

    if not IMAGE_REF_RE.fullmatch(pinned):
        errs.error(
            "image-pin",
            f"{source} {pinned!r} is not 'repo:tag@sha256:<64-hex>' (exact version "
            "tag + re-verified manifest-list digest required)",
            name,
        )
    tag = pinned.split("@", 1)[0].rsplit(":", 1)[-1].lower()
    if tag == "latest":
        errs.error("no-latest", "the :latest tag is forbidden", name)


def _check_healthcheck(errs: _Errors, name: str, svc: dict) -> None:
    hc = svc.get("healthcheck")
    if not isinstance(hc, dict):
        errs.error("healthcheck", "missing healthcheck", name)
        return
    test = hc.get("test")
    if not isinstance(test, list) or not test:
        errs.error("healthcheck", "healthcheck.test must be a non-empty list", name)
        return
    if test[0] not in ("CMD", "CMD-SHELL"):
        errs.error("healthcheck", f"healthcheck.test must start with CMD/CMD-SHELL, got {test[0]!r}", name)


def _check_restart(errs: _Errors, name: str, svc: dict) -> None:
    restart = svc.get("restart")
    if restart is None:
        errs.error("restart-policy", "missing restart policy", name)
    elif restart != RESTART_POLICY_REQUIRED:
        errs.error(
            "restart-policy",
            f"restart policy must be {RESTART_POLICY_REQUIRED!r}, got {restart!r}",
            name,
        )


def _check_logging(errs: _Errors, name: str, svc: dict) -> None:
    logging = svc.get("logging")
    if not isinstance(logging, dict):
        errs.error("logging", "missing logging section (unbounded logs on 8 GB)", name)
        return
    options = logging.get("options")
    if not isinstance(options, dict):
        errs.error("logging", "logging.options missing", name)
        return
    if logging.get("driver") != "json-file":
        errs.warning(
            "logging", f"logging driver is {logging.get('driver')!r}, expected json-file", name
        )
    for opt in ("max-size", "max-file"):
        if opt not in options or not str(options[opt]).strip():
            errs.error("logging", f"logging.options.{opt} missing", name)


def _check_security(errs: _Errors, name: str, svc: dict) -> None:
    if str(svc.get("privileged", "")).lower() == "true":
        errs.error("privileged", "privileged containers are forbidden", name)
    sec = svc.get("security_opt")
    if not isinstance(sec, list) or "no-new-privileges:true" not in [str(s) for s in sec]:
        errs.error(
            "hardening", "security_opt must include no-new-privileges:true", name
        )
    volumes = svc.get("volumes") or []
    for vol in volumes:
        if "docker.sock" in str(vol):
            errs.error("docker-socket", "Docker socket mounts are forbidden", name)
    network_mode = svc.get("network_mode")
    if network_mode == "host":
        errs.error("host-network", "network_mode: host is forbidden", name)
    elif network_mode is not None:
        errs.error("host-network", f"network_mode {network_mode!r} is not allowed (use the media network)", name)
    if svc.get("pid") == "host":
        errs.error("host-pid", "pid: host is forbidden", name)
    if "devices" in svc:
        errs.error("devices", "device passthrough is forbidden in this authoring baseline", name)
    if "cap_add" in svc:
        errs.warning("capabilities", "cap_add present — justify or remove", name)


def _check_network(errs: _Errors, doc: dict, name: str, svc: dict) -> None:
    networks = svc.get("networks")
    if not isinstance(networks, list) or "media" not in [str(n) for n in networks]:
        errs.error("media-network", "service must join the dedicated 'media' network", name)
    top = doc.get("networks")
    if not isinstance(top, dict) or "media" not in top:
        errs.error("media-network", "top-level networks must define the 'media' network")
    else:
        media_net = top["media"]
        if isinstance(media_net, dict) and media_net.get("driver") != "bridge":
            errs.error("media-network", "the media network must be a bridge network")


def _check_ports(errs: _Errors, name: str, svc: dict) -> None:
    ports = svc.get("ports")
    if ports is None:
        errs.error("ports", "missing ports section (declare published ports explicitly)", name)
        return
    if not isinstance(ports, list):
        errs.error("ports", "ports must be a list", name)
        return
    for port in ports:
        text = str(port)
        if text.startswith("0.0.0.0:") or text.startswith("::"):
            errs.error("port-binding", f"port {text!r} binds all interfaces — bind ${'{BIND_ADDRESS}'}", name)
            continue
        if not BIND_ADDRESS_PORT_RE.fullmatch(text):
            errs.error(
                "port-binding",
                f"port {text!r} must have the form "
                "'${BIND_ADDRESS}:<host>:<container>[/proto]' (loopback by default)",
                name,
            )


def _split_volume_spec(text: str) -> str:
    """Host-side part of a volume spec: text before the first ``:`` that is
    not inside a ``${...}`` interpolation span (the A8-08 LOW-1 host/path
    checks must ignore the colons inside ``${VAR:?message}``)."""
    depth = 0
    for idx, ch in enumerate(text):
        if ch == "$" and idx + 1 < len(text) and text[idx + 1] == "{":
            depth += 1
        elif ch == "}" and depth > 0:
            depth -= 1
        elif ch == ":" and depth == 0:
            return text[:idx]
    return text


ENV_TOKEN_RE = re.compile(r"\$\{[^}]*\}")


def _path_traversal_segment(host_part: str) -> str | None:
    """Return the offending path segment, or None if the host path is clean.

    A8-08 LOW-1: ``..``/``.`` segments in the host-side path could mount a
    directory OUTSIDE the managed root while still passing the env-rooted
    shape check.  ``${...}`` spans are replaced by a token first, so a
    placeholder never contributes dots; any remaining ``..`` (a whole segment
    or concatenated, e.g. ``${MEDIA_ROOT}..``) and any bare ``.`` segment are
    traversal.
    """
    reduced = ENV_TOKEN_RE.sub("ENVROOT", host_part)
    if ".." in reduced:
        return ".."
    for segment in reduced.split("/"):
        if segment == ".":
            return "."
    return None


def _check_volumes(errs: _Errors, name: str, svc: dict) -> None:
    volumes = svc.get("volumes")
    if volumes is None:
        return  # e.g. a service legitimately without mounts
    if not isinstance(volumes, list):
        errs.error("volumes", "volumes must be a list", name)
        return
    for vol in volumes:
        text = str(vol)
        if "\\" in text:
            errs.error(
                "path-traversal",
                f"volume {text!r} contains a backslash — POSIX paths only "
                "(A8-08 LOW-1)",
                name,
            )
            continue
        host_part = _split_volume_spec(text)
        offender = _path_traversal_segment(host_part)
        if offender is not None:
            errs.error(
                "path-traversal",
                f"volume {text!r} host path contains a {offender!r} segment — "
                "a path escaping the managed root must never be mounted "
                "(A8-08 LOW-1)",
                name,
            )
            continue
        if "/dev/" in text:
            errs.error("raw-device-path", f"volume {text!r} contains a raw device path", name)
            continue
        if not ENV_ROOTED_VOLUME_RE.fullmatch(text):
            errs.error(
                "env-rooted-volume",
                f"volume {text!r} is not an env-rooted managed path "
                "('${CONFIG_ROOT}/...' or '${MEDIA_ROOT}/...' from the storage "
                "registry contract)",
                name,
            )


def _check_resources(errs: _Errors, name: str, svc: dict) -> None:
    deploy = svc.get("deploy")
    limits = (
        deploy.get("resources", {}).get("limits")
        if isinstance(deploy, dict)
        else None
    )
    if not isinstance(limits, dict):
        errs.error("resource-limits", "missing deploy.resources.limits (8 GB Pi budget)", name)
        return
    memory = limits.get("memory")
    if not isinstance(memory, str) or not re.fullmatch(r"\d+[MG]", memory):
        errs.error("resource-limits", f"limits.memory {memory!r} must look like '512M' or '2G'", name)
    cpus = limits.get("cpus")
    try:
        if not isinstance(cpus, str) or not (0 < float(cpus) <= 4):
            raise ValueError
    except ValueError:
        errs.error("resource-limits", f"limits.cpus {cpus!r} must be a quoted float in (0, 4]", name)


def _check_env_contract(errs: _Errors, compose_text: str, env: dict[str, str]) -> None:
    needed = extract_interpolation_vars(compose_text)
    missing = sorted(needed - set(env))
    for var in missing:
        errs.error("env-contract", f"compose interpolates ${{{var}}} but .env.example does not define it")
    for var in sorted(set(env) - needed - {"_FILE"}):
        if var.endswith("_IMAGE"):
            continue  # image pins are checked per service
        errs.warning("env-contract", f".env.example defines {var} which the compose file does not interpolate")

    for key, value in env.items():
        if SECRET_KEY_RE.search(key) and value.strip():
            errs.error(
                "no-secrets",
                f"env template key {key} looks like a secret and must hold only an "
                "empty placeholder (secrets live outside the repository, ARCHITECTURE §14)",
            )

    for var in ("CONFIG_ROOT", "MEDIA_ROOT"):
        value = env.get(var, "")
        if not value:
            errs.error("storage-contract", f"{var} must be set in .env.example (placeholder)")
        elif not value.startswith("/"):
            errs.error(
                "storage-contract",
                f"{var} placeholder {value!r} must be an absolute POSIX mount point of a "
                "registered managed volume (never a device path)",
            )
        elif value.startswith("/dev/"):
            errs.error("raw-device-path", f"{var} placeholder {value!r} is a raw device path")
        else:
            offender = _path_traversal_segment(value)
            if offender is not None:
                errs.error(
                    "path-traversal",
                    f"{var} placeholder {value!r} contains a {offender!r} segment — "
                    "the managed root must be a real mount point, not a path that "
                    "escapes it (A8-08 LOW-1)",
                )


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def validate_paths(compose_path: Path, env_path: Path) -> list[Finding]:
    compose_text = compose_path.read_text(encoding="utf-8")
    env_text = env_path.read_text(encoding="utf-8")
    return validate_compose(compose_text, env_text)


def main(argv: Iterable[str] | None = None) -> int:
    default_dir = Path(__file__).resolve().parent
    parser = argparse.ArgumentParser(
        description="Validate the media Compose project invariants (SPR1-A4-01)."
    )
    parser.add_argument(
        "--compose",
        type=Path,
        default=default_dir / "compose.yaml",
        help="path to compose.yaml (default: alongside this script)",
    )
    parser.add_argument(
        "--env",
        type=Path,
        default=default_dir / ".env.example",
        help="path to the env template (default: alongside this script)",
    )
    args = parser.parse_args(list(argv) if argv is not None else None)

    findings: list[Finding] = []
    try:
        findings = validate_paths(args.compose, args.env)
    except OSError as exc:
        print(f"ERROR: cannot read inputs: {exc}", file=sys.stderr)
        return 2

    for finding in findings:
        print(finding.render())
    errors = [f for f in findings if f.severity == "error"]
    warnings = [f for f in findings if f.severity == "warning"]
    print(
        f"validation summary: {len(errors)} error(s), {len(warnings)} warning(s) "
        f"for {args.compose} + {args.env}"
    )
    if not errors:
        print("OK: media compose project satisfies the SPR1-A4-01 invariants")
        return 0
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
