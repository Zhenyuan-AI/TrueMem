#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
24/7 Headless Colab L4 GPU Dream Pulse Orchestrator (apps/gateway/colab_dream_pulse.py).

Runs on the 24/7 TrueMem host (via cron, e.g. every 3 hours):
1. Builds a compact, secret-free TrueMem operations digest (open/review tickets + recent bus).
2. Invokes Google's official `colab run --gpu L4 <script>` so Colab spins up an L4 24GB VM,
   auto-starts Ollama + `qwen2.5:14b`, runs a deep Dream self-reflection & improvement critique,
   prints structured output, and immediately tears down the L4 VM to preserve monthly units.
3. Archives the Dream digest into `ops_memory/dream_l4_insights/` and publishes a concise
   discussion prompt to the TrueMem team bus (`to=["all"]`).
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

TZ_CST = dt.timezone(dt.timedelta(hours=8))
DEFAULT_COLAB_BIN = os.path.expanduser("~/.local/bin/colab")
DEFAULT_MODEL = "Qwen/Qwen2.5-7B-Instruct"
DEFAULT_FALLBACK_MODEL = "Qwen/Qwen2.5-3B-Instruct"
START_MARK = "===TRUEMEM_L4_DREAM_START==="
END_MARK = "===TRUEMEM_L4_DREAM_END==="


def _now_cst() -> dt.datetime:
    return dt.datetime.now(TZ_CST)


def check_colab_balance(colab_bin: str = DEFAULT_COLAB_BIN) -> float | None:
    """Return remaining Colab compute units via `colab usage`, or None on error."""
    try:
        proc = subprocess.run([colab_bin, "usage"], capture_output=True, text=True, timeout=30, check=False)
        m = re.search(r"Current balance:\s*([0-9]+(?:\.[0-9]+)?)\s*compute units", proc.stdout or "")
        return float(m.group(1)) if m else None
    except Exception:
        return None


def build_ops_digest(ops_dir: Path, *, max_tickets: int = 25, max_bus: int = 12) -> str:
    """Build a compact, sanitized snapshot of current tickets and recent bus topics."""
    lines: list[str] = [f"Snapshot Time: {_now_cst().strftime('%Y-%m-%d %H:%M +08:00')}"]
    tk_path = ops_dir / "tickets.json"
    if tk_path.is_file():
        try:
            raw = json.loads(tk_path.read_text(encoding="utf-8", errors="replace"))
            items = raw.get("tickets", raw) if isinstance(raw, dict) else raw
            active = [
                t for t in (items or [])
                if isinstance(t, dict) and t.get("state") in ("open", "in_progress", "review", "blocked")
            ]
            active.sort(key=lambda t: str(t.get("updated_at") or t.get("created_at") or ""), reverse=True)
            lines.append(f"\n[Active Tickets: {len(active)}]")
            for t in active[:max_tickets]:
                tid = str(t.get("id") or "")
                st = str(t.get("state") or "")
                to = str(t.get("to") or "")
                title = str(t.get("title") or "")[:90]
                lines.append(f"- {tid} [{st}] -> {to}: {title}")
        except Exception:
            pass

    bus_json = ops_dir / "agent_bus_events.json"
    bus_path = ops_dir / "bus_events.jsonl"
    if bus_json.is_file():
        try:
            braw = json.loads(bus_json.read_text(encoding="utf-8", errors="replace"))
            evts = braw.get("events", []) if isinstance(braw, dict) else (braw if isinstance(braw, list) else [])
            tail_ev = [e for e in evts if isinstance(e, dict)][-max_bus:]
            lines.append(f"\n[Recent Signed Bus Events: {len(tail_ev)}]")
            for ev in tail_ev:
                sender = str(ev.get("from") or ev.get("sender") or "")
                pay = ev.get("payload") if isinstance(ev.get("payload"), dict) else {}
                topic = str(pay.get("topic") or ev.get("topic") or "")[:80]
                msg = str(pay.get("message") or ev.get("message") or "").replace("\n", " ")[:120]
                ts = str(ev.get("created_at") or ev.get("ts") or "")[:16]
                lines.append(f"- [{ts}] {sender}: {topic or msg}")
        except Exception:
            pass
    elif bus_path.is_file():
        try:
            tail = bus_path.read_text(encoding="utf-8", errors="replace").splitlines()[-max_bus:]
            lines.append(f"\n[Recent Bus Topics: {len(tail)}]")
            for ln in tail:
                if not ln.strip():
                    continue
                ev = json.loads(ln)
                sender = str(ev.get("sender") or "")
                topic = str(ev.get("topic") or "")[:90]
                lines.append(f"- {sender}: {topic}")
        except Exception:
            pass
    digest = "\n".join(lines)[:9000]
    import sys as _sys
    _scripts = str(Path(__file__).resolve().parents[2] / "scripts")
    if _scripts not in _sys.path:
        _sys.path.insert(0, _scripts)
    import pii_sanitizer  # type: ignore
    return pii_sanitizer.sanitize_text(digest)


