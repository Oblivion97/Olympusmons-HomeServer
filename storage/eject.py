"""Safe-eject coordinator (ARCHITECTURE §7.8; brief SPR2-A2-01 deliverable 2).

Drives the eject state machine up to the authorization boundary:

1. ``request_eject`` marks the volume ``eject_pending`` through the volume
   registry (new jobs must refuse an ``eject_pending`` target — contract in
   ``storage/README.md``).
2. ``scan`` consults the DependencyRegistry and optional read-only probe
   hooks (e.g. the ``lsof`` open-file probe) and classifies every dependency
   as BLOCKER / RESOLVABLE(action) / UNKNOWN (plus non-blocking WARN /
   already-RESOLVED).
3. ``decide`` authorizes ONLY with zero blockers, zero unknowns, zero
   unresolved resolvables AND the volume in state ``eject_pending``; every
   refusal carries machine-readable reasons.
4. ``authorize`` performs the final dependency scan (§7.8 step 6) and, only
   on success, mints an :class:`EjectAuthorization`.

**The coordinator never unmounts.**  The authorization is a frozen DATA
object that a future Pi-gated host service executes (flush → sync → unmount
→ confirm safe-to-remove).  No unmount/eject/flush capability exists in this
package — the only executable this module can ever invoke through the
adapter is the read-only ``lsof`` probe (Linux-only).

Fail-closed classification (documented contract, §7.8 "if any dependency is
unknown … block ejection"):

===========================================  ===============================
Dependency state                             Classification
===========================================  ===============================
``status == "unknown"``                      UNKNOWN (blocks — fail closed;
                                             checked FIRST — F-1 defense)
``resolved_at`` set                          RESOLVED (never blocks)
``status == "ok"`` with resolution_action    RESOLVABLE(action) (blocks)
``status == "ok"`` without action            BLOCKER (blocks)
``status == "stale"``, active_read/write     BLOCKER (unaccounted activity)
``status == "stale"``, any other category    WARN (does not block)
===========================================  ===============================

A stale *activity* dependency (active_read/active_write) keeps blocking: a
registered read/write that went quiet without being resolved or removed is
unaccounted for — the admin must explicitly resolve or remove it (or
re-verify with a capable probe) before eject can proceed.
"""

from __future__ import annotations

import posixpath
import re
from abc import ABC, abstractmethod
from dataclasses import dataclass
from datetime import datetime, timezone
from enum import Enum
from typing import Optional, Sequence, Tuple

from .adapter import CommandRunner
from .dependencies import DependencyRecord, DependencyRegistry
from .registry import StorageRegistry, VolumeRecord

__all__ = [
    "Classification",
    "ClassifiedDependency",
    "EjectAuthorization",
    "EjectCoordinator",
    "EjectDecision",
    "EjectError",
    "EjectRefused",
    "EjectReason",
    "EjectScanReport",
    "LinuxOpenFileProbe",
    "OpenFileProbe",
    "OpenFileProbeError",
    "ProbeFailure",
    "classify_dependency",
]

#: Host steps the executing (Pi-gated) service MUST perform after receiving
#: an authorization, before reporting safe-to-remove (§7.8 steps 7-10).
REQUIRED_HOST_STEPS = (
    "flush_pending_writes",
    "sync_filesystem",
    "verify_no_open_files",
    "unmount",
    "confirm_safe_to_remove",
)

#: Default resolution-action token per §7.9 category (used for probe
#: findings; registry records carry the action recorded at add-time).
DEFAULT_RESOLUTION_ACTIONS = {
    "active_read": "wait_or_stop",
    "active_write": "stop",
    "stored_content": "migrate",
    "application_data": "reconfigure",
    "service_reference": "stop_or_reconfigure",
    "system_reference": "reconfigure",
}

_ACTIVITY_CATEGORIES = ("active_read", "active_write")


class EjectError(Exception):
    """Base class for eject-workflow failures."""


