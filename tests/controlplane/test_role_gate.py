"""SPR2-A0-10 console role gate (ADR-0008 — "Platform Admin only").

Acceptance matrix (brief SPR2-A0-10 deliverable 2):

* role sets × representative gated routes → ONLY sets containing
  ``platform_administrator`` (canonical id string or the identity enum
  member) pass; every other set — none, each other single role, multi-role
  without it, unknown strings, display names, casing variants, non-string
  junk — gets 403 ``forbidden`` / ``role_not_permitted``;
* resolver missing → 503 ``role_resolver_not_configured``; resolver raising
  or returning an unusable shape → 503 ``role_resolver_error``;
* logout stays available to ANY authenticated session (non-admin, no
  resolver, broken resolver);
* every role-gate denial is audited (``console_access_denied``) without the
  bearer;
* public routes and unauthenticated denies are unaffected (the role check
  runs only AFTER ``authenticate`` allows);
* no-store legacy surface unaffected (roles not enforced, stated loudly);
* the stdlib ``FileRoleResolver`` (``OLYMPUS_ROLE_ASSIGNMENTS``): valid,
  unknown roles, absent subject, malformed, missing, read-per-request.
"""

from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path

from fastapi.testclient import TestClient
from identity.model import Role

from controlplane import auth as cp_auth
from controlplane import models as cp_models
from controlplane.app import create_app
from controlplane.auth import (
    FileRoleResolver,
    RoleResolverError,
    session_reference_for_bearer as ref,
)

from _fixtures import (
    ENV_ROLE_ASSIGNMENTS,
    FIXTURE_SUBJECT,
    bearer,
    build_world,
    clear_env,
    fixture_verifier,
    login_token,
)

PA = "platform_administrator"

#: Representative gated routes that answer 200 once admitted (plus an
#: unknown path, which answers the router's 404 once admitted — the gate
#: sees it BEFORE routing, so it is role-checked too).
GATED_ROUTES = [
    ("GET", "/api/v1/volumes", {}, 200),
    ("GET", "/api/v1/identity/roles", {}, 200),
    ("GET", "/api/v1/notifications", {}, 200),
    ("GET", "/api/v1/explorer/reconciliation", {}, 200),
    ("GET", "/api/v1/definitely-not-a-route", {}, 404),
]


class _CallableStrSubclass(str):
    """A str subclass claiming equality with everything — must never grant
    (identity-typed comparison only)."""

    def __eq__(self, other):  # pragma: no cover - deliberately hostile
        return True

    __hash__ = str.__hash__


class SwitchableResolver:
    """Fixture resolver whose answer the test sets; counts calls. ``answer``
    may be a value (returned as-is) or an Exception instance (raised) or a
    zero-arg callable producing the value."""

    def __init__(self, answer=()):
        self.answer = answer
        self.calls = []

    def __call__(self, subject):
        self.calls.append(subject)
        answer = self.answer
        if isinstance(answer, BaseException):
            raise answer
        if callable(answer) and not isinstance(answer, type):
            return answer()
        return answer


def _gated_world(test, **overrides):
    clear_env()
    kwargs = dict(with_notifications=True, with_inventory=True,
                  with_sessions=True, credential_verifier=fixture_verifier)
    kwargs.update(overrides)
    world = build_world(**kwargs)
    test.addCleanup(world.close)
    return world


def _assert_forbidden(test, response):
    test.assertEqual(response.status_code, 403, response.text)
    error = response.json()["error"]
    test.assertEqual(error["code"], "forbidden")
    test.assertEqual(error["details"], {"reason": "role_not_permitted"})
    test.assertEqual(set(error), {"code", "message", "details"})


def _assert_503(test, response, code):
    test.assertEqual(response.status_code, 503, response.text)
    error = response.json()["error"]
    test.assertEqual(error["code"], code)
    test.assertEqual(error["details"], {"reason": code})


