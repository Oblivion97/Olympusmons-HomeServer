"""Shared helpers for the platform-group tests (SPR2-A0-02)."""

from __future__ import annotations

import importlib.util
import subprocess
import sys
import uuid
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
PLATFORM_DIR = REPO_ROOT / "platform"
COMPOSE_PATH = PLATFORM_DIR / "compose.yaml"
CADDYFILE_PATH = PLATFORM_DIR / "Caddyfile.template"
VALIDATOR_PATH = PLATFORM_DIR / "validate_platform.py"
WORKSPACE_TMP = REPO_ROOT / "tmp" / "spr2-a0-02-tests"


def load_validator():
    """Import platform/validate_platform.py by path (avoids any ambiguity
    with the stdlib `platform` module name)."""
    spec = importlib.util.spec_from_file_location(
        "olympus_validate_platform", VALIDATOR_PATH
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def run_validator(compose_text: str, caddyfile_text: str):
    """Run the checker CLI against tmp copies; return (exit_code, stdout)."""
    WORKSPACE_TMP.mkdir(parents=True, exist_ok=True)
    token = uuid.uuid4().hex[:10]
    compose_copy = WORKSPACE_TMP / f"compose-{token}.yaml"
    caddy_copy = WORKSPACE_TMP / f"Caddyfile-{token}.template"
    compose_copy.write_text(compose_text, encoding="utf-8")
    caddy_copy.write_text(caddyfile_text, encoding="utf-8")
    try:
        proc = subprocess.run(
            [sys.executable, str(VALIDATOR_PATH), str(compose_copy), str(caddy_copy)],
            capture_output=True,
            text=True,
            timeout=60,
        )
        return proc.returncode, proc.stdout + proc.stderr
    finally:
        for path in (compose_copy, caddy_copy):
            try:
                path.unlink()
            except OSError:
                pass
