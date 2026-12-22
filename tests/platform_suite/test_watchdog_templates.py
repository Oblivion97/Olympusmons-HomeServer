"""Watchdog/UPS template checker tests (SPR2-A0-09).

The default-DISABLED property is MACHINE-CHECKED: the watchdog drop-in must
contain NO uncommented configuration keys (mutation probe: uncommenting
WatchdogSec in a tmp copy must FAIL); the NUT templates must contain
placeholder tokens only (no real hosts/credentials — the scan pattern from
the platform secret-hygiene discipline); the runbook must cite the decision
brief and the §13 ordering with the watchdog-disabled-until rule.
"""

from __future__ import annotations

import importlib.util
import re
import subprocess
import sys
import unittest
import uuid
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
PLATFORM_DIR = REPO_ROOT / "platform"
WATCHDOG_CONF = PLATFORM_DIR / "systemd" / "controlplane-watchdog.conf"
NUT_DIR = PLATFORM_DIR / "nut"
RUNBOOK_PATH = PLATFORM_DIR / "runbooks" / "shutdown-drill.md"
WORKSPACE_TMP = REPO_ROOT / "tmp" / "spr2-a0-09-tests"


def load_checker():
    spec = importlib.util.spec_from_file_location(
        "olympus_watchdog_templates", PLATFORM_DIR / "validate_templates.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


checker = load_checker()


class WatchdogDropInTests(unittest.TestCase):
    """The drop-in ships default-disabled: every config key commented."""

    def setUp(self):
        self.text = WATCHDOG_CONF.read_text(encoding="utf-8")

    def test_no_active_configuration_keys(self):
        # RED-FIRST: pre-checker, an operator uncommenting a key would not be
        # caught. The rule: NO active key=value lines at all (the template
        # ships every key commented; a future active line needs a checker
        # change and its own brief).
        self.assertEqual(
            checker.check_watchdog_dropin(self.text), [],
            "shipped template must be fully commented",
        )

    def test_active_watchdogsec_in_copy_must_fail(self):
        # The mandated mutation probe: uncomment WatchdogSec= in a tmp copy →
        # the checker FAILS (default-disabled is machine-checked).
        mutated = self.text.replace("# WatchdogSec=30s", "WatchdogSec=30s")
        self.assertNotEqual(mutated, self.text, "probe must change the file")
        violations = checker.check_watchdog_dropin(mutated)
        rules = {rule for rule, _message in violations}
        self.assertIn("template.watchdog.no-active-keys", rules)

    def test_active_notifyaccess_in_copy_must_fail(self):
        mutated = self.text.replace("# NotifyAccess=main", "NotifyAccess=main")
        self.assertNotEqual(mutated, self.text, "probe must change the file")
        rules = {rule for rule, _m in checker.check_watchdog_dropin(mutated)}
        self.assertIn("template.watchdog.no-active-keys", rules)

    def test_restart_on_failure_interplay_documented(self):
        # decision-briefs §3.1(c): on-failure covers the watchdog row; the
        # template must say so (no Restart= change needed).
        self.assertIn("Restart=on-failure", self.text)
        self.assertIn("covers the watchdog-triggered case", self.text)

    def test_heartbeat_prerequisite_and_spec_present(self):
        # §4.2(A2): WatchdogSec without app-side pinging kills a healthy
        # service; the spec + the follow-up flag must be here.
        self.assertIn("WATCHDOG=1", self.text)
        self.assertIn("NOTIFY_SOCKET", self.text)
        self.assertIn("WATCHDOG_USEC", self.text)
        self.assertIn("follow-up", self.text.lower())

    def test_phase10_gate_cited(self):
        self.assertIn("only after safe behavior", self.text)
        self.assertIn("DEVELOPMENT_PLAN", self.text)

    def test_cli_exit_zero_on_shipped_template(self):
        proc = subprocess.run(
            [sys.executable, str(PLATFORM_DIR / "validate_templates.py"),
             "--quiet", str(WATCHDOG_CONF)],
            capture_output=True, text=True, timeout=60,
        )
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)


