<picture>
  <source media="(prefers-color-scheme: dark)" srcset=".github/assets/banner-dark.svg">
  <source media="(prefers-color-scheme: light)" srcset=".github/assets/banner-light.svg">
  <img alt="prefetch, a Claude Code plugin by Datasets Frontier" src=".github/assets/banner-light.png" width="100%">
</picture>

# prefetch

Fetch everything a job will read before the work starts, from Claude Code.

An agent pays for its whole conversation again every time it stops to run a tool, so what a job costs follows its turns times its context. Reading that a script did beforehand costs no turns. prefetch is that script, in three forms: packets for headless agents, parallel GitHub reads, and commit metadata from local Git. Fetch first, then work.

The chat that launches the agents runs prefetch. The agents need neither this skill nor any tool.

```
/plugin marketplace add Achillesfeel/prefetch
/plugin install prefetch@prefetch
```

A Claude Code plugin by [Datasets Frontier](https://www.datasetsfrontier.com).

This marketplace also lists [bare-agents](https://github.com/Achillesfeel/bare-agents), so the pair installs from one place: add `/plugin install bare-agents@prefetch`.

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
- **A live directory.** `count.py` counts a whole tree and finds every exact copy with no model and no tokens (320,000 files in about three minutes on one laptop). `index.py` builds a warm index that can be stopped and started and never embeds the same content twice. `holder.py` keeps it in RAM, folds changes in and writes a `LIVE` notice; `bridge.py` lets an agent or a script confirm one finding against the real lines in a tenth of a second.
- **Meaning packets.** `scripts/meaning_packet.py` finds the code a plain-language report is about, when the report names no file.
  - It always ranks by keywords, with the standard library alone. With an embedding model and a runtime installed it also ranks by meaning on your graphics card and merges the two.
  - On 54 real bugs with every file name stripped from the reports, the faulty line was in a 24,000-byte packet 33 times with keywords and 47 times with two models merged in. No-tools Haiku readers then named the right file and line 31 and 45 times, with 2 wrong answers in 270.
  - `--probe` says what your machine has, times every device and names the fastest. How much runs at once is set by your machine: pick low, middle or upper.
- **Folder packets for agents with no tools.** `scripts/folder_packet.py` packs a folder into one file: its size, a tree with counts, and the start of each text file.
  - Notes and results come before code, so the size limit (default 300,000 bytes) cuts bulk, not findings. It says how many files it showed out of how many.
  - It never follows a link out of the folder and never opens a file that looks like a secret.
  - Three Haiku agents with no tools summarised folders of 26,000 to 90,000 files this way in under a minute each, for $0.43 in all.
- **Context packets for headless agents.** `scripts/packet.py` reads a brief that names files as `path` or `path:line` and writes a `PREFETCH.md` beside it:
  - It holds the commands to run, the lines around each named line (numbered), and the test lines that mention each named file.
  - It stays under `--max-bytes` (default 24,000): it narrows excerpts before it drops any, cuts lines over 240 characters, and names what it dropped.
  - On Windows it adds one line telling the agent to write paths with forward slashes, because the Bash tool there halves doubled backslashes.
  - It reads only inside `--root`: absolute paths, `..` escapes and links to outside are refused. It never opens a file that looks like a secret.
  - Same input, same packet. Many briefs at once with `--list-file`, one JSON row per brief.

```
python -I -B skills/prefetch/scripts/packet.py --root ../project --brief job/BLOCK.md --command "python -m unittest tests.test_x"
```

Then tell each agent: "Read `PREFETCH.md` first: it holds the code and tests your brief names, with line numbers. Open a file only for what the packet lacks." In one run of 198 small fix agents, Sonnet agents with a packet took a median 2.3 minutes against 2.9 without, at the same cost. Opus agents gained nothing. It was one run, with small groups: a modest gain, not proof. See the skill for the details.

## Pairs with bare-agents

prefetch is the fetch half of a cheap fan-out. [bare-agents](https://github.com/Achillesfeel/bare-agents) fires headless Claude agents at a few hundred to a few thousand tokens each.

- Give an agent with tools a small context packet of the files its brief names.
- Give an agent with no tools everything: it reads the packet once and answers once. With a script to run its answer and a second pass, one such agent caught 71 of 71 planted faults for $6.32, against 70 for $7.01 from an agent with tools and skills.
- When many agents need the same heavy lookup, compute it once by script. Fourteen of fifteen agents left to search a big tree for themselves timed out.
## Requirements

- For GitHub reads, the [GitHub CLI](https://cli.github.com/), logged in (`gh auth status`). prefetch uses your existing login and never asks for a token. Context packets need no `gh` and no network.
- Python 3.10+, standard library only.
- Windows, macOS or Linux.

## Tests

```
python3 -m pytest -q tests
```

- **101 offline tests.** One check group covers each issue fixed before release. `tests/test_packet.py` covers context packets and `tests/test_folder_packet.py` folder packets and `tests/test_meaning_packet.py` meaning packets (with a stand-in model, so no graphics card is needed), each limit included. pytest is optional: `python -m unittest discover -s tests` runs the same tests.
- **Evals.** `skills/prefetch/evals/` holds three skill-creator cases: a mixed batch with failures, commit subjects with a duplicate, a missing ID and a blob, and a paginated list with a size cap and deadline. They run against the stand-in `gh` in `evals/fakebin/`, so they never touch real GitHub: put that folder first on PATH. In the pre-release run, all 18 assertions passed.

## Licence

MIT. See [LICENSE](LICENSE).