class EjectRefused(EjectError):
    """The eject workflow refused a step; carries the machine-readable
    :class:`EjectDecision` with all reasons."""

    def __init__(self, decision: "EjectDecision") -> None:
        codes = ", ".join(reason.code for reason in decision.reasons) or "unknown"
        super().__init__(f"eject refused for {decision.volume_key!r}: {codes}")
        self.decision = decision


class OpenFileProbeError(EjectError):
    """An open-file probe could not run (off-Linux, missing binary, parse
    failure) — the coordinator degrades this to unknown status (fail closed)."""


class Classification(str, Enum):
    """Outcome of classifying one dependency for eject."""

    BLOCKER = "blocker"
    RESOLVABLE = "resolvable"
    UNKNOWN = "unknown"
    WARN = "warn"
    RESOLVED = "resolved"


@dataclass(frozen=True)
class ClassifiedDependency:
    """One dependency together with its eject classification."""

    classification: Classification
    dependency: DependencyRecord
    resolution_action: Optional[str]
    detail: str

    def to_dict(self) -> dict:
        return {
            "classification": self.classification.value,
            "dependency": self.dependency.to_dict(),
            "resolution_action": self.resolution_action,
            "detail": self.detail,
        }


def classify_dependency(record: DependencyRecord) -> ClassifiedDependency:
    """Pure fail-closed classification (table in the module docstring).

    F-1 defense in depth (SPR2-A8-01): ``status == "unknown"`` is checked
    BEFORE any ``resolved_at`` consideration, so even a hostile record that
    somehow carries both (pre-fix writer, direct SQL — construction is
    refused since the F-1 data-layer guard) still classifies UNKNOWN and
    blocks eject.
    """
    if record.status == "unknown":
        return ClassifiedDependency(
            classification=Classification.UNKNOWN,
            dependency=record,
            resolution_action=None,
            detail=(
                "dependency status is unknown; eject is blocked (fail closed, "
                "ARCHITECTURE §7.8) — re-verify with a capable probe or remove "
                "the entry explicitly"
            ),
        )
    if record.resolved_at is not None:
        return ClassifiedDependency(
            classification=Classification.RESOLVED,
            dependency=record,
            resolution_action=None,
            detail=f"resolved at {record.resolved_at}",
        )
    if record.status == "ok":
        if record.resolution_action:
            return ClassifiedDependency(
                classification=Classification.RESOLVABLE,
                dependency=record,
                resolution_action=record.resolution_action,
                detail=(
                    f"active dependency; admin action: "
                    f"{record.resolution_action}"
                ),
            )
        return ClassifiedDependency(
            classification=Classification.BLOCKER,
            dependency=record,
            resolution_action=None,
            detail="active dependency with no resolution action recorded",
        )
    # status == "stale"
    if record.category in _ACTIVITY_CATEGORIES:
        return ClassifiedDependency(
            classification=Classification.BLOCKER,
            dependency=record,
            resolution_action=None,
            detail=(
                f"stale {record.category} dependency — activity went quiet "
                "without being resolved or removed; unaccounted, eject blocked "
                "(fail closed): resolve or remove the entry explicitly"
            ),
        )
    return ClassifiedDependency(
        classification=Classification.WARN,
        dependency=record,
        resolution_action=None,
        detail=f"stale {record.category} dependency (no longer seen; advisory)",
    )


@dataclass(frozen=True)
class ProbeFailure:
    """One probe that could not run — degrades to unknown status."""

    probe: str
    detail: str

    def to_dict(self) -> dict:
        return {"probe": self.probe, "detail": self.detail}


