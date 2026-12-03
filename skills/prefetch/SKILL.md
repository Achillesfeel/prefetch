---
name: prefetch
description: Fetch everything a job will read before the work starts, with a script, so the work is not spent on fetching. Use it before launching headless or bare agents, to build each one a packet of what it must read (the code and tests its brief names, or a whole folder for an agent with no tools); whenever a task needs three or more read-only GitHub REST calls (commits, PRs, issues, files, releases, API pages); and for the subjects of a list of commit SHAs. Also use it when someone asks how to cut an agent's tool calls, turns or cost, or whether an agent can work with no tools. The launching chat runs it; the agents need neither this skill nor any tool. Not for step-by-step debugging where each read depends on the last, one or two reads, writes, GraphQL, or a chat's own local reads.
---

# Prefetch

Fetch first, then work. A script gathers what the job will read, so the work starts with it in hand.

An agent pays for its whole conversation again every time it stops to run a tool. So a job's cost follows its turns times its context, and reading that a script did beforehand costs no turns.

**You run these scripts, in the chat that launches the agents.** Put the result in each agent's prompt or folder. The agents need no skill and no tool for it.

## What it is for

| Use it for | Best value | Warn the user |
|---|---|---|
| **Code packet** (`scripts/packet.py`): the code and tests an agent's brief names | Sonnet or Haiku agents with tools, one small fix each. Packets of about 4,000 bytes: 2.3 minutes against 2.9, same cost | No gain shown for Opus. Do not hand a tooled agent a whole project: it is re-read every turn and cost 28 to 43% more |
| **Folder packet** (`scripts/folder_packet.py`): a whole folder for an agent with no tools | Haiku, one packet each, no tools. About $0.14 a folder of up to 90,000 files, under a minute | It shows the start of a few hundred files. It answers "what is this", not "is this a copy of that". Do not delete on its word |
| **Everything in the prompt, no tools**: a pack of whole files, then a second prompt with what a script found wrong | One strong agent, two passes: 71 of 71 planted faults for $6.32, against 70 for $7.01 with tools and skills | Cost is the limit. 1 MB of code is about 420,000 tokens: $6.72 a read on Fable. Say the cost before building a big pack |
| **GitHub reads** (`scripts/prefetch.py`): three or more REST GETs at once | One call for the whole batch, up to 16 at a time | Check each row. Write the full `owner/repo`. A local copy cannot answer a question about GitHub's current state |
| **Commit subjects** from local Git | The recipe in the reference: no fetch, input order kept | A single `git show` over all the IDs drops duplicates and fails on one missing ID |
| **A lookup many agents need** (which files are copies, where a symbol is used) | One tested script of your own, run once, its result handed to every agent | Agents left to search for themselves can hang: 14 of 15 once timed out on their own search scripts |

Skip prefetch for step-by-step debugging, where each read depends on the last, and for one or two reads. In a chat, send independent reads of local files together in one tool call instead.

## Code packet

```bash
python3 -I -B "<installed skill>/scripts/packet.py" --root "<project>" --brief "<job>/BLOCK.md" --command "python -m unittest tests.test_x"
```

- On Windows, write `python` where these examples say `python3`.
- `--root` is the folder the brief's paths belong to; nothing outside it is read.
- `--command` is a test or run command for the agent, copied verbatim. Repeat it for more.
- The brief names files as `path` or `path:line`. The packet is written as `PREFETCH.md` beside it.
- For many briefs at once, pass `--list-file`.

The packet holds the commands, the numbered lines around each named line, and the test lines that mention each named file. It stays under `--max-bytes` (default 24,000) and names what it left out.

Put this line in each agent's prompt:

> Read `PREFETCH.md` first: it holds the code and tests your brief names, with line numbers. Open a file only for what the packet lacks.

## Folder packet

```bash
python3 -I -B "<installed skill>/scripts/folder_packet.py" --out-dir packets "<folder 1>" "<folder 2>"
```

Each folder gives `packets/<folder name>.md`: its size, a tree two levels deep with counts and megabytes, the file types, then each text file, whole when short and its first 2,500 bytes when not. Notes and results come first, then code, then run output, so the size limit (default 300,000 bytes, about 120,000 tokens) cuts bulk, not findings. The last line says how many files were shown out of how many.

Give each packet to an agent with no tools. With the bare-agents plugin:

```bash
python3 "<bare-agents skill>/scripts/run_oneshot.py" --prompt-file steps.md --packets-dir packets --model haiku --jobs 3 --budget-usd 0.5
```

Without that plugin, join the steps and the packet into one prompt file and give the plain command. Keep every flag: each one keeps something out of the agent's context.

```bash
claude -p --model haiku --tools "" --disable-slash-commands --strict-mcp-config --mcp-config '{"mcpServers":{}}' --setting-sources "" --system-prompt "You are a careful reader." --max-turns 1 --max-budget-usd 0.5 < prompt.md > answer.md
```

That line is for bash. In PowerShell, pipe the prompt in instead: `Get-Content prompt.md -Raw | claude -p ... > answer.md`.

In the steps, ask the agent to say what it could not tell from what it was shown.

## Sizing a pack

- Count about 2.5 bytes a token for numbered code and Markdown.
- Leave room for the answer: 300,000 bytes suits a 200,000-token model.
- A 1,000,000-token model read 2 MB in 8 seconds and missed nothing, so cost stops you before size does.
- An agent with no tools cannot run what it wrote. Have a script run its answer, and send what the script found as a second prompt, with the answer and the code again.

## Safety

Both packet scripts read only inside the folder they are given and never follow a link out of it. They never open a file whose name looks like a secret (`.env`, `*.pem`, `*.key`, `credentials*`, `token.json` and the rest of the list in the reference), nor anything inside a `credentials`, `.ssh`, `.aws` or `.gnupg` folder.

The check goes by name. A packet copies whatever an ordinary file holds, so do not point one at a place where a key is written into a plain file.

## GitHub reads

```bash
python3 -I -B "<installed skill>/scripts/prefetch.py" --jq .commit.message --first-line "repos/OWNER/REPO/commits/REF1" "repos/OWNER/REPO/commits/REF2"
```

It runs `gh api` GET requests in parallel through the existing `gh` login, retries rate limits, pages, caps response size, stops at a deadline, and returns every result in input order with each failure on its own row.

- Check the login first with `gh auth status`. If gh is missing or not logged in, stop and tell the user. Do not install gh or ask for a token.
- A nonzero exit means at least one request failed; the other rows are still good.

## References

Read one only when you need it.

- [references/packets.md](references/packets.md): every limit of both packet scripts, the order of a packet's parts, the rows they print, the full secret list.
- [references/github-reads.md](references/github-reads.md): mixed filters, paging, jq quoting on PowerShell, long batches.
- [references/local-git.md](references/local-git.md): the commit-subject recipe for bash and PowerShell, both run-tested. Copy it; do not rebuild it from memory.
