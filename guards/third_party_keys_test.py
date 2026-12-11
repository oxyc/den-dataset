#!/usr/bin/env python3
"""The TMDB-key guard, shown to refuse each shape it claims to, and the real `data/` shown clean."""
import json
import os
import shutil
import subprocess
import sys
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


class CommandLine(unittest.TestCase):
    """The guard run as CI runs it, in a repository of its own: exit 0 when clean, exit 1 once a key is
    committed."""

    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.repo = self.dir.name
        os.makedirs(os.path.join(self.repo, "guards"))
        os.makedirs(os.path.join(self.repo, "data"))
        shutil.copy(guard.__file__, os.path.join(self.repo, "guards", "third_party_keys.py"))
        self.git("init", "-q")

    def git(self, *args):
        subprocess.run(["git", "-C", self.repo, *args], check=True, capture_output=True)

    def commit(self, name, value):
        with open(os.path.join(self.repo, "data", name), "w", encoding="utf-8") as handle:
            json.dump(value, handle)
        self.git("add", "--", f"data/{name}")

    def run_guard(self):
        return subprocess.run([sys.executable, "-I", os.path.join(self.repo, "guards", "third_party_keys.py")],
                              capture_output=True, text=True)

    def test_exit_status_follows_what_is_committed(self):
        self.commit("clean.json", {"id": 1, "name": "x"})
        clean = self.run_guard()
        self.assertEqual(clean.returncode, 0, clean.stderr)

        self.commit("planted.json", {"rows": [{"id": 1, "vote_count": 12}]})
        planted = self.run_guard()
        self.assertEqual(planted.returncode, 1)
        self.assertIn("data/planted.json", planted.stderr)
        self.assertIn("vote_count", planted.stderr)

    def test_an_uncommitted_file_is_not_checked(self):
        with open(os.path.join(self.repo, "data", "scratch.json"), "w", encoding="utf-8") as handle:
            json.dump({"overview": "text"}, handle)
        self.commit("clean.json", {"id": 1})
        self.assertEqual(self.run_guard().returncode, 0)


class ThisRepo(unittest.TestCase):
    def test_the_committed_data_is_clean(self):
        files = guard.committed_data_files()
        self.assertTrue(files, "the guard found no committed data files, so it checked nothing")
        self.assertEqual(guard.violations(files), [])


if __name__ == "__main__":
    unittest.main()
