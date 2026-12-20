# SPR2-A0-02 evidence notes — F-1/F-2 remediation RECOVERY — 2026-12-20

**Recovery context:** the SPR2-A8-04 remediation for SPR2-A0-02 (SPR2-A8-04
F-1 HIGH + F-2 Medium, per ADR-0004) was applied by a failed agent session and
was never committed. This record was produced by the recovery session (same
task ID SPR2-A0-02, worktree `.worktrees/plat`, branch `task/SPR2-A0-02`): it
audited every changed line of the uncommitted work, completed the missing
pieces (platform/README.md F-1 documentation, one broken test, stale compose
comments), added the socket-contract validator rule, and committed the result
in three commits on `task/SPR2-A0-02`:

* `b5bfa5b` — remediation core (Caddyfile/compose/validator/tests;
  recovered work audited + corrected)
* `cf50132` — README F-1 completion (port allocation table, corrected
  routing map, [U] flags)
* this evidence commit (env record + verbatim suite log + these notes)

## Paired machine records (tests/README.md §3 convention)

* Environment record: `20261220-SPR2-A0-02-py3146-red-f1f2-env.json`
  (`runtime.version` = 3.14.6, system Python; branch `task/SPR2-A0-02`;
  `git_repo.head` = `cf50132…` = the README commit — i.e. the exact content
  state the suite ran against; `dirty: true` with 2 entries at capture time =
  the untracked A8 review file `docs/reviews/SPR2-A8-04.md` (R0, A0 collects —
  untracked by design) plus this very suite log; after the evidence commit
  only the review file remains untracked).
* Verbatim suite log: `20261220-SPR2-A0-02-py3146-red-f1f2-suite.log`
  (`python -m unittest discover -s tests/platform -v` from the worktree root —
  `Ran 70 tests in 3.559s` / `OK`, exit 0).

## Rule zero statement

* Host: Windows dev workstation (see the `host` section of the env record).
* Runtime: **system Python 3.14.6** — stdlib-only tooling; the DSH bundled
  runtime was NOT used and nothing was installed into any runtime (no
  third-party dependencies exist in this task).
* **This result is NOT Raspberry Pi evidence.** `target_pi` is
  `"unverified": true` by design. Deployment, `caddy validate`, `docker
  compose config`, digest re-verification of the pulled artifact, live
  routing checks, socket-directory permission scoping, and the
  sibling-container reachability check are Pi-gated, owner-approved steps.

## Dev-host limitations (documented, by design)

* The Caddy binary is ABSENT on the dev host — validation is STRUCTURAL ONLY
  (`platform/validate_platform.py`, stdlib; mutation- and evasion-probed in
  `tests/platform/test_validate_platform.py`).
* The compose file is asserted textually; it is not parsed as YAML on the dev
  host (no third-party libraries per ADR-0001). The unix-socket connect
  semantics (write permission on the socket file, read-only-mount behavior)
  are reasoned from documented semantics and remain Pi-gated.

## What the recovery audited and corrected (vs the failed agent's work)

Correct in the recovered work (kept as-is):

* Caddyfile: `/api/v1/*` + `/openapi.json` (and the commented TLS lane)
  upstream = `reverse_proxy unix/{$CONTROLPLANE_SOCKET_PATH:-/run/olympus/
  controlplane/controlplane.sock}`; TCP/host-gateway upstream claims removed;
  Seerr/Jellyfin commented fronting patterns no longer invent a host-loopback
  upstream (upstream set at deployment, fail-closed when unset); ENTRY_PORT
  semantics + socket-permission note present.
* compose: socket-DIRECTORY bind mount (required form `${CONTROLPLANE_SOCKET_DIR:?…}`,
  narrow target, not read-only); `CONTROLPLANE_UPSTREAM` env and
  `extra_hosts: host.docker.internal:host-gateway` removed; port allocation
  table in the header.
* Validator F-2: presence checks on ACTIVE lines only, tolerant block-header
  matching, comment-stripped cap entries; new rules
  `compose.expose.no-host-gateway`, `caddy.route.unix-socket`,
  `caddy.route.no-tcp-controlplane`.
