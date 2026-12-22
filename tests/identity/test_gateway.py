"""Unit tests for the fail-closed authentication gateway core (SPR2-A3-02).

Covers: the public-route allowlist (deny-by-default, exact matching,
hostile configuration), the ``authenticate`` matrix (missing/malformed/
unknown-scheme headers; unknown/expired/revoked sessions; store faults —
every deny machine-readable and material-free), the login service (success
creates a store session with the caller-supplied opaque id + TTL; failure
modes are auditable and rate-limit-aware), the pure sliding-window rate
limit (windows, lockout, global window — deterministic under caller time),
and the boundaries: no clocks, no id generation, no credential material in
the core.
"""

from __future__ import annotations

import unittest
from datetime import datetime, timedelta, timezone

from identity import (
    SessionExistsError,
    SessionInvalidError,
    SessionStore,
    SessionValidationError,
)
from identity.gateway import (
    AUDIT_LOGIN_FAILED,
    AUDIT_LOGIN_RATE_LIMITED,
    AUDIT_LOGIN_SUCCEEDED,
    DEFAULT_PUBLIC_ROUTES,
    DENY_EXPIRED,
    DENY_MALFORMED_AUTHORIZATION,
    DENY_MISSING_AUTHORIZATION,
    DENY_REVOKED,
    DENY_STORE_ERROR,
    DENY_UNKNOWN_SCHEME,
    DENY_UNKNOWN_SESSION,
    LOGIN_INVALID_CREDENTIALS,
    LOGIN_RATE_LIMITED,
    LOGIN_SESSION_CREATE_FAILED,
    LOGIN_STORE_ERROR,
    LOGIN_VERIFIER_ERROR,
    MAX_RATE_LIMIT_KEY_LENGTH,
    RL_GLOBAL_WINDOW,
    RL_SUBJECT_LOCKED,
    RL_SUBJECT_WINDOW,
    AuthDecision,
    GatewayPolicy,
    GatewayPolicyError,
    LoginOutcome,
    LoginService,
    RateLimitDecision,
    RateLimitPolicy,
    RouteDecision,
    authenticate,
    evaluate_route,
)
import identity.gateway as gateway_module


def make_test_db_path(prefix="gateway"):
    """Unique DB path in the gitignored workspace tmp/ dir (storage style)."""
    import tempfile
    from pathlib import Path
    from uuid import uuid4

    workspace_tmp = (
        Path(__file__).resolve().parent.parent.parent / "tmp" / "spr2-a3-02-tests"
    )
    token = uuid4().hex[:12]
    try:
        workspace_tmp.mkdir(parents=True, exist_ok=True)
        return workspace_tmp / f"{prefix}-{token}.sqlite3"
    except OSError:
        return Path(tempfile.gettempdir()) / f"olympus-{prefix}-{token}.sqlite3"


class StoreTestBase(unittest.TestCase):
    def setUp(self):
        self.path = make_test_db_path()
        self.addCleanup(self._cleanup_db_files, self.path)

    @staticmethod
    def _cleanup_db_files(path):
        import os

        for suffix in ("", "-wal", "-shm", "-journal"):
            candidate = str(path) + suffix
            if os.path.exists(candidate):
                os.unlink(candidate)

    def make_store(self) -> SessionStore:
        return SessionStore(self.path)


class Headers:
    """Minimal case-insensitive multi-headers fixture (wiring shape)."""

    def __init__(self, **values):
        self._values = {k.lower(): v for k, v in values.items()}

    def items(self):
        return list(self._values.items())


class PlainDictHeaders(dict):
    """A plain dict (no .items override needed — dict.items works)."""


class HeadersFixture(StoreTestBase):
    def setUp(self):
        super().setUp()
        self.store = self.make_store()
        self.t0 = datetime(2026, 12, 22, 12, 0, 0, tzinfo=timezone.utc)
        # WELL inside the default ttl=3600 window (t0+30min): authenticating
        # AT t0+3600 would be the expiry instant itself — correctly expired.
        self.t1 = self.t0 + timedelta(minutes=30)

    def create_session(self, subject="alice", session_id="opaque-ref-1",
                       ttl=3600, now=None):
        self.store.create(
            subject, session_id, ttl,
            now=now if now is not None else self.t0,
        )
        return session_id

    def bearer(self, token="opaque-ref-1"):
        return Headers(Authorization=f"Bearer {token}")


class PublicRouteTests(HeadersFixture):
    """GatewayPolicy: deny-by-default public-route allowlist."""

    def test_default_allowlist_is_exactly_openapi_and_health(self):
        policy = GatewayPolicy()
        self.assertEqual(
            policy.public_routes, ("/openapi.json", "/api/v1/health")
        )
        self.assertEqual(
            DEFAULT_PUBLIC_ROUTES, ("/openapi.json", "/api/v1/health")
        )

    def test_default_routes_are_public(self):
        policy = GatewayPolicy()
        for route in ("/openapi.json", "/api/v1/health"):
            self.assertEqual(policy.route_class(route), "public")
            self.assertTrue(policy.is_public(route))

    def test_everything_else_is_protected_by_default(self):
        policy = GatewayPolicy()
        for route in (
            "/", "/api/v1", "/api/v1/", "/api/v1/health/", "/API/V1/HEALTH",
            "/api/v1/notifications", "/api/v1/notifications/1/ack",
            "/api/v1/explorer/search", "/openapi.json/", "//openapi.json",
            "/api/v1/health?x=1", "/admin", "/docs",
        ):
            self.assertEqual(
                policy.route_class(route), "protected",
                msg=f"{route!r} must be protected (deny by default)",
            )

    def test_matching_is_exact_and_case_sensitive(self):
        policy = GatewayPolicy()
        self.assertEqual(policy.route_class("/OpenAPI.json"), "protected")
        self.assertEqual(policy.route_class("/OPENAPI.JSON"), "protected")

    def test_explicit_allowlist_replaces_the_default(self):
        policy = GatewayPolicy(public_routes=("/api/v1/health",))
        self.assertEqual(policy.public_routes, ("/api/v1/health",))
        self.assertTrue(policy.is_public("/api/v1/health"))
        self.assertFalse(policy.is_public("/openapi.json"))

    def test_empty_allowlist_denies_everything(self):
        policy = GatewayPolicy(public_routes=[])
        self.assertEqual(policy.public_routes, ())
        for route in ("/openapi.json", "/api/v1/health", "/", None):
            self.assertFalse(policy.is_public(route))

    def test_deduplication_preserves_order(self):
        policy = GatewayPolicy(
            public_routes=("/b", "/a", "/b", "/a", "/c")
        )
        self.assertEqual(policy.public_routes, ("/b", "/a", "/c"))

    def test_hostile_configuration_is_refused_at_construction(self):
        for bad in (
            ("", " "),
            ("/ok", ""),
            ("/ok", 7),
            ("/ok", None),
            (b"/bytes",),
        ):
            with self.assertRaises(GatewayPolicyError):
                GatewayPolicy(public_routes=bad)

    def test_non_iterable_configuration_is_refused(self):
        with self.assertRaises(GatewayPolicyError):
            GatewayPolicy(public_routes=42)

    def test_hostile_paths_stay_protected(self):
        policy = GatewayPolicy()
        for path in (None, 7, b"/openapi.json", ["openapi.json"], object()):
            self.assertEqual(policy.route_class(path), "protected")


