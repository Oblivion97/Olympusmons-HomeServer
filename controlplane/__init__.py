"""Olympus Mons control-plane HTTP API (SPR2-A0-01; ADR-0003).

READ-ONLY by design: GET routes plus one pure-computation POST
(``/api/v1/admission/evaluate``). No mutating endpoint exists and a
machine-checked test (``tests/controlplane/test_route_safety.py``) pins the
exact route inventory. Any future mutating route requires its own brief,
risk classification (R2/R3) and owner gate.
"""

from controlplane.app import create_app

__all__ = ["create_app"]
