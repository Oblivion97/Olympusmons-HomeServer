"""Unit tests for the pure recovery model (SPR2-A5-01, ARCHITECTURE §11.3).

The binding invariants under test (brief SPR2-A5-01 acceptance criteria 2–3):

1. **Manifest completeness** — ``RecoveryManifest`` holds exactly one item per
   §11.3 category in canonical order; any missing, unknown, duplicated or
   out-of-order category refuses construction (``ManifestIncomplete``).
2. **Restore-plan ordering** — ordered steps with prerequisites, per-step
   verification gates, the ordering rules (databases before services that
   depend on them, config before data, §11.4 volume validation before
   service start); out-of-order plans are refused (``PlanError``), never
   reordered.
3. **Secret-item rules** — secret locations demand ``contains_secrets`` and
   ``encrypted_required``; NO secret VALUES are accepted anywhere in the
   model (``SecretValueRefused``) — placeholders only.
4. **Schedule model** — frequency constants, the retention pointer to the
   approved ``backup.policy.RetentionPolicy``, and the §10.3 off-site
   pointer (same-drive copies are never disaster protection — refused).

The model must also stay pure: no I/O, no clock reads, deterministic outputs
(same purity contract as ``backup/policy.py``).
"""

from __future__ import annotations

import dataclasses
import unittest

from backup import recovery
from backup.policy import RetentionPolicy
from backup.recovery import (
    BACKUP_CONFIG_ROOT_TOKEN,
    CATEGORY_ARCHITECTURE_REFERENCE,
    CATEGORY_COMPOSE,
    CATEGORY_CONFIG,
    CATEGORY_DATABASE,
    CATEGORY_IDENTITY,
    CATEGORY_INSTRUCTIONS,
    CATEGORY_MONITORING,
    CATEGORY_NOTIFICATION_DB,
    CATEGORY_PROXY,
    CATEGORY_STORAGE_REGISTRY,
    CONFIG_CATEGORIES,
    CONTROLPLANE_DB_TOKEN,
    DATA_CATEGORIES,
    FREQUENCIES,
    FREQUENCY_DAILY,
    FREQUENCY_HOURLY,
    FREQUENCY_MONTHLY,
    FREQUENCY_WEEKLY,
    NOTIFICATION_DB_TOKEN,
    OFFSITE_KIND_ENCRYPTED_CLOUD,
    OFFSITE_KIND_ENCRYPTED_EXTERNAL_DRIVE,
    OFFSITE_KIND_OWNER_DEFINED,
    OFFSITE_SECOND_DISK_SAME_HOST,
    OFFSITE_SAME_DRIVE,
    RECOVERY_CATEGORIES,
    RECOVERY_MANIFEST_SCHEMA,
    RESTORE_PLAN_SCHEMA,
    SAME_DRIVE_NOT_DISASTER_PROTECTION,
    SECRET_STORE_TOKEN,
    STEP_VERIFICATION_MANUAL_CHECK,
    VERIFICATION_CHECKSUM,
    VERIFICATION_METHODS,
    VERIFICATION_RESTORE_TEST,
    BackupSchedule,
    ManifestIncomplete,
    OffSitePointer,
    PlanError,
    RecoveryError,
    RecoveryItem,
    RecoveryManifest,
    RestorePlan,
    RestoreStep,
    SameDriveOffSiteRefused,
    ScheduleError,
    SecretValueRefused,
    default_recovery_items,
    default_recovery_manifest,
)

APPROVED_AT = "2026-12-20T00:00:00+00:00"


def approved_policy(**overrides) -> RetentionPolicy:
    """An approved retention policy for schedule tests (existing semantics)."""
    kwargs = dict(
        approved_by="backup-admin",
        approved_at=APPROVED_AT,
        reason="Approved in the retention review; bounds documented in the ops contract.",
        keep_last_versions=1,
        max_age_days=30,
    )
    kwargs.update(overrides)
    return RetentionPolicy(**kwargs)


def offsite_pointer(**overrides) -> OffSitePointer:
    """A valid §10.3 off-site pointer for schedule tests."""
    kwargs = dict(
        location_kind=OFFSITE_KIND_ENCRYPTED_EXTERNAL_DRIVE,
        description=(
            "An encrypted external drive rotated off-site; isolated from "
            "theft, power events and site-level damage that destroy the "
            "on-Pi copies (owner decision at deployment)."
        ),
    )
    kwargs.update(overrides)
    return OffSitePointer(**kwargs)


def schedule(**overrides) -> BackupSchedule:
    kwargs = dict(
        name="recovery-config-schedule",
        frequency=FREQUENCY_DAILY,
        retention=approved_policy(),
        off_site=offsite_pointer(),
    )
    kwargs.update(overrides)
    return BackupSchedule(**kwargs)


def item(category: str, name: str, **overrides) -> RecoveryItem:
    """A minimal well-formed RecoveryItem for the given category."""
    kwargs = dict(
        category=category,
        name=name,
        source_patterns=(f"/__TEST_ROOT__/{category}/**",),
        dest_convention=category,
        verification=VERIFICATION_CHECKSUM,
    )
    kwargs.update(overrides)
    return RecoveryItem(**kwargs)