class RoleSetMatrixTests(unittest.TestCase):
    """Only sets containing platform_administrator pass (ADR-0008 §1)."""

    GRANTING_SETS = [
        ("pa_only", [PA]),
        ("pa_enum_member", [Role.PLATFORM_ADMINISTRATOR]),
        ("pa_tuple", (PA,)),
        ("pa_set", {PA}),
        ("pa_frozenset", frozenset({PA})),
        ("pa_generator", lambda: (r for r in [PA])),
        ("pa_duplicate", [PA, PA]),
        ("multi_with_pa", ["media_administrator", PA]),
        ("all_roles", [r.value for r in Role]),
        ("pa_plus_unknown", ["superuser", PA, "Platform Administrator"]),
        ("pa_plus_junk", [None, 42, b"x", 3.5, PA]),
    ]

    DENYING_SETS = [
        ("none_list", []),
        ("none_tuple", ()),
        ("none_set", set()),
        *[(f"single_{r.value}", [r.value])
          for r in Role if r is not Role.PLATFORM_ADMINISTRATOR],
        *[(f"enum_{r.value}", [r])
          for r in Role if r is not Role.PLATFORM_ADMINISTRATOR],
        ("multi_without_pa",
         [r.value for r in Role if r is not Role.PLATFORM_ADMINISTRATOR]),
        ("display_name", ["Platform Administrator"]),
        ("upper_case", ["PLATFORM_ADMINISTRATOR"]),
        ("trailing_space", [PA + " "]),
        ("leading_space", [" " + PA]),
        ("prefix", ["platform_admin"]),
        ("unknown_strings", ["admin", "root", "superuser", ""]),
        ("enum_name_string", ["Role.PLATFORM_ADMINISTRATOR"]),
        ("junk_none", [None]),
        ("junk_numbers", [0, 1, 3.14, True]),
        ("junk_bytes", [PA.encode("ascii")]),
        ("junk_nested", [[PA], (PA,), {PA: True}]),
        ("junk_object", [object()]),
        ("hostile_str_subclass", [_CallableStrSubclass("nope")]),
    ]

    def setUp(self):
        self.resolver = SwitchableResolver()
        self.records = []
        self.world = _gated_world(self, role_resolver=self.resolver,
                                  login_audit_sink=self.records.append)
        self.client = self.world.client
        self.token = login_token(self.world)

    def _request(self, method, path, extra):
        return self.client.request(method, path, headers=bearer(self.token),
                                   **extra)

    def test_only_sets_with_platform_administrator_pass(self):
        for label, answer in self.GRANTING_SETS:
            self.resolver.answer = answer
            for method, path, extra, admitted in GATED_ROUTES:
                with self.subTest(roles=label, path=path):
                    response = self._request(method, path, extra)
                    self.assertEqual(response.status_code, admitted,
                                     response.text)

    def test_every_other_set_is_forbidden(self):
        for label, answer in self.DENYING_SETS:
            self.resolver.answer = answer
            for method, path, extra, _admitted in GATED_ROUTES:
                with self.subTest(roles=label, path=path):
                    _assert_forbidden(self, self._request(method, path, extra))

    def test_resolver_receives_the_authenticated_subject(self):
        self.resolver.answer = [PA]
        self._request("GET", "/api/v1/volumes", {})
        self.assertEqual(self.resolver.calls, [FIXTURE_SUBJECT])

    def test_role_change_takes_effect_on_the_next_request(self):
        # The resolver is consulted on EVERY gated request (no caching in
        # the gate): revoking the role closes the console immediately.
        self.resolver.answer = [PA]
        self.assertEqual(self._request("GET", "/api/v1/volumes", {})
                         .status_code, 200)
        self.resolver.answer = ["media_administrator"]
        _assert_forbidden(self, self._request("GET", "/api/v1/volumes", {}))
        self.resolver.answer = [PA]
        self.assertEqual(self._request("GET", "/api/v1/volumes", {})
                         .status_code, 200)

    def test_mutation_routes_are_role_gated_before_their_own_gates(self):
        # A non-admin never reaches the R2 data gates (403 first).
        self.resolver.answer = ["backup_administrator"]
        for method, path, extra in [
            ("POST", "/api/v1/notifications/1/ack", {"json": {"actor": "admin"}}),
            ("POST", "/api/v1/explorer/scan-ingest", {"json": {}}),
            ("POST", "/api/v1/admission/evaluate", {"json": {}}),
        ]:
            with self.subTest(path=path):
                _assert_forbidden(self, self._request(method, path, extra))