class AuthenticateMatrixTests(HeadersFixture):
    """authenticate(): the six-case deny matrix + the allow path."""

    def test_missing_header_denies(self):
        decision = authenticate(None, self.store, now=self.t1)
        self.assertFalse(decision.allowed)
        self.assertEqual(decision.reason, DENY_MISSING_AUTHORIZATION)
        self.assertIsNone(decision.subject)
        self.assertIsNone(decision.session_id)
        self.assertIsNone(decision.session)

    def test_empty_headers_container_denies(self):
        for empty in ({}, Headers()):
            decision = authenticate(empty, self.store, now=self.t1)
            self.assertFalse(decision.allowed)
            self.assertEqual(decision.reason, DENY_MISSING_AUTHORIZATION)

    def test_malformed_header_denies(self):
        cases = [
            "Bearer",                        # scheme only
            "Bearer ",                       # scheme + OWS only
            "Bearer opaque extra",           # multiple credential segments
            "Bearer\topaque\tref",           # inner tabs = 3 segments
        ]
        for value in cases:
            with self.subTest(value=value):
                decision = authenticate(
                    {"Authorization": value}, self.store, now=self.t1
                )
                self.assertFalse(decision.allowed)
                self.assertEqual(
                    decision.reason, DENY_MALFORMED_AUTHORIZATION
                )

    def test_empty_authorization_value_classifies_as_missing(self):
        # An Authorization header present but empty/whitespace carries no
        # credentials at all: classified as missing (machine-readable
        # either way — both deny).
        for value in ("", "   "):
            with self.subTest(value=value):
                decision = authenticate(
                    {"Authorization": value}, self.store, now=self.t1
                )
                self.assertFalse(decision.allowed)
                self.assertEqual(decision.reason, DENY_MISSING_AUTHORIZATION)

    def test_unknown_scheme_denies(self):
        for value in (
            "Basic dXNlcjpwYXNz",
            "basic dXNlcjpwYXNz",
            "TOKEN opaque-ref-1",
            "bearer-x opaque-ref-1",   # scheme prefix games: unknown scheme
            "X-Bearer opaque-ref-1",
        ):
            with self.subTest(value=value):
                decision = authenticate(
                    {"Authorization": value}, self.store, now=self.t1
                )
                self.assertFalse(decision.allowed)
                self.assertEqual(decision.reason, DENY_UNKNOWN_SCHEME)

    def test_scheme_case_insensitive_and_token_verbatim(self):
        # RFC 7235: the auth-scheme is case-insensitive; the credential is
        # used verbatim as the opaque reference.
        self.create_session(subject="alice", session_id="Opaque-Ref-9")
        for value in (
            "Bearer Opaque-Ref-9",
            "bearer Opaque-Ref-9",
            "BEARER Opaque-Ref-9",
            "bEaReR  Opaque-Ref-9",  # mixed case + extra OWS collapses
        ):
            with self.subTest(value=value):
                decision = authenticate(
                    {"Authorization": value}, self.store, now=self.t1
                )
                self.assertTrue(decision.allowed, value)
                self.assertEqual(decision.subject, "alice")
                self.assertEqual(decision.session_id, "Opaque-Ref-9")

    def test_case_insensitive_header_name(self):
        self.create_session()
        for container in (
            {"authorization": "Bearer opaque-ref-1"},
            {"AUTHORIZATION": "Bearer opaque-ref-1"},
            {"AuThOrIzAtIoN": "Bearer opaque-ref-1"},
            Headers(Authorization="Bearer opaque-ref-1"),
        ):
            with self.subTest(container=type(container).__name__):
                decision = authenticate(container, self.store, now=self.t1)
                self.assertTrue(decision.allowed)

    def test_unknown_session_denies(self):
        decision = authenticate(
            self.bearer("no-such-ref"), self.store, now=self.t1
        )
        self.assertFalse(decision.allowed)
        self.assertEqual(decision.reason, DENY_UNKNOWN_SESSION)

    def test_expired_session_denies(self):
        self.create_session(ttl=60)  # expires at t0+60s
        decision = authenticate(
            self.bearer(), self.store,
            now=self.t0 + timedelta(seconds=60),  # the boundary itself
        )
        self.assertFalse(decision.allowed)
        self.assertEqual(decision.reason, DENY_EXPIRED)
        # One second before the boundary the same session is allowed.
        before = authenticate(
            self.bearer(), self.store,
            now=self.t0 + timedelta(seconds=59),
        )
        self.assertTrue(before.allowed)

    def test_revoked_session_denies(self):
        self.create_session()
        self.store.revoke(
            "opaque-ref-1", actor="admin", reason="device lost", now=self.t0
        )
        decision = authenticate(self.bearer(), self.store, now=self.t1)
        self.assertFalse(decision.allowed)
        self.assertEqual(decision.reason, DENY_REVOKED)

    def test_valid_session_allows_with_identity(self):
        self.create_session(subject="bob", session_id="ref-bob")
        decision = authenticate(
            Headers(Authorization="Bearer ref-bob"), self.store, now=self.t1
        )
        self.assertTrue(decision.allowed)
        self.assertIsNone(decision.reason)
        self.assertEqual(decision.subject, "bob")
        self.assertEqual(decision.session_id, "ref-bob")
        self.assertIsNotNone(decision.session)
        self.assertEqual(decision.session.subject, "bob")
        # Machine-readable shape for the wiring.
        as_dict = decision.to_dict()
        self.assertEqual(
            as_dict,
            {
                "allowed": True,
                "reason": None,
                "subject": "bob",
                "session_id": "ref-bob",
            },
        )

    def test_deny_decisions_carry_no_presented_material(self):
        # The presented bearer value must never be echoed into a deny
        # decision (secret-shaped input stays out of decisions/logs).
        presented = "super-secret-token-value-123"
        for container in (
            {"Authorization": f"Bearer {presented}"},
            {"Authorization": f"Basic {presented}"},
            {"Authorization": f"Bearer a b c {presented}"},
        ):
            decision = authenticate(container, self.store, now=self.t1)
            self.assertFalse(decision.allowed)
            rendered = repr(decision) + str(decision.to_dict())
            self.assertNotIn(presented, rendered)
            self.assertIsNone(decision.session_id)
            self.assertIsNone(decision.subject)
            self.assertIsNone(decision.session)

    def test_store_faults_fail_closed_with_store_error(self):
        class ExplodingStore:
            def validate(self, session_id, *, now=None):
                raise RuntimeError("disk on fire")

        decision = authenticate(
            self.bearer(), ExplodingStore(), now=self.t1
        )
        self.assertFalse(decision.allowed)
        self.assertEqual(decision.reason, DENY_STORE_ERROR)

    def test_null_store_fails_closed(self):
        decision = authenticate(self.bearer(), None, now=self.t1)
        self.assertFalse(decision.allowed)
        self.assertEqual(decision.reason, DENY_STORE_ERROR)

    def test_non_mapping_headers_fail_closed_missing(self):
        for container in (None, 42, object(), "Bearer opaque-ref-1"):
            decision = authenticate(container, self.store, now=self.t1)
            self.assertFalse(decision.allowed)
            self.assertEqual(decision.reason, DENY_MISSING_AUTHORIZATION)

    def test_non_string_header_value_fails_closed(self):
        decision = authenticate(
            {"Authorization": 12345}, self.store, now=self.t1
        )
        self.assertFalse(decision.allowed)
        self.assertEqual(decision.reason, DENY_MISSING_AUTHORIZATION)

    def test_oversized_bearer_reference_denies_malformed(self):
        # An 8193-char reference can never be a valid opaque id (store
        # bound 8192): the presentation is malformed, fail closed.
        decision = authenticate(
            self.bearer("x" * 8193), self.store, now=self.t1
        )
        self.assertFalse(decision.allowed)
        self.assertEqual(decision.reason, DENY_MALFORMED_AUTHORIZATION)

    def test_no_clock_default_is_ever_used(self):
        # A session long expired relative to the caller's now must deny
        # even though a real clock would be "now" (core has no clock).
        self.create_session(ttl=1)
        decision = authenticate(
            self.bearer(), self.store,
            now=self.t0 + timedelta(days=365),
        )
        self.assertFalse(decision.allowed)
        self.assertEqual(decision.reason, DENY_EXPIRED)

    def test_now_contract_is_enforced(self):
        self.create_session()
        for bad_now in (None, 1234.5, "2026-12-22T12:00:00+00:00",
                        self.t1.replace(tzinfo=None)):
            with self.subTest(bad_now=bad_now):
                with self.assertRaises(GatewayPolicyError):
                    authenticate(self.bearer(), self.store, now=bad_now)
        # now is keyword-only (structural: no clocks by accident).
        with self.assertRaises(TypeError):
            authenticate(self.bearer(), self.store, self.t1)