def default_items() -> dict:
    """The default manifest items keyed by category."""
    return {i.category: i for i in default_recovery_items()}


def steps_without(step_name: str) -> tuple:
    """The canonical plan steps minus one step."""
    return tuple(
        s for s in RestorePlan.replacement_host_plan().ordered_steps
        if s.name != step_name
    )


# ---------------------------------------------------------------------------
# §11.3 category contract
# ---------------------------------------------------------------------------


class RecoveryCategoryContractTests(unittest.TestCase):
    def test_nine_categories_in_canonical_order(self):
        self.assertEqual(
            RECOVERY_CATEGORIES,
            (
                CATEGORY_COMPOSE,
                CATEGORY_CONFIG,
                CATEGORY_IDENTITY,
                CATEGORY_STORAGE_REGISTRY,
                CATEGORY_NOTIFICATION_DB,
                CATEGORY_DATABASE,
                CATEGORY_PROXY,
                CATEGORY_MONITORING,
                CATEGORY_INSTRUCTIONS,
            ),
        )

    def test_every_category_maps_to_an_architecture_bullet(self):
        self.assertEqual(
            set(CATEGORY_ARCHITECTURE_REFERENCE), set(RECOVERY_CATEGORIES)
        )
        for category, bullet in CATEGORY_ARCHITECTURE_REFERENCE.items():
            self.assertTrue(bullet.strip(), f"empty bullet for {category!r}")
        self.assertIn("Compose definitions", CATEGORY_ARCHITECTURE_REFERENCE[CATEGORY_COMPOSE])
        self.assertIn("Recovery instructions", CATEGORY_ARCHITECTURE_REFERENCE[CATEGORY_INSTRUCTIONS])

    def test_config_and_data_categories_partition_the_rule_space(self):
        # config before data: the two rule sets are disjoint and non-empty
        self.assertFalse(CONFIG_CATEGORIES & DATA_CATEGORIES)
        self.assertIn(CATEGORY_CONFIG, CONFIG_CATEGORIES)
        for data_category in (CATEGORY_STORAGE_REGISTRY, CATEGORY_NOTIFICATION_DB,
                              CATEGORY_DATABASE):
            self.assertIn(data_category, DATA_CATEGORIES)

    def test_verification_methods_exactly_as_briefed(self):
        self.assertEqual(VERIFICATION_METHODS, {"checksum", "restore_test"})
        self.assertNotIn(STEP_VERIFICATION_MANUAL_CHECK, VERIFICATION_METHODS)

    def test_schema_stamps(self):
        self.assertEqual(RECOVERY_MANIFEST_SCHEMA, "recovery-manifest/1")
        self.assertEqual(RESTORE_PLAN_SCHEMA, "restore-plan/1")


# ---------------------------------------------------------------------------
# Manifest completeness — fail closed on any missing §11.3 category
# ---------------------------------------------------------------------------


class ManifestCompletenessTests(unittest.TestCase):
    def test_default_manifest_is_complete_and_canonical(self):
        manifest = default_recovery_manifest()
        self.assertEqual(manifest.categories, RECOVERY_CATEGORIES)
        self.assertEqual(len(manifest.items), 9)

    def test_missing_any_single_category_refuses(self):
        for missing in RECOVERY_CATEGORIES:
            with self.subTest(missing=missing):
                items = tuple(
                    i for i in default_recovery_items() if i.category != missing
                )
                with self.assertRaises(ManifestIncomplete) as caught:
                    RecoveryManifest(items=items)
                message = str(caught.exception)
                self.assertIn(missing, message)
                self.assertIn("missing", message)

    def test_empty_manifest_refuses(self):
        with self.assertRaises(ManifestIncomplete):
            RecoveryManifest(items=())

    def test_unknown_category_refuses(self):
        # RecoveryItem itself refuses unknown categories; the manifest also
        # guards against type-foreign items so a raw tuple can never sneak in.
        with self.assertRaises(RecoveryError):
            item("secrets-store", "not-a-category")

    def test_type_foreign_items_refuse(self):
        with self.assertRaises(ManifestIncomplete):
            RecoveryManifest(items=({"category": CATEGORY_COMPOSE},))

    def test_string_items_input_refuses(self):
        # A bare string would iterate into single characters — refused.
        with self.assertRaises(RecoveryError):
            RecoveryManifest(items="compose")

    def test_duplicated_category_refuses(self):
        items = default_recovery_items()
        duplicated = items + (items[0],)
        # A duplicate category cannot sit in canonical order; force the
        # duplicate and expect the duplicate OR order refusal.
        with self.assertRaises(ManifestIncomplete):
            RecoveryManifest(items=duplicated + tuple(
                i for i in default_recovery_items() if i.category != CATEGORY_COMPOSE
            ))

    def test_out_of_order_items_refuse(self):
        items = list(default_recovery_items())
        items[0], items[1] = items[1], items[0]  # config before compose
        with self.assertRaises(ManifestIncomplete) as caught:
            RecoveryManifest(items=tuple(items))
        self.assertIn("canonical", str(caught.exception))

    def test_duplicate_item_names_refuse(self):
        first = item(CATEGORY_COMPOSE, "shared-name")
        second = item(CATEGORY_CONFIG, "shared-name")
        with self.assertRaises(ManifestIncomplete):
            RecoveryManifest(items=(first, second))

    def test_manifest_is_frozen(self):
        manifest = default_recovery_manifest()
        with self.assertRaises(dataclasses.FrozenInstanceError):
            manifest.items = ()

    def test_item_lookup_and_unknown_refusal(self):
        manifest = default_recovery_manifest()
        self.assertEqual(
            manifest.item(CATEGORY_DATABASE).name, "platform-databases"
        )
        with self.assertRaises(RecoveryError):
            manifest.item("not-a-category")

    def test_bundle_layout_first_segment_is_the_category(self):
        manifest = default_recovery_manifest()
        for category, dest in manifest.bundle_layout:
            self.assertEqual(dest.split("/")[0], category)

    def test_manifest_construction_is_deterministic(self):
        self.assertEqual(default_recovery_manifest(), default_recovery_manifest())


