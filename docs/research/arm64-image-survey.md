# ARM64 Image Survey — ARCHITECTURE §5 Application Stack (Sprint 1)

- **Task ID:** SPR1-A1-02
- **Agent:** A1 Repository Scout (`a1-scout`, research mode)
- **Date:** 2026-12-20 (UTC+06:00). Registry/release data fetched 2026-12-19/20.
- **Risk class:** R0 + web research. Report-only; no repository, device, or network-mutating actions.
- **⚠ LABEL FOR THE WHOLE DOCUMENT: documentation-level research — NOT runtime validation (Pi-gated).**
  Manifest presence for `linux/arm64` proves the image *exists* for the architecture. Whether each
  image actually pulls, starts, and behaves on Raspberry Pi 5 / Debian 13 / Docker on ARM64 is
  target-validation work (AGENT_SYSTEM §2 principle 7; DEVELOPMENT_PLAN §3) and stays pending.

## 1. Method and evidence classes

The configured `web_search` endpoint failed in this environment (HTTP 401, provider credential —
reported to A0). All research below was therefore done by **directly fetching primary sources** with
`web_fetch`:

- **[R] Registry manifest API** — Docker Hub v2 tags endpoint
  (`https://hub.docker.com/v2/repositories/<repo>/tags...`). Response JSON lists, per tag, every
  platform image with `architecture`, `variant`, per-arch `digest`, `last_pushed`, and compressed
  `size`. An `architecture: "arm64"` entry is registry-level proof of a linux/arm64 manifest for that
  tag. Sizes below are compressed image sizes as reported by the API.
- **[G] GitHub release feed** — `https://github.com/<org>/<repo>/releases.atom` (latest releases,
  dates, release notes). Used for maintenance status where the registry alone is ambiguous.
- **[D] Project documentation/repo** — README/docs/package pages, fetched and quoted.
- **[U] Unverified** — could not be confirmed with a fetched source this session. Never guessed.

A GitHub REST API rate limit (403, unauthenticated) and the `seerr-team` GHCR package page being
login-walled prevented two intended verifications; the affected claims are marked [U].

## 2. Per-service findings

### 2.1 Jellyfin (media server)

| Item | Finding | Evidence |
|---|---|---|
| Candidate image | **Official `jellyfin/jellyfin`** (Docker Hub, pushed by `jellyfinbot`) | [R] https://hub.docker.com/v2/repositories/jellyfin/jellyfin/tags?page_size=5&name=10.11 |
| arm64 support | **Confirmed [R]** — tag `10.11` / `10.11.11` is a multi-arch manifest list (`amd64` + `arm64`), `last_pushed` 2026-06-06; arm64 digest `sha256:7536c1009c6ea50dadd2b244165efb357504ca0f2670abefbceb1c773cc7e13d` (~386 MiB compressed); amd64 ~658 MiB | same URL |
| Older series | `10.10` / `10.10.7` (pushed 2025-04-05) also carries `arm64`/v8 — usable fallback | [R] https://hub.docker.com/v2/repositories/jellyfin/jellyfin/tags?page_size=5&name=10.10 |
| Maintenance | 10.11.11 is the newest stable-series tag found in the registry; `unstable` channel actively pushed (2026-12-14, arm64 included) | [R] URLs above |
| Pinning | Pin `jellyfin/jellyfin:10.11.11` **plus the arm64 digest** at compose-authoring time (e.g. `image: jellyfin/jellyfin:10.11.11@sha256:aefb67e6...` for the list digest; record the arm64 per-arch digest too) | [R] |
| Pi5/ARM64 issues | Transcode-related: ARCHITECTURE §9.4 mandates Direct-Play-first and no 4K-transcode planning; Pi5 hardware-accel behavior inside containers (V4L2) **[U]** — verify on Pi; keep software transcoding disabled until measured (AGENT_SYSTEM §13) | ARCHITECTURE §9.4 (repo doc) |
| Footprint (8 GB) | Image ~386 MiB arm64 compressed [R]; runtime RSS **[U]** (commonly reported in the low hundreds of MiB idle — unverified) | — |

