#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""TrueMem 可控 Worker 轻量常驻客户端（apps/gateway/truemem_worker.py · 纯标准库）。

用法示例：
  python -m apps.gateway.truemem_worker \
    --server http://127.0.0.1:8790 \
    --token "$TRUEMEM_WORKER_TOKEN" \
    --worker-id coder-o3-local \
    --organ O3 \
    --exec-cmd "python my_coder_runner.py"

原理：
1. 启动时调用 POST /v1/relay/workers/register 上线；
2. 建立持久 SSE 连接 GET /v1/relay/workers/{worker_id}/stream；
3. 收到 Order 派发的 task 事件后，立即执行本地 --exec-cmd（将任务 JSON 从 stdin 传入）或内置 --echo-test，
   并立刻通过 POST /v1/relay/tasks/{task_id}/result 将结果秒回传给 Order；
4. 网络抖动断线自动按退避间隔重连，按 after_seq 续拉不丢单。
"""

from __future__ import annotations

import argparse
import json
import shlex
import subprocess
import time
import urllib.error
import urllib.request
from typing import Any, Callable


def _http_json(url: str, token: str, payload: dict[str, Any] | None = None, timeout: float = 15.0) -> dict[str, Any]:
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8") if payload is not None else None
    req = urllib.request.Request(
        url,
        data=data,
        method="POST" if payload is not None else "GET",
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json; charset=utf-8",
        },
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def execute_task_subprocess(task: dict[str, Any], exec_cmd: str, timeout_sec: float = 300.0) -> dict[str, Any]:
    """Run an external controllable CLI agent command, passing task JSON via stdin."""
    argv = shlex.split(exec_cmd, posix=False)
    proc = subprocess.run(
        argv,
        input=json.dumps(task, ensure_ascii=False),
        text=True,
        capture_output=True,
        timeout=timeout_sec,
        check=False,
    )
    ok = proc.returncode == 0
    return {
        "status": "done" if ok else "failed",
        "summary": f"exit_code={proc.returncode}",
        "output": {
            "stdout": proc.stdout[-8000:],
            "stderr": proc.stderr[-4000:],
            "returncode": proc.returncode,
        },
        "artifacts": [],
    }


def echo_task_handler(task: dict[str, Any]) -> dict[str, Any]:
    """Built-in zero-cost handler for end-to-end relay smoke verification."""
    return {
        "status": "done",
        "summary": f"echo ok: {task.get('title', '')}",
        "output": {"received_task_id": task.get("task_id"), "payload": task.get("payload")},
        "artifacts": [],
    }


def iter_sse_tasks(
    stream_url: str,
    token: str,
    timeout: float = 65.0,
) -> list[dict[str, Any]]:
    """Read SSE frames from relay stream and yield parsed task payloads."""
    req = urllib.request.Request(
        stream_url,
        method="GET",
        headers={
            "Authorization": f"Bearer {token}",
            "Accept": "text/event-stream",
        },
    )
    tasks: list[dict[str, Any]] = []
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        for raw_line in resp:
            line = raw_line.decode("utf-8", errors="replace").strip()
            if line.startswith("data:"):
                raw_json = line[5:].strip()
                if raw_json:
                    tasks.append(json.loads(raw_json))
    return tasks


def run_worker_loop(
    *,
    server: str,
    token: str,
    worker_id: str,
    organ: str = "",
    capabilities: list[str] | None = None,
    handler: Callable[[dict[str, Any]], dict[str, Any]],
    max_reconnects: int = 0,
) -> int:
    base = server.rstrip("/")
    _http_json(
        f"{base}/v1/relay/workers/register",
        token,
        {"worker_id": worker_id, "organ": organ, "capabilities": capabilities or ["code"], "mode": "sse"},
    )
    after_seq = 0
    backoff = 1.0
    attempts = 0
    while True:
        attempts += 1
        try:
            url = f"{base}/v1/relay/workers/{worker_id}/stream?after_seq={after_seq}"
            req = urllib.request.Request(
                url,
                method="GET",
                headers={"Authorization": f"Bearer {token}", "Accept": "text/event-stream"},
            )
            with urllib.request.urlopen(req, timeout=70.0) as resp:
                backoff = 1.0
                for raw_line in resp:
                    line = raw_line.decode("utf-8", errors="replace").strip()
                    if not line.startswith("data:"):
                        continue
                    task = json.loads(line[5:].strip())
                    after_seq = max(after_seq, int(task.get("seq", 0)))
                    res = handler(task)
                    res["worker_id"] = worker_id
                    _http_json(f"{base}/v1/relay/tasks/{task['task_id']}/result", token, res)
        except (urllib.error.URLError, TimeoutError, OSError, json.JSONDecodeError):
            if max_reconnects > 0 and attempts >= max_reconnects:
                return 1
            time.sleep(min(30.0, backoff))
            backoff = min(30.0, backoff * 2.0)
        if max_reconnects > 0 and attempts >= max_reconnects:
            return 0


def main() -> int:
    ap = argparse.ArgumentParser(description="TrueMem Controllable Worker Client (SSE Relay)")
    ap.add_argument("--server", required=True, help="Relay base URL, e.g. http://127.0.0.1:8790")
    ap.add_argument("--token", required=True, help="Worker Bearer token (scope: relay:worker)")
    ap.add_argument("--worker-id", required=True, help="Unique worker identifier")
    ap.add_argument("--organ", default="", help="Organ department label, e.g. O3")
    ap.add_argument("--capabilities", default="code,test", help="Comma-separated capabilities")
    ap.add_argument("--exec-cmd", default="", help="Command to execute for each task (reads JSON on stdin)")
    ap.add_argument("--echo-test", action="store_true", help="Use built-in echo handler for smoke tests")
    args = ap.parse_args()

    if args.echo_test:
        handler = echo_task_handler
    elif args.exec_cmd.strip():
        handler = lambda tk: execute_task_subprocess(tk, args.exec_cmd)
    else:
        raise SystemExit("Either --exec-cmd or --echo-test must be specified")

    caps = [c.strip() for c in args.capabilities.split(",") if c.strip()]
    return run_worker_loop(
        server=args.server,
        token=args.token,
        worker_id=args.worker_id,
        organ=args.organ,
        capabilities=caps,
        handler=handler,
    )


if __name__ == "__main__":
    raise SystemExit(main())
