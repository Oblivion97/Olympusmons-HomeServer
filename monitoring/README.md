# monitoring/ — stream admission decision model (SPR1-A7-01)

Pure, testable decision logic for ARCHITECTURE §9 (resource-aware streaming
and workload management). This package **collects no telemetry and probes no
OS**: every piece of evidence arrives in a caller-provided snapshot.
Telemetry adapters (reading `/proc`, Plex/Jellyfin APIs, container stats) are
Pi-gated later work and will feed this model; they are deliberately not part
of it.

**Consumers:** A4 (media throttling) and the Phase 5 admin API. The contracts
published here are the snapshot shape, the decision shape, and the policy
dataclass.

## Architecture mapping

| ARCHITECTURE | Where encoded |
| --- | --- |
| §9.1 admission inputs | `snapshot.ResourceSnapshot` (all fields), evaluated in `admission.evaluate_admission` |
| §9.1 outcomes (allow / warn / temporarily reject, optional lower-bitrate/direct-play option) | `decision.AdmissionOutcome` (closed 3-member enum), `Decision.alternative` |
| §9.1 "do not rely on a single CPU percentage" | every §9.1 input is evaluated independently; the worst per-resource outcome wins |
| §9.2 existing-session protection | `decision.ProtectionAction` + `protection_sequence()`; `terminate_existing` is not expressible in the type system |
| §9.3 workload priority | `policy.WorkloadClass`, `policy.WorkloadPriorityPolicy` (data, policy-based ordering) |
| §9.4 conservative capacity | `policy.AdmissionPolicy` defaults + `requires_benchmark_evidence` cap lock |
| §9.5 benchmark acceptance | "Pi-measurement path" below — how measured results replace the defaults |
| §12 notification center (SPR2-A7-03) | `alerts.AlertRule` + `evaluate_alert_rules`, `NotificationStore` (dedicated DB), `render_message` redaction, `channels` interface-only adapters |
| §12 emission wiring (SPR2-A7-04; follow-ups SPR2-A7-05) | `emitters.emit_*` — pure outcome→rule transforms handing the store; host-service call sites documented under "Emission wiring" |
| §11.2 "Notify administrators" | drive-removed/unexpected-disconnect rules below |

## Snapshot shape (`ResourceSnapshot`)

A frozen dataclass. Every field defaults to *unknown*: a bare
`ResourceSnapshot()` is a valid, fully degraded snapshot whose decision fails
closed. Scalar inputs are wrapped in a `Reading`, which carries an evidence
status supplied by the caller:

- `Reading.ok(value)` — measured and current.
- `Reading.degraded(value)` — present but stale/unreliable: still checked
  against thresholds, but the decision fails closed (`metric_degraded`).
- `Reading.unknown()` — no telemetry: the decision fails closed
  (`metric_unknown`). An unknown reading never carries a value.
- Booleans normalize to `1.0`/`0.0`; all values are stored as finite floats.

| Field | Type | §9.1 input |
| --- | --- | --- |
| `cpu_percent` | `Reading` (0–100) | current CPU load |
| `cpu_load_trend` | `Trend` (`falling`/`stable`/`rising`/`unknown`) | recent load trend |
| `memory_percent` | `Reading` (0–100) | memory pressure |
| `temperature_c` | `Reading` | CPU temperature |
| `thermal_throttling` | `Reading` (0/1) | throttling state |
| `network_available_kbps` | `Reading` (≥ 0) | available bandwidth headroom |
| `disk_read_latency_ms` | `Reading` (≥ 0) | disk read latency |
| `disk_queue_depth` | `Reading` (≥ 0) | disk queue depth |
| `active_streams` | tuple of `ActiveStream(bitrate_kbps, is_direct_play, label)` | active streams + bitrates; Direct Play vs transcode counts |
| `requested_bitrate_kbps` | `float` or `None` | bitrate of the candidate stream |
| `requires_transcode` | `bool` | whether the candidate needs transcoding |
| `direct_play_possible` | `bool` or `None` | could client + media Direct Play instead |
| `lower_bitrate_available` | `bool` | does a lower-bitrate rendition exist |
| `media_is_4k` | `bool` or `None` | §9.4 4K rules |
| `background_workloads` | tuple of `BackgroundWorkload(kind, label)` | running downloads / backups / scans (§9.1, §9.3) |
| `backup_throttling_permitted` | `bool` or `None` | §9.2 #4 gate: may non-critical backup be throttled at all |
| `pressure_sustained` | `bool` | caller-side knowledge for §9.2 #6 (admin notification) |

Construction is validated (`SnapshotError`): percent readings must be within
0–100, rates/latencies non-negative, booleans strict, unknown readings carry
no value. Malformed snapshots are rejected instead of silently distorting
thresholds. This includes the sequence fields: `active_streams` and
`background_workloads` must be ordered sequences — `None` (or any
non-iterable) raises `SnapshotError` and is **never** coerced to an empty
sequence, so a telemetry adapter that fails to report cannot silently read
as "nothing active" (SPR1-A8-06 LOW-2).

## Decision shape (`Decision`)

`evaluate_admission(snapshot, policy=None) -> Decision` — a frozen dataclass:

- `outcome` — exactly one of §9.1: `allow`, `allow_with_warning`,
  `temporarily_reject`. `AdmissionOutcome` is a closed three-member enum and
  `Decision` type-checks it: **there is no `terminate_existing` outcome
  anywhere** (§9.2) — refusing a new stream is the only refusal the engine
  can express.
- `reasons` — a non-empty tuple of `Reason(code, detail, subject)`. Codes are
  a stable machine-readable vocabulary (below); `subject` names the metric or
  policy field; `detail` explains and cites the governing section. Helpers:
  `reason_codes`, `has_reason(code)`.
