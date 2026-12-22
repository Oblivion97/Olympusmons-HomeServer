# Phase 11 / §17 Test Plan — performance and failure validation (A9)

**Status of this directory: PLAN — nothing in it has been executed on target
hardware.** Phase 11 runs on the actual Pi 5 and the actual drive, enclosure and
network setup (DEVELOPMENT_PLAN §14 preamble). This directory defines the
executable-ready plan the deployment phase executes; every executed-on-dev-host
fact it references is cited to an existing evidence record.

Owned by A9 Test & Release Engineer (task SPR2-A9-01). Authoring conventions
(evidence records, env records via `scripts/capture_env.py --out`, the
dev-host-never-Pi rule) live in [../../tests/README.md](../../tests/README.md).

sources: docs/OLYMPUS_MONs_DEVELOPMENT_PLAN.md §14 (test scenarios), §17
(milestones), §18 (operational checklists), §19 (definition of done);
docs/OLYMPUS_MONs_ARCHITECTURE.md §17 (acceptance criteria, 27 items —
extracted to the next `## ` heading, not a fixed line range), §9.5 (benchmark
capture list), §9.1–§9.4, §11.2–§11.4, §12; the module READMEs
(storage/backup/monitoring/media); docs/reviews/ (24 review-gate reports);
docs/evidence/ (dev-host test evidence, all ALREADY-VERIFIED items).

---

## 1. Status legend (used by every case and the traceability matrix)

| Status | Meaning | Who may flip it |
|---|---|---|
| **ALREADY-VERIFIED** | The check exists as an automated test or review gate and has passed on the dev host; the plan cites the exact evidence path. It is dev-host evidence only — it does NOT satisfy a target criterion. | A9, with a real evidence path |
| **PI-GATED** | Requires the physical Pi 5 (storage, thermal, network, power or container behavior). Not executed; stays "NOT EXECUTED — blocked on Pi access" until a Pi run with a paired env record exists (tests/README.md §1). | Execution on the Pi + evidence record |
| **TBD-BENCHMARK** | The pass/fail threshold is a number that must be measured, not guessed (ARCHITECTURE §9.5). The case defines the capture procedure; the gate value is filled from the measured data and becomes an ADR/owner decision. | Measurement + A7/A0 decision |
| **OWNER-DECISION** | The case involves destructive, safety- or policy-sensitive action that requires explicit owner approval before it may run (R3-adjacent), or a product choice the team must not make alone. | Owner, recorded in docs/STATUS.md approvals |

Rules:

1. Every case carries exactly one primary status. A case may be PI-GATED **and**
   TBD-BENCHMARK (execution needs the Pi; its gate value needs measurement) —
   the legend marks the combination explicitly.
2. A dev-host ALREADY-VERIFIED result is **never** presented as Pi evidence
   (tests/README.md §1 rule zero; AGENT_SYSTEM §2 rule 5).
3. No expected number appears anywhere in this plan except values that are
   already committed policy in code/docs and cited (e.g. the conservative
   default caps in monitoring/README.md "Policy shape" table). Where a number
   is needed and does not exist, the case says TBD-BENCHMARK.
4. Every executed case produces: one env record
   (`capture_env.py --out docs/evidence/<date>-<case-id>-env.json`), one
   verbatim output/log file, and a row appended to the case's results table.

## 2. Evidence-link conventions

* Repo citations use `path §N` (heading-anchored, drift-tolerant) or
  `path:line` when a stable line matters. Section numbers of living docs may
  drift; the heading name is authoritative.
* Evidence citations use the full repo-relative path
  (`docs/evidence/<file>`, `docs/reviews/<file>`) — every path in these files
  was verified to exist at authoring time (see traceability.md §Method).
* Result rows after execution: `| <date> | <case-id> | <status> | <evidence
  path> |` appended in the case's file; the traceability matrix's Status
  column is then updated by the executing agent — never by assumption.
* Test IDs are stable forever: `P11-<domain>-<nn>` (domains: `STREAM`,
  `MIXED`, `STOR`, `REC`). An ID is never reused for a different case.

## 3. The four documents

| File | Covers |
|---|---|
| [phase11-streaming.md](phase11-streaming.md) | §14 streaming + mixed-workload scenarios; §9.5 capture; admission-policy update loop |
| [phase11-storage.md](phase11-storage.md) | §14 storage scenarios: attach/absent/disconnect/eject/near-full/inode/RO/identity-swap |
| [phase11-backup-recovery.md](phase11-backup-recovery.md) | §14 recovery scenarios; DEVELOPMENT_PLAN §13 recovery gate; §16 checklist execution; §17 restore-test recording |
| [traceability.md](traceability.md) | EVERY ARCHITECTURE §17 criterion (27) + EVERY §14 scenario (32) → case IDs (40) → status; orphan-free |

## 4. What this plan deliberately does NOT do

* It does not execute anything (no service start, no mount, no eject, no
  restore — those are Pi-gated and partly R3).
* It does not invent benchmarks: stream counts, temperature limits, latency
  gates beyond the committed conservative policy defaults are TBD-BENCHMARK.
* It does not replace module unit tests: dev-host automated coverage is
  referenced, not duplicated (suite entry points:
  `tests/<tree>` per tests/README.md §5).