class RouteGateTests(HeadersFixture):
    """evaluate_route: the composed deny-by-default gate."""

    def test_public_route_short_circuits_authentication(self):
        policy = GatewayPolicy()
        decision = evaluate_route(
            policy, "/api/v1/health", None, self.store, now=self.t1
        )
        self.assertIsInstance(decision, RouteDecision)
        self.assertEqual(decision.route_class, "public")
        self.assertIsNone(decision.auth)

    def test_unknown_routes_are_protected_even_without_auth_header(self):
        policy = GatewayPolicy()
        for path in (
            "/api/v1/notifications", "/", "/anything", None, 7,
            "/api/v1/health/", "/openapi.json?x",
        ):
            with self.subTest(path=path):
                decision = evaluate_route(
                    policy, path, None, self.store, now=self.t1
                )
                self.assertEqual(decision.route_class, "protected")
                self.assertFalse(decision.auth.allowed)
                self.assertEqual(
                    decision.auth.reason, DENY_MISSING_AUTHORIZATION
                )

    def test_protected_route_with_valid_session_allows(self):
        self.create_session()
        policy = GatewayPolicy()
        decision = evaluate_route(
            policy, "/api/v1/notifications", self.bearer(), self.store,
            now=self.t1,
        )
        self.assertEqual(decision.route_class, "protected")
        self.assertTrue(decision.auth.allowed)
        self.assertEqual(decision.auth.subject, "alice")

    def test_policy_argument_is_type_checked(self):
        with self.assertRaises(GatewayPolicyError):
            evaluate_route(object(), "/x", None, self.store, now=self.t1)

    def test_empty_allowlist_gate_denies_even_defaults(self):
        policy = GatewayPolicy(public_routes=[])
        for path in ("/openapi.json", "/api/v1/health"):
            decision = evaluate_route(
                policy, path, self.bearer(), self.store, now=self.t1
            )
            self.assertEqual(decision.route_class, "protected")


class VerifierFixture(HeadersFixture):
    def setUp(self):
        super().setUp()
        self.calls = []

    def make_verifier(self, valid_subjects=("alice",)):
        def verifier(subject, credential):
            self.calls.append((subject, credential))
            return subject in valid_subjects and credential == "right-secret"

        return verifier

    def make_login(self, **rl_kwargs):
        limits = RateLimitPolicy(**rl_kwargs) if rl_kwargs else RateLimitPolicy()
        return LoginService(
            verifier=self.make_verifier(),
            session_store=self.store,
            rate_limit_policy=limits,
        ), limits

    def attempt(self, service, subject="alice", credential="right-secret",
                session_id="opaque-ref-1", ttl=3600, now=None):
        return service.login(
            subject, credential, session_id, ttl,
            now=now if now is not None else self.t0,
        )


