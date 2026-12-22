"""Emission wiring: integrated module outcomes → notification store (§12).

The P1 gap-analysis item: the 20-rule matrix and :class:`NotificationStore`
exist (SPR2-A7-03) but nothing converts real platform outcomes into emitted
notifications.  These emitters are the one documented, tested layer.

Design rules:

* **Duck-typed inputs, zero package imports.**  Emitters accept plain
  attribute shapes (the published dataclasses of storage/backup/media, or
  stand-in objects) — exactly the pattern ``media/throttling.py`` uses
  against this package's ``Decision``.  No import of storage/identity/
  backup/media exists in monitoring source (hygiene-pinned); the crosscheck
  test imports the live packages at TEST time to pin the expected shapes
  (drift fails the build).
* **Pure transformations + one store hand.**  Each emitter maps its input
  onto the published :data:`DEFAULT_ALERT_RULES` code/severity/source and
  the §12 sensitive-param policy, validates fail-closed (malformed inputs
  raise :class:`EmissionError` — a rule code is never guessed), and hands
  the resulting :class:`FiredAlert` to the injected store's ``emit``
  (dedup/coalescing is the store's job, not the emitter's).
* **No invented rules.**  Only codes published in ``DEFAULT_ALERT_RULES``
  can fire.  Templates: the rule's base template is kept; parameters beyond
  its placeholders are appended as `` name=value`` groups (still validated
  by the store's template/param checks) — code, severity and source always
  come from the published rule, never from the emitter.

Rule-code mapping (published in monitoring/README.md):

=========================== =====================================
Emitter input               Fired rule code(s)
=========================== =====================================
``emit_storage_thresholds`` storage_capacity_warning (level >=
                            warning), storage_capacity_critical
                            (level >= critical)
``emit_eject_outcome``      ejection_blocked (refused) /
                            ejection_completed (authorized)
``emit_migration_outcome``  migration_failed / migration_completed
``emit_admission_decision`` playback_admission_rejected /
                            playback_admission_warned (allow: none)
``emit_backup_refusal``     backup_job_failed
=========================== =====================================
"""

from __future__ import annotations

import string
from dataclasses import dataclass
from typing import Optional, Tuple

from .alerts import (
    DEFAULT_ALERT_RULES,
    FiredAlert,
    NotificationParam,
    NotificationRecord,
)

__all__ = [
    "BACKUP_REFUSAL_KINDS",
    "EmittedNotification",
    "EmissionError",
    "emit_admission_decision",
    "emit_backup_refusal",
    "emit_eject_outcome",
    "emit_migration_outcome",
    "emit_storage_thresholds",
]

#: The §7.4 level at/above which the capacity-warning rule fires.
_WARNING_LEVELS = ("warning", "critical", "protection", "emergency")
#: The §7.4 level at/above which the capacity-critical rule additionally fires.
_CRITICAL_LEVELS = ("critical", "protection", "emergency")
#: Valid storage §7.4 levels (storage/thresholds.py ``ThresholdLevel`` values).
_STORAGE_LEVELS = ("ok", "notice", "warning", "critical", "protection", "emergency")
#: Valid admission ``Decision`` outcomes (monitoring decision.AdmissionOutcome).
_ADMISSION_OUTCOMES = ("allow", "allow_with_warning", "temporarily_reject")

_RULES_BY_CODE = {rule.code: rule for rule in DEFAULT_ALERT_RULES}


class EmissionError(ValueError):
    """An emitter input is malformed; nothing is emitted (fail closed)."""


@dataclass(frozen=True)
class EmittedNotification:
    """The outcome of one emitter call against a store.

    ``record`` is the store's post-commit state (F-6 style); ``created`` is
    False when the store coalesced the alert into an existing active record.
    """

    code: str
    record: NotificationRecord
    created: bool

    def __post_init__(self) -> None:
        if not isinstance(self.code, str) or not self.code:
            raise EmissionError("EmittedNotification.code must be a non-empty string")
        if not isinstance(self.record, NotificationRecord):
            raise EmissionError(
                "EmittedNotification.record must be a NotificationRecord"
            )
        if not isinstance(self.created, bool):
            raise EmissionError("EmittedNotification.created must be a bool")


def _actor(actor) -> str:
    if not isinstance(actor, str) or not actor.strip():
        raise EmissionError(
            "actor is required for every emission (audit attribution)"
        )
    return actor


def _rule(code: str):
    """Look up a published rule; unknown codes are refused, never guessed."""
    rule = _RULES_BY_CODE.get(code)
    if rule is None:
        raise EmissionError(
            f"rule code {code!r} is not published in DEFAULT_ALERT_RULES; "
            "emitters never guess rule codes"
        )
    return rule


