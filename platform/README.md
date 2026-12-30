# platform/ — Reverse proxy + platform group (SPR2-A0-02)

Caddy 2.11.9-alpine as the platform group's unified entry point
(ARCHITECTURE §5 "Reverse proxy — unified entry point and routing —
LAN/Tailscale only"). This is **AUTHORING ONLY (risk class R1)**: nothing here
has been deployed or executed, the Caddy binary is absent on the dev host, and
deployment is a separate, Pi-gated, owner-approved task. Target behaviour
claims are **pending — Pi-gated** (AGENT_SYSTEM §2 rule 5).

**Remediation context (2026-12-20):** SPR2-A8-04 REJECTED the first authoring
(F-1 HIGH: the `/api/v1/*` route could not work as documented — port 8080 was
triple-claimed and `host.docker.internal` cannot reach a host-loopback-bound
uvicorn from a bridged container). The remediation follows **ADR-0004** (the
control plane is exposed to the gateway over a **UNIX DOMAIN SOCKET** — no TCP
port — with a cross-group port allocation table in §3 below). The F-1/F-2
remediation was recovered from a failed agent session and audited/completed
against ADR-0004 + SPR2-A8-04 (recovery session, same task ID SPR2-A0-02).

Files:

| File | Purpose |
|---|---|
| `compose.yaml` | Caddy service: pinned image + re-verified digest, config volume, control-plane **unix-socket directory** mount (ADR-0004), host-loopback-published entry port by default, healthcheck, restart/logging/limits, dedicated bridge network |
| `Caddyfile.template` | Routing: admin UI (static), `/api/v1/*` + `/openapi.json` → controlplane **unix socket** (ADR-0004), `/healthz`; commented Seerr standalone-port pattern (5055), Jellyfin placeholder, TLS lane, basic-auth placeholder |
| `validate_platform.py` | Stdlib structural checker (rules in its docstring); run: `python platform/validate_platform.py` |

---

## 1. Routing map (at deployment)

```
Tunnel user (SSH / Tailscale) ──► Pi host (entry port, host-loopback-bound by default)
                                     │  docker publish
                                     │  ${ENTRY_BIND_ADDRESS:-127.0.0.1}:${ENTRY_PORT:-8080} → container :80
                                     ▼
                                Caddy (platform group)
                                     │ route
        ┌────────────────────────────┼────────────────────────────────┐
        │ /api/v1/*, /openapi.json   │ /healthz                       │ everything else
        ▼                            ▼                                ▼
  controlplane API (HOST process,   "ok" 200 (liveness)          admin UI static build
  unix domain socket — NO TCP                                    ({$ADMIN_UI_ROOT},
  port; reverse_proxy unix/…;                                     SPA fallback index.html)
  ADR-0004; SPR2-A0-01 read-only
  surface)
```

Upstreams (ADR-0004 contract; the first authoring's host-gateway path was
rejected by SPR2-A8-04 F-1 and is dissolved):

* **controlplane (SPR2-A0-01):** a HOST process (ADR-0001: it needs mount/udev
  authority, so containerizing it is not an option). Caddy reaches it over its
  **Unix domain socket** — `reverse_proxy unix/{$CONTROLPLANE_SOCKET_PATH:-/run/olympus/controlplane/controlplane.sock}`;
  the socket DIRECTORY is bind-mounted into the gateway container read-write
  (connecting requires WRITE permission on the socket file; the permission
  scoping is a deployment decision, §4 checklist). The control plane holds
  **NO TCP port**: the uvicorn TCP form documented in controlplane/README.md
  (`--host 127.0.0.1 --port 8080`) is **development-only** per ADR-0004 — at
  deployment the API runs `uvicorn --uds <socket> controlplane.app:create_app
  --factory` (the app's actual import form, controlplane/README.md §1).
  Read-only surface: GET routes + the pure `POST /api/v1/admission/evaluate`.
* **Socket-path knob wired end-to-end (SPR2-A8-07 L-4, A0 directs FORWARD):**
  compose forwards `CONTROLPLANE_SOCKET_PATH` to the container environment
  (same fallback as the Caddyfile definition — one authoritative definition,
  one consumer), so a deployment `.env` override reaches Caddy. The override
  must stay INSIDE the mounted socket directory (`CONTROLPLANE_SOCKET_DIR`)
  or the proxy points at a socket that does not exist in the container.
* Why the old host-gateway path was wrong (recorded so it is not re-introduced):
  from a bridged container, `host.docker.internal` (via `host-gateway`)
  resolves to the docker bridge gateway IP — **not** host loopback — so a
  uvicorn bound to `127.0.0.1` has no listener there; and the only Docker
  mechanism that could carry gateway-IP traffic to a loopback-published port
  is container-side DNAT whose backend for the entry port is the Caddy
  container itself (a self-loop). ADR-0004 dissolves the mechanism: any
  `host.docker.internal`/`host-gateway` artifact is validator-rejected
  (`compose.expose.no-host-gateway`, `caddy.route.no-tcp-controlplane`).
* Seerr (:5055) and Jellyfin (:8096): published by the **media group itself**
  (host loopback default, media/README.md §9). The platform group does NOT
  route them today — both stay on their standalone ports until subpath/BASE_URL
  support is confirmed on the Pi (ARCHITECTURE §5 note; survey [U]). The
  Caddyfile's commented fronting patterns target Seerr/Jellyfin's OWN
  containers over an **intra-network TCP hop** (upstreams set at deployment on
  a shared compose network — none invented: an unset `{$SEERR_UPSTREAM}` /
  `{$JELLYFIN_UPSTREAM}` fails Caddy config validation, fail-closed). The
  coordination rule is **one owner per port** (§3 table): if the platform group
  ever fronts Seerr, the media group must stop publishing 5055.

## 2. Exposure matrix (default vs R3 widening)

| Surface | Default (this authoring) | Widening — who/what gate |
|---|---|---|
| Entry port (UI + API) | `${ENTRY_BIND_ADDRESS:-127.0.0.1}:${ENTRY_PORT:-8080}` — host loopback only; access via SSH/Tailscale tunnel (§14). **ENTRY_PORT is the Caddy entry port ONLY** (§3 table — the control plane holds no TCP port) | Bind a LAN/Tailscale interface or change the port — **R3, owner-gated** at deployment |
| Control-plane upstream | Unix domain socket — **no TCP surface exists**; reachability is bounded by the socket DIRECTORY's permission scope (who may connect), decided at deployment (§4 checklist) | Not a "widening" this group can make: exposing the control plane over TCP would need a new ADR + R3 review (ADR-0004) |
| TLS / port 443 | Not published; `auto_https off`; commented `# TLS-LANE (R3)` block only | Enable the TLS/Tailscale cert lane + publish 443 — **R3** (see §4) |
| Caddy admin API (:2019) | `admin 127.0.0.1:2019` INSIDE the container; never published | Never widen (R3 if ever needed) |
| Seerr :5055 | Media-group-published, host loopback default (media/README §9) | Widening the media group's bind is **R3**; platform fronting is **R2/R3** |
| Jellyfin :8096 | Media-group-published, host loopback default | Same as Seerr |
| Router port-forwarding | **None — never** (§14; public exposure is out of scope by architecture) | Not a decision this group can make |

**Two-layer exposure model (why the entry site has no `bind` directive):**
the operative loopback control is the *host-side* publish in `compose.yaml`
(`${ENTRY_BIND_ADDRESS:-127.0.0.1}`). With a bridged compose network the
container receives DNAT'd traffic on eth0, so a container-side
`bind 127.0.0.1` would break the published path. The Caddyfile therefore keeps
loopback discipline where it exists (`admin` endpoint; any future `bind`
directive is validator-enforced to loopback-only) and documents the model at
the entry site. Widening either layer is R3.

**Docker caveat — sibling containers (documented Docker DNAT behavior,
Pi-gated verification step in §5):** a port published to *host loopback* can
still be reachable from *other containers on the same host* via the docker
bridge gateway IP (long-standing Docker DNAT behavior, e.g. moby/moby#22050
family). This does NOT weaken the LAN-only guarantee (LAN hosts still cannot
reach the port without R3), but "published to host loopback" must not be read
as "unreachable from sibling containers". The unix-socket upstream is
deliberately free of this class of issue (no TCP path to protect), and the
gateway container itself sees no media/backup network (§11.1 isolation).

## 3. Cross-group port allocation (ADR-0004) + hardening defaults

**Port allocation table (ADR-0004 §2 — the authoritative record; ANY new
service claim must check this table before taking a port):**

| Port / surface | Owner | Default binding | Notes |
|---|---|---|---|
| **8080** | Caddy ENTRY (this group) | host loopback (`${ENTRY_BIND_ADDRESS:-127.0.0.1}:${ENTRY_PORT:-8080}`) | **ENTRY_PORT is the Caddy entry port ONLY.** The media group's qBittorrent WebUI default is also 8080 (media/README.md §9 — configurable): 8080 is claimed here, so the media deployment must configure a different WebUI port. One owner per port. |
| **2019** | Caddy admin (this group) | container-internal loopback, never published | R3 to widen |
| Unix socket `<CONTROLPLANE_SOCKET_DIR>/controlplane.sock` | controlplane (HOST process) | n/a — **no TCP** | Reached by Caddy via `reverse_proxy unix/…`; socket DIRECTORY bind-mounted into the gateway container (read-write; permission scoping is the §4 checklist item) |
| **5055** | Seerr (media group) | host loopback default | Standalone port per ARCHITECTURE §5 until subpath support confirmed [U] |
| **8096** | Jellyfin (media group, future) | host loopback default | Same [U] rule as Seerr |
| **22000/tcp + 22000/quic, 21027/udp** | Syncthing (backup group) | per backup-group docs | Recorded for coordination (ADR-0004) |
| controlplane TCP | — | **NO TCP** (unix socket) | A TCP listener for the control plane would be a new ADR + R3 exposure decision |

**Hardening defaults (ARCHITECTURE §14):**

* Image pinned `library/caddy:2.11.9-alpine@sha256:<manifest-list digest>` —
  never `:latest`; digest-pinned pull re-verified at deployment (survey §3).
* `restart: unless-stopped`, healthcheck on `/healthz` (information-free),
  `no-new-privileges:true`, `cap_drop: [ALL]` + `cap_add: [NET_BIND_SERVICE]`,
  `mem_limit 128m / cpus 0.25 / pids_limit 64`, json-file log rotation.
* No Docker socket mount, no privileged mode, no host network mode, no
  host-gateway mapping (dissolved, ADR-0004); routing config mounted
  **read-only** (the proxy cannot rewrite its own routing).
* Control-plane socket directory bind-mounted read-write into the gateway
  container (`${CONTROLPLANE_SOCKET_DIR:?…}` → `/run/olympus/controlplane`) —
  deliberately NOT read-only (connecting requires write permission on the
  socket file) and deliberately NARROW (the container sees only that runtime
  directory, never `/run`); validator rule `compose.expose.controlplane-socket`.
* Dedicated `platform-gateway` bridge network (group isolation, §11.1).
* Admin basic-auth: **placeholder, commented** — the hash comes from the Pi
  secret store / gitignored deployment `.env` (`caddy hash-password` →
  `ADMIN_BASIC_AUTH_HASH`); never committed (AGENT_SYSTEM §11; §14). Gateway
  protection is IN ADDITION to each application's own authentication (§5).

## 4. TLS / Tailscale (deployment-phase, R3) + socket-permission checklist

* This authoring ships **HTTP only with `auto_https off`**: no certificate
  acquisition, no automatic redirects. Any `tls`/443/https artifact must carry
  the `# TLS-LANE (R3)` marker (validator-enforced).
* Deployment path (owner decision): terminate HTTPS at Caddy using the
  Tailscale certificate lane (private-network names), or keep HTTP inside the
  tunnel and let the tunnel encrypt (§14: "HTTPS for remote/browser access
  where supported" — the choice and its evidence are deployment records).
* Certificates/key material live in Caddy's `/data` named volume on system
  storage — never in this repository (§11).
* **Control-plane socket permissions (deployment checklist item, ADR-0004):**
  the socket directory (`CONTROLPLANE_SOCKET_DIR`) and the socket file inside
  it must be scoped so that exactly the gateway container may connect —
  connecting requires WRITE permission on the socket file. The mode (e.g. a
  dedicated group + restricted directory permissions) is an owner decision at
  deployment, together with the `uvicorn --uds` systemd unit that creates the
  socket (ADR-0004 "Consequences"). Both are deployment records, not authored
  here (R1 authoring-only).

## 5. Validation (dev host vs Pi)

* **Dev host (this task):** structural only — `python platform/
  validate_platform.py` (stdlib; rules: pin+digest, loopback binds, no
  host-gateway, ADR-0004 unix-socket contract (Caddyfile upstream + compose
  socket-dir mount), TLS-lane markers, no active basic_auth, Seerr
  standalone-port pattern, no wildcard site, hardening blocks). The test
  modules live in `tests/platform_suite/` (renamed from `tests/platform/` in
  SPR2-A0-08 — the stdlib-`platform` shadowing fix) and include mutation
  probes — every mutated violation
  must FAIL with its named rule id: 0.0.0.0 bind, missing/tampered digest,
  wildcard host, `auto_https on`, active basic_auth, active Seerr subpath,
  docker-socket mount, host networking, TCP/host-gateway controlplane upstream
  restored, unix proxy removed, socket-dir mount removed/read-only, plus the
  F-2 evasion class (commented-out `security_opt`/`cap_drop`/`cap_add`/
  `restart`/`mem_limit`/`healthcheck`/`logging` blocks and the `/api/v1/*`
  route, and `cap_add: # note` + extra capability — none may pass).
* **[U] assumptions to verify at deployment (Pi-gated; SPR2-A8-04 F-3/F-4):**
  * busybox `wget` ships in the alpine image (healthcheck probe binary) —
    verify on the Pi; switch to an available form if absent.
  * The healthcheck probe (`http://127.0.0.1:80/healthz`, Host: 127.0.0.1:80)
    actually exercises the `/healthz` route: the only site is
    `{$PLATFORM_HOST:-localhost}:80`, so if the deployed Caddy answers
    unmatched hosts with its empty 200, the probe passes without testing
    `/healthz` — verify the behavior and, if needed, probe with an explicit
    matching `Host:` header.
  * Sibling-container reachability of loopback-published ports (§2 caveat) —
    record the deployed Docker version's actual behavior.
  * Socket-directory permission scoping (§4) — record the decision.
  * (Dissolved by ADR-0004: the former "host-gateway reachability" [U] item —
    no host-gateway path exists anymore, so there is nothing to verify; the
    unix-socket path replaces it.)
* **Pi-gated deployment steps (NOT executed here):** `caddy validate --config
  /etc/caddy/Caddyfile`, `docker compose config`, digest re-verification of
  the pulled image, and a live routing check of every route in §1.

## 6. Image pin — re-verified at authoring (2026-12-20)

Registry API (primary source, survey method):
**https://hub.docker.com/v2/repositories/library/caddy/tags/2.11.9-alpine**

* Tag `2.11.9-alpine`, last pushed **2026-11-13T08:52:38Z** — OCI manifest list
  (amd64, ppc64le, s390x, arm/v7, **arm64/v8**, arm/v6, riscv64).
* **Manifest-list digest (pinned in compose):**
  `sha256:003a97808e781aa9f7e75cc2f43d34d461099031faf5e20faefb9f61126836f0`
* **linux/arm64 per-arch digest (the artifact the Pi runs):**
  `sha256:9ee998103a2bc0d4392bbe9738b4069da1562d6920b3cd8088cfd098a8270120`
  (23,506,604 bytes compressed ≈ 22.4 MiB — matches survey "~22 MiB").
* **Survey correction (recorded, not silently applied):** survey §2.10 listed
  `sha256:9ee998…` as the *manifest list* digest; today's API shows that value
  is the arm64 *per-arch* digest and the current tag digest is `sha256:003a97…`
  (tag not re-pushed since 2026-11-13 — a labeling fix, not tag drift). The
  survey document is A0-owned; this README + the compose header carry the
  correction for A0 to fold back.
* Rationale (survey §2.10): Caddyfile config-as-code fits the ADR-0001 review
  model; `reverse_proxy` subpath routing is a core Caddy capability; lightest
  confirmed candidate (~22 MiB vs Traefik ~47 MiB, NPM ~465 MiB).

## 7. Out of scope (explicitly)

No deployment, no container execution, no TLS certificates, no real hostnames,
no secrets, no media-group or backup-group changes, no firewall rules (R3 at
deployment), no CI, no changes to `controlplane/` (its README TCP annotation
is A0-owned — ADR-0004 governs deployment). Structural validation only on the
dev host; everything runtime-shaped is Pi-gated.

## 8. Control-plane systemd unit (SPR2-A0-08 — authored, never installed)

ADR-0001 mandates the control plane as a **host systemd service** (not
containerized — mount/udev authority); ADR-0004 fixes the deployment run form
(`uvicorn … --factory --uds <socket>`). `platform/controlplane.service` is the
AUTHORED unit; **installation is Pi-gated (R2)** — nothing here has ever been
installed or started. Its structure is machine-checked by
`platform/validate_service.py` (stdlib, mutation-probed in
`tests/platform_suite/test_validate_service.py`).

### 8.1 Unit contract (what the unit promises)

| Aspect | Authored value | Source |
|---|---|---|
| Run form | `uvicorn controlplane.app:create_app --factory --uds /run/olympus/controlplane/controlplane.sock` | ADR-0004 (factory import form is the app's real form — controlplane/README §1) |
| Configuration | `EnvironmentFile=/etc/olympus/controlplane.env` — holds `OLYMPUS_VOLUME_DB`, `OLYMPUS_DEPENDENCY_DB`, `OLYMPUS_NOTIFICATION_DB`, notification gate/actors (controlplane/README §Configuration; template below) | ADR-0004 §1 (env-file reference required by the checker) |
| Socket directory | `RuntimeDirectory=olympus/controlplane` (mode `0770`) creates `/run/olympus/controlplane` under the unit's runtime root and cleans it up on stop; Caddy reaches the socket via the compose `CONTROLPLANE_SOCKET_DIR` bind mount (platform/compose.yaml — the two paths MUST point at the same directory at deployment) | ADR-0004 §1 permission model |
| Hardening | `NoNewPrivileges=true`, `PrivateTmp=true`, `ProtectSystem=strict`, `ProtectHome=true`, `ProtectKernelTunables=true`, `ProtectKernelModules=true`, `ProtectControlGroups=true`, `RestrictSUIDSGID=true`, `CapabilityBoundingSet=` (empty), `PrivateNetwork=false` (Caddy must reach the socket; the socket itself is the boundary) | ARCHITECTURE §14 least privilege |
| Identity | Dedicated system user `olympus-controlplane` (`User=`/`Group=`, created by the Pi provisioning step); **DynamicUser documented but rejected for v1** — the socket directory and the SQLite DB files must have stable ownership across restarts, and the DBs' group access (deployer-managed) is simpler with a static identity; the ownership decision is recorded at deployment | ADR-0001 (host service, real host authority) |
| Restarts | `Restart=on-failure` + `RestartSec=5` (NOT `always`: a configuration error should stay down and page the operator instead of crash-looping; `on-failure` covers crashes while `RestartPreventExitStatus` keeps deliberate `ExitType` stops stable) — final policy is a deployment record | ARCHITECTURE §14 |
| Privilege escalation | none — `User=root` is forbidden (checker rule `service.no-root`); the service needs no capabilities (empty bounding set) and no device writes itself (all destructive paths stay owner-gated inside the code) | ADR-0001 §1, ARCHITECTURE §14 |

### 8.2 Environment-file template (`/etc/olympus/controlplane.env`, Pi-gated)

```
# /etc/olympus/controlplane.env — deployment-provisioned (Pi-gated, R2).
# NEVER committed (AGENT_SYSTEM §11); root:olympus-controlplane 0640.
OLYMPUS_VOLUME_DB=/srv/olympus/state/volume-registry.sqlite3
OLYMPUS_DEPENDENCY_DB=/srv/olympus/state/dependency-registry.sqlite3
OLYMPUS_NOTIFICATION_DB=/srv/olympus/state/notification-registry.sqlite3
# Notification mutations stay OFF until the ADR-0005 conditions are met:
#OLYMPUS_NOTIFICATION_MUTATIONS_ENABLED=1
#OLYMPUS_NOTIFICATION_ACTORS=admin
```

(DB paths are placeholders — the real paths are deployment decisions; the
service fail-closes 503 if a configured DB is missing/unreadable.)

### 8.3 Install checklist (Pi-gated, R2 — NOT executed here)

1. Provision the dedicated user/group + ownership of the state directory.
2. Install `controlplane.service` into `/etc/systemd/system/` and the env file
   at `/etc/olympus/controlplane.env` (mode 0640, ownership per §8.1).
3. Ensure the Python environment provides uvicorn + the pinned web stack
   (controlplane/requirements.txt) for the SYSTEM Python on the Pi.
4. `systemctl daemon-reload && systemctl enable --now olympus-controlplane` —
   wait for the socket, then verify the socket FILE permission model
   (§8.1/ADR-0004: connecting requires write permission on the socket file).
5. Point the platform compose `CONTROLPLANE_SOCKET_DIR` at the directory
   systemd created (`/run/olympus/controlplane` — verify on target; a
   `RuntimeDirectory=` path may be namespaced differently under hardening
   options, which must be verified live) and re-run the Pi-gated Caddy checks
   (`caddy validate`, live routing of `/api/v1/*` and `/openapi.json`).
6. Record everything as deployment evidence (rule zero).

## 9. Watchdog / UPS posture (SPR2-A0-09 — author-NOW, enable-THEN)

Source of truth for every cited fact: `docs/research/decision-briefs.md`
§3–§4 (which carries the primary URLs; [U] items inherit honestly). The
architecture rule that governs this whole section — DEVELOPMENT_PLAN §13,
Phase 10, verbatim: **"Configure watchdog only after safe behavior is
verified."**

| Artifact | What it is | Default | Enablement |
|---|---|---|---|
| `platform/systemd/controlplane-watchdog.conf` | systemd DROP-IN template for the controlplane service tier (`WatchdogSec=`, `NotifyAccess=`) + the full sd_notify `WATCHDOG=1` heartbeat integration spec for the controlplane follow-up task (stdlib `NOTIFY_SOCKET` datagram, interval ≤ `WATCHDOG_USEC/2`, no-op when unset) | **DISABLED** — every key commented; checker-enforced (`validate_templates.py` + tests; uncommenting a key in a copy FAILS) | Pi-gated R2, ONLY after the heartbeat follow-up ships AND runbook steps 1–3 pass (§13 rule) |
| `platform/nut/ups.conf` | `usbhid-ups` driver stanza (the §4.2(B) USB-UPS pivot; `__UPS_VENDOR_ID__` from `lsusb`) | inert (commented) | Pi-gated R2 after hardware purchase |
| `platform/nut/nut.conf` | `MODE=standalone` (Pi = driver + upsd + upsmon primary, §3.2) | inert | R2 |
| `platform/nut/upsmon.conf` | MONITOR + `MINSUPPLIES 1` + `SHUTDOWNCMD "/bin/systemctl start shutdown.target"` + `POWERDOWNFLAG` + POLLFREQ/HOSTSYNC/FINALDELAY knobs (§3.2/§4.2(A3)); `upsmon -c fsd` = the plug-free drill | inert | R2 |
| `platform/nut/upsd.conf` / (users) | future secondary listeners/credentials — NOT part of this authoring ([U] Windows client, §3.2) | inert, commented | R2/R3 |
| `platform/runbooks/shutdown-drill.md` | the §13-ordered verification sequence: fsd drill on a TEST load → orderly service stop (Restart=on-failure proven) → real power-loss behavior → ONLY THEN watchdog; each step records the gate it feeds | procedure (never executed here) | executed on the Pi (R2), recorded |

Why the drop-in is a drop-in: controlplane unit surfaces are owned by the
gateway-wiring task until it merges — the template adds the watchdog keys at
deployment WITHOUT editing the reviewed `controlplane.service`, and ships
inert so nothing is half-enabled. The hardware posture follows decision-briefs
§4.2(B): a USB-HID line-interactive UPS via `usbhid-ups` (in-distro driver);
Pi 5 UPS HATs are a "buy later, verify datasheet first" fallback (§3.3 — none
primary-source confirmable); the `gpio-poweroff` overlay is documented-not-used
with a plain USB brick (kernel-BUG caveat quoted in the runbook, §3.1(e)).
Checker: `python platform/validate_templates.py` (stdlib; tests in
`tests/platform_suite/test_watchdog_templates.py`).