### 2.2 Seerr — request management (Jellyseerr/Overseerr successor)

Landscape [D]: the ecosystem consolidated. `seerr-team/seerr` ("Seerr") is the successor of
Overseerr and Jellyseerr; README links the release announcement (docs.seerr.dev/blog/seerr-release)
and migration guide (docs.seerr.dev/migration-guide). Source: fetched README
https://raw.githubusercontent.com/seerr-team/seerr/main/README.md

| Item | Finding | Evidence |
|---|---|---|
| Candidate image | **Official `seerr/seerr`** on Docker Hub (README Docker badge → hub.docker.com/r/seerr/seerr). Legacy `fallenbg/jellyseerr` and `seerr-team/seerr` Docker Hub paths return 404 today | [D] README above; [R] 404s: https://hub.docker.com/v2/repositories/fallenbg/jellyseerr/tags?page_size=3 , https://hub.docker.com/v2/repositories/seerr-team/seerr/tags?page_size=3 |
| arm64 support | **Confirmed [R]** — `seerr/seerr` tag `v3.5.2` (pushed 2026-11-12) manifest list with `amd64` + `arm64`; arm64 digest `sha256:1d675c282584c86039a4c883f9b2bbb408da8921994a301d0e1f1c4e87d3f123` (~140 MiB). Floating `v3.5` minor tag same digests | [R] https://hub.docker.com/v2/repositories/seerr/seerr/tags?page_size=3&name=3.5 |
| Maintenance | Latest stable **v3.5.2 released 2026-11-12** (security patches: 3 GHSA advisories; large fix list); active preview builds through 2026-12-01 including ARM Docker CI work ("ci(docker): remove unused arm specific dependencies") | [G] https://github.com/seerr-team/seerr/releases.atom |
| DB support | Supports **PostgreSQL and SQLite** (relevant: control-plane DB policy, ARCHITECTURE §11.3) | [D] README |
| §5 subpath note | ARCHITECTURE §5: "Keep Seerr on its supported standalone port if subpath proxying is unsupported." Default HTTP port 5055 (README API docs line). Subpath/BASE_URL support in current Seerr: **[U]** — plan for standalone-port routing unless confirmed at implementation time | [D] README; repo doc ARCHITECTURE §5 |
| Pinning | Pin `seerr/seerr:v3.5.2` + arm64 digest at authoring time | [R] |
| Footprint (8 GB) | Image ~140 MiB arm64 [R]; runtime RSS **[U]** (Node.js app, est. low hundreds MiB) | — |

### 2.3 Radarr (movies)

| Item | Finding | Evidence |
|---|---|---|
| Candidate images | **linuxserver.io `linuxserver/radarr`** (registry-verified). Official image is published to **ghcr.io/radarr/radarr** — Docker Hub `radarr/radarr` returns 404, and GHCR manifests could not be fetched without an auth token in this session → official-image arm64 **[U]** | [R] https://hub.docker.com/v2/repositories/radarr/radarr/tags?page_size=2 (404) ; https://hub.docker.com/v2/repositories/linuxserver/radarr/tags?page_size=2 |
| arm64 support | **Confirmed [R]** — `latest` tag manifest list (OCI index) with `amd64` + `arm64`, pushed 2026-12-14; arm64 digest `sha256:4403963f571d8c206211fd507e898fce3a038b425f567a6c0e0d32ab244c0f3e` (~90 MiB) | [R] https://hub.docker.com/v2/repositories/linuxserver/radarr/tags?page_size=3&name=latest |
| Maintenance | Upstream latest stable **7.1.1.11035** released 2026-12-07 (release feed; release notes note "do not update inside the container" — image updates only); ls `nightly` tracks 7.1.2.11085 (2026-12-16) | [G] https://github.com/Radarr/Radarr/releases.atom ; [R] name=7.1 probe |
| Pinning | Pin the ls stable tag matching upstream (pattern `<version>-lsNNN`, e.g. `7.1.1.11035-ls…`) and the list digest; never `:latest`. Exact ls number to be read from the registry at compose-authoring time | [R] |
| Footprint (8 GB) | Image ~90 MiB arm64 [R]; runtime RSS **[U]** (est. 150–300 MiB typical — unverified) | — |

