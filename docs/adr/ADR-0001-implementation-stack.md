# ADR-0001 — Implementation stack for the Olympus Mons platform

- **Status:** Accepted by A0 (development-start decision) — flagged for owner review before any
  deployment (AGENT_SYSTEM §5 step 9)
- **Date:** 2026-12-20
- **Deciders:** A0 Lead Orchestrator

## Context

docs/OLYMPUS_MONs_ARCHITECTURE.md fixes the target platform (Raspberry Pi 5, 8 GB, Debian 13
Trixie, ARM64) but deliberately does not prescribe an implementation language. The platform needs a
control plane that manages drives, mounts, identity and resources — operations that require
host-level authority (mount, udev, SMART) — plus integrated third-party applications and an admin UI.

The current development host is a Windows machine without Docker and without network access to the
target Pi (see docs/STATUS.md), so the core must be developed and unit-tested host-agnostically.

## Decision

1. **Control plane = Python 3 (≥ 3.11), deployed as a host systemd service, not containerized.**
   Rationale: mount/udev/SMART control requires real host authority; containerizing it would need
   dangerous privileges and contradicts ARCHITECTURE §14 ("no privileged containers unless
   explicitly justified"). Python runs natively on ARM64 Debian 13 (system Python 3.13) and has
   first-class system tooling (subprocess, sqlite3).
2. **Core libraries use the standard library only for the first milestones** (registry = `sqlite3`,
   device probing = `subprocess` + `lsblk`/`blkid` JSON). All OS-specific behavior sits behind
   adapter interfaces so logic is unit-testable on any host.
3. **Tests = Python stdlib `unittest`**, fixture-driven. Runs on the dev host (Windows) and the Pi.
   Target-device tests are separate and may never be substituted by dev-host results.
4. **Admin UI = TypeScript + Vite** under `admin-ui/`; framework choice deferred to its Phase 5
   task with its own ADR. The UI consumes the control-plane HTTP API only.
5. **Media and Backup applications = Docker Compose files authored in this repo** (ARM64-verified
   images), executed only on the Pi. The dev host has no Docker, so compose changes are reviewed,
   not executed, until target validation.
6. **Control-plane HTTP API** is exposed for the admin UI; framework decided in the Phase 5 task
   (candidate: FastAPI). No secrets in code or repo (ARCHITECTURE §14).

## Alternatives considered

- **Node.js/TypeScript control plane:** single language with the UI, but weaker ergonomics for
  system/mount tooling and no advantage for a service that must manipulate block devices.
- **Go control plane:** strong ARM64 story and static binaries, but slower to iterate for an
  owner-maintained home project.
- **Containerized control plane:** rejected — privileged containers contradict the security model.

## Consequences

- The storage manager runs on the host: its blast radius is the host. All destructive paths are R3
  and owner-gated; the code defaults to read-only/no-op behavior.
- The Pi's Python (3.13) is the feature floor; the dev host may run newer Python for tests, but
  features must not depend on API surfaces newer than 3.11.
- Docker is required only at target validation (Pi), not for library development.
