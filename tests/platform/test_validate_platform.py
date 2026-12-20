"""Validator tests (SPR2-A0-02): the authored files must PASS, and every
mutated violation must FAIL with its rule id.

Mutation probes (brief acceptance 1 + the delegated instruction): tmp copies
with (a) a 0.0.0.0 bind, (b) the digest stripped, (c) a wildcard host â€” plus
auto_https on, an uncommented basic_auth, an active Seerr subpath, a Docker
socket mount and host networking â€” each must be REJECTED.
"""

from __future__ import annotations

import re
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


class EvasionProbeTests(unittest.TestCase):
    """F-2 permanent probes (SPR2-A8-04 Â§6 + ADR-0004 Â§4): commenting a
    hardening/routing block out can no longer satisfy or evade a rule, and a
    tolerant header match cannot smuggle an extra capability."""

    @classmethod
    def setUpClass(cls):
        cls.compose = COMPOSE_PATH.read_text(encoding="utf-8")
        cls.caddyfile = CADDYFILE_PATH.read_text(encoding="utf-8")

    @staticmethod
    def comment_block(text, needle):
        """Surgically comment out ONE block containing ``needle`` (never an
        already-commented line): a Caddyfile block (header ends in `{`) from
        the header through its closing `}`; a YAML block (header ends in `:`)
        from the header through its indented entries, stopping at the first
        key at the header's indent; a plain key line, just that line. A block
        header with a trailing comment still matches (F-2 tolerant headers);
        the needle is only ever matched against comment-stripped code, so a
        commented-out copy of the needle cannot trigger the probe."""
        lines = text.splitlines(keepends=True)
        inside = False
        mode = None
        needle_indent = 0
        for index, line in enumerate(lines):
            code = line.split("#", 1)[0]
            stripped = code.strip()
            if not inside:
                if needle in code:
                    inside = True
                    lines[index] = "#" + line
                    if stripped.endswith("{"):
                        mode = "braces"
                    elif stripped.endswith(":"):
                        mode = "yaml"
                        needle_indent = len(code) - len(code.lstrip(" "))
                    else:
                        mode = "single"
                continue
            if mode == "single":
                inside = False
                continue
            if not stripped:
                lines[index] = "#" + line
                continue
            if mode == "braces":
                lines[index] = "#" + line
                if stripped == "}":
                    inside = False
                continue
            indent = len(code) - len(code.lstrip(" "))
            if indent <= needle_indent:
                inside = False
                continue
            lines[index] = "#" + line
        return "".join(lines)

    def assert_rejected(self, compose, caddyfile, rule_id, label):
        exit_code, output = run_validator(compose, caddyfile)
        self.assertEqual(exit_code, 1, f"{label}: expected rejection, got OK")
        self.assertIn(rule_id, output, f"{label}: rule id not reported")

    def test_evasion_commented_security_opt_must_fail(self):
        mutated = self.comment_block(self.compose, "security_opt:")
        self.assert_rejected(mutated, self.caddyfile,
                             "compose.harden.no-new-privileges",
                             "security_opt commented out")

    def test_evasion_commented_cap_drop_must_fail(self):
        mutated = self.comment_block(self.compose, "cap_drop:")
        self.assert_rejected(mutated, self.caddyfile,
                             "compose.harden.caps", "cap_drop commented out")

    def test_evasion_commented_cap_add_must_fail(self):
        mutated = self.comment_block(self.compose, "cap_add:")
        self.assert_rejected(mutated, self.caddyfile,
                             "compose.harden.caps", "cap_add commented out")

    def test_evasion_commented_restart_must_fail(self):
        mutated = self.comment_block(self.compose, "restart: unless-stopped")
        self.assert_rejected(mutated, self.caddyfile,
                             "compose.harden.restart", "restart commented out")

    def test_evasion_commented_mem_limit_must_fail(self):
        mutated = self.comment_block(self.compose, "mem_limit:")
        self.assert_rejected(mutated, self.caddyfile,
                             "compose.harden.limits", "mem_limit commented out")

    def test_evasion_commented_healthcheck_must_fail(self):
        mutated = self.comment_block(self.compose, "healthcheck:")
        self.assert_rejected(mutated, self.caddyfile,
                             "compose.harden.healthcheck",
                             "healthcheck commented out")

    def test_evasion_commented_logging_must_fail(self):
        mutated = self.comment_block(self.compose, "logging:")
        self.assert_rejected(mutated, self.caddyfile,
                             "compose.harden.logging", "logging commented out")

    def test_evasion_commented_api_route_must_fail(self):
        mutated = self.comment_block(self.caddyfile, "handle /api/v1/*")
        self.assert_rejected(self.compose, mutated,
                             "caddy.route.api-upstream",
                             "/api/v1 route commented out")

    def test_evasion_cap_header_inline_comment_plus_extra_cap_must_fail(self):
        mutated = self.compose.replace(
            "    cap_add:\n      - NET_BIND_SERVICE",
            "    cap_add:  # deployment note\n      - SYS_ADMIN\n"
            "      - NET_BIND_SERVICE",
        )
        self.assertNotEqual(mutated, self.compose, "probe must change the file")
        self.assert_rejected(mutated, self.caddyfile,
                             "compose.harden.caps", "SYS_ADMIN via commented header")


