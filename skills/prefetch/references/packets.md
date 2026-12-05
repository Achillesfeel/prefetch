# Packets in detail

Read this when a packet came out differently from what you expected, or when you need a limit's exact value.

- [Code packets (`packet.py`)](#code-packets-packetpy)
- [Folder packets (`folder_packet.py`)](#folder-packets-folder_packetpy)
- [Secrets](#secrets)

## Code packets (`packet.py`)

### Many briefs at once

Put one JSON object a line in a UTF-8 or UTF-16 file and pass it with `--list-file`:

```json
{"root": "...", "brief": "...", "out": "...", "commands": ["..."], "span": 30, "max_bytes": 24000, "tests": ["..."]}
```

Only `root` and `brief` are required. Options given on the command line fill in what a line leaves out.

### What a packet holds, in this order

1. A marker line, and a note that a script built it from the brief, at a stated time, and that the files themselves are the truth.
2. On Windows, one shell line: write paths with forward slashes, and put text with doubled backslashes in a file. The Bash tool there halves `\\` to `\` before bash runs, which broke agents' inline scripts without an error.
3. **How to run:** each `--command`, verbatim.
4. **The code the brief names.** For each `path:line`, the lines within `--span` (default 30) of it, numbered, under a heading with the path, the range and the file's length.
   - A path with no line gives the whole file when it is at most twice the span, or else its start.
   - Overlapping ranges of one file are merged.
   - A path that does not resolve is searched for by file name. One hit is used and labelled as found by name. None or several go under **Not found**, unguessed.
5. **Tests that already touch it.** Test files that mention a named file's stem, with at most five matching lines each, never a whole test file. The `--tests` globs default to `tests/**/*.py`, `**/test_*.py`, `**/*_test.py`, `**/*.test.*` and `**/*.spec.*`.
6. **Not found** and **Not included:** what was left out, and why.

### Limits

- **Size.** The packet never exceeds `--max-bytes` (default 24,000). When it is too large, the script makes room in this order, and lists what it dropped under **Not included**:
  1. it drops test mentions;
  2. it narrows every excerpt to 20, then 15, then 12 lines either side;
  3. it drops the last-named excerpts.
- **Long lines.** A line over 240 characters is cut, with a note of how many characters were left out, so one minified line cannot fill a packet.
- **Inside the root.** An absolute path, a `..` path that leaves the root, and a link or junction to outside are refused, after the path is resolved.
- **File kinds.** Binary files and files over 1,000,000 bytes are skipped. Bytes that are not valid UTF-8 are replaced, and the row gets a `warning`.
- **Paths.** Windows (`assistant\job.py:538`) and POSIX paths both work. A trailing `:line` is a line number; a drive letter is not.
- **Same input, same packet**, byte for byte, apart from the time in the note.
- **The output file.** `--out` defaults to `PREFETCH.md` beside the brief. An existing file there is replaced only when it is an earlier packet; anything else is refused.

### What comes back

- **Rows.** One JSON row per brief, in input order: `index`, `brief`, `out`, `ok`, `bytes`, `files`, `tests`, `dropped`, `error`. With `--jsonl`, each row is printed as its brief finishes.
- **Note.** A row also has `note` when the files the brief names add up to more than 60,000 bytes: it gives the size and the file count and recommends a bare-agents run. Under that, the row has no `note`.
- **Failed rows.** An empty brief, a brief that names no file or none that can be read, and a missing root or brief each become a failed row with a plain error. No packet is written for them.
- **Exit status.** 0 when every brief is ok. 1 when a brief failed. 2 when the input is refused, and then nothing is built.

## Folder packets (`folder_packet.py`)

### What a packet holds, in this order

1. A marker line, the folder's path, its file count and size, and how many files were not opened because their names look like secrets.
2. **Tree (two levels):** each part of the folder with its file count and megabytes, up to 400 rows.
3. **File types:** the 15 most common extensions with counts.
4. **Contents:** each text file under a heading with its path, its size, and `whole` or `first 2,500 shown`. A file longer than `--head` bytes (default 2,500) is shown from its start only.
5. A last line saying how many text files were shown out of how many, or that all were. The reader needs this to say what it did not see.

### Limits

- **Order decides what the limit cuts.** Notes and results (`.md`, `.markdown`, `.txt`, `.rst`, `.tsv`, `.csv`) come first, then code, then run output (`.log`, `.out`, `.err`); within each, shallow files before deep ones, then by name. So `--max-bytes` (default 300,000) cuts bulk, not findings. In a folder of 74,000 text files the packet showed 138.
- **Left out of the walk and the counts:** `.git`, `node_modules`, `__pycache__`, `.venv`, `venv` and the other cache folders `packet.py` skips.
- **Never followed:** links and junctions, so a packet cannot leave its folder.
- **Skipped:** binary files (a zero byte in the first bytes), empty files, and files whose extension is not a known text kind.
- **Long lines** are cut at 240 characters, as in code packets.
- **Same folder, same packet**, byte for byte. There is no time stamp in it.
- **The output file** is `<out-dir>/<folder name>.md`. Two folders with the same name get their parent's name in front. An existing file is replaced only when it is an earlier folder packet.

### What comes back

- **Rows.** One JSON row per folder, in input order: `index`, `folder`, `out`, `ok`, `files`, `megabytes`, `text_files`, `shown`, `secrets_skipped`, `bytes`, `error`. With `--jsonl`, each row is printed as its folder finishes.
- **Note.** A row also has `note` when the folder's text files together are over 60,000 bytes, whatever the packet's own size: it gives the size and the file count and recommends a bare-agents run. Under that, the row has no `note`.
- **Exit status.** 0 when every folder is ok. 1 when one failed (the others are still built). 2 when the input is refused.

## Secrets

Both scripts go by name only, and use the same list.

A file is never opened when its name matches `.env`, `.env.*`, `*.env`, `*.pem`, `*.key`, `*.pfx`, `*.p12`, `*.jks`, `*.keystore`, `*.kdbx`, `id_rsa*`, `credentials*`, `secrets*`, `*.token`, `token.json`, `tokens.json`, `client_secret*.json`, `service-account*.json`, `.netrc`, `.npmrc` or `.pypirc`, or when it sits inside a `credentials`, `.ssh`, `.aws` or `.gnupg` folder.

A code packet lists such a file under **Not included**. A folder packet counts it.

The check cannot see inside a file. A packet copies whatever an ordinary file holds, so do not point a brief or a folder packet at a place where a key is written into a plain file.
