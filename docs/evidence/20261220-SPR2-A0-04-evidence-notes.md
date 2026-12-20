# SPR2-A0-04 evidence notes — validator hardening (SPR2-A8-07 L-1..L-4) — 2026-12-20

Paired machine records (tests/README.md §3 convention):

* Environment record: `20261220-SPR2-A0-04-env.json` (`runtime.version` =
  3.14.6, system Python; branch `task/SPR2-A0-04`).
* Verbatim suite log: `20261220-SPR2-A0-04-py3146-platform-suite.log`
  (`python -m unittest discover -s tests/platform -v` from the repository
  root — `Ran 86 tests ... OK`, exit 0; 70 → 86).

## Rule zero statement

* Host: Windows dev workstation (see the `host` section of the env record).
* Runtime: **system Python 3.14.6** — stdlib-only tooling; the DSH bundled
  runtime was NOT used and nothing was installed into any runtime.
* **This result is NOT Raspberry Pi evidence** (`target_pi` unverified by
  design); all runtime-shaped behavior stays Pi-gated (platform/README §5).

## Per-fix evidence (SPR2-A8-07 §6 findings L-1..L-4)

* **L-1 (flow-style cap lists):** `_cap_entries()` parses block-style list
  entries AND flow-style brackets (`cap_add: [SYS_ADMIN, …]`), comment- and
  quote-tolerant. Red-first: `test_flow_style_cap_add_extra_cap_rejected` and
  `test_flow_style_cap_add_inline_comment_rejected` PASSED the pre-fix CLI
  (SPR2-A8-07 probe P13 class); `test_flow_style_cap_drop_all_accepted` shows
  the inverse direction (pre-fix `cap_drop: [ALL]` false-failed).
* **L-2 (block-scoped unix check):** `_handle_blocks()` + per-block rules —
  every active handle block matching `/api/v1/*` or `/openapi.json` must
  contain a `reverse_proxy unix/` upstream and NO non-unix `reverse_proxy`
  (multi-handle aware). Red-first: both single-handle TCP swap probes
  (`/api/v1/*`, `/openapi.json`) passed the pre-fix CLI (P17/P17b class) and
  now reject with `caddy.route.unix-socket` + `caddy.route.no-tcp-controlplane`.
* **L-3 (socket-rule YAML normalization):** `check_compose_controlplane_socket`
  now matches `read_only`/`readOnly` in any letter case, bare or quoted
  scalars, and normalizes the target (de-quoted, trailing slash stripped).
  Red-first: `read_only: True` (capital B), `readOnly: true`, and
  `read_only: "true"` PASSED the pre-fix rule and now reject; the quoted and
  trailing-slash target forms false-failed pre-fix and are accepted now
  (`read_only: false` remains compliant). All prior probes still reject.
* **L-4 (knob forwarding, A0 directs FORWARD):** compose `environment:` now
  forwards `CONTROLPLANE_SOCKET_PATH` with the same fallback the Caddyfile
  defines (one authoritative definition, one consumer); README §1 documents
  the knob end-to-end. `SocketPathForwardingTests` proves the forward, the
  default agreement, and that every ACTIVE Caddyfile knob is forwarded
  (fail-closed unset future-lane knobs — SEERR/JELLYFIN — are intentionally
  commented patterns, not active knobs).

## Red-first run (verbatim, machine-checked)

The pre-fix validator (committed `52a2e02` state, restored via `git stash`)
was run against the 16 new regression tests selected with
`python -m unittest discover -s tests/platform -v -k FlowStyle -k BlockScoped -k SocketRuleStyle -k SocketPath`:

```
Ran 16 tests in 1.498s
FAILED (failures=9, errors=2)      # RED on the pre-fix validator
Ran 16 tests in 1.791s
OK                                 # GREEN with the fixed validator restored
```

The 2 errors are the two helper unit tests (`AttributeError: _cap_entries`
and `AttributeError: _handle_blocks` — the helpers did not exist pre-fix);
the 9 failures are the evasion/acceptance regressions above. All prior
mutation/evasion/ADR-0004 probes still reject (covered by the unchanged
MutationProbe/Evasion/Adr0004 test classes in the green suite).

## Structural validation output (verbatim)

```
python platform\validate_platform.py
OK: platform authoring satisfies all structural rules (compose pin/exposure/hardening; Caddyfile TLS/auth/routing)
```

## Assumptions / limitations

* YAML parsing remains line-based/regex (stdlib-only discipline; full syntax
  validation stays a Pi-gated `docker compose config` step). The new parsers
  cover the authored file's shapes plus the probed evasion shapes; novel YAML
  spellings beyond those remain the deployment gate's job.
* `docker compose config` and `caddy validate` were NOT executed (absent on
  the dev host — authoring-only, R1).
