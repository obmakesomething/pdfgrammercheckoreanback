"""Measure real Kev HTTP throughput using synthetic/approved text, not GPU guesses.

Run: python backend/bench_kev.py --base-url http://127.0.0.1:8009 \
    --rules approved_rules.json --texts approved_texts.jsonl --gpu-hour 0.2
Text JSONL rows: {"text": "..."}; use unique rows for cold measurements.
Rule file: {"shards":[{"id":"...", "rules":[...]}]} (see model/kev/README.md).
"""
import argparse
import concurrent.futures
import json
import math
import os
import statistics
import time
import threading
from pathlib import Path

from kev_checker import KevChecker, make_questions


def percentile(values, p):
    return sorted(values)[max(0, math.ceil(p * len(values)) - 1)]


def run(checker, texts, mode, repeats, concurrency, rate, fx):
    tasks = []
    scanned_chars = sum(len(t) for t in texts) * repeats
    for repeat in range(repeats):
        for doc_i, text in enumerate(texts):
            for shard in checker.shards:
                state = {"rule_shard": shard["id"], "rules": shard["rules"]}
                entries = make_questions(text, shard["rules"])
                for offset in range(0, len(entries), checker.batch_questions):
                    batch = entries[offset:offset + checker.batch_questions]
                    questions = {str(i): q for i, (_, _, q) in enumerate(batch)}
                    if mode == "unique-state":
                        # Same task, deliberately prevents whole-state cache hits.
                        state_i = dict(state, benchmark_request_id=f"{repeat}:{doc_i}:{offset}")
                    else:
                        state_i = state
                    tasks.append((state_i, questions))
    if not tasks:
        raise ValueError("No literal candidate questions in benchmark texts")

    def execute(task):
        state, questions = task
        started = time.perf_counter()
        result = checker.request(state, questions)
        usage = result.get("usage", {})
        if not isinstance(usage.get("input_tokens"), int):
            raise RuntimeError("Kev did not report input_tokens")
        return (time.perf_counter() - started, result.get("latency_ms"),
                usage["input_tokens"], len(questions))

    started = time.perf_counter()
    with concurrent.futures.ThreadPoolExecutor(max_workers=concurrency) as pool:
        rows = list(pool.map(execute, tasks))
    elapsed = time.perf_counter() - started
    latencies = [row[0] * 1000 for row in rows]
    model_latencies = [row[1] for row in rows if isinstance(row[1], (int, float))]
    logical_tokens = sum(row[2] for row in rows)
    return {
        "mode": mode, "requests": len(rows), "documents": len(texts) * repeats,
        "user_chars": scanned_chars, "seconds": elapsed,
        "logical_input_tokens": logical_tokens,
        "logical_input_tokens_per_second": logical_tokens / elapsed,
        "questions_per_second": sum(row[3] for row in rows) / elapsed,
        "requests_per_second": len(rows) / elapsed,
        "batch_user_chars_per_second": scanned_chars / elapsed,
        "http_p50_ms": statistics.median(latencies), "http_p95_ms": percentile(latencies, .95),
        "model_p50_ms": statistics.median(model_latencies) if model_latencies else None,
        "model_p95_ms": percentile(model_latencies, .95) if model_latencies else None,
        "gpu_cost_usd_at_full_utilization": elapsed / 3600 * rate,
        "gpu_cost_krw_per_10k_chars_at_full_utilization": elapsed / 3600 * rate * fx / scanned_chars * 10000,
        "note": "Logical API usage includes cached input; this is not physical GPU prefill throughput. This batch timing excludes candidate enumeration/merging; use end-to-end mode for production estimates. Full utilization cost excludes idle, storage and transfer."
    }


def run_end_to_end(checker, texts, repeats, concurrency, rate, fx):
    lock = threading.Lock()
    request_rows = []
    original_request = checker.request

    def instrumented_request(state, questions):
        start = time.perf_counter()
        result = original_request(state, questions)
        usage = result.get("usage", {})
        tokens = usage.get("input_tokens")
        if not isinstance(tokens, int) or tokens < 0:
            raise RuntimeError("Kev did not report valid input_tokens")
        with lock:
            request_rows.append((tokens, len(questions), time.perf_counter() - start))
        return result

    def check_document(text):
        start = time.perf_counter()
        edits = checker.check(text)
        return (time.perf_counter() - start, len(text), len(edits))

    checker.request = instrumented_request
    started = time.perf_counter()
    try:
        with concurrent.futures.ThreadPoolExecutor(max_workers=concurrency) as pool:
            rows = list(pool.map(check_document, texts * repeats))
    finally:
        checker.request = original_request
    elapsed = time.perf_counter() - started
    chars = sum(r[1] for r in rows)
    logical_tokens = sum(r[0] for r in request_rows)
    latencies = [r[0] * 1000 for r in rows]
    return {
        "mode": "end-to-end-fixed-state",
        "documents": len(rows), "requests": len(request_rows), "user_chars": chars,
        "seconds": elapsed, "edits": sum(r[2] for r in rows),
        "logical_input_tokens": logical_tokens,
        "logical_input_tokens_per_second": logical_tokens / elapsed,
        "questions_per_second": sum(r[1] for r in request_rows) / elapsed,
        "user_chars_per_second": chars / elapsed,
        "document_p50_ms": statistics.median(latencies),
        "document_p95_ms": percentile(latencies, .95),
        "gpu_cost_krw_per_10k_chars_at_full_utilization": elapsed / 3600 * rate * fx / chars * 10000,
        "note": "Includes literal shard scanning, HTTP calls and edit merging; excludes provisioning/idle, and PDF processing. This is closed-set pilot coverage only."
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-url", required=True)
    parser.add_argument("--rules", required=True)
    parser.add_argument("--texts", required=True)
    parser.add_argument("--gpu-hour", type=float, required=True)
    parser.add_argument("--fx", type=float, default=1450)
    parser.add_argument("--concurrency", type=int, default=1)
    parser.add_argument("--repeats", type=int, default=3)
    parser.add_argument("--batch-questions", type=int, default=16)
    parser.add_argument("--model", default="kev-latest")
    args = parser.parse_args()
    if min(args.repeats, args.concurrency, args.batch_questions) < 1 or args.gpu_hour < 0 or args.fx <= 0:
        parser.error("Invalid benchmark parameters")
    shards = json.loads(Path(args.rules).read_text(encoding="utf-8"))["shards"]
    texts = [json.loads(line)["text"] for line in Path(args.texts).read_text(encoding="utf-8").splitlines() if line.strip()]
    if not texts or any(not isinstance(t, str) or not t for t in texts):
        parser.error("Expected nonempty text rows")
    checker = KevChecker(args.base_url, shards, api_key=os.getenv("KEV_API_KEY", ""),
                         model=args.model, batch_questions=args.batch_questions)
    for mode in ("unique-state", "fixed-state"):
        report = run(checker, texts, mode, args.repeats, args.concurrency, args.gpu_hour, args.fx)
        print(json.dumps(report, ensure_ascii=False))
    print(json.dumps(run_end_to_end(checker, texts, args.repeats, args.concurrency, args.gpu_hour, args.fx), ensure_ascii=False))