def render_remote_dream_script(digest_text: str, model: str = DEFAULT_MODEL) -> str:
    """Generate a self-contained PyTorch+transformers GPU script for ephemeral Colab VMs."""
    sys_msg = (
        "你是真忆母仓（TrueMem）的 24 小时深度做梦自省引擎（运行在 Google Colab 专属 GPU）。"
        "请基于当前工单与总线快照，站在客观架构师与风控官视角，输出精炼、可执行的中文诊断："
        "1) 当前最值得立刻疏通的 2 个阻塞/风险；"
        "2) 2 条符合 [R-000] 微内核标准的凝练打磨建议（不增新功能，只做减法与提效）；"
        "3) 1 个发给全队（开发团 + 评测团 + ORCA审计组）讨论的聚焦议题。"
        "严禁编造不存在的工单号或密钥，全文控制在 600 字以内。"
    )
    return (
        "import os, subprocess, sys\n"
        "os.environ['TOKENIZERS_PARALLELISM'] = 'false'\n"
        "try:\n"
        "    import accelerate  # noqa: F401\n"
        "except ImportError:\n"
        "    subprocess.run([sys.executable, '-m', 'pip', 'install', '-q', 'accelerate'], check=True)\n"
        "import torch\n"
        "from transformers import AutoModelForCausalLM, AutoTokenizer\n"
        f"MODEL_ID = {model!r}\n"
        f"SYS_MSG = {sys_msg!r}\n"
        f"USER_MSG = {digest_text!r}\n"
        "tok = AutoTokenizer.from_pretrained(MODEL_ID)\n"
        "mdl = AutoModelForCausalLM.from_pretrained(MODEL_ID, torch_dtype=torch.float16, device_map='auto')\n"
        "msgs = [{'role': 'system', 'content': SYS_MSG}, {'role': 'user', 'content': USER_MSG}]\n"
        "prompt = tok.apply_chat_template(msgs, tokenize=False, add_generation_prompt=True)\n"
        "inputs = tok([prompt], return_tensors='pt').to(mdl.device)\n"
        "with torch.no_grad():\n"
        "    gen = mdl.generate(**inputs, max_new_tokens=600, temperature=0.25, do_sample=True)\n"
        "out_ids = gen[0][inputs['input_ids'].shape[1]:]\n"
        "content = tok.decode(out_ids, skip_special_tokens=True).strip()\n"
        f"print({START_MARK!r})\n"
        "print(content)\n"
        f"print({END_MARK!r})\n"
    )


def extract_dream_output(stdout_text: str) -> str:
    """Extract the model's Dream digest between START_MARK and END_MARK."""
    if START_MARK in stdout_text and END_MARK in stdout_text:
        return stdout_text.split(START_MARK, 1)[1].split(END_MARK, 1)[0].strip()
    return ""


