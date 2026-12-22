"""Fail-closed authentication gateway core for Olympus Mons (SPR2-A3-02).

ARCHITECTURE §6 (account security): *"Login rate limiting and audit
events"*, *"Session/device inventory and revocation"*; §14: *"Rate limits
for authentication and user requests"*, *"Secrets kept outside version
control and protected backups"*.  This module is the pure gateway CORE the
future control-plane wiring (A0-delegated follow-up task) mounts as the
API's authentication gate: a public-route allowlist, Bearer-of-opaque-id
session authentication over the SPR2-A3-01 ``SessionStore``, a login
service over an injected credential-verifier, and a pure sliding-window
login rate-limit policy.  See ``identity/README.md`` (gateway section) for
the published contract and ``docs/adr/ADR-0006`` (PROPOSAL) for the
architecture decision.

**The hard boundary (brief SPR2-A3-02, hard constraint):** this module
holds **no password hashing, no credential storage, no token/session-id
generation and no secret material**.  The credential-verifier is an
injected interface — ``verify(subject, credential) -> bool``; its real
implementation is deployment-side (R2, Pi-gated secret handling per
ARCHITECTURE §14/§15).  The opaque session id and the TTL are
**caller-supplied** at login (the deployment generates ids securely —
README §8.1); this core never generates, hashes or derives either.

**No clocks in core.**  Every entry point takes its instant as a required
keyword-only ``now`` argument — a timezone-aware :class:`datetime` for the
store-facing paths, additionally a real number for the rate-limit policy
(its windows are arithmetic on caller-supplied instants).  The core never
reads a clock and never relies on a store clock default: ``validate`` and
``create`` are always called with ``now=`` explicitly.

**Fail closed.**  ``authenticate`` and the route gate deny by default:
missing/malformed/unknown-scheme credentials, unknown/expired/revoked
sessions, store faults and unrecognized route classes all deny, and every
deny carries a machine-readable reason.  Public routes are served only
from the explicit allowlist (defaults: ``/openapi.json`` and
``/api/v1/health``); an empty allowlist denies everything.  Deny decisions
carry **no attacker-controlled material** — the presented bearer value is
never echoed into decisions, outcomes, audit records or their reprs.

**Purity.**  Like the authorization core (``identity.authorize``), the
gateway performs no I/O beyond the injected ``SessionStore`` contract, no
network, no filesystem and no OS calls; identical inputs produce identical
decisions.  ``RateLimitPolicy`` is an in-memory policy object whose state
changes only through its own record methods with caller-supplied instants
(single-wiring-owner serialization is the wiring's concern, as for any
in-memory state).
"""

from __future__ import annotations

import bisect
import math
from dataclasses import dataclass
from datetime import datetime
from typing import Dict, List, Optional, Tuple

from .sessions import (
    SessionExistsError,
    SessionInvalidError,
    SessionUnknownError,
    SessionValidationError,
)

__all__ = [
    # configuration / vocabulary constants
    "DEFAULT_PUBLIC_ROUTES",
    "ROUTE_PUBLIC",
    "ROUTE_PROTECTED",
    "DENY_MISSING_AUTHORIZATION",
    "DENY_MALFORMED_AUTHORIZATION",
    "DENY_UNKNOWN_SCHEME",
    "DENY_UNKNOWN_SESSION",
    "DENY_EXPIRED",
    "DENY_REVOKED",
    "DENY_STORE_ERROR",
    "LOGIN_RATE_LIMITED",
    "LOGIN_INVALID_CREDENTIALS",
    "LOGIN_VERIFIER_ERROR",
    "LOGIN_SESSION_CREATE_FAILED",
    "LOGIN_STORE_ERROR",
    "RL_SUBJECT_LOCKED",
    "RL_SUBJECT_WINDOW",
    "RL_GLOBAL_WINDOW",
    "AUDIT_LOGIN_SUCCEEDED",
    "AUDIT_LOGIN_FAILED",
    "AUDIT_LOGIN_RATE_LIMITED",
    "MAX_RATE_LIMIT_KEY_LENGTH",
    # documented policy defaults (policy, NOT a guarantee — README)
    "DEFAULT_MAX_ATTEMPTS",
    "DEFAULT_WINDOW_SECONDS",
    "DEFAULT_GLOBAL_MAX_ATTEMPTS",
    "DEFAULT_GLOBAL_WINDOW_SECONDS",
    "DEFAULT_LOCKOUT_SECONDS",
    # errors
    "GatewayError",
    "GatewayPolicyError",
    # route policy
    "GatewayPolicy",
    "RouteDecision",
    "evaluate_route",
    # authentication
    "AuthDecision",
    "authenticate",
    # login
    "LoginService",
    "LoginOutcome",
    # rate limiting
    "RateLimitPolicy",
    "RateLimitDecision",
]


