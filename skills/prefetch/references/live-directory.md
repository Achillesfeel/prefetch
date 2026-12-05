# A live directory: count, index, hold, bridge

Read this when a directory is too big to fetch from each time, when many agents or chats will ask about the same tree, or when an agent must check one finding exactly instead of trusting a summary.

Four steps. Each can be stopped and started. The first needs nothing but Python; the rest need the optional parts in [meaning-packets.md](meaning-packets.md).

| Step | Script | What it gives | Measured once (320,000 files, 12 GB, one laptop) |
|---|---|---|---|
| 1. Count | `count.py` | Every file's size, and which files are exact copies. No model, no tokens | Counted in 23 s; 308,000 files hashed in 158 s; 61% of the space was copies |
| 2. Index | `index.py` | A warm index on the SSD: one vector and the text of every chunk never seen before | 162,591 text files in 32 minutes; 238,280 unique chunks (26% of all); 705 MB on disk |
| 3. Hold | `holder.py` | The index kept in RAM by one process that stays up and folds changes in | Loaded in 8 s; 816 MB of RAM; back in 10 s after a hard kill |
| 4. Bridge | `bridge.py` | Exact answers from memory, for an agent or a script | Lines of a file in 0.13 s; a search by meaning over 238,280 chunks in under 1 s |

## 1. Count (tokenless)

```bash
python3 -I -B "<installed skill>/scripts/count.py" build "<root>" "<count index>"
python3 -I -B "<installed skill>/scripts/count.py" report "<count index>" --depth 1
```

- It walks the tree and opens nothing. Then it hashes only files that share their size with another file: a file with a size of its own cannot be a copy.
- `--threads auto` times 1, 4, 8 and 16 readers on the first files and keeps the fastest. On that laptop 16 readers hashed 1,856 files a second against 653 with one. The best number depends on the drive and on what else is using it.
- The report gives, for each folder: files, megabytes, how much has an identical copy outside the folder, how much is copied only inside it, and how much exists nowhere else.
- A file whose name looks like a secret is counted and never opened. Links are never followed.
- "Has a copy outside" can mean the copy is in another folder that is also going. Before a delete, check each copy against the folders that are staying.

Run this first on any large tree. It is free, it says how much is worth reading at all, and it is the check a delete needs.

## 2. Index

```bash
python3 "<installed skill>/scripts/index.py" build "<root>" "<index>" --model "<model folder>" --max-tokens 256 --token-budget 4096
python3 "<installed skill>/scripts/index.py" status "<index>"
```

- Stop it with `--seconds N`, with a file named `STOP` in the index folder, or with Ctrl-C. The next `build` carries on. A file is redone only when its size or modified time changed.
- A chunk whose exact text was seen before, anywhere in the tree, is never embedded twice.
- The meter prints files done, megabytes read, chunks seen and new, the rates, and which part limits the run. It decides by who is waiting on whom: readers waiting for the card means the card is the limit.
- Progress goes to the SSD in shards of 4,096 chunks, each written whole. A crash or a kill loses at most the shard in progress. Saving cost 5 seconds in a 32-minute build.

What limited that build: the card, at about 190 new chunks a second. The drive was 97% idle, because Windows served the files from its own cache.

Tuning measured on that card (one small model, real code chunks):

| Longest chunk, in tokens | Chunks a second | Bugs found of 54 (meaning ranking alone) |
|---|---|---|
| 128 | 385 | 30 |
| 256 | 174 | 35 |
| 512 | 56 | 41 |

Shorter is faster and finds less. Small batches were fastest on the card at 128 and 256 tokens (a `--token-budget` of 4,096); at 512, 8,192 beat 4,096. The largest budget was the slowest at every length. Left out, `--token-budget` follows this: 4,096 up to 256 tokens, 8,192 above. Use 256 to map a big tree, and 512 where finding the exact code matters.

## 3. Hold

```bash
python3 "<installed skill>/scripts/holder.py" keep "<root>" "<index>" --model "<model folder>" --count "<count index>" --reserve --every 300
```

- `keep` runs the holder and starts it again if it ever dies. A stop through the bridge ends both.
- When it is ready it writes `LIVE.json` in the index folder: the process, the port, what is held, since when. That file is the notice other chats check. It is removed when the holder stops.
- Every `--every` seconds, and on `bridge.py ... refresh`, it walks the tree, re-reads only changed files, embeds only new chunks, and writes them to the SSD copy too.
- Before answering about a file it checks that one file's size and time on disk. A changed file is re-read then, and the answer says so. A file not yet indexed is read only when a refresh would index it too: inside the root, no secret name or folder, a code or text type. Anything else is refused unread.
- `--gpu-idle SECONDS` (default 30) frees the graphics card after that long without an embedding; the index stays in RAM, and the next question that needs an embedding reloads the model. Measured on an RTX 5050 with bge-small: a reload costs about 0.35 s on a quiet PC and about 1.7 s (0.4 to 3.6 s) while agents and tests run; holding costs about 260 MB of card memory. Raise it when questions come more than a minute apart on a busy PC. `0` holds the card for good.
- `--card-timeout SECONDS` (default 60): one embedding that runs this long past 0.05 s a text is a stalled card. The holder ends at once with exit 3, which frees the card's memory, and `keep` starts it again from the SSD copy in about a second.
- `--reserve` (Windows): other processes may read the index pieces but none may write, rename or delete them; the process's memory is kept in RAM; the computer does not sleep. All three end with the process.
- It listens on this computer only and needs the token in `LIVE.json`. It changes nothing under the root.

