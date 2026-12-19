"""Compose contract checker for the backup service group (SPR1-A5-01).

Parses ``backup/compose.yaml`` with the standard library only (no YAML
dependency — ADR-0001 stdlib rule) and asserts the binding contract of brief
acceptance criterion 1:

* Syncthing pinned with the re-verified arm64 evidence (tag + manifest-list
  digest; the arm64 per-arch digest is recorded and must match the README);
  never ``:latest``;
* isolated backup network; LAN-only port documentation (22000/tcp+quic,
  21027 discovery, GUI loopback-only);
* healthcheck, restart policy and bounded logging;
* config under CONFIG_ROOT, per-user sync roots under BACKUP_ROOT;
* resource limits conservative for the 8 GB Pi.
"""

from __future__ import annotations

import re
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
COMPOSE_PATH = REPO_ROOT / "backup" / "compose.yaml"
ENV_EXAMPLE_PATH = REPO_ROOT / "backup" / ".env.example"
README_PATH = REPO_ROOT / "backup" / "README.md"

# Re-verified at authoring, 2026-12-20 (Docker Hub registry API; see compose
# header and README §2):
TAG = "2.2.0"
LIST_DIGEST = "sha256:49a99e4b6c1304ecd7b726a0fc04c6481a51aa47b5b1cecfb7b595f2ef4f9078"
ARM64_DIGEST = "sha256:3d09b72bc0452fa73560faff741e5443148cc31f8aa22c15ff965d796d7bb2d0"
EXPECTED_IMAGE = f"syncthing/syncthing:{TAG}@{LIST_DIGEST}"


def compose_lines() -> list[str]:
    return COMPOSE_PATH.read_text(encoding="utf-8").splitlines()


def strip_comments(lines: list[str]) -> list[str]:
    """Drop full-line comments (keep inline content; the pin evidence lives
    in comments but is asserted separately via the raw text)."""
    return [line for line in lines if line.strip() and not line.lstrip().startswith("#")]


def active_text() -> str:
    """The compose file with comment lines removed, joined for substring asserts."""
    return "\n".join(strip_comments(compose_lines()))


class ImagePinningTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.raw_text = COMPOSE_PATH.read_text(encoding="utf-8")
        cls.lines = compose_lines()
        cls.active = strip_comments(cls.lines)

    def test_image_is_pinned_by_tag_and_verified_digest(self):
        image_lines = [line.strip() for line in self.active
                       if line.strip().startswith("image:")]
        self.assertEqual(len(image_lines), 1, "exactly one image line expected")
        self.assertEqual(image_lines[0], f"image: {EXPECTED_IMAGE}")

    def test_arm64_digest_is_recorded_in_the_compose_header(self):
        self.assertIn(ARM64_DIGEST, self.raw_text)

    def test_digests_match_the_readme_evidence(self):
        readme = README_PATH.read_text(encoding="utf-8")
        self.assertIn(LIST_DIGEST, readme)
        self.assertIn(ARM64_DIGEST, readme)

    def test_latest_is_never_used(self):
        for line in self.active:
            self.assertNotIn(":latest", line)
            self.assertFalse(
                re.search(r"image:\s*syncthing/syncthing:\s*$", line),
                "floating/unpinned image reference found",
            )

    def test_arm64_manifest_is_the_documented_architecture(self):
        # The target is the Raspberry Pi 5 (ARM64); the recorded per-arch
        # digest must be the arm64 image, and the survey is cited.
        self.assertIn("linux/arm64", self.raw_text)
        self.assertIn("arm64-image-survey.md", self.raw_text)
        self.assertIn("2026-12-20", self.raw_text)  # re-verification date


class ServiceHardeningTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.text = COMPOSE_PATH.read_text(encoding="utf-8")
        cls.active = active_text()

    def test_project_and_container_names_are_dedicated(self):
        self.assertIn("name: olympus-backup", self.active)
        self.assertIn("container_name: olympus-backup-syncthing", self.active)

    def test_healthcheck_targets_the_documented_endpoint(self):
        self.assertIn("healthcheck:", self.active)
        self.assertIn("/rest/noauth/health", self.active)
        self.assertIn("curl", self.active)
        self.assertIn("start_period:", self.active)

    def test_restart_policy_is_controlled(self):
        self.assertIn("restart: unless-stopped", self.active)

    def test_logging_is_bounded(self):
        self.assertIn("driver: json-file", self.active)
        self.assertIn("max-size:", self.active)
        self.assertIn("max-file:", self.active)

    def test_no_new_privileges_hardening(self):
        self.assertIn("no-new-privileges:true", self.active)

    def test_stop_grace_period_allows_clean_shutdown(self):
        self.assertIn("stop_grace_period:", self.active)


def extract_port_entries(lines: list[str]) -> list[str]:
    """Extract the published-port specs from the `ports:` block of a service.

    Handles quoted entries and trailing inline comments; stops at the next
    service-level key (a line ending in ':' that is not a list item).
    """
    entries: list[str] = []
    inside = False
    for raw in lines:
        stripped = raw.strip()
        if not inside:
            if stripped == "ports:":
                inside = True
            continue
        if not stripped or stripped.startswith("#"):
            continue
        if stripped.startswith("-"):
            match = re.match(r'-\s*"([^"]*)"', stripped)
            entries.append(match.group(1) if match
                           else stripped[1:].split("#")[0].strip())
        elif stripped.endswith(":"):
            break  # next section (e.g. volumes:)
    return entries


