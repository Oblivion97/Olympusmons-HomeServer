# Changelog

All notable changes to the Olympus Mons platform. Format: milestone-tagged entries per ADR-0002
release discipline; full history in `git log`.

## [v0.8-authoring-complete] — 2026-12-22
Authoring-phase milestone (Pi-free work): 10 modules, 1,530→1,900+ tests, 31 review gates at tag
time (see docs/STATUS.md for the live board).

## [v0.7-phase10-groundwork] — 2026-12-21
- Control-plane notifications API: redacted-audience list, default-off ack/resolve (ADR-0005)
- Recovery manifest / restore-plan model (§11.3, fail-closed completeness, no-secret-values invariant)
- Session store + audited revocation (§6); AlertsView wired to live API

## [v0.6-sprint2-wave3] — 2026-12-20
- Alert/notification center: 20-rule §12 matrix, dedicated store, audience redaction
- Platform validator hardening (flow caps, block-scoped unix check, style normalization)
- admin-UI doc/error-map pass

## [v0.5-sprint2] — 2026-12-20
- Storage safe-operations core: dependency registry, eject coordinator, migration preflight
  (no destructive capability; authorization is data-only)
- File-to-drive inventory model (§7.6) + allocation quirk fix
- admin-UI wired to live control-plane API; Caddy platform group with unix-socket exposure
  (ADR-0004) after a REJECT→recovery→approve cycle

## [v0.4-phase5-groundwork] — 2026-12-20
- Read-only control-plane HTTP API (FastAPI, route-safety enforced, ADR-0003)
- admin-UI scaffold (Svelte 5, contract-mirrored, mock adapter)

## [v0.3-sprint1-baseline] — 2026-12-20
- Media + backup service groups (ARM64-pinned compose; guest-impossible Samba; fail-closed
  retention with token-guarded prune actions)
- Evidence convention + admission-policy + identity cores

## [v0.2-sprint1-core] — 2026-12-20
- Storage foundation (identity keys, registry v1, mount/write guard, thresholds, allocation)
- Identity & authorization core (verbatim §6 matrices, explicit auditable grants)
- Multi-resource admission policy; test-evidence convention

## [v0.1-m2-storage] — 2026-12-20
- Storage foundation, software track: 3 tasks, 3 A8 review gates, 183→315 tests

## Baseline — 2026-12-20
- Planning docs (ARCHITECTURE/DEVELOPMENT_PLAN/AGENT_SYSTEM) + agent-system installation
  (A0–A9 roles, templates, workflows, STATUS board)

---
Method note: this project follows the AGENT_SYSTEM review discipline — every integration above is
backed by an independent A8 review report in docs/reviews/ and machine-generated evidence records
in docs/evidence/. Deployment-phase changes will be recorded here as they pass Pi target
validation (never before).
