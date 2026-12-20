# ADR-0004 — Control-plane exposure: Unix domain socket; cross-group port allocation

- **Status:** Accepted by A0 (remediation decision for SPR2-A0-02 F-1 HIGH) — flagged for owner review
- **Date:** 2026-12-20
- **Deciders:** A0 Lead Orchestrator

## Context

SPR2-A8-04 rejected the platform group (F-1, HIGH): the Caddy container cannot reach a
host-loopback-bound control plane (`host.docker.internal` resolves to the bridge gateway, not host
loopback; a loopback-published port DNAT-loops into Caddy itself), and port 8080 is triple-claimed
(Caddy entry, controlplane README default, qBittorrent WebUI default). The control plane MUST run on
the host (ADR-0001 — it needs mount/udev authority), so containerizing it is not an option.

## Decision

1. **The control-plane API is exposed to the gateway over a Unix domain socket — no TCP port.**
   - Deployment run form: `uvicorn controlplane.app:create_app --factory --uds <RUNTIME_DIR>/controlplane.sock`
     (the app exposes `create_app` as a factory; corrected run-form per SPR2-A0-02 recovery — the
     originally drafted `--uds … controlplane.app:app` form would not import). Dev/loopback TCP
     remains available for development only.
   - Caddy proxies via `reverse_proxy unix/<socket-path>`; the socket DIRECTORY is bind-mounted into
     the Caddy container (connection requires write permission on the socket file — permission model
     documented at deployment; the platform validator enforces the mount's presence, rule
     `compose.expose.controlplane-socket`).
   - A Unix socket has no network exposure by construction: no port collisions, no LAN/Tailscale
     surface, no firewall implications. This is the least-exposure option consistent with ADR-0001.
2. **Cross-group port allocation table** (maintained in `platform/README.md`): 8080 = Caddy entry
   (loopback default), 2019 = Caddy admin (container-internal loopback), 5055 = Seerr standalone,
   8096 = Jellyfin (future), 22000/tcp+quic + 21027/udp = Syncthing, controlplane = **no TCP**
   (unix socket). Any new service claim must check the table.
3. `ENTRY_PORT` semantics: the Caddy ENTRY port only. The documented uvicorn TCP default in
   `controlplane/README.md` is annotated as development-only (ADR-0004 governs deployment).
4. Platform validator (F-2 ride-along): presence checks must parse ACTIVE lines only (comments
   stripped), compose headers matched tolerantly (not exact-string), and the evasion probes
   demonstrated by SPR2-A8-04 (commented-out security lines, `cap_add: # note` + extra cap) become
   permanent test cases.

## Consequences

- The Pi deployment runs uvicorn with `--uds`; systemd unit (Phase 1/2) carries the socket path.
- Socket-directory permissions become a deployment checklist item (who may connect).
- `host.docker.internal` reachability concerns disappear for the controlplane (no TCP path to
  protect); any future TCP service must claim a port from the allocation table and justify exposure.
