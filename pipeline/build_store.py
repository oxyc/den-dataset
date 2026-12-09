#!/usr/bin/env python3
"""Build `den-<version>.store` — the single artifact den-atlas loads.

  pipeline/build_store.py --corpus out-repass/corpus-<ver>.jsonl.gz \
      --entities out-repass/corpus-<ver>-entities.json.gz \
      --facets out-repass/facets.bin \
      --vectors out-repass/vectors-bge-m3.bin --vector-labels out-repass/labels-t02.json \
      --premise-vectors out-repass/vectors-premise.bin --premise-labels out-repass/labels-premise.json \
      --premise-tags data/premise-tags-v2.json \
      [--jev-more-like out-issue132/full/jev-more-like.json] \
      [--fan-picks out-issue121/fan-picks.json] \
      --dataset-version <ver> --out out-repass/den-<ver>.store

The layout is den-spec `wire/store-v3.md`. That document is the contract; this is one of its two
implementations, and `den-atlas/src/store.rs` is the other. Change one and you change all three.

This file is the command line and the publication policy. The FORMAT is the `store/` package, one
module per section group in `wire/store-v3.md`, so the document's own headings say which file to open;
`store/build.py` is the order they run in.

## The rule the store exists to enforce

Every section is sourced BY KEY from its own artifact and its count asserted against that artifact. The
recurring failure in this pipeline is a join that misses and returns something anyway: eleven titles absent
from a derived blob for a day; 89 facts-only titles dropped by iterating the pass instead of joining;
`labels` null on all 47,529 rows because a lookup fell through to the wrapper dict. Each was silent, and
each passed the guards in force at the time. A count that does not match its source is fatal here.

`--stamp-meta` also records WHAT IT READ — every input's path, sha256, size and mtime, as `storeInputs`
in the manifest. See `store/inputs.py`: the inputs stopped being published artifacts, so they stopped
being covered by the ownership guard, and this record is what `check_producers.py` holds them to.

## What it publishes, which is not everything it reads

Plot facets pass the FACETS-V2 publication gates before they reach a section — see `store/facets.py`.
The corpus collects every answer with its full distribution; this file decides which of them the one
published artifact asserts, and which uncertain answers ship beside them as the tentative tier.
`--stamp-meta` records what each gate withheld and how many went tentative, as `facetGates`.
"""
import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from store import build  # noqa: E402
from store.cards import display_title, release_year  # noqa: E402  — re-exported; see below
from store.facets import FACET_AXES, publishable, row_applicability, tentative  # noqa: E402
from store.facts import title_imdb_id  # noqa: E402
from store.inputs import (INPUT_ARGS, build_inputs, input_digest,  # noqa: E402
                          labels_by_key)

# `display_title`, `release_year`, `title_imdb_id`, `publishable`, `tentative`, `row_applicability`,
# `FACET_AXES`, `INPUT_ARGS`, `input_digest` and `labels_by_key` are imported so that this file's module
# namespace is the whole surface the pipeline addresses the writer through: `pipeline/check_producers.py`
# and `pipeline/migrate_vector_blob.py` load it by path, and `build_store_test.py` exercises the helpers
# against it. Each one's implementation is in the `store/` module named for its section group.

# ---- where every section's bytes come from ---------------------------------------------------------
#
# The store is a PUBLIC release asset on a public repo, so publishing it is redistribution — see
# LICENSES.md (the TMDB section). The count asserts in the writer hold each section against its source
# artifact; until this table nothing held the SET of sections against anything, so a column carrying
# vendor content could be added and would ship. "Someone will notice the new column" is the guard that
# failed.
#
# The table and the two guards that read it live HERE rather than in `store/`, because they refuse on
# names resolved through this module: `build_store_test.py` reaches a guard by loading this file and
# replacing `PROVENANCE` or `VENDOR_ALLOWED` on it, which is the only way to make a guard that fires on
# the writer's own constants fail on demand. Behind an import they would still run and could no longer
# be shown to.

