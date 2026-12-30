# Olympus Mons — Shutdown drill & watchdog enablement runbook (SPR2-A0-09)

**Status: AUTHORING ONLY (R1) — a procedure to be EXECUTED on the Pi, never on
the dev host.** Steps 1–3 are Pi-gated deployment work (R2); step 4's watchdog
enablement is permitted ONLY after steps 1–3 pass and are recorded. This
runbook is the §13 Phase-10 deliverable skeleton for power behavior (the
"replacement-host recovery runbook" sibling per decision-briefs §3.4).

**Binding rule (DEVELOPMENT_PLAN §13 Phase 10, verbatim):**

> "Configure watchdog only after safe behavior is verified."

Every factual claim below re-cites `docs/research/decision-briefs.md` (the
binding source; it carries the primary URLs). Items the brief marks [U] stay
[U] here — hardware/runtime behavior is verified at execution, never assumed.

---

## Prerequisites (gates this runbook feeds)

| Gate | Fed by |
|---|---|
| §13 Phase 10: "Configure watchdog only after safe behavior is verified" | steps 1–3 evidence |
| §13 acceptance: "Simulated service failure is detected", "Repeated restart loop is alerted rather than hidden" | steps 2c, 4d |
| §13 acceptance: "Test host reboot and missing-drive startup" | step 3c |
| ARCHITECTURE §11.4 controlled-shutdown path | steps 1–3 |
| ARCHITECTURE §16 update/rollback discipline | step 4 evidence retention |

Environment (decision-briefs §3.1–§3.2, re-cited): Pi 5 SoC watchdog
(`dtparam=watchdog` default on; `/dev/watchdog*` presence on Trixie ARM64 is
[U] — verify first); systemd watchdog ownership (`RuntimeWatchdogSec=` for
PID 1 / `WatchdogSec=` per-service with sd_notify); NUT `nut-server`
2.8.1-5+deb13u1 (trixie); a USB line-interactive UPS via `usbhid-ups`
(§4.2(B); no Pi 5 HAT primary-source confirmable, §3.3).

## Before you start (deployment-side, R2)

1. Install the NUT stack on the Pi; fill the templates
   (`platform/nut/*.conf` — placeholder tokens `__…__` from `lsusb` + the
   secret store; NOTHING from this repo gets real credentials).
2. Confirm `upsd` sees the UPS (`upsc olympus-ups@localhost` shows
   `ups.status`); record the driver binding.
3. Keep `platform/systemd/controlplane-watchdog.conf` UNINSTALLED until
   step 4. Its keys ship commented (default-disabled, checker-enforced).

---

## Step 1 — fsd drill on a TEST load (feeds §11.4 + §13 recovery items)

Goal: prove the FULL ordered shutdown chain without touching hardware.
`upsmon -c fsd` forces the complete sequence plug-free (decision-briefs
§3.2, upsmon(8) — the documented safe way to exercise §11.4 and the §13 gate
repeatedly).

1a. Put a TEST load on the Pi (non-production data; scratch volume or a
    scratch SD — this drill stops services and shuts the OS down).
1b. Trigger: `upsmon -c fsd`. FSD latches until upsd restarts
    (§3.2 — relevant to repeated drills: restart NUT between drills).
1c. Record: the fsd event, `SHUTDOWNCMD` invocation
    (`systemctl start shutdown.target` — the platform/nut/upsmon.conf
    template's value), and the timestamp chain.

**Gate record:** drill executed; chain entry point verified.

## Step 2 — observe the orderly service stop (feeds §11.4 + §13 "simulated
service failure is detected")

Goal: the platform's own services stop CLEANLY in the right order, and the
control plane's restart posture behaves as authored.

2a. Watch systemd during the step-1 shutdown: units stop in dependency order;
    the managed volumes are synced/unmounted per the storage contract's §11.2
    discipline (pause backups → sync → unmount → then power cut — the
    decision-briefs §4.2(A3) ordering).
2b. Verify `platform/controlplane.service` stops cleanly on SIGTERM
    (`TimeoutStopSec=30s`, `KillSignal=SIGTERM` — unit §[Service]); no
    killed-db debris (the registries' zero-write open contract re-verifies on
    next boot).
2c. Restart-behavior check: after boot, stop the app INSIDE the service
    (`systemctl kill --signal=SIGABRT olympus-controlplane` simulates a crash
    — the watchdog-expiry signal, decision-briefs §3.1(c)); confirm
    `Restart=on-failure` + `RestartSec=5s` bring it back (unit §8.1). A
    repeated-loop exercise belongs to the monitoring layer's alert test
    (§13: "repeated restart loop is alerted rather than hidden").

**Gate record:** orderly stop observed; restart-on-failure proven live.

## Step 3 — power-loss behavior (feeds §13 "test host reboot and missing-drive
startup" + §11.4)

Goal: prove what a REAL battery event does, with the configured knobs.

3a. Unplug the UPS from mains (TEST load still); let the Pi run on battery.
    Observe upsmon's ONBATT notifications; measure how long the battery
    sustains the Pi's real load ([U] — this is the measurement that justifies
    any later `upssched` "on battery > N s → fsd" threshold, §4.2(A3)).
