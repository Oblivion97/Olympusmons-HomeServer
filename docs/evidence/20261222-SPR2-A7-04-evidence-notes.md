# SPR2-A7-04 evidence notes — notification-emission wiring (A7 finish task) — 2026-12-22

Branch `task/SPR2-A7-04`, worktree `.worktrees/emit`. Fresh A7 instance
finishing an interrupted predecessor task (base commit `cba4fcd`; brief
committed at `5d1c7f1` — recoverable via `git show 5d1c7f1:agents/briefs/SPR2-A7-04.md`
in this worktree).

## What the predecessor left broken (verified, measured)

Starting state (A0 measurement, reproduced before any edit):
`python -m unittest discover -s tests/monitoring -v` → Ran 290, FAILED
(failures=1, errors=13). Root causes traced to code, not environment:

1. `monitoring/emitters.py:325` — half-applied edit: `emit_eject_outcome`
   referenced `reason_codes` without ever computing it (the `volume`
   param-edit tail). 8 NameErrors + 2 subTest errors cascaded.
2. `tests/monitoring/test_emitters.py` — stale pins vs the final design:
   `params["target"]` (emitter publishes the target key as `volume`, the name
   the published templates use) and a dedup test that assumed a non-zero
   window; all 20 published rules ship `dedup_window_seconds=0` (coalesce
   same-instant repeats only, keyed `(code, source)`).
3. `tests/monitoring/test_emitter_contract_crosscheck.py` — never ran:
   missing `import monitoring` / `import storage.eject` /
   `import storage.migration` (NameError/AttributeError), `backup.policy`
   never imported (`backup/__init__` re-exports nothing), `unittest.
   TestCase.assertNotHasAttr` used (3.14-only — fails on the bundled 3.12),
   `NotificationStoreForTest(":memory:")` unusable (store opens a new
   connection per operation; an in-memory DB vanishes between them), the
   shim module not importable (no tests-dir sys.path insert — media suite
   pattern), and a `__dataclass_fields__` iteration treating dict keys as
   field objects.

## Resolution (facts vs judgment)

- FIXED implementation: restored `reason_codes = _read_reason_codes(...)` in
  `emit_eject_outcome` (matches the brief's refusal-reason-codes deliverable
  and the passing test expectation); folded the live `ThresholdDecision.note`
  (storage/thresholds.py:285-290 — the read-only warning) into the alert
  DETAIL instead of reading-and-discarding it (detail is not part of the
  rendered message; nothing sensitive); dropped an unused import.
  `git diff` shows minimal, targeted edits to the predecessor's design —
  no contract changes.
- FIXED test pins (2 sites, listed above) against the API truth:
  `monitoring/alerts.py` rules (`ejection_*` templates use `{volume}`; all
  dedup windows 0) and the README store contract.
- FIXED the crosscheck: complete imports, temp-file fixture stores,
  `assertFalse(hasattr(...))` instead of `assertNotHasAttr`, media-suite
  sys.path pattern for the shim. All live-shape drift pins kept and two
  STRENGTHENED pins added (EjectDecision fields; Reason.code).
- PROOF the crosscheck still detects drift (not weakened): injected a fake
  `_STORAGE_LEVELS` typo in emitters.py → crosscheck failed
  (failures=2, errors=1: the live-levels pin, the partition pin, and the
  emitter-usage test all caught it); reverted, suite green again.
- PROOF the hygiene extension bites: planted
  `monitoring/_hygiene_probe.py` with `import storage` →
  `test_no_sibling_package_imports` FAILED naming the file; probe removed.
  The hygiene test's docstring claimed a raw-token check the AST walk alone
  did not provide (e.g. `importlib.import_module("storage")` would slip
  through) — added the documented raw regex scan (AST + token, both pass;
  AST check already covered runtime-import shapes in practice).

## Measured results (verbatim logs in this directory)

| Command | Runtime | Result |
| --- | --- | --- |
| `python -m unittest discover -s tests/monitoring -v` | system 3.14.6 | **Ran 292 — OK** (`...-py3146-monitoring-suite.log`) |
| bundled `...dsh-primary-runtime...\python.exe -m unittest discover -s tests/monitoring -v` | bundled 3.12.14 | **Ran 292 — OK** (`...-py31214-monitoring-suite.log`) |
| `python -m unittest discover -s tests/storage` | 3.14.6 | Ran 377 — OK (`...-storage-suite.log`) |
| `python -m unittest discover -s tests/identity` | 3.14.6 | Ran 226 — OK (`...-identity-suite.log`) |
| `python -m unittest discover -s tests/backup` | 3.14.6 | Ran 237 — OK (`...-backup-suite.log`) |
| `python -m unittest discover -s tests/media` | 3.14.6 | Ran 155 — OK (`...-media-suite.log`; the `ERROR restart-policy` lines are the compose validator's own negative-fixture output inside a passing test, then "OK: media compose project satisfies …") |

Test count 290 → 292: +1 (added eject-field drift pin), +1 (added Reason.code
drift pin); the rewritten dedup test remains one test.

Environment evidence: `capture_env.py --out` records
`20261222-SPR2-A7-04-py3146-env.json`, `20261222-SPR2-A7-04-py31214-env.json`
(dev-host facts; `target_pi` recorded unverified per AGENT_SYSTEM §2 rule 5).

## Assumptions (explicitly not verified)

- Host-service call sites in monitoring/README.md "Emission wiring" name the
  Pi-gated services exactly as the published module READMEs/gap analysis
  describe them (storage scan/eject/migration services, admission engine per
  media/README.md §6, backup monitor per backup/README.md §8). No service
  code exists yet — nothing was executed on a host; the table is the
  published contract for the future services.
- `emit_migration_outcome` remains a plain string contract (completed/
  failed + keys): verified at test time that storage/migration.py ships no
  executor result dataclass (crosscheck pin); when the Pi-gated executor
  lands, the crosscheck pattern requires updating the shape pins.
- `BACKUP_REFUSAL_KINDS` is emitter vocabulary (pinned not to collide with
  rule codes); the backup README's refusal/staleness prose is the mapping
  source — no backup-package constant ships these tokens.

## Rollback

Drop branch `task/SPR2-A7-04` (brief's strategy); no other package touched.
