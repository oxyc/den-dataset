# Security policy

## Reporting a vulnerability

Report it privately through GitHub's security advisories: on this repository, open **Security › Report a
vulnerability** (<https://github.com/oxyc/den-dataset/security/advisories/new>). Please do not open a public issue,
pull request or discussion for it.

Say what an attacker gains and how to reproduce it. Den is maintained by one person, so allow a few days for a
first reply.

## Scope

den-dataset builds the dataset [den-atlas](https://github.com/oxyc/den-atlas) serves and publishes it as a signed
GitHub release from the `daily.yml` workflow. What matters is that only that workflow can publish, and that its
credentials stay inside it:

- **Publish integrity**: getting a consumer (`pipeline/verify-dataset-manifest.sh`, atlas's
  `scripts/fetch-dataset.sh`) to accept a manifest or store that `daily.yml` on `main` did not sign, or a store
  whose hash does not match its manifest.
- **Workflow credentials**: a pull request, issue, input file or upstream answer (Wikipedia, Wikidata, a model
  provider) that can run code in a workflow holding the provider keys or the signing identity, or that makes a key
  reach a log, an artifact or a release.
- **Committed secrets**: a key, token or personal data in the repository or its history.

## Out of scope

- The accuracy of a label, plot facet or fact; open a normal issue.
- Licensing questions about the published data; open a normal issue (see [LICENSES.md](LICENSES.md)).
- Weaknesses in a consumer's own handling of a correctly signed dataset; report those to that repository.
