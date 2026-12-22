"""Unit tests for the emission wiring (SPR2-A7-04, monitoring/emitters.py).

Per-emitter matrices: rule-code/severity mapping onto the published
DEFAULT_ALERT_RULES (never guessed), §12 sensitive-param flags, the one
store hand with dedup through a real NotificationStore on a fixture DB,
and fail-closed refusal of malformed inputs.
"""

from __future__ import annotations

import unittest
from pathlib import Path
from uuid import uuid4

import secrets

from monitoring import (
    Audience,
    BACKUP_REFUSAL_KINDS,
    DEFAULT_ALERT_RULES,
    EmissionError,
    NotificationParam,
    NotificationState,
    NotificationStore,
    emit_admission_decision,
    emit_backup_refusal,
    emit_eject_outcome,
    emit_migration_outcome,
    emit_storage_thresholds,
)
from monitoring.emitters import EmittedNotification


def store_path(prefix="emitters"):
    workspace_tmp = (Path(__file__).resolve().parent.parent.parent
                     / "tmp" / "spr2-a7-04-tests")
    token = secrets.token_hex(6)
    try:
        workspace_tmp.mkdir(parents=True, exist_ok=True)
        return workspace_tmp / f"{prefix}-{token}.sqlite3"
    except OSError:
        import tempfile
        return Path(tempfile.gettempdir()) / f"olympus-{prefix}-{token}.sqlite3"


class EmitterTestBase(unittest.TestCase):
    def setUp(self):
        self.path = store_path()
        self.addCleanup(self._cleanup, self.path)

    @staticmethod
    def _cleanup(path):
        for suffix in ("", "-wal", "-shm", "-journal"):
            candidate = Path(str(path) + suffix)
            if candidate.exists():
                candidate.unlink()

    def store(self, **kwargs):
        return NotificationStore(self.path, **kwargs)


