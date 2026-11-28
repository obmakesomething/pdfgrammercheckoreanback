# Korean Kev decision engine (research pilot)

Goal: self-host a Jev-compatible Korean spelling detector/correction selector on an inexpensive RTX cloud GPU. No text rewriting or LLM-generated explanations. Preserve the existing PDF annotation and credit flow; the model receives text only.

## Scope and status

* This branch integrates a literal-rule **closed-set pilot** with the existing checker interface. It does not contain a Korean trained checkpoint, downloaded corpora, a learned span detector, or a production deployment.
* Scan every authorized knowledge-base shard without RAG. Literal matching locates possible spans only; Kev decides keep/edit/review. A shard with no literal matches requires no GPU call. Generalized grammar rules, unseen typos and spacing edits without literal candidates require a learned detection/candidate head or explicitly generated edit options. A Choice model cannot invent replacements or return arbitrary spans.
* Store each shard as stable state. Put the user's text and target in questions so repeated rule states can be cached across documents. Compare this with shared document state / rule questions to quantify duplication. Never assume prefix caching from full-state caching.
* The existing Bareun engine remains the default until a qualified checkpoint and end-to-end tests pass. A selected Kev failure propagates as failure, rather than returning zero errors. Keep the endpoint private or authenticated through a TLS proxy, disable content logging, and do not transfer customer text to an unapproved marketplace host.
* Do not commit restricted corpus files, keys, user text, or trained weights to this public repository. Obtain AI-Hub and 국립국어원 permissions for commercial training/hosting and verify source-level licenses before ingestion.

## RTX experiment

Use RTX 3090 24 GB and RTX 4090 24 GB, one GPU at a time, BF16, LoRA rank 16 + existing pointer head; start from Kev-0.8B and compare Kev-4B. Benchmark actual prices and effective throughput rather than selecting the cheapest hourly price. Start with 384/1024 tokens, then 2K/4K/8K if justified. Use gradient checkpointing, batch 1, gradient accumulation, length bucketing. Check memory and CUDA kernel support; do not assume 4B training at 8K fits in 24 GB.

Prepare clean/edit pairs from permitted Korean GEC corpora; align Unicode spans, include valid alternatives and hard negatives, assign rule/shard IDs, and convert to Kev JSONL (same API request plus label on each question). Hold out source documents, rule families, brands, and error variants before synthesis to avoid leakage. Include keep/edit/review labels. Match inference packing and randomize option order in training, then check sensitivity. The example below is synthetic, not a corpus excerpt.

```json
{"state":{"rule_shard":"spelling","rules":[{"id":"r1","wrong":"몇일","correct":"며칠","category":"spelling"}]},"questions":{"0":{"type":"choice","instructions":{"task":"한국어 맞춤법 오류 여부를 판단한다.","text":"몇일 뒤","target":{"start":0,"end":2,"original":"몇일"},"rule_id":"r1"},"criteria":{"keep":"원문 유지","edit":"며칠","review":"판단 보류"},"label":"edit"}}}
```

Use upstream training and serving code rather than reimplement its architecture. Record the exact upstream commit and Hub revisions before experiments. Upstream documented example (run inside the Kev clone after installing its dependencies):

```sh
git clone https://github.com/jaredpalmer/kev.git
cd kev
uv sync --extra serve
uv run python -m kev.train --data /workspace/train.jsonl --base Qwen/Qwen3.5-0.8B-Base --init_from jaredpalmer/kev-0.8b --epochs 2 --lr 2e-5 --batch 1 --accum 8 --dtype bf16 --checkpointing 1 --device cuda --out runs/ko-pilot
uv run python -m kev.benchmark --run runs/ko-pilot --data /workspace/heldout.jsonl --out runs/ko-eval
uv run --extra serve python -m kev.serve --run runs/ko-pilot --port 8009
```

Use a persisted checkpoint volume; copy checkpoints off a preemptible GPU before releasing it. Train first on 5k–20k pairs, compare unchanged checkpoint, then 100k and remaining approved corpus. Log non-padding training tokens (including all question copies), optimizer steps, wall-clock including evaluation/checkpointing, peak VRAM and loss. Do not estimate tokens from characters.

## Enable the pilot

External rule manifest, UTF-8 JSON:

```json
{"shards":[{"id":"spelling","rules":[{"id":"r1","wrong":"몇일","correct":"며칠","category":"spelling","reference":"한글 맞춤법"}]}]}
```

Set SPELL_CHECK_ENGINE=kev, KEV_BASE_URL, KEV_RULES_PATH and KEV_API_KEY (if required). Use local Unicode codepoint offsets in each paragraph. Existing caller adds paragraph offsets. Keep the pilot out of production until error/annotation/payment regressions pass.

## Throughput benchmark

```sh
python backend/bench_kev.py --base-url http://127.0.0.1:8009 --rules /workspace/rules.json --texts /workspace/texts.jsonl --gpu-hour 0.20 --concurrency 1 --repeats 3
```

Use the same approved manifest, texts, model revision and question packing on each GPU. Repeat with concurrency 4/16/32; document latency and candidate density separately for clean and error-rich inputs. Report unique-state vs stable-state HTTP p50/p95, model latency, logical API input tokens/s, decisions/s, user characters/s and GPU cost per 10k characters. Logical input tokens/s is not physical prefill tokens/s. For actual GPU throughput, instrument upstream tokenizer/padding and cache misses, and synchronize CUDA around timed regions. Measure peak VRAM, cache hit rates, cold start and idle-inclusive cost. Warm fixed-state runs still include first miss; for steady-state report a separate prewarmed run. The included script does not instrument training or physical GPU tokens yet.

Training cost = non-padding training tokens / measured effective tokens/s / 3600 × GPU hourly price. For example 300M tokens at 5k/s costs 16.7 GPU-hours, not including additional overhead. Compare $ per million training tokens, not just GPU-hour. Serving cost = billed GPU seconds × hourly price / 3600, divided by successfully checked characters. Report both active and idle-inclusive cost.

Release gate: precision, recall, F0.5, replacement exact match, false positive rate on normal copy/brand names, rule coverage, annotation offset regression, p95 document latency, $/10k user chars. Test genuine unseen Korean errors; do not claim exhaustive normative coverage from the closed-set prototype.

References: https://github.com/jaredpalmer/kev (API/training/serving); https://aihub.or.kr/aihubdata/data/view.do?dataSetSn=71477 ; https://kli.korean.go.kr/main/requestMain.do?lang=ko ; https://vast.ai/ ; https://www.runpod.io/pricing.