# ---------------------------------------------------------------------------
# RecoveryItem validation
# ---------------------------------------------------------------------------


class RecoveryItemValidationTests(unittest.TestCase):
    def test_unknown_category_refuses(self):
        with self.assertRaises(RecoveryError):
            RecoveryItem(
                category="other",
                name="x",
                source_patterns=("/t/**",),
                dest_convention="other",
                verification=VERIFICATION_CHECKSUM,
            )

    def test_name_must_be_kebab_case(self):
        for bad in ("", "UPPER", "with space", "double--hyphen", "trailing-", "x" * 65):
            with self.subTest(name=bad):
                with self.assertRaises(RecoveryError):
                    item(CATEGORY_COMPOSE, bad)

    def test_source_patterns_rules(self):
        with self.assertRaises(RecoveryError):
            item(CATEGORY_COMPOSE, "x", source_patterns=())
        with self.assertRaises(RecoveryError):
            item(CATEGORY_COMPOSE, "x", source_patterns="single-string")
        with self.assertRaises(RecoveryError):
            item(CATEGORY_COMPOSE, "x", source_patterns=("relative/path",))
        with self.assertRaises(RecoveryError):
            item(CATEGORY_COMPOSE, "x", source_patterns=("/t/../escape",))
        with self.assertRaises(RecoveryError):
            item(CATEGORY_COMPOSE, "x", source_patterns=("/t/back\\slash",))
        with self.assertRaises(RecoveryError):
            item(CATEGORY_COMPOSE, "x", source_patterns=("/t/with space",))
        with self.assertRaises(RecoveryError):
            item(CATEGORY_COMPOSE, "x", source_patterns=("/t/{brace}",))

    def test_dest_convention_rules(self):
        with self.assertRaises(RecoveryError):
            item(CATEGORY_CONFIG, "x", dest_convention="compose")  # wrong first segment
        with self.assertRaises(RecoveryError):
            item(CATEGORY_CONFIG, "x", dest_convention="/absolute")
        with self.assertRaises(RecoveryError):
            item(CATEGORY_CONFIG, "x", dest_convention="config/../escape")
        with self.assertRaises(RecoveryError):
            item(CATEGORY_CONFIG, "x", dest_convention="config/*")  # not a pattern

    def test_unknown_verification_method_refuses(self):
        with self.assertRaises(RecoveryError):
            item(CATEGORY_COMPOSE, "x", verification="eyeball")

    def test_secret_locations_demand_contains_secrets(self):
        with self.assertRaises(RecoveryError):
            item(
                CATEGORY_CONFIG,
                "x",
                secret_locations=("/__SECRET_STORE__/**",),
            )

    def test_contains_secrets_demands_locations(self):
        with self.assertRaises(RecoveryError):
            item(CATEGORY_CONFIG, "x", contains_secrets=True)

    def test_contains_secrets_demands_encrypted_required(self):
        with self.assertRaises(RecoveryError):
            item(
                CATEGORY_CONFIG,
                "x",
                contains_secrets=True,
                secret_locations=("/__SECRET_STORE__/**",),
                encrypted_required=False,
            )

    def test_encrypted_required_without_secrets_is_allowed(self):
        # Defense in depth: blanket encryption of a non-secret item is fine.
        hardened = item(CATEGORY_COMPOSE, "x", encrypted_required=True)
        self.assertTrue(hardened.encrypted_required)
        self.assertFalse(hardened.contains_secrets)


# ---------------------------------------------------------------------------
# The no-secret-values invariant (model-level; brief SPR2-A5-01)
# ---------------------------------------------------------------------------


