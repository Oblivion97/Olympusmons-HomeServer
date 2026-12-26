# SPR2-A7-05 evidence notes — emission follow-ups M1–M3, L1–L2 — 2026-12-23

Branch `task/SPR2-A7-05` from merged main (`8562188`), worktree
`.worktrees/emit`. Brief `agents/briefs/SPR2-A7-05.md` (A0 commit `3eec1b8`,
cherry-picked onto the branch as `0350788` so the branch is self-contained).
Tickets from review `docs/reviews/SPR2-A8-12.md`.

## Design adjudication (M1) — no STOP needed

The lead's recommended `dedup_key` COMPONENT would have to be persisted
(matching happens across store opens) — a new column in the frozen, never-
deployed v1 DDL: exactly the schema-shape decision the brief says STOP on
IF forced. The brief's own alternative — **"or reuse an existing identity
field"** — applies: the persisted **params JSON IS the record's target
identity** (volume keys, folder names, level values). `store.emit` now
matches `(code, source, params-identity)`: identical-target repeats within
the window coalesce (count + 1); a same-rule emission for a DIFFERENT target
is always a distinct record. **Zero schema change; the M1 swallow is
structurally impossible.** The coalesce scan is bounded (newest 100 active
records per code+source; worst case a duplicate, never a lost alert). If A0
later wants volatile params (level/note) to coalesce across values, THAT
would be a dedicated `dedup_key` schema decision — reported here, not made
silently.

## Fixes (all red-first proven)

| Ticket | Fix | Files | Red-proof |
| --- | --- | --- | --- |
| M1 | dedup key `(code, source, params-identity)`; docstrings + README §12 store contract updated; `test_emit_takes_the_newest_params_when_coalescing` adjusted (params are now identity, coalescing keeps count/update stamps); NEW `test_different_target_params_never_coalesce` + emitter-level A8-12 probe P1 regression (`media-main` + `backup-nas`, one instant → 2 records) | `monitoring/alerts.py`, `tests/monitoring/test_notification_store.py`, `tests/monitoring/test_emitters.py` | `test_different_target_params_never_coalesce` FAILED (`assertTrue(created_b)` → False) with impl stashed |
| M2 | read-only note now renders INTO the message: named `note` param via the existing extra-param template append, flagged **sensitive** (fail-closed: future notes may embed paths; admin render shows, general render `[redacted]`); a non-empty note fires `storage_capacity_warning` at ANY level (storage publishes "surface to administrators independently of the threshold level", `storage/thresholds.py:285-290`) — ok/notice read-only now produces a visible record | `monitoring/emitters.py`, `tests/monitoring/test_emitters.py` | `test_read_only_note_reaches_admins_at_ok_and_notice_levels` FAILED (level=ok, level=notice) with impl stashed |
| M3 | `stale_backup` refusal routes to the published `backup_stale` rule (warning) — one severity per event across both documented paths; requires caller-computed `age_hours`/`limit_hours` (same `.1f` formatting as the matrix path, so the same event coalesces ACROSS paths rather than double-firing); fail-closed on missing/invalid numbers | `monitoring/emitters.py`, `tests/monitoring/test_emitters.py` | `test_stale_kind_fires_backup_stale_at_warning_severity` ERRORED + fail-closed pins FAILED with impl stashed |
| L1 | `"__import__"` added to `FORBIDDEN_CALL_FUNCTIONS`; new `_STRING_IMPORT_RE` catches `__import__("storage")` / `importlib.import_module("storage")` in the sibling-import test | `tests/monitoring/test_source_hygiene.py` | planted `monitoring/_l1_probe.py` (`storage = __import__("storage")`) → BOTH `test_no_io_call_sites` and `test_no_sibling_package_imports` FAILED naming the file; probe removed, suite re-green |
| L2 | `_looks_like_path` (separators / `..` / drive-prefix): migration `source`/`volume` key params flagged sensitive when path-shaped; applied consistently to `emit_storage_thresholds`/`emit_eject_outcome` volume params too (same leak surface, same fail-closed rule — stable `fs:vol-a` keys unaffected). README L2 row + test pin both directions | `monitoring/emitters.py`, `tests/monitoring/test_emitters.py` | `test_path_shaped_keys_are_flagged_sensitive` FAILED (4 sub-tests) with impl stashed |