@dataclass(frozen=True)
class EjectScanReport:
    """Everything one scan observed for a volume (immutable, auditable)."""

    volume_key: str
    mount_point: Optional[str]
    findings: Tuple[ClassifiedDependency, ...] = ()
    probe_failures: Tuple[ProbeFailure, ...] = ()

    @property
    def blockers(self) -> Tuple[ClassifiedDependency, ...]:
        return tuple(
            f for f in self.findings if f.classification is Classification.BLOCKER
        )

    @property
    def resolvables(self) -> Tuple[ClassifiedDependency, ...]:
        return tuple(
            f for f in self.findings if f.classification is Classification.RESOLVABLE
        )

    @property
    def unknowns(self) -> Tuple[ClassifiedDependency, ...]:
        return tuple(
            f for f in self.findings if f.classification is Classification.UNKNOWN
        )

    @property
    def warnings(self) -> Tuple[ClassifiedDependency, ...]:
        return tuple(
            f for f in self.findings if f.classification is Classification.WARN
        )

    @property
    def resolved(self) -> Tuple[ClassifiedDependency, ...]:
        return tuple(
            f for f in self.findings if f.classification is Classification.RESOLVED
        )

    def to_dict(self) -> dict:
        return {
            "volume_key": self.volume_key,
            "mount_point": self.mount_point,
            "findings": [f.to_dict() for f in self.findings],
            "probe_failures": [p.to_dict() for p in self.probe_failures],
        }


@dataclass(frozen=True)
class EjectReason:
    """One machine-readable reason (blocking) or warning (non-blocking)."""

    code: str
    detail: str
    category: Optional[str] = None
    owner: Optional[str] = None
    path: Optional[str] = None

    def to_dict(self) -> dict:
        return {
            "code": self.code,
            "detail": self.detail,
            "category": self.category,
            "owner": self.owner,
            "path": self.path,
        }


@dataclass(frozen=True)
class EjectDecision:
    """The decision for one eject request (immutable, JSON-serializable)."""

    authorized: bool
    volume_key: str
    state: Optional[str]
    reasons: Tuple[EjectReason, ...] = ()
    warnings: Tuple[EjectReason, ...] = ()

    def to_dict(self) -> dict:
        return {
            "authorized": self.authorized,
            "volume_key": self.volume_key,
            "state": self.state,
            "reasons": [r.to_dict() for r in self.reasons],
            "warnings": [w.to_dict() for w in self.warnings],
        }


#: Module-private authorization token: an EjectAuthorization is literally not
#: representable outside EjectCoordinator.authorize() (mirrors the backup
#: package's PruneAction token pattern).
_EJECT_AUTHORIZATION_TOKEN = object()


@dataclass(frozen=True)
class EjectAuthorization:
    """Authorization to unmount one volume — DATA ONLY (§7.8 steps 9-10).

    Construction is guarded: ``authorization`` must be the module-private
    token held only by :meth:`EjectCoordinator.authorize`.  The object
    carries no capability: a future Pi-gated host service performs the
    unmount after running :data:`REQUIRED_HOST_STEPS`.  This package ships
    no code that executes any of those steps.
    """

    authorization: object
    volume_key: str
    actor: str
    created_at: str
    decision: EjectDecision
    scan: EjectScanReport
    required_host_steps: Tuple[str, ...] = REQUIRED_HOST_STEPS
    note: str = ""

    def __post_init__(self) -> None:
        if self.authorization is not _EJECT_AUTHORIZATION_TOKEN:
            raise EjectError(
                "EjectAuthorization instances can only be created by "
                "EjectCoordinator.authorize() (fail closed: the unmount "
                "authorization is not representable outside the coordinator)"
            )
        if self.required_host_steps != REQUIRED_HOST_STEPS:
            raise EjectError(
                "required_host_steps are fixed by the §7.8 workflow contract"
            )

    def to_dict(self) -> dict:
        """JSON-serializable form; never includes the private token."""
        return {
            "volume_key": self.volume_key,
            "actor": self.actor,
            "created_at": self.created_at,
            "decision": self.decision.to_dict(),
            "scan": self.scan.to_dict(),
            "required_host_steps": list(self.required_host_steps),
            "note": self.note,
        }