def _check_params(params: tuple) -> None:
    for param in params:
        if not isinstance(param, NotificationParam):
            raise EmissionError("emitter params must be NotificationParam items")


def _build_alert(code: str, params: Tuple[NotificationParam, ...], detail: str) -> FiredAlert:
    """Build the FiredAlert from a published rule + emitter params.

    The rule's code/severity/source/template base are taken verbatim from
    :data:`DEFAULT_ALERT_RULES`.  Every base-template placeholder must be
    covered by ``params``; parameters beyond the base placeholders are
    appended to the template as `` name=value`` groups (the store's
    template/param validation still applies to the composed template).
    """
    rule = _rule(code)
    _check_params(params)
    base_fields = {
        field_name
        for _, field_name, _, _ in string.Formatter().parse(rule.template)
        if field_name
    }
    supplied = {param.name for param in params}
    if len(supplied) != len(params):
        raise EmissionError(f"emitter params for {code!r} must have unique names")
    missing = base_fields - supplied
    if missing:
        raise EmissionError(
            f"emitter params for {code!r} do not cover the published template "
            f"placeholder(s): {sorted(missing)}"
        )
    extra_fields = sorted(supplied - base_fields)
    template = rule.template
    for name in extra_fields:
        template += f" {name}={{{name}}}"
    return FiredAlert(
        code=rule.code,
        severity=rule.severity,
        source=rule.source,
        template=template,
        params=params,
        dedup_window_seconds=rule.dedup_window_seconds,
        detail=detail or rule.description,
    )


def _dispatch(store, alert: FiredAlert, *, actor: str, now) -> EmittedNotification:
    """Hand the alert to the injected store (the one I/O-adjacent hand)."""
    if not hasattr(store, "emit") or not callable(store.emit):
        raise EmissionError(
            "store must expose a callable emit(alert, *, actor, now) — the "
            "NotificationStore contract"
        )
    try:
        record, created = store.emit(alert, actor=_actor(actor), now=now)
    except EmissionError:
        raise
    except ValueError as exc:  # store validation failures surface as-is
        raise
    except TypeError as exc:
        raise EmissionError(f"store rejected the emission call: {exc}") from exc
    if not isinstance(record, NotificationRecord) or not isinstance(created, bool):
        raise EmissionError(
            "store.emit must return (NotificationRecord, created) per its contract"
        )
    return EmittedNotification(code=alert.code, record=record, created=created)


def _volume_key_string(volume_key) -> str:
    if not isinstance(volume_key, str) or not volume_key:
        raise EmissionError("volume_key must be a non-empty string")
    return volume_key


def _read_reason_codes(shape, field_name: str) -> Tuple[str, ...]:
    """Read machine-readable reason codes off a duck-typed reasons sequence."""
    reasons = getattr(shape, field_name, ()) or ()
    if not isinstance(reasons, (list, tuple)):
        raise EmissionError(f"{field_name} must be a sequence or absent")
    codes = []
    for reason in reasons:
        code = getattr(reason, "code", None)
        if not isinstance(code, str) or not code:
            raise EmissionError(
                f"each {field_name} entry must expose a non-empty 'code' "
                "attribute (the published Reason/EjectReason shape)"
            )
        codes.append(code)
    return tuple(codes)


# ---------------------------------------------------------------------------
# Storage threshold evaluation → storage_capacity_warning / _critical
# ---------------------------------------------------------------------------


def emit_storage_thresholds(
    store,
    *,
    volume_key: str,
    threshold_report,
    actor: str,
    now=None,
) -> Tuple[EmittedNotification, ...]:
    """Emit notifications for one volume's §7.4 threshold evaluation.

    ``threshold_report`` is the duck-typed storage ``ThresholdDecision``
    shape: attribute ``level`` (a §7.4 level or its string value); optional
    ``note``.  Levels at/above ``warning`` fire
    ``storage_capacity_warning``; at/above ``critical`` additionally fire
    ``storage_capacity_critical``.  ``ok``/``notice`` emit nothing — those
    levels carry no notify-admins behavior (storage §7.4).  The volume
    key is a stable registry identifier (non-sensitive); no path params
    exist because the ThresholdDecision shape carries none (nothing
    invented).
    """
    _volume_key_string(volume_key)
    if threshold_report is None or not hasattr(threshold_report, "level"):
        raise EmissionError(
            "threshold_report must expose a 'level' attribute (the storage "
            "ThresholdDecision shape)"
        )
    level = threshold_report.level
    level_value = getattr(level, "value", level)
    if level_value not in _STORAGE_LEVELS:
        raise EmissionError(
            f"threshold level {level_value!r} is not a §7.4 storage level"
        )
    note = getattr(threshold_report, "note", "")
    if note is not None and not isinstance(note, str):
        raise EmissionError("threshold_report.note must be a str or absent")
    params = (
        NotificationParam(name="volume", value=volume_key),
        NotificationParam(name="level", value=str(level_value)),
    )
    # The storage-published read-only note (thresholds.py: filesystem reports
    # read-only state) rides in the alert DETAIL — never in the rendered
    # message params (the templates address volume+level only).
    note_suffix = f"; {note}" if note else ""
    emitted: list = []
    if level_value in _WARNING_LEVELS:
        emitted.append(_dispatch(
            store,
            _build_alert("storage_capacity_warning", params,
                         "storage §7.4 threshold at warning or beyond"
                         + note_suffix),
            actor=actor, now=now,
        ))
    if level_value in _CRITICAL_LEVELS:
        emitted.append(_dispatch(
            store,
            _build_alert("storage_capacity_critical", params,
                         "storage §7.4 threshold at critical or beyond"
                         + note_suffix),
            actor=actor, now=now,
        ))
    return tuple(emitted)


