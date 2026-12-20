"""compose.yaml contract tests (SPR2-A0-02): pin, exposure, hardening.

Structural assertions against the AUTHORED file (the compose file is never
parsed as YAML on the dev host — no third-party libs; full syntax validation
is a Pi-gated `docker compose config` step).
"""

from __future__ import annotations

import unittest

from _helpers import COMPOSE_PATH, load_validator

validator = load_validator()

SURVEY_MANIFEST_DIGEST = (
    # docs/research/arm64-image-survey.md §2.10 recorded this value as the
    # "manifest list" digest; the 2026-12-20 re-verification shows it is the
    # linux/arm64 per-arch digest (compose header + README carry the note).
    "9ee998103a2bc0d4392bbe9738b4069da1562d6920b3cd8088cfd098a8270120"
)


class ImagePinTests(unittest.TestCase):
    def setUp(self):
        self.text = COMPOSE_PATH.read_text(encoding="utf-8")

    def test_pinned_tag_and_digest(self):
        expected = (
            "image: library/caddy:2.11.9-alpine"
            f"@sha256:{validator.EXPECTED_MANIFEST_DIGEST}"
        )
        self.assertIn(expected, self.text)

    def test_digest_matches_the_reverification_constant(self):
        # The validator's constant IS the pin; both must equal the 2026-12-20
        # registry evidence.
        self.assertEqual(
            validator.EXPECTED_MANIFEST_DIGEST,
            "003a97808e781aa9f7e75cc2f43d34d461099031faf5e20faefb9f61126836f0",
        )

    def test_arm64_per_arch_digest_documented(self):
        self.assertIn(SURVEY_MANIFEST_DIGEST, self.text)
        self.assertIn("linux/arm64", self.text)

    def test_registry_evidence_url_cited(self):
        self.assertIn(
            "https://hub.docker.com/v2/repositories/library/caddy/tags/2.11.9-alpine",
            self.text,
        )

    def test_no_latest_anywhere_active(self):
        for number, code, _raw in validator.active_lines(self.text):
            self.assertNotIn(":latest", code, f"line {number}")

    def test_survey_correction_recorded(self):
        self.assertIn("SURVEY CORRECTION", self.text)


class ExposureTests(unittest.TestCase):
    def setUp(self):
        self.text = COMPOSE_PATH.read_text(encoding="utf-8")

    def test_entry_port_loopback_default(self):
        self.assertIn(
            '"${ENTRY_BIND_ADDRESS:-127.0.0.1}:${ENTRY_PORT:-8080}:80"',
            self.text,
        )

    def test_443_publish_only_in_comments(self):
        for number, code, _raw in validator.active_lines(self.text):
            self.assertNotIn(":443", code, f"line {number}")

    def test_no_container_side_loopback_bind_that_breaks_dnat(self):
        # Documented two-layer model: the container listener must accept
        # DNAT'd traffic; the loopback control is the host-side publish.
        self.assertNotIn("bind 127.0.0.1", self.text.replace("#", ""))

    def test_no_host_gateway_mapping(self):
        # ADR-0004 (SPR2-A8-04 F-1): the control plane is reached over its
        # unix socket — the host.docker.internal/host-gateway mechanism is
        # dissolved; no ACTIVE occurrence may exist.
        for number, code, _raw in validator.active_lines(self.text):
            self.assertNotIn("host.docker.internal", code, f"line {number}")

    def test_no_privileged_no_host_network_no_docker_socket(self):
        self.assertNotIn("privileged:", self.text)
        self.assertNotIn("network_mode:", self.text)
        self.assertNotIn("docker.sock", self.text)

    def test_controlplane_socket_dir_mounted(self):
        # ADR-0004: narrow bind mount of the socket DIRECTORY (not read-only —
        # connecting requires write permission on the socket file).
        self.assertIn("CONTROLPLANE_SOCKET_DIR", self.text)
        self.assertIn("target: /run/olympus/controlplane", self.text)

    def test_port_allocation_table_documented(self):
        self.assertIn("CROSS-GROUP PORT ALLOCATION", self.text)
        self.assertIn("ADR-0004", self.text)
        self.assertIn("controlplane = NO TCP", self.text)

    def test_entry_port_semantics_documented(self):
        self.assertIn("CADDY ENTRY PORT ONLY", self.text)


class HardeningTests(unittest.TestCase):
    def setUp(self):
        self.text = COMPOSE_PATH.read_text(encoding="utf-8")

    def test_restart_and_grace(self):
        self.assertIn("restart: unless-stopped", self.text)
        self.assertIn("stop_grace_period:", self.text)

    def test_healthcheck_probes_healthz(self):
        self.assertIn("healthcheck:", self.text)
        self.assertIn("/healthz", self.text)
        self.assertIn("wget", self.text)

    def test_resource_limits(self):
        self.assertIn("mem_limit: 128m", self.text)
        self.assertIn("mem_reservation:", self.text)
        self.assertIn("cpus: 0.25", self.text)
        self.assertIn("pids_limit:", self.text)

    def test_logging_rotation(self):
        self.assertIn("max-size:", self.text)
        self.assertIn("max-file:", self.text)

    def test_least_privilege_caps(self):
        self.assertIn("cap_drop:", self.text)
        self.assertIn("- ALL", self.text)
        self.assertIn("- NET_BIND_SERVICE", self.text)
        self.assertIn("no-new-privileges:true", self.text)

    def test_config_mounted_read_only(self):
        self.assertIn("read_only: true", self.text)

    def test_named_volumes_and_network(self):
        self.assertIn("caddy_data", self.text)
        self.assertIn("caddy_config", self.text)
        self.assertIn("platform-gateway:", self.text)
        self.assertIn("name: olympus-platform", self.text)

    def test_routing_env_defaults_documented(self):
        self.assertIn('PLATFORM_HOST: "${PLATFORM_HOST:-localhost}"', self.text)
        self.assertIn('ADMIN_UI_ROOT: "${ADMIN_UI_ROOT:-/srv/admin-ui}"', self.text)
        # ADR-0004: no TCP upstream variable exists for the control plane.
        # Checked on ACTIVE lines: the compose NOTE that explains the absence
        # may mention the dissolved name, but no active definition/usage may
        # exist (a raw-text scan here false-positives on that NOTE — recovery
        # audit correction, 2026-12-20).
        for number, code, _raw in validator.active_lines(self.text):
            self.assertNotIn("CONTROLPLANE_UPSTREAM", code, f"line {number}")


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
