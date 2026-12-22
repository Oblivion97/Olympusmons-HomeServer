# SPR2-A0-09 evidence notes — watchdog/UPS author-now templates — 2026-12-23

Paired machine records (tests/README.md §3 convention):

* Environment record: `20261223-SPR2-A0-09-env.json` (system Python 3.14.6;
  branch `task/SPR2-A0-09`).
* Verbatim suite log: `20261223-SPR2-A0-09-py3146-platform_suite-suite.log`
  (`python -m unittest discover -s tests/platform_suite -v` from the repo
  root — `Ran 122 tests … OK`, exit 0; 100 → 122).
* Template-checker output: `20261223-SPR2-A0-09-templates-checker.log`
  (`python platform\validate_templates.py` — OK, exit 0).

## Rule zero statement

* Host: Windows dev workstation (env record `host` section).
* Runtime: **system Python 3.14.6** — stdlib-only tooling; the DSH bundled
  runtime was NOT used and nothing was installed into any runtime.
* **This result is NOT Raspberry Pi evidence** (`target_pi` unverified by
  design). Every template here is INERT; execution, hardware purchase,
  NUT daemon start, drill execution and watchdog enablement are Pi-gated R2
  steps governed by platform/runbooks/shutdown-drill.md and the
  DEVELOPMENT_PLAN §13 rule ("Configure watchdog only after safe behavior is
  verified" — quoted verbatim in the runbook and checker-tested).

## Per-deliverable evidence

1. **Watchdog drop-in** `platform/systemd/controlplane-watchdog.conf` —
   every active key COMMENTED (default-disabled, machine-checked:
   `test_active_watchdogsec_in_copy_must_fail` /
   `test_active_notifyaccess_in_copy_must_fail` reject uncommented copies
   with rule `template.watchdog.no-active-keys`); documents the
   `Restart=on-failure` interplay (decision-briefs §3.1(c): on-failure covers
   the watchdog row) and the CONTROLPLANE-SIDE PREREQUISITE (sd_notify
   WATCHDOG=1 heartbeat — flagged as a documented follow-up, integration
   spec inline: NOTIFY_SOCKET datagram, ≤ WATCHDOG_USEC/2 interval, no-op
   when unset). controlplane.service itself was NOT edited (gateway task
   owns controlplane surfaces — brief scope note).
2. **NUT templates** `platform/nut/{ups,nut,upsmon,upsd}.conf` — all
   placeholder tokens (`__…__`), no real hosts/credentials (scan pattern
   covers both `password =` assignments and positional MONITOR tokens;
   `test_placeholder_scan_rejects_a_looked_like_secret` proves a filled-in
   password FAILS); facts re-cited to decision-briefs §3.2/§4.2 (nut-server
   2.8.1-5+deb13u1 trixie; usbhid-ups pivot; MONITOR/SHUTDOWNCMD/
   POWERDOWNFLAG/MINSUPPLIES semantics; `upsmon -c fsd` plug-free drill).
3. **Runbook** `platform/runbooks/shutdown-drill.md` — four steps in §13
   order (test-load fsd drill → orderly service stop with Restart=on-failure
   proof → real power-loss behavior → ONLY THEN watchdog), each with a gate
   record; the §13 rule quoted verbatim; watchdog DISABLED until steps 1–3
   pass on the Pi (checker-asserted ordering + prerequisite text).
4. **Checker** `platform/validate_templates.py` (stdlib, comment-proof) +
   `tests/platform_suite/test_watchdog_templates.py` (22 tests: default-
   disabled property, placeholder scans, §13 citations/order, CLI OK).
5. **README §9** — author-now vs enable-then table, pointers, §13 rule.

Existing checkers untouched and re-verified green in the same run:
`validate_service.py` OK, `validate_platform.py` OK (the 122 tests include
their suites).

## Assumptions / limitations

* No hardware, no NUT daemon, no systemd on the dev host — nothing executed;
  `nut -c` / `systemd-analyze verify` / drill steps are Pi-gated R2.
* The heartbeat integration spec is a DESIGN NOTE for the controlplane
  follow-up task — the controlplane surfaces are gateway-task-owned until
  merge (brief scope note); nothing in `controlplane/` was touched.
* All decision-brief facts are RE-CITED (§ pointers in each template header);
  the brief's [U] items inherit (e.g. `/dev/watchdog*` presence on Trixie
  ARM64, battery runtime, exact USB-UPS model support) — flagged where cited.
