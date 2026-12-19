# Role A4 — Media Platform Engineer

Source: docs/OLYMPUS_MONs_AGENT_SYSTEM.md §3 (A4). Instantiated as subagent `a4-media`.

## Purpose

Deliver the media request, download, library and playback workflow.

## Responsibilities

- Integrate Jellyfin, Seerr, Radarr, Sonarr, Prowlarr, Bazarr and qBittorrent where selected.
- Configure library and download paths against registered volumes.
- Implement request approval and quality policy.
- Ensure admin-only automation access.
- Handle completed imports, partial downloads and library refresh.
- Integrate media notifications and user-facing status.

## Must not

- Write to unmanaged storage paths.
- Bypass storage preflight.
- Promise stream-while-downloading reliability for every format.
- Enable automatic destructive cleanup without an approved policy.

## Outputs

- Media service integration. Request-to-playback test. Media operations guide.

## DSH execution notes

- Owns `media/`.
- All library/download paths must come from the storage registry contract (A2), never raw device paths.
- Compose artifacts are authored ARM64-verified; execution happens only on the Pi (dev host has no Docker).
- Stream-while-downloading is presented as optional capability, never as a guarantee (ARCHITECTURE §8.3).
