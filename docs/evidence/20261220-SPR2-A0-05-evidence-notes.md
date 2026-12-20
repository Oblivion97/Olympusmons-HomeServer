# SPR2-A0-05 evidence notes — notification endpoints (2026-12-20)

Paired machine records (tests/README.md §3 convention):

* Environment record: `20261220-SPR2-A0-05-env.json` (`capture_env --out`;
  `runtime.version` = 3.14.6).
* Verbatim suite log: `20261220-SPR2-A0-05-py3146-controlplane-suite.log`
  (`python -m unittest discover -s tests/controlplane -v` from the
  repository root — `Ran 136 tests ... OK`, exit 0).

## Rule zero statement

* Host: Windows dev workstation (see `host` section of the env record).
* Runtime: **system Python 3.14.6** (`runtime.executable` in the record).
* **This result is NOT Raspberry Pi evidence.** `target_pi` is
  `"unverified": true` by design; the Pi deployment of this API is a
  separate, owner-gated task. No claim in SPR2-A0-05 substitutes for target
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
```

No PUT/PATCH/DELETE route exists. The inventory is asserted literally in
`ALLOWED_INVENTORY` (13 API routes + OpenAPI); the new-mutation gate is
asserted in the same file (`NotificationMutationGatingTests`).

## Gating proof (default configuration)

With the flag unset (the only default), both mutation routes answer

```
503 {"error": {"code": "mutations_disabled", ...}}
```

and the fixture store's record state AND audit trail are unchanged
(asserted in `test_route_safety.py::NotificationMutationGatingTests` and
`test_notifications_fail_closed.py::MutationGateTests`). Fail-closed parsing:
only the exact string `1` enables; `true`, `TRUE`, `yes`, `on`, `0`, `1 `,
` 1`, `enabled`, `` (empty) all stay OFF (subTest matrix in
`test_route_safety.py`).

## Redaction proof (R7-1, download-path fixture)

`tests/controlplane/test_notifications_fail_closed.py::RawParamsNeverLeakTests`
seeds a sensitive download path (`/srv/media/inbox/alice-private`) and a
sensitive backup folder (`/srv/backup/family-photos`) into the fixture store
(`NotificationParam(sensitive=True)`, values verified in-store first), then
asserts across the list endpoint (unfiltered, filtered by
severity/source/state, and paged), the ack/resolve mutation responses, and
the 403/404/409/503 error envelopes that the raw values appear in NO response
body while `[redacted]` appears in the rendered messages. The API models
deliberately do not mirror `template`/`params` at all (crosscheck-pinned in
`test_contract_crosscheck.py`).

## Refusal mapping proof

* unknown id → 404 `unknown_notification` (store `NotificationNotFound`),
  state unchanged, store writes the refusal audit itself;
* unauthorized actor → 403 `forbidden` (store `NotificationPermissionError`),
  actor recorded in the store's refusal audit;
* ack on resolved → 409 `illegal_transition` (store `NotificationStateError`);
* persisted corruption (unparseable params row) → 500 `internal` envelope,
  no stack trace (F-1 loud surfacing).

## Test-count delta

81 tests before this task (SPR2-A0-01 baseline; re-run green at the start of
SPR2-A0-05) → 136 after: +5 route-safety (inventory + gating), +8 crosscheck,
+15 endpoint, +27 notifications fail-closed. The four initially-red
route-safety tests (old inventory) were red FIRST, then updated together with
the implementation commit — the route-safety discipline (ADR-0003 §2) held.
