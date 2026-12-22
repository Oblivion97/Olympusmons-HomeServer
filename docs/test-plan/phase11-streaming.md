# Phase 11 — Streaming and mixed-workload test plan (A9)

**Status: PLAN — every case here is PI-GATED (the §14 preamble requires the
actual Pi 5, drive, enclosure and network); the gate VALUES of the admission
cases are additionally TBD-BENCHMARK until measured.** Nothing in this file has
been executed. Legend: [test-plan README.md §1](README.md#1-status-legend-used-by-every-case-and-the-traceability-matrix).

Sources: DEVELOPMENT_PLAN §14 "Streaming tests" + "Mixed-workload tests";
ARCHITECTURE §9.1–§9.5; monitoring/README.md ("Pi-measurement path",
"Policy shape", "Assumptions"); media/README.md §5, §10, §13.

Preconditions (all Pi-gated, from media/README.md §3 and §13, storage/README.md
§8–§11): Phase 2 container platform deployed; storage volumes mounted and
WriteGuard-verified; Jellyfin + *arr + qBittorrent stacks up; admission engine
wired to live telemetry (monitoring/README.md "Pi-measurement path" step 1–4).

Fixture media (prepared on the Pi before the runs; sizes are files to CREATE,
not expected results): a library of local 1080p and 4K files in codec/containers
known Direct-Play-compatible for the chosen clients (exact set is a
deployment-time choice — TBD-BENCHMARK input, chosen alongside the
P11-STREAM-01/07 media and captured per §2 below), plus a second
library for distinct-file tests.

## 1. Streaming scenarios (DEVELOPMENT_PLAN §14 "Streaming tests")

### P11-STREAM-01 — One 1080p Direct Play stream

* Steps: start one client on Ethernet (wired); play one 1080p file Direct Play
  for ≥ 30 min; capture per §9.5 (below); repeat over Wi-Fi; repeat over
  remote Tailscale (cross-ref P11-STREAM-06 for the network matrix).
* Measure (§9.5, all runs): number of streams; codec/resolution/bitrate; Direct
  Play vs transcode status; CPU %; RAM %; temperature + throttling flags;
  network throughput; disk throughput and latency; buffering events;
  concurrent download/backup rates.
* Pass gates: zero buffering events after warm-up; CPU and temperature below
  the configured warning thresholds (monitoring/README.md "Policy shape" —
  placeholders until §9.5 re-decides them); no admission refusal. Numbers
  TBD-BENCHMARK — this run PRODUCES the baseline.
* Status: PI-GATED + TBD-BENCHMARK (baseline producer).

### P11-STREAM-02 — Two simultaneous 1080p Direct Play streams

* Steps: two clients, distinct files, start staggered (30 s apart); same
  capture set as STREAM-01; run ≥ 60 min.
* Pass gates: both streams buffer-free; admission allows the second (policy
  default `max_concurrent_direct_play_streams=2` — monitoring/README.md "Policy
  shape"); thermal behavior recorded. TBD-BENCHMARK for the margins.
* Status: PI-GATED + TBD-BENCHMARK.

### P11-STREAM-03 — Third stream (conditional, gated)

* Steps: run ONLY if STREAM-02 passes with recorded headroom (DEVELOPMENT_PLAN
  §14: "Three streams only if earlier tests pass"). Attempt a third concurrent
  stream; expect EITHER an admission decision allowing it (only after §9.5
  evidence unlocks the cap — monitoring/README.md "Pi-measurement path" step 4:
  `requires_benchmark_evidence` must be False) OR a clean, explained refusal.
* Pass gates: whichever outcome occurs, it is the ENGINE's decision with a
  logged reason (monitoring "Fail-closed rules"; alert
  `playback_admission_rejected` fires on refusal — monitoring/README.md rule
  matrix). A silent accept or a crash is a failure.
* Status: PI-GATED + TBD-BENCHMARK + OWNER-DECISION (raising the cap beyond the
  committed conservative default is an owner decision on measured evidence).

### P11-STREAM-04 — Same movie to multiple clients

* Steps: same file, two (then, if STREAM-03 unlocked, three) clients.
* Rationale: verifies the read-path under shared-file load and that the
  inventory's file→drive mapping serves concurrent readers (storage/README.md
  §11 `locate()`).
* Pass gates: buffer-free; disk latency within measured envelope; no
  eject/guard interference. TBD-BENCHMARK.
* Status: PI-GATED + TBD-BENCHMARK.

### P11-STREAM-05 — Different movies from separate files

* Steps: distinct files (ideally distinct drives if >1 volume is deployed),
  concurrent clients.
* Pass gates: per-stream bandwidth sums within disk/network envelope; no
  cross-drive interference beyond measured expectations. TBD-BENCHMARK.
* Status: PI-GATED + TBD-BENCHMARK.

### P11-STREAM-06 — Network-path matrix (Ethernet / Wi-Fi / Tailscale)

* Steps: repeat STREAM-01 (and STREAM-02) across the three access paths;
  record per-path throughput and buffer events (§9.5 network throughput).
* Source: DEVELOPMENT_PLAN §14 "Local Ethernet, Wi-Fi and remote Tailscale
  playback".
* Pass gates: each path characterized; remote path may be slower — the gate is
  a DOCUMENTED profile per path, not equality. TBD-BENCHMARK.
* Status: PI-GATED + TBD-BENCHMARK.

### P11-STREAM-07 — 4K Direct Play (compatible media only)

* Steps: play a 4K file the client can Direct Play; isolate from other load.
* Source: §14 "Test compatible 4K Direct Play separately".
* Pass gates: characterized like STREAM-01; feeds the `media_is_4k` policy
  input (monitoring/README.md snapshot field; §9.4 4K rules). TBD-BENCHMARK.
* Status: PI-GATED + TBD-BENCHMARK.

### P11-STREAM-08 — Transcoding avoided or rejected when unsafe

* Steps: request a stream that would require software transcoding; verify the
  admission decision refuses (default `max_concurrent_transcode_streams=0`,
  monitoring/README.md "Policy shape"; remux counts as transcode until measured
  otherwise — "Assumptions") OR explicitly downgrades to a Direct-Play/low-bitrate
  option per §9.1 outcome list. Client must see a clear message, not a stall.
* Pass gates: refusal is logged with reason code (audit + alert
  `playback_admission_rejected`); no uncontrolled transcode starts; host
  metrics stay in envelope. Dev-host analogue ALREADY-VERIFIED: the decision
  logic and its fail-closed rules are unit-tested (tests/monitoring — see
  traceability.md §1 "Streaming and downloads" row F1) — the RUNTIME behavior
  on the Pi is the gate here.
* Status: PI-GATED.

### P11-STREAM-09 — Stream while downloading (mixed #1)

* Steps: sustained active download (qBittorrent, real media) + one active
  stream; observe throttling integration (media/README.md §6 interface —
  executor is a later Phase 9/11 task) and the §9.2 protection: the existing
  stream is never terminated by download pressure.
* Pass gates: stream buffer-free (or degraded exactly per policy warning);
  download throttles down; `download_paused` alert reachable
  (monitoring/README.md rule matrix); disk I/O captured (§9.5).
* Source: §14 "Stream while downloading"; ARCHITECTURE §8.3, §9.2.
* Status: PI-GATED + TBD-BENCHMARK.

### P11-STREAM-10 — Stream while phone backup runs (mixed #2)

* Steps: active stream + Syncthing phone sync in progress (backup/README.md §5
  versioning; device-side send-only per A8-09 §5 evidence).
* Pass gates: stream unaffected beyond measured margin; backup writes honor
  the §9.2 gate `backup_throttling_permitted`; no eject/no guard event.
* Status: PI-GATED + TBD-BENCHMARK.

### P11-STREAM-11 — Stream while PC backup runs (mixed #3)

* Steps: active stream + PC backup client pushing a large change set.
* Pass gates: as MIX-2, with SMB transport (backup/README.md §5 "SMB is a
  transport" caveat — Samba write rate is part of the capture).
* Status: PI-GATED + TBD-BENCHMARK.

### P11-STREAM-12 — Stream during metadata scan (mixed #4)

* Steps: trigger a library/dependency scan (media *arr scan; storage inventory
  scan) during active playback.
* Pass gates: scan defers or slows under load (§9.3 workload priority —
  monitoring/README.md "Workload priority"); playback unaffected; both
  complete.
* Status: PI-GATED + TBD-BENCHMARK.

### P11-STREAM-13 — Multiple downloads, no streams (mixed #5)

* Steps: several parallel downloads with zero active streams; verify admission
  is idle-tolerant and downloads may use full allowed bandwidth; disk + network
  capture for the capacity model.
* Status: PI-GATED + TBD-BENCHMARK.

### P11-STREAM-14 — Sustained download + disk I/O monitoring soak (mixed #6)

* Steps: ≥ 24 h sustained download/load soak; continuous metrics capture
  (monitoring §12 host metrics); watch for thermal drift, memory growth,
  staleness alerts.
* Pass gates: no unrecovered degradation; alert rules that fire during the soak
  are the DOCUMENTED set; `telemetry_stale` never fires spuriously
  (monitoring/README.md rule matrix).
* Status: PI-GATED + TBD-BENCHMARK.

## 2. §9.5 capture procedure (applies to every case above)

1. Start the capture with the env record:
   `python scripts/capture_env.py --out docs/evidence/<date>-<case-id>-env.json`
   (tests/README.md §3 — UTF-8, no shell redirection).
2. Record per run, per client (§9.5 list, verbatim): number of streams; codec,
   resolution, bitrate, Direct Play/transcode status; CPU and RAM use;
   temperature/throttling; network throughput; disk throughput and latency;
   buffering events; concurrent download and backup rates.
3. Sources of the numbers: the monitoring stack's telemetry export (§12
   metrics) plus client-side playback stats; store raw exports in
   `docs/evidence/<date>-<case-id>-*.log|csv`.
4. End the run with the admission decision log excerpt (every decision carries
   its reason — DEVELOPMENT_PLAN §12 acceptance gate).
5. Repeat runs are individually numbered (`-run1`, `-run2`); a gate value is
   set from the MEDIAN of ≥ 3 runs, never from one run and never from
   internet estimates (§9.5: "Do not use generic internet estimates as
   production guarantees").

## 3. The policy update loop (results → admission policy)

1. After the suite: A9 compiles the measured table into a benchmark report
   (Phase 11 deliverable "Measured stream capacity" — §14 deliverables).
2. A7 + A0 decide the new `AdmissionPolicy` values (caps, thresholds,
   `network_reserve_kbps`) from that report; the change is an ADR + code change
   with `requires_benchmark_evidence=False` (monitoring/README.md "Pi-measurement
   path" step 4). Generic estimates must not clear the flag.
3. The known-limitations list and go-live recommendation (§14 deliverables) are
   produced by A9 from the same data and reviewed by A8.
4. The updated policy's unit tests (tests/monitoring) are updated in the same
   change — dev-host tests keep guarding the logic; the Pi evidence stays the
   gate for the VALUES.
