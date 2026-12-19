"""Unit tests for capture_env.py --out (A8-09 Low-1 fix, SPR1-A9-02).

Accepted by A0 as the durable regression net per A8-10 §10 (adjudicated
"conditionally accepted" with this file's two corrections applied):
REPO_ROOT is parents[1] at tests/ depth, and the module docstring reflects the
committed location. Originally developed as a gitignored probe under
tmp/spr1-a9-02 because SPR1-A9-02's committed scope was scripts/ + README only.

Run from the repository root:
    python -m unittest discover -s tests -p "test_capture_env.py" -v
"""

from __future__ import annotations

import contextlib
import io
import json
import shutil
import sys
import unittest
import uuid
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "scripts"))

import capture_env  # noqa: E402  (path set above)

# Temp bases must live INSIDE the workspace and must be created with a plain
# mkdir: the DSH sandbox denies Python writes into tempfile.mkdtemp() dirs
# (owner-only ACL) and into the OS temp area, while plain workspace paths are
# writable (same reason A2's registry suite writes its DBs under tmp/).
PROBE_DIR = REPO_ROOT / "tmp" / "spr1-a9-02" / "probe"


class OutFlagTests(unittest.TestCase):
    def setUp(self) -> None:
        PROBE_DIR.mkdir(parents=True, exist_ok=True)
        self.base = PROBE_DIR / ("t-" + uuid.uuid4().hex[:12])
        self.base.mkdir()
        self.addCleanup(shutil.rmtree, self.base, True)

    def test_out_file_created_valid_utf8_json(self):
        target = self.base / "env.json"
        with contextlib.redirect_stdout(io.StringIO()) as captured:
            rc = capture_env.main(["--out", str(target)])
        self.assertEqual(rc, 0)
        self.assertTrue(target.is_file())
        data = target.read_bytes()
        self.assertNotIn(b"\x00", data)                       # never UTF-16
        self.assertFalse(data.startswith(b"\xef\xbb\xbf"))    # no UTF-8 BOM
        self.assertFalse(data.startswith(b"\xff\xfe"))        # no UTF-16LE BOM
        record = json.loads(data.decode("utf-8"))             # strict UTF-8 decode
        self.assertEqual(record["schema"], capture_env.SCHEMA)

    def test_parent_directories_created(self):
        target = self.base / "deeply" / "nested" / "env.json"
        self.assertFalse(target.parent.exists())
        with contextlib.redirect_stdout(io.StringIO()):
            rc = capture_env.main(["--out", str(target)])
        self.assertEqual(rc, 0)
        self.assertTrue(target.is_file())

    def test_stdout_unchanged_when_omitted(self):
        with contextlib.redirect_stdout(io.StringIO()) as captured:
            rc = capture_env.main([])
        self.assertEqual(rc, 0)
        text = captured.getvalue()
        self.assertTrue(text.endswith("\n"))
        record = json.loads(text)  # valid JSON on stdout, as always
        self.assertEqual(record["schema"], capture_env.SCHEMA)
        # byte-for-byte stable against the canonical renderer
        self.assertEqual(text, capture_env._render(record))

    def test_no_stdout_output_when_out_given(self):
        target = self.base / "env.json"
        with contextlib.redirect_stdout(io.StringIO()) as captured:
            rc = capture_env.main(["--out", str(target)])
        self.assertEqual(rc, 0)
        self.assertEqual(captured.getvalue(), "")

    def test_out_content_matches_stdout_record(self):
        target = self.base / "file.json"
        with contextlib.redirect_stdout(io.StringIO()) as file_run:
            self.assertEqual(capture_env.main(["--out", str(target)]), 0)
        with contextlib.redirect_stdout(io.StringIO()) as stdout_run:
            self.assertEqual(capture_env.main([]), 0)
        from_file = json.loads(target.read_bytes().decode("utf-8"))
        from_stdout = json.loads(stdout_run.getvalue())
        # only the timestamp may differ between the two invocations
        from_file.pop("generated_at_utc")
        from_stdout.pop("generated_at_utc")
        self.assertEqual(from_file, from_stdout)
        del file_run  # silence unused-var lint; the value is intentionally empty

    def test_overwrites_existing_file_atomically_clean(self):
        target = self.base / "env.json"
        target.write_bytes(b"JUNKJUNK" * 64)
        with contextlib.redirect_stdout(io.StringIO()):
            rc = capture_env.main(["--out", str(target)])
        self.assertEqual(rc, 0)
        data = target.read_bytes()
        self.assertNotIn(b"JUNK", data)
        json.loads(data.decode("utf-8"))
        # no temp sibling left behind
        leftovers = [p.name for p in self.base.iterdir() if p.name != "env.json"]
        self.assertEqual(leftovers, [])

    def test_unwritable_target_exits_1_with_stderr(self):
        blocker = self.base / "blocker"
        blocker.write_text("a file, not a directory", encoding="utf-8")
        target = blocker / "child.json"  # parent exists as a FILE -> mkdir fails
        with contextlib.redirect_stdout(io.StringIO()), \
                contextlib.redirect_stderr(io.StringIO()) as err:
            rc = capture_env.main(["--out", str(target)])
        self.assertEqual(rc, 1)
        self.assertIn("cannot write", err.getvalue())
        self.assertFalse(target.exists())


if __name__ == "__main__":
    unittest.main()