- `recommended_actions` — the ordered §9.2 response under pressure:
  `preserve_active_streams` → `throttle_pause_background_downloads` →
  `defer_library_and_maintenance` → (`throttle_non_critical_backup`, only
  when backup policy permits and a normal backup is running) →
  (`reject_new_streams`, only when the outcome is a rejection) →
  (`notify_admin_sustained_pressure`, when the caller reports sustained
  pressure). Background work always yields **before** new streams are
  refused; existing streams are never terminated. `Decision` validates that
  the sequence follows this order.
- `alternative` — optional `AlternativeOption(kind, detail, max_bitrate_kbps)`:
  `direct_play` (§9.4: prefer Direct Play) or `lower_bitrate` (with the
  available-bandwidth ceiling). Offered **only** when the snapshot attests
  the client/media support it.
- `retry_advisable` — §9.1 "retain the user's request … and suggest retry".
  True for resource/cap refusals (waiting frees capacity); False only when
  retrying the same request can never succeed (4K transcoding; transcode
  refusal where Direct Play is impossible).

### Outcome rules

1. Any reject-level threshold breach or cap violation → `temporarily_reject`.
2. Otherwise, any unknown/degraded input → warn (default policy) or
   temporarily_reject (`unknown_inputs_action=TEMPORARILY_REJECT`). Unknown
   inputs can **never** produce a silent allow.
3. Otherwise, any warning-level breach → `allow_with_warning`.
4. Otherwise → `allow` (reason `within_envelope`).

Each resource is evaluated independently (CPU incl. trend, memory,
temperature + throttling, network, disk latency + queue, stream caps); the
worst outcome wins. A warning-level CPU load with a `rising` trend is
escalated to a rejection by default (`cpu_trend_rising_escalates_warning`)
to protect existing sessions (§9.2); the escalation is policy-configurable.

### Reason-code vocabulary (stable)

`within_envelope`, `policy_defaults_require_benchmark_evidence`,
`stream_cap_reached`, `total_stream_cap_reached`,
`transcode_not_permitted_by_policy`, `transcode_cap_reached`,
`transcode_4k_not_planned`, `software_transcode_discouraged`,
`direct_play_4k_conditional`, `cpu_load_high`, `cpu_load_critical`,
`cpu_trend_rising`, `memory_pressure_high`, `memory_pressure_critical`,
`temperature_high`, `temperature_critical`, `thermal_throttling_active`,
`network_bandwidth_insufficient`, `network_reserve_below_floor`,
`disk_read_latency_high`, `disk_read_latency_critical`,
`disk_queue_depth_high`, `disk_queue_depth_critical`, `metric_unknown`,
`metric_degraded`, `snapshot_inconsistent_direct_play`,
`active_streams_reported`, `background_workload_active`,
`backup_throttling_forbidden_by_policy`, `sustained_pressure_reported`.

## Policy shape (`AdmissionPolicy`)

A frozen dataclass externalizing every threshold. Defaults are the §9.4
conservative profile:

| Field | Default | Meaning |
| --- | --- | --- |
| `max_concurrent_direct_play_streams` | 2 | §9.4 conservative cap |
| `max_concurrent_transcode_streams` | 0 | §9.4: avoid software transcoding on the Pi |
| `max_total_streams` | 2 | a third stream only after measured evidence |
| `requires_benchmark_evidence` | `True` | §9.4/§9.5 gate, see below |
| `cpu_percent_warning` / `_reject` | 80 / 90 | placeholders pending §9.5 measurements |
| `cpu_trend_rising_escalates_warning` | `True` | §9.1 trend honored conservatively |
| `memory_percent_warning` / `_reject` | 75 / 90 | placeholders pending §9.5 |
| `max_temperature_c_warning` / `_reject` | 75 / 80 | placeholders pending §9.5 |
| `disk_read_latency_ms_warning` / `_reject` | 20 / 50 | placeholders pending §9.5 |
| `disk_queue_depth_warning` / `_reject` | 4 / 8 | placeholders pending §9.5 |
| `network_reserve_kbps` | `None` (disabled) | optional headroom floor; set from evidence, never assumed |
| `unknown_inputs_action` | `ALLOW_WITH_WARNING` | the other closed value is `TEMPORARILY_REJECT` |
| `workload_priority` | `WorkloadPriorityPolicy()` | §9.3 ordering as data |

Threshold semantics: warn/reject values are inclusive lower bounds and must
satisfy `0 < warning < reject` (percent pairs also capped at 100). Invalid
configurations raise `AdmissionPolicyError`; malformed snapshots raise
`SnapshotError`.

**The §9.4 evidence gate.** While `requires_benchmark_evidence=True`, the
policy constructor refuses any configuration that raises the stream caps
above the conservative baseline (2 Direct Play / 0 transcode / 2 total). The
"third stream" is therefore mechanically unavailable until §9.5 benchmark
evidence has been recorded and the flag is cleared deliberately. Clearing
the flag is an *attestation* that measured evidence exists — the engine
cannot verify it (pure function, no I/O); the benchmark report remains the
record of proof. Every decision made under unverified defaults carries the
reason `policy_defaults_require_benchmark_evidence`, so no admission is ever
presented as benchmark-proven.

## Workload priority (§9.3)

