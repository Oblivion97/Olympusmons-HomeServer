"""Validator tests (SPR2-A0-02): the authored files must PASS, and every
mutated violation must FAIL with its rule id.

Mutation probes (brief acceptance 1 + the delegated instruction): tmp copies
with (a) a 0.0.0.0 bind, (b) the digest stripped, (c) a wildcard host — plus
auto_https on, an uncommented basic_auth, an active Seerr subpath, a Docker
socket mount and host networking — each must be REJECTED.
"""

from __future__ import annotations

import unittest

from _helpers import (
    CADDYFILE_PATH,
    COMPOSE_PATH,
    load_validator,
    run_validator,
)

validator = load_validator()


class ValidatorBaselineTests(unittest.TestCase):
    """The committed authoring must satisfy every rule."""

    def setUp(self):
        self.compose = COMPOSE_PATH.read_text(encoding="utf-8")
        self.caddyfile = CADDYFILE_PATH.read_text(encoding="utf-8")

    def test_cli_exit_zero_on_authored_files(self):
        exit_code, output = run_validator(self.compose, self.caddyfile)
        self.assertEqual(exit_code, 0, output)
        self.assertIn("OK", output)

    def test_no_violations_from_rule_functions(self):
        self.assertEqual(validator.validate(self.compose, self.caddyfile), [])

    def test_validator_is_stdlib_only(self):
        # The checker must import nothing beyond the standard library.
        source = validator.__file__
        import ast
        import pathlib

        tree = ast.parse(pathlib.Path(source).read_text(encoding="utf-8"))
        imported = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imported.update(alias.name.split(".")[0] for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                imported.add(node.module.split(".")[0])
        stdlib = set(__import__("sys").stdlib_module_names) | {"__future__"}
        self.assertEqual(imported - stdlib, set(), "non-stdlib import found")


class MutationProbeTests(unittest.TestCase):
    """Each mutated copy must FAIL with the specific rule id."""

    @classmethod
    def setUpClass(cls):
        cls.compose = COMPOSE_PATH.read_text(encoding="utf-8")
        cls.caddyfile = CADDYFILE_PATH.read_text(encoding="utf-8")

    def assert_rejected(self, compose, caddyfile, rule_id, label):
        exit_code, output = run_validator(compose, caddyfile)
        self.assertEqual(exit_code, 1, f"{label}: expected rejection, got OK")
        self.assertIn(rule_id, output, f"{label}: rule id not reported")

    def test_probe_widened_default_bind_must_fail(self):
        mutated = self.compose.replace(
            "${ENTRY_BIND_ADDRESS:-127.0.0.1}", "${ENTRY_BIND_ADDRESS:-0.0.0.0}"
        )
        self.assertNotEqual(mutated, self.compose, "probe must change the file")
        self.assert_rejected(mutated, self.caddyfile,
                             "compose.expose.loopback-ports", "0.0.0.0 default")

    def test_probe_literal_0000_port_must_fail(self):
        mutated = self.compose.replace(
            '- "${ENTRY_BIND_ADDRESS:-127.0.0.1}:${ENTRY_PORT:-8080}:80"',
            '- "${ENTRY_BIND_ADDRESS:-127.0.0.1}:${ENTRY_PORT:-8080}:80"\n'
            '      - "0.0.0.0:8080:80"',
        )
        self.assert_rejected(mutated, self.caddyfile,
                             "compose.expose.loopback-ports", "literal 0.0.0.0")

    def test_probe_missing_digest_must_fail(self):
        mutated = self.compose.replace(
            f"@sha256:{validator.EXPECTED_MANIFEST_DIGEST}", ""
        )
        self.assert_rejected(mutated, self.caddyfile,
                             "compose.pin.digest", "digest stripped")

    def test_probe_wrong_digest_must_fail(self):
        mutated = self.compose.replace(
            validator.EXPECTED_MANIFEST_DIGEST, "0" * 64
        )
        self.assert_rejected(mutated, self.caddyfile,
                             "compose.pin.digest", "digest tampered")

    def test_probe_wildcard_host_must_fail(self):
        mutated = self.caddyfile + "\n*.lan:80 {\n\trespond \"wildcard\"\n}\n"
        self.assert_rejected(self.compose, mutated,
                             "caddy.sites.no-wildcard", "wildcard host")

    def test_probe_auto_https_on_must_fail(self):
        mutated = self.caddyfile.replace("auto_https off", "auto_https on")
        self.assertNotEqual(mutated, self.caddyfile, "probe must change the file")
        self.assert_rejected(self.compose, mutated,
                             "caddy.tls.auto_https-off", "auto_https on")

    def test_probe_unmarked_tls_site_must_fail(self):
        mutated = self.caddyfile.replace(
            "# TLS-LANE (R3): https://{$PLATFORM_HOST}:443 {",
            "https://{$PLATFORM_HOST}:443 {",
        )
        self.assertNotEqual(mutated, self.caddyfile, "probe must change the file")
        self.assert_rejected(self.compose, mutated,
                             "caddy.tls.tls-lane-marker", "active TLS site")

    def test_probe_active_basic_auth_must_fail(self):
        mutated = self.caddyfile.replace("# basic_auth {", "basic_auth {")
        self.assertNotEqual(mutated, self.caddyfile, "probe must change the file")
        self.assert_rejected(self.compose, mutated,
                             "caddy.auth.no-active-basic_auth", "basic_auth active")

    def test_probe_active_seerr_subpath_must_fail(self):
        mutated = self.caddyfile + (
            "\nhandle /seerr/* {\n\treverse_proxy 127.0.0.1:5055\n}\n"
        )
        self.assert_rejected(self.compose, mutated,
                             "caddy.route.no-seerr-subpath", "Seerr subpath")

    def test_probe_docker_socket_mount_must_fail(self):
        mutated = self.compose.replace(
            "    volumes:\n",
            "    volumes:\n      - /var/run/docker.sock:/var/run/docker.sock\n",
            1,
        )
        self.assert_rejected(mutated, self.caddyfile,
                             "compose.expose.no-docker-socket", "docker.sock")

    def test_probe_host_network_must_fail(self):
        mutated = self.compose.replace(
            "    container_name: olympus-platform-caddy",
            "    container_name: olympus-platform-caddy\n    network_mode: host",
        )
        self.assert_rejected(mutated, self.caddyfile,
                             "compose.expose.no-host-network", "host networking")


class RuleFunctionUnitTests(unittest.TestCase):
    """Focused unit checks of the parsing helpers."""

    def test_loopback_ports_accepts_expansion_and_literal(self):
        compose = (
            "services:\n  caddy:\n    ports:\n"
            '      - "${ENTRY_BIND_ADDRESS:-127.0.0.1}:8080:80"\n'
            '      - "127.0.0.1:2019:2019"\n'
        )
        self.assertEqual(validator.check_compose_loopback_ports(compose), [])

    def test_loopback_ports_rejects_wildcard_and_unbound(self):
        compose = (
            "services:\n  caddy:\n    ports:\n"
            '      - "0.0.0.0:8080:80"\n'
            '      - "8080:80"\n'
        )
        violations = validator.check_compose_loopback_ports(compose)
        self.assertEqual(len(violations), 2)
        self.assertTrue(all(v[0] == "compose.expose.loopback-ports" for v in violations))

    def test_sites_detector_ignores_comments_and_global_block(self):
        caddyfile = (
            "# *.commented.example:80 {\n"
            "{\n"
            "\tauto_https off\n"
            "}\n"
            "http://{$PLATFORM_HOST:-localhost}:80 {\n"
            "\trespond \"ok\" 200\n"
            "}\n"
        )
        self.assertEqual(validator.check_caddyfile_sites(caddyfile), [])

    def test_tls_marker_accepted_on_previous_line(self):
        caddyfile = (
            "auto_https off\n"
            "# TLS-LANE (R3)\n"
            "https://{$PLATFORM_HOST}:443 {\n"
            "}\n"
        )
        self.assertEqual(validator.check_caddyfile_tls(caddyfile), [])


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
