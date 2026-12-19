# Olympus Mons — Home Server Platform

Self-hosted home-server platform for **Raspberry Pi 5 (8 GB, Debian 13 Trixie, ARM64)** with two
independent service domains — **Media Server** (discovery, requests, downloads, library, streaming)
and **Backup Server** (phone/PC backup, versioning, restore, verification) — over independently
managed storage volumes.

- Architecture baseline: [docs/OLYMPUS_MONs_ARCHITECTURE.md](docs/OLYMPUS_MONs_ARCHITECTURE.md)
- Development plan: [docs/OLYMPUS_MONs_DEVELOPMENT_PLAN.md](docs/OLYMPUS_MONs_DEVELOPMENT_PLAN.md)
- Agent development system: [docs/OLYMPUS_MONs_AGENT_SYSTEM.md](docs/OLYMPUS_MONs_AGENT_SYSTEM.md)
- Current status: [docs/STATUS.md](docs/STATUS.md)

> **Status:** pre-deployment development baseline. Hardware-gated acceptance criteria (Raspberry Pi
> discovery, mount behavior, ARM64 image validation, stream benchmarks) are **pending** until the
> target host is reachable — they are never assumed or claimed.

Development is executed by the agent team defined in [AGENTS.md](AGENTS.md).