RAM: about 5 MB for every 1,000 text files in that tree, because copies are held once. 150,000 files came to about 520 MB.

## 4. Bridge

```bash
python3 -I -B "<installed skill>/scripts/bridge.py" "<index>" confirm "<path>" <line> "<quoted words>"
python3 -I -B "<installed skill>/scripts/bridge.py" "<index>" lines "<path>" <first> <last>
python3 -I -B "<installed skill>/scripts/bridge.py" "<index>" find "<exact text>"
python3 -I -B "<installed skill>/scripts/bridge.py" "<index>" ask "<plain words>" --out packet.md
python3 -I -B "<installed skill>/scripts/bridge.py" "<index>" copies "<path>"
python3 -I -B "<installed skill>/scripts/bridge.py" "<index>" status
```

- `confirm` is the one to give an agent: it prints CONFIRMED or NOT CONFIRMED and the real lines. A summary is not evidence; a confirmed quote at a path and line is.
- Paths are relative to the root, with forward slashes. Set `PREFETCH_LIVE` to the index folder to leave it out of each command.
- The bridge needs only the standard library. Exit 3 means the directory is not live.
- A script can confirm faster than an agent. Have agents hand back `path | line | quoted words`, and let a script run `confirm` on each before a dearer model sees them: 57 picks were checked in 0.6 seconds this way.

## A lane for a big run

A lane holds one run's folder open from start to end, then closes it with one short page. The chat that conducts the run opens it, when it decides to. The launchers do not start it, and the bare agents inside the run never use it: they stay a chain and do not talk to each other.

Open one for a large run, or when a second chat will verify the first chat's findings.

```bash
python -I -B "<installed skill>/scripts/lane.py" open "<root>" "<lane>" --note "<what the run is>" [--model "<model folder>"] [--every 60]
python -I -B "<installed skill>/scripts/lane.py" changed "<lane>"
python -I -B "<installed skill>/scripts/lane.py" check "<lane>" findings.tsv --out checked.tsv
python -I -B "<installed skill>/scripts/lane.py" compare checked-a.tsv checked-b.tsv
python -I -B "<installed skill>/scripts/lane.py" close "<lane>" [--page CLOSE.md]
python -I -B "<installed skill>/scripts/lane.py" status "<lane>"
```

- `open` counts the root into `<lane>/count-open` (how things were), builds the index, starts `holder.py keep` on it, and writes `<lane>/LANE.json`. Without the model or its packages the lane opens by the count alone, and `LANE.json` says `"held": false`.
- `changed` lists every file added, changed and deleted since `open`, of any kind. The lane's own folder is left out.
- `check` takes one finding a line: path, line, quoted words, separated by tabs. Each is confirmed through the holder, or from the file on disk when there is no holder. It writes one row each: CONFIRMED or NOT CONFIRMED, and whether on that exact line.
- `compare` says which rows two checks agree on, which differ, and which only one has. Exit 0 means they agree; 6 means they differ.
- `close` writes the closing page (default `<lane>/CLOSE.md`): the note, the times, the counts, the lists (cut at 200 each), and the first line of every `VERIFY-REPORT.md` that was added or changed. Then it stops the holder and marks the lane closed.
- `status` says open or closed, held or not, since when.
- Every command prints one JSON object. A second `open` on an open lane is refused with exit 3.

Two parts:

1. **First grab.** Open the lane, then run the work.
2. **Second grab.** Run `changed` and `check` to confirm the work and find where things went, then `close`.

You never read the whole lane. Jump to the files you wanted changed and confirm them, or look at `changed` to see where the work went.

A second chat on another login on the same computer is told: "enter this lane, run check on these findings, and we compare". It runs `check` with the same findings file, and either chat runs `compare` on the two outputs.

Limits:

- The holder holds text and code only. The count sees every file, so `changed` does too.
- One lane is one folder. Keep the lane folder outside the root where you can.
- Close never deletes or moves anything under the root.

## Limits

- The reservation is for Windows. Elsewhere the holder runs without it and says so.
- The holder must stay running. If it stops, nothing is lost: the SSD copy reloads in seconds.
- The index covers text files under 400,000 bytes. Data files (`.json`, `.csv`, logs), binaries and anything that looks like a secret are not embedded. The count covers every file.
- These numbers are from one tree on one laptop, measured once.
