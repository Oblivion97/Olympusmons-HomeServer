# SPR2-A0-08 evidence notes — systemd unit + full-suite invocation fix — 2026-12-22

Paired machine records (tests/README.md §3 convention):

* Environment record: `20261222-SPR2-A0-08-env.json` (system Python 3.14.6;
  branch `task/SPR2-A0-08`).
* Full-suite runner output (the runner is itself evidence):
  `20261222-SPR2-A0-08-runner-output.log` — RESULT: ALL GREEN.
* Verbatim per-suite logs: `20261222-SPR2-A0-08-py3146-<suite>-suite.log`
  for storage / identity / monitoring / media / backup / controlplane /
  platform_suite (tails verified: `Ran <N> tests … OK` each).

## Rule zero statement

* Host: Windows dev workstation (see the `host` section of the env record).
* Runtime: **system Python 3.14.6**; the DSH bundled runtime was NOT used and
  nothing was installed into any runtime.
* **This result is NOT Raspberry Pi evidence** (`target_pi` unverified by
  design). The systemd unit is AUTHORED, never installed; installation,
  `systemd-analyze verify`, socket-permission scoping, and the live routing
  check are Pi-gated R2 steps (platform/README.md §8.3).

## 1. Rename (gap-analysis §7 finding 3 — stdlib-platform shadowing)

`tests/platform/` → `tests/platform_suite/` via `git mv` (history preserved);
`platform/README.md` §5 and `tests/README.md` §5/§6 updated; the mojibake/
BOM item from SPR2-A8-08 R0-1 was fixed first (file edited with file tools —
the remaining non-ASCII characters are legitimate em-dashes/§; byte-verified,
no BOM). Post-rename full-suite results (verbatim, all exit 0):

| suite | tests | source |
|---|---|---|
| storage | 377 | `20261222-SPR2-A0-08-py3146-storage-suite.log` |
| identity | 138 | `…-identity-suite.log` |
| monitoring | 251 | `…-monitoring-suite.log` |
| media | 155 | `…-media-suite.log` (verdict `Ran 155 … OK`; the ERROR lines inside are the suite's own restart-policy mutation-probe output) |
| backup | 237 | `…-backup-suite.log` |
| controlplane | 136 | `…-controlplane-suite.log` (PYTHONPATH arranged — see §3) |
| platform_suite | 100 | `…-platform_suite-suite.log` (86 platform + 14 service-checker) |

Sum: 1394 Python tests green post-rename. `tests/test_capture_env.py` passes
under the documented namespace form (unchanged; it never was shadowed).

## 2. The runner (`scripts/run_all_tests.py`)

* Verbatim output: `20261222-SPR2-A0-08-runner-output.log`
  (`python scripts/run_all_tests.py` with `OLYMPUS_WEB_DEPS_DIR` pointing at
  the SPR2-A0-01 dev-host dependency directory). Per-suite summary —
  storage 377 PASS · identity 138 PASS · monitoring 251 PASS · media 155
  PASS · backup 237 PASS · controlplane 136 PASS · platform_suite 100 PASS;
  admin-ui SKIPPED (documented: pnpm-based; node on PATH True, pnpm False;
  canonical commands in admin-ui/README.md).
* Skip behavior PROVEN (verbatim): `20261222-SPR2-A0-08-runner-skip-demo.log`
  — `python scripts/run_all_tests.py controlplane` with `OLYMPUS_WEB_DEPS_DIR`
  pointing at a nonexistent directory prints the documented skip reason and
  summarizes `controlplane — SKIP 0` (never a fake pass).

## 3. Controlplane runtime arrangement (testing deviation, documented)

The pinned web stack (controlplane/requirements.txt: fastapi 0.168.3,
uvicorn 0.58.0, httpx 0.29.0, pydantic 2.14.4 + transitive pins) exists as
the SPR2-A0-01 dev-host arrangement at
`.worktrees/api/tmp/py314-deps` (gitignored; never committed). This worktree
does not duplicate it: the runner was given
`OLYMPUS_WEB_DEPS_DIR=<that dir>` (its supported override), which prepends it
to PYTHONPATH for the controlplane suite only. On a checkout where that
directory exists at `tmp/py314-deps`, the runner finds it automatically.
System Python 3.14.6 throughout — ADR-0003 §4 single-runtime deviation
unchanged.

## 4. The systemd unit + checker

* `platform/controlplane.service` — ADR-0001 (host systemd service) +
  ADR-0004 (factory run form over a unix socket, no TCP):
  `ExecStart=/usr/bin/python3 -m uvicorn controlplane.app:create_app
  --factory --uds /run/olympus/controlplane/controlplane.sock`;
  `EnvironmentFile=/etc/olympus/controlplane.env`; RuntimeDirectory
  `olympus/controlplane` mode 0770; hardening set (NoNewPrivileges,
  PrivateTmp, ProtectSystem=strict, ProtectHome, kernel/control-group
  protections, RestrictSUIDSGID, empty CapabilityBoundingSet,
  PrivateNetwork=false documented); dedicated user
  `olympus-controlplane` (DynamicUser considered and REJECTED — documented);
  `Restart=on-failure` + `RestartSec=5s` (rationale documented).
* `platform/validate_service.py` — stdlib structural checker (comment-proof,
  F-2 discipline): sections, ADR-0004 run form (factory + --uds, no
  --host/--port), EnvironmentFile path, every pinned hardening directive +
  empty bounding set, dedicated user (no root, no DynamicUser),
  RuntimeDirectory + mode, restart policy. Baseline OK (exit 0) and 11
  mutation probes reject with named rule ids
  (`tests/platform_suite/test_validate_service.py` — part of the 100).
* `platform/README.md` §8 — unit contract, env-file template, install
  checklist (Pi-gated R2), socket permission model (ADR-0004 §1).

## Assumptions / limitations

* `/usr/bin/python3`, `/opt/olympus/olympusmons`, `/srv/olympus/state/…` and
  the user name are AUTHORED placeholders — deployment decisions recorded at
  install (Pi-gated). `systemd-analyze verify` NOT executed (no systemd on
  the dev host; authoring-only R1).
* The runner's per-suite "tests" count is parsed from unittest's `Ran N
  tests` line; a suite that prints no count cannot be counted (reported as
  "—" honestly, e.g. SKIP rows).
* The runner does not run the DSH-bundled-runtime pass of the dual-runtime
  suites (that remains a per-suite documented execution).