# ---------------------------------------------------------------------------
# Vocabulary (machine-readable constants — never magic strings at call sites)
# ---------------------------------------------------------------------------

#: Default public-route allowlist (brief SPR2-A3-02; ADR-0006 proposal §5):
#: the machine-readable OpenAPI schema and the health probe.  Everything
#: else requires a valid session — deny by default.
DEFAULT_PUBLIC_ROUTES: Tuple[str, ...] = ("/openapi.json", "/api/v1/health")

#: Route classes returned by :class:`GatewayPolicy` / :func:`evaluate_route`.
ROUTE_PUBLIC = "public"
ROUTE_PROTECTED = "protected"

#: ``authenticate`` deny reasons (README gateway section; ADR-0006 §4).
DENY_MISSING_AUTHORIZATION = "missing_authorization"
DENY_MALFORMED_AUTHORIZATION = "malformed_authorization"
DENY_UNKNOWN_SCHEME = "unknown_scheme"
DENY_UNKNOWN_SESSION = "unknown_session"
DENY_EXPIRED = "expired"
DENY_REVOKED = "revoked"
#: Defensive fail-closed reason for unexpected store faults (never expected
#: from a healthy store; the decision denies rather than raising).
DENY_STORE_ERROR = "store_error"

#: ``LoginService`` deny reasons (README gateway section; ADR-0006 §6).
LOGIN_RATE_LIMITED = "rate_limited"
LOGIN_INVALID_CREDENTIALS = "invalid_credentials"
LOGIN_VERIFIER_ERROR = "verifier_error"
LOGIN_SESSION_CREATE_FAILED = "session_create_failed"
LOGIN_STORE_ERROR = "store_error"

#: ``RateLimitPolicy`` deny reasons (README gateway section; ADR-0006 §7).
RL_SUBJECT_LOCKED = "subject_locked"
RL_SUBJECT_WINDOW = "subject_window"
RL_GLOBAL_WINDOW = "global_window"

#: Audit event names carried on :class:`LoginOutcome.audit` (the wiring
#: persists them — ARCHITECTURE §6 "login rate limiting and audit events").
AUDIT_LOGIN_SUCCEEDED = "login_succeeded"
AUDIT_LOGIN_FAILED = "login_failed"
AUDIT_LOGIN_RATE_LIMITED = "login_rate_limited"

#: Rate-limit bucket keys are bounded so hostile giant subjects cannot
#: bloat the policy's memory; longer subjects share a bucket (fail closed).
MAX_RATE_LIMIT_KEY_LENGTH = 256

_INVALID_SUBJECT_KEY = "<invalid-subject>"


# ---------------------------------------------------------------------------
# Documented policy defaults (configuration, NOT a security guarantee)
# ---------------------------------------------------------------------------

#: Documented RateLimitPolicy defaults.  These are *policy* — a reviewed
#: starting point, not a guarantee and not a §6-mandated number; the
#: deployment (R2 wiring) MUST review and configure them deliberately
#: (identity/README.md gateway section; ADR-0006 §7).
DEFAULT_MAX_ATTEMPTS = 5
DEFAULT_WINDOW_SECONDS = 300.0
DEFAULT_GLOBAL_MAX_ATTEMPTS = 100
DEFAULT_GLOBAL_WINDOW_SECONDS = 300.0
DEFAULT_LOCKOUT_SECONDS = 900.0


# ---------------------------------------------------------------------------
# Errors
# ---------------------------------------------------------------------------


class GatewayError(Exception):
    """Base class for gateway-core failures."""


class GatewayPolicyError(GatewayError):
    """A caller violated the gateway's construction/input contract.

    Raised only for **programmer errors** (invalid configuration, a
    required ``now`` that is not a timezone-aware datetime).  Hostile
    *request data* never raises: ``authenticate`` and the login flow
    return fail-closed decisions/outcomes instead.
    """


# ---------------------------------------------------------------------------
# Time helper (no clocks — validation only)
# ---------------------------------------------------------------------------