`emit_backup_refusal` gained optional `age_hours`/`limit_hours` kwargs — a
published-API change for the emitters layer. No in-repo consumer of the
emitters exists yet (they are the contract for the future Pi-gated host
services; README updated). `controlplane` consumes only the STORE
(`emit/ack/resolve/list`) and stays green unmodified.

## Measured results (verbatim logs here)

| Command | Runtime | Result |
| --- | --- | --- |
| `python -m unittest discover -s tests/monitoring -v` | system 3.14.6 | **Ran 300 — OK** (`...-py3146-monitoring-suite.log`) |
| bundled `...dsh-primary-runtime...python.exe -m unittest discover -s tests/monitoring -v` | bundled 3.12.14 | **Ran 300 — OK** (`...-py31214-monitoring-suite.log`) |
| `python -m unittest discover -s tests/storage` | 3.14.6 | Ran 377 — OK |
| `python -m unittest discover -s tests/identity` | 3.14.6 | Ran 226 — OK |
| `python -m unittest discover -s tests/backup` | 3.14.6 | Ran 237 — OK |
| `python -m unittest discover -s tests/media` | 3.14.6 | Ran 155 — OK (the validator's negative-fixture `ERROR restart-policy` lines are inside a passing test, as in the A7-04 evidence) |
| `set PYTHONPATH=<api worktree tmp/py314-deps> && python -m unittest discover -s tests/controlplane` | 3.14.6 | **Ran 188 — OK** (`...-controlplane-suite.log`) |

Test count 292 → 300: +1 store M1 pin, +1 `test_multi_volume_sweep_one_instant_nothing_swallowed`,
+1 `test_read_only_note_reaches_admins_at_ok_and_notice_levels`,
+1 `test_warning_level_with_note_carries_the_note_param`,
+1 `test_stale_kind_fires_backup_stale_at_warning_severity`,
+1 `test_stale_kind_requires_the_caller_numbers_fail_closed`,
+1 `test_staleness_severity_matches_the_matrix_path`,
+1 `test_path_shaped_keys_are_flagged_sensitive`.
(`test_published_kinds_fire_the_failed_rule` was split into
`test_policy_kinds_fire_the_failed_rule` + the stale pins; count unchanged.)

`capture_env.py --out` records: `20261223-SPR2-A7-05-py3146-env.json`,
`20261223-SPR2-A7-05-py31214-env.json` (dev host; `target_pi` recorded
unverified per AGENT_SYSTEM §2 rule 5).

## Assumptions (explicitly not verified)

- `note` firing `storage_capacity_warning` at ok/notice is the closest
  published rule for "read-only volume needs admin attention"; no dedicated
  rule exists and inventing one is out of scope (rules are the serialized
  §12 surface). Severity choice is A7-documented (README emitter table).
- The path-shape heuristic is conservative, not a validator: stable keys per
  the storage README (`fs:vol-a`) contain no `/ \ ..` or drive prefix; a
  caller passing a real path flags sensitive instead of raising (data
  keeps flowing to admins, never leaks to general viewers).
- Cross-path coalescing for M3 (matrix alert ↔ emitter alert with identical
  params at the same instant) follows from the shared param formatting; the
  matrix supplies `age_hours`/`limit_hours` at `.1f` — same identity, one
  record. Behavior noted, pinned indirectly by the severity-consistency test.
- No Pi validation performed (R1; nothing was executed on a host).

## Rollback

Drop branch `task/SPR2-A7-05`, or revert the fix commits; store semantics
revert to `(code, source)` dedup (M1 defect returns); no schema, no data
migration involved either way.