#: The sources a section may declare.
#:
#:   wikidata   — a fact scraped from Wikidata (CC0)
#:   wikipedia  — derived from the English Wikipedia article text (CC BY-SA; see LICENSES.md)
#:   llm        — a model's answer over that text
#:   ours       — this pipeline's own bookkeeping: offsets, indices, counts, controlled vocabularies
#:   identifier — an id rather than content: the TMDB key, the IMDb id, a TMDB person id
#:   public_authority — redistributable factual classifications issued by a public authority
#:   tmdb       — TMDB CONTENT, which TMDB's terms do not let a public release redistribute
#:   imdb       — IMDb's dataset CONTENT: vote counts, ratings. Nothing here reads them, and IMDb's
#:                licence rules out a public database, so they may never ship. Not the `imdb` SECTION,
#:                which is the id (Wikidata's P345) — an `identifier`.
SOURCES = {"wikidata", "wikipedia", "llm", "ours", "identifier", "public_authority", "tmdb", "imdb"}

#: Every section, and its source. Asserted at assembly against the sections actually written; a new
#: section with no entry here is fatal, and so is a stale required entry. Optional section groups may be
#: wholly absent for backwards-compatible builds, but may never be partially written. Listed in writer
#: order.
PROVENANCE = {
    "keys": "identifier",
    # The dictionary is a container, not a source: each string's provenance is the section that
    # references it. `prose_in_the_dictionary` is what bounds what can arrive here.
    "strings": "ours",
    "str_off": "ours",
    "card_title": "wikidata",
    "card_year": "wikidata",
    "primary_genre": "llm",
    "subgenre_v": "llm", "subgenre_c": "llm", "subgenre_o": "llm",
    "mood_v": "llm", "mood_c": "llm", "mood_o": "llm",
    "animated": "llm",
    "facet_v": "llm", "facet_c": "llm",
    "facet_tv": "llm", "facet_tp": "llm",
    "score_intensity": "llm", "score_humour": "llm",
    "score_weight": "llm", "score_complexity": "llm",
    "world": "llm",
    "noul_k_v": "llm", "noul_k_o": "llm",
    "noul_v_v": "llm", "noul_v_o": "llm",
    # The Noul/critique/technique/depicts/audience VOCABULARIES are our question taxonomy; the scores
    # against them are the model's.
    "noul_names": "ours",
    "critique": "llm", "critique_names": "ours",
    "technique": "llm", "technique_names": "ours",
    "depicts": "llm", "depicts_names": "ours",
    "structural": "llm", "structural_names": "ours", "structural_has": "ours",
    "audience": "llm", "audience_names": "ours",
    "makers_v": "wikidata", "makers_o": "wikidata",
    "directors_v": "wikidata", "directors_o": "wikidata",
    "creators_v": "wikidata", "creators_o": "wikidata",
    "writers_v": "wikidata", "writers_o": "wikidata",
    "cast_v": "wikidata", "cast_o": "wikidata",
    "broadcasters_v": "wikidata", "broadcasters_o": "wikidata",
    "composers_v": "wikidata", "composers_o": "wikidata",
    "dops_v": "wikidata", "dops_o": "wikidata",
    "distributors_v": "wikidata", "distributors_o": "wikidata",
    "companies_v": "wikidata", "companies_o": "wikidata",
    "locations_v": "wikidata", "locations_o": "wikidata",
    "subjects_v": "wikidata", "subjects_o": "wikidata",
    "instance_of_v": "wikidata", "instance_of_o": "wikidata",
    "based_on_v": "wikidata", "based_on_o": "wikidata",
    "based_kind_v": "wikidata", "based_kind_o": "wikidata",
    # P50 of each P144 target: who wrote the work a title is adapted from (oxyc/den-dataset#114).
    "src_authors_v": "wikidata", "src_authors_o": "wikidata",
    # Wikidata genre Q-ids mapped into TMDB's genre ID SPACE. The values are CC0; the vocabulary the ids
    # index is TMDB's, which is a numbering, not content.
    "genres_v": "wikidata", "genres_o": "wikidata",
    "countries_v": "wikidata", "countries_o": "wikidata",
    "languages_v": "wikidata", "languages_o": "wikidata",
    "alias_titles_v": "wikidata", "alias_titles_o": "wikidata",
    "imdb": "identifier",
    "released": "wikidata", "released_prec": "wikidata",
    "ended": "wikidata", "ended_prec": "wikidata",
    "episodes": "wikidata", "seasons": "wikidata",
    # A scrape-time claim about whether a vector was expected — this pipeline's bookkeeping, not a fact
    # about the work.
    "facts_has_vec": "ours",
    "applic_v": "llm", "applic_c": "llm",
    "runtime": "wikidata",
    "franchise_v": "wikidata", "franchise_o": "wikidata",
    "orig_lang": "wikidata",
    # Highest verified numeric age from redistributable official classification records. Unknown is 255.
    "minimum_age": "public_authority",
    "mat_o": "public_authority",
    "mat_auth": "public_authority",
    "mat_authid": "public_authority",
    "mat_raw": "public_authority",
    "mat_assess": "public_authority",
    "mat_format": "public_authority",
    "mat_age": "public_authority",
    "mat_runtime": "public_authority",
    "ent_qid": "wikidata", "ent_name": "wikidata",
    "ent_tmdb": "identifier",
    "ent_credits": "ours",
    "ent_alias_v": "wikidata", "ent_alias_o": "wikidata",
    # IMDb's person id as Wikidata states it (P345): an id, not IMDb's dataset content.
    "ent_imdb": "identifier",
    # A person's P21, P569, P570, P27 and P106, as Wikidata states them.
    "ent_gender_v": "wikidata", "ent_gender_o": "wikidata",
    "ent_citizen_v": "wikidata", "ent_citizen_o": "wikidata",
    "ent_occupation_v": "wikidata", "ent_occupation_o": "wikidata",
    "ent_born": "wikidata", "ent_born_prec": "wikidata",
    "ent_died": "wikidata", "ent_died_prec": "wikidata",
    # A person's P19, its place's P17, and a country's P297 (oxyc/den-dataset#114).
    "ent_bplace_v": "wikidata", "ent_bplace_o": "wikidata",
    "ent_bcountry_v": "wikidata", "ent_bcountry_o": "wikidata",
    "ent_iso": "wikidata",
    "maker_ent": "wikidata",
    "maker_rows_v": "ours", "maker_rows_o": "ours",
    # `data/iconic-studios.json`: which studios, their names and their items are a judgement kept by hand.
    "studio_qid": "ours", "studio_name": "ours",
    "studio_ent_v": "ours", "studio_ent_o": "ours",
    # P166/P1411, each award filed under its ceremony by Wikidata's own P361/P31/P1027.
    "ceremony_qid": "wikidata", "ceremony_name": "wikidata",
    "award_v": "wikidata", "award_w": "wikidata", "award_o": "wikidata",
    # The franchise stage's own grouping judgement over Wikidata evidence. IDs/order are bookkeeping;
    # names and source labels are emitted by that same stage, never fetched from a vendor.
    "fr_primary": "ours", "fr_id": "ours", "fr_name": "ours", "fr_conf": "ours",
    "fr_source": "ours", "fr_umb_id": "ours", "fr_umb_name": "ours",
    "fr_era_id": "ours", "fr_era_name": "ours", "fr_era_order": "ours", "fr_era_o": "ours",
    "fr_mem_row": "ours", "fr_mem_era": "ours", "fr_mem_order": "ours", "fr_mem_o": "ours",
    # The premise tags a model wrote from the article's plot (`data/premise-tags-v2.json`), and their spans.
    "premise_tag_v": "llm", "premise_tag_o": "ours",
    # Other versions of a title's story, grouped by the P144/P4969 source work (oxyc/den-atlas#112).
    "versions_v": "wikidata", "versions_o": "wikidata", "versions_k": "wikidata",
    # Jev's overall More Like This Noul per weighed candidate (#132), over Wikipedia leads and plot sections.
    # The candidate rows are the model's selection as much as atlas's, so the whole group is the model's.
    "jev_like_v": "llm", "jev_like_o": "llm", "jev_like_p": "llm",
    # The titles a model named that a fan of each title would also love (oxyc/den-atlas#121), matched to rows by
    # the store's own Wikidata names, and which titles were asked.
    "fan_picks_v": "llm", "fan_picks_o": "llm", "fan_picks_a": "ours",
    # The name, original title and year of every film and series Wikidata gives a TMDB id that the store has
    # no row for (`pipeline/names.py`), keyed by that TMDB id.
    "wd_name_key": "identifier",
    "wd_name_title": "wikidata", "wd_name_orig": "wikidata", "wd_name_year": "wikidata",
    # Embeddings of the article's plot text, and of the premise tags a model wrote from it.
    "vec_plot": "wikipedia",
    "vec_premise": "llm",
    "vec_premise_has": "ours", "vec_plot_has": "ours",
}

