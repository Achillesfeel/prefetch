<picture>
  <source media="(prefers-color-scheme: dark)" srcset=".github/assets/banner-dark.svg">
  <source media="(prefers-color-scheme: light)" srcset=".github/assets/banner-light.svg">
  <img alt="prefetch, a Claude Code plugin by Datasets Frontier" src=".github/assets/banner-light.png" width="100%">
</picture>

# prefetch

Prefetch many independent GitHub reads at once, from Claude Code.

```
/plugin marketplace add Achillesfeel/prefetch
/plugin install prefetch@prefetch
```

A Claude Code plugin by [Datasets Frontier](https://www.datasetsfrontier.com).

Most agent time on GitHub work goes on fetching: one `gh api` call, wait, read, the next call. prefetch does it all up front. Give it the endpoints a task will read, and it runs them in parallel through your existing `gh` login, then hands back every result in input order. Fetch first, then work.

This marketplace also lists [bare-agents](https://github.com/Achillesfeel/bare-agents), so the pair installs from one place: add `/plugin install bare-agents@prefetch`. Each [release](https://github.com/Achillesfeel/prefetch/releases) also has a source zip.

## What it does

- **Parallel reads.** Up to 16 `gh api` GET requests at once (`--jobs`, default 8). Read-only: relative REST endpoints only. Writes, GraphQL in any spelling, full URLs, `..` paths (even percent-encoded) and options posing as paths are all refused.
- **Never loses a result.**
  - Each request fails on its own row, so one failure doesn't sink the batch.
  - `--deadline` (default 300 s) turns hung calls into exit-124 rows.
  - `--jsonl` streams each row the moment it finishes, so a caller that times out keeps what came back.
- **Polite to the API.** A rate-limited read is retried with backoff, honouring Retry-After, with the total wait capped at 60 s. Other errors are not retried.
- **Paging.** `--paginate` fetches every page of a list endpoint and merges array pages into one list.
- **Safe output.**
  - `--max-bytes` (default 1 MB) stops one huge response from flooding the context.
  - An HTML proxy page or a non-JSON reply becomes a failed row. Invalid UTF-8 is replaced and flagged.
- **Projections.** `--jq` with gh's filter syntax, one filter for the whole batch or a separate one per endpoint in the `--list-file` (endpoint, tab, filter). `--first-line` gives clean commit subjects, and a filter that matches nothing is flagged.
- **Commit metadata without fetching.** A local-git recipe (bash and PowerShell, both run-tested) gives subjects for a list of SHAs:
  - It keeps input order and duplicates.
  - It reports missing IDs and non-commit objects instead of failing the whole command or printing a blob.
  - With `GIT_NO_LAZY_FETCH`, nothing is fetched from a promisor remote.

## Pairs with bare-agents

prefetch is the fetch half of a cheap fan-out. Pull a big batch from GitHub with prefetch, then slice the results across [bare-agents](https://github.com/Achillesfeel/bare-agents), which fires dozens of headless Claude agents at a few thousand tokens each. The agents then spend tokens on the work, not on fetching.

## Requirements

- The [GitHub CLI](https://cli.github.com/), logged in (`gh auth status`). prefetch uses your existing login and never asks for a token.
- Python 3.10+, standard library only.
- Windows, macOS or Linux.

## Tests

```
python3 -m pytest -q tests
```

- **17 offline tests, with 52 subtests.** One check group covers each issue fixed before release. One test runs each test file directly and checks it runs every test in it.
- **Evals.** `skills/prefetch/evals/` holds three skill-creator cases: a mixed batch with failures, commit subjects with a duplicate, a missing ID and a blob, and a paginated list with a size cap and deadline. They run against the stand-in `gh` in `evals/fakebin/`, so they never touch real GitHub: put that folder first on PATH. In the pre-release run, all 18 assertions passed.

## Licence

MIT, copyright 2026 Datasets Frontier. See [LICENSE](LICENSE). Changes are listed in [CHANGELOG.md](CHANGELOG.md).
