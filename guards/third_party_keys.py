#!/usr/bin/env python3
"""Refuse committed `data/` files that carry TMDB-shaped keys.

The repository is public, and TMDB's terms forbid redistributing its data: vote counts, scores, overviews,
taglines and image paths must never be committed. The store has the same check in `build_store.py`
(`PROVENANCE`); this one covers the JSON a person can commit by hand under `data/`.

A key is matched at any depth of an object, in every committed `data/**/*.json` and `data/**/*.jsonl`
(`git ls-files`, so an ignored working file never trips it).

    python3 guards/third_party_keys.py          # exit 0, or exit 1 and one line per file and key
"""
import json
import os
import re
import subprocess
import sys

#: The keys TMDB's API answers with, in both of its spellings.
FORBIDDEN = frozenset({
    "voteCount", "vote_count", "voteAverage", "vote_average", "popularity", "overview", "tagline",
    "posterPath", "poster_path", "backdrop_path",
})

#: A JSON object key matching any forbidden name. Skips full JSON parsing when prose values merely mention
#: words like "overview" or "popularity".
_FORBIDDEN_KEY_RE = re.compile(r'"(?:' + "|".join(re.escape(k) for k in sorted(FORBIDDEN)) + r')"\s*:')

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def keys_in(value, found):
    """Add every forbidden object key anywhere in `value` to `found`."""
    if isinstance(value, dict):
        for key, inner in value.items():
            if key in FORBIDDEN:
                found.add(key)
            keys_in(inner, found)
    elif isinstance(value, list):
        for inner in value:
            keys_in(inner, found)


def forbidden_keys(path):
    """The forbidden keys one `.json` or `.jsonl` file carries, sorted."""
    with open(path, encoding="utf-8") as handle:
        text = handle.read()
    # A file containing none of them as a JSON key cannot hold one, so most files are never parsed.
    if not _FORBIDDEN_KEY_RE.search(text):
        return []
    found = set()
    if path.endswith(".jsonl"):
        for number, line in enumerate(text.splitlines(), 1):
            if not line.strip():
                continue
            try:
                keys_in(json.loads(line), found)
            except ValueError as error:
                raise ValueError(f"{path}:{number}: not JSON ({error})") from error
    else:
        keys_in(json.loads(text), found)
    return sorted(found)


def committed_data_files(repo=REPO):
    """Every committed `data/**/*.json` and `data/**/*.jsonl`, as paths under `repo`."""
    listed = subprocess.run(["git", "-C", repo, "ls-files", "-z", "--", "data"],
                            capture_output=True, text=True, check=True).stdout
    return sorted(os.path.join(repo, name) for name in listed.split("\0")
                  if name.endswith((".json", ".jsonl")))


def violations(paths):
    """`[(path, [keys])]` for every file in `paths` that carries a forbidden key."""
    return [(path, keys) for path in paths if (keys := forbidden_keys(path))]


def main():
    bad = violations(committed_data_files())
    for path, keys in bad:
        print(f"{os.path.relpath(path, REPO)}: carries TMDB-shaped keys {keys}", file=sys.stderr)
    if bad:
        print("committed data must not carry TMDB content (LICENSES.md, the TMDB section); "
              "remove the keys or source the value from Wikidata or Wikipedia", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