class LoginSuccessTests(VerifierFixture):
    def test_successful_login_creates_session_with_caller_id_and_ttl(self):
        service, _ = self.make_login()
        outcome = self.attempt(service, session_id="opaque-ref-77", ttl=120)
        self.assertTrue(outcome.allowed)
        self.assertIsNone(outcome.reason)
        self.assertEqual(outcome.subject, "alice")
        self.assertEqual(outcome.session_id, "opaque-ref-77")
        self.assertIsNotNone(outcome.session)
        self.assertEqual(
            outcome.session.expires_at,
            (self.t0 + timedelta(seconds=120)).isoformat(),
        )
        self.assertEqual(
            outcome.audit,
            {
                "event": AUDIT_LOGIN_SUCCEEDED,
                "subject": "alice",
                "session_id": "opaque-ref-77",
                "at": self.t0.isoformat(),
            },
        )

    def test_created_session_authenticates_immediately(self):
        service, _ = self.make_login()
        outcome = self.attempt(service, session_id="ref-live")
        self.assertTrue(outcome.allowed)
        decision = authenticate(
            Headers(Authorization="Bearer ref-live"), self.store, now=self.t0
        )
        self.assertTrue(decision.allowed)
        self.assertEqual(decision.subject, "alice")

    def test_login_success_clears_prior_failures(self):
        service, limits = self.make_login()
        # Two failures first, then a success, then two more failures:
        # without the reset the third would deny (window of 5).
        service.login("alice", "wrong", "s-1", 3600, now=self.t0)
        service.login("alice", "wrong", "s-2", 3600, now=self.t0)
        outcome = self.attempt(service, session_id="s-3")
        self.assertTrue(outcome.allowed)
        for i in range(4):
            outcome = service.login(
                "alice", "wrong", f"f-{i}", 3600, now=self.t0
            )
            self.assertFalse(outcome.allowed)
        self.assertEqual(outcome.reason, LOGIN_INVALID_CREDENTIALS)

    def test_device_label_is_forwarded_to_the_store(self):
        service, _ = self.make_login()
        outcome = service.login(
            "alice", "right-secret", "ref-dev", 3600,
            now=self.t0, device_label="home laptop",
        )
        self.assertTrue(outcome.allowed)
        self.assertEqual(outcome.session.device_label, "home laptop")

    def test_verifier_receives_exactly_subject_and_credential(self):
        service, _ = self.make_login()
        self.attempt(service, subject="alice", credential="right-secret")
        self.assertEqual(self.calls, [("alice", "right-secret")])


