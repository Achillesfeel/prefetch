---
name: prefetch
description: "Fetch everything a job will read before it starts, by script: a packet for each headless agent (the code a report is about, the files a brief names, or a whole folder), a count of a big tree that finds every copy, a live index to check one finding exactly, or three or more GitHub reads at once. Not for one or two reads, writes or step-by-step debugging."
---

# Prefetch

Fetch first, then work. A script gathers what the job will read, so the work starts with it in hand.

An agent pays for its whole conversation again every time it stops to run a tool. So a job's cost follows its turns times its context, and reading that a script did beforehand costs no turns.

**Whoever launches the agents runs these scripts:** this chat, or one orchestrator agent that holds only this skill. The agents that read get the result in their prompt and need no skill and no tool.

## Pick the packet

| The job | Use | Best value |
|---|---|---|
| A report in plain words that names no file: "find the code this is about" | **Meaning packet** (`scripts/meaning_packet.py`) | Keywords merged with an embedding model on the graphics card, then one Haiku reader with no tools per report |
| A brief that names files as `path` or `path:line` | **Code packet** (`scripts/packet.py`) | Sonnet or Haiku agents with tools, one small fix each, packets of about 4,000 bytes |
| A question about a folder as a whole | **Folder packet** (`scripts/folder_packet.py`) | One Haiku reader with no tools per folder, about 300,000 bytes each |
| A whole job for one strong agent with no tools | A pack of the whole files it needs, numbered | Two passes: the agent answers, a script runs the answer, a second prompt carries what the script found |
| Three or more GitHub REST reads | `scripts/prefetch.py` | One call for the batch, up to 16 at once |
| The subjects of a list of commit SHAs | The local Git recipe | No fetch, input order kept |
| A big tree: what is in it, and what is a copy of what | **Tokenless count** (`scripts/count.py`) | Run it first. No model and no tokens: 320,000 files counted and every possible copy hashed in about three minutes |
| The same tree asked about again and again, or one finding to check exactly | **Live directory** (`index.py`, `holder.py`, `bridge.py`) | Index once, hold it in RAM, and answer from memory: exact lines in a tenth of a second |
| A big run, or a second chat that will verify the first one's findings | **A lane** (`scripts/lane.py`) | Open it before the run, check and compare after, close it with one short page. See "A lane for a big run" in [references/live-directory.md](references/live-directory.md) |
| A lookup many agents need | One script of your own, run once | Hand every agent the result as a file |

**Prefetch never starts an agent.** When a result carries a note, the reading is past 60,000 bytes and a bare-agents run is recommended. Plan it first, one brief for each agent: bare agents work best with a targeted brief.

**How much runs at once depends on the user's machine and plan.** Nothing here assumes a size. Before the first run on a machine, time it: `meaning_packet.py --probe` for the graphics card. For how many agents to run side by side, follow "How many at once" in the bare-agents skill. Tell the user your pick and carry on.

## Meaning packet

```bash
python3 -I -B "<installed skill>/scripts/meaning_packet.py" --root "<project>" --reports-dir reports --out-dir packets --wide-bytes 60000
```

- Each `reports/<name>.md` gives `packets/<name>.md`: the report, then the 40-line chunks of the project most likely to be what it is about, numbered, up to `--max-bytes` (default 24,000).
- `--wide-bytes` also writes a larger packet per report in `packets/wide/`, in the same run. Use it for a second pass when a reader answers "not in packet".
- The project is indexed once for all the reports in a run, so pass them together.
- On Windows, write `python` where these examples say `python3`.

It always ranks by keywords, with the standard library alone. When an embedding model and a runtime are installed it also ranks by meaning on the graphics card and merges the two. Give `--model-dir` twice to merge two models: that is the best result measured, and two small models fit in 8 GB of card memory. With no `--model-dir` it merges bge-small and jina code when both are installed, and `--probe` says which it will use.

One measured example (54 real bugs, the reports stripped of every file name, 24,000-byte packets, a laptop with an 8 GB card):

| Ranking | Faulty line in the packet | A no-tools Haiku reader then named the right file and line |
|---|---|---|
| Keywords | 33 of 54 | 31 |
| Keywords and two models merged | 47 of 54 | 45 |
| The same, 60,000-byte packet | 51 of 54 | |

Readers almost never guessed: 2 wrong answers in 270. When the code was not in the packet they said so, which is what makes a second pass work. Ask for that in the steps: end with `ANSWER: path:line` or `ANSWER: not in packet`.

**Setting up the graphics card** is optional and is the user's choice, because it installs packages and downloads a model. Run `meaning_packet.py --probe`: it says what is missing, times every device, and names the fastest. Steps and batch sizes: [references/meaning-packets.md](references/meaning-packets.md).

## Code packet

```bash
python3 -I -B "<installed skill>/scripts/packet.py" --root "<project>" --brief "<job>/BLOCK.md" --command "python -m unittest tests.test_x"
```

- `--root` is the folder the brief's paths belong to; nothing outside it is read.
- `--command` is a test or run command for the agent, copied verbatim. Repeat it for more.
- The packet is written as `PREFETCH.md` beside the brief. For many briefs at once, pass `--list-file`.

