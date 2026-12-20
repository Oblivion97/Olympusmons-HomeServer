# SPR2-A2-03 evidence notes — storage quirk fix + file inventory (2026-12-20)

Paired machine records (tests/README.md §3 convention; env record per run, verbatim
suite log per run):

* Quirk RED runs (pre-fix, regression tests failing as required):
  - `20261220-SPR2-A2-03-py3146-red-quirk-env.json` + `...-py3146-red-quirk-suite.log`
    (`Ran 318 tests ... FAILED (errors=3)` — exactly the 3 new
    `BacklogQuirkRegressions` tests, each erroring with `TypeError:
    int() argument must be ... not 'NoneType'` from
    `storage/registry.py` `allocation_summary`; the pre-existing 315 stayed green).
  - `20261220-SPR2-A2-03-py31214-red-quirk-env.json` + `...-py31214-red-quirk-suite.log`
    (same shape: `Ran 318 tests ... FAILED (errors=3)`).
* Quirk fix + inventory GREEN runs (final state of this branch):
  - `20261220-SPR2-A2-03-py3146-env.json` + `...-py3146-suite.log`
    (`python -m unittest discover -s tests/storage -v` → `Ran 377 tests ... OK`).
  - `20261220-SPR2-A2-03-py31214-env.json` + `...-py31214-suite.log`
    (same command, DSH bundled runtime → `Ran 377 tests ... OK`).

## Rule zero statement

* Host: Windows dev workstation (see the `host` section of each env record).
* Runtimes: system Python 3.14.6 and the DSH bundled Python 3.12.14 —
  cited per run from each record's `runtime` section.
* **These are NOT Raspberry Pi results.** `target_pi` is `"unverified": true`
  by design in every record; nothing here substitutes for Pi target
  validation.

## Unaffected-suite proof (storage is the only module touched)

`python -m unittest discover -s tests/<suite>` exit codes, both runtimes:

| Suite | py3.14.6 | py3.12.14 |
|---|---|---|
| identity | 0 (OK) | 0 (OK) |
| media | 0 (OK) | 0 (OK; the "validation summary: 7 error(s)" stderr line is the suite's own deliberately-broken-fixture output, exit 0) |
| monitoring | 0 (OK) | 0 (OK) |
| backup | 0 (OK) | 0 (OK) |

## Documented deviation: controlplane suite NOT executed this session

`python -m unittest discover -s tests/controlplane` fails in this session at
IMPORT with `ModuleNotFoundError: No module named 'fastapi'` for all four
test modules — **zero tests executed**. Cause: the suite's pinned web wheels
(fastapi 0.168.3 et al., `controlplane/requirements.txt`) were unpacked during
SPR2-A0-01 into the gitignored, session-scoped `tmp/py314-deps/`
(PYTHONPATH workaround, ADR-0003 §5 note + `docs/evidence/20261220-SPR2-A0-01-evidence-notes.md`),
which does not exist in this worktree/session. `pip` cannot execute in the
session sandbox (same documented limitation as SPR2-A0-01), and this session
cannot reach PyPI from PowerShell (`Invoke-WebRequest` connection closed —
both TLS-default and explicit TLS 1.2 attempts), so the wheels could not be
reconstructed here.

Why this is environmental, not caused by SPR2-A2-03: the failure is an import
error of a third-party package before any test ran; the SPR2-A2-03 diff
touches only `storage/registry.py` (one method), `storage/__init__.py`
(exports), `storage/inventory.py` (new), `tests/storage/*`,
`storage/README.md`, and `docs/evidence/*` — nothing under `controlplane/`.

Contract-compatibility argument (verified by source inspection, cited):

* `tests/controlplane/test_contract_crosscheck.py` imports
  `storage.allocation.AllocationSummary`/`CapacityViolation`,
  `storage.registry.TRANSITIONS`/`VOLUME_STATES`/`VolumeRecord`/
  `IllegalTransition`/`SchemaError`/`UnknownVolume` — none changed in shape.
* `tests/controlplane/test_endpoints.py:74` calls
  `registry.allocation_summary(key)` for `self.world.keys["registered"]`,
  a fixture created with `capacity_bytes` set (`tests/controlplane/_fixtures.py:136-175`);
  for known-capacity API-written volumes the fix is behavior-identical
  (only the NULL-capacity read path changed TypeError → CapacityViolation).
* `controlplane/app.py:594-600` guards the summary call with
  `if record.capacity_bytes is not None:` and catches `CapacityViolation`
  → structured 409 `capacity_violation`. Pre-fix, the corruption case
  (NULL capacity behind allocation rows) escaped that handler as an
  unhandled `TypeError` (500); post-fix it maps to the documented 409.
  The fix strictly improves the API's fail-closed contract; recommend A0
  re-run the controlplane suite in an A0 session (which can unpack wheels)
  as the integration gate.

## Runtime notes

* Storage suite: 315 (pre-task) → 318 after the quirk regression tests →
  377 with the inventory suite (59 tests). The brief's "~350" expectation
  is exceeded by deeper coverage (dedicated-DB refusal parity, the full
  classification matrix, the §8 gate), not by scope creep in the module
  surface.
* No network, no devices, no destructive capability: fixtures only; test
  DBs live in gitignored `tmp/spr2-a2-03-tests/` and are removed in
  `tearDown` (cleanup failure raises — F4 rule).