3b. Let the configured policy drive the shutdown (MINSUPPLIES/LOWBATT via
    upsmon), or trigger fsd early if the battery budget for the drill is
    small. Record wall-clock from mains-loss to shutdown start.
3c. Restore mains; verify the Pi boots, the volumes come back, and the
    missing-drive startup behavior matches the §13 acceptance item (a drive
    absent at boot must surface as the registry's `unavailable` path — not
    silent recovery).
3d. If (and only if) the chosen hardware supports load switching
    (§4.2(B) criterion 2): evaluate `POWERDOWNFLAG`/`upsdrvctl shutdown` and
    the `gpio-poweroff` overlay AFTER reading its kernel-BUG caveat
    (decision-briefs §3.1(e): it "interferes with the normal power-down
    sequence" and "failure to provide an external mechanism … results in a
    kernel BUG"). With a plain USB brick: do NOT enable the overlay
    (§4.2(B) — "useless and harmful with the plain USB-C PSU").

**Gate record:** real power-loss behavior recorded; boot + missing-drive
startup verified.

## Step 4 — ONLY NOW: watchdog enablement (feeds §13 Phase 10 watchdog rule)

**Prerequisite: steps 1–3 have passed ON THE PI and are recorded as
evidence. Until then the watchdog stays DISABLED — this is the §13 rule
quoted at the top, not a suggestion.**

4a. Controlplane sd_notify heartbeat: ship the controlplane-side integration
    FIRST (spec: `platform/systemd/controlplane-watchdog.conf` — stdlib
    `NOTIFY_SOCKET` datagram, interval ≤ `WATCHDOG_USEC/2`, no-op when the
    variable is unset). Without it, an active `WatchdogSec=` kills a HEALTHY
    service at the timeout (§3.1(c)/§4.2(A2) — the exact trap this template
    ships disabled).
4b. System-hang tier (independent of 4a): install the
    `RuntimeWatchdogSec=` drop-in decision (§3.1(b) — PID 1 pings the
    hardware dog; `RuntimeWatchdogSec=30s` is the §4.2(A1) proposal) after a
    soak proves systemd keeps pinging under load on a scratch SD.
    Verify `/dev/watchdog*` exists on Trixie ARM64 first ([U], §3.1(a)).
4c. Service-hang tier: NOW the drop-in
    `platform/systemd/controlplane-watchdog.conf` may be installed with its
    keys uncommented (`WatchdogSec=30s`, `NotifyAccess=main`) — the app-side
    heartbeat from 4a is live, so expiry only fires on a wedged service; the
    unit's `Restart=on-failure` covers the "Watchdog" row (§3.1(c)).
4d. Soak: deliberately wedge the service (SIGSTOP the worker — a stopped
    loop stops the heartbeats) and verify systemd SIGABRTs it at the timeout
    and `on-failure` restarts it; exercise the alert path for the repeated
    case (§13 acceptance).
4e. If `bcm2835_wdt` proves absent/unreliable on Trixie ([U], §3.1(a)): the
    fallback is the trixie `watchdog` 5.16 package as the alternative runner
    against the same `/dev/watchdog` (§3.1(d)/§4.2 — "one more daemon" trade
    recorded).

**Gate record:** watchdog enabled AFTER verified safe behavior — the §13 rule
satisfied with evidence, not assertion.

---

## Failure handling during the drill

* Any step fails → STOP; the watchdog stays disabled; the failure is recorded
  and fixed before re-running the drill (fail closed, like everything here).
* Hardware anomaly (driver won't bind, battery runtime unusable) → the pivot
  list in decision-briefs §3.3/§4.2(B) governs (HAT fallback criteria;
  `watchdog` package software fallback).