def run_dream_pulse(
    *,
    ops_dir: Path,
    colab_bin: str = DEFAULT_COLAB_BIN,
    gpu: str = "L4",
    model: str = DEFAULT_MODEL,
    min_balance: float = 1.0,
    publish_bus: bool = True,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Run one complete L4 GPU Dream pulse and archive/broadcast its insights."""
    bal = check_colab_balance(colab_bin)
    if not dry_run and bal is not None and bal < min_balance:
        return {"ok": False, "skipped": True, "reason": f"balance {bal:.2f} < {min_balance}"}

    digest = build_ops_digest(ops_dir)
    script_src = render_remote_dream_script(digest, model=model)
    if dry_run:
        return {"ok": True, "dry_run": True, "balance": bal, "digest_chars": len(digest), "script_chars": len(script_src)}

    with tempfile.NamedTemporaryFile("w", suffix=".py", prefix="truemem_l4_dream_", delete=False, encoding="utf-8") as tf:
        tf.write(script_src)
        tmp_path = Path(tf.name)

    attempts = [(gpu, model)]
    if gpu.upper() == "L4":
        attempts.append(("T4", DEFAULT_FALLBACK_MODEL))

    used_gpu, used_model = gpu, model
    proc = None
    dream_text = ""
    try:
        for cand_gpu, cand_model in attempts:
            used_gpu, used_model = cand_gpu, cand_model
            if cand_model != model:
                tmp_path.write_text(render_remote_dream_script(digest, model=cand_model), encoding="utf-8")
            proc = subprocess.run(
                [colab_bin, "run", "--timeout", "300", "--gpu", cand_gpu, str(tmp_path)],
                capture_output=True,
                text=True,
                timeout=600,
                check=False,
            )
            dream_text = extract_dream_output(proc.stdout or "")
            if proc.returncode == 0 and dream_text:
                break
            if "HTTP 503" not in (proc.stderr or "") and "unavailable" not in (proc.stderr or "").lower():
                break
    finally:
        tmp_path.unlink(missing_ok=True)

    if proc is None or proc.returncode != 0 or not dream_text:
        return {
            "ok": False,
            "gpu": used_gpu,
            "model": used_model,
            "returncode": proc.returncode if proc else -1,
            "stderr_tail": (proc.stderr or "")[-600:] if proc else "",
            "stdout_tail": (proc.stdout or "")[-600:] if proc else "",
        }

    ts_label = _now_cst().strftime("%Y-%m-%d_%H%M")
    out_dir = ops_dir / "dream_l4_insights"
    out_dir.mkdir(parents=True, exist_ok=True)
    out_file = out_dir / f"dream_{ts_label}.md"
    out_file.write_text(
        f"# {used_gpu} 显卡做梦自省报告（{ts_label} · {used_model}）\n\n{dream_text}\n",
        encoding="utf-8",
    )

    bus_id = ""
    bus_err = ""
    if publish_bus:
        scripts_dir = ops_dir.parent / "scripts"
        if str(scripts_dir) not in sys.path:
            sys.path.insert(0, str(scripts_dir))
        try:
            import agent_bus as abus  # type: ignore

            ev = abus.send_bus_event(
                ops_dir,
                sender="antigravity",
                to=["all"],
                topic=f"【{used_gpu}做梦自省意见 · {ts_label}】{used_model} 自主诊断与团队讨论议题",
                intent="notify",
                message=f"（由 Colab {used_gpu} 显卡 + `{used_model}` 定时自动做梦产出，归档：`dream_l4_insights/{out_file.name}`）\n\n{dream_text}",
            )
            ev_obj = ev.get("event") if isinstance(ev, dict) and isinstance(ev.get("event"), dict) else (ev if isinstance(ev, dict) else {})
            bus_id = str(ev_obj.get("event_id") or ev_obj.get("id") or "")
        except Exception as exc:
            bus_err = f"{type(exc).__name__}: {exc}"

    card_id = _enqueue_dream_card(ops_dir, ts_label=ts_label, gpu=used_gpu, model=used_model, out_file=out_file.name, dream_text=dream_text, bus_id=bus_id)
    bal_after = check_colab_balance(colab_bin)
    return {
        "ok": True,
        "gpu": used_gpu,
        "model": used_model,
        "balance_before": bal,
        "balance_after": bal_after,
        "saved_file": str(out_file),
        "bus_event_id": bus_id,
        "bus_error": bus_err,
        "proactive_card_id": card_id,
    }


def _enqueue_dream_card(ops_dir: Path, *, ts_label: str, gpu: str, model: str, out_file: str, dream_text: str, bus_id: str) -> str:
    """Append a concise pending morning delivery card so Dream Pulse outputs enter the UI/ticket loop."""
    cp = ops_dir / "proactive_cards.json"
    try:
        raw = json.loads(cp.read_text(encoding="utf-8")) if cp.is_file() else {"cards": []}
    except Exception:
        raw = {"cards": []}
    cards = raw.get("cards") if isinstance(raw, dict) and isinstance(raw.get("cards"), list) else (raw if isinstance(raw, list) else [])
    cid = f"dream_pulse_{ts_label}"
    summary_line = re.sub(r"\s+", " ", dream_text).strip()[:280]
    card = {
        "id": cid,
        "title": f"[{gpu} 做梦自省 · {ts_label}] {model}",
        "summary": f"{summary_line}（归档：dream_l4_insights/{out_file}；bus={bus_id or 'none'}）",
        "kind": "dream_pulse",
        "status": "pending",
        "created_at": _now_cst().strftime("%Y-%m-%d %H:%M:%S +08:00"),
    }
    cards = [c for c in cards if not (isinstance(c, dict) and c.get("id") == cid)]
    cards.insert(0, card)
    payload = {"cards": cards[:120], "updated_at": card["created_at"]}
    cp.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return cid


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="TrueMem 24/7 Colab L4 GPU Dream Pulse")
    ap.add_argument("--ops-dir", default=str(Path(__file__).resolve().parents[2] / "ops_memory"))
    ap.add_argument("--colab-bin", default=DEFAULT_COLAB_BIN)
    ap.add_argument("--gpu", default="L4")
    ap.add_argument("--model", default=DEFAULT_MODEL)
    ap.add_argument("--no-bus", action="store_true")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args(argv)
    res = run_dream_pulse(
        ops_dir=Path(args.ops_dir),
        colab_bin=args.colab_bin,
        gpu=args.gpu,
        model=args.model,
        publish_bus=not args.no_bus,
        dry_run=args.dry_run,
    )
    print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0 if res.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
