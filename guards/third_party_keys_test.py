#!/usr/bin/env python3
"""The TMDB-key guard, shown to refuse each shape it claims to, and the real `data/` shown clean."""
import json
import os
import tempfile
import unittest

from . import third_party_keys as guard


class Refusal(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)

    def write(self, name, text):
        path = os.path.join(self.dir.name, name)
        with open(path, "w", encoding="utf-8") as handle:
            handle.write(text)
        return path

    def test_a_clean_file_passes(self):
        path = self.write("a.json", json.dumps({"id": 1, "titles": [{"name": "x", "year": 1999}]}))
        self.assertEqual(guard.violations([path]), [])

    def test_every_forbidden_key_is_refused_at_the_top_level(self):
        for key in sorted(guard.FORBIDDEN):
            with self.subTest(key=key):
                path = self.write("a.json", json.dumps({key: 1}))
                self.assertEqual(guard.violations([path]), [(path, [key])])

    def test_a_key_is_found_at_depth(self):
        path = self.write("a.json", json.dumps({"rows": [{"detail": {"vote_count": 9}}]}))
        self.assertEqual(guard.violations([path]), [(path, ["vote_count"])])

    def test_a_jsonl_line_is_checked(self):
        path = self.write("a.jsonl", '{"id": 1}\n\n{"id": 2, "overview": "text"}\n')
        self.assertEqual(guard.violations([path]), [(path, ["overview"])])

    def test_a_value_is_not_a_key(self):
        path = self.write("a.json", json.dumps({"note": "the overview and popularity words"}))
        self.assertEqual(guard.violations([path]), [])

    def test_a_malformed_jsonl_line_is_an_error_not_a_pass(self):
        path = self.write("a.jsonl", '{"overview": 1}\n{not json\n')
        with self.assertRaises(ValueError):
            guard.forbidden_keys(path)


class ThisRepo(unittest.TestCase):
    def test_the_committed_data_is_clean(self):
        files = guard.committed_data_files()
        self.assertTrue(files, "the guard found no committed data files, so it checked nothing")
        self.assertEqual(guard.violations(files), [])


if __name__ == "__main__":
    unittest.main()