`WorkloadClass` enumerates the eight §9.3 classes;
`DEFAULT_WORKLOAD_PRIORITY_ORDER` is the section's exact default order
(host/storage safety > existing playback > critical backup > new playback >
normal backup > media downloads > seeding > maintenance). The ordering is
**policy-based, not an unconditional claim**: administrators may pass any
permutation (`WorkloadPriorityPolicy(order=...)`), validated to contain each
class exactly once. `order` must be an **ordered list or tuple** — sets and
other unordered iterables raise `AdmissionPolicyError`, because their
iteration order can differ between processes (hash randomization) and would
silently reorder priorities across service restarts (SPR1-A8-06 LOW-1).
`rank()` gives the 1-based priority, `yield_order()` the
deterministic reverse (lowest priority yields first under pressure), and
`sort_workloads()` orders concrete `BackgroundWorkload` items stably,
highest priority first.

## Fail-closed rules (summary)

- Unknown or degraded metric → at least `allow_with_warning`, with a
  `metric_unknown`/`metric_degraded` reason naming the subject; policy may
  tighten this to `temporarily_reject`.
- Unknown per-stream bitrate → fail closed (incomplete network picture).
- A normal backup running with unknown backup-throttle policy → fail closed
  and skip §9.2 step 4 (never assume permission).
- Contradictory request evidence (no transcode required but Direct Play
  impossible) → warn `snapshot_inconsistent_direct_play`.
- A bare `ResourceSnapshot()` (everything unknown) → warn, never allow.

## Usage example

```python
from monitoring import (
    AdmissionPolicy, ActiveStream, Reading, ResourceSnapshot, Trend,
    evaluate_admission,
)

snapshot = ResourceSnapshot(
    cpu_percent=Reading.ok(62.0),
    cpu_load_trend=Trend.RISING,
    memory_percent=Reading.ok(58.0),
    temperature_c=Reading.ok(68.0),
    thermal_throttling=Reading.ok(False),
    network_available_kbps=Reading.ok(25_000.0),
    disk_read_latency_ms=Reading.ok(11.0),
    disk_queue_depth=Reading.ok(2.0),
    active_streams=(ActiveStream(bitrate_kbps=8_000.0, is_direct_play=True),),
    requested_bitrate_kbps=12_000.0,
    requires_transcode=False,
    direct_play_possible=True,
    lower_bitrate_available=True,
    media_is_4k=False,
)
decision = evaluate_admission(snapshot)          # policy defaults to §9.4
print(decision.outcome)                          # the §9.1 outcome (enum)
for reason in decision.reasons:                  # machine-readable, ordered
    print(reason.code, reason.subject, reason.detail)
for action in decision.recommended_actions:      # §9.2 order
    print(action)
```

## Pi-measurement path (replacing the defaults)

Development happens before the Pi exists (software track per
`docs/STATUS.md`); every numeric default above is therefore a conservative
placeholder, not a guarantee. The measurement path that replaces them:

1. **Design (A7):** benchmark one, two, then three 1080p Direct Play
   sessions; same-movie and separate-file scenarios; remote (Tailscale)
   playback; compatible 4K Direct Play separately; and each scenario with
   downloads and backups running (AGENT_SYSTEM §13; ARCHITECTURE §9.4).
2. **Record (A9):** per §9.5 capture stream count, codec/resolution/bitrate,
   Direct Play vs transcode status, CPU and RAM use,
   temperature/throttling, network throughput, disk throughput and latency,
   buffering events, and concurrent download/backup rates — repeatable,
   logged runs against the actual Pi, clients, storage and network.
3. **Decide (A7 + owner):** only sustained load tests showing acceptable
   CPU, memory, network and disk headroom justify a third stream or a
   transcode slot. Generic internet estimates are never production inputs.
4. **Apply:** reconstruct the policy with measured values
   (`AdmissionPolicy(..., requires_benchmark_evidence=False, ...)`) — the
   caps unlock only together with the cleared flag; engine logic never
   changes. Generic estimates must not clear the flag.

## Assumptions (documented, not measured)

- **Remux is counted as transcoding** for admission until §9.5 measurements
  say otherwise (conservative reading of "Direct Play vs transcode").
- Resource thresholds (CPU/memory/thermal/disk/network) are engineering
  placeholders chosen conservatively; §9.5 results replace them.
- Same-file playback still consumes network and connection resources; every
  stream counts against the caps (§9.4 "It is not unlimited").
- The model reasons about one admission at a time; sustained-pressure
  detection is caller-supplied history (`pressure_sustained`), not inferred
  here (a pure function has no memory of past snapshots).

# Notification contract (SPR2-A7-03, ARCHITECTURE §12)

Every §12 event class must produce a notification the admin can see and
acknowledge; the in-dashboard center comes first (Telegram/email optional),
and "notifications must not expose private filenames to unauthorized users."
This package ships the pure rule matrix, the store and the redaction policy —
channel adapters are interface-only (`monitoring.channels`; no network code).

## Rule matrix (`alerts.DEFAULT_ALERT_RULES`)

`evaluate_alert_rules(context, policy=None) -> list[FiredAlert]` is pure: the
clock for staleness checks comes from the context (`now`), never from the
environment.  Rules whose required context keys are absent are skipped;
malformed values for present keys raise `AlertContextError` (fail closed —
nothing is silently hidden).  Rule order (and per-entry order) is
deterministic.