### 2.4 Sonarr (series)

| Item | Finding | Evidence |
|---|---|---|
| Candidate images | **linuxserver.io `linuxserver/sonarr`** (verified). Official `ghcr.io/sonarr/sonarr` — arm64 **[U]** (not verifiable this session) | [R] https://hub.docker.com/v2/repositories/linuxserver/sonarr/tags?page_size=2 |
| arm64 support | **Confirmed [R]** — stable tag `4.0.20` (= upstream `version-4.0.20.3014`) manifest list with `amd64` + `arm64`, pushed 2026-12-19; arm64 digest `sha256:e1668e1e09b5d5ec61497141a4141568bfad8e823803769ee8aa9fd00502519e` (~82 MiB) | [R] same URL |
| Maintenance | Sonarr v4 line current; ls image rebuilt 2026-12-19 | [R] |
| Pinning | Pin `linuxserver/sonarr:4.0.20` (or the `4.0.20.3014-lsNNN` full tag) + digest | [R] |
| Footprint (8 GB) | Image ~82 MiB arm64 [R]; runtime RSS **[U]** | — |

### 2.5 Prowlarr (indexers)

| Item | Finding | Evidence |
|---|---|---|
| Candidate images | **linuxserver.io `linuxserver/prowlarr`** (verified). Official `ghcr.io/prowlarr/prowlarr` — arm64 **[U]** | [R] https://hub.docker.com/v2/repositories/linuxserver/prowlarr/tags?page_size=2 |
| arm64 support | **Confirmed [R]** — stable tags `3.1.0` / `version-3.1.0.5799` / `3.1.0.5799-ls173` (pushed 2026-12-16) manifest list with `amd64` + `arm64`; arm64 digest `sha256:cb5e3b2625a3066faeecd8b532f83e02c08758e9b2cc1cfd7beabbc0210a81d6` (~79 MiB) | [R] https://hub.docker.com/v2/repositories/linuxserver/prowlarr/tags?page_size=3&name=3.1 |
| Maintenance | Prowlarr 3.x line current (stable 3.1.0.5799; nightly 3.2.1) | [R] |
| Pinning | Pin `linuxserver/prowlarr:3.1.0` (+ digest) | [R] |
| Footprint (8 GB) | Image ~79 MiB arm64 [R]; runtime RSS **[U]** | — |

### 2.6 Bazarr (subtitles)

| Item | Finding | Evidence |
|---|---|---|
| Candidate images | **linuxserver.io `linuxserver/bazarr`** (verified). Official `ghcr.io/morpheus65535/bazarr` — arm64 **[U]** | [R] https://hub.docker.com/v2/repositories/linuxserver/bazarr/tags?page_size=2 |
| arm64 support | **Confirmed [R]** — `latest` (pushed 2026-12-13) manifest list with `amd64` + `arm64`; arm64 digest `sha256:b0e89476681f11cb6247594713201bd9c70311ae2a34e2ea898de05a18f05b0b` (~147 MiB) | [R] https://hub.docker.com/v2/repositories/linuxserver/bazarr/tags?page_size=3&name=latest |
| Maintenance | Upstream stable **v1.6.3** (2026-12-13); v1.6.4-beta.0…5 daily previews (2026-12-14→19). **Caution:** ls `development` tags track betas (e.g. `1.6.4-development` = v1.6.4-beta.5) — pin the stable `1.6.3`-series tag | [G] https://github.com/morpheus65535/bazarr/releases.atom ; [R] name=1.6 probe |
| Pinning | Pin `linuxserver/bazarr:1.6.3`-series (exact `-lsNNN` suffix read from registry at authoring) + digest; avoid `development` tags | [R]+[G] |
| Footprint (8 GB) | Image ~147 MiB arm64 [R]; Python app — runtime RSS **[U]** (est. higher than *arr .NET apps, esp. with Whisper/FFprobe features) | — |