class Adr0004ProbeTests(unittest.TestCase):
    """F-1 permanent probes: the controlplane upstream stays a unix socket
    (ADR-0004) â€” the dissolved TCP/host-gateway path must be rejected."""

    @classmethod
    def setUpClass(cls):
        cls.compose = COMPOSE_PATH.read_text(encoding="utf-8")
        cls.caddyfile = CADDYFILE_PATH.read_text(encoding="utf-8")

    def assert_rejected(self, compose, caddyfile, rule_id, label):
        exit_code, output = run_validator(compose, caddyfile)
        self.assertEqual(exit_code, 1, f"{label}: expected rejection, got OK")
        self.assertIn(rule_id, output, f"{label}: rule id not reported")

    def test_probe_tcp_upstream_restored_must_fail(self):
        mutated = self.caddyfile.replace(
            "reverse_proxy unix/{$CONTROLPLANE_SOCKET_PATH:"
            "-/run/olympus/controlplane/controlplane.sock}",
            "reverse_proxy {$CONTROLPLANE_UPSTREAM:-host.docker.internal:8080}",
        )
        self.assertNotEqual(mutated, self.caddyfile, "probe must change the file")
        self.assert_rejected(self.compose, mutated,
                             "caddy.route.no-tcp-controlplane",
                             "TCP/host-gateway upstream restored")

    def test_probe_unix_proxy_removed_must_fail(self):
        mutated = self.caddyfile.replace(
            "\t\treverse_proxy unix/{$CONTROLPLANE_SOCKET_PATH:"
            "-/run/olympus/controlplane/controlplane.sock}\n",
            "",
        )
        self.assertNotEqual(mutated, self.caddyfile, "probe must change the file")
        self.assert_rejected(self.compose, mutated,
                             "caddy.route.unix-socket", "unix proxy removed")

    def test_probe_host_gateway_extra_hosts_restored_must_fail(self):
        mutated = self.compose.replace(
            "    healthcheck:",
            "    extra_hosts:\n"
            "      - \"host.docker.internal:host-gateway\"\n"
            "    healthcheck:",
        )
        self.assert_rejected(mutated, self.caddyfile,
                             "compose.expose.no-host-gateway",
                             "host-gateway mapping restored")

    def test_probe_socket_dir_mount_removed_must_fail(self):
        # ADR-0004 compose half: without the socket-directory mount the
        # Caddyfile's unix upstream points at a socket that does not exist
        # inside the container â€” silent 502s the healthcheck cannot see.
        mutated = self.compose.replace(
            "      - type: bind\n"
            "        source: ${CONTROLPLANE_SOCKET_DIR:?set "
            "CONTROLPLANE_SOCKET_DIR in .env - must match the uvicorn --uds "
            "directory (ADR-0004)}\n"
            "        target: /run/olympus/controlplane\n",
            "",
        )
        self.assertNotEqual(mutated, self.compose, "probe must change the file")
        self.assert_rejected(mutated, self.caddyfile,
                             "compose.expose.controlplane-socket",
                             "socket-directory mount removed")

    def test_probe_socket_dir_mount_read_only_must_fail(self):
        # Connecting to a unix socket requires WRITE permission on the socket
        # file; a read-only mount defeats the contract (ADR-0004).
        mutated = self.compose.replace(
            "        target: /run/olympus/controlplane\n",
            "        target: /run/olympus/controlplane\n"
            "        read_only: true\n",
        )
        self.assertNotEqual(mutated, self.compose, "probe must change the file")
        self.assert_rejected(mutated, self.caddyfile,
                             "compose.expose.controlplane-socket",
                             "socket mount made read-only")