class LoginFailureTests(VerifierFixture):
    def test_wrong_password_denies_and_is_auditable(self):
        service, _ = self.make_login()
        outcome = self.attempt(service, credential="wrong")
        self.assertFalse(outcome.allowed)
        self.assertEqual(outcome.reason, LOGIN_INVALID_CREDENTIALS)
        self.assertEqual(
            outcome.audit,
            {
                "event": AUDIT_LOGIN_FAILED,
                "subject": "alice",
                "reason": LOGIN_INVALID_CREDENTIALS,
                "detail": "verifier_denied",
                "at": self.t0.isoformat(),
            },
        )

    def test_unknown_subject_denies_without_creating_a_session(self):
        service, _ = self.make_login()
        outcome = self.attempt(service, subject="mallory")
        self.assertFalse(outcome.allowed)
        self.assertEqual(outcome.reason, LOGIN_INVALID_CREDENTIALS)
        with self.assertRaises(Exception):
            self.store.get("opaque-ref-1")  # nothing was created

    def test_verifier_raising_fails_closed_and_counts(self):
        def broken_verifier(subject, credential):
            raise RuntimeError("secrets backend unreachable")

        limits = RateLimitPolicy(max_attempts=2, lockout_seconds=0,
                                 window_seconds=300)
        service = LoginService(broken_verifier, self.store, limits)
        outcome = self.attempt(service)
        self.assertFalse(outcome.allowed)
        self.assertEqual(outcome.reason, LOGIN_VERIFIER_ERROR)
        self.assertEqual(outcome.audit["detail"], "verifier_raised")
        # Counted as a failure: a second verifier-stage failure reaches
        # max_attempts=2 and denies.
        outcome = self.attempt(service, session_id="s-9")
        self.assertFalse(outcome.allowed)
        decision = limits.check("alice", self.t0)
        self.assertFalse(decision.allowed)
        self.assertEqual(decision.reason, RL_SUBJECT_WINDOW)

    def test_verifier_non_bool_return_fails_closed_and_counts(self):
        for bad_return in (1, "yes", None, object(), [True]):
            with self.subTest(bad_return=bad_return):
                def lying_verifier(subject, credential, _r=bad_return):
                    return _r

                limits = RateLimitPolicy(max_attempts=1)
                service = LoginService(lying_verifier, self.store, limits)
                outcome = service.login(
                    "alice", "right-secret", "ref-x", 3600, now=self.t0
                )
                self.assertFalse(outcome.allowed)
                self.assertEqual(outcome.reason, LOGIN_VERIFIER_ERROR)
                # A contract-violating verifier denies BEFORE any trust is
                # granted; the failure is counted (max_attempts=1 → lock).
                decision = limits.check("alice", self.t0)
                self.assertFalse(decision.allowed)
                self.assertEqual(decision.reason, RL_SUBJECT_LOCKED)

    def test_duplicate_opaque_id_denies_without_budget_consumption(self):
        service, limits = self.make_login()
        first = self.attempt(service, session_id="ref-dup")
        self.assertTrue(first.allowed)
        # Second successful login reusing the same opaque id: the store
        # refuses (duplicate), the login denies, and no failure is
        # recorded (the limiter window stays clean).
        second = self.attempt(service, session_id="ref-dup")
        self.assertFalse(second.allowed)
        self.assertEqual(second.reason, LOGIN_SESSION_CREATE_FAILED)
        self.assertEqual(second.audit["detail"], "SessionExistsError")
        self.assertTrue(limits.check("alice", self.t0).allowed)

    def test_invalid_ttl_denies_without_budget_consumption(self):
        service, limits = self.make_login()
        outcome = self.attempt(service, ttl=0)
        self.assertFalse(outcome.allowed)
        self.assertEqual(outcome.reason, LOGIN_SESSION_CREATE_FAILED)
        self.assertTrue(limits.check("alice", self.t0).allowed)

    def test_store_fault_during_create_denies_store_error(self):
        class ExplodingStore:
            def create(self, *args, **kwargs):
                raise RuntimeError("disk on fire")

        limits = RateLimitPolicy()
        service = LoginService(
            self.make_verifier(), ExplodingStore(), limits
        )
        outcome = self.attempt(service)
        self.assertFalse(outcome.allowed)
        self.assertEqual(outcome.reason, LOGIN_STORE_ERROR)
        self.assertEqual(outcome.audit["detail"], "RuntimeError")

    def test_non_string_credential_denies_and_counts(self):
        limits = RateLimitPolicy(max_attempts=2, lockout_seconds=0,
                                 window_seconds=300)
        service = LoginService(
            self.make_verifier(), self.store, limits
        )
        outcome = self.attempt(service, credential=12345)
        self.assertFalse(outcome.allowed)
        self.assertEqual(outcome.reason, LOGIN_INVALID_CREDENTIALS)
        self.assertEqual(outcome.audit["detail"], "invalid_credential_shape")
        # Credential-stage failure: budget consumed — the second shape
        # failure reaches max_attempts=2 and the limiter denies the third.
        outcome = self.attempt(service, credential=12345, session_id="r2")
        self.assertFalse(outcome.allowed)
        third = service.login(
            "alice", "right-secret", "r3", 3600, now=self.t0
        )
        self.assertFalse(third.allowed)
        self.assertEqual(third.reason, LOGIN_RATE_LIMITED)

    def test_invalid_subject_shape_denies_and_counts(self):
        for bad_subject in (None, "", "   ", 7, ["alice"]):
            with self.subTest(bad_subject=bad_subject):
                limits = RateLimitPolicy(max_attempts=1, lockout_seconds=0,
                                         window_seconds=300)
                service = LoginService(
                    self.make_verifier(), self.store, limits
                )
                outcome = self.attempt(service, subject=bad_subject)
                self.assertFalse(outcome.allowed)
                self.assertEqual(
                    outcome.reason, LOGIN_INVALID_CREDENTIALS
                )
                self.assertEqual(
                    outcome.audit["detail"], "invalid_subject_shape"
                )
                if isinstance(bad_subject, str):
                    # A whitespace-only string normalizes to a clean
                    # empty attribution, never raw padding.
                    self.assertEqual(outcome.audit["subject"], "")
                else:
                    self.assertEqual(
                        outcome.audit["subject"], "<invalid-subject>"
                    )
                # Counted under the bad subject's own normalized bucket:
                # with max_attempts=1 the limiter now denies that key.
                decision = limits.check(bad_subject, self.t0)
                self.assertFalse(decision.allowed)
                self.assertEqual(decision.reason, RL_SUBJECT_WINDOW)

    def test_denied_outcomes_carry_no_credential_material(self):
        service, _ = self.make_login()
        secret = "right-secret"
        for kwargs in (
            {"credential": "totally-wrong"},
            {"credential": 12345},
            {"subject": "mallory", "credential": secret},
        ):
            outcome = self.attempt(service, **kwargs)
            self.assertFalse(outcome.allowed)
            rendered = repr(outcome) + str(outcome.to_dict())
            self.assertNotIn("right-secret", rendered)

    def test_rate_limited_attempts_never_reach_the_verifier(self):
        service, limits = self.make_login()
        # Saturate the window directly.
        for i in range(5):
            limits.record_failure("alice", self.t0)
        calls_before = len(self.calls)
        outcome = self.attempt(service)
        self.assertFalse(outcome.allowed)
        self.assertEqual(outcome.reason, LOGIN_RATE_LIMITED)
        self.assertEqual(len(self.calls), calls_before)

    def test_rate_limited_attempt_is_not_recorded_again(self):
        service, limits = self.make_login()
        for i in range(5):
            limits.record_failure("alice", self.t0)
        self.attempt(service)  # denied by the limiter
        outcome = service.login(
            "alice", "right-secret", "r-9", 3600,
            now=self.t0 + timedelta(seconds=1),
        )
        self.assertFalse(outcome.allowed)
        self.assertEqual(outcome.reason, LOGIN_RATE_LIMITED)
        # The in-window failure count is unchanged (still exactly 5):
        # proving it via the lock end staying fixed.
        self.assertEqual(
            limits.check("alice", self.t0 + timedelta(seconds=2)).reason,
            RL_SUBJECT_LOCKED,
        )

    def test_now_contract_is_enforced(self):
        service, _ = self.make_login()
        for bad_now in (None, 12.5, "2026-12-22T12:00:00+00:00"):
            with self.subTest(bad_now=bad_now):
                with self.assertRaises(GatewayPolicyError):
                    service.login(
                        "alice", "right-secret", "ref-n", 3600, now=bad_now
                    )
        with self.assertRaises(TypeError):
            service.login("alice", "right-secret", "ref-n", 3600, self.t0)

    def test_login_service_construction_is_type_checked(self):
        limits = RateLimitPolicy()
        with self.assertRaises(GatewayPolicyError):
            LoginService("not-callable", self.store, limits)
        with self.assertRaises(GatewayPolicyError):
            LoginService(lambda s, c: True, None, limits)
        with self.assertRaises(GatewayPolicyError):
            LoginService(
                lambda s, c: True, self.store, "not-a-policy"
            )


