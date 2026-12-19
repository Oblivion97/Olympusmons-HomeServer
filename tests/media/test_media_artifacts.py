"""Acceptance tests against the AUTHORED media artifacts (SPR1-A4-01).

These run media/validate_compose.py over the real media/compose.yaml +
media/.env.example and additionally pin the survey-verified image evidence
(tag + manifest-list digest + linux/arm64 per-arch digest per service).

The evidence table below is deliberately hard-coded: changing a pin requires
a fresh registry re-verification (brief constraint) and a conscious update of
this test — a silent re-pin cannot slip through review.
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from media.validate_compose import (  # noqa: E402
    parse_env_file,
    parse_yaml_subset,
    validate_compose,
    validate_paths,
)

MEDIA_DIR = REPO_ROOT / "media"
COMPOSE_PATH = MEDIA_DIR / "compose.yaml"
ENV_PATH = MEDIA_DIR / ".env.example"

# (service, exact tag, manifest-list digest, linux/arm64 per-arch digest,
#  registry verification URL) — re-verified via the Docker Hub registry API on
# 2026-12-20 by A4 at authoring time (see media/README.md §2 for the URLs).
VERIFIED_PINS = {
    "jellyfin": (
        "10.11.11",
        "aefb67e6a7ff1debdd154a78a7bbb780fd0c873d8639210a7f6a2016ad2b35db",
        "7536c1009c6ea50dadd2b244165efb357504ca0f2670abefbceb1c773cc7e13d",
        "https://hub.docker.com/v2/repositories/jellyfin/jellyfin/tags/10.11.11",
    ),
    "seerr": (
        "v3.5.2",
        "aadee014b40e28cf9aa4928bc9d1183a6eb08f8c44d543cddc9efdcb16549be2",
        "1d675c282584c86039a4c883f9b2bbb408da8921994a301d0e1f1c4e87d3f123",
        "https://hub.docker.com/v2/repositories/seerr/seerr/tags/v3.5.2",
    ),
    "radarr": (
        "7.0.3.10918-ls331",
        "07d984c203ea7f124d7382cf8155b3a84737f2d7877447259c9d20b69702d994",
        "4403963f571d8c206211fd507e898fce3a038b425f567a6c0e0d32ab244c0f3e",
        "https://hub.docker.com/v2/repositories/linuxserver/radarr/tags/7.0.3.10918-ls331",
    ),
    "sonarr": (
        "4.0.20",
        "cc6192b35a9e29b784f7ea5f5d0aed048efbecc31289283c502814c51cb56ec7",
        "e1668e1e09b5d5ec61497141a4141568bfad8e823803769ee8aa9fd00502519e",
        "https://hub.docker.com/v2/repositories/linuxserver/sonarr/tags/4.0.20",
    ),
    "prowlarr": (
        "3.1.0",
        "1aa1afd6c10534389d0659d61108d9a5a983dff0e7e03e39c93b53a64c2df0e0",
        "cb5e3b2625a3066faeecd8b532f83e02c08758e9b2cc1cfd7beabbc0210a81d6",
        "https://hub.docker.com/v2/repositories/linuxserver/prowlarr/tags/3.1.0",
    ),
    "bazarr": (
        "v1.6.3-ls377",
        "eadd15749fabef3d6a8e4c65488bf71ee4df82e16c8bc7a030abedb0078d3fdb",
        "b0e89476681f11cb6247594713201bd9c70311ae2a34e2ea898de05a18f05b0b",
        "https://hub.docker.com/v2/repositories/linuxserver/bazarr/tags/v1.6.3-ls377",
    ),
    "qbittorrent": (
        "5.3.1-lt1-1",
        "ffef2b46308856f7badc5956755114646a33e2ce1d2137cbc4f6fe54a3cc2be5",
        "a0f9d3d9bbfa1f9bdfb299c996f261eb6101b3c3e3d938c81e9734ea43f4d8b5",
        "https://hub.docker.com/v2/repositories/qbittorrentofficial/qbittorrent-nox/tags/5.3.1-lt1-1",
    ),
}

PIN_REPOS = {
    "jellyfin": "jellyfin/jellyfin",
    "seerr": "seerr/seerr",
    "radarr": "linuxserver/radarr",
    "sonarr": "linuxserver/sonarr",
    "prowlarr": "linuxserver/prowlarr",
    "bazarr": "linuxserver/bazarr",
    "qbittorrent": "qbittorrentofficial/qbittorrent-nox",
}

EXPECTED_SERVICES = {
    "jellyfin",
    "seerr",
    "radarr",
    "sonarr",
    "prowlarr",
    "bazarr",
    "qbittorrent",
}


def load_authored() -> tuple[dict, dict[str, str]]:
    doc = parse_yaml_subset(COMPOSE_PATH.read_text(encoding="utf-8"))
    env = parse_env_file(ENV_PATH.read_text(encoding="utf-8"))
    return doc, env


class AuthoredArtifactsAreValid(unittest.TestCase):
    """Acceptance criterion 2: the checker passes on the authored files."""

    def test_files_exist(self) -> None:
        self.assertTrue(COMPOSE_PATH.is_file(), COMPOSE_PATH)
        self.assertTrue(ENV_PATH.is_file(), ENV_PATH)
        self.assertTrue((MEDIA_DIR / "validate_compose.py").is_file())
        self.assertTrue((MEDIA_DIR / "README.md").is_file())

    def test_validator_reports_zero_errors_on_authored_files(self) -> None:
        findings = validate_paths(COMPOSE_PATH, ENV_PATH)
        errors = [f for f in findings if f.severity == "error"]
        self.assertEqual(errors, [], "\n".join(f.render() for f in findings))

    def test_exactly_the_seven_media_services(self) -> None:
        doc, _ = load_authored()
        self.assertEqual(set(doc["services"]), EXPECTED_SERVICES)

    def test_dedicated_media_network(self) -> None:
        doc, _ = load_authored()
        media_net = doc["networks"]["media"]
        self.assertEqual(media_net["driver"], "bridge")
        self.assertEqual(media_net["name"], "olympus-media")
        for name, svc in doc["services"].items():
            self.assertIn("media", svc["networks"], name)

    def test_every_service_has_policy_and_limits(self) -> None:
        doc, _ = load_authored()
        for name, svc in doc["services"].items():
            with self.subTest(service=name):
                self.assertEqual(svc["restart"], "unless-stopped")
                self.assertEqual(svc["healthcheck"]["test"][0], "CMD-SHELL")
                self.assertEqual(svc["logging"]["driver"], "json-file")
                self.assertIn("max-size", svc["logging"]["options"])
                self.assertIn("max-file", svc["logging"]["options"])
                self.assertIn("no-new-privileges:true", svc["security_opt"])
                limits = svc["deploy"]["resources"]["limits"]
                self.assertRegex(limits["memory"], r"^\d+[MG]$")
                self.assertRegex(limits["cpus"], r"^\d+\.\d+$")
                self.assertIn("pids_limit", svc)

    def test_published_ports_bind_configurable_interface(self) -> None:
        doc, _ = load_authored()
        for name, svc in doc["services"].items():
            for port in svc["ports"]:
                with self.subTest(service=name, port=port):
                    self.assertTrue(port.startswith("${BIND_ADDRESS"), port)

    def test_volumes_are_env_rooted_managed_paths(self) -> None:
        doc, _ = load_authored()
        for name, svc in doc["services"].items():
            for vol in svc.get("volumes", []):
                with self.subTest(service=name, volume=vol):
                    self.assertTrue(
                        vol.startswith("${CONFIG_ROOT") or vol.startswith("${MEDIA_ROOT"),
                        vol,
                    )
                    self.assertNotIn("/dev/", vol)

    def test_jellyfin_mounts_library_read_only(self) -> None:
        doc, _ = load_authored()
        jellyfin = doc["services"]["jellyfin"]
        library = [v for v in jellyfin["volumes"] if v.endswith(":/media:ro")]
        self.assertEqual(len(library), 1, jellyfin["volumes"])
        self.assertIn("${MEDIA_ROOT", library[0])

    def test_qbittorrent_is_the_only_download_writer(self) -> None:
        doc, _ = load_authored()
        downloads_mounts = {}
        for name, svc in doc["services"].items():
            mounts = [v for v in svc.get("volumes", []) if "/downloads" in v]
            if mounts:
                downloads_mounts[name] = mounts
        self.assertEqual(set(downloads_mounts), {"qbittorrent", "radarr", "sonarr"})
        for name in ("radarr", "sonarr"):
            for mount in downloads_mounts[name]:
                self.assertFalse(mount.endswith(":ro"), name)  # import reads staging

    def test_seerr_keeps_standalone_port_5055(self) -> None:
        doc, _ = load_authored()
        seerr_port = doc["services"]["seerr"]["ports"][0]
        self.assertTrue(seerr_port.endswith(":5055"), seerr_port)


class AuthoredPinsMatchSurveyEvidence(unittest.TestCase):
    """Criterion 1: survey-pinned tags with re-verified arm64 digests recorded."""

    def test_env_template_pins_match_verified_table(self) -> None:
        _, env = load_authored()
        for service, (tag, list_digest, _arm64, _url) in VERIFIED_PINS.items():
            with self.subTest(service=service):
                pin = env[f"{service.upper()}_IMAGE"]
                self.assertEqual(
                    pin,
                    f"{PIN_REPOS[service]}:{tag}@sha256:{list_digest}",
                )

    def test_arm64_per_arch_digest_recorded_in_env_template(self) -> None:
        env_text = ENV_PATH.read_text(encoding="utf-8")
        for service, (_tag, _list_digest, arm64_digest, _url) in VERIFIED_PINS.items():
            with self.subTest(service=service):
                self.assertIn(arm64_digest, env_text, f"arm64 digest for {service}")

    def test_verification_urls_recorded_in_env_template(self) -> None:
        env_text = ENV_PATH.read_text(encoding="utf-8")
        for service, (_tag, _list_digest, _arm64, url) in VERIFIED_PINS.items():
            with self.subTest(service=service):
                self.assertIn(url, env_text, f"verification URL for {service}")

    def test_no_latest_anywhere(self) -> None:
        # Scan only non-comment content: prose comments discuss the :latest ban.
        from media.validate_compose import _strip_comment

        for path in (COMPOSE_PATH, ENV_PATH):
            effective = "\n".join(
                _strip_comment(line)
                for line in path.read_text(encoding="utf-8").splitlines()
                if not line.lstrip().startswith("#")
            ).lower()
            self.assertNotIn(":latest", effective, path)

    def test_compose_references_env_pin_variables(self) -> None:
        doc, _ = load_authored()
        for service in EXPECTED_SERVICES:
            image = doc["services"][service]["image"]
            with self.subTest(service=service):
                self.assertEqual(image, "${%s_IMAGE:?required - copy media/.env.example to media/.env}" % service.upper())


class ValidatorCliBehaviour(unittest.TestCase):
    def test_main_exit_codes(self) -> None:
        from media.validate_compose import main

        self.assertEqual(main(["--compose", str(COMPOSE_PATH), "--env", str(ENV_PATH)]), 0)
        # Broken fixtures live under the gitignored tmp/ tree (the OS temp dir
        # is outside this session's writable workspace; SPR1-A8-06 precedent).
        scratch = REPO_ROOT / "tmp" / "spr1-a4-01-tests"
        scratch.mkdir(parents=True, exist_ok=True)
        broken = scratch / "compose-always-restart.yaml"
        broken.write_text(
            COMPOSE_PATH.read_text(encoding="utf-8").replace("unless-stopped", "always"),
            encoding="utf-8",
        )
        self.addCleanup(lambda: broken.unlink(missing_ok=True))
        self.assertEqual(main(["--compose", str(broken), "--env", str(ENV_PATH)]), 1)

    def test_missing_file_exit_code_2(self) -> None:
        from media.validate_compose import main

        missing = REPO_ROOT / "tmp" / "does-not-exist-compose.yaml"
        self.assertEqual(main(["--compose", str(missing), "--env", str(ENV_PATH)]), 2)

    def test_validate_compose_function_on_authored_text(self) -> None:
        findings = validate_compose(
            COMPOSE_PATH.read_text(encoding="utf-8"),
            ENV_PATH.read_text(encoding="utf-8"),
        )
        self.assertEqual([f for f in findings if f.severity == "error"], [])


if __name__ == "__main__":
    unittest.main()