* 12 new probes (9 F-2 comment-out evasions + cap-header/extra-cap + 3
  ADR-0004 TCP-restoration probes).

Corrected / completed by the recovery session:

1. `tests/platform/test_compose_contract.py::HardeningTests::test_routing_env_
   defaults_documented` FAILED at recovery start (68 tests, 1 failure): its
   raw-text `assertNotIn("CONTROLPLANE_UPSTREAM", …)` collided with the
   compose NOTE comment that explains the variable's absence. Fixed to check
   ACTIVE lines (the semantically correct check: no active definition/usage).
2. `platform/README.md` was untouched by the failed agent — the binding F-1
   doc piece. Now corrected/added: §1 routing map (unix socket; host-gateway
   path documented as wrong-so-it-is-not-repeated; tunnel-only diagram
   header per F-5), §3 authoritative cross-group port allocation table
   (ADR-0004 §2; 8080 = Caddy entry with the qBittorrent WebUI-default
   collision note per media/README.md §9, controlplane = NO TCP),
   §2 sibling-container caveat of loopback-published ports + socket row,
   §4 socket-permission deployment checklist item, §5 fixed garbled sentence
   (F-5), updated test counts and rules, F-3/F-4 [U] items.
3. `platform/compose.yaml` networks comment still cited the dissolved
   host-gateway mapping ("Upstream services are reached through the
   host-gateway mapping above") — corrected to the unix-socket/ADR-0004
   rationale.
4. `platform/compose.yaml` healthcheck comment asserted "busybox wget ships
   in the alpine image" as fact — marked [U]/Pi-gated per F-4, with the F-3
   Host-mismatch caveat referenced.
5. Validator: added `compose.expose.controlplane-socket` (ADR-0004 contract's
   compose half: socket DIRECTORY bind-mounted at the Caddyfile path
   directory, required-form source, NOT read-only) — a missing mount would
   leave /api/v1 silently 502ing while /healthz (the healthcheck) stays
   green. Recovery-audit addition, flagged in the report.
6. Validator docstring precision: "All presence checks" → scoped to
   hardening/routing/exposure checks, with the intentional raw-text exception
   (`compose.pin.header-arm64` requires the arm64 digest to be DOCUMENTED).
7. Test helper `comment_block` was coarse (commented from the needle to the
   next column-0 key — several unrelated blocks at once) while claiming
   "whole YAML/Caddy block"; replaced with a surgical one-block commenter
   (braces mode for Caddyfile, indent mode for YAML, single-key mode) — all
   9 evasion probes still reject with their asserted rule ids.

## Structural validation output (verbatim, at HEAD `cf50132`)

```
python platform\validate_platform.py
OK: platform authoring satisfies all structural rules (compose pin/exposure/hardening; Caddyfile TLS/auth/routing)
```

## Test suite (verbatim tail, at HEAD `cf50132`)

```
python -m unittest discover -s tests/platform -v
...
----------------------------------------------------------------------
Ran 70 tests in 3.559s

OK
```

Composition: 52 prior tests (unchanged behaviour, all passing) + 16 probes
from the failed agent's session + 2 recovery probes (socket mount removed /
read-only) = 70. All 11 prior mutation probes (0.0.0.0 default bind, literal
0.0.0.0 port, digest stripped, digest tampered, wildcard host, `auto_https
on`, unmarked active TLS site, active basic_auth, active /seerr subpath,
docker-socket mount, host networking) are still rejected with their named
rule ids.

## Flagged for A0 (out of this task's scope)

* ADR-0004 §2's example run form `uvicorn --uds … controlplane.app:app` would
  not import (the controlplane exposes only the `create_app` factory,
  controlplane/app.py:510). The repo-documented form is
  `uvicorn controlplane.app:create_app --factory` (controlplane/README.md:30);
  the Caddyfile/compose/README remediation text cites the working form. The
  ADR wording is A0-owned to adjust (this session did not edit the ADR).
* The A8 review file `docs/reviews/SPR2-A8-04.md` sits untracked in this
  worktree (R0 — A0 collects it).
