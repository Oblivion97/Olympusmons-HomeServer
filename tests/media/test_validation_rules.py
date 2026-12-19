"""Invariant-by-invariant tests for media/validate_compose.py.

Each rule is exercised against a minimal synthetic project derived from a
known-good template, so a rule regression cannot hide behind the authored
files (those are covered separately in test_media_artifacts.py).
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from media.validate_compose import (  # noqa: E402
    Finding,
    parse_yaml_subset,
    validate_compose,
)

DIGEST = "ab" * 32
IMAGE = "jellyfin/jellyfin:10.11.11@sha256:" + DIGEST

ENV_TEMPLATE = "\n".join(
    [
        "CONFIG_ROOT=/srv/olympus/media-config",
        "MEDIA_ROOT=/srv/media",
        "BIND_ADDRESS=127.0.0.1",
        "MEDIA_UID=1300",
        "MEDIA_GID=1300",
        "TZ=Etc/UTC",
        f"JELLYFIN_IMAGE={IMAGE}",
        "",
    ]
)


def service(
    name: str = "jellyfin",
    *,
    image: str | None = IMAGE,
    volumes: list[str] | None = None,
    ports: list[str] | None = None,
    omit: tuple[str, ...] = (),
) -> str:
    """One known-good service block; keyword tweaks break it on purpose."""
    if volumes is None:
        volumes = ["${CONFIG_ROOT}/jellyfin:/config"]
    if ports is None:
        ports = ["${BIND_ADDRESS}:8096:8096"]
    lines: list[str] = [f"  {name}:"]
    if "image" not in omit:
        lines.append(f'    image: "{image}"')
    if "restart" not in omit:
        lines.append("    restart: unless-stopped")
    if "healthcheck" not in omit:
        lines += [
            "    healthcheck:",
            "      test:",
            "        - CMD-SHELL",
            '        - "curl -fsS http://127.0.0.1:8096/health || exit 1"',
        ]
    if "logging" not in omit:
        lines += [
            "    logging:",
            "      driver: json-file",
            "      options:",
            '        max-size: "10m"',
            '        max-file: "3"',
        ]
    if "security_opt" not in omit:
        lines += ["    security_opt:", "      - no-new-privileges:true"]
    if volumes and "volumes" not in omit:
        lines.append("    volumes:")
        lines += [f'      - "{v}"' for v in volumes]
    if ports and "ports" not in omit:
        lines.append("    ports:")
        lines += [f'      - "{p}"' for p in ports]
    if "networks" not in omit:
        lines += ["    networks:", "      - media"]
    if "resources" not in omit:
        lines += [
            "    deploy:",
            "      resources:",
            "        limits:",
            "          memory: 2048M",
            '          cpus: "2.0"',
        ]
    if extra := [ln for ln in omit if ln.startswith("raw: ")]:
        lines.append("    " + extra[0][5:])
    return "\n".join(lines) + "\n"


def compose(*services: str) -> str:
    return "networks:\n  media:\n    name: olympus-media\n    driver: bridge\n\nservices:\n" + "\n".join(
        services
    )


def rules(findings: list[Finding]) -> set[str]:
    return {f.rule for f in findings if f.severity == "error"}


def findings_for(
    compose_text: str,
    env_text: str = ENV_TEMPLATE,
    expected: tuple[str, ...] = ("jellyfin",),
) -> list[Finding]:
    """Synthetic fixtures exercise one service; the full-set rule is covered
    by test_all_seven_services_accepted and the authored-file tests."""
    return validate_compose(compose_text, env_text, expected_services=expected)


class BaselineTests(unittest.TestCase):
    def test_known_good_template_is_valid(self) -> None:
        self.assertEqual(rules(findings_for(compose(service()))), set())

    def test_parser_roundtrip_of_template(self) -> None:
        doc = parse_yaml_subset(compose(service()))
        self.assertEqual(set(doc["services"]), {"jellyfin"})
        self.assertEqual(doc["networks"]["media"]["driver"], "bridge")


class ImagePinTests(unittest.TestCase):
    def test_missing_digest_rejected(self) -> None:
        findings = findings_for(compose(service(image="jellyfin/jellyfin:10.11.11")))
        self.assertIn("image-pin", rules(findings))

    def test_missing_tag_rejected(self) -> None:
        findings = findings_for(compose(service(image="jellyfin/jellyfin@sha256:" + DIGEST)))
        self.assertIn("image-pin", rules(findings))

    def test_latest_tag_rejected(self) -> None:
        bad = "jellyfin/jellyfin:latest@sha256:" + DIGEST
        findings = findings_for(
            compose(service(image=bad)), ENV_TEMPLATE.replace(IMAGE, bad)
        )
        self.assertIn("no-latest", rules(findings))

    def test_latest_in_env_template_rejected(self) -> None:
        bad = "jellyfin/jellyfin:latest@sha256:" + DIGEST
        findings = findings_for(compose(service(image=bad)), f"JELLYFIN_IMAGE={bad}\n")
        self.assertIn("no-latest", rules(findings))

    def test_wrong_interpolation_variable_rejected(self) -> None:
        env = ENV_TEMPLATE + "OTHER_IMAGE=radarr/radarr:1@sha256:" + DIGEST + "\n"
        findings = findings_for(compose(service(image="${OTHER_IMAGE:?x}")), env)
        self.assertIn("image-pin", rules(findings))

    def test_literal_pin_must_agree_with_env(self) -> None:
        other = "jellyfin/jellyfin:10.11.10@sha256:" + "cd" * 32
        findings = findings_for(compose(service(image=other)))
        self.assertIn("pin-drift", rules(findings))

    def test_env_pin_variable_missing(self) -> None:
        findings = findings_for(compose(service()), "CONFIG_ROOT=/c\n")
        self.assertIn("env-contract", rules(findings))

    def test_compose_interpolating_undefined_var(self) -> None:
        findings = findings_for(
            compose(service(volumes=["${UNDEFINED_VAR}/x:/data"])), ENV_TEMPLATE
        )
        self.assertIn("env-contract", rules(findings))


class PerServicePolicyTests(unittest.TestCase):
    def test_missing_healthcheck(self) -> None:
        self.assertIn("healthcheck", rules(findings_for(compose(service(omit=("healthcheck",))))))

    def test_healthcheck_without_cmd_form(self) -> None:
        text = compose(service()).replace("- CMD-SHELL", "- HTTP")
        self.assertIn("healthcheck", rules(findings_for(text)))

    def test_missing_restart_policy(self) -> None:
        self.assertIn("restart-policy", rules(findings_for(compose(service(omit=("restart",))))))

    def test_restart_always_rejected(self) -> None:
        text = compose(service()).replace("unless-stopped", "always")
        self.assertIn("restart-policy", rules(findings_for(text)))

    def test_unbounded_logging_rejected(self) -> None:
        self.assertIn("logging", rules(findings_for(compose(service(omit=("logging",))))))

    def test_logging_without_max_file_rejected(self) -> None:
        text = compose(service()).replace('        max-file: "3"\n', "")
        self.assertIn("logging", rules(findings_for(text)))

    def test_missing_no_new_privileges(self) -> None:
        self.assertIn("hardening", rules(findings_for(compose(service(omit=("security_opt",))))))

    def test_privileged_rejected(self) -> None:
        findings = findings_for(compose(service(omit=("raw: privileged: true",))))
        self.assertIn("privileged", rules(findings))

    def test_docker_socket_rejected(self) -> None:
        findings = findings_for(
            compose(service(volumes=["/var/run/docker.sock:/var/run/docker.sock"]))
        )
        self.assertIn("docker-socket", rules(findings))

    def test_host_network_rejected(self) -> None:
        findings = findings_for(compose(service(omit=("raw: network_mode: host",))))
        self.assertIn("host-network", rules(findings))

    def test_any_network_mode_rejected(self) -> None:
        findings = findings_for(compose(service(omit=("raw: network_mode: bridge",))))
        self.assertIn("host-network", rules(findings))

    def test_host_pid_rejected(self) -> None:
        findings = findings_for(compose(service(omit=("raw: pid: host",))))
        self.assertIn("host-pid", rules(findings))

    def test_device_passthrough_rejected(self) -> None:
        findings = findings_for(compose(service(omit=("raw: devices:",))))
        self.assertIn("devices", rules(findings))

    def test_cap_add_is_a_warning_not_an_error(self) -> None:
        findings = findings_for(compose(service(omit=("raw: cap_add:",))))
        self.assertNotIn("capabilities", rules(findings))
        self.assertIn("capabilities", {f.rule for f in findings})


class NetworkTests(unittest.TestCase):
    def test_service_must_join_media_network(self) -> None:
        self.assertIn(
            "media-network", rules(findings_for(compose(service(omit=("networks",)))))
        )

    def test_missing_media_network_definition(self) -> None:
        text = compose(service()).replace(
            "networks:\n  media:\n    name: olympus-media\n    driver: bridge\n\n", ""
        )
        self.assertIn("media-network", rules(findings_for(text)))

    def test_non_bridge_media_network_rejected(self) -> None:
        text = compose(service()).replace("driver: bridge", "driver: macvlan")
        self.assertIn("media-network", rules(findings_for(text)))


class PortTests(unittest.TestCase):
    def test_wildcard_bind_rejected(self) -> None:
        self.assertIn(
            "port-binding", rules(findings_for(compose(service(ports=["0.0.0.0:8096:8096"]))))
        )

    def test_unbound_port_mapping_rejected(self) -> None:
        self.assertIn("port-binding", rules(findings_for(compose(service(ports=["8096:8096"])))))

    def test_missing_ports_section_rejected(self) -> None:
        self.assertIn("ports", rules(findings_for(compose(service(omit=("ports",))))))

    def test_env_port_with_bind_address_accepted(self) -> None:
        text = compose(service(ports=["${BIND_ADDRESS:?x}:${JELLYFIN_PORT:?y}:8096"]))
        env = ENV_TEMPLATE + "JELLYFIN_PORT=8096\n"
        self.assertEqual(rules(findings_for(text, env)), set())

    def test_protocol_suffix_accepted(self) -> None:
        text = compose(service(ports=["${BIND_ADDRESS}:6881:6881/udp"]))
        self.assertEqual(rules(findings_for(text)), set())


class PathTraversalTests(unittest.TestCase):
    """SPR1-A4-02 / A8-08 LOW-1: `..` and `.` segments (and backslashes) in
    host-side volume paths must be rejected with a clear error — a path that
    escapes the managed root must never pass the machine check."""

    def _finding_message(self, volume: str) -> str:
        findings = [f for f in findings_for(compose(service(volumes=[volume])))
                    if f.rule == "path-traversal"]
        self.assertTrue(findings, f"expected a path-traversal error for {volume!r}")
        return findings[0].message

    def test_a8_08_probe_double_dot_after_root_rejected(self) -> None:
        # The exact A8-08 probe P8 shape.
        msg = self._finding_message("${MEDIA_ROOT:?required}/../evil:/media:ro")
        self.assertIn("..", msg)

    def test_double_dot_mid_path_rejected(self) -> None:
        self._finding_message("${CONFIG_ROOT}/jellyfin/../seerr:/config")

    def test_single_dot_segment_rejected(self) -> None:
        self._finding_message("${MEDIA_ROOT}/./tricky:/media")

    def test_trailing_double_dot_rejected(self) -> None:
        self._finding_message("${MEDIA_ROOT}/downloads/..:/downloads")

    def test_concatenated_parent_traversal_rejected(self) -> None:
        # No slash between the env root and '..' — still escapes the root.
        self._finding_message("${MEDIA_ROOT}..:/media")

    def test_backslash_in_volume_rejected(self) -> None:
        self._finding_message("${MEDIA_ROOT}\\evil:/media")

    def test_env_root_placeholder_traversal_rejected(self) -> None:
        env = ENV_TEMPLATE.replace("MEDIA_ROOT=/srv/media", "MEDIA_ROOT=/srv/media/../evil")
        findings = [f for f in findings_for(compose(service()), env)
                    if f.rule == "path-traversal"]
        self.assertTrue(findings, "expected a path-traversal error for the placeholder")

    def test_clean_nested_path_still_accepted(self) -> None:
        # Control: deep, clean subpaths under the managed roots stay valid,
        # including dot-directories that are not '.'/'..' segments.
        ok = [
            "${MEDIA_ROOT}/downloads/staging:/downloads/staging",
            "${MEDIA_ROOT}/library/.thumbs:/thumbs:ro",
            "${CONFIG_ROOT}/radarr:/config",
        ]
        self.assertEqual(rules(findings_for(compose(service(volumes=ok)))), set())


class VolumeTests(unittest.TestCase):
    def test_env_rooted_paths_accepted(self) -> None:
        ok = ["${CONFIG_ROOT}/jellyfin:/config", "${MEDIA_ROOT}/downloads:/downloads",
              "${MEDIA_ROOT}/library:/media:ro"]
        self.assertEqual(rules(findings_for(compose(service(volumes=ok)))), set())

    def test_absolute_host_path_rejected(self) -> None:
        self.assertIn(
            "env-rooted-volume", rules(findings_for(compose(service(volumes=["/srv/media:/media"]))))
        )

    def test_named_volume_rejected(self) -> None:
        self.assertIn(
            "env-rooted-volume", rules(findings_for(compose(service(volumes=["media-data:/data"]))))
        )

    def test_raw_device_path_rejected(self) -> None:
        findings = findings_for(compose(service(volumes=["${MEDIA_ROOT}/x:/data", "/dev/dri:/dev/dri"])))
        self.assertIn("raw-device-path", rules(findings))

    def test_missing_media_root_placeholder(self) -> None:
        env = "\n".join(l for l in ENV_TEMPLATE.splitlines() if not l.startswith("MEDIA_ROOT=")) + "\n"
        findings = findings_for(
            compose(service(volumes=["${MEDIA_ROOT}/downloads:/downloads"])), env
        )
        self.assertIn("storage-contract", rules(findings))

    def test_relative_media_root_placeholder_rejected(self) -> None:
        env = ENV_TEMPLATE.replace("MEDIA_ROOT=/srv/media", "MEDIA_ROOT=media")
        findings = findings_for(compose(service()), env)
        self.assertIn("storage-contract", rules(findings))

    def test_device_placeholder_rejected(self) -> None:
        env = ENV_TEMPLATE.replace("MEDIA_ROOT=/srv/media", "MEDIA_ROOT=/dev/sda1")
        findings = findings_for(compose(service()), env)
        self.assertIn("raw-device-path", rules(findings))


class ResourceTests(unittest.TestCase):
    def test_missing_limits_rejected(self) -> None:
        self.assertIn(
            "resource-limits", rules(findings_for(compose(service(omit=("resources",)))))
        )

    def test_bad_memory_unit_rejected(self) -> None:
        text = compose(service()).replace("memory: 2048M", "memory: lots")
        self.assertIn("resource-limits", rules(findings_for(text)))

    def test_bad_cpus_value_rejected(self) -> None:
        text = compose(service()).replace('cpus: "2.0"', "cpus: fast")
        self.assertIn("resource-limits", rules(findings_for(text)))


class ServiceSetAndEnvTests(unittest.TestCase):
    def test_missing_required_service(self) -> None:
        findings = findings_for(compose(service("radarr")))
        self.assertIn("service-set", rules(findings))

    def test_unexpected_service(self) -> None:
        findings = findings_for(
            compose(service("jellyfin"), service("syncthing")),
            ENV_TEMPLATE + "SYNCTHING_IMAGE=syncthing/syncthing:2.2.0@sha256:" + DIGEST + "\n",
        )
        self.assertIn("service-set", rules(findings))

    def test_all_seven_services_accepted(self) -> None:
        names = ("jellyfin", "seerr", "radarr", "sonarr", "prowlarr", "bazarr", "qbittorrent")
        env = ENV_TEMPLATE
        blocks = [service("jellyfin")]
        for extra in names[1:]:
            image = f"{extra}/{extra}:1.0@sha256:{'ef' * 32}"
            env += f"{extra.upper()}_IMAGE={image}\n"
            blocks.append(service(extra, image=image))
        findings = findings_for(
            compose(*blocks), env, expected=tuple(
                ("jellyfin", "seerr", "radarr", "sonarr", "prowlarr", "bazarr", "qbittorrent")
            )
        )
        self.assertEqual(rules(findings), set(), str(findings))

    def test_secret_shaped_env_key_rejected(self) -> None:
        findings = findings_for(compose(service()), ENV_TEMPLATE + "QBITTORRENT_PASSWORD=hunter2\n")
        self.assertIn("no-secrets", rules(findings))

    def test_empty_secret_placeholder_accepted(self) -> None:
        findings = findings_for(compose(service()), ENV_TEMPLATE + "QBITTORRENT_PASSWORD=\n")
        self.assertNotIn("no-secrets", rules(findings))

    def test_malformed_env_template_is_an_error(self) -> None:
        findings = findings_for(compose(service()), "this is not KEY=VALUE\n")
        self.assertIn("env-template", rules(findings))


if __name__ == "__main__":
    unittest.main()