class SecretValueInvariantTests(unittest.TestCase):
    SECRET_SHAPES = (
        "password=hunter2",
        "api_key=AKIAIOSFODNN7EXAMPLE",
        "token=ghp_0123456789abcdef",
        "secret=very-secret-value",
        "credentials=admin:hunter2",
    )

    def assert_refused(self, callable_obj, field: str):
        with self.assertRaises(SecretValueRefused) as caught:
            callable_obj()
        self.assertIn(field, str(caught.exception))

    def test_item_description_refuses_secret_values(self):
        for shape in self.SECRET_SHAPES:
            with self.subTest(shape=shape):
                self.assert_refused(
                    lambda shape=shape: item(
                        CATEGORY_COMPOSE, "x", description=f"connect with {shape}"
                    ),
                    "RecoveryItem.description",
                )

    def test_item_source_pattern_refuses_secret_values(self):
        self.assert_refused(
            lambda: item(
                CATEGORY_COMPOSE, "x", source_patterns=("/t/password=hunter2",)
            ),
            "RecoveryItem.source_patterns",
        )

    def test_item_secret_location_refuses_secret_values(self):
        self.assert_refused(
            lambda: item(
                CATEGORY_CONFIG,
                "x",
                contains_secrets=True,
                secret_locations=("/t/api_key=AKIA123",),
                encrypted_required=True,
            ),
            "RecoveryItem.secret_locations",
        )

    def test_item_dest_convention_refuses_secret_values(self):
        self.assert_refused(
            lambda: item(
                CATEGORY_COMPOSE, "x", dest_convention="compose/token=abc"
            ),
            "RecoveryItem.dest_convention",
        )

    def test_step_gate_refuses_secret_values(self):
        self.assert_refused(
            lambda: RestoreStep(
                name="step",
                verification_methods=(VERIFICATION_CHECKSUM,),
                verification_gate=f"enter {self.SECRET_SHAPES[0]} to proceed",
            ),
            "RestoreStep.verification_gate",
        )

    def test_offsite_description_refuses_secret_values(self):
        self.assert_refused(
            lambda: offsite_pointer(description=f"target uses {self.SECRET_SHAPES[2]}"),
            "OffSitePointer.description",
        )

    def test_placeholders_are_accepted_everywhere(self):
        # The repository's placeholder conventions are NOT secret values.
        prose = "the store holds password=<PLACEHOLDER> entries; api_key=__API_KEY__"
        hardened = item(
            CATEGORY_CONFIG,
            "x",
            description=prose,
            contains_secrets=True,
            secret_locations=("/__SECRET_STORE__/**",),
            encrypted_required=True,
        )
        self.assertTrue(hardened.contains_secrets)
        gate_step = RestoreStep(
            name="step",
            verification_methods=(STEP_VERIFICATION_MANUAL_CHECK,),
            verification_gate=(
                "operator confirms the recorded password=<PLACEHOLDER> shape"
            ),
        )
        self.assertEqual(gate_step.verification_methods, (STEP_VERIFICATION_MANUAL_CHECK,))

    def test_default_manifest_carries_no_secret_values(self):
        manifest = default_recovery_manifest()
        for recovery_item in manifest.items:
            for field_name in ("name", "dest_convention", "description"):
                value = getattr(recovery_item, field_name)
                self.assertNotRegex(
                    value,
                    r"(?i)\b(?:passwords?|secrets?|tokens?|api[_-]?keys?)\b\s*[:=]\s*\S",
                    f"{field_name} of {recovery_item.category} looks like a secret assignment",
                )


# ---------------------------------------------------------------------------
# Restore-plan ordering — out-of-order → refuse
# ---------------------------------------------------------------------------


