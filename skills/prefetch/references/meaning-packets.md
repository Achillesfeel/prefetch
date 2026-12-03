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
3. **Probe.** Run `meaning_packet.py --probe --model-dir <folder>` with that environment's Python.

## What the probe prints

```json
{"missing": [], "method": "keywords+meaning",
 "chunks_per_second": {"cpu": 0.9, "dml:0": 4.0, "dml:1": 70.8}, "fastest": "dml:1",
 "batch_sizes": {"low": 8, "middle": 16, "upper": 32}}
```

- **`missing`** lists what stands between the machine and meaning ranking. Empty means it can run.
- **`chunks_per_second`** times every device that works. A laptop often lists its built-in graphics chip (`dml:0`) before its real card (`dml:1`), so the script chooses by timing, never by order.
- **`fastest`** is what `--device auto` will use. The choice is saved beside the model, so only the first run pays for the timing. Run `--probe` again after changing hardware or the runtime.

## Batch size: the user's machine decides

`--batch` takes a number, or `low`, `middle` or `upper` (8, 16, 32). **On a graphics card, start at `low`.** In a later, closer measurement on the same card the smallest batch was the fastest at every chunk length, and filling the card's memory stalled it. A larger batch is for a card that the timing shows it helps. Time it on the machine in front of you with `--probe`.

One measured example, on a laptop with an 8 GB card:

| Setting | What was loaded | Card memory used | Result |
|---|---|---|---|
| Low to middle | One small model, batch 16 | about 1 GB | 95 chunks a second, against 10 on the processor |
| Middle | One larger code model, batch 16 | about 1.7 GB | 33 chunks a second, against 1.1 on the processor |
| Upper | Three models, batch 32 | 6.3 GB | Ran well |

Keep the card's memory under about three quarters full. A card with less memory takes `low`; one with more can go above `upper` with a number.

## What comes back

One JSON row per report, in input order: `index`, `report`, `ok`, `method` (`keywords` or `keywords+meaning`), `ran_on` (`cpu`, `cuda` or `dml:N`), `models`, `out`, `bytes`, `chunks_in_project`, and `note` or `error` when there is something to say.

- Exit 0 when every report got a packet, 1 when one failed (the others are still built), 2 when the input is refused.
- An existing file is replaced only when it is an earlier meaning packet.
- Same input and same models give the same packet.

## Limits

- Chunks are 40 lines, each starting 30 lines after the last. Files over 400,000 bytes, data files (`.json`, `.csv`, logs) and anything the folder packet would skip are left out.
- A chunk is cut to 512 tokens for the model. The packet still shows all 40 lines.
- The index lives only for the run. Nothing is stored about the project, so there is nothing to go stale.