It holds the commands, the numbered lines around each named line, and the test lines that mention each named file, under `--max-bytes` (default 24,000). Put this line in each agent's prompt:

> Read `PREFETCH.md` first: it holds the code and tests your brief names, with line numbers. Open a file only for what the packet lacks.

## Folder packet

```bash
python3 -I -B "<installed skill>/scripts/folder_packet.py" --out-dir packets "<folder 1>" "<folder 2>"
```

Each folder gives `packets/<folder name>.md`: its size, a tree two levels deep with counts and megabytes, the file types, then each text file, whole when short and its first 2,500 bytes when not. Notes and results come first, then code, then run output, so the size limit (default 300,000 bytes, about 120,000 tokens) cuts bulk. The last line says how many files were shown out of how many.

When this chat will read the packet itself, not a cheap agent, pass `--max-bytes 60000`: what a chat reads, it carries on every later call.

In the steps, ask the reader to say what it could not tell from what it was shown. A folder packet answers "what is this and what matters in it".

## Give a packet to a reader with no tools

With the bare-agents plugin, which checks the agent's start load, caps its spend and keeps the whole answer:

```bash
python3 "<bare-agents skill>/scripts/run_oneshot.py" --prompt-file steps.md --packets-dir packets --model haiku --jobs 6 --budget-usd 0.2
```

Without that plugin, join the steps and the packet into one prompt file. Keep every flag: each one keeps something out of the agent's context.

```bash
claude -p --model haiku --tools "" --disable-slash-commands --strict-mcp-config --mcp-config '{"mcpServers":{}}' --setting-sources "" --system-prompt "You are a careful reader." --max-turns 1 --max-budget-usd 0.2 < prompt.md > answer.md
```

That line is for bash. In PowerShell, pipe the prompt in instead: `Get-Content prompt.md -Raw | claude -p ... > answer.md`.

## A live directory

For a tree too big to fetch from each time, do the fetching once and keep it.

1. **Count** it with `count.py`: free, and it shows how much is copies before anything is read.
2. **Index** it with `index.py`: stop and start as you like; only new content is embedded.
3. **Hold** it with `holder.py keep ... --reserve`: one process keeps it in RAM, folds changes in, and writes `LIVE.json` as the notice that the directory is live.
4. **Bridge** into it with `bridge.py`: `confirm <path> <line> "<words>"` lets an agent check one finding against the real lines instead of trusting a summary.

For a big run, `lane.py open` does the count and the hold in one step before the run, and `lane.py close` writes one short page of what changed after it.

Commands, measured numbers and limits: [references/live-directory.md](references/live-directory.md).

## Sizing a pack

Size a pack in tokens, not megabytes: the same megabyte holds very different amounts.

| Content | Bytes a token | A safe pack for a 1,000,000-token model |
|---|---|---|
| Numbered source code | about 2.4 | 2.0 MB |
| Run notes, tables, logs | about 1.7 | 1.0 MB |

- Keep the pack under about 800,000 tokens, which leaves room for the longest answer (128,000 tokens). Twelve of sixteen 2 MB packs of run notes were refused as too long (about 1.1 to 1.27 million tokens); split in two, about 0.5 to 0.64 million tokens each, all 24 were read.
- Haiku found 99 of 100 planted markers in packs from 0.5 to 2.3 MB of code, in 12 to 30 seconds each.
- Work out what the read will cost and say it in the plan. Haiku read 14.4 million tokens for 14.52 dollars.

## Safety

Every packet script reads only inside the folder it is given and never follows a link out of it. None opens a file whose name looks like a secret (`.env`, `*.pem`, `*.key`, `credentials*`, `token.json` and the rest of the list in the reference), nor anything inside a `credentials`, `.ssh`, `.aws` or `.gnupg` folder.

The check goes by name. A packet copies whatever an ordinary file holds, so do not point one at a place where a key is written into a plain file.

## GitHub reads

```bash
python3 -I -B "<installed skill>/scripts/prefetch.py" --jq .commit.message --first-line "repos/OWNER/REPO/commits/REF1" "repos/OWNER/REPO/commits/REF2"
```

It runs `gh api` GET requests in parallel through the existing `gh` login, retries rate limits, pages, caps response size, stops at a deadline, and returns every result in input order with each failure on its own row.

- Check the login first with `gh auth status`. If gh is missing or not logged in, stop and tell the user.
- Write the full `owner/repo` in every endpoint, and check each row before depending on it.

## References

Read one only when you need it.

- [references/live-directory.md](references/live-directory.md): the count, the warm index, the holder and the bridge, with commands and measured numbers.
- [references/meaning-packets.md](references/meaning-packets.md): setting up the graphics card, choosing a batch size, what the probe prints.
- [references/packets.md](references/packets.md): every limit of the code and folder packet scripts, the rows they print, the full secret list.
- [references/github-reads.md](references/github-reads.md): mixed filters, paging, jq quoting on PowerShell, long batches.
- [references/local-git.md](references/local-git.md): the commit-subject recipe for bash and PowerShell, both run-tested. Copy it; do not rebuild it from memory.
