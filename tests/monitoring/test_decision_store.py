"""Unit tests for the admission decision/policy store (SPR2-A7-06).

``monitoring/decisions.py``: a DEDICATED SQLite database
(``decision-schema`` v1) holding the §9.1 decision log (``DecisionStore``)
and append-only AdmissionPolicy versions (``PolicySnapshotStore``).

Covers: the open contract with N1/N2/F-6 zero-write refusal parity
(sha256 byte-identity of every refused file, stable repeated opens, atomic
recovery DDL, cross-store refusal of a notification DB), the decision
lifecycle (record/get/list filters + cap/ack + audit), the snapshot
fingerprint (stable, order-insensitive, label/stream-title free), policy
snapshot round-trips on live AdmissionPolicy instances, append-only
enforcement, and fail-loud reads of corrupt rows (F-1).
"""

from __future__ import annotations

import dataclasses
import hashlib
import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from uuid import uuid4

from monitoring import (
    DECISION_SCHEMA_NAME,
    DECISION_SCHEMA_STATEMENTS,
    DECISION_SCHEMA_VERSION,
    DECISION_LIST_MAX_LIMIT,
    ActiveStream,
    AdmissionOutcome,
    AdmissionPolicy,
    BackgroundWorkload,
    DEFAULT_ADMISSION_POLICY,
    Decision,
    DecisionNotFound,
    DecisionPermissionError,
    DecisionRecord,
    DecisionSchemaError,
    DecisionStore,
    DecisionValidationError,
    FailClosedAction,
    NotificationStore,
    PolicySnapshot,
    PolicySnapshotNotFound,
    PolicySnapshotStore,
    Reading,
    Reason,
    ResourceSnapshot,
    Trend,
    WorkloadClass,
    evaluate_admission,
    policy_to_json,
    snapshot_fingerprint,
)
from monitoring import decisions as decisions_module


def make_db_path(prefix="decisions"):
    workspace_tmp = (Path(__file__).resolve().parent.parent.parent
                     / "tmp" / "spr2-a7-06-tests")
    token = uuid4().hex[:12]
    try:
        workspace_tmp.mkdir(parents=True, exist_ok=True)
        return workspace_tmp / f"{prefix}-{token}.sqlite3"
    except OSError:
        return Path(tempfile.gettempdir()) / f"olympus-{prefix}-{token}.sqlite3"