def _require_aware_now(now) -> datetime:
    """Validate the caller-supplied instant (aware datetime, required)."""
    if not isinstance(now, datetime) or now.tzinfo is None:
        raise GatewayPolicyError(
            "now must be a timezone-aware datetime (the gateway core has "
            "no clocks; caller supplies every instant)"
        )
    return now


# ---------------------------------------------------------------------------
# Route policy
# ---------------------------------------------------------------------------


class GatewayPolicy:
    """Public-route allowlist — deny by default for every other route.

    ``public_routes=None`` selects :data:`DEFAULT_PUBLIC_ROUTES`
    (``/openapi.json``, ``/api/v1/health``); an explicit iterable replaces
    it (an empty iterable is valid and denies every route — deliberately
    the most fail-closed configuration).  Matching is **exact and
    case-sensitive** (no normalization, no trailing-slash tolerance):
    normalization could silently widen the allowlist, so a route is public
    only if it is listed verbatim.  Configuration errors raise
    :class:`GatewayPolicyError` at construction — a typo must never become
    an accidental exemption.
    """

    def __init__(self, public_routes=None) -> None:
        if public_routes is None:
            public_routes = DEFAULT_PUBLIC_ROUTES
        try:
            entries = list(public_routes)
        except TypeError as exc:
            raise GatewayPolicyError(
                "public_routes must be an iterable of non-empty strings or None"
            ) from exc
        seen: List[str] = []
        for entry in entries:
            if not isinstance(entry, str) or not entry:
                raise GatewayPolicyError(
                    f"public route entries must be non-empty strings, "
                    f"got {entry!r}"
                )
            if entry not in seen:
                seen.append(entry)
        self._public_routes: Tuple[str, ...] = tuple(seen)

    @property
    def public_routes(self) -> Tuple[str, ...]:
        """The effective allowlist (verbatim, de-duplicated, in order)."""
        return self._public_routes

    def route_class(self, path) -> str:
        """``ROUTE_PUBLIC`` for allowlisted paths, else ``ROUTE_PROTECTED``.

        Total on hostile input: a non-string path (``None`` included) is
        **protected** — unknown shapes never match the allowlist.
        """
        if not isinstance(path, str):
            return ROUTE_PROTECTED
        return ROUTE_PUBLIC if path in self._public_routes else ROUTE_PROTECTED

    def is_public(self, path) -> bool:
        """Convenience predicate: is this route exempt from authentication?"""
        return self.route_class(path) == ROUTE_PUBLIC


@dataclass(frozen=True)
class RouteDecision:
    """Result of the composed route gate (:func:`evaluate_route`).

    ``auth`` is ``None`` for public routes (authentication deliberately
    not evaluated — the allowlist is the only exemption) and the
    :class:`AuthDecision` for protected routes.
    """

    route_class: str
    auth: Optional["AuthDecision"]

    def to_dict(self) -> dict:
        return {
            "route_class": self.route_class,
            "auth": self.auth.to_dict() if self.auth is not None else None,
        }


def evaluate_route(policy, path, request_headers, session_store, *, now):
    """Composed deny-by-default route gate (wiring convenience).

    ``public`` routes return ``(public, None)``; everything else —
    including unknown/unrecognized route classes — returns
    ``(protected, authenticate(...))``.  Pure composition of
    :meth:`GatewayPolicy.route_class` and :func:`authenticate`; the
    normative primitives remain those two.
    """
    if not isinstance(policy, GatewayPolicy):
        raise GatewayPolicyError(
            "evaluate_route requires a GatewayPolicy instance"
        )
    _require_aware_now(now)
    route = policy.route_class(path)
    if route == ROUTE_PUBLIC:
        return RouteDecision(route_class=ROUTE_PUBLIC, auth=None)
    return RouteDecision(
        route_class=ROUTE_PROTECTED,
        auth=authenticate(request_headers, session_store, now=now),
    )


# ---------------------------------------------------------------------------
# Authentication
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class AuthDecision:
    """One authentication decision — allow, or deny with a reason.

    Allow: ``allowed=True``, ``reason=None``, and ``subject``/``session_id``
    /``session`` from the validated store record (``session_id`` is the
    **opaque reference** — never secret material; README §8.1).

    Deny: ``allowed=False`` with a machine-readable ``reason`` (the
    ``DENY_*`` constants) and ``subject``/``session_id``/``session`` all
    ``None`` — deny decisions carry **no attacker-controlled material**;
    the presented bearer value is never echoed.
    """

    allowed: bool
    reason: Optional[str]
    subject: Optional[str]
    session_id: Optional[str]
    session: Optional[object]

    def to_dict(self) -> dict:
        return {
            "allowed": self.allowed,
            "reason": self.reason,
            "subject": self.subject,
            "session_id": self.session_id,
        }