# ---------------------------------------------------------------------------
# Eject decision / authorization → ejection_blocked / ejection_completed
# ---------------------------------------------------------------------------


def emit_eject_outcome(
    store,
    *,
    volume_key: str,
    decision_shape,
    actor: str,
    now=None,
) -> EmittedNotification:
    """Emit one notification for an eject decision or authorization.

    ``decision_shape`` is the duck-typed storage ``EjectDecision`` shape:
    attribute ``authorized`` (bool) plus optional ``reasons`` (each with a
    non-empty ``code`` attribute — the published ``EjectReason`` shape).
    An ``EjectAuthorization`` is accepted too: its ``decision`` attribute
    is unwrapped.  ``authorized=True`` fires ``ejection_completed`` (info);
    ``False`` fires ``ejection_blocked`` (warning) with the refusal reason
    codes as a plain machine-readable param (codes, never paths).
    """
    _volume_key_string(volume_key)
    if decision_shape is None or not hasattr(decision_shape, "authorized"):
        inner = getattr(decision_shape, "decision", None)
        if inner is not None and hasattr(inner, "authorized"):
            decision_shape = inner
        else:
            raise EmissionError(
                "decision_shape must expose an 'authorized' attribute "
                "(EjectDecision shape) or a 'decision' attribute "
                "(EjectAuthorization shape)"
            )
    authorized = getattr(decision_shape, "authorized")
    if not isinstance(authorized, bool):
        raise EmissionError("decision_shape.authorized must be a bool")
    if authorized:
        code, detail = "ejection_completed", "eject authorized (storage §7.8)"
    else:
        code, detail = "ejection_blocked", "eject refused (storage §7.8 decision)"
    # The published templates address the volume by key ('{volume}'); stable
    # registry keys are non-sensitive and render as-is for every audience.
    reason_codes = _read_reason_codes(decision_shape, "reasons")
    params = [NotificationParam(name="volume", value=volume_key)]
    if reason_codes:
        params.append(NotificationParam(name="reasons", value="; ".join(reason_codes)))
    return _dispatch(store, _build_alert(code, tuple(params), detail),
                     actor=actor, now=now)


# ---------------------------------------------------------------------------
# Migration outcome → migration_completed / migration_failed
# ---------------------------------------------------------------------------


def emit_migration_outcome(
    store,
    *,
    outcome: str,
    source_key: str,
    target_key: str,
    actor: str,
    now=None,
    detail: str = "",
) -> EmittedNotification:
    """Emit one notification for a completed/failed migration execution.

    ``outcome`` is ``"completed"`` or ``"failed"`` — the executor's result.
    Storage ships preflight + plan approval only (the copy/verify engine is
    Pi-gated per the gap analysis), so this shape is a plain contract, not a
    live dataclass: the future executor reports these two strings plus the
    stable volume keys.  Keys are stable registry identifiers (non-sensitive
    — the same style the registry's own audit events carry); private paths
    are never accepted here, so nothing sensitive can leak.  ``detail`` is
    an optional human note (flagged sensitive: execution messages can embed
    paths).
    """
    if outcome not in ("completed", "failed"):
        raise EmissionError(
            "migration outcome must be 'completed' or 'failed' — never guessed"
        )
    for name, key in (("source_key", source_key), ("target_key", target_key)):
        if not isinstance(key, str) or not key:
            raise EmissionError(f"{name} must be a non-empty string")
    if not isinstance(detail, str):
        raise EmissionError("detail must be a str or absent")
    code = ("migration_completed" if outcome == "completed"
            else "migration_failed")
    # The published templates address the volume by key ('{volume}'); the
    # executor reports keys, not paths — the target key renders as-is.
    params = [
        NotificationParam(name="volume", value=target_key),
        NotificationParam(name="source", value=source_key),
    ]
    if detail:
        params.append(NotificationParam(name="detail", value=detail, sensitive=True))
    return _dispatch(
        store,
        _build_alert(code, tuple(params),
                     detail or f"migration execution {outcome} (storage §7.10)"),
        actor=actor, now=now,
    )


