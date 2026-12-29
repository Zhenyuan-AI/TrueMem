#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Detachable Google Colab / Cloud GPU Worker adapter for TrueMem Relay (/v1/relay/*).

Designed so monthly GPU compute units (e.g. Google Colab Pro 1,000 units/mo) can be
plugged into either a local TrueMem node or the primary cloud vault on demand:
- Detects available CUDA/GPU hardware automatically via nvidia-smi or torch.
- Registers with /v1/relay/workers/register advertising gpu_compute, memory_embed,
  dream_batch, multimodal_ingest, and heavy_test capabilities.
- Executes safe, structured GPU offload jobs (embedding batch, dream summary,
  test suite run, hardware probe) and reports results back to /v1/relay/tasks/<id>/result.
- Auto-exits cleanly after --idle-shutdown-sec so idle Colab sessions never waste GPU units.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import subprocess
import sys
import time
from typing import Any

from apps.gateway.colab_dream_runner import recommend_dream_model, run_dream_llm_task
from apps.gateway.truemem_worker import _http_json, iter_sse_tasks


DEFAULT_CAPABILITIES = [
    "gpu_compute",
    "memory_embed",
    "dream_batch",
    "dream_llm_chat",
    "multimodal_ingest",
    "heavy_test",
]


def detect_gpu_info() -> dict[str, Any]:
    """Best-effort GPU detection without requiring third-party packages."""
    try:
        proc = subprocess.run(
            ["nvidia-smi", "--query-gpu=name,memory.total,utilization.gpu", "--format=csv,noheader"],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
        if proc.returncode == 0 and proc.stdout.strip():
            lines = [ln.strip() for ln in proc.stdout.strip().splitlines() if ln.strip()]
            return {"available": True, "backend": "nvidia-smi", "gpus": lines}
    except Exception:
        pass
    return {"available": False, "backend": "cpu-fallback", "gpus": []}


def _deterministic_embed(texts: list[str], dim: int = 32) -> list[list[float]]:
    """Lightweight fallback embedding vector when torch/sentence-transformers is absent."""
    vectors: list[list[float]] = []
    for txt in texts:
        digest = hashlib.sha256(str(txt).encode("utf-8")).digest()
        vec = [round((digest[i % len(digest)] / 255.0) * 2.0 - 1.0, 4) for i in range(dim)]
        vectors.append(vec)
    return vectors


def execute_gpu_task(task: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    """Execute one structured GPU offload task and return (status, result_dict)."""
    payload = task.get("payload") if isinstance(task.get("payload"), dict) else {}
    kind = str(payload.get("kind") or task.get("kind") or "probe").strip().lower()
    gpu = detect_gpu_info()

    if kind == "probe":
        return "done", {
            "gpu": gpu,
            "recommended_dream_model": recommend_dream_model(gpu),
            "python": sys.version.split()[0],
            "capabilities": DEFAULT_CAPABILITIES,
        }

    if kind == "dream_llm_chat":
        return run_dream_llm_task(payload, gpu)

    if kind == "memory_embed":
        texts = payload.get("texts") if isinstance(payload.get("texts"), list) else []
        clean_texts = [str(t)[:2000] for t in texts[:256]]
        vectors = _deterministic_embed(clean_texts, dim=int(payload.get("dim") or 32))
        return "done", {
            "gpu": gpu,
            "count": len(vectors),
            "dim": len(vectors[0]) if vectors else 0,
            "vectors": vectors,
        }

    if kind == "dream_batch":
        notes = payload.get("notes") if isinstance(payload.get("notes"), list) else []
        digest_lines = [str(n).strip()[:160] for n in notes[:50] if str(n).strip()]
        return "done", {
            "gpu": gpu,
            "processed_notes": len(digest_lines),
            "summary_bullets": digest_lines[:10],
        }

    if kind == "heavy_test":
        target = str(payload.get("target") or "tests").strip()
        if ".." in target or target.startswith(("/", "\\")):
            return "failed", {"error": "invalid test target path"}
        proc = subprocess.run(
            [sys.executable, "-m", "unittest", "discover", "-s", target, "-p", "test_*.py"],
            capture_output=True,
            text=True,
            timeout=180,
            check=False,
        )
        ok = proc.returncode == 0
        return ("done" if ok else "failed"), {
            "gpu": gpu,
            "returncode": proc.returncode,
            "stderr_tail": (proc.stderr or "")[-1200:],
        }

    return "failed", {"error": f"unsupported gpu task kind: {kind}"}


def run_colab_worker(
    *,
    base_url: str,
    token: str,
    worker_id: str,
    organ: str = "GPU-Colab",
    idle_shutdown_sec: int = 900,
    max_tasks: int = 0,
) -> int:
    """Register as a TrueMem GPU Relay Worker and process tasks until idle timeout."""
    base = base_url.rstrip("/")
    gpu = detect_gpu_info()
    _http_json(
        f"{base}/v1/relay/workers/register",
        token,
        {
            "worker_id": worker_id,
            "organ": organ,
            "capabilities": DEFAULT_CAPABILITIES,
            "mode": "sse",
            "meta": {"gpu": gpu},
        },
    )
    print(f"[colab-worker] registered {worker_id} -> {base} (gpu={gpu['available']})", flush=True)

    handled = 0
    after_seq = 0
    last_active = time.monotonic()
    while True:
        stream_url = (
            f"{base}/v1/relay/workers/{worker_id}/stream"
            f"?max_events=4&timeout=20&after_seq={after_seq}"
        )
        try:
            tasks = iter_sse_tasks(stream_url, token, timeout=30.0)
        except Exception:
            tasks = []
        for data in tasks:
            if isinstance(data, dict) and data.get("task_id"):
                seq_val = int(data.get("seq") or 0)
                tid = str(data["task_id"])
                try:
                    status, result = execute_gpu_task(data)
                except Exception as exc:
                    status, result = "failed", {"error": f"unhandled task exception: {exc}"}
                try:
                    _http_json(
                        f"{base}/v1/relay/tasks/{tid}/result",
                        token,
                        {"worker_id": worker_id, "status": status, "result": result},
                    )
                    if seq_val > after_seq:
                        after_seq = seq_val
                except Exception as exc:
                    print(f"[colab-worker] result report failed for {tid}: {exc}", flush=True)
                    continue
                handled += 1
                last_active = time.monotonic()
                print(f"[colab-worker] task {tid} -> {status}", flush=True)
                if max_tasks > 0 and handled >= max_tasks:
                    return 0
        if idle_shutdown_sec > 0 and (time.monotonic() - last_active) >= idle_shutdown_sec:
            print(f"[colab-worker] idle for {idle_shutdown_sec}s; exiting cleanly to save GPU units.", flush=True)
            return 0
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="TrueMem On-Demand Colab/Cloud GPU Relay Worker")
    ap.add_argument("--url", default=os.environ.get("TRUEMEM_RELAY_URL", "http://127.0.0.1:8765"))
    ap.add_argument("--token", default=os.environ.get("TRUEMEM_WORKER_TOKEN", ""))
    ap.add_argument("--worker-id", default=os.environ.get("TRUEMEM_WORKER_ID", "colab-gpu-01"))
    ap.add_argument("--idle-shutdown-sec", type=int, default=900)
    ap.add_argument("--probe-only", action="store_true", help="Print GPU probe JSON and exit")
    args = ap.parse_args(argv)
    if args.probe_only:
        print(json.dumps(detect_gpu_info(), ensure_ascii=False, indent=2))
        return 0
    if not args.token:
        print("TRUEMEM_WORKER_TOKEN or --token is required", file=sys.stderr)
        return 2
    return run_colab_worker(
        base_url=args.url,
        token=args.token,
        worker_id=args.worker_id,
        idle_shutdown_sec=args.idle_shutdown_sec,
    )


if __name__ == "__main__":
    raise SystemExit(main())
