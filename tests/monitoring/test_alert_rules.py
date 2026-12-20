"""Unit tests for the §12 alert rule matrix (SPR2-A7-03).

Every ARCHITECTURE §12 notification class has a rule; severities are A7
design decisions documented in monitoring/README.md; thresholds come only
from values the integrated modules publish (storage §7.4 levels, backup §8
slack ×2, admission thermal thresholds) or stay disabled (None) until
configuration sets them.  Evaluation is pure: the clock comes from the
context, never from the environment.
"""

from __future__ import annotations

import unittest

from monitoring import (
    DEFAULT_ALERT_POLICY,
    DEFAULT_ALERT_RULES,
    AlertContextError,
    AlertPolicy,
    AlertPolicyError,
    AlertRule,
    AlertSeverity,
    FiredAlert,
    MessageFormatError,
    evaluate_alert_rules,
)


def context(**overrides):
    """A context carrying every §12 signal, all in the no-fire state."""
    fields = dict(
        volumes=[
            {"volume_key": "vol-a", "level": "ok", "mount_point": "/srv/media-a"}
        ],
        admission={"outcome": "allow"},
        media={"download_paused": False},
        backup={
            "failed_jobs": [],
            "stale_folders": [
                {
                    "folder": "phone-photos",
                    "interval_seconds": 3600,
                    "last_successful_sync": "2026-12-20T11:00:00+00:00",
                }
            ],
        },
        storage_events={
            "drive_event_attached": [],
            "drive_event_removed": [],
            "drive_event_unexpected_disconnect": [],
            "eject_event_blocked": [],
            "eject_event_completed": [],
            "migration_event_completed": [],
            "migration_event_failed": [],
        },
        host={
            "temperature_c": 45.0,
            "thermal_throttling": False,
            "container_restarts": 0,
            "available_bandwidth_kbps": 50_000.0,
        },
        now="2026-12-20T12:00:00+00:00",
        telemetry={"stale_sources": []},
    )
    fields.update(overrides)
    return fields


class RuleMatrixTests(unittest.TestCase):
    def test_rules_cover_every_section_12_event_class(self):
        codes = {rule.code for rule in DEFAULT_ALERT_RULES}
        self.assertEqual(
            codes,
            {
                # drive attach / remove / unexpected disconnect
                "drive_attached", "drive_removed", "drive_unexpected_disconnect",
                # drive health or capacity warning
                "storage_capacity_warning", "storage_capacity_critical",
                # download paused under pressure
                "download_paused",
                # playback admission rejected or warned
                "playback_admission_rejected", "playback_admission_warned",
                # backup failure or stale backup
                "backup_job_failed", "backup_stale",
                # migration completion / failure
                "migration_completed", "migration_failed",
                # ejection blocked / completed
                "ejection_blocked", "ejection_completed",
                # container restart loop
                "container_restart_loop",
                # host thermal or network issue
                "host_thermal_issue", "host_thermal_overheat",
                "host_thermal_throttling", "host_network_issue",
                # fail-closed visibility (A7 addition, documented)
                "telemetry_stale",
            },
        )

    def test_severities_are_within_the_published_set(self):
        for rule in DEFAULT_ALERT_RULES:
            self.assertIn(rule.severity, {AlertSeverity.INFO, AlertSeverity.WARNING,
                                          AlertSeverity.CRITICAL})

    def test_quiet_context_fires_nothing(self):
        self.assertEqual(evaluate_alert_rules(context()), [])

    def test_empty_context_fires_nothing(self):
        self.assertEqual(evaluate_alert_rules({}), [])

    def test_evaluation_is_deterministic_and_pure(self):
        first = evaluate_alert_rules(context())
        second = evaluate_alert_rules(context())
        self.assertEqual(first, second)
        self.assertIsNot(first, second)