# ---------------------------------------------------------------------------
# Admission decision → playback_admission_rejected / _warned
# ---------------------------------------------------------------------------


def emit_admission_decision(
    store,
    *,
    decision_shape,
    actor: str,
    now=None,
    pressure_sustained: bool = False,
) -> Optional[EmittedNotification]:
    """Emit one notification for an admission decision (§12 admission rows).

    ``decision_shape`` is the duck-typed admission ``Decision``: attributes
    ``outcome`` (``allow`` / ``allow_with_warning`` / ``temporarily_reject``,
    enum or plain value) and ``reasons`` (each with a non-empty ``code`` —
    the published Reason shape).  Rejections fire
    ``playback_admission_rejected`` (warning); warnings fire
    ``playback_admission_warned`` (info); a clean ``allow`` emits nothing
    (§12 lists rejections and warnings, not routine allows).
    ``pressure_sustained=True`` (caller knowledge, §9.2 #6) adds an
    informational param.  Reason codes are machine-readable tokens
    (non-sensitive by policy: they name thresholds and caps, never paths).
    """
    if not isinstance(pressure_sustained, bool):
        raise EmissionError("pressure_sustained must be a bool")
    if decision_shape is None or not hasattr(decision_shape, "outcome"):
        raise EmissionError(
            "decision_shape must expose an 'outcome' attribute (the admission "
            "Decision shape)"
        )
    outcome = decision_shape.outcome
    outcome_value = getattr(outcome, "value", outcome)
    if outcome_value not in _ADMISSION_OUTCOMES:
        raise EmissionError(
            f"admission outcome {outcome_value!r} is not a §9.1 Decision outcome"
        )
    reason_codes = _read_reason_codes(decision_shape, "reasons")
    if outcome_value == "temporarily_reject":
        code = "playback_admission_rejected"
    elif outcome_value == "allow_with_warning":
        code = "playback_admission_warned"
    else:
        return None
    params = [NotificationParam(name="outcome", value=str(outcome_value))]
    if reason_codes:
        params.append(NotificationParam(name="reasons", value="; ".join(reason_codes)))
    if pressure_sustained:
        params.append(NotificationParam(name="pressure_sustained", value="true"))
    detail = "admission decision (§9.1)" + (
        " under sustained pressure (§9.2 #6)" if pressure_sustained else ""
    )
    return _dispatch(store, _build_alert(code, tuple(params), detail),
                     actor=actor, now=now)


# ---------------------------------------------------------------------------
# Backup refusals → backup_job_failed
# ---------------------------------------------------------------------------

#: Published backup refusal kinds this emitter accepts (fail-closed list;
#: anything else is refused — never mapped to a guessed rule code).
BACKUP_REFUSAL_KINDS: Tuple[str, ...] = (
    "pruning_not_allowed",       # plan_pruning refused (backup/README §7)
    "retention_policy_invalid",  # missing/invalid retention policy (§7)
    "stale_backup",              # §8 staleness rule fired (alerts only)
)


def emit_backup_refusal(
    store,
    *,
    kind: str,
    folder: str,
    actor: str,
    now=None,
    detail: str = "",
) -> EmittedNotification:
    """Emit one notification for a backup refusal (§12 backup rows).

    ``kind`` must be one of :data:`BACKUP_REFUSAL_KINDS` (fail closed —
    never guessed).  ``folder`` is the backup folder identifier, flagged
    **sensitive** per the §12 policy (folder names are private user data).
    ``detail`` (optional) is flagged sensitive too — error messages embed
    paths.  Fires the published ``backup_job_failed`` rule (critical).
    """
    if kind not in BACKUP_REFUSAL_KINDS:
        raise EmissionError(
            f"backup refusal kind {kind!r} is not published; emitters never "
            f"guess kinds (published: {BACKUP_REFUSAL_KINDS})"
        )
    if not isinstance(folder, str) or not folder:
        raise EmissionError("folder must be a non-empty string (sensitive param)")
    if not isinstance(detail, str):
        raise EmissionError("detail must be a str or absent")
    # The published template is "Backup job failed: {job}"; the refusal kind
    # fills {job} (a machine-readable token), the folder rides as an extra
    # sensitive param appended by _build_alert.
    params = [
        NotificationParam(name="job", value=kind),
        NotificationParam(name="folder", value=folder, sensitive=True),
    ]
    if detail:
        params.append(NotificationParam(name="detail", value=detail, sensitive=True))
    return _dispatch(
        store,
        _build_alert("backup_job_failed", tuple(params),
                     detail or "backup refusal (backup policy, fail closed)"),
        actor=actor, now=now,
    )