| Code | Sev | Source | Trigger (context requirement) | Template |
| --- | --- | --- | --- | --- |
| `storage_capacity_warning` | warning | storage | `volume_threshold_warning` (`volumes`) | "Storage capacity warning on volume '{volume}' (level: {level})" |
| `storage_capacity_critical` | critical | storage | `volume_threshold_critical` (`volumes`) | "Storage capacity critical on volume '{volume}' (level: {level})" |
| `playback_admission_rejected` | warning | monitoring | `admission_outcome_rejected` (`admission`) | "Playback admission rejected for a new stream" |
| `playback_admission_warned` | info | monitoring | `admission_outcome_warned` (`admission`) | "Playback admission warning for a new stream" |
| `download_paused` | info | media | `download_paused` (`media`) | "Download paused due to storage/resource pressure" |
| `backup_job_failed` | critical | backup | `backup_job_failed` (`backup`) | "Backup job failed: {job}" |
| `backup_stale` | warning | backup | `backup_stale` (`backup`, `now`) | "Backup for '{folder}' is stale ({age_hours} h since last sync, limit {limit_hours} h)" |
| `drive_attached` | info | storage | `drive_event_attached` (`storage_events`) | "Drive attached: '{volume}'" |
| `drive_removed` | warning | storage | `drive_event_removed` (`storage_events`) | "Drive removed: '{volume}'" |
| `drive_unexpected_disconnect` | critical | storage | `drive_event_unexpected_disconnect` (`storage_events`) | "Drive unexpectedly disconnected: '{volume}'" |
| `ejection_blocked` | warning | storage | `eject_event_blocked` (`storage_events`) | "Ejection blocked for volume '{volume}'" |
| `ejection_completed` | info | storage | `eject_event_completed` (`storage_events`) | "Ejection completed for volume '{volume}'" |
| `migration_completed` | info | storage | `migration_event_completed` (`storage_events`) | "Migration completed for volume '{volume}'" |
| `migration_failed` | critical | storage | `migration_event_failed` (`storage_events`) | "Migration failed for volume '{volume}'" |
| `container_restart_loop` | critical | host | `container_restart_loop` (`host`) — disabled until `AlertPolicy.container_restart_loop_threshold` is configured (≥ 2) | "Container restart loop detected ({restarts} restarts)" |
| `host_thermal_issue` | warning | host | `host_thermal_warning` (`host`) — ≥ 75 °C (admission warning threshold) | "Host temperature high: {temperature_c} °C (limit {limit_c} °C)" |
| `host_thermal_overheat` | critical | host | `host_thermal_overheat` (`host`) — ≥ 80 °C (admission reject threshold) | "Host temperature critical: {temperature_c} °C (limit {limit_c} °C)" |
| `host_thermal_throttling` | critical | host | `host_thermal_throttling` (`host`) | "Host CPU is thermally throttled" |
| `host_network_issue` | warning | host | `host_network_issue` (`host`) — disabled until `AlertPolicy.network_issue_bandwidth_floor_kbps` is configured | "Host network bandwidth low: {bandwidth_kbps} kbps (floor {floor_kbps} kbps)" |
| `telemetry_stale` | warning | monitoring | `telemetry_stale` (`telemetry`) — A7 addition: fail-closed visibility for telemetry gaps | "Telemetry sources stale: {sources}" |

Context keys (all caller-provided; unknown keys ignored, missing keys skip
their rules):

- `volumes`: list of `{"volume_key", "level", "mount_point"?}` — `level` is
  the storage §7.4 threshold-engine level (`ok`…`emergency`); warning fires
  at ≥ `warning`, critical at ≥ `critical`.  No storage numbers are
  duplicated here.
- `admission`: `{"outcome", "reasons"?}` — the admission `Decision` outcome
  (`temporarily_reject` / `allow_with_warning`).
- `media`: `{"download_paused": bool}`.
- `backup`: `{"failed_jobs": [{"job", "error"?}], "stale_folders":
  [{"folder", "interval_seconds", "last_successful_sync"}]}` — staleness is
  `now - last_successful_sync > interval × slack` with the published slack
  (`AlertPolicy.backup_stale_slack_multiplier`, default ×2 per
  backup/README.md §8; the boundary is strict-`>`).
- `storage_events`: per-§12-class lists (`drive_event_attached`,
  `drive_event_removed`, `drive_event_unexpected_disconnect`,
  `eject_event_blocked`, `eject_event_completed`,
  `migration_event_completed`, `migration_event_failed`) of
  `{"volume_key", "mount_point"?, "reason"?}`.
- `host`: `{"temperature_c"?, "thermal_throttling"?, "container_restarts"?,
  "available_bandwidth_kbps"?}`.
- `telemetry`: `{"stale_sources": [...]}`.
- `now`: timezone-aware ISO-8601 (required only by the staleness rule).

Severity choices (info/warning/critical per rule) are A7 design decisions —
the architecture fixes the event classes, not severities; they are documented
here and pinned by tests.  Dedup windows default to 0 (coalesce only
same-instant repeats); deployers set windows per rule deliberately — **but
read the window × volatile-params caveat below first (M-A).**

**Dedup window × volatile params (M-A, SPR2-A8-15 — disclosed limitation).**
A window coalesces only emissions whose params identity is IDENTICAL (store
contract below: identity = the persisted params, minus `detail`). Rules whose
params carry a *measurement* change value on every evaluation and therefore
**never coalesce across distinct instants, whatever the window**:
`backup_stale` (`age_hours` grows monotonically), `container_restart_loop`
(`restarts`), `host_thermal_issue`/`host_thermal_overheat` (`temperature_c`),
`host_network_issue` (`bandwidth_kbps`); quasi-volatile carriers
(`storage_capacity_*` `level`, `backup_job_failed` `error`, joined reason
lists) weaken the same way when their values change. Under the shipped
configuration (all 20 rules at window 0) this is harmless — same-instant
duplicates carry equal values. **Deployer rule: measurement-param rules MUST
keep window 0** (a non-zero window there only grows the store, one record per
measurement under flapping) **until an explicit `dedup_key` ships.** That key
— a target-only identity persisted per record — is a `notification-schema`
change (a new column in the frozen v1 DDL) and is therefore a **deferred,
A0-owned schema decision**, not something this package does silently; the
direction of the current behavior is "duplicates, never losses" (M1).

