# Meaning packets: setting up and sizing

Read this when `meaning_packet.py --probe` says something is missing, when you are choosing a batch size, or when a row came back with a `note`.

## What it needs

| Part | Needed for | Without it |
|---|---|---|
| Python 3.10+, standard library | Keyword ranking | Nothing runs |
| `numpy`, `onnxruntime`, `tokenizers` | Meaning ranking | Keywords only; each row carries a `note` saying what is missing |
| An embedding model folder: `model.onnx` (or `onnx/model.onnx`) and `tokenizer.json` | Meaning ranking | Keywords only |
| A graphics card the runtime can use | Speed | Meaning ranking runs on the processor, about ten times slower |

Installing packages and downloading a model are the user's decision. Say what will be installed and how large it is, and wait for a yes.

## Setting it up

1. **A runtime.** Put it in an environment of its own, not the system Python.
   - Windows, any graphics card: `pip install numpy tokenizers onnxruntime-directml` (about 20 MB). It needs no separate driver kit, and it worked on a 50-series NVIDIA card where older CUDA builds may not.
   - NVIDIA with CUDA already installed: `pip install numpy tokenizers onnxruntime-gpu`.
   - No card: `pip install numpy tokenizers onnxruntime`.
2. **A model.** Any ONNX embedding model with its `tokenizer.json`. Put it in `~/.cache/prefetch/bge-small-en-v1.5`, or anywhere and name it with `--model-dir` or the `PREFETCH_MODEL_DIR` variable.
   - `BAAI/bge-small-en-v1.5` (133 MB) is a good first model.
   - A second, code-trained model merged with it gave the best result measured. A model that needs mean pooling takes `@mean` after its folder: `--model-dir models/bge-small --model-dir models/jina-code@mean`.
   - With no `--model-dir` and no `PREFETCH_MODEL_DIR`, the script looks for `bge-small-en-v1.5` and `jina-embeddings-v2-base-code` (mean pooling) in `~/.cache/prefetch`, then in any folder named in the `PREFETCH_MODEL_PLACES` variable (several folders joined as `PATH` is: `;` on Windows, `:` elsewhere). No folder of one PC is written into the script. The short names `bge-small` and `jina-code` count too. Both found: it merges both. One found: it uses that one. None: keywords alone, with a `note`, not an error.
3. **Probe.** Run `meaning_packet.py --probe --model-dir <folder>` with that environment's Python.

## What the probe prints

```json
{"missing": [], "method": "keywords+meaning",
 "chunks_per_second": {"cpu": 0.9, "dml:0": 4.0, "dml:1": 70.8}, "fastest": "dml:1",
 "batch_sizes": {"low": 8, "middle": 16, "upper": 32}}
```

- **`missing`** lists what stands between the machine and meaning ranking. Empty means it can run.
- **`will_use`** names each model folder a build will merge, or says `keywords only`.
- **`chunks_per_second`** times every device that works. A laptop often lists its built-in graphics chip (`dml:0`) before its real card (`dml:1`), so the script chooses by timing, never by order.
- **`fastest`** is what `--device auto` will use. The choice is saved beside the model, so only the first run pays for the timing. Run `--probe` again after changing hardware or the runtime.

## Batch size: the user's machine decides

`--batch` takes a number, or `low`, `middle` or `upper` (8, 16, 32). **On a graphics card, start at `low`.** In a later, closer measurement on the same card the smallest batch was the fastest at 128 and 256 tokens. At 512 tokens, the length packets use, 16 rows beat 8. The largest batch was the slowest at every length, and filling the card's memory stalled it. A larger batch is for a card that the timing shows it helps. Time it on the machine in front of you with `--probe`.

`--batch` counts rows of 512 tokens, so 16 is 8,192 tokens a call. A shorter chunk is padded only to the next of 64, 128, 256 or 512 tokens, and more of them go in one call. That gain was never measured: no run padded the same chunks to 512 for a comparison.

One measured example, on a laptop with an 8 GB card:

| Setting | What was loaded | Card memory used | Result |
|---|---|---|---|
| Low to middle | One small model, batch 16 | about 1 GB | 95 chunks a second, against 10 on the processor |
| Middle | One larger code model, batch 16 | about 1.7 GB | 33 chunks a second, against 1.1 on the processor |
| Upper | Three models, batch 32 | 6.3 GB | Ran well |

