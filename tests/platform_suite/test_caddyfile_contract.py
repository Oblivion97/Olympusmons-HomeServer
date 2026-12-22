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

    def test_api_v1_route_to_controlplane_unix_socket(self):
        # ADR-0004 (SPR2-A8-04 F-1 remediation): the upstream is the
        # controlplane's UNIX socket — no TCP port, no host-gateway path.
        self.assertIn("handle /api/v1/* {", self.text)
        self.assertIn(
            "reverse_proxy unix/{$CONTROLPLANE_SOCKET_PATH:"
            "-/run/olympus/controlplane/controlplane.sock}",
            self.text,
        )
        self.assertIn("reverse_proxy unix/", self.text)

    def test_no_tcp_controlplane_upstream(self):
        for number, code, _raw in validator.active_lines(self.text):
            self.assertNotIn("host.docker.internal", code, f"line {number}")
            self.assertNotIn(":8080", code, f"line {number}")

    def test_openapi_schema_route(self):
        self.assertIn("handle /openapi.json {", self.text)
        self.assertIn("reverse_proxy unix/", self.text)

    def test_healthz_route_for_healthcheck(self):
        self.assertIn("handle /healthz {", self.text)
        self.assertIn('respond "ok" 200', self.text)

    def test_admin_ui_static_with_spa_fallback(self):
        self.assertIn("root * {$ADMIN_UI_ROOT:-/srv/admin-ui}", self.text)
        self.assertIn("try_files {path} /index.html", self.text)
        self.assertIn("file_server", self.text)

    def test_no_other_active_upstreams(self):
        # Only the ADR-0004 unix-socket upstream is active today; Seerr and
        # Jellyfin stay standalone-port (media group) until subpath support is
        # confirmed, and their future fronting targets their OWN containers
        # (intra-network TCP, upstream set at deployment — no invented default).
        active_proxies = [
            code.strip()
            for _n, code, _raw in validator.active_lines(self.text)
            if "reverse_proxy" in code
        ]
        self.assertTrue(active_proxies)
        for proxy in active_proxies:
            self.assertTrue(proxy.startswith("reverse_proxy unix/"), proxy)


class SeerrStandalonePortTests(unittest.TestCase):
    def setUp(self):
        self.text = CADDYFILE_PATH.read_text(encoding="utf-8")

    def test_standalone_pattern_documented_with_5055(self):
        self.assertIn("SEERR STANDALONE-PORT PATTERN", self.text)
        self.assertIn(":5055", self.text)
        # Fronting pattern (commented) targets Seerr's own container over an
        # intra-network hop; the upstream is a deployment decision (no default
        # invented — an unset variable fails Caddy validation, fail closed).
        self.assertIn("reverse_proxy {$SEERR_UPSTREAM}", self.text)
        self.assertIn("INTRA-NETWORK", self.text)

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
        self.assertIn("reverse_proxy {$JELLYFIN_UPSTREAM}", self.text)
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