def _sha256(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def _objects(path):
    with closing(sqlite3.connect(str(path))) as conn:
        rows = conn.execute(
            "SELECT type, name FROM sqlite_master WHERE name NOT LIKE 'sqlite_%'"
        ).fetchall()
    return sorted(rows)


T0 = "2026-12-30T09:00:00+00:00"
T1 = "2026-12-30T09:05:00+00:00"
PROFILE = "default_conservative_9_4"


def busy_snapshot(**overrides):
    fields = dict(
        cpu_percent=Reading.ok(85.0),
        cpu_load_trend=Trend.STABLE,
        memory_percent=Reading.ok(40.0),
        temperature_c=Reading.ok(60.0),
        thermal_throttling=Reading.ok(False),
        network_available_kbps=Reading.ok(90_000.0),
        disk_read_latency_ms=Reading.ok(5.0),
        disk_queue_depth=Reading.ok(1.0),
        active_streams=(
            ActiveStream(bitrate_kbps=8000.0, is_direct_play=True,
                         label="Alice's Holiday Video 2026.mkv"),
        ),
        requested_bitrate_kbps=6000.0,
        direct_play_possible=True,
        media_is_4k=False,
        background_workloads=(
            BackgroundWorkload(kind=WorkloadClass.MEDIA_DOWNLOADS,
                               label="Private.Show.S01E01"),
        ),
        backup_throttling_permitted=True,
    )
    fields.update(overrides)
    return ResourceSnapshot(**fields)


def warn_decision():
    return Decision(
        outcome=AdmissionOutcome.ALLOW_WITH_WARNING,
        reasons=(Reason(code="cpu_load_high", detail="§9.1 cpu", subject="cpu"),
                 Reason(code="policy_defaults_require_benchmark_evidence")),
    )


def reject_decision():
    return Decision(
        outcome=AdmissionOutcome.TEMPORARILY_REJECT,
        reasons=(Reason(code="stream_cap_reached"),),
    )


class DbTestBase(unittest.TestCase):
    def setUp(self):
        self.path = make_db_path()
        self.addCleanup(self._cleanup, self.path)

    @staticmethod
    def _cleanup(path):
        for suffix in ("", "-wal", "-shm", "-journal"):
            candidate = Path(str(path) + suffix)
            if candidate.exists():
                candidate.unlink()

    def store(self, **kwargs):
        return DecisionStore(self.path, **kwargs)

    def policies(self, **kwargs):
        return PolicySnapshotStore(self.path, **kwargs)


# ---------------------------------------------------------------------------
# Open contract (N1/N2/F-6 zero-write refusal parity)
# ---------------------------------------------------------------------------


class OpenContractTests(DbTestBase):
    def test_fresh_database_gets_decision_schema_v1(self):
        store = self.store()
        self.assertEqual(store.SCHEMA_VERSION, DECISION_SCHEMA_VERSION)
        self.assertEqual(DECISION_SCHEMA_VERSION, 1)
        self.assertEqual(store.authorized_actors, ("admin",))
        names = {name for kind, name in _objects(self.path) if kind == "table"}
        self.assertEqual(names, {"schema_version", "policy_snapshots",
                                 "decisions", "audit_events"})
        with closing(sqlite3.connect(str(self.path))) as conn:
            row = conn.execute("SELECT schema, version FROM schema_version").fetchall()
        self.assertEqual(row, [(DECISION_SCHEMA_NAME, 1)])

    def test_both_stores_share_one_dedicated_database(self):
        self.store()
        before = _sha256(self.path)
        self.policies()          # second class, same file: nothing to change
        self.store()
        self.assertEqual(_sha256(self.path), before)

    def test_reopen_is_stable(self):
        self.store()
        before = _sha256(self.path)
        for _ in range(3):
            self.store()
            self.policies()
        self.assertEqual(_sha256(self.path), before)

    def test_declared_shapes_match_the_ddl(self):
        """The explicit expected-column table can never drift from the DDL."""
        self.store()
        with closing(sqlite3.connect(str(self.path))) as conn:
            for table, columns in decisions_module._EXPECTED_COLUMNS.items():
                with self.subTest(table=table):
                    actual = {row[1] for row in conn.execute(
                        f"PRAGMA table_info({table})")}
                    self.assertEqual(actual, set(columns))

    def _assert_refused_zero_write(self, prepare, *, opener=None):
        prepare(self.path)
        before = _sha256(self.path)
        before_objects = _objects(self.path) if self._is_sqlite() else None
        for _ in range(2):  # repeated refusals stay stable
            for open_store in (opener,) if opener else (DecisionStore,
                                                         PolicySnapshotStore):
                with self.assertRaises(DecisionSchemaError):
                    open_store(self.path)
                self.assertEqual(_sha256(self.path), before,
                                 "a refused open must write nothing")
        if before_objects is not None:
            self.assertEqual(_objects(self.path), before_objects)

    def _is_sqlite(self):
        return Path(self.path).read_bytes()[:16] == b"SQLite format 3\x00"

    def test_wrong_version_is_refused_with_zero_writes(self):
        def prepare(path):
            self.store()
            with closing(sqlite3.connect(str(path))) as conn:
                conn.execute("PRAGMA ignore_check_constraints = ON")
                conn.execute("UPDATE schema_version SET version = 2")
                conn.commit()
        self._assert_refused_zero_write(prepare)

    def test_wrong_schema_name_is_refused(self):
        def prepare(path):
            self.store()
            with closing(sqlite3.connect(str(path))) as conn:
                conn.execute("PRAGMA ignore_check_constraints = ON")
                conn.execute("UPDATE schema_version SET schema = 'other-schema'")
                conn.commit()
        self._assert_refused_zero_write(prepare)

    def test_foreign_table_is_refused_with_or_without_stamp(self):
        def unstamped(path):
            with closing(sqlite3.connect(str(path))) as conn:
                conn.execute("CREATE TABLE users (id INTEGER PRIMARY KEY, name TEXT)")
                conn.execute("INSERT INTO users (name) VALUES ('alice')")
                conn.commit()
        self._assert_refused_zero_write(unstamped)
        self._cleanup(self.path)

        def stamped(path):
            self.store()
            with closing(sqlite3.connect(str(path))) as conn:
                conn.execute("CREATE TABLE extra (x TEXT)")
                conn.commit()
        self._assert_refused_zero_write(stamped)

    def test_foreign_view_or_trigger_is_refused(self):
        def prepare(path):
            self.store()
            with closing(sqlite3.connect(str(path))) as conn:
                conn.execute("CREATE VIEW sneaky AS SELECT * FROM decisions")
                conn.commit()
        self._assert_refused_zero_write(prepare)

    def test_own_named_table_with_foreign_shape_is_refused(self):
        """N1: a name collision with foreign data is never adopted."""
        def prepare(path):
            with closing(sqlite3.connect(str(path))) as conn:
                conn.execute("CREATE TABLE decisions (id INTEGER, payload BLOB)")
                conn.execute("INSERT INTO decisions VALUES (1, x'00')")
                conn.commit()
        self._assert_refused_zero_write(prepare)

    def test_notification_database_is_refused_cross_store(self):
        """A notification-schema DB is not a decision DB (and vice versa):
        dedicated databases never adopt each other's tables."""
        def prepare(path):
            NotificationStore(path)
        self._assert_refused_zero_write(prepare)
        self._cleanup(self.path)
        self.store()
        before = _sha256(self.path)
        with self.assertRaises(Exception) as caught:
            NotificationStore(self.path)
        self.assertEqual(type(caught.exception).__name__, "NotificationSchemaError")
        self.assertEqual(_sha256(self.path), before)

    def test_gutted_same_named_trigger_is_refused(self):
        """SPR2-A8-21 F-2: names alone are not identity — a same-named
        trigger with a neutered body is refused with zero writes."""
        def prepare(path):
            self.store()
            with closing(sqlite3.connect(str(path))) as conn:
                conn.execute("DROP TRIGGER policy_snapshots_no_update")
                conn.execute("CREATE TRIGGER policy_snapshots_no_update"
                             " BEFORE UPDATE ON policy_snapshots BEGIN SELECT 1; END")
                conn.commit()
        self._assert_refused_zero_write(prepare)

    def test_constraint_stripped_table_with_matching_columns_is_refused(self):
        """F-2: a ``decisions`` table with the v1 column NAMES but without its
        CHECK/UNIQUE constraints is not a v1 table."""
        def unstamped(path):
            with closing(sqlite3.connect(str(path))) as conn:
                conn.execute(
                    "CREATE TABLE decisions (id INTEGER PRIMARY KEY, decision_id TEXT,"
                    " outcome TEXT, policy_profile TEXT, policy_version INTEGER,"
                    " reason_codes TEXT, snapshot_fingerprint TEXT, created_at TEXT,"
                    " acknowledged_by TEXT, acknowledged_at TEXT)")
                conn.commit()
        self._assert_refused_zero_write(unstamped)
        self._cleanup(self.path)

        def stamped(path):
            self.store()
            with closing(sqlite3.connect(str(path))) as conn:
                conn.execute("DROP TABLE audit_events")
                conn.execute(
                    "CREATE TABLE audit_events (id INTEGER, occurred_at TEXT, actor TEXT,"
                    " category TEXT, subject TEXT, event TEXT, details TEXT)")
                conn.commit()
        self._assert_refused_zero_write(stamped)

    def test_shipped_ddl_matches_what_sqlite_stores(self):
        """F-2: the normalized sqlite_master.sql of every own object equals the
        shipped DDL (the comparison the open contract relies on)."""
        self.store()
        with closing(sqlite3.connect(str(self.path))) as conn:
            stored = {name: sql for name, sql in conn.execute(
                "SELECT name, sql FROM sqlite_master WHERE sql IS NOT NULL")}
        expected = decisions_module._expected_object_sql()
        self.assertEqual(set(stored), set(expected))
        for name, sql in stored.items():
            with self.subTest(object=name):
                self.assertEqual(decisions_module._normalize_sql(sql), expected[name])

    def test_non_sqlite_file_is_refused_with_zero_writes(self):
        def prepare(path):
            Path(path).write_bytes(b"this is not a database\n" * 64)
        self._assert_refused_zero_write(prepare)

    def test_interrupted_init_with_matching_shapes_is_recovered(self):
        """Only matching v1 shapes receive the (atomic) recovery DDL."""
        with closing(sqlite3.connect(str(self.path))) as conn:
            conn.execute(decisions_module._POLICY_SNAPSHOTS_DDL)
            conn.commit()
        store = self.store()
        names = {name for kind, name in _objects(self.path) if kind == "table"}
        self.assertIn("decisions", names)
        self.assertEqual(store.list_recent(), [])

    def test_authorized_actors_validation(self):
        for bad in ("admin", (), ("",), (" ",), (None,)):
            with self.subTest(bad=bad):
                with self.assertRaises(DecisionValidationError):
                    DecisionStore(self.path, authorized_actors=bad)

    def test_schema_statements_are_exported(self):
        self.assertTrue(all(isinstance(s, str) for s in DECISION_SCHEMA_STATEMENTS))
        self.assertTrue(any("decisions" in s for s in DECISION_SCHEMA_STATEMENTS))


# ---------------------------------------------------------------------------
# Snapshot fingerprint (bounded digest; privacy)
# ---------------------------------------------------------------------------


class FingerprintTests(unittest.TestCase):
    def test_same_inputs_same_digest(self):
        self.assertEqual(snapshot_fingerprint(busy_snapshot()),
                         snapshot_fingerprint(busy_snapshot()))

    def test_digest_is_bounded_hex(self):
        digest = snapshot_fingerprint(busy_snapshot())
        self.assertEqual(len(digest), 64)
        self.assertEqual(digest, digest.lower())
        int(digest, 16)

    def test_numeric_normalization_is_stable(self):
        self.assertEqual(
            snapshot_fingerprint(busy_snapshot(requested_bitrate_kbps=6000)),
            snapshot_fingerprint(busy_snapshot(requested_bitrate_kbps=6000.0)))

    def test_stream_and_workload_order_do_not_change_the_digest(self):
        streams = (ActiveStream(bitrate_kbps=8000.0), ActiveStream(bitrate_kbps=None,
                                                                   is_direct_play=False))
        workloads = (BackgroundWorkload(kind=WorkloadClass.SEEDING),
                     BackgroundWorkload(kind=WorkloadClass.MAINTENANCE))
        a = busy_snapshot(active_streams=streams, background_workloads=workloads)
        b = busy_snapshot(active_streams=tuple(reversed(streams)),
                          background_workloads=tuple(reversed(workloads)))
        self.assertEqual(snapshot_fingerprint(a), snapshot_fingerprint(b))

    def test_labels_never_influence_the_digest_stream_title_privacy(self):
        """§12 privacy: stream titles / workload labels are not §9.1 inputs —
        they are excluded from the canonical form entirely (a digest of a
        low-entropy title would be dictionary-linkable)."""
        renamed = busy_snapshot(
            active_streams=(ActiveStream(bitrate_kbps=8000.0, is_direct_play=True,
                                         label="Something Else Entirely"),),
            background_workloads=(BackgroundWorkload(
                kind=WorkloadClass.MEDIA_DOWNLOADS, label="other"),),
        )
        self.assertEqual(snapshot_fingerprint(busy_snapshot()),
                         snapshot_fingerprint(renamed))
        canonical = decisions_module._snapshot_canonical(busy_snapshot())
        for private in ("Alice", "Holiday", "Private.Show", "label"):
            self.assertNotIn(private, canonical)

    def test_every_admission_input_changes_the_digest(self):
        base = snapshot_fingerprint(busy_snapshot())
        variants = {
            "cpu_percent": Reading.ok(86.0),
            "cpu_load_trend": Trend.RISING,
            "memory_percent": Reading.degraded(40.0),
            "temperature_c": Reading.unknown(),
            "thermal_throttling": Reading.ok(True),
            "network_available_kbps": Reading.ok(1.0),
            "disk_read_latency_ms": Reading.ok(6.0),
            "disk_queue_depth": Reading.ok(2.0),
            "active_streams": (),
            "requested_bitrate_kbps": None,
            "requires_transcode": True,
            "direct_play_possible": None,
            "lower_bitrate_available": True,
            "media_is_4k": True,
            "background_workloads": (),
            "backup_throttling_permitted": False,
            "pressure_sustained": True,
        }
        covered = {f.name for f in dataclasses.fields(ResourceSnapshot)}
        self.assertEqual(set(variants), covered,
                         "every ResourceSnapshot field must be fingerprinted")
        for name, value in variants.items():
            with self.subTest(field=name):
                self.assertNotEqual(
                    snapshot_fingerprint(busy_snapshot(**{name: value})), base)

    def test_non_snapshots_are_refused(self):
        for bad in (None, {}, "snapshot"):
            with self.subTest(bad=bad):
                with self.assertRaises(TypeError):
                    snapshot_fingerprint(bad)


# ---------------------------------------------------------------------------
# Decision lifecycle
# ---------------------------------------------------------------------------


class DecisionLifecycleTests(DbTestBase):
    def test_record_returns_the_committed_record(self):
        store = self.store()
        record = store.record(warn_decision(), snapshot=busy_snapshot(),
                              policy_profile=PROFILE, actor="admission-engine", now=T0)
        self.assertIsInstance(record, DecisionRecord)
        self.assertTrue(record.decision_id.startswith("dec_"))
        self.assertEqual(len(record.decision_id), 36)
        self.assertIs(record.outcome, AdmissionOutcome.ALLOW_WITH_WARNING)
        self.assertEqual(record.reason_codes,
                         ("cpu_load_high", "policy_defaults_require_benchmark_evidence"))
        self.assertEqual(record.snapshot_fingerprint,
                         snapshot_fingerprint(busy_snapshot()))
        self.assertEqual(record.policy_profile, PROFILE)
        self.assertIsNone(record.policy_version)
        self.assertEqual(record.created_at, T0)
        self.assertFalse(record.acknowledged)
        self.assertEqual(store.get(record.decision_id), record)

    def test_live_engine_decision_round_trips(self):
        store = self.store()
        snapshot = busy_snapshot()
        decision = evaluate_admission(snapshot, DEFAULT_ADMISSION_POLICY)
        record = store.record(decision, snapshot=snapshot, policy_profile=PROFILE,
                              actor="admission-engine")
        self.assertIs(record.outcome, decision.outcome)
        self.assertEqual(record.reason_codes, decision.reason_codes)

    def test_decision_ids_are_opaque_and_unique(self):
        store = self.store()
        ids = {store.record(warn_decision(), snapshot=busy_snapshot(),
                            policy_profile=PROFILE, actor="engine").decision_id
               for _ in range(20)}
        self.assertEqual(len(ids), 20)

    def test_no_private_text_is_persisted(self):
        """Only reason CODES are stored — never Reason.detail text, labels or
        stream titles (the whole file is scanned)."""
        store = self.store()
        decision = Decision(outcome=AdmissionOutcome.ALLOW_WITH_WARNING,
                            reasons=(Reason(code="cpu_load_high",
                                            detail="streaming Alice's Holiday"),))
        store.record(decision, snapshot=busy_snapshot(), policy_profile=PROFILE,
                     actor="engine")
        raw = Path(self.path).read_bytes()
        for private in (b"Alice", b"Holiday", b"Private.Show"):
            self.assertNotIn(private, raw)

    def test_record_validation_is_fail_closed_and_writes_nothing(self):
        store = self.store()
        before = _sha256(self.path)
        cases = (
            dict(decision="allow"),
            dict(snapshot={"cpu": 1}),
            dict(policy_profile=""),
            dict(policy_profile="Has Spaces"),
            dict(policy_profile="x" * 65),
            dict(policy_profile=None),
            dict(actor=""),
            dict(actor=None),
            dict(now="2026-12-30T09:00:00"),       # naive: never guessed
            dict(policy_version=0),
            dict(policy_version=True),
            dict(policy_version="1"),
        )
        for case in cases:
            with self.subTest(case=case):
                kwargs = dict(decision=warn_decision(), snapshot=busy_snapshot(),
                              policy_profile=PROFILE, actor="engine", now=T0)
                kwargs.update(case)
                decision = kwargs.pop("decision")
                with self.assertRaises((DecisionValidationError, TypeError)):
                    store.record(decision, **kwargs)
        self.assertEqual(_sha256(self.path), before)

    def test_reason_codes_are_validated_before_any_write(self):
        """SPR2-A8-21 F-3: only the stable §9.1 reason-code vocabulary is
        persisted — free text (a stream title), oversized or unknown codes and
        unbounded lists are refused with nothing written."""
        store = self.store()
        before = _sha256(self.path)
        bad_code_sets = (
            ("Alice's Holiday Video 2026.mkv",),
            ("a" * 10_000,),
            ("cpu_load_high", "x" * 65),
            ("made_up_code",),
            ("CPU_LOAD_HIGH",),
            # N-1: every INPUT code is validated before de-dup — one bad code
            # among many valid repeats still refuses the whole record
            ("metric_unknown",) * 100 + ("Alice's Holiday Video 2026.mkv",),
        )
        for codes in bad_code_sets:
            with self.subTest(codes=codes[0][:20], n=len(codes)):
                decision = Decision(outcome=AdmissionOutcome.ALLOW_WITH_WARNING,
                                    reasons=tuple(Reason(code=c) for c in codes))
                with self.assertRaises(DecisionValidationError):
                    store.record(decision, snapshot=busy_snapshot(),
                                 policy_profile=PROFILE, actor="engine")
        self.assertEqual(_sha256(self.path), before)
        self.assertNotIn(b"Alice", Path(self.path).read_bytes())

    def test_repeated_codes_are_stored_distinct_in_first_seen_order(self):
        """SPR2-A8-25 N-1 (A0 decision): the column holds DISTINCT codes in
        first-seen order — counts are not stored (the fingerprint identifies
        the inputs), so repeats can never push a genuine decision over the
        bound."""
        codes = (("metric_unknown", "cpu_load_high") * 50
                 + ("background_workload_active",) * 20 + ("metric_unknown",))
        decision = Decision(outcome=AdmissionOutcome.ALLOW_WITH_WARNING,
                            reasons=tuple(Reason(code=c) for c in codes))
        store = self.store()
        record = store.record(decision, snapshot=busy_snapshot(),
                              policy_profile=PROFILE, actor="engine")
        expected = ("metric_unknown", "cpu_load_high", "background_workload_active")
        self.assertEqual(record.reason_codes, expected)
        self.assertEqual(store.get(record.decision_id).reason_codes, expected)

    def test_live_engine_output_with_many_workloads_and_unknown_streams_is_recorded(self):
        """N-1 (red-first): ≥ 64 background workloads and ≥ 40 unknown-bitrate
        streams make the engine emit > 64 (repeated) codes; the decision is
        recorded — never lost — with distinct codes in engine order."""
        snapshot = busy_snapshot(
            active_streams=tuple(ActiveStream(bitrate_kbps=None) for _ in range(40)),
            background_workloads=tuple(
                BackgroundWorkload(kind=list(WorkloadClass)[i % len(WorkloadClass)])
                for i in range(64)),
        )
        decision = evaluate_admission(snapshot, DEFAULT_ADMISSION_POLICY)
        self.assertGreater(len(decision.reason_codes),
                           decisions_module.DECISION_MAX_REASON_CODES)
        record = self.store().record(decision, snapshot=snapshot,
                                     policy_profile=PROFILE, actor="engine")
        distinct = tuple(dict.fromkeys(decision.reason_codes))
        self.assertEqual(record.reason_codes, distinct)
        self.assertEqual(len(set(record.reason_codes)), len(record.reason_codes))
        self.assertLessEqual(len(record.reason_codes),
                             decisions_module.DECISION_MAX_REASON_CODES)
        self.assertIn("metric_unknown", record.reason_codes)
        self.assertIn("background_workload_active", record.reason_codes)

    def test_stored_list_bound_stays_as_a_defensive_read_check(self):
        """The 64 bound remains on the STORED list: a tampered row with more
        than 64 entries is refused on read (F-1 loud)."""
        store = self.store()
        rec = store.record(warn_decision(), snapshot=busy_snapshot(),
                           policy_profile=PROFILE, actor="engine")
        too_many = json.dumps(["metric_unknown"] *
                              (decisions_module.DECISION_MAX_REASON_CODES + 1))
        with closing(sqlite3.connect(str(self.path))) as conn:
            conn.execute("UPDATE decisions SET reason_codes = ?", (too_many,))
            conn.commit()
        with self.assertRaises(DecisionValidationError):
            store.get(rec.decision_id)

    def test_vocabulary_matches_the_readme_and_the_live_engine(self):
        """The store's vocabulary is the README's published list, and every
        code the live engine emits across a spread of snapshots is in it."""
        import re
        from monitoring import ADMISSION_REASON_CODES
        readme = (Path(__file__).resolve().parents[2] / "monitoring"
                  / "README.md").read_text(encoding="utf-8")
        section = readme.split("### Reason-code vocabulary (stable)")[1]
        section = section.split("## Policy shape")[0]
        self.assertEqual(set(re.findall(r"`([a-z0-9_]+)`", section)),
                         set(ADMISSION_REASON_CODES))
        seen = set()
        for cpu in (Reading.unknown(), Reading.ok(10.0), Reading.ok(85.0),
                    Reading.ok(95.0), Reading.degraded(50.0)):
            for transcode in (False, True):
                for is_4k in (None, False, True):
                    for dp in (None, False, True):
                        snapshot = busy_snapshot(cpu_percent=cpu,
                                                 requires_transcode=transcode,
                                                 media_is_4k=is_4k,
                                                 direct_play_possible=dp)
                        for policy in (DEFAULT_ADMISSION_POLICY,
                                       AdmissionPolicy(network_reserve_kbps=1e9)):
                            seen.update(evaluate_admission(snapshot, policy).reason_codes)
        seen.update(evaluate_admission(ResourceSnapshot(),
                                       DEFAULT_ADMISSION_POLICY).reason_codes)
        self.assertTrue(seen)
        self.assertLessEqual(seen, set(ADMISSION_REASON_CODES))

    def test_unknown_policy_version_is_refused(self):
        store = self.store()
        with self.assertRaises(DecisionValidationError):
            store.record(warn_decision(), snapshot=busy_snapshot(),
                         policy_profile=PROFILE, actor="engine", policy_version=7)
        self.assertEqual(store.list_recent(), [])

    def test_record_links_an_existing_policy_version(self):
        snap, _ = self.policies().append(DEFAULT_ADMISSION_POLICY, changed_by="admin",
                                          change_reason="baseline")
        record = self.store().record(warn_decision(), snapshot=busy_snapshot(),
                                     policy_profile=PROFILE, actor="engine",
                                     policy_version=snap.policy_version)
        self.assertEqual(record.policy_version, 1)

    def test_get_unknown_id_raises(self):
        store = self.store()
        for bad in ("dec_" + "0" * 32, "nope"):
            with self.subTest(bad=bad):
                with self.assertRaises(DecisionNotFound):
                    store.get(bad)

    def test_list_recent_filters_and_order(self):
        store = self.store()
        a = store.record(warn_decision(), snapshot=busy_snapshot(),
                         policy_profile=PROFILE, actor="engine", now=T0)
        b = store.record(reject_decision(), snapshot=busy_snapshot(),
                         policy_profile=PROFILE, actor="engine", now=T1)
        c = store.record(reject_decision(), snapshot=busy_snapshot(),
                         policy_profile="bench_attested.v2", actor="engine", now=T1)
        ids = lambda rs: [r.decision_id for r in rs]
        self.assertEqual(ids(store.list_recent()), [c.decision_id, b.decision_id,
                                                    a.decision_id])
        self.assertEqual(ids(store.list_recent(
            outcome=AdmissionOutcome.TEMPORARILY_REJECT)), [c.decision_id, b.decision_id])
        self.assertEqual(ids(store.list_recent(policy_profile=PROFILE)),
                         [b.decision_id, a.decision_id])
        self.assertEqual(ids(store.list_recent(
            outcome=AdmissionOutcome.TEMPORARILY_REJECT, policy_profile=PROFILE)),
            [b.decision_id])
        self.assertEqual(ids(store.list_recent(limit=1)), [c.decision_id])
        store.ack(a.decision_id, actor="admin")
        self.assertEqual(ids(store.list_recent(acknowledged=True)), [a.decision_id])
        self.assertEqual(ids(store.list_recent(acknowledged=False)),
                         [c.decision_id, b.decision_id])

    def test_list_cap_and_filter_validation(self):
        store = self.store()
        self.assertEqual(len(store.list_recent(limit=DECISION_LIST_MAX_LIMIT)), 0)
        for bad in (dict(limit=0), dict(limit=-1), dict(limit=True),
                    dict(limit=DECISION_LIST_MAX_LIMIT + 1), dict(limit=1.5),
                    dict(outcome="allow"), dict(policy_profile=""),
                    dict(acknowledged="yes")):
            with self.subTest(bad=bad):
                with self.assertRaises(DecisionValidationError):
                    store.list_recent(**bad)

    def test_default_list_is_capped(self):
        store = self.store()
        for _ in range(decisions_module.DECISION_LIST_DEFAULT_LIMIT + 3):
            store.record(warn_decision(), snapshot=busy_snapshot(),
                         policy_profile=PROFILE, actor="engine")
        self.assertEqual(len(store.list_recent()),
                         decisions_module.DECISION_LIST_DEFAULT_LIMIT)


class AckLifecycleTests(DbTestBase):
    def setUp(self):
        super().setUp()
        self.s = self.store(authorized_actors=("admin", "oncall"))
        self.rec = self.s.record(reject_decision(), snapshot=busy_snapshot(),
                                 policy_profile=PROFILE, actor="engine", now=T0)

    def test_ack_sets_both_stamps_and_is_audited(self):
        acked = self.s.ack(self.rec.decision_id, actor="oncall", now=T1)
        self.assertTrue(acked.acknowledged)
        self.assertEqual(acked.acknowledged_by, "oncall")
        self.assertEqual(acked.acknowledged_at, T1)
        self.assertEqual(self.s.get(self.rec.decision_id), acked)
        events = [e.event for e in self.s.events(subject=self.rec.decision_id)]
        self.assertEqual(events, ["decision_acked", "decision_recorded"])

    def test_repeated_ack_is_an_audited_noop(self):
        first = self.s.ack(self.rec.decision_id, actor="admin", now=T1)
        again = self.s.ack(self.rec.decision_id, actor="oncall")
        self.assertEqual(again, first)  # stamps of the first ack preserved
        self.assertEqual(self.s.events(subject=self.rec.decision_id)[0].event,
                         "decision_ack_noop")

    def test_unauthorized_ack_is_refused_audited_and_writes_no_ack(self):
        with self.assertRaises(DecisionPermissionError):
            self.s.ack(self.rec.decision_id, actor="engine")
        self.assertFalse(self.s.get(self.rec.decision_id).acknowledged)
        refusal = self.s.events(category="acknowledgement")[0]
        self.assertEqual(refusal.event, "decision_ack_refused")
        self.assertIsNone(refusal.subject)
        self.assertEqual(refusal.details["reason"], "actor_not_authorized")

    def test_unknown_id_ack_is_refused_and_audited(self):
        with self.assertRaises(DecisionNotFound):
            self.s.ack("dec_" + "f" * 32, actor="admin")
        refusal = self.s.events(category="acknowledgement")[0]
        self.assertEqual(refusal.details["reason"], "decision_not_found")

    def test_ack_requires_an_actor(self):
        for bad in (None, "", "  "):
            with self.subTest(bad=bad):
                with self.assertRaises(DecisionValidationError):
                    self.s.ack(self.rec.decision_id, actor=bad)


class CorruptRowTests(DbTestBase):
    """F-1: persisted corruption is refused on read and surfaced loudly."""

    def _corrupt(self, sql, *params):
        with closing(sqlite3.connect(str(self.path))) as conn:
            conn.execute("PRAGMA ignore_check_constraints = ON")
            conn.execute(sql, params)
            conn.commit()

    def test_corrupt_decision_rows_raise(self):
        store = self.store()
        rec = store.record(warn_decision(), snapshot=busy_snapshot(),
                           policy_profile=PROFILE, actor="engine", now=T0)
        cases = (
            ("UPDATE decisions SET reason_codes = 'not json'",),
            ("UPDATE decisions SET reason_codes = '[]'",),
            ("UPDATE decisions SET outcome = 'terminate_existing'",),
            ("UPDATE decisions SET created_at = 'yesterday'",),
            ("UPDATE decisions SET acknowledged_by = 'admin'",),   # half an ack
        )
        for (sql,) in cases:
            with self.subTest(sql=sql):
                self._cleanup(self.path)
                store = self.store()
                rec = store.record(warn_decision(), snapshot=busy_snapshot(),
                                   policy_profile=PROFILE, actor="engine", now=T0)
                self._corrupt(sql)
                with self.assertRaises(DecisionValidationError):
                    store.get(rec.decision_id)

    def test_tampered_policy_snapshot_fails_its_digest(self):
        policies = self.policies()
        snap, _ = policies.append(DEFAULT_ADMISSION_POLICY, changed_by="admin",
                                  change_reason="baseline")
        data = policy_to_json(DEFAULT_ADMISSION_POLICY)
        data["cpu_percent_warning"] = 70.0
        with closing(sqlite3.connect(str(self.path))) as conn:
            conn.execute("DROP TRIGGER policy_snapshots_no_update")
            conn.execute("UPDATE policy_snapshots SET policy_json = ?",
                         (json.dumps(data),))
            conn.commit()
        with self.assertRaises(DecisionValidationError):
            policies.get(snap.policy_version)


# ---------------------------------------------------------------------------
# Policy snapshots (append-only versions)
# ---------------------------------------------------------------------------


class PolicySnapshotTests(DbTestBase):
    def test_append_round_trips_live_policies(self):
        store = self.policies()
        custom = AdmissionPolicy(cpu_percent_warning=70.0, cpu_percent_reject=85.0,
                                 unknown_inputs_action=FailClosedAction.TEMPORARILY_REJECT)
        first, created_a = store.append(DEFAULT_ADMISSION_POLICY, changed_by="admin",
                                        change_reason="§9.4 baseline", now=T0)
        second, created_b = store.append(custom, changed_by="admin",
                                         change_reason="weekly review §18", now=T1)
        self.assertTrue(created_a and created_b)
        self.assertIsInstance(first, PolicySnapshot)
        self.assertEqual((first.policy_version, second.policy_version), (1, 2))
        self.assertEqual(store.get(1).policy, DEFAULT_ADMISSION_POLICY)
        self.assertEqual(store.get(2).policy, custom)
        self.assertEqual(store.latest(), second)
        self.assertEqual([s.policy_version for s in store.list()], [2, 1])
        self.assertEqual(second.changed_by, "admin")
        self.assertEqual(second.change_reason, "weekly review §18")
        self.assertEqual(second.created_at, T1)
        self.assertEqual(second.to_dict()["policy"], policy_to_json(custom))
        self.assertEqual(len(second.policy_digest), 64)

    def test_unchanged_policy_is_an_audited_noop(self):
        store = self.policies()
        first, _ = store.append(DEFAULT_ADMISSION_POLICY, changed_by="admin",
                                change_reason="baseline")
        again, created = store.append(AdmissionPolicy(), changed_by="admin",
                                      change_reason="no change")
        self.assertFalse(created)
        self.assertEqual(again, first)
        self.assertEqual(len(store.list()), 1)
        self.assertEqual(store.events()[0].event, "policy_snapshot_unchanged")

    def test_reverting_to_an_older_policy_appends_a_new_version(self):
        store = self.policies()
        store.append(DEFAULT_ADMISSION_POLICY, changed_by="admin", change_reason="a")
        store.append(AdmissionPolicy(cpu_percent_warning=70.0), changed_by="admin",
                     change_reason="b")
        third, created = store.append(DEFAULT_ADMISSION_POLICY, changed_by="admin",
                                      change_reason="revert")
        self.assertTrue(created)
        self.assertEqual(third.policy_version, 3)
        self.assertEqual(third.policy_digest, store.get(1).policy_digest)

    def test_empty_store_reads(self):
        store = self.policies()
        self.assertIsNone(store.latest())
        self.assertEqual(store.list(), [])
        with self.assertRaises(PolicySnapshotNotFound):
            store.get(1)

    def test_append_requires_an_authorized_actor_and_audits_refusals(self):
        store = self.policies()
        with self.assertRaises(DecisionPermissionError):
            store.append(DEFAULT_ADMISSION_POLICY, changed_by="engine",
                         change_reason="sneaky")
        self.assertIsNone(store.latest())
        refusal = store.events()[0]
        self.assertEqual(refusal.event, "policy_snapshot_refused")
        self.assertEqual(refusal.details["reason"], "actor_not_authorized")

    def test_append_validation(self):
        store = self.policies()
        before = _sha256(self.path)
        for case in (dict(policy={"cpu": 1}), dict(change_reason=""),
                     dict(change_reason="x" * 1001), dict(change_reason=None),
                     dict(changed_by=""), dict(now="not-a-time")):
            with self.subTest(case=case):
                kwargs = dict(policy=DEFAULT_ADMISSION_POLICY, changed_by="admin",
                              change_reason="ok")
                kwargs.update(case)
                policy = kwargs.pop("policy")
                with self.assertRaises((DecisionValidationError, TypeError)):
                    store.append(policy, **kwargs)
        self.assertEqual(_sha256(self.path), before)

    def test_snapshots_are_append_only_at_the_database_level(self):
        store = self.policies()
        store.append(DEFAULT_ADMISSION_POLICY, changed_by="admin", change_reason="a")
        with closing(sqlite3.connect(str(self.path))) as conn:
            for sql in ("UPDATE policy_snapshots SET change_reason = 'rewritten'",
                        "DELETE FROM policy_snapshots"):
                with self.subTest(sql=sql):
                    with self.assertRaises(sqlite3.DatabaseError):
                        conn.execute(sql)
        self.assertEqual(store.get(1).change_reason, "a")

    def test_replace_and_upsert_cannot_rewrite_a_snapshot(self):
        """SPR2-A8-21 F-1: REPLACE's implicit delete skips DELETE triggers —
        a BEFORE INSERT guard must abort every rewrite form."""
        store = self.policies()
        snap, _ = store.append(DEFAULT_ADMISSION_POLICY, changed_by="admin",
                               change_reason="genuine")
        forged = AdmissionPolicy(cpu_percent_warning=70.0)
        text, digest = decisions_module._canonical_policy(forged)
        values = (1, 1, text, digest, "mallory", "forged", T1)
        columns = ("(policy_version, format_version, policy_json, policy_digest,"
                   " changed_by, change_reason, created_at)")
        statements = (
            f"INSERT OR REPLACE INTO policy_snapshots {columns} VALUES (?,?,?,?,?,?,?)",
            f"REPLACE INTO policy_snapshots {columns} VALUES (?,?,?,?,?,?,?)",
            f"INSERT INTO policy_snapshots {columns} VALUES (?,?,?,?,?,?,?)"
            " ON CONFLICT(policy_version) DO UPDATE SET policy_json = excluded.policy_json,"
            " policy_digest = excluded.policy_digest, changed_by = excluded.changed_by",
        )
        with closing(sqlite3.connect(str(self.path))) as conn:
            for sql in statements:
                with self.subTest(sql=sql.split(" ")[0:3]):
                    with self.assertRaises(sqlite3.DatabaseError):
                        conn.execute(sql, values)
        reread = store.get(1)
        self.assertEqual(reread, snap)
        self.assertEqual(reread.changed_by, "admin")
        self.assertEqual(reread.policy, DEFAULT_ADMISSION_POLICY)

    def test_new_versions_still_append_after_the_insert_guard(self):
        store = self.policies()
        store.append(DEFAULT_ADMISSION_POLICY, changed_by="admin", change_reason="a")
        second, created = store.append(AdmissionPolicy(cpu_percent_warning=70.0),
                                       changed_by="admin", change_reason="b")
        self.assertTrue(created)
        self.assertEqual(second.policy_version, 2)

    def test_no_mutation_api_exists(self):
        for name in ("update", "delete", "remove", "set_active", "replace"):
            self.assertFalse(hasattr(PolicySnapshotStore, name))


if __name__ == "__main__":
    unittest.main()
