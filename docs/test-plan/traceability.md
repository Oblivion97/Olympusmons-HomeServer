# Traceability — ARCHITECTURE §17 criteria + DEVELOPMENT_PLAN §14 scenarios → cases (A9)

Every row cites a case ID (defined in the three plan files) and a status. A
case is not a claim: statuses follow the legend in
[README.md §1](README.md#1-status-legend-used-by-every-case-and-the-traceability-matrix).
**ALREADY-VERIFIED always means "on the dev host, with cited evidence" — it
never satisfies a target criterion by itself.**

Statuses at authoring time (branch `task/SPR2-A9-02`): 27 §17 acceptance
items → 40 cases; 32 §14 scenarios → 39 of those cases (P11-REC-12 closes the
R5 §17 item; §14 has no alert-delivery scenario — see §3 below).
ALREADY-VERIFIED (evidence-cited) / PI-GATED / TBD-BENCHMARK / OWNER-DECISION.
Combination rule: a case may be PI-GATED + TBD-BENCHMARK (+ OWNER-DECISION for
its destructive step).

## Method (how citations were verified)

1. Every §17 bullet and §14 scenario below was extracted from the committed
   docs on this branch **by section boundaries, not fixed line numbers**:
   §17 = ARCHITECTURE heading line 807 up to the next `## ` heading (§18 at
   line 854) — 27 bullets (Storage 8, Users 4, Streaming 5, Backup 5,
   Reliability & security 5); §14 = DEVELOPMENT_PLAN heading line 341 up to
   the next `## ` heading (§15 at line 392) — 32 bullets. Both counts were
   then cross-checked against the review count (SPR2-A8-14 §"What was run"
   item 1) and the bullet list re-read line by line; nothing paraphrased into
   existence.
2. Every case ID referenced below exists in one of the three plan files with
   steps, expected results traced to module contracts, and a status.
3. Every evidence path cited in this directory was resolved on this branch
   (`git ls-files` / file read) at authoring time: 24 review reports under
   docs/reviews/, 136 evidence files under docs/evidence/, storage/README.md
   §§2–13, backup/README.md §§5–17, monitoring/README.md (policy shape,
   Pi-measurement path, rule matrix), media/README.md §§3–13,
   tests/README.md §§1–5.
4. Orphan check: the two tables below enumerate the SOURCES completely (27
   §17 rows in §1, 32 §14 rows in §2); every source row names ≥ 1 case ID or
   an explicit OWNER-DECISION/untestable reason. No scenario is silently
   dropped.

## 1. ARCHITECTURE §17 acceptance criteria → cases

### Storage (§17 "Storage", 8 items)

| # | §17 criterion (abridged) | Case ID(s) | Status at authoring |
|---|---|---|---|
| S1 | New drive detected/displayed without automatic formatting | P11-STOR-01, P11-STOR-13 | PI-GATED (logic ALREADY-VERIFIED: tests/storage; SPR1-A8-01..03) |
| S2 | Existing data not modified during discovery | P11-STOR-13 | PI-GATED (zero-write contracts ALREADY-VERIFIED: SPR1-A8-03, SPR2-A8-01) |
| S3 | Admin can allocate capacity to Media/Backup/Unallocated | P11-STOR-14 | PI-GATED (allocation invariant ALREADY-VERIFIED: tests/storage §5) — UI surface Phase 5+ |
| S4 | Admin can search movie/file → identify physical drive | P11-STREAM-04 (shared-read path) + inventory `locate()` contract | PI-GATED (locate identity rule ALREADY-VERIFIED: tests/storage, storage/README.md §11; the §7.7 Explorer UI is Phase 5, so the end-to-end search is PI-GATED there) |
| S5 | Drive with active reads/writes cannot be ejected | P11-STOR-06, P11-STOR-07 | PI-GATED (coordinator refusals ALREADY-VERIFIED: tests/storage §9; SPR2-A8-01/02) |
| S6 | Safe eject performs final checks, confirms unmount | P11-STOR-07 success variant + §18 "Before ejecting a drive" checklist | PI-GATED (unmount itself is the Pi-gated host service — storage/README.md §9) |
| S7 | Unexpected removal never falls back to root storage | P11-STOR-03, P11-STOR-05, P11-STOR-11 | PI-GATED (write-guard root-fallback refusal ALREADY-VERIFIED: tests/storage §7) |
| S8 | Migration verifies copied data before source deletion | P11-STOR-12 | PI-GATED + OWNER-DECISION (deletion token; preflight ALREADY-VERIFIED: tests/storage §10) |

### Users (§17 "Users", 4 items)

| # | §17 criterion | Case ID(s) | Status at authoring |
|---|---|---|---|
| U1 | Media and Backup permissions independently enforced | P11-REC-06 (backup side), P11-REC-10 (surface side) | PI-GATED (identity 64-subset sweep ALREADY-VERIFIED: tests/backup doc-contract suite; SPR1-A8-05) |
| U2 | General users cannot access admin applications | P11-REC-10 | PI-GATED (authoring guarantees ALREADY-VERIFIED: SPR1-A8-08/09, SPR2-A8-0x admin-UI gates) |
| U3 | User cannot access another user's private backup | P11-REC-10 + backup/README.md §5 (per-user areas, guest-impossible probes) | PI-GATED (mutation-probe evidence ALREADY-VERIFIED: SPR1-A8-09 §4) |
| U4 | Sensitive actions recorded in audit logs | P11-STOR-06/07 (eject audits), P11-STOR-12 (migration audit) | PI-GATED (audit emission contracts ALREADY-VERIFIED: tests/storage, tests/monitoring; monitoring/README.md emission wiring) |

### Streaming and downloads (§17, 5 items)

| # | §17 criterion | Case ID(s) | Status at authoring |
|---|---|---|---|
| F1 | New stream admission checks resources | P11-STREAM-01/02/03, P11-STREAM-08 | PI-GATED + TBD-BENCHMARK (decision logic + fail-closed rules ALREADY-VERIFIED: tests/monitoring) |
| F2 | Existing streams protected from download pressure | P11-STREAM-09..12 | PI-GATED + TBD-BENCHMARK (§9.2 engine logic ALREADY-VERIFIED: tests/monitoring) |
| F3 | Downloads pause when storage reserve threatened | P11-STOR-08 | PI-GATED (threshold behavior ALREADY-VERIFIED: tests/storage §6; alert contract: tests/monitoring) |
| F4 | Stream capacity benchmarked and documented | P11-STREAM-01..07 + §9.5 procedure | PI-GATED + TBD-BENCHMARK (this case PRODUCES the number) |
| F5 | Direct Play and transcoding distinguished | P11-STREAM-07/08 | PI-GATED (remux-counts-as-transcode is the committed conservative reading — monitoring/README.md "Assumptions") |

### Backup and recovery (§17, 5 items)

| # | §17 criterion | Case ID(s) | Status at authoring |
|---|---|---|---|
| B1 | A file can be backed up and restored | P11-REC-06 | PI-GATED (versioning/receive-only model ALREADY-VERIFIED: tests/backup; SPR1-A8-09 §5) |
| B2 | Version history works | P11-REC-06 | PI-GATED (same evidence) |
| B3 | Config and databases restorable on replacement host | P11-REC-07 (§16 skeleton rows 1–9) | PI-GATED (RestorePlan ordering ALREADY-VERIFIED: tests/backup; backup/README.md §15/§16) |
| B4 | A restore test is performed and recorded | P11-REC-08 (§16 row 10) | PI-GATED (recurs monthly per §18) |
| B5 | Missing drive produces a clear degraded state | P11-REC-09, P11-STOR-03/04 | PI-GATED (degradation contracts ALREADY-VERIFIED: tests/storage §7; alert matrix: tests/monitoring) |

### Reliability and security (§17, 5 items)

| # | §17 criterion | Case ID(s) | Status at authoring |
|---|---|---|---|
| R1 | Application failure does not stop the other server | P11-REC-01 | PI-GATED (isolation authoring ALREADY-VERIFIED: SPR1-A8-08/09) |
| R2 | Reboot recovery checks storage identity | P11-REC-03, P11-STOR-01 | PI-GATED (identity + boot-order contracts ALREADY-VERIFIED: tests/storage §2/§4/§9; §11.4 skeleton) |
| R3 | No public administrative endpoint | P11-REC-10 | PI-GATED (authoring posture ALREADY-VERIFIED: SPR1-A8-08/09, admin-UI gates) |
| R4 | Secrets not committed to source control | P11-REC-11 | **ALREADY-VERIFIED + re-confirmation gate at Phase 12** (per README §1 combination rule: the dev-host scan is the criterion's whole content for a repo-hygiene check — evidence: SPR1-A8-08 §1, SPR1-A8-09 §1, SecretHygieneTests — and the case mandates a pre-go-live re-run per DEVELOPMENT_PLAN §15 "Remove temporary credentials") |
| R5 | Health alerts are delivered and visible | P11-REC-12 | PI-GATED (emitters/store/redaction ALREADY-VERIFIED: tests/monitoring; delivery + visibility on the admin surface is the Pi run) |

## 2. DEVELOPMENT_PLAN §14 scenarios → cases

### Streaming tests (§14, 8 scenarios)

| # | §14 scenario | Case ID(s) | Status |
|---|---|---|---|
| S14-S1 | One 1080p Direct Play stream | P11-STREAM-01 | PI-GATED + TBD-BENCHMARK |
| S14-S2 | Two simultaneous 1080p Direct Play streams | P11-STREAM-02 | PI-GATED + TBD-BENCHMARK |
| S14-S3 | Three streams only if earlier tests pass | P11-STREAM-03 | PI-GATED + TBD-BENCHMARK + OWNER-DECISION |
| S14-S4 | Same movie to multiple clients | P11-STREAM-04 | PI-GATED + TBD-BENCHMARK |
| S14-S5 | Different movies from separate files | P11-STREAM-05 | PI-GATED + TBD-BENCHMARK |
| S14-S6 | Ethernet, Wi-Fi, remote Tailscale playback | P11-STREAM-06 | PI-GATED + TBD-BENCHMARK |
| S14-S7 | Compatible 4K Direct Play separately | P11-STREAM-07 | PI-GATED + TBD-BENCHMARK |
| S14-S8 | Transcoding avoided or rejected when unsafe | P11-STREAM-08 | PI-GATED |

### Mixed-workload tests (§14, 6 scenarios)

| # | §14 scenario | Case ID(s) | Status |
|---|---|---|---|
| S14-M1 | Stream while downloading | P11-STREAM-09 | PI-GATED + TBD-BENCHMARK |
| S14-M2 | Stream while phone backup runs | P11-STREAM-10 | PI-GATED + TBD-BENCHMARK |
| S14-M3 | Stream while PC backup runs | P11-STREAM-11 | PI-GATED + TBD-BENCHMARK |
| S14-M4 | Stream during metadata scan | P11-STREAM-12 | PI-GATED + TBD-BENCHMARK |
| S14-M5 | Multiple downloads, no active streams | P11-STREAM-13 | PI-GATED + TBD-BENCHMARK |
| S14-M6 | Sustained download + disk I/O monitoring | P11-STREAM-14 | PI-GATED + TBD-BENCHMARK |

### Storage tests (§14, 11 scenarios)

| # | §14 scenario | Case ID(s) | Status |
|---|---|---|---|
| S14-D1 | Drive connected at boot | P11-STOR-01 | PI-GATED |
| S14-D2 | Drive connected after boot | P11-STOR-02 | PI-GATED |
| S14-D3 | Drive absent at boot | P11-STOR-03 | PI-GATED |
| S14-D4 | Unexpected disconnect during idle | P11-STOR-04 | PI-GATED |
| S14-D5 | Unexpected disconnect during download | P11-STOR-05 | PI-GATED |
| S14-D6 | Attempt eject during playback | P11-STOR-06 | PI-GATED |
| S14-D7 | Attempt eject during backup write | P11-STOR-07 | PI-GATED |
| S14-D8 | Drive nearly full | P11-STOR-08 | PI-GATED |
| S14-D9 | Inode exhaustion simulation where safe | P11-STOR-09 | OWNER-DECISION + PI-GATED |
| S14-D10 | Filesystem read-only/error state simulation | P11-STOR-10 | PI-GATED (method may add OWNER-DECISION) |
| S14-D11 | Same mount path, different device identity | P11-STOR-11 | PI-GATED (unit-level ALREADY-VERIFIED: `test_same_path_different_device_refused`) |

### Recovery tests (§14, 7 scenarios)

| # | §14 scenario | Case ID(s) | Status |
|---|---|---|---|
| S14-R1 | Container crash and restart | P11-REC-01 | PI-GATED |
| S14-R2 | Database backup and restore | P11-REC-02 | PI-GATED |
| S14-R3 | Host reboot | P11-REC-03 | PI-GATED |
| S14-R4 | Power interruption only in a controlled environment | P11-REC-04 | OWNER-DECISION + PI-GATED |
| S14-R5 | File migration interruption | P11-REC-05 | PI-GATED (+ OWNER-DECISION if deletion exercised) |
| S14-R6 | Backup restore | P11-REC-06 | PI-GATED |
| S14-R7 | Replacement-host recovery rehearsal | P11-REC-07 (+ P11-REC-08 record) | PI-GATED (+ OWNER-DECISION: replacement host) |

## 3. §14 deliverables and §18 checklist linkage (completeness side-channels)

| §14 deliverable | Produced by |
|---|---|
| Test report | A9 compilation of all case result tables after the Pi suite |
| Measured stream capacity | P11-STREAM-01..07 medians (§9.5 capture) |
| Known limitations | failed/blocked cases + monitoring/README.md "Assumptions" review |
| Updated resource thresholds | §3 policy update loop in phase11-streaming.md (A7+owner; ADR) |
| Go-live recommendation | A9 synthesis → A0/owner decision (DEVELOPMENT_PLAN §15 gate) |

| §18 checklist | Exercised by |
|---|---|
| Before adding a drive (6 items) | P11-STOR-01/02 observation script; P11-STOR-14 |
| Before ejecting a drive (9 items) | P11-STOR-07 successful variant |
| Before updating services (7 items) | deployment-phase update rehearsal (Phase 12 §15 handover; not a Phase 11 case — cross-referenced here for traceability) |
| Weekly operations (6 items) | operational cadence post go-live; alert freshness checks exercised by P11-STREAM-14 soak |
| Monthly operations (6 items) | P11-REC-08 recurrence (sample restore) + benchmark/threshold review |

§18 checklists are operational cadence, not Phase 11 test cases; they are
listed here so no governance item is orphaned, with their honest status:
pre-go-live items (adding/ejecting) are exercised BY the Phase 11 cases above;
post-go-live cadence (weekly/monthly) is PI-GATED with the platform.

## 4. §17 items that are NOT Phase 11 test cases (honest non-coverage)

* §17 "Users" items U1–U4 are enforced by the identity/authorization layer and
  verified at that layer on the dev host; Phase 11 verifies their RUNTIME
  surface only (via P11-REC-06/10). No separate Phase 11 case exists for the
  enforcement logic itself — that would duplicate tests/identity + the 64-subset
  sweep (ALREADY-VERIFIED evidence cited in the rows above).
* §17 "Storage" S3/S4 have UI surfaces (Phase 5+, admin command center) that
  do not exist yet; Phase 11 verifies the storage-layer behavior; the UI-level
  acceptance becomes testable in the Phase 5+ validation and is marked
  PI-GATED there, not here.
* ARCHITECTURE §9.5's benchmark list is captured as the PROCEDURE in
  phase11-streaming.md §2 rather than as a separate case — it is the shared
  measurement method of STREAM-01..14.
* §17 Reliability/security R5 ("Health alerts are delivered and visible") HAS
  a dedicated case — P11-REC-12 (phase11-backup-recovery.md) — added in the
  SPR2-A9-02 fix-forward; it is not in §14's scenario list (no §14 scenario
  asks for alert delivery), which is why §2 below counts 32 scenarios mapping
  to 39 cases while §17 counts 27 items mapping to 40.

No §17 item and no §14 scenario is left unmapped. Every mapped item's current
status is one of the four legend values; none is claimed executed.