class VolumeThresholdTests(unittest.TestCase):
    def test_warning_level_fires_only_the_warning_rule(self):
        fired = evaluate_alert_rules(
            context(volumes=[{"volume_key": "vol-a", "level": "warning"}])
        )
        self.assertEqual([alert.code for alert in fired], ["storage_capacity_warning"])
        self.assertIs(fired[0].severity, AlertSeverity.WARNING)

    def test_critical_and_above_fire_both_rules(self):
        for level in ("critical", "protection", "emergency"):
            with self.subTest(level=level):
                fired = evaluate_alert_rules(
                    context(volumes=[{"volume_key": "vol-a", "level": level}])
                )
                self.assertEqual(
                    [alert.code for alert in fired],
                    ["storage_capacity_warning", "storage_capacity_critical"],
                )

    def test_ok_and_notice_levels_fire_nothing(self):
        for level in ("ok", "notice"):
            with self.subTest(level=level):
                self.assertEqual(
                    evaluate_alert_rules(
                        context(volumes=[{"volume_key": "vol-a", "level": level}])
                    ),
                    [],
                )

    def test_mount_point_param_is_marked_sensitive(self):
        fired = evaluate_alert_rules(
            context(volumes=[{"volume_key": "vol-a", "level": "warning",
                              "mount_point": "/srv/media-a"}])
        )
        params = {param.name: param for param in fired[0].params}
        self.assertTrue(params["mount"].sensitive)
        self.assertFalse(params["volume"].sensitive)

    def test_one_alert_per_volume(self):
        fired = evaluate_alert_rules(
            context(volumes=[
                {"volume_key": "vol-a", "level": "critical"},
                {"volume_key": "vol-b", "level": "warning"},
                {"volume_key": "vol-c", "level": "ok"},
            ])
        )
        self.assertEqual(
            [(alert.code, alert.params[0].value) for alert in fired],
            [
                ("storage_capacity_warning", "vol-a"),
                ("storage_capacity_warning", "vol-b"),
                ("storage_capacity_critical", "vol-a"),
            ],
        )

    def test_malformed_volume_context_raises(self):
        cases = [
            {"volumes": ["not-a-dict"]},
            {"volumes": [{"volume_key": "v", "level": "warnning"}]},
            {"volumes": [{"level": "warning"}]},
        ]
        for bad in cases:
            with self.assertRaises(AlertContextError):
                evaluate_alert_rules(context(**bad))


class AdmissionTests(unittest.TestCase):
    def test_rejected_outcome_fires_warning_rule(self):
        fired = evaluate_alert_rules(
            context(admission={"outcome": "temporarily_reject",
                               "reasons": ["stream_cap_reached"]})
        )
        self.assertEqual([alert.code for alert in fired], ["playback_admission_rejected"])
        self.assertIs(fired[0].severity, AlertSeverity.WARNING)
        self.assertEqual(fired[0].params[0].name, "reasons")
        self.assertEqual(fired[0].params[0].value, "stream_cap_reached")

    def test_warned_outcome_fires_info_rule(self):
        fired = evaluate_alert_rules(
            context(admission={"outcome": "allow_with_warning"})
        )
        self.assertEqual([alert.code for alert in fired], ["playback_admission_warned"])
        self.assertIs(fired[0].severity, AlertSeverity.INFO)
        self.assertEqual(fired[0].params, ())

    def test_allow_outcome_fires_nothing(self):
        self.assertEqual(
            evaluate_alert_rules(context(admission={"outcome": "allow"})), []
        )

    def test_unknown_outcome_raises_fail_closed(self):
        with self.assertRaises(AlertContextError):
            evaluate_alert_rules(context(admission={"outcome": "maybe"}))


class MediaAndBackupTests(unittest.TestCase):
    def test_download_paused_fires_info_rule(self):
        fired = evaluate_alert_rules(context(media={"download_paused": True}))
        self.assertEqual([alert.code for alert in fired], ["download_paused"])
        self.assertIs(fired[0].severity, AlertSeverity.INFO)

    def test_wrong_type_for_download_paused_raises(self):
        with self.assertRaises(AlertContextError):
            evaluate_alert_rules(context(media={"download_paused": "yes"}))

    def test_backup_failure_is_critical_with_sensitive_job_and_error(self):
        fired = evaluate_alert_rules(
            context(backup={"failed_jobs": [
                {"job": "user-photos-nightly", "error": "path /home/alice/... failed"},
            ]})
        )
        self.assertEqual([alert.code for alert in fired], ["backup_job_failed"])
        self.assertIs(fired[0].severity, AlertSeverity.CRITICAL)
        flags = {param.name: param.sensitive for param in fired[0].params}
        self.assertTrue(flags["job"])
        self.assertTrue(flags["error"])

    def test_backup_stale_fires_only_beyond_interval_times_slack(self):
        # interval 3600 s, published slack ×2 → stale strictly after 7200 s.
        fired = evaluate_alert_rules(context(
            backup={"stale_folders": [{
                "folder": "phone-photos",
                "interval_seconds": 3600,
                "last_successful_sync": "2026-12-20T10:00:00+00:00",  # 7200 s ago
            }]})
        )
        self.assertEqual(fired, [])  # boundary: exactly interval × slack is fresh

    def test_backup_stale_just_past_the_boundary_fires(self):
        fired = evaluate_alert_rules(context(
            backup={"stale_folders": [{
                "folder": "phone-photos",
                "interval_seconds": 3600,
                "last_successful_sync": "2026-12-20T09:59:59+00:00",  # 7201 s ago
            }]})
        )
        self.assertEqual([alert.code for alert in fired], ["backup_stale"])
        self.assertIs(fired[0].severity, AlertSeverity.WARNING)
        params = {param.name: param for param in fired[0].params}
        self.assertTrue(params["folder"].sensitive)  # folder names are private
        self.assertFalse(params["age_hours"].sensitive)  # an age is not private

    def test_backup_stale_slack_is_policy_configurable(self):
        policy = AlertPolicy(backup_stale_slack_multiplier=3.0)
        fired = evaluate_alert_rules(
            context(backup={"stale_folders": [{
                "folder": "phone-photos",
                "interval_seconds": 3600,
                "last_successful_sync": "2026-12-20T09:00:00+00:00",  # 3h = ×3
            }]}),
            policy,
        )
        self.assertEqual(fired, [])  # exactly ×3 is fresh under the ×3 policy

    def test_backup_stale_requires_now_in_context(self):
        # Missing 'now' → rule skipped (pure evaluation, no clock access).
        without_now = context()
        del without_now["now"]
        fired = evaluate_alert_rules(without_now)
        self.assertNotIn("backup_stale", [alert.code for alert in fired])

    def test_backup_stale_malformed_entries_raise(self):
        cases = [
            {"backup": {"stale_folders": [{"interval_seconds": 3600,
                                           "last_successful_sync":
                                               "2026-12-20T10:00:00+00:00"}]}},
            {"backup": {"stale_folders": [{"folder": "x", "interval_seconds": 0,
                                           "last_successful_sync":
                                               "2026-12-20T10:00:00+00:00"}]}},
            {"backup": {"stale_folders": [{"folder": "x", "interval_seconds": 3600,
                                           "last_successful_sync":
                                               "2026-12-20T10:00:00"}]}},  # naive
        ]
        for bad in cases:
            with self.assertRaises(AlertContextError):
                evaluate_alert_rules(context(**bad))