Keep the card's memory under about three quarters full. A card with less memory takes `low`; one with more can go above `upper` with a number.

## How to run on the GPU: the owner's steps, in order

These are the steps from his own trial, with his folder names (`G-gpu` is the trial's own folder on his PC; set `PREFETCH_MODEL_PLACES` to its `models` folder to use both of its models by default). `g_bench.py` and `gpu.py` are his lab tools and are not in this skill. The skill's own way for steps 3 to 6 is `meaning_packet.py --probe --model-dir DIR`, then `meaning_packet.py --root ... --reports-dir ... --out-dir ... --device auto`.

1. Make a Python environment for the trial, `G-gpu/.venv`. Install `numpy tokenizers onnxruntime-directml` (step 1 of "Setting it up"). His runs used DirectML.
2. Put each model in `G-gpu/models/<name>/`, with `tokenizer.json` and `onnx/model.onnx`: `bge-small-en-v1.5` (cls pooling) and `jina-embeddings-v2-base-code` (mean pooling).
3. Find the card, and time each device: `G-gpu/.venv/Scripts/python g_bench.py speed`. It tries `cpu`, `0` and `1`. On his laptop device 1 is the graphics card.
4. Tune the token limit and batch budget for that card: `G-gpu/.venv/Scripts/python gpu.py tune G-gpu/models/bge-small-en-v1.5`.
5. Test packet quality on the 54 bugs: `G-gpu/.venv/Scripts/python g_bench.py build 1 bge-small,jina-code`, then, after the agents ran, `g_bench.py judge`.
6. Build packets for real reports: `G-gpu/.venv/Scripts/python meaning_packet.py --root PROJECT --reports-dir REPORTS --out-dir PACKETS --device 1`. He checked this skill's script with two models: `--model-dir bge-small --model-dir jina-code@mean --wide-bytes 60000 --batch middle`.
7. Index a whole tree on the card: `python index.py build ROOT INDEX --model DIR --max-tokens 256 --token-budget 16384 --readers 16 --meter 10`. Stop it with `--seconds`, a `STOP` file or Ctrl-C; the next build carries on. His tuning later found 4,096 faster than 16,384 at 256 tokens, so `index.py` now takes 4,096 when `--token-budget` is left out (8,192 above 256 tokens).
8. Hold it warm, and restart it if it dies: `python holder.py keep ROOT INDEX --model DIR --count COUNT_INDEX --every 300 --reserve`.
9. Ask it: `python bridge.py INDEX ask "plain words" --max-bytes 24000`, or `confirm`, `lines`, `find`.

What he measured, and under what conditions:

| What | Conditions | Result |
|---|---|---|
| Card against processor | bge-small, batch 16, every chunk padded to 512 tokens, 8 GB laptop card through DirectML | 95 chunks a second against 10 |
| Card against processor | jina code, the same settings | 33 chunks a second against 1.1 |
| Token limit and budget | bge-small, 768 real 40-line chunks, 8,151 MB card, length buckets | 128 tokens: 384.6 chunks a second at budget 4,096 (the best). 256 tokens: 174.3 at 4,096 (the best). 512 tokens: 59.5 at 8,192 (the best), 55.8 at 4,096 |
| The largest budget | the same run | Slowest at every length. 32,768 at 512 tokens took 4,302 MB of the card |
| Faulty line in the packet | 54 bugs, 24,000-byte packets, 512 tokens | Keywords and both models merged 47 of 54; bge-small 41; jina code 38; keywords 33 |
| Time to embed one set of chunks | the same run | jina code 92.2 seconds against 31.6 for bge-small |

## What comes back

One JSON row per report, in input order: `index`, `report`, `ok`, `method` (`keywords` or `keywords+meaning`), `ran_on` (`cpu`, `cuda` or `dml:N`), `models`, `out`, `bytes`, `chunks_in_project`, and `note` or `error` when there is something to say.

- Exit 0 when every report got a packet, 1 when one failed (the others are still built), 2 when the input is refused.
- An existing file is replaced only when it is an earlier meaning packet.
- Same input and same models give the same packet.

## Limits

- Chunks are 40 lines, each starting 30 lines after the last. Files over 400,000 bytes, data files (`.json`, `.csv`, logs) and anything the folder packet would skip are left out.
- A chunk is cut to 512 tokens for the model. The packet still shows all 40 lines.
- The index lives only for the run. Nothing is stored about the project, so there is nothing to go stale.