class FlowStyleCapTests(unittest.TestCase):
    """L-1 regression (SPR2-A8-07): flow-style cap lists (`cap_add: [â€¦]`,
    `cap_drop: [ALL]`) must be parsed and checked exactly like block style â€”
    the whitelist catches an extra capability, and a compliant flow-style
    cap_drop is accepted instead of false-failing."""

    @classmethod
    def setUpClass(cls):
        cls.compose = COMPOSE_PATH.read_text(encoding="utf-8")
        cls.caddyfile = CADDYFILE_PATH.read_text(encoding="utf-8")

    def assert_rejected(self, compose, caddyfile, rule_id, label):
        exit_code, output = run_validator(compose, caddyfile)
        self.assertEqual(exit_code, 1, f"{label}: expected rejection, got OK")
        self.assertIn(rule_id, output, f"{label}: rule id not reported")

    def test_flow_style_cap_add_extra_cap_rejected(self):
        # RED-FIRST (SPR2-A8-07 probe P13): pre-fix, this PASSED the CLI â€”
        # the whitelist never saw flow-style entries.
        mutated = self.compose.replace(
            "    cap_add:\n      - NET_BIND_SERVICE",
            "    cap_add: [SYS_ADMIN, NET_BIND_SERVICE]",
        )
        self.assertNotEqual(mutated, self.compose, "probe must change the file")
        self.assert_rejected(mutated, self.caddyfile,
                             "compose.harden.caps", "flow-style SYS_ADMIN")

    def test_flow_style_cap_add_inline_comment_rejected(self):
        mutated = self.compose.replace(
            "    cap_add:\n      - NET_BIND_SERVICE",
            "    cap_add: [SYS_ADMIN]  # note",
        )
        self.assertNotEqual(mutated, self.compose, "probe must change the file")
        self.assert_rejected(mutated, self.caddyfile,
                             "compose.harden.caps",
                             "flow-style SYS_ADMIN with inline comment")

    def test_flow_style_cap_drop_all_accepted(self):
        # RED-FIRST (the inverse direction): pre-fix, `cap_drop: [ALL]`
        # false-failed ("must include ALL") because block-only parsing never
        # saw the flow entries; the fix must accept the compliant form.
        mutated = re.sub(
            r"    cap_drop:\n(      #[^\n]*\n)*      - ALL\n",
            "    cap_drop: [ALL]\n",
            self.compose,
            count=1,
        )
        self.assertNotEqual(mutated, self.compose, "probe must change the file")
        exit_code, output = run_validator(mutated, self.caddyfile)
        self.assertEqual(exit_code, 0, output)
        self.assertNotIn("compose.harden.caps", output)

    def test_cap_entry_helper_covers_both_styles(self):
        compose = (
            "services:\n  caddy:\n"
            "    cap_add: [SYS_ADMIN, NET_BIND_SERVICE]  # note\n"
            "    cap_drop:\n      - ALL\n"
            "    cap_drop: [MKNOD]\n"
        )
        self.assertEqual(
            validator._cap_entries(compose, "cap_add"),
            ["SYS_ADMIN", "NET_BIND_SERVICE"],
        )
        self.assertEqual(
            validator._cap_entries(compose, "cap_drop"), ["ALL", "MKNOD"]
        )


class BlockScopedUnixRouteTests(unittest.TestCase):
    """L-2 regression (SPR2-A8-07): the CLI unix check is block-scoped and
    multi-handle aware â€” swapping ONE handle's upstream to TCP must fail the
    CLI (pre-fix, the other handle's unix proxy satisfied the presence check)."""

    @classmethod
    def setUpClass(cls):
        cls.compose = COMPOSE_PATH.read_text(encoding="utf-8")
        cls.caddyfile = CADDYFILE_PATH.read_text(encoding="utf-8")

    def assert_rejected(self, compose, caddyfile, rule_id, label):
        exit_code, output = run_validator(compose, caddyfile)
        self.assertEqual(exit_code, 1, f"{label}: expected rejection, got OK")
        self.assertIn(rule_id, output, f"{label}: rule id not reported")

    def _swap_one_proxy(self, matcher, tcp):
        """Replace the reverse_proxy line INSIDE the named handle block with a
        TCP upstream, leaving the other handle's unix proxy untouched (the
        handle line is tab-indented, its body two tabs)."""
        return self.caddyfile.replace(
            f"\thandle {matcher} {{\n\t\treverse_proxy unix/"
            "{$CONTROLPLANE_SOCKET_PATH:-/run/olympus/controlplane/"
            "controlplane.sock}",
            f"\thandle {matcher} {{\n\t\treverse_proxy {tcp}",
        )

    def test_single_handle_tcp_swap_api_v1_rejected(self):
        # RED-FIRST (SPR2-A8-07 probes P17/P17b): pre-fix the CLI passed this.
        mutated = self._swap_one_proxy("/api/v1/*", "127.0.0.1:8080")
        self.assertNotEqual(mutated, self.caddyfile, "probe must change the file")
        self.assert_rejected(self.compose, mutated,
                             "caddy.route.unix-socket",
                             "/api/v1 handle swapped to TCP (missing unix)")
        self.assert_rejected(self.compose, mutated,
                             "caddy.route.no-tcp-controlplane",
                             "/api/v1 handle swapped to TCP (TCP in block)")

    def test_single_handle_tcp_swap_openapi_rejected(self):
        mutated = self._swap_one_proxy("/openapi.json", "controlplane-api:8080")
        self.assertNotEqual(mutated, self.caddyfile, "probe must change the file")
        self.assert_rejected(self.compose, mutated,
                             "caddy.route.unix-socket",
                             "/openapi.json handle swapped to TCP")
        self.assert_rejected(self.compose, mutated,
                             "caddy.route.no-tcp-controlplane",
                             "/openapi.json handle swapped to TCP")

    def test_handle_block_scanner_finds_controlplane_blocks(self):
        blocks = validator._handle_blocks(self.caddyfile)
        matchers = {matcher for _s, matcher, _c in blocks}
        self.assertIn("/api/v1/*", matchers)
        self.assertIn("/openapi.json", matchers)
        self.assertIn("/healthz", matchers)
        for start, matcher, codes in blocks:
            if matcher in validator.CONTROLPLANE_ROUTE_MATCHERS:
                unix_lines = [c for c in codes if c.startswith("reverse_proxy unix/")]
                self.assertTrue(unix_lines, f"{matcher} block lacks unix upstream")


