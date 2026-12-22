"""Contract crosscheck: emitter input shapes vs the LIVE packages (SPR2-A7-04).

The emitters consume other modules' published result shapes via duck typing
(no package imports in monitoring source).  This test imports the live
packages at TEST time (read-only) and pins that every attribute the
emitters read still exists with the documented type — shape drift fails the
build (same pattern as media/throttling.py's ContractCrosscheckTests, whose
helpers arrive via a tests-dir sys.path insert — tests/ trees are not
packages in this repo).

Pinned per emitter:

* ``emit_storage_thresholds`` — storage ``ThresholdDecision``: ``level``
  (member of the published §7.4 levels) + optional ``note`` (str).
* ``emit_eject_outcome`` — storage ``EjectDecision``: ``authorized`` (bool),
  ``reasons`` (each exposing ``code``); ``EjectAuthorization`` accepted via
  its ``decision`` attribute.
* ``emit_migration_outcome`` — plain contract (completed/failed + keys): no
  live dataclass ships the executor result; nothing to pin.
* ``emit_admission_decision`` — monitoring ``Decision``: ``outcome``
  (published AdmissionOutcome) + ``reasons`` (each exposing ``code``).
"""

from __future__ import annotations

import dataclasses
import pathlib
import secrets
import sys
import unittest

import backup  # noqa: E402  (read-only, test-time import of live shapes)
import backup.policy  # noqa: E402  (explicit: backup/__init__ re-exports nothing)
import monitoring  # noqa: E402
import monitoring.decision  # noqa: E402  (explicit: submodule attribute access)
import storage  # noqa: E402
import storage.eject  # noqa: E402  (explicit: storage/__init__ may not bind it)
import storage.migration  # noqa: E402
import storage.thresholds  # noqa: E402

# The shim helper module lives beside this file; tests/ modules import each
# other via an explicit sys.path insert (media/tests_transport.py pattern).
_TESTS_DIR = str(pathlib.Path(__file__).resolve().parent)
if _TESTS_DIR not in sys.path:
    sys.path.insert(0, _TESTS_DIR)

from monitoring import (  # noqa: E402
    DEFAULT_ALERT_RULES,
    NotificationStore,
    emit_admission_decision,
    emit_backup_refusal,
    emit_eject_outcome,
    emit_storage_thresholds,
)
from monitoring.emitters import (  # noqa: E402
    _ADMISSION_OUTCOMES,
    _CRITICAL_LEVELS,
    _STORAGE_LEVELS,
    _WARNING_LEVELS,
)


def _fixture_db_path():
    """Unique fixture DB under the repo tmp dir (test_emitters pattern).

    ``:memory:`` databases die with their connection and cannot exercise the
    store's real BEGIN IMMEDIATE path across two opens; shared fixed paths
    drift between runs — so every store here is a dedicated temp file with
    per-test cleanup.
    """
    workspace_tmp = (pathlib.Path(__file__).resolve().parents[2]
                     / "tmp" / "spr2-a7-04-tests")
    workspace_tmp.mkdir(parents=True, exist_ok=True)
    return workspace_tmp / f"xcheck-{secrets.token_hex(6)}.sqlite3"


class NotificationStoreForTest:
    """Thin adapter: the integrated store behind a duck-typed emit()."""

    def __init__(self, path):
        self._store = NotificationStore(path)

    def emit(self, alert, *, actor, now=None):
        return self._store.emit(alert, actor=actor, now=now)


class CrosscheckBase(unittest.TestCase):
    def setUp(self):
        self._paths = []

    def store(self) -> NotificationStoreForTest:
        path = _fixture_db_path()
        self._paths.append(path)
        return NotificationStoreForTest(path)

    def tearDown(self):
        for path in self._paths:
            for suffix in ("", "-wal", "-shm", "-journal"):
                candidate = pathlib.Path(str(path) + suffix)
                if candidate.exists():
                    candidate.unlink()


class StorageThresholdShapeTests(CrosscheckBase):
    def test_live_levels_are_the_published_storage_levels(self):
        live = {level.value for level in storage.ThresholdLevel}
        self.assertEqual(live, set(_STORAGE_LEVELS))

    def test_threshold_decision_level_is_usable(self):
        decision = storage.thresholds.evaluate_thresholds(
            storage.thresholds.UsageSnapshot(
                used_bytes=1_700_000_000_000, capacity_bytes=2_000_000_000_000,
            ))
        # attribute + value the emitter reads (warning boundary, live policy)
        level_value = getattr(decision.level, "value", decision.level)
        self.assertIn(level_value, _STORAGE_LEVELS)

    def test_emitter_consumes_the_live_threshold_decision(self):
        decision = storage.thresholds.evaluate_thresholds(
            storage.thresholds.UsageSnapshot(
                used_bytes=1_600_000_000_000, capacity_bytes=2_000_000_000_000,
            ))  # 80 % → warning
        emitted = emit_storage_thresholds(
            self.store(),
            volume_key="vol-x", threshold_report=decision, actor="threshold-engine",
        )
        self.assertEqual(
            [item.code for item in emitted], ["storage_capacity_warning"]
        )

    def test_emitter_consumes_the_live_threshold_decision_critical(self):
        decision = storage.thresholds.evaluate_thresholds(
            storage.thresholds.UsageSnapshot(
                used_bytes=1_900_000_000_000, capacity_bytes=2_000_000_000_000,
            ))  # 95 % → emergency
        emitted = emit_storage_thresholds(
            self.store(),
            volume_key="vol-x", threshold_report=decision, actor="threshold-engine",
        )
        self.assertEqual(
            [item.code for item in emitted],
            ["storage_capacity_warning", "storage_capacity_critical"],
        )

    def test_warning_and_critical_level_sets_are_the_documented_partition(self):
        self.assertTrue(set(_WARNING_LEVELS).issubset(_STORAGE_LEVELS))
        self.assertTrue(set(_CRITICAL_LEVELS).issubset(_WARNING_LEVELS))