## Sensitive-parameter policy and the audience model

Every message parameter is a `NotificationParam(name, value, sensitive)`.
The emitter marks sensitive flags at the model level — anything that could
expose private filenames or user data: mount paths, backup folder/job
identifiers, error messages (they embed paths), migration source/destination
paths. Rendering takes an `Audience`:

- `Audience.ADMIN` — authorized administrator: sees every value.
- `Audience.GENERAL` — unauthorized/other users: sensitive parameters render
  as `[redacted]` (`REDACTED_PLACEHOLDER`); non-sensitive values render
  as-is.  The general audience therefore never sees a private filename —
  this is the §12 requirement, enforced by construction and pinned by tests.

Templates are validated at construction: every placeholder must have a
matching parameter (`MessageFormatError` otherwise), so rendering can never
fail for persisted records.  Templates and params are stored in the record;
`record.render(audience)` / `render_message(template, params, audience)`.

## Store contract (`NotificationStore`)

Dedicated SQLite database (``notification-schema`` v1; `schema_version`,
`notifications`, `audit_events` tables — deployer chooses the path).  The
open contract mirrors the storage registry (N1/N2/F-6 parity):

* every refused open raises `NotificationSchemaError` with **zero writes**
  (byte-identical file, stable repeated opens): wrong version stamp, any
  non-notification table (dedicated DBs, with or without a stamp), a
  notification-named table whose column set does not match the v1 DDL, or a
  file that is not a readable SQLite database;
* only an empty database (or an interrupted v1 init whose tables match the
  v1 shapes) receives the recovery DDL — atomic inside one transaction;
* mutations run inside `BEGIN IMMEDIATE` and return the record built from
  the same transaction's committed state (F-6); persisted corruption
  (unparseable params/timestamps, impossible state) is refused on read and
  surfaced loudly (F-1 style).

```python
from monitoring import FiredAlert, NotificationStore

store = NotificationStore("path/to/notifications.sqlite3",
                          authorized_actors=("admin", "oncall"))
record, created = store.emit(fired_alert, actor="backup-monitor")
record, created = store.emit(fired_alert, actor="backup-monitor")  # same code+source+
                                                                   # params-identity,
                                                                   # window → count + 1
acked = store.ack(record.id, actor="admin")      # requires an authorized actor
resolved = store.resolve(record.id, actor="admin")
store.list(severity=..., source=..., state=..., limit=...)
store.events(notification_id=..., category=..., limit=100)
```

* **Dedup/coalescing (M1, SPR2-A7-05):** same `(code, source, params-identity)`
  with an *active* record whose `created_at` is within the alert's dedup
  window updates that record's `count`.  The persisted params JSON is the
  record's target identity: a same-rule emission for a DIFFERENT target
  (two volumes in one sweep instant) is a distinct record — one alert can
  never swallow another.  Outside the window, or when the
  matching record is acknowledged/resolved, a new record starts (an
  acknowledged record means "seen"; a new cycle deserves fresh attention).
  The coalesce scan is bounded to the newest 100 active records per
  `(code, source)`; beyond the bound an emission creates a new record (a
  duplicate, never a lost alert).  Schema unchanged (`notification-schema`
  v1 — no migration; the identity lives in the already-persisted params).
  A non-zero window does not help measurement-param rules — see the M-A
  caveat under the rule matrix.
* **`detail` is not identity (L-B, SPR2-A7-06):** a `detail` param (the
  emitters' optional, sensitive caller text — the matrix path never carries
  one) is excluded from the params identity, so the same event arriving
  through both paths at one instant is ONE record in either order (pinned
  end-to-end: `evaluate_alert_rules` + `emit_backup_refusal(detail=…)`).
  On coalesce the newest detail wins (the replaced one is kept in the
  coalesce audit row, sensitive — F-5); a detail-less repeat **keeps** the
  stored detail and the stored template that renders it (otherwise an
  emitter-first record would be rewritten with params that no longer cover
  its `… detail={detail}` template — an unreadable row); if no consistent
  template/params shape exists the emission creates a new record (fail
  safe).  Every other param — target keys, levels, measurements — stays in
  the identity.
* **Acknowledge:** requires a non-empty actor **and** membership in
  `authorized_actors` (exact match).  Unauthorized/unknown-id/state-refused
  acks raise (`NotificationPermissionError` / `NotificationNotFound` /
  `NotificationStateError`) and are audited; repeated acks are no-ops
  (audited).  An acknowledged record always carries `ack_by`/`ack_at`; an
  active record never does.
* **Resolve:** same authorization; from `active` or `acknowledged` to
  `resolved` (ack stamps are preserved); repeated resolves are no-ops.
* **Audit events** (established storage style): categories `notifications`
  (`notification_emitted`, `notification_coalesced`) and `acknowledgement`
  (`notification_acked`, `notification_ack_noop`, `notification_ack_refused`,
  `notification_resolved`, `notification_resolve_noop`,
  `notification_resolve_refused`).  Refusal audits persist in their own
  transaction with `notification_id=NULL` and the id in the details (F-4
  style).  Audit details never duplicate sensitive parameters — with one
  flagged exception (F-5, SPR2-A8-21): when a coalesce REPLACES a stored
  `detail` with a different one, the `notification_coalesced` row carries
  the superseded entry as `details.replaced_detail = {"name": "detail",
  "value": …, "sensitive": true}` so nothing is lost.  Any future audit
  route must treat it like a sensitive param (redact for non-admins).

