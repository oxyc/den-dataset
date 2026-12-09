# Licensing, per asset

The short version:

- **All code, pipeline and tools: MIT** (see `LICENSE`).
- **Wikidata facts: CC0 at source**, released here under the same terms as the rest of our own work.
- **Anything derived from Wikipedia article text: CC BY-SA 4.0**, attributed to Wikipedia contributors and
  marked as modified. That is the plot vectors, the premise vectors, the premise tags and concepts, and the
  genre, mood and facet labels a model produced from plot text.
- **The published store as a whole: CC BY-SA 4.0**, because it contains those sections. Each section's own
  licence is in the manifest (`dataset.meta.json`, key `licence`) and listed below.

A single repository licence would misstate all of this, so each asset says its own.

## Attribution

Wherever the derived sections are shown or redistributed, carry this statement (it is also the manifest's
`licence.attribution`, the text of the `data-latest` release notes, and what den-atlas credits in its manifest):

> Discovery data (subgenres, moods, and “more like this”) is derived from Wikipedia article text by Wikipedia
> contributors (https://en.wikipedia.org), used under CC BY-SA 4.0 (https://creativecommons.org/licenses/by-sa/4.0/)
> and modified: the plot and premise vectors, premise tags and concepts, and genre, mood and facet labels were
> computed from that text by language models. Facts from Wikidata are CC0.

ShareAlike means a work derived from the store carries CC BY-SA 4.0 too. Every row's source revision of the
article is named in the corpus (`article`, `resolvedArticle`, `revId`), so the citation for any row is
`https://en.wikipedia.org/w/index.php?oldid=<revId>`.

## What is in the repository

| asset | licence | why |
|---|---|---|
| everything in `pipeline/`, `lib/`, `store/`, `guards/`, `tools/`, the scripts and the docs | MIT | ours |
| `data/genres-moods-vocabulary.json`, `data/genres-moods-definitions.json`, `data/genres-moods-rule.json`, `data/classify-vocab.json` | MIT | a controlled vocabulary, its definitions and fitted thresholds, which we wrote |
| `data/prompts/*.md`, `data/*.SPEC.md` | MIT | the prompts we wrote |
| `data/genres-moods-curated.json` | **CC BY-SA 4.0** | genre, mood and subgenre labels that models produced from plot text |
| `data/premise-tags-v1.json`, `data/premise-tags-v2.json`, `data/premise-concepts-v1.json` | **CC BY-SA 4.0** | premise tags that a model generated per title from Wikipedia plot summaries, and the concept map over them |
| `data/eval/triplets-*.json` | **CC BY-SA 4.0** | the judged triplets carry short model-written reasons describing each title's plot |
| `data/fan-picks-backfill.json` | **CC BY-SA 4.0** | model answers, listed with the store section they fill (`fan_picks_*`, below) |
| `data/plots-sidecar-v1.json` | MIT | hashes and lengths; carries no source text |
| `data/embed-canary.json` | MIT | texts written for the file, and the vectors they embed to |
| `data/alias-decisions.json`, `data/award-ceremony-merges.json`, `data/franchise-display-names.json`, `data/franchise-golden.json`, `data/iconic-studios.json`, `data/wikidata-item-decisions.json`, `data/maturity-authority-decisions.json`, `data/implementation-lineage.json`, `data/models.json`, `data/embed-cpu-blocklist.txt` | MIT | our own judgements and bookkeeping, naming Wikidata items by id |
| `data/fan-picks-reask.json` | MIT | keys, ask dates and release dates |
| `data/eval/golden-large.json`, `data/eval/quality-floors.json` | MIT | hand labels and recorded scores |
| `data/eval/reco-cases.json` | **MovieLens terms** | see below |
| release `data-latest`: `den-<version>.store` | **CC BY-SA 4.0** | the store as a whole; per-section licences below |
| release `data-latest`: `dataset.meta.json`, `embed-canary.json` | MIT | descriptors; the manifest's `licence` object is the machine-readable form of this file |
| release `corpus-<ver>` | **CC BY-SA 4.0** | the corpus carries the labels and the article revision ids the store is built from |
| release `maturity-audit-<ver>.tar.gz`: Brazil ClassInd snapshot | **Creative Commons Attribution (`cc-by`, version unspecified by MJSP)** | official ClassInd open-data export; source and retrieval date are in `maturity-sources.json` |
| release `maturity-audit-<ver>.tar.gz`: Singapore IMDA snapshot | **Singapore Open Data Licence 1.0** | the licence expressly permits copying and distribution; source and retrieval date are in `maturity-sources.json` |

The ClassInd dataset is provided by Brazil's Ministry of Justice and Public Security at
https://dados.mj.gov.br/dataset/classind-sistema-gerencial-da-classificacao-indicativa under the portal's
`cc-by` licence designation. The IMDA Film Classification Database is provided by Singapore's
Info-communications Media Development Authority at
https://data.gov.sg/datasets/d_ee0231c767e05c37f61e01923df2e461/view under the Singapore Open Data
Licence 1.0: https://data.gov.sg/open-data-licence. Each audit archive's source manifest records its exact
access date, source URL, licence URL and byte hash.

### The MovieLens ruler

`data/eval/reco-cases.json` is a transformation of MovieLens ml-32m (GroupLens, University of Minnesota). It is
research data, non-commercial, redistributable only under the same terms, so it is **not** MIT and **never in a
release**. It stays in the repository only with its terms: `data/eval/LICENSE-movielens.md`, which also gives
the citation (Harper & Konstan 2015, https://doi.org/10.1145/2827872). `pipeline/build_store_test.py` fails if the
store writer or the publisher ever names the file.

## The store, section by section

`PROVENANCE` in `pipeline/build_store.py` names the source of every section, and a build whose sections are
not exactly the declared set refuses to write. The manifest's `licence.sections` maps each section to a
licence from that same table (`LICENCE_BY_SOURCE`), so the two cannot drift.

| source | licence | sections |
|---|---|---|
| `wikipedia` | CC BY-SA 4.0 | `vec_plot` — embeddings of the article's plot text |
| `llm` | CC BY-SA 4.0 | `vec_premise`, `premise_tag_v` — the premise vectors and tags; `primary_genre`, `subgenre_*`, `mood_*`, `animated`, `facet_*`, `score_*`, `world`, `noul_k_*`, `noul_v_*`, `critique`, `technique`, `depicts`, `structural`, `audience`, `applic_*` — the genre, mood and facet labels; `jev_like_*`, `fan_picks_v`, `fan_picks_o` — the model's more-like-this and fan-pick selections |
| `wikidata` | CC0 1.0 | titles, years, people, crews, companies, places, genres, countries, languages, aliases, release and end dates, runtimes, franchises, awards, other versions, and the `wd_name_*` names — everything read from Wikidata (83 sections) |
| `identifier` | CC0 1.0 | `keys`, `imdb`, `ent_tmdb`, `ent_imdb`, `wd_name_key` — ids rather than content |
| `ours` | MIT | `strings`, `str_off`, the `*_names` vocabularies, `fr_*` franchise grouping, `studio_*`, `maker_rows_*`, `ent_credits`, `premise_tag_o`, `fan_picks_a`, `vec_*_has`, `facts_has_vec` — offsets, indices and our own groupings |
| `public_authority` | CC BY 4.0 or Singapore Open Data Licence 1.0, per record | `minimum_age` and `mat_*` — official age classifications, each record keeping its authority's licence |

The sections of the last two rows are MIT or CC0 when taken alone and travel under CC BY-SA 4.0 as part of the
store, which is the licence of the whole.

## Premise tags: a position, stated

`data/premise-tags-v1.json` and `-v2.json` are short structural descriptors, four to twelve hyphenated phrases
per title, generated per title from Wikipedia plot summaries, which are CC BY-SA 4.0. Whether an abstractive
description of a text is a derivative work of it is not settled by anything we can point at. The spec that
produced them forbade proper nouns and genre words, so a tag names a structure rather than reproducing
expression, but they could not exist without the source and are produced per title. We therefore license them,
the concepts built on them, and the vectors of both, as CC BY-SA 4.0 with attribution, which is correct under
either reading.

## The Wikipedia text

The article dump is verbatim Wikipedia prose, CC BY-SA 4.0. That is why the prose is not in git: a repository
whose licence is MIT cannot offer Wikipedia text. It is not published today: the one release that carried it
was deleted (below), and a republication has to drop the TMDB fields first and go out under CC BY-SA 4.0.

## TMDB

The store is a **public** release asset on a public repo, so "redistribute" is literal here. **It carries
no TMDB-sourced column.** The only TMDB thing in it is the key's `tmdbId`, an identifier, which stays. TMDB is
asked for one thing by this pipeline, the `/discover` listing that enumerates which titles exist (`lib/tmdb.py`;
the optional `--tmdb` alias sort in `check_alias_collisions.py` is the only other caller). Its pages are cached
on the operator's disk and nothing is published from them, so no TMDB title, overview, tagline, rating or
image path is in a column, a batch or a model prompt.

Four columns used to be there. They were removed because the store is a public release asset and TMDB's
terms forbid redistributing their data. The live `data-latest` store is that rebuild: its manifest records a
`storeRebuild` reason saying that `card_poster` and `votes` were removed and `card_title`/`card_year` now come
from Wikidata:

| column | was | now |
|---|---|---|
| `card_title` | TMDB, with a Wikidata label as fallback | Wikidata (`facts.titles`) |
| `card_year` | TMDB | Wikidata (`facts.released`) |
| `votes` | TMDB `vote_count` | gone; a reader that orders by popularity asks TMDB at run time and never stores it |
| `card_poster` | a TMDB poster path | gone; posters are not fetched from TMDB at all |

The optional `wd_name_*` sections name about 284,000 films and series the store has no row for. Each row
gives the title's name, original title and year, keyed by its TMDB id. They come from Wikidata alone,
which is CC0, read in bulk from QLever's index of the Wikidata dump (`pipeline/names.py`). The manifest
records the endpoint, the dump that index holds, and the date it was read, as `wikidataNames.source`.

`build_store.py` is where that is enforced rather than asserted: `VENDOR_ALLOWED`, the TMDB-sourced sections a
build may still emit, is **empty**, and `guards/third_party_keys.py` fails CI on a committed `data/` file that
carries a TMDB-shaped key.

**The store is the only artifact that check covers.** The enrichment asks TMDB nothing, and a batch it
writes holds no TMDB field (`pipeline/enrich.NOT_WRITTEN`, which the end-to-end run asserts). Batches written
before that, `out-repass/` among them, are TMDB detail records by construction. Those are local working files
and must not be published. Two releases that published them by hand, `articles-2026-09-19` and
`raw-2026-09-20`, were deleted on 2026-09-22 for exactly that reason; nothing in code produced or checked
them, so no guard saw them. `genres` are Wikidata Q-ids mapped into TMDB's genre *id space*: the values are
CC0 and the vocabulary is TMDB's numbering. No TMDB prose is redistributed at all. Enrichment prose is sourced
from Wikipedia specifically so that holds, and `pipeline/assert_compliance.py` proves from the batch files on
disk that no TMDB prose reached a model. See `data/README.md`.

A rating *score* is never published, and a durable artifact is the reason: den-atlas draws the same line
at `src/recommend.rs`, which scrubs vote fields out of replay files because they belong in a live request
or a bounded cache, not in something kept.

If you use TMDB through the pipeline's `/discover` step, the notice TMDB asks for applies to your product: "This
product uses the TMDB API but is not endorsed or certified by TMDB."

## IMDb, and popularity

IMDb's [non-commercial datasets](https://developer.imdb.com/non-commercial-datasets/) are licensed for
personal, non-commercial use only and must not be used to build a database, and IMDb's help pages say that
does not extend to public websites. Den publishes this dataset and serves a public site, so **neither this
pipeline nor den-atlas uses any of them**: admission is TMDB's count or Wikidata's Wikipedia count
(`pipeline/floors.py`). What the store ships is the **IMDb id** (99.96% of rows), as a Wikidata fact (P345,
CC0), like every other identifier here. Popularity, where a reader needs it, comes from TMDB at run time under
TMDB's caching terms.
