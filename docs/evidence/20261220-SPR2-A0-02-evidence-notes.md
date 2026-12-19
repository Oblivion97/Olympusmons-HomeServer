# SPR2-A0-02 evidence notes — platform group (reverse proxy) — 2026-12-20

Paired machine records (tests/README.md §3 convention):

* Environment record: `20261220-SPR2-A0-02-env.json` (`runtime.version` =
  3.14.6, system Python; branch `task/SPR2-A0-02`).
* Verbatim suite log: `20261220-SPR2-A0-02-py3146-platform-suite.log`
  (`python -m unittest discover -s tests/platform -v` from the repository
  root — `Ran 52 tests ... OK`, exit 0).

## Rule zero statement

* Host: Windows dev workstation (see the `host` section of the env record).
* Runtime: **system Python 3.14.6** — stdlib-only tooling; the DSH bundled
  runtime was NOT used and nothing was installed into any runtime (no
  third-party dependencies exist in this task).
* **This result is NOT Raspberry Pi evidence.** `target_pi` is
  `"unverified": true` by design. Deployment, `caddy validate`, `docker
  compose config`, digest re-verification of the pulled artifact, and live
  routing checks are Pi-gated, owner-approved steps.

## Dev-host limitations (documented, by design)

* The Caddy binary is ABSENT on the dev host — validation is STRUCTURAL ONLY
  (`platform/validate_platform.py`, stdlib; mutation-probed in
  `tests/platform/test_validate_platform.py`).
* The compose file is asserted textually; it is not parsed as YAML on the dev
  host (no third-party libraries per ADR-0001).

## Caddy image re-verification (2026-12-20, Docker Hub registry API)

URL cited: https://hub.docker.com/v2/repositories/library/caddy/tags/2.11.9-alpine

Verbatim fetch result (abridged to the architecture-relevant fields):

```
tag: 2.11.9-alpine
tag_last_pushed: 2026-11-13T08:52:38.2183Z
manifest_list_digest: sha256:003a97808e781aa9f7e75cc2f43d34d461099031faf5e20faefb9f61126836f0
  amd64 linux  sha256:fc9cbc100585871d18d4e451cca7021785c90a7006087427ae5ceb3e4efe6424 size= 24793574
  arm64 linux  sha256:9ee998103a2bc0d4392bbe9738b4069da1562d6920b3cd8088cfd098a8270120 size= 23506604
  arm   linux  sha256:cd089201b7f688bdf591b1b4294dfa387e5a3a044b57865b56216c061e6fda3b size= 23095171
  riscv64 linux sha256:c1452cfb7312272d50f6e234f1c477f9a9ef130ef5642b3ca9ed0a7fdcb01287 size= 23764743
  (+ ppc64le, s390x, arm/v6, and provenance/referrer entries)
```

Pinned in `platform/compose.yaml`: the manifest-list digest
(`sha256:003a97…`), with the linux/arm64 per-arch digest (`sha256:9ee998…`,
23,506,604 bytes ≈ 22.4 MiB) documented in the header.

**Survey correction (recorded for A0; not silently applied to the survey):**
`docs/research/arm64-image-survey.md` §2.10 lists `sha256:9ee998…` as the
"manifest list" digest; the 2026-12-20 registry API shows that value is the
linux/arm64 PER-ARCH digest and the current tag digest is `sha256:003a97…`.
Tag last push is still 2026-11-13 — a labeling correction, not tag drift.

## Structural validation output (verbatim)

```
python platform\validate_platform.py
OK: platform authoring satisfies all structural rules (compose pin/exposure/hardening; Caddyfile TLS/auth/routing)
```

Mutation probes (each must FAIL with its rule id) run in
`tests/platform/test_validate_platform.py.MutationProbeTests`: widened
0.0.0.0 default bind, literal 0.0.0.0 port, digest stripped, digest tampered,
wildcard host site, `auto_https on`, unmarked active TLS site, active
`basic_auth`, active `/seerr` subpath, Docker-socket mount, host networking —
11 probes, all rejected.

## Exposure posture (for the record)

Every published port binds the HOST LOOPBACK by default (tunnel-only access,
ARCHITECTURE §14); no 443 publish (`auto_https off`); Caddy admin API bound to
the container loopback only; no router port-forwarding; no public exposure.
Every widening (LAN bind, TLS lane, media fronting) is an R3/R2 owner-gated
deployment change documented in `platform/README.md` §2.