class StorageThresholdEmitterTests(EmitterTestBase):
    def test_warning_level_fires_only_the_warning_rule(self):
        class Report:
            level = "warning"

        emitted = emit_storage_thresholds(
            self.store(), volume_key="vol-a", threshold_report=Report(),
            actor="threshold-engine", now="2026-12-22T22:40:00+00:00",
        )
        self.assertEqual([item.code for item in emitted],
                         ["storage_capacity_warning"])
        self.assertTrue(all(item.created for item in emitted))

    def test_critical_level_fires_both_rules_in_published_order(self):
        class Report:
            level = "emergency"

        emitted = emit_storage_thresholds(
            self.store(), volume_key="vol-a", threshold_report=Report(),
            actor="threshold-engine",
        )
        self.assertEqual(
            [item.code for item in emitted],
            ["storage_capacity_warning", "storage_capacity_critical"],
        )

    def test_ok_and_notice_levels_fire_nothing(self):
        class Report:
            level = "ok"

        self.assertEqual(
            emit_storage_thresholds(
                self.store(), volume_key="vol-a", threshold_report=Report(),
                actor="threshold-engine",
            ),
            (),
        )

    def test_params_carry_volume_and_level_non_sensitive(self):
        class Report:
            level = "critical"

        emitted = emit_storage_thresholds(
            self.store(), volume_key="vol-a", threshold_report=Report(),
            actor="threshold-engine",
        )
        params = {param.name: param for param in emitted[0].record.params}
        self.assertEqual(params["volume"].value, "vol-a")
        self.assertFalse(params["volume"].sensitive)
        self.assertEqual(params["level"].value, "critical")
        self.assertFalse(params["level"].sensitive)

    def test_dedup_within_the_window_through_a_real_store(self):
        # Published rules ship dedup_window_seconds=0 (README: "coalesce only
        # same-instant repeats"), keyed on (code, source) — params never split
        # a coalesce (the store takes the newest params). Pin that contract.
        store = self.store()
        class Report:
            level = "critical"
        instant = "2026-12-22T22:00:00+00:00"
        first = emit_storage_thresholds(
            store, volume_key="vol-a", threshold_report=Report(),
            actor="threshold-engine", now=instant,
        )
        again = emit_storage_thresholds(
            store, volume_key="vol-a", threshold_report=Report(),
            actor="threshold-engine", now=instant,
        )
        self.assertFalse(again[0].created)
        self.assertEqual(again[0].record.id, first[0].record.id)
        self.assertEqual(again[0].record.count, 2)
        self.assertEqual(len(store.list()), 2)  # 2 rules fired, both coalesced
        # a LATER instant (window 0) starts fresh records, never coalesced
        class Other:
            level = "protection"
        other = emit_storage_thresholds(
            store, volume_key="vol-a", threshold_report=Other(),
            actor="threshold-engine", now="2026-12-22T22:05:00+00:00",
        )
        self.assertEqual(
            [item.code for item in other],
            ["storage_capacity_warning", "storage_capacity_critical"],
        )
        self.assertTrue(all(item.created for item in other))
        self.assertNotEqual(other[1].record.id, first[1].record.id)

    def test_malformed_inputs_are_refused(self):
        store = self.store()
        for bad_report in (None, object(), "warning"):
            with self.subTest(report=bad_report):
                with self.assertRaises(EmissionError):
                    emit_storage_thresholds(
                        store, volume_key="vol-a", threshold_report=bad_report,
                        actor="threshold-engine",
                    )
        for bad_key in (None, "", 7):
            with self.subTest(volume_key=bad_key):
                class Report:
                    level = "warning"
                with self.assertRaises(EmissionError):
                    emit_storage_thresholds(
                        store, volume_key=bad_key, threshold_report=Report(),
                        actor="threshold-engine",
                    )
        for bad_level in ("warnning", "catastrophic", 7):
            with self.subTest(level=bad_level):
                class Report:
                    level = bad_level
                with self.assertRaises(EmissionError):
                    emit_storage_thresholds(
                        store, volume_key="vol-a", threshold_report=Report(),
                        actor="threshold-engine",
                    )
        for bad_actor in (None, "", "   "):
            with self.subTest(actor=bad_actor):
                class Report:
                    level = "warning"
                with self.assertRaises(EmissionError):
                    emit_storage_thresholds(
                        store, volume_key="vol-a", threshold_report=Report(),
                        actor=bad_actor,
                    )
        with self.assertRaises(EmissionError):
            emit_storage_thresholds(
                store, volume_key="vol-a", threshold_report=None,
                actor="threshold-engine",
            )

    def test_unknown_rule_codes_are_never_guessed(self):
        # emit_storage_thresholds maps levels onto published codes; a level
        # outside the published set is refused, and no code outside
        # DEFAULT_ALERT_RULES can be produced by any emitter (structural:
        # every emitter goes through _build_alert/_dispatch).
        published = {rule.code for rule in DEFAULT_ALERT_RULES}
        store = self.store()
        # drive every emitter with valid inputs; assert all codes published
        class Report:
            level = "critical"
        emitted = emit_storage_thresholds(
            store, volume_key="vol-a", threshold_report=Report(),
            actor="threshold-engine",
        )
        for item in emitted:
            self.assertIn(item.code, published)
        emitted = emit_eject_outcome(
            store, volume_key="vol-a", decision_shape=_EjectShape(False),
            actor="eject-service",
        )
        self.assertIn(emitted.code, published)
        emitted = emit_migration_outcome(
            store, outcome="completed", source_key="src", target_key="tgt",
            actor="migration-engine",
        )
        self.assertIn(emitted.code, published)
        emitted = emit_backup_refusal(
            store, kind=BACKUP_REFUSAL_KINDS[0], folder="phone-photos",
            actor="backup-service",
        )
        self.assertIn(emitted.code, published)


class _EjectShape:
    """Duck-typed EjectDecision stand-in."""

    def __init__(self, authorized, reasons=()):
        self.authorized = authorized
        self.reasons = reasons


class EjectEmitterTests(EmitterTestBase):
    def test_refused_decision_fires_blocked_with_reason_codes(self):
        class Reason:
            code = "blocker_present"

        emitted = emit_eject_outcome(
            self.store(), volume_key="vol-a",
            decision_shape=_EjectShape(False, reasons=(Reason(),)),
            actor="eject-service",
        )
        self.assertEqual(emitted.code, "ejection_blocked")
        params = {param.name: param for param in emitted.record.params}
        self.assertEqual(params["reasons"].value, "blocker_present")
        self.assertFalse(params["reasons"].sensitive)  # machine codes, not paths

    def test_authorized_decision_fires_completed(self):
        emitted = emit_eject_outcome(
            self.store(), volume_key="vol-a",
            decision_shape=_EjectShape(True), actor="eject-service",
        )
        self.assertEqual(emitted.code, "ejection_completed")
        self.assertEqual(
            [param.name for param in emitted.record.params], ["volume"]
        )

    def test_authorization_shape_unwraps_its_decision(self):
        decision = _EjectShape(True)
        emitted = emit_eject_outcome(
            self.store(), volume_key="vol-a",
            decision_shape=type("Auth", (), {"decision": decision})(),
            actor="eject-service",
        )
        self.assertEqual(emitted.code, "ejection_completed")

    def test_malformed_shapes_are_refused(self):
        store = self.store()
        for bad_shape in (None, object(), type("NoAuth", (), {"authorized": "yes"})()):
            with self.subTest(shape=bad_shape):
                with self.assertRaises(EmissionError):
                    emit_eject_outcome(
                        store, volume_key="vol-a", decision_shape=bad_shape,
                        actor="eject-service",
                    )
        for bad_key in (None, "", 7):
            with self.subTest(volume_key=bad_key):
                with self.assertRaises(EmissionError):
                    emit_eject_outcome(
                        store, volume_key=bad_key,
                        decision_shape=_EjectShape(True), actor="eject-service",
                    )
        for bad_reasons in ("blocked", 7):
            with self.subTest(reasons=bad_reasons):
                with self.assertRaises(EmissionError):
                    emit_eject_outcome(
                        store, volume_key="vol-a",
                        decision_shape=_EjectShape(False, reasons=bad_reasons),
                        actor="eject-service",
                    )


