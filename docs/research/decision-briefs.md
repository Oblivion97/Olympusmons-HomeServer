# Decision Briefs — SPR2-A1-04 (Owner-Decision Items)

- **Task ID:** SPR2-A1-04
- **Role:** A1 Repository Scout / Systems Analyst (research mode)
- **Date:** 2026-12-23
- **Status label:** documentation-level research — **NOT validated on target hardware**
- **Scope:** (1) versioned PC-backup tool (ARCHITECTURE §10.2 "versioned backup tool" row;
  DEVELOPMENT_PLAN §11 Phase 8 — complements integrated Syncthing posture in `backup/README.md`);
  (2) Pi 5 watchdog/UPS options (ARCHITECTURE §11.4; DEVELOPMENT_PLAN §13 "watchdog only after
  safe behavior verified" rule).
- **Deliverable:** decision briefs for the OWNER to choose; no implementation, no device ops.

---

## §1 Context (from repo documents)

### 1.1 Topic 1 — the "versioned backup tool" decision

Requirements that bind the choice (all quoted from repo docs):

- ARCHITECTURE §4 diagram (line 124) lists **"Versioned backup tool"** and **"PC backup client"**
  as Backup-application components alongside Syncthing/SMB; §10.1 demands "PC folder backup and
  version history", "File restore and previous-version restore", "Integrity checks and restore
  tests", "Per-user private backup areas", quotas, retention.
- ARCHITECTURE §10.2 (normative): *"For PC backups, use a backup method that preserves versions
  and supports reliable restore. SMB is a transport/share, not by itself a backup strategy."*
  and *"Do not automatically prune the only copy of a file without a clear retention policy and
  user-visible reporting."*
- ARCHITECTURE §20 decision table: Backup = **"Syncthing, SMB and versioned backup strategy"**;
  §10.3 3-2-1: at least one isolated/off-site copy for irreplaceable data, restores verified
  periodically.
- ARCHITECTURE §16 (Updates policy): any new tool must have release notes + ARM64 compatibility
  reviewed before it enters the stack; §18 risk table: "ARM64 image unavailable → verify before
  selecting stack".
- DEVELOPMENT_PLAN §11 (Phase 8) work items: "Configure PC backup and version history", "Add
  integrity verification", gate: *"A PC test file backs up and retains a previous version."*
- DEVELOPMENT_PLAN §18 checklists: weekly "Perform scheduled integrity checks", monthly "Verify a
  sample restore" — the chosen tool must make both cheap to run and scriptable.

Existing posture (backup/README.md, R1 authoring-only): Syncthing is the **integrated sync** layer
— receive-only server folders + `trashcan`/`staggered` versioning into `.stversions`, per-user
isolation `BACKUP_ROOT/users/<user>`, SMB as transport only, fail-closed pruning (no delete
executor), `recovery.py` §11.3 manifest. The "versioned backup tool" row is explicitly the
**complement** of this: an agent-driven, deduplicated, encrypted, verifiable PC→server backup with
its own snapshot history (git-ignored `.env` never in scope; §10 secrets rules apply).

Deployment shape that constrains candidates: server side = Debian 13 trixie ARM64 on the Pi
(apt-installable preferred); client side = **Windows PC (owner's primary machine)**; per-user repos
must preserve the per-user isolation model (§3 layout); an 8 GB Pi can host any of the candidates
(size-wise) but repo `check` runs must be scheduleable as the weekly integrity job.

### 1.2 Topic 2 — watchdog / UPS decision

Requirements that bind the choice:

- ARCHITECTURE §3 (line 77): "Add a UPS or another safe-shutdown solution where practical."
- ARCHITECTURE §11.4: *"Use a watchdog where supported and configured safely"*; *"Use a UPS or
  controlled shutdown where feasible"*; on boot validate volumes before dependent services; never
  automatic destructive fsck; admin intervention for ambiguous volumes.
- ARCHITECTURE §20: Reliability = "Isolation, health checks, **watchdog** and recovery".
- DEVELOPMENT_PLAN §13 (Phase 10) rule (the gate on this whole topic): *"Configure watchdog only
  after safe behavior is verified."* §13 also requires "Test host reboot and missing-drive
  startup". §17 acceptance: "Reboot recovery checks storage identity".
- platform/README §8 + `platform/controlplane.service`: the control plane is a **host systemd
  service** (ADR-0001) with `Restart=on-failure` + `RestartSec=5s` and a `/healthz` liveness
  route (platform/README §1) — **no `WatchdogSec=` today**. This unit file is the touchpoint for
  any systemd-software-watchdog work; the sd_notify side (the app calling `WATCHDOG=1`) is a
  controlplane implementation item, not a unit-file-only change.

The two sub-decisions are separable: (a) **power-loss handling** (UPS hardware + orderly shutdown)
is hardware-dependent; (b) **hang handling** (watchdog) is partially authorable now at
documentation/unit level while its *enablement* stays Phase-10-gated by §13's rule.

## §2 Topic 1 — Versioned PC-backup tool: options matrix

Evidence classes (same convention as `arm64-image-survey.md`): **[D]** = fetched primary
documentation/package page; **[U]** = unverified this session. All fetches 2026-12-23.

### 2.0 Candidate matrix

| Criterion | restic | BorgBackup (borg) | Kopia | Duplicati |
|---|---|---|---|---|
| Debian 13 (trixie) server apt package | **Yes — `restic` 0.18.0-1(+b4)**; arm64 pkg 7.1 MB / installed 23.0 MB [D] packages.debian.org/trixie/restic | **Yes — two packages**: `borgbackup` 1.4.0-5 (arm64 installed 3.6 MB) and `borgbackup2` **2.0.0b19-1 (BETA)** (arm64 installed 4.4 MB) [D] /trixie/borgbackup, /trixie/borgbackup2 | **No — "No such package"** [D] packages.debian.org/trixie/kopia (install via upstream apt repo / binary; third-party channel) | **No — "No such package"** [D] packages.debian.org/trixie/duplicati (upstream .deb only; Mono-based) |
| Windows client (owner's PC) | Official `restic.exe` (0.20.0 notes: "The Windows build with Go 1.26 was also fixed" [D]; choco/scoop/winget) [U — binaries not re-fetched] | Official Windows builds (2.0.0b25 notes: standalone `borg-*-gh.exe` per platform [D]) + WSL guidance [U] | Official Windows installer + GUI [U] | Windows MSI installer + tray + winget flow, per-user source picker (canary notes [D]) — GUI-first client is its home turf |
| Client-initiated over SSH/SFTP vs local repo on mounted path | Both: `sftp:` / `rest:` server / local [U — doc page not fetched] | Push over SSH (`borg serve`, `command=`-restricted keys — quoted from [D] page); local path OK | Both modes; server mode documented [U] | Designed around its own HTTP/`duplicati-server` model; target types incl. local/SFTP/WEBDAV [U] |
| Deduplication | Content-defined packs, dedup before write [D — trixie page description quoted] | Yes, chunk-based [D] | Yes, content-addressed [U] | Yes, block-level [U] |
| Encryption | Yes — crypto against untrusted storage; repo format v2 in 0.17+ [D page description + release notes] | Yes — authenticated encryption [D] | Yes — AES-256-GCM/ChaCha20 by default, client-side [U] | Yes — AES-256 or GPG [U] |
| Snapshot/version model | Immutable snapshots; `forget --keep-*` policy with `--prune` [U] | Archives per run; `borg prune` with retention spec [U] | Snapshots; retention policy [U] | Versions via block diffing; auto-delete older versions [U] |
| **Single-file restore** (§10.1/§10.2 "reliable restore") | `restic restore -i <regex>` / restore whole tree; per-file restore is core UX [U] | `borg extract <repo>::<archive> path/to/file`; also FUSE mount [U — 2.x changed to `borg mount`/extract syntax] | `kopia restore` incl. single file; mount UI [U] | GUI restore wizard, per-file [U] |
| Verification / integrity | `restic check` (+ `--read-data-subset`); **0.20.0 adds filter-scoped `check`** (PR #3326, [D] release notes) | `borg check` [U] | `kopia snapshot verify` / GC [U] | `Duplicati.CommandLine.exe verify` / built-in consistency check [U] |
| Per-user repo suitability | One repo per user under `BACKUP_ROOT/users/<user>/pc-repo` trivially; `restic` needs only the directory; **password per repo = per-user crypto isolation**, even if filesystem isolation were bypassed [design note] | `borg serve` per user over SSH; `borgbackup2` in Debian explicitly beta-flagged [D] | Per-user repos OK but requires its own server daemon config [U] | Per-user DB+targets heavier; GUI-per-user awkward [U] |
| 8 GB Pi footprint | Server side trivial (binary ~23 MB installed; CPU/bandwidth during `check` is the real cost — `--read-data-subset` bounds it [U]) | Similar; borg 1.4 needs matching client API version — the **version-skew trap** (see 2.1) | Server binary fine, but non-apt install path adds update burden [D absence confirmed] | Mono runtime heaviest footprint; non-apt [D absence confirmed] |
| Maintenance activity | **v0.20.0 released 2026-11-19** (active; security fixes in restore path, repo-v2 hardening) [D] github.com/restic/restic/releases | stable line: **1.4.5 (2026-07-19/31)**, 1.4.6rc1 (2026-11-16) says *"quite some upcoming important security fixes … will be put into the final 1.4.6 release soon"*; **2.0 still beta** (2.0.0b25 2026-09-28: *"do not use this on production backup repositories"*); Debian ships 1.4.0 — 5 releases behind [D] github.com/borgbackup/borg/releases.atom | **v0.23.1 (2026-06-16)** — bugfix for *"a rare race condition which might lead to a data loss — an upgrade is recommended"* (#5371); v0.23.0 (2026-05-14) had a **BREAKING** server-security change (insecure server restricted to loopback) [D] github.com/kopia/kopia/releases.atom | **Very active**: canary v2.4.2.101 (2026-12-18), beta v2.4.2.0 (2026-12-05); new Windows-native features (VSS disk-image backup, retention `--keep-size`, Prometheus reports); DB-format up/downgrade scripts ship with releases [D] github.com/duplicati/duplicati/releases.atom |
| License / language | BSD-2 / Go static binary | BSD-3 / Python | permissive / Go | LGPL / C# .NET (current builds are native, not Mono — canary notes show MSI/pkg/deb per-platform packages) | [U — licenses not re-fetched] |

### 2.1 Candidate detail

**restic** — [D] fetched pages: `packages.debian.org/trixie/restic` (0.18.0-1, arm64 available;
description enumerates exactly the §10.1 properties: multiple revisions, encryption, dedupe,
verifiability — *"Much more important than backup is restore"*), `restic/releases.atom` (0.20.0,
2026-11-19: security fixes to `restore` path handling — symlink-write-through rejection #22180 —
plus repo format v2, zstd compression levels, `check` scoped by snapshot filters #3326).
Version-skew note: restic client/server and repo-format compatibility managed explicitly upstream
(repo v1 default, v2 opt-in since 0.17 [U — CHANGELOG]); **no Debian trixie repo-v2 exposure**:
the apt package (0.18.0) can create v1 repos and read v2 with `--no-verify`-style caveats [U].
Gap: apt 0.18.0 vs upstream 0.20.0 (2026-11-19) — the 0.20.0 **restore security fixes** are NOT in
the trixie package; if repos written by newer clients are checked/restored by the server's
0.18.0, restore of hostile trees is the exposed path [D version data + D release notes; risk
reasoning = analysis, [U] for exact backport status — tracker.debian.org not fetched].

**BorgBackup** — [D] trixie pages: stable `borgbackup` **1.4.0-5** (old stable line; Python 3.13
only) + `borgbackup2` **2.0.0b19-1 explicitly beta** ("may break compatibility with the final 2.0
release"). The trixie page text itself warns *"the server and the client should be on the same
version … might result in 'incompatible API version' error messages and a non-working backup"*.
Upstream release feed [D]: the 2.0 line was **still beta through 2026** (b20 2025-12 → b25
2026-09, each with "do not use on production repositories"), and 1.4.x sits at 1.4.5 (2026-07)
with 1.4.6rc1 (2026-11-16) explicitly announcing *upcoming important security fixes* — i.e. Debian's
1.4.0-5 is several security-relevant releases behind on both lines. Consequence for our shape
(Windows PC client → Pi server): a Windows borg 2.x client against trixie's 1.4.0 server hits
exactly the API-version trap; running beta `borgbackup2` as the server violates §16 "reviewed,
maintained" posture. Verdict input: strong tool (prune, mount, `check`) but its Debian-13 pairing
story is currently bad; revisit when 2.0 stable lands in Debian.

**Kopia** — not in trixie [D]. Windows GUI + repository-server mode is attractive UX for the
owner, and upstream is actively maintained (v0.23.1 2026-06-16 [D]) — though that release fixed a
*rare data-loss race* and v0.23.0 carried a breaking server-security default change [D], i.e. the
tool wants staying current on releases, which for a non-apt package means owning that upkeep.
Cost for us: third-party apt repo (extra supply-chain + update path outside Debian review), own
daemon for repo-server mode, and its retention/verification story needs the same Phase-8 mapping
work as restic with less CLI scripting ergonomics for our pure-Python control plane [analysis].

**Duplicati** — not in trixie [D] for the *server* side, but note: Duplicati is **client-side
heavy** by design — its server component (web UI + scheduler + SQLite local DB) runs where the
backup is *initiated*, i.e. on the **owner's Windows PC**, and only the encrypted chunk files land
on the Pi (any target: local path/SFTP/WebDAV...). That inverts the packaging question: what must
exist on the Pi is a *target*, not a Duplicati package [analysis of its documented architecture —
[U] detail re-verification]. Upstream is very active (canary 2026-12-18 [D]) with genuine
PC-backup strengths: Windows VSS snapshot providers (Native, works on Arm64/x86/x64), disk-image
backup, `--keep-size`/retention policy, browser single-file restore download, Prometheus metrics.
Costs for our shape: C#/.NET stack outside Debian review; per-user isolation = per-user GUI/server
instances or CLI-per-user complexity; its verification model (test-file downloads, "recreate"/
compact) is heavier ops than `restic check --read-data-subset`; the local DB is a second state
object that can drift from the target (upstream ships DB downgrade tooling precisely because of
this [D]). Verdict input: strong *client* candidate, weak fit as the integrated piece of a
control-plane-driven per-user scheme; keep as owner's "personal PC GUI backup" alternative if
they prefer a GUI over scripted restic.

**Successors / notes searched** [U for all — no successor found that supersedes restic in the
self-hosted ARM64 + Windows niche by 2026-12; restic itself absorbed the "simple rest-server"
story (`restic/rest-server`, and `restic-rest-server` exists in trixie as a related package [D —
confirmed: 0.13.0-2, arm64, its own page fetched)]). Alternatives considered and excluded with reason
in §4 (Restic profile: `rdiff-backup` exists in trixie [D — listed on restic page] but its
delta-chain restore model is weaker for single-file-restore-from-any-version; `mrb`, `backuppc`,
`amanda` are server-pull designs not matching per-user client-push isolation [analysis]).

**Release-maintenance data (fetched 2026-12-23):** restic v0.20.0 2026-11-19 [D]. Borg: 1.4.5
2026-07-31; 1.4.6rc1 2026-11-16 warns *"quite some upcoming important security fixes currently
still being worked on"* — i.e. trixie's 1.4.0 predates 1.4.1–1.4.5 incl. a 1.4.5 low-severity
security fix; 2.0 line still beta with **breaking storage changes** through b25 (2026-09-28:
"first release with PACKS … expect alpha quality") [D] releases.atom. Kopia v0.23.1 2026-06-16
fixes *"a rare race condition which might lead to a data loss — an upgrade is recommended"*;
v0.23.0 had a **BREAKING** change restricting the insecure server to loopback [D] releases.atom.
Duplicati: v2.4.2.101_canary 2026-12-18 + 2.4.2.0 beta 2026-12-05 — very active; current releases
add ARM64 Windows VSS support, browser single-file restore download, `--keep-size` retention,
Prometheus metrics export, and **major restore-path security hardening** (path-traversal link
resolution, unencrypted-volume refusal) [D] releases.atom — evidence the tool is maintained, and
also that its threat-model issues are being fixed in canary, not in a Debian-reviewed package.

REMAINING: none — all matrix cells filled or explicitly [U].

## §3 Topic 2 — Pi 5 watchdog / UPS options

### 3.1 What is actually supported on Pi 5 + Debian 13 (verified)

**(a) Hardware SoC watchdog — present and on by default.** The Raspberry Pi firmware/DT
configuration documents `dtparam=watchdog` — *"Set to 'off' to disable the hardware watchdog
(default 'on')"* [D] raspberrypi/linux `rpi-6.12.y` `arch/arm/boot/dts/overlays/README`, base-DTB
parameter section (same file carries Pi 5 / 2712-specific params, e.g. `rtc … (2712 only)`).
This is the Broadcom BCM2835-style on-SoC watchdog exposed as `/dev/watchdog*`. Whether the
`bcm2835_wdt` driver actually registers `/dev/watchdog0` on a Trixie ARM64 Pi 5 image: **[U]**
(device check; expected — not assumed).

**(b) systemd has first-class hardware-watchdog ownership.** `systemd-system.conf` (systemd 263
man page; trixie ships systemd 257 — directive names unchanged since v198 [U for the exact
Trixie version]): `RuntimeWatchdogSec=` programs the hardware watchdog to reboot if PID 1 stops
contacting it (systemd pings at ≤ half the timeout); `RebootWatchdogSec=` (default 10 min) is a
safety net so a *stuck reboot* still completes; `WatchdogDevice=` defaults to `/dev/watchdog0`;
`RuntimeWatchdogPreSec=`/`RuntimeWatchdogPreGovernor=` allow a pre-timeout action (e.g. panic)
where the driver supports it [D] freedesktop.org systemd-system.conf.html.
→ **System-level hang handling = `RuntimeWatchdogSec=` in a drop-in. No extra daemon needed.**

**(c) Per-service software watchdog: `WatchdogSec=`.** systemd.service man page [D]:
the service must call `sd_notify(3)` with `WATCHDOG=1` regularly; exceeding the timeout places the
unit in failed state and terminates it with `SIGABRT`; `Restart=on-failure` (already in
`platform/controlplane.service` §8.1) **covers the watchdog-triggered case** (the man-page table:
"Watchdog" row is X for `on-failure`); `WATCHDOG_USEC=` env is passed to the service so it can
auto-enable pinging; `NotifyAccess=` is implicitly set to `main`.
→ Touchpoint: our control plane is uvicorn/host service; sd_notify support from Python requires a
small integration (`sd_notify` via `NOTIFY_SOCKET`, no systemd-python needed) — **implementation
item, not a unit-file-only change**; adding `WatchdogSec=` without app-side pinging makes systemd
kill a healthy service at the timeout (§13 rule: safe behavior verified first — this is exactly
that gate).

**(d) `watchdog` package exists as the alternative runner** — `watchdog` 5.16-1.1 in trixie
(arm64 installed 306 kB): "writes to /dev/watchdog every ten seconds… runs several health checks"
[D] packages.debian.org/trixie/watchdog. For our design systemd's built-in handling (b) is
simpler and one fewer daemon; the package stays a fallback if we later want userspace health
checks (load, hung-task) driving the same `/dev/watchdog`.

**(e) `gpio-poweroff` overlay — documented mechanism, strict caveats.** Overlay README [D]
(rpi-6.12.y): drives a GPIO high/low at poweroff (incl. halt); timing 100 ms active / 100 ms
inactive / active again; *"Users of this overlay are required to provide an external mechanism to
switch off the power supply when signalled — failure to do so results in a kernel BUG, increased
power consumption and undefined behaviour"*; it also *interferes with the normal power-down
sequence (no SoC reset) and breaks GPIO3 boot-trigger*. Params: `gpiopin` (default 26),
`active_low`, `timeout_ms`. → Only meaningful with hardware that actually cuts power (UPS HAT
with load switch / poweroff circuit). Useless and harmful with the plain USB-C PSU. Whether the
overlay's legacy GPIO numbering maps cleanly onto Pi 5's RP1 GPIOs: **[U]** — verify at
deployment before anyone enables it.

### 3.2 UPS integration path (software side, verified)

**NUT is in trixie**: `nut-server` **2.8.1-5+deb13u1** (arm64 installed ~11.6 MB; "serial and USB
UPS drivers"; recommends `nut-client`, suggests `nut-cgi`, `nut-i2c`, `nut-ipmi`, `nut-modbus`,
`nut-snmp`, `nut-xml`) [D] packages.debian.org/trixie/nut-server. Upstream stable tree is 2.8.x
(manual built for 2.8.5.2105, dated 2026-12-20) [D] networkupstools.org — trixie's 2.8.1 is older
but carries a Debian point-update (`+deb13u1`), consistent with ARCHITECTURE §16 update review.

`upsmon(8)` semantics that matter to our shutdown design [D] networkupstools.org/docs/man/upsmon.html:
- `SHUTDOWNCMD` is invoked by the privileged stub when power is judged critical; `POWERDOWNFLAG`
  file signals late-in-shutdown `upsdrvctl shutdown` (power the load off) — the standard ordered
  chain: **upsmon (secondary waits for primary) → OS shutdown → power cut**.
- Roles: the Pi attached to the UPS runs `upsmon` as **primary**; other LAN devices can be
  **secondaries** (e.g. the owner's PC, later, via `nut-client`-for-Windows — existence of a
  Windows client build: [U] not verified this session beyond NUT's Windows "complete port, Beta"
  note [D] networkupstools.org docs/…/ar01s04.html).
- **`upsmon -c fsd` forces the whole shutdown sequence without touching hardware** — the
  documented safe way to *test* the Phase-10 "watchdog only after safe behavior verified" gate
  and the §11.4 controlled-shutdown path repeatedly. Also `upssched` for timed shutdowns (on
  battery N minutes → shutdown) — the realistic mode for a small HAT battery.
- Tuning knobs for ordering: `HOSTSYNC` (secondary disconnect wait), `FINALDELAY`, `SHUTDOWNEXIT`;
  FSD latches until upsd restart — relevant to test scripting.

### 3.3 UPS HAT candidates for Pi 5 — vendor status

**Finding of note:** pijuice.com now redirects to a **domain-for-sale page** (fetch refused:
"cross-origin redirect to hugedomains.com") and `github.com/PiJuice/PiJuice-Software` returns
404 as of 2026-12-23 [D — the fetch failures are the evidence]. The historically most
NUT-integrated Pi UPS vendor is therefore **not confirmable as an active product line** → treat
PiJuice as [U/risky] for a new purchase despite the still-existing GitHub org page.

Geekworm wiki (`/UPS55`) and Waveshare wiki (`/wiki/Pi5_UPS_(B)`) pages fetched **empty/404
stubs** [D — same evidence rule]; KMPEI product page fetch failed (network error). **No Pi 5 UPS
HAT could be confirmed from a primary vendor doc this session** — candidate selection below is
therefore guidance, every product claim marked [U].

What the selection will hinge on (verifiable at purchase-time, per §16 rule):
1. **Driver interface**: USB HID (plain UPS → `usbhid-ups` NUT driver) > I²C/serial + vendor
   daemon > GPIO-only "powerbank-style" (no state = worst fit).
2. **Load switching**: can it *actually cut/reapply* Pi power after a graceful shutdown
   (works with gpio-poweroff / `upsdrvctl shutdown`) and re-power on AC return (auto-on).
3. **NUT driver packaging**: vendor supplies an NUT driver or a documented sysfs → NOTIFYCMD
   bridge; otherwise we write the bridge ourselves (authorable, but more code to own).
4. Pi 5 mechanical fit (HAT on 40-pin header vs separate brick under/behind the case + active
   cooler clearance).

### 3.4 Authorable NOW (R1, this sprint) vs hardware-dependent (Pi-gated)

| Item | Now? | Shape |
|---|---|---|
| systemd watchdog **design doc** for the platform (which tier owns the dog: PID1 hardware watchdog via drop-in; per-service via `WatchdogSec=`) | **Yes** | `docs/` note + future `platform/*.conf.d/` template |
| Drop-in template `10-runtime-watchdog.conf` (`RuntimeWatchdogSec=30s`, `RebootWatchdogSec=10min`) — **commented, never enabled** | Yes | config template file, R1 |
| `controlplane.service` **annotated** `WatchdogSec=`/`NotifyAccess=` block as documented-disabled template + prerequisite note (app must sd_notify) | Yes | unit-file comment block; checker already validates unit — adding inactive comments is safe [analysis] |
| sd_notify integration spec for the control plane (pure `NOTIFY_SOCKET` datagram writer, stdlib socket — fits ADR-0001 stdlib-only core) | Yes | design note for A0/A2 follow-up task |
| **Shutdown-order document** (§11.4 / §16): UPS event → upsmon primary → `systemctl isolate shutdown.target` → volumes synced/unmounted (storage contract) → `upsdrvctl shutdown` power-off; secondary-PC ordering; test procedure via `upsmon -c fsd` | **Yes** — this is the DEVELOPMENT_PLAN §13 deliverable skeleton ("replacement-host recovery runbook" sibling) | `docs/` runbook section |
| NUT config templates (`ups.conf`/`upsd.conf`/`upsmon.conf`/`upssched.conf`) with `__TOKENS__` like the existing `smb.conf.template` pattern | Yes | `backup/` or new `platform/` config templates, R1 |
| gpio-poweroff / overlay decision record (why NOT enabled without a switching UPS; the kernel-BUG caveat quoted) | Yes | docs |
| **Enabling** any watchdog (`dtparam`, drop-in live, `WatchdogSec=` active) | **No** | Phase-10 gate: §13 "Configure watchdog only after safe behavior is verified" — verified ON the Pi, recorded as evidence |
| **Buying/fitting** a UPS HAT; NUT driver binding to real hardware; battery-runtime measurement; auto-power-on behavior | **No** | Owner purchase + Pi-gated validation |

## §4 Recommendations

### 4.1 Topic 1 — versioned PC backup

**PROPOSAL: restic, one repository per user on the backup volume, client-initiated push from the
owner's Windows PC.**

- **Server (Pi):** `apt install restic` — trixie 0.18.0-1, arm64 [D]. Repos at
  `BACKUP_ROOT/users/<user>/pc-backup/repo/`, inheriting the existing per-user isolation layout
  (backup/README §3) untouched by Syncthing.
- **Transport:** **SFTP over the existing sshd** first (no new daemon, no new port — §14 posture;
  per-user Unix accounts already exist for Samba; a `rssh`/`internal-sftp` chroot per user keeps
  each user's SSH identity inside their own subtree — deployment detail, R2). *Hardening option:*
  `restic-rest-server` (also in trixie, 0.13.0-2 [D]) provides **.htpasswd auth, per-user private
  repositories, and an append-only mode** — quoted from the Debian package description [D] — which
  is §10.2 deletion-protection enforced by the server rather than by client manners. Owner choice:
  SFTP-simple vs REST-append-only. Both need LAN-only exposure (R2/R3 as usual).
- **Client (Windows PC):** official restic.exe from GitHub releases, **pinned to the same
  version line as the server (0.18.x)** to avoid repo-format/version skew; backup via scheduled
  task (`restic backup C:\Users\<owner>\Documents ...` with `--exclude-caches`, `--one-file-system`
  analogs [U — flag names verified against docs at implementation]); repository passphrase stored
  per §10 secrets rules (secret store on the Pi side; OS credential manager on the PC side — never
  in the repo).
- **Versioning/retention:** each run is a snapshot; retention via `restic forget --keep-*` **only
  after** an approved `RetentionPolicy` exists (`backup/policy.py` already models approval
  attribution — the restic planner should be emitted from the same object, keeping fail-closed
  pruning: `forget` without `--prune` only lists [U — command semantics to verify]; execution of
  any prune stays an owner-gated R3 step exactly like the Syncthing side).
- **Integrity + single-file restore (§10.1/§10.2):** weekly `restic check --read-data-subset=…`
  (bounded CPU/IO on the Pi [U — measure at Phase 8]) feeds the backup-status surface; monthly
  restore test = `restic restore <snapshot> --target /scratch/<user>` (or `restic dump` for one
  file) + checksum compare — maps 1:1 to backup/README §9 and DEVELOPMENT_PLAN §18 monthly
  checklist.
- **Known caveat (version currency):** trixie ships 0.18.0 while upstream 0.20.0 (2026-11-19 [D])
  fixed **restore-path** issues (symlink write-through #22180) and added repo-v2 hardening. In our
  trust model (owner restores their own snapshots, repo on our own hardware) residual exposure is
  low; still: when the control plane ever *renders* restores server-side, use an upstream binary
  ≥ 0.20.0 on a reviewed path, or wait for the Debian update (§16 review rule). Recorded as
  decision-relevant, not disqualifying.

**FALLBACK: BorgBackup (`borgbackup` 1.4.0-5 apt, both ends matched-version).**
Good tool (dedupe, `check`, prune, mount), but two concrete costs today: (1) the Debian trixie
pairing trap — page text warns client/server must match or you get "incompatible API version"
errors [D], and the borg-2.x line in Debian is explicitly **beta** (`borgbackup2` 2.0.0b19 [D])
while current Windows borg builds track 2.x → version alignment is a standing chore; (2) weaker
server-side append-only story than restic-rest-server for our per-user shape. Choose borg only if
the owner prefers its fuse-mount/`prune` UX and accepts matched pinned binaries on both machines.
(Kopia/Duplicati rejected for the *server* role primarily on packaging: neither is in trixie [D] —
third-party repos are an extra supply-chain/update surface ARCHITECTURE §5/§16 discourages when an
apt-packaged equivalent meets the requirements.)

**Deployment implications:** DEVELOPMENT_PLAN §11 Phase 8 work items "Configure PC backup and
version history" + "Add integrity verification" become restic tasks; acceptance gate "A PC test
file backs up and retains a previous version" = two snapshots + restore-one-file evidence.
§11.3 recovery manifest gains nothing new (repos are *user data*, already covered by the backup
volume strategy; the restic **passwords** belong to the secret-store item — manifest category 2,
`config`, already encrypted-required [repo]). No change to the Syncthing posture: restic
complements it for the PC (block-level versioned backup), Syncthing stays the live-sync +
`.stversions` layer; the two must use separate subdirectories to avoid double-visibility.

### 4.2 Topic 2 — Pi 5 watchdog / UPS

**PROPOSAL: split the decision. (A) Author the whole watchdog/UPS control layer NOW as templates +
runbook (R1, Pi-gated enablement); (B) for power hardware, buy a USB line-interactive/mini-UPS
managed by NUT's in-trixie stack rather than a Pi 5 HAT, and keep HATs as fallback.**

- **(A1) System hang tier:** `RuntimeWatchdogSec=30` (plus `RebootWatchdogSec=` default 10min) via
  an `/etc/systemd/system.conf.d/` drop-in template, **shipped commented-out**. This uses the
  on-SoC Pi 5 watchdog (`dtparam=watchdog` default on [D]) with PID 1 as the supervisor — no extra
  daemon. Enablement = Phase 10 gate after a soak test proving systemd keeps pinging under load
  (§13 rule; §11.4 "where supported and configured safely").
- **(A2) Service hang tier:** `WatchdogSec=` block authored as documented-disabled comments in
  `platform/controlplane.service` + an sd_notify integration spec (stdlib datagram to
  `NOTIFY_SOCKET`; uvicorn-worker-safe design note). Restart interplay is already correct:
  `Restart=on-failure` restarts on watchdog expiry per the systemd.service table [D]. Ship the
  app-side ping only with a Pi-verified test; until then the unit stays as-is (crash restart only).
- **(A3) Orderly-shutdown runbook (the real §11.4 deliverable):** NUT roles on the Pi
  (`upsd` + `upsmon` primary, `nut-server` 2.8.1 apt [D]); `SHUTDOWNCMD` → standard
  `systemctl start shutdown.target`; `upsmon.conf` `MINSUPPLIES 1`, `POWERDOWNFLAG`, `FINALDELAY`;
  `upssched` "on battery > 120 s → fsd" for small batteries (USB-C PSUs brown out long before
  "low battery" on cheap HATs — [U] runtime claims; measure); shutdown-order doc wires
  pause-backups → sync/unmount managed volumes (storage contract §11.2 discipline) → power cut.
  **Test procedure without hardware: `upsmon -c fsd` drill** — documented in the upsmon man page
  as the plug-free way to exercise the full sequence [D]; plus a `watchdog-util` style soak of the
  hardware dog on a scratch SD before enabling in production.
- **(B) Hardware choice:** a **USB-HID UPS driving `usbhid-ups`** (NUT's stock USB driver, part of
  `nut-server`'s "serial and USB UPS drivers" [D]) — e.g. a small APC/Eaton/CyberPower brick.
  Rationale: driver path is in-distro and vendor-independent (exact model family support [U] —
  check NUT HCL at purchase), it powers the Pi's USB-C supply properly (the failure mode that
  kills HAT-class designs on Pi 5: HATs pass power through the GPIO/USB-C awkwardly and many
  "UPS HATs" cannot sustain 5A PD load [U — not verified per-product this session]), and it gives
  the owner's Windows PC a second NUT client later for PC graceful shutdown (NUT Windows port
  exists, "Beta" [D]). gpio-poweroff overlay: **do not use with USB brick**; it becomes relevant
  only if the chosen HAT has a load-switch — quote the kernel-BUG caveat in the runbook [D].
- **FALLBACK (hardware):** a Pi 5-specific UPS HAT **only if** the owner values the integrated
  form factor AND the vendor's current documentation proves (1) NUT/vendor daemon on Debian 13,
  (2) load switching, (3) Pi 5 5V/5A pass-through while charging. **None of Geekworm/KMPEI/
  Waveshare/PiJuice could be primary-source-confirmed today** (§3.3 — PiJuice domain even appears
  dead), so a HAT is a "buy later, verify datasheet first" item, not a planning assumption.
  Fallback (software): if Pi 5 `bcm2835_wdt` proves absent/unreliable on Trixie at Phase 10 [U],
  the trixie `watchdog` 5.16 package (health-check + pet daemon [D]) is the drop-in alternative
  runner against the same `/dev/watchdog` interface.

**Deployment implications:** DEVELOPMENT_PLAN §4 Phase 1 work item "Evaluate UPS or safe-shutdown
options" is **answered by this brief** (owner purchase decision remains). §13 Phase 10: watchdog
enablement + fsd drill + reboot/missing-drive tests get their pre-authored templates and test
procedure now; acceptance evidence = recorded drill on the Pi. Budget/time for the owner: a USB
mini-UPS is a purchase outside the repo; every config artifact is R1-only until installed (R2).

## §5 Source list

**Repo documents read (cited inline):**
`docs/OLYMPUS_MONs_ARCHITECTURE.md` §4 (diagram line 124), §10.1, §10.2, §10.3, §11.3, §11.4,
§16, §18, §20; `docs/OLYMPUS_MONs_DEVELOPMENT_PLAN.md` §4 (Phase 1), §11 (Phase 8), §13 (Phase 10,
watchdog rule), §18 (checklists); `backup/README.md` §3, §5, §7, §9, §11, §12, §14–§17;
`platform/README.md` §1, §8; `platform/controlplane.service`; `docs/STATUS.md`;
`docs/research/arm64-image-survey.md` (method/evidence classes).

**Web, fetched 2026-12-23 (all [D]):**
- https://packages.debian.org/trixie/restic — 0.18.0-1, arm64 7.1 MB/23.0 MB installed
- https://packages.debian.org/trixie/restic-rest-server — 0.13.0-2, per-user repos + append-only
- https://packages.debian.org/trixie/borgbackup — 1.4.0-5, client/server match warning quoted
- https://packages.debian.org/trixie/borgbackup2 — 2.0.0b19-1, "still a beta" warning quoted
- https://packages.debian.org/trixie/kopia — **No such package**
- https://packages.debian.org/trixie/duplicati — **No such package**
- https://github.com/restic/restic/releases.atom — v0.20.0 dated 2026-11-19 (fix list)
- https://github.com/borgbackup/borg/releases.atom — 1.4.5 (2026-07-31), 1.4.6rc1 (2026-11-16,
  "upcoming important security fixes"), 2.0.0b22/b23 "do not use on production"/"alpha quality"
- https://github.com/kopia/kopia/releases.atom — v0.23.1 (2026-06-16, data-loss-race fix),
  v0.23.0 BREAKING loopback restriction
- https://github.com/duplicati/duplicati/releases.atom — v2.4.2.101_canary (2026-12-18),
  2.4.2.0_beta (2026-12-05); restore-path security hardening notes
- https://packages.debian.org/trixie/nut-server — 2.8.1-5+deb13u1 arm64
- https://packages.debian.org/trixie/watchdog — 5.16-1.1 arm64
- https://www.freedesktop.org/software/systemd/man/latest/systemd.service.html — WatchdogSec,
  Restart= table (watchdog expiry counts as failure), WATCHDOG_USEC, NotifyAccess
- https://www.freedesktop.org/software/systemd/man/latest/systemd-system.conf.html —
  RuntimeWatchdogSec/RebootWatchdogSec/WatchdogDevice/pre-timeout governors
- https://raw.githubusercontent.com/raspberrypi/linux/rpi-6.12.y/arch/arm/boot/dts/overlays/README —
  `dtparam=watchdog` default on; `gpio-poweroff` full caveat text
- https://networkupstools.org/docs/man/upsmon.html — SHUTDOWNCMD, POWERDOWNFLAG, FSD, `-c fsd`
  simulation, HOSTSYNC/FINALDELAY, primary/secondary workflow (NUT 2.8.5.2105 doc, 2026-12-20)
- https://networkupstools.org/docs/user-manual.chunked/ar01s04.html — packaging incl. Debian;
  Windows port "Beta"
- Negative evidence [D-as-failure]: pijuice.com → hugedomains redirect; github.com/PiJuice/
  PiJuice-Software 404; wiki.geekworm.com/UPS55 empty; waveshare.com/wiki/Pi5_UPS_(B) empty stub;
  kmpei.com product page fetch failed.

**Unfetched / deferred:** restic manual pages per command (restore/check/dump flags);
NUT stable-HCL rendering (page returned unparseable content); Raspberry Pi official docs site
(403 — overlay facts taken from the kernel-tree README instead); specific USB-UPS model
datasheets (purchase-time check).

## §6 Unverified items ([U])

1. [U] restic Windows binaries (choco/winget availability) — not re-fetched; upstream release
   archives list windows builds historically (0.20.0 notes mention "The Windows build … fixed" [D]).
2. [U] Exact restic repo-format v1/v2 default behavior across 0.18 ↔ 0.20 clients (init defaults);
   tracker.debian.org backport status of 0.20 restore fixes not checked.
3. [U] `restic check --read-data-subset` actual CPU/RAM on Pi 5 8 GB against a realistic repo —
   Phase 8 measurement.
4. [U] `/dev/watchdog0` (bcm2835_wdt) presence/behavior on a Trixie ARM64 Pi 5 image; pre-timeout
   governor support on that driver.
5. [U] systemd version in trixie (257 expected) — directive text cited from systemd 263 man;
   RuntimeWatchdogSec/WatchdogSec unchanged since v198/v236 per their "Added in version" notes [D],
   but the exact trixie build was not fetched.
6. [U] `gpio-poweroff` functional correctness on Pi 5's RP1 GPIO numbering; verify before use.
7. [U] Any specific Pi 5 UPS HAT product: driver packaging, load switching, 5A PD pass-through —
   no vendor primary source confirmable today (§3.3).
8. [U] `usbhid-ups` support for the owner's eventual UPS model — NUT HCL lookup at purchase time.
9. [U] sd_notify from the uvicorn process tree (worker forking vs `NotifyAccess=main`) — design
   must account for multi-process pinging; Pi-verify.
10. [U] NUT Windows client practicality for the owner's PC graceful shutdown (docs call the port
    "Beta" [D]).
11. [U] Kopia/Duplicati *practical* Windows GUI UX and per-user multi-repo ergonomics (release
    feeds fetched [D], product screens not); their Debian absence [D] already decided the
    server-role question for restic-vs-all comparison purposes.
12. [U] All Pi-runtime behavior throughout: nothing here executed on target hardware —
    **documentation-level research only**.
