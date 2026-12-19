# SPR2-A0-01 evidence notes — control-plane API (2026-12-20)

Paired machine records (tests/README.md §3 convention):

* Environment record: `20261220-SPR2-A0-01-env.json` (name per the task brief;
  the runtime tag this convention normally adds is inside the record —
  `runtime.version` = 3.14.6).
* Verbatim suite log: `20261220-SPR2-A0-01-py3146-controlplane-suite.log`
  (`python -m unittest discover -s tests/controlplane -v` from the repository
  root — `Ran 81 tests ... OK`, exit 0).

## Rule zero statement

* Host: Windows dev workstation (see `host` section of the env record).
* Runtime: **system Python 3.14.6** (`runtime.executable` in the record).
* **This result is NOT Raspberry Pi evidence.** `target_pi` is
  `"unverified": true` by design; the Pi deployment of this API is a separate,
  owner-gated task. No claim in SPR2-A0-01 substitutes for target validation.

## Documented testing deviation (ADR-0003 §4): single runtime

API tests ran under the **system Python only**. The DSH bundled runtime
(3.12.14) was NOT used for any part of this task and NOTHING was installed
into it. The core packages (storage/identity/monitoring/backup) keep their
dual-runtime guarantee; this deviation applies to the control-plane API layer
only, exactly as ADR-0003 §4 records.

## Documented install deviation (this session's sandbox)

`python -m pip install` could not execute in this session: pip's work
directories are `tempfile.mkdtemp` folders and the session file sandbox denies
file writes inside mkdtemp-created directories (verified by probe); system-
and user-site-packages are outside the sandbox scope, and approval escalation
is disabled for this delegated session. Therefore:

* the exact versions were resolved from the PyPI JSON API (the same source pip
  resolves from) and the wheels were unpacked into a workspace-local,
  gitignored directory `tmp/py314-deps/`, used via `PYTHONPATH`;
* `controlplane/requirements.txt` pins that exact set (direct + transitive);
  on an unrestricted host the canonical command is
  `python -m pip install -r controlplane/requirements.txt`.

Resolved + pinned versions (2026-12-20, Python 3.14.6):
fastapi 0.168.3 · starlette 1.11.2 · pydantic 2.14.4 · pydantic-core 2.50.5 ·
uvicorn 0.58.0 · httpx 0.29.0 · anyio 4.16.0 · click 8.5.1 · h11 0.16.0 ·
httpcore 1.0.9 · idna 3.22 · certifi 2026.11.20 · annotated-types 0.8.0 ·
annotated-doc 0.0.7 · typing-extensions 4.16.0 · typing-inspection 0.4.5 ·
opentelemetry-api 1.46.2.

Environment note: starlette 1.11.2 prints a `StarletteDeprecationWarning` at
`fastapi.testclient` import ("install httpx2 instead"). httpx remains the
pinned test dependency per ADR-0003; no functional impact on this suite.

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
```

No PUT/PATCH/DELETE route exists; no mutating capability is exposed; no CORS
middleware is installed; no authentication yet (Phase 5 gateway task).
