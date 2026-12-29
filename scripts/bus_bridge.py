#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
TrueMem Bus Bridge (L1 Real-Time PC / Self-Hosted Agent Trigger Listener).

Connects to TrueMem Cloud/Local SSE stream (GET /api/v1/bus/stream) with an agent's
dedicated Bearer token. Whenever another Bot or Boss sends a TBP v1 trigger event
(bus_send or @mention in /relay), this bridge wakes up within <1 second, prints or
dispatches the structured envelope to an optional local command/webhook, and can
automatically acknowledge receipt via POST /api/v1/bus/ack.

Zero third-party dependencies (pure Python 3 stdlib).
"""

from __future__ import annotations

import argparse
import json
import os
import shlex
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any


def _api_post(base_url: str, token: str, path: str, payload: dict[str, Any]) -> dict[str, Any]:
    url = base_url.rstrip("/") + path
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=body,
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json; charset=utf-8",
            "User-Agent": "TrueMem-BusBridge/1.0",
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=10) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _handle_trigger(base_url: str, token: str, agent: str, envelope: dict[str, Any], exec_cmd: str, auto_ack: bool) -> None:
    targets = [str(x).lower() for x in (envelope.get("to") or [])]
    sender = str(envelope.get("verified_from") or envelope.get("from") or "").lower()
    me = agent.lower()
    if sender == me:
        return
    if me not in targets and "all" not in targets:
        return
    if not envelope.get("triggers_wake", True):
        return

    ev_id = str(envelope.get("event_id") or "")
    th_id = str(envelope.get("thread_id") or "")
    payload = envelope.get("payload") or {}
    print(f"\n[TrueMem Bus ⚡] 收到触发 {ev_id} ({th_id}) from={envelope.get('from')} intent={envelope.get('intent')}")
    print(f"  主题: {payload.get('topic', '')}")
    if payload.get("message"):
        print(f"  内容: {payload.get('message', '')[:300]}")
    sys.stdout.flush()

    if auto_ack and ev_id:
        try:
            _api_post(base_url, token, "/api/v1/bus/ack", {"event_id": ev_id, "status": "acked", "note": "bus_bridge 已实时接手"})
        except Exception as exc:
            print(f"  [ack warn] {exc}", file=sys.stderr)

    if exec_cmd:
        env = dict(os.environ)
        env["TRUEMEM_EVENT_ID"] = ev_id
        env["TRUEMEM_THREAD_ID"] = th_id
        env["TRUEMEM_FROM"] = str(envelope.get("from") or "")
        env["TRUEMEM_INTENT"] = str(envelope.get("intent") or "")
        env["TRUEMEM_TOPIC"] = str(payload.get("topic") or "")
        env["TRUEMEM_PAYLOAD_JSON"] = json.dumps(envelope, ensure_ascii=False)
        try:
            cmd_argv = shlex.split(exec_cmd, posix=(os.name != "nt"))
            if not cmd_argv:
                return
            proc = subprocess.run(cmd_argv, shell=False, input=env["TRUEMEM_PAYLOAD_JSON"], text=True, capture_output=True, timeout=120, env=env)
            out_txt = (proc.stdout or "").strip()
            if out_txt:
                _api_post(
                    base_url,
                    token,
                    "/api/v1/bus/send",
                    {
                        "to": str(envelope.get("from") or "boss"),
                        "topic": f"Re: {payload.get('topic', '')}",
                        "message": out_txt[:2000],
                        "intent": "reply",
                        "thread_id": th_id,
                        "reply_to_event_id": ev_id,
                    },
                )
                print(f"  [replied] 已自动将执行结果回群 ({len(out_txt)} chars)")
        except Exception as exc:
            print(f"  [exec error] {exc}", file=sys.stderr)


def run_bridge(base_url: str, token: str, agent: str, exec_cmd: str = "", auto_ack: bool = True) -> None:
    stream_url = f"{base_url.rstrip('/')}/api/v1/bus/stream?token={urllib.parse.quote(token)}"
    print(f"[TrueMem BusBridge] 监听 {base_url} (agent={agent}) ...")
    while True:
        try:
            req = urllib.request.Request(stream_url, headers={"Accept": "text/event-stream", "User-Agent": "TrueMem-BusBridge/1.0"})
            with urllib.request.urlopen(req, timeout=200) as resp:
                cur_event = ""
                data_lines: list[str] = []
                for raw_line in resp:
                    line = raw_line.decode("utf-8", errors="replace").rstrip("\r\n")
                    if not line:
                        if cur_event == "bus_event" and data_lines:
                            try:
                                env = json.loads("\n".join(data_lines))
                                _handle_trigger(base_url, token, agent, env, exec_cmd, auto_ack)
                            except Exception as exc:
                                print(f"[parse warn] {exc}", file=sys.stderr)
                        cur_event = ""
                        data_lines = []
                    elif line.startswith("event:"):
                        cur_event = line[6:].strip()
                    elif line.startswith("data:"):
                        data_lines.append(line[5:].strip())
        except KeyboardInterrupt:
            print("\n[TrueMem BusBridge] 已停止。")
            return
        except Exception as exc:
            print(f"[TrueMem BusBridge] 连接断开 ({exc})，3 秒后自动重连...", file=sys.stderr)
            time.sleep(3)


def main() -> None:
    p = argparse.ArgumentParser(description="TrueMem L1 Real-Time SSE Bus Bridge")
    p.add_argument("--url", default=os.environ.get("TRUEMEM_URL", "http://127.0.0.1:8765"))
    p.add_argument("--token", default=os.environ.get("TRUEMEM_TOKEN", ""))
    p.add_argument("--agent", default=os.environ.get("TRUEMEM_AGENT", ""))
    p.add_argument("--exec", dest="exec_cmd", default="", help="Optional command executed on each trigger; stdout is auto-replied back to group")
    p.add_argument("--no-ack", action="store_true", help="Do not auto-ack delivered triggers")
    args = p.parse_args()
    if not args.token or not args.agent:
        print("请提供 --token 与 --agent（或环境变量 TRUEMEM_TOKEN / TRUEMEM_AGENT）", file=sys.stderr)
        sys.exit(2)
    run_bridge(args.url, args.token, args.agent, exec_cmd=args.exec_cmd, auto_ack=not args.no_ack)


if __name__ == "__main__":
    main()
