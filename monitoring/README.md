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

## Running the tests

From the repository root, under either dev runtime (system Python 3.14.x or
the DSH-bundled Python 3.12.x):

```
python -m unittest discover -s tests/monitoring -v
```
