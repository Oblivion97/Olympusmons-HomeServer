"""Unit tests for the purity and portability contract of ``monitoring/``.

The packages require: pure decision functions (no telemetry collection, no
OS probing), stdlib only, a Python API surface of at most 3.11, and a
decision type that cannot express terminating an existing stream.  The §12
notification store (SPR2-A7-03) is the documented exception to "no I/O": it
is a local SQLite store in a dedicated database — still no OS probing, no
telemetry collection and no network code, which these tests keep
mechanically true.
"""

from __future__ import annotations

import ast
import enum
import pathlib
import re
import unittest

import monitoring

PACKAGE_DIR = pathlib.Path(__file__).resolve().parents[2] / "monitoring"

#: The complete set of modules the monitoring package may import.
#: ``__future__`` enables postponed annotations; ``sqlite3``/``json``/
#: ``datetime``/``string`` serve the §12 notification store (local DB and
#: message rendering only — no network, no OS probing, no telemetry).
#: ``hashlib``/``secrets`` (SPR2-A7-06) serve the decision store only: the
#: bounded snapshot fingerprint / policy digest (SHA-256) and the opaque
#: decision id (``secrets.token_hex``) — pure computation, no I/O surface.
ALLOWED_IMPORTS = {
    "__future__",
    "contextlib",
    "dataclasses",
    "datetime",
    "enum",
    "hashlib",
    "json",
    "math",
    "secrets",
    "sqlite3",
    "string",
    "typing",
}

#: Raw text tokens that must never appear in ``monitoring/`` sources
#: (SPR1-A8-06 LOW-4): no file I/O, no process/socket/URL access, and no
#: pathlib write APIs — even if a future import allowlist were relaxed.
FORBIDDEN_IO_TOKENS = (
    "open(",
    "subprocess",
    "socket",
    "urllib",
    "os.system",
    ".write_text(",
    ".write_bytes(",
    ".mkdir(",
    ".unlink(",
    ".touch(",
)

#: Sibling packages monitoring/ must NEVER import (SPR2-A7-04): emitters
#: consume other modules' published shapes via duck typing (the same pattern
#: media/throttling.py uses against monitoring's Decision); package imports
#: would create a reverse dependency and a shared-surface tangle.
FORBIDDEN_SIBLING_PACKAGES = ("storage", "identity", "backup", "media")

#: AST ``Call`` shapes that constitute I/O regardless of how they are named.
#: ``__import__`` (SPR2-A7-05 L1): the import *function* is an import — a
#: string-call sibling import (`__import__("storage")`) must not slip past
#: the statement-level AST walk.
FORBIDDEN_CALL_FUNCTIONS = {"open", "system", "popen", "__import__"}
FORBIDDEN_CALL_ATTRIBUTES = {
    "write_text",
    "write_bytes",
    "mkdir",
    "unlink",
    "touch",
    "system",
    "popen",
}

#: String-call import shapes targeting a sibling package (L1): the raw token
#: scan of the sibling test plus this AST check catch what `import`-keyword
#: regexes cannot (the call is `__import__("x")` / `importlib.import_module("x")`).
_STRING_IMPORT_RE = re.compile(
    r"(?:__import__|import_module)\s*\(\s*(?:r|b|f|u|rb|br|fr|rf)?"
    r"[\"'](storage|identity|backup|media)\b"
)


def monitoring_sources():
    return sorted(PACKAGE_DIR.glob("*.py"))


