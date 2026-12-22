# SPR2-A0-06 evidence notes — Storage Explorer API endpoints (2026-12-22)

Paired machine records (tests/README.md §3 convention):

* Environment record: `20261222-SPR2-A0-06-py3146-env.json` (`capture_env
  --out`; `runtime.version` = 3.14.6).
* Verbatim suite log: `20261222-SPR2-A0-06-py3146-controlplane-suite.log`
  (`python -m unittest discover -s tests/controlplane -v` from the
  repository root — `Ran 188 tests ... OK`, exit 0).
## Rule zero statement

* Host: Windows dev workstation (see `host` section of the env record).
* Runtime: **system Python 3.14.6** (`runtime.executable` in the record).
* **This result is NOT Raspberry Pi evidence.** `target_pi` is
  `"unverified": true` by design; the Pi deployment of this API is a
  separate, owner-gated task. No claim in SPR2-A0-06 substitutes for target
  validation.

## Documented testing deviation (ADR-0003 §4): single runtime

API tests ran under the **system Python only**. The DSH bundled runtime
(3.12.14) was NOT used for any part of this task and NOTHING was installed
into it. The core packages (storage/identity/monitoring/backup) keep their
dual-runtime guarantee; this deviation applies to the control-plane API layer
only, exactly as ADR-0003 §4 records.

## Dependency arrangement (unchanged from SPR2-A0-01)

No installation happened in this task. The pinned wheel tree unpacked by
SPR2-A0-01 lives at `<repo>\.worktrees\api\tmp\py314-deps` (gitignored) and
was used via `PYTHONPATH`:

```
$env:PYTHONPATH = "C:\Users\mahmudu.hasan\Documents\Exp Work Space\Olympusmons\.worktrees\api\tmp\py314-deps"
python -m unittest discover -s tests/controlplane -v
```

Same interpreter, same versions as the pins in `controlplane/requirements.txt`
(fastapi 0.168.3, starlette 1.11.2, pydantic 2.14.4, httpx 0.29.0, …). The
starlette 1.11.2 `StarletteDeprecationWarning` at `fastapi.testclient` import
appears on stderr (documented in controlplane/README.md §5; no functional
impact).

## Scope discipline

`storage/` was NOT touched (integrated truth — verified via `git status` /
the commit diff: only `controlplane/`, `tests/controlplane/` and this
evidence record are in the task branch). All fixture inventory state is
seeded through the model's PUBLIC `apply_scan` API — never direct SQL.

## Route inventory (machine-checked by tests/controlplane/test_route_safety.py)

```
GET  /openapi.json
GET  /api/v1/health
GET  /api/v1/volumes
GET  /api/v1/volumes/{volume_key}
GET  /api/v1/volumes/{volume_key}/dependencies
GET  /api/v1/volumes/{volume_key}/eject-preview
GET  /api/v1/audit
POST /api/v1/admission/evaluate        (pure computation, no state)
GET  /api/v1/identity/roles
GET  /api/v1/identity/capabilities
GET  /api/v1/notifications             (SPR2-A0-05; Audience.GENERAL renderings)
POST /api/v1/notifications/{notification_id}/ack      (R2-for-runtime; default OFF)
POST /api/v1/notifications/{notification_id}/resolve  (R2-for-runtime; default OFF)
GET  /api/v1/explorer/search                    (SPR2-A0-06; always live, read-only)
GET  /api/v1/explorer/volume/{volume_key}/files (SPR2-A0-06; always live, read-only)
GET  /api/v1/explorer/reconciliation            (SPR2-A0-06; always live, read-only)
POST /api/v1/explorer/scan-ingest              (R2-for-runtime; default OFF)
```

No PUT/PATCH/DELETE route exists. The inventory is asserted literally in
`ALLOWED_INVENTORY` (17 API routes + OpenAPI); both mutation gates are
asserted in the same file
(`NotificationMutationGatingTests` + `IngestGateRouteSafetyTests`).

## Ingest gating proof (default configuration)

With the flag unset (the only default), `POST /explorer/scan-ingest` answers

```
503 {"error": {"code": "ingest_disabled", ...}}
```

and the fixture inventory's row count AND audit trail are unchanged
(asserted in `test_route_safety.py::IngestGateRouteSafetyTests` and
`test_explorer_fail_closed.py::IngestGateTests`). Fail-closed parsing:
only the exact string `1` enables; `true`, `TRUE`, `yes`, `on`, `0`, `1 `,
` 1`, `enabled`, `` (empty) all stay OFF (subTest matrix). The gate is
checked BEFORE any inventory access (a completely unconfigured inventory
still answers the uniform 503 `ingest_disabled`) and BEFORE body validation
(missing actor → 503, mirroring the ADR-0005 notification layering).

## §7.6 identity-rule proof

* `test_explorer_endpoints.py` proves the API's answer EQUALS the model's
  own `locate()` output for the same registry-backed expectation
  (`test_expectation_is_registry_backed_not_inventory_backed`) — identity
  verification is the model's job, the API only resolves the expectation
  from the volume registry.
* `identity_mismatch` is served with `volume_key: null` (no drive is
  NAMED as the answer) + `contenders` naming every claimant; the EXPECTED
  volume's display info is attached (what should be there), never the
  claiming (wrong) drive as the answer.
* `identity_unknown` is exercised end-to-end over HTTP with a
  partition-UUID-only registry row (no fs UUID): refused with
  `expected_identity_has_no_fs_uuid`, `volume_key: null`.
* A path under no registered mount point → 404 `unknown_volume` (the API
  refuses to invent an expectation).

## Zero-write refusal proof (inventory open contract)

`test_explorer_fail_closed.py::InventoryDatabaseFailClosedTests`: missing
path (file not created), zero-byte file (SHA-unchanged, never initialized),
garbage file, foreign-table DB (byte-identical refusal, SHA-256 asserted),
volume-registry DB refused as inventory (dedicated-DB rule).

## Test-count delta

136 tests before this task (SPR2-A0-05 baseline; re-run green at the start
of SPR2-A0-06) → 188 after: **+52**.

| Module | Before | After | Δ |
|---|---|---|---|
| `test_route_safety.py` | 13 | 16 | +3 (`IngestGateRouteSafetyTests`: default-off with untouched inventory, env variants, reads-not-gated; the POST-set test renamed for the 4th POST) |
| `test_contract_crosscheck.py` | 34 | 43 | +9 (`InventoryContractCrosscheck`: FILE_CATEGORIES, LocateKind, ScanVerdictKind, FileRecord/VolumeClaim/ScanEntry field sets vs `to_dict()`, served locate shape vs the model's own serialization, error codes) |
| `test_endpoints.py` | 48 | 48 | — |
| `test_explorer_endpoints.py` | — | 24 | new |
| `test_explorer_fail_closed.py` | — | 16 | new |
| `test_notifications_fail_closed.py` | 27 | 27 | — |
| `test_fail_closed.py` | 14 | 14 | — |