### 2.7 qBittorrent (downloads)

| Item | Finding | Evidence |
|---|---|---|
| Candidate images | **Official `qbittorrentofficial/qbittorrent-nox`** (verified); **linuxserver.io `linuxserver/qbittorrent`** (verified) | [R] https://hub.docker.com/v2/repositories/qbittorrentofficial/qbittorrent-nox/tags?page_size=3 ; https://hub.docker.com/v2/repositories/linuxserver/qbittorrent/tags?page_size=2 |
| arm64 support | **Confirmed [R] for both** — official `latest` (pushed 2026-11-24) OCI index: amd64, **arm64**, 386, armv7, armv6, riscv64; versioned tag `5.3.1-lt1-1` also **arm64**. ls `5.3.1-libtorrentv1` (2026-12-13) manifest list amd64+**arm64** (~96 MiB) | [R] URLs above |
| Maintenance | qBittorrent 5.3.1 current stable (updater `chocobo1`, 2026-11-24); official repo publishes `alpha` builds | [R] |
| Variants | libtorrent **v1 vs v2** builds exist (official `-lt1-…` = libtorrent 1.2; ls explicit `-libtorrentv1`/v2 tags). Which default is desirable for Pi5: open question (A4) | [R] tag names |
| Pinning | Pin `qbittorrentofficial/qbittorrent-nox:5.3.1-lt1-1` (or chosen libtorrent variant) + arm64 digest `sha256:a0f9d3d9bbfa1f9bdfb299c996f261eb6101b3c3e3d938c81e9734ea43f4d8b5` | [R] |
| Footprint (8 GB) | Image ~111–136 MiB arm64 [R]; runtime RSS **[U]** (scales with torrent count) | — |

### 2.8 Syncthing (device sync)

| Item | Finding | Evidence |
|---|---|---|
| Candidate image | **Official `syncthing/syncthing`** (pushed by upstream maintainer `calmh`) | [R] https://hub.docker.com/v2/repositories/syncthing/syncthing/tags?page_size=3 |
| arm64 support | **Confirmed [R]** — stable tags `2.2.0` / `2.2` (pushed 2026-12-08) manifest list: amd64, **arm64**, armv7; arm64 digest `sha256:3d09b72bc0452fa73560faff741e5443148cc31f8aa22c15ff965d796d7bb2d0` (~20 MiB) | [R] https://hub.docker.com/v2/repositories/syncthing/syncthing/tags?page_size=5&name=2.2 |
| Maintenance | Syncthing 2.x line current; `2.2.1-rc.1` / `edge` actively pushed (2026-12-19) | [R] |
| Pinning | Pin `syncthing/syncthing:2.2.0` + digest | [R] |
| Footprint (8 GB) | Image ~20 MiB arm64 — by far the lightest service in the stack [R]; runtime RSS **[U]** (est. tens of MiB) | — |

### 2.9 Samba / SMB file shares (Debian 13 trade-off)