class SocketRuleStyleTests(unittest.TestCase):
    """L-3 regression (SPR2-A8-07): YAML style cannot evade (or false-fail)
    the socket-dir mount rule â€” read_only/readOnly in any letter case and
    quoting must be recognized; quoted/trailing-slash targets must normalize."""

    @classmethod
    def setUpClass(cls):
        cls.compose = COMPOSE_PATH.read_text(encoding="utf-8")
        cls.caddyfile = CADDYFILE_PATH.read_text(encoding="utf-8")

    def assert_rejected(self, compose, caddyfile, rule_id, label):
        exit_code, output = run_validator(compose, caddyfile)
        self.assertEqual(exit_code, 1, f"{label}: expected rejection, got OK")
        self.assertIn(rule_id, output, f"{label}: rule id not reported")

    def _socket_target(self):
        return "        target: /run/olympus/controlplane\n"

    def test_read_only_capital_true_rejected(self):
        # RED-FIRST (SPR2-A8-07 L-3): pre-fix `read_only: True` (valid YAML)
        # PASSED â€” the literal `read_only: true` match missed it.
        mutated = self.compose.replace(
            self._socket_target(),
            self._socket_target() + "        read_only: True\n",
        )
        self.assertNotEqual(mutated, self.compose, "probe must change the file")
        self.assert_rejected(mutated, self.caddyfile,
                             "compose.expose.controlplane-socket",
                             "read_only: True (capital B)")

    def test_read_only_key_readonly_variant_rejected(self):
        mutated = self.compose.replace(
            self._socket_target(),
            self._socket_target() + "        readOnly: true\n",
        )
        self.assertNotEqual(mutated, self.compose, "probe must change the file")
        self.assert_rejected(mutated, self.caddyfile,
                             "compose.expose.controlplane-socket",
                             "readOnly variant key")

    def test_read_only_quoted_true_rejected(self):
        mutated = self.compose.replace(
            self._socket_target(),
            self._socket_target() + '        read_only: "true"\n',
        )
        self.assertNotEqual(mutated, self.compose, "probe must change the file")
        self.assert_rejected(mutated, self.caddyfile,
                             "compose.expose.controlplane-socket",
                             "quoted read_only: \"true\"")

    def test_read_only_false_accepted(self):
        mutated = self.compose.replace(
            self._socket_target(),
            self._socket_target() + "        read_only: false\n",
        )
        self.assertNotEqual(mutated, self.compose, "probe must change the file")
        exit_code, output = run_validator(mutated, self.caddyfile)
        self.assertEqual(exit_code, 0, output)

    def test_quoted_target_accepted(self):
        # RED-FIRST (the fix direction): pre-fix the quoted target false-
        # failed the mount check; the fix must normalize the scalar.
        mutated = self.compose.replace(
            self._socket_target(),
            '        target: "/run/olympus/controlplane"\n',
        )
        self.assertNotEqual(mutated, self.compose, "probe must change the file")
        exit_code, output = run_validator(mutated, self.caddyfile)
        self.assertEqual(exit_code, 0, output)

    def test_trailing_slash_target_accepted(self):
        mutated = self.compose.replace(
            self._socket_target(),
            "        target: /run/olympus/controlplane/\n",
        )
        self.assertNotEqual(mutated, self.compose, "probe must change the file")
        exit_code, output = run_validator(mutated, self.caddyfile)
        self.assertEqual(exit_code, 0, output)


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