class RestorePlanOrderingTests(unittest.TestCase):
    def test_canonical_plan_constructs_and_is_ordered(self):
        plan = RestorePlan.replacement_host_plan()
        names = [s.name for s in plan.ordered_steps]
        self.assertEqual(
            names,
            [
                "verify-recovery-instructions",
                "restore-platform-configuration",
                "restore-identity-and-access",
                "restore-reverse-proxy",
                "restore-monitoring",
                "restore-storage-registry",
                "restore-databases",
                "verify-expected-volumes",
                "start-services",
                "record-restore-test",
            ],
        )

    def test_canonical_plan_every_step_has_a_gate(self):
        for step in RestorePlan.replacement_host_plan().ordered_steps:
            self.assertTrue(step.verification_methods)
            self.assertTrue(step.verification_gate.strip())

    def test_canonical_plan_satisfies_the_ordering_rules(self):
        plan = RestorePlan.replacement_host_plan()
        positions = {s.name: i for i, s in enumerate(plan.ordered_steps)}
        for step in plan.ordered_steps:
            for prerequisite in step.prerequisites:
                self.assertLess(positions[prerequisite], positions[step.name])

    def test_out_of_order_prerequisite_refuses(self):
        later = RestoreStep(
            name="later",
            prerequisites=("earlier",),
            verification_methods=(VERIFICATION_CHECKSUM,),
            verification_gate="gate",
        )
        earlier = RestoreStep(
            name="earlier",
            verification_methods=(VERIFICATION_CHECKSUM,),
            verification_gate="gate",
        )
        with self.assertRaises(PlanError) as caught:
            RestorePlan(steps=(later, earlier))
        self.assertIn("strictly earlier", str(caught.exception))

    def test_unknown_prerequisite_refuses(self):
        orphan = RestoreStep(
            name="orphan",
            prerequisites=("ghost",),
            verification_methods=(VERIFICATION_CHECKSUM,),
            verification_gate="gate",
        )
        with self.assertRaises(PlanError):
            RestorePlan(steps=(orphan,))

    def test_self_prerequisite_refuses(self):
        self_referential = RestoreStep(
            name="self",
            prerequisites=("self",),
            verification_methods=(VERIFICATION_CHECKSUM,),
            verification_gate="gate",
        )
        with self.assertRaises(PlanError):
            RestorePlan(steps=(self_referential,))

    def test_service_start_before_databases_refuses(self):
        # A starts_services step whose closure lacks a database-restoring step.
        config_step = RestoreStep(
            name="restore-config",
            restores=(CATEGORY_CONFIG,),
            verification_methods=(VERIFICATION_CHECKSUM,),
            verification_gate="gate",
        )
        volume_step = RestoreStep(
            name="verify-volumes",
            validates_volumes=True,
            verification_methods=(VERIFICATION_CHECKSUM,),
            verification_gate="gate",
        )
        start = RestoreStep(
            name="start-services",
            starts_services=True,
            prerequisites=("restore-config", "verify-volumes"),
            verification_methods=(VERIFICATION_RESTORE_TEST,),
            verification_gate="gate",
        )
        with self.assertRaises(PlanError) as caught:
            RestorePlan(steps=(config_step, volume_step, start))
        self.assertIn("databases before services", str(caught.exception))

    def test_service_start_without_volume_validation_refuses(self):
        config_step = RestoreStep(
            name="restore-config",
            restores=(CATEGORY_CONFIG,),
            verification_methods=(VERIFICATION_CHECKSUM,),
            verification_gate="gate",
        )
        database_step = RestoreStep(
            name="restore-db",
            restores=(CATEGORY_DATABASE,),
            prerequisites=("restore-config",),
            verification_methods=(VERIFICATION_RESTORE_TEST,),
            verification_gate="gate",
        )
        start = RestoreStep(
            name="start-services",
            starts_services=True,
            prerequisites=("restore-config", "restore-db"),
            verification_methods=(VERIFICATION_RESTORE_TEST,),
            verification_gate="gate",
        )
        with self.assertRaises(PlanError) as caught:
            RestorePlan(steps=(config_step, database_step, start))
        self.assertIn("§11.4", str(caught.exception))

    def test_data_before_config_refuses(self):
        data_step = RestoreStep(
            name="restore-db",
            restores=(CATEGORY_DATABASE,),
            verification_methods=(VERIFICATION_RESTORE_TEST,),
            verification_gate="gate",
        )
        config_step = RestoreStep(
            name="restore-config",
            restores=(CATEGORY_CONFIG,),
            prerequisites=("restore-db",),  # config AFTER data: wrong way round
            verification_methods=(VERIFICATION_CHECKSUM,),
            verification_gate="gate",
        )
        with self.assertRaises(PlanError) as caught:
            RestorePlan(steps=(data_step, config_step))
        self.assertIn("config before data", str(caught.exception))

    def test_transitive_closure_satisfies_the_rules(self):
        # config → identity → registry → notification_db: the data steps have
        # config in their TRANSITIVE closure only.
        config_step = RestoreStep(
            name="restore-config",
            restores=(CATEGORY_CONFIG,),
            verification_methods=(VERIFICATION_CHECKSUM,),
            verification_gate="gate",
        )
        identity_step = RestoreStep(
            name="restore-identity",
            restores=(CATEGORY_IDENTITY,),
            prerequisites=("restore-config",),
            verification_methods=(VERIFICATION_CHECKSUM,),
            verification_gate="gate",
        )
        registry_step = RestoreStep(
            name="restore-registry",
            restores=(CATEGORY_STORAGE_REGISTRY,),
            prerequisites=("restore-identity",),
            verification_methods=(VERIFICATION_RESTORE_TEST,),
            verification_gate="gate",
        )
        plan = RestorePlan(steps=(config_step, identity_step, registry_step))
        self.assertEqual(len(plan.ordered_steps), 3)

    def test_service_start_step_must_not_restore(self):
        with self.assertRaises(PlanError):
            RestoreStep(
                name="start-and-restore",
                starts_services=True,
                restores=(CATEGORY_CONFIG,),
                verification_methods=(VERIFICATION_CHECKSUM,),
                verification_gate="gate",
            )

    def test_volume_validation_step_must_not_restore(self):
        with self.assertRaises(PlanError):
            RestoreStep(
                name="validate-and-restore",
                validates_volumes=True,
                restores=(CATEGORY_STORAGE_REGISTRY,),
                verification_methods=(VERIFICATION_CHECKSUM,),
                verification_gate="gate",
            )

    def test_category_restored_by_two_steps_refuses(self):
        first = RestoreStep(
            name="db-first",
            restores=(CATEGORY_DATABASE,),
            verification_methods=(VERIFICATION_RESTORE_TEST,),
            verification_gate="gate",
        )
        second = RestoreStep(
            name="db-again",
            restores=(CATEGORY_DATABASE,),
            verification_methods=(VERIFICATION_RESTORE_TEST,),
            verification_gate="gate",
        )
        with self.assertRaises(PlanError):
            RestorePlan(steps=(first, second))

    def test_duplicate_step_names_refuse(self):
        first = RestoreStep(
            name="same",
            verification_methods=(VERIFICATION_CHECKSUM,),
            verification_gate="gate",
        )
        second = RestoreStep(
            name="same",
            verification_methods=(VERIFICATION_CHECKSUM,),
            verification_gate="gate",
        )
        with self.assertRaises(PlanError):
            RestorePlan(steps=(first, second))

    def test_empty_plan_refuses(self):
        with self.assertRaises(PlanError):
            RestorePlan(steps=())

    def test_string_steps_input_refuses(self):
        with self.assertRaises(PlanError):
            RestorePlan(steps="start-services")

    def test_type_foreign_steps_refuse(self):
        with self.assertRaises(PlanError):
            RestorePlan(steps=({"name": "step"},))

    def test_step_without_verification_gate_refuses(self):
        with self.assertRaises(PlanError):
            RestoreStep(name="gateless")
        with self.assertRaises(PlanError):
            RestoreStep(
                name="empty-gate",
                verification_methods=(VERIFICATION_CHECKSUM,),
                verification_gate="   ",
            )
        with self.assertRaises(PlanError):
            RestoreStep(
                name="bogus-method",
                verification_methods=("eyeball",),
                verification_gate="gate",
            )

    def test_duplicate_prerequisites_and_restores_refuse(self):
        with self.assertRaises(PlanError):
            RestoreStep(
                name="dup-prereq",
                prerequisites=("a", "a"),
                verification_methods=(VERIFICATION_CHECKSUM,),
                verification_gate="gate",
            )
        with self.assertRaises(PlanError):
            RestoreStep(
                name="dup-restore",
                restores=(CATEGORY_CONFIG, CATEGORY_CONFIG),
                verification_methods=(VERIFICATION_CHECKSUM,),
                verification_gate="gate",
            )
        with self.assertRaises(PlanError):
            RestoreStep(
                name="dup-method",
                verification_methods=(VERIFICATION_CHECKSUM, VERIFICATION_CHECKSUM),
                verification_gate="gate",
            )

    def test_unknown_restore_category_refuses(self):
        with self.assertRaises(RecoveryError):
            RestoreStep(
                name="bad-category",
                restores=("secrets",),
                verification_methods=(VERIFICATION_CHECKSUM,),
                verification_gate="gate",
            )

    def test_partial_plan_is_allowed(self):
        # A single-item restore (e.g. instructions only) is a valid partial plan.
        plan = RestorePlan(
            steps=(
                RestoreStep(
                    name="restore-instructions",
                    restores=(CATEGORY_INSTRUCTIONS,),
                    verification_methods=(VERIFICATION_CHECKSUM,),
                    verification_gate="gate",
                ),
            )
        )
        self.assertEqual(len(plan.ordered_steps), 1)

    def test_plan_is_frozen_and_deterministic(self):
        plan = RestorePlan.replacement_host_plan()
        with self.assertRaises(dataclasses.FrozenInstanceError):
            plan.steps = ()
        self.assertEqual(
            RestorePlan.replacement_host_plan(), RestorePlan.replacement_host_plan()
        )

    def test_step_lookup_and_unknown_refusal(self):
        plan = RestorePlan.replacement_host_plan()
        self.assertEqual(plan.step("start-services").starts_services, True)
        with self.assertRaises(PlanError):
            plan.step("not-a-step")


