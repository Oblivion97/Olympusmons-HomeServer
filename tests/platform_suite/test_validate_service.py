"""Unit tests for platform/validate_service.py (SPR2-A0-08).

Baseline: the authored unit passes. Mutation probes: commenting out a
hardening directive, swapping the run form to TCP, running as root, removing
the EnvironmentFile or RuntimeDirectory, or re-adding DynamicUser must FAIL
with the named rule id (comment-proof checks — the SPR2-A8-04 F-2 discipline).
"""

from __future__ import annotations

import importlib.util
import subprocess
import sys
import unittest
import uuid
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
UNIT_PATH = REPO_ROOT / "platform" / "controlplane.service"
VALIDATOR_PATH = REPO_ROOT / "platform" / "validate_service.py"
WORKSPACE_TMP = REPO_ROOT / "tmp" / "spr2-a0-08-tests"


def load_validator():
    spec = importlib.util.spec_from_file_location(
        "olympus_validate_service", VALIDATOR_PATH
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


validator = load_validator()


class ServiceValidatorBaselineTests(unittest.TestCase):
    def setUp(self):
        self.unit = UNIT_PATH.read_text(encoding="utf-8")

    def test_authored_unit_passes(self):
        self.assertEqual(validator.validate_unit(self.unit), [])

    def test_cli_exit_zero(self):
        WORKSPACE_TMP.mkdir(parents=True, exist_ok=True)
        copy = WORKSPACE_TMP / f"unit-{uuid.uuid4().hex[:8]}.service"
        copy.write_text(self.unit, encoding="utf-8")
        try:
            proc = subprocess.run(
                [sys.executable, str(VALIDATOR_PATH), str(copy)],
                capture_output=True, text=True, timeout=60,
            )
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            self.assertIn("OK", proc.stdout)
        finally:
            copy.unlink(missing_ok=True)

    def test_validator_is_stdlib_only(self):
        import ast

        tree = ast.parse(VALIDATOR_PATH.read_text(encoding="utf-8"))
        imported = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imported.update(a.name.split(".")[0] for a in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                imported.add(node.module.split(".")[0])
        stdlib = set(sys.stdlib_module_names) | {"__future__"}
        self.assertEqual(imported - stdlib, set())


class ServiceMutationProbeTests(unittest.TestCase):
    """Each mutated unit copy must FAIL with its rule id."""

    @classmethod
    def setUpClass(cls):
        cls.unit = UNIT_PATH.read_text(encoding="utf-8")

    def assert_rejected(self, mutated, rule_id, label):
        self.assertNotEqual(mutated, self.unit, f"{label}: probe must change the file")
        violations = validator.validate_unit(mutated)
        rules = {rule for rule, _message in violations}
        self.assertIn(rule_id, rules, f"{label}: rules were {rules}")

    def test_commented_hardening_directive_must_fail(self):
        # Comment-proof (F-2 discipline): commenting ProtectSystem out must
        # not silently satisfy the rule.
        mutated = self.unit.replace(
            "ProtectSystem=strict", "# ProtectSystem=strict"
        )
        self.assert_rejected(mutated, "service.harden.missing",
                             "ProtectSystem commented out")

    def test_hardening_value_changed_must_fail(self):
        mutated = self.unit.replace("ProtectSystem=strict", "ProtectSystem=read-only")
        self.assert_rejected(mutated, "service.harden.value",
                             "ProtectSystem weakened")

    def test_capability_added_to_bounding_set_must_fail(self):
        mutated = self.unit.replace(
            "CapabilityBoundingSet=", "CapabilityBoundingSet=CAP_SYS_ADMIN"
        )
        self.assert_rejected(mutated, "service.harden.value",
                             "capability allowlisted")

    def test_tcp_run_form_must_fail(self):
        mutated = self.unit.replace(
            "--uds /run/olympus/controlplane/controlplane.sock",
            "--host 127.0.0.1 --port 8080",
        )
        self.assert_rejected(mutated, "service.runform.uds", "TCP run form")
        self.assert_rejected(mutated, "service.runform.no-tcp",
                             "TCP run form")

    def test_module_path_changed_must_fail(self):
        mutated = self.unit.replace(
            "controlplane.app:create_app", "controlplane.app:app"
        )
        self.assert_rejected(mutated, "service.runform.factory",
                             "non-factory app form")

    def test_envfile_removed_must_fail(self):
        mutated = self.unit.replace(
            "EnvironmentFile=/etc/olympus/controlplane.env",
            "# EnvironmentFile=/etc/olympus/controlplane.env",
        )
        self.assert_rejected(mutated, "service.envfile.missing",
                             "EnvironmentFile commented out")

    def test_root_user_must_fail(self):
        mutated = self.unit.replace(
            "User=olympus-controlplane", "User=root"
        )
        self.assert_rejected(mutated, "service.identity.no-root",
                             "root user")

    def test_dynamic_user_must_fail(self):
        mutated = self.unit.replace(
            "User=olympus-controlplane", "DynamicUser=yes"
        )
        self.assert_rejected(mutated, "service.identity.user",
                             "User removed (DynamicUser)")
        self.assert_rejected(mutated, "service.identity.no-dynamic-user",
                             "DynamicUser directive")

    def test_runtime_directory_removed_must_fail(self):
        mutated = self.unit.replace(
            "RuntimeDirectory=olympus/controlplane",
            "# RuntimeDirectory=olympus/controlplane",
        )
        self.assert_rejected(mutated, "service.socketdir.missing",
                             "RuntimeDirectory commented out")

    def test_restart_always_must_fail(self):
        mutated = self.unit.replace("Restart=on-failure", "Restart=always")
        self.assert_rejected(mutated, "service.restart.value",
                             "Restart=always")

    def test_restart_sec_removed_must_fail(self):
        mutated = self.unit.replace("RestartSec=5s", "# RestartSec=5s")
        self.assert_rejected(mutated, "service.restart.secs",
                             "RestartSec commented out")


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