CURATED_FRANCHISE_SECTIONS = frozenset({
    "fr_primary", "fr_id", "fr_name", "fr_conf", "fr_source", "fr_umb_id", "fr_umb_name",
    "fr_era_id", "fr_era_name", "fr_era_order", "fr_era_o", "fr_mem_row", "fr_mem_era",
    "fr_mem_order", "fr_mem_o",
})
PREMISE_TAG_SECTIONS = frozenset({"premise_tag_v", "premise_tag_o"})
JEV_MORE_LIKE_SECTIONS = frozenset({"jev_like_v", "jev_like_o", "jev_like_p"})
FAN_PICK_SECTIONS = frozenset({"fan_picks_v", "fan_picks_o", "fan_picks_a"})
WIKIDATA_NAME_SECTIONS = frozenset({"wd_name_key", "wd_name_title", "wd_name_orig", "wd_name_year"})
OPTIONAL_PROVENANCE_GROUPS = (CURATED_FRANCHISE_SECTIONS, PREMISE_TAG_SECTIONS, JEV_MORE_LIKE_SECTIONS,
                              FAN_PICK_SECTIONS, WIKIDATA_NAME_SECTIONS)

#: The sources that are a vendor's CONTENT. `identifier` is deliberately not one: an id is a join key,
#: which is the one thing both catalogue licences leave us.
VENDOR_SOURCES = {"tmdb", "imdb"}