class CanonicalPlanRuleMappingTests(unittest.TestCase):
    """The canonical plan encodes the §11.3/§11.4/§17 requirements."""

    def setUp(self):
        self.plan = RestorePlan.replacement_host_plan()
        self.by_name = {s.name: s for s in self.plan.ordered_steps}

    def test_database_restored_before_services_start(self):
        self.assertLess(
            [s.name for s in self.plan.ordered_steps].index("restore-databases"),
            [s.name for s in self.plan.ordered_steps].index("start-services"),
        )

    def test_volume_validation_precedes_service_start(self):
        self.assertTrue(self.by_name["verify-expected-volumes"].validates_volumes)
        self.assertIn(
            "verify-expected-volumes", self.by_name["start-services"].prerequisites
        )

    def test_data_steps_have_config_in_their_closure(self):
        # restore-monitoring restores notification_db (a data category); the
        # config step is in its transitive prerequisite closure.
        self.assertIn(
            "restore-platform-configuration",
            self.by_name["restore-monitoring"].prerequisites,
        )
        for name in ("restore-storage-registry", "restore-databases"):
            self.assertIn("restore-platform-configuration", self.by_name[name].prerequisites)

    def test_service_start_requires_all_data_and_config_sources(self):
        prerequisites = self.by_name["start-services"].prerequisites
        self.assertIn("restore-databases", prerequisites)
        self.assertIn("restore-monitoring", prerequisites)
        self.assertIn("restore-reverse-proxy", prerequisites)
        self.assertIn("verify-expected-volumes", prerequisites)

    def test_final_step_records_the_restore_test(self):
        final = self.plan.ordered_steps[-1]
        self.assertEqual(final.name, "record-restore-test")
        self.assertIn(VERIFICATION_RESTORE_TEST, final.verification_methods)


# ---------------------------------------------------------------------------
# Schedule model — frequency, retention pointer, §10.3 off-site pointer
# ---------------------------------------------------------------------------