class OpenFileProbe(ABC):
    """Adapter interface for read-only open-file probes.

    Implementations MUST be read-only and return freshly observed
    :class:`DependencyRecord` findings (``status="ok"``, no id — findings are
    ephemeral scan input, not registry rows).  Raise
    :class:`OpenFileProbeError` when the probe cannot run so the coordinator
    degrades to unknown status (fail closed).
    """

    #: Short probe name used in reports/audit (e.g. ``"lsof"``).
    name: str = "probe"

    @abstractmethod
    def probe(self, volume_key: str, mount_point: str) -> Sequence[DependencyRecord]:
        ...


class LinuxOpenFileProbe(OpenFileProbe):
    """``lsof``-based open-file probe (Linux-only; allowlist extension).

    Runs ``lsof -F pcnf0 <mount_point>`` through the read-only
    :class:`~storage.adapter.CommandRunner` (lsof is allowlisted as a
    read-only probe).  Off-Linux or without the binary the runner raises
    :class:`~storage.adapter.CommandUnavailable`, which this probe wraps as
    :class:`OpenFileProbeError` — the coordinator records unknown status and
    eject stays BLOCKED (documented degradation).

    Exit-status rule (documented limitation): ``lsof`` exit 0/1 both count as
    a usable run (0 = output below, 1 = its normal "no open files" status)
    ONLY with empty stderr — any stderr diagnostic (per-file stat errors,
    privilege-visibility limits) fails the probe (unknown → block; finding
    F-2, SPR2-A8-01); any other exit code, unparseable output, or a stray
    record fails the probe too.  The probe must run with sufficient
    privileges on the Pi (root/sudo; ``hidepid`` mounts hide other users'
    open files) and against an existing mount point — see
    ``storage/README.md`` §9.  Write intent is derived from the lsof FD mode:
    ``w``/``u`` (or an unknown mode) → ``active_write`` (fail closed);
    ``r`` → ``active_read``.
    """

    name = "lsof"

    def __init__(self, runner: CommandRunner) -> None:
        self._runner = runner

    def probe(self, volume_key: str, mount_point: str) -> Sequence[DependencyRecord]:
        requested = posixpath.normpath(str(mount_point))
        if not requested.startswith("/"):
            raise OpenFileProbeError(
                f"open-file probe needs an absolute POSIX mount point: {mount_point!r}"
            )
        try:
            result = self._runner.run(["lsof", "-F", "pcnf0", requested], timeout_s=10.0)
        except Exception as exc:
            raise OpenFileProbeError(
                f"open-file probe unavailable ({type(exc).__name__}): {exc}"
            ) from exc
        if result.exit_code not in (0, 1):
            raise OpenFileProbeError(
                f"lsof exited with status {result.exit_code}; treating the run "
                "as failed (unknown open-file status — fail closed)"
            )
        if result.stderr and result.stderr.strip():
            # F-2 (SPR2-A8-01): exit 0/1 with diagnostics on stderr is NOT a
            # clean run — per-file stat errors and privilege-visibility
            # limits (e.g. non-root vs hidepid) can coexist with a 0/1 exit
            # and empty stdout, and must never masquerade as "no open
            # files".  Degrade to unknown (fail closed, BLOCKS eject).
            raise OpenFileProbeError(
                "lsof reported diagnostics on stderr "
                f"({result.stderr.strip()[:200]}); this indicates stat errors "
                "or privilege-visibility limits — treating the run as failed "
                "(unknown open-file status — fail closed)"
            )
        records, malformed = self._parse(result.stdout, volume_key)
        if malformed:
            raise OpenFileProbeError(
                "lsof -F output was not parseable; treating the run as failed "
                "(unknown open-file status — fail closed)"
            )
        return records

    def _parse(
        self, stdout: str, volume_key: str
    ) -> Tuple[Tuple[DependencyRecord, ...], bool]:
        """Parse NUL-terminated ``-F pcnf0`` records into findings."""
        now = _now_iso()
        records = []
        malformed = False
        pid: Optional[str] = None
        command: Optional[str] = None
        fd: Optional[str] = None
        for token in stdout.split("\0"):
            if not token:
                continue
            tag, value = token[0], token[1:]
            if tag == "p":
                pid, command, fd = value or None, None, None
            elif tag == "c":
                command = value or None
            elif tag == "f":
                fd = value or None
            elif tag == "n":
                if not pid:
                    malformed = True
                    break
                if not value:
                    malformed = True
                    break
                records.append(
                    self._finding(pid, command, fd, value, volume_key, now)
                )
                fd = None
            # Any other field tag is ignored (we only requested p/c/n/f).
        return tuple(records), malformed

    @staticmethod
    def _finding(
        pid: str,
        command: Optional[str],
        fd: Optional[str],
        path: str,
        volume_key: str,
        now: str,
    ) -> DependencyRecord:
        category = _category_for_fd(fd)
        owner = f"pid:{pid}:{command}" if command else f"pid:{pid}"
        return DependencyRecord(
            category=category,
            owner=owner,
            volume_key=volume_key,
            status="ok",
            last_seen=now,
            path=posixpath.normpath(path),
            resolution_action=DEFAULT_RESOLUTION_ACTIONS[category],
        )