class StorageEventTests(unittest.TestCase):
    def test_each_storage_event_class_fires_with_expected_severity(self):
        expectations = [
            ("drive_event_attached", "drive_attached", AlertSeverity.INFO),
            ("drive_event_removed", "drive_removed", AlertSeverity.WARNING),
            ("drive_event_unexpected_disconnect", "drive_unexpected_disconnect",
             AlertSeverity.CRITICAL),
            ("eject_event_blocked", "ejection_blocked", AlertSeverity.WARNING),
            ("eject_event_completed", "ejection_completed", AlertSeverity.INFO),
            ("migration_event_completed", "migration_completed", AlertSeverity.INFO),
            ("migration_event_failed", "migration_failed", AlertSeverity.CRITICAL),
        ]
        for trigger, code, severity in expectations:
            with self.subTest(trigger=trigger):
                fired = evaluate_alert_rules(
                    context(storage_events={trigger: [{"volume_key": "vol-a"}]})
                )
                self.assertEqual([alert.code for alert in fired], [code])
                self.assertIs(fired[0].severity, severity)

    def test_drive_mount_params_are_sensitive(self):
        fired = evaluate_alert_rules(
            context(storage_events={"drive_event_removed": [
                {"volume_key": "vol-a", "mount_point": "/srv/media-a"}]})
        )
        params = {param.name: param for param in fired[0].params}
        self.assertTrue(params["mount"].sensitive)

    def test_missing_event_lists_fire_nothing(self):
        fired = evaluate_alert_rules(context())
        self.assertEqual(
            [alert.code for alert in fired if alert.source == "storage"], []
        )