class ResolverFailClosedTests(unittest.TestCase):
    """No resolver / raising / unusable → deny, never allow (ADR-0008 §4)."""

    UNUSABLE_ANSWERS = [
        ("none", None),
        ("bare_str", PA),
        ("bare_bytes", PA.encode("ascii")),
        ("bytearray", bytearray(PA.encode("ascii"))),
        ("mapping", {PA: True}),
        # Review SPR2-A8-24 F-5: dict VIEWS are not role lists either.
        ("keys_view", {PA: False}.keys()),
        ("values_view", {"x": PA}.values()),
        ("items_view", {PA: PA}.items()),
        ("int", 42),
        ("bool", True),
        ("object", object()),
        ("oversized", lambda: [PA] + ["x"] * cp_auth.MAX_RESOLVED_ROLES),
        ("infinite", lambda: iter(lambda: PA, None)),
    ]

    def setUp(self):
        self.resolver = SwitchableResolver()
        self.records = []
        self.world = _gated_world(self, role_resolver=self.resolver,
                                  login_audit_sink=self.records.append)
        self.client = self.world.client
        self.token = login_token(self.world)

    def test_unusable_answers_deny_503_role_resolver_error(self):
        for label, answer in self.UNUSABLE_ANSWERS:
            self.resolver.answer = answer
            with self.subTest(answer=label):
                _assert_503(self, self.client.get(
                    "/api/v1/volumes", headers=bearer(self.token)),
                    "role_resolver_error")

    def test_raising_resolver_denies_503(self):
        for exc in (RuntimeError("db down"), ValueError("bad"),
                    KeyError("alice"), RoleResolverError("x"),
                    OSError("io")):
            self.resolver.answer = exc
            with self.subTest(exc=type(exc).__name__):
                _assert_503(self, self.client.get(
                    "/api/v1/volumes", headers=bearer(self.token)),
                    "role_resolver_error")

    def test_iteration_failure_denies_503(self):
        def exploding():
            yield PA  # a grant that must NOT survive a later fault
            raise RuntimeError("mid-iteration fault")

        self.resolver.answer = exploding
        _assert_503(self, self.client.get(
            "/api/v1/volumes", headers=bearer(self.token)),
            "role_resolver_error")

    def test_fault_message_never_leaks_resolver_internals(self):
        self.resolver.answer = RuntimeError("secret-internal-detail")
        response = self.client.get("/api/v1/volumes",
                                   headers=bearer(self.token))
        self.assertNotIn("secret-internal-detail", response.text)

    def test_no_resolver_configured_denies_503(self):
        world = _gated_world(self, role_resolver=None)
        token = login_token(world)
        for method, path, extra, _admitted in GATED_ROUTES:
            with self.subTest(path=path):
                _assert_503(self, world.client.request(
                    method, path, headers=bearer(token), **extra),
                    "role_resolver_not_configured")

    def test_non_callable_injected_resolver_is_refused_at_build(self):
        clear_env()
        from identity.gateway import GatewayError
        with self.assertRaises(GatewayError):
            cp_auth.resolve_role_resolver(["platform_administrator"])