class RateLimitWindowTests(unittest.TestCase):
    """RateLimitPolicy: sliding windows + lockout, caller-supplied time."""

    T0 = 1000.0

    def make_policy(self, **kwargs):
        return RateLimitPolicy(**kwargs)

    def test_defaults_are_the_documented_policy(self):
        from identity.gateway import (
            DEFAULT_GLOBAL_MAX_ATTEMPTS,
            DEFAULT_GLOBAL_WINDOW_SECONDS,
            DEFAULT_LOCKOUT_SECONDS,
            DEFAULT_MAX_ATTEMPTS,
            DEFAULT_WINDOW_SECONDS,
        )

        policy = self.make_policy()
        self.assertEqual(policy._max_attempts, DEFAULT_MAX_ATTEMPTS)
        self.assertEqual(policy._window, DEFAULT_WINDOW_SECONDS)
        self.assertEqual(
            policy._global_max, DEFAULT_GLOBAL_MAX_ATTEMPTS
        )
        self.assertEqual(
            policy._global_window, DEFAULT_GLOBAL_WINDOW_SECONDS
        )
        self.assertEqual(policy._lockout, DEFAULT_LOCKOUT_SECONDS)

    def test_check_is_a_pure_read(self):
        policy = self.make_policy()
        for t in (self.T0, self.T0 + 1, self.T0 + 2):
            self.assertTrue(policy.check("alice", t).allowed)
        # check() never recorded anything: even the 5th call allows.
        self.assertTrue(policy.check("alice", self.T0 + 10).allowed)

    def test_window_denies_at_max_attempts(self):
        policy = self.make_policy(max_attempts=3, window_seconds=60,
                                  lockout_seconds=0)
        policy.record_failure("alice", self.T0)
        policy.record_failure("alice", self.T0 + 10)
        self.assertTrue(policy.check("alice", self.T0 + 20).allowed)
        policy.record_failure("alice", self.T0 + 20)
        decision = policy.check("alice", self.T0 + 30)
        self.assertFalse(decision.allowed)
        self.assertEqual(decision.reason, RL_SUBJECT_WINDOW)
        # All 3 failures are in-window; the deny lifts only when the
        # OLDEST (T0) ages out → retry hint = T0 + 60 - (T0+30) = 30s.
        self.assertAlmostEqual(decision.retry_after_seconds, 30.0)

    def test_sliding_window_ages_out(self):
        policy = self.make_policy(max_attempts=2, window_seconds=60,
                                  lockout_seconds=0)
        policy.record_failure("alice", self.T0)
        policy.record_failure("alice", self.T0 + 10)
        self.assertFalse(policy.check("alice", self.T0 + 15).allowed)
        # At T0+60 the T0 failure ages out (strict boundary) — the
        # T0+10 failure alone stays under max_attempts=2 → allowed.
        decision = policy.check("alice", self.T0 + 60)
        self.assertTrue(decision.allowed)
        # ... and one more failure re-saturates.
        policy.record_failure("alice", self.T0 + 65)
        self.assertFalse(policy.check("alice", self.T0 + 66).allowed)

    def test_boundary_event_at_exactly_window_age_is_expired(self):
        policy = self.make_policy(max_attempts=1, window_seconds=60,
                                  lockout_seconds=0)
        policy.record_failure("alice", self.T0)
        self.assertFalse(policy.check("alice", self.T0 + 59).allowed)
        self.assertTrue(policy.check("alice", self.T0 + 60).allowed)

    def test_lockout_denies_after_saturation(self):
        policy = self.make_policy(max_attempts=3, window_seconds=60,
                                  lockout_seconds=300)
        for i in range(3):
            policy.record_failure("alice", self.T0 + i * 10)
        decision = policy.check("alice", self.T0 + 31)
        self.assertFalse(decision.allowed)
        self.assertEqual(decision.reason, RL_SUBJECT_LOCKED)
        # Lock started at the last failure (T0+20): retry = 20+300-31.
        self.assertAlmostEqual(decision.retry_after_seconds, 289.0)
        # Even after the window would have aged out, the lock holds.
        self.assertFalse(policy.check("alice", self.T0 + 100).allowed)

    def test_lock_releases_at_exact_end_interval_half_open(self):
        policy = self.make_policy(max_attempts=3, window_seconds=60,
                                  lockout_seconds=300)
        for i in range(3):
            policy.record_failure("alice", self.T0 + i)
        # Lock: [T0+2, T0+302). At T0+301 still locked…
        self.assertFalse(policy.check("alice", self.T0 + 301).allowed)
        # …at the exact end the lock is released (and the window is clean).
        decision = policy.check("alice", self.T0 + 302)
        self.assertTrue(decision.allowed)
        self.assertIsNone(decision.reason)

    def test_lock_is_not_extended_by_later_failures(self):
        policy = self.make_policy(max_attempts=2, window_seconds=60,
                                  lockout_seconds=100)
        policy.record_failure("alice", self.T0)
        policy.record_failure("alice", self.T0 + 1)  # saturates → lock to T0+101
        policy.record_failure("alice", self.T0 + 50)  # inside the lock
        self.assertFalse(policy.check("alice", self.T0 + 50).allowed)
        # The lock end is unchanged: T0+101, not T0+150.
        decision = policy.check("alice", self.T0 + 101)
        self.assertTrue(decision.allowed)

    def test_stale_lock_does_not_block_a_future_lockout(self):
        policy = self.make_policy(max_attempts=2, window_seconds=60,
                                  lockout_seconds=100)
        policy.record_failure("alice", self.T0)
        policy.record_failure("alice", self.T0 + 1)  # lock [T0+1, T0+101)
        # Long after: lock expired and pruned, window empty.
        policy.check("alice", self.T0 + 5000)
        # A fresh saturation must lock again (stale-lock regression).
        policy.record_failure("alice", self.T0 + 5001)
        policy.record_failure("alice", self.T0 + 5002)
        decision = policy.check("alice", self.T0 + 5003)
        self.assertFalse(decision.allowed)
        self.assertEqual(decision.reason, RL_SUBJECT_LOCKED)

    def test_lockout_zero_disables_lockout(self):
        policy = self.make_policy(max_attempts=2, window_seconds=60,
                                  lockout_seconds=0)
        policy.record_failure("alice", self.T0)
        policy.record_failure("alice", self.T0 + 1)
        decision = policy.check("alice", self.T0 + 2)
        self.assertFalse(decision.allowed)
        self.assertEqual(decision.reason, RL_SUBJECT_WINDOW)

    def test_success_resets_subject_state_only(self):
        policy = self.make_policy(max_attempts=2, window_seconds=600,
                                  lockout_seconds=0)
        policy.record_failure("alice", self.T0)
        policy.record_failure("alice", self.T0 + 1)
        policy.record_failure("bob", self.T0 + 2)
        policy.record_success("alice", self.T0 + 3)
        self.assertTrue(policy.check("alice", self.T0 + 3).allowed)
        # bob's own failure state is untouched by alice's success: bob is
        # already saturated (1 failure + 1 more below → window deny).
        policy.record_failure("bob", self.T0 + 4)  # bob's 2nd → saturated
        self.assertFalse(policy.check("bob", self.T0 + 5).allowed)
        self.assertEqual(policy.check("bob", self.T0 + 5).reason,
                         RL_SUBJECT_WINDOW)

    def test_reset_on_success_false_preserves_failure_state(self):
        policy = self.make_policy(max_attempts=2, window_seconds=600,
                                  lockout_seconds=0, reset_on_success=False)
        policy.record_failure("alice", self.T0)
        policy.record_failure("alice", self.T0 + 1)  # saturated
        policy.record_success("alice", self.T0 + 2)
        # The deployment opted out of reset-on-success: the window stays
        # saturated even after a successful login.
        decision = policy.check("alice", self.T0 + 3)
        self.assertFalse(decision.allowed)
        self.assertEqual(decision.reason, RL_SUBJECT_WINDOW)

    def test_reset_on_success_true_clears_saturated_window(self):
        policy = self.make_policy(max_attempts=2, window_seconds=600,
                                  lockout_seconds=0, reset_on_success=True)
        policy.record_failure("alice", self.T0)
        policy.record_failure("alice", self.T0 + 1)  # saturated
        policy.record_success("alice", self.T0 + 2)
        self.assertTrue(policy.check("alice", self.T0 + 3).allowed)

    def test_subjects_are_independent(self):
        policy = self.make_policy(max_attempts=1, window_seconds=60,
                                  lockout_seconds=0)
        policy.record_failure("alice", self.T0)
        self.assertFalse(policy.check("alice", self.T0 + 1).allowed)
        self.assertTrue(policy.check("bob", self.T0 + 1).allowed)

    def test_global_window_denies_every_subject(self):
        policy = self.make_policy(
            max_attempts=100,        # subject window effectively unreachable
            window_seconds=60,
            global_max_attempts=3,
            global_window_seconds=120,
            lockout_seconds=0,
        )
        policy.record_failure("a", self.T0)
        policy.record_failure("b", self.T0 + 10)
        self.assertTrue(policy.check("c", self.T0 + 20).allowed)
        policy.record_failure("c", self.T0 + 20)  # global = 3
        decision = policy.check("d", self.T0 + 30)
        self.assertFalse(decision.allowed)
        self.assertEqual(decision.reason, RL_GLOBAL_WINDOW)
        # Even "a" (1 own failure) is denied by the global window.
        self.assertFalse(policy.check("a", self.T0 + 30).allowed)
        # At T0+120 the T0 failure ages out (strict) → global = 2 → allow.
        self.assertTrue(policy.check("d", self.T0 + 120).allowed)

    def test_global_window_is_not_cleared_by_success(self):
        policy = self.make_policy(
            max_attempts=100, window_seconds=60,
            global_max_attempts=2, global_window_seconds=120,
            lockout_seconds=0,
        )
        policy.record_failure("a", self.T0)
        policy.record_failure("b", self.T0 + 10)
        policy.record_success("a", self.T0 + 11)
        policy.record_success("b", self.T0 + 11)
        self.assertFalse(policy.check("a", self.T0 + 12).allowed)
        self.assertEqual(
            policy.check("a", self.T0 + 12).reason, RL_GLOBAL_WINDOW
        )

    def test_success_hint_from_lock_cleared_by_success(self):
        policy = self.make_policy(max_attempts=1, window_seconds=60,
                                  lockout_seconds=300)
        policy.record_failure("alice", self.T0)
        self.assertFalse(policy.check("alice", self.T0 + 1).allowed)
        policy.record_success("alice", self.T0 + 2)
        self.assertTrue(policy.check("alice", self.T0 + 3).allowed)

    def test_precedence_lock_then_window_then_global(self):
        policy = self.make_policy(
            max_attempts=2, window_seconds=60,
            global_max_attempts=1, global_window_seconds=120,
            lockout_seconds=300,
        )
        # Global saturated first, then the subject locks; check() must
        # report the LOCK (precedence), not the global window.
        policy.record_failure("a", self.T0)      # global = 1 (saturated)
        policy.record_failure("bob", self.T0 + 1)  # bob: 1 failure
        policy.record_failure("bob", self.T0 + 2)  # bob: 2 → lock
        decision = policy.check("bob", self.T0 + 3)
        self.assertFalse(decision.allowed)
        self.assertEqual(decision.reason, RL_SUBJECT_LOCKED)

    def test_hostile_subjects_are_bounded_and_isolated(self):
        policy = self.make_policy(max_attempts=1, window_seconds=60,
                                  lockout_seconds=0)
        # A 10,000-char subject collapses into the bounded bucket.
        policy.record_failure("x" * 10000, self.T0)
        self.assertFalse(policy.check("x" * 10000, self.T0 + 1).allowed)
        # Whitespace normalization: " alice " and "alice" share a bucket.
        policy.record_success(" alice ", self.T0 + 2)
        self.assertTrue(policy.check("alice", self.T0 + 2).allowed)
        # Non-string subjects share one bucket (never a crash).
        policy.record_failure(None, self.T0 + 3)
        self.assertFalse(policy.check(7, self.T0 + 4).allowed)
        self.assertTrue(policy.check(None, self.T0 + 4 + 61).allowed)

    def test_decision_dataclass_shape(self):
        policy = self.make_policy()
        decision = policy.check("alice", self.T0)
        self.assertIsInstance(decision, RateLimitDecision)
        self.assertEqual(
            decision.to_dict(),
            {"allowed": True, "reason": None, "retry_after_seconds": None},
        )

    def test_time_contract_is_enforced(self):
        policy = self.make_policy()
        for bad in (None, "1000", True, float("nan"), float("inf"),
                    object()):
            with self.subTest(bad=bad):
                with self.assertRaises(GatewayPolicyError):
                    policy.check("alice", bad)
                with self.assertRaises(GatewayPolicyError):
                    policy.record_failure("alice", bad)
                with self.assertRaises(GatewayPolicyError):
                    policy.record_success("alice", bad)

    def test_datetime_is_accepted_for_policy_time(self):
        policy = self.make_policy(max_attempts=1, window_seconds=60,
                                  lockout_seconds=0)
        dt0 = datetime(2026, 12, 22, 12, 0, 0, tzinfo=timezone.utc)
        policy.record_failure("alice", dt0)
        self.assertFalse(policy.check("alice", dt0 + timedelta(seconds=1)).allowed)
        self.assertTrue(
            policy.check("alice", dt0 + timedelta(seconds=60)).allowed
        )

    def test_naive_datetime_is_refused(self):
        policy = self.make_policy()
        with self.assertRaises(GatewayPolicyError):
            policy.check("alice", datetime(2026, 12, 22, 12, 0, 0))

    def test_configuration_validation(self):
        for kwargs in (
            {"max_attempts": 0},
            {"max_attempts": 2.5},
            {"max_attempts": True},
            {"window_seconds": 0},
            {"window_seconds": -5},
            {"window_seconds": float("inf")},
            {"global_max_attempts": 0},
            {"global_window_seconds": 0},
            {"lockout_seconds": -1},
            {"lockout_seconds": float("nan")},
            {"reset_on_success": "yes"},
        ):
            with self.subTest(kwargs=kwargs):
                with self.assertRaises(GatewayPolicyError):
                    self.make_policy(**kwargs)

    def test_lockout_zero_is_valid(self):
        policy = self.make_policy(lockout_seconds=0)
        self.assertEqual(policy._lockout, 0.0)

    def test_max_key_length_constant_is_bounded(self):
        self.assertLessEqual(MAX_RATE_LIMIT_KEY_LENGTH, 256)


