# Olympus Mons — Media Service Group (SPR1-A4-01)

Owner: **A4 Media Platform Engineer** · Milestone: **M5 media beta (groundwork, software track)**
Brief: `agents/briefs/SPR1-A4-01.md` · Architecture: `docs/OLYMPUS_MONs_ARCHITECTURE.md` §5, §7.5,
§8 (§8.2, §8.3), §11.1, §14 · Image pins: `docs/research/arm64-image-survey.md`

> **Status: AUTHORING ONLY — never executed.** This directory contains the Compose
> authoring artifacts and their static validation tooling. The dev host has no Docker and
> the target is a Raspberry Pi 5 (8 GB, Debian 13 Trixie, ARM64) that is not reachable from
> here: **deployment, container execution and every runtime claim are Pi-gated** (DEVELOPMENT_PLAN
> Phase 2/7, separate owner-approved task; AGENT_SYSTEM §2 rule 5). Registry digests below are
> authoring-time registry evidence, not runtime validation (survey §1).

---

## 1. Contents

| File | Purpose |
| --- | --- |
| `compose.yaml` | 7-service media group: Jellyfin, Seerr, Radarr, Sonarr, Prowlarr, Bazarr, qBittorrent-nox. Dedicated `olympus-media` bridge network, healthchecks, `unless-stopped`, bounded logging, resource limits, `no-new-privileges`, loopback-bound ports, env-rooted volumes. |
| `.env.example` | Configuration template: storage roots, service account, ports, and the pinned image references (`repo:tag@sha256:<manifest-list digest>` with the linux/arm64 per-arch digest + verification URL in comments). Copy to `.env` (gitignored) on the deployment host. |
| `validate_compose.py` | Stdlib-only static validator asserting the brief's invariants (see §10). |
| `throttling.py` | Pure throttling planner (SPR1-A4-02): admission `Decision` (+ §9.3 priority data) → ordered, validated `ThrottlingPlan`. No I/O, no execution. |
| `transport.py` | Abstract control-transport interface + in-memory `FakeTransport` mapping plan actions onto transport calls (SPR1-A4-02). The real qBittorrent/*arr wiring is Pi-gated deployment work implementing this interface. |

Everything in `compose.yaml` interpolates from the env template with fail-closed
`${VAR:?...}` syntax: an unset variable aborts the Compose invocation instead of silently
falling back to something unsafe.

## 2. Image pins (arm64 re-verified at authoring time — 2026-12-20)

All seven images come from the survey's arm64-verified set. Each pin was re-fetched from the
Docker Hub registry API at authoring time; the manifest-list digest is part of the image
reference in `.env.example`, the linux/arm64 per-arch digest (what the Pi will actually pull)
is recorded next to it. Exact version tags only — `:latest` is forbidden and machine-checked.

| Service | Pinned reference | linux/arm64 per-arch digest | Verification source (fetched 2026-12-20) |
| --- | --- | --- | --- |
| Jellyfin | `jellyfin/jellyfin:10.11.11@sha256:aefb67e6…2b35db` | `sha256:7536c1009c6ea50dadd2b244165efb357504ca0f2670abefbceb1c773cc7e13d` | <https://hub.docker.com/v2/repositories/jellyfin/jellyfin/tags/10.11.11> |
| Seerr | `seerr/seerr:v3.5.2@sha256:aadee014…6549be2` | `sha256:1d675c282584c86039a4c883f9b2bbb408da8921994a301d0e1f1c4e87d3f123` | <https://hub.docker.com/v2/repositories/seerr/seerr/tags/v3.5.2> |
| Radarr | `linuxserver/radarr:7.0.3.10918-ls331@sha256:07d984c2…02d994` | `sha256:4403963f571d8c206211fd507e898fce3a038b425f567a6c0e0d32ab244c0f3e` | <https://hub.docker.com/v2/repositories/linuxserver/radarr/tags/7.0.3.10918-ls331> |
| Sonarr | `linuxserver/sonarr:4.0.20@sha256:cc6192b3…51cb56ec7` | `sha256:e1668e1e09b5d5ec61497141a4141568bfad8e823803769ee8aa9fd00502519e` | <https://hub.docker.com/v2/repositories/linuxserver/sonarr/tags/4.0.20> |
| Prowlarr | `linuxserver/prowlarr:3.1.0@sha256:1aa1afd6…a64c2df0e0` | `sha256:cb5e3b2625a3066faeecd8b532f83e02c08758e9b2cc1cfd7beabbc0210a81d6` | <https://hub.docker.com/v2/repositories/linuxserver/prowlarr/tags/3.1.0> |
| Bazarr | `linuxserver/bazarr:v1.6.3-ls377@sha256:eadd1574…d3fdb` | `sha256:b0e89476681f11cb6247594713201bd9c70311ae2a34e2ea898de05a18f05b0b` | <https://hub.docker.com/v2/repositories/linuxserver/bazarr/tags/v1.6.3-ls377> |
| qBittorrent | `qbittorrentofficial/qbittorrent-nox:5.3.1-lt1-1@sha256:ffef2b46…4a3cc2be5` | `sha256:a0f9d3d9bbfa1f9bdfb299c996f261eb6101b3c3e3d938c81e9734ea43f4d8b5` | <https://hub.docker.com/v2/repositories/qbittorrentofficial/qbittorrent-nox/tags/5.3.1-lt1-1> |

**Survey discrepancy found and corrected during re-verification (recorded here and in
`.env.example`):** the survey suggested pinning the Radarr stable channel as
`7.1.1.11035-lsNNN`. The registry shows `7.1.1.11035` is the **develop** branch build
(`develop-7.1.1.11035-ls283`); the stable channel (what `latest` tracks) is upstream
**7.0.3.10918**, pinned here as `7.0.3.10918-ls331`. The survey's own `latest` arm64 digest
(`sha256:4403963f…`) matches this stable tag, so the survey's *evidence* was correct and only
its version inference needed the fix. For Bazarr the stable channel tag is `v1.6.3-ls377`;
the `-development` tags share the version string but carry different digests and track betas —
avoided, as the survey required.

**Not yet verified (Pi-gated):** whether each image pulls and starts on Docker/ARM64 Debian 13,
healthcheck binaries inside the images (`curl` presence is assumed — verify at deployment and
switch to `wget`-form if an image lacks it), health-endpoint auth behavior (qBittorrent
`/api/v2/app/version` unauthenticated), and non-root operation of the `jellyfin`, `seerr` and
`qbittorrent` services via the `user:` directive.

## 3. Deployment prerequisites (Pi-gated — none of this happened on the dev host)

1. **Owner approval** for the deployment task itself (this task is R1 authoring-only; the
   deployment is R2-gated per the brief).
2. Docker Engine + Compose v2 installed and validated on the Pi (DEVELOPMENT_PLAN Phase 2).
3. A volume **registered** in the A2 storage registry (state `registered`), mounted at a
   stable mount point — this becomes `MEDIA_ROOT` — and a protected location for
   `CONFIG_ROOT` (system storage or a specifically protected volume, §11.1).
4. `media/.env` created from `.env.example` with real values (never committed).
5. Directory layout created on the managed volume:
   `${MEDIA_ROOT}/downloads/staging`, `${MEDIA_ROOT}/downloads/completed`,
   `${MEDIA_ROOT}/library/movies`, `${MEDIA_ROOT}/library/series` — owned by the dedicated
   media service account (`MEDIA_UID`/`MEDIA_GID`, distinct from every backup/control-plane/SMB
   account).
6. `python media/validate_compose.py` run on the Pi before the first `docker compose up`
   (the validator is stdlib-only and host-agnostic).
7. Any port exposure beyond the loopback default is an **R3 owner decision** (AGENT_SYSTEM
   §2 rule 3): set `BIND_ADDRESS` to the LAN/Tailscale interface only after explicit approval.

## 4. Service-group isolation (ARCHITECTURE §11.1, §14)

* This project is one Compose project (`olympus-media` network, `driver: bridge`). Backup
  services (A5) are a separate project on a separate network; a media crash must not stop
  backup services and vice versa.
* No privileged containers, no Docker socket mounts, no host networking, no host PID
  namespace, no device passthrough — all machine-checked by `validate_compose.py`.
* Every service sets `security_opt: [no-new-privileges:true]`, `restart: unless-stopped`,
  json-file logging bounded to `10m × 3`, and memory/CPU limits (§8 below).
* One dedicated media service account (`MEDIA_UID`/`MEDIA_GID`) is shared inside the media
  group; it is deliberately distinct from all other domains (ARCHITECTURE §15). §15's
  "avoid one broad UID/GID or one shared writable directory for all services" is honored at
  domain granularity: configs are strictly separated per service under `CONFIG_ROOT`, and the
  writable data areas are scoped per service (only qBittorrent writes `downloads/`, only the
  *arr apps and Bazarr write `library/`, Jellyfin mounts `library/` read-only). True
  filesystem-level per-service ownership hardening is a deployment-task concern on the Pi.
* Prowlarr mounts no media data at all; it needs only its config directory.

## 5. Storage-contract consumption rules (A2 contracts; ARCHITECTURE §7, §11.2)

1. **Paths come from the registry contract, never from devices.** `CONFIG_ROOT` and
   `MEDIA_ROOT` are mount points of registered managed volumes; `/dev/...` paths are
   forbidden and rejected by the validator. Compose mounts are env-rooted
   (`${CONFIG_ROOT}/…`, `${MEDIA_ROOT}/…`) so no host path is baked into the repo.
2. **Verify before every write session.** Per `storage/README.md` §7 ("Contract for A4"):
   obtain `expected = registry.expected_identity_for(mount_point)` and call
   `WriteGuard.assert_write_allowed(mount_point, expected, purpose=…)` before each download
   start, import or subtitle write. On `MountAbsentError` / `IdentityMismatchError` /
   `IdentityUnknownError` / `ProbeUnavailableError`: stop the job and surface the decision —
   never retry into a bare directory (no root-fallback writes, §11.2).
3. **Mark and resume through the registry.** When the guard reports an absent mount for a
   registered path, mark the volume `unavailable`; resume (`mark_reavailable`) only after
   `verify_expected_volume` succeeds — identity first, never the path alone (§7.6).
4. **Staging vs completed import are separated** (`downloads/staging` → `downloads/completed`
   → `library/…`) but all under ONE `MEDIA_ROOT` so imports can hardlink (§8.2). qBittorrent
   incomplete-path stays inside `downloads/staging`.
5. **Thresholds before scheduling downloads** — `storage.thresholds.evaluate_thresholds(...).behaviors`:
   pause new downloads at `protection` (≥ 90 %), stop non-essential writes at `emergency`
   (≥ 95 %), require the reserve check at/above `critical` (≥ 85 %). `allow_existing_streams`
   is always true — thresholds never interrupt a running stream.
6. **No destructive cleanup automation** (role rule). qBittorrent's "remove torrent/data"
   automations stay off; retention is a policy decision recorded separately.

## 6. Download preflight + throttling integration INTERFACE (executor is a LATER task)

This section defines **what the future executor must implement and obey** — it consumes the
`monitoring` package (SPR1-A7-01, reviewed by SPR1-A8-06); nothing here executes today.

**A. Storage preflight (§7.5) — before a download is accepted or started**, the executor
checks: destination volume identity + mount state (rule 2 above), available bytes + reserved
headroom, the media allocation quota (`registry.allocation_summary`), the current queue and
incomplete-download footprint, that the target path resolves to the intended volume, and
filesystem writability/health. Unknown size ⇒ conservative configurable reservation, rechecked
continuously, pause when the reserve is threatened.

**B. Admission consumption — the executor consumes, never recomputes.** The throttling
executor calls `monitoring.evaluate_admission(snapshot, policy)` and acts on the resulting
`Decision`:

| `Decision` field | Executor obligation |
| --- | --- |
| `outcome` (`allow` / `allow_with_warning` / `temporarily_reject`) | New playback admission only; a `temporarily_reject` must not pause active work by itself. |
| `recommended_actions` (§9.2 order) | `throttle_pause_background_downloads` maps to qBittorrent global-rate limiting / pausing; `defer_library_and_maintenance` maps to postponing *arr scans/refreshes; apply in the given order; treat actions as no-ops when the referenced workload is not running (SPR1-A8-06 INFO-2). |
| `alternative` (`direct_play` / `lower_bitrate` + `max_bitrate_kbps`) | Surfaced to the user; never silently forced. |
| `retry_advisable` | True ⇒ retain the request and suggest retry; False ⇒ report the permanent reason. |
| `reasons` (stable codes) | Logged verbatim with the action taken — admission decisions are logged with their reason (Phase 9 gate). |

**C. Hardening notes from review SPR1-A8-06 that this interface MUST respect:**

* **LOW-1 — priority order is a sequence.** `WorkloadPriorityPolicy(order=…)` accepts a
  list/tuple only: every permutation is valid but unordered iterables (e.g. `set`) produce
  process-dependent order. Any future config loader that persists the §9.3 priority order
  must round-trip it as a **sequence**, never a set.
* **LOW-2 — malformed `active_streams` is rejected, not coerced.** Telemetry adapters
  building `ResourceSnapshot` must pass real tuples; passing `None` for `active_streams` /
  `background_workloads` raises `SnapshotError` rather than meaning "nothing active". An
  adapter that cannot see streams must surface `Reading.unknown()`, which fails closed, not
  an empty list that could inflate caps.
* **LOW-4 — I/O hygiene.** The `monitoring` package is pure (no I/O, AST-checked). All I/O
  of the throttling feature — reading qBittorrent state, calling its WebUI API, reading
  `/proc`, writing audit lines — lives in the executor/telemetry layer, OUTSIDE the pure
  package, and the purity test stays mechanically enforced as that package grows.
* Executor-side qBittorrent control (pause/resume, `setGlobalDownloadLimit`) needs the WebUI
  credentials and API — those are Pi-deployment configuration (secret store, §14), never
  repository content.

**D. What is explicitly deferred:** the executor implementation, telemetry adapters,
credential wiring and any qBittorrent API call are later tasks (Phase 9 / brief SPR1-A7-01
consumers). This task authors the interface contract only.

**E. Planner layer (`media/throttling.py`, SPR1-A4-02).** A pure, I/O-free planner turns the
admission `Decision` into an ordered, validated `ThrottlingPlan`: §9.2 order enforced as a
subsequence of the canonical sequence (unknown, duplicated, out-of-order actions and
`reject_new_streams` outside a rejection outcome are rejected, never coerced); the
§9.2 #2 download step is expanded per §9.3 priority into deterministic per-class steps
(default yield order: `seeding` before `media_downloads`); every step carries the workload
class and its 1-based §9.3 priority rank. Priority input must be a SEQUENCE of the eight
workload classes (a documented `WorkloadPriorityPolicy` or an equivalent list/tuple) — sets
and other unordered iterables are rejected (A8-06 LOW-1). Plans are data: no execution, no
I/O, identical inputs produce identical plans. The planner is written against the DOCUMENTED
Decision contract shapes and does not import `monitoring`; while SPR1-A7-02 hardens the
`monitoring` package in parallel it inherits those hardened behaviors automatically once
integrated, and `tests/media/test_throttling_plan.py::ContractCrosscheckTests` pins the
planner's documented constants against the live package so any shape drift fails the build.

**F. Transport interface (`media/transport.py`, no real client — SPR1-A4-02).** The executor
boundary: abstract `ControlTransport` (pause/resume/limit downloads per workload class,
defer/resume library maintenance, backup-delegation hand-off, surface rejection, notify
admin), `TransportMapping` (deployment-tunable limit-vs-pause choice; conservative
placeholder rate 2048 kbps — not a measured value, §9.5 replaces it), and `apply_plan` /
`apply_release` mapping validated plan steps onto transport calls with a deterministic call
log (in-memory `FakeTransport` for tests). §9.2 #1 (`preserve_active_streams`) is a
guarantee, never a control call; §9.2 #4 is recorded as a hand-off — **the media transport
never controls backup services**. The real qBittorrent WebUI / *arr API wiring (credentials,
endpoints, retries) is Pi-gated deployment work that implements this interface and consumes
`apply_plan` unchanged.

## 7. Request-to-playback workflow (ARCHITECTURE §8.2)

1. User submits a movie/series request in Seerr (general users have no access to automation
   UIs — §7 below).
2. Request policy checks permissions and quotas.
3. Admin approval applied when configured (`approve_requests` capability holders).
4. Automation (Radarr/Sonarr) selects an allowed quality profile
   (`change_quality_profiles` is admin-only; general users never set it).
5. Download queued **after** storage and resource preflight (§6 above; §9.1 admission).
6. qBittorrent writes only to `${MEDIA_ROOT}/downloads` on the assigned managed volume.
7. On completion the *arr app imports (hardlink when same filesystem, else copy/move — see
   below) into `${MEDIA_ROOT}/library`, and the import is verified.
8. Library scan / metadata refresh runs in Jellyfin.
9. The user receives a completion notification.

**Hardlinks (§8.2):** staging/completed/library are subdirectories of ONE managed volume, so
source and destination usually share a filesystem and hardlinks are possible — configure the
*arr apps to "hardlink/copy" so a failed import never destroys the download. When the library
and the download volume are on DIFFERENT volumes, a hardlink is impossible: the system must
copy or move and account for the temporary duplicate space (preflight B in §6 covers it).

## 8. Resource budget (8 GB Raspberry Pi 5 — conservative placeholders)

Not measured values (§9.4/§9.5: "Do not promise a fixed number of streams before
benchmarking"). Group worst case 5.76 GB of the 8 GB, leaving headroom for control plane,
backup group, monitoring and the OS; typical usage is far lower.

| Service | memory limit | cpus | pids_limit | Rationale |
| --- | --- | --- | --- | --- |
| Jellyfin | 2048M | 2.0 | 512 | Playback is the user-facing critical path; software transcoding stays disabled (§9.4; admission policy caps transcode streams at 0). |
| qBittorrent | 1024M | 1.0 | 512 | Scales with torrent count; bounded to protect disk I/O for playback. |
| Bazarr | 768M | 0.75 | 256 | Python app; heavier features (Whisper etc.) stay off until measured. |
| Radarr / Sonarr | 512M | 0.75 | 256 | .NET apps, steady-state light. |
| Seerr | 512M | 0.5 | 256 | Node.js request UI. |
| Prowlarr | 384M | 0.5 | 256 | Indexer sync only. |

Stream caps come from the admission policy (2 Direct Play / 0 transcode / 2 total, locked
behind `requires_benchmark_evidence`) — a third stream or any transcode slot is mechanically
unavailable until §9.5 benchmark evidence exists and the flag is cleared deliberately.

## 9. Routing expectations and admin-only automation access

**Routing (gateway is a later task).** The reverse proxy (Caddy 2.11.9-alpine proposed by the
survey, platform group) is the unified entry point (§5). Until it exists, the group binds
published ports to `${BIND_ADDRESS}` — loopback by default — so access happens through an SSH
or Tailscale tunnel only. **Seerr keeps its supported standalone port 5055**: subpath/BASE_URL
support is an unverified survey [U] item (ARCHITECTURE §5 note); subpath routing is not
planned until confirmed on the Pi. Jellyfin 8096, Radarr 7878, Sonarr 8989, Prowlarr 9696,
Bazarr 6767, qBittorrent WebUI 8080 (configurable), BitTorrent listener 6881 TCP+UDP.

**Access mapping to identity capabilities** (capability ids from `identity/README.md` §4.1;
enforcement = gateway route protection + each app's own authentication, §5 "Use each
application's own authentication in addition to gateway protection"):

| Surface | Who may reach it | Enforcing capability |
| --- | --- | --- |
| Jellyfin UI/API | General media users + Media Administrators | `browse_permitted_library`, `stream`, `personal_watch_history_and_continue_watching` |
| Seerr UI | General media users + Media Administrators | `submit_movie_series_request` (+ approval UI behind `approve_requests`) |
| Radarr / Sonarr | Media Administrators (admin/service account) | `manage_download_queue`, `change_quality_profiles` |
| Prowlarr | Media Administrators (admin/service account) | `manage_download_queue` (indexer administration, §8.2) |
| Bazarr | Media Administrators (admin/service account) | `change_quality_profiles` (subtitle policy) — write scope in UI terms |
| qBittorrent WebUI | Media Administrators (admin/service account) | `manage_download_queue` |
| Delete/move library files (any surface) | Media Administrators only | `delete_or_move_library_files` |
| User administration | Media Administrators — via the Phase 5 platform/identity admin surface (no media-service UI in this compose group) | `manage_media_users` |
| Resource/status details | Media Administrators (full), general users limited | `view_system_resource_details` vs `view_limited_system_status` |

The Phase 5 API/gateway must check the exact capability per surface (no implicit subsumption —
`identity/README.md` §8 Q3). Platform Administrators hold no media-domain capabilities
(`identity/README.md` §3 Q1): operating these services as a person requires the Media
Administrator role.

## 10. Stream-while-downloading (ARCHITECTURE §8.3 — optional capability, never a guarantee)

Sequential download ordering and prioritized first/last pieces MAY allow early playback, but:

* seeking into unavailable sections can buffer;
* some containers need metadata that arrives late;
* some codecs/clients force transcoding — which the admission policy forbids by default on
  the Pi;
* a partial file can be corrupt or incomplete.

Therefore: the UI must expose an explicit **"in progress / partial media"** state and never
present a partial item as a completed library entry (imports happen only after the *arr app
verifies the download). If a stream cannot be served reliably, the user is told — no repeated
buffering loops. Nothing in this compose project enables or guarantees early streaming; it is
a runtime capability to be validated on the Pi (Phase 11 mixed-workload tests) and admitted
through the §6 interface.

## 11. Secrets handling (ARCHITECTURE §14)

* `.env` is generated from `.env.example` on the deployment host and is gitignored — no
  secrets in the repository (validator warns on any secret-shaped key with a value).
* Application credentials (Jellyfin/Seerr accounts, *arr API keys between the apps, qBittorrent
  WebUI password) are set once in the apps' own UIs/config on the Pi and backed up encrypted
  with the configuration (§11.3); the repo never sees them.
* qBittorrent's temporary initial WebUI password (printed in its log on first start) must be
  replaced at setup time; the WebUI is loopback/gateway-only, never LAN-exposed by default.

## 12. Validation tooling and tests

```powershell
# validate the authored artifacts (from the repository root; also runs on the Pi pre-deploy)
python media/validate_compose.py

# unit + artifact tests (both dev runtimes)
python -m unittest discover -s tests/media -v
& "C:\Users\mahmudu.hasan\.dsh\dsh-runtimes\dsh-primary-runtime\dependencies\python\python.exe" -m unittest discover -s tests/media -v
```

`tests/media/` covers the YAML-subset parser, every invariant rule with synthetic fixtures,
the env-template contract, and a full run of the checker against the authored files
(acceptance criterion 2). Evidence records per suite run follow `tests/README.md` §3
(`docs/evidence/YYYYMMDD-SPR1-A4-01-<runtime>-env.json` + `-suite.log`).

## 13. Explicitly unverified items (summary)

* Everything runtime: image pull/start/behavior on Pi 5, healthcheck binaries and endpoint
  auth, non-root `user:` operation, compose interpolation behavior on the installed Compose
  version — Pi-gated (Phase 2/7).
* Seerr subpath/BASE_URL support — survey [U]; standalone port 5055 assumed.
* qBittorrent libtorrent v1 vs v2 behavior on the Pi (v1 `-lt1-1` pinned as the conservative
  default; survey §4 question 5) — revisit with A7 measurements.
* Jellyfin hardware-accel (V4L2) in containers — [U]; software transcode disabled by policy.
* Resource-limit numbers are engineering placeholders pending §9.5 benchmarks (A7/A9).