_FD_PATTERN = re.compile(r"^(\d*)(.*)$")


def _category_for_fd(fd: Optional[str]) -> str:
    """Map an lsof FD token to a §7.9 category (fail closed on ambiguity).

    ``3u``/``4w`` → active_write, ``5r`` → active_read.  A numeric FD with no
    mode character, special handles (``cwd``, ``txt``, ``mem``, ``rtd``) and
    unknown tokens all map to ``active_write`` — an open handle that cannot
    be proven read-only is treated as a potential writer.
    """
    if not fd:
        return "active_write"
    match = _FD_PATTERN.match(fd.strip().lower())
    digits, mode_chars = match.group(1), match.group(2)
    if digits:
        if "w" in mode_chars or "u" in mode_chars:
            return "active_write"
        if "r" in mode_chars:
            return "active_read"
    return "active_write"


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class EjectCoordinator:
    """Safe-eject state machine over the two registries (§7.8).

    Read-only by construction: besides the injected probe hooks (which must
    be read-only), the coordinator issues no commands and performs no
    filesystem operations.  The unmount itself belongs to a future Pi-gated
    host service consuming :class:`EjectAuthorization`.
    """

    def __init__(
        self,
        registry: StorageRegistry,
        dependencies: DependencyRegistry,
        probes: Sequence[OpenFileProbe] = (),
    ) -> None:
        if not isinstance(registry, StorageRegistry):
            raise TypeError("registry must be a StorageRegistry")
        if not isinstance(dependencies, DependencyRegistry):
            raise TypeError("dependencies must be a DependencyRegistry")
        for probe in probes:
            if not isinstance(probe, OpenFileProbe):
                raise TypeError(f"probe {probe!r} is not an OpenFileProbe")
        self._registry = registry
        self._dependencies = dependencies
        self._probes = tuple(probes)

    # ------------------------------------------------------------- request

    def request_eject(
        self,
        volume_key: str,
        actor: str,
        note: Optional[str] = None,
    ) -> VolumeRecord:
        """§7.8 steps 1-2: mark the volume ``eject_pending`` (idempotent).

        New jobs must refuse ``eject_pending`` targets (registry-state
        contract in ``storage/README.md``).  Refusals raise
        :class:`EjectRefused` with machine-readable reasons.
        """
        record = self._require_volume(volume_key, actor=actor)
        if record.state == "eject_pending":
            return record
        if record.state != "registered":
            raise self._refused(
                record,
                EjectReason(
                    code="state_not_permitted",
                    detail=(
                        f"eject can only be requested for registered volumes "
                        f"(state is {record.state!r})"
                    ),
                ),
                actor=actor,
                event="eject_refused",
            )
        return self._registry.transition(
            volume_key, "request_eject", actor=actor, note=note
        )

    def cancel_eject(
        self,
        volume_key: str,
        actor: str,
        note: Optional[str] = None,
    ) -> VolumeRecord:
        """§7.8 abort path: ``eject_pending`` → ``registered``."""
        record = self._require_volume(volume_key, actor=actor)
        if record.state != "eject_pending":
            raise self._refused(
                record,
                EjectReason(
                    code="state_not_permitted",
                    detail=(
                        f"cancel_eject requires state eject_pending "
                        f"(state is {record.state!r})"
                    ),
                ),
                actor=actor,
                event="eject_refused",
            )
        return self._registry.transition(
            volume_key, "cancel_eject", actor=actor, note=note
        )

    # ---------------------------------------------------------------- scan

    def scan(self, volume_key: str, actor: str) -> EjectScanReport:
        """§7.8 steps 3-4: collect and classify all dependencies.

        Sources: the DependencyRegistry rows for the volume plus every
        injected probe's fresh findings.  A probe that cannot run becomes a
        :class:`ProbeFailure` (unknown status → blocks, fail closed) — this
        is the documented off-Linux degradation for the ``lsof`` probe.
        """
        record = self._require_volume(volume_key, actor=actor)
        mount_point = record.mount_point
        findings = tuple(
            classify_dependency(dep)
            for dep in self._dependencies.list_by_volume(volume_key)
        )
        probe_failures: list = []
        if self._probes and not mount_point:
            probe_failures.append(
                ProbeFailure(
                    probe=",".join(p.name for p in self._probes),
                    detail=(
                        "no mount point is recorded for this volume; open-file "
                        "probes cannot run and open-file status stays unknown "
                        "(fail closed)"
                    ),
                )
            )
        else:
            for probe in self._probes:
                try:
                    fresh = probe.probe(volume_key, str(mount_point))
                except Exception as exc:
                    probe_failures.append(
                        ProbeFailure(
                            probe=probe.name,
                            detail=(
                                f"probe failed: {exc} — open-file status is "
                                "unknown; eject is blocked (fail closed)"
                            ),
                        )
                    )
                    continue
                findings = findings + tuple(
                    classify_dependency(dep) for dep in fresh
                )
        return EjectScanReport(
            volume_key=volume_key,
            mount_point=mount_point,
            findings=findings,
            probe_failures=tuple(probe_failures),
        )

    # -------------------------------------------------------------- decide

    def decide(self, volume_key: str, scan: EjectScanReport) -> EjectDecision:
        """§7.8 gate: authorize ONLY with zero blockers, zero unknowns, zero
        unresolved resolvables, no probe failures, and state
        ``eject_pending``.  Warnings never block."""
        record = self._registry.find_by_key(volume_key)
        if record is None:
            return EjectDecision(
                authorized=False,
                volume_key=volume_key,
                state=None,
                reasons=(
                    EjectReason(
                        code="volume_unknown",
                        detail=f"no volume with key {volume_key!r} is registered",
                    ),
                ),
            )
        reasons: list = []
        if scan.volume_key != volume_key:
            # F-3 (SPR2-A8-01): the decision may only rest on a scan of the
            # same volume — a mismatched report is a fail-closed refusal.
            reasons.append(
                EjectReason(
                    code="scan_target_mismatch",
                    detail=(
                        f"scan report covers volume {scan.volume_key!r}, not "
                        f"the requested eject target {volume_key!r}; refusing "
                        "(fail closed)"
                    ),
                )
            )
        if record.state != "eject_pending":
            reasons.append(
                EjectReason(
                    code="state_not_permitted",
                    detail=(
                        "eject requires the volume to be in state "
                        f"eject_pending (state is {record.state!r})"
                    ),
                )
            )
        for finding in scan.blockers:
            reasons.append(self._finding_reason("blocker_present", finding))
        for finding in scan.resolvables:
            reasons.append(self._finding_reason("resolvable_unresolved", finding))
        for finding in scan.unknowns:
            reasons.append(self._finding_reason("unknown_dependency", finding))
        for failure in scan.probe_failures:
            reasons.append(
                EjectReason(
                    code="probe_unavailable",
                    detail=failure.detail,
                )
            )
        warnings = tuple(
            self._finding_reason("stale_dependency", finding)
            for finding in scan.warnings
        )
        return EjectDecision(
            authorized=not reasons,
            volume_key=volume_key,
            state=record.state,
            reasons=tuple(reasons),
            warnings=warnings,
        )

    # ----------------------------------------------------------- authorize

    def authorize(
        self,
        volume_key: str,
        actor: str,
        note: Optional[str] = None,
    ) -> EjectAuthorization:
        """§7.8 step 6+: final dependency scan, then mint the authorization.

        The ONLY way an :class:`EjectAuthorization` can exist.  Refusals
        (including the final scan finding anything) raise
        :class:`EjectRefused` and are audited.
        """
        record = self._require_volume(volume_key, actor=actor)
        if record.state != "eject_pending":
            raise self._refused(
                record,
                EjectReason(
                    code="state_not_permitted",
                    detail=(
                        "authorization requires state eject_pending "
                        f"(state is {record.state!r}) — call request_eject first"
                    ),
                ),
                actor=actor,
                event="eject_refused",
            )
        scan = self.scan(volume_key, actor)
        decision = self.decide(volume_key, scan)
        if not decision.authorized:
            self._registry.record_event(
                actor=actor,
                category="eject",
                event="eject_refused",
                volume_id=record.id,
                details={"decision": decision.to_dict()},
            )
            raise EjectRefused(decision)
        authorization = EjectAuthorization(
            authorization=_EJECT_AUTHORIZATION_TOKEN,
            volume_key=volume_key,
            actor=actor,
            created_at=_now_iso(),
            decision=decision,
            scan=scan,
            note=note or "",
        )
        self._registry.record_event(
            actor=actor,
            category="eject",
            event="eject_authorized",
            volume_id=record.id,
            details={"decision": decision.to_dict(), "note": note or ""},
        )
        return authorization

    # ----------------------------------------------------------- internals

    def _require_volume(self, volume_key: str, actor: str) -> VolumeRecord:
        record = self._registry.find_by_key(volume_key)
        if record is None:
            decision = EjectDecision(
                authorized=False,
                volume_key=volume_key,
                state=None,
                reasons=(
                    EjectReason(
                        code="volume_unknown",
                        detail=(
                            f"no volume with key {volume_key!r} is registered"
                        ),
                    ),
                ),
            )
            # F-4 (SPR2-A8-01): volume_unknown refusals are audited like every
            # other eject refusal (no volume row exists -> volume_id is None;
            # the key travels in the details payload).
            self._registry.record_event(
                actor=actor,
                category="eject",
                event="eject_refused",
                volume_id=None,
                details={"volume_key": volume_key,
                         "decision": decision.to_dict()},
            )
            raise EjectRefused(decision)
        return record

    def _refused(
        self,
        record: VolumeRecord,
        reason: EjectReason,
        *,
        actor: str,
        event: str,
    ) -> EjectRefused:
        decision = EjectDecision(
            authorized=False,
            volume_key=record.volume_key,
            state=record.state,
            reasons=(reason,),
        )
        self._registry.record_event(
            actor=actor,
            category="eject",
            event=event,
            volume_id=record.id,
            details={"decision": decision.to_dict()},
        )
        return EjectRefused(decision)

    @staticmethod
    def _finding_reason(code: str, finding: ClassifiedDependency) -> EjectReason:
        return EjectReason(
            code=code,
            detail=finding.detail,
            category=finding.dependency.category,
            owner=finding.dependency.owner,
            path=finding.dependency.path,
        )