class BackupScheduleModelTests(unittest.TestCase):
    def test_valid_schedule_constructs(self):
        plan = schedule()
        self.assertEqual(plan.frequency, FREQUENCY_DAILY)
        self.assertEqual(plan.name, "recovery-config-schedule")

    def test_all_frequencies_accepted_and_unknown_refused(self):
        for frequency in sorted(FREQUENCIES):
            with self.subTest(frequency=frequency):
                schedule(frequency=frequency)
        self.assertEqual(
            FREQUENCIES,
            {FREQUENCY_HOURLY, FREQUENCY_DAILY, FREQUENCY_WEEKLY, FREQUENCY_MONTHLY},
        )
        with self.assertRaises(ScheduleError):
            schedule(frequency="continuously")

    def test_name_must_be_kebab_case(self):
        for bad in ("", "UPPER", "with space"):
            with self.subTest(name=bad):
                with self.assertRaises(ScheduleError):
                    schedule(name=bad)

    def test_retention_must_be_an_approved_policy_object(self):
        for foreign in (None, {"approved_by": "forged"}, "policy"):
            with self.subTest(retention=foreign):
                with self.assertRaises(ScheduleError):
                    schedule(retention=foreign)

    def test_retention_is_a_pointer_to_the_existing_semantics(self):
        # The schedule points at the SAME approved object; the pruning gate
        # (backup.policy.plan_pruning) remains the only prune authority.
        policy = approved_policy()
        planned = schedule(retention=policy)
        self.assertIs(planned.retention, policy)

    def test_off_site_is_required_and_type_checked(self):
        for foreign in (None, "same drive", {"location_kind": "cloud"}):
            with self.subTest(off_site=foreign):
                with self.assertRaises(ScheduleError):
                    schedule(off_site=foreign)

    def test_all_offsite_kinds_accepted(self):
        for kind in (
            OFFSITE_KIND_ENCRYPTED_EXTERNAL_DRIVE,
            OFFSITE_KIND_ENCRYPTED_CLOUD,
            OFFSITE_KIND_OWNER_DEFINED,
        ):
            with self.subTest(kind=kind):
                offsite_pointer(location_kind=kind)

    def test_same_drive_pointer_is_refused_with_the_10_3_statement(self):
        for kind in (OFFSITE_SAME_DRIVE, OFFSITE_SECOND_DISK_SAME_HOST):
            with self.subTest(kind=kind):
                with self.assertRaises(SameDriveOffSiteRefused) as caught:
                    offsite_pointer(location_kind=kind)
                self.assertIn(
                    SAME_DRIVE_NOT_DISASTER_PROTECTION, str(caught.exception)
                )
                self.assertIn("ARCHITECTURE §10.3", str(caught.exception))

    def test_unknown_offsite_kind_refuses(self):
        with self.assertRaises(ScheduleError):
            offsite_pointer(location_kind="usb_stick_in_the_same_pi")

    def test_empty_offsite_description_refuses(self):
        with self.assertRaises(ScheduleError):
            offsite_pointer(description="   ")

    def test_schedule_is_frozen(self):
        planned = schedule()
        with self.assertRaises(dataclasses.FrozenInstanceError):
            planned.frequency = FREQUENCY_HOURLY

    def test_schedule_construction_is_deterministic(self):
        self.assertEqual(schedule(), schedule())


# ---------------------------------------------------------------------------
# The default manifest contract (the published form)
# ---------------------------------------------------------------------------


class DefaultManifestContractTests(unittest.TestCase):
    def setUp(self):
        self.manifest = default_recovery_manifest()
        self.by_category = {i.category: i for i in self.manifest.items}

    def test_secret_items_are_exactly_the_fail_closed_set(self):
        self.assertEqual(
            tuple(i.category for i in self.manifest.secret_items),
            (CATEGORY_CONFIG, CATEGORY_DATABASE, CATEGORY_PROXY),
        )
        for secret_item in self.manifest.secret_items:
            self.assertTrue(secret_item.contains_secrets)
            self.assertTrue(secret_item.encrypted_required)
            self.assertTrue(secret_item.secret_locations)

    def test_non_secret_items_are_not_encrypted_required(self):
        for category in (
            CATEGORY_COMPOSE,
            CATEGORY_IDENTITY,
            CATEGORY_STORAGE_REGISTRY,
            CATEGORY_NOTIFICATION_DB,
            CATEGORY_MONITORING,
            CATEGORY_INSTRUCTIONS,
        ):
            with self.subTest(category=category):
                self.assertFalse(self.by_category[category].contains_secrets)
                self.assertFalse(self.by_category[category].encrypted_required)

    def test_verification_methods_per_item(self):
        self.assertEqual(
            self.by_category[CATEGORY_COMPOSE].verification, VERIFICATION_CHECKSUM
        )
        for category in (
            CATEGORY_CONFIG,
            CATEGORY_IDENTITY,
            CATEGORY_STORAGE_REGISTRY,
            CATEGORY_NOTIFICATION_DB,
            CATEGORY_DATABASE,
            CATEGORY_PROXY,
            CATEGORY_MONITORING,
            CATEGORY_INSTRUCTIONS,
        ):
            with self.subTest(category=category):
                self.assertEqual(
                    self.by_category[category].verification,
                    VERIFICATION_RESTORE_TEST,
                )

    def test_config_item_covers_the_documented_secret_locations(self):
        config = self.by_category[CATEGORY_CONFIG]
        joined = "\n".join(config.secret_locations)
        self.assertIn(BACKUP_CONFIG_ROOT_TOKEN, joined)
        self.assertIn(SECRET_STORE_TOKEN, joined)

    def test_notification_db_item_targets_the_dedicated_store(self):
        notification = self.by_category[CATEGORY_NOTIFICATION_DB]
        self.assertEqual(notification.source_patterns, (NOTIFICATION_DB_TOKEN,))

    def test_database_item_targets_the_control_plane_database(self):
        database = self.by_category[CATEGORY_DATABASE]
        self.assertEqual(database.source_patterns, (CONTROLPLANE_DB_TOKEN,))

    def test_default_items_are_frozen(self):
        first = default_recovery_items()[0]
        with self.assertRaises(dataclasses.FrozenInstanceError):
            first.category = CATEGORY_PROXY

    def test_default_manifest_matches_default_items(self):
        self.assertEqual(default_recovery_manifest().items, default_recovery_items())