#: The vendor-sourced sections the store may still carry. `card_title` and `card_year` have moved to
#: Wikidata and `votes` is gone, so this is EMPTY: the store carries identifiers and free facts, nothing
#: a vendor licenses. It stays as a set rather than being deleted, because the check it feeds is what
#: refuses the next column that tries.
#:
#: Removing a column is two edits — its PROVENANCE entry and its entry here — because an allowlist entry
#: for a section that is no longer written is fatal too.
VENDOR_ALLOWED = set()

#: The longest string the dictionary may hold, in bytes. Measured on the shipped store: 445,817 strings,
#: longest 217 (a performer's full name), only 34 over 120 — a Peter Greenaway title at 190 is the next.
#: 260 leaves 43 bytes of headroom and fails closed against a prose column: enriched overviews run to a
#: median of 3,321 characters, so one could not reach the dictionary without tripping this.
#:
#: Its honest limit, and the reason this is a BACKSTOP rather than the guard: a ~40-character tagline
#: would pass it unnoticed. `check_provenance` is the guard; this catches the case where prose arrives
#: through a section that already exists.
MAX_STRING_BYTES = 260


#: The licence each source's sections are released under (SPDX ids; LICENSES.md has the reasoning). Wikipedia
#: text and everything a model derived from it are CC BY-SA 4.0, which is why the store as a whole is.
#: `public_authority` has no single id: each classification record keeps its own licence, named in
#: `maturity-sources.json`.
LICENCE_BY_SOURCE = {
    "wikidata": "CC0-1.0",
    "identifier": "CC0-1.0",
    "ours": "MIT",
    "wikipedia": "CC-BY-SA-4.0",
    "llm": "CC-BY-SA-4.0",
    "public_authority": "per-source (CC-BY-4.0 or SODL-1.0)",
}