def _deny(reason: str) -> AuthDecision:
    return AuthDecision(
        allowed=False, reason=reason, subject=None, session_id=None,
        session=None,
    )


def _extract_authorization_value(request_headers) -> Optional[str]:
    """Extract the Authorization header value (case-insensitive).

    Returns the header value as a string, or ``None`` when no usable
    Authorization header is present (missing headers container, non-mapping
    container, missing header, non-string value).  Header *names* are
    case-insensitive per HTTP; header *values* are used verbatim.
    """
    if request_headers is None:
        return None
    items = getattr(request_headers, "items", None)
    if not callable(items):
        return None
    try:
        pairs = list(items())
    except Exception:
        return None
    for name, value in pairs:
        if isinstance(name, str) and name.lower() == "authorization":
            if isinstance(value, str):
                return value
            return None  # non-string value: unusable, fail closed
    return None


def _parse_bearer(value: str) -> Tuple[Optional[str], Optional[str]]:
    """Parse an Authorization value into ``(token, error_reason)`` form.

    Returns ``(None, reason)`` for any non-``Bearer <single-token>``
    presentation and ``(token, None)`` for a well-formed one.
    RFC 7235: the auth-scheme is case-insensitive; RFC 6750: Bearer
    credentials are a single token — extra segments are malformed.
    Surrounding OWS is tolerated (collapsed by whitespace splitting);
    inner structure must be exactly ``scheme token``.
    """
    parts = value.split()
    if not parts:
        return None, DENY_MISSING_AUTHORIZATION
    scheme = parts[0].lower()
    if len(parts) == 1:
        # Scheme only (e.g. "Bearer" with no credentials).
        return None, (
            DENY_MALFORMED_AUTHORIZATION
            if scheme == "bearer"
            else DENY_UNKNOWN_SCHEME
        )
    if len(parts) > 2:
        return None, DENY_MALFORMED_AUTHORIZATION
    if scheme != "bearer":
        return None, DENY_UNKNOWN_SCHEME
    return parts[1], None


def _store_exception_reason(exc: Exception) -> str:
    """Map a store exception to a machine-readable deny reason."""
    if isinstance(exc, SessionUnknownError):
        return DENY_UNKNOWN_SESSION
    if isinstance(exc, SessionInvalidError):
        if exc.reason == "expired":
            return DENY_EXPIRED
        if exc.reason == "revoked":
            return DENY_REVOKED
        return DENY_STORE_ERROR  # unexpected invalidity reason: fail closed
    if isinstance(exc, SessionValidationError):
        # The presented reference can never be a valid opaque id (shape or
        # length); the presentation is malformed, not merely unknown.
        return DENY_MALFORMED_AUTHORIZATION
    return DENY_STORE_ERROR


def authenticate(request_headers, session_store, *, now) -> AuthDecision:
    """Validate a Bearer-of-opaque-id request against the SessionStore.

    Contract (README gateway section; ADR-0006 §4):

    1. Extract the ``Authorization`` header (case-insensitive name).
    2. Parse ``Bearer <opaque session id>`` — scheme case-insensitive,
       exactly one credential segment.
    3. ``session_store.validate(session_id, now=now)`` — the store is the
       single authentication authority (never re-implemented here); ``now``
       is always passed explicitly (no clock default is ever relied on).

    Total on hostile request data: every failure denies with a
    machine-readable reason and never raises.  ``now`` must be a
    timezone-aware datetime (:class:`GatewayPolicyError` otherwise — a
    caller contract violation, not request data).
    """
    _require_aware_now(now)
    if session_store is None:
        return _deny(DENY_STORE_ERROR)
    value = _extract_authorization_value(request_headers)
    if value is None:
        return _deny(DENY_MISSING_AUTHORIZATION)
    session_id, parse_reason = _parse_bearer(value)
    if session_id is None:
        return _deny(parse_reason)
    try:
        record = session_store.validate(session_id, now=now)
    except Exception as exc:  # fail closed, never raise on request data
        return _deny(_store_exception_reason(exc))
    subject = getattr(record, "subject", None)
    if not isinstance(subject, str) or not subject:
        # Defensive: a store record without a usable subject authenticates
        # nothing (fail closed).
        return _deny(DENY_STORE_ERROR)
    return AuthDecision(
        allowed=True,
        reason=None,
        subject=subject,
        session_id=session_id,
        session=record,
    )


