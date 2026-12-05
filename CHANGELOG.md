# Changelog

## 1.7.0 (5 December 2026)

- **Meaning packets merge two models by default** when both are installed (`bge-small-en-v1.5` and `jina-embeddings-v2-base-code`), fall back to one, then to keywords alone with a note. `--probe` prints which it will use.
- **More places to keep models:** `~/.cache/prefetch` first, then each folder named in the `PREFETCH_MODEL_PLACES` variable. `PREFETCH_MODEL_DIR` still wins when set.
- **Faster on the graphics card:** chunks are padded by length bucket (64, 128, 256, 512) in place of always 512, and the index picks its token budget from the chunk size (4,096 up to 256 tokens, 8,192 above).
- The page's pack sizes are in tokens: about 1.0 MB of notes or 2.0 MB of numbered code for a 1,000,000-token model.
- 183 offline tests.

## 1.6.0 (5 December 2026)

- **New: lane.py** holds a folder open for a big run: open, changed, check, compare, close.
- The scripts say when a reading is big enough for a planned bare-agents run (over 60,000 bytes; over 300,000, several agents).
- **Fixed: the bridge failed on a character Windows cannot print.** It printed CONFIRMED, then its usage text, and exited 2.
- Dollar amounts are written in words.
- A new test runs each test file directly and checks it runs every test in it.

## 1.5.0 (4 December 2026)

- **Fixed: the live holder read any path it was asked for**, including a file outside the folder or one with a secret name. It now reads only what a refresh would index.
- **The graphics card is released when idle** (`--gpu-idle`, default 30 s; a reload costs about 0.35 s on a quiet PC, 1.7 s on a busy one) and **a stalled card is force-shut** (`--card-timeout`): the holder exits 3 and `holder.py keep` starts it again from the SSD copy in about a second.
- The index rebuild redoes a file when its modified time changes, not only its size. One chunker, one packet check, one list-file reader; the unused `index.py query` and two flags are gone.
- 114 offline tests.

## 1.4.3 (4 December 2026)

- The skill's description now names what it does: packets for headless agents, the count that finds every copy in a big tree, the live index for checking one finding, and parallel GitHub reads. No script changed.

## 1.4.3 (4 December 2026)

- The skill's description now names what it does: packets for headless agents, the count that finds every copy in a big tree, the live index for checking one finding, and parallel GitHub reads. No script changed.

## 1.4.1 (4 December 2026)

- The plugin now shows as "Datasets Frontier Prefetch".
- No script or skill text changed.

## 1.4.0 (4 December 2026)

- **Tokenless count.** `scripts/count.py` walks a tree, opens nothing, then hashes only the files that could be copies. Its report says, for each folder, how much has an identical copy elsewhere and how much exists nowhere else. No model and no tokens.
- **A live directory.** `scripts/index.py` builds a warm index on the SSD that can be stopped and started and never embeds the same content twice. `scripts/holder.py` keeps it in RAM, folds changed files in, and writes a `LIVE.json` notice. `scripts/bridge.py` asks it: exact lines, a search, or `confirm <path> <line> "<words>"` to check one finding against the real lines.
- `--reserve` on the holder (Windows): the index pieces cannot be overwritten by another process, the memory is kept in RAM, and the computer does not sleep.
- **Correction:** 1.3.0 said a bigger batch embeds faster on a graphics card. A closer measurement on the same card found the smallest batch fastest. `references/meaning-packets.md` now says to start at `low`.
- Packs are sized in tokens: code runs at about 2.4 bytes a token and run notes at about 1.7.
- 101 offline tests. The index, holder and bridge were proven in use, not by tests in this suite.

## 1.3.0 (4 December 2026)

- **Meaning packets.** `scripts/meaning_packet.py` finds the code a plain-language report is about, when the report names no file. It always ranks by keywords, with the standard library alone. With an embedding model and a runtime installed it also ranks by meaning on your graphics card and merges the two. Give `--model-dir` twice to merge two models.
- `--probe` says what the machine has, times every device and names the fastest. A laptop often lists its built-in graphics chip before its real card, so the choice is made by timing. `--batch` takes low, middle or upper: how much runs at once is set by your machine.
- `--wide-bytes` writes a larger packet per report in the same run, for a second pass when a reader answers "not in packet".
- One measured example: on 54 real bugs with every file name stripped from the reports, the faulty line was in a 24,000-byte packet 33 times with keywords and 47 times with two models merged in.
- SKILL.md now lists the good options only, one per kind of job.
- 96 offline tests. The meaning path is tested with a stand-in model, so no graphics card is needed.

## 1.2.0 (4 December 2026)

- **Context packets.** `scripts/packet.py` reads a brief that names files as `path` or `path:line` and writes a small `PREFETCH.md`: the commands to run, the numbered lines around each named line, and the test lines that mention each named file.
- **Folder packets.** `scripts/folder_packet.py` packs a whole folder into one file for an agent that has no tools: its size, a tree with counts, and each text file (whole when short, its start when long). Notes and results come first, so the size limit cuts bulk.
- Both packet scripts read only inside the folder they are given, never follow a link out of it, and never open a file whose name looks like a secret.
- SKILL.md is rewritten around one table: what each fetch is for, the best-value setup, and what to warn about. The GitHub and local-git recipes moved, unchanged, to `references/`.
- The launching chat runs prefetch. The agents it feeds need neither this skill nor any tool.
- 82 offline tests.

## 1.0.2 (30 November 2026)

- The skill and script are unchanged.
- This marketplace's entry for bare-agents now says what bare-agents 1.1.0 does: Claude can pick it on its own, and it always asks before any agent runs.
- A test file drops two unused imports and an unused variable. The tests and what they check are the same.

## 1.0.1 (28 November 2026)

- This marketplace also lists bare-agents, so the pair installs from one place.
- Author and copyright holder: Datasets Frontier.
- A test module was renamed to match the plugin. The skill and script are unchanged.

## 1.0.0 (28 November 2026)

- First public release: parallel read-only `gh api` reads with rate-limit retries, paging, a size cap, a deadline, streamed rows and per-endpoint filters, plus a local-git recipe for commit subjects.