class HostAndTelemetryTests(unittest.TestCase):
    def test_thermal_warning_boundary_uses_published_admission_threshold(self):
        fired = evaluate_alert_rules(context(host={"temperature_c": 75.0}))
        self.assertEqual([alert.code for alert in fired], ["host_thermal_issue"])

    def test_overheat_boundary_fires_the_critical_rule_too(self):
        fired = evaluate_alert_rules(context(host={"temperature_c": 80.0}))
        self.assertEqual(
            [alert.code for alert in fired],
            ["host_thermal_issue", "host_thermal_overheat"],
        )
        self.assertEqual(
            [alert.severity for alert in fired],
            [AlertSeverity.WARNING, AlertSeverity.CRITICAL],
        )

    def test_below_the_published_threshold_fires_nothing(self):
        self.assertEqual(
            evaluate_alert_rules(context(host={"temperature_c": 74.9})), []
        )

    def test_thermal_throttling_is_critical_regardless_of_temperature(self):
        fired = evaluate_alert_rules(
            context(host={"temperature_c": 40.0, "thermal_throttling": True})
        )
        self.assertEqual(
            [alert.code for alert in fired],
            ["host_thermal_throttling"],
        )
        self.assertIs(fired[0].severity, AlertSeverity.CRITICAL)

    def test_container_restart_loop_disabled_by_default(self):
        fired = evaluate_alert_rules(context(host={"container_restarts": 100}))
        self.assertEqual(fired, [])  # no published threshold: rule stays off

    def test_container_restart_loop_fires_once_threshold_is_configured(self):
        policy = AlertPolicy(container_restart_loop_threshold=5)
        self.assertEqual(
            evaluate_alert_rules(context(host={"container_restarts": 5}), policy)[0].code,
            "container_restart_loop",
        )
        self.assertEqual(
            evaluate_alert_rules(context(host={"container_restarts": 4}), policy),
            [],
        )

    def test_container_threshold_below_two_is_refused(self):
        with self.assertRaises(AlertPolicyError):
            AlertPolicy(container_restart_loop_threshold=1)

    def test_network_rule_disabled_until_floor_is_configured(self):
        self.assertEqual(
            evaluate_alert_rules(context(host={"available_bandwidth_kbps": 1.0})), []
        )
        policy = AlertPolicy(network_issue_bandwidth_floor_kbps=10_000.0)
        fired = evaluate_alert_rules(
            context(host={"available_bandwidth_kbps": 9_999.0}), policy
        )
        self.assertEqual([alert.code for alert in fired], ["host_network_issue"])
        self.assertEqual(
            evaluate_alert_rules(
                context(host={"available_bandwidth_kbps": 10_000.0}), policy
            ),
            [],
        )

    def test_telemetry_stale_fires_warning(self):
        fired = evaluate_alert_rules(context(telemetry={"stale_sources": ["disk-io"]}))
        self.assertEqual([alert.code for alert in fired], ["telemetry_stale"])
        self.assertIs(fired[0].severity, AlertSeverity.WARNING)

    def test_empty_stale_sources_fire_nothing(self):
        self.assertEqual(evaluate_alert_rules(context()), [])


class EvaluationContractTests(unittest.TestCase):
    def test_non_dict_context_is_refused(self):
        with self.assertRaises(TypeError):
            evaluate_alert_rules(["not", "a", "dict"])

    def test_wrong_policy_or_rules_types_are_refused(self):
        with self.assertRaises(TypeError):
            evaluate_alert_rules(context(), "not-a-policy")
        with self.assertRaises(TypeError):
            evaluate_alert_rules(context(), rules=[DEFAULT_ALERT_RULES[0]])

    def test_custom_rule_subset_is_evaluated(self):
        subset = tuple(
            rule for rule in DEFAULT_ALERT_RULES if rule.code == "download_paused"
        )
        fired = evaluate_alert_rules(
            context(media={"download_paused": True}), rules=subset
        )
        self.assertEqual([alert.code for alert in fired], ["download_paused"])

    def test_fired_alerts_are_json_serializable(self):
        import json
        fired = evaluate_alert_rules(
            context(volumes=[{"volume_key": "vol-a", "level": "critical"}])
        )
        for alert in fired:
            json.dumps(alert.to_dict())

    def test_alert_policy_validation(self):
        with self.assertRaises(AlertPolicyError):
            AlertPolicy(admission_temperature_warning_c=85.0)
        with self.assertRaises(AlertPolicyError):
            AlertPolicy(backup_stale_slack_multiplier=0.0)
        with self.assertRaises(AlertPolicyError):
            AlertPolicy(network_issue_bandwidth_floor_kbps=-1.0)
        with self.assertRaises(AlertPolicyError):
            AlertPolicy(admission_temperature_warning_c="75")

    def test_default_policy_uses_only_published_or_disabled_values(self):
        policy = DEFAULT_ALERT_POLICY
        self.assertEqual(policy.backup_stale_slack_multiplier, 2.0)
        self.assertEqual(policy.admission_temperature_warning_c, 75.0)
        self.assertEqual(policy.admission_temperature_reject_c, 80.0)
        self.assertIsNone(policy.container_restart_loop_threshold)
        self.assertIsNone(policy.network_issue_bandwidth_floor_kbps)


class AlertRuleValidationTests(unittest.TestCase):
    def test_rules_require_core_fields(self):
        for name, kwargs in [
            ("code", dict(code="", severity=AlertSeverity.INFO, source="x",
                          trigger="t", description="d", template="m")),
            ("severity", dict(code="c", severity="info", source="x",
                              trigger="t", description="d", template="m")),
            ("dedup", dict(code="c", severity=AlertSeverity.INFO, source="x",
                           trigger="t", description="d", template="m",
                           dedup_window_seconds=-1)),
        ]:
            with self.subTest(field=name):
                with self.assertRaises(AlertPolicyError):
                    AlertRule(**kwargs)

    def test_fired_alert_validates_template_and_params(self):
        with self.assertRaises(MessageFormatError):
            FiredAlert(code="c", severity=AlertSeverity.INFO, source="x",
                       template="missing {unknown}", params=())
        with self.assertRaises(MessageFormatError):
            FiredAlert(code="c", severity=AlertSeverity.INFO, source="x",
                       template="{a}", params=())


if __name__ == "__main__":
    unittest.main()