#: The licence of the published store as a whole.
STORE_LICENCE = "CC-BY-SA-4.0"

#: The statement CC BY-SA 4.0 asks for wherever the derived sections are shown. den-atlas credits the same
#: sentence in its manifest's `denAttribution`.
LICENCE_ATTRIBUTION = (
    "Discovery data (subgenres, moods, and “more like this”) is derived from Wikipedia article text by "
    "Wikipedia contributors (https://en.wikipedia.org), used under CC BY-SA 4.0 "
    "(https://creativecommons.org/licenses/by-sa/4.0/) and modified: the plot and premise vectors, premise "
    "tags and concepts, and genre, mood and facet labels were computed from that text by language models. "
    "Facts from Wikidata are CC0."
)


def licence_record(names):
    """The manifest's `licence` object for a store holding the sections `names`.

    Derived from `PROVENANCE`, so a section's licence cannot drift from the source it declares. Keys carry no
    `Sha256` suffix: the manifest signature covers every top-level one.
    """
    return {
        "store": STORE_LICENCE,
        "code": "MIT",
        "sections": {name: LICENCE_BY_SOURCE[PROVENANCE[name]] for name in names},
        "attribution": LICENCE_ATTRIBUTION,
    }


def check_provenance(names):
    """Refuse a store whose sections are not exactly the ones `PROVENANCE` declares.

    Three ways to fail, all fatal:

    * a section nothing declares — the case this exists for. A new column reaches a public release asset
      by being added to the writer and nothing else, so the only way to stop one carrying licensed
      content is to make an undeclared section impossible to build.
    * a declared section that is no longer written — a stale entry, which would let a later removal look
      like it had been reviewed when the table describes a store that does not exist.
    * a vendor-sourced section outside `VENDOR_ALLOWED`, in either direction.

    `names` is `sec.order`, so what is checked is what is about to be written rather than what this
    file appears to write.
    """
    written, declared = set(names), expected_provenance(names)
    if written != declared:
        undeclared, stale = sorted(written - declared), sorted(declared - written)
        sys.exit(f"provenance: {len(undeclared)} section(s) declare no source ({undeclared}) and "
                 f"{len(stale)} declared section(s) are not written ({stale}). Every section says in "
                 f"PROVENANCE where its bytes come from; the table is compared as a SET, so neither "
                 f"adding a column nor removing one can skip it.")
    unknown = sorted(set(PROVENANCE.values()) - SOURCES)
    if unknown:
        sys.exit(f"provenance: {unknown} is not one of {sorted(SOURCES)}")
    vendor = {name for name, source in PROVENANCE.items() if source in VENDOR_SOURCES}
    if vendor - VENDOR_ALLOWED:
        sys.exit(f"provenance: {sorted(vendor - VENDOR_ALLOWED)} carries vendor content and is not in "
                 f"VENDOR_ALLOWED. The store is a public release asset, so shipping it redistributes "
                 f"that content — see LICENSES.md. Source it from Wikidata or "
                 f"Wikipedia, or add it to the allowlist and say in the change why it is there.")
    if VENDOR_ALLOWED - vendor:
        sys.exit(f"provenance: VENDOR_ALLOWED still permits {sorted(VENDOR_ALLOWED - vendor)}, which no "
                 f"section declares as vendor-sourced. Drop it from the allowlist — a permission for a "
                 f"column that no longer exists makes the remaining list read as longer than it is.")


def expected_provenance(names):
    """The declared section set for this store, allowing an optional group only when wholly absent."""
    written = set(names)
    declared = set(PROVENANCE)
    for group in OPTIONAL_PROVENANCE_GROUPS:
        if not written.intersection(group):
            declared.difference_update(group)
    return declared


