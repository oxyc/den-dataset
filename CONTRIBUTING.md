# Contributing to den-dataset

den-dataset builds Den's discovery dataset: facts from Wikidata, plots from Wikipedia, labels and facets from model
passes, and vectors from the embedding service, assembled into the one store [den-atlas](https://github.com/oxyc/den-atlas)
serves. [AGENTS.md](AGENTS.md) is the map of the code (which stage writes what, where each rule lives);
[docs/OPERATE.md](docs/OPERATE.md) is publishing and recovery. Start there.

## Build and test

The pipeline is Python 3 and shell. CI (`.github/workflows/ci.yml`) needs nothing installed beyond `python3`,
`bash`, `dash` and shellcheck, and a checkout of [den-spec](https://github.com/oxyc/den-spec) for the store tests:

```sh
git clone https://github.com/oxyc/den-spec ../den-spec
```

The end-to-end run over the fixture corpus, offline:

```sh
python3 -m unittest den_run_test.py den_daily_test.py
```

The publisher, three ways:

```sh
DEN_PUBLISH_VIA=script bash pipeline/publish-dataset.test.sh
DEN_PUBLISH_VIA=stage bash pipeline/publish-dataset.test.sh
DEN_PUBLISH_VIA=check bash pipeline/publish-dataset.test.sh
bash pipeline/verify-dataset-manifest.test.sh
```

The `scripts` job parses every shell script under `dash` or `bash`, runs shellcheck at `warning` severity, and runs
the unit suites in named groups, for example:

```sh
python3 -m unittest pipeline/contract_test.py pipeline/store_test.py guards/reachable_test.py den_test.py
DEN_SPEC_DIR=../den-spec python3 -m unittest pipeline/build_store_test.py pipeline/embed_canary_test.py
```

Tests sit beside the code (`pipeline/store.py`, `pipeline/store_test.py`). Run the suites next to what you changed;
the full lists are the `python3 -m unittest` lines in `ci.yml`.

Running the pipeline itself (`./den run`, `./den stage <name>`) needs the embedding service and, for the paid
passes, provider keys; `den.env.example` lists them. `./den run` skips the paid passes without `--spend` and stops
before publishing without `--publish`.

## Conventions

- **Existence means reachability.** A module, tool or script that nothing runs fails CI (`guards/reachable.py`).
  Declare an operator tool in `guards/operator-tools.json`.
- **No third-party data in `data/`.** `guards/third_party_keys_test.py` refuses committed TMDB-shaped fields: the
  repository is public and TMDB's terms forbid redistributing them. Source text keeps its own licence
  ([LICENSES.md](LICENSES.md)).
- **One embedding space.** Never regenerate `data/embed-canary.json` to make a new embedder pass; see
  [docs/OPERATE.md](docs/OPERATE.md) "The alignment rule".
- **The store format comes from den-spec.** A change to it starts there, as a new version file, never an edit to a
  released one; `vectors/store-*.json` there is built by this repository's writer.
- **About 400 lines per file at most.** Split a module before it grows past that.

## Pull requests

- One change per pull request, with a test beside the code that fails without it.
- A change to a paid model step says what it costs; update [docs/MODEL-COSTS.md](docs/MODEL-COSTS.md).
- For anything large (a new stage, a new store section), open an issue first.
- Comments say what the code does and why, not the history of the change.
- Security problems go through [SECURITY.md](SECURITY.md), not an issue.
