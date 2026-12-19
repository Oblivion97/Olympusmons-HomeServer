"""Caddyfile.template contract tests (SPR2-A0-02): routing surface, TLS lane
discipline, auth placeholder, Seerr standalone-port rule."""

from __future__ import annotations

import unittest

from _helpers import CADDYFILE_PATH, load_validator

validator = load_validator()


class RoutingSurfaceTests(unittest.TestCase):
    """The API routes must match controlplane/README.md's published surface."""

    def setUp(self):
        self.text = CADDYFILE_PATH.read_text(encoding="utf-8")

    def test_api_v1_route_to_controlplane(self):
        self.assertIn("handle /api/v1/* {", self.text)
        self.assertIn("reverse_proxy {$CONTROLPLANE_UPSTREAM:-host.docker.internal:8080}", self.text)

    def test_openapi_schema_route(self):
        self.assertIn("handle /openapi.json {", self.text)

    def test_healthz_route_for_healthcheck(self):
        self.assertIn("handle /healthz {", self.text)
        self.assertIn('respond "ok" 200', self.text)

    def test_admin_ui_static_with_spa_fallback(self):
        self.assertIn("root * {$ADMIN_UI_ROOT:-/srv/admin-ui}", self.text)
        self.assertIn("try_files {path} /index.html", self.text)
        self.assertIn("file_server", self.text)

    def test_no_other_active_upstreams(self):
        # Only the controlplane upstream is active today; Seerr/Jellyfin stay
        # standalone-port (media group) until subpath support is confirmed.
        active_proxies = [
            code.strip()
            for _n, code, _raw in validator.active_lines(self.text)
            if "reverse_proxy" in code
        ]
        for proxy in active_proxies:
            self.assertIn("{$CONTROLPLANE_UPSTREAM", proxy, proxy)


class SeerrStandalonePortTests(unittest.TestCase):
    def setUp(self):
        self.text = CADDYFILE_PATH.read_text(encoding="utf-8")

    def test_standalone_pattern_documented_with_5055(self):
        self.assertIn("SEERR STANDALONE-PORT PATTERN", self.text)
        self.assertIn(":5055", self.text)
        self.assertIn("reverse_proxy {$SEERR_UPSTREAM:-127.0.0.1:5055}", self.text)

    def test_no_active_seerr_subpath(self):
        for number, code, _raw in validator.active_lines(self.text):
            self.assertNotIn("/seerr", code.lower(), f"line {number}")

    def test_coordination_rule_documented(self):
        self.assertIn("one owner per port", self.text)


class JellyfinPlaceholderTests(unittest.TestCase):
    def setUp(self):
        self.text = CADDYFILE_PATH.read_text(encoding="utf-8")

    def test_placeholder_commented_with_8096(self):
        self.assertIn(":8096", self.text)
        self.assertIn("reverse_proxy {$JELLYFIN_UPSTREAM:-127.0.0.1:8096}", self.text)
        self.assertIn("JELLYFIN PLACEHOLDER", self.text)


class TlsLaneTests(unittest.TestCase):
    def setUp(self):
        self.text = CADDYFILE_PATH.read_text(encoding="utf-8")

    def test_auto_https_off(self):
        self.assertIn("auto_https off", self.text)

    def test_no_active_tls_artifacts(self):
        for number, code, _raw in validator.active_lines(self.text):
            stripped = code.strip()
            self.assertFalse(re_match_https_or_tls(stripped), f"line {number}: {stripped}")

    def test_tls_lane_marker_present(self):
        self.assertIn(validator.TLS_LANE_MARKER, self.text)
        self.assertIn("Tailscale", self.text)

    def test_global_admin_endpoint_loopback(self):
        self.assertIn("admin 127.0.0.1:2019", self.text)

    def test_no_active_basic_auth(self):
        for number, code, _raw in validator.active_lines(self.text):
            self.assertFalse(code.strip().startswith("basic_auth"), f"line {number}")

    def test_basic_auth_placeholder_with_secret_store_note(self):
        self.assertIn("# basic_auth {", self.text)
        self.assertIn("ADMIN_BASIC_AUTH_HASH", self.text)
        self.assertIn("secret", self.text.lower())
        self.assertIn("caddy hash-password", self.text)


def re_match_https_or_tls(stripped: str) -> bool:
    import re

    return bool(
        re.match(r"^https://", stripped)
        or re.match(r"^[\w.\-{}$:]*:?443\s*\{?$", stripped)
        or re.match(r"^tls\b", stripped)
    )


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