def prose_in_the_dictionary(ordered):
    """The complaint when the string dictionary holds something too long to be a name, else `None`.

    Prose can only enter the store through `strings`: every other section is a number, an id, or an
    offset into this one. A bound on the longest entry is therefore a bound on the whole artifact, and
    it is the check that would still fire if a column carrying overviews were declared in `PROVENANCE`
    under an honest-looking source.
    """
    longest = max(ordered, key=lambda s: len(s.encode("utf-8")), default="")
    size = len(longest.encode("utf-8"))
    if size > MAX_STRING_BYTES:
        return (f"strings: the longest entry is {size} bytes, over the {MAX_STRING_BYTES}-byte bound — "
                f"{longest[:80]!r}…. This dictionary holds names, titles and controlled vocabulary; "
                f"something that long is prose, and the store may not publish it. If a real name is "
                f"genuinely this long, raise MAX_STRING_BYTES and say which one.")
    return None


def build_parser():
    """The argument list, so a test can hold it against `INPUT_ARGS` — an input the parser accepts and
    the record does not know about is an input nothing checks."""
    ap = argparse.ArgumentParser()
    ap.add_argument("--corpus", required=True)
    ap.add_argument("--entities", required=True)
    ap.add_argument("--facts", required=True,
                    help="facts-<ver>.json — for genreMap, and to assert the row count")
    ap.add_argument("--vectors", required=True, help="vectors-bge-m3.bin (DENVEC02: it names its own rows)")
    ap.add_argument("--vector-labels", required=True,
                    help="labels-t02.json — the PLOT vectors' key set, which finalize writes with each "
                         "title's genres & moods from genres-moods.json. No longer the vectors' row "
                         "order: the blob carries its own keys, and this is what that key column is "
                         "checked against. Also what the label sections are counted against: the corpus "
                         "`labels` field, joined from genres-moods.json, must cover exactly these titles.")
    ap.add_argument("--premise-vectors", help="vectors-premise.bin (DENVEC02)")
    ap.add_argument("--premise-labels", required=True,
                    help="labels-premise.json — the PREMISE vectors' key set, checked the same way. Its "
                         "genres & moods are a copy of the plot labels and are not read.")
    ap.add_argument("--franchises", help="franchises.json schema 2; absent writes no curated sections")
    ap.add_argument("--premise-tags",
                    help="data/premise-tags-v2.json — each title's premise tags; absent writes no "
                         "premise_tag sections. Every key must be a corpus title.")
    ap.add_argument("--jev-more-like",
                    help="jev-more-like.json from tools/rulers/more_like_cascade_full.py export — Jev's "
                         "More Like This scores (#132); absent writes no jev_like sections.")
    ap.add_argument("--fan-picks",
                    help="fan-picks.json from tools/fan_picks.py export — each asked title's fan picks "
                         "(oxyc/den-atlas#121); absent writes no fan_picks sections.")
    ap.add_argument("--names",
                    help="names.json from pipeline/names.py — Wikidata's name and year for every film and "
                         "series with a TMDB id; the store keeps those it has no row for. Absent writes no "
                         "wd_name sections.")
    ap.add_argument("--dataset-version", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--stamp-meta",
                    help="dataset.meta.json to declare the store in (storeFile/Sha256/Bytes). Without "
                         "this the store is written and nothing names it, so publish-dataset.sh "
                         "announces it as an unowned blob and den-atlas never loads it.")
    return ap


def main():
    args = build_parser().parse_args()

    # BEFORE the build reads them, so the record describes the bytes this run was handed. Only when the
    # record has somewhere to go: without `--stamp-meta` nothing would carry it, and hashing 400 MB of
    # inputs to throw the answer away would slow every fixture build for nothing.
    inputs = build_inputs(args) if args.stamp_meta else None

    build.run(args, inputs, prose_in_the_dictionary, check_provenance, licence_record)


if __name__ == "__main__":
    main()