class NutTemplateTests(unittest.TestCase):
    """NUT configs: placeholders only — no real hosts/credentials/values."""

    def setUp(self):
        self.files = {
            path.name: path.read_text(encoding="utf-8")
            for path in sorted(NUT_DIR.glob("*.conf"))
        }

    def test_all_four_nut_templates_present(self):
        self.assertEqual(
            set(self.files),
            {"ups.conf", "nut.conf", "upsd.conf", "upsmon.conf"},
        )

    def test_no_active_configuration_lines(self):
        # Default-disabled discipline: every config key ships commented.
        for name, text in self.files.items():
            self.assertEqual(
                checker.check_nut_template(name, text), [],
                f"{name} must ship fully commented",
            )

    def test_uncommented_monitorent_must_fail(self):
        # Mutation probe: uncomment the MONITOR line → checker FAILS.
        mutated = re.sub(
            r"^# (MONITOR olympus-ups@)", r"\1",
            self.files["upsmon.conf"], flags=re.MULTILINE,
        )
        self.assertNotEqual(mutated, self.files["upsmon.conf"],
                            "probe must change the file")
        rules = {rule for rule, _m in checker.check_nut_template(
            "upsmon.conf", mutated)}
        self.assertIn("template.nut.no-active-keys", rules)

    def test_no_real_credentials_or_hosts(self):
        # Scan pattern (secret hygiene): the template may contain ONLY
        # placeholder tokens __…__ where values would go. Flag any string
        # that looks like a credential/host but is NOT a placeholder.
        for name, text in self.files.items():
            violations = checker.check_nut_placeholders(name, text)
            self.assertEqual(violations, [], f"{name}: {violations}")

    def test_placeholder_scan_rejects_a_looked_like_secret(self):
        # Mutation probe: a filled-in password shape must FAIL the scan.
        mutated = self.files["upsmon.conf"].replace(
            "__UPS_PASSWORD_FROM_SECRET_STORE__", "hunter2-real-password"
        )
        self.assertNotEqual(mutated, self.files["upsmon.conf"],
                            "probe must change the file")
        violations = checker.check_nut_placeholders("upsmon.conf", mutated)
        self.assertTrue(violations, "a real-looking credential must be flagged")

    def test_mandatory_upsmon_keys_cited_and_present_commented(self):
        # decision-briefs §3.2/§4.2(A3): MONITOR + SHUTDOWNCMD +
        # POWERDOWNFLAG (+ MINSUPPLIES) must appear (commented) — the
        # operator must see every knob they will meet.
        text = self.files["upsmon.conf"]
        for needle in ("MONITOR olympus-ups@", "SHUTDOWNCMD",
                       "POWERDOWNFLAG", "MINSUPPLIES 1"):
            self.assertIn(needle, text, needle)

    def test_standalone_mode_documented(self):
        self.assertIn("MODE=standalone", self.files["nut.conf"])

    def test_usbhid_ups_stanza_documented(self):
        self.assertIn("usbhid-ups", self.files["ups.conf"])
        self.assertIn("__UPS_VENDOR_ID__", self.files["ups.conf"])


class RunbookTests(unittest.TestCase):
    """The runbook: §13 ordering, citations, watchdog-disabled-until rule."""

    def setUp(self):
        self.text = RUNBOOK_PATH.read_text(encoding="utf-8")

    def test_cites_the_decision_brief(self):
        self.assertIn("docs/research/decision-briefs.md", self.text)

    def test_quotes_the_phase10_rule(self):
        # DEVELOPMENT_PLAN §13, verbatim.
        self.assertIn("Configure watchdog only after safe behavior", self.text)

    def test_step_ordering_fsd_then_stop_then_powerloss_then_watchdog(self):
        order = [m.group(1) for m in
                 re.finditer(r"^## Step (\d)", self.text, re.MULTILINE)]
        self.assertEqual(order, ["1", "2", "3", "4"])

    def test_step4_names_the_prerequisite(self):
        step4 = self.text.split("## Step 4", 1)[1]
        self.assertIn("steps 1–3", step4)
        self.assertIn("DISABLED", step4)

    def test_fsd_drill_named_as_plug_free(self):
        self.assertIn("upsmon -c fsd", self.text)

    def test_gate_names_present_per_step(self):
        for needle in ("Gate record", "§13", "§11.4"):
            self.assertIn(needle, self.text)

    def test_runbook_is_not_executed_here(self):
        self.assertIn("AUTHORING ONLY", self.text)
        self.assertIn("Pi", self.text)


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