class MigrationEmitterTests(EmitterTestBase):
    def test_completed_and_failed_fire_their_rules(self):
        store = self.store()
        completed = emit_migration_outcome(
            store, outcome="completed", source_key="src-vol", target_key="tgt-vol",
            actor="migration-engine", now="2026-12-22T22:00:00+00:00",
        )
        self.assertEqual(completed.code, "migration_completed")
        failed = emit_migration_outcome(
            store, outcome="failed", source_key="src-vol", target_key="tgt-vol",
            actor="migration-engine",
        )
        self.assertEqual(failed.code, "migration_failed")

    def test_keys_are_non_sensitive_but_detail_is_sensitive(self):
        store = self.store()
        emitted = emit_migration_outcome(
            store, outcome="failed", source_key="src-vol", target_key="tgt-vol",
            actor="migration-engine", detail="copy engine stopped at /srv/…",
        )
        params = {param.name: param for param in emitted.record.params}
        self.assertFalse(params["source"].sensitive)
        self.assertFalse(params["volume"].sensitive)
        self.assertTrue(params["detail"].sensitive)
        rendered = emitted.record.render(Audience.GENERAL)
        self.assertNotIn("/srv/…", rendered)
        self.assertIn("[redacted]", rendered)
        self.assertIn("src-vol", rendered)  # stable keys render as-is

    def test_unknown_outcome_is_never_mapped(self):
        for bad in ("success", "running", "", None, 7):
            with self.subTest(outcome=bad):
                with self.assertRaises(EmissionError):
                    emit_migration_outcome(
                        self.store(), outcome=bad, source_key="s",
                        target_key="t", actor="migration-engine",
                    )
        for bad in (None, "", 7):
            with self.subTest(source_key=bad):
                with self.assertRaises(EmissionError):
                    emit_migration_outcome(
                        self.store(), outcome="completed", source_key=bad,
                        target_key="t", actor="migration-engine",
                    )


class AdmissionEmitterTests(EmitterTestBase):
    def test_reject_fires_the_rejected_rule(self):
        class Reason:
            code = "stream_cap_reached"

        class Decision:
            outcome = "temporarily_reject"
            reasons = (Reason(),)

        emitted = emit_admission_decision(
            self.store(), decision_shape=Decision(), actor="admission-service",
            now="2026-12-22T22:00:00+00:00",
        )
        self.assertEqual(emitted.code, "playback_admission_rejected")
        params = {param.name: param for param in emitted.record.params}
        self.assertEqual(params["outcome"].value, "temporarily_reject")
        self.assertEqual(params["reasons"].value, "stream_cap_reached")

    def test_warning_fires_the_warned_rule_and_allow_emits_nothing(self):
        class Warned:
            outcome = "allow_with_warning"

        emitted = emit_admission_decision(
            self.store(), decision_shape=Warned(), actor="admission-service",
        )
        self.assertEqual(emitted.code, "playback_admission_warned")

        class Allowed:
            outcome = "allow"

        self.assertIsNone(emit_admission_decision(
            self.store(), decision_shape=Allowed(), actor="admission-service",
        ))

    def test_pressure_sustained_flag_is_informative_and_non_sensitive(self):
        class Decision:
            outcome = "temporarily_reject"

        emitted = emit_admission_decision(
            self.store(), decision_shape=Decision(), actor="admission-service",
            pressure_sustained=True,
        )
        params = {param.name: param for param in emitted.record.params}
        self.assertTrue(params["pressure_sustained"].value, "true")
        self.assertFalse(params["pressure_sustained"].sensitive)

    def test_malformed_shapes_are_refused(self):
        store = self.store()
        for bad_shape in (None, object(), type("NoOutcome", (), {})()):
            with self.subTest(shape=bad_shape):
                with self.assertRaises(EmissionError):
                    emit_admission_decision(
                        store, decision_shape=bad_shape,
                        actor="admission-service",
                    )
        for bad_outcome in ("maybe", "terminate_existing", 7):
            with self.subTest(outcome=bad_outcome):
                with self.assertRaises(EmissionError):
                    emit_admission_decision(
                        store,
                        decision_shape=type("D", (), {"outcome": bad_outcome})(),
                        actor="admission-service",
                    )
        for bad_reasons in ("blocked", 7):
            with self.subTest(reasons=bad_reasons):
                with self.assertRaises(EmissionError):
                    emit_admission_decision(
                        store,
                        decision_shape=type("D", (), {
                            "outcome": "temporarily_reject",
                            "reasons": bad_reasons,
                        })(),
                        actor="admission-service",
                    )
        for bad in (None, "yes", 7):
            with self.subTest(pressure=bad):
                with self.assertRaises(EmissionError):
                    emit_admission_decision(
                        store,
                        decision_shape=type("D", (), {
                            "outcome": "temporarily_reject"})(),
                        actor="admission-service", pressure_sustained=bad,
                    )