class EjectShapeTests(CrosscheckBase):
    def test_live_eject_decision_shape_is_usable(self):
        # Build a genuine EjectDecision-shaped stand-in via the live module's
        # public dataclasses (read-only; no coordinator execution).
        decision = storage.eject.EjectDecision(
            authorized=False,
            volume_key="vol-a",
            state="registered",
            reasons=(storage.eject.EjectReason(
                code="blocker_present", detail="an open file blocks unmounting",
            ),),
        )
        emitted = emit_eject_outcome(
            self.store(),
            volume_key="vol-a", decision_shape=decision, actor="eject-service",
        )
        self.assertEqual(emitted.code, "ejection_blocked")
        params = {param.name: param for param in emitted.record.params}
        self.assertEqual(params["reasons"].value, "blocker_present")

    def test_eject_authorization_unwraps_its_decision_attribute(self):
        decision = storage.eject.EjectDecision(
            authorized=True, volume_key="vol-a", state="registered",
        )
        authorization_shape = type("AuthorizationShape", (), {
            "decision": decision,
        })()
        emitted = emit_eject_outcome(
            self.store(),
            volume_key="vol-a", decision_shape=authorization_shape,
            actor="eject-service",
        )
        self.assertEqual(emitted.code, "ejection_completed")

    def test_eject_reason_shape_is_pinned(self):
        # The emitter reads only 'code' off each reason; the live EjectReason
        # must still expose it as a non-empty str (getattr contract).
        reason = storage.eject.EjectReason(code="ok", detail="fine")
        self.assertTrue(getattr(reason, "code"))

    def test_eject_decision_fields_the_emitter_reads_are_live(self):
        # Drift pin: the emitter reads .authorized and .reasons off the live
        # dataclass — both must remain fields with the published semantics.
        fields = set(storage.eject.EjectDecision.__dataclass_fields__)
        self.assertTrue({"authorized", "volume_key", "state", "reasons"}
                        .issubset(fields))


class AdmissionShapeTests(CrosscheckBase):
    def test_live_decision_outcomes_are_the_published_set(self):
        live = {outcome.value for outcome in monitoring.decision.AdmissionOutcome}
        self.assertEqual(live, set(_ADMISSION_OUTCOMES))

    def test_emitter_consumes_the_live_admission_decision(self):
        from tests_media_helpers_shim import reject_snapshot
        decision = reject_snapshot()
        emitted = emit_admission_decision(
            self.store(),
            decision_shape=decision, actor="admission-service",
        )
        self.assertEqual(emitted.code, "playback_admission_rejected")

    def test_emitter_consumes_a_warned_live_decision(self):
        from tests_media_helpers_shim import warn_snapshot
        decision = warn_snapshot()
        emitted = emit_admission_decision(
            self.store(),
            decision_shape=decision, actor="admission-service",
        )
        self.assertEqual(emitted.code, "playback_admission_warned")

    def test_live_reason_shape_exposes_code(self):
        # Drift pin: emit_admission_decision reads .code off every Reason.
        reason = monitoring.decision.Reason(
            code="stream_cap_reached", detail="cap", subject=None,
        )
        self.assertEqual(reason.code, "stream_cap_reached")


class MigrationShapeTests(unittest.TestCase):
    def test_migration_executor_result_is_a_plain_contract(self):
        # storage/migration.py ships no completed/failed result dataclass —
        # the copy/verify engine is Pi-gated; the executor reports plain
        # strings. Documented; nothing to pin beyond the emitter's own
        # strict validation (per-emitter matrix covers it).
        # (assertFalse(hasattr(...)) rather than assertNotHasAttr: that
        # assertion helper is Python 3.14+ only and this suite runs green
        # under BOTH pinned runtimes, including 3.12.14.)
        self.assertFalse(hasattr(storage.migration.MigrationPreflight, "execute"))
        self.assertFalse(hasattr(storage.migration, "MigrationOutcome"))


class BackupShapeTests(unittest.TestCase):
    def test_refusal_kind_tokens_never_collide_with_published_rules(self):
        from monitoring import BACKUP_REFUSAL_KINDS
        rule_codes = {rule.code for rule in DEFAULT_ALERT_RULES}
        for kind in BACKUP_REFUSAL_KINDS:
            # kinds are refusal *kinds* (emitter vocabulary), never rule codes
            self.assertNotIn(kind, rule_codes)

    def test_prune_candidate_shape_is_not_an_emitter_input(self):
        # emit_backup_refusal consumes (kind, folder, detail, age_hours,
        # limit_hours) — plain values; the live PruneCandidate is a
        # backup-internal shape the emitter deliberately does NOT consume
        # (folder names arrive as strings).
        candidate_fields = {
            field.name for field in dataclasses.fields(backup.policy.PruneCandidate)
        }
        self.assertEqual(candidate_fields, {"folder", "rel_path", "archived_at",
                                            "size_bytes"})
        # every live field is a plain str except size_bytes — the emitter's
        # string-folder contract stays satisfiable from this shape.
        str_typed = {f.name for f in dataclasses.fields(
            backup.policy.PruneCandidate) if f.type in ("str", str)}
        self.assertEqual(str_typed, {"folder", "rel_path", "archived_at"})


if __name__ == "__main__":
    unittest.main()
