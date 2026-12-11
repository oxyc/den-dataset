# What an outsider can and cannot rebuild

The code is MIT and the inputs it needs are public or committed, but not every artifact can be made again
from them. This is where the line is, so nobody spends a week finding it.

## You can

- **Read and verify the published store.** `data-latest` carries the store, `dataset.meta.json` and the
  keyless signature proof; `den-atlas`'s `scripts/fetch-dataset.sh` checks it before it trusts a byte.
- **Run every test and the end-to-end run over the fixture corpus, offline** (`CONTRIBUTING.md`).
- **Run the unpaid stages on real data.** `./den run` skips the paid passes without `--spend`. It needs a TMDB
  API key for discovery only (`/discover` lists which titles exist; nothing from TMDB is stored), and the
  public Wikipedia and Wikidata endpoints, which are rate limited. Wikimedia Enterprise credentials are
  optional and only raise the limit (`den.env.example`).
- **Rebuild what is derived by rule:** franchises and other versions from Wikidata, the facts sections, the
  store itself from its inputs (`./den stage store`), and the maturity sections from the official sources in
  `docs/MATURITY-SOURCES.md`.

## You cannot reproduce exactly

- **The genre, mood and facet labels, and the premise tags.** They are model answers over Wikipedia plot text
  (`data/genres-moods-curated.json`, `data/premise-tags-v2.json`, the Jev facet answers). A new run needs paid
  provider keys (`TYPESAFE_API_KEY`, and the providers `data/models.json` names), and the same prompt asked
  twice does not return the same labels. The committed files are the record of what shipped; the pipeline
  carries them forward and asks only about titles they do not cover. A rebuild from nothing is a different
  dataset, not a copy of this one, and costs money (`docs/MODEL-COSTS.md`).
- **The vectors, without the same embedder.** A vector is only comparable with one from the same space, and
  the space is the exact embedding build and CPU instruction set, not a version string. The embed stage
  refuses a service whose answers differ from `data/embed-canary.json` by a single byte. Use the den-embed
  image whose digest `DEN_EMBED_IMAGE` names (built from den-atlas's `embed/` package, published as
  `ghcr.io/oxyc/den-atlas-embed`), at `MAX_TOKENS=1024`, on a host with AVX2 and not AVX-512 (`docs/OPERATE.md`,
  "The alignment rule"). Do not regenerate the canary to make another embedder pass: that publishes a new,
  incompatible space.
- **The plots.** The Wikipedia text is not in git (CC BY-SA 4.0, and this repository is MIT), so a rebuild
  fetches the articles again and reads whatever revision is current, which may differ from the revision the
  published vectors were made from. `data/plots-sidecar-v1.json` holds their hashes, so drift is visible.
- **The recommendation ruler.** `data/eval/reco-cases.json` derives from MovieLens and stays under its own
  terms (`LICENSES.md`).

## What follows

Publishing is a maintainer job: only the `daily.yml` workflow on `main` of this repository signs a release, with
its GitHub identity, which a fork does not have. A fork's own build is its own dataset, not this one.
