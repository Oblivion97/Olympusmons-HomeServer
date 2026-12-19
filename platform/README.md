# platform/ — Reverse proxy + platform group (SPR2-A0-02)

Caddy 2.11.9-alpine as the platform group's unified entry point
(ARCHITECTURE §5 "Reverse proxy — unified entry point and routing —
LAN/Tailscale only"). This is **AUTHORING ONLY (risk class R1)**: nothing here
has been deployed or executed, the Caddy binary is absent on the dev host, and
deployment is a separate, Pi-gated, owner-approved task. Target behaviour
claims are **pending — Pi-gated** (AGENT_SYSTEM §2 rule 5).

Files:

| File | Purpose |
|---|---|
| `compose.yaml` | Caddy service: pinned image + re-verified digest, config volume, host-loopback-published entry port by default, healthcheck, restart/logging/limits, dedicated bridge network |
| `Caddyfile.template` | Routing: admin UI (static), `/api/v1/*` + `/openapi.json` → controlplane, `/healthz`; commented Seerr standalone-port pattern (5055), Jellyfin placeholder, TLS lane, basic-auth placeholder |
| `validate_platform.py` | Stdlib structural checker (rules in its docstring); run: `python platform/validate_platform.py` |

---

## 1. Routing map (at deployment)

```
LAN / Tailscale user ──► Pi host (entry port, loopback-bound by default)
                             │  docker publish ${ENTRY_BIND_ADDRESS:-127.0.0.1}:${ENTRY_PORT:-8080} → container :80
                             ▼
                        Caddy (platform group)
                             │ route
        ┌────────────────────┼────────────────────────────────┐
        │ /api/v1/*, /openapi.json        │ /healthz          │ everything else
        ▼                                 ▼                   ▼
   controlplane API               "ok" 200 (liveness)   admin UI static build
   (host uvicorn 127.0.0.1:8080,                        ({$ADMIN_UI_ROOT},
    read-only, SPR2-A0-01)                               SPA fallback index.html)
```

Upstreams are host-loopback services reached via the compose
`extra_hosts: host.docker.internal:host-gateway` mapping:

* controlplane (SPR2-A0-01): host uvicorn on `127.0.0.1:8080`
  (`{$CONTROLPLANE_UPSTREAM:-host.docker.internal:8080}`); read-only surface —
  GET routes + the pure `POST /api/v1/admission/evaluate`.
* Seerr (:5055) and Jellyfin (:8096): published by the **media group itself**
  (host loopback default, media/README.md §9). The platform group does NOT
  route them today — both stay on their standalone ports until subpath/BASE_URL
  support is confirmed on the Pi (ARCHITECTURE §5 note; survey [U]). The
  Caddyfile's commented blocks document the future fronting pattern and its
  coordination rule: **one owner per port** — if the platform group ever fronts
  Seerr, the media group must stop publishing 5055.

## 2. Exposure matrix (default vs R3 widening)

| Surface | Default (this authoring) | Widening — who/what gate |
|---|---|---|
| Entry port (UI + API) | `${ENTRY_BIND_ADDRESS:-127.0.0.1}:${ENTRY_PORT:-8080}` — host loopback only; access via SSH/Tailscale tunnel (§14) | Bind a LAN/Tailscale interface or change the port — **R3, owner-gated** at deployment |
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

## 3. Hardening defaults (ARCHITECTURE §14)

* Image pinned `library/caddy:2.11.9-alpine@sha256:<manifest-list digest>` —
  never `:latest`; digest-pinned pull re-verified at deployment (survey §3).
* `restart: unless-stopped`, healthcheck on `/healthz` (information-free),
  `no-new-privileges:true`, `cap_drop: [ALL]` + `cap_add: [NET_BIND_SERVICE]`,
  `mem_limit 128m / cpus 0.25 / pids_limit 64`, json-file log rotation.
* No Docker socket mount, no privileged mode, no host network mode; config
  mounted **read-only** (the proxy cannot rewrite its own config).
* Dedicated `platform-gateway` bridge network (group isolation, §11.1).
* Admin basic-auth: **placeholder, commented** — the hash comes from the Pi
  secret store / gitignored deployment `.env` (`caddy hash-password` →
  `ADMIN_BASIC_AUTH_HASH`); never committed (AGENT_SYSTEM §11; §14). Gateway
  protection is IN ADDITION to each application's own authentication (§5).

## 4. TLS / Tailscale (deployment-phase, R3)

* This authoring ships **HTTP only with `auto_https off`**: no certificate
  acquisition, no automatic redirects. Any `tls`/443/https artifact must carry
  the `# TLS-LANE (R3)` marker (validator-enforced).
* Deployment path (owner decision): terminate HTTPS at Caddy using the
  Tailscale certificate lane (private-network names), or keep HTTP inside the
  tunnel and let the tunnel encrypt (§14: "HTTPS for remote/browser access
  where supported" — the choice and its evidence are deployment records).
* Certificates/key material live in Caddy's `/data` named volume on system
  storage — never in this repository (§11).

## 5. Validation (dev host vs Pi)

* **Dev host (this task):** structural only — `python platform/
  validate_platform.py` (stdlib; rules: pin+digest, loopback binds, TLS-lane
  markers, no active basic_auth, Seerr standalone-port pattern, no wildcard
  site, hardening blocks). 81→5 test modules in `tests/platform/` include
  mutation probes (0.0.0.0 bind, missing digest, wildcard host, auto_https on,
  active basic_auth — each must FAIL).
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
deployment), no CI. Structural validation only on the dev host; everything
runtime-shaped is Pi-gated.