class GatewayBoundaryTests(VerifierFixture):
    """The hard boundary: no credentials, no id generation, no clocks."""

    def test_no_credential_material_in_core_source(self):
        # Acceptance criterion 2, grep-proven: the gateway core source
        # contains no password hashing, no credential storage, no token
        # generation — no hashlib/os.urandom/secrets calls anywhere.
        import inspect
        source = inspect.getsource(gateway_module)
        for forbidden in (
            "hashlib", "pbkdf2", "bcrypt", "scrypt", "argonaut",
            "secrets.", "os.urandom", "urandom", "token_hex", "getrandbits",
            "random.", "encrypt", "decrypt",
        ):
            self.assertNotIn(
                forbidden, source,
                f"forbidden credential material {forbidden!r} in gateway core",
            )

    def test_core_module_imports_are_clock_free_and_secret_free(self):
        # The module must not even import clock or randomness machinery.
        import inspect
        source = inspect.getsource(gateway_module)
        for forbidden in ("import time", "import secrets", "import random",
                          "import uuid", "datetime.now", "import os",
                          "import socket", "import requests", "urllib"):
            self.assertNotIn(forbidden, source)

    def test_session_id_is_caller_supplied_verbatim(self):
        # The core never generates ids: the store record carries the
        # caller-supplied opaque reference verbatim.
        service, _ = self.make_login()
        marker = "caller-supplied-opaque-id-42"
        outcome = self.attempt(service, session_id=marker)
        self.assertEqual(outcome.session_id, marker)
        self.assertEqual(self.store.get(marker).session_id, marker)

    def test_generated_shaped_ids_are_never_invented(self):
        # A caller-supplied id of any shape is used verbatim; the core
        # neither reformats, hashes nor pads it.
        for marker in ("short", "x" * 300, "ref with spaces", "réf-éè"):
            service, _ = self.make_login()
            outcome = self.attempt(service, session_id=marker, ttl=60)
            self.assertEqual(outcome.session_id, marker)

    def test_authenticate_consumes_the_store_contract_only(self):
        # authenticate() must work against ANY object implementing the
        # store contract (injection — the wiring may substitute a store).
        class ContractStore:
            def validate(self, session_id, *, now=None):
                if session_id != "contract-ref":
                    raise SessionInvalidError("revoked", detail="x")
                return type("R", (), {"subject": "contract-user"})()

        decision = authenticate(
            Headers(Authorization="Bearer contract-ref"),
            ContractStore(), now=self.t1,
        )
        self.assertTrue(decision.allowed)
        self.assertEqual(decision.subject, "contract-user")
        bad = authenticate(
            Headers(Authorization="Bearer other"), ContractStore(),
            now=self.t1,
        )
        self.assertFalse(bad.allowed)
        self.assertEqual(bad.reason, DENY_REVOKED)

    def test_no_clock_default_is_ever_used_in_login(self):
        # The store's create() must always receive now= explicitly —
        # proven by a recording proxy store: if the core ever relied on
        # the store's clock default, the proxy would see now=None.
        seen = {}

        class RecordingStore:
            def create(self, subject, session_id, ttl, device_label=None,
                       *, now="sentinel-never-passed"):
                seen["now"] = now
                return (
                    type("R", (), {"subject": subject, "session_id": session_id})(),
                    True,
                )

        service = LoginService(
            lambda s, c: True, RecordingStore(), RateLimitPolicy()
        )
        service.login("alice", "pw", "ref-x", 3600, now=self.t0)
        self.assertEqual(seen["now"], self.t0)


class PublicSurfaceTests(unittest.TestCase):
    def test_gateway_exports_resolve(self):
        for name in gateway_module.__all__:
            self.assertTrue(
                hasattr(gateway_module, name),
                f"identity.gateway.__all__ advertises missing name {name!r}",
            )

    def test_decision_types_are_frozen_dataclasses(self):
        for cls in (AuthDecision, RouteDecision, LoginOutcome,
                    RateLimitDecision):
            instance = cls.__new__(cls)
            with self.assertRaises(Exception):
                setattr(instance, "allowed", "x")  # frozen → FrozenInstanceError

    def test_crosscheck_verifier_boundary_is_documented(self):
        # The verifier boundary must be documented in the module docstring
        # (the ADR-0006 boundary, enforced in prose as well as code).
        self.assertIn("verifier", gateway_module.__doc__.lower())
        self.assertIn("no password hashing", gateway_module.__doc__.lower())
        self.assertIn("no clocks", gateway_module.__doc__.lower())


if __name__ == "__main__":
    unittest.main()
