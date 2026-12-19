"""Env-template contract tests (media/.env.example).

The template is the single source of truth for image pins and the only place
deployer-settable values live. These tests hold it to its contract: every
variable the compose file interpolates is defined here, storage roots model
the storage registry contract (absolute POSIX mount points, never devices),
and the template stays free of real secrets (ARCHITECTURE §14).
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from media.validate_compose import (  # noqa: E402
    extract_interpolation_vars,
    parse_env_file,
)

MEDIA_DIR = REPO_ROOT / "media"
COMPOSE_TEXT = (MEDIA_DIR / "compose.yaml").read_text(encoding="utf-8")
ENV_TEXT = (MEDIA_DIR / ".env.example").read_text(encoding="utf-8")
ENV = parse_env_file(ENV_TEXT)


class TemplateContractTests(unittest.TestCase):
    def test_every_interpolated_variable_is_defined(self) -> None:
        needed = extract_interpolation_vars(COMPOSE_TEXT)
        missing = sorted(needed - set(ENV))
        self.assertEqual(missing, [])

    def test_storage_roots_present_and_absolute_posix(self) -> None:
        for var in ("CONFIG_ROOT", "MEDIA_ROOT"):
            value = ENV[var]
            self.assertTrue(value.startswith("/"), f"{var}={value!r} must be absolute")
            self.assertFalse(value.startswith("/dev/"), f"{var} must never be a device path")
            self.assertNotEqual(value.rstrip("/"), "/", f"{var} must not be the filesystem root")

    def test_media_root_and_config_root_differ(self) -> None:
        self.assertNotEqual(ENV["CONFIG_ROOT"], ENV["MEDIA_ROOT"])

    def test_bind_address_placeholder_is_loopback(self) -> None:
        self.assertEqual(ENV["BIND_ADDRESS"], "127.0.0.1")

    def test_no_secret_shaped_keys_with_values(self) -> None:
        import re

        secret_re = re.compile(
            r"(PASSWORD|PASSWD|PASSPHRASE|TOKEN|SECRET|API_?KEY|CREDENTIAL)", re.IGNORECASE
        )
        offenders = [
            k for k, v in ENV.items() if secret_re.search(k) and v.strip()
        ]
        self.assertEqual(offenders, [])

    def test_all_seven_pin_variables_present(self) -> None:
        expected = {
            "JELLYFIN_IMAGE",
            "SEERR_IMAGE",
            "RADARR_IMAGE",
            "SONARR_IMAGE",
            "PROWLARR_IMAGE",
            "BAZARR_IMAGE",
            "QBITTORRENT_IMAGE",
        }
        self.assertTrue(expected.issubset(set(ENV)))

    def test_pin_values_carry_exact_tag_and_list_digest(self) -> None:
        import re

        pin_re = re.compile(r"^[a-z0-9][a-z0-9._/-]*:[A-Za-z0-9][A-Za-z0-9._-]*@sha256:[0-9a-f]{64}$")
        for key in sorted(k for k in ENV if k.endswith("_IMAGE")):
            with self.subTest(pin=key):
                self.assertRegex(ENV[key], pin_re)

    def test_documented_verification_sources_present(self) -> None:
        # Every pin comment must cite its registry verification URL (brief:
        # "re-verified ... cite URL + digest in compose comments or versions.env").
        self.assertGreaterEqual(ENV_TEXT.count("https://hub.docker.com/v2/repositories/"), 7)
        self.assertIn("2026-12-20", ENV_TEXT)  # authoring-time re-verification date


if __name__ == "__main__":
    unittest.main()