class LogoutExemptionTests(unittest.TestCase):
    """ADR-0008 §2: logout works for ANY authenticated session."""

    def _logout_then_revoked(self, world):
        token = login_token(world)
        response = world.client.post("/api/v1/auth/logout",
                                     headers=bearer(token))
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["subject"], FIXTURE_SUBJECT)
        # The session is really gone: the gate now denies it as revoked
        # (401 — authentication runs before the role check).
        after = world.client.get("/api/v1/volumes", headers=bearer(token))
        self.assertEqual(after.status_code, 401)
        self.assertEqual(after.json()["error"]["details"]["reason"], "revoked")

    def test_non_admin_can_log_out(self):
        self._logout_then_revoked(_gated_world(
            self, role_resolver=SwitchableResolver(["read_only_operator"])))

    def test_logout_works_without_a_resolver(self):
        self._logout_then_revoked(_gated_world(self, role_resolver=None))

    def test_logout_works_with_a_broken_resolver(self):
        resolver = SwitchableResolver(RuntimeError("down"))
        self._logout_then_revoked(_gated_world(self, role_resolver=resolver))
        self.assertEqual(resolver.calls, [],
                         "logout must not consult the role resolver")

    def test_logout_exemption_is_exact(self):
        # Only the exact logout path is exempt — a near-miss is role-gated.
        world = _gated_world(self, role_resolver=SwitchableResolver(()))
        token = login_token(world)
        for path in ("/api/v1/auth/logout/", "/api/v1/auth/LOGOUT",
                     "/api/v1/auth/logout2"):
            with self.subTest(path=path):
                _assert_forbidden(self, world.client.post(
                    path, headers=bearer(token)))
        self.assertEqual(cp_auth.ROLE_GATE_EXEMPT_PATHS,
                         ("/api/v1/auth/logout",))

    def test_logout_without_session_still_401(self):
        world = _gated_world(self, role_resolver=SwitchableResolver(()))
        response = world.client.post("/api/v1/auth/logout")
        self.assertEqual(response.status_code, 401)


class DenialAuditTests(unittest.TestCase):
    """Every role-gate denial is audited — subject + reason, never the
    bearer (brief SPR2-A0-10)."""

    def setUp(self):
        self.resolver = SwitchableResolver(())
        self.records = []
        self.world = _gated_world(self, role_resolver=self.resolver,
                                  login_audit_sink=self.records.append)
        self.token = login_token(self.world)
        self.records.clear()  # drop the login_succeeded record

    def _denials(self):
        return [r for r in self.records
                if r["event"] == "console_access_denied"]

    def test_forbidden_denial_is_audited_without_bearer(self):
        self.world.client.get("/api/v1/volumes", headers=bearer(self.token))
        [record] = self._denials()
        self.assertEqual(record, {
            "event": "console_access_denied",
            "subject": FIXTURE_SUBJECT,
            "reason": "role_not_permitted",
            "method": "GET",
            "path": "/api/v1/volumes",
            "session_id": ref(self.token),
        })
        self.assertNotIn(self.token, repr(self.records))

    def test_resolver_fault_denials_are_audited(self):
        self.resolver.answer = RuntimeError("down")
        self.world.client.get("/api/v1/audit", headers=bearer(self.token))
        self.resolver.answer = None
        self.world.client.get("/api/v1/audit", headers=bearer(self.token))
        reasons = [r["reason"] for r in self._denials()]
        self.assertEqual(reasons, ["role_resolver_error",
                                   "role_resolver_error"])
        self.assertNotIn(self.token, repr(self.records))

    def test_not_configured_denial_is_audited(self):
        records = []
        world = _gated_world(self, role_resolver=None,
                             login_audit_sink=records.append)
        token = login_token(world)
        world.client.get("/api/v1/volumes", headers=bearer(token))
        denials = [r for r in records if r["event"] == "console_access_denied"]
        self.assertEqual([r["reason"] for r in denials],
                         ["role_resolver_not_configured"])
        self.assertNotIn(token, repr(records))

    def test_admitted_requests_and_logout_are_not_denial_audited(self):
        self.resolver.answer = [PA]
        self.world.client.get("/api/v1/volumes", headers=bearer(self.token))
        self.resolver.answer = ()
        self.world.client.post("/api/v1/auth/logout",
                               headers=bearer(self.token))
        self.assertEqual(self._denials(), [])

    def test_audit_sink_failure_never_opens_the_gate(self):
        def hostile_sink(record):
            raise RuntimeError("sink broken")

        world = _gated_world(self, role_resolver=SwitchableResolver(()),
                             login_audit_sink=hostile_sink)
        token = login_token(world)
        _assert_forbidden(self, world.client.get(
            "/api/v1/volumes", headers=bearer(token)))