| Item | Finding | Evidence |
|---|---|---|
| **Host package (recommended option)** | Debian 13 *trixie* `samba` **2:4.22.11+dfsg-0+deb13u3** (a `security` upload), **arm64 build listed** (1,228.9 kB pkg / 8,300.0 kB installed) | [D] https://packages.debian.org/trixie/samba |
| Container candidates | `servercontainers/samba` — actively built (tag `smbd-wsdd2-a3.24.1-s4.23.8-r0`, Samba **4.23.8**, Alpine 3.24.1; pushed 2026-07-15; **arm64** confirmed [R], ~25 MiB) | [R] https://hub.docker.com/v2/repositories/servercontainers/samba/tags?page_size=2 |
| Avoid | `dperson/samba` — **stale since 2021** (last pushes 2021-06/07); unacceptable under ARCHITECTURE §5 maintenance criteria. `linuxserver/samba` does not exist (404) | [R] https://hub.docker.com/v2/repositories/dperson/samba/tags?page_size=2 ; https://hub.docker.com/v2/repositories/linuxserver/samba/tags?page_size=2 (404) |
| Trade-off | Host package: native SMB performance, systemd lifecycle, host-user auth integration — but it is a **host-level change** (R2 when executed on the Pi; Phase 1 hardening touch). Container: declarative Compose + isolation, but SMB name discovery (WSDD/netbios) and auth-to-host-users mapping get awkward; it must still bind-mount **registered volumes only** (A2 contract) | Analysis; repo docs ARCHITECTURE §6/§10, ADR-0001 |
| Footprint (8 GB) | Host package ~8 MB installed [D]; container ~25 MiB arm64 [R]; runtime RSS **[U]** both | — |

### 2.10 Reverse proxy (Traefik / Caddy / Nginx Proxy Manager)

ARCHITECTURE §5 requires a unified entry point, LAN/Tailscale-only exposure (§14), and per-app
proxy behavior awareness (the Seerr note above).

| Candidate | arm64 (registry) | Last push | Compressed size (arm64) | Notes |
|---|---|---|---|---|
| **Caddy official `library/caddy` `2.11.9-alpine`** | **Confirmed [R]** — manifest list amd64, ppc64le, s390x, armv7, **arm64v8** (`sha256:9ee998103a2bc0d4392bbe9738b4069da1562d6920b3cd8088cfd098a8270120`), armv6, riscv64. **CORRECTION (SPR2-A0-02, 2026-12-20):** re-verification at authoring time showed `9ee998…` is the **arm64 per-arch digest**, not the manifest-list digest — the current list digest for the tag is `sha256:003a9780…36f0` (labeling fix; the tag was not re-pushed, so no drift). Pin by list digest `003a9780…` per the platform task. | 2026-11-05/13 | ~22 MiB | Caddyfile config-as-code fits ADR-0001 review model; subpath `reverse_proxy` is a core Caddy capability (docs not fetched this session — [U] for exact config) |
| **Traefik official `library/traefik` `v3.6.25`** | **Confirmed [R]** — manifest list amd64, ppc64le, s390x, **arm64v8** (`sha256:76bc4ee29651cd747a0b305996f52b70812fa0e04de4508848ebdb24f9fb2212`), armv6, riscv64 | 2026-07-31 | ~47 MiB | Label-based routing suits Compose; bigger config surface |
| **Nginx Proxy Manager `jc21/nginx-proxy-manager` `2.17.1`** | **Confirmed [R]** — manifest list amd64 + **arm64** (`sha256:a2be2ed86b3c31dd4f6e0aea5382bd92a4a5f3dac6d33305dcb5d1d213c82538`) | 2026-12-10 | ~465 MiB — **heavy** | UI-managed config (state in DB) — less review-friendly than Caddyfile; bundles nginx+full stack |

Evidence URLs: https://hub.docker.com/v2/repositories/library/caddy/tags/2.11.9-alpine ;
https://hub.docker.com/v2/repositories/library/traefik/tags/v3.6.25 ;
https://hub.docker.com/v2/repositories/jc21/nginx-proxy-manager/tags?page_size=3

### 2.11 Monitoring stack candidates (Pi 5 / 8 GB)

ARCHITECTURE §12 requires host metrics (CPU/RAM/temp/network/disk), container health, application
metrics, and an in-dashboard notification center (platform-owned). Options verified:

| Candidate | arm64 (registry) | Last push | Compressed size (arm64) | Notes |
|---|---|---|---|---|
| **Beszel `henrygd/beszel`** (`latest`; hub + agent model) | **Confirmed [R]** — amd64, **arm64** (`sha256:24d18f6b1757192170f8e2839c0cc4abf56032fac4d088c0ef7e844cebe85842`), armv7, armv6 | 2026-11-12 | **~12 MiB** — lightest | Host + container stats with tiny footprint; per-project docs on capabilities not fetched → detail [U] |
| **Netdata `netdata/netdata`** (`edge` channel active) | **Confirmed [R]** — amd64, **arm64** (`sha256:d34f518371a887484b997b2995830ec88ead9ba48403a47faf64d1c6c5135a73`), armv7 | 2026-12-19 | ~363 MiB — heavy | All-in-one auto-discovery; deep host metrics; needs memory tuning on 8 GB |
| **Prometheus `prom/prometheus`** — stable **`v3.17.0`** (2026-12-11) | **Confirmed [R]** — amd64, ppc64le, **arm64** (`sha256:edf14390f821ce04e6544c7e32624348af1e366f896774009b22ca626f8fc6e7`), s390x, armv7, riscv64 | 2026-12-11 | ~104 MiB | Pull-model TSDB; RAM scales with series count — budget carefully on 8 GB |
| **Grafana `grafana/grafana`** — `12.3.11` (2026-08-18) | **Confirmed [R]** — amd64, **arm64** (`sha256:fff7cd3bfee966094c80881ad7f111bba155e90e7822ba1e36c12792e9684870`), armv7 | 2026-08-18 | ~252 MiB | Visualization; newer minor lines may exist (only 12.3 series probed — exact latest [U]) |
| **Uptime Kuma `louislam/uptime-kuma`** — stable **`2.5.13`** (2026-12-01) | **Confirmed [R]** — full variant amd64/**arm64**(~591 MiB), armv7; **`2.5.13-slim`** amd64/**arm64** (~175 MiB) | 2026-12-01 | 175–591 MiB | Service/uptime monitors + notifications; 3.0.0-beta line active (beta.4 includes an ARM64 Docker fix: "clean unused Chromium libs on arm64") |

Evidence URLs: https://hub.docker.com/v2/repositories/henrygd/beszel/tags?page_size=2 ;
https://hub.docker.com/v2/repositories/netdata/netdata/tags?page_size=2 ;
https://hub.docker.com/v2/repositories/prom/prometheus/tags?page_size=5&name=v3 ;
https://hub.docker.com/v2/repositories/grafana/grafana/tags?page_size=5&name=12.3 ;
https://hub.docker.com/v2/repositories/louislam/uptime-kuma/tags?page_size=3&name=2.5 ;
https://github.com/louislam/uptime-kuma/releases.atom

## 3. Summary table — **every row: NOT VERIFIED AT RUNTIME (Pi-gated)**

arm64 evidence = registry manifest API unless noted. All data fetched 2026-12-19/20 (+06).

| Service | Recommended image | Pinned tag | linux/arm64 | Last push | arm64 size | Maintenance |
|---|---|---|---|---|---|---|
| Jellyfin | `jellyfin/jellyfin` (official) | `10.11.11` | **Yes** [R] | 2026-06-06 | ~386 MiB | current stable line |
| Seerr | `seerr/seerr` (official) | `v3.5.2` | **Yes** [R] | 2026-11-12 | ~140 MiB | active (v3.5.2 2026-11-12; previews Dec) |
| Radarr | `linuxserver/radarr` | `7.1.1.11035-lsNNN`-class | **Yes** [R] | 2026-12-14 | ~90 MiB | active (upstream 7.1.1, 2026-12-07) |
| Sonarr | `linuxserver/sonarr` | `4.0.20` | **Yes** [R] | 2026-12-19 | ~82 MiB | active |
| Prowlarr | `linuxserver/prowlarr` | `3.1.0` | **Yes** [R] | 2026-12-16 | ~79 MiB | active |
| Bazarr | `linuxserver/bazarr` | `1.6.3`-series (NOT development) | **Yes** [R] | 2026-12-13 | ~147 MiB | active (stable v1.6.3; betas daily) |
| qBittorrent | `qbittorrentofficial/qbittorrent-nox` (alt: `linuxserver/qbittorrent`) | `5.3.1-lt1-1` | **Yes** [R] | 2026-11-24 | ~111 MiB | active |
| Syncthing | `syncthing/syncthing` (official) | `2.2.0` | **Yes** [R] | 2026-12-08 | ~20 MiB | active |
| Samba | host package `samba` (Debian 13) — alt container `servercontainers/samba` | `2:4.22.11+dfsg-0+deb13u3` / `smbd-wsdd2-a3.24.1-s4.23.8-r0` | **Yes** [D]/[R] | trixie security / 2026-07-15 | ~25 MiB (container) | Debian security-maintained / container active |
| Proxy | `library/caddy` | `2.11.9-alpine` | **Yes** [R] | 2026-11-05 | ~22 MiB | active (Traefik `v3.6.25` and NPM `2.17.1` also arm64-verified) |
| Monitoring | `henrygd/beszel` (+ agent) | `latest`→pin version at authoring | **Yes** [R] | 2026-11-12 | ~12 MiB | active (Netdata/Prom v3.17.0/Grafana 12.3.11/Uptime-Kuma 2.5.13 all arm64-verified) |

Unverified-at-runtime reminders: manifest presence ≠ ARM64 runtime correctness; Pi5-specific issues
(HW accel, WSDD discovery, DB performance on SD/USB) all pending target validation.

## 4. Recommendation block (proposals for A0/A4/A5 — decisions recorded via ADR before Compose tasks)

**Proposed pinned image set for the Compose tasks** (pin `repo:tag` and record the arm64 list digest
at authoring time; never ship `:latest`):

```yaml
# media group (A4) — all arm64 manifests registry-verified 2026-12-19/20; NOT runtime-validated
jellyfin:      jellyfin/jellyfin:10.11.11                # + digest sha256:aefb67e6a7ff... (10.11.11 list)
seerr:         seerr/seerr:v3.5.2                        # + digest sha256:aadee014b40e... (v3.5.2 list)
radarr:        lscr.io/linuxserver/radarr:<7.1.1-lsNNN>  # pin exact ls tag from registry at authoring
sonarr:        linuxserver/sonarr:4.0.20                 # = version-4.0.20.3014
prowlarr:      linuxserver/prowlarr:3.1.0                # = version-3.1.0.5799
bazarr:        linuxserver/bazarr:1.6.3                  # stable series; never development tags
qbittorrent:   qbittorrentofficial/qbittorrent-nox:5.3.1-lt1-1
# backup group (A5)
syncthing:     syncthing/syncthing:2.2.0
smb:           host Debian 13 package samba (4.22.11) — preferred; fallback container servercontainers/samba
# platform group
reverse-proxy: library/caddy:2.11.9-alpine
monitoring:    henrygd/beszel:<pinned> (+ agent)  [Phase 9/10 decision, see below]
```

Pinning strategy: pin by exact version tag **and** record the arm64 manifest-list digest in the
compose project (comment or `versions.env`); a digest-pinned pull on the Pi must be re-verified at
deployment (registry evidence ≠ local artifact). Update policy per ARCHITECTURE §16: review release
notes + ARM64 compat, back up configs/DBs, small service groups, maintenance window.

**Open questions for A0/owner (decisions before Compose authoring):**

1. **Seerr variant:** adopt **Seerr v3.5.2** (`seerr/seerr`) — it is the maintained successor of
   Overseerr/Jellyseerr with a documented migration path and active ARM CI. ARCHITECTURE §5's
   standalone-port note stays in force until subpath/BASE_URL support is confirmed ([U]).
2. **Proxy choice:** propose **Caddy 2.11.9-alpine** (smallest, config-as-code, fits the review
   model). Traefik v3.6.25 if label-based routing is preferred; NPM 2.17.1 only if UI-managed config
   is required (heaviest of the three).
3. **Monitoring stack:** propose starting light — **Beszel** (host/container metrics, ~12 MiB) plus
   **Uptime Kuma 2.5.13-slim** (service uptime + notifications) in later phases; keep
   **Prometheus v3.17.0 + Grafana 12.3.11** as the Phase 10 (monitoring/recovery) option if A7's
   metric requirements outgrow the light stack. Exact stream/download/admission metrics design is A7's.
4. **Samba:** host-package on Debian 13 (4.22.11, arm64, security-maintained) preferred over any
   container; it is a host-level change (R2 on the Pi) to be scheduled with Phase 1/2 hardening.
   Container fallback: `servercontainers/samba` (arm64-verified, active). `dperson/samba` is dead
   (2021) — excluded.
5. **qBittorrent libtorrent v1 vs v2** and official-nox vs linuxserver image — A4's call at
   Phase 7; both arm64 paths are verified.
6. ***arr images:** linuxserver.io (registry-verified arm64, every tag) vs official `ghcr.io`
   images (arm64 claimed upstream but **[U]** this session — GHCR manifest fetch needs a token).
   Propose linuxserver.io now; optionally re-verify official ghcr manifests from the Pi during
   target validation.
7. **Jellyfin transcoding:** keep software transcoding disabled pending Pi5 measurement
   (ARCHITECTURE §9.4/§13); containerized V4L2 HW-accel on Pi5 **[U]**.

## 5. Source list (all fetched this session)

- Docker Hub v2 registry API (per-tag per-arch manifests):
  jellyfin/jellyfin (name=10.11, name=10.10, page_size=3), linuxserver/radarr (latest, 7.1),
  linuxserver/sonarr, linuxserver/prowlarr (latest, 3.1), linuxserver/bazarr (latest, 1.5, 1.6),
  radarr/radarr (404), qbittorrentofficial/qbittorrent-nox, linuxserver/qbittorrent,
  syncthing/syncthing (page_size=3, name=2.2), seerr-team/seerr (404), fallenbg/jellyseerr (404),
  seerr/seerr (page_size=3, name=3.5), library/caddy (page_size=3, name=2.11, tag 2.11.9-alpine),
  library/traefik (name=v3.6, tag v3.6.25), jc21/nginx-proxy-manager, prom/prometheus
  (page_size=2, name=v3), grafana/grafana (page_size=2, name=12.3), louislam/uptime-kuma
  (page_size=2, name=2.5), netdata/netdata, henrygd/beszel, servercontainers/samba, dperson/samba,
  linuxserver/samba (404) — base: https://hub.docker.com/v2/repositories/<repo>/tags
- GitHub release feeds: https://github.com/seerr-team/seerr/releases.atom ,
  https://github.com/Radarr/Radarr/releases.atom , https://github.com/morpheus65535/bazarr/releases.atom ,
  https://github.com/louislam/uptime-kuma/releases.atom
- Project docs/repo: https://raw.githubusercontent.com/seerr-team/seerr/main/README.md ;
  https://github.com/seerr-team/seerr/pkgs/container/seerr (login-walled — not usable as evidence)
- Debian: https://packages.debian.org/trixie/samba
- GitHub REST API (rate-limited 403 — no data used from it).

## 6. Explicitly unverified items (summary)

- Official `ghcr.io` *arr image arm64 manifests (token-gated) — linuxserver images used instead.
- Runtime memory/CPU footprints of every candidate (registry image sizes are the only measured
  numbers here) — Pi benchmarks pending (A7 ownership).
- Seerr subpath/BASE_URL support; Caddy config specifics for the final routing layout; Beszel
  capability details; exact latest Grafana minor (only 12.3 probed).
- Pi5 hardware-accel behavior for Jellyfin in containers; qBittorrent libtorrent-variant behavior
  on Pi5.
- Anything about the Pi itself (OS build, Docker availability on target, drive, network) — per
  `docs/sprint-0-discovery.md`, all Pi facts remain **unverified — needs Pi access**.