class PurityTests(unittest.TestCase):
    def test_package_sources_exist(self):
        sources = monitoring_sources()
        self.assertGreaterEqual(len(sources), 5)

    def test_only_stdlib_data_model_imports_are_used(self):
        """No OS probing, no I/O, no telemetry imports anywhere."""
        for path in monitoring_sources():
            with self.subTest(file=path.name):
                tree = ast.parse(path.read_text(encoding="utf-8"),
                                 filename=str(path))
                imported = set()
                for node in ast.walk(tree):
                    if isinstance(node, ast.Import):
                        imported.update(
                            alias.name.split(".")[0] for alias in node.names
                        )
                    elif isinstance(node, ast.ImportFrom) and node.level == 0:
                        if node.module:
                            imported.add(node.module.split(".")[0])
                self.assertLessEqual(imported, ALLOWED_IMPORTS)

    def test_syntax_stays_within_the_python_311_surface(self):
        for path in monitoring_sources():
            with self.subTest(file=path.name):
                source = path.read_text(encoding="utf-8")
                try:
                    ast.parse(source, filename=str(path),
                              feature_version=(3, 11))
                except SyntaxError as error:  # pragma: no cover - failure path
                    self.fail(f"{path.name} uses post-3.11 syntax: {error}")

    def test_no_io_call_sites(self):
        """SPR1-A8-06 LOW-4: no I/O call sites anywhere in monitoring/.

        Scans every module for forbidden I/O tokens (open(, subprocess,
        socket, urllib, os.system, pathlib write APIs) and for AST Call
        nodes invoking them, so the no-I/O guarantee stays mechanically
        enforced as the package grows.
        """
        for path in monitoring_sources():
            with self.subTest(file=path.name):
                source = path.read_text(encoding="utf-8")
                for token in FORBIDDEN_IO_TOKENS:
                    self.assertNotIn(
                        token,
                        source,
                        msg=(f"{path.name} contains forbidden I/O token "
                             f"{token!r}"),
                    )
                tree = ast.parse(source, filename=str(path))
                for node in ast.walk(tree):
                    if not isinstance(node, ast.Call):
                        continue
                    if isinstance(node.func, ast.Name):
                        self.assertNotIn(
                            node.func.id,
                            FORBIDDEN_CALL_FUNCTIONS,
                            msg=f"{path.name} calls {node.func.id}()",
                        )
                    elif isinstance(node.func, ast.Attribute):
                        self.assertNotIn(
                            node.func.attr,
                            FORBIDDEN_CALL_ATTRIBUTES,
                            msg=f"{path.name} calls .{node.func.attr}()",
                        )

    def test_no_sibling_package_imports(self):
        """SPR2-A7-04: emitters consume other packages' shapes via duck
        typing — no storage/identity/backup/media import exists in
        monitoring source (checked as Import/ImportFrom nodes, as raw
        ``from <package>`` / ``import <package>`` tokens, and — L1,
        SPR2-A7-05 — as string-call imports: ``__import__("storage")`` /
        ``importlib.import_module("storage")``)."""
        token_pattern = re.compile(
            r"(?<![\w.\-])(?:import|from)\s+(?:%s)\b"
            % "|".join(FORBIDDEN_SIBLING_PACKAGES)
        )
        for path in monitoring_sources():
            with self.subTest(file=path.name):
                source = path.read_text(encoding="utf-8")
                match = token_pattern.search(source)
                self.assertIsNone(match, msg=(
                    f"{path.name} contains sibling-import token "
                    f"{match.group(0)!r}" if match else None))
                call_match = _STRING_IMPORT_RE.search(source)
                self.assertIsNone(call_match, msg=(
                    f"{path.name} contains a string-call sibling import "
                    f"{call_match.group(0)!r}" if call_match else None))
                tree = ast.parse(source, filename=str(path))
                for node in ast.walk(tree):
                    if isinstance(node, ast.Import):
                        for alias in node.names:
                            self.assertNotIn(
                                alias.name.split(".")[0],
                                FORBIDDEN_SIBLING_PACKAGES,
                                msg=f"{path.name} imports {alias.name}",
                            )
                    elif isinstance(node, ast.ImportFrom) and node.level == 0:
                        if node.module:
                            self.assertNotIn(
                                node.module.split(".")[0],
                                FORBIDDEN_SIBLING_PACKAGES,
                                msg=f"{path.name} imports from {node.module}",
                            )


class PublicSurfaceTests(unittest.TestCase):
    def test_declared_exports_resolve(self):
        for name in monitoring.__all__:
            with self.subTest(export=name):
                self.assertTrue(hasattr(monitoring, name))

    def test_no_enum_anywhere_expresses_terminating_an_existing_stream(self):
        for name in monitoring.__all__:
            value = getattr(monitoring, name)
            if isinstance(value, type) and issubclass(value, enum.Enum):
                with self.subTest(enum=name):
                    values = {member.value for member in value}
                    self.assertNotIn("terminate_existing", values)
                    self.assertNotIn("terminate", " ".join(values))


if __name__ == "__main__":
    unittest.main()