class UnaffectedSurfaceTests(unittest.TestCase):
    """Public routes, unauthenticated denies and the legacy surface are
    untouched by the role gate."""

    def test_public_routes_never_consult_the_resolver(self):
        resolver = SwitchableResolver(RuntimeError("must not be called"))
        world = _gated_world(self, role_resolver=resolver)
        self.assertEqual(world.client.get("/openapi.json").status_code, 200)
        health = world.client.get("/api/v1/health")
        self.assertEqual(health.status_code, 200)
        self.assertIn("platform_administrator",
                      health.json()["auth_posture_note"])
        # A non-admin (or anyone) can still log in — login is public; the
        # console then refuses them per route.
        login_token(world)
        self.assertEqual(resolver.calls, [])

    def test_public_routes_without_resolver(self):
        world = _gated_world(self, role_resolver=None)
        self.assertEqual(world.client.get("/api/v1/health").status_code, 200)
        self.assertEqual(world.client.get("/openapi.json").status_code, 200)

    def test_unauthenticated_requests_stay_401_and_skip_the_resolver(self):
        resolver = SwitchableResolver([PA])
        world = _gated_world(self, role_resolver=resolver)
        for headers, reason in [({}, "missing_authorization"),
                                (bearer("nope"), "unknown_session")]:
            with self.subTest(reason=reason):
                response = world.client.get("/api/v1/volumes",
                                            headers=headers)
                self.assertEqual(response.status_code, 401)
                self.assertEqual(
                    response.json()["error"]["details"]["reason"], reason)
        self.assertEqual(resolver.calls, [])

    def test_public_allowlist_unchanged(self):
        self.assertEqual(set(cp_auth.GATE_PUBLIC_ROUTES),
                         {"/openapi.json", "/api/v1/health",
                          "/api/v1/auth/login"})

    def test_legacy_surface_ignores_roles_and_says_so(self):
        clear_env()
        world = build_world(with_notifications=True, with_inventory=True)
        self.addCleanup(world.close)
        for resolver in (SwitchableResolver(()),
                         SwitchableResolver(RuntimeError("x"))):
            with self.subTest(resolver=resolver.answer):
                client = TestClient(create_app(
                    volume_db=str(world.volume_db),
                    dependency_db=str(world.dependency_db),
                    role_resolver=resolver))
                self.assertEqual(client.get("/api/v1/volumes").status_code,
                                 200)
                self.assertEqual(resolver.calls, [])
                note = client.get("/api/v1/health").json()[
                    "auth_posture_note"]
                self.assertIn("AUTH DISABLED", note)
                self.assertIn("ROLES ARE NOT ENFORCED", note)

    def test_legacy_surface_ignores_a_broken_assignments_env(self):
        clear_env()
        world = build_world()
        self.addCleanup(world.close)
        os.environ[ENV_ROLE_ASSIGNMENTS] = os.path.join(
            tempfile.gettempdir(), "olympus-no-such-roles-file.json")
        self.addCleanup(clear_env)
        client = TestClient(create_app(
            volume_db=str(world.volume_db),
            dependency_db=str(world.dependency_db)))
        self.assertEqual(client.get("/api/v1/volumes").status_code, 200)