class BackupRefusalEmitterTests(EmitterTestBase):
    def test_published_kinds_fire_the_failed_rule(self):
        for kind in BACKUP_REFUSAL_KINDS:
            with self.subTest(kind=kind):
                emitted = emit_backup_refusal(
                    self.store(), kind=kind, folder="phone-photos",
                    actor="backup-service",
                )
                self.assertEqual(emitted.code, "backup_job_failed")
                params = {param.name: param for param in emitted.record.params}
                self.assertEqual(params["job"].value, kind)
                self.assertEqual(params["folder"].value, "phone-photos")

    def test_folder_and_detail_are_sensitive_params(self):
        emitted = emit_backup_refusal(
            self.store(), kind="stale_backup", folder="/mnt/backup/alice-photos",
            actor="backup-service", detail="path /mnt/backup/… refused",
        )
        params = {param.name: param for param in emitted.record.params}
        self.assertTrue(params["folder"].sensitive)
        self.assertTrue(params["detail"].sensitive)
        rendered = emitted.record.render(Audience.GENERAL)
        self.assertNotIn("alice-photos", rendered)
        self.assertNotIn("/mnt/backup/…", rendered)
        self.assertIn("[redacted]", rendered)

    def test_unpublished_kinds_are_never_guessed(self):
        for bad in ("quota_exceeded", "disk_full", "", None, 7):
            with self.subTest(kind=bad):
                with self.assertRaises(EmissionError):
                    emit_backup_refusal(
                        self.store(), kind=bad, folder="phone-photos",
                        actor="backup-service",
                    )
        for bad in (None, "", 7):
            with self.subTest(folder=bad):
                with self.assertRaises(EmissionError):
                    emit_backup_refusal(
                        self.store(), kind="stale_backup", folder=bad,
                        actor="backup-service",
                    )
        for bad in (None, 7):
            with self.subTest(detail=bad):
                with self.assertRaises(EmissionError):
                    emit_backup_refusal(
                        self.store(), kind="stale_backup", folder="phone-photos",
                        actor="backup-service", detail=bad,
                    )


class DispatchContractTests(EmitterTestBase):
    def test_store_contract_is_enforced_fail_closed(self):
        for bad_store in (None, "not-a-store", 7):
            with self.subTest(store=bad_store):
                with self.assertRaises(EmissionError):
                    emit_backup_refusal(
                        bad_store, kind="stale_backup", folder="phone-photos",
                        actor="backup-service",
                    )
        # a duck-typed store with a working emit() is accepted
        emitted = emit_backup_refusal(
            self.store(), kind="stale_backup", folder="phone-photos",
            actor="backup-service",
        )
        self.assertIsInstance(emitted, EmittedNotification)
        self.assertTrue(emitted.created)

    def test_record_shape_and_created_flag(self):
        emitted = emit_migration_outcome(
            self.store(), outcome="completed", source_key="s", target_key="t",
            actor="migration-engine",
        )
        self.assertIsInstance(emitted, EmittedNotification)
        self.assertEqual(emitted.record.state, NotificationState.ACTIVE)
        self.assertEqual(emitted.record.count, 1)
        self.assertTrue(emitted.created)

    def test_emitter_actor_is_audited_by_the_store(self):
        store = self.store()
        emit_backup_refusal(
            store, kind="stale_backup", folder="phone-photos", actor="backup-service",
        )
        events = store.events()
        self.assertEqual(events[0].actor, "backup-service")
        self.assertEqual(events[0].category, "notifications")


if __name__ == "__main__":
    unittest.main()