# ---------------------------------------------------------------------------
# Rate limiting (pure sliding-window policy; caller supplies every instant)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class RateLimitDecision:
    """One rate-limit evaluation — allow, or deny with a reason and hint."""

    allowed: bool
    reason: Optional[str]
    retry_after_seconds: Optional[float]

    def to_dict(self) -> dict:
        return {
            "allowed": self.allowed,
            "reason": self.reason,
            "retry_after_seconds": self.retry_after_seconds,
        }


def _rate_key(subject) -> str:
    """Normalize a rate-limit bucket key (bounded, deterministic)."""
    if isinstance(subject, str):
        return subject.strip()[:MAX_RATE_LIMIT_KEY_LENGTH]
    return _INVALID_SUBJECT_KEY


def _require_policy_time(now) -> float:
    """Policy time = aware datetime or real number → float seconds."""
    if isinstance(now, bool):
        raise GatewayPolicyError("now must be an aware datetime or a number")
    if isinstance(now, datetime):
        if now.tzinfo is None:
            raise GatewayPolicyError("now must be a timezone-aware datetime")
        return now.timestamp()
    if isinstance(now, (int, float)) and math.isfinite(now):
        return float(now)
    raise GatewayPolicyError("now must be an aware datetime or a number")


def _positive_number(value, name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise GatewayPolicyError(f"{name} must be a positive number")
    if not math.isfinite(value) or value <= 0:
        raise GatewayPolicyError(f"{name} must be finite and > 0")
    return float(value)


def _attempt_count(value, name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise GatewayPolicyError(f"{name} must be an integer >= 1")
    return int(value)


class RateLimitPolicy:
    """Sliding-window login rate limiting — pure, caller-supplied time.

    ARCHITECTURE §6 requires login rate limiting; §14 requires
    authentication rate limits.  This is a **pure policy object**: no I/O,
    no clocks — every check/record takes ``now`` (aware datetime or number)
    and all window arithmetic happens on caller-supplied instants.
    Deterministic given the call sequence.

    Semantics (pinned by tests; README gateway section):

    * **Per-subject sliding window** — a subject with ``max_attempts`` or
      more recorded failures inside ``window_seconds`` is denied
      (``subject_window``) until enough failures age out.  An event at
      exactly ``now - window_seconds`` is already expired (strict
      boundary, fail closed).
    * **Lockout** — recording the failure that reaches ``max_attempts``
      in-window locks the subject until ``lockout_seconds`` after that
      failure (``subject_locked``; interval is ``[start, end)`` — at the
      exact end the lock is released).  Attempts denied by the limiter
      never reach the verifier and are NOT recorded (they consume no
      budget); later failures inside an active lock do not extend it.
      ``lockout_seconds=0`` disables lockout (window-only policy).
    * **Global window** — every recorded failure (any subject) also fills
      a platform-wide window; ``global_max_attempts`` failures inside
      ``global_window_seconds`` deny every login (``global_window``) until
      enough age out.  Successes never clear the global window.
    * **Success** — ``record_success`` clears that subject's failure
      events and lock (``reset_on_success=True`` by default); other
      subjects and the global window are untouched.
    * **Memory bounds** — events and expired locks are pruned on every
      call and bucket keys are bounded
      (:data:`MAX_RATE_LIMIT_KEY_LENGTH`); counters are per-process (a
      restart clears them — the deployment may add persistent counters
      later; ADR-0006 §7 open question).
    """

    def __init__(
        self,
        *,
        max_attempts: int = DEFAULT_MAX_ATTEMPTS,
        window_seconds: float = DEFAULT_WINDOW_SECONDS,
        global_max_attempts: int = DEFAULT_GLOBAL_MAX_ATTEMPTS,
        global_window_seconds: float = DEFAULT_GLOBAL_WINDOW_SECONDS,
        lockout_seconds: float = DEFAULT_LOCKOUT_SECONDS,
        reset_on_success: bool = True,
    ) -> None:
        self._max_attempts = _attempt_count(max_attempts, "max_attempts")
        self._window = _positive_number(window_seconds, "window_seconds")
        self._global_max = _attempt_count(
            global_max_attempts, "global_max_attempts"
        )
        self._global_window = _positive_number(
            global_window_seconds, "global_window_seconds"
        )
        if isinstance(lockout_seconds, bool) or not isinstance(
            lockout_seconds, (int, float)
        ):
            raise GatewayPolicyError("lockout_seconds must be a number")
        if not math.isfinite(lockout_seconds) or lockout_seconds < 0:
            raise GatewayPolicyError(
                "lockout_seconds must be finite and >= 0 (0 disables lockout)"
            )
        self._lockout = float(lockout_seconds)
        if not isinstance(reset_on_success, bool):
            raise GatewayPolicyError("reset_on_success must be a bool")
        self._reset_on_success = reset_on_success
        # State: bounded, in-memory, changed only by the record methods.
        self._failures: Dict[str, List[float]] = {}
        self._locks: Dict[str, float] = {}
        self._global_failures: List[float] = []

    # ------------------------------------------------------------ reads

    def check(self, subject, now) -> RateLimitDecision:
        """Pure read: is a login for ``subject`` permitted at ``now``?

        Never mutates counters (beyond pruning expired events and locks).
        Deny precedence: subject lock → subject window → global window.
        """
        when = _require_policy_time(now)
        key = _rate_key(subject)
        self._prune(key, when)
        locked_until = self._locks.get(key)
        if locked_until is not None and when < locked_until:
            return RateLimitDecision(
                allowed=False,
                reason=RL_SUBJECT_LOCKED,
                retry_after_seconds=locked_until - when,
            )
        events = self._failures.get(key, ())
        if len(events) >= self._max_attempts:
            k = len(events) - self._max_attempts + 1
            oldest_relevant = events[k - 1]
            return RateLimitDecision(
                allowed=False,
                reason=RL_SUBJECT_WINDOW,
                retry_after_seconds=max(
                    oldest_relevant + self._window - when, 0.0
                ),
            )
        if len(self._global_failures) >= self._global_max:
            k = len(self._global_failures) - self._global_max + 1
            oldest_relevant = self._global_failures[k - 1]
            return RateLimitDecision(
                allowed=False,
                reason=RL_GLOBAL_WINDOW,
                retry_after_seconds=max(
                    oldest_relevant + self._global_window - when, 0.0
                ),
            )
        return RateLimitDecision(
            allowed=True, reason=None, retry_after_seconds=None
        )

    # ------------------------------------------------------------ writes

    def record_failure(self, subject, now) -> RateLimitDecision:
        """Record one credential-stage login failure at ``now``.

        Fills the subject and global windows; when the subject window
        reaches ``max_attempts`` a lockout starts (once per saturation —
        the lock end is fixed, later failures inside an active lock do not
        extend it).  Returns the resulting decision for the caller.
        """
        when = _require_policy_time(now)
        key = _rate_key(subject)
        self._prune(key, when)
        bisect.insort(self._global_failures, when)
        events = self._failures.setdefault(key, [])
        bisect.insort(events, when)
        if (
            len(events) >= self._max_attempts
            and self._lockout > 0.0
            and key not in self._locks
        ):
            self._locks[key] = when + self._lockout
        return self.check(subject, now)

    def record_success(self, subject, now) -> None:
        """Clear the subject's failure window and lock (default policy).

        Honors ``reset_on_success``: with the flag set to ``False`` the
        subject's failure state is deliberately preserved (a deployment
        that counts cumulative failures regardless of eventual success).
        The global window is in either case untouched (it is a
        platform-wide pressure gauge, not per-account state).
        """
        when = _require_policy_time(now)
        if not self._reset_on_success:
            self._prune_global(when)
            return
        key = _rate_key(subject)
        self._failures.pop(key, None)
        self._locks.pop(key, None)
        self._prune_global(when)

    # ------------------------------------------------------------ pruning

    def _prune(self, key: str, when: float) -> None:
        """Age out expired events and expired locks for one key."""
        self._prune_global(when)
        events = self._failures.get(key)
        if events is not None:
            keep = [t for t in events if t > when - self._window]
            if keep:
                self._failures[key] = keep
            else:
                self._failures.pop(key, None)
        locked_until = self._locks.get(key)
        if locked_until is not None and when >= locked_until:
            # Lock interval is [start, end): at the exact end it is over.
            # Without this prune a stale entry would block every future
            # lockout for the key.
            del self._locks[key]

    def _prune_global(self, when: float) -> None:
        if not self._global_failures:
            return
        self._global_failures = [
            t for t in self._global_failures if t > when - self._global_window
        ]


# ---------------------------------------------------------------------------
# Login service
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class LoginOutcome:
    """One login attempt's result — allow, or deny with a reason.

    Allow: ``allowed=True``, ``reason=None``, the created session's
    ``session_id``/``session``/``subject``, and an ``audit`` record
    (``login_succeeded``).

    Deny: machine-readable ``reason`` (the ``LOGIN_*`` constants),
    ``retry_after_seconds`` when the limiter caused the deny, and a
    structured, non-secret ``audit`` record the wiring persists
    (ARCHITECTURE §6 "login rate limiting and audit events").  The
    credential is **never** stored on the outcome, in ``audit`` or in any
    derived representation (test-pinned).
    """

    allowed: bool
    reason: Optional[str]
    subject: Optional[str]
    session_id: Optional[str]
    session: Optional[object]
    retry_after_seconds: Optional[float]
    audit: dict

    def to_dict(self) -> dict:
        return {
            "allowed": self.allowed,
            "reason": self.reason,
            "subject": self.subject,
            "session_id": self.session_id,
            "retry_after_seconds": self.retry_after_seconds,
            "audit": dict(self.audit),
        }


def _audit_now(now) -> str:
    """Best-effort audit timestamp from the caller-supplied instant."""
    return now.isoformat() if isinstance(now, datetime) else str(now)


def _audit_subject(subject) -> str:
    """Bounded, secret-free subject attribution for audit records."""
    if isinstance(subject, str):
        return subject.strip()[:MAX_RATE_LIMIT_KEY_LENGTH]
    return _INVALID_SUBJECT_KEY


class LoginService:
    """Login orchestration over the injected verifier + SessionStore.

    Dependencies are injected — the core owns none of them:

    * ``verifier`` — ``verify(subject, credential) -> bool``.  The
      credential boundary: **no password hashing, no credential storage,
      no token generation exists in this core**; the real verifier is
      deployment-side (R2, Pi-gated secret handling).  The verifier must
      return a real ``bool``; any other return value, or a raise, is a
      verifier-contract failure → fail-closed deny
      (``verifier_error``), counted as a login failure.
    * ``session_store`` — the SPR2-A3-01 :class:`~identity.sessions.SessionStore`.
    * ``rate_limit_policy`` — a :class:`RateLimitPolicy` instance.

    Flow per :meth:`login`: rate-limit check → subject shape → verifier →
    session creation with the **caller-supplied opaque id and TTL** (the
    core never generates ids and never sets TTL policy — README Q7).
    Failures at the credential stage are recorded in the limiter; attempts
    denied by the limiter itself are not (they never reach the verifier);
    session-store refusals (duplicate opaque id, invalid TTL) deny with
    ``session_create_failed`` without consuming rate-limit budget.
    """

    def __init__(self, verifier, session_store, rate_limit_policy) -> None:
        if not callable(verifier):
            raise GatewayPolicyError("verifier must be callable")
        if session_store is None:
            raise GatewayPolicyError("session_store is required")
        if not isinstance(rate_limit_policy, RateLimitPolicy):
            raise GatewayPolicyError(
                "rate_limit_policy must be a RateLimitPolicy instance"
            )
        self._verifier = verifier
        self._store = session_store
        self._limits = rate_limit_policy

    def login(
        self,
        subject,
        credential,
        session_id,
        ttl_seconds,
        *,
        now,
        device_label=None,
    ) -> LoginOutcome:
        """Attempt one login; create a session on success.

        ``session_id`` is the caller-supplied opaque reference (the
        deployment generates it securely — README §8.1) and ``ttl_seconds``
        the caller-supplied TTL; both are passed to the store verbatim.
        ``now`` must be a timezone-aware datetime.
        """
        _require_aware_now(now)
        # 1. Rate limiting gates everything (even garbage subjects hammer
        #    the limiter, keyed on the bounded normalized key).
        limit = self._limits.check(subject, now)
        if not limit.allowed:
            return self._denied_outcome(
                subject=subject,
                reason=LOGIN_RATE_LIMITED,
                now=now,
                audit_event=AUDIT_LOGIN_RATE_LIMITED,
                audit_detail=limit.reason,
                retry_after_seconds=limit.retry_after_seconds,
                record_failure=False,
            )
        # 2. Subject shape: must be a non-empty string before the verifier
        #    is ever consulted (credential-stage failure, budget consumed).
        if not isinstance(subject, str) or not subject.strip():
            return self._denied_outcome(
                subject=subject,
                reason=LOGIN_INVALID_CREDENTIALS,
                now=now,
                audit_event=AUDIT_LOGIN_FAILED,
                audit_detail="invalid_subject_shape",
                retry_after_seconds=None,
                record_failure=True,
            )
        # 3. Credential shape: the verifier interface is str -> bool.
        if not isinstance(credential, str):
            return self._denied_outcome(
                subject=subject,
                reason=LOGIN_INVALID_CREDENTIALS,
                now=now,
                audit_event=AUDIT_LOGIN_FAILED,
                audit_detail="invalid_credential_shape",
                retry_after_seconds=None,
                record_failure=True,
            )
        # 4. The injected verifier decides — the credential boundary.
        try:
            verified = self._verifier(subject, credential)
        except Exception:
            return self._denied_outcome(
                subject=subject,
                reason=LOGIN_VERIFIER_ERROR,
                now=now,
                audit_event=AUDIT_LOGIN_FAILED,
                audit_detail="verifier_raised",
                retry_after_seconds=None,
                record_failure=True,
            )
        if not isinstance(verified, bool):
            return self._denied_outcome(
                subject=subject,
                reason=LOGIN_VERIFIER_ERROR,
                now=now,
                audit_event=AUDIT_LOGIN_FAILED,
                audit_detail="verifier_contract_violation",
                retry_after_seconds=None,
                record_failure=True,
            )
        if not verified:
            return self._denied_outcome(
                subject=subject,
                reason=LOGIN_INVALID_CREDENTIALS,
                now=now,
                audit_event=AUDIT_LOGIN_FAILED,
                audit_detail="verifier_denied",
                retry_after_seconds=None,
                record_failure=True,
            )
        # 5. Session creation with the caller-supplied opaque id + TTL.
        try:
            record, _created = self._store.create(
                subject, session_id, ttl_seconds,
                device_label=device_label, now=now,
            )
        except (SessionExistsError, SessionValidationError) as exc:
            # Store-input refusals: a duplicate opaque id or an invalid
            # TTL is a caller-contract failure, not a brute-force signal —
            # deny without consuming rate-limit budget.
            return self._denied_outcome(
                subject=subject,
                reason=LOGIN_SESSION_CREATE_FAILED,
                now=now,
                audit_event=AUDIT_LOGIN_FAILED,
                audit_detail=type(exc).__name__,
                retry_after_seconds=None,
                record_failure=False,
            )
        except Exception as exc:  # unexpected store fault: deny, no budget
            return self._denied_outcome(
                subject=subject,
                reason=LOGIN_STORE_ERROR,
                now=now,
                audit_event=AUDIT_LOGIN_FAILED,
                audit_detail=type(exc).__name__,
                retry_after_seconds=None,
                record_failure=False,
            )
        # 6. Success: clear the subject's rate-limit state, return allow.
        self._limits.record_success(subject, now)
        return LoginOutcome(
            allowed=True,
            reason=None,
            subject=record.subject,
            session_id=record.session_id,
            session=record,
            retry_after_seconds=None,
            audit={
                "event": AUDIT_LOGIN_SUCCEEDED,
                "subject": _audit_subject(subject),
                "session_id": record.session_id,
                "at": _audit_now(now),
            },
        )

    # ------------------------------------------------------------ helpers

    def _denied_outcome(
        self,
        *,
        subject,
        reason: str,
        now,
        audit_event: str,
        audit_detail: Optional[str],
        retry_after_seconds: Optional[float],
        record_failure: bool,
    ) -> LoginOutcome:
        if record_failure:
            self._limits.record_failure(subject, now)
        audit = {
            "event": audit_event,
            "subject": _audit_subject(subject),
            "reason": reason,
            "at": _audit_now(now),
        }
        if audit_detail is not None:
            audit["detail"] = audit_detail
        return LoginOutcome(
            allowed=False,
            reason=reason,
            subject=None,
            session_id=None,
            session=None,
            retry_after_seconds=retry_after_seconds,
            audit=audit,
        )