class FileRoleResolverTests(unittest.TestCase):
    """The stdlib default resolver (OLYMPUS_ROLE_ASSIGNMENTS)."""

    def setUp(self):
        clear_env()
        self.addCleanup(clear_env)
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.path = Path(self._tmp.name) / "roles.json"

    def _write(self, content):
        if isinstance(content, (dict, list)):
            content = json.dumps(content)
        data = content if isinstance(content, bytes) else content.encode("utf-8")
        self.path.write_bytes(data)

    def _env_world(self):
        os.environ[ENV_ROLE_ASSIGNMENTS] = str(self.path)
        # role_resolver=None → nothing injected → the env resolver is used.
        world = _gated_world_keep_env(self)
        return world, login_token(world)

    # ---- integration through the env var

    def test_valid_file_admits_platform_administrator(self):
        self._write({FIXTURE_SUBJECT: [PA], "bob": ["media_administrator"]})
        world, token = self._env_world()
        self.assertEqual(world.client.get(
            "/api/v1/volumes", headers=bearer(token)).status_code, 200)

    def test_subject_without_pa_or_absent_is_forbidden(self):
        for content in ({FIXTURE_SUBJECT: ["media_administrator",
                                           "read_only_operator"]},
                        {FIXTURE_SUBJECT: []},
                        {"bob": [PA]},
                        {}):
            with self.subTest(content=content):
                self._write(content)
                world, token = self._env_world()
                _assert_forbidden(self, world.client.get(
                    "/api/v1/volumes", headers=bearer(token)))

    def test_unknown_role_ids_are_ignored(self):
        self._write({FIXTURE_SUBJECT: ["Platform Administrator",
                                       "PLATFORM_ADMINISTRATOR", "root"]})
        world, token = self._env_world()
        _assert_forbidden(self, world.client.get(
            "/api/v1/volumes", headers=bearer(token)))

    def test_missing_file_denies_and_is_never_created(self):
        world, token = self._env_world()  # self.path never written
        _assert_503(self, world.client.get(
            "/api/v1/volumes", headers=bearer(token)), "role_resolver_error")
        self.assertFalse(self.path.exists())

    def test_malformed_file_denies_503(self):
        self._write("{not json")
        world, token = self._env_world()
        _assert_503(self, world.client.get(
            "/api/v1/volumes", headers=bearer(token)), "role_resolver_error")

    def test_file_is_read_per_request(self):
        self._write({FIXTURE_SUBJECT: [PA]})
        world, token = self._env_world()
        get = lambda: world.client.get("/api/v1/volumes",
                                       headers=bearer(token))
        self.assertEqual(get().status_code, 200)
        self._write({FIXTURE_SUBJECT: ["media_administrator"]})
        _assert_forbidden(self, get())
        self._write("[]")
        _assert_503(self, get(), "role_resolver_error")
        self._write({FIXTURE_SUBJECT: [PA]})
        self.assertEqual(get().status_code, 200)
        self.path.unlink()
        _assert_503(self, get(), "role_resolver_error")

    def test_injected_resolver_takes_precedence_over_env(self):
        self._write({FIXTURE_SUBJECT: [PA]})
        os.environ[ENV_ROLE_ASSIGNMENTS] = str(self.path)
        world = _gated_world_keep_env(self, role_resolver=SwitchableResolver(()))
        token = login_token(world)
        _assert_forbidden(self, world.client.get(
            "/api/v1/volumes", headers=bearer(token)))

    def test_empty_env_value_means_not_configured(self):
        os.environ[ENV_ROLE_ASSIGNMENTS] = ""
        world = _gated_world_keep_env(self)
        token = login_token(world)
        _assert_503(self, world.client.get(
            "/api/v1/volumes", headers=bearer(token)),
            "role_resolver_not_configured")

    # ---- strict validation (unit level)

    def test_strict_validation_rejects_every_malformed_shape(self):
        cases = {
            "not_json": "{not json",
            "empty": "",
            "top_level_list": json.dumps([PA]),
            "top_level_string": json.dumps(PA),
            "top_level_null": "null",
            "value_string": json.dumps({FIXTURE_SUBJECT: PA}),
            "value_object": json.dumps({FIXTURE_SUBJECT: {PA: True}}),
            "value_null": json.dumps({FIXTURE_SUBJECT: None}),
            "non_string_entry": json.dumps({FIXTURE_SUBJECT: [PA, 1]}),
            "null_entry": json.dumps({FIXTURE_SUBJECT: [None]}),
            "nested_list_entry": json.dumps({FIXTURE_SUBJECT: [[PA]]}),
            "empty_subject": json.dumps({"": [PA]}),
            "duplicate_key": '{"alice": ["platform_administrator"], '
                             '"alice": []}',
            # Refused by the value-shape check (a NaN can only sit where a
            # list of strings is required); the constant check itself is
            # pinned by test_non_json_constants_are_refused_by_the_parser.
            "nan_value": '{"alice": NaN}',
            "not_utf8": b'{"alice": ["\xff"]}',
            "oversized": json.dumps({
                FIXTURE_SUBJECT: [PA],
                "pad": ["x" * (cp_auth.MAX_ROLE_ASSIGNMENTS_BYTES)]}),
        }
        resolver = FileRoleResolver(str(self.path))
        for label, content in cases.items():
            with self.subTest(case=label):
                self._write(content)
                with self.assertRaises(RoleResolverError):
                    resolver(FIXTURE_SUBJECT)

    def test_non_json_constants_are_refused_by_the_parser(self):
        # Pins parse_constant itself (review SPR2-A8-24 F-4 / mutant M11):
        # the refusal must come from the parser, before any shape check.
        resolver = FileRoleResolver(str(self.path))
        for constant in ("NaN", "Infinity", "-Infinity"):
            with self.subTest(constant=constant):
                self._write('{"alice": [%s]}' % constant)
                with self.assertRaisesRegex(RoleResolverError,
                                            "non-JSON constant"):
                    resolver(FIXTURE_SUBJECT)

    # ---- file safety (review SPR2-A8-24 F-3 / F-6)

    def test_world_writable_mode_bits_are_refused(self):
        # Pure decision over st_mode — runs on every platform.
        import stat as stat_mod
        refuse = cp_auth.role_file_mode_refusal
        self.assertIsNotNone(refuse(stat_mod.S_IFREG | 0o666))
        self.assertIsNotNone(refuse(stat_mod.S_IFREG | 0o602))
        self.assertIsNone(refuse(stat_mod.S_IFREG | 0o644))
        self.assertIsNone(refuse(stat_mod.S_IFREG | 0o600))
        self.assertIsNone(refuse(stat_mod.S_IFREG | 0o664))

    def test_world_writable_file_is_refused(self):
        import stat as stat_mod
        self._write({FIXTURE_SUBJECT: [PA]})
        os.chmod(self.path, 0o666)
        mode = os.stat(self.path).st_mode
        if os.name != "posix":
            self.skipTest(
                "non-POSIX host: st_mode write bits are synthesized from the "
                "read-only attribute (S_IWOTH is not a real permission here); "
                "the world-writable refusal is enforced on POSIX only")
        if not mode & stat_mod.S_IWOTH:
            self.skipTest("platform cannot represent S_IWOTH on this file")
        resolver = FileRoleResolver(str(self.path))
        with self.assertRaisesRegex(RoleResolverError, "world-writable"):
            resolver(FIXTURE_SUBJECT)
        os.chmod(self.path, 0o644)
        self.assertEqual(resolver(FIXTURE_SUBJECT), (PA,))

    def test_world_writable_file_denies_503_through_the_gate(self):
        import stat as stat_mod
        self._write({FIXTURE_SUBJECT: [PA]})
        os.chmod(self.path, 0o666)
        if os.name != "posix" or not (
                os.stat(self.path).st_mode & stat_mod.S_IWOTH):
            self.skipTest("S_IWOTH not representable/enforced on this host")
        world, token = self._env_world()
        _assert_503(self, world.client.get(
            "/api/v1/volumes", headers=bearer(token)), "role_resolver_error")

    def test_fifo_path_is_refused_without_blocking(self):
        if not hasattr(os, "mkfifo"):
            self.skipTest("no FIFOs on this platform")
        fifo = Path(self._tmp.name) / "roles.fifo"
        os.mkfifo(fifo)
        resolver = FileRoleResolver(str(fifo))
        with self.assertRaises(RoleResolverError):
            resolver(FIXTURE_SUBJECT)  # would block forever without O_NONBLOCK

    # ---- warning volume (review SPR2-A8-24 F-2)

    def test_unknown_role_warning_is_logged_once_per_file_version(self):
        self._write({FIXTURE_SUBJECT: [PA, "bogus"]})
        resolver = FileRoleResolver(str(self.path))
        with self.assertLogs("olympus.controlplane.auth", "WARNING") as logs:
            for _ in range(3):
                self.assertEqual(resolver(FIXTURE_SUBJECT), (PA,))
            # A new file version (different size) warns again, once.
            self._write({FIXTURE_SUBJECT: [PA, "bogus", "typo"]})
            for _ in range(3):
                resolver(FIXTURE_SUBJECT)
        unknown = [line for line in logs.output if "unknown role ids" in line]
        self.assertEqual(len(unknown), 2, logs.output)

    def test_directory_path_is_rejected(self):
        resolver = FileRoleResolver(self._tmp.name)
        with self.assertRaises(RoleResolverError):
            resolver(FIXTURE_SUBJECT)

    def test_valid_file_parsing(self):
        self._write({FIXTURE_SUBJECT: [PA, "bogus", "media_administrator"],
                     "bob": []})
        resolver = FileRoleResolver(str(self.path))
        self.assertEqual(resolver(FIXTURE_SUBJECT),
                         (PA, "media_administrator"))
        self.assertEqual(resolver("bob"), ())
        self.assertEqual(resolver("carol"), ())


