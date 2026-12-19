"""Unit tests for the minimal YAML subset parser in media/validate_compose.py.

The parser exists so the media Compose project can be validated with the
standard library only (ADR-0001). These tests pin the supported subset and,
just as importantly, the REJECTS: flow collections, anchors, block scalars and
tab indentation must fail loudly instead of being mis-parsed (a silently
mis-parsed compose file would invalidate every downstream invariant).
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from media.validate_compose import (  # noqa: E402
    YamlSubsetError,
    extract_interpolation_vars,
    parse_env_file,
    parse_yaml_subset,
)


class MappingTests(unittest.TestCase):
    def test_simple_mapping(self) -> None:
        self.assertEqual(parse_yaml_subset("a: 1\nb: two"), {"a": "1", "b": "two"})

    def test_nested_mapping(self) -> None:
        doc = parse_yaml_subset("outer:\n  inner: 7\n  deep:\n    leaf: true\n")
        self.assertEqual(doc, {"outer": {"inner": "7", "deep": {"leaf": "true"}}})

    def test_empty_value_is_none(self) -> None:
        self.assertEqual(parse_yaml_subset("key:\n"), {"key": None})

    def test_quoted_scalar_keeps_colons(self) -> None:
        doc = parse_yaml_subset('image: "repo:tag@sha256:abc"\n')
        self.assertEqual(doc["image"], "repo:tag@sha256:abc")

    def test_comments_full_line_and_trailing(self) -> None:
        doc = parse_yaml_subset("# header\na: 1  # trailing note\n# c: ignored\n")
        self.assertEqual(doc, {"a": "1"})

    def test_hash_inside_quotes_is_not_a_comment(self) -> None:
        doc = parse_yaml_subset('a: "x # y"\n')
        self.assertEqual(doc["a"], "x # y")

    def test_value_with_interpolation(self) -> None:
        doc = parse_yaml_subset('p: "${BIND_ADDRESS:?required}:8096:8096"\n')
        self.assertEqual(doc["p"], "${BIND_ADDRESS:?required}:8096:8096")


class SequenceTests(unittest.TestCase):
    def test_sequence_of_scalars(self) -> None:
        doc = parse_yaml_subset("items:\n  - one\n  - two\n")
        self.assertEqual(doc, {"items": ["one", "two"]})

    def test_sequence_of_quoted_scalars(self) -> None:
        doc = parse_yaml_subset('opt:\n  - "a b"\n  - no-new-privileges:true\n')
        self.assertEqual(doc, {"opt": ["a b", "no-new-privileges:true"]})

    def test_sequence_of_mappings(self) -> None:
        doc = parse_yaml_subset(
            "list:\n  - name: one\n    size: 1\n  - name: two\n    size: 2\n"
        )
        self.assertEqual(
            doc,
            {"list": [{"name": "one", "size": "1"}, {"name": "two", "size": "2"}]},
        )

    def test_sequence_at_key_indent(self) -> None:
        doc = parse_yaml_subset("net:\n- media\n")
        self.assertEqual(doc, {"net": ["media"]})

    def test_sequence_of_scalars_with_colons(self) -> None:
        doc = parse_yaml_subset(
            'ports:\n  - "${BIND_ADDRESS:?x}:8096:8096"\n  - "127.0.0.1:5055:5055"\n'
        )
        self.assertEqual(
            doc["ports"], ["${BIND_ADDRESS:?x}:8096:8096", "127.0.0.1:5055:5055"]
        )


class RejectionTests(unittest.TestCase):
    def test_flow_mapping_rejected(self) -> None:
        with self.assertRaises(YamlSubsetError):
            parse_yaml_subset("a: {x: 1}")

    def test_flow_sequence_rejected(self) -> None:
        with self.assertRaises(YamlSubsetError):
            parse_yaml_subset("a: [1, 2]")

    def test_block_scalar_rejected(self) -> None:
        with self.assertRaises(YamlSubsetError):
            parse_yaml_subset("a: |\n  text\n")

    def test_anchor_rejected(self) -> None:
        with self.assertRaises(YamlSubsetError):
            parse_yaml_subset("a: &anchor 1")

    def test_alias_rejected(self) -> None:
        with self.assertRaises(YamlSubsetError):
            parse_yaml_subset("a: *anchor")

    def test_tab_indentation_rejected(self) -> None:
        with self.assertRaises(YamlSubsetError):
            parse_yaml_subset("outer:\n\tinner: 1")

    def test_unexpected_deeper_indentation_rejected(self) -> None:
        with self.assertRaises(YamlSubsetError):
            parse_yaml_subset("a: 1\n    b: 2\n")

    def test_dangling_content_rejected(self) -> None:
        with self.assertRaises(YamlSubsetError):
            parse_yaml_subset("outer:\n  inner: 1\nbroken\n")


class EnvFileTests(unittest.TestCase):
    def test_parse_key_values_and_comments(self) -> None:
        text = "# comment\n\nA=1\nB  =  spaced value  \nC=\"quoted\"\nD='sq'\n"
        self.assertEqual(
            parse_env_file(text),
            {"A": "1", "B": "spaced value", "C": "quoted", "D": "sq"},
        )

    def test_value_may_contain_equals_and_hash(self) -> None:
        self.assertEqual(parse_env_file("A=x=y#z\n"), {"A": "x=y#z"})

    def test_malformed_line_raises(self) -> None:
        with self.assertRaises(ValueError):
            parse_env_file("NOT_A_PAIR\n")

    def test_invalid_key_raises(self) -> None:
        with self.assertRaises(ValueError):
            parse_env_file("1BAD=x\n")


class InterpolationTests(unittest.TestCase):
    def test_extract_plain_and_required_vars(self) -> None:
        text = (
            'a: "${PLAIN}"\n'
            'b: "${REQUIRED:?message here}"\n'
            "c: ${OTHER}/sub\n"
            "d: ${REPEATED}:${REPEATED}\n"
        )
        self.assertEqual(
            extract_interpolation_vars(text),
            {"PLAIN", "REQUIRED", "OTHER", "REPEATED"},
        )

    def test_no_false_positives_in_urls(self) -> None:
        self.assertEqual(
            extract_interpolation_vars("curl -fsS http://127.0.0.1:8096/health"),
            set(),
        )


if __name__ == "__main__":
    unittest.main()