## Emission wiring (`monitoring/emitters.py`, SPR2-A7-04, follow-ups SPR2-A7-05)

This is the one documented, tested layer that converts integrated modules'
outcome objects into stored notifications. Each emitter is a **pure
transformation + one store hand**: it validates its input fail-closed
(`EmissionError` — a rule code is never guessed), maps the outcome onto the
published `DEFAULT_ALERT_RULES` code/severity/source, renders parameters with
the §12 sensitivity flags, and calls the injected store's `emit` (dedup is the
store's job). Emitters consume the sibling packages' published shapes by
**duck typing** — monitoring source imports no storage/identity/backup/media
module (hygiene-pinned by `test_source_hygiene`; the crosscheck test imports
the live packages at test time so shape drift fails the build).

```python
from monitoring import NotificationStore, emit_storage_thresholds

store = NotificationStore("path/to/notifications.sqlite3")
emitted = emit_storage_thresholds(
    store, volume_key="media-main",
    threshold_report=decision,        # storage.thresholds.ThresholdDecision
    actor="storage-monitor", now=None,
)  # -> tuple[EmittedNotification]; ok/notice WITHOUT a read-only note -> ()
```

| Emitter | Input (duck-typed, published shape) | Fires | Param sensitivity |
| --- | --- | --- | --- |
| `emit_storage_thresholds(store, *, volume_key, threshold_report, actor, now=None)` | storage `ThresholdDecision` (`level`, optional `note` — the published read-only warning, M2/SPR2-A7-05) | `storage_capacity_warning` at ≥ `warning`; additionally `storage_capacity_critical` at ≥ `critical`; **a non-empty `note` also fires the warning at `ok`/`notice`** (storage publishes "surface to administrators independently of the threshold level"); `ok`/`notice` without a note emit nothing | `volume` non-sensitive for stable keys, **sensitive for path-shaped values (L2, fail-closed, applied by every key-carrying emitter)**; `level` non-sensitive (§7.4 name); `note` **sensitive** (future notes may embed paths — fail-closed) and renders `[redacted]` to general viewers |
| `emit_eject_outcome(store, *, volume_key, decision_shape, actor, now=None)` | storage `EjectDecision` (`authorized: bool`, `reasons` each with `code`); `EjectAuthorization` accepted via its `decision` attribute | `ejection_completed` (authorized) / `ejection_blocked` (refused, with reason codes joined in one non-sensitive param) | codes are machine-readable tokens, never paths |
| `emit_migration_outcome(store, *, outcome, source_key, target_key, actor, now=None, detail="")` | plain contract: `"completed"`/`"failed"` + stable volume keys (the copy/verify executor is Pi-gated; no live result dataclass ships) | `migration_completed` / `migration_failed` | stable keys (`fs:vol-a` style — no separators) non-sensitive; **a path-shaped key value is flagged sensitive (L2, fail-closed)** so it never renders to general viewers; `detail` **sensitive** (execution messages embed paths) |
| `emit_admission_decision(store, *, decision_shape, actor, now=None, pressure_sustained=False)` | monitoring `Decision` (`outcome`, `reasons` each with `code`) | `playback_admission_rejected` / `playback_admission_warned`; clean `allow` returns `None` | outcome/reason codes non-sensitive machine tokens |
| `emit_backup_refusal(store, *, kind, folder, actor, now=None, detail="", age_hours=None, limit_hours=None)` | `kind` ∈ `BACKUP_REFUSAL_KINDS` (`pruning_not_allowed`, `retention_policy_invalid`, `stale_backup`); anything else is refused. `stale_backup` REQUIRES caller-computed `age_hours`/`limit_hours` (§8 detection already has them; never invented) | policy refusals → `backup_job_failed` (critical); `stale_backup` → `backup_stale` (**warning** — same severity as the matrix path, M3/SPR2-A7-05) | `folder` and `detail` **sensitive** per §12 (folder names are private user data; messages embed paths); `age_hours`/`limit_hours` non-sensitive numbers |

`EmittedNotification(code, record, created)` exposes the store's post-commit
record (F-6); `created=False` means the alert coalesced into an existing
active record. Malformed inputs raise `EmissionError` **before** any store
write (nothing partial is emitted).

### Host-service call sites (Pi-gated orchestration — which service calls which emitter, when)

The future host services (none ships in this repo — R1: this package executes
nothing on a host) call these emitters at exactly these points:

| Host service (Pi-gated) | Emitter | When |
| --- | --- | --- |
| storage monitor / capacity sampler | `emit_storage_thresholds` | after each `storage.thresholds.evaluate_thresholds` run per registered volume (§7.4; the scan scheduler feeding it is Pi-gated — storage/README.md) |
| drive-event watcher (udev/`lsblk` poll) | the `storage_events` shapes arrive as context to `evaluate_alert_rules`, whose `FiredAlert`s go straight to `store.emit` | on attach / removal / unexpected disconnect (§11.2 "notify administrators") |
| eject workflow service | `emit_eject_outcome` | after `EjectCoordinator.decide` (refusal) and after the host executor completes `REQUIRED_HOST_STEPS` (authorization consumed → completed) — storage/README.md §7.8 |
| migration service (copy/verify executor) | `emit_migration_outcome` | when the executor finishes a plan: `"failed"` on any verify mismatch, `"completed"` after final verification |
| admission engine (the service that calls `monitoring.evaluate_admission` for each new stream — media/README.md §6 executor) | `emit_admission_decision` | once per non-`allow` `Decision` it acts on; `pressure_sustained` passes the caller's §9.2 #6 knowledge |
| backup monitor (Syncthing telemetry adapter + retention runner) | `emit_backup_refusal` | when `backup.policy.plan_pruning` refuses (`pruning_not_allowed` / `retention_policy_invalid` → `backup_job_failed` critical) and when the §8 staleness rule fires (`stale_backup` → `backup_stale` warning, with the caller's `age_hours`/`limit_hours` — M3: one severity per event, consistent with the matrix path); the staleness *detection* itself may also arrive as `backup.stale_folders` context through `evaluate_alert_rules` → `store.emit` |

Both paths — emitters and `evaluate_alert_rules` — converge on the same
store hand, so dedup, audit, and redaction behave identically (including a
caller `detail=` on the emitter side: it is excluded from the dedup identity,
so the same event through both paths coalesces — L-B). Rule
severity/source can only come from `DEFAULT_ALERT_RULES`; a service that
wants a new event class adds a rule first (shared-surface serialization,
AGENT_SYSTEM §6), never a parameter the emitters guess.

### Serialization handoff (SPR2-A8-08 R7-1)

`to_dict()` on `FiredAlert`/`NotificationRecord` carries RAW param values
with their `sensitive` flags — redaction is a RENDER-time guarantee. A
future non-admin API response must serve `record.render(Audience.GENERAL)`
(or param values with sensitive entries replaced), never raw `to_dict()`
params.

## Channels (interface-only)
`InDashboardChannel` is always available and network-free: it renders the
record for the requested audience (the store is the dashboard backend).
`TelegramChannel`/`EmailChannel` are interfaces: `send()` raises
`NotConfiguredError` without a `ChannelConfig` and `NotImplementedError`
with one — real delivery is Pi-gated later work.  No network code ships in
this package.

# Decision log + policy snapshots (SPR2-A7-06, ARCHITECTURE §9.1/§17/§18)

`evaluate_admission` stays a pure function. `monitoring/decisions.py` is the
**server-side substrate** for the deferred admin-API surfaces
(admin-ui/api/CONTRACT.md: `GET /api/v1/admission/decisions` "a decision
*store* would need its own task", `GET /api/v1/admission/policy` "no policy
store"; controlplane/README.md §4). It ships **no route, no engine wiring and
no live-policy mutation endpoint** — wiring is the gateway-after follow-up
task.

## Snapshot fingerprint (`snapshot_fingerprint(snapshot) -> str`)

64-char lowercase SHA-256 hex of a canonical JSON (`sort_keys`, compact
separators, `fingerprint_version: 1`) of **every** `ResourceSnapshot` input:
each `Reading` as `[status, value]`, trend/booleans/requested bitrate, active
streams as sorted `[bitrate_unknown, bitrate, is_direct_play]`, background
workloads as sorted kinds. **Stream and workload `label`s are excluded** —
they are not §9.1 inputs and may carry a private stream title (§12); a
digest of a low-entropy title would be dictionary-linkable, so titles never
enter it. Order of streams/workloads does not matter; `6000` and `6000.0`
digest equally. It is an equality/grouping token (same inputs → same digest),
not a secret. A test pins that every snapshot field is covered.

## Policy JSON seam (`policy_to_json` / `policy_from_json`, `monitoring/policy.py`)

Policy format v1: `{"format": "olympus-mons/admission-policy",
"format_version": 1, <every AdmissionPolicy field by name>}` — enums as
values, `network_reserve_kbps` `null` when disabled, `workload_priority` as
the ordered list of class values, thresholds as floats, caps as ints (equal
policies → identical documents → identical digests). `policy_from_json` is
strict and fail-closed: exact key set (unknown or missing keys refused —
nothing defaulted), JSON-native types (`bool` never accepted as a number),
and construction through `AdmissionPolicy` so every invariant, including the
§9.4 benchmark-evidence gate, applies. Errors: `AdmissionPolicyError`.
ADR-0004 unchanged (this is a model serialization, not a transport).

## Store contract (`DecisionStore` + `PolicySnapshotStore`, `decision-schema` v1)

ONE dedicated SQLite database (deployer chooses the path; NOT the
notification DB) shared by both store classes:

```
schema_version   (schema TEXT CHECK = 'decision-schema', version INTEGER PK CHECK = 1, applied_at TEXT)
policy_snapshots (policy_version INTEGER PK >= 1, format_version INTEGER = 1,
                  policy_json TEXT  -- canonical policy-format-v1 JSON,
                  policy_digest TEXT -- sha256 hex of policy_json,
                  changed_by TEXT, change_reason TEXT, created_at TEXT)
                  + triggers policy_snapshots_no_update / _no_delete / _no_replace
                    (append-only: UPDATE, DELETE, and any INSERT of an existing
                    version — REPLACE / INSERT OR REPLACE skip DELETE triggers,
                    so _no_replace aborts them; UPSERT hits _no_update/_no_replace)
decisions        (id INTEGER PK, decision_id TEXT UNIQUE, outcome TEXT IN (allow,
                  allow_with_warning, temporarily_reject), policy_profile TEXT,
                  policy_version INTEGER NULL REFERENCES policy_snapshots,
                  reason_codes TEXT -- JSON array of codes, snapshot_fingerprint TEXT(64),
                  created_at TEXT, acknowledged_by TEXT NULL, acknowledged_at TEXT NULL)
                  + index idx_decisions_outcome_profile
audit_events     (id, occurred_at, actor, category, subject NULL, event, details JSON)
```

**Frozen v1 semantics.** Timestamps are timezone-aware ISO-8601 UTC (naive
input refused). `decision_id` is opaque (`dec_` + 32 hex from
`secrets.token_hex`) — clients must not parse it. `policy_profile` is a token
(`[a-z0-9_.-]`, 1–64, today `default_conservative_9_4` as served by the
evaluate route). `reason_codes` are **validated against** the stable §9.1
reason-code vocabulary above (`ADMISSION_REASON_CODES`; tests pin parity with
this README and with the codes the live engine emits): lowercase tokens of at
most 64 chars — every INPUT code is checked, and free text, oversized or
unknown codes are refused before any write (F-3, SPR2-A8-21). **Column
meaning: distinct reason codes, first-seen order; counts are not stored — the
snapshot fingerprint identifies the inputs** (N-1, SPR2-A8-25: the engine
repeats `metric_unknown` per unknown-bitrate stream and
`background_workload_active` per workload, uncapped, so the stored list is
de-duplicated and therefore ≤ 30 entries by construction; the
`DECISION_MAX_REASON_CODES` = 64 bound and distinctness are kept as
defensive checks on the stored list, enforced on read). **Only codes are persisted, never `Reason.detail` text** (a test
scans the raw DB file for private strings). `acknowledged_by`/`_at` are set
together or not at all. `policy_version` (optional) must name an existing
snapshot. Any change to these columns or meanings is a new schema version
(migrations are a serialized surface).

**Open contract** (parity with `NotificationStore` N1/N2/F-6): every refused
open raises `DecisionSchemaError` with **zero writes** (sha256-identical
file, stable repeated opens): a `schema_version` naming another schema or
version; any table/view/trigger/index that is not a decision-schema object
(so a notification DB is refused here and a decision DB is refused by
`NotificationStore`); an own-named table with a foreign column set; **any
own-named object whose stored DDL (`sqlite_master.sql`, normalized only by
dropping `IF NOT EXISTS` and collapsing whitespace) differs from the shipped
DDL** — a gutted trigger body or a table stripped of its CHECK/UNIQUE
constraints is refused (F-2, SPR2-A8-21); a file that is not SQLite. Only an empty DB or an interrupted v1 init whose objects
all match receives the atomic recovery DDL. Mutations run in `BEGIN
IMMEDIATE` and return the state just committed (F-6); corrupt persisted rows
(bad JSON, unknown outcome, half an ack, tampered policy digest) raise
`DecisionValidationError` on read (F-1).

```python
from monitoring import DecisionStore, PolicySnapshotStore, evaluate_admission

decisions = DecisionStore("path/to/decisions.sqlite3", authorized_actors=("admin",))
policies = PolicySnapshotStore("path/to/decisions.sqlite3", authorized_actors=("admin",))

snap, created = policies.append(policy, changed_by="admin",
                                change_reason="weekly review §18")   # (PolicySnapshot, bool)
decision = evaluate_admission(snapshot, policy)
record = decisions.record(decision, snapshot=snapshot,
                          policy_profile="default_conservative_9_4",
                          actor="admission-engine",
                          policy_version=snap.policy_version)        # optional link
decisions.get(record.decision_id)
decisions.list_recent(outcome=..., policy_profile=..., acknowledged=..., limit=50)
decisions.ack(record.decision_id, actor="admin")                     # authorized only
policies.latest(); policies.get(1); policies.list(limit=50)
decisions.events(subject=record.decision_id, category=..., limit=100)
```

| Operation | Authorization | Behaviour |
| --- | --- | --- |
| `record` | non-empty service actor (attribution only, like `emit`) | validates everything before writing; unknown `policy_version` refused (nothing written); audited `decision_recorded` |
| `ack` | `authorized_actors` (exact match) | sets both stamps; repeat = audited `decision_ack_noop` (first stamps kept); unauthorized → `DecisionPermissionError`, unknown id → `DecisionNotFound`, both audited `decision_ack_refused` with `subject=NULL` + id in details (F-4 style) |
| `list_recent` | read | newest recorded first; filters AND-combined; default 50, hard max 500 (`DECISION_LIST_MAX_LIMIT`; above it → `DecisionValidationError`, never silently clamped) |
| `append` | `changed_by` ∈ `authorized_actors` | next `policy_version` (1, 2, …); identical to the LATEST digest → audited `policy_snapshot_unchanged`, `created=False`; reverting to an older policy appends a new version; refusals audited `policy_snapshot_refused` |
| update/delete/activate | — | **do not exist** (no API; DB triggers abort UPDATE, DELETE and REPLACE/re-INSERT of an existing version). Which policy is *live* stays a separate, owner-approved surface |

**Contract for the API-wiring follow-up (CONTRACT.md rows now have a
substrate):** `GET /api/v1/admission/decisions` → `list_recent(...)` serving
`DecisionRecord.to_dict()` (`decision_id, outcome, policy_profile,
policy_version, reason_codes, snapshot_fingerprint, created_at, acknowledged,
acknowledged_by, acknowledged_at`; query params map 1:1 to the filters; limit
above 500 → 422); `GET /api/v1/admission/decisions/{id}` → `get`;
`POST /api/v1/admission/decisions/{id}/ack` → `ack` with the authenticated
admin as actor (behind the auth gateway); `GET /api/v1/admission/policy` →
`latest().to_dict()` (`policy_version, format_version, policy` (the v1
document), `policy_digest, changed_by, change_reason, created_at`) and
`/policy/versions` → `list`. The evaluate route records decisions only once
that wiring task decides it (it is pure today). Error mapping suggestion:
`*NotFound` → 404, `DecisionPermissionError` → 403,
`DecisionValidationError` → 422, `DecisionSchemaError` → 503 (store
unavailable, fail closed).

## Running the tests

From the repository root, under either dev runtime (system Python 3.14.x or
the DSH-bundled Python 3.12.x):

```
python -m unittest discover -s tests/monitoring -v
```