def _gated_world_keep_env(test, **overrides):
    """A gated world WITHOUT clearing env (the env-resolver tests set
    OLYMPUS_ROLE_ASSIGNMENTS first) and with NO injected resolver unless
    overridden."""
    kwargs = dict(with_sessions=True, credential_verifier=fixture_verifier,
                  role_resolver=None)
    kwargs.update(overrides)
    world = build_world(**kwargs)
    test.addCleanup(world.close)
    return world


class RoleGateCrosscheckTests(unittest.TestCase):
    """Mirrored vocabulary is pinned (no silent drift)."""

    def test_console_role_is_the_identity_enum_member(self):
        self.assertIs(cp_auth.CONSOLE_ROLE, Role.PLATFORM_ADMINISTRATOR)

    def test_deny_vocabulary_matches_models(self):
        self.assertEqual(tuple(cp_models.ROLE_GATE_DENY_REASONS),
                         tuple(cp_auth.ROLE_GATE_DENY_REASONS))
        for code in ("forbidden", "role_resolver_not_configured",
                     "role_resolver_error"):
            self.assertIn(code, cp_models.API_ERROR_CODES)

    def test_holds_console_role_is_identity_typed(self):
        self.assertTrue(cp_auth.holds_console_role((PA,)))
        self.assertTrue(cp_auth.holds_console_role(
            (Role.PLATFORM_ADMINISTRATOR,)))
        for junk in ((), ("Platform Administrator",),
                     (_CallableStrSubclass(PA),), (PA.upper(),),
                     (Role.MEDIA_ADMINISTRATOR,)):
            with self.subTest(junk=junk):
                self.assertFalse(cp_auth.holds_console_role(junk))


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
