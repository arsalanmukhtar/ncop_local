"""NCOP's own code as knowledge - Phase 7 of NCOP_ASSISTANT_UPGRADE_PLAN.md.

What these tests defend is not that the chunker runs. It is that the chunker
stays SELECTIVE. The failure mode of a code index is not a crash - it is quietly
indexing two thousand chunks of plumbing, which then competes with the layer and
control descriptions for the same eight retrieval slots and makes the assistant
worse at the questions operators actually ask.
"""
import ast
import io
import os
import tempfile

from django.test import SimpleTestCase

from . import assistant_code_index as ci

SRC = '\n'.join([
    '"""A throwaway module docstring."""',
    'import os',
    '',
    '# This rationale lives in a comment, not a docstring.',
    '# Measured 23 Dec 2026: it matters.',
    'def documented(a, b=2):',
    '    "Does a documented thing."',
    '    return a + b',
    '',
    '',
    'def undocumented(a):',
    '    return a',
    '',
    '',
    'class Thing:',
    '    "A documented class."',
    '',
    '    def method(self, x):',
    '        "A documented method."',
    '        return x',
    '',
    '    def helper(self):',
    '        return 1',
    '',
])


class TheChunkerReadsPythonWithTheStandardLibrary(SimpleTestCase):
    """tree-sitter is importable here only because graphifyy pulls it in, and
    requirements.txt files graphifyy under "DEV TOOLING (not required in prod)".
    An ingest that needs a dev-only dependency is an ingest that fails on the
    production box."""

    def test_nothing_here_imports_tree_sitter(self):
        src = io.open(ci.__file__, encoding="utf-8").read()
        imported = set()
        for node in ast.walk(ast.parse(src)):
            if isinstance(node, ast.Import):
                imported.update(a.name.split(".")[0] for a in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                imported.add(node.module.split(".")[0])
        self.assertNotIn("tree_sitter", imported)
        self.assertNotIn("graphifyy", imported)
        self.assertIn("ast", imported)


class _Tmp(SimpleTestCase):
    def chunks_for(self, source):
        fd, path = tempfile.mkstemp(suffix=".py")
        os.close(fd)
        io.open(path, "w", encoding="utf-8").write(source)
        self.addCleanup(lambda: os.unlink(path))
        return ci.chunk_module(path), path


class WhatGetsIndexedAndWhatDoesNot(_Tmp):
    def test_a_documented_function_is_indexed(self):
        chunks, _ = self.chunks_for(SRC)
        self.assertTrue(any("def documented(" in c for c in chunks))

    def test_an_undocumented_function_is_not(self):
        """Its signature says everything its name already said. Indexing it spends a
        retrieval slot to tell the assistant nothing."""
        chunks, _ = self.chunks_for(SRC)
        self.assertFalse(any("def undocumented(" in c for c in chunks))

    def test_the_comment_block_above_a_definition_is_kept(self):
        """Much of this codebase's reasoning is in comments, not docstrings. Losing
        them indexes the what and drops the why."""
        chunks, _ = self.chunks_for(SRC)
        text = "\n".join(chunks)
        self.assertIn("This rationale lives in a comment", text)
        self.assertIn("Measured 23 Dec 2026", text)

    def test_the_module_docstring_becomes_its_own_chunk(self):
        chunks, _ = self.chunks_for(SRC)
        self.assertTrue(any("module overview" in c and "A throwaway module docstring" in c
                            for c in chunks))

    def test_a_method_is_indexed_under_its_class(self):
        chunks, _ = self.chunks_for(SRC)
        self.assertIn("Thing.method", "\n".join(chunks))

    def test_an_undocumented_method_is_not(self):
        chunks, _ = self.chunks_for(SRC)
        self.assertNotIn("Thing.helper", "\n".join(chunks))

    def test_a_chunk_says_where_it_came_from(self):
        """A chunk the assistant cannot locate is a chunk it has to paraphrase. Every
        one carries a file and a line number so it can be cited instead."""
        chunks, _ = self.chunks_for(SRC)
        body = next(c for c in chunks if "def documented(" in c)
        self.assertRegex(body, r"ncop_internal/[^:]+\.py:\d+ - def documented\(")

    def test_a_module_that_does_not_parse_is_skipped_not_raised(self):
        chunks, _ = self.chunks_for("def broken(:\n    pass\n")
        self.assertEqual(chunks, [])


class CastsThreeIdeasAreAllImplemented(_Tmp):
    """cAST is a chunking algorithm, not a parser: recursive split at AST
    boundaries, greedy merge of consecutive siblings, size measured in
    NON-WHITESPACE characters."""

    def test_size_is_measured_in_non_whitespace_characters(self):
        """So a deeply indented method is not charged for its indentation."""
        self.assertEqual(ci._nonws("  a b\n\tc  "), 3)

    def test_consecutive_small_units_are_merged_into_one_chunk(self):
        source = "".join(
            'def f%d(a):\n    "Doc for f%d."\n    return a\n\n\n' % (i, i) for i in range(10))
        chunks, _ = self.chunks_for(source)
        self.assertLess(len(chunks), 10)
        self.assertTrue(any(c.count(" - def f") > 1 for c in chunks))

    def test_an_oversized_unit_is_split_rather_than_emitted_whole(self):
        big = "\\n\\n".join("Paragraph %d. %s" % (i, "word " * 60) for i in range(12))
        source = 'def huge(a):\n    "%s"\n    return a\n' % big
        chunks, _ = self.chunks_for(source)
        self.assertGreater(len(chunks), 1)

    def test_a_single_paragraph_bigger_than_the_budget_splits_by_line(self):
        """The recursion has to bottom out somewhere, and this codebase really does
        have paragraphs over the budget - the longest measured at 3,067 non-
        whitespace characters. Splitting by line keeps an author-written boundary
        instead of cutting mid-sentence at a character count."""
        para = "\\n".join("line %d %s" % (i, "word " * 20) for i in range(40))
        source = 'def huge(a):\n    "%s"\n    return a\n' % para
        chunks, _ = self.chunks_for(source)
        self.assertGreater(len(chunks), 1)
        for c in chunks:
            self.assertLess(ci._nonws(c), ci.BUDGET * 2)

    def test_every_split_piece_can_still_be_located(self):
        big = "\\n\\n".join("Paragraph %d. %s" % (i, "word " * 60) for i in range(12))
        source = 'def huge(a):\n    "%s"\n    return a\n' % big
        chunks, _ = self.chunks_for(source)
        for c in chunks:
            self.assertRegex(c, r"\.py:\d+ - def huge\(")


class TheRealIndexStaysSelective(SimpleTestCase):
    def test_test_modules_are_excluded(self):
        """58 test modules would add their own fixtures and assertions, and an
        operator never asks what a test asserts."""
        for path in ci.modules():
            self.assertFalse(os.path.basename(path).startswith("tests_"), path)

    def test_it_covers_the_application_modules(self):
        self.assertGreater(len(ci.modules()), 100)

    def test_the_chunk_count_stays_far_below_indexing_every_body(self):
        """THE POINT OF THE WHOLE DESIGN. Measured 23 December 2026: indexing every
        function body would produce ~2,198 chunks against a collection of ~2,377 -
        very nearly doubling it with numpy and Earth Engine plumbing. Documented
        units produce a few hundred. If this assertion ever fails, the index has
        started swallowing bodies and retrieval quality is about to drop."""
        chunks = ci.build()
        self.assertLess(len(chunks), 1200)
        self.assertGreater(len(chunks), 300)

    def test_ids_are_deterministic_so_a_re_ingest_upserts_rather_than_grows(self):
        first = [c["id"] for c in ci.build()]
        second = [c["id"] for c in ci.build()]
        self.assertEqual(first, second)
        self.assertEqual(len(first), len(set(first)))

    def test_every_chunk_declares_its_source_file(self):
        for c in ci.build():
            self.assertEqual(c["metadata"]["source_type"], "code")
            self.assertTrue(c["metadata"]["source_file"].startswith("ncop_internal/"))

    def test_no_chunk_is_wildly_over_the_budget(self):
        """Soft overflow is allowed - a locating header is added to a piece already
        near the budget - but an order of magnitude is a bug."""
        for c in ci.build():
            self.assertLess(ci._nonws(c["text"]), ci.BUDGET * 2, c["metadata"])