class MonitoringContractCrossCheckTests(unittest.TestCase):
    """The notification_db item must not drift from the store it names."""

    def test_notification_schema_stamp_exists_and_is_v1(self):
        from monitoring.alerts import SCHEMA_VERSION, NotificationStore

        self.assertEqual(SCHEMA_VERSION, 1)
        self.assertTrue(callable(NotificationStore))

    def test_notification_store_is_dedicated(self):
        # SPR2-A7-03: dedicated DB — the model backs the whole store up as
        # its own §11.3 item rather than folding it into a generic blob.
        import inspect

        from monitoring import alerts

        source = inspect.getsource(alerts.NotificationStore)
        self.assertIn("notification-schema", source)


# ---------------------------------------------------------------------------
# Doc-drift guards: the recovery README sections (brief deliverable 3)
# ---------------------------------------------------------------------------


class RecoveryReadmeContractTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from pathlib import Path

        cls.text = Path(recovery.__file__).with_name("README.md").read_text(
            encoding="utf-8"
        )

    def assert_present(self, needle: str, why: str):
        self.assertIn(needle, self.text, f"missing required statement: {why}")

    # --- manifest contract (README §14) ---
    def test_manifest_section_present_with_schema_stamp(self):
        self.assert_present("## 14. Recovery manifest", "manifest contract section")
        self.assert_present("recovery-manifest/1", "manifest schema stamp")

    def test_all_nine_categories_documented(self):
        for category in RECOVERY_CATEGORIES:
            with self.subTest(category=category):
                self.assertIn(f"`{category}`", self.text)

    def test_fail_closed_completeness_statement(self):
        self.assert_present("ManifestIncomplete", "fail-closed manifest refusal")
        self.assertIn("missing", self.text.lower())

    def test_secret_item_rules_documented(self):
        self.assert_present("SecretValueRefused", "no-secret-values rule")
        self.assert_present("encrypted_required", "encryption requirement flag")
        self.assert_present("secret_locations", "secret locations field")

    # --- restore plan (README §15) ---
    def test_restore_plan_section_with_schema_stamp(self):
        self.assert_present("## 15. Restore plan", "restore-plan section")
        self.assert_present("restore-plan/1", "plan schema stamp")

    def test_ordering_rules_documented(self):
        self.assert_present(
            "Databases before services that depend on them",
            "ordering rule 2 (brief SPR2-A5-01)",
        )
        self.assert_present("Config before data", "ordering rule 3")
        self.assert_present(
            "validate expected volumes before starting dependent",
            "§11.4 volume-validation rule",
        )

    def test_verification_gate_concept_documented(self):
        self.assert_present("verification gate", "per-step gates")
        self.assert_present("checksum", "verification method")
        self.assert_present("restore_test", "verification method")

    # --- replacement-host checklist skeleton (README §16) ---
    def test_checklist_skeleton_section_present_and_pi_gated(self):
        self.assert_present("## 16. Replacement-host checklist skeleton",
                            "checklist skeleton section")
        self.assert_present("SKELETON", "skeleton status")
        self.assert_present("Pi-gated", "executor gating")

    def test_checklist_covers_the_canonical_steps(self):
        plan = RestorePlan.replacement_host_plan()
        for step in plan.ordered_steps:
            with self.subTest(step=step.name):
                self.assertIn(f"`{step.name}`", self.text)

    # --- recovery secrets handling (README §17) ---
    def test_secrets_section_present(self):
        self.assert_present("## 17. Recovery secrets handling", "secrets section")
        self.assert_present(
            "Secrets live only in the encrypted secret store",
            "the §14/§15 rule the brief makes binding",
        )
        self.assert_present("never stores", "no secret values in the model")

    def test_offsite_guidance_documented(self):
        self.assert_present(
            "Same-drive copies are never disaster protection",
            "ARCHITECTURE §10.3 normative statement",
        )

    def test_runbook_deliverable_documented(self):
        self.assert_present("disaster-recovery runbook", "DEVELOPMENT_PLAN §13 deliverable")


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