class PortExposureTests(unittest.TestCase):
    """LAN-only exposure documentation (ARCHITECTURE §14; brief criterion 1)."""

    @classmethod
    def setUpClass(cls):
        cls.active = strip_comments(compose_lines())
        cls.raw_text = COMPOSE_PATH.read_text(encoding="utf-8")
        cls.port_lines = extract_port_entries(cls.active)

    def test_sync_protocol_ports_are_published(self):
        self.assertIn("22000:22000/tcp", self.port_lines)
        self.assertIn("22000:22000/udp", self.port_lines)  # QUIC
        self.assertIn("21027:21027/udp", self.port_lines)  # local discovery

    def test_gui_is_bound_to_loopback_only(self):
        self.assertIn("127.0.0.1:8384:8384", self.port_lines)
        for line in self.port_lines:
            if ":8384:8384" in line:
                self.assertTrue(
                    line.startswith("127.0.0.1:"),
                    f"GUI port must never be LAN-exposed: {line!r}",
                )

    def test_discovery_caveat_is_documented(self):
        self.assertIn("broadcast", self.raw_text.lower())
        self.assertIn("device ID", self.raw_text)

    def test_lan_only_and_firewall_notes_are_documented(self):
        self.assertIn("LAN-only", self.raw_text)
        self.assertIn("firewall", self.raw_text.lower())
        self.assertIn("R2", self.raw_text)
        self.assertIn("R3", self.raw_text)


class PathAndNetworkTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.active = active_text()
        cls.raw_text = COMPOSE_PATH.read_text(encoding="utf-8")

    def test_config_root_is_a_required_variable(self):
        self.assertIn("${CONFIG_ROOT:?", self.raw_text)

    def test_backup_root_is_a_required_variable_and_binds_the_users_subtree(self):
        self.assertIn("${BACKUP_ROOT:?", self.raw_text)
        self.assertRegex(self.raw_text, r"source: \$\{BACKUP_ROOT:[^}]+\}/users")

    def test_per_user_layout_matches_the_policy_model(self):
        from backup.policy import BACKUP_USERS_DIRNAME, user_root

        self.assertEqual(BACKUP_USERS_DIRNAME, "users")
        # The container sees the same layout the policy model prescribes.
        self.assertIn("/data/backup-users", self.active)
        self.assertEqual(user_root("/srv/backup", "u"), "/srv/backup/users/u")

    def test_syncthing_home_volume_target(self):
        # The official image's VOLUME is /var/syncthing (verified Dockerfile).
        self.assertIn("target: /var/syncthing", self.active)

    def test_dedicated_network_without_external_attachment(self):
        self.assertIn("backup-sync:", self.active)
        self.assertIn("driver: bridge", self.active)
        self.assertNotIn("external:", self.active)
        # No network attachment shared with other service groups (§11.1).
        self.assertNotIn("olympus-media", self.active)

    def test_storage_guard_prereq_is_documented(self):
        # §11.2: no silent root-fs fallback; identity verified before start.
        self.assertIn("WriteGuard", self.raw_text)


class ResourceLimitTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.active = active_text()

    def test_memory_limit_is_conservative(self):
        self.assertIn("mem_limit: 512m", self.active)
        self.assertIn("mem_reservation:", self.active)

    def test_cpu_limit_is_capped(self):
        self.assertIn("cpus: 0.50", self.active)

    def test_pid_limit_is_capped(self):
        self.assertIn("pids_limit:", self.active)

    def test_limits_are_documented_as_pi_gated(self):
        raw = COMPOSE_PATH.read_text(encoding="utf-8")
        self.assertIn("8 GB", raw)
        self.assertIn("UNVERIFIED", raw)


class EnvTemplateTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.text = ENV_EXAMPLE_PATH.read_text(encoding="utf-8")
        cls.defined = dict(re.findall(r"^([A-Z_]+)=(.*)$", cls.text, re.MULTILINE))

    def test_exactly_the_expected_variables_are_defined(self):
        self.assertEqual(
            set(self.defined),
            {"CONFIG_ROOT", "BACKUP_ROOT", "BACKUP_SYNC_UID", "BACKUP_SYNC_GID"},
        )

    def test_no_secret_named_or_secret_shaped_variables(self):
        # Only placeholder paths/UIDs belong here; credential-shaped values
        # live in the deployment-time secret store (README §10).
        for name, value in self.defined.items():
            for banned in ("PASSWORD", "PASSWD", "SECRET", "TOKEN", "KEY"):
                self.assertNotIn(banned, name)
                self.assertNotIn(banned, value.upper())

    def test_config_root_is_system_storage_and_backup_root_the_managed_volume(self):
        self.assertIn("SYSTEM storage", self.text)
        self.assertIn("registry contract", self.text)

    def test_compose_guards_require_every_variable(self):
        # `:?` interpolation guards make docker compose refuse to start with
        # unset variables — fail-closed configuration.
        compose_raw = COMPOSE_PATH.read_text(encoding="utf-8")
        for variable in self.defined:
            self.assertIn(f"${{{variable}:?", compose_raw)


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
